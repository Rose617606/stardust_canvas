/** 文本编辑器种类的判定。
 *
 * 判定次序有语义：**纯文本优先于长度**。`.txt` 文件无论多大都必须走 textarea，
 * 不能被长文本规则推进 markdown 源码编辑器——反过来的话，打开一个大 txt 会
 * 落到 CodeMirror，与文件类型不符。
 *
 * 长度按 **UTF-16 码元数** 计（`String#length` 的原生口径）：星平面字符算 2。
 * 判据直接取字符串长度，不做码点遍历，因此同一段正文在任何调用点都得到
 * 同一个种类结论。
 */

import { PLAIN_TEXT_EXTENSION, RICH_MARKDOWN_MAX_CHARS, type TextEditorMode } from "./constants";

/** 纯文本编辑器种类：文件类型优先于长度，`.txt` 无论多大都走 textarea。 */
const PLAIN_TEXT_MODE = "plain-text";

/** 按"是否纯文本"与正文长度选择编辑器种类。 */
export function resolveTextEditorMode(markdown: string, plain: boolean): TextEditorMode {
  return plain
    ? PLAIN_TEXT_MODE
    : markdown.length <= RICH_MARKDOWN_MAX_CHARS
      ? "rich-markdown"
      : "source-markdown";
}

/**
 * 路径是否指向纯文本文件。
 *
 * 没有路径时一律按非纯文本处理（例如尚未落盘的草稿）；比较前先小写化，
 * 让 `.TXT` 与 `.txt` 走同一条路。
 */
export function isPlainTextPath(path: string | undefined): boolean {
  return !!path && path.toLowerCase().endsWith(PLAIN_TEXT_EXTENSION);
}
