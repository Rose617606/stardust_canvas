/** 框选模式层 —— 擦除 / 重绘 / 文字编辑共用的画布覆盖层。
 *
 * 三条 op 共用同一片界面，但能力不同：
 * - **擦除、重绘**：默认轨的工作流按提示词整图处理，不消费框与分辨率 ⇒ 这里不画框、
 *   不摆分辨率，面板只收提示词；确认时只交源图 PNG 与提示词。
 * - **文字编辑**：框是真能力（下游会把它转成蒙版）⇒ 可拖框、计数、撤销/重做；
 *   确认时交最后一个千分框（可选，不框＝整图按提示词改）与提示词。
 *
 * 位置上，这一层挂在画布的兄弟节点：放进 React Flow 的 viewport 会被画布变换拖歪。
 * 界面上是三块：一层透明底（点空白关层）、一块按媒体元素实际显示区域量的框选面、
 * 一块贴着图的参数面板。所有坐标都在图自己的归一化空间里算（0–1），指针事件不进画布。
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";
import type { ReactElement, RefObject } from "react";
import { useStore, useViewport } from "@xyflow/react";
import { Button } from "../components/ui/button";
import { GATEWAY_BASE_URL, mediaFileUrl } from "../api/mediaUrl";
// 同名文件在不同工作区不能共用浏览器缓存键——URL 带上当前工作区身份。
import { getWorkspaceCacheTag } from "../api/workspaceTag";
import { CARD_EDIT_LABELS } from "./cardEdit";
import { MEDIA_EDIT_LABELS, REDRAW_SOURCE_MAX_LONG_EDGE } from "./mediaEditOps";
import {
  blobToDataUri,
  loadSourceAsPngBlob,
  type ImageCanvasPort,
  type SourceScale,
} from "./imageCanvasPort";
import {
  containRect,
  isValidSelectionRect,
  normaliseRect,
  regionConfirmBlocker,
  selectionsToNormalizedBBoxes,
  type NormalizedBBox,
  type NormalizedRect,
  type RegionPoint,
  type RegionSelectKind,
} from "./regionSelect";
import {
  REGION_SELECT_ERASE_PROMPT_LABEL,
  REGION_SELECT_ERASE_PROMPT_PLACEHOLDER,
} from "./regionSelectCopy";

// ── 布局常量 ───────────────────────────────────────────────────────────

const PANEL_GAP = 12;
const PANEL_WIDTH = 260;
const PANEL_EDGE_MARGIN = 8;
/** 面板还没量到真高度时用它算摆位。 */
const PANEL_FALLBACK_HEIGHT = 300;
/** 本层与扩图模式层同档：盖过画布上所有小浮件，与对话框同级。 */
const OVERLAY_Z_CLASS = "z-[60]";
/** 选区皮：墨色半透明填充 ＋ 墨色细边；不圆角——选区不是卡片。 */
const REGION_BOX_CLASS = "pointer-events-none absolute border border-foreground bg-foreground/25";

// ── 层上的文案 ─────────────────────────────────────────────────────────

/** 面板标题＝卡片上那颗按钮的名字（与按钮共用同一份来源）。 */
export const REGION_SELECT_TITLES: Record<RegionSelectKind, string> = {
  erase: CARD_EDIT_LABELS.erase,
  redraw: MEDIA_EDIT_LABELS.redraw,
  // 文字编辑是本仓新增的口，标题与卡片按钮同名。
  "text-edit": MEDIA_EDIT_LABELS["text-edit"],
};

export const REGION_SELECT_UNDO_LABEL = "撤销";
export const REGION_SELECT_REDO_LABEL = "重做";
export const REGION_SELECT_CANCEL_LABEL = "取消";
export const REGION_SELECT_PROMPT_LABEL = "提示词";
export const REGION_SELECT_PROMPT_PLACEHOLDER = "说明想改哪里、想怎么改…";
/** 擦除层的提示词标签直接说事：这一格是描述「擦什么」的唯一入口。 */
export {
  REGION_SELECT_ERASE_PROMPT_LABEL,
  REGION_SELECT_ERASE_PROMPT_PLACEHOLDER,
} from "./regionSelectCopy";

/** 文字编辑那一格：标签说人话，占位符给一个改字样例。框是**可选**的。 */
export const REGION_SELECT_TEXT_EDIT_PROMPT_LABEL = "改成什么";
export const REGION_SELECT_TEXT_EDIT_PROMPT_PLACEHOLDER =
  "例如：把包装上的英文改成中文「原装正品」（不框选也可以改：按整张图处理）";

