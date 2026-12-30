/** F 资产中心 · 库管理面（第一半）—— 工具栏 ＋ 页状态机 ＋ 卡片/列表行 ＋ 批量条。
 *
 * | 本文件 | 职责 |
 * |---|---|
 * | 工具栏（标题/副标题/创建/导入/筛选/检索/排序/视图） | 一面全控 |
 * | 页状态机（加载 / 载入失败 / 空库 / 筛选空 / 网格 / 列表） | 一屏六态 |
 * | 本地重排与空态判据 | 本文件内的排序/空态判据 |
 * | 卡片 / 列表行 | `EntityCard`／`EntityListRow` |
 * | 批量条（已选 N / 取消 / 导出 / 删除） | `asset-center-batch-action-bar` |
 * | 空态 | `EntityEmptyState` |
 *
 * ## 三处**有意的口径差**（都写进说明第 4 栏，不藏着）
 *
 * 1. **入口形态**：本仓没有路由层（`App.tsx` 是一个画布壳），所以本文件是**一个浮层面板**——
 *    现在由 `shell/pages/AssetsPage.tsx` 直接挂（「素材库」页的「主体库」页签，
 *    `ASSETS_PAGE_TABS` 第一行）。之前开它的顶栏钮 `AssetCenterEntry` **已撤出顶栏**
 *    ——那件全仓只剩自己的用例；本次已连同用例删除。同形（钮＋Dialog 浮层、自持客户端）
 *    的现役既有做法＝`luts/LutLibraryEntry.tsx`（挂在画布里）。
 *    面板内的**结构与锚点**照同一屏的约定。
 * 2. **附件 / 封面 / 建议 / 物化**：四块在第二半（`EntityMaterials.tsx`）落地——附件编辑器与
 *    「加入创作页」（`MaterializeDialog`）挂在编辑对话框里，建议面板挂工具栏下，卡片/列表行的
 *    「落画布」钮走 `POST entities/:eid/drop-to-canvas`。**卡片面不画附件预览**、
 *    **新建对话框不设拖入文件区**（`AttachmentUploadZone` 不在本仓）。
 * 3. **排序控件**：本仓 `ui/dropdown-menu` 只裁了 Root/Trigger/Content/Item 四件，
 *    故用两个 `DropdownMenuItem` ＋ 选中标记——**可见行为（选一个档）一致**，
 *    菜单语义档位略简。
 *
 * ## 配色记录（「活跃态收口」，两处）
 *
 * 1. **类型筛选 chip 的选中态**：由 `bg-secondary` 改
 *    `bg-ink-block text-ink-block-foreground`（＋两条 hover 守卫，见第 2 条的 Why）。
 *    依据＝**第五节 明文**（设计规范 MASTER 明确点名「面板内『当前位置』（**过滤 Tab 选中**、
 *    列表当前项）**归墨黑管**」——本文件这排 chip 就是"过滤 Tab 选中"那四个字指的东西）＋ 第 2.6 节 `:141`
 *    「面板内『当前位置』｜**归黑管**（不归橙）｜`--ink-block` 系」。
 * 2. **视图切换 grid/list 的选中态**：同上改法。依据＝**第 2.6 节 明文 `:139`**
 *    「分段控件选中｜黑块反白｜`--ink-block` / `--ink-block-foreground`」。★ 两枚必须**成对**改
 *    （只改一枚＝"一枚黑一枚灰"）。
 *    **Why 悬停守卫**：这两处是 `variant="ghost"` 的钮，ghost 档自带 `hover:bg-secondary`
 *    ＋`hover:text-foreground`（`ui/button.tsx:47`）——只写 `bg-ink-block` 的话，**鼠标一悬停
 *    活跃态就被抹回浅灰**（"当前位置"当场读不出来）。真机观测值（headless Chrome ＋ CDP，
 *    脚本 `browser_active_states.py`（取证脚本，不入本仓））记在说明的
 *    "改前 vs 改后"对照表里；改前悬停观测值核对 `rgb(242,240,240)`（＝静止值，悬停不改变观感），
 *    改后悬停仍须是**墨黑系**（判别格断言，改坏即红）。
 *    ★ **P-339 取值更正**：之前守卫写 `hover:bg-ink-block`（与静态**同值**）——
 *    视觉上悬停纹丝不动，巡检 `hoverDiff`/`activeDiff` 判「缺 hover/缺 active」。现改
 *    `hover:bg-ink-block/90`、`active:bg-ink-block/80 active:scale-[0.98]`：三档逐级不同，
 *    同时仍守住"悬停不许被 ghost 抹回浅灰"这条原意。（同形的类型筛选 chip 不在本次巡检
 *    清单里，未动其 `hover:bg-ink-block` 守卫。）
 *
 * ## 素坯
 *
 * 钮走 `ui/button`、浮层走 `ui/dialog`、下拉走 `ui/dropdown-menu`（皆既有六素坯）；
 * 文本输入是**自研 `<input>`**：`ui/` 里没有 input 素坯，而本仓的文件组是
 * `web/src/assetCenter/**`（不许往 `components/ui/` 加件）——按 A2 既有做法在模块头记录，
 * 待素坯收编。类型筛选条同理：本仓无 `ToggleGroup` 素坯，用 `ui/button` ＋ `aria-pressed`
 * （`ToggleGroupItem` 落到 DOM 上的形状）。
 */

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Library, LoaderCircle } from "lucide-react";

import {
  PreviewFallback,
  PreviewFrame,
  PreviewImage,
} from "../components/preview-slot";
import { Button } from "../components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogOverlay,
  DialogPortal,
} from "../components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";
import { cn } from "../lib/utils";
import {
  ENTITY_SORT_MODES,
  ENTITY_TYPE_FILTERS,
  ENTITY_TYPE_FILTER_ALL,
  ENTITY_SORT_DEFAULT,
  VIEW_MODE_DEFAULT,
  type AssetCenterViewMode,
  type EntitySortMode,
  type EntityType,
  type EntityTypeFilter,
} from "./assetCenterConstants";
import {
  ImportEntityConflictError,
  type AssetCenterClient,
  type ImportMode,
  type UpdateEntityInput,
} from "./assetCenterApi";
// 第二半（素材与挂接半）：附件编辑器 / 加入创作页 / agent 推荐（`EntityMaterials.tsx`）。
import {
  EntityAttachmentsEditor,
  MaterializeDialog,
  SuggestionsPanel,
  type EntityWithAttachments,
} from "./EntityMaterials";
import {
  ASSET_CENTER_TEXT,
  ENTITY_SORT_LABELS,
  ENTITY_TYPE_LABELS,
  canSubmitEntityForm,
  describeAssetCenterError,
  emptyByTypeText,
  isLibraryEmpty,
  sortEntities,
  type EntityRow,
} from "./entityLibrary";

