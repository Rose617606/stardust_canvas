/** 运行时管家（ComfyUI 托管运行环境）—— 前端契约常量与上屏文案。
 *
 * 契约出处：《运行时管家接线设计》（2026-10-22） 第 2 节「最小 API/状态」。
 * - 四条路由都挂在网关 `/api/runtime/comfyui/...` 下；
 * - POST 必须带 `X-Stardust-Runtime-Action: 1` ＋ JSON body `{}`（挡 drive-by）；
 * - 状态机：`not-installed / installing / installed / starting / running / stopping / failed`；
 * - `installed`、`process.running`、`process.owned` 是**正交布尔**，按钮不能只看 state。
 *
 * 本文件只放**纯常量与纯函数**：不发请求、不读环境、不写日志。
 *
 * ## 不造假
 *
 * - 进度只认后端 `operation.progress`；后端没给就是 `null`，面板只画不确定态，不补百分比；
 * - 时长只认后端 `elapsedMs/startedAt` 或面板自己观测到的起点；没有起点就不显示；
 * - 错误文案只按后端给的 `code` 查表，未记录码按原值上屏（面板另给一句通用话）。
 *
 * ## 脱敏边界
 *
 * 路径/baseUrl/错误 message 一律由面板在**上屏前**过
 * `environment/environmentConstants.ts` 的 `redactDiagnosticValue` / `redactBaseUrl`。
 * 本文件不复制那份正则（单一事实源），也不把整段 JSON 交给组件。
 */

// ── 四条路由（方案第 2 节）─────────────────────────────────────────────────

/** `GET`：状态快照；未安装也回 200（不因未安装 4xx）。 */
export const RUNTIME_STATUS_PATH = "/api/runtime/comfyui/status";
/** `POST`：安装；202（新）／200（已装）。 */
export const RUNTIME_INSTALL_PATH = "/api/runtime/comfyui/install";
/** `POST`：启动；202（新）／200（已跑）。 */
export const RUNTIME_START_PATH = "/api/runtime/comfyui/start";
/** `POST`：停止；202（新）／200（已停）。 */
export const RUNTIME_STOP_PATH = "/api/runtime/comfyui/stop";

// ── 请求约定（方案第 2 节）─────────────────────────────────────────────────

/** 动作头：POST 缺它或值不为 `1` 时后端 403。头名按方案原值。 */
export const RUNTIME_ACTION_HEADER = "X-Stardust-Runtime-Action";
export const RUNTIME_ACTION_HEADER_VALUE = "1";

/** 状态轮询节拍（方案第 0 节「前端轮询 status」；1 秒一档）。 */
export const RUNTIME_POLL_INTERVAL_MS = 1_000;

/** 单次请求超时。状态口只读内存快照；动作口只回 202，不在请求里等安装完成。
 *  Why 仍给 10 秒：网关可能在处理另一条长请求，留一点余量，超时即上屏可重试。 */
export const RUNTIME_REQUEST_TIMEOUT_MS = 10_000;

// ── 状态机 ─────────────────────────────────────────────────────────────

/** 状态值的唯一列表；`RuntimeState` 从它推导，避免「类型有、校验表没有」两套漂。 */
export const RUNTIME_STATES = [
  "not-installed",
  "installing",
  "installed",
  "starting",
  "running",
  "stopping",
  "failed",
] as const;

export type RuntimeState = (typeof RUNTIME_STATES)[number];

/** 正在跑的过渡态：轮询期间显示阶段/已用时，动作按钮置灰。 */
export const RUNTIME_ACTIVE_STATES: readonly RuntimeState[] = [
  "installing",
  "starting",
  "stopping",
];

export function isRuntimeActiveState(state: RuntimeState): boolean {
  return RUNTIME_ACTIVE_STATES.includes(state);
}

export const RUNTIME_STATE_LABELS: Readonly<Record<RuntimeState, string>> = {
  "not-installed": "未安装",
  installing: "安装中",
  installed: "已安装",
  starting: "正在启动",
  running: "已运行",
  stopping: "正在停止",
  failed: "失败",
};

/** 每个状态一句人话；不做「一切正常」式空话，也不承诺后端没保证的事。 */
export const RUNTIME_STATE_DESCRIPTIONS: Readonly<Record<RuntimeState, string>> = {
  "not-installed": "还没有安装运行环境。安装包只在本机下载、解压和使用。",
  installing: "正在安装运行环境；安装成功后会自动启动一次。",
  installed: "运行环境已安装，还没有启动。",
  starting: "正在启动 ComfyUI；冷启动最长约 3 分钟。",
  running: "ComfyUI 已就绪，可以开始使用。",
  stopping: "正在停止 ComfyUI。",
  failed: "上一次操作没有完成；按下面的错误提示处理后可以重试。",
};

