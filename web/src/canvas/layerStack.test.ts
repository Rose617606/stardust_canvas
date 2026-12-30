/** 画布层级：**档位顺序契约**（P-398）。
 *
 * 只钉一件事：放大层的档位数字严格大于详情框。以后谁把详情框提到 71、
 * 忘了同步放大层，这条当场红——不用等真机截图才发现"图又被压住了"。
 *
 * ★ 边界：这是**常量之间的顺序断言**，不是布局证明。jsdom 不做层叠，
 * "放大图真的盖在详情窗上、没被裁/遮"仍由独立 Playwright 实例截图证明。
 */

import { describe, expect, it } from "vitest";

import {
  CANVAS_LAYER_Z_CLASS,
  IMAGE_LIGHTBOX_Z_CLASS,
  MEDIA_DETAIL_DIALOG_Z_CLASS,
} from "./layerStack";

/** 从 Tailwind 任意值 z 类（`z-[60]`）里读出数字。 */
function zNumber(zClass: string): number {
  const match = /^z-\[(\d+)\]$/.exec(zClass);
  expect(match, `不是合法的 Tailwind z 档：${zClass}`).not.toBeNull();
  return Number(match?.[1]);
}

describe("画布层级契约（P-398）", () => {
  it("放大层档位严格高于详情框档位", () => {
    expect(zNumber(IMAGE_LIGHTBOX_Z_CLASS)).toBeGreaterThan(
      zNumber(MEDIA_DETAIL_DIALOG_Z_CLASS),
    );
  });

  it("三档互不相同且顺序为 提示 < 详情 < 放大层之上的浮层", () => {
    const notice = zNumber(CANVAS_LAYER_Z_CLASS.NOTICE);
    const dialog = zNumber(CANVAS_LAYER_Z_CLASS.DIALOG);
    const aboveDialog = zNumber(CANVAS_LAYER_Z_CLASS.ABOVE_DIALOG);
    expect(notice).toBeLessThan(dialog);
    expect(dialog).toBeLessThan(aboveDialog);
    expect(new Set([notice, dialog, aboveDialog]).size).toBe(3);
  });
});
