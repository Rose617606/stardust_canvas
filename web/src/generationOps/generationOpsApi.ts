/** 生成观测的传输面（B6）—— 六条口，形制照 `assetCenterApi`（描述表 `{method, path}`）。
 *
 * ## 契约对账的绳子怎么接的
 *
 * 请求点一律写成**描述表** `{ method, path, payload }`（同一口径＝`tags/canvasTagsClient.ts`／
 * `assetCenterApi.ts`）——抽取器认这个形状；**带路径参数的那一条**（任务查询）走
 * **具名构造器** `generationTaskQueryPath`（把 `${}` 直接写进描述表会让抽取器只咬到
 * 半个模板）。
 *
 * ## 两条全局口径
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}`（任务查询的 404/409 是**业务对象**、
 *   形状见下）⇒ `GenerationOpsApiError(status, code?, message?)`。
 *
 * ★ 404（`TASK_NOT_FOUND`）与 409（`BACKEND_NOT_ASYNC_CAPABLE`）的体**不是**
 * `{code,message}`——404 是 `{ok:false, task_id, error, error_code, user_message}`、
 * 409 是 `{ok:false, error, error_code}`（`generation_task_query.py` 的 `not_found_body` / `conflict_body`）⇒
 * 这里两读法都收：`code` 缺时回看 `error_code`，`message` 缺时回看 `error`／`user_message`。
 */

import { createContext, useContext, useMemo } from "react";

import { resolveGatewayBaseUrl } from "../canvas/constants";
import {
  GENERATION_CANCEL_API_PATH,
  GENERATION_LEDGER_FORCE_CLEAR_API_PATH,
  GENERATION_METRICS_API_PATH,
  GENERATION_QUEUE_CANCEL_API_PATH,
  GENERATION_QUEUE_SUMMARY_API_PATH,
  GENERATION_RETRY_API_PATH,
  generationTaskQueryPath,
  type ForceClearResult,
  type GenerationCancelResult,
  type GenerationMetricsSnapshot,
  type GenerationQueueCancelResult,
  type GenerationQueueSummary,
  type GenerationRetryResult,
  type GenerationTaskQueryResult,
} from "./generationOpsConstants";

// 形状从常量件来、从这里**再导出**：面板/入口只 import 这一个传输面件（同 `assetCenterApi` 的用法）。
export type {
  ForceClearResult,
  GenerationCancelResult,
  GenerationMetricsSnapshot,
  GenerationQueueCancelResult,
  GenerationQueueSummary,
  GenerationRetryResult,
  GenerationTaskQueryResult,
} from "./generationOpsConstants";

export class GenerationOpsApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "GenerationOpsApiError";
    this.status = status;
    this.code = code;
  }
}

export interface GenerationOpsClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface GenerationOpsClient {
  queueSummary(): Promise<GenerationQueueSummary>;
  cancelQueuedNode(nodeId: string): Promise<GenerationQueueCancelResult>;
  cancelGeneration(nodeId: string, opts?: { preserveOriginal?: boolean }): Promise<GenerationCancelResult>;
  /** 重试一张失败/中断的卡（P-275-b）：可重跑生成卡重跑同一张；占位卡按 retryPayload 重建。 */
  retryGeneration(nodeId: string): Promise<GenerationRetryResult>;
  forceClearLedger(nodeId: string): Promise<ForceClearResult>;
  queryTask(taskId: string): Promise<GenerationTaskQueryResult>;
  metrics(): Promise<GenerationMetricsSnapshot>;
}

/** 错误体两读法：本边界 `{code,message}` 与任务查询那两支的业务对象（见模块头）。 */
function readFailure(status: number, payload: unknown): GenerationOpsApiError {
  const record = typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
  const code =
    typeof record.code === "string"
      ? record.code
      : typeof record.error_code === "string"
        ? record.error_code
        : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : typeof record.user_message === "string"
        ? record.user_message
        : typeof record.error === "string"
          ? record.error
          : `generation-ops request failed with HTTP ${status}`;
  return new GenerationOpsApiError(status, code, message);
}

