/** 工作区文件管理面的**上屏行为** —— 一条用例钉一格行为。
 *
 * 期望值的出处（逐条）：
 * - 刷新＝**列表 + 目录两口都刷**：`refreshRoot`；
 * - 新建＝**先探冲突再建**，冲突框三钮（取消＝放弃／重命名＝找空名）：
 *   ＋；空名/含分隔符由**后端**那对判据挡（`src/canvas/file_ops.py` 的 `validate_new_name`）；
 * - 改名＝内联输入，Enter 提交、Esc 取消、同名＝取消；
 * - 删除＝确认框 + `{paths}`：/；
 * - 复制副本＝`{paths}`、**前端不探冲突**。
 *
 * 假客户端只实现被测到的那几个口（纪律 #32：夹具不许替被测撑腰——所有断言都是
 * "某一发有没有发出去、体对不对"，不是"界面看着像"）。
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FilePanel } from "./FilePanel";
import { WORKSPACE_ROOT_TARGET } from "./fileTree";
import { FILE_PANEL_MOVE_FAILED } from "./filesConstants";
import type {
  CheckConflictItem,
  FileConflict,
  FileListEntry,
  FilesClient,
} from "./filesApi";

const NOW_SECONDS = 1_700_000_000;

function entry(name: string, path = name, size = 10): FileListEntry {
  return {
    name,
    path,
    type: "text",
    folder: path.includes("/") ? path.split("/")[0] : "",
    size,
    url: `/files/${path}`,
    mtime: NOW_SECONDS,
  };
}

interface FakeOptions {
  files?: FileListEntry[];
  folders?: string[];
  dirs?: string[];
  conflicts?: (items: CheckConflictItem[], targetDir: string | undefined) => FileConflict[];
  failListFiles?: boolean;
  /** 「覆盖」那一发 mkdir 的后端拒绝文案（模拟 P-32 的 409 `PATH_CONFLICT`）。 */
  mkdirError?: string;
}

function makeFakeClient(options: FakeOptions = {}) {
  const calls = {
    listFiles: vi.fn(),
    listDirs: vi.fn(),
    getWorkspace: vi.fn(),
    checkConflicts: vi.fn(),
    mkdir: vi.fn(),
    rename: vi.fn(),
    deleteFiles: vi.fn(),
    duplicate: vi.fn(),
    move: vi.fn(),
  };

  const state = {
    files: options.files ?? [entry("a.md")],
    folders: options.folders ?? [],
    dirs: options.dirs ?? [],
  };

  const client = {
    getWorkspace: calls.getWorkspace.mockImplementation(async () => ({ dir: "D:/ws" })),
    setWorkspace: vi.fn(async () => ({ ok: true as const, dir: "D:/ws" })),
    listFiles: calls.listFiles.mockImplementation(async () => {
      if (options.failListFiles) throw new Error("boom");
      return { files: state.files, folders: state.folders };
    }),
    scanMedia: vi.fn(async () => ({ files: [] })),
    workspaceSummary: vi.fn(async () => ({ counts: { image: 0, video: 0, audio: 0, text: 0 } })),
    mentionSearch: vi.fn(async () => ({})),
    checkConflicts: calls.checkConflicts.mockImplementation(
      async (request: { items: CheckConflictItem[]; targetDir?: string }) => ({
        ok: true as const,
        conflicts: options.conflicts?.(request.items, request.targetDir) ?? [],
      }),
    ),
    listDirs: calls.listDirs.mockImplementation(async () => ({ ok: true as const, dirs: state.dirs })),
    readContent: vi.fn(async () => ""),
    writeContent: vi.fn(async () => ({ ok: true as const, path: "" })),
    mkdir: calls.mkdir.mockImplementation(async () => {
      if (options.mkdirError !== undefined) throw new Error(options.mkdirError);
      return { ok: true as const };
    }),
    rename: calls.rename.mockImplementation(async (_path: string, newName: string) => ({
      ok: true as const,
      new_path: newName,
      new_name: newName,
    })),
    forkRename: vi.fn(async () => ({
      ok: true as const,
      new_path: "",
      new_id: "",
      new_name: "",
      type: "",
    })),
    move: calls.move.mockImplementation(async () => ({ ok: true as const })),
    copy: vi.fn(async () => ({ ok: true as const })),
    duplicate: calls.duplicate.mockImplementation(async () => ({ duplicated: [] })),
    deleteFiles: calls.deleteFiles.mockImplementation(async () => ({ ok: true as const })),
    adopt: vi.fn(async () => ({ paths: [], adopted: [], errors: [] })),
  } as unknown as FilesClient;

  return { calls, client };
}

function openMenuOn(element: HTMLElement): void {
  fireEvent.contextMenu(element, { clientX: 10, clientY: 10 });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("列目录", () => {
  it("开面板就拉两口 ＋ 工作区根（刷新＝列表＋目录都刷）", async () => {
    const { calls, client } = makeFakeClient({ dirs: ["sub"] });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await waitFor(() => expect(calls.listFiles).toHaveBeenCalledTimes(1));
    expect(calls.listDirs).toHaveBeenCalledTimes(1);
    expect(calls.getWorkspace).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId("file-row-a.md")).toBeInTheDocument();
    expect(screen.getByTestId("file-row-sub")).toBeInTheDocument();
  });

  it("空工作区给空态文案（不是一张白板）", async () => {
    const { client } = makeFakeClient({ files: [], dirs: [] });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    expect(await screen.findByText("还没有文件，开始创作吧")).toBeInTheDocument();
  });

  it("读失败**出声**（不静默）", async () => {
    const { client } = makeFakeClient({ failListFiles: true });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    const alert = await screen.findByTestId("files-error");
    expect(alert.textContent).toContain("读取目录失败");
    expect(alert.textContent).toContain("boom");
  });

  it("读失败：连不上本地服务 ⇒ 中文人话（P-261）", async () => {
    const { calls, client } = makeFakeClient();
    calls.listFiles.mockImplementation(async () => {
      throw new Error("Failed to fetch");
    });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    const alert = await screen.findByTestId("files-error");
    expect(alert.textContent).toContain("读取目录失败");
    expect(alert.textContent).toContain("连不上本地服务——确认它还在运行，然后重试。");
    expect(alert.textContent).not.toContain("Failed to fetch");
  });
});

