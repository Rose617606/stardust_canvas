/** 全屏编辑器内的文本版本工具条（包10 枪3）—— `useTextVersionPanel` 的
 * `toolbarButtons`＋ `TextVersionHistoryMenu`
 * ＋ `NameTextVersionDialog`的接线契约。
 *
 * | 本件钉的格 | 实读坐标 |
 * |---|---|
 * | 两件钮（历史下拉触发钮／保存钮）在场 | |
 * | 无 path ⇒ 版本面整体不出现（available 判据） | （`available = !!textVersions && !!path`） |
 * | 保存体带 path+nodeId | |
 * | 存前冲草稿（flushBeforeSave 先于保存） | |
 * | 无改动禁用保存（title 换「没有新的修改」） | ＋ |
 * | 「当前」标只在 index0 且不脏 | ＋ |
 * | 空态「暂无历史版本」 | |
 * | 命名对话框（确认＝PATCH title/note/noteSource） | |
 * | 保存成功通知带「命名」动作 | |
 * | 保存失败 alert「保存版本失败」 | |
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import {
  useTextVersionEditorPanel,
  type UseTextVersionEditorPanelOptions,
} from "./TextVersionEditorToolbar";
import { useTextDocumentDirty } from "./textVersionDirty";
import type { TextVersionsClient } from "./textVersionsApi";
import type { TextVersionRow } from "./textVersionConstants";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const TRIGGER_SELECTOR = '[data-action-ui-id="canvas-text-version-history"]';
const SAVE_SELECTOR = '[data-action-ui-id="canvas-text-version-save"]';
const RENAME_SELECTOR = '[data-action-ui-id="canvas-text-version-rename"]';
const DIALOG_SELECTOR = '[data-action-ui-id="canvas-text-version-dialog"]';

function version(overrides: Partial<TextVersionRow> = {}): TextVersionRow {
  return {
    id: "v-1",
    assetId: "a-1",
    seq: 1,
    title: "",
    note: "",
    noteSource: "manual",
    contentHash: "hash-1",
    contentBytes: 12,
    storedBytes: 10,
    codec: "zstd",
    storageKind: "full",
    objectState: "present",
    origin: "initial",
    pinned: false,
    createdAt: 1760000000000,
    ...overrides,
  };
}

function quota() {
  return {
    documentStoredBytes: 10,
    workspaceStoredBytes: 10,
    workspaceQuotaExceeded: false,
    maxPerDocument: 50,
  };
}

function makeClient(overrides: Partial<TextVersionsClient> = {}): TextVersionsClient {
  return {
    listVersions: vi.fn(async () => ({
      versions: [version({ id: "v-2", title: "二稿", origin: "manual", contentHash: "hash-2" })],
      quota: quota(),
    })),
    saveVersion: vi.fn(async () => ({
      ok: true,
      version: version({ id: "v-3", origin: "manual" }),
      deduped: false,
      prunedIds: [],
      quota: quota(),
    })),
    summarizeVersion: vi.fn(async () => ({
      title: "初始版本",
      note: "全文 12 字节",
      wholeDocument: true,
    })),
    readVersionContent: vi.fn(),
    diffVersion: vi.fn(),
    restoreVersion: vi.fn(),
    materializeVersion: vi.fn(),
    updateVersion: vi.fn(async () => version({ id: "v-2", title: "新标题" })),
    removeVersion: vi.fn(async () => ({ ok: true })),
    ...overrides,
  } as TextVersionsClient;
}

/** 期望的 sha256 十六进制（与 `stubDigest` 配对：必须是**合法十六进制**——stub 按 hex
 * 解字节，非 hex 的 parseInt 会折成 0，往返对不上）。 */
const NOT_DIRTY_HEX = "ab".padEnd(64, "0"); // ＝「当前正文没变」的那份哈希
const DIRTY_HEX = "cd".padEnd(64, "0"); // ＝ 与版本哈希不同的那一份

