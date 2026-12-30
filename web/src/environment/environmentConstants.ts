/** R3「环境」面板 —— 端点、回体形状、上屏文案、超时/重试常量与本地诊断值的脱敏/截短。
 *
 * 后端坐标：
 * - 路由：`src/server/routers/environment_report.py` 的 `get_environment_report`
 *   （`ENVIRONMENT_ROUTE_PATH = "/api/environment"`；探针是同步 I/O，路由用 `asyncio.to_thread` 包着调）；
 * - 装配：`src/server/environment_report.py` 的 `build_environment_report`。
 *
 * 回体（四格固定）：
 * `{ok, comfyui, gpu, vram, ffmpeg}`；
 * - `comfyui = {ok, base_url, base_url_configured, detail, hint}`；
 * - `gpu = {ok, detail, hint}`；
 * - `vram = {ok, detail, hint, total_gb, required_gb}`（拿不到显存时 `total_gb` 是 `null`）；
 * - `ffmpeg = {ok, path, detail, hint}`（没解析到 ffmpeg 时 `path` 是 `null`）。
 * 全绿时四个 `hint` 都是 `null`；探针失败只把**那一格**落成 `ok:false`，不回错。
 * 装配级异常才走 `{code, message}`（非 2xx，由 `http_errors.error_response` 产出）。
 *
 * ★ 本地诊断边界（B65，既定口径）：`base_url`/`path`/GPU 型号/驱动只作
 * **本机屏幕上的诊断值**——不写日志、不发往任何第三方。
 * - `base_url` 走 `redactBaseUrl`：userinfo 换 `***@`、**search/hash 整段去**，解析失败整段隐藏；
 * - `detail`/`hint`/`path`/错误 message 走同一支 `redactDiagnosticValue`：URL（含无 scheme 的
 *   `user:pass@host`）、`token:`／JSON 键值、`\Users\<名>` 与 UNC 前缀一并打码。
 * 边界：非 URL 文本里**非敏感键名**的 `foo=…` 不打码（无判据，乱打会毁掉诊断值）；不在
 * userinfo／`\Users\`／`home|Users`／UNC 前缀位置的不透明路径段若本身是密钥，无法与正常路径区分。
 * 面板只显示白名单字段（ok/detail/hint/base_url/base_url_configured/path），不整段 JSON 上屏、
 * 不显示 token/key 字段。
 */

// ── 端点（形状 B：常量＋直发模板；请求点住在 `environmentApi.ts`）─────────────

/** `GET /api/environment`（`environment_report.py` 的 `ENVIRONMENT_ROUTE_PATH`）。 */
export const ENVIRONMENT_API_PATH = "/api/environment";

// ── 回体形状（键名照实对 `build_environment_report` 的四个 `_*_item`）─────────

/** 四格共有的三键。 */
export interface EnvironmentCheck {
  ok: boolean;
  detail: string;
  /** 缺项时是可执行的指路；全绿时后端给 `null`。 */
  hint: string | null;
}

export interface ComfyUiEnvironmentCheck extends EnvironmentCheck {
  base_url: string;
  /** P-362：`base_url` 是否来自用户显式配置；默认兜底（6006）时为 `false`。
   *  旧回体没有该键时按 `undefined` 走兼容分支（面板判 `!== false` ⇒ 仍显示地址）。 */
  base_url_configured?: boolean;
}

export type GpuEnvironmentCheck = EnvironmentCheck;

export interface VramEnvironmentCheck extends EnvironmentCheck {
  /** 拿不到显存总量时是 `null`（后端 `_vram_item`）。 */
  total_gb: number | null;
  /** 本地轨要求的下限（后端 `LOCAL_TRACK_MIN_VRAM_GB`）。 */
  required_gb: number;
}

export interface FfmpegEnvironmentCheck extends EnvironmentCheck {
  /** 解析到的 ffmpeg 路径；没找到时是 `null`。 */
  path: string | null;
}

