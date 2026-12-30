/** P-225：把一次回复里的**连续过程行**收成一行可展开的摘要。
 *
 * ## 为什么要有这一层
 *
 * 每条 thinking / tool_step 已默认折叠，但一次回复有 N 个步骤时，屏幕上仍是
 * N 行「思考中… / bash / 读取文件…」——中间步骤不必逐条占用对话框。
 * 本层把**相邻的过程行**合成一个组，收起态只留一行摘要，点开才逐条显示。
 *
 * ## 分组规则（故意简单）
 *
 * - 过程行 = `thinking`（推理）与 `tool_step`（工具调用）；
 * - **只合并相邻的**过程行；正文 / 错误 / 已停止 / 文件行都会打断分组。
 *   Why 不按“整轮”合并：过程行与正文交替出现时，正文是用户要读的答案，不能因为
 *   前后都有工具调用就被挪到组后面；按相邻合并保持时间顺序与阅读顺序一致。
 * - 单条过程行**不套摘要**：它本身已经是一行，再套一层只增加一次点击，不省空间。
 *
 * ## 摘要文案
 *
 * 「处理中：3 个步骤（已完成 1，失败 1，进行中 1）」/「3 个步骤（全部完成）」。
 * 失败计数始终出现在收起态，并且渲染层同时给图标（不只靠颜色）。
 *
 * 纯函数、不碰 DOM/socket；渲染件在 `AgentChatSidebar.tsx`（`ChatProcessGroupRow`）。
 */

import {
  CHAT_TOOL_STATUS_ERROR,
  CHAT_TOOL_STATUS_PENDING,
  CHAT_TOOL_STATUS_RUNNING,
  type ChatMessage,
} from "./chatMessages";

/** 至少 2 条过程行才值得收成摘要（1 条不套）。 */
const PROCESS_GROUP_MIN_STEPS = 2;

/** 全部完成时的短语（渲染在括号里）。 */
export const PROCESS_GROUP_ALL_DONE_TEXT = "全部完成";

export const PROCESS_STEP_UNIT = "个步骤";
export const PROCESS_GROUP_RUNNING_PREFIX = "处理中：";
export const PROCESS_GROUP_DETAIL_OPEN = "（";
export const PROCESS_GROUP_DETAIL_CLOSE = "）";
export const PROCESS_GROUP_DETAIL_SEPARATOR = "，";
const PROCESS_GROUP_DETAIL_COMPLETED_PREFIX = "已完成";
const PROCESS_GROUP_DETAIL_FAILED_PREFIX = "失败";
const PROCESS_GROUP_DETAIL_RUNNING_PREFIX = "进行中";

/** 摘要里的一个分句；`danger` 由渲染层换成 `--destructive` + 图标。 */
export interface ProcessGroupDetailPart {
  readonly text: string;
  readonly tone: "muted" | "danger";
}

export interface ProcessGroupSummary {
  readonly total: number;
  readonly completed: number;
  readonly failed: number;
  readonly running: number;
  /** 收起态一行的完整文案；失败数已包含在内。 */
  readonly label: string;
  readonly detailParts: readonly ProcessGroupDetailPart[];
}

export type ChatRow =
  | { readonly kind: "message"; readonly message: ChatMessage }
  | {
      readonly kind: "process-group";
      readonly id: string;
      readonly messages: readonly ChatMessage[];
    };

export function isProcessMessage(message: ChatMessage): boolean {
  return message.type === "thinking" || message.type === "tool_step";
}

type ProcessStepStatus = "completed" | "failed" | "running";

/** 单条过程行的状态归类。
 *
 * - 工具：`error` → 失败；`pending` / `running` 或仍在流式 → 进行中；其余算完成
 *   （未知状态不冒充失败——失败必须来自协议给的 `error`，这是“失败要看得见”的反面：
 *   也不能把没失败的说成失败）。
 * - 思考：随流式收口。
 */
function classifyProcessStep(message: ChatMessage): ProcessStepStatus {
  if (message.type === "tool_step") {
    if (message.toolStatus === CHAT_TOOL_STATUS_ERROR) return "failed";
    if (
      message.toolStatus === CHAT_TOOL_STATUS_PENDING ||
      message.toolStatus === CHAT_TOOL_STATUS_RUNNING ||
      message.streaming === true
    ) {
      return "running";
    }
    return "completed";
  }
  return message.streaming === true ? "running" : "completed";
}

/** 一组过程行 → 收起态摘要。计数与文案一起给出，避免渲染层再拼一遍。 */
export function summarizeProcessGroup(
  messages: readonly ChatMessage[],
): ProcessGroupSummary {
  let completed = 0;
  let failed = 0;
  let running = 0;
  for (const message of messages) {
    const status = classifyProcessStep(message);
    if (status === "completed") completed += 1;
    else if (status === "failed") failed += 1;
    else running += 1;
  }
  const total = messages.length;
  const detailParts: ProcessGroupDetailPart[] = [];
  if (total > 0 && completed === total) {
    detailParts.push({ text: PROCESS_GROUP_ALL_DONE_TEXT, tone: "muted" });
  } else {
    if (completed > 0) {
      detailParts.push({
        text: `${PROCESS_GROUP_DETAIL_COMPLETED_PREFIX} ${completed}`,
        tone: "muted",
      });
    }
    if (failed > 0) {
      detailParts.push({
        text: `${PROCESS_GROUP_DETAIL_FAILED_PREFIX} ${failed}`,
        tone: "danger",
      });
    }
    if (running > 0) {
      detailParts.push({
        text: `${PROCESS_GROUP_DETAIL_RUNNING_PREFIX} ${running}`,
        tone: "muted",
      });
    }
  }
  const lead = `${total} ${PROCESS_STEP_UNIT}`;
  const prefix = running > 0 ? PROCESS_GROUP_RUNNING_PREFIX : "";
  const detail =
    detailParts.length > 0
      ? `${PROCESS_GROUP_DETAIL_OPEN}${detailParts
          .map((part) => part.text)
          .join(PROCESS_GROUP_DETAIL_SEPARATOR)}${PROCESS_GROUP_DETAIL_CLOSE}`
      : "";
  return {
    total,
    completed,
    failed,
    running,
    label: `${prefix}${lead}${detail}`,
    detailParts,
  };
}

/** 消息列表 → 渲染行。只有**连续 ≥2 条**过程行会合成一组。 */
export function buildChatRows(messages: readonly ChatMessage[]): ChatRow[] {
  const rows: ChatRow[] = [];
  let index = 0;
  while (index < messages.length) {
    const message = messages[index];
    if (message === undefined) break;
    if (!isProcessMessage(message)) {
      rows.push({ kind: "message", message });
      index += 1;
      continue;
    }
    let runEnd = index + 1;
    while (runEnd < messages.length && isProcessMessage(messages[runEnd]!)) {
      runEnd += 1;
    }
    const run = messages.slice(index, runEnd);
    if (run.length >= PROCESS_GROUP_MIN_STEPS) {
      const first = run[0]!;
      // 组 id 取首条消息 id：后续步骤追加到组尾时组身份不变，用户的展开态不会被重置。
      rows.push({
        kind: "process-group",
        id: `process-group:${first.id}`,
        messages: run,
      });
    } else {
      for (const single of run) {
        rows.push({ kind: "message", message: single });
      }
    }
    index = runEnd;
  }
  return rows;
}
