/** 模型包客户端 —— 形制照 `runtime/runtimeApi.ts`：
 * 路径常量 ＋ 本地 `send(\`${options.baseUrl}${PATH}\`, ...)` 助手
 * （契约账本 `tests/contract/test_frontend_backend_routes.py` 的形状 H 从这一句抽请求点；
 * 「先拼成变量再传」会抽不到）。
 *
 * ## 两条全局口径
 *
 * - 网络层失败（fetch 直接抛／超时）包成 `status: 0`、`retryable: true`，**不静默**；
 * - 非 2xx 读后端信封 `{code,message,retryable,phase,at}` ⇒ `ModelPackApiError`；
 *   `retryable` 只认后端给的值，缺失按 `false`（与后端「表外码一律 False」同规）。
 *
 * ## 状态形状的边界
 *
 * status 是**快照**：`state` 与 `packs` 是必需项，形状不对就响亮抛，不把半份快照交给面板。
 * 嵌套的可选字段（pack 汇总值、operation 细节、错误 phase）允许缺省／`null`；
 * 面板据此决定显示什么，**本文件不补**：没有的字节数就是 `null`，不合成 0。
 *
 * ## 隐私
 *
 * status 口不回 URL；本文件也只挑白名单字段，不把整个 JSON 留给面板。
 */

import {
  MODEL_PACK_ACTION_HEADER,
  MODEL_PACK_ACTION_HEADER_VALUE,
  MODEL_PACK_CANCEL_PATH,
  MODEL_PACK_INSTALL_PATH,
  MODEL_PACK_REQUEST_TIMEOUT_MS,
  MODEL_PACK_STATUS_PATH,
  isModelPackState,
  type ModelPack,
  type ModelPackActionResponse,
  type ModelPackErrorInfo,
  type ModelPackFile,
  type ModelPackOperation,
  type ModelPackState,
  type ModelPackStatus,
} from "./modelPackConstants";

/** POST 的 JSON body：`{}`＝全部；`{packs:[...]}`＝选包。 */
const MODEL_PACK_ALL_BODY = "{}";

export class ModelPackApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;
  readonly retryable: boolean;
  readonly phase: string | null;
  readonly at: string | null;

  constructor(
    status: number,
    code: string | undefined,
    message: string,
    retryable: boolean = false,
    phase: string | null = null,
    at: string | null = null,
  ) {
    super(message);
    this.name = "ModelPackApiError";
    this.status = status;
    this.code = code;
    this.retryable = retryable;
    this.phase = phase;
    this.at = at;
  }
}

export interface ModelPackClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
  /** 注入用（测试缩短等待）；缺省 `MODEL_PACK_REQUEST_TIMEOUT_MS`。 */
  timeoutMs?: number;
}

export interface ModelPackClient {
  getStatus(): Promise<ModelPackStatus>;
  /** `undefined`＝全部包；`["image"]`＝选包。空数组按「全部」处理（后端拒空数组）。 */
  install(packIds?: readonly string[]): Promise<ModelPackActionResponse>;
  /** 取消当前活跃下载 operation；结果以随后 `getStatus()` 的 `cancelled` 状态为准。
   *  首次取消回 202（新 operationId）；无活跃 operation（`not-running`）或已请求过取消
   *  （`already-cancelling`）回 200 哨兵：`operationId=null`、`accepted=false`，都不是错误。
   *  动作闸不合格才回 403；关停中回 503。 */
  cancel(): Promise<ModelPackActionResponse>;
}

