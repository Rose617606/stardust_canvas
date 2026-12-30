/** P-398（2026-11-03 真机 C1）：详细编辑窗里的放大层与入口。
 *
 * 两个独立缺陷叠在同一格（问题总表 P-398）：
 * 1. **层序**：lightbox 走 `ui/dialog` 的基类 `z-50`，详情框显式 `z-[60]`
 *    ⇒ 放大的图被详情框压住（整屏变暗、只见关闭钮，图看不见）；
 * 2. **入口**：详情窗里只有「点预览图」这一条隐性路径，19 枚按钮里没有放大钮。
 *
 * 本件钉四格（红测：改前 1/2/3 必红）：
 * - 图片卡详情窗里有**看得见的**「放大预览」钮，点它开的是**同一扇** lightbox；
 * - lightbox 的显式 z 档严格高于详情框（类名是本仓层序的唯一可断言面；
 *   真机 `getComputedStyle` 的读数在 Playwright 那条腿里，见交付回执）；
 * - 关闭放大层只卸载 lightbox，详情框仍在（回到详情框）；
 * - 视频/音频卡不造假放大入口（视频自带控件，音频没有可放大的画面）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import { IMAGE_LIGHTBOX_Z_CLASS } from "../canvas/layerStack";

afterEach(cleanup);

beforeEach(() => {
  HTMLMediaElement.prototype.play = vi.fn(async () => {});
  HTMLMediaElement.prototype.pause = vi.fn();
  HTMLMediaElement.prototype.load = vi.fn();
});

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "m1",
    type: overrides.type ?? "image",
    data: overrides.data ?? {},
    selected: false,
    position: { x: 0, y: 0 },
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function renderDetail(element: React.ReactElement) {
  render(
    <NodeDataWriteProvider value={() => true}>
      <ReactFlowProvider>{element}</ReactFlowProvider>
    </NodeDataWriteProvider>,
  );
  expect(openMediaDetail()).toBe(true);
}

/** 从元素类名读显式 z 档。jsdom 不加载 Tailwind 样式 ⇒ 不能读 computed style；
 *  本仓既有层序用例（ComfyUiLibraryPanel）同样按类名断。真机读数另由 Playwright 腿给。 */
function explicitZClass(element: HTMLElement): number {
  const match = /(?:^|\s)z-\[(\d+)\](?:\s|$)/.exec(element.className);
  expect(match, `元素缺少显式 z 档：${element.className}`).not.toBeNull();
  return Number(match?.[1]);
}

describe("P-398 详情窗放大入口（图片卡）", () => {
  it("详情窗内有看得见的「放大预览」钮，点它开的是同一扇 lightbox", () => {
    renderDetail(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    const detail = screen.getByTestId("media-node-detail-dialog");
    const zoomButton = within(detail).getByTestId("media-node-detail-zoom-open");
    expect(zoomButton.tagName).toBe("BUTTON");
    expect(zoomButton.textContent ?? "").toContain("放大预览");
    expect(screen.queryByTestId("media-node-image-lightbox")).toBeNull();

    fireEvent.click(zoomButton);

    // 同一扇层（不是第二套）：全文档只此一份，图源仍是这张卡的文件。
    const lightbox = screen.getByTestId("media-node-image-lightbox");
    expect(screen.getAllByTestId("media-node-image-lightbox")).toHaveLength(1);
    expect(lightbox.querySelector("img")?.getAttribute("src") ?? "").toContain("media/a.png");
  });

  it("lightbox 的层序高于详情框（详情 z-[60] ⇒ 放大 z-[70]）", () => {
    renderDetail(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    fireEvent.click(screen.getByTestId("media-node-detail-zoom-open"));

    const detail = screen.getByTestId("media-node-detail-dialog");
    const lightbox = screen.getByTestId("media-node-image-lightbox");
    expect(explicitZClass(detail)).toBe(60);
    expect(explicitZClass(lightbox)).toBeGreaterThan(explicitZClass(detail));
  });

  it("放大层的遮罩与内容同档：两层遮罩都带 IMAGE_LIGHTBOX_Z_CLASS", () => {
    // Why 数到两层：`DialogContent` 内部还会再渲染一层遮罩（`overlayProps`）。
    // 只抬内容或只抬外遮罩，都会在详情框上留下一条没被压暗的边——e1 的变异刀
    // 删掉外层 `DialogOverlay` 的档位时，这条必须红（只数"至少一层"会漏）。
    renderDetail(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    fireEvent.click(screen.getByTestId("media-node-detail-zoom-open"));

    const elevatedOverlays = Array.from(
      document.querySelectorAll<HTMLElement>('[data-slot="dialog-overlay"]'),
    ).filter((overlay) => overlay.className.includes(IMAGE_LIGHTBOX_Z_CLASS));
    expect(elevatedOverlays).toHaveLength(2);
  });

  it("旧入口（点预览图）同样开在详情框之上——入口可以两条，层序只能一个口径", () => {
    renderDetail(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    const preview = within(screen.getByTestId("media-node-detail-preview-column")).getByTestId(
      "media-node-detail-preview-element",
    );
    fireEvent.click(preview);

    const detail = screen.getByTestId("media-node-detail-dialog");
    const lightbox = screen.getByTestId("media-node-image-lightbox");
    expect(explicitZClass(lightbox)).toBeGreaterThan(explicitZClass(detail));
  });

  it("关闭放大层 ⇒ 只卸载 lightbox，详情框还在；焦点回到放大钮", async () => {
    renderDetail(
      <MediaNode {...nodeProps({ data: { name: "图", path: "media/a.png" } })} />,
    );
    const zoomButton = screen.getByTestId("media-node-detail-zoom-open");
    zoomButton.focus();
    fireEvent.click(zoomButton);

    fireEvent.click(screen.getByTestId("media-node-image-lightbox-close"));

    expect(screen.queryByTestId("media-node-image-lightbox")).toBeNull();
    expect(screen.getByTestId("media-node-detail-dialog")).toBeTruthy();
    // 焦点归还是异步的（Radix 的 FocusScope 在卸载后回焦，见 `FullscreenShell` 同款用例）。
    await waitFor(() => expect(document.activeElement).toBe(zoomButton));
  });
});

describe("P-398 不造假入口（视频/音频）", () => {
  it("视频卡详情：没有「放大预览」钮（视频控件本身就是查看面）", () => {
    renderDetail(
      <MediaNode {...nodeProps({ type: "video", data: { name: "视频", path: "media/v.mp4" } })} />,
    );
    expect(screen.queryByTestId("media-node-detail-zoom-open")).toBeNull();
  });

  it("音频卡详情：没有「放大预览」钮（波形不是可放大的画面）", () => {
    renderDetail(
      <MediaNode {...nodeProps({ type: "audio", data: { name: "音频", path: "media/a.mp3" } })} />,
    );
    expect(screen.queryByTestId("media-node-detail-zoom-open")).toBeNull();
  });
});
