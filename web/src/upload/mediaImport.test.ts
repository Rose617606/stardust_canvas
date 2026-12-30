/** `mediaImport` 的单测 —— 期望值来自后端契约（`files_import.py` 的 `import_external`／
 * `import_urls` 出网与"逐条失败不炸批"）与 A1 的既有口径（`reused` 那格不当失败报）。
 *
 * 这一件是 H2/H3 的主链：解析 → 导入口 → 逐条建卡 → **拉一次**画布。
 * 桩只给两样：`MediaLibrary`（假）＋ `refresh`（假）——被测的是中间那条链。
 */

import { describe, expect, it, vi } from "vitest";
import type { CanvasRefreshFn } from "../canvas/canvasRefresh";
import type { MediaLibrary } from "./mediaLibrary";
import {
  MEDIA_IMPORT_EMPTY_MESSAGE,
  parseImportEntries,
  runMediaImport,
} from "./mediaImport";
import { MAX_IMPORT_ENTRIES } from "./uploadConstants";

function makeLibrary(overrides: Partial<MediaLibrary> = {}): MediaLibrary {
  let nextNodeId = 1;
  return {
    listAssets: vi.fn(async () => []),
    uploadFile: vi.fn(async () => ({ relative: "x", path: "x", staged: false })),
    createMediaNode: vi.fn(async () => ({
      nodeId: `node-${nextNodeId++}`,
      assetId: "a1",
      assetType: "image",
      reused: false,
    })),
    importExternal: vi.fn(async (paths: readonly string[]) => ({
      imported: paths.map((path, index) => ({ assetId: `a${index}`, path })),
      errors: [],
    })),
    importUrls: vi.fn(async () => ({ imported: [], errors: [] })),
    ...overrides,
  };
}

function makeRefresh(changed = true): CanvasRefreshFn & { mock: { calls: unknown[] } } {
  return vi.fn(async () => changed) as unknown as CanvasRefreshFn & { mock: { calls: unknown[] } };
}

const POSITION = { x: 200, y: 151 };

describe("parseImportEntries", () => {
  it("按行切、去首尾空白、丢空行、去重（保持原序）", () => {
    expect(parseImportEntries("  D:\\a.png \r\n\n D:\\b.png\nD:\\a.png\n  ")).toEqual([
      "D:\\a.png",
      "D:\\b.png",
    ]);
  });

  it("超上限（后端 @ArrayMaxSize(100)）当场挡，报错里带数", () => {
    const tooMany = Array.from({ length: MAX_IMPORT_ENTRIES + 1 }, (_v, i) => `D:\\f${i}.png`);
    expect(() => parseImportEntries(tooMany.join("\n"))).toThrow(
      new RegExp(String(MAX_IMPORT_ENTRIES)),
    );
  });
});

