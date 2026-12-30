/** N 族「项目归档」（B11）—— 路径常量、URL 构造器、形状与文案。
 *
 * ## 这两条口是谁（后端坐标逐条实读）
 *
 * | 本文件这条 | 路由 | 出处（py） | 成功码 |
 * |---|---|---|---|
 * | `ARCHIVE_EXPORT_ZIP_API_PATH` | `POST /api/projects/archive/export-zip` | `server/routers/project_archive.py` 的 `export_zip_route`（装饰器） | **200** |
 * | `ARCHIVE_IMPORT_ZIP_API_PATH` | `POST /api/projects/archive/import-zip` | `src/server/routers/project_archive.py` 的 `import_zip_route`（`IMPORT_ZIP_PATH`） | **200** |
 *
 * ★ **两条都是本仓自创面**——zip 打包/解包两器落在后端
 * （`src/canvas/archive_bundler.py`），故开了这两条路由当出口（O-2 说明第二段）。
 *
 * ★ **五条内部步骤口**（`prepare-export`／`export`／`asset-hashes`／`import`／
 * `rewrite-vault-paths`，`prepare_export_route`／`export_route`／`asset_hashes_route`／`import_route`／`rewrite_vault_paths_route`）**前端不直连**——
 * 它们是导出/导入流程的**内部步骤**，由
 * 服务层**直调函数**（`archive_bundler.py` 的 `snapshot_vault`／`build_asset_hashes`／
 * `export_opencode_data`／`import_opencode_data`／`rewrite_vault_paths`，见该件模块头
 * 「与 O-1 五条的调用关系」）。⇒ 前端只接上面两条 zip 口，五条内部口在本说明第 4 节逐条记录。
 *
 * ## UI 形态（本仓面板化）
 *
 * | 行为 | 本仓 |
 * |---|---|
 * | 触发 | 面板里两颗钮（文案见下） |
 * | 导出流程 | 路径输入 → 面板内状态行 |
 * | 导入流程 | 路径输入 → 面板内状态行 |
 * | 导出成功动作 | 新标签取原件（见文件尾） |
 * | 进度 | 无进度、无取消（后端无通道，记录） |
 *
 * ## 文案（取自中文语言表）
 *
 * | 常量 | 文案 |
 * |---|---|
 * | 导出中／已导出／导出失败 | 正在导出项目／项目已导出／导出失败 |
 * | 导入中／已导入／部分未恢复／导入失败 | 正在导入项目／项目已导入／项目已导入，但部分会话未恢复／导入失败 |
 * | 目的地落在项目内（失败原因档） | 不能保存到当前项目目录内，请选择项目外的文件夹 |
 *
 * ★ 两条流程的**结果面在本仓是面板内一行状态**（标题＋路径）——本仓**没有 toast 层**
 * （B10 已记录同一条）。**进度与取消不做**（后端无进度/取消通道：无 `AbortSignal` 通道，
 * 本仓服务层也没有这个调用方）；**「在文件资源管理器打开」不做**
 * （本仓无桌面层）⇒ 等价动作＝新标签取原件（`/api/local-file?path=`，同例＝
 * `files/FilePanel.tsx` 的「打开」）。
 */

// ── 路径常量（两条直用；契约对账读的就是这里）──────────────────────────

/** `POST /api/projects/archive/export-zip`（自创面；`export_zip_route`／`EXPORT_ZIP_PATH`）。 */
export const ARCHIVE_EXPORT_ZIP_API_PATH = "/api/projects/archive/export-zip";

/** `POST /api/projects/archive/import-zip`（自创面；`import_zip_route`／`IMPORT_ZIP_PATH`）。 */
export const ARCHIVE_IMPORT_ZIP_API_PATH = "/api/projects/archive/import-zip";

// ── URL 构造器（带基址；调用点统一 `doFetch(构造器(...), { method })`）───

export function archiveExportZipPath(baseUrl: string): string {
  return `${baseUrl}${ARCHIVE_EXPORT_ZIP_API_PATH}`;
}

export function archiveImportZipPath(baseUrl: string): string {
  return `${baseUrl}${ARCHIVE_IMPORT_ZIP_API_PATH}`;
}

// ── 回体形状（`archive_bundler.py` 实读）───────────────────────────────

/** `export-zip` 回体四键（`src/canvas/archive_bundler.py` 的 `_write_archive` 完全一致）。 */
export interface ArchiveExportResult {
  /** 归档 zip 的绝对路径（缺省落点＝工作区同级目录）。 */
  filePath: string;
  /** 落盘后的文件大小（字节）。 */
  size: number;
  /** 打进包的 OpenCode 会话数（本仓恒 0——无会话库，O-2 说明差异 1）。 */
  opencodeSessionCount: number;
  /** 内容寻址去重掉的别名数。 */
  dedupAliasCount: number;
}

