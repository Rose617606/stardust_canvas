/** ★ P-26 / P-30 / D-13（2026-10-19）· 建卡链与广播的接缝牙 ——
 *
 * 现场（侦察已确认）：服务端建卡＝写盘 → **广播（帧先发）** → 回读 → 201。
 * 帧先于回执到达 ⇒ 改动前的 `realignAfterServerChange` 先把新卡套上（就地替换撤销基线），
 * handler 随后 `refreshIfChanged()`（缺省 "replace"）看到结构指纹相等 ⇒ 回 false ⇒
 * 误判"已经建好但拉回来的画布里没有它"（菜单不关、出 alert），且撤销条目被去重吞掉。
 *
 * 修法（方案甲 + D-13 选项②）：
 * - handler 用 try/finally 包 `beginUserAction()/endUserAction()`——窗口内的广播按兵不动；
 * - 用户动作自己的重读走 `pullForUserAction()`（**只拉不落盘**）——"先落盘再拉"会把
 *   缺新卡的旧快照发出去撞大删闸 409（D-13，R12 实测十次）；
 * - `commitUserAction()` 带动作基线提交 ⇒ 撤销栈读作 [基线, 动作后]。
 *
 * 本件用 `vi.mock("./canvasSocket")` 拿到 onMessage 手动注帧（真 WebSocket 在 jsdom 里是惰性的，
 * 见 useCanvasDocument.broadcast.test.tsx 模块头的不覆盖面登记）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { installLayoutShim } from "./canvasTestkit";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient, WorkflowOption } from "./generationTaskApi";
import type { MediaLibrary } from "../upload/mediaLibrary";
import type { MediaNodeResult } from "../upload/canvasMediaNodeApi";
import { CANVAS_ASSET_TAGS_UPDATED_EVENT } from "../tags/assetTagSync";

/** 手动注帧的通道：CanvasSocket 被 mock 成把 options.onMessage 交出来。
 *  ★ S3 起也交出 `onConnectionChange`（复连补拉那条牙要手动点火）。 */
const socketCapture = vi.hoisted(() => {
  let onMessage: ((message: unknown) => void) | null = null;
  let onConnectionChange: ((connected: boolean) => void) | null = null;
  return {
    setOnMessage: (handler: ((message: unknown) => void) | null): void => {
      onMessage = handler;
    },
    getOnMessage: (): ((message: unknown) => void) | null => onMessage,
    setOnConnectionChange: (handler: ((connected: boolean) => void) | null): void => {
      onConnectionChange = handler;
    },
    getOnConnectionChange: (): ((connected: boolean) => void) | null => onConnectionChange,
  };
});

vi.mock("./canvasSocket", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./canvasSocket")>();
  return {
    ...actual,
    // ★ 必须是 function/class 实现（CanvasView 用 `new CanvasSocket(...)` 建实例；
    // 箭头函数实现会被 vitest 拒当构造器）。
    CanvasSocket: vi.fn().mockImplementation(function CanvasSocketMock(
      this: unknown,
      options: {
        onMessage: (message: unknown) => void;
        onConnectionChange?: (connected: boolean) => void;
      },
    ) {
      socketCapture.setOnMessage(options.onMessage);
      socketCapture.setOnConnectionChange(options.onConnectionChange ?? null);
      return { connect: vi.fn(), disconnect: vi.fn() };
    }),
  };
});

/** 上限照 conflict.test 同一条理由（真 React Flow + jsdom 吃时间）。 */
const INTEGRATION_TIMEOUT_MS = 20_000;

function emptyCanvas(): CanvasFile {
  return { version: 1, mode: "workflow", nodes: [], edges: [] };
}

/** 手上那份：一个**没有 `size`** 的文本节点——React Flow 量回尺寸 ⇒ 本地与基线分叉
 * （"先落盘"的老路会把那一发真发出去；D-13 牙靠它，同 conflict.test 的承重前提）。 */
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

function canvasWithTextAndTaskCard(): CanvasFile {
  const doc = canvasWithTextNode();
  doc.nodes.push({
    id: "card-1",
    type: "video",
    positions: { workflow: { x: 200, y: 151 } },
    data: { model_id: "h3_t2v" },
    isEmpty: true,
  });
  return doc;
}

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

const WORKFLOW: WorkflowOption = {
  workflowId: "h3_t2v",
  displayName: "图生视频",
  mediaType: "video",
};

