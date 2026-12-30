/** 画布文档控制器 —— 把画布文件投影成 React Flow 图，并把图中的编辑回收成落盘文件。
 *
 * 职责边界只有四条：
 * - 读：整份文件 → 流节点/流边（位置取当前视图那一格，尺寸同步写进包装盒宽高）；
 * - 写：流图 → 落盘文件 → 防抖合并 → 持久化队列；
 * - 同步：广播帧分两条腿落地（整份重取 / 增量就地合并），两条都不许把用户草稿冲掉；
 * - 历史：快照栈的基线、提交、回卷，全部挂在这一个 hook 上（图状态的唯一权威）。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  applyEdgeChanges,
  applyNodeChanges,
  type Connection,
  type EdgeChange,
  type NodeChange,
} from "@xyflow/react";
import { buildPersistedCanvasFile, sanitizeCanvasPositions } from "./persistFile";
import type { PersistFlowEdge, PersistFlowNode } from "./persistFile";
import { orderParentsBeforeChildren } from "./groupNodes";
import { PersistSaveQueue, isCanvasSaveConflictCode } from "./saveQueue";
import type { CanvasPullAfterCreateOutcome } from "./canvasRefresh";
import { CanvasSaveError } from "../api/canvasClient";
import type { CanvasFlowEdge, CanvasFlowNode } from "./flowTypes";
import type { CanvasUpdatedBuckets } from "./canvasSocket";
import {
  DEFAULT_EDGE_TYPE,
  DELETION_INTENT_VERSION,
  EDGE_KEY_SEPARATOR,
  GROUP_FALLBACK_SIZE,
  SAVE_DEBOUNCE_MS,
} from "./constants";
import type {
  CanvasFile,
  CanvasMode,
  CanvasNode,
  SaveOptions,
  SaveResult,
  Size,
} from "../types/canvas";
import {
  applyAssetTagUpdatesToNodes,
  type UpdatedAssetTags,
} from "../tags/assetTagSync";
import {
  CanvasHistory,
  cloneCanvasGraphSnapshot,
  type CanvasGraphSnapshot,
  type HistoryBlockReason,
} from "../undo/canvasHistory";

export { type CanvasFlowEdge, type CanvasFlowNode } from "./flowTypes";

/** 保存失败在横幅那一侧要的几格：分支只看 code，文案只看 message；
 *  破坏性 409 的结构化字段按原值透出，供横幅挂 `data-*`。 */
export interface CanvasSaveConflict {
  readonly code: string | undefined;
  readonly message: string;
  readonly reason?: string;
  readonly currentNodeCount?: number;
  readonly incomingNodeCount?: number;
  /** 这一发冲突是否由「本页刚走建卡路由」把服务端版本推前导致。
   *  由 `noteCardCreated` 置真；文档与服务端对齐（套上服务端版 / 结构相同 / 保存被受理）时归假。
   *  缺席＝按别的写者处理。 */
  readonly causedByOwnCardCreate?: boolean;
}

/** 撤销/重做的一步结局：应用了／没得动／被闸挡住（挡住时把理由按原值带出）。 */
export type HistoryActionResult = "applied" | "empty" | HistoryBlockReason;

export interface CanvasDocumentClient {
  getCanvas(): Promise<CanvasFile>;
  saveCanvas(file: CanvasFile, options?: SaveOptions): Promise<SaveResult>;
  /** 采纳一帧带版本凭证的广播帧（可选：轻量替身没有传输层凭证）。 */
  adoptCanvasVersion?(version: string): void;
  /** 把手里那张凭证标记为「可能已过期」，下一次保存前先向服务端换新（可选）。 */
  markCanvasVersionStale?(): void;
}

export type CanvasDocumentStatus = "idle" | "loading" | "ready" | "error";

export interface UseCanvasDocumentOptions {
  client: CanvasDocumentClient;
  debounceMs?: number;
}

export interface CanvasDocumentController {
  nodes: CanvasFlowNode[];
  edges: CanvasFlowEdge[];
  status: CanvasDocumentStatus;
  error: Error | null;
  /** 文档当前视图；水合前为 `null`（此时任何「按 mode 改图」的动作都该被拒绝）。 */
  mode: CanvasMode | null;
  /** 读整份画布。`history` 三档：
   *  - `"reset"`（缺省）＝立基线；
   *  - `"commit"`＝套上后记一条撤销条目（用户动作走服务端再重读）；
   *  - `"replace"`＝就地替换当前条目（外部/服务端写）。 */
  load(options?: { history?: CanvasHistoryMode }): Promise<void>;
  saveError: CanvasSaveConflict | null;
  /** 「最近一次保存失败且尚未被收口」——关横幅不改变它；只有真落盘成功或
   *  套上服务端权威版才归假。卡片据此决定说不说「已保存」。 */
  lastSaveFailed: boolean;
  dismissSaveError(): void;
  /** 用户按「重新加载」：整份重读，并重置撤销基线（本地未保存改动会丢）。 */
  reloadAfterConflict(): Promise<void>;
  onNodesChange(changes: NodeChange<CanvasFlowNode>[]): void;
  onEdgesChange(changes: EdgeChange<CanvasFlowEdge>[]): void;
  onNodeDragStop(): void;
  onNodesDelete(deletedNodes: CanvasFlowNode[]): void;
  onConnect(connection: Connection): void;
  isValidConnection(connection: Pick<Connection, "source" | "target">): boolean;
  /** 再拉一次画布：内容与手里这份不同才套上，回 `true`＝变了且已套上。
   *  一个状态字段都不碰，失败直接抛（轮询/盯表口）。 */
  refreshIfChanged(options?: { history?: "replace" | "commit" }): Promise<boolean>;
  /** 跑组前的落盘闸：与 `refreshIfChanged` 同一发，但保存失败要抛。 */
  confirmCanvasDurableForRun(): Promise<void>;
  flushPending(): void;
  realignAfterServerChange(): Promise<CanvasRealignOutcome>;
  applyServerCanvasUpdate(buckets: CanvasUpdatedBuckets | null): Promise<CanvasRealignOutcome>;
  resetServerUpdateSequence(): void;
  realignError: string | null;
  retryRealign(): Promise<void>;
  getStatus(): CanvasDocumentStatus;
  applyAssetTagUpdates(updatedAssets: readonly UpdatedAssetTags[]): void;
  applyLocalNodes(nextNodes: CanvasFlowNode[]): void;
  updateNodeSize(nodeId: string, size: { width: number; height: number }): boolean;
  updateNodeData(nodeId: string, patch: Record<string, unknown>): boolean;

  // ── 撤销栈的四个口 ────────────────────────────────────────────────
  canUndo: boolean;
  canRedo: boolean;
  undo(): HistoryActionResult;
  redo(): HistoryActionResult;
  commitHistory(): void;

  // ── 用户动作窗口 ─────────────────────────────────────────────────
  beginUserAction(): void;
  endUserAction(): void;
  commitUserAction(): void;
  hasNode(nodeId: string): boolean;
  pullForUserAction(): Promise<boolean>;
  pullAfterCreate(): Promise<CanvasPullAfterCreateOutcome>;
  noteCardCreated(): void;
}

