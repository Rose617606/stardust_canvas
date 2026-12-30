/** 搜索状态机：防抖、撤单与三态结算。
 *
 * 机件与结果类型解耦（泛型 `Result`）——"一发搜索收什么"由调用方注入的 `run`
 * 决定；本 hook 只管何时发、怎么撤、以及结果/加载/错误三态怎么落。
 *
 * 三条不能动的行为（调用点与测试都依赖）：
 *
 * 1. 查询 trim 后为空 ⇒ 清场并返回，**一个请求都不发**。这不是优化，是搜索框
 *    这道闸的契约：后端对空查询回 400。
 * 2. 防抖从 `search()` 被调用的那一刻起算，`loading` 立刻置真——防抖窗口内
 *    转圈，结果区保持上一发的内容，不闪白。
 * 3. 上一发在**新一发定时器落地时**才被撤掉；回来后再验一次撤单标记，防止
 *    "旧查询后到、覆盖新结果"。
 *
 * 一处有意的口径：失败落成 `error` 态而不是吞成空结果——调用方因此能区分
 * "搜不到"与"搜坏了"；被自己撤掉的那一发不算失败，不闪错误态。
 */

import { useCallback, useEffect, useReducer, useRef } from "react";
import { isAbortError } from "./canvasSearchClient";
import { SEARCH_DEBOUNCE_MS } from "./searchConstants";

export interface UseCanvasSearchOptions<Result> {
  /** 一发搜索的执行体（收 query 与取消信号）。注入进来是为了测试能换掉网络
   * 那一段，而**不是**换掉这个 hook 本身——防抖/撤单/状态机照走真代码。 */
  run: (query: string, signal: AbortSignal) => Promise<Result[]>;
  debounceMs?: number;
}

export interface CanvasSearchState<Result> {
  results: Result[];
  loading: boolean;
  error: Error | null;
  /** 查询变了就调它（含空串——空串会清空结果并**不发请求**）。 */
  search(query: string): void;
  clear(): void;
}

/** 三态快照：对外暴露的三个字段就是这张表的投影。 */
interface SearchSnapshot<Result> {
  results: Result[];
  loading: boolean;
  error: Error | null;
}

type SearchTransition<Result> =
  | { readonly type: "begin" }
  | { readonly type: "deliver"; readonly results: Result[] }
  | { readonly type: "reject"; readonly error: Error }
  | { readonly type: "reset" };

function emptySnapshot<Result>(): SearchSnapshot<Result> {
  return { results: [], loading: false, error: null };
}

/**
 * 状态迁移表。两条容易写错的格子：
 * - `deliver` 不碰 `error`：起跑时已清过错，而"上一发被撤前的失败"不该被
 *   这一发的成功追认掉（两条请求在防抖间隙里可以短暂交错）。
 * - `reject` 不碰 `results`：失败时保留上一发的结果，而不是清成空表。
 */
function applySearchTransition<Result>(
  snapshot: SearchSnapshot<Result>,
  transition: SearchTransition<Result>,
): SearchSnapshot<Result> {
  switch (transition.type) {
    case "begin":
      return { results: snapshot.results, loading: true, error: null };
    case "deliver":
      return { results: transition.results, loading: false, error: snapshot.error };
    case "reject":
      return { results: snapshot.results, loading: false, error: transition.error };
    case "reset":
      return emptySnapshot<Result>();
  }
  return snapshot;
}

/** 一发搜索占用的两样可清理物：防抖定时器与在飞请求。 */
interface PendingWork {
  timer: ReturnType<typeof setTimeout> | null;
  controller: AbortController | null;
}

function stopTimer(pending: PendingWork): void {
  if (pending.timer === null) return;
  clearTimeout(pending.timer);
  pending.timer = null;
}

function stopRequest(pending: PendingWork): void {
  pending.controller?.abort();
  pending.controller = null;
}

function stopEverything(pending: PendingWork): void {
  stopTimer(pending);
  stopRequest(pending);
}

export function useCanvasSearch<Result>(
  options: UseCanvasSearchOptions<Result>,
): CanvasSearchState<Result> {
  const { run, debounceMs = SEARCH_DEBOUNCE_MS } = options;

  const [snapshot, dispatch] = useReducer(
    applySearchTransition<Result>,
    undefined,
    emptySnapshot<Result>,
  );
  const pendingRef = useRef<PendingWork>({ timer: null, controller: null });
  // Why 经 ref 取最新执行体：调用方常传内联箭头函数，若把它放进 `search` 的
  // 依赖表，`search` 的身份会随每次渲染变化；对话框的 `[query, search]` effect
  // 就会反复重跑，把刚发出的请求又撤一次。语义仍然是"总是用最新那一版 run"。
  const latestRunRef = useRef(run);
  latestRunRef.current = run;

  const clear = useCallback((): void => {
    stopEverything(pendingRef.current);
    dispatch({ type: "reset" });
  }, []);

  const search = useCallback(
    (query: string): void => {
      const pending = pendingRef.current;
      stopTimer(pending);
      const keyword = query.trim();
      if (keyword === "") {
        // 空查询那一格：清场 + 返回，**一个请求都不发**。
        clear();
        return;
      }
      dispatch({ type: "begin" });
      pending.timer = setTimeout(() => {
        pending.timer = null;
        // 先撤上一发再起新的：晚到的旧结果由下面的 aborted 判据拦下。
        stopRequest(pending);
        const controller = new AbortController();
        pending.controller = controller;
        void latestRunRef.current(keyword, controller.signal).then(
          (matches) => {
            if (controller.signal.aborted) return;
            dispatch({ type: "deliver", results: matches });
          },
          (caught: unknown) => {
            // 被自己撤掉的那一发不算失败——换查询时每一发都会走到这里。
            if (isAbortError(caught) || controller.signal.aborted) return;
            dispatch({
              type: "reject",
              error: caught instanceof Error ? caught : new Error(String(caught)),
            });
          },
        );
      }, debounceMs);
    },
    [clear, debounceMs],
  );

  // 卸载：撤掉在飞的那一发并清定时器，避免回来后朝已卸载的树落状态。
  useEffect(() => () => stopEverything(pendingRef.current), []);

  return {
    results: snapshot.results,
    loading: snapshot.loading,
    error: snapshot.error,
    search,
    clear,
  };
}