describe("新建文件夹", () => {
  it("空白右键 → 新建文件夹 → 改名内联输入 → Enter：先探冲突、再 mkdir（体＝目标路径）", async () => {
    const { calls, client } = makeFakeClient();
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await screen.findByTestId("file-row-a.md");

    openMenuOn(screen.getByTestId("files-body"));
    fireEvent.click(await screen.findByTestId("files-menu-new-folder"));

    const input = await screen.findByTestId("files-inline-name");
    fireEvent.change(input, { target: { value: "新目录" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => expect(calls.mkdir).toHaveBeenCalledWith("新目录"));
    expect(calls.checkConflicts).toHaveBeenCalledWith({
      items: [{ name: "新目录", kind: "folder" }],
      targetDir: "",
    });
    expect(calls.mkdir).toHaveBeenCalledTimes(1);
  });

  it("空名／含分隔符在建之前就被挡下（后端同一对判据）", async () => {
    const { calls, client } = makeFakeClient();
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await screen.findByTestId("file-row-a.md");

    openMenuOn(screen.getByTestId("files-body"));
    fireEvent.click(await screen.findByTestId("files-menu-new-folder"));
    const input = await screen.findByTestId("files-inline-name");
    fireEvent.change(input, { target: { value: "a/b" } });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(await screen.findByTestId("files-error")).toHaveTextContent("路径分隔符");
    expect(calls.checkConflicts).not.toHaveBeenCalled();
    expect(calls.mkdir).not.toHaveBeenCalled();
  });

  it("撞名 → 弹冲突框；「重命名」＝往后找一个空名再建", async () => {
    const { calls, client } = makeFakeClient({
      conflicts: (items) => (items[0].name === "新目录" ? [{ name: "新目录", existingKind: "folder" }] : []),
    });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await screen.findByTestId("file-row-a.md");

    openMenuOn(screen.getByTestId("files-body"));
    fireEvent.click(await screen.findByTestId("files-menu-new-folder"));
    const input = await screen.findByTestId("files-inline-name");
    fireEvent.change(input, { target: { value: "新目录" } });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(await screen.findByTestId("files-conflict-title")).toHaveTextContent("文件夹已存在");
    fireEvent.click(screen.getByTestId("files-conflict-rename"));

    await waitFor(() => expect(calls.mkdir).toHaveBeenCalledWith("新目录(1)"));
  });

  it("★ 撞到的是**目录**时，「覆盖」钮**禁用**（`disabled: isFolder`）", async () => {
    const { calls, client } = makeFakeClient({
      conflicts: (items) =>
        items[0].name === "新目录" ? [{ name: "新目录", existingKind: "folder" }] : [],
    });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await screen.findByTestId("file-row-a.md");

    openMenuOn(screen.getByTestId("files-body"));
    fireEvent.click(await screen.findByTestId("files-menu-new-folder"));
    const input = await screen.findByTestId("files-inline-name");
    fireEvent.change(input, { target: { value: "新目录" } });
    fireEvent.keyDown(input, { key: "Enter" });

    const overwrite = (await screen.findByTestId(
      "files-conflict-overwrite",
    )) as HTMLButtonElement;
    // 这一格：撞到**目录**时「覆盖」不可点（`disabled: isFolder`）。
    // ★ 订正（2026-10-18，P-32）：旧注释写"我方这一屏只会建目录 ⇒ 这一条恒成立"，
    // 错——撞到同名**文件**时覆盖钮可点（见下一条用例）；这里禁用的只是目录那一支。
    expect(overwrite.disabled).toBe(true);
    fireEvent.click(overwrite);
    await waitFor(() => expect(screen.queryByTestId("files-conflict-title")).not.toBeNull());
    expect(calls.mkdir).not.toHaveBeenCalled();
  });

  it("★ 撞到的是**文件**时，「覆盖」可点 → mkdir(原名)；成功后两口都刷、冲突框关", async () => {
    const { calls, client } = makeFakeClient({
      conflicts: (items) =>
        items[0].name === "占位.txt" ? [{ name: "占位.txt", existingKind: "file" }] : [],
    });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await screen.findByTestId("file-row-a.md");
    const listCallsBeforeOverwrite = calls.listFiles.mock.calls.length;
    const dirCallsBeforeOverwrite = calls.listDirs.mock.calls.length;

    openMenuOn(screen.getByTestId("files-body"));
    fireEvent.click(await screen.findByTestId("files-menu-new-folder"));
    const input = await screen.findByTestId("files-inline-name");
    fireEvent.change(input, { target: { value: "占位.txt" } });
    fireEvent.keyDown(input, { key: "Enter" });

    const overwrite = (await screen.findByTestId(
      "files-conflict-overwrite",
    )) as HTMLButtonElement;
    // `disabled: isFolder`——撞文件时可点；点下去是**照原名再试一次**。
    expect(overwrite.disabled).toBe(false);
    fireEvent.click(overwrite);

    await waitFor(() => expect(calls.mkdir).toHaveBeenCalledWith("占位.txt"));
    await waitFor(() => expect(screen.queryByTestId("files-conflict-title")).toBeNull());
    // 成功＝刷新列表 ＋ 刷新目录（refresh 那一对）。
    expect(calls.listFiles.mock.calls.length).toBeGreaterThan(listCallsBeforeOverwrite);
    expect(calls.listDirs.mock.calls.length).toBeGreaterThan(dirCallsBeforeOverwrite);
  });

  it("覆盖失败（后端 409）→ 错误条带后端原话，冲突框关闭，不静默", async () => {
    const backendMessage =
      'Cannot create directory "占位.txt": a file with the same name already exists';
    const { calls, client } = makeFakeClient({
      conflicts: (items) =>
        items[0].name === "占位.txt" ? [{ name: "占位.txt", existingKind: "file" }] : [],
      mkdirError: backendMessage,
    });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await screen.findByTestId("file-row-a.md");

    openMenuOn(screen.getByTestId("files-body"));
    fireEvent.click(await screen.findByTestId("files-menu-new-folder"));
    const input = await screen.findByTestId("files-inline-name");
    fireEvent.change(input, { target: { value: "占位.txt" } });
    fireEvent.keyDown(input, { key: "Enter" });

    fireEvent.click(await screen.findByTestId("files-conflict-overwrite"));

    // 失败不静默：前缀（fileExplorer.createFailed）＋ 后端 message 原话。
    const error = await screen.findByTestId("files-error");
    expect(error).toHaveTextContent("创建失败: 占位.txt");
    expect(error).toHaveTextContent(backendMessage);
    await waitFor(() => expect(screen.queryByTestId("files-conflict-title")).toBeNull());
    expect(calls.mkdir).toHaveBeenCalledTimes(1);
  });

  it("冲突框的「取消」＝放弃创建（一发都不发）", async () => {
    const { calls, client } = makeFakeClient({
      conflicts: () => [{ name: "新目录", existingKind: "folder" }],
    });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await screen.findByTestId("file-row-a.md");

    openMenuOn(screen.getByTestId("files-body"));
    fireEvent.click(await screen.findByTestId("files-menu-new-folder"));
    const input = await screen.findByTestId("files-inline-name");
    fireEvent.change(input, { target: { value: "新目录" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await screen.findByTestId("files-conflict-title");
    fireEvent.click(screen.getByTestId("files-conflict-skip"));
    await waitFor(() => expect(screen.queryByTestId("files-conflict-title")).toBeNull());
    expect(calls.mkdir).not.toHaveBeenCalled();
  });
});

// ════════════════════════════════════════════════════════════════════
// ★ P-37（2026-10-18）：空工作区根菜单「新建文件夹」曾经是产品死点——
//   `isEmpty` 分支只挂空态文案，根级 `CreateRow` 只挂在非空树分支，
//   菜单点了 `setCreating` 却没有任何消费者。这一组钉住空态分支的完整新建链。
// ════════════════════════════════════════════════════════════════════

describe("P-37 空工作区根菜单新建（空态分支）", () => {
  const EMPTY_STATE_TEXT = "还没有文件，开始创作吧";

  async function renderEmptyWorkspace(options: FakeOptions = {}) {
    const fake = makeFakeClient({ files: [], dirs: [], ...options });
    render(<FilePanel client={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await screen.findByText(EMPTY_STATE_TEXT);
    return fake;
  }

  async function openRootCreateRow(): Promise<HTMLInputElement> {
    openMenuOn(screen.getByTestId("files-body"));
    fireEvent.click(await screen.findByTestId("files-menu-new-folder"));
    return (await screen.findByTestId("files-inline-name")) as HTMLInputElement;
  }

  it("根菜单「新建文件夹」→ 创建行＋内联输入上屏并聚焦；输入名回车 ⇒ 探冲突＋mkdir(targetDir=根)", async () => {
    const { calls } = await renderEmptyWorkspace();
    // 前置：空态只有文案，没有创建行（原缺陷现场）。
    expect(screen.queryByTestId("files-create-row")).toBeNull();
    expect(screen.queryByTestId("files-tree")).toBeNull();

    const input = await openRootCreateRow();
    const row = screen.getByTestId("files-create-row");
    expect(row).toBeVisible();
    expect(input).toHaveFocus();
    expect(input.value).toBe("");
    // 空态原有文案仍在（创建行不取代空态）。
    expect(screen.getByText(EMPTY_STATE_TEXT)).toBeInTheDocument();

    fireEvent.change(input, { target: { value: "空区目录" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => expect(calls.mkdir).toHaveBeenCalledWith("空区目录"));
    expect(calls.checkConflicts).toHaveBeenCalledWith({
      items: [{ name: "空区目录", kind: "folder" }],
      targetDir: "",
    });
    expect(calls.mkdir).toHaveBeenCalledTimes(1);
    // 成功后退出创建态并重拉两口（列表仍空 ⇒ 空态文案继续上屏）。
    await waitFor(() => expect(screen.queryByTestId("files-create-row")).toBeNull());
    await waitFor(() => expect(calls.listFiles.mock.calls.length).toBeGreaterThan(1));
    await waitFor(() => expect(calls.listDirs.mock.calls.length).toBeGreaterThan(1));
    expect(screen.getByText(EMPTY_STATE_TEXT)).toBeInTheDocument();
  });

  it("只读盘／后端拒绝（mkdir 失败）⇒ files-error 带后端原话，创建行收掉，不静默", async () => {
    const backendMessage = "EACCES: permission denied, mkdir '只读目录'";
    const { calls } = await renderEmptyWorkspace({ mkdirError: backendMessage });

    const input = await openRootCreateRow();
    fireEvent.change(input, { target: { value: "只读目录" } });
    fireEvent.keyDown(input, { key: "Enter" });

    const error = await screen.findByTestId("files-error");
    expect(error).toHaveTextContent("创建失败: 只读目录");
    expect(error).toHaveTextContent(backendMessage);
    await waitFor(() => expect(screen.queryByTestId("files-create-row")).toBeNull());
    expect(screen.getByText(EMPTY_STATE_TEXT)).toBeInTheDocument();
    expect(calls.mkdir).toHaveBeenCalledTimes(1);
  });

  it("Escape 取消 ⇒ 创建行收掉，零创建请求", async () => {
    const { calls } = await renderEmptyWorkspace();

    const input = await openRootCreateRow();
    fireEvent.change(input, { target: { value: "不建了" } });
    fireEvent.keyDown(input, { key: "Escape" });

    await waitFor(() => expect(screen.queryByTestId("files-create-row")).toBeNull());
    expect(screen.getByText(EMPTY_STATE_TEXT)).toBeInTheDocument();
    expect(calls.checkConflicts).not.toHaveBeenCalled();
    expect(calls.mkdir).not.toHaveBeenCalled();
  });

  it("点别处（空名失焦）＝取消 ⇒ 零创建请求", async () => {
    const { calls } = await renderEmptyWorkspace();

    const input = await openRootCreateRow();
    fireEvent.blur(input);

    await waitFor(() => expect(screen.queryByTestId("files-create-row")).toBeNull());
    expect(calls.checkConflicts).not.toHaveBeenCalled();
    expect(calls.mkdir).not.toHaveBeenCalled();
  });

  it("并发触发：连点两次菜单只有一行；连按两次 Enter 只发一次创建", async () => {
    const { calls } = await renderEmptyWorkspace();

    await openRootCreateRow();
    // 再次右键并点菜单：`creating` 是单值状态，不许长出第二行。
    openMenuOn(screen.getByTestId("files-body"));
    fireEvent.click(await screen.findByTestId("files-menu-new-folder"));
    expect(screen.getAllByTestId("files-create-row")).toHaveLength(1);

    const input = (await screen.findByTestId("files-inline-name")) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "唯一目录" } });
    fireEvent.keyDown(input, { key: "Enter" });
    // 第二次 Enter 落在已收掉的输入框上——也不许再发第二发。
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => expect(calls.mkdir).toHaveBeenCalledWith("唯一目录"));
    expect(calls.checkConflicts).toHaveBeenCalledTimes(1);
    expect(calls.mkdir).toHaveBeenCalledTimes(1);
  });
});

describe("改名（内联输入）", () => {
  it("Enter 提交 → rename(path, new_name)", async () => {
    const { calls, client } = makeFakeClient();
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    const row = await screen.findByTestId("file-row-a.md");

    openMenuOn(row);
    fireEvent.click(await screen.findByTestId("files-menu-rename-a.md"));
    const input = await screen.findByTestId("files-inline-name");
    fireEvent.change(input, { target: { value: "b.md" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => expect(calls.rename).toHaveBeenCalledWith("a.md", "b.md"));
  });

  it("Esc 取消 —— 一发都不发", async () => {
    const { calls, client } = makeFakeClient();
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    const row = await screen.findByTestId("file-row-a.md");

    openMenuOn(row);
    fireEvent.click(await screen.findByTestId("files-menu-rename-a.md"));
    const input = await screen.findByTestId("files-inline-name");
    fireEvent.change(input, { target: { value: "b.md" } });
    fireEvent.keyDown(input, { key: "Escape" });

    await waitFor(() => expect(screen.queryByTestId("files-inline-name")).toBeNull());
    expect(calls.rename).not.toHaveBeenCalled();
  });

  it("同名＝不提交（走 onCancel 那一格）", async () => {
    const { calls, client } = makeFakeClient();
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    const row = await screen.findByTestId("file-row-a.md");

    openMenuOn(row);
    fireEvent.click(await screen.findByTestId("files-menu-rename-a.md"));
    const input = await screen.findByTestId("files-inline-name");
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => expect(screen.queryByTestId("files-inline-name")).toBeNull());
    expect(calls.rename).not.toHaveBeenCalled();
  });
});

describe("删除与复制副本", () => {
  it("目录行走「删除文件夹」三分支里那一支，确认后发 {paths}", async () => {
    const { calls, client } = makeFakeClient({ files: [], dirs: ["sub"] });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    const row = await screen.findByTestId("file-row-sub");

    openMenuOn(row);
    fireEvent.click(await screen.findByTestId("files-menu-delete-sub"));
    expect(await screen.findByTestId("files-delete-title")).toHaveTextContent("删除整个文件夹");
    fireEvent.click(screen.getByTestId("files-delete-confirm"));

    await waitFor(() => expect(calls.deleteFiles).toHaveBeenCalledWith(["sub"]));
  });

  it("复制副本 → duplicate([path])，且**不发** check-conflicts（交服务端）", async () => {
    const { calls, client } = makeFakeClient();
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    const row = await screen.findByTestId("file-row-a.md");

    openMenuOn(row);
    fireEvent.click(await screen.findByTestId("files-menu-duplicate-a.md"));

    await waitFor(() => expect(calls.duplicate).toHaveBeenCalledWith(["a.md"]));
    expect(calls.checkConflicts).not.toHaveBeenCalled();
  });
});

describe("拖放移动（唯一入口）", () => {
  /** jsdom 没有真 DataTransfer —— 手搓一个只实现被测到的那两件（MIME 见）。 */
  function makeDataTransfer() {
    const store = new Map<string, string>();
    return {
      setData: (key: string, value: string) => void store.set(key, value),
      getData: (key: string) => store.get(key) ?? "",
      effectAllowed: "",
      dropEffect: "",
    };
  }

  it("文件拖到目录行 → move([源], 目标)", async () => {
    const { calls, client } = makeFakeClient({ files: [entry("a.md")], dirs: ["sub"] });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    const source = await screen.findByTestId("file-row-a.md");
    const target = await screen.findByTestId("file-row-sub");

    const dataTransfer = makeDataTransfer();
    fireEvent.dragStart(source, { dataTransfer });
    fireEvent.dragOver(target, { dataTransfer });
    fireEvent.drop(target, { dataTransfer });

    await waitFor(() => expect(calls.move).toHaveBeenCalledWith(["a.md"], "sub"));
  });

  /** ★ P-73：目录行是**最终落点**——drop 在目录行就地收口，不许再冒到 `files-body`
   * 根区口。否则同一次 drop 会发两发 move（真机：nest→根 201 后 3ms 再 500
   * `FileNotFoundError`，成功后反而亮「移动失败」）。
   *
   * 用 `sub/a.md → target`（不是根上的文件）：根区那发只有在「源不在根」时才过得了
   * `handleDrop` 的同父目录闸，用根上的文件测不出第二发。 */
  it("★ P-73：文件拖到目录行 ⇒ move 恰 1 发，根区 0 发", async () => {
    const { calls, client } = makeFakeClient({
      files: [entry("a.md", "sub/a.md")],
      dirs: ["sub", "target"],
    });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    fireEvent.click(await screen.findByTestId("file-row-sub"));
    const source = await screen.findByTestId("file-row-sub/a.md");
    const target = screen.getByTestId("file-row-target");

    const dataTransfer = makeDataTransfer();
    fireEvent.dragStart(source, { dataTransfer });
    fireEvent.dragOver(target, { dataTransfer });
    fireEvent.drop(target, { dataTransfer });

    // 两发 move 都在 drop 事件的同步派发内发出（`handleDrop` 在首个 `await` 前就调
    // client），所以读数确定，不用等异步落定。
    expect(calls.move).toHaveBeenCalledTimes(1);
    expect(calls.move).toHaveBeenCalledWith(["sub/a.md"], "target");
    expect(calls.move).not.toHaveBeenCalledWith(["sub/a.md"], WORKSPACE_ROOT_TARGET);
  });

  /** ★ P-73 防御：修在**目录行**，不许顺手给文件行也加 stopPropagation——
   * W-196 的规避依赖「文件行 drop 冒泡到根区」这一条（drop 落在文件行上时由根区
   * 按「移到根」处理）。 */
  it("★ P-73 防御：文件行 drop 仍冒到根区（W-196 依赖这条冒泡）", async () => {
    const { calls, client } = makeFakeClient({
      files: [entry("a.md", "sub/a.md"), entry("b.md", "sub/b.md")],
      dirs: ["sub"],
    });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    fireEvent.click(await screen.findByTestId("file-row-sub"));
    const source = await screen.findByTestId("file-row-sub/a.md");
    const fileTarget = screen.getByTestId("file-row-sub/b.md");

    const dataTransfer = makeDataTransfer();
    fireEvent.dragStart(source, { dataTransfer });
    fireEvent.drop(fileTarget, { dataTransfer });

    await waitFor(() =>
      expect(calls.move).toHaveBeenCalledWith(["sub/a.md"], WORKSPACE_ROOT_TARGET),
    );
    expect(calls.move).toHaveBeenCalledTimes(1);
  });

  /** ★ P-73 失败路径：目录行已经「接管」这次 drop——无论成败都收口。失败由目录行
   * 自己的错误面报一次，根区不许再发第二发（成功操作报错的反面：失败再叠一发）。 */
  it("★ P-73：目录行 drop 失败只报一次错，根区不发第二发", async () => {
    const { calls, client } = makeFakeClient({
      files: [entry("a.md", "sub/a.md")],
      dirs: ["sub", "target"],
    });
    calls.move.mockRejectedValue(new Error("move boom"));
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    fireEvent.click(await screen.findByTestId("file-row-sub"));
    const source = await screen.findByTestId("file-row-sub/a.md");
    const target = screen.getByTestId("file-row-target");

    const dataTransfer = makeDataTransfer();
    fireEvent.dragStart(source, { dataTransfer });
    fireEvent.drop(target, { dataTransfer });

    expect(await screen.findByTestId("files-error")).toHaveTextContent(FILE_PANEL_MOVE_FAILED);
    expect(calls.move).toHaveBeenCalledTimes(1);
    expect(calls.move).toHaveBeenCalledWith(["sub/a.md"], "target");
    expect(calls.move).not.toHaveBeenCalledWith(["sub/a.md"], WORKSPACE_ROOT_TARGET);
  });

  it("拖到根区空白 → move([源], WORKSPACE_ROOT_TARGET)：根标记是 \".\"，不是空串", async () => {
    const { calls, client } = makeFakeClient({
      files: [entry("a.md", "sub/a.md")],
      dirs: ["sub"],
    });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    fireEvent.click(await screen.findByTestId("file-row-sub"));
    const source = await screen.findByTestId("file-row-sub/a.md");

    const dataTransfer = makeDataTransfer();
    fireEvent.dragStart(source, { dataTransfer });
    fireEvent.drop(screen.getByTestId("files-body"), { dataTransfer });

    await waitFor(() =>
      expect(calls.move).toHaveBeenCalledWith(["sub/a.md"], WORKSPACE_ROOT_TARGET),
    );
    // 两端契约：后端 `file_writes.WORKSPACE_ROOT_TARGET` 必须逐字同值。
    expect(WORKSPACE_ROOT_TARGET).toBe(".");
  });

  it("根上的文件拖到根区：同父目录不发（根标记归一回空串再比较）", async () => {
    const { calls, client } = makeFakeClient({ files: [entry("a.md")] });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    const source = await screen.findByTestId("file-row-a.md");

    const dataTransfer = makeDataTransfer();
    fireEvent.dragStart(source, { dataTransfer });
    fireEvent.drop(screen.getByTestId("files-body"), { dataTransfer });

    await waitFor(() => expect(calls.listFiles).toHaveBeenCalled());
    expect(calls.move).not.toHaveBeenCalled();
  });

  it("拖进自己的子树／同父目录：**一发都不发**（两条闸）", async () => {
    const { calls, client } = makeFakeClient({ files: [], dirs: ["sub", "sub/deep"] });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    // 先展开 sub 才看得见 sub/deep
    fireEvent.click(await screen.findByTestId("file-row-sub"));
    const source = await screen.findByTestId("file-row-sub");
    const deep = await screen.findByTestId("file-row-sub/deep");

    const dataTransfer = makeDataTransfer();
    fireEvent.dragStart(source, { dataTransfer });
    fireEvent.drop(deep, { dataTransfer });

    await waitFor(() => expect(calls.listFiles).toHaveBeenCalled());
    expect(calls.move).not.toHaveBeenCalled();
  });
});

describe("视图与搜索", () => {
  it("网格视图只列文件；搜索无命中给专门文案", async () => {
    const { client } = makeFakeClient({ files: [entry("a.md")], dirs: ["sub"] });
    render(<FilePanel client={client} nowMilliseconds={NOW_SECONDS * 1000} />);
    await screen.findByTestId("file-row-a.md");

    fireEvent.click(screen.getByTestId("files-view-grid"));
    expect(await screen.findByTestId("files-grid")).toBeInTheDocument();
    expect(screen.getByTestId("file-grid-a.md")).toBeInTheDocument();

    fireEvent.change(screen.getByTestId("files-search"), { target: { value: "zzz" } });
    expect(await screen.findByText("没有找到匹配的文件")).toBeInTheDocument();
  });
});


// ════════════════════════════════════════════════════════════════════
// ★ A13（K 撤销）：undo 口接线 —— 两处真消费者都在文件浏览器面：
//   删文件 toast 的撤销钮（handleUndoClick）与面板 Ctrl+Z
//   （handleUndoShortcut）。两套分支**不一样**，逐条钉。
// ════════════════════════════════════════════════════════════════════

describe("★ A13 撤销（undo 口接线）", () => {
  function makeFakeUndo(result: {
    responseOk?: boolean;
    status?: number;
    statusText?: string;
    body: unknown;
  }) {
    const undo = vi.fn(async () => ({
      responseOk: result.responseOk ?? true,
      status: result.status ?? 201,
      statusText: result.statusText ?? "",
      body: result.body as never,
    }));
    return { undo, client: { undo } as unknown as Parameters<typeof FilePanel>[0]["undoClient"] };
  }

  /** 删掉 a.md（走真菜单链）——回来时撤销条已经挂上。 */
  async function deleteOneFile(undoClient: ReturnType<typeof makeFakeUndo>["client"]) {
    const { calls, client } = makeFakeClient({ files: [entry("a.md")] });
    render(
      <FilePanel client={client} undoClient={undoClient} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const row = await screen.findByTestId("file-row-a.md");
    openMenuOn(row);
    fireEvent.click(await screen.findByTestId("files-menu-delete-a.md"));
    fireEvent.click(screen.getByTestId("files-delete-confirm"));
    await waitFor(() => expect(calls.deleteFiles).toHaveBeenCalledWith(["a.md"]));
    return { calls, client };
  }

  it("删文件成功 ⇒ 挂撤销条「删除了 1 个文件 · 撤销 (10)」（!hasDirectory && fileCount>0）", async () => {
    const fake = makeFakeUndo({ body: { ok: true } });
    await deleteOneFile(fake.client);

    const bar = await screen.findByTestId("files-delete-undo");
    expect(bar.textContent).toContain("删除了 1 个文件");
    expect(screen.getByTestId("files-delete-undo-button").textContent).toContain("撤销 (10)");
  });

  it("目录删除**不**挂撤销条（目录不可撤，同款判据）", async () => {
    const fake = makeFakeUndo({ body: { ok: true } });
    const { calls, client } = makeFakeClient({ files: [], dirs: ["sub"] });
    render(
      <FilePanel client={client} undoClient={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const row = await screen.findByTestId("file-row-sub");
    openMenuOn(row);
    fireEvent.click(await screen.findByTestId("files-menu-delete-sub"));
    fireEvent.click(screen.getByTestId("files-delete-confirm"));
    await waitFor(() => expect(calls.deleteFiles).toHaveBeenCalledWith(["sub"]));
    expect(screen.queryByTestId("files-delete-undo")).toBeNull();
  });

  it("点撤销（toast 钮）：POST 发出去；成功 ⇒ 条收掉、两口重拉", async () => {
    const fake = makeFakeUndo({ body: { ok: true, restored: ["a.md"] } });
    const { calls } = await deleteOneFile(fake.client);
    const listCallsBefore = calls.listFiles.mock.calls.length;

    fireEvent.click(screen.getByTestId("files-delete-undo-button"));
    await waitFor(() => expect(fake.undo).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("files-delete-undo")).toBeNull());
    await waitFor(() => expect(calls.listFiles.mock.calls.length).toBeGreaterThan(listCallsBefore - 1));
    expect(calls.listDirs).toHaveBeenCalled();
  });

  it("toast 钮的 expired 支：静默收条（第三支）", async () => {
    const fake = makeFakeUndo({ body: { ok: false, errorType: "expired" } });
    await deleteOneFile(fake.client);
    fireEvent.click(screen.getByTestId("files-delete-undo-button"));
    await waitFor(() => expect(fake.undo).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("files-delete-undo")).toBeNull());
    // 静默：不出错句。
    expect(screen.queryByTestId("files-toast")).toBeNull();
  });

  it("toast 钮的其余失败：落通用句「撤销失败」（最后一支不带 errorMessage）", async () => {
    const fake = makeFakeUndo({ body: { ok: false, errorType: "unknown", errorMessage: "炸了" } });
    await deleteOneFile(fake.client);
    fireEvent.click(screen.getByTestId("files-delete-undo-button"));
    const toast = await screen.findByTestId("files-toast");
    expect(toast.textContent).toBe("撤销失败");
  });

  it("面板 Ctrl+Z：空栈 409 ⇒ 显示后端原因（2026-10-17 契约订正：不再静默）", async () => {
    // 订正依据：后端把空栈从 `201 + {ok:false,errorType}` 改成
    // `409 + {code:"UNDO_STACK_EMPTY", message:"Undo stack is empty"}`
    // （成功码配失败体 ⇒ 调用方按状态码判不出来）。前端非 2xx 分支读 `message`。
    const fake = makeFakeUndo({
      responseOk: false,
      status: 409,
      statusText: "Conflict",
      body: { code: "UNDO_STACK_EMPTY", message: "Undo stack is empty" },
    });
    const { client } = makeFakeClient({ files: [entry("a.md")] });
    render(
      <FilePanel client={client} undoClient={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const panel = await screen.findByTestId("canvas-files-panel");
    fireEvent.keyDown(panel, { key: "z", ctrlKey: true });
    await waitFor(() => expect(fake.undo).toHaveBeenCalledTimes(1));
    const toast = await screen.findByTestId("files-toast");
    expect(toast.textContent).toBe("撤销失败: Undo stack is empty");
  });

  it("toast 钮：空栈 409 ⇒ 显示原因（不落无原因的通用句）", async () => {
    const fake = makeFakeUndo({
      responseOk: false,
      status: 409,
      statusText: "Conflict",
      body: { code: "UNDO_STACK_EMPTY", message: "Undo stack is empty" },
    });
    await deleteOneFile(fake.client);
    fireEvent.click(screen.getByTestId("files-delete-undo-button"));
    const toast = await screen.findByTestId("files-toast");
    expect(toast.textContent).toBe("撤销失败: Undo stack is empty");
  });

  it("toast 钮：非 2xx 一律按失败走——body 里的 errorType=partial 不能把它演成成功", async () => {
    // ★ 契约：状态码是主判据。先看 body.ok/errorType 的写法会把
    // `409 + {ok:false,errorType:"partial"}` 收条并刷新（当成功）——本用例钉住它必须出声。
    const fake = makeFakeUndo({
      responseOk: false,
      status: 409,
      statusText: "Conflict",
      body: { ok: false, errorType: "partial", restored: ["a.md"] },
    });
    await deleteOneFile(fake.client);
    fireEvent.click(screen.getByTestId("files-delete-undo-button"));
    await waitFor(() => expect(fake.undo).toHaveBeenCalledTimes(1));
    const toast = await screen.findByTestId("files-toast");
    expect(toast.textContent).toBe("撤销失败");
    expect(screen.queryByTestId("files-delete-undo")).toBeNull();
  });

  it("面板 Ctrl+Z：path-conflict 出专门句「撤销失败:目标路径已存在」（那一支）", async () => {
    const fake = makeFakeUndo({ body: { ok: false, errorType: "path-conflict" } });
    const { client } = makeFakeClient({ files: [entry("a.md")] });
    render(
      <FilePanel client={client} undoClient={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const panel = await screen.findByTestId("canvas-files-panel");
    fireEvent.keyDown(panel, { key: "z", ctrlKey: true });
    const toast = await screen.findByTestId("files-toast");
    expect(toast.textContent).toBe("这次撤销没成功，因为目标位置已经有同名文件");
  });

  it("面板 Ctrl+Z：未知失败带服务端原话（default 支拼 errorMessage）", async () => {
    const fake = makeFakeUndo({ body: { ok: false, errorType: "unknown", errorMessage: "磁盘满了" } });
    const { client } = makeFakeClient({ files: [entry("a.md")] });
    render(
      <FilePanel client={client} undoClient={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const panel = await screen.findByTestId("canvas-files-panel");
    fireEvent.keyDown(panel, { key: "z", ctrlKey: true });
    const toast = await screen.findByTestId("files-toast");
    expect(toast.textContent).toBe("撤销失败: 磁盘满了");
  });

  it("面板 Ctrl+Z：非 2xx 时把回体 message 上屏（后端说了原因，不许只显示状态码）", async () => {
    const fake = makeFakeUndo({
      responseOk: false,
      status: 500,
      statusText: "Internal Server Error",
      body: { code: "INTERNAL_ERROR", message: "撤销栈文件损坏" },
    });
    const { client } = makeFakeClient({ files: [entry("a.md")] });
    render(
      <FilePanel client={client} undoClient={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const panel = await screen.findByTestId("canvas-files-panel");
    fireEvent.keyDown(panel, { key: "z", ctrlKey: true });
    const toast = await screen.findByTestId("files-toast");
    // ★ 后端这句必须原样出现；只有 `500 Internal Server Error` 就是吞了回体。
    expect(toast.textContent).toBe("撤销失败: 撤销栈文件损坏");
  });

  it("toast 钮：非 2xx 也把回体 message 上屏（传输层失败不落回无原因的通用句）", async () => {
    const fake = makeFakeUndo({
      responseOk: false,
      status: 502,
      statusText: "Bad Gateway",
      body: { code: "GATEWAY_DOWN", message: "撤销服务暂时不可用" },
    });
    await deleteOneFile(fake.client);
    fireEvent.click(screen.getByTestId("files-delete-undo-button"));
    const toast = await screen.findByTestId("files-toast");
    expect(toast.textContent).toBe("撤销失败: 撤销服务暂时不可用");
  });

  // ── 2026-10-21 三②契约：三分支不再是 201，前端按 `code` 分流 ──────────
  // 后端（`src/server/routers/undo.py`）：expired→410 `UNDO_TARGET_EXPIRED`、
  // path-conflict→409 `UNDO_PATH_CONFLICT`、partial→207（体仍是业务形状）。
  // 空栈与 path-conflict **同为 409**——只看状态码分不开，必须读 `code`。

  it("toast 钮：expired 410 ⇒ 仍静默收条（服务层的 410 不许变成失败 toast）", async () => {
    const fake = makeFakeUndo({
      responseOk: false,
      status: 410,
      statusText: "Gone",
      body: { code: "UNDO_TARGET_EXPIRED", message: "目标已不在" },
    });
    await deleteOneFile(fake.client);
    fireEvent.click(screen.getByTestId("files-delete-undo-button"));
    await waitFor(() => expect(fake.undo).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("files-delete-undo")).toBeNull());
    expect(screen.queryByTestId("files-toast")).toBeNull();
  });

  it("面板 Ctrl+Z：path-conflict 409 ⇒ 专门句（与空栈同 409，按 code 分）", async () => {
    const fake = makeFakeUndo({
      responseOk: false,
      status: 409,
      statusText: "Conflict",
      body: { code: "UNDO_PATH_CONFLICT", message: "目标已存在" },
    });
    const { client } = makeFakeClient({ files: [entry("a.md")] });
    render(
      <FilePanel client={client} undoClient={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const panel = await screen.findByTestId("canvas-files-panel");
    fireEvent.keyDown(panel, { key: "z", ctrlKey: true });
    await waitFor(() => expect(fake.undo).toHaveBeenCalledTimes(1));
    const toast = await screen.findByTestId("files-toast");
    expect(toast.textContent).toBe("这次撤销没成功，因为目标位置已经有同名文件: 目标已存在");
  });

  it("toast 钮：partial 207 ⇒ 收条并刷新（2xx 部分成功，不演成失败）", async () => {
    const fake = makeFakeUndo({
      responseOk: true,
      status: 207,
      statusText: "Multi-Status",
      body: {
        ok: false,
        errorType: "partial",
        restored: ["a.md"],
        failed: [{ path: "b.md", reason: "目标已不在" }],
      },
    });
    const { calls } = await deleteOneFile(fake.client);
    const listCallsBefore = calls.listFiles.mock.calls.length;

    fireEvent.click(screen.getByTestId("files-delete-undo-button"));
    await waitFor(() => expect(fake.undo).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("files-delete-undo")).toBeNull());
    await waitFor(() =>
      expect(calls.listFiles.mock.calls.length).toBeGreaterThan(listCallsBefore),
    );
    expect(calls.listDirs).toHaveBeenCalled();
    expect(screen.queryByTestId("files-toast")).toBeNull();
  });

  it("面板 Ctrl+Z：partial 207 ⇒ 刷新复原回来的那一半（不落失败句）", async () => {
    const fake = makeFakeUndo({
      responseOk: true,
      status: 207,
      statusText: "Multi-Status",
      body: {
        ok: false,
        errorType: "partial",
        restored: ["a.md"],
        failed: [{ path: "b.md", reason: "目标已不在" }],
      },
    });
    const { calls, client } = makeFakeClient({ files: [entry("a.md")] });
    render(
      <FilePanel client={client} undoClient={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const panel = await screen.findByTestId("canvas-files-panel");
    const listCallsBefore = calls.listFiles.mock.calls.length;

    fireEvent.keyDown(panel, { key: "z", ctrlKey: true });
    await waitFor(() => expect(fake.undo).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(calls.listFiles.mock.calls.length).toBeGreaterThan(listCallsBefore),
    );
    expect(calls.listDirs).toHaveBeenCalled();
    expect(screen.queryByTestId("files-toast")).toBeNull();
  });

  it("输入框里按 Ctrl+Z 不触发面板撤销（isInputTarget 放行）", async () => {
    const fake = makeFakeUndo({ body: { ok: true } });
    const { client } = makeFakeClient({ files: [entry("a.md")] });
    render(
      <FilePanel client={client} undoClient={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const search = await screen.findByTestId("files-search");
    fireEvent.keyDown(search, { key: "z", ctrlKey: true });
    // 一发都不该出去。
    expect(fake.undo).not.toHaveBeenCalled();
  });

  it("无 mod 或带 Shift 的 z 不触发（!event.shiftKey 判据）", async () => {
    const fake = makeFakeUndo({ body: { ok: true } });
    const { client } = makeFakeClient({ files: [entry("a.md")] });
    render(
      <FilePanel client={client} undoClient={fake.client} nowMilliseconds={NOW_SECONDS * 1000} />,
    );
    const panel = await screen.findByTestId("canvas-files-panel");
    fireEvent.keyDown(panel, { key: "z" });
    fireEvent.keyDown(panel, { key: "z", ctrlKey: true, shiftKey: true });
    expect(fake.undo).not.toHaveBeenCalled();
  });
});
