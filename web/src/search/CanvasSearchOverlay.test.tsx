import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import { CanvasSearchOverlay, absoluteWorkspacePath } from "./CanvasSearchOverlay";
import { CanvasFocusBridge } from "./CanvasFocusBridge";
import { OPEN_GLOBAL_SEARCH_EVENT } from "./searchConstants";
import { TopbarSupportMenu } from "../shell/TopbarSupportMenu";
import {
  ASSETS_PROJECT_ASSETS_TAB_ID,
  ASSETS_VOICES_TAB_ID,
  consumePendingAssetsTab,
} from "../shell/shellFocusChannel";

/**
 * 这一份测的是**接线本身**：真快捷键 → 真对话框 → 真搜索客户端（只把网络那一跳换成
 * 假 fetch）→ 真焦点调度器 → 真 `fitView`。
 *
 * **夹具不许自己把被测的东西装上**：这里没有 stub 任何被测对象——
 * `CanvasSearchOverlay` 自己拼 URL、自己建客户端；P-25 起画布定位经跨层通道
 * （`canvasFocusChannel`）交给真件 `CanvasFocusBridge`（它再走既有的 `useCanvasFocus`）。
 * 唯一被换掉的是 `fetch`（网络边界），以及 jsdom 缺的两样环境能力
 * （`ResizeObserver` 在 vitest.setup.ts、布局尺寸在下面那个 `getBoundingClientRect` 垫片）。
 */

const NODE_ALPHA = { id: "n-alpha", type: "default", position: { x: 0, y: 0 }, data: {} };
const NODE_BETA = { id: "n-beta", type: "default", position: { x: 4000, y: 0 }, data: {} };

// jsdom 垫片：它没实现 `scrollIntoView`。**2026-10-15 搜索包 S1 件二之后这一格才被踩到**——
// 空查询默认组一上屏，cmdk 开面就有选中项要做 `scrollIntoView({block:"nearest"})`，
// 缺这个环境能力当场抛 `scrollIntoView is not a function`。
// 与 `CanvasSearchDialog.test.tsx` 的那份是同一套环境垫片（那边一直有：它直接供结果）。
// 这里用普通函数不用 `vi.fn()`：本件不对它做断言，不必沾 mock 的复原语义。
Element.prototype.scrollIntoView = () => undefined;

const FLOW_WIDTH = 800;
const FLOW_HEIGHT = 600;
const NODE_WIDTH = 160;
const NODE_HEIGHT = 80;

// jsdom 没有布局引擎——它既不排版、也不会有元素尺寸变化，于是 React Flow 那套
// "ResizeObserver 通知 → 重新测量 → 写 measured" 的链路整条不动，`fitView` 拿不到
// 任何尺寸。下面两个垫片补的正是这两样**环境**能力，不是被测对象的替身：
// 被测的调度器/`fitView` 照走真代码，尺寸也真的从 DOM 上量（量到什么由垫片决定）。
class LayoutResizeObserver implements ResizeObserver {
  private readonly callback: ResizeObserverCallback;
  private readonly notified = new Set<Element>();

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
  }

  observe(target: Element): void {
    // jsdom 不会自己发尺寸变化通知，所以 observe 的那一刻补发一次。
    // Why 去重：量完会触发重渲染，重渲染又会 observe 同一个元素——不去重就是死循环。
    if (this.notified.has(target)) return;
    this.notified.add(target);
    // `contentRect` 要给全：xyflow 的 PanZoom 读它（`extentResizeObserver`），
    // 只给 `target` 会在那条路上炸（节点测量那一路只读 `target`）。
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
    this.callback(
      [{ target, contentRect } as unknown as ResizeObserverEntry],
      this,
    );
  }

  unobserve(target: Element): void {
    this.notified.delete(target);
  }

  disconnect(): void {
    this.notified.clear();
  }
}

// jsdom 也没有 `DOMMatrixReadOnly`——xyflow 的 `updateNodeInternals` 拿它从
// 视口的 computed transform 里抠出 zoom（`const { m22: zoom } = new window.DOMMatrixReadOnly(style.transform)`）。
// 垫片只提供那一格。
class DOMMatrixReadOnlyShim {
  readonly m22: number;

  constructor(transform?: string) {
    const scale = /scale\(([-0-9.]+)\)/.exec(transform ?? "");
    const matrix = /matrix\(([^)]+)\)/.exec(transform ?? "");
    this.m22 = scale ? Number(scale[1]) : matrix ? Number(matrix[1].split(",")[3]) : 1;
  }
}

// xyflow 量节点用的是 `offsetWidth/offsetHeight`（`getDimensions`），而 jsdom
// 没有排版引擎、这两个恒为 0——所以只垫 `getBoundingClientRect` 不够。
// 这仍是**环境**垫片：垫的是"jsdom 量不出尺寸"，量出来多少由垫片说了算，
// 而被测的调度器/`fitView` 照走真代码。
const ORIGINAL_OFFSET_WIDTH = Object.getOwnPropertyDescriptor(
  HTMLElement.prototype,
  "offsetWidth",
);
const ORIGINAL_OFFSET_HEIGHT = Object.getOwnPropertyDescriptor(
  HTMLElement.prototype,
  "offsetHeight",
);

function installOffsetShim(): void {
  const sizeFor = (element: HTMLElement, axis: "width" | "height"): number => {
    const isFlow = element.classList?.contains("react-flow");
    const isNode = element.classList?.contains("react-flow__node");
    if (axis === "width") return isFlow ? FLOW_WIDTH : isNode ? NODE_WIDTH : 0;
    return isFlow ? FLOW_HEIGHT : isNode ? NODE_HEIGHT : 0;
  };
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get(this: HTMLElement): number {
      return sizeFor(this, "width");
    },
  });
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: HTMLElement): number {
      return sizeFor(this, "height");
    },
  });
}

function restoreOffsetShim(): void {
  if (ORIGINAL_OFFSET_WIDTH) {
    Object.defineProperty(HTMLElement.prototype, "offsetWidth", ORIGINAL_OFFSET_WIDTH);
  }
  if (ORIGINAL_OFFSET_HEIGHT) {
    Object.defineProperty(HTMLElement.prototype, "offsetHeight", ORIGINAL_OFFSET_HEIGHT);
  }
}

function installLayoutShim(): void {
  vi.stubGlobal("ResizeObserver", LayoutResizeObserver);
  vi.stubGlobal("DOMMatrixReadOnly", DOMMatrixReadOnlyShim);
  installBoundingRectShim();
  installOffsetShim();
}

function installBoundingRectShim(): void {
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
}

function searchResponse(matches: Array<Record<string, unknown>>): Response {
  return new Response(JSON.stringify({ count: matches.length, matches }), { status: 200 });
}

