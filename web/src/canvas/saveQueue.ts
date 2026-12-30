/** 画布落盘队列：内容去重、单飞合并、有限重试、超时与冲突封存。
 *
 * 它位于防抖保存之下：防抖负责"别每敲一个字就发一次"，队列负责"同一时刻只让一发
 * 在飞，期间的新版本只保留最新一份"。三层写放大保护：
 * - 内容哈希去重：同一份内容不重复落盘（带删除举证的保存例外——它必须落盘）；
 * - 单飞 + 待发合并：在飞期间入队只留最新快照，旧待发被顶掉时计 superseded；
 * - 可重试失败补发一次（`maxRetryAttempts`），终局失败才上报。
 *
 * 超时是单飞不变式的一部分：没有超时，一条「连上了但永不回」的请求会永久占住
 * 在飞位——后续编辑全被并进待发、永不发出，且不会有任何失败态，未落盘的编辑
 * 就这样静默丢失。所以每一发都套一档超时。
 *
 * 冲突封存：保存被服务端以业务冲突码拒绝时，队列停止自动发车。待发快照保留，
 * 但只有明确出口（服务端权威版整份套上后调用 `resumeAfterConflict`）才恢复。
 * 否则失败结算会立刻把落后的整份文档继续写回服务端，覆盖服务端的新增内容。
 *
 * 已知限制：超时不 abort 底层请求（`SaveOptions` 没有 signal 位）——被放弃的那发
 * 会在后台吊着；队列已前进，用户也已看到失败，这是当前契约下能做到的边界。
 */

import type { CanvasFile, SaveOptions, SaveResult } from "../types/canvas";

export type SaveCanvasFn = (file: CanvasFile, options?: SaveOptions) => Promise<SaveResult>;

export interface PersistSaveQueueOptions {
  saveCanvas: SaveCanvasFn;
  onError?: (error: Error) => void;
  /**
   * 一发**真落盘成功**（superseded 与 noop 不算）之后回调一次。
   *
   * Why 有它：失败横幅的消费方需要一个"已恢复"信号，让红条在下一次保存成功时
   * 自动摘掉，不必等用户手动关闭。
   */
  onSuccess?: () => void;
  now?: () => number;
  /** 可重试失败最多补发几次。缺省 1。 */
  maxRetryAttempts?: number;
  /** 每一发保存的超时毫秒数；缺省 `DEFAULT_CANVAS_SAVE_TIMEOUT_MS`。 */
  saveTimeoutMs?: number;
}

interface QueueSnapshot {
  file: CanvasFile;
  contentHash: string;
  /** 去重键：普通保存等于内容哈希；带删除举证时把举证内容并入，
   * 保证同一内容的不同删除操作不会互相满足。 */
  hash: string;
  seq: number;
  requestedAt: number;
  retryAttempt: number;
  saveOptions?: SaveOptions;
  /** 节点/边计数与调用方补充信息（诊断用，本模块不消费）。 */
  detail: Record<string, unknown>;
}

/** `flushAsync` 的等待者：由结算路径事件驱动唤醒，不轮询。 */
interface FlushWaiter {
  target: number;
  resolve: () => void;
  reject: (error: Error) => void;
}

/** 一发保存的结算标记：then/catch 写入，finally 统一分派。 */
class SaveOutcome {
  failed = false;
  superseded = false;
  retryable = false;
  conflict = false;
  error: Error | null = null;
}

/** 计数器字段（只走「加一」语义）；名单按序冻结，与仪表字段合起来就是 metrics 全集。 */
const COUNTER_METRIC_KEYS = [
  "enqueued",
  "actualSaves",
  "superseded",
  "skippedNoop",
  "failedSaves",
] as const;

/** 仪表字段（直接赋值，不是加一语义）。 */
const GAUGE_METRIC_KEYS = ["maxDepth", "inFlight", "pending"] as const;

/** 全部 metrics 字段：这张元组是字段名单的唯一来源。 */
const PERSIST_QUEUE_METRIC_KEYS = [
  ...COUNTER_METRIC_KEYS,
  ...GAUGE_METRIC_KEYS,
] as const;

type CounterMetric = (typeof COUNTER_METRIC_KEYS)[number];
type GaugeMetric = (typeof GAUGE_METRIC_KEYS)[number];
type PersistQueueMetricKey = (typeof PERSIST_QUEUE_METRIC_KEYS)[number];

/** metrics 契约：接口键与元组一一对应（编译期由 `Record` 约束）。 */
export interface PersistQueueMetrics extends Record<PersistQueueMetricKey, number> {}

/** 全零初值：由字段名单生成，避免两处各写一份键名。 */
function createZeroMetrics(): PersistQueueMetrics {
  const zeroMetrics = {} as Record<PersistQueueMetricKey, number>;
  for (const key of PERSIST_QUEUE_METRIC_KEYS) {
    zeroMetrics[key] = 0;
  }
  return zeroMetrics;
}

