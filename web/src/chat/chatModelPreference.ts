/** Chat Box 的模型选择记忆（四个分类各自记住，不共用一个 key）。
 *
 * 同例＝`shell/preferences/themePreference.ts`：`stardust.*` 键名族、`StorageLike`
 * 注入、读坏值回缺省、写失败只记日志不阻断上屏。
 *
 * 存的是**模型条目 id**（`/api/models` 里各表的 `id`，完全一致）。不存下标：目录顺序
 * 会变，下标会把"选了 A"读成 B。
 *
 * 四类各一个键（LLM／图片／视频／音频各管各的）：
 * - 语言模型 → `message.model`（真生效：网关转给脑）
 * - 图片/视频/音频 → `selected_media_models`（网关拼成 `<media_models>` 清单注入正文，
 *   agent 调 `generate_image`/`generate_video`/`generate_audio_speech` 时按它选）
 */

/** 四类的机器名（同时是存储键后缀与帧里的键）。 */
export type ChatModelCategory = "language" | "image" | "video" | "audio";

/** 页签顺序（语言→视频→图片→音频）。 */
export const CHAT_MODEL_CATEGORIES: readonly ChatModelCategory[] = [
  "language",
  "video",
  "image",
  "audio",
];

/** 页签显示名：**中文全称**（用户钉死，不许写成 LLM／图片 这种简写）。 */
export const CHAT_MODEL_CATEGORY_LABELS: Readonly<Record<ChatModelCategory, string>> = {
  language: "语言模型",
  video: "视频模型",
  image: "图片模型",
  audio: "音频模型",
};

/** 每类一个存储键（`stardust.*` 族；语言模型照用既有键，不迁移用户已选的值）。 */
export const CHAT_MODEL_STORAGE_KEYS: Readonly<Record<ChatModelCategory, string>> = {
  language: "stardust.chat-model",
  image: "stardust.chat-image-model",
  video: "stardust.chat-video-model",
  audio: "stardust.chat-audio-model",
};

/** 只取读写两格：测试可注入会抛错的替身；生产缺省 `window.localStorage`。 */
export type ModelStorage = Pick<Storage, "getItem" | "setItem">;

function defaultStorage(): ModelStorage | null {
  try {
    if (typeof window === "undefined") return null;
    return window.localStorage;
  } catch (error) {
    console.warn("[chat-model] 本机存储不可用，模型选择只在本次会话生效", error);
    return null;
  }
}

/** 读某一类记住的模型 id；无值/空串/抛错一律回 `null`（＝跟随目录缺省）。 */
export function readStoredChatModelId(
  category: ChatModelCategory,
  storage: ModelStorage | null = defaultStorage(),
): string | null {
  if (storage === null) return null;
  try {
    const raw = storage.getItem(CHAT_MODEL_STORAGE_KEYS[category]);
    return typeof raw === "string" && raw !== "" ? raw : null;
  } catch (error) {
    console.warn(`[chat-model] 读取 ${category} 模型偏好失败，回缺省`, error);
    return null;
  }
}

/** 写某一类模型 id；存储不可用只记日志（state 已生效，本次会话内选择不丢）。 */
export function storeChatModelId(
  category: ChatModelCategory,
  modelId: string,
  storage: ModelStorage | null = defaultStorage(),
): void {
  if (storage === null) {
    console.warn("[chat-model] 本机存储不可用，模型选择无法记住");
    return;
  }
  try {
    storage.setItem(CHAT_MODEL_STORAGE_KEYS[category], modelId);
  } catch (error) {
    console.warn(`[chat-model] 保存 ${category} 模型偏好失败（本次会话仍生效）`, error);
  }
}

/** 一条可选模型（目录条目 → 界面所需的最小三格）。 */
export interface ChatModelOption {
  /** 目录条目的 id（形如 `provider/modelName`，也有 `banana-2` 这种）。 */
  readonly id: string;
  /** 界面上显示的名字（`name` → `display_name` → id 的尾段，逐级回退）。 */
  readonly label: string;
  /** provider 段（id 里 `/` 之前；没有 `/` 就是空串）。 */
  readonly provider: string;
}

/** 目录条目 → 界面选项；缺 id 的条目丢弃（没有 id 就选不了、也存不住）。 */
export function toChatModelOption(entry: {
  readonly id?: unknown;
  readonly name?: unknown;
  readonly display_name?: unknown;
}): ChatModelOption | null {
  const id = typeof entry.id === "string" ? entry.id : "";
  if (id === "") return null;
  const label =
    (typeof entry.name === "string" && entry.name !== "" ? entry.name : undefined) ??
    (typeof entry.display_name === "string" && entry.display_name !== ""
      ? entry.display_name
      : undefined) ??
    id.split("/").pop() ??
    id;
  const provider = id.includes("/") ? id.slice(0, id.indexOf("/")) : "";
  return { id, label, provider };
}

/** 记住的 id 是否还在目录里；不在 ⇒ 回目录缺省（模型下线时不把用户钉在死选项上）。 */
export function resolveChatModelId(
  storedId: string | null,
  options: readonly ChatModelOption[],
  defaultId: string | null,
): string | null {
  if (storedId !== null && options.some((option) => option.id === storedId)) {
    return storedId;
  }
  if (defaultId !== null && options.some((option) => option.id === defaultId)) {
    return defaultId;
  }
  return options[0]?.id ?? null;
}

/** 语言模型只承认用户主动选过的值；没选过就回 `null`，让发送帧省略 `model`。
 *  Why：媒体目录的 `defaultTextModelId` 不是 OpenCode 的运行时配置证明。把目录首项
 *  自动塞进 `message.model` 会覆盖 OpenCode 已验通的云端默认模型（E96-Ⅱ-5）。 */
export function resolveExplicitChatModelId(
  storedId: string | null,
  options: readonly ChatModelOption[],
): string | null {
  return storedId !== null && options.some((option) => option.id === storedId)
    ? storedId
    : null;
}

/** `message.model` 的线上形状（与网关 `_read_message_model` 的形状闸完全对齐）。
 *  Why `providerID`/`modelID`：OpenCode HTTP API 的 model 字段就是这两个键；本仓没有
 *  可对照的 SDK 类型，所以两侧（前端这里 / 网关那道闸）都只认这一种形状，写坏就拒。 */
export interface ChatMessageModel {
  readonly providerID: string;
  readonly modelID: string;
}

/** 媒体三类的选中值（`selected_media_models` 帧字段）。
 *  只带真选过的类目：没选＝不出键（网关也就不注入那一段）。 */
export interface ChatMediaModels {
  readonly image?: string;
  readonly video?: string;
  readonly audio?: string;
}

/** 目录 id（`provider/modelName`）→ 线上 model 字段；没有 `/` 的 id 不拆（回 null）。 */
export function toChatMessageModel(
  modelId: string | null,
): ChatMessageModel | null {
  if (modelId === null) return null;
  const slash = modelId.indexOf("/");
  if (slash <= 0 || slash === modelId.length - 1) return null;
  return {
    providerID: modelId.slice(0, slash),
    modelID: modelId.slice(slash + 1),
  };
}