function mentionSearchResponse(items: Array<Record<string, unknown>>): Response {
  return new Response(JSON.stringify({ items, truncated: false }), { status: 200 });
}

function projectsResponse(projects: Array<Record<string, unknown>>): Response {
  return new Response(
    JSON.stringify({ root: "D:\\", current: "D:\ws", projects }),
    { status: 200 },
  );
}

function assetEntitiesResponse(entities: Array<Record<string, unknown>>): Response {
  return new Response(JSON.stringify({ entities }), { status: 200 });
}

function projectAssetItemsResponse(items: Array<Record<string, unknown>>): Response {
  return new Response(JSON.stringify({ items, truncated: false }), { status: 200 });
}

function workflowsResponse(workflows: Array<Record<string, unknown>>): Response {
  return new Response(JSON.stringify({ workflows }), { status: 200 });
}

function bareArrayResponse(rows: Array<Record<string, unknown>>): Response {
  return new Response(JSON.stringify(rows), { status: 200 });
}

/** 夹具里的工作区根（照 Windows 风格给，顺带钉住"尾部反斜杠先剥掉"那一格）。 */
const WORKSPACE_DIR = "D:\\ws\\";

interface FetchCall {
  url: string;
}

interface FetchMockOptions {
  /** 工作区根（`GET /api/workspace` 的 `dir`）；给 `""` 模拟"没有工作区"。 */
  workspaceDir?: string;
  fileItems?: Array<Record<string, unknown>>;
  /** 项目库里那几格（`GET /api/projects` 的 `projects[]`）。 */
  projects?: Array<Record<string, unknown>>;
  /** 素材实体那一路（`GET /api/asset-center/search` 的 `entities[]`）。 */
  assetEntities?: Array<Record<string, unknown>>;
  /** 项目资产那一路（`GET /api/files/project-asset-mention-search` 的 `items[]`）。 */
  projectAssetItems?: Array<Record<string, unknown>>;
  /** P-25 第三笔三条全量列表（缺省＝空表，老用例不关心它们）。 */
  workflows?: Array<Record<string, unknown>>;
  skills?: Array<Record<string, unknown>>;
  voices?: Array<Record<string, unknown>>;
  /** 让**某一路**回 500（体＝后端错误体形状 `{code, message}`），用来咬"哪一路挂了"。 */
  fail?:
    | "workspace"
    | "canvas"
    | "files"
    | "projects"
    | "assetCenter"
    | "projectAssets"
    | "workflows"
    | "skills"
    | "voices";
}

function failureResponse(): Response {
  // 体＝后端 500 的**真形状**：`app.py` 全局兜底回 `{code:"INTERNAL_ERROR", message:str(error)}`
  // （旧夹具用 `BOOM`，真服务不会发这个码——B-3 假绿；本测试只观察 message 上屏）。
  return new Response(JSON.stringify({ code: "INTERNAL_ERROR", message: "后端炸了" }), { status: 500 });
}

function installFetchMock(
  matches: Array<Record<string, unknown>>,
  options: FetchMockOptions = {},
): { calls: FetchCall[] } {
  const calls: FetchCall[] = [];
  const workspaceDir = options.workspaceDir ?? WORKSPACE_DIR;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      calls.push({ url });
      // 两条新腿（P-25 第二笔；记忆腿随 P-309 撤下）先分流——它们的路径都**不**以
      // `/api/files/mention-search` 或 `/api/projects` 开头，但顺序放前面少一层心算。
      if (url.includes("/api/asset-center/search")) {
        if (options.fail === "assetCenter") return failureResponse();
        return assetEntitiesResponse(options.assetEntities ?? []);
      }
      if (url.includes("/api/files/project-asset-mention-search")) {
        if (options.fail === "projectAssets") return failureResponse();
        return projectAssetItemsResponse(options.projectAssetItems ?? []);
      }
      // P-25 第三笔：三条全量列表（**不带查询参数**）。顺序放在 `/api/projects` 之前
      // 无所谓——三条路径互不包含；但必须在最后的画布兜底之前。
      if (url.includes("/api/comfyui/workflows")) {
        if (options.fail === "workflows") return failureResponse();
        return workflowsResponse(options.workflows ?? []);
      }
      if (url.includes("/api/skills")) {
        if (options.fail === "skills") return failureResponse();
        return bareArrayResponse(options.skills ?? []);
      }
      if (url.includes("/api/speech/voices")) {
        if (options.fail === "voices") return failureResponse();
        return bareArrayResponse(options.voices ?? []);
      }
      if (url.includes("/api/workspace")) {
        if (options.fail === "workspace") return failureResponse();
        return new Response(JSON.stringify({ dir: workspaceDir }), { status: 200 });
      }
      if (url.includes("/api/files/mention-search")) {
        if (options.fail === "files") return failureResponse();
        return mentionSearchResponse(options.fileItems ?? []);
      }
      if (url.includes("/api/projects")) {
        if (options.fail === "projects") return failureResponse();
        return projectsResponse(options.projects ?? []);
      }
      if (options.fail === "canvas") return failureResponse();
      return searchResponse(matches);
    }),
  );
  return { calls };
}

function renderOverlay(): void {
  render(
    <ReactFlowProvider>
      <ReactFlow nodes={[NODE_ALPHA, NODE_BETA]} edges={[]} />
      <CanvasSearchOverlay />
      {/* P-25：搜索面已从画布层提到壳层，"定位节点"改走跨层通道——
          画布侧的收件方就是真件 `CanvasFocusBridge`（与生产挂点同一个件、同一条链）。 */}
      <CanvasFocusBridge />
    </ReactFlowProvider>,
  );
}

function viewportTransform(): string {
  const viewport = document.querySelector(".react-flow__viewport");
  return viewport instanceof HTMLElement ? viewport.style.transform : "";
}