describe("runMediaImport", () => {
  it("H2 一路：导入口收 paths → 逐条建卡（落点级联错开）→ **只拉一次**画布", async () => {
    const library = makeLibrary();
    const refresh = makeRefresh(true);

    const count = await runMediaImport({
      mode: "external",
      text: "D:\\a.png\nD:\\b.png",
      library,
      refresh,
      position: POSITION,
    });

    expect(count).toBe(2);
    expect(library.importExternal).toHaveBeenCalledWith(["D:\\a.png", "D:\\b.png"]);
    expect(library.importUrls).not.toHaveBeenCalled();
    expect(library.createMediaNode).toHaveBeenCalledTimes(2);
    expect(library.createMediaNode).toHaveBeenNthCalledWith(1, {
      assetPath: "D:\\a.png",
      position: POSITION,
    });
    // 级联：第二张往右下让一格（不走网格落位——登记见报告第 4 栏）。
    expect(library.createMediaNode).toHaveBeenNthCalledWith(2, {
      assetPath: "D:\\b.png",
      position: { x: POSITION.x + 24, y: POSITION.y + 24 },
    });
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("H3 一路：走的 importUrls", async () => {
    const library = makeLibrary({
      importUrls: vi.fn(async (urls: readonly string[]) => ({
        imported: urls.map((url) => ({ assetId: "a1", path: "a.png", url })),
        errors: [],
      })),
    });
    const refresh = makeRefresh(true);

    await runMediaImport({
      mode: "url",
      text: "https://example.com/a.png",
      library,
      refresh,
      position: POSITION,
    });

    expect(library.importUrls).toHaveBeenCalledWith(["https://example.com/a.png"]);
    expect(library.importExternal).not.toHaveBeenCalled();
  });

  it("空文本：不发网、抛原话", async () => {
    const library = makeLibrary();
    await expect(
      runMediaImport({ mode: "external", text: "  \n \n", library, refresh: makeRefresh(), position: POSITION }),
    ).rejects.toThrow(MEDIA_IMPORT_EMPTY_MESSAGE);
    expect(library.importExternal).not.toHaveBeenCalled();
  });

  it("一条都没进来：抛（带后端第一条 errors 的原话）", async () => {
    const library = makeLibrary({
      importExternal: vi.fn(async () => ({
        imported: [],
        errors: [{ path: "D:\\gone.png", error: "No such file or directory" }],
      })),
    });

    await expect(
      runMediaImport({ mode: "external", text: "D:\\gone.png", library, refresh: makeRefresh(), position: POSITION }),
    ).rejects.toThrow(/一条也没导进来：D:\\gone\.png——No such file or directory/);
    expect(library.createMediaNode).not.toHaveBeenCalled();
  });

  it("★ 部分失败：卡先建好、画布先刷新，**再抛**（已导入的不许白丢、失败必须看得见）", async () => {
    const library = makeLibrary({
      importExternal: vi.fn(async () => ({
        imported: [{ assetId: "a1", path: "D:\\ok.png" }],
        errors: [{ path: "D:\\bad.png", error: "Path must be absolute" }],
      })),
    });
    const refresh = makeRefresh(true);

    await expect(
      runMediaImport({
        mode: "external",
        text: "D:\\ok.png\nD:\\bad.png",
        library,
        refresh,
        position: POSITION,
      }),
    ).rejects.toThrow(/导入了 1 个，另有 1 个失败：D:\\bad\.png——Path must be absolute/);

    expect(library.createMediaNode).toHaveBeenCalledTimes(1);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("建好但画布没读回来：抛「已经在画布上…别重复点」（与 A1 同一句话）", async () => {
    const library = makeLibrary();
    const refresh = vi.fn(async () => {
      throw new Error("connection refused");
    }) as unknown as CanvasRefreshFn;

    await expect(
      runMediaImport({ mode: "external", text: "D:\\a.png", library, refresh, position: POSITION }),
    ).rejects.toThrow(/已经在画布上（node-1），但画布这次没读回来：connection refused/);
  });

  it("非 reused 且画布没变：抛「拉回来的画布里没有它」", async () => {
    const library = makeLibrary();
    await expect(
      runMediaImport({
        mode: "external",
        text: "D:\\a.png",
        library,
        refresh: makeRefresh(false),
        position: POSITION,
      }),
    ).rejects.toThrow(/已经建好（node-1），但拉回来的画布里没有它/);
  });

  it("★ 多张一起建、画布却没变（都非 reused）：照样报「已经建好」（不是只看单张）", async () => {
    const library = makeLibrary();

    await expect(
      runMediaImport({
        mode: "external",
        text: "D:\\a.png\nD:\\b.png",
        library,
        refresh: makeRefresh(false),
        position: POSITION,
      }),
    ).rejects.toThrow(/媒体卡已经建好（node-1、node-2）/);
    expect(library.createMediaNode).toHaveBeenCalledTimes(2);
  });

  it("幂等命中（reused）且画布没变：**不是**失败（与 A1 同一条判断）", async () => {
    const library = makeLibrary({
      createMediaNode: vi.fn(async () => ({
        nodeId: "node-1",
        assetId: "a1",
        assetType: "image",
        reused: true,
      })),
    });

    await expect(
      runMediaImport({
        mode: "external",
        text: "D:\\a.png",
        library,
        refresh: makeRefresh(false),
        position: POSITION,
      }),
    ).resolves.toBe(1);
  });
});
