/** 标签名输入的长度闸 —— 直接跑 `useTagNameInputLimit` 真身。
 *
 * 三个判据各自能咬住一类改坏方式：
 * - N1：上限值本身**不复位**提示（把 `<` 改成 `<=` 会多发一次提示，本组必红）；
 * - N2：输入法合成期间原样放行、合成结束才按显示宽度截断（提前截断或合成后不截断都红）；
 * - N3：回落到上限以下后提示重新武装（删掉复位那一格，第二次超限不再提示，本组必红）。
 *
 * 宽度规则来自 `tagRegistry`：中文一字 2 格、上限 12 格。夹具据此构造
 * "恰好 12 格"与"14 格"两种名字，并在文件内先钉常量，避免宽度规则漂移后
 * 用例悄悄失去区分力。
 */

import { describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { CANVAS_TAG_NAME_MAX_LENGTH, countCanvasTagNameUnits } from "./tagRegistry";
import { useTagNameInputLimit } from "./tagNameInput";

const WIDE_CHAR = "人";
/** 6 个中文 = 12 格 = 恰好到上限。 */
const AT_LIMIT_NAME = WIDE_CHAR.repeat(6);
/** 7 个中文 = 14 格 = 超过上限，截断后应回到 `AT_LIMIT_NAME`。 */
const OVER_LIMIT_NAME = WIDE_CHAR.repeat(7);

function setupLimiter() {
  const notify = vi.fn();
  const { result } = renderHook(() => useTagNameInputLimit(notify));
  return { notify, result };
}

describe("tagNameInput：长度闸", () => {
  it("夹具前提：上限 12 格，且 6/7 个中文分别是 12/14 格", () => {
    expect(CANVAS_TAG_NAME_MAX_LENGTH).toBe(12);
    expect(countCanvasTagNameUnits(AT_LIMIT_NAME)).toBe(CANVAS_TAG_NAME_MAX_LENGTH);
    expect(countCanvasTagNameUnits(OVER_LIMIT_NAME)).toBeGreaterThan(CANVAS_TAG_NAME_MAX_LENGTH);
  });

  it("N1 恰好上限不提示；超限截断并提示一次；恰好上限不复位提示（< 不是 <=）", () => {
    const { notify, result } = setupLimiter();

    // 恰好 12 格：不截断，也就不该提示。
    expect(result.current.acceptChange(AT_LIMIT_NAME)).toBe(AT_LIMIT_NAME);
    expect(notify).not.toHaveBeenCalled();

    // 14 格：截到 12 格，提示一次。
    expect(result.current.acceptChange(OVER_LIMIT_NAME)).toBe(AT_LIMIT_NAME);
    expect(notify).toHaveBeenCalledTimes(1);

    // 再回到恰好 12 格：仍不提示，且**不复位**"已提示"。
    expect(result.current.acceptChange(AT_LIMIT_NAME)).toBe(AT_LIMIT_NAME);
    expect(notify).toHaveBeenCalledTimes(1);

    // 再次超限：因为上一格恰好等于上限、没有复位，这里不该再提示。
    // 若把 `count < MAX` 改成 `<=`，上一格会把提示复位，此处会变成第 2 次提示。
    expect(result.current.acceptChange(OVER_LIMIT_NAME)).toBe(AT_LIMIT_NAME);
    expect(notify).toHaveBeenCalledTimes(1);
  });

  it("N2 合成期原样放行不截断；合成结束按显示宽度截断并提示", () => {
    const { notify, result } = setupLimiter();

    result.current.startComposition();
    // 合成期间的串是半成品（拼音等），必须原样交给输入框，不能截。
    expect(result.current.acceptChange(OVER_LIMIT_NAME)).toBe(OVER_LIMIT_NAME);
    expect(notify).not.toHaveBeenCalled();

    // 合成结束：按显示宽度截断到上限，并提示一次。
    expect(result.current.finishComposition(OVER_LIMIT_NAME)).toBe(AT_LIMIT_NAME);
    expect(notify).toHaveBeenCalledTimes(1);

    // 合成结束后回到普通输入路径：恰好上限不提示。
    expect(result.current.acceptChange(AT_LIMIT_NAME)).toBe(AT_LIMIT_NAME);
    expect(notify).toHaveBeenCalledTimes(1);
  });

  it("N3 回落到上限以下后重新武装：再次超限会再提示一次", () => {
    const { notify, result } = setupLimiter();

    expect(result.current.acceptChange(OVER_LIMIT_NAME)).toBe(AT_LIMIT_NAME);
    expect(notify).toHaveBeenCalledTimes(1);

    // 2 格 < 12 格：提示复位。
    expect(result.current.acceptChange(WIDE_CHAR)).toBe(WIDE_CHAR);
    expect(notify).toHaveBeenCalledTimes(1);

    // 再冲上限：重新提示一次。
    expect(result.current.acceptChange(OVER_LIMIT_NAME)).toBe(AT_LIMIT_NAME);
    expect(notify).toHaveBeenCalledTimes(2);
  });
});
