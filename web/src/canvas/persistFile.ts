/** 把 React Flow 图状态序列化回画布文档。
 *
 * 落盘不是给既有文档打补丁，而是从图**重建**：节点键按固定次序输出、`data` 按类型与
 * 资产投影表剪枝、边 `data` 只留允许的键。这样前端存回去的字节形状与后端契约一致。
 *
 * 资产投影键表的唯一事实来源是 `src/canvas/asset_projected_data_keys.json`（后端读
 * 同一份）；本文件的 `ASSET_PROJECTED_DATA_KEYS` 只做派生，**不许在代码里维护第二份
 * 列表**——两份一漂就是"保存即丢"。
 */

import assetProjectedKeyTable from "../../../src/canvas/asset_projected_data_keys.json";
import { CANVAS_VERSION, DEFAULT_EDGE_TYPE, EDGE_DATA_KEEP_KEYS } from "./constants";
import { CANVAS_MODES } from "../types/canvas";
import type {
  CanvasEdge,
  CanvasFile,
  CanvasMode,
  CanvasNode,
  CanvasNodeType,
  Position,
  Size,
} from "../types/canvas";

/** React Flow 节点 + 画布文档持久化字段的合体（RF 层多带一个 `position`）。 */
export interface PersistFlowNode {
  id: string;
  type: CanvasNodeType;
  /** React Flow 的当前视图位置。 */
  position: Position;
  /** 全 mode 位置表——落盘的权威（清洗后按原值写回）。 */
  positions: Record<string, Position>;
  size?: Size;
  sizes?: Record<string, Size>;
  assetId?: string;
  parentId?: string;
  groupId?: string;
  round?: number;
  isEmpty?: boolean;
  meta?: Record<string, unknown>;
  data?: Record<string, unknown>;
}

export interface PersistFlowEdge {
  id: string;
  source: string;
  target: string;
  type?: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
  data?: Record<string, unknown>;
}

/** 编辑会话的运行时状态，绝不落盘。 */
const TRANSIENT_DATA_KEYS = ["textRevision", "tableRevision", "assetMissing"];

/** 旧多图模型的残留键，读到就清。 */
const LEGACY_MULTI_IMAGE_DATA_KEYS = [
  "imageIds",
  "primaryImageIndex",
  "imageStatuses",
  "imageErrors",
  "history",
  "activeHistoryIndex",
  "histroy",
];

/**
 * 节点带 assetId 时从 `data` 里剪掉的键。
 *
 * 键表与四列判定表住在共享 JSON 里，后端读同一份；本文件只派生 `prune === true`
 * 的键。本版为 `prune=false` 的六个键（`prompt` / `model_id` / `params` /
 * `referenceImageIds` / `referenceVideoIds` / `referenceAudioIds`）没有权威存储，
 * 剪掉就是保存即丢。
 */
export const ASSET_PROJECTED_DATA_KEYS: readonly string[] = assetProjectedKeyTable.keys
  .filter((entry) => entry.prune === true)
  .map((entry) => entry.key);

/** 生成错误状态（这些状态下云追踪三键仍要保留）。 */
const GENERATION_ERROR_STATUSES = new Set(["error", "recoverable_error", "status_unknown"]);
const ERROR_STATE_KEPT_KEYS = new Set(["cloudTraceId", "cloudTaskId", "providerTaskId"]);

export interface SanitizePositionsResult {
  positions: Record<string, Position>;
  changed: boolean;
  repairedPositionCount: number;
}

/** 非 null 的普通对象（排除数组）。 */
function isRecord(value: unknown): value is Record<string, unknown> {
  if (value === null) return false;
  if (typeof value !== "object") return false;
  return !Array.isArray(value);
}

/** 合法的位置：普通对象且 x/y 都是有限数字。 */
function isFiniteCanvasPosition(value: unknown): value is Position {
  if (!isRecord(value)) return false;
  const xIsFinite = typeof value.x === "number" && Number.isFinite(value.x);
  const yIsFinite = typeof value.y === "number" && Number.isFinite(value.y);
  return xIsFinite && yIsFinite;
}

function sanitizeResult(
  positions: Record<string, Position>,
  changed: boolean,
  repairedPositionCount: number,
): SanitizePositionsResult {
  return { positions, changed, repairedPositionCount };
}

/** 非法位置表的统一回体：全部丢弃且标记已修复；每次新建 positions，避免共享可变对象。 */
function repairedPositionsResult(): SanitizePositionsResult {
  return sanitizeResult({}, true, 0);
}

/**
 * 清洗位置表：只留合法 mode 的有限两键位置，其余丢弃并计数。
 *
 * 全部合法且都恰好两键时**返回原对象引用**（上层据此判断"没有改动"）。
 * 带额外键的位置被收窄成 `{x, y}`，并计一次修复。
 */
