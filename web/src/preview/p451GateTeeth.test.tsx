/** P-451/P-347 test-only 补牙：查看器出口、关闭、网格 class、路径分支、工作区缓存键、Dialog 可访问名。 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import {
  MEDIA_FILE_DIALOG_TESTID,
  MEDIA_FILE_LOAD_FAILED_TEXT,
  MEDIA_FILE_UNSUPPORTED_TEXT,
  MEDIA_FILE_VIEWER_TESTIDS,
  MediaFileDialog,
} from "./MediaFileDialog";
import { filePreviewUrl, fileViewerUrl } from "../assetSurface/projectFileDisplay";
import { localFileUrl } from "../files/filesApi";
import { resetWorkspaceCacheTagForTests, syncWorkspaceCacheTag } from "../api/workspaceTag";
import { RECENT_OUTPUTS_GRID_CLASS } from "../generationOps/recentOutputsConstants";

afterEach(() => {
  cleanup();
  resetWorkspaceCacheTagForTests();
  vi.restoreAllMocks();
});

function renderDialog(overrides: Partial<Parameters<typeof MediaFileDialog>[0]> = {}) {
  const onClose = vi.fn();
  const props = {
    open: true,
    onClose,
    name: "demo.png",
    kind: "image" as const,
    src: "/files/demo.png",
    ...overrides,
  };
  render(<MediaFileDialog {...props} />);
  return { onClose };
}

describe("P-451/P-347 gate teeth", () => {
  it("K8a：kind=other 渲染明确出口与在新窗口打开链接", () => {
    renderDialog({ kind: "other", name: "note.txt", src: "/files/note.txt" });

    const unsupported = screen.getByTestId(MEDIA_FILE_VIEWER_TESTIDS.unsupported);
    expect(unsupported.textContent).toContain(MEDIA_FILE_UNSUPPORTED_TEXT);
    expect(screen.getByRole("link", { name: "在新窗口打开" }).getAttribute("href")).toBe(
      "/files/note.txt",
    );
  });

  it("K8b：视频 onError 后翻 failed 出口，并保留在新窗口打开链接", async () => {
    renderDialog({ kind: "video", name: "clip.mp4", src: "/files/clip.mp4" });

    fireEvent.error(screen.getByTestId(MEDIA_FILE_VIEWER_TESTIDS.video));

    const failed = await screen.findByTestId(MEDIA_FILE_VIEWER_TESTIDS.failed);
    expect(failed.textContent).toContain(MEDIA_FILE_LOAD_FAILED_TEXT);
    expect(screen.getByRole("link", { name: "在新窗口打开" }).getAttribute("href")).toBe(
      "/files/clip.mp4",
    );
  });

  it("K7b-Esc：Escape 调 onClose", () => {
    const { onClose } = renderDialog();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  // 遮罩关闭：Radix 的 DismissableLayer 在 jsdom 下收不到完整 PointerEvent（无
  // PointerEvent 构造器），click/pointerDown/mouseDown 都不触发 onPointerDownOutside。
  // 该格改由真浏览器控件覆盖（`p451-control/scripts/control.cjs` 点遮罩）。

  it("K2b：缩略图网格固定 auto-fit 与 gap-3 p-4（不是固定列数）", () => {
    expect(RECENT_OUTPUTS_GRID_CLASS).toContain("auto-fit");
    expect(RECENT_OUTPUTS_GRID_CLASS).toContain("minmax(160px,1fr)");
    expect(RECENT_OUTPUTS_GRID_CLASS).toContain("gap-3");
    expect(RECENT_OUTPUTS_GRID_CLASS).toContain("p-4");
  });

  it("K5b：POSIX /tmp/... 按绝对路径走 local-file，不误走 thumbnail", () => {
    const preview = filePreviewUrl("/tmp/a.png", "image");
    const viewer = fileViewerUrl("/tmp/a.png");
    expect(preview).toBe(localFileUrl("/tmp/a.png"));
    expect(preview).toContain("/api/local-file?path=");
    expect(preview).not.toContain("/api/thumbnail");
    expect(viewer).toBe(localFileUrl("/tmp/a.png"));
  });

  it("K13：同步工作区 tag 后，相对路径的缩略图/原件 URL 带 workspace 查询", async () => {
    resetWorkspaceCacheTagForTests();
    await syncWorkspaceCacheTag(async () => "C:\\ws\\alpha");

    const preview = new URL(filePreviewUrl("sub/a.png", "image") as string, "http://x");
    const viewer = new URL(fileViewerUrl("sub/a.png") as string, "http://x");
    expect(preview.searchParams.get("workspace")).toBe("C:\\ws\\alpha");
    expect(viewer.searchParams.get("workspace")).toBe("C:\\ws\\alpha");
  });

  it("K10：Dialog 有可访问名称（可见标题就是 aria-labelledby）", () => {
    renderDialog({ name: "demo.png" });
    expect(screen.getByRole("dialog", { name: "demo.png" })).toBeTruthy();
    const dialog = screen.getByTestId(MEDIA_FILE_DIALOG_TESTID);
    expect(dialog.getAttribute("aria-labelledby")).toBeTruthy();
  });
});
