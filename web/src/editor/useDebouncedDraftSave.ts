/** 草稿保存的防抖 + 单飞写队列。
 *
 * 编辑器的每次文档变更都走这条链：调度 → 800ms 防抖 → 单飞写入。调度只记录一个
 * 「读正文的函数」，定时器到点才真正取值，所以防抖窗口里继续敲的字不会丢；写入
 * 同一时刻只允许一次在飞，飞行期间到达的新值进队列、后值覆盖前值，落地后只补一次
 * 最新的。
 *
 * 几条不能动的约束：
 *
 * 1. 防抖时长用 `DRAFT_SAVE_DEBOUNCE_MS`（800ms），不要与选区同步的短节拍混淆。
 * 2. 调度存的是 reader 而不是字符串；到点才读，读到的才算数。
 * 3. 三重去重：等于已落盘基线、等于飞行中的值、等于已排队的值，都不重发。
 * 4. 写失败只记账、不向调用方抛，状态转 `failed`；只有 `flushDraftSaveAsync` 会把
 *    错误抛出来——编辑不能因为一次保存失败而中断。
 * 5. `forceDraftSave` 的「强制」= 解除挂起 + 绕过去重，不是只绕过去重。
 *
 * 外部看到的只是状态与一组动作；全部可变账本收在同一个 ref 对象里，读写路径保持
 * 单点。
 */

import { useEffect, useRef, useState, useCallback } from "react";
import { DRAFT_SAVE_DEBOUNCE_MS } from "./constants";

const DEFAULT_SAVE_FAILURE_MESSAGE = "Failed to persist text draft";

export type DraftSaveStatus =
  | "idle"
  | "saving"
  | "saved"
  | "failed";

const STATUS_IDLE: DraftSaveStatus = "idle";
const STATUS_SAVING: DraftSaveStatus = "saving";
const STATUS_SAVED: DraftSaveStatus = "saved";
const STATUS_FAILED: DraftSaveStatus = "failed";

/** 读当前正文的函数：每次调用取一次，调度方只负责提供它。 */
export type DraftReader = () => string;

export type DraftChangeHandler = (content: string) => void | Promise<void>;

export interface DebouncedDraftSave {
  status: DraftSaveStatus;
  /** 值已知时用这个（富文本分支的 `onUpdate` 直接给正文）。 */
  setLatestDraft(content: string): void;
  scheduleDraftSave(content: string): void;
  /** 值要现读时用这个（源码分支的 `updateListener` 只给 reader）。 */
  scheduleDraftSaveFrom(readContent: DraftReader): void;
  /** 冲突/审阅期挂起：不再调度也不再写。 */
  pauseDraftSave(): void;
  resumeDraftSave(): void;
  /** 把基线挪到这份正文（外部改动被接受时用；此后不再重复写它）。 */
  resetBaseline(content: string): void;
  /** 立即写，且**绕过去重**并解除挂起。 */
  forceDraftSave(content: string): void;
  /** 清定时器 → 需要就写 → 返回当前正文（**不等待写完成**）。关闭窗口时用。 */
  flushDraftSave(): string;
  /** 同上但**等到写完**；写挂了抛错。切版本 / 关闭前的最后一道。 */
  flushDraftSaveAsync(): Promise<void>;
}

/** 草稿保存的全部可变账本；读写都只经由这个对象。 */
interface DraftSaveState {
  /** 最近一次已知的正文。 */
  latestDraft: string;
  /** 待读正文的取值器；写入具体值后清空。 */
  pendingReader: DraftReader | null;
  /** 已确认落盘的基线值。 */
  persistedDraft: string;
  /** 挂起期间既不调度也不写盘。 */
  isPaused: boolean;
  /** 飞行中的写值。 */
  activeWrite: string | null;
  /** 飞行期间到达的最新值；后值覆盖前值，只留最新。 */
  queuedWrite: string | null;
  /** 最近一次写失败的错误；任何一次成功写都会清掉。 */
  lastFailure: Error | null;
}

function createDraftSaveState(initialContent: string): DraftSaveState {
  return {
    latestDraft: initialContent,
    pendingReader: null,
    persistedDraft: initialContent,
    isPaused: false,
    activeWrite: null,
    queuedWrite: null,
    lastFailure: null,
  };
}

/** 三重去重：与已落盘、飞行中、已排队的任一值相同就不再发。 */
function isRedundantWrite(state: DraftSaveState, content: string): boolean {
  return (
    content === state.persistedDraft ||
    content === state.activeWrite ||
    content === state.queuedWrite
  );
}