/** 确认按钮与进行中文案（三条 op 各不同）。 */
export const REGION_SELECT_CONFIRM_LABELS: Record<RegionSelectKind, string> = {
  erase: "擦除",
  redraw: "发送",
  "text-edit": "发送",
};
export const REGION_SELECT_CONFIRMING_LABELS: Record<RegionSelectKind, string> = {
  erase: "擦除中",
  redraw: "正在发送，请稍候",
  "text-edit": "正在发送，请稍候",
};
export const REGION_SELECT_FAILED_LABELS: Record<RegionSelectKind, string> = {
  erase: "擦除失败，请重试",
  redraw: "重绘失败，请重试",
  "text-edit": "文字编辑失败，请重试",
};

/** 计数那一句（画布上不报数，这里补一句让用户知道框了几处）。 */
export function regionSelectCountText(count: number): string {
  return `已框 ${count} 处`;
}

// ── 开层那一口（context）──────────────────────────────────────────────

/** 开启一层框选要的全部输入。 */
export interface RegionSelectRequest {
  readonly kind: RegionSelectKind;
  readonly nodeId: string;
  /** 源图的工作区相对路径（取图按它）。 */
  readonly sourcePath: string;
  /** 标题行右侧的名字；缺了就空着。 */
  readonly sourceName: string | null;
  /** 模式层的产物：源图换的 PNG ＋ 提示词；文字编辑另有可选千分框。 */
  readonly onSubmit: (payload: RegionSelectConfirmPayload) => void;
}

/** 确认时交给卡片的那一份——判别式联合，卡片按 `kind` 收窄。
 *
 * 擦除/重绘不再背框与分辨率（默认轨工作流不消费它们）；文字编辑保留可选 `bbox`。
 */
export type RegionSelectConfirmPayload =
  | {
      readonly kind: "erase";
      readonly imageDataUri: string;
      readonly prompt: string;
    }
  | {
      readonly kind: "redraw";
      readonly imageDataUri: string;
      readonly prompt: string;
      /** 源图真的被预缩放过才有这一格（原→缩尺寸）；未超限时不出现。 */
      readonly sourceScale?: SourceScale;
    }
  | {
      /** 文字编辑：`bbox` 可选（不框＝整图按提示词改）；不吃分辨率。 */
      readonly kind: "text-edit";
      readonly imageDataUri: string;
      readonly bbox?: NormalizedBBox | undefined;
      readonly prompt: string;
    };

export interface RegionSelectContextValue {
  readonly active: RegionSelectRequest | null;
  startRegionSelect(request: RegionSelectRequest): void;
  cancelRegionSelect(): void;
}

const RegionSelectContext = createContext<RegionSelectContextValue | null>(null);

export const RegionSelectProvider = RegionSelectContext.Provider;

/** 卡片那一头：拿到「开一层」那一口。
 *
 * 没装 provider 时回 `null`——卡片据此停手，而不是把状态改成「跑着」却永远等不到层。
 */
export function useRegionSelect(): RegionSelectContextValue | null {
  return useContext(RegionSelectContext);
}

// ── 层入口 ─────────────────────────────────────────────────────────────

/** 屏幕上的一个矩形（单位 px）。 */
interface ScreenRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface RegionSelectOverlayProps {
  /** 注入用（测试给假件；生产缺省＝真 DOM）。 */
  readonly port?: ImageCanvasPort;
}

/** 画布上那一层。必须是 React Flow 的兄弟而不是 children：
 *  children 落在被 transform 的 viewport 里，框往节点外长会被那道变换拖歪。
 */
export function RegionSelectOverlay({ port }: RegionSelectOverlayProps = {}): ReactElement | null {
  const mode = useContext(RegionSelectContext);
  const active = mode?.active ?? null;
  const cancel = mode?.cancelRegionSelect;
  if (active === null || active === undefined || cancel === undefined) return null;
  return <RegionSelectLayer request={active} onCancel={cancel} port={port} />;
}

interface RegionSelectLayerProps {
  readonly request: RegionSelectRequest;
  readonly onCancel: () => void;
  readonly port?: ImageCanvasPort;
}

// ── 量容器 / 量图面 / 跟踪面板高度 ─────────────────────────────────────

/** 容器自己的像素尺寸；窗口变化要重读。 */
function useContainerSize(ref: RefObject<HTMLDivElement | null>): { width: number; height: number } {
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const element = ref.current;
    if (element === null) return;
    const read = () => setSize({ width: element.clientWidth, height: element.clientHeight });
    read();
    window.addEventListener("resize", read);
    return () => window.removeEventListener("resize", read);
  }, [ref]);
  return size;
}