function noopCreateTextNode(): CreateTextNodeFn {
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
    createMediaNode: vi.fn(async (): Promise<MediaNodeResult> => ({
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

function renderCanvas(
  client: CanvasDocumentClient,
  generationTaskClient: GenerationTaskClient,
  mediaLibrary?: MediaLibrary,
): HTMLElement {
  const registry = registerDefaultNodes(new NodeRegistry());
  const { container } = render(
    <CanvasView
      registry={registry}
      client={client}
      createTextNode={noopCreateTextNode()}
      generationTaskClient={generationTaskClient}
      mediaLibrary={mediaLibrary}
    />,
  );
  return container;
}

/** ★ 2026-10-27：建节点入口两条并存：底部工具栏（图片/视频/音频/工作流）＋双击空白（恢复）。 */
const TOOLBAR_IMAGE_SELECTOR = '[data-action-ui-id="canvas.toolbar-add-image"]';
const TOOLBAR_WORKFLOW_SELECTOR = '[data-action-ui-id="canvas.toolbar-add-comfyui-workflow"]';
const ADD_NODE_MENU_SELECTOR = '[data-action-ui-id="canvas.add-node-menu"]';

async function clickToolbar(container: HTMLElement, selector: string): Promise<void> {
  // 就绪前工具栏在禁用支（另一组 DOM 元素）——先等整条就绪，再重新取按钮。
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

async function findAddNodeMenu(): Promise<HTMLElement> {
  return waitFor(() => {
    const menu = document.querySelector(ADD_NODE_MENU_SELECTOR);
    expect(menu, "建节点菜单没出现").not.toBeNull();
    return menu as HTMLElement;
  });
}

/** 底栏「ComfyUI 工作流」→ 清单直达 → 挑那一条。 */
async function openAndPickGenerationTask(container: HTMLElement): Promise<void> {
  await clickToolbar(container, TOOLBAR_WORKFLOW_SELECTOR);
  const menu = await findAddNodeMenu();
  fireEvent.click(await within(menu).findByText("图生视频"));
}

/** 底栏「图片」→ 媒体屏直达 → 挑那一个（空画布场景——屏上没有同名文字会撞）。 */
async function openAndPickMedia(container: HTMLElement): Promise<void> {
  await clickToolbar(container, TOOLBAR_IMAGE_SELECTOR);
  const menu = await findAddNodeMenu();
  fireEvent.click(await within(menu).findByText("alpha.png"));
}

/** 注一发「画布变了」帧（type 与后端 CANVAS_UPDATED_FRAME_TYPE 同值）。
 *  ★ 4-A：可带增量桶（生成来源那一档）——不带桶＝老的全量语义。 */
function injectCanvasUpdatedFrame(extra: Record<string, unknown> = {}): void {
  const onMessage = socketCapture.getOnMessage();
  if (onMessage === null) throw new Error("CanvasSocket 的 onMessage 没抓到（mock 没装好？）");
  onMessage({ type: "canvas_updated", origin: "internal", ...extra });
}

/** 右键空白画布开出面板菜单，取「撤销」那一格的 disabled（照 A13 用例的取法）。 */
async function undoButtonDisabled(container: HTMLElement): Promise<boolean> {
  fireEvent.contextMenu(container.querySelector(".react-flow__pane") as HTMLElement, {
    clientX: 100,
    clientY: 100,
  });
  const undoItem = await screen.findByTestId("canvas-pane-undo");
  return (undoItem as HTMLButtonElement).disabled;
}

beforeEach(() => {
  socketCapture.setOnMessage(null);
  socketCapture.setOnConnectionChange(null);
  installLayoutShim();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("★ 建卡链 × 广播先到（P-26/P-30/D-13）", () => {
  it("R2 生成任务：帧先到 ⇒ 卡上屏、菜单关、不出 alert、可撤销", async () => {
    const client = makeClient(emptyCanvas());
    let resolveCreate!: (value: { nodeId: string }) => void;
    const createGenerationTask = vi.fn(
      () =>
        new Promise<{ nodeId: string }>((resolve) => {
          resolveCreate = resolve;
        }),
    );
    const generationTaskClient: GenerationTaskClient = {
      listWorkflows: vi.fn(async () => [WORKFLOW]),
      createGenerationTask,
    };
    const container = renderCanvas(client, generationTaskClient);
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));

    await openAndPickGenerationTask(container);
    await waitFor(() => expect(createGenerationTask).toHaveBeenCalledTimes(1));

    // 服务端那一格：写盘 → 广播帧先到 →（回执还没回）。
    client.setCanvas(canvasWithTaskCard());
    injectCanvasUpdatedFrame();
    // 回执回来。
    resolveCreate({ nodeId: "card-1" });

    // 卡上屏（修后＝handler 自己的只拉重读；今天＝广播 realign 先套）。
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-card-1"]')).not.toBeNull(),
    );
    // 菜单关、不出 alert（今天：refreshIfChanged 回 false ⇒ 误报"没有它"，菜单留着、alert 在）。
    await waitFor(() => expect(screen.queryByText("添加节点")).not.toBeInTheDocument());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    // 用户自己的动作进了撤销栈（今天：commit 撞同状态去重 ⇒ canUndo 恒 false）。
    expect(await undoButtonDisabled(container)).toBe(false);
  }, INTEGRATION_TIMEOUT_MS);

  it("D-13：窗口把广播按下 + 本地旧快照 ⇒ 绝不把缺新卡的整份保存发出去", async () => {
    const client = makeClient(canvasWithTextNode());
    let resolveCreate!: (value: { nodeId: string }) => void;
    const createGenerationTask = vi.fn(
      () =>
        new Promise<{ nodeId: string }>((resolve) => {
          resolveCreate = resolve;
        }),
    );
    const generationTaskClient: GenerationTaskClient = {
      listWorkflows: vi.fn(async () => [WORKFLOW]),
      createGenerationTask,
    };
    const container = renderCanvas(client, generationTaskClient);
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    // ★ 等真 React Flow 把尺寸量回来（t1 没带 size ⇒ 本地与基线分叉——"先落盘"的老路
    // 才会把缺新卡的旧快照真发出去；量完之前本条是空转）。
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull(),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));

    await openAndPickGenerationTask(container);
    await waitFor(() => expect(createGenerationTask).toHaveBeenCalledTimes(1));

    // 回执先回（handler 的重读先跑），广播后到（窗口内被按下）——今天这两跳反过来：
    // 先落盘（缺新卡的旧快照出网）再拉。
    resolveCreate({ nodeId: "card-1" });
    client.setCanvas(canvasWithTextAndTaskCard());
    injectCanvasUpdatedFrame();

    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-card-1"]')).not.toBeNull(),
    );
    await waitFor(() => expect(screen.queryByText("添加节点")).not.toBeInTheDocument());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    // ★ D-13 牙：整条建卡链里一次 save 都不许出网（今天：先落盘把缺新卡的旧快照发出去）。
    expect(client.saveCanvas).not.toHaveBeenCalled();
    expect(await undoButtonDisabled(container)).toBe(false);
  }, INTEGRATION_TIMEOUT_MS);

  it("R3 媒体链：帧先到 ⇒ 卡上屏、菜单关、不出 alert、可撤销", async () => {
    const client = makeClient(emptyCanvas());
    let resolveCreate!: (value: MediaNodeResult) => void;
    const createMediaNode = vi.fn(
      () =>
        new Promise<MediaNodeResult>((resolve) => {
          resolveCreate = resolve;
        }),
    );
    const mediaLibrary = makeMediaLibrary({ createMediaNode });
    const container = renderCanvas(client, noopGenerationTaskClient(), mediaLibrary);
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));

    await openAndPickMedia(container);
    await waitFor(() => expect(createMediaNode).toHaveBeenCalledTimes(1));

    client.setCanvas(canvasWithMediaCard());
    injectCanvasUpdatedFrame();
    resolveCreate({ nodeId: "media-1", assetId: "a1", assetType: "image", reused: false });

    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-media-1"]')).not.toBeNull(),
    );
    await waitFor(() => expect(screen.queryByText("添加节点")).not.toBeInTheDocument());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(await undoButtonDisabled(container)).toBe(false);
  }, INTEGRATION_TIMEOUT_MS);

  it("R3 护栏：reused:true 幂等命中 ⇒ 不报错、不多出撤销条目、也不出网落盘", async () => {
    const client = makeClient(canvasWithMediaCard());
    let resolveCreate!: (value: MediaNodeResult) => void;
    const createMediaNode = vi.fn(
      () =>
        new Promise<MediaNodeResult>((resolve) => {
          resolveCreate = resolve;
        }),
    );
    const mediaLibrary = makeMediaLibrary({ createMediaNode });
    const container = renderCanvas(client, noopGenerationTaskClient(), mediaLibrary);
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-media-1"]')).not.toBeNull(),
    );
    // 尺寸回写造出分叉（今天的老路会因此多发一发落盘——正是这条牙咬的那一格）。
    await new Promise((resolve) => setTimeout(resolve, 0));

    await clickToolbar(container, TOOLBAR_IMAGE_SELECTOR);
    // 菜单那一行：**先在菜单里找**——画布那张卡的同名文字会先被 screen 撞到。
    const menu = await findAddNodeMenu();
    const pathCell = await within(menu).findByText("image/alpha.png");
    fireEvent.click(pathCell.closest("button") as HTMLElement);
    await waitFor(() => expect(createMediaNode).toHaveBeenCalledTimes(1));

    resolveCreate({ nodeId: "media-1", assetId: "a1", assetType: "image", reused: true });

    await waitFor(() => expect(screen.queryByText("添加节点")).not.toBeInTheDocument());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    // 不多出撤销条目：没得撤（动作前后同状态 ⇒ 不建条目）。
    expect(await undoButtonDisabled(container)).toBe(true);
    // 同 D-13 牙：幂等这条链也不出网落盘。
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);
});