function parseTranslateX(transform: string): number {
  const match = /translate\(([-0-9.]+)px/.exec(transform);
  return match ? Number(match[1]) : Number.NaN;
}

function parseScale(transform: string): number {
  const match = /scale\(([-0-9.]+)\)/.exec(transform);
  return match ? Number(match[1]) : Number.NaN;
}

async function waitForMeasurement(): Promise<void> {
  // fitView 之前，调度器要先等到节点的 measured 落进 store（50ms × 最多 10 次）。
  await waitFor(
    () => {
      expect(document.querySelectorAll(".react-flow__node").length).toBe(2);
    },
    { timeout: 2000 },
  );
}

describe("absoluteWorkspacePath（拼法）", () => {
  it("前导分隔符剥掉、尾部反斜杠剥掉、以 `/` 相接（Windows 上得混用串，拼法如此）", () => {
    expect(absoluteWorkspacePath("D:\\ws", "assets/a.png")).toBe("D:\\ws/assets/a.png");
    expect(absoluteWorkspacePath("D:\\ws\\", "/assets/a.png")).toBe("D:\\ws/assets/a.png");
    expect(absoluteWorkspacePath("D:/ws/", "\\\\assets\\a.png")).toBe("D:/ws/assets\\a.png");
  });

  it("相对路径**内部**的分隔符一个不动（只剥前导那几个）", () => {
    expect(absoluteWorkspacePath("/ws", "a/b/c.txt")).toBe("/ws/a/b/c.txt");
  });
});

describe("CanvasSearchOverlay", () => {
  beforeEach(() => {
    installLayoutShim();
  });
  afterEach(() => {
    cleanup();
    restoreOffsetShim();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("Ctrl+K 唤起（逐字 `const mod = e2.metaKey || e2.ctrlKey;` ／ `if (!mod || e2.key !== \"k\") return;`）", async () => {
    installFetchMock([]);
    renderOverlay();

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("Meta+K 同样唤起；不按修饰键的 k 不唤起", async () => {
    installFetchMock([]);
    renderOverlay();

    fireEvent.keyDown(window, { key: "k" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("顶栏按钮那条路（派发 stardust:open-global-search 事件）同样唤起", async () => {
    installFetchMock([]);
    renderOverlay();

    fireEvent(window, new Event(OPEN_GLOBAL_SEARCH_EVENT));

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("敲字打到真路由：/api/canvas/search?query=…&limit=20（搜索框会话族打包产物中逐字 `/api/canvas/search?${new URLSearchParams({ query: q, limit: \"20\" })}`，本注把两个变量简写作 `query`／`limit`）", async () => {
    const { calls } = installFetchMock([{ id: "n-beta", type: "default", name: "乙" }]);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    await waitFor(() =>
      expect(calls.some((call) => call.url.includes("/api/canvas/search"))).toBe(true),
    );
    expect(calls.find((call) => call.url.includes("/api/canvas/search"))?.url).toBe(
      "/canvas-api/api/canvas/search?query=%E4%B9%99&limit=20",
    );
  });

  it("同一发还打文件搜索：先取工作区根（`GET /api/workspace`），再 /api/files/mention-search?workspace=…&q=…&limit=20（搜索框会话族打包产物中逐字 `const fileSearches = searchableWorkspaces.map(` ／ `/api/files/mention-search?${new URLSearchParams({ workspace: workspace.folderPath, q, limit: \"20\" })}`）", async () => {
    const { calls } = installFetchMock([], { fileItems: [{ name: "a.txt", path: "a.txt", kind: "text" }] });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    await waitFor(() => expect(calls.some((call) => call.url.includes("/api/files/mention-search"))).toBe(true));
    expect(calls.map((call) => call.url)).toEqual(
      expect.arrayContaining([
        "/canvas-api/api/workspace",
        "/canvas-api/api/files/mention-search?workspace=D%3A%5Cws%5C&q=%E4%B9%99&limit=20",
      ]),
    );
  });

  it("工作区根只取一次（第二发搜索不再打 /api/workspace）", async () => {
    const { calls } = installFetchMock([]);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "甲" } });
    await waitFor(() => expect(calls.some((call) => call.url.includes("/api/files/mention-search"))).toBe(true));
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "甲乙" } });
    await waitFor(
      () =>
        expect(calls.filter((call) => call.url.includes("/api/files/mention-search")).length).toBe(2),
    );

    expect(calls.filter((call) => call.url.includes("/api/workspace"))).toHaveLength(1);
  });

  it("没有工作区（`dir` 为空）时**不发** mention-search——`searchableWorkspaces` 为空即整支不发（搜索框会话族打包产物中可搜）", async () => {
    const { calls } = installFetchMock([], { workspaceDir: "" });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    await waitFor(() => expect(calls.some((call) => call.url.includes("/api/canvas/search"))).toBe(true));
    // 只认**文件**那一路（项目资产那条路径里也含 "mention-search"，不能拿子串当判据）。
    expect(calls.some((call) => call.url.includes("/api/files/mention-search"))).toBe(false);
  });

  it("★ 画布那一路挂 → 错误条点明「画布搜索」（静默降级＝假阴性，报错比漏报安全）", async () => {
    installFetchMock([], { fail: "canvas" });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    expect(await screen.findByRole("alert")).toHaveTextContent("搜索失败（画布搜索）：后端炸了");
  });

  it("★ 工作区取根挂 → 错误条点明「工作区取根」（与「文件搜索」分开，这是两发）", async () => {
    installFetchMock([], { fail: "workspace" });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    expect(await screen.findByRole("alert")).toHaveTextContent("搜索失败（工作区取根）：后端炸了");
  });

  it("★ mention-search 挂 → 错误条点明「文件搜索」", async () => {
    installFetchMock([], { fail: "files" });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    expect(await screen.findByRole("alert")).toHaveTextContent("搜索失败（文件搜索）：后端炸了");
  });

  it("文件结果进「文件」组（`title: item.name`、`subtitle: item.path`，搜索框会话族打包产物中可搜）", async () => {
    installFetchMock([], {
      fileItems: [{ name: "素材图.png", path: "assets/素材图.png", kind: "image" }],
    });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "素材" } });

    expect(await screen.findByText("素材图.png")).toBeInTheDocument();
    expect(screen.getByText("assets/素材图.png")).toBeInTheDocument();
    expect(screen.getByText("文件", { selector: "[cmdk-group-heading]" })).toBeInTheDocument();
  });

  it("点文件结果 → 新标签打开 `/api/local-file?path=<绝对路径>`（**登记偏离**：`shell.openPath` 交系统程序；浏览器等价物先例＝files/FilePanel.tsx 的「打开」）", async () => {
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);
    installFetchMock([], {
      fileItems: [{ name: "素材图.png", path: "assets/素材图.png", kind: "image" }],
    });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "素材" } });
    fireEvent.click(await screen.findByRole("option", { name: /素材图\.png/ }));

    // 绝对路径的拼法：尾部反斜杠剥掉、相对路径的前导斜杠剥掉、以 `/` 相接。
    expect(openSpy).toHaveBeenCalledWith(
      `/canvas-api/api/local-file?path=${encodeURIComponent("D:\\ws/assets/素材图.png")}`,
      "_blank",
      "noopener,noreferrer",
    );
    // 先关（`closeWithReason("select")` 在分派之前，搜索框会话族打包产物中可搜）
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  /** 搜一个词、点第一条、等视口停稳，回落到最终的 translateX。 */
  async function focusVia(query: string, namePattern: RegExp): Promise<number> {
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: query } });
    fireEvent.click(await screen.findByRole("option", { name: namePattern }));

    // 关掉（先关再导航，搜索框会话族打包产物中逐字 `closeWithReason("select");` ／ `onNavigateCanvasNode?.(result);`）
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // 视口是**带动画**挪过去的（`duration: 400`），所以要等到它停在终值上：
    // 先等它离开原位，再让调用方断言终值。
    await waitFor(
      () => {
        expect(Math.abs(parseTranslateX(viewportTransform()))).toBeGreaterThan(1);
      },
      { timeout: 3000 },
    );
    await new Promise((resolve) => setTimeout(resolve, 500));
    return parseTranslateX(viewportTransform());
  }

  it("点结果 → 视口真的挪到那个节点上，且两个节点的落点差 = 距离 × 缩放（`maxZoom: 1` 的牙）", async () => {
    installFetchMock([
      { id: "n-alpha", type: "default", name: "甲" },
      { id: "n-beta", type: "default", name: "乙" },
    ]);
    renderOverlay();
    await waitForMeasurement();

    const translateForAlpha = await focusVia("甲", /甲/);
    // n-alpha 在 x=0 → 视口落在它正中，pan 是正的
    expect(translateForAlpha).toBeGreaterThan(0);

    const translateForBeta = await focusVia("乙", /乙/);
    // n-beta 在 x=4000 → 视口大幅左移
    expect(translateForBeta).toBeLessThan(-1000);

    // **这一条与容器宽度无关**：两次落点之差恒为 `−(4080 − 80) × zoom`。
    // zoom 封在 1（`maxZoom: 1`，逐字 `maxZoom: 1,`）→ 差值是 −4000；
    // 把 `maxZoom` 抄漏，fit 会算出 zoom≈3.571（800/(160×1.4)），差值变 −14286。
    expect(translateForBeta - translateForAlpha).toBeCloseTo(-4000, 0);
  });

  it("定位过去**不选中**那个节点（那条链上 `select` 一路是 undefined，` => workspaceEvents.fireCanvasFocus(workspaceId2, [nodeId])` →`if (!shouldSelect) return;` 早退）", async () => {
    installFetchMock([{ id: "n-beta", type: "default", name: "乙" }]);
    renderOverlay();
    await waitForMeasurement();

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });
    fireEvent.click(await screen.findByRole("option", { name: /乙/ }));

    const translateX = await focusVia("乙", /乙/);

    // 视口动了，但缩放**必须**封在 1（`maxZoom: 1`，逐字 `maxZoom: 1,`）——
    // 不封顶的话 fit 会算出 zoom≈3.571。
    expect(parseScale(viewportTransform())).toBeCloseTo(1, 5);
    expect(translateX).toBeLessThan(-1000);
    // 选中态**必须**原样为空——把这一格"顺手做对"成"同时选中"
    // 是这条链上最容易悄悄跑偏的地方。
    expect(document.querySelectorAll(".react-flow__node.selected")).toHaveLength(0);
  });
});