export interface EntityLibraryPanelProps {
  /** 传输面（App 层绑网关基址；测试注入假实现）。 */
  client: AssetCenterClient;
  /** 受控类型筛选（资产页顶部的类型 chips 驱动它）。不传＝面板自持，
   *  原行为一行不变。 */
  typeFilter?: EntityTypeFilter;
  /** 受控筛选变化回调（仅与 `typeFilter` 同给时生效）。 */
  onTypeFilterChange?: (value: EntityTypeFilter) => void;
  /** 是否显示面板**自带**的类型筛选条。页级已有 chips 时传 `false`——
   *  Why：两排完全相同的按钮就是"最上面的不要这么多按钮"。 */
  showTypeFilterRow?: boolean;
}

/**
 * 批量删除确认框的文案（危险操作先确认）。
 * ★ 本部署没有 10 秒撤销缓冲 ⇒ 统一写「删除后将无法恢复」，不采用"可恢复"的措辞。
 */
const BATCH_DELETE_TEXT = {
  title: "删除所选主体？",
  description: (count: number) =>
    `${count} 个选中的主体马上会被删除；所有创作页里对它们的引用也会一起清掉，删了就不能恢复。`,
} as const;

/** 列表行与卡片共用的一份"实体摘要"读法（形状见 `assetCenterApi.AssetEntitySummary`）。
 * `primaryAttachmentKind` 是卡片预览统一时补进本地类型的第二格：
 * 后端 `row_to_entity_summary` 会给它（`asset_center/repo.py:217-233`），但本仓
 * `EntityRow` 一直没声明。P-192 收口后它不再参与出图闸（见 `EntityThumbnail`，
 * 视频已改走 `?w=` 抽帧）；仍保留在类型里，避免摘要字段在下游被静默丢掉。
 * **在册保留**：API 摘要回包仍带此字段、测试夹具按它构造，删除需连带核夹具，本批不动。 */
type Row = EntityRow & {
  coverUrl?: string;
  thumbnailUrl?: string;
  primaryAttachmentKind?: string;
};

