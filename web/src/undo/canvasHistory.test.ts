/** 画布快照栈的判据 —— 单元测（2026-10-11 链A·包A13，K 撤销）。
 *
 * 期望值来源（纪律 #2：只来自实读或实跑，不许手算、不许从我方实现反推）。
 * 外部参照的读法：早期按外部件副本行号核（`split("\n")` 数行，纪律 #63；副本与归档原件差 1 行，成因见复核 `e7ad1d57` §10）；本批起只到「可搜函数名／片段」级，行号不再随身携带。
 *
 * | 期望 | 出处 |
 * |---|---|
 * | 栈深 `100` | `CanvasInstance` 构造 `this.history = new HistoryManager2(createEmptyGraph())`＋ `HistoryManager2` 构造缺省 `maxHistory = 100` |
 * | 淘汰从**底部**（最新的活下来） | travels `getMetadata()`：`t2.length > this.maxHistory ? t2.slice(-this.maxHistory) : t2`（附近） |
 * | 每个用户commit 一条、重复状态不建条目 | `commit()` 里 `const changed = this.travels.canArchive(); … if (changed) this.commitVersion++`——**没变就不建条目** |
 * | undo/redo 是"位置指针回退/前进"，redo 支被新 commit 截断 | travels `back()` / `forward()` + `archive()`（的 `useTableHistory` 佐证同款语义）；本文件把这条写成断言 |
 * | 在途生成节点挡住回卷（blockReason `generating`） | `decideHistoryStep`：`IN_FLIGHT_NODE_STATUSES = new Set(["pending","generating","loading"])`；命中 → `{allow:false, blockReason:"generating"}` |
 * | 保留节点挡住回卷（blockReason `task_retained`） | 同函数下半：`isRetainedGenerationNode` = `status === "recoverable_error" \|\| status === "status_unknown"`→ `blockReason:"task_retained"` |
 * | "候选里没有那个节点"与"候选里它已不在途"都算挡 | `historyTraversalBlock`：`if (!twin \|\| !isProtectedNode(twin)) return "in-flight"` |
 * | 候选为空 ⇒ 没得撤（不是"被挡"） | `historyTraversalBlock` 首句 `if (!candidate) return "empty"`；`decideHistoryStep` 落回 `allow:false` 且 **无 blockReason** |
 * | 基线：清栈、以当前态起算 | `snapshot()`——"Establish the current graph as the undo/redo baseline (clears history)"，水合时调用 |
 * | 外部/服务端写：**不建条目**、就地替换当前态 | `setState` / `serverSetState`（一族：`commit` 才建条目，两者都不建） |
 *
 * 这几条都是"改坏了会红"的判别格：把栈深改小、把淘汰方向改反、
 * 把在途闸摘掉、把 setCurrent 改成建条目，下面都当场红。
 */

import { describe, expect, it } from "vitest";
import {
  CANVAS_HISTORY_MAX_DEPTH,
  CanvasHistory,
  decideHistoryStep,
  type CanvasGraphSnapshot,
} from "./canvasHistory";

/** 最小节点（只带闸要读的 `data.status` 与 id）。 */
function node(id: string, status?: string) {
  return { id, type: "text", position: { x: 0, y: 0 }, positions: {}, data: status ? { status } : {} };
}

function snap(nodes: ReturnType<typeof node>[], edges: { id: string; source: string; target: string }[] = []): CanvasGraphSnapshot {
  return { nodes, edges } as unknown as CanvasGraphSnapshot;
}

describe("栈深与淘汰（HistoryManager2 的 100 与 travels 的 slice(-maxHistory)）", () => {
  it("缺省栈深就是 100", () => {
    expect(CANVAS_HISTORY_MAX_DEPTH).toBe(100);
    expect(new CanvasHistory().maxDepth).toBe(100);
  });

  it("超深从**底部**淘汰：最新的 100 条活着、最旧的基线被挤掉", () => {
    const history = new CanvasHistory(3);
    history.reset(snap([node("a")]));
    history.commit(snap([node("a"), node("b")]));
    history.commit(snap([node("a"), node("b"), node("c")]));
    history.commit(snap([node("a"), node("b"), node("c"), node("d")]));
    // 4 条入栈、栈深 3 ⇒ 最旧那条（只有 a 的基线）被挤掉。
    expect(history.depth()).toBe(3);
    const first = history.undo(snap([node("a"), node("b"), node("c"), node("d")]));
    expect(first.kind).toBe("state");
    // 淘汰的是**最旧一端**：第一次撤销回到 [a,b,c]，不是退回只有 a 的基线。
    if (first.kind === "state") {
      expect(first.snapshot.nodes.map((n) => n.id)).toEqual(["a", "b", "c"]);
    }
    const second = history.undo(snap([node("a"), node("b"), node("c")]));
    expect(second.kind).toBe("state");
    if (second.kind === "state") {
      expect(second.snapshot.nodes.map((n) => n.id)).toEqual(["a", "b"]);
    }
    // 基线已被淘汰：再往上一格是"到头"（empty），而不是撤回那条只有 a 的旧条目。
    expect(history.undo(snap([node("a"), node("b")])).kind).toBe("empty");
    // 最新一端活着：从当前位置重做，能一路回到最新的 [a,b,c,d]。
    const redoOne = history.redo(snap([node("a"), node("b")]));
    expect(redoOne.kind).toBe("state");
    if (redoOne.kind === "state") {
      expect(redoOne.snapshot.nodes.map((n) => n.id)).toEqual(["a", "b", "c"]);
    }
    const redoTwo = history.redo(snap([node("a"), node("b"), node("c")]));
    expect(redoTwo.kind).toBe("state");
    if (redoTwo.kind === "state") {
      expect(redoTwo.snapshot.nodes.map((n) => n.id)).toEqual(["a", "b", "c", "d"]);
    }
  });
});