/** ★ S3（2026-10-19）：**丢帧 + 重连**的牙（派发判据：复连成功时主动拉一次全量）。
 *
 * 现场（`seam-ws-order-idempotency.spec.ts` S3）：断线窗口内服务端写了一笔（201、真落盘），
 * 那一条帧发给了没人听的 socket；页面复连后**没有任何新帧**，改动前只能等下一次有人写
 * 才追平（实测 5000ms 窗口内追不平）。修法＝`CanvasView` 把 `onConnectionChange` 接上，
 * **首连不算重连**（挂载时 `load()` 已整份读过），其后每次 `connected=true` 触发一发
 * `realignAfterServerChange()`——只 GET、从不 POST（S1 闸：本页有未保存改动 ⇒ skipped）。
 *
 * ## 改坏了会怎么红
 * - 不接 `onConnectionChange` ⇒ 本用例第一步就拿不到回调（响亮失败：S3 未接线）；
 * - 每次 open 都拉（连首连也拉）⇒ 首连断言 `getCanvas` 仍是 1 那一格红；
 * - 复连后不拉 ⇒ `getCanvas` 停在第 1 发、`card-1` 永远不上屏；
 * - 用 `refreshIfChanged` 代替 ⇒ 它开头会 `buildAndEnqueue`＋`flushAsync`，`saveCanvas` 被调。
 */