/** 装 sha256（jsdom 不一定给 `crypto.subtle`；脏值基线同步那一格要它）。 */
function stubDigest(digestOf: (text: string) => string): void {
  vi.stubGlobal("crypto", {
    subtle: {
      digest: async (_algorithm: string, data: ArrayBuffer) => {
        const view = new Uint8Array(data);
        const text = String.fromCharCode(...Array.from(view));
        const hex = digestOf(text).padEnd(64, "0").slice(0, 64);
        return Uint8Array.from(hex.match(/.{2}/g)!.map((pair) => Number.parseInt(pair, 16))).buffer;
      },
    },
  });
}

/** 挂钩子的夹具件（hook 不能裸渲染；面板回体里两块 JSX 原样上屏）。
 * 脏值账本由夹具持有——与生产接线同构（TextFullscreen 里也是编辑器建账本传进钩子）。 */
function Harness(props: UseTextVersionEditorPanelOptions) {
  const dirty = useTextDocumentDirty();
  const panel = useTextVersionEditorPanel({ ...props, dirty });
  return (
    <div>
      {panel.toolbarButtons}
      {panel.dialog}
    </div>
  );
}

function renderToolbar(options: Partial<UseTextVersionEditorPanelOptions> = {}) {
  // 缺省一套文档身份（path+nodeId）；「无 path」那格显式传 undefined 覆盖。
  return render(<Harness path="散文.md" nodeId="n-1" {...options} />);
}

function openMenu(): void {
  fireEvent.keyDown(screen.getByTestId("canvas-text-version-history-trigger"), { key: "Enter" });
}

async function findInDocument(selector: string): Promise<HTMLElement> {
  return waitFor(() => {
    const el = document.querySelector(selector);
    expect(el, selector).not.toBeNull();
    return el as HTMLElement;
  });
}

/**
 * 等"挂载后第一轮异步"落地：清单取数 → 脏值对账。
 *
 * ★ Why 必须有它（2026-10-13 实测踩出来的）：保存钮**初始就是 enabled**
 * （没有版本时 `shouldDisableVersionSave` 回 false）——所以
 * `waitFor(() => expect(el.disabled).toBe(false))` 在**第一次尝试就 resolve**，
 * 点击发生在 `refresh()`/`useVersionBaselineDirtySync` 那批 state 更新 flush **之前**，
 * 此时 `fireEvent.click` 的 onClick **不派发**（实测：`saveVersion` 零调用、
 * `role=alert` 零出现、按钮 fiber 与 props 却都在）。三个保存类用例都栽在这。
 * 判据要等到**真条件**（清单已拉）再让出一次事件循环。
 */
