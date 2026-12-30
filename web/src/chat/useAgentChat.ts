/** agent 聊天窗的状态与传输接线（React hook；UI 在 `AgentChatSidebar.tsx`）。
 *
 * 传输复用画布的 `CanvasSocket`：聊天帧与画布广播同走一条 `/ws`，聊天从
 * `subscribe` / `subscribeConnection` 两个多订阅口收帧与收连接态，经 `send()` 出帧。
 * 不另开 WebSocket——两条连接会各自重连、各自收广播，是可见的双份行为。
 *
 * 上行 message 帧的契约字段：`type`、`content`、`agent_type: "general"`、
 * `session_id`、`client_message_id`。画布节点引用与文件附件都按**发送时快照**携带；
 * 只有真的选过模型/媒体模型/技能时才出对应键（缺省＝跟随默认，不改会话行为）。
 * 停止帧：`{ type: "cancel", session_id, source: "message_stop_button", reason }`，
 * reason 按当前忙碌原因在 `agent_running` / `pending_reasons` 之间选。
 */

import { useCallback, useEffect, useReducer, useRef, useState } from "react";

import type { CanvasSocket } from "../canvas/canvasSocket";
import type { CanvasNodeAttachment } from "./canvasChatContext";
import type { ChatMediaModels, ChatMessageModel } from "./chatModelPreference";
import {
  CHAT_CANCEL_ACK_TIMEOUT_MS,
  CHAT_CANCEL_PENDING_NOTICE,
  CHAT_CANCEL_REASON_AGENT_RUNNING,
  CHAT_CANCEL_REASON_PENDING_REASONS,
  CHAT_CANCEL_SOURCE_STOP_BUTTON,
  CHAT_FRAME_TYPES,
  CHAT_MAX_CONTENT_LENGTH,
  CHAT_PENDING_REASON_AGENT_RUNNING,
  classifyChatFrame,
  createChatMessage,
  createChatMessageId,
  createChatSessionId,
  createInitialChatState,
  isAgentChatBusy,
  reduceAgentChat,
  type AgentChatAction,
  type AgentChatState,
  type ChatFileAttachment,
  type ChatMessage,
} from "./chatMessages";

/** 聊天帧的默认 agent 类型。 */
const CHAT_AGENT_TYPE_GENERAL = "general";

/** 本 hook 产出的 dispatch 形状。 */
type ChatDispatch = (action: AgentChatAction) => void;

/** 记录一次发帧异常（保持错误级别与信息量：消息 ＋ 原异常对象）。 */
function logChatError(cause: unknown): void {
  console.error("[agent-chat] send() 抛了异常，这一帧没有发出", cause);
}

/** 发帧的最小口。`typeof` 防御的是只 mock 了 connect / disconnect 的 CanvasSocket 假件：
 *  少了新方法不该把整个画布渲染炸掉，聊天自己降级成"未连接"。 */
function sendChatFrame(socket: CanvasSocket, frame: Record<string, unknown>): boolean {
  if (typeof socket.send !== "function") {
    console.warn("[agent-chat] 当前 CanvasSocket 没有 send()，这一帧没有发出");
    return false;
  }
  let dispatchStarted = false;
  try {
    dispatchStarted = socket.send(frame);
  } catch (caught) {
    logChatError(caught);
    return false;
  }
  return dispatchStarted;
}

/** 连接态的唯一读法：只有显式 `true` 才算连着。 */
function socketReportsConnected(socket: CanvasSocket): boolean {
  return (socket as Partial<CanvasSocket>).isConnected === true;
}

/** 非空列表直接交给 reducer/消息；空列表按"没有这一项"处理。 */
function presentAttachments<T>(items: T[]): T[] | undefined {
  return items.length > 0 ? items : undefined;
}

/** 组装一条上行 message 帧（键只在有值时出现）。 */
function buildMessageFrame(params: {
  content: string;
  sessionId: string;
  clientMessageId: string;
  canvasNodeAttachments: CanvasNodeAttachment[];
  fileAttachments: ChatFileAttachment[];
  model: ChatMessageModel | null | undefined;
  mediaModels: ChatMediaModels | null | undefined;
  selectedSkills: readonly string[] | undefined;
}): Record<string, unknown> {
  const {
    content,
    sessionId,
    clientMessageId,
    canvasNodeAttachments,
    fileAttachments,
    model,
    mediaModels,
    selectedSkills,
  } = params;

  const frame: Record<string, unknown> = {
    type: CHAT_FRAME_TYPES.MESSAGE,
    content,
    agent_type: CHAT_AGENT_TYPE_GENERAL,
    session_id: sessionId,
    client_message_id: clientMessageId,
  };
  if (canvasNodeAttachments.length > 0) {
    frame.canvas_node_attachments = canvasNodeAttachments;
  }
  if (fileAttachments.length > 0) {
    frame.attachments = fileAttachments;
  }
  if (model !== undefined && model !== null) {
    frame.model = model;
  }
  if (mediaModels !== undefined && mediaModels !== null) {
    frame.selected_media_models = mediaModels;
  }
  if (selectedSkills !== undefined && selectedSkills.length > 0) {
    frame.selected_skills = [...selectedSkills];
  }
  return frame;
}

