/** CanvasView 的建节点接线集成测 —— 本包的主链路：
 * 空画布 → 双击空白 → 菜单 → 点 文本 → POST 建节点（假 fetch 那一跳换成假函数）
 * → 重读画布 → 节点上屏 → 菜单关闭。
 *
 * 这一份是"断言有牙"的那颗牙：谁把这条链改坏（双击不开菜单 / 坐标没取整 /
 * 建完不重读 / 菜单不关），谁就会在这里红。
 *
 * jsdom 垫片与 `CanvasSearchOverlay.test.tsx` 同一套（React Flow 测量/矩阵的环境能力）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ComponentType } from "react";
import { useReactFlow, useViewport, type NodeProps } from "@xyflow/react";
import { useCanvasCreateRefresh } from "./canvasRefresh";
import { requestCanvasNodeFocus } from "../search/canvasFocusChannel";
import type { CanvasFlowNode } from "./flowTypes";
import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import {
  getWorkspaceCacheTag,
  resetWorkspaceCacheTagForTests,
} from "../api/workspaceTag";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient, WorkflowOption } from "./generationTaskApi";
import type { MediaLibrary } from "../upload/mediaLibrary";
import {
  ExecuteGroupClientProvider,
  type ExecuteGroupResult,
  type GroupExecutionStatusResult,
} from "../nodes/groupExecutionApi";
import {
  GROUP_STATUS_POLL_BACKOFF_FACTOR,
  GROUP_STATUS_POLL_INITIAL_DELAY_MS,
  GROUP_STATUS_POLL_MAX_DELAY_MS,
} from "../nodes/GroupNode";
import {
  consumeHomeQuickStart,
  requestHomeQuickStart,
} from "../shell/homeQuickStartChannel";

const FLOW_WIDTH = 800;
const FLOW_HEIGHT = 600;
const NODE_WIDTH = 160;
const NODE_HEIGHT = 80;

/** ★ 2026-10-27：建节点入口**两条并存**——底部工具栏（七钮/三态模式）＋双击空白（恢复）。 */
const TOOLBAR_TEXT_SELECTOR = '[data-action-ui-id="canvas.toolbar-add-text"]';
const TOOLBAR_TABLE_SELECTOR = '[data-action-ui-id="canvas.toolbar-add-table"]';
const TOOLBAR_IMAGE_SELECTOR = '[data-action-ui-id="canvas.toolbar-add-image"]';
const TOOLBAR_WORKFLOW_SELECTOR = '[data-action-ui-id="canvas.toolbar-add-comfyui-workflow"]';
const ADD_NODE_MENU_SELECTOR = '[data-action-ui-id="canvas.add-node-menu"]';

/** 视口中心（jsdom 垫片：`.react-flow` 800×600 @ (0,0)，默认视口变换为恒等）。 */
const VIEWPORT_CENTER = { x: 400, y: 300 };

async function clickToolbar(container: HTMLElement, selector: string): Promise<void> {
  // 画布 ready 前工具栏在**禁用支**（另一组 DOM 元素）——先等整条就绪，再**重新取**按钮。
  // 先取元素再等会把句柄钉在旧那一组上（永远 disabled，实测踩过）。
  await waitFor(() =>
    expect(
      container
        .querySelector('[data-action-ui-id="canvas.toolbar"]')
        ?.getAttribute("data-canvas-ready"),
    ).toBe("true"),
  );
  const button = container.querySelector(selector);
  if (!(button instanceof HTMLElement)) throw new Error(`工具栏钮不在：${selector}`);
  fireEvent.click(button);
}

/** 等建节点菜单上屏并返回它（后续点击一律 `within(menu)`——工具栏上也有同名文字）。 */
async function findAddNodeMenu(): Promise<HTMLElement> {
  return waitFor(() => {
    const menu = document.querySelector(ADD_NODE_MENU_SELECTOR);
    expect(menu, "建节点菜单没出现").not.toBeNull();
    return menu as HTMLElement;
  });
}

class LayoutResizeObserver implements ResizeObserver {
  private readonly callback: ResizeObserverCallback;
  private readonly notified = new Set<Element>();

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
  }

  observe(target: Element): void {
    if (this.notified.has(target)) return;
    this.notified.add(target);
    const rect = target.getBoundingClientRect();
    const contentRect = {
      x: rect.x,
      y: rect.y,
      top: rect.top,
      left: rect.left,
      right: rect.right,
      bottom: rect.bottom,
      width: rect.width,
      height: rect.height,
      toJSON: () => ({}),
    };
    this.callback([{ target, contentRect } as unknown as ResizeObserverEntry], this);
  }

  unobserve(target: Element): void {
    this.notified.delete(target);
  }

  disconnect(): void {
    this.notified.clear();
  }
}

// jsdom 也没有 `DOMMatrixReadOnly`——xyflow 的 `updateNodeInternals` 拿它从
// 视口的 computed transform 里抠出 zoom。垫片只提供那一格（与搜索包测试同款）。
class DOMMatrixReadOnlyShim {
  readonly m22: number;

  constructor(transform?: string) {
    const scale = /scale\(([-0-9.]+)\)/.exec(transform ?? "");
    const matrix = /matrix\(([^)]+)\)/.exec(transform ?? "");
    this.m22 = scale ? Number(scale[1]) : matrix ? Number(matrix[1].split(",")[3]) : 1;
  }
}

function installLayoutShim(): void {
  vi.stubGlobal("ResizeObserver", LayoutResizeObserver);
  vi.stubGlobal("DOMMatrixReadOnly", DOMMatrixReadOnlyShim);
  Element.prototype.getBoundingClientRect = function getBoundingClientRect(this: Element): DOMRect {
    const isFlow = this.classList?.contains("react-flow");
    const isNode = this.classList?.contains("react-flow__node");
    const width = isFlow ? FLOW_WIDTH : isNode ? NODE_WIDTH : 0;
    const height = isFlow ? FLOW_HEIGHT : isNode ? NODE_HEIGHT : 0;
    return {
      x: 0,
      y: 0,
      top: 0,
      left: 0,
      right: width,
      bottom: height,
      width,
      height,
      toJSON: () => ({}),
    } as DOMRect;
  };
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get(this: HTMLElement): number {
      const isFlow = this.classList?.contains("react-flow");
      const isNode = this.classList?.contains("react-flow__node");
      return isFlow ? FLOW_WIDTH : isNode ? NODE_WIDTH : 0;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: HTMLElement): number {
      const isFlow = this.classList?.contains("react-flow");
      const isNode = this.classList?.contains("react-flow__node");
      return isFlow ? FLOW_HEIGHT : isNode ? NODE_HEIGHT : 0;
    },
  });
}

function emptyCanvas(): CanvasFile {
  return { version: 1, mode: "workflow", nodes: [], edges: [] };
}

function canvasWithOneNode(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "created-node",
        type: "text",
        positions: { workflow: { x: 200, y: 151 } },
        assetId: "asset-created",
        data: { path: "Untitled.md", name: "Untitled.md" },
      },
    ],
    edges: [],
  };
}

function makeClient(
  initial: CanvasFile,
  /** 可选的"第几次拉画布给什么 / 抛什么"——只给"拉不回来"那类边界用例用（见下）。 */
  onPull?: (pullIndex: number) => CanvasFile,
): CanvasDocumentClient & {
  getCanvas: ReturnType<typeof vi.fn>;
  setCanvas: (next: CanvasFile) => void;
} {
  let current = initial;
  let pulls = 0;
  const getCanvas = vi.fn(async () => {
    pulls += 1;
    return onPull ? onPull(pulls) : current;
  });
  const saveCanvas = vi.fn<() => Promise<SaveResult>>(async () => ({ ok: true }));
  return {
    getCanvas,
    saveCanvas,
    setCanvas: (next: CanvasFile) => {
      current = next;
    },
  };
}

