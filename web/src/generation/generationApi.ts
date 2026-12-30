/** `/api/generate/*` 六条口的传输面（B1 底座）。
 *
 * | 这一条 | 路由 | 出网 |
 * |---|---|---|
 * | 图片·同步口 | `POST /api/generate/image`（201） | `{ok, nodeId, executionId, plan}` |
 * | 图片·提交口 | `POST /api/generate/image/submit`（201） | `{ok, task_id, status, media_type}` |
 * | 视频·同步口 | `POST /api/generate/video`（201） | 同图片·同步口 |
 * | 视频·提交口 | `POST /api/generate/video/submit`（201） | 同图片·提交口 |
 * | 语音·同步口 | `POST /api/generate/speech`（201） | `{ok, path, duration, subtitle_path?}` |
 * | 语音·提交口 | `POST /api/generate/speech/submit`（201） | 同图片·提交口 |
 *
 * 后端：`src/server/routers/generation.py`（E-16／E-17／E-21／E-22／E-⑨／E-① 六件）。
 *
 * ## 三条"为什么不那样写"
 *
 * 1. **体就是 DTO 的形状（蛇形键），本层不改名**。这六条口的体用蛇形键
 *    （`backend` / `model_id` / `source_node_id` / `replace_node_id` / `filename`…），
 *    与 MCP 客户端 `client.submit_image(body)`、路由侧的 `_build_submit_payload`
 *    同一个词汇表。在这一层"翻译"成驼峰，就会多出一份**只在浏览器里存在**的
 *    名字表，而它对不上任何后端坐标。
 * 2. **六个方法各自一个直发点（不抽成一个"万能 post"）**：本仓的客户端模块形制就是
 *    这样（`generationTaskApi` 两条口、`groupExecutionApi` 一条口，都是"每个端点一个
 *    直发点 ＋ 共用的读体助手"），而契约对账（`tests/contract/test_frontend_backend_routes.py`）
 *    正是按"每个直发点”来认前端声明的——抽掉直发点，这六条就从绳子上掉下去。
 *    共用的是**读体那一段**（`readFailure` / `readJson` / 三个形状闸）。
 * 3. **体按键逐一对 DTO 白名单，多一个都不发**（含提交口与同步口）：那几条 DTO 挂在
 *    全局 `forbidNonWhitelisted` 上，多一个键不是"被忽略"，是
 *    400 `property x should not exist`。同步口的十二格（本仓
 *    `dto_whitelist.py` 的 `DTO_ROUTE_GENERATE_VIDEO`）里**没有 `position`**——B1 曾多发过它，
 *    逐项对照复核运行抓到必 400，已删（改名后一律走 `WIRE_ALLOWED_KEYS`，见它的 Why）。
 *
 * ## 错误面
 *
 * 非 2xx 一律 `{code, message}`（`src/server/http_errors.py`）；**提交口那两条还会**
 * 在 4xx/409 里回 `{ok:false, error, error_code}`（`BATCH_NOT_SUPPORTED_USE_SYNC`
 * 409、`UNKNOWN_BACKEND` 400）；★ **语音同步口的"未知 backend"是 201 里包着 `ok:false`**
 * （失败被包在 201 的体里，`src/server/routers/generation.py` 的 `_sync_unknown_backend_body`）——形状闸按失败抛，不拿它当成功。
 * 网络层失败 status 0。
 */

import { createContext, useContext, useMemo } from "react";
import { resolveGatewayBaseUrl, SESSION_ID_HEADER } from "../canvas/constants";
import { canvasSessionId } from "../nodes/groupExecutionApi";

