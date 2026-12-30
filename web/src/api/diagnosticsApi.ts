/** 诊断包出口的传输面 —— `POST /api/diagnostics/bundle`（前端按钮包）。
 *
 * | 这一条 | 路由 | 出网 |
 * |---|---|---|
 * | 把日志 / 崩溃记录 / manifest / 白名单 env 打成一个 zip | `POST /api/diagnostics/bundle`（200） | `{bundle_path, bytes, created_at}` |
 *
 * 后端同值：`src/server/routers/diagnostics.py` 的 `create_diagnostics_bundle`
 * （同文件的 `DIAGNOSTICS_BUNDLE_PATH` 与前端这条常量同值）。非 2xx 一律
 * `{code, message}`（`src/server/http_errors.py::error_response`）；网络层失败
 * status 0 —— 三格口径与 `web/src/api/groupApi.ts` / `web/src/canvas/generationTaskApi.ts`
 * 同款，本模块不自创错误形状。
 *
 * ## 出网 snake_case、内存 camelCase
 *
 * 后端三键是 `bundle_path` / `bytes` / `created_at`；本仓界面代码一律 camelCase ⇒
 * 在**这一层**转一次，不让 snake_case 渗进组件（渗进去就会有人按错的键名读）。
 *
 * ## 边界：只导出到本机
 *
 * 后端**不上传、不自动上报**：zip 落在 `%APPDATA%\Stardust\diagnostics\`，响应只给
 * 路径。本模块也只发这一条 POST —— **没有"打开文件夹"之类替用户动本机的能力**
 * （后端也没有那个端点，别在前端造）。
 */

import { resolveGatewayBaseUrl } from "../canvas/constants";

/** 诊断包路由（与后端 `diagnostics.py::DIAGNOSTICS_BUNDLE_PATH` 完全同值）。 */
export const DIAGNOSTICS_BUNDLE_PATH = "/api/diagnostics/bundle";

/** 诊断包回执（内存形状）。 */
export interface DiagnosticsBundleResult {
  /** zip 的绝对路径（给用户选中复制，拖进聊天窗 / 邮件）。 */
  bundlePath: string;
  /** 包大小（字节）。 */
  bytes: number;
  /** 落盘时刻（ISO-8601 UTC）。 */
  createdAt: string;
}

/** 诊断包失败。带 HTTP 状态码与后端业务码（`{code, message}` 错误体）。 */
export class DiagnosticsApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "DiagnosticsApiError";
    this.status = status;
    this.code = code;
  }
}

/**
 * 打一个诊断包。**无请求体**（后端"一个参数都不读"，落点不可被请求方影响）。
 *
 * 失败一律抛 `DiagnosticsApiError`：
 * - 非 2xx ⇒ `status` ＋ `code` ＋ `message`（错误体解不出时只保状态码，不掩盖状态）；
 * - 网络层失败 ⇒ `status: 0`；
 * - 2xx 但回执形状不对 ⇒ 契约破裂，同样抛（不拿半个回执当成功）。
 */
export async function requestDiagnosticsBundle(): Promise<DiagnosticsBundleResult> {
  // Why 函数内取值：`resolveGatewayBaseUrl` 是网关基址的唯一事实源，且调用期取值
  // 才跟得上 `vi.stubEnv` 那类测试（与 `mediaUrl.ts` 的用法同一条理由）。
  const baseUrl = resolveGatewayBaseUrl();

  let response: Response;
  try {
    response = await fetch(`${baseUrl}${DIAGNOSTICS_BUNDLE_PATH}`, { method: "POST" });
  } catch (error) {
    // 网络层失败（fetch 直接抛）：包成 status 0，不静默。
    const message = error instanceof Error ? error.message : String(error);
    throw new DiagnosticsApiError(0, undefined, `export diagnostics bundle failed: ${message}`);
  }

  if (!response.ok) {
    throw await readFailure(response);
  }
  return readBundleResult(await readJson(response), response.status);
}

/** 2xx 之外的 body 一律 `{code, message}`；解不出来就只报状态码（不掩盖状态）。 */
async function readFailure(response: Response): Promise<DiagnosticsApiError> {
  let code: string | undefined;
  let message: string | undefined;
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    code = typeof body.code === "string" ? body.code : undefined;
    message = typeof body.message === "string" ? body.message : undefined;
  } catch {
    // body 不可解析：走下面的兜底措辞。
  }
  return new DiagnosticsApiError(
    response.status,
    code,
    message ?? `export diagnostics bundle failed with status ${response.status}`,
  );
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new DiagnosticsApiError(
      response.status,
      undefined,
      `diagnostics bundle response is not valid JSON (status ${response.status})`,
    );
  }
}

/** 回执的形状闸：三键都在、类型都对才放行（`bytes` 必须是有限非负数）。 */
function readBundleResult(payload: unknown, status: number): DiagnosticsBundleResult {
  const candidate =
    typeof payload === "object" && payload !== null
      ? (payload as Record<string, unknown>)
      : {};
  const { bundle_path, bytes, created_at } = candidate;
  const shapeOk =
    typeof bundle_path === "string" &&
    bundle_path !== "" &&
    typeof bytes === "number" &&
    Number.isFinite(bytes) &&
    bytes >= 0 &&
    typeof created_at === "string" &&
    created_at !== "";
  if (!shapeOk) {
    throw new DiagnosticsApiError(
      status,
      undefined,
      `diagnostics bundle response shape mismatch (status ${status})`,
    );
  }
  return { bundlePath: bundle_path, bytes, createdAt: created_at };
}
