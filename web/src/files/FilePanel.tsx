/** 工作区文件管理面 —— 资源面板的文件半边。
 *
 * 视觉自研（#67③）：条目集、键位、对话框三分支都在，类名走 token、配色不抄脸。
 *
 * ## 行为面
 *
 * | 行为 | 说明 |
 * |---|---|
 * | 工具栏只有三件：搜索 / 视图切换（tree·grid）/ 刷新 |
 * | **刷新＝两口都刷**（列表 + 目录），菜单里的刷新只刷列表 |
 * | 行＝目录（展开箭头 + toggle）／文件（单击选中、双击打开） |
 * | 缩进＝`depth * 16` |
 * | 空白右键＝新建文件夹 / 导入文件 / 粘贴 / 切换视图 / 刷新 |
 * | 行右键＝打开 / 复制路径 / 复制副本 / （目录内）新建文件夹 / 重命名 / 删除 |
 * | 新建＝**先探冲突**，冲突框三钮（取消＝放弃 / 重命名＝找空名 / **覆盖＝撞到目录时禁用**——`disabled: isFolder`；撞到同名**文件**时可点，按原名重试，后端回 409 `PATH_CONFLICT`、文件保持不变——P-32） |
 * | 改名＝**内联输入框**；Enter 提交、Esc 取消、失焦即提交、合成中不提交、空或同名＝取消 |
 * | 删除＝确认框三分支（单文件 / 单目录 / 多条），体 `{paths}` |
 * | 复制副本＝原地一份，体 `{paths}`，**前端不探冲突**（交服务端） |
 * | 移动＝**拖放**（本面没有"移动到…"菜单项，也没有目录挑选器） |
 * | 视图状态**不持久化**（`useState("tree")`，全库无 storage 键） |
 *
 * ## 三处按本仓架构落地
 *
 * 1. **建目录/建文件走网关**：本仓库没有桌面层，对应的口就是 `POST /api/files/mkdir`
 *    （后端 `file_writes.py:418`，本来就是为这条链做的）。
 * 2. **打开＝在浏览器新标签里取原件**（`/api/local-file?path=<绝对路径>`）——
 *    没有桌面层，系统默认应用那一路不存在。
 * 3. **数据源＝`GET /api/files` ＋ `GET /api/files/dirs`**——这半边要接的正是
 *    I 族自己的列举口，`/api/assets` 属 G 族、已有消费方（`tags/assetIndex.ts`）。
 *
 * ## 一处机制（不是行为）差异：菜单用 `modal={false}`
 *
 * 内联改名/新建的输入框（`InlineInput`）是**挂在行上**的，
 * 它挂载后自己 `focus()`。Radix 的**模态**右键菜单在关箱时会把焦点收回触发器——
 * 那一下正好落在刚挂上的输入框上，触发它的 `onBlur`（既是"提交"那一格），输入框
 * 一闪就没。`modal={false}` 关掉那套焦点接管（同 `canvas/NodeContextMenu.tsx`
 * 用同一个开关关掉 pointer-events 拦截）。行为面没变：条目集、键位、提交/取消判据
 * 都照既有写法。
 *
 * ## 没做的（同样记录）
 *
 * 上传（本面没有上传入口）、导入/粘贴（A 包已接 H2/H3 在媒体挑选屏）、
 * 图标网格缩略图（属 J 族）、多选与键盘全选（范围选）、"复制文件"到系统剪贴板
 * （`clipboard.writeFile`，浏览器无此能力）、~~撤销 toast（K 族）~~。
 *
 * ★ **更正（#35 划掉留痕、不删）**：上面那条
 * ~~撤销 toast（K 族）~~ **已落地**——K 族的 undo 口接线就落在这件里（文件浏览器面的
 * 两个真消费者：删文件 toast 的撤销钮；面板 Ctrl+Z）。
 * 形态：文件删除成功后 10 秒的「已删除 N 个文件 · 撤销 (10)」
 * （`DeleteUndoToast`）；面板内 Ctrl+Z 走另一套分支（`handleUndoShortcut`）。
 * 两套分支**不一样**、逐条对齐（见 `handleDeleteUndoClick` / `runPanelUndoShortcut`）。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  File as FileIcon,
  FileText,
  Folder,
  FolderOpen,
  Image as ImageIcon,
  LoaderCircle,
  Music,
  RefreshCw,
  Video,
} from "lucide-react";
import { Button } from "../components/ui/button";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuTrigger,
} from "../components/ui/context-menu";
import { Dialog, DialogContent, DialogOverlay, DialogPortal } from "../components/ui/dialog";
import { failureReasonCopy, failureReasonFromError } from "../canvas/errorCopy";
import {
  createFilesClient,
  localFileUrl,
  type FileListEntry,
  type FilesClient,
} from "./filesApi";
// ★ A13（K 撤销）：undo 口的传输面（两处消费者都发 `POST /api/operations/undo`，
// 空体、JSON 头）。
import { createUndoClient, type UndoClient, type UndoResponseBody } from "../undo/undoApi";
import {
  DELETE_UNDO_BUTTON_TEXT,
  DELETE_UNDO_TTL_MS,
  UNDO_FAILED_TEXT,
  UNDO_PATH_CONFLICT_CODE,
  UNDO_PATH_CONFLICT_TEXT,
  UNDO_TARGET_EXPIRED_CODE,
  deleteUndoToastText,
} from "../undo/undoConstants";
import {
  FILE_PANEL_CANCEL,
  FILE_PANEL_CONFIRM,
  FILE_PANEL_CONFLICT_OVERWRITE,
  FILE_PANEL_CONFLICT_RENAME,
  FILE_PANEL_COPY_FAILED,
  FILE_PANEL_COPY_PATH,
  FILE_PANEL_DELETE_FAILED,
  FILE_PANEL_DELETE_FILE,
  FILE_PANEL_DELETE_FOLDER,
  FILE_PANEL_DUPLICATE,
  FILE_PANEL_DUPLICATE_FAILED,
  FILE_PANEL_EMPTY_FOLDER,
  FILE_PANEL_EMPTY_HINT,
  FILE_PANEL_GRID_VIEW,
  FILE_PANEL_MOVE_FAILED,
  FILE_PANEL_NEW_FOLDER,
  FILE_PANEL_NO_MATCHING_FILES,
  FILE_PANEL_OPEN,
  FILE_PANEL_PATH_COPIED,
  FILE_PANEL_REFRESH,
  FILE_PANEL_RENAME,
  FILE_PANEL_RENAME_FAILED,
  FILE_PANEL_SEARCH_PLACEHOLDER,
  FILE_PANEL_CLEAR_SEARCH,
  FILE_PANEL_TREE_VIEW,
  filePanelConflictDescription,
  filePanelCreateFailed,
  filePanelDeleteFileConfirm,
  filePanelDeleteFolderConfirm,
  filePanelDeleteMultipleConfirm,
} from "./filesConstants";
import {
  WORKSPACE_ROOT_PATH,
  WORKSPACE_ROOT_TARGET,
  baseNameOf,
  buildWorkspaceTree,
  detectFileKind,
  formatFileSize,
  formatFileAge,
  joinWorkspacePath,
  jsTrim,
  normalizeWorkspacePath,
  parentPathOf,
  validateEntryName,
  type WorkspaceTreeNode,
} from "./fileTree";

/** 树行缩进（`paddingLeft = depth * 16`）。 */
const TREE_INDENT_PIXELS = 16;

