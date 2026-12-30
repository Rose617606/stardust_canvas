/** 建组入口的集成测（2026-09-29 前端两格包一）—— **判据 ② 的牙**：
 * 真点一下 ⇒ 落盘 file 里真出现组（组节点 + 成员 `parentId`）。
 *
 * 界面上的两条入口都在这里点：选择工具条（`canvas.group-button`）与节点右键菜单
 * （testId `canvas-group-from-menu`）。
 *
 * ## 选中是"真鼠标"做出来的（这条花了功夫，把结论钉在这）
 *
 * 选中走的是**节点自己的 click 处理器**（`@xyflow/react/dist/esm/index.js:2282-2296`
 * 的 `onSelectNodeHandler`），不是 d3-drag 的 start：默认 `nodeDragThreshold: 1`
 * （`:3331`）⇒ `XYDrag` 的 start 里 `nodeDragThreshold === 0` 那一格不成立
 * （`@xyflow/system/dist/esm/index.js:2279`），`startDrag`（`:2248-2271`，选中在它里面）
 * 要等**鼠标真动起来**（`distance > nodeDragThreshold`，`:2308`）才会跑。
 * 所以"点一下"在本环境 = mousedown + mouseup + click 三下（`pressNode`），
 * 只按 mousedown 是**选不中**的（实测过一次：工具条 `undefined`、选中集空）。
 *
 * ★ jsdom 这道坎：`view` **不许**经 `MouseEventInit` 传（jsdom 的接口校验会抛
 * "member view is not of type Window"，传 `window` / `document.defaultView` 都一样），
 * 而 d3-drag 要它两回——按下 `nodrag(event.view)`（`node_modules/d3-drag/src/nodrag.js:5`）、
 * 松开 `yesdrag(event.view, …)`（`node_modules/d3-drag/src/drag.js:76`）。
 * 办法：事件造出来之后在**实例**上定义同名自有属性把只读 getter 遮住，绕开构造期校验。
 * **两个事件都得补**——只补 mousedown 会在 mouseup 那一步炸
 * "Cannot read properties of null (reading 'document')"。
 *
 * ## ★ 不覆盖面（写死在用例说明里，回话里也要重复一遍）
 *
 * - **组几何只钉得住"落盘 file 里那两格"**：jsdom 里 React Flow **没有真尺寸**
 *   （`canvasTestkit.ts` 的垫片给的是固定框 / 元素自己声明的行内尺寸）⇒ 屏幕上
 *   "组框长什么样、盖住谁"验不了；
 * - **按钮/菜单"真点得动"是 DOM 事件级**（`fireEvent` 派发）——浏览器里那一套
 *   命中测试（谁盖住谁、pointer-events）在本环境不存在；
 * - 工具条**位置**（本包自选：容器顶部居中，不贴选区）没有判据。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createEvent } from "@testing-library/dom";
import { CanvasView } from "./CanvasView";
import { TECHNICAL_FAILURE_COPY } from "./errorCopy";
import { NodeRegistry } from "./NodeRegistry";
import { CanvasSaveError } from "../api/canvasClient";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { installLayoutShim, NODE_HEIGHT, NODE_WIDTH } from "./canvasTestkit";
import {
  GROUP_NODE_PADDING_BOTTOM,
  GROUP_NODE_PADDING_TOP,
  GROUP_NODE_PADDING_X,
  GROUP_NODE_PREFIX,
  GROUP_Z_INDEX,
  SAVE_DEBOUNCE_MS,
} from "./constants";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import {
  ExecuteGroupClientProvider,
  type ExecuteGroupResult,
  type GroupExecutionStatusResult,
} from "../nodes/groupExecutionApi";
import type { CanvasFile, CanvasNode, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

/** 画布：两个外散文本节点（t1 / t2），一个已有组 g0 带着两个孩子（c1 / c2）。
 *
 * t2 摆在 x=400：与 t1 的包围盒算出来是**好认的数**（见下面各断言的注释）。 */
function groupableCanvas(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
      { id: "t2", type: "text", positions: { workflow: { x: 400, y: 0 } }, data: { name: "乙" } },
      {
        id: "g0",
        type: "group",
        positions: { workflow: { x: 0, y: 400 } },
        size: { width: 200, height: 200 },
        sizes: { workflow: { width: 200, height: 200 } },
        data: {},
      },
      {
        id: "c1",
        type: "image",
        positions: { workflow: { x: 20, y: 440 } },
        parentId: "g0",
        data: { name: "丙" },
      },
      {
        id: "c2",
        type: "image",
        positions: { workflow: { x: 60, y: 440 } },
        parentId: "g0",
        data: { name: "丁" },
      },
    ],
    edges: [],
  };
}