type UnknownRecord = Record<string, unknown>;

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function invalidShape(context: string, httpStatus: number, detail: string): ModelPackApiError {
  return new ModelPackApiError(httpStatus, undefined, `${context}: ${detail}`, false);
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

function readNonNegativeNumberOrNull(
  record: UnknownRecord,
  keys: readonly string[],
  context: string,
  httpStatus: number,
): number | null {
  const value = readNumberOrNull(record, keys, context, httpStatus);
  if (value !== null && value < 0) {
    throw invalidShape(context, httpStatus, `expected ${keys[0]} to be >= 0`);
  }
  return value;
}

function requireNonNegativeNumber(
  record: UnknownRecord,
  keys: readonly string[],
  context: string,
  httpStatus: number,
): number {
  const value = readNonNegativeNumberOrNull(record, keys, context, httpStatus);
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

/** 秒级 / 毫秒级 epoch 的分界：> 1e12 视为毫秒（2001 年后的毫秒值都在这之上）。 */
const EPOCH_MILLISECONDS_THRESHOLD = 1_000_000_000_000;

/** 时间戳字段：ISO 字符串按原值收；epoch 数字归一成 ISO（后端 `time.time()` 是秒）。 */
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

// ── 嵌套形状 ─────────────────────────────────────────────────────────────

function readErrorInfo(
  value: unknown,
  context: string,
  httpStatus: number,
): ModelPackErrorInfo | null {
  if (value === undefined || value === null) return null;
  const record = requireRecord(value, context, httpStatus);
  return {
    code: requireString(record, ["code"], context, httpStatus),
    message: requireString(record, ["message"], context, httpStatus),
    retryable: readBooleanOrNull(record, ["retryable"], context, httpStatus) ?? false,
    phase: readStringOrNull(record, ["phase"], context, httpStatus),
    at: readTimestampOrNull(record, ["at"], context, httpStatus),
  };
}

function readStringArray(
  value: unknown,
  context: string,
  httpStatus: number,
): string[] {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value)) {
    throw invalidShape(context, httpStatus, "expected an array of strings");
  }
  return value.map((item) => {
    if (typeof item !== "string") {
      throw invalidShape(context, httpStatus, "expected an array of strings");
    }
    return item;
  });
}

function readFile(
  value: unknown,
  context: string,
  httpStatus: number,
): ModelPackFile {
  const record = requireRecord(value, context, httpStatus);
  return {
    file: requireString(record, ["file"], context, httpStatus),
    targetSubdir: requireString(record, ["targetSubdir", "target_subdir"], context, httpStatus),
    relativePath: readStringOrNull(record, ["relativePath", "relative_path"], context, httpStatus),
    sizeBytes: requireNonNegativeNumber(record, ["sizeBytes", "size_bytes"], context, httpStatus),
    installed: readBooleanOrNull(record, ["installed"], context, httpStatus),
    bytesOnDisk: readNonNegativeNumberOrNull(
      record,
      ["bytesOnDisk", "bytes_on_disk"],
      context,
      httpStatus,
    ),
    partialBytes: readNonNegativeNumberOrNull(
      record,
      ["partialBytes", "partial_bytes"],
      context,
      httpStatus,
    ),
    license: readStringOrNull(record, ["license"], context, httpStatus),
    sha256: readStringOrNull(record, ["sha256"], context, httpStatus),
    error: readErrorInfo(record.error, `${context}.error`, httpStatus),
  };
}

/** 包汇总值优先读后端；缺省时从文件推导。
 *  Why 推导时保留 `null`：有文件状态未知（模型根不可用）时，不能把「不知道」算成 0。 */
function readPack(value: unknown, index: number, httpStatus: number): ModelPack {
  const context = `model pack status response packs[${index}]`;
  const record = requireRecord(value, context, httpStatus);
  const id = requireString(record, ["id"], context, httpStatus);
  const kind = requireString(record, ["kind"], context, httpStatus);
  const label = requireString(record, ["label"], context, httpStatus);
  const filesValue = record.files;
  if (!Array.isArray(filesValue)) {
    throw invalidShape(context, httpStatus, "expected files to be an array");
  }
  const files = filesValue.map((item, fileIndex) =>
    readFile(item, `${context}.files[${fileIndex}]`, httpStatus),
  );
  const totalBytes =
    readNonNegativeNumberOrNull(record, ["totalBytes", "total_bytes"], context, httpStatus) ??
    files.reduce((sum, file) => sum + file.sizeBytes, 0);
  const anyUnknown = files.some((file) => file.installed === null);
  const derivedInstalledBytes = anyUnknown
    ? null
    : files.reduce(
        (sum, file) => (file.installed === true ? sum + file.sizeBytes : sum),
        0,
      );
  const installedBytes =
    readNonNegativeNumberOrNull(
      record,
      ["installedBytes", "installed_bytes"],
      context,
      httpStatus,
    ) ?? derivedInstalledBytes;
  const missingBytes =
    readNonNegativeNumberOrNull(
      record,
      ["missingBytes", "missing_bytes"],
      context,
      httpStatus,
    ) ?? (installedBytes === null ? null : Math.max(0, totalBytes - installedBytes));
  const derivedInstalled =
    files.length === 0
      ? null
      : files.every((file) => file.installed === true)
        ? true
        : files.every((file) => file.installed === null)
          ? null
          : false;
  const fileCount =
    readNonNegativeNumberOrNull(record, ["fileCount", "file_count"], context, httpStatus) ??
    files.length;
  return {
    id,
    kind,
    label,
    fileCount,
    totalBytes,
    installedBytes,
    missingBytes,
    installed: readBooleanOrNull(record, ["installed"], context, httpStatus) ?? derivedInstalled,
    files,
  };
}

