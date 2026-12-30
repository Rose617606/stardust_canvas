/** 运行时管家客户端 —— 形制照 `environment/environmentApi.ts` 的**形状 B**：
 * 路径常量 ＋ `fetchImpl(\`${baseUrl}${PATH}\`, { ... })` 直发
 * （契约账本 `tests/contract/test_frontend_backend_routes.py` 从请求点抽路径；
 * 「先拼成变量再传」会抽不到）。
 *
 * ## 两条全局口径
 *
 * - 网络层失败（fetch 直接抛／超时）包成 `status: 0`，`retryable: true`，**不静默**；
 * - 非 2xx 读本边界信封 `{code, message, retryable}` ⇒ `RuntimeApiError`；
 *   `retryable` 只认后端给的值，缺失按 `false`（与后端「未记录码一律 False」同规）。
 *
 * ## 状态形状的边界
 *
 * `GET status` 是**快照**：方案第 2 节列出的字段在、类型对，才交给面板。形状不对**响亮抛**，
 * 不把半份快照塞给面板——面板的按钮/进度/错误卡都是按完整状态机写的。
 * 嵌套的**可选**字段（operation 的具体阶段、paths 的具体路径）允许 `null`／缺省；
 * 后端将来多给的键不会跟上来（解析器只挑白名单键）。
 *
 * ## 本地诊断值
 *
 * `paths`/`process.baseUrl`/错误 message 只经返回值交给面板上屏；本文件**不写日志、
 * 不发第三方**。脱敏归面板（与 `EnvironmentPanel` 同一支脱敏器）。
 */

import {
  RUNTIME_ACTION_HEADER,
  RUNTIME_ACTION_HEADER_VALUE,
  RUNTIME_INSTALL_PATH,
  RUNTIME_REQUEST_TIMEOUT_MS,
  RUNTIME_START_PATH,
  RUNTIME_STATES,
  RUNTIME_STATUS_PATH,
  RUNTIME_STOP_PATH,
  type RuntimeActionKind,
  type RuntimeErrorInfo,
  type RuntimeGeneration,
  type RuntimeHealth,
  type RuntimeOperation,
  type RuntimePaths,
  type RuntimeProcess,
  type RuntimeState,
  type RuntimeStatus,
} from "./runtimeConstants";

/** POST 的 JSON body（方案第 2 节要求照实写 `{}`）。 */
const RUNTIME_ACTION_BODY = "{}";

export class RuntimeApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly retryable: boolean;

  constructor(
    status: number,
    code: string | undefined,
    message: string,
    retryable: boolean = false,
  ) {
    super(message);
    this.name = "RuntimeApiError";
    this.status = status;
    this.code = code;
    this.retryable = retryable;
  }
}

export interface RuntimeClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
  /** 注入用（测试缩短等待）；缺省 `RUNTIME_REQUEST_TIMEOUT_MS`。 */
  timeoutMs?: number;
}

export interface RuntimeActionResponse {
  /** 后端受理动作后返回的操作号；已装/已跑/已停的幂等回 200 时也可能带。 */
  readonly operationId: string | null;
  /** 动作回体若顺手带状态，照读；没有就**不放这个键**（以随后轮询为准）。 */
  readonly state?: RuntimeState | null;
}

export interface RuntimeClient {
  getStatus(): Promise<RuntimeStatus>;
  install(): Promise<RuntimeActionResponse>;
  start(): Promise<RuntimeActionResponse>;
  stop(): Promise<RuntimeActionResponse>;
}

type UnknownRecord = Record<string, unknown>;

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function invalidShape(context: string, httpStatus: number, detail: string): RuntimeApiError {
  return new RuntimeApiError(httpStatus, undefined, `${context}: ${detail}`, false);
}

function requireRecord(
  value: unknown,
  context: string,
  httpStatus: number,
): UnknownRecord {
  if (!isRecord(value)) {
    throw invalidShape(context, httpStatus, "expected a JSON object");
  }
  return value;
}

/** 取第一个出现的别名键（后端历史/未来命名差异只在这里吸收）。 */
function pickKey(record: UnknownRecord, keys: readonly string[]): unknown {
  for (const key of keys) {
    if (Object.prototype.hasOwnProperty.call(record, key)) return record[key];
  }
  return undefined;
}

