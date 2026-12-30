/** 标签管理器 —— 期望值全部来自实读行区间（见 TagManagerPanel.tsx 文件头的对应表）
 * 与后端 `app.py` 的行区间。
 *
 * **夹具纪律**：`FakeTagsGateway` 替的是**网关**（组件之外的外部系统），**不是组件**。
 * `TagManagerPanel` / `TagRow` / `useTagNameInputLimit` / `computeReorderedTagIds`
 * 全部跑真身——真发请求、真解析应答、真走错误分支。
 *
 * **拖拽这一格不在 jsdom 里测**：jsdom 的 `getBoundingClientRect()` 全返回 0，
 * 落点判据（最近中心）在那里恒等于"第一行"，测出来的绿是假的。拖拽走
 * **真浏览器**（Playwright 真指针 → 盘上真变，见报告实跑栏）；本文件只钉
 * 拖拽**落地之后**的那段数学与那次 PUT。
 * ★ P-164 补一条**接线**用例（不判落点几何）：拖拽落地只许发排序 PUT，
 *   不许顺手发资产贴标——它只断言"发没发/发了哪条路由"，几何读数仍交给真机。
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { computeReorderedTagIds, TagManagerPanel } from "./TagManagerPanel";
import {
  CanvasTagError,
  CanvasTagsClient,
  type CanvasTagDeletion,
  type CanvasTagImpact,
  type CanvasTagMutation,
  type CanvasTagsClientLike,
} from "./canvasTagsClient";
import { CANVAS_TAG_REGISTRY_VERSION, type CanvasTag, type CanvasTagRegistry } from "./tagRegistry";
import { CANVAS_ASSET_TAGS_UPDATED_EVENT } from "./assetTagSync";
import {
  createAssetIndexStore,
  getAssetIndexStore,
  setAssetIndexStore,
  type AssetIndexClientLike,
  type AssetIndexEntry,
} from "./assetIndex";
import { resetTagRegistrySnapshot } from "./tagRegistryStore";

const PRESET: CanvasTag[] = [
  { id: "color:blue", kind: "color", color: "#0A84FF", legacyNameKey: "canvasTags.preset.blue" },
  { id: "color:purple", kind: "color", color: "#BF5AF2", legacyNameKey: "canvasTags.preset.purple" },
  { id: "color:orange", kind: "color", color: "#FF9F0A", legacyNameKey: "canvasTags.preset.orange" },
  {
    id: "color:deep-purple",
    kind: "color",
    color: "#5E3DF5",
    legacyNameKey: "canvasTags.preset.deepPurple",
  },
  { id: "color:red", kind: "color", color: "#FF5F57", legacyNameKey: "canvasTags.preset.red" },
  { id: "color:green", kind: "color", color: "#30D158", legacyNameKey: "canvasTags.preset.green" },
  { id: "color:yellow", kind: "color", color: "#FFD60A", legacyNameKey: "canvasTags.preset.yellow" },
];

function registryWith(keywords: CanvasTag[] = [], revision = 4): CanvasTagRegistry {
  return {
    version: CANVAS_TAG_REGISTRY_VERSION,
    revision,
    orderMode: "default",
    tags: [...PRESET.map((tag) => ({ ...tag })), ...keywords],
  };
}

interface Call {
  method: string;
  tagId?: string;
  body?: unknown;
}

/** 一条最小 `Response` 替身：只给 `CanvasTagsClient` 用到的两格（`ok` / `status` / `json`）。 */
function jsonReply(status: number, json: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => json,
  } as unknown as Response;
}

/** 网关替身：录请求、发**手写的**应答（应答形状复现 `app.py` 的出网体）。 */
class FakeTagsGateway implements CanvasTagsClientLike {
  calls: Call[] = [];
  impact: Record<string, { assetCount: number; nodeCount: number }> = {};
  impactError: string | null = null;
  reloadCount = 0;

  constructor(private current: CanvasTagRegistry) {}

  get registry(): CanvasTagRegistry {
    return this.current;
  }

  async getTagRegistry(): Promise<CanvasTagRegistry> {
    this.calls.push({ method: "GET" });
    this.reloadCount += 1;
    return structuredClone(this.current);
  }

  // 四条写路的缺省实现是"没安排应答就炸"——用例必须**显式**安排应答，
  // 免得某条断言在"其实什么都没发生"时也绿。返回类型要显式写：
  // 一个恒抛的函数推不出 `Promise<CanvasTagMutation>`。
  //
  // ⚠️ **本替身不许补 `kind`**：它替的是网关，能看见的只有组件交给客户端的请求
  // （`{name, revision}`）。出网体的第三个键是**真客户端** `CanvasTagsClient.createTag`
  // 自己写的——替身硬编码 `kind: "keyword"` 等于替被测物把断言做了（14 号审计 S1：
  // 删掉真客户端的 `kind`，本文件仍 44 passed）。出网体由下面那条真实客户端用例钉。
  async createTag(request: { name: string; revision: number }): Promise<CanvasTagMutation> {
    this.calls.push({ method: "POST", body: { ...request } });
    throw new Error("本条用例没有安排 POST 应答");
  }

  async updateTag(
    tagId: string,
    request: { revision: number; name?: string; color?: string },
  ): Promise<CanvasTagMutation> {
    const body: Record<string, unknown> = { revision: request.revision };
    if (request.name !== undefined) body.name = request.name;
    if (request.color !== undefined) body.color = request.color;
    this.calls.push({ method: "PATCH", tagId, body });
    throw new Error("本条用例没有安排 PATCH 应答");
  }

  async reorderTags(tagIds: readonly string[], revision: number): Promise<CanvasTagRegistry> {
    this.calls.push({ method: "PUT", body: { tagIds: [...tagIds], revision } });
    throw new Error("本条用例没有安排 PUT 应答");
  }

