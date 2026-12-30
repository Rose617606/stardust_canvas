/** G 资产面面板（B13）—— 九条口的面板化实现（四节 + 缺件/对账）。
 *
 * ## 形态对照（挂点不同——记录）
 *
 * | 面 | 做法 |
 * |---|---|
 * | 资产表 | 面板第一节：列表 + `?path=` 单查 + 按目录列（列表行按 `asset.status === "missing"` 画缺失态；按目录列是本仓加法，记录） |
 * | 元数据 | 面板第二节：元数据键值 + JSON 补丁写口（写口宿主不在 ⇒ 本仓加法；`null`＝删键对照服务端语义） |
 * | 资源标签 | 面板第三节：单行 toggle＋批量贴标，**两条都走批量突变路由**（P-164；不再暴露原始 `tagIds` 输入框）——两个入口本身仍是本仓加法 |
 * | 找标 | 第一节「标签 · N」筛选弹层（多选 OR）＋行尾标签名格（P-164） |
 * | 缺件三件 | 面板第四节：**埋点按原值迁移**、标签与失败语一致；**「手动定位」的取路径方式变了**——本仓无桌面层 ⇒ 新路径输入框（记录） |
 * | 对账 | 面板第五节：一颗钮 + 结果直接上屏（本仓加法，记录） |
 * | 新建文本资产 | 面板第六节：内容框 + 一颗钮（本仓加法，记录） |
 *
 * ## 三处共同口径
 *
 * - 写成功之后**回灌本地状态**（回体里那一份才是真值——`tagIds`／`metadata` 都是"写后那一份"）；
 * - 前端只拦"必填为空／坏 JSON"两格（不越权猜服务端校验；既有做法＝ArchivePanel／VoicePanel）；
 * - 失败不许静默：缺件三件的失败语是**失败语 + 服务端原句**拼接，其余各节就地上屏
 *   （既有做法＝B10／B11）。
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { Tag as TagIcon } from "lucide-react";
import { PathPickButton, type PathPickSelection } from "../components/path-pick-button";
import { Button } from "../components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";
import {
  NativeSelect,
  NativeSelectOptGroup,
  NativeSelectOption,
} from "../components/ui/native-select";
import {
  getCanvasTagPresentationColor,
  isCanvasColorTag,
  isCanvasKeywordTag,
  resolveTagIds,
  type CanvasTag,
  type CanvasTagRegistry,
} from "../tags/tagRegistry";
import { TAG_STRINGS, resolveTagName } from "../tags/tagStrings";
import { publishTagRegistry, useTagRegistrySnapshot } from "../tags/tagRegistryStore";
import type { CanvasTagsClientLike } from "../tags/canvasTagsClient";
import {
  ASSET_LIST_COUNT_SUFFIX,
  ASSET_LIST_EMPTY_TEXT,
  ASSET_LIST_FOLDER_PLACEHOLDER,
  ASSET_LIST_LOAD_FOLDER_LABEL,
  ASSET_LIST_LOAD_LABEL,
  ASSET_LIST_MISSING_BADGE,
  ASSET_LIST_PATH_PLACEHOLDER,
  ASSET_LIST_SECTION_TITLE,
  ASSET_METADATA_APPLIED_LABEL,
  ASSET_METADATA_APPLY_LABEL,
  ASSET_METADATA_EMPTY_TEXT,
  ASSET_METADATA_INVALID_JSON,
  ASSET_METADATA_NOT_OBJECT_PATCH,
  ASSET_METADATA_PATCH_PLACEHOLDER,
  ASSET_METADATA_SECTION_TITLE,
  ASSET_MISSING_NEW_PATH_PLACEHOLDER,
  ASSET_MISSING_NEW_PATH_REQUIRED,
  ASSET_MISSING_SECTION_TITLE,
  ASSET_RECONCILE_ACTION_LABEL,
  ASSET_RECONCILE_HINT,
  ASSET_RECONCILE_RUNNING_LABEL,
  ASSET_RECONCILE_SECTION_TITLE,
  ASSET_RECONCILE_STATUS_LABELS,
  ASSET_SURFACE_PANEL_SUBTITLE,
  ASSET_SURFACE_PANEL_TITLE,
  ASSET_TAGS_BATCH_APPLY_LABEL,
  ASSET_TAGS_BATCH_LABEL,
  ASSET_TAGS_BATCH_NO_SELECTION,
  ASSET_TAGS_BATCH_SELECT_LABEL,
  ASSET_TAGS_BATCH_TAG_MISSING,
  ASSET_TAGS_BATCH_TAG_REQUIRED,
  ASSET_TAGS_BATCH_TOO_MANY,
  ASSET_TAGS_CURRENT_LABEL,
  ASSET_TAGS_FILTER_EMPTY,
  ASSET_TAGS_FILTER_LABEL,
  ASSET_TAGS_MUTATION_ASSET_MISSING,
  ASSET_TAGS_MUTATION_UNSUPPORTED,
  ASSET_TAGS_NONE_LABEL,
  ASSET_TAGS_SECTION_TITLE,
  ASSET_TAGS_SINGLE_HINT,
  ASSET_TAGS_UPDATED_LABEL,
  ASSET_TEXT_ASSET_CREATE_LABEL,
  ASSET_TEXT_ASSET_CREATED_LABEL,
  ASSET_TEXT_ASSET_EMPTY,
  ASSET_TEXT_ASSET_HINT,
  ASSET_TEXT_ASSET_PLACEHOLDER,
  ASSET_TEXT_ASSET_SECTION_TITLE,
  MAX_ASSET_TAG_ASSIGNMENTS_PER_BATCH,
  MISSING_LOCATE_FAILED,
  MISSING_LOCATE_LABEL,
  MISSING_MERGE_FAILED,
  MISSING_MERGE_LABEL,
  MISSING_REMOVE_FAILED,
  MISSING_REMOVE_LABEL,
  isMissingAssetRecord,
  missingCandidateFoundLabel,
  missingMergeWithPathLabel,
  type AssetReconcileResult,
  type AssetSurfaceRecord,
} from "./assetSurfaceConstants";
import { AssetSurfaceApiError, type AssetSurfaceClientLike } from "./assetSurfaceApi";

const SECTION_CLASS = "flex flex-col gap-2 rounded-sm border border-border p-3";
const FIELD_CLASS = "h-7 rounded-sm border border-border bg-background px-2 text-xs";
const LABEL_CLASS = "text-xs font-medium text-foreground";

/** 一行状态（`running` 之外都就地上屏；失败带 `role="alert"`）。 */
type RunState<T> =
  | { kind: "idle" }
  | { kind: "running" }
  | { kind: "done"; value: T }
  | { kind: "error"; message: string };

const errorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : String(error);

/** 后端「标签不存在」的域内码：`src/canvas/asset_tags.py` 的 `_find_registry_tag`
 *  抛 `CanvasTagNotFoundError`，路由把它映射成 404 `CANVAS_TAG_NOT_FOUND`。 */
const CANVAS_TAG_NOT_FOUND_CODE = "CANVAS_TAG_NOT_FOUND";

/** 后端「资产不存在」的域内码（资产行已被删／id 已失效，404 `ASSET_NOT_FOUND`）。 */
const ASSET_NOT_FOUND_CODE = "ASSET_NOT_FOUND";

/** 这几句服务端原句都会把**内部 id** 带出来：`Unknown tag id: <id>`（覆写路由的
 *  `update_asset_tags_batch` 那一格）、`Canvas tag not found: <id>`（突变路由的
 *  `CanvasTagNotFoundError`）与 `Asset not found: <assetId>`——都只该进日志，不该上屏。 */
const INTERNAL_TAG_ID_ERROR_PATTERN = /Unknown tag id|Canvas tag not found/;
const INTERNAL_ASSET_ID_ERROR_PATTERN = /Asset not found/;

/** 贴标（**单行 toggle 与批量贴标两个入口共用**）的失败文案：**标签不存在**／
 *  **资产不存在**两格换成可读中文；其余失败仍上屏服务端原句（本面板其余各节同一条口径：
 *  失败不静默、就地上屏）。两个入口共用一条映射，避免单行那条漏掉同一类原句。 */
function tagMutationErrorMessage(error: unknown): string {
  if (error instanceof AssetSurfaceApiError) {
    if (error.code === CANVAS_TAG_NOT_FOUND_CODE) return ASSET_TAGS_BATCH_TAG_MISSING;
    if (error.code === ASSET_NOT_FOUND_CODE) return ASSET_TAGS_MUTATION_ASSET_MISSING;
  }
  if (error instanceof Error) {
    if (INTERNAL_TAG_ID_ERROR_PATTERN.test(error.message)) return ASSET_TAGS_BATCH_TAG_MISSING;
    if (INTERNAL_ASSET_ID_ERROR_PATTERN.test(error.message)) {
      return ASSET_TAGS_MUTATION_ASSET_MISSING;
    }
  }
  return errorMessage(error);
}

/** 资产行的标签格 —— **带文字名**，不是只有数字。
 *
 * 这一列是 P-164 为"找标"补的：彩色标签给
 * 色点胶囊 + 名字，关键词给空心环 + 名字（与筛选弹层同一套 marker）。
 * 宽表里只保证**看得见名字**：色点胶囊最多一条（资产本来就最多一条彩色），
 * 关键词名单整串进 `title`，眼见的是一行截断文本。 */
function AssetRowTagNames({
  tagIds,
  registry,
}: {
  tagIds: readonly string[] | undefined;
  registry: CanvasTagRegistry;
}) {
  const tags = resolveTagIds(tagIds, registry);
  if (tags.length === 0) {
    return <span className="text-muted-foreground">{ASSET_TAGS_NONE_LABEL}</span>;
  }
  const colorTag = tags.find(isCanvasColorTag);
  const keywordTags = tags.filter(isCanvasKeywordTag);
  return (
    <span
      className="flex min-w-0 items-center justify-end gap-1"
      title={tags.map((tag) => resolveTagName(tag)).join("、")}
    >
      {colorTag ? (
        <span
          className="inline-flex max-w-[110px] flex-none items-center gap-1 truncate rounded-full px-1.5 text-[10px] leading-4 text-accent-foreground"
          style={{ backgroundColor: getCanvasTagPresentationColor(colorTag.color) }}
          data-action-ui-id="asset-surface-row-color-tag"
        >
          {resolveTagName(colorTag)}
        </span>
      ) : null}
      {keywordTags.length > 0 ? (
        <span className="min-w-0 truncate text-muted-foreground">
          {keywordTags.map((tag) => resolveTagName(tag)).join("、")}
        </span>
      ) : null}
    </span>
  );
}

