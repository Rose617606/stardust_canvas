/** 图片卡「去卡内滚动条 ＋ 点击放大」（用户令 2026-10-30）。
 *
 * 范围＝`MediaNode` 的 image 分支里的**静态卡**（图片产品卡 ＋ 空白图片卡）：
 * - 卡体不再挂 `overflow-y-auto`——裁切适配，图片 `object-contain` 填可视区；
 * - 点击卡上的图片 ⇒ 放大查看层（lightbox：居中大图、遮罩、Esc/点遮罩/关闭钮都能关），
 *   只读查看，不带编辑操作；
 * - 单击＝放大、按住拖＝拖卡（位移超过点击阈值的「点击」不开层）。
 *
 * **不在本令内**（对照组钉在这）：图片**任务卡**与视频/音频卡保留 P-231 的卡内滚动
 * （真机实测过：不加滚动时「生成」钮落在卡框外 ~220px，见 `MediaNode.tsx` 卡体注释）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useEffect } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ReactFlowProvider, useReactFlow, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { mediaFileUrl } from "../api/mediaUrl";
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

/** Handle 要求 ReactFlowProvider 祖先（库的挂载环境，不是被测对象）。 */
function renderNode(element: React.ReactElement) {
  // `NodeDataWriteProvider`＝真画布上提示词块会画出来的那一格（挤占卡体的主力，
  // `canvas/nodeDataWrite.ts`）；接上它，卡体内容形状与真机一致。
  return render(
    <NodeDataWriteProvider value={() => true}>
      <ReactFlowProvider>{element}</ReactFlowProvider>
    </NodeDataWriteProvider>,
  );
}

/** 把节点塞进 React Flow store（`isEmpty` 是顶层字段，`NodeProps` 不传它）。
 * 与 `MediaNode.test.tsx` 的 `SeedNode` 同款。 */
function SeedNode({ node }: { node: CanvasFlowNode }) {
  const { setNodes } = useReactFlow<CanvasFlowNode>();
  useEffect(() => {
    setNodes([node]);
  }, [node, setNodes]);
  return null;
}

function renderNodeWithStoredNode(element: React.ReactElement, node: CanvasFlowNode) {
  return render(
    <NodeDataWriteProvider value={() => true}>
      <ReactFlowProvider defaultNodes={[]}>
        <SeedNode node={node} />
        {element}
      </ReactFlowProvider>
    </NodeDataWriteProvider>,
  );
}

/** 卡体容器＝卡片头下面那层 flex-1 体（滚动类挂它身上）。 */
function cardBody(container: HTMLElement): Element | null {
  return container.querySelector('[data-testid="canvas-media-node"] > div.flex-1');
}

describe("图片卡体：去滚动条（用户令 2026-10-30）", () => {
  it("图片产品卡 ⇒ 卡体不再挂 overflow-y-auto，改 overflow-hidden 裁切适配", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    const body = cardBody(container);
    expect(body).not.toBeNull();
    expect(body?.classList.contains("overflow-y-auto")).toBe(false);
    expect(body?.classList.contains("overflow-hidden")).toBe(true);
  });

  it("空白图片卡（isEmpty）⇒ 同样不滚动；空卡脸照画", () => {
    const storedNode: CanvasFlowNode = {
      id: "m9",
      type: "image",
      position: { x: 0, y: 0 },
      positions: { workflow: { x: 0, y: 0 } },
      isEmpty: true,
      data: { name: "空白卡" },
    };
    const { container } = renderNodeWithStoredNode(
      <MediaNode {...nodeProps({ id: "m9", type: "image", data: { name: "空白卡" } })} />,
      storedNode,
    );
    expect(
      container.querySelector('[data-testid="media-node-face-empty"]'),
    ).not.toBeNull();
    const body = cardBody(container);
    expect(body?.classList.contains("overflow-y-auto")).toBe(false);
    expect(body?.classList.contains("overflow-hidden")).toBe(true);
  });

  it("图片任务卡（有 model_id）⇒ 卡体同样不滚动（用户令 2026-10-30：三类卡都不得有卡内滚动）", () => {
    const { container } = renderNode(
      <MediaNode
        {...nodeProps({
          type: "image",
          data: { name: "任务卡", path: "media/a.png", model_id: "some-workflow" },
        })}
      />,
    );
    const body = cardBody(container);
    expect(body?.classList.contains("overflow-y-auto")).toBe(false);
    expect(body?.classList.contains("overflow-hidden")).toBe(true);
    // 功能没被裁掉：生成/编辑的入口在「详细编辑」里。
    expect(screen.getByTestId("media-node-detail-open")).toBeTruthy();
  });

  it("视频卡（对照）⇒ 同样不滚动（本令覆盖三类媒体卡）", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "video", data: { name: "视频", path: "media/b.mp4" } })} />,
    );
    const body = cardBody(container);
    expect(body?.classList.contains("overflow-y-auto")).toBe(false);
    expect(body?.classList.contains("overflow-hidden")).toBe(true);
  });

  it("音频卡 ⇒ 同样不滚动；波形区撑满（fill）＋卡面有播放/暂停钮", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "audio", data: { name: "音频", path: "media/c.mp3" } })} />,
    );
    const body = cardBody(container);
    expect(body?.classList.contains("overflow-y-auto")).toBe(false);
    expect(body?.classList.contains("overflow-hidden")).toBe(true);
    // 波形舞台占满剩余高度，播放钮在卡面上（真播放机械在单测 `MediaNode.test.tsx`）。
    expect(container.querySelector('[data-testid="media-node-audio-stage"]')).not.toBeNull();
    expect(screen.getByTestId("media-node-audio-toggle")).toBeTruthy();
  });
});