/** 图那块在屏幕上的位置；节点移动、画布缩放、窗口变化都要重算。 */
function useMeasuredSurface(
  nodeId: string,
  fallback: ScreenRect,
  rootRef: RefObject<HTMLDivElement | null>,
): ScreenRect {
  const [surface, setSurface] = useState<ScreenRect>(fallback);
  useEffect(() => {
    const sync = () => {
      const origin = rootRef.current?.getBoundingClientRect();
      setSurface(measureImageSurface(nodeId, fallback, origin));
    };
    sync();
    window.addEventListener("resize", sync);
    return () => window.removeEventListener("resize", sync);
  }, [nodeId, fallback, rootRef]);
  return surface;
}

/** 跟踪元素的实际高度。`watchKey` 变化时重读一次：内容变了，高度也可能变。 */
function useTrackedHeight(
  ref: RefObject<HTMLElement | null>,
  fallbackHeight: number,
  watchKey: string,
): number {
  const [height, setHeight] = useState(fallbackHeight);
  useEffect(() => {
    const element = ref.current;
    if (element === null) return;
    const read = () => setHeight(element.getBoundingClientRect().height);
    read();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(read);
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref, watchKey]);
  return height;
}

/** 当前节点；找不到回 `null`（调用方据此整层不画）。 */
function useNodeOnCanvas(nodeId: string) {
  const nodes = useStore((state) => state.nodes);
  return useMemo(
    () => nodes.find((candidate) => candidate.id === nodeId) ?? null,
    [nodes, nodeId],
  );
}

// ── 选区栈：增删改 / 撤销重做 ─────────────────────────────────────────

/** 只留一个框的 op（后框替前框）；擦除本来就收多框。 */
const SINGLE_BOX_KINDS: ReadonlySet<RegionSelectKind> = new Set(["redraw", "text-edit"]);

function commitSelection(
  kind: RegionSelectKind,
  previous: readonly NormalizedRect[],
  next: NormalizedRect,
): NormalizedRect[] {
  return SINGLE_BOX_KINDS.has(kind) ? [next] : [...previous, next];
}

/** 框选历史：selections 与 redo 栈是**一个状态**，由纯 reducer 一拍产出。
 *
 * Why 不用两个 useState 在 updater 里互相 set：updater 必须是纯函数，StrictMode
 * 开发态会双调用它——旧写法 undo 时会把被删框往 redo 栈里推两次，重做后框出现重影。
 */
interface SelectionHistory {
  readonly selections: NormalizedRect[];
  readonly redo: NormalizedRect[];
}

type SelectionHistoryAction =
  | { readonly type: "commit"; readonly kind: RegionSelectKind; readonly rect: NormalizedRect }
  | { readonly type: "undo" }
  | { readonly type: "redo" };

const EMPTY_SELECTION_HISTORY: SelectionHistory = { selections: [], redo: [] };

function selectionHistoryReducer(
  state: SelectionHistory,
  action: SelectionHistoryAction,
): SelectionHistory {
  switch (action.type) {
    case "commit":
      // 落框与清 redo 同一拍：新框进来后，被撤销的那段历史不再可重做。
      return {
        selections: commitSelection(action.kind, state.selections, action.rect),
        redo: [],
      };
    case "undo": {
      if (state.selections.length === 0) return state;
      const removed = state.selections[state.selections.length - 1];
      return {
        selections: state.selections.slice(0, -1),
        redo: [...state.redo, removed],
      };
    }
    case "redo": {
      if (state.redo.length === 0) return state;
      const restored = state.redo[state.redo.length - 1];
      return {
        selections: [...state.selections, restored],
        redo: state.redo.slice(0, -1),
      };
    }
  }
}

interface SelectionSession {
  readonly selections: NormalizedRect[];
  readonly canUndo: boolean;
  readonly canRedo: boolean;
  readonly draft: NormalizedRect | null;
  readonly begin: (event: React.PointerEvent) => void;
  readonly undo: () => void;
  readonly redo: () => void;
}