/** `load` 的三档历史语义。 */
export type CanvasHistoryMode = "reset" | "commit" | "replace";

/** 自动重取的四档结局。`"skipped"`＝这一发压根没动手（不是「没变」也不是「失败」）。 */
export type CanvasRealignOutcome = "changed" | "unchanged" | "failed" | "skipped";

/** 落盘失败时两个调用口各要一半：轮询/盯表口回 false，跑组闸直接抛。 */
type FlushFailurePolicy = "report-unchanged" | "throw";

/** 内部按原因拆开的拉取结局；出口再折回公开四档。 */
type ServerPullOutcome =
  | "changed"
  | "unchanged"
  | "skipped-stale"
  | "skipped-user-action"
  | "skipped-local-changes";

function foldPullOutcome(outcome: ServerPullOutcome): CanvasRealignOutcome {
  return outcome === "changed" || outcome === "unchanged" ? outcome : "skipped";
}

interface PendingDeletionBatch {
  operationId: string;
  nodeIds: Set<string>;
  edgeIds: Set<string>;
}

/** 内容文件的瞬时修订键：表在前、文在后（顺序稳定，签名才可跨请求比较）。 */
const REVISION_DATA_KEYS = ["tableRevision", "textRevision"] as const;

function newDeletionOperationId(): string {
  const generator = globalThis.crypto?.randomUUID;
  if (typeof generator === "function") return generator.call(globalThis.crypto);
  return `canvas-delete-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function projectNode(docNode: CanvasNode, mode: CanvasMode): CanvasFlowNode {
  const projected: CanvasFlowNode = {
    id: docNode.id,
    type: docNode.type,
    position: docNode.positions[mode] ?? { x: 0, y: 0 },
    data: (docNode.data ?? {}) as Record<string, unknown>,
    positions: sanitizeCanvasPositions(docNode.positions).positions,
  };
  if (docNode.parentId != null) projected.parentId = docNode.parentId;
  if (docNode.size) projected.size = { ...docNode.size };
  if (docNode.sizes) projected.sizes = { ...docNode.sizes };
  if (docNode.assetId) projected.assetId = docNode.assetId;
  if (docNode.groupId) projected.groupId = docNode.groupId;
  if (Number.isInteger(docNode.round)) projected.round = docNode.round;
  if (docNode.isEmpty === true) projected.isEmpty = true;
  if (docNode.meta) projected.meta = { ...docNode.meta };

  // 包装盒的显式宽高必须与盘上 `size` 同步：只给 `size` 时 React Flow 按内容自量，
  // 卡片根是 `w-full` 就会铺满整条画布。组额外先认当前视图的权威尺寸。
  const boxSize: Size | undefined =
    docNode.type === "group" ? docNode.sizes?.[mode] ?? docNode.size : docNode.size;
  if (boxSize) {
    projected.width = boxSize.width;
    projected.height = boxSize.height;
  }
  if (docNode.type === "group") {
    const groupBox: Size = boxSize ?? (GROUP_FALLBACK_SIZE as unknown as Size);
    projected.width = groupBox.width;
    projected.height = groupBox.height;
  }
  return projected;
}

function contentRevisionStamp(node: CanvasNode): string {
  const payload = node.data as Record<string, unknown> | undefined;
  return REVISION_DATA_KEYS.map((key) => {
    const value = payload?.[key];
    return typeof value === "number" ? String(value) : "";
  }).join("\u0000");
}

/** 结构指纹：节点身份/类型/资产/内容修订号 ＋ 边 id 集合。
 *  位置与尺寸刻意排除——用户边等边拖一下也会落盘，那不是外部变化。 */
function structureStamp(file: CanvasFile | null): string {
  if (file === null) return "";
  const nodeStamps = file.nodes
    .map(
      (node) =>
        `${node.id}\u0000${node.type}\u0000${node.assetId ?? ""}\u0000${contentRevisionStamp(node)}`,
    )
    .sort();
  const edgeStamps = file.edges.map((edge) => edge.id).sort();
  return JSON.stringify({ nodes: nodeStamps, edges: edgeStamps });
}

function projectEdge(docEdge: CanvasFile["edges"][number]): CanvasFlowEdge {
  const projected: CanvasFlowEdge = {
    id: docEdge.id,
    source: docEdge.source,
    target: docEdge.target,
    type: docEdge.type ?? DEFAULT_EDGE_TYPE,
    data: docEdge.data ?? {},
  };
  if (docEdge.sourceHandle !== undefined) projected.sourceHandle = docEdge.sourceHandle;
  if (docEdge.targetHandle !== undefined) projected.targetHandle = docEdge.targetHandle;
  return projected;
}

function sameJsonValue(left: unknown, right: unknown): boolean {
  return left === right || JSON.stringify(left) === JSON.stringify(right);
}

/** 只把服务端这一帧真改过的 data 键并进本地节点；弹层草稿恒归本地。 */
function mergeNodeData(
  serverBefore: CanvasNode | undefined,
  serverAfter: CanvasNode,
  local: CanvasFlowNode,
): Record<string, unknown> {
  const before = (serverBefore?.data ?? {}) as Record<string, unknown>;
  const after = (serverAfter.data ?? {}) as Record<string, unknown>;
  const localData = (local.data ?? {}) as Record<string, unknown>;
  const merged: Record<string, unknown> = { ...localData };

  for (const key of Object.keys(after)) {
    if (!(key in before) || !sameJsonValue(before[key], after[key])) {
      merged[key] = after[key];
    }
  }
  for (const key of Object.keys(before)) {
    if (!(key in after)) delete merged[key];
  }
  if ("popoverDraft" in localData) merged.popoverDraft = localData.popoverDraft;
  return merged;
}

/** 把增量桶叠进「服务端快照」（不是屏幕上的图）：算下一帧差值与保存基线的记忆。 */
function foldBucketsIntoDocument(
  document: CanvasFile,
  buckets: CanvasUpdatedBuckets,
): CanvasFile {
  const nodes = new Map(document.nodes.map((node) => [node.id, node]));
  for (const node of buckets.updatedNodes) nodes.set(node.id, node);
  for (const node of buckets.addedNodes) nodes.set(node.id, node);
  const edges = new Map(document.edges.map((edge) => [edge.id, edge]));
  for (const edgeId of buckets.removedEdgeIds) edges.delete(edgeId);
  for (const edge of buckets.addedEdges) edges.set(edge.id, edge);
  return { ...document, nodes: [...nodes.values()], edges: [...edges.values()] };
}

/** 把一条服务端节点合并进屏幕上的本地节点。
 *  结构字段以服务端为准；位置/尺寸/父子归属这类本地可能有未保存手势的格子保留本地。 */
function mergeNodeWithServerChanges(
  serverBefore: CanvasNode | undefined,
  serverAfter: CanvasNode,
  local: CanvasFlowNode,
  mode: CanvasMode,
): CanvasFlowNode {
  const serverFlow = projectNode(serverAfter, mode);
  const merged: CanvasFlowNode = {
    ...serverFlow,
    ...local,
    position: local.position ?? serverFlow.position,
    positions: local.positions ?? serverFlow.positions,
  };
  merged.type = serverFlow.type;
  if (serverFlow.assetId !== undefined) merged.assetId = serverFlow.assetId;
  if (serverFlow.isEmpty !== undefined) merged.isEmpty = serverFlow.isEmpty;
  if (serverFlow.meta !== undefined) merged.meta = serverFlow.meta;
  if (local.parentId !== undefined) merged.parentId = local.parentId;
  if (local.groupId !== undefined) merged.groupId = local.groupId;
  if (local.size !== undefined) merged.size = local.size;
  else if (serverFlow.size !== undefined) merged.size = serverFlow.size;
  const chosenSizes = local.sizes ?? serverFlow.sizes;
  if (chosenSizes !== undefined) merged.sizes = chosenSizes;
  merged.data = mergeNodeData(serverBefore, serverAfter, local);
  return merged;
}

function areBucketsEmpty(buckets: CanvasUpdatedBuckets): boolean {
  return (
    buckets.addedNodes.length === 0 &&
    buckets.addedEdges.length === 0 &&
    buckets.updatedNodes.length === 0 &&
    buckets.removedEdgeIds.length === 0
  );
}

/** 新增边的端点里，本地已知集合缺了谁（去重后按出现顺序）。 */
function danglingEndpointIds(
  edges: readonly CanvasFile["edges"][number][],
  knownNodeIds: ReadonlySet<string>,
): string[] {
  const missing = new Set<string>();
  for (const edge of edges) {
    if (!knownNodeIds.has(edge.source)) missing.add(edge.source);
    if (!knownNodeIds.has(edge.target)) missing.add(edge.target);
  }
  return [...missing];
}

function saveConflictFrom(error: Error): CanvasSaveConflict {
  if (error instanceof CanvasSaveError) {
    return {
      code: error.code,
      message: error.message,
      reason: error.reason,
      currentNodeCount: error.currentNodeCount,
      incomingNodeCount: error.incomingNodeCount,
    };
  }
  return { code: undefined, message: error.message };
}

export function useCanvasDocument(options: UseCanvasDocumentOptions): CanvasDocumentController {
  const { client, debounceMs = SAVE_DEBOUNCE_MS } = options;

  // ── 渲染态 ────────────────────────────────────────────────────────
  const [nodes, setNodes] = useState<CanvasFlowNode[]>([]);
  const [edges, setEdges] = useState<CanvasFlowEdge[]>([]);
  const [status, setStatusState] = useState<CanvasDocumentStatus>("idle");
  const statusRef = useRef<CanvasDocumentStatus>("idle");
  const [error, setError] = useState<Error | null>(null);
  const [mode, setMode] = useState<CanvasMode | null>(null);

  /** 写 status 的唯一通道：状态与同步影子一起改，回调读影子永远读到「现在」。 */
  const setStatus = useCallback(
    (
      update: CanvasDocumentStatus | ((previous: CanvasDocumentStatus) => CanvasDocumentStatus),
    ): void => {
      const resolved = typeof update === "function" ? update(statusRef.current) : update;
      statusRef.current = resolved;
      setStatusState(resolved);
    },
    [],
  );
  const getStatus = useCallback((): CanvasDocumentStatus => statusRef.current, []);

  // ── 文档与队列 ────────────────────────────────────────────────────
  const documentRef = useRef<CanvasFile | null>(null);
  const liveNodesRef = useRef<CanvasFlowNode[]>([]);
  const liveEdgesRef = useRef<CanvasFlowEdge[]>([]);
  const persistedNodesRef = useRef<Map<string, CanvasNode>>(new Map());
  const deletionBatchRef = useRef<PendingDeletionBatch | null>(null);
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveQueueRef = useRef<PersistSaveQueue | null>(null);

  // ── 快照栈 ────────────────────────────────────────────────────────
  const historyRef = useRef<CanvasHistory | null>(null);
  if (historyRef.current === null) historyRef.current = new CanvasHistory();
  const [historyVersion, setHistoryVersion] = useState(0);
  const bumpHistoryVersion = useCallback((): void => {
    setHistoryVersion((version) => version + 1);
  }, []);

  // ── 用户动作窗口（建卡那条链：帧会抢在回执前到） ──────────────────
  const actionDepthRef = useRef(0);
  const actionBaselineRef = useRef<CanvasGraphSnapshot | null>(null);
  const deferredServerChangeRef = useRef(false);

  // ── 保存/对齐的失败面 ────────────────────────────────────────────
  const [saveError, setSaveError] = useState<CanvasSaveConflict | null>(null);
  const [lastSaveFailed, setLastSaveFailed] = useState(false);
  const [realignError, setRealignError] = useState<string | null>(null);
  const lastRealignReasonRef = useRef<string | null>(null);

  // ── 「本页动过图」与「本页建过卡」两个记号 ────────────────────────
  const localMutationRef = useRef(false);
  const ownCardWriteRef = useRef(false);
  const markServerAligned = useCallback((): void => {
    ownCardWriteRef.current = false;
  }, []);

  // ── 拉取代次与帧序号水位 ──────────────────────────────────────────
  const fetchGenerationRef = useRef(0);
  const lastFrameSequenceRef = useRef<number | null>(null);

  const beginServerFetch = useCallback((): number => {
    fetchGenerationRef.current += 1;
    return fetchGenerationRef.current;
  }, []);
  const isLatestServerFetch = useCallback(
    (generation: number): boolean => generation === fetchGenerationRef.current,
    [],
  );

  /** 有本地改动、且那一笔还没确认落盘（防抖窗内 / 队列未静或上发失败）。 */
  const hasUnflushedChanges = useCallback((): boolean => {
    if (!localMutationRef.current) return false;
    if (debounceTimerRef.current !== null) return true;
    const queue = saveQueueRef.current;
    if (queue === null) return true;
    return !queue.isIdleAndClean();
  }, []);

  /** 队列错误的**最新版**处置：队列只建一次，靠 ref 取当前闭包。初值按最保守的
   *  「立横幅」处理，避免「错误先到、effect 还没刷」时静默。 */
  const queueErrorHandlerRef = useRef<(queueError: Error) => void>((queueError) => {
    setSaveError(saveConflictFrom(queueError));
    setLastSaveFailed(true);
  });

  if (saveQueueRef.current === null) {
    saveQueueRef.current = new PersistSaveQueue({
      saveCanvas: (file, saveOptions) => client.saveCanvas(file, saveOptions),
      onError: (queueError) => {
        console.error("[canvas] Failed to save canvas:", queueError);
        queueErrorHandlerRef.current(queueError);
      },
      onSuccess: () => {
        setSaveError(null);
        setLastSaveFailed(false);
        markServerAligned();
      },
    });
  }

  /** 把一份服务端文件套上：文档记忆、屏幕图、落盘基线三处一起换。 */
  const applyCanvasFile = useCallback(
    (file: CanvasFile, historyMode: CanvasHistoryMode = "replace"): void => {
      documentRef.current = file;
      setMode(file.mode);

      // 父先于子：后端建组把组追加在末尾；直接喂 React Flow 会告警且拖组不带走孩子。
      const projectedNodes = orderParentsBeforeChildren(
        file.nodes.map((docNode) => projectNode(docNode, file.mode)),
      );
      liveNodesRef.current = projectedNodes;
      liveEdgesRef.current = file.edges.map(projectEdge);
      persistedNodesRef.current = new Map(file.nodes.map((docNode) => [docNode.id, docNode]));
      setNodes(projectedNodes);
      setEdges(liveEdgesRef.current);

      // 套用即记录落盘基线：下次「先落盘再拉」在没改动时应当是 noop。
      saveQueueRef.current?.noteAppliedFile(
        buildPersistedCanvasFile({
          nodes: liveNodesRef.current as PersistFlowNode[],
          edges: liveEdgesRef.current as PersistFlowEdge[],
          mode: file.mode,
          savedNodesById: persistedNodesRef.current,
          previousHiddenAssetIds: file.hiddenAssetIds,
          explicitDeletedNodeIds: new Set(),
        }),
      );
      // 权威版到手 ⇒ 冲突封存的出口到了：作废旧待发、解除封存。
      saveQueueRef.current?.resumeAfterConflict({ discardPending: true });

      localMutationRef.current = false;
      setLastSaveFailed(false);
      markServerAligned();

      const history = historyRef.current;
      if (history === null) return;
      const snapshot: CanvasGraphSnapshot = {
        nodes: liveNodesRef.current,
        edges: liveEdgesRef.current,
      };
      if (historyMode === "reset") {
        history.reset(snapshot);
        bumpHistoryVersion();
        return;
      }
      if (historyMode === "commit") {
        if (history.commit(snapshot)) bumpHistoryVersion();
        return;
      }
      history.setCurrent(snapshot);
    },
    [bumpHistoryVersion, markServerAligned],
  );

  /** 只拉不落盘：GET 之后再过三道闸（代次 / 动作窗口 / 本地未落盘），全过才套。 */
  const fetchAndApplyServerCanvas = useCallback(
    async (guardDuringUserAction: boolean): Promise<ServerPullOutcome> => {
      const generation = beginServerFetch();
      const file = await client.getCanvas();
      // 旧响应晚到：结局归更新那一发；这里既不许 apply，也不重复记用户动作。
      if (!isLatestServerFetch(generation)) return "skipped-stale";
      if (guardDuringUserAction && actionDepthRef.current > 0) {
        deferredServerChangeRef.current = true;
        return "skipped-user-action";
      }
      // GET 在飞的一小段里用户动了手：套服务端版就是冲掉那一手。
      if (guardDuringUserAction && hasUnflushedChanges()) return "skipped-local-changes";
      if (structureStamp(file) === structureStamp(documentRef.current)) return "unchanged";
      applyCanvasFile(file, "replace");
      return "changed";
    },
    [applyCanvasFile, beginServerFetch, client, hasUnflushedChanges, isLatestServerFetch],
  );

  const realignFromServer = useCallback(async (): Promise<CanvasRealignOutcome> => {
    try {
      const pulled = await fetchAndApplyServerCanvas(true);
      lastRealignReasonRef.current = null;
      return foldPullOutcome(pulled);
    } catch (pullError) {
      lastRealignReasonRef.current =
        pullError instanceof Error ? pullError.message : String(pullError);
      console.error("[canvas] Failed to realign after a rejected save:", pullError);
      return "failed";
    }
  }, [fetchAndApplyServerCanvas]);

  /** 把一次重对齐的结局落成横幅：失败立原因；成功摘；skipped 不碰（这一发没动手）。 */
  const recordRealignOutcome = useCallback((outcome: CanvasRealignOutcome): void => {
    if (outcome === "failed") {
      setRealignError(lastRealignReasonRef.current ?? "未知错误");
      return;
    }
    if (outcome !== "skipped") setRealignError(null);
  }, []);

  const retryRealign = useCallback(async (): Promise<void> => {
    recordRealignOutcome(await realignFromServer());
  }, [realignFromServer, recordRealignOutcome]);

  /** 用户动作自己的重读：只拉不落盘，失败直接抛给调用方出声。 */
  const pullForUserAction = useCallback(async (): Promise<boolean> => {
    try {
      return (await fetchAndApplyServerCanvas(false)) === "changed";
    } catch (pullError) {
      console.error("[canvas] Failed to pull the canvas after creating a card:", pullError);
      throw pullError;
    }
  }, [fetchAndApplyServerCanvas]);

  /** 建卡链的重读：本页有未落盘改动时一个 GET 都不发、服务端版一格不套。 */
  const pullAfterCreate = useCallback(async (): Promise<CanvasPullAfterCreateOutcome> => {
    if (hasUnflushedChanges()) return "blocked-local-changes";
    let pulled: ServerPullOutcome;
    try {
      pulled = await fetchAndApplyServerCanvas(true);
    } catch (pullError) {
      console.error("[canvas] Failed to pull the canvas after creating a card:", pullError);
      throw pullError;
    }
    if (pulled === "changed") return "changed";
    if (pulled === "unchanged") {
      // 结构已同 ＝ 文档对齐（这是清除点，不是「GET 成功」）。
      markServerAligned();
      return "unchanged";
    }
    if (pulled === "skipped-local-changes") return "blocked-local-changes";
    return "skipped";
  }, [fetchAndApplyServerCanvas, hasUnflushedChanges, markServerAligned]);

  const noteCardCreated = useCallback((): void => {
    ownCardWriteRef.current = true;
  }, []);

  /** 同一次失败会惊动两处（队列 onError 与 flushAsync 拒绝）；按**错误对象本身**去重，
   *  保证「这一发失败只自动重取一次」。有新一发要出网时清空这份记忆。 */
  const realignedForRef = useRef<{ error: Error; promise: Promise<CanvasRealignOutcome> } | null>(
    null,
  );
  const realignAfterConflict = useCallback(
    (triggerError: Error): Promise<CanvasRealignOutcome> => {
      const remembered = realignedForRef.current;
      if (remembered !== null && remembered.error === triggerError) return remembered.promise;
      const started = realignFromServer();
      realignedForRef.current = { error: triggerError, promise: started };
      return started;
    },
    [realignFromServer],
  );

  /** 收到「画布变了」帧后的老路径：本页干净才整份重取；脏就按兵不动。 */
  const realignAfterServerChange = useCallback((): Promise<CanvasRealignOutcome> => {
    if (hasUnflushedChanges()) return Promise.resolve("skipped");
    if (actionDepthRef.current > 0) {
      deferredServerChangeRef.current = true;
      return Promise.resolve("skipped");
    }
    return realignFromServer().then((outcome) => {
      recordRealignOutcome(outcome);
      return outcome;
    });
  }, [hasUnflushedChanges, realignFromServer, recordRealignOutcome]);

  const resetServerUpdateSequence = useCallback((): void => {
    lastFrameSequenceRef.current = null;
  }, []);

  /** 增量帧落地：无桶/空桶/干净页走整份重取；脏页就地合并（不建条目、不发保存）。 */
  const applyServerCanvasUpdate = useCallback(
    (buckets: CanvasUpdatedBuckets | null): Promise<CanvasRealignOutcome> => {
      if (buckets === null || areBucketsEmpty(buckets)) {
        return realignAfterServerChange();
      }
      const frameSequence = buckets.sequence;
      if (frameSequence !== null) {
        const watermark = lastFrameSequenceRef.current;
        if (watermark !== null && frameSequence <= watermark) {
          return Promise.resolve("skipped");
        }
        lastFrameSequenceRef.current = frameSequence;
      }
      if (actionDepthRef.current > 0) {
        deferredServerChangeRef.current = true;
        return Promise.resolve("skipped");
      }
      if (documentRef.current === null || !hasUnflushedChanges()) {
        // 未水合看不出脏不脏；干净页面没有草稿要保 ⇒ 整份重取永远安全。
        return realignAfterServerChange();
      }

      // 落地在最后同步的一段里做：await 期间用户可能又编辑，必须从 refs 现读。
      // `serverFile` 非 null ＝ 为补端点补发过一次全量 GET（只补缺失端点，不整份套用）。
      const commitMergedGraph = (serverFile: CanvasFile | null): CanvasRealignOutcome => {
        const serverDocument = documentRef.current;
        if (serverDocument === null) return "skipped";
        const viewMode = serverDocument.mode;
        const serverBeforeById = new Map(
          serverDocument.nodes.map((node) => [node.id, node]),
        );

        const mergedNodes = new Map(liveNodesRef.current.map((node) => [node.id, node]));
        for (const incoming of buckets.addedNodes) {
          const local = mergedNodes.get(incoming.id);
          mergedNodes.set(
            incoming.id,
            local === undefined
              ? projectNode(incoming, viewMode)
              : mergeNodeWithServerChanges(
                  serverBeforeById.get(incoming.id),
                  incoming,
                  local,
                  viewMode,
                ),
          );
        }
        for (const incoming of buckets.updatedNodes) {
          const local = mergedNodes.get(incoming.id);
          mergedNodes.set(
            incoming.id,
            local === undefined
              ? projectNode(incoming, viewMode)
              : mergeNodeWithServerChanges(
                  serverBeforeById.get(incoming.id),
                  incoming,
                  local,
                  viewMode,
                ),
          );
        }

        // 桶不自包含时补端点：只补「并完桶仍不在本地图里」的，且只认全量 GET 里有的。
        if (serverFile !== null) {
          const fetchedById = new Map(serverFile.nodes.map((node) => [node.id, node]));
          const unresolved = danglingEndpointIds(
            buckets.addedEdges,
            new Set(mergedNodes.keys()),
          );
          for (const nodeId of unresolved) {
            const fetched = fetchedById.get(nodeId);
            if (fetched === undefined) continue;
            mergedNodes.set(nodeId, projectNode(fetched, viewMode));
          }
        }

        const mergedEdges = new Map(liveEdgesRef.current.map((edge) => [edge.id, edge]));
        for (const edgeId of buckets.removedEdgeIds) mergedEdges.delete(edgeId);
        const unresolvedEdgeIds: string[] = [];
        for (const incoming of buckets.addedEdges) {
          if (!mergedNodes.has(incoming.source) || !mergedNodes.has(incoming.target)) {
            unresolvedEdgeIds.push(incoming.id);
            continue; // 悬空边绝不进 UI / 保存载荷
          }
          mergedEdges.set(incoming.id, projectEdge(incoming));
        }
        if (unresolvedEdgeIds.length > 0) {
          console.error(
            "[canvas] Server edges dropped: endpoint nodes unresolved after full refetch:",
            unresolvedEdgeIds,
          );
        }

        const nextNodes = orderParentsBeforeChildren([...mergedNodes.values()]);
        const nextEdges = [...mergedEdges.values()];
        liveNodesRef.current = nextNodes;
        liveEdgesRef.current = nextEdges;
        setNodes(nextNodes);
        setEdges(nextEdges);

        // 服务端快照同步这一帧桶；补端点那一发以刚拉回的全量为底更准。
        const nextDocument = foldBucketsIntoDocument(serverFile ?? serverDocument, buckets);
        documentRef.current = nextDocument;
        persistedNodesRef.current = new Map(
          nextDocument.nodes.map((node) => [node.id, node]),
        );

        // 凭证跟着帧走：帧版本只当已知值，不当可信终值；两条腿合并成一条——
        // 有版本就采纳（刷新失败时还有个像样值），并**总是**标记可能过期（保存前换发）。
        // 两种安全边不采纳也不标：补端点那一发已经 GET 过（帧版本可能更旧）；
        // 悬空边没并全（内容与盘上不一致，不许声称已对齐）。
        if (serverFile === null && unresolvedEdgeIds.length === 0) {
          const frameVersion = buckets.version;
          if (typeof frameVersion === "string" && frameVersion !== "") {
            client.adoptCanvasVersion?.(frameVersion);
          }
          client.markCanvasVersionStale?.();
        }

        historyRef.current?.setCurrent({ nodes: nextNodes, edges: nextEdges });
        return "changed";
      };

      // 先判「这一帧桶并完之后端点还缺谁」；一个不缺就常规增量，一次 GET 都不发。
      const knownNodeIds = new Set(liveNodesRef.current.map((node) => node.id));
      for (const node of buckets.addedNodes) knownNodeIds.add(node.id);
      for (const node of buckets.updatedNodes) knownNodeIds.add(node.id);
      const missingEndpointIds = danglingEndpointIds(buckets.addedEdges, knownNodeIds);
      if (missingEndpointIds.length === 0) {
        return Promise.resolve(commitMergedGraph(null));
      }

      // 缺端点 ⇒ 增量记忆不完整 ⇒ 补一发全量 GET，只补缺的端点节点。
      // 不领拉取代次：本发只取端点、不整份套用；领代次会把用户手点「重新加载」判成过期。
      return client.getCanvas().then(
        (serverFile): CanvasRealignOutcome => {
          if (actionDepthRef.current > 0) {
            deferredServerChangeRef.current = true;
            return "skipped";
          }
          return commitMergedGraph(serverFile);
        },
        (fetchError): CanvasRealignOutcome => {
          console.error("[canvas] Failed to fetch canvas for missing edge endpoints:", fetchError);
          return commitMergedGraph(null);
        },
      );
    },
    [client, hasUnflushedChanges, realignAfterServerChange],
  );

  /** 开窗：嵌套计数；只最外一层抓动作基线（一个动作一条撤销条目）。 */
  const beginUserAction = useCallback((): void => {
    actionDepthRef.current += 1;
    if (actionBaselineRef.current === null) {
      actionBaselineRef.current = cloneCanvasGraphSnapshot({
        nodes: liveNodesRef.current,
        edges: liveEdgesRef.current,
      });
    }
  }, []);

  /** 关窗：归零时清基线；窗口内若按过广播，补发一发重对齐（失败由那一路自己记）。 */
  const endUserAction = useCallback((): void => {
    if (actionDepthRef.current <= 0) return;
    actionDepthRef.current -= 1;
    if (actionDepthRef.current !== 0) return;
    actionBaselineRef.current = null;
    if (!deferredServerChangeRef.current) return;
    deferredServerChangeRef.current = false;
    void realignAfterServerChange();
  }, [realignAfterServerChange]);

  /** 队列失败 → 横幅数据：冲突码 + 本页刚建卡 ⇒ 标 own-card 上下文；其余保持原值。 */
  const toQueueConflict = useCallback((queueError: Error): CanvasSaveConflict => {
    const conflict = saveConflictFrom(queueError);
    const code = queueError instanceof CanvasSaveError ? queueError.code : undefined;
    return isCanvasSaveConflictCode(code) && ownCardWriteRef.current
      ? { ...conflict, causedByOwnCardCreate: true }
      : conflict;
  }, []);

  /** 分档处置：冲突且本页干净 ⇒ 自动重取一次（成功不弹横幅）；其余维持横幅。 */
  const handleQueueError = useCallback(
    (queueError: Error): void => {
      const code = queueError instanceof CanvasSaveError ? queueError.code : undefined;
      if (isCanvasSaveConflictCode(code) && !hasUnflushedChanges()) {
        void realignAfterConflict(queueError).then((outcome) => {
          if (outcome === "changed") {
            setLastSaveFailed(false);
            return;
          }
          setSaveError(toQueueConflict(queueError));
          setLastSaveFailed(true);
        });
        return;
      }
      setSaveError(toQueueConflict(queueError));
      setLastSaveFailed(true);
    },
    [hasUnflushedChanges, realignAfterConflict, toQueueConflict],
  );

  // 队列只建一次 ⇒ 每次渲染把最新一版处置刷进 ref。
  useEffect(() => {
    queueErrorHandlerRef.current = handleQueueError;
  });

  const load = useCallback(
    async (loadOptions?: { history?: CanvasHistoryMode }): Promise<void> => {
      setStatus("loading");
      setError(null);
      // 整份权威重读 ⇒ 早于它的增量帧都不该再合并。
      lastFrameSequenceRef.current = null;
      const generation = beginServerFetch();
      try {
        const file = await client.getCanvas();
        if (!isLatestServerFetch(generation)) {
          // 旧体不许 apply；但 status 不许死在 loading（更新那一发可能只套图、不碰状态）。
          setStatus((previous) => (previous === "loading" ? "ready" : previous));
          return;
        }
        applyCanvasFile(file, loadOptions?.history ?? "reset");
        setStatus("ready");
        setRealignError(null);
      } catch (loadError) {
        if (!isLatestServerFetch(generation)) {
          setStatus((previous) => (previous === "loading" ? "ready" : previous));
          return;
        }
        const wrapped =
          loadError instanceof Error ? loadError : new Error(String(loadError));
        setError(wrapped);
        setStatus("error");
      }
    },
    [applyCanvasFile, beginServerFetch, client, isLatestServerFetch],
  );

  /** 「先落盘、再拉」的共用实现：两个口只有落盘失败的报法不同。 */
  const refreshCanvasAfterFlush = useCallback(
    async (
      refreshOptions: { history?: "replace" | "commit" } | undefined,
      failurePolicy: FlushFailurePolicy,
    ): Promise<boolean> => {
      // 先把手头编辑落盘：不落盘直接套服务端版会把防抖窗/在飞保存里的改动冲掉。
      buildAndEnqueue();
      try {
        await saveQueueRef.current?.flushAsync();
      } catch (flushError) {
        // 被栅栏拒且本页干净 ⇒ 没有东西要保护，直接自动重取盘上那份。
        if (
          flushError instanceof CanvasSaveError &&
          isCanvasSaveConflictCode(flushError.code) &&
          !hasUnflushedChanges()
        ) {
          const realignOutcome = await realignAfterConflict(flushError);
          if (
            failurePolicy === "throw" &&
            realignOutcome !== "changed" &&
            realignOutcome !== "unchanged"
          ) {
            throw flushError;
          }
          return realignOutcome === "changed";
        }
        // 其余落盘失败：保留本地态；跑组闸必须抛（没存上不许放行）。
        if (failurePolicy === "throw") throw flushError;
        return false;
      }
      const generation = beginServerFetch();
      const file = await client.getCanvas();
      if (!isLatestServerFetch(generation)) return false;
      if (structureStamp(file) === structureStamp(documentRef.current)) return false;
      applyCanvasFile(file, refreshOptions?.history ?? "replace");
      return true;
      // eslint-disable-next-line react-hooks/exhaustive-deps -- buildAndEnqueue 是函数声明（提升）
    },
    [
      applyCanvasFile,
      beginServerFetch,
      client,
      hasUnflushedChanges,
      isLatestServerFetch,
      realignAfterConflict,
    ],
  );

  const refreshIfChanged = useCallback(
    (refreshOptions?: { history?: "replace" | "commit" }): Promise<boolean> =>
      refreshCanvasAfterFlush(refreshOptions, "report-unchanged"),
    [refreshCanvasAfterFlush],
  );

  const confirmCanvasDurableForRun = useCallback(async (): Promise<void> => {
    await refreshCanvasAfterFlush(undefined, "throw");
  }, [refreshCanvasAfterFlush]);

  const scheduleSave = useCallback((): void => {
    // 本地改动的唯一漏斗：记号在这里置真；归假只有套上权威版那一处。
    localMutationRef.current = true;
    if (debounceTimerRef.current !== null) {
      clearTimeout(debounceTimerRef.current);
    }
    debounceTimerRef.current = setTimeout(() => {
      debounceTimerRef.current = null;
      buildAndEnqueue();
    }, debounceMs);
  }, [debounceMs]);

  // ── 撤销栈 ────────────────────────────────────────────────────────
  const snapshotGraph = useCallback(
    (): CanvasGraphSnapshot => ({ nodes: liveNodesRef.current, edges: liveEdgesRef.current }),
    [],
  );

  const commitHistory = useCallback((): void => {
    if (historyRef.current?.commit(snapshotGraph())) bumpHistoryVersion();
  }, [bumpHistoryVersion, snapshotGraph]);

  const commitUserAction = useCallback((): void => {
    const history = historyRef.current;
    if (history === null) return;
    const baseline = actionBaselineRef.current;
    const after = snapshotGraph();
    if (baseline === null) {
      if (history.commit(after)) bumpHistoryVersion();
      return;
    }
    if (history.commitFromBase(baseline, after)) bumpHistoryVersion();
  }, [bumpHistoryVersion, snapshotGraph]);

  const hasNode = useCallback((nodeId: string): boolean => {
    return liveNodesRef.current.some((node) => node.id === nodeId);
  }, []);

  /** 取当前删除举证批次（没有就建）：删除/回卷三条路共用，批次只随一次快照消费。 */
  const ensureDeletionBatch = useCallback((): PendingDeletionBatch => {
    const existing = deletionBatchRef.current;
    if (existing !== null) return existing;
    const created: PendingDeletionBatch = {
      operationId: newDeletionOperationId(),
      nodeIds: new Set<string>(),
      edgeIds: new Set<string>(),
    };
    deletionBatchRef.current = created;
    return created;
  }, []);

  /** 回卷落地：换图、把消失的节点/边记进删除举证、按常规落盘。 */
  const applyHistoryState = useCallback(
    (snapshot: CanvasGraphSnapshot): void => {
      const beforeNodeIds = liveNodesRef.current.map((node) => node.id);
      const beforeEdgeIds = liveEdgesRef.current.map((edge) => edge.id);
      const nextNodes = orderParentsBeforeChildren(snapshot.nodes);
      const afterNodeIds = new Set(nextNodes.map((node) => node.id));
      const afterEdgeIds = new Set(snapshot.edges.map((edge) => edge.id));
      liveNodesRef.current = nextNodes;
      liveEdgesRef.current = snapshot.edges;
      setNodes(nextNodes);
      setEdges(snapshot.edges);

      const droppedNodeIds = beforeNodeIds.filter((id) => !afterNodeIds.has(id));
      const droppedEdgeIds = beforeEdgeIds.filter((id) => !afterEdgeIds.has(id));
      if (droppedNodeIds.length > 0 || droppedEdgeIds.length > 0) {
        const batch = ensureDeletionBatch();
        for (const id of droppedNodeIds) batch.nodeIds.add(id);
        for (const id of droppedEdgeIds) batch.edgeIds.add(id);
      }
      scheduleSave();
    },
    [ensureDeletionBatch, scheduleSave],
  );

  const stepHistory = useCallback(
    (direction: "undo" | "redo"): HistoryActionResult => {
      const history = historyRef.current;
      if (history === null) return "empty";
      const current = snapshotGraph();
      const outcome = direction === "undo" ? history.undo(current) : history.redo(current);
      if (outcome.kind === "state") {
        applyHistoryState(outcome.snapshot);
        bumpHistoryVersion();
        return "applied";
      }
      return outcome.kind === "blocked" ? outcome.reason : "empty";
    },
    [applyHistoryState, bumpHistoryVersion, snapshotGraph],
  );

  const undo = useCallback((): HistoryActionResult => stepHistory("undo"), [stepHistory]);
  const redo = useCallback((): HistoryActionResult => stepHistory("redo"), [stepHistory]);

  /** 删除的两发（边在前、节点在后，同一同步块）合成一条撤销条目：微任务里提交。 */
  const removalCommitScheduledRef = useRef(false);
  const scheduleRemovalCommit = useCallback((): void => {
    if (removalCommitScheduledRef.current) return;
    removalCommitScheduledRef.current = true;
    queueMicrotask(() => {
      removalCommitScheduledRef.current = false;
      commitHistory();
    });
  }, [commitHistory]);

  const applyAssetTagUpdates = useCallback(
    (updatedAssets: readonly UpdatedAssetTags[]): void => {
      const result = applyAssetTagUpdatesToNodes(liveNodesRef.current, updatedAssets);
      if (!result.changed) return;
      liveNodesRef.current = result.nodes;
      setNodes(result.nodes);
      scheduleSave();
    },
    [scheduleSave],
  );

  /** 本地改节点表的唯一通道：换 ref + 换 state + 排队；可选记一条撤销条目。 */
  const applyNodesLocally = useCallback(
    (nextNodes: CanvasFlowNode[], flags?: { commit?: boolean }): void => {
      liveNodesRef.current = nextNodes;
      setNodes(nextNodes);
      scheduleSave();
      if (flags?.commit === true) commitHistory();
    },
    [commitHistory, scheduleSave],
  );

  const applyLocalNodes = useCallback(
    (nextNodes: CanvasFlowNode[]): void => {
      applyNodesLocally(nextNodes, { commit: true });
    },
    [applyNodesLocally],
  );

  const updateNodeSize = useCallback(
    (nodeId: string, size: { width: number; height: number }): boolean => {
      if (
        !Number.isFinite(size.width) ||
        !Number.isFinite(size.height) ||
        size.width <= 0 ||
        size.height <= 0
      ) {
        return false;
      }
      const nodesNow = liveNodesRef.current;
      const index = nodesNow.findIndex((node) => node.id === nodeId);
      if (index < 0) return false;
      const target = nodesNow[index];
      const rounded = {
        width: Math.round(size.width),
        height: Math.round(size.height),
      };
      const nextNodes = [...nodesNow];
      nextNodes[index] = {
        ...target,
        size: rounded,
        width: rounded.width,
        height: rounded.height,
      };
      if (target.type === "group" && mode) {
        nextNodes[index].sizes = { ...(target.sizes ?? {}), [mode]: rounded };
      }
      applyNodesLocally(nextNodes, { commit: true });
      return true;
    },
    [applyNodesLocally, mode],
  );

  const updateNodeData = useCallback(
    (nodeId: string, patch: Record<string, unknown>): boolean => {
      if (patch === null || typeof patch !== "object" || Array.isArray(patch)) return false;
      const nodesNow = liveNodesRef.current;
      const index = nodesNow.findIndex((node) => node.id === nodeId);
      if (index < 0) return false;
      const target = nodesNow[index];
      const nextNodes = [...nodesNow];
      nextNodes[index] = { ...target, data: { ...(target.data ?? {}), ...patch } };
      applyNodesLocally(nextNodes, { commit: true });
      return true;
    },
    [applyNodesLocally],
  );

  /** 组装并入队一份落盘文件。未水合或冲突封存期间一律不出网（删除举证留到明确出口）。 */
  function buildAndEnqueue(): void {
    const document = documentRef.current;
    if (!document) return;
    if (saveQueueRef.current?.isBlocked()) return;

    // 有新一发要出网 ⇒ 上一发失败触发的「已自动重取」记忆作废。
    realignedForRef.current = null;

    const batch = deletionBatchRef.current;
    const currentNodeIds = new Set(liveNodesRef.current.map((node) => node.id));
    const currentEdgeIds = new Set(liveEdgesRef.current.map((edge) => edge.id));
    // 批次 ∩「当前图里已不存在」＝真正被删的（防跨保存重复计数）。
    const removedNodeIds = batch
      ? [...batch.nodeIds].filter((nodeId) => !currentNodeIds.has(nodeId))
      : [];
    const removedEdgeIds = batch
      ? [...batch.edgeIds].filter((edgeId) => !currentEdgeIds.has(edgeId))
      : [];

    const file = buildPersistedCanvasFile({
      nodes: liveNodesRef.current as PersistFlowNode[],
      edges: liveEdgesRef.current as PersistFlowEdge[],
      mode: document.mode,
      savedNodesById: persistedNodesRef.current,
      previousHiddenAssetIds: document.hiddenAssetIds,
      explicitDeletedNodeIds: new Set(removedNodeIds),
    });

    let saveOptions: SaveOptions | undefined;
    if (removedNodeIds.length > 0 || removedEdgeIds.length > 0) {
      saveOptions = {
        deletionIntent: {
          version: DELETION_INTENT_VERSION,
          operationId: batch?.operationId ?? newDeletionOperationId(),
          removedNodeIds,
          removedEdgeIds,
        },
      };
    }

    // 批次随快照一起消费。
    deletionBatchRef.current = null;
    persistedNodesRef.current = new Map(file.nodes.map((node) => [node.id, node]));
    saveQueueRef.current?.enqueue(file, {}, saveOptions);
  }

  const onNodesChange = useCallback(
    (changes: NodeChange<CanvasFlowNode>[]): void => {
      // 先读 ref、算完写回：微任务里的删除提交要读已落地的图。
      const previous = liveNodesRef.current;
      const next = applyNodeChanges(changes, previous) as CanvasFlowNode[];
      const previousById = new Map(previous.map((node) => [node.id, node]));
      const currentMode = documentRef.current?.mode;
      let hasRemoval = false;

      for (const change of changes) {
        if (change.type === "remove") {
          hasRemoval = true;
          continue;
        }
        if (change.type === "add") continue;
        const target = next.find((node) => node.id === change.id);
        if (!target) continue;
        if (change.type === "position" && change.position && currentMode) {
          // 拖动只改当前视图那一格；其余视图的位置保持不变。
          const previousPositions = previousById.get(change.id)?.positions ?? {};
          target.positions = {
            ...previousPositions,
            [currentMode]: { x: target.position.x, y: target.position.y },
          };
        }
        if (change.type === "dimensions" && change.dimensions) {
          // 尺寸回写**不**算本地改动：它是 React Flow 的测量结果，不调 scheduleSave。
          // 这一格是「服务端直写后，本页与盘上分叉」判据的承重前提；改成落盘会把
          // 「无未保存改动」那一档误判成脏页，自动对齐那一路就静默失效。
          target.size = { width: change.dimensions.width, height: change.dimensions.height };
          if (target.type === "group" && currentMode) {
            target.sizes = { ...(target.sizes ?? {}), [currentMode]: target.size };
          }
        }
      }

      liveNodesRef.current = next;
      setNodes(next);
      if (hasRemoval) {
        scheduleSave();
        scheduleRemovalCommit();
      }
    },
    [scheduleRemovalCommit, scheduleSave],
  );

  const onEdgesChange = useCallback(
    (changes: EdgeChange<CanvasFlowEdge>[]): void => {
      const previous = liveEdgesRef.current;
      const next = applyEdgeChanges(changes, previous) as CanvasFlowEdge[];
      liveEdgesRef.current = next;
      setEdges(next);
      let hasRemoval = false;
      for (const change of changes) {
        if (change.type !== "remove") continue;
        hasRemoval = true;
        ensureDeletionBatch().edgeIds.add(change.id);
      }
      if (hasRemoval) {
        scheduleSave();
        scheduleRemovalCommit();
      }
    },
    [ensureDeletionBatch, scheduleRemovalCommit, scheduleSave],
  );

  const onNodeDragStop = useCallback((): void => {
    scheduleSave();
    // 拖动松手＝一条条目（拖动过程本身不提交）。
    commitHistory();
  }, [commitHistory, scheduleSave]);

  const onNodesDelete = useCallback((deletedNodes: CanvasFlowNode[]): void => {
    const batch = ensureDeletionBatch();
    for (const node of deletedNodes) batch.nodeIds.add(node.id);
  }, [ensureDeletionBatch]);

  const isValidConnection = useCallback(
    (connection: Pick<Connection, "source" | "target">): boolean => {
      // 四条：必须有目标、禁自连、禁重复边、禁 group 端点。
      if (!connection.target || connection.source === connection.target) return false;
      const wanted = `${connection.source}${EDGE_KEY_SEPARATOR}${connection.target}`;
      const duplicated = liveEdgesRef.current.some(
        (edge) => `${edge.source}${EDGE_KEY_SEPARATOR}${edge.target}` === wanted,
      );
      if (duplicated) return false;
      const byId = new Map(liveNodesRef.current.map((node) => [node.id, node]));
      if (byId.get(connection.source)?.type === "group") return false;
      if (byId.get(connection.target)?.type === "group") return false;
      return true;
    },
    [],
  );

  const onConnect = useCallback(
    (connection: Connection): void => {
      if (!isValidConnection(connection)) return;
      const created: CanvasFlowEdge = {
        id: `${connection.source}${EDGE_KEY_SEPARATOR}${connection.target}`,
        source: connection.source,
        target: connection.target,
        type: DEFAULT_EDGE_TYPE,
        data: {},
      };
      if (connection.sourceHandle) created.sourceHandle = connection.sourceHandle;
      if (connection.targetHandle) created.targetHandle = connection.targetHandle;
      const next = [...liveEdgesRef.current, created];
      liveEdgesRef.current = next;
      setEdges(next);
      scheduleSave();
      commitHistory();
    },
    [commitHistory, isValidConnection, scheduleSave],
  );

  const flushPending = useCallback((): void => {
    saveQueueRef.current?.flushPendingNow();
  }, []);

  // 卸载时清防抖计时器；挂起中的队列不等待。
  useEffect(() => {
    return () => {
      if (debounceTimerRef.current !== null) {
        clearTimeout(debounceTimerRef.current);
      }
    };
  }, []);

  // 关页/刷新前把挂起编辑同步直发：先入队再直发（否则直发的是空队列）。
  useEffect(() => {
    const onBeforeUnload = (): void => {
      buildAndEnqueue();
      saveQueueRef.current?.flushPendingNow();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, []);

  const dismissSaveError = useCallback((): void => {
    setSaveError(null);
  }, []);

  const reloadAfterConflict = useCallback(async (): Promise<void> => {
    setSaveError(null);
    await load();
  }, [load]);

  // canUndo/canRedo 渲染期现算：闸要看当前图；historyVersion 是栈变动的重渲信号。
  const canUndo = useMemo(
    () =>
      historyRef.current?.canUndo({ nodes: liveNodesRef.current, edges: liveEdgesRef.current }) ??
      false,
    [historyVersion, nodes, edges],
  );
  const canRedo = useMemo(
    () =>
      historyRef.current?.canRedo({ nodes: liveNodesRef.current, edges: liveEdgesRef.current }) ??
      false,
    [historyVersion, nodes, edges],
  );

  return {
    nodes,
    edges,
    status,
    error,
    mode,
    load,
    saveError,
    lastSaveFailed,
    dismissSaveError,
    reloadAfterConflict,
    onNodesChange,
    onEdgesChange,
    onNodeDragStop,
    onNodesDelete,
    onConnect,
    isValidConnection,
    refreshIfChanged,
    confirmCanvasDurableForRun,
    flushPending,
    realignAfterServerChange,
    applyServerCanvasUpdate,
    resetServerUpdateSequence,
    realignError,
    retryRealign,
    getStatus,
    applyAssetTagUpdates,
    applyLocalNodes,
    updateNodeData,
    updateNodeSize,
    canUndo,
    canRedo,
    undo,
    redo,
    commitHistory,
    beginUserAction,
    endUserAction,
    commitUserAction,
    hasNode,
    pullForUserAction,
    pullAfterCreate,
    noteCardCreated,
  };
}
