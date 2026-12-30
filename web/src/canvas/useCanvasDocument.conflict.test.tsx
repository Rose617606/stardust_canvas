/** ★ 2026-10-16 夜班链 1a·「冲突态」丙′：**分档自动重取**的牙（派发简报判据 ①）。
 *
 * 现场（E 盘 `H3云端卡备份/测试产物-20261016/记录-16-…md` §一，后端逐字）：
 *
 *     19:46:57,636  POST /api/upload            201
 *     19:46:57,652  POST /api/canvas/media-node 201   ← 服务端自己往画布写
 *     19:46:57,671  POST /api/canvas            409   ← 页面手里那份落后，被大删闸拒
 *
 * ⇒ 页面进冲突态 ⇒ **服务端建的东西永远不上屏**（用户看到"点了没反应"，
 * 与"没建成"长得一模一样）。
 *
 * 本件把处置分两档（用户 2026-10-16 夜拍板）：
 * - **正档**（第一条）：页面**自己没动过** ⇒ 那一发 409 是"落后"的信号，不是
 *   "要丢用户改动"的风险 ⇒ **自动重取恰好一次**、不弹横幅；
 * - **反档**（第二条）：页面**自己有没落盘的改动** ⇒ 维持横幅＋「重新加载」手动，
 *   ★ **一次都不许自动重取**（重对齐会丢本地那份）。
 *
 * 判据怎么咬（#57①：把实现改坏了，这几条各会怎么红）——**每一条都当场跑过一次**：
 * - 正档牙①「恰好一次」：`realignAfterConflict` 的去重关掉 ⇒ 实测 `expected 2 to be 1`；
 * - 正档牙②「横幅不落」：error 口回退成无条件 `setSaveError` ⇒ 实测横幅出现（`expected <div…`）；
 * - 正档牙⑤「菜单自关」：`refreshIfChanged` 的冲突那一支关掉 ⇒ 实测菜单不关（`expected document
 *   not to contain element, found <h4 …rf__node-media-1`）——★ 那一支**唯一**的可观测差别就在
 *   这里（error 口那一发仍会把卡补上屏，但调用方已经拿到假的"没读回来"）；
 * - 反档牙①「一次都不重取」：变异＝**无条件重取 ＋ 横幅照弹**（"横幅照弹"是必需的，
 *   否则这一条到不了：见下一行）⇒ 实测 `expected 2 to be 1`；
 * - 反档牙②「横幅在」：变异＝**无条件重取且不弹横幅** ⇒ 实测 `Error: 横幅没出现`
 *   （★ 这一条**先**炸——它卡在 waitFor 上，所以它那一跑里牙①不可达）；
 *   ★ 2026-10-17 订正（独立复核点名）：上面两条**各自独立、一次跑里出不来**——
 *   原来写成"同一个'永远重取'变异 ⇒ 两条"是**归因串了**，照实测拆成两个变异；
 * - 反档牙③「本地那份还在」：不回取、改把本地那份按"上一份权威版"回卷 ⇒ 实测组的元素
 *   `expected [] to have a length of 1 but got +0`（★ 它是独立的一条牙：牙①②都绿时它红）；
 * - 队列那条 `isIdleAndClean`：拿掉 `lastFailure` 那一格 ⇒ 实测它自己红，
 *   **且反档那条也跟着红**（"上一发失败"没有被读成"不干净" ⇒ 误判成没有未保存改动）。
 * ★ 一条经验（写进这里免得下次再踩）：反档的重取计数必须**从本地改动之前**起算——
 * 只在横幅出现之后数，会漏掉"错误一到就抢先重取"那一类实现（实测：那一版从旧窗口下溜过去了）。
 *
 * ★★ **复现正档的承重前提（照这段做，别照"双击→图片→上传"裸跑）**：
 * **空画布放不出 409** —— 页面手里那份与登记基线**完全相同** ⇒ 那一发 `enqueue` 走
 * 内容哈希去重（noop，不出网）⇒ 老路（`refreshIfChanged` 直接拉到就套）本来就能过，
 * **看不出修法有没有用**。必须先有**至少一张被 React Flow 量过尺寸的卡**（本文的正档
 * 用 `canvasWithTextNode()`：文档里**故意不给 `size`**）⇒ 页面手里那份与盘上那份
 * 真的分叉了，那一发才出网、才撞得上栅栏。真机那两遍都是照这条走的（先建一张卡，
 * 再上传建媒体卡）：写岗那遍见 冲突对齐取证记录（2026-10-16，不入本仓）的 network-log.txt；
 * **"空画布那一发根本不出 409（第一发是 noop）"是复核那遍实测到的**
 * （冲突对齐复验记录（2026-10-16，不入本仓）），写岗那遍没试过空画布上传——照实分开记。
 *
 * 不覆盖面（jsdom 给不出、真机那一遍才验的）：真排版下的位置/大小；真网络时序。
 * 本文的"落后"是**复用真 React Flow 的尺寸回写**造出来的（垫片的 160×80 与文档里
 * 那份不同 ⇒ 重建出来的字节与基线不同 ⇒ 真出网），与真机那一格同源（页面手里那份
 * ≠ 盘上那份），但不等于真机时序。真机那一遍的截图与网络记录见岗报告。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createEvent } from "@testing-library/dom";
import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { PersistSaveQueue } from "./saveQueue";
import type { SaveCanvasFn } from "./saveQueue";
import { CanvasSaveError } from "../api/canvasClient";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { installLayoutShim } from "./canvasTestkit";
import { GROUP_NODE_PREFIX, SAVE_DEBOUNCE_MS } from "./constants";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { MediaLibrary } from "../upload/mediaLibrary";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

/** 本文件驱动**真 React Flow**（挂载 + 测量 + 落盘防抖）：上限照 `CanvasView.group.test.tsx`
 * 的同一条理由放宽（全量并行跑时 jsdom 本身吃几十秒，5s 会假超时）。 */
