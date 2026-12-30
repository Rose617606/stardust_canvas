/** 水印配置客户端（A11 · R 族第 5 条口）—— 形制照 `archive/archiveApi.ts`
 * ／`luts/lutsApi.ts`（带基址的具名构造器 ＋ `doFetch(构造器(...), { method })`；
 * 契约对账的形状 C）。
 *
 * ## 两条全局口径
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}` ⇒ `WatermarkApiError(status, code?, message?)`。
 *
 * ## 体（**只发一个键**，完全照主进程那两处）
 *
 * `broadcastWatermarkEnabled`（主进程打包产物中按函数名可搜）与
 * 另一处调用点都是 `JSON.stringify({ enabled })` —— 只带 `enabled`。
 * 后端那侧是整包宽收（`@Body()` 无 DTO），多带不会被拒——但没必要带。
 */

import {
  WATERMARK_CONFIG_API_PATH,
  WATERMARK_ENABLED_KEY,
  type WatermarkConfigResult,
  watermarkConfigUrl,
} from "./watermarkConstants";

export type { WatermarkConfigResult } from "./watermarkConstants";

export class WatermarkApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "WatermarkApiError";
    this.status = status;
    this.code = code;
  }
}

export interface WatermarkClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface WatermarkClient {
  /** `POST /api/watermark/config`——`true` ＝打水印（后端默认），`false` ＝不打。 */
  setWatermarkEnabled(enabled: boolean): Promise<WatermarkConfigResult>;
}

const readJsonBody = async (response: Response): Promise<unknown> => {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
};

function readFailure(status: number, payload: unknown): WatermarkApiError {
  const record =
    typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : typeof record.error === "string"
        ? record.error
        : `watermark config request failed with HTTP ${status}`;
  return new WatermarkApiError(status, code, message);
}

export function createWatermarkClient(options: WatermarkClientOptions): WatermarkClient {
  // Why 构造期校验：baseUrl 缺失时每次调用都会拼出坏 URL，fetch 的报错会把排障引向网络。
  if (!options.baseUrl) {
    throw new Error("WatermarkClient: baseUrl is required");
  }
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  return {
    async setWatermarkEnabled(enabled) {
      let response: Response;
      try {
        response = await doFetch(watermarkConfigUrl(options.baseUrl), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ [WATERMARK_ENABLED_KEY]: enabled }),
        });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        throw new WatermarkApiError(0, undefined, `watermark config request failed: ${message}`);
      }
      const payload = await readJsonBody(response);
      if (!response.ok) {
        throw readFailure(response.status, payload);
      }
      const record =
        typeof payload === "object" && payload !== null
          ? (payload as Record<string, unknown>)
          : {};
      // 回体照读；缺键时按请求值兜底（后端恒带这两键，缺了说明对面不是本后端——
      // 出不出网由调用方判，这里不静默造一个假成功）。
      return {
        ok: record.ok === true,
        enabled: typeof record.enabled === "boolean" ? record.enabled : enabled,
      };
    },
  };
}

/** 路径常量转出去给测试与报告引用（契约对账读的是 `watermarkConstants.ts` 里那一份）。 */
export { WATERMARK_CONFIG_API_PATH };
