/** E 语音族客户端（B12 · 四条口）—— 形制照 `archive/archiveApi.ts`／
 * `versions/textVersionsApi.ts`（带基址的具名构造器 ＋ `doFetch(构造器(...), { method })`；
 * 契约对账的形状 C）。
 *
 * ## 两条全局口径
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}` ⇒ `VoiceApiError(status, code?, message?)`。
 *
 * ## 体（**逐键对后端 DTO**，不给的键不发；DTO 出处＝`src/server/routers/voice_isolation.py`，
 * 下称「同件」——一律「路径＋符号名」为主键，见 `CLAUDE.md` 第 5.1 节）
 *
 * - 克隆八键（同件 `VOICE_CLONE_FIELDS` 白名单）：`audio_path` 必发；四个可选字符串**空/空白不发**——
 *   ★ k5 更正（规矩 #35 划掉不删）：理由原写
 *   ~~「服务端 `@IsOptional` 只跳 `null`／`undefined`，空串会踩 `isNotEmpty` 那族」~~**不确**：
 *   实读同件 `_extract_voice_clone_request`，四个可选字符串只过 `_check_string`
 *   （只判"是不是字符串"）、**没有 `@IsNotEmpty`** ⇒ 真发空串服务端**不会**拒；
 *   改按**缺省语义**记：可选键不给就不发（少发键＝少一种漂；`demo_text=""` 也因 JS 真值语义
 *   不触发同件 `voice_clone_route` 里那条配对闸（`DEMO_MODEL_REQUIRED_MESSAGE`））。
 *   **前端行为零改动**；
 *   三个布尔**只有真给了才发**（`false` 是**有效值**，必须发）。
 * - 设计两键（同件 `VOICE_DESIGN_FIELDS` 白名单三键里的前两键）：`prompt`／`preview_text` 都必发（面板层先拦空）。
 * - 隔离两键（同件 `VOICE_ISOLATION_FIELDS` 白名单四键里的前两键）：`filename` 由 `isolatedFilename()` 派生。
 *
 * ## 一份防御（外部输入）
 *
 * `GET /voices` 的回体是**另一个进程给的**（云网关／本地 worker）⇒ 逐条清洗：
 * 不是对象的行丢掉、`voice_id` 缺／非串的行丢掉、`name` 缺／非串回落 `voice_id`。
 * 回体整体不是数组 ⇒ 空数组（列表空态照常上屏，不把面板炸掉）。
 */

import {
  VOICE_AIGC_WATERMARK_KEY,
  VOICE_AUDIO_PATH_KEY,
  VOICE_DEMO_MODEL_KEY,
  VOICE_DEMO_TEXT_KEY,
  VOICE_FILENAME_KEY,
  VOICE_NEED_NOISE_REDUCTION_KEY,
  VOICE_NEED_VOLUME_NORMALIZATION_KEY,
  VOICE_PREVIEW_TEXT_KEY,
  VOICE_PROMPT_AUDIO_PATH_KEY,
  VOICE_PROMPT_KEY,
  VOICE_PROMPT_TEXT_KEY,
  isolatedFilename,
  voiceClonePath,
  voiceDesignPath,
  voiceIsolationPath,
  voicesPath,
  type VoiceCloneResult,
  type VoiceDesignResult,
  type VoiceInfo,
  type VoiceIsolationResult,
} from "./voiceConstants";

export type {
  VoiceCloneResult,
  VoiceDesignResult,
  VoiceInfo,
  VoiceIsolationResult,
} from "./voiceConstants";

export class VoiceApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "VoiceApiError";
    this.status = status;
    this.code = code;
  }
}

