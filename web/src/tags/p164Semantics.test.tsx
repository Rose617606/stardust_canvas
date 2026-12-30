/** P-164 用户语义 —— 节点「快选贴标」的真身测试（2026-10-22）。
 *
 * 钉的是**用户看到/点到的那一层**，不是纯函数：
 * - a 选中节点 ⇒ 快选钮可见、点开是两组**带文字名**的标签；
 * - b 彩色单选：选新色走 `assign`，后端"新色置首、旧色全摘"落地后旧色消失；
 * - c 关键词多选：可先后贴两条，再点已贴的一条走 `remove`；
 * - d 新建关键词：输入新名字提交 ⇒ `createTag` 一次，随即把新 tag `assign` 到当前节点；
 * - e 同名复用：显示名命中本地名册 ⇒ 不 `createTag`，直接对已有 tag id 发 `assign`；
 * - f 服务端 409 兜底：重取名册后再次提交走同名复用，名册里仍只有一条同名标签；
 * - g 「新建关键词」入口存在（`canvasTags.newKeyword`）；
 * - h 失败只上屏稳定文案（`TAG_STRINGS.saveFailed`），原始错误只进 console。
 *
 * 夹具纪律：替的是**网关**（`AssetIndexClientLike.mutateAssetTags` 与
 * `CanvasTagsClientLike.createTag/getTagRegistry` 那两跳），`NodeTagLabels` /
 * `mutateAssetTag` / 资产索引 store / 名册快照全部跑真身。
 * 节点组件吃 React Flow 上下文，所以夹具起一个真 `<ReactFlow>`（同
 * `NodeTagLabels.test.tsx` 的搭法）。
 */

import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import { NodeTagLabels } from "./NodeTagLabels";
import {
  CANVAS_TAG_REGISTRY_VERSION,
  type CanvasTag,
  type CanvasTagRegistry,
} from "./tagRegistry";
import {
  createAssetIndexStore,
  getAssetIndexStore,
  resetDefaultAssetIndexClient,
  setAssetIndexStore,
  setDefaultAssetIndexClient,
  type AssetIndexClientLike,
  type AssetIndexEntry,
} from "./assetIndex";
import {
  CANVAS_TAG_DUPLICATE_NAME_CODE,
  CanvasTagError,
  CanvasTagsClient,
  resetDefaultCanvasTagsClient,
  setDefaultCanvasTagsClient,
  type CanvasTagMutation,
  type CanvasTagsClientLike,
} from "./canvasTagsClient";
import { publishTagRegistry, resetTagRegistrySnapshot } from "./tagRegistryStore";
import { TAG_STRINGS, resolveTagName } from "./tagStrings";

const COLOR_RED: CanvasTag = {
  id: "color:red",
  kind: "color",
  color: "#FF5F57",
  legacyNameKey: "canvasTags.preset.red",
};
const COLOR_BLUE: CanvasTag = {
  id: "color:blue",
  kind: "color",
  color: "#0A84FF",
  legacyNameKey: "canvasTags.preset.blue",
};
const KEYWORD_HERO: CanvasTag = { id: "keyword:hero", kind: "keyword", name: "英雄" };
const KEYWORD_SCENE: CanvasTag = { id: "keyword:scene", kind: "keyword", name: "场景" };

const BASE_TAGS: readonly CanvasTag[] = [COLOR_RED, COLOR_BLUE, KEYWORD_HERO, KEYWORD_SCENE];

/** 服务端原话里会带出来的"内部 id"标记——用于断言它**没有**上屏。 */
const SERVER_INTERNAL_MARKER = "tag-id-9f2c-internal";

function registryWith(tags: readonly CanvasTag[], revision = 1): CanvasTagRegistry {
  return {
    version: CANVAS_TAG_REGISTRY_VERSION,
    revision,
    orderMode: "default",
    tags: [...tags],
  };
}

/** 名册里**显示名**等于 `name` 的条目数（"同名仍只有一条"的判据；与 `createKeyword` 同尺子）。 */
function countTagsNamed(registry: CanvasTagRegistry, name: string): number {
  return registry.tags.filter((tag) => resolveTagName(tag).trim() === name).length;
}

