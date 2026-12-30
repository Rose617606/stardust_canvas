/** 环境自检客户端（R3）—— 形制照 `api/diagnosticsApi.ts` 的**形状 B**：
 * 路径常量 ＋ `fetchImpl(\`${baseUrl}${PATH}\`, { method: "GET" }` 直发
 * （契约账本 `tests/contract/test_frontend_backend_routes.py` 从这一句抽请求点；
 * 「先拼成变量再传」会抽不到）。
 *
 * ## 两条全局口径（与 M 族／S 族同）
 *
 * - 网络层失败（fetch 直接抛／超时）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}` ⇒ `EnvironmentApiError(status, code?, message?)`。
 *
 * ★ 本接口的「失败」有两层，别混：
 * - **探针失败**是 200 回体里的 `ok:false`（某一格缺东西）——那是**正常回体**，不抛；
 * - **装配失败**才是非 2xx（`{code,message}`）。形状不对（不是四格对象）同样**响亮抛**，
 *   不把半份报告塞给面板——面板的「四格」布局是按完整形状写的。
 *
 * ★ 本地诊断值（`base_url`/`path`）只经返回值交给面板上屏；本文件**不写日志、不发第三方**。
 */

import {
  ENVIRONMENT_API_PATH,
  ENVIRONMENT_REQUEST_TIMEOUT_MS,
  type ComfyUiEnvironmentCheck,
  type EnvironmentCheck,
  type EnvironmentReport,
  type FfmpegEnvironmentCheck,
  type GpuEnvironmentCheck,
  type VramEnvironmentCheck,
} from "./environmentConstants";

export class EnvironmentApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "EnvironmentApiError";
    this.status = status;
    this.code = code;
  }
}

export interface EnvironmentClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
  /** 注入用（测试缩短等待）；缺省 `ENVIRONMENT_REQUEST_TIMEOUT_MS`。 */
  timeoutMs?: number;
}

export interface EnvironmentClient {
  /** `GET /api/environment` → 四格报告（探针缺项看各格 `ok`，不抛）。 */
  getReport(): Promise<EnvironmentReport>;
}

const readJsonBody = async (response: Response): Promise<unknown> => {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
};

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function readFailure(status: number, payload: unknown): EnvironmentApiError {
  const record =
    typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : `environment request failed with HTTP ${status}`;
  return new EnvironmentApiError(status, code, message);
}

// ── 形状校验：缺键／类型不对一律响亮抛（见文件头「两层失败」）─────────────────

function requireRecord(
  value: unknown,
  context: string,
  httpStatus: number,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new EnvironmentApiError(httpStatus, undefined, `${context} is not a JSON object`);
  }
  return value as Record<string, unknown>;
}

function requireBoolean(
  record: Record<string, unknown>,
  key: string,
  context: string,
  httpStatus: number,
): boolean {
  const value = record[key];
  if (typeof value !== "boolean") {
    throw new EnvironmentApiError(httpStatus, undefined, `${context}.${key} must be a boolean`);
  }
  return value;
}

/** P-362：可选布尔。缺键 ⇒ `undefined`（旧回体兼容，面板判 `!== false`）；给了就必须是布尔。 */
function readOptionalBoolean(
  record: Record<string, unknown>,
  key: string,
  context: string,
  httpStatus: number,
): boolean | undefined {
  const value = record[key];
  if (value === undefined) return undefined;
  if (typeof value !== "boolean") {
    throw new EnvironmentApiError(httpStatus, undefined, `${context}.${key} must be a boolean`);
  }
  return value;
}

function requireString(
  record: Record<string, unknown>,
  key: string,
  context: string,
  httpStatus: number,
): string {
  const value = record[key];
  if (typeof value !== "string") {
    throw new EnvironmentApiError(httpStatus, undefined, `${context}.${key} must be a string`);
  }
  return value;
}

function requireNullableString(
  record: Record<string, unknown>,
  key: string,
  context: string,
  httpStatus: number,
): string | null {
  const value = record[key];
  if (value !== null && typeof value !== "string") {
    throw new EnvironmentApiError(
      httpStatus,
      undefined,
      `${context}.${key} must be a string or null`,
    );
  }
  return value;
}

function requireNumber(
  record: Record<string, unknown>,
  key: string,
  context: string,
  httpStatus: number,
): number {
  const value = record[key];
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new EnvironmentApiError(httpStatus, undefined, `${context}.${key} must be a number`);
  }
  return value;
}

