/** UX-09（2026-11-02）：项目文件表的人话显示层——类型/大小/预览 URL 的契约。
 *
 * 依据＝审计 §5.5「类型显示『图片／视频／音频／文本』，大小显示 KB/MB/GB；
 * 原始字节、完整路径放详情或 title」「图片与视频可增加小缩略图；
 * 没有缩略图时用一致的媒体图标，不使用无意义占位纹理」。
 *
 * 红测先写：模块尚不存在，导入即红。
 */

import { describe, expect, it } from "vitest";

import {
  FILE_KIND_LABELS,
  describeFileKind,
  filePreviewKind,
  filePreviewUrl,
  fileViewerUrl,
  formatHumanFileSize,
} from "./projectFileDisplay";

describe("describeFileKind（类型人话化）", () => {
  it("四类媒体映射：image/video/audio/text", () => {
    expect(describeFileKind("image")).toBe("图片");
    expect(describeFileKind("video")).toBe("视频");
    expect(describeFileKind("audio")).toBe("音频");
    expect(describeFileKind("text")).toBe("文本");
  });

  it("大小写与空白：IMAGE / ' image ' 同档", () => {
    expect(describeFileKind("IMAGE")).toBe("图片");
    expect(describeFileKind(" image ")).toBe("图片");
  });

  it("未知类型原样上屏（不编造类别）", () => {
    expect(describeFileKind("mesh")).toBe("mesh");
  });

  it("空值回空串（格子由调用方回退「—」）", () => {
    expect(describeFileKind("")).toBe("");
    expect(describeFileKind("   ")).toBe("");
  });

  it("标签表覆盖四类（唯一事实来源）", () => {
    expect(FILE_KIND_LABELS.image).toBe("图片");
    expect(FILE_KIND_LABELS.video).toBe("视频");
    expect(FILE_KIND_LABELS.audio).toBe("音频");
    expect(FILE_KIND_LABELS.text).toBe("文本");
  });
});

describe("formatHumanFileSize（KB/MB/GB，原始字节留 title）", () => {
  it("<1KB 仍按字节", () => {
    expect(formatHumanFileSize(512)).toBe("512 B");
    expect(formatHumanFileSize(0)).toBe("0 B");
  });

  it("KB 档保留一位小数", () => {
    expect(formatHumanFileSize(1024)).toBe("1 KB");
    expect(formatHumanFileSize(832769)).toBe("813.3 KB");
  });

  it("MB / GB 档", () => {
    expect(formatHumanFileSize(1385768)).toBe("1.3 MB");
    expect(formatHumanFileSize(1024 * 1024 * 1024 * 2.5)).toBe("2.5 GB");
  });

  it("坏值回空串（不编 0、不抛）", () => {
    expect(formatHumanFileSize(undefined)).toBe("");
    expect(formatHumanFileSize(null)).toBe("");
    expect(formatHumanFileSize(Number.NaN)).toBe("");
    expect(formatHumanFileSize(Number.POSITIVE_INFINITY)).toBe("");
    expect(formatHumanFileSize(-5)).toBe("");
  });
});

describe("filePreviewKind（缩略图/图标语义）", () => {
  it("四类媒体各自归档", () => {
    expect(filePreviewKind("image")).toBe("image");
    expect(filePreviewKind("video")).toBe("video");
    expect(filePreviewKind("audio")).toBe("audio");
    expect(filePreviewKind("text")).toBe("text");
  });

  it("未知档归 file（一致媒体图标，不用无意义占位）", () => {
    expect(filePreviewKind("mesh")).toBe("file");
    expect(filePreviewKind("")).toBe("file");
  });
});

describe("filePreviewUrl（图片/视频才出缩略图 URL）", () => {
  it("★ P-347：相对图片走 /files/{path}（?w= 由 PreviewImage 追加），相对视频走 /api/thumbnail", () => {
    // 真栈订正（2026-11-10）：`thumbnailUrl` 件头明写「图片不要用本口（图片走
    // `/files/?w=`）」——图片缩略图走 thumbnail 口会 400，视频走它才是 200。
    expect(filePreviewUrl("output_files/a b.png", "image")).toBe(
      "/canvas-api/files/output_files/a%20b.png",
    );
    expect(filePreviewUrl("output_files/v/x.mp4", "video")).toBe(
      "/canvas-api/api/thumbnail/output_files/v/x.mp4",
    );
  });

  it("★ P-347 防回归：绝对路径仍走 /api/local-file?path=（编码）", () => {
    expect(filePreviewUrl("D:/素材/a b.png", "image")).toContain("/api/local-file?path=");
    expect(filePreviewUrl("D:/素材/a b.png", "image")).toContain("a%20b.png");
    expect(filePreviewUrl("D:/v/x.mp4", "video")).toContain("x.mp4");
    expect(filePreviewUrl("D:/v/x.mp4", "video")).toContain("/api/local-file?path=");
  });

  it("音频/文本/未知不出缩略图（回 undefined，用图标兜底）", () => {
    expect(filePreviewUrl("D:/a.mp3", "audio")).toBeUndefined();
    expect(filePreviewUrl("D:/a.txt", "text")).toBeUndefined();
    expect(filePreviewUrl("D:/a.bin", "mesh")).toBeUndefined();
  });

  it("空路径回 undefined（不拼坏 URL）", () => {
    expect(filePreviewUrl("", "image")).toBeUndefined();
    expect(filePreviewUrl("   ", "image")).toBeUndefined();
  });
});

describe("fileViewerUrl（点开查看用的原件 URL）", () => {
  it("★ P-347：工作区相对路径走 /files/{path}（原件、支持 Range，视频可播）", () => {
    expect(fileViewerUrl("output_files/comfyui/x/片 子.mp4")).toBe(
      "/canvas-api/files/output_files/comfyui/x/%E7%89%87%20%E5%AD%90.mp4",
    );
    expect(fileViewerUrl("output_files/a.png")).toBe(
      "/canvas-api/files/output_files/a.png",
    );
  });

  it("★ P-347 防回归：绝对路径仍走 /api/local-file?path=；UNC 也算绝对", () => {
    expect(fileViewerUrl("D:/ws/a.png")).toBe(
      `/canvas-api/api/local-file?path=${encodeURIComponent("D:/ws/a.png")}`,
    );
    expect(fileViewerUrl("\\\\server\\share\\a.png")).toContain("/api/local-file?path=");
  });

  it("空路径回 undefined（不拼坏 URL）", () => {
    expect(fileViewerUrl("")).toBeUndefined();
    expect(fileViewerUrl("   ")).toBeUndefined();
  });
});
