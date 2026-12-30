/** 扩图几何：框的夹取、缩放、拖拽，按比例出框，以及框＋偏移到目标像素的换算。
 *
 * 坐标系：框与偏移都是**相对原图的归一化值**——`(0,0)-(1,1)` 是原图那一整块，
 * 负数是往外扩。本模块只做纯计算，不碰 DOM、不加载图像；合成与上屏在别的模块。
 *
 * 两条容易"修坏"的既有行为：
 * - 夹取的比较次序是 `Math.min(Math.max(v, min), max)`：当 `min > max`（框缩得比图
 *   还小时）它回 `max`，图会被挤出框——这是合成链路依赖的现状，不是笔误。
 * - 几何函数不静默吞 NaN：入口的 `assertFinite` 会抛错；合法输入的行为不受影响。
 */

/** 归一化框：`(0,0)-(1,1)` ＝原图那一整块；负数是往外扩。 */
export interface OutpaintRect {
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
}

/** 归一化偏移：图在框里的位置（缺省 `(0,0)`）。 */
export interface OutpaintImageOffset {
  readonly x: number;
  readonly y: number;
}

/** 合成件要的**像素**参数（`rectToPixelParams` 的产物）。 */
export interface OutpaintPixelParams {
  readonly targetWidth: number;
  readonly targetHeight: number;
  readonly offsetX: number;
  readonly offsetY: number;
}

/** 八个手柄的名字。 */
export type OutpaintHandle = "tl" | "t" | "tr" | "r" | "br" | "b" | "bl" | "l";

/** 框最多向外扩各 1.5 倍。 */
export const MAX_OUTPAINT_HALF = 1.5;

/** 缺省框＝原图那一整块。 */
export const DEFAULT_OUTPAINT: OutpaintRect = { x: 0, y: 0, width: 1, height: 1 };

/** 缺省偏移（图贴在框的左上角）。 */
export const DEFAULT_IMAGE_OFFSET: OutpaintImageOffset = { x: 0, y: 0 };

/** 缩放五档。 */
export const OUTPAINT_SCALE_OPTIONS = [1, 1.5, 2, 3, 4] as const;
export type OutpaintScale = (typeof OUTPAINT_SCALE_OPTIONS)[number];

/** 输出最长边上限 8000px。 */
export const MAX_OUTPAINT_OUTPUT_LONGEST = 8000;

/**
 * 通用夹取，语义固定为 `Math.min(Math.max(value, minimum), maximum)`。
 *
 * ⚠️ 比较次序是承重的：`minimum > maximum` 时结果回 `maximum`（不是 `minimum`）——
 * 框缩得比图还小时，`clampImageOffset` 就靠这一格把图挤出框；NaN 也照常穿透。
 * 换成"安全版 clamp"（先判界、交换次序或补 NaN 特判）会当场改变合成结果。
 */
function clampWithin(value: number, minimum: number, maximum: number): number {
  return Math.min(Math.max(value, minimum), maximum);
}

/** 左/上边可落的范围：`[-1.5, 0]`。 */
function clampNearEdge(value: number): number {
  return clampWithin(value, -MAX_OUTPAINT_HALF, 0);
}

/** 右/下边可落的范围：`[1, 2.5]`。 */
function clampFarEdge(value: number): number {
  return clampWithin(value, 1, 1 + MAX_OUTPAINT_HALF);
}

/** 整框可平移的范围：下限取「外扩极限」与「右边退回 1」中的较大者，上限同理取较小者。 */
function movableRange(size: number): { lower: number; upper: number } {
  const lower = Math.max(-MAX_OUTPAINT_HALF, 1 - size);
  const upper = Math.min(0, 1 + MAX_OUTPAINT_HALF - size);
  return { lower, upper };
}

/** 图在框内的一维偏移区间。 */
interface OffsetInterval {
  readonly minimum: number;
  readonly maximum: number;
}

function offsetInterval(start: number, length: number): OffsetInterval {
  return { minimum: start, maximum: start + length - 1 };
}

function clampOffsetAxis(value: number, interval: OffsetInterval): number {
  return clampWithin(value, interval.minimum, interval.maximum);
}

/** 某个手柄会拖动的一条边。 */
type EdgeSide = "left" | "right" | "top" | "bottom";

const NO_EDGE_MOVEMENT: readonly EdgeSide[] = [];

const HANDLE_EDGES: Readonly<Record<OutpaintHandle, readonly EdgeSide[]>> = {
  tl: ["left", "top"],
  t: ["top"],
  tr: ["right", "top"],
  r: ["right"],
  br: ["right", "bottom"],
  b: ["bottom"],
  bl: ["left", "bottom"],
  l: ["left"],
};

/** 几何入参必须是有限数；坏值当场抛，别让它安静走到画布上。 */
function assertFiniteNumber(name: string, value: number): void {
  const isNumber = typeof value === "number";
  const finite = isNumber && Number.isFinite(value);
  if (!finite) {
    throw new Error(`扩图几何：${name} 必须是有限数（收到 ${String(value)}）`);
  }
}

function assertFiniteRect(name: string, rect: OutpaintRect): void {
  assertFiniteNumber(`${name}.x`, rect.x);
  assertFiniteNumber(`${name}.y`, rect.y);
  assertFiniteNumber(`${name}.width`, rect.width);
  assertFiniteNumber(`${name}.height`, rect.height);
}

/** 输出最长边够不够放这一档：1 倍恒放行（不看最长边），其余按乘积判。 */
export function isOutpaintScaleAllowed(longestPx: number, scale: number): boolean {
  if (scale === 1) return true;
  return longestPx * scale <= MAX_OUTPAINT_OUTPUT_LONGEST;
}

