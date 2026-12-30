/** 帧组节点 —— 最小可用版：带标签的容器框，子节点经 React Flow `parentId` 收进来。
 *
 * NodeResizer 与九宫格裁切 UI 本版不做（已记录在案）。
 * **不挂 Handle**——`isValidConnection` 已禁 group 端点，
 * 这里干脆不给连接点，两层防线同一方向。
 *
 * 「跑这一组」按钮：调 `POST /api/canvas/execute-group`
 * （传输面在 `./groupExecutionApi.ts`，契约与后端那条路由同源）。
 * ★ 发之前**先等落盘**（P-316）：后端读的是盘上快照，而连线/建组只改本地、要等
 * 80ms 防抖落盘——闸是跑组专用的 `confirmCanvasDurableForRun`（P-327：**保存失败
 * 会抛**，不许把"没存上"当"没变化"放行；见 `confirmCanvasDurable`）。
 *
 * ⚠️ **本版没有推送**（事件总线是空实现）——跑完怎么知道？靠**只读状态口**
 * （P-04 接缝网定案 A）：
 * `GET /api/canvas/execute-group/{executionId}/status`
 * （**本仓自定**；撤法＝删路由并把这里回退到"盯画布"）。
 *
 * 四条边界（逐条落实 plan 的 P-04 定案）：
 * ① **语义只到执行终态**：`completed` ＝**生成收口**成功（`run_layers` 的
 *    `outcome.ok` 来自引擎 `finish_workflow` 等 ComfyUI `/history` 完成；见
 *    `src/canvas/group_execution.py` 的 `run_layers`），**不是产物落画布**——
 *    所以完成文案只说「执行完成（产物落画布以画布更新为准）」，**不说「画布已更新」**；
 * ② **查不到 ≠ done**：404/410 折成 `status:"unknown"` ⇒ 显示「状态未知，请查画布」；
 * ③ **只读轮询**：本组件只查状态，**绝不重发 `execute-group`**；退避、终态即停、
 *    5xx 有限重试（连续 `GROUP_STATUS_POLL_MAX_FAILURES` 次收手）；
 * ④ **画布变化不是完成信号**：快子落画布时慢子可能仍在途，画布也可能被无关写者
 *    改动。终态成功后**补拉一次**画布只是为了让产物上屏，结论仍来自状态口。
 */

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import type { NodeProps } from "@xyflow/react";
import { Button } from "../components/ui/button";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import {
  ExecuteGroupError,
  useExecuteGroupClient,
  type ExecuteGroupResult,
  type GroupExecutionStatusSnapshot,
} from "./groupExecutionApi";
import { useCanvasRefresh, useCanvasRunGate } from "../canvas/canvasRefresh";
import { GROUP_RUN_POLL_MAX_MS } from "../canvas/constants";
import { groupFailureReasonCopy, plainFailureCopy } from "../canvas/errorCopy";

// ── 轮询参数（P-04）────────────────────────────────────────────────────
//
// 退避序列：1s → 2s → 4s → 8s 封顶。Why 退避：组跑可能十几分钟，固定 2 秒会白烧
// 请求；Why 有封顶：太慢会让"刚跑完"到"上屏"的延迟不可接受。
export const GROUP_STATUS_POLL_INITIAL_DELAY_MS = 1_000;
export const GROUP_STATUS_POLL_MAX_DELAY_MS = 8_000;
export const GROUP_STATUS_POLL_BACKOFF_FACTOR = 2;
// 连续查询失败几次收手。Why 是"连续"：中间成功一拍就清零——一次抖动不是事故。
// Why 要收手：本地服务挂了的时候不许无限轮询（同一条口径）。
export const GROUP_STATUS_POLL_MAX_FAILURES = 4;

