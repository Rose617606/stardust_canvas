/** agent 聊天窗的**消息模型与最小状态机**（纯数据层，不碰 DOM / WS）。
 *
 * 依据＝《智能体聊天窗口帧协议契约》（内部设计文档）（帧的单一事实来源）与
 * `useChat`/ `MessageBubble`/ `useChatCancel`。
 *
 * ## 本文件管什么
 *
 * - 五种消息型（text / thinking / error / cancelled / file_added）里，**本版有入口的三种**
 *   在这里落地：用户与助手的 `text`、错误帧产生的 `error`、停止动作产生的 `cancelled`；
 * - `thinking` / `file_added` **模型与渲染都支持**，但当前网关没有推它们的帧
 *  （契约第 4 节只钉了 `part_delta` / `session_idle`，且两条都标「本仓不建」）⇒ 现场点不出来，
 *   不是渲染缺失。接脑/推流落地后直接复用这两型。
 *
 * ## busy / pendingReasons
 *
 * `busy = pendingReasons.length > 0`。另有 `agentRunning` 一路（同一个判据的另一个
 * 或项），本仓的网关桩不发 `session_status_changed`，所以这里只保留 pendingReasons 一路：
 * 发帧后置 `awaiting_gateway`；`message_accepted` 且 `accepted_by !== "pending_brain"`
 * 时换成 `agent_running`；**首个终态帧**（取消/完成/错误）清空。停止请求本身**不清忙**
 * （P-241）：帧里没有回合 id，旧回合未收口就放开输入，迟到的终态会误收口新回合。
 *
 * ★ `accepted_by === "pending_brain"` 是本仓网关桩的占位值（契约第 6.1 节差异②）——它表示
 *   **没有脑接单**、这一轮不会再有 `session_idle`。此时若继续挂 busy，输入框会永久锁死；
 *   所以这一支清空 pendingReasons，并留一条 `notice` 说明「不会产生回复」（不假装接通）。
 *
 * ## 收帧校验与增量门（P-241 改写）
 *
 * - `classifyChatFrame` 是唯一的帧判据：非 chat 帧静默、异会话帧丢弃、畸形帧**不改状态**
 *   （告警在 hook 边界，reducer 保持纯）；
 * - 回执类帧只认"正在等的那一条" `client_message_id`——idle / 停止之后迟到的
 *   `message_accepted` 不许复活 busy（P-209）；
 * - **停止请求 ≠ 终态**：`chat/cancel-requested` 只置 `cancelRequested`；`deltasClosed`
 *   由**首个终态帧**（`session_cancelled` / `done` / 根 `session_idle` / `error`）关闭，
 *   终态前的迟到 `part_delta` 必须继续上屏（CB-4.4 新语义；Why：取消帧在网关串行收帧里
 *   可能排在 message 处理之后，点击即关门会丢服务端已经生成的内容）；
 * - `part_updated` 是**全量快照**（服务端内容权威）：替换同 part 文本，不服从增量门，
 *   取消/空闲态也接受；但它不写终态行、不复活忙态。`time.end` **不是**完成判据，
 *   完成证据只认 `step-finish` part（抓帧 run3：有 end、无 step-finish 仍被 abort）；
 * - **终态语义与到达顺序无关**：已见 `step-finish` 时，`session_cancelled` / `done`
 *   先到也按**完成**收口（不写“已停止”）；否则取消帧按取消收口。
 * - `turnOpen`：是否有未收口的回合；首个终态置假，之后重复/乱序终态一律幂等。
 */

import type { CanvasNodeAttachment } from "./canvasChatContext";

/** 帧型常量。发帧侧完全同契约第 2.1 节；收帧侧完全同契约第 3／4 节。 */
export const CHAT_FRAME_TYPES = {
  MESSAGE: "message",
  CANCEL: "cancel",
  MESSAGE_RECEIVED: "message_received",
  MESSAGE_ACCEPTED: "message_accepted",
  MESSAGE_STARTED: "message_started",
  PART_UPDATED: "part_updated",
  PART_DELTA: "part_delta",
  SESSION_IDLE: "session_idle",
  SESSION_CANCELLED: "session_cancelled",
  /** 取消路径的冗余终态帧（网关只发给发起连接；`agent_gateway.py` `_emit_cancel_end`）。 */
  DONE: "done",
  ERROR: "error",
} as const;

/** `part_updated` 的 part 类型：本版消费正文、推理与工具三类（P-225 起）。
 *
 * 其余 part（step-start / snapshot / patch / file …）不建渲染行，也不记 `partKinds`：
 * `part_delta` 的默认落点仍是正文，保持旧行为（不把没识别的 part 误吞）。
 */
const CHAT_PART_TYPE_TEXT = "text";
const CHAT_PART_TYPE_REASONING = "reasoning";
const CHAT_PART_TYPE_TOOL = "tool";
const CHAT_PART_TYPE_STEP_FINISH = "step-finish";

/** 一个 partId 的渲染归类：决定 `part_delta` 追加到哪一行。 */
export type ChatPartKind = "text" | "reasoning" | "tool";

/** 过程行（工具步骤）的默认标题；part 没给 `state.title`/`tool` 时用它。 */
export const CHAT_TOOL_DEFAULT_TITLE = "工具调用";
export const CHAT_TOOL_EMPTY_DETAIL = "（无详细信息）";

