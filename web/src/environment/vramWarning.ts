/** 影音入口的显存提示 —— 后端 `GET /api/environment` 的**只读映射**（P-267）。
 *
 * ★ 唯一判据在后端：`vram.ok` 是后端算好的"达不达标"，`hint` 是后端给的人话。
 * 前端**不拿 total_gb 重算阈值**（P-260 的教训：两处各算一套，改一处就漂）；
 * 本文件只在 `ok === false` 时把 `hint` 按原值交出去。
 */

import type { EnvironmentReport } from "./environmentConstants";

/** 提示行的锚（卡片与媒体编辑面板共用；测试按它找）。 */
export const VRAM_WARNING_TESTID = "vram-warning";

/** `ok === true` ⇒ 不提示；`ok === false` ⇒ 后端 `hint` 照实返回。
 *
 * `hint` 为空的兜底：契约说失败格一定有 `hint`，但"契约应该有"不是校验——
 * 真拿到空 hint 时退回同一格的 `detail`（仍是后端原始文案），不自己拼阈值，也不静默丢警告。
 */
export function vramWarningText(report: EnvironmentReport | null): string | null {
  if (report === null || report.vram.ok) return null;
  const hint = report.vram.hint;
  if (hint !== null && hint.trim() !== "") return hint;
  const detail = report.vram.detail;
  return detail.trim() !== "" ? detail : null;
}
