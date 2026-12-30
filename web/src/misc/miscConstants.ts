/** 杂项面板与相关客户端共用的常量、类型与纯函数：界面语言偏好、HEIC 预览判据、
 * 网页媒体下载（yt-dlp）的取值集与请求体组装。
 *
 * 这里是这些值的单一事实源：端点、取值集或上屏文案一变，客户端请求与面板会同时变，
 * 除契约变更外不要动。
 */

import type { WebMediaRequest } from "./miscApi";

// ── 端点常量 ───────────────────────────────────────────────────────────

/** 语言偏好写入端点。 */
export const I18N_LANG_API_PATH = "/api/i18n/lang";

/** HEIC → JPEG 预览端点。 */
export const HEIC_PREVIEW_API_PATH = "/api/media/heic-preview";

/** 网页媒体下载端点。 */
export const WEB_MEDIA_API_PATH = "/api/web-media/yt-dlp";

// ── URL 构造器 ─────────────────────────────────────────────────────────

export function i18nLangPath(baseUrl: string): string {
  return `${baseUrl}${I18N_LANG_API_PATH}`;
}

/** 文件名进 `?filename=` 前做 URI 编码。 */
export function heicPreviewPath(baseUrl: string, filename: string): string {
  return `${baseUrl}${HEIC_PREVIEW_API_PATH}?filename=${encodeURIComponent(filename)}`;
}

export function webMediaPath(baseUrl: string): string {
  return `${baseUrl}${WEB_MEDIA_API_PATH}`;
}

// ── 界面语言 ───────────────────────────────────────────────────────────

export const I18N_LANG_UI_OPTIONS = [
  { value: "zh", label: "中文" },
  { value: "en", label: "English" },
] as const;

/** 面板缺省档：本仓界面为中文。 */
export const I18N_LANG_DEFAULT_UI_VALUE = "zh";

/** 界面语言值域（由选项表推出，不另写一份）。 */
export type I18nLangUiValue = (typeof I18N_LANG_UI_OPTIONS)[number]["value"];

/** 实际界面语言；本版本没有 i18n 字符串层，勾选态不能跟着偏好走。 */
export const I18N_LANG_EFFECTIVE_UI_VALUE: I18nLangUiValue = "zh";

/** 本版本真正可切换到的界面语言集合。 */
const UI_AVAILABLE_LANGUAGE_VALUES: ReadonlySet<I18nLangUiValue> = new Set<I18nLangUiValue>([
  I18N_LANG_EFFECTIVE_UI_VALUE,
]);

export function isUiLanguageAvailable(value: I18nLangUiValue): boolean {
  return UI_AVAILABLE_LANGUAGE_VALUES.has(value);
}

// ── 工具层：语言映射与文件名判据 ───────────────────────────────────────

/** 网关语言标签别名：只有中文要换成 BCP 47 的 `zh-Hans`。 */
const STARDUST_LANG_ALIASES: ReadonlyMap<string, string> = new Map<string, string>([["zh", "zh-Hans"]]);

/** 界面语言值 → 网关语言标签：别名表优先，未登记的原样透传；空值回空串。 */
export function toStardustLang(locale: string): string {
  if (!locale) return "";
  return STARDUST_LANG_ALIASES.get(locale) ?? locale;
}

/** HEIC 家族的两个扩展名。 */
const HEIC_EXTENSION_NAMES = ["heic", "heif"] as const;

/** 对外的 HEIC 扩展名集合（由 `HEIC_EXTENSION_NAMES` 派生）。 */
export const HEIC_EXTENSIONS: ReadonlySet<string> = new Set(HEIC_EXTENSION_NAMES);

/** 剥掉文件名里的查询串与片段：先在第一个 `?` 处截断，再在剩余部分找第一个 `#`。 */
function stripFilenameSuffix(filename: string): string {
  let clean = filename;
  const queryIndex = clean.indexOf("?");
  if (queryIndex !== -1) clean = clean.slice(0, queryIndex);
  const fragmentIndex = clean.indexOf("#");
  if (fragmentIndex !== -1) clean = clean.slice(0, fragmentIndex);
  return clean;
}

/** 末个 `.` 之后的那一段；组 1 是点后内容，只在存在点时命中。 */
const EXTENSION_AFTER_LAST_DOT = /\.([^.]*)$/;

/**
 * 取文件名末段并折成小写。
 *
 * 保留"无点 ⇒ 整名即扩展名"的既有口径（`"heic"` → `"heic"`，因此
 * `isHeicFilename("heic")` 为真）——这是可观察行为，不是笔误。
 */
export function extensionFromFilename(filename: string): string {
  const clean = stripFilenameSuffix(filename);
  const matched = EXTENSION_AFTER_LAST_DOT.exec(clean);
  const extension = matched === null ? clean : matched[1];
  return extension.toLowerCase();
}

/** 是否 HEIC 家族文件名（大小写不敏感，先剥查询串/片段）。 */
export function isHeicFilename(filename: string): boolean {
  const extension = extensionFromFilename(filename);
  return HEIC_EXTENSIONS.has(extension);
}

