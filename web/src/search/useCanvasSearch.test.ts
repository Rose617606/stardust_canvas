import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useCanvasSearch } from "./useCanvasSearch";
import { SEARCH_DEBOUNCE_MS } from "./searchConstants";
import type { CanvasNodeMatch } from "./canvasSearchClient";

function abortError(): DOMException {
  return new DOMException("The operation was aborted.", "AbortError");
}

describe("useCanvasSearch", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("空查询不发请求（客户端闸，逐字 `const q = query.trim();` ／ `if (!q) {` ／ `clear();` / `return;`）", async () => {
    const run = vi.fn(async () => [] as CanvasNodeMatch[]);
    const { result } = renderHook(() => useCanvasSearch({ run }));

    act(() => result.current.search("   "));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS * 3);
    });

    expect(run).not.toHaveBeenCalled();
    expect(result.current.results).toEqual([]);
    expect(result.current.loading).toBe(false);
  });

  it("防抖 200ms：敲字期间一发都不发，停手之后只发最后一发", async () => {
    const run = vi.fn(async (_query: string, _signal: AbortSignal) => [] as CanvasNodeMatch[]);
    const { result } = renderHook(() => useCanvasSearch({ run }));

    act(() => result.current.search("甲"));
    act(() => {
      vi.advanceTimersByTime(100);
    });
    act(() => result.current.search("甲乙"));
    act(() => {
      vi.advanceTimersByTime(100);
    });
    act(() => result.current.search("甲乙丙"));
    expect(run).not.toHaveBeenCalled();

    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });

    expect(run).toHaveBeenCalledTimes(1);
    expect(run.mock.calls[0][0]).toBe("甲乙丙");
  });

  it("防抖窗口内 loading 就置真（逐字 `setLoading(true);`，在定时器之前）", () => {
    const run = vi.fn(async () => [] as CanvasNodeMatch[]);
    const { result } = renderHook(() => useCanvasSearch({ run }));

    act(() => result.current.search("甲"));

    expect(result.current.loading).toBe(true);
    expect(run).not.toHaveBeenCalled();
  });

  it("查询前后空格被 trim 掉再发（`const q = query.trim()`）", async () => {
    const run = vi.fn(async (_query: string, _signal: AbortSignal) => [] as CanvasNodeMatch[]);
    const { result } = renderHook(() => useCanvasSearch({ run }));

    act(() => result.current.search("  甲  "));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });

    expect(run.mock.calls[0][0]).toBe("甲");
  });

  it("换查询先撤上一发（signal.aborted 变真），且旧结果不覆盖新结果", async () => {
    const signals: AbortSignal[] = [];
    let resolveFirst: ((matches: CanvasNodeMatch[]) => void) | null = null;
    const run = vi.fn((query: string, signal: AbortSignal) => {
      signals.push(signal);
      if (query === "旧") {
        return new Promise<CanvasNodeMatch[]>((resolve) => {
          resolveFirst = resolve;
        });
      }
      return Promise.resolve([{ id: "n-new", name: "新" }] as CanvasNodeMatch[]);
    });
    const { result } = renderHook(() => useCanvasSearch({ run }));

    act(() => result.current.search("旧"));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });
    act(() => result.current.search("新"));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });

    expect(signals[0].aborted).toBe(true);
    expect(result.current.results).toEqual([{ id: "n-new", name: "新" }]);

    // 旧的那一发后到，也不许把新结果顶掉
    await act(async () => {
      resolveFirst?.([{ id: "n-old", name: "旧" }]);
    });
    expect(result.current.results).toEqual([{ id: "n-new", name: "新" }]);
  });

  it("失败进 error 态（**登记偏离**：不吃成空结果）", async () => {
    const run = vi.fn(async () => {
      throw new Error("query must be a non-empty string");
    });
    const { result } = renderHook(() => useCanvasSearch({ run }));

    act(() => result.current.search("甲"));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });

    // 不用 waitFor：它内部吃定时器，在假时钟下会白等到超时。
    expect(result.current.error?.message).toBe("query must be a non-empty string");
    expect(result.current.results).toEqual([]);
    expect(result.current.loading).toBe(false);
  });

  it("被撤掉的那一发不产生错误态，接上来的新查询照常收尾", async () => {
    // 「撤单」**成对发生**：撤的那一发后面必然跟一发新的
    // （`abort()` 就在新 fetch 之前，搜索框会话族打包产物中可搜）。所以这一格要成对地测。
    const run = vi.fn(async (query: string) => {
      if (query === "旧") throw abortError();
      return [{ id: "n-new", name: "新" }] as CanvasNodeMatch[];
    });
    const { result } = renderHook(() => useCanvasSearch({ run }));

    act(() => result.current.search("旧"));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });
    expect(result.current.error).toBeNull();

    act(() => result.current.search("新"));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });

    expect(result.current.error).toBeNull();
    expect(result.current.loading).toBe(false);
    expect(result.current.results).toEqual([{ id: "n-new", name: "新" }]);
  });

  it("clear 撤单 + 清空 + 收掉 loading", async () => {
    const run = vi.fn(() => new Promise<CanvasNodeMatch[]>(() => {}));
    const { result } = renderHook(() => useCanvasSearch({ run }));

    act(() => result.current.search("甲"));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });
    expect(result.current.loading).toBe(true);

    act(() => result.current.clear());

    expect(result.current.results).toEqual([]);
    expect(result.current.loading).toBe(false);
  });

  it("卸载撤掉在飞的那一发（逐字 `abortRef.current?.abort();` ／ `if (timerRef.current) clearTimeout(timerRef.current);`）", async () => {
    const signals: AbortSignal[] = [];
    const run = vi.fn((_query: string, signal: AbortSignal) => {
      signals.push(signal);
      return new Promise<CanvasNodeMatch[]>(() => {});
    });
    const { result, unmount } = renderHook(() => useCanvasSearch({ run }));

    act(() => result.current.search("甲"));
    await act(async () => {
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    });
    unmount();

    expect(signals[0].aborted).toBe(true);
  });
});