const INTEGRATION_TIMEOUT_MS = 20_000;

// ── 服务端那两发要的假面 ────────────────────────────────────────────────

function makeClient(initial: CanvasFile): CanvasDocumentClient & {
  getCanvas: ReturnType<typeof vi.fn>;
  saveCanvas: ReturnType<typeof vi.fn>;
  setCanvas: (next: CanvasFile) => void;
} {
  let current = initial;
  const getCanvas = vi.fn(async (): Promise<CanvasFile> => structuredClone(current));
  const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({ ok: true }));
  return {
    getCanvas,
    saveCanvas,
    setCanvas: (next: CanvasFile) => {
      current = next;
    },
  };
}

/** 服务端 409 的两支（`CanvasView.tsx` 的 `isSaveConflict` 认那两个码）。
 * 文案逐字引述现场（记录-16 §二 逐字）：大删闸那句是服务器回的原句。 */
function destructiveRejection(): CanvasSaveError {
  return new CanvasSaveError(
    409,
    "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
    "Canvas save was rejected because graph elements disappeared without an authorized deletion operation.",
  );
}

function noopGenerationTaskClient(): GenerationTaskClient {
  return {
    listWorkflows: vi.fn(async () => []),
    createGenerationTask: vi.fn(async () => ({ nodeId: "nobody" })),
  };
}

function noopCreateTextNode(): CreateTextNodeFn {
  return vi.fn<CreateTextNodeFn>(async () => ({
    nodeId: "nobody",
    assetId: "nobody",
    path: "nobody.md",
    contentLength: 1,
    created: true,
  }));
}

const MEDIA_ASSET = { assetId: "a1", path: "image/alpha.png", name: "alpha.png" };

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
    importExternal: vi.fn(async () => ({ imported: [], errors: [] })),
    importUrls: vi.fn(async () => ({ imported: [], errors: [] })),
    ...overrides,
  };
}

function renderCanvas(client: CanvasDocumentClient, mediaLibrary: MediaLibrary): HTMLElement {
  const registry = registerDefaultNodes(new NodeRegistry());
  const { container } = render(
    <CanvasView
      registry={registry}
      client={client}
      createTextNode={noopCreateTextNode()}
      generationTaskClient={noopGenerationTaskClient()}
      mediaLibrary={mediaLibrary}
    />,
  );
  return container;
}

// ── 两份文档 ────────────────────────────────────────────────────────────

