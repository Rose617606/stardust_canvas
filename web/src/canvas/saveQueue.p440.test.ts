/** P-440「冲突封存」的队列牙：收到保存冲突后，队列不许再把待发快照自动发出去。
 *
 * 现场：一次 409 之后，页面后续的自动保存仍然连发 201，但每一发都是落后于服务端的
 * 整份文档 ⇒ 服务端新增的节点/绑定被静默覆盖。队列原逻辑是「失败结算后立刻发下一份
 * pending」——它把「这一发被拒」和「可以继续写」混为一谈。本件把冲突后的队列钉成
 * **封存**：待发保留、不自动发车；只有明确出口（服务端版整份套上）才 resume。
 */

import { describe, expect, it, vi } from "vitest";
import { CanvasSaveError } from "../api/canvasClient";
import {
  PersistSaveQueue,
  type SaveCanvasFn,
} from "./saveQueue";
import type { CanvasFile, SaveResult } from "../types/canvas";

function canvasFile(marker: number): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [{ id: `n${marker}`, type: "text", positions: { workflow: { x: marker, y: 0 } } }],
    edges: [],
  };
}

function conflictError(): CanvasSaveError {
  return new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "base version is stale");
}

function deferred<T>(): {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (error: unknown) => void;
} {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((settle, fail) => {
    resolve = settle;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function flushMicrotasks(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** 一份在飞、一份待发；把在飞那发拒成 409 后的共同现场。 */
function queueBlockedByConflict(): {
  queue: PersistSaveQueue;
  saveCanvas: ReturnType<typeof vi.fn<SaveCanvasFn>>;
  onError: ReturnType<typeof vi.fn>;
  second: Promise<void>;
  rejectFirst: () => void;
} {
  const gate = deferred<SaveResult>();
  const saveCanvas = vi
    .fn<SaveCanvasFn>()
    .mockImplementationOnce(() => gate.promise)
    .mockResolvedValue({ ok: true });
  const onError = vi.fn();
  const queue = new PersistSaveQueue({ saveCanvas, onError });
  const first = queue.enqueueAndWait(canvasFile(1), {});
  const second = queue.enqueueAndWait(canvasFile(2), {});
  // 当前实现里"后一发成功"会让第一发 resolve；测试只关心出网次数与 onError，
  // 第一发本身的结算两种实现都可能，挂个 catch 防未处理拒绝。
  void first.catch(() => {});
  return {
    queue,
    saveCanvas,
    onError,
    second,
    rejectFirst: () => gate.reject(conflictError()),
  };
}

describe("★ P-440 冲突封存（队列）", () => {
  it("冲突失败后不再自动发待发快照：待发保留、错误上报、队列不算干净", async () => {
    const { queue, saveCanvas, onError, second, rejectFirst } =
      queueBlockedByConflict();

    rejectFirst();
    await flushMicrotasks();

    // 牙①：待发那一份没被自动发出去（现场就是这里连发六发 201）。
    expect(saveCanvas).toHaveBeenCalledTimes(1);
    // 牙②：冲突必须让人看见（上层横幅靠它）。
    expect(onError).toHaveBeenCalledTimes(1);
    // 牙③：封存态＋未落盘的待发 ⇒ "不干净"（上层据此判"有未保存改动"）。
    expect(queue.isBlocked()).toBe(true);
    expect(queue.isIdleAndClean()).toBe(false);
    // 牙④：封存期间的两条旁路也不许把旧文档送出去——
    //      `flushAsync` 是跑组闸的"已落盘"判据（必须失败），`flushPendingNow`
    //      是关页前的卸载冲刷（必须闭嘴）。
    await expect(queue.flushAsync()).rejects.toBeInstanceOf(CanvasSaveError);
    expect(queue.flushPendingNow()).toBeNull();

    // 清理：走明确出口，让待发那一份按最新内容发一次。
    queue.resumeAfterConflict();
    await second;
    expect(saveCanvas).toHaveBeenCalledTimes(2);
  });

  it("明确出口 resumeAfterConflict 只发最新待发的那一份，发完解除封存", async () => {
    const { queue, saveCanvas, second, rejectFirst } = queueBlockedByConflict();

    rejectFirst();
    await flushMicrotasks();
    expect(saveCanvas).toHaveBeenCalledTimes(1);

    queue.resumeAfterConflict();
    await second;

    expect(saveCanvas).toHaveBeenCalledTimes(2);
    const resumed = saveCanvas.mock.calls[1]?.[0] as CanvasFile | undefined;
    expect(resumed?.nodes[0].id).toBe("n2");
    expect(queue.isBlocked()).toBe(false);
    expect(queue.isIdleAndClean()).toBe(true);
  });

  it("discardPending 出口：旧待发作废（不补发），解除封存后新编辑照常落盘", async () => {
    const { queue, saveCanvas, second, rejectFirst } = queueBlockedByConflict();

    rejectFirst();
    await flushMicrotasks();
    expect(saveCanvas).toHaveBeenCalledTimes(1);
    expect(queue.isBlocked()).toBe(true);

    queue.resumeAfterConflict({ discardPending: true });

    expect(queue.isBlocked()).toBe(false);
    expect(queue.getMetrics().pending).toBe(0);
    expect(queue.flushPendingNow()).toBeNull();
    // 被作废的待发不会再出网（它的等待者按"没落盘"结账；上层是 fire-and-forget）。
    void second.catch(() => {});
    await flushMicrotasks();
    expect(saveCanvas).toHaveBeenCalledTimes(1);

    // 新编辑重新发车。
    await queue.enqueueAndWait(canvasFile(3), {});
    expect(saveCanvas).toHaveBeenCalledTimes(2);
    expect((saveCanvas.mock.calls[1]?.[0] as CanvasFile | undefined)?.nodes[0].id).toBe("n3");
  });
});