describe("★ S3：断线重连追平（复连即拉一次）", () => {
  it("首连不白拉；复连成功补一发只拉不落盘的全量重对齐", async () => {
    const client = makeClient(canvasWithTextNode());
    const container = renderCanvas(client, noopGenerationTaskClient());
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1)); // 挂载 load

    const onConnectionChange = socketCapture.getOnConnectionChange();
    if (onConnectionChange === null) {
      throw new Error("CanvasView 没有把 onConnectionChange 交给 CanvasSocket（S3 未接线）");
    }

    // 首连：挂载时那发 load 已是整份重读 ⇒ 不许再白拉一发。
    onConnectionChange(true);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(client.getCanvas).toHaveBeenCalledTimes(1);

    // 断线：服务端在窗口里写了一笔（帧发给了没人听的 socket）。
    onConnectionChange(false);
    client.setCanvas(canvasWithTextAndTaskCard());

    // 复连成功：自己拉一次，追平错过的变更。
    onConnectionChange(true);
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-card-1"]')).not.toBeNull(),
    );
    // 只拉不落盘：追平这一发绝不出网保存（S4 的 postsDelta=0 靠它）。
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);
});

/** ★ ①（2026-10-19 控制者追单）：**首载失败进 error 页 ⇒ 复连时走 `load()`**。
 *
 * 现场：初次 `load()` 失败进错误页（`status="error"`，CanvasView early-return 错误页）。
 * 复连时只走 `realignAfterServerChange` 的话，它内部的 `applyCanvasFile` **不改 status**
 * ⇒ 节点其实已经拉回来了，页面却仍钉在错误页上（用户看不到画布）。复连是"整份重载"的
 * 天然时机：此时必须走 `load()`（loading → ready/error），而不是只拉。
 *
 * 三条断言对应派单原话（同一条用例按生命周期跑）：
 * 1. **首连不拉**（挂载时已 load 过，首连不许白拉）；
 * 2. **复连且 error ⇒ 恰好一次 `load()`**（错误页清除、节点上屏）；
 * 3. **正常态复连仍只走 `realignAfterServerChange`**——用"这一发拉取失败"来分辨:
 *    `realign` 吞错（status 不动、画布还在）；`load` 会置 error（错误页当场出现）。
 */