function readOperation(
  value: unknown,
  context: string,
  httpStatus: number,
): ModelPackOperation | null {
  if (value === undefined || value === null) return null;
  const record = requireRecord(value, context, httpStatus);
  return {
    operationId: readStringOrNull(record, ["operationId", "operation_id"], context, httpStatus),
    kind: readStringOrNull(record, ["kind"], context, httpStatus),
    phase: readStringOrNull(record, ["phase"], context, httpStatus),
    progress: readNumberOrNull(record, ["progress"], context, httpStatus),
    packIds: readStringArray(record.packs, `${context}.packs`, httpStatus),
    currentFile: readStringOrNull(record, ["currentFile", "current_file"], context, httpStatus),
    filesTotal: readNonNegativeNumberOrNull(
      record,
      ["filesTotal", "files_total"],
      context,
      httpStatus,
    ),
    filesDone: readNonNegativeNumberOrNull(
      record,
      ["filesDone", "files_done"],
      context,
      httpStatus,
    ),
    bytesTotal: readNonNegativeNumberOrNull(
      record,
      ["bytesTotal", "bytes_total"],
      context,
      httpStatus,
    ),
    bytesDone: readNonNegativeNumberOrNull(
      record,
      ["bytesDone", "bytes_done"],
      context,
      httpStatus,
    ),
    startedAt: readTimestampOrNull(record, ["startedAt", "started_at"], context, httpStatus),
    finishedAt: readTimestampOrNull(record, ["finishedAt", "finished_at"], context, httpStatus),
    error: readErrorInfo(record.error, `${context}.error`, httpStatus),
  };
}

// ── 回体解析 ─────────────────────────────────────────────────────────────

/** 状态快照 → `ModelPackStatus`。形状不对抛 `ModelPackApiError`（不把半份快照交给面板）。 */
export function parseModelPackStatus(payload: unknown, httpStatus = 200): ModelPackStatus {
  const context = "model pack status response";
  const record = requireRecord(payload, context, httpStatus);
  if (!isModelPackState(record.state)) {
    throw invalidShape(context, httpStatus, "state is not a known model pack state");
  }
  const packsValue = record.packs;
  if (!Array.isArray(packsValue)) {
    throw invalidShape(context, httpStatus, "expected packs to be an array");
  }
  const packs = packsValue.map((item, index) => readPack(item, index, httpStatus));
  return {
    schemaVersion: readNonNegativeNumberOrNull(
      record,
      ["schemaVersion", "schema_version"],
      context,
      httpStatus,
    ),
    state: record.state,
    packs,
    totalBytes: readNonNegativeNumberOrNull(
      record,
      ["totalBytes", "total_bytes"],
      context,
      httpStatus,
    ),
    installedBytes: readNonNegativeNumberOrNull(
      record,
      ["installedBytes", "installed_bytes"],
      context,
      httpStatus,
    ),
    missingBytes: readNonNegativeNumberOrNull(
      record,
      ["missingBytes", "missing_bytes"],
      context,
      httpStatus,
    ),
    operation: readOperation(record.operation, `${context}.operation`, httpStatus),
    error: readErrorInfo(record.error, `${context}.error`, httpStatus),
    updatedAt: readTimestampOrNull(record, ["updatedAt", "updated_at"], context, httpStatus),
  };
}

/** 动作回体 → `{operationId,state,accepted,operation}`；204/空体也合法（幂等 200/202 可能不带体）。 */
export function parseModelPackActionResponse(
  payload: unknown,
  httpStatus = 202,
): ModelPackActionResponse {
  if (payload === undefined || payload === null) {
    return { operationId: null, state: null, accepted: null, operation: null };
  }
  const context = "model pack install response";
  const record = requireRecord(payload, context, httpStatus);
  const stateValue = record.state;
  let state: ModelPackState | null = null;
  if (stateValue !== undefined && stateValue !== null) {
    if (!isModelPackState(stateValue)) {
      throw invalidShape(context, httpStatus, "state is not a known model pack state");
    }
    state = stateValue;
  }
  return {
    operationId: readStringOrNull(record, ["operationId", "operation_id"], context, httpStatus),
    state,
    accepted: readBooleanOrNull(record, ["accepted"], context, httpStatus),
    operation: readOperation(record.operation, `${context}.operation`, httpStatus),
  };
}

