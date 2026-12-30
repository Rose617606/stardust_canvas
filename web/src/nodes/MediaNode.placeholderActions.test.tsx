/** 占位卡动作（P0，2026-10-27）——失败面 / 排队面的按钮、调用体与上屏。
 *
 * 判据逐条对位用户口径：
 * - **能真跑才启用**：删除＝`POST /api/canvas/placeholder/cleanup`（204）、停止生成＝
 *   `POST /api/generation/cancel`、取消排队＝`POST /api/generation-queue/cancel`；
 * - **没有路由的按钮 disabled＋原因可见**（重试 / 反馈 / 继续排队）——本文件至少一条钉子；
 * - **动作进行中禁用、防重入**；成功/失败都有可见反馈（失败 `role=alert` 亮后端原话）；
 * - **删除/取消后刷新画布**走 `CanvasCreateRefresh.pull()`（GET-only，不 POST）。
 *
 * 本文件的面：失败面 `MediaErrorCard` 动作区、排队控制
 * `QueueGenerationControl`。文案取本仓语言包中文资源，见
 * `MediaNode.tsx` 的 `PLACEHOLDER_*` 常量组。
 *
 * 传输面替身：生成观测 client 从 `GenerationOpsClientProvider` 注入；节点删除 client
 * 用模块替身（`createNodeOpsClient` 只在这一格被本件消费）；刷新缝从
 * `CanvasCreateRefreshProvider` 注入——都不装被测物本身。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import {
  GenerationOpsClientProvider,
  type GenerationOpsClient,
  type GenerationQueueCancelResult,
  type GenerationCancelResult,
  type GenerationRetryResult,
} from "../generationOps/generationOpsApi";
import {
  CanvasCreateRefreshProvider,
  type CanvasCreateRefresh,
  type CanvasPullAfterCreateOutcome,
} from "../canvas/canvasRefresh";
import { createAssetIndexStore, setAssetIndexStore } from "../tags/assetIndex";

const nodeOpsMock = vi.hoisted(() => ({
  cleanupPlaceholder: vi.fn<(placeholderId: string) => Promise<void>>(),
}));

vi.mock("./nodeOpsApi", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./nodeOpsApi")>();
  return {
    ...actual,
    // 本件只消费 `cleanupPlaceholder` 这一格；别的节点面方法不在本测试的判据里。
    createNodeOpsClient: () => ({
      cleanupPlaceholder: nodeOpsMock.cleanupPlaceholder,
    }),
  };
});

beforeEach(() => {
  setAssetIndexStore(createAssetIndexStore());
  nodeOpsMock.cleanupPlaceholder.mockReset();
  nodeOpsMock.cleanupPlaceholder.mockResolvedValue(undefined);
});

afterEach(() => {
  cleanup();
});

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "ph-1",
    type: overrides.type ?? "placeholder",
    data: overrides.data ?? {},
    selected: false,
    positionAbsoluteX: 0,
    positionAbsoluteY: 0,
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

/** 生产形状（`placeholder_lifecycle.add_placeholder` 的建卡键＋`fail_placeholder` 的失败键）。 */
function placeholderProps(data: Record<string, unknown>): NodeProps<CanvasFlowNode> {
  return nodeProps({
    data: {
      prompt: "",
      model: "H3 文生视频",
      status: "generating",
      createdAt: "2026-10-27T08:00:00.000Z",
      mediaType: "video",
      ...data,
    },
  });
}

interface FakeOps {
  client: GenerationOpsClient;
  cancelQueuedNode: ReturnType<typeof vi.fn>;
  cancelGeneration: ReturnType<typeof vi.fn>;
  retryGeneration: ReturnType<typeof vi.fn>;
}

