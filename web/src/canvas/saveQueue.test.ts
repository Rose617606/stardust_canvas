import { describe, expect, it, vi } from "vitest";
import { CanvasClient, CanvasSaveError } from "../api/canvasClient";
import {
  CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE,
  CanvasSaveTimeoutError,
  DEFAULT_CANVAS_SAVE_TIMEOUT_MS,
  PersistSaveQueue,
  isCanvasSaveConflictCode,
  type SaveCanvasFn,
} from "./saveQueue";
import type { CanvasFile, SaveOptions, SaveResult } from "../types/canvas";

function canvasFile(marker: number): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [{ id: `n${marker}`, type: "text", positions: { workflow: { x: marker, y: 0 } } }],
    edges: [],
  };
}

function okResult(): Promise<SaveResult> {
  return Promise.resolve({ ok: true });
}

function deletionOptions(removedNodeIds: string[]): SaveOptions {
  return {
    deletionIntent: { operationId: "op", version: 1, removedNodeIds, removedEdgeIds: [] },
  };
}

function flushMicrotasks(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

describe("PersistSaveQueue（队列语义）", () => {
  it("相同内容两次入队 → 第二次 noop 不落盘", async () => {
    const saveCanvas = vi.fn<SaveCanvasFn>(okResult);
    const queue = new PersistSaveQueue({ saveCanvas });

    await queue.enqueueAndWait(canvasFile(1), {});
    await queue.enqueueAndWait(canvasFile(1), {});

    expect(saveCanvas).toHaveBeenCalledTimes(1);
    expect(queue.getMetrics().skippedNoop).toBe(1);
  });

  it("内容相同但带 deletionIntent → 不算重复（删除必须落盘）", async () => {
    const saveCanvas = vi.fn<SaveCanvasFn>(okResult);
    const queue = new PersistSaveQueue({ saveCanvas });

    await queue.enqueueAndWait(canvasFile(1), {});
    await queue.enqueueAndWait(canvasFile(1), {}, deletionOptions(["n1"]));

    expect(saveCanvas).toHaveBeenCalledTimes(2);
  });

  it("in-flight 期间入队 → pendingLatest 合并，两版内容各自落盘一次", async () => {
    const saveCanvas = vi.fn<SaveCanvasFn>(okResult);
    const queue = new PersistSaveQueue({ saveCanvas });

    const first = queue.enqueueAndWait(canvasFile(1), {});
    const second = queue.enqueueAndWait(canvasFile(2), {});
    await Promise.all([first, second]);

    expect(saveCanvas).toHaveBeenCalledTimes(2);
    const firstArg = saveCanvas.mock.calls[0]?.[0] as CanvasFile | undefined;
    const secondArg = saveCanvas.mock.calls[1]?.[0] as CanvasFile | undefined;
    expect(firstArg?.nodes[0].id).toBe("n1");
    expect(secondArg?.nodes[0].id).toBe("n2");
  });

  it("pendingLatest 被更新的内容顶掉时计 superseded（排队侧）", async () => {
    const saveCanvas = vi.fn<SaveCanvasFn>(okResult);
    const queue = new PersistSaveQueue({ saveCanvas });

    const first = queue.enqueueAndWait(canvasFile(1), {});
    const second = queue.enqueueAndWait(canvasFile(2), {});
    const third = queue.enqueueAndWait(canvasFile(3), {});
    await Promise.all([first, second, third]);

    // n1 在飞，n2 被 n3 顶掉（不同 hash）→ 只落 n1 与 n3 两版
    expect(saveCanvas).toHaveBeenCalledTimes(2);
    expect(queue.getMetrics().superseded).toBe(1);
  });

  it("可重试失败（500）重试一次后成功；不可重试失败（400）直接 onError", async () => {
    const transient = vi
      .fn<() => Promise<SaveResult>>()
      .mockRejectedValueOnce(Object.assign(new Error("boom"), { status: 500 }))
      .mockResolvedValue({ ok: true });
    const queue = new PersistSaveQueue({ saveCanvas: transient });
    await queue.enqueueAndWait(canvasFile(1), {});
    expect(transient).toHaveBeenCalledTimes(2); // maxRetryAttempts = 1
    expect(queue.getMetrics().failedSaves).toBe(0);

    const onError = vi.fn();
    const permanent = vi
      .fn<() => Promise<SaveResult>>()
      .mockRejectedValue(Object.assign(new Error("bad request"), { status: 400 }));
    const queue2 = new PersistSaveQueue({ saveCanvas: permanent, onError });
    await expect(queue2.enqueueAndWait(canvasFile(2), {})).rejects.toBeInstanceOf(Error);
    expect(permanent).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(queue2.getMetrics().failedSaves).toBe(1);
  });

  it("★ 2026-10-15 用户拍：落盘成功调 onSuccess（失败不调；失败后的下一次成功补调）", async () => {
    const onError = vi.fn();
    const onSuccess = vi.fn();
    const flaky = vi
      .fn<() => Promise<SaveResult>>()
      .mockRejectedValueOnce(Object.assign(new Error("bad request"), { status: 400 }))
      .mockResolvedValue({ ok: true });
    const queue = new PersistSaveQueue({ saveCanvas: flaky, onError, onSuccess });

    await expect(queue.enqueueAndWait(canvasFile(1), {})).rejects.toBeInstanceOf(Error);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onSuccess).not.toHaveBeenCalled();

    await queue.enqueueAndWait(canvasFile(2), {});
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it("superseded 应答按失败处理：onError 收到带 revision 的错误", async () => {
    const onError = vi.fn();
    const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({
      ok: true,
      superseded: true,
      revision: 42,
    }));
    const queue = new PersistSaveQueue({ saveCanvas, onError });

    await expect(queue.enqueueAndWait(canvasFile(1), {})).rejects.toThrow(/superseded/);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(queue.getMetrics().superseded).toBe(1);
  });

  it("invalidateLastSaved 清掉去重基线后，相同内容重新落盘", async () => {
    const saveCanvas = vi.fn<SaveCanvasFn>(okResult);
    const queue = new PersistSaveQueue({ saveCanvas });

    await queue.enqueueAndWait(canvasFile(1), {});
    queue.invalidateLastSaved();
    await queue.enqueueAndWait(canvasFile(1), {});

    expect(saveCanvas).toHaveBeenCalledTimes(2);
  });

  it("flushPendingNow 在 in-flight 挂起时直发 pendingLatest", async () => {
    let releaseFirst: (value: SaveResult) => void = () => {};
    const firstGate = new Promise<SaveResult>((resolve) => {
      releaseFirst = resolve;
    });
    const saveCanvas = vi
      .fn<() => Promise<SaveResult>>()
      .mockImplementationOnce(() => firstGate)
      .mockResolvedValue({ ok: true });
    const queue = new PersistSaveQueue({ saveCanvas });

    const firstWait = queue.enqueueAndWait(canvasFile(1), {});
    const secondWait = queue.enqueueAndWait(canvasFile(2), {});
    await flushMicrotasks();

    const flushed = queue.flushPendingNow();
    expect(flushed?.nodes[0].id).toBe("n2");
    expect(saveCanvas).toHaveBeenCalledTimes(2);

    releaseFirst({ ok: true });
    await Promise.all([firstWait, secondWait]);
  });
});

// ══ 回归：flushAsync 不许纯微任务自旋（2026-10-08 集成 T-11 真浏览器抓到）══


describe("flushAsync 的事件驱动契约（防饿死回归）", () => {
  it("saveCanvas 经宏任务才 settle 时，flushAsync 仍能返回（纯微任务自旋会冻死浏览器）", async () => {
    // 真 fetch 的响应回调是**宏任务**。若 flushAsync 实现为
    // `while (...) await Promise.resolve()` 微任务自旋：宏任务队列被饿死 →
    // resolve 永不执行 → 本用例超时红（vitest 默认 5s）。
    const saveCanvas = vi.fn(
      () =>
        new Promise<{ ok: true }>((resolve) => {
          setTimeout(() => resolve({ ok: true }), 5); // 宏任务才 settle
        }),
    );
    const queue = new PersistSaveQueue({ saveCanvas: saveCanvas as never });

    queue.enqueue(canvasFile(1), {});
    await queue.flushAsync(); // 卡死即红

    expect(saveCanvas).toHaveBeenCalledTimes(1);
  });

  it("落盘失败时 flushAsync 拒绝（refreshIfChanged 靠它决定不套用）", async () => {
    const boom = new Error("save boom");
    const saveCanvas = vi.fn(
      () =>
        new Promise((_resolve, reject) => {
          setTimeout(() => reject(boom), 5);
        }),
    );
    const queue = new PersistSaveQueue({
      saveCanvas: saveCanvas as never,
      maxRetryAttempts: 0,
    });

    queue.enqueue(canvasFile(1), {});
    await expect(queue.flushAsync()).rejects.toThrow("save boom");
  });
});

// ══ 件四（2026-10-15）：零超时 ⇒ 一条「连上但永不回」的请求静默吞掉后续编辑 ══
//
// 修前：这条链一根超时都没有（全前端 AbortSignal.timeout 零命中），saveCanvas 又不带
// signal ⇒ never-resolving 的请求把 inFlight 永久占住：后续编辑全被并进待发、永不发出，
// onError 永不触发（屏幕无失败态），waitForSeq 忙轮询空转 ⇒ 未落盘编辑静默丢失。
// 判据三条（交办单）：① 会超时（不是永远挂着）② 有用户看得见的失败态（onError ⇒
// useCanvasDocument 的 saveError ⇒ CanvasView 的「画布保存失败：…」横幅
// `data-testid="canvas-save-error"`）③ 后续编辑不被静默吞掉。

/** never-resolving 的保存（模拟"连上了但永不响应"的网络半开）。 */
function neverResolvingSave(): SaveCanvasFn {
  return () => new Promise<SaveResult>(() => {});
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function until(cond: () => boolean, timeoutMs = 2000): Promise<void> {
  const started = Date.now();
  while (!cond()) {
    if (Date.now() - started > timeoutMs) throw new Error("until: 条件超时未达成");
    await delay(5);
  }
}

describe("件四：保存超时（never-resolving 不许静默）", () => {
  // 测试用的短超时（真值 30s 见下一条用例——值本身对齐画布保存那一发，不允许在这条链上拍脑袋）。
  const TIMEOUT_MS = 40;

  it("超时值＝画布保存那一发的档：缺省 30 秒", () => {
    // saveCanvas → this.post(API_PATHS.canvas, …) 不传 timeoutMs ⇒ 落
    // DEFAULT_READ_TIMEOUT_MS = 3e4（逐字）。改动这个数要先回源。
    expect(DEFAULT_CANVAS_SAVE_TIMEOUT_MS).toBe(30_000);
  });

  it("① 会超时（不是永远挂着）：never-resolving ⇒ 补发一次后报 CanvasSaveTimeoutError", async () => {
    const never = vi.fn<SaveCanvasFn>(neverResolvingSave());
    const onError = vi.fn();
    const queue = new PersistSaveQueue({ saveCanvas: never, onError, saveTimeoutMs: TIMEOUT_MS });

    const started = Date.now();
    await expect(queue.enqueueAndWait(canvasFile(1), {})).rejects.toBeInstanceOf(
      CanvasSaveTimeoutError,
    );
    expect(Date.now() - started).toBeGreaterThanOrEqual(TIMEOUT_MS); // 真到超时点才结算
    // 超时按可重试判据收（无 status ⇒ isRetryableCanvasSaveError 收）⇒ 首发＋补发共两发。
    expect(never).toHaveBeenCalledTimes(2);
    expect(onError).toHaveBeenCalledTimes(1); // 补发也超时 ⇒ 报一次（不是零次）
    const reported = onError.mock.calls[0][0] as CanvasSaveTimeoutError;
    expect(reported).toBeInstanceOf(CanvasSaveTimeoutError);
    expect(reported.timeoutMs).toBe(TIMEOUT_MS);
    expect(reported.message).toContain("timed out"); // 人话：看得懂"回音没来"
  });

  it("①′ 端到端：真 CanvasClient ＋ never-resolving fetch ⇒ 同样超时、同样上报", async () => {
    const neverFetch = (() => new Promise<Response>(() => {})) as unknown as typeof fetch;
    const client = new CanvasClient({ baseUrl: "http://127.0.0.1:1", fetchImpl: neverFetch });
    const onError = vi.fn();
    const queue = new PersistSaveQueue({
      saveCanvas: (file, options) => client.saveCanvas(file, options),
      onError,
      saveTimeoutMs: TIMEOUT_MS,
    });

    await expect(queue.enqueueAndWait(canvasFile(1), {})).rejects.toBeInstanceOf(
      CanvasSaveTimeoutError,
    );
    expect(onError).toHaveBeenCalledTimes(1);
  });

  it("② 补发成功 ⇒ 不谎报（onError 一次都不打；这是有意偏离，见 start() 注释）", async () => {
    const saveCanvas = vi
      .fn<SaveCanvasFn>()
      .mockImplementationOnce(neverResolvingSave())
      .mockResolvedValue({ ok: true });
    const onError = vi.fn();
    const queue = new PersistSaveQueue({ saveCanvas, onError, saveTimeoutMs: TIMEOUT_MS });

    await queue.enqueueAndWait(canvasFile(1), {}); // 首发超时 → 补发成功 → 等待者放行

    expect(saveCanvas).toHaveBeenCalledTimes(2);
    expect(onError).not.toHaveBeenCalled();
    expect(queue.getMetrics().failedSaves).toBe(0);
  });

  it("③ 后续编辑不被静默吞掉：超时后队列前进，新编辑照发；补发在飞时不许并发第三发", async () => {
    const never = vi.fn<SaveCanvasFn>(neverResolvingSave());
    const queue = new PersistSaveQueue({ saveCanvas: never, saveTimeoutMs: TIMEOUT_MS });

    void queue.enqueueAndWait(canvasFile(1), {}).catch(() => {});
    await until(() => never.mock.calls.length === 2); // 首发超时 ⇒ 补发（第 2 发）在飞
    expect(never).toHaveBeenCalledTimes(2);

    const second = queue.enqueueAndWait(canvasFile(2), {});
    second.catch(() => {});
    await delay(TIMEOUT_MS / 2);
    // ★ 单飞不变式：补发还在飞，新编辑只进待发——不许并发第三发。
    expect(never).toHaveBeenCalledTimes(2);

    // 补发也超时 ⇒ finally 里把待发的 n2 发出去（**这就是"不被吞"**）。
    await until(() =>
      never.mock.calls.some((call) => (call[0] as CanvasFile).nodes[0].id === "n2"),
    );
    await expect(second).rejects.toBeInstanceOf(CanvasSaveTimeoutError);
  });

  it("③′ 在飞者失败但更新的编辑在等 ⇒ 让给新快照（n2 落盘成功）、旧失败不谎报", async () => {
    const boom = Object.assign(new Error("boom"), { status: 400 }); // 不可重试
    const saveCanvas = vi
      .fn<SaveCanvasFn>()
      .mockRejectedValueOnce(boom)
      .mockResolvedValue({ ok: true });
    const onError = vi.fn();
    const queue = new PersistSaveQueue({ saveCanvas, onError, saveTimeoutMs: TIMEOUT_MS });

    const first = queue.enqueueAndWait(canvasFile(1), {});
    const second = queue.enqueueAndWait(canvasFile(2), {});
    // n1 那一发 400 没落盘，但它的内容已被 n2 覆盖；n2 落盘成功 ⇒ 两个等待者都放行
    // （`waitForSeq`：更晚的序号成功 ⇒ 更早的目标也算越过——同一语义）。
    await expect(first).resolves.toBeUndefined();
    await expect(second).resolves.toBeUndefined();
    // 一张假红条都不留：那份没落盘的内容**已被下一份包含**，报它只是吓用户。
    expect(onError).not.toHaveBeenCalled();
    expect(saveCanvas).toHaveBeenCalledTimes(2);
  });
});

// ══ P0-09：破坏性拒绝必须原码上屏、不重试（队列也不许自动续写）══

describe("P0-09：破坏性保存拒绝（原码上屏、不重试）", () => {
  it("CANVAS_DESTRUCTIVE_SAVE_REJECTED ⇒ onError 拿原错误、只发一发、待发被封存", async () => {
    let rejectFirst: (error: unknown) => void = () => {};
    const gate = new Promise<SaveResult>((_resolve, reject) => {
      rejectFirst = reject;
    });
    const destructive = new CanvasSaveError(
      409,
      CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE,
      "base version is stale",
    );
    const saveCanvas = vi
      .fn<SaveCanvasFn>()
      .mockImplementationOnce(() => gate)
      .mockResolvedValue({ ok: true });
    const onError = vi.fn();
    const queue = new PersistSaveQueue({ saveCanvas, onError });

    const first = queue.enqueueAndWait(canvasFile(1), {});
    const second = queue.enqueueAndWait(canvasFile(2), {});
    void first.catch(() => {});
    void second.catch(() => {});

    rejectFirst(destructive);
    await flushMicrotasks();

    // 不重试：第二份内容作为待发保留，没有被自动发出去。
    expect(saveCanvas).toHaveBeenCalledTimes(1);
    // 原码上屏：onError 收到的就是原错误对象，code/status 不被包装或替换。
    expect(onError).toHaveBeenCalledTimes(1);
    const reported = onError.mock.calls[0][0] as CanvasSaveError;
    expect(reported).toBe(destructive);
    // 断言用独立契约字面量：常量值若被改，构造与实现会一起漂，只有这里会红。
    expect(reported.code).toBe("CANVAS_DESTRUCTIVE_SAVE_REJECTED");
    expect(reported.status).toBe(409);
    // 破坏性码属于冲突族 ⇒ 队列封存，"不干净"留给上层判未保存改动。
    expect(isCanvasSaveConflictCode("CANVAS_DESTRUCTIVE_SAVE_REJECTED")).toBe(true);
    expect(queue.isBlocked()).toBe(true);
    expect(queue.isIdleAndClean()).toBe(false);

    // 清理：走明确出口，让待发那一份按最新内容发一次。
    queue.resumeAfterConflict();
    await second;
    expect(saveCanvas).toHaveBeenCalledTimes(2);
  });
});

describe("PersistSaveQueue：在飞位守卫（K3）", () => {
  it("破坏性保存进行中再次触发 ⇒ 只排队不并发；第一发结算后才按序发第二发", async () => {
    const releases: Array<(result: SaveResult) => void> = [];
    const sentNodeIds: string[] = [];
    const saveCanvas = vi.fn<SaveCanvasFn>((file) => {
      sentNodeIds.push(file.nodes[0].id);
      return new Promise<SaveResult>((resolve) => {
        releases.push(resolve);
      });
    });
    const queue = new PersistSaveQueue({ saveCanvas });

    const first = queue.enqueueAndWait(canvasFile(1), {}, deletionOptions(["n1"]));
    const second = queue.enqueueAndWait(canvasFile(2), {}, deletionOptions(["n2"]));
    await flushMicrotasks();

    // 第一发仍在飞：第二发只能排队，可见调用序列只有 n1。
    expect(sentNodeIds).toEqual(["n1"]);
    expect(saveCanvas).toHaveBeenCalledTimes(1);
    expect(queue.getMetrics().inFlight).toBe(1);

    releases[0]?.({ ok: true });
    await flushMicrotasks();
    // 第一发结算后队列才前进：顺序仍是 n1 → n2，且没有并发交叠。
    expect(sentNodeIds).toEqual(["n1", "n2"]);
    expect(saveCanvas).toHaveBeenCalledTimes(2);
    expect(queue.getMetrics().inFlight).toBe(1);

    releases[1]?.({ ok: true });
    await Promise.all([first, second]);
    expect(queue.getMetrics().inFlight).toBe(0);
  });
});
