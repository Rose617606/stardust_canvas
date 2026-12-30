/** 模型目录客户端（P-307）——形制照 `modelCatalogApi`／`modelPackApi`：
 * 路径常量 ＋ 本地 `requestJson({method, path, payload})` 助手（契约抽取器认这个形状）。
 *
 * - 网络层失败／超时包成 `status: 0`、`retryable: true`，**不静默**；
 * - 非 2xx 读后端信封 `{code, message, retryable}` → `ModelDirectoryApiError`；
 * - 2xx 但快照形状不对 → 响亮抛（不把半份快照交给面板）。
 */

import {
  MODEL_DIRECTORIES_PATH,
  MODEL_DIRECTORY_REQUEST_TIMEOUT_MS,
  MODEL_DIRECTORY_SET_ACTIVE_ACTION,
  parseModelDirectoriesSnapshot,
  type ModelDirectoriesSnapshot,
  type ModelDirectoryAction,
} from "./modelDirectoryConstants";
import {
  MODEL_PACK_ACTION_HEADER,
  MODEL_PACK_ACTION_HEADER_VALUE,
} from "./modelPackConstants";

export class ModelDirectoryApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;
  readonly retryable: boolean;

  constructor(
    status: number,
    code: string | undefined,
    message: string,
    retryable: boolean = false,
  ) {
    super(message);
    this.name = "ModelDirectoryApiError";
    this.status = status;
    this.code = code;
    this.retryable = retryable;
  }
}

export interface ModelDirectoryClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  readonly baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  readonly fetchImpl?: typeof fetch;
  /** 注入用（测试缩短等待）；缺省 `MODEL_DIRECTORY_REQUEST_TIMEOUT_MS`。 */
  readonly timeoutMs?: number;
}

export interface ModelDirectoryClient {
  getDirectories(): Promise<ModelDirectoriesSnapshot>;
  /** 旧 add/remove 保留兼容；单根 UI 不再调用。 */
  updateDirectories(
    action: ModelDirectoryAction,
    path: string,
  ): Promise<ModelDirectoriesSnapshot>;
  /** 选文件夹即切换当前模型根（同一真源，无独立保存按钮）。 */
  setActive(path: string): Promise<ModelDirectoriesSnapshot>;
  /** 恢复产品默认根（后端解析托管路径，前端不持有绝对路径）。 */
  setActiveDefault(): Promise<ModelDirectoriesSnapshot>;
}

type UnknownRecord = Record<string, unknown>;

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function createModelDirectoryClient(
  options: ModelDirectoryClientOptions,
): ModelDirectoryClient {
  const fetchImpl = options.fetchImpl ?? fetch;
  const timeoutMs = options.timeoutMs ?? MODEL_DIRECTORY_REQUEST_TIMEOUT_MS;

  async function requestJson(init: {
    method: string;
    path: string;
    payload?: unknown;
  }): Promise<unknown> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    let response: Response;
    try {
      response = await fetchImpl(`${options.baseUrl}${init.path}`, {
        method: init.method,
        headers: {
          ...(init.payload === undefined
            ? {}
            : { "Content-Type": "application/json" }),
          [MODEL_PACK_ACTION_HEADER]: MODEL_PACK_ACTION_HEADER_VALUE,
        },
        body: init.payload === undefined ? undefined : JSON.stringify(init.payload),
        // 探测会扫盘：读快照显式禁缓存，别让浏览器把上一次结果当现状。
        ...(init.method === "GET" ? { cache: "no-store" as const } : {}),
        signal: controller.signal,
      });
    } catch (error) {
      const aborted = controller.signal.aborted;
      const message = aborted
        ? "模型目录请求超时；请重试"
        : `model-directories request failed: ${errorText(error)}`;
      throw new ModelDirectoryApiError(0, undefined, message, true);
    } finally {
      clearTimeout(timer);
    }

    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = undefined;
    }
    if (!response.ok) {
      const record = isRecord(payload) ? payload : {};
      const code = typeof record.code === "string" ? record.code : undefined;
      const message =
        typeof record.message === "string"
          ? record.message
          : `model-directories request failed with HTTP ${response.status}`;
      const retryable = typeof record.retryable === "boolean" ? record.retryable : false;
      throw new ModelDirectoryApiError(response.status, code, message, retryable);
    }
    const snapshot = parseModelDirectoriesSnapshot(payload);
    if (snapshot === null) {
      throw new ModelDirectoryApiError(
        response.status,
        undefined,
        "模型目录快照形状不对（缺字段或字段类型不符）",
        false,
      );
    }
    return snapshot;
  }

  return {
    async getDirectories(): Promise<ModelDirectoriesSnapshot> {
      const payload = await requestJson({ method: "GET", path: MODEL_DIRECTORIES_PATH });
      return payload as ModelDirectoriesSnapshot;
    },

    async updateDirectories(
      action: ModelDirectoryAction,
      path: string,
    ): Promise<ModelDirectoriesSnapshot> {
      const payload = await requestJson({
        method: "POST",
        path: MODEL_DIRECTORIES_PATH,
        payload: { action, path },
      });
      return payload as ModelDirectoriesSnapshot;
    },

    async setActive(path: string): Promise<ModelDirectoriesSnapshot> {
      const payload = await requestJson({
        method: "POST",
        path: MODEL_DIRECTORIES_PATH,
        payload: { action: MODEL_DIRECTORY_SET_ACTIVE_ACTION, path },
      });
      return payload as ModelDirectoriesSnapshot;
    },

    async setActiveDefault(): Promise<ModelDirectoriesSnapshot> {
      const payload = await requestJson({
        method: "POST",
        path: MODEL_DIRECTORIES_PATH,
        payload: { action: MODEL_DIRECTORY_SET_ACTIVE_ACTION, useDefault: true },
      });
      return payload as ModelDirectoriesSnapshot;
    },
  };
}