// ── 阶段（后端 `operation.phase`）──────────────────────────────────────

/** 已知阶段的中文名。后端加了新阶段也不丢：未记录的按原值显示（见 `runtimePhaseText`）。 */
export const RUNTIME_PHASE_LABELS: Readonly<Record<string, string>> = {
  downloading: "下载安装包",
  verifying: "校验安装包",
  extracting: "解压安装包",
  "creating-venv": "创建 Python 环境",
  installing: "安装依赖",
  starting: "启动 ComfyUI",
  "waiting-ready": "等待就绪",
  stopping: "停止 ComfyUI",
  ready: "完成",
  failed: "失败",
};

/** 阶段 → 中文。未记录阶段按原值返回（诚实：宁可不翻译，也不猜）。 */
export function runtimePhaseText(phase: string | null): string | null {
  if (phase === null || phase.trim() === "") return null;
  return RUNTIME_PHASE_LABELS[phase] ?? phase;
}

// ── 错误码人话（方案第 2 节：错误形状 `{code,message,retryable,phase,at}`）───

/** 已知稳定码 → 一句可执行的人话。未记录码返回 `null`，由面板显示通用标题＋原码。
 *  Why 不按 HTTP 状态猜：后端明确要求调用方读 `retryable`，不读状态码。 */
export const RUNTIME_ERROR_CODE_MESSAGES: Readonly<Record<string, string>> = {
  "not-installed": "运行环境还没有安装。",
  "already-running": "运行环境已经在运行。",
  "not-started": "运行环境没有在运行。",
  "runtime-busy": "已有操作正在进行，请等它结束。",
  "runtime-not-installed": "请先安装运行环境。",
  "runtime-not-started": "运行环境没有在运行。",
  "runtime-not-owned": "这个实例不是本程序启动的，不能在这里停止。",
  "RUNTIME_BUSY": "已有操作正在进行，请等它结束。",
  "RUNTIME_NOT_INSTALLED": "请先安装运行环境。",
  "RUNTIME_NOT_STARTED": "运行环境没有在运行。",
  "RUNTIME_NOT_OWNED": "这个实例不是本程序启动的，不能在这里停止。",
  "RUNTIME_ACTION_FORBIDDEN": "请求被拒绝：缺少运行环境动作头。",
  "operation-not-found": "找不到这次操作，可能已经结束。",
  "install-root-not-absolute": "安装目录必须是绝对路径。",
  "bundle-layout-conflict": "安装目录里已有同版本但内容不一致的包；先处理旧目录再试。",
  "candidate-not-published": "这个安装包还没有发布，不能安装。",
  "missing-comfyui-dir": "安装包结构不完整：缺少 ComfyUI 目录。",
  "missing-file": "安装包缺少必要文件。",
  "missing-target": "清单里没有适合这台机器的安装包。",
  "download-failed": "安装包下载失败；稍后重试。",
  "download-incomplete": "安装包下载不完整。",
  "size-mismatch": "下载的安装包大小不对。",
  "cooldown-active": "上次下载失败，正在冷却；稍后会自动重试。",
  "unsupported-url-scheme": "安装包地址的协议不受支持。",
  "region-unavailable": "当前区域没有可用的安装包地址。",
  "invalid-file-name": "安装包文件名非法。",
  "sha256-mismatch": "安装包校验失败：内容与清单不一致。",
  "unsupported-archive": "安装包格式不受支持。",
  "target-mismatch": "安装包与清单里的目标不一致。",
  "target-exists": "目标目录已经存在。",
  "venv-create-failed": "创建 Python 环境失败。",
  "venv-python-missing": "Python 环境不完整：找不到解释器。",
  "pip-install-failed": "安装 Python 依赖失败。",
  "requirements-missing": "安装包缺少依赖清单。",
  "wheels-missing": "安装包缺少离线依赖。",
  "ready-marker-failed": "写安装完成标记失败。",
  "staging-missing": "解压后的临时目录不见了。",
  "state-write-failed": "写运行环境状态失败。",
  "port-conflict": "端口 18188 被占用，无法启动 ComfyUI。",
  "invalid-port": "端口值无效。",
  "start-timeout": "ComfyUI 启动超时：还没有就绪。",
  "unsupported-gpu": "这台机器的显卡暂不支持托管运行环境。",
  "unsupported-platform": "当前系统平台暂不支持托管运行环境。",
  "internal-error": "运行环境内部错误。",
  "INTERNAL_ERROR": "运行环境内部错误。",
};