  async getTagImpact(tagId: string): Promise<CanvasTagImpact> {
    this.calls.push({ method: "GET-IMPACT", tagId });
    if (this.impactError) throw new CanvasTagError(500, "BOOM", this.impactError);
    return { tagId, ...(this.impact[tagId] ?? { assetCount: 0, nodeCount: 0 }) };
  }

  async deleteTag(tagId: string, revision: number): Promise<CanvasTagDeletion> {
    this.calls.push({ method: "DELETE", tagId, body: { revision } });
    throw new Error("本条用例没有安排 DELETE 应答");
  }

  /** 让后续写操作返回"改完了的名册"（复现 `{registry, tag}` 出网体）。 */
  replyWith(next: CanvasTagRegistry, tag?: CanvasTag): void {
    const response = { registry: next, tag: tag ?? next.tags[0] };
    this.createTag = async (request: { name: string; revision: number }) => {
      // 同上：只记录组件交出去的请求，不替真客户端补 `kind`。
      this.calls.push({ method: "POST", body: { ...request } });
      return response;
    };
    this.updateTag = async (
      tagId: string,
      request: { revision: number; name?: string; color?: string },
    ) => {
      const body: Record<string, unknown> = { revision: request.revision };
      if (request.name !== undefined) body.name = request.name;
      if (request.color !== undefined) body.color = request.color;
      this.calls.push({ method: "PATCH", tagId, body });
      return response;
    };
    this.reorderTags = async (tagIds: readonly string[], revision: number) => {
      this.calls.push({ method: "PUT", body: { tagIds: [...tagIds], revision } });
      return next;
    };
    this.deleteTag = async (tagId: string, revision: number) => {
      this.calls.push({ method: "DELETE", tagId, body: { revision } });
      return {
        ok: true as const,
        tagId,
        assetCount: 0,
        nodeCount: 0,
        registry: next,
        updatedAssets: [],
      };
    };
  }

  methodCalls(method: string): Call[] {
    return this.calls.filter((call) => call.method === method);
  }
}

/**
 * 挂载并等到**真名册真的画出来了**。
 *
 * ⚠️ 两个坑叠在一起，缺一个就会 flaky（这一格实打实红过两次）：
 * 1. 首帧渲染的是**种子名册**（`normalizeTagRegistry(null)` → 七个预置色，
 *    同款 `data ?? seedTagRegistry()`）——所以"看得见七个预置名"
 *    不能当加载信号，真名册回来前后长得一模一样；用 `data-loaded`。
 * 2. `data-loaded` 也**不够**：它跟着 `registryRaw` 那一帧翻，而行列表
 *    （`localTags`）是**下一帧**由 effect 追上的
 *    （`useEffect(() => setLocalTags(registry.tags), [registry.tags])`，
 * 同款滞后）。所以还要等**行数**等于名册条数。
 */
/**
 * 资产表 + 画布那两条取数的夹具。**替的是网关**（两条新路由），不是面板。
 * 缺省：没有任何资产、画布上也没有资产 —— 计数列全 0、筛选筛不出东西。
 * 要用的用例自己往 `assets` / `canvasAssetIds` 里塞。
 */
class FakeAssetIndex implements AssetIndexClientLike {
  assets: AssetIndexEntry[] = [];
  canvasAssetIds = new Set<string>();
  calls = 0;

  async getAssets(): Promise<AssetIndexEntry[]> {
    this.calls += 1;
    return this.assets.map((asset) => ({ ...asset }));
  }

  async getCanvasAssetIds(): Promise<Set<string>> {
    this.calls += 1;
    return new Set(this.canvasAssetIds);
  }

  /** 记下来的写请求（形状照后端 DTO 的白名单三键）。 */
  tagMutations: { assetIds: readonly string[]; tagId: string; operation: string }[] = [];
  mutationError: string | null = null;

  /** 照后端语义改自己的那份（`updatedAssets` 是**写后**那一份）。 */
  async mutateAssetTags(request: {
    assetIds: readonly string[];
    tagId: string;
    operation: "assign" | "remove";
  }): Promise<{ id: string; tagIds: string[] }[]> {
    this.tagMutations.push({ ...request });
    if (this.mutationError) throw new Error(this.mutationError);
    const updated: { id: string; tagIds: string[] }[] = [];
    for (const assetId of request.assetIds) {
      const asset = this.assets.find((candidate) => candidate.id === assetId);
      if (!asset) continue;
      const current = asset.tagIds ?? [];
      const next =
        request.operation === "assign"
          ? current.includes(request.tagId)
            ? current
            : [...current, request.tagId]
          : current.filter((tagId) => tagId !== request.tagId);
      asset.tagIds = next;
      updated.push({ id: assetId, tagIds: [...next] });
    }
    return updated;
  }
}

/** 每个用例一份干净的模块级快照（`assetIndex` 那个 store 是模块单例）。 */
let assetIndex: FakeAssetIndex;

beforeEach(() => {
  assetIndex = new FakeAssetIndex();
  setAssetIndexStore(createAssetIndexStore());
  resetTagRegistrySnapshot();
});

async function mount(gateway: FakeTagsGateway, assetIndexClient: FakeAssetIndex = assetIndex) {
  const view = render(<TagManagerPanel client={gateway} assetIndexClient={assetIndexClient} />);
  const expectedRows = gateway.registry.tags.length;
  await waitFor(() => {
    expect(document.querySelector('[data-action-ui-id="canvas.tag-manager"]')).toHaveAttribute(
      "data-loaded",
      "true",
    );
    expect(document.querySelectorAll("[data-tag-id]")).toHaveLength(expectedRows);
  });
  return view;
}

/**
 * 失焦 —— ⚠️ **必须用 `focusOut` 不能用 `blur`**：React 17+ 把 `onBlur` 委托给
 * **冒泡的 `focusout`**，而 `fireEvent.blur` 派的是**不冒泡**的 `blur`，
 * 到不了 React 的事件根，`onBlur` 根本不响。
 * （这一格实打实红过一次：三条改名用例全绿不了，原因在夹具不在实现。）
 */