/** 一条最小 `Response` 替身：只给 `CanvasTagsClient` 用到的两格（`ok` / `status` / `json`）。 */
function jsonReply(status: number, json: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => json,
  } as unknown as Response;
}

function publishRegistry(): void {
  publishTagRegistry(registryWith(BASE_TAGS));
}

interface MutationCall {
  assetIds: readonly string[];
  tagId: string;
  operation: "assign" | "remove";
}

/** 资产表+写口的网关替身：写口照后端语义改自己那份（彩色 assign＝新色置首、旧色全摘）。 */
class FakeAssetIndexClient implements AssetIndexClientLike {
  assets: AssetIndexEntry[] = [{ id: "a1", path: "img/a.png", tagIds: [] }];
  calls: MutationCall[] = [];
  /** 非 `null` ⇒ 这次写口**发出去后失败**（模拟网关 500；调用记录仍留着）。 */
  mutationError: Error | null = null;

  async getAssets(): Promise<AssetIndexEntry[]> {
    return this.assets.map((asset) => ({ ...asset, tagIds: [...(asset.tagIds ?? [])] }));
  }

  async getCanvasAssetIds(): Promise<Set<string>> {
    return new Set(["a1"]);
  }

  async mutateAssetTags(request: MutationCall): Promise<{ id: string; tagIds: string[] }[]> {
    this.calls.push({ ...request });
    if (this.mutationError !== null) throw this.mutationError;
    for (const assetId of request.assetIds) {
      const asset = this.assets.find((candidate) => candidate.id === assetId);
      if (!asset) continue;
      const current = asset.tagIds ?? [];
      if (request.operation === "remove") {
        asset.tagIds = current.filter((tagId) => tagId !== request.tagId);
        continue;
      }
      // 后端 `mutate_canvas_asset_tag_ids`：彩色 assign 先把旧色全摘、新色置首。
      asset.tagIds = request.tagId.startsWith("color:")
        ? [request.tagId, ...current.filter((tagId) => !tagId.startsWith("color:"))]
        : current.includes(request.tagId)
          ? current
          : [...current, request.tagId];
    }
    return request.assetIds.map((assetId) => ({
      id: assetId,
      tagIds: [...(this.assets.find((asset) => asset.id === assetId)?.tagIds ?? [])],
    }));
  }
}

/**
 * 标签名册路由的网关替身（`CanvasTagsClientLike`）：只实现本条链会用到的两条——
 * `createTag`（默认：按序生成 id、追加进服务端名册）与 `getTagRegistry`（409 兜底重取）。
 */
class FakeCanvasTagsClient implements CanvasTagsClientLike {
  /** 服务端此刻的名册（`getTagRegistry` 返回它）。 */
  registry: CanvasTagRegistry;
  /** 组件→客户端这一层的请求（**只有 `name` / `revision`**）。
   *  出网体的第三个键 `kind` 由真客户端写，假替身看不见——那一条由下面
   *  「★ 真实客户端」用例用假 `fetch` 记录 raw body 来钉（14 号审计 S1）。 */
  createCalls: { name: string; revision: number }[] = [];
  registryCalls = 0;
  /** 覆盖 `createTag` 的行为（默认见下）；抛错即模拟服务端拒绝。 */
  createImpl: ((request: { name: string; revision: number }) => Promise<CanvasTagMutation>) | null =
    null;

  constructor(registry: CanvasTagRegistry) {
    this.registry = registry;
  }

  async getTagRegistry(): Promise<CanvasTagRegistry> {
    this.registryCalls += 1;
    return this.registry;
  }

  async createTag(request: { name: string; revision: number }): Promise<CanvasTagMutation> {
    this.createCalls.push({ ...request });
    if (this.createImpl !== null) return this.createImpl(request);
    const tag: CanvasTag = {
      id: `keyword:new-${this.createCalls.length}`,
      kind: "keyword",
      name: request.name,
    };
    this.registry = {
      ...this.registry,
      revision: this.registry.revision + 1,
      tags: [...this.registry.tags, tag],
    };
    return { registry: this.registry, tag };
  }

  async updateTag(): Promise<CanvasTagMutation> {
    throw new Error("FakeCanvasTagsClient.updateTag 不应被调用");
  }

  async reorderTags(): Promise<CanvasTagRegistry> {
    throw new Error("FakeCanvasTagsClient.reorderTags 不应被调用");
  }

