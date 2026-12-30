/** 放大层 v2（用户令 2026-10-30）：滚轮缩放 ＋ 拖拽平移 ＋ 图片/视频统一入口。
 *
 * 在 e4c022c3 的「点击放大」之上补三件：
 * - 卡面右上角一枚**统一的放大钮**（图片/视频卡都有）——不再只靠「点图才知道能放大」；
 * - 放大层里**滚轮**改缩放档（0.25×–8×）、**按住拖**改平移档；
 * - 视频卡也进同一扇层（层里是 `<video controls>`，可播可停）。
 *
 * 关层那三件（Esc／点遮罩／关闭钮）是 Radix 素坯自带，e4c022c3 已钉，这里不回填。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

afterEach(cleanup);

beforeEach(() => {
  // jsdom 没实现媒体三件（与 `MediaNode.preview.test.tsx` 同一桩）。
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

function renderNode(element: React.ReactElement) {
  return render(
    <NodeDataWriteProvider value={() => true}>
      <ReactFlowProvider>{element}</ReactFlowProvider>
    </NodeDataWriteProvider>,
  );
}

const ZOOM_OPEN_TESTID = "media-node-zoom-open";
const LIGHTBOX_TESTID = "media-node-image-lightbox";

describe("卡面右上角放大钮（图片/视频统一）", () => {
  it("图片产品卡 ⇒ 卡面有一枚放大钮（右上角）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    const button = screen.getByTestId(ZOOM_OPEN_TESTID);
    expect(button).toBeTruthy();
    expect(button.getAttribute("aria-label")).toContain("放大");
    // 钮在卡内（右上角那一层），不吃拖卡：nodrag nopan 三件套。
    expect(button.className).toContain("nodrag");
    expect(button.className).toContain("nopan");
    expect(container.querySelector("img")).not.toBeNull();
  });

  it("视频产品卡 ⇒ 同样有一枚放大钮；点了开层、层里是 <video controls>", () => {
    renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "片", path: "media/b.mp4" } })} />,
    );
    const button = screen.getByTestId(ZOOM_OPEN_TESTID);
    fireEvent.click(button);
    const lightbox = screen.getByTestId(LIGHTBOX_TESTID);
    const video = lightbox.querySelector("video");
    expect(video).not.toBeNull();
    expect(video?.hasAttribute("controls")).toBe(true);
  });

  it("图片卡点放大钮 ⇒ 层里是原图 <img>", () => {
    renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    fireEvent.click(screen.getByTestId(ZOOM_OPEN_TESTID));
    const lightbox = screen.getByTestId(LIGHTBOX_TESTID);
    expect(lightbox.querySelector("img")).not.toBeNull();
  });

  it("空白卡（没有 path）⇒ 不画放大钮（没有可放大的东西）", () => {
    renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "空白卡" } })} />,
    );
    expect(screen.queryByTestId(ZOOM_OPEN_TESTID)).toBeNull();
  });
});

describe("放大层：滚轮缩放 ＋ 拖拽平移", () => {
  function openImageLightbox() {
    renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    fireEvent.click(screen.getByTestId(ZOOM_OPEN_TESTID));
    return screen.getByTestId(LIGHTBOX_TESTID);
  }

  it("滚轮向上 ⇒ 放大档变大；滚轮向下 ⇒ 缩小；有上下限（0.25×–8×）", () => {
    const lightbox = openImageLightbox();
    const stage = lightbox.querySelector("[data-zoom-stage]") as HTMLElement;
    expect(stage).not.toBeNull();
    const scaleOf = () => Number(stage.getAttribute("data-zoom-scale"));
    expect(scaleOf()).toBe(1);
    fireEvent.wheel(stage, { deltaY: -100 });
    expect(scaleOf()).toBeGreaterThan(1);
    fireEvent.wheel(stage, { deltaY: 100 });
    fireEvent.wheel(stage, { deltaY: 100 });
    expect(scaleOf()).toBeLessThan(1);
    // 上限：连滚 40 次向上也不许超过 8。
    for (let index = 0; index < 40; index += 1) fireEvent.wheel(stage, { deltaY: -100 });
    expect(scaleOf()).toBeLessThanOrEqual(8);
    // 下限：连滚 40 次向下也不许低于 0.25。
    for (let index = 0; index < 80; index += 1) fireEvent.wheel(stage, { deltaY: 100 });
    expect(scaleOf()).toBeGreaterThanOrEqual(0.25);
  });

  it("按住拖动 ⇒ 平移档跟着变（transform 里有 translate）", () => {
    const lightbox = openImageLightbox();
    const stage = lightbox.querySelector("[data-zoom-stage]") as HTMLElement;
    const media = stage.querySelector("img") as HTMLElement;
    expect(media).not.toBeNull();
    // 初始平移档在原点。
    expect(media.style.transform ?? "").toBe("translate(0px, 0px) scale(1)");
    fireEvent.pointerDown(media, { clientX: 50, clientY: 50, pointerId: 1 });
    fireEvent.pointerMove(media, { clientX: 110, clientY: 80, pointerId: 1 });
    fireEvent.pointerUp(media, { clientX: 110, clientY: 80, pointerId: 1 });
    const transform = media.style.transform ?? "";
    expect(transform).toContain("translate(60px");
    expect(transform).toContain("30px)");
  });

  it("平移不越出安全界：大拖一段会被钳回", () => {
    const lightbox = openImageLightbox();
    const stage = lightbox.querySelector("[data-zoom-stage]") as HTMLElement;
    const media = stage.querySelector("img") as HTMLElement;
    fireEvent.pointerDown(media, { clientX: 0, clientY: 0, pointerId: 1 });
    // 往一个方向猛拖 100,000px——平移档必须有界（不然图拖丢找不回）。
    fireEvent.pointerMove(media, { clientX: 100_000, clientY: 100_000, pointerId: 1 });
    fireEvent.pointerUp(media, { clientX: 100_000, clientY: 100_000, pointerId: 1 });
    const match = /translate\((-?\d+(?:\.\d+)?)px,\s*(-?\d+(?:\.\d+)?)px\)/.exec(
      media.style.transform ?? "",
    );
    expect(match).not.toBeNull();
    const x = Number(match?.[1]);
    const y = Number(match?.[2]);
    expect(Math.abs(x)).toBeLessThanOrEqual(20_000);
    expect(Math.abs(y)).toBeLessThanOrEqual(20_000);
  });

  it("Esc 照关（缩放/平移态随层卸载，不残留）", () => {
    openImageLightbox();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId(LIGHTBOX_TESTID)).toBeNull();
  });
});