async function settle(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

function saveButtonElement(): HTMLButtonElement {
  const el = document.querySelector(SAVE_SELECTOR) as HTMLButtonElement | null;
  if (!el) throw new Error(`保存钮不在 DOM 里：${SAVE_SELECTOR}`);
  return el;
}

describe("TextVersionEditorToolbar：工具条两件钮", () => {
  it("有 path ⇒ 触发钮＋保存钮在场；清单按 path 拉", async () => {
    const client = makeClient();
    renderToolbar({ client, getContent: () => "正文" });

    expect(document.querySelector(TRIGGER_SELECTOR)).not.toBeNull();
    expect(document.querySelector(SAVE_SELECTOR)).not.toBeNull();
    await waitFor(() => expect(client.listVersions).toHaveBeenCalledWith({ path: "散文.md" }));
  });

  it("无 path ⇒ 版本面整体不出现，也不发清单请求（available 判据）", async () => {
    const client = makeClient();
    renderToolbar({ client, path: undefined });

    expect(document.querySelector(TRIGGER_SELECTOR)).toBeNull();
    expect(document.querySelector(SAVE_SELECTOR)).toBeNull();
    expect(client.listVersions).not.toHaveBeenCalled();
  });
});

describe("TextVersionEditorToolbar：保存", () => {
  it("保存体带 path+nodeId；flushBeforeSave 先于保存被 await", async () => {
    stubDigest(() => DIRTY_HEX); // 与最新版 hash 不同 ⇒ 不禁用
    const client = makeClient();
    const order: string[] = [];
    const flushBeforeSave = vi.fn(async () => {
      order.push("flush");
    });
    const realSave = client.saveVersion as unknown as (
      request: Parameters<TextVersionsClient["saveVersion"]>[0],
    ) => ReturnType<TextVersionsClient["saveVersion"]>;
    client.saveVersion = vi.fn(async (request) => {
      order.push("save");
      return realSave(request);
    });

    renderToolbar({ client, flushBeforeSave, getContent: () => "正文" });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());
    await settle();
    // 等脏值对账把按钮判成"有改动"（hash 与最新版不同 ⇒ 不禁用）。
    await waitFor(() => expect(saveButtonElement().disabled).toBe(false));

    fireEvent.click(saveButtonElement());
    await waitFor(() => expect(client.saveVersion).toHaveBeenCalled());
    expect(client.saveVersion).toHaveBeenCalledWith({ path: "散文.md", nodeId: "n-1" });
    expect(order).toEqual(["flush", "save"]);
  });

  it("无改动禁用：当前正文哈希＝最新版 contentHash ⇒ disabled ＋ title「没有新的修改」", async () => {
    stubDigest(() => NOT_DIRTY_HEX);
    const client = makeClient({
      listVersions: vi.fn(async () => ({
        versions: [version({ id: "v-2", contentHash: NOT_DIRTY_HEX })],
        quota: quota(),
      })),
    });
    renderToolbar({ client, getContent: () => "正文" });

    await waitFor(() => {
      const el = document.querySelector(SAVE_SELECTOR) as HTMLButtonElement | null;
      expect(el, "保存钮没挂上").not.toBeNull();
      expect(el!.disabled).toBe(true);
      expect(el!.getAttribute("title")).toBe("没有新的修改");
    });
  });

  it("有改动放开：title「保存版本」；保存失败 ⇒ alert「保存版本失败」", async () => {
    stubDigest(() => DIRTY_HEX);
    const client = makeClient({
      saveVersion: vi.fn(async () => {
        throw new Error("network down");
      }),
    });
    renderToolbar({ client, getContent: () => "正文" });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());
    await settle();
    await waitFor(() => expect(saveButtonElement().disabled).toBe(false));
    expect(saveButtonElement().getAttribute("title")).toBe("保存版本");

    fireEvent.click(saveButtonElement());
    expect(await screen.findByRole("alert")).toHaveTextContent("保存版本失败");
  });

  it("保存成功 ⇒ status 通知「已保存版本」带「命名」动作，点开命名对话框", async () => {
    stubDigest(() => DIRTY_HEX);
    const client = makeClient();
    renderToolbar({ client, getContent: () => "正文" });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());
    await settle();
    await waitFor(() => expect(saveButtonElement().disabled).toBe(false));
    fireEvent.click(saveButtonElement());

    const notice = await screen.findByRole("status");
    expect(notice).toHaveTextContent("已保存版本");
    fireEvent.click(screen.getByTestId("canvas-text-version-notice-rename"));
    await findInDocument(DIALOG_SELECTOR);
    // 通知里的命名 → 对的是刚存的那一版（toast action：setNamingId(saved.id)）
    fireEvent.click(await findInDocument('[data-action-ui-id="canvas-text-version-confirm"]'));
    await waitFor(() =>
      expect(client.updateVersion).toHaveBeenCalledWith("v-3", {
        title: "",
        note: "",
        noteSource: "manual",
      }),
    );
  });
});