function blurInput(element: HTMLElement): void {
  fireEvent.focusOut(element);
}

/**
 * 改名 + 失焦，**两步之间要等落定**。
 *
 * ⚠️ 不等就会 flaky（全量跑时红过）：`saveName` 读的是**当次渲染闭包里的 `draft`**，
 * 而 `change` 与 `focusOut` 两次派发之间不保证有一次重渲染落地——落在旧闭包上
 * 就是拿旧名字跑 `name === label` 短路，请求一个都不发、而 DOM 上名字已经变了。
 * 先等 `value` 落定再失焦，把这个竞态从夹具里去掉。
 */
async function renameAndBlur(element: HTMLElement, next: string): Promise<void> {
  fireEvent.change(element, { target: { value: next } });
  await waitFor(() => expect(element).toHaveValue(next));
  // 再让一个**宏任务**过去：`toHaveValue` 只证明 DOM 上的值落了，不保证 React 那一轮
  // 提交完、`onBlur` 的闭包重新绑好。机器一忙（全量并行跑）这个缝会露出来——
  // 实测 `改名失败` 那条在 6 次单跑里红过 1 次，**同一份代码**随后连跑 4 次全绿。
  await new Promise((resolve) => setTimeout(resolve, 0));
  blurInput(element);
}

describe("显示：两组 + 七条预置色", () => {
  it("首帧渲染的是**种子名册**，GET 回来才换（`data ?? seedTagRegistry()`）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    render(<TagManagerPanel client={gateway} assetIndexClient={assetIndex} />);
    // 还没等 GET：七个预置名已经在屏幕上，但那个关键词还不在。
    expect(document.querySelector('[data-action-ui-id="canvas.tag-manager"]')).toHaveAttribute(
      "data-loaded",
      "false",
    );
    expect(screen.getByDisplayValue("人物")).toBeInTheDocument();
    expect(screen.queryByDisplayValue("甲")).toBeNull();
    await waitFor(() => expect(screen.getByDisplayValue("甲")).toBeInTheDocument());
  });

  it("名册拉不到时给可重试的错误态，**不拿种子冒充真名册**", async () => {
    const gateway = new FakeTagsGateway(registryWith());
    gateway.getTagRegistry = async () => {
      throw new CanvasTagError(500, "CANVAS_TAG_REGISTRY_CORRUPTED", "名册坏了");
    };
    render(<TagManagerPanel client={gateway} assetIndexClient={assetIndex} />);
    await screen.findByRole("alert");
    expect(screen.getByText(/名册坏了/)).toBeInTheDocument();
    expect(screen.queryByDisplayValue("人物")).toBeNull();
  });

  it("画布标签组渲染七条预置色的中文名", async () => {
    const gateway = new FakeTagsGateway(registryWith());
    await mount(gateway);
    for (const label of ["人物", "场景", "待定版", "最终版", "道具", "音色", "服装"]) {
      expect(screen.getByDisplayValue(label)).toBeInTheDocument();
    }
    expect(screen.getByText("画布标签")).toBeInTheDocument();
    expect(screen.getByText("关键词")).toBeInTheDocument();
  });

  it("关键词标签用 `name` 显示", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);
    expect(screen.getByDisplayValue("甲")).toBeInTheDocument();
  });

  it("★ 每行的计数：在画布上、且打了这个标签的**资产**数（不是节点数、不是全库资产数）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    // 三种资产各来一个：① 在画布上 + 打了标签 → **算**；② 没在画布上 → **不算**；
    // ③ 在画布上但没打标签 → **不算**。少任何一种，这条断言就分不出"数资产"与别的口径。
    assetIndex.assets = [
      { id: "a1", path: "img/a1.png", name: "a1", tagIds: ["keyword:甲"] },
      { id: "a2", path: "img/a2.png", name: "a2", tagIds: ["keyword:甲"] },
      { id: "a3", path: "img/a3.png", name: "a3", tagIds: [] },
    ];
    assetIndex.canvasAssetIds = new Set(["a1", "a3"]);

    await mount(gateway);
    const cell = await waitFor(() => {
      const found = document.querySelector<HTMLElement>(
        '[data-action-ui-id="canvas.tag-manager-asset-count"][aria-label*="甲"]',
      );
      expect(found).not.toBeNull();
      return found!;
    });
    // 只有 a1 同时满足两条 ⇒ 1。旧口径（impact.nodeCount）在这里会给出别的数。
    await waitFor(() => expect(cell.textContent).toBe("1"));
  });

  it("计数**不再发 impact**（旧口径撤掉之后，开面板一条都不该发）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    assetIndex.assets = [{ id: "a1", path: "img/a1.png", name: "a1", tagIds: ["keyword:甲"] }];
    assetIndex.canvasAssetIds = new Set(["a1"]);
    await mount(gateway);
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="canvas.tag-manager"]')).toHaveAttribute(
        "data-loaded",
        "true",
      ),
    );
    expect(gateway.methodCalls("GET-IMPACT")).toHaveLength(0);
  });

  it("★ 按标签筛：只筛出**在画布上**、打了这条标签的资产", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    assetIndex.assets = [
      { id: "a1", path: "img/a1.png", name: "在画布上", tagIds: ["keyword:甲"] },
      { id: "a2", path: "img/a2.png", name: "没在画布上", tagIds: ["keyword:甲"] },
    ];
    assetIndex.canvasAssetIds = new Set(["a1"]);
    await mount(gateway);

    // 按行取（每一行的计数格都是筛选入口，`getByLabelText` 会撞多个）。
    const row = document.querySelector('[data-tag-id="keyword:甲"]')!;
    fireEvent.click(row.querySelector('[data-action-ui-id="canvas.tag-manager-asset-count"]')!);
    const items = await waitFor(() => {
      const found = document.querySelectorAll('[data-action-ui-id="canvas.tag-filter-item"]');
      expect(found).toHaveLength(1);
      return found;
    });
    expect(items[0].getAttribute("data-asset-id")).toBe("a1");
    expect(screen.getByText("在画布上")).toBeInTheDocument();
    expect(screen.queryByText("没在画布上")).toBeNull();

    // 清除筛选 → 结果区收起
    fireEvent.click(document.querySelector('[data-action-ui-id="canvas.tag-filter-clear"]')!);
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="canvas.tag-filter-result"]')).toBeNull(),
    );
  });
});