export function EntityLibraryPanel({
  client,
  typeFilter: controlledTypeFilter,
  onTypeFilterChange,
  showTypeFilterRow = true,
}: EntityLibraryPanelProps) {
  const [internalTypeFilter, setInternalTypeFilter] = useState<EntityTypeFilter>(
    ENTITY_TYPE_FILTER_ALL,
  );
  // 受控判据只看 `typeFilter` 在不在：给了就以外部为准；没给走面板自持（原行为）。
  const isTypeFilterControlled = controlledTypeFilter !== undefined;
  const typeFilter = controlledTypeFilter ?? internalTypeFilter;
  const changeTypeFilter = useCallback(
    (value: EntityTypeFilter): void => {
      if (isTypeFilterControlled) {
        onTypeFilterChange?.(value);
        return;
      }
      setInternalTypeFilter(value);
    },
    [isTypeFilterControlled, onTypeFilterChange],
  );
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<EntitySortMode>(ENTITY_SORT_DEFAULT);
  const [viewMode, setViewMode] = useState<AssetCenterViewMode>(VIEW_MODE_DEFAULT);
  const [rows, setRows] = useState<Row[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);
  const [selectedIds, setSelectedIds] = useState<readonly string[]>([]);

  // 对话框四态：建 / 编辑 / 删 / 导入冲突。
  const [addOpen, setAddOpen] = useState(false);
  const [editId, setEditId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Row | null>(null);
  const [conflict, setConflict] = useState<{ file: File; name: string } | null>(null);
  /** 批量删除确认框是否开着（危险操作先确认再发 API）。 */
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false);
  // Why 用 ref 而不是 state：确认那一枪要挡住"同一帧内第二次点击"——state 的
  // 重渲染是异步的，第二下点击可能仍看到旧闭包，ref 是同步闸。
  const batchDeletePendingRef = useRef(false);
  /** 触发钮（取消 / Escape / 点遮罩之后要把焦点还回去；Radix 无 Trigger 时不代劳）。 */
  const batchDeleteTriggerRef = useRef<HTMLElement | null>(null);

  const [notice, setNotice] = useState<string | null>(null);
  const [noticeIsError, setNoticeIsError] = useState(false);

  const trimmedSearch = search.trim();
  const activeType = typeFilter === ENTITY_TYPE_FILTER_ALL ? undefined : typeFilter;

  // 拉列表：type 与 q **都走查询串**，sort **不走**（`listOpts` 只有这两格）。
  // Why 用 refreshToken 当依赖：建/改/删/导入之后要重新拉一次。
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    void (async () => {
      try {
        const fetched = await client.listEntities({
          type: activeType,
          q: trimmedSearch.length > 0 ? trimmedSearch : undefined,
        });
        if (cancelled) return;
        setRows(fetched);
      } catch (error) {
        if (cancelled) return;
        // 不静默（纪律 #7）：这一屏自己出错误行，不吞。
        setLoadError(describeAssetCenterError(error));
        setRows([]);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [client, activeType, trimmedSearch, refreshToken]);

  const visibleRows = useMemo(() => sortEntities(rows, sort), [rows, sort]);
  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);

  const say = useCallback((message: string, isError = false) => {
    setNotice(message);
    setNoticeIsError(isError);
  }, []);

  const reload = useCallback(() => setRefreshToken((token) => token + 1), []);

  const toggleSelect = useCallback((entityId: string) => {
    setSelectedIds((previous) =>
      previous.includes(entityId)
        ? previous.filter((id) => id !== entityId)
        : [...previous, entityId],
    );
  }, []);

  const clearSelection = useCallback(() => setSelectedIds([]), []);

  const handleExport = useCallback(
    (entityId: string) => {
      const url = client.exportEntityUrl(entityId);
      triggerDownload(url);
    },
    [client],
  );

  /**
   * 把实体**落到画布**（`POST entities/:eid/drop-to-canvas`）。
   *
   * ⚠️ 落完**画布不会自己刷新**（本仓的刷新缝只挂在画布子树里，
   * 浮层够不到）⇒ 出声叫人点画布底部中间的「画布工具」，再点「重载画布」
   * （B1 那条"建好了但看不见必须说"的同款降级）。
   */
  const handleDropToCanvas = useCallback(
    async (entityId: string, entityName: string) => {
      try {
        const result = await client.dropEntityToCanvas(entityId);
        say(
          `「${entityName}」对应的 ${result.nodeIds.length} 个节点已经放进画布。` +
            "要看到它，得先点画布底部中间的「画布工具」，再点「重载画布」——画布不会自己刷新。",
        );
        reload();
      } catch (error) {
        say(describeAssetCenterError(error), true);
      }
    },
    [client, reload, say],
  );

  const handleBatchExport = useCallback(() => {
    const url = client.exportEntitiesBatchUrl(selectedIds);
    // 空选择不发（`exportEntitiesBatchUrl` 空表回 null）。
    if (url === null) return;
    triggerDownload(url);
  }, [client, selectedIds]);

  const handleBatchDelete = useCallback(async () => {
    // 逐个删：失败**不吞**，剩下几条
    // 留在选中态里给重试（`setSelectedEntityIds(remaining)`）。
    const remaining = [...selectedIds];
    for (const entityId of selectedIds) {
      try {
        await client.deleteEntity(entityId);
        remaining.splice(remaining.indexOf(entityId), 1);
      } catch (error) {
        setSelectedIds(remaining);
        say(describeAssetCenterError(error), true);
        return;
      }
    }
    clearSelection();
    reload();
  }, [client, selectedIds, clearSelection, reload, say]);

  /** 开确认框：记下触发钮（点遮罩 / Escape / 取消之后焦点还给它）。 */
  const openBatchDelete = useCallback((trigger: HTMLElement) => {
    batchDeleteTriggerRef.current = trigger;
    setBatchDeleteOpen(true);
  }, []);

  const closeBatchDelete = useCallback(() => {
    setBatchDeleteOpen(false);
  }, []);

  // 焦点在**关闭并卸载之后**才还（Why 不同步 focus：模态 FocusScope 还挂着时会把焦点
  // 抢回对话框；等它卸载完再还才落得住）。取消 / Escape / 点遮罩都走这里。
  useEffect(() => {
    if (batchDeleteOpen) return;
    const trigger = batchDeleteTriggerRef.current;
    if (trigger === null) return;
    batchDeleteTriggerRef.current = null;
    trigger.focus();
  }, [batchDeleteOpen]);

  /**
   * 确认之后才走**原来的** `handleBatchDelete`（不复制业务逻辑，只包一层确认）。
   * 关框先于发请求：确认框收起、焦点还给触发钮；失败仍走原来那条
   * notice（`handleBatchDelete` 自己的 catch，不新增静默面）。
   */
  const confirmBatchDelete = useCallback(async () => {
    if (batchDeletePendingRef.current) return;
    batchDeletePendingRef.current = true;
    closeBatchDelete();
    try {
      await handleBatchDelete();
    } finally {
      batchDeletePendingRef.current = false;
    }
  }, [handleBatchDelete, closeBatchDelete]);

  const handleImportFiles = useCallback(
    async (files: readonly File[]) => {
      for (const file of files) {
        try {
          const result = await client.importEntity(file);
          say(ASSET_CENTER_TEXT.importSuccess(result.entity.name));
        } catch (error) {
          if (error instanceof ImportEntityConflictError) {
            // 撞名要人拍：覆盖 / 存副本（`ImportConflictDialog`）。
            setConflict({ file, name: error.conflict.existingEntity.name });
            return;
          }
          say(ASSET_CENTER_TEXT.importError(describeAssetCenterError(error)), true);
          return;
        }
      }
      reload();
    },
    [client, reload, say],
  );

  const handleConflictChoice = useCallback(
    async (mode: ImportMode) => {
      if (conflict === null) return;
      const file = conflict.file;
      setConflict(null);
      try {
        const result = await client.importEntity(file, mode);
        say(ASSET_CENTER_TEXT.importSuccess(result.entity.name));
        reload();
      } catch (error) {
        say(ASSET_CENTER_TEXT.importError(describeAssetCenterError(error)), true);
      }
    },
    [client, conflict, reload, say],
  );

  const isEmptyLibrary = isLibraryEmpty(visibleRows, search, typeFilter, loading);

  return (
    <div
      className="flex h-full min-h-0 flex-col bg-card text-foreground"
      data-action-ui-id="asset-center-panel"
    >
      <Toolbar
        typeFilter={typeFilter}
        onTypeFilterChange={changeTypeFilter}
        showTypeFilterRow={showTypeFilterRow}
        search={search}
        onSearchChange={setSearch}
        sort={sort}
        onSortChange={setSort}
        viewMode={viewMode}
        onViewModeChange={setViewMode}
        onAddClick={() => setAddOpen(true)}
        onImportFiles={(files) => void handleImportFiles(files)}
      />

      <SuggestionsPanel client={client} />

      {notice !== null && (
        <p
          role="alert"
          className={cn(
            "px-4 py-2 text-xs",
            noticeIsError ? "text-destructive" : "text-muted-foreground",
          )}
          data-action-ui-id="asset-center-notice"
        >
          {notice}
        </p>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {loadError !== null ? (
          <div
            className="flex items-start gap-2 border border-destructive/50 bg-destructive/10 p-3"
            data-action-ui-id="asset-center-load-error"
          >
            <p className="text-xs font-medium text-destructive">{ASSET_CENTER_TEXT.loadErrorTitle}</p>
            <p className="text-xs text-destructive/80">{loadError}</p>
          </div>
        ) : loading ? (
          <p className="py-12 text-center text-xs text-muted-foreground">
            {ASSET_CENTER_TEXT.loading}
          </p>
        ) : isEmptyLibrary ? (
          <EmptyState onCreate={() => setAddOpen(true)} />
        ) : visibleRows.length === 0 ? (
          <p
            className="py-24 text-center text-xs text-muted-foreground"
            data-action-ui-id="asset-center-filtered-empty"
          >
            {emptyByTypeText(typeFilter)}
          </p>
        ) : viewMode === "list" ? (
          <div className="flex flex-col" data-action-ui-id="asset-center-list">
            {visibleRows.map((row) => (
              <EntityListRow
                key={row.id}
                entity={row}
                selected={selectedSet.has(row.id)}
                onToggleSelect={() => toggleSelect(row.id)}
                onClick={() => setEditId(row.id)}
                onExport={() => handleExport(row.id)}
                onDropToCanvas={() => void handleDropToCanvas(row.id, row.name)}
              />
            ))}
          </div>
        ) : (
          <div
            className="grid gap-3"
            style={{ gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))" }}
            data-action-ui-id="asset-center-grid"
          >
            {visibleRows.map((row) => (
              <EntityCard
                key={row.id}
                entity={row}
                selected={selectedSet.has(row.id)}
                resolveUrl={(path) => client.resolveUrl(path)}
                onToggleSelect={() => toggleSelect(row.id)}
                onClick={() => setEditId(row.id)}
                onExport={() => handleExport(row.id)}
                onDropToCanvas={() => void handleDropToCanvas(row.id, row.name)}
              />
            ))}
          </div>
        )}
      </div>

      {/* 批量操作条**置页底**（Ant `research-list.zh-CN.md`「设计建议 › 批量操作」引文：
          "页级的批量操作影响整个页面，可布置于页底。"；方案第 8.2 节第一行与第八节硬规矩 ①）。
          Why 放列表容器之后而不是工具栏底下：它整条只跟"已选几条"有关，跟筛选无关——
          贴在工具栏下面会被读成"筛选的一部分"；沉到页底则与列表同框，选一条就浮一条。
          顶边线（border-t）是搬家时一并改的：这条原在顶部，用的是 border-b。 */}
      {selectedIds.length > 0 && (
        <div
          className="flex flex-wrap items-center gap-3 border-t border-border px-4 py-2"
          data-action-ui-id="asset-center-batch-action-bar"
        >
          <span className="text-xs">{ASSET_CENTER_TEXT.batchSelected(selectedIds.length)}</span>
          <span className="flex-1" />
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={clearSelection}
            data-action-ui-id="asset-center-batch-clear"
          >
            {ASSET_CENTER_TEXT.batchClear}
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={handleBatchExport}
            data-action-ui-id="asset-center-batch-export"
          >
            {ASSET_CENTER_TEXT.batchExport(selectedIds.length)}
          </Button>
          <Button
            type="button"
            variant="destructive"
            size="sm"
            onClick={(event) => openBatchDelete(event.currentTarget)}
            data-action-ui-id="asset-center-batch-delete"
          >
            {ASSET_CENTER_TEXT.batchDelete(selectedIds.length)}
          </Button>
        </div>
      )}

      {/* 批量删除确认（点危险操作只弹确认、不发 API）。
          文案带数量、按本部署实情写「删除后将无法恢复」（无 10 秒撤销缓冲）。 */}
      {batchDeleteOpen && (
        <PanelDialog title={BATCH_DELETE_TEXT.title} onClose={closeBatchDelete}>
          <p className="text-xs text-muted-foreground">
            {BATCH_DELETE_TEXT.description(selectedIds.length)}
          </p>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={closeBatchDelete}
              data-action-ui-id="asset-center-batch-delete-cancel"
            >
              {ASSET_CENTER_TEXT.editCancel}
            </Button>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              onClick={() => void confirmBatchDelete()}
              data-action-ui-id="asset-center-batch-delete-confirm"
            >
              {ASSET_CENTER_TEXT.deleteConfirm}
            </Button>
          </div>
        </PanelDialog>
      )}

      <AddEntityDialog
        open={addOpen}
        client={client}
        onClose={() => setAddOpen(false)}
        onDone={(message) => {
          say(message);
          setAddOpen(false);
          reload();
        }}
        onFailed={(message) => say(message, true)}
      />
      <EditEntityDialog
        entityId={editId}
        client={client}
        onClose={() => setEditId(null)}
        onRequestDelete={(entity) => {
          setEditId(null);
          setDeleteTarget(entity);
        }}
        onDone={(message) => {
          say(message);
          setEditId(null);
          reload();
        }}
        onFailed={(message) => say(message, true)}
      />
      <DeleteEntityDialog
        target={deleteTarget}
        client={client}
        onClose={() => setDeleteTarget(null)}
        onDone={(message) => {
          say(message);
          setDeleteTarget(null);
          reload();
        }}
        onFailed={(message) => say(message, true)}
      />
      {conflict !== null && (
        <ImportConflictDialog
          existingName={conflict.name}
          onChoose={(mode) => void handleConflictChoice(mode)}
          onCancel={() => setConflict(null)}
        />
      )}
    </div>
  );
}

// ── 工具栏 ──────────────────

interface ToolbarProps {
  typeFilter: EntityTypeFilter;
  onTypeFilterChange: (value: EntityTypeFilter) => void;
  /** 页级已有类型 chips 时为 false（不画第二排重复按钮）。 */
  showTypeFilterRow: boolean;
  search: string;
  onSearchChange: (value: string) => void;
  sort: EntitySortMode;
  onSortChange: (value: EntitySortMode) => void;
  viewMode: AssetCenterViewMode;
  onViewModeChange: (value: AssetCenterViewMode) => void;
  onAddClick: () => void;
  onImportFiles: (files: readonly File[]) => void;
}

function Toolbar(props: ToolbarProps) {
  return (
    <div className="shrink-0 border-b border-border px-4 pt-4">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h2 className="truncate text-sm font-medium">{ASSET_CENTER_TEXT.title}</h2>
          <p className="mt-1 text-[11px] text-muted-foreground">{ASSET_CENTER_TEXT.subtitle}</p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            type="button"
            onClick={props.onAddClick}
            data-action-ui-id="asset-center-add-entity"
          >
            {ASSET_CENTER_TEXT.add}
          </Button>
          {/* 导入那一支：隐藏原生 input ＋ 风格化按钮触发
              （`asset-center-toolbar-import` 钮 ＋ `-input`）。 */}
          <label
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-sm px-3 py-[7px] text-[13px] font-medium text-secondary-foreground hover:bg-secondary"
            data-action-ui-id="asset-center-toolbar-import"
          >
            {ASSET_CENTER_TEXT.importAction}
            <input
              type="file"
              accept=".zip,application/zip"
              multiple
              className="hidden"
              data-action-ui-id="asset-center-toolbar-import-input"
              onChange={(event) => {
                const files = Array.from(event.target.files ?? []);
                event.target.value = "";
                if (files.length > 0) props.onImportFiles(files);
              }}
            />
          </label>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2 pb-3">
        {props.showTypeFilterRow ? (
          <div className="flex flex-wrap items-center gap-1" role="group" aria-label={ASSET_CENTER_TEXT.typeFilterLabel}>
            {ENTITY_TYPE_FILTERS.map((chip) => (
              <Button
                key={chip}
                type="button"
                variant="ghost"
                size="sm"
                aria-pressed={props.typeFilter === chip}
                data-action-ui-id={`asset-center-filter-${chip}`}
                // 选中＝墨黑反白（第五节:201 明确点名「过滤 Tab 选中」归墨黑管；头注「配色记录」有 Why）。
                // 两条 hover 守卫挡 ghost 档自带的 `hover:bg-secondary`/`hover:text-foreground`——
                // 否则一悬停活跃态就被抹回浅灰（真机改前/改后观测值见说明对照表）。
                className={cn(
                  props.typeFilter === chip &&
                    "bg-ink-block text-ink-block-foreground hover:bg-ink-block hover:text-ink-block-foreground",
                )}
                onClick={() => props.onTypeFilterChange(chip)}
              >
                {chip === ENTITY_TYPE_FILTER_ALL ? "所有类型" : ENTITY_TYPE_LABELS[chip]}
              </Button>
            ))}
          </div>
        ) : null}
        <span className="flex-1" />
        {/* 文本输入自研（素坯说明见模块头）。 */}
        <input
          type="text"
          value={props.search}
          placeholder={ASSET_CENTER_TEXT.searchPlaceholder}
          aria-label={ASSET_CENTER_TEXT.searchPlaceholder}
          className="h-7 w-56 rounded-sm border border-border bg-background px-2 text-xs text-foreground outline-none focus-visible:border-ring"
          data-action-ui-id="asset-center-search"
          onChange={(event) => props.onSearchChange(event.target.value)}
        />
        <DropdownMenu>
          {/* 补 `border-0` 去 UA 的 `2px outset rgb(0,0,0)`（真机核对，
              与相邻 chip 并排时鼓出）；`cursor-pointer` 依据同 tabs（可点却是箭头＋`ui/button.tsx:32` 家法）。
              边**不**另给 `border border-border`：第 2.6 节 `:140` 的语法是「frost 底 ＋ 描边消失」，而换
              纸白底＋ash 边（第 2.6 节 `:136` 次级按钮）要同时改底色 ⇒ 属配色改动，超出本次范围。 */}
          <DropdownMenuTrigger
            // ★ 可访问名里必须带上**可见的那一档**（a11y 首扫的 serious
            // `label-content-name-mismatch`：可见文本＝当前档「最近更新」、`aria-label`
            // 只有「排序方式」，两者对不上 ⇒ 语音控制说"点击最近更新"点不动它）。
            // 这一格只有 `aria-label`（
            // `"aria-label": t2("assetCenter.sort.label", "排序"),`）＋ 可见档名
            // 可见文本是当前档名——本处与既有做法有偏离（记录在说明）。
            aria-label={`${ASSET_CENTER_TEXT.sortLabel}：${ENTITY_SORT_LABELS[props.sort]}`}
            data-action-ui-id="asset-center-sort"
            // P-339：裸 button 没有 Button 变体自带的交互态，巡检判
            // 「缺 hover / 缺 active」（`hoverDiff`/`activeDiff` 都为空）。静态底是
            // `bg-secondary`，两档各取不同透明度：hover 80%、active 60% ＋ 按下微缩。
            className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-sm border-0 bg-secondary px-2.5 text-xs text-secondary-foreground hover:bg-secondary/80 active:bg-secondary/60 active:scale-[0.98]"
          >
            {ENTITY_SORT_LABELS[props.sort]}
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" aria-label={ASSET_CENTER_TEXT.sortLabel}>
            {ENTITY_SORT_MODES.map((mode) => (
              // Item 一律 asChild 落在 ui/button 上（`ui/dropdown-menu.tsx` 头注的消费方式）。
              <DropdownMenuItem key={mode} asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="w-full justify-start"
                  data-action-ui-id={`asset-center-sort-${mode}`}
                  onClick={() => props.onSortChange(mode)}
                >
                  {props.sort === mode ? "✓" : ""}
                  {ENTITY_SORT_LABELS[mode]}
                </Button>
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
        <div className="flex items-center gap-0.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-pressed={props.viewMode === "grid"}
            title={ASSET_CENTER_TEXT.viewGrid}
            data-action-ui-id="asset-center-toolbar-view-grid"
            // 分段控件选中＝黑块反白（第 2.6 节:139）；两枚成对改，悬停守卫同 chip（头注「配色记录」）。
            // P-339：守卫取 /90、按下取 /80 ＋ 微缩——旧写法两档都与静态同值
            // （`hover:bg-ink-block` ＝ 静止色、ghost 的 active 也是同一个黑），巡检判
            // 「缺 hover / 缺 active」；三档取值逐级不同才咬得住 `hoverDiff`/`activeDiff`。
            className={cn(
              props.viewMode === "grid" &&
                "bg-ink-block text-ink-block-foreground hover:bg-ink-block/90 hover:text-ink-block-foreground active:bg-ink-block/80 active:scale-[0.98]",
            )}
            onClick={() => props.onViewModeChange("grid")}
          >
            {ASSET_CENTER_TEXT.viewGrid}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-pressed={props.viewMode === "list"}
            title={ASSET_CENTER_TEXT.viewList}
            data-action-ui-id="asset-center-toolbar-view-list"
            // 分段控件选中＝黑块反白（第 2.6 节:139）；与 grid 那枚成对（头注「配色记录」）。
            // P-339：hover /90、active /80 ＋ 微缩，与 grid 同形（见上一条 Why）。
            className={cn(
              props.viewMode === "list" &&
                "bg-ink-block text-ink-block-foreground hover:bg-ink-block/90 hover:text-ink-block-foreground active:bg-ink-block/80 active:scale-[0.98]",
            )}
            onClick={() => props.onViewModeChange("list")}
          >
            {ASSET_CENTER_TEXT.viewList}
          </Button>
        </div>
      </div>
    </div>
  );
}

// ── 空态 / 卡片 / 列表行（`EntityEmptyState` / `EntityCard` / `EntityListRow`）──

function EmptyState({ onCreate }: { onCreate: () => void }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-24 text-center text-muted-foreground select-none">
      <h3 className="text-sm text-foreground/80">{ASSET_CENTER_TEXT.entityEmptyTitle}</h3>
      <p className="max-w-md text-xs">{ASSET_CENTER_TEXT.entityEmptyBody}</p>
      <Button
        type="button"
        variant="secondary"
        size="sm"
        onClick={onCreate}
        data-action-ui-id="asset-center-empty-create"
      >
        立即新建
      </Button>
    </div>
  );
}

interface RowProps {
  entity: Row;
  selected: boolean;
  onToggleSelect: () => void;
  onClick: () => void;
  onExport: () => void;
  /** 落画布（第二半；本文件用一颗钮——见 `EntityMaterials.tsx` 头注的口径差）。 */
  onDropToCanvas: () => void;
}

/** 卡片那一支多一格：封面（列表行**没有**缩略图—— 两种视图的件不同）。 */
interface CardProps extends RowProps {
  /** 后端给的相对路径 → 可用的 `<img src>`（基址归客户端，见 `AssetCenterClient.resolveUrl`）。 */
  resolveUrl: (path: string) => string;
}

/** 勾选框 —— `role="checkbox"` 的 span（**不是** `<input type=checkbox>`）。
 *
 * ★ a11y（axe `aria-toggle-field-name`，serious）：`role="checkbox"` 是
 *   **widget 角色**，必须有可访问名。这里按 WAI-ARIA APG 的 checkbox 形态补 `aria-label`，
 *   把**实体名**带进名字里——读屏与语音控制（"点 选择 船长"）都能对上具体那一张卡。
 *   勾号是装饰，`aria-hidden` 掉：否则它会被算进"可见文本"，与可访问名对不上
 *   （`label-content-name-mismatch`，同组 3 条的邻坑）。
 *   `relative z-10`：卡片的覆盖层按钮在 `z-0`（见 `EntityCard`），勾选框必须压在它
 *   上面才接得住点击。
 */
function SelectBox({
  selected,
  entityName,
  onToggleSelect,
}: Pick<RowProps, "selected" | "onToggleSelect"> & { entityName: string }) {
  return (
    <span
      role="checkbox"
      tabIndex={0}
      aria-checked={selected}
      aria-label={`勾选「${entityName}」`}
      data-action-ui-id="asset-center-entity-card.select"
      className={cn(
        "relative z-10 inline-flex size-4 shrink-0 cursor-pointer items-center justify-center rounded-sm border text-[10px]",
        selected ? "border-foreground bg-foreground text-background" : "border-border bg-background",
      )}
      onClick={(event) => {
        event.stopPropagation();
        onToggleSelect();
      }}
      onKeyDown={(event) => {
        if (event.key === " " || event.key === "Enter") {
          event.preventDefault();
          event.stopPropagation();
          onToggleSelect();
        }
      }}
    >
      {selected ? <span aria-hidden="true">✓</span> : null}
    </span>
  );
}

/** 卡片 —— **整卡开编辑**，但交互件不再嵌在 `role="button"` 里。
 *
 * ★ a11y（axe `nested-interactive`，serious、3 节点）：原写法是
 *   `<div role="button">` 包着选择框 / 落画布 / 导出三颗可聚焦件——读屏会在"按钮"
 *   里遇到一堆控件，焦点语义打架（WAI-ARIA APG 的 card 建议：主操作与次操作
 *   **并列**，不嵌套）。改法照同仓已立的既有做法 `projects/ProjectCard.tsx:70-77`：
 *   - 外层降为普通容器（**无 role / 无 tabIndex**），只留数据锚与鼠标兜底 `onClick`；
 *   - 主操作做成 `absolute inset-0 -z-10` 的**覆盖层按钮**（键盘 Tab 到的就是它，
 *     可访问名带实体名）。`-z-10` 让它**垫在内容后面**：鼠标点文字/封面照旧冒泡到
 *     外层 `onClick`，而 axe 判文字对比度时不会被一层"未知背景"挡住（用 `z-0`
 *     压在上面的核对：`color-contrast` incomplete 从 2 个节点涨到 8 个）；
 *   - 选择框 / 落画布 / 导出各自 `z-10`（在覆盖层之上）＝三者与主按钮**平级**，
 *     不再是谁的子件。
 *   `onClick` 留在外层是兼容既有单测的事件落点（`fireEvent.click(卡片锚)` 不会
 *   向下派发）；覆盖层按钮自己 `stopPropagation`，不会双开。
 */
function EntityCard({ entity, selected, resolveUrl, onToggleSelect, onClick, onExport, onDropToCanvas }: CardProps) {
  return (
    <div
      data-action-ui-id="asset-center-entity-card"
      data-entity-id={entity.id}
      className={cn(
        // P-339 族 2：hover/active 的**可见**反馈落在卡根——
        // 悬停边框变浅，按下再换边框＋底色。覆盖层（`-z-10`，垫在内容后）
        // 那两档只供巡检读控件自身的 computed；不动 `-z-10`（a11y/点击分发所需）。
        "group relative flex cursor-pointer flex-col overflow-hidden rounded-lg border bg-card text-left transition-colors hover:border-foreground/20 active:border-ink-block/40 active:bg-secondary/20",
        selected ? "border-foreground" : "border-border",
      )}
      onClick={onClick}
    >
      <button
        type="button"
        aria-label={`打开主体「${entity.name}」进行编辑`}
        data-action-ui-id="asset-center-entity-card-open"
        onClick={(event) => {
          event.stopPropagation();
          onClick();
        }}
        className="absolute inset-0 -z-10 cursor-pointer rounded-lg border-0 bg-transparent hover:bg-secondary/10 active:bg-secondary/30 focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
      />
      <PreviewFrame ratio="4/3">
        <EntityThumbnail entity={entity} resolveUrl={resolveUrl} />
        <span className="absolute top-2 left-2">
          <SelectBox
            selected={selected}
            entityName={entity.name}
            onToggleSelect={onToggleSelect}
          />
        </span>
        <span className="absolute top-2 right-2 rounded-sm bg-background/70 px-1.5 py-0.5 text-[10px]">
          {ENTITY_TYPE_LABELS[entity.type]}
        </span>
      </PreviewFrame>
      <div className="flex flex-col gap-2 p-3">
        <p className="truncate text-sm font-medium">{entity.name}</p>
        <div className="flex items-center justify-between gap-2">
          <span className="truncate text-xs text-muted-foreground">
            {entity.description || ASSET_CENTER_TEXT.cardNoDescriptionHint}
          </span>
          <div className="flex items-center gap-1">
            <DropButton onClick={onDropToCanvas} />
            <ExportButton onClick={onExport} />
          </div>
        </div>
      </div>
    </div>
  );
}

/** 列表行 —— 与 `EntityCard` 同组 `nested-interactive` 的另一种形态。
 * 修法同卡：外层去 `role="button"`/`tabIndex`，主操作改成 `absolute inset-0 -z-10`
 * 的覆盖层按钮（垫在内容后，不挡文字与点击冒泡）；选择框与两枚动作钮 `z-10` 平级。
 * （axe 只扫到网格视图的 3 张卡，但列表视图是同一个结构——一并收口，别让它
 * 换个视图又红一次。） */
function EntityListRow({ entity, selected, onToggleSelect, onClick, onExport, onDropToCanvas }: RowProps) {
  return (
    <div
      data-action-ui-id="asset-center-entity-list-row"
      data-entity-id={entity.id}
      className={cn(
        "relative flex cursor-pointer items-center gap-3 border-b border-border px-3 py-2 text-left",
        selected && "bg-muted/50",
      )}
      onClick={onClick}
    >
      <button
        type="button"
        aria-label={`打开主体「${entity.name}」进行编辑`}
        onClick={(event) => {
          event.stopPropagation();
          onClick();
        }}
        className="absolute inset-0 -z-10 cursor-pointer border-0 bg-transparent focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
      />
      <SelectBox
        selected={selected}
        entityName={entity.name}
        onToggleSelect={onToggleSelect}
      />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex min-w-0 items-center gap-2">
          <p className="truncate text-xs font-medium">{entity.name}</p>
          <span className="shrink-0 rounded-sm bg-secondary px-1.5 py-0.5 text-[10px]">
            {ENTITY_TYPE_LABELS[entity.type]}
          </span>
        </div>
        {entity.description.length > 0 && (
          <p className="truncate text-[11px] text-muted-foreground">{entity.description}</p>
        )}
      </div>
      <div className="flex items-center gap-1">
        <DropButton onClick={onDropToCanvas} />
        <ExportButton onClick={onExport} />
      </div>
    </div>
  );
}

/**
 * 缩略图 —— 大卡的无图兜底（`Library size 32`）。
 *
 * 卡片预览统一（笔记里的 1.1／5-修正5／6.3 节）：
 * - 大卡用**通用 Library 图标**，不是类型图标；类型图标只出现在 32px 行内
 *   （`EntityThumb`）。这是本文件的口径，别改成类型图标。
 * - **`alt=""`**：实体名就在卡里，读屏不再重复念一遍。
 * - 失败态由 `PreviewImage` 收口：`onError` 卸载 `<img>` → 回 Library，**不留破图**。
 * - **视频附件不再回退图标（P-192）**：后端 thumb 子查询是
 *   `kind IN ('image','video')`（`src/canvas/asset_center/repo.py:264-272`），
 *   `thumbnailUrl` 指向 `/api/asset-center/attachments/:aid/blob`。原写法怕视频字节
 *   塞进 `<img>` 会在"无 cover 且 primaryAttachmentKind=video"时**主动弃用它**，
 *   结果视频卡只剩通用图标。现在这条路已经接上宽度链：该路由在
 *   `kind=video` ＋ `?w=` 时走 ffmpeg 抽帧、回 JPEG
 *   （`src/server/routers/asset_center.py` 的 `_serve_compatible_video`），所以视频卡与图片卡同路，
 *   `PreviewImage` 的 `?w=`（`displayWidth=240` → 256/512 桶）正好触发抽帧。
 *   音频没有 thumb 附件 ⇒ `thumbnailUrl` 缺省 ⇒ 仍是通用的 Library 图标兜底。
 * - **带 `?w=`（自此）**：后端图像宽度链已接（附件 blob/封面走 Pillow，
 *   视频走 ffmpeg 抽帧）；`displayWidth=240` 经 `THUMBNAIL_WIDTH_SUPPORTED=true`
 *   转成桶值后追加。
 */
function EntityThumbnail({
  entity,
  resolveUrl,
}: {
  entity: Row;
  resolveUrl: (path: string) => string;
}) {
  const hasCover =
    typeof entity.coverUrl === "string" && entity.coverUrl.trim().length > 0;
  const rawSource = hasCover ? entity.coverUrl : entity.thumbnailUrl;
  // Why 视频不再走"弃用 thumbnailUrl"的老闸：`/attachments/:aid/blob?w=` 对
  // kind=video 会 ffmpeg 抽帧回 JPEG（见件头注 P-192）；`PreviewImage` 必带 `?w=`。
  const src =
    rawSource !== undefined && rawSource.trim().length > 0
      ? resolveUrl(rawSource)
      : undefined;

  return (
    <PreviewImage
      src={src}
      displayWidth={240}
      objectFit="contain"
      fallback={<PreviewFallback kind="image" icon={Library} />}
    />
  );
}

/** 「落画布」钮（第二半）：与导出钮同形，只差文案与锚。
 *
 * ★ a11y（axe `label-content-name-mismatch`，serious、3 节点）：原
 *   `aria-label="把主体落到画布"` 里**没有**可见文本「落画布」——语音控制说"点 落画布"
 *   点不动它（WCAG 2.5.3 Label in Name）。改法同本仓排序钮（`:663`）：可访问名里
 *   带上可见的那几个字，再补完整说法；`title` 保持鼠标悬停的解释。
 *   `relative z-10`：压在卡片覆盖层按钮之上（见 `EntityCard`）。
 */
function DropButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      title="把选中的主体送进当前画布"
      aria-label="放进画布：会把选中的主体送进当前画布"
      data-action-ui-id="asset-center-entity-card-drop"
      // P-339 族 3：巡检 `activeDiff = styleDiffers(hover, active)`——悬停 /90、按下 /80，
      // 两档透明度不同；静态仍是墨黑实底（主操作口径不动）。
      className="relative z-10 inline-flex h-6 shrink-0 items-center justify-center rounded-sm border border-ink-block bg-ink-block px-1.5 text-[11px] whitespace-nowrap text-ink-block-foreground hover:bg-ink-block/90 active:bg-ink-block/80"
      onClick={(event) => {
        event.stopPropagation();
        onClick();
      }}
      onMouseDown={(event) => event.stopPropagation()}
    >
      放进画布
    </button>
  );
}

function ExportButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      title={ASSET_CENTER_TEXT.cardExportTooltip}
      aria-label={ASSET_CENTER_TEXT.cardExportTooltip}
      data-action-ui-id="asset-center-entity-card-export"
      // 宽自适应：中文两字在 24px 的方钮里会折成两行（真机 8102 核对）——
      // 本文件无图标位，先给文字留够宽度。
      // `relative z-10` 同 DropButton：压在卡片覆盖层按钮之上。
      // P-339 族 3：巡检 `activeDiff = styleDiffers(hover, active)`——悬停不透明
      // `bg-secondary`、按下取同色 60%，两档 computed 值不同；静态仍是透明底。
      className="relative z-10 inline-flex h-6 shrink-0 items-center justify-center rounded-sm border-0 bg-transparent px-1.5 text-[11px] whitespace-nowrap text-muted-foreground hover:bg-secondary active:bg-secondary/60"
      onClick={(event) => {
        event.stopPropagation();
        onClick();
      }}
      onMouseDown={(event) => event.stopPropagation()}
    >
      导出
    </button>
  );
}

// ── 三个对话框（`AddEntityDialog` / `EntityEditDialog` / `EntityDeleteConfirm`）──

interface AddEntityDialogProps {
  open: boolean;
  client: AssetCenterClient;
  onClose: () => void;
  onDone: (message: string) => void;
  onFailed: (message: string) => void;
}

function AddEntityDialog({ open, client, onClose, onDone, onFailed }: AddEntityDialogProps) {
  const [type, setType] = useState<EntityType>("character");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // 每次开都从干净表单起（`reset`）。
  useEffect(() => {
    if (!open) return;
    setType("character");
    setName("");
    setDescription("");
    setSubmitting(false);
  }, [open]);

  if (!open) return null;
  const canSubmit = canSubmitEntityForm({ type, name, description, submitting });

  const submit = async () => {
    setSubmitting(true);
    try {
      const entity = await client.createEntity({
        type,
        name: name.trim(),
        description: description.trim(),
      });
      onDone(`主体「${entity.name}」创建成功`);
    } catch (error) {
      // 不静默：这一屏自己出错误行。
      onFailed(describeAssetCenterError(error));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <PanelDialog title={ASSET_CENTER_TEXT.createTitle} onClose={onClose}>
      <label className="flex flex-col gap-1 text-xs">
        {ASSET_CENTER_TEXT.createTypeLabel}
        <select
          value={type}
          className="h-7 rounded-sm border border-border bg-background px-2 text-xs"
          data-action-ui-id="asset-center-add-entity-type"
          onChange={(event) => setType(event.target.value as EntityType)}
        >
          {Object.entries(ENTITY_TYPE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1 text-xs">
        {ASSET_CENTER_TEXT.createNameLabel}
        <input
          type="text"
          value={name}
          placeholder={ASSET_CENTER_TEXT.createNamePlaceholder}
          className="h-7 rounded-sm border border-border bg-background px-2 text-xs"
          data-action-ui-id="asset-center-add-entity-name"
          onChange={(event) => setName(event.target.value)}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs">
        {ASSET_CENTER_TEXT.createDescriptionLabel}
        <textarea
          value={description}
          rows={3}
          placeholder={ASSET_CENTER_TEXT.createDescriptionPlaceholder}
          className="rounded-sm border border-border bg-background px-2 py-1 text-xs"
          data-action-ui-id="asset-center-add-entity-description"
          onChange={(event) => setDescription(event.target.value)}
        />
      </label>
      {type === "style_pack" && (
        <p className="text-[11px] text-muted-foreground">
          {ASSET_CENTER_TEXT.createDescriptionRequiredHint}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="secondary" size="sm" onClick={onClose}>
          {ASSET_CENTER_TEXT.editCancel}
        </Button>
        <Button
          type="button"
          size="sm"
          disabled={!canSubmit}
          data-action-ui-id="asset-center-add-entity-submit"
          onClick={() => void submit()}
        >
          {submitting ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : null}
          {ASSET_CENTER_TEXT.createSubmit}
        </Button>
      </div>
    </PanelDialog>
  );
}

interface EditEntityDialogProps {
  entityId: string | null;
  client: AssetCenterClient;
  onClose: () => void;
  onRequestDelete: (entity: Row) => void;
  onDone: (message: string) => void;
  onFailed: (message: string) => void;
}

function EditEntityDialog({
  entityId,
  client,
  onClose,
  onRequestDelete,
  onDone,
  onFailed,
}: EditEntityDialogProps) {
  const [loaded, setLoaded] = useState<EntityWithAttachments | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [materializeOpen, setMaterializeOpen] = useState(false);

  useEffect(() => {
    if (entityId === null) {
      setLoaded(null);
      setMaterializeOpen(false);
      return;
    }
    let cancelled = false;
    setLoadError(null);
    // 详情走 `GET entities/:eid?fields=canvas` ——
    // 它比裸详情多一张附件表，而编辑对话框要给附件用。
    void (async () => {
      try {
        const entity = (await client.getEntity(entityId, { canvas: true })) as EntityWithAttachments;
        if (cancelled) return;
        setLoaded({ ...entity, attachments: entity.attachments ?? [] });
        setName(entity.name);
        setDescription(entity.description);
      } catch (error) {
        if (cancelled) return;
        setLoadError(describeAssetCenterError(error));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [client, entityId]);

  if (entityId === null) return null;

  const submit = async () => {
    setSubmitting(true);
    const patch: UpdateEntityInput = { name: name.trim(), description: description.trim() };
    try {
      const entity = await client.updateEntity(entityId, patch);
      onDone(`「${entity.name}」的修改已经保存`);
    } catch (error) {
      onFailed(describeAssetCenterError(error));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <PanelDialog title={ASSET_CENTER_TEXT.editTitle} onClose={onClose}>
      {loadError !== null ? (
        <p className="text-xs text-destructive" data-action-ui-id="asset-center-entity-edit-error">
          加载主体失败: {loadError}
        </p>
      ) : null}
      <label className="flex flex-col gap-1 text-xs">
        {ASSET_CENTER_TEXT.editNameLabel}
        <input
          type="text"
          value={name}
          className="h-7 rounded-sm border border-border bg-background px-2 text-xs"
          data-action-ui-id="asset-center-entity-edit-name"
          onChange={(event) => setName(event.target.value)}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs">
        {ASSET_CENTER_TEXT.editDescriptionLabel}
        <textarea
          value={description}
          rows={3}
          className="rounded-sm border border-border bg-background px-2 py-1 text-xs"
          data-action-ui-id="asset-center-entity-edit-description"
          onChange={(event) => setDescription(event.target.value)}
        />
      </label>
      {loaded !== null && (
        <EntityAttachmentsEditor
          client={client}
          entity={loaded}
          onChanged={(message) => {
            onDone(message);
          }}
          onFailed={onFailed}
        />
      )}
      {loaded !== null && materializeOpen && (
        <MaterializeDialog
          open
          client={client}
          entityId={loaded.id}
          onClose={() => setMaterializeOpen(false)}
          onDone={(message) => {
            setMaterializeOpen(false);
            onDone(message);
          }}
          onFailed={onFailed}
        />
      )}
      <div className="flex justify-between gap-2">
        <Button
          type="button"
          variant="destructive"
          size="sm"
          disabled={loaded === null}
          data-action-ui-id="asset-center-entity-edit-delete"
          onClick={() => {
            if (loaded === null) return;
            onRequestDelete(loaded);
          }}
        >
          {ASSET_CENTER_TEXT.deleteConfirm}
        </Button>
        <div className="flex gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={loaded === null}
            data-action-ui-id="asset-center-entity-edit-materialize"
            onClick={() => setMaterializeOpen(true)}
          >
            送进创作页
          </Button>
          <Button type="button" variant="secondary" size="sm" onClick={onClose}>
            {ASSET_CENTER_TEXT.editCancel}
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={submitting || name.trim().length === 0}
            data-action-ui-id="asset-center-entity-edit-save"
            onClick={() => void submit()}
          >
            {ASSET_CENTER_TEXT.editSave}
          </Button>
        </div>
      </div>
    </PanelDialog>
  );
}

interface DeleteEntityDialogProps {
  target: Row | null;
  client: AssetCenterClient;
  onClose: () => void;
  onDone: (message: string) => void;
  onFailed: (message: string) => void;
}

function DeleteEntityDialog({ target, client, onClose, onDone, onFailed }: DeleteEntityDialogProps) {
  const [submitting, setSubmitting] = useState(false);
  if (target === null) return null;

  const confirm = async () => {
    setSubmitting(true);
    try {
      await client.deleteEntity(target.id);
      onDone(`「${target.name}」这个主体已经删掉了`);
    } catch (error) {
      onFailed(describeAssetCenterError(error));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <PanelDialog title={ASSET_CENTER_TEXT.deleteTitle} onClose={onClose}>
      <p className="text-xs text-muted-foreground">
        {ASSET_CENTER_TEXT.deleteDescription(target.name)}
      </p>
      <p className="text-[11px] text-muted-foreground/80">{ASSET_CENTER_TEXT.deleteNote}</p>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="secondary" size="sm" onClick={onClose}>
          {ASSET_CENTER_TEXT.editCancel}
        </Button>
        <Button
          type="button"
          variant="destructive"
          size="sm"
          disabled={submitting}
          data-action-ui-id="asset-center-entity-delete-confirm"
          onClick={() => void confirm()}
        >
          {ASSET_CENTER_TEXT.deleteConfirm}
        </Button>
      </div>
    </PanelDialog>
  );
}

function ImportConflictDialog({
  existingName,
  onChoose,
  onCancel,
}: {
  existingName: string;
  onChoose: (mode: ImportMode) => void;
  onCancel: () => void;
}) {
  return (
    <PanelDialog title={ASSET_CENTER_TEXT.importConflictTitle} onClose={onCancel}>
      <p className="text-xs text-muted-foreground">
        {ASSET_CENTER_TEXT.importConflictDescription(existingName, "—")}
      </p>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="secondary" size="sm" onClick={onCancel}>
          {ASSET_CENTER_TEXT.importConflictCancel}
        </Button>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-action-ui-id="asset-center-import-conflict-copy"
          onClick={() => onChoose("copy")}
        >
          {ASSET_CENTER_TEXT.importConflictCopy}
        </Button>
        <Button
          type="button"
          size="sm"
          data-action-ui-id="asset-center-import-conflict-overwrite"
          onClick={() => onChoose("overwrite")}
        >
          {ASSET_CENTER_TEXT.importConflictOverwrite}
        </Button>
      </div>
    </PanelDialog>
  );
}

/** 四个对话框共用的壳（`ui/dialog` 四件：Root/Portal/Overlay/Content）。 */
function PanelDialog({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  return (
    <Dialog open onOpenChange={(next) => (!next ? onClose() : undefined)}>
      <DialogPortal>
        <DialogOverlay />
        <DialogContent className="max-w-[420px] gap-3">
          <h2 className="text-sm font-medium" data-action-ui-id="asset-center-dialog-title">
            {title}
          </h2>
          {children}
        </DialogContent>
      </DialogPortal>
    </Dialog>
  );
}

/**
 * 合成一次下载导航 —— `runBatchExport` / `EntityCard.handleExport` 同款
 *：临时 `<a rel="noopener">` 进 body、点一下、拿掉。
 */
function triggerDownload(url: string): void {
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}
