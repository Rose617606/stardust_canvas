/** 模型包（0.2.0 第一纵切）—— 前端契约常量与上屏文案。
 *
 * 契约出处（**后端源码是唯一事实**，以源码为准）：
 * - `src/server/routers/comfyui_models.py`：三条路由（status／install／cancel）、
 *   动作头、202/200/409/400/403 语义；
 * - `src/comfyui_backend/model_pack.py` 头注「状态形状」：state／packs／files／operation／error。
 *
 * ## 不造假
 *
 * - 进度只认后端 `operation.progress`（0–1）或 `bytesDone/bytesTotal`；两者都没有就只显示
 *   「正在下载」，**不补百分比**；
 * - 文件「已安装」只认 `installed === true`；`partialBytes > 0` 只说明有断点分片，
 *   **不等于已装**；
 * - 不展示 URL 与绝对路径：status 口本来就不回 URL；本文件也不把 `relativePath` 上屏，
 *   当前文件只显示文件名。
 *
 * ## 错误
 *
 * `{code,message,retryable,phase,at}` → 人话查表；未记录码显示通用标题＋原码，
 * 不把整段 JSON 或 HTTP 状态码当文案。
 */

// ── 三条路由（status／install／cancel，与后端三个同名常量对位）──────────────

export const MODEL_PACK_STATUS_PATH = "/api/runtime/models/status";
export const MODEL_PACK_INSTALL_PATH = "/api/runtime/models/install";
/** 取消当前下载 operation；动作头/JSON 判据同 install（后端 0.2.0 取消进）。
 *  只在 status 里确有活跃 operation 时前端才显示取消按钮。 */
export const MODEL_PACK_CANCEL_PATH = "/api/runtime/models/cancel";

// ── 请求约定 ────────────────────────────────────────────────────────────

/** POST 动作头；与 `comfyui_runtime` 复用同一组判据，缺它或值不为 `1` 时后端 403。 */
export const MODEL_PACK_ACTION_HEADER = "X-Stardust-Runtime-Action";
export const MODEL_PACK_ACTION_HEADER_VALUE = "1";

/** 下载中按 status 轮询的节拍（约定：1–2 秒一档）。 */
export const MODEL_PACK_POLL_INTERVAL_MS = 1_500;

/** 单次请求超时。status 只读快照；install 只回 202/200，不在请求里等下载完成。
 *  Why 15 秒：网关可能正在处理另一条长请求，留一点余量；超时即上屏可重试。 */
export const MODEL_PACK_REQUEST_TIMEOUT_MS = 15_000;

// ── 状态机（后端 `MODEL_STATE_*`）──────────────────────────────────────────

export const MODEL_PACK_STATES = [
  "missing",
  "partial",
  "installed",
  "downloading",
  "cancelled",
  "failed",
  "unknown",
] as const;

export type ModelPackState = (typeof MODEL_PACK_STATES)[number];

/** 状态值白名单校验；后端回了新状态时**响亮失败**（不把未知状态塞给面板）。 */
export function isModelPackState(value: unknown): value is ModelPackState {
  return (
    typeof value === "string" &&
    (MODEL_PACK_STATES as readonly string[]).includes(value)
  );
}

export const MODEL_PACK_STATE_LABELS: Readonly<Record<ModelPackState, string>> = {
  missing: "未安装",
  partial: "部分已安装",
  installed: "已安装",
  downloading: "下载中",
  cancelled: "已取消",
  failed: "安装失败",
  unknown: "状态未知",
};

/** 每个状态一句人话；不承诺后端没保证的事（尤其不把「部分文件」说成「已安装」）。 */
export const MODEL_PACK_STATE_DESCRIPTIONS: Readonly<Record<ModelPackState, string>> = {
  missing: "模型文件还没有下载。点「安装全部」或「继续下载全部」才开始，不会在后台自动下载。",
  partial: "部分文件已下载；继续下载会从断点续传。",
  installed: "所有模型文件都已安装。",
  downloading: "正在按清单顺序下载缺件；完成后状态会自动更新。",
  cancelled: "下载已取消；文件状态以网关回报为准，可以重新安装或继续下载。",
  failed: "上一次下载没有完成；可以重试，已下载的分片会保留。",
  unknown: "暂时无法判断安装状态；通常是模型目录还没有就绪。",
};