function readStringOrNull(
  record: UnknownRecord,
  keys: readonly string[],
  context: string,
  httpStatus: number,
): string | null {
  const value = pickKey(record, keys);
  if (value === undefined || value === null) return null;
  if (typeof value !== "string") {
    throw invalidShape(context, httpStatus, `expected ${keys[0]} to be a string or null`);
  }
  return value;
}

function requireString(
  record: UnknownRecord,
  keys: readonly string[],
  context: string,
  httpStatus: number,
): string {
  const value = readStringOrNull(record, keys, context, httpStatus);
  if (value === null || value.trim() === "") {
    throw invalidShape(context, httpStatus, `expected ${keys[0]} to be a non-empty string`);
  }
  return value;
}

function readNumberOrNull(
  record: UnknownRecord,
  keys: readonly string[],
  context: string,
  httpStatus: number,
): number | null {
  const value = pickKey(record, keys);
  if (value === undefined || value === null) return null;
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw invalidShape(context, httpStatus, `expected ${keys[0]} to be a finite number or null`);
  }
  return value;
}

function requireNumber(
  record: UnknownRecord,
  keys: readonly string[],
  context: string,
  httpStatus: number,
): number {
  const value = readNumberOrNull(record, keys, context, httpStatus);
  if (value === null) {
    throw invalidShape(context, httpStatus, `expected ${keys[0]} to be a number`);
  }
  return value;
}

function readBooleanOrNull(
  record: UnknownRecord,
  keys: readonly string[],
  context: string,
  httpStatus: number,
): boolean | null {
  const value = pickKey(record, keys);
  if (value === undefined || value === null) return null;
  if (typeof value !== "boolean") {
    throw invalidShape(context, httpStatus, `expected ${keys[0]} to be a boolean or null`);
  }
  return value;
}

function requireBoolean(
  record: UnknownRecord,
  keys: readonly string[],
  context: string,
  httpStatus: number,
): boolean {
  const value = readBooleanOrNull(record, keys, context, httpStatus);
  if (value === null) {
    throw invalidShape(context, httpStatus, `expected ${keys[0]} to be a boolean`);
  }
  return value;
}

function isRuntimeState(value: unknown): value is RuntimeState {
  return (
    typeof value === "string" &&
    (RUNTIME_STATES as readonly string[]).includes(value)
  );
}

/** 秒级 / 毫秒级 epoch 的分界：> 1e12 视为毫秒（2001 年后的毫秒值都在这之上）。 */
const EPOCH_MILLISECONDS_THRESHOLD = 1_000_000_000_000;

/** 时间戳字段：后端的 ISO 字符串按原值收；epoch 数字归一成 ISO（Python 侧两种写法都常见）。 */
function readTimestampOrNull(
  record: UnknownRecord,
  keys: readonly string[],
  context: string,
  httpStatus: number,
): string | null {
  const value = pickKey(record, keys);
  if (value === undefined || value === null) return null;
  if (typeof value === "string") return value;
  if (typeof value === "number" && Number.isFinite(value)) {
    const milliseconds =
      value > EPOCH_MILLISECONDS_THRESHOLD ? value : value * 1_000;
    return new Date(milliseconds).toISOString();
  }
  throw invalidShape(context, httpStatus, `expected ${keys[0]} to be a timestamp or null`);
}

// ── operation / progress ────────────────────────────────────────────────

interface NormalizedProgress {
  readonly fraction: number | null;
  readonly downloadedBytes: number | null;
  readonly totalBytes: number | null;
}

const FRACTION_MIN = 0;
const FRACTION_MAX = 1;
const PERCENT_DIVISOR = 100;

function clampFraction(value: number): number {
  return Math.min(FRACTION_MAX, Math.max(FRACTION_MIN, value));
}

/** 数字比例：0–1 按原值；>1 视为百分数（0–100）归一。
 *  Why 允许两档：后端下载器只报字节，管理器可能报比例也可能报百分数；
 *  这是**归一**不是**合成**——没有值就不给，绝不用阶段猜百分比。 */
function normalizeProgressNumber(value: number): number {
  return clampFraction(value > FRACTION_MAX ? value / PERCENT_DIVISOR : value);
}

