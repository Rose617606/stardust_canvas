/** LUT 库管理面（A11）。期望值的两条来源（**不是照我们的实现反推的**）：
 *
 * ① **那几个交互逐行**（打包产物中的 `ColorAdjustDialog`，按组件名可搜）：
 *    - 导入：点「导入」钮 → 隐藏 `input[type=file][accept=".cube"]` → 选完文件
 *      `importLut(file)` → **再 `listLuts()` 重拉**；
 *    - 删除：**`window.confirm("删除该 LUT？")`** 挡一道 → `deleteLut(name)` →
 *      **再 `listLuts()` 重拉**；
 *    - 删除钮**只对"我的 LUT"渲染**（预设那一支没有它，只对 `userLuts` 才发）；
 *    - 预设显示名走 `presetDisplayName`（去 `.cube` 后缀查表、查不到回原名）；
 *    - 失败两句文案 `导入 LUT 失败`／`删除 LUT 失败`，逐字。
 * ② **我方后端四条口的形状**（`src/server/routers/luts.py`）。
 *
 * ★ 本面的**三处我方加法**：顶栏式标题／分组小标题／「看内容」展开——库管理面是本仓
 * 新增的一层（后端有独立的库 API）。逐条登记见报告栏 4。
 */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LutsApiError, type LutsClient } from "./lutsApi";
import type { LutEntry } from "./lutsConstants";
import { LutLibraryPanel } from "./LutLibraryPanel";

afterEach(cleanup);

const PRESET: LutEntry = {
  name: "01_Portrait_Warm.cube",
  sizeBytes: 1024,
  mtime: 1_700_000_000_000,
  isPreset: true,
};

const MINE: LutEntry = { name: "我的调色.cube", sizeBytes: 2048, mtime: 1_700_000_001_000 };

interface StubOptions {
  list?: LutEntry[];
  importResult?: { name: string };
  content?: string;
  failList?: boolean;
  failImport?: boolean;
  failDelete?: boolean;
  failContent?: boolean;
}

function makeClient(options: StubOptions = {}) {
  let list = options.list ?? [PRESET, MINE];
  const listLuts = vi.fn(async () => {
    if (options.failList) throw new LutsApiError(500, "LUT_INTERNAL", "boom");
    return list;
  });
  const importLut = vi.fn(async (file: File) => {
    if (options.failImport) throw new LutsApiError(400, "LUT_FILE_REQUIRED", "file is required");
    const name = options.importResult?.name ?? file.name;
    list = [...list, { name, sizeBytes: file.size, mtime: 1_700_000_002_000 }];
    return { name };
  });
  const loadLutContent = vi.fn(async () => {
    if (options.failContent) throw new LutsApiError(400, "LUT_NOT_FOUND", "LUT not found: x.cube");
    return options.content ?? "LUT_3D_SIZE 2\n0 0 0\n1 1 1\n";
  });
  const deleteLut = vi.fn(async (name: string) => {
    if (options.failDelete) {
      throw new LutsApiError(403, "LUT_PRESET_IMMUTABLE", "Built-in LUT presets cannot be deleted");
    }
    list = list.filter((entry) => entry.name !== name);
  });
  const client: LutsClient = { listLuts, importLut, loadLutContent, deleteLut };
  return { client, listLuts, importLut, loadLutContent, deleteLut };
}

describe("LutLibraryPanel：拉列表", () => {
  it("挂上就拉一次；两个分组各自上屏（预设按显示名、我的 LUT 按原名）", async () => {
    const { client, listLuts } = makeClient();
    render(<LutLibraryPanel client={client} />);

    expect(await screen.findByText("人像 · 暖色")).toBeTruthy();
    expect(screen.getByText("预设")).toBeTruthy();
    expect(screen.getByText("我的 LUT")).toBeTruthy();
    // 预设项在界面上**不显示文件名**——显示的是映射后的名字（`presetDisplayName`）。
    expect(screen.queryByText("01_Portrait_Warm.cube")).toBeNull();
    // 工作区件照原名出。
    expect(screen.getByText("我的调色.cube")).toBeTruthy();
    expect(listLuts).toHaveBeenCalledTimes(1);
  });

  it("拉失败 ⇒ role=alert 出声（不静默），且不装作「空库」", async () => {
    const { client } = makeClient({ failList: true });
    render(<LutLibraryPanel client={client} />);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("加载 LUT 列表失败");
    expect(screen.queryByText("这个库现在是空的（既没有预设，也没有导入的）。")).toBeNull();
  });

  it("回体空 ⇒ 空态文案（预设也没有时会走到这里）", async () => {
    const { client } = makeClient({ list: [] });
    render(<LutLibraryPanel client={client} />);

    expect(await screen.findByText("这个库现在是空的（既没有预设，也没有导入的）。")).toBeTruthy();
  });
});