/** 服务端拒绝保存时使用的两个业务冲突码。
 *
 * 它们表示"页面这份文档与盘上那份已经分叉"，与网络瞬时故障是两类事。横幅提示与
 * 冲突分档必须认同一份来源——两处各写一遍字符串迟早漂移，所以常量只放在这里。 */
export const CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE = "CANVAS_DESTRUCTIVE_SAVE_REJECTED";
export const CANVAS_STALE_VERSION_REJECTED_CODE = "CANVAS_STALE_VERSION_REJECTED";

/** 这个业务码属不属于"保存被拒（页面与盘上分叉）"那一族。 */
export function isCanvasSaveConflictCode(code: string | undefined): boolean {
  return (
    code === CANVAS_DESTRUCTIVE_SAVE_REJECTED_CODE ||
    code === CANVAS_STALE_VERSION_REJECTED_CODE
  );
}

/** 值得重试的显式状态码；5xx 另按区间判定。 */
const RETRYABLE_STATUS_CODES: ReadonlySet<number> = new Set([408, 425, 429]);
const RETRYABLE_SERVER_ERROR_FLOOR = 500;

/** 状态码可用（有限且非 0）才参与判定。 */
function hasUsableHttpStatus(value: unknown): value is number {
  const numeric = typeof value === "number";
  if (!numeric) return false;
  const finite = Number.isFinite(value);
  return finite && value !== 0;
}

/** 服务端回执是否表示"被更晚的写者取代"。 */
function wasSuperseded(result: SaveResult | null | undefined): boolean {
  if (result === null || result === undefined) return false;
  return Boolean(result.superseded);
}

/** 未知抛错统一成 Error：保留原对象，非 Error 才包一层。 */
function asError(error: unknown): Error {
  if (error instanceof Error) return error;
  return new Error(String(error));
}

/** 组装 superseded 应答的错误文案。 */
function buildSupersededError(revision: number | undefined): Error {
  const revisionLabel = revision ?? UNKNOWN_REVISION;
  return new Error(`${SUPERSEDED_SAVE_MESSAGE_PREFIX} ${revisionLabel}`);
}

/** 数组长度；缺席（undefined/null）按 0。 */
function countItems(items: readonly unknown[] | null | undefined): number {
  return items == null ? 0 : items.length;
}

/** 入队快照的诊断信息：节点/边计数、模式与调用方补充字段。 */
function buildSnapshotDetail(
  file: CanvasFile,
  detail: Record<string, unknown> | undefined,
): Record<string, unknown> {
  const { mode } = file;
  return {
    nodes: countItems(file.nodes),
    edges: countItems(file.edges),
    mode,
    ...detail,
  };
}

/** 只有网络层/服务端瞬时故障值得重试。
 *
 * 拿不到可用状态码时按可重试处理（超时、断网、fetch 直接抛错都走这一支）；
 * 显式列出的瞬时码与 5xx 可重试，其余 4xx 是确定性拒绝，重试没有意义。 */
export function isRetryableCanvasSaveError(error: unknown): boolean {
  const isObjectLike = error !== null && typeof error === "object";
  if (!isObjectLike) return true;
  const status = (error as { status?: unknown }).status;
  if (!hasUsableHttpStatus(status)) return true;
  return RETRYABLE_STATUS_CODES.has(status) || status >= RETRYABLE_SERVER_ERROR_FLOOR;
}

/** 每一次画布保存的超时（毫秒）。
 *
 * 30 秒的 Why：画布保存是文档写，正常响应在亚秒级；30 秒给慢盘和大文档留余量，
 * 又不会让一条半开连接把单飞位占住太久。改这个值要同时考虑"用户多久能看到
 * 失败态"与"慢请求的容错窗口"，不能拍脑袋调。 */
export const DEFAULT_CANVAS_SAVE_TIMEOUT_MS = 30_000;

/** 冲突封存期间遇到无错误对象可交时的兜底文案（正常路径总能拿到冲突错误）。 */
const CANVAS_SAVE_BLOCKED_MESSAGE = "Canvas save is blocked after a conflict";

/** 队列空闲且没有可归因失败时的兜底文案。 */
const CANVAS_SAVE_FAILED_MESSAGE = "Canvas save failed";

/** superseded 应答的错误文案前缀与 revision 缺失占位。 */
const SUPERSEDED_SAVE_MESSAGE_PREFIX = "Canvas snapshot was superseded by writer revision";
const UNKNOWN_REVISION = "unknown";

/** 新快照的初始重试次数与可重试失败的缺省补发次数。 */
const INITIAL_RETRY_ATTEMPT = 0;
const DEFAULT_MAX_RETRY_ATTEMPTS = 1;

