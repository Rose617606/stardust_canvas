/** E 语音族（B12）—— 路径常量、URL 构造器、回体形状与上屏文案。
 *
 * ## 本族四条口是谁（后端坐标逐条核对；★ 出处一律「路径＋符号名」为主键，行号只作附注——见 CLAUDE.md 第 5 节）
 *
 * | 本文件这条 | 路由 | 出处（py） | 成功码 | 回体 |
 * |---|---|---|---|---|
 * | `VOICES_API_PATH` | `GET /api/speech/voices` | `src/server/routers/voice_isolation.py` 的 `speech_voices_route`（装饰器挂 `VOICES_ROUTE`） | **200** | **裸数组**（云/本地音色条目原样透传） |
 * | `VOICE_CLONE_API_PATH` | `POST /api/speech/voice_clone` | 同件 `voice_clone_route`（挂 `VOICE_CLONE_ROUTE`） | **201** | `{voice_id, demo_audio?, input_sensitive_type?}`（`undefined` 的两格整个键不出现——`voice_clone_route` 成功支的 `response_body`） |
 * | `VOICE_DESIGN_API_PATH` | `POST /api/speech/voice_design` | 同件 `voice_design_route`（挂 `VOICE_DESIGN_ROUTE`） | **201** | `{voice_id, trial_audio_url}`（`voice_design_route` 末行 return） |
 * | `VOICE_ISOLATION_API_PATH` | `POST /api/speech/voice_isolation` | 同件 `voice_isolation_route`（挂 `VOICE_ISOLATION_ROUTE`） | **201** | `{ok, path}`（`voice_isolation_route` 成功支 return） |
 *
 * ★ 非 2xx 一律是两键信封 `{code, message}`（本边界约定）——域内闸码见各路由
 * （`VOICE_ISOLATION_INVALID`／`SPEECH_INVALID`／`FFMPEG_UNAVAILABLE`／`PATH_TRAVERSAL`…）。
 *
 * ## 本族 UI 面（本文件是它们的传输层）
 *
 * | 面 | 位置 | 要点 |
 * |---|---|---|
 * | 音色**搜索**（`GET voices` 的唯一消费者） | TTS 生成卡的「选择音色」浮层 | 搜索框＋语言/口音/性别/年龄四筛选＋试听＋自定义 voice ID 行 |
 * | **人声去噪** | 音频节点工具栏一项（`canvas.voiceIsolate`） | 一键、无表单；文件名由路径派生 `自带- isolated`；≤300s 才可点 |
 * | **音色设计** | 设计节点卡表单 | 音色描述＋试听文本两格、「重新设计音色」提交、结果 voice_id＋复制 |
 * | **音色克隆** | MCP 工具调用（裸注册名 `voice_prepare`；agent 侧名 `hub_voice_prepare` 由 hub 加前缀） | 画布上只有**结果节点卡**（badge 音色克隆＋voice_id＋复制＋usageHint） |
 *
 * ## 与后端的三处对外形状（逐项对 `voice_isolation.py`）
 *
 * - 隔离体**四键**：`audio_path`／`filename`（必填）、`language`／`source_node_id`（可选）——白名单 `VOICE_ISOLATION_FIELDS`，解析 `_extract_voice_isolation_request`；
 * - 声音克隆体**八键**：`audio_path`（必填）＋四个可选字符串＋三个可选布尔——白名单 `VOICE_CLONE_FIELDS`，解析 `_extract_voice_clone_request`；
 * - 设计体**三键**：`prompt`／`preview_text`（必填，后者 ≤500）／`source_node_id`（可选）——白名单 `VOICE_DESIGN_FIELDS`，解析 `_extract_voice_design_request`。
 */

import { mediaFileUrl } from "../api/mediaUrl";
// P-131：试听音频也是**工作区相对路径**——同名文件跨工作区不许共用浏览器缓存键。
import { getWorkspaceCacheTag } from "../api/workspaceTag";