/** OpenCode `ToolPart.state.status` 的取值（外部协议值，不进逻辑字面量）。 */
export const CHAT_TOOL_STATUS_PENDING = "pending";
export const CHAT_TOOL_STATUS_RUNNING = "running";
export const CHAT_TOOL_STATUS_COMPLETED = "completed";
export const CHAT_TOOL_STATUS_ERROR = "error";
const CHAT_TOOL_STATUS_UNKNOWN = "unknown";

/** 停止确认的本地安全阀。Why 60 s：取消帧可能排在 message 处理之后（10 s）＋ abort
 *  最坏 20 s ＋ 首条消息建会话/等 SSE 再 ~30 s；宁可多等，不可误判超时——
 *  误判会重新制造“UI 与会话不一致”。 */
export const CHAT_CANCEL_ACK_TIMEOUT_MS = 60_000;

/** 停止中间态 / 完成赢 / 超时兜底的提示文案（【自定】）。 */
export const CHAT_CANCEL_PENDING_NOTICE = "正在停止…";
export const CHAT_CANCEL_COMPLETED_NOTICE = "这一轮在停止生效前已经完成。";
export const CHAT_CANCEL_TIMEOUT_NOTICE = "已停止（未收到服务端确认）";

/** `useChatCancel` 的 cancel 帧取值（起，照实）。 */
export const CHAT_CANCEL_SOURCE_STOP_BUTTON = "message_stop_button";
export const CHAT_CANCEL_REASON_AGENT_RUNNING = "agent_running";
export const CHAT_CANCEL_REASON_PENDING_REASONS = "pending_reasons";

/** 本仓网关桩的 `accepted_by` 占位值（服务端同名常量已移除；本端保留该值以兼容旧帧）。 */
export const CHAT_ACCEPTED_BY_PENDING_BRAIN = "pending_brain";

/** pendingReasons 的两个最小取值（本版只需要"为什么忙"）。 */
export const CHAT_PENDING_REASON_AWAITING_GATEWAY = "awaiting_gateway";
export const CHAT_PENDING_REASON_AGENT_RUNNING = "agent_running";

/** 契约第 2.2 节闸③：`MAX_CONTENT_LENGTH = 1e5`（UTF-16 码元，前端拦一道）。 */
export const CHAT_MAX_CONTENT_LENGTH = 100_000;

/** 本地错误码（网关错误帧之外的两种：发不出去 / 停止请求发不出去）。 */
export const CHAT_LOCAL_ERROR_SOCKET_NOT_OPEN = "LOCAL_SOCKET_NOT_OPEN";
export const CHAT_LOCAL_ERROR_UNKNOWN = "UNKNOWN_ERROR";

const CHAT_LOCAL_SEND_FAILED_TEXT =
  "消息没有发出去：连接还没建立。连接会自动重连，但这一条不会自动重发。";
const CHAT_LOCAL_CANCEL_FAILED_TEXT =
  "停止请求没有发出去：连接还没建立。连接恢复后请再点停止。";
const CHAT_UNKNOWN_ERROR_TEXT = "发生了未知错误。";
const CHAT_PENDING_BRAIN_NOTICE =
  "已送达网关。当前构建还没有接入回复模型，这一轮不会有回复。";

/** 消息型（`MessageBubble` 的分支全集里本版够的六种；P-225 加工具步骤）。 */
export type ChatMessageType =
  | "text"
  | "thinking"
  | "tool_step"
  | "error"
  | "cancelled"
  | "file_added";

export type ChatMessageRole = "user" | "assistant";

/** 聊天附件：文件已经由 `/api/upload` 落进工作区，这里只带**路径**。
 *  `path` 与 `UploadedFile.relative` 同形；`name` 只用于气泡上给人看。 */
export interface ChatFileAttachment {
  readonly path: string;
  readonly name: string;
}

export interface ChatErrorDetails {
  error_code: string;
  user_message: string;
  retryable: boolean;
}

export interface ChatMessage {
  id: string;
  role: ChatMessageRole;
  type: ChatMessageType;
  content: string;
  /** 毫秒时间戳（本版只用于 key 之外的排序诊断）。 */
  timestamp: number;
  /** 用户消息的 `client_message_id`（收帧对账用；助手消息没有）。 */
  clientMessageId?: string;
  /** 流式追加中（`part_delta` 到达后置真；`session_idle` / 错误 / 停止时收口）。 */
  streaming?: boolean;
  /** 过程行标题（工具名/步骤名）；仅 `tool_step` 使用（P-225）。 */
  title?: string;
  /** 工具状态：`pending` / `running` / `completed` / `error`；仅 `tool_step`。 */
  toolStatus?: string;
  /** `type === "error"` 时才有（形状照实取契约第 3.5 节的 `error` 桶）。 */
  error?: ChatErrorDetails;
  /** 错误气泡上那颗「重试」要重发的文本；`undefined` ＝这一型不给重试入口。 */
  retryPayload?: string;
  /** ★ P-320：用户消息发出去的画布节点引用快照（发送时拍下，之后不再跟画布走）。 */
  canvasNodeAttachments?: CanvasNodeAttachment[];
  /** ★ 用户消息随带发的**文件**快照（同上：发送时拍下）。 */
  fileAttachments?: ChatFileAttachment[];
  /** ★ P-320：重试要带上的同一份引用快照（重试重发整条消息，不止正文）。 */
  retryCanvasNodeAttachments?: CanvasNodeAttachment[];
  /** ★ 重试要带上的同一份文件快照。 */
  retryFileAttachments?: ChatFileAttachment[];
}

