/** 文本版本的脏值三件：摘要、编辑器账本、基线对账。
 *
 * 三层各管一件事：
 * - `sha256Hex` 给正文算十六进制摘要；环境算不出来时回 `undefined`（＝脏值未知），
 *   调用方按「未知不拦保存」处理；
 * - `useTextDocumentDirty` 是编辑器手里的开关：落下第一次置脏、存出版本清脏；
 *   另报一个「正文静默节拍」（`contentRevision`）——每次变更停手一小会儿后加一，
 *   供基线对账重跑；
 * - `useVersionBaselineDirtySync` 是自动对账：最新一版的 `contentHash` 与当前正文
 *   摘要一致时把开关拨回「不脏」——这样「打开即未改」与「改完又改回去」都不会
 *   误报成可保存。
 */

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";

const DIGEST_ALGORITHM = "SHA-256";
const HEX_RADIX = 16;
const HEX_BYTE_WIDTH = 2;

/** 正文静默节拍的防抖时长（ms）。
 *
 * Why 防抖而不是每键对账：对账要算一次完整正文的 sha256，长文若随每次输入重算，
 * 开销会随击键频率放大。300ms 是「停手」与「继续打」的分界——一次连打只在停手后
 * 对账一次；比草稿落盘的 800ms 短，让「当前」标在用户停手后很快回来。 */
const CONTENT_SETTLE_DEBOUNCE_MS = 300;

/** 编辑器侧的脏值开关（回体形状：值 ＋ 静默节拍 ＋ 两枚动作）。 */
export interface TextDocumentDirty {
  dirty: boolean;
  /** 正文变更的静默节拍：每次编辑停手一小会儿后 +1；对账 effect 吃它重跑。
   * 可选：外部替身不给时按「没有节拍信号」处理（对账退回挂载/基线变化触发）。 */
  contentRevision?: number;
  /** 正文变更信号（编辑器每次 onDocumentChange 调它）：置脏并安排一次停手对账。 */
  markDirty(): void;
  clearDirty(): void;
}

/** 取 WebCrypto 的摘要器；非安全上下文下 `crypto.subtle` 可能缺席，访问本身也可能抛。 */
function getSubtleCrypto(): SubtleCrypto | undefined {
  try {
    return globalThis.crypto?.subtle;
  } catch {
    return undefined;
  }
}

function bytesToHex(bytes: Uint8Array): string {
  const pieces: string[] = [];
  for (const byte of bytes) {
    pieces.push(byte.toString(HEX_RADIX).padStart(HEX_BYTE_WIDTH, "0"));
  }
  return pieces.join("");
}

/** 正文的 sha256 十六进制；任何不可用/失败都折算成 `undefined`（＝无法判定）。 */
export async function sha256Hex(text: string): Promise<string | undefined> {
  const subtle = getSubtleCrypto();
  if (!subtle) return undefined;
  try {
    const digest = await subtle.digest(DIGEST_ALGORITHM, new TextEncoder().encode(text));
    return bytesToHex(new Uint8Array(digest));
  } catch {
    return undefined;
  }
}

type DirtySignal = "edit" | "saved" | "settled";

type DirtyToggle = "edit" | "saved";

const DIRTY_BY_TOGGLE: Record<DirtyToggle, boolean> = {
  edit: true,
  saved: false,
};

interface DirtyState {
  dirty: boolean;
  contentRevision: number;
}

const INITIAL_DIRTY_STATE: DirtyState = { dirty: false, contentRevision: 0 };

/** 静默节拍的定时器槽：重挂与撤销都收在对象里，钩子侧不碰原生句柄。 */
interface SettleTimerSlot {
  /** 重挂一次：先撤上一枚，再按静默时长起新的一枚。 */
  restart(onSettle: () => void): void;
  /** 撤销尚未到点的那一枚；没有在飞时安全无操作。 */
  drop(): void;
}

/** 建一枚独立定时器槽；句柄只在这个闭包里读写。
 *
 * Why 收到槽里：节拍的生命周期就「重挂 / 撤销」两件事，若让调用点各自
 * 判空与置空，很容易长出重复行；卸载清理也复用同一个撤销动作。 */
function createSettleTimerSlot(): SettleTimerSlot {
  let pending: ReturnType<typeof setTimeout> | null = null;
  // 统一释放：撤销在飞句柄并把槽清空；定时器回调里也复用它（对已触发的
  // 句柄再调 clearTimeout 是安全无操作）。
  const release = (): void => {
    if (pending === null) return;
    clearTimeout(pending);
    pending = null;
  };
  return {
    restart(onSettle: () => void): void {
      release();
      pending = setTimeout((): void => {
        release();
        onSettle();
      }, CONTENT_SETTLE_DEBOUNCE_MS);
    },
    drop: release,
  };
}

