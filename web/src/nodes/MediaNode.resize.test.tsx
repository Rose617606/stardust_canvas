/** 卡片拖角缩放（用户令 2026-10-30：「卡片支持拖角调整大小…尺寸要持久化」）。
 *
 * 这一条钉**接线**：选中且装了尺寸写回缝 ⇒ 卡上出现 React Flow 的缩放控制物
 * （`.react-flow__resize-control`）；没装写回缝 ⇒ 整件不画（降级不是撒谎）。
 * 拖拽手势本身（d3-drag）在 jsdom 里跑不动——写回语义由
 * `canvas/useCanvasDocument.size.test.ts` 钉（真 controller + 真落盘）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useEffect } from "react";
import { cleanup, render } from "@testing-library/react";
import { ReactFlowProvider, useReactFlow, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import { NodeSizeWriteProvider } from "../canvas/nodeSizeWrite";

afterEach(cleanup);

beforeEach(() => {
  HTMLMediaElement.prototype.play = vi.fn(async () => {});
  HTMLMediaElement.prototype.pause = vi.fn();
  HTMLMediaElement.prototype.load = vi.fn();
});

function nodeProps(selected: boolean, type: "image" | "video" | "audio" = "image"): NodeProps<CanvasFlowNode> {
  return {
    id: "m1",
    type,
    data: type === "audio" ? { name: "音频", path: "media/a.mp3" } : { name: "图", path: "media/a.png" },
    selected,
    position: { x: 0, y: 0 },
    positions: { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function SeedNode({ type = "image" }: { type?: "image" | "video" | "audio" }) {
  const { setNodes } = useReactFlow<CanvasFlowNode>();
  useEffect(() => {
    setNodes([
      {
        id: "m1",
        type,
        position: { x: 0, y: 0 },
        positions: { workflow: { x: 0, y: 0 } },
        width: 350,
        height: 250,
        data: type === "audio" ? { name: "音频", path: "media/a.mp3" } : { name: "图", path: "media/a.png" },
      } as CanvasFlowNode,
    ]);
  }, [setNodes, type]);
  return null;
}

function renderCard(
  selected: boolean,
  withSizeWrite: boolean,
  type: "image" | "video" | "audio" = "image",
) {
  const tree = (
    <NodeDataWriteProvider value={() => true}>
      <ReactFlowProvider defaultNodes={[]}>
        <SeedNode type={type} />
        <MediaNode {...nodeProps(selected, type)} />
      </ReactFlowProvider>
    </NodeDataWriteProvider>
  );
  return render(
    withSizeWrite ? (
      <NodeSizeWriteProvider value={() => true}>{tree}</NodeSizeWriteProvider>
    ) : (
      tree
    ),
  );
}

const RESIZE_CONTROL = ".react-flow__resize-control";

describe("拖角缩放", () => {
  it("选中 + 装了写回缝 ⇒ 缩放控制物出现", () => {
    const { container } = renderCard(true, true);
    expect(container.querySelectorAll(RESIZE_CONTROL).length).toBeGreaterThan(0);
  });

  it("未选中 ⇒ 不出现（不挡点击/连线）", () => {
    const { container } = renderCard(false, true);
    expect(container.querySelectorAll(RESIZE_CONTROL)).toHaveLength(0);
  });

  it("没装尺寸写回缝 ⇒ 整件不画（拖完存不上的框 = 假按钮）", () => {
    const { container } = renderCard(true, false);
    expect(container.querySelectorAll(RESIZE_CONTROL)).toHaveLength(0);
  });

  it("音频卡 ⇒ 不画拖角缩放（用户令 2026-10-30：音频卡不需要能拖动变大小）", () => {
    const { container } = renderCard(true, true, "audio");
    expect(container.querySelectorAll(RESIZE_CONTROL)).toHaveLength(0);
  });

  it("视频卡 ⇒ 保留拖角缩放（只有音频卡例外）", () => {
    const { container } = renderCard(true, true, "video");
    expect(container.querySelectorAll(RESIZE_CONTROL).length).toBeGreaterThan(0);
  });
});