export interface AgentChatState {
  sessionId: string;
  messages: ChatMessage[];
  /** partId → 渲染归类。`part_delta` 靠它把 reasoning 增量追加进思考块，而不是正文。 */
  partKinds: Record<string, ChatPartKind>;
  pendingReasons: string[];
  /** 正在等回执的那条用户消息；收帧按它过滤（防跨会话/跨请求的迟到帧串台）。 */
  pendingClientMessageId: string | null;
  /** 非错误的系统提示（目前只有 `pending_brain` 一条）。 */
  notice: string | null;
  /** 最近一次成功发出的用户文本——错误气泡的「重试」用它。 */
  lastUserText: string | null;
  /** ★ P-320：最近一次成功发出的引用快照（错误帧重试时随正文一起重发）。 */
  lastUserCanvasNodeAttachments: CanvasNodeAttachment[];
  /** ★ 最近一次成功发出的**文件**快照（重试同样按原值再带一份）。 */
  lastUserFileAttachments: ChatFileAttachment[];
  /** 本轮增量门：**首个终态之后关**，下一次发送再开（CB-4.4，P-241 改写）。
   *  Why：停止帧发出后服务端还可能继续产出（取消帧排在 message 处理之后）；
   *  终态之前收到的 delta 必须一条不丢，所以增量门不能由“点击停止”关闭。
   *  初值 `false`＝允许增量（新会话/重开会话）。 */
  deltasClosed: boolean;
  /** 是否有一轮尚未收到终态：`chat/sent` 置真，**首个终态帧**置假。
   *  与 `deltasClosed` 分开：前者管终态幂等，后者管增量门。 */
  turnOpen: boolean;
  /** 已成功发出 cancel 帧、尚未收到终态/超时。只表达“请求已发出”，**不表达“已停止”**。 */
  cancelRequested: boolean;
  /** 本轮是否见过 `step-finish` part 快照。抓帧事实：text part 的 `time.end`
   *  不能当完成判据；停止中出现的 root `session_idle` 若没有 step-finish，
   *  更可能是 abort 诱导的 idle，应判取消而不是完成。 */
  stepFinished: boolean;
}

export type AgentChatAction =
  | {
      type: "chat/sent";
      message: ChatMessage;
      text: string;
      /** ★ P-320：这一轮带出去的引用快照（重试要按原值再来一份）。 */
      canvasNodeAttachments?: CanvasNodeAttachment[];
      /** ★ 这一轮带出去的文件快照（重试要按原值再来一份）。 */
      fileAttachments?: ChatFileAttachment[];
    }
  | {
      type: "chat/send-failed";
      text: string;
      canvasNodeAttachments?: CanvasNodeAttachment[];
      fileAttachments?: ChatFileAttachment[];
    }
  | { type: "chat/cancel-requested" }
  | { type: "chat/cancel-failed" }
  | { type: "chat/cancel-timeout" }
  | { type: "chat/frame"; frame: unknown };

export function createInitialChatState(sessionId: string): AgentChatState {
  return {
    sessionId,
    messages: [],
    partKinds: {},
    pendingReasons: [],
    pendingClientMessageId: null,
    notice: null,
    lastUserText: null,
    lastUserCanvasNodeAttachments: [],
    lastUserFileAttachments: [],
    deltasClosed: false,
    turnOpen: false,
    cancelRequested: false,
    stepFinished: false,
  };
}

/** `deriveBusy`在本版只剩 pendingReasons 这一路。 */
export function isAgentChatBusy(state: AgentChatState): boolean {
  return state.pendingReasons.length > 0;
}

