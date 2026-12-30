/** 扩图模式层 —— 画布上那一片「拖目标画幅 + 调参数」的编辑覆盖层。
 *
 * 这一层负责三件事：
 * 1. 在源图上画一个可拖、可缩放的目标框：八颗柄调边角，框身整块平移；框上方实时
 *    显示最终画布尺寸（不是原图尺寸）。
 * 2. 框旁边浮一块参数面板：缩放档位、预设族、比例表、提示词；档位触到输出上限时
 *    给出人话原因（哪条边超了、最多能到多大）。
 * 3. 点「生成」时把**源图 PNG** 与四个扩边量交给卡片，然后关层；读图/换算失败则
 *    留在层里把原因说清（可重试），不吞掉。
 *
 * 数据从哪来：
 * - 「当前开哪一张」走 React context（`OutpaintModeProvider`），层本体挂成画布的兄弟；
 * - 节点位置/尺寸与视口从 React Flow 订阅，框跟着画布平移缩放走；
 * - 源图真实像素在开层时量一次——节点上声明的宽高可能过期，读数与判限都以量到的为准。
 *
 * 几何换算全部委托给 `outpaintGeometry.ts` 与 `outpaintComposite.ts` 的纯函数；
 * 本组件只做接线、布局与上屏。
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactElement, RefObject } from "react";
import { useStore, useViewport } from "@xyflow/react";
import { Button } from "../components/ui/button";
import { NativeSelect, NativeSelectOption } from "../components/ui/native-select";
import { Textarea } from "../components/ui/textarea";
import { attachOutpaintPrompt } from "./mediaEditOps";
import { GATEWAY_BASE_URL, mediaFileUrl } from "../api/mediaUrl";
// 同名文件在不同工作区不能共用浏览器缓存键——URL 带上当前工作区身份。
import { getWorkspaceCacheTag } from "../api/workspaceTag";
import {
  type OutpaintCompositePort,
  type OutpaintOffsets,
  MAX_OUTPAINT_OUTPUT_SHORT_SIDE,
  loadOutpaintSource,
  measureImageSize,
  outpaintOutputSize,
  outpaintOutputSizeForPixelParams,
  outpaintSourceScaledSize,
  pixelParamsToOutpaintOffsets,
} from "./outpaintComposite";
import {
  DEFAULT_IMAGE_OFFSET,
  DEFAULT_OUTPAINT,
  MAX_OUTPAINT_OUTPUT_LONGEST,
  OUTPAINT_SCALE_OPTIONS,
  type OutpaintHandle,
  type OutpaintImageOffset,
  type OutpaintRect,
  calcOutpaintRect,
  calcOutpaintRectMove,
  clampImageOffset,
  outpaintRectForAspectRatio,
  rectToPixelParams,
  scaleRectAroundCenter,
} from "./outpaintGeometry";
import {
  DEFAULT_OUTPAINT_ITEM_ID,
  OUTPAINT_CANCEL_LABEL,
  OUTPAINT_CONFIRMING_LABEL,
  OUTPAINT_CONFIRM_LABEL,
  OUTPAINT_FAILED_MESSAGE,
  OUTPAINT_PANEL_TITLE,
  OUTPAINT_PRESET_ITEMS,
  OUTPAINT_PRESET_LABELS,
  OUTPAINT_PRESET_LABEL_TEXT,
  OUTPAINT_PRESETS,
  OUTPAINT_PROMPT_LABEL,
  OUTPAINT_PROMPT_PLACEHOLDER,
  OUTPAINT_SCALE_LABEL,
  type OutpaintPreset,
  type OutpaintRatioItem,
} from "./outpaintPresets";

// ── 布局常量 ───────────────────────────────────────────────────────────

/** 框与面板之间、面板与容器边之间留的气口。 */
const PANEL_GAP = 16;
const PANEL_WIDTH = 260;
/** 面板还没量到真高度时的缺省值（竖着摆位用）。 */
const PANEL_MIN_HEIGHT = 480;
const PANEL_EDGE_MARGIN = 8;
/** 比例图标最长边。 */
const RATIO_GLYPH_MAX_SIDE = 14;
/** 本层盖过画布上所有小浮件（水印 chip、工具浮钮那一排），与对话框同档。 */
const OVERLAY_Z_CLASS = "z-[60]";
/** 档位列表的连接词。 */
const SCALE_LIST_SEPARATOR = "、";
const ALIGNED_OUTPUT_NOTE = "8 对齐后的真实输出";

interface ScreenSize {
  readonly width: number;
  readonly height: number;
}

interface OutputSize {
  readonly width: number;
  readonly height: number;
}

// ── 输出上限的人话说明 ──────────────────────────────────────────────────

interface ScaleLimitNoteInput {
  readonly disabledScales: ReadonlySet<number>;
  /** 被输出短边上限判死的档位（与长边原因分开，才能说清该调哪一边）。 */
  readonly shortLimitedScales: ReadonlySet<number>;
  /** 被输出长边上限判死的档位。 */
  readonly longLimitedScales: ReadonlySet<number>;
  readonly baseRect: OutpaintRect;
  readonly baseShortPx: number;
  readonly baseLongestPx: number;
  readonly sourceWidth: number;
  readonly sourceHeight: number;
}

function formatScaleList(scales: ReadonlySet<number>): string {
  return OUTPAINT_SCALE_OPTIONS.filter((scale) => scales.has(scale))
    .map((scale) => `${scale}x`)
    .join(SCALE_LIST_SEPARATOR);
}

/** 在上限内从中心拉到最紧的那一档，算出 8 对齐后的真实输出。
 *
 * 返回 `null` ＝ 这一跳算不出（夹取后仍超限）：调用方退回「请把框调小」，
 * 不编一个没算过的尺寸。
 */