/** 保存发出后到期没有回音。
 *
 * 不带 `status` ⇒ `isRetryableCanvasSaveError` 判为可重试——超时最常见的原因是
 * 一条已经失效的连接，换一条往往就好。因此首发超时会自动补发一次，补发再超时才
 * 上报。带 `timeoutMs` 便于排障；`name` 独立，方便上层区分。 */
export class CanvasSaveTimeoutError extends Error {
  readonly timeoutMs: number;

  constructor(timeoutMs: number) {
    super(`Canvas save timed out after ${timeoutMs}ms (no response from the gateway)`);
    this.name = "CanvasSaveTimeoutError";
    this.timeoutMs = timeoutMs;
  }
}

/** 内容哈希。落盘文件的键序固定，JSON.stringify 足以做确定性去重。 */
function stableCanvasHash(file: CanvasFile): string {
  return JSON.stringify(file);
}

/** 把删除举证并入去重键：先去重再排序，保证同一组 id 的不同书写顺序得到同一键。 */
function deletionIntentHash(
  contentHash: string,
  deletionIntent: NonNullable<SaveOptions["deletionIntent"]>,
): string {
  const removedNodeIds = [...new Set(deletionIntent.removedNodeIds)].sort().join(",");
  const removedEdgeIds = [...new Set(deletionIntent.removedEdgeIds ?? [])].sort().join(",");
  return `${contentHash}:delete:${removedNodeIds}:${removedEdgeIds}:${deletionIntent.highBlastConfirmed === true}`;
}

export class PersistSaveQueue {
  private readonly saveCanvas: SaveCanvasFn;
  private readonly onError?: (error: Error) => void;
  private readonly onSuccess?: () => void;
  private readonly now: () => number;
  private readonly maxRetryAttempts: number;
  private readonly saveTimeoutMs: number;

  /** 当前在飞的那一发；单飞不变式就是它最多一个。 */
  private inFlightSnapshot: QueueSnapshot | null = null;
  /** 在飞期间到达的最新一份；旧待发被顶掉时计 superseded。 */
  private pendingSnapshot: QueueSnapshot | null = null;
  /** 最近一次确认耐久落盘的内容哈希（去重基线）。 */
  private lastSavedHash: string | null = null;
  /** 最近一份可重试失败、尚未被证明落盘的快照（卸载冲刷的兜底候选）。 */
  private retryCandidate: QueueSnapshot | null = null;
  /** 已确认耐久落盘的最高序号。 */
  private confirmedSeq = 0;
  /** 最近一次传输层失败；等待者与"是否干净"的判据都要读它。 */
  private latestFailure: { seq: number; error: Error } | null = null;
  /** 已发给传输层的最高序号——旧失败的补发永远不许压过新快照。 */
  private highestDispatchedSeq = 0;
  /**
   * 冲突封存态：保存被业务冲突码拒绝后置真，停止一切自动发车。
   *
   * 必须在队列内部封，而不是只在上层挡住新入队：失败结算会立刻把已排队的
   * `pendingSnapshot` 发出去，只在入队口挡挡不住"冲突前已经排队"的那一份。
   * 封存期间待发保留（明确出口 resume 时按最新一份发），解除只有一条路：
   * 服务端权威版整份套上。
   */
  private conflictBlocked = false;
  private sequence = 0;
  private flushWaiters: FlushWaiter[] = [];
  private metrics: PersistQueueMetrics = createZeroMetrics();

  constructor(options: PersistSaveQueueOptions) {
    const save = options.saveCanvas;
    const errorHandler = options.onError;
    const successHandler = options.onSuccess;
    const fallbackClock = (): number => performance.now();
    const clock = options.now ?? fallbackClock;
    const retryLimit = options.maxRetryAttempts ?? DEFAULT_MAX_RETRY_ATTEMPTS;
    const timeout = options.saveTimeoutMs ?? DEFAULT_CANVAS_SAVE_TIMEOUT_MS;
    this.saveCanvas = save;
    this.onError = errorHandler;
    this.onSuccess = successHandler;
    this.now = clock;
    this.maxRetryAttempts = retryLimit;
    this.saveTimeoutMs = timeout;
  }

  /** 入队但不等待：失败只走 `onError` 通道，不打断调用方。 */
  enqueue(file: CanvasFile, detail?: Record<string, unknown>, saveOptions?: SaveOptions): void {
    const waitForResult = this.enqueueAndWait(file, detail, saveOptions);
    waitForResult.then(undefined, () => {
      // 入队是 fire-and-forget：等待链的拒绝已由 onError 表达，这里只吞掉。
    });
  }