function readProgress(value: unknown, context: string, httpStatus: number): NormalizedProgress {
  if (value === undefined || value === null) {
    return { fraction: null, downloadedBytes: null, totalBytes: null };
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      throw invalidShape(context, httpStatus, "progress must be a finite number");
    }
    return {
      fraction: normalizeProgressNumber(value),
      downloadedBytes: null,
      totalBytes: null,
    };
  }
  const record = requireRecord(value, context, httpStatus);
  const downloadedBytes = readNumberOrNull(
    record,
    ["downloadedBytes", "downloaded_bytes", "downloaded", "receivedBytes"],
    `${context}.progress`,
    httpStatus,
  );
  const totalBytes = readNumberOrNull(
    record,
    ["totalBytes", "total_bytes", "total", "sizeBytes", "size_bytes"],
    `${context}.progress`,
    httpStatus,
  );
  const explicitFraction = readNumberOrNull(
    record,
    ["fraction", "ratio"],
    `${context}.progress`,
    httpStatus,
  );
  const explicitPercent = readNumberOrNull(
    record,
    ["percent", "percentage"],
    `${context}.progress`,
    httpStatus,
  );
  let fraction: number | null = null;
  if (explicitFraction !== null) {
    fraction = clampFraction(explicitFraction);
  } else if (explicitPercent !== null) {
    fraction = clampFraction(explicitPercent / PERCENT_DIVISOR);
  } else if (
    downloadedBytes !== null &&
    totalBytes !== null &&
    totalBytes > 0
  ) {
    fraction = clampFraction(downloadedBytes / totalBytes);
  }
  return { fraction, downloadedBytes, totalBytes };
}

function normalizeBundle(value: unknown, context: string, httpStatus: number): string | null {
  if (value === undefined || value === null) return null;
  if (typeof value === "string") return value.trim() === "" ? null : value;
  if (!isRecord(value)) {
    throw invalidShape(context, httpStatus, "operation.bundle must be a string, object or null");
  }
  const version = readStringOrNull(value, ["version"], `${context}.bundle`, httpStatus);
  const target = readStringOrNull(value, ["target"], `${context}.bundle`, httpStatus);
  const buildId = readStringOrNull(value, ["buildId", "build_id"], `${context}.bundle`, httpStatus);
  const fileName = readStringOrNull(value, ["file"], `${context}.bundle`, httpStatus);
  const parts = [version, target, buildId === null ? null : `#${buildId}`].filter(
    (part): part is string => part !== null && part !== "",
  );
  if (parts.length > 0) return parts.join(" · ");
  return fileName;
}

function readOperation(
  value: unknown,
  context: string,
  httpStatus: number,
): RuntimeOperation | null {
  if (value === undefined || value === null) return null;
  const record = requireRecord(value, context, httpStatus);
  const progress = readProgress(record.progress, context, httpStatus);
  const elapsedSec = readNumberOrNull(
    record,
    ["elapsedSec", "elapsed_sec"],
    context,
    httpStatus,
  );
  const elapsedMs = readNumberOrNull(record, ["elapsedMs", "elapsed_ms"], context, httpStatus);
  return {
    id: readStringOrNull(record, ["id", "operationId", "operation_id"], context, httpStatus),
    bundle: normalizeBundle(record.bundle, context, httpStatus),
    phase: readStringOrNull(record, ["phase"], context, httpStatus),
    progress: progress.fraction,
    downloadedBytes: progress.downloadedBytes,
    totalBytes: progress.totalBytes,
    elapsedMs: elapsedMs ?? (elapsedSec === null ? null : elapsedSec * 1_000),
    startedAt: readTimestampOrNull(record, ["startedAt", "started_at"], context, httpStatus),
  };
}

// ── paths / process / health / generation / error ──────────────────────

function readPaths(value: unknown, context: string, httpStatus: number): RuntimePaths {
  if (value === undefined || value === null) {
    return {
      installRoot: null,
      venvHome: null,
      manifestPath: null,
      controlRoot: null,
      logsDir: null,
      logPath: null,
    };
  }
  const record = requireRecord(value, context, httpStatus);
  return {
    installRoot: readStringOrNull(
      record,
      ["installRoot", "install_root", "root"],
      context,
      httpStatus,
    ),
    venvHome: readStringOrNull(
      record,
      ["venvHome", "venv_home", "venvDir", "venv_dir", "venv"],
      context,
      httpStatus,
    ),
    manifestPath: readStringOrNull(
      record,
      ["manifestPath", "manifest_path", "manifest"],
      context,
      httpStatus,
    ),
    controlRoot: readStringOrNull(
      record,
      ["controlRoot", "control_root", "control"],
      context,
      httpStatus,
    ),
    logsDir: readStringOrNull(
      record,
      ["logsDir", "logs_dir", "logDir", "log_dir", "logs"],
      context,
      httpStatus,
    ),
    logPath: readStringOrNull(
      record,
      ["logPath", "log_path", "logFile", "log_file"],
      context,
      httpStatus,
    ),
  };
}

