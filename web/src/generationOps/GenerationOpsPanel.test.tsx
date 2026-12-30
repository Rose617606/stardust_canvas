/** 生成观测面板（B6）—— 面上一枪要看到的东西：队列有数、任务能查、指标有格、动作有回话。 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { fireEvent } from "@testing-library/react";
import { GenerationOpsPanel } from "./GenerationOpsPanel";
import { GenerationOpsApiError, type GenerationOpsClient } from "./generationOpsApi";

afterEach(cleanup);

function fakeClient(overrides: Partial<GenerationOpsClient> = {}): GenerationOpsClient {
  return {
    queueSummary: vi.fn(async () => ({
      queued: 2,
      running: 1,
      total: 3,
      updatedAt: 1760000000000,
      items: [
        { model: "H3 文生视频", mediaType: "video", source: "canvas", queued: 2, running: 1, total: 3 },
      ],
    })),
    metrics: vi.fn(async () => ({
      active_generation_records: {
        total: 4,
        by_phase: { cloud_pending: 3, local_materialization_pending: 1, needs_user_action: 0 },
        by_disposition: {
          cloud_transient: 0,
          local_transient: 1,
          unknown_after_submit: 0,
          shutdown: 0,
          none: 3,
        },
      },
    })),
    queryTask: vi.fn(async () => ({
      ok: true,
      task_id: "t-1",
      status: "succeeded" as const,
      result: { ok: true, prompt_id: "t-1", outputs: ["out/a.png"] },
      asset: { path: "out/a.png", paths: ["out/a.png"] },
    })),
    cancelQueuedNode: vi.fn(async () => ({ ok: true, paused: true })),
    cancelGeneration: vi.fn(async () => ({ ok: true, cancelled: true, task_ids: ["t-1"] })),
    retryGeneration: vi.fn(async () => ({ ok: true, nodeId: "n-1", executionId: "e-1" })),
    forceClearLedger: vi.fn(async () => ({ ok: true, clearedRecords: 2, nodeReset: true })),
    ...overrides,
  };
}

describe("GenerationOpsPanel", () => {
  it("挂载即拉队列与指标：数字上屏（排队 2 / 运行 1 / 在途 4）", async () => {
    const client = fakeClient();
    render(<GenerationOpsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("generation-ops-summary")).toBeInTheDocument());
    const summary = screen.getByTestId("generation-ops-summary");
    expect(summary.textContent).toContain("2");
    expect(summary.textContent).toContain("1");
    expect(summary.textContent).toContain("H3 文生视频");
    const metrics = screen.getByTestId("generation-ops-metrics");
    expect(metrics.textContent).toContain("4");
    expect(client.queueSummary).toHaveBeenCalledTimes(1);
    expect(client.metrics).toHaveBeenCalledTimes(1);
  });

  it("任务查询：填 task_id → 显示三档状态词与产物文件名（完整路径进 title）", async () => {
    const client = fakeClient();
    render(<GenerationOpsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("generation-ops-task-input")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("generation-ops-task-input"), {
      target: { value: "t-1" },
    });
    fireEvent.click(screen.getByTestId("generation-ops-task-submit"));
    // 2026-10-23 成片台改版（旧→新）：
    //   状态口  `succeeded`（后端原词） → 「已完成」（三档中文词，`GENERATION_OPS_TASK_STATUS_LABELS`）；
    //   产物口  `out/a.png`（整条路径上屏） → 主显示只给文件名 `a.png`，完整路径进 `title`。
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-result").textContent).toContain("已完成"),
    );
    const result = screen.getByTestId("generation-ops-task-result");
    expect(result.textContent).toContain("a.png");
    expect(
      Array.from(result.querySelectorAll("[title]")).map((element) =>
        element.getAttribute("title"),
      ),
    ).toContain("out/a.png");
    expect(client.queryTask).toHaveBeenCalledWith("t-1");
  });

  it("动作：清账一枪回 clearedRecords/nodeReset；失败把原话亮出来（role=alert）", async () => {
    const client = fakeClient({
      forceClearLedger: vi.fn(async () => ({ ok: true, clearedRecords: 2, nodeReset: false })),
    });
    render(<GenerationOpsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("generation-ops-node-input")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("generation-ops-node-input"), {
      target: { value: "n-9" },
    });
    fireEvent.click(screen.getByTestId("generation-ops-force-clear"));
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-action-note").textContent).toContain("clearedRecords=2"),
    );

    const failing = fakeClient({
      cancelQueuedNode: vi.fn(async () => {
        throw new Error("取消排队失败：连接被重置");
      }),
    });
    cleanup();
    render(<GenerationOpsPanel client={failing} />);
    await waitFor(() => expect(screen.getByTestId("generation-ops-node-input")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("generation-ops-node-input"), {
      target: { value: "n-9" },
    });
    fireEvent.click(screen.getByTestId("generation-ops-queue-cancel"));
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-action-note").getAttribute("role")).toBe("alert"),
    );
    expect(screen.getByTestId("generation-ops-action-note").textContent).toContain("连接被重置");
  });

  // ── P-344（2026-10-29）：两个读数分开钉（e1 要求）──────────────────────
  //
  // 根因在**取数/聚合面**（后端 summary 的读侧剪枝，见
  // `tests/server/test_generation_queue_routes.py` 的 P344 五条）；这里只钉
  // **面板不自己编数字**：三格计数与结果句逐字来自 `queueSummary` 的回体。
  it("★ P-344 ①（UX-04 改写）：完成后零任务 ⇒ 不画统计卡与筛选，直接空态（不是残留 2）", async () => {
    const client = fakeClient({
      queueSummary: vi.fn(async () => ({
        queued: 0,
        running: 0,
        total: 0,
        updatedAt: 1760000000000,
        items: [],
      })),
    });
    render(<GenerationOpsPanel client={client} />);
    // ★ 2026-11-02 UX-04 改写（逐条点名）：原断言要求零任务时
    // `generation-ops-stat-running/stat-total` 存在且显示 0；审计 §5.6
    // 「零任务时压缩统计区，直接显示空态」⇒ 统计卡与筛选 chips 不再渲染。
    // 同一意图「面板不自己编数字」由「没有数字可编」承接（零任务不画三个 0）。
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-empty")).toBeInTheDocument(),
    );
    expect(screen.queryByTestId("generation-ops-stat-running")).toBeNull();
    expect(screen.queryByTestId("generation-ops-stat-total")).toBeNull();
    expect(screen.queryByTestId("generation-ops-media-filter-all")).toBeNull();
  });

  it("★ UX-04：零任务空态带「回到工作台」动作（注入回调才出现，点击回触发）", async () => {
    const onGoToWorkspace = vi.fn();
    const client = fakeClient({
      queueSummary: vi.fn(async () => ({
        queued: 0,
        running: 0,
        total: 0,
        updatedAt: 1760000000000,
        items: [],
      })),
    });
    render(<GenerationOpsPanel client={client} onGoToWorkspace={onGoToWorkspace} />);
    const empty = await screen.findByTestId("generation-ops-empty");
    const button = within(empty).getByRole("button", { name: "回到工作台" });
    button.click();
    expect(onGoToWorkspace).toHaveBeenCalledOnce();
  });

  it("★ P-344 ②：一个组「生成 1 合计 1」⇒ 结果句「共 1 组，排队 0，生成 1」（不翻倍）", async () => {
    const client = fakeClient({
      queueSummary: vi.fn(async () => ({
        queued: 0,
        running: 1,
        total: 1,
        updatedAt: 1760000000000,
        items: [
          { model: "MiniMax H3", mediaType: "video", source: "canvas_group", queued: 0, running: 1, total: 1 },
        ],
      })),
    });
    render(<GenerationOpsPanel client={client} />);
    const sentence = await screen.findByTestId("generation-ops-result-sentence");
    expect(sentence.textContent).toBe("共 1 组，排队 0，生成 1");
    const rows = screen.getAllByTestId("generation-ops-queue-item");
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain("MiniMax H3");
  });

  it("★ P-261：任务查询的已知引擎码 ⇒ 中文人话（英文原话不上屏）", async () => {
    const client = fakeClient({
      queryTask: vi.fn(async () => {
        throw new GenerationOpsApiError(
          500,
          "WORKFLOW_UNUSABLE",
          "workflow-unusable: no image_paths slot",
        );
      }),
    });
    render(<GenerationOpsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-input")).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByTestId("generation-ops-task-input"), {
      target: { value: "t-1" },
    });
    fireEvent.click(screen.getByTestId("generation-ops-task-submit"));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("当前工作流没有图片输入位");
    expect(alert.textContent).not.toContain("no image_paths slot");
  });

  it("★ UX-10：任务查询为「生成失败」⇒ 给下一步（回画布看原因/重试），不只红色状态", async () => {
    const client = fakeClient({
      queryTask: vi.fn(async () => ({
        ok: true,
        task_id: "t-fail",
        status: "failed" as const,
      })),
    });
    render(<GenerationOpsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("generation-ops-task-input")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("generation-ops-task-input"), {
      target: { value: "t-fail" },
    });
    fireEvent.click(screen.getByTestId("generation-ops-task-submit"));

    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-result").textContent).toContain("生成失败"),
    );
    const hint = screen.getByTestId("generation-ops-task-failed-hint");
    expect(hint.textContent).toContain("画布");
    expect(hint.textContent).toContain("重试");
  });

  it("★ UX-10 反向：成功任务不画失败提示（不把成功也当失败）", async () => {
    const client = fakeClient();
    render(<GenerationOpsPanel client={client} />);
    await waitFor(() => expect(screen.getByTestId("generation-ops-task-input")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("generation-ops-task-input"), {
      target: { value: "t-1" },
    });
    fireEvent.click(screen.getByTestId("generation-ops-task-submit"));
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-result").textContent).toContain("已完成"),
    );
    expect(screen.queryByTestId("generation-ops-task-failed-hint")).toBeNull();
  });

  // ── P-385（2026-11-04）：失败任务卡的真按钮 ─────────────────────────
  //
  // 查询口回体带 `node_id` 之后，失败卡才谈得上"真动作"：
  // 「重试」调既有 `POST /api/generation/retry`（入参 node_id）；
  // 「定位来源卡」走既有画布定位通道（`requestCanvasNodeFocus`，由页面注入）。
  // 没有 node_id 时**一颗都不画**——造出来的按钮只能发必败请求。

  it("★ P-385：失败任务带 node_id ⇒ 「重试」「定位来源卡」是真按钮，各走各的真口", async () => {
    const retryGeneration = vi.fn(async () => ({
      ok: true,
      nodeId: "n-fail",
      executionId: "e-9",
    }));
    const client = fakeClient({
      queryTask: vi.fn(async () => ({
        ok: false,
        task_id: "t-fail",
        status: "failed" as const,
        node_id: "n-fail",
      })),
      retryGeneration,
    });
    const onLocateNode = vi.fn();
    render(<GenerationOpsPanel client={client} onLocateNode={onLocateNode} />);
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-input")).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByTestId("generation-ops-task-input"), {
      target: { value: "t-fail" },
    });
    fireEvent.click(screen.getByTestId("generation-ops-task-submit"));

    const retryButton = await screen.findByTestId("generation-ops-task-retry");
    expect(retryButton.textContent).toContain("重试");
    const locateButton = screen.getByTestId("generation-ops-task-locate");
    expect(locateButton.textContent).toContain("定位来源卡");

    fireEvent.click(retryButton);
    await waitFor(() => expect(retryGeneration).toHaveBeenCalledWith("n-fail"));
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-note").textContent).toContain(
        "已重新提交",
      ),
    );

    fireEvent.click(locateButton);
    expect(onLocateNode).toHaveBeenCalledWith("n-fail");
  });

  it("★ P-385：重试失败 ⇒ 后端原话亮出来（role=alert，不静默）", async () => {
    const client = fakeClient({
      queryTask: vi.fn(async () => ({
        ok: false,
        task_id: "t-fail",
        status: "failed" as const,
        node_id: "n-fail",
      })),
      retryGeneration: vi.fn(async () => {
        throw new GenerationOpsApiError(
          400,
          "INVALID_REQUEST",
          "这张卡现在不能重试：它要么不是可重跑的生成卡",
        );
      }),
    });
    render(<GenerationOpsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-input")).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByTestId("generation-ops-task-input"), {
      target: { value: "t-fail" },
    });
    fireEvent.click(screen.getByTestId("generation-ops-task-submit"));
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-result").textContent).toContain("生成失败"),
    );
    fireEvent.click(await screen.findByTestId("generation-ops-task-retry"));
    const note = await screen.findByRole("alert");
    expect(note.textContent).toContain("不能重试");
  });

  it("★ P-385：没有 node_id 的失败记录 ⇒ 不画假按钮，如实说缺节点 id", async () => {
    const retryGeneration = vi.fn();
    const client = fakeClient({
      queryTask: vi.fn(async () => ({
        ok: false,
        task_id: "t-fail",
        status: "failed" as const,
      })),
      retryGeneration,
    });
    render(<GenerationOpsPanel client={client} />);
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-input")).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByTestId("generation-ops-task-input"), {
      target: { value: "t-fail" },
    });
    fireEvent.click(screen.getByTestId("generation-ops-task-submit"));
    await waitFor(() =>
      expect(screen.getByTestId("generation-ops-task-result").textContent).toContain("生成失败"),
    );
    expect(screen.queryByTestId("generation-ops-task-retry")).toBeNull();
    expect(screen.queryByTestId("generation-ops-task-locate")).toBeNull();
    expect(
      screen.getByTestId("generation-ops-task-failed-hint").textContent,
    ).toContain("节点 id");
    expect(retryGeneration).not.toHaveBeenCalled();
  });
});