/** 从 undo 回体里取一个字符串字段（`message` / `errorMessage` / `code`）。
 *
 * Why：`undoApi` 一直把回体原值交回，但两处消费者之前只显示 `status/statusText`
 * （Ctrl+Z）或通用句（toast 钮）——后端给了原因，UI 看不见（A 档）。
 * `key` 分开传：Ctrl+Z 两格都读；toast 钮的 generic 支**不带** `errorMessage`，
 * 只读传输层 `message`（那条由 `UndoHttpErrorBody` 携带）。 */
function readUndoString(
  body: UndoResponseBody | null,
  key: "message" | "errorMessage" | "code",
): string | undefined {
  if (body === null || typeof body !== "object") return undefined;
  const value = (body as Record<string, unknown>)[key];
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

/** 非 2xx 撤销失败的**上屏文案**；`null` ＝ 静默（不出 toast）。
 *
 * ★ 三②契约：后端把 `expired` 翻成 **410 `UNDO_TARGET_EXPIRED`**、
 * `path-conflict` 翻成 **409 `UNDO_PATH_CONFLICT`**（与空栈**同为 409**）。
 * Why 必须按 `code` 分流：409 分不开空栈与 path-conflict；`expired` 的静默语义
 * 也只有 `code` 认得出（不改判据、不靠文案猜）。
 *
 * `fallback` 由调用方给：两处消费者"后端没给原因"时的兜底句不一样
 * （toast 钮＝通用句；Ctrl+Z＝通用句＋状态码）。
 */
function nonOkUndoToastText(
  body: UndoResponseBody | null,
  fallback: string,
): string | null {
  const code = readUndoString(body, "code");
  if (code === UNDO_TARGET_EXPIRED_CODE) return null;
  const rawReason = readUndoString(body, "message") ?? readUndoString(body, "errorMessage");
  // P-261：回体里的原因先过同一张翻译表（已知码/已知原句 → 中文；未知保留原句）。
  const reason =
    rawReason === undefined ? undefined : failureReasonCopy({ code, message: rawReason });
  if (code === UNDO_PATH_CONFLICT_CODE) {
    return reason ? `${UNDO_PATH_CONFLICT_TEXT}: ${reason}` : UNDO_PATH_CONFLICT_TEXT;
  }
  return reason ? `${UNDO_FAILED_TEXT}: ${reason}` : fallback;
}

export interface FilePanelProps {
  /** 传输面（缺省＝真客户端；测试传假实现）。 */
  client?: FilesClient;
  /** ★ A13（K 撤销）：undo 口的传输面（缺省＝真客户端；测试传假实现）。 */
  undoClient?: UndoClient;
  /** 关面板（缺省＝不渲染关闭钮的行为留空）。 */
  onClose?: () => void;
  /** 相对时间/大小的"现在"（测试注入固定时刻用）。 */
  nowMilliseconds?: number;
}

type ViewMode = "tree" | "grid";

interface ConflictRequest {
  parentPath: string;
  kind: "file" | "folder";
  name: string;
  /** 撞上的那一条是文件还是目录（**只**用来判「覆盖」钮可不可点——
   *  `isFolder = conflict?.existingKind === "folder"`）。 */
  existingKind?: "file" | "folder";
}

interface PendingDelete {
  paths: string[];
  isDirectory: boolean;
}

export function FilePanel({
  client,
  undoClient,
  onClose,
  nowMilliseconds,
}: FilePanelProps): React.ReactElement {
  // Why 缺省自建（而不是要求调用方必传）：同 `CanvasView` 的 `mediaLibrary`
  // ——挂在画布这一层、不经 App 的组件一律自己解析基址。
  const files: FilesClient = useMemo(() => client ?? createFilesClient(), [client]);
  const undo: UndoClient = useMemo(() => undoClient ?? createUndoClient(), [undoClient]);

  const [files_, setFiles_] = useState<FileListEntry[]>([]);
  const [dirs, setDirs] = useState<string[]>([]);
  const [workspaceDir, setWorkspaceDir] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  // ★ A13：删除撤销 toast（`DeleteUndoToast`）——10 秒、
  // 「已删除 N 个文件 · 撤销 (N)」、按钮忙时不可重复点。
  const [deleteUndo, setDeleteUndo] = useState<{ count: number; remaining: number } | null>(null);
  const [undoBusy, setUndoBusy] = useState(false);

  const [viewMode, setViewMode] = useState<ViewMode>("tree");
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [selectedPath, setSelectedPath] = useState<string | null>(null);

  const [renamingPath, setRenamingPath] = useState<string | null>(null);
  const [creating, setCreating] = useState<ConflictRequest | null>(null);
  const [conflict, setConflict] = useState<ConflictRequest | null>(null);
  const [pendingDelete, setPendingDelete] = useState<PendingDelete | null>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);

  // Why 用 ref 表而不是关闭时按 testid 查 DOM：路径可能带引号/反斜杠，拼选择器会炸；
  // 行卸载时同一条 callback ref 顺手摘除 ⇒ 归还目标天然只指向仍在场的行。
  const rowElementsRef = useRef(new Map<string, HTMLDivElement>());
  const registerRowElement = useCallback(
    (path: string, element: HTMLDivElement | null): void => {
      if (element === null) rowElementsRef.current.delete(path);
      else rowElementsRef.current.set(path, element);
    },
    [],
  );

  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  /** 报错不静默（工程规范 #7）：一条错误只留最新那条，下一次动作成功即清。 */
  const reportFailure = useCallback((prefix: string, failure: unknown) => {
    // P-261：已知引擎码/已知原句 → 中文可行动句；未知原因保留原句（不编、不吞）。
    setError(`${prefix}：${failureReasonFromError(failure)}`);
  }, []);

  const loadList = useCallback(
    async (signal?: AbortSignal): Promise<void> => {
      const body = await files.listFiles({}, signal);
      if (!mountedRef.current) return;
      setFiles_(body.files);
    },
    [files],
  );

  const loadDirs = useCallback(
    async (signal?: AbortSignal): Promise<void> => {
      const body = await files.listDirs(signal);
      if (!mountedRef.current) return;
      setDirs(body.dirs);
    },
    [files],
  );

  /** 工具栏的「刷新」＝**两口都刷**（`refreshRoot`）。 */
  const refreshRoot = useCallback(async (): Promise<void> => {
    setLoading(true);
    setError(null);
    try {
      const [, , workspace] = await Promise.all([
        loadList(),
        loadDirs(),
        files.getWorkspace().then((info) => info.dir),
      ]);
      if (!mountedRef.current) return;
      setWorkspaceDir(workspace);
    } catch (failure) {
      if (failure instanceof DOMException && failure.name === "AbortError") return;
      reportFailure("读取目录失败", failure);
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, [files, loadDirs, loadList, reportFailure]);

  useEffect(() => {
    void refreshRoot();
  }, [refreshRoot]);

  const tree = useMemo(() => buildWorkspaceTree(files_, dirs), [files_, dirs]);

  const matchOf = useCallback(
    (name: string): boolean => {
      const query = jsTrim(search).toLowerCase();
      return query === "" || name.toLowerCase().includes(query);
    },
    [search],
  );

  const visibleRows = useMemo(
    () => (search === "" ? null : collectMatching(tree, matchOf)),
    [tree, search, matchOf],
  );

  const gridFiles = useMemo(
    () => files_.filter((entry) => matchOf(entry.name)),
    [files_, matchOf],
  );

  const isEmpty = files_.length === 0 && dirs.length === 0;

  /** 根级创建行是否该挂。
   *
   * Why 抽成单值：P-37——空态分支之前只渲染两行文案、根级 `CreateRow`
   * 只挂在**非空树**分支，于是空工作区点根菜单「新建文件夹」只改了 `creating`
   * 状态、没有任何消费者（产品死点）。现在两支共用这一个判据：空态也把创建行挂上。 */
  const creatingAtRoot = creating !== null && creating.parentPath === WORKSPACE_ROOT_PATH;

  const toggleFolder = useCallback((path: string) => {
    setExpanded((previous) => {
      const next = new Set(previous);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }, []);

  const absolutePathOf = useCallback(
    (relativePath: string): string => {
      if (workspaceDir === "") return relativePath;
      const separator = workspaceDir.includes("\\") ? "\\" : "/";
      return `${workspaceDir.replace(/[/\\]$/, "")}${separator}${relativePath.split("/").join(separator)}`;
    },
    [workspaceDir],
  );

  // ── 动作 ────────────────────────────────────────────────────────────

  const openFile = useCallback(
    (entry: FileListEntry): void => {
      // 差异 2（见模块头）：浏览器里"打开"＝新标签取原件。
      const url = localFileUrl(absolutePathOf(entry.path));
      window.open(url, "_blank", "noopener,noreferrer");
    },
    [absolutePathOf],
  );

  /** 冲突探测 → 决策。 */
  const runCreate = useCallback(
    async (request: ConflictRequest, finalName: string): Promise<void> => {
      const target = joinWorkspacePath(request.parentPath, finalName);
      await files.mkdir(target);
      await loadList();
      await loadDirs();
      if (!mountedRef.current) return;
      setSelectedPath(target);
    },
    [files, loadDirs, loadList],
  );

  const startCreate = useCallback(
    (parentPath: string): void => {
      // 新建强制切回树视图（网格里没有占位行）。
      setViewMode("tree");
      setExpanded((previous) => new Set(previous).add(parentPath));
      setCreating({ parentPath, kind: "folder", name: "" });
    },
    [],
  );

  const handleCreateConfirm = useCallback(
    async (rawName: string): Promise<void> => {
      const request = creating;
      setCreating(null);
      if (request === null) return;
      const invalid = validateEntryName(rawName);
      if (invalid !== null) {
        setError(invalid);
        return;
      }
      const name = jsTrim(rawName);
      try {
        const probe = await files.checkConflicts({
          items: [{ name, kind: "folder" }],
          targetDir: request.parentPath,
        });
        if (!mountedRef.current) return;
        if (probe.conflicts.length > 0) {
          setConflict({ ...request, name, existingKind: probe.conflicts[0].existingKind });
          return;
        }
        await runCreate(request, name);
      } catch (failure) {
        reportFailure(filePanelCreateFailed(name), failure);
      }
    },
    [creating, files, reportFailure, runCreate],
  );

  /** 冲突框的「重命名」支：往后找一个没人占的名字（`findFreeRenameCandidate`）。 */
  const findFreeName = useCallback(
    async (parentPath: string, name: string): Promise<string> => {
      for (let index = 1; index <= 1000; index += 1) {
        const dot = name.lastIndexOf(".");
        const candidate =
          dot > 0 ? `${name.slice(0, dot)}(${index})${name.slice(dot)}` : `${name}(${index})`;
        const probe = await files.checkConflicts({
          items: [{ name: candidate, kind: "folder" }],
          targetDir: parentPath,
        });
        if (probe.conflicts.length === 0) return candidate;
      }
      throw new Error(`No free rename candidate found for "${name}" after 1000 attempts`);
    },
    [files],
  );

  const handleConflictDecision = useCallback(
    async (decision: "skip" | "rename" | "overwrite"): Promise<void> => {
      const request = conflict;
      setConflict(null);
      if (request === null) return;
      if (decision === "skip") return; // 取消＝放弃创建
      try {
        // 决策两分支：
        // - 「重命名」＝往后找一个空名（`findFreeName`）；
        // - 「覆盖」＝**照原名再试一次**。撞到目录时钮禁用（`disabled: isFolder`）；
        //   撞到同名**文件**时可点——本仓后端回 409 `PATH_CONFLICT`，
        //   由下面 catch 的 `reportFailure` 上错误条。
        // ★ 更正（P-32）：早期注释写"本条分支在 UI 上不可达"，错——
        //   撞到同名文件时覆盖钮可点，e2e `files-conflict-overwrite` 钉着。
        //   语义：**拒绝、被撞的文件保持不变**（不是"先删后建"）。
        const finalName =
          decision === "rename" ? await findFreeName(request.parentPath, request.name) : request.name;
        await runCreate(request, finalName);
      } catch (failure) {
        reportFailure(filePanelCreateFailed(request.name), failure);
      }
    },
    [conflict, findFreeName, reportFailure, runCreate],
  );

  const handleRenameConfirm = useCallback(
    async (entryPath: string, rawName: string): Promise<void> => {
      setRenamingPath(null);
      const invalid = validateEntryName(rawName);
      if (invalid !== null) {
        setError(invalid);
        return;
      }
      const name = jsTrim(rawName);
      if (name === entryPath.split("/").pop()) return; // 同名＝走 onCancel 那一格
      setError(null);
      try {
        const result = await files.rename(entryPath, name);
        await loadList();
        await loadDirs();
        if (!mountedRef.current) return;
        setSelectedPath(result.new_path);
      } catch (failure) {
        reportFailure(FILE_PANEL_RENAME_FAILED, failure);
      }
    },
    [files, loadDirs, loadList, reportFailure],
  );

  const handleDuplicate = useCallback(
    async (entryPath: string): Promise<void> => {
      setError(null);
      try {
        await files.duplicate([entryPath]);
        await loadList();
        await loadDirs();
        if (mountedRef.current) setToast("已复制");
      } catch (failure) {
        reportFailure(FILE_PANEL_DUPLICATE_FAILED, failure);
      }
    },
    [files, loadDirs, loadList, reportFailure],
  );

  const handleDeleteConfirm = useCallback(async (): Promise<void> => {
    const request = pendingDelete;
    setPendingDelete(null);
    if (request === null) return;
    setError(null);
    try {
      await files.deleteFiles(request.paths);
      await loadList();
      await loadDirs();
      if (!mountedRef.current) return;
      setSelectedPath(null);
      // ★ A13（K 撤销）：纯文件删除（没有目录）才挂撤销 toast——判据
      // `!hasDirectory && fileCount > 0`；目录批不挂（目录删除不可撤）。
      if (!request.isDirectory && request.paths.length > 0) {
        setDeleteUndo({
          count: request.paths.length,
          remaining: Math.ceil(DELETE_UNDO_TTL_MS / 1000),
        });
      }
    } catch (failure) {
      reportFailure(FILE_PANEL_DELETE_FAILED, failure);
    }
  }, [files, loadDirs, loadList, pendingDelete, reportFailure]);

  /** ★ A13：撤销 toast 的 1 秒 tick（`DeleteUndoToast` 的 `setInterval(…, 1e3)`）：
   * 到 0 整颗收掉（`duration: DELETE_UNDO_TTL_MS` 自动关闭）。 */
  useEffect(() => {
    const timer = setInterval(() => {
      setDeleteUndo((current) => {
        if (current === null) return null;
        const remaining = current.remaining - 1;
        return remaining > 0 ? { ...current, remaining } : null;
      });
    }, 1000);
    return () => clearInterval(timer);
  }, []);

  /** 撤销成功那一跳：重拉本面板两口——复原回来的文件/目录都要上屏。 */
  const refreshAfterUndo = useCallback(async (): Promise<void> => {
    await loadList();
    await loadDirs();
  }, [loadDirs, loadList]);

  /** ★ A13：toast 上那颗「撤销」钮（`handleUndoClick`）。
   * 分支**与它一致**——与面板 Ctrl+Z 那套**不同**（那边 expired 静默，
   * 这边落到通用失败句）。
   *
   * ★ 契约更正：空栈不再回 201 + `{ok:false,errorType}`，改成
   * **409 + `{code,message}`**。所以**先按 `responseOk` 分流**、再读业务体——
   * 失败体里即使碰巧带 `errorType:"partial"`，也不能因为只看 `ok`/`errorType`
   * 把它演成成功（收条＋刷新）。非 2xx 的原因从 `message` 取（A 档已接）。
   *
   * ★ 三②契约：`expired`(410) 仍静默、`path-conflict`(409) 专门句；
   * `partial`(207) 是 **2xx**，走下面的业务体支——收条＋刷新，不出错句。 */
  const handleDeleteUndoClick = useCallback(async (): Promise<void> => {
    if (undoBusy) return;
    setUndoBusy(true);
    try {
      const result = await undo.undo();
      const body = result.body;
      if (!result.responseOk) {
        // 4xx/5xx：`code` 认得出来的两支按语义办（expired 静默 / path-conflict
        // 专门句）；其余有 `message` 就带上屏，没有才落通用句。
        const toastText = nonOkUndoToastText(body, UNDO_FAILED_TEXT);
        if (toastText !== null) setToast(toastText);
        setDeleteUndo(null);
        return;
      }
      if (body?.ok === true) {
        setDeleteUndo(null);
        await refreshAfterUndo();
        return;
      }
      if (body !== null && body.ok === false && body.errorType === "partial") {
        // ★ 三②：后端把 partial 回成 **207**（2xx）——这一支照旧
        // 收条＋刷新；"部分复原"不演成失败，也不丢掉刷新。
        setDeleteUndo(null);
        await refreshAfterUndo();
        return;
      }
      if (body !== null && body.ok === false && body.errorType === "expired") {
        setDeleteUndo(null);
        return;
      }
      // 2xx 但业务体说不清：只给通用句（generic 支不带 `errorMessage`）。
      setToast(UNDO_FAILED_TEXT);
      setDeleteUndo(null);
    } catch (failure) {
      // P-261：原因先过统一翻译表（未知保留原句）；空原因仍落通用句。
      const message = failure instanceof Error ? failure.message : String(failure);
      setToast(
        message
          ? `${UNDO_FAILED_TEXT}: ${failureReasonFromError(failure)}`
          : UNDO_FAILED_TEXT,
      );
      setDeleteUndo(null);
    } finally {
      setUndoBusy(false);
    }
  }, [refreshAfterUndo, undo, undoBusy]);

  /** ★ A13：面板内 Ctrl+Z（`handleUndoShortcut`）——五分支
   * 逐条对齐（expired 静默、path-conflict 单独一句、partial 收 toast＋刷、其余落通用句）。
   *
   * ★ 契约更正：空栈改回 **409**，走最上面的 `!responseOk` 分支并把
   * `message` 上屏（不再静默）。下面 `case "empty-stack"` 只兜旧形状（2xx + errorType）。
   *
   * ★ 三②契约：`expired`(410) 静默、`path-conflict`(409) 专门句走
   * `!responseOk` 分支；`partial`(207) 是 2xx，仍落下面的 `case "partial"`——刷新。 */
  const runPanelUndoShortcut = useCallback(async (): Promise<void> => {
    let result: Awaited<ReturnType<UndoClient["undo"]>>;
    try {
      result = await undo.undo();
    } catch (failure) {
      // P-261：原因先过统一翻译表（未知保留原句）；空原因仍落通用句。
      const message = failure instanceof Error ? failure.message : String(failure);
      setToast(
        message
          ? `${UNDO_FAILED_TEXT}: ${failureReasonFromError(failure)}`
          : UNDO_FAILED_TEXT,
      );
      return;
    }
    if (!result.responseOk) {
      // ★ 回体里的原因优先于状态码：后端 500 时全局兜底给的是 `{code,message}`，
      // 只显示 `status statusText` 等于把"为什么失败"吞掉（A 档）。
      // ★ 三②：按体里的 `code` 分 expired（静默）/ path-conflict（专门句）。
      const toastText = nonOkUndoToastText(
        result.body,
        `${UNDO_FAILED_TEXT}: ${result.status} ${result.statusText}`,
      );
      if (toastText !== null) setToast(toastText);
      return;
    }
    const body = result.body;
    if (body === null) {
      setToast(UNDO_FAILED_TEXT);
      return;
    }
    if (body.ok === true) {
      setDeleteUndo(null);
      await refreshAfterUndo();
      return;
    }
    switch (body.errorType) {
      case "empty-stack":
        // ★ 契约更正：新后端把空栈回成 **409**，走上面的 `!responseOk`
        // 分支并把 `message` 上屏。这一格只兜旧/异体形状（2xx + errorType）——
        // 保留静默语义，别把 4xx 也吞到这里。
        return;
      case "expired":
        return;
      case "path-conflict":
        setDeleteUndo(null);
        setToast(
          body.errorMessage
            ? `${UNDO_PATH_CONFLICT_TEXT}: ${failureReasonCopy({ message: body.errorMessage })}`
            : UNDO_PATH_CONFLICT_TEXT,
        );
        return;
      case "partial":
        // ★ 三②：partial 现在是 **207**（2xx），仍走这一支：刷新复原回来的那一半。
        setDeleteUndo(null);
        await refreshAfterUndo();
        return;
      default:
        setDeleteUndo(null);
        setToast(
          body.errorMessage
            ? `${UNDO_FAILED_TEXT}: ${failureReasonCopy({ message: body.errorMessage })}`
            : UNDO_FAILED_TEXT,
        );
    }
  }, [refreshAfterUndo, undo]);

  /** ★ A13：面板内的键盘闸（`useAssetMenuShortcuts` 的 z 支）：
   * 目标不是输入控件、`mod+z`（不带 Shift）⇒ 吞掉这次按键——`stopPropagation` 让这次
   * 按键**不再冒到 window**，画布那条快照栈的 window 链就不会跟着撤（
   * 面板的 keydown 走 section 冒泡、先于 window 的监听器）。 */
  const handlePanelKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLElement>): void => {
      const target = event.target as HTMLElement | null;
      if (
        target instanceof HTMLElement &&
        (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)
      ) {
        return;
      }
      const mod = event.metaKey || event.ctrlKey;
      if (!mod || event.shiftKey) return;
      if (event.key.toLowerCase() !== "z") return;
      event.preventDefault();
      event.stopPropagation();
      void runPanelUndoShortcut();
    },
    [runPanelUndoShortcut],
  );

  const handleCopyPath = useCallback(
    async (entryPath: string): Promise<void> => {
      try {
        await navigator.clipboard.writeText(absolutePathOf(entryPath));
        if (mountedRef.current) setToast(FILE_PANEL_PATH_COPIED);
      } catch (failure) {
        reportFailure(FILE_PANEL_COPY_FAILED, failure);
      }
    },
    [absolutePathOf, reportFailure],
  );

  /** 拖放移动：体 `{paths, target}`。
   *
   * `target` 是**传输载荷**：根区落点发 `WORKSPACE_ROOT_TARGET`（`"."`，后端
   * `move_route` 映射到工作区根），目录行走目录相对路径。所有路径比较先把标记
   * 归一回 `WORKSPACE_ROOT_PATH`（空串），否则"根上的文件拖到根区"会被当成
   * 一次真实移动发出去。 */
  const handleDrop = useCallback(
    async (sourcePath: string, target: string): Promise<void> => {
      const source = normalizeWorkspacePath(sourcePath);
      const targetPath =
        target === WORKSPACE_ROOT_TARGET
          ? WORKSPACE_ROOT_PATH
          : normalizeWorkspacePath(target);
      if (source === targetPath) return;
      if (targetPath.startsWith(`${source}/`)) return; // 不许拖进自己的子树
      if (parentPathOf(source) === targetPath) return; // 同父目录＝不移动（`filterSourcesNeedingMove`）
      setError(null);
      try {
        await files.move([source], target);
        await loadList();
        await loadDirs();
        if (mountedRef.current) setSelectedPath(joinWorkspacePath(targetPath, baseNameOf(source)));
      } catch (failure) {
        reportFailure(FILE_PANEL_MOVE_FAILED, failure);
      }
    },
    [files, loadDirs, loadList, reportFailure],
  );

  // ── 渲染 ────────────────────────────────────────────────────────────

  const rows: WorkspaceTreeNode[] = useMemo(() => {
    if (visibleRows !== null) return visibleRows;
    return flattenVisible(tree, expanded);
  }, [tree, expanded, visibleRows]);

  const changeView = useCallback((mode: ViewMode) => {
    setViewMode(mode);
  }, []);

  return (
    <section
      className="absolute top-12 left-3 z-[58] flex h-[min(70vh,560px)] w-[360px] flex-col overflow-hidden rounded-lg border border-border bg-card text-card-foreground shadow-lg"
      aria-label="文件"
      data-testid="canvas-files-panel"
      onKeyDown={handlePanelKeyDown}
    >
      <header className="flex shrink-0 items-center gap-1 border-b border-border px-2 py-1.5">
        <input
          type="search"
          className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-[13px] outline-none focus-visible:ring-1 focus-visible:ring-ring/50"
          placeholder={FILE_PANEL_SEARCH_PLACEHOLDER}
          aria-label={FILE_PANEL_SEARCH_PLACEHOLDER}
          data-testid="files-search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        {search !== "" && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-1.5"
            aria-label={FILE_PANEL_CLEAR_SEARCH}
            title={FILE_PANEL_CLEAR_SEARCH}
            data-testid="files-search-clear"
            onClick={() => setSearch("")}
          >
            {FILE_PANEL_CLEAR_SEARCH}
          </Button>
        )}
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-1.5"
          aria-label={FILE_PANEL_TREE_VIEW}
          title={FILE_PANEL_TREE_VIEW}
          data-testid="files-view-tree"
          aria-pressed={viewMode === "tree"}
          onClick={() => changeView("tree")}
        >
          {FILE_PANEL_TREE_VIEW}
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-1.5"
          aria-label={FILE_PANEL_GRID_VIEW}
          title={FILE_PANEL_GRID_VIEW}
          data-testid="files-view-grid"
          aria-pressed={viewMode === "grid"}
          onClick={() => changeView("grid")}
        >
          {FILE_PANEL_GRID_VIEW}
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="size-7"
          aria-label={FILE_PANEL_REFRESH}
          title={FILE_PANEL_REFRESH}
          data-testid="files-refresh"
          onClick={() => void refreshRoot()}
        >
          {loading ? (
            <LoaderCircle className="size-4 animate-spin" aria-hidden />
          ) : (
            <RefreshCw className="size-4" aria-hidden />
          )}
        </Button>
        {onClose && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-1.5"
            aria-label="关闭"
            data-testid="files-close"
            onClick={onClose}
          >
            关闭
          </Button>
        )}
      </header>

      {error !== null && (
        <p
          className="shrink-0 border-b border-destructive/30 bg-destructive/10 px-2 py-1 text-[12px] leading-[1.5] break-words text-destructive"
          role="alert"
          data-testid="files-error"
        >
          {error}
        </p>
      )}
      {toast !== null && (
        <p
          className="shrink-0 border-b border-border px-2 py-1 text-[12px] text-muted-foreground"
          data-testid="files-toast"
        >
          {toast}
        </p>
      )}

      {/* ★ A13（K 撤销）：删除撤销条——`DeleteUndoToast` 的形态：
          「已删除 N 个文件 · 撤销 (剩余秒)」，10 秒到点自动收。 */}
      {deleteUndo !== null && (
        <div
          className="flex shrink-0 items-center gap-2 border-b border-border px-2 py-1 text-[12px] text-muted-foreground"
          data-testid="files-delete-undo"
        >
          <span>{deleteUndoToastText(deleteUndo.count)}</span>
          <span aria-hidden="true">·</span>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-6 rounded-sm px-2"
            data-testid="files-delete-undo-button"
            disabled={undoBusy}
            onClick={() => void handleDeleteUndoClick()}
          >
            {DELETE_UNDO_BUTTON_TEXT} ({deleteUndo.remaining})
          </Button>
        </div>
      )}

      <ContextMenu modal={false}>
        <ContextMenuTrigger asChild>
          <div
            className="relative min-h-0 flex-1 overflow-y-auto"
            data-testid="files-body"
            onDragOver={(event) => {
              // 根区落点：把文件搬到工作区根。
              event.preventDefault();
              setDropTarget(WORKSPACE_ROOT_PATH);
            }}
            onDragLeave={() => setDropTarget(null)}
            onDrop={(event) => {
              const source = event.dataTransfer.getData(FILES_DRAG_MIME);
              setDropTarget(null);
              // 根区落点发传输标记 "."（空串会被后端 DTO 的 @IsNotEmpty 挡成 400）。
              if (source !== "") void handleDrop(source, WORKSPACE_ROOT_TARGET);
            }}
          >
            {isEmpty ? (
              <div className="flex h-full flex-col items-center justify-center gap-1 px-4 text-center">
                <p className="m-0 text-[13px] text-muted-foreground">{FILE_PANEL_EMPTY_FOLDER}</p>
                <p className="m-0 text-[12px] text-muted-foreground/70">{FILE_PANEL_EMPTY_HINT}</p>
                {/* P-37：空态也要有根级创建行——空工作区没有树可挂，但菜单
                    「新建文件夹」必须在此处有消费者（否则点了零效果）。
                    不挂 `files-tree`：空态仍不是树（e2e 判据钉着 count=0）。 */}
                {creatingAtRoot && (
                  <ul className="m-0 mt-1 w-full list-none p-1">
                    <CreateRow
                      depth={0}
                      onConfirm={handleCreateConfirm}
                      onCancel={() => setCreating(null)}
                    />
                  </ul>
                )}
              </div>
            ) : viewMode === "tree" ? (
              <ul className="m-0 list-none p-1" data-testid="files-tree">
                {creatingAtRoot && (
                  <CreateRow
                    depth={0}
                    onConfirm={handleCreateConfirm}
                    onCancel={() => setCreating(null)}
                  />
                )}
                {rows.map((node) => (
                  <TreeRow
                    key={`${node.kind}:${node.path}`}
                    node={node}
                    expanded={expanded}
                    selectedPath={selectedPath}
                    renamingPath={renamingPath}
                    dropTarget={dropTarget}
                    nowMilliseconds={nowMilliseconds ?? Date.now()}
                    onToggle={toggleFolder}
                    onSelect={setSelectedPath}
                    onOpen={openFile}
                    onStartRename={setRenamingPath}
                    onCancelRename={() => setRenamingPath(null)}
                    onRenameConfirm={handleRenameConfirm}
                    onStartCreate={startCreate}
                    onDuplicate={handleDuplicate}
                    onDelete={(path, isDirectory) => setPendingDelete({ paths: [path], isDirectory })}
                    onCopyPath={handleCopyPath}
                    onSetDropTarget={setDropTarget}
                    onDrop={handleDrop}
                    registerRowElement={registerRowElement}
                    creating={creating}
                    onCreateConfirm={handleCreateConfirm}
                    onCreateCancel={() => setCreating(null)}
                  />
                ))}
                {search !== "" && rows.length === 0 && (
                  <li className="px-2 py-3 text-center text-[12px] text-muted-foreground">
                    {FILE_PANEL_NO_MATCHING_FILES}
                  </li>
                )}
              </ul>
            ) : (
              <ul
                className="m-0 grid list-none grid-cols-2 gap-1 p-1"
                data-testid="files-grid"
              >
                {gridFiles.length === 0 && (
                  <li className="col-span-2 px-2 py-3 text-center text-[12px] text-muted-foreground">
                    {search !== "" ? FILE_PANEL_NO_MATCHING_FILES : FILE_PANEL_EMPTY_FOLDER}
                  </li>
                )}
                {gridFiles.map((entry) => (
                  <li key={entry.path}>
                    <button
                      type="button"
                      className="flex w-full flex-col items-start gap-1 rounded-md border border-transparent px-1.5 py-1 text-left hover:bg-foreground/5 aria-[selected=true]:border-ring/40 aria-[selected=true]:bg-foreground/[0.12]"
                      aria-selected={selectedPath === entry.path}
                      data-testid={`file-grid-${entry.name}`}
                      onClick={() => setSelectedPath(entry.path)}
                      onDoubleClick={() => openFile(entry)}
                    >
                      <FileKindIcon kind={detectFileKind(entry.name)} />
                      <span className="w-full truncate text-[12px]" title={entry.name}>
                        {entry.name}
                      </span>
                      <span className="text-[11px] text-muted-foreground">
                        {formatFileSize(entry.size)} · {formatFileAge(entry.mtime, nowMilliseconds ?? Date.now())}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </ContextMenuTrigger>
        <ContextMenuContent className="z-[60]">
          <ContextMenuItem asChild onSelect={() => startCreate(WORKSPACE_ROOT_PATH)}>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start font-normal"
              data-testid="files-menu-new-folder"
            >
              {FILE_PANEL_NEW_FOLDER}
            </Button>
          </ContextMenuItem>
          <ContextMenuItem asChild onSelect={() => void loadList()}>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start font-normal"
              data-testid="files-menu-refresh"
            >
              {FILE_PANEL_REFRESH}
            </Button>
          </ContextMenuItem>
          <ContextMenuItem asChild onSelect={() => setViewMode(viewMode === "tree" ? "grid" : "tree")}>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start font-normal"
              data-testid="files-menu-switch-view"
            >
              {viewMode === "tree" ? FILE_PANEL_GRID_VIEW : FILE_PANEL_TREE_VIEW}
            </Button>
          </ContextMenuItem>
        </ContextMenuContent>
      </ContextMenu>

      {conflict !== null && (
        <Dialog open onOpenChange={() => setConflict(null)}>
          <DialogPortal>
            <DialogOverlay className="z-[60]" />
            <DialogContent className="z-[60]">
              <h2 className="m-0 text-[14px] font-medium" data-testid="files-conflict-title">
                文件夹已存在
              </h2>
              <p className="m-0 text-[13px] text-muted-foreground">
                {filePanelConflictDescription(conflict.name)}
              </p>
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-testid="files-conflict-skip"
                  onClick={() => void handleConflictDecision("skip")}
                >
                  {FILE_PANEL_CANCEL}
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-testid="files-conflict-rename"
                  onClick={() => void handleConflictDecision("rename")}
                >
                  {FILE_PANEL_CONFLICT_RENAME}
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  data-testid="files-conflict-overwrite"
                  // `disabled: isFolder`：撞到目录时覆盖不成立
                  //（"覆盖＝先删后导"那一套只对文件有落点）。本屏唯一入口是建目录 ⇒ 恒禁用。
                  disabled={conflict.existingKind === "folder"}
                  onClick={() => void handleConflictDecision("overwrite")}
                >
                  {FILE_PANEL_CONFLICT_OVERWRITE}
                </Button>
              </div>
            </DialogContent>
          </DialogPortal>
        </Dialog>
      )}

      {pendingDelete !== null && (
        <Dialog open onOpenChange={() => setPendingDelete(null)}>
          <DialogPortal>
            <DialogOverlay className="z-[60]" />
            {/* U8 ②：菜单项已随右键菜单卸载，Radix 的 triggerRef 为空 ⇒ 显式还回
                被右键的那一行（取消／Escape 时行仍在场；确认删除后行已卸载则不抢）。 */}
            <DialogContent
              className="z-[60]"
              returnFocus={() => rowElementsRef.current.get(pendingDelete.paths[0]) ?? null}
            >
              <h2 className="m-0 text-[14px] font-medium" data-testid="files-delete-title">
                {pendingDelete.paths.length > 1
                  ? `删除 ${pendingDelete.paths.length} 项`
                  : pendingDelete.isDirectory
                    ? FILE_PANEL_DELETE_FOLDER
                    : FILE_PANEL_DELETE_FILE}
              </h2>
              <p className="m-0 text-[13px] text-muted-foreground">
                {pendingDelete.paths.length > 1
                  ? filePanelDeleteMultipleConfirm(pendingDelete.paths.length)
                  : pendingDelete.isDirectory
                    ? filePanelDeleteFolderConfirm(baseNameOfPath(pendingDelete.paths[0]))
                    : filePanelDeleteFileConfirm(baseNameOfPath(pendingDelete.paths[0]))}
              </p>
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-testid="files-delete-cancel"
                  onClick={() => setPendingDelete(null)}
                >
                  {FILE_PANEL_CANCEL}
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  data-testid="files-delete-confirm"
                  onClick={() => void handleDeleteConfirm()}
                >
                  {FILE_PANEL_CONFIRM}
                </Button>
              </div>
            </DialogContent>
          </DialogPortal>
        </Dialog>
      )}
    </section>
  );
}

/** 拖放用的 MIME（`RESOURCE_DRAG_MIME`）。 */
export const FILES_DRAG_MIME = "application/x-stardust-resource";

function baseNameOfPath(relativePath: string): string {
  const cut = relativePath.lastIndexOf("/");
  return cut < 0 ? relativePath : relativePath.slice(cut + 1);
}

/** 搜索态下的扁平行（跳过展开状态，命中即显示；命中项的祖先链跟着露头）。 */
function collectMatching(
  root: WorkspaceTreeNode,
  matchOf: (name: string) => boolean,
): WorkspaceTreeNode[] {
  const result: WorkspaceTreeNode[] = [];
  const walk = (node: WorkspaceTreeNode): boolean => {
    let anyChild = false;
    for (const child of node.children) {
      const hit = child.kind === "file" ? matchOf(child.name) : walk(child);
      if (hit) {
        result.push(child);
        anyChild = true;
      }
    }
    return anyChild || (node.kind === "folder" && node.path !== WORKSPACE_ROOT_PATH && matchOf(node.name));
  };
  walk(root);
  return result;
}

/** 展开态下的可见扁平行（父在前、子紧随；未展开的子树整支不出现）。 */
function flattenVisible(root: WorkspaceTreeNode, expanded: Set<string>): WorkspaceTreeNode[] {
  const result: WorkspaceTreeNode[] = [];
  const walk = (node: WorkspaceTreeNode): void => {
    for (const child of node.children) {
      result.push(child);
      if (child.kind === "folder" && expanded.has(child.path)) walk(child);
    }
  };
  walk(root);
  return result;
}

/** 菜单条目（本仓唯一用法，见 `components/ui/context-menu.tsx` 头注：Item 用 `asChild`
 * 落在 `ui/button` 上——素坯底 + 条目行为属性由 Slot 合并）。 */
function RowMenuItem({
  testId,
  label,
  onSelect,
}: {
  testId: string;
  label: string;
  onSelect: () => void;
}): React.ReactElement {
  return (
    // `onSelect` 挂在 **Item** 上（Radix 读的是它自己的 prop；挂到 Button 上不会被读，
    // 见 `canvas/NodeContextMenu.tsx:117-124` 同一处写法）。
    <ContextMenuItem asChild onSelect={() => onSelect()}>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="w-full justify-start font-normal"
        data-testid={testId}
      >
        {label}
      </Button>
    </ContextMenuItem>
  );
}

function FileKindIcon({ kind }: { kind: string }): React.ReactElement {
  const className = "size-3.5 shrink-0 text-muted-foreground";
  if (kind === "image") return <ImageIcon className={className} aria-hidden />;
  if (kind === "video") return <Video className={className} aria-hidden />;
  if (kind === "audio") return <Music className={className} aria-hidden />;
  if (kind === "text") return <FileText className={className} aria-hidden />;
  return <FileIcon className={className} aria-hidden />;
}

interface TreeRowProps {
  node: WorkspaceTreeNode;
  expanded: Set<string>;
  selectedPath: string | null;
  renamingPath: string | null;
  dropTarget: string | null;
  nowMilliseconds: number;
  creating: { parentPath: string } | null;
  onToggle: (path: string) => void;
  onSelect: (path: string) => void;
  onOpen: (entry: FileListEntry) => void;
  onStartRename: (path: string) => void;
  onCancelRename: () => void;
  onRenameConfirm: (path: string, name: string) => Promise<void>;
  onStartCreate: (parentPath: string) => void;
  onDuplicate: (path: string) => Promise<void>;
  onDelete: (path: string, isDirectory: boolean) => void;
  onCopyPath: (path: string) => Promise<void>;
  onSetDropTarget: (path: string | null) => void;
  onDrop: (sourcePath: string, targetDir: string) => Promise<void>;
  onCreateConfirm: (name: string) => Promise<void>;
  onCreateCancel: () => void;
  /** 删除确认框关闭时的"归还焦点"锚（见 `TreeRow` 行上的 ref）；不是控件契约。 */
  registerRowElement?: (path: string, element: HTMLDivElement | null) => void;
}

function TreeRow(props: TreeRowProps): React.ReactElement {
  const { node } = props;
  const isFolder = node.kind === "folder";
  const isOpen = isFolder && props.expanded.has(node.path);
  const isSelected = props.selectedPath === node.path;

  return (
    <>
      <li
        className="m-0 list-none"
        onDragOver={(event) => {
          if (!isFolder) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = "move";
          props.onSetDropTarget(node.path);
        }}
        onDragLeave={() => props.onSetDropTarget(null)}
        onDrop={(event) => {
          if (!isFolder) return;
          // ★ P-73：目录行是**最终落点**——这次 drop 由目录行就地收口，不再冒到
          // `files-body` 根区口。否则同一次 drop 会被根区当成「移到根」再发一发
          // （真机：nest→根 201 后 3ms 再 500 `FileNotFoundError`，成功后反而报
          // 「移动失败」）。
          // 无论成败都停：目录行已经「接管」了这次 drop，坏载荷/移动失败也由目录行
          // 自己的错误面报，根区不许再发第二发。
          // 文件行**不**停（上面 `if (!isFolder) return`）：W-196 的规避依赖文件行
          // drop 冒泡到根区。
          event.stopPropagation();
          const source = event.dataTransfer.getData(FILES_DRAG_MIME);
          props.onSetDropTarget(null);
          if (source !== "") void props.onDrop(source, node.path);
        }}
      >
        <ContextMenu modal={false}>
          <ContextMenuTrigger asChild>
            <div
              ref={(element) => props.registerRowElement?.(node.path, element)}
              role="button"
              tabIndex={0}
              draggable={props.renamingPath !== node.path}
              aria-selected={isSelected}
              data-testid={`file-row-${node.path}`}
              className={
                "group flex h-8 cursor-default items-center gap-1 rounded-md pr-1 text-[13px] select-none " +
                (isSelected ? "bg-foreground/[0.12]" : "hover:bg-foreground/5") +
                (props.dropTarget === node.path ? " outline outline-1 outline-ring/50" : "")
              }
              style={{ paddingLeft: node.depth * TREE_INDENT_PIXELS + 4 }}
              onDragStart={(event) => {
                event.dataTransfer.setData(FILES_DRAG_MIME, node.path);
                event.dataTransfer.effectAllowed = "move";
              }}
              onClick={() => {
                props.onSelect(node.path);
                if (isFolder) props.onToggle(node.path);
              }}
              onDoubleClick={() => {
                if (!isFolder && node.file) props.onOpen(node.file);
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter") props.onSelect(node.path);
              }}
            >
              {isFolder ? (
                isOpen ? (
                  <ChevronDown className="size-3 shrink-0" aria-hidden />
                ) : (
                  <ChevronRight className="size-3 shrink-0" aria-hidden />
                )
              ) : (
                <span className="w-3 shrink-0" aria-hidden />
              )}
              {isFolder ? (
                isOpen ? (
                  <FolderOpen className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                ) : (
                  <Folder className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                )
              ) : (
                <FileKindIcon kind={detectFileKind(node.name)} />
              )}
              {props.renamingPath === node.path ? (
                <InlineNameInput
                  initialName={node.name}
                  onConfirm={(name) => props.onRenameConfirm(node.path, name)}
                  onCancel={props.onCancelRename}
                />
              ) : (
                <span className="min-w-0 flex-1 truncate" title={node.path}>
                  {node.name}
                </span>
              )}
              {!isFolder && node.file && (
                <span className="shrink-0 text-[11px] text-muted-foreground">
                  {formatFileSize(node.file.size)}
                </span>
              )}
            </div>
          </ContextMenuTrigger>
          <ContextMenuContent className="z-[60]">
            {!isFolder && node.file && (
              <RowMenuItem
                testId={`files-menu-open-${node.path}`}
                label={FILE_PANEL_OPEN}
                onSelect={() => {
                  if (node.file) props.onOpen(node.file);
                }}
              />
            )}
            {isFolder && (
              <RowMenuItem
                testId={`files-menu-new-folder-inside-${node.path}`}
                label={FILE_PANEL_NEW_FOLDER}
                onSelect={() => props.onStartCreate(node.path)}
              />
            )}
            <RowMenuItem
              testId={`files-menu-copy-path-${node.path}`}
              label={FILE_PANEL_COPY_PATH}
              onSelect={() => void props.onCopyPath(node.path)}
            />
            {!isFolder && (
              <RowMenuItem
                testId={`files-menu-duplicate-${node.path}`}
                label={FILE_PANEL_DUPLICATE}
                onSelect={() => void props.onDuplicate(node.path)}
              />
            )}
            <RowMenuItem
              testId={`files-menu-rename-${node.path}`}
              label={FILE_PANEL_RENAME}
              onSelect={() => props.onStartRename(node.path)}
            />
            <RowMenuItem
              testId={`files-menu-delete-${node.path}`}
              label={isFolder ? FILE_PANEL_DELETE_FOLDER : FILE_PANEL_DELETE_FILE}
              onSelect={() => props.onDelete(node.path, isFolder)}
            />
          </ContextMenuContent>
        </ContextMenu>
      </li>
      {isFolder && isOpen && props.creating !== null && props.creating.parentPath === node.path && (
        <CreateRow
          depth={node.depth + 1}
          onConfirm={props.onCreateConfirm}
          onCancel={props.onCreateCancel}
        />
      )}
    </>
  );
}

function CreateRow({
  depth,
  onConfirm,
  onCancel,
}: {
  depth: number;
  onConfirm: (name: string) => Promise<void>;
  onCancel: () => void;
}): React.ReactElement {
  return (
    <li className="m-0 flex h-8 list-none items-center" data-testid="files-create-row">
      <InlineNameInput initialName="" onConfirm={onConfirm} onCancel={onCancel} depth={depth} />
    </li>
  );
}

/** 内联名字输入（`InlineInput`）。
 *
 * 键位逐条对齐：Enter 提交、Esc 取消、失焦提交、合成中不提交、空名或同名＝取消。
 * `settledRef` 防 Enter 与 blur 双触发（同一个闸）。 */
function InlineNameInput({
  initialName,
  onConfirm,
  onCancel,
  depth = 0,
}: {
  initialName: string;
  onConfirm: (name: string) => Promise<void>;
  onCancel: () => void;
  depth?: number;
}): React.ReactElement {
  const [value, setValue] = useState(initialName);
  const settledRef = useRef(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []);

  const settle = useCallback(
    (next: string | null): void => {
      if (settledRef.current) return;
      settledRef.current = true;
      const trimmed = next === null ? "" : jsTrim(next);
      if (next === null || trimmed === "" || trimmed === jsTrim(initialName)) {
        onCancel();
        return;
      }
      void onConfirm(next);
    },
    [initialName, onCancel, onConfirm],
  );

  return (
    <input
      ref={inputRef}
      className="min-w-0 flex-1 rounded-sm border border-ring/50 bg-background px-1 text-[13px] outline-none"
      style={{ marginLeft: depth * TREE_INDENT_PIXELS }}
      data-testid="files-inline-name"
      value={value}
      onChange={(event) => setValue(event.target.value)}
      onClick={(event) => event.stopPropagation()}
      onDoubleClick={(event) => event.stopPropagation()}
      onKeyDown={(event) => {
        event.stopPropagation();
        if (event.nativeEvent.isComposing) return;
        if (event.key === "Enter") {
          event.preventDefault();
          settle(value);
        } else if (event.key === "Escape") {
          event.preventDefault();
          settle(null);
        }
      }}
          onBlur={() => settle(value)}
    />
  );
}