/** 消息 id 用 UUID（回退同 `groupNodes.ts` 的写法）。 */
export function createChatMessageId(): string {
  const randomUUID = globalThis.crypto?.randomUUID;
  if (typeof randomUUID === "function") {
    return `chat-message-${randomUUID.call(globalThis.crypto)}`;
  }
  return `chat-message-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/** 会话 id：网关桩按首次见到的字符串就地记录一个会话（契约第 6.1 节差异①），不要求预建。 */
export function createChatSessionId(): string {
  const randomUUID = globalThis.crypto?.randomUUID;
  if (typeof randomUUID === "function") {
    return `canvas-chat-${randomUUID.call(globalThis.crypto)}`;
  }
  return `canvas-chat-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export function createChatMessage(input: {
  role: ChatMessageRole;
  type: ChatMessageType;
  content: string;
  clientMessageId?: string;
  streaming?: boolean;
  title?: string;
  toolStatus?: string;
  error?: ChatErrorDetails;
  retryPayload?: string;
  canvasNodeAttachments?: CanvasNodeAttachment[];
  retryCanvasNodeAttachments?: CanvasNodeAttachment[];
  fileAttachments?: ChatFileAttachment[];
  retryFileAttachments?: ChatFileAttachment[];
}): ChatMessage {
  return {
    id: createChatMessageId(),
    timestamp: Date.now(),
    ...input,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function markStreamingDone(messages: ChatMessage[]): ChatMessage[] {
  return messages.map((message) =>
    message.streaming === true ? { ...message, streaming: false } : message,
  );
}

/** 追加一条错误气泡；`keepBusy` ＝这条错误是否属于"还在忙"的现场（停止发不出去）。 */
function appendError(
  state: AgentChatState,
  input: {
    content: string;
    errorCode: string;
    retryable: boolean;
    retryPayload?: string;
    /** ★ P-320：这条错误对应消息的引用快照（重试时按原值再带一份）。 */
    retryCanvasNodeAttachments?: CanvasNodeAttachment[];
    /** ★ 这条错误对应消息的文件快照。 */
    retryFileAttachments?: ChatFileAttachment[];
    keepBusy: boolean;
  },
): AgentChatState {
  return {
    ...state,
    messages: [
      ...markStreamingDone(state.messages),
      createChatMessage({
        role: "assistant",
        type: "error",
        content: input.content,
        error: {
          error_code: input.errorCode,
          user_message: input.content,
          retryable: input.retryable,
        },
        retryPayload: input.retryPayload,
        retryCanvasNodeAttachments: input.retryCanvasNodeAttachments,
        retryFileAttachments: input.retryFileAttachments,
      }),
    ],
    pendingReasons: input.keepBusy ? state.pendingReasons : [],
    pendingClientMessageId: input.keepBusy ? state.pendingClientMessageId : null,
    notice: null,
  };
}

function rememberPartKind(
  state: AgentChatState,
  partId: string,
  kind: ChatPartKind,
): AgentChatState {
  if (state.partKinds[partId] === kind) return state;
  return { ...state, partKinds: { ...state.partKinds, [partId]: kind } };
}

/** partId → 渲染行 id。正文照用旧 id（P-241 的快照/delta 对账依赖它）；推理与工具
 *  各用独立前缀，避免与服务端 part id 相同造成的撞车。 */
function messageIdForPart(partId: string, kind: ChatPartKind): string {
  if (kind === "reasoning") return `assistant-reasoning-${partId}`;
  if (kind === "tool") return `assistant-tool-${partId}`;
  return `assistant-part-${partId}`;
}

/** 新行插在终态行**之前**：终态之后才到的快照若追加到尾部，UI 会先显示“已停止”
 *  再冒出正文。 */
function insertAssistantRow(
  state: AgentChatState,
  row: ChatMessage,
): ChatMessage[] {
  let insertAt = state.messages.length;
  while (insertAt > 0) {
    const previous = state.messages[insertAt - 1]!;
    if (previous.type === "cancelled" || previous.type === "error") {
      insertAt -= 1;
      continue;
    }
    break;
  }
  return [
    ...state.messages.slice(0, insertAt),
    row,
    ...state.messages.slice(insertAt),
  ];
}

function isToolRunning(toolStatus: string): boolean {
  return (
    toolStatus === CHAT_TOOL_STATUS_PENDING ||
    toolStatus === CHAT_TOOL_STATUS_RUNNING
  );
}

/** 全量快照落行（正文 / 推理 / 工具共用）：
 * - 同 id 已存在 ⇒ 以服务端快照为准替换内容（空快照不截断，见 #64）；
 * - 不存在 ⇒ 新建；终态之后才到的行不标流式。
 */
function applySnapshotMessage(
  state: AgentChatState,
  input: {
    readonly partId: string;
    readonly kind: ChatPartKind;
    readonly type: ChatMessage["type"];
    readonly content: string;
    readonly title?: string;
    readonly toolStatus?: string;
  },
): AgentChatState {
  const messageId = messageIdForPart(input.partId, input.kind);
  const index = state.messages.findIndex((message) => message.id === messageId);
  let streaming = state.turnOpen;
  if (input.kind === "tool" && input.toolStatus !== undefined) {
    streaming = state.turnOpen && isToolRunning(input.toolStatus);
  }

  if (index >= 0) {
    const current = state.messages[index]!;
    // 空快照不截断已上屏文本：服务端重连/重发空 part 时不能把有效内容抹掉
    //（#64「不删有效内容」）；真的没生成内容时 current 本来就是空，无损失。
    if (input.content === "" && current.content !== "") return state;
    const next: ChatMessage = {
      ...current,
      content: input.content,
      ...(input.title !== undefined ? { title: input.title } : {}),
      ...(input.toolStatus !== undefined
        ? { toolStatus: input.toolStatus, streaming }
        : {}),
    };
    if (
      next.content === current.content &&
      next.title === current.title &&
      next.toolStatus === current.toolStatus &&
      next.streaming === current.streaming
    ) {
      return state;
    }
    return {
      ...state,
      messages: state.messages.map((message, messageIndex) =>
        messageIndex === index ? next : message,
      ),
    };
  }

  return {
    ...state,
    messages: insertAssistantRow(state, {
      id: messageId,
      role: "assistant",
      type: input.type,
      content: input.content,
      timestamp: Date.now(),
      streaming,
      ...(input.title !== undefined ? { title: input.title } : {}),
      ...(input.toolStatus !== undefined ? { toolStatus: input.toolStatus } : {}),
    }),
    pendingReasons:
      state.turnOpen && state.pendingReasons.length === 0
        ? [CHAT_PENDING_REASON_AGENT_RUNNING]
        : state.pendingReasons,
    notice: state.turnOpen ? null : state.notice,
  };
}

/** 过程行详情里的一段值：字符串按原值，其余尽量 JSON（循环引用/大整数兜底成 String）。 */
function formatPartDetail(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2) ?? String(value);
  } catch {
    return String(value);
  }
}

/** `tool` part → 过程行的标题/状态/详情（形状照实取自 OpenCode ToolPart 的
 *  `tool` / `state.status` / `state.title` / `state.input` / `state.output` / `state.error`；
 *  缺哪项就省略哪项，不编造）。 */
function buildToolSnapshot(part: Record<string, unknown>): {
  readonly title: string;
  readonly toolStatus: string;
  readonly content: string;
} {
  const toolName = readString(part.tool);
  const stateRecord = isRecord(part.state) ? part.state : {};
  const status = readString(stateRecord.status) ?? CHAT_TOOL_STATUS_UNKNOWN;
  const title =
    readString(stateRecord.title) ?? toolName ?? CHAT_TOOL_DEFAULT_TITLE;
  const detailSegments: string[] = [];
  if (stateRecord.input !== undefined) {
    detailSegments.push(`输入：\n${formatPartDetail(stateRecord.input)}`);
  }
  if (stateRecord.output !== undefined && stateRecord.output !== null) {
    detailSegments.push(`输出：\n${formatPartDetail(stateRecord.output)}`);
  }
  if (stateRecord.error !== undefined && stateRecord.error !== null) {
    detailSegments.push(`错误：\n${formatPartDetail(stateRecord.error)}`);
  }
  return {
    title,
    toolStatus: status,
    content:
      detailSegments.length > 0
        ? detailSegments.join("\n\n")
        : CHAT_TOOL_EMPTY_DETAIL,
  };
}

function applyPartDelta(
  state: AgentChatState,
  frame: Record<string, unknown>,
): AgentChatState {
  const partId = readString(frame.partId);
  const delta = readString(frame.delta);
  // 空 delta 不立空泡（部分实现会先发一条空帧占位）；形状不对整帧丢。
  if (partId === null || delta === null || delta === "") return state;
  const kind = state.partKinds[partId];
  // ★ 协议前置（与网关 `_push_part_updated` 头注同一条）：`part_updated` 是
  //   `part_delta` 的前置——`partStore`只对**已存在**的 part 追加：
  //   没有创建帧的 delta 一条都上不了屏。所以未知 part 的
  //   delta **不落正文**（P2-2 兜底）：reasoning/tool 的增量若早于快照到达，
  //   宁可丢弃，也不把内部推理漏成回答。
  if (kind === undefined) return state;
  // 工具的详情以 `part_updated` 快照为权威（工具状态没有可读的文本增量）；
  // 把它的 delta 当正文会重新制造 P-225 的“中间过程混进正文”。
  if (kind === "tool") return state;
  const messageId = messageIdForPart(partId, kind);
  const index = state.messages.findIndex((message) => message.id === messageId);
  const messages =
    index >= 0
      ? state.messages.map((message, messageIndex) =>
          messageIndex === index
            ? {
                ...message,
                content: message.content + delta,
                streaming: true,
              }
            : message,
        )
      : [
          ...state.messages,
          {
            id: messageId,
            role: "assistant" as const,
            type: kind === "reasoning" ? ("thinking" as const) : ("text" as const),
            content: delta,
            timestamp: Date.now(),
            streaming: true,
          },
        ];
  return {
    ...state,
    messages,
    pendingReasons:
      state.pendingReasons.length > 0
        ? state.pendingReasons
        : [CHAT_PENDING_REASON_AGENT_RUNNING],
    notice: null,
  };
}

/** 全量 part 快照（`message.part.updated` → `part_updated`）。
 *
 * Why 与 delta 不同门：快照是**服务端内容权威**，可能修正 delta 的偏差，也可能在
 * 取消终态之后才到（abort 截断点）。所以它不服从 `deltasClosed`，在取消/空闲态也接受；
 * 但**不复活忙态**、不写终态行。
 *
 * P-225：`reasoning` / `tool` 快照各建**默认折叠**的过程行；它们的 `part_delta`
 * 经 `partKinds` 路由到同一行（reasoning）或被忽略（tool）。
 *
 * 抓帧事实（P-241 run3）：text part 的 `time.end` 只说明该 part 在服务端有过一次
 * 结束写入，**不是回合完成判据**——有 end 的 part 仍可能被 abort。完成证据只认
 * `step-finish` part（见 `AgentChatState.stepFinished`）。
 */
function applyPartUpdated(
  state: AgentChatState,
  frame: Record<string, unknown>,
): AgentChatState {
  const part = isRecord(frame.part) ? frame.part : null;
  if (part === null) return state;
  const partId = readString(part.id);
  const partType = readString(part.type);
  if (partId === null || partId === "" || partType === null || partType === "") {
    return state;
  }

  if (partType === CHAT_PART_TYPE_STEP_FINISH) {
    return state.stepFinished ? state : { ...state, stepFinished: true };
  }

  if (partType === CHAT_PART_TYPE_REASONING) {
    const withKind = rememberPartKind(state, partId, "reasoning");
    const text = readString(part.text);
    if (text === null) return withKind;
    return applySnapshotMessage(withKind, {
      partId,
      kind: "reasoning",
      type: "thinking",
      content: text,
    });
  }

  if (partType === CHAT_PART_TYPE_TOOL) {
    const withKind = rememberPartKind(state, partId, "tool");
    return applySnapshotMessage(withKind, {
      partId,
      kind: "tool",
      type: "tool_step",
      ...buildToolSnapshot(part),
    });
  }

  if (partType !== CHAT_PART_TYPE_TEXT) return state;
  // 用户 part 已经有本地乐观气泡；把它当助手文本会在 UI 里出现第二条。
  if (readString(part.role) === "user") return state;
  const text = readString(part.text);
  if (text === null) return state;

  return applySnapshotMessage(rememberPartKind(state, partId, "text"), {
    partId,
    kind: "text",
    type: "text",
    content: text,
  });
}

/** 取消终态：收口流式、清忙、追加恰好一条“已停止”，关增量门（CN-3）。 */
function settleCancelled(state: AgentChatState): AgentChatState {
  return {
    ...state,
    messages: [
      ...markStreamingDone(state.messages),
      createChatMessage({
        role: "assistant",
        type: "cancelled",
        content: "",
      }),
    ],
    pendingReasons: [],
    pendingClientMessageId: null,
    notice: null,
    deltasClosed: true,
    turnOpen: false,
    cancelRequested: false,
  };
}

/** 完成终态：收口流式、清忙、不追加任何行；停止中完成时留一条说明（CN-4）。 */
function settleCompleted(state: AgentChatState): AgentChatState {
  return {
    ...state,
    messages: markStreamingDone(state.messages),
    pendingReasons: [],
    pendingClientMessageId: null,
    notice: state.cancelRequested ? CHAT_CANCEL_COMPLETED_NOTICE : null,
    deltasClosed: true,
    turnOpen: false,
    cancelRequested: false,
  };
}

function applyErrorFrame(
  state: AgentChatState,
  frame: Record<string, unknown>,
): AgentChatState {
  const errorRecord = isRecord(frame.error) ? frame.error : null;
  const errorCode =
    readString(errorRecord?.error_code) ?? CHAT_LOCAL_ERROR_UNKNOWN;
  const retryable = errorRecord?.retryable === true;
  const content =
    readString(frame.content) ??
    readString(errorRecord?.user_message) ??
    CHAT_UNKNOWN_ERROR_TEXT;
  // 只有"还在等某条消息"时错误才可能是那条消息的失败 ⇒ 才给重试；停止请求期间
  // 的错误最可能是 abort 失败——旧回合可能仍在跑，不给“重试同一条”入口（CN-5）。
  const retryPayload =
    state.cancelRequested || state.pendingClientMessageId === null
      ? undefined
      : (state.lastUserText ?? undefined);
  // ★ P-320：重试要连引用一起重发（重发的是整条消息）；没有引用时不出键。
  const retryCanvasNodeAttachments =
    retryPayload === undefined || state.lastUserCanvasNodeAttachments.length === 0
      ? undefined
      : [...state.lastUserCanvasNodeAttachments];
  // ★ 文件同理（重发整条消息，只补正文会把附件丢掉）。
  const retryFileAttachments =
    retryPayload === undefined || state.lastUserFileAttachments.length === 0
      ? undefined
      : [...state.lastUserFileAttachments];
  return {
    ...appendError(state, {
      content,
      errorCode,
      retryable,
      retryPayload,
      retryCanvasNodeAttachments,
      retryFileAttachments,
      keepBusy: false,
    }),
    // 错误帧把这一轮收口：之后迟到的增量不再上屏。
    deltasClosed: true,
    turnOpen: false,
    cancelRequested: false,
  };
}

/** 一帧的分类结果。**只有 `ok` 才允许改状态**；`malformed` 的告警由收帧边界
 *  （`useAgentChat`）打——reducer 保持纯函数（契约第 0 节）。 */
export type ChatFrameVerdict =
  | { kind: "ok" }
  | { kind: "not-chat" }
  | { kind: "other-session" }
  | { kind: "malformed"; reason: string };

const CHAT_FRAME_TYPE_VALUES: ReadonlySet<string> = new Set(
  Object.values(CHAT_FRAME_TYPES),
);

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value !== "";
}