// ── 单包／单文件状态（由后端字段推导，不另发请求）──────────────────────────

export type ModelPackUnitState = "installed" | "partial" | "missing" | "unknown";

export const MODEL_PACK_UNIT_STATE_LABELS: Readonly<Record<ModelPackUnitState, string>> = {
  installed: "已安装",
  partial: "部分已装",
  missing: "未安装",
  unknown: "未知",
};

export const MODEL_PACK_FILE_STATE_LABELS: Readonly<Record<ModelPackUnitState, string>> = {
  installed: "已安装",
  partial: "继续下载",
  missing: "未下载",
  unknown: "未知",
};

/** 单文件状态：`installed` 只认 true；`null` 是「后端也不知道」，不许当缺件。 */
export function modelPackFileState(file: ModelPackFile): ModelPackUnitState {
  if (file.installed === true) return "installed";
  if (file.installed === null) return "unknown";
  if ((file.partialBytes ?? 0) > 0) return "partial";
  return "missing";
}

/** 单包状态：有一件已装但并非全装 ⇒ 部分；有一件未知且没有已装 ⇒ 未知。 */
export function modelPackUnitState(pack: ModelPack): ModelPackUnitState {
  if (pack.installed === true) return "installed";
  if (pack.installed === null) return "unknown";
  const states = pack.files.map(modelPackFileState);
  if (states.some((state) => state === "installed")) return "partial";
  if (states.some((state) => state === "partial")) return "partial";
  if (states.some((state) => state === "unknown")) return "unknown";
  return "missing";
}

// ── 包类型／落点类别的可读名 ───────────────────────────────────────────────

export const MODEL_PACK_KIND_LABELS: Readonly<Record<string, string>> = {
  image: "图像",
  video: "视频",
};

export function modelPackKindLabel(kind: string): string {
  return MODEL_PACK_KIND_LABELS[kind] ?? kind;
}

/** 18 个允许落点（后端 `LOCAL_MODEL_SUBDIRS`）的中文名；未记录的按原值显示。 */
export const MODEL_TARGET_SUBDIR_LABELS: Readonly<Record<string, string>> = {
  checkpoints: "主模型",
  configs: "配置",
  loras: "LoRA",
  vae: "VAE",
  text_encoders: "文本编码器",
  diffusion_models: "扩散模型",
  clip_vision: "视觉编码器",
  style_models: "风格模型",
  embeddings: "嵌入",
  diffusers: "Diffusers",
  vae_approx: "VAE 近似",
  controlnet: "ControlNet",
  gligen: "GLIGEN",
  upscale_models: "放大模型",
  hypernetworks: "Hypernetwork",
  photomaker: "PhotoMaker",
  model_patches: "模型补丁",
  audio_encoders: "音频编码器",
};

export function modelTargetSubdirLabel(subdir: string): string {
  return MODEL_TARGET_SUBDIR_LABELS[subdir] ?? subdir;
}

// ── 文件名可读名（知名 starter 文件给专名；未知文件走通用美化）──────────────

/** starter 清单里的十六个知名文件（`packaging/model-packs/starter.json`）。
 *  Why 写死：这些是产品随包固定的模型件，文件名本身对用户不可读；清单换代时
 *  新名字自动回落通用美化，不会因此崩。 */
