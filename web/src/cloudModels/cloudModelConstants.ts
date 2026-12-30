/** 云端模型配置（P-412 lane 2）—— 页签、字段、状态、错误文案的单一事实来源。
 *
 * ## 谁定义这些值
 *
 * - **凭据形状与取值域**：`desktop/credentialBroker.js`（Lane 1，已记录）。
 *   本文件只抄“界面需要先知道”的那几格；真正校验仍在主进程（前方校验只为早提示，
 *   不是第二权威）。
 * - **三条云轨取值**：`desktop/backend.js` 的 `MINIMAX_TRACK_VALUES`（它对着 Python
 *   env 词汇表；本仓前端不 import 主进程模块，值在这里照实对应）。
 * - **旧语言模型存储键**：`chat/chatModelPreference.ts` 的
 *   `CHAT_MODEL_STORAGE_KEYS.language`——保存新 provider 后必须清掉旧选择，
 *   否则旧假 provider id 会继续进 `message.model`。
 *
 * ## 不要在这里做的事
 *
 * 不写 key、不拼 key 到任何提示；本文件只有静态文案。
 */

// ── 页签 ────────────────────────────────────────────────────────────────

/** 页签 id＝稳定寻址面（不靠下标/文案；与 ModelsPage 的另两枚同族）。 */
export const CLOUD_MODELS_TAB_ID = "cloud-models";
export const CLOUD_MODELS_TAB_LABEL = "云端模型配置";

// ── 面板文案 ────────────────────────────────────────────────────────────

export const CLOUD_MODELS_PANEL_TITLE = "云端模型配置";
export const CLOUD_MODELS_PANEL_INTRO =
  "助手 provider 与 MiniMax 云轨的凭据由桌面保险箱加密保存；保存或清除后重启应用生效。";

export const CLOUD_MODELS_DESKTOP_ONLY_TITLE = "仅桌面端可用";
export const CLOUD_MODELS_DESKTOP_ONLY_HINT =
  "当前浏览器预览没有桌面凭据保险箱，不能读取或保存模型凭据。请用桌面应用打开本页。";
export const CLOUD_MODELS_DESKTOP_ONLY_PREVIEW =
  "桌面端可配置：助手语言模型（provider、模型列表与 API Key）与 MiniMax 平台（API Key、Base URL、三条云轨）。";

export const CLOUD_MODELS_STATUS_LOADING = "正在读取凭据状态…";
export const CLOUD_MODELS_STATUS_LOAD_FAILED = "读取凭据状态失败";
export const CLOUD_MODELS_STATUS_RETRY = "重试";
export const CLOUD_MODELS_STATUS_CONFIGURED = "已配置";
export const CLOUD_MODELS_STATUS_UNCONFIGURED = "未配置";

export const CLOUD_MODELS_SAVE_LABEL = "保存";
export const CLOUD_MODELS_SAVE_BUSY_LABEL = "保存中…";
export const CLOUD_MODELS_CLEAR_LABEL = "清除";
export const CLOUD_MODELS_SAVE_NOTICE = "已保存。重启应用后生效。";
export const CLOUD_MODELS_CLEAR_NOTICE = "已清除。重启应用后生效。";
/** Lane 1 的 `persistent:false` ＝ safeStorage 不可用、只存内存；不谎称已落盘。 */
export const CLOUD_MODELS_MEMORY_ONLY_NOTICE =
  "桌面保险箱不可用，凭据只保存在本次会话；重启后需要重新填写。";
export const CLOUD_MODELS_LANGUAGE_RESET_NOTICE =
  "对话里的语言模型选择已重置，用新 provider 的默认模型";

/** 只读说明：云端图片/视频模型还没有生成引擎，不收集它们的 key。 */
export const CLOUD_MODELS_IMAGE_VIDEO_NOTE =
  "云端图片／视频模型当前没有生成引擎，这里不收集它们的 key。";

/** key 保存后不回显；再保存必须重新输入（Lane 1 的 save 不接受空 apiKey，也没有读回口）。 */
export const CLOUD_MODELS_KEY_REQUIRED = "请输入 API Key。";
export const CLOUD_MODELS_KEY_REENTRY_REQUIRED =
  "已保存的 API Key 不会回填，请重新输入后再保存。";
/** Lane 1 的 `status()` 回非密钥元数据（可预填），但 apiKey 永不出主进程 ⇒ 更新必须重填 key。 */
export const CLOUD_MODELS_CONFIGURED_REENTRY_HINT =
  "已保存的非密钥配置会回填；API Key 不会回填，重新输入后保存会覆盖原有凭据。";

// ── 助手语言模型 ────────────────────────────────────────────────────────

export const ASSISTANT_SECTION_TITLE = "助手语言模型";
export const ASSISTANT_SECTION_INTRO =
  "对话里的助手走这里配置的 provider；保存成功后会重置对话里的旧语言模型选择。";

export const ASSISTANT_PROVIDER_ID_LABEL = "Provider ID";
export const ASSISTANT_PROVIDER_ID_PLACEHOLDER = "my-provider";
export const ASSISTANT_PROVIDER_ID_DESCRIPTION =
  "会进入 provider/model 引用：字母或数字开头，只含字母、数字、点、下划线和短横线。";
