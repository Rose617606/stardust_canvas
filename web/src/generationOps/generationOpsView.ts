/** 生成观测的**展示映射**（纯函数）——类型/来源中文、合计排序、数据时间。
 *
 * 口径出处（成片台改版计划）：
 * - 类型/来源的中文词取「生成队列」的标签口径
 *   （图片/视频/音频；Agent/画布/画布组/未知来源）；
 * - 表格按**合计降序**排（计划第 10.1 节的 `generationOpsView.ts` 一条）；
 * - 数据时间只显示服务端 `updatedAt` 的真实值，算不出就显示“—”，不编。
 */

import type { GenerationQueueItem } from "./generationOpsConstants";

/** 后端 `REGISTRY_MEDIA_TYPES`（image/video/audio）的中文名。 */
export const GENERATION_QUEUE_MEDIA_TYPE_LABELS: Readonly<Record<string, string>> = {
  image: "图片",
  video: "视频",
  audio: "音频",
};

/** 后端 `source` 四档的中文名。 */
export const GENERATION_QUEUE_SOURCE_LABELS: Readonly<Record<string, string>> = {
  canvas: "画布",
  agent: "Agent",
  canvas_group: "画布组",
  unknown: "来源未知",
};

/** 类型：认不出/为空显示“—”（不硬塞进某一类，也不冒充“未知类型”）。 */
export function generationQueueMediaTypeLabel(value: string | null | undefined): string {
  if (typeof value !== "string" || value === "") return "—";
  return GENERATION_QUEUE_MEDIA_TYPE_LABELS[value] ?? value;
}

/** 来源：认不出/为空显示“来源未知”。 */
export function generationQueueSourceLabel(value: string | null | undefined): string {
  if (typeof value !== "string" || value === "") return "来源未知";
  return GENERATION_QUEUE_SOURCE_LABELS[value] ?? value;
}

/** 合计降序；同合计再按模型/类型/来源稳定排序，避免每次刷新行序跳动。 */
export function sortGenerationQueueItems(
  items: readonly GenerationQueueItem[],
): GenerationQueueItem[] {
  return [...items].sort((left, right) => {
    if (right.total !== left.total) return right.total - left.total;
    const byModel = left.model.localeCompare(right.model, "zh-CN");
    if (byModel !== 0) return byModel;
    const byMediaType = String(left.mediaType).localeCompare(String(right.mediaType));
    if (byMediaType !== 0) return byMediaType;
    return String(left.source).localeCompare(String(right.source));
  });
}

/** 毫秒时间戳 → 本地 `HH:MM:SS`；非有限数/非法日期显示“—”。 */
export function formatGenerationOpsDataTime(updatedAt: number): string {
  if (!Number.isFinite(updatedAt)) return "—";
  const date = new Date(updatedAt);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).format(date);
}