/** 从队列取下一次；挂起时不动队列，保证恢复后还能接着消化。 */
function takeQueuedDraft(state: DraftSaveState): string | null {
  if (state.isPaused) {
    return null;
  }
  const content = state.queuedWrite;
  if (content === null) {
    return null;
  }
  state.queuedWrite = null;
  return content;
}

function toError(cause: unknown): Error {
  return cause instanceof Error ? cause : new Error(DEFAULT_SAVE_FAILURE_MESSAGE);
}

/** 防抖定时器的唯一句柄持有者：外面只看到“挂一次”和“撤一次”。 */
interface DebounceTimer {
  arm(run: () => void): void;
  cancel(): void;
}

function createDebounceTimer(delayMs: number): DebounceTimer {
  let handle: ReturnType<typeof setTimeout> | null = null;
  const cancel = (): void => {
    if (handle === null) {
      return;
    }
    clearTimeout(handle);
    handle = null;
  };
  return {
    arm(run: () => void): void {
      cancel();
      handle = setTimeout(() => {
        handle = null;
        run();
      }, delayMs);
    },
    cancel,
  };
}

/** 把最新回调放到 ref 上：渲染期同步写入，事件路径读到的总是本次渲染的回调。 */
function useLatestHandler(handler: DraftChangeHandler | undefined) {
  const handlerRef = useRef<DraftChangeHandler | undefined>(handler);
  handlerRef.current = handler;
  return handlerRef;
}