// ── 提交口幂等（P-473：超时重试 ⇒ 重复产出）──────────────────────────────
//
// 现场：一次生成周期里第一次提交服务端已产出，客户端等超时没收到结果，拿同一份
// 体又发了一次 ⇒ 第二份产物。后端**图片/视频两条**提交口按 `Idempotency-Key` 去重
// （`src/server/routers/submit_idempotency.py` 模块头「范围边界」），所以**重试必须
// 复用同一个键**：
//
// - 键由**本次「发起生成」**现发一枚（`mintSubmitRequestId`），同一周期的重试复用；
// - 重试只发生在**提交即回**的那两条口上（`submitImage` / `submitVideo`），最多 1 次；
// - 可重试面：传输层失败/超时（status 0）与 408/425/429/500/503/504——4xx 与 409
//   直接上抛（409 `IDEMPOTENCY_CONFLICT` 是"同一个键被换了一份载荷"，重发只会再冲突一次）；
// - **502 不补发**：后端把"已发出但拿不回 task id"（submitted-transport-failed /
//   上游 5xx）折 502 ＋ `retryable:false`（`workflow_run.py` 的失败表 / 提交口同一张
//   表）——那一格**可能已经发出**，补发就是第二份产物；
// - **请求体一个字节不换**：同键不同载荷会被后端判 409。
//
// **语音提交口（`submitSpeech`）不纳入幂等**：后端语音提交口不读 `Idempotency-Key`
// （每条新任务自带 uuid4），补发会起第二份 TTS ⇒ 保持原来的**单发**行为（不带键、
// 不重试）。**同步生成口**（`generateImage` / `generateVideo`）同理：每次建一张新卡，
// 后端没有幂等面，重发就是真生成两份。
export const IDEMPOTENCY_KEY_HEADER = "Idempotency-Key";

/** 提交口的单发超时（毫秒）。提交即回 ⇒ 30s 足够；与 MCP 客户端的单请求超时同档。 */
export const GENERATE_SUBMIT_TIMEOUT_MS = 30_000;

/** 提交口最多自动补发几次（同键同体）。 */
export const GENERATE_SUBMIT_MAX_RETRIES = 1;

/** 值得补发的 HTTP 状态（瞬态/上游忙）；4xx、409、**502** 不在内。
 *
 * ★ 502 的排除不是"上游不忙"，是**语义**：后端对 `submitted-transport-failed` /
 * 上游 5xx 折 502 ＋ `retryable:false`——那一格是"可能已经发出、但没拿回 task id"，
 * 补发会变成第二发真任务（P-473 的成因之一）。503/504 是"没接住/网关超时"，
 * 同键补发安全（后端幂等台账兜得住）。 */
const RETRYABLE_SUBMIT_STATUSES: ReadonlySet<number> = new Set([
  408, 425, 429, 500, 503, 504,
]);

/** 一次「用户发起生成」的请求身份（同周期重试复用）。 */
export interface GenerateSubmitOptions {
  /** 同一次生成周期的重试必须传回**同一个** id；缺省每次调用现发一枚。 */
  requestId?: string;
}