// ── 本包：项目 ＋ 快捷操作两类 ──────────────────────────────────────────
//
// 这两类里「项目」是**第四路**（真打 `GET /api/projects`），「快捷操作」是**本地清单**
// （`STATIC_RESULTS`，一个请求都不发）。导航落点用 `window.location.hash` 咬——
// 那是本仓的"跳页"唯一可用判据（`shell/useHashRoute.ts`）。

const PROJECT_ROW = {
  name: "海外带货",
  dir: "D:\proj\海外带货",
  canvasPath: "D:\proj\海外带货\canvas.json",
  isCurrent: false,
  updatedAt: 1_700_000_000_000,
  createdAt: 1_690_000_000_000,
};

describe("CanvasSearchOverlay · 项目 ＋ 快捷操作（本包）", () => {
  beforeEach(() => {
    installLayoutShim();
    // 上一组用例可能把 hash 停在哪一页；本组每一条都从"没有 hash"起步。
    window.location.hash = "";
  });
  afterEach(() => {
    cleanup();
    window.location.hash = "";
    restoreOffsetShim();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("项目那一类真打第四路：`GET /api/projects`（本仓每发取一次）", async () => {
    const { calls } = installFetchMock([], { projects: [PROJECT_ROW] });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "海外" } });

    expect(await screen.findByText("海外带货")).toBeInTheDocument();
    expect(calls.find((call) => call.url.includes("/api/projects"))?.url).toBe(
      "/canvas-api/api/projects",
    );
    expect(screen.getByText("项目", { selector: "[cmdk-group-heading]" })).toBeInTheDocument();
  });

  it("★ 点项目结果 → hash 落到 `#/projects/<encodeURIComponent(目录)>`（`navigate({to:\"/projects/$projectId\"})`）", async () => {
    installFetchMock([], { projects: [PROJECT_ROW] });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "海外" } });

    fireEvent.click(await screen.findByText("海外带货"));

    expect(window.location.hash).toBe(`#/projects/${encodeURIComponent(PROJECT_ROW.dir)}`);
    // 次序：动作先跑、然后关面（搜索框会话族打包产物中逐字 `const shouldClose = await onExecuteAction?.(result);` ／ `if (shouldClose === false) return;` ／ `closeWithReason("select");`）。
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("★ 快捷操作那一类**一个请求都不多发**：结果全来自渲染端清单（`STATIC_RESULTS`，搜索框会话族打包产物中可搜）", async () => {
    const { calls } = installFetchMock([]);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    // 开面那一发＝**空查询默认组**那一组的项目库取数（件二；它不是"第五条搜索路"，
    // 是"开面就把项目组摆出来"的那一发）——先钉住它，免得它混进下面的"四路"里数不清。
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].url).toBe("/canvas-api/api/projects");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "设置" } });

    expect(await screen.findByText("打开设置")).toBeInTheDocument();
    // 输入之后是**九条后端**（画布 / 工作区根 / 文件 / 项目库 / 素材实体 / 项目资产 /
    // 流程库 / 技能包 / 音色；记忆腿随 P-309 撤下），加上开面那一发共 10——**没有
    // "静态结果"的路**（数一数就是"一个请求都不多发"的判据；输入后那九发的次序不定：
    // 它们是并发出去的）。
    await waitFor(() =>
      expect(calls.map((call) => call.url).sort()).toEqual(
        [
          "/canvas-api/api/projects",
          "/canvas-api/api/workspace",
          "/canvas-api/api/canvas/search?query=%E8%AE%BE%E7%BD%AE&limit=20",
          "/canvas-api/api/files/mention-search?workspace=D%3A%5Cws%5C&q=%E8%AE%BE%E7%BD%AE&limit=20",
          "/canvas-api/api/asset-center/search?q=%E8%AE%BE%E7%BD%AE&limit=20",
          "/canvas-api/api/files/project-asset-mention-search?q=%E8%AE%BE%E7%BD%AE&limit=20",
          "/canvas-api/api/comfyui/workflows",
          "/canvas-api/api/skills",
          "/canvas-api/api/speech/voices",
          "/canvas-api/api/projects",
        ].sort(),
      ),
    );
    expect(calls).toHaveLength(10);
  });

  it("点「打开设置」→ hash 落到 `#/preferences`（本仓对应物＝偏好页）", async () => {
    installFetchMock([]);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "设置" } });

    fireEvent.click(await screen.findByText("打开设置"));

    expect(window.location.hash).toBe("#/preferences");
  });

  it("点「打开主体库」→ hash 落到 `#/assets`（`route` 那一支）", async () => {
    installFetchMock([]);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "素材" } });

    fireEvent.click(await screen.findByText("打开主体素材库"));

    expect(window.location.hash).toBe("#/assets");
  });

  it("★ 项目库那一路挂 → 错误条点明「项目库」（静默降级＝假阴性）", async () => {
    installFetchMock([], { fail: "projects" });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    expect(await screen.findByRole("alert")).toHaveTextContent("搜索失败（项目库）：后端炸了");
  });
});

