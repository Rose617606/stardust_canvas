/** 贴纸卡的**上屏行为**契约。
 *
 * ★ 组件从**真注册表**取（`registerDefaultNodes(new NodeRegistry())`）——夹具不自己
 * register 被测物。注册表里没有 `sticker` 时本文件第一条就 fail——那正是要钉的那一格
 * （2026-10-17 用户拍板「注册吧」）。
 *
 * ★ 两条已定的实现决定（用户已拍，别再问）：
 * 1. **emoji 缺省兜底到 `"⭐"`**：坏数据也要画得出东西（可能收到手工改过的画布）。
 *    本文件第 3 条钉住。
 * 2. **描边取色映射到 `var(--foreground)` / `var(--background)`**：颜色一律走主题
 *    契约里的变量，不写不存在的名字（见 `StickerNode.tsx` 的注）。
 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import type { NodeProps } from "@xyflow/react";
import { registerDefaultNodes } from "./registerDefaultNodes";
import { NodeRegistry } from "../canvas/NodeRegistry";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { DEFAULT_STICKER_EMOJI, getStickerAsset } from "./stickerAssets";

afterEach(cleanup);

function nodeProps(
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

/** 从真注册表取 `sticker` 组件并渲染，回卡片根（拿不到 / 没渲染出来都当场 fail）。 */
function renderSticker(
  data: Record<string, unknown>,
  overrides: { selected?: boolean; width?: number; height?: number } = {},
): HTMLElement {
  const registry = registerDefaultNodes(new NodeRegistry());
  const Registered = registry.getNodeComponent("sticker");
  if (!Registered) throw new Error("registry.getNodeComponent('sticker') 返回空——注册表没装上");
  const Sticker = Registered as React.ComponentType<NodeProps<CanvasFlowNode>>;
  const { container } = render(<Sticker {...nodeProps(data, overrides)} />);
  const root = container.querySelector<HTMLElement>('[data-testid="canvas-sticker-node"]');
  if (root === null) throw new Error("没渲染出 [data-testid=canvas-sticker-node]");
  return root;
}

describe("贴纸卡", () => {
  it("data.brandId 命中内建资产 ⇒ 画 <img>，src 指向那个资产", () => {
    const root = renderSticker({ brandId: "sticker-approved" });

    const img = root.querySelector("img");
    expect(img).not.toBeNull();
    expect(img!.getAttribute("src")).toBe(getStickerAsset("sticker-approved")!.src);
    // 贴纸不是可拖出去的图片，拖的是节点本身。
    expect(img!.getAttribute("draggable")).toBe("false");
    // 资产那一支不画 emoji 文本。
    expect(root.textContent).toBe("");
    // 卡片的 ui-id 埋点。
    expect(root.getAttribute("data-action-ui-id")).toBe("canvas.sticker-node");
  });

  it("只有 emoji ⇒ 文本面，无 <img>；可访问名 = `Sticker <emoji>`", () => {
    const root = renderSticker({ emoji: "🔥" });

    expect(root.querySelector("img")).toBeNull();
    expect(root.textContent).toContain("🔥");
    expect(screen.getByRole("img", { name: "Sticker 🔥" })).toBe(root);
  });

  it("★ brandId 查不到 ⇒ 回落 emoji（我方兜底：坏数据也画得出东西，不空白）", () => {
    // 显式给了 emoji：用它。
    const withEmoji = renderSticker({ brandId: "no-such", emoji: "🎯" });
    expect(withEmoji.querySelector("img")).toBeNull();
    expect(withEmoji.textContent).toContain("🎯");
    expect(withEmoji.getAttribute("aria-label")).toBe("Sticker 🎯");

    cleanup();

    // emoji 也缺席：落到默认 "⭐"（按决定兜底）。
    const bare = renderSticker({ brandId: "no-such" });
    expect(bare.querySelector("img")).toBeNull();
    expect(bare.textContent).toContain(DEFAULT_STICKER_EMOJI);
    expect(bare.getAttribute("aria-label")).toBe(`Sticker ${DEFAULT_STICKER_EMOJI}`);
  });

  it("data.rotation 转到贴纸面", () => {
    const root = renderSticker({ emoji: "🔥", rotation: 12 });
    const art = root.querySelector<HTMLElement>('[data-testid="canvas-sticker-art"]');
    expect(art).not.toBeNull();
    expect(art!.style.transform).toBe("rotate(12deg)");
  });

  it("rotation 缺席 / 不是数 ⇒ 0deg", () => {
    const root = renderSticker({ emoji: "🔥", rotation: "12" });
    const art = root.querySelector<HTMLElement>('[data-testid="canvas-sticker-art"]');
    expect(art!.style.transform).toBe("rotate(0deg)");
  });

  it("selected 落到 data-selected（true / false 各一格）", () => {
    const selectedRoot = renderSticker({ emoji: "🔥" }, { selected: true });
    expect(selectedRoot.getAttribute("data-selected")).toBe("true");

    cleanup();

    const idleRoot = renderSticker({ emoji: "🔥" }, { selected: false });
    expect(idleRoot.getAttribute("data-selected")).toBe("false");
    // 选中描边那一层跟着 selected 走。
    const frame = idleRoot.querySelector<HTMLElement>('[data-testid="canvas-sticker-frame"]');
    expect(frame).not.toBeNull();
    expect(frame!.getAttribute("data-node-selected")).toBe("false");
  });

  it("★ 尺寸链：不传 width/height ⇒ 56×56", () => {
    const root = renderSticker({ emoji: "🔥" });
    expect(root.style.width).toBe("56px");
    expect(root.style.height).toBe("56px");
  });

  it("★ 尺寸链：RF 给的 width/height 落到卡片根（取不等于 56 的数才钉得住）", () => {
    const root = renderSticker({ emoji: "🔥" }, { width: 96, height: 96 });
    expect(root.style.width).toBe("96px");
    expect(root.style.height).toBe("96px");
  });

  it("无 Handle、无 NodeResizer（不挂 resize 框）", () => {
    const root = renderSticker({ emoji: "🔥" });
    expect(root.querySelector(".react-flow__handle")).toBeNull();
    expect(root.querySelector(".react-flow__resize-control")).toBeNull();
  });
});
