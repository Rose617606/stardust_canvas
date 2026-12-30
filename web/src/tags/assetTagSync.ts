/** 删标签之后那半段：把资产行的 `tagIds` 同步到画布节点上。
 *
 * ## 那半段的语义
 *
 * 回执三步：① 名册（我们已有）；② `updatedAssets` 逐条写进客户端元数据缓存；
 * ③ 再拉一次资产表。
 *
 * ## 本仓为什么不用客户端元数据缓存
 *
 * 节点标签来自客户端资产元数据缓存，不来自 `node.data`；
 * 本仓库**没有那个缓存**（记录 #1：节点级标签显示整条依赖 `api/assets`）。
 *
 * 我们这边**节点数据是唯一载体**：后端把资产行投影成节点 `data` 时
 * **不写 `tagIds`**（`asset_projection.build_asset_node_data` 的三张白名单里没有它），
 * 但画布格式允许任意 `data` 键，而落盘剪枝（`persistFile.prunePersistedNodeData`）
 * 是一张**删除名单**——`tagIds` 不在名单里，于是它**按原值往返**。
 * ⇒ 一条打了标签的节点会带着 `data.tagIds` 落盘；删掉那个标签之后，
 * 资产行被剥干净、**节点上那个 id 变成死的**，而且**下一次保存会把它写回盘上**
 * （实际跑过的链条：`15:34:11` 删 → `15:34:32` 节点仍带死 id → `15:34:45` 拖一下
 * → `15:34:49` 死 id 回盘，两个存储永久分叉）。
 *
 * ## 所以这一段做什么
 *
 * 把 DELETE 回执里的 `updatedAssets`（`[{id, tagIds}]`，`tagIds` 是**剥过之后**那一份）
 * 应用到"`assetId` 命中、且**本来就带着 `data.tagIds`**"的节点上：
 * - 列表非空 → 换成剥过之后那份（那个标签没了、别的标签还在）；
 * - 列表空了 → **把键摘掉**（与后端"一个不剩就 `delete metadata.tagIds`"同一判据，
 *   `tag_service.py` 的 `delete_tag`；留一个 `[]` 会让"这个节点有没有标签"变成真）。
 *
 * **只碰本来就带 `tagIds` 的节点**：从不往节点 data 上写这个键，
 * 我们也不"顺手"给它加一个——那会凭空造出一个没有的字段。
 *
 * ## 通道：窗口事件（本仓的跨边界解法）
 *
 * 标签面板挂在顶栏（`App.tsx`），画布文档在 `CanvasView` 里——**两者够不着**。
 * 本仓库对这件事已有同例：搜索面用 `window.dispatchEvent` 派发、画布侧收听
 * （`search/useGlobalSearchTrigger.ts` 的 `useGlobalSearchTrigger`）。
 * 这一段走同一条路。
 */

import { useEffect, useRef } from "react";
import type { CanvasFlowNode } from "../canvas/flowTypes";

/** 资产行剥过标签之后的回执形状（后端 `src/server/app.py` 的 `delete_canvas_tag_route` 的 `updatedAssets`）。 */
export interface UpdatedAssetTags {
  id: string;
  tagIds: string[];
}

/** 窗口事件名。与搜索包同一条命名风格（`stardust:` 前缀 + 动宾）。 */
export const CANVAS_ASSET_TAGS_UPDATED_EVENT = "stardust:canvas-asset-tags-updated";

/** 派发"资产行的 tagIds 变了"。 */
export function requestAssetTagSync(updatedAssets: readonly UpdatedAssetTags[]): void {
  if (updatedAssets.length === 0) return;
  window.dispatchEvent(
    new CustomEvent<UpdatedAssetTags[]>(CANVAS_ASSET_TAGS_UPDATED_EVENT, {
      detail: [...updatedAssets],
    }),
  );
}