/** 组装停止帧。 */
function buildCancelFrame(sessionId: string, reason: string): Record<string, unknown> {
  return {
    type: CHAT_FRAME_TYPES.CANCEL,
    session_id: sessionId,
    source: CHAT_CANCEL_SOURCE_STOP_BUTTON,
    reason,
  };
}

/** 收帧订阅：畸形 chat 帧的可见出口在这里；reducer 保持纯函数。 */
function useChatFrameSubscription(
  socket: CanvasSocket,
  sessionId: string,
  dispatch: ChatDispatch,
): void {
  useEffect(() => {
    if (typeof socket.subscribe !== "function") return;
    return socket.subscribe((frame: unknown) => {
      const verdict = classifyChatFrame(frame, sessionId);
      if (verdict.kind === "malformed") {
        console.warn(`[agent-chat] 丢弃畸形帧：${verdict.reason}`);
      }
      dispatch({ type: "chat/frame", frame });
    });
  }, [socket, sessionId, dispatch]);
}

/** 连接态订阅：只影响发送钮与状态点，不发任何帧。 */
function useChatConnection(
  socket: CanvasSocket,
  setConnected: (connected: boolean) => void,
): void {
  useEffect(() => {
    setConnected(socketReportsConnected(socket));
    if (typeof socket.subscribeConnection !== "function") return;
    return socket.subscribeConnection((next: boolean) => {
      setConnected(next);
    });
  }, [socket, setConnected]);
}

/** turnOpen 落回 false 后允许下一轮再停；超时/错误同样走这里。 */
function useCancelInFlightReset(
  turnOpen: boolean,
  cancelInFlightRef: { current: boolean },
): void {
  useEffect(() => {
    if (!turnOpen) cancelInFlightRef.current = false;
  }, [turnOpen, cancelInFlightRef]);
}