function fakeOps(
  overrides: {
    cancelQueuedNode?: (nodeId: string) => Promise<GenerationQueueCancelResult>;
    cancelGeneration?: (nodeId: string) => Promise<GenerationCancelResult>;
    retryGeneration?: (nodeId: string) => Promise<GenerationRetryResult>;
  } = {},
): FakeOps {
  const cancelQueuedNode = vi.fn(
    overrides.cancelQueuedNode ?? (async () => ({ ok: true, paused: true })),
  );
  const cancelGeneration = vi.fn(
    overrides.cancelGeneration ??
      (async () => ({ ok: true, cancelled: true, task_ids: ["task-1"] })),
  );
  const retryGeneration = vi.fn(
    overrides.retryGeneration ??
      (async () => ({ ok: true, nodeId: "ph-1-retry", executionId: "exec-retry-1" })),
  );
  const client: GenerationOpsClient = {
    queueSummary: async () => ({ queued: 0, running: 0, total: 0, updatedAt: 0, items: [] }),
    cancelQueuedNode,
    cancelGeneration,
    retryGeneration,
    forceClearLedger: async () => ({ ok: true, clearedRecords: 0, nodeReset: false }),
    queryTask: async () => ({ ok: true, task_id: "t", status: "processing" }),
    metrics: async () => ({ active_generation_records: { total: 0, by_phase: {}, by_disposition: {} } }),
  };
  return { client, cancelQueuedNode, cancelGeneration, retryGeneration };
}

interface FakeRefresh {
  refresh: CanvasCreateRefresh;
  pull: ReturnType<typeof vi.fn>;
  reload: ReturnType<typeof vi.fn>;
}

function fakeRefresh(
  outcome: CanvasPullAfterCreateOutcome = "changed",
  hasNodeAfterPull = false,
): FakeRefresh {
  const pull = vi.fn(async () => outcome);
  const reload = vi.fn(async () => undefined);
  const refresh: CanvasCreateRefresh = {
    pull,
    hasNode: () => hasNodeAfterPull,
    noteCardCreated: vi.fn(),
    reload,
  };
  return { refresh, pull, reload };
}

function renderPlaceholder(
  data: Record<string, unknown>,
  options: { ops?: FakeOps; refresh?: FakeRefresh | null; type?: CanvasFlowNode["type"] } = {},
): { ops: FakeOps; refresh: FakeRefresh | null; container: HTMLElement } {
  const ops = options.ops ?? fakeOps();
  const refresh = options.refresh === undefined ? fakeRefresh() : options.refresh;
  const node = placeholderProps(data);
  const rendered = render(
    <ReactFlowProvider>
      <GenerationOpsClientProvider value={ops.client}>
        {refresh === null ? (
          <MediaNode {...node} type={options.type ?? node.type} />
        ) : (
          <CanvasCreateRefreshProvider value={refresh.refresh}>
            <MediaNode {...node} type={options.type ?? node.type} />
          </CanvasCreateRefreshProvider>
        )}
      </GenerationOpsClientProvider>
    </ReactFlowProvider>,
  );
  return { ops, refresh, container: rendered.container };
}

function buttonByTestId(testId: string): HTMLButtonElement {
  const button = screen.getByTestId(testId);
  if (!(button instanceof HTMLButtonElement)) throw new Error(`${testId} 不是按钮`);
  return button;
}

