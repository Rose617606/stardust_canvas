/** 波形载荷的判据与整形（纯函数，不带 React）。
 *
 * 载荷形状由后端定：`{ peaks: [ [桶值…] ], duration }`。外层数组是声道列表——
 * 单声道文件也只有一层内层，所以"取第一条声道"的归一化必须集中在这里，不能让
 * 每个渲染点各写一遍（写岔一次就是波形静音或画错声道）。
 *
 * 判据三条：`peaks` 必须是数组；`duration` 必须是有限数字；非对象 / null 直接拒。
 * 布尔不算数字——JSON 里的 `true` 在 JS 里是 boolean，`typeof` 这一格要挡住它。
 */

import type { AudioPeaksPayload } from "./previewApi";

/** 桶值的满量程：后端已按 ±1 归一，这里只做显示前的防御性夹取。 */
const FULL_SCALE = 1;

/** 有限数字判定（挡掉 NaN / ±Infinity / 非数字类型）。 */
function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** 载荷形状闸：`peaks` 是数组且 `duration` 是有限数字。 */
export function isAudioPeaksPayload(value: unknown): value is AudioPeaksPayload {
  if (value === null || typeof value !== "object") return false;
  const payload = value as { peaks?: unknown; duration?: unknown };
  return Array.isArray(payload.peaks) && isFiniteNumber(payload.duration);
}

/**
 * 取第一条声道，并把桶值转成**非负幅度**（负数翻正），再夹到 ±1 的显示范围。
 *
 * 夹取是防御性的：后端已经按满量程归一，但手改过的缓存文件可能带越界值——
 * 画布上的柱子是矩形，越界就是视觉噪声。脏值（字符串/null/NaN/Infinity）
 * 当 0，不把整条波形拖坏。
 */
export function readPeaksChannel(payload: AudioPeaksPayload): number[] {
  const firstChannel: unknown = payload.peaks[0];
  if (!Array.isArray(firstChannel)) return [];
  const amplitudes: number[] = [];
  for (const rawValue of firstChannel) {
    const magnitude = isFiniteNumber(rawValue) ? Math.abs(rawValue) : 0;
    amplitudes.push(Math.min(magnitude, FULL_SCALE));
  }
  return amplitudes;
}

/** 载荷 → 时长（秒）。非有限值或非正数归零——负宽度画不出来。 */
export function peaksDurationSeconds(payload: AudioPeaksPayload): number {
  const seconds = payload.duration;
  return Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
}