/** 一个"什么都不做"的假客户端——不碰生成任务那两条链的用例拿它把 prop 填上。 */
function noopGenerationTaskClient(): GenerationTaskClient {
  return {
    listWorkflows: vi.fn(async () => []),
    createGenerationTask: vi.fn(async () => ({ nodeId: "nobody" })),
  };
}

describe("CanvasView 建节点链路", () => {
  let client: ReturnType<typeof makeClient>;

  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("空画布：底栏「文本」→ 建节点（视口中心取整）→ 重读 → 节点上屏（不再有菜单）", async () => {
    client = makeClient(emptyCanvas());
    // 建路由 201 返回**之前**后端就已落盘——所以假实现里先换画布再回执，
    // 这样随后那次 load() 读到的就是带新节点的画布（真实时序同此）。
    const createTextNode = vi.fn<CreateTextNodeFn>(async () => {
      client.setCanvas(canvasWithOneNode());
      return {
        nodeId: "created-node",
        assetId: "asset-created",
        path: "Untitled.md",
        contentLength: 1,
        created: true,
      };
    });

    const registry = registerDefaultNodes(new NodeRegistry());
    const { container } = render(
      <CanvasView
        registry={registry}
        client={client}
        createTextNode={createTextNode}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );

    // 挂载即读：空画布就绪，一个节点都没有。
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0);

    // ★ 2026-10-27：点底栏「文本」——节点落在**视口中心**（取整），不再开菜单。
    await clickToolbar(container, TOOLBAR_TEXT_SELECTOR);

    // content 用包常量、position 取整（后端 _is_js_integer 只收整数）。
    await waitFor(() => {
      expect(createTextNode).toHaveBeenCalledTimes(1);
      expect(createTextNode).toHaveBeenCalledWith({
        content: "\n",
        position: VIEWPORT_CENTER,
      });
    });

    // 后端已落盘 → 重读画布 → 新节点上屏。
    await waitFor(() => {
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1);
    });
    expect(client.getCanvas.mock.calls.length).toBeGreaterThanOrEqual(2);

    // 工具栏这条入口**没有菜单**（它与旧的"双击 → 菜单"是两条路）。
    expect(screen.queryByText("添加节点")).not.toBeInTheDocument();
  });

  it("建节点失败：错误浮在工具栏上方，画布不变", async () => {
    client = makeClient(emptyCanvas());
    const createTextNode = vi.fn<CreateTextNodeFn>(async () => {
      throw new Error("canvas request failed: connection refused");
    });

    const registry = registerDefaultNodes(new NodeRegistry());
    const { container } = render(
      <CanvasView
        registry={registry}
        client={client}
        createTextNode={createTextNode}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );

    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });

    await clickToolbar(container, TOOLBAR_TEXT_SELECTOR);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    // 不静默：错误里写清是哪一种节点、原因是什么。
    expect(screen.getByRole("alert").textContent).toContain("建文本节点失败");
    expect(screen.getByRole("alert").textContent).toContain("connection refused");
    expect(screen.queryByText("添加节点")).not.toBeInTheDocument();
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0);
  });

  it("★ 双击空白仍打开建节点菜单（2026-10-27 恢复，与底栏并存）：菜单里点文本 → 建卡", async () => {
    client = makeClient(emptyCanvas());
    const createTextNode = vi.fn<CreateTextNodeFn>(async () => {
      client.setCanvas(canvasWithOneNode());
      return {
        nodeId: "created-node",
        assetId: "asset-created",
        path: "Untitled.md",
        contentLength: 1,
        created: true,
      };
    });
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={createTextNode}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    // 双击入口在画布 ready 之前不弹（防撤销基线被首载 reset 冲掉）。
    await waitFor(() =>
      expect(
        container
          .querySelector('[data-action-ui-id="canvas.toolbar"]')
          ?.getAttribute("data-canvas-ready"),
      ).toBe("true"),
    );

    fireEvent.dblClick(container.querySelector(".react-flow__pane") as HTMLElement, {
      clientX: 200.4,
      clientY: 150.6,
    });
    const menu = await findAddNodeMenu();
    fireEvent.click(await within(menu).findByText("文本"));

    await waitFor(() => {
      expect(createTextNode).toHaveBeenCalledWith({
        content: "\n",
        position: { x: 200, y: 151 },
      });
    });
    await waitFor(() =>
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1),
    );
  });

  it("三态模式组：默认选择；V/B/H 同步 aria-pressed；输入框聚焦不抢键；底栏按钮同源", async () => {
    client = makeClient(emptyCanvas());
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );
    await waitFor(() =>
      expect(
        container
          .querySelector('[data-action-ui-id="canvas.toolbar"]')
          ?.getAttribute("data-canvas-ready"),
      ).toBe("true"),
    );

    const mode = (id: string): HTMLElement => {
      const element = container.querySelector(`[data-action-ui-id="${id}"]`);
      if (!(element instanceof HTMLElement)) throw new Error(`模式钮不在：${id}`);
      return element;
    };
    const select = () => mode("canvas.toolbar-mode-select");
    const box = () => mode("canvas.toolbar-mode-box");
    const hand = () => mode("canvas.toolbar-mode-hand");
    const expectMode = async (expected: "select" | "box" | "hand"): Promise<void> => {
      await waitFor(() => {
        expect(select().getAttribute("aria-pressed")).toBe(String(expected === "select"));
        expect(box().getAttribute("aria-pressed")).toBe(String(expected === "box"));
        expect(hand().getAttribute("aria-pressed")).toBe(String(expected === "hand"));
      });
    };

    await expectMode("select");
    fireEvent.keyDown(window, { key: "b" });
    await expectMode("box");
    fireEvent.keyDown(window, { key: "h" });
    await expectMode("hand");
    fireEvent.keyDown(window, { key: "v" });
    await expectMode("select");

    // 输入框里按 H 是打字，不许切模式。
    const input = document.createElement("input");
    document.body.appendChild(input);
    fireEvent.keyDown(input, { key: "h", bubbles: true });
    await expectMode("select");
    input.remove();

    // 底栏按钮与键盘写同一个 state。
    fireEvent.click(box());
    await expectMode("box");
    fireEvent.click(hand());
    await expectMode("hand");
  });
});

// ── 「跑这一组」之后的轮询（P-04：状态口，2026-10-19）──────────────────
//
// 上面那条用例钉的是"建节点 → 重读"；这一段钉的是另一条链：
// 按一下 → 后端说"已开跑" → 前端**按 executionId 查只读状态口**（退避）
// → 状态口到 succeeded 才收梢 → **补拉一次画布**把产物套上（用的就是
// `CanvasView` 手里那个 client 的 `getCanvas`，不是另开一条请求）。
//
// ★ 画布变化**不是完成信号**：在途期间画布变了也不许收梢（`GroupNode.test.tsx`
// 逐拍钉；这里钉"整条链接上了"）。
// ★ 假定时器：节奏本身在 `GroupNode.test.tsx` 里逐拍钉，这里只钉"接上了、套上了"。

function canvasWithGroup(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "group-1",
        type: "group",
        positions: { workflow: { x: 0, y: 0 } },
        sizes: { workflow: { width: 480, height: 320 } },
        data: { label: "分组" },
      },
    ],
    edges: [],
  };
}

/** 后端跑完之后的画布：原来的组还在，多了一个产物节点（就是"产物回到画布"）。 */
function canvasWithGroupAndProduct(): CanvasFile {
  const file = canvasWithGroup();
  file.nodes.push({
    id: "product-1",
    type: "image",
    positions: { workflow: { x: 600, y: 0 } },
    assetId: "asset-product",
    data: { path: "out.png", name: "out.png" },
  });
  return file;
}

