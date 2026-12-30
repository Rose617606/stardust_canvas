/** R 族「水印配置口」（A11）—— 路径常量、URL 构造器、回体形状与文案。
 *
 * ## 这条口是谁（后端坐标逐条核对）
 *
 * | 这一条 | 路由 | 本仓出处 | 备注 |
 * |---|---|---|---|
 * | `setWatermarkEnabled` | `POST /api/watermark/config` | `src/server/routers/watermark_config.py:104`（装饰器） | **`@HttpCode(200)`** |
 *
 * 回体 `{ok, enabled}`（`watermark_config.py:122`）——`enabled` 是后端归一化后的值
 * （`enabled === undefined ⇒ true`，否则 `Boolean(enabled)`）。
 *
 * ## 这个开关的**下游是谁**（核对过，不猜）
 *
 * 进程内存里的一颗开关，喂 `src/canvas/watermark_apply.py` 的 `WatermarkApply`：
 *
 * | 环节 | 出处 |
 * |---|---|
 * | 开关本体（进程内存、默认**开**） | `WatermarkApply` 的 `self.enabled = True` |
 * | 只读它的一处出口 | `precheck`：`enabled=false` ⇒ 跳过打水印 |
 * | 打水印本身（图/视频叠 logo、音频插节奏标记） | `apply_staged` 一族 |
 * | 值变化才记日志 | `set_enabled` 里 |
 *
 * ★ **写入口**：`POST /api/watermark/config`（面板开关变化时发）。本仓用
 * `localStorage` 存「用户上次的选择」（默认 `true`），浮面首次挂载时推一次。
 *
 * ## UI 形态（本仓）
 *
 * | 面 | 本仓落点 |
 * |---|---|
 * | 入口 | 画布工具清单里的「水印设置」一项（`canvas/CanvasToolDock.tsx`） |
 * | 面板 | 一层小面板（`WatermarkDialog`）：开关行＋状态行 |
 * | 开关 | `checked = !(watermarkEnabled ?? true)`（选中＝水印被关掉） |
 * | 开关的埋点 | `data-action-ui-id="settings.remove-watermark-toggle"` |
 *
 * ## 文案（取自中文语言表）
 *
 * | 常量 | 文案 |
 * |---|---|
 * | chip 名 | 水印设置 |
 * | 开关名 | 去除水印 |
 * | 开关说明 | 关闭 AI 生成内容中的可见水印。仅对未来生成内容生效，已生成的资产保留原状。 |
 * | 状态行 | 当前：{{status}}／有水印／无水印 |
 *
 * ## 本仓映射（先说清）
 *
 * 1. **`localStorage` 当落盘值**：本仓没有桌面层 ⇒ 用浏览器 `localStorage` 当那份
 *    「用户上次的选择」，并在浮面首次挂载时**推一次**。**只在存过值时推**——
 *    没存过就不碰网关（保持它自己的默认）。
 * 2. **「关了就隐藏 chip」这条规则不做**：设置页是**另一个常驻入口**（chip 只是它的
 *    快捷键）。本仓没有设置页 ⇒ 照这条做会把开关**锁死在"关"**（钮没了、
 *    再也开不回来）。按 #31 标准，这条规则的前提在本仓不成立 ⇒ 不做。
 */

// ── 路径常量（契约对账读的就是这里）────────────────────────────────────

/** `POST /api/watermark/config`（`Post("api/watermark/config")`＋`@HttpCode(200)`）。 */
export const WATERMARK_CONFIG_API_PATH = "/api/watermark/config";

/** 体键 `ENABLED_KEY`（后端 `watermark_config.py:51`；`body?.enabled`）。 */
export const WATERMARK_ENABLED_KEY = "enabled";

// ── URL 构造器（带基址；调用点统一 `doFetch(构造器(...), { method })`＝形状 C）──

export function watermarkConfigUrl(baseUrl: string): string {
  return `${baseUrl}${WATERMARK_CONFIG_API_PATH}`;
}

// ── 回体形状（`watermark_config.py:122`）──────────────────────────

export interface WatermarkConfigResult {
  /** 恒 `true`（`{"ok": True, "enabled": enabled}`）。 */
  ok: boolean;
  /** 后端归一化后的**当前值**（`enabled === undefined ⇒ true`，否则 `Boolean(enabled)`）。 */
  enabled: boolean;
}

// ── 出网错误码（`watermark_config.py` 与 `server/app.py` 核对过）──────────

/** 体不是合法 JSON（`watermark_config.py:46` 的 `INVALID_JSON_CODE`；与 `app.py` 同值）。 */
export const INVALID_JSON_CODE = "INVALID_JSON";

// ── 文案（取自中文语言表；出处见件头表）──────────────────────────────

/** chip 的无障碍名／提示（`canvas.watermark.settings`，zh「水印设置」）。 */
export const WATERMARK_CHIP_LABEL = "水印设置";

/** 开关名（`settings.removeWatermark`，zh「去除水印」）。 */
export const WATERMARK_REMOVE_LABEL = "关闭水印";

/** 开关说明（`settings.removeWatermarkDesc`）。 */
export const WATERMARK_REMOVE_DESC =
  "关闭 AI 生成内容中的可见水印；该设置只影响之后生成的内容，已有资产保持原样。";

/** 状态行（`settings.watermarkStatusCurrent`／`Off`／`On`）。 */
export const WATERMARK_STATUS_CURRENT_PREFIX = "当前：";
export const WATERMARK_STATUS_ON = "有水印";
export const WATERMARK_STATUS_OFF = "无水印";

/** 写失败时的一句话（**本仓加法**：本仓没有主进程日志通道，失败必须让用户看见
 * （本仓底线 7）⇒ 面板内 role=alert。 */
export const WATERMARK_SAVE_FAILED = "水印设置更新未成功";

/** 面板标题（**本仓加法**：本仓没有设置页 ⇒ 落成「水印设置」小面板）。 */
export const WATERMARK_PANEL_TITLE = "水印设置";

// ── localStorage 那份「用户上次的选择」（**本仓映射**，见件头第 1 条）────

/** 存储键。取带命名空间的一串，避免与宿主页面上别的应用撞键。 */
export const WATERMARK_ENABLED_STORAGE_KEY = "flow-smith.watermark.enabled";