  /**
   * 入队并等待这一发（或能覆盖它的更新一发）耐久落盘。
   *
   * 判定次序：已落盘 ⇒ noop；冲突封存 ⇒ 保留待发并立刻拒绝；已有同 hash 快照
   * ⇒ 挂到那份的结局上；有在飞 ⇒ 并入最新待发；空闲 ⇒ 立刻发车。
   */
  enqueueAndWait(
    file: CanvasFile,
    detail?: Record<string, unknown>,
    saveOptions?: SaveOptions,
  ): Promise<void> {
    const snapshot = this.createSnapshot(file, detail, saveOptions);
    if (this.isAlreadyPersisted(snapshot)) {
      this.countNoop();
      return Promise.resolve(undefined);
    }
    if (this.conflictBlocked) {
      return this.holdDuringConflict(snapshot);
    }
    const coveredBy = this.findSatisfiableSnapshot(snapshot);
    if (coveredBy !== null) {
      this.countNoop();
      return this.waitForSequence(coveredBy.seq);
    }
    this.bumpCounter("enqueued");
    if (this.inFlightSnapshot !== null) {
      this.mergeIntoPending(snapshot);
      return this.waitForSequence(snapshot.seq);
    }
    this.beginSave(snapshot);
    return this.waitForSequence(snapshot.seq);
  }

  /** 组装一次入队的快照；`seq` 在这里单调递增。 */
  private createSnapshot(
    file: CanvasFile,
    detail: Record<string, unknown> | undefined,
    saveOptions: SaveOptions | undefined,
  ): QueueSnapshot {
    const enqueuedAt = this.now();
    const contentFingerprint = stableCanvasHash(file);
    const intent = saveOptions?.deletionIntent;
    const dedupeKey = intent
      ? deletionIntentHash(contentFingerprint, intent)
      : contentFingerprint;
    const queuedSnapshot: QueueSnapshot = {
      seq: ++this.sequence,
      file,
      contentHash: contentFingerprint,
      hash: dedupeKey,
      requestedAt: enqueuedAt,
      retryAttempt: INITIAL_RETRY_ATTEMPT,
      saveOptions,
      detail: buildSnapshotDetail(file, detail),
    };
    return queuedSnapshot;
  }

  /** 内容已在盘上（且这次没有删除举证）⇒ 这次入队只是 noop。 */
  private isAlreadyPersisted(snapshot: QueueSnapshot): boolean {
    const hasDeletionIntent = Boolean(snapshot.saveOptions?.deletionIntent);
    return !hasDeletionIntent && snapshot.contentHash === this.lastSavedHash;
  }

  /** 冲突封存期间：保留最新待发，但立刻把拒绝交回调用方。 */
  private holdDuringConflict(snapshot: QueueSnapshot): Promise<void> {
    this.mergeIntoPending(snapshot);
    return Promise.reject(this.latestFailure?.error ?? new Error(CANVAS_SAVE_BLOCKED_MESSAGE));
  }

  /** 在飞或待发里找一份能覆盖新入队的快照（在飞优先）。 */
  private findSatisfiableSnapshot(incoming: QueueSnapshot): QueueSnapshot | null {
    const inFlightMatch =
      this.inFlightSnapshot !== null && this.canSatisfy(this.inFlightSnapshot, incoming)
        ? this.inFlightSnapshot
        : null;
    if (inFlightMatch !== null) return inFlightMatch;
    const pendingMatch =
      this.pendingSnapshot !== null && this.canSatisfy(this.pendingSnapshot, incoming)
        ? this.pendingSnapshot
        : null;
    return pendingMatch;
  }

  /** 用新快照顶掉待发；旧待发 hash 不同才计 superseded。 */
  private mergeIntoPending(snapshot: QueueSnapshot): void {
    if (this.pendingSnapshot !== null && this.pendingSnapshot.hash !== snapshot.hash) {
      this.bumpCounter("superseded");
    }
    this.pendingSnapshot = snapshot;
    this.refreshDepthMetric();
  }

  /**
   * 等待某序号耐久落盘。更晚的序号成功也算越过（队列是顺序推进的，后面的版本
   * 包含前面的内容）；失败或"空闲且最后失败覆盖该序号"时拒绝。
   */
  private waitForSequence(targetSeq: number): Promise<void> {
    if (this.confirmedSeq >= targetSeq) return Promise.resolve(undefined);
    const waiter = new Promise<void>((resolveWaiter, rejectWaiter) => {
      const poll = (): void => {
        if (this.confirmedSeq >= targetSeq) {
          resolveWaiter();
          return;
        }
        const idle = this.inFlightSnapshot === null && this.pendingSnapshot === null;
        if (!idle) {
          setTimeout(poll, 0);
          return;
        }
        const failure = this.latestFailure;
        if (failure === null || failure.seq < targetSeq) {
          rejectWaiter(new Error(CANVAS_SAVE_FAILED_MESSAGE));
          return;
        }
        rejectWaiter(failure.error);
      };
      poll();
    });
    return waiter;
  }