/** 一条框选 drag：按下记起点，移动实时画草稿，松手把有效草稿收进栈。 */
function useSelectionSession(
  kind: RegionSelectKind,
  toNormalised: (event: { clientX: number; clientY: number }) => RegionPoint | null,
): SelectionSession {
  const [history, dispatch] = useReducer(selectionHistoryReducer, EMPTY_SELECTION_HISTORY);
  const [draft, setDraftState] = useState<NormalizedRect | null>(null);
  const [dragging, setDragging] = useState(false);
  const dragStartRef = useRef<RegionPoint | null>(null);
  // 草稿的 ref 副本：松手那一拍 state 还没提交，直接读 state 会拿到上一帧。
  const draftRef = useRef<NormalizedRect | null>(null);
  const writeDraft = useCallback((next: NormalizedRect | null) => {
    draftRef.current = next;
    setDraftState(next);
  }, []);

  // 监听挂 window：指针滑出图外那一段也要接着算，且不依赖指针捕获。
  useEffect(() => {
    if (!dragging) return;
    const handleMove = (event: PointerEvent) => {
      const start = dragStartRef.current;
      if (start === null) return;
      const point = toNormalised(event);
      if (point === null) return;
      if (event.cancelable) event.preventDefault();
      writeDraft(normaliseRect(start, point));
    };
    const handleEnd = () => {
      const start = dragStartRef.current;
      dragStartRef.current = null;
      setDragging(false);
      const finished = draftRef.current;
      writeDraft(null);
      if (start === null) return;
      if (!isValidSelectionRect(finished)) return;
      dispatch({ type: "commit", kind, rect: finished });
    };
    window.addEventListener("pointermove", handleMove, { passive: false });
    window.addEventListener("pointerup", handleEnd);
    window.addEventListener("pointercancel", handleEnd);
    return () => {
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", handleEnd);
      window.removeEventListener("pointercancel", handleEnd);
    };
  }, [dragging, kind, toNormalised, writeDraft]);

  const begin = useCallback(
    (event: React.PointerEvent) => {
      // 真浏览器里 isPrimary 恒是布尔；jsdom 造的事件没有这一格（undefined），
      // 所以只在**显式 false**（第二根手指）时退出。
      if (event.isPrimary === false) return;
      if (event.button !== 0) return;
      const point = toNormalised(event);
      if (point === null) return;
      event.preventDefault();
      event.stopPropagation();
      dragStartRef.current = point;
      writeDraft(null);
      setDragging(true);
    },
    [toNormalised, writeDraft],
  );

  const undo = useCallback(() => {
    dispatch({ type: "undo" });
  }, []);

  const redo = useCallback(() => {
    dispatch({ type: "redo" });
  }, []);

  return {
    selections: history.selections,
    canUndo: history.selections.length > 0,
    canRedo: history.redo.length > 0,
    draft,
    begin,
    undo,
    redo,
  };
}

function useEscapeToCancel(onCancel: () => void): void {
  useEffect(() => {
    const controller = new AbortController();
    const keydown = (event: KeyboardEvent) => {
      const isEscape = event.key === "Escape";
      if (!isEscape) return;
      event.stopPropagation();
      onCancel();
    };
    document.addEventListener("keydown", keydown, {
      capture: true,
      signal: controller.signal,
    });
    return () => controller.abort();
  }, [onCancel]);
}

// ── 文案选择 ───────────────────────────────────────────────────────────

function promptLabelFor(kind: RegionSelectKind): string {
  if (kind === "erase") return REGION_SELECT_ERASE_PROMPT_LABEL;
  if (kind === "text-edit") return REGION_SELECT_TEXT_EDIT_PROMPT_LABEL;
  return REGION_SELECT_PROMPT_LABEL;
}

function promptPlaceholderFor(kind: RegionSelectKind): string {
  if (kind === "erase") return REGION_SELECT_ERASE_PROMPT_PLACEHOLDER;
  if (kind === "text-edit") return REGION_SELECT_TEXT_EDIT_PROMPT_PLACEHOLDER;
  return REGION_SELECT_PROMPT_PLACEHOLDER;
}

function promptDomId(nodeId: string, kind: RegionSelectKind): string {
  return `${nodeId}-${kind}-region-prompt`;
}

/** 任意 throw 出来的值 → 一行给人看的原因。 */
function describeThrownValue(cause: unknown): string {
  if (cause instanceof Error) return cause.message;
  return String(cause);
}

// ── 层本体 ─────────────────────────────────────────────────────────────