const STARTED_RESULT: ExecuteGroupResult = {
  executionId: "exec-canvas-1",
  totalLayers: 1,
  executableCount: 1,
  totalChildren: 1,
  skipped: { nonExecutableCount: 0 },
  message: "started",
  noop: false,
};

describe("CanvasView 跑这一组之后的轮询", () => {
  beforeEach(() => {
    installLayoutShim();
    vi.useFakeTimers();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  async function flushMicrotasks(times = 10): Promise<void> {
    await act(async () => {
      for (let index = 0; index < times; index += 1) await Promise.resolve();
    });
  }

  async function advance(ms: number): Promise<void> {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
      for (let index = 0; index < 10; index += 1) await Promise.resolve();
    });
  }

  it("已开跑 → 状态口 succeeded 才收梢 → 补拉一次画布 → 新节点自己上屏", async () => {
    const client = makeClient(canvasWithGroup());
    const executeGroup = vi.fn(async () => STARTED_RESULT);
    const getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({
        status: "succeeded",
        completed: 1,
        failed: 0,
        pending: 0,
        error_message: null,
      }),
    );
    const { container } = render(
      <ExecuteGroupClientProvider value={{ executeGroup, getExecutionStatus }}>
        <CanvasView
          registry={registerDefaultNodes(new NodeRegistry())}
          client={client}
          createTextNode={vi.fn<CreateTextNodeFn>()}
          generationTaskClient={noopGenerationTaskClient()}
        />
      </ExecuteGroupClientProvider>,
    );

    await flushMicrotasks();
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1);
    const pullsBeforeClick = client.getCanvas.mock.calls.length;

    fireEvent.click(screen.getByTestId("group-run-button"));
    await flushMicrotasks();
    expect(screen.getByTestId("group-run-button")).toHaveTextContent("跑着呢");
    // ★ P-316：点击那一刻先过「跑前落盘闸」（`refreshIfChanged`＝先落盘再拉）——
    // 这一发 GET 是**发 execute-group 之前**的那一次，此后在途期间不再拉。
    expect(client.getCanvas.mock.calls.length).toBe(pullsBeforeClick + 1);
    const pullsAfterRunStart = client.getCanvas.mock.calls.length;
    // 次序的牙：这一发 GET（落盘闸，真 controller 的 `refreshIfChanged`）先于
    // execute-group——后端读的是盘上快照，落盘没结算就不许发。
    expect(vi.mocked(client.getCanvas).mock.invocationCallOrder.at(-1)!).toBeLessThan(
      executeGroup.mock.invocationCallOrder[0]!,
    );
    // 还没到点：状态口一趟都没查、画布**不再**拉。
    expect(getExecutionStatus).not.toHaveBeenCalled();
    expect(client.getCanvas.mock.calls.length).toBe(pullsAfterRunStart);

    // 后台跑完：产物节点落了进去；状态口到终态。
    client.setCanvas(canvasWithGroupAndProduct());
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);

    // 状态口只查一次就收梢；画布走的就是挂载那次同一条口（`getCanvas`），且只补拉一次。
    expect(getExecutionStatus).toHaveBeenCalledTimes(1);
    expect(getExecutionStatus).toHaveBeenCalledWith("exec-canvas-1");
    expect(client.getCanvas.mock.calls.length).toBe(pullsAfterRunStart + 1);
    // ★ 新的那份真被套上了：产物节点在屏上，组还在（状态没被重建丢掉）。
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(2);
    const notice = screen.getByTestId("group-run-notice");
    expect(notice).toHaveAttribute("data-run-status", "done");
    expect(notice).toHaveTextContent("执行完成");
    // P-04 边界①：完成语义只到"执行终态"，不许说"画布已更新"/"跑完了"。
    expect(notice).not.toHaveTextContent("画布已更新");
    expect(notice).not.toHaveTextContent("跑完了");

    // 终态即停：再推几拍也不查状态、不拉画布、不重发 execute-group。
    await advance(GROUP_STATUS_POLL_MAX_DELAY_MS * 3);
    expect(getExecutionStatus).toHaveBeenCalledTimes(1);
    expect(client.getCanvas.mock.calls.length).toBe(pullsAfterRunStart + 1);
    expect(executeGroup).toHaveBeenCalledTimes(1);
  });

  it("状态一直 running ⇒ 一直盯着（画布变了也不算完成）；终态才停", async () => {
    const client = makeClient(canvasWithGroup());
    const executeGroup = vi.fn(async () => STARTED_RESULT);
    const getExecutionStatus = vi
      .fn<() => Promise<GroupExecutionStatusResult>>()
      .mockResolvedValue({ status: "running", completed: 0, failed: 0, pending: 1, error_message: null })
      .mockResolvedValueOnce({ status: "running", completed: 0, failed: 0, pending: 1, error_message: null })
      .mockResolvedValueOnce({ status: "running", completed: 0, failed: 0, pending: 1, error_message: null })
      .mockResolvedValueOnce({ status: "running", completed: 0, failed: 0, pending: 1, error_message: null })
      .mockResolvedValueOnce({
        status: "succeeded",
        completed: 1,
        failed: 0,
        pending: 0,
        error_message: null,
      });
    const { container } = render(
      <ExecuteGroupClientProvider value={{ executeGroup, getExecutionStatus }}>
        <CanvasView
          registry={registerDefaultNodes(new NodeRegistry())}
          client={client}
          createTextNode={vi.fn<CreateTextNodeFn>()}
          generationTaskClient={noopGenerationTaskClient()}
        />
      </ExecuteGroupClientProvider>,
    );

    await flushMicrotasks();
    const pullsBeforeClick = client.getCanvas.mock.calls.length;
    fireEvent.click(screen.getByTestId("group-run-button"));
    await flushMicrotasks();
    // ★ P-316：跑前落盘闸多发的那一次 GET（此后在途期间不拉）。
    expect(client.getCanvas.mock.calls.length).toBe(pullsBeforeClick + 1);
    const pullsAfterRunStart = client.getCanvas.mock.calls.length;

    // 画布先变了（快子产物落盘），但状态口还在 running——不许把它当完成。
    client.setCanvas(canvasWithGroupAndProduct());
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS);
    await advance(GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR);
    await advance(
      GROUP_STATUS_POLL_INITIAL_DELAY_MS * GROUP_STATUS_POLL_BACKOFF_FACTOR ** 2,
    );

    // 三拍退避各查一次；在途期间一趟画布都不拉（画布变化不是完成信号）。
    expect(getExecutionStatus).toHaveBeenCalledTimes(3);
    expect(client.getCanvas.mock.calls.length).toBe(pullsAfterRunStart);
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute(
      "data-run-status",
      "running",
    );
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1);

    // 下一拍（封顶 8s）状态口到终态：收梢 + 补拉一次画布。
    await advance(GROUP_STATUS_POLL_MAX_DELAY_MS);
    expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "done");
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(2);
    expect(client.getCanvas.mock.calls.length).toBe(pullsAfterRunStart + 1);

    // 终态即停 + 全程只发过一次 execute-group。
    await advance(GROUP_STATUS_POLL_MAX_DELAY_MS * 3);
    expect(getExecutionStatus).toHaveBeenCalledTimes(4);
    expect(executeGroup).toHaveBeenCalledTimes(1);
  });
});