// ⚠️ 这里原先有一整块「★ 从界面贴标签（写路由两条下游都要喂）」的三条用例，
// 2026-09-21 **随那个挑选器一起撤了**：面板里的贴/摘开关按裁定撤掉
// （**管理器面板没有贴/摘入口**），摘标签回到胶囊上的叉。
// **"两个下游都喂"那条断言没有丢**——它挪到了 `assetIndex.test.ts` 的
// `★ removeAssetTag` 那一组（对着新的落点断言，比原来更贴实现）。
describe("显示（续）：颜色标签的删除叉", () => {
  it("**颜色标签没有删除叉**（只给 keyword 渲染它；后端也拒，400 `CANVAS_TAG_COLOR_NOT_DELETABLE`）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);
    const deleteButtons = document.querySelectorAll(
      '[data-action-ui-id="canvas.tag-manager-keyword-indicator"]',
    );
    // 八条标签里**只有一条**（那个关键词）带删除叉。
    expect(deleteButtons).toHaveLength(1);
  });
});

describe("增：新建关键词", () => {
  it("点「添加」→ 输入 → 回车 → 组件交给客户端恰 `{name, revision}`，随后新行出现", async () => {
    const gateway = new FakeTagsGateway(registryWith());
    await mount(gateway);
    gateway.replyWith(registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }], 5), {
      id: "keyword:甲",
      kind: "keyword",
      name: "甲",
    });

    fireEvent.click(screen.getByLabelText("新建关键词"));
    const input = screen.getByPlaceholderText("输入关键词");
    fireEvent.change(input, { target: { value: "甲" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => expect(gateway.methodCalls("POST")).toHaveLength(1));
    // 组件→客户端这一层只有两键；第三个键（`kind`）是**真客户端**写的，见下一条。
    expect(gateway.methodCalls("POST")[0].body).toEqual({ name: "甲", revision: 4 });
    await waitFor(() => expect(screen.getByDisplayValue("甲")).toBeInTheDocument());
  });

  it("★ 真实客户端：POST 出网体恰 `name` / `kind` / `revision`（缺 `kind` 即红）", async () => {
    const initial = registryWith();
    const created: CanvasTag = { id: "keyword:甲", kind: "keyword", name: "甲" };
    const next = registryWith([created], 5);
    // 记录**真实出网体**（`CanvasTagsClient.createTag` 自己 stringify 的 JSON）：
    // 假网关只能看见组件交出去的 `{name, revision}`，看不见客户端补的第三个键。
    const wireBodies: unknown[] = [];
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (method === "GET" && url === "/canvas-api/api/canvas/tag-registry") {
        return jsonReply(200, { registry: initial });
      }
      if (method === "POST" && url === "/canvas-api/api/canvas/tags") {
        wireBodies.push(JSON.parse(String(init?.body)));
        return jsonReply(201, { registry: next, tag: created });
      }
      throw new Error(`未安排的请求：${method} ${url}`);
    }) as typeof fetch;
    const client = new CanvasTagsClient({ baseUrl: "/canvas-api", fetchImpl });

    render(<TagManagerPanel client={client} assetIndexClient={assetIndex} />);
    await waitFor(() => {
      expect(document.querySelector('[data-action-ui-id="canvas.tag-manager"]')).toHaveAttribute(
        "data-loaded",
        "true",
      );
      expect(document.querySelectorAll("[data-tag-id]")).toHaveLength(initial.tags.length);
    });

    fireEvent.click(screen.getByLabelText("新建关键词"));
    const input = screen.getByPlaceholderText("输入关键词");
    fireEvent.change(input, { target: { value: "甲" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => expect(wireBodies).toHaveLength(1));
    // 后端 DTO 白名单恰好三个键（多一个回 400）：`kind` 必须是客户端写的
    // `"keyword"`（`canvasTagsClient.ts` 的 `ONLY_CREATABLE_TAG_KIND`）。
    expect(wireBodies[0]).toEqual({ name: "甲", kind: "keyword", revision: 4 });
    expect(Object.keys(wireBodies[0] as object).sort()).toEqual(["kind", "name", "revision"]);
    // 条目真的换了：响应体被面板消费（不是只发不看）。
    await waitFor(() => expect(screen.getByDisplayValue("甲")).toBeInTheDocument());
  });

  it("重名不发请求，只提示（`canvasTags.nameTaken`）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);

    fireEvent.click(screen.getByLabelText("新建关键词"));
    const input = screen.getByPlaceholderText("输入关键词");
    fireEvent.change(input, { target: { value: "甲" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await screen.findByText("已有同名标签");
    expect(gateway.methodCalls("POST")).toHaveLength(0);
  });

  it("空名字把新建行收掉，不发请求", async () => {
    const gateway = new FakeTagsGateway(registryWith());
    await mount(gateway);
    fireEvent.click(screen.getByLabelText("新建关键词"));
    const input = screen.getByPlaceholderText("输入关键词");
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(screen.queryByPlaceholderText("输入关键词")).toBeNull());
    expect(gateway.methodCalls("POST")).toHaveLength(0);
  });
});

