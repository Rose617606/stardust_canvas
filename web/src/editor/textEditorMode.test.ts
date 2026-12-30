import { describe, expect, it } from "vitest";
import { isPlainTextPath, resolveTextEditorMode } from "./textEditorMode";
import { RICH_MARKDOWN_MAX_CHARS } from "./constants";

describe("resolveTextEditorMode（逐字）", () => {
  it("plain 优先于长度：60 万字符的 .txt 仍是 plain-text", () => {
    const huge = "a".repeat(RICH_MARKDOWN_MAX_CHARS + 100_000);
    expect(resolveTextEditorMode(huge, true)).toBe("plain-text");
  });

  it("边界两侧：50 万字符是 rich-markdown，50 万零 1 才落 source-markdown", () => {
    expect(resolveTextEditorMode("a".repeat(RICH_MARKDOWN_MAX_CHARS), false)).toBe("rich-markdown");
    expect(resolveTextEditorMode("a".repeat(RICH_MARKDOWN_MAX_CHARS + 1), false)).toBe(
      "source-markdown",
    );
  });

  it("空正文是 rich-markdown（不是 plain）", () => {
    expect(resolveTextEditorMode("", false)).toBe("rich-markdown");
  });

  it("判据是 UTF-16 码元数：一半是星平面字符时，码元数比码点数先撞线", () => {
    // 星平面字符在 JS 里算 2 个码元——25 万个 emoji = 50 万码元，正好是边界值。
    const astral = "😀".repeat(RICH_MARKDOWN_MAX_CHARS / 2);
    expect(astral.length).toBe(RICH_MARKDOWN_MAX_CHARS);
    expect(resolveTextEditorMode(astral, false)).toBe("rich-markdown");
    expect(resolveTextEditorMode(`${astral}😀`, false)).toBe("source-markdown");
  });
});

describe("isPlainTextPath", () => {
  it("没有 path 时不是 plain", () => {
    expect(isPlainTextPath(undefined)).toBe(false);
    expect(isPlainTextPath("")).toBe(false);
  });

  it("先小写化再比：大写 .TXT 也算纯文本", () => {
    expect(isPlainTextPath("notes/UPPER.TXT")).toBe(true);
  });

  it(".md 不是纯文本（后缀必须真的以 .txt 结尾）", () => {
    expect(isPlainTextPath("text/alpha.md")).toBe(false);
    expect(isPlainTextPath("text/alpha.txt.md")).toBe(false);
  });
});
