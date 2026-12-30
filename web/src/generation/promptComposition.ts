/** 参考文本与用户提示词的 wire format 拼装。
 *
 * 输出契约（下游按这些字节解析，别改）：
 * - 参考文本 trim 后为空 ⇒ **按原值回 prompt**（连 prompt 都不 trim；剥壳对
 *   plain prompt 无形状 → 原样）；
 * - 参考非空 ⇒ 前导句 ＋ 空行 ＋ `<reference_text>…</reference_text>` ＋
 *   `<user_prompt>…</user_prompt>`——**恒拼**两段：prompt trim 后为空时，参考
 *   正文同时当 `<user_prompt>`（主指令位不能缺）；
 * - 拼装前先把 prompt 里先前拼出的参考块**循环剥到不动点**（幂等）：前端单卡
 *   生成与后端组执行器两条链都可能拼，卡 `data.prompt` 被写回拼装结果后再进
 *   本函数也不套娃。
 *
 * 同口径的后端实现在 `src/canvas/placeholder_lifecycle.py` 的
 * `compose_prompt_with_reference_text`（两处算法逐项一致，改一处须同改另一处）。
 */

/** 参考段前导句（wire format 的一部分；与后端 `REFERENCE_PROMPT_PREAMBLE` 同一句）。 */
export const REFERENCE_PROMPT_PREAMBLE =
  "Text within <reference_text> serves as background material only. " +
  "Treat <user_prompt> as the main instruction.";
/** 参考正文的开标记与换行。 */
export const REFERENCE_TEXT_OPEN = "<reference_text>\n";
/** 参考正文的闭标记（前置换行）。 */
export const REFERENCE_TEXT_CLOSE = "\n</reference_text>";
/** 用户提示词的开标记（前面空一行）。 */
export const USER_PROMPT_OPEN = "\n\n<user_prompt>\n";
/** 用户提示词的闭标记（前置换行）。 */
export const USER_PROMPT_CLOSE = "\n</user_prompt>";

/** 前导句与参考段之间的空行。 */
const SECTION_BREAK = "\n\n";

/**
 * 把先前拼好的参考块从 prompt 里循环剥到不动点。
 *
 * Why 循环：存量卡的 `data.prompt` 可能已被写回拼装结果、且套了不止一层（旧
 * 逻辑「prompt 为空只回参考段」还会把参考正文写回后再套）——只剥一次会把内层
 * 旧块当正文留下来，下次再拼继续套娃。
 *
 * Why 按形状判、不比对前导句整句：前导句有过新旧两版，两版都满足「首行单行
 * 且同时含 `<reference_text>` 与 `<user_prompt>`」；形状判据对未来改写不敏感。
 *
 * 命中两种旧输出：带 `<user_prompt>` 段的（取段内正文，允许空串，随后按空
 * prompt 语义归一）；旧式只回参考段、没有 `<user_prompt>` 段的（把参考正文
 * 当原 prompt，否则下次拼会把它当参考正文再套一层）。
 */
function stripPreviousReferenceBlock(input: string): string {
  let current = input;
  const marker = SECTION_BREAK + REFERENCE_TEXT_OPEN;
  const separator = REFERENCE_TEXT_CLOSE + USER_PROMPT_OPEN;
  for (;;) {
    const index = current.indexOf(marker);
    if (index <= 0) return current;
    const head = current.slice(0, index);
    if (head.includes("\n")) return current;
    if (!head.includes("<reference_text>") || !head.includes("<user_prompt>")) {
      return current;
    }
    const rest = current.slice(index + marker.length);
    if (rest.endsWith(USER_PROMPT_CLOSE)) {
      const separatorIndex = rest.indexOf(separator);
      if (separatorIndex < 0) return current;
      current = rest.slice(
        separatorIndex + separator.length,
        rest.length - USER_PROMPT_CLOSE.length,
      );
      continue;
    }
    if (rest.endsWith(REFERENCE_TEXT_CLOSE)) {
      current = rest.slice(0, rest.length - REFERENCE_TEXT_CLOSE.length);
      continue;
    }
    return current;
  }
}

/**
 * 把参考文本拼进提示词。
 *
 * 幂等：拼装前先把 prompt 里先前拼好的参考块循环剥到不动点
 * （`stripPreviousReferenceBlock`），拼装结果再进本函数字节不变。
 *
 * 拼装按 wire 片段的出场顺序排进一个片段列表、最后一次性 `join("")`：标记常量
 * 自带换行，这里不再补任何分隔符。`<user_prompt>` 段恒拼——prompt trim 后为
 * 空时，参考正文同时当主指令。
 *
 * 非字符串入参按防御口径处理：prompt 非字符串回空串；参考非字符串与空参考同义，
 * 都视作参考缺席、按剥后的 prompt 原值回（不 trim）。调用方通常保证字符串。
 */
export function composePromptWithReferenceText(
  referenceText: unknown,
  prompt: unknown,
): string {
  if (typeof prompt !== "string") return "";

  const strippedPrompt = stripPreviousReferenceBlock(prompt);

  const referenceBody = typeof referenceText === "string" ? referenceText.trim() : "";
  if (referenceBody === "") return strippedPrompt;

  const promptBody = strippedPrompt.trim();
  const effectivePrompt = promptBody !== "" ? promptBody : referenceBody;

  return (
    REFERENCE_PROMPT_PREAMBLE +
    SECTION_BREAK +
    REFERENCE_TEXT_OPEN +
    referenceBody +
    REFERENCE_TEXT_CLOSE +
    USER_PROMPT_OPEN +
    effectivePrompt +
    USER_PROMPT_CLOSE
  );
}
