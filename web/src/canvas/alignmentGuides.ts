/** 画布拖动对齐虚线 —— 几何与参照选择的纯函数半边。
 *
 * 职责边界：只做几何计算与候选选择，不碰 React、不碰 DOM、不碰画布 store；
 * 接线在 `CanvasView.tsx` 的 `useCanvasAlignmentGuides`。
 *
 * 三个核心导出各管一件事：
 * - `getAlignmentReferenceIds`：当前拖动会话里，哪些节点可以当对齐参照；
 * - `resolveNodeAlignmentSnap`：x/y 两轴各挑一个最近锚点，给出位移、虚线与本次锁定；
 * - `unionAlignmentRect`：多选拖动时把多个矩形并成一个外接框。
 *
 * 手感由两个屏幕像素阈值决定：进入吸附 5px、已锁候选在 8px 内保留（release 比 snap
 * 宽，避免 5px 进、6px 出地抖动）。世界坐标容差 = 像素阈值 / zoom。
 */

export const ALIGNMENT_SNAP_DISTANCE_PX = 5;
export const ALIGNMENT_RELEASE_DISTANCE_PX = 8;
const ALIGNMENT_EPSILON = 1e-6;
const SNAP_AXES = ["x", "y"] as const;

export interface AlignmentRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface AlignmentNode extends AlignmentRect {
  id: string;
  parentId?: string;
  type?: string;
  hidden?: boolean;
  /** 折叠态：由调用方把节点自身的折叠标记折成布尔后传入。 */
  collapsed?: boolean;
  data?: { targetId?: unknown };
}

export interface AlignmentReference extends AlignmentRect {
  id: string;
}

export interface AlignmentViewport extends AlignmentRect {}

export interface AlignmentSnapInput {
  movingBounds: AlignmentRect;
  references: readonly AlignmentReference[];
  viewport: AlignmentViewport;
  /** 画布缩放（transform 的缩放分量）：只接受有限正数，其余整次跳过。 */
  zoom: number;
  /** 旁路开关（修饰键 / 贴纸模式等）：为真时不做吸附。 */
  bypass?: boolean;
}

