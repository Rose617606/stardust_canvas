/** 「跑这一组」按钮的用例 —— 组件挂在真 React Flow 环境里（`ReactFlowProvider`
 * 是库的挂载要求，不是被测对象）；**传输面注入假 client**（`ExecuteGroupClient`），
 * 被测的是按钮的接线与提示措辞。
 *
 * 契约（后端 `POST /api/canvas/execute-group`）：200 两条路（noop / started）；
 * 非 2xx 回 `{code, message}`。⚠️ 本版**没有推送**——started 的提示里必须带
 * "到哪看结果"这条路（画布底部中间的「画布工具」→「重载画布」），这条断言就是它的牙。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { GroupNode } from "./GroupNode";
import {
  GROUP_STATUS_POLL_BACKOFF_FACTOR,
  GROUP_STATUS_POLL_INITIAL_DELAY_MS,
  GROUP_STATUS_POLL_MAX_DELAY_MS,
  GROUP_STATUS_POLL_MAX_FAILURES,
} from "./GroupNode";
import {
  ExecuteGroupClientProvider,
  ExecuteGroupError,
  type ExecuteGroupClient,
  type ExecuteGroupResult,
  type GroupExecutionStatusResult,
} from "./groupExecutionApi";
import {
  CanvasRefreshProvider,
  CanvasRunGateProvider,
  type CanvasRefreshFn,
  type CanvasRunGateFn,
} from "../canvas/canvasRefresh";
import { GROUP_RUN_POLL_MAX_MS } from "../canvas/constants";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "g1",
    type: overrides.type ?? "group",
    data: overrides.data ?? {},
    selected: false,
    position: { x: 0, y: 0 },
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

/** 缺省的状态查询：一直 running（不用它做结论的用例不该被它绊倒）。
 *
 * Why 用 Partial 再补默认：绝大多数用例只关心「跑这一组」那一条线；状态口的
 * 形状由 `groupExecutionApi.test.ts` 与本节后半段的专门用例钉。 */
const DEFAULT_STATUS: GroupExecutionStatusResult = {
  status: "running",
  completed: 0,
  failed: 0,
  pending: 3,
  error_message: null,
};

function renderGroup(
  client: Partial<ExecuteGroupClient>,
  overrides: Partial<CanvasFlowNode> = {},
  refresh: CanvasRefreshFn | null = null,
  runGate: CanvasRunGateFn | null = null,
): void {
  const fullClient: ExecuteGroupClient = {
    executeGroup: vi.fn(async () => STARTED),
    getExecutionStatus: vi.fn(async () => DEFAULT_STATUS),
    ...client,
  };
  const node = (
    <ExecuteGroupClientProvider value={fullClient}>
      <GroupNode {...nodeProps(overrides)} />
    </ExecuteGroupClientProvider>
  );
  const withRefresh =
    refresh === null ? node : <CanvasRefreshProvider value={refresh}>{node}</CanvasRefreshProvider>;
  // ★ P-327：跑组前的**落盘闸**是另一条缝（失败必须抛）——两处都装时它优先。
  const withRunGate =
    runGate === null ? withRefresh : <CanvasRunGateProvider value={runGate}>{withRefresh}</CanvasRunGateProvider>;
  render(<ReactFlowProvider>{withRunGate}</ReactFlowProvider>);
}

/** 冲干净微任务链：按钮那条 `Promise.resolve().then(...).then(...)` 有两跳。 */
async function flushAsync(): Promise<void> {
  await act(async () => {
    for (let index = 0; index < 5; index += 1) await Promise.resolve();
  });
}

async function clickRun(): Promise<void> {
  fireEvent.click(screen.getByTestId("group-run-button"));
  await flushAsync();
}

interface Deferred {
  promise: Promise<ExecuteGroupResult>;
  resolve: (value: ExecuteGroupResult) => void;
}