  /**
   * 唯一的出网点：给每一发套超时后交给传输层。
   *
   * 超时后队列必须前进，否则单飞位永久被占；底层请求不 abort（`SaveOptions` 没有
   * signal 位），被放弃的那发会在后台吊着——这是已知限制，登记在文件头。
   *
   * 非正/非有限的超时值视为"显式关闭超时"，直接透传：不能让
   * `setTimeout(fn, Infinity)` 这类越界值落成"立刻超时"。
   */
  private sendSave(snapshot: QueueSnapshot): Promise<SaveResult> {
    const timeoutMs = this.saveTimeoutMs;
    const timeoutEnabled = Number.isFinite(timeoutMs) && timeoutMs > 0;
    if (!timeoutEnabled) {
      return this.saveCanvas(snapshot.file, snapshot.saveOptions);
    }
    const saveAttempt = new Promise<SaveResult>((resolveSave, rejectSave) => {
      const state = { done: false };
      const onDeadline = (): void => {
        if (state.done) return;
        state.done = true;
        rejectSave(new CanvasSaveTimeoutError(timeoutMs));
      };
      const deadlineHandle = setTimeout(onDeadline, timeoutMs);
      // Node 下别让这个定时器吊住进程（浏览器里返回值没有 unref）。
      (deadlineHandle as unknown as { unref?: () => void }).unref?.();
      const settle = (action: () => void): void => {
        if (state.done) return;
        state.done = true;
        clearTimeout(deadlineHandle);
        action();
      };
      this.saveCanvas(snapshot.file, snapshot.saveOptions).then(
        (result) => settle(() => resolveSave(result)),
        (error: unknown) => settle(() => rejectSave(error)),
      );
    });
    return saveAttempt;
  }

  /**
   * 发一发并结算它的三种结局。结算结构是本类的核心：
   *
   * - `then`：superseded 应答按失败处理（带上新 revision，供上层走恢复）；
   *   正常成功推进去重基线、已确认序号，清掉被它覆盖的失败记录，并通知 onSuccess。
   * - `catch`：分类可重试与冲突；记下最新失败；可重试且仍是最新一发时留成
   *   卸载冲刷候选。这里**不**报告错误——报告放在终局失败处，避免"首发瞬时失败、
   *   补发成功"也闪一条假红条。
   * - `finally`：守卫式清在飞位（只清自己那一格）→ 冲突则封存并上报 → 否则取
   *   待发：能补发就排队到微任务再发；没有待发则结算终局失败；有更新的待发则
   *   直接发它（更晚的版本会覆盖旧失败，不谎报）。
   */
  private beginSave(snapshot: QueueSnapshot): void {
    this.prepareSave(snapshot);
    const outcome = new SaveOutcome();
    this.sendSave(snapshot)
      .then((result) => this.applySaveResult(snapshot, result, outcome))
      .catch((error: unknown) => this.applySaveFailure(snapshot, error, outcome))
      .finally(() => this.finishSave(snapshot, outcome));
  }

  /** 发车前登记在飞位与派发序号（更新的快照已发走时，旧的失败候选作废）。 */
  private prepareSave(snapshot: QueueSnapshot): void {
    if ((this.retryCandidate?.seq ?? 0) < snapshot.seq) {
      this.retryCandidate = null;
    }
    this.inFlightSnapshot = snapshot;
    this.highestDispatchedSeq = Math.max(this.highestDispatchedSeq, snapshot.seq);
    this.bumpCounter("actualSaves");
    this.setGauge("inFlight", 1);
    this.refreshDepthMetric();
  }

  /** 成功路径：superseded 视为失败并立即上报；正常成功推进基线并通知 onSuccess。 */
  private applySaveResult(
    snapshot: QueueSnapshot,
    result: SaveResult,
    outcome: SaveOutcome,
  ): void {
    if (wasSuperseded(result)) {
      outcome.failed = true;
      outcome.superseded = true;
      const error = buildSupersededError(result.revision);
      this.latestFailure = { seq: snapshot.seq, error };
      if (snapshot.seq >= this.highestDispatchedSeq) {
        this.retryCandidate = snapshot;
      }
      this.bumpCounter("superseded");
      this.reportError(error);
      return;
    }
    this.lastSavedHash = snapshot.contentHash;
    if ((this.retryCandidate?.seq ?? 0) <= snapshot.seq) {
      this.retryCandidate = null;
    }
    this.confirmedSeq = Math.max(this.confirmedSeq, snapshot.seq);
    if ((this.latestFailure?.seq ?? 0) <= snapshot.seq) {
      this.latestFailure = null;
    }
    this.onSuccess?.();
  }