export interface EnvironmentReport {
  /** 四格全绿（后端 `all(...)`）。面板另行逐格计数，不靠这一格猜。 */
  ok: boolean;
  comfyui: ComfyUiEnvironmentCheck;
  gpu: GpuEnvironmentCheck;
  vram: VramEnvironmentCheck;
  ffmpeg: FfmpegEnvironmentCheck;
}

// ── 超时 / 重试 ────────────────────────────────────────────────────────

/** 请求超时。后端最坏约 12 秒（ComfyUI 探活 2s ＋ nvidia-smi 10s，串行），再留 8s 余量。 */
export const ENVIRONMENT_REQUEST_TIMEOUT_MS = 20_000;

/** 长诊断值上屏的最大长度；完整值留在 `title` 上（见 `truncateDiagnosticValue`）。 */
export const ENVIRONMENT_DIAGNOSTIC_MAX_LENGTH = 64;

// ── 上屏文案 ───────────────────────────────────────────────────────────

/** 偏好页左栏的小节名（R3 第三节）。 */
export const ENVIRONMENT_ENTRY_LABEL = "环境";

export const ENVIRONMENT_PANEL_TITLE = "环境自检";
export const ENVIRONMENT_PANEL_SUBTITLE =
  "诊断值只在这台机器上显示，不写日志、不上传。";

export const ENVIRONMENT_LABEL_COMFYUI = "ComfyUI";
export const ENVIRONMENT_LABEL_GPU = "GPU";
export const ENVIRONMENT_LABEL_VRAM = "VRAM";
export const ENVIRONMENT_LABEL_FFMPEG = "ffmpeg";

export const ENVIRONMENT_STATUS_OK = "正常";
export const ENVIRONMENT_STATUS_MISSING = "缺失";

/** 总况一句：全绿给「4 项全部就绪」，否则给缺几项（总数一起说清，免得读者以为只查了缺的）。 */
export function environmentSummaryText(total: number, failed: number): string {
  return failed === 0 ? `${total} 项全部就绪` : `${failed} 项需要处理（共 ${total} 项）`;
}

export const ENVIRONMENT_LOADING_LABEL = "正在自检环境…";
export const ENVIRONMENT_LOADING_HINT =
  "最长约 12 秒：ComfyUI 探活最长 2 秒，nvidia-smi 最长 10 秒。";

export const ENVIRONMENT_LOAD_FAILED = "环境自检失败";
export const ENVIRONMENT_REFRESH_LABEL = "重新检查";
export const ENVIRONMENT_RETRY_LABEL = "重试";

export const ENVIRONMENT_COMFYUI_ADDRESS_LABEL = "连接地址";
export const ENVIRONMENT_FFMPEG_PATH_LABEL = "ffmpeg 路径";

/** 缺项格的指路前缀（后端 hint 本身是可执行的动作句，这里只加一个角色标签）。 */
export const ENVIRONMENT_HINT_PREFIX = "怎么处理：";

// ── 本地诊断值：脱敏与截短（B65）──────────────────────────────────────

/** 敏感键名（大小写不敏感）：只用于**非 URL 文本**里的 `key=…` / `key: …` / JSON。
 *  URL 查询串不看键名——**整段去掉**（见 `redactUrlCandidate`；键名不可穷举）。 */
const SENSITIVE_KEY_PATTERN =
  /^(?:access[_-]?token|api[_-]?key|apikey|auth|authorization|client[_-]?secret|credential|key|passwd|password|policy|private[_-]?key|secret|session|sig|signature|token|x-amz-credential|x-amz-security-token|x-amz-signature)$/i;

/** 文案里的 URL 候选（句中、句首都认；到空白/引号/中文标点为止）。 */
const URL_CANDIDATE_PATTERN =
  /[a-z][a-z0-9+.-]*:\/\/[^\s"'<>`，。；：！？、（）【】]+/gi;

/** URL 末尾可能粘上的英文标点（`…?token=x,` 这种）；解析前摘掉、解析后按原值接回。 */
const URL_TRAILING_PUNCTUATION = /[.,;:!?)\]}]+$/;