describe("失败面动作：能跑的启用、缺路由的 disabled＋原因", () => {
  it("★ status=error ⇒ 删除可用；重试（无 retryPayload）不画；反馈 disabled 且原因可见", () => {
    const { container } = renderPlaceholder({
      status: "error",
      errorMessage: "本地轨的工作流取不到",
    });

    const deleteButton = buttonByTestId("media-node-placeholder-delete");
    expect(deleteButton).not.toBeDisabled();
    expect(deleteButton.textContent).toContain("删除");
    // 没有 retryPayload 就不画「重试」——`onRetry` 那一格也只在有可重试请求时给。
    expect(screen.queryByTestId("media-node-placeholder-retry")).toBeNull();
    expect(buttonByTestId("media-node-placeholder-report")).toBeDisabled();
    expect(screen.getByTestId("media-node-placeholder-disabled-reason").textContent).toContain(
      "反馈功能暂时用不了",
    );
    // 状态钩子（自动化分流用）。
    expect(container.querySelector('[data-status="error"]')).not.toBeNull();
  });

  it("★ 并发上限档＋retryPayload ⇒ 重试按钮**可用**（P-275-b：真路由已接）；删除仍可用", () => {
    renderPlaceholder({
      status: "error",
      errorReason: "concurrency_limit",
      errorMessage: "模型并发已满",
      retryPayload: { kind: "video", prompt: "再来一次" },
    });

    const retry = buttonByTestId("media-node-placeholder-retry");
    expect(retry).not.toBeDisabled();
    expect(retry.textContent).toContain("重试");
    expect(buttonByTestId("media-node-placeholder-report")).toBeDisabled();
    const reason = screen.getByTestId("media-node-placeholder-disabled-reason").textContent ?? "";
    // 重试已经接了真路由——"接口未接"那句不许再挂在这张卡上（反馈口仍然没有）。
    expect(reason).not.toContain("重试接口未接");
    expect(reason).toContain("反馈功能暂时用不了");
    expect(buttonByTestId("media-node-placeholder-delete")).not.toBeDisabled();
  });

  it("★ 非并发档即使带 retryPayload 也不画「重试」（`onRetry` 只在并发档给）", () => {
    renderPlaceholder({
      status: "error",
      errorMessage: "普通失败",
      retryPayload: { kind: "video", prompt: "再来一次" },
    });
    expect(screen.queryByTestId("media-node-placeholder-retry")).toBeNull();
    expect(buttonByTestId("media-node-placeholder-delete")).not.toBeDisabled();
  });

  it("recoverable_error ⇒ 只给「停止生成」（不给删除，删了会丢待回填结果）", () => {
    renderPlaceholder({ status: "recoverable_error", errorMessage: "连接被重置" });

    expect(screen.queryByTestId("media-node-placeholder-delete")).toBeNull();
    expect(buttonByTestId("media-node-placeholder-cancel").textContent).toContain("停止生成");
    expect(buttonByTestId("media-node-placeholder-cancel")).not.toBeDisabled();
  });

  it("status_unknown ⇒ 删除钮文案＝「删除失败占位」（`canvas.removeLocalPlaceholder`）", () => {
    renderPlaceholder({ status: "status_unknown", errorMessage: "生成请求未能完成" });
    expect(buttonByTestId("media-node-placeholder-delete").textContent).toContain("删除失败占位");
  });
});