// ── 搜索包 S1 件一：「更新日志」那条的落点 ＝ 顶栏支持面板（不是页）────────────
//
// 这条是**端到端**的：真搜索面（真快捷键 → 真对话框 → 假 fetch）＋ 真顶栏支持菜单
// 挂在**同一棵树**上——门关闭时 `changelog.panel` 常驻 DOM（`aria-hidden` ＋ 无 `data-open`），
// 「真摊开」的判据用组件自己写的 `data-open`（Radix 会直接改层外 DOM 的 aria-hidden，
// 那条判据会假红——理由照 `TopbarSupportMenu.test.tsx` 的 `isPanelOpen` 注）。

const SUPPORT_TRIGGER_SELECTOR = '[data-action-ui-id="topbar.support-trigger"]';
const CHANGELOG_PANEL_SELECTOR = '[data-action-ui-id="changelog.panel"]';

/** 搜索面 ＋ 真顶栏支持菜单挂在同一棵树上（两处「开面板」用例共用）。 */
function renderOverlayWithSupportMenu(): void {
  render(
    <ReactFlowProvider>
      <ReactFlow nodes={[NODE_ALPHA, NODE_BETA]} edges={[]} />
      <CanvasSearchOverlay />
      <CanvasFocusBridge />
      <TopbarSupportMenu />
    </ReactFlowProvider>,
  );
}

describe("CanvasSearchOverlay · 「更新日志」→ 支持面板（S1 件一）", () => {
  beforeEach(() => {
    installLayoutShim();
    window.location.hash = "";
  });
  afterEach(() => {
    cleanup();
    window.location.hash = "";
    restoreOffsetShim();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function changelogPanelOpen(): boolean {
    return document.querySelector(CHANGELOG_PANEL_SELECTOR)?.hasAttribute("data-open") ?? false;
  }

  it("★ 搜「更新日志」→ 选中那条 → 面板**真摊开**；且哈希不动（它不是页——这正是与 skills-* 那类 route 的分界）", async () => {
    installFetchMock([]);
    renderOverlayWithSupportMenu();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    expect(changelogPanelOpen()).toBe(false);

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "更新日志" } });
    fireEvent.click(await screen.findByText("打开更新日志"));

    await waitFor(() => expect(changelogPanelOpen()).toBe(true));
    expect(window.location.hash).toBe("");
    // 动作走完照次序关面（搜索框会话族打包产物中可搜）。
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("★ 反向（防串门）：`skills-*` 那类 route 条目**不开面板**、照旧跳页", async () => {
    installFetchMock([]);
    renderOverlayWithSupportMenu();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "素材" } });
    fireEvent.click(await screen.findByText("打开主体素材库"));

    expect(window.location.hash).toBe("#/assets");
    expect(changelogPanelOpen()).toBe(false);
  });

  it("★ 同一条口连着菜单那条不变量：面板已经开着时，再点菜单「使用说明」⇒ 日志收（不叠加）", async () => {
    installFetchMock([]);
    renderOverlayWithSupportMenu();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "更新日志" } });
    fireEvent.click(await screen.findByText("打开更新日志"));
    await waitFor(() => expect(changelogPanelOpen()).toBe(true));

    // Radix 菜单走键盘开法（jsdom 没有完整 PointerEvent，先例见 TopbarSupportMenu.test.tsx）。
    fireEvent.keyDown(
      document.querySelector(SUPPORT_TRIGGER_SELECTOR) as HTMLElement,
      { key: "Enter" },
    );
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="topbar.support-help"]')).not.toBeNull(),
    );
    fireEvent.click(document.querySelector('[data-action-ui-id="topbar.support-help"]') as HTMLElement);

    await waitFor(() => expect(changelogPanelOpen()).toBe(false));
    expect(
      document.querySelector('[data-action-ui-id="shortcuts.panel.topbar"]')?.getAttribute("aria-hidden"),
    ).toBe("false");
  });
});

// ── P-313（2026-10-28）：「快捷键」那条推荐改投使用说明面板 ─────────────────────
//
// 判据＝**推荐项都能真做**：本仓没有快捷键设置页，偏好页里也没有快捷键一节；
// 指过去只会让人找不到。现在这条落到顶栏「支持」的那块使用说明面板（面板里有
// 「快捷键」一节，见 `helpContent.ts`），与 `help:changelog` 同一形态。

const HELP_PANEL_TOPBAR_SELECTOR = '[data-action-ui-id="shortcuts.panel.topbar"]';