function makeClient(initial: CanvasFile): CanvasDocumentClient & {
  saveCanvas: ReturnType<typeof vi.fn>;
  savedFiles: CanvasFile[];
} {
  const savedFiles: CanvasFile[] = [];
  const saveCanvas = vi.fn(async (file: CanvasFile): Promise<SaveResult> => {
    savedFiles.push(file);
    return { ok: true };
  });
  return {
    getCanvas: vi.fn(async () => structuredClone(initial)),
    saveCanvas,
    savedFiles,
  };
}

function noopCreateTextNode(): CreateTextNodeFn {
  // 泛型照 `CanvasView.test.tsx:186-193` 那处的写法（`created` 是字面量 `true`，不给泛型推成 boolean；~~:185~~ 是它上面那行）。
  return vi.fn<CreateTextNodeFn>(async () => ({
    nodeId: "nobody",
    assetId: "nobody",
    path: "nobody.md",
    contentLength: 1,
    created: true,
  }));
}

function noopGenerationTaskClient(): GenerationTaskClient {
  return {
    listWorkflows: vi.fn(async () => []),
    createGenerationTask: vi.fn(async () => ({ nodeId: "nobody" })),
  };
}

function renderCanvas(client: CanvasDocumentClient): { container: HTMLElement } {
  const registry = registerDefaultNodes(new NodeRegistry());
  return render(
    <CanvasView
      registry={registry}
      client={client}
      createTextNode={noopCreateTextNode()}
      generationTaskClient={noopGenerationTaskClient()}
    />,
  );
}

function nodeElement(container: HTMLElement, id: string): HTMLElement {
  const element = container.querySelector(`[data-testid="rf__node-${id}"]`);
  if (!(element instanceof HTMLElement)) throw new Error(`没找到节点元素：${id}`);
  return element;
}

function mouseEventWithView(
  type: "mousedown" | "mouseup",
  element: HTMLElement,
  init: MouseEventInit,
): MouseEvent {
  const event = (
    type === "mousedown" ? createEvent.mouseDown(element, init) : createEvent.mouseUp(element, init)
  ) as MouseEvent;
  Object.defineProperty(event, "view", { value: window, configurable: true });
  return event;
}

/** 点一下节点 ⇒ 它被选中（见模块头：mousedown + mouseup + click 三下）。
 * `multi` = 按住 Control 追加选中（React Flow 的默认多选键，`isMacOs()` 在 jsdom 里为假）。 */
function pressNode(container: HTMLElement, id: string, multi = false): void {
  if (multi) fireEvent.keyDown(document, { key: "Control", ctrlKey: true });
  const element = nodeElement(container, id);
  const init = { button: 0, ctrlKey: multi };
  fireEvent(element, mouseEventWithView("mousedown", element, init));
  fireEvent(window, mouseEventWithView("mouseup", element, init));
  fireEvent.click(element, { ctrlKey: multi });
}

function toolbarButton(): HTMLButtonElement | null {
  return document.querySelector('[data-action-ui-id="canvas.group-button"]');
}

function groupFromMenuButton(): HTMLButtonElement | null {
  return document.querySelector('[data-testid="canvas-group-from-menu"]');
}

function noticeElement(): HTMLElement | null {
  return document.querySelector('[data-testid="canvas-group-notice"]');
}

/** 画布水合完了没：节点元素都上屏了才算（工具条那口子要水合后才有判据）。 */
function nodesRendered(container: HTMLElement): boolean {
  return container.querySelectorAll(".react-flow__node").length > 0;
}

/** 屏幕上被判为选中的节点 id（`selected` 那个类由 React Flow 按节点状态挂）。 */
function selectedNodeIds(container: HTMLElement): string[] {
  return [...container.querySelectorAll(".react-flow__node.selected")]
    .map((element) => element.getAttribute("data-id") ?? "")
    .sort();
}

/** 等过落盘防抖那一格（80ms）再多一点——用来断言"**没**落盘"。 */
async function settleDebounce(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, SAVE_DEBOUNCE_MS + 40));
}

function nodesById(file: CanvasFile): Map<string, CanvasNode> {
  return new Map(file.nodes.map((node) => [node.id, node]));
}