describe("commit / undo / redo 的位置语义（travels 同款）", () => {
  it("reset 是基线：清栈、canUndo 假", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")]));
    expect(history.depth()).toBe(1);
    expect(history.canUndo(snap([node("a")]))).toBe(false);
    expect(history.canRedo(snap([node("a")]))).toBe(false);
  });

  it("commit 一条 ⇒ undo 回到上一条、redo 再回来", () => {
    const history = new CanvasHistory();
    const base = snap([node("a")]);
    const moved = snap([node("a", undefined)]) as CanvasGraphSnapshot;
    moved.nodes[0] = { ...moved.nodes[0], position: { x: 5, y: 0 } };
    history.reset(base);
    history.commit(moved);
    expect(history.canUndo(moved)).toBe(true);

    const back = history.undo(moved);
    expect(back.kind).toBe("state");
    if (back.kind === "state") {
      expect(back.snapshot.nodes[0].position).toEqual({ x: 0, y: 0 });
    }
    const forward = history.redo(back.kind === "state" ? back.snapshot : moved);
    expect(forward.kind).toBe("state");
    if (forward.kind === "state") {
      expect(forward.snapshot.nodes[0].position).toEqual({ x: 5, y: 0 });
    }
  });

  it("新 commit 截断 redo 支（archive 同款）", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")]));
    history.commit(snap([node("a"), node("b")]));
    const back = history.undo(snap([node("a"), node("b")]));
    expect(back.kind).toBe("state");
    // 撤销之后确实存在一条 redo 支（不是"本来就没有"）。
    expect(history.canRedo(snap([node("a"), node("b")]))).toBe(true);
    // 回退之后又走了一条新路：旧的 redo 支作废。
    history.commit(snap([node("a"), node("c")]));
    // 游标在末端 ⇒ canRedo 恒假，且旧支（[a,b]）不可再被取到：redo 直接 empty。
    expect(history.canRedo(snap([node("a"), node("c")]))).toBe(false);
    expect(history.redo(snap([node("a"), node("c")])).kind).toBe("empty");
    // 回到底部再重做，走的是**新**支（[a,c]），旧条目不会被路过。
    const backToBase = history.undo(snap([node("a"), node("c")]));
    expect(backToBase.kind).toBe("state");
    if (backToBase.kind === "state") {
      expect(backToBase.snapshot.nodes.map((n) => n.id)).toEqual(["a"]);
    }
    const forwardNew = history.redo(snap([node("a")]));
    expect(forwardNew.kind).toBe("state");
    if (forwardNew.kind === "state") {
      expect(forwardNew.snapshot.nodes.map((n) => n.id)).toEqual(["a", "c"]);
    }
  });

  it("undo 到更深处再 commit：游标仍在末端，canRedo 恒假、旧支不可达", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")]));
    history.commit(snap([node("a"), node("b")]));
    history.commit(snap([node("a"), node("b"), node("c")]));
    expect(history.undo(snap([node("a"), node("b"), node("c")])).kind).toBe("state");
    expect(history.undo(snap([node("a"), node("b")])).kind).toBe("state");
    // 两条旧 redo 条目（[a,b] 与 [a,b,c]）都该被新提交截断。
    history.commit(snap([node("a"), node("d")]));
    expect(history.canRedo(snap([node("a"), node("d")]))).toBe(false);
    expect(history.redo(snap([node("a"), node("d")])).kind).toBe("empty");
    // 只剩 [a] → [a,d] 一支：撤销回 [a]，不会路过 [a,b]／[a,b,c]。
    const back = history.undo(snap([node("a"), node("d")]));
    expect(back.kind).toBe("state");
    if (back.kind === "state") {
      expect(back.snapshot.nodes.map((n) => n.id)).toEqual(["a"]);
    }
    expect(history.undo(snap([node("a")])).kind).toBe("empty");
  });

  it("状态没变就不建条目（canArchive 那条）", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")]));
    expect(history.commit(snap([node("a")]))).toBe(false);
    expect(history.depth()).toBe(1);
    expect(history.canUndo(snap([node("a")]))).toBe(false);
  });

  it("空栈 undo/redo 是 empty（不是 blocked、不是抛）", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")]));
    expect(history.undo(snap([node("a")])).kind).toBe("empty");
    expect(history.redo(snap([node("a")])).kind).toBe("empty");
  });

  it("setCurrent 就地替换当前条目、**不**建条目（setState 同款）", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")]));
    history.commit(snap([node("a"), node("b")]));
    // 服务端/外部把当前态改了（多出来一个 c）：不建条目。
    const serverState = snap([node("a"), node("b"), node("c")]);
    history.setCurrent(serverState);
    expect(history.depth()).toBe(2);
    // undo 仍只回退一条（回到只有 a 的基线），redo 回到**被替换后的**当前条目（含 c）。
    const back = history.undo(serverState);
    expect(back.kind).toBe("state");
    if (back.kind === "state") expect(back.snapshot.nodes.map((n) => n.id)).toEqual(["a"]);
    const forward = history.redo(back.kind === "state" ? back.snapshot : serverState);
    expect(forward.kind).toBe("state");
    if (forward.kind === "state") expect(forward.snapshot.nodes.map((n) => n.id)).toEqual(["a", "b", "c"]);
  });

  it("进出都深拷贝：改输入/改返回值都碰不到栈里那份", () => {
    const history = new CanvasHistory();
    const live = snap([node("a")]);
    history.reset(live);
    history.commit(snap([node("a"), node("b")]));
    // ① 改"传入的那份"（模拟调用方原地改）
    live.nodes[0].position = { x: 99, y: 99 };
    const back = history.undo(snap([node("a"), node("b")]));
    if (back.kind === "state") {
      expect(back.snapshot.nodes[0].position).toEqual({ x: 0, y: 0 });
      // ② 改"拿回来的那份"
      back.snapshot.nodes[0].position = { x: -1, y: -1 };
    }
    const again = history.redo(back.kind === "state" ? back.snapshot : snap([]));
    expect(again.kind).toBe("state");
    if (again.kind === "state") expect(again.snapshot.nodes[0].position).toEqual({ x: 0, y: 0 });
  });

  it("入栈复制：commit 之后改传入对象，栈内条目不变", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")]));
    const committed = snap([node("a")]);
    committed.nodes[0] = { ...committed.nodes[0], position: { x: 5, y: 0 } };
    expect(history.commit(committed)).toBe(true);
    // 调用方继续原地改自己那份（拖动中的实时对象）。
    committed.nodes[0].position = { x: 99, y: 99 };
    expect(history.undo(snap([node("a")])).kind).toBe("state");
    // 栈里那条仍是提交当时的 5,0，不随入参漂移。
    const forward = history.redo(snap([node("a")]));
    expect(forward.kind).toBe("state");
    if (forward.kind === "state") {
      expect(forward.snapshot.nodes[0].position).toEqual({ x: 5, y: 0 });
    }
  });

  it("出栈复制：改 undo 返回的 entry0 之后，回读该条目仍是栈里的原值", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")])); // entry0：a 在 0,0
    const moved = snap([node("a")]);
    moved.nodes[0] = { ...moved.nodes[0], position: { x: 5, y: 0 } };
    history.commit(moved); // entry1：a 在 5,0
    const back = history.undo(moved);
    expect(back.kind).toBe("state");
    if (back.kind !== "state") return;
    expect(back.snapshot.nodes[0].position).toEqual({ x: 0, y: 0 });
    // 调用方把拿到的这份改掉（界面就地微调）。
    back.snapshot.nodes[0].position = { x: -1, y: -1 };
    // 回读同一来源：redo 到 entry1 再 undo 回 entry0，栈里那份没被改成 -1,-1。
    expect(history.redo(moved).kind).toBe("state");
    const again = history.undo(moved);
    expect(again.kind).toBe("state");
    if (again.kind === "state") {
      expect(again.snapshot.nodes[0].position).toEqual({ x: 0, y: 0 });
    }
  });
});