// ── 端点常量（`/` 开头 ⇒ 契约对账要求落在真请求点上；只准住在客户端模块）──

/** `GET /api/speech/voices`。 */
export const VOICES_API_PATH = "/api/speech/voices";

/**
 * `POST /api/speech/voice_clone`——唯一调用方＝MCP 工具侧客户端（网关侧路由）。
 */
export const VOICE_CLONE_API_PATH = "/api/speech/voice_clone";

/** `POST /api/speech/voice_design`。 */
export const VOICE_DESIGN_API_PATH = "/api/speech/voice_design";

/** `POST /api/speech/voice_isolation`。 */
export const VOICE_ISOLATION_API_PATH = "/api/speech/voice_isolation";

// ── URL 构造器（形状 C：`doFetch(构造器(...), { method })`）──────────────

export function voicesPath(baseUrl: string): string {
  return `${baseUrl}${VOICES_API_PATH}`;
}

export function voiceClonePath(baseUrl: string): string {
  return `${baseUrl}${VOICE_CLONE_API_PATH}`;
}

export function voiceDesignPath(baseUrl: string): string {
  return `${baseUrl}${VOICE_DESIGN_API_PATH}`;
}

export function voiceIsolationPath(baseUrl: string): string {
  return `${baseUrl}${VOICE_ISOLATION_API_PATH}`;
}

// ── 请求体键（snake_case 与后端 DTO 同名）──────────────────────────────

export const VOICE_AUDIO_PATH_KEY = "audio_path";
export const VOICE_FILENAME_KEY = "filename";
export const VOICE_PROMPT_AUDIO_PATH_KEY = "prompt_audio_path";
export const VOICE_PROMPT_TEXT_KEY = "prompt_text";
export const VOICE_DEMO_TEXT_KEY = "demo_text";
export const VOICE_DEMO_MODEL_KEY = "demo_model";
export const VOICE_NEED_NOISE_REDUCTION_KEY = "need_noise_reduction";
export const VOICE_NEED_VOLUME_NORMALIZATION_KEY = "need_volume_normalization";
export const VOICE_AIGC_WATERMARK_KEY = "aigc_watermark";
export const VOICE_PROMPT_KEY = "prompt";
export const VOICE_PREVIEW_TEXT_KEY = "preview_text";

// ── 回体形状（对后端核对；空值格一律可缺）──────────────────────────────

/**
 * 音色条目（云/本地两轨原样透传；公开八键＝本仓 MCP 工具的同名口径
 * MCP 工具层 `media_v2` 的 `PUBLIC_VOICE_KEYS`，逐键同）。
 * `voice_id`／`name` 是两轨都保证的键（本地 TTS worker `tts_local` 的 `voices` 路由
 * 回 `{voice_id,name,language,gender}`）；其余可缺。
 */
export interface VoiceInfo {
  voice_id: string;
  name: string;
  language?: string;
  gender?: string;
  age?: string;
  accent?: string;
  description?: string;
  /** 试听音频（云端是 URL；本地轨没有这一格 ⇒ 无试听钮）。 */
  sample_audio?: string;
}

/** `voice_clone` 回体三键（`voice_clone_route` 成功支；后两格可缺）。 */
export interface VoiceCloneResult {
  voice_id: string;
  demo_audio?: string;
  input_sensitive_type?: unknown;
}

/** `voice_design` 回体两键（`voice_design_route` 末行 return）。 */
export interface VoiceDesignResult {
  voice_id: string;
  trial_audio_url: string;
}

/** `voice_isolation` 回体两键（`voice_isolation_route` 成功支 return）。 */
export interface VoiceIsolationResult {
  ok: boolean;
  /** 分离产物的工作区相对 POSIX 路径。 */
  path: string;
}

// ── 隔离落点文件名 ──

/**
 * 文件名派生：按 `/` 切分取末段、去扩展名，体里发 `` `${baseName}-isolated` ``。
 * 含 `?? "audio"` 回落：`pop()` 给出空串是虚值，`?.` 链不折——空串照样走 `??` 的判据。
 */