describe("★ ①：复连 × 首载失败的 error 页", () => {
  it("首连不拉；error 态复连走一次 load() 清错误页；正常态复连仍只走 realign", async () => {
    // 首载失败一次，之后正常返回（模拟网关慢半拍）。
    let failFirst = true;
    let currentCanvas = canvasWithTextNode();
    const getCanvas = vi.fn(async (): Promise<CanvasFile> => {
      if (failFirst) {
        failFirst = false;
        throw new Error("首载时网关没起来");
      }
      return structuredClone(currentCanvas);
    });
    const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({ ok: true }));
    const client: CanvasDocumentClient = { getCanvas, saveCanvas };

    const container = renderCanvas(client, noopGenerationTaskClient());
    // 前置：首载失败 ⇒ 错误页（这是本用例要清的现场）。
    await waitFor(() => expect(screen.getByText(/画布加载失败/)).toBeInTheDocument());
    expect(getCanvas).toHaveBeenCalledTimes(1);

    const onConnectionChange = socketCapture.getOnConnectionChange();
    if (onConnectionChange === null) {
      throw new Error("CanvasView 没有把 onConnectionChange 交给 CanvasSocket（S3 未接线）");
    }

    // 1) 首连：挂载时那发 load 已经读过 ⇒ 不补拉。
    onConnectionChange(true);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(getCanvas).toHaveBeenCalledTimes(1);

    // 2) 断线→复连（status 仍是 error）⇒ 恰好一发 load()：错误页清除、画布上屏。
    onConnectionChange(false);
    onConnectionChange(true);
    await waitFor(() => expect(getCanvas).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull(),
    );
    expect(screen.queryByText(/画布加载失败/)).not.toBeInTheDocument();

    // 3) 正常态（ready）再复连：仍走 realign（只拉不落盘、失败也不进错误页）。
    //    分辨法：让这一发 GET 失败——realign 自己吞错；load 会把页面打成 error。
    onConnectionChange(false);
    getCanvas.mockRejectedValueOnce(new Error("一次拉取抖动"));
    onConnectionChange(true);
    await waitFor(() => expect(getCanvas).toHaveBeenCalledTimes(3));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull();
    expect(screen.queryByText(/画布加载失败/)).not.toBeInTheDocument();
    expect(saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);
});

/** 取 CanvasSocket 交出来的 `onConnectionChange`（没接线就响亮失败——S3 的第一条判据）。 */
function requireConnectionChange(): (connected: boolean) => void {
  const handler = socketCapture.getOnConnectionChange();
  if (handler === null) {
    throw new Error("CanvasView 没有把 onConnectionChange 交给 CanvasSocket（S3 未接线）");
  }
  return handler;
}

/** Node 的未捕获拒绝通道（本仓 tsconfig 不带 node 类型；只取测试要用的两格）。 */
interface UnhandledRejectionProcess {
  on(event: "unhandledRejection", listener: (reason: unknown) => void): void;
  off(event: "unhandledRejection", listener: (reason: unknown) => void): void;
}

/** 让**下一发** `getCanvas` 挂起（构造"先发后到"的慢响应）；返回放行器。
 *  放行器必须在那一发真的发出之后调（否则响亮失败，不静默吞）。 */
function deferNextGetCanvas(client: ReturnType<typeof makeClient>): (file: CanvasFile) => void {
  let resolveNext: ((file: CanvasFile) => void) | null = null;
  client.getCanvas.mockImplementationOnce(
    () => new Promise<CanvasFile>((resolve) => { resolveNext = resolve; }),
  );
  return (file: CanvasFile): void => {
    if (resolveNext === null) throw new Error("这一发 GET 还没发出，放行不了");
    resolveNext(file);
  };
}

/** ★ S2/S3 后续复核残余②（2026-10-19 复核追单）：**error 态复连后 `load()` 再失败**。
 *
 * 现场：首载失败 ⇒ `status="error"`（错误页）。复连成功 ⇒ `CanvasView` 的 error 分支
 * 走 `load()`（这正是 10-19 追单①的修法）。但那一发**又失败**——这一格此前没有专测：
 * - 必须仍停在 error 页（不许把"再失败"变成 ready/空画布）；
 * - 每次复连**恰好一发** GET（不许因为错误/重渲染变成请求风暴）；
 * - `load()` 自己吞错（`void controller.load()` 不许冒未捕获拒绝）。
 *
 * ## 改坏了会怎么红
 * - error 分支改回只 realign ⇒ 复连照样会 GET（计数仍 +1），但 realign 失败只
 *   `console.error`、**不碰 error/status** ⇒ 错误页停在第一句；走 `load()` 才会
 *   `setError`/`setStatus`，文案换成第二句 ⇒ 本用例的文案断言红。
 * - `load()` 的 catch 漏掉/重抛 ⇒ 未捕获拒绝数组非空 或 错误页消失；
 * - 复连 handler 里多调一次 load（重复请求风暴）⇒ 第 2 发之后计数继续涨。
 */
describe("★ S2/S3 残余②：error 态复连后 load() 再失败", () => {
  it("仍停 error 页（文案换成新一发）、每回复连恰好一发 GET、无未捕获拒绝、无重复请求风暴", async () => {
    // 两发失败**文案不同**：只有当复连真的走了 `load()`（它 setError 换新）时，
    // 错误页才会显示第二句；只走 realign 的话（它只 console.error）错误页停在第一句。
    let attempt = 0;
    const getCanvas = vi.fn(async (): Promise<CanvasFile> => {
      attempt += 1;
      throw new Error(
        attempt === 1 ? "首载失败：网关没起来" : "复连重试仍失败：网关还是没起来",
      );
    });
    const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({ ok: true }));
    const client: CanvasDocumentClient = { getCanvas, saveCanvas };

    const unhandled: unknown[] = [];
    const onUnhandled = (reason: unknown): void => {
      unhandled.push(reason);
    };
    const nodeProcess = (globalThis as unknown as { process?: UnhandledRejectionProcess }).process;
    if (nodeProcess === undefined) {
      throw new Error("拿不到 process：未捕获拒绝这条判据不能靠猜");
    }
    nodeProcess.on("unhandledRejection", onUnhandled);
    try {
      renderCanvas(client, noopGenerationTaskClient());
      // 前置：首载失败 ⇒ 错误页（第一句）。
      await waitFor(() => expect(screen.getByText(/首载失败：网关没起来/)).toBeInTheDocument());
      expect(getCanvas).toHaveBeenCalledTimes(1);

      const onConnectionChange = requireConnectionChange();

      // 1) 首连：挂载 load 已经跑过（且失败）⇒ 不许白拉。
      onConnectionChange(true);
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(getCanvas).toHaveBeenCalledTimes(1);

      // 2) 复连（status=error）⇒ error 分支走 load()；这一发**再失败**。
      onConnectionChange(false);
      onConnectionChange(true);
      await waitFor(() => expect(getCanvas).toHaveBeenCalledTimes(2));
      // ★ 行为判据：错误页文案换成第二句 ⇒ 证明走的是 load()（setError），不是 realign。
      await waitFor(() =>
        expect(screen.getByText(/复连重试仍失败：网关还是没起来/)).toBeInTheDocument(),
      );

      // 给"风暴 / 未捕获拒绝"留出结算时间：仍然只有两发、没有冒出去的拒绝。
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(getCanvas).toHaveBeenCalledTimes(2);
      expect(screen.getByText(/复连重试仍失败：网关还是没起来/)).toBeInTheDocument();
      // 这一路只读，绝不落盘。
      expect(saveCanvas).not.toHaveBeenCalled();
      expect(unhandled).toEqual([]);
    } finally {
      nodeProcess.off("unhandledRejection", onUnhandled);
    }
  }, INTEGRATION_TIMEOUT_MS);
});