/** 本地门的拒绝原始文案，与服务端 400 文案一致。 */
export const ONLY_HEIC_MESSAGE = "只能转换 HEIC/HEIF 格式的文件";

// ── yt-dlp 取值集 ──────────────────────────────────────────────────────

export const WEB_MEDIA_OPERATIONS = [
  "inspect",
  "download_video",
  "download_audio",
  "download_subtitles",
  "download_thumbnail",
] as const;

export type WebMediaOperation = (typeof WEB_MEDIA_OPERATIONS)[number];

/** 视频质量档；空值档由表单另表示为"不发键"。 */
export const VIDEO_QUALITY_OPTIONS = ["best", "2160p", "1080p", "720p", "480p"] as const;

/** 视频容器与缺省值。 */
export const VIDEO_CONTAINER_OPTIONS = ["mp4", "mkv", "webm"] as const;
export const DEFAULT_VIDEO_CONTAINER = "mp4";

/** 音频容器与缺省值。 */
export const AUDIO_CONTAINER_OPTIONS = ["mp3", "m4a", "wav"] as const;
export const DEFAULT_AUDIO_CONTAINER = "m4a";

/** 字幕格式与缺省值。 */
export const SUBTITLE_FORMAT_OPTIONS = ["srt", "vtt"] as const;
export const DEFAULT_SUBTITLE_FORMAT = "srt";

/** 播放列表档。 */
export const PLAYLIST_MODE_OPTIONS = ["single", "all"] as const;
export type PlaylistMode = (typeof PLAYLIST_MODE_OPTIONS)[number];

/** 列表条数范围与缺省值。 */
export const MAX_ITEMS_MIN = 1;
export const MAX_ITEMS_MAX = 50;
export const DEFAULT_PLAYLIST_MAX_ITEMS = 20;

// ── 请求体键 ───────────────────────────────────────────────────────────

export const WEB_MEDIA_TYPE_KEY = "type";
export const WEB_MEDIA_URL_KEY = "url";
export const WEB_MEDIA_QUALITY_KEY = "quality";
export const WEB_MEDIA_FORMAT_ID_KEY = "format_id";
export const WEB_MEDIA_CONTAINER_KEY = "container";
export const WEB_MEDIA_SUBTITLE_LANGUAGES_KEY = "subtitle_languages";
export const WEB_MEDIA_SUBTITLE_FORMAT_KEY = "subtitle_format";
export const WEB_MEDIA_INCLUDE_AUTO_SUBTITLES_KEY = "include_auto_subtitles";
export const WEB_MEDIA_PLAYLIST_MODE_KEY = "playlist_mode";
export const WEB_MEDIA_MAX_ITEMS_KEY = "max_items";

// ── 表单状态与请求体组装 ───────────────────────────────────────────────

export interface WebMediaFormState {
  type: WebMediaOperation;
  url: string;
  /** 视频质量档；空串＝缺省（不发键）。 */
  quality: string;
  formatId: string;
  videoContainer: string;
  audioContainer: string;
  /** 逗号分隔的字幕语言列表。 */
  subtitleLanguages: string;
  subtitleFormat: string;
  includeAutoSubtitles: boolean;
  playlistMode: PlaylistMode;
  /** 数字框原始串；空串＝缺省（不发键，仅 `all` 档有意义）。 */
  maxItems: string;
}

export const WEB_MEDIA_DEFAULT_FORM: WebMediaFormState = {
  type: "inspect",
  url: "",
  quality: "",
  formatId: "",
  videoContainer: DEFAULT_VIDEO_CONTAINER,
  audioContainer: DEFAULT_AUDIO_CONTAINER,
  subtitleLanguages: "",
  subtitleFormat: DEFAULT_SUBTITLE_FORMAT,
  includeAutoSubtitles: false,
  playlistMode: "single",
  maxItems: String(DEFAULT_PLAYLIST_MAX_ITEMS),
};

/** 逗号切分＋逐段 trim＋去空。
 *
 * 用显式循环而不是函数链：空段（连续逗号、收尾逗号）是常态输入，
 * 逐段判空再收集让"哪些段被丢掉"一眼可见。
 */
export function parseSubtitleLanguages(text: string): string[] {
  const languages: string[] = [];
  for (const part of text.split(",")) {
    const trimmedPart = part.trim();
    if (trimmedPart !== "") {
      languages.push(trimmedPart);
    }
  }
  return languages;
}

/**
 * 表单 → 请求体：只发与当前操作相关的键。
 *
 * 缺省口径与后端同一口径：quality 空串不发（等同 best）；container 恒发；
 * max_items 空串不发（后端在 all 档补缺省 20）。
 */