/** 帧校验（契约第 0.1 节逐帧必需字段）。
 *
 * 三档结论分开是有意的：
 * - `not-chat`：画布广播（`canvas_updated`）/ `pong` 也走同一个 `subscribe` ⇒ **静默**；
 * - `other-session`：合法帧，只是别的会话 ⇒ 丢弃，**不告警**（不是畸形）；
 * - `malformed`：本会话的 chat 帧缺字段/类型错 ⇒ 不改状态，边界打一条 warn。
 */
export function classifyChatFrame(
  rawFrame: unknown,
  sessionId: string,
): ChatFrameVerdict {
  if (!isRecord(rawFrame)) return { kind: "not-chat" };
  const frameType = readString(rawFrame.type);
  if (frameType === null || !CHAT_FRAME_TYPE_VALUES.has(frameType)) {
    return { kind: "not-chat" };
  }

  // 会话过滤在字段校验之前：别的会话的帧不归本端管（即便是畸形，也不该刷本端的日志）。
  if ("session_id" in rawFrame) {
    const frameSessionId = rawFrame.session_id;
    if (!isNonEmptyString(frameSessionId)) {
      return { kind: "malformed", reason: `${frameType}: session_id 不是非空字符串` };
    }
    if (frameSessionId !== sessionId) return { kind: "other-session" };
  }

  switch (frameType) {
    case CHAT_FRAME_TYPES.MESSAGE_RECEIVED:
    case CHAT_FRAME_TYPES.MESSAGE_ACCEPTED:
    case CHAT_FRAME_TYPES.MESSAGE_STARTED:
      if (!("session_id" in rawFrame)) {
        return { kind: "malformed", reason: `${frameType}: 缺 session_id` };
      }
      if (!isNonEmptyString(rawFrame.client_message_id)) {
        return {
          kind: "malformed",
          reason: `${frameType}: client_message_id 不是非空字符串`,
        };
      }
      return { kind: "ok" };

    case CHAT_FRAME_TYPES.PART_UPDATED: {
      // 网关这条帧恒带 session_id；缺了就无法归档到本会话，按畸形拒（不得跨会话误用）。
      if (!("session_id" in rawFrame)) {
        return { kind: "malformed", reason: "part_updated: 缺 session_id" };
      }
      const part = isRecord(rawFrame.part) ? rawFrame.part : null;
      if (part === null) {
        return { kind: "malformed", reason: "part_updated: 缺 part 对象" };
      }
      if (!isNonEmptyString(part.id)) {
        return { kind: "malformed", reason: "part_updated: part.id 不是非空字符串" };
      }
      if (!isNonEmptyString(part.type)) {
        return { kind: "malformed", reason: "part_updated: part.type 不是非空字符串" };
      }
      if (part.type === CHAT_PART_TYPE_TEXT && typeof part.text !== "string") {
        return { kind: "malformed", reason: "part_updated: text part 的 text 不是字符串" };
      }
      return { kind: "ok" };
    }

    case CHAT_FRAME_TYPES.PART_DELTA:
      if (!isNonEmptyString(rawFrame.partId)) {
        return { kind: "malformed", reason: "part_delta: partId 不是非空字符串" };
      }
      if (typeof rawFrame.delta !== "string") {
        return { kind: "malformed", reason: "part_delta: delta 不是字符串" };
      }
      return { kind: "ok" };

    case CHAT_FRAME_TYPES.SESSION_IDLE:
      if (!("session_id" in rawFrame)) {
        return { kind: "malformed", reason: "session_idle: 缺 session_id" };
      }
      // `!msg.childSessionId`：子会话 idle 不是主回合终态。
      if (
        "childSessionId" in rawFrame &&
        rawFrame.childSessionId !== null &&
        !isNonEmptyString(rawFrame.childSessionId)
      ) {
        return { kind: "malformed", reason: "session_idle: childSessionId 类型错" };
      }
      return { kind: "ok" };

    case CHAT_FRAME_TYPES.SESSION_CANCELLED:
    case CHAT_FRAME_TYPES.DONE:
      if (!("session_id" in rawFrame)) {
        return {
          kind: "malformed",
          reason: `${frameType}: 缺 session_id`,
        };
      }
      return { kind: "ok" };

    case CHAT_FRAME_TYPES.ERROR: {
      const errorRecord = isRecord(rawFrame.error) ? rawFrame.error : null;
      if (errorRecord === null) {
        return { kind: "malformed", reason: "error: 缺 error 对象" };
      }
      if (!isNonEmptyString(errorRecord.error_code)) {
        return { kind: "malformed", reason: "error: error_code 不是非空字符串" };
      }
      if (typeof errorRecord.retryable !== "boolean") {
        return { kind: "malformed", reason: "error: retryable 不是布尔" };
      }
      const content = readString(rawFrame.content);
      const userMessage = readString(errorRecord.user_message);
      const hasText =
        (content !== null && content.trim() !== "") ||
        (userMessage !== null && userMessage.trim() !== "");
      // 帧契约第 3.5 节：`sendError` 的 `content: userMessage,` 恒在 ⇒ 没文本的 error 是畸形。
      if (!hasText) return { kind: "malformed", reason: "error: 无任何文本" };
      return { kind: "ok" };
    }

    default:
      return { kind: "not-chat" };
  }
}