// ── 开一个生成任务（任务 9 第 2 段-b，2026-09-28）──────────────────────────
//
// 这条链的**起点**：渲染器本地建卡是 `commands.addNode` 一族（打包产物中按函数名可搜），
// 我方没有本地画布那一层 ⇒ 走第 1 段接的那条 `POST /api/canvas/generation-task`。
//
// ★ 让卡上屏用的那条口是**任务 7 那条刷新缝**（`CanvasView` 里 `refreshCanvas` →
// `controller.refreshIfChanged`），**不是**新造一条拉画布的请求，也没有推送层：
// 判据就在下面第一条用例里——拉画布次数长在**同一个 `client.getCanvas`** 上。
//
// ★ 三条"没做成"的边界各一条用例（简报：不许说"基本可用"）：
// 建卡失败 / 建好了但画布里没看见它 / 建好了但画布拉不回来——三种都要**出声**，
// 因为"看不见卡"与"建好了"在屏幕上长得一模一样。

const WORKFLOW: WorkflowOption = {
  workflowId: "h3_t2v",
  displayName: "图生视频",
  mediaType: "video",
};

/** 建卡之后盘上的画布：多了一张空的生成任务卡（**没有 assetId**，与后端造的形状同款）。 */
function canvasWithTaskCard(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "card-1",
        type: "video",
        positions: { workflow: { x: 200, y: 151 } },
        data: { model_id: "h3_t2v" },
        isEmpty: true,
      },
    ],
    edges: [],
  };
}

describe("CanvasView 开生成任务", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  function makeGenerationTaskClient(
    onCreate: GenerationTaskClient["createGenerationTask"],
  ): GenerationTaskClient {
    return { listWorkflows: vi.fn(async () => [WORKFLOW]), createGenerationTask: onCreate };
  }

  /** 底栏「ComfyUI 工作流」→ 清单直达 → 挑那一条（所有用例共用的开头）。 */
  async function openAndPick(container: HTMLElement): Promise<void> {
    await clickToolbar(container, TOOLBAR_WORKFLOW_SELECTOR);
    const menu = await findAddNodeMenu();
    fireEvent.click(await within(menu).findByText("图生视频"));
  }

  it("底栏「ComfyUI 工作流」→ 挑一条 → 建卡（视口中心取整）→ 用同一条拉画布的口让卡上屏 → 菜单关", async () => {
    const client = makeClient(emptyCanvas());
    // 与建文本节点那条同一个时序：后端 201 回给前端**之前**就已落盘。
    const createGenerationTask = vi.fn<GenerationTaskClient["createGenerationTask"]>(
      async () => {
        client.setCanvas(canvasWithTaskCard());
        return { nodeId: "card-1" };
      },
    );
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={makeGenerationTaskClient(createGenerationTask)}
      />,
    );

    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0);
    const pullsBeforePick = client.getCanvas.mock.calls.length;

    await openAndPick(container);

    // 落点取整（视口中心；工具栏自己算屏幕中心、画布侧只负责取整）。
    await waitFor(() => {
      expect(createGenerationTask).toHaveBeenCalledTimes(1);
      expect(createGenerationTask).toHaveBeenCalledWith(WORKFLOW, VIEWPORT_CENTER);
    });

    // ★ 卡上屏：拉的是**同一个 client 的那条口**（没有第二条、没有推送层）。
    await waitFor(() => {
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1);
    });
    expect(client.getCanvas.mock.calls.length).toBeGreaterThan(pullsBeforePick);

    await waitFor(() => {
      expect(screen.queryByText("添加节点")).not.toBeInTheDocument();
    });
  });

  it("建卡失败：错误留在菜单里，画布不变", async () => {
    const client = makeClient(emptyCanvas());
    const createGenerationTask = vi.fn(async () => {
      throw new Error("modelId must not be empty");
    });
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={makeGenerationTaskClient(createGenerationTask)}
      />,
    );
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });

    await openAndPick(container);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert").textContent).toContain("modelId must not be empty");
    expect(screen.getByText("添加节点")).toBeInTheDocument();
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0);
  });

  it("★ 建好了、再拉回来的画布里却没有它：明说「已经建好」，别让人以为没建成而重复点", async () => {
    // 拉回来的画布**一直没变**（那张卡没落进盘里）⇒ 刷新缝按设计回 false。
    const client = makeClient(emptyCanvas());
    const createGenerationTask = vi.fn(async () => ({ nodeId: "card-9" }));
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={makeGenerationTaskClient(createGenerationTask)}
      />,
    );
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });

    await openAndPick(container);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    const message = screen.getByRole("alert").textContent ?? "";
    expect(message).toContain("已经建好");
    expect(message).toContain("card-9");
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0);
  });

  it("★ 建好了、画布却拉不回来：明说（卡在盘上，别重复点）", async () => {
    const client = makeClient(emptyCanvas(), (pullIndex) => {
      if (pullIndex > 1) throw new Error("connection refused");
      return emptyCanvas();
    });
    const createGenerationTask = vi.fn(async () => ({ nodeId: "card-7" }));
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={makeGenerationTaskClient(createGenerationTask)}
      />,
    );
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });

    await openAndPick(container);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    const message = screen.getByRole("alert").textContent ?? "";
    expect(message).toContain("已经建好");
    expect(message).toContain("connection refused");
  });
});

// ── 建媒体卡（图片/视频/音频 三支，2026-10-10 夜班链A·包 A1）──────────────────
//
// 这一条链的**起点**是菜单那三支（`canvas.menu-add-image/-video/-audio`）；
// 把"建本地空节点 + 之后在节点上挑资产"压成
// "列已入 vault 的资产 → 挑一个 → POST /api/canvas/media-node 落卡"。
// 上传那一支走插件上传的链（`handleUploadFile` → `handlePluginInsertMediaNode`）；
// 先 POST /api/upload，再以回执里的相对路径建卡。
//
// ★ 与生成任务那条链**唯一不同**的一格：媒体卡幂等（后端默认 `allowDuplicate:false`），
// 同一个资产第二次进来回 `reused: true` 且画布**不会变**——所以"画布没变化"只有在
// **非** reused 时才是失败（下面第 4 / 5 条各钉一边）。

const MEDIA_ASSET = { assetId: "a1", path: "image/alpha.png", name: "alpha.png" };

/** 建卡之后盘上的画布：多了一张带 assetId 的媒体卡。 */
function canvasWithMediaCard(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "media-1",
        type: "image",
        positions: { workflow: { x: 200, y: 151 } },
        assetId: "a1",
        data: { path: "image/alpha.png", name: "alpha.png" },
      },
    ],
    edges: [],
  };
}

function makeMediaLibrary(overrides: Partial<MediaLibrary> = {}): MediaLibrary {
  return {
    listAssets: vi.fn(async () => [MEDIA_ASSET]),
    uploadFile: vi.fn(async () => ({
      relative: "photo.png",
      path: "photo.png",
      staged: false,
      assetId: "a9",
    })),
    createMediaNode: vi.fn(async () => ({
      nodeId: "media-1",
      assetId: "a1",
      assetType: "image",
      reused: false,
    })),
    // H2/H3 两口（A3 加进 `MediaLibrary` 的）：本文件的用例不碰导入，给"空表"假实现即可
    // ——必带改动（接口加方法 ⇒ 既有的假实现要跟上），不是本文件的行为改变。
    importExternal: vi.fn(async () => ({ imported: [], errors: [] })),
    importUrls: vi.fn(async () => ({ imported: [], errors: [] })),
    ...overrides,
  };
}