function newGroupNode(file: CanvasFile): CanvasNode {
  const group = file.nodes.find((node) => node.id.startsWith(GROUP_NODE_PREFIX));
  if (!group) throw new Error(`落盘 file 里没有组节点：${file.nodes.map((n) => n.id).join("、")}`);
  return group;
}

/** 本文件的单测上限：这几个用例驱动**真 React Flow**（挂载 + 测量 + 落盘防抖），
 * 全量并行跑时 jsdom 环境本身就吃几十秒——默认 5s 的规格上限实测会假超时
 * （2026-09-29 全量跑：`Test timed out in 5000ms`，是同一条用例在单跑时 0.4s 过的）。 */
const INTEGRATION_TIMEOUT_MS = 20_000;

describe("CanvasView · 建组入口（本地改节点 + 常规落盘）", () => {
  let client: ReturnType<typeof makeClient>;

  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("点两下外散节点 ⇒ 工具条露出；点「分组」⇒ 落盘 file 里真出现组（成员 parentId + 相对坐标 + 组排在成员前）", async () => {
    client = makeClient(groupableCanvas());
    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    // 还没选：工具条不露面。
    expect(toolbarButton()).toBeNull();

    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(toolbarButton()).not.toBeNull());
    const button = toolbarButton()!;
    expect(button.disabled).toBe(false);

    fireEvent.click(button);
    await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());

    const file = client.savedFiles.at(-1)!;
    const group = newGroupNode(file);
    const byId = nodesById(file);

    // ① 组节点自己：原点 = 成员包围盒左上 − 内边距（**与尺寸无关的那一格**，钉死）。
    expect(group.type).toBe("group");
    expect(group.positions.workflow).toEqual({ x: 0 - GROUP_NODE_PADDING_X, y: 0 - GROUP_NODE_PADDING_TOP });
    // 尺寸：本环境里成员量出来是垫片的固定框（`NODE_WIDTH × NODE_HEIGHT`）⇒
    // 组框 = 成员包围盒 + 内边距。**这是环境给的数**（浏览器里的真尺寸不在本判据内）。
    expect(group.size).toEqual({
      width: 400 + NODE_WIDTH - 0 + GROUP_NODE_PADDING_X * 2,
      height: NODE_HEIGHT + GROUP_NODE_PADDING_TOP + GROUP_NODE_PADDING_BOTTOM,
    });
    expect(group.sizes?.workflow).toEqual(group.size);
    expect(group.meta).toEqual({ zIndex: GROUP_Z_INDEX });

    // ② 成员：`parentId` 指向组，坐标换成**组内相对**（绝对 − 组原点；420 = 400 + 24 也说得通）。
    expect(byId.get("t1")!.parentId).toBe(group.id);
    expect(byId.get("t1")!.positions.workflow).toEqual({
      x: GROUP_NODE_PADDING_X,
      y: GROUP_NODE_PADDING_TOP,
    });
    expect(byId.get("t2")!.parentId).toBe(group.id);
    expect(byId.get("t2")!.positions.workflow).toEqual({
      x: 400 + GROUP_NODE_PADDING_X,
      y: GROUP_NODE_PADDING_TOP,
    });

    // ③ 组节点排在成员**前面**（React Flow v12 的父先于子；登记过的偏离 ①）。
    const order = file.nodes.map((node) => node.id);
    expect(order.indexOf(group.id)).toBeLessThan(order.indexOf("t1"));
    expect(order.indexOf(group.id)).toBeLessThan(order.indexOf("t2"));

    // ④ 没被选中的一点没动：g0 与它的两个孩子原样。
    expect(byId.get("g0")!.positions.workflow).toEqual({ x: 0, y: 400 });
    expect(byId.get("c1")!.parentId).toBe("g0");
    expect(byId.get("c1")!.positions.workflow).toEqual({ x: 20, y: 440 });
    expect(byId.get("c2")!.positions.workflow).toEqual({ x: 60, y: 440 });
    expect(file.nodes).toHaveLength(6);
    expect(file.edges).toEqual([]);
  }, INTEGRATION_TIMEOUT_MS);

  it("选中不够两个 ⇒ 工具条不露面（≥2 才露；不按多选键时后一下替换前一下）", async () => {
    client = makeClient(groupableCanvas());
    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    expect(toolbarButton()).toBeNull();

    pressNode(container, "t1");
    await waitFor(() => expect(selectedNodeIds(container)).toEqual(["t1"]));
    expect(toolbarButton()).toBeNull(); // 一个：不露

    pressNode(container, "t2"); // 不按多选键 ⇒ 选中集被**替换**
    await waitFor(() => expect(selectedNodeIds(container)).toEqual(["t2"]));
    expect(toolbarButton()).toBeNull();
    await settleDebounce();
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);

  it("选中里带一个组 ⇒ 判据放行（≥1 个外部）但本版不做并组：出声、画布一格不动", async () => {
    client = makeClient(groupableCanvas());
    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    pressNode(container, "t1");
    pressNode(container, "g0", true);
    await waitFor(() => expect(toolbarButton()).not.toBeNull());
    const button = toolbarButton()!;
    // `canGroup`：含组 ⇒ ≥1 个外部就放行（`groupNodes.ts:122-126`）——所以这里**可点**。
    expect(button.disabled).toBe(false);

    fireEvent.click(button);
    // 不静默：说清楚"本版只做建组"（不然用户看到的是"点了没反应"）。
    await waitFor(() => expect(noticeElement()?.textContent).toContain("本版只做建组"));
    await settleDebounce();
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);

  it("同一个组里的两个孩子 ⇒ 判据不放行（已经在组里的不算数）", async () => {
    client = makeClient(groupableCanvas());
    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    pressNode(container, "c1");
    pressNode(container, "c2", true);
    await waitFor(() => expect(toolbarButton()).not.toBeNull());
    expect(toolbarButton()!.disabled).toBe(true);
    // P-409：灰态不是只灰——原因由 `resolveGroupActionState` 算好并**看得见**。
    expect(screen.getByTestId("canvas-group-disabled-reason")).toHaveTextContent("都已在组里");

    fireEvent.click(toolbarButton()!);
    await settleDebounce();
    expect(client.saveCanvas).not.toHaveBeenCalled();
    expect(noticeElement()).toBeNull();
  }, INTEGRATION_TIMEOUT_MS);

  it("右键一个**已在选集里**的节点 ⇒ 那条「分组」对整选集动手，点完菜单关掉、组落盘", async () => {
    client = makeClient(groupableCanvas());
    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(toolbarButton()).not.toBeNull());

    fireEvent.contextMenu(nodeElement(container, "t1"), { clientX: 120, clientY: 90 });
    await waitFor(() => expect(groupFromMenuButton()).not.toBeNull());
    expect(groupFromMenuButton()!.disabled).toBe(false);

    fireEvent.click(groupFromMenuButton()!);
    await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());

    const file = client.savedFiles.at(-1)!;
    const group = newGroupNode(file);
    // 动的是**整个选集**（t1 与 t2 都进组），不是只右键的那一个。
    expect(nodesById(file).get("t2")!.parentId).toBe(group.id);
    // 点完菜单自己关掉（不留在屏幕上）。
    expect(groupFromMenuButton()).toBeNull();
  }, INTEGRATION_TIMEOUT_MS);

  it("右键一个**不在选集里**的节点 ⇒ 只算它自己 ⇒ 那条不可点；Escape / 点外面都能关菜单", async () => {
    client = makeClient(groupableCanvas());
    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    pressNode(container, "t1"); // 只选中 t1
    fireEvent.contextMenu(nodeElement(container, "t2"), { clientX: 30, clientY: 40 });

    await waitFor(() => expect(groupFromMenuButton()).not.toBeNull());
    expect(groupFromMenuButton()!.disabled).toBe(true);
    fireEvent.click(groupFromMenuButton()!);
    await settleDebounce();
    expect(client.saveCanvas).not.toHaveBeenCalled();

    // 关菜单两条路（与建节点菜单同款）。
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(groupFromMenuButton()).toBeNull());

    fireEvent.contextMenu(nodeElement(container, "t2"), { clientX: 30, clientY: 40 });
    await waitFor(() => expect(groupFromMenuButton()).not.toBeNull());
    fireEvent.pointerDown(document.body);
    await waitFor(() => expect(groupFromMenuButton()).toBeNull());
  }, INTEGRATION_TIMEOUT_MS);

  it("P-409：两个入口不再同名；右键不在选中范围的节点时给出可见原因（含多选手法）", async () => {
    client = makeClient(groupableCanvas());
    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    // 工具条入口：选中 ≥2 时露出，名字＝「建组」。
    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(toolbarButton()).not.toBeNull());
    expect(toolbarButton()).toHaveTextContent("建组");
    expect(toolbarButton()!.textContent).not.toContain("把选中的节点收进一组");

    // 右键入口：名字说清作用于「选中的节点」，与工具条不同名。
    fireEvent.contextMenu(nodeElement(container, "t1"), { clientX: 120, clientY: 90 });
    await waitFor(() => expect(groupFromMenuButton()).not.toBeNull());
    expect(groupFromMenuButton()).toHaveTextContent("把选中的节点收进一组");
    expect(groupFromMenuButton()!.textContent).not.toBe(toolbarButton()!.textContent);
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(groupFromMenuButton()).toBeNull());

    // 选中集仍是 t1/t2，右键**不在选中集里**的 g0：不可点，原因看得见
    //（写清 Ctrl+点击/框选；g0 是组节点、单个也不能再建组）。
    fireEvent.contextMenu(nodeElement(container, "g0"), { clientX: 30, clientY: 40 });
    await waitFor(() => expect(groupFromMenuButton()).not.toBeNull());
    expect(groupFromMenuButton()!.disabled).toBe(true);
    const hint = await screen.findByTestId("canvas-group-from-menu-hint");
    expect(hint).toHaveTextContent("右键的节点不在选中范围里");
    expect(hint).toHaveTextContent("框选");
  }, INTEGRATION_TIMEOUT_MS);

  it("保存被陈旧凭证拒（409 CANVAS_STALE_VERSION_REJECTED）⇒ 提示 ＋「重新加载」钮（修复甲·裁定 #18）", async () => {
    client = makeClient(groupableCanvas());
    // 整份保存被服务端按"陈旧凭证"拒（`canvas/errors.py` 那一族）——现场与"画布被别的
    // 写者改过"同类（页面基于的那一版已经不是盘上那一份），处置也应当同一条：
    // **给重载出口**（重对齐会丢本地未保存的编辑 ⇒ 用户按按钮，不是自动做）。
    client.saveCanvas.mockRejectedValueOnce(
      new CanvasSaveError(
        409,
        "CANVAS_STALE_VERSION_REJECTED",
        "Canvas save was rejected because its base version is stale.",
      ),
    );

    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(toolbarButton()).not.toBeNull());
    fireEvent.click(toolbarButton()!);

    const alert = await waitFor(() => {
      const found = container.querySelector('[data-testid="canvas-save-error"]');
      if (!(found instanceof HTMLElement)) throw new Error("保存失败的提示没出现");
      return found;
    });

    // 牙①：那一格真给的是「重新加载」钮（不是只剩「稍后处理」）
    const reload = Array.from(alert.querySelectorAll("button")).find(
      (button) => button.textContent === "重新加载",
    );
    expect(reload).toBeDefined();

    // 牙②：它接的是 `reloadAfterConflict`——点一下就重拉画布（重对齐）
    const pullsBefore = vi.mocked(client.getCanvas).mock.calls.length;
    fireEvent.click(reload!);
    await waitFor(() =>
      expect(vi.mocked(client.getCanvas).mock.calls.length).toBeGreaterThan(pullsBefore),
    );
  }, INTEGRATION_TIMEOUT_MS);

  it("P-45：破坏性 409 的三字段真上屏到横幅 data-*（不是只挂在错误对象上）", async () => {
    client = makeClient(groupableCanvas());
    client.saveCanvas.mockRejectedValueOnce(
      new CanvasSaveError(
        409,
        "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
        "Canvas save was rejected because graph elements disappeared.",
        {
          reason: "missing_deletion_evidence",
          currentNodeCount: 6,
          incomingNodeCount: 5,
        },
      ),
    );

    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(toolbarButton()).not.toBeNull());
    fireEvent.click(toolbarButton()!);

    const alert = await waitFor(() => {
      const found = container.querySelector('[data-testid="canvas-save-error"]');
      if (!(found instanceof HTMLElement)) throw new Error("保存失败的提示没出现");
      return found;
    });

    // 牙：值必须逐字是服务端回的那一份——"横幅出现了"本身不能证明三格透传了。
    expect(alert.getAttribute("data-reason")).toBe("missing_deletion_evidence");
    expect(alert.getAttribute("data-current-node-count")).toBe("6");
    expect(alert.getAttribute("data-incoming-node-count")).toBe("5");
  }, INTEGRATION_TIMEOUT_MS);
});