describe("删除（placeholder/cleanup）：调用体、刷新与反馈", () => {
  it("★ 成功 ⇒ 调 cleanupPlaceholder(node.id) → GET 刷新一次 → 报「已删除」", async () => {
    const refresh = fakeRefresh("changed");
    const { ops } = renderPlaceholder(
      { status: "error", errorMessage: "失败" },
      { refresh },
    );

    fireEvent.click(buttonByTestId("media-node-placeholder-delete"));

    await waitFor(() => expect(nodeOpsMock.cleanupPlaceholder).toHaveBeenCalledWith("ph-1"));
    await waitFor(() => expect(refresh.pull).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "这张占位卡已经删掉了。",
      ),
    );
    expect(screen.getByTestId("media-node-placeholder-note").getAttribute("role")).toBe("status");
    // 删除不碰生成观测那两条口（各走各的契约）。
    expect(ops.cancelGeneration).not.toHaveBeenCalled();
    expect(ops.cancelQueuedNode).not.toHaveBeenCalled();
  });

  it("★ status_unknown 删除成功 ⇒ 报「本地占位已经清掉了」", async () => {
    renderPlaceholder({ status: "status_unknown", errorMessage: "未知" });
    fireEvent.click(buttonByTestId("media-node-placeholder-delete"));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "本地占位已经清掉了。",
      ),
    );
  });

  it("★ 失败 ⇒ 后端原话上屏（role=alert），不发刷新", async () => {
    nodeOpsMock.cleanupPlaceholder.mockRejectedValueOnce(new Error("占位卡清理失败：磁盘忙"));
    const refresh = fakeRefresh("changed");
    renderPlaceholder({ status: "error", errorMessage: "失败" }, { refresh });

    fireEvent.click(buttonByTestId("media-node-placeholder-delete"));

    const note = await screen.findByTestId("media-node-placeholder-note");
    await waitFor(() => expect(note.textContent).toContain("占位卡清理失败：磁盘忙"));
    expect(note.getAttribute("role")).toBe("alert");
    expect(refresh.pull).not.toHaveBeenCalled();
  });

  it("★ 进行中禁用＋防重入：清理未结算前第二次点击不发第二发", async () => {
    // 用一格对象装 resolve（回调里赋值；局部 `let` 会被 TS 的控制流收窄成 never）。
    const pending: { resolve: (() => void) | null } = { resolve: null };
    nodeOpsMock.cleanupPlaceholder.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          pending.resolve = resolve;
        }),
    );
    renderPlaceholder({ status: "error", errorMessage: "失败" });

    const deleteButton = buttonByTestId("media-node-placeholder-delete");
    fireEvent.click(deleteButton);
    // 同一 tick 再点一次（`disabled` 还没重渲染）——必须被 ref 硬闸挡住。
    fireEvent.click(deleteButton);
    expect(nodeOpsMock.cleanupPlaceholder).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(buttonByTestId("media-node-placeholder-delete")).toBeDisabled());
    expect(deleteButton.getAttribute("aria-busy")).toBe("true");
    expect(deleteButton.textContent).toContain("删除中…");

    pending.resolve?.();
    await waitFor(() => expect(buttonByTestId("media-node-placeholder-delete")).not.toBeDisabled());
  });

  it("刷新被本地改动挡住 ⇒ 如实说「未自动刷新」，不冒充刷新过", async () => {
    renderPlaceholder(
      { status: "error", errorMessage: "失败" },
      { refresh: fakeRefresh("blocked-local-changes") },
    );

    fireEvent.click(buttonByTestId("media-node-placeholder-delete"));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "本页还有未保存的改动",
      ),
    );
  });

  it("没装刷新缝 ⇒ 降级说「请手动刷新一下：画布刷新通道还没接通」", async () => {
    renderPlaceholder({ status: "error", errorMessage: "失败" }, { refresh: null });

    fireEvent.click(buttonByTestId("media-node-placeholder-delete"));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "画布刷新通道还没接通",
      ),
    );
  });
});

describe("重试（POST /api/generation/retry，P-275-b）：真路由", () => {
  function concurrencyCard() {
    return {
      status: "error",
      errorReason: "concurrency_limit",
      errorMessage: "模型并发已满",
      retryPayload: { kind: "video", prompt: "再来一次" },
    };
  }

  it("★ 成功 ⇒ 调 retryGeneration(node.id) → GET 刷新一次 → 报「生成任务已经重新提交」", async () => {
    const refresh = fakeRefresh("changed");
    const { ops } = renderPlaceholder(concurrencyCard(), { refresh });

    fireEvent.click(buttonByTestId("media-node-placeholder-retry"));

    await waitFor(() => expect(ops.retryGeneration).toHaveBeenCalledWith("ph-1"));
    await waitFor(() => expect(refresh.pull).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "生成任务已经重新提交。",
      ),
    );
    expect(screen.getByTestId("media-node-placeholder-note").getAttribute("role")).toBe("status");
    // 重试不是取消：不许顺手打了 cancel 那两条口（各走各的契约）。
    expect(ops.cancelGeneration).not.toHaveBeenCalled();
    expect(ops.cancelQueuedNode).not.toHaveBeenCalled();
  });

  it("★ 失败（后端 400：这张卡不能重试）⇒ 原话上屏 role=alert，不发刷新", async () => {
    const refresh = fakeRefresh("changed");
    const { ops } = renderPlaceholder(concurrencyCard(), {
      refresh,
      ops: fakeOps({
        retryGeneration: async () => {
          throw new Error("这张卡现在不能重试");
        },
      }),
    });

    fireEvent.click(buttonByTestId("media-node-placeholder-retry"));

    await waitFor(() => expect(ops.retryGeneration).toHaveBeenCalledWith("ph-1"));
    const note = await screen.findByTestId("media-node-placeholder-note");
    await waitFor(() => expect(note.textContent).toContain("这张卡现在不能重试"));
    expect(note.getAttribute("role")).toBe("alert");
    expect(refresh.pull).not.toHaveBeenCalled();
  });
});