describe("CanvasView 建媒体卡", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  /** 底栏「图片」→ 菜单**直接落在媒体屏** → 挑那一个（所有用例共用的开头）。 */
  async function openAndPickMedia(container: HTMLElement): Promise<void> {
    await clickToolbar(container, TOOLBAR_IMAGE_SELECTOR);
    const menu = await findAddNodeMenu();
    fireEvent.click(await within(menu).findByText("alpha.png"));
  }

  it("底栏「图片」→ 挑一个 → 建卡（视口中心取整）→ 用同一条拉画布的口让卡上屏 → 菜单关", async () => {
    const client = makeClient(emptyCanvas());
    const mediaLibrary = makeMediaLibrary({
      createMediaNode: vi.fn(async () => {
        // 与另两条同一时序：后端 201 回给前端**之前**就已落盘。
        client.setCanvas(canvasWithMediaCard());
        return { nodeId: "media-1", assetId: "a1", assetType: "image", reused: false };
      }),
    });
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
        mediaLibrary={mediaLibrary}
      />,
    );

    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0);
    const pullsBeforePick = client.getCanvas.mock.calls.length;

    await openAndPickMedia(container);

    // 落点取整 + assetPath 就是那一行的 path。
    await waitFor(() => {
      expect(mediaLibrary.createMediaNode).toHaveBeenCalledTimes(1);
      expect(mediaLibrary.createMediaNode).toHaveBeenCalledWith({
        assetPath: "image/alpha.png",
        position: VIEWPORT_CENTER,
      });
    });

    // ★ 卡上屏：拉的是**同一个 client 的那条口**（没有第二条、没有推送层）。
    await waitFor(() => {
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1);
    });
    expect(client.getCanvas.mock.calls.length).toBeGreaterThan(pullsBeforePick);

    await waitFor(() => {
      expect(screen.queryByText("添加节点")).not.toBeInTheDocument();
    });
  });

  it("空工作区起步：选一个文件 → 先传（POST /api/upload）→ 以回执里的相对路径建卡 → 上屏 → 菜单关", async () => {
    const client = makeClient(emptyCanvas());
    const mediaLibrary = makeMediaLibrary({
      createMediaNode: vi.fn(async () => {
        client.setCanvas(canvasWithMediaCard());
        return { nodeId: "media-1", assetId: "a9", assetType: "image", reused: false };
      }),
    });
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
        mediaLibrary={mediaLibrary}
      />,
    );
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });

    await clickToolbar(container, TOOLBAR_IMAGE_SELECTOR);
    const uploadMenu = await findAddNodeMenu();
    await within(uploadMenu).findByText("alpha.png");

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(["x"], "photo.png", { type: "image/png" });
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => {
      expect(mediaLibrary.uploadFile).toHaveBeenCalledTimes(1);
      expect(mediaLibrary.uploadFile).toHaveBeenCalledWith(file);
      // 建卡用的是**上传回执里的相对路径**，不是本地文件名（服务端可能改过名）。
      expect(mediaLibrary.createMediaNode).toHaveBeenCalledWith({
        assetPath: "photo.png",
        position: VIEWPORT_CENTER,
      });
    });
    await waitFor(() => {
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1);
    });
    await waitFor(() => {
      expect(screen.queryByText("添加节点")).not.toBeInTheDocument();
    });
  });

  it("建卡失败：错误留在菜单里，画布不变", async () => {
    const client = makeClient(emptyCanvas());
    const mediaLibrary = makeMediaLibrary({
      createMediaNode: vi.fn(async () => {
        throw new Error("asset not found: image/alpha.png");
      }),
    });
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
        mediaLibrary={mediaLibrary}
      />,
    );
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });

    await openAndPickMedia(container);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.getByRole("alert").textContent).toContain("asset not found");
    expect(screen.getByText("添加节点")).toBeInTheDocument();
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0);
  });

  it("★ 幂等命中（reused:true）且画布没变：**不是**失败——菜单照关、不出声", async () => {
    // 同一个资产第二次进来（或它本来就在画布上）：后端回 reused:true，画布不变。
    const client = makeClient(canvasWithMediaCard());
    const mediaLibrary = makeMediaLibrary({
      createMediaNode: vi.fn(async () => ({
        nodeId: "media-1",
        assetId: "a1",
        assetType: "image",
        reused: true,
      })),
    });
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
        mediaLibrary={mediaLibrary}
      />,
    );
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });
    await waitFor(() => {
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1);
    });

    await clickToolbar(container, TOOLBAR_IMAGE_SELECTOR);
    // 菜单那一行：**先在菜单里找**——单独跑时 `screen` 也能撞对，但整目录一起跑时
    // 画布那张卡的同名文字会先被找到（`image/alpha.png` 两处都有，实测踩过）。
    const menu = await findAddNodeMenu();
    const pathCell = await within(menu).findByText("image/alpha.png");
    fireEvent.click(pathCell.closest("button") as HTMLElement);
    await waitFor(() => {
      expect(mediaLibrary.createMediaNode).toHaveBeenCalledTimes(1);
    });

    await waitFor(() => {
      expect(screen.queryByText("添加节点")).not.toBeInTheDocument();
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("★ 不是幂等命中、画布却一直没变：明说「已经建好」，别让人以为没建成而重复点", async () => {
    const client = makeClient(emptyCanvas());
    const mediaLibrary = makeMediaLibrary(); // createMediaNode 回 reused:false，但盘上没变
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
        mediaLibrary={mediaLibrary}
      />,
    );
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });

    await openAndPickMedia(container);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    const message = screen.getByRole("alert").textContent ?? "";
    expect(message).toContain("已经建好");
    expect(message).toContain("media-1");
  });

  it("建好了、画布却拉不回来：明说（卡在盘上，别重复点）", async () => {
    const client = makeClient(emptyCanvas(), (pullIndex) => {
      if (pullIndex > 1) throw new Error("connection refused");
      return emptyCanvas();
    });
    const mediaLibrary = makeMediaLibrary();
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
        mediaLibrary={mediaLibrary}
      />,
    );
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });

    await openAndPickMedia(container);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    const message = screen.getByRole("alert").textContent ?? "";
    expect(message).toContain("已经在画布上");
    expect(message).toContain("connection refused");
  });

  it("★ 文件传上去了、卡没建成：出声里要写清「文件已经传进工作区」（否则下一点会再传一份）", async () => {
    const client = makeClient(emptyCanvas());
    const mediaLibrary = makeMediaLibrary({
      createMediaNode: vi.fn(async () => {
        throw new Error("asset not found: photo.png");
      }),
    });
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
        mediaLibrary={mediaLibrary}
      />,
    );
    await waitFor(() => {
      expect(client.getCanvas).toHaveBeenCalledTimes(1);
    });

    await clickToolbar(container, TOOLBAR_IMAGE_SELECTOR);
    const failedUploadMenu = await findAddNodeMenu();
    await within(failedUploadMenu).findByText("alpha.png");
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(["x"], "photo.png", { type: "image/png" })] },
    });

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    const message = screen.getByRole("alert").textContent ?? "";
    expect(message).toContain("文件已经传进工作区");
    expect(message).toContain("photo.png");
    expect(screen.getByText("添加节点")).toBeInTheDocument();
  });
});

// ── 父先于子（体验条 #11，2026-10-10 夜班 A2）─────────────────────────────────
//
// 现场：MCP/后端建组（组追加在数组末尾）→ 重载画布后 console 反复刷
// `Parent node <id> not found. Please make sure that parent nodes are in front of their
// child nodes in the nodes array.`（E2E 累计 144 条），且拖组不带走孩子
// （`测试记录/画布实测/画布实测记录-20261009.md` 第 4 步·新发现②）。
// 修法：读回来的画布过一遍 `groupNodes.orderParentsBeforeChildren`（判据只有一份）。
//
// ★ 本用例是这条修的**牙**：把修正件从 `applyCanvasFile` 拿掉，它当场红
// （React Flow 的告警会出现在 console.warn 里，孩子也不再渲染在父节点 DOM 里面）。