export const MODEL_PACK_FILE_DISPLAY_NAMES: Readonly<Record<string, string>> = {
  "qwen_image_edit_2511_fp8mixed.safetensors":
    "Qwen-Image-Edit 2511（fp8 mixed）",
  "qwen_2.5_vl_7b_fp8_scaled.safetensors": "Qwen2.5-VL 7B（fp8 scaled）",
  "qwen_image_vae.safetensors": "Qwen-Image VAE",
  "Qwen-Image-Edit-2509-Lightning-4steps-V1.0-bf16.safetensors":
    "Qwen-Image-Edit 2509 Lightning 4 步（bf16）",
  "flux3-image-klein-int8-convrot.safetensors":
    "FLUX3 Klein 主模型（int8 convrot）",
  "qwen3vl_4b_int8_convrot.safetensors": "Qwen3-VL 4B（int8 convrot）",
  "flux2-vae.safetensors": "FLUX2 VAE",
  "minimax_h3_ref2va_pruned_int8_convrot.safetensors":
    "MiniMax H3 Ref2VA（pruned int8 convrot）",
  "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors":
    "Qwen3-VL 32B × MiniMax H3（nvfp4 awq）",
  "minimax_h3_video_vae_fp16.safetensors": "MiniMax H3 视频 VAE（fp16）",
  "minimax_h3_audio_vae_fp32.safetensors": "MiniMax H3 音频 VAE（fp32）",
  "minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors":
    "MiniMax H3 Ref2V Turbo 4 步（bf16）",
  "sd_xl_inpaint_unet_fp16.safetensors": "SDXL 扩图 · UNET",
  "sd_xl_inpaint_vae_fp16.safetensors": "SDXL 扩图 · VAE",
  "sd_xl_clip_l_fp16.safetensors": "SDXL · CLIP-L",
  "sd_xl_clip_g_fp16.safetensors": "SDXL · CLIP-G",
};

const MODEL_FILE_EXTENSION_PATTERN = /\.(?:safetensors|ckpt|pt|pth|bin|gguf|onnx)$/i;
const MODEL_FILE_SEPARATOR_PATTERN = /[_-]+/g;

/** 文件名 → 可读名。未知文件去掉常见权重后缀、下划线换空格；改不出东西就按原值返回。 */
export function modelFileDisplayName(fileName: string): string {
  const trimmed = fileName.trim();
  if (trimmed === "") return fileName;
  const known = MODEL_PACK_FILE_DISPLAY_NAMES[trimmed];
  if (known !== undefined) return known;
  const withoutExtension = trimmed.replace(MODEL_FILE_EXTENSION_PATTERN, "");
  const readable = withoutExtension.replace(MODEL_FILE_SEPARATOR_PATTERN, " ").trim();
  return readable === "" ? trimmed : readable;
}

/** 只取文件名（后端 `operation.currentFile` 是相对路径；绝对路径不上屏）。 */
export function modelFileBaseName(value: string): string {
  const parts = value.split(/[\\/]/);
  const last = parts[parts.length - 1];
  return last === undefined || last === "" ? value : last;
}

// ── 阶段／错误码人话 ──────────────────────────────────────────────────────

export const MODEL_PACK_PHASE_LABELS: Readonly<Record<string, string>> = {
  downloading: "正在下载",
  ready: "完成",
  cancelled: "已取消",
  failed: "失败",
};

/** 未记录阶段按原值返回（诚实：宁可不翻译，也不猜）。 */
export function modelPackPhaseText(phase: string | null): string | null {
  if (phase === null || phase.trim() === "") return null;
  return MODEL_PACK_PHASE_LABELS[phase] ?? phase;
}

/** 后端路由的两个兜底码（`comfyui_models.py` 的 `INTERNAL_ERROR_CODE` 与
 *  `comfyui_runtime.FORBIDDEN_CODE`）；提成常量，免得在查表里写裸串。 */
