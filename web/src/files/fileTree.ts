/** 文件面板的**纯逻辑**（不含 DOM、不发网）。
 *
 * 这一层单列的理由与 `upload/mediaKinds.ts` / `assetCenter/entityLibrary.ts` 同：
 * 名字闸、目录树、上屏格式这三样的判据来自**后端实现**，放在组件里就得靠渲染测试去够；
 * 抽出来之后每条判据一个用例，红在哪一眼看得见。
 *
 * 出处逐条：
 * - 名字闸 ＝ 后端 `canvas/file_ops.py` 的 `validate_new_name`（先 `trim_text`，
 *   再查 `/` `\\` NUL）＋ `files_read.py` 的 check-conflicts DTO 闸；
 * - 目录树 ＝ 后端 `canvas/files_read_service.py` 的 `list_files`（`{files, folders}`，
 *   `folders` 只有**顶层一段**、`files[].folder` 同理；`files[].path` 才是完整相对路径）
 *   ＋ `list_dirs`（**全部**目录，含空目录，工作区相对 POSIX）；
 * - 类型表 ＝ `canvas/media_file_types.py` 的 `EXT_TYPE_MAP`，见 `filesConstants.ts`。
 */

import { FILE_PANEL_EMPTY_NAME, FILE_PANEL_NAME_SEPARATOR, FILE_TYPE_BY_EXTENSION } from "./filesConstants";
import type { FileListEntry } from "./filesApi";

/** 工作区根的相对路径 —— 空串（后端 `list_files` 的 `folder: ""` 就是这个约定）。 */
export const WORKSPACE_ROOT_PATH = "";

/** 工作区根的**传输层标记** —— `"."`，只用于请求体，**不是路径**。
 *
 * Why 需要它：`POST /api/files/move` 的 DTO 有 `@IsNotEmpty`，根区拖放发空串会
 * 400（`target should not be empty`）。`"."` 是两端约定的合法字符串，后端
 * `src/server/routers/file_writes.py` 的 `WORKSPACE_ROOT_TARGET` **取值完全相同**，
 * `move_route` 收到后映射成工作区根（相对空路径）。两端改一处必须同时改另一处。
 *
 * 与 `WORKSPACE_ROOT_PATH` 的分工：那个是**路径语义**（树比较、创建行），这个只
 * 出现在请求体里；路径比较前先把标记归一回 `WORKSPACE_ROOT_PATH`。 */
export const WORKSPACE_ROOT_TARGET = ".";

/** 工作区相对路径归一：Windows 的 `\` 一律换成 POSIX `/`（空串仍是根）。
 *
 * Why：后端 `canvas/files_read_service.list_files` 曾在 Windows 上把
 * `os.path.relpath` 的未归一反斜杠放进 `files[].path`；本模块与 `list_dirs` 的
 * 契约都是 POSIX。只按 `/` 切会把嵌套文件摆到根（P-40）。后端出口已统一
 * （`files_read_service._to_posix_relative`），这里是第二道防御。 */
export function normalizeWorkspacePath(relativePath: string): string {
  return relativePath.replace(/\\/g, "/");
}

// ── 名字闸 ────────────────────────────────────────────────────────────

/** JS `String.prototype.trim` 的空白集（含 U+FEFF）。
 *
 * Why 不用 `String.prototype.trim()` 本身：那条在**语义上**就是要的那一条，
 * 但这一份要能被纯逻辑测试逐格钉住（含 BOM 那一格），所以把集合写出来。
 * 后端同一件事在 `canvas/prune.py` 的 `trim_text`（Python 侧）。
 */
const JS_WHITESPACE_CODEPOINTS: readonly number[] = [
  0x0009, 0x000a, 0x000b, 0x000c, 0x000d, 0x0020, 0x00a0, 0x1680, 0x2000, 0x2001, 0x2002, 0x2003,
  0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200a, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000,
  0xfeff,
];

export function jsTrim(value: string): string {
  let start = 0;
  let end = value.length;
  while (start < end && JS_WHITESPACE_CODEPOINTS.includes(value.codePointAt(start) ?? -1)) {
    start += 1;
  }
  while (end > start && JS_WHITESPACE_CODEPOINTS.includes(value.codePointAt(end - 1) ?? -1)) {
    end -= 1;
  }
  return value.slice(start, end);
}

/** 新名字／新文件夹名 → 挡下的理由；合法回 `null`。
 *
 * 判据与后端**逐条对齐**（不是自造）：trim 后为空 → 拒；含 `/`、`\\`、NUL → 拒。
 * 其余一律放行——名字里有 `.`、空格、全角都放行（与后端 `validate_new_name`
 * 的判据逐条对齐），前端**不加严**（加严＝让服务端那道闸收不到输入，规矩 #31 那条
 * "别把前端先拦一道加进来"）。 */
export function validateEntryName(rawName: string): string | null {
  const trimmed = jsTrim(rawName);
  if (trimmed === "") {
    return FILE_PANEL_EMPTY_NAME;
  }
  if (trimmed.includes("/") || trimmed.includes("\\") || trimmed.includes("\0")) {
    return FILE_PANEL_NAME_SEPARATOR;
  }
  return null;
}

// ── 路径算术（工作区相对、正斜杠）──────────────────────────────────────

