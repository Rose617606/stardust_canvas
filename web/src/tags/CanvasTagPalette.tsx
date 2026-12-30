/** 画布调色板 —— 标签管理器的调色板那一半
 * （数据在；上一个/下一个）
 * 的最小实现。**P-164 新增。**
 *
 * ## 形态
 *
 * | 本仓 |
 * |---|
 * | 只列**彩色**标签、且**画布上确有资产**才上榜（`tagsWithCanvasAssets`） |
 * | 每条＝色点 ＋ **名字** ＋ **计数**（始终可见）；tooltip `name: N 个产物` |
 * | 点一条＝筛选并**把视口框到匹配节点**（`fitView({nodes, maxZoom:1})`） |
 * | 多条匹配时出「上一个/下一个」，逐节点聚焦（zoom 0.8）；另有 `i / n` 计数 |
 * | 清除筛选（`canvasTags.clearFilter`） |
 *
 * ## 三处与本仓库实情绑定的口径
 *
 * 1. **计数＝画布上的资产数**（`summarizeCanvasTagDownloads`，资产去重），不是节点数——
 *    任务边界明写"计数=画布上资产数"。
 * 2. **不选中节点**：`focusNodeIds` 只挪视口（`search/useCanvasFocus.ts` 头注
 *    第 1 条同一条事实），本文件不调 `select`。
 * 3. **挂在 `CanvasToolDock` 里**：它已经在 `<ReactFlowProvider>` 内；错误态那支
 *    不渲染本文件（`paletteEnabled={false}`），因为 `useReactFlow` 在那里没有 provider。
 */

import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useReactFlow, useStore } from "@xyflow/react";
import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { Button } from "../components/ui/button";
import {
  CANVAS_TAG_PALETTE_ACTION_ID,
  CANVAS_TAG_PALETTE_CLEAR_ACTION_ID,
  CANVAS_TAG_PALETTE_NEXT_ACTION_ID,
  CANVAS_TAG_PALETTE_NEXT_LABEL,
  CANVAS_TAG_PALETTE_PREVIOUS_ACTION_ID,
  CANVAS_TAG_PALETTE_PREVIOUS_LABEL,
  CANVAS_TAG_PALETTE_TAG_ACTION_ID,
} from "../canvas/canvasToolDockConstants";
import {
  canvasAssetIdsFromNodes,
  summarizeCanvasTagDownloads,
  useAssetIndexSnapshot,
  type CanvasAssetLike,
} from "./assetIndex";
import { getCanvasTagPresentationColor, isCanvasColorTag } from "./tagRegistry";
import { useTagRegistrySnapshot } from "./tagRegistryStore";
import { TAG_STRINGS, formatTagString, resolveTagName } from "./tagStrings";

/** 单节点聚焦的缩放（固定 0.8）。 */
export const CANVAS_TAG_FOCUS_ZOOM = 0.8;
/** 总览框选的最大缩放（固定 1）。 */
export const CANVAS_TAG_OVERVIEW_MAX_ZOOM = 1;
/** 视口动画时长（与 `useCanvasFocus` 同档：400ms）。 */
const CANVAS_TAG_FOCUS_DURATION_MS = 400;

interface PaletteNode {
  id: string;
  selected?: boolean;
  assetId?: string;
  data?: Record<string, unknown>;
}

/** 节点上挂的资产 id —— 与 `persistFile.assetIdOf` 同一套判据。 */
function nodeAssetId(node: PaletteNode): string | undefined {
  if (typeof node.assetId === "string" && node.assetId.length > 0) return node.assetId;
  const mirrored = node.data?.assetId;
  return typeof mirrored === "string" && mirrored.length > 0 ? mirrored : undefined;
}

export interface CanvasTagPaletteProps {
  open: boolean;
  onClose(): void;
}

