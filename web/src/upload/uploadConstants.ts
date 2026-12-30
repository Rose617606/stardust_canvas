/** 上传族的**端点常量与上屏文案** —— 每一项都带出处。
 *
 * ⚠️ 端点是 `/` 开头的导出常量：契约对账
 * （`tests/contract/test_frontend_backend_routes.py`）要求它们**落在真请求点上**才算数，
 * 所以它们只准住在客户端模块里、不许写进组件（规矩 #67②）。
 */

// ── 端点 ─────────────────────────────
export const UPLOAD_API_PATH = "/api/upload"; //
export const UPLOAD_COMMIT_API_PATH = "/api/upload/commit"; //
export const UPLOAD_COMMIT_ABORT_API_PATH = "/api/upload/commit/abort"; //
export const UPLOAD_COMMIT_FINALIZE_API_PATH = "/api/upload/commit/finalize"; //
export const UPLOAD_STAGING_DELETE_API_PATH = "/api/upload/staging/delete"; //

/** 建媒体卡的路由（`API_PATHS.canvasMediaNode`）。 */
export const MEDIA_NODE_API_PATH = "/api/canvas/media-node";

// ── H2/H3 导入两口 ──────────────────────────────
//
// H2 走 `/api/files/import-external`，H3 走 `/api/files/import-url`（两者都是后端路由表里的串）。
export const IMPORT_EXTERNAL_API_PATH = "/api/files/import-external"; //
export const IMPORT_URL_API_PATH = "/api/files/import-url"; // 网关路由

/** 一次导入的条数上限：后端 DTO `@ArrayMaxSize(100)`（`files_import.py` 的 `MAX_BATCH_PATHS`）。 */
export const MAX_IMPORT_ENTRIES = 100;

// ── 上屏文案（取**语言包**里的中文资源，不是 chunk 里的英文 fallback）──────
//
// 出处逐条：`assetPicker.title` 一族的中文资源在。
export const MEDIA_PICKER_TITLE = "选择资源"; // assetPicker.title，
export const MEDIA_PICKER_EMPTY = "没有符合条件的资源"; // assetPicker.empty.filtered，
export const MEDIA_PICKER_CHOOSE_FILE = "选择文件"; // assetPicker.upload.choose，
export const MEDIA_PICKER_UPLOADING = "上传中…"; // assetPicker.upload.uploading，
export const MEDIA_PICKER_UPLOAD_FAILED = "上传失败"; // assetPicker.upload.failed，
/** `{{name}} 类型不在允许范围内`（assetPicker.upload.typeRejected）。 */
export const MEDIA_PICKER_TYPE_REJECTED_SUFFIX = "类型不在允许范围内";
/**
 * 上传那一格的说明。原句是 `上传后自动加入画布；再次上传会替换当前选择`（hintSingle）
 * ——**后半句本仓不适用**：本菜单建完就关（与生成任务那条同一个节奏），没有"再次上传"的现场。
 * 只取前一截，已记录在案。
 */
export const MEDIA_PICKER_UPLOAD_HINT = "上传后自动加入画布";

// ── ★ P-359（根 P-271）：空节点那一路 ─────────────────────────
//
// 本仓 P-162 把建节点压成"必须先选文件"之后，「不选文件建立不了节点」。
// 文案是本仓自定——判据是 P-271 的「两条路并存」。
export const MEDIA_PICKER_CREATE_BLANK = "新建空白卡"; // 本仓自定（P-359）
/** 入口的 UI id（与 `asset-picker.upload.pick` 同一族）。 */
export const MEDIA_PICKER_CREATE_BLANK_UI_ID = "asset-picker.create-blank";
