/** A 族「建节点面」七条口的**端点常量** —— 每一项都带出处。
 *
 * 坐标（仓库约定）：`G:行号` ＝ 网关打包产物（前缀含义见
 * 内部《坐标前缀表》，不在此内嵌副本）——
 * 这七条都是**网关侧**的 `CanvasController` 路由（控制器 一族），
 * 与渲染端 `API_PATHS` 表里的行号不是一套，别混。
 *
 * ⚠️ 端点是 `/` 开头的导出常量：契约对账
 * （`tests/contract/test_frontend_backend_routes.py`）要求它们**落在真请求点上**才算数，
 * 所以它们只准住在客户端模块里、不许写进组件（规矩 #67②）。
 */

// ── 端点（本仓 `src/server/app.py` 内联路由）──────────
export const NODES_DELETE_API_PATH = "/api/canvas/nodes/delete"; // `src/server/app.py` 的 `delete_nodes_route`
export const SPLIT_SUB_IMAGES_API_PATH = "/api/canvas/split-sub-images"; // `src/server/app.py` 的 `split_sub_images_route`
export const TEXT_NODE_APPLY_EDITS_API_PATH = "/api/canvas/text-node/apply-edits"; // `src/server/app.py` 的 `apply_edits_route`
export const TEXT_NODE_REVERT_EDITS_API_PATH = "/api/canvas/text-node/revert-edits"; // `src/server/app.py` 的 `revert_edits_route`
export const TABLE_NODE_API_PATH = "/api/canvas/table-node"; // `src/server/app.py` 的 `table_node_route`
export const ADD_NODE_API_PATH = "/api/canvas/add-node"; // `src/server/app.py` 的 `add_node_route`
export const FILE_NODE_API_PATH = "/api/canvas/file-node"; // `src/server/app.py` 的 `file_node_route`

/** 占位卡清理（`POST` ⇒ **204**，成功无响应体）。后端在 `src/server/routers/generation.py`
 *  的 `cleanup_placeholder_route`：`@Post("placeholder/cleanup")` ＋ **`@HttpCode(204)` 显式覆盖**
 *。节点不在／不是占位符时**同样 204**（幂等，`removePlaceholder` 早退）。 */
export const PLACEHOLDER_CLEANUP_API_PATH = "/api/canvas/placeholder/cleanup";

/** 一次锚点编辑的条数上限（后端 `edits` 的 `@ArrayMaxSize(100)`，`dto_whitelist.py` 的 `DTO_ROUTE_TEXT_NODE_APPLY_EDITS`）。
 *  ⚠️ 这个数是**申请**的条数，不是"改了多少处"。 */
export const MAX_TEXT_EDITS_PER_REQUEST = 100;

/** `viewMode` 的两个合法值（后端 `app.py` 的 `@IsIn(["card","preview"])`（值校验 `FILE_NODE_VIEW_MODE_VALUES`）；键白名单见 `dto_whitelist.py` 的 `DTO_ROUTE_FILE_NODE`）。 */
export const FILE_NODE_VIEW_MODES = ["card", "preview"] as const;

/** `rowHeight` 的合法值（后端取值集＝`src/canvas/table_node.py` 的 `TABLE_ROW_HEIGHTS`：low／medium／tall／extraTall）。 */
export const TABLE_ROW_HEIGHTS = ["low", "medium", "tall", "extraTall"] as const;

// ── 上屏文案（取**语言包**里的中文资源；键名逐条给出）──
export const NODE_OPS_DELETE_FAILED = "删除失败";
export const NODE_OPS_SPLIT_FAILED = "拆分失败";
export const NODE_OPS_CREATE_TABLE_FAILED = "建表格失败";
export const NODE_OPS_CREATE_FILE_FAILED = "建文件卡失败";