// Why 用 reducer：同一信号重复派发时 Reducer 回同一值、React 直接 bail out，
// 等于把「重复 markDirty 不重复渲染」的幂等交给运行时，不必自己再养一枚 ref。
function dirtyTransition(previous: DirtyState, signal: DirtySignal): DirtyState {
  // 「静默节拍」只推进版本号、不动脏值：要不要清脏由对账拿摘要判。
  if (signal === "settled") {
    return { dirty: previous.dirty, contentRevision: previous.contentRevision + 1 };
  }
  const nextDirty = DIRTY_BY_TOGGLE[signal];
  if (previous.dirty === nextDirty) return previous;
  return { dirty: nextDirty, contentRevision: previous.contentRevision };
}

export function useTextDocumentDirty(): TextDocumentDirty {
  const [state, dispatchDirty] = useReducer(dirtyTransition, INITIAL_DIRTY_STATE);
  const [settleTimer] = useState<SettleTimerSlot>(() => createSettleTimerSlot());

  // Why 只在停手后派发 settled：每次正文变更都会叫 markDirty（要立刻置脏），
  // 但摘要只该在静默窗口到点后算一次——节拍信号与「置脏」拆成两拍。
  const markDirty = useCallback((): void => {
    dispatchDirty("edit");
    settleTimer.restart((): void => dispatchDirty("settled"));
  }, [settleTimer]);

  const clearDirty = useCallback((): void => {
    // 存版本后正文就是最新版：撤销尚未到点的静默对账，避免拿刷新前的旧基线
    // 把刚清掉的脏值又拨回来（catalog.refresh 落地前有一个窗口）。
    settleTimer.drop();
    dispatchDirty("saved");
  }, [settleTimer]);

  // 卸载时清掉未到点的定时器：组件没了还派发就是泄漏。
  useEffect(() => settleTimer.drop, [settleTimer]);

  return useMemo(
    () => ({
      dirty: state.dirty,
      contentRevision: state.contentRevision,
      markDirty,
      clearDirty,
    }),
    [state.dirty, state.contentRevision, markDirty, clearDirty],
  );
}

interface BaselineSyncParams {
  latestVersionHash?: string;
  getContent?: () => string;
  dirty?: TextDocumentDirty;
  loading: boolean;
  saving: boolean;
}

type BaselineOutcome = "clear" | "mark" | "unknown";

function classifyBaseline(
  currentHash: string | undefined,
  baselineHash: string,
): BaselineOutcome {
  if (!currentHash) return "unknown";
  return currentHash === baselineHash ? "clear" : "mark";
}

/** 基线对账：当前正文摘要 vs 最新版 `contentHash`，一致拨回不脏、不一致置脏。
 *
 * 重跑时机：挂载、基线变化、加载/保存闸门变化，以及编辑器报来的
 * `contentRevision`（正文停手后的静默节拍）——最后一条是「改完又改回去」能
 * 把脏值拨回来的关键：正文只要回到与最新版完全一致，节拍一到就重算摘要并清脏。
 */
export function useVersionBaselineDirtySync(params: BaselineSyncParams): void {
  const { latestVersionHash, getContent, dirty, loading, saving } = params;
  const markDirty = dirty?.markDirty, clearDirty = dirty?.clearDirty, contentRevision = dirty?.contentRevision;
  const inputsReady = Boolean(latestVersionHash && getContent && markDirty && clearDirty);

  // Why 用 ref 读脏值而不是把 dirty.dirty 放进依赖：放进依赖会让「第一次编辑」
  // 立刻多算一次摘要；本意是只在静默节拍到来时算。ref 读的是摘要落地那一刻的真值。
  const dirtyFlagRef = useRef<boolean>(dirty?.dirty ?? false);
  dirtyFlagRef.current = dirty?.dirty ?? false;

  useEffect(() => {
    if (!inputsReady || loading || saving) return;
    const readContent = getContent;
    const baselineHash = latestVersionHash;
    if (!readContent || !baselineHash) return;
    // Why 同步取正文、异步等摘要：读取若同步抛错，让它照旧在 effect 里冒泡；
    // 摘要计算失败只会走 "unknown"，什么都不拨。
    const currentText = readContent();
    let live = true;
    void sha256Hex(currentText).then((currentHash) => {
      if (!live) return;
      const outcome = classifyBaseline(currentHash, baselineHash);
      if (outcome === "clear") clearDirty?.();
      // 已脏时不再重复置脏：否则「对账 → markDirty → 再排一次对账」会自激成
      // 每 300ms 一圈的空转（置脏本就幂等，跳过不改变可观察行为）。
      else if (outcome === "mark" && !dirtyFlagRef.current) markDirty?.();
    });
    return () => {
      live = false;
    };
  }, [
    inputsReady, latestVersionHash, getContent, contentRevision,
    markDirty, clearDirty, loading, saving,
  ]);
}