/** ★ S2/S3 后续复核残余③（2026-10-19 复核追单）：**广播帧 × 复连追平同一 tick**。
 *
 * 两条触发（`onMessage` 的帧、`onConnectionChange(true)` 的复连）都会调
 * `realignAfterServerChange()`；同一 tick 内先后到达时，两发 GET 并发：
 * - **先发出的那一发**可能被网络拖慢，晚到且体是旧快照；
 * - **后发出的那一发**先回来并套上新内容。
 *
 * 代次闸（`fetchGenerationRef`）按**发出顺序**判新旧 ⇒ 先发的那一发回来时必须被丢弃。
 * 两条用例把两种触发顺序都钉住（帧先/复连先），断言同一组真行为：
 * **不丢更新**（新卡始终在屏上）＋**不双应用**（旧体晚到不许把新卡抹掉，节点也不重复）。
 *
 * ## 改坏了会怎么红
 * - 去掉 `isLatestServerFetch` 那一判 ⇒ 旧体晚到会 `applyCanvasFile`：新卡从页面消失
 *   （本文件 S2 那条的同一颗牙，这里换成"跨触发来源"）。
 * - 两发各自独立 apply（没有结构指纹/幂等）⇒ 旧体与新体交替套，节点对象反复重建；
 *   极端时卡在屏上闪没——本用例按"旧体晚到后仍在"判。
 */