describe("改：内联改名", () => {
  it("改了名失焦 → PATCH 带 `revision` 与 `name`", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);
    gateway.replyWith(registryWith([{ id: "keyword:甲", kind: "keyword", name: "乙" }]));

    const input = screen.getByDisplayValue("甲");
    await renameAndBlur(input, "乙");

    await waitFor(() => expect(gateway.methodCalls("PATCH")).toHaveLength(1));
    expect(gateway.methodCalls("PATCH")[0].body).toEqual({ revision: 4, name: "乙" });
    expect(gateway.methodCalls("PATCH")[0].tagId).toBe("keyword:甲");
  });

  it("改成一个已存在的名字：行内报错、**不发 PATCH**（的 `duplicate` 短路）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([
        { id: "keyword:甲", kind: "keyword", name: "甲" },
        { id: "keyword:乙", kind: "keyword", name: "乙" },
      ]),
    );
    await mount(gateway);

    const input = screen.getByDisplayValue("甲");
    await renameAndBlur(input, "乙");

    await screen.findByText("已有同名标签");
    expect(gateway.methodCalls("PATCH")).toHaveLength(0);
  });

  it("Esc 复原草稿且不发请求", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);
    const input = screen.getByDisplayValue("甲");
    fireEvent.change(input, { target: { value: "改了一半" } });
    fireEvent.keyDown(input, { key: "Escape" });
    await waitFor(() => expect(screen.getByDisplayValue("甲")).toBeInTheDocument());
    expect(gateway.methodCalls("PATCH")).toHaveLength(0);
  });

  it("改名失败 → 草稿复原成旧名 + 提示", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);
    gateway.updateTag = async (tagId: string) => {
      gateway.calls.push({ method: "PATCH", tagId });
      throw new CanvasTagError(500, "BOOM", "炸了");
    };

    const input = screen.getByDisplayValue("甲");
    await renameAndBlur(input, "乙");

    await screen.findByText("保存标签未成功，请重试");
    await waitFor(() => expect(screen.getByDisplayValue("甲")).toBeInTheDocument());
  });

  it("超长输入当场被截到限内（`canvasTags.nameTooLong` 的截断那一半）", async () => {
    const gateway = new FakeTagsGateway(registryWith());
    await mount(gateway);
    const input = screen.getByDisplayValue("人物");
    fireEvent.change(input, { target: { value: "人".repeat(10) } });
    // 12 宽 = 6 个中文。
    await waitFor(() => expect(input).toHaveValue("人".repeat(6)));
    await screen.findByText("已达上限：最多 6 个中文或 12 个英文字符");
  });
});

/**
 * ★ **2026-10-18 用户令：不做"死状态"——确认框做成活的。**
 *
 * 曾把 `getTagImpact` 与四条确认文案（中英各一份）都写好了却**零调用点**；
 * `handleDelete`**直连 `deleteTag`**——**不读 impact、不弹确认框**。
 * 本包此前沿用了那个死状态；本轮按用户令改成**点击 → 确认 → 才发 DELETE**：
 * 不读 impact（不加 API），确认框文案用本部署实情（无 10 秒撤销 ⇒「删除后不可恢复」）。
 *
 * 本组钉四件事：① 点叉只弹框、不发 DELETE；② 确认后**恰一次** DELETE、参数照旧
 * （`revision`）；③ 取消不发；④ 连点确认只发一次。
 */
describe("删：确认框是活的（2026-10-18 用户令，不做死状态）", () => {
  it("点删除叉 → 只弹确认框；DELETE 一次都不发", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    gateway.impact["keyword:甲"] = { assetCount: 3, nodeCount: 5 };
    await mount(gateway);
    gateway.replyWith(registryWith());
    const impactBefore = gateway.methodCalls("GET-IMPACT").length;

    fireEvent.click(screen.getByLabelText("删除"));

    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    expect(screen.getByRole("dialog").textContent).toContain("删除后不可恢复");
    // P-48：面板祖先工具浮坞 z-[57]，对话框必须到 60——jsdom 不查遮挡，
    // 这条只钉档位；真遮挡由 e1 的截图复核。
    expect(screen.getByRole("dialog").className).toContain("z-[60]");
    expect(gateway.methodCalls("DELETE")).toHaveLength(0);
    // 确认框**不读 impact**（那会多一发请求）——这一条照旧。
    expect(gateway.methodCalls("GET-IMPACT")).toHaveLength(impactBefore);
  });

  it("确认后 → **恰一次** DELETE，参数与原来一致（`revision`）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);
    gateway.replyWith(registryWith());

    fireEvent.click(screen.getByLabelText("删除"));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    fireEvent.click(
      document.querySelector('[data-action-ui-id="canvas.tag-manager-delete-confirm"]')!,
    );

    await waitFor(() => expect(gateway.methodCalls("DELETE")).toHaveLength(1));
    expect(gateway.methodCalls("DELETE")[0].body).toEqual({ revision: 4 });
    expect(gateway.methodCalls("DELETE")[0].tagId).toBe("keyword:甲");
  });

  it("取消 → 不发 DELETE，确认框收起", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);

    fireEvent.click(screen.getByLabelText("删除"));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    fireEvent.click(
      document.querySelector('[data-action-ui-id="canvas.tag-manager-delete-cancel"]')!,
    );

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(gateway.methodCalls("DELETE")).toHaveLength(0);
  });

  it("★ 回执里的 `updatedAssets` **要派出去**（那半段）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    assetIndex.assets = [
      { id: "a1", path: "img/a1.png", tagIds: ["keyword:甲"] },
      { id: "a2", path: "img/a2.png", tagIds: ["keyword:甲", "color:red"] },
    ];
    assetIndex.canvasAssetIds = new Set(["a1", "a2"]);
    await mount(gateway);
    gateway.deleteTag = async (tagId: string, revision: number) => {
      gateway.calls.push({ method: "DELETE", tagId, body: { revision } });
      return {
        ok: true as const,
        tagId,
        assetCount: 1,
        nodeCount: 2,
        registry: registryWith(),
        // 剥过之后那一份：a1 空了、a2 还剩 color:red。
        updatedAssets: [
          { id: "a1", tagIds: [] },
          { id: "a2", tagIds: ["color:red"] },
        ],
      };
    };

    const seen: unknown[] = [];
    const handler = (event: Event) => seen.push((event as CustomEvent).detail);
    window.addEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    try {
      fireEvent.click(screen.getByLabelText("删除"));
      await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
      fireEvent.click(
        document.querySelector('[data-action-ui-id="canvas.tag-manager-delete-confirm"]')!,
      );
      await waitFor(() => expect(gateway.methodCalls("DELETE")).toHaveLength(1));
    } finally {
      window.removeEventListener(CANVAS_ASSET_TAGS_UPDATED_EVENT, handler);
    }
    expect(seen).toEqual([
      [
        { id: "a1", tagIds: [] },
        { id: "a2", tagIds: ["color:red"] },
      ],
    ]);
    // **两个下游都要喂**：② 节点 data 的副本（上面那条事件），
    // ① 资产表快照自己（`mergeAsset`；计数/筛选读它）。
    const merged = getAssetIndexStore().getSnapshot().assets;
    expect(merged.find((asset) => asset.id === "a1")?.tagIds).toEqual([]);
    expect(merged.find((asset) => asset.id === "a2")?.tagIds).toEqual(["color:red"]);
  });

  it("删除失败 → 状态行 `删除标签失败，请重试`（catch 那一支，不改错误面）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);
    gateway.deleteTag = async (tagId: string) => {
      gateway.calls.push({ method: "DELETE", tagId });
      throw new CanvasTagError(500, "BOOM", "炸了");
    };

    fireEvent.click(screen.getByLabelText("删除"));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    fireEvent.click(
      document.querySelector('[data-action-ui-id="canvas.tag-manager-delete-confirm"]')!,
    );
    await screen.findByText("删除标签未成功，请重试");
  });

  it("同一条连点确认两次 → **只发一次 DELETE**（`deletingTagIdsRef` 那道闸）", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);
    let release: (() => void) | undefined;
    gateway.deleteTag = async (tagId: string) => {
      gateway.calls.push({ method: "DELETE", tagId });
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      return { ok: true, tagId, assetCount: 0, nodeCount: 0, registry: registryWith(), updatedAssets: [] };
    };

    fireEvent.click(screen.getByLabelText("删除"));
    await waitFor(() => expect(screen.getByRole("dialog")).toBeTruthy());
    const confirm = document.querySelector(
      '[data-action-ui-id="canvas.tag-manager-delete-confirm"]',
    )!;
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    // 第一次还挂着（没 settle），第二次必须被那道闸挡掉。
    expect(gateway.methodCalls("DELETE")).toHaveLength(1);
    release?.();
    await waitFor(() => expect(gateway.methodCalls("DELETE")).toHaveLength(1));
  });
});

