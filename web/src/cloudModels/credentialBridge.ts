/** 桌面凭据桥的类型化包装（P-412 lane 2）。
 *
 * ## 边界
 *
 * 渲染层**只**通过 `window.stardustDesktop.credentialBroker` 访问凭据保险箱；
 * 主进程契约见 `desktop/credentialBroker.js` 的 `createCredentialBroker`：
 * `status() / save(payload) / clear(target)`，**没有读回口**。
 *
 * ## 三态归一
 *
 * - 桥缺失（浏览器 dev、或 preload 没暴露）⇒ `{available:false}`；
 * - 主进程回 `{ok:true,...}` ⇒ `{available:true, ok:true, value}`；
 * - 主进程回 `{ok:false, code, message}` ⇒ `{available:true, ok:false, error}`；
 * - 桥抛异常 / 回形状不认识 ⇒ 固定文案（`error.message` 可能带载荷，禁止上屏）。
 *
 * ## 密钥红线
 *
 * 错误文案在上屏前过一遍擦除：把本次载荷里的 `apiKey` 从 message/code 里换掉。
 * 这是防御「桥被换形/被注入后回声」的第二道闸——主进程侧已保证不回声。
 * 日志只记异常类型，不记 message（异常链上可能持有解密值）。
 */

import {
  MINIMAX_ASR_TRACK_OPTIONS,
  MINIMAX_MEDIA_EDIT_TRACK_OPTIONS,
  MINIMAX_TTS_TRACK_OPTIONS,
  isAssistantProtocol,
  isMinimaxTrackValue,
  type AssistantProtocol,
  type MinimaxTrackValue,
} from "./cloudModelConstants";

export const CREDENTIAL_BRIDGE_ERROR_CODE = "CREDENTIAL_BRIDGE_ERROR";
export const CREDENTIAL_BRIDGE_INVALID_RESPONSE_CODE = "CREDENTIAL_BRIDGE_INVALID_RESPONSE";
export const CREDENTIAL_BRIDGE_REDACTION = "••••";

const CREDENTIAL_BRIDGE_ERROR_MESSAGE = "凭据保险箱操作失败";
const CREDENTIAL_BRIDGE_INVALID_RESPONSE_MESSAGE = "凭据保险箱返回了无法识别的结果";
const CREDENTIAL_BRIDGE_LOG_MESSAGE =
  "[credential-bridge] 凭据桥调用失败（详情省略，避免凭据入日志）";

/** status() 的助手元数据：非密钥；旧桥/字段缺失时为 null（面板据此回退空白）。 */
export interface CredentialBridgeAssistantStatus {
  readonly configured: boolean;
  readonly id: string | null;
  readonly name: string | null;
  readonly protocol: AssistantProtocol | null;
  readonly baseUrl: string | null;
  readonly models: readonly string[] | null;
  readonly defaultModel: string | null;
}

/** status() 的 MiniMax 元数据：非密钥；可选字段缺失时为 null。 */
export interface CredentialBridgeMinimaxStatus {
  readonly configured: boolean;
  readonly baseUrl: string | null;
  readonly asrProvider: MinimaxTrackValue | null;
  readonly ttsProvider: MinimaxTrackValue | null;
  readonly mediaEditProvider: MinimaxTrackValue | null;
}

export interface CredentialBridgeStatus {
  readonly assistant: CredentialBridgeAssistantStatus;
  readonly minimax: CredentialBridgeMinimaxStatus;
}

export interface AssistantCredentialValue {
  readonly id: string;
  readonly name: string;
  readonly protocol: AssistantProtocol;
  readonly baseUrl: string;
  readonly models: readonly string[];
  readonly defaultModel: string;
  readonly apiKey: string;
}

export interface MinimaxCredentialValue {
  readonly apiKey: string;
  readonly baseUrl?: string;
  readonly asrProvider?: MinimaxTrackValue;
  readonly ttsProvider?: MinimaxTrackValue;
  readonly mediaEditProvider?: MinimaxTrackValue;
}

export type CredentialTarget = "assistant" | "minimax";

export type CredentialSavePayload =
  | { readonly target: "assistant"; readonly value: AssistantCredentialValue }
  | { readonly target: "minimax"; readonly value: MinimaxCredentialValue };

export interface CredentialSaveOutcome {
  /** `true` 落盘；`false` 只存内存；`null` 桥没给（clear 不回这一格）。 */
  readonly persistent: boolean | null;
  readonly restartRequired: boolean;
  readonly notice: string;
}

export interface CredentialBridgeError {
  readonly code: string;
  readonly message: string;
}

