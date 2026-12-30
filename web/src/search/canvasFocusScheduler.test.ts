import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createCanvasFocusScheduler } from "./canvasFocusScheduler";
import {
  CANVAS_FOCUS_MAX_MEASURE_RETRIES,
  CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS,
} from "./searchConstants";

// 用真 setTimeout 走一遍（假时钟只是把它快进），测的是调度器**用没用**默认值
// 与 token 那两处判据，不是重新实现一遍。
describe("createCanvasFocusScheduler", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("尺寸还没量好时先不 fit，量好之后才 fit（按 retryInterval 轮询）", () => {
    const fit = vi.fn();
    let measured = false;
    const scheduler = createCanvasFocusScheduler({
      isMeasured: () => measured,
      fit,
    });

    scheduler.request({ nodeIds: ["n-1"], delayMs: 0 });
    vi.advanceTimersByTime(0);
    expect(fit).not.toHaveBeenCalled();

    vi.advanceTimersByTime(CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS);
    expect(fit).not.toHaveBeenCalled();

    measured = true;
    vi.advanceTimersByTime(CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS);
    expect(fit).toHaveBeenCalledTimes(1);
    expect(fit).toHaveBeenCalledWith({ nodeIds: ["n-1"], delayMs: 0 });
  });

  it("一直量不出来就**一直不动视口**（最多探 10 次，之后放弃）", () => {
    const fit = vi.fn();
    const isMeasured = vi.fn(() => false);
    const scheduler = createCanvasFocusScheduler({ isMeasured, fit });

    scheduler.request({ nodeIds: ["n-1"], delayMs: 0 });
    vi.advanceTimersByTime(CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS * (CANVAS_FOCUS_MAX_MEASURE_RETRIES + 5));

    expect(fit).not.toHaveBeenCalled();
    // 首次 + maxMeasurementRetries 次重试 = 11 次探测
    expect(isMeasured).toHaveBeenCalledTimes(CANVAS_FOCUS_MAX_MEASURE_RETRIES + 1);
  });

  it("量好第一帧就 fit 的路径受 delayMs 控制（如 300ms 档）", () => {
    const fit = vi.fn();
    const scheduler = createCanvasFocusScheduler({ isMeasured: () => true, fit });

    scheduler.request({ nodeIds: ["n-1"], delayMs: 300 });
    vi.advanceTimersByTime(299);
    expect(fit).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(fit).toHaveBeenCalledTimes(1);
  });

  it("后一发请求作废前一发（token）：连点两条结果只有一次 fit，且是后点的那条", () => {
    const fit = vi.fn();
    const scheduler = createCanvasFocusScheduler({ isMeasured: () => true, fit });

    scheduler.request({ nodeIds: ["n-1"], delayMs: 120 });
    scheduler.request({ nodeIds: ["n-2"], delayMs: 120 });
    vi.advanceTimersByTime(120);

    expect(fit).toHaveBeenCalledTimes(1);
    expect(fit).toHaveBeenCalledWith({ nodeIds: ["n-2"], delayMs: 120 });
  });

  it("cancel/dispose 撤掉在飞的请求（卸载路径会走到）", () => {
    const fit = vi.fn();
    const scheduler = createCanvasFocusScheduler({ isMeasured: () => true, fit });

    scheduler.request({ nodeIds: ["n-1"], delayMs: 0 });
    scheduler.dispose();
    vi.advanceTimersByTime(1000);

    expect(fit).not.toHaveBeenCalled();
  });
});

describe("createCanvasFocusScheduler · 迟到回调的 token 判别（K3）", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("被后发请求作废的迟到回调不 fit，也不会让当前请求执行第二次", () => {
    const fit = vi.fn();
    // 故意让取消失效，把「已经排上队但迟到」的回调真送到 token 判别面前；
    // 默认 clearTimeout 会在第二发 request 时把它撤掉，反而测不到这条分支。
    const scheduler = createCanvasFocusScheduler({
      isMeasured: () => true,
      fit,
      cancel: () => {},
    });

    scheduler.request({ nodeIds: ["n-old"], delayMs: 50 });
    scheduler.request({ nodeIds: ["n-new"], delayMs: 50 });
    vi.advanceTimersByTime(50);

    expect(fit).toHaveBeenCalledTimes(1);
    expect(fit).toHaveBeenCalledWith({ nodeIds: ["n-new"], delayMs: 50 });
  });
});
