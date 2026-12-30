/** 画布快照栈 —— 撤销 / 重做的唯一状态源。
 *
 * 维持三条不变量：
 * 1. **栈里只存深拷贝**。画布节点对象会被原地修改（拖动、属性回填），存引用会让
 *    历史条目随实时状态一起漂移，撤销就回不到真正的那一版。
 * 2. **游标语义**：撤销/重做只移动游标、不搬数据；新提交截断游标之后的 redo 支。
 * 3. **深度有上限**：超限时从最旧一端淘汰，最新的若干条始终保留。
 *
 * 回卷闸的 Why：正在生成（pending/generating/loading）或失败待处置
 * （recoverable_error/status_unknown）的节点是异步任务的宿主。一次撤销/重做把它们
 * 从图里抹掉，任务回调回来就没有落点。因此只要当前态含这类节点、而目标态里缺了它
 * 或它已不再受保护，就拒绝这次回卷，并把理由交给调用方去提示。
 *
 * 不覆盖的范围：平移/缩放（viewport）不进快照——本栈只撤销图结构。
 */

import type { CanvasFlowEdge, CanvasFlowNode } from "../canvas/flowTypes";

/** 撤销栈的缺省深度上限。 */
export const CANVAS_HISTORY_MAX_DEPTH = 100;

/** 仍在途的生成状态：背后有异步任务，不能因回卷失去宿主。 */
const IN_FLIGHT_STATUSES = ["pending", "generating", "loading"] as const;
const IN_FLIGHT_STATUS_LOOKUP: ReadonlySet<string> = new Set(IN_FLIGHT_STATUSES);

/** 失败但仍需用户处置的状态：与在途同理，不能因回卷消失。 */
const RETAINED_STATUSES = ["recoverable_error", "status_unknown"] as const;
const RETAINED_STATUS_LOOKUP: ReadonlySet<string> = new Set(RETAINED_STATUSES);

/** 图状态快照：只含画布结构（节点＋边），不含视图平移/缩放。 */
export interface CanvasGraphSnapshot {
  readonly nodes: CanvasFlowNode[];
  readonly edges: CanvasFlowEdge[];
}

/** 回卷被拒的两种理由：有在途节点 / 有待处置的保留节点。 */
const BLOCK_REASON_GENERATING = "generating";
const BLOCK_REASON_TASK_RETAINED = "task_retained";
export type HistoryBlockReason =
  | typeof BLOCK_REASON_GENERATING
  | typeof BLOCK_REASON_TASK_RETAINED;

/** 一次 undo/redo 的下场：返回目标态 / 被闸挡住 / 没有可移动的条目。 */
export type HistoryStepOutcome =
  | { kind: "state"; snapshot: CanvasGraphSnapshot }
  | { kind: "blocked"; reason: HistoryBlockReason }
  | { kind: "empty" };

/** 判断节点是否属于某一类"受保护"节点。 */
type NodeProtection = (node: CanvasFlowNode) => boolean;

/** 只有字符串状态参与判断：`data` 缺失或状态不是字符串，一律按"不保护"处理。 */
function hasStatusIn(node: CanvasFlowNode, statuses: ReadonlySet<string>): boolean {
  const status = node.data?.status;
  return typeof status === "string" && statuses.has(status);
}

const isInFlightNode: NodeProtection = (node) => hasStatusIn(node, IN_FLIGHT_STATUS_LOOKUP);
const isRetainedNode: NodeProtection = (node) => hasStatusIn(node, RETAINED_STATUS_LOOKUP);

/** 受保护节点在候选态里的存活判定。 */
type ProtectedNodeVerdict = "no-candidate" | "lost" | "kept";

/**
 * 当前态里的每个受保护节点，都必须在候选态里以**同样受保护**的身份存在；
 * 缺一个或身份变了，这次回卷就会抹掉一个还活着的异步任务宿主。
 */
function protectedNodeVerdict(
  current: CanvasGraphSnapshot,
  candidate: CanvasGraphSnapshot | undefined,
  isProtected: NodeProtection,
): ProtectedNodeVerdict {
  if (!candidate) return "no-candidate";
  const candidateNodesById = new Map<string, CanvasFlowNode>();
  for (const candidateNode of candidate.nodes) {
    candidateNodesById.set(candidateNode.id, candidateNode);
  }
  for (const node of current.nodes) {
    if (!isProtected(node)) continue;
    const counterpart = candidateNodesById.get(node.id);
    if (!counterpart || !isProtected(counterpart)) return "lost";
  }
  return "kept";
}

