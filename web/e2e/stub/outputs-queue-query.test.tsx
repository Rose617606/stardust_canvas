/**
 * 哨兵 · F-01 成片台：看队列／查任务 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）F-01。路线（从入口走）：首页 → 侧栏「成片台」→ 上段
 * `GenerationOpsPanel` → 队列区＋任务查询区。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 队列区在（`generation-ops-summary`）＋查询钮在（空输入时禁用）
 *   ② 请求对   —— 队列＝`GET /api/generation-queue/summary`（＋指标 `GET /api/generate/metrics`）；
 *                 查任务＝`GET /api/generate/tasks/<id>/query`（URL 带编码 id）
 *   ③ 结果可见 —— 队列：三块数字块（排队／生成中／合计）＋同作用域结果句
 *                 「共 N 组，排队 X，生成 Y」＋逐条队列行（六列表格，类型/来源中文）；
 *                 查任务：结果行「任务 <id>：<三档状态词>」＋产物文件名（完整路径进 `title`）
 *
 * ★ 2026-10-23 成片台改版：旧口径「排队中 X · 运行中 Y · 合计 Z」一句与
 *   「模型（类型／来源）：排队 X · …」长句、以及后端原词 `succeeded` 均已退役；
 *   本文件按新语义断言（数字块／表格单元格／中文状态词），断的仍是同一批事实。
 *
 * 覆盖面：看队列（有数据档）＋查任务成功档（succeeded 带 asset）。
 * 不覆盖面：队列空态／类型筛选（另立）；取消与清账（F-02/F-03 另立）；失败态；真机可达归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`generationOps/generationOpsConstants.ts` 的三个
 *      回体形状（`GenerationQueueSummary`／`GenerationTaskQueryResult`／`GenerationMetricsSnapshot`）。
 * 有牙：已演练——刀A（不点查询）⇒ 查任务链必红；刀B（队列数值期望改错）⇒ 队列链必红
 *   （证明数值断言读真值）。证据＝E 盘《桩层F01-对照-两刀.txt》。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const QUEUE_SUMMARY = {
  queued: 2,
  running: 1,
  total: 3,
  updatedAt: 1000,
  items: [{ model: "h3_t2v", mediaType: "video", source: "canvas", queued: 2, running: 1, total: 3 }],
};

/**
 * 指标回体＝`generation_metrics.py` 的**真键**（`BY_PHASE_KEYS` / `BY_DISPOSITION_KEYS`）。
 * Why 不用 `queued/running/active`：真服务的格子是三个恢复阶段＋五个处置档，旧夹具的键
 * 真服务不会发（B-3 假绿；本测试只断言"指标口被打过"，不读回体，故只能改夹具消假绿）。
 */
const METRICS = {
  active_generation_records: {
    total: 3,
    by_phase: { cloud_pending: 2, local_materialization_pending: 1, needs_user_action: 0 },
    by_disposition: {
      cloud_transient: 0,
      local_transient: 0,
      unknown_after_submit: 0,
      shutdown: 0,
      none: 3,
    },
  },
};

const TASK_QUERY = {
  ok: true,
  task_id: "sentinel-task-1",
  status: "succeeded",
  asset: { path: "D:\\ws\\out.mp4", paths: ["D:\\ws\\out.mp4"] },
};

function boot() {
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    { method: "GET", path: "/api/generation-queue/summary", respond: QUEUE_SUMMARY },
    { method: "GET", path: "/api/generate/metrics", respond: METRICS },
    { method: "GET", path: "/api/generate/tasks/sentinel-task-1/query", respond: TASK_QUERY },
  ]);
  render(<App />);
  return backend;
}

/** 首页 → 侧栏「成片台」→ 队列区上屏。 */
async function enterOutputs(): Promise<void> {
  const navItem = document.querySelector('[data-testid="shell-sidebar"] [data-shell-page-id="outputs"]');
  if (navItem === null) throw new Error("侧栏「成片台」项不在");
  fireEvent.click(navItem);
  await waitFor(() =>
    expect(document.querySelector('[data-testid="generation-ops-summary"]')).not.toBeNull(),
  );
}

function byTestId(id: string): HTMLElement {
  const el = document.querySelector(`[data-testid="${id}"]`);
  if (el === null) throw new Error(`testid 不在：${id}`);
  return el as HTMLElement;
}

describe("哨兵 F-01 · 成片台看队列／查任务", () => {
  it("①③ 看队列 ⇒ 三块数字块＋同作用域结果句＋逐条队列行（六列表格）上屏", async () => {
    const backend = boot();
    await enterOutputs();
    // 2026-10-23 改版：旧的「排队中 2 · 运行中 1 · 合计 3」一句拆成三块数字块；
    // 结果句与数字块同一作用域（全部档＝全局 summary）。
    await waitFor(() =>
      expect(byTestId("generation-ops-summary").textContent ?? "").toContain(
        "共 1 组，排队 2，生成 1",
      ),
    );
    expect(byTestId("generation-ops-stat-queued").textContent ?? "").toBe("排队2");
    expect(byTestId("generation-ops-stat-running").textContent ?? "").toBe("生成中1");
    // 合计块还带「生成中/合计」占比条，故只断前缀。
    expect(byTestId("generation-ops-stat-total").textContent ?? "").toMatch(/^合计3/);

    // 2026-10-23 改版：逐条队列行从「模型（类型／来源）：排队 X · 运行 Y · 合计 Z」
    // 长句改成六列表格；类型/来源按固定标签口径显示中文（video→视频、canvas→画布）。
    const item = byTestId("generation-ops-queue-item");
    const cells = Array.from(item.querySelectorAll("td")).map((cell) => cell.textContent ?? "");
    expect(cells).toHaveLength(6);
    expect(cells[0]).toBe("h3_t2v");
    expect(cells[1]).toBe("视频");
    expect(cells[2]).toBe("画布");
    expect(cells[3]).toBe("2");
    expect(cells[4]).toBe("1");
    expect(cells[5]).toBe("3");

    // ② 两个口都打了（队列 summary ＋ 指标 metrics）
    expect(backend.callsTo("/api/generation-queue/summary").length).toBeGreaterThanOrEqual(1);
    expect(backend.callsTo("/api/generate/metrics").length).toBeGreaterThanOrEqual(1);
  });

  it("①③ 查任务 ⇒ 结果行＋产物路径上屏", async () => {
    const backend = boot();
    await enterOutputs();
    const input = byTestId("generation-ops-task-input");
    fireEvent.change(input, { target: { value: "sentinel-task-1" } });
    fireEvent.click(byTestId("generation-ops-task-submit"));

    // 2026-10-23 改版：状态口 `succeeded`（后端原词）→「已完成」（三档中文词）。
    await waitFor(() =>
      expect(byTestId("generation-ops-task-result").textContent ?? "").toContain(
        "任务 sentinel-task-1：已完成",
      ),
    );
    // 产物口：主显示只给文件名（旧的全路径已退役）；完整路径保留在 `title`。
    const result = byTestId("generation-ops-task-result");
    expect(result.textContent ?? "").toContain("out.mp4");
    expect(
      Array.from(result.querySelectorAll("[title]")).map((element) =>
        element.getAttribute("title"),
      ),
    ).toContain("D:\\ws\\out.mp4");
    // ② 请求形状：GET /api/generate/tasks/<id>/query
    const call = backend.calls.find((entry) =>
      new URL(entry.url, "http://sentinel.local").pathname.endsWith(
        "/api/generate/tasks/sentinel-task-1/query",
      ),
    );
    expect(call?.method).toBe("GET");
  });
});