describe("CanvasView 父先于子（#11）", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  /** 盘上那份＝后端/MCP 建组后的真形状：**组在数组末尾**。 */
  function canvasWithGroupLast(): CanvasFile {
    return {
      version: 1,
      mode: "workflow",
      nodes: [
        {
          id: "child-1",
          type: "image",
          positions: { workflow: { x: 30, y: 40 } },
          assetId: "asset-1",
          parentId: "group-1",
          data: { name: "一张图" },
        },
        {
          id: "plain-1",
          type: "text",
          positions: { workflow: { x: 300, y: 40 } },
          data: { name: "陪跑节点" },
        },
        {
          id: "group-1",
          type: "group",
          positions: { workflow: { x: 0, y: 0 } },
          size: { width: 400, height: 300 },
          data: { label: "分组" },
        },
      ],
      edges: [],
    };
  }

  it("★ 组在数组末尾的画布读回来：React Flow 不再报 Parent node 告警，孩子渲染在父节点里", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      const client = makeClient(canvasWithGroupLast());
      const { container } = render(
        <CanvasView
          registry={registerDefaultNodes(new NodeRegistry())}
          client={client}
          createTextNode={vi.fn<CreateTextNodeFn>()}
          generationTaskClient={noopGenerationTaskClient()}
        />,
      );

      await waitFor(() => {
        expect(container.querySelectorAll(".react-flow__node")).toHaveLength(3);
      });

      // ① 告警没了（RF 的告警原句见 `@xyflow/system/dist/esm/index.js:1739`）。
      const parentWarnings = warn.mock.calls.filter((call) =>
        String(call[0]).includes("Parent node"),
      );
      expect(parentWarnings).toEqual([]);

      // ② 三个节点都在（父子认不认得出来看①——**不**断言 DOM 嵌套：
      //    RF v12 的子节点并不嵌在父元素 DOM 里（实测过），拿它当判据是假牙）。
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(3);
    } finally {
      warn.mockRestore();
    }
  });
});

/** 建节点面（A 族）的**表格条目接线** —— 2026-10-11 夜班 A7。
 *
 * 与 §④ 的取证配套钉住两件事：
 * ① 菜单里有「表格」这一条（`canvas.menu-add-table`）；② 点它**发的是
 * `POST /api/canvas/table-node`**（一处登记偏离：菜单不走本地建，
 * 走这条口），坐标取整、建完重读画布让卡上屏。
 */
describe("CanvasView 表格条目（A7）", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("底栏「表格」→ writeTableNode（视口中心取整）→ 重读画布（不再有菜单）", async () => {
    const client = makeClient(emptyCanvas());
    const writeTableNode = vi.fn(async (_request: { position: { x: number; y: number } }) => ({
      nodeId: "t1",
      tablePath: ".stardust/tables/t1.htable",
      columnCount: 1,
      rowCount: 0,
      created: true,
    }));
    const { container } = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
        nodeOpsClient={{ writeTableNode } as never}
      />,
    );

    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    await clickToolbar(container, TOOLBAR_TABLE_SELECTOR);

    await waitFor(() => expect(writeTableNode).toHaveBeenCalledTimes(1));
    const request = writeTableNode.mock.calls[0][0];
    expect(Number.isInteger(request.position.x)).toBe(true);
    expect(Number.isInteger(request.position.y)).toBe(true);
    expect(request.position).toEqual(VIEWPORT_CENTER);
    // 重读画布那一条：`controller.load()` 会再拉一发。
    expect(client.getCanvas).toHaveBeenCalledTimes(2);
  });
});

/** 文件管理面入口（I 族，A6）—— **2026-10-30 用户令撤除**（「帮助 和文件 按钮都拿掉吧
 * 保持简洁」＋「相应的功能在其他地方都有」）。画布不再挂「文件」钮，也不再挂 `FilePanel`。
 *
 * `FilePanel` 组件本身还在（行为在 `web/src/files/FilePanel.test.tsx` 钉），但画布这一处
 * 撤掉后全仓**没有其他生产宿主**——这条已登记在回执/交付说明里，不在本文件假装有。
 */
describe("CanvasView 不再挂文件管理面入口（A6 → 2026-10-30 撤除）", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("文件入口钮与文件面板都不在画布上", async () => {
    const client = makeClient(emptyCanvas());
    render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );

    // 等画布首帧（底栏工具条在）再断言，避免拿"还没画"当"没有"。
    await waitFor(() =>
      expect(
        document.querySelector('[data-action-ui-id="canvas.tool-dock-trigger"]'),
      ).not.toBeNull(),
    );
    expect(screen.queryByTestId("canvas-files-launcher")).toBeNull();
    expect(screen.queryByTestId("canvas-files-panel")).toBeNull();
  });
});

// ════════════════════════════════════════════════════════════════════
// ★ A13（K 撤销）：键盘那一下 ＋ 右键面板菜单 —— `useKeyboardShortcuts` 的
//   `key === "z"` 支与 `CanvasPaneContextMenu` 两条
//。判据与坐标见 `web/src/undo/canvasHistory.ts` 模块头。
// ════════════════════════════════════════════════════════════════════

