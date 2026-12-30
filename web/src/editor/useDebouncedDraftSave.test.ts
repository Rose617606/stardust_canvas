import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useDebouncedDraftSave } from "./useDebouncedDraftSave";
import { DRAFT_SAVE_DEBOUNCE_MS } from "./constants";

// 夹具只装"时间"与"落盘回调"（那是传输面），**不装被测的 hook 本身**——
// `useDebouncedDraftSave` 照走真代码，断言的是它的行为。

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe("useDebouncedDraftSave", () => {
  it("防抖 800ms：早一毫秒不写，到点才写（牙齿：把常量改成 0，第一条断言就红）", async () => {
    const onDraftChange = vi.fn(async () => {});
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSave("hello");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS - 1);
    expect(onDraftChange).not.toHaveBeenCalled();

    await advance(1);
    expect(onDraftChange).toHaveBeenCalledTimes(1);
    expect(onDraftChange).toHaveBeenCalledWith("hello");
  });

  it("连敲只写一次，写的是最后一版（防抖合并）", async () => {
    const onDraftChange = vi.fn(async () => {});
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSave("a");
      result.current.scheduleDraftSave("ab");
      result.current.scheduleDraftSave("abc");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);

    expect(onDraftChange).toHaveBeenCalledTimes(1);
    expect(onDraftChange).toHaveBeenCalledWith("abc");
  });

  it("scheduleDraftSaveFrom 存的是 reader 不是值：到点时读到的正文才作数（牙齿：改成调度时取值，" +
    "写出去的就是 800ms 前那一版）", async () => {
    let current = "第一版";
    const onDraftChange = vi.fn(async () => {});
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      // 调度时值是"第一版"
      result.current.scheduleDraftSaveFrom(() => current);
    });
    // 防抖窗口里用户继续敲
    current = "第一版 + 第二版";
    await advance(DRAFT_SAVE_DEBOUNCE_MS);

    expect(onDraftChange).toHaveBeenCalledWith("第一版 + 第二版");
  });

  it("与已落盘同值不重发（关掉编辑器不动笔不会写盘）", async () => {
    const onDraftChange = vi.fn(async () => {});
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSave("start");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);

    expect(onDraftChange).not.toHaveBeenCalled();
  });

  it("单飞：写的过程中来的新值排队，只写两次且第二次是最新值", async () => {
    const resolvers: Array<() => void> = [];
    const onDraftChange = vi.fn(
      () => new Promise<void>((resolve) => resolvers.push(resolve)),
    );
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSave("第一次");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    expect(onDraftChange).toHaveBeenCalledTimes(1);
    expect(resolvers).toHaveLength(1);

    // 第一笔还在飞的时候又改了两次
    act(() => {
      result.current.scheduleDraftSave("第二次");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    act(() => {
      result.current.scheduleDraftSave("第三次");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);

    // 单飞：第一笔没落地之前不会有第二笔起飞
    expect(onDraftChange).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolvers[0]();
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    // 队列里的"第二次"被"第三次"覆盖，只补一笔
    expect(onDraftChange).toHaveBeenCalledTimes(2);
    expect(onDraftChange).toHaveBeenLastCalledWith("第三次");

    await act(async () => {
      resolvers[1]();
      await Promise.resolve();
    });
  });

  it("写失败不打断编辑：状态转 failed、不抛；flushDraftSaveAsync 才把错抛出来", async () => {
    const onDraftChange = vi.fn(async () => {
      throw new Error("boom");
    });
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSave("会失败");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);

    expect(onDraftChange).toHaveBeenCalledTimes(1);
    expect(result.current.status).toBe("failed");

    await expect(
      act(async () => {
        await result.current.flushDraftSaveAsync();
      }),
    ).rejects.toThrow("boom");
  });

  it("flushDraftSave 冲出还在防抖里的字，并返回当时的正文", async () => {
    const onDraftChange = vi.fn(async () => {});
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSave("还没到点");
    });
    let returned = "";
    await act(async () => {
      returned = result.current.flushDraftSave();
      await Promise.resolve();
    });

    expect(returned).toBe("还没到点");
    expect(onDraftChange).toHaveBeenCalledWith("还没到点");
  });

  it("resetBaseline 把基线挪过去：此后同值不再写", async () => {
    const onDraftChange = vi.fn(async () => {});
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    await act(async () => {
      result.current.resetBaseline("外部改成了这份");
      await Promise.resolve();
    });
    act(() => {
      result.current.scheduleDraftSave("外部改成了这份");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);

    expect(onDraftChange).not.toHaveBeenCalled();
  });

  it("卸载时冲一次：正在防抖里的字不会丢", async () => {
    const onDraftChange = vi.fn(async () => {});
    const { result, unmount } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSave("卸载前敲的");
    });
    unmount();
    await act(async () => {
      await Promise.resolve();
    });

    expect(onDraftChange).toHaveBeenCalledWith("卸载前敲的");
  });

  it("★ flushDraftSaveAsync 等待写循环期间读者给出新值：再冲一轮并落到最新值（不抛）", async () => {
    const resolvers: Array<() => void> = [];
    const onDraftChange = vi.fn(
      () => new Promise<void>((resolve) => resolvers.push(resolve)),
    );
    let current = "第一版";
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSaveFrom(() => current);
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    expect(onDraftChange).toHaveBeenLastCalledWith("第一版");

    // flush 起手读到「第二版」并入队；此时第一笔仍卡在写循环里。
    current = "第二版";
    const flushPromise = result.current.flushDraftSaveAsync();

    // 第一笔落地后，写循环接着写「第二版」。
    await act(async () => {
      resolvers[0]();
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(resolvers).toHaveLength(2);
    expect(onDraftChange).toHaveBeenLastCalledWith("第二版");

    // 等待期间读者又前进了：flush 收尾重读时应发现与已冲值不同，再冲一轮。
    current = "第三版";
    await act(async () => {
      resolvers[1]();
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(resolvers).toHaveLength(3);
    expect(onDraftChange).toHaveBeenLastCalledWith("第三版");

    await act(async () => {
      resolvers[2]();
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    await flushPromise;

    expect(onDraftChange).toHaveBeenCalledTimes(3);
    expect(result.current.status).toBe("saved");
  });

  it("★ 挂起时调度不写、恢复后能写、forceDraftSave 解除挂起并绕过去重", async () => {
    const onDraftChange = vi.fn(async () => {});
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    await act(async () => {
      result.current.pauseDraftSave();
      result.current.scheduleDraftSave("挂起期间的第一版");
      await Promise.resolve();
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    expect(onDraftChange).not.toHaveBeenCalled();

    await act(async () => {
      result.current.resumeDraftSave();
      result.current.scheduleDraftSave("恢复后的第二版");
      await Promise.resolve();
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    expect(onDraftChange).toHaveBeenCalledTimes(1);
    expect(onDraftChange).toHaveBeenLastCalledWith("恢复后的第二版");

    // 强制值与刚落的基线相同：能写第二次，说明既解除了挂起也绕过了去重。
    await act(async () => {
      result.current.pauseDraftSave();
      result.current.forceDraftSave("恢复后的第二版");
      await Promise.resolve();
      await Promise.resolve();
    });
    await advance(0);
    expect(onDraftChange).toHaveBeenCalledTimes(2);
    expect(onDraftChange).toHaveBeenLastCalledWith("恢复后的第二版");
  });

  it("★ flushDraftSaveAsync 有界多轮再冲：reader 连续换值 20 轮后稳定，逐轮落盘且不抛", async () => {
    const NEW_VALUE_ROUNDS = 20;
    let readCount = 0;
    const readBoundedDraft = (): string => {
      readCount += 1;
      return readCount <= NEW_VALUE_ROUNDS ? `第 ${readCount} 版` : "稳定版";
    };
    const onDraftChange = vi.fn(async (_draft: string) => {});
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSaveFrom(readBoundedDraft);
    });
    // 不让防抖定时器先跑：直接走 flush 的“冲一轮-等落地-重读”多轮路径。
    await act(async () => {
      await result.current.flushDraftSaveAsync();
    });

    const writtenDrafts = onDraftChange.mock.calls.map((call) => call[0]);
    expect(readCount).toBeGreaterThan(NEW_VALUE_ROUNDS);
    // 多轮：至少三笔；且每笔都不同——逐轮把新值送进写循环，没有停在第一版。
    expect(writtenDrafts.length).toBeGreaterThanOrEqual(3);
    expect(new Set(writtenDrafts).size).toBe(writtenDrafts.length);
    expect(writtenDrafts[writtenDrafts.length - 1]).toBe("稳定版");
    expect(result.current.status).toBe("saved");
  });

  it("★ onDraftChange 未提供：调度与 flush 均不写不抛，状态保持 idle", async () => {
    const { result } = renderHook(() => useDebouncedDraftSave("start", undefined));

    act(() => {
      result.current.scheduleDraftSave("没有回调的正文");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    expect(result.current.status).toBe("idle");

    let returned = "";
    await act(async () => {
      returned = result.current.flushDraftSave();
      await Promise.resolve();
    });
    expect(returned).toBe("没有回调的正文");
    expect(result.current.status).toBe("idle");
  });

  it("★ activeWrite 去重：第一笔还在飞时重复调度同一个值，不再发第二笔", async () => {
    const resolvers: Array<() => void> = [];
    const onDraftChange = vi.fn(
      (_draft: string) => new Promise<void>((resolve) => resolvers.push(resolve)),
    );
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSave("同一个值");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    expect(onDraftChange).toHaveBeenCalledTimes(1);
    expect(resolvers).toHaveLength(1);

    // 第一笔仍在飞：重复调度同一个值，命中 activeWrite 去重。
    act(() => {
      result.current.scheduleDraftSave("同一个值");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    expect(onDraftChange).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolvers[0]();
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(onDraftChange).toHaveBeenCalledTimes(1);
    expect(result.current.status).toBe("saved");
  });

  it("★ 防抖重挂：700ms 时改值取消旧计时，旧到点不写、新到点恰好写一次最新值", async () => {
    const onDraftChange = vi.fn(async () => {});
    const { result } = renderHook(() => useDebouncedDraftSave("start", onDraftChange));

    act(() => {
      result.current.scheduleDraftSave("A");
    });
    await advance(DRAFT_SAVE_DEBOUNCE_MS - 100); // t0+700

    act(() => {
      result.current.scheduleDraftSave("B");
    });
    // 旧计时本应在 t0+800 触发：已被取消，不得写。
    await advance(100);
    expect(onDraftChange).not.toHaveBeenCalled();

    // 新计时挂在 t0+1500：到点恰好写一次，写的是最新值 B。
    await advance(DRAFT_SAVE_DEBOUNCE_MS - 100);
    expect(onDraftChange).toHaveBeenCalledTimes(1);
    expect(onDraftChange).toHaveBeenCalledWith("B");
  });
});