function applyFrame(state: AgentChatState, rawFrame: unknown): AgentChatState {
  if (classifyChatFrame(rawFrame, state.sessionId).kind !== "ok") return state;
  const frame = rawFrame as Record<string, unknown>;
  const frameType = readString(frame.type);

  switch (frameType) {
    case CHAT_FRAME_TYPES.MESSAGE_RECEIVED:
      // 这一帧只推进投递状态（`markMessageDeliveryReceived`），不上屏。
      return state;

    case CHAT_FRAME_TYPES.MESSAGE_ACCEPTED: {
      const clientMessageId = readString(frame.client_message_id);
      // 只认"正在等的那一条"：idle / 停止之后再迟到的 accepted 不许复活 busy
      //（契约 CB-2.11c；否则输入框会被永久锁死）。
      if (
        clientMessageId === null ||
        state.pendingClientMessageId === null ||
        clientMessageId !== state.pendingClientMessageId
      ) {
        return state;
      }
      // 网关桩：受理了但没有脑 ⇒ 这一轮不会再有 session_idle。清忙碌并说明（见头注）。
      if (readString(frame.accepted_by) === CHAT_ACCEPTED_BY_PENDING_BRAIN) {
        return {
          ...state,
          messages: markStreamingDone(state.messages),
          pendingReasons: [],
          pendingClientMessageId: null,
          notice: CHAT_PENDING_BRAIN_NOTICE,
          deltasClosed: true,
          turnOpen: false,
          cancelRequested: false,
        };
      }
      return {
        ...state,
        pendingReasons: [CHAT_PENDING_REASON_AGENT_RUNNING],
        notice: null,
      };
    }

    case CHAT_FRAME_TYPES.MESSAGE_STARTED: {
      const clientMessageId = readString(frame.client_message_id);
      if (
        clientMessageId === null ||
        state.pendingClientMessageId === null ||
        clientMessageId !== state.pendingClientMessageId
      ) {
        return state;
      }
      return {
        ...state,
        pendingReasons:
          state.pendingReasons.length > 0
            ? state.pendingReasons
            : [CHAT_PENDING_REASON_AGENT_RUNNING],
        notice: null,
      };
    }

    case CHAT_FRAME_TYPES.PART_UPDATED:
      return applyPartUpdated(state, frame);

    case CHAT_FRAME_TYPES.SESSION_IDLE: {
      // 子会话 idle（带 childSessionId）只是子任务收口，不是主回合终态（CN-8）。
      const childSessionId = readString(frame.childSessionId);
      if (childSessionId !== null || !state.turnOpen) return state;
      // 停止中、没见过 step-finish 的 root idle 更像 abort 诱导的 idle：按取消收口，
      // 不冒充完成（抓帧 run3：有 time.end、无 step-finish、cancel/done/idle）。
      if (state.cancelRequested && !state.stepFinished) {
        return settleCancelled(state);
      }
      return settleCompleted(state);
    }

    case CHAT_FRAME_TYPES.SESSION_CANCELLED:
    case CHAT_FRAME_TYPES.DONE:
      // 取消路径的两个终态帧。结果**与到达顺序无关**：step-finish 已经证明这一轮
      // 真正完成 ⇒ 即便 abort 受理的取消帧先到，也按完成收口、不写“已停止”；
      // 否则首帧赢，重复/乱序由 turnOpen 挡掉（CN-7）。
      if (!state.turnOpen) return state;
      return state.stepFinished ? settleCompleted(state) : settleCancelled(state);

    case CHAT_FRAME_TYPES.PART_DELTA:
      // 增量门只由终态关闭：停止请求发出后、首个终态前，迟到 delta 仍要上屏（CN-2）。
      return state.turnOpen && !state.deltasClosed
        ? applyPartDelta(state, frame)
        : state;

    case CHAT_FRAME_TYPES.ERROR:
      return applyErrorFrame(state, frame);

    default:
      return state;
  }
}