  /** 失败路径：分类可重试/冲突，记下最新失败，并在仍是最新一发时留成冲刷候选。 */
  private applySaveFailure(
    snapshot: QueueSnapshot,
    error: unknown,
    outcome: SaveOutcome,
  ): void {
    outcome.failed = true;
    const wrapped = asError(error);
    outcome.error = wrapped;
    outcome.retryable = isRetryableCanvasSaveError(wrapped);
    // 冲突码是业务判定（409 + 码），不是网络瞬时故障：重试没有意义，
    // 而且绝不许用"下一发 pending"把它盖过去。
    const errorCode =
      typeof error === "object" && error !== null && "code" in error
        ? (error as { code?: unknown }).code
        : undefined;
    outcome.conflict = typeof errorCode === "string" && isCanvasSaveConflictCode(errorCode);
    this.latestFailure = { seq: snapshot.seq, error: wrapped };
    if (outcome.retryable && snapshot.seq >= this.highestDispatchedSeq) {
      this.retryCandidate = snapshot;
    }
  }

  /** 收尾：清在飞位、冲突则封存，否则接着处理待发；最后唤醒 flushAsync 等待者。 */
  private finishSave(snapshot: QueueSnapshot, outcome: SaveOutcome): void {
    // 守卫式清位：只清"还是自己那一格"的在飞位。无条件清会把后来者
    //（补发 / 新编辑）的那一格一并抹掉，造成并发交叠。
    if (this.inFlightSnapshot?.seq === snapshot.seq) {
      this.inFlightSnapshot = null;
    }
    this.setGauge("inFlight", 0);
    if (outcome.conflict && outcome.error !== null) {
      this.sealAfterConflict(outcome.error);
      return;
    }
    const next = this.pendingSnapshot;
    this.pendingSnapshot = null;
    this.refreshDepthMetric();
    try {
      this.continueAfterSave(snapshot, next, outcome);
    } finally {
      this.settleFlushWaiters(); // 每条结算路径都要唤醒 flushAsync 的等待者
    }
  }

  /** 冲突封存：停止自动发车，上报错误并立刻唤醒等待者。 */
  private sealAfterConflict(error: Error): void {
    this.conflictBlocked = true;
    this.bumpCounter("failedSaves");
    this.refreshDepthMetric();
    this.reportError(error);
    this.settleFlushWaiters();
  }

  /** 有待发：内容已被别处落盘则 noop，否则发它；没有待发：补发或结算终局失败。 */
  private continueAfterSave(
    snapshot: QueueSnapshot,
    next: QueueSnapshot | null,
    outcome: SaveOutcome,
  ): void {
    if (next === null) {
      this.retryOrReportFailure(snapshot, outcome);
      return;
    }
    if (next.contentHash === this.lastSavedHash) {
      // 等在飞期间内容已被别处落盘：记 noop，别白送一发，并推进序号。
      this.confirmedSeq = Math.max(this.confirmedSeq, next.seq);
      this.countNoop();
      this.refreshDepthMetric();
      return;
    }
    this.beginSave(next);
  }

  /** 终局分派：还满足补发条件就排队补发，否则计数并上报。 */
  private retryOrReportFailure(snapshot: QueueSnapshot, outcome: SaveOutcome): void {
    const canRetry =
      outcome.failed &&
      !outcome.superseded &&
      outcome.retryable &&
      snapshot.seq >= this.highestDispatchedSeq &&
      snapshot.retryAttempt < this.maxRetryAttempts;
    if (canRetry) {
      this.queueRetry(snapshot);
      return;
    }
    // 终局失败才计数并上报：一次"首发失败 → 补发成功"不该留下失败记录。
    if (outcome.failed && outcome.error !== null) {
      this.bumpCounter("failedSaves");
      this.reportError(outcome.error);
    }
  }

  /** 补发排队到待发，再在微任务里带守卫发车（避免与本轮 finally 交叠）。 */
  private queueRetry(snapshot: QueueSnapshot): void {
    const retry = { ...snapshot, retryAttempt: snapshot.retryAttempt + 1 };
    this.pendingSnapshot = retry;
    this.refreshDepthMetric();
    const launchRetry = (): void => {
      if (this.inFlightSnapshot !== null) return;
      if (this.pendingSnapshot?.seq !== retry.seq) return;
      const latest = this.pendingSnapshot;
      this.pendingSnapshot = null;
      if (latest !== null) this.beginSave(latest);
    };
    queueMicrotask(launchRetry);
  }

  /** 丢弃"上次成功落盘"的去重基线（网关仲裁过、内容已分叉时调用）。 */
  invalidateLastSaved(): void {
    this.lastSavedHash = null;
  }

  /** 队列是否处于冲突封存态（上层据此停止召集新保存）。 */
  isBlocked(): boolean {
    return this.conflictBlocked;
  }

