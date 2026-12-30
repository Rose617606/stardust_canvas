/** I 族「文件读写」的**端点常量与上屏文案** —— 每一项都带出处。
 *
 * 坐标（仓库约定）：本仓库源码按「路径 ＋ 符号名」引用；行号只作附注。
 *
 * ⚠️ 端点是 `/` 开头的导出常量：契约对账
 * （`tests/contract/test_frontend_backend_routes.py`）要求它们**落在真请求点上**才算数，
 * 所以它们只准住在客户端模块里、不许写进组件（#67②）。
 */

// ── 端点（本仓路由常量）───────────────────────────
export const WORKSPACE_API_PATH = "/api/workspace";
export const FILES_API_PATH = "/api/files";
export const FILES_DELETE_API_PATH = "/api/files/delete";
export const FILES_MKDIR_API_PATH = "/api/files/mkdir";
export const FILES_RENAME_API_PATH = "/api/files/rename";
export const FILES_FORK_RENAME_API_PATH = "/api/files/fork-rename";
export const FILES_MOVE_API_PATH = "/api/files/move";
export const FILES_COPY_API_PATH = "/api/files/copy";
export const FILES_DUPLICATE_API_PATH = "/api/files/duplicate";
export const FILES_CONTENT_API_PATH = "/api/files/content"; // （PUT 写 / GET 读同一路径）
export const FILES_ADOPT_API_PATH = "/api/files/adopt";
export const FILES_CHECK_CONFLICTS_API_PATH = "/api/files/check-conflicts";
export const FILES_DIRS_API_PATH = "/api/files/dirs";
export const LOCAL_FILE_API_PATH = "/api/local-file";
export const FILES_SCAN_MEDIA_API_PATH = "/api/files/scan-media";
export const FILES_WORKSPACE_SUMMARY_API_PATH = "/api/files/workspace-summary";
export const FILES_MENTION_SEARCH_API_PATH = "/api/files/mention-search";

// ── 业务上限（后端约定）─────────────────────────────────────────────
/** `MAX_BATCH_PATHS`（后端 `canvas/file_ops.py` 的同名常量，值来自）：批量口一次 100 条。 */
export const MAX_BATCH_PATHS = 100;
/** adopt 的幂等头名（后端 `file_writes.py:92` `ADOPT_IDEMPOTENCY_HEADER`）。 */
export const ADOPT_IDEMPOTENCY_HEADER = "idempotency-key";

// ── 扩展名 → 业务类型（与后端 `canvas/media_file_types.py` 的 `EXT_TYPE_MAP` 同表）──
//
// Why 前端也留一份：树上的图标与"能不能预览"要按类型分，而列表口回的 `type`
// 是**后端按同一张表**算的（`files_read_service.py` 的 `EXT_TYPE_MAP`）——
// 这张表只服务"还没有后端条目"的两种输入：冲突框里贴进来的名字、adopt 的源文件名。
export const FILE_TYPE_BY_EXTENSION: Readonly<Record<string, string>> = {
  ".png": "image",
  ".jpg": "image",
  ".jpeg": "image",
  ".webp": "image",
  ".gif": "image",
  ".bmp": "image",
  ".svg": "image",
  ".heic": "image",
  ".heif": "image",
  ".mp4": "video",
  ".mov": "video",
  ".avi": "video",
  ".mkv": "video",
  ".webm": "video",
  ".mp3": "audio",
  ".wav": "audio",
  ".aac": "audio",
  ".flac": "audio",
  ".ogg": "audio",
  ".m4a": "audio",
  ".txt": "text",
  ".md": "text",
  ".json": "text",
  ".pdf": "file",
  ".docx": "file",
  ".csv": "file",
  ".xlsx": "file",
  ".pptx": "file",
  ".htable": "file",
};

