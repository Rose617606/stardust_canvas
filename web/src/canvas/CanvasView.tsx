/** 画布视图 —— 把文档控制器接到 React Flow，并承载画布级的建卡、建组、撤销与提示。
 *
 * 这一层只做「接线与编排」：数据投影、落盘、撤销栈都在 `useCanvasDocument` 里；
 * 建卡/建组的传输面由 props 注入（缺省自建，见各 memo 的理由）。
 * React Flow 的节点组件拿不到 controller，所以写入与刷新走 context 注入。
 */

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  Background,
  MiniMap,
  ReactFlowProvider,
  SelectionMode,
  useStore,
  type EdgeTypes,
} from "@xyflow/react";
import { useCanvasDocument, type CanvasDocumentClient } from "./useCanvasDocument";
import { syncWorkspaceCacheTag } from "../api/workspaceTag";
import { isCanvasSaveConflictCode } from "./saveQueue";
import {
  CanvasCreateRefreshProvider,
  CanvasRefreshProvider,
  CanvasRunGateProvider,
  type CanvasCreateRefresh,
  type CanvasRefreshFn,
  type CanvasRunGateFn,
} from "./canvasRefresh";
import { NodeDataWriteProvider } from "./nodeDataWrite";
import { NodeSizeWriteProvider } from "./nodeSizeWrite";
import { CanvasSaveStatusProvider } from "./canvasSaveStatus";
import {
  DEFAULT_GATEWAY_URL,
  HEADER_HIDE_ZOOM_THRESHOLD,
  NEW_TEXT_NODE_CONTENT,
  NODE_HEADERS_HIDDEN_CLASS,
  resolveGatewayBaseUrl,
} from "./constants";
import {
  CANVAS_UPDATED_MESSAGE_TYPE,
  CanvasSocket,
  parseCanvasUpdatedBuckets,
  resolveCanvasSocketUrl,
} from "./canvasSocket";
import {
  GENERATION_ARRIVAL_EDGE_CLASS,
  GENERATION_ARRIVAL_MS,
  GENERATION_ARRIVAL_NODE_CLASS,
  detectGenerationArrival,
  prefersReducedMotion,
} from "./generationArrival";
import "./generationArrival.css";
import { AgentChatSidebar } from "../chat/AgentChatSidebar";
import type { NodeRegistry } from "./NodeRegistry";
import { createMediaLibrary, type MediaLibrary } from "../upload/mediaLibrary";
import type { MediaAssetOption, MediaKind } from "../upload/mediaKinds";
import { createBlankMediaNode } from "./blankMediaNode";
import { CanvasPaneDoubleClick } from "./CanvasPaneDoubleClick";
import { AddNodeMenu, type MenuView } from "./AddNodeMenu";
import { createNodeOpsClient, type NodeOpsClient } from "../nodes/nodeOpsApi";
import { groupSelectedNodes, resolveGroupRunTarget, type LocalGroupOutcome } from "./groupNodes";
import {
  resolveCanvasPaneMenuState,
  resolveGroupActionState,
  resolveNodeGroupMenuState,
} from "./canvasMenuState";
import { GroupToolbar } from "./GroupToolbar";
import {
  ExecuteGroupError,
  useExecuteGroupClient,
  type ExecuteGroupResult,
} from "../nodes/groupExecutionApi";
import { plainFailureCopy } from "./errorCopy";
import { NodeContextMenu } from "./NodeContextMenu";
import { Button } from "../components/ui/button";
import type { CanvasFlowNode } from "./flowTypes";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient, WorkflowOption } from "./generationTaskApi";
import { CanvasFocusBridge } from "../search/CanvasFocusBridge";
import { HomeQuickStartBridge, type HomeQuickStartRequest } from "./HomeQuickStartBridge";
import { CanvasToolDock, type CanvasToolDockAddNodeMenuRequest } from "./CanvasToolDock";
import type { CanvasInteractionMode } from "./canvasToolDockConstants";
import { CanvasFlowWithAlignment } from "./CanvasFlowWithAlignment";
import { useCanvasAssetTagSync } from "../tags/assetTagSync";
import { CanvasPaneMenu } from "./CanvasPaneMenu";
import { historyBlockedText } from "../undo/undoConstants";
import type { HistoryBlockReason } from "../undo/canvasHistory";
import {
  OutpaintModeOverlay,
  OutpaintModeProvider,
  type OutpaintModeContextValue,
  type OutpaintModeRequest,
} from "../edit/OutpaintModeOverlay";
import {
  RegionSelectOverlay,
  RegionSelectProvider,
  type RegionSelectContextValue,
  type RegionSelectRequest,
} from "../edit/RegionSelectOverlay";

/** 由选中节点出发的边挂这个类名（样式表按它换描边色）；改名要同步改样式表。 */
const SELECTED_SOURCE_EDGE_CLASS = "edge-from-selected-node";

/** 桌面键盘三态模式的快捷键表（只在无修饰键时查）。 */
const INTERACTION_MODE_BY_KEY: ReadonlyMap<string, CanvasInteractionMode> = new Map([
  ["v", "select"],
  ["b", "box"],
  ["h", "hand"],
]);

/** 属于「输入控件」的标签名；contenteditable 另判。 */
const TYPING_TAG_NAMES: ReadonlySet<string> = new Set(["INPUT", "TEXTAREA"]);

/** 「跑这一组」的一发结果（三档互斥）。 */
type GroupRunOutcome =
  | { kind: "started"; message: string }
  | { kind: "noop"; message: string }
  | { kind: "failed"; message: string };