function RegionSelectLayer({
  request,
  onCancel,
  port,
}: RegionSelectLayerProps): ReactElement | null {
  const { kind } = request;
  const rootRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const viewport = useViewport();
  const node = useNodeOnCanvas(request.nodeId);

  // 退路那一格：节点矩形 × 视口（量不到图元素时用它，屏幕上的框依然画得出来）。
  const nodeX = node?.position.x ?? 0;
  const nodeY = node?.position.y ?? 0;
  const nodeWidth = node?.measured?.width ?? node?.width ?? 0;
  const nodeHeight = node?.measured?.height ?? node?.height ?? 0;
  const fallback = useMemo<ScreenRect>(
    () => ({
      x: nodeX * viewport.zoom + viewport.x,
      y: nodeY * viewport.zoom + viewport.y,
      width: nodeWidth * viewport.zoom,
      height: nodeHeight * viewport.zoom,
    }),
    [nodeX, nodeY, nodeWidth, nodeHeight, viewport.x, viewport.y, viewport.zoom],
  );

  const surface = useMeasuredSurface(request.nodeId, fallback, rootRef);
  const containerSize = useContainerSize(rootRef);
  // 量不到容器就退到窗口：jsdom 里 clientWidth 恒 0，退一档至少摆位是对的。
  const containerW =
    containerSize.width || (typeof window === "undefined" ? 0 : window.innerWidth);
  const containerH =
    containerSize.height || (typeof window === "undefined" ? 0 : window.innerHeight);

  const boxSelectionEnabled = kind === "text-edit";

  const toNormalised = useCallback(
    (event: { clientX: number; clientY: number }): RegionPoint | null => {
      if (surface.width <= 0 || surface.height <= 0) return null;
      const origin = rootRef.current?.getBoundingClientRect();
      return {
        x: (event.clientX - ((origin?.left ?? 0) + surface.x)) / surface.width,
        y: (event.clientY - ((origin?.top ?? 0) + surface.y)) / surface.height,
      };
    },
    [surface],
  );

  const session = useSelectionSession(kind, toNormalised);
  const [prompt, setPrompt] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const panelHeight = useTrackedHeight(
    panelRef,
    0,
    `${kind}\u0000${failure ?? ""}`,
  );
  useEscapeToCancel(onCancel);

  const markConfirmFailed = useCallback((cause: unknown) => {
    setFailure(describeThrownValue(cause));
    setConfirming(false);
  }, []);

  const handleConfirm = useCallback(async () => {
    if (confirming) return;
    const blockerReason = regionConfirmBlocker({
      kind,
      boxCount: session.selections.length,
      prompt,
    });
    if (blockerReason !== null) return;
    setConfirming(true);
    setFailure(null);
    try {
      // 只有重绘走长边预缩放闸；擦除/文字编辑仍按整张图处理。缩放等比 ⇒ 千分框不用换算。
      const downscaleOptions =
        kind === "redraw" ? { maxLongEdge: REDRAW_SOURCE_MAX_LONG_EDGE } : {};
      const source = await loadSourceAsPngBlob(
        mediaFileUrl(request.sourcePath, GATEWAY_BASE_URL, getWorkspaceCacheTag()),
        port,
        downscaleOptions,
      );
      const imageDataUri = await blobToDataUri(source.blob);
      const sourceScale: SourceScale | undefined =
        source.width !== source.sourceWidth || source.height !== source.sourceHeight
          ? {
              fromWidth: source.sourceWidth,
              fromHeight: source.sourceHeight,
              toWidth: source.width,
              toHeight: source.height,
            }
          : undefined;
      if (kind === "text-edit") {
        // 有框只交最后一个（千分坐标）；无框＝整图按提示词改，不交这个键。
        const boxes = selectionsToNormalizedBBoxes(session.selections);
        const bbox = boxes[boxes.length - 1];
        request.onSubmit({
          kind,
          imageDataUri,
          prompt,
          ...(bbox === undefined ? {} : { bbox }),
        });
      } else if (kind === "erase") {
        request.onSubmit({ kind, imageDataUri, prompt: prompt.trim() });
      } else {
        request.onSubmit({
          kind,
          imageDataUri,
          prompt: prompt.trim(),
          ...(sourceScale === undefined ? {} : { sourceScale }),
        });
      }
      // 交出去之后关层；发请求那一段的成败回卡片那一格。
      onCancel();
    } catch (cause: unknown) {
      // 失败不静默：留在层里把话说清并可重试。
      markConfirmFailed(cause);
    }
  }, [
    kind,
    request,
    prompt,
    session.selections,
    port,
    onCancel,
    confirming,
    markConfirmFailed,
  ]);

  if (node === null) return null;

  const placement = placePanelBelowSurface({
    surface,
    containerWidth: containerW,
    containerHeight: containerH,
    panelHeight,
  });
  const blocker = regionConfirmBlocker({
    kind,
    boxCount: session.selections.length,
    prompt,
  });

  return (
    <div
      ref={rootRef}
      className={`pointer-events-none absolute inset-0 ${OVERLAY_Z_CLASS}`}
      data-testid="region-select-overlay"
      data-region-select-kind={kind}
      data-region-select-state={confirming ? "confirming" : "editing"}
    >
      <SelectionBackdrop onDismiss={onCancel} />
      <SelectionSurface
        surface={surface}
        enabled={boxSelectionEnabled}
        selections={session.selections}
        draft={session.draft}
        onPointerDown={session.begin}
      />
      <div
        ref={panelRef}
        className="pointer-events-auto absolute top-0 left-0"
        style={{
          transform: `translate3d(${placement.x}px, ${placement.y}px, 0)`,
          willChange: "transform",
        }}
        data-testid="region-select-panel-wrapper"
      >
        <RegionSelectPanel
          width={placement.width}
          kind={kind}
          sourceName={request.sourceName}
          nodeId={request.nodeId}
          boxSelectionEnabled={boxSelectionEnabled}
          prompt={prompt}
          onPromptChange={setPrompt}
          count={session.selections.length}
          canUndo={session.canUndo}
          canRedo={session.canRedo}
          onUndo={session.undo}
          onRedo={session.redo}
          blocker={blocker}
          failure={failure}
          confirming={confirming}
          onCancel={onCancel}
          onConfirm={() => void handleConfirm()}
        />
      </div>
    </div>
  );
}

