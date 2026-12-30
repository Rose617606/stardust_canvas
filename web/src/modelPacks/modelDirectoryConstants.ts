/** 模型目录（P-435）——单根 UI 的契约常量、快照解析与上屏文案。
 *
 * ## 一个真源
 *
 * 真源＝ComfyUI 实际使用的模型目录：产品下载、已装判定、目录页显示与启动参数
 * 都用 `model-paths.json.activeDirectory` 这同一个值。后端启动 ComfyUI 时传
 * `--models-directory <当前根>`；前端只读快照、只 POST 切换，不维护第二份根。
 *
 * ## 单根 UI
 *
 * 页面只有一张「模型目录」卡：当前根的友好名／来源／状态／检出数＋「更改目录」
 * 「恢复默认」。旧 `directories`（saved）、`defaults`、`detected` 不再解析、
 * 不再展示；选文件夹即 POST `set-active`，没有独立保存按钮。
 *
 * ## 不吐绝对路径
 *
 * 快照的 `active.displayName` 是友好名（「Models（M 盘）」／「产品默认」）；
 * 本模块与面板都不接收、不渲染绝对路径。
 */

/** 两条口共用同一路径（GET 读快照／POST add|remove|set-active）。 */
export const MODEL_DIRECTORIES_PATH = "/api/runtime/models/directories";

/** 探测要扫盘，给比状态口更宽的余量；超时即上屏可重试。 */
export const MODEL_DIRECTORY_REQUEST_TIMEOUT_MS = 30_000;

export const MODEL_DIRECTORY_SET_ACTIVE_ACTION = "set-active";
export const MODEL_DIRECTORY_ADD_ACTION = "add";
export const MODEL_DIRECTORY_REMOVE_ACTION = "remove";
export type ModelDirectoryAction =
  | typeof MODEL_DIRECTORY_ADD_ACTION
  | typeof MODEL_DIRECTORY_REMOVE_ACTION;

/** 目录快照 schema：2＝单根 active；1＝旧快照（降级为无 active，不崩）。 */
export const MODEL_DIRECTORY_SCHEMA_VERSION = 2;

/** 当前根的来源码（后端 `model_paths.ACTIVE_SOURCE_*`）；未知码**响亮拒绝**。 */
export const MODEL_ACTIVE_SOURCES = ["user", "default", "invalid-fallback"] as const;

export type ModelActiveSource = (typeof MODEL_ACTIVE_SOURCES)[number];

export const MODEL_ACTIVE_SOURCE_LABELS: Readonly<Record<ModelActiveSource, string>> = {
  user: "你选择的",
  default: "产品默认",
  "invalid-fallback": "配置无效，已回退",
};

export function modelActiveSourceLabel(source: string): string {
  return MODEL_ACTIVE_SOURCE_LABELS[source as ModelActiveSource] ?? source;
}

export interface ModelActiveDirectory {
  /** 友好名/目录名，例如「Models（M 盘）」；**不是绝对路径**。 */
  readonly displayName: string;
  readonly source: ModelActiveSource;
  readonly exists: boolean;
  readonly fileCount: number;
  readonly categoryCount: number;
  /** 一次性提示码（如老配置对齐）；没有为 null。 */
  readonly notice: string | null;
}

export interface ModelDirectoriesSnapshot {
  readonly schemaVersion: number;
  /** null＝旧网关（schemaVersion 1）没有这个面。 */
  readonly active: ModelActiveDirectory | null;
}

// ── 纯函数 ────────────────────────────────────────────────────────────────

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isActiveDirectory(value: unknown): value is ModelActiveDirectory {
  return (
    isRecord(value) &&
    typeof value.displayName === "string" &&
    value.displayName !== "" &&
    typeof value.source === "string" &&
    (MODEL_ACTIVE_SOURCES as readonly string[]).includes(value.source) &&
    typeof value.exists === "boolean" &&
    isNonNegativeInteger(value.fileCount) &&
    isNonNegativeInteger(value.categoryCount) &&
    (value.notice === null || typeof value.notice === "string")
  );
}

/**
 * 宽松解析：v2 必须带合法 active（未知来源码返回 null，由调用方响亮报错）；
 * v1 旧快照降级为 `active=null`；其它版本拒绝。
 */