function deferredResult(): Deferred {
  let resolve!: (value: ExecuteGroupResult) => void;
  const promise = new Promise<ExecuteGroupResult>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

const STARTED: ExecuteGroupResult = {
  executionId: "exec-1",
  totalLayers: 2,
  executableCount: 3,
  totalChildren: 5,
  skipped: { nonExecutableCount: 2 },
  message: "started",
  noop: false,
};

const NOOP_EMPTY: ExecuteGroupResult = {
  executionId: "exec-2",
  totalLayers: 0,
  executableCount: 0,
  totalChildren: 0,
  skipped: { nonExecutableCount: 0 },
  message: "empty",
  noop: true,
};

describe("GroupNode · 跑这一组", () => {
  it("卡片上有一个「跑这一组」按钮", () => {
    renderGroup({ executeGroup: vi.fn() });
    const button = screen.getByTestId("group-run-button");
    expect(button).toBeInTheDocument();
    expect(button).toHaveTextContent("跑这一组");
    expect(button).not.toBeDisabled();
  });

  it("按钮挂 `nodrag nopan nowheel`（在可拖拽的节点头上，不挂会被 React Flow 抢走按下）", () => {
    renderGroup({ executeGroup: vi.fn() });
    const button = screen.getByTestId("group-run-button");
    for (const className of ["nodrag", "nopan", "nowheel"]) {
      expect(button).toHaveClass(className);
    }
  });

  it("点击：拿**节点 id 当 groupId** 调一次（后端按它去文档里找 group 节点）", async () => {
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, { id: "group-7" });

    await clickRun();

    expect(executeGroup).toHaveBeenCalledTimes(1);
    expect(executeGroup).toHaveBeenCalledWith("group-7");
  });

  it("在跑：按钮禁用、文案变「正在开跑…」；started 之后转「跑着呢」继续禁用", async () => {
    const pending = deferredResult();
    const executeGroup = vi.fn(() => pending.promise);
    renderGroup({ executeGroup });

    fireEvent.click(screen.getByTestId("group-run-button"));
    await flushAsync();
    const button = screen.getByTestId("group-run-button");
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("正在开跑…");

    await act(async () => {
      pending.resolve(STARTED);
    });
    await flushAsync();

    // P-04：started 只是「已开跑」，状态口没到终态之前不许把按钮放开。
    expect(screen.getByTestId("group-run-button")).toBeDisabled();
    expect(screen.getByTestId("group-run-button")).toHaveTextContent("跑着呢");
  });

  it("在跑期间连点：第二次不进（禁用就是这层闸）", async () => {
    const pending = deferredResult();
    const executeGroup = vi.fn(() => pending.promise);
    renderGroup({ executeGroup });

    fireEvent.click(screen.getByTestId("group-run-button"));
    await flushAsync();
    fireEvent.click(screen.getByTestId("group-run-button"));
    await flushAsync();

    expect(executeGroup).toHaveBeenCalledTimes(1);
  });

  it("started：转「跑着呢」，带计数，且不许说「画布已更新」", async () => {
    renderGroup({ executeGroup: vi.fn(async () => STARTED) });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveAttribute("data-run-status", "running");
    expect(notice).toHaveTextContent("跑着呢");
    expect(notice).toHaveTextContent("3 个节点 / 2 层");
    expect(notice).toHaveTextContent("跳过 2 个");
    expect(notice).not.toHaveTextContent("画布已更新");
    expect(notice).not.toHaveTextContent("跑完了");
  });

  it("noop（空组）：提示说清「没跑」，不冒充已开跑", async () => {
    renderGroup({ executeGroup: vi.fn(async () => NOOP_EMPTY) });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveAttribute("data-run-status", "noop");
    expect(notice).toHaveTextContent("空的");
    expect(notice).not.toHaveTextContent("已开跑");
  });

  it("noop（子节点全被跳过）：提示带上总数", async () => {
    const noopWithChildren: ExecuteGroupResult = {
      ...NOOP_EMPTY,
      totalChildren: 4,
      skipped: { nonExecutableCount: 4 },
    };
    renderGroup({ executeGroup: vi.fn(async () => noopWithChildren) });

    await clickRun();

    expect(screen.getByTestId("group-run-notice")).toHaveTextContent("4 个子节点全被跳过");
  });

  // ── 回执缺计数：**不许拿 0 冒充**（形状闸只钉 noop/executionId/message）──────
  //
  // 0 是个具体断言（"确实一个都没跑"）。把"不知道"渲染成"0 个节点 / 0 层"会让用户
  // 以为按钮没生效；判成失败（"跑不起来"）更假——200 + `noop: false` 是"后端已开跑"
  // 的确证。选的是第三条路：**停止断言没有的数**。

  it("started 但回执缺计数：说「没带计数」，不编「0 个节点 / 0 层」", async () => {
    const countLess = {
      executionId: "exec-9",
      message: "started",
      noop: false,
    } as unknown as ExecuteGroupResult;
    renderGroup({ executeGroup: vi.fn(async () => countLess) });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveAttribute("data-run-status", "running");
    expect(notice).toHaveTextContent("跑着呢");
    expect(notice).toHaveTextContent("没带计数");
    expect(notice).not.toHaveTextContent("个节点");
    expect(notice).not.toHaveTextContent("跳过");
    expect(notice).not.toHaveTextContent("画布已更新");
  });

  it("started 但计数是非数（字符串）：同样不冒充数字", async () => {
    const stringyLayers = { ...STARTED, totalLayers: "2" } as unknown as ExecuteGroupResult;
    renderGroup({ executeGroup: vi.fn(async () => stringyLayers) });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveTextContent("没带计数");
    expect(notice).not.toHaveTextContent("3 个节点");
    expect(notice).not.toHaveTextContent("2 层");
  });

  it("noop 但回执缺 totalChildren：不猜「空的」，只说「没有可执行的节点」", async () => {
    const countLess = {
      executionId: "exec-10",
      message: "empty",
      noop: true,
    } as unknown as ExecuteGroupResult;
    renderGroup({ executeGroup: vi.fn(async () => countLess) });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveAttribute("data-run-status", "noop");
    // `noop: true` 直接把"没有可执行的节点"钉成事实；缺的只是总数，
    // 而"空的"（一个子节点都没有）是**更强**的断言，没数据不许说。
    expect(notice).toHaveTextContent("没有可执行的节点");
    expect(notice).not.toHaveTextContent("空的");
    expect(notice).not.toHaveTextContent("已开跑");
  });

  // ★ 订正（2026-10-10 夜班 A2·体验条 #9）：失败文案改走 `canvas/errorCopy.ts` 的映射表
  // （用户判"接（说人话）"＋兜底句照 `canvas.errors.technical`；订正 2026-10-14：原写 `G:` 指网关、grep 零命中——该句在渲染端同文）——
  // 原先这三条钉的是"后端原话直出"（HTTP 状态码／业务码／引擎原句），按新契约重钉：
  // **界面不再出现 HTTP 码／业务码／后端原话**，只出现那句人话。
  it("失败（400 + 业务码）：进失败态，界面只说人话（不再直出状态码与业务码）", async () => {
    const executeGroup = vi.fn(async () => {
      throw new ExecuteGroupError(400, "INVALID_REQUEST", "Group node not found: g1");
    });
    renderGroup({ executeGroup });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveAttribute("data-run-status", "failed");
    expect(notice).toHaveTextContent("跑不起来：");
    expect(notice).toHaveTextContent("生成服务异常，请重试；如果仍失败，请反馈问题。");
    expect(notice).not.toHaveTextContent("HTTP");
    expect(notice).not.toHaveTextContent("INVALID_REQUEST");
    expect(notice).not.toHaveTextContent("Group node not found");
  });

  it("失败（网络层，status 0）：说「连不上本地服务」，不冒充 HTTP 状态", async () => {
    const executeGroup = vi.fn(async () => {
      throw new ExecuteGroupError(0, undefined, "execute group failed: Failed to fetch");
    });
    renderGroup({ executeGroup });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice).not.toHaveTextContent("HTTP");
    expect(notice).toHaveTextContent("连不上本地服务");
    expect(notice).not.toHaveTextContent("Failed to fetch");
  });

  it("★ 引擎不匹配（后端原话里带 unsupported-backend: 标记）：翻成「当前引擎上跑不了」", async () => {
    const executeGroup = vi.fn(async () => {
      throw new ExecuteGroupError(
        500,
        "INTERNAL_ERROR",
        "unsupported-backend:minimax 本引擎只跑 'comfyui' 后端，这张载荷要的是 'minimax'——不许猜",
      );
    });
    renderGroup({ executeGroup });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveTextContent("当前引擎上跑不了");
    expect(notice).not.toHaveTextContent("unsupported-backend");
    expect(notice).not.toHaveTextContent("本引擎只跑");
  });

  it("client 同步抛（第三方客户端不可信）：不崩，照样出一条人话失败提示", async () => {
    const executeGroup = vi.fn(() => {
      throw new Error("sync boom");
    });
    renderGroup({ executeGroup: executeGroup as unknown as ExecuteGroupClient["executeGroup"] });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveTextContent("跑不起来：");
    expect(notice).toHaveTextContent("生成服务异常，请重试；如果仍失败，请反馈问题。");
    expect(notice).not.toHaveTextContent("sync boom");
  });

  it("失败之后还能再点一次（状态可重入）", async () => {
    const executeGroup = vi
      .fn<ExecuteGroupClient["executeGroup"]>()
      .mockRejectedValueOnce(new ExecuteGroupError(400, "INVALID_REQUEST", "nope"))
      .mockResolvedValueOnce(STARTED);
    renderGroup({ executeGroup });

    await clickRun();
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "failed");

    await clickRun();
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "running");
    expect(executeGroup).toHaveBeenCalledTimes(2);
  });

  it("跑完时组件已经卸载：不炸（落地 state 前先问一句「还在不在」）", async () => {
    const pending = deferredResult();
    renderGroup({ executeGroup: vi.fn(() => pending.promise) });

    fireEvent.click(screen.getByTestId("group-run-button"));
    await flushAsync();
    cleanup();

    await act(async () => {
      pending.resolve(STARTED);
    });
    await flushAsync();

    expect(screen.queryByTestId("group-run-button")).toBeNull();
  });
});
// ── P-316：跑组前先等落盘（真栈复现 2026-10-28）────────────────────────
//
// 现场：刚连的边还在 80ms 防抖窗里，点「跑这一组」直接发 `execute-group`——后端
// 读的是**盘上快照**，快照里没有那条边，跑的就是"没连上"的组。闸是既有的
// `refreshIfChanged`（先 `buildAndEnqueue` ＋ `flushAsync`、再 GET），与
// `CanvasView` 的 P-291 工具条入口同一发。本组用例钉的是**次序**：
// refresh 不结算 ⇒ execute 一次都不许发；结算 ⇒ 恰好一次；刷新失败 ⇒ 0 次
// 且说人话（不静默）；回 false（没有本地改动）⇒ 照常发。