// ── P-291（2026-10-27）：框选 → 工具条「跑这一组」─────────────────────────
//
// 用户现场：「之前有跑这一组……但这个功能没明显显示出来」——功能齐（组卡上有钮）、
// 入口为零（框选后工具条只有「分组」，且 `runGroup` 名字像"跑"其实只建组）。
// e1 拟的落法：**框选后工具条直接给「跑这一组」，点了＝建组并立即执行**；原「分组」
// 保留给只想建组不跑的场景（问题总表（不入本仓） P-291 条）。
//
// 这一组钉的是**点击链**（真 React Flow 选中 → 工具条 → 建组/认组 → 落盘 → executeGroup）：
// ① 两个外散节点 ⇒ 先建组、组真的落了盘、再对**新建的那个组 id**发 executeGroup；
// ② 选中里已有组 ⇒ 直接跑它，不再建第二个组；
// ③ 空选/单节点 ⇒ 工具条不露（「跑这一组」也跟着不露）。
//
// ★ 不覆盖面：真框选（鼠标拖出选框）在 jsdom 里做不出来——本文件用 Ctrl+点击造多选
//   （与既有建组用例同一条手法）；真框选那张截图归真机层（本 lane 的 playwright 证据）。

describe("CanvasView · 选择工具条「跑这一组」（P-291）", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  const STARTED_RESULT: ExecuteGroupResult = {
    executionId: "exec-group-toolbar-1",
    totalLayers: 1,
    executableCount: 2,
    totalChildren: 2,
    skipped: { nonExecutableCount: 0 },
    message: "started",
    noop: false,
  };

  /** 会"回声"的假服务端：保存过的文件就是下一次 GET 的那一份。
   *  Why 不用文件顶部的 `makeClient`：那条 `getCanvas` 永远回初始画布——本组用例要
   *  走"建组 → 落盘 → 后端读盘快照"这条真次序，GET 必须能看见刚落下的组。 */
  function makeEchoClient(initial: CanvasFile): CanvasDocumentClient & {
    savedFiles: CanvasFile[];
  } {
    let current = structuredClone(initial);
    const savedFiles: CanvasFile[] = [];
    return {
      getCanvas: vi.fn(async () => structuredClone(current)),
      saveCanvas: vi.fn(async (file: CanvasFile): Promise<SaveResult> => {
        savedFiles.push(structuredClone(file));
        current = structuredClone(file);
        return { ok: true };
      }),
      savedFiles,
    };
  }

  function runButton(): HTMLButtonElement | null {
    return document.querySelector('[data-action-ui-id="canvas.execute-group-button"]');
  }

  function renderWithRunClient(
    client: CanvasDocumentClient,
    executeGroup: (groupId: string) => Promise<ExecuteGroupResult>,
    getExecutionStatus = vi.fn(
      async (): Promise<GroupExecutionStatusResult> => ({ status: "unknown" as const }),
    ),
  ): HTMLElement {
    const registry = registerDefaultNodes(new NodeRegistry());
    const { container } = render(
      <ExecuteGroupClientProvider value={{ executeGroup, getExecutionStatus }}>
        <CanvasView
          registry={registry}
          client={client}
          createTextNode={noopCreateTextNode()}
          generationTaskClient={noopGenerationTaskClient()}
        />
      </ExecuteGroupClientProvider>,
    );
    return container;
  }

  it("多选两个外散节点 ⇒ 出现「跑这一组」；点了＝建组 + 落盘 + 对新建的组发 executeGroup", async () => {
    const client = makeEchoClient(groupableCanvas());
    const executeGroup = vi.fn(async (_groupId: string) => STARTED_RESULT);
    const container = renderWithRunClient(client, executeGroup);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(runButton()).not.toBeNull());
    expect(runButton()?.disabled).toBe(false);

    fireEvent.click(runButton()!);

    // 先落盘（refreshIfChanged 的 flushAsync），再发 executeGroup——顺序就是真后端
    // "读盘上快照"那条约束；`mock.invocationCallOrder` 把这条次序钉住。
    await waitFor(() => expect(executeGroup).toHaveBeenCalledTimes(1));
    expect(vi.mocked(client.saveCanvas)).toHaveBeenCalled();
    expect(vi.mocked(client.saveCanvas).mock.invocationCallOrder[0]).toBeLessThan(
      executeGroup.mock.invocationCallOrder[0]!,
    );

    const groupId = executeGroup.mock.calls[0]![0];
    expect(groupId.startsWith(GROUP_NODE_PREFIX)).toBe(true);
    const file = client.savedFiles.at(-1)!;
    const byId = nodesById(file);
    expect(byId.get(groupId)?.type).toBe("group");
    expect(byId.get("t1")?.parentId).toBe(groupId);
    expect(byId.get("t2")?.parentId).toBe(groupId);

    // 入口的可见回执：提示「已开跑」。★ 提示挂画布层（不随选中/工具条消失）——
    // 建组那支落盘后画布会按服务端版重套、选中被清空，工具条随之隐藏。
    const notice = await screen.findByTestId("canvas-run-group-notice");
    expect(notice).toHaveAttribute("data-run-status", "started");
    expect(notice).toHaveTextContent("已开跑");
  }, INTEGRATION_TIMEOUT_MS);

  it("选中里已有组 ⇒ 直接跑那个组（不再建第二个组）", async () => {
    const client = makeEchoClient(groupableCanvas());
    const executeGroup = vi.fn(async () => STARTED_RESULT);
    const container = renderWithRunClient(client, executeGroup);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    // 组 g0 + 它的孩子 c1：框住一个组时，组节点与孩子常常一起被选中。
    pressNode(container, "g0");
    pressNode(container, "c1", true);
    await waitFor(() => expect(runButton()).not.toBeNull());

    fireEvent.click(runButton()!);

    await waitFor(() => expect(executeGroup).toHaveBeenCalledTimes(1));
    expect(executeGroup).toHaveBeenCalledWith("g0");
    // 没有新建组：盘上（若有保存）只有 g0 一个组。
    for (const saved of client.savedFiles) {
      expect(saved.nodes.filter((node) => node.type === "group")).toHaveLength(1);
    }
    expect(await screen.findByTestId("canvas-run-group-notice")).toHaveAttribute(
      "data-run-status",
      "started",
    );
  }, INTEGRATION_TIMEOUT_MS);

  it("executeGroup 失败 ⇒ 画布层 role=alert，文案走 errorCopy、不端后端原话", async () => {
    const client = makeEchoClient(groupableCanvas());
    const executeGroup = vi.fn(async () => {
      throw new Error("backend raw boom");
    });
    const container = renderWithRunClient(client, executeGroup);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(runButton()).not.toBeNull());
    fireEvent.click(runButton()!);

    const notice = await screen.findByTestId("canvas-run-group-notice");
    expect(notice).toHaveAttribute("data-run-status", "failed");
    expect(notice).toHaveAttribute("role", "alert");
    expect(notice.textContent).toBe(`跑不起来：${TECHNICAL_FAILURE_COPY}`);
    // 后端原话不上屏（errorCopy 的唯一出口）。
    expect(notice.textContent).not.toContain("backend raw boom");
  }, INTEGRATION_TIMEOUT_MS);

  it("在途连点两下 ⇒ executeGroup 只发一次", async () => {
    const client = makeEchoClient(groupableCanvas());
    let resolveRun!: (result: ExecuteGroupResult) => void;
    const executeGroup = vi.fn(
      () =>
        new Promise<ExecuteGroupResult>((resolve) => {
          resolveRun = resolve;
        }),
    );
    const container = renderWithRunClient(client, executeGroup);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(runButton()).not.toBeNull());

    const button = runButton()!;
    // ★ 必须 dispatchEvent：第一下之后按钮已 disabled，fireEvent.click 第二下到不了 handler，
    // 那条只能验 disabled。dispatchEvent 在 jsdom 里不看 disabled，第二下真打到 handler，
    // 验的才是 runGroupPending 闸。
    button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    button.dispatchEvent(new MouseEvent("click", { bubbles: true }));

    await waitFor(() => expect(executeGroup).toHaveBeenCalledTimes(1));
    resolveRun(STARTED_RESULT);
    expect(await screen.findByTestId("canvas-run-group-notice")).toHaveAttribute(
      "data-run-status",
      "started",
    );
  }, INTEGRATION_TIMEOUT_MS);

  it("空选 / 单节点 ⇒ 工具条不露，「跑这一组」也不露", async () => {
    const client = makeEchoClient(groupableCanvas());
    const executeGroup = vi.fn(async () => STARTED_RESULT);
    const container = renderWithRunClient(client, executeGroup);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    expect(runButton()).toBeNull();
    pressNode(container, "t1");
    await waitFor(() => expect(selectedNodeIds(container)).toEqual(["t1"]));
    expect(runButton()).toBeNull();

    await settleDebounce();
    expect(executeGroup).not.toHaveBeenCalled();
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);

  // ── ★ P-327（2026-10-28）：保存被拒时跑组闸必须拦住（**真 controller**）────
  //
  // e1/2c 真栈复验：造保存 409 `CANVAS_STALE_VERSION_REJECTED` 后 `execute-group`
  // 仍发 200、prompt 里没有参考字号、卡片还显示"执行完成"。闸修好后：**两个入口**
  // （P-291 工具条 / 组卡上那颗钮）都在同一现场停住、上屏同一句人话。
  //
  // 本组用例走真 `useCanvasDocument`：`saveCanvas` 被拒 ⇒ `flushAsync` 拒绝 ⇒
  // `confirmCanvasDurableForRun` 抛 ⇒ 调用方不发 executeGroup。对照组只把保存结局
  // 换成成功，其余现场一模一样——两条用例合起来才钉得住"是保存结局在决定放不放行"。
  const RUN_GATE_FAILURE_COPY = "还没能确认画布已落盘——稍后重试一次。";

  describe("跑组前的落盘闸（P-327）", () => {
    afterEach(() => {
      vi.restoreAllMocks();
    });

    it("保存 409（陈旧凭证）⇒ 工具条与组卡两个入口都不发 executeGroup、都上屏失败句", async () => {
      vi.spyOn(console, "error").mockImplementation(() => {});
      const client = makeEchoClient(groupableCanvas());
      // `makeEchoClient` 的类型是接口本身（`saveCanvas` 不是 `vi.fn`）⇒ 取 mock 要过
      // `vi.mocked`，否则 `tsc` 报 TS2339（P-261 批跑点名过这一格）。
      vi.mocked(client.saveCanvas).mockRejectedValue(
        new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "stale base version"),
      );
      const executeGroup = vi.fn(async (_groupId: string) => STARTED_RESULT);
      const container = renderWithRunClient(client, executeGroup);
      await waitFor(() => expect(nodesRendered(container)).toBe(true));

      // 入口①：P-291 工具条——建组是本地改动 ⇒ 跑前那一发保存被 409 拒。
      pressNode(container, "t1");
      pressNode(container, "t2", true);
      await waitFor(() => expect(runButton()).not.toBeNull());
      fireEvent.click(runButton()!);

      const toolbarNotice = await screen.findByTestId("canvas-run-group-notice");
      expect(toolbarNotice).toHaveAttribute("data-run-status", "failed");
      expect(toolbarNotice).toHaveTextContent(RUN_GATE_FAILURE_COPY);
      expect(executeGroup).not.toHaveBeenCalled();

      // 入口②：组卡上那颗「跑这一组」——刚落下的组还在本页（保存没成功也不撤），
      // 同一现场再点一次，同样不许发 executeGroup。画布上本来就有一个 g0，
      // 这里要点的是**刚建的那个组**（id 带 `GROUP_NODE_PREFIX`）的卡。
      const cardRun = await waitFor(() => {
        const fresh = Array.from(
          container.querySelectorAll('[data-testid="group-run-button"]'),
        ).find((button) =>
          (button.closest("[data-id]")?.getAttribute("data-id") ?? "").startsWith(
            GROUP_NODE_PREFIX,
          ),
        );
        if (!(fresh instanceof HTMLButtonElement)) throw new Error("新组卡还没上屏");
        return fresh;
      });
      fireEvent.click(cardRun);

      await waitFor(() =>
        expect(screen.getByTestId("group-run-notice")).toHaveAttribute("data-run-status", "failed"),
      );
      expect(screen.getByTestId("group-run-notice")).toHaveTextContent(RUN_GATE_FAILURE_COPY);
      expect(executeGroup).not.toHaveBeenCalled();
    }, INTEGRATION_TIMEOUT_MS);

    it("对照组：同一现场但保存成功 ⇒ 工具条入口照常只发 1 次 executeGroup", async () => {
      const client = makeEchoClient(groupableCanvas());
      const executeGroup = vi.fn(async (_groupId: string) => STARTED_RESULT);
      const container = renderWithRunClient(client, executeGroup);
      await waitFor(() => expect(nodesRendered(container)).toBe(true));

      pressNode(container, "t1");
      pressNode(container, "t2", true);
      await waitFor(() => expect(runButton()).not.toBeNull());
      fireEvent.click(runButton()!);

      await waitFor(() => expect(executeGroup).toHaveBeenCalledTimes(1));
      expect(client.saveCanvas).toHaveBeenCalled();
      expect(await screen.findByTestId("canvas-run-group-notice")).toHaveAttribute(
        "data-run-status",
        "started",
      );
    }, INTEGRATION_TIMEOUT_MS);
  });
});