export const MODEL_PACK_INTERNAL_ERROR_CODE = "MODEL_PACK_INTERNAL_ERROR";
export const MODEL_PACK_FORBIDDEN_CODE = "FORBIDDEN";
export const MODEL_PACK_INTERNAL_FALLBACK_CODE = "INTERNAL_ERROR";
/** 取消不是失败：后端把 operation 收口成 cancelled 时仍会带这个 code 的 error 载荷；
 *  面板在 `state=cancelled` 下必须把它当状态，不当错误卡。 */
export const MODEL_PACK_CANCELLED_ERROR_CODE = "cancelled";

/** 已知稳定码 → 一句可执行的人话。未记录码返回 `null`，由面板显示通用标题＋原码。
 *  Why 不按 HTTP 状态猜：后端明确要求调用方读 `retryable`，不读状态码。 */
export const MODEL_PACK_ERROR_CODE_MESSAGES: Readonly<Record<string, string>> = {
  "invalid-packs": "安装请求里的包名不合法。",
  "unknown-pack": "模型清单里没有这个模型包。",
  "operation-in-progress": "另一个模型包安装正在进行，请等它结束。",
  "already-installed": "这些模型包已经安装完成。",
  "no-active-operation": "当前没有正在进行的下载，无法取消。",
  "nothing-to-cancel": "当前没有正在进行的下载。",
  "not-downloading": "当前没有正在进行的下载，无法取消。",
  "cancel-failed": "取消下载失败；稍后重试。",
  "operation-not-found": "找不到这次下载，可能已经结束。",
  [MODEL_PACK_CANCELLED_ERROR_CODE]: "下载已取消。",
  "models-root-not-absolute": "模型目录必须是绝对路径。",
  "models-root-unavailable": "模型目录不可用。",
  "data-dir-missing": "运行时数据目录还没有就绪。",
  "manifest-missing": "安装包缺少模型清单。",
  "manifest-unreadable": "模型清单读不了。",
  "invalid-manifest": "模型清单格式不对。",
  "unsupported-manifest-version": "模型清单版本不受支持。",
  "duplicate-pack": "模型清单里有重复的包。",
  "duplicate-target": "模型清单里有重复的落点。",
  "invalid-pack-id": "模型清单里的包名不合法。",
  "invalid-pack-kind": "模型清单里的包类型不支持。",
  "invalid-target-subdir": "模型清单里的目录不在允许范围内。",
  "invalid-target-path": "模型落点越出了模型目录。",
  "invalid-file-name": "模型文件名不合法。",
  "invalid-url": "模型下载地址不合法。",
  "unsupported-url-scheme": "模型下载地址的协议不受支持。",
  "invalid-size": "模型清单里的大小不合法。",
  "invalid-sha256": "模型清单里的校验值不合法。",
  "missing-file": "模型文件不存在；重试会重新下载。",
  "size-mismatch": "下载的模型文件大小不对；重试会续传。",
  "download-failed": "模型下载失败；稍后重试。",
  "cooldown-active": "上次下载失败，正在冷却；稍后会自动重试。",
  "commit-failed": "模型文件提交失败；重试会继续。",
  "region-unavailable": "当前区域没有可用的下载地址。",
  "sha256-mismatch": "模型文件校验失败：内容与清单不一致。",
  "target-outside-root": "模型落点越出了模型目录。",
  "target-unwritable": "模型目录不可写。",
  "shutting-down": "模型包服务正在关停；重启程序后再试。",
  "model-download-failed": "模型下载失败。",
  [MODEL_PACK_INTERNAL_ERROR_CODE]: "模型包服务内部错误。",
  [MODEL_PACK_FORBIDDEN_CODE]: "请求被拒绝：缺少模型包动作头。",
  [MODEL_PACK_INTERNAL_FALLBACK_CODE]: "模型包服务内部错误。",
};

/** 查不到人话时，面板用它做标题（原错误码仍单独显示）。 */
export const MODEL_PACK_ERROR_GENERIC = "模型包操作失败";

export function modelPackErrorCodeText(code: string | null): string | null {
  if (code === null || code.trim() === "") return null;
  return MODEL_PACK_ERROR_CODE_MESSAGES[code] ?? null;
}

