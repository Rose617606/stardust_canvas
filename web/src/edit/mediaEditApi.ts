/** `/api/edit/*` 三条**图片小件**口的传输面。
 *
 * ⚠️ 本目录（`web/src/edit/`）＝**媒体编辑域**（图片/视频的编辑操作），与 `src/editor/`
 * （正文编辑器域）**不是一回事**——两边只是名字像。
 *
 * | 这一条 | 路由 | 出网 |
 * |---|---|---|
 * | 去背景 | `POST /api/edit/remove-background`（201） | `{ok, path, width, height, applied_params, ignored_params}` |
 * | 擦除 | `POST /api/edit/erase`（201） | 同上 |
 * | 超分 | `POST /api/edit/enhance-image`（201） | 同上 |
 *
 * `applied_params`／`ignored_params` 是成功体里另加的两格：成功 **不等于**
 * 所有参数都生效——被忽略的参数名 → 用户可读原因，卡面必须上屏。
 *
 * 后端：`src/server/routers/media_edit.py`（注册）。
 *
 * ## 三条"为什么不那样写"
 *
 * 1. **体键逐一对 DTO 白名单，多一个都不发**（教训：多一个键不是"被忽略"，是
 *    400 `property x should not exist`）。三条的字段表：`ENHANCE_IMAGE_FIELDS`
 *    （`src/server/routers/media_edit.py`，十格）／`ERASE_FIELDS`（七格；
 *    ★ 本仓增补可选 `prompt` ⇒ 八格）／
 *    `REMOVE_BACKGROUND_FIELDS`（三格）——`pickWireBody` 按各自的表收键。
 * 2. **失败面有两张体**：图片编辑族（这三条都属它）失败是 **500 ＋ `{ok:false, error,
 *    user_message}`**（`_image_edit_error_response`，`src/server/routers/media_edit.py`，**体里没有
 *    `code`**）；边界类失败（未知字段/路径越界/ffmpeg 不可用）才是 `{code, message}`。
 *    所以读失败要**两张都认**，且**优先亮 `user_message`**——它就是"能照着做"的那句
 *    （`pickUserMessage` 的口径）。
 * 3. **不带会话头**：这三条路由不读 `x-session-id`（与 `/api/generate/*` 不同）——
 *    只在真读它的路由上发（同 `generationTaskApi` 的标准）。
 */

import { createContext, useContext, useMemo } from "react";
import { resolveGatewayBaseUrl } from "../canvas/constants";

// ── 路径（**只许待在这里**——组件里写死会被契约对账抓红）────────────
//
// ★ 本文件从「三条图片小件」扩成 **D 族全族十四条**的传输面——
// 原有三条不动，另 11 条按同一条形制补上（每条一个直发点，契约对账按它认声明）。
// 逐条的 DTO 白名单见各自的 `*_KEYS` 常量（出处＝`src/server/routers/media_edit.py`
// 的 `*_FIELDS`）。

export const REMOVE_BACKGROUND_API_PATH = "/api/edit/remove-background";
export const ERASE_API_PATH = "/api/edit/erase";
export const ENHANCE_IMAGE_API_PATH = "/api/edit/enhance-image";
// 文件三件（另三条本地 ffmpeg 口）。
export const CONCATENATE_VIDEOS_API_PATH = "/api/edit/concatenate-videos";
export const EMBED_AUDIO_API_PATH = "/api/edit/embed-audio";
export const EXTRACT_AUDIO_API_PATH = "/api/edit/extract-audio";
// ASR 三条（转写文本／mediakit／whisper）。
export const ASR_API_PATH = "/api/edit/asr";
export const ASR_MEDIAKIT_API_PATH = "/api/edit/asr-mediakit";
export const ASR_WHISPER_API_PATH = "/api/edit/asr-whisper";
// 唇形与图片编辑族四条。
export const LIP_SYNC_API_PATH = "/api/edit/lip-sync";
export const REDRAW_API_PATH = "/api/edit/redraw";
export const OUTPAINT_API_PATH = "/api/edit/outpaint";
export const MOVE_OBJECT_API_PATH = "/api/edit/move-object";
// ★ **本仓新增**的文字编辑口。
export const TEXT_EDIT_API_PATH = "/api/edit/text-edit";
export const LAYER_DECOMPOSE_API_PATH = "/api/edit/layer-decompose";
// ★ 视频超分两条轨（已定「双轨 双路由」）——
// 两条都是**真路由**，不是本仓自造路径：
// - `SUPER_RESOLUTION_API_PATH`＝`/api/edit/super-resolution`（
//   这条口归本仓本地轨 FlashVSR 用）；
// - `VIDEO_UPSCALE_API_PATH`＝视频工具条第 1 项那枚钮打的那条
//   （云轨 H3 原生超分）。
export const SUPER_RESOLUTION_API_PATH = "/api/edit/super-resolution";
export const VIDEO_UPSCALE_API_PATH =
  "/api/edit/video-upscale";
// ★ **本仓新增**的只读预览口：弹层打开时先问后端
// "这一档实际会输出多大"，避免把工作流默认档当成承诺
// （撤法＝删后端路由并去掉弹层里的尺寸显示）。
// 与提交**同源**：后端预览与 `POST /api/edit/super-resolution` 共用
// `probe_media`＋`_super_resolution_target_params`，所以同一 `video_path+resolution`
// 下预览的 `params` 与提交真正递给引擎的参数逐项相等。
export const SUPER_RESOLUTION_PREVIEW_API_PATH = "/api/edit/super-resolution/preview";
/** 预览是"弹层打开时的一问"，不许把大视频的探测拖成卡层：5s 到点就 abort。 */
export const SUPER_RESOLUTION_PREVIEW_TIMEOUT_MS = 5_000;

/** 环境变量缺省时的网关基址（与同族客户端同一条口径）。 */
const DEFAULT_MEDIA_EDIT_BASE_URL = resolveGatewayBaseUrl();

/** 擦除口那三档分辨率（`IMAGE_EDIT_RESOLUTIONS`，`src/server/routers/media_edit.py`；`@IsIn` 必填）。 */
export const IMAGE_EDIT_RESOLUTIONS = ["1K", "2K", "4K"] as const;
export type ImageEditResolution = (typeof IMAGE_EDIT_RESOLUTIONS)[number];

/** 移物口的位置描述上限（定稿：trim 后非空、最多 500 字符）。
 *
 * Why 与后端各写一份：前端要在**本地**挡住、后端要在**DTO 闸**上挡住——两边
 * 共用同一个数值口径，但住在各自的传输面里（后端 `media_edit.py` 的
 * `MOVE_OBJECT_PROMPT_MAX_LENGTH`）。改一处必须同时改另一处（测试两侧各钉一次）。
 */
export const MOVE_OBJECT_PROMPT_MAX_LENGTH = 500;

/** 移物口的分辨率缺省值（定稿 2K；对话框可选 1K/2K/4K）。
 *
 * Why 保留 2K 缺省：不改变老用户默认结果；用户需要控制输出尺寸时，
 * 选中值经 `buildMoveObjectCardBody` 按原值发出，后端映射到 `output_scale.largest_size`。
 */
export const DEFAULT_MOVE_OBJECT_RESOLUTION: ImageEditResolution = "2K";

