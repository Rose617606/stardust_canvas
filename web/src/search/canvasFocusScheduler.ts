/** 画布焦点调度：等目标节点量好尺寸之后，再让调用方动视口。
 *
 * 为什么不能立刻动：节点的 `measured` 尺寸还没回来时，`fitView` 会拿 0×0 包围盒
 * 算出一个荒唐的缩放。调度器按固定间隔轮询 `isMeasured`，最多探测
 * `maxMeasurementRetries` 次；始终量不出来就放弃——视口不动好过跳错。
 *
 * 并发语义由 token 承担：每次 `request` 先换一个 token，所有在飞回调开头校验
 * 自己是不是当前那一发，不是就直接退出。少这一层，连点两条搜索结果会有两发
 * 焦点操作抢同一个视口。
 */

import {
  CANVAS_FOCUS_MAX_MEASURE_RETRIES,
  CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS,
} from "./searchConstants";

export interface CanvasFocusRequest {
  /** 要聚焦的节点。 */
  nodeIds: string[];
  /** 起跑前的等待毫秒数：调用方需要先展开群组/等重排时由它给出延迟。 */
  delayMs: number;
}

export interface CanvasFocusSchedulerOptions {
  /** 这些节点的尺寸量好了没。 */
  isMeasured(nodeIds: string[]): boolean;
  /** 尺寸就绪后真正执行聚焦。 */
  fit(request: CanvasFocusRequest): void;
  /** 定时器实现（可注入；默认 `setTimeout`）。 */
  schedule?: (callback: () => void, delayMs: number) => ReturnType<typeof setTimeout>;
  /** 对应 `schedule` 的撤销函数（默认 `clearTimeout`）。 */
  cancel?: (handle: ReturnType<typeof setTimeout>) => void;
  /** 轮询间隔。 */
  retryIntervalMs?: number;
  /** 量尺寸的最多探测次数（首次探测之外的重试数）。 */
  maxMeasurementRetries?: number;
}

export interface CanvasFocusScheduler {
  /** 安排一次聚焦；会作废此前尚未开始的请求。 */
  request(request: CanvasFocusRequest): void;
  /** 撤销当前请求。 */
  cancel(): void;
  /** 撤销当前请求并让实例不再有意义（卸载路径复用 `cancel`）。 */
  dispose(): void;
}

export function createCanvasFocusScheduler(
  options: CanvasFocusSchedulerOptions,
): CanvasFocusScheduler {
  const {
    isMeasured,
    fit,
    schedule = setTimeout,
    retryIntervalMs = CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS,
    maxMeasurementRetries = CANVAS_FOCUS_MAX_MEASURE_RETRIES,
  } = options;
  const cancel = options.cancel === undefined ? clearTimeout : options.cancel;

  let focusRequestSeq = 0;
  let pendingTimer: ReturnType<typeof setTimeout> | undefined;

  const discardPendingTimer = (): void => {
    if (pendingTimer !== undefined) cancel(pendingTimer);
    pendingTimer = undefined;
  };

  const invalidateRequests = (): void => {
    focusRequestSeq += 1;
    discardPendingTimer();
  };

  return {
    request(request: CanvasFocusRequest): void {
      focusRequestSeq += 1;
      const token = focusRequestSeq;
      discardPendingTimer();

      const pollUntilMeasured = (retriesLeft: number): void => {
        if (token !== focusRequestSeq) return;
        if (isMeasured(request.nodeIds)) {
          pendingTimer = undefined;
          fit(request);
          return;
        }
        // 量不出来就一直不 fit：宁可视口不动，也不拿 0×0 包围盒去算缩放。
        if (retriesLeft <= 0) return;
        pendingTimer = schedule(
          () => pollUntilMeasured(retriesLeft - 1),
          retryIntervalMs,
        );
      };

      pendingTimer = schedule(
        () => pollUntilMeasured(maxMeasurementRetries),
        request.delayMs,
      );
    },
    cancel: invalidateRequests,
    dispose: invalidateRequests,
  };
}
