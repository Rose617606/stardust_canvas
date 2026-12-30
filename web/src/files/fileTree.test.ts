/** 文件面板的**纯逻辑**（不进 DOM 的那一半）。
 *
 * 期望值出处（逐条）：
 * - 名字闸＝后端 `src/canvas/file_ops.py` 的 `validate_new_name`（trim 用 `trim_text`，
 *   空白集与画布前端一致；见 `canvas/prune.py`）＋ `files_read.py` 的 `_check_conflicts_dto_first_message`；
 * - 扩展名表＝后端 `canvas/media_file_types.py` 的 `EXT_TYPE_MAP`；
 * - 目录树＝后端 `files_read_service.py` 的 `list_dirs`（全目录、含空目录、工作区相对 POSIX）
 *   ＋ `list_files`（`{files, folders}`，folders 只有**顶层**一段）。
 */

import { describe, expect, it } from "vitest";
import {
  WORKSPACE_ROOT_PATH,
  baseNameOf,
  buildWorkspaceTree,
  detectFileKind,
  formatFileSize,
  formatFileAge,
  jsTrim,
  joinWorkspacePath,
  parentPathOf,
  validateEntryName,
} from "./fileTree";

describe("路径算术（工作区相对、正斜杠）", () => {
  it("parentPathOf：根下那一层回根（空串），不是 undefined", () => {
    expect(parentPathOf("a.md")).toBe(WORKSPACE_ROOT_PATH);
    expect(parentPathOf("sub/a.md")).toBe("sub");
    expect(parentPathOf("sub/deep/a.md")).toBe("sub/deep");
  });

  it("baseNameOf：取最后一段", () => {
    expect(baseNameOf("a.md")).toBe("a.md");
    expect(baseNameOf("sub/deep/a.md")).toBe("a.md");
  });

  it("joinWorkspacePath：根下不加斜杠，子目录才加", () => {
    expect(joinWorkspacePath(WORKSPACE_ROOT_PATH, "a.md")).toBe("a.md");
    expect(joinWorkspacePath("sub", "a.md")).toBe("sub/a.md");
    expect(joinWorkspacePath("sub/deep", "a.md")).toBe("sub/deep/a.md");
  });

  it("P-40：含 \\ 的路径先归一再切（Windows 后端出口的旧形状）", () => {
    expect(parentPathOf("sub\\deep\\a.md")).toBe("sub/deep");
    expect(baseNameOf("sub\\deep\\a.md")).toBe("a.md");
    expect(parentPathOf("a.md")).toBe(WORKSPACE_ROOT_PATH);
    expect(joinWorkspacePath("sub\\deep", "a.md")).toBe("sub/deep/a.md");
  });
});

describe("名字闸（照后端 validate_new_name 的两个拒绝格）", () => {
  it("jsTrim：剥首尾空白，且剥 BOM（JS trim 语义，Python strip 不剥 \\uFEFF）", () => {
    expect(jsTrim("  a.md  ")).toBe("a.md");
    expect(jsTrim("﻿a.md")).toBe("a.md");
    expect(jsTrim("\t\n a.md \r\n")).toBe("a.md");
  });

  it("空名（trim 后）→ 挡下", () => {
    expect(validateEntryName("")).not.toBeNull();
    expect(validateEntryName("   ")).not.toBeNull();
    expect(validateEntryName("﻿")).not.toBeNull();
  });

  it("含 / 或 \\ 或 NUL → 挡下（后端同一对判据）", () => {
    expect(validateEntryName("a/b")).not.toBeNull();
    expect(validateEntryName("a\\b")).not.toBeNull();
    expect(validateEntryName("a\0b")).not.toBeNull();
  });

  it("合法名 → null（含全角、点开头、带空格）", () => {
    expect(validateEntryName("正常名.md")).toBeNull();
    expect(validateEntryName(".hidden")).toBeNull();
    expect(validateEntryName("a b.md")).toBeNull();
    expect(validateEntryName("  a b.md  ")).toBeNull();
  });
});

describe("扩展名 → 业务类型（逐字照后端 MEDIA_EXTENSIONS 表）", () => {
  it("四类与 fallback", () => {
    expect(detectFileKind("a.png")).toBe("image");
    expect(detectFileKind("a.mp4")).toBe("video");
    expect(detectFileKind("a.mp3")).toBe("audio");
    expect(detectFileKind("a.md")).toBe("text");
    expect(detectFileKind("a.pdf")).toBe("file");
    expect(detectFileKind("a.unknown")).toBe("file");
    expect(detectFileKind("noext")).toBe("file");
  });

  it("大写扩展名也算（后端 .lower() 后查表）", () => {
    expect(detectFileKind("A.PNG")).toBe("image");
  });
});