// ── 上屏文案（取**语言包**里的中文资源）──
export const FILE_PANEL_TITLE = "文件"; // 面板标题（侧栏页签 canvasAssets.canvasTab＝「画布」；本面板是它的文件面）
export const FILE_PANEL_NEW_FOLDER = "创建文件夹"; // fileExplorer.newFolder，
export const FILE_PANEL_REFRESH = "刷新"; // fileExplorer.refresh，
export const FILE_PANEL_TREE_VIEW = "树形视图"; // fileExplorer.treeView，
export const FILE_PANEL_GRID_VIEW = "网格视图"; // fileExplorer.gridView，
export const FILE_PANEL_SEARCH_PLACEHOLDER = "搜索文件"; // fileExplorer.searchPlaceholder，
export const FILE_PANEL_CLEAR_SEARCH = "清除搜索"; // fileExplorer.clearSearch，
export const FILE_PANEL_EMPTY_FOLDER = "还没有文件，开始创作吧"; // fileExplorer.emptyFolder，
export const FILE_PANEL_NO_MATCHING_FILES = "没有找到匹配的文件"; // fileExplorer.noMatchingFiles，
export const FILE_PANEL_EMPTY_HINT = "生成出来的文件会出现在这里。"; // fileExplorer.localStorageHint，
export const FILE_PANEL_RENAME = "重命名"; // fileExplorer.rename，
export const FILE_PANEL_DELETE_FILE = "删除文件"; // fileExplorer.deleteFile，
export const FILE_PANEL_DELETE_FOLDER = "删除整个文件夹"; // fileExplorer.deleteFolder，
export const FILE_PANEL_DUPLICATE = "复制副本"; // fileExplorer.duplicate（英文键）+ duplicated＝「已复制」
export const FILE_PANEL_COPY_PATH = "复制路径"; // fileExplorer.copyPath，
export const FILE_PANEL_PATH_COPIED = "已复制路径"; // fileExplorer.pathCopied，
export const FILE_PANEL_MOVE = "移动到…"; // 行菜单「移动」（经文件夹挑选器；i18n 只有 moveFailed/moveTargetExists 两键）
export const FILE_PANEL_COPY = "复制到…"; // 同上（paste 那条；「粘贴」）
export const FILE_PANEL_OPEN = "打开"; // fileExplorer.open，
export const FILE_PANEL_CONFLICT_OVERWRITE = "覆盖"; // fileExplorer.conflictOverwrite，
export const FILE_PANEL_CONFLICT_RENAME = "重命名"; // fileExplorer.conflictRename，
export const FILE_PANEL_ADOPT = "认领到工作区"; // adopt 的入口
export const FILE_PANEL_ADOPT_HINT =
  "认领范围限于工作区里的文件（本部署中，首页暂存目录就是工作区本身）。"; // 口径说明（死导出：目前无消费方），见 `src/canvas/file_ops.py` 的 `adopt_files_op` 的宿主对位表
export const FILE_PANEL_TARGET_DIR = "目标目录"; // 面板自建的目录选择器标题
export const FILE_PANEL_CANCEL = "取消";
export const FILE_PANEL_CONFIRM = "确定";

/** `{{name}}` 模板保留 `{name}` 占位（与 i18n 的插值形状一致，禁各写一式）。 */
export function filePanelDeleteFileConfirm(name: string): string {
  return `确定删除文件 "${name}" 吗？删除后 10 秒内可撤销；之后不可恢复。`; // fileExplorer.deleteFileConfirm，—— ★本仓的取舍：删除先经 `buffer_delete` 移入 `.stardust/trash`，10 秒内可撤销（`restore`），超时 `promote` → `trash_item`（本部署未配 main bridge ⇒ 非 production 支降级 `fs.rm`）⇒ 之后不可恢复。
}

export function filePanelDeleteFolderConfirm(name: string): string {
  return `确定删除文件夹 "${name}" 及其所有内容吗？删除后 10 秒内可撤销；之后不可恢复。`; // fileExplorer.deleteFolderConfirm，—— ★本仓的取舍：同上一句（10 秒缓冲撤销、之后不可恢复）
}

export function filePanelDeleteMultipleConfirm(count: number): string {
  return `确定删除选中的 ${count} 项吗？删除后 10 秒内可撤销；之后不可恢复。`; // fileExplorer.deleteMultipleConfirm，—— ★本仓的取舍：同上两句（10 秒缓冲撤销、之后不可恢复）
}

export function filePanelConflictDescription(name: string): string {
  return `「${name}」已存在于目标位置。`; // fileExplorer.conflictDescription，
}

export function filePanelMoveTargetExists(name: string): string {
  return `目标位置已有 "${name}"，这次移动做不了`; // fileExplorer.moveTargetExists，
}

export function filePanelCreateFailed(name: string): string {
  return `创建失败: ${name}`; // fileExplorer.createFailed，
}

// ── 错误面（后端 `{code, message}` → 上屏一句话；message 照发不吞）──────
export const FILE_PANEL_RENAME_FAILED = "重命名未成功"; // fileExplorer.renameFailed，
export const FILE_PANEL_DELETE_FAILED = "删除失败"; // fileExplorer.deleteFailed，
export const FILE_PANEL_MOVE_FAILED = "移动失败"; // fileExplorer.moveFailed，
export const FILE_PANEL_DUPLICATE_FAILED = "复制副本未成功"; // fileExplorer.duplicateFailed，
export const FILE_PANEL_COPY_FAILED = "复制失败"; // fileExplorer.copyFailed（英文键）
export const FILE_PANEL_EMPTY_NAME = "名称不能为空";
export const FILE_PANEL_NAME_SEPARATOR = "名称不能包含路径分隔符";
