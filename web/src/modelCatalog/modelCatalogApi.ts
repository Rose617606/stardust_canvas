/** 模型目录的传输面（B6）—— 八条口，形制照 `assetCenterApi`（描述表 `{method, path}`）。
 *
 * 契约对账的绳子：请求点全是描述表（抽取器认这个形状）；八条都不带路径参数 ⇒
 * 不需要具名构造器。非 2xx 读本边界两键信封 `{code, message}` → `ModelCatalogApiError`；
 * 网络层失败包成 `status: 0`（不静默）。
 *
 * ★ 数据源口径（台账第 2 节·类四）：**"本地为主＋云端大模型 API 作补充"**——
 * 本仓映射本地四表（`model_catalog.py`
 * 模块头已记录）；云目录将来接回时，**模型菜单同时可列云端**（"这条线保留，
 * 最好能体现在前端上"）。前端这一侧的对应物＝面板里那一句口径提示
 *（`model-catalog-cloud-note`），不假装云条目已经在列。
 */

import {
  IMAGE_MODELS_API_PATH,
  MENTION_MODELS_API_PATH,
  MODEL_CATALOG_API_PATH,
  MODEL_CATALOG_CONFIG_API_PATH,
  MODEL_CONCURRENCY_LIMITS_API_PATH,
  MODEL_CONCURRENCY_USAGE_API_PATH,
  SPEECH_MODELS_API_PATH,
  VIDEO_MODELS_API_PATH,
  type ConcurrencyLimitItem,
  type ConcurrencyUsageItem,
  type MentionModelEntry,
  type ModelCatalogBody,
  type ModelCatalogEntry,
} from "./modelCatalogConstants";

export type {
  ConcurrencyLimitItem,
  ConcurrencyUsageItem,
  MentionModelEntry,
  ModelCatalogBody,
  ModelCatalogEntry,
} from "./modelCatalogConstants";

export class ModelCatalogApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "ModelCatalogApiError";
    this.status = status;
    this.code = code;
  }
}

export interface ModelCatalogClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface ModelCatalogClient {
  catalog(): Promise<ModelCatalogBody>;
  catalogConfig(): Promise<ModelCatalogBody>;
  imageModels(): Promise<ModelCatalogEntry[]>;
  videoModels(): Promise<ModelCatalogEntry[]>;
  speechModels(): Promise<ModelCatalogEntry[]>;
  mentionModels(): Promise<MentionModelEntry[]>;
  concurrencyLimits(): Promise<{ items: ConcurrencyLimitItem[] }>;
  concurrencyUsage(models: string[]): Promise<{ items: ConcurrencyUsageItem[] }>;
}

async function readJsonBody(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

export function createModelCatalogClient(options: ModelCatalogClientOptions): ModelCatalogClient {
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
      throw new ModelCatalogApiError(0, undefined, `model-catalog request failed: ${message}`);
    }
    const payload = await readJsonBody(response);
    if (!response.ok) {
      const record =
        typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
      const code = typeof record.code === "string" ? record.code : undefined;
      const message =
        typeof record.message === "string"
          ? record.message
          : `model-catalog request failed with HTTP ${response.status}`;
      throw new ModelCatalogApiError(response.status, code, message);
    }
    return payload;
  }

  return {
    async catalog(): Promise<ModelCatalogBody> {
      const payload = await requestJson({ method: "GET", path: MODEL_CATALOG_API_PATH });
      return payload as ModelCatalogBody;
    },

    async catalogConfig(): Promise<ModelCatalogBody> {
      const payload = await requestJson({ method: "GET", path: MODEL_CATALOG_CONFIG_API_PATH });
      return payload as ModelCatalogBody;
    },

    async imageModels(): Promise<ModelCatalogEntry[]> {
      const payload = await requestJson({ method: "GET", path: IMAGE_MODELS_API_PATH });
      return payload as ModelCatalogEntry[];
    },

    async videoModels(): Promise<ModelCatalogEntry[]> {
      const payload = await requestJson({ method: "GET", path: VIDEO_MODELS_API_PATH });
      return payload as ModelCatalogEntry[];
    },

    async speechModels(): Promise<ModelCatalogEntry[]> {
      const payload = await requestJson({ method: "GET", path: SPEECH_MODELS_API_PATH });
      return payload as ModelCatalogEntry[];
    },

    async mentionModels(): Promise<MentionModelEntry[]> {
      const payload = await requestJson({ method: "GET", path: MENTION_MODELS_API_PATH });
      return payload as MentionModelEntry[];
    },

    async concurrencyLimits(): Promise<{ items: ConcurrencyLimitItem[] }> {
      const payload = await requestJson({
        method: "GET",
        path: MODEL_CONCURRENCY_LIMITS_API_PATH,
      });
      return payload as { items: ConcurrencyLimitItem[] };
    },

    async concurrencyUsage(models: string[]): Promise<{ items: ConcurrencyUsageItem[] }> {
      const payload = await requestJson({
        method: "POST",
        path: MODEL_CONCURRENCY_USAGE_API_PATH,
        payload: { models },
      });
      return payload as { items: ConcurrencyUsageItem[] };
    },
  };
}