/** `done` 态的来路；每一种的文案在 `describeResult` 里各说各的实话。 */
type DoneOutcome =
  /** 后端说这组没有可执行的节点——**什么都没启动**，不轮询。 */
  | "noop"
  /** started 却拿不到 executionId（防御性退路）：查不了状态，只能请用户看画布。 */
  | "started"
  /** 状态口说 succeeded（执行终态；产物是否已落画布另说）。 */
  | "done"
  /** 状态口说 failed（任一子失败，fail-fast）。 */
  | "failed"
  /** 404/410：重启/过期/从没记录 ⇒「状态未知，请查画布」，**绝不当 done**。 */
  | "unknown"
  /** 到 5 分钟上限仍在 running。 */
  | "poll-timeout"
  /** 连续查不到状态到数，主动收手。 */
  | "poll-failed";

/** 按钮的五态。Why 用判别联合而不是几个布尔：布尔能拼出"正在跑又显示失败"这类
 * 不存在的组合，渲染层就得每条分支自己防。 */
type RunState =
  | { kind: "idle" }
  /** 请求在飞（还不知道后端跑不跑得起来）。 */
  | { kind: "running" }
  /** 后端说"已开跑"，正在轮状态口。 */
  | { kind: "polling"; result: ExecuteGroupResult }
  | {
      kind: "done";
      outcome: DoneOutcome;
      result: ExecuteGroupResult;
      /** 状态口的那份终态快照；noop/started/unknown 时为 null（没有数就不许编）。 */
      status: GroupExecutionStatusSnapshot | null;
    }
  | { kind: "failed"; detail: string };

/** 读一个**可能缺席**的计数：形状闸（`readResult`）只钉住 `noop`/`executionId`/
 * `message`，计数字段缺席（或非数）时**不许拿 0 冒充**——0 是个具体断言
 * （"确实一个都没跑"），会把"不知道"说成"知道"。返回 `null` = 回执里没带这个数。 */
function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function skippedNote(result: ExecuteGroupResult): string {
  const skipped = numberOrNull(result.skipped?.nonExecutableCount);
  return skipped !== null && skipped > 0 ? `，跳过 ${skipped} 个不可执行的` : "";
}

/** 在途文案：**只报回执知道的事**（计数/层数缺席就照实说缺席）。
 *
 * 不接收状态口快照：在途期间组件没有保存每次轮询的 snapshot（轮询 effect 只
 * 在终态把 snapshot 交给 `describeResult`），所以这里**不显示**在途完成数——
 * 不给"已完成 N"这类会变旧或编造的数。 */
function describeProgress(result: ExecuteGroupResult): string {
  const nodes = numberOrNull(result.executableCount);
  const layers = numberOrNull(result.totalLayers);
  if (nodes === null || layers === null) {
    // 回执缺计数：不编「0 个节点 / 0 层」（那是"确实一个都没跑"的断言）。
    return `跑着呢 —— 已开跑（回执里没带计数），执行完成前请稍候${skippedNote(result)}。`;
  }
  return `跑着呢 —— 共 ${nodes} 个节点 / ${layers} 层${skippedNote(result)}。`;
}

/** 句末标点：原因句已自带收尾时不再补「。」（避免「。。」）。 */
const SENTENCE_END_PUNCTUATION: ReadonlySet<string> = new Set([
  "。",
  "！",
  "？",
  ".",
  "!",
  "?",
]);

/** 组跑失败原因 → 组卡上那一句（P-275 残留）。
 *
 * Why 走 `groupFailureReasonCopy` 而不是整句过 `failureReasonCopy`：后端 `error_message`
 * 已是用户面中文聚合句（`失败 N 个任务：<原因>；<原因>`），
 * **刻意保留全部去重原因**；逐条翻译才保得住兄弟原因不被吞。该函数同时摘掉
 * 「失败 N 个任务：」前缀——卡面已报「X 个节点失败」，不叠两层。
 *
 * Why 空原因返回空串、而不是「后端未给原因」：组卡这里没有原因就**什么都不追加**
 * （连「原因：」空壳都不出）——组卡的计数句本身已说清结果。
 * 聚合句前缀后没有任何原因（或全是空白）时同理：翻译结果为空 ⇒ 不追加。
 */