interface RefreshDeferred {
  promise: Promise<boolean>;
  resolve: (value: boolean) => void;
  reject: (error: unknown) => void;
}

function deferredRefresh(): RefreshDeferred {
  let resolve!: (value: boolean) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<boolean>((settle, fail) => {
    resolve = settle;
    reject = fail;
  });
  return { promise, resolve, reject };
}

describe("GroupNode · 跑组前先等落盘（P-316）", () => {
  it("refresh 未结算 ⇒ executeGroup 一次都不发（按钮保持「正在开跑…」）", async () => {
    const pendingRefresh = deferredRefresh();
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, {}, vi.fn(() => pendingRefresh.promise));

    fireEvent.click(screen.getByTestId("group-run-button"));
    await flushAsync();

    expect(executeGroup).not.toHaveBeenCalled();
    const button = screen.getByTestId("group-run-button");
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("正在开跑…");
  });

  it("refresh 结算之后才 execute：次序 refresh → execute，且恰好一次（P-316 的牙）", async () => {
    const order: string[] = [];
    const pendingRefresh = deferredRefresh();
    const refresh = vi.fn(() => {
      order.push("refresh");
      return pendingRefresh.promise;
    });
    const executeGroup = vi.fn(async () => {
      order.push("execute");
      return STARTED;
    });
    renderGroup({ executeGroup }, {}, refresh);

    await clickRun();
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(executeGroup).not.toHaveBeenCalled();

    await act(async () => {
      pendingRefresh.resolve(false);
    });
    await flushAsync();

    expect(order).toEqual(["refresh", "execute"]);
    expect(executeGroup).toHaveBeenCalledTimes(1);
    expect(executeGroup).toHaveBeenCalledWith("g1");
  });

  it("refresh 返回 false（没有本地改动）⇒ 照常跑", async () => {
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, {}, vi.fn(async () => false));

    await clickRun();

    expect(executeGroup).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "running");
  });

  it("refresh 返回 true（套上了服务端版）⇒ 照常跑", async () => {
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, {}, vi.fn(async () => true));

    await clickRun();

    expect(executeGroup).toHaveBeenCalledTimes(1);
  });

  it("refresh 抛错 ⇒ execute 0 次、说人话「还没能确认画布已落盘」，且不静默", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, {}, vi.fn(async () => {
      throw new Error("save boom");
    }));

    await clickRun();

    expect(executeGroup).not.toHaveBeenCalled();
    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveAttribute("data-run-status", "failed");
    expect(notice).toHaveTextContent("还没能确认画布已落盘——稍后重试一次。");
    // 原始错误不上屏（排障走 console 与网络面板），但**必须留痕**（工程底线 7）。
    expect(notice).not.toHaveTextContent("save boom");
    expect(consoleError).toHaveBeenCalledWith(
      "[canvas] 跑组前落盘确认失败：",
      expect.any(Error),
    );
    expect(screen.getByTestId("group-run-button")).not.toBeDisabled();
  });

  it("refresh 抛错之后重试：闸不粘死，再点一次能跑起来", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const refresh = vi
      .fn<CanvasRefreshFn>()
      .mockRejectedValueOnce(new Error("save boom"))
      .mockResolvedValueOnce(false);
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, {}, refresh);

    await clickRun();
    expect(executeGroup).not.toHaveBeenCalled();
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "failed");

    await clickRun();
    expect(executeGroup).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "running");
  });

  it("refresh 抛错 ⇒ 不起状态口（没发 execute 就不查 executionId）", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const getExecutionStatus = vi.fn(async () => DEFAULT_STATUS);
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup(
      { executeGroup, getExecutionStatus },
      {},
      vi.fn(async () => {
        throw new Error("save boom");
      }),
    );

    await clickRun();

    expect(getExecutionStatus).not.toHaveBeenCalled();
    expect(screen.queryByTestId("group-run-notice")).toHaveAttribute("data-run-status", "failed");
  });

  it("没装 refresh 缝 ⇒ 照旧直接发（降级，不把按钮钉死）", async () => {
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }); // refresh 缺省 null

    await clickRun();

    expect(executeGroup).toHaveBeenCalledTimes(1);
  });
});