describe("★ S2/S3 残余③：帧 × 复连同 tick 的交叉乱序", () => {
  it("帧先发、复连后发：帧的慢响应（旧体）晚到 ⇒ 被丢弃，复连套上的新内容保留", async () => {
    const client = makeClient(canvasWithTextNode());
    const container = renderCanvas(client, noopGenerationTaskClient());
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull(),
    );

    const onConnectionChange = requireConnectionChange();
    // 首连不白拉。
    onConnectionChange(true);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(client.getCanvas).toHaveBeenCalledTimes(1);
    onConnectionChange(false);

    // 断线窗口里服务端写了卡；复连追平应当带回 t1+card-1。
    client.setCanvas(canvasWithTextAndTaskCard());
    // 帧那一发（先发）挂起——体是旧快照，晚到。
    const releaseStaleFrame = deferNextGetCanvas(client);

    // 同一 tick：帧先到（GET #2，慢），复连成功（GET #3，快）。
    injectCanvasUpdatedFrame();
    onConnectionChange(true);

    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(3));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-card-1"]')).not.toBeNull(),
    );

    // 旧体晚到：代次闸丢弃它 ⇒ 新卡不消失、节点不重复。
    await act(async () => {
      releaseStaleFrame(canvasWithTextNode());
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(container.querySelector('[data-testid="rf__node-card-1"]')).not.toBeNull();
    expect(container.querySelectorAll('[data-testid="rf__node-t1"]')).toHaveLength(1);
    expect(container.querySelectorAll('[data-testid="rf__node-card-1"]')).toHaveLength(1);
    // 两个触发各恰好一发 GET（旧体晚到不再引发补拉）——没有请求风暴。
    expect(client.getCanvas).toHaveBeenCalledTimes(3);
    // 只拉不落盘：两条触发都不发保存。
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);

  it("复连先发、帧后发：复连的慢响应（旧体）晚到 ⇒ 同样被丢弃，帧套上的新内容保留", async () => {
    const client = makeClient(canvasWithTextNode());
    const container = renderCanvas(client, noopGenerationTaskClient());
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull(),
    );

    const onConnectionChange = requireConnectionChange();
    onConnectionChange(true);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(client.getCanvas).toHaveBeenCalledTimes(1);
    onConnectionChange(false);

    client.setCanvas(canvasWithTextAndTaskCard());
    // 这一回收连先发（触发顺序反过来）：它的 GET 挂起、晚到且体旧。
    const releaseStaleReconnect = deferNextGetCanvas(client);

    onConnectionChange(true); // GET #2（慢）
    injectCanvasUpdatedFrame(); // GET #3（快）——后发 ⇒ 代次更大

    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(3));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-card-1"]')).not.toBeNull(),
    );

    await act(async () => {
      releaseStaleReconnect(canvasWithTextNode());
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(container.querySelector('[data-testid="rf__node-card-1"]')).not.toBeNull();
    expect(container.querySelectorAll('[data-testid="rf__node-t1"]')).toHaveLength(1);
    expect(container.querySelectorAll('[data-testid="rf__node-card-1"]')).toHaveLength(1);
    // 两个触发各恰好一发 GET（旧体晚到不再引发补拉）——没有请求风暴。
    expect(client.getCanvas).toHaveBeenCalledTimes(3);
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);
});

/** ★ S2/S3 残余④（2026-10-19；P-113 后重写）：复连分支读 `getStatus()` 的**同步 ref**。
 *
 * ## 旧契约（P-113 之前，已作废）
 *
 * `CanvasView` 的复连回调住在 `connectionChangedRef` 里，由一条**每次渲染后**的 effect
 * 刷新。改动前读渲染闭包里的 `controller.status`：错误刚落定、新一版回调还没装进 ref
 * 的窄窗口里，复连读到旧值（`loading`/`ready`）⇒ 错走 `realignAfterServerChange()`；
 * 它只套图、**不收口 status** ⇒ 节点其实拉回来了，页面仍钉在错误页上。
 *
 * ## 新契约（P-113，2026-10-19）
 *
 * `useCanvasDocument` 在**每次写 status 的那一刻**同步更新 `statusRef` 并交出
 * `getStatus()`；`CanvasView` 的复连 error 分支改读 `getStatus()`。于是即使 React
 * 尚未提交、回调还是上一版的，复连也能读到**现在**的 `error` ⇒ 走 `load()`：
 *
 * 1. 第二发 GET 成功 ⇒ status 收口 `ready`、**错误页清除、节点上屏**；
 * 2. 恰好一发补拉（没有 realign＋load 的双拉），无保存。
 *
 * 旧窗口（"这一回复连走 realign、错误页保持；下一次才 load 清页"）已被 statusRef
 * 消除，保留为 skip 仅作历史登记。
 */