/** 无 scheme 的 userinfo：`user:pass@10.0.0.5:6006`（B65）。 */
const SCHEMELESS_PASSWORD_USERINFO =
  /([A-Za-z0-9._%+-]+):([^\s@/?#]+)@([A-Za-z0-9.-]+(?::\d+)?)/g;

/** 无 scheme、只有用户名：`alice@10.0.0.5:6006`（带端口才认，免得把邮箱打码）。 */
const SCHEMELESS_USERNAME_USERINFO = /([A-Za-z0-9._%+-]+)@(?=[A-Za-z0-9.-]+:\d+)/g;

/** `"token": "SECRET"` / `'password': 'x'`（JSON / 引号键）。 */
const QUOTED_KEY_VALUE_PATTERN =
  /(["'])([A-Za-z][A-Za-z0-9_-]*)\1\s*([:=])\s*("[^"]*"|'[^']*'|[^\s,;}，。；、]+)/g;

/** `token: SECRET` / `Authorization: Bearer SECRET`（裸键冒号；值到行尾/逗号/中文标点）。
 *  值里允许空格——header 形态（`Bearer <token>`）整段遮，不能只遮第一个词。 */
const COLON_KEY_VALUE_PATTERN =
  /(^|[\s,{;，。；：、])([A-Za-z][A-Za-z0-9_-]*)\s*:\s*([^\n,;}，。；、]+)/g;

/** `token=SECRET` / `?token=…` / 路径里 `\token=…`。 */
const KEY_VALUE_PATTERN =
  /(^|[\s?&;#，。；：！？、（）\\/])([A-Za-z][A-Za-z0-9_-]*)=([^&;#\s，。；：！？、（）]+)/g;

/** 家目录用户名：`C:\Users\alice\…` / `\\server\Users\alice\…` / `/home/alice/…`。 */
const USERS_SEGMENT_PATTERN = /(\\Users\\)([^\\\s]+)/gi;
const POSIX_HOME_PATTERN = /(\/(?:home|Users)\/)([^/\s]+)/gi;

/** UNC 前缀 `\\server\share`：server 与 share 都遮（B65）。 */
const UNC_PREFIX_PATTERN = /\\\\[^\\\s]+\\[^\\\s]+/g;

/** 解析失败时整段隐藏（fail-safe：宁可少一条诊断值，也不赌它不含凭据）。 */
const UNPARSABLE_URL_MARKER = "[地址无法解析，已隐藏]";

/** 单个 URL：userinfo 换 `***@`；**search/hash 整段去掉**；拆不动就整段隐藏。 */
function redactUrlCandidate(raw: string): string {
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    return UNPARSABLE_URL_MARKER;
  }
  let changed = false;
  if (parsed.username !== "" || parsed.password !== "") {
    // Why 留 `***@`：让读者看出这里原本有凭据，又拿不到凭据本身。
    parsed.username = "***";
    parsed.password = "";
    changed = true;
  }
  const hadSearch = parsed.search !== "";
  const hadHash = parsed.hash !== "";
  // Why 整段去 search/hash（而不是按敏感键名挑）：查询键名不可穷举——
  // `X-Amz-Signature`、任意 `foo` 都可能是凭据；诊断只需要 origin+path 就能定位。
  if (hadSearch) {
    parsed.search = "";
    changed = true;
  }
  if (hadHash) {
    parsed.hash = "";
    changed = true;
  }
  if (!changed) return raw; // 无凭据、无参数：按原值返回（避免 URL 规范化改掉诊断值）
  return `${parsed.toString()}${hadSearch ? "?…" : ""}${hadHash ? "#…" : ""}`;
}

/** `base_url` 专用：当 URL 拆（整段去 search/hash、遮 userinfo）；拆不动就整段隐藏。
 *  Why 单独一支：无 scheme 的坏地址不会被 `URL_CANDIDATE_PATTERN` 命中，通用脱敏器认不出
 *  它是 URL；而 `base_url` 已知**就是**一个地址，解析失败就该 fail-safe 隐藏。 */
export function redactBaseUrl(value: string): string {
  return redactUrlCandidate(value.trim());
}

/**
 * 上屏前脱敏（**所有动态串共用这一支**：detail／hint／base_url／path／错误 message）。
 *
 * 四步：
 * 1. 文案里的 URL 候选逐个过 `new URL`：userinfo 换 `***@`、**search/hash 整段去掉**
 *    （查询键名不可穷举，参数值一律不上屏）；解析失败**整段隐藏**（fail-safe）；
 * 2. 无 scheme 的 userinfo（`user:pass@host:port` / `alice@host:port`）同样遮用户段；
 * 3. 非 URL 文本里的敏感键值：`token=…`、`token: …`、`"token": "…"`（JSON）换 `***`；
 * 4. 路径：`\Users\<名>` / `/home|Users/<名>` 打码；UNC 前缀 `\\server\share` 遮 server 与 share。
 *
 * Why 不只在 API 层做：屏幕是唯一展示面，而失败 `hint` 会拼 `base_url`、错误 message 是
 * `str(error)` 原值——三处都过同一支，才不会漏一条缝。
 * 边界（照实记录）：非 URL 文本里**非敏感键名**的 `foo=…` 不打码（无判据、乱打会把诊断值毁掉）；
 * 不在 `\Users\` / `home|Users` / UNC 前缀位置的不透明路径段若本身是密钥，无法与正常路径区分。
 * 面板**字段白名单**（只显示 ok/detail/hint/base_url/path）保证不整段 JSON 上屏。
 */
export function redactDiagnosticValue(value: string): string {
  if (value === "") return value;
  let output = value.replace(URL_CANDIDATE_PATTERN, (candidate) => {
    const trailing = URL_TRAILING_PUNCTUATION.exec(candidate)?.[0] ?? "";
    const core = trailing === "" ? candidate : candidate.slice(0, -trailing.length);
    return `${redactUrlCandidate(core)}${trailing}`;
  });
  output = output
    .replace(SCHEMELESS_PASSWORD_USERINFO, "***@$3")
    .replace(SCHEMELESS_USERNAME_USERINFO, "***@")
    .replace(
      QUOTED_KEY_VALUE_PATTERN,
      (match, quote: string, key: string, separator: string) =>
        SENSITIVE_KEY_PATTERN.test(key) ? `${quote}${key}${quote}${separator}***` : match,
    )
    .replace(COLON_KEY_VALUE_PATTERN, (match, prefix: string, key: string) =>
      SENSITIVE_KEY_PATTERN.test(key) ? `${prefix}${key}: ***` : match,
    )
    .replace(KEY_VALUE_PATTERN, (match, prefix: string, key: string) =>
      SENSITIVE_KEY_PATTERN.test(key) ? `${prefix}${key}=***` : match,
    )
    .replace(USERS_SEGMENT_PATTERN, "$1***")
    .replace(POSIX_HOME_PATTERN, "$1***")
    .replace(UNC_PREFIX_PATTERN, "\\\\***\\***");
  return output;
}

/** 长值居中截短：头尾都留，避免只剩一串盘符或只剩尾部文件名。完整值由调用点放 `title`。 */
export function truncateDiagnosticValue(
  value: string,
  maxLength: number = ENVIRONMENT_DIAGNOSTIC_MAX_LENGTH,
): string {
  if (value.length <= maxLength) return value;
  if (maxLength <= 1) return "…";
  const keptPerSide = Math.floor((maxLength - 1) / 2);
  return `${value.slice(0, keptPerSide)}…${value.slice(value.length - keptPerSide)}`;
}