export type CredentialBridgeResult<T> =
  | { readonly available: false }
  | { readonly available: true; readonly ok: true; readonly value: T }
  | { readonly available: true; readonly ok: false; readonly error: CredentialBridgeError };

interface DesktopCredentialBroker {
  readonly status?: unknown;
  readonly save?: unknown;
  readonly clear?: unknown;
}

type AsyncBridgeMethod = (argument?: unknown) => unknown;

/** 只声明本文件用到的格；桥的其他属性不当作契约。 */
function desktopCredentialBroker(): DesktopCredentialBroker | null {
  if (typeof window === "undefined") return null;
  const desktop = (window as Window & { stardustDesktop?: unknown }).stardustDesktop;
  if (typeof desktop !== "object" || desktop === null) return null;
  const broker = (desktop as { credentialBroker?: unknown }).credentialBroker;
  if (typeof broker !== "object" || broker === null) return null;
  return broker as DesktopCredentialBroker;
}

function methodOf(broker: DesktopCredentialBroker, name: keyof DesktopCredentialBroker): AsyncBridgeMethod | null {
  const candidate = broker[name];
  return typeof candidate === "function" ? (candidate as AsyncBridgeMethod) : null;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isConfiguredState(
  value: unknown,
): value is Record<string, unknown> & { configured: boolean } {
  return isPlainObject(value) && typeof value.configured === "boolean";
}

/** 元数据字符串字段：类型不认识就归 null（形状闸，不整体失败）。 */
function metadataString(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

function metadataStringList(value: unknown): readonly string[] | null {
  if (!Array.isArray(value) || !value.every((item) => typeof item === "string")) {
    return null;
  }
  return [...value];
}

function metadataProtocol(value: unknown): AssistantProtocol | null {
  return typeof value === "string" && isAssistantProtocol(value) ? value : null;
}

function metadataTrack(
  value: unknown,
  options: readonly { readonly value: MinimaxTrackValue }[],
): MinimaxTrackValue | null {
  return typeof value === "string" && isMinimaxTrackValue(options, value) ? value : null;
}

/** 把本次载荷里可能被回声的密钥收集起来（目前只有 `apiKey` 一格）。 */
function payloadSecrets(payload: CredentialSavePayload): readonly string[] {
  const secret = payload.value.apiKey;
  return typeof secret === "string" && secret !== "" ? [secret] : [];
}

function redact(text: string, secrets: readonly string[]): string {
  let result = text;
  for (const secret of secrets) {
    if (secret !== "") {
      result = result.split(secret).join(CREDENTIAL_BRIDGE_REDACTION);
    }
  }
  return result;
}

function failureResult(
  code: string,
  message: string,
  secrets: readonly string[],
): CredentialBridgeResult<never> {
  return {
    available: true,
    ok: false,
    error: { code: redact(code, secrets), message: redact(message, secrets) },
  };
}

function malformedResult(secrets: readonly string[]): CredentialBridgeResult<never> {
  return failureResult(
    CREDENTIAL_BRIDGE_INVALID_RESPONSE_CODE,
    CREDENTIAL_BRIDGE_INVALID_RESPONSE_MESSAGE,
    secrets,
  );
}

/** 桥抛异常：只留类型；message 可能带载荷，固定文案上屏。 */
function thrownResult(error: unknown): CredentialBridgeResult<never> {
  const errorName = error instanceof Error ? error.name : typeof error;
  console.warn(`${CREDENTIAL_BRIDGE_LOG_MESSAGE}（${errorName}）`);
  return {
    available: true,
    ok: false,
    error: {
      code: CREDENTIAL_BRIDGE_ERROR_CODE,
      message: CREDENTIAL_BRIDGE_ERROR_MESSAGE,
    },
  };
}

/** 主进程的失败体（`{ok:false, code, message}`）→ 归一错误；成功体交回 caller。 */
function failureFromResponse(
  response: unknown,
  secrets: readonly string[],
): CredentialBridgeResult<never> | null {
  if (!isPlainObject(response)) return malformedResult(secrets);
  // status() 的回体没有 ok 字段（它不是 save/clear 的信封）⇒ 交给各自的 normalizer。
  if (response.ok === undefined) return null;
  if (response.ok === true) return null;
  if (response.ok !== false) return malformedResult(secrets);
  const code =
    typeof response.code === "string" && response.code.trim() !== ""
      ? response.code.trim()
      : CREDENTIAL_BRIDGE_INVALID_RESPONSE_CODE;
  const message =
    typeof response.message === "string" && response.message.trim() !== ""
      ? response.message.trim()
      : CREDENTIAL_BRIDGE_ERROR_MESSAGE;
  return failureResult(code, message, secrets);
}

/**
 * status 归一：**显式白名单**，只挑 configured ＋ 具名非密钥字段。
 *
 * Why 不是 spread：主进程回体是跨进程数据；多余键（哪怕叫 apiKey）必须丢弃，
 * 且旧桥只回布尔时要能回退 null（前向/后向兼容）。形状闸不是安全闸——密钥红线
 * 仍由主进程侧的 `status()` 保证，这里是纵深防御。
 */
function normalizeStatus(response: unknown): CredentialBridgeStatus | null {
  if (!isPlainObject(response)) return null;
  const assistant = response.assistant;
  const minimax = response.minimax;
  if (!isConfiguredState(assistant) || !isConfiguredState(minimax)) {
    return null;
  }
  return {
    assistant: {
      configured: assistant.configured,
      id: metadataString(assistant.id),
      name: metadataString(assistant.name),
      protocol: metadataProtocol(assistant.protocol),
      baseUrl: metadataString(assistant.baseUrl),
      models: metadataStringList(assistant.models),
      defaultModel: metadataString(assistant.defaultModel),
    },
    minimax: {
      configured: minimax.configured,
      baseUrl: metadataString(minimax.baseUrl),
      asrProvider: metadataTrack(minimax.asrProvider, MINIMAX_ASR_TRACK_OPTIONS),
      ttsProvider: metadataTrack(minimax.ttsProvider, MINIMAX_TTS_TRACK_OPTIONS),
      mediaEditProvider: metadataTrack(
        minimax.mediaEditProvider,
        MINIMAX_MEDIA_EDIT_TRACK_OPTIONS,
      ),
    },
  };
}

function normalizeSaveOutcome(
  response: unknown,
  secrets: readonly string[],
): CredentialSaveOutcome | null {
  if (!isPlainObject(response) || response.ok !== true) return null;
  const persistent =
    typeof response.persistent === "boolean" ? response.persistent : null;
  const restartRequired = response.restartRequired === true;
  const notice =
    typeof response.notice === "string" ? redact(response.notice.trim(), secrets) : "";
  return { persistent, restartRequired, notice };
}

interface InvokeOptions<T> {
  readonly methodName: keyof DesktopCredentialBroker;
  readonly argument?: unknown;
  readonly secrets: readonly string[];
  readonly normalize: (response: unknown) => T | null;
}

async function invoke<T>(options: InvokeOptions<T>): Promise<CredentialBridgeResult<T>> {
  const broker = desktopCredentialBroker();
  if (broker === null) return { available: false };
  const method = methodOf(broker, options.methodName);
  // 桥在、但这一格没暴露 ⇒ 对本操作等价于“不可用”，不假装成功。
  if (method === null) return { available: false };

  let response: unknown;
  try {
    response = await method(options.argument);
  } catch (error) {
    return thrownResult(error);
  }

  const failure = failureFromResponse(response, options.secrets);
  if (failure !== null) return failure;

  const value = options.normalize(response);
  if (value === null) return malformedResult(options.secrets);
  return { available: true, ok: true, value };
}

/** 读两类凭据状态：configured ＋ 非密钥元数据；不回 key/尾号。 */
export async function readCredentialStatus(): Promise<
  CredentialBridgeResult<CredentialBridgeStatus>
> {
  return invoke<CredentialBridgeStatus>({
    methodName: "status",
    secrets: [],
    normalize: normalizeStatus,
  });
}

/** 保存一条凭据。载荷不经改写交给主进程；错误文案过密钥擦除。 */
export async function saveCredential(
  payload: CredentialSavePayload,
): Promise<CredentialBridgeResult<CredentialSaveOutcome>> {
  return invoke<CredentialSaveOutcome>({
    methodName: "save",
    argument: payload,
    secrets: payloadSecrets(payload),
    // 失败体已由 `failureFromResponse` 接管；这里只认成功体。
    normalize: (response) => normalizeSaveOutcome(response, payloadSecrets(payload)),
  });
}

/** 清除一条凭据（target 白名单由主进程裁决）。 */
export async function clearCredential(
  target: CredentialTarget,
): Promise<CredentialBridgeResult<CredentialSaveOutcome>> {
  return invoke<CredentialSaveOutcome>({
    methodName: "clear",
    argument: target,
    secrets: [],
    normalize: (response) => normalizeSaveOutcome(response, []),
  });
}