describe("停止生成（POST /api/generation/cancel）：按真回执说话", () => {
  it("★ cancelled=true ⇒ 调 cancelGeneration(node.id) → 刷新 → 报「已停止生成」", async () => {
    const refresh = fakeRefresh("changed");
    const { ops } = renderPlaceholder(
      { status: "recoverable_error", errorMessage: "连接被重置" },
      { refresh },
    );

    fireEvent.click(buttonByTestId("media-node-placeholder-cancel"));

    await waitFor(() => expect(ops.cancelGeneration).toHaveBeenCalledWith("ph-1"));
    await waitFor(() => expect(refresh.pull).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "已停止生成。",
      ),
    );
  });

  it("★ cancelled=false ⇒ 如实说「没有可停止的运行中任务」，不冒充成功", async () => {
    const { ops } = renderPlaceholder(
      { status: "recoverable_error", errorMessage: "连接被重置" },
      {
        ops: fakeOps({
          cancelGeneration: async () => ({ ok: true, cancelled: false, task_ids: [] }),
        }),
      },
    );

    fireEvent.click(buttonByTestId("media-node-placeholder-cancel"));
    await waitFor(() => expect(ops.cancelGeneration).toHaveBeenCalledWith("ph-1"));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "后端查不到正在跑的任务，节点保持原样。",
      ),
    );
  });
});

describe("排队面：取消排队（真口）与继续排队（缺路由）", () => {
  it("★ pending ⇒ 取消排队调 cancelQueuedNode(node.id)，成功刷新并报「排队已经取消」", async () => {
    const refresh = fakeRefresh("changed");
    const { ops } = renderPlaceholder({ status: "pending" }, { refresh });

    const cancelButton = buttonByTestId("media-node-placeholder-queue-cancel");
    expect(cancelButton.textContent).toContain("取消排队");
    fireEvent.click(cancelButton);

    await waitFor(() => expect(ops.cancelQueuedNode).toHaveBeenCalledWith("ph-1"));
    await waitFor(() => expect(refresh.pull).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "排队已经取消，节点转为暂停。",
      ),
    );
  });

  it("★ 结构没变但数据变了（取消排队只改 data.status）⇒ pull 回 unchanged 后补一次 reload", async () => {
    // 这一格是真机逮住的：结构指纹不认 data 变化，若只 pull 卡面会永远停在「排队中」。
    const refresh = fakeRefresh("unchanged");
    renderPlaceholder({ status: "pending" }, { refresh });

    fireEvent.click(buttonByTestId("media-node-placeholder-queue-cancel"));

    await waitFor(() => expect(refresh.pull).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(refresh.reload).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "排队已经取消，节点转为暂停。",
      ),
    );
  });

  it("★ paused=false ⇒ 如实说「后端没有这条排队记录，节点保持原样」", async () => {
    const { ops } = renderPlaceholder(
      { status: "pending" },
      { ops: fakeOps({ cancelQueuedNode: async () => ({ ok: true, paused: false }) }) },
    );

    fireEvent.click(buttonByTestId("media-node-placeholder-queue-cancel"));
    await waitFor(() => expect(ops.cancelQueuedNode).toHaveBeenCalledWith("ph-1"));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-placeholder-note").textContent).toContain(
        "后端没有这条排队记录，节点保持原样。",
      ),
    );
  });

  it("★ queue_paused ⇒ 「继续排队」disabled＋原因可见；没有取消排队钮", () => {
    renderPlaceholder({ status: "queue_paused" });

    expect(buttonByTestId("media-node-placeholder-queue-resume")).toBeDisabled();
    expect(screen.getByTestId("media-node-placeholder-disabled-reason").textContent).toContain(
      "恢复排队暂时做不到",
    );
    expect(screen.queryByTestId("media-node-placeholder-queue-cancel")).toBeNull();
    expect(screen.queryByTestId("media-node-placeholder-delete")).toBeNull();
  });

  it("生成中（generating）没有排队控制（只给状态文案）", () => {
    renderPlaceholder({ status: "generating" });
    expect(screen.queryByTestId("media-node-placeholder-actions")).toBeNull();
    expect(screen.queryByTestId("media-node-placeholder-disabled-reason")).toBeNull();
  });
});