function describeRunFailureReason(errorMessage: string | null | undefined): string {
  const trimmed = (errorMessage ?? "").trim();
  if (trimmed === "") return "";
  const reason = groupFailureReasonCopy(trimmed);
  if (reason === "") return "";
  const end = SENTENCE_END_PUNCTUATION.has(reason.slice(-1)) ? "" : "。";
  return `原因：${reason}${end}`;
}

/** 收梢的人话提示。
 *
 * ★ P-04：`done` 的语义是「**执行**完成」，不是「画布已更新」——`completed` 是生成
 * 收口成功（引擎等 ComfyUI `/history` 完成），产物是否已回画布由画布更新决定。
 * 所以这一句里**不许**出现「画布已更新」，
 * 也不许出现「跑完了」（e2e 的 `FORBIDDEN_DONE_COPY` 在终态/在途两处都盯着）。
 */
function describeResult(
  result: ExecuteGroupResult,
  outcome: DoneOutcome,
  status: GroupExecutionStatusSnapshot | null,
): string {
  if (result.noop) {
    const totalChildren = numberOrNull(result.totalChildren);
    // `noop: true` 直接把"没有可执行的节点"钉成事实；缺的只是总数。而"空的"
    // （一个子节点都没有）是**更强**的断言，没数据不许说——退到只能说真话那句。
    if (totalChildren === null) {
      return `这一组没有可执行的节点${skippedNote(result)}。`;
    }
    if (totalChildren === 0) {
      return "这一组是空的 —— 没有可执行的节点。";
    }
    return `这一组没有可重新执行的节点（${totalChildren} 个子节点全被跳过）${skippedNote(result)}。`;
  }
  if (outcome === "done") {
    const completed = status?.completed ?? numberOrNull(result.executableCount);
    const succeededCopy =
      completed === null ? "执行完成" : `执行完成：${completed} 个节点成功`;
    return `${succeededCopy}。产物落画布以画布更新为准。`;
  }
  if (outcome === "failed") {
    const completed = status?.completed ?? 0;
    const failed = status?.failed ?? 0;
    const pending = status?.pending ?? 0;
    const pendingCopy = pending > 0 ? `，${pending} 个未执行` : "";
    // P-275 残留：状态口给了原因就把它接到计数后面（后端已说人话，见
    // `describeRunFailureReason`）；没给就只报计数，不编、不出空壳。
    return (
      `执行失败：${completed} 个节点成功，${failed} 个节点失败${pendingCopy}。` +
      describeRunFailureReason(status?.error_message) +
      "产物落画布以画布更新为准。"
    );
  }
  if (outcome === "unknown") {
    // 查不到是"不知道"，不是失败也不是完成——只给用户唯一能走的那条路。
    return "状态未知（执行记录已过期或服务重启）—— 请查画布确认结果。";
  }
  if (outcome === "poll-timeout") {
    return "还没跑完，稍后点画布底部中间的「画布工具」，再点「重载画布」看。";
  }
  if (outcome === "poll-failed") {
    return (
      `连续 ${GROUP_STATUS_POLL_MAX_FAILURES} 次没查到组状态，已停止盯着 —— ` +
      "稍后点画布底部中间的「画布工具」，再点「重载画布」看结果。"
    );
  }
  // 防御性退路：started 但拿不到 executionId（形状闸本该挡住，外部回执不可信）。
  return (
    "已开跑，但拿不到执行编号，没法查状态 —— " +
    "请点画布底部中间的「画布工具」，再点「重载画布」看结果。"
  );
}

