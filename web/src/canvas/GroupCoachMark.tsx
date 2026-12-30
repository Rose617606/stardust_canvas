/** 分组教练卡：工具条露头时浮出一次，教用户"多选 → 建组"。
 *
 * 生命周期：
 * - 延迟浮出（缺省 500ms）；记过账（localStorage 里存过本卡 id）就再也不出——
 *   任何关法（CTA / × / Escape / 自动超时）都记账，避免反复骚扰。
 * - 打开后自动关（缺省 8s）；指针悬停暂停，离开后重新计时。
 * - Escape 在捕获阶段截住并吞掉这次按键，避免画布同时响应。
 *
 * 呈现：卡片 portal 到 body 并用 fixed 定位，脱离画布滚动/裁切容器；按锚点与
 * 视口空间上下翻转，水平夹进视口，空间不足时限制高度由卡片内部滚动——
 * 保证 CTA 在任何常规窗口里都点得到。
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";

import { Button } from "../components/ui/button";

const COACH_MARK_ID = "canvas-group-intro";

/** 记账键：localStorage 里存"已经看过的卡 id"数组。 */
export const COACH_MARK_DISMISSED_STORAGE_KEY = "global.dismissedCoachMarks";

/** 浮出延迟缺省值。 */
export const COACH_MARK_OPEN_DELAY_MS = 500;

/** 自动关闭缺省值。 */
export const COACH_MARK_AUTO_DISMISS_MS = 8_000;

/** 卡片与锚点之间的间距。 */
export const COACH_MARK_PLACEMENT_GAP_PX = 8;

/** 卡片离视口边缘的最小留白（翻转与水平夹取共用）。 */
export const COACH_MARK_VIEWPORT_MARGIN_PX = 8;

/** 卡片宽度；测量失败（首帧/无排版环境）时用它兜底。 */
export const COACH_MARK_WIDTH_PX = 260;

/** 卡片层级：高于画布浮层（最高 57），低于模态对话框（60）。 */
export const COACH_MARK_Z_INDEX = 59;

export interface CoachMarkPlacementInput {
  /** 锚点的视口矩形。 */
  anchor: { top: number; bottom: number; left: number; right: number };
  /** 卡片自身像素尺寸（首帧可传 0，宽度会按兜底值算）。 */
  card: { width: number; height: number };
  /** `window.innerWidth / innerHeight`。 */
  viewport: { width: number; height: number };
}

export interface CoachMarkPlacement {
  /** 开在锚点上方（常规）还是下方（贴顶时的翻转支）。 */
  placement: "top" | "bottom";
  left: number;
  top: number;
  /** 上下都放不下时卡片的可用高度（卡片自带纵向滚动）。 */
  maxHeight?: number;
}

/** 夹取；上界小于下界时退回下界，保证任何退化窗口里位置都不越出安全区。 */
function clampWithin(value: number, lower: number, upper: number): number {
  return Math.min(Math.max(value, lower), Math.max(lower, upper));
}

/** 锚点边缘到视口边缘之间可用的空间（扣掉间距与留白）。 */
function remainingSpace(edgeDistance: number): number {
  return Math.max(0, edgeDistance - COACH_MARK_PLACEMENT_GAP_PX - COACH_MARK_VIEWPORT_MARGIN_PX);
}

/** 选边：优先上方；上方不够就下方；都不够选空间大的一侧。 */
function choosePlacement(
  spaceAbove: number,
  spaceBelow: number,
  cardHeight: number,
): "top" | "bottom" {
  if (cardHeight <= spaceAbove) return "top";
  if (cardHeight <= spaceBelow) return "bottom";
  return spaceBelow >= spaceAbove ? "bottom" : "top";
}

/**
 * 纯函数：锚点 ＋ 卡片尺寸 ＋ 视口 → fixed 定位与翻转方向。
 *
 * 判据顺序：
 * 1. 上方放得下 ⇒ 朝上、右对齐锚点；
 * 2. 上方不够、下方放得下 ⇒ 朝下（工具条贴顶时的常态）；
 * 3. 都放不下 ⇒ 选空间大的一侧，并给 `maxHeight` 让卡片内部滚动；
 * 4. 水平方向永远夹在视口安全区内。
 */