describe("动作区只属于占位卡", () => {
  it("★ 非 placeholder 的卡即使带 status 也不画动作区（不误删产品卡）", () => {
    renderPlaceholder(
      { status: "error", errorMessage: "媒体坏了" },
      { type: "image" },
    );
    expect(screen.getByTestId("media-node-face-failed")).toBeInTheDocument();
    expect(screen.queryByTestId("media-node-placeholder-actions")).toBeNull();
  });
});

// ── P-275 返工（2026-10-27）：只改呈现/UX，不改动作行为 ─────────────────
//
// 判据来自 ui-ux-pro-max Pre-Delivery Checklist 与 frontend-design 第二遍：
// 失败原因可读（不是只靠 hover）、动作主次、失败面自己给动作回执、空/错误
// 态给下一步。下面每一条都钉**呈现契约**，不重复上面的行为判据。
describe("P-275 返工：呈现、可读性与动作主次", () => {
  it("★ 动作主次：「重试」是主操作（墨黑 primary），「删除」是次级且 hover 转红；主操作排在前面", () => {
    renderPlaceholder({
      status: "error",
      errorReason: "concurrency_limit",
      errorMessage: "模型并发已满",
      retryPayload: { kind: "image", modelId: "wf-1", prompt: "再来一次" },
    });

    const retry = buttonByTestId("media-node-placeholder-retry");
    const remove = buttonByTestId("media-node-placeholder-delete");
    // 主 CTA＝墨黑（Button default）；破坏性出口＝次级纸白＋hover 红字。
    expect(retry.className).toContain("bg-primary");
    expect(remove.className).toContain("bg-card");
    expect(remove.className).toContain("hover:text-destructive");
    // 24px 的 sm 档低于触控基线；动作区必须用 30px 档。
    expect(retry.className).toContain("h-[30px]");
    expect(remove.className).toContain("h-[30px]");
    // DOM 序＝视觉序：主操作在前（读屏/键盘用户先遇到恢复路径）。
    expect(
      retry.compareDocumentPosition(remove) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("★ 失败原因可读：全文在 DOM、最多 4 行、可键盘聚焦（不再只有 hover 一条路）", () => {
    const longReason =
      "本地轨的工作流 'birefnet_remove_bg' 取不到：模型文件缺失，请先在设置里下载模型；" +
      "如果仍然失败，检查工作区路径是否被移动过。";
    renderPlaceholder({ status: "error", errorMessage: longReason });

    const face = screen.getByTestId("media-node-face-failed");
    // 错误面要被读屏宣告（role=alert），而不是只有红字。
    expect(face.getAttribute("role")).toBe("alert");
    const description = screen.getByTestId("media-node-failure-description");
    expect(description.textContent).toBe(longReason);
    expect(description.className).toContain("line-clamp-4");
    expect(description.getAttribute("tabindex")).toBe("0");
  });

  it("★ 后端没给失败原因 ⇒ 失败面给出下一步，不只剩标题＋按钮", () => {
    renderPlaceholder({ status: "error" });
    const faceText = screen.getByTestId("media-node-face-failed").textContent ?? "";
    expect(faceText).toContain("没有给出原因");
    // 普通失败档没有重试钮 ⇒ 下一步不许指向一个不存在的"重试"。
    expect(faceText).toContain("删掉这张卡");
  });
});
