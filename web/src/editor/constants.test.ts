import { describe, expect, it } from "vitest";

import {
  DRAFT_SAVE_DEBOUNCE_MS,
  RICH_MARKDOWN_MAX_CHARS,
  SOURCE_EDITOR_UI_ID,
} from "./constants";

// 这些期望值必须保持字面量：若从常量自身取值，改常量后测试会跟着变绿，
// 等于没有钉住编辑器种类切换点、草稿保存节拍和 DOM 标记。
describe("editor constants · 字面量契约", () => {
  it("富文本上限是 5e5 字符", () => {
    expect(RICH_MARKDOWN_MAX_CHARS).toBe(5e5);
  });

  it("源码编辑器 UI 标记是固定字符串", () => {
    expect(SOURCE_EDITOR_UI_ID).toBe("canvas-text-large-markdown-editor");
  });

  it("草稿保存防抖是 800ms", () => {
    expect(DRAFT_SAVE_DEBOUNCE_MS).toBe(800);
  });
});