export function parseModelDirectoriesSnapshot(
  value: unknown,
): ModelDirectoriesSnapshot | null {
  if (!isRecord(value) || typeof value.schemaVersion !== "number") return null;
  if (value.schemaVersion === 1) {
    return { schemaVersion: 1, active: null };
  }
  if (value.schemaVersion !== MODEL_DIRECTORY_SCHEMA_VERSION) return null;
  if (!isActiveDirectory(value.active)) return null;
  return {
    schemaVersion: MODEL_DIRECTORY_SCHEMA_VERSION,
    active: {
      displayName: value.active.displayName,
      source: value.active.source,
      exists: value.active.exists,
      fileCount: value.active.fileCount,
      categoryCount: value.active.categoryCount,
      notice: value.active.notice,
    },
  };
}

/** 当前根的检出摘要。**先说「目录不可用」**——不拿 0 个文件冒充空目录。 */
export function modelActiveSummary(active: ModelActiveDirectory): string {
  if (active.source === "invalid-fallback") {
    return MODEL_DIRECTORY_INVALID_FALLBACK_WARNING;
  }
  // 产品默认根在首启还没建：说「自动创建」，不拿「盘未连接」吓人。
  if (!active.exists && active.source === "default") {
    return MODEL_DIRECTORY_DEFAULT_MISSING;
  }
  if (!active.exists) return MODEL_DIRECTORY_ACTIVE_MISSING;
  if (active.fileCount === 0) return MODEL_DIRECTORY_NO_MODELS;
  return `检出 ${active.fileCount} 个模型文件（${active.categoryCount} 类）`;
}

/** 一次性提示码 → 人话；未知码不编造。 */
export const MODEL_DIRECTORY_NOTICE_ALIGNED = "models-root-aligned";

export function modelDirectoryNoticeText(code: string | null): string | null {
  if (code === MODEL_DIRECTORY_NOTICE_ALIGNED) {
    return "已按 ComfyUI 使用中的模型目录对齐一次；需要更换请点「更改目录」。";
  }
  return null;
}

// ── 上屏文案 ─────────────────────────────────────────────────────────────

export const MODEL_DIRECTORY_TAB_LABEL = "模型目录";
export const MODEL_DIRECTORY_PANEL_TITLE = "模型目录";
export const MODEL_DIRECTORY_PANEL_INTRO =
  "当前模型目录是产品下载、已装判定和 ComfyUI 共用的同一个目录。这里只改指向，不下载、不搬文件；目录在可移动磁盘上时，拔盘后会不可用。";

/** 重启说明：切换只写配置，ComfyUI 启动时才读；上屏必须同时写「重启」与「生效」。 */
export const MODEL_DIRECTORY_RESTART_NOTE =
  "更改后需重启应用生效；下载与已装判定会立即按新目录重算。";

export const MODEL_DIRECTORY_CHANGE_LABEL = "更改目录";
export const MODEL_DIRECTORY_USE_DEFAULT_LABEL = "恢复默认";
export const MODEL_DIRECTORY_RETRY_LABEL = "重试";

export const MODEL_DIRECTORY_LOADING = "正在读取模型目录…";
export const MODEL_DIRECTORY_LOAD_FAILED = "读取模型目录失败";
export const MODEL_DIRECTORY_ACTIVE_UNAVAILABLE =
  "当前网关版本还没有模型目录设置；请升级应用后再试。";

export const MODEL_DIRECTORY_SWITCHED_HINT =
  "已切换到「{name}」；重启应用后 ComfyUI 才会使用新目录。";
export const MODEL_DIRECTORY_DEFAULT_HINT =
  "已恢复为产品默认目录；重启应用后 ComfyUI 才会使用它。";

export function modelDirectorySwitchedHint(displayName: string): string {
  return MODEL_DIRECTORY_SWITCHED_HINT.replace("{name}", displayName);
}

export const MODEL_DIRECTORY_ACTIVE_MISSING =
  "目录不可用（盘可能未连接，或目录已被移动）";
export const MODEL_DIRECTORY_DEFAULT_MISSING = "首次启动后自动创建";
export const MODEL_DIRECTORY_NO_MODELS = "还没有检出模型文件";
export const MODEL_DIRECTORY_INVALID_FALLBACK_WARNING =
  "配置中的目录无效，已回退到产品默认目录。";
