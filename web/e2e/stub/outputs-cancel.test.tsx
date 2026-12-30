/**
 * 哨兵 · F-02 成片台：取消排队／取消生成 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）F-02。路线（从入口走）：首页 → 侧栏「成片台」→
 * `GenerationOpsPanel` → 「节点动作」段：填节点 id → 点「取消排队」／「取消生成」。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 两个钮在；未填节点 id 时禁用，填了才可点
 *   ② 请求对   —— 队列取消＝`POST /api/generation-queue/cancel`，体 `{node_id}`；
 *                 生成取消＝`POST /api/generation/cancel`，体 `{node_id}`（**不带**
 *                 `preserve_original`——只在 `=== true` 时出现，别发 false）
 *   ③ 结果可见 —— 「队列取消：paused=true」／「生成取消：cancelled=true · task_ids=[…]」
 *                 上屏；失败时后端原话上屏且 `role=alert`
 *
 * 覆盖面：两个取消动作的成功档 ＋ 一个失败档（HTTP 500 的 `{code,message}` 原话上屏）。
 * 不覆盖面：真布局／真网络／后端行为（真机与契约层另管）；清账（F-03 另立）；
 *   预置 `preserve_original` 分支（界面没有该开关）。
 * 依据：`generationOps/generationOpsApi.ts`（六条口的描述表与两种失败体）、
 *   `generationOps/generationOpsConstants.ts`（路径与回体形状）、
 *   `generationOps/GenerationOpsPanel.tsx`（`generation-ops-queue-cancel`／
 *   `generation-ops-generation-cancel`／`generation-ops-action-note` 锚）。
 * 刀：**外部脚本（不在本文件内），本文件不含变异动作；刀本次未复跑**。级别 **弱**（e1 2026-10-17 定级）。
 *   跑没跑过：**已演练 2026-10-17**（见本笔交付报告；E 盘 `F02-哨兵-两刀/`）；
 *     本文件测试本次复跑 **4 passed**（标签清理前后同数）。
 *   红形状（据交付报告）：刀A（不填 id 就点）⇒ **①红**；刀B（回体 `paused` 改值）⇒ **③红**。
 *   证明到哪：桩层 ①钮／②真路径与体／③回话上屏；**不证明**真网关、真布局、后端行为。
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

const QUEUE_SUMMARY = { queued: 1, running: 0, total: 1, updatedAt: 1000, items: [] };
const METRICS = {
  active_generation_records: { total: 1, by_phase: { queued: 1 }, by_disposition: { active: 1 } },
};
const CANCEL_QUEUED = { ok: true, paused: true };
const CANCEL_GENERATION = { ok: true, cancelled: true, task_ids: ["task-a", "task-b"] };

function boot(): ReturnType<typeof installMockBackend> {
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    { method: "GET", path: "/api/generation-queue/summary", respond: QUEUE_SUMMARY },
    { method: "GET", path: "/api/generate/metrics", respond: METRICS },
    { method: "POST", path: "/api/generation-queue/cancel", status: 201, respond: CANCEL_QUEUED },
    { method: "POST", path: "/api/generation/cancel", status: 201, respond: CANCEL_GENERATION },
  ]);
  render(<App />);
  return backend;
}

async function enterOutputs(): Promise<void> {
  const navItem = document.querySelector('[data-testid="shell-sidebar"] [data-shell-page-id="outputs"]');
  if (navItem === null) throw new Error("侧栏「成片台」项不在");
  fireEvent.click(navItem);
  await waitFor(() =>
    expect(document.querySelector('[data-testid="generation-ops-panel"]')).not.toBeNull(),
  );
}

function byTestId(id: string): HTMLElement {
  const el = document.querySelector(`[data-testid="${id}"]`);
  if (el === null) throw new Error(`testid 不在：${id}`);
  return el as HTMLElement;
}

function fillNodeId(value: string): void {
  fireEvent.change(byTestId("generation-ops-node-input"), { target: { value } });
}

describe("哨兵 F-02 · 成片台取消排队／取消生成", () => {
  it("① 未填节点 id 时两个取消钮禁用；填了才可点", async () => {
    boot();
    await enterOutputs();
    const queueCancel = byTestId("generation-ops-queue-cancel") as HTMLButtonElement;
    const generationCancel = byTestId("generation-ops-generation-cancel") as HTMLButtonElement;
    expect(queueCancel.disabled).toBe(true);
    expect(generationCancel.disabled).toBe(true);

    fillNodeId("  "); // 空白也不放行（trim 后为空）
    expect(queueCancel.disabled).toBe(true);

    fillNodeId("node-7");
    expect(queueCancel.disabled).toBe(false);
    expect(generationCancel.disabled).toBe(false);
  });

  it("②③ 取消排队 ⇒ POST /api/generation-queue/cancel「{node_id}」，回话 paused=true", async () => {
    const backend = boot();
    await enterOutputs();
    fillNodeId("node-7");
    fireEvent.click(byTestId("generation-ops-queue-cancel"));

    await waitFor(() =>
      expect(byTestId("generation-ops-action-note").textContent ?? "").toContain(
        "队列取消：paused=true",
      ),
    );
    const calls = backend.callsTo("/api/generation-queue/cancel");
    expect(calls.length).toBe(1);
    expect(calls[0]?.method).toBe("POST");
    expect(calls[0]?.body).toEqual({ node_id: "node-7" });
  });

  it("②③ 取消生成 ⇒ POST /api/generation/cancel「{node_id}」，回话 task_ids 上屏", async () => {
    const backend = boot();
    await enterOutputs();
    fillNodeId("node-7");
    fireEvent.click(byTestId("generation-ops-generation-cancel"));

    await waitFor(() =>
      expect(byTestId("generation-ops-action-note").textContent ?? "").toContain(
        "生成取消：cancelled=true · task_ids=[task-a，task-b]",
      ),
    );
    const calls = backend.callsTo("/api/generation/cancel");
    expect(calls.length).toBe(1);
    expect(calls[0]?.method).toBe("POST");
    // ★ 不带 preserve_original（只在 === true 时出现）
    expect(calls[0]?.body).toEqual({ node_id: "node-7" });
  });

  it("③ 失败档：后端 {code,message} 原话上屏且 role=alert", async () => {
    window.location.hash = "#/home";
    installMockBackend([
      { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
      { method: "GET", path: "/api/generation-queue/summary", respond: QUEUE_SUMMARY },
      { method: "GET", path: "/api/generate/metrics", respond: METRICS },
      {
        method: "POST",
        path: "/api/generation-queue/cancel",
        status: 500,
        respond: { code: "QUEUE_CANCEL_FAILED", message: "队列取消失败：节点正在收尾" },
      },
    ]);
    render(<App />);
    await enterOutputs();
    fillNodeId("node-7");
    fireEvent.click(byTestId("generation-ops-queue-cancel"));

    await waitFor(() => {
      const note = byTestId("generation-ops-action-note");
      expect(note.getAttribute("role")).toBe("alert");
      expect(note.textContent ?? "").toContain("队列取消失败：节点正在收尾");
    });
  });
});