/** 面板摆位：优先放图下方，放不下翻到上方；左右与上下都夹进容器。 */
function placePanelBelowSurface(input: {
  readonly surface: ScreenRect;
  readonly containerWidth: number;
  readonly containerHeight: number;
  readonly panelHeight: number;
}): { readonly x: number; readonly y: number; readonly width: number } {
  const { surface, containerWidth, containerHeight } = input;
  const panelHeight = input.panelHeight > 0 ? input.panelHeight : PANEL_FALLBACK_HEIGHT;
  const belowY = surface.y + surface.height + PANEL_GAP;
  const aboveY = surface.y - PANEL_GAP - panelHeight;
  const fitsBelow = belowY + panelHeight <= containerHeight - PANEL_EDGE_MARGIN;
  const rawY = fitsBelow ? belowY : aboveY;
  const maxY = Math.max(
    PANEL_EDGE_MARGIN,
    containerHeight - PANEL_EDGE_MARGIN - panelHeight,
  );
  const y = Math.max(PANEL_EDGE_MARGIN, Math.min(rawY, maxY));
  const width = Math.max(
    0,
    Math.min(PANEL_WIDTH, containerWidth - PANEL_EDGE_MARGIN * 2),
  );
  const maxX = Math.max(PANEL_EDGE_MARGIN, containerWidth - PANEL_EDGE_MARGIN - width);
  const x = Math.max(PANEL_EDGE_MARGIN, Math.min(surface.x, maxX));
  return { x, y, width };
}

// ── 底、框选面、选区块 ─────────────────────────────────────────────────

/** 点图外那一片底 ⇒ 关层。按下与点起都落在底自己身上才算，免得「从图里拖到图外松手」
 *  被当成一次取消。 */
function SelectionBackdrop({ onDismiss }: { readonly onDismiss: () => void }): ReactElement {
  const pressedOnBackdropRef = useRef(false);
  return (
    <div
      className="pointer-events-auto absolute inset-0"
      data-testid="region-select-backdrop"
      onPointerDown={(event) => {
        pressedOnBackdropRef.current = event.target === event.currentTarget;
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget && pressedOnBackdropRef.current) onDismiss();
        pressedOnBackdropRef.current = false;
      }}
    />
  );
}

function SelectionSurface({
  surface,
  enabled,
  selections,
  draft,
  onPointerDown,
}: {
  readonly surface: ScreenRect;
  readonly enabled: boolean;
  readonly selections: readonly NormalizedRect[];
  readonly draft: NormalizedRect | null;
  readonly onPointerDown: (event: React.PointerEvent) => void;
}): ReactElement {
  return (
    <div
      className={`pointer-events-auto absolute touch-none select-none ${
        enabled ? "cursor-crosshair" : ""
      }`}
      style={{
        transform: `translate3d(${surface.x}px, ${surface.y}px, 0)`,
        width: surface.width,
        height: surface.height,
        willChange: "transform",
      }}
      data-testid="region-select-surface"
      data-region-select-boxes={enabled ? "enabled" : "disabled"}
      onPointerDown={enabled ? onPointerDown : undefined}
      onContextMenu={(event) => event.preventDefault()}
      onWheel={(event) => event.stopPropagation()}
    >
      {enabled
        ? selections.map((rect, index) => (
            <RegionBox
              key={`${rect.x1}-${rect.y1}-${rect.x2}-${rect.y2}-${index}`}
              rect={rect}
              index={index}
              surface={surface}
            />
          ))
        : null}
      {enabled && draft !== null ? (
        <div
          className={`${REGION_BOX_CLASS} border-dashed`}
          data-testid="region-select-draft"
          style={selectionStyle(draft, surface)}
        />
      ) : null}
    </div>
  );
}

