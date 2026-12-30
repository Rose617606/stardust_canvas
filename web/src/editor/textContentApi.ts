/** 正文的读 / 写客户端 + 注入点。
 *
 * **★ 这里的一段重要取舍**（已记录在案第 4 栏第 1 条）：
 *
 * | 项 | 本仓 |
 * |---|---|
 * | 读 | `POST /api/canvas/nodes/detail` → `textContent` |
 * | 写 | `POST /api/canvas/text-node` `{nodeId, content, mode:"replace"}` |
 * | 键 | 按 **nodeId** 定位 |
 *
 * Why 用这两条：本仓库网关**没有** `/api/files/*`（37 条路由全在 `/api/canvas/*`），
 * 而后端零改动是硬边界（不许碰 `<repo>/src/` 下任何 Python）。两条画布路由
 * 的**语义**是读这份正文 / 覆盖这份正文，且都在 37 条之内。
 * 后端将来长出文件服务时，只需换掉本模块的两个方法体。
 *
 * 资产注册失败时的 warning toast 不做：本仓库没有 toast 层、也没有资产注册
 * 这一步（`text-node` 那条路由改的是**已注册**资产的正文）。
 */

import { createContext, useContext, useMemo } from "react";
import { resolveGatewayBaseUrl } from "../canvas/constants";
import {
  EMPTY_TEXT_CONTENT,
  NODE_DETAIL_API_PATH,
  TEXT_NODE_API_PATH,
  TEXT_WRITE_MODE_REPLACE,
} from "./constants";

/** 错误体解析（照 `canvasClient.readErrorBody` 的形状）：body 不是 JSON 时
 *  只有状态码——不掩盖状态。 */
async function readErrorBody(
  response: Response,
): Promise<{ code?: string; message?: string }> {
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    return {
      code: typeof body.code === "string" ? body.code : undefined,
      message: typeof body.message === "string" ? body.message : undefined,
    };
  } catch {
    return {};
  }
}

/**
 * 读正文失败。★ 本仓的一处**有意取舍**（A 档）：
 * 不用 `try { … } catch { return "" }`——**读失败与空文件同结果**，
 * 用户看到空白正文时不知道是"这份正文是空的"还是"没读出来"。
 * 本仓改成抛出带**后端 `{code,message}` 原始报错**的错误，由消费者决定怎么上屏
 * （`TextVersionPanel` 已有错误行；`TextNode` 的预览仍按空正文渲染，见该文件）。
 */
export class TextContentLoadError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "TextContentLoadError";
    this.status = status;
    this.code = code;
  }
}

/** 写正文失败。 */
export class TextContentSaveError extends Error {
  readonly status: number;
  /** ★ C-4（前端审查）：后端 `{code, message}` 的 code——
   *  早先是全前端唯一丢弃错误体的传输面，排障/分流只能看状态码。 */
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "TextContentSaveError";
    this.status = status;
    this.code = code;
  }
}

export interface TextContentClient {
  /** 读一份文本节点的正文。失败抛 `TextContentLoadError`（带后端原始报错，见类注释）。 */
  loadTextContent(nodeId: string): Promise<string>;
  /** 覆盖写入一份文本节点的正文。失败**抛**。 */
  saveTextContent(nodeId: string, content: string): Promise<void>;
}

export interface TextContentClientOptions {
  /** 网关基址（同 `CanvasClient`：dev / preview 下是 `/canvas-api` 同源代理）。 */
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
}

interface NodeDetailResponse {
  nodes?: unknown;
  missing?: unknown;
}

function readTextContentFromDetail(payload: NodeDetailResponse, nodeId: string): string {
  const nodes = payload.nodes;
  if (!Array.isArray(nodes)) return EMPTY_TEXT_CONTENT;
  for (const candidate of nodes) {
    if (candidate === null || typeof candidate !== "object") continue;
    const detail = candidate as Record<string, unknown>;
    if (detail.id !== nodeId) continue;
    return typeof detail.textContent === "string" ? detail.textContent : EMPTY_TEXT_CONTENT;
  }
  return EMPTY_TEXT_CONTENT;
}

export function createTextContentClient(options: TextContentClientOptions): TextContentClient {
  // Why 构造期校验：baseUrl 缺失时每个方法都会拼出坏 URL，而 fetch 的报错会把
  // 排障引向网络而不是配置（与 `CanvasClient` 同一条防御）。
  if (!options.baseUrl) {
    throw new Error("TextContentClient: baseUrl is required");
  }
  const { baseUrl } = options;
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));

  return {
    async loadTextContent(nodeId: string): Promise<string> {
      let response: Response;
      try {
        response = await fetchImpl(`${baseUrl}${NODE_DETAIL_API_PATH}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ nodeIds: [nodeId] }),
        });
      } catch (error) {
        // Why 网络层也包成同一种错：调用方只需处理一种失败形态（同族同例 `uploadApi`）。
        const message = error instanceof Error ? error.message : String(error);
        throw new TextContentLoadError(0, undefined, `text content load failed: ${message}`);
      }
      if (!response.ok) {
        // ★ 读回体：后端 400/500 的 `message` 是"为什么读不出来"的唯一出处。
        const { code, message } = await readErrorBody(response);
        throw new TextContentLoadError(
          response.status,
          code,
          message ?? `text content load failed with status ${response.status}`,
        );
      }
      let payload: NodeDetailResponse;
      try {
        payload = (await response.json()) as NodeDetailResponse;
      } catch {
        // 200 但回体不是 JSON：契约破裂，不许伪装成"空正文"。
        throw new TextContentLoadError(
          response.status,
          undefined,
          "invalid nodes/detail response",
        );
      }
      // 回体形状正常但节点不在其中 = "这份正文不存在"，仍按空正文（不是读失败）。
      return readTextContentFromDetail(payload, nodeId);
    },

    async saveTextContent(nodeId: string, content: string): Promise<void> {
      const response = await fetchImpl(`${baseUrl}${TEXT_NODE_API_PATH}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nodeId, content, mode: TEXT_WRITE_MODE_REPLACE }),
      });
      if (response.ok) return;
      const { code, message } = await readErrorBody(response);
      throw new TextContentSaveError(
        response.status,
        code,
        message ?? `text content save failed with status ${response.status}`,
      );
    },
  };
}

/** 环境变量缺省时的网关基址（与 `App.tsx` 同一条口径：显式 URL 或同源代理）。 */
export const DEFAULT_TEXT_CONTENT_BASE_URL = resolveGatewayBaseUrl();

/**
 * 注入点。Why 用 context 而不是把 client 一路当 prop 传下来：编辑器挂在**节点组件**里
 * （`TextNode`），而节点组件是 React Flow 按 `nodeTypes` 表渲染的——那条链路
 * （`useCanvasBridge()`）也是 context。测试从这里注入假 client，
 * **不装被测物本身**（被测的是编辑器与落盘接线，照走真组件）。
 */
const TextContentClientContext = createContext<TextContentClient | null>(null);

export const TextContentClientProvider = TextContentClientContext.Provider;

export function useTextContentClient(): TextContentClient {
  const injected = useContext(TextContentClientContext);
  // Why useMemo：没有 provider 时每次 render 现造一个 client，会让它成为"每次都是新对象"
  // 的依赖——挂载 effect 会跟着重跑、把正在编辑的正文重读一遍。
  return useMemo(
    () => injected ?? createTextContentClient({ baseUrl: DEFAULT_TEXT_CONTENT_BASE_URL }),
    [injected],
  );
}