describe("LutLibraryPanel：导入（四步流程）", () => {
  it("点导入 → 文件选择器只要 .cube → 选中即 importLut(file)，随后重拉列表并把新条目上屏", async () => {
    const { client, importLut, listLuts } = makeClient();
    render(<LutLibraryPanel client={client} />);
    await screen.findByText("人像 · 暖色");

    const input = screen.getByTestId("lut-file-input") as HTMLInputElement;
    expect(input.getAttribute("accept")).toBe(".cube");
    fireEvent.click(screen.getByTestId("image-color-adjust.lut-import"));

    const file = new File(["LUT_3D_SIZE 2\n"], "新导入.cube", { type: "application/octet-stream" });
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => expect(importLut).toHaveBeenCalledTimes(1));
    expect(importLut.mock.calls[0]?.[0]).toBe(file);
    // 逐字：导入成功后**再 listLuts() 重拉**。
    await waitFor(() => expect(listLuts).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("新导入.cube")).toBeTruthy();
  });

  it("导入失败 ⇒ role=alert ＋ 逐字「导入 LUT 失败」", async () => {
    const { client } = makeClient({ failImport: true });
    render(<LutLibraryPanel client={client} />);
    await screen.findByText("人像 · 暖色");

    const input = screen.getByTestId("lut-file-input") as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(["x"], "坏.cube", { type: "application/octet-stream" })] },
    });

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("导入 LUT 未成功");
    expect(alert.textContent).toContain("file is required");
  });
});

describe("LutLibraryPanel：删除（确认框先挡一道）", () => {
  it("删除钮只对「我的 LUT」渲染——预设那一支没有它（只发 userLuts）", async () => {
    const { client } = makeClient();
    render(<LutLibraryPanel client={client} />);
    await screen.findByText("人像 · 暖色");

    expect(screen.getAllByLabelText("删除")).toHaveLength(1);
    expect(screen.getByLabelText("删除").closest("[data-lut-row]")?.getAttribute("data-lut-row")).toBe(
      "我的调色.cube",
    );
  });

  it("确认框文案逐字「删除该 LUT？」；确认 ⇒ deleteLut(name) ＋ 重拉，条目消失", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    const { client, deleteLut, listLuts } = makeClient();
    render(<LutLibraryPanel client={client} />);
    await screen.findByText("人像 · 暖色");

    fireEvent.click(screen.getByLabelText("删除"));

    expect(confirmSpy).toHaveBeenCalledWith("确定删除该 LUT？");
    await waitFor(() => expect(deleteLut).toHaveBeenCalledWith("我的调色.cube"));
    await waitFor(() => expect(listLuts).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText("我的调色.cube")).toBeNull());
    confirmSpy.mockRestore();
  });

  it("删除成功后出现「已删除 · 撤销」条（P-23）", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    const { client } = makeClient();
    render(<LutLibraryPanel client={client} />);
    await screen.findByText("人像 · 暖色");

    fireEvent.click(screen.getByLabelText("删除"));

    await waitFor(() => expect(screen.getByTestId("lut-delete-undo")).toBeTruthy());
    expect(screen.getByTestId("lut-delete-undo-button")).toBeTruthy();
    confirmSpy.mockRestore();
  });

  it("取消确认 ⇒ 一个请求都不发（直接 return）", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { client, deleteLut, listLuts } = makeClient();
    render(<LutLibraryPanel client={client} />);
    await screen.findByText("人像 · 暖色");

    fireEvent.click(screen.getByLabelText("删除"));

    expect(deleteLut).not.toHaveBeenCalled();
    expect(listLuts).toHaveBeenCalledTimes(1);
    confirmSpy.mockRestore();
  });

  it("删除失败 ⇒ role=alert ＋ 逐字「删除 LUT 失败」", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    const { client } = makeClient({ failDelete: true });
    render(<LutLibraryPanel client={client} />);
    await screen.findByText("人像 · 暖色");

    fireEvent.click(screen.getByLabelText("删除"));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("删除 LUT 未成功");
    expect(alert.textContent).toContain("Built-in LUT presets cannot be deleted");
    confirmSpy.mockRestore();
  });
});

describe("LutLibraryPanel：看内容（F-26 的唯一界面消费点；我方加法，登记）", () => {
  it("点「看内容」⇒ loadLutContent(name)，.cube 文本上屏；再点收起", async () => {
    const { client, loadLutContent } = makeClient({ content: "LUT_3D_SIZE 2\n0.5 0.5 0.5\n" });
    render(<LutLibraryPanel client={client} />);
    await screen.findByText("人像 · 暖色");

    fireEvent.click(screen.getByTestId("lut-content-01_Portrait_Warm.cube"));

    await waitFor(() => expect(loadLutContent).toHaveBeenCalledWith("01_Portrait_Warm.cube"));
    const box = await screen.findByTestId("lut-content-text-01_Portrait_Warm.cube");
    expect(box.textContent).toContain("LUT_3D_SIZE 2");

    fireEvent.click(screen.getByTestId("lut-content-01_Portrait_Warm.cube"));
    await waitFor(() =>
      expect(screen.queryByTestId("lut-content-text-01_Portrait_Warm.cube")).toBeNull(),
    );
  });

  it("读内容失败 ⇒ role=alert（原句来自后端：`LUT not found: <名>`）", async () => {
    const { client } = makeClient({ failContent: true });
    render(<LutLibraryPanel client={client} />);
    await screen.findByText("人像 · 暖色");

    fireEvent.click(screen.getByTestId("lut-content-01_Portrait_Warm.cube"));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("LUT not found: x.cube");
  });
});