export function isolatedFilename(audioPath: string): string {
  const popped = audioPath.split("/").pop();
  const stripped = popped === undefined ? undefined : popped.replace(/\.[^.]+$/, "");
  const baseName = stripped ? stripped : "audio";
  return `${baseName}-isolated`;
}

// ── 上屏文案（中文档）─────────────────────

/** 音色页签/入口的字（本仓合成）。
 * ★ `VoiceEntry.tsx` **已删除**。
 * ★ 音色从模型台迁入素材库——本常量的现役消费＝
 * `shell/pages/AssetsPage.tsx` 的「音色」页签（第五页签）。 */
export const VOICE_ENTRY_LABEL = "音色"; // 中文档

/** 面板标题与副题（本仓自造，#31 第四节）。 */
export const VOICE_PANEL_TITLE = "音色";
export const VOICE_PANEL_SUBTITLE =
  "音色库浏览与试听／从音频克隆／按描述设计／人声去噪。";

/** 四节标题（音色库／克隆／设计＝本仓自造或节点名；人声去噪＝动作名）。 */
export const VOICE_LIBRARY_SECTION_TITLE = "音色库"; // 本仓自造
export const VOICE_CLONE_SECTION_TITLE = "音色克隆"; // 节点名
export const VOICE_DESIGN_SECTION_TITLE = "音色设计"; // 节点名

/** 音色库文案。 */
export const VOICE_SEARCH_PLACEHOLDER = "输入音色名称搜索";
export const VOICE_EMPTY_TEXT = "没有匹配的音色";
/** 四筛选的显示名（次序：language→accent→gender→age）。 */
export const VOICE_FILTER_LABELS = ["语言", "口音", "性别", "年龄"] as const;
/** 筛选"全部"档（空值＝不过滤，带一颗 × 清除钮）。 */
export const VOICE_FILTER_ALL_LABEL = "全部"; // 本仓自造（native-select 的空值档）
/** P-35：语音源不提供某几个筛选时的一行说明——**按实际隐藏项列标签**。
 *
 * Why 不写成固定句「口音/年龄」：将来若只缺一个（有口音没年龄），固定句会把
 * 有数据的那个也说没，是假话；标签来自 `filterOptions` 的 `label`，缺谁点谁。 */
export function voiceFilterUnavailableText(labels: readonly string[]): string {
  return `当前语音源不提供${labels.join("、")}筛选`;
}
/** 自定义行前缀（文案；半角 `voice ID`＋全角冒号）。 */
export const VOICE_USE_CUSTOM_PREFIX = "使用自定义 voice ID：";
export const VOICE_USE_CUSTOM_HINT =
  "将当前填写的内容当作自定义 voice ID 使用（克隆得到的 hub_…、设计得到的 ttv_… 都算）";
export const VOICE_LOADING_TEXT = "音色加载中…"; // 本仓自造
export const VOICE_LOAD_FAILED_TITLE = "音色列表拉取失败"; // 本仓自造

/** 复制（声音克隆卡与设计卡两处同值，文案）。 */
export const VOICE_COPY_LABEL = "复制";
export const VOICE_COPIED_LABEL = "已复制";
export const VOICE_COPY_HINT = "把这段 voice_id 复制下来"; // 卡片上的 title

/** usageHint（声音克隆结果旁，文案；本仓对端＝agent 的 MCP 工具）。 */
export const VOICE_CLONE_USAGE_HINT =
  "复制 voice_id 后，可在对话中要求生成 TTS 时指定此音色，也可继续在 MCP 工具调用中复用。";

/** 路径输入两行（本仓自造：节点带 path／对话框选文件，不收路径字符串）。 */
export const VOICE_AUDIO_PATH_LABEL = "音频路径";
export const VOICE_AUDIO_PATH_PLACEHOLDER = "工作区相对路径（如 audio/voice.mp3）";
export const VOICE_AUDIO_PATH_REQUIRED = "请先填音频路径"; // 本仓自造（见 ArchivePanel 的做法）