// ── ★ P-327（2026-10-28）：跑组前的落盘闸（失败 ⇒ 不许发 execute-group）──────
//
// 现场（e1/2c 真栈复验）：造保存 409 `CANVAS_STALE_VERSION_REJECTED` 后，
// `execute-group` 仍发 200、prompt 里没有参考字号——因为组卡入口只 catch 抛，
// 而旧刷新缝在保存失败时回 false（"没变化"），于是被当成"可以跑"放行。
// 新缝（`CanvasRunGateFn`）只有两档：resolve＝已确认落盘；reject＝没确认。
describe("GroupNode · 跑组前的落盘闸（P-327）", () => {
  it("落盘闸 reject（保存/拉取没成功）⇒ execute 0 次、上屏「还没能确认画布已落盘」", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, {}, null, vi.fn(async () => {
      throw new Error("save failed: CANVAS_STALE_VERSION_REJECTED");
    }));

    await clickRun();

    expect(executeGroup).not.toHaveBeenCalled();
    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveAttribute("data-run-status", "failed");
    expect(notice).toHaveTextContent("还没能确认画布已落盘——稍后重试一次。");
    // 原始错误不上屏，但必须留痕（工程底线 7）。
    expect(notice).not.toHaveTextContent("CANVAS_STALE_VERSION_REJECTED");
    expect(consoleError).toHaveBeenCalledWith(
      "[canvas] 跑组前落盘确认失败：",
      expect.any(Error),
    );
  });

  it("落盘闸 resolve ⇒ execute 恰好 1 次（主路径不误伤）", async () => {
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, {}, null, vi.fn(async () => undefined));

    await clickRun();

    expect(executeGroup).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "running");
  });

  it("两条缝都装 ⇒ 只认落盘闸（旧刷新缝一次都不调）", async () => {
    const refresh = vi.fn<CanvasRefreshFn>(async () => {
      // 旧缝"保存失败＝回 false"的那种现场：如果跑组闸误用了它，execute 就会被放行。
      return false;
    });
    const runGate = vi.fn<CanvasRunGateFn>(async () => {
      throw new Error("save failed");
    });
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, {}, refresh, runGate);

    await clickRun();

    expect(runGate).toHaveBeenCalledTimes(1);
    expect(refresh).not.toHaveBeenCalled();
    expect(executeGroup).not.toHaveBeenCalled();
  });

  it("落盘闸 reject 之后重试：闸不粘死，再点一次能跑起来", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const runGate = vi
      .fn<CanvasRunGateFn>()
      .mockRejectedValueOnce(new Error("save failed"))
      .mockResolvedValueOnce(undefined);
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup }, {}, null, runGate);

    await clickRun();
    expect(executeGroup).not.toHaveBeenCalled();
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "failed");

    await clickRun();
    expect(executeGroup).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "running");
  });
});

