/** `mediaKinds` 的单测 —— 期望值全部来自实读 bundle，不是我们发明的。
 *
 * 坐标（沿用仓库约定）：`B:行号` = `压缩归档`
 * （21MB 主 bundle，行号按 `split("\n")` 数，纪律 #63）。
 */

import { describe, expect, it } from "vitest";
import type { AssetIndexEntry } from "../tags/assetIndex";
import {
  MEDIA_KIND_ACCEPT,
  MEDIA_KIND_LABELS,
  MEDIA_KINDS,
  fileMatchesAccept,
  mediaAssetsForKind,
} from "./mediaKinds";

describe("mediaKinds", () => {
  it("三支与标签逐字（取自语言包）", () => {
    expect([...MEDIA_KINDS]).toEqual(["image", "video", "audio"]);
    expect(MEDIA_KIND_LABELS.image).toBe("图片");
    expect(MEDIA_KIND_LABELS.video).toBe("视频");
    expect(MEDIA_KIND_LABELS.audio).toBe("音频");
  });

  it("accept 串逐字（`MEDIA_FILE_ACCEPT`）", () => {
    expect(MEDIA_KIND_ACCEPT.image).toBe(".png,.jpg,.jpeg,.webp,.gif,.bmp,.heic,.heif");
    expect(MEDIA_KIND_ACCEPT.video).toBe(".mp4,.mov,.avi,.mkv,.webm");
    expect(MEDIA_KIND_ACCEPT.audio).toBe(".mp3,.wav,.aac,.flac,.ogg,.m4a");
  });

  describe("fileMatchesAccept（逐字）", () => {
    const accept = MEDIA_KIND_ACCEPT.image;

    it("空 accept 放行一切；`*/*` 也放行", () => {
      expect(fileMatchesAccept({ name: "a.bin", type: "" }, "")).toBe(true);
      expect(fileMatchesAccept({ name: "a.bin", type: "" }, "  ")).toBe(true);
      expect(fileMatchesAccept({ name: "a.bin", type: "application/octet-stream" }, "*/*")).toBe(true);
    });

    it("扩展名 token（`.png`）按后缀比、大小写不敏感", () => {
      expect(fileMatchesAccept({ name: "PHOTO.PNG", type: "" }, accept)).toBe(true);
      expect(fileMatchesAccept({ name: "photo.png", type: "" }, accept)).toBe(true);
      expect(fileMatchesAccept({ name: "photo.mp4", type: "" }, accept)).toBe(false);
    });

    it("mime token：`image/*` 按前缀，具体 mime 按等值", () => {
      expect(fileMatchesAccept({ name: "x", type: "image/webp" }, "image/*")).toBe(true);
      expect(fileMatchesAccept({ name: "x", type: "video/mp4" }, "image/*")).toBe(false);
      expect(fileMatchesAccept({ name: "x", type: "image/png" }, "image/png")).toBe(true);
      expect(fileMatchesAccept({ name: "x", type: "image/png" }, "image/jpeg")).toBe(false);
    });
  });

  describe("mediaAssetsForKind（过滤那一半）", () => {
    const assets = [
      { id: "a1", path: "image/zeta.png", type: "image", name: "zeta.png" },
      { id: "a2", path: "image/alpha.png", type: "image", name: "alpha.png" },
      { id: "a3", path: "video/clip.mp4", type: "video", name: "clip.mp4" },
      { id: "a4", path: "audio/tone.mp3", type: "audio", name: "tone.mp3" },
      { id: "a5", path: "note.md", type: "text", name: "note.md" },
      { id: "a6", path: "image/alpha.png", type: "image", name: "alpha.png" }, // 同 path 的第二行
    ];

    it("只留该类型的行；按 name 排序；同 path 只留第一行", () => {
      expect(mediaAssetsForKind(assets, "image")).toEqual([
        { assetId: "a2", path: "image/alpha.png", name: "alpha.png" },
        { assetId: "a1", path: "image/zeta.png", name: "zeta.png" },
      ]);
      expect(mediaAssetsForKind(assets, "video")).toEqual([
        { assetId: "a3", path: "video/clip.mp4", name: "clip.mp4" },
      ]);
      expect(mediaAssetsForKind(assets, "audio")).toEqual([
        { assetId: "a4", path: "audio/tone.mp3", name: "tone.mp3" },
      ]);
    });

    it("type 不是这三支的行一律不进（text / file 都不行）", () => {
      expect(mediaAssetsForKind(assets, "image").some((row) => row.path === "note.md")).toBe(false);
      expect(mediaAssetsForKind([{ id: "x", path: "x.bin", type: "file" } as AssetIndexEntry], "image")).toEqual([]);
    });

    it("name 缺席时回落到 path 的最后一段（不空着一格）", () => {
      expect(mediaAssetsForKind([{ id: "x", path: "image/no-name.png", type: "image" } as AssetIndexEntry], "image")).toEqual([
        { assetId: "x", path: "image/no-name.png", name: "no-name.png" },
      ]);
    });

    it("path 缺席 / 空串的行不算候选（没有 assetPath 就建不了卡）", () => {
      expect(mediaAssetsForKind([{ id: "x", type: "image", name: "x.png" } as AssetIndexEntry], "image")).toEqual([]);
      expect(mediaAssetsForKind([{ id: "x", path: "", type: "image", name: "x.png" } as AssetIndexEntry], "image")).toEqual([]);
    });
  });
});