/**
 * 回卷闸：先查在途节点，再查保留节点，两道都过才放行。
 *
 * 返回 `allow:false` 且无 `blockReason` 表示根本没有候选态（栈到头了，调用方静默）；
 * 带 `blockReason` 表示被挡（调用方要出声提示）。
 */
export function decideHistoryStep(
  current: CanvasGraphSnapshot,
  candidate: CanvasGraphSnapshot | undefined,
): { allow: boolean; blockReason?: HistoryBlockReason } {
  const inFlightVerdict = protectedNodeVerdict(current, candidate, isInFlightNode);
  const retainedVerdict = protectedNodeVerdict(current, candidate, isRetainedNode);
  const blockReason: HistoryBlockReason | undefined =
    inFlightVerdict === "lost"
      ? BLOCK_REASON_GENERATING
      : retainedVerdict === "lost"
        ? BLOCK_REASON_TASK_RETAINED
        : undefined;
  if (blockReason !== undefined) {
    return { blockReason, allow: false };
  }
  return { allow: inFlightVerdict === "kept" && retainedVerdict === "kept" };
}

/** 被拒的一次回卷翻译成调用方可见的下场：有理由给 blocked，否则给 empty。 */
function deniedStepOutcome(decision: { blockReason?: HistoryBlockReason }): HistoryStepOutcome {
  return decision.blockReason !== undefined
    ? { reason: decision.blockReason, kind: "blocked" }
    : { kind: "empty" };
}

/**
 * 深拷贝一份图快照。栈的进出、以及调用方的动作基线，都靠它隔离实时对象。
 *
 * `structuredClone` 在目标浏览器与 Node 18+ 均可用；真不可用或抛错时退回 JSON
 * 往返——快照只含纯数据，往返不丢语义。兜底本身也要有，否则调用方拿到的是
 * "栈里那份和实时对象共用引用"，问题会推迟到下一次拖动才暴露。
 */
export function cloneCanvasGraphSnapshot(snapshot: CanvasGraphSnapshot): CanvasGraphSnapshot {
  if (typeof structuredClone === "function") {
    try {
      return structuredClone(snapshot);
    } catch {
      // 纯数据理论上不会失败；真失败仍要深拷贝，降级到 JSON 往返，不把原引用交出去。
    }
  }
  return JSON.parse(JSON.stringify(snapshot)) as CanvasGraphSnapshot;
}

/** 两份快照内容是否一致（只看图结构，用于 commit 去重）。 */
function isSameSnapshot(left: CanvasGraphSnapshot, right: CanvasGraphSnapshot): boolean {
  return (
    JSON.stringify(left.nodes) === JSON.stringify(right.nodes) &&
    JSON.stringify(left.edges) === JSON.stringify(right.edges)
  );
}

/** 快照栈本体。纯内存，跨重载不保留；载入文档时由调用方 `reset` 立基线。 */
export class CanvasHistory {
  /** 游标指向当前条目；游标之后是待重做的 redo 支。 */
  private snapshots: CanvasGraphSnapshot[] = [];

  private cursor = -1;

  /**
   * 最近一次 `setCurrent` 顶掉的那份快照；`null` 表示没有待恢复的内容。
   *
   * 场景：服务端广播/重读先把当前条目就地换成"已经包含用户这次动作结果"的版本，
   * 随后用户动作自己的 `commit` 提交同一份内容——单看去重规则会判"状态没变"，
   * 撤销条目被吞掉。留着被顶掉的那份，commit 撞去重时先把它放回去再提交，
   * 撤销栈就仍是 [动作前, 动作后]。
   *
   * 有效期只到下一次历史操作：commit / undo / redo / reset 都会清掉它。
   */
  private preExternalWriteSnapshot: CanvasGraphSnapshot | null = null;

  readonly maxDepth: number;

  constructor(maxDepth: number = CANVAS_HISTORY_MAX_DEPTH) {
    this.maxDepth = maxDepth;
  }

  /** 当前栈深（测试与诊断用）。 */
  depth(): number {
    return this.snapshots.length;
  }

  /** 立基线：清空历史，以这份状态作为第一条条目。载入文档时调用。 */
  reset(snapshot: CanvasGraphSnapshot): void {
    this.snapshots = [cloneCanvasGraphSnapshot(snapshot)];
    this.cursor = 0;
    this.preExternalWriteSnapshot = null;
  }