/** 现发一枚请求 id（UUID；老环境退化成时间戳＋随机段）。 */
function mintSubmitRequestId(): string {
  const cryptoApi = globalThis.crypto;
  if (cryptoApi !== undefined && typeof cryptoApi.randomUUID === "function") {
    return `gen-${cryptoApi.randomUUID()}`;
  }
  return `gen-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

// ── 六条路径（**只许待在这里**：#67②——组件里写死会被契约对账抓红）──────────

export const GENERATE_IMAGE_API_PATH = "/api/generate/image";
export const GENERATE_IMAGE_SUBMIT_API_PATH = "/api/generate/image/submit";
export const GENERATE_VIDEO_API_PATH = "/api/generate/video";
export const GENERATE_VIDEO_SUBMIT_API_PATH = "/api/generate/video/submit";
export const GENERATE_SPEECH_API_PATH = "/api/generate/speech";
export const GENERATE_SPEECH_SUBMIT_API_PATH = "/api/generate/speech/submit";

/** 环境变量缺省时的网关基址（与 `groupExecutionApi` / `textContentApi` 同一条口径）。 */
export const DEFAULT_GENERATION_BASE_URL = resolveGatewayBaseUrl();

/** 生成口失败。带 HTTP 状态码与后端业务码（`{code, message}` 或 `{ok:false, error, error_code}`）。 */
export class GenerateApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "GenerateApiError";
    this.status = status;
    this.code = code;
  }
}

// ── 体（键＝DTO 键，见模块头第 1 条）────────────────────────────────────

export interface GenerateImageVideoBody {
  backend: string;
  /** ⚠️ 本仓链里它是**工作流 id**（`src/engines/comfyui_engine.py` 的 `ComfyUIGenerateEngine.generate_image`），不是云模型名。 */
  model_id: string;
  /** 图片那条必填非空；视频那条可空（空＝这一格不发）。 */
  prompt?: string;
  params?: Record<string, unknown>;
  filename: string;
  /** 卡上那两格：目标就是它自己。本仓后端收下不消费（E 族已记录）。 */
  source_node_id?: string;
  replace_node_id?: string;
  /** 参考图（工作区相对 POSIX 路径，**不是** `mediaUrl()`／`/files/…`／http URL——
   * 后端把后三种按"非工作区文件"跳过，等于没带）。
   *
   * 两条同步/提交口 DTO 都认它（图片十二格；视频十五格），
   * 落点＝卡的 `referenceImageIds`，执行器再转回路径写进引擎载荷。
   * 提交体的键（图片）是 `image_paths`；
   * 本仓**为空则整键缺席**（后端把空表当没带，见 `cardGeneration.ts`）。
   */
  image_paths?: string[];
  /** 参考视频（工作区相对 POSIX 路径，口径同 `image_paths`）。
   *
   * 视频口十五格认它；落点＝卡的 `referenceVideoIds`，
   * 执行器再转回路径写进引擎载荷（`group_execution.py` 的 `payload["video_paths"]`）。
   * 路径来源＝`cardReferences.resolveReferenceVideos`。
   * 本仓**为空则整键缺席**（后端把空表当没带）。
   */
  video_paths?: string[];
  /** 参考音频（工作区相对 POSIX 路径，口径同 `image_paths`）。
   *
   * 视频口十五格认它；落点＝卡的 `referenceAudioIds`，
   * 执行器再转回路径写进引擎载荷（`group_execution.py` 的 `payload["audio_paths"]`）。
   * 路径来源＝`cardReferences.resolveReferenceAudios`。
   * 本仓**为空则整键缺席**（后端把空表当没带）。
   *
   * ★ **只能走同步口**：异步 `/api/generate/video/submit` 对任何 `audio_paths`
   * 一律 400 `INVALID_AUDIO_PATH`（`generation.py` 的 `_video_submit_refusal`）。
   */
  audio_paths?: string[];
  /** 参考文本（工作区相对 POSIX 路径，口径同 `image_paths`）。
   *
   * 图片/视频两条同步口 DTO 都认它（图片十二格；视频十五格
   *）；落点＝卡的 `referenceTextIds`，执行器读文件内容拼进 prompt，
   * **不把该键传给引擎**（引擎只放行图/视频/音频三个参考桶）。
   * 路径来源＝`cardReferences.resolveReferenceTexts`。
   */
  text_paths?: string[];
}

export interface GenerateSpeechBody {
  backend: string;
  prompt: string;
  params?: Record<string, unknown>;
  filename: string;
  /** 语音模型 id（注册表 `SPEECH_MODELS` 的 `id`；`generation.py` 的 `_build_tts_request`
   *  在 `params.model_name` 缺席时读这一格，再缺省 `DEFAULT_SPEECH_MODEL`）。
   *  ★ 与媒体卡的 `model_id`（工作流 id）同名但**不是同一物种**——
   *  语音口把这一格当 TTS 模型名读；音频卡另存 `data.speech_model_id`，不混用。 */
  model_id?: string;
  source_node_id?: string;
  replace_node_id?: string;
}

/** 同步口回执（图片/视频共用）：建了一张卡并把它起跑。 */
export interface GenerateSyncResult {
  ok: true;
  nodeId: string;
  executionId: string;
  plan: Record<string, unknown>;
}

/** 提交口回执：`task_id` 就是账本那条的 taskId（可喂 A4 查询口）。 */
export interface GenerateSubmitResult {
  ok: true;
  task_id: string;
  status: string;
  media_type: string;
}

/** 语音同步口回执：产物已落盘（并已入册回画布）。 */
export interface GenerateSpeechResult {
  ok: true;
  path: string;
  duration: number;
  subtitle_path?: string;
}

export interface GenerationClient {
  generateImage(body: GenerateImageVideoBody): Promise<GenerateSyncResult>;
  submitImage(
    body: GenerateImageVideoBody,
    options?: GenerateSubmitOptions,
  ): Promise<GenerateSubmitResult>;
  generateVideo(body: GenerateImageVideoBody): Promise<GenerateSyncResult>;
  submitVideo(
    body: GenerateImageVideoBody,
    options?: GenerateSubmitOptions,
  ): Promise<GenerateSubmitResult>;
  generateSpeech(body: GenerateSpeechBody): Promise<GenerateSpeechResult>;
  /** 语音提交口保持**单发**：后端不读 `Idempotency-Key`（见模块头），不带键、不补发。 */
  submitSpeech(body: GenerateSpeechBody): Promise<GenerateSubmitResult>;
}

export interface GenerationClientOptions {
  baseUrl: string;
  /** `x-session-id` 的值；缺省按标签页取（`canvasSessionId`）。 */
  sessionId?: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
  /** 提交口单发超时（毫秒）；缺省 `GENERATE_SUBMIT_TIMEOUT_MS`。非法值按缺省处置。 */
  submitTimeoutMs?: number;
}

// ── 体那一格：只带 DTO 认的键（多一个键 = 400 `property x should not exist`）──

//: 六条口共用的体键白名单——**逐键对过 DTO**（的十二格与本仓
//: `dto_whitelist.py` 的 `DTO_ROUTE_GENERATE_VIDEO`；语音那条的十二格见 `src/server/routers/generation.py` 的 `SPEECH_DTO_FIELDS`），
//: 一个自加的键都不带。⚑ 早先表里多一个 `position`（同步口 DTO
//: 没有它），运行必 400——见模块头第 3 条。
//:
//: ★ `image_paths`（B 第三层）：图片/视频四条口的 DTO 都认它
//:，所以它进白名单。语音口用的是同一张共用表
//: ⇒ 它"允许"发这个键，但 `GenerateSpeechBody` **类型不给**、生产代码不会带；
//: 这是一条记录过的形状差异，不是"语音口能收参考图"。
//: ★ `text_paths`（跨类型传参）：图片十二格／视频十五格都认它
//:。它**不进引擎**——执行器读文件内容、
//: 拼进 prompt 后把这个键留在执行器里（`comfyui_engine.py` 的 `_reference_params`
//: 只放行图/视频/音频）。之前"故意不进"的口径作废：那是执行器还没接通时的死端。
//: ★ `video_paths`（跨类型传参）：视频口十五格认它
//: （本仓视频口白名单在 `dto_whitelist.py`）。**不放行就会被
//: `pickWireBody` 静默剥掉**——那正是"接线了、没通电"的形状。图片口十二格
//: 不收它（`GenerateImageDto` 没有这一格），但 `GenerateImageVideoBody` 是两条口
//: 共用的类型：生产代码只在视频卡上带它，图片卡由 `resolveCardGeneration` 拦住。
//: ★ `audio_paths`（跨类型传参）：视频口十五格认它，理由同
//: `video_paths`；图片口十二格不收它（`tests/server/test_generate_routes.py` 有现真值）。
//: 语音口用同一张共用表 ⇒ "允许"发这个键，但 `GenerateSpeechBody` 类型不给、
//: 生产代码不会带（与 `image_paths` 同一条记录过的形状差异）。
const WIRE_ALLOWED_KEYS = [
  "backend",
  "model_id",
  "prompt",
  "params",
  "filename",
  "source_node_id",
  "replace_node_id",
  "image_paths",
  "video_paths",
  "audio_paths",
  "text_paths",
] as const;

/**
 * 按白名单收键（`undefined` / `null` / 空串**不进体**）。
 *
 * Why 空串也不进：视频那条 `prompt` 的语义是 `prompt || void 0`（空串省略，
 * `group_execution.py` 的 `_run_generator_inner` docstring），而提交口那一侧 `_build_submit_payload` 同样按 JS 真值办
 * （`src/server/routers/generation.py` 的 `_build_submit_payload`）——这一层先把空串落了，载荷两边才同形。
 * Why 白名单：那六条 DTO 挂在全局 `forbidNonWhitelisted` 上，
 * 多一个键不是"被忽略"，是 400 `property x should not exist`（本仓运行过）。
 */
function pickWireBody(
  body: Record<string, unknown>,
  allowed: readonly string[],
): Record<string, unknown> {
  const picked: Record<string, unknown> = {};
  for (const key of allowed) {
    const value = body[key];
    if (value === undefined || value === null || value === "") continue;
    if (key === "params") {
      // 参数表只在"非空对象"时带（空表＝没有参数，带上去只是噪声；数组不是表）。
      if (typeof value !== "object" || Array.isArray(value)) continue;
      if (Object.keys(value as Record<string, unknown>).length === 0) continue;
    }
    picked[key] = value;
  }
  return picked;
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value !== "";
}

function guardImageVideo(body: GenerateImageVideoBody, what: string, promptRequired: boolean): void {
  if (!isNonEmptyString(body.backend)) {
    throw new GenerateApiError(0, undefined, `${what}：backend 必须是非空字符串`);
  }
  if (!isNonEmptyString(body.model_id)) {
    throw new GenerateApiError(0, undefined, `${what}：model_id 必须是非空字符串`);
  }
  if (promptRequired && !isNonEmptyString(body.prompt)) {
    throw new GenerateApiError(0, undefined, `${what}：prompt 必须是非空字符串`);
  }
  if (!isNonEmptyString(body.filename)) {
    throw new GenerateApiError(0, undefined, `${what}：filename 必须是非空字符串`);
  }
}

function guardSpeech(body: GenerateSpeechBody, what: string): void {
  if (!isNonEmptyString(body.backend)) {
    throw new GenerateApiError(0, undefined, `${what}：backend 必须是非空字符串`);
  }
  if (!isNonEmptyString(body.prompt)) {
    throw new GenerateApiError(0, undefined, `${what}：prompt 必须是非空字符串`);
  }
  if (!isNonEmptyString(body.filename)) {
    throw new GenerateApiError(0, undefined, `${what}：filename 必须是非空字符串`);
  }
}

export function createGenerationClient(options: GenerationClientOptions): GenerationClient {
  // Why 构造期校验：baseUrl 缺失时拼出坏 URL，fetch 的报错会把排障引向网络而不是配置
  //（与 `createGenerationTaskClient` / `createExecuteGroupClient` 同一条防御）。
  if (!options.baseUrl) {
    throw new Error("createGenerationClient: baseUrl is required");
  }
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));
  const sessionId = options.sessionId ?? canvasSessionId();
  const submitTimeoutMs =
    typeof options.submitTimeoutMs === "number" &&
    Number.isFinite(options.submitTimeoutMs) &&
    options.submitTimeoutMs > 0
      ? options.submitTimeoutMs
      : GENERATE_SUBMIT_TIMEOUT_MS;

  // 每个端点一个**直发点**（见模块头第 2 条：契约对账按直发点认声明）——共用的只有
  // "网络层失败折 status 0"这一跳。
  async function send(what: string, doFetch: () => Promise<Response>): Promise<Response> {
    try {
      return await doFetch();
    } catch (error) {
      // 已折好的失败（超时 / 上层形状）直接上抛，不套第二层前缀。
      if (error instanceof GenerateApiError) throw error;
      // 网络层失败（fetch 直接抛）：包成 status 0，不静默。
      const message = error instanceof Error ? error.message : String(error);
      throw new GenerateApiError(0, undefined, `${what} failed: ${message}`);
    }
  }

  function headers(): Record<string, string> {
    return {
      "Content-Type": "application/json",
      [SESSION_ID_HEADER]: sessionId,
    };
  }

  /** 带超时的一发；到点 abort 折成 `status 0` 的 `timed out after Nms`。 */
  async function fetchWithSubmitTimeout(
    what: string,
    doFetch: (signal: AbortSignal | undefined) => Promise<Response>,
  ): Promise<Response> {
    // 老 WebView 没有 AbortController：退化成不超时（同前端 API 客户端的兜底）。
    if (typeof AbortController === "undefined") return doFetch(undefined);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), submitTimeoutMs);
    try {
      return await doFetch(controller.signal);
    } catch (error) {
      if (controller.signal.aborted) {
        throw new GenerateApiError(
          0,
          undefined,
          `${what} timed out after ${submitTimeoutMs}ms`,
        );
      }
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * 提交口那一跳：同一次生成周期的重试**复用同一个 `Idempotency-Key` 与同一份体**。
   *
   * Why 只在这**两条**口上做（`submitImage` / `submitVideo`）：后端只在这两条"提交即回"
   * 的口上有幂等台账；同步口与语音提交口重发会真的建第二张卡 / 起第二份 TTS
   * （`submit_idempotency.py` 模块头的范围边界 + e1 P-473 复核第 1 条）。
   *
   * ★ **每条口保留自己的直发点**（`doFetch` 由调用方给，路径模板留在方法体里）：
   * 契约对账（`tests/contract/test_frontend_backend_routes.py`）按"每条口一个请求点"
   * 认声明，把直发点抽进共用函数会让那六条从绳子上掉下去（模块头第 2 条）。
   */
  async function submitWithRetry(
    what: string,
    submitOptions: GenerateSubmitOptions | undefined,
    doFetch: (requestId: string, signal: AbortSignal | undefined) => Promise<Response>,
  ): Promise<GenerateSubmitResult> {
    const requestId = submitOptions?.requestId ?? mintSubmitRequestId();
    let lastError: GenerateApiError | null = null;
    for (let attempt = 0; attempt <= GENERATE_SUBMIT_MAX_RETRIES; attempt += 1) {
      try {
        const response = await fetchWithSubmitTimeout(what, (signal) =>
          doFetch(requestId, signal),
        );
        if (!response.ok) {
          const failure = await readFailure(response, what);
          if (
            attempt < GENERATE_SUBMIT_MAX_RETRIES &&
            RETRYABLE_SUBMIT_STATUSES.has(response.status)
          ) {
            lastError = failure;
            continue;
          }
          throw failure;
        }
        return readSubmitResult(await readJson(response, what), response.status);
      } catch (error) {
        const failure =
          error instanceof GenerateApiError
            ? error
            : new GenerateApiError(
                0,
                undefined,
                `${what} failed: ${error instanceof Error ? error.message : String(error)}`,
              );
        // 传输层失败/超时（status 0）才补发；形状破裂（如 201 回体不对）不补。
        if (attempt < GENERATE_SUBMIT_MAX_RETRIES && failure.status === 0) {
          lastError = failure;
          continue;
        }
        throw failure;
      }
    }
    throw lastError ?? new GenerateApiError(0, undefined, `${what} failed`);
  }

  return {
    async generateImage(body: GenerateImageVideoBody): Promise<GenerateSyncResult> {
      guardImageVideo(body, "generate image", true);
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, WIRE_ALLOWED_KEYS);
      const response = await send("generate image", () =>
        fetchImpl(`${options.baseUrl}${GENERATE_IMAGE_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "generate image");
      return readSyncResult(await readJson(response, "generate image"), response.status);
    },

    async submitImage(
      body: GenerateImageVideoBody,
      submitOptions?: GenerateSubmitOptions,
    ): Promise<GenerateSubmitResult> {
      guardImageVideo(body, "submit image", true);
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, WIRE_ALLOWED_KEYS);
      return submitWithRetry("submit image", submitOptions, (requestId, signal) =>
        fetchImpl(`${options.baseUrl}${GENERATE_IMAGE_SUBMIT_API_PATH}`, {
          method: "POST",
          headers: { ...headers(), [IDEMPOTENCY_KEY_HEADER]: requestId },
          body: JSON.stringify(wireBody),
          ...(signal === undefined ? {} : { signal }),
        }),
      );
    },

    async generateVideo(body: GenerateImageVideoBody): Promise<GenerateSyncResult> {
      guardImageVideo(body, "generate video", false);
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, WIRE_ALLOWED_KEYS);
      const response = await send("generate video", () =>
        fetchImpl(`${options.baseUrl}${GENERATE_VIDEO_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "generate video");
      return readSyncResult(await readJson(response, "generate video"), response.status);
    },

    async submitVideo(
      body: GenerateImageVideoBody,
      submitOptions?: GenerateSubmitOptions,
    ): Promise<GenerateSubmitResult> {
      guardImageVideo(body, "submit video", false);
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, WIRE_ALLOWED_KEYS);
      return submitWithRetry("submit video", submitOptions, (requestId, signal) =>
        fetchImpl(`${options.baseUrl}${GENERATE_VIDEO_SUBMIT_API_PATH}`, {
          method: "POST",
          headers: { ...headers(), [IDEMPOTENCY_KEY_HEADER]: requestId },
          body: JSON.stringify(wireBody),
          ...(signal === undefined ? {} : { signal }),
        }),
      );
    },

    async generateSpeech(body: GenerateSpeechBody): Promise<GenerateSpeechResult> {
      guardSpeech(body, "generate speech");
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, WIRE_ALLOWED_KEYS);
      const response = await send("generate speech", () =>
        fetchImpl(`${options.baseUrl}${GENERATE_SPEECH_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "generate speech");
      return readSpeechResult(await readJson(response, "generate speech"), response.status);
    },

    async submitSpeech(body: GenerateSpeechBody): Promise<GenerateSubmitResult> {
      // ★ **单发**，不进 `submitWithRetry`：后端语音提交口不读 `Idempotency-Key`
      // （每条新任务自带 uuid4），补发会起第二份 TTS（e1 P-473 复核第 1 条）。
      guardSpeech(body, "submit speech");
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, WIRE_ALLOWED_KEYS);
      const response = await send("submit speech", () =>
        fetchImpl(`${options.baseUrl}${GENERATE_SPEECH_SUBMIT_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "submit speech");
      return readSubmitResult(await readJson(response, "submit speech"), response.status);
    },
  };
}

// ── 读体：三张形状闸 ＋ 失败面 ──────────────────────────────────────────

/** 2xx 之外的体一律 `{code, message}`；提交口那族还会是 `{ok:false, error, error_code}`。 */
async function readFailure(response: Response, what: string): Promise<GenerateApiError> {
  let code: string | undefined;
  let message: string | undefined;
  try {
    const body = (await response.json()) as {
      code?: unknown;
      message?: unknown;
      error?: unknown;
      error_code?: unknown;
    };
    code = typeof body.code === "string" ? body.code : undefined;
    message = typeof body.message === "string" ? body.message : undefined;
    if (code === undefined && typeof body.error_code === "string") code = body.error_code;
    if (message === undefined && typeof body.error === "string") message = body.error;
  } catch {
    // body 不可解析：走下面的兜底措辞。
  }
  return new GenerateApiError(
    response.status,
    code,
    message ?? `${what} failed with status ${response.status}`,
  );
}

async function readJson(response: Response, what: string): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new GenerateApiError(
      response.status,
      undefined,
      `${what} response is not valid JSON (status ${response.status})`,
    );
  }
}

function readSyncResult(payload: unknown, status: number): GenerateSyncResult {
  const candidate = (typeof payload === "object" && payload !== null ? payload : {}) as {
    ok?: unknown;
    nodeId?: unknown;
    executionId?: unknown;
    plan?: unknown;
  };
  if (
    candidate.ok !== true ||
    typeof candidate.nodeId !== "string" ||
    typeof candidate.executionId !== "string"
  ) {
    // 形状不对 = 契约破裂：不拿半个回执去当"建好了、跑起来了"。
    throw new GenerateApiError(
      status,
      undefined,
      `generate sync response shape mismatch (status ${status})`,
    );
  }
  const plan =
    typeof candidate.plan === "object" && candidate.plan !== null
      ? (candidate.plan as Record<string, unknown>)
      : {};
  return { ok: true, nodeId: candidate.nodeId, executionId: candidate.executionId, plan };
}

function readSubmitResult(payload: unknown, status: number): GenerateSubmitResult {
  const candidate = (typeof payload === "object" && payload !== null ? payload : {}) as {
    ok?: unknown;
    task_id?: unknown;
    status?: unknown;
    media_type?: unknown;
  };
  if (
    candidate.ok !== true ||
    typeof candidate.task_id !== "string" ||
    typeof candidate.status !== "string" ||
    typeof candidate.media_type !== "string"
  ) {
    throw new GenerateApiError(
      status,
      undefined,
      `generate submit response shape mismatch (status ${status})`,
    );
  }
  return {
    ok: true,
    task_id: candidate.task_id,
    status: candidate.status,
    media_type: candidate.media_type,
  };
}

function readSpeechResult(payload: unknown, status: number): GenerateSpeechResult {
  const candidate = (typeof payload === "object" && payload !== null ? payload : {}) as {
    ok?: unknown;
    path?: unknown;
    duration?: unknown;
    subtitle_path?: unknown;
    error?: unknown;
    error_code?: unknown;
  };
  if (candidate.ok === false) {
    // ★ 201 里包着失败（失败被包在 201 的体里）：按失败抛，码用小写的 `error_code`。
    throw new GenerateApiError(
      status,
      typeof candidate.error_code === "string" ? candidate.error_code : undefined,
      typeof candidate.error === "string" ? candidate.error : `generate speech failed (status ${status})`,
    );
  }
  if (
    candidate.ok !== true ||
    typeof candidate.path !== "string" ||
    typeof candidate.duration !== "number"
  ) {
    throw new GenerateApiError(
      status,
      undefined,
      `generate speech response shape mismatch (status ${status})`,
    );
  }
  const result: GenerateSpeechResult = {
    ok: true,
    path: candidate.path,
    duration: candidate.duration,
  };
  // `subtitle_path` 是 `undefined` 时**整个键不出现**（后端照 `JSON.stringify` 的语义）。
  if (typeof candidate.subtitle_path === "string") {
    result.subtitle_path = candidate.subtitle_path;
  }
  return result;
}

/**
 * 注入点。Why 用 context 而不是把 client 当 prop 传下来：媒体节点是 React Flow 按
 * `nodeTypes` 表渲染的（与 `ExecuteGroupClient` / `NodeDataWrite` 同一条理由）——
 * 测试从这里注入假 client，**不装被测物本身**。
 */
const GenerateClientContext = createContext<GenerationClient | null>(null);

export const GenerateClientProvider = GenerateClientContext.Provider;

export function useGenerationClient(): GenerationClient {
  const injected = useContext(GenerateClientContext);
  // Why useMemo：没有 provider 时每次 render 现造一个，会让它成为"每次都是新对象"的依赖
  //（与 `useExecuteGroupClient` 同一条防御）。
  return useMemo(
    () => injected ?? createGenerationClient({ baseUrl: DEFAULT_GENERATION_BASE_URL }),
    [injected],
  );
}