function readProcess(value: unknown, context: string, httpStatus: number): RuntimeProcess {
  if (value === undefined || value === null) {
    return { pid: null, baseUrl: null, owned: false, recovered: false };
  }
  const record = requireRecord(value, context, httpStatus);
  return {
    pid: readNumberOrNull(record, ["pid"], context, httpStatus),
    baseUrl: readStringOrNull(record, ["baseUrl", "base_url"], context, httpStatus),
    owned: readBooleanOrNull(record, ["owned"], context, httpStatus) ?? false,
    recovered: readBooleanOrNull(record, ["recovered"], context, httpStatus) ?? false,
  };
}

function readHealth(value: unknown, context: string, httpStatus: number): RuntimeHealth {
  if (value === undefined || value === null) return { ok: null, detail: null };
  if (typeof value === "boolean") return { ok: value, detail: null };
  const record = requireRecord(value, context, httpStatus);
  return {
    ok: readBooleanOrNull(record, ["ok"], context, httpStatus),
    detail: readStringOrNull(record, ["detail", "message"], context, httpStatus),
  };
}

function readGeneration(
  value: unknown,
  context: string,
  httpStatus: number,
): RuntimeGeneration | null {
  if (value === undefined || value === null) return null;
  const record = requireRecord(value, context, httpStatus);
  return {
    baseUrl: readStringOrNull(record, ["baseUrl", "base_url"], context, httpStatus),
  };
}

function readErrorInfo(
  value: unknown,
  context: string,
  httpStatus: number,
): RuntimeErrorInfo | null {
  if (value === undefined || value === null) return null;
  const record = requireRecord(value, context, httpStatus);
  return {
    code: requireString(record, ["code"], context, httpStatus),
    message: requireString(record, ["message"], context, httpStatus),
    retryable: requireBoolean(record, ["retryable"], context, httpStatus),
    phase: readStringOrNull(record, ["phase"], context, httpStatus),
    at: readTimestampOrNull(record, ["at"], context, httpStatus),
  };
}

// ── 回体解析 ───────────────────────────────────────────────────────────

/** 状态快照 → `RuntimeStatus`。形状不对抛 `RuntimeApiError`（不把半份快照交给面板）。 */
export function parseRuntimeStatus(payload: unknown, httpStatus = 200): RuntimeStatus {
  const record = requireRecord(payload, "runtime status response", httpStatus);
  const state = record.state;
  if (!isRuntimeState(state)) {
    throw invalidShape(
      "runtime status response",
      httpStatus,
      `state must be one of ${RUNTIME_STATES.join(", ")}`,
    );
  }
  // 顶层字段全部必须在（方案第 2 节的形状）；嵌套值允许 null。
  for (const key of [
    "schemaVersion",
    "installed",
    "operation",
    "paths",
    "process",
    "health",
    "generation",
    "error",
    "updatedAt",
  ]) {
    if (!Object.prototype.hasOwnProperty.call(record, key)) {
      throw invalidShape(
        "runtime status response",
        httpStatus,
        `missing ${key}`,
      );
    }
  }
  return {
    schemaVersion: requireNumber(record, ["schemaVersion", "schema_version"], "runtime status response", httpStatus),
    state,
    installed: requireBoolean(record, ["installed"], "runtime status response", httpStatus),
    operation: readOperation(record.operation, "runtime status operation", httpStatus),
    paths: readPaths(record.paths, "runtime status paths", httpStatus),
    process: readProcess(record.process, "runtime status process", httpStatus),
    health: readHealth(record.health, "runtime status health", httpStatus),
    generation: readGeneration(record.generation, "runtime status generation", httpStatus),
    error: readErrorInfo(record.error, "runtime status error", httpStatus),
    updatedAt: readTimestampOrNull(
      record,
      ["updatedAt", "updated_at"],
      "runtime status response",
      httpStatus,
    ),
  };
}