describe("TextVersionEditorToolbar：历史下拉", () => {
  it("菜单里是版本列表：标签／备注／时间／命名钮；index0 带「当前」标", async () => {
    stubDigest(() => NOT_DIRTY_HEX); // ＝最新版哈希 ⇒ 不脏 ⇒ 显示「当前」
    const client = makeClient({
      listVersions: vi.fn(async () => ({
        versions: [
          version({ id: "v-2", title: "二稿", note: "改了开头", origin: "manual", contentHash: NOT_DIRTY_HEX }),
          version({ id: "v-1", title: "", origin: "initial" }),
        ],
        quota: quota(),
      })),
    });
    renderToolbar({ client, getContent: () => "正文" });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());

    openMenu();
    await findInDocument('[data-slot="dropdown-menu-content"]');
    expect(document.querySelector('[data-slot="dropdown-menu-content"]')!.textContent).toContain(
      "二稿",
    );
    expect(document.querySelector('[data-slot="dropdown-menu-content"]')!.textContent).toContain(
      "改了开头",
    );
    // 位置＝长度−下标：最新（下标0）是「版本 2」、最早是「版本 1」（初始版本）
    expect(document.querySelector('[data-slot="dropdown-menu-content"]')!.textContent).toContain(
      "初始版本",
    );
    expect(document.querySelectorAll(RENAME_SELECTOR).length).toBe(2);
    expect(screen.getByText("当前")).toBeInTheDocument();
  });

  it("空清单 ⇒ 空态「暂无历史版本」；保存钮仍可点（首版要能存）", async () => {
    stubDigest(() => NOT_DIRTY_HEX);
    const client = makeClient({
      listVersions: vi.fn(async () => ({ versions: [], quota: quota() })),
    });
    renderToolbar({ client, getContent: () => "正文" });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());

    openMenu();
    expect(await screen.findByText("暂无历史版本")).toBeInTheDocument();
    const saveButton = document.querySelector(SAVE_SELECTOR) as HTMLButtonElement;
    expect(saveButton.disabled).toBe(false);
  });

  it("脏了 ⇒ index0 不带「当前」标（shouldShowCurrentVersionTag）", async () => {
    stubDigest(() => DIRTY_HEX); // 与最新版 hash 不同 ⇒ 脏 ⇒「当前」标不显示
    const client = makeClient();
    renderToolbar({ client, getContent: () => "正文" });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());

    openMenu();
    await findInDocument('[data-slot="dropdown-menu-content"]');
    expect(screen.queryByText("当前")).toBeNull();
  });
});

describe("TextVersionEditorToolbar：命名对话框", () => {
  it("菜单行「命名」→ 开对话框；确认＝PATCH {title, note, noteSource}", async () => {
    stubDigest(() => DIRTY_HEX);
    const client = makeClient();
    renderToolbar({ client, getContent: () => "正文" });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());

    openMenu();
    const renameButton = await findInDocument(RENAME_SELECTOR);
    fireEvent.click(renameButton);

    const titleInput = (await findInDocument(
      '[data-action-ui-id="canvas-text-version-title"]',
    )) as HTMLInputElement;
    expect(document.querySelector(DIALOG_SELECTOR)!.textContent).toContain("命名版本");
    // 标题输入的 placeholder＝该版当前标签（fallbackLabel）
    expect(titleInput.getAttribute("placeholder")).toBe("二稿");

    fireEvent.change(titleInput, { target: { value: "定稿" } });
    fireEvent.click(await findInDocument('[data-action-ui-id="canvas-text-version-confirm"]'));
    await waitFor(() =>
      expect(client.updateVersion).toHaveBeenCalledWith("v-2", {
        title: "定稿",
        note: "",
        noteSource: "manual",
      }),
    );
  });

  it("AI 一键填写 ⇒ summarize 带 path+versionId；成功回填标题与备注（noteSource=ai）", async () => {
    stubDigest(() => DIRTY_HEX);
    const client = makeClient();
    renderToolbar({ client, getContent: () => "正文" });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());

    openMenu();
    fireEvent.click(await findInDocument(RENAME_SELECTOR));
    fireEvent.click(await findInDocument('[data-action-ui-id="canvas-text-version-ai-note"]'));

    await waitFor(() =>
      expect(client.summarizeVersion).toHaveBeenCalledWith({
        path: "散文.md",
        versionId: "v-2",
      }),
    );
    await waitFor(() => {
      const titleInput = document.querySelector(
        '[data-action-ui-id="canvas-text-version-title"]',
      ) as HTMLInputElement;
      expect(titleInput.value).toBe("初始版本");
      const noteInput = document.querySelector(
        '[data-action-ui-id="canvas-text-version-note"]',
      ) as HTMLTextAreaElement;
      expect(noteInput.value).toBe("全文 12 字节");
    });
  });
});

