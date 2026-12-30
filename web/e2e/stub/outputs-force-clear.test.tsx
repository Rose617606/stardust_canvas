/**
 * 哨兵 · F-03 成片台：清账（崩溃兜底）—— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）F-03。路线（从入口走）：首页 → 侧栏「成片台」→
 * `GenerationOpsPanel` → 「节点动作」段：填节点 id → 点「清账（崩溃兜底）」。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 钮在；未填节点 id 时禁用，填了才可点
 *   ② 请求对   —— `POST /api/generation/ledger/force-clear`，体 `{node_id}`
 *   ③ 结果可见 —— 「清账：clearedRecords=2 · nodeReset=true」上屏；
 *                 失败时后端 `{code,message}` 原话上屏且 `role=alert`
 *
 * 覆盖面：清账成功档＋失败档（含请求体形状）。
 * 不覆盖面：真布局／真网络／后端行为；账本真正清空的语义（后端契约层另管）；
 *   取消两动作（F-02 另立）。
 * 依据：`generationOps/generationOpsApi.ts`（`forceClearLedger` 描述表）、
 *   `generationOps/generationOpsConstants.ts`（路径与 `ForceClearResult` 三格）、
 *   `generationOps/GenerationOpsPanel.tsx`（`generation-ops-force-clear` 锚与回话文案）。
 * 刀：**外部脚本（不在本文件内），本文件不含变异动作；刀本次未复跑**。级别 **弱**（e1 2026-10-17 定级）。
 *   跑没跑过：**已演练 2026-10-17**（见本笔交付报告；E 盘 `F03-哨兵-两刀/`）；
 *     本文件测试本次复跑 **2 passed**（标签清理前后同数）。
 *   红形状（据交付报告）：刀A（不填 id）⇒ **①③红**；刀B（回体 `clearedRecords` 改值）⇒ **③红**。
 *   证明到哪：桩层 ①钮／②真路径与体／③回话上屏；**不证明**真网关、真布局、账本真正清空的语义。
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

const QUEUE_SUMMARY = { queued: 0, running: 0, total: 0, updatedAt: 1000, items: [] };
const METRICS = {
  active_generation_records: { total: 0, by_phase: {}, by_disposition: {} },
};
const FORCE_CLEAR = { ok: true, clearedRecords: 2, nodeReset: true };

function boot(): ReturnType<typeof installMockBackend> {
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    { method: "GET", path: "/api/generation-queue/summary", respond: QUEUE_SUMMARY },
    { method: "GET", path: "/api/generate/metrics", respond: METRICS },
    {
      method: "POST",
      path: "/api/generation/ledger/force-clear",
      status: 201,
      respond: FORCE_CLEAR,
    },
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

describe("哨兵 F-03 · 成片台清账（崩溃兜底）", () => {
  it("①②③ 填节点 id → 清账 ⇒ POST 体 {node_id}，回话 clearedRecords/nodeReset 上屏", async () => {
    const backend = boot();
    await enterOutputs();
    const button = byTestId("generation-ops-force-clear") as HTMLButtonElement;
    expect(button.disabled).toBe(true);

    fillNodeId("node-9");
    expect(button.disabled).toBe(false);
    fireEvent.click(button);

    await waitFor(() =>
      expect(byTestId("generation-ops-action-note").textContent ?? "").toContain(
        "清账：clearedRecords=2 · nodeReset=true",
      ),
    );
    const calls = backend.callsTo("/api/generation/ledger/force-clear");
    expect(calls.length).toBe(1);
    expect(calls[0]?.method).toBe("POST");
    expect(calls[0]?.body).toEqual({ node_id: "node-9" });
  });

  it("③ 失败档：后端 {code,message} 原话上屏且 role=alert", async () => {
    window.location.hash = "#/home";
    installMockBackend([
      { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
      { method: "GET", path: "/api/generation-queue/summary", respond: QUEUE_SUMMARY },
      { method: "GET", path: "/api/generate/metrics", respond: METRICS },
      {
        method: "POST",
        path: "/api/generation/ledger/force-clear",
        status: 500,
        respond: { code: "LEDGER_CLEAR_FAILED", message: "清账失败：账本仍被占用" },
      },
    ]);
    render(<App />);
    await enterOutputs();
    fillNodeId("node-9");
    fireEvent.click(byTestId("generation-ops-force-clear"));

    await waitFor(() => {
      const note = byTestId("generation-ops-action-note");
      expect(note.getAttribute("role")).toBe("alert");
      expect(note.textContent ?? "").toContain("清账失败：账本仍被占用");
    });
  });
});