// ── ★ P-328（2026-10-28）：跑组提示的落点（不许再落进卡内 body）──────────────
//
// 现场：提示原来在组卡**卡内**左上，而组内子卡是 React Flow 的兄弟节点——`@xyflow/system`
// 的 `calculateChildXYZ` 把子卡 z 恒算成「父级 z + 1」⇒ 卡内任何一行字都可能被子卡盖住。
// 真机读数：DOM 在、样式正常，`elementFromPoint(notice 中心)` 命中的是子卡标题。
//
// 判据拆两层：①几何「不重叠」只能在真机验（jsdom 不做布局，不硬造布局牙）；
// ②这里钉住**落点契约**——提示是组卡根节点的直接子元素，且浮在卡上沿之外
//（`absolute` ＋ `bottom-full`）。卡内 body 静态行内那套两条都不成立。
describe("GroupNode · 跑组提示的落点（P-328）", () => {
  it("失败提示挂在组卡根节点上、浮在卡外沿（不再落进卡内 body）", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    renderGroup({ executeGroup: vi.fn(async () => STARTED) }, {}, null, vi.fn(async () => {
      throw new Error("save failed");
    }));

    await clickRun();

    const card = screen.getByTestId("canvas-group-node");
    const notice = screen.getByTestId("group-run-notice");
    // 直接子元素：卡内 body（`div.flex.min-h-0.flex-1…`）那一套不成立。
    expect(notice.parentElement).toBe(card);
    // 浮在卡上沿之外：子卡从卡内/卡上沿往下走，够不到这条浮条（见模块头的几何理由）。
    expect(notice.className).toContain("absolute");
    expect(notice.className).toContain("bottom-full");
    // 组卡外壳是它的包含块。
    expect(card.className).toContain("relative");
  });

  it("在途提示走同一条浮条（三档共用一个落点）", async () => {
    const executeGroup = vi.fn(async () => STARTED);
    renderGroup({ executeGroup });

    await clickRun();

    const notice = screen.getByTestId("group-run-notice");
    expect(notice.parentElement).toBe(screen.getByTestId("canvas-group-node"));
    expect(notice.className).toContain("bottom-full");
  });
});

// ── 轮询：点完「跑这一组」之后怎么知道真跑完（P-04）─────────────────────
//
// 数据源＝**按 executionId 的只读状态口**（`GET /api/canvas/execute-group/{id}/status`，
// 我方自定路由）。画布变化**不再是完成信号**：快子落画布时慢子可能仍在途，
// 画布也可能被无关写者改动。停止条件三条：①状态口到终态（succeeded/failed）；
// ②查不到（404/410，client 折成 `status:"unknown"`）⇒「状态未知」；③连续查失败到数。
//
// ★ 全程假定时器（真等 1 秒 × N 拍不现实）。`getExecutionStatus` 是注入的假 client；
// `refresh` 只在**终态成功后补拉一次画布**，不参与判定。