// ── 状态快照形状（后端 `model_pack.py` 头注）──────────────────────────────

export interface ModelPackErrorInfo {
  readonly code: string;
  readonly message: string;
  readonly retryable: boolean;
  readonly phase: string | null;
  readonly at: string | null;
}

export interface ModelPackFile {
  readonly file: string;
  readonly targetSubdir: string;
  /** 相对落点（`targetSubdir/file`）；**不上屏**，只给面板做防御性读取。 */
  readonly relativePath: string | null;
  readonly sizeBytes: number;
  /** `null`＝后端也不知道（模型根不可用）；不能当成缺件。 */
  readonly installed: boolean | null;
  readonly bytesOnDisk: number | null;
  /** 断点分片的字节数；已装时为 0，未知时为 `null`。 */
  readonly partialBytes: number | null;
  readonly license: string | null;
  readonly sha256: string | null;
  /** 单文件落点错误（例如子目录符号链接越界）；正常时为 `null`。 */
  readonly error: ModelPackErrorInfo | null;
}

export interface ModelPack {
  readonly id: string;
  readonly kind: string;
  readonly label: string;
  readonly fileCount: number;
  readonly totalBytes: number;
  /** `null`＝有文件状态未知，不能把「不知道」算成 0。 */
  readonly installedBytes: number | null;
  readonly missingBytes: number | null;
  readonly installed: boolean | null;
  readonly files: readonly ModelPackFile[];
}

export interface ModelPackOperation {
  readonly operationId: string | null;
  readonly kind: string | null;
  readonly phase: string | null;
  /** 0–1 的比例；后端未给出时为 `null`（面板不合成百分比）。 */
  readonly progress: number | null;
  readonly packIds: readonly string[];
  readonly currentFile: string | null;
  readonly filesTotal: number | null;
  readonly filesDone: number | null;
  readonly bytesTotal: number | null;
  readonly bytesDone: number | null;
  readonly startedAt: string | null;
  readonly finishedAt: string | null;
  readonly error: ModelPackErrorInfo | null;
}

export interface ModelPackStatus {
  readonly schemaVersion: number | null;
  readonly state: ModelPackState;
  readonly packs: readonly ModelPack[];
  readonly totalBytes: number | null;
  readonly installedBytes: number | null;
  readonly missingBytes: number | null;
  readonly operation: ModelPackOperation | null;
  readonly error: ModelPackErrorInfo | null;
  readonly updatedAt: string | null;
}

/** 动作回体（后端 `_action_response`）＋ 幂等空体。 */
export interface ModelPackActionResponse {
  readonly operationId: string | null;
  readonly state: ModelPackState | null;
  /** 202 新受理为 `true`；200 重复/已装为 `false`；空体为 `null`。 */
  readonly accepted: boolean | null;
  readonly operation: ModelPackOperation | null;
}

// ── 上屏文案 ─────────────────────────────────────────────────────────────

/** 偏好页左栏的小节名（与「运行环境」同列）。 */
export const MODEL_PACK_ENTRY_LABEL = "模型包";

export const MODEL_PACK_PANEL_TITLE = "模型包";
export const MODEL_PACK_PANEL_SUBTITLE =
  "图像与视频模型包只在本机下载和使用；这里不会显示下载地址或绝对路径。";

/** P-435 单根提示：模型包装到哪，只看「模型目录」页当前那一个根。 */
export const MODEL_PACK_MODELS_ROOT_HINT =
  "模型包只装到「模型目录」页当前那一个目录；切换目录后已装状态会按新目录重算。";