describe("CAS：409 之后重取名册", () => {
  it("创建撞上修订冲突 → 重新 GET 一次名册（`recoverRegistryAfterError`）", async () => {
    const gateway = new FakeTagsGateway(registryWith());
    await mount(gateway);
    const before = gateway.reloadCount;
    gateway.createTag = async (request: { name: string; revision: number }) => {
      gateway.calls.push({ method: "POST", body: { name: request.name } });
      throw new CanvasTagError(409, "CANVAS_TAG_REVISION_CONFLICT", "修订号对不上", {
        revision: 9,
      });
    };

    fireEvent.click(screen.getByLabelText("新建关键词"));
    const input = screen.getByPlaceholderText("输入关键词");
    fireEvent.change(input, { target: { value: "甲" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await screen.findByText("保存标签未成功，请重试");
    await waitFor(() => expect(gateway.reloadCount).toBe(before + 1));
  });
});

/**
 * ★ 2026-10-13 包10 收尾枪：开合方向从"外面打任意变体覆盖"收编成 `placement` prop。
 *
 * 枪4 的写法是 `canvas/canvasToolDockConstants.ts` 里三条
 * `[&>div[data-action-ui-id='canvas.tag-manager']]:…` 覆盖类（从外面打本文件的壳类）；
 * 收编后**面板自己按 prop 摆**，两档各钉一条：
 * - 缺省 `below`＝旧皮逐字（向下开、右缘对齐）——**既有行为不许漂**；
 * - `above`＝向上开 ＋ 水平居中（对应壳自带那 6px 呼吸缝）。
 *
 * ⚠️ 这两条只钉**类名（结构契约）**：真几何（浮钮上方、缝 6px、居中、不出屏）
 * 由真机读数作证（收尾枪交付报告，1440／1024 两档），jsdom 不做布局。
 */
describe("开合方向（`placement` prop —— 收尾枪收编枪4 的任意变体覆盖）", () => {
  const PANEL = '[data-action-ui-id="canvas.tag-manager"]';

  it("缺省 `below`：壳保持旧皮那两条（`top-[calc(100%+6px)]` ＋ `right-0`），不带朝上那三条", () => {
    const gateway = new FakeTagsGateway(registryWith());
    render(<TagManagerPanel client={gateway} assetIndexClient={assetIndex} />);
    const panel = document.querySelector(PANEL) as HTMLElement;
    expect(panel.className).toContain("top-[calc(100%+6px)]");
    expect(panel.className).toContain("right-0");
    expect(panel.className).not.toContain("bottom-[calc(100%+6px)]");
    expect(panel.className).not.toContain("left-1/2");
    expect(panel.className).not.toContain("-translate-x-1/2");
  });

  it("`above`：壳翻到包含块上方 ＋ 水平居中（`bottom-[calc(100%+6px)]` ＋ `left-1/2 -translate-x-1/2`），不再写朝下那两条", () => {
    const gateway = new FakeTagsGateway(registryWith());
    render(<TagManagerPanel placement="above" client={gateway} assetIndexClient={assetIndex} />);
    const panel = document.querySelector(PANEL) as HTMLElement;
    expect(panel.className).toContain("bottom-[calc(100%+6px)]");
    expect(panel.className).toContain("left-1/2");
    expect(panel.className).toContain("-translate-x-1/2");
    expect(panel.className).not.toContain("top-[calc(100%+6px)]");
    expect(panel.className).not.toContain("right-0");
  });
});

describe("排序的数学（拖拽落地之后的那一段）", () => {
  const tags: CanvasTag[] = [
    { id: "color:blue", kind: "color", color: "#0A84FF" },
    { id: "color:red", kind: "color", color: "#FF5F57" },
    { id: "keyword:甲", kind: "keyword", name: "甲" },
    { id: "keyword:乙", kind: "keyword", name: "乙" },
  ];

  it("颜色组内换位：关键字组**原样跟在后面**（发出去的是全表 id）", () => {
    expect(computeReorderedTagIds(tags, "color:red", "color:blue")).toEqual([
      "color:red",
      "color:blue",
      "keyword:甲",
      "keyword:乙",
    ]);
  });

  it("关键字组内换位：颜色组仍在最前", () => {
    expect(computeReorderedTagIds(tags, "keyword:甲", "keyword:乙")).toEqual([
      "color:blue",
      "color:red",
      "keyword:乙",
      "keyword:甲",
    ]);
  });

  it("跨组（颜色拖到关键字上）→ `null`，**不该有写入**", () => {
    expect(computeReorderedTagIds(tags, "color:blue", "keyword:甲")).toBeNull();
    expect(computeReorderedTagIds(tags, "keyword:甲", "color:red")).toBeNull();
  });

  it("拖回原位 / 找不到的 id → `null`", () => {
    expect(computeReorderedTagIds(tags, "color:red", "color:red")).toBeNull();
    expect(computeReorderedTagIds(tags, "color:red", "color:不存在")).toBeNull();
    expect(computeReorderedTagIds(tags, "不存在", "color:red")).toBeNull();
  });

  it("**结果一定含有全部 id**（`CANVAS_TAG_ORDER_INCOMPLETE` 那道 400 的另一面）", () => {
    const ids = computeReorderedTagIds(tags, "color:blue", "color:red");
    expect(ids).not.toBeNull();
    expect([...ids!].sort()).toEqual(tags.map((tag) => tag.id).sort());
  });
});

/**
 * P-164：拖拽**仍只排序**。
 *
 * 只钉接线：拖拽落地之后发的是排序 PUT、而且**一条资产贴标请求都不发**。
 * 落点几何不参与判据（jsdom 矩形全 0，见文件头）；这里的 `overId` 恰好落在
 * 第一行也无所谓——判的是"发哪条路由"，不是"换到第几位"。
 */
describe("P-164：拖拽仍只排序（不触发贴标）", () => {
  it("拖拽落地 ⇒ 只发排序 PUT，资产标签突变一次都不发", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }], 5),
    );
    const nextRegistry = structuredClone(gateway.registry);
    nextRegistry.tags = [
      nextRegistry.tags[1]!,
      nextRegistry.tags[0]!,
      ...nextRegistry.tags.slice(2),
    ];
    gateway.replyWith(nextRegistry);
    await mount(gateway);

    const handles = document.querySelectorAll<HTMLElement>(
      '[data-action-ui-id="canvas.tag-manager-drag"]',
    );
    expect(handles.length).toBe(8);
    // 拖第二行（color:purple）→ 越过 4px 阈值；落点由 jsdom 全 0 矩形决定（不判它）。
    fireEvent.pointerDown(handles[1] as HTMLElement, { button: 0, clientY: 100 });
    fireEvent.pointerMove(window, { clientY: 110 });
    fireEvent.pointerUp(window);

    await waitFor(() => expect(gateway.methodCalls("PUT")).toHaveLength(1));
    expect(gateway.methodCalls("PUT")[0]?.body).toEqual({
      tagIds: [
        "color:purple",
        "color:blue",
        "color:orange",
        "color:deep-purple",
        "color:red",
        "color:green",
        "color:yellow",
        "keyword:甲",
      ],
      revision: 5,
    });
    // "只排序"的另一半：没有顺手对任何资产贴/摘标签。
    expect(assetIndex.tagMutations).toHaveLength(0);
    // ★ 14 号审计 S2：只断言"PUT 一条"抓不到「commitReorder 里多打一发 updateTag」——
    // 那次变异下本组 6 passed。拖拽落地的写路由**集合必须恰为 {PUT}**：
    expect(gateway.methodCalls("PATCH")).toHaveLength(0);
    expect(gateway.methodCalls("POST")).toHaveLength(0);
    expect(gateway.methodCalls("DELETE")).toHaveLength(0);
    const writeMethods = new Set(
      gateway.calls
        .map((call) => call.method)
        .filter((method) => method !== "GET" && method !== "GET-IMPACT"),
    );
    expect([...writeMethods]).toEqual(["PUT"]);
  });
});