/** 动作回体 → `{operationId, state}`；204/空体也合法（幂等 200/202 可能不带体）。 */
export function parseRuntimeActionResponse(
  payload: unknown,
  httpStatus = 202,
): RuntimeActionResponse {
  if (payload === undefined || payload === null) {
    return { operationId: null };
  }
  const record = requireRecord(payload, "runtime action response", httpStatus);
  const operation = isRecord(record.operation) ? record.operation : null;
  const operationId =
    readStringOrNull(record, ["operationId", "operation_id"], "runtime action response", httpStatus) ??
    (operation === null
      ? null
      : readStringOrNull(operation, ["id", "operationId", "operation_id"], "runtime action response.operation", httpStatus));
  const stateValue = record.state;
  let state: RuntimeState | null = null;
  if (stateValue !== undefined && stateValue !== null) {
    if (!isRuntimeState(stateValue)) {
      throw invalidShape(
        "runtime action response",
        httpStatus,
        `state must be one of ${RUNTIME_STATES.join(", ")}`,
      );
    }
    state = stateValue;
  }
  return state === null ? { operationId } : { operationId, state };
}

// ── 客户端 ─────────────────────────────────────────────────────────────

const readJsonBody = async (response: Response): Promise<unknown> => {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
};

function readFailure(status: number, payload: unknown): RuntimeApiError {
  const record = isRecord(payload) ? payload : {};
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : `runtime request failed with HTTP ${status}`;
  // Why 缺省 false：后端约定「未记录码一律 False」，前端不许按 HTTP 码猜。
  const retryable = typeof record.retryable === "boolean" ? record.retryable : false;
  return new RuntimeApiError(status, code, message, retryable);
}

export function createRuntimeClient(options: RuntimeClientOptions): RuntimeClient {
  // Why 构造期校验：baseUrl 缺失时 URL 只拼出路径，fetch 的报错会把排障引向网络。
  if (!options.baseUrl) {
    throw new Error("RuntimeClient: baseUrl is required");
  }
  const timeoutMs = options.timeoutMs ?? RUNTIME_REQUEST_TIMEOUT_MS;
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw new Error("RuntimeClient: timeoutMs must be a positive number");
  }
  const fetchImpl: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  /** 统一发请求：超时/网络失败 → `status:0`；非 2xx → 读信封抛 `RuntimeApiError`。 */
  async function send(
    url: string,
    init: RequestInit,
    label: string,
  ): Promise<{ response: Response; payload: unknown }> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    let response: Response;
    try {
      response = await fetchImpl(url, { ...init, signal: controller.signal });
    } catch (error) {
      if (controller.signal.aborted) {
        throw new RuntimeApiError(
          0,
          undefined,
          `${label} timed out after ${timeoutMs} ms`,
          true,
        );
      }
      throw new RuntimeApiError(0, undefined, `${label} failed: ${errorText(error)}`, true);
    } finally {
      clearTimeout(timer);
    }
    const payload = await readJsonBody(response);
    if (!response.ok) {
      throw readFailure(response.status, payload);
    }
    return { response, payload };
  }

  const actionInit = (): RequestInit => ({
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      [RUNTIME_ACTION_HEADER]: RUNTIME_ACTION_HEADER_VALUE,
    },
    body: RUNTIME_ACTION_BODY,
  });

  return {
    async getStatus() {
      // 形状 B：模板里直接拼基址与路径常量（契约账本从这一句抽请求点）。
      const { response, payload } = await send(
        `${options.baseUrl}${RUNTIME_STATUS_PATH}`,
        // 状态是即时快照：显式 no-store，避免浏览器/代理复用旧快照（后端也回 Cache-Control: no-store）。
        { method: "GET", cache: "no-store" },
        "runtime status request",
      );
      return parseRuntimeStatus(payload, response.status);
    },
    async install() {
      const { response, payload } = await send(
        `${options.baseUrl}${RUNTIME_INSTALL_PATH}`,
        actionInit(),
        "runtime install request",
      );
      return parseRuntimeActionResponse(payload, response.status);
    },
    async start() {
      const { response, payload } = await send(
        `${options.baseUrl}${RUNTIME_START_PATH}`,
        actionInit(),
        "runtime start request",
      );
      return parseRuntimeActionResponse(payload, response.status);
    },
    async stop() {
      const { response, payload } = await send(
        `${options.baseUrl}${RUNTIME_STOP_PATH}`,
        actionInit(),
        "runtime stop request",
      );
      return parseRuntimeActionResponse(payload, response.status);
    },
  };
}

/** 面板只关心动作种类对应的客户端方法；集中一处，避免三处 switch 抄三份。 */
export function callRuntimeAction(
  client: RuntimeClient,
  action: RuntimeActionKind,
): Promise<RuntimeActionResponse> {
  switch (action) {
    case "install":
      return client.install();
    case "start":
      return client.start();
    case "stop":
      return client.stop();
  }
}