/** 停止确认的兜底计时：到期本地按取消收口，并明确"未收到服务端确认"。 */
function useCancelAckTimeout(
  cancelRequested: boolean,
  sessionId: string,
  dispatch: ChatDispatch,
): void {
  useEffect(() => {
    if (!cancelRequested) return;
    const timer = setTimeout(() => {
      console.warn(
        `[agent-chat] 停止确认超时（${CHAT_CANCEL_ACK_TIMEOUT_MS} ms），会话 ${sessionId} 本地收口`,
      );
      dispatch({ type: "chat/cancel-timeout" });
    }, CHAT_CANCEL_ACK_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [cancelRequested, sessionId, dispatch]);
}

export interface AgentChatController {
  sessionId: string;
  messages: ChatMessage[];
  pendingReasons: string[];
  busy: boolean;
  /** 已发出停止请求、尚未收到终态（UI 显示“正在停止…”，输入保持禁用）。 */
  cancelling: boolean;
  notice: string | null;
  connected: boolean;
  input: string;
  setInput: (value: string) => void;
  /** Enter / 发送钮：空内容、忙、未连接、超长都返回 false（不静默发半截）。
   *  画布节点引用是**发送时快照**——只有引用、正文为空也允许。
   *  文件附件同理是快照，且只带路径（文件已由 `/api/upload` 落进工作区；
   *  网关把它拼成 `<attachments>` 清单注入正文）。 */
  send: (
    canvasNodes?: readonly CanvasNodeAttachment[],
    fileAttachments?: readonly ChatFileAttachment[],
    model?: ChatMessageModel | null,
    mediaModels?: ChatMediaModels | null,
    selectedSkills?: readonly string[],
  ) => boolean;
  /** 停止：发 cancel 帧；发不出去时留一条错误气泡并保持忙碌。 */
  stop: () => boolean;
  /** 错误气泡上的手动重试（**不自动重试**）。引用与文件快照随消息一起重发。 */
  retry: (
    text: string,
    canvasNodes?: readonly CanvasNodeAttachment[],
    fileAttachments?: readonly ChatFileAttachment[],
  ) => boolean;
}

export function useAgentChat(socket: CanvasSocket): AgentChatController {
  // 会话 id 整个组件生命期稳定：关掉抽屉再开不该换会话（消息只活在内存里，
  // 本版没有会话服务/历史）。
  const [sessionId] = useState(createChatSessionId);
  const [state, dispatch] = useReducer(reduceAgentChat, sessionId, createInitialChatState);
  const [input, setInput] = useState("");
  const [connected, setConnected] = useState<boolean>(() => socketReportsConnected(socket));

  useChatFrameSubscription(socket, sessionId, dispatch);
  useChatConnection(socket, setConnected);

  const busy = isAgentChatBusy(state);

  // 同 tick 重复停止守卫：reducer 的 `cancelRequested` 要等下一次渲染才进闭包，
  // 而同一 tick 的两次 stop() 共享旧闭包——ref 是同步的。
  const cancelInFlightRef = useRef(false);
  useCancelInFlightReset(state.turnOpen, cancelInFlightRef);
  useCancelAckTimeout(state.cancelRequested, sessionId, dispatch);

  const sendContent = useCallback(
    (
      rawText: string,
      canvasNodes?: readonly CanvasNodeAttachment[],
      files?: readonly ChatFileAttachment[],
      model?: ChatMessageModel | null,
      mediaModels?: ChatMediaModels | null,
      selectedSkills?: readonly string[],
    ): boolean => {
      const content = rawText.trim();
      // 快照：拷贝一份再发，调用方之后改自己的数组不会改到这一帧。
      const canvasNodeAttachments = canvasNodes === undefined ? [] : [...canvasNodes];
      const fileAttachments = files === undefined ? [] : [...files];
      const hasPayload =
        content.length > 0 ||
        canvasNodeAttachments.length > 0 ||
        fileAttachments.length > 0;
      if (!hasPayload || busy || !connected) {
        return false;
      }
      if (content.length > CHAT_MAX_CONTENT_LENGTH) {
        // UI 的 maxLength 已拦；这里再拦一道是防程序化调用。不静默：留日志。
        console.warn(
          `[agent-chat] 内容长度 ${content.length} 超过上限 ${CHAT_MAX_CONTENT_LENGTH}，未发送`,
        );
        return false;
      }

      const clientMessageId = createChatMessageId();
      const frame = buildMessageFrame({
        content,
        sessionId,
        clientMessageId,
        canvasNodeAttachments,
        fileAttachments,
        model,
        mediaModels,
        selectedSkills,
      });
      const sent = sendChatFrame(socket, frame);
      if (!sent) {
        dispatch({
          type: "chat/send-failed",
          text: content,
          canvasNodeAttachments: presentAttachments(canvasNodeAttachments),
          fileAttachments: presentAttachments(fileAttachments),
        });
        return false;
      }
      dispatch({
        type: "chat/sent",
        text: content,
        canvasNodeAttachments: presentAttachments(canvasNodeAttachments),
        fileAttachments: presentAttachments(fileAttachments),
        message: createChatMessage({
          role: "user",
          type: "text",
          content,
          clientMessageId,
          canvasNodeAttachments: presentAttachments(canvasNodeAttachments),
          fileAttachments: presentAttachments(fileAttachments),
        }),
      });
      return true;
    },
    [busy, connected, sessionId, socket],
  );

  const send = useCallback(
    (
      canvasNodes?: readonly CanvasNodeAttachment[],
      files?: readonly ChatFileAttachment[],
      model?: ChatMessageModel | null,
      mediaModels?: ChatMediaModels | null,
      selectedSkills?: readonly string[],
    ): boolean => {
      if (!sendContent(input, canvasNodes, files, model, mediaModels, selectedSkills)) {
        return false;
      }
      setInput("");
      return true;
    },
    [input, sendContent],
  );

  const stop = useCallback((): boolean => {
    if (!busy || cancelInFlightRef.current || state.cancelRequested) return false;
    const reason = state.pendingReasons.includes(CHAT_PENDING_REASON_AGENT_RUNNING)
      ? CHAT_CANCEL_REASON_AGENT_RUNNING
      : CHAT_CANCEL_REASON_PENDING_REASONS;
    const sent = sendChatFrame(socket, buildCancelFrame(sessionId, reason));
    if (!sent) {
      // 发不出去 ⇒ 请求不在途，保持忙并给出错误气泡；不置 ref，
      // 用户可在连接恢复后再点。
      dispatch({ type: "chat/cancel-failed" });
      return false;
    }
    cancelInFlightRef.current = true;
    dispatch({ type: "chat/cancel-requested" });
    return true;
  }, [busy, sessionId, socket, state.cancelRequested, state.pendingReasons]);

  const retry = useCallback(
    (
      text: string,
      canvasNodes?: readonly CanvasNodeAttachment[],
      files?: readonly ChatFileAttachment[],
    ): boolean => sendContent(text, canvasNodes, files),
    [sendContent],
  );

  return {
    sessionId,
    messages: state.messages,
    pendingReasons: state.pendingReasons,
    busy,
    cancelling: state.cancelRequested,
    // 停止中优先显示中间态：此时列表里没有终态行，不能让 UI 看起来“已经停了”。
    notice: state.cancelRequested ? CHAT_CANCEL_PENDING_NOTICE : state.notice,
    connected,
    input,
    setInput,
    send,
    stop,
    retry,
  };
}

export type { AgentChatState };
