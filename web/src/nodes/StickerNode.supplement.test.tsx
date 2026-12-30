/** 贴纸节点的补充契约（主文件 `StickerNode.test.tsx` 之外的边缘格）。
 *
 * 两类：
 * 1. **资产失败兜底**——图裂退回 emoji 面、可访问名同步；换资产时清掉上次失败态。
 * 2. **数据与外观边缘**——非有限旋转按 0、非正宽高回落默认边长、targetId 属性有无、
 *    选中描边取主题色（`--ring` / `--border`）。
 *
 * 这些都是主测试没钉住的格：数值坏了会在画布上画出坏结果，属性丢了会让指向关系断。
 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render } from "@testing-library/react";
import type { NodeProps } from "@xyflow/react";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { StickerNode } from "./StickerNode";
import { DEFAULT_STICKER_EMOJI, getStickerAsset } from "./stickerAssets";

afterEach(cleanup);

function stickerProps(
  data: Record<string, unknown>,
  overrides: { selected?: boolean; width?: number; height?: number } = {},
): NodeProps<CanvasFlowNode> {
  return {
    id: "s1",
    type: "sticker",
    data,
    selected: overrides.selected ?? false,
    position: { x: 0, y: 0 },
    ...(overrides.width !== undefined ? { width: overrides.width } : {}),
    ...(overrides.height !== undefined ? { height: overrides.height } : {}),
  } as unknown as NodeProps<CanvasFlowNode>;
}

function stickerRoot(container: HTMLElement): HTMLElement {
  const root = container.querySelector<HTMLElement>('[data-testid="canvas-sticker-node"]');
  if (root === null) throw new Error("没渲染出 [data-testid=canvas-sticker-node]");
  return root;
}

function stickerArt(container: HTMLElement): HTMLElement {
  const art = container.querySelector<HTMLElement>('[data-testid="canvas-sticker-art"]');
  if (art === null) throw new Error("没渲染出 [data-testid=canvas-sticker-art]");
  return art;
}

describe("贴纸资产失败兜底", () => {
  it("资产图加载失败 ⇒ 退回 emoji 面，可访问名同步换成 emoji", () => {
    const { container } = render(<StickerNode {...stickerProps({ brandId: "sticker-approved" })} />);
    const img = container.querySelector("img");
    expect(img).not.toBeNull();
    expect(stickerRoot(container).getAttribute("aria-label")).toBe(
      `Sticker ${getStickerAsset("sticker-approved")!.id}`,
    );

    fireEvent.error(img!);

    expect(container.querySelector("img")).toBeNull();
    const root = stickerRoot(container);
    expect(root.textContent).toContain(DEFAULT_STICKER_EMOJI);
    expect(root.getAttribute("aria-label")).toBe(`Sticker ${DEFAULT_STICKER_EMOJI}`);
  });

  it("换到另一枚资产 ⇒ 上一次的失败态被清掉，新图照常出现", () => {
    const { container, rerender } = render(
      <StickerNode {...stickerProps({ brandId: "sticker-approved" })} />,
    );
    fireEvent.error(container.querySelector("img")!);
    expect(container.querySelector("img")).toBeNull();

    rerender(<StickerNode {...stickerProps({ brandId: "sticker-heart" })} />);

    const img = container.querySelector("img");
    expect(img).not.toBeNull();
    expect(img!.getAttribute("src")).toBe(getStickerAsset("sticker-heart")!.src);
  });
});

describe("贴纸数据与外观边缘", () => {
  it("rotation 是 NaN / Infinity ⇒ 按 0 画，不把 rotate() 画坏", () => {
    for (const rotation of [Number.NaN, Number.POSITIVE_INFINITY]) {
      const { container, unmount } = render(
        <StickerNode {...stickerProps({ emoji: "🔥", rotation })} />,
      );
      expect(stickerArt(container).style.transform).toBe("rotate(0deg)");
      unmount();
    }
  });

  it("宽高非正数 ⇒ 回落默认边长（0 / 负数都不许把卡片压没）", () => {
    for (const size of [0, -8]) {
      const { container, unmount } = render(
        <StickerNode {...stickerProps({ emoji: "🔥" }, { width: size, height: size })} />,
      );
      const root = stickerRoot(container);
      expect(root.style.width).toBe("56px");
      expect(root.style.height).toBe("56px");
      unmount();
    }
  });

  it("targetId ⇒ 落到 data-sticker-target-id；缺席时不写该属性", () => {
    const withTarget = render(<StickerNode {...stickerProps({ emoji: "🔥", targetId: "n-9" })} />);
    expect(stickerRoot(withTarget.container).getAttribute("data-sticker-target-id")).toBe("n-9");
    withTarget.unmount();

    const withoutTarget = render(<StickerNode {...stickerProps({ emoji: "🔥" })} />);
    expect(stickerRoot(withoutTarget.container).hasAttribute("data-sticker-target-id")).toBe(false);
  });

  it("选中描边取主题色：选中 --ring、未选中 --border（宽度恒 1px）", () => {
    const { container, rerender } = render(
      <StickerNode {...stickerProps({ emoji: "🔥" }, { selected: false })} />,
    );
    const outline = (): string =>
      container.querySelector<HTMLElement>('[data-testid="canvas-sticker-frame"]')!.style.boxShadow;

    expect(outline()).toBe("inset 0 0 0 1px var(--border)");

    rerender(<StickerNode {...stickerProps({ emoji: "🔥" }, { selected: true })} />);
    expect(outline()).toBe("inset 0 0 0 1px var(--ring)");
  });
});