/** 查不到人话时，面板用它做标题（原错误码仍单独显示）。 */
export const RUNTIME_ERROR_GENERIC = "运行环境操作失败";

export function runtimeErrorCodeText(code: string | null): string | null {
  if (code === null || code.trim() === "") return null;
  return RUNTIME_ERROR_CODE_MESSAGES[code] ?? null;
}

// ── 状态快照形状（方案第 2 节）─────────────────────────────────────────────

export interface RuntimeOperation {
  /** 动作返回的 operationId（后端若在 status 里也带，照读）。 */
  readonly id?: string | null;
  /** 正在处理的安装包的可读标签（版本 · 目标），由后端 bundle 元数据归一。 */
  readonly bundle: string | null;
  readonly phase: string | null;
  /** 0–1 的比例；后端未给出时为 `null`（面板不合成百分比）。 */
  readonly progress: number | null;
  readonly downloadedBytes?: number | null;
  readonly totalBytes?: number | null;
  /** 后端给的已用时长（毫秒）；没有则为 `null`。 */
  readonly elapsedMs?: number | null;
  /** 后端给的开始时刻（ISO 字符串）；没有则为 `null`。 */
  readonly startedAt?: string | null;
}

export interface RuntimePaths {
  readonly installRoot: string | null;
  readonly venvHome: string | null;
  readonly manifestPath: string | null;
  readonly controlRoot: string | null;
  readonly logsDir: string | null;
  /** 具体日志文件（后端若只给目录则为 `null`；错误卡优先显示它）。 */
  readonly logPath?: string | null;
}

export interface RuntimeProcess {
  readonly pid: number | null;
  readonly baseUrl: string | null;
  /** 本程序拉起的实例才可停止；外部实例由网关标记为 `false`。 */
  readonly owned: boolean;
  /** 网关启动时接管了上次留下的实例。 */
  readonly recovered: boolean;
}

export interface RuntimeHealth {
  /** `null`＝后端没给健康信息（不是「失败」）。 */
  readonly ok: boolean | null;
  readonly detail?: string | null;
}

export interface RuntimeGeneration {
  /** 生成链当前使用的 ComfyUI 基址；后端未切换时为 `null`。 */
  readonly baseUrl: string | null;
}

export interface RuntimeErrorInfo {
  readonly code: string;
  readonly message: string;
  readonly retryable: boolean;
  readonly phase: string | null;
  readonly at?: string | null;
}

export interface RuntimeStatus {
  readonly schemaVersion: number;
  readonly state: RuntimeState;
  readonly installed: boolean;
  readonly operation: RuntimeOperation | null;
  readonly paths: RuntimePaths;
  readonly process: RuntimeProcess;
  readonly health: RuntimeHealth;
  readonly generation: RuntimeGeneration | null;
  readonly error: RuntimeErrorInfo | null;
  readonly updatedAt: string | null;
}

/** 面板会发的三个动作。 */
export type RuntimeActionKind = "install" | "start" | "stop";

// ── 上屏文案 ───────────────────────────────────────────────────────────

/** 偏好页左栏的小节名（R4；排在「环境」之前）。 */
export const RUNTIME_ENTRY_LABEL = "运行环境";

export const RUNTIME_PANEL_TITLE = "运行环境";
export const RUNTIME_PANEL_SUBTITLE =
  "ComfyUI 由本机网关托管，只监听 127.0.0.1；路径与地址只在这台机器上显示。";

export const RUNTIME_INSTALL_LABEL = "安装运行环境";
export const RUNTIME_START_LABEL = "启动";
export const RUNTIME_STOP_LABEL = "停止运行环境";
export const RUNTIME_RETRY_LABEL = "重试";
export const RUNTIME_REFRESH_LABEL = "刷新状态";

export const RUNTIME_INSTALLING_LABEL = "正在安装…";
export const RUNTIME_STARTING_LABEL = "正在启动…";
export const RUNTIME_STOPPING_LABEL = "正在停止…";

export const RUNTIME_INSTALL_HINT =
  "安装需要下载数 GB；点「安装运行环境」才开始，不会在后台自动下载。";
export const RUNTIME_AUTO_START_HINT = "安装完成后会自动启动一次；之后再启动需要手动点「启动」。";

export const RUNTIME_LOADING_LABEL = "正在读取运行环境状态…";
export const RUNTIME_LOADING_HINT = "只读取本机网关状态，不会下载或启动任何东西。";
export const RUNTIME_LOAD_FAILED = "读取运行环境状态失败";
export const RUNTIME_REFRESH_FAILED = "状态刷新失败，正在自动重试。";