  async getTagImpact(): Promise<never> {
    throw new Error("FakeCanvasTagsClient.getTagImpact 不应被调用");
  }

  async deleteTag(): Promise<never> {
    throw new Error("FakeCanvasTagsClient.deleteTag 不应被调用");
  }
}

function HarnessNode(): ReactElement {
  return <NodeTagLabels tags={[]} />;
}

const NODE_TYPES = { harness: HarnessNode };

let client: FakeAssetIndexClient;
let tagClient: FakeCanvasTagsClient;

beforeEach(() => {
  client = new FakeAssetIndexClient();
  tagClient = new FakeCanvasTagsClient(registryWith(BASE_TAGS));
  setAssetIndexStore(createAssetIndexStore());
  getAssetIndexStore().setReady(
    [{ id: "a1", path: "img/a.png", tagIds: [] }],
    new Set(["a1"]),
  );
  publishRegistry();
  setDefaultAssetIndexClient(client);
  setDefaultCanvasTagsClient(tagClient);
});

afterEach(() => {
  cleanup();
  resetDefaultAssetIndexClient();
  resetDefaultCanvasTagsClient();
  resetTagRegistrySnapshot();
  vi.restoreAllMocks();
});

/** 起真 React Flow，只装一个**已选中**的节点（`selected: true` 是快选钮的判据之一）。 */
function mountSelectedNode(): void {
  render(
    <ReactFlowProvider>
      <ReactFlow
        nodes={[
          {
            id: "n1",
            type: "harness",
            position: { x: 0, y: 0 },
            data: {},
            assetId: "a1",
            selected: true,
          } as never,
        ]}
        edges={[]}
        nodeTypes={NODE_TYPES}
        proOptions={{ hideAttribution: true }}
      />
    </ReactFlowProvider>,
  );
}

function triggerButton(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[data-action-ui-id="canvas.node-tag-trigger"]');
}

function pickerPanel(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[data-action-ui-id="canvas.tag-picker-panel"]');
}

function pickerItem(tagId: string): HTMLElement {
  return document.querySelector<HTMLElement>(
    `[data-action-ui-id="canvas.tag-picker-item"][data-tag-id="${tagId}"]`,
  ) as HTMLElement;
}

function pickerItemOrNull(tagId: string): HTMLElement | null {
  return document.querySelector<HTMLElement>(
    `[data-action-ui-id="canvas.tag-picker-item"][data-tag-id="${tagId}"]`,
  );
}

async function openPicker(): Promise<HTMLElement> {
  await waitFor(() => expect(triggerButton()).not.toBeNull());
  fireEvent.click(triggerButton() as HTMLElement);
  await waitFor(() => expect(pickerPanel()).not.toBeNull());
  return pickerPanel() as HTMLElement;
}

/** 「新建关键词」入口（`canvas.node-tag-create`）。 */
function createButton(): HTMLElement {
  return document.querySelector<HTMLElement>(
    '[data-action-ui-id="canvas.node-tag-create"]',
  ) as HTMLElement;
}

function createInput(): HTMLInputElement | null {
  return document.querySelector<HTMLInputElement>(
    '[data-action-ui-id="canvas.node-tag-create-input"]',
  );
}

/** 点开新建行 → 输入名字 → Enter 提交（与用户路径同一条：`handleCreate`）。
 *
 * `act` 包住：`handleCreate` 是 async（`createTag` → `publishTagRegistry` → `mutateAssetTag`
 * → 面板 setState 都在 await 之后落地），不包会有"update not wrapped in act"的噪声。
 */