describe("★ A13 撤销（键盘 + 右键面板菜单）", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  /** 建一张卡（走建节点菜单那条真链）——它同时是"建卡记一条撤销条目"的实测。 */
  async function createOneCard(client: ReturnType<typeof makeClient>) {
    const createTextNode = vi.fn<CreateTextNodeFn>(async () => {
      client.setCanvas(canvasWithOneNode());
      return {
        nodeId: "created-node",
        assetId: "asset-created",
        path: "Untitled.md",
        contentLength: 1,
        created: true,
      };
    });
    const registry = registerDefaultNodes(new NodeRegistry());
    const utils = render(
      <CanvasView
        registry={registry}
        client={client}
        createTextNode={createTextNode}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    await clickToolbar(utils.container, TOOLBAR_TEXT_SELECTOR);
    await waitFor(() =>
      expect(utils.container.querySelectorAll(".react-flow__node")).toHaveLength(1),
    );
    return utils;
  }

  it("Ctrl+Z 撤销建卡 / Ctrl+Shift+Z 重做（window keydown 冒泡，先吞浏览器默认）", async () => {
    const client = makeClient(emptyCanvas());
    const { container } = await createOneCard(client);

    fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    await waitFor(() =>
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0),
    );

    fireEvent.keyDown(window, { key: "z", ctrlKey: true, shiftKey: true });
    await waitFor(() =>
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1),
    );
  });

  it("输入框里按 Ctrl+Z 不动画布（可编辑目标放行给输入框自己的撤销）", async () => {
    const client = makeClient(emptyCanvas());
    const { container } = await createOneCard(client);

    // 一个真输入控件（目标判据只看 target）：按键不该走到画布那条链上。
    const input = document.createElement("input");
    document.body.appendChild(input);
    fireEvent.keyDown(input, { key: "z", ctrlKey: true, bubbles: true });
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1);
    input.remove();
  });

  it("右键空白画布 → 面板菜单：「撤销/重做」两条上屏；撤销可点 → 卡被撤掉", async () => {
    const client = makeClient(emptyCanvas());
    const { container } = await createOneCard(client);
    const pane = container.querySelector(".react-flow__pane") as HTMLElement;

    fireEvent.contextMenu(pane, { clientX: 100, clientY: 100 });
    const undoItem = await screen.findByTestId("canvas-pane-undo");
    const redoItem = screen.getByTestId("canvas-pane-redo");
    // 锚点：埋在 data-action-ui-id 上（`canvas.pane-menu-undo/redo`）。
    expect(undoItem.getAttribute("data-action-ui-id")).toBe("canvas.pane-menu-undo");
    expect(redoItem.getAttribute("data-action-ui-id")).toBe("canvas.pane-menu-redo");
    // 有得撤、没得重做 ⇒ 一条可点一条禁用（`disabled: !canUndo / !canRedo`）。
    expect((undoItem as HTMLButtonElement).disabled).toBe(false);
    expect((redoItem as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(undoItem);
    await waitFor(() =>
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0),
    );
  });

  it("★ P-29：点「撤销」/「重做」后菜单自动收起（不等 Escape）", async () => {
    const client = makeClient(emptyCanvas());
    const { container } = await createOneCard(client);
    const pane = container.querySelector(".react-flow__pane") as HTMLElement;

    // ── 撤销：动作后父级 `setPaneMenu(null)`，整张菜单从 DOM 收走 ──
    fireEvent.contextMenu(pane, { clientX: 100, clientY: 100 });
    fireEvent.click(await screen.findByTestId("canvas-pane-undo"));
    await waitFor(() => expect(screen.queryByTestId("canvas-pane-undo")).toBeNull());
    await waitFor(() =>
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0),
    );

    // ── 重做：同一条关箱路径（两格都验，别只修一半）──
    fireEvent.contextMenu(pane, { clientX: 100, clientY: 100 });
    fireEvent.click(await screen.findByTestId("canvas-pane-redo"));
    await waitFor(() => expect(screen.queryByTestId("canvas-pane-redo")).toBeNull());
    await waitFor(() =>
      expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1),
    );
  });

  it("★ P-27：MiniMap 带专属层级钩子（节点浮钮必须压在它上面）", async () => {
    const client = makeClient(emptyCanvas());
    render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));

    // Why 只钉类名：层叠是 CSS 的事，jsdom 不排版；真机判据在 e2e P-27
    //（`e2e/controls/tags-search.spec.ts` 的 fixture＋真点击）。这里钉的是"钩子还在"，
    // 谁把 className 摘掉，样式表那条层级规则会静默失效。
    const minimap = await screen.findByTestId("rf__minimap");
    expect(minimap.className).toContain("canvas-minimap");
  });

  it("没得撤时右键面板菜单：「撤销」是禁用的（canUndo 假）", async () => {
    const client = makeClient(emptyCanvas());
    render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));

    const pane = document.querySelector(".react-flow__pane") as HTMLElement;
    fireEvent.contextMenu(pane, { clientX: 100, clientY: 100 });
    const undoItem = await screen.findByTestId("canvas-pane-undo");
    expect((undoItem as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("CanvasView · 工作区身份对齐（P-131）", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    // 模块级标记会跨用例存活——本组改过它，收尾必须清掉（否则后面的用例拼出带标记的 URL）。
    resetWorkspaceCacheTagForTests();
  });

  it("挂载时先取工作区身份、再读画布：节点渲染前媒体缓存标记已就位", async () => {
    const order: string[] = [];
    const base = makeClient(emptyCanvas());
    const client: CanvasDocumentClient = {
      getCanvas: vi.fn(async () => {
        order.push("canvas");
        return base.getCanvas();
      }),
      saveCanvas: base.saveCanvas,
    };
    const loadWorkspaceDir = vi.fn(async () => {
      order.push("workspace");
      return "D:\\ws\\第一格";
    });

    render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        loadWorkspaceDir={loadWorkspaceDir}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );

    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    // 顺序就是这条修复的承重点：反过来写的话，第一张图会先用旧 URL 发出去一次。
    expect(order).toEqual(["workspace", "canvas"]);
    expect(getWorkspaceCacheTag()).toBe("D:\\ws\\第一格");
  });
});

/** H21（UX-07）：首页快捷开始 → 画布收件 → 菜单落点。 */
describe("H21 首页快捷开始跨层桥（UX-07）", () => {
  beforeEach(() => {
    installLayoutShim();
    consumeHomeQuickStart();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    consumeHomeQuickStart();
  });

  function renderHomeQuickStartCanvas(
    createTextNode: CreateTextNodeFn = vi.fn<CreateTextNodeFn>(),
  ) {
    const client = makeClient(emptyCanvas());
    const view = render(
      <CanvasView
        registry={registerDefaultNodes(new NodeRegistry())}
        client={client}
        createTextNode={createTextNode}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );
    return { ...view, client, createTextNode };
  }

  async function waitCanvasReady(
    client: ReturnType<typeof makeClient>,
    container: HTMLElement,
  ): Promise<void> {
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(
        container
          .querySelector('[data-action-ui-id="canvas.toolbar"]')
          ?.getAttribute("data-canvas-ready"),
      ).toBe("true"),
    );
    // 桥量的是 CanvasView 的外层容器；jsdom 不做布局，给它一份与视口同尺寸的盒。
    const canvasRoot = container.querySelector(".relative.min-h-0.flex-1") as HTMLElement;
    Object.defineProperty(canvasRoot, "getBoundingClientRect", {
      configurable: true,
      value: () =>
        ({
          x: 0,
          y: 0,
          top: 0,
          left: 0,
          right: FLOW_WIDTH,
          bottom: FLOW_HEIGHT,
          width: FLOW_WIDTH,
          height: FLOW_HEIGHT,
          toJSON: () => ({}),
        }) as DOMRect,
    });
  }

  function menuAnchor(): HTMLElement {
    const anchors = Array.from(
      document.querySelectorAll<HTMLElement>('span[aria-hidden="true"].fixed.size-0'),
    );
    const anchor = anchors.find(
      (element) => element.style.left !== "" && element.style.top !== "",
    );
    expect(anchor, "建节点菜单的 0×0 锚点不在").not.toBeUndefined();
    return anchor as HTMLElement;
  }

  it("text ⇒ 类型屏；锚点在视口中心；点「文本」建在该画布坐标", async () => {
    const createTextNode = vi.fn<CreateTextNodeFn>(async () => ({
      nodeId: "n1",
      assetId: "a1",
      path: "Untitled.md",
      contentLength: 1,
      created: true,
    }));
    const { container, client } = renderHomeQuickStartCanvas(createTextNode);
    await waitCanvasReady(client, container);

    requestHomeQuickStart("text");
    const menu = await findAddNodeMenu();
    expect(menu.querySelector('[data-action-ui-id="canvas.menu-add-text"]')).not.toBeNull();
    expect(menu.querySelector('[data-action-ui-id="asset-picker.create-blank"]')).toBeNull();
    const anchor = menuAnchor();
    expect(anchor.style.left).toBe(`${VIEWPORT_CENTER.x}px`);
    expect(anchor.style.top).toBe(`${VIEWPORT_CENTER.y}px`);

    fireEvent.click(within(menu).getByText("文本"));
    await waitFor(() =>
      expect(createTextNode).toHaveBeenCalledWith({
        content: "\n",
        position: VIEWPORT_CENTER,
      }),
    );
  });

  it("image ⇒ 媒体屏（图片）；不落类型屏", async () => {
    const { container, client } = renderHomeQuickStartCanvas();
    await waitCanvasReady(client, container);

    requestHomeQuickStart("image");
    const menu = await findAddNodeMenu();
    expect(menu.querySelector('[data-action-ui-id="asset-picker.create-blank"]')).not.toBeNull();
    expect(menu.textContent).toContain("选择资源 · 图片");
    expect(menu.querySelector('[data-action-ui-id="canvas.menu-add-text"]')).toBeNull();
    const anchor = menuAnchor();
    expect(anchor.style.left).toBe(`${VIEWPORT_CENTER.x}px`);
    expect(anchor.style.top).toBe(`${VIEWPORT_CENTER.y}px`);
  });

  it("video ⇒ 媒体屏（视频），不是图片档", async () => {
    const { container, client } = renderHomeQuickStartCanvas();
    await waitCanvasReady(client, container);

    requestHomeQuickStart("video");
    const menu = await findAddNodeMenu();
    expect(menu.textContent).toContain("选择资源 · 视频");
    expect(menu.textContent).not.toContain("选择资源 · 图片");
  });
});

