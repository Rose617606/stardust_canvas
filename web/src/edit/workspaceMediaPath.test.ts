import { describe, expect, it } from "vitest";

import { isWorkspaceRelativeMediaPath } from "./workspaceMediaPath";

describe("isWorkspaceRelativeMediaPath · 路径穿越判据", () => {
  it.each(["a/../b", "../x", "x/..", "..", "a/..b/c"])(
    "含 .. 的路径必须拒绝：%s",
    (path) => {
      expect(isWorkspaceRelativeMediaPath(path)).toBe(false);
    },
  );

  it("普通工作区相对路径仍接受", () => {
    expect(isWorkspaceRelativeMediaPath("media/clip.mp4")).toBe(true);
    expect(isWorkspaceRelativeMediaPath("a/b.png")).toBe(true);
  });
});