/** `import-zip` 回体七键（`src/canvas/archive_bundler.py` 的 `import_project_from_zip` 完全一致）。 */
export interface ArchiveImportResult {
  /** 解包后的项目目录（绝对路径）。 */
  targetDir: string;
  /** 落位目录名（撞名时会带 `-2`／`-3` 后缀）。 */
  name: string;
  /** 归档 manifest 里的原名。 */
  originalName: string;
  /** 已回填的会话数（本仓恒 0）。 */
  opencodeSessionCount: number;
  /** manifest 声明的会话数（本仓恒 0）。 */
  expectedOpencodeSessionCount: number;
  /** 会话回填的错误（null ＝ 没出错；本仓空支恒 null）。 */
  opencodeImportError: string | null;
  /** 重化出来的别名数（硬链接/拷贝）。 */
  rematerializedAliasCount: number;
}

// ── 文案（面板；入口形态见件头）───────────

/** 面板标题与副题（本仓自造，记录 #31 第四节）。 */
export const ARCHIVE_PANEL_TITLE = "项目备份与恢复";
export const ARCHIVE_PANEL_SUBTITLE =
  "把当前项目保存为一个备份包（.zip）；从备份包恢复出一个项目目录。";

/** 两节的一句话说明（本仓自造；语义完全对齐后端两器：`archive_bundler.py` 头注）。
 * ★ 用语改版：两行同时承担「备份／恢复」两组的分组标题。 */
export const ARCHIVE_EXPORT_SECTION_HINT =
  "备份：把当前项目完整保存为备份包（.zip，含 vault 快照；内容寻址去重）。";
export const ARCHIVE_IMPORT_SECTION_HINT =
  "恢复：从备份包（.zip）恢复出一个项目目录（不碰当前工作区）。";

/** 两个动作钮（用语改版）。
 * ★ 用语改版：导入项目→「从备份恢复」、导出当前项目→「备份当前项目」。
 *   改版理由：面板已改叫「项目备份与恢复」，动作随面板用词，避免"备份页里点导出"。 */
export const ARCHIVE_IMPORT_ACTION_LABEL = "从备份包恢复";
export const ARCHIVE_EXPORT_ACTION_LABEL = "备份当前项目";

/** 状态行标题（用语改版）。 */
export const ARCHIVE_EXPORT_IN_PROGRESS = "项目备份进行中";
export const ARCHIVE_EXPORT_SUCCESS = "项目已备份";
export const ARCHIVE_EXPORT_FAILED = "备份未成功";
export const ARCHIVE_IMPORT_IN_PROGRESS = "项目恢复中";
export const ARCHIVE_IMPORT_SUCCESS = "项目已恢复";
export const ARCHIVE_IMPORT_PARTIAL = "项目已恢复，但部分会话未能恢复";
export const ARCHIVE_IMPORT_FAILED = "恢复未成功";

/** 结果行动作：新标签取备份包原件（浏览器等价「在文件资源管理器中打开」；见件头）。 */
export const ARCHIVE_EXPORT_OPEN_LABEL = "打开备份包";

/** 落点提示两行（本仓自造；后端缺省语义＝`archive_bundler.py` 的 `resolve_destination_root`）。 */
export const ARCHIVE_EXPORT_DEST_LABEL = "保存备份到（可留空）";
export const ARCHIVE_EXPORT_DEST_PLACEHOLDER =
  "留空 ⇒ 落工作区同级目录（<项目名>-<时间戳>.zip）";
export const ARCHIVE_IMPORT_ZIP_LABEL = "备份包（.zip）路径";
export const ARCHIVE_IMPORT_ZIP_PICK_LABEL = "选择备份包";
export const ARCHIVE_IMPORT_ZIP_PLACEHOLDER =
  "必填：备份包（.zip）的绝对路径（从备份结果里取）";
export const ARCHIVE_IMPORT_DEST_LABEL = "恢复到这个文件夹（可留空）";
export const ARCHIVE_IMPORT_DEST_PLACEHOLDER =
  "留空 ⇒ 恢复到工作区同级目录下、按备份包原名新建";

/** 前置校验三行（**前端只拦本地就能判死的格子**——不越权猜服务端校验）。 */
export const ARCHIVE_IMPORT_ZIP_REQUIRED = "请先填备份包（.zip）的路径";
/** 备份落点语义＝**一个 .zip 文件**（不是目录）。手打成目录时本地先拦，
 *  避免把 `C:\B59` 这种已存在目录发给后端换回 400（P-140b 真机）。 */
export const ARCHIVE_EXPORT_DEST_NOT_ZIP =
  "备份目的地要写成 .zip 文件路径（例如 C:\\作品\\项目.zip）";

/** 两条 POST 的体键（完全对 `project_archive.py` 的 `_EXPORT_ZIP_FIELDS`／`_IMPORT_ZIP_FIELDS`）。 */
export const ARCHIVE_EXPORT_DEST_KEY = "destPath";
export const ARCHIVE_IMPORT_ZIP_KEY = "zipPath";
export const ARCHIVE_IMPORT_DEST_KEY = "destDir";