/** 编辑口失败。带 HTTP 状态码与后端业务码（`{code,message}` 那族才有码）。 */
export class MediaEditApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;
  /** 后端的可操作提示（服务端会带 `hint`；没有就是 `undefined`）。 */
  readonly hint: string | undefined;

  constructor(
    status: number,
    code: string | undefined,
    message: string,
    hint: string | undefined = undefined,
  ) {
    super(message);
    this.name = "MediaEditApiError";
    this.status = status;
    this.code = code;
    this.hint = hint;
  }
}

// ── 体（键＝DTO 键，见模块头第 1 条）────────────────────────────────────

export interface RemoveBackgroundBody {
  image_path: string;
  source_node_id?: string;
  filename?: string;
}

export interface EraseImageBody {
  /** `data:image/png;base64,…`（**必填非空**；由浏览器把源图转 PNG 再转 data URI）。 */
  image_data_uri: string;
  resolution: ImageEditResolution;
  bboxes?: Array<{ x1: number; y1: number; x2: number; y2: number }>;
  bbox?: { x1: number; y1: number; x2: number; y2: number };
  aspect_ratio?: number;
  /** ★ 本仓增补：FLUX3 无框擦除靠它描述擦除目标。
   * 不填时后端补中性默认句；IOPaint 轨不消费它（回体 `ignored_params` 会如实上屏）。 */
  prompt?: string;
  source_node_id?: string;
  filename?: string;
}

export interface EnhanceImageBody {
  image_path: string;
  source_node_id?: string;
  filename?: string;
  /** `standard` / `professional` / `max`（`ENHANCE_IMAGE_TOOL_VERSIONS`，`src/server/routers/media_edit.py`）。 */
  tool_version?: string;
  multiple?: number;
  target_width?: number;
  target_height?: number;
  placeholder_id?: string;
  skip_canvas_node?: boolean;
  aspect_ratio?: string;
}

/** 三条共用的成功体（`{ok, path, width, height}`，`src/server/routers/media_edit.py` 的 `erase_route`）。
 *
 * 成功 **不等于** 所有参数都生效：
 * - `applied_params`：本轨真消费的参数名；
 * - `ignored_params`：收下但不生效的参数名 → **用户可读原因**（卡面必须上屏，
 *   不许只藏在回体里）。
 */
export interface MediaEditResult {
  ok: true;
  path: string;
  width: number;
  height: number;
  applied_params: string[];
  ignored_params: Record<string, string>;
}

// ── 另 11 条的体与回体 ─────────────────────────────────────────────
//
// 体类型只列**允许出现在体里**的键（键名＝DTO 名，逐一对 `*_FIELDS`）；
// 白名单过滤仍然在出口那一跳做（见 `pickWireBody`）——类型管不到运行时。

/** 单产物那三条（拼接／嵌音／唇形）的成功体（`{ok, path}`，`src/server/routers/media_edit.py` 的 `concatenate_videos` 一族）。 */
export interface MediaEditPathResult {
  ok: true;
  path: string;
}

export interface ConcatenateVideosBody {
  video_paths: string[];
  filename?: string;
  source_node_id?: string;
  /** `first`／`max`／`min`／`custom`（`SCALE_MODES`，`src/server/routers/media_edit.py`）。 */
  scale_mode?: string;
  target_width?: number;
  target_height?: number;
}

export interface EmbedAudioBody {
  video_path: string;
  audio_path: string;
  /** ★ 必填非空（`EmbedAudioDto` 的 `@IsNotEmpty`，`src/server/routers/media_edit.py` 的 `_extract_embed_audio_request`）。 */
  filename: string;
  replace?: boolean;
  source_node_id?: string;
  replace_node_id?: string;
}

export interface ExtractAudioBody {
  video_path: string;
  filename?: string;
  source_node_id?: string;
}

/** ★ 抽音口是**唯一自己吞错的一条**：失败也是 201 ＋ `{ok:false,error}`（`src/server/routers/media_edit.py` 的 `_map_error`）。 */
export type ExtractAudioResult =
  | { ok: true; path: string; warnings?: string[] }
  | { ok: false; error: string };

/** 转写文本口的体（`AsrDto` 三格；`total_duration` 不校验类型，照发）。 */
export interface AsrBody {
  audio_path: string;
  language?: string;
  total_duration?: number;
}

export interface AsrWord {
  word: string;
  start: number;
  end: number;
}

export interface AsrWireSegment {
  start: number;
  end: number;
  /** ★ 装的是该段的转写文本，不是 `text`（`src/server/routers/media_edit.py` 的 `_asr_write_srt`）。 */
  segment_description: string;
  words: AsrWord[];
}

/** 转写文本口的成功体（`{ok,text,segments[,provider]}`——`provider` 缺省时那个键整个不在）。 */
export interface AsrResult {
  ok: true;
  text: string;
  segments: AsrWireSegment[];
  provider?: string;
}

/** mediakit／whisper 的体（`video_path`／`audio_path` 二选一，控制器先拦；`filename` 必填）。 */
export interface AsrFileBody {
  video_path?: string;
  audio_path?: string;
  filename: string;
  source_node_id?: string;
  record_asset?: boolean;
  /** ★ 只有 mediakit 有这一格（whisper DTO 里没有 `language`）。 */
  language?: string;
}

/** mediakit／whisper 的回体：成功 `{ok,path[,duration]}`／失败 in-band `{ok:false,error,error_code}`（都是 201）。 */
export type AsrFileResult =
  | { ok: true; path: string; duration?: number }
  | { ok: false; error: string; error_code?: string };

export interface LipSyncBody {
  video_path: string;
  audio_path: string;
  /** ★ 服务端 `_extract_lip_sync_request` 对 `filename` 走 `_check_not_empty`
   *（`media_edit.py` 的 `LipSyncDto` 三格同一条）⇒ **必填非空**，不是可选。 */
  filename: string;
  source_node_id?: string;
  /** 口型/表演指令：`h3_lipsync` 货单的 `prompt`
   * （落点 `140:131` 的 `prompt`）。可选；空白由出口白名单丢弃（旧四格请求不变）。 */
  prompt?: string;
}