describe("闸：在途/保留节点挡住回卷（decideHistoryStep 逐条）", () => {
  const current = snap([node("g", "generating"), node("r", "recoverable_error"), node("n")]);

  it("在途节点会被这次回卷弄没 ⇒ blockReason generating", () => {
    const candidate = snap([node("n")]);
    expect(decideHistoryStep(current, candidate)).toEqual({ allow: false, blockReason: "generating" });
  });

  it("在途节点在候选里不再是在途（被降级）⇒ 同样挡", () => {
    const candidate = snap([node("g", "done"), node("n")]);
    expect(decideHistoryStep(current, candidate).allow).toBe(false);
  });

  it("在途节点原样还在 ⇒ 放行", () => {
    // 候选里两个受保护节点（在途 g ＋ 保留 r）都在、且都还受保护 ⇒ 过闸。
    const candidate = snap([node("g", "generating"), node("r", "recoverable_error"), node("n")]);
    expect(decideHistoryStep(current, candidate)).toEqual({ allow: true });
  });

  it("保留节点（recoverable_error / status_unknown）⇒ blockReason task_retained", () => {
    const candidate = snap([node("g", "generating"), node("n")]);
    expect(decideHistoryStep(current, candidate)).toEqual({ allow: false, blockReason: "task_retained" });
    const unknown = snap([node("g", "generating"), node("u", "status_unknown"), node("n")]);
    const candidate2 = snap([node("g", "generating"), node("n")]);
    expect(decideHistoryStep(unknown, candidate2)).toEqual({ allow: false, blockReason: "task_retained" });
  });

  it("候选为空 ⇒ 不挡、但也不许（empty 的下场）", () => {
    expect(decideHistoryStep(current, undefined)).toEqual({ allow: false });
  });

  it("undo 真跑：被挡时不许动指针，并且把理由交出来", () => {
    const history = new CanvasHistory();
    const base = snap([node("a")]);
    history.reset(base);
    const withGen = snap([node("a"), node("g", "generating")]);
    history.commit(withGen);
    const outcome = history.undo(withGen);
    expect(outcome).toEqual({ kind: "blocked", reason: "generating" });
    // 指针没动：还是在最新那条上（canRedo 假）。
    expect(history.canRedo(withGen)).toBe(false);
  });

  it("节点处于 loading（在途三态之一）时同样挡回卷", () => {
    const withLoading = snap([node("l", "loading"), node("n")]);
    const withoutLoading = snap([node("n")]);
    expect(decideHistoryStep(withLoading, withoutLoading)).toEqual({
      allow: false,
      blockReason: "generating",
    });
    // 真跑 undo：指针不动、理由交出来。
    const history = new CanvasHistory();
    history.reset(withoutLoading);
    history.commit(withLoading);
    expect(history.undo(withLoading)).toEqual({ kind: "blocked", reason: "generating" });
    expect(history.canRedo(withLoading)).toBe(false);
  });

  it("canUndo 与闸同源：被挡时 canUndo 假", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")]));
    const withGen = snap([node("a"), node("g", "generating")]);
    history.commit(withGen);
    expect(history.canUndo(withGen)).toBe(false);
  });
});