// ── 客户端 ───────────────────────────────────────────────────────────────

const readJsonBody = async (response: Response): Promise<unknown> => {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
};

function readFailure(status: number, payload: unknown): ModelPackApiError {
  const record = isRecord(payload) ? payload : {};
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : `模型包请求失败（HTTP ${status}）`;
  // Why 缺省 false：后端约定「表外码一律 False」，前端不许按 HTTP 码猜。
  const retryable = typeof record.retryable === "boolean" ? record.retryable : false;
  const phase = typeof record.phase === "string" ? record.phase : null;
  const atValue = record.at;
  const at =
    typeof atValue === "string"
      ? atValue
      : typeof atValue === "number" && Number.isFinite(atValue)
        ? new Date(
            atValue > EPOCH_MILLISECONDS_THRESHOLD ? atValue : atValue * 1_000,
          ).toISOString()
        : null;
  return new ModelPackApiError(status, code, message, retryable, phase, at);
}

/** 安装 body：不传参＝全部 `{}`；传包名＝`{packs:[...]}`。
 *  Why 空数组归「全部」：后端把 `{"packs":[]}` 判 400；调用方传空表时按「全部」更符合直觉。 */
export function modelPackInstallBody(packIds?: readonly string[]): string {
  if (packIds === undefined) return MODEL_PACK_ALL_BODY;
  const cleaned = packIds
    .map((packId) => packId.trim())
    .filter((packId) => packId !== "");
  if (cleaned.length === 0) return MODEL_PACK_ALL_BODY;
  return JSON.stringify({ packs: cleaned });
}

export function createModelPackClient(options: ModelPackClientOptions): ModelPackClient {
  // Why 构造期校验：baseUrl 缺失时 URL 只拼出路径，fetch 的报错会把排障引向网络。
  if (!options.baseUrl) {
    throw new Error("ModelPackClient: baseUrl is required");
  }
  const timeoutMs = options.timeoutMs ?? MODEL_PACK_REQUEST_TIMEOUT_MS;
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw new Error("ModelPackClient: timeoutMs must be a positive number");
  }
  const fetchImpl: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  /** 统一发请求：超时/网络失败 → `status:0`；非 2xx → 读信封抛 `ModelPackApiError`。
   *  `bodyOverride` 给 install 用：动作头/方法仍由 `actionInit()` 这一处给（契约账本认这一句）。 */
  async function send(
    url: string,
    init: RequestInit,
    label: string,
    bodyOverride?: string,
  ): Promise<{ response: Response; payload: unknown }> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    let response: Response;
    try {
      response = await fetchImpl(url, {
        ...init,
        body: bodyOverride ?? init.body,
        signal: controller.signal,
      });
    } catch (error) {
      if (controller.signal.aborted) {
        throw new ModelPackApiError(
          0,
          undefined,
          `${label}超时（${timeoutMs} ms）`,
          true,
        );
      }
      throw new ModelPackApiError(0, undefined, `${label}失败：${errorText(error)}`, true);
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
      [MODEL_PACK_ACTION_HEADER]: MODEL_PACK_ACTION_HEADER_VALUE,
    },
  });

  return {
    async getStatus() {
      // 形状 H：模板里直接拼基址与路径常量（契约账本从这一句抽请求点）。
      const { response, payload } = await send(
        `${options.baseUrl}${MODEL_PACK_STATUS_PATH}`,
        // 状态是即时快照：显式 no-store，避免浏览器/代理复用旧快照（后端也回 Cache-Control: no-store）。
        { method: "GET", cache: "no-store" },
        "模型包状态请求",
      );
      return parseModelPackStatus(payload, response.status);
    },
    async install(packIds) {
      const { response, payload } = await send(
        `${options.baseUrl}${MODEL_PACK_INSTALL_PATH}`,
        actionInit(),
        "模型包安装请求",
        modelPackInstallBody(packIds),
      );
      return parseModelPackActionResponse(payload, response.status);
    },
    async cancel() {
      // 与 install 同一套动作闸：头/Content-Type 由 actionInit 给，body 是 `{}`。
      const { response, payload } = await send(
        `${options.baseUrl}${MODEL_PACK_CANCEL_PATH}`,
        actionInit(),
        "模型包取消请求",
        MODEL_PACK_ALL_BODY,
      );
      return parseModelPackActionResponse(payload, response.status);
    },
  };
}