/** 把一块选区摆在图上该在的地方（按面自己的像素算，方便样式断言）。 */
function selectionStyle(
  rect: NormalizedRect,
  surface: ScreenRect,
): { left: string; top: string; width: string; height: string } {
  return {
    left: `${rect.x1 * surface.width}px`,
    top: `${rect.y1 * surface.height}px`,
    width: `${(rect.x2 - rect.x1) * surface.width}px`,
    height: `${(rect.y2 - rect.y1) * surface.height}px`,
  };
}

function RegionBox({
  rect,
  index,
  surface,
}: {
  readonly rect: NormalizedRect;
  readonly index: number;
  readonly surface: ScreenRect;
}): ReactElement {
  return (
    <div
      className={REGION_BOX_CLASS}
      data-testid={`region-select-box-${index}`}
      data-box-index={index}
      style={selectionStyle(rect, surface)}
    />
  );
}

// ── 参数面板 ───────────────────────────────────────────────────────────

interface RegionSelectPanelProps {
  readonly width: number;
  readonly kind: RegionSelectKind;
  readonly sourceName: string | null;
  readonly nodeId: string;
  readonly boxSelectionEnabled: boolean;
  readonly prompt: string;
  readonly onPromptChange: (prompt: string) => void;
  readonly count: number;
  readonly canUndo: boolean;
  readonly canRedo: boolean;
  readonly onUndo: () => void;
  readonly onRedo: () => void;
  readonly blocker: string | null;
  readonly failure: string | null;
  readonly confirming: boolean;
  readonly onCancel: () => void;
  readonly onConfirm: () => void;
}

const REGION_PANEL_CARD_CLASS =
  "flex flex-col overflow-hidden rounded-lg border border-border bg-card text-card-foreground shadow-[0_10px_28px_rgba(2,2,2,.14)]";

function RegionSelectPanel(props: RegionSelectPanelProps): ReactElement {
  return (
    <div
      className={REGION_PANEL_CARD_CLASS}
      style={{ width: props.width }}
      data-testid="region-select-panel"
      // 面板上的指针/滚轮/右键都不该传给画布。
      onPointerDown={(event) => event.stopPropagation()}
      onWheel={(event) => event.stopPropagation()}
      onContextMenu={(event) => event.stopPropagation()}
    >
      <PanelTitleRow kind={props.kind} sourceName={props.sourceName} />
      {props.boxSelectionEnabled ? null : (
        <p
          className="m-0 px-4 pb-2 text-[11px] leading-[1.4] text-muted-foreground"
          data-testid="region-select-no-box-note"
        >
          当前工作流按提示词整图处理，不需要框选。
        </p>
      )}
      <PromptField
        nodeId={props.nodeId}
        kind={props.kind}
        prompt={props.prompt}
        onChange={props.onPromptChange}
      />
      {props.boxSelectionEnabled ? (
        <HistoryRow
          count={props.count}
          canUndo={props.canUndo}
          canRedo={props.canRedo}
          onUndo={props.onUndo}
          onRedo={props.onRedo}
        />
      ) : null}
      {props.blocker === null ? null : (
        <p
          className="m-0 px-4 pb-1 text-[11px] leading-[1.4] break-words text-muted-foreground"
          data-testid="region-select-blocker"
        >
          {props.blocker}
        </p>
      )}
      {props.failure === null ? null : (
        <p
          className="m-0 px-4 pb-1 text-[11px] leading-[1.4] break-words text-destructive"
          role="alert"
          data-testid="region-select-failure"
        >
          {REGION_SELECT_FAILED_LABELS[props.kind]}：{props.failure}
        </p>
      )}
      <PanelFooter
        kind={props.kind}
        confirming={props.confirming}
        disabled={props.blocker !== null || props.confirming}
        onCancel={props.onCancel}
        onConfirm={props.onConfirm}
      />
    </div>
  );
}

function PanelTitleRow({
  kind,
  sourceName,
}: {
  readonly kind: RegionSelectKind;
  readonly sourceName: string | null;
}): ReactElement {
  return (
    <div className="flex h-11 shrink-0 items-center gap-2 px-4">
      <span className="text-[13px] font-medium">{REGION_SELECT_TITLES[kind]}</span>
      <span className="min-w-0 flex-1 truncate text-right text-[12px] text-muted-foreground">
        {sourceName ?? ""}
      </span>
    </div>
  );
}

