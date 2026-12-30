/** 标签名输入共用的两件：**长度闸**与**输入框皮**。
 *
 * 两处输入（管理面板的内联改名/新建关键词、节点快选面板的新建关键词）
 * 必须遵守同一套语义，否则同一段输入在两个入口给出不同结果：
 * - 输入法合成期间放行原始串，合成结束才按显示宽度截断；
 * - 截断发生时提示一次，回到限内后重新武装提示。
 */

import { useCallback, useMemo, useRef } from "react";
import {
  CANVAS_TAG_NAME_MAX_LENGTH,
  countCanvasTagNameUnits,
  truncateCanvasTagName,
} from "./tagRegistry";

export interface TagNameInputLimit {
  acceptChange(value: string): string;
  startComposition(): void;
  finishComposition(value: string): string;
}

interface LimitGateState {
  /** 是否处于输入法合成阶段（此时的值是拼音串等半成品）。 */
  composing: boolean;
  /** 本轮超限是否已经提示过，避免同一段输入反复弹同一条提示。 */
  overflowNotified: boolean;
}

/** 按显示宽度裁到上限以内的前缀（字素整块进出，不切半个字符）。 */
function clipToLimit(rawValue: string): string {
  return truncateCanvasTagName(rawValue);
}

/** 宽度是否仍**严格低于**上限；恰好等于上限时视为"已提示过"不复位。 */
function staysUnderLimit(text: string): boolean {
  return countCanvasTagNameUnits(text) < CANVAS_TAG_NAME_MAX_LENGTH;
}

/** 名字输入的长度闸。 */
export function useTagNameInputLimit(onLimitReached: () => void): TagNameInputLimit {
  // 用一个可变对象承载闸门状态：三个入口读写同一份，避免多个 ref 各自漂移。
  const gateRef = useRef<LimitGateState>({ composing: false, overflowNotified: false });
  // 回调每次渲染可能换新；存进 ref，闸门自身保持稳定，不因回调换新而重建。
  const notifyRef = useRef(onLimitReached);
  notifyRef.current = onLimitReached;

  const settleValue = useCallback((rawValue: string): string => {
    const clipped = clipToLimit(rawValue);
    const gate = gateRef.current;

    if (clipped !== rawValue && !gate.overflowNotified) {
      notifyRef.current();
      gate.overflowNotified = true;
    }

    // 宽度回落到上限以下才重新武装：用户继续输入会再次截断，但不会重复提示。
    if (staysUnderLimit(clipped)) {
      gate.overflowNotified = false;
    }

    return clipped;
  }, []);

  return useMemo(
    () => ({
      acceptChange(rawValue: string): string {
        return gateRef.current.composing ? rawValue : settleValue(rawValue);
      },
      startComposition(): void {
        gateRef.current.composing = true;
      },
      finishComposition(rawValue: string): string {
        gateRef.current.composing = false;
        return settleValue(rawValue);
      },
    }),
    [settleValue],
  );
}

/**
 * 标签名输入框的共用样式：28px 高、浅底色与描边、控件档圆角，
 * 焦点走主题 ring。管理面板的内联改名与两处新建格共用，保证三处同面貌。
 */
export const TAG_NAME_INPUT_CLASS =
  "h-7 min-w-0 flex-1 rounded-sm border border-input bg-input px-2 font-sans text-[13px] text-foreground transition-colors outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring";