export const ASSISTANT_NAME_LABEL = "显示名";
export const ASSISTANT_NAME_PLACEHOLDER = "例如：公司网关";
export const ASSISTANT_PROTOCOL_LABEL = "协议";
export const ASSISTANT_BASE_URL_LABEL = "Base URL";
export const ASSISTANT_BASE_URL_PLACEHOLDER = "https://api.example.com/v1";
export const ASSISTANT_MODELS_LABEL = "模型 ID";
export const ASSISTANT_MODELS_PLACEHOLDER = "model-a, model-b";
export const ASSISTANT_MODELS_DESCRIPTION = "逗号或换行分隔；重复项自动去掉。";
export const ASSISTANT_DEFAULT_MODEL_LABEL = "默认模型";
export const ASSISTANT_DEFAULT_MODEL_PLACEHOLDER = "先填写模型 ID";
export const API_KEY_LABEL = "API Key";
export const API_KEY_PLACEHOLDER = "粘贴 API Key";
export const API_KEY_CONFIGURED_PLACEHOLDER = "已保存；重新输入以更新";
export const API_KEY_SHOW_LABEL = "显示 API Key";
export const API_KEY_HIDE_LABEL = "隐藏 API Key";
export const API_KEY_DESCRIPTION =
  "只交给桌面保险箱；保存后输入框清空，界面不回显 key。";

export const ASSISTANT_PROVIDER_ID_REQUIRED = "请填写 Provider ID。";
export const ASSISTANT_PROVIDER_ID_INVALID =
  "Provider ID 只能含字母、数字、点、下划线和短横线，且以字母或数字开头。";
export const ASSISTANT_NAME_REQUIRED = "请填写显示名。";
export const ASSISTANT_BASE_URL_REQUIRED = "请填写 Base URL。";
export const ASSISTANT_MODELS_REQUIRED = "请至少填写一个模型 ID。";
export const ASSISTANT_DEFAULT_MODEL_REQUIRED = "请选择默认模型。";

/** 与 `desktop/credentialBroker.js` 的 `PROVIDER_ID_PATTERN` 同值（跨进程不能 import）。 */
export const PROVIDER_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

export const ASSISTANT_PROTOCOL_VALUES = ["openai-compatible", "anthropic"] as const;
export type AssistantProtocol = (typeof ASSISTANT_PROTOCOL_VALUES)[number];

export const ASSISTANT_PROTOCOL_OPTIONS: readonly {
  readonly value: AssistantProtocol;
  readonly label: string;
}[] = [
  { value: "openai-compatible", label: "OpenAI 兼容" },
  { value: "anthropic", label: "Anthropic" },
];

export const DEFAULT_ASSISTANT_PROTOCOL: AssistantProtocol = "openai-compatible";

/** 原生 select 只给字符串；协议值必须落在白名单里（DOM 被改也不把坏值送进桥）。 */
export function isAssistantProtocol(value: string): value is AssistantProtocol {
  return (ASSISTANT_PROTOCOL_VALUES as readonly string[]).includes(value);
}

// ── MiniMax 平台 ────────────────────────────────────────────────────────

export const MINIMAX_SECTION_TITLE = "MiniMax 平台";
export const MINIMAX_SECTION_INTRO =
  "MiniMax 语音与媒体编辑的云轨凭据；三条轨默认都走本地，只有显式切换才走云端。";

export const MINIMAX_BASE_URL_LABEL = "Base URL（可选）";
export const MINIMAX_BASE_URL_PLACEHOLDER = "https://api.minimax.cn";
export const MINIMAX_BASE_URL_DESCRIPTION = "留空使用平台默认地址。";

export const MINIMAX_ASR_TRACK_LABEL = "ASR 云轨";
export const MINIMAX_TTS_TRACK_LABEL = "TTS 云轨";
export const MINIMAX_MEDIA_EDIT_TRACK_LABEL = "媒体编辑云轨";

/** 三条云轨的取值域 = Lane 1 的 `MINIMAX_TRACK_VALUES`（照实对应，不扩不缩）。 */
export type MinimaxTrackValue = "local" | "platform" | "cloud" | "cloud_worker";

export const MINIMAX_ASR_TRACK_OPTIONS: readonly {
  readonly value: MinimaxTrackValue;
  readonly label: string;
}[] = [
  { value: "local", label: "本地" },
  { value: "platform", label: "平台云" },
];

export const MINIMAX_TTS_TRACK_OPTIONS: readonly {
  readonly value: MinimaxTrackValue;
  readonly label: string;
}[] = [
  { value: "local", label: "本地" },
  { value: "cloud", label: "云端" },
  { value: "cloud_worker", label: "云端 worker" },
];

export const MINIMAX_MEDIA_EDIT_TRACK_OPTIONS: readonly {
  readonly value: MinimaxTrackValue;
  readonly label: string;
}[] = [
  { value: "local", label: "本地" },
  { value: "cloud", label: "云端" },
];

/** 缺省轨名：三档都回 `local`（Lane 1 的缺省口径）。 */
export const DEFAULT_MINIMAX_ASR_TRACK: MinimaxTrackValue = "local";
export const DEFAULT_MINIMAX_TTS_TRACK: MinimaxTrackValue = "local";
export const DEFAULT_MINIMAX_MEDIA_EDIT_TRACK: MinimaxTrackValue = "local";

// ── 模型列表解析 ────────────────────────────────────────────────────────

/** 逗号（中英文）或换行分隔 → 去空白、去重、保序。空串回空数组。 */
export function parseModelIds(raw: string): string[] {
  const parts = raw
    .split(/[,\n，]/)
    .map((part) => part.trim())
    .filter((part) => part !== "");
  return [...new Set(parts)];
}

/** 输入是否在给定取值域内（原生 select 只给字符串）。 */
export function isMinimaxTrackValue(
  options: readonly { readonly value: MinimaxTrackValue }[],
  value: string,
): value is MinimaxTrackValue {
  return options.some((option) => option.value === value);
}