/** 页面上手那份：一个**没有 `size`** 的文本节点。
 *
 * Why 特意不给 `size`：React Flow 挂载后会量尺寸并回写（`useCanvasDocument.onNodesChange`
 * 的 `dimensions` 分支）⇒ 下一发重建出来的字节与"套用时登记的基线"不同 ⇒ 那一发会
 * **真出网**。这正是现场"页面手里那份 ≠ 盘上那份"的同一形状（真机上量到的是真尺寸）。 */
function canvasWithTextNode(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
    ],
    edges: [],
  };
}

/** 服务端自己写完之后盘上那份：多了一张媒体卡（`POST /api/canvas/media-node` 的产物）。 */
function canvasWithServerCard(): CanvasFile {
  const doc = canvasWithTextNode();
  doc.nodes.push({
    id: "media-1",
    type: "image",
    positions: { workflow: { x: 300, y: 300 } },
    assetId: "a1",
    data: { path: "image/alpha.png", name: "alpha.png" },
  });
  return doc;
}

/** ★ 2026-10-27：底栏「图片」→ 菜单直接落在媒体屏 → 点资产行（双击空白入口仍在，本条走底栏）。 */
const MENU_SELECTOR = '[data-action-ui-id="canvas.add-node-menu"]';

async function openAndPickMedia(container: HTMLElement): Promise<void> {
  // 就绪前工具栏在禁用支（另一组 DOM 元素）——先等整条就绪，再重新取按钮。
  await waitFor(() =>
    expect(
      container
        .querySelector('[data-action-ui-id="canvas.toolbar"]')
        ?.getAttribute("data-canvas-ready"),
    ).toBe("true"),
  );
  const button = container.querySelector('[data-action-ui-id="canvas.toolbar-add-image"]');
  if (!(button instanceof HTMLElement)) throw new Error("底栏「图片」钮不在");
  fireEvent.click(button);
  const menu = await waitFor(() => {
    const element = document.querySelector(MENU_SELECTOR);
    if (!(element instanceof HTMLElement)) throw new Error("添加节点菜单没出现");
    return element;
  });
  fireEvent.click(await within(menu).findByText("alpha.png"));
}

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

beforeEach(() => {
  installLayoutShim();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// ══ 正档：无未保存改动 ⇒ 自动重取恰好一次 ══════════════════════════════

describe("★ 冲突态分档（丙′）· 正档：页面自己没动过 ⇒ 自动对齐", () => {
  it("服务端建卡 + 页面那份落后 ⇒ 卡自动上屏（只拉不落盘、恰好一发 GET、横幅不落）", async () => {
    const client = makeClient(canvasWithTextNode());
    // 服务端自己往画布写（上传建卡那条路由，记录-16 第二行）——页面手里那份当场落后。
    const mediaLibrary = makeMediaLibrary({
      createMediaNode: vi.fn(async () => {
        client.setCanvas(canvasWithServerCard());
        return { nodeId: "media-1", assetId: "a1", assetType: "image", reused: false };
      }),
    });
    // 页面那份落后的保存被大删闸拒（记录-16 第三行）。★ D-13 起这一格在正档里**到不了**：
    // 建卡 handler 走只拉不落盘，那一发"先落盘"根本不发 ⇒ 拒绝 mock 是死路（照留，作哨兵）。
    client.saveCanvas.mockRejectedValue(destructiveRejection());

    const container = renderCanvas(client, mediaLibrary);
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    // ★ 等真 React Flow 把尺寸量回来（上面 `canvasWithTextNode` 那条 Why）——量完之前
    // 页面手里那份与基线相同，那一发会是 noop、现场就复现不出来。等不到则由下面牙④ 兜。
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull(),
    );
    await delay(0);
    const pullsBefore = client.getCanvas.mock.calls.length;

    await openAndPickMedia(container);

    // 牙④ ★ D-13（2026-10-19 控制者定向）：原来钉的"现场那一发"（先落盘把缺新卡的
    // 旧文档发出去撞大删闸 409）被这一改从源头消掉——牙随之反转：整条建卡链里
    // saveCanvas 一次都不许被调（那发 409 现场不复存在；拒写本身是对的，没动服务端）。
    expect(client.saveCanvas).not.toHaveBeenCalled();

    // 牙③ 卡自动上屏（用户点的那一下有了反应——这就是"没跳出"那一格）。
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-media-1"]')).not.toBeNull(),
    );

    // 牙① 只拉**恰好一发**（handler 的 pullForUserAction；没有"先落盘"那一发出网）。
    expect(client.getCanvas.mock.calls.length - pullsBefore).toBe(1);

    // 牙② 横幅不落（这一档没有需要人来处置的事）。
    expect(container.querySelector('[data-testid="canvas-save-error"]')).toBeNull();

    // 牙⑤ 菜单自己关掉：只拉重读回的是"变了"而不是抛
    //      "媒体卡已经建好…但拉回来的画布里没有它"（旧行为会在菜单里留那句假警报）。
    await waitFor(() => expect(screen.queryByText("添加节点")).not.toBeInTheDocument());
  }, INTEGRATION_TIMEOUT_MS);
});

