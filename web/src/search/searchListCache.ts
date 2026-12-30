/** 三条「全量列表」腿的**开面缓存** —— 一次开面只拉一次，之后本地过滤。
 * ★ 模型目录腿随页签移除（P-140b），四条变三条。
 *
 * ## 口径（P-25）
 *
 * - **空查询不发**：缓存由第一次非空搜索创建（本模块不自己起定时器，也不在开面时拉）；
 * - **每开一次缓存一份、关闭即弃**：`CanvasSearchOverlay` 每次开面 `createSearchListCache`
 *   一个新实例并绑一个 `AbortController`，关面时 `abort()` ＋ 丢引用；
 * - **成功才缓存，失败不缓存**：失败的那条腿下一次搜索会重试（拉取失败不缓存，
 *   下次再试）；
 * - **并发去重**：同一条腿在飞时，后续搜索**加入同一个 Promise**，不会因连续输入重复拉。
 *
 * ## 为什么不在 `runSearch` 里直接 `fetch`
 *
 * 搜索面每换一个字就撤上一发（`useCanvasSearch` 的 `AbortController`）。若把列表腿绑在
 * **每一发**的信号上，换字会把正在拉的全量撤掉、下一发又重拉——"只拉一次"当场失效。
 * 因此列表腿绑的是**开面级**信号（本模块构造时注入），与逐发搜索信号解耦。
 */

import { settleSearchLeg, type SearchLegOutcome, type SearchListLegId } from "./searchLegs";
import type { ComfyUiWorkflowRow } from "../comfyui/comfyuiLibraryConstants";
import type { SkillRow } from "../skills/skillsConstants";
import type { VoiceInfo } from "../voice/voiceConstants";

/** 一条腿的全量行类型（`leg id → 行类型` 的**唯一事实来源**）。 */
export interface SearchListRows {
  workflows: ComfyUiWorkflowRow[];
  skills: SkillRow[];
  voices: VoiceInfo[];
}

export interface SearchListCache {
  /** 取一条腿的全量行：命中缓存 ⇒ 直接回；在飞 ⇒ 加入；否则起一发（成功才落缓存）。 */
  load<K extends SearchListLegId>(
    leg: K,
    fetcher: (signal: AbortSignal) => Promise<SearchListRows[K]>,
  ): Promise<SearchLegOutcome<SearchListRows[K]>>;
}

export function createSearchListCache(signal: AbortSignal): SearchListCache {
  const rows: Partial<SearchListRows> = {};
  // 在飞表的元素类型用 `unknown`（各腿行类型不同）；读回时按 `leg` 断言成 K 对应的那一格
  // ——写入处是同一个泛型 K，读回不会串腿。
  const inflight: Partial<Record<SearchListLegId, Promise<SearchLegOutcome<unknown>>>> = {};

  return {
    load<K extends SearchListLegId>(
      leg: K,
      fetcher: (signal: AbortSignal) => Promise<SearchListRows[K]>,
    ): Promise<SearchLegOutcome<SearchListRows[K]>> {
      const cached = rows[leg];
      if (cached !== undefined) {
        return Promise.resolve({ ok: true, value: cached });
      }
      const existing = inflight[leg];
      if (existing !== undefined) {
        return existing as Promise<SearchLegOutcome<SearchListRows[K]>>;
      }
      const promise = (async (): Promise<SearchLegOutcome<SearchListRows[K]>> => {
        try {
          const outcome = await settleSearchLeg(leg, () => fetcher(signal));
          if (outcome.ok) {
            // 泛型下标写入：K 与 leg 同一，类型对齐；失败不落缓存（下次再试）。
            rows[leg] = outcome.value;
          }
          return outcome;
        } finally {
          delete inflight[leg];
        }
      })();
      inflight[leg] = promise as Promise<SearchLegOutcome<unknown>>;
      return promise;
    },
  };
}
