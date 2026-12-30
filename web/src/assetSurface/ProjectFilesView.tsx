/** 项目文件视图——
 *
 * 「文件账本 也不用单列 放到项目文件中就好」「项目文件这个子页面里面优先采用列表 表单式
 * 详细信息 的这样一眼看的信息多」。
 *
 * ## 形态：一张表，两个数据源
 *
 * 主体是**原生 `<table>` 语义 ＋ Tailwind**（表头吸顶、行高 36px、长名 truncate＋title、
 * 行内动作右对齐）。版式骨架参考 Ant Design：`demo table basic`／`doc table`
 * （表头层级、列对齐、行高）与 `demo descriptions`（详情标签/值两列）；实现不引 antd
 * 运行时、不引第二套主题，仍走本仓 shadcn 件与 token。
 *
 * 「只看项目资产」是工具条上的一枚**筛选 chip**，但它切的是**数据源**而不是行级过滤：
 * - 账本行来自 `GET /api/assets`（有 `id/type/fileSize/time/tagIds`）；
 * - 项目资产候选来自 `GET /api/files/project-asset-mention-search`（只有
 *   `name/path/kind/mtimeMs`，**没有 id、大小、标签**）。
 * 两份数据**没有共同主键**，合不进一个可 join 的结果集 ⇒ 按既定退路「同一内容区的
 * 二选一切换」：同一张表、同一行结构，缺的格子显示「—」，无 `id` 的项目资产行不显示
 * 「关系」动作（没有可查血缘的资产 id，不放假按钮）。
 *
 * ## 次级工具不占视图
 *
 * - 「账本维护」＝既有 `AssetSurfacePanel`（元数据/标签/缺件/对账/文本资产）收进弹层；
 * - 「锚定项目资产」＝既有 `ProjectAssetsPanel`（搜索＋锚定）收进弹层。
 * 两个弹层关闭时重拉当前数据源——维护面自己的写口不向外广播，重拉是唯一不会读旧账的做法。
 *
 * ## 三态
 *
 * 加载/失败/空都照实上屏；失败行 `role="alert"` 带重试。外部回体不可信：行级只保留
 * 形状能认的行（缺 name 回退 path），大小/时间/标签读不出就不编。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { File as FileIcon, FileText, FileVideo, Image as ImageIcon, Music } from "lucide-react";

import { PreviewImage, type PreviewKind } from "../components/preview-slot";
import { Button } from "../components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "../components/ui/sheet";
import { Dialog, DialogContent } from "../components/ui/dialog";
import { ProjectAssetsPanel } from "../projectAssets/ProjectAssetsPanel";
import type { ProjectAssetsClient } from "../projectAssets/projectAssetsApi";
import {
  MediaFileOpenLink,
  MediaFileViewer,
  type MediaFileViewerKind,
} from "../preview/MediaFileDialog";
import {
  PROJECT_ASSETS_EMPTY,
  PROJECT_ASSETS_NO_MATCH,
} from "../projectAssets/projectAssetsConstants";
import {
  resolveTagIds,
  type CanvasTagRegistry,
} from "../tags/tagRegistry";
import { publishTagRegistry, useTagRegistrySnapshot } from "../tags/tagRegistryStore";
import { resolveTagName } from "../tags/tagStrings";
import type { CanvasTagsClientLike } from "../tags/canvasTagsClient";
import { AssetSurfacePanel } from "./AssetSurfacePanel";
import type { AssetSurfaceClientLike, AssetSurfaceRecord } from "./assetSurfaceApi";
import {
  ASSET_LIST_EMPTY_TEXT,
  FILE_EXPLORER_ASSET_MISSING_LABEL,
  isMissingAssetRecord,
} from "./assetSurfaceConstants";
import {
  PROJECT_FILES_ANCHOR_DIALOG_TITLE,
  PROJECT_FILES_ANCHOR_LABEL,
  PROJECT_FILES_CLOSE_LABEL,
  PROJECT_FILES_COLUMN_LABELS,
  PROJECT_FILES_COPY_FAILED_LABEL,
  PROJECT_FILES_COPY_LABEL,
  PROJECT_FILES_COPY_TITLE,
  PROJECT_FILES_COPIED_LABEL,
  PROJECT_FILES_DETAIL_LABELS,
  PROJECT_FILES_DETAIL_TITLE,
  PROJECT_FILES_LOADING_TEXT,
  PROJECT_FILES_LOAD_FAILED_TITLE,
  PROJECT_FILES_MAINTENANCE_DIALOG_TITLE,
  PROJECT_FILES_MAINTENANCE_LABEL,
  PROJECT_FILES_ONLY_PROJECT_ASSETS_LABEL,
  PROJECT_FILES_OPEN_LABEL,
  PROJECT_FILES_PLACEHOLDER,
  PROJECT_FILES_PREVIEW_ARIA_LABEL,
  PROJECT_FILES_PROJECT_LIMIT,
  PROJECT_FILES_PROJECT_LOAD_FAILED_TITLE,
  PROJECT_FILES_RAW_SIZE_TITLE_PREFIX,
  PROJECT_FILES_RELATIONS_LABEL,
  PROJECT_FILES_RETRY_LABEL,
  PROJECT_FILES_SEARCH_LABEL,
  PROJECT_FILES_SEARCH_PLACEHOLDER,
  PROJECT_FILES_SORT_LABEL,
  PROJECT_FILES_SORT_OPTIONS,
  PROJECT_FILES_SOURCE_LEDGER_LABEL,
  PROJECT_FILES_SOURCE_PROJECT_LABEL,
  PROJECT_FILES_TAG_SEPARATOR,
  PROJECT_FILES_TABLE_ARIA_LABEL,
  PROJECT_FILES_TYPE_FILTERS,
  PROJECT_FILES_TYPE_FILTER_LABEL,
  type ProjectFileSortMode,
  type ProjectFileTypeFilter,
} from "./projectFilesConstants";
import {
  describeFileKind,
  filePreviewKind,
  filePreviewUrl,
  fileViewerUrl,
  formatHumanFileSize,
} from "./projectFileDisplay";

/** 行来自哪个数据源（同一张表里分得清；缺 id 的项目资产行不挂「关系」）。 */
export type ProjectFileSource = "ledger" | "project";