// ══ 反档：有未保存改动 ⇒ 维持横幅、一次都不许自动重取 ════════════════════

/** 两个外散文本节点（照 `CanvasView.group.test.tsx` 的 `groupableCanvas` 取最小一份）。 */
function groupableCanvas(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
      { id: "t2", type: "text", positions: { workflow: { x: 400, y: 0 } }, data: { name: "乙" } },
    ],
    edges: [],
  };
}

/** 服务端那份"另一个写者改过"的版本：多一个节点（若页面自动重取，它会套上）。 */
function canvasWithAgentNode(): CanvasFile {
  const doc = groupableCanvas();
  doc.nodes.push({
    id: "agent-node",
    type: "text",
    positions: { workflow: { x: 99, y: 99 } },
    data: { name: "服务端另建的" },
  });
  return doc;
}

function mouseEventWithView(
  type: "mousedown" | "mouseup",
  element: HTMLElement,
  init: MouseEventInit,
): MouseEvent {
  const event = (
    type === "mousedown" ? createEvent.mouseDown(element, init) : createEvent.mouseUp(element, init)
  ) as MouseEvent;
  // jsdom 的 `MouseEventInit` 不收 `view`（见 `CanvasView.group.test.tsx` 模块头），
  // 而 d3-drag 要它两回 ⇒ 造完事件再遮只读 getter。
  Object.defineProperty(event, "view", { value: window, configurable: true });
  return event;
}

function pressNode(container: HTMLElement, id: string, multi = false): void {
  if (multi) fireEvent.keyDown(document, { key: "Control", ctrlKey: true });
  const element = container.querySelector(`[data-testid="rf__node-${id}"]`);
  if (!(element instanceof HTMLElement)) throw new Error(`没找到节点元素：${id}`);
  const init = { button: 0, ctrlKey: multi };
  fireEvent(element, mouseEventWithView("mousedown", element, init));
  fireEvent(window, mouseEventWithView("mouseup", element, init));
  fireEvent.click(element, { ctrlKey: multi });
}

function toolbarButton(): HTMLButtonElement | null {
  return document.querySelector('[data-action-ui-id="canvas.group-button"]');
}