/** 读一个可能缺席的计数：缺席返回 null（0 是「确实一个都没有」的具体断言，不许冒充）。 */
function optionalCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** 200 回执翻成人话。完成语义只到「执行开跑」，产物回画布以画布更新为准。 */
function runResultMessage(result: ExecuteGroupResult): GroupRunOutcome {
  const skipped = optionalCount(result.skipped?.nonExecutableCount);
  const skippedNote = skipped !== null && skipped > 0 ? `，跳过 ${skipped} 个不可执行的` : "";
  if (!result.noop) {
    const nodes = optionalCount(result.executableCount);
    const layers = optionalCount(result.totalLayers);
    const counts = nodes === null || layers === null ? "" : `：共 ${nodes} 个节点 / ${layers} 层`;
    return {
      kind: "started",
      message: `已开跑${counts}${skippedNote}；产物回画布以画布更新为准。`,
    };
  }
  const totalChildren = optionalCount(result.totalChildren);
  if (totalChildren === null) {
    return { kind: "noop", message: `这一组没有可执行的节点${skippedNote}。` };
  }
  if (totalChildren === 0) {
    return { kind: "noop", message: "这一组是空的 —— 没有可执行的节点。" };
  }
  return {
    kind: "noop",
    message: `这一组没有可重新执行的节点（${totalChildren} 个子节点全被跳过）${skippedNote}。`,
  };
}

/** 失败说人话：后端原始文案不上屏，统一走 `errorCopy` 那张映射表。 */
function runFailureMessage(error: unknown): string {
  if (error instanceof ExecuteGroupError) {
    return `跑不起来：${plainFailureCopy({
      status: error.status,
      code: error.code,
      message: error.message,
    })}`;
  }
  return `跑不起来：${plainFailureCopy({
    message: error instanceof Error ? error.message : String(error),
  })}`;
}

/** 建组没成的三种下场各一句话（不静默：没动静与没做成必须分得开）。 */
function groupRejectionMessage(outcome: Exclude<LocalGroupOutcome, { kind: "created" }>): string {
  if (outcome.kind === "nothing-to-group") {
    return "没有可建的：选中的节点里能进组的不到两个（已经在别的组里的不算）。";
  }
  if (outcome.kind === "merge-unsupported") {
    return "本版只做建组：选中里有组，并组（把节点并进已有组）还没做——画布没动。";
  }
  if (outcome.kind === "incomplete-positions") {
    return `当前视图下这几个节点还没有坐标，建不了组：${outcome.missingNodeIds.join("、")}。`;
  }
  // 联合已穷尽；这一行只为满足返回类型（运行时到不了）。
  const unreachable: never = outcome;
  return unreachable;
}

/** 键盘目标是不是输入控件或可编辑区域（这类目标里的按键归它自己）。 */
function isTypingTarget(target: unknown): boolean {
  if (target === null || !(target instanceof HTMLElement)) return false;
  return target.isContentEditable || TYPING_TAG_NAMES.has(target.tagName);
}

/** MiniMap 的挂载点：挂进 `.react-flow__pane` 内，重排成「pane 背景 < MiniMap < viewport」。
 *  portal 保留 React 上下文；首帧 pane 未就绪时返回 null，store 更新后重渲。 */
function PaneMiniMap(): ReactNode {
  const pane = useStore(
    (state) => state.domNode?.querySelector<HTMLElement>(".react-flow__pane") ?? null,
  );
  if (pane === null) return null;
  const stop = (event: { stopPropagation(): void }): void => event.stopPropagation();
  return createPortal(
    // `display: contents` 不产盒；只挡 React 侧的 click/contextmenu/dblclick，
    // MiniMap 自己的 d3 拖拽/滚轮在 SVG 上停止传播，行为不变。
    <div style={{ display: "contents" }} onClick={stop} onContextMenu={stop} onDoubleClick={stop}>
      <MiniMap pannable zoomable className="canvas-minimap" />
    </div>,
    pane,
  );
}

export interface CanvasViewProps {
  registry: NodeRegistry;
  client: CanvasDocumentClient;
  /** 当前工作区身份的加载器（媒体 URL 的缓存标记）。可空：测试替身不传时不带标记。 */
  loadWorkspaceDir?: () => Promise<string>;
  createTextNode: CreateTextNodeFn;
  generationTaskClient: GenerationTaskClient;
  /** 媒体库三件（列资产 / 传文件 / 建媒体卡）。可空：缺省按网关基址自建。 */
  mediaLibrary?: MediaLibrary;
  /** 建节点面（表格那一支）的传输面。可空：缺省自建。 */
  nodeOpsClient?: NodeOpsClient;
}

/** 建节点菜单的锚点：屏幕坐标 ＋ 画布落点 ＋ 弹出方向（以及可选的初始屏）。 */
interface MenuAnchor {
  screen: { x: number; y: number };
  flow: { x: number; y: number };
  side: "top" | "bottom";
  initialView?: MenuView;
  initialMediaKind?: MediaKind;
}

/** 右键节点菜单的锚点（屏幕坐标）＋ 被右键的节点。 */
interface NodeMenuAnchor {
  screen: { x: number; y: number };
  nodeId: string;
}