/** 筛选弹层的一组（画布标签 / 关键词）。 */
function TagFilterGroup({
  label,
  tags,
  selectedIds,
  onToggle,
}: {
  label: string;
  tags: readonly CanvasTag[];
  selectedIds: readonly string[];
  onToggle(tagId: string): void;
}) {
  if (tags.length === 0) return null;
  return (
    <div>
      <div className="px-2 py-1 text-[11px] font-medium text-muted-foreground">{label}</div>
      {tags.map((tag) => {
        const checked = selectedIds.includes(tag.id);
        return (
          <DropdownMenuCheckboxItem
            key={tag.id}
            data-testid="asset-surface-tag-filter-item"
            data-tag-id={tag.id}
            checked={checked}
            // 多选：不因一次选择就收起弹层（同一个用法）。
            onSelect={(event) => {
              event.preventDefault();
              onToggle(tag.id);
            }}
            className={checked ? "text-foreground" : undefined}
          >
            {isCanvasColorTag(tag) ? (
              <span
                className="size-2.5 flex-none rounded-full"
                aria-hidden="true"
                style={{ backgroundColor: getCanvasTagPresentationColor(tag.color) }}
              />
            ) : (
              <span
                className="size-2.5 flex-none rounded-full border border-muted-foreground"
                aria-hidden="true"
                data-canvas-keyword-mark=""
              />
            )}
            <span className="min-w-0 flex-1 truncate">{resolveTagName(tag)}</span>
          </DropdownMenuCheckboxItem>
        );
      })}
    </div>
  );
}

const formatSize = (size: number | null | undefined): string =>
  typeof size === "number" && Number.isFinite(size) ? `${size} B` : "";

/** P-140：单值路径输入的写回——只在运行环境给了绝对路径时改值（见 `PathPickButton` 头注）。 */
function applyPickedPath(
  selection: PathPickSelection,
  apply: (value: string) => void,
): void {
  const [picked] = selection.paths;
  if (picked !== undefined) apply(picked);
}

export interface AssetSurfacePanelProps {
  client: AssetSurfaceClientLike;
  /** 名册读取口（P-164）：资产面板不在画布那棵子树里，共享快照可能还没人灌过。
   *  缺省不拉（测试/独立挂载时用种子名册），生产由 `AssetsPage` 注入。 */
  tagRegistryClient?: CanvasTagsClientLike;
}