/** 人声去噪（文案）。 */
export const VOICE_ISOLATE_LABEL = "人声去噪";
export const VOICE_ISOLATE_RUNNING = "正在去噪…";
export const VOICE_ISOLATE_OVER_LIMIT = "音频超过 300 秒时不能去噪";
export const VOICE_ISOLATE_FAILED_TITLE = "人声去噪未成功";
/** 说明行（本仓自造：本面无节点可读时长 ⇒ 改为常驻说明，闸仍在服务端）。 */
export const VOICE_ISOLATE_HINT = "每个文件不超过 300 秒、500MB；一旦超限，服务端会拦截并返回原因。";

/** 克隆文案（动作钮＝"克隆音色"；失败标题本仓自造）。 */
export const VOICE_CLONE_ACTION_LABEL = "克隆音色"; // 中文档
export { VOICE_CLONE_FAILED_TITLE } from "./voiceCopy";
export const VOICE_CLONE_HINT =
  "从一段音频克隆出可复用的 voice_id（本地轨不支持，云轨才可用）。"; // 本仓自造
export const VOICE_CLONE_PROMPT_AUDIO_LABEL = "提示音频路径"; // 本仓自造（DTO `prompt_audio_path`）
export const VOICE_CLONE_PROMPT_TEXT_LABEL = "提示文本"; // 本仓自造（DTO `prompt_text`）
export const VOICE_CLONE_DEMO_TEXT_LABEL = "试听文本"; // 文案同设计卡
export const VOICE_CLONE_DEMO_MODEL_LABEL = "试听模型"; // 本仓自造（DTO `demo_model`）
export const VOICE_CLONE_DEMO_MODEL_PLACEHOLDER = "填 speech-2.8-hd 这类模型名"; // 缺省值出处
export const VOICE_CLONE_FIELD_HINTS: readonly [string, string, string] = [
  "噪声抑制",
  "音量归一",
  "AIGC 水印",
]; // 本仓自造（DTO 三个布尔）

// ── 录制样本（P-36b/c：capture → preview → confirm/re-record → save）──────
//
// Why 这些字是本仓自造：录音面是新增的（音色克隆的唯一调用方是 agent 的
// MCP 工具，见本文件头注）；「录一段样本」是声音克隆表单的前置步骤。
// 文案口径照本面板既有做法：动作钮动词化、失败给标题＋原句、进行中一句话。

// ★ P-303 v3：下面五句用户可见文案里的「素材库」随页名改「资产」
//   （页名由「素材库」改名「资产」；「资产」是页名，不造新词）。
export const VOICE_CLONE_RECORD_TITLE = "录制样本";
export const VOICE_CLONE_RECORD_HINT =
  "先录一段干净的人声当克隆样本；试听满意后再确认，随后存进资产。";
export const VOICE_CLONE_RECORD_START_LABEL = "开始录制";
export const VOICE_CLONE_RECORD_STOP_LABEL = "停止";
export const VOICE_CLONE_RECORD_RERECORD_LABEL = "重录";
export const VOICE_CLONE_RECORD_USE_LABEL = "使用这段";
export const VOICE_CLONE_RECORD_REQUESTING = "麦克风权限正在申请中…";
export const VOICE_CLONE_RECORDING_LABEL = "录制中…";
export const VOICE_CLONE_RECORD_SAVING = "正在转成 WAV 并存进资产…";
export const VOICE_CLONE_RECORD_SAVED = "已保存到资产";
export const VOICE_CLONE_RECORD_SAVE_FAILED_TITLE = "保存到资产失败";
export const VOICE_CLONE_RECORD_CONVERT_FAILED_TITLE = "录音转码失败";
/** 文件已落工作区、但资产中心入册失败时的前缀（`UploadedFile.enrollError`）。 */
export const VOICE_CLONE_RECORD_ENROLL_FAILED_PREFIX =
  "文件已写进工作区，但登记到资产时失败：";
