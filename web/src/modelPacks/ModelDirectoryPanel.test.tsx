/** 模型目录面板（P-435）——单根 UI：只显示当前模型目录，选文件夹即切换。
 *
 * 钉死：
 * ① 只有一个「模型目录」卡，无 saved/defaults/detected/手动输入；
 * ② 「更改目录」拿到系统回执后**立即 POST set-active**，成功提示要重启应用；
 * ③ 「恢复默认」走 set-active useDefault；
 * ④ 失败 role=alert、busy 两个动作都禁用；
 * ⑤ 不吐绝对路径；
 * ⑥ 老配置对齐提示只由快照带一次。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ModelDirectoryApiError, type ModelDirectoryClient } from "./modelDirectoryApi";
import { ModelDirectoryPanel } from "./ModelDirectoryPanel";
import {
  MODEL_DIRECTORY_ACTIVE_MISSING,
  MODEL_DIRECTORY_DEFAULT_HINT,
  MODEL_DIRECTORY_NOTICE_ALIGNED,
  MODEL_DIRECTORY_RESTART_NOTE,
  modelDirectoryNoticeText,
  modelDirectorySwitchedHint,
  type ModelActiveDirectory,
  type ModelDirectoriesSnapshot,
} from "./modelDirectoryConstants";

const ACTIVE: ModelActiveDirectory = {
  displayName: "Models（M 盘）",
  source: "user",
  exists: true,
  fileCount: 3,
  categoryCount: 2,
  notice: null,
};

function snapshot(
  overrides: Partial<ModelDirectoriesSnapshot> = {},
  active: Partial<ModelActiveDirectory> = {},
): ModelDirectoriesSnapshot {
  return {
    schemaVersion: 2,
    active: { ...ACTIVE, ...active },
    ...overrides,
  };
}

function fakeClient(overrides: Partial<ModelDirectoryClient> = {}): ModelDirectoryClient {
  return {
    getDirectories: vi.fn(async () => snapshot()),
    updateDirectories: vi.fn(async () => snapshot()),
    setActive: vi.fn(async () => snapshot({}, { displayName: "Models（M 盘）" })),
    setActiveDefault: vi.fn(async () =>
      snapshot({}, { displayName: "产品默认", source: "default", exists: false }),
    ),
    ...overrides,
  };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  delete (window as Window & { stardustDesktop?: unknown }).stardustDesktop;
});

describe("ModelDirectoryPanel：单根 UI", () => {
  it("挂载即读：只有一张「模型目录」卡，旧三组与手动输入都不在", async () => {
    render(<ModelDirectoryPanel client={fakeClient()} />);

    expect(screen.getByRole("status").textContent).toContain("正在读取模型目录");
    const card = await screen.findByTestId("model-active-directory");
    expect(card).toHaveTextContent("Models（M 盘）");
    expect(card).toHaveTextContent("你选择的");
    expect(screen.getByTestId("model-active-exists")).toHaveTextContent(
      "检出 3 个模型文件（2 类）",
    );
    for (const old of [
      "model-directory-saved",
      "model-directory-defaults",
      "model-directory-detected",
      "model-directory-input",
      "model-directory-add",
    ]) {
      expect(screen.queryByTestId(old)).toBeNull();
    }
  });

  it("常驻重启说明：文案含「重启」「生效」，且不承诺即时生效", async () => {
    render(<ModelDirectoryPanel client={fakeClient()} />);
    await screen.findByTestId("model-active-directory");

    const note = screen.getByTestId("model-directory-restart-note");
    expect(note.textContent).toBe(MODEL_DIRECTORY_RESTART_NOTE);
    expect(note.textContent).not.toMatch(/即时生效|立即生效|马上生效/);
  });

  it("「更改目录」选到文件夹 → 立即 POST setActive，成功 note 提示重启", async () => {
    const client = fakeClient({
      setActive: vi.fn(async () =>
        snapshot({}, { displayName: "NewModels（E 盘）" }),
      ),
    });
    (window as Window & { stardustDesktop?: unknown }).stardustDesktop = {
      pickDirectory: async () => "E:\\NewModels",
    };
    render(<ModelDirectoryPanel client={client} />);
    await screen.findByTestId("model-active-directory");

    fireEvent.click(screen.getByTestId("model-active-pick"));

    await waitFor(() =>
      expect(client.setActive).toHaveBeenCalledWith("E:\\NewModels"),
    );
    expect(await screen.findByTestId("model-active-note")).toHaveTextContent(
      modelDirectorySwitchedHint("NewModels（E 盘）"),
    );
    expect(screen.getByTestId("model-active-note").textContent).toContain("重启应用");
    expect(screen.getByTestId("model-active-name")).toHaveTextContent("NewModels（E 盘）");
  });

  it("「恢复默认」→ POST setActiveDefault，成功 note 用默认文案", async () => {
    const client = fakeClient();
    render(<ModelDirectoryPanel client={client} />);
    await screen.findByTestId("model-active-directory");

    fireEvent.click(screen.getByTestId("model-active-use-default"));

    await waitFor(() => expect(client.setActiveDefault).toHaveBeenCalledTimes(1));
    expect(await screen.findByTestId("model-active-note")).toHaveTextContent(
      MODEL_DIRECTORY_DEFAULT_HINT,
    );
    expect(screen.getByTestId("model-active-name")).toHaveTextContent("产品默认");
    expect(screen.getByTestId("model-active-source")).toHaveTextContent("产品默认");
  });

  it("切换失败：role=alert 亮人话，卡片与当前值保留", async () => {
    const client = fakeClient({
      setActive: vi.fn(async () => {
        throw new ModelDirectoryApiError(
          400,
          "active-directory-not-writable",
          "这个目录不可写，请换一个目录。",
        );
      }),
    });
    (window as Window & { stardustDesktop?: unknown }).stardustDesktop = {
      pickDirectory: async () => "E:\\ReadOnly",
    };
    render(<ModelDirectoryPanel client={client} />);
    await screen.findByTestId("model-active-directory");

    fireEvent.click(screen.getByTestId("model-active-pick"));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("不可写");
    expect(screen.getByTestId("model-active-name")).toHaveTextContent("Models（M 盘）");
  });

  it("busy：请求未回来时「更改目录」「恢复默认」都禁用，回来后恢复", async () => {
    let resolveActive: (value: ModelDirectoriesSnapshot) => void = () => {};
    const pending = new Promise<ModelDirectoriesSnapshot>((resolve) => {
      resolveActive = resolve;
    });
    const client = fakeClient({ setActive: vi.fn(() => pending) });
    (window as Window & { stardustDesktop?: unknown }).stardustDesktop = {
      pickDirectory: async () => "E:\\NewModels",
    };
    render(<ModelDirectoryPanel client={client} />);
    await screen.findByTestId("model-active-directory");

    fireEvent.click(screen.getByTestId("model-active-pick"));

    await waitFor(() => expect(screen.getByTestId("model-active-use-default")).toBeDisabled());
    expect(screen.getByTestId("model-active-pick")).toBeDisabled();

    resolveActive(snapshot({}, { displayName: "NewModels（E 盘）" }));
    await waitFor(() =>
      expect(screen.getByTestId("model-active-use-default")).not.toBeDisabled(),
    );
  });

  it("快照带对齐提示：显示一次人话", async () => {
    const client = fakeClient({
      getDirectories: vi.fn(async () =>
        snapshot({}, { notice: MODEL_DIRECTORY_NOTICE_ALIGNED }),
      ),
    });
    render(<ModelDirectoryPanel client={client} />);

    const note = await screen.findByTestId("model-active-note");
    expect(note).toHaveTextContent(
      modelDirectoryNoticeText(MODEL_DIRECTORY_NOTICE_ALIGNED) ?? "",
    );
    expect(note.textContent).toContain("对齐一次");
  });

  it("不吐绝对路径：只显示友好名/目录名", async () => {
    render(<ModelDirectoryPanel client={fakeClient()} />);
    const card = await screen.findByTestId("model-active-directory");

    expect(card.textContent).not.toContain("D:\\");
    expect(card.textContent).not.toContain("C:\\");
    expect(card.textContent).not.toContain(":\\Models");
  });

  it("根目录不可用：明说不可用，不拿 0 个文件冒充空目录", async () => {
    const client = fakeClient({
      getDirectories: vi.fn(async () =>
        snapshot({}, { exists: false, fileCount: 0, categoryCount: 0 }),
      ),
    });
    render(<ModelDirectoryPanel client={client} />);

    expect(await screen.findByTestId("model-active-exists")).toHaveTextContent(
      MODEL_DIRECTORY_ACTIVE_MISSING,
    );
  });

  it("旧网关（无 active）：降级隐藏 active 卡，只留一句说明", async () => {
    const client = fakeClient({
      getDirectories: vi.fn(async () => ({ schemaVersion: 1, active: null })),
    });
    render(<ModelDirectoryPanel client={client} />);

    expect(await screen.findByTestId("model-active-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("model-active-directory")).toBeNull();
  });

  it("读取失败：role=alert 可重试，不清成空白", async () => {
    const getDirectories = vi
      .fn<ModelDirectoryClient["getDirectories"]>()
      .mockRejectedValueOnce(new Error("network down"))
      .mockResolvedValueOnce(snapshot());
    render(<ModelDirectoryPanel client={fakeClient({ getDirectories })} />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/读取模型目录失败/);
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() => expect(screen.getByTestId("model-active-directory")).toBeInTheDocument());
  });
});
