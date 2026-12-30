/** P-25 第一笔：全局搜索面从画布层提到壳层 —— 钉三件事。
 *
 * 1. **非工作台页点顶栏搜索钮 ⇒ 对话框真开**（修复前：监听只挂在画布层，
 *    首页/项目页上那颗钮"看得见、点了没反应"）。
 * 2. **非工作台页选中一条画布结果 ⇒ 导航到工作台，且焦点请求在画布挂载后被消费
 *    （视口真挪到那个节点）**——这是"导航 + 定位"跨层通道的端到端凭据；
 *    从首页点时事件一定早于画布挂载（画布随 `#/workspace` 才挂），pending 槽不许丢请求。
 * 3. **工作台页仍只有一个对话框**（防"壳层挂一份、画布层没删"的双挂载回归）。
 *
 * 本件渲染**真 App**（与 `App.entries.test.tsx` 同一路数）：顶栏在 `App.tsx`、
 * 搜索面在壳层、画布在 `#/workspace` 上——三处拼起来才测得到这条链。
 * 网络边界只换 `fetch`，画布/焦点调度器/对话框全走真代码。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import App from "./App";
import { installLayoutShim } from "./canvas/canvasTestkit";
import { OPEN_GLOBAL_SEARCH_EVENT } from "./search/searchConstants";
import { consumePendingCanvasFocus } from "./search/canvasFocusChannel";

const SEARCH_TRIGGER_SELECTOR = '[data-action-ui-id="global-search.trigger"]';

const NODE_ALPHA = { id: "n-alpha", x: 0, name: "甲" };
const NODE_BETA = { id: "n-beta", x: 4000, name: "乙" };

/** 画布文档：两个文本节点相距 4000 —— 焦点 fitView 落到乙与"全图 fit"落点差得开，
 * 视口读数才有判据（单个节点时两种 fit 落点相同，测不出"真定位了"）。
 * 节点**不带 `path`**：文本节点有 path 会去读正文（`/api/files/content`），
 * 本件只关心视口，不为它再造一条假路由。 */
function canvasDocument(): unknown {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: NODE_ALPHA.id,
        type: "text",
        positions: { workflow: { x: NODE_ALPHA.x, y: 0 } },
        data: { name: NODE_ALPHA.name },
      },
      {
        id: NODE_BETA.id,
        type: "text",
        positions: { workflow: { x: NODE_BETA.x, y: 0 } },
        data: { name: NODE_BETA.name },
      },
    ],
    edges: [],
  };
}

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

function installFetchMock(): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    // 顺序要紧：`/api/canvas/search` 也以 `/api/canvas` 开头，先判更长的那个。
    if (url.includes("/api/canvas/search")) {
      return jsonResponse({
        count: 1,
        matches: [{ id: NODE_BETA.id, type: "text", name: NODE_BETA.name }],
      });
    }
    if (url.includes("/api/canvas")) return jsonResponse(canvasDocument());
    if (url.includes("/api/workspace")) return jsonResponse({ dir: "D:\\ws\\" });
    if (url.includes("/api/files/mention-search")) {
      return jsonResponse({ items: [], truncated: false });
    }
    if (url.includes("/api/projects")) {
      return jsonResponse({ root: "D:\\", current: "D:\\ws", projects: [] });
    }
    // 其余端点（标签名册 / 资产表 / 授权探针等）给一个空壳，别让画布挂载半路炸。
    return jsonResponse({
      version: 1,
      mode: "workflow",
      nodes: [],
      edges: [],
      items: [],
      projects: [],
      tags: [],
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function viewportTransform(): string {
  const viewport = document.querySelector(".react-flow__viewport");
  return viewport instanceof HTMLElement ? viewport.style.transform : "";
}

function parseTranslateX(transform: string): number {
  const match = /translate\(([-0-9.]+)px/.exec(transform);
  return match ? Number(match[1]) : Number.NaN;
}

function openSearchFromTopbar(container: HTMLElement): void {
  fireEvent.click(container.querySelector(SEARCH_TRIGGER_SELECTOR) as HTMLElement);
}

beforeEach(() => {
  installLayoutShim();
  window.location.hash = "";
  // 模块级 pending 槽会跨用例存活——每条用例从"没有挂起请求"起步。
  consumePendingCanvasFocus();
});

afterEach(() => {
  cleanup();
  window.location.hash = "";
  consumePendingCanvasFocus();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("P-25 全局搜索面在壳层", () => {
  it("① 首页点顶栏搜索钮 ⇒ 对话框打开（修复前：首页没有监听者，点了没反应）", async () => {
    installFetchMock();
    window.location.hash = "#/home";
    const { container } = render(<App />);
    await waitFor(() => expect(container.querySelector('[data-shell-page="home"]')).not.toBeNull());

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    openSearchFromTopbar(container);

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
  });

  it("② 首页选中画布结果 ⇒ 导航到工作台，画布挂载后消费焦点请求（视口真挪到那个节点）", async () => {
    installFetchMock();
    window.location.hash = "#/home";
    const { container } = render(<App />);
    await waitFor(() => expect(container.querySelector('[data-shell-page="home"]')).not.toBeNull());
    expect(window.location.hash).toBe("#/home");

    openSearchFromTopbar(container);
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });
    fireEvent.click(await screen.findByRole("option", { name: /乙/ }));

    // 先导航：工作台页真渲染（画布挂上）。
    await waitFor(() => expect(window.location.hash).toBe("#/workspace"));
    await waitFor(() => expect(document.querySelector(".react-flow")).not.toBeNull());

    // 再定位：pending 槽被画布挂载后消费 ⇒ 焦点调度器 fitView 到乙。
    // 乙在 x=4000（视口 800 宽、maxZoom 1）⇒ 终值 translateX 应远小于 -1000；
    // "全图 fit"的落点约 +115，两者分得开。
    await waitFor(
      () => expect(parseTranslateX(viewportTransform())).toBeLessThan(-1000),
      { timeout: 3000 },
    );

    // 既有事实：点搜索结果**只挪视口、不选中**（`search/useCanvasFocus.ts` 头注第 1 条）。
    expect(document.querySelectorAll(".react-flow__node.selected")).toHaveLength(0);
  });

  it("③ 工作台页（默认落地）搜索仍可用，且只有一个对话框（防双挂载回归）", async () => {
    installFetchMock();
    const { container } = render(<App />);
    await waitFor(() => expect(document.querySelector(".react-flow")).not.toBeNull());

    fireEvent(window, new Event(OPEN_GLOBAL_SEARCH_EVENT));
    await screen.findByRole("dialog");
    expect(screen.getAllByRole("dialog")).toHaveLength(1);

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });
    expect(await screen.findByRole("option", { name: /乙/ })).toBeInTheDocument();
    // 输入后也只有一个（不是两个实例各开各的）。
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    // 顶栏那颗钮也在，且同一实例可再次唤起。
    expect(container.querySelector(SEARCH_TRIGGER_SELECTOR)).not.toBeNull();
  });
});