  /**
   * 冲突封存的唯一出口——服务端权威版整份套上之后由上层调用。
   *
   * - 缺省：把封存期间保留的最新待发发一次（用户明确选择"保留本地"时）；
   * - `discardPending: true`：套上的服务端版就是权威，旧待发全部作废（重新加载）。
   *   不把已确认序号抬高——那些序号并没有落盘，不能谎报耐久；`flushAsync` 对
   *   "空闲且无失败"的序号按静默跳过结账，不会吊死。
   */
  resumeAfterConflict(options: { discardPending?: boolean } = {}): void {
    if (!this.conflictBlocked) return;
    this.conflictBlocked = false;
    if (options.discardPending === true) {
      this.pendingSnapshot = null;
      this.retryCandidate = null;
      this.latestFailure = null;
      this.refreshDepthMetric();
      return;
    }
    const next = this.pendingSnapshot;
    if (next === null) {
      this.refreshDepthMetric();
      return;
    }
    this.pendingSnapshot = null;
    this.refreshDepthMetric();
    if (!next.saveOptions?.deletionIntent && next.contentHash === this.lastSavedHash) {
      this.confirmedSeq = Math.max(this.confirmedSeq, next.seq);
      this.countNoop();
      return;
    }
    this.beginSave(next);
  }

  /**
   * 把"刚从服务端拉回并已套用"的内容登记为去重基线。
   *
   * Why：刷新流程是"先落盘、再拉"。它要落的那一份由本地图重建——本地自上次落盘
   * 没有改动时，这一发本该被内容哈希去重成 noop；但基线只在保存成功时推进，
   * 套用服务端文件时不会动它。于是每次套用后的第一次刷新都会白送一次全量保存；
   * 若服务端刚被别的路由写过，这一发带着旧文档出网，还会撞上服务端的删除举证闸。
   * 调用方传入的是按落盘口径重建过的文件，与入队比较基准同源：套用后未改动的图
   * 必然 noop，改动过的图哈希不同，照常落盘。
   */
  noteAppliedFile(file: CanvasFile): void {
    this.lastSavedHash = stableCanvasHash(file);
  }

  /**
   * 等待队列里所有已入队快照落盘为止。
   *
   * 供"先落盘、再拉服务端"这类必须保证次序的调用方使用。队列为空立即返回；
   * 落盘失败时拒绝，调用方据此决定不套用服务端版。
   *
   * Why 事件驱动：纯微任务自旋（`while (...) await Promise.resolve()`）会饿死
   * 宏任务队列——真浏览器的 fetch 响应回调是宏任务，自旋会让它永远排不上，页面
   * 直接冻死。这里改为登记等待者，由结算路径直接唤醒：不轮询、不依赖定时器，
   * 假时钟与真浏览器都能工作。
   */
  async flushAsync(): Promise<void> {
    // 封存后待发不会再落盘；继续等就是活锁。先走失败结账（错误对象与上层判
    // 冲突分档的是同一枚）。
    if (this.conflictBlocked) {
      throw this.latestFailure?.error ?? new Error(CANVAS_SAVE_BLOCKED_MESSAGE);
    }
    const target = this.sequence;
    if (target === 0 || this.confirmedSeq >= target) return;
    await new Promise<void>((resolve, reject) => {
      this.flushWaiters.push({ target, resolve, reject });
      this.settleFlushWaiters(); // 可能此刻已静默（去重跳号）——立刻结账
    });
  }

  /** 唤醒「目标序号已落盘 / 已失败 / 已静默跳过」的 flushAsync 等待者。 */
  private settleFlushWaiters(): void {
    if (this.flushWaiters.length === 0) return;
    const remaining: FlushWaiter[] = [];
    for (const waiter of this.flushWaiters) {
      if (this.confirmedSeq >= waiter.target) {
        waiter.resolve();
        continue;
      }
      // 封存 ⇒ 这些序号不会再落盘，等下去就是活锁：按失败结账。
      if (this.conflictBlocked && this.latestFailure !== null) {
        waiter.reject(this.latestFailure.error);
        continue;
      }
      const idle = !this.inFlightSnapshot && !this.pendingSnapshot;
      if (idle) {
        const failure = this.latestFailure;
        if (failure && failure.seq >= waiter.target) {
          waiter.reject(failure.error);
        } else {
          waiter.resolve(); // 静默跳号（去重）——按已完成处理
        }
        continue;
      }
      remaining.push(waiter);
    }
    this.flushWaiters = remaining;
  }

  /**
   * 同步直发待发快照，绕过"等在飞结算"的门（页面卸载/关页场景）。
   *
   * 冲突封存期间连卸载冲刷也不许发——否则关页前那一枪又把落后文档写回去。
   * 返回被发出的文件，没有可发的返回 null。
   */
  flushPendingNow(): CanvasFile | null {
    if (this.conflictBlocked) return null;
    const next = this.pickFlushCandidate();
    if (next === null) return null;
    if (this.isAlreadyPersisted(next)) {
      this.countNoop();
      this.pendingSnapshot = null;
      this.retryCandidate = null;
      this.refreshDepthMetric();
      return null;
    }
    this.pendingSnapshot = null;
    this.retryCandidate = null;
    this.bumpCounter("actualSaves");
    this.highestDispatchedSeq = Math.max(this.highestDispatchedSeq, next.seq);
    this.sendSave(next)
      .then((result) => this.applyFlushResult(next, result))
      .catch((error: unknown) => this.applyFlushFailure(next, error));
    this.refreshDepthMetric();
    return next.file;
  }

