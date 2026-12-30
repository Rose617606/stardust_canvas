/** 成片台页（P-304 重构后）的行为契约。
 *
 * ## 这一页现在只装「看进度」（P-304，2026-10-28）
 *
 * 用户 2026-10-27 手测判词：「成片台 看任务进度 没有问题，但是二次加工，
 * 应该在画布中进行」——生成观测（进度/观测）是成片台本职，**保留不动**；
 * 二次加工五卡**整段迁出**：
 *
 * | 卡 | 去处 |
 * |---|---|
 * | 抽音／转写 | **视频卡上本来就有**（`CARD_VIDEO_EDIT_OPS`：音频分离/字幕生成）——面板那份是重复入口（P-304 实锤的"同一批操作两个入口"） |
 * | 拼接／合成音视频／对口型 | **视频卡的连线加工**（`edit/connectOps.ts`：卡是主输入、上游连线是辅输入；对口型带提示词对话框，P-318 三条随迁） |
 *
 * 钉三件事（每一件都是"改坏了会红"）：
 * ① 页头是「成片台」；
 * ② ★ **生成观测挂载、媒体编辑面板不再挂载**——面板回来 ⇒ 本件红（那正是 P-304 判过的双入口病）；
 * ③ ★ 观测段挂在**页面主体里、不在对话框里**。
 *
 * 面板一律打桩：本件测的是**页**（谁在哪儿、什么时候挂）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { OutputsPage } from "./OutputsPage";

vi.mock("../../generationOps/GenerationOpsPanel", () => ({
  GenerationOpsPanel: () => <div data-testid="panel-generation-ops" />,
}));
vi.mock("../../edit/MediaEditPanel", () => ({
  MediaEditPanel: () => <div data-testid="panel-media-edit" />,
}));

afterEach(cleanup);

describe("OutputsPage", () => {
  it("页头写着「成片台」", () => {
    render(<OutputsPage />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("成片台");
  });

  it("★ 生成观测挂载（P-304 判词：看任务进度没有问题——保留不动）", () => {
    render(<OutputsPage />);
    expect(screen.getByTestId("panel-generation-ops")).toBeInTheDocument();
  });

  it("★ 媒体编辑面板不再挂载（P-304：二次加工五卡迁画布，页面不留第二入口）", () => {
    render(<OutputsPage />);
    expect(screen.queryByTestId("panel-media-edit")).toBeNull();
  });

  it("★ 页面说明把五卡的去处说清（迁走了不能让人找不到）", () => {
    render(<OutputsPage />);
    const description = screen.getByText(/画布/);
    expect(description.textContent).toContain("抽音");
    expect(description.textContent).toContain("转写");
    expect(description.textContent).toContain("拼接");
    expect(description.textContent).toContain("对口型");
  });

  it("★ 观测段在页面主体里、不在对话框里", () => {
    render(<OutputsPage />);
    const panel = screen.getByTestId("panel-generation-ops");
    expect(panel.closest('[data-shell-page="outputs"]')).not.toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

/** UX-10（审计 §5.6）：页签与默认档。 */
describe("OutputsPage · UX-10 页签", () => {
  function clientsWith(files: { name: string; absolutePath: string }[]) {
    return {
      generationOps: {
        queueSummary: async () => ({
          queued: 0,
          running: 0,
          total: 0,
          updatedAt: Date.now(),
          items: [],
        }),
        cancelQueuedNode: async () => ({ ok: true, paused: false }),
        cancelGeneration: async () => ({ ok: true, cancelled: false, task_ids: [] }),
        retryGeneration: async () => ({ ok: true, nodeId: "", executionId: "" }),
        forceClearLedger: async () => ({ ok: true, clearedRecords: 0, nodeReset: false }),
        queryTask: async () => ({ ok: true, task_id: "t", status: "processing" as const }),
        metrics: async () => ({ active_generation_records: { total: 0, by_phase: {}, by_disposition: {} } }),
      },
      projects: {
        listProjects: async () => ({
          projects: [
            {
              name: "当前项目",
              dir: "D:/ws",
              canvasPath: "D:/ws/canvas.json",
              isCurrent: true,
              updatedAt: 1,
              createdAt: 0,
            },
          ],
        }),
      },
      media: { scanMedia: async () => ({ files }) },
      baseUrl: "http://gw.test",
    };
  }

  it("两个页签：最近完成 / 队列", async () => {
    render(<OutputsPage clients={clientsWith([]) as never} />);
    expect(await screen.findByRole("tab", { name: "最近完成" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "队列" })).toBeInTheDocument();
  });

  it("★ 有真实产物：默认停在「最近完成」", async () => {
    render(
      <OutputsPage
        clients={clientsWith([{ name: "a.png", absolutePath: "D:/ws/a.png" }]) as never}
      />,
    );
    await waitFor(() => {
      expect(screen.getAllByTestId("recent-output-item")).toHaveLength(1);
    });
    expect(screen.getByRole("tab", { name: "最近完成" })).toHaveAttribute("data-state", "active");
  });

  it("★ 无产物：默认切到「队列」；最近完成档留真实空态", async () => {
    render(<OutputsPage clients={clientsWith([]) as never} />);
    await waitFor(() => {
      expect(screen.getByRole("tab", { name: "队列" })).toHaveAttribute("data-state", "active");
    });
    // 空态真实存在（切回去能看到），不是假数据。
    expect(await screen.findByTestId("recent-outputs-empty")).toBeInTheDocument();
  });

  it("★ H30：两档 forceMount 的显隐由 data-state＋inactive:hidden 类承担（默认最近完成）", async () => {
    render(
      <OutputsPage
        clients={clientsWith([{ name: "a.png", absolutePath: "D:/ws/a.png" }]) as never}
      />,
    );
    await waitFor(() => {
      expect(screen.getAllByTestId("recent-output-item")).toHaveLength(1);
    });
    const recentContent = screen.getByTestId("outputs-tab-content-recent");
    const queueContent = screen.getByTestId("outputs-tab-content-queue");
    // jsdom 不算 Tailwind：只断 Radix 的 data-state 与唯一的隐藏类契约。
    expect(recentContent).toHaveAttribute("data-state", "active");
    expect(queueContent).toHaveAttribute("data-state", "inactive");
    expect(recentContent).toHaveClass("data-[state=inactive]:hidden");
    expect(queueContent).toHaveClass("data-[state=inactive]:hidden");
  });

  it("★ H30：点「队列」页签 ⇒ 两档 data-state 翻转（不用 toBeVisible）", async () => {
    render(
      <OutputsPage
        clients={clientsWith([{ name: "a.png", absolutePath: "D:/ws/a.png" }]) as never}
      />,
    );
    const queueTab = await screen.findByRole("tab", { name: "队列" });
    await waitFor(() => {
      expect(screen.getByTestId("outputs-tab-content-recent")).toHaveAttribute(
        "data-state",
        "active",
      );
    });
    fireEvent.mouseDown(queueTab, { button: 0, ctrlKey: false });
    fireEvent.click(queueTab);
    await waitFor(() => {
      expect(screen.getByTestId("outputs-tab-content-queue")).toHaveAttribute(
        "data-state",
        "active",
      );
      expect(screen.getByTestId("outputs-tab-content-recent")).toHaveAttribute(
        "data-state",
        "inactive",
      );
    });
  });

  it("★ H32：加载未完成时用户先点队列 ⇒ 加载回报不覆盖用户选择", async () => {
    // Why 对象持有 resolve：同 RecentOutputsPanel.test.tsx（let 变量在回调里赋值会被
    // TS 控制流窄化成 null，TS2349）。
    const scanDeferred: {
      resolve?: (value: { files: { name: string; absolutePath: string }[] }) => void;
    } = {};
    const clients = clientsWith([{ name: "a.png", absolutePath: "D:/ws/a.png" }]);
    clients.media = {
      scanMedia: () =>
        new Promise<{ files: { name: string; absolutePath: string }[] }>((resolve) => {
          scanDeferred.resolve = resolve;
        }),
    } as never;

    render(<OutputsPage clients={clients as never} />);
    const queueTab = await screen.findByRole("tab", { name: "队列" });
    fireEvent.mouseDown(queueTab, { button: 0, ctrlKey: false });
    fireEvent.click(queueTab);
    await waitFor(() => {
      expect(screen.getByTestId("outputs-tab-content-queue")).toHaveAttribute(
        "data-state",
        "active",
      );
    });

    // 加载此刻才回来，且产物数 > 0：若没有 userPicked 保护，onLoaded 会把档切回 recent。
    scanDeferred.resolve?.({ files: [{ name: "a.png", absolutePath: "D:/ws/a.png" }] });
    await waitFor(() => {
      expect(screen.getAllByTestId("recent-output-item")).toHaveLength(1);
    });
    expect(screen.getByTestId("outputs-tab-content-queue")).toHaveAttribute(
      "data-state",
      "active",
    );
    expect(screen.getByTestId("outputs-tab-content-recent")).toHaveAttribute(
      "data-state",
      "inactive",
    );
  });
});