/** 手动结算的一个 Promise——"在途请求"的用例靠它把回包时机抓在自己手里。 */
function deferredRegistry(): {
  promise: Promise<CanvasTagRegistry>;
  resolve(value: CanvasTagRegistry): void;
} {
  let resolve!: (value: CanvasTagRegistry) => void;
  const promise = new Promise<CanvasTagRegistry>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

/**
 * P-38（2026-10-18，2c B2 实测 W-234）：**重试成功后错误条不消失**。
 *
 * 旧 `reload()` 只 `setRegistryRaw`，从不清 `loadError` ⇒ 重试那一发 GET 已经 200、
 * 名册也回来了，屏幕上却仍钉着一块 `role=alert`（用户看到"重试成功但还报错"）。
 * 本组钉四格：① 成功清错误、数据上屏；② 再失败保留错误并换成本次原因；
 * ③ 连点只发一次 GET；④ 卸载后回包不炸。
 */
describe("P-38：错误态重试", () => {
  /** 首载必失败、之后每一发的落法由用例安排；顺带把每一次 GET 记进 `calls`。 */
  function arrangeAfterFirstFailure(
    gateway: FakeTagsGateway,
    firstMessage: string,
    later: () => Promise<CanvasTagRegistry>,
  ): void {
    let attempts = 0;
    gateway.getTagRegistry = async () => {
      attempts += 1;
      gateway.calls.push({ method: "GET" });
      if (attempts === 1) {
        throw new CanvasTagError(500, "CANVAS_TAG_REGISTRY_CORRUPTED", firstMessage);
      }
      return later();
    };
  }

  const getCalls = (gateway: FakeTagsGateway): number =>
    gateway.calls.filter((call) => call.method === "GET").length;

  it("拉取失败 ⇒ `role=alert`；点重试且拿到新名册 ⇒ 错误条消失、数据上屏", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }], 5),
    );
    arrangeAfterFirstFailure(gateway, "名册坏了", async () => structuredClone(gateway.registry));

    render(<TagManagerPanel client={gateway} assetIndexClient={assetIndex} />);
    await screen.findByRole("alert");
    expect(screen.getByText(/名册坏了/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "重试" }));

    // 回归点（P-38）：旧 `reload()` 成功只灌数据、不清 `loadError`，alert 会一直留着。
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    await waitFor(() => expect(screen.getByDisplayValue("甲")).toBeInTheDocument());
    expect(document.querySelector('[data-action-ui-id="canvas.tag-manager"]')).toHaveAttribute(
      "data-loaded",
      "true",
    );
    expect(getCalls(gateway)).toBe(2); // 首载失败 1 发 + 重试 1 发
  });

  it("重试**再失败** ⇒ 错误态保留，并换成本次的原因（不假装成功）", async () => {
    const gateway = new FakeTagsGateway(registryWith());
    arrangeAfterFirstFailure(gateway, "名册坏了", async () => {
      throw new CanvasTagError(500, "CANVAS_TAG_REGISTRY_CORRUPTED", "这次还是坏");
    });

    render(<TagManagerPanel client={gateway} assetIndexClient={assetIndex} />);
    await screen.findByRole("alert");

    fireEvent.click(screen.getByRole("button", { name: "重试" }));

    await screen.findByText(/这次还是坏/);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText(/名册坏了/)).toBeNull();
  });

  it("重试连点只发**一次** GET（在途那一发被复用）", async () => {
    const gateway = new FakeTagsGateway(registryWith());
    const retry = deferredRegistry();
    arrangeAfterFirstFailure(gateway, "名册坏了", () => retry.promise);

    render(<TagManagerPanel client={gateway} assetIndexClient={assetIndex} />);
    await screen.findByRole("alert");

    const button = screen.getByRole("button", { name: "重试" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(getCalls(gateway)).toBe(2); // 首载失败 1 发 + 重试 1 发；第二下不许再发

    await act(async () => retry.resolve(registryWith()));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(getCalls(gateway)).toBe(2);
  });

  it("卸载后回包不炸（不再对着已卸载的组件 setState）", async () => {
    const gateway = new FakeTagsGateway(registryWith());
    const retry = deferredRegistry();
    arrangeAfterFirstFailure(gateway, "名册坏了", () => retry.promise);

    const view = render(<TagManagerPanel client={gateway} assetIndexClient={assetIndex} />);
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    view.unmount();

    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    try {
      await act(async () => retry.resolve(registryWith()));
    } finally {
      consoleError.mockRestore();
    }
    expect(consoleError).not.toHaveBeenCalled();
  });
});