export function sanitizeCanvasPositions(value: unknown): SanitizePositionsResult {
  if (!isRecord(value)) return repairedPositionsResult();
  const positionMap = value;
  const positions: Record<string, Position> = {};
  const repairState = { changed: false, repaired: 0 };
  const markRepaired = (): void => {
    repairState.changed = true;
    repairState.repaired += 1;
  };

  for (const [mode, candidatePosition] of Object.entries(positionMap)) {
    const modeIsKnown = CANVAS_MODES.includes(mode as CanvasMode);
    const positionIsValid = isFiniteCanvasPosition(candidatePosition);
    if (!modeIsKnown || !positionIsValid) {
      markRepaired();
      continue;
    }
    positions[mode] = { x: candidatePosition.x, y: candidatePosition.y };
    const hasExtraKeys = Object.keys(candidatePosition).length !== 2;
    if (hasExtraKeys) markRepaired();
  }

  if (!repairState.changed) {
    return sanitizeResult(
      positionMap as Record<string, Position>,
      false,
      0,
    );
  }
  return sanitizeResult(positions, true, repairState.repaired);
}

export interface PruneNodeDataContext {
  nodeType: CanvasNodeType;
  hasAssetId: boolean;
  hidden?: boolean;
}

/**
 * 按类型/资产投影白名单剪枝节点 `data`。
 *
 * 入参收 `unknown`（外部文档形状可能坏掉）。只在第一次删除时才拷贝源对象；一条都
 * 没删就按原值返回。全部键被删光时回 `undefined`——序列化时键消失，而不是写 `null`。
 */
export function prunePersistedNodeData(
  data: unknown,
  ctx: PruneNodeDataContext,
): Record<string, unknown> | undefined {
  if (!isRecord(data)) return undefined;
  const source = data;

  let copy: Record<string, unknown> | null = null;
  const materializeCopy = (): Record<string, unknown> => {
    copy ??= { ...source };
    return copy;
  };
  const remove = (key: string): void => {
    if (!Object.hasOwn(source, key)) return;
    delete materializeCopy()[key];
  };

  const unconditionalKeys = [
    ...TRANSIENT_DATA_KEYS,
    ...LEGACY_MULTI_IMAGE_DATA_KEYS,
    "assetId",
    "cloneOf",
  ];
  let keyIndex = 0;
  while (keyIndex < unconditionalKeys.length) {
    remove(unconditionalKeys[keyIndex]);
    keyIndex += 1;
  }

  const shouldPruneProjectedKeys = Boolean(ctx.hasAssetId);
  if (shouldPruneProjectedKeys) {
    const isErrorState = GENERATION_ERROR_STATUSES.has(String(source.status ?? ""));
    for (const key of ASSET_PROJECTED_DATA_KEYS) {
      if (isErrorState && ERROR_STATE_KEPT_KEYS.has(key)) continue;
      remove(key);
    }
  }

  const result = copy ?? source;
  const remainingKeys = Object.keys(result);
  return remainingKeys.length === 0 ? undefined : result;
}

/** 边 `data` 只留白名单键（按白名单顺序输出）。 */
function edgeIdentity(
  id: string,
  source: string,
): Pick<CanvasEdge, "id" | "source"> {
  return { id, source };
}

function edgeTarget(target: string): Pick<CanvasEdge, "target"> {
  return { target };
}

function prunePersistedEdgeData(
  data: Record<string, unknown> | undefined,
): Record<string, unknown> | undefined {
  if (data === null || typeof data !== "object") return undefined;
  let kept: Record<string, unknown> | undefined;
  let keyIndex = 0;
  while (keyIndex < EDGE_DATA_KEEP_KEYS.length) {
    const key = EDGE_DATA_KEEP_KEYS[keyIndex];
    const value = data[key];
    if (value !== undefined) {
      kept ??= {};
      kept[key] = value;
    }
    keyIndex += 1;
  }
  return kept;
}

export interface BuildPersistedCanvasFileParams {
  nodes: PersistFlowNode[];
  edges: PersistFlowEdge[];
  mode: CanvasMode;
  /** 上次落盘的文档节点（id → 节点），供 assetId 回退与群组 sizes 合并。 */
  savedNodesById: Map<string, CanvasNode>;
  previousHiddenAssetIds?: string[];
  explicitDeletedNodeIds: Set<string>;
  explicitDeletedAssetIds?: Set<string>;
}

/** 节点的 assetId：节点层优先，`data.assetId` 副本兜底；只认非空字符串。 */
function assetIdOf(node: { assetId?: string; data?: Record<string, unknown> }): string | undefined {
  if (typeof node.assetId === "string" && node.assetId.length > 0) return node.assetId;
  const mirrored = node.data?.assetId;
  return typeof mirrored === "string" && mirrored.length > 0 ? mirrored : undefined;
}

/** 群组的 sizes 合并：上次落盘 → 本次 sizes → 当前 size 覆盖当前 mode。 */
function mergeGroupSizes(
  flowNode: PersistFlowNode,
  saved: CanvasNode | undefined,
  mode: CanvasMode,
): Record<string, Size> | undefined {
  const merged: Record<string, Size> = {};
  Object.assign(merged, saved?.sizes ?? {}, flowNode.sizes ?? {});
  const currentSize = flowNode.size;
  if (currentSize !== undefined) {
    merged[mode] = { width: currentSize.width, height: currentSize.height };
  }
  const hasAnySize = Object.keys(merged).length > 0;
  return hasAnySize ? merged : undefined;
}