/** 节点上挂的资产 id —— 与 `persistFile.assetIdOf` **同一判据**（节点层优先、data 副本兜底）。 */
function nodeAssetId(node: CanvasFlowNode): string | undefined {
  if (typeof node.assetId === "string" && node.assetId.length > 0) return node.assetId;
  const mirrored = node.data?.assetId;
  return typeof mirrored === "string" && mirrored.length > 0 ? mirrored : undefined;
}

export interface ApplyAssetTagUpdatesResult {
  nodes: CanvasFlowNode[];
  /** 有没有真的改到东西——没改就不该触发保存（省一次无意义的落盘）。 */
  changed: boolean;
}

/**
 * 纯函数：把 `updatedAssets` 应用到节点表上。
 *
 * 返回**同一个数组引用**（`changed: false`）当且仅当一处都没改——
 * 调用方靠它决定要不要重新落盘。
 *
 * 判据三条，逐条可核：
 * 1. 节点**必须有自己的 `assetId`**（或 `data.assetId` 副本），且命中回执里的 id；
 * 2. 节点**必须本来就带 `data.tagIds`**（从不往这里写，我们不加新键）；
 * 3. 新旧**逐项相等就不动**（不是"长度相同"——顺序也算，回执那一份是权威）。
 */
export function applyAssetTagUpdatesToNodes(
  nodes: readonly CanvasFlowNode[],
  updatedAssets: readonly UpdatedAssetTags[],
): ApplyAssetTagUpdatesResult {
  if (updatedAssets.length === 0) return { nodes: nodes as CanvasFlowNode[], changed: false };

  const byAssetId = new Map(updatedAssets.map((asset) => [asset.id, asset.tagIds]));
  let changed = false;

  const next = nodes.map((node) => {
    const assetId = nodeAssetId(node);
    if (!assetId) return node;
    const nextTagIds = byAssetId.get(assetId);
    if (!nextTagIds) return node;

    const current = node.data?.tagIds;
    if (!Array.isArray(current)) return node; // 判据 2：本来就带这个键才动它
    const currentIds = current.filter((value): value is string => typeof value === "string");
    if (
      currentIds.length === nextTagIds.length &&
      currentIds.every((value, index) => value === nextTagIds[index])
    ) {
      return node; // 判据 3：完全一致就不改（免得白落一次盘）
    }

    changed = true;
    const data: Record<string, unknown> = { ...node.data };
    if (nextTagIds.length === 0) {
      // 一个不剩 → **摘掉这个键**，不留 `[]`（与后端 `delete metadata.tagIds` 同判据）。
      delete data.tagIds;
    } else {
      data.tagIds = [...nextTagIds];
    }
    // ⚠️ `data` 即使被摘空也**留在内存节点上**（`{}`）：React Flow 的节点组件都要读
    // `node.data`，从这个对象上摘掉它会让渲染炸。**落盘那一步自己会剪**——
    // `persistFile.prunePersistedNodeData` 对"一个键都不剩"回 `undefined`，
    // 于是文件里根本不写 `data` 这个键（`buildPersistedCanvasFile` 的 `persistedData ? … : {}`）。
    return { ...node, data };
  });

  return { nodes: changed ? next : (nodes as CanvasFlowNode[]), changed };
}

/**
 * 画布侧收听：挂一次，收到就交给 `apply`。
 *
 * `applyRef` 是为了让监听**只挂一次**——`apply` 每次渲染都是新函数，
 * 直接进依赖数组会每渲染都摘挂一遍（搜索包那份用的是 `useCallback` 稳住的 `onOpen`；
 * 这里 `apply` 由调用方决定，稳不住就在这一层稳）。
 */
export function useCanvasAssetTagSync(apply: (updatedAssets: UpdatedAssetTags[]) => void): void {
  const applyRef = useRef(apply);
  applyRef.current = apply;

  useEffect(() => {
    const handler = (event: Event): void => {
      const detail = (event as CustomEvent<UpdatedAssetTags[]>).detail;
      if (!Array.isArray(detail) || detail.length === 0) return;
      applyRef.current(detail);
    };
    window.addEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    return () => window.removeEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
  }, []);
}