export function CanvasView({
  registry,
  client,
  loadWorkspaceDir,
  createTextNode,
  generationTaskClient,
  mediaLibrary,
  nodeOpsClient,
}: CanvasViewProps) {
  const canvasDoc = useCanvasDocument({ client });

  // 两个可空注入点的缺省自建：宿主 App 是共享件，不为此改它的入参。
  const fallbackMediaLibrary = useMemo(
    () => createMediaLibrary({ baseUrl: resolveGatewayBaseUrl() }),
    [],
  );
  const mediaLibraryApi = mediaLibrary ?? fallbackMediaLibrary;
  const fallbackNodeOps = useMemo(
    () => createNodeOpsClient({ baseUrl: resolveGatewayBaseUrl() }),
    [],
  );
  const nodeOps = nodeOpsClient ?? fallbackNodeOps;

  const containerRef = useRef<HTMLDivElement | null>(null);
  const [menuAnchor, setMenuAnchor] = useState<MenuAnchor | null>(null);
  const [interactionMode, setInteractionMode] = useState<CanvasInteractionMode>("select");
  const [nodeMenu, setNodeMenu] = useState<NodeMenuAnchor | null>(null);
  const [groupNotice, setGroupNotice] = useState<string | null>(null);
  const [runPending, setRunPending] = useState(false);
  const [runNotice, setRunNotice] = useState<GroupRunOutcome | null>(null);
  /** 跑组的同步闸：state 要等下一次渲染，同拍连点会同时读到 false；ref 立刻关上。 */
  const runPendingGateRef = useRef(false);
  const runGroupClient = useExecuteGroupClient();
  /** 卸载后异步收口一律作废（`disposed` 只在卸载清理里置真）。 */
  const lifetimeRef = useRef({ disposed: false });
  useEffect(() => {
    lifetimeRef.current.disposed = false;
    return () => {
      lifetimeRef.current.disposed = true;
    };
  }, []);
  const stillMounted = useCallback((): boolean => !lifetimeRef.current.disposed, []);
  const [paneMenu, setPaneMenu] = useState<{ x: number; y: number } | null>(null);
  const [historyNotice, setHistoryNotice] = useState<string | null>(null);

  useCanvasAssetTagSync(canvasDoc.applyAssetTagUpdates);

  /** 走一步撤销/重做；没得动时静默，被闸挡住时出声（菜单与键盘共用）。 */
  const runHistoryStep = useCallback(
    (direction: "undo" | "redo"): void => {
      const outcome = direction === "undo" ? canvasDoc.undo() : canvasDoc.redo();
      if (outcome === "applied") {
        setHistoryNotice(null);
        return;
      }
      if (outcome !== "empty") {
        setHistoryNotice(historyBlockedText(direction, outcome as HistoryBlockReason));
      }
    },
    [canvasDoc.undo, canvasDoc.redo],
  );

  const undoFromPaneMenu = useCallback((): void => {
    runHistoryStep("undo");
    setPaneMenu(null);
  }, [runHistoryStep]);

  const redoFromPaneMenu = useCallback((): void => {
    runHistoryStep("redo");
    setPaneMenu(null);
  }, [runHistoryStep]);

  // 键盘：Ctrl/Cmd+Z 撤销、+Shift 重做；无修饰键时 V/B/H 切三态。
  // 守卫顺序：浏览器已处理 → 输入目标 → 输入法组合 → 修饰键分流。
  // 函数体每渲染换新，用 ref 让只挂一次的监听拿到最新一版。
  const historyActionRef = useRef(runHistoryStep);
  useEffect(() => {
    historyActionRef.current = runHistoryStep;
  });
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.defaultPrevented) return;
      const typedInField = isTypingTarget(event.target);
      const imeBypass = event.isComposing || event.key === "Process";
      if (typedInField || imeBypass) return;
      const shortcut = event.key.toLowerCase();
      const commandHeld = event.metaKey || event.ctrlKey;
      if (commandHeld && shortcut === "z") {
        // 能不能撤都先吞掉浏览器默认，再分发。
        event.preventDefault();
        historyActionRef.current(event.shiftKey ? "redo" : "undo");
        return;
      }
      if (commandHeld || event.altKey) return;
      const nextMode = INTERACTION_MODE_BY_KEY.get(shortcut);
      if (nextMode === undefined) return;
      event.preventDefault();
      setInteractionMode(nextMode);
    };
    // 用 AbortSignal 做解绑：注册与注销成对，卸载时一次作废。
    const binding = new AbortController();
    window.addEventListener("keydown", onKeyDown, { signal: binding.signal });
    return () => binding.abort();
  }, []);

  // 三条注入缝：节点组件由 React Flow 渲染，拿不到 controller。
  const refreshCanvas = useMemo<CanvasRefreshFn>(
    () => () => canvasDoc.refreshIfChanged(),
    [canvasDoc.refreshIfChanged],
  );
  const runGate = useMemo<CanvasRunGateFn>(
    () => () => canvasDoc.confirmCanvasDurableForRun(),
    [canvasDoc.confirmCanvasDurableForRun],
  );
  const refreshAfterCreate = useMemo<CanvasCreateRefresh>(
    () => ({
      pull: () => canvasDoc.pullAfterCreate(),
      hasNode: (nodeId) => canvasDoc.hasNode(nodeId),
      noteCardCreated: () => canvasDoc.noteCardCreated(),
      // 整份重读并重置基线；内部失败只落状态不抛，这里按状态转成拒绝，
      // 菜单才说得出「重新加载失败」，而不是静默关菜单。
      reload: async () => {
        await canvasDoc.reloadAfterConflict();
        if (canvasDoc.getStatus() === "error") throw new Error("画布没能重新读回来");
      },
    }),
    [
      canvasDoc.pullAfterCreate,
      canvasDoc.hasNode,
      canvasDoc.noteCardCreated,
      canvasDoc.reloadAfterConflict,
      canvasDoc.getStatus,
    ],
  );

  // ── WebSocket：收「画布变了」帧与连接状态 ──────────────────────────
  const socketFrameRef = useRef<(message: unknown) => void>(() => {});
  const socketConnectionRef = useRef<(connected: boolean) => void>(() => {});
  const everConnectedRef = useRef(false);

  // 生成完成的一次视觉反馈：同一时刻只播一次，新一帧覆盖旧 token。
  const [arrival, setArrival] = useState<{
    readonly token: number;
    readonly nodeIds: readonly string[];
    readonly edgeIds: readonly string[];
  } | null>(null);
  const arrivalSequenceRef = useRef<number | null>(null);
  const arrivalTokenRef = useRef(0);

  const noteArrival = (frameBuckets: ReturnType<typeof parseCanvasUpdatedBuckets>): void => {
    if (frameBuckets === null) return;
    if (frameBuckets.sequence !== null) {
      const watermark = arrivalSequenceRef.current;
      if (watermark !== null && frameBuckets.sequence <= watermark) return;
      arrivalSequenceRef.current = frameBuckets.sequence;
    }
    const detected = detectGenerationArrival(frameBuckets);
    if (detected === null) return;
    if (prefersReducedMotion()) return;
    arrivalTokenRef.current += 1;
    setArrival({
      token: arrivalTokenRef.current,
      nodeIds: detected.nodeIds,
      edgeIds: detected.edgeIds,
    });
  };

  useEffect(() => {
    if (arrival === null) return;
    const timer = window.setTimeout(() => setArrival(null), GENERATION_ARRIVAL_MS);
    return () => window.clearTimeout(timer);
  }, [arrival]);

  const canvasSocket = useMemo(
    () =>
      new CanvasSocket({
        url: resolveCanvasSocketUrl(resolveGatewayBaseUrl(), DEFAULT_GATEWAY_URL),
        // 本层只转交帧；「要不要重取」的分档判据住在 controller。
        onMessage: (message) => socketFrameRef.current(message),
        onConnectionChange: (connected) => socketConnectionRef.current(connected),
      }),
    [],
  );

  useEffect(() => {
    socketFrameRef.current = (message: unknown): void => {
      if (typeof message !== "object" || message === null) return;
      if ((message as { type?: unknown }).type !== CANVAS_UPDATED_MESSAGE_TYPE) return;
      const frameBuckets = parseCanvasUpdatedBuckets(message);
      // 视觉反馈在合并之前点火：判据只读桶，合并是异步的。
      noteArrival(frameBuckets);
      void canvasDoc.applyServerCanvasUpdate(frameBuckets);
    };
    socketConnectionRef.current = (connected: boolean): void => {
      if (!connected) return;
      if (!everConnectedRef.current) {
        everConnectedRef.current = true;
        return; // 首连：挂载那一发 load 已整份读过，不白拉。
      }
      // 服务端进程可能重启过，序号会重算：复连先清水位。
      canvasDoc.resetServerUpdateSequence();
      // 首载失败进错误页时，复连走 load() 才收口 status（realign 只套图、不改状态）。
      // 读同步 ref 而不是渲染闭包：open 可能落在「状态已变、effect 还没刷」的窄窗口里。
      if (canvasDoc.getStatus() === "error") {
        void canvasDoc.load();
        return;
      }
      void canvasDoc.realignAfterServerChange();
    };
  });

  useEffect(() => {
    canvasSocket.connect();
    return () => canvasSocket.disconnect();
  }, [canvasSocket]);

  // ── 扩图 / 框选两层的开层口（状态住这里，节点组件通过 context 拿） ──
  const [outpaintRequest, setOutpaintRequest] = useState<OutpaintModeRequest | null>(null);
  const outpaintMode = useMemo<OutpaintModeContextValue>(
    () => ({
      active: outpaintRequest,
      startOutpaint: (request: OutpaintModeRequest) => setOutpaintRequest(request),
      cancelOutpaint: () => setOutpaintRequest(null),
    }),
    [outpaintRequest],
  );

  const [regionRequest, setRegionRequest] = useState<RegionSelectRequest | null>(null);
  const regionSelectMode = useMemo<RegionSelectContextValue>(
    () => ({
      active: regionRequest,
      startRegionSelect: (request: RegionSelectRequest) => setRegionRequest(request),
      cancelRegionSelect: () => setRegionRequest(null),
    }),
    [regionRequest],
  );

  const nodeTypes = useMemo(() => registry.getNodeComponentMap(), [registry]);
  const edgeTypes = useMemo(() => registry.getEdgeComponentMap() as EdgeTypes, [registry]);

  // 挂载即读：先对齐工作区身份再读画布，第一张媒体的 URL 从首帧就带对缓存标记。
  useEffect(() => {
    void (async () => {
      await syncWorkspaceCacheTag(loadWorkspaceDir);
      await canvasDoc.load();
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 挂载时执行一次
  }, []);

  // 缩放阈值两侧切换容器类（只在跨过阈值时写一次）。
  const syncHeaderVisibility = useCallback((zoom: number): void => {
    const container = containerRef.current;
    if (!container) return;
    const shouldHide = zoom < HEADER_HIDE_ZOOM_THRESHOLD;
    if (container.classList.contains(NODE_HEADERS_HIDDEN_CLASS) === shouldHide) return;
    container.classList.toggle(NODE_HEADERS_HIDDEN_CLASS, shouldHide);
  }, []);

  const onPaneDoubleClick = useCallback(
    (flow: { x: number; y: number }, screen: { x: number; y: number }): void => {
      setMenuAnchor({ screen, flow, side: "bottom" });
    },
    [],
  );

  const closeCreateMenu = useCallback((): void => {
    setMenuAnchor(null);
  }, []);

  const createTextAt = useCallback(
    async (flowPosition: { x: number; y: number }): Promise<void> => {
      canvasDoc.beginUserAction();
      try {
        // 后端坐标只收整数，屏幕换算出的是浮点 ⇒ 先取整。
        const position = { x: Math.round(flowPosition.x), y: Math.round(flowPosition.y) };
        await createTextNode({ content: NEW_TEXT_NODE_CONTENT, position });
        // 建路由已落盘；重读让卡上屏，并把这一手记进撤销栈。
        await canvasDoc.load({ history: "commit" });
      } finally {
        // 动作窗口内的广播按兵不动，否则会把撤销基线顶掉。
        canvasDoc.endUserAction();
      }
    },
    [canvasDoc.beginUserAction, canvasDoc.endUserAction, canvasDoc.load, createTextNode],
  );

  const createTableAt = useCallback(
    async (flowPosition: { x: number; y: number }): Promise<void> => {
      canvasDoc.beginUserAction();
      try {
        const position = { x: Math.round(flowPosition.x), y: Math.round(flowPosition.y) };
        await nodeOps.writeTableNode({ position });
        await canvasDoc.load({ history: "commit" });
      } finally {
        canvasDoc.endUserAction();
      }
    },
    [canvasDoc.beginUserAction, canvasDoc.endUserAction, canvasDoc.load, nodeOps],
  );

  const listWorkflows = useCallback(
    () => generationTaskClient.listWorkflows(),
    [generationTaskClient],
  );

  const createGenerationTaskAt = useCallback(
    async (workflow: WorkflowOption, flowPosition: { x: number; y: number }): Promise<void> => {
      canvasDoc.beginUserAction();
      try {
        const position = { x: Math.round(flowPosition.x), y: Math.round(flowPosition.y) };
        const created = await generationTaskClient.createGenerationTask(workflow, position);
        canvasDoc.noteCardCreated();

        // 用户动作自己的重读只拉不落盘：动作窗口里本地还是缺新卡的旧快照，
        // 先落盘会撞服务端的大删闸。
        let changed: boolean;
        try {
          changed = await canvasDoc.pullForUserAction();
        } catch (error) {
          const reason = error instanceof Error ? error.message : String(error);
          throw new Error(
            `生成任务卡已经建好（${created.nodeId}），但画布这次没读回来：${reason}` +
              "——别重复点，稍后刷新页面看一眼。",
          );
        }
        // 卡在不在屏上以 hasNode 为准（广播可能已在窗口外先套上）。
        if (!changed && !canvasDoc.hasNode(created.nodeId)) {
          throw new Error(
            `生成任务卡已经建好（${created.nodeId}），但拉回来的画布里没有它` +
              "——别重复点，刷新页面看一眼；还没有的话再查后端那条建卡路由。",
          );
        }
        canvasDoc.commitUserAction();
      } finally {
        canvasDoc.endUserAction();
      }
    },
    [canvasDoc, generationTaskClient],
  );

  const listMediaAssets = useCallback(
    (kind: MediaKind) => mediaLibraryApi.listAssets(kind),
    [mediaLibraryApi],
  );

  const createMediaCardAt = useCallback(
    async (asset: MediaAssetOption, flowPosition: { x: number; y: number }): Promise<void> => {
      canvasDoc.beginUserAction();
      try {
        const position = { x: Math.round(flowPosition.x), y: Math.round(flowPosition.y) };
        const created = await mediaLibraryApi.createMediaNode({
          assetPath: asset.path,
          position,
        });
        // 幂等命中不推进服务端版本，不记 own-card 上下文。
        if (!created.reused) canvasDoc.noteCardCreated();

        let changed: boolean;
        try {
          changed = await canvasDoc.pullForUserAction();
        } catch (error) {
          const reason = error instanceof Error ? error.message : String(error);
          throw new Error(
            `媒体卡已经在画布上（${created.nodeId}），但画布这次没读回来：${reason}` +
              "——别重复点，稍后刷新页面看一眼。",
          );
        }
        // 幂等命中时「画布没变」是预期结果；广播先套上时以 presence 兜底。
        if (!changed && !created.reused && !canvasDoc.hasNode(created.nodeId)) {
          throw new Error(
            `媒体卡已经建好（${created.nodeId}），但拉回来的画布里没有它` +
              "——别重复点，刷新页面看一眼；还没有的话再查后端那条建卡路由。",
          );
        }
        canvasDoc.commitUserAction();
      } finally {
        canvasDoc.endUserAction();
      }
    },
    [canvasDoc, mediaLibraryApi],
  );

  const createBlankCardAt = useCallback(
    async (kind: MediaKind, flowPosition: { x: number; y: number }): Promise<void> => {
      const currentMode = canvasDoc.mode;
      // 水合前节点表还是空的：此时整表换上去会把盘上节点全删掉，必须响亮拒绝。
      if (currentMode === null) {
        throw new Error("画布还没读完，先等一下再建卡。");
      }
      const blank = createBlankMediaNode({ kind, position: flowPosition, mode: currentMode });
      canvasDoc.applyLocalNodes([...canvasDoc.nodes, blank]);
    },
    [canvasDoc.applyLocalNodes, canvasDoc.mode, canvasDoc.nodes],
  );

  const uploadThenCreateCard = useCallback(
    async (file: File, flowPosition: { x: number; y: number }): Promise<void> => {
      const uploaded = await mediaLibraryApi.uploadFile(file);
      try {
        await createMediaCardAt(
          { assetId: uploaded.assetId ?? "", path: uploaded.relative, name: file.name },
          flowPosition,
        );
      } catch (error) {
        // 文件已落进工作区：不说清楚的话，用户再点一次会再传一份。
        const reason = error instanceof Error ? error.message : String(error);
        throw new Error(`文件已经传进工作区（${uploaded.relative}），但没放上画布：${reason}`);
      }
    },
    [createMediaCardAt, mediaLibraryApi],
  );

  const openMenuFromDock = useCallback(
    (request: CanvasToolDockAddNodeMenuRequest): void => {
      setMenuAnchor({
        screen: request.screen,
        flow: request.flow,
        side: "top",
        initialView: request.view,
        initialMediaKind: request.mediaKind,
      });
    },
    [],
  );

  const onQuickStart = useCallback((request: HomeQuickStartRequest): void => {
    setMenuAnchor({
      screen: request.screen,
      flow: request.flow,
      side: "bottom",
      initialView: request.kind === "text" ? "types" : "media",
      initialMediaKind: request.kind === "video" ? "video" : "image",
    });
  }, []);

  const addTextFromDock = useCallback(
    async (flowPosition: { x: number; y: number }): Promise<void> => {
      setMenuAnchor(null);
      await createTextAt(flowPosition);
    },
    [createTextAt],
  );

  const addTableFromDock = useCallback(
    async (flowPosition: { x: number; y: number }): Promise<void> => {
      setMenuAnchor(null);
      await createTableAt(flowPosition);
    },
    [createTableAt],
  );

  // 选中态的唯一来源是节点表上的 `selected`（React Flow 的变化已经过 controller 落表）。
  const pickedNodes = canvasDoc.nodes.filter((node) => node.selected === true);
  const pickedIds = pickedNodes.map((node) => node.id);

  const runTarget = resolveGroupRunTarget(canvasDoc.nodes, pickedIds);
  let runBlockedReason: string | null = null;
  if (canvasDoc.mode === null) {
    runBlockedReason = "画布还没读完，先等一下";
  } else if (runTarget.kind === "ambiguous-groups") {
    runBlockedReason = "选中里有多个组：一次只能跑一个组";
  }

  /** 保存被拒的两个码是同一个现场（页面与盘上分叉），共用一条处置与文案。 */
  const conflictLike = isCanvasSaveConflictCode(canvasDoc.saveError?.code);

  /** 渲染用的边表：只给「由选中节点出发」的边与刚落卡的边加类名。
   *  不改 controller 那份（那是落盘权威），未命中的边直接返回。 */
  const renderEdges = useMemo(() => {
    const picked = new Set(pickedIds);
    const arrived = new Set(arrival?.edgeIds ?? []);
    return canvasDoc.edges.map((edge) => {
      const classes: string[] = [];
      if (picked.has(edge.source)) classes.push(SELECTED_SOURCE_EDGE_CLASS);
      if (arrived.has(edge.id)) classes.push(GENERATION_ARRIVAL_EDGE_CLASS);
      return classes.length > 0 ? { ...edge, className: classes.join(" ") } : edge;
    });
  }, [canvasDoc.edges, canvasDoc.nodes, arrival]); // eslint-disable-line react-hooks/exhaustive-deps -- 锚在 nodes（选中态来源）

  /** 渲染用的节点表：只把刚落卡的节点挂上反馈类名，其余保持不变。 */
  const renderNodes = useMemo(() => {
    const arrived = new Set(arrival?.nodeIds ?? []);
    if (arrived.size === 0) return canvasDoc.nodes;
    return canvasDoc.nodes.map((node) => {
      if (!arrived.has(node.id)) return node;
      const previous = typeof node.className === "string" ? node.className : "";
      return {
        ...node,
        className:
          previous === ""
            ? GENERATION_ARRIVAL_NODE_CLASS
            : `${previous} ${GENERATION_ARRIVAL_NODE_CLASS}`,
      };
    });
  }, [canvasDoc.nodes, arrival]);

  const nodeMenuAction = resolveNodeGroupMenuState({
    nodes: nodeMenu === null ? [] : canvasDoc.nodes,
    selectedIds: pickedIds,
    rightClickedNodeId: nodeMenu?.nodeId ?? "",
  });
  const paneMenuState = resolveCanvasPaneMenuState({
    canUndo: canvasDoc.canUndo,
    canRedo: canvasDoc.canRedo,
  });
  const groupToolbarState = resolveGroupActionState(pickedNodes, "toolbar");

  /** 建组：本地改节点 → 常规落盘；四种下场都出声（画布一格不动的那种也要说清）。 */
  const makeGroupFromIds = useCallback(
    (nodeIds: readonly string[]): void => {
      const groupMode = canvasDoc.mode;
      if (groupMode === null) {
        setGroupNotice("画布还没读完，先等一下再分组。");
        return;
      }
      const outcome = groupSelectedNodes({
        nodes: canvasDoc.nodes,
        selectedIds: nodeIds,
        mode: groupMode,
      });
      if (outcome.kind === "created") {
        canvasDoc.applyLocalNodes(outcome.nodes);
        setGroupNotice(null);
        return;
      }
      setGroupNotice(groupRejectionMessage(outcome));
    },
    [canvasDoc],
  );

  const openNodeMenu = useCallback(
    (event: React.MouseEvent, node: CanvasFlowNode): void => {
      event.preventDefault();
      setNodeMenu({ screen: { x: event.clientX, y: event.clientY }, nodeId: node.id });
    },
    [],
  );

  const openPaneMenu = useCallback((event: React.MouseEvent | MouseEvent): void => {
    setPaneMenu({ x: event.clientX, y: event.clientY });
  }, []);

  const closeNodeMenu = useCallback((): void => {
    setNodeMenu(null);
  }, []);

  const groupFromNodeMenu = useCallback((): void => {
    makeGroupFromIds(nodeMenuAction.targetNodeIds);
    setNodeMenu(null);
  }, [makeGroupFromIds, nodeMenuAction.targetNodeIds]);

  /** 工具条的「跑这一组」：认组/建组 → 落盘闸 → 发请求 → 出声。 */
  const runPickedGroup = useCallback((): void => {
    if (runPendingGateRef.current) return;
    runPendingGateRef.current = true;
    setRunPending(true);
    setRunNotice(null);

    const settle = async (): Promise<GroupRunOutcome> => {
      const runMode = canvasDoc.mode;
      if (runMode === null) {
        return { kind: "failed", message: "画布还没读完，先等一下再跑。" };
      }
      const runIds = canvasDoc.nodes
        .filter((node) => node.selected === true)
        .map((node) => node.id);
      const target = resolveGroupRunTarget(canvasDoc.nodes, runIds);
      if (target.kind === "ambiguous-groups") {
        return {
          kind: "failed",
          message: "选中里有多个组：一次只能跑一个组，先缩小选择范围。",
        };
      }
      let groupId: string;
      if (target.kind === "group") {
        groupId = target.groupId;
      } else {
        const outcome = groupSelectedNodes({
          nodes: canvasDoc.nodes,
          selectedIds: runIds,
          mode: runMode,
        });
        if (outcome.kind !== "created") {
          return { kind: "failed", message: groupRejectionMessage(outcome) };
        }
        canvasDoc.applyLocalNodes(outcome.nodes);
        setGroupNotice(null);
        groupId = outcome.groupId;
      }
      try {
        // 后端读的是盘上快照：不先确认落盘，刚建的组它看不见。
        await canvasDoc.confirmCanvasDurableForRun();
      } catch (gateError) {
        console.error("[canvas] 跑组前落盘确认失败：", gateError);
        return { kind: "failed", message: "还没能确认画布已落盘——稍后重试一次。" };
      }
      return runResultMessage(await runGroupClient.executeGroup(groupId));
    };

    // 整段异步化：认组/落盘/注入 client 任一处的同步抛都不许穿出点击处理器。
    void (async () => {
      try {
        await Promise.resolve();
        const notice = await settle();
        if (stillMounted()) setRunNotice(notice);
      } catch (error) {
        if (stillMounted()) {
          setRunNotice({ kind: "failed", message: runFailureMessage(error) });
        }
      } finally {
        runPendingGateRef.current = false;
        if (stillMounted()) setRunPending(false);
      }
    })();
  }, [canvasDoc, runGroupClient, stillMounted]);

  if (canvasDoc.status === "error") {
    return (
      <div
        className="relative flex min-h-0 flex-1 flex-col items-center justify-center gap-3 bg-background"
        role="alert"
      >
        <p className="m-0 max-w-[520px] text-center text-[13px] leading-[1.5] break-words text-destructive">
          画布加载失败：{canvasDoc.error?.message ?? "未知错误"}
        </p>
        <Button type="button" onClick={() => void canvasDoc.load()}>
          重试
        </Button>
        {/* 读失败态也保留底栏与聊天窗：重载画布在这种现场最有用。 */}
        <CanvasToolDock paletteEnabled={false} />
        <AgentChatSidebar socket={canvasSocket} />
      </div>
    );
  }

  const showNoticeStack =
    runNotice !== null ||
    historyNotice !== null ||
    canvasDoc.saveError !== null ||
    canvasDoc.realignError !== null ||
    groupNotice !== null ||
    (canvasDoc.saveError === null && canvasDoc.lastSaveFailed);

  return (
    <div className="relative min-h-0 flex-1 bg-background" ref={containerRef}>
      <ReactFlowProvider>
        <NodeDataWriteProvider value={canvasDoc.updateNodeData}>
        <NodeSizeWriteProvider value={canvasDoc.updateNodeSize}>
        <CanvasSaveStatusProvider value={canvasDoc.lastSaveFailed}>
        <CanvasRefreshProvider value={refreshCanvas}>
        <CanvasRunGateProvider value={runGate}>
        <CanvasCreateRefreshProvider value={refreshAfterCreate}>
        <OutpaintModeProvider value={outpaintMode}>
        <RegionSelectProvider value={regionSelectMode}>
          <CanvasPaneDoubleClick onPaneDoubleClick={onPaneDoubleClick}>
            <CanvasFlowWithAlignment
              // 小手模式不做吸附；选择/框选模式做。
              enabled={interactionMode !== "hand"}
              onNodesChange={canvasDoc.onNodesChange}
              onNodeDragStop={canvasDoc.onNodeDragStop}
              flowProps={{
                nodes: renderNodes,
                edges: renderEdges,
                onEdgesChange: canvasDoc.onEdgesChange,
                onNodesDelete: canvasDoc.onNodesDelete,
                onConnect: canvasDoc.onConnect,
                isValidConnection: canvasDoc.isValidConnection,
                onNodeContextMenu: openNodeMenu,
                onPaneContextMenu: openPaneMenu,
                nodeTypes,
                edgeTypes,
                onMove: (_event, viewport) => syncHeaderVisibility(viewport.zoom),
                fitView: true,
                fitViewOptions: { padding: 0.2 },
                minZoom: 0.05,
                deleteKeyCode: ["Backspace", "Delete"],
                // 必须关：双击缩放会吞掉双击建节点菜单那一下。
                zoomOnDoubleClick: false,
                // 三态模式：框选＝拖空白出选框（相交即选）；小手＝拖空白平移。
                selectionOnDrag: interactionMode === "box",
                panOnDrag: interactionMode === "hand",
                selectionMode: SelectionMode.Partial,
                panActivationKeyCode: "Space",
              }}
            >
              <Background gap={16} />
              <PaneMiniMap />
            </CanvasFlowWithAlignment>
          </CanvasPaneDoubleClick>
          {/* 以下各层挂成画布的兄弟：children 落在被 transform 的 viewport 里会被拖歪。 */}
          <CanvasFocusBridge />
          <HomeQuickStartBridge containerRef={containerRef} onRequest={onQuickStart} />
          <OutpaintModeOverlay />
          <RegionSelectOverlay />
          <AgentChatSidebar socket={canvasSocket} />
          <CanvasToolDock
            paletteEnabled
            // 建卡钮只在画布读完可用：加载中建卡会抢在 load 之前重置撤销基线。
            canvasReady={canvasDoc.status === "ready"}
            onCreateTextNode={addTextFromDock}
            onCreateTableNode={addTableFromDock}
            onOpenAddNodeMenu={openMenuFromDock}
            interactionMode={interactionMode}
            onInteractionModeChange={setInteractionMode}
          />
          <GroupToolbar
            visible={pickedIds.length >= 2}
            groupAction={groupToolbarState}
            onGroup={() => makeGroupFromIds(pickedIds)}
            runDisabledReason={runBlockedReason}
            running={runPending}
            onRun={runPickedGroup}
          />
          {/* 画布级提示排成一列：容器不吃事件，每条自己带 pointer-events-auto。 */}
          {showNoticeStack && (
            <div className="pointer-events-none absolute inset-x-0 top-14 z-[57] flex flex-col items-center gap-2">
              {canvasDoc.saveError !== null && (
                <div
                  className="pointer-events-auto max-w-[520px] rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-[13px] leading-[1.5] break-words text-destructive"
                  role="alert"
                  data-testid="canvas-save-error"
                  data-reason={canvasDoc.saveError.reason}
                  data-current-node-count={canvasDoc.saveError.currentNodeCount}
                  data-incoming-node-count={canvasDoc.saveError.incomingNodeCount}
                  data-conflict-context={
                    conflictLike
                      ? canvasDoc.saveError.causedByOwnCardCreate === true
                        ? "own-card-create"
                        : "other-writer"
                      : undefined
                  }
                >
                  {conflictLike ? (
                    canvasDoc.saveError.causedByOwnCardCreate === true ? (
                      <div>
                        已建卡：画布已被这次建卡更新过（不是别的写入者）。重新加载可对齐最新画布，未保存的修改将丢失。
                      </div>
                    ) : (
                      <div>
                        <div>服务器上有新的修改，与你本地的改动冲突。你的修改还没有保存。</div>
                        <div className="mt-0.5">
                          重新加载会丢掉本地改动；想保留就先复制或截图。
                        </div>
                      </div>
                    )
                  ) : (
                    <div>画布保存失败：{canvasDoc.saveError.message}</div>
                  )}
                  <div className="mt-1.5 flex gap-2">
                    {conflictLike && (
                      <button
                        type="button"
                        className="rounded-md border border-destructive/40 px-2 py-0.5 text-[12px] hover:bg-destructive/20"
                        onClick={() => {
                          void canvasDoc.reloadAfterConflict();
                        }}
                      >
                        重新加载
                      </button>
                    )}
                    <button
                      type="button"
                      className="rounded-md border border-destructive/40 px-2 py-0.5 text-[12px] hover:bg-destructive/20"
                      onClick={canvasDoc.dismissSaveError}
                    >
                      {conflictLike ? "稍后处理" : "知道了"}
                    </button>
                  </div>
                  {conflictLike && (
                    <p className="mt-1 text-[11px] leading-tight opacity-80">
                      「稍后处理」只是收起提示，本地改动暂不保存。
                    </p>
                  )}
                </div>
              )}
              {canvasDoc.saveError === null && canvasDoc.lastSaveFailed && (
                <div
                  className="pointer-events-auto rounded-full border border-destructive/30 bg-destructive/10 px-2.5 py-1 text-[12px] text-destructive"
                  role="status"
                  data-testid="canvas-unsaved-indicator"
                  title="本地改动暂不保存；重新加载可对齐最新画布（会丢掉本地改动）"
                >
                  未保存：本地改动暂不保存
                </div>
              )}
              {canvasDoc.realignError !== null && (
                <div
                  className="pointer-events-auto max-w-[520px] rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-[13px] leading-[1.5] break-words text-destructive"
                  role="alert"
                  data-testid="canvas-realign-error"
                >
                  <div>
                    画布同步失败：{canvasDoc.realignError}。当前画面保持不变，可重试对齐最新画布。
                  </div>
                  <div className="mt-1.5 flex gap-2">
                    <button
                      type="button"
                      className="rounded-md border border-destructive/40 px-2 py-0.5 text-[12px] hover:bg-destructive/20"
                      data-testid="canvas-realign-retry"
                      onClick={() => {
                        void canvasDoc.retryRealign();
                      }}
                    >
                      重试
                    </button>
                  </div>
                </div>
              )}
              {runNotice !== null && (
                <div
                  className={`pointer-events-auto max-w-[520px] rounded-lg border px-3 py-2 text-[13px] leading-[1.5] break-words ${
                    runNotice.kind === "failed"
                      ? "border-destructive/30 bg-destructive/10 text-destructive"
                      : "border-border bg-popover text-muted-foreground"
                  }`}
                  data-testid="canvas-run-group-notice"
                  data-run-status={runNotice.kind}
                  role={runNotice.kind === "failed" ? "alert" : "status"}
                >
                  {runNotice.message}
                </div>
              )}
              {historyNotice !== null && (
                <div
                  className="pointer-events-auto max-w-[480px] rounded-lg border border-warning/30 bg-warning/10 px-3 py-1.5 text-[13px] leading-[1.5] break-words text-warning"
                  role="alert"
                  data-testid="canvas-history-notice"
                >
                  {historyNotice}
                </div>
              )}
              {groupNotice !== null && (
                <div
                  className="pointer-events-auto max-w-[480px] rounded-lg border border-warning/30 bg-warning/10 px-3 py-1.5 text-[13px] leading-[1.5] break-words text-warning"
                  role="alert"
                  data-testid="canvas-group-notice"
                >
                  {groupNotice}
                </div>
              )}
            </div>
          )}
          {nodeMenu && (
            <NodeContextMenu
              position={nodeMenu.screen}
              action={nodeMenuAction}
              onGroup={groupFromNodeMenu}
              onClose={closeNodeMenu}
            />
          )}
          {paneMenu && (
            <CanvasPaneMenu
              position={paneMenu}
              state={paneMenuState}
              onUndo={undoFromPaneMenu}
              onRedo={redoFromPaneMenu}
              onClose={() => setPaneMenu(null)}
            />
          )}
          {menuAnchor && (
            <AddNodeMenu
              // 初始屏变了要换 key：菜单内部只在挂载时取初值。
              key={`${menuAnchor.initialView ?? "types"}-${menuAnchor.initialMediaKind ?? ""}`}
              position={menuAnchor.screen}
              flowPosition={menuAnchor.flow}
              initialView={menuAnchor.initialView}
              initialMediaKind={menuAnchor.initialMediaKind}
              side={menuAnchor.side}
              onClose={closeCreateMenu}
              onCreateTextNode={createTextAt}
              onCreateTableNode={createTableAt}
              listWorkflows={listWorkflows}
              onCreateGenerationTask={createGenerationTaskAt}
              listAssets={listMediaAssets}
              onPickAsset={createMediaCardAt}
              onUploadFile={uploadThenCreateCard}
              onCreateBlankMediaNode={createBlankCardAt}
            />
          )}
        </RegionSelectProvider>
        </OutpaintModeProvider>
        </CanvasCreateRefreshProvider>
        </CanvasRunGateProvider>
        </CanvasRefreshProvider>
        </CanvasSaveStatusProvider>
        </NodeSizeWriteProvider>
        </NodeDataWriteProvider>
      </ReactFlowProvider>
    </div>
  );
}