export function AssetSurfacePanel({ client, tagRegistryClient }: AssetSurfacePanelProps) {
  const registry = useTagRegistrySnapshot();

  const [rows, setRows] = useState<AssetSurfaceRecord[]>([]);
  const [listState, setListState] = useState<RunState<number>>({ kind: "idle" });
  const [pathFilter, setPathFilter] = useState("");
  const [folderFilter, setFolderFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [checkedIds, setCheckedIds] = useState<readonly string[]>([]);
  const [detail, setDetail] = useState<AssetSurfaceRecord | null>(null);
  const [patchText, setPatchText] = useState("");
  const [patchState, setPatchState] = useState<RunState<Record<string, unknown>>>({ kind: "idle" });
  const [tagState, setTagState] = useState<RunState<string[]>>({ kind: "idle" });
  const [batchTagId, setBatchTagId] = useState("");
  const [batchState, setBatchState] = useState<RunState<number>>({ kind: "idle" });
  /** 找标：多选标签筛选（`tagFilters`，OR 语义）。 */
  const [tagFilterIds, setTagFilterIds] = useState<readonly string[]>([]);
  const [newPath, setNewPath] = useState("");
  const [missingState, setMissingState] = useState<RunState<string>>({ kind: "idle" });
  const [reconcileState, setReconcileState] = useState<RunState<AssetReconcileResult>>({
    kind: "idle",
  });
  const [textContent, setTextContent] = useState("");
  const [textState, setTextState] = useState<RunState<string>>({ kind: "idle" });

  const selectedRow = useMemo(
    () => rows.find((row) => row.id === selectedId) ?? null,
    [rows, selectedId],
  );

  const loadList = useCallback(
    async (query: { path?: string } = {}) => {
      setListState({ kind: "running" });
      try {
        const assets = await client.listAssets(
          query.path !== undefined && query.path !== "" ? { path: query.path } : undefined,
        );
        setRows(assets);
        setListState({ kind: "done", value: assets.length });
      } catch (error) {
        setListState({ kind: "error", message: errorMessage(error) });
      }
    },
    [client],
  );

  useEffect(() => {
    void loadList();
  }, [loadList]);

  // 名册：画布那棵树会灌（`CanvasToolDock`），资产页是另一条路由，可能一次都没灌过。
  // 失败不挡资产表（筛选/贴标降级成种子名册），但必须留痕（底线 #7）。
  useEffect(() => {
    if (!tagRegistryClient) return;
    let alive = true;
    void (async () => {
      try {
        const next = await tagRegistryClient.getTagRegistry();
        if (alive) publishTagRegistry(next);
      } catch (error) {
        console.error("[assets] 读取标签名册失败:", error);
      }
    })();
    return () => {
      alive = false;
    };
  }, [tagRegistryClient]);

  // 名册变了（删了关键词）→ 失效的筛选/批量选择要收掉，否则筛选会永远筛出空表、
  // 批量入口会拿一个不存在的 id 去打后端（`Unknown tag id` 400 正是要避免的那一格）。
  // 保留已知的标签筛选（`retainKnownTagFilters`）。
  useEffect(() => {
    const known = new Set(registry.tags.map((tag) => tag.id));
    setTagFilterIds((current) =>
      current.every((id) => known.has(id)) ? current : current.filter((id) => known.has(id)),
    );
    setBatchTagId((current) => (current !== "" && !known.has(current) ? "" : current));
  }, [registry.tags]);

  /** 选中一行：拉一次**带 metadata** 的单查（那一次才有原始 metadata 那一格）。 */
  const selectRow = useCallback(
    (row: AssetSurfaceRecord) => {
      setSelectedId(row.id);
      setDetail(row);
      setPatchState({ kind: "idle" });
      setTagState({ kind: "idle" });
      setMissingState({ kind: "idle" });
      setNewPath("");
      void (async () => {
        try {
          const found = await client.listAssets({ path: row.path, includeMetadata: true });
          const hit = found.find((candidate) => candidate.id === row.id) ?? found[0];
          if (hit) setDetail(hit);
        } catch (error) {
          // 详情读失败不挡主表：状态行上给出原句（不静默）。
          setListState({ kind: "error", message: errorMessage(error) });
        }
      })();
    },
    [client],
  );

  const applyPatch = useCallback(async () => {
    if (!selectedRow) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(patchText);
    } catch {
      setPatchState({ kind: "error", message: ASSET_METADATA_INVALID_JSON });
      return;
    }
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
      setPatchState({ kind: "error", message: ASSET_METADATA_NOT_OBJECT_PATCH });
      return;
    }
    setPatchState({ kind: "running" });
    try {
      const result = await client.updateAssetMetadata(
        selectedRow.id,
        parsed as Record<string, unknown>,
      );
      setDetail((current) => (current ? { ...current, metadata: result.metadata } : current));
      setRows((current) =>
        current.map((row) =>
          row.id === selectedRow.id ? { ...row, metadata: result.metadata } : row,
        ),
      );
      setPatchState({ kind: "done", value: result.metadata });
    } catch (error) {
      setPatchState({ kind: "error", message: errorMessage(error) });
    }
  }, [client, patchText, selectedRow]);

  /** 把写回执里的 `updatedAssets` 灌回行与详情（两处都喂，少一处就有一半是旧的）。 */
  const applyTagUpdates = useCallback(
    (updatedAssets: readonly { id: string; tagIds: string[] }[]) => {
      const byId = new Map(updatedAssets.map((entry) => [entry.id, entry.tagIds]));
      setRows((all) =>
        all.map((row) => (byId.has(row.id) ? { ...row, tagIds: byId.get(row.id) ?? [] } : row)),
      );
      setDetail((row) => {
        if (!row) return row;
        const updated = byId.get(row.id);
        return updated ? { ...row, tagIds: updated } : row;
      });
    },
    [],
  );

  /**
   * 单行标签 toggle。
   *
   * P-164：优先走**批量突变**路由（`{assetIds, tagId, operation}`）——彩色 `assign`
   * 由后端做"新色置首、旧色全摘"，前端不自己拼整份 `tagIds`。旧注入替身没有这一格时
   * 才回退到覆写路由（只为夹具兼容；生产客户端一定有）。
   */
  const toggleTag = useCallback(
    async (tagId: string) => {
      if (!selectedRow) return;
      const current = detail?.tagIds ?? selectedRow.tagIds ?? [];
      const operation = current.includes(tagId) ? "remove" : "assign";
      setTagState({ kind: "running" });
      try {
        if (client.mutateAssetTags) {
          const result = await client.mutateAssetTags({
            assetIds: [selectedRow.id],
            tagId,
            operation,
          });
          applyTagUpdates(result.updatedAssets);
          const written = result.updatedAssets.find((entry) => entry.id === selectedRow.id);
          setTagState({ kind: "done", value: written?.tagIds ?? [] });
        } else {
          // 夹具兼容分支：没有突变方法的旧替身走覆写。**彩色 assign 也要替换**
          //（后端 `mutate_canvas_asset_tag_ids` 的语义），别在这里造出两条彩色。
          const picked = registry.tags.find((tag) => tag.id === tagId);
          const withoutColor =
            picked && isCanvasColorTag(picked)
              ? current.filter((id) => {
                  const existing = registry.tags.find((tag) => tag.id === id);
                  return existing === undefined || !isCanvasColorTag(existing);
                })
              : current;
          const next =
            operation === "remove"
              ? current.filter((id) => id !== tagId)
              : [...withoutColor.filter((id) => id !== tagId), tagId];
          const result = await client.updateAssetTags(selectedRow.id, next);
          setDetail((row) => (row ? { ...row, tagIds: result.tagIds } : row));
          setRows((all) =>
            all.map((row) =>
              row.id === selectedRow.id ? { ...row, tagIds: result.tagIds } : row,
            ),
          );
          setTagState({ kind: "done", value: result.tagIds });
        }
      } catch (error) {
        // 单行 toggle 与批量贴标走同一条映射；服务端原句（带内部 id）只进日志。
        console.error("[assets] 单行贴标失败:", error);
        setTagState({ kind: "error", message: tagMutationErrorMessage(error) });
      }
    },
    [applyTagUpdates, client, detail, registry.tags, selectedRow],
  );

  /** 批量贴标：从**名册**选一条标签，发 `{assetIds, tagId, operation:"assign"}`。
   *  不再有"原始 tagIds 输入框"——那条会把任意字符串打到后端，`Unknown tag id` 400
   *  是防呆，不是正常 UI 该走出来的错。 */
  const applyBatchTags = useCallback(async () => {
    if (checkedIds.length === 0) {
      setBatchState({ kind: "error", message: ASSET_TAGS_BATCH_NO_SELECTION });
      return;
    }
    if (checkedIds.length > MAX_ASSET_TAG_ASSIGNMENTS_PER_BATCH) {
      setBatchState({ kind: "error", message: ASSET_TAGS_BATCH_TOO_MANY });
      return;
    }
    if (batchTagId.trim() === "") {
      setBatchState({ kind: "error", message: ASSET_TAGS_BATCH_TAG_REQUIRED });
      return;
    }
    if (!client.mutateAssetTags) {
      setBatchState({ kind: "error", message: ASSET_TAGS_MUTATION_UNSUPPORTED });
      return;
    }
    setBatchState({ kind: "running" });
    try {
      const result = await client.mutateAssetTags({
        assetIds: [...checkedIds],
        tagId: batchTagId,
        operation: "assign",
      });
      applyTagUpdates(result.updatedAssets);
      setBatchState({ kind: "done", value: result.updatedAssets.length });
    } catch (error) {
      // P-164 缺口：竞态删标/删资产后服务端原句（带内部 id）会直出给用户；原句只进日志。
      console.error("[assets] 批量贴标失败:", error);
      setBatchState({ kind: "error", message: tagMutationErrorMessage(error) });
    }
  }, [applyTagUpdates, batchTagId, checkedIds, client]);

  const runMissingAction = useCallback(
    async (action: () => Promise<unknown>, failureLabel: string) => {
      setMissingState({ kind: "running" });
      try {
        await action();
        setMissingState({ kind: "done", value: "" });
        await loadList(pathFilter ? { path: pathFilter } : {});
      } catch (error) {
        // 失败语＝「失败语 + ': ' + 服务端原句」。
        setMissingState({ kind: "error", message: `${failureLabel}: ${errorMessage(error)}` });
      }
    },
    [loadList, pathFilter],
  );

  const runReconcile = useCallback(async () => {
    setReconcileState({ kind: "running" });
    try {
      const result = await client.triggerReconcile();
      setReconcileState({ kind: "done", value: result });
    } catch (error) {
      setReconcileState({ kind: "error", message: errorMessage(error) });
    }
  }, [client]);

  const createTextAsset = useCallback(async () => {
    if (textContent.trim() === "") {
      setTextState({ kind: "error", message: ASSET_TEXT_ASSET_EMPTY });
      return;
    }
    setTextState({ kind: "running" });
    try {
      const result = await client.createTextAsset(textContent);
      setTextState({ kind: "done", value: result.path });
    } catch (error) {
      setTextState({ kind: "error", message: errorMessage(error) });
    }
  }, [client, textContent]);

  const detailTagIds = detail?.tagIds ?? [];
  const selectedMissing = detail !== null && isMissingAssetRecord(detail);

  // ── 找标：多选标签筛选（OR；`matchesTagFilter` ＝ `tagFilters.some(...)`）。
  // 筛选在**已加载的行**上做，不再发请求。 ──
  const activeTagFilterSet = useMemo(() => new Set(tagFilterIds), [tagFilterIds]);
  const displayRows = useMemo(
    () =>
      tagFilterIds.length === 0
        ? rows
        : rows.filter((row) => (row.tagIds ?? []).some((id) => activeTagFilterSet.has(id))),
    [activeTagFilterSet, rows, tagFilterIds.length],
  );
  const colorTags = useMemo(() => registry.tags.filter(isCanvasColorTag), [registry.tags]);
  const keywordTags = useMemo(() => registry.tags.filter(isCanvasKeywordTag), [registry.tags]);
  const toggleTagFilter = useCallback((tagId: string): void => {
    setTagFilterIds((current) =>
      current.includes(tagId) ? current.filter((id) => id !== tagId) : [...current, tagId],
    );
  }, []);

  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4"
      data-testid="asset-surface-panel"
      data-action-ui-id="asset-surface.panel"
    >
      <div className="flex flex-col gap-1">
        <div className="text-sm font-medium">{ASSET_SURFACE_PANEL_TITLE}</div>
        <div className="text-xs text-muted-foreground">{ASSET_SURFACE_PANEL_SUBTITLE}</div>
      </div>

      {/* ── 资产表 ── */}
      <section className={SECTION_CLASS}>
        <span className={LABEL_CLASS}>{ASSET_LIST_SECTION_TITLE}</span>
        {/* 找标入口：文字标签筛选弹层（色点/关键词环 + 名字 + 勾选）。
            触发器文案（`assetFilter.tagSection`）：无筛选＝「标签」，有＝「标签 · N」。 */}
        <div className="flex flex-wrap items-center gap-2">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="asset-surface-tag-filter-trigger"
              >
                <TagIcon aria-hidden="true" />
                {ASSET_TAGS_FILTER_LABEL}
                {tagFilterIds.length > 0 ? ` · ${tagFilterIds.length}` : ""}
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="w-56">
              <TagFilterGroup
                label={TAG_STRINGS.colorLabels}
                tags={colorTags}
                selectedIds={tagFilterIds}
                onToggle={toggleTagFilter}
              />
              <TagFilterGroup
                label={TAG_STRINGS.keywords}
                tags={keywordTags}
                selectedIds={tagFilterIds}
                onToggle={toggleTagFilter}
              />
              {tagFilterIds.length > 0 ? (
                <DropdownMenuItem
                  data-testid="asset-surface-tag-filter-clear"
                  onSelect={(event) => {
                    event.preventDefault();
                    setTagFilterIds([]);
                  }}
                >
                  {TAG_STRINGS.clearFilter}
                </DropdownMenuItem>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
          {tagFilterIds.length > 0 ? (
            <span className="text-xs text-muted-foreground" data-testid="asset-surface-tag-filter-count">
              {displayRows.length}
              {ASSET_LIST_COUNT_SUFFIX}
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-2">
          <input
            data-testid="asset-surface-path-filter"
            className={`${FIELD_CLASS} min-w-0 flex-1`}
            placeholder={ASSET_LIST_PATH_PLACEHOLDER}
            value={pathFilter}
            onChange={(event) => setPathFilter(event.target.value)}
          />
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-testid="asset-surface-load"
            onClick={() => void loadList(pathFilter ? { path: pathFilter } : {})}
          >
            {ASSET_LIST_LOAD_LABEL}
          </Button>
        </div>
        <div className="flex items-center gap-2">
          <input
            data-testid="asset-surface-folder-filter"
            className={`${FIELD_CLASS} min-w-0 flex-1`}
            placeholder={ASSET_LIST_FOLDER_PLACEHOLDER}
            value={folderFilter}
            onChange={(event) => setFolderFilter(event.target.value)}
          />
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-testid="asset-surface-load-folder"
            onClick={() => {
              void (async () => {
                setListState({ kind: "running" });
                try {
                  const assets = await client.listAssetsByFolder(folderFilter);
                  setRows(assets);
                  setListState({ kind: "done", value: assets.length });
                } catch (error) {
                  setListState({ kind: "error", message: errorMessage(error) });
                }
              })();
            }}
          >
            {ASSET_LIST_LOAD_FOLDER_LABEL}
          </Button>
        </div>

        {listState.kind === "running" ? (
          <div className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-list-status">
            加载中…
          </div>
        ) : null}
        {listState.kind === "error" ? (
          <div className="text-xs text-destructive" role="alert" data-testid="asset-surface-list-status">
            {listState.message}
          </div>
        ) : null}
        {listState.kind === "done" ? (
          <div className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-list-status">
            {listState.value}
            {ASSET_LIST_COUNT_SUFFIX}
          </div>
        ) : null}

        {displayRows.length === 0 ? (
          <div className="text-xs text-muted-foreground">
            {rows.length === 0 ? ASSET_LIST_EMPTY_TEXT : ASSET_TAGS_FILTER_EMPTY}
          </div>
        ) : (
          <div className="flex flex-col divide-y divide-border text-xs" data-testid="asset-surface-table">
            {displayRows.map((row) => {
              const checked = checkedIds.includes(row.id);
              return (
                <div
                  key={row.id}
                  data-testid="asset-surface-row"
                  data-asset-id={row.id}
                  aria-selected={row.id === selectedId}
                  // `flex-wrap` + basis：窄窗（520）下标签格换到第二行，不把名字/标签
                  // 挤成 0 宽（真机 520 实拍：修前标签格被裁到看不见）。
                  className={`flex cursor-pointer flex-wrap items-center gap-2 px-1 py-1 ${
                    row.id === selectedId ? "bg-secondary text-secondary-foreground" : ""
                  }`}
                  onClick={() => selectRow(row)}
                >
                  <input
                    type="checkbox"
                    data-testid="asset-surface-row-check"
                    aria-label={`选择 ${row.name ?? row.path}`}
                    checked={checked}
                    onClick={(event) => event.stopPropagation()}
                    onChange={() =>
                      setCheckedIds((current) =>
                        current.includes(row.id)
                          ? current.filter((id) => id !== row.id)
                          : [...current, row.id],
                      )
                    }
                  />
                  <span className="min-w-0 flex-1 basis-[120px] truncate">{row.name ?? row.path}</span>
                  <span className="min-w-0 flex-[2] basis-[160px] truncate text-muted-foreground">
                    {row.path}
                  </span>
                  <span className="flex-none text-muted-foreground">{row.type ?? ""}</span>
                  <span className="w-16 flex-none text-right text-muted-foreground">
                    {formatSize(row.fileSize)}
                  </span>
                  {/* P-164：这一格之前只画数字；现在画**标签名**（色点胶囊 + 关键词名）。
                      窄窗时整格换行（`basis` + 行的 `flex-wrap`），名字不许被裁成 0 宽。 */}
                  <span
                    className="min-w-0 flex-1 basis-[160px] text-right"
                    data-testid="asset-surface-row-tags"
                  >
                    <AssetRowTagNames tagIds={row.tagIds} registry={registry} />
                  </span>
                  {isMissingAssetRecord(row) ? (
                    <span className="flex-none text-destructive">{ASSET_LIST_MISSING_BADGE}</span>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* ── 元数据（写口宿主不在这面）── */}
      <section className={SECTION_CLASS}>
        <span className={LABEL_CLASS}>{ASSET_METADATA_SECTION_TITLE}</span>
        {detail === null ? (
          <div className="text-xs text-muted-foreground">{ASSET_METADATA_EMPTY_TEXT}</div>
        ) : (
          <>
            <div className="flex flex-col gap-0.5 text-xs">
              <span>
                {detail.name ?? ""} <span className="text-muted-foreground">{detail.path}</span>
              </span>
              <span className="text-muted-foreground">
                {[detail.type ?? "", formatSize(detail.fileSize), detail.time ?? ""]
                  .filter((part) => part !== "")
                  .join(" · ")}
              </span>
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
              {Object.entries(detail.metadata ?? {}).map(([key, value]) => (
                <div key={key} className="col-span-2 grid grid-cols-[auto_1fr] gap-x-3" data-testid="asset-surface-metadata-row">
                  <dt className="text-muted-foreground">{key}</dt>
                  <dd className="min-w-0 truncate" title={typeof value === "string" ? value : JSON.stringify(value)}>
                    {typeof value === "string" ? value : JSON.stringify(value)}
                  </dd>
                </div>
              ))}
            </dl>
            <textarea
              data-testid="asset-surface-metadata-patch"
              className="min-h-16 rounded-sm border border-border bg-background px-2 py-1 font-mono text-xs"
              placeholder={ASSET_METADATA_PATCH_PLACEHOLDER}
              value={patchText}
              onChange={(event) => setPatchText(event.target.value)}
            />
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="asset-surface-metadata-apply"
                onClick={() => void applyPatch()}
              >
                {ASSET_METADATA_APPLY_LABEL}
              </Button>
              {patchState.kind === "done" ? (
                <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground" role="status" data-testid="asset-surface-metadata-status">
                  {ASSET_METADATA_APPLIED_LABEL}：{JSON.stringify(patchState.value)}
                </span>
              ) : null}
              {patchState.kind === "running" ? (
                <span className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-metadata-status">
                  …
                </span>
              ) : null}
              {patchState.kind === "error" ? (
                <span className="min-w-0 flex-1 truncate text-xs text-destructive" role="alert" data-testid="asset-surface-metadata-status">
                  {patchState.message}
                </span>
              ) : null}
            </div>
          </>
        )}
      </section>

      {/* ── 资源标签（按后端"喂得动两个下游"的形状接上）── */}
      <section className={SECTION_CLASS}>
        <span className={LABEL_CLASS}>{ASSET_TAGS_SECTION_TITLE}</span>
        <span className="text-xs text-muted-foreground">{ASSET_TAGS_SINGLE_HINT}</span>
        {detail === null ? (
          <div className="text-xs text-muted-foreground">{ASSET_METADATA_EMPTY_TEXT}</div>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-1">
              {registry.tags.map((tag) => {
                const applied = detailTagIds.includes(tag.id);
                return (
                  <button
                    key={tag.id}
                    type="button"
                    data-testid="asset-surface-tag-chip"
                    data-tag-id={tag.id}
                    aria-pressed={applied}
                    className={`inline-flex cursor-pointer items-center gap-1.5 rounded-sm border px-1.5 py-0.5 text-xs ${
                      applied ? "border-accent bg-secondary text-accent-ink" : "border-border text-foreground"
                    }`}
                    onClick={() => void toggleTag(tag.id)}
                  >
                    <span
                      className="size-2 flex-none rounded-full"
                      aria-hidden="true"
                      style={{ backgroundColor: getCanvasTagPresentationColor(tag.color) }}
                    />
                    {resolveTagName(tag)}
                  </button>
                );
              })}
            </div>
            <div className="text-xs text-muted-foreground">
              {ASSET_TAGS_CURRENT_LABEL}：
              {detailTagIds.length > 0
                ? resolveTagIds(detailTagIds, registry)
                    .map((tag) => resolveTagName(tag))
                    .join("、")
                : ASSET_TAGS_NONE_LABEL}
            </div>
            {tagState.kind === "done" ? (
              <div className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-tags-status">
                {ASSET_TAGS_UPDATED_LABEL}：{tagState.value.join(", ")}
              </div>
            ) : null}
            {tagState.kind === "running" ? (
              <div className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-tags-status">
                …
              </div>
            ) : null}
            {tagState.kind === "error" ? (
              <div className="text-xs text-destructive" role="alert" data-testid="asset-surface-tags-status">
                {tagState.message}
              </div>
            ) : null}
          </>
        )}

        <div className="flex items-center gap-2">
          {/* 从名册选一条标签——不再暴露原始 `tagIds` 输入框（P-164）。 */}
          <NativeSelect
            size="sm"
            className="h-7 min-w-0 flex-1 text-xs"
            data-testid="asset-surface-batch-tag-select"
            aria-label={ASSET_TAGS_BATCH_SELECT_LABEL}
            value={batchTagId}
            onChange={(event) => setBatchTagId(event.target.value)}
          >
            <NativeSelectOption value="">{ASSET_TAGS_BATCH_SELECT_LABEL}</NativeSelectOption>
            {colorTags.length > 0 ? (
              <NativeSelectOptGroup label={TAG_STRINGS.colorLabels}>
                {colorTags.map((tag) => (
                  <NativeSelectOption key={tag.id} value={tag.id}>
                    {resolveTagName(tag)}
                  </NativeSelectOption>
                ))}
              </NativeSelectOptGroup>
            ) : null}
            {keywordTags.length > 0 ? (
              <NativeSelectOptGroup label={TAG_STRINGS.keywords}>
                {keywordTags.map((tag) => (
                  <NativeSelectOption key={tag.id} value={tag.id}>
                    {resolveTagName(tag)}
                  </NativeSelectOption>
                ))}
              </NativeSelectOptGroup>
            ) : null}
          </NativeSelect>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-testid="asset-surface-batch-apply"
            title={ASSET_TAGS_BATCH_LABEL}
            onClick={() => void applyBatchTags()}
          >
            {ASSET_TAGS_BATCH_APPLY_LABEL}
          </Button>
        </div>
        {batchState.kind === "done" ? (
          <div className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-batch-status">
            {ASSET_TAGS_UPDATED_LABEL}：{batchState.value}
          </div>
        ) : null}
        {batchState.kind === "running" ? (
          <div className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-batch-status">
            …
          </div>
        ) : null}
        {batchState.kind === "error" ? (
          <div className="text-xs text-destructive" role="alert" data-testid="asset-surface-batch-status">
            {batchState.message}
          </div>
        ) : null}
      </section>

      {/* ── 缺件（埋点按原值迁移）── */}
      {selectedMissing && detail !== null ? (
        <section className={SECTION_CLASS} data-testid="asset-surface-missing">
          <span className={LABEL_CLASS}>{ASSET_MISSING_SECTION_TITLE}</span>
          {detail.candidate ? (
            <div className="text-xs text-muted-foreground" title={detail.candidate.path} data-testid="asset-surface-missing-candidate">
              {missingCandidateFoundLabel(detail.candidate.path)}
            </div>
          ) : null}
          <div className="flex flex-wrap items-center gap-2">
            {detail.candidate ? (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-action-ui-id="missing-merge"
                data-testid="asset-surface-missing-merge"
                title={missingMergeWithPathLabel(detail.candidate.path)}
                onClick={() =>
                  void runMissingAction(
                    () => client.mergeCandidate(detail.id, detail.candidate!.asset_id),
                    MISSING_MERGE_FAILED,
                  )
                }
              >
                {MISSING_MERGE_LABEL}
              </Button>
            ) : (
              <>
                <input
                  data-testid="asset-surface-missing-new-path"
                  className={`${FIELD_CLASS} min-w-0 flex-1`}
                  placeholder={ASSET_MISSING_NEW_PATH_PLACEHOLDER}
                  value={newPath}
                  onChange={(event) => setNewPath(event.target.value)}
                />
                <PathPickButton
                  kind="file"
                  testId="asset-surface-missing-new-path-pick"
                  disabled={missingState.kind === "running"}
                  onPicked={(selection) => applyPickedPath(selection, setNewPath)}
                />
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-action-ui-id="missing-locate"
                  data-testid="asset-surface-missing-locate"
                  title={MISSING_LOCATE_LABEL}
                  onClick={() => {
                    if (newPath.trim() === "") {
                      setMissingState({ kind: "error", message: ASSET_MISSING_NEW_PATH_REQUIRED });
                      return;
                    }
                    void runMissingAction(
                      () => client.locateMissing(detail.id, newPath),
                      // 失败语用 `missing.locateFailed`「定位失败」
                      // ——**不是**按钮标签「手动定位」（k1 更正：三钮里只有这一支的
                      // 失败语曾被写成按钮文案）。
                      MISSING_LOCATE_FAILED,
                    );
                  }}
                >
                  {MISSING_LOCATE_LABEL}
                </Button>
              </>
            )}
            <Button
              type="button"
              variant="destructive"
              size="sm"
              data-action-ui-id="missing-remove"
              data-testid="asset-surface-missing-remove"
              onClick={() =>
                void runMissingAction(() => client.removeMissing(detail.id), MISSING_REMOVE_FAILED)
              }
            >
              {MISSING_REMOVE_LABEL}
            </Button>
          </div>
          {missingState.kind === "running" ? (
            <div className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-missing-status">
              …
            </div>
          ) : null}
          {missingState.kind === "done" ? (
            <div className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-missing-status">
              ok
            </div>
          ) : null}
          {missingState.kind === "error" ? (
            <div className="text-xs text-destructive" role="alert" data-testid="asset-surface-missing-status">
              {missingState.message}
            </div>
          ) : null}
        </section>
      ) : null}

      {/* ── 对账（本仓加法）── */}
      <section className={SECTION_CLASS}>
        <span className={LABEL_CLASS}>{ASSET_RECONCILE_SECTION_TITLE}</span>
        <span className="text-xs text-muted-foreground">{ASSET_RECONCILE_HINT}</span>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-testid="asset-surface-reconcile"
            disabled={reconcileState.kind === "running"}
            onClick={() => void runReconcile()}
          >
            {reconcileState.kind === "running"
              ? ASSET_RECONCILE_RUNNING_LABEL
              : ASSET_RECONCILE_ACTION_LABEL}
          </Button>
        </div>
        {reconcileState.kind === "done" ? (
          <div className="flex flex-col gap-0.5 text-xs" role="status" data-testid="asset-surface-reconcile-result">
            <span>
              {ASSET_RECONCILE_STATUS_LABELS[reconcileState.value.status ?? ""] ?? ""}（
              {reconcileState.value.status ?? "?"}）
            </span>
            <span className="break-all font-mono text-muted-foreground">
              {JSON.stringify(reconcileState.value)}
            </span>
          </div>
        ) : null}
        {reconcileState.kind === "error" ? (
          <div className="text-xs text-destructive" role="alert" data-testid="asset-surface-reconcile-result">
            {reconcileState.message}
          </div>
        ) : null}
      </section>

      {/* ── 新建文本资产（本仓加法）── */}
      <section className={SECTION_CLASS}>
        <span className={LABEL_CLASS}>{ASSET_TEXT_ASSET_SECTION_TITLE}</span>
        <span className="text-xs text-muted-foreground">{ASSET_TEXT_ASSET_HINT}</span>
        <textarea
          data-testid="asset-surface-text-content"
          className="min-h-16 rounded-sm border border-border bg-background px-2 py-1 text-xs"
          placeholder={ASSET_TEXT_ASSET_PLACEHOLDER}
          value={textContent}
          onChange={(event) => setTextContent(event.target.value)}
        />
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-testid="asset-surface-text-create"
            onClick={() => void createTextAsset()}
          >
            {ASSET_TEXT_ASSET_CREATE_LABEL}
          </Button>
          {textState.kind === "done" ? (
            <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground" role="status" data-testid="asset-surface-text-status">
              {ASSET_TEXT_ASSET_CREATED_LABEL}：{textState.value}
            </span>
          ) : null}
          {textState.kind === "running" ? (
            <span className="text-xs text-muted-foreground" role="status" data-testid="asset-surface-text-status">
              …
            </span>
          ) : null}
          {textState.kind === "error" ? (
            <span className="min-w-0 flex-1 truncate text-xs text-destructive" role="alert" data-testid="asset-surface-text-status">
              {textState.message}
            </span>
          ) : null}
        </div>
      </section>
    </div>
  );
}