export const VOICE_CLONE_RECORD_CONFIRM_REQUIRED =
  "请先确认这段录制（点「使用这段」）再提交克隆。";

// ── ★ P-116（A 案，与 P-36 方案一致）：录制样本的时长门槛 ───────────
// Why 需要下限：克隆样本太短（<10s）人声特征不足，云端克隆质量不可用；
// Why 需要上限：前端录制不该无限跑（占麦克风、无限攒内存），到 60s 自动停止进预览。
/** 允许确认/保存的最短录制时长（秒）。 */
export const VOICE_CLONE_RECORD_MIN_SECONDS = 10;
/** 自动停止录音的上限（秒）。 */
export const VOICE_CLONE_RECORD_MAX_SECONDS = 60;
/** 录制中到达下限后的提示（不用再数倒计时）。 */
export const VOICE_CLONE_RECORD_READY_HINT = `录够 ${VOICE_CLONE_RECORD_MIN_SECONDS} 秒了，现在可以停下来确认。`;
/** 到达上限自动停止后的可见说明（让用户知道"为什么自己停了"）。 */
export const VOICE_CLONE_RECORD_AUTO_STOPPED = `录音碰到 ${VOICE_CLONE_RECORD_MAX_SECONDS} 秒上限，已自动停下。`;

/** 不足下限时的倒计时提示（「再录 X 秒（至少 N 秒）」）。
 *  X 取**整秒向上取整**：剩余 0.4 秒也要说"再录 1 秒"，不能说"再录 0 秒"。 */
export function voiceRecordingShortHint(remainingSeconds: number): string {
  const safeRemaining =
    Number.isFinite(remainingSeconds) && remainingSeconds > 0
      ? Math.ceil(remainingSeconds)
      : VOICE_CLONE_RECORD_MIN_SECONDS;
  return `还差一点：再录 ${safeRemaining} 秒（至少 ${VOICE_CLONE_RECORD_MIN_SECONDS} 秒），够了即可确认`;
}
export const VOICE_CLONE_RECORD_UNSUPPORTED =
  "当前浏览器不支持录音（缺少麦克风接口或 MediaRecorder）。";
export const VOICE_CLONE_RECORD_PERMISSION_DENIED =
  "麦克风权限被拒绝，请在浏览器设置中允许访问麦克风后重试。";
export const VOICE_CLONE_RECORD_NO_DEVICE = "没有找到可用的麦克风设备。";
export const VOICE_CLONE_RECORD_EMPTY = "没有录到声音，请重新录制。";
export const VOICE_CLONE_RECORD_START_FAILED_TITLE = "录音启动失败";
/** 上传落盘的文件名前缀（时间戳由调用方补，避免同名覆盖）。 */
export const VOICE_CLONE_RECORD_FILE_PREFIX = "voice-sample";
/** 录音 MIME 判不出来的兜底（MediaRecorder 在 Chromium 系的缺省产物）。 */
export const VOICE_CLONE_RECORD_FALLBACK_MIME = "audio/webm";
/** 上传格式：云端声音克隆白名单 mp3/m4a/wav 里的唯一可前端产出者。 */
export const VOICE_CLONE_RECORD_WAV_MIME = "audio/wav";
export const VOICE_CLONE_RECORD_WAV_EXTENSION = "wav";

/** 启动录音的外部输入错误 → 中文人话。按 `DOMException.name` 分档，其余带原句。 */
export function voiceRecordingErrorText(error: unknown): string {
  const name =
    typeof error === "object" && error !== null && "name" in error
      ? String((error as { name: unknown }).name)
      : "";
  if (name === "NotAllowedError" || name === "SecurityError") {
    return VOICE_CLONE_RECORD_PERMISSION_DENIED;
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return VOICE_CLONE_RECORD_NO_DEVICE;
  }
  const message = error instanceof Error ? error.message : String(error);
  return `${VOICE_CLONE_RECORD_START_FAILED_TITLE}：${message}`;
}