export interface VoiceClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface VoiceCloneParams {
  /** 克隆来源音频（工作区相对路径；必填）。 */
  audioPath: string;
  /** 提示音频（与 `promptText` 成对才被服务端使用——同件 `voice_clone_route` 的成对判定 `if body["prompt_audio_path"] and body["prompt_text"]`）。 */
  promptAudioPath?: string;
  promptText?: string;
  /** 试听文本（给了它服务端要求 `demoModel`——配对闸在同件 `voice_clone_route`
   * （`DEMO_MODEL_REQUIRED_MESSAGE`）；本面板把那一格交由服务端回报）。 */
  demoText?: string;
  demoModel?: string;
  needNoiseReduction?: boolean;
  needVolumeNormalization?: boolean;
  aigcWatermark?: boolean;
}

export interface VoiceDesignParams {
  prompt: string;
  previewText: string;
}

export interface VoiceIsolateParams {
  /** 待分离音频（工作区相对路径；必填）。 */
  audioPath: string;
}

export interface VoiceClient {
  /** `GET /api/speech/voices`——回裸数组（清洗后）。 */
  listVoices(): Promise<VoiceInfo[]>;
  /** `POST /api/speech/voice_clone`——201；本地轨会 501 响亮拒。 */
  cloneVoice(params: VoiceCloneParams): Promise<VoiceCloneResult>;
  /** `POST /api/speech/voice_design`——201；本地轨会 501 响亮拒。 */
  designVoice(params: VoiceDesignParams): Promise<VoiceDesignResult>;
  /** `POST /api/speech/voice_isolation`——201 `{ok, path}`。 */
  isolateVoice(params: VoiceIsolateParams): Promise<VoiceIsolationResult>;
}

const readJsonBody = async (response: Response): Promise<unknown> => {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
};

function asRecord(payload: unknown): Record<string, unknown> {
  return typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
}

function readFailure(status: number, payload: unknown): VoiceApiError {
  const record = asRecord(payload);
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : typeof record.error === "string"
        ? record.error
        : `voice request failed with HTTP ${status}`;
  return new VoiceApiError(status, code, message);
}

/** 「给了才发」的判据：undefined／空串／纯空白都不发——按**可选键的缺省语义**（少发键＝少一种漂；
 * k5 更正：原注释写「服务端对空串会踩 isNotEmpty 那族」不确——那四个可选字符串只过 `IsString`）。 */
function optionalText(value: string | undefined): string | undefined {
  if (value === undefined) return undefined;
  const trimmed = value.trim();
  return trimmed === "" ? undefined : trimmed;
}

/** 音色条目清洗（见模块头「一份防御」）。 */
function normalizeVoice(row: unknown): VoiceInfo | null {
  const record = asRecord(row);
  const voiceId = record.voice_id;
  if (typeof voiceId !== "string" || voiceId === "") return null;
  const name = record.name;
  const voice: VoiceInfo = {
    voice_id: voiceId,
    name: typeof name === "string" && name !== "" ? name : voiceId,
  };
  for (const key of ["language", "gender", "age", "accent", "description", "sample_audio"] as const) {
    const value = record[key];
    if (typeof value === "string" && value !== "") voice[key] = value;
  }
  return voice;
}

/** 201 回体里 `voice_id` 缺席 ⇒ 报错（不静默给空 id）。 */
function readRequiredVoiceId(status: number, payload: unknown, context: string): string {
  const record = asRecord(payload);
  const voiceId = record.voice_id;
  if (typeof voiceId !== "string" || voiceId === "") {
    throw new VoiceApiError(status, undefined, `${context} response missing voice_id`);
  }
  return voiceId;
}

/** `voice_design` 回体 `trial_audio_url` 缺席 ⇒ 报错（同上一条防御）。 */
function readRequiredString(
  status: number,
  payload: unknown,
  key: string,
  context: string,
): string {
  const record = asRecord(payload);
  const value = record[key];
  if (typeof value !== "string" || value === "") {
    throw new VoiceApiError(status, undefined, `${context} response missing ${key}`);
  }
  return value;
}

