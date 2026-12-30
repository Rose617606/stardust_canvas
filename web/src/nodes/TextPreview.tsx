/** 卡片上的正文预览。
 *
 * 卡片只显示截断后的只读正文；完整编辑在独立的编辑窗里完成。因此这里的目标是
 * "一眼可读、节点可拖"：给预览一个硬上限，并尽量在段落或换行边界断开。
 *
 * 截断判据（三档，顺序不能换）：
 *
 * 1. 超过 2000 个 UTF-16 码元才截；
 * 2. 优先在空行（`\n\n`）断，其次在换行（`\n`）断，但断点都不得早于上限的 70%
 *    ——否则一段 2000 字的连续正文会被砍得过短；
 * 3. 两个边界都不合格就硬切在上限处，仍标记为已截断。
 *
 * 预览按纯文本渲染：`.txt` 走 `pre` 保留换行，其余同样只显示文本，不做
 * markdown → HTML 的富渲染。
 */

import { useMemo, type ReactNode } from "react";

const PREVIEW_CHAR_LIMIT = 2e3;
const PREVIEW_MIN_CUT_RATIO = 0.7;
const PARAGRAPH_BREAK = "\n\n";
const LINE_BREAK = "\n";
const NO_BREAK_FOUND = -1;

export interface TruncatedPreview {
  text: string;
  truncated: boolean;
}

/** 在可读的边界上找断点；返回 -1 表示没有合格边界，需要硬切。 */
function findPreviewBreak(head: string): number {
  const minimumCut = Math.floor(PREVIEW_CHAR_LIMIT * PREVIEW_MIN_CUT_RATIO);
  const paragraphBreakIndex = head.lastIndexOf(PARAGRAPH_BREAK);
  if (paragraphBreakIndex >= minimumCut) return paragraphBreakIndex;
  const lineBreakIndex = head.lastIndexOf(LINE_BREAK);
  if (lineBreakIndex >= minimumCut) return lineBreakIndex;
  return NO_BREAK_FOUND;
}

/** 生成卡片预览：超长正文在合格边界处截断，否则硬切到上限。 */
export function truncateForPreview(markdown: string): TruncatedPreview {
  if (markdown.length <= PREVIEW_CHAR_LIMIT) {
    return { text: markdown, truncated: false };
  }
  const head = markdown.slice(0, PREVIEW_CHAR_LIMIT);
  const breakIndex = findPreviewBreak(head);
  const text = breakIndex === NO_BREAK_FOUND ? head : markdown.slice(0, breakIndex);
  return { text: text.trimEnd(), truncated: true };
}

export interface TextPreviewProps {
  markdown: string;
  /** `.txt` 走 `pre` 保留换行；其余按普通文本流显示。 */
  plain: boolean;
  /** 正文为空时的兜底文本（保证卡片总有一个可读的锚）。 */
  fallback: string;
}

const PREVIEW_BLOCK_CLASS =
  "line-clamp-6 text-[12px] leading-[1.55] whitespace-pre-wrap break-all text-secondary-foreground";
const PLAIN_PRE_CLASS = "m-0 font-sans text-[12px] leading-[1.55] whitespace-pre-wrap break-all";
const TRUNCATION_NOTICE_CLASS =
  "mt-1.5 border-t border-dashed border-rule pt-1.5 text-[12px] text-muted-foreground";
const TRUNCATION_NOTICE_TEXT = "正文过长，此处只显示前 2000 字";

function TruncationNotice(): ReactNode {
  return (
    <div className={TRUNCATION_NOTICE_CLASS} data-testid="canvas-text-preview-truncated">
      {TRUNCATION_NOTICE_TEXT}
    </div>
  );
}

function PreviewText({ text, plain }: { text: string; plain: boolean }): ReactNode {
  // `pre` 清掉 UA 的等宽字体与 margin，字号/行高与父块显式对齐
  // （Tailwind 没有"继承字号"的档，不能靠 text-[inherit]）。
  return plain ? <pre className={PLAIN_PRE_CLASS}>{text}</pre> : <div>{text}</div>;
}

export function TextPreview({ markdown, plain, fallback }: TextPreviewProps) {
  const preview = useMemo(() => truncateForPreview(markdown), [markdown]);

  if (markdown.length === 0) {
    // 空正文：兜底文字降一档对比度，与"有正文"的预览区分开。
    return <div className={`${PREVIEW_BLOCK_CLASS} text-muted-foreground`}>{fallback}</div>;
  }

  return (
    <div className={PREVIEW_BLOCK_CLASS}>
      <PreviewText text={preview.text} plain={plain} />
      {preview.truncated ? <TruncationNotice /> : null}
    </div>
  );
}