function requireNullableNumber(
  record: Record<string, unknown>,
  key: string,
  context: string,
  httpStatus: number,
): number | null {
  const value = record[key];
  if (value === null) return null;
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new EnvironmentApiError(
      httpStatus,
      undefined,
      `${context}.${key} must be a number or null`,
    );
  }
  return value;
}

function readCheck(
  value: unknown,
  context: string,
  httpStatus: number,
): EnvironmentCheck {
  const record = requireRecord(value, context, httpStatus);
  // 字段白名单：只留 ok/detail/hint（各格的专属键由调用点在下面显式读），
  // 后端将来多给的键不会跟着上屏（B65「禁止整段 JSON 上屏」的代码面）。
  return {
    ok: requireBoolean(record, "ok", context, httpStatus),
    detail: requireString(record, "detail", context, httpStatus),
    hint: requireNullableString(record, "hint", context, httpStatus),
  };
}

/** 回体 → 四格。面板按完整形状写布局 ⇒ 半份报告不往下传。 */
export function parseEnvironmentReport(payload: unknown, httpStatus = 200): EnvironmentReport {
  const record = requireRecord(payload, "environment response", httpStatus);
  const comfyuiRecord = requireRecord(record.comfyui, "environment.comfyui", httpStatus);
  const gpuRecord = requireRecord(record.gpu, "environment.gpu", httpStatus);
  const vramRecord = requireRecord(record.vram, "environment.vram", httpStatus);
  const ffmpegRecord = requireRecord(record.ffmpeg, "environment.ffmpeg", httpStatus);

  const comfyui: ComfyUiEnvironmentCheck = {
    ...readCheck(comfyuiRecord, "environment.comfyui", httpStatus),
    base_url: requireString(comfyuiRecord, "base_url", "environment.comfyui", httpStatus),
    // P-362：默认兜底 false／显式配置 true；缺键 = 旧回体，保留 undefined（面板按 `!== false` 兼容）。
    base_url_configured: readOptionalBoolean(
      comfyuiRecord,
      "base_url_configured",
      "environment.comfyui",
      httpStatus,
    ),
  };
  const gpu: GpuEnvironmentCheck = readCheck(gpuRecord, "environment.gpu", httpStatus);
  const vram: VramEnvironmentCheck = {
    ...readCheck(vramRecord, "environment.vram", httpStatus),
    total_gb: requireNullableNumber(vramRecord, "total_gb", "environment.vram", httpStatus),
    required_gb: requireNumber(vramRecord, "required_gb", "environment.vram", httpStatus),
  };
  const ffmpeg: FfmpegEnvironmentCheck = {
    ...readCheck(ffmpegRecord, "environment.ffmpeg", httpStatus),
    path: requireNullableString(ffmpegRecord, "path", "environment.ffmpeg", httpStatus),
  };

  return {
    ok: requireBoolean(record, "ok", "environment", httpStatus),
    comfyui,
    gpu,
    vram,
    ffmpeg,
  };
}

export function createEnvironmentClient(options: EnvironmentClientOptions): EnvironmentClient {
  // Why 构造期校验：baseUrl 缺失时 URL 只拼出 `/api/environment`，fetch 的报错会把排障引向网络。
  if (!options.baseUrl) {
    throw new Error("EnvironmentClient: baseUrl is required");
  }
  const timeoutMs = options.timeoutMs ?? ENVIRONMENT_REQUEST_TIMEOUT_MS;
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw new Error("EnvironmentClient: timeoutMs must be a positive number");
  }
  const fetchImpl: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  return {
    async getReport() {
      // Why 自己拿 AbortController：nvidia-smi 正常要约 1-2 秒、最坏 10 秒；浏览器默认超时
      // 可能更长，用户会停在「正在自检」而无出口。到点主动中断，错误照常上屏、可重试。
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      let response: Response;
      try {
        // 形状 B（契约账本 `test_frontend_backend_routes.py` 的直发形态）：模板里直接拼
        // 基址与路径常量、`{ method: "GET" }` 是第一个键——先拼成变量再传会抽不到。
        response = await fetchImpl(`${options.baseUrl}${ENVIRONMENT_API_PATH}`, {
          method: "GET",
          signal: controller.signal,
        });
      } catch (error) {
        if (controller.signal.aborted) {
          throw new EnvironmentApiError(
            0,
            undefined,
            `environment request timed out after ${timeoutMs} ms`,
          );
        }
        throw new EnvironmentApiError(0, undefined, `environment request failed: ${errorText(error)}`);
      } finally {
        clearTimeout(timer);
      }
      const payload = await readJsonBody(response);
      if (!response.ok) {
        throw readFailure(response.status, payload);
      }
      return parseEnvironmentReport(payload, response.status);
    },
  };
}