export function buildWebMediaRequest(form: WebMediaFormState): WebMediaRequest {
  const request: WebMediaRequest = {
    type: form.type,
    url: form.url.trim(),
    playlist_mode: form.playlistMode,
  };
  if (form.type === "download_video") {
    if (form.quality !== "") request.quality = form.quality;
    if (form.formatId.trim() !== "") request.format_id = form.formatId.trim();
    request.container = form.videoContainer;
  } else if (form.type === "download_audio") {
    if (form.formatId.trim() !== "") request.format_id = form.formatId.trim();
    request.container = form.audioContainer;
  } else if (form.type === "download_subtitles") {
    const languages = parseSubtitleLanguages(form.subtitleLanguages);
    if (languages.length > 0) request.subtitle_languages = languages;
    request.subtitle_format = form.subtitleFormat;
    if (form.includeAutoSubtitles) request.include_auto_subtitles = true;
  }
  if (form.playlistMode === "all" && form.maxItems.trim() !== "") {
    const parsed = Number(form.maxItems.trim());
    // 非数字也发原串：让服务端的范围校验说话，前端不替它猜。
    request.max_items = Number.isNaN(parsed)
      ? (form.maxItems.trim() as unknown as number)
      : parsed;
  }
  return request;
}

// ── 上屏文案 ───────────────────────────────────────────────────────────

export const MISC_ENTRY_LABEL = "其他设置";
export const MISC_PANEL_TITLE = "其他设置";
export const MISC_PANEL_SUBTITLE = "这一页管三件事：显示语言、HEIC 图片查看和在线媒体取回。";

export const MISC_LANGUAGE_SECTION_TITLE = "显示语言";
export const MISC_LANGUAGE_LABEL = "语种";
export const MISC_LANGUAGE_DESC = "由它决定界面文字用哪种语言";
export const MISC_LANGUAGE_APPLY_LABEL = "保存这项选择";
export const MISC_LANGUAGE_FAILED_PREFIX = "语言设置没能更新";
/** 状态行只承诺"记下偏好"，不承诺界面翻转。 */
export const MISC_LANGUAGE_RECORDED_PREFIX = "已经记下：";
/** 状态行尾注：界面实际不会随语言档变化。 */
export const MISC_LANGUAGE_STATUS_SUFFIX = "（界面仍为中文）";
/** English 档的可见说明。 */
export const MISC_LANGUAGE_UI_UNAVAILABLE_NOTE = "（这一版的界面只有中文）";
export const MISC_LANGUAGE_HINT =
  "这里没有 i18n 字符串层，语言值只是写进网关的偏好；所以当前界面固定为中文，选 English 也只算一次记录，界面不会跟着变。";

export const MISC_HEIC_SECTION_TITLE = "HEIC 预览";
export const MISC_HEIC_PICK_LABEL = "挑一张 HEIC 图片";
export const MISC_HEIC_HINT = "这张图会先由网关转码成 JPEG，然后再显示出来。";
export const MISC_HEIC_OK_PREFIX = "转换好了：";
export const MISC_HEIC_FAILED_PREFIX = "没能预览：";

export const MISC_WEB_MEDIA_SECTION_TITLE = "网页媒体下载";
export const MISC_WEB_MEDIA_HINT =
  "只看信息时，会读出标题、时长、格式表这些元数据；要拿到文件时，则把它取回工作区。";
export const MISC_WEB_MEDIA_TYPE_LABEL = "动作";
export const MISC_WEB_MEDIA_URL_LABEL = "URL";
export const MISC_WEB_MEDIA_URL_PLACEHOLDER = "https://…";
export const MISC_WEB_MEDIA_QUALITY_LABEL = "画质档位";
export const MISC_WEB_MEDIA_QUALITY_DEFAULT_LABEL = "默认";
export const MISC_WEB_MEDIA_FORMAT_ID_LABEL = "格式编号";
export const MISC_WEB_MEDIA_CONTAINER_LABEL = "容器";
export const MISC_WEB_MEDIA_SUBTITLE_LANGUAGES_LABEL = "字幕语种";
export const MISC_WEB_MEDIA_SUBTITLE_LANGUAGES_PLACEHOLDER = "zh-CN, en";
export const MISC_WEB_MEDIA_SUBTITLE_FORMAT_LABEL = "字幕类型";
export const MISC_WEB_MEDIA_INCLUDE_AUTO_LABEL = "自动字幕一并获取";
export const MISC_WEB_MEDIA_PLAYLIST_MODE_LABEL = "列表范围";
export const MISC_WEB_MEDIA_PLAYLIST_SINGLE_LABEL = "仅这一条";
export const MISC_WEB_MEDIA_PLAYLIST_ALL_LABEL = "全部条目";
export const MISC_WEB_MEDIA_MAX_ITEMS_LABEL = "条数上限";
export const MISC_WEB_MEDIA_SUBMIT_LABEL = "开始";
export const MISC_WEB_MEDIA_RUNNING = "正在处理…";
export const MISC_WEB_MEDIA_URL_REQUIRED = "URL 还没填";
export const MISC_WEB_MEDIA_OK_PREFIX = "后端应答：";
export const MISC_WEB_MEDIA_FAILED_PREFIX = "出错：";