export function createVoiceClient(options: VoiceClientOptions): VoiceClient {
  // Why 构造期校验：baseUrl 缺失时每个方法都会拼出坏 URL，fetch 的报错会把排障引向网络。
  if (!options.baseUrl) {
    throw new Error("VoiceClient: baseUrl is required");
  }
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  const call = async <T>(run: () => Promise<Response>, handle: (payload: unknown) => T): Promise<T> => {
    let response: Response;
    try {
      response = await run();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new VoiceApiError(0, undefined, `voice request failed: ${message}`);
    }
    const payload = await readJsonBody(response);
    if (!response.ok) {
      throw readFailure(response.status, payload);
    }
    return handle(payload);
  };

  return {
    listVoices() {
      return call(
        () => doFetch(voicesPath(options.baseUrl), { method: "GET" }),
        (payload) => {
          if (!Array.isArray(payload)) return [];
          const voices: VoiceInfo[] = [];
          for (const row of payload) {
            const voice = normalizeVoice(row);
            if (voice !== null) voices.push(voice);
          }
          return voices;
        },
      );
    },

    cloneVoice(params) {
      const body: Record<string, unknown> = { [VOICE_AUDIO_PATH_KEY]: params.audioPath.trim() };
      const pairs: readonly [string, string | undefined][] = [
        [VOICE_PROMPT_AUDIO_PATH_KEY, params.promptAudioPath],
        [VOICE_PROMPT_TEXT_KEY, params.promptText],
        [VOICE_DEMO_TEXT_KEY, params.demoText],
        [VOICE_DEMO_MODEL_KEY, params.demoModel],
      ];
      for (const [key, value] of pairs) {
        const trimmed = optionalText(value);
        if (trimmed !== undefined) body[key] = trimmed;
      }
      const flags: readonly [string, boolean | undefined][] = [
        [VOICE_NEED_NOISE_REDUCTION_KEY, params.needNoiseReduction],
        [VOICE_NEED_VOLUME_NORMALIZATION_KEY, params.needVolumeNormalization],
        [VOICE_AIGC_WATERMARK_KEY, params.aigcWatermark],
      ];
      for (const [key, value] of flags) {
        if (typeof value === "boolean") body[key] = value;
      }
      return call(
        () =>
          doFetch(voiceClonePath(options.baseUrl), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          }),
        (payload) => {
          const record = asRecord(payload);
          const result: VoiceCloneResult = {
            voice_id: readRequiredVoiceId(201, payload, "voice clone"),
          };
          if (typeof record.demo_audio === "string" && record.demo_audio !== "") {
            result.demo_audio = record.demo_audio;
          }
          if (record.input_sensitive_type !== undefined && record.input_sensitive_type !== null) {
            result.input_sensitive_type = record.input_sensitive_type;
          }
          return result;
        },
      );
    },

    designVoice(params) {
      const body: Record<string, unknown> = {
        [VOICE_PROMPT_KEY]: params.prompt.trim(),
        [VOICE_PREVIEW_TEXT_KEY]: params.previewText.trim(),
      };
      return call(
        () =>
          doFetch(voiceDesignPath(options.baseUrl), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          }),
        (payload) => ({
          voice_id: readRequiredVoiceId(201, payload, "voice design"),
          trial_audio_url: readRequiredString(201, payload, "trial_audio_url", "voice design"),
        }),
      );
    },

    isolateVoice(params) {
      const body: Record<string, unknown> = {
        [VOICE_AUDIO_PATH_KEY]: params.audioPath.trim(),
        [VOICE_FILENAME_KEY]: isolatedFilename(params.audioPath.trim()),
      };
      return call(
        () =>
          doFetch(voiceIsolationPath(options.baseUrl), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          }),
        (payload) => {
          const record = asRecord(payload);
          const path = record.path;
          if (typeof path !== "string") {
            throw new VoiceApiError(201, undefined, "voice isolation response missing path");
          }
          return { ok: record.ok === true, path };
        },
      );
    },
  };
}