function describeFailure(error: unknown): string {
  // ★ 体验条 #9（说人话）：失败文案走**唯一那份映射表**
  // （`canvas/errorCopy.ts`）——后端报错原始文本（`HTTP 400（unsupported-backend:minimax）本引擎只跑…`）
  // 不再上屏；兜底句照 `canvas.errors.technical`。
  // 原始错误文本仍留在异常对象/网络面板里，排障不走界面。
  if (error instanceof ExecuteGroupError) {
    // status 0 = 根本没到服务端（网络层抛的），不冒充 HTTP 状态（映射表里单独一句）。
    return `跑不起来：${plainFailureCopy({
      status: error.status,
      code: error.code,
      message: error.message,
    })}`;
  }
  return `跑不起来：${plainFailureCopy({
    message: error instanceof Error ? error.message : String(error),
  })}`;
}

/** 跑组前落盘闸失败时给用户的那一句。与 `CanvasView` 的 P-291 工具条入口**是同一句**
 * （两处是同一个闸的两种入口）。Why 不直说"保存失败"：`refreshIfChanged` 的失败可能是
 * 落盘被拒，也可能是紧随其后的 GET 没拉到——两种都不确定盘上是不是最新，说"没确认"
 * 才是实话。 */
const GROUP_RUN_FLUSH_UNCONFIRMED_DETAIL = "还没能确认画布已落盘——稍后重试一次。";

/** 跑组前「没确认落盘」的失败标记（与 `execute-group` 自己的失败分档取文案）。
 *
 * Why 用独立的错误类：外层那条 rejection 处理器同时接 `executeGroup` 的失败；两类
 * 失败的用户文案不同（一类"先别跑"，一类"跑不起来"），不能靠 message 猜。 */
class CanvasFlushUnconfirmedError extends Error {
  constructor() {
    super(GROUP_RUN_FLUSH_UNCONFIRMED_DETAIL);
    this.name = "CanvasFlushUnconfirmedError";
  }
}

/** 等「先落盘、再拉」结算（P-316）。**抛 = 没确认** ⇒ 调用方不许发 `execute-group`。
 *
 * ★ P-327：闸的两档由 `CanvasRunGateFn`（`confirmCanvasDurableForRun`）
 * 保证——resolve＝已确认落盘、reject＝没确认。**不许**再退回 `refreshIfChanged` 当闸：
 * 那条口在保存失败时回 `false`（"没变化"的老语义），会把"没存上"当"可以跑"放行
 * （真栈 409 现场：`execute-group` 照发、prompt 里没有参考字号）。没装新缝时才退回
 * 旧缝（降级，见 `handleRun` 里的注释）。
 *
 * 返回值（服务端版变没变）不参与判定：没有本地改动时它也照样该跑。 */
async function confirmCanvasDurable(gate: () => Promise<unknown>): Promise<void> {
  try {
    await gate();
  } catch (refreshError) {
    // 不静默（工程底线 7）：原始错误留痕，上屏只给人话。
    console.error("[canvas] 跑组前落盘确认失败：", refreshError);
    throw new CanvasFlushUnconfirmedError();
  }
}

/** 跑组提示条（三态共用一张皮）。
 *
 * ★ P-328：提示原来挂在组卡**卡内 body** 的左上角，而组内子卡是 React Flow
 * 的**兄弟节点**——`@xyflow/system` 的 `calculateChildXYZ` 把子卡 z 恒算成「父级 z + 1」
 * （`parentZ >= childZ ⇒ parentZ + 1`）⇒ 卡内任何一行字都可能被子卡盖住。真机现场：
 * DOM 在、样式正常、`elementFromPoint(中心)` 命中的却是子卡标题，截图里用户看不见。
 *
 * 修法只动版式：提示**浮到组卡上沿之外**（`bottom-full`，仍是这个节点 DOM 的一部分，
 * 不 portal——平移/缩放/拖拽天然跟随）。那里几何上不与子卡相交，层级问题从「抢 z-index」
 * 变成「不重叠」；组卡自己的标题/按钮一个像素不动，交互不被遮。
 *
 * 形/色照 `CanvasView` 的 `canvas-run-group-notice`（同一件事的另一个入口）——全是项目
 * token（`--popover` / `--border` / `--destructive`），不新造视觉。
 */