/** 版本面板入口（新增）：宿主传了回调才在历史下拉里出现，未传时 DOM 与旧形状一致。 */
describe("TextVersionEditorToolbar：版本面板入口（新增）", () => {
  it("传 onOpenVersionPanel ⇒ 下拉里出现「打开版本面板」动作；点它＝先收下拉再回调", async () => {
    stubDigest(() => DIRTY_HEX);
    const client = makeClient();
    const onOpenVersionPanel = vi.fn();
    renderToolbar({ client, getContent: () => "正文", onOpenVersionPanel });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());

    openMenu();
    const action = await findInDocument('[data-testid="canvas-text-version-panel-open"]');
    expect(action).toHaveTextContent("打开版本面板");
    expect(action.getAttribute("data-action-ui-id")).toBe("canvas-text-version-panel");

    fireEvent.click(action);
    expect(onOpenVersionPanel).toHaveBeenCalledTimes(1);
    // 先收下拉：动作点完，下拉内容不该还挂在 DOM 上。
    await waitFor(() =>
      expect(document.querySelector('[data-slot="dropdown-menu-content"]')).toBeNull(),
    );
  });

  it("未传 onOpenVersionPanel ⇒ 菜单里没有该动作；既有行内动作照旧", async () => {
    stubDigest(() => DIRTY_HEX);
    const client = makeClient();
    renderToolbar({ client, getContent: () => "正文" });
    await waitFor(() => expect(client.listVersions).toHaveBeenCalled());

    openMenu();
    await findInDocument('[data-slot="dropdown-menu-content"]');
    expect(document.querySelector('[data-testid="canvas-text-version-panel-open"]')).toBeNull();
    expect(document.querySelector('[data-action-ui-id="canvas-text-version-panel"]')).toBeNull();
    // 既有形状不变：默认清单一行 ⇒ 一枚行内「命名」钮。
    expect(document.querySelectorAll(RENAME_SELECTOR).length).toBe(1);
  });
});

describe("TextVersionEditorToolbar：清单请求乱序（stale 守卫，补测）", () => {
  it("慢旧回体晚到不覆盖新回体：先 resolve 后发的快请求，再 resolve 先发的慢请求，最终列表仍是最新那次", async () => {
    type ListResult = Awaited<ReturnType<TextVersionsClient["listVersions"]>>;
    const calls: { path: string | undefined; settle: (value: ListResult) => void }[] = [];
    stubDigest(() => NOT_DIRTY_HEX);

    const client = makeClient({
      listVersions: vi.fn(
        (request: { assetId?: string; path?: string }) =>
          new Promise<ListResult>((resolve) => {
            calls.push({ path: request.path, settle: resolve });
          }),
      ) as unknown as TextVersionsClient["listVersions"],
    });

    const view = renderToolbar({ client, getContent: () => "正文" });
    // 第一次（慢）已发出并挂起。
    await waitFor(() => expect(calls.length).toBe(1));
    expect(calls[0]!.path).toBe("散文.md");

    // 换 path ⇒ refresh 身份变化 ⇒ 第二次（快）发出；此时 A 仍未落地。
    view.rerender(
      <Harness path="诗.md" nodeId="n-1" client={client} getContent={() => "正文"} />,
    );
    await waitFor(() => expect(calls.length).toBe(2));
    expect(calls[1]!.path).toBe("诗.md");

    // 先落 B（新列表）。
    await act(async () => {
      calls[1]!.settle({ versions: [version({ id: "v-new", title: "新列表" })], quota: quota() });
    });
    openMenu();
    const menu = await findInDocument('[data-slot="dropdown-menu-content"]');
    await waitFor(() => expect(menu.textContent).toContain("新列表"));

    // 再落 A（旧列表，晚到）：stale 但不得覆盖 B。
    await act(async () => {
      calls[0]!.settle({ versions: [version({ id: "v-old", title: "旧列表" })], quota: quota() });
    });
    await settle();

    const menuAfter = document.querySelector('[data-slot="dropdown-menu-content"]')!;
    expect(menuAfter.textContent).toContain("新列表");
    expect(menuAfter.textContent).not.toContain("旧列表");
    expect(client.listVersions).toHaveBeenCalledTimes(2);
    // 晚到的旧回体是被丢弃，不是报错。
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