export function parentPathOf(relativePath: string): string {
  const normalized = normalizeWorkspacePath(relativePath);
  const cut = normalized.lastIndexOf("/");
  return cut < 0 ? WORKSPACE_ROOT_PATH : normalized.slice(0, cut);
}

export function baseNameOf(relativePath: string): string {
  const normalized = normalizeWorkspacePath(relativePath);
  const cut = normalized.lastIndexOf("/");
  return cut < 0 ? normalized : normalized.slice(cut + 1);
}

export function joinWorkspacePath(directoryPath: string, name: string): string {
  const normalizedDirectory = normalizeWorkspacePath(directoryPath);
  const normalizedName = normalizeWorkspacePath(name);
  return normalizedDirectory === WORKSPACE_ROOT_PATH
    ? normalizedName
    : `${normalizedDirectory}/${normalizedName}`;
}

// ── 目录树 ────────────────────────────────────────────────────────────

export interface WorkspaceTreeNode {
  kind: "folder" | "file";
  name: string;
  /** 工作区相对 POSIX 路径（根＝空串）。 */
  path: string;
  /** 根＝`-1`，根的直接子项＝`0`。 */
  depth: number;
  children: WorkspaceTreeNode[];
  /** 只有 `kind === "file"` 才有。 */
  file?: FileListEntry;
}

function makeFolder(name: string, path: string, depth: number): WorkspaceTreeNode {
  return { kind: "folder", name, path, depth, children: [] };
}

/** `{files, folders}` ＋ 全量目录表 → 一棵树。
 *
 * - **两个来源都要**：`list_files` 只在**顶层**给一段目录名，且只列它认得的扩展名；
 *   `list_dirs` 给全部目录（含空目录与深层目录）。少了后者，空目录从树上消失；
 *   少了前者，文件无家可归。
 * - **同层次序＝后端给的序**（`folders` 的序、`files` 的序），前端**不再排一次**。
 *   本仓为什么不排：`FilePanel` 的 `loadList` 发 `listFiles({})` 不走 `?sort=` 档，
 *   拿到什么摆什么——文件行是 `list_files` 的 `mtime` 降序（`src/canvas/files_read_service.py`），
 *   目录层是 `_walk_dirs` 走 `os.scandir` 的系统返回序。前端再排一次＝引第二套判据。
 * - ★ **本仓前端不排序（早先更正记录）**：文件行是后端 `list_files` 的
 *   **mtime 降序**、目录层是 `_walk_dirs` 走 `os.scandir` 的 **readdir 序**；
 *   前端拿到什么摆什么，装配顺序即上屏顺序。本处＝**口径明确（已记录）**，
 *   不是"后端没给序"。
 * - 文件夹在前、文件在后（同一层内）：本仓靠**装配序**（目录先入、文件后入）得到这个结果，纯展示决定。 */
export function buildWorkspaceTree(
  files: readonly FileListEntry[],
  folders: readonly string[],
): WorkspaceTreeNode {
  const root = makeFolder(WORKSPACE_ROOT_PATH, WORKSPACE_ROOT_PATH, -1);
  const index = new Map<string, WorkspaceTreeNode>([[WORKSPACE_ROOT_PATH, root]]);

  function ensureFolder(path: string): WorkspaceTreeNode {
    const existing = index.get(path);
    if (existing) return existing;
    const parent = ensureFolder(parentPathOf(path));
    const node = makeFolder(baseNameOf(path), path, parent.depth + 1);
    parent.children.push(node);
    index.set(path, node);
    return node;
  }

  for (const folderPath of folders) {
    if (folderPath !== WORKSPACE_ROOT_PATH) ensureFolder(folderPath);
  }
  for (const entry of files) {
    const filePath = normalizeWorkspacePath(entry.path);
    const parent = ensureFolder(parentPathOf(filePath));
    parent.children.push({
      kind: "file",
      name: entry.name,
      path: filePath,
      depth: parent.depth + 1,
      children: [],
      file: entry,
    });
  }
  return root;
}

// ── 上屏小件 ──────────────────────────────────────────────────────────

/** 扩展名 → 业务类型（后端表，`filesConstants.ts` 的 `FILE_TYPE_BY_EXTENSION`）。
 *
 * 切点是**最后一个点**（`detectFileType` 用的是 `lastIndexOf(".")`，不是
 * `path.extname`）——`a.b/c` 的"扩展名"是 `.b/c`，查不出 → `file`。 */
export function detectFileKind(fileName: string): string {
  const dot = fileName.lastIndexOf(".");
  if (dot < 0) return "file";
  return FILE_TYPE_BY_EXTENSION[fileName.slice(dot).toLowerCase()] ?? "file";
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 1024) {
    return `${Number.isFinite(bytes) ? bytes : 0} B`;
  }
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  return `${(kb / 1024).toFixed(1)} MB`;
}

/** 相对时间四档（i18n `fileExplorer.justNow` / `minutesAgo` / `hoursAgo` / `daysAgo`）。
 *
 * 入参 `mtimeSeconds` 是后端 `mtime`（`st_mtime_ns / 1e9` 的浮点秒）。 */
export function formatFileAge(mtimeSeconds: number, nowMilliseconds: number): string {
  const deltaSeconds = Math.max(0, nowMilliseconds / 1000 - mtimeSeconds);
  if (deltaSeconds < 60) return "刚刚";
  const minutes = Math.floor(deltaSeconds / 60);
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.floor(hours / 24)} 天前`;
}
