/** 四层动作语义契约（UX-03，2026-11-02）。
 *
 * 依据＝《整体 UI 与交互优化审计》（2026-10-30） §4.4：
 * 主操作（每区一个）／次操作／弱操作／危险操作。本文件钉三件事：
 *
 * ① **映射**：四档语义各接一个 `Button` 变体，四档互不相同（同一角色跨处同 variant）；
 * ② **落地**：真实动作钮带 `data-action-tier`，且生成（主）与保存（次）**分属不同档**——
 *    文案可区分、档位可区分，用户不会把"保存提示词"当成"生成"；
 * ③ **危险动作不夺主**：删除标 `danger` 档，但视觉保持次级（hover 转红），
 *    不与主操作抢位（审计原句「远离主操作」；P-275 返工已定的动作主次不推翻）。
 *
 * 为什么不渲染真 `MediaNode` 做断言：它要整套 React Flow ＋ provider 宿主（见
 * `MediaNode.prompt.test.tsx` 头注），为一条"属性在不在"的判据引那套太重；
 * ②用**源码哨兵**钉落点（本仓先例：契约/哨兵类测试），运行期类签名在 ① 里钉。
 */

import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";

import groupNodeSource from "../nodes/GroupNode.tsx?raw";
import mediaNodeSource from "../nodes/MediaNode.tsx?raw";
import { Button } from "../components/ui/button";
import {
  ACTION_TIERS,
  ACTION_TIER_VARIANTS,
  actionTierProps,
  type ActionTier,
} from "./actionTiers";

const ALL_TIERS: readonly ActionTier[] = Object.values(ACTION_TIERS);

/** 在 `needle` 之前 `window` 字符内找 `marker`（JSX 里属性在 testid 之前写）。 */
function markerBefore(source: string, needle: string, marker: string, window = 600): boolean {
  const index = source.indexOf(needle);
  if (index < 0) return false;
  const head = source.slice(Math.max(0, index - window), index);
  return head.includes(marker);
}

describe("ACTION_TIER_VARIANTS（四档 → Button 变体）", () => {
  it("四档各接一个变体：主=default／次=secondary／弱=ghost／险=destructive", () => {
    expect(ACTION_TIER_VARIANTS.primary).toBe("default");
    expect(ACTION_TIER_VARIANTS.secondary).toBe("secondary");
    expect(ACTION_TIER_VARIANTS.weak).toBe("ghost");
    expect(ACTION_TIER_VARIANTS.danger).toBe("destructive");
  });

  it("四档变体互不相同（同一角色不会跨处两种皮肤）", () => {
    const variants = Object.values(ACTION_TIER_VARIANTS);
    expect(new Set(variants).size).toBe(variants.length);
  });
});

describe("actionTierProps 落到真 Button 上", () => {
  it.each(ALL_TIERS)("%s 档带 data-action-tier 且拾取对应变体类", (tier) => {
    render(
      <Button type="button" {...actionTierProps(tier)}>
        {tier}
      </Button>,
    );
    const button = screen.getByRole("button", { name: tier });
    expect(button).toHaveAttribute("data-action-tier", tier);
    // 变体类签名：主=墨黑实心、次=细边浅底、弱=透明、险=红实心（与 button.tsx 契约同源）。
    const className = button.className;
    if (tier === "primary") expect(className).toContain("bg-primary");
    if (tier === "secondary") expect(className).toContain("border-border");
    if (tier === "weak") expect(className).toContain("bg-transparent");
    if (tier === "danger") expect(className).toContain("bg-destructive");
  });

  it("四档渲染出的类签名两两不同", () => {
    const signatures = ALL_TIERS.map((tier) => {
      const { unmount } = render(
        <Button type="button" {...actionTierProps(tier)}>
          {tier}
        </Button>,
      );
      const className = screen.getByRole("button", { name: tier }).className;
      unmount();
      return className;
    });
    expect(new Set(signatures).size).toBe(ALL_TIERS.length);
  });
});

describe("真实动作钮的档位落点（源码哨兵）", () => {
  it("媒体卡生成/保存的 testid 与文案常量仍在（档位皮肤改由渲染测守，H9）", () => {
    const source = mediaNodeSource;
    expect(source).toContain("GENERATE_BUTTON_TESTID");
    expect(source).toContain('data-testid="media-node-prompt-save"');
    // 文案层面：生成 ≠ 保存（审计 §5.3「文案必须说清各自结果」）。
    expect(source).toContain('const GENERATE_BUTTON_TEXT = "生成"');
    expect(source).toContain('const PROMPT_SAVE_TEXT = "保存"');
  });

  it("组卡「跑这一组」是主操作", () => {
    const source = groupNodeSource;
    expect(
      markerBefore(source, 'data-testid="group-run-button"', 'data-action-tier="primary"'),
    ).toBe(true);
  });

  it("删除是危险动作：标 danger 档（视觉仍保持次级，不夺主）", () => {
    const source = mediaNodeSource;
    expect(
      markerBefore(source, "data-testid={`${testIdPrefix}-delete`}", 'data-action-tier="danger"'),
    ).toBe(true);
  });
});