export function resolveCoachMarkPlacement({
  anchor,
  card,
  viewport,
}: CoachMarkPlacementInput): CoachMarkPlacement {
  const gap = COACH_MARK_PLACEMENT_GAP_PX;
  const margin = COACH_MARK_VIEWPORT_MARGIN_PX;
  const spaceAbove = remainingSpace(anchor.top);
  const spaceBelow = remainingSpace(viewport.height - anchor.bottom);
  const placement = choosePlacement(spaceAbove, spaceBelow, card.height);

  const room = placement === "top" ? spaceAbove : spaceBelow;
  const needsScroll = card.height > room;
  const renderedHeight = needsScroll ? room : card.height;
  const preferredTop =
    placement === "top" ? anchor.top - gap - renderedHeight : anchor.bottom + gap;
  const top = clampWithin(preferredTop, margin, viewport.height - margin - renderedHeight);
  const left = clampWithin(
    anchor.right - card.width,
    margin,
    viewport.width - margin - card.width,
  );

  if (needsScroll) {
    return { placement, left, top, maxHeight: Math.max(0, room) };
  }
  return { placement, left, top };
}

export const GROUP_COACH_MARK_TITLE = "素材编组";
export const GROUP_COACH_MARK_DESC =
  "画布乱了？多选几个节点（Ctrl+点击或框选），再点「建组」把它们收进一组。";
export const GROUP_COACH_MARK_CTA = "我知道了";