async function readJsonBody(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

export function createGenerationOpsClient(options: GenerationOpsClientOptions): GenerationOpsClient {
  const fetchImpl = options.fetchImpl ?? fetch;

  async function requestJson(init: {
    method: string;
    path: string;
    payload?: unknown;
  }): Promise<unknown> {
    let response: Response;
    try {
      response = await fetchImpl(`${options.baseUrl}${init.path}`, {
        method: init.method,
        headers: { "Content-Type": "application/json" },
        body: init.payload === undefined ? undefined : JSON.stringify(init.payload),
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new GenerationOpsApiError(0, undefined, `generation-ops request failed: ${message}`);
    }
    const payload = await readJsonBody(response);
    if (!response.ok) {
      // 404／409 那一族是**业务对象**不是错误信封——但那两族本来就从 `ok:false` 出来；
      // 统一在这里按两种读法抛，调用方靠 `status`/`code` 分流（不静默）。
      throw readFailure(response.status, payload);
    }
    return payload;
  }

  return {
    async queueSummary(): Promise<GenerationQueueSummary> {
      const payload = await requestJson({
        method: "GET",
        path: GENERATION_QUEUE_SUMMARY_API_PATH,
      });
      return payload as GenerationQueueSummary;
    },

    async cancelQueuedNode(nodeId: string): Promise<GenerationQueueCancelResult> {
      const payload = await requestJson({
        method: "POST",
        path: GENERATION_QUEUE_CANCEL_API_PATH,
        payload: { node_id: nodeId },
      });
      return payload as GenerationQueueCancelResult;
    },

    async cancelGeneration(
      nodeId: string,
      opts: { preserveOriginal?: boolean } = {},
    ): Promise<GenerationCancelResult> {
      // `preserve_original` 只在**给真**时出现（严格全等 `=== true`；别发 false）。
      const payload = await requestJson({
        method: "POST",
        path: GENERATION_CANCEL_API_PATH,
        payload:
          opts.preserveOriginal === true
            ? { node_id: nodeId, preserve_original: true }
            : { node_id: nodeId },
      });
      return payload as GenerationCancelResult;
    },

    async retryGeneration(nodeId: string): Promise<GenerationRetryResult> {
      const payload = await requestJson({
        method: "POST",
        path: GENERATION_RETRY_API_PATH,
        payload: { node_id: nodeId },
      });
      return payload as GenerationRetryResult;
    },

    async forceClearLedger(nodeId: string): Promise<ForceClearResult> {
      const payload = await requestJson({
        method: "POST",
        path: GENERATION_LEDGER_FORCE_CLEAR_API_PATH,
        payload: { node_id: nodeId },
      });
      return payload as ForceClearResult;
    },

    async queryTask(taskId: string): Promise<GenerationTaskQueryResult> {
      const payload = await requestJson({
        method: "GET",
        path: generationTaskQueryPath(taskId),
      });
      return payload as GenerationTaskQueryResult;
    },

    async metrics(): Promise<GenerationMetricsSnapshot> {
      const payload = await requestJson({
        method: "GET",
        path: GENERATION_METRICS_API_PATH,
      });
      return payload as GenerationMetricsSnapshot;
    },
  };
}

// ── 注入点（卡片这一头要「停止生成」「取消排队」两条真口）──────────────────
//
// Why 与 `generation/generationApi.ts` 的 `GenerateClientProvider` 同一种缝：媒体节点是
// React Flow 按 `nodeTypes` 表渲染的，拿不到页面层的 prop；测试从 provider 注入替身，
// **不装被测物本身**。生产侧没有挂 provider 时退回默认网关（与 `useGenerationClient`
// 同一条降级口径——不是撒谎，是不用每张卡各造一份配置）。
const GenerationOpsClientContext = createContext<GenerationOpsClient | null>(null);

export const GenerationOpsClientProvider = GenerationOpsClientContext.Provider;

export function useGenerationOpsClient(): GenerationOpsClient {
  const injected = useContext(GenerationOpsClientContext);
  // Why useMemo：没有 provider 时每次渲染现造一个会让它成为"每次都是新对象"的依赖。
  return useMemo(
    () => injected ?? createGenerationOpsClient({ baseUrl: resolveGatewayBaseUrl() }),
    [injected],
  );
}