export function useDebouncedDraftSave(
  initialContent: string,
  changeHandler: DraftChangeHandler | undefined,
): DebouncedDraftSave {
  const [status, setStatus] = useState<DraftSaveStatus>(STATUS_IDLE);
  const stateRef = useRef<DraftSaveState>(createDraftSaveState(initialContent));
  const [debounceTimer] = useState<DebounceTimer>(() =>
    createDebounceTimer(DRAFT_SAVE_DEBOUNCE_MS),
  );
  const writeCycleRef = useRef<Promise<void> | null>(null);
  const writeCycleSerialRef = useRef(0);
  const handlerRef = useLatestHandler(changeHandler);

  /** 状态只从这一个出口迁移，便于统一收口。 */
  const publishStatus = useCallback((nextStatus: DraftSaveStatus): void => {
    setStatus(nextStatus);
  }, []);

  const setLatestDraft = useCallback((content: string): void => {
    const state = stateRef.current;
    state.pendingReader = null;
    state.latestDraft = content;
  }, []);

  const readLatestDraft = useCallback((): string => {
    const state = stateRef.current;
    const read = state.pendingReader;
    if (read === null) {
      return state.latestDraft;
    }
    state.latestDraft = read();
    return state.latestDraft;
  }, []);

  /** 写一次：成功挪基线，失败只记账，活动标记无论如何都要落下。 */
  const writeDraftOnce = useCallback(async (content: string): Promise<void> => {
    const state = stateRef.current;
    state.activeWrite = content;
    try {
      await handlerRef.current?.(content);
      state.persistedDraft = content;
      state.lastFailure = null;
    } catch (cause) {
      // 写失败不打断编辑：只记账，状态由收尾统一裁决。
      state.lastFailure = toError(cause);
    } finally {
      state.activeWrite = null;
    }
  }, [handlerRef]);

  /** 逐次消化队列；挂起或队列空时自然停下。 */
  const drainQueuedWrites = useCallback(async (): Promise<void> => {
    const state = stateRef.current;
    for (
      let content = takeQueuedDraft(state);
      content !== null;
      content = takeQueuedDraft(state)
    ) {
      await writeDraftOnce(content);
    }
  }, [writeDraftOnce]);

  /** 单飞闸门：一圈写循环在飞时不另起；收尾时若又有排队值就再起一圈。 */
  const launchWriteCycle = useCallback((): void => {
    const state = stateRef.current;
    if (writeCycleRef.current !== null || state.isPaused || state.queuedWrite === null) {
      return;
    }
    publishStatus(STATUS_SAVING);
    writeCycleSerialRef.current += 1;
    const cycleSerial = writeCycleSerialRef.current;
    const settleCycle = (): void => {
      if (writeCycleSerialRef.current !== cycleSerial) {
        return;
      }
      writeCycleRef.current = null;
      const settled = stateRef.current;
      if (settled.queuedWrite !== null && !settled.isPaused) {
        launchWriteCycle();
        return;
      }
      publishStatus(settled.lastFailure === null ? STATUS_SAVED : STATUS_FAILED);
    };
    writeCycleRef.current = drainQueuedWrites().finally(settleCycle);
  }, [drainQueuedWrites, publishStatus]);

  const requestDraftWrite = useCallback(
    (content: string, force = false): void => {
      const state = stateRef.current;
      if (state.isPaused || !handlerRef.current) {
        return;
      }
      if (!force && isRedundantWrite(state, content)) {
        return;
      }
      state.queuedWrite = content;
      launchWriteCycle();
    },
    [handlerRef, launchWriteCycle],
  );

  const flushDraftSave = useCallback((): string => {
    debounceTimer.cancel();
    const content = readLatestDraft();
    const state = stateRef.current;
    if (state.isPaused) {
      return content;
    }
    if (state.persistedDraft === content) {
      return content;
    }
    if (handlerRef.current) {
      requestDraftWrite(content);
    }
    return content;
  }, [debounceTimer, handlerRef, readLatestDraft, requestDraftWrite]);

  /** 等当前写循环落地；落地瞬间可能又续上一圈，所以每圈都重新读一次闸门。 */
  const settleInFlightCycles = useCallback(async (): Promise<void> => {
    let inFlight = writeCycleRef.current;
    while (inFlight !== null) {
      await inFlight;
      inFlight = writeCycleRef.current;
    }
  }, []);

  const flushDraftSaveAsync = useCallback(async (): Promise<void> => {
    // Why 迭代而不是递归：等待写循环期间用户可能又敲了字（reader 会读到新值），
    // 那就再冲一轮，直到「读到的值 == 已落的值」为止；reader 若永远给出新值，
    // 迭代保持“一直冲”的终止口径，同时不会把调用栈打穿。
    let needsAnotherPass = true;
    while (needsAnotherPass) {
      const flushedContent = flushDraftSave();
      await settleInFlightCycles();
      const latestContent = readLatestDraft();
      needsAnotherPass = latestContent !== flushedContent;
      if (!needsAnotherPass) {
        const state = stateRef.current;
        if (latestContent !== state.persistedDraft) {
          throw state.lastFailure ?? new Error(DEFAULT_SAVE_FAILURE_MESSAGE);
        }
        state.lastFailure = null;
        publishStatus(STATUS_SAVED);
      }
    }
  }, [flushDraftSave, publishStatus, readLatestDraft, settleInFlightCycles]);

  /** 防抖到点要做的事：读一次当时正文，没变化就什么都不做。 */
  const runDebouncedSave = useCallback((): void => {
    const content = readLatestDraft();
    const state = stateRef.current;
    if (state.isPaused || content === state.persistedDraft) {
      return;
    }
    requestDraftWrite(content);
  }, [readLatestDraft, requestDraftWrite]);

  const armDebounceTimer = useCallback((): void => {
    const state = stateRef.current;
    if (state.isPaused || !handlerRef.current) {
      return;
    }
    debounceTimer.arm(runDebouncedSave);
  }, [debounceTimer, handlerRef, runDebouncedSave]);

  const scheduleDraftSave = useCallback(
    (content: string): void => {
      setLatestDraft(content);
      armDebounceTimer();
    },
    [armDebounceTimer, setLatestDraft],
  );

  const scheduleDraftSaveFrom = useCallback(
    (readContent: DraftReader): void => {
      stateRef.current.pendingReader = readContent;
      armDebounceTimer();
    },
    [armDebounceTimer],
  );

  const pauseDraftSave = useCallback((): void => {
    const state = stateRef.current;
    state.isPaused = true;
    state.queuedWrite = null;
    debounceTimer.cancel();
  }, [debounceTimer]);

  const resumeDraftSave = useCallback((): void => {
    stateRef.current.isPaused = false;
  }, []);

  const forceDraftSave = useCallback(
    (content: string): void => {
      debounceTimer.cancel();
      setLatestDraft(content);
      // 「强制」先解除挂起，再以绕过去重的姿态入队。
      stateRef.current.isPaused = false;
      requestDraftWrite(content, true);
    },
    [debounceTimer, requestDraftWrite, setLatestDraft],
  );

  const resetBaseline = useCallback(
    (content: string): void => {
      debounceTimer.cancel();
      setLatestDraft(content);
      const state = stateRef.current;
      state.persistedDraft = content;
      state.lastFailure = null;
      publishStatus(STATUS_IDLE);
    },
    [debounceTimer, publishStatus, setLatestDraft],
  );

  // 卸载时冲一次：关掉编辑器不该丢还在防抖窗口里的字。
  const latestFlushRef = useRef(flushDraftSave);
  latestFlushRef.current = flushDraftSave;
  useEffect((): (() => void) => {
    return () => latestFlushRef.current();
  }, []);

  const scheduleActions = { setLatestDraft, scheduleDraftSave, scheduleDraftSaveFrom };
  const lifecycleActions = { pauseDraftSave, resumeDraftSave, forceDraftSave, resetBaseline };
  const flushActions = { flushDraftSave, flushDraftSaveAsync };
  return { status, ...scheduleActions, ...lifecycleActions, ...flushActions };
}