/** 归一化的框：**千分整数 0–999**（`NormalizedBBoxDto`，`src/server/routers/media_edit.py` 的 `NORMALIZED_BBOX_FIELDS`）。 */
export interface NormalizedBBox {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface RedrawImageBody {
  image_data_uri: string;
  /** ★ 必填嵌套对象（`RedrawDto` 那块没有 `@IsOptional`，`src/server/routers/media_edit.py` 的 `REDRAW_FIELDS`）。 */
  bbox: NormalizedBBox;
  mask_data_uri?: string;
  reference_image_data_uri?: string;
  /** `nano_banana`／`seedream_5_pro`（`REDRAW_MODELS`，`src/server/routers/media_edit.py`）。 */
  model?: string;
  resolution: ImageEditResolution;
  prompt: string;
  source_node_id?: string;
  filename?: string;
  aspect_ratio?: number;
}

export interface OutpaintImageBody {
  /** **原图** data URI（不再是前端预合成的白底整图）。 */
  image_data_uri: string;
  resolution: ImageEditResolution;
  /** ★ 必填数字（只挂 `@IsNumber`，**没有** `IsPositive`，`src/server/routers/media_edit.py` 的 `TEXT_EDIT_FIELDS`）。 */
  aspect_ratio: number;
  /** ★ 四格扩边量（像素、≥0、8 的倍数）。四格**全有或全无**；
   * 不传＝旧调用形状（模板默认扩边）。后端白名单见 `OUTPAINT_OFFSET_FIELDS`。 */
  offset_left?: number;
  offset_top?: number;
  offset_right?: number;
  offset_bottom?: number;
  /** 扩图指令：`sdxl_inpaint_outpaint` 货单的 `prompt`
   * （落点 `pos.text`）。可选；空白由出口白名单丢弃（留空＝模板默认扩图提示词）。 */
  prompt?: string;
  source_node_id?: string;
  filename?: string;
}

export interface MoveObjectImageBody {
  /** ★ **恰一条源图**（定稿：「选区示意图＋源图」两图语义作废）。
   *
   * 撤法：把这里改回 `[string, string]`、后端 `MOVE_OBJECT_IMAGE_COUNT` 改回 2、
   * 去掉 `prompt` 字段，并恢复前端 blocked（见 `mediaEditOps.ts` 移物那一节）。
   */
  image_paths: [string];
  /** 位置描述（必填；trim 后非空；≤ `MOVE_OBJECT_PROMPT_MAX_LENGTH`）。 */
  prompt: string;
  resolution: ImageEditResolution;
  source_node_id?: string;
  filename?: string;
}

/** 文字编辑的请求体（★ **本仓新增**；字段与后端 `TEXT_EDIT_FIELDS` 一一对应）。
 *
 * - `image_data_uri`：源图换的 PNG（框选层产；口径照重绘/擦除）；
 * - `bbox`：**可选**——框出要改的字。不给＝整图按提示词改（无框分支）；
 * - `prompt`：必填——「改成什么」。
 */
export interface TextEditImageBody {
  image_data_uri: string;
  bbox?: NormalizedBBox;
  prompt: string;
  source_node_id?: string;
  filename?: string;
}

export interface LayerDecomposeBody {
  image_path: string;
  /** 拆分描述＝卡面「提示词」的当前草稿（**必填**；trim 后为空由
   * `buildLayerDecomposeCardBody` 本地拦，不发请求）。 */
  prompt?: string;
  /** ★ 长边尺寸（工作流 `82.largest_size`）。缺省＝工作流现值 640；
   * 1–16384 的整数。这是影响图层补画清晰度的真旋钮（后端白名单见 `LAYER_DECOMPOSE_FIELDS`）。 */
  largest_size?: number;
  /** ★ 图层数（工作流 `118.layers`）。缺省＝工作流现值 2；
   * 2–16384 的整数（后端白名单见 `LAYER_DECOMPOSE_FIELDS`）。 */
  layers?: number;
  source_node_id?: string;
  filename?: string;
}

// ── 视频超分两条轨的体与回体──────────────────────────────
//
// 两条的 DTO 都**逐行读过**；
// 键名与必填性逐格对应，白名单见下面两张 `*_KEYS`。

/** 云轨那一条 resolutions 的取值域：**恰一枚**（`@IsIn(["2K"])`）。 */
export const VIDEO_UPSCALE_RESOLUTIONS = ["2K"] as const;
export type VideoUpscaleResolution =
  (typeof VIDEO_UPSCALE_RESOLUTIONS)[number];

/** 本地轨（`SuperResolutionDto`）：`video_path`／`resolution`／`filename` 三格必填非空。
 *
 * ★ 本仓这一口**只收视频**——图片轨的「超分」走的是另一条（`enhance-image`，见
 * `cardEdit.ts` 的 `sr`），而本地轨唯一那条工作流（`flashvsr_upscale`）吃的是视频。
 * 发 `image_path` 会被后端「多带的键」闸当 400 挡掉（**响亮**，不是静默丢）。
 */
export interface SuperResolutionBody {
  video_path: string;
  resolution: string;
  filename: string;
  source_node_id?: string;
}

/** 云轨（`VideoUpscaleDto`）：`provider_task_id` 是本口独有的一格。 */
export interface VideoUpscaleBody {
  video_path: string;
  /** ★ 必填非空——**指回那次云端生成**（见 `resolveVideoPopoverProviderTaskId`）。 */
  provider_task_id: string;
  resolution?: VideoUpscaleResolution;
  filename: string;
  source_node_id?: string;
}

/** 超分两条的回体：**两态**，`{ok:true,path[,duration]}`／`{ok:false,error[,error_code]}`。
 *
 * ★ 这不是新造的形状：它与 ASR 文件那两条（mediakit／whisper）**逐格同形**，而两条超分口也都是
 * 「201 ＋ in-band」那一族（本地轨的失败体＝`{ok:false,error}` 两键；
 * 云轨＝`{ok:false,error,error_code,user_message}` 四键）——
 * 所以读体那一跳与 ASR 文件那两条**共用同一个函数**（`readAsrFileResult`）。
 * ⇒ 这里**取别名、不新写一份**（DRY：同形状两份读体就是"今天改一处、明天漂一处"）。
 *
 * ★ 云轨的失败体多一格 `user_message`，本文件**不读它**：读体也只读 `resp.ok`
 * 与 `pickUserMessage(resp, …)`，而 `pickUserMessage` 取的是
 * `user_message` 优先、回退 `error`——`readFailure` 那一跳已经按同一优先级取过一遍。
 */
export type SuperResolutionResult = AsrFileResult;

/** 只读预览的查询（`video_path` 必填；`resolution` 不传＝后端按 1080p 算）。 */
export interface SuperResolutionPreviewQuery {
  video_path: string;
  resolution?: string;
}

/** 预览工作流的尺寸参数（＝提交时真正递给引擎的那三格）。 */
export interface SuperResolutionPreviewParams {
  width: number;
  height: number;
  scale: number;
}

/** 预览回体：成功给"实际输出尺寸＋同源参数"；探测失败是 in-band `{ok:false,error}`。
 *
 * ★ 失败**不是**异常：它是"这一档现在算不出"，弹层按回落文案上屏
 *（「输出尺寸以实际产物为准」），不许把失败当默认值编造尺寸。
 */
export type SuperResolutionPreviewResult =
  | {
      ok: true;
      output_width: number;
      output_height: number;
      params: SuperResolutionPreviewParams;
    }
  | { ok: false; error: string };

export interface SuperResolutionPreviewOptions {
  /** 测试与调用方可覆盖的短超时（毫秒；缺省 `SUPER_RESOLUTION_PREVIEW_TIMEOUT_MS`）。 */
  timeoutMs?: number;
}

/** ★ 图层拆分的回体是**四键**（不是单产物那张）：`{ok, asset_ids, node_ids, group_id}`（`src/server/routers/media_edit.py` 的 `layer_decompose_route`）。 */
export interface LayerDecomposeResult {
  ok: true;
  asset_ids: string[];
  node_ids: string[];
  group_id: string;
}

// ── 体键白名单（逐条照 DTO；见模块头第 1 条）────────────────────────────

const REMOVE_BACKGROUND_KEYS = ["image_path", "source_node_id", "filename"] as const;
const ERASE_KEYS = [
  "image_data_uri",
  "bboxes",
  "bbox",
  "resolution",
  "aspect_ratio",
  // ★ 本仓增补：FLUX3 无框擦除的提示词。
  "prompt",
  "source_node_id",
  "filename",
] as const;
const ENHANCE_IMAGE_KEYS = [
  "image_path",
  "source_node_id",
  "filename",
  "tool_version",
  "multiple",
  "target_width",
  "target_height",
  "placeholder_id",
  "skip_canvas_node",
  "aspect_ratio",
] as const;

// 另 11 条的体键表（逐条对 `media_edit.py` 的 `*_FIELDS`，坐标见那里）。
const CONCATENATE_VIDEOS_KEYS = [
  "video_paths",
  "filename",
  "source_node_id",
  "scale_mode",
  "target_width",
  "target_height",
] as const;
const EMBED_AUDIO_KEYS = [
  "video_path",
  "audio_path",
  "replace",
  "filename",
  "source_node_id",
  "replace_node_id",
] as const;
const EXTRACT_AUDIO_KEYS = ["video_path", "filename", "source_node_id"] as const;
const ASR_KEYS = ["audio_path", "language", "total_duration"] as const;
const ASR_MEDIAKIT_KEYS = [
  "video_path",
  "audio_path",
  "language",
  "filename",
  "source_node_id",
  "record_asset",
] as const;
const ASR_WHISPER_KEYS = [
  "video_path",
  "audio_path",
  "filename",
  "source_node_id",
  "record_asset",
] as const;
// ★ `prompt` 送 `h3_lipsync` 货单的 `140:131.prompt`。
const LIP_SYNC_KEYS = ["video_path", "audio_path", "filename", "source_node_id", "prompt"] as const;
const REDRAW_KEYS = [
  "image_data_uri",
  "bbox",
  "mask_data_uri",
  "reference_image_data_uri",
  "model",
  "resolution",
  "prompt",
  "source_node_id",
  "filename",
  "aspect_ratio",
] as const;
const OUTPAINT_KEYS = [
  "image_data_uri",
  "resolution",
  "aspect_ratio",
  // ★ 产品路径发原图 ＋ 四个扩边量；路由白名单与之逐格对应
  // （`OUTPAINT_OFFSET_FIELDS`）。少一格就会被 `pickWireBody` 静默滤掉。
  "offset_left",
  "offset_top",
  "offset_right",
  "offset_bottom",
  // ★ 用户写的扩图指令（货单 `prompt` → `pos.text`）。
  // 空白不发（`pickWireBody` 的缺省丢弃），留空＝模板默认扩图提示词。
  "prompt",
  "source_node_id",
  "filename",
] as const;
const MOVE_OBJECT_KEYS = [
  "image_paths",
  "prompt",
  "resolution",
  "source_node_id",
  "filename",
] as const;
// 与 `media_edit.py` 的 `TEXT_EDIT_FIELDS` 一一对应。`bbox` 在表里但**可选**：
// 不给时 `pickWireBody` 不会造出这个键（无框分支＝整图提示词）。
const TEXT_EDIT_KEYS = [
  "image_data_uri",
  "bbox",
  "prompt",
  "source_node_id",
  "filename",
] as const;
const LAYER_DECOMPOSE_KEYS = [
  "image_path",
  "prompt",
  // 长边尺寸（可选；给了才发）。
  "largest_size",
  // 图层数（可选；给了才发）。与 `media_edit.py` 的
  // `LAYER_DECOMPOSE_FIELDS` 一一对应——这里少一格，请求体就会被白名单吞掉。
  "layers",
  "source_node_id",
  "filename",
] as const;
// 视频超分两条：与 `media_edit.py` 的
// `SUPER_RESOLUTION_FIELDS`／`VIDEO_UPSCALE_FIELDS`。
const SUPER_RESOLUTION_KEYS = [
  "video_path",
  "resolution",
  "filename",
  "source_node_id",
] as const;
const VIDEO_UPSCALE_KEYS = [
  "video_path",
  "provider_task_id",
  "resolution",
  "filename",
  "source_node_id",
] as const;

/** 按白名单收键（`undefined` / `null` / 空串不进体——空串在那几条 DTO 上都不合法）。
 *
 * `keepEmptyKeys`：**空串也是有效值**的那几格——`layer-decompose` 的
 * `prompt` 仍按"给了就发"透传（空串不再是产品路径：构建层就在本地
 * 拦空提示词，见
 * `buildLayerDecomposeCardBody`；这里保留传输语义只为不改旧调用形状）。
 */
function pickWireBody(
  body: Record<string, unknown>,
  allowed: readonly string[],
  keepEmptyKeys: readonly string[] = [],
): Record<string, unknown> {
  const picked: Record<string, unknown> = {};
  for (const key of allowed) {
    const value = body[key];
    if (value === undefined || value === null) continue;
    if (value === "" && !keepEmptyKeys.includes(key)) continue;
    picked[key] = value;
  }
  return picked;
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value !== "";
}

/** 可选的字符串键（如 `prompt`）：给了就必须是字符串，没给跳过。 */
function assertOptionalString(what: string, name: string, value: unknown): void {
  if (value === undefined || value === null) return;
  if (typeof value !== "string") {
    throw new MediaEditApiError(0, undefined, `${what}：${name} 必须是字符串`);
  }
}

export interface MediaEditClient {
  removeBackground(body: RemoveBackgroundBody): Promise<MediaEditResult>;
  eraseImage(body: EraseImageBody): Promise<MediaEditResult>;
  enhanceImage(body: EnhanceImageBody): Promise<MediaEditResult>;
  // ── D 族另 11 条 ────────────────────────────────
  concatenateVideos(body: ConcatenateVideosBody): Promise<MediaEditPathResult>;
  embedAudio(body: EmbedAudioBody): Promise<MediaEditPathResult>;
  /** ★ in-band 那条（201 ＋ `{ok:false,error}` 是结果、不是异常）。 */
  extractAudio(body: ExtractAudioBody): Promise<ExtractAudioResult>;
  asr(body: AsrBody): Promise<AsrResult>;
  asrMediaKit(body: AsrFileBody): Promise<AsrFileResult>;
  asrWhisper(body: AsrFileBody): Promise<AsrFileResult>;
  lipSync(body: LipSyncBody): Promise<MediaEditPathResult>;
  redrawImage(body: RedrawImageBody): Promise<MediaEditResult>;
  outpaintImage(body: OutpaintImageBody): Promise<MediaEditResult>;
  moveObjectImage(body: MoveObjectImageBody): Promise<MediaEditResult>;
  /** ★ 图片文字编辑（本仓新增；有框改框内、无框改整图）。 */
  textEditImage(body: TextEditImageBody): Promise<MediaEditResult>;
  layerDecompose(body: LayerDecomposeBody): Promise<LayerDecomposeResult>;
  // ── 视频超分两条轨：两条都是 201 ＋ in-band 那一族 ───────────
  superResolution(body: SuperResolutionBody): Promise<SuperResolutionResult>;
  videoUpscale(
    body: VideoUpscaleBody,
  ): Promise<SuperResolutionResult>;
  /** 只读预览（GET；成功尺寸／失败 in-band，两态都不是异常）。 */
  superResolutionPreview(
    query: SuperResolutionPreviewQuery,
    options?: SuperResolutionPreviewOptions,
  ): Promise<SuperResolutionPreviewResult>;
}

export interface MediaEditClientOptions {
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
}

export function createMediaEditClient(options: MediaEditClientOptions): MediaEditClient {
  // Why 构造期校验：baseUrl 缺失时拼出坏 URL，fetch 的报错会把排障引向网络而不是配置
  //（与同族客户端同一条防御）。
  if (!options.baseUrl) {
    throw new Error("createMediaEditClient: baseUrl is required");
  }
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));

  async function send(
    what: string,
    doFetch: () => Promise<Response>,
  ): Promise<Response> {
    try {
      return await doFetch();
    } catch (error) {
      // 网络层失败（fetch 直接抛）：包成 status 0，不静默。
      const message = error instanceof Error ? error.message : String(error);
      throw new MediaEditApiError(0, undefined, `${what} failed: ${message}`);
    }
  }

  function headers(): Record<string, string> {
    return { "Content-Type": "application/json" };
  }

  // 每个端点一个**直发点**（契约对账按直发点认声明——与 `generationApi` 同一条形制）；
  // 共用的只有"网络层失败折 status 0"（`send`）与读体那一段。
  return {
    async removeBackground(body: RemoveBackgroundBody): Promise<MediaEditResult> {
      if (!isNonEmptyString(body.image_path)) {
        throw new MediaEditApiError(0, undefined, "remove background：image_path 必须是非空字符串");
      }
      const wireBody = pickWireBody(
        body as unknown as Record<string, unknown>,
        REMOVE_BACKGROUND_KEYS,
      );
      const response = await send("remove background", () =>
        fetchImpl(`${options.baseUrl}${REMOVE_BACKGROUND_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "remove background");
      return readResult(await readJson(response, "remove background"), response.status, "remove background");
    },

    async eraseImage(body: EraseImageBody): Promise<MediaEditResult> {
      if (!isNonEmptyString(body.image_data_uri)) {
        throw new MediaEditApiError(
          0,
          undefined,
          "erase：image_data_uri 必须是非空字符串（这条口收 data URI，不收路径）",
        );
      }
      if (!IMAGE_EDIT_RESOLUTIONS.includes(body.resolution)) {
        throw new MediaEditApiError(
          0,
          undefined,
          `erase：resolution 必须是 ${IMAGE_EDIT_RESOLUTIONS.join(" / ")} 之一`,
        );
      }
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, ERASE_KEYS);
      const response = await send("erase", () =>
        fetchImpl(`${options.baseUrl}${ERASE_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "erase");
      return readResult(await readJson(response, "erase"), response.status, "erase");
    },

    async enhanceImage(body: EnhanceImageBody): Promise<MediaEditResult> {
      if (!isNonEmptyString(body.image_path)) {
        throw new MediaEditApiError(0, undefined, "enhance image：image_path 必须是非空字符串");
      }
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, ENHANCE_IMAGE_KEYS);
      const response = await send("enhance image", () =>
        fetchImpl(`${options.baseUrl}${ENHANCE_IMAGE_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "enhance image");
      return readResult(
        await readJson(response, "enhance image"),
        response.status,
        "enhance image",
      );
    },

    // ── 另 11 条（每条一个直发点，形制与上面三条完全一致）──────────

    async concatenateVideos(body: ConcatenateVideosBody): Promise<MediaEditPathResult> {
      if (!isNonEmptyStringArray(body.video_paths, 2)) {
        throw new MediaEditApiError(
          0,
          undefined,
          "concatenate：video_paths 至少要两条非空路径（DTO 那格 ArrayMinSize(2)）",
        );
      }
      const wireBody = pickWireBody(
        body as unknown as Record<string, unknown>,
        CONCATENATE_VIDEOS_KEYS,
      );
      const response = await send("concatenate videos", () =>
        fetchImpl(`${options.baseUrl}${CONCATENATE_VIDEOS_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "concatenate videos");
      return readPathResult(
        await readJson(response, "concatenate videos"),
        response.status,
        "concatenate videos",
      );
    },

    async embedAudio(body: EmbedAudioBody): Promise<MediaEditPathResult> {
      if (!isNonEmptyString(body.video_path) || !isNonEmptyString(body.audio_path)) {
        throw new MediaEditApiError(0, undefined, "embed audio：video_path／audio_path 必填非空");
      }
      // ★ `filename` 在这条 DTO 上是**必填非空**（与拼接那条相反）——本地挡一道。
      if (!isNonEmptyString(body.filename)) {
        throw new MediaEditApiError(0, undefined, "embed audio：filename 必填非空");
      }
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, EMBED_AUDIO_KEYS);
      const response = await send("embed audio", () =>
        fetchImpl(`${options.baseUrl}${EMBED_AUDIO_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "embed audio");
      return readPathResult(await readJson(response, "embed audio"), response.status, "embed audio");
    },

    async extractAudio(body: ExtractAudioBody): Promise<ExtractAudioResult> {
      if (!isNonEmptyString(body.video_path)) {
        throw new MediaEditApiError(0, undefined, "extract audio：video_path 必填非空");
      }
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, EXTRACT_AUDIO_KEYS);
      const response = await send("extract audio", () =>
        fetchImpl(`${options.baseUrl}${EXTRACT_AUDIO_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "extract audio");
      return readExtractAudioResult(
        await readJson(response, "extract audio"),
        response.status,
        "extract audio",
      );
    },

    async asr(body: AsrBody): Promise<AsrResult> {
      if (!isNonEmptyString(body.audio_path)) {
        throw new MediaEditApiError(0, undefined, "asr：audio_path 必填非空");
      }
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, ASR_KEYS);
      const response = await send("asr", () =>
        fetchImpl(`${options.baseUrl}${ASR_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "asr");
      return readAsrResult(await readJson(response, "asr"), response.status, "asr");
    },

    async asrMediaKit(body: AsrFileBody): Promise<AsrFileResult> {
      assertExactlyOnePath("asr-mediakit", body);
      if (!isNonEmptyString(body.filename)) {
        throw new MediaEditApiError(0, undefined, "asr-mediakit：filename 必填非空");
      }
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, ASR_MEDIAKIT_KEYS);
      const response = await send("asr-mediakit", () =>
        fetchImpl(`${options.baseUrl}${ASR_MEDIAKIT_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "asr-mediakit");
      return readAsrFileResult(
        await readJson(response, "asr-mediakit"),
        response.status,
        "asr-mediakit",
      );
    },

    async asrWhisper(body: AsrFileBody): Promise<AsrFileResult> {
      assertExactlyOnePath("asr-whisper", body);
      if (!isNonEmptyString(body.filename)) {
        throw new MediaEditApiError(0, undefined, "asr-whisper：filename 必填非空");
      }
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, ASR_WHISPER_KEYS);
      const response = await send("asr-whisper", () =>
        fetchImpl(`${options.baseUrl}${ASR_WHISPER_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "asr-whisper");
      return readAsrFileResult(
        await readJson(response, "asr-whisper"),
        response.status,
        "asr-whisper",
      );
    },

    async lipSync(body: LipSyncBody): Promise<MediaEditPathResult> {
      if (!isNonEmptyString(body.video_path) || !isNonEmptyString(body.audio_path)) {
        throw new MediaEditApiError(0, undefined, "lip sync：video_path／audio_path 必填非空");
      }
      // 服务端 `_extract_lip_sync_request` 把 filename 也走 `_check_not_empty`
      //（`media_edit.py` 的 `LipSyncDto` 三格同一条）⇒ 本地先挡，别白跑一趟 400。
      if (!isNonEmptyString(body.filename)) {
        throw new MediaEditApiError(0, undefined, "lip sync：filename 必填非空");
      }
      assertOptionalString("lip sync", "prompt", body.prompt);
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, LIP_SYNC_KEYS);
      const response = await send("lip sync", () =>
        fetchImpl(`${options.baseUrl}${LIP_SYNC_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "lip sync");
      return readPathResult(await readJson(response, "lip sync"), response.status, "lip sync");
    },

    async redrawImage(body: RedrawImageBody): Promise<MediaEditResult> {
      if (!isNonEmptyString(body.image_data_uri)) {
        throw new MediaEditApiError(0, undefined, "redraw：image_data_uri 必填非空");
      }
      if (!isNormalizedBBox(body.bbox)) {
        throw new MediaEditApiError(
          0,
          undefined,
          "redraw：bbox 必填（四个 0–999 的整数，DTO 那格没有 @IsOptional）",
        );
      }
      if (!isNonEmptyString(body.prompt)) {
        throw new MediaEditApiError(0, undefined, "redraw：prompt 必填非空");
      }
      if (!IMAGE_EDIT_RESOLUTIONS.includes(body.resolution)) {
        throw new MediaEditApiError(
          0,
          undefined,
          `redraw：resolution 必须是 ${IMAGE_EDIT_RESOLUTIONS.join(" / ")} 之一`,
        );
      }
      const wireBody = pickWireBody(body as unknown as Record<string, unknown>, REDRAW_KEYS);
      const response = await send("redraw", () =>
        fetchImpl(`${options.baseUrl}${REDRAW_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "redraw");
      return readResult(await readJson(response, "redraw"), response.status, "redraw");
    },

    async outpaintImage(body: OutpaintImageBody): Promise<MediaEditResult> {
      if (!isNonEmptyString(body.image_data_uri)) {
        throw new MediaEditApiError(0, undefined, "outpaint：image_data_uri 必填非空");
      }
      if (!IMAGE_EDIT_RESOLUTIONS.includes(body.resolution)) {
        throw new MediaEditApiError(
          0,
          undefined,
          `outpaint：resolution 必须是 ${IMAGE_EDIT_RESOLUTIONS.join(" / ")} 之一`,
        );
      }
      if (typeof body.aspect_ratio !== "number" || !Number.isFinite(body.aspect_ratio)) {
        throw new MediaEditApiError(0, undefined, "outpaint：aspect_ratio 必填（DTO 那格 @IsNumber）");
      }
      assertOptionalString("outpaint", "prompt", body.prompt);
      const wireBody = pickWireBody(
        body as unknown as Record<string, unknown>,
        OUTPAINT_KEYS,
      );
      const response = await send("outpaint", () =>
        fetchImpl(`${options.baseUrl}${OUTPAINT_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "outpaint");
      return readResult(await readJson(response, "outpaint"), response.status, "outpaint");
    },

    async moveObjectImage(body: MoveObjectImageBody): Promise<MediaEditResult> {
      if (!Array.isArray(body.image_paths) || body.image_paths.length !== MOVE_OBJECT_IMAGE_COUNT) {
        throw new MediaEditApiError(
          0,
          undefined,
          `move object：image_paths 必须恰 ${MOVE_OBJECT_IMAGE_COUNT} 条（DTO 的 min/max 都是 1）`,
        );
      }
      if (!body.image_paths.every(isNonEmptyString)) {
        throw new MediaEditApiError(0, undefined, "move object：image_paths 每条都必须非空");
      }
      // ★ 定稿：位置描述必填（trim 后非空、≤500）。这两格后端 DTO
      // 都会拒（`prompt should not be empty`／`must be shorter than or equal to
      // 500 characters`）⇒ 本地先说清楚，不浪费注定 400 的往返。
      if (!isNonEmptyString(body.prompt) || body.prompt.trim() === "") {
        throw new MediaEditApiError(0, undefined, "move object：prompt（位置描述）必填非空");
      }
      if (body.prompt.length > MOVE_OBJECT_PROMPT_MAX_LENGTH) {
        throw new MediaEditApiError(
          0,
          undefined,
          `move object：prompt 最多 ${MOVE_OBJECT_PROMPT_MAX_LENGTH} 个字符`,
        );
      }
      if (!IMAGE_EDIT_RESOLUTIONS.includes(body.resolution)) {
        throw new MediaEditApiError(
          0,
          undefined,
          `move object：resolution 必须是 ${IMAGE_EDIT_RESOLUTIONS.join(" / ")} 之一`,
        );
      }
      const wireBody = pickWireBody(
        body as unknown as Record<string, unknown>,
        MOVE_OBJECT_KEYS,
      );
      const response = await send("move object", () =>
        fetchImpl(`${options.baseUrl}${MOVE_OBJECT_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "move object");
      return readResult(await readJson(response, "move object"), response.status, "move object");
    },

    async textEditImage(body: TextEditImageBody): Promise<MediaEditResult> {
      if (!isNonEmptyString(body.image_data_uri)) {
        throw new MediaEditApiError(0, undefined, "text edit：image_data_uri 必填非空");
      }
      if (!isNonEmptyString(body.prompt) || body.prompt.trim() === "") {
        throw new MediaEditApiError(0, undefined, "text edit：prompt（要改成什么）必填非空");
      }
      // bbox 可选；给了就必须是合法的千分框（后端同一套标准，给了坏值必 400）。
      if (body.bbox !== undefined && !isNormalizedBBox(body.bbox)) {
        throw new MediaEditApiError(
          0,
          undefined,
          "text edit：bbox 给了就必须是四个 0–999 的整数，且 x1<x2、y1<y2",
        );
      }
      const wireBody = pickWireBody(
        body as unknown as Record<string, unknown>,
        TEXT_EDIT_KEYS,
      );
      const response = await send("text edit", () =>
        fetchImpl(`${options.baseUrl}${TEXT_EDIT_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "text edit");
      return readResult(await readJson(response, "text edit"), response.status, "text edit");
    },

    async layerDecompose(body: LayerDecomposeBody): Promise<LayerDecomposeResult> {
      if (!isNonEmptyString(body.image_path)) {
        throw new MediaEditApiError(0, undefined, "layer decompose：image_path 必填非空");
      }
      const wireBody = pickWireBody(
        body as unknown as Record<string, unknown>,
        LAYER_DECOMPOSE_KEYS,
        // prompt 这一格保留"给了就发"的传输语义（`prompt ?? ""`）；空提示词的
        // 拦截在构建层（`buildLayerDecomposeCardBody`），不在传输层。
        ["prompt"],
      );
      const response = await send("layer decompose", () =>
        fetchImpl(`${options.baseUrl}${LAYER_DECOMPOSE_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "layer decompose");
      return readLayerDecomposeResult(
        await readJson(response, "layer decompose"),
        response.status,
        "layer decompose",
      );
    },

    // ── 视频超分两条轨：形制与上面各条完全一致 ──────────────

    async superResolution(body: SuperResolutionBody): Promise<SuperResolutionResult> {
      if (!isNonEmptyString(body.video_path)) {
        throw new MediaEditApiError(0, undefined, "super resolution：video_path 必填非空");
      }
      if (!isNonEmptyString(body.resolution)) {
        throw new MediaEditApiError(0, undefined, "super resolution：resolution 必填非空");
      }
      if (!isNonEmptyString(body.filename)) {
        throw new MediaEditApiError(0, undefined, "super resolution：filename 必填非空");
      }
      const wireBody = pickWireBody(
        body as unknown as Record<string, unknown>,
        SUPER_RESOLUTION_KEYS,
      );
      const response = await send("super resolution", () =>
        fetchImpl(`${options.baseUrl}${SUPER_RESOLUTION_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "super resolution");
      return readAsrFileResult(
        await readJson(response, "super resolution"),
        response.status,
        "super resolution",
      );
    },

    async videoUpscale(
      body: VideoUpscaleBody,
    ): Promise<SuperResolutionResult> {
      if (!isNonEmptyString(body.video_path)) {
        throw new MediaEditApiError(
          0,
          undefined,
          "video upscale：video_path 必填非空",
        );
      }
      // ★ 本口独有的那格（DTO 是 `@IsString()+@IsNotEmpty()`）——
      // 它指回那次云端生成；缺了它后端只能拒，不如在本地把话说清楚。
      if (!isNonEmptyString(body.provider_task_id)) {
        throw new MediaEditApiError(
          0,
          undefined,
          "video upscale：provider_task_id 必填非空（指回那次云端生成）",
        );
      }
      if (!isNonEmptyString(body.filename)) {
        throw new MediaEditApiError(
          0,
          undefined,
          "video upscale：filename 必填非空",
        );
      }
      // `resolution` 是可选（`@IsOptional`），但**给了就得是那一枚**
      //（`@IsIn(["2K"])`）——本地挡一道，免得白跑一趟后端。
      if (
        body.resolution !== undefined &&
        !VIDEO_UPSCALE_RESOLUTIONS.includes(body.resolution)
      ) {
        throw new MediaEditApiError(
          0,
          undefined,
          `video upscale：resolution 只能是 ${VIDEO_UPSCALE_RESOLUTIONS.join(" / ")}`,
        );
      }
      const wireBody = pickWireBody(
        body as unknown as Record<string, unknown>,
        VIDEO_UPSCALE_KEYS,
      );
      const response = await send("video upscale", () =>
        fetchImpl(`${options.baseUrl}${VIDEO_UPSCALE_API_PATH}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(wireBody),
        }),
      );
      if (!response.ok) throw await readFailure(response, "video upscale");
      return readAsrFileResult(
        await readJson(response, "video upscale"),
        response.status,
        "video upscale",
      );
    },

    // ── 只读预览（GET；短超时；失败 in-band 当返回值）───────────────

    async superResolutionPreview(
      query: SuperResolutionPreviewQuery,
      previewOptions: SuperResolutionPreviewOptions = {},
    ): Promise<SuperResolutionPreviewResult> {
      if (!isNonEmptyString(query.video_path) || query.video_path.trim() === "") {
        throw new MediaEditApiError(
          0,
          undefined,
          "super resolution preview：video_path 必填非空",
        );
      }
      // Why 走 URLSearchParams：路径与档位都是外部输入，手工拼串会把 `&`／`#`／空格
      // 变成另一个查询（后端收到的就不再是同一个 video_path）。
      const search = new URLSearchParams({ video_path: query.video_path });
      if (isNonEmptyString(query.resolution)) search.set("resolution", query.resolution);
      const timeoutMs = previewOptions.timeoutMs ?? SUPER_RESOLUTION_PREVIEW_TIMEOUT_MS;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      try {
        const response = await send("super resolution preview", () =>
          fetchImpl(`${options.baseUrl}${SUPER_RESOLUTION_PREVIEW_API_PATH}?${search.toString()}`, {
            method: "GET",
            signal: controller.signal,
          }),
        );
        if (!response.ok) throw await readFailure(response, "super resolution preview");
        return readSuperResolutionPreviewResult(
          await readJson(response, "super resolution preview"),
          response.status,
          "super resolution preview",
        );
      } finally {
        clearTimeout(timer);
      }
    },
  };
}

// ── 读体：两张失败体 ＋ 一张成功体 ──────────────────────────────────────

/** 失败面三张：图片编辑族三键／边界 `{code,message}`／前置四键（都按结构字段读）。 */
async function readFailure(response: Response, what: string): Promise<MediaEditApiError> {
  let code: string | undefined;
  let hint: string | undefined;
  let message: string | undefined;
  try {
    const body = (await response.json()) as {
      code?: unknown;
      message?: unknown;
      error?: unknown;
      user_message?: unknown;
      hint?: unknown;
    };
    code = typeof body.code === "string" ? body.code : undefined;
    hint = typeof body.hint === "string" ? body.hint : undefined;
    // ★ 优先 `user_message`（能照着做的那句）；再退 `message`（边界体／前置体）；
    // 最后才 `error`（图片编辑族那句壳 `… failed: …` 里也带着原句，但它只是兜底）。
    const userMessage = typeof body.user_message === "string" ? body.user_message : undefined;
    const boundaryMessage = typeof body.message === "string" ? body.message : undefined;
    const errorShell = typeof body.error === "string" ? body.error : undefined;
    const baseMessage = userMessage ?? boundaryMessage ?? errorShell;
    // 有结构化的 `hint` 就一起上屏——卡片只渲染 `message` 一格，
    // 不把"该怎么做"留在一个没人读的字段里。两句都来自后端，不硬编码文案。
    message =
      baseMessage === undefined
        ? hint
        : hint === undefined
          ? baseMessage
          : `${baseMessage} ${hint}`;
  } catch {
    // body 不可解析：走下面的兜底措辞。
  }
  return new MediaEditApiError(
    response.status,
    code,
    message ?? `${what} failed with status ${response.status}`,
    hint,
  );
}

async function readJson(response: Response, what: string): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new MediaEditApiError(
      response.status,
      undefined,
      `${what} response is not valid JSON (status ${response.status})`,
    );
  }
}

function readResult(payload: unknown, status: number, what: string): MediaEditResult {
  const candidate = (typeof payload === "object" && payload !== null ? payload : {}) as {
    ok?: unknown;
    path?: unknown;
    width?: unknown;
    height?: unknown;
    applied_params?: unknown;
    ignored_params?: unknown;
  };
  if (
    candidate.ok !== true ||
    typeof candidate.path !== "string" ||
    typeof candidate.width !== "number" ||
    typeof candidate.height !== "number"
  ) {
    // 形状不对 = 契约破裂：不拿半个回执去当"改好了"。
    throw new MediaEditApiError(
      status,
      undefined,
      `${what} response shape mismatch (status ${status})`,
    );
  }
  return {
    ok: true,
    path: candidate.path,
    width: candidate.width,
    height: candidate.height,
    applied_params: readAppliedParams(candidate.applied_params),
    ignored_params: readIgnoredParams(candidate.ignored_params),
  };
}

/** `applied_params`：只留非空字符串；缺键/坏形状按"没有"处理（旧服务端兼容）。 */
function readAppliedParams(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === "string" && item !== "");
}

/** `ignored_params`：名字 → 非空原因；坏格子丢掉（它们只是上屏文案，不该把成功变失败）。 */
function readIgnoredParams(value: unknown): Record<string, string> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return {};
  const reasons: Record<string, string> = {};
  for (const [name, reason] of Object.entries(value)) {
    if (name !== "" && typeof reason === "string" && reason.trim() !== "") {
      reasons[name] = reason;
    }
  }
  return reasons;
}

// ── 另 11 条的出网小件与读体 ───────────────────────────────────────

/** `move-object` 的图数：**恰 1 条源图**（定稿；两图语义作废）。
 *
 * 后端同一格＝`MOVE_OBJECT_IMAGE_COUNT = 1`（`media_edit.py`）。撤法见
 * `MoveObjectImageBody.image_paths` 的注释。
 */
const MOVE_OBJECT_IMAGE_COUNT = 1;

function isNonEmptyStringArray(value: unknown, minimum: number): value is string[] {
  return Array.isArray(value) && value.length >= minimum && value.every(isNonEmptyString);
}

/** 千分整数框：四个 0–999 的整数（`NormalizedBBoxDto`，`src/server/routers/media_edit.py` 的 `NORMALIZED_BBOX_FIELDS`）。 */
function isNormalizedBBox(value: unknown): value is NormalizedBBox {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  const edgesInRange = (["x1", "y1", "x2", "y2"] as const).every((key) => {
    const edge = candidate[key];
    return (
      typeof edge === "number" &&
      Number.isInteger(edge) &&
      edge >= NORMALIZED_BBOX_MIN &&
      edge <= NORMALIZED_BBOX_MAX
    );
  });
  if (!edgesInRange) return false;
  // 退化框（宽或高为 0）在后端域内闸必 500／400；本地先说清，不浪费一次往返。
  return (
    (candidate.x1 as number) < (candidate.x2 as number) &&
    (candidate.y1 as number) < (candidate.y2 as number)
  );
}

const NORMALIZED_BBOX_MIN = 0;
const NORMALIZED_BBOX_MAX = 999;

/** 控制器级 assert 的本地对应（`src/server/routers/media_edit.py` 的 `_extract_asr_request`）——两个方向都算，同真同假都不发。 */
function assertExactlyOnePath(what: string, body: AsrFileBody): void {
  const hasVideo = isNonEmptyString(body.video_path);
  const hasAudio = isNonEmptyString(body.audio_path);
  if (hasVideo === hasAudio) {
    throw new MediaEditApiError(
      0,
      undefined,
      `${what}：video_path 与 audio_path 必须**恰好**给一条`,
    );
  }
}

function objectOf(payload: unknown): Record<string, unknown> {
  return (typeof payload === "object" && payload !== null ? payload : {}) as Record<string, unknown>;
}

function shapeBroken(what: string, status: number): MediaEditApiError {
  return new MediaEditApiError(status, undefined, `${what} response shape mismatch (status ${status})`);
}

/** `{ok:true, path}`（拼接／嵌音／唇形三条共用）。 */
function readPathResult(payload: unknown, status: number, what: string): MediaEditPathResult {
  const candidate = objectOf(payload);
  if (candidate.ok !== true || typeof candidate.path !== "string") {
    throw shapeBroken(what, status);
  }
  return { ok: true, path: candidate.path };
}

/** 抽音那张**两态体**：`{ok:true,path[,warnings]}`／`{ok:false,error}`——都不是异常。 */
function readExtractAudioResult(payload: unknown, status: number, what: string): ExtractAudioResult {
  const candidate = objectOf(payload);
  if (candidate.ok === false) {
    // 这一格 `error` 必有；缺了就是不认识的体，按形状破裂报。
    if (typeof candidate.error !== "string") throw shapeBroken(what, status);
    return { ok: false, error: candidate.error };
  }
  if (candidate.ok !== true || typeof candidate.path !== "string") throw shapeBroken(what, status);
  const warnings = Array.isArray(candidate.warnings)
    ? candidate.warnings.filter((item): item is string => typeof item === "string")
    : undefined;
  return warnings === undefined
    ? { ok: true, path: candidate.path }
    : { ok: true, path: candidate.path, warnings };
}

function readAsrResult(payload: unknown, status: number, what: string): AsrResult {
  const candidate = objectOf(payload);
  if (candidate.ok !== true || typeof candidate.text !== "string" || !Array.isArray(candidate.segments)) {
    throw shapeBroken(what, status);
  }
  const result: AsrResult = {
    ok: true,
    text: candidate.text,
    segments: candidate.segments as AsrWireSegment[],
  };
  // `provider` 缺省时那个键**整个不在**（`JSON.stringify` 的口径）——照旧。
  if (typeof candidate.provider === "string") result.provider = candidate.provider;
  return result;
}

/** ASR 文件那两条的两态体：`{ok:true,path[,duration]}`／`{ok:false,error[,error_code]}`。 */
function readAsrFileResult(payload: unknown, status: number, what: string): AsrFileResult {
  const candidate = objectOf(payload);
  if (candidate.ok === false) {
    if (typeof candidate.error !== "string") throw shapeBroken(what, status);
    const failure: AsrFileResult = { ok: false, error: candidate.error };
    if (typeof candidate.error_code === "string") failure.error_code = candidate.error_code;
    return failure;
  }
  if (candidate.ok !== true || typeof candidate.path !== "string") throw shapeBroken(what, status);
  const result: AsrFileResult = { ok: true, path: candidate.path };
  if (typeof candidate.duration === "number") result.duration = candidate.duration;
  return result;
}

/** 正有限数（尺寸／倍数）：0、NaN、Infinity 都算坏格子。
 *
 * Why 这么严：预览的整个价值就是"别把没算出来的东西当承诺"——半个回执
 *（缺 `params`／`0×0`）上屏比不显示更糟。
 */
function isPositiveFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value > 0;
}

/** 预览那张两态体：`{ok:true,output_width,output_height,params}`／`{ok:false,error}`。 */
function readSuperResolutionPreviewResult(
  payload: unknown,
  status: number,
  what: string,
): SuperResolutionPreviewResult {
  const candidate = objectOf(payload);
  if (candidate.ok === false) {
    if (typeof candidate.error !== "string") throw shapeBroken(what, status);
    return { ok: false, error: candidate.error };
  }
  const params = objectOf(candidate.params);
  if (
    candidate.ok !== true ||
    !isPositiveFiniteNumber(candidate.output_width) ||
    !isPositiveFiniteNumber(candidate.output_height) ||
    !isPositiveFiniteNumber(params.width) ||
    !isPositiveFiniteNumber(params.height) ||
    !isPositiveFiniteNumber(params.scale)
  ) {
    throw shapeBroken(what, status);
  }
  return {
    ok: true,
    output_width: candidate.output_width,
    output_height: candidate.output_height,
    params: {
      width: params.width,
      height: params.height,
      scale: params.scale,
    },
  };
}

/** 图层拆分那张四键体（缺任一条都算形状破裂——多产物那一路不许拿半个回执当成功）。 */
function readLayerDecomposeResult(
  payload: unknown,
  status: number,
  what: string,
): LayerDecomposeResult {
  const candidate = objectOf(payload);
  if (
    candidate.ok !== true ||
    !Array.isArray(candidate.asset_ids) ||
    !Array.isArray(candidate.node_ids) ||
    typeof candidate.group_id !== "string"
  ) {
    throw shapeBroken(what, status);
  }
  return {
    ok: true,
    asset_ids: candidate.asset_ids as string[],
    node_ids: candidate.node_ids as string[],
    group_id: candidate.group_id,
  };
}

/**
 * 注入点。Why 用 context 而不是把 client 当 prop 传下来：媒体节点是 React Flow 按
 * `nodeTypes` 表渲染的（与 `GenerateClient` / `ExecuteGroupClient` 同一条理由）。
 */
const MediaEditClientContext = createContext<MediaEditClient | null>(null);

export const MediaEditClientProvider = MediaEditClientContext.Provider;

export function useMediaEditClient(): MediaEditClient {
  const injected = useContext(MediaEditClientContext);
  // Why useMemo：没有 provider 时每次 render 现造一个，会让它成为"每次都是新对象"的依赖。
  return useMemo(
    () => injected ?? createMediaEditClient({ baseUrl: DEFAULT_MEDIA_EDIT_BASE_URL }),
    [injected],
  );
}
