/** TextPreview 的直测：截断断点三档、plain 渲染分支、空正文兜底。
 *
 * 断点判据的常量与实现同源（`PREVIEW_CHAR_LIMIT = 2000`、`PREVIEW_MIN_CUT_RATIO = 0.7`），
 * 期望值按"最多 2000 字、断点不早于 70%"推导，不依赖实现内部变量。
 */

import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { TextPreview, truncateForPreview } from "./TextPreview";

const PREVIEW_LIMIT = 2000;
const MINIMUM_CUT = Math.floor(PREVIEW_LIMIT * 0.7);

afterEach(() => {
  cleanup();
});

describe("truncateForPreview · 断点三档", () => {
  it("段落断点：70% 之后有多个段落断 ⇒ 取 2000 字内最后一个段落断，并标截断", () => {
    // 段落断在 700（早于 70%）与 1402（>= 1400）；应取后者，而不是第一个（实现用 lastIndexOf）。
    const firstParagraphBreak = 700;
    const lastParagraphBreak = firstParagraphBreak * 2 + 2;
    const markdown = `${"甲".repeat(700)}\n\n${"乙".repeat(700)}\n\n${"丙".repeat(800)}`;
    expect(markdown.indexOf("\n\n")).toBe(firstParagraphBreak);
    expect(markdown.lastIndexOf("\n\n")).toBe(lastParagraphBreak);
    expect(lastParagraphBreak).toBeGreaterThanOrEqual(MINIMUM_CUT);
    expect(markdown.length).toBeGreaterThan(PREVIEW_LIMIT);

    const expected = markdown.slice(0, lastParagraphBreak);
    expect(truncateForPreview(markdown)).toEqual({ text: expected, truncated: true });

    render(<TextPreview markdown={markdown} plain={false} fallback="兜底" />);
    expect(screen.getByTestId("canvas-text-preview-truncated")).toBeInTheDocument();
  });

  it("换行断点：没有段落断、70% 之后有多个换行 ⇒ 取最后一个换行", () => {
    // 换行在 1500 与 1801（都 >= 1400）；应取后者，而不是第一个。
    const firstLineBreak = 1500;
    const lastLineBreak = firstLineBreak + 1 + 300;
    const markdown = `${"丁".repeat(1500)}\n${"戊".repeat(300)}\n${"己".repeat(600)}`;
    expect(markdown.indexOf("\n\n")).toBe(-1);
    expect(markdown[firstLineBreak]).toBe("\n");
    expect(markdown.indexOf("\n", firstLineBreak + 1)).toBe(lastLineBreak);
    expect(lastLineBreak).toBeGreaterThanOrEqual(MINIMUM_CUT);
    expect(markdown.length).toBeGreaterThan(PREVIEW_LIMIT);

    expect(truncateForPreview(markdown)).toEqual({
      text: markdown.slice(0, lastLineBreak),
      truncated: true,
    });
  });

  it("最小断点：最后断点都早于 70% ⇒ 不得回退用它，硬切前 2000 字", () => {
    // 段落断 500、换行断 1200，均 < 1400；把闸放到 0 或把比例降到 0.5 都会改走它们。
    const markdown = `${"戊".repeat(500)}\n\n${"己".repeat(698)}\n${"庚".repeat(900)}`;
    expect(markdown.indexOf("\n\n")).toBe(500);
    expect(markdown[1200]).toBe("\n");
    expect(markdown.length).toBeGreaterThan(PREVIEW_LIMIT);

    expect(truncateForPreview(markdown)).toEqual({
      text: markdown.slice(0, PREVIEW_LIMIT),
      truncated: true,
    });
  });
});

describe("TextPreview · 渲染分支", () => {
  it("plain ⇒ 正文渲染在 pre 里（保留换行的那一支）", () => {
    const { container } = render(<TextPreview markdown={"第一行\n第二行"} plain fallback="兜底" />);

    expect(screen.getByText(/第一行/).tagName).toBe("PRE");
    expect(container.querySelector("pre")).not.toBeNull();
  });

  it("非 plain ⇒ 正文渲染在普通 div 里（不挂 pre）", () => {
    const { container } = render(
      <TextPreview markdown={"第一行\n第二行"} plain={false} fallback="兜底" />,
    );

    expect(screen.getByText(/第一行/).tagName).toBe("DIV");
    expect(container.querySelector("pre")).toBeNull();
  });

  it("空正文 ⇒ 显示 fallback 文本而不是空块（且不标截断）", () => {
    const { container } = render(<TextPreview markdown="" plain={false} fallback="空卡的名字" />);

    expect(screen.getByText("空卡的名字")).toBeInTheDocument();
    expect(container.textContent).toBe("空卡的名字");
    expect(screen.queryByTestId("canvas-text-preview-truncated")).toBeNull();
  });
});