function largestOutputWithinLimits(
  baseRect: OutpaintRect,
  baseShortPx: number,
  baseLongestPx: number,
  sourceWidth: number,
  sourceHeight: number,
): OutputSize | null {
  if (!Number.isFinite(baseShortPx) || baseShortPx <= 0) return null;
  if (!Number.isFinite(baseLongestPx) || baseLongestPx <= 0) return null;
  try {
    const tightestScale = Math.min(
      MAX_OUTPAINT_OUTPUT_SHORT_SIDE / baseShortPx,
      MAX_OUTPAINT_OUTPUT_LONGEST / baseLongestPx,
    );
    if (!Number.isFinite(tightestScale) || tightestScale <= 0) return null;
    // 选中比例/档位那一跳会把偏移夹回框内，这里的试算基准就是 `(0,0)`。
    const limitRect = scaleRectAroundCenter(baseRect, tightestScale);
    const params = rectToPixelParams(limitRect, DEFAULT_IMAGE_OFFSET, sourceWidth, sourceHeight);
    const size = outpaintOutputSizeForPixelParams(params, sourceWidth, sourceHeight);
    if (!Number.isFinite(size.width) || !Number.isFinite(size.height)) return null;
    const shortSide = Math.min(size.width, size.height);
    const longestSide = Math.max(size.width, size.height);
    if (shortSide <= 0 || shortSide > MAX_OUTPAINT_OUTPUT_SHORT_SIDE) return null;
    if (longestSide > MAX_OUTPAINT_OUTPUT_LONGEST) return null;
    return size;
  } catch (error) {
    // 这只是「尽量给个真实读数」的试算；算不出不是故障，退化说法由调用方负责。
    // 仍记一条 warn：真机上若反复走退化分支，排障能看见根因。
    console.warn("[outpaint] 输出上限试算失败，退化为上限说明", error);
    return null;
  }
}

/** 有档位被禁用时那一行说明；没有 ⇒ `null`（不常驻）。
 *
 * 短边与长边是两条判据：禁用原因混成一句会让用户改错边，所以分开说。
 */
function describeScaleLimit(input: ScaleLimitNoteInput): string | null {
  if (input.disabledScales.size === 0) return null;
  const scaleList = formatScaleList(input.disabledScales);
  const shortPx = Math.round(input.baseShortPx);
  const longestPx = Math.round(input.baseLongestPx);

  // 基准框自己就超上限：连 1x 都交不出去，先叫人把框调小。
  if (input.baseShortPx > MAX_OUTPAINT_OUTPUT_SHORT_SIDE) {
    return (
      `当前框短边尺寸 ${shortPx}px 已超过 ${MAX_OUTPAINT_OUTPUT_SHORT_SIDE}px 上限，` +
      `1x 也无法提交，请把框调小`
    );
  }
  if (input.baseLongestPx > MAX_OUTPAINT_OUTPUT_LONGEST) {
    return (
      `当前框长边尺寸 ${longestPx}px 已超过 ${MAX_OUTPAINT_OUTPUT_LONGEST}px 上限，` +
      `1x 也无法提交，请把框调小`
    );
  }

  const shortBlocked = input.shortLimitedScales.size > 0;
  const longBlocked = input.longLimitedScales.size > 0;
  if (shortBlocked && longBlocked) {
    return (
      `当前框短边尺寸 ${shortPx}px（输出上限 ${MAX_OUTPAINT_OUTPUT_SHORT_SIDE}px）、` +
      `长边尺寸 ${longestPx}px（输出长边上限 ${MAX_OUTPAINT_OUTPUT_LONGEST}px），` +
      `${scaleList} 不可用；请把框调小`
    );
  }
  if (shortBlocked) {
    const head =
      `当前框短边尺寸 ${shortPx}px，输出上限 ${MAX_OUTPAINT_OUTPUT_SHORT_SIDE}px，` +
      `${scaleList} 不可用；`;
    const largest = largestOutputWithinLimits(
      input.baseRect,
      input.baseShortPx,
      input.baseLongestPx,
      input.sourceWidth,
      input.sourceHeight,
    );
    return largest === null
      ? `${head}请把框调小`
      : `${head}最多到 ${largest.width}×${largest.height}（${ALIGNED_OUTPUT_NOTE}）`;
  }
  // 只剩长边这一把：短边还好，长边撑爆 ⇒ 说清是长边。
  return (
    `当前框长边尺寸 ${longestPx}px，输出长边上限 ${MAX_OUTPAINT_OUTPUT_LONGEST}px，` +
    `${scaleList} 不可用；请把框调小`
  );
}

// ── 档位可用性评估 ─────────────────────────────────────────────────────

interface ScaleLimits {
  readonly disabledScales: ReadonlySet<number>;
  readonly note: string | null;
}

const NO_SCALE_LIMITS: ScaleLimits = { disabledScales: new Set<number>(), note: null };

/** 一档放大后 8 对齐的真实输出；算不出（坏值/超限）回 `null`，由调用方按不可用处理。 */
function outputAtScale(
  baseRect: OutpaintRect,
  scale: number,
  sourceWidth: number,
  sourceHeight: number,
): OutputSize | null {
  try {
    const scaledRect = scaleRectAroundCenter(baseRect, scale);
    const params = rectToPixelParams(scaledRect, DEFAULT_IMAGE_OFFSET, sourceWidth, sourceHeight);
    return outpaintOutputSizeForPixelParams(params, sourceWidth, sourceHeight);
  } catch (error) {
    // 不编尺寸：算不出就按不可用；真机上反复走这里要能排障。
    console.warn("[outpaint] 档位输出试算失败，按不可用处理", error);
    return null;
  }
}

interface ScaleLimitQuery {
  readonly sourceWidth: number;
  readonly sourceHeight: number;
  readonly imageAspect: number;
  readonly selectedItem: OutpaintRatioItem | null;
  readonly currentRect: OutpaintRect;
}

function evaluateScaleLimits(query: ScaleLimitQuery): ScaleLimits {
  const { sourceWidth, sourceHeight, imageAspect, selectedItem, currentRect } = query;
  if (sourceWidth <= 0 || sourceHeight <= 0) return NO_SCALE_LIMITS;
  // 选中了比例项 ⇒ 以「该比例在 1x 下的框」为基准；没选 ⇒ 以当前框为基准。
  const baseRect = selectedItem
    ? outpaintRectForAspectRatio(selectedItem.ratio, imageAspect)
    : currentRect;
  const baseShortPx = Math.min(baseRect.width * sourceWidth, baseRect.height * sourceHeight);
  const baseLongestPx = Math.max(baseRect.width * sourceWidth, baseRect.height * sourceHeight);

  const disabled = new Set<number>();
  const shortLimited = new Set<number>();
  const longLimited = new Set<number>();
  for (const scale of OUTPAINT_SCALE_OPTIONS) {
    // 1x 是基准框：用户还能把它拖大，拖过头由确认那一跳明确报错。这里若把 1 也禁掉，
    // 下面的「退回最大可用档」会把用户拖出来的框静默重置回原图大小。
    if (scale === 1) continue;
    const output = outputAtScale(baseRect, scale, sourceWidth, sourceHeight);
    if (output === null) {
      disabled.add(scale);
      continue;
    }
    // 判限用缩放后 8 对齐的真实输出，不用名义值（差几像素会放过边界坏值）。
    const shortSide = Math.min(output.width, output.height);
    const longestSide = Math.max(output.width, output.height);
    if (shortSide > MAX_OUTPAINT_OUTPUT_SHORT_SIDE) {
      disabled.add(scale);
      shortLimited.add(scale);
    }
    if (longestSide > MAX_OUTPAINT_OUTPUT_LONGEST) {
      disabled.add(scale);
      longLimited.add(scale);
    }
  }

  return {
    disabledScales: disabled,
    note: describeScaleLimit({
      disabledScales: disabled,
      shortLimitedScales: shortLimited,
      longLimitedScales: longLimited,
      baseRect,
      baseShortPx,
      baseLongestPx,
      sourceWidth,
      sourceHeight,
    }),
  };
}