async function submitNewKeyword(name: string): Promise<void> {
  fireEvent.click(createButton());
  const input = await waitFor(() => {
    const element = createInput();
    expect(element).not.toBeNull();
    return element as HTMLInputElement;
  });
  await act(async () => {
    fireEvent.change(input, { target: { value: name } });
    fireEvent.keyDown(input, { key: "Enter" });
    // 让整条 await 链跑完（微任务 + 一轮宏任务）。
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

/** 面板里那条稳定失败提示（`role="alert"`）；没有就是 `null`。 */
function alertText(): string | null {
  return screen.queryByRole("alert")?.textContent ?? null;
}

function assetTagIds(): string[] | undefined {
  return getAssetIndexStore()
    .getSnapshot()
    .assets.find((asset) => asset.id === "a1")?.tagIds;
}

describe("P-164·a 贴标入口可达", () => {
  it("选中节点 ⇒ 快选钮可见；点开是「画布标签／关键词」两组，条目带**文字名**", async () => {
    mountSelectedNode();
    const panel = await openPicker();
    expect(panel.textContent).toContain("画布标签");
    expect(panel.textContent).toContain("关键词");
    expect(panel.textContent).toContain("人物");
    expect(panel.textContent).toContain("英雄");
    expect(pickerItem("color:red").textContent).toContain("人物");
    expect(pickerItem("keyword:hero").textContent).toContain("英雄");
  });
});

describe("P-164·b 彩色单选（替换）", () => {
  it("选新色 ⇒ 发 assign；后端替换落地后旧色移除、新色加入", async () => {
    mountSelectedNode();
    await openPicker();

    fireEvent.click(pickerItem("color:red"));
    await waitFor(() => expect(client.calls).toHaveLength(1));
    expect(client.calls[0]).toEqual({
      assetIds: ["a1"],
      tagId: "color:red",
      operation: "assign",
    });
    await waitFor(() => expect(assetTagIds()).toEqual(["color:red"]));
    await waitFor(() => expect(pickerItem("color:red").getAttribute("aria-pressed")).toBe("true"));

    // 面板不因"已有标签"自动关（`pickerOpen && canPick`）；再选一色＝替换。
    fireEvent.click(pickerItem("color:blue"));
    await waitFor(() => expect(client.calls).toHaveLength(2));
    expect(client.calls[1]).toEqual({
      assetIds: ["a1"],
      tagId: "color:blue",
      operation: "assign",
    });
    await waitFor(() => expect(assetTagIds()).toEqual(["color:blue"]));
    expect(assetTagIds()).not.toContain("color:red");
    expect(pickerItem("color:red").getAttribute("aria-pressed")).toBe("false");
    expect(pickerItem("color:blue").getAttribute("aria-pressed")).toBe("true");
  });
});

describe("P-164·c 关键词多选与移除", () => {
  it("先后贴两条关键词：都是 assign；再点已贴的一条 ⇒ remove，只剩另一条", async () => {
    mountSelectedNode();
    await openPicker();

    fireEvent.click(pickerItem("keyword:hero"));
    await waitFor(() => expect(assetTagIds()).toEqual(["keyword:hero"]));
    fireEvent.click(pickerItem("keyword:scene"));
    await waitFor(() => expect(assetTagIds()).toEqual(["keyword:hero", "keyword:scene"]));

    expect(client.calls.slice(0, 2)).toEqual([
      { assetIds: ["a1"], tagId: "keyword:hero", operation: "assign" },
      { assetIds: ["a1"], tagId: "keyword:scene", operation: "assign" },
    ]);
    expect(pickerItem("keyword:hero").getAttribute("aria-pressed")).toBe("true");
    expect(pickerItem("keyword:scene").getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(pickerItem("keyword:hero"));
    await waitFor(() => expect(assetTagIds()).toEqual(["keyword:scene"]));
    expect(client.calls[2]).toEqual({
      assetIds: ["a1"],
      tagId: "keyword:hero",
      operation: "remove",
    });
    expect(pickerItem("keyword:hero").getAttribute("aria-pressed")).toBe("false");
    expect(pickerItem("keyword:scene").getAttribute("aria-pressed")).toBe("true");
  });
});

describe("P-164·d 新建关键词（建完即贴）", () => {
  it("输入新名字并提交 ⇒ `createTag` 恰一次；随即把新 tag `assign` 到当前节点", async () => {
    mountSelectedNode();
    await openPicker();

    await submitNewKeyword("新词");

    // ① 建：只发一次，带当前名册版本（CAS）。
    await waitFor(() => expect(tagClient.createCalls).toHaveLength(1));
    expect(tagClient.createCalls[0]).toEqual({ name: "新词", revision: 1 });

    // ② 贴：出网体恰好三键，tagId 就是刚建出来的那一条。
    await waitFor(() => expect(client.calls).toHaveLength(1));
    expect(client.calls[0]).toEqual({
      assetIds: ["a1"],
      tagId: "keyword:new-1",
      operation: "assign",
    });

    // ③ 用户看得见：资产行已贴上；节点打标面板里出现这条关键词且是「已贴」态。
    //    （关键词**不上画布胶囊**，见 `NodeTagLabels.test.tsx` 那条纯函数测。）
    await waitFor(() => expect(assetTagIds()).toEqual(["keyword:new-1"]));
    const newRow = pickerItemOrNull("keyword:new-1");
    expect(newRow).not.toBeNull();
    expect(newRow?.textContent).toContain("新词");
    expect(newRow?.getAttribute("aria-pressed")).toBe("true");
    expect(pickerPanel()?.textContent).toContain("新词");
    // 打上标签后快选钮收起（`canQuickTag` 要求"还没有标签"）——assign 真的落地了。
    await waitFor(() => expect(triggerButton()).toBeNull());
  });

  it("★ 真实客户端：新建关键词的 POST 出网体带 `kind=\"keyword\"`（缺了即红）", async () => {
    // 假替身的 `createCalls` 只能看见组件交出去的 `{name, revision}`；`kind` 是
    // `CanvasTagsClient.createTag` 自己补的。这里把**真客户端**接进来，用假 `fetch`
    // 记录 raw body——删掉真客户端的 `kind`，本用例必须红（14 号审计 S1）。
    const wireBodies: unknown[] = [];
    let serverRegistry = registryWith(BASE_TAGS, 1);
    const created: CanvasTag = { id: "keyword:new-wire", kind: "keyword", name: "新词" };
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (method === "POST" && url === "/canvas-api/api/canvas/tags") {
        wireBodies.push(JSON.parse(String(init?.body)));
        serverRegistry = {
          ...serverRegistry,
          revision: serverRegistry.revision + 1,
          tags: [...serverRegistry.tags, created],
        };
        return jsonReply(201, { registry: serverRegistry, tag: created });
      }
      if (method === "GET" && url === "/canvas-api/api/canvas/tag-registry") {
        return jsonReply(200, { registry: serverRegistry });
      }
      throw new Error(`未安排的请求：${method} ${url}`);
    }) as typeof fetch;
    setDefaultCanvasTagsClient(new CanvasTagsClient({ baseUrl: "/canvas-api", fetchImpl }));

    mountSelectedNode();
    await openPicker();
    await submitNewKeyword("新词");

    await waitFor(() => expect(wireBodies).toHaveLength(1));
    // 后端 DTO 白名单恰好三键（多一个回 400）；`kind` 必须是客户端写的 `"keyword"`。
    expect(wireBodies[0]).toEqual({ name: "新词", kind: "keyword", revision: 1 });
    expect(Object.keys(wireBodies[0] as object).sort()).toEqual(["kind", "name", "revision"]);
    // 响应被消费：新 tag 真的贴到了当前节点。
    await waitFor(() => expect(assetTagIds()).toEqual(["keyword:new-wire"]));
  });
});

describe("P-164·e 同名复用（本地名册命中）", () => {
  it("输入已有显示名 ⇒ 不调 `createTag`，直接对已有 tag id 发 `assign`", async () => {
    mountSelectedNode();
    await openPicker();

    await submitNewKeyword("英雄");

    await waitFor(() => expect(client.calls).toHaveLength(1));
    expect(client.calls[0]).toEqual({
      assetIds: ["a1"],
      tagId: "keyword:hero",
      operation: "assign",
    });
    expect(tagClient.createCalls).toHaveLength(0);
    expect(tagClient.registryCalls).toBe(0); // 本地命中就不会碰服务端名册
    await waitFor(() => expect(assetTagIds()).toEqual(["keyword:hero"]));
    expect(countTagsNamed(tagClient.registry, "英雄")).toBe(1);
  });
});

describe("P-164·f 服务端 409 同名兜底", () => {
  it("`CANVAS_TAG_DUPLICATE_NAME` ⇒ 重取名册；再次提交走复用，名册仍只一条同名", async () => {
    // 场景：本地名册过期（不知道服务端已有「冷门词」）⇒ create 撞 409。
    const serverTag: CanvasTag = {
      id: "keyword:server-9f2c",
      kind: "keyword",
      name: "冷门词",
    };
    tagClient.registry = registryWith([...BASE_TAGS, serverTag]);
    tagClient.createImpl = async () => {
      throw new CanvasTagError(
        409,
        CANVAS_TAG_DUPLICATE_NAME_CODE,
        `同名标签已存在（${SERVER_INTERNAL_MARKER}）`,
      );
    };
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    mountSelectedNode();
    await openPicker();
    await submitNewKeyword("冷门词");

    // ① 兜底：重取一次服务端名册，面板随即能列出那条同名标签（下一次才走得到复用）。
    await waitFor(() => expect(tagClient.registryCalls).toBe(1));
    await waitFor(() => expect(pickerItemOrNull("keyword:server-9f2c")).not.toBeNull());
    // ② 失败仍只上屏稳定文案。
    await waitFor(() => expect(alertText()).toBe(TAG_STRINGS.saveFailed));
    expect(document.body.textContent).not.toContain(SERVER_INTERNAL_MARKER);
    expect(countTagsNamed(tagClient.registry, "冷门词")).toBe(1);

    // ③ 再次提交同名：本地名册已刷新 ⇒ 直接 assign，不建第二条。
    await submitNewKeyword("冷门词");
    await waitFor(() => expect(client.calls).toHaveLength(1));
    expect(client.calls[0]).toEqual({
      assetIds: ["a1"],
      tagId: "keyword:server-9f2c",
      operation: "assign",
    });
    expect(tagClient.createCalls).toHaveLength(1); // 只有第一次那次（被 409 拒掉）
    expect(countTagsNamed(tagClient.registry, "冷门词")).toBe(1);
    expect(
      errorSpy.mock.calls.some(([label]) => label === "[canvas] 新建关键词失败:"),
    ).toBe(true);
  });
});

describe("P-164·h 失败只上屏稳定文案", () => {
  it("`createTag` 失败 ⇒ role=alert 只显示稳定文案；服务端原话与内部 id 不上屏", async () => {
    tagClient.createImpl = async () => {
      throw new Error(`内部标签 id ${SERVER_INTERNAL_MARKER} 创建失败`);
    };
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    mountSelectedNode();
    await openPicker();
    await submitNewKeyword("新词");

    await waitFor(() => expect(alertText()).toBe(TAG_STRINGS.saveFailed));
    expect(document.body.textContent).not.toContain(SERVER_INTERNAL_MARKER);
    expect(document.body.textContent).not.toContain("内部标签 id");
    expect(client.calls).toHaveLength(0); // 建都没成，不发 assign
    // 原始错误只进 console（第一条参数是日志前缀，第二条是原始 error）。
    const log = errorSpy.mock.calls.find(([label]) => label === "[canvas] 新建关键词失败:");
    expect(log).toBeDefined();
    expect((log?.[1] as Error).message).toContain(SERVER_INTERNAL_MARKER);
  });

  it("建成但 `assign` 失败 ⇒ 同样只上屏稳定文案；重取名册，原始错误只进 console", async () => {
    client.mutationError = new Error(`网关 500：tag ${SERVER_INTERNAL_MARKER}`);
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    mountSelectedNode();
    await openPicker();
    await submitNewKeyword("新词");

    await waitFor(() => expect(alertText()).toBe(TAG_STRINGS.saveFailed));
    expect(tagClient.createCalls).toHaveLength(1);
    expect(client.calls).toHaveLength(1);
    expect(client.calls[0]).toMatchObject({ assetIds: ["a1"], operation: "assign" });
    expect(assetTagIds()).toEqual([]); // 写失败，资产行没被改
    expect(document.body.textContent).not.toContain(SERVER_INTERNAL_MARKER);
    // 建立成功、贴失败：名册在 catch 里重取一次（下一次能走同名复用）。
    expect(tagClient.registryCalls).toBe(1);
    expect(
      errorSpy.mock.calls.some(([label]) => label === "[canvas] 新建关键词失败:"),
    ).toBe(true);
  });
});

describe("P-164·g 新建关键词入口", () => {
  it("节点快选面板里有「新建关键词」入口（`canvasTags.newKeyword`）", async () => {
    mountSelectedNode();
    const panel = await openPicker();
    expect(screen.getByRole("button", { name: "新建关键词" })).toBeTruthy();
    expect(panel.textContent).toContain("新建关键词");
  });
});