describe("GroupNode · 跑完怎么知道（状态口轮询）", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  /** 冲干净请求那一跳的微任务链（不推进任何定时器）。 */
  async function settle(): Promise<void> {
    await act(async () => {
      for (let index = 0; index < 5; index += 1) await Promise.resolve();
    });
  }

  /** 推进 `ms` 毫秒：期间到点的定时器与它们接着排的微任务一起跑完。 */
  async function advance(ms: number): Promise<void> {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
      for (let index = 0; index < 5; index += 1) await Promise.resolve();
    });
  }

  async function clickRunAndSettle(): Promise<void> {
    fireEvent.click(screen.getByTestId("group-run-button"));
    await settle();
  }

  /** 按顺序给状态口排返回值；排完的后续调用一律回 running。 */
  function statusClient(statuses: Array<GroupExecutionStatusResult | Error>) {
    const getExecutionStatus = vi.fn();
    for (const item of statuses) {
      if (item instanceof Error) getExecutionStatus.mockRejectedValueOnce(item);
      else getExecutionStatus.mockResolvedValueOnce(item);
    }
    getExecutionStatus.mockResolvedValue(DEFAULT_STATUS);
    return { executeGroup: vi.fn(async () => STARTED), getExecutionStatus };
  }

  function notice() {
    return screen.getByTestId("group-run-notice");
  }

  it("已开跑 ⇒ 起状态口：按钮禁用、写 running；第一拍在一个初始间隔之后", async () => {
    const client = statusClient([]);
    renderGroup(client);

    await clickRunAndSettle();

    const button = screen.getByTestId("group-run-button");
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("跑着呢");
    expect(notice()).toHaveAttribute("data-run-status", "running");
    // ★ 不是立刻查：后端刚回的就是「已开跑」，0 秒再查一次没有信息量。
    expect(client.getExecutionStatus).not.toHaveBeenCalled();

    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(1);
  });

  it("退避：1s → 2s → 4s → 8s 封顶（不无限增长、不并发）", async () => {
    const client = statusClient([]);
    renderGroup(client);
    await clickRunAndSettle();

    const delays = [
      GROUP_STATUS_POLL_INITIAL_DELAY_MS,
      GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR,
      GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR ** 2,
      GROUP_STATUS_POLL_MAX_DELAY_MS,
      GROUP_STATUS_POLL_MAX_DELAY_MS,
    ];
    for (const [index, delay] of delays.entries()) {
      await advance(delay);
      expect(client.getExecutionStatus).toHaveBeenCalledTimes(index + 1);
    }
  });

  it("★ 画布变了也不许收梢：状态未到终态就继续 running（P-04 的牙）", async () => {
    const refresh = vi.fn(async () => true);
    const client = statusClient([
      { status: "running", completed: 1, failed: 0, pending: 1, error_message: null },
      { status: "running", completed: 1, failed: 0, pending: 1, error_message: null },
      { status: "succeeded", completed: 2, failed: 0, pending: 0, error_message: null },
    ]);
    renderGroup(client, {}, refresh);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR);

    // ★ P-316 起，点击那一刻会先走一次「跑前落盘闸」（同一发 refresh），这是**发请求前**
    // 的一次，不是完成信号；下面的牙数的是"它之后还会不会**再**因画布变化去拉"。
    const callsAfterRunStarted = refresh.mock.calls.length;
    expect(callsAfterRunStarted).toBe(1);

    expect(notice()).toHaveAttribute("data-run-status", "running");
    expect(notice()).not.toHaveTextContent("画布已更新");
    expect(notice()).not.toHaveTextContent("跑完了");
    // 画布变化本身不是完成信号：终态之前不许**再**去拉画布。
    expect(refresh).toHaveBeenCalledTimes(callsAfterRunStarted);

    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR ** 2);

    expect(notice()).toHaveAttribute("data-run-status", "done");
    // 终态成功后补拉一次画布（让产物上屏），但结论来自状态口。
    expect(refresh).toHaveBeenCalledTimes(callsAfterRunStarted + 1);
  });

  it("succeeded ⇒ done；文案「执行完成（产物落画布以画布更新为准）」，不说「画布已更新」「跑完了」", async () => {
    const client = statusClient([
      { status: "succeeded", completed: 3, failed: 0, pending: 0, error_message: null },
    ]);
    renderGroup(client, {}, vi.fn(async () => false));

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    expect(notice()).toHaveAttribute("data-run-status", "done");
    expect(notice()).toHaveTextContent("执行完成");
    expect(notice()).toHaveTextContent("3 个节点成功");
    expect(notice()).toHaveTextContent("产物落画布以画布更新为准");
    expect(notice()).not.toHaveTextContent("画布已更新");
    expect(notice()).not.toHaveTextContent("跑完了");
    expect(screen.getByTestId("group-run-button")).not.toBeDisabled();

    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * 20);
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(1); // 终态即停
  });

  it("failed ⇒ failed：任一子失败不许冒充完成", async () => {
    const client = statusClient([
      { status: "failed", completed: 1, failed: 1, pending: 0, error_message: null },
    ]);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    expect(notice()).toHaveAttribute("data-run-status", "failed");
    expect(notice()).toHaveTextContent("执行失败");
    expect(notice()).toHaveTextContent("1 个节点成功");
    expect(notice()).toHaveTextContent("1 个节点失败");
    expect(notice()).not.toHaveTextContent("跑完了");
    expect(screen.getByTestId("group-run-button")).not.toBeDisabled();

    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * 20);
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(1);
  });

  // ── P-275 残留（2026-11-04）：组跑失败后，组卡必须能读到**具体原因** ──────
  //
  // 后端 `c0aadec0` 已把状态口的 `error_message` 说成人话（用户面中文），
  // 但组卡的 `describeResult` 只拼计数、把这句原因丢掉了——用户只看到"1 个节点失败"，
  // 读不到为什么。三条牙：①有原因 ⇒ 原始文案上屏；②没原因/只有空白 ⇒ 不许出现「原因：」空壳；
  // ③长原因不许被截断，容器必须允许折行（`GroupRunNotice` 不得带 `truncate`）。

  it("组跑失败且状态口给了 error_message ⇒ 组卡读到原因正文，不叠「失败 N 个任务」前缀", async () => {
    // 卡面自己已经报「X 个节点失败」；聚合句前缀必须摘掉，否则出现两层“失败/两个 N”。
    const reasonBody =
      "当前工作流没有图片输入位——换一个支持图片输入的工作流，或去掉参考图再试。";
    const reason = `失败 1 个任务：${reasonBody}`;
    const client = statusClient([
      { status: "failed", completed: 0, failed: 1, pending: 0, error_message: reason },
    ]);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    const noticeElement = notice();
    expect(noticeElement).toHaveAttribute("data-run-status", "failed");
    // 整句钉死：前缀摘掉、原因正文紧接「原因：」、只补一个句号、末尾原有收梢句不变。
    expect(noticeElement.textContent ?? "").toContain(
      `执行失败：0 个节点成功，1 个节点失败。原因：${reasonBody}产物落画布以画布更新为准。`,
    );
    expect(noticeElement.textContent ?? "").not.toContain("失败 1 个任务");
    expect(noticeElement).toHaveTextContent("原因：");
  });

  it("★ 聚合句里的英文已知原因 ⇒ 组卡只说中文；兄弟未知原因仍在、前缀不出现", async () => {
    const client = statusClient([
      {
        status: "failed",
        completed: 0,
        failed: 2,
        pending: 0,
        error_message: "失败 2 个任务：workflow-unusable: no image_paths slot；某个还没登记过的新原因",
      },
    ]);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    const text = notice().textContent ?? "";
    expect(text).toContain("当前工作流没有图片输入位");
    expect(text).toContain("某个还没登记过的新原因");
    expect(text).not.toContain("workflow-unusable");
    expect(text).not.toContain("失败 2 个任务");
  });

  it("error_message 为 null ⇒ 不渲染「原因：」空壳，也不编原因", async () => {
    const client = statusClient([
      { status: "failed", completed: 1, failed: 1, pending: 0, error_message: null },
    ]);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    const noticeElement = notice();
    expect(noticeElement).toHaveAttribute("data-run-status", "failed");
    expect(noticeElement).not.toHaveTextContent("原因：");
    // 原有计数文案照旧（不因为加了原因这条支路而丢）。
    expect(noticeElement).toHaveTextContent("1 个节点成功");
    expect(noticeElement).toHaveTextContent("1 个节点失败");
  });

  it("error_message 只有空白（trim 后为空）⇒ 同样不追加「原因：」", async () => {
    const client = statusClient([
      { status: "failed", completed: 0, failed: 1, pending: 0, error_message: "   \n\t " },
    ]);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    expect(notice()).not.toHaveTextContent("原因：");
  });

  it("长原因（120 字以上）⇒ 完整正文在文本里，容器允许折行、不带 truncate", async () => {
    const longReasonBody =
      "本地轨的工作流读不出来，可能是工作流文件被移动或删除，请重新挑一条工作流再开卡。".repeat(4);
    const longReason = `失败 1 个任务：${longReasonBody}`;
    expect(longReasonBody.length).toBeGreaterThan(120);
    const client = statusClient([
      { status: "failed", completed: 0, failed: 1, pending: 0, error_message: longReason },
    ]);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    const noticeElement = notice();
    expect(noticeElement.textContent ?? "").toContain(longReasonBody);
    expect(noticeElement.textContent ?? "").not.toContain("失败 1 个任务");
    // 实现若改用 slice/省略号截断，这两条会红。
    expect(noticeElement.textContent ?? "").not.toContain("…");
    expect(noticeElement.className).not.toContain("truncate");
    expect(noticeElement.className).toContain("break-words");
  });

  it("查不到（404/410 ⇒ unknown）⇒「状态未知，请查画布」，不重试、不当 done", async () => {
    const client = statusClient([{ status: "unknown" }]);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    expect(notice()).toHaveAttribute("data-run-status", "unknown");
    expect(notice()).toHaveTextContent("状态未知");
    expect(notice()).toHaveTextContent("请查画布");
    expect(notice()).not.toHaveTextContent("跑完了");
    expect(notice()).not.toHaveTextContent("执行完成");
    expect(screen.getByTestId("group-run-button")).not.toBeDisabled();

    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * 30);
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(1); // 未知是终态，不重试
  });

  it(`连续 ${GROUP_STATUS_POLL_MAX_FAILURES} 次查不到状态 ⇒ 收手，说实话（不把画布打成错误页）`, async () => {
    const errors = Array.from(
      { length: GROUP_STATUS_POLL_MAX_FAILURES },
      () => new ExecuteGroupError(503, "SERVICE_UNAVAILABLE", "busy"),
    );
    const client = statusClient(errors);
    renderGroup(client);

    await clickRunAndSettle();
    const failureDelays = [
      GROUP_STATUS_POLL_INITIAL_DELAY_MS,
      GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR,
      GROUP_STATUS_POLL_MAX_DELAY_MS / 2,
      GROUP_STATUS_POLL_MAX_DELAY_MS,
    ];
    for (const delay of failureDelays) await advance(delay);

    expect(client.getExecutionStatus).toHaveBeenCalledTimes(GROUP_STATUS_POLL_MAX_FAILURES);
    expect(notice()).toHaveAttribute("data-run-status", "poll-failed");
    expect(notice()).toHaveTextContent(`连续 ${GROUP_STATUS_POLL_MAX_FAILURES} 次`);
    // 同一族提示的「到哪看结果」那条路：画布底部中间的「画布工具」→「重载画布」。
    expect(notice()).toHaveTextContent("画布工具");
    expect(notice()).toHaveTextContent("重载画布");
    expect(screen.getByTestId("group-run-button")).not.toBeDisabled();

    await advance(GROUP_STATUS_POLL_MAX_DELAY_MS * 10);
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(GROUP_STATUS_POLL_MAX_FAILURES);
  });

  it("失败不是连续的就不算数：中间成功一拍，计数清零（退避也回到起点）", async () => {
    const client = statusClient([
      new ExecuteGroupError(503, "SERVICE_UNAVAILABLE", "busy-1"),
      new ExecuteGroupError(503, "SERVICE_UNAVAILABLE", "busy-2"),
      { status: "running", completed: 1, failed: 0, pending: 1, error_message: null },
      { status: "succeeded", completed: 2, failed: 0, pending: 0, error_message: null },
    ]);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS); // 失败 1：下一拍 2s
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR); // 失败 2：下一拍 4s
    await advance(GROUP_STATUS_POLL_MAX_DELAY_MS / 2); // running：连续计数清零，下一拍 8s
    expect(notice()).toHaveAttribute("data-run-status", "running");

    await advance(GROUP_STATUS_POLL_MAX_DELAY_MS); // 成功（succeeded）
    expect(notice()).toHaveAttribute("data-run-status", "done");
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(4);
  });

  it("一直 running ⇒ 到上限（5 分钟）收手 ＋ 指到「画布工具」→「重载画布」", async () => {
    const client = statusClient([]);
    renderGroup(client);

    await clickRunAndSettle();
    // 上限判据在**一拍落地之后**：多推一个最大间隔，保证跨过 5 分钟的那一拍被执行。
    await advance(GROUP_RUN_POLL_MAX_MS + GROUP_STATUS_POLL_MAX_DELAY_MS);

    expect(notice()).toHaveAttribute("data-run-status", "poll-timeout");
    expect(notice()).toHaveTextContent("还没跑完");
    expect(notice()).toHaveTextContent("画布工具");
    expect(notice()).toHaveTextContent("重载画布");
    expect(screen.getByTestId("group-run-button")).not.toBeDisabled();

    const callsAtCap = client.getExecutionStatus.mock.calls.length;
    expect(callsAtCap).toBeGreaterThan(0);
    await advance(GROUP_RUN_POLL_MAX_MS);
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(callsAtCap);
  });

  it("卸载 ⇒ 定时器被清掉（不许留着接着查）", async () => {
    const client = statusClient([]);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(1);
    // 卸载前确实挂着下一拍的表（否则下面那条断言会白过）。
    expect(vi.getTimerCount()).toBe(1);

    cleanup();

    expect(vi.getTimerCount()).toBe(0);
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * 10);
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(1);
  });

  it("轮询期间按钮禁用：再点也不会重发 execute-group", async () => {
    const client = statusClient([]);
    renderGroup(client);

    await clickRunAndSettle();
    const button = screen.getByTestId("group-run-button");
    expect(button).toBeDisabled();

    fireEvent.click(button);
    await settle();

    expect(client.executeGroup).toHaveBeenCalledTimes(1);
  });

  it("noop（组里没有可执行的）⇒ 不查状态：一趟都不发", async () => {
    const client = statusClient([]);
    client.executeGroup.mockResolvedValue(NOOP_EMPTY);
    renderGroup(client);

    await clickRunAndSettle();

    expect(notice()).toHaveAttribute("data-run-status", "noop");
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * 5);
    expect(client.getExecutionStatus).not.toHaveBeenCalled();
  });

  it("execute-group 请求失败（非 2xx）⇒ 不查状态", async () => {
    const client = statusClient([]);
    client.executeGroup.mockRejectedValue(
      new ExecuteGroupError(400, "INVALID_REQUEST", "Group node not found: g1"),
    );
    renderGroup(client);

    await clickRunAndSettle();

    expect(notice()).toHaveAttribute("data-run-status", "failed");
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * 5);
    expect(client.getExecutionStatus).not.toHaveBeenCalled();
  });

  it("请求还在飞的时候不查（表要在「已开跑」之后才起）", async () => {
    const pending = deferredResult();
    const client = statusClient([]);
    client.executeGroup.mockImplementation(() => pending.promise);
    renderGroup(client);

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * 3);
    expect(client.getExecutionStatus).not.toHaveBeenCalled();

    await act(async () => {
      pending.resolve(STARTED);
    });
    await settle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    expect(client.getExecutionStatus).toHaveBeenCalledTimes(1);
  });

  it("没装「再拉一次画布」那条缝 ⇒ 状态口照样轮询到底（不再退回手动刷新）", async () => {
    const client = statusClient([
      { status: "succeeded", completed: 1, failed: 0, pending: 0, error_message: null },
    ]);
    renderGroup(client); // 不给 refresh

    await clickRunAndSettle();
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    expect(notice()).toHaveAttribute("data-run-status", "done");
    expect(notice()).toHaveTextContent("执行完成");
    expect(screen.getByTestId("group-run-button")).not.toBeDisabled();
  });
});
