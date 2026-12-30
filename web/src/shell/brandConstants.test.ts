/** 品牌文案单一事实来源的直连契约（2026-10-28 品牌定稿）。
 *
 * Why 直接断言字面量：`LoginBrandHero.test.tsx` 和 `BrandMark.test.tsx` 各钉了
 * 消费者侧的一部分，但没有任何文件 import `brandConstants` 本身——常量被改成
 * 旧名或错字时，只有恰好走过某个消费者的断言才会响。本文件把**导出值**当契约：
 * 用户逐字给定的四行文案、品牌名/产品名、锁版路径都必须原样；旧品牌名
 * 不许混进品牌值。
 */
import { describe, expect, it } from "vitest";

import {
  BRAND_DESCRIPTION,
  BRAND_EMPHASIS,
  BRAND_EYEBROW,
  BRAND_HEADLINE,
  BRAND_LOCKUP_SRC,
  BRAND_NAME,
  BRAND_PRODUCT_NAME,
} from "./brandConstants";

const PINNED_BRAND_COPY = {
  BRAND_NAME: "Stardust",
  BRAND_PRODUCT_NAME: "Stardust Canvas",
  BRAND_EYEBROW: "STARDUST · LOCAL AI VIDEO WORKFLOW",
  BRAND_HEADLINE: "AI 视频，告别按秒计费。",
  BRAND_EMPHASIS: "告别积分焦虑。",
  BRAND_DESCRIPTION: "让 AI 视频生成跑在自己的算力上，把创作主动权交还给自己。",
  BRAND_LOCKUP_SRC: "/brand/stardust-canvas-lockup-dark.png",
} as const;

const ACTUAL_BRAND_VALUES = {
  BRAND_NAME,
  BRAND_PRODUCT_NAME,
  BRAND_EYEBROW,
  BRAND_HEADLINE,
  BRAND_EMPHASIS,
  BRAND_DESCRIPTION,
  BRAND_LOCKUP_SRC,
} as const;

describe("brandConstants · 用户给定文案逐字钉住", () => {
  it("每个导出值等于定稿字面量", () => {
    expect(ACTUAL_BRAND_VALUES).toEqual(PINNED_BRAND_COPY);
  });

  it("产品名由品牌名派生（改品牌名必须同步产品名）", () => {
    expect(BRAND_PRODUCT_NAME).toBe(`${BRAND_NAME} Canvas`);
  });

  it("品牌值里不混入旧品牌名", () => {
    for (const value of Object.values(ACTUAL_BRAND_VALUES)) {
      expect(value).not.toMatch(/\u6d41\u574a/);
    }
  });
});