/** 表的一行（两个数据源归一到同一形状）。 */
export interface ProjectFileRow {
  /** React key：账本＝资产 id；项目资产＝`project:<path>`（候选没有 id）。 */
  readonly key: string;
  /** 账本行才有（血缘查询要它）；项目资产候选没有 id ⇒ `undefined`。 */
  readonly assetId?: string;
  readonly name: string;
  readonly path: string;
  readonly kind: string;
  readonly sizeBytes?: number | null;
  /** ISO 时间串（项目资产的 `mtimeMs` 也归一成它）。 */
  readonly time?: string;
  readonly tagNames: readonly string[];
  readonly missing: boolean;
  readonly source: ProjectFileSource;
}

/** 引用面板需要的资产身份（只有账本行能给）。 */
export interface ProjectFileRelationTarget {
  readonly id: string;
  readonly name: string;
}

export interface ProjectFilesViewProps {
  readonly assetSurface: AssetSurfaceClientLike;
  readonly projectAssets: ProjectAssetsClient;
  /** 名册读取口（标签名上屏用）；缺省不拉（测试/独立挂载用种子名册）。 */
  readonly tagRegistry?: CanvasTagsClientLike;
  /** 「只看项目资产」受控值（深链投递要能把它直接置真）。 */
  readonly onlyProjectAssets: boolean;
  readonly onOnlyProjectAssetsChange: (next: boolean) => void;
  /** 行内「关系」：把资产 id 与名字交给页，由页统一开引用弹层。 */
  readonly onOpenRelations: (asset: ProjectFileRelationTarget) => void;
}

type LoadState =
  | { readonly kind: "loading" }
  | { readonly kind: "ready" }
  | { readonly kind: "error"; readonly message: string };

const INITIAL_LEDGER_STATE: LoadState = { kind: "loading" };
// 项目资产在**第一次打开筛选**时才发网；首帧必须是 loading（深链直接落筛选态时
// 不许先闪一下「暂无项目资产」再变加载）。
const INITIAL_PROJECT_STATE: LoadState = { kind: "loading" };

/** 外部回体不可信：只把可读的错误理由带出来，读不出就给一句兜底（不静默、不编造）。 */
function describeError(error: unknown): string {
  if (error instanceof Error && error.message.trim() !== "") return error.message;
  const text = String(error);
  return text.trim() === "" ? "未知错误" : text;
}

/** 大小照旧账本人话口径（KB/MB/GB；原始字节放 title，见 `projectFileDisplay`）。 */