describe("点击图片放大（lightbox，只读查看）", () => {
  it("点击卡上图片 ⇒ 放大层出现：原图 /files/ 口 ＋ 90vw/85vh object-contain", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    const image = container.querySelector("img");
    expect(image).not.toBeNull();
    fireEvent.click(image as Element);
    const lightbox = screen.getByTestId("media-node-image-lightbox");
    const zoomImage = lightbox.querySelector("img");
    expect(zoomImage?.getAttribute("src")).toBe(mediaFileUrl("media/a.png"));
    // 缩放档由层容器（90vw/85vh）兜底，图元自身满层：不变形、不超出。
    expect(zoomImage?.className).toContain("max-w-full");
    expect(zoomImage?.className).toContain("max-h-full");
    expect(zoomImage?.className).toContain("object-contain");
  });

  it("Esc 关闭放大层", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    fireEvent.click(container.querySelector("img") as Element);
    expect(screen.getByTestId("media-node-image-lightbox")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("media-node-image-lightbox")).toBeNull();
  });

  it("点关闭钮关闭放大层", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    fireEvent.click(container.querySelector("img") as Element);
    fireEvent.click(screen.getByTestId("media-node-image-lightbox-close"));
    expect(screen.queryByTestId("media-node-image-lightbox")).toBeNull();
  });

  it("点遮罩关闭放大层", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    fireEvent.click(container.querySelector("img") as Element);
    const overlay = document.querySelector('[data-slot="dialog-overlay"]');
    expect(overlay).not.toBeNull();
    // 点遮罩（点在图外的暗区上）＝关。
    fireEvent.click(overlay as Element);
    expect(screen.queryByTestId("media-node-image-lightbox")).toBeNull();
  });

  it("单击（位移在点击阈值内）⇒ 放大；按住拖卡（位移超阈）⇒ 不放大", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    const image = container.querySelector("img") as Element;
    // 拖卡：按下后拖出去 180px 再松手——浏览器仍会在 img 上派发 click，
    // 阈值守门：位移超阈不开层（按住拖＝拖卡）。
    fireEvent.pointerDown(image, { clientX: 10, clientY: 10 });
    fireEvent.click(image, { clientX: 190, clientY: 60 });
    expect(screen.queryByTestId("media-node-image-lightbox")).toBeNull();
    // 原地点击（含极小抖动）⇒ 放大层照开。
    fireEvent.pointerDown(image, { clientX: 10, clientY: 10 });
    fireEvent.click(image, { clientX: 12, clientY: 11 });
    expect(screen.getByTestId("media-node-image-lightbox")).toBeTruthy();
  });

  it("放大层只读：层里只有一张图与关闭钮，卡上的编辑钮留在详细编辑里、不进层", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    fireEvent.click(container.querySelector("img") as Element);
    const lightbox = screen.getByTestId("media-node-image-lightbox");
    // 层内按钮只有关闭那一枚；生成/编辑钮留在卡上（不在层里），不是被删掉。
    const lightboxButtons = lightbox.querySelectorAll("button");
    expect(lightboxButtons).toHaveLength(1);
    expect(lightboxButtons[0].getAttribute("data-testid")).toBe(
      "media-node-image-lightbox-close",
    );
    expect(lightbox.querySelector('[data-testid="media-node-edit-remove-bg"]')).toBeNull();
    expect(lightbox.querySelector('[data-testid="media-node-generate"]')).toBeNull();
    // 功能一个没丢：编辑与生成都在「详细编辑」里（用户令 2026-10-30）。
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(screen.getByTestId("media-node-detail-open"));
    expect(screen.getByTestId("media-node-edit-remove-bg")).toBeTruthy();
  });

  it("关闭后回到画布原样：放大层卸载，卡上图片仍在", () => {
    const { container } = renderNode(
      <MediaNode {...nodeProps({ type: "image", data: { name: "图", path: "media/a.png" } })} />,
    );
    const image = container.querySelector("img") as Element;
    fireEvent.click(image);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("media-node-image-lightbox")).toBeNull();
    expect(container.querySelector("img")).not.toBeNull();
  });
});