/** 读"看过的卡 id"表；坏 JSON / 不可读 / 非数组一律当空表（容错方向＝宁可不记账也不崩）。 */
function readSeenMarkIds(): string[] {
  try {
    const raw = globalThis.localStorage?.getItem(COACH_MARK_DISMISSED_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    const list = Array.isArray(parsed) ? parsed : [];
    return list.filter((entry): entry is string => typeof entry === "string");
  } catch {
    return [];
  }
}

function hasSeenCoachMark(): boolean {
  return readSeenMarkIds().includes(COACH_MARK_ID);
}

/** 记账。写不进去也当"看过了"——本会话由组件 state 兜住，不再重开。 */
function rememberCoachMarkSeen(): void {
  try {
    const seen = readSeenMarkIds();
    if (seen.includes(COACH_MARK_ID)) return;
    globalThis.localStorage?.setItem(
      COACH_MARK_DISMISSED_STORAGE_KEY,
      JSON.stringify([...seen, COACH_MARK_ID]),
    );
  } catch {
    // localStorage 不可用：调用方已经置了关闭标记，本会话不会再出现。
  }
}

interface TimerSlot {
  handle: ReturnType<typeof setTimeout> | null;
}

function createTimerSlot(): TimerSlot {
  return { handle: null };
}

function stopTimer(slot: TimerSlot): void {
  const handle = slot.handle;
  if (handle === null) return;
  clearTimeout(handle);
  slot.handle = null;
}

function armTimer(slot: TimerSlot, delayMs: number, run: () => void): void {
  stopTimer(slot);
  slot.handle = setTimeout(() => {
    slot.handle = null;
    run();
  }, delayMs);
}

/** 组件生命周期内需要随手读写、但不该触发渲染的那几格。 */
interface CoachMarkSession {
  dismissed: boolean;
  hovered: boolean;
  autoClose: TimerSlot;
}

function createSession(): CoachMarkSession {
  return { dismissed: false, hovered: false, autoClose: createTimerSlot() };
}

/** 从锚点与卡片量出 fixed 位置。 */
function measurePlacement(anchor: HTMLElement, card: HTMLElement): CoachMarkPlacement {
  const anchorBox = anchor.getBoundingClientRect();
  const cardBox = card.getBoundingClientRect();
  const measuredWidth = cardBox.width > 0 ? cardBox.width : COACH_MARK_WIDTH_PX;
  return resolveCoachMarkPlacement({
    anchor: {
      top: anchorBox.top,
      bottom: anchorBox.bottom,
      left: anchorBox.left,
      right: anchorBox.right,
    },
    card: { width: measuredWidth, height: cardBox.height },
    viewport: { width: window.innerWidth, height: window.innerHeight },
  });
}

function subscribeEvent(
  target: Window,
  type: string,
  listener: (event: Event) => void,
  capture = false,
): () => void {
  target.addEventListener(type, listener, capture);
  return () => {
    target.removeEventListener(type, listener, capture);
  };
}

/** 订阅视口变化（resize / 捕获阶段 scroll）与卡片尺寸变化；返回统一退订。 */
function watchViewport(onChange: () => void, card: Element): () => void {
  const unsubscribers = [
    subscribeEvent(window, "resize", onChange),
    subscribeEvent(window, "scroll", onChange, true),
  ];
  const observer =
    typeof ResizeObserver === "undefined" ? null : new ResizeObserver(onChange);
  if (observer !== null) observer.observe(card);
  return () => {
    for (const unsubscribe of unsubscribers) unsubscribe();
    observer?.disconnect();
  };
}

/**
 * 打开期间按"锚点矩形 ＋ 卡片实测尺寸 ＋ 视口"计算 fixed 位置；
 * resize、捕获阶段 scroll（滚动容器不冒泡）与卡片尺寸变化时重算。
 */
function useAnchoredPlacement(
  visible: boolean,
  anchorRef: RefObject<HTMLSpanElement | null>,
  cardRef: RefObject<HTMLDivElement | null>,
): CoachMarkPlacement | null {
  const [placement, setPlacement] = useState<CoachMarkPlacement | null>(null);

  useLayoutEffect((): (() => void) | undefined => {
    const card = visible ? cardRef.current : null;
    if (card === null) return undefined;

    const measure = (): void => {
      const anchorElement = anchorRef.current;
      if (anchorElement === null) return;
      setPlacement(measurePlacement(anchorElement, card));
    };

    measure();
    return watchViewport(measure, card);
  }, [visible, anchorRef, cardRef]);

  // 关闭后清位置：下次打开重新测量，避免闪一帧旧位置。
  useEffect(() => {
    if (visible) return;
    setPlacement(null);
  }, [visible]);

  return placement;
}

const FIXED_POSITION = "fixed" as const;

/** 卡片定位样式：首帧未量到位置时隐藏但占位；空间不足时内部滚动。 */
function cardStyle(placement: CoachMarkPlacement | null): CSSProperties {
  const base: CSSProperties = {
    position: FIXED_POSITION,
    left: placement?.left ?? 0,
    top: placement?.top ?? 0,
    zIndex: COACH_MARK_Z_INDEX,
    visibility: placement ? "visible" : "hidden",
  };
  if (placement?.maxHeight === undefined) return base;
  return { ...base, maxHeight: placement.maxHeight, overflowY: "auto" };
}

function canRenderPortal(): boolean {
  return typeof document !== "undefined";
}

/** 把这次按键从画布手里截下来。 */
const stopPropagation = (event: { stopPropagation(): void }): void => event.stopPropagation();

interface CoachMarkHeaderProps {
  onDismiss: () => void;
}

/** 关闭钮走 ui/button：本仓没有全局按钮样式重置，裸 `<button>` 会落 UA 默认皮。 */
function CoachMarkCloseButton({ onDismiss }: CoachMarkHeaderProps) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      aria-label="关闭"
      onClick={onDismiss}
      className="size-6 text-muted-foreground"
    >
      <X aria-hidden="true" className="size-3.5" />
    </Button>
  );
}

function CoachMarkHeader({ onDismiss }: CoachMarkHeaderProps) {
  return (
    <div className="flex items-start justify-between gap-2">
      <div className="text-[13px] leading-tight font-medium text-foreground">
        {GROUP_COACH_MARK_TITLE}
      </div>
      <CoachMarkCloseButton onDismiss={onDismiss} />
    </div>
  );
}

export interface GroupCoachMarkProps {
  /** 浮出延迟（测试可注入短值）。 */
  openDelayMs?: number;
  /** 自动关闭时间（测试可注入短值）。 */
  autoCloseMs?: number;
}

/**
 * 一张"看一次就走"的教练卡。只在工具条露头时挂载，因此"是否该出现"
 * 由挂载本身表达，组件不再自己判断选择数。
 */
