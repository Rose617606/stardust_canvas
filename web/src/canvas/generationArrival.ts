/** UX-14：生成完成「连接亮起 → 作品落卡」的**一次**反馈。
 *
 * 依据＝第 4.5 节（生成完成：新作品落回画布时做一次克制的"连接亮起→结果出现"，
 * 作为 Stardust 独有的品牌时刻；**不是**给每张卡加光效、不是常驻动画）＋第 5.2 节
 *（结果卡与来源卡之间的连接是品牌表现的重点，比给卡片加光效更有意义）。
 *
 * 识别判据（纯函数，从服务端 `canvas_updated` 的增量桶里认）：
 * - 这一次必须是**生成写入**（`changeOrigin === "generation"`，P-387）；
 * - **新增**一张**带资产**的媒体卡（image/video/audio＋assetId）＝作品落卡；
 * - 且有一条**新增**边指向它＝来源卡 → 结果卡的连接。
 * 只更新不发新卡（拖动/改参数/任务卡回填）不算；新增文本/组/空卡也不算。
 *
 * 边界（P-387）：增量桶的形状**不能**说明"这一次是生成"——
 * 用户跨窗口粘贴一批带来源边的媒体卡，桶与生成落卡完全同形。来源标记由服务端
 * 显式给出（`changeOrigin`）；**缺失/域外一律不闪**（旧服务端不支持这个键 ⇒
 * UX-14 静默降级为"没有反馈"，而不是误报一次没发生的生成）。
 */

import { CANVAS_CHANGE_ORIGIN_GENERATION } from "./canvasSocket";
import type { CanvasUpdatedBuckets } from "./canvasSocket";
import type { CanvasNode } from "../types/canvas";

/** 连接亮起的类名（样式在 `generationArrival.css`，token 书写）。 */
export const GENERATION_ARRIVAL_EDGE_CLASS = "generation-arrived-edge";
/** 结果卡落位的类名（同上）。 */
export const GENERATION_ARRIVAL_NODE_CLASS = "generation-arrived-node";

/** 反馈时长（ms）：连接亮起 700ms、落卡 280ms 都在这段窗口内播完，然后一次性清类。
 *  Why 收在 600–1200：第 4.5 节的"一次短促强调"；超过 1.2s 会变成常驻动画。 */
export const GENERATION_ARRIVAL_MS = 900;

/** 落卡视觉：媒体卡且已带资产（`isEmpty` 的空卡不算）。 */
function isLandedMediaNode(node: CanvasNode): boolean {
  if (node.type !== "image" && node.type !== "video" && node.type !== "audio") return false;
  if (node.isEmpty === true) return false;
  return typeof node.assetId === "string" && node.assetId !== "";
}

export interface GenerationArrivalDetection {
  readonly nodeIds: string[];
  readonly edgeIds: string[];
}

/** 从一帧增量桶里认「作品落卡＋来源连接」；没有 ⇒ null。 */
export function detectGenerationArrival(
  buckets: CanvasUpdatedBuckets,
): GenerationArrivalDetection | null {
  // ★ P-387：先认来路——形状对但来路不是生成（跨窗口粘贴/拖入）⇒ 不播反馈。
  // 缺失（旧服务端/旧帧）同样不闪：宁可少一次装饰，也不让 UI 声称没发生的事。
  if (buckets.changeOrigin !== CANVAS_CHANGE_ORIGIN_GENERATION) return null;
  const landed = new Map<string, CanvasNode>();
  for (const node of buckets.addedNodes) {
    if (isLandedMediaNode(node)) landed.set(node.id, node);
  }
  if (landed.size === 0) return null;
  const edgeIds: string[] = [];
  const nodeIds = new Set<string>();
  for (const edge of buckets.addedEdges) {
    const target = landed.get(edge.target);
    if (target === undefined) continue;
    edgeIds.push(edge.id);
    nodeIds.add(target.id);
  }
  if (edgeIds.length === 0) return null;
  return { nodeIds: Array.from(nodeIds), edgeIds };
}

/** 用户关了动效 ⇒ 不走动画、直达终态（第 4.5 节保留既有 reduced-motion 降级）。 */
export function prefersReducedMotion(): boolean {
  try {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch (error) {
    console.warn("[generation-arrival] 读取动效偏好失败，按允许动效处理", error);
    return false;
  }
}