describe("★ S2/S3 残余④：复连 error 分支读 getStatus()（P-113 同步 ref）", () => {  it("错误落定后复连：getStatus() 读到 error ⇒ 走 load()，错误页清除、节点上屏", async () => {
    const client = makeClient(canvasWithTextNode());
    // 首载那一发挂起（可拒绝）——"错误落定"与"复连"落在同一个任务（微任务链）里的构造前提。
    let rejectInitialLoad!: (error: Error) => void;
    client.getCanvas.mockImplementationOnce(
      () => new Promise<CanvasFile>((_resolve, reject) => {
        rejectInitialLoad = reject;
      }),
    );
    const container = renderCanvas(client, noopGenerationTaskClient());
    const onConnectionChange = requireConnectionChange();

    // 首连：挂载那一发 load 还在飞（status=loading）⇒ 只置"连过一次"、不拉。
    onConnectionChange(true);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(client.getCanvas).toHaveBeenCalledTimes(1);

    // 错误落定 + 提交前复连：先让 `load()` 的 catch 跑（`setStatus("error")` 同步写
    // statusRef），但**赶在 React 提交/effect 换新回调之前**复连——回调还是上一版的，
    // 但 `getStatus()` 读的是同一个 statusRef ⇒ 现在是 "error"。
    rejectInitialLoad(new Error("首载失败"));
    await Promise.resolve(); // load 的 catch（setError/setStatus）先跑
    onConnectionChange(false);
    onConnectionChange(true); // 新契约：走 load()（不是 realign）

    // 新契约 1：第二发 GET 成功 ⇒ status 收口 ready、错误页清除、节点上屏。
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull(),
    );
    expect(screen.queryByText(/画布加载失败/)).not.toBeInTheDocument();

    // 新契约 2：恰好一发补拉（没有 realign＋load 双拉）、无保存。
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(client.getCanvas).toHaveBeenCalledTimes(2);
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);

  it.skip("（历史登记，已被 statusRef 消除）error 已提交、connectionChangedRef 尚未换新的那个子窗口", () => {
    // P-113 之前这里登记的是"下一次复连才 load 清页"的旧窗口。现在 `setStatus("error")
    // 的那一刻 statusRef 已是 error，复连回调无论新旧都读 `getStatus()` ⇒ 必走 load，
    // 该窗口不存在了。保留 skip 仅为历史对照（不要把它改回绿测：那会要求产品退回闭包）。
  });
});

/** ★ 4-A（2026-10-21）：**带桶的增量帧到 CanvasView 这一层真的走合并**。
 *
 * 现场：页面脏（有一笔未落盘的本地改动）＋ 生成完成（新卡 ＋ 血缘边）。服务端帧带
 * 增量桶 ⇒ 这一层把桶交给 `controller.applyServerCanvasUpdate`：
 * - **不发 GET**（脏页面的老路是一发都不拉、新卡永远不上屏——本用例的"改坏了会怎么红"）；
 * - 新卡直接上屏；本地那张卡不动（桶里没有它）。
 *
 * 脏页面用"资产标签同步"造出来（`useCanvasAssetTagSync` 的窗口事件 →
 * `applyAssetTagUpdates` → `scheduleSave`）：它是真漏斗、且**不建撤销条目**，
 * 与本条的判据无关（撤销栈那半在 `useCanvasDocument.broadcast.test.tsx` ①）。
 */
describe("★ 4-A：脏页面收到带桶的帧 ⇒ 就地合并（不发 GET）", () => {
  it("新卡/新边上屏、只发的是一开始的 load、本地那张卡还在", async () => {
    const tagged = canvasWithTextNode();
    tagged.nodes[0].assetId = "a1";
    tagged.nodes[0].data = { name: "甲", tagIds: ["tag-1"] };
    const client = makeClient(tagged);
    const container = renderCanvas(client, noopGenerationTaskClient());
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull());
    // 等真 React Flow 量完尺寸（与同文件其他用例同一条前置）。
    await new Promise((resolve) => setTimeout(resolve, 0));

    // 脏页面（标签同步 → 有未落盘改动）＋ 同一 tick 注入带桶的帧。
    act(() => {
      window.dispatchEvent(
        new CustomEvent(CANVAS_ASSET_TAGS_UPDATED_EVENT, {
          detail: [{ id: "a1", tagIds: [] }],
        }),
      );
      injectCanvasUpdatedFrame({
        sequence: 1,
        addedNodes: [
          {
            id: "media-1",
            type: "image",
            positions: { workflow: { x: 300, y: 300 } },
            assetId: "a1",
            data: { path: "image/alpha.png", name: "alpha.png" },
          },
        ],
        addedEdges: [
          {
            id: "t1->media-1",
            source: "t1",
            target: "media-1",
            type: "derivation",
            data: { time: "2026-10-21T00:00:00Z" },
          },
        ],
      });
    });

    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-media-1"]')).not.toBeNull(),
    );
    // 只合并、不重取：脏页面的老路（realignAfterServerChange）一发 GET 都不会发，
    // 新卡也就永远不上屏——这一句是"桶真的被这一层转给合并了"的牙。
    expect(client.getCanvas).toHaveBeenCalledTimes(1);
    // 本地那张卡还在（桶里没有它 ⇒ 一格不动）。
    expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull();
  }, INTEGRATION_TIMEOUT_MS);
});