  /** 选中卸载时要直发的那一份：失败候选优先于待发，但必须比已确认序号新。 */
  private pickFlushCandidate(): QueueSnapshot | null {
    const priorFailureCandidate =
      this.retryCandidate !== null &&
      this.retryCandidate.seq > this.confirmedSeq &&
      this.retryCandidate.seq >= (this.inFlightSnapshot?.seq ?? 0)
        ? this.retryCandidate
        : null;
    const pending = this.pendingSnapshot;
    if (pending === null) return priorFailureCandidate;
    const failureIsNewer = (priorFailureCandidate?.seq ?? 0) > pending.seq;
    return failureIsNewer ? priorFailureCandidate : pending;
  }

  /** 卸载直发成功：superseded 只记候选与计数；正常成功推进基线和序号。 */
  private applyFlushResult(next: QueueSnapshot, result: SaveResult): void {
    if (wasSuperseded(result)) {
      if (next.seq >= this.highestDispatchedSeq) {
        this.retryCandidate = next;
      }
      this.bumpCounter("superseded");
      return;
    }
    this.lastSavedHash = next.contentHash;
    this.confirmedSeq = Math.max(this.confirmedSeq, next.seq);
    if ((this.latestFailure?.seq ?? 0) <= next.seq) {
      this.latestFailure = null;
    }
    if ((this.retryCandidate?.seq ?? 0) <= next.seq) {
      this.retryCandidate = null;
    }
  }

  /** 卸载直发失败：记最新失败；可重试且仍是最新一发时留成候选。 */
  private applyFlushFailure(next: QueueSnapshot, error: unknown): void {
    const wrapped = asError(error);
    this.latestFailure = { seq: next.seq, error: wrapped };
    if (isRetryableCanvasSaveError(wrapped) && next.seq >= this.highestDispatchedSeq) {
      this.retryCandidate = next;
    }
    this.bumpCounter("failedSaves");
    this.reportError(wrapped);
  }

  getMetrics(): PersistQueueMetrics {
    const currentMetrics = this.metrics;
    return currentMetrics;
  }

  /** 队列**静且干净**吗：没有在飞/待发，且最后一次结算不是失败。
   *
   * Why 不能只看在飞/待发两个字段：保存失败到达时那一发已经结算（在飞位已清、
   * 待发也已交出去），两个字段都空——只看它们会把每一次失败都读成"没有未保存
   * 改动"。`latestFailure` 正是"最新那一发没落盘"的记号；后续成功会清掉它。
   *
   * 边界：队列从没发过活时 `latestFailure` 为 null ⇒ 回 true，与语义相符
   *（没有任何未落盘的东西）。
   */
  isIdleAndClean(): boolean {
    return !this.inFlightSnapshot && !this.pendingSnapshot && !this.latestFailure;
  }

  /** 已有快照能否让新入队挂靠：同 hash 直接满足；无删除举证时内容相同也满足。 */
  private canSatisfy(existing: QueueSnapshot, incoming: QueueSnapshot): boolean {
    const sameHash = existing.hash === incoming.hash;
    const sameContentWithoutDeletion =
      !Boolean(incoming.saveOptions?.deletionIntent) &&
      existing.contentHash === incoming.contentHash;
    return sameHash || sameContentWithoutDeletion;
  }

  /** 计数器 +1（只对"加一语义"的字段开放）。 */
  private bumpCounter(metric: CounterMetric): void {
    const nextMetrics = { ...this.metrics };
    nextMetrics[metric] = nextMetrics[metric] + 1;
    this.metrics = nextMetrics;
  }

  /** 仪表直接赋值（在飞位、待发位、深度上限）。 */
  private setGauge(metric: GaugeMetric, value: number): void {
    const nextMetrics = { ...this.metrics };
    nextMetrics[metric] = value;
    this.metrics = nextMetrics;
  }

  /** 错误只经 `onError` 通道上报；保留方法调用的 this 绑定。 */
  private reportError(error: Error): void {
    const handler = this.onError;
    if (handler === undefined) return;
    handler.call(this, error);
  }

  private countNoop(): void {
    this.bumpCounter("skippedNoop");
  }

  private refreshDepthMetric(): void {
    const liveDepth =
      Number(this.inFlightSnapshot !== null) + Number(this.pendingSnapshot !== null);
    const raisedDepth = Math.max(this.metrics.maxDepth, liveDepth);
    this.setGauge("maxDepth", raisedDepth);
  }
}