describe("CanvasSearchOverlay · 「快捷键」→ 使用说明面板（P-313）", () => {
  beforeEach(() => {
    installLayoutShim();
    window.location.hash = "";
  });
  afterEach(() => {
    cleanup();
    window.location.hash = "";
    restoreOffsetShim();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("★ 搜「快捷键」→ 选中那条 → 使用说明面板真摊开；哈希不动（不是跳设置页）", async () => {
    installFetchMock([]);
    renderOverlayWithSupportMenu();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    expect(document.querySelector(HELP_PANEL_TOPBAR_SELECTOR)?.hasAttribute("data-open")).toBe(
      false,
    );

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "快捷键" } });
    // 按结果行的埋点找，别按文字「快捷键」找——关着的使用说明面板里也有同名页签。
    const row = await waitFor(() => {
      const element = document.querySelector('[data-action-ui-id^="global-search.result.help."]');
      expect(element).not.toBeNull();
      return element as HTMLElement;
    });
    fireEvent.click(row);

    await waitFor(() =>
      expect(document.querySelector(HELP_PANEL_TOPBAR_SELECTOR)?.hasAttribute("data-open")).toBe(
        true,
      ),
    );
    expect(window.location.hash).toBe("");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

// ── 搜索包 S1 件二：空查询默认组（`defaultGroups`，搜索框会话族打包产物中可搜）────────
//
// 本仓落两组（项目 ＋ 推荐操作）；`recent`「最近访问」那组**没落**（取数那一支在搜索框会话族打包产物中
// 吃「最近打开的工作区 ＋ 会话」两样数据，本仓都没有——缺口在报告与账本，这里不假装）。

describe("CanvasSearchOverlay · 空查询默认组（S1 件二）", () => {
  beforeEach(() => {
    installLayoutShim();
    window.location.hash = "";
  });
  afterEach(() => {
    cleanup();
    window.location.hash = "";
    restoreOffsetShim();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("★ 开面（框还空着）就摆出两组：项目（真数据）＋ 推荐操作（本地清单）；画布/文件两路**一发都不发**", async () => {
    const { calls } = installFetchMock([], { projects: [PROJECT_ROW] });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    expect(await screen.findByText("海外带货")).toBeInTheDocument();
    expect(screen.getByText("推荐操作", { selector: "[cmdk-group-heading]" })).toBeInTheDocument();
    expect(screen.getByText("打开设置")).toBeInTheDocument();
    // 组序＝`defaultGroups` 数组序：项目在推荐操作之前。
    expect(
      screen
        .getAllByText(/^(项目|推荐操作)$/, { selector: "[cmdk-group-heading]" })
        .map((el) => el.textContent),
    ).toEqual(["项目", "推荐操作"]);
    // 空查询那一格总共只发一发（默认组的项目库取数）；画布/文件两路不发（空查询不发请求那条契约）。
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].url).toBe("/canvas-api/api/projects");
  });

  it("★ 空查询里点一条项目 ⇒ 真跳详情（hash 落 `#/projects/<目录>`）——默认组不是看板，条目全是真动作", async () => {
    installFetchMock([], { projects: [PROJECT_ROW] });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.click(await screen.findByText("海外带货"));

    expect(window.location.hash).toBe(`#/projects/${encodeURIComponent(PROJECT_ROW.dir)}`);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("★ 空查询里点一条推荐操作 ⇒ 走动作层跳页（点「打开设置」⇒ `#/preferences`）", async () => {
    installFetchMock([]);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.click(await screen.findByText("打开设置"));

    expect(window.location.hash).toBe("#/preferences");
  });

  it("★ 默认组那一路挂 ⇒ 错误条点明「项目库」（空查询下也**不装死**；一发搜索都没发过）", async () => {
    installFetchMock([], { fail: "projects" });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    expect(await screen.findByRole("alert")).toHaveTextContent("搜索失败（项目库）：后端炸了");
  });

  it("★ 默认组**每开面取一次**：关掉再开 ⇒ 项目库那一发再来一发（拿到的是新数据）", async () => {
    const { calls } = installFetchMock([], { projects: [PROJECT_ROW] });
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    await waitFor(() =>
      expect(calls.filter((call) => call.url.includes("/api/projects"))).toHaveLength(1),
    );

    // Esc 关（Radix 的 onEscapeKeyDown → closeWithReason("keyboard")，真关闭路之一）。
    fireEvent.keyDown(screen.getByLabelText("全局搜索"), { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    await waitFor(() =>
      expect(calls.filter((call) => call.url.includes("/api/projects"))).toHaveLength(2),
    );
  });
});

// ── P-25 第二笔：现成后端搜索接口（素材实体 / 项目资产）────────────────────
//
// 两条腿都走 `tagSearchLeg`（失败带腿名）；一条腿失败**不影响其余腿**上屏——
// 与第一笔"任一路失败整发报错"的口径变更点就在这里，见 `CanvasSearchOverlay` 头注。
// ★ 2026-10-28（P-309）：记忆腿随偏好页记忆节撤除；本组另有一条"不许再发"的守卫。

const ENTITY_ROW = {
  id: "e1",
  name: "灯塔主体",
  type: "scene",
  description: "海边灯塔",
  updatedAt: 1_700_000_000_000,
  useCount: 2,
};

const PROJECT_ASSET_ROW = {
  name: "face.png",
  path: ".stardust/project-assets/face.png",
  kind: "image",
  score: 82,
  mtimeMs: 1_700_000_000_100,
};

describe("CanvasSearchOverlay · 现成接口（P-25 第二笔；记忆腿随 P-309 撤下）", () => {
  beforeEach(() => {
    installLayoutShim();
    window.location.hash = "";
  });
  afterEach(() => {
    cleanup();
    window.location.hash = "";
    // 通道的挂起槽是模块级状态：本组每一条收尾都清掉，别漏进下一条。
    consumePendingAssetsTab();
    restoreOffsetShim();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function allRows(fail?: FetchMockOptions["fail"]): FetchMockOptions {
    return {
      assetEntities: [ENTITY_ROW],
      projectAssetItems: [PROJECT_ASSET_ROW],
      fail,
    };
  }

  it("★ 输入后两条腿各发一发，URL 逐字对位（素材实体 / 项目资产），且不再发记忆搜索", async () => {
    const { calls } = installFetchMock(
      [{ id: "n-beta", type: "default", name: "乙节点" }],
      allRows(),
    );
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    await waitFor(() =>
      expect(
        calls.filter((call) => call.url.includes("/api/files/project-asset-mention-search")),
      ).toHaveLength(1),
    );
    const urls = calls.map((call) => call.url);
    expect(urls).toEqual(
      expect.arrayContaining([
        "/canvas-api/api/asset-center/search?q=%E4%B9%99&limit=20",
        "/canvas-api/api/files/project-asset-mention-search?q=%E4%B9%99&limit=20",
      ]),
    );
    // ★ P-309 收口：记忆那条腿不许再发（偏好页记忆节已不存在，结果无处可落）。
    expect(calls.filter((call) => call.url.includes("/api/memory/search"))).toEqual([]);
  });

  it("★ 结果映射到两个分组：素材实体 / 项目资产，标题与副标题来自回体", async () => {
    installFetchMock([], allRows());
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    expect(await screen.findByText("灯塔主体")).toBeInTheDocument();
    expect(screen.getByText("海边灯塔")).toBeInTheDocument();
    expect(screen.getByText("face.png")).toBeInTheDocument();
    expect(screen.getByText(".stardust/project-assets/face.png")).toBeInTheDocument();

    const headings = screen
      .getAllByText(/^(素材实体|项目资产)$/, { selector: "[cmdk-group-heading]" })
      .map((el) => el.textContent);
    expect(headings).toEqual(["素材实体", "项目资产"]);
    // 记忆分组随 P-309 撤下：标题层不许留一枚没有生产者的「记忆」。
    expect(
      screen.queryAllByText("记忆", { selector: "[cmdk-group-heading]" }),
    ).toHaveLength(0);
  });

  it("★ 点素材实体 → `#/assets`（复用既有 `route` 动作，target=asset-center）", async () => {
    installFetchMock([], allRows());
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    fireEvent.click(await screen.findByText("灯塔主体"));

    expect(window.location.hash).toBe("#/assets");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("★ 点项目资产 → `#/assets` ＋ 通道投递「项目资产」页签（目标页后挂载也不丢）", async () => {
    installFetchMock([], allRows());
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

    fireEvent.click(await screen.findByText("face.png"));

    expect(window.location.hash).toBe("#/assets");
    expect(consumePendingAssetsTab()).toBe(ASSETS_PROJECT_ASSETS_TAB_ID);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it.each([
    ["assetCenter", "素材实体搜索"],
    ["projectAssets", "项目资产搜索"],
  ] as const)(
    "★ %s 腿挂 ⇒ 其余腿结果仍上屏，错误条点明「%s」（一条腿不连坐）",
    async (fail, label) => {
      installFetchMock([{ id: "n-beta", type: "default", name: "乙节点" }], allRows(fail));
      renderOverlay();
      fireEvent.keyDown(window, { key: "k", ctrlKey: true });
      await screen.findByRole("dialog");

      fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "乙" } });

      // 画布腿永远好着：它的结果必须上屏（"其余腿仍上屏"的判据）。
      expect(await screen.findByText("乙节点")).toBeInTheDocument();
      // 另外一条新腿也应上屏（只挂了一条）。
      if (fail !== "assetCenter") expect(screen.getByText("灯塔主体")).toBeInTheDocument();
      if (fail !== "projectAssets") expect(screen.getByText("face.png")).toBeInTheDocument();
      // 错误条带腿名——不静默降级。
      expect(await screen.findByRole("alert")).toHaveTextContent(`搜索失败（${label}）：后端炸了`);
    },
  );

  it("★ 空查询不发这两条腿（开面只发默认组那一发 `GET /api/projects`）", async () => {
    const { calls } = installFetchMock([], allRows());
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]?.url).toBe("/canvas-api/api/projects");
  });

  it("★ 重复输入防抖：连敲两下只发一发（两条新腿各 1 次，不是每字一发）", async () => {
    const { calls } = installFetchMock([], allRows());
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    const input = screen.getByLabelText("全局搜索");
    fireEvent.change(input, { target: { value: "甲" } });
    fireEvent.change(input, { target: { value: "甲乙" } });

    await waitFor(() =>
      expect(calls.filter((call) => call.url.includes("/api/asset-center/search"))).toHaveLength(1),
    );
    // 再等一个防抖窗，确认没有第二发。
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(calls.filter((call) => call.url.includes("/api/asset-center/search"))).toHaveLength(1);
    expect(
      calls.filter((call) => call.url.includes("/api/files/project-asset-mention-search")),
    ).toHaveLength(1);
    expect(calls.filter((call) => call.url.includes("/api/memory/search"))).toEqual([]);
  });
});

// ── P-25 第三笔：三条「全量列表 → 本地过滤」腿 ─────────────────────────────
//
// 这三条与其余六条网络腿**机制不同**：它们不随查询变——开面第一次非空搜索各拉一次全量，
// 之后（同一次开面内）换字只本地过滤；关面即弃缓存。
// ★ 2026-10-23（P-140b）：原第四条「模型目录」腿随模型台页签一起移除。

const LIST_WORKFLOW_ROW = {
  id: "wf-h3",
  name: "h3_video",
  title: "H3 视频工作流",
  source: "user",
  node_count: 12,
  node_types: ["LoadImage", "MiniMaxH3"],
  agent_enabled: true,
};

const LIST_SKILL_ROW = {
  name: "paper-collage",
  summary: "paper collage explainer",
  summaryZh: "纸片拼贴讲解",
  description: "把知识点做成纸片动画",
  enabled: true,
  source: "local",
  tools: [],
  tags: ["design"],
  tagsCn: ["设计"],
  creator: "hub",
  triggerWords: ["拼贴"],
  guidePrompt: "",
  guidePromptEn: "",
  displayNameZh: "纸片拼贴",
  version: "1.0.0",
  updatedAt: 1_700_000_000_000,
};

const LIST_VOICE_ROW = {
  voice_id: "hub_voice_warm",
  name: "温暖男声",
  language: "zh",
  gender: "male",
  description: "低沉",
};

const LIST_ROWS = {
  workflows: [LIST_WORKFLOW_ROW],
  skills: [LIST_SKILL_ROW],
  voices: [LIST_VOICE_ROW],
};

const LIST_URLS = {
  workflows: "/canvas-api/api/comfyui/workflows",
  skills: "/canvas-api/api/skills",
  voices: "/canvas-api/api/speech/voices",
} as const;

describe("CanvasSearchOverlay · 三条全量列表腿（P-25 第三笔）", () => {
  beforeEach(() => {
    installLayoutShim();
    window.location.hash = "";
  });
  afterEach(() => {
    cleanup();
    window.location.hash = "";
    // 通道的挂起槽是模块级状态：本组每一条收尾都清掉，别漏进下一条。
    // （旧模型台通道 2026-10-23 已随音色迁出整段删除；偏好小节通道 2026-10-28
    //   随 P-309 记忆节撤除删除——现在只剩资产页签这一枚槽。）
    consumePendingAssetsTab();
    restoreOffsetShim();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function countListCalls(calls: FetchCall[]): Record<keyof typeof LIST_URLS, number> {
    return {
      workflows: calls.filter((call) => call.url === LIST_URLS.workflows).length,
      skills: calls.filter((call) => call.url === LIST_URLS.skills).length,
      voices: calls.filter((call) => call.url === LIST_URLS.voices).length,
    };
  }

  it("★ 输入后三条腿各拉一次**全量**（无查询参数），URL 逐字对位", async () => {
    const { calls } = installFetchMock([], LIST_ROWS);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "甲" } });

    await waitFor(() => expect(countListCalls(calls)).toEqual({
      workflows: 1,
      skills: 1,
      voices: 1,
    }));
    // 三条腿**不带 q/limit**——它们拉的是全量，过滤在前端做。
    for (const url of Object.values(LIST_URLS)) {
      expect(calls.find((call) => call.url === url)?.url).toBe(url);
    }
  });

  it.each([
    ["h3", "H3 视频工作流", "工作流"],
    ["纸片", "纸片拼贴", "技能包"],
    ["温暖", "温暖男声", "音色"],
  ])(
    "★ 本地过滤命中：查「%s」⇒ 上屏「%s」＋分组「%s」（大小写不敏感）",
    async (query, title, groupLabel) => {
      installFetchMock([], LIST_ROWS);
      renderOverlay();
      fireEvent.keyDown(window, { key: "k", ctrlKey: true });
      await screen.findByRole("dialog");

      fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: query } });

      expect(await screen.findByText(title)).toBeInTheDocument();
      expect(
        screen.getByText(groupLabel, { selector: "[cmdk-group-heading]" }),
      ).toBeInTheDocument();
    },
  );

  it.each([
    ["h3", "H3 视频工作流", "#/workflows", null],
    ["纸片", "纸片拼贴", "#/skills", null],
    // ★ 2026-10-23（用户拍板）：音色从模型台迁入素材库 ⇒ 落点由 #/models ＋ 模型台
    // 页签通道改为 #/assets ＋ 素材库页签通道（`assets-tab-voices`）。
    ["温暖", "温暖男声", "#/assets", ASSETS_VOICES_TAB_ID],
  ])(
    "★ 点击导航：查「%s」点「%s」⇒ %s（页签 %s）",
    async (query, title, expectedHash, expectedTab) => {
      installFetchMock([], LIST_ROWS);
      renderOverlay();
      fireEvent.keyDown(window, { key: "k", ctrlKey: true });
      await screen.findByRole("dialog");
      fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: query } });

      fireEvent.click(await screen.findByText(title));

      expect(window.location.hash).toBe(expectedHash);
      // 三条腿都查同一条素材库通道：workflows／skills 落壳页、不该投页签（null）；
      // 音色落素材库的第五页签。旧模型台槽已不存在——这条断言同时钉住"没走老路"。
      expect(consumePendingAssetsTab()).toBe(expectedTab);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    },
  );

  it("★ 空查询**不发**这三条腿（开面只发默认组那一发 `GET /api/projects`）", async () => {
    const { calls } = installFetchMock([], LIST_ROWS);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");

    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]?.url).toBe("/canvas-api/api/projects");
    expect(countListCalls(calls)).toEqual({
      workflows: 0,
      skills: 0,
      voices: 0,
    });
  });

  it("★ 只拉一次：同一次开面里连续换词，三条腿仍各 1 发（后续只本地过滤）", async () => {
    const { calls } = installFetchMock([], LIST_ROWS);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    const input = screen.getByLabelText("全局搜索");

    fireEvent.change(input, { target: { value: "h3" } });
    expect(await screen.findByText("H3 视频工作流")).toBeInTheDocument();

    fireEvent.change(input, { target: { value: "纸片" } });
    expect(await screen.findByText("纸片拼贴")).toBeInTheDocument();

    // 再等一个防抖窗，确认第二发没有把全量重拉。
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(countListCalls(calls)).toEqual({
      workflows: 1,
      skills: 1,
      voices: 1,
    });
  });

  it("★ 关闭即弃缓存：关掉再开 ⇒ 三条腿各**再**拉一次（新的开面，新的一份）", async () => {
    const { calls } = installFetchMock([], LIST_ROWS);
    renderOverlay();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "h3" } });
    expect(await screen.findByText("H3 视频工作流")).toBeInTheDocument();

    fireEvent.keyDown(screen.getByLabelText("全局搜索"), { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: "h3" } });
    expect(await screen.findByText("H3 视频工作流")).toBeInTheDocument();

    expect(countListCalls(calls)).toEqual({
      workflows: 2,
      skills: 2,
      voices: 2,
    });
  });

  it.each([
    // 挂的那条腿自己的结果**不该**上屏；可见的必须是另一条腿（"其余腿仍上屏"的判据）。
    // 查询按"能命中另一条腿"选：三条腿的夹具没有共同子串（模型目录腿移除后不能再靠它兜）。
    ["workflows", "工作流", "温暖", "温暖男声"],
    ["skills", "技能包", "h3", "H3 视频工作流"],
    ["voices", "音色", "h3", "H3 视频工作流"],
  ] as const)(
    "★ %s 腿挂 ⇒ 其余腿结果仍上屏，错误条点明「%s」（一条腿不连坐）",
    async (fail, label, query, visibleTitle) => {
      installFetchMock([], { ...LIST_ROWS, fail });
      renderOverlay();
      fireEvent.keyDown(window, { key: "k", ctrlKey: true });
      await screen.findByRole("dialog");

      fireEvent.change(screen.getByLabelText("全局搜索"), { target: { value: query } });

      expect(await screen.findByText(visibleTitle)).toBeInTheDocument();
      expect(await screen.findByRole("alert")).toHaveTextContent(`搜索失败（${label}）：后端炸了`);
    },
  );
});