/** 从 RF 图重建画布文件。 */
export function buildPersistedCanvasFile(params: BuildPersistedCanvasFileParams): CanvasFile {
  const { mode, savedNodesById, previousHiddenAssetIds, explicitDeletedNodeIds } = params;

  const persistedNodes: CanvasNode[] = [];
  for (const flowNode of params.nodes) {
    const saved = savedNodesById.get(flowNode.id);
    const positions = sanitizeCanvasPositions(flowNode.positions).positions;
    const dataAssetId =
      typeof flowNode.data?.assetId === "string" && flowNode.data.assetId.length > 0
        ? flowNode.data.assetId
        : undefined;
    // assetId 解析链：data 副本 → 节点层 → 上次落盘。
    const assetId = dataAssetId ?? flowNode.assetId ?? saved?.assetId;
    const hasAssetId = assetId !== null && assetId !== undefined;
    const persistedData = flowNode.data
      ? prunePersistedNodeData(flowNode.data, {
          nodeType: flowNode.type,
          hasAssetId,
          hidden: flowNode.meta?.hidden === true,
        })
      : undefined;

    const mergedSizes =
      flowNode.type === "group" ? mergeGroupSizes(flowNode, saved, mode) : undefined;
    const groupId =
      typeof flowNode.groupId === "string" && flowNode.groupId.length > 0
        ? flowNode.groupId
        : undefined;
    const emptyFlag = flowNode.isEmpty === true;

    // 键次序是契约的一部分（会进落盘文件的字节）：只按固定次序条件展开。
    const persistedNode: CanvasNode = {
      id: flowNode.id,
      type: flowNode.type,
      positions,
      ...(flowNode.size
        ? { size: { width: flowNode.size.width, height: flowNode.size.height } }
        : {}),
      ...(mergedSizes ? { sizes: mergedSizes } : {}),
      ...(assetId != null ? { assetId } : {}),
      ...(flowNode.parentId != null ? { parentId: flowNode.parentId } : {}),
      ...(groupId !== undefined ? { groupId } : {}),
      ...(Number.isInteger(flowNode.round) ? { round: flowNode.round } : {}),
      ...(emptyFlag ? { isEmpty: emptyFlag } : {}),
      ...(flowNode.meta ? { meta: { ...flowNode.meta } } : {}),
      ...(persistedData ? { data: persistedData } : {}),
    };
    persistedNodes.push(persistedNode);
  }

  // hiddenAssetIds：被显式删除且当前不可见的资产进名单；重新可见时移除。
  const accumulatedHidden = new Set<string>(previousHiddenAssetIds ?? []);
  const visibleAssetIds = new Set<string>();
  const currentNodeIds = new Set<string>();
  let nodeIndex = 0;
  while (nodeIndex < persistedNodes.length) {
    const node = persistedNodes[nodeIndex];
    currentNodeIds.add(node.id);
    const assetId = assetIdOf(node);
    if (assetId) visibleAssetIds.add(assetId);
    nodeIndex += 1;
  }
  const hideIfInvisible = (assetId: string | undefined): void => {
    if (!assetId) return;
    if (visibleAssetIds.has(assetId)) return;
    accumulatedHidden.add(assetId);
  };
  for (const savedNode of savedNodesById.values()) {
    if (explicitDeletedNodeIds.has(savedNode.id)) {
      hideIfInvisible(assetIdOf(savedNode));
    }
  }
  (params.explicitDeletedAssetIds ?? []).forEach((deletedAssetId) => {
    hideIfInvisible(deletedAssetId);
  });
  visibleAssetIds.forEach((assetId) => {
    accumulatedHidden.delete(assetId);
  });
  currentNodeIds.forEach((nodeId) => {
    accumulatedHidden.delete(nodeId);
  });

  const persistedEdges: CanvasEdge[] = params.edges.map((edge) => {
    // RF 的 null 表示"无 handle"；文档约定是键消失。
    const normalisedSourceHandle = edge.sourceHandle ?? undefined;
    const normalisedTargetHandle = edge.targetHandle ?? undefined;
    const keptData = prunePersistedEdgeData(edge.data);
    const persistedEdge: CanvasEdge = {
      ...edgeIdentity(edge.id, edge.source),
      ...(normalisedSourceHandle !== undefined ? { sourceHandle: normalisedSourceHandle } : {}),
      ...edgeTarget(edge.target),
      ...(normalisedTargetHandle !== undefined ? { targetHandle: normalisedTargetHandle } : {}),
      type: edge.type ?? DEFAULT_EDGE_TYPE,
      ...(keptData ? { data: keptData } : {}),
    };
    return persistedEdge;
  });

  const file = {} as CanvasFile;
  file.version = CANVAS_VERSION;
  file.mode = mode;
  file.nodes = persistedNodes;
  file.edges = persistedEdges;
  if (accumulatedHidden.size > 0) {
    file.hiddenAssetIds = [...accumulatedHidden];
  }
  return file;
}