function PromptField({
  nodeId,
  kind,
  prompt,
  onChange,
}: {
  readonly nodeId: string;
  readonly kind: RegionSelectKind;
  readonly prompt: string;
  readonly onChange: (prompt: string) => void;
}): ReactElement {
  const fieldId = promptDomId(nodeId, kind);
  return (
    <div className="flex shrink-0 flex-col gap-1 px-4 pb-2">
      <label className="text-[13px] text-muted-foreground" htmlFor={fieldId}>
        {promptLabelFor(kind)}
      </label>
      <textarea
        id={fieldId}
        className="w-full resize-y rounded-sm border border-input bg-background px-1.5 py-1 font-sans text-[13px] leading-[1.4] text-foreground focus:border-ring focus:outline-none"
        rows={2}
        placeholder={promptPlaceholderFor(kind)}
        data-testid="region-select-prompt"
        value={prompt}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}

function HistoryRow({
  count,
  canUndo,
  canRedo,
  onUndo,
  onRedo,
}: {
  readonly count: number;
  readonly canUndo: boolean;
  readonly canRedo: boolean;
  readonly onUndo: () => void;
  readonly onRedo: () => void;
}): ReactElement {
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 px-4 pb-2">
      <span
        className="shrink-0 text-[13px] whitespace-nowrap text-muted-foreground tabular-nums"
        data-testid="region-select-count"
      >
        {regionSelectCountText(count)}
      </span>
      <span className="min-w-2 flex-1" />
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="border border-border"
        data-testid="region-select-undo"
        disabled={!canUndo}
        onClick={onUndo}
      >
        {REGION_SELECT_UNDO_LABEL}
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="border border-border"
        data-testid="region-select-redo"
        disabled={!canRedo}
        onClick={onRedo}
      >
        {REGION_SELECT_REDO_LABEL}
      </Button>
    </div>
  );
}

function PanelFooter({
  kind,
  confirming,
  disabled,
  onCancel,
  onConfirm,
}: {
  readonly kind: RegionSelectKind;
  readonly confirming: boolean;
  readonly disabled: boolean;
  readonly onCancel: () => void;
  readonly onConfirm: () => void;
}): ReactElement {
  return (
    <div className="flex shrink-0 items-center justify-between gap-2 border-t border-rule px-3 pt-3 pb-3">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        data-testid="region-select-cancel"
        onClick={onCancel}
      >
        {REGION_SELECT_CANCEL_LABEL}
      </Button>
      <Button
        type="button"
        variant="default"
        size="sm"
        data-testid="region-select-confirm"
        disabled={disabled}
        onClick={onConfirm}
      >
        {confirming
          ? REGION_SELECT_CONFIRMING_LABELS[kind]
          : REGION_SELECT_CONFIRM_LABELS[kind]}
      </Button>
    </div>
  );
}

// ── 图面定位 ───────────────────────────────────────────────────────────

/** 在画布 DOM 里找这个节点里那个媒体图元素；找不到/选择器解析不了回 `null`。 */
function findMediaImage(nodeId: string): HTMLImageElement | null {
  const escaped =
    typeof CSS !== "undefined" && typeof CSS.escape === "function" ? CSS.escape(nodeId) : nodeId;
  let element: Element | null = null;
  try {
    element = document.querySelector(
      `.react-flow__node[data-id="${escaped}"] [data-testid="media-node-element"]`,
    );
  } catch {
    // nodeId 是外部字符串，进了选择器就有解析风险；解析不了不是故障，退回节点矩形。
    return null;
  }
  return element instanceof HTMLImageElement ? element : null;
}

/** 图那块在屏幕上的位置：先找节点里的媒体元素，再按原图宽高比收成内接矩形；
 *  量不到就退到「节点矩形 × 视口」（`fallback`）。
 *
 * 这一格错了不会报错、只会擦错地方 ⇒ 宁可退回节点矩形，也不乱猜。
 */
export function measureImageSurface(
  nodeId: string,
  fallback: ScreenRect,
  /** 画布容器自己的屏幕矩形（量到的坐标要减掉它才是容器内坐标）。 */
  origin: { left: number; top: number } | undefined,
): ScreenRect {
  if (typeof document === "undefined") return fallback;
  const image = findMediaImage(nodeId);
  if (image === null) return fallback;
  const box = image.getBoundingClientRect();
  if (box.width <= 0 || box.height <= 0) return fallback;
  const frame: ScreenRect = {
    x: box.left - (origin?.left ?? 0),
    y: box.top - (origin?.top ?? 0),
    width: box.width,
    height: box.height,
  };
  if (image.naturalWidth > 0 && image.naturalHeight > 0) {
    return containRect(frame, image.naturalWidth / image.naturalHeight);
  }
  return frame;
}
