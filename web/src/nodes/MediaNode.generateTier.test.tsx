/** H9：媒体卡生成/保存钮的**渲染级**档位落点（UX-03 的源码哨兵只守字符串）。
 *
 * 旧哨兵（`actionTiers.test.tsx` 的 `markerBefore`）在 `variant` 改了、tier 标记
 * 没改时仍全绿；这里改成真渲染 Button 后按「档位→皮肤」的单一映射比对 class，
 * 改 variant 必红。档位映射本身仍由 `actionTiers.test.tsx` 的 7 条映射断言守。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";

import { MediaNode } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import { ACTION_TIER_VARIANTS } from "../lib/actionTiers";
import { buttonVariants } from "../components/ui/button";
import { cn } from "../lib/utils";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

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

/** 渲染任务卡并打开「详细编辑」——生成/保存钮都在窗里。 */
function renderTaskCard(): void {
  render(
    <NodeDataWriteProvider value={() => true}>
      <ReactFlowProvider>
        <MediaNode
          {...nodeProps({
            data: { name: "卡", model_id: "flux3_klein_t2i", prompt: "x" },
          })}
        />
      </ReactFlowProvider>
    </NodeDataWriteProvider>,
  );
  openMediaDetail();
}

/** 档位皮肤的期望值：只比 `buttonVariants` 那一段，布局类（如 flex-none）不参与。 */
function expectedClass(tier: keyof typeof ACTION_TIER_VARIANTS): string {
  return cn(buttonVariants({ variant: ACTION_TIER_VARIANTS[tier], size: "sm" }));
}

describe("H9 媒体卡动作钮档位（渲染级）", () => {
  it("生成钮：primary 档 ⇒ default 皮肤（改 variant 必红）", () => {
    renderTaskCard();
    const button = screen.getByTestId("media-node-generate");
    expect(button).toHaveAttribute("data-action-tier", "primary");
    expect(button.className).toContain(expectedClass("primary"));
  });

  it("保存钮：secondary 档 ⇒ secondary 皮肤（改 variant 必红）", () => {
    renderTaskCard();
    const button = screen.getByTestId("media-node-prompt-save");
    expect(button).toHaveAttribute("data-action-tier", "secondary");
    expect(button.className).toContain(expectedClass("secondary"));
  });
});
