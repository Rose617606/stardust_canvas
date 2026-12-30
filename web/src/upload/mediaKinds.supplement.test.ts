/** mediaKinds 的补充直测（accept token 分类与清单去重管道的边缘格）。
 *
 * 主测试覆盖三种基本 token 与清单四规则；本件补：
 * - token 形态边界：大小写、空白、混合顺序、无点后缀、mime 通配边界；
 * - 清单去重：同 path 首行优先（即使后面一行名字不同）、排序与输入顺序无关。
 */

import { describe, expect, it } from "vitest";
import type { AssetIndexEntry } from "../tags/assetIndex";
import { fileMatchesAccept, mediaAssetsForKind } from "./mediaKinds";

describe("fileMatchesAccept：token 形态边界", () => {
  it("空 accept（含全空白）放行一切；`*/*` 也放行", () => {
    expect(fileMatchesAccept({ name: "a.bin", type: "" }, undefined)).toBe(true);
    expect(fileMatchesAccept({ name: "a.bin", type: "" }, "")).toBe(true);
    expect(fileMatchesAccept({ name: "a.bin", type: "" }, "   ")).toBe(true);
    expect(fileMatchesAccept({ name: "a.bin", type: "" }, "*/*")).toBe(true);
  });

  it("`*/*` 之外不把带星 token 当通配（`*` 按 mime 等值判）", () => {
    expect(fileMatchesAccept({ name: "x", type: "image/png" }, "*")).toBe(false);
    expect(fileMatchesAccept({ name: "x", type: "*" }, "*")).toBe(true);
  });

  it("混合 token 按顺序任一命中即放行（扩展名与 mime 混写）", () => {
    const accept = " .PNG , image/* ,application/pdf ";
    expect(fileMatchesAccept({ name: "a.png", type: "" }, accept)).toBe(true);
    expect(fileMatchesAccept({ name: "a.bin", type: "image/webp" }, accept)).toBe(true);
    expect(fileMatchesAccept({ name: "a.bin", type: "application/pdf" }, accept)).toBe(true);
    expect(fileMatchesAccept({ name: "a.bin", type: "video/mp4" }, accept)).toBe(false);
  });

  it("不带点的后缀 token 按 mime 等值判，不按文件名后缀", () => {
    expect(fileMatchesAccept({ name: "photo.png", type: "" }, "png")).toBe(false);
    expect(fileMatchesAccept({ name: "x", type: "png" }, "png")).toBe(true);
  });

  it("mime 前缀只按 `type/` 比；空 mime 不命中前缀", () => {
    expect(fileMatchesAccept({ name: "x", type: "image/" }, "image/*")).toBe(true);
    expect(fileMatchesAccept({ name: "x", type: "" }, "image/*")).toBe(false);
  });

  it("token 间空项被丢弃，不产生空判据", () => {
    expect(fileMatchesAccept({ name: "a.png", type: "" }, ",, .png ,,")).toBe(true);
    expect(fileMatchesAccept({ name: "a.bin", type: "" }, ",")).toBe(false);
  });
});

function asset(entry: Partial<AssetIndexEntry> & { id: string }): AssetIndexEntry {
  return entry as AssetIndexEntry;
}

describe("mediaAssetsForKind：去重与排序", () => {
  it("同 path 只留第一行（第二行名字不同也不顶掉）", () => {
    const rows = mediaAssetsForKind(
      [
        asset({ id: "first", path: "media/x.png", type: "image", name: "甲" }),
        asset({ id: "second", path: "media/x.png", type: "image", name: "乙" }),
      ],
      "image",
    );
    expect(rows).toEqual([{ assetId: "first", path: "media/x.png", name: "甲" }]);
  });

  it("排序按显示名 localeCompare，与输入顺序无关", () => {
    const rows = mediaAssetsForKind(
      [
        asset({ id: "b", path: "media/b.png", type: "image", name: "b" }),
        asset({ id: "a", path: "media/a.png", type: "image", name: "a" }),
      ],
      "image",
    );
    expect(rows.map((row) => row.name)).toEqual(["a", "b"]);
  });

  it("type 必须逐字等于目标支（大小写不同不算）", () => {
    const rows = mediaAssetsForKind(
      [asset({ id: "x", path: "media/x.png", type: "Image" as never, name: "x" })],
      "image",
    );
    expect(rows).toEqual([]);
  });

  it("空 name 回落 path 最后一段；path 末尾斜杠时回落整串", () => {
    const rows = mediaAssetsForKind(
      [
        asset({ id: "x", path: "media/名字.png", type: "image", name: "" }),
        asset({ id: "y", path: "media/", type: "image", name: "" }),
      ],
      "image",
    );
    expect(rows.map((row) => row.name).sort()).toEqual(["media/", "名字.png"]);
  });
});