/** 当前档位被禁用时就近退到最大可用档；`1x` 永不被禁（循环里跳过），所以一定有解。 */
function pickFallbackScale(disabled: ReadonlySet<number>): number {
  let candidate: number = OUTPAINT_SCALE_OPTIONS[0];
  for (const scale of OUTPAINT_SCALE_OPTIONS) {
    if (!disabled.has(scale)) candidate = scale;
  }
  return candidate;
}

/** 主指针的按下（左键 / 触控主点）。jsdom 的合成事件没有 isPrimary 这一格，
 * 只在显式 false（第二根手指）时拒绝。 */
function acceptsPointerGesture(event: React.PointerEvent): boolean {
  if (event.button !== 0) return false;
  return event.isPrimary !== false;
}

/** 指针手势统一消费：不让默认行为（选中/拖动）与冒泡传给画布。 */
function consumePointerGesture(event: React.PointerEvent): void {
  event.preventDefault();
  event.stopPropagation();
}

/** 任意 throw 出来的值 → 一行给人看的原因。 */
function thrownValueMessage(cause: unknown): string {
  if (cause instanceof Error) return cause.message;
  return String(cause);
}

// ── 开层那一口（context）──────────────────────────────────────────────

/** 开启一层扩图要的全部输入。 */
export interface OutpaintModeRequest {
  readonly nodeId: string;
  /** 源图的工作区相对路径（取图按它）。 */
  readonly sourcePath: string;
  /** 框上方说明里的名字；缺了就只显示尺寸。 */
  readonly sourceName: string | null;
  /** 模式层的产物：源图（PNG 换壳）＋ 四个扩边量 ＋ 最终画布尺寸 ＋ 提示词。 */
  readonly onSubmit: (payload: OutpaintConfirmPayload) => void;
}

/** 确认时交给卡片的那一份。
 *
 * 图是**源图**（PNG 换壳、不铺底、不扩边），扩边信息走 `offsets`；
 * `targetWidth/Height` 是最终画布尺寸（8 对齐后的真实输出），供读数与请求体使用。
 */
export interface OutpaintConfirmPayload {
  readonly imageDataUri: string;
  readonly offsets: OutpaintOffsets;
  readonly targetWidth: number;
  readonly targetHeight: number;
  /** 用户写的扩图指令；空串＝货单模板默认提示词。
   *
   * 可选＝不让只给前五格的旧调用方在编译期变红。
   */
  readonly prompt?: string;
}

export interface OutpaintModeContextValue {
  /** 当前开着的那一张（`null` ＝没有开层）。 */
  readonly active: OutpaintModeRequest | null;
  startOutpaint(request: OutpaintModeRequest): void;
  cancelOutpaint(): void;
}

const OutpaintModeContext = createContext<OutpaintModeContextValue | null>(null);

export const OutpaintModeProvider = OutpaintModeContext.Provider;

/** 卡片那一头：拿到「开一层」那一口。
 *
 * 没装 provider 时回 `null`——卡片据此停手，而不是把状态改成「跑着」却永远等不到层。
 */
export function useOutpaintMode(): OutpaintModeContextValue | null {
  return useContext(OutpaintModeContext);
}

// ── 层入口 ─────────────────────────────────────────────────────────────

export interface OutpaintModeOverlayProps {
  /** 注入用（测试给假件；生产缺省＝真 DOM）。 */
  readonly port?: OutpaintCompositePort;
}

/** 画布上那一层。必须是 React Flow 的兄弟而不是 children：
 *  children 落在被 transform 的 viewport 里，框往节点外长会被那道变换拖歪。
 */
export function OutpaintModeOverlay({ port }: OutpaintModeOverlayProps = {}): ReactElement | null {
  const mode = useContext(OutpaintModeContext);
  const active = mode?.active ?? null;
  const cancel = mode?.cancelOutpaint;
  if (active === null || cancel === undefined) return null;
  return <OutpaintModeLayer request={active} onCancel={cancel} port={port} />;
}

interface OutpaintModeLayerProps {
  readonly request: OutpaintModeRequest;
  readonly onCancel: () => void;
  readonly port?: OutpaintCompositePort;
}

// ── 量源图 / 量容器 / 跟踪面板高度 ─────────────────────────────────────

/** 开层时量一次源图的真实像素。量不到就明确报错，不拿节点上可能过期的声明顶替。 */
function useMeasuredSource(
  sourceUrl: string,
  port: OutpaintCompositePort | undefined,
): { readonly measured: ScreenSize | null; readonly error: string | null } {
  const [measured, setMeasured] = useState<ScreenSize | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setMeasured(null);
    setError(null);
    measureImageSize(sourceUrl, port)
      .then((size) => {
        if (active) setMeasured(size);
      })
      .catch((cause: unknown) => {
        if (active) setError(thrownValueMessage(cause));
      });
    return () => {
      active = false;
    };
  }, [port, sourceUrl]);

  return { measured, error };
}