/** ISO 时间 → `YYYY-MM-DD HH:mm`（UTC）。坏值留空，由格子回退到「—」。 */
function formatFileTime(value: string | undefined): string {
  if (value === undefined || value.trim() === "") return "";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "";
  const iso = parsed.toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)}`;
}

/** 标签 id → 人名（名册里没有的 id 不上屏，绝不把 `color:red` 这种原始 id 卖给用户）。 */
function resolveTagNames(
  tagIds: readonly string[] | undefined,
  registry: CanvasTagRegistry,
): string[] {
  return resolveTagIds(tagIds, registry).map((tag) => resolveTagName(tag));
}

/** 账本行 → 表行。缺 name 回退 path（外部回体不可信，同 `AssetSurfacePanel` 口径）。 */
function toLedgerRow(record: AssetSurfaceRecord, registry: CanvasTagRegistry): ProjectFileRow {
  return {
    key: record.id,
    assetId: record.id,
    name: record.name?.trim() || record.path,
    path: record.path,
    kind: record.type ?? "",
    sizeBytes: record.fileSize,
    time: record.time,
    tagNames: resolveTagNames(record.tagIds, registry),
    missing: isMissingAssetRecord(record),
    source: "ledger",
  };
}

/** 项目资产候选 → 表行（没有 id/大小/标签这三格，如实留空）。 */
function toProjectRow(item: {
  name?: unknown;
  path?: unknown;
  kind?: unknown;
  mtimeMs?: unknown;
}): ProjectFileRow | null {
  // 外部输入逐格读形状：path 是唯一必需键（没有它这一行连 key 都建不出来）。
  if (typeof item.path !== "string" || item.path.trim() === "") return null;
  const path = item.path;
  const name = typeof item.name === "string" && item.name.trim() !== "" ? item.name : path;
  const kind = typeof item.kind === "string" ? item.kind : "";
  const mtimeMs = typeof item.mtimeMs === "number" ? item.mtimeMs : undefined;
  const time =
    mtimeMs !== undefined && Number.isFinite(mtimeMs)
      ? new Date(mtimeMs).toISOString()
      : undefined;
  return {
    key: `project:${path}`,
    name,
    path,
    kind,
    sizeBytes: null,
    time,
    tagNames: [],
    missing: false,
    source: "project",
  };
}

/** 媒体类型 → 一致图标（UX-09：没有缩略图时用统一媒体图标，不用无意义占位纹理）。 */
const FILE_KIND_ICONS: Record<PreviewKind, typeof FileIcon> = {
  image: ImageIcon,
  video: FileVideo,
  audio: Music,
  text: FileText,
  file: FileIcon,
  archive: FileIcon,
  code: FileIcon,
};

function FileKindIcon({ kind, size = 14 }: { kind: string; size?: number }) {
  const Icon = FILE_KIND_ICONS[filePreviewKind(kind)];
  return (
    <span
      data-testid="project-file-kind-icon"
      className="inline-flex shrink-0 items-center justify-center text-muted-foreground"
    >
      <Icon size={size} strokeWidth={1.5} aria-hidden="true" />
    </span>
  );
}

/** 查看器只认图片/视频/音频三档；文本/未知走「图标＋在新窗口打开」出口（P-347）。
 *  Why 不把文本塞进媒体元素：`<img>` 读不了 md、假 `<video>` 更糟——给可见出口比假播放器诚实。 */
function viewerMediaKindOf(kind: string): MediaFileViewerKind | null {
  const previewKind = filePreviewKind(kind);
  if (previewKind === "image" || previewKind === "video" || previewKind === "audio") {
    return previewKind;
  }
  return null;
}

/** 行首 24px 缩略图：图片/视频走 `filePreviewUrl`（相对路径 `/api/thumbnail/{path}`、
 *  绝对路径 `/api/local-file?path=`；两处都接 `?w=`）；其余档与加载失败回统一图标
 *  （`PreviewImage` 失败后卸载 img，不留破图）。P-347：相对路径曾误走 local-file 而 400。 */
function FileThumb({ row }: { row: ProjectFileRow }) {
  const src = filePreviewUrl(row.path, row.kind);
  return (
    <span className="flex size-6 shrink-0 items-center justify-center overflow-hidden rounded-sm bg-muted">
      {src !== undefined ? (
        <PreviewImage
          src={src}
          displayWidth={32}
          objectFit="cover"
          fallback={<FileKindIcon kind={row.kind} />}
        />
      ) : (
        <FileKindIcon kind={row.kind} />
      )}
    </span>
  );
}

export function ProjectFilesView({
  assetSurface,
  projectAssets,
  tagRegistry,
  onlyProjectAssets,
  onOnlyProjectAssetsChange,
  onOpenRelations,
}: ProjectFilesViewProps) {
  const registry = useTagRegistrySnapshot();

  const [ledgerRows, setLedgerRows] = useState<readonly AssetSurfaceRecord[]>([]);
  const [ledgerState, setLedgerState] = useState<LoadState>(INITIAL_LEDGER_STATE);
  const [ledgerToken, setLedgerToken] = useState(0);

  const [projectRows, setProjectRows] = useState<readonly ProjectFileRow[]>([]);
  const [projectState, setProjectState] = useState<LoadState>(INITIAL_PROJECT_STATE);
  const [projectToken, setProjectToken] = useState(0);
  // Why ref：切回账本再切回来时不该重拉（一次"打开筛选"＝一次请求）；失败后置回 false，
  // 让下一次打开/重试能再发。
  const projectLoadedRef = useRef(false);

  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState<ProjectFileTypeFilter>("all");
  const [sortMode, setSortMode] = useState<ProjectFileSortMode>("default");
  const [notice, setNotice] = useState<string | null>(null);
  const [detailRow, setDetailRow] = useState<ProjectFileRow | null>(null);
  const [maintenanceOpen, setMaintenanceOpen] = useState(false);
  const [anchorOpen, setAnchorOpen] = useState(false);

  // ── 名册：画布那棵树会灌；资产页是另一条路由，可能一次都没灌过（同 AssetSurfacePanel）。
  useEffect(() => {
    if (!tagRegistry) return;
    let alive = true;
    void (async () => {
      try {
        const next = await tagRegistry.getTagRegistry();
        if (alive) publishTagRegistry(next);
      } catch (error) {
        console.error("[project-files] 读取标签名册失败:", error);
      }
    })();
    return () => {
      alive = false;
    };
  }, [tagRegistry]);

  // ── 账本：开页即拉（默认数据源，P-347 的"开页即见在册生成物"靠它）。
  useEffect(() => {
    let cancelled = false;
    setLedgerState({ kind: "loading" });
    void (async () => {
      try {
        const rows = await assetSurface.listAssets();
        if (cancelled) return;
        setLedgerRows(rows);
        setLedgerState({ kind: "ready" });
      } catch (error) {
        if (cancelled) return;
        console.error("[project-files] 账本加载失败:", error);
        setLedgerRows([]);
        setLedgerState({ kind: "error", message: describeError(error) });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [assetSurface, ledgerToken]);

  // ── 项目资产：第一次打开筛选时拉一次；之后切来切去不重拉（见 projectLoadedRef）。
  useEffect(() => {
    if (!onlyProjectAssets) return;
    if (projectLoadedRef.current) return;
    projectLoadedRef.current = true;
    let cancelled = false;
    setProjectState({ kind: "loading" });
    void (async () => {
      try {
        const result = await projectAssets.searchProjectAssetMentions(
          "",
          PROJECT_FILES_PROJECT_LIMIT,
        );
        if (cancelled) return;
        const rows = result.items
          .map((item) => toProjectRow(item))
          .filter((row): row is ProjectFileRow => row !== null);
        setProjectRows(rows);
        setProjectState({ kind: "ready" });
      } catch (error) {
        if (cancelled) return;
        console.error("[project-files] 项目资产加载失败:", error);
        projectLoadedRef.current = false;
        setProjectRows([]);
        setProjectState({ kind: "error", message: describeError(error) });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [onlyProjectAssets, projectAssets, projectToken]);

  const ledgerTableRows = useMemo(
    () => ledgerRows.map((record) => toLedgerRow(record, registry)),
    [ledgerRows, registry],
  );

  const activeRows = onlyProjectAssets ? projectRows : ledgerTableRows;
  const activeState = onlyProjectAssets ? projectState : ledgerState;

  const filteredRows = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    const typed =
      typeFilter === "all"
        ? activeRows
        : activeRows.filter((row) => row.kind.trim().toLocaleLowerCase() === typeFilter);
    const searched =
      needle === ""
        ? typed
        : typed.filter(
            (row) =>
              row.name.toLocaleLowerCase().includes(needle) ||
              row.path.toLocaleLowerCase().includes(needle),
          );
    if (sortMode === "default") return searched;
    const sorted = [...searched];
    if (sortMode === "name") {
      sorted.sort((a, b) => a.name.localeCompare(b.name, "zh-Hans-CN"));
      return sorted;
    }
    // 时间档：新到旧；无时间行沉底（不编时间）。
    sorted.sort((a, b) => {
      const ta = a.time === undefined ? Number.NaN : Date.parse(a.time);
      const tb = b.time === undefined ? Number.NaN : Date.parse(b.time);
      const va = Number.isNaN(ta) ? Number.NEGATIVE_INFINITY : ta;
      const vb = Number.isNaN(tb) ? Number.NEGATIVE_INFINITY : tb;
      return vb - va;
    });
    return sorted;
  }, [activeRows, query, typeFilter, sortMode]);

  const emptyText =
    query.trim() !== ""
      ? PROJECT_ASSETS_NO_MATCH
      : onlyProjectAssets
        ? PROJECT_ASSETS_EMPTY
        : ASSET_LIST_EMPTY_TEXT;

  const retryActive = useCallback((): void => {
    if (onlyProjectAssets) {
      projectLoadedRef.current = false;
      setProjectToken((token) => token + 1);
      return;
    }
    setLedgerToken((token) => token + 1);
  }, [onlyProjectAssets]);

  /** 关维护/锚定弹层时重拉当前数据源：面板的写口不向外广播，重拉是唯一不读旧账的做法。 */
  const refreshActive = useCallback((): void => {
    if (onlyProjectAssets) {
      projectLoadedRef.current = false;
      setProjectToken((token) => token + 1);
      return;
    }
    setLedgerToken((token) => token + 1);
  }, [onlyProjectAssets]);

  /** 关维护弹层：维护面写的是**账本**（元数据/标签/缺件）⇒ 账本必重拉；
   *  当前若正看项目资产，它也跟着重拉（同一次关闭只发这两条，不循环）。 */
  const refreshAfterMaintenance = useCallback((): void => {
    setLedgerToken((token) => token + 1);
    if (onlyProjectAssets) {
      projectLoadedRef.current = false;
      setProjectToken((token) => token + 1);
    }
  }, [onlyProjectAssets]);

  const handleOnlyProjectAssetsChange = useCallback((): void => {
    setNotice(null);
    onOnlyProjectAssetsChange(!onlyProjectAssets);
  }, [onOnlyProjectAssetsChange, onlyProjectAssets]);

  const handleCopyPath = useCallback(async (row: ProjectFileRow): Promise<void> => {
    try {
      const clipboard = navigator.clipboard;
      if (clipboard === undefined || typeof clipboard.writeText !== "function") {
        throw new Error("clipboard unavailable");
      }
      await clipboard.writeText(row.path);
      setNotice(PROJECT_FILES_COPIED_LABEL);
    } catch (error) {
      // 不静默（规矩 #7）：复制失败说人话，并留一条日志给排障。
      console.error("[project-files] 复制路径失败:", error);
      setNotice(PROJECT_FILES_COPY_FAILED_LABEL);
    }
  }, []);

  const closeDetail = useCallback((): void => setDetailRow(null), []);

  const loadingText = PROJECT_FILES_LOADING_TEXT;
  const errorTitle = onlyProjectAssets
    ? PROJECT_FILES_PROJECT_LOAD_FAILED_TITLE
    : PROJECT_FILES_LOAD_FAILED_TITLE;

  return (
    <div className="flex h-full min-h-0 flex-col bg-card text-foreground" data-testid="project-files-view">
      {/* ── 工具条：搜索 / 只看项目资产 / 次级工具（Ant Space 的 8px 节奏）── */}
      <div className="shrink-0 border-b border-border px-4 py-2">
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={query}
            aria-label={PROJECT_FILES_SEARCH_LABEL}
            placeholder={PROJECT_FILES_SEARCH_PLACEHOLDER}
            data-action-ui-id="project-files-search"
            className="h-7 w-56 rounded-sm border border-border bg-background px-2 text-xs text-foreground outline-none focus-visible:border-ring"
            onChange={(event) => setQuery(event.target.value)}
          />
          {/* UX-09：类型筛选与排序都基于行里真实字段（kind/time），不做假控件。
              用原生 select：键盘/读屏免费，且不引第二套弹层依赖。 */}
          <select
            value={typeFilter}
            aria-label={PROJECT_FILES_TYPE_FILTER_LABEL}
            data-action-ui-id="project-files-type-filter"
            className="h-7 cursor-pointer rounded-sm border border-border bg-background px-2 text-xs text-foreground outline-none focus-visible:border-ring"
            onChange={(event) => setTypeFilter(event.target.value as ProjectFileTypeFilter)}
          >
            {PROJECT_FILES_TYPE_FILTERS.map((item) => (
              <option key={item.id} value={item.id}>
                {item.label}
              </option>
            ))}
          </select>
          <select
            value={sortMode}
            aria-label={PROJECT_FILES_SORT_LABEL}
            data-action-ui-id="project-files-sort"
            className="h-7 cursor-pointer rounded-sm border border-border bg-background px-2 text-xs text-foreground outline-none focus-visible:border-ring"
            onChange={(event) => setSortMode(event.target.value as ProjectFileSortMode)}
          >
            {PROJECT_FILES_SORT_OPTIONS.map((item) => (
              <option key={item.id} value={item.id}>
                {item.label}
              </option>
            ))}
          </select>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            aria-pressed={onlyProjectAssets}
            data-action-ui-id="project-files-only-project-assets"
            className={
              onlyProjectAssets
                ? "border-ink-block bg-ink-block text-ink-block-foreground hover:bg-ink-block hover:text-ink-block-foreground"
                : undefined
            }
            onClick={handleOnlyProjectAssetsChange}
          >
            {PROJECT_FILES_ONLY_PROJECT_ASSETS_LABEL}
          </Button>
          <span className="flex-1" />
          {notice !== null ? (
            <span role="status" className="text-[11px] text-muted-foreground">
              {notice}
            </span>
          ) : null}
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-action-ui-id="project-files-maintenance"
            onClick={() => setMaintenanceOpen(true)}
          >
            {PROJECT_FILES_MAINTENANCE_LABEL}
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-action-ui-id="project-files-anchor"
            onClick={() => setAnchorOpen(true)}
          >
            {PROJECT_FILES_ANCHOR_LABEL}
          </Button>
        </div>
      </div>

      {/* ── 表格主体：自己滚，页面不整体横滚 ── */}
      <div className="min-h-0 flex-1 overflow-auto" data-testid="project-files-table-scroll">
        <table
          className="w-full table-fixed border-collapse text-[13px]"
          aria-label={PROJECT_FILES_TABLE_ARIA_LABEL}
        >
          <thead className="sticky top-0 z-10 bg-muted">
            <tr className="h-8 border-b border-border text-[11px] text-muted-foreground">
              <th scope="col" className="w-[26%] px-3 text-left font-medium max-sm:w-[64%]">
                {PROJECT_FILES_COLUMN_LABELS.name}
              </th>
              <th
                scope="col"
                className="hidden w-[26%] px-3 text-left font-medium xl:table-cell"
              >
                {PROJECT_FILES_COLUMN_LABELS.path}
              </th>
              <th scope="col" className="w-[8%] px-3 text-left font-medium max-sm:w-[36%]">
                {PROJECT_FILES_COLUMN_LABELS.type}
              </th>
              <th
                scope="col"
                className="hidden w-[10%] px-3 text-right font-medium sm:table-cell"
              >
                {PROJECT_FILES_COLUMN_LABELS.size}
              </th>
              <th
                scope="col"
                className="hidden w-[14%] px-3 text-left font-medium sm:table-cell"
              >
                {PROJECT_FILES_COLUMN_LABELS.time}
              </th>
              <th
                scope="col"
                className="hidden w-[10%] px-3 text-left font-medium xl:table-cell"
              >
                {PROJECT_FILES_COLUMN_LABELS.tags}
              </th>
              <th
                scope="col"
                className="w-[16%] px-3 text-right font-medium max-sm:hidden"
              >
                {PROJECT_FILES_COLUMN_LABELS.actions}
              </th>
            </tr>
          </thead>
          <tbody>
            {activeState.kind === "loading" ? (
              <tr>
                <td colSpan={7} className="px-3 py-10 text-center text-xs text-muted-foreground">
                  {loadingText}
                </td>
              </tr>
            ) : activeState.kind === "error" ? (
              <tr>
                <td colSpan={7} className="px-3 py-8">
                  <div
                    role="alert"
                    className="flex flex-col items-center gap-2 text-xs text-destructive"
                  >
                    <p className="font-medium">{errorTitle}</p>
                    <p className="text-destructive/80">{activeState.message}</p>
                    <Button type="button" variant="secondary" size="sm" onClick={retryActive}>
                      {PROJECT_FILES_RETRY_LABEL}
                    </Button>
                  </div>
                </td>
              </tr>
            ) : filteredRows.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-3 py-10 text-center text-xs text-muted-foreground">
                  {emptyText}
                </td>
              </tr>
            ) : (
              filteredRows.map((row) => (
                <tr
                  key={row.key}
                  data-testid="project-files-row"
                  data-source={row.source}
                  data-asset-id={row.assetId}
                  className="h-9 cursor-pointer border-b border-border/70 hover:bg-secondary/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                  tabIndex={0}
                  aria-haspopup="dialog"
                  aria-label={`查看 ${row.name} 详情`}
                  onClick={() => setDetailRow(row)}
                  onKeyDown={(event) => {
                    // P-384：行是主打开入口但原为 `<tr onClick>`，键盘不可达
                    //（窄屏操作列的「打开」按钮又被 max-sm:hidden 藏掉）。
                    // Enter/Space 走同一条路径；Space 需 preventDefault 防滚动。
                    if (event.key !== "Enter" && event.key !== " ") return;
                    event.preventDefault();
                    setDetailRow(row);
                  }}
                >
                  <td data-column="name" className="min-w-0 px-3">
                    <span className="flex min-w-0 items-center gap-1.5">
                      <FileThumb row={row} />
                      <span
                        className="block max-w-[220px] truncate"
                        title={row.name}
                      >
                        {row.name}
                      </span>
                      {row.missing ? (
                        <span className="shrink-0 text-[10px] text-destructive">
                          {FILE_EXPLORER_ASSET_MISSING_LABEL}
                        </span>
                      ) : null}
                    </span>
                  </td>
                  <td data-column="path" className="hidden min-w-0 px-3 xl:table-cell">
                    <span
                      className="block max-w-[340px] truncate text-muted-foreground"
                      title={row.path}
                    >
                      {row.path}
                    </span>
                  </td>
                  <td data-column="type" className="px-3 text-muted-foreground">
                    {describeFileKind(row.kind) !== "" ? describeFileKind(row.kind) : PROJECT_FILES_PLACEHOLDER}
                  </td>
                  <td
                    data-column="size"
                    className="hidden px-3 text-right tabular-nums text-muted-foreground sm:table-cell"
                  >
                    <span
                      title={
                        typeof row.sizeBytes === "number" && Number.isFinite(row.sizeBytes)
                          ? `${PROJECT_FILES_RAW_SIZE_TITLE_PREFIX}${row.sizeBytes} B`
                          : undefined
                      }
                    >
                      {formatHumanFileSize(row.sizeBytes) || PROJECT_FILES_PLACEHOLDER}
                    </span>
                  </td>
                  <td
                    data-column="time"
                    className="hidden px-3 text-muted-foreground sm:table-cell"
                  >
                    {formatFileTime(row.time) || PROJECT_FILES_PLACEHOLDER}
                  </td>
                  <td data-column="tags" className="hidden px-3 xl:table-cell">
                    <span
                      className="block max-w-[160px] truncate text-muted-foreground"
                      title={row.tagNames.join(PROJECT_FILES_TAG_SEPARATOR)}
                    >
                      {row.tagNames.length > 0
                        ? row.tagNames.join(PROJECT_FILES_TAG_SEPARATOR)
                        : PROJECT_FILES_PLACEHOLDER}
                    </span>
                  </td>
                  <td
                    data-column="actions"
                    className="px-3 text-right whitespace-nowrap max-sm:hidden"
                  >
                    <span className="inline-flex items-center gap-1">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        data-action-ui-id="project-files-row-open"
                        onClick={(event) => {
                          event.stopPropagation();
                          setDetailRow(row);
                        }}
                      >
                        {PROJECT_FILES_OPEN_LABEL}
                      </Button>
                      {row.assetId !== undefined ? (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          data-action-ui-id="project-files-row-relations"
                          onClick={(event) => {
                            event.stopPropagation();
                            const assetId = row.assetId;
                            if (assetId === undefined) return;
                            onOpenRelations({ id: assetId, name: row.name });
                          }}
                        >
                          {PROJECT_FILES_RELATIONS_LABEL}
                        </Button>
                      ) : null}
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        title={PROJECT_FILES_COPY_TITLE}
                        data-action-ui-id="project-files-row-copy"
                        onClick={(event) => {
                          event.stopPropagation();
                          void handleCopyPath(row);
                        }}
                      >
                        {PROJECT_FILES_COPY_LABEL}
                      </Button>
                    </span>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* ── 预览抽屉（UX-09，第 5.5 节「行点击打开预览抽屉」）：媒体预览固定在上，
          详情标签/值两列在下（骨架仍照 Ant Descriptions horizontal）。 ── */}
      <Sheet open={detailRow !== null} onOpenChange={(next) => (!next ? closeDetail() : undefined)}>
        {detailRow !== null ? (
          <SheetContent
            side="right"
            aria-label={PROJECT_FILES_PREVIEW_ARIA_LABEL}
            className="w-[min(480px,100vw)] gap-0 p-0"
          >
            <div className="flex h-full min-h-0 flex-col">
              <SheetHeader className="shrink-0 border-b border-border px-4 py-3">
                <SheetTitle className="text-sm font-medium text-foreground">
                  {PROJECT_FILES_DETAIL_TITLE}
                </SheetTitle>
              </SheetHeader>
              <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
                {/* ★ P-347：点开要**真能看/播**。早先只给一张缩略图，
                    且 URL 把工作区相对路径喂给只吃绝对路径的 `/api/local-file`（后端 400）
                    ⇒ 用户看到的是「点了没反应」。现在图片/视频/音频内嵌查看器
                    （原件走 `/files/{path}`，视频 `<video controls>` 可播）；文本/未知给
                    「在新窗口打开」的可见出口——失败与不支持都不留空白。 */}
                {(() => {
                  const viewerUrl = fileViewerUrl(detailRow.path);
                  const mediaKind = viewerMediaKindOf(detailRow.kind);
                  return (
                    <div
                      data-testid="project-file-preview"
                      className={`mb-3 flex items-center justify-center overflow-hidden rounded-sm bg-muted ${
                        mediaKind === null ? "h-40" : "h-[min(52vh,360px)]"
                      }`}
                    >
                      {viewerUrl !== undefined && mediaKind !== null ? (
                        <MediaFileViewer
                          kind={mediaKind}
                          src={viewerUrl}
                          name={detailRow.name}
                          poster={
                            mediaKind === "video"
                              ? filePreviewUrl(detailRow.path, detailRow.kind)
                              : undefined
                          }
                        />
                      ) : (
                        <div className="flex flex-col items-center gap-2">
                          <FileKindIcon kind={detailRow.kind} size={40} />
                          {viewerUrl !== undefined ? (
                            <MediaFileOpenLink src={viewerUrl} />
                          ) : null}
                        </div>
                      )}
                    </div>
                  );
                })()}
                <dl className="grid grid-cols-[64px_1fr] items-start gap-x-3 gap-y-1.5 text-xs">
                  <dt className="text-muted-foreground">{PROJECT_FILES_DETAIL_LABELS.name}</dt>
                  <dd className="min-w-0 break-all text-foreground">{detailRow.name}</dd>
                  <dt className="text-muted-foreground">{PROJECT_FILES_DETAIL_LABELS.path}</dt>
                  <dd className="min-w-0 break-all font-mono text-[11px] text-foreground">
                    {detailRow.path}
                  </dd>
                  <dt className="text-muted-foreground">{PROJECT_FILES_DETAIL_LABELS.type}</dt>
                  <dd className="text-foreground">
                    {describeFileKind(detailRow.kind) !== ""
                      ? describeFileKind(detailRow.kind)
                      : PROJECT_FILES_PLACEHOLDER}
                  </dd>
                  <dt className="text-muted-foreground">{PROJECT_FILES_DETAIL_LABELS.size}</dt>
                  <dd
                    className="text-foreground"
                    title={
                      typeof detailRow.sizeBytes === "number" &&
                      Number.isFinite(detailRow.sizeBytes)
                        ? `${PROJECT_FILES_RAW_SIZE_TITLE_PREFIX}${detailRow.sizeBytes} B`
                        : undefined
                    }
                  >
                    {formatHumanFileSize(detailRow.sizeBytes) || PROJECT_FILES_PLACEHOLDER}
                  </dd>
                  <dt className="text-muted-foreground">{PROJECT_FILES_DETAIL_LABELS.time}</dt>
                  <dd className="text-foreground">
                    {formatFileTime(detailRow.time) || PROJECT_FILES_PLACEHOLDER}
                  </dd>
                  <dt className="text-muted-foreground">{PROJECT_FILES_DETAIL_LABELS.tags}</dt>
                  <dd className="text-foreground">
                    {detailRow.tagNames.length > 0
                      ? detailRow.tagNames.join(PROJECT_FILES_TAG_SEPARATOR)
                      : PROJECT_FILES_PLACEHOLDER}
                  </dd>
                  <dt className="text-muted-foreground">{PROJECT_FILES_DETAIL_LABELS.source}</dt>
                  <dd className="text-foreground">
                    {detailRow.source === "ledger"
                      ? PROJECT_FILES_SOURCE_LEDGER_LABEL
                      : PROJECT_FILES_SOURCE_PROJECT_LABEL}
                  </dd>
                </dl>
              </div>
              <div className="flex shrink-0 items-center justify-end gap-2 border-t border-border px-4 py-3">
                {/* 复制结果在抽屉里也要看得见（工具栏那条被遮罩挡着）。 */}
                {notice !== null ? (
                  <span role="status" className="mr-auto text-[11px] text-muted-foreground">
                    {notice}
                  </span>
                ) : null}
                {/* 窄屏（<sm）行内动作列收起 ⇒ 抽屉里补 关系/复制，功能不丢。 */}
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  title={PROJECT_FILES_COPY_TITLE}
                  onClick={() => void handleCopyPath(detailRow)}
                >
                  {PROJECT_FILES_COPY_LABEL}
                </Button>
                {detailRow.assetId !== undefined ? (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      const assetId = detailRow.assetId;
                      if (assetId === undefined) return;
                      onOpenRelations({ id: assetId, name: detailRow.name });
                      closeDetail();
                    }}
                  >
                    {PROJECT_FILES_RELATIONS_LABEL}
                  </Button>
                ) : null}
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-action-ui-id="project-files-detail-close"
                  onClick={closeDetail}
                >
                  {PROJECT_FILES_CLOSE_LABEL}
                </Button>
              </div>
            </div>
          </SheetContent>
        ) : null}
      </Sheet>

      {/* ── 账本维护（既有面板直接复用；关闭时重拉当前数据源）── */}
      <Dialog
        open={maintenanceOpen}
        onOpenChange={(next) => {
          if (next) {
            setMaintenanceOpen(true);
            return;
          }
          setMaintenanceOpen(false);
          refreshAfterMaintenance();
        }}
      >
        {maintenanceOpen ? (
          <DialogContent className="max-w-[880px] gap-0 p-0">
            <div className="flex h-[min(78vh,720px)] min-h-0 flex-col p-4">
              <h2 className="shrink-0 pb-2 text-sm font-medium text-foreground">
                {PROJECT_FILES_MAINTENANCE_DIALOG_TITLE}
              </h2>
              <div className="flex min-h-0 flex-1 flex-col">
                <AssetSurfacePanel client={assetSurface} tagRegistryClient={tagRegistry} />
              </div>
            </div>
          </DialogContent>
        ) : null}
      </Dialog>

      {/* ── 锚定项目资产（既有面板直接复用；关闭时重拉项目资产）── */}
      <Dialog
        open={anchorOpen}
        onOpenChange={(next) => {
          if (next) {
            setAnchorOpen(true);
            return;
          }
          setAnchorOpen(false);
          if (onlyProjectAssets) refreshActive();
        }}
      >
        {anchorOpen ? (
          <DialogContent className="max-w-[720px] gap-0 p-0">
            <div className="flex h-[min(70vh,640px)] min-h-0 flex-col">
              <div className="flex items-center justify-between px-4 pt-4">
                <h2 className="text-sm font-medium text-foreground">
                  {PROJECT_FILES_ANCHOR_DIALOG_TITLE}
                </h2>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    setAnchorOpen(false);
                    if (onlyProjectAssets) refreshActive();
                  }}
                >
                  {PROJECT_FILES_CLOSE_LABEL}
                </Button>
              </div>
              <div className="flex min-h-0 flex-1 flex-col">
                <ProjectAssetsPanel client={projectAssets} />
              </div>
            </div>
          </DialogContent>
        ) : null}
      </Dialog>
    </div>
  );
}