/**
 * 录制文件名：**录制容器 → 统一 `.wav`**。
 *
 * Why 不再按 MIME 分扩展名：Chromium 的 MediaRecorder 出 `audio/webm`，而云端声音克隆
 * 只收 mp3/m4a/wav（`src/canvas/tts_cloud.py` 的 `CLOUD_TTS_VOICE_CLONE_EXT_TO_MIME`）
 * ⇒ 上传前一律转成 16-bit PCM WAV（`wavEncoder.ts` 的 `convertRecordingToWav`），
 * 文件名必须跟真实字节一致，不能继续用录制容器的扩展名。
 * 时间戳避免同名上传被后端 `(1)` 改写成不可预期的路径。
 */
export function voiceRecordingFileName(_containerBlob: Blob, timestamp: number): string {
  return `${VOICE_CLONE_RECORD_FILE_PREFIX}-${timestamp}.${VOICE_CLONE_RECORD_WAV_EXTENSION}`;
}

/** 录制计时显示 `mm:ss`（面板里只显示计时，不做精确到毫秒的分析）。 */
export function formatRecordingDuration(totalSeconds: number): string {
  const safeSeconds = Number.isFinite(totalSeconds) && totalSeconds > 0 ? Math.floor(totalSeconds) : 0;
  const minutes = Math.floor(safeSeconds / 60);
  const seconds = safeSeconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

/** 设计文案（动作钮＝本仓自造两字重排，见 `VoicePanel` 头注）。 */
export const VOICE_DESIGN_DESCRIPTION_LABEL = "音色描述";
export const VOICE_DESIGN_DESCRIPTION_PLACEHOLDER =
  "示例：成年男声，低沉温暖，语速略慢，带一点北京口音";
export const VOICE_DESIGN_TRIAL_TEXT_LABEL = "试听文本";
export const VOICE_DESIGN_TRIAL_TEXT_PLACEHOLDER = "示例：嗨，今天天气挺好的";
export const VOICE_DESIGN_MISSING_FIELDS = "音色描述与试听文本均为必填。";
export const VOICE_DESIGN_FAILED_TITLE = "音色设计未成功，请重试。";
export const VOICE_DESIGN_ACTION_LABEL = "设计音色"; // 本仓自造

/** 结果行（两卡共用，文案）：voice_id 标签＋试听标签。 */
export const VOICE_RESULT_VOICE_ID_LABEL = "voice_id"; // 克隆卡与设计卡共用
export const VOICE_RESULT_AUDIO_LABEL = "试听"; // 本仓自造（两卡上音频直接播放，无标签）

/** 两条进行中（本仓自造，形制照既有「去噪中...」）。 */
export const VOICE_CLONE_RUNNING = "克隆中…";
export const VOICE_DESIGN_RUNNING = "设计中…";

// ── 试听 URL（云轨回 URL、本地/下载支回工作区路径——两格都吃）────────────

/**
 * 试听音频的 src：`http(s)://` 开头原样用（云轨 `trial_audio_url` 下载失败时就是 URL，
 * `src/canvas/tts_cloud.py` 的 `CloudTtsSynthesizer.design_voice`）；其余按工作区相对路径走
 * `/files/{path}`（同 `nodes/MediaNode.tsx` 的 `mediaFileUrl(path)`）。
 *
 * ★ P-131：相对路径那一支带上**当前工作区标记**（`api/workspaceTag.ts`）——两个工作区里
 * 同名音频文件否则会拼出同一个 URL、浏览器缓存串。标记没有就保持旧形状。
 */
export function voiceAudioUrl(value: string, baseUrl: string): string {
  if (/^https?:\/\//i.test(value)) return value;
  return mediaFileUrl(value, baseUrl, getWorkspaceCacheTag());
}