/** 容器自己的像素尺寸；窗口变化要重读（面板摆位按容器宽算）。 */
function useContainerSize(ref: RefObject<HTMLDivElement | null>): ScreenSize {
  const [size, setSize] = useState<ScreenSize>({ width: 0, height: 0 });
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

/** 跟踪元素的实际高度（面板真高度随比例条数/失败行变，竖着摆位要用）。
 * `watchKey` 变化时重读一次：内容变了，高度也可能变。 */
function useTrackedHeight(
  ref: RefObject<HTMLElement | null>,
  fallbackHeight: number,
  watchKey: unknown,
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

/** Esc 关层：capture 阶段先接住，免得画布更里层的处理器先吃掉。
 * 监听与注销用 AbortController 绑定，卸载即移除。 */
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

// ── 框的状态与拖动 ─────────────────────────────────────────────────────

interface FrameGeometry {
  readonly rect: OutpaintRect;
  readonly offset: OutpaintImageOffset;
}

interface DragAnchor {
  readonly startX: number;
  readonly startY: number;
  readonly rect: OutpaintRect;
  readonly offset: OutpaintImageOffset;
  readonly handle: OutpaintHandle | null;
}

interface OutpaintFrameState {
  readonly rect: OutpaintRect;
  readonly offset: OutpaintImageOffset;
  readonly selectedItem: OutpaintRatioItem | null;
  readonly selectedItemId: string | null;
  readonly scale: number;
  readonly isDragging: boolean;
  readonly beginDrag: (event: React.PointerEvent, handle: OutpaintHandle | null) => void;
  readonly selectItem: (item: OutpaintRatioItem) => void;
  readonly selectScale: (scale: number) => void;
}

const DEFAULT_RATIO_ITEM: OutpaintRatioItem | null =
  OUTPAINT_PRESET_ITEMS.general.find((item) => item.id === DEFAULT_OUTPAINT_ITEM_ID) ?? null;

/** 选中的比例项 → 它在 1x 下的基准框；没选比例就用缺省框。 */
function baseRectForChoice(item: OutpaintRatioItem | null, imageAspect: number): OutpaintRect {
  return item ? outpaintRectForAspectRatio(item.ratio, imageAspect) : DEFAULT_OUTPAINT;
}

function useOutpaintFrame(
  containerWidth: number,
  containerHeight: number,
  imageAspect: number,
): OutpaintFrameState {
  const [geometry, setGeometry] = useState<FrameGeometry>({
    rect: DEFAULT_OUTPAINT,
    offset: DEFAULT_IMAGE_OFFSET,
  });
  const [selectedItem, setSelectedItem] = useState<OutpaintRatioItem | null>(DEFAULT_RATIO_ITEM);
  const [scale, setScale] = useState(1);
  const [isDragging, setIsDragging] = useState(false);
  const dragAnchorRef = useRef<DragAnchor | null>(null);
  // 拖动监听挂在 window 上，闭包里那份容器尺寸可能已经过期 ⇒ 走 ref 读最新的。
  const containerRef = useRef({ width: containerWidth, height: containerHeight });
  containerRef.current = { width: containerWidth, height: containerHeight };

  const applyRatio = useCallback(
    (item: OutpaintRatioItem | null, targetScale: number) => {
      const baseRect = baseRectForChoice(item, imageAspect);
      const rect = scaleRectAroundCenter(baseRect, targetScale);
      setGeometry({ rect, offset: clampImageOffset(rect, DEFAULT_IMAGE_OFFSET) });
    },
    [imageAspect],
  );

  useEffect(() => {
    if (!isDragging) return;
    const handleMove = (event: PointerEvent) => {
      const anchor = dragAnchorRef.current;
      if (anchor === null) return;
      const { width, height } = containerRef.current;
      if (!width || !height) return;
      if (event.cancelable) event.preventDefault();
      const deltaX = (event.clientX - anchor.startX) / width;
      const deltaY = (event.clientY - anchor.startY) / height;
      if (anchor.handle === null) {
        setGeometry((current) => ({
          ...current,
          rect: calcOutpaintRectMove({ initialRect: anchor.rect, deltaX, deltaY }),
        }));
        return;
      }
      const rect = calcOutpaintRect({
        initialRect: anchor.rect,
        deltaX,
        deltaY,
        handle: anchor.handle,
      });
      setGeometry({ rect, offset: clampImageOffset(rect, anchor.offset) });
    };
    const handleEnd = () => {
      const resized = dragAnchorRef.current?.handle != null;
      dragAnchorRef.current = null;
      setIsDragging(false);
      // 拖过手柄之后框已经不是那个比例了：选中项作废、档位归 1，
      // 免得面板上还亮着旧值让读数骗人。
      if (!resized) return;
      setSelectedItem(null);
      setScale(1);
    };
    window.addEventListener("pointermove", handleMove, { passive: false });
    window.addEventListener("pointerup", handleEnd);
    window.addEventListener("pointercancel", handleEnd);
    return () => {
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", handleEnd);
      window.removeEventListener("pointercancel", handleEnd);
    };
  }, [isDragging]);

  const beginDrag = useCallback(
    (event: React.PointerEvent, handle: OutpaintHandle | null) => {
      // jsdom 的合成事件没有 isPrimary 这一格；只在显式 false（第二根手指）时拒绝。
      if (!acceptsPointerGesture(event)) return;
      consumePointerGesture(event);
      dragAnchorRef.current = {
        startX: event.clientX,
        startY: event.clientY,
        rect: geometry.rect,
        offset: geometry.offset,
        handle,
      };
      setIsDragging(true);
    },
    [geometry],
  );

  const selectItem = useCallback(
    (item: OutpaintRatioItem) => {
      setSelectedItem(item);
      applyRatio(item, scale);
    },
    [applyRatio, scale],
  );

  const selectScale = useCallback(
    (next: number) => {
      setScale(next);
      applyRatio(selectedItem, next);
    },
    [applyRatio, selectedItem],
  );

  return {
    rect: geometry.rect,
    offset: geometry.offset,
    selectedItem,
    selectedItemId: selectedItem?.id ?? null,
    scale,
    isDragging,
    beginDrag,
    selectItem,
    selectScale,
  };
}

// ── 层本体 ─────────────────────────────────────────────────────────────

function OutpaintModeLayer({ request, onCancel, port }: OutpaintModeLayerProps): ReactElement | null {
  const rootRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const viewport = useViewport();
  const nodes = useStore((state) => state.nodes);
  const node = useMemo(
    () => nodes.find((candidate) => candidate.id === request.nodeId) ?? null,
    [nodes, request.nodeId],
  );

  const sourceUrl = mediaFileUrl(request.sourcePath, GATEWAY_BASE_URL, getWorkspaceCacheTag());
  const { measured, error: measureError } = useMeasuredSource(sourceUrl, port);
  const containerSize = useContainerSize(rootRef);
  const panelHeight = useTrackedHeight(panelRef, PANEL_MIN_HEIGHT, measured);

  const nodePosition = node?.position ?? { x: 0, y: 0 };
  const nodeWidth = node?.measured?.width ?? node?.width ?? 0;
  const nodeHeight = node?.measured?.height ?? node?.height ?? 0;
  const imagePos = useMemo(
    () => ({
      x: nodePosition.x * viewport.zoom + viewport.x,
      y: nodePosition.y * viewport.zoom + viewport.y,
      w: nodeWidth * viewport.zoom,
      h: nodeHeight * viewport.zoom,
    }),
    [nodePosition.x, nodePosition.y, nodeWidth, nodeHeight, viewport.x, viewport.y, viewport.zoom],
  );

  // 量到的真实尺寸先过缩放算法 ⇒ 读数、判限、确认提交全用同一套**实际输出**尺寸。
  const scaledSource = useMemo(
    () => (measured === null ? null : outpaintSourceScaledSize(measured.width, measured.height)),
    [measured],
  );
  const sourceWidth = scaledSource?.width ?? 0;
  const sourceHeight = scaledSource?.height ?? 0;
  // 比例用原图算（缩放不改宽高比）；长边 snap 到 8 的误差对比例判断可忽略。
  const imageAspect =
    measured !== null && measured.width > 0 && measured.height > 0
      ? measured.width / measured.height
      : 1;
  const sourceScaleNote =
    measured !== null && scaledSource !== null && scaledSource.scaled
      ? `源图短边尺寸 ${Math.min(measured.width, measured.height)}px 超过上限 ` +
        `${MAX_OUTPAINT_OUTPUT_SHORT_SIDE}px，已等比缩到 ${scaledSource.width}×${scaledSource.height} 再扩图。`
      : null;

  // 容器量不到时退到窗口：这一对只用来把鼠标位移折成归一化位移；读 0 时直接 return
  // 的症状是「拖不动」且一声不响，退一档至少比例是对的。
  const containerW =
    containerSize.width || (typeof window === "undefined" ? 0 : window.innerWidth);
  const containerH =
    containerSize.height || (typeof window === "undefined" ? 0 : window.innerHeight);

  const frame = useOutpaintFrame(containerW, containerH, imageAspect);

  const [preset, setPreset] = useState<OutpaintPreset>("general");
  const [prompt, setPrompt] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const scaleLimits = useMemo<ScaleLimits>(
    () =>
      evaluateScaleLimits({
        sourceWidth,
        sourceHeight,
        imageAspect,
        selectedItem: frame.selectedItem,
        currentRect: frame.rect,
      }),
    [sourceWidth, sourceHeight, imageAspect, frame.selectedItem, frame.rect],
  );
  const disabledScales = scaleLimits.disabledScales;

  // 当前档位被输出上限判死 ⇒ 退回最大可用档。
  const currentScale = frame.scale;
  const chooseScale = frame.selectScale;
  useEffect(() => {
    if (!disabledScales.has(currentScale)) return;
    chooseScale(pickFallbackScale(disabledScales));
  }, [disabledScales, currentScale, chooseScale]);

  useEscapeToCancel(onCancel);

  const handlePresetChange = useCallback(
    (next: OutpaintPreset) => {
      setPreset(next);
      const firstItem = OUTPAINT_PRESET_ITEMS[next][0];
      if (firstItem) frame.selectItem(firstItem);
    },
    [frame],
  );

  const markConfirmFailed = useCallback((cause: unknown) => {
    setFailure(thrownValueMessage(cause));
    setConfirming(false);
  }, []);

  const handleConfirm = useCallback(async () => {
    if (confirming) return;
    // 量图未就绪时面板不在屏上；这一道与「尺寸必须为正」等价（量到即正数）。
    if (scaledSource === null) return;
    setConfirming(true);
    setFailure(null);
    try {
      // 发的是**源图**（PNG 换壳，不铺白底、不扩边）＋ 四个扩边量；
      // 尺寸用图自己的真实像素，不用节点上可能过期的声明。
      const source = await loadOutpaintSource(sourceUrl, port);
      const pixelParams = rectToPixelParams(frame.rect, frame.offset, source.width, source.height);
      // 8 对齐与短边/长边上限都在这一跳判；超限抛错 ⇒ 留在层里把话说清（可重试）。
      const pixelOffsets = pixelParamsToOutpaintOffsets(pixelParams, source.width, source.height);
      const output = outpaintOutputSize(pixelOffsets, source.width, source.height);
      const promptText = prompt.trim();
      request.onSubmit({
        imageDataUri: source.imageDataUri,
        offsets: attachOutpaintPrompt(pixelOffsets, promptText),
        targetWidth: output.width,
        targetHeight: output.height,
        prompt: promptText,
      });
      // 交出去之后关层；发请求那一段的成败回卡片那一格，不占着画布。
      onCancel();
    } catch (cause: unknown) {
      // 读源图/算扩边量这一跳失败：留在层里把话说清并可重试。
      markConfirmFailed(cause);
    }
  }, [
    port,
    request,
    prompt,
    sourceUrl,
    scaledSource,
    confirming,
    onCancel,
    frame.rect,
    frame.offset,
    markConfirmFailed,
  ]);

  // 节点不在画布上 ⇒ 整层不画（不画一个拖不动的空框）。
  if (node === null) return null;

  if (measureError !== null) {
    return (
      <div
        ref={rootRef}
        className={`pointer-events-none absolute inset-0 ${OVERLAY_Z_CLASS}`}
        data-testid="outpaint-mode-overlay"
      >
        <div
          className="pointer-events-auto absolute top-1/2 left-1/2 w-[320px] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border bg-card p-4 text-[13px] leading-[1.5] text-destructive"
          role="alert"
        >
          {OUTPAINT_FAILED_MESSAGE}：{measureError}
        </div>
      </div>
    );
  }
  if (measured === null) {
    return (
      <div
        ref={rootRef}
        className={`pointer-events-none absolute inset-0 ${OVERLAY_Z_CLASS}`}
        data-testid="outpaint-mode-overlay"
        data-outpaint-state="measuring"
      />
    );
  }

  const frameBox = {
    x: imagePos.x + frame.rect.x * imagePos.w,
    y: imagePos.y + frame.rect.y * imagePos.h,
    w: frame.rect.width * imagePos.w,
    h: frame.rect.height * imagePos.h,
  };
  // 读数＝最终画布尺寸（8 对齐后的真实输出）。超上限/坏值算不出时退回框的原始读数，
  // 让「生成」那一跳去给明确报错。
  const preview = previewOutputSize(frame.rect, frame.offset, sourceWidth, sourceHeight);
  const targetWidth = preview?.width ?? Math.round(frame.rect.width * sourceWidth);
  const targetHeight = preview?.height ?? Math.round(frame.rect.height * sourceHeight);

  const placement = placePanelNearFrame({
    frameX: frameBox.x,
    frameWidth: frameBox.w,
    frameY: frameBox.y,
    containerWidth: containerW,
    containerHeight: containerH,
    panelHeight,
  });

  return (
    <div
      ref={rootRef}
      className={`pointer-events-none absolute inset-0 ${OVERLAY_Z_CLASS}`}
      data-testid="outpaint-mode-overlay"
      data-outpaint-state={confirming ? "confirming" : "editing"}
    >
      <div
        className="pointer-events-auto absolute top-0 left-0"
        style={{
          transform: `translate3d(${frameBox.x}px, ${frameBox.y}px, 0)`,
          width: frameBox.w,
          height: frameBox.h,
          willChange: "transform",
        }}
        data-testid="outpaint-mode-frame"
      >
        <div
          className="pointer-events-none absolute inset-0 border border-foreground/50"
          data-testid="outpaint-mode-frame-edge"
        />
        <TargetGrid visible={frame.isDragging} />
        {(["tl", "tr", "bl", "br"] as const).map((position) => (
          <CornerHandle key={position} position={position} onPointerDown={frame.beginDrag} />
        ))}
        {(["t", "b", "l", "r"] as const).map((position) => (
          <EdgeHandle key={position} position={position} onPointerDown={frame.beginDrag} />
        ))}
        {/* 框身那一片：整块拖动（`handle === null`）。 */}
        <div
          className="absolute inset-0 cursor-move"
          data-testid="outpaint-mode-frame-move"
          onPointerDown={(event) => frame.beginDrag(event, null)}
        />
        <div
          className="pointer-events-none absolute right-0 left-0 flex items-center gap-1 text-muted-foreground"
          style={{
            top: -28 * viewport.zoom,
            height: 24 * viewport.zoom,
            fontSize: 13 * viewport.zoom,
          }}
        >
          {request.sourceName !== null && request.sourceName !== "" ? (
            <span className="min-w-0 flex-1 truncate">{request.sourceName}</span>
          ) : (
            <span className="min-w-0 flex-1" />
          )}
          <span
            className="shrink-0 whitespace-nowrap tabular-nums opacity-80"
            style={{ fontSize: 11 * viewport.zoom }}
            data-testid="outpaint-mode-target-size"
          >
            {targetWidth} × {targetHeight}
          </span>
        </div>
      </div>

      <div
        ref={panelRef}
        className="pointer-events-auto absolute top-0 left-0"
        style={{
          transform: `translate3d(${placement.x}px, ${placement.y}px, 0)`,
          willChange: "transform",
        }}
        data-testid="outpaint-mode-panel-wrapper"
      >
        <OutpaintPanel
          width={placement.width}
          maxHeight={placement.maxHeight}
          preset={preset}
          onPresetChange={handlePresetChange}
          selectedItemId={frame.selectedItemId}
          onSelectItem={frame.selectItem}
          scale={frame.scale}
          onScaleChange={frame.selectScale}
          disabledScales={disabledScales}
          scaleLimitNote={scaleLimits.note}
          sourceScaleNote={sourceScaleNote}
          prompt={prompt}
          onPromptChange={setPrompt}
          onCancel={onCancel}
          onConfirm={() => void handleConfirm()}
          confirming={confirming}
          failure={failure}
        />
      </div>
    </div>
  );
}

/** 预览读数用的最终画布尺寸；框撑超上限时回 `null`（读数字段退回原始目标）。 */
function previewOutputSize(
  rect: OutpaintRect,
  offset: OutpaintImageOffset,
  sourceWidth: number,
  sourceHeight: number,
): OutputSize | null {
  try {
    const params = rectToPixelParams(rect, offset, sourceWidth, sourceHeight);
    const offsets = pixelParamsToOutpaintOffsets(params, sourceWidth, sourceHeight);
    return outpaintOutputSize(offsets, sourceWidth, sourceHeight);
  } catch {
    // 预览算不出不是故障：确认时 `pixelParamsToOutpaintOffsets` 会给明确报错。
    return null;
  }
}

interface PanelPlacement {
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly maxHeight: number | undefined;
}

/** 面板摆位：优先放框右侧，放不下翻到左侧；横向与纵向都夹进容器。
 *
 * 本仓的画布是工作台里的一格（不是全窗口），所以宽度不能写死、横向也必须夹：
 * 容器窄时面板按容器收窄，否则四颗控件一个都点不到。
 */
function placePanelNearFrame(input: {
  readonly frameX: number;
  readonly frameWidth: number;
  readonly frameY: number;
  readonly containerWidth: number;
  readonly containerHeight: number;
  readonly panelHeight: number;
}): PanelPlacement {
  const { frameX, frameWidth, frameY, containerWidth, containerHeight, panelHeight } = input;
  const onRight = frameX + frameWidth + PANEL_GAP + PANEL_WIDTH <= containerWidth;
  const rawX = onRight
    ? frameX + frameWidth + PANEL_GAP
    : frameX - PANEL_GAP - PANEL_WIDTH;
  const width = Math.max(
    0,
    Math.min(PANEL_WIDTH, containerWidth - PANEL_EDGE_MARGIN * 2),
  );
  const maxX = Math.max(PANEL_EDGE_MARGIN, containerWidth - PANEL_EDGE_MARGIN - width);
  const x = Math.min(Math.max(rawX, PANEL_EDGE_MARGIN), maxX);
  const y = Math.max(
    PANEL_EDGE_MARGIN,
    Math.min(frameY, containerHeight - PANEL_EDGE_MARGIN - panelHeight),
  );
  // 容器比面板还矮时把面板压进容器：比例表自己缩，底部按钮永远留在看得见的地方。
  const maxHeight =
    containerHeight > 0
      ? Math.max(PANEL_EDGE_MARGIN * 2, containerHeight - PANEL_EDGE_MARGIN * 2)
      : undefined;
  return { x, y, width, maxHeight };
}

// ── 框的装饰件：三分线、四角、四边 ─────────────────────────────────────

/** 拖动时淡入的 3×3 辅助线。 */
function TargetGrid({ visible }: { readonly visible: boolean }): ReactElement {
  return (
    <div
      className="pointer-events-none absolute inset-0 transition-opacity duration-200"
      style={{ opacity: visible ? 1 : 0 }}
      aria-hidden="true"
    >
      <div className="absolute top-1/3 right-0 left-0 h-px bg-foreground/30" />
      <div className="absolute top-2/3 right-0 left-0 h-px bg-foreground/30" />
      <div className="absolute top-0 bottom-0 left-1/3 w-px bg-foreground/30" />
      <div className="absolute top-0 bottom-0 left-2/3 w-px bg-foreground/30" />
    </div>
  );
}

const CORNER_BOX_CLASS = {
  tl: "absolute -top-0.5 -left-0.5 z-10 h-6 w-6 cursor-nw-resize",
  tr: "absolute -top-0.5 -right-0.5 z-10 h-6 w-6 cursor-ne-resize",
  bl: "absolute -bottom-0.5 -left-0.5 z-10 h-6 w-6 cursor-sw-resize",
  br: "absolute -bottom-0.5 -right-0.5 z-10 h-6 w-6 cursor-se-resize",
} as const;

/** 每个角的 L 形：一条横线 + 一条竖线。 */
const CORNER_LINE_CLASS = {
  tl: ["absolute top-0 left-0 h-[3px] w-full", "absolute top-0 left-0 h-full w-[3px]"],
  tr: ["absolute top-0 right-0 h-[3px] w-full", "absolute top-0 right-0 h-full w-[3px]"],
  bl: ["absolute bottom-0 left-0 h-[3px] w-full", "absolute bottom-0 left-0 h-full w-[3px]"],
  br: ["absolute right-0 bottom-0 h-[3px] w-full", "absolute right-0 bottom-0 h-full w-[3px]"],
} as const;

type CornerPosition = keyof typeof CORNER_BOX_CLASS;

function CornerHandle({
  position,
  onPointerDown,
}: {
  readonly position: CornerPosition;
  readonly onPointerDown: (event: React.PointerEvent, handle: OutpaintHandle) => void;
}): ReactElement {
  const [horizontalLine, verticalLine] = CORNER_LINE_CLASS[position];
  return (
    <div
      className={CORNER_BOX_CLASS[position]}
      data-testid={`outpaint-mode-handle-${position}`}
      onPointerDown={(event) => onPointerDown(event, position)}
    >
      <div className={`${horizontalLine} bg-foreground`} />
      <div className={`${verticalLine} bg-foreground`} />
    </div>
  );
}

const EDGE_BOX_CLASS = {
  t: "absolute -top-0.5 right-6 left-6 z-10 -mt-[5px] flex h-3 cursor-n-resize items-center justify-center",
  b: "absolute right-6 -bottom-0.5 left-6 z-10 -mb-[5px] flex h-3 cursor-s-resize items-center justify-center",
  l: "absolute top-6 -left-0.5 bottom-6 z-10 -ml-[5px] flex w-3 cursor-w-resize items-center justify-center",
  r: "absolute top-6 -right-0.5 bottom-6 z-10 -mr-[5px] flex w-3 cursor-e-resize items-center justify-center",
} as const;

const EDGE_BAR_CLASS = {
  t: "h-[3px] w-8 rounded-full",
  b: "h-[3px] w-8 rounded-full",
  l: "h-8 w-[3px] rounded-full",
  r: "h-8 w-[3px] rounded-full",
} as const;

type EdgePosition = keyof typeof EDGE_BOX_CLASS;

function EdgeHandle({
  position,
  onPointerDown,
}: {
  readonly position: EdgePosition;
  readonly onPointerDown: (event: React.PointerEvent, handle: OutpaintHandle) => void;
}): ReactElement {
  return (
    <div
      className={EDGE_BOX_CLASS[position]}
      data-testid={`outpaint-mode-handle-${position}`}
      onPointerDown={(event) => onPointerDown(event, position)}
    >
      <div className={`${EDGE_BAR_CLASS[position]} bg-foreground`} />
    </div>
  );
}

// ── 参数面板 ───────────────────────────────────────────────────────────

interface OutpaintPanelProps {
  /** 面板宽度（够宽＝260；容器更窄时按容器收）。 */
  readonly width: number;
  /** 面板高度上限（容器比面板矮时压住它，底部按钮不跟着走）。 */
  readonly maxHeight: number | undefined;
  readonly preset: OutpaintPreset;
  readonly onPresetChange: (preset: OutpaintPreset) => void;
  readonly selectedItemId: string | null;
  readonly onSelectItem: (item: OutpaintRatioItem) => void;
  readonly scale: number;
  readonly onScaleChange: (scale: number) => void;
  readonly disabledScales: ReadonlySet<number>;
  /** 档位被判限时那行说明；`null` ＝全部可用。 */
  readonly scaleLimitNote: string | null;
  /** 源图被等比缩过时的说明；`null` ＝没缩，不渲染。 */
  readonly sourceScaleNote: string | null;
  readonly prompt: string;
  readonly onPromptChange: (prompt: string) => void;
  readonly onCancel: () => void;
  readonly onConfirm: () => void;
  readonly confirming: boolean;
  readonly failure: string | null;
}

const PANEL_CARD_CLASS =
  "flex flex-col overflow-hidden rounded-lg border border-border bg-card text-card-foreground shadow-[0_10px_28px_rgba(2,2,2,.14)]";

function OutpaintPanel(props: OutpaintPanelProps): ReactElement {
  return (
    <div
      className={PANEL_CARD_CLASS}
      style={{
        width: props.width,
        ...(props.maxHeight === undefined ? {} : { maxHeight: props.maxHeight }),
      }}
      data-testid="outpaint-mode-panel"
      // 面板上的指针/滚轮/右键都不该传给画布（否则滚一下面板就缩放画布）。
      onPointerDown={(event) => event.stopPropagation()}
      onWheel={(event) => event.stopPropagation()}
      onContextMenu={(event) => event.stopPropagation()}
    >
      <PanelHeader />
      {props.sourceScaleNote === null ? null : (
        <p
          className="m-0 px-4 pb-2 text-[11px] leading-[1.4] break-words text-muted-foreground"
          role="status"
          data-testid="outpaint-mode-source-scale-note"
        >
          {props.sourceScaleNote}
        </p>
      )}
      <ScaleSection
        scale={props.scale}
        disabledScales={props.disabledScales}
        note={props.scaleLimitNote}
        onChange={props.onScaleChange}
      />
      <PresetSection preset={props.preset} onChange={props.onPresetChange} />
      <PromptSection
        prompt={props.prompt}
        onChange={props.onPromptChange}
        disabled={props.confirming}
      />
      <RatioTable
        preset={props.preset}
        selectedItemId={props.selectedItemId}
        onSelectItem={props.onSelectItem}
      />
      {props.failure === null ? null : (
        <p
          className="m-0 px-4 pb-1 text-[11px] leading-[1.4] break-words text-destructive"
          role="alert"
          data-testid="outpaint-mode-failure"
        >
          {props.failure}
        </p>
      )}
      <PanelActions
        confirming={props.confirming}
        onCancel={props.onCancel}
        onConfirm={props.onConfirm}
      />
    </div>
  );
}

function PanelHeader(): ReactElement {
  return (
    <div className="flex h-11 shrink-0 items-center px-4">
      <span className="flex-1 text-[13px] font-medium">{OUTPAINT_PANEL_TITLE}</span>
    </div>
  );
}

function ScaleSection({
  scale,
  disabledScales,
  note,
  onChange,
}: {
  readonly scale: number;
  readonly disabledScales: ReadonlySet<number>;
  readonly note: string | null;
  readonly onChange: (scale: number) => void;
}): ReactElement {
  return (
    <div className="flex shrink-0 flex-col px-4 pb-2">
      <span className="flex h-8 items-center text-[13px] text-muted-foreground">
        {OUTPAINT_SCALE_LABEL}
      </span>
      <NativeSelect
        size="sm"
        className="h-7 text-xs"
        data-testid="outpaint-mode-scale"
        aria-label={OUTPAINT_SCALE_LABEL}
        value={String(scale)}
        onChange={(event) => onChange(Number(event.target.value))}
      >
        {OUTPAINT_SCALE_OPTIONS.map((option) => (
          <NativeSelectOption
            key={option}
            value={String(option)}
            disabled={disabledScales.has(option)}
          >
            {option}x
          </NativeSelectOption>
        ))}
      </NativeSelect>
      {/* 只在真有档位被禁时出现：说清为什么、最多还能扩到多大；全档可用时不常驻。 */}
      {note === null ? null : (
        <p
          className="m-0 mt-1 text-[11px] leading-[1.4] break-words text-muted-foreground"
          data-testid="outpaint-mode-scale-limit-note"
        >
          {note}
        </p>
      )}
    </div>
  );
}

function PresetSection({
  preset,
  onChange,
}: {
  readonly preset: OutpaintPreset;
  readonly onChange: (preset: OutpaintPreset) => void;
}): ReactElement {
  return (
    <div className="flex shrink-0 items-center justify-between px-4 pt-1 pb-2">
      <span className="text-[13px] text-muted-foreground">{OUTPAINT_PRESET_LABEL_TEXT}</span>
      <div className="w-full max-w-[120px]">
        <NativeSelect
          size="sm"
          className="h-7 text-xs"
          data-testid="outpaint-mode-preset"
          aria-label={OUTPAINT_PRESET_LABEL_TEXT}
          value={preset}
          onChange={(event) => onChange(event.target.value as OutpaintPreset)}
        >
          {OUTPAINT_PRESETS.map((option) => (
            <NativeSelectOption key={option} value={option}>
              {OUTPAINT_PRESET_LABELS[option]}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
    </div>
  );
}

function PromptSection({
  prompt,
  onChange,
  disabled,
}: {
  readonly prompt: string;
  readonly onChange: (prompt: string) => void;
  readonly disabled: boolean;
}): ReactElement {
  return (
    <div className="flex shrink-0 flex-col gap-1 px-4 pt-1 pb-2">
      <label className="text-[13px] text-muted-foreground" htmlFor="outpaint-mode-prompt">
        {OUTPAINT_PROMPT_LABEL}
      </label>
      <Textarea
        id="outpaint-mode-prompt"
        data-testid="outpaint-mode-prompt"
        className="box-border max-h-24 min-h-[52px] min-w-0 resize-none overflow-y-auto text-xs"
        placeholder={OUTPAINT_PROMPT_PLACEHOLDER}
        value={prompt}
        onChange={(event) => onChange(event.target.value)}
        disabled={disabled}
        rows={2}
      />
    </div>
  );
}

function RatioTable({
  preset,
  selectedItemId,
  onSelectItem,
}: {
  readonly preset: OutpaintPreset;
  readonly selectedItemId: string | null;
  readonly onSelectItem: (item: OutpaintRatioItem) => void;
}): ReactElement {
  const items = OUTPAINT_PRESET_ITEMS[preset];
  return (
    // 可滚比例表：矮屏上面板被压进容器时先缩它，底下按钮不跟着走。
    <div
      className="flex min-h-0 max-h-[320px] flex-1 flex-col overflow-y-auto px-4 pb-1"
      data-testid="outpaint-mode-ratios"
    >
      {items.map((item) => (
        <RatioRow
          key={item.id}
          item={item}
          selected={selectedItemId === item.id}
          onClick={() => onSelectItem(item)}
        />
      ))}
    </div>
  );
}

function RatioRow({
  item,
  selected,
  onClick,
}: {
  readonly item: OutpaintRatioItem;
  readonly selected: boolean;
  readonly onClick: () => void;
}): ReactElement {
  return (
    <button
      type="button"
      onClick={onClick}
      data-testid={`outpaint-mode-ratio-${item.id}`}
      data-selected={selected ? "true" : "false"}
      className={`flex h-8 cursor-pointer appearance-none items-center gap-2 rounded-sm border-0 pr-2 pl-[30px] text-left transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none ${
        selected ? "bg-ink-block text-ink-block-foreground" : "bg-transparent text-foreground hover:bg-muted"
      }`}
      aria-pressed={selected}
    >
      <span className="flex size-[22px] shrink-0 items-center justify-center bg-muted">
        <RatioGlyph ratio={item.ratio} />
      </span>
      <span className="flex-1 truncate text-[13px]">{item.ratioLabel}</span>
      {item.useCaseLabel === null ? null : (
        <span
          className={`shrink-0 text-[12px] ${selected ? "text-ink-block-muted" : "text-muted-foreground"}`}
        >
          {item.useCaseLabel}
        </span>
      )}
    </button>
  );
}

/** 比例小方块：`ratio === null` 画「整幅」方框；其余按宽高比缩到最长边 14。 */
function RatioGlyph({ ratio }: { readonly ratio: number | null }): ReactElement {
  if (ratio === null) {
    return <span className="block size-[14px] border border-muted-foreground" aria-hidden="true" />;
  }
  const width = ratio >= 1 ? RATIO_GLYPH_MAX_SIDE : RATIO_GLYPH_MAX_SIDE * ratio;
  const height = ratio >= 1 ? RATIO_GLYPH_MAX_SIDE / ratio : RATIO_GLYPH_MAX_SIDE;
  return (
    <span
      className="block border border-muted-foreground"
      style={{ width, height }}
      aria-hidden="true"
    />
  );
}

function PanelActions({
  confirming,
  onCancel,
  onConfirm,
}: {
  readonly confirming: boolean;
  readonly onCancel: () => void;
  readonly onConfirm: () => void;
}): ReactElement {
  return (
    <div className="flex shrink-0 items-center justify-between gap-2 border-t border-rule px-3 pt-3 pb-3">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        data-testid="outpaint-mode-cancel"
        onClick={onCancel}
      >
        {OUTPAINT_CANCEL_LABEL}
      </Button>
      <Button
        type="button"
        variant="default"
        size="sm"
        data-testid="outpaint-mode-confirm"
        disabled={confirming}
        onClick={onConfirm}
      >
        {confirming ? OUTPAINT_CONFIRMING_LABEL : OUTPAINT_CONFIRM_LABEL}
      </Button>
    </div>
  );
}