describe("目录树（folders 是全部目录 / files 只带顶层段）", () => {
  const files = [
    { name: "root.md", path: "root.md", type: "text", folder: "", size: 3, url: "/files/root.md", mtime: 100 },
    { name: "a.png", path: "sub/a.png", type: "image", folder: "sub", size: 5, url: "/files/sub/a.png", mtime: 200 },
    { name: "b.md", path: "sub/deep/b.md", type: "text", folder: "sub", size: 7, url: "/files/sub/deep/b.md", mtime: 300 },
  ];

  it("空目录也在树里（list_dirs 的意义）；同层**保持后端给的序**，前端不重排", () => {
    const tree = buildWorkspaceTree(files, ["sub", "sub/deep", "empty"]);
    const names = tree.children.filter((node) => node.kind === "folder").map((node) => node.name);
    // 后端 `list_dirs` 是深度优先游走序（`files_read_service.py`）——
    // 前端再排一次就多一套口径（排序归后端 `sort` 管，见下面那条）。
    expect(names).toEqual(["sub", "empty"]);
    const sub = tree.children.find((node) => node.name === "sub");
    expect(sub?.children.filter((node) => node.kind === "folder").map((node) => node.name)).toEqual([
      "deep",
    ]);
    expect(sub?.children.map((node) => node.name)).toEqual(["deep", "a.png"]);
    const deep = sub?.children.find((node) => node.name === "deep");
    // 文件夹在前、文件在后；同名同层不会混
    expect(deep?.children.map((node) => `${node.kind}:${node.name}`)).toEqual(["file:b.md"]);
  });

  it("根上的文件挂根，深度从 0 起", () => {
    const tree = buildWorkspaceTree(files, ["sub", "sub/deep"]);
    expect(tree.kind).toBe("folder");
    expect(tree.path).toBe(WORKSPACE_ROOT_PATH);
    const rootFile = tree.children.find((node) => node.name === "root.md");
    expect(rootFile?.kind).toBe("file");
    expect(rootFile?.depth).toBe(0);
    const deepFile = tree.children
      .find((node) => node.name === "sub")
      ?.children.find((node) => node.name === "deep")
      ?.children.find((node) => node.name === "b.md");
    expect(deepFile?.depth).toBe(2);
  });

  it("files 里有而 dirs 里没有的中间目录，照样补出来（不丢文件）", () => {
    const tree = buildWorkspaceTree(files, []);
    const sub = tree.children.find((node) => node.name === "sub");
    expect(sub?.kind).toBe("folder");
    expect(
      sub?.children.find((node) => node.name === "deep")?.children[0].name,
    ).toBe("b.md");
  });

  it("P-40：反斜杠路径的文件挂进正确目录，不在根上", () => {
    const windowsShaped = [
      {
        name: "inner.jpg",
        path: "folder\\inner.jpg",
        type: "image",
        folder: "folder",
        size: 1,
        url: "",
        mtime: 1,
      },
    ];
    const tree = buildWorkspaceTree(windowsShaped, []);

    expect(tree.children.find((node) => node.name === "inner.jpg")).toBeUndefined();
    const folder = tree.children.find((node) => node.name === "folder");
    expect(folder?.kind).toBe("folder");
    expect(folder?.children[0]?.kind).toBe("file");
    expect(folder?.children[0]?.path).toBe("folder/inner.jpg");
  });

  it("文件按传入序保留（排序归后端 sort 管，前端不再排一次）", () => {
    const two = [
      { name: "z.md", path: "z.md", type: "text", folder: "", size: 1, url: "", mtime: 1 },
      { name: "a.md", path: "a.md", type: "text", folder: "", size: 1, url: "", mtime: 2 },
    ];
    const tree = buildWorkspaceTree(two, []);
    expect(tree.children.map((node) => node.name)).toEqual(["z.md", "a.md"]);
  });
});

describe("上屏小件", () => {
  it("formatFileSize：B/KB/MB 三档", () => {
    expect(formatFileSize(0)).toBe("0 B");
    expect(formatFileSize(999)).toBe("999 B");
    expect(formatFileSize(1024)).toBe("1.0 KB");
    expect(formatFileSize(1024 * 1024 * 3)).toBe("3.0 MB");
  });

  it("formatFileAge：照 i18n 键的档位（justNow/minutesAgo/hoursAgo/daysAgo）", () => {
    const now = 1_700_000_000_000;
    expect(formatFileAge(now / 1000, now)).toBe("刚刚");
    expect(formatFileAge(now / 1000 - 120, now)).toBe("2 分钟前");
    expect(formatFileAge(now / 1000 - 3600 * 3, now)).toBe("3 小时前");
    expect(formatFileAge(now / 1000 - 86400 * 2, now)).toBe("2 天前");
  });
});
