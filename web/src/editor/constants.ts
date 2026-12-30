/** 文本编辑器层的共享值表：种类判定阈值、草稿保存节拍、DOM/UI 标记与正文读写端点。
 *
 * 这些值被编辑器模式判定、全屏壳、CodeMirror 宿主与正文 API 客户端共同读取；
 * 改值会挪动编辑器切换点或改变请求形状。
 */

// ── 编辑器种类判定 ─────────────────────────────────────────────────────

/** 正文字符数不超过 50 万时用富文本编辑器；超过才换源码编辑器（CodeMirror）。
 *  这是「用哪种编辑器」的判据，不是性能阈值（长度按 UTF-16 码元计）。 */
export const RICH_MARKDOWN_MAX_CHARS = 5e5;

/** 三种编辑器种类。 */
export type TextEditorMode = "plain-text" | "rich-markdown" | "source-markdown";

/** 纯文本扩展名；路径先小写化再按它判结尾。 */
export const PLAIN_TEXT_EXTENSION = ".txt";

// ── 保存与同步节拍 ─────────────────────────────────────────────────────

/** 正文草稿保存的防抖：800ms。
 *
 * 注：选区同步（`POST /api/canvas/selection`）另有 80ms 节拍，两条时间线
 * 互不相干。 */
export const DRAFT_SAVE_DEBOUNCE_MS = 800;

/** 选区同步的防抖：250ms，内容相同就不发。
 *
 * 零引用历史条目：它服务的 `POST /api/canvas/text-edit-state` 在当前网关
 * 没有路由；保留导出只为不破坏既有导出面，真正启用前先补那条路由。 */
export const EDITING_SELECTION_DEBOUNCE_MS = 250;

/** 编辑会话 id 的兜底前缀。
 *
 * 现行实现优先用 `crypto.randomUUID()`，本前缀仅在缺省时兜底；唯一消费方
 * （`POST /api/canvas/text-edit-state`）尚未接通，保留导出仅为兼容。 */
export const EDIT_SESSION_ID_PREFIX = "text-edit-";

// ── DOM / UI 标记 ───────────────────────────────────────────────────────

/** CodeMirror 父容器的 UI 标记；也用于判断焦点是否仍在源码编辑器内。 */
export const SOURCE_EDITOR_UI_ID = "canvas-text-large-markdown-editor";

/** 源码编辑区外层 div 的 UI 标记。 */
export const SOURCE_EDITOR_SURFACE_UI_ID = "canvas-text-source-editor-surface";

/** 全屏编辑壳的根类名。 */
export const FULLSCREEN_EDITOR_CLASS = "canvas-text-fullscreen-editor";

/** 「这是画布外壳层」的属性名。 */
export const CANVAS_CHROME_ATTRIBUTE = "data-canvas-chrome";

/** 全屏壳层级数值；已落进 CSS，组件不再把它当 JS 常量读。 */
export const FULLSCREEN_Z_INDEX = 10100;

// ── 正文读写 ───────────────────────────────────────────────────────────

/** 读正文：`POST /api/canvas/nodes/detail`，取文本节点的 `textContent`。 */
export const NODE_DETAIL_API_PATH = "/api/canvas/nodes/detail";

/** 写正文：`POST /api/canvas/text-node` 的改文件分支。 */
export const TEXT_NODE_API_PATH = "/api/canvas/text-node";

/** 写正文的模式：覆盖式保存。
 *
 * Why 显式发送而不吃默认值：另两个模式会在旧内容前后拼接；钉死 `replace`
 * 就把「覆盖」写进了请求体，将来默认值变了也影响不到这里。 */
export const TEXT_WRITE_MODE_REPLACE = "replace";

/** 读正文失败时的兜底：空串——与「空文件」同一结果。 */
export const EMPTY_TEXT_CONTENT = "";