describe("P-125 点外焦点分档（产品件在 1020，合并后转绿）", () => {
  beforeEach(() => {
    installFetchMock([]);
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  function renderWithOutside(): {
    trigger: HTMLButtonElement;
    outside: HTMLButtonElement;
    span: HTMLElement;
  } {
    render(
      <ReactFlowProvider>
        <button data-testid="p125-trigger">打开搜索</button>
        <button data-testid="p125-outside">
          <span data-testid="p125-outside-span">外面</span>
        </button>
        <CanvasSearchOverlay />
      </ReactFlowProvider>,
    );
    return {
      trigger: screen.getByTestId("p125-trigger") as HTMLButtonElement,
      outside: screen.getByTestId("p125-outside") as HTMLButtonElement,
      span: screen.getByTestId("p125-outside-span"),
    };
  }

  async function openFrom(trigger: HTMLButtonElement): Promise<void> {
    trigger.focus();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await screen.findByRole("dialog");
    // Radix 的 pointerdown 监听在 setTimeout(0) 后才挂上；jsdom 里要等这一拍，
    // 否则 fireEvent.pointerDown 打在"监听还没挂"的空窗上（e2e 真鼠标不会遇到）。
    await new Promise((resolve) => setTimeout(resolve, 0));
  }

  it("点外空白/遮罩 ⇒ 焦点回 global-search.trigger", async () => {
    const { trigger } = renderWithOutside();
    await openFrom(trigger);
    const backdrop = document.querySelector('[data-action-ui-id="global-search.backdrop"]');
    if (!(backdrop instanceof HTMLElement)) throw new Error("搜索遮罩没出现");

    fireEvent.pointerDown(backdrop);
    fireEvent.mouseDown(backdrop);
    fireEvent.click(backdrop);

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("点外到可聚焦控件（按钮内 span）⇒ 焦点留在按钮，不回 trigger", async () => {
    const { trigger, outside, span } = renderWithOutside();
    await openFrom(trigger);

    fireEvent.pointerDown(span);
    fireEvent.mouseDown(span);
    fireEvent.click(span);

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(outside));
    expect(document.activeElement).not.toBe(trigger);
  });

  it("Escape 回归：仍把焦点还给 trigger", async () => {
    const { trigger } = renderWithOutside();
    await openFrom(trigger);

    fireEvent.keyDown(screen.getByLabelText("全局搜索"), { key: "Escape" });

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });
});