export function reduceAgentChat(
  state: AgentChatState,
  action: AgentChatAction,
): AgentChatState {
  switch (action.type) {
    case "chat/sent":
      return {
        ...state,
        messages: [...state.messages, action.message],
        // 新回合重新归零：上一轮的 part id 不会再带 delta 进来（也顺手封住表增长）。
        partKinds: {},
        pendingReasons: [CHAT_PENDING_REASON_AWAITING_GATEWAY],
        pendingClientMessageId: action.message.clientMessageId ?? null,
        notice: null,
        lastUserText: action.text,
        lastUserCanvasNodeAttachments: action.canvasNodeAttachments ?? [],
        lastUserFileAttachments: action.fileAttachments ?? [],
        // 新的一轮：重新开门（上一轮 stop/idle 关掉的可能还在关着）。
        deltasClosed: false,
        turnOpen: true,
        cancelRequested: false,
        stepFinished: false,
      };

    case "chat/send-failed":
      return appendError(state, {
        content: CHAT_LOCAL_SEND_FAILED_TEXT,
        errorCode: CHAT_LOCAL_ERROR_SOCKET_NOT_OPEN,
        retryable: true,
        retryPayload: action.text,
        retryCanvasNodeAttachments: action.canvasNodeAttachments,
        keepBusy: false,
      });

    case "chat/cancel-requested":
      // P-241：点击停止只表达“请求已发出”。不写“已停止”、不清忙、不关增量门——
      // 结果要等服务端首个终态帧；终态前迟到的 delta 仍属于这一轮（CN-1/CN-2）。
      if (!state.turnOpen || state.cancelRequested) return state;
      return { ...state, cancelRequested: true };

    case "chat/cancel-timeout":
      // 本地安全阀：不冒充完成，按取消收口并明确“未收到服务端确认”（CN-6）。
      if (!state.turnOpen || !state.cancelRequested) return state;
      return {
        ...settleCancelled(state),
        notice: CHAT_CANCEL_TIMEOUT_NOTICE,
      };

    case "chat/cancel-failed":
      return appendError(state, {
        content: CHAT_LOCAL_CANCEL_FAILED_TEXT,
        errorCode: CHAT_LOCAL_ERROR_SOCKET_NOT_OPEN,
        retryable: false,
        keepBusy: true,
      });

    case "chat/frame":
      return applyFrame(state, action.frame);

    default:
      return state;
  }
}