/** 从中心往两边缩放到指定档位，再夹回可编辑范围。1 倍直接返回。 */
export function scaleRectAroundCenter(rect: OutpaintRect, scale: number): OutpaintRect {
  if (scale === 1) return rect;
  const halfWidth = rect.width / 2;
  const halfHeight = rect.height / 2;
  const centerX = rect.x + halfWidth;
  const centerY = rect.y + halfHeight;
  const nextWidth = rect.width * scale;
  const nextHeight = rect.height * scale;
  const scaledRect: OutpaintRect = {
    x: centerX - nextWidth / 2,
    y: centerY - nextHeight / 2,
    width: nextWidth,
    height: nextHeight,
  };
  return clampOutpaintRect(scaledRect);
}

/**
 * 把框夹回可编辑范围：左/上边夹在 `[-1.5, 0]`，右/下边夹在 `[1, 2.5]`。
 *
 * 宽高不是按传入值输出，而是由**夹取后的边**相减反算：右/下边取的是未夹取的
 * 原始 `x + width` / `y + height` 再各自夹到远边区间，最后减掉夹取后的左/上边。
 * 这是既有行为，不是笔误。
 */
export function clampOutpaintRect(rect: OutpaintRect): OutpaintRect {
  assertFiniteRect("rect", rect);
  const left = clampNearEdge(rect.x);
  const top = clampNearEdge(rect.y);
  const right = clampFarEdge(rect.x + rect.width);
  const bottom = clampFarEdge(rect.y + rect.height);
  return {
    x: left,
    y: top,
    width: right - left,
    height: bottom - top,
  };
}

/** 把图在框里的偏移夹回框内（框本身就比图小时，`clampWithin` 的 min>max 行为生效）。 */
export function clampImageOffset(
  rect: OutpaintRect,
  offset: OutpaintImageOffset,
): OutpaintImageOffset {
  const horizontal = offsetInterval(rect.x, rect.width);
  const vertical = offsetInterval(rect.y, rect.height);
  return {
    x: clampOffsetAxis(offset.x, horizontal),
    y: clampOffsetAxis(offset.y, vertical),
  };
}

/** 拖手柄之后的新框。`handle === null` 直接返回（连引用都不换）。 */
export function calcOutpaintRect(input: {
  initialRect: OutpaintRect;
  deltaX: number;
  deltaY: number;
  handle: OutpaintHandle | null;
}): OutpaintRect {
  const { initialRect, deltaX, deltaY, handle } = input;
  if (handle === null) return initialRect;
  const movingEdges = new Set<EdgeSide>(HANDLE_EDGES[handle] ?? NO_EDGE_MOVEMENT);
  const left = initialRect.x + (movingEdges.has("left") ? deltaX : 0);
  const top = initialRect.y + (movingEdges.has("top") ? deltaY : 0);
  const right = initialRect.x + initialRect.width + (movingEdges.has("right") ? deltaX : 0);
  const bottom = initialRect.y + initialRect.height + (movingEdges.has("bottom") ? deltaY : 0);
  const nextWidth = right - left;
  const nextHeight = bottom - top;
  const nextRect: OutpaintRect = {
    x: left,
    y: top,
    width: nextWidth,
    height: nextHeight,
  };
  return clampOutpaintRect(nextRect);
}

/** 整体拖框之后的新框：尺寸不变，位置夹在可编辑范围内。 */
export function calcOutpaintRectMove(input: {
  initialRect: OutpaintRect;
  deltaX: number;
  deltaY: number;
}): OutpaintRect {
  const { initialRect, deltaX, deltaY } = input;
  const { width, height } = initialRect;
  const horizontal = movableRange(width);
  const vertical = movableRange(height);
  const movedRect: OutpaintRect = {
    x: clampWithin(initialRect.x + deltaX, horizontal.lower, horizontal.upper),
    y: clampWithin(initialRect.y + deltaY, vertical.lower, vertical.upper),
    width,
    height,
  };
  return movedRect;
}

/**
 * 选中一个目标宽高比 ⇒ 该出多大的框。
 *
 * `ratio` 是目标宽高比（width/height），`imageAspect` 是原图宽高比。两者相除后
 * "哪一边长就长哪一边"，再居中并夹取。`ratio === null`（原始比例）回缺省框。
 */
export function outpaintRectForAspectRatio(
  ratio: number | null,
  imageAspect: number,
): OutpaintRect {
  if (ratio === null) return DEFAULT_OUTPAINT;
  const aspectFactor = ratio / imageAspect;
  const frameWidth = aspectFactor >= 1 ? aspectFactor : 1;
  const frameHeight = aspectFactor >= 1 ? 1 : 1 / aspectFactor;
  const frameRect: OutpaintRect = {
    x: 0.5 - frameWidth / 2,
    y: 0.5 - frameHeight / 2,
    width: frameWidth,
    height: frameHeight,
  };
  return clampOutpaintRect(frameRect);
}

/** 框＋偏移 ⇒ 合成件要的像素参数。四格各自四舍五入到整数像素。 */
export function rectToPixelParams(
  rect: OutpaintRect,
  offset: OutpaintImageOffset,
  originalWidth: number,
  originalHeight: number,
): OutpaintPixelParams {
  assertFiniteRect("rect", rect);
  assertFiniteNumber("offset.x", offset.x);
  assertFiniteNumber("offset.y", offset.y);
  assertFiniteNumber("originalWidth", originalWidth);
  assertFiniteNumber("originalHeight", originalHeight);
  return {
    targetWidth: Math.round(rect.width * originalWidth),
    targetHeight: Math.round(rect.height * originalHeight),
    offsetX: Math.round((-rect.x + offset.x) * originalWidth),
    offsetY: Math.round((-rect.y + offset.y) * originalHeight),
  };
}