/**
 * 批次 7 补测：**保存在途时行内输入必须禁用**。
 *
 * 咬住 `InlineNameEditor` 的 `disabled={busy}` 单点：把 busy 写成恒 false
 * 或删掉该属性，本组第一枪就红。用可控的 PATCH promise 把"在途"这格
 * 抓在手里，回包后再断言恢复可编辑。
 */
describe("busy：保存在途时行内输入禁用", () => {
  it("改名 PATCH 未回包 ⇒ 行内输入 disabled；回包后恢复可编辑", async () => {
    const gateway = new FakeTagsGateway(
      registryWith([{ id: "keyword:甲", kind: "keyword", name: "甲" }]),
    );
    await mount(gateway);

    // 手动结算的 PATCH：请求发出后悬着，直到用例放行。
    let releaseUpdate!: (value: CanvasTagMutation) => void;
    gateway.updateTag = async (
      tagId: string,
      request: { revision: number; name?: string; color?: string },
    ) => {
      const body: Record<string, unknown> = { revision: request.revision };
      if (request.name !== undefined) body.name = request.name;
      if (request.color !== undefined) body.color = request.color;
      gateway.calls.push({ method: "PATCH", tagId, body });
      return new Promise<CanvasTagMutation>((resolve) => {
        releaseUpdate = resolve;
      });
    };

    const input = await screen.findByDisplayValue("甲");
    // 挂载后的异步取数/行同步可能还在落定；先确认这一格已可编辑，再进入改名步骤。
    await waitFor(() => expect(input).not.toBeDisabled());

    // 改名：change 与失焦各用一次 act 包住，保证 React 提交落在下一断言之前。
    // （不走共享的 renameAndBlur：它内部有一个 setTimeout(0) 的等待缝，忙机器上会抖。）
    await act(async () => {
      fireEvent.change(input, { target: { value: "乙" } });
    });
    await waitFor(() => expect(input).toHaveValue("乙"));

    await act(async () => {
      fireEvent.focusOut(input);
    });
    await waitFor(() => expect(gateway.methodCalls("PATCH")).toHaveLength(1));

    // 在途：输入框必须禁用（防重复提交/防同时改另一个名字），且草稿值仍是"乙"。
    expect(input).toBeDisabled();
    expect(input).toHaveValue("乙");

    const renamedTag: CanvasTag = { id: "keyword:甲", kind: "keyword", name: "乙" };
    await act(async () => {
      releaseUpdate({ registry: registryWith([renamedTag]), tag: renamedTag });
      // 让 applyMutation 的 setState 与后续 effect 在同一个 act 里 flush。
      await Promise.resolve();
    });
    await waitFor(() => expect(input).not.toBeDisabled());
    // 回包后草稿仍是"乙"，没有被回滚成旧名。
    expect(input).toHaveValue("乙");
  });
});