export function CanvasTagPalette({ open, onClose }: CanvasTagPaletteProps): ReactNode {
  const reactFlow = useReactFlow();
  const nodes = useStore((state) => state.nodes) as PaletteNode[];
  const registry = useTagRegistrySnapshot();
  const { assets } = useAssetIndexSnapshot();
  const [activeTagId, setActiveTagId] = useState<string | null>(null);
  const [focusedNodeId, setFocusedNodeId] = useState<string | null>(null);

  const canvasAssetIds = useMemo(
    () => canvasAssetIdsFromNodes(nodes as unknown as CanvasAssetLike[]),
    [nodes],
  );
  const nodeIdsByAsset = useMemo(() => {
    const byAsset = new Map<string, string[]>();
    for (const node of nodes) {
      const assetId = nodeAssetId(node);
      if (!assetId) continue;
      const list = byAsset.get(assetId);
      if (list) list.push(node.id);
      else byAsset.set(assetId, [node.id]);
    }
    return byAsset;
  }, [nodes]);

  // 计数＝画布上、打了该标签的**资产**数（与标签管理器同一套判据）。
  const { assetCountsByTag } = useMemo(
    () =>
      summarizeCanvasTagDownloads(
        assets,
        canvasAssetIds,
        registry.tags.map((tag) => tag.id),
      ),
    [assets, canvasAssetIds, registry.tags],
  );

  const visibleTags = useMemo(
    () =>
      registry.tags
        .filter(isCanvasColorTag)
        .map((tag) => ({ tag, count: assetCountsByTag.get(tag.id) ?? 0 }))
        .filter((entry) => entry.count > 0),
    [assetCountsByTag, registry.tags],
  );
  const activeTag = visibleTags.find((entry) => entry.tag.id === activeTagId);

  /** 当前筛选项命中的节点（一个资产可能有多张卡，全部计入）。 */
  const getMatchedNodeIds = useCallback(
    (tagId: string): string[] => {
      const matched: string[] = [];
      for (const asset of assets) {
        if (!canvasAssetIds.has(asset.id)) continue;
        if (!(asset.tagIds ?? []).includes(tagId)) continue;
        matched.push(...(nodeIdsByAsset.get(asset.id) ?? []));
      }
      return matched;
    },
    [assets, canvasAssetIds, nodeIdsByAsset],
  );
  const matchedNodeIds = useMemo(
    () => (activeTagId === null ? [] : getMatchedNodeIds(activeTagId)),
    [activeTagId, getMatchedNodeIds],
  );

  // 名册/资产变了之后，活动标签可能已经不在榜上——静默留着会让"上一个/下一个"指向空表。
  useEffect(() => {
    if (activeTagId === null) return;
    if (visibleTags.some((entry) => entry.tag.id === activeTagId)) return;
    setActiveTagId(null);
    setFocusedNodeId(null);
  }, [activeTagId, visibleTags]);

  const fitOverview = useCallback(
    (nodeIds: readonly string[]): void => {
      if (nodeIds.length === 0) return;
      void reactFlow.fitView({
        nodes: nodeIds.map((id) => ({ id })),
        padding: 0.2,
        maxZoom: CANVAS_TAG_OVERVIEW_MAX_ZOOM,
        duration: CANVAS_TAG_FOCUS_DURATION_MS,
      });
    },
    [reactFlow],
  );

  /** 单节点聚焦：zoom 0.8 的居中；节点量不出尺寸时退回 fitView。 */
  const focusNode = useCallback(
    (nodeId: string): void => {
      setFocusedNodeId(nodeId);
      const node = reactFlow.getNode(nodeId);
      // 群组里的子节点：`node.position` 是相对父节点的，要用内部节点的绝对坐标。
      const internal = reactFlow.getInternalNode(nodeId);
      const position = internal?.internals.positionAbsolute ?? node?.position;
      const width = internal?.measured?.width ?? node?.measured?.width ?? node?.width ?? 0;
      const height = internal?.measured?.height ?? node?.measured?.height ?? node?.height ?? 0;
      if (position && width > 0 && height > 0) {
        void reactFlow.setCenter(position.x + width / 2, position.y + height / 2, {
          zoom: CANVAS_TAG_FOCUS_ZOOM,
          duration: CANVAS_TAG_FOCUS_DURATION_MS,
        });
        return;
      }
      void reactFlow.fitView({
        nodes: [{ id: nodeId }],
        padding: 0.2,
        maxZoom: CANVAS_TAG_FOCUS_ZOOM,
        duration: CANVAS_TAG_FOCUS_DURATION_MS,
      });
    },
    [reactFlow],
  );

  const toggleTag = useCallback(
    (tagId: string): void => {
      if (activeTagId === tagId) {
        setActiveTagId(null);
        setFocusedNodeId(null);
        return;
      }
      setActiveTagId(tagId);
      setFocusedNodeId(null);
      fitOverview(getMatchedNodeIds(tagId));
    },
    [activeTagId, fitOverview, getMatchedNodeIds],
  );

  const clearFilter = useCallback((): void => {
    setActiveTagId(null);
    setFocusedNodeId(null);
  }, []);

  const focusedIndex = focusedNodeId === null ? -1 : matchedNodeIds.indexOf(focusedNodeId);
  const stepFocus = useCallback(
    (direction: 1 | -1): void => {
      const total = matchedNodeIds.length;
      if (total === 0) return;
      const nextIndex =
        focusedIndex < 0
          ? direction === 1
            ? 0
            : total - 1
          : (focusedIndex + direction + total) % total;
      focusNode(matchedNodeIds[nextIndex]);
    },
    [focusNode, focusedIndex, matchedNodeIds],
  );

  if (!open) return null;

  return (
    <div
      className="absolute bottom-[calc(100%+10px)] left-1/2 z-20 w-[260px] -translate-x-1/2 rounded-lg border border-border bg-popover p-1.5 text-left text-popover-foreground shadow-pop"
      data-action-ui-id={CANVAS_TAG_PALETTE_ACTION_ID}
      role="group"
      aria-label={TAG_STRINGS.colorLabels}
    >
      <div className="flex items-center justify-between px-1.5 pb-1">
        <span className="text-[11px] font-medium text-muted-foreground">
          {TAG_STRINGS.colorLabels}
        </span>
        <button
          type="button"
          className="cursor-pointer border-0 bg-transparent text-[14px] leading-none text-muted-foreground hover:text-foreground"
          aria-label="关闭"
          onClick={onClose}
        >
          <X aria-hidden="true" className="size-3.5" />
        </button>
      </div>

      {visibleTags.length === 0 ? (
        <p className="mx-1.5 my-1 text-[12px] text-muted-foreground">
          {TAG_STRINGS.noTaggedAssets}
        </p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-0.5 p-0">
          {visibleTags.map(({ tag, count }) => {
            const active = tag.id === activeTagId;
            const countLabel = formatTagString(TAG_STRINGS.canvasAssetCount, { count });
            return (
              <li key={tag.id}>
                <button
                  type="button"
                  className={`flex w-full cursor-pointer items-center gap-2 rounded-sm border-0 px-1.5 py-1 text-left text-[13px] transition-colors hover:bg-secondary ${
                    active ? "bg-secondary font-medium text-foreground" : "text-foreground"
                  }`}
                  data-action-ui-id={CANVAS_TAG_PALETTE_TAG_ACTION_ID}
                  data-tag-id={tag.id}
                  aria-pressed={active}
                  aria-label={`${resolveTagName(tag)}: ${countLabel}`}
                  title={`${resolveTagName(tag)}: ${countLabel}`}
                  onClick={() => toggleTag(tag.id)}
                >
                  <span
                    className="size-3 flex-none rounded-full ring-[1.5px] ring-background"
                    aria-hidden="true"
                    style={{ backgroundColor: getCanvasTagPresentationColor(tag.color) }}
                  />
                  <span className="min-w-0 flex-1 truncate">{resolveTagName(tag)}</span>
                  <span className="flex-none tabular-nums text-[12px] text-muted-foreground">
                    {count}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {activeTag && matchedNodeIds.length > 1 ? (
        <div
          className="mt-1 flex items-center justify-between border-t border-border px-1 pt-1"
          data-action-ui-id="canvas.tag-filter-status"
        >
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="size-6"
            aria-label={CANVAS_TAG_PALETTE_PREVIOUS_LABEL}
            title={CANVAS_TAG_PALETTE_PREVIOUS_LABEL}
            data-action-ui-id={CANVAS_TAG_PALETTE_PREVIOUS_ACTION_ID}
            onClick={() => stepFocus(-1)}
          >
            <ChevronLeft aria-hidden="true" />
          </Button>
          <span className="text-[11px] tabular-nums text-muted-foreground">
            {focusedIndex < 0 ? "总览" : focusedIndex + 1} / {matchedNodeIds.length}
          </span>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="size-6"
            aria-label={CANVAS_TAG_PALETTE_NEXT_LABEL}
            title={CANVAS_TAG_PALETTE_NEXT_LABEL}
            data-action-ui-id={CANVAS_TAG_PALETTE_NEXT_ACTION_ID}
            onClick={() => stepFocus(1)}
          >
            <ChevronRight aria-hidden="true" />
          </Button>
        </div>
      ) : null}

      {activeTagId !== null ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="mt-1 w-full justify-start text-[12px] text-muted-foreground hover:text-foreground"
          data-action-ui-id={CANVAS_TAG_PALETTE_CLEAR_ACTION_ID}
          onClick={clearFilter}
        >
          <X aria-hidden="true" />
          {TAG_STRINGS.clearFilter}
        </Button>
      ) : null}
    </div>
  );
}