  /**
   * 不新增条目的就地替换：外部写入（服务端广播、重读）落到当前条目。
   * 空栈时等价于立基线（防御：基线还可能没立）。
   */
  setCurrent(snapshot: CanvasGraphSnapshot): void {
    if (this.cursor < 0) {
      this.reset(snapshot);
      return;
    }
    this.preExternalWriteSnapshot = cloneCanvasGraphSnapshot(this.snapshots[this.cursor]);
    this.snapshots[this.cursor] = cloneCanvasGraphSnapshot(snapshot);
  }

  /**
   * 新增一条条目：先截断 redo 支，再按内容去重，最后压栈并在超深时淘汰最旧条目。
   * 返回是否真的新增（与当前条目内容相同则返回 false）。
   *
   * 去重不是单纯的"内容相同就跳过"：如果当前条目刚被外部写顶成这一份，
   * 要先把被顶掉的那份放回去再提交，才能保住"这一手动作可撤销"。
   */
  commit(snapshot: CanvasGraphSnapshot): boolean {
    const currentEntry = this.snapshots[this.cursor];
    if (currentEntry && isSameSnapshot(currentEntry, snapshot)) {
      const displaced = this.preExternalWriteSnapshot;
      if (displaced === null || isSameSnapshot(displaced, snapshot)) {
        // 纯粹的同内容提交：不新增条目。
        this.preExternalWriteSnapshot = null;
        return false;
      }
      this.snapshots[this.cursor] = displaced;
    }
    this.preExternalWriteSnapshot = null;
    this.snapshots = this.snapshots.slice(0, this.cursor + 1);
    this.snapshots.push(cloneCanvasGraphSnapshot(snapshot));
    this.trimToMaxDepth();
    this.cursor = this.snapshots.length - 1;
    return true;
  }

  /**
   * 带动作基线的提交：保证撤销栈读作 [动作前, 动作后]。
   * - 动作前后内容相同 ⇒ 不新增条目（幂等）；
   * - 当前条目已被外部写换成"动作后"这一份 ⇒ 先放回基线再提交；
   * - 其余情况走普通 commit。
   */
  commitFromBase(base: CanvasGraphSnapshot, after: CanvasGraphSnapshot): boolean {
    if (isSameSnapshot(base, after)) return false;
    const currentEntry = this.snapshots[this.cursor];
    if (currentEntry && isSameSnapshot(currentEntry, after) && !isSameSnapshot(currentEntry, base)) {
      this.snapshots[this.cursor] = cloneCanvasGraphSnapshot(base);
    }
    return this.commit(after);
  }

  /** 游标之前还有条目、且闸放行，才可撤销。 */
  canUndo(current: CanvasGraphSnapshot): boolean {
    if (this.cursor <= 0) return false;
    return decideHistoryStep(current, this.snapshots[this.cursor - 1]).allow;
  }

  /** 游标之后还有条目、且闸放行，才可重做。 */
  canRedo(current: CanvasGraphSnapshot): boolean {
    if (this.cursor < 0 || this.cursor >= this.snapshots.length - 1) return false;
    return decideHistoryStep(current, this.snapshots[this.cursor + 1]).allow;
  }

  /**
   * 撤销：空栈返回 empty（调用方静默）；被闸挡住返回 blocked＋理由（调用方提示）；
   * 成功则游标后退并返回目标态的深拷贝。
   */
  undo(current: CanvasGraphSnapshot): HistoryStepOutcome {
    // 游标一旦移动，之前记录的外部写现场就不再对应当前位置，一律作废。
    this.preExternalWriteSnapshot = null;
    if (this.cursor <= 0) return { kind: "empty" };
    const candidate = this.snapshots[this.cursor - 1];
    const decision = decideHistoryStep(current, candidate);
    if (decision.allow) {
      this.cursor -= 1;
      return { kind: "state", snapshot: cloneCanvasGraphSnapshot(this.snapshots[this.cursor]) };
    }
    return deniedStepOutcome(decision);
  }

  /** 重做：与 undo 对称。 */
  redo(current: CanvasGraphSnapshot): HistoryStepOutcome {
    this.preExternalWriteSnapshot = null;
    if (this.cursor < 0 || this.cursor >= this.snapshots.length - 1) return { kind: "empty" };
    const candidate = this.snapshots[this.cursor + 1];
    const decision = decideHistoryStep(current, candidate);
    if (!decision.allow) return deniedStepOutcome(decision);
    this.cursor += 1;
    return { kind: "state", snapshot: cloneCanvasGraphSnapshot(this.snapshots[this.cursor]) };
  }

  /** 超深时从最旧一端淘汰，最新的一批始终保留。 */
  private trimToMaxDepth(): void {
    const overflow = this.snapshots.length - this.maxDepth;
    if (overflow > 0) this.snapshots.splice(0, overflow);
  }
}