/** ★ S1／P-28（2026-10-19）：动作基线提交 `commitFromBase`——"外部写先到、用户动作后提交"
 * 那格去重现场的解法。三条件各自的牙（去掉任何一条都会红在下面某一格）：
 * - 动作前后同状态 ⇒ 不建条目（幂等 `reused:true`）；
 * - 当前条目已被 `setCurrent` 顶成动作后的那一份（帧/重读先套上）⇒ **先恢复基线再提交**
 *   ⇒ 栈读作 [基线, 动作后]（不恢复就是"同状态去重"，撤销栈空）；
 * - 当前条目还是基线（外部写没到）⇒ 走普通 `commit`。
 */
describe("commitFromBase（P-28：外部写先到时的动作提交）", () => {
  it("动作前后同状态 ⇒ 不建条目（reused 幂等不攒空条目）", () => {
    const history = new CanvasHistory();
    history.reset(snap([node("a")]));
    const same = snap([node("a")]);
    expect(history.commitFromBase(same, same)).toBe(false);
    expect(history.depth()).toBe(1);
  });

  it("当前条目被 setCurrent 顶成动作后 ⇒ 先恢复基线再提交（栈读作 [基线, 动作后]）", () => {
    const history = new CanvasHistory();
    const base = snap([node("a")]);
    const after = snap([node("a"), node("b")]);
    history.reset(base);
    history.setCurrent(after); // 帧/动作自己的重读先套上（就地替换、不建条目）
    expect(history.depth()).toBe(1);

    expect(history.commitFromBase(base, after)).toBe(true);
    expect(history.depth()).toBe(2);
    // 末跳：撤销回到"动作前"那一份（新卡消失）。
    expect(history.undo(after)).toEqual({ kind: "state", snapshot: base });
  });

  it("外部写没到（当前条目还是基线）⇒ 普通提交即可", () => {
    const history = new CanvasHistory();
    const base = snap([node("a")]);
    const after = snap([node("a"), node("b")]);
    history.reset(base);
    expect(history.commitFromBase(base, after)).toBe(true);
    expect(history.depth()).toBe(2);
    expect(history.undo(after)).toEqual({ kind: "state", snapshot: base });
  });
});