describe("★ 冲突态分档（丙′）· 反档：本页有没落盘的改动 ⇒ 维持横幅", () => {
  it("本地刚建的组还没落盘 ⇒ 保存被 409 拒：不重取、横幅在、那份本地改动还在", async () => {
    const client = makeClient(groupableCanvas());
    client.saveCanvas.mockRejectedValue(
      new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "base version is stale"),
    );

    const container = renderCanvas(client, makeMediaLibrary());
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    // ★ 重取计数从**本地改动之前**起算（不是从横幅出现之后）：这一档要钉的是
    // "**整个冲突处置里一次都没重取**"——只在横幅之后数，会漏掉"错误一到就抢先重取"
    // 那一类实现（那一发早于横幅完成，数不到）。实测过：那一类会从这条牙下面溜过去。
    const pullsBeforeEdit = client.getCanvas.mock.calls.length;
    // ★ 首屏之后服务端才另写一份（现场的形状：页面先读到 X，服务端再写 Y）——
    // 自动重取若发生，套上来的就是这一份。
    client.setCanvas(canvasWithAgentNode());

    // 本地改动（真点：选中两个 → 工具条「分组」）——这一笔还没落盘就被 409 拒了。
    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(toolbarButton()).not.toBeNull());
    fireEvent.click(toolbarButton()!);

    const banner = await waitFor(() => {
      const found = container.querySelector('[data-testid="canvas-save-error"]');
      if (!(found instanceof HTMLElement)) throw new Error("横幅没出现");
      return found;
    });
    expect(banner).not.toBeNull();

    // 给"自动重取"一个够长的机会窗（若它存在，会在这个窗口里发生）。
    await delay(SAVE_DEBOUNCE_MS * 2);

    // 牙① 整个冲突处置里**一次都没重取**。
    expect(client.getCanvas.mock.calls.length).toBe(pullsBeforeEdit);
    // 牙② 横幅还在（不许自动丢用户的改动）。
    expect(container.querySelector('[data-testid="canvas-save-error"]')).not.toBeNull();
    // 牙③ 本地那一份还在屏幕上：刚建的组还在，且**服务端那份没被套上来**。
    const groupElements = [...container.querySelectorAll<HTMLElement>(".react-flow__node")].filter(
      (element) => (element.getAttribute("data-testid") ?? "").includes(GROUP_NODE_PREFIX),
    );
    expect(groupElements).toHaveLength(1);
    expect(container.querySelector('[data-testid="rf__node-agent-node"]')).toBeNull();
  }, INTEGRATION_TIMEOUT_MS);
});

// ══ 分档判据的"队列那一半"（`isIdleAndClean`）══════════════════════════

describe("★ 冲突态分档（丙′）· 队列口径：isIdleAndClean（静且干净）", () => {
  it("在飞/待发/上一发失败都不算干净；后来一发成功才算", async () => {
    const saveCanvas = vi.fn<SaveCanvasFn>();
    const queue = new PersistSaveQueue({ saveCanvas, now: () => 0 });
    const fileA: CanvasFile = { version: 1, mode: "workflow", nodes: [], edges: [] };
    const fileB: CanvasFile = {
      version: 1,
      mode: "workflow",
      nodes: [
        { id: "b", type: "text", positions: { workflow: { x: 1, y: 1 } }, data: { name: "乙" } },
      ],
      edges: [],
    };
    const fileC: CanvasFile = {
      version: 1,
      mode: "workflow",
      nodes: [
        { id: "c", type: "text", positions: { workflow: { x: 2, y: 2 } }, data: { name: "丙" } },
      ],
      edges: [],
    };

    // 还什么都没发：静且干净。
    expect(queue.isIdleAndClean()).toBe(true);

    // 在飞（这一发还没结算）：不干净。
    // `releaseFirst` 用"明确赋值断言"：Promise 的执行器是**同步**跑的，构造完它就已赋值。
    let releaseFirst!: () => void;
    const firstGate = new Promise<void>((resolve) => {
      releaseFirst = resolve;
    });
    saveCanvas.mockImplementationOnce(async () => {
      await firstGate;
      return { ok: true };
    });
    const first = queue.enqueueAndWait(fileA);
    expect(queue.isIdleAndClean()).toBe(false);
    releaseFirst();
    await first;
    expect(queue.isIdleAndClean()).toBe(true); // 成功 ⇒ 又干净

    // 上一发失败（409 不进重试 ⇒ 终局失败）：不干净（"最新那份没落盘"）。
    saveCanvas.mockRejectedValueOnce(destructiveRejection());
    await expect(queue.enqueueAndWait(fileB)).rejects.toThrow();
    expect(queue.isIdleAndClean()).toBe(false);

    // ★ P-440：冲突后队列封存——后来那一发不会再自动出网；必须走明确出口
    // （这里模拟"重新加载套上了服务端版"：作废旧待发、解除封存）。
    expect(queue.isBlocked()).toBe(true);
    queue.resumeAfterConflict({ discardPending: true });
    saveCanvas.mockResolvedValueOnce({ ok: true });
    await queue.enqueueAndWait(fileC);
    expect(queue.isIdleAndClean()).toBe(true);
  });
});