export function GroupCoachMark({
  openDelayMs = COACH_MARK_OPEN_DELAY_MS,
  autoCloseMs = COACH_MARK_AUTO_DISMISS_MS,
}: GroupCoachMarkProps): ReactNode {
  const [visible, setVisible] = useState(false);
  const sessionRef = useRef<CoachMarkSession>(createSession());
  /** 锚点留在工具条容器里，只用来量位置；卡片本体 portal 到 body。 */
  const anchorRef = useRef<HTMLSpanElement | null>(null);
  const cardRef = useRef<HTMLDivElement | null>(null);
  const placement = useAnchoredPlacement(visible, anchorRef, cardRef);

  const stopAutoClose = useCallback((): void => {
    stopTimer(sessionRef.current.autoClose);
  }, []);

  /** 关闭：任何一条关法都走这里，统一记账。 */
  const dismiss = useCallback((): void => {
    if (sessionRef.current.dismissed) return;
    sessionRef.current.dismissed = true;
    stopAutoClose();
    rememberCoachMarkSeen();
    setVisible(false);
  }, [stopAutoClose]);

  // 浮出：没看过才排延迟；看过则标记"本会话不再出现"。
  useEffect(() => {
    if (hasSeenCoachMark()) {
      sessionRef.current.dismissed = true;
      return;
    }
    const openSlot = createTimerSlot();
    armTimer(openSlot, openDelayMs, () => {
      if (!sessionRef.current.dismissed) setVisible(true);
    });
    return () => stopTimer(openSlot);
  }, [openDelayMs]);

  const armAutoClose = useCallback((): void => {
    armTimer(sessionRef.current.autoClose, autoCloseMs, () => {
      if (!sessionRef.current.hovered) dismiss();
    });
  }, [autoCloseMs, dismiss]);

  useEffect(() => {
    if (!visible) return;
    armAutoClose();
    return stopAutoClose;
  }, [visible, armAutoClose, stopAutoClose]);

  // Escape：捕获阶段监听并吞掉这次按键（不往下传给画布）。
  useEffect(() => {
    if (!visible) return;
    const onKeyDown = (event: Event): void => {
      if (!(event instanceof KeyboardEvent)) return;
      if (event.key === "Escape") {
        stopPropagation(event);
        dismiss();
      }
    };
    return subscribeEvent(window, "keydown", onKeyDown, true);
  }, [visible, dismiss]);

  // 悬停暂停、离开重启。
  const handlePointerEnter = useCallback((): void => {
    sessionRef.current.hovered = true;
    stopAutoClose();
  }, [stopAutoClose]);

  const handlePointerLeave = useCallback((): void => {
    sessionRef.current.hovered = false;
    if (visible) armAutoClose();
  }, [visible, armAutoClose]);

  if (!visible) return null;
  if (!canRenderPortal()) return null;

  return (
    <>
      {/* 只用于测量锚点；卡片本体走 portal，不依赖 CSS 包含块。 */}
      <span
        ref={anchorRef}
        aria-hidden="true"
        className="pointer-events-none absolute top-0 right-0 size-0"
      />
      {createPortal(
        <div
          ref={cardRef}
          role="dialog"
          aria-label={GROUP_COACH_MARK_TITLE}
          data-action-ui-id="coach-mark-canvas-group-intro"
          // 证据口：真机可读它判断贴顶时是否翻到下方。
          data-placement={placement?.placement ?? "bottom"}
          style={cardStyle(placement)}
          onPointerEnter={handlePointerEnter}
          onPointerLeave={handlePointerLeave}
          className="w-[260px] rounded-xl border border-border bg-popover p-3 text-left shadow-pop"
        >
          <CoachMarkHeader onDismiss={dismiss} />
          <p className="mt-1.5 text-[12px] leading-[1.5] text-muted-foreground">
            {GROUP_COACH_MARK_DESC}
          </p>
          <div className="mt-2 flex justify-end">
            <Button type="button" size="sm" variant="secondary" onClick={dismiss}>
              {GROUP_COACH_MARK_CTA}
            </Button>
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}