export const MODEL_PACK_INSTALL_ALL_LABEL = "安装全部";
export const MODEL_PACK_CONTINUE_ALL_LABEL = "继续下载全部";
export const MODEL_PACK_RETRY_ALL_LABEL = "重试安装";
export const MODEL_PACK_INSTALL_PACK_LABEL = "安装此包";
export const MODEL_PACK_CONTINUE_PACK_LABEL = "继续下载";
export const MODEL_PACK_RETRY_PACK_LABEL = "重试";
export const MODEL_PACK_INSTALLED_LABEL = "已安装";
export const MODEL_PACK_DOWNLOADING_LABEL = "下载中…";
export const MODEL_PACK_SUBMITTING_LABEL = "提交中…";
export const MODEL_PACK_WAITING_LABEL = "等待当前下载完成";
export const MODEL_PACK_REFRESH_LABEL = "刷新状态";
export const MODEL_PACK_RETRY_LABEL = "重试";

export const MODEL_PACK_LOADING_LABEL = "正在读取模型包状态…";
export const MODEL_PACK_LOADING_HINT = "只读取本机文件状态，不会开始下载。";
export const MODEL_PACK_LOAD_FAILED = "读取模型包状态失败";
export const MODEL_PACK_REFRESH_FAILED = "状态刷新失败，正在自动重试。";
export const MODEL_PACK_ACCEPTED_HINT = "安装请求已受理；进度以网关回报为准。";
export const MODEL_PACK_EMPTY_PACKS = "模型清单里没有可安装的包。";

export const MODEL_PACK_PROGRESS_LABEL = "下载进度";
export const MODEL_PACK_PROGRESS_UNKNOWN = "正在下载；网关还没有回报百分比。";
export const MODEL_PACK_CURRENT_FILE_LABEL = "当前文件";
export const MODEL_PACK_OPERATION_PACKS_LABEL = "处理中";
export const MODEL_PACK_CANCEL_LABEL = "取消下载";
export const MODEL_PACK_CANCELLING_LABEL = "取消中…";
export const MODEL_PACK_CANCEL_WAITING_LABEL = "等待取消…";
export const MODEL_PACK_CANCEL_ACCEPTED_HINT =
  "取消请求已提交；等网关回报状态，这里不会提前改状态。";

export const MODEL_PACK_FILES_LABEL = "文件";
export const MODEL_PACK_TOTAL_SIZE_LABEL = "总大小";
export const MODEL_PACK_INSTALLED_SIZE_LABEL = "已安装";
export const MODEL_PACK_MISSING_SIZE_LABEL = "待下载";
export const MODEL_PACK_LICENSE_LABEL = "许可证";
export const MODEL_PACK_LICENSE_MISSING = "未标注";
export const MODEL_PACK_PARTIAL_PROGRESS_LABEL = "已下载";

export const MODEL_PACK_ERROR_CODE_LABEL = "错误码";
export const MODEL_PACK_PHASE_LABEL = "阶段";
export const MODEL_PACK_RETRYABLE_YES = "可以重试";
export const MODEL_PACK_RETRYABLE_NO = "不能自动重试";

/** 短文案：文件计数与断点提示。 */
export function modelPackFileSummary(
  installedCount: number,
  fileCount: number,
  partialCount: number,
): string {
  const base = `已安装 ${installedCount}/${fileCount} 件`;
  return partialCount > 0 ? `${base} · ${partialCount} 件有断点` : base;
}

// ── 百分比（只归一后端给的 0–1，不补值）──────────────────────────────────

const PROGRESS_MIN = 0;
const PROGRESS_MAX = 1;
const PERCENT_SCALE = 100;

/** 0–1 比例 → 0–100 整数百分比；`null` 按原值返回（不补 0%）。 */
export function modelPackPercent(progress: number | null): number | null {
  if (progress === null || !Number.isFinite(progress)) return null;
  const clamped = Math.min(PROGRESS_MAX, Math.max(PROGRESS_MIN, progress));
  return Math.round(clamped * PERCENT_SCALE);
}

// 格式化函数复用运行时那份（同一套字节口径；不在本文件写第二份）。
export { formatBytes } from "../runtime/runtimeConstants";
