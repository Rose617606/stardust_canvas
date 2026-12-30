/** 语音模型注册表的传输面 —— `GET /api/models/speech`。
 *
 * 后端：`src/server/routers/model_catalog.py` 的 `speech_models_route`，体是
 * `SPEECH_MODELS`（`derived_audio_entries`）**裸数组**；每条的 `params` 逐模型声明
 * `voice_id`（select）/`speed`（slider）/`emotion`（select, optional）/`volume`（slider）
 * ——前端**照注册表画**，不手写第二份档位。
 *
 * 本文件只做「拉 + 形状闸」：缺 id/params 的条目整条丢掉（不拿半条去画控件）。
 *
 * ★ 路径常量**不再本地声明**——复用
 * `modelCatalog/modelCatalogConstants.ts` 的 `SPEECH_MODELS_API_PATH`
 *（新建本文件时曾重复声明了一份，契约账本按多重集咬住；DRY）。
 */

import { SPEECH_MODELS_API_PATH } from "../modelCatalog/modelCatalogConstants";

export { SPEECH_MODELS_API_PATH };

export interface SpeechParamSpec {
  readonly type: string;
  readonly label?: string;
  readonly options?: readonly string[];
  readonly min?: number;
  readonly max?: number;
  readonly step?: number;
  readonly marks?: readonly string[];
  readonly default?: string;
  readonly optional?: boolean;
}

export interface SpeechModelEntry {
  readonly id: string;
  readonly name: string;
  readonly backend?: string;
  readonly modelName?: string;
  readonly params: Readonly<Record<string, SpeechParamSpec>>;
}

export interface SpeechModelsClient {
  listSpeechModels(): Promise<SpeechModelEntry[]>;
}

export interface SpeechModelsClientOptions {
  baseUrl: string;
  fetchImpl?: typeof fetch;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readParamSpec(value: unknown): SpeechParamSpec | null {
  if (!isRecord(value)) return null;
  const type = typeof value.type === "string" ? value.type : "";
  if (type === "") return null;
  const options = Array.isArray(value.options)
    ? value.options.filter((option): option is string => typeof option === "string")
    : undefined;
  return {
    type,
    label: typeof value.label === "string" ? value.label : undefined,
    options,
    min: typeof value.min === "number" ? value.min : undefined,
    max: typeof value.max === "number" ? value.max : undefined,
    step: typeof value.step === "number" ? value.step : undefined,
    marks: Array.isArray(value.marks)
      ? value.marks.filter((mark): mark is string => typeof mark === "string")
      : undefined,
    default: typeof value.default === "string" ? value.default : undefined,
    optional: value.optional === true,
  };
}

/** 注册表回体 → 客户端形状（坏条目整条丢；不做半个模型）。 */
export function readSpeechModels(payload: unknown): SpeechModelEntry[] {
  const rows = Array.isArray(payload)
    ? payload
    : isRecord(payload) && Array.isArray(payload.models)
      ? payload.models
      : [];
  const models: SpeechModelEntry[] = [];
  for (const row of rows) {
    if (!isRecord(row)) continue;
    const id = typeof row.id === "string" ? row.id : "";
    const name = typeof row.name === "string" ? row.name : id;
    if (id === "" || !isRecord(row.params)) continue;
    const params: Record<string, SpeechParamSpec> = {};
    for (const [key, spec] of Object.entries(row.params)) {
      const parsed = readParamSpec(spec);
      if (parsed !== null) params[key] = parsed;
    }
    models.push({
      id,
      name,
      backend: typeof row.backend === "string" ? row.backend : undefined,
      modelName: typeof row.model_name === "string" ? row.model_name : undefined,
      params,
    });
  }
  return models;
}

export function createSpeechModelsClient(options: SpeechModelsClientOptions): SpeechModelsClient {
  if (!options.baseUrl) {
    throw new Error("createSpeechModelsClient: baseUrl is required");
  }
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));
  return {
    async listSpeechModels(): Promise<SpeechModelEntry[]> {
      let response: Response;
      try {
        response = await fetchImpl(`${options.baseUrl}${SPEECH_MODELS_API_PATH}`, {
          method: "GET",
        });
      } catch (error) {
        throw new Error(
          `speech models request failed: ${error instanceof Error ? error.message : String(error)}`,
        );
      }
      if (!response.ok) {
        // 非 2xx 一律 `{code,message}`（本仓错误体契约）；读不出就给状态码。
        let message = `speech models failed with status ${response.status}`;
        try {
          const body: unknown = await response.json();
          if (isRecord(body) && typeof body.message === "string" && body.message !== "") {
            message = body.message;
          }
        } catch {
          // 体不可解析：保留状态码那句。
        }
        throw new Error(message);
      }
      try {
        return readSpeechModels(await response.json());
      } catch {
        throw new Error("speech models response is not valid JSON");
      }
    },
  };
}

/** 注册表参数键 → 生成体键（后端 `_build_tts_request` 读的键）。
 *
 * ★ 唯一的改名是 `volume → vol`：注册表写 `volume`（`model_registries.SPEECH_MODELS`），
 * 而路由解析与云轨体都用 `vol`（`generation.py` 的 `_speech_number_param(params,"vol")`、
 * `canvas/tts_cloud.py` 的 `payload["vol"]`）。其余同名。
 * `sample_rate` 后端**不消费**（`_build_tts_request` 不读）⇒ 不画、不提交。
 */
export const SPEECH_PARAM_WIRE_KEYS: Readonly<Record<string, string>> = {
  voice_id: "voice_id",
  speed: "speed",
  emotion: "emotion",
  volume: "vol",
  pitch: "pitch",
};

/** 这个模型能画、也能提交的参数键（按注册表声明 − 后端不消费的键）。 */
export function supportedSpeechParamKeys(model: SpeechModelEntry | null): string[] {
  if (model === null) return [];
  return Object.keys(model.params).filter(
    (key) => SPEECH_PARAM_WIRE_KEYS[key] !== undefined && model.params[key] !== undefined,
  );
}

/** 当前模型支持、且用户给过的值 → 生成体 `params`（键名按 `SPEECH_PARAM_WIRE_KEYS`）。 */
export function buildSpeechWireParams(
  model: SpeechModelEntry | null,
  values: Readonly<Record<string, string>>,
): Record<string, string> {
  if (model === null) return {};
  const wire: Record<string, string> = {};
  for (const key of supportedSpeechParamKeys(model)) {
    const value = values[key];
    if (typeof value !== "string" || value === "") continue;
    wire[SPEECH_PARAM_WIRE_KEYS[key]] = value;
  }
  return wire;
}