export const RUNTIME_PROGRESS_LABEL = "下载进度";
export const RUNTIME_PROGRESS_UNKNOWN = "正在下载；网关还没有回报百分比。";
export const RUNTIME_ELAPSED_LABEL = "已用时";
export const RUNTIME_ELAPSED_SERVER_HINT = "网关回报的已用时长。";
export const RUNTIME_ELAPSED_OBSERVED_HINT = "本次打开页面后观察到的时长（下限）。";

export const RUNTIME_BUNDLE_LABEL = "安装包";
export const RUNTIME_PHASE_LABEL = "阶段";

export const RUNTIME_HEALTH_LABEL = "就绪检查";
export const RUNTIME_HEALTH_OK = "通过";
export const RUNTIME_HEALTH_FAILED = "失败";
export const RUNTIME_HEALTH_UNKNOWN = "未知";

export const RUNTIME_PID_LABEL = "进程 ID";
export const RUNTIME_BASE_URL_LABEL = "服务地址";
export const RUNTIME_INSTALL_ROOT_LABEL = "安装目录";
export const RUNTIME_VENV_HOME_LABEL = "Python 环境";
export const RUNTIME_MANIFEST_PATH_LABEL = "安装清单";
export const RUNTIME_CONTROL_ROOT_LABEL = "控制目录";
export const RUNTIME_LOG_PATH_LABEL = "日志目录";

export const RUNTIME_OWNED_EXTERNAL = "外部实例，无法停止";
export const RUNTIME_OWNED_EXTERNAL_DETAIL =
  "这个 ComfyUI 不是本程序启动的，这里只能查看。";
export const RUNTIME_RECOVERED_NOTE = "网关启动时接管了上次留下的实例。";

export const RUNTIME_RETRYABLE_YES = "可以重试";
export const RUNTIME_RETRYABLE_NO = "不能自动重试";
export const RUNTIME_ERROR_CODE_LABEL = "错误码";

// ── 字节 / 时长格式化（只格式化已测到的值，不给缺失值编数字）────────────

const BYTE_UNIT_SIZE = 1024;
const BYTE_UNIT_LABELS = ["B", "KB", "MB", "GB", "TB"] as const;
const BYTE_DECIMAL_THRESHOLD = 10;

/** 字节数 → 人话。`null`/负数/NaN 返回 `null`（调用点据此决定不显示）。 */
export function formatBytes(bytes: number | null): string | null {
  if (bytes === null || !Number.isFinite(bytes) || bytes < 0) return null;
  let value = bytes;
  let unitIndex = 0;
  while (value >= BYTE_UNIT_SIZE && unitIndex < BYTE_UNIT_LABELS.length - 1) {
    value /= BYTE_UNIT_SIZE;
    unitIndex += 1;
  }
  const digits = unitIndex === 0 || value >= BYTE_DECIMAL_THRESHOLD ? 0 : 1;
  return `${value.toFixed(digits)} ${BYTE_UNIT_LABELS[unitIndex]}`;
}

const MILLISECONDS_PER_SECOND = 1_000;
const SECONDS_PER_MINUTE = 60;
const MINUTES_PER_HOUR = 60;

/** 毫秒 → 人话时长。`null`/负数/NaN 返回 `null`（不显示「0 秒」冒充测量结果）。 */
export function formatDuration(milliseconds: number | null): string | null {
  if (milliseconds === null || !Number.isFinite(milliseconds) || milliseconds < 0) {
    return null;
  }
  const totalSeconds = Math.floor(milliseconds / MILLISECONDS_PER_SECOND);
  if (totalSeconds === 0) return "不到 1 秒";
  if (totalSeconds < SECONDS_PER_MINUTE) return `${totalSeconds} 秒`;
  const totalMinutes = Math.floor(totalSeconds / SECONDS_PER_MINUTE);
  const seconds = totalSeconds % SECONDS_PER_MINUTE;
  if (totalMinutes < MINUTES_PER_HOUR) return `${totalMinutes} 分 ${seconds} 秒`;
  const hours = Math.floor(totalMinutes / MINUTES_PER_HOUR);
  const minutes = totalMinutes % MINUTES_PER_HOUR;
  return `${hours} 小时 ${minutes} 分`;
}

const PROGRESS_MIN = 0;
const PROGRESS_MAX = 1;
const PERCENT_SCALE = 100;

/** 0–1 比例 → 0–100 整数百分比；`null` 按原值返回（不补 0%）。 */
export function runtimeProgressPercent(progress: number | null): number | null {
  if (progress === null || !Number.isFinite(progress)) return null;
  const clamped = Math.min(PROGRESS_MAX, Math.max(PROGRESS_MIN, progress));
  return Math.round(clamped * PERCENT_SCALE);
}