export interface AlignmentGuide {
  kind: "alignment";
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export type AlignmentAxis = "x" | "y";

export type AlignmentLocks = Partial<Record<AlignmentAxis, string>>;

export interface AlignmentSnapResult {
  delta: { x: number; y: number };
  guides: AlignmentGuide[];
  locks: AlignmentLocks;
}

interface AlignmentCandidate {
  key: string;
  delta: number;
  priority: number;
  separation: number;
}

interface GuideLine {
  start: number;
  end: number;
}

interface AxisGeometry {
  readonly startOf: (rect: AlignmentRect) => number;
  readonly spanOf: (rect: AlignmentRect) => number;
}

/** 轴的几何读法收成一张表：所有按轴分支都从这里取，避免同一套判断散落多份。 */
const AXIS_GEOMETRY: Record<AlignmentAxis, AxisGeometry> = {
  x: {
    startOf: (rect) => rect.x,
    spanOf: (rect) => rect.width,
  },
  y: {
    startOf: (rect) => rect.y,
    spanOf: (rect) => rect.height,
  },
};

const otherAxis = (axis: AlignmentAxis): AlignmentAxis => (axis === "x" ? "y" : "x");

const axisStart = (rect: AlignmentRect, axis: AlignmentAxis): number =>
  AXIS_GEOMETRY[axis].startOf(rect);

const axisSpan = (rect: AlignmentRect, axis: AlignmentAxis): number =>
  AXIS_GEOMETRY[axis].spanOf(rect);

const axisEnd = (rect: AlignmentRect, axis: AlignmentAxis): number =>
  axisStart(rect, axis) + axisSpan(rect, axis);

/** 矩形在某轴上的三个锚点：近端、中点、远端。 */
const axisAnchors = (rect: AlignmentRect, axis: AlignmentAxis): [number, number, number] => {
  const start = axisStart(rect, axis);
  return [start, start + axisSpan(rect, axis) / 2, axisEnd(rect, axis)];
};

/** 锚点是否落在视口在该轴上的闭区间内（两端都算可见）。 */
const isWithinViewport = (
  value: number,
  viewport: AlignmentViewport,
  axis: AlignmentAxis,
): boolean => value >= axisStart(viewport, axis) && value <= axisEnd(viewport, axis);

/** id 列表 → 集合（构造细节收在这一处）。 */
function toIdSet(ids: readonly string[]): Set<string> {
  return new Set(ids);
}

/** 节点表按 id 建索引（同 id 后写覆盖先写）。 */
function indexNodesById(
  nodes: readonly AlignmentNode[],
): Map<string, AlignmentNode> {
  const index = new Map<string, AlignmentNode>();
  nodes.forEach((node) => {
    index.set(node.id, node);
  });
  return index;
}

const hasPositiveExtent = (rect: AlignmentRect): boolean => rect.width > 0 && rect.height > 0;

const spansOverlap = (
  aStart: number,
  aEnd: number,
  bStart: number,
  bEnd: number,
): boolean => aStart < bEnd && aEnd > bStart;

export function intersectsViewport(a: AlignmentRect, b: AlignmentRect): boolean {
  return (
    hasPositiveExtent(a) &&
    hasPositiveExtent(b) &&
    spansOverlap(a.x, a.x + a.width, b.x, b.x + b.width) &&
    spansOverlap(a.y, a.y + a.height, b.y, b.y + b.height)
  );
}

/** 从节点往上走父链（近端在前）；环上兜住，不重复访问同一 id。
 *  悬空父 id 会被收进链里、再因查不到而终止——这条语义下游依赖（scope 判定）。 */
function ancestorIdChain(
  node: AlignmentNode,
  byId: ReadonlyMap<string, AlignmentNode>,
): readonly string[] {
  const chain: string[] = [];
  const visited = new Set<string>([node.id]);
  let currentParentId = node.parentId;
  while (currentParentId && !visited.has(currentParentId)) {
    visited.add(currentParentId);
    chain.push(currentParentId);
    currentParentId = byId.get(currentParentId)?.parentId;
  }
  return chain;
}

/** 被拖集合的"最上层"：自己没被拖、但祖先被拖的节点不算根（它只是被牵连的后代）。 */
function isDragRoot(
  node: AlignmentNode,
  dragged: ReadonlySet<string>,
  chains: ReadonlyMap<string, readonly string[]>,
): boolean {
  if (!dragged.has(node.id)) return false;
  return !(chains.get(node.id) ?? []).some((ancestorId) => dragged.has(ancestorId));
}

/** 全部根共同的最深祖先；没有共同祖先就落到顶层（`undefined`）。 */
function findCommonScope(
  roots: readonly AlignmentNode[],
  chains: ReadonlyMap<string, readonly string[]>,
): string | undefined {
  const firstRoot = roots[0];
  if (firstRoot === undefined) return undefined;
  return (chains.get(firstRoot.id) ?? []).find((candidate) =>
    roots.every((root) => (chains.get(root.id) ?? []).includes(candidate)),
  );
}

function collectAncestorIds(
  roots: readonly AlignmentNode[],
  chains: ReadonlyMap<string, readonly string[]>,
): Set<string> {
  const ancestorIds = new Set<string>();
  for (const root of roots) {
    for (const ancestorId of chains.get(root.id) ?? []) ancestorIds.add(ancestorId);
  }
  return ancestorIds;
}

/** 被拖节点及其全部后代：这些节点本身不能当自己的参照。 */
function collectAffectedIds(
  nodes: readonly AlignmentNode[],
  dragged: ReadonlySet<string>,
  chains: ReadonlyMap<string, readonly string[]>,
): Set<string> {
  const affected = new Set<string>();
  for (const node of nodes) {
    const draggedAncestor = (chains.get(node.id) ?? []).some((ancestorId) =>
      dragged.has(ancestorId),
    );
    if (dragged.has(node.id) || draggedAncestor) affected.add(node.id);
  }
  return affected;
}

/**
 * 选参照节点：
 * 1. 拖动根必须存在且自身未折叠，否则没有参照；
 * 2. 参照只取同一父级范围（拖动根共同的最深祖先）；
 * 3. 排除被拖节点及其后代、拖动根的祖先、隐藏/折叠节点（含"祖先隐藏"）、
 *    以及贴在被拖节点上的贴纸。
 */
export function getAlignmentReferenceIds(
  nodes: readonly AlignmentNode[],
  draggedIds: readonly string[],
): string[] {
  const byId = indexNodesById(nodes);
  const chains = new Map<string, readonly string[]>();
  nodes.forEach((node) => {
    chains.set(node.id, ancestorIdChain(node, byId));
  });
  const dragged = toIdSet(draggedIds);

  const roots = nodes.filter((node) => isDragRoot(node, dragged, chains));
  if (roots.length === 0) return [];
  if (roots.some((node) => node.collapsed)) return [];

  const scope = findCommonScope(roots, chains);
  const movingAncestors = collectAncestorIds(roots, chains);
  const affected = collectAffectedIds(nodes, dragged, chains);

  const referenceIds: string[] = [];
  for (const node of nodes) {
    if (node.parentId !== scope) continue;
    if (affected.has(node.id) || movingAncestors.has(node.id)) continue;
    if (node.hidden || node.collapsed) continue;
    const hiddenAbove = (chains.get(node.id) ?? []).some(
      (ancestorId) => byId.get(ancestorId)?.hidden === true,
    );
    if (hiddenAbove) continue;
    if (node.type === "sticker" && affected.has(String(node.data?.targetId ?? ""))) continue;
    referenceIds.push(node.id);
  }
  return referenceIds;
}

function candidateKey(
  referenceId: string,
  targetAnchorIndex: number,
  sourceAnchorIndex: number,
): string {
  return `align:${referenceId}:${targetAnchorIndex}:${sourceAnchorIndex}`;
}

/** 两框在交叉轴上的间距：重叠为 0，否则取两个方向间隙的较大者。 */
function separationOf(
  moving: AlignmentRect,
  reference: AlignmentReference,
  crossAxis: AlignmentAxis,
): number {
  const gapAfterReference = axisStart(reference, crossAxis) - axisEnd(moving, crossAxis);
  const gapBeforeReference = axisStart(moving, crossAxis) - axisEnd(reference, crossAxis);
  return Math.max(0, gapAfterReference, gapBeforeReference);
}

/**
 * 某一条轴上的全部候选对齐：参照三锚点 × 被拖三锚点，屏幕距离在容差内才收。
 * `separation` 是两框在该轴垂直方向上的间距（重叠为 0），用于同距离时的优先级。
 */
function collectAxisCandidates(
  moving: AlignmentRect,
  references: readonly AlignmentReference[],
  viewport: AlignmentViewport,
  axis: AlignmentAxis,
  tolerance: number,
): AlignmentCandidate[] {
  const crossAxis = otherAxis(axis);
  const movingAnchors = axisAnchors(moving, axis);
  const candidates: AlignmentCandidate[] = [];
  references.forEach((reference) => {
    const separation = separationOf(moving, reference, crossAxis);
    const referenceAnchors = axisAnchors(reference, axis);
    for (const [targetAnchorIndex, targetAnchor] of referenceAnchors.entries()) {
      if (!isWithinViewport(targetAnchor, viewport, axis)) continue;
      movingAnchors.forEach((sourceAnchor, sourceAnchorIndex) => {
        const offset = targetAnchor - sourceAnchor;
        if (Math.abs(offset) > tolerance) return;
        if (!isWithinViewport(sourceAnchor, viewport, axis)) return;
        candidates.push({
          key: candidateKey(reference.id, targetAnchorIndex, sourceAnchorIndex),
          delta: offset,
          priority: sourceAnchorIndex === targetAnchorIndex ? 0 : 1,
          separation,
        });
      });
    }
  });
  return candidates;
}

const withinScreenDistance = (
  candidate: AlignmentCandidate,
  zoom: number,
  distancePx: number,
): boolean => Math.abs(candidate.delta) * zoom <= distancePx;

/** 上一次锁住的候选只要还在 release 距离内就继续保留——吸附带比进入带宽。 */
function pickRetainedCandidate(
  candidates: readonly AlignmentCandidate[],
  lock: string | undefined,
  zoom: number,
): AlignmentCandidate | undefined {
  if (lock === undefined) return undefined;
  const retainedIndex = candidates.findIndex(
    (candidate) =>
      candidate.key === lock &&
      withinScreenDistance(candidate, zoom, ALIGNMENT_RELEASE_DISTANCE_PX),
  );
  return retainedIndex === -1 ? undefined : candidates[retainedIndex];
}

/** 同距离时依次比锚点角色（同类优先）、垂直间距、key，保证结果确定。 */
function compareCandidates(a: AlignmentCandidate, b: AlignmentCandidate): number {
  return (
    Math.abs(a.delta) - Math.abs(b.delta) ||
    a.priority - b.priority ||
    a.separation - b.separation ||
    a.key.localeCompare(b.key)
  );
}

function pickNearestCandidate(
  candidates: readonly AlignmentCandidate[],
  zoom: number,
): AlignmentCandidate | undefined {
  let best: AlignmentCandidate | undefined;
  for (const candidate of candidates) {
    if (!withinScreenDistance(candidate, zoom, ALIGNMENT_SNAP_DISTANCE_PX)) continue;
    if (best === undefined || compareCandidates(candidate, best) < 0) best = candidate;
  }
  return best;
}

function chooseCandidate(
  candidates: readonly AlignmentCandidate[],
  zoom: number,
  lock: string | undefined,
): AlignmentCandidate | undefined {
  const retained = pickRetainedCandidate(candidates, lock, zoom);
  return retained ?? pickNearestCandidate(candidates, zoom);
}

/** 收集与某锚点位置对齐（误差 < epsilon）的全部参照。 */
function collectAlignedReferences(
  position: number,
  references: readonly AlignmentReference[],
  axis: AlignmentAxis,
): AlignmentReference[] {
  return references.filter((reference) =>
    axisAnchors(reference, axis).some(
      (referenceAnchor) => Math.abs(referenceAnchor - position) < ALIGNMENT_EPSILON,
    ),
  );
}

/** 一条整幅虚线：x 轴产出竖线、y 轴产出横线。
 *  先把四个坐标按轴算成中间量，再一次性组对象——两种轴的字段语义一目了然。 */
function makeAlignmentGuide(
  axis: AlignmentAxis,
  position: number,
  line: GuideLine,
): AlignmentGuide {
  const alongX = axis === "x";
  const x1 = alongX ? position : line.start;
  const x2 = alongX ? position : line.end;
  const y1 = alongX ? line.start : position;
  const y2 = alongX ? line.end : position;
  return { kind: "alignment", x1, x2, y1, y2 };
}

/**
 * 只给"相等锚点"画线段：同一位置（按被拖锚点去重）上，把被拖框与所有对齐参照
 * 在垂直轴上的范围并成一条。x 轴产出竖线，y 轴产出横线。
 */
export function alignmentGuides(
  moving: AlignmentRect,
  references: readonly AlignmentReference[],
  viewport: AlignmentViewport,
  axis: AlignmentAxis,
): AlignmentGuide[] {
  const crossAxis = otherAxis(axis);
  const lines = new Map<number, GuideLine>();
  for (const position of axisAnchors(moving, axis)) {
    if (!isWithinViewport(position, viewport, axis)) continue;
    const alignedReferences = collectAlignedReferences(position, references, axis);
    if (alignedReferences.length === 0) continue;
    const current = lines.get(position);
    let start = current?.start ?? axisStart(moving, crossAxis);
    let end = current?.end ?? axisEnd(moving, crossAxis);
    for (const reference of alignedReferences) {
      start = Math.min(start, axisStart(reference, crossAxis));
      end = Math.max(end, axisEnd(reference, crossAxis));
    }
    lines.set(position, { start, end });
  }

  const guides: AlignmentGuide[] = [];
  for (const [position, line] of lines) {
    guides.push(makeAlignmentGuide(axis, position, line));
  }
  return guides;
}

function emptyAlignmentResult(): AlignmentSnapResult {
  // 每次调用都返回新对象：调用方可能改写 locks / guides，共享实例会串。
  const delta = { x: 0, y: 0 };
  const guides: AlignmentGuide[] = [];
  const locks: AlignmentLocks = {};
  return { delta, guides, locks };
}

/** 旁路、非法缩放、被拖框完全在视口外——三种情况都不做任何吸附。 */
function isSnapEnabled(input: AlignmentSnapInput): boolean {
  const { movingBounds, viewport, zoom } = input;
  return (
    !input.bypass &&
    Number.isFinite(zoom) &&
    zoom > 0 &&
    intersectsViewport(movingBounds, viewport)
  );
}

/** 给某一轴记下本次锁定的候选 key（保持键插入次序：先 x 后 y）。 */
function withAxisLock(
  locks: AlignmentLocks,
  axis: AlignmentAxis,
  key: string,
): AlignmentLocks {
  return { ...locks, [axis]: key };
}

interface AppliedAxisSnap {
  key: string;
  guides: AlignmentGuide[];
}

/** 把一条轴的锁定 key 与虚线一起算出来，让主循环只做累积。 */
function applyAxisSnap(
  axis: AlignmentAxis,
  candidate: AlignmentCandidate,
  snapped: AlignmentRect,
  references: readonly AlignmentReference[],
  viewport: AlignmentViewport,
): AppliedAxisSnap {
  return {
    key: candidate.key,
    guides: alignmentGuides(snapped, references, viewport, axis),
  };
}

/**
 * 一次拖动帧的吸附结果。
 *
 * 两轴各自独立挑候选；候选距离先换算成屏幕像素再比阈值（世界坐标阈值 =
 * 像素阈值 / zoom）。返回的 `locks` 要由调用方在拖动会话里保存，下一帧传回来，
 * 才能实现"已吸住的候选在更宽的 release 带内不脱手"。
 */
export function resolveNodeAlignmentSnap(
  input: AlignmentSnapInput,
  locks: AlignmentLocks = {},
): AlignmentSnapResult {
  const { movingBounds, viewport, zoom } = input;
  if (!isSnapEnabled(input)) return emptyAlignmentResult();

  const visibleReferences = input.references.filter((reference) =>
    intersectsViewport(reference, viewport),
  );

  const chosenByAxis: Partial<Record<AlignmentAxis, AlignmentCandidate>> = {};
  for (const axis of SNAP_AXES) {
    const candidates = collectAxisCandidates(
      movingBounds,
      visibleReferences,
      viewport,
      axis,
      ALIGNMENT_RELEASE_DISTANCE_PX / zoom,
    );
    chosenByAxis[axis] = chooseCandidate(candidates, zoom, locks[axis]);
  }

  const deltaX = chosenByAxis.x?.delta ?? 0;
  const deltaY = chosenByAxis.y?.delta ?? 0;
  const snapped: AlignmentRect = {
    ...movingBounds,
    x: movingBounds.x + deltaX,
    y: movingBounds.y + deltaY,
  };

  const guides: AlignmentGuide[] = [];
  let nextLocks: AlignmentLocks = {};
  for (const axis of SNAP_AXES) {
    const candidate = chosenByAxis[axis];
    if (candidate === undefined) continue;
    const applied = applyAxisSnap(axis, candidate, snapped, visibleReferences, viewport);
    nextLocks = withAxisLock(nextLocks, axis, applied.key);
    applied.guides.forEach((guide) => guides.push(guide));
  }

  return { delta: { x: deltaX, y: deltaY }, guides, locks: nextLocks };
}

/** 多选拖动时的外接框：取所有矩形的并集；空表回 `undefined`。 */
export function unionAlignmentRect(
  rects: readonly AlignmentRect[],
): AlignmentRect | undefined {
  if (rects.length === 0) return undefined;
  let left = Number.POSITIVE_INFINITY;
  let top = Number.POSITIVE_INFINITY;
  let right = Number.NEGATIVE_INFINITY;
  let bottom = Number.NEGATIVE_INFINITY;
  for (const rect of rects) {
    left = Math.min(left, rect.x);
    top = Math.min(top, rect.y);
    right = Math.max(right, rect.x + rect.width);
    bottom = Math.max(bottom, rect.y + rect.height);
  }
  return { x: left, y: top, width: right - left, height: bottom - top };
}
