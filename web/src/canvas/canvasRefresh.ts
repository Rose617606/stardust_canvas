/** 「再拉一次画布」的注入点 —— 轮询用它，**不新造第二条拉画布的口**。
 *
 * ⚠️ **这个文件里没有任何请求代码**（没有 URL、没有 fetch）：它只是一个**缝**，
 * 把画布文档那一层（`useCanvasDocument`，全仓唯一拉 `/api/canvas` 的地方）
 * 接到 React Flow 的节点组件上。群组节点是 React Flow 按 `nodeTypes` 表渲染的，
 * 拿不到 `CanvasView` 手里的 controller，所以只能走 context 注入
 * （与 `ExecuteGroupClient` / `TextContentClient` 同一条理由）。
 *
 * 契约（`CanvasDocumentController.refreshIfChanged` 满足它）：
 * - 回 `true` = 拉回来的那份与手里这份**内容不同**，且**新的已经套上**（节点/边已换）；
 * - 回 `false` = 内容一样，什么都没动；
 * - **抛** = 这一次没拉到（调用方数连续失败次数；画布状态、错误态都不许被它带歪）。
 *
 * Why 缺省是 `null`（而不是在这里现造一个客户端）：现造就会绕开 `App.tsx` 那份
 * 配置（网关基址、写者栅栏的两根头），两份配置一定会漂。没装 provider 时，
 * 群组节点退回"请手动刷新"那条老路（`GroupNode` 里那一支）——**降级，不是撒谎**。
 */

import { createContext, useContext } from "react";

/** 拉一次画布：`true` = 变了（且已套上）。失败要抛。 */
export type CanvasRefreshFn = () => Promise<boolean>;

const CanvasRefreshContext = createContext<CanvasRefreshFn | null>(null);

export const CanvasRefreshProvider = CanvasRefreshContext.Provider;

export function useCanvasRefresh(): CanvasRefreshFn | null {
  return useContext(CanvasRefreshContext);
}

// ── ★ P-327：跑组前的**落盘闸** ────────────────────────────────
//
// Why 另开一条缝，而不是让上面那个 `CanvasRefreshFn` 在保存失败时抛：
// `refreshIfChanged` 在**落盘失败**时回 `false`（"内容一样、什么都没动"的老语义，
// 轮询/盯表那几处按它继续走）——调用方拿不到"没存上"这个事实，只能把 `false`
// 当"可以跑"放行。P-327 真栈复验：造保存 409 `CANVAS_STALE_VERSION_REJECTED` 后
// `execute-group` 照发、prompt 里没有参考字号、卡片还显示"执行完成"。
//
// 本缝的契约只有两档，**没有第三种结局**：
// - **resolve** = 已确认盘上就是这一版（或本页压根没有未落盘的改动）；
// - **reject** = 没确认（保存失败 / 拉取失败）——调用方必须放弃 `execute-group`，
//   并把"还没能确认画布已落盘——稍后重试一次。"说给用户。
//
// 两条缝各管各的：上面那条（`CanvasRefreshFn`）继续给"跑完之后补拉一次画布"这类
// **不参与判定**的用途；跑组前的闸只认这一条。
export type CanvasRunGateFn = () => Promise<void>;

const CanvasRunGateContext = createContext<CanvasRunGateFn | null>(null);

export const CanvasRunGateProvider = CanvasRunGateContext.Provider;

/** 跑组前的落盘闸；`null` = 没装（调用方退回旧刷新缝，**降级不撒谎**）。 */
export function useCanvasRunGate(): CanvasRunGateFn | null {
  return useContext(CanvasRunGateContext);
}

// ── ★ P-124：建卡链的**只拉不落盘**刷新口 ──────────────────────
//
// Why 另开一条缝，而不是把上面那个 `CanvasRefreshFn` 加宽：
// 1. 上面那条的语义是"**先落盘再拉**"（`refreshIfChanged`），群组轮询（`GroupNode`）
//    依赖它把本地编辑先落盘；建卡链恰恰相反——服务端刚由建卡**路由**推进过版本，
//    客户端手里还是旧凭证，那一发全量 POST 必被 409 `CANVAS_STALE_VERSION_REJECTED`
//    拒（P-124 真机现场）。建卡链要的是 **GET-only**：一个请求都不许 POST。
// 2. 上面的 provider 值是**裸函数**，`GroupNode.test` 按函数形状注入；加宽它是
//    越界改别人的契约。这里另开一个可选 provider：装了就走新口，没装就明说
//    （`AddNodeMenu` 的"没有接上画布刷新通道"那一格），**降级不撒谎**。
//
// 判据四档：拉回来了／没变化／**确属本页有未保存改动 ⇒ 没套**（前提：不许把
// 服务端版套上吞掉用户的本地改动）／**没轮到**（代次过期、动作窗口）。这一档不许
// 调用方各自再判一遍——判据只住在 `useCanvasDocument` 的 `pullAfterCreate` 里。

/** 建卡之后那一拉的结局。四档**按原因分开**（M1）：
 * - `"changed"`／`"unchanged"`：拉回来了（套上／结构相同）；
 * - `"blocked-local-changes"`：**确属**本页有未保存改动 ⇒ 服务端版没套、本地保持原值；
 * - `"skipped"`：这一发**压根没轮到**（拉取代次被更新的一发抢先／动作窗口正开着）——
 *   不是"本地改动"，也不是"没变化"。调用方必须先用 `hasNode` 实判卡在不在屏上，
 *   在屏上按成功处理，否则给中性文案（不许冒充"本页有未保存改动"）。 */
export type CanvasPullAfterCreateOutcome =
  | "changed"
  | "unchanged"
  | "blocked-local-changes"
  | "skipped";

/** 建卡链需要的刷新口（比 `CanvasRefreshFn` 多三样：presence 兜底、409 上下文、重载出口）。 */
export interface CanvasCreateRefresh {
  /** GET-only 拉一次（**从不 POST**）。有未保存本地改动时不套服务端版。 */
  pull(): Promise<CanvasPullAfterCreateOutcome>;
  /** 图里**现在**有没有这个节点（读 refs）——广播先套上时 `pull` 会回 `"unchanged"`，
   *  卡在不在屏上以它为准，不以"这一发套没套"为准。 */
  hasNode(nodeId: string): boolean;
  /** 刚由本链建过卡（服务端版本已推进）⇒ 之后那一发陈旧 409 是**我们自己**推出来的，
   *  文案按这个上下文与"别的写入者"分流（不允许按 message 子串猜）。 */
  noteCardCreated(): void;
  /** 用户按「重新加载」：整份重读、以服务端版为准（会丢本地未保存改动——只由用户按）。 */
  reload(): Promise<void>;
}

const CanvasCreateRefreshContext = createContext<CanvasCreateRefresh | null>(null);

export const CanvasCreateRefreshProvider = CanvasCreateRefreshContext.Provider;

export function useCanvasCreateRefresh(): CanvasCreateRefresh | null {
  return useContext(CanvasCreateRefreshContext);
}