// ── 批次 12 补测：CanvasView 接线缺口（zoom 阈值 / 焦点桥 / 开层 context / reload 拒绝）──

/** reload 的结局槽：错误页会卸载探针组件，只能写到组件外再断言。 */
const probeReloadOutcome = { value: "pending" };

/** 探针节点（覆写 text 类型）：显示当前视口 zoom，并提供两档 `setViewport`。 */
function CanvasProbeNode() {
  const flow = useReactFlow();
  const viewport = useViewport();
  return (
    <div>
      <button
        type="button"
        data-testid="probe-zoom-out"
        onClick={() => {
          void flow.setViewport({ x: 0, y: 0, zoom: 0.1 });
        }}
      >
        out
      </button>
      <button
        type="button"
        data-testid="probe-zoom-in"
        onClick={() => {
          void flow.setViewport({ x: 0, y: 0, zoom: 0.5 });
        }}
      >
        in
      </button>
      <span data-testid="probe-zoom-value">{viewport.zoom.toFixed(3)}</span>
    </div>
  );
}
const CanvasProbe = CanvasProbeNode as unknown as ComponentType<NodeProps<CanvasFlowNode>>;

/** 探针节点：把 `useCanvasCreateRefresh().reload()` 的结局写进模块级槽。 */
function ReloadProbeNode() {
  const createRefresh = useCanvasCreateRefresh();
  return (
    <button
      type="button"
      data-testid="probe-reload"
      onClick={() => {
        void (async () => {
          if (createRefresh === null) {
            probeReloadOutcome.value = "no-provider";
            return;
          }
          try {
            await createRefresh.reload();
            probeReloadOutcome.value = "resolved";
          } catch (error) {
            probeReloadOutcome.value = error instanceof Error ? error.message : String(error);
          }
        })();
      }}
    >
      reload
    </button>
  );
}
const ReloadProbe = ReloadProbeNode as unknown as ComponentType<NodeProps<CanvasFlowNode>>;

function twoFarTextNodes(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
      { id: "t2", type: "text", positions: { workflow: { x: 3000, y: 0 } }, data: { name: "乙" } },
    ],
    edges: [],
  };
}

function imageCardCanvas(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "media-1",
        type: "image",
        positions: { workflow: { x: 0, y: 0 } },
        assetId: "a1",
        data: { name: "生成卡", path: "media/card.png" },
      },
    ],
    edges: [],
  };
}

describe("批次 12 补测：CanvasView 的四处接线缺口", () => {
  beforeEach(() => {
    installLayoutShim();
    probeReloadOutcome.value = "pending";
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  function renderWithProbe(
    client: ReturnType<typeof makeClient>,
    probe: ComponentType<NodeProps<CanvasFlowNode>>,
  ) {
    const registry = registerDefaultNodes(new NodeRegistry());
    registry.register({ type: "text" }, probe);
    return render(
      <CanvasView
        registry={registry}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );
  }

  async function openDetailAndClick(opTestId: string): Promise<void> {
    await waitFor(() =>
      expect(document.querySelector('[data-testid="media-node-detail-open"]')).not.toBeNull(),
    );
    fireEvent.click(document.querySelector('[data-testid="media-node-detail-open"]') as HTMLElement);
    await waitFor(() =>
      expect(document.querySelector('[data-testid="media-node-detail-dialog"]')).not.toBeNull(),
    );
    fireEvent.click(await screen.findByTestId(opTestId));
  }

  it("缩放跨过 0.15 阈值 ⇒ 容器类 canvas-node-headers-hidden 跟着切，回到阈值上自动摘", async () => {
    const client = makeClient(twoFarTextNodes());
    const { container } = renderWithProbe(client, CanvasProbe);
    await waitFor(() => expect(container.querySelectorAll(".react-flow__node")).toHaveLength(2));
    const root = container.firstElementChild as HTMLElement;
    await waitFor(() => expect(root.classList.contains("canvas-node-headers-hidden")).toBe(false));

    fireEvent.click(container.querySelector('[data-testid="probe-zoom-out"]') as HTMLElement);
    await waitFor(() => expect(root.classList.contains("canvas-node-headers-hidden")).toBe(true));

    fireEvent.click(container.querySelector('[data-testid="probe-zoom-in"]') as HTMLElement);
    await waitFor(() => expect(root.classList.contains("canvas-node-headers-hidden")).toBe(false));
  });

  it("CanvasFocusBridge：跨层焦点请求把视口挪到目标（zoom 到 maxZoom 1）且不选中", async () => {
    const client = makeClient(twoFarTextNodes());
    const { container } = renderWithProbe(client, CanvasProbe);
    await waitFor(() => expect(container.querySelectorAll(".react-flow__node")).toHaveLength(2));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="probe-zoom-value"]')).not.toBeNull(),
    );
    // 先钉初始整幅 fit 的 zoom 不是 1（两节点相距 3000）；否则「没接线也恰好 1.000」会假绿。
    await waitFor(() =>
      expect(container.querySelector('[data-testid="probe-zoom-value"]')?.textContent).not.toBe(
        "1.000",
      ),
    );

    act(() => {
      requestCanvasNodeFocus("t1");
    });

    await waitFor(
      () =>
        expect(container.querySelector('[data-testid="probe-zoom-value"]')?.textContent).toBe(
          "1.000",
        ),
      { timeout: 5_000 },
    );
    expect(container.querySelectorAll(".react-flow__node.selected")).toHaveLength(0);
  });

  it("扩图入口 ⇒ CanvasView 的扩图层 context 真挂出（outpaint-mode-overlay）", async () => {
    const client = makeClient(imageCardCanvas());
    const registry = registerDefaultNodes(new NodeRegistry());
    const { container } = render(
      <CanvasView
        registry={registry}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );
    await waitFor(() =>
      expect(container.querySelector('[data-testid="canvas-media-node"]')).not.toBeNull(),
    );
    await openDetailAndClick("media-node-edit-outpaint");
    await waitFor(() => expect(screen.getByTestId("outpaint-mode-overlay")).toBeInTheDocument());
    expect(screen.queryByTestId("media-node-detail-dialog")).toBeNull();
  });

  it("框选入口 ⇒ CanvasView 的框选层 context 真挂出（region-select-overlay）", async () => {
    const client = makeClient(imageCardCanvas());
    const registry = registerDefaultNodes(new NodeRegistry());
    const { container } = render(
      <CanvasView
        registry={registry}
        client={client}
        createTextNode={vi.fn<CreateTextNodeFn>()}
        generationTaskClient={noopGenerationTaskClient()}
      />,
    );
    await waitFor(() =>
      expect(container.querySelector('[data-testid="canvas-media-node"]')).not.toBeNull(),
    );
    await openDetailAndClick("media-node-edit-redraw");
    await waitFor(() => expect(screen.getByTestId("region-select-overlay")).toBeInTheDocument());
    expect(screen.queryByTestId("media-node-detail-dialog")).toBeNull();
  });

  it("refreshAfterCreate.reload 失败 ⇒ 转成拒绝「画布没能重新读回来」，页面进错误态", async () => {
    const client = makeClient(twoFarTextNodes());
    const { container } = renderWithProbe(client, ReloadProbe);
    await waitFor(() =>
      expect(container.querySelector('[data-testid="probe-reload"]')).not.toBeNull(),
    );

    client.getCanvas.mockRejectedValueOnce(new Error("重载又失败"));
    fireEvent.click(container.querySelector('[data-testid="probe-reload"]') as HTMLElement);

    await waitFor(() => expect(probeReloadOutcome.value).toBe("画布没能重新读回来"));
    await waitFor(() => expect(screen.getByText(/画布加载失败/)).toBeInTheDocument());
    expect(screen.getByText(/重载又失败/)).toBeInTheDocument();
  });
});