function GroupRunNotice({
  status,
  tone,
  role,
  children,
}: {
  /** 上屏的状态档（`data-run-status`，与既有用例/契约同值）。 */
  status: string;
  tone: "muted" | "danger";
  role: "status" | "alert";
  children: ReactNode;
}): ReactNode {
  return (
    <p
      className={`absolute bottom-full left-0 z-10 mb-2 max-w-[520px] rounded-lg border px-3 py-2 text-[13px] leading-[1.5] whitespace-pre-wrap break-words ${
        tone === "danger"
          ? "border-destructive/30 bg-destructive/10 text-destructive"
          : "border-border bg-popover text-muted-foreground"
      }`}
      data-testid="group-run-notice"
      data-run-status={status}
      role={role}
    >
      {children}
    </p>
  );
}

export function GroupNode({ id, data, selected }: NodeProps<CanvasFlowNode>) {
  const label = typeof data?.label === "string" && data.label.length > 0 ? data.label : "分组";
  const client = useExecuteGroupClient();
  const refreshCanvas = useCanvasRefresh();
  /** ★ P-327：跑组前的**落盘闸**（失败必须抛）——与"跑完之后补拉画布"那条刷新缝分开。 */
  const runGate = useCanvasRunGate();
  const [run, setRun] = useState<RunState>({ kind: "idle" });

  // 跑完回来时组件可能已经不在了（用户切走 / 重载）——照 `TextNode` 读盘那条
  // 同一手法，落地 state 之前先问一句"还在不在"。
  const aliveRef = useRef(true);
  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  // 那条缝的引用放 ref 里读：上层若没把引用钉住（useMemo），每渲染一个新函数会让
  // 盯表的 effect 重挂——表重启、连续失败计数清零，看着"没坏"其实行为变了。
  const refreshRef = useRef(refreshCanvas);
  useEffect(() => {
    refreshRef.current = refreshCanvas;
  }, [refreshCanvas]);
  // 落盘闸的引用同一条理由（引用不稳会让下一次点击拿到旧闭包）。
  const runGateRef = useRef(runGate);
  useEffect(() => {
    runGateRef.current = runGate;
  }, [runGate]);

  // 组 id 就是画布上这个节点的 id：后端拿它去文档里找那个 `type==="group"` 的节点
  // （`group_execution.py` 的 `CanvasGroupExecutor.execute`）。
  const handleRun = useCallback((): void => {
    setRun({ kind: "running" });
    // Why 包一层 `Promise.resolve().then`：注入进来的 client 若**同步抛**
    // （不是 async 实现），异常会穿出点击处理器把整棵树打崩——外部代码不可信，
    // 这一层把它压成一条失败提示。
    //
    // ★ P-316（真栈复现）：后端 `execute-group` 读的是**盘上快照**，而
    // 连线/建组只改本地、要等 80ms 防抖落盘。先跑后落盘 ⇒ 后端看不到刚连的边。
    // ★ P-327：闸用**跑组专用的落盘闸**（`confirmCanvasDurableForRun`：保存失败会抛），
    // 与 `CanvasView` 的 P-291 工具条入口同一条判据。没装新缝时才退回旧的刷新缝
    // （旧缝在保存失败时回 false——那条缝现在只用于"跑完之后补拉一次画布"；
    // `CanvasView` 两条缝都会装，生产路径不会落到这条退路上）；两条都没装就照旧直接发
    // （降级，不把按钮钉死）。
    void Promise.resolve()
      .then(async () => {
        const gate = runGateRef.current ?? refreshRef.current;
        if (gate !== null) await confirmCanvasDurable(gate);
      })
      .then(() => client.executeGroup(id))
      .then(
        (result) => {
          if (!aliveRef.current) return;
          // 只有"真开跑了"才起表：`noop` 什么都没启动；没有 executionId 时查不了状态。
          if (result.noop) {
            setRun({ kind: "done", outcome: "noop", result, status: null });
            return;
          }
          if (typeof result.executionId !== "string" || result.executionId === "") {
            setRun({ kind: "done", outcome: "started", result, status: null });
            return;
          }
          setRun({ kind: "polling", result });
        },
        (error: unknown) => {
          if (!aliveRef.current) return;
          setRun({
            kind: "failed",
            detail:
              error instanceof CanvasFlushUnconfirmedError
                ? error.message
                : describeFailure(error),
          });
        },
      );
  }, [client, id]);

  // ── 轮状态口（P-04）───────────────────────────────────────────────────
  //
  // Why 链式 setTimeout 而不是 setInterval：一轮没结算就发下一轮会在慢网下堆请求；
  // 链式保证**一次只有一发在飞**。
  // Why 第一拍等满一个间隔：后端刚回的就是"已开跑"，0 秒再查一次没有信息量。
  // ★ 这一段**只查**状态，绝不调 `executeGroup`（不双发）。
  useEffect(() => {
    if (run.kind !== "polling") return;
    const executionId = run.result.executionId;
    if (executionId === "") return; // 理论上到不了：`handleRun` 已经把这一支分走了

    const startedResult = run.result;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let consecutiveFailures = 0;
    let delay = GROUP_STATUS_POLL_INITIAL_DELAY_MS;
    const startedAtMs = Date.now();

    const finish = (
      outcome: DoneOutcome,
      status: GroupExecutionStatusSnapshot | null = null,
    ): void => {
      if (cancelled) return;
      // 终态成功时补拉一次画布，让产物上屏。它**不参与判定**：拉失败/没装这条缝
      // 都不改变"执行完成"这个结论（结论来自状态口）。
      if (outcome === "done") {
        const refresh = refreshRef.current;
        if (refresh !== null) {
          void Promise.resolve()
            .then(() => refresh())
            .catch(() => {
              // 画布拉不动不是执行失败；用户仍可从「画布工具」→「重载画布」再看。
            });
        }
      }
      setRun({ kind: "done", outcome, result: startedResult, status });
    };

    const tick = async (): Promise<void> => {
      if (cancelled) return; // 停了/卸载了：在飞的那一拍落地什么都不做
      let snapshot;
      try {
        snapshot = await client.getExecutionStatus(executionId);
      } catch {
        // 查不到**不当执行失败**报出去（执行可能好着呢，只是状态口暂时不可用）：
        // 只数"连续"次数；中间成功一拍就清零。到数才收手。
        consecutiveFailures += 1;
        if (consecutiveFailures >= GROUP_STATUS_POLL_MAX_FAILURES) {
          finish("poll-failed");
          return;
        }
        delay = Math.min(delay * GROUP_STATUS_POLL_BACKOFF_FACTOR, GROUP_STATUS_POLL_MAX_DELAY_MS);
        scheduleNext();
        return;
      }
      if (cancelled) return;
      if (snapshot.status === "unknown") {
        // 404/410：重启/过期。**绝不当 done**——这是"不知道"。
        finish("unknown");
        return;
      }
      consecutiveFailures = 0;
      if (snapshot.status === "succeeded") {
        finish("done", snapshot);
        return;
      }
      if (snapshot.status === "failed") {
        finish("failed", snapshot);
        return;
      }
      // running：到 5 分钟上限就收手（不无限轮询）。
      if (Date.now() - startedAtMs >= GROUP_RUN_POLL_MAX_MS) {
        finish("poll-timeout");
        return;
      }
      delay = Math.min(delay * GROUP_STATUS_POLL_BACKOFF_FACTOR, GROUP_STATUS_POLL_MAX_DELAY_MS);
      scheduleNext();
    };

    function scheduleNext(): void {
      timer = setTimeout(() => {
        void tick();
      }, delay);
    }

    scheduleNext();
    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
    };
  }, [run, client]);

  const busy = run.kind === "running" || run.kind === "polling";
  const buttonLabel =
    run.kind === "polling" ? "跑着呢" : run.kind === "running" ? "正在开跑…" : "跑这一组";

  return (
    // 组框皮（对样张 `.group-frame`）：**虚线**框（无 Handle）、12px 浮层档圆角、
    // 比卡面淡一档的底（`bg-card/40` ＝ 样张 `color-mix(card 36%, transparent)` 的工具类等价）。
    // 框线走 `--rule`（样张 `.group-frame` 即 `1.5px dashed var(--rule)`；曾用 --border
    // 近似，现已回改）。选中态同另两种节点（2px 橙信号）——它是节点，选中语言不分家。
    // `relative` 只给 P-328 的提示条当包含块（提示在 `bottom-full`，浮在卡外沿之上）。
    <div
      className={`relative flex h-full w-full flex-col rounded-lg border-[1.5px] border-dashed bg-card/40 ${
        selected ? "border-accent ring-1 ring-accent" : "border-rule"
      }`}
      data-testid="canvas-group-node"
    >
      <div className="flex flex-none items-center gap-2 px-2.5 py-2">
        {/* 运行中＝橙呼吸点（MASTER 第四节「唯一动画」；「跑这一组」的两态 busy 同一颗点）。 */}
        {busy ? (
          <span
            aria-hidden="true"
            className="size-2 flex-none rounded-full bg-accent animate-[canvas-run-pulse_2s_ease-out_infinite]"
          />
        ) : null}
        {/* `data-has-color-tag` 挂**标题这一格**而不是整行：低倍隐藏头部那条规则
            按这个钩子隐藏——先前组节点的"头部"只有标题，按钮在 body 里照常可见；
            这里把钩子钉在标题上，低倍行为与先前一致（按钮不被一起隐掉）。 */}
        <span
          className="min-w-0 flex-1 truncate text-[12px] font-semibold text-muted-foreground"
          data-has-color-tag="false"
          data-node-header-title
        >
          {label}
        </span>
        {/* `nodrag nopan nowheel`：按钮落在可拖拽的节点头上，不挂这三件套
            会在按下时被 React Flow 抢去做拖拽/平移（同 `NodeTagLabels`）。
            ★ UX-03：「跑这一组」是本区**主操作**（第 4.4 节），
            与媒体卡「生成」同走 primary 档（`lib/actionTiers.ts`），
            不再穿 ghost＋手写细边。 */}
        <Button
          type="button"
          data-action-tier="primary"
          variant="default"
          size="sm"
          className="nodrag nopan nowheel flex-none"
          data-testid="group-run-button"
          onClick={handleRun}
          disabled={busy}
        >
          {buttonLabel}
        </Button>
      </div>
      {/* P-328：提示条住在这里（组卡根节点），但**浮在卡外沿之上**——不再落进卡内
          被组内子卡盖住。三档语义/文案/属性不变，只换落点。 */}
      {run.kind === "polling" && (
        // 静态一句，**不做进度条/百分比**——只报回执里的节点/层总数；
        // 在途不显示状态口的完成/失败计数（快照只在终态交给 `describeResult`）。
        <GroupRunNotice status="running" tone="muted" role="status">
          {describeProgress(run.result)}
        </GroupRunNotice>
      )}
      {run.kind === "done" && (
        <GroupRunNotice
          status={run.outcome}
          tone={run.outcome === "failed" ? "danger" : "muted"}
          role={run.outcome === "failed" ? "alert" : "status"}
        >
          {describeResult(run.result, run.outcome, run.status)}
        </GroupRunNotice>
      )}
      {run.kind === "failed" && (
        // 失败＝状态红（状态四色独立于橙，MASTER 第 2.3 节）。
        <GroupRunNotice status="failed" tone="danger" role="alert">
          {run.detail}
        </GroupRunNotice>
      )}
    </div>
  );
}
