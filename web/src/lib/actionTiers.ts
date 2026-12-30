/** 四层动作语义（UX-03）。
 *
 * 第 4.4 节定的四档：主操作（每区一个，如「生成」「跑这一组」）／次操作（保存、详情、
 * 导入、刷新）／弱操作（关系、复制、更多）／危险操作（删除、覆盖、恢复，远离主操作）。
 *
 * Why 要这一层而不是各处直接写 variant：早先同一个"主操作"在媒体卡上是
 * `ghost` ＋手写细边（生成钮），在失败卡上是 `default`（重试钮）——同角色两种皮肤，
 * 跨页看就是"动作层级不统一"。把「档 → 变体」收成**单一映射**，
 * 再给每颗钮标 `data-action-tier`：改档只改这里，测试也能按档断言。
 *
 * 危险档的例外（记录）：媒体卡「删除」标 `danger` 档但**视觉保持次级钮**（hover 转红），
 * 不用 `destructive` 实心红——P-275 返工已拍「删除不夺主」，实心红会把失败卡上的
 * 恢复路径（重试）压下去。`actionTierProps("danger")` 只给确实要实心红的地方用。
 */

import type { VariantProps } from "class-variance-authority";

import { buttonVariants } from "../components/ui/button";

/** 四档语义名（值即 `data-action-tier` 的取值）。 */
export const ACTION_TIERS = {
  primary: "primary",
  secondary: "secondary",
  weak: "weak",
  danger: "danger",
} as const;

export type ActionTier = (typeof ACTION_TIERS)[keyof typeof ACTION_TIERS];

type ButtonVariant = NonNullable<VariantProps<typeof buttonVariants>["variant"]>;

/** 档 → 变体：**唯一映射**（同一角色跨处同 variant）。 */
export const ACTION_TIER_VARIANTS: Record<ActionTier, ButtonVariant> = {
  primary: "default",
  secondary: "secondary",
  weak: "ghost",
  danger: "destructive",
};

/** 直接摊进 `<Button {...actionTierProps(tier)}>`：变体与档位标记一起给。 */
export function actionTierProps(tier: ActionTier): {
  variant: ButtonVariant;
  "data-action-tier": ActionTier;
} {
  return { variant: ACTION_TIER_VARIANTS[tier], "data-action-tier": tier };
}
