/** `AssetIndexClient` 的出网面 —— URL / 方法 / body / 信封解析 / 错误分支。
 *
 * ## 为什么单独一个文件（这条缝的来历）
 *
 * 前端测试审计实测（《前端测试与前后端集成实测》（2026-09-24，内部文档） §6.2）：
 * `assetIndex.ts:213` 的 `AssetIndexClient` 是**真 HTTP 客户端**（`:198` `fetchImpl` 注入点、
 * `:259` 真发请求），生产里真的被 `new` 出来（`canvas/CanvasToolDock.tsx:139`
 * `injectedAssetIndex ?? new AssetIndexClient({ baseUrl: baseUrl ?? resolveGatewayBaseUrl() })`），
 * 但**写下本文件时**全 `web/src` grep `new AssetIndexClient` **在测试里 0 次**
 * —— 它的 URL / body / 错误解析前端零覆盖。
 *
 * （本篇两处订正，均由 2026-10-13 包10 收尾枪写岗做：① 上一段「在测试里 0 次」原为
 * 现在时——已被本文件自身打破（`:94`／`:106`／`:375` 三处 `new AssetIndexClient`），
 * 改过去时；那句说的是本文件诞生时的实况，不是现状。② 上面那处坐标与下面用例名里那条，
 * 原引 ~~`TagManagerPanel.tsx:839`~~＝`CanvasTagManager` 的构造点——写下时（≤2026-09-27）为真，
 * **早在 2026-10-08 换壳批就已漂走**（HEAD 该构造点在 `:969`，`:839` 已是关键词输入框
 * 的 `onChange`），**非本次删件所致**；删件后原坐标更无所指。2026-10-13 复核后二次订正：
 * 改指现行生产构造点 `canvas/CanvasToolDock.tsx:139`（原写 `:135` 写时曾对，同会话随后
 * 在这行上方插了 4 行注释、未回查即漂；此处已回源逐行核过 `:134-140`）。）
 *
 * 同目录的 `assetIndex.test.ts` 用的全是 `fakeClient()` 字面量（`:142` `:220`），
 * 替的是 **client 接口那一跳**；`TagManagerPanel.test.tsx:181` 用 `FakeAssetIndex`，
 * 同一跳。**客户端自己那一跳，此前没有一条用例进过。**
 *
 * ## 桩插在哪一跳
 *
 * **fetch 那一跳**（与 `canvasTagsClient.test.ts:31-55` 同体例）：假 `fetchImpl` 只记录请求、
 * 发应答；`AssetIndexClient` 是**真身**，拼 URL / 建 body / 解析信封 / 抛错全走它自己的代码。
 * 另有一条**不注入 `fetchImpl`** 的用例，桩打在全局 `fetch` 上 —— 那才是产线真正走的那一跳。
 *
 * ## 期望值的来源（本批的规矩：只认这两类）
 *
 * ① **它自己代码里写的** —— 每条用例的文件头都贴了据以断言的那一行；
 * ② **后端真路由表的真值** —— `tests/contract/test_frontend_backend_routes.py` 的
 *    `_EXPECTED_CLAIMS:722` `("GET", "/api/assets")` / `:724`
 *    `("PATCH", "/api/assets/tags/mutations/batch")`。那条绳子已把前端这两条声明
 *    **逐条落在真 `create_app()` 路由表上**（后端侧对位 `assets.py` 的 `GET_ALL_ASSETS_PATH`／`get_all_assets`、
 *    `asset_tags.py`（模块 docstring「路由表」段）＋`update_asset_tags_batch_route`），所以"这两条路径对得上"是**绳子给的**，不是本文档说的。
 *
 * ❌ 手算的期望值不算证据；❌ 从"我觉得应该这样"反推更不算。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ASSETS_API_PATH,
  ASSET_TAG_MUTATIONS_BATCH_PATH,
  AssetIndexClient,
  AssetIndexError,
} from "./assetIndex";
import { CANVAS_API_PATH } from "../canvas/constants";

/** 产线那一条网关基址：`App.tsx:23` 缺省走 `constants.ts:52` 的 vite 代理前缀。 */
const BASE_URL = "/canvas-api";

interface RecordedRequest {
  url: string;
  method: string;
  headers: unknown;
  /** 记录的是**线上真正过去的那串**（`JSON.stringify` 之后的），不是对象。 */
  body: string | undefined;
}

interface Reply {
  status?: number;
  json?: unknown;
  /** 让响应体**不是**合法 JSON（含空 body）。 */
  rawBody?: string;
  /** 让 `fetch` 直接抛（网络层失败那一格）；`unknown` 是为了能抛非 Error。 */
  networkError?: unknown;
}

function makeClient(reply: Reply | Reply[]) {
  const recorded: RecordedRequest[] = [];
  const replies = Array.isArray(reply) ? [...reply] : [reply];
  let index = 0;

  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    // 应答耗尽就重复最后一条：多调一次不至于把用例炸在夹具上。
    const next = replies[Math.min(index, replies.length - 1)];
    index += 1;
    if ("networkError" in next) throw next.networkError;

    recorded.push({
      url: String(input),
      method: init?.method ?? "GET",
      headers: init?.headers,
      body: init?.body === undefined ? undefined : String(init.body),
    });

    // 用真 `Response`（与 `createTextNodeApi.test.ts:15-20` 同体例）——
    // `.json()` 抛不抛是它自己的行为，不由夹具替它决定。
    const text = "rawBody" in next ? String(next.rawBody) : JSON.stringify(next.json ?? {});
    return new Response(text, {
      status: next.status ?? 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  return { client: new AssetIndexClient({ baseUrl: BASE_URL, fetchImpl }), recorded };
}

/** 抓抛出来的那个错误本体（`expect(...).rejects` 拿不到实例）。 */
async function failureOf(run: () => Promise<unknown>): Promise<AssetIndexError> {
  const thrown = await run().catch((error: unknown) => error);
  expect(thrown).toBeInstanceOf(AssetIndexError);
  return thrown as AssetIndexError;
}

describe("构造", () => {
  it("`baseUrl` 缺失当场抛（**构造期**，一个请求都不发）—— `:201`", () => {
    expect(() => new AssetIndexClient({ baseUrl: "" })).toThrow(
      "AssetIndexClient: baseUrl is required",
    );
  });
});

describe("三条请求的 URL 与方法（逐字，且**不带查询串**）", () => {
  it("`getAssets` → `GET {baseUrl}/api/assets` —— `:34` + `:207` + `:259`", async () => {
    const { client, recorded } = makeClient({ json: { assets: [] } });
    await client.getAssets();

    expect(recorded).toHaveLength(1);
    // 逐字：就是 `ASSETS_API_PATH` 拼在 baseUrl 后面。**没有 `?include=metadata`**——
    // 那个变体 `:12-15` 自陈只有 mcp-tools 读 `read_media_cache` 用。
    expect(ASSETS_API_PATH).toBe("/api/assets");
    expect(recorded[0].url).toBe(`${BASE_URL}/api/assets`);
    expect(recorded[0].url).not.toContain("?");
    expect(recorded[0].method).toBe("GET");
  });

  it("`getCanvasAssetIds` → `GET {baseUrl}/api/canvas` —— `:217` + `constants.ts:17`", async () => {
    const { client, recorded } = makeClient({ json: { nodes: [] } });
    await client.getCanvasAssetIds();

    expect(CANVAS_API_PATH).toBe("/api/canvas");
    expect(recorded[0].url).toBe(`${BASE_URL}/api/canvas`);
    expect(recorded[0].method).toBe("GET");
  });

  it("`mutateAssetTags` → `PATCH {baseUrl}/api/assets/tags/mutations/batch` —— `:157` + `:232`", async () => {
    const { client, recorded } = makeClient({ json: { ok: true, updatedAssets: [] } });
    await client.mutateAssetTags({ assetIds: ["a1"], tagId: "color:red", operation: "assign" });

    expect(ASSET_TAG_MUTATIONS_BATCH_PATH).toBe("/api/assets/tags/mutations/batch");
    expect(recorded[0].url).toBe(`${BASE_URL}/api/assets/tags/mutations/batch`);
    // PATCH 不是 POST（后端就是 `@router.patch`）。
    expect(recorded[0].method).toBe("PATCH");
  });

  it("两条 GET **不带 body、不带 Content-Type** —— `:252-256` 只在 `payload !== undefined` 时挂键", async () => {
    const { client, recorded } = makeClient([{ json: { assets: [] } }, { json: { nodes: [] } }]);
    await client.getAssets();
    await client.getCanvasAssetIds();

    expect(recorded).toHaveLength(2);
    for (const request of recorded) {
      expect(request.body).toBeUndefined();
      expect(request.headers).toBeUndefined();
    }
  });
});

describe("body 形状（写路由有一条，两侧各一）", () => {
  it("★ 恰好 `{assetIds, tagId, operation}` 三个键 —— 客户端 `:235-239` + 后端白名单 `_MUTATE_ASSET_TAGS_WHITELIST`", async () => {
    const { client, recorded } = makeClient({ json: { ok: true, updatedAssets: [] } });
    await client.mutateAssetTags({
      assetIds: ["a1", "a2"],
      tagId: "keyword:甲",
      operation: "remove",
    });

    // 后端 `_MUTATE_ASSET_TAGS_WHITELIST = frozenset({"assetIds", "tagId", "operation"})`
    // 之外**多给一个键就回 400 `property X should not exist`**（`_first_unknown_key`（未知键拒绝）），
    // 所以这条断言的两侧都有人管：这边守住不发，那边守住拒收。
    const body = JSON.parse(String(recorded[0].body)) as Record<string, unknown>;
    expect(Object.keys(body).sort()).toEqual(["assetIds", "operation", "tagId"]);
    expect(body).toEqual({ assetIds: ["a1", "a2"], tagId: "keyword:甲", operation: "remove" });
    expect(recorded[0].headers).toEqual({ "Content-Type": "application/json" });
  });

  it("出网体在 `mutateAssetTags` **返回之前**就序列化完了：调用方随后改数组不影响已发的请求 —— `:236`", async () => {
    // ⚠️ **这一条对「`:236` 那个 `[...request.assetIds]` copy 在不在」是无牙的**
    // —— 不是推断，是实测：把 `assetIds: [...request.assetIds]` 改成
    // `assetIds: request.assetIds`（**去掉 copy**）跑本文件，**24 条全绿**
    // （**那 24 条是当时的条数**；本文件此后到 2026-09-24 已是 31 条，
    // 结论不受影响——它说的是"去掉 copy 一条都不红"，不是"恰好 24 这个数"）。
    // 原因：`JSON.stringify` 与那个对象字面量**在同一段同步代码里**（`:252-256` 在
    // `requestJson` 的第一个 `await` 之前），调用方拿到 promise 时串早就拼好了，
    // 于是"copy 与不 copy"在这一跳上**不可观测**。
    // 留着它守的是**另一格**：序列化时点若被挪到某个 `await` 之后，这条就红。
    const { client, recorded } = makeClient({ json: { ok: true, updatedAssets: [] } });
    const assetIds = ["a1"];
    const pending = client.mutateAssetTags({ assetIds, tagId: "color:red", operation: "assign" });
    assetIds.push("a2");
    await pending;

    expect(JSON.parse(String(recorded[0].body)).assetIds).toEqual(["a1"]);
  });
});

describe("信封解析：拿它给的那一层，形状不对就抛", () => {
  it("`getAssets` 返回 `{assets}` 那一层的**原样数组**（不读的键透传）—— `:207-213`；后端 `assets.py` 的 `get_all_assets`", async () => {
    const entries = [
      { id: "a1", path: "img/a1.png", name: "图一", tagIds: ["color:red"], status: "active" },
      { id: "a2", path: "img/a2.png" },
    ];
    const { client } = makeClient({ json: { assets: entries } });
    expect(await client.getAssets()).toEqual(entries);
  });

  it("`{assets: []}` → 返回 `[]`（**真空表**；与「形状不对」分得开）—— `:210` 只判 `Array.isArray`", async () => {
    const { client } = makeClient({ json: { assets: [] } });
    expect(await client.getAssets()).toEqual([]);
  });

  it("★ 无 `assets` 键 / 不是数组 → 抛 `AssetIndexError`，status **200**、文案逐字 —— `:210-212`", async () => {
    for (const json of [{}, { assets: null }, { assets: {} }, { assets: "nope" }]) {
      const { client } = makeClient({ json });
      const error = await failureOf(() => client.getAssets());
      // 注意 status 是 **200**：形状破裂发生在 2xx 之后，`response.ok` 已经过了。
      expect(error.status).toBe(200);
      expect(error.message).toBe("assets response has no assets array");
    }
  });

  it("`getCanvasAssetIds` 取 `{nodes}` → 集合（节点层与 `data.assetId` 副本都收）—— `:216-222`", async () => {
    const { client } = makeClient({
      json: { version: 1, mode: "workflow", nodes: [{ assetId: "a1" }, { data: { assetId: "a2" } }], edges: [] },
    });
    expect(await client.getCanvasAssetIds()).toEqual(new Set(["a1", "a2"]));
  });

  it("无 `nodes` 键 → 抛 status 200、文案逐字 —— `:218-220`", async () => {
    const { client } = makeClient({ json: { version: 1 } });
    const error = await failureOf(() => client.getCanvasAssetIds());
    expect(error.status).toBe(200);
    expect(error.message).toBe("canvas response has no nodes array");
  });

  it("★ `mutateAssetTags` 返回 `{updatedAssets}` —— **就是两个下游吃的那个形状** —— `:242-245`", async () => {
    // 后端出网体 `{ok: true, updatedAssets: [{id, tagIds}]}`（`asset_tags.py` 的模块 docstring「出网体」段），
    // `tagIds` 是**写完之后**那一份。
    const { client } = makeClient({
      json: { ok: true, updatedAssets: [{ id: "a1", tagIds: ["color:blue"] }] },
    });
    const updated = await client.mutateAssetTags({
      assetIds: ["a1"],
      tagId: "color:red",
      operation: "remove",
    });
    expect(updated).toEqual([{ id: "a1", tagIds: ["color:blue"] }]);
    // 信封那一层不往外漏：给 `store.mergeAssetTagIds` / `requestAssetTagSync` 的就是它。
    expect(updated).not.toHaveProperty("ok");
  });

  it("`{updatedAssets: []}` → `[]`（没有资产命中是合法真空表）", async () => {
    const { client } = makeClient({ json: { ok: true, updatedAssets: [] } });
    expect(
      await client.mutateAssetTags({ assetIds: ["a1"], tagId: "color:red", operation: "assign" }),
    ).toEqual([]);
  });

  it("无 `updatedAssets` 键 → 抛 status 200、文案逐字 —— `:242-244`", async () => {
    const { client } = makeClient({ json: { ok: true } });
    const error = await failureOf(() =>
      client.mutateAssetTags({ assetIds: ["a1"], tagId: "color:red", operation: "assign" }),
    );
    expect(error.status).toBe(200);
    expect(error.message).toBe("asset tag mutation response has no updatedAssets array");
  });
});

describe("错误分支", () => {
  it("★ 非 2xx 读错误体：`{code, message}` 两格都进 `AssetIndexError` —— `:264-272`", async () => {
    // `!res.ok` 那一支连着读三次体（`extractErrorCode` 取
    // `body.code`、`extractErrorDetail` 取 `body.message`），抛出去的
    // `GatewayHttpError` 上带着 `code`。**这是本文件的判别格**：
    // 把 `readErrorBody` 那一句摘掉，这条立刻红（就是这个形状，`:274-290` 那条
    // 用例当时钉的正是"两格都没有"）。
    const { client } = makeClient({
      status: 400,
      json: { code: "INVALID_REQUEST", message: "property foo should not exist" },
    });
    const error = await failureOf(() =>
      client.mutateAssetTags({ assetIds: ["a1"], tagId: "color:red", operation: "assign" }),
    );
    expect(error.status).toBe(400);
    expect(error.code).toBe("INVALID_REQUEST");
    expect(error.message).toBe("property foo should not exist");
  });

  it("★ 非 2xx + 404：后端真码原样带出来（`ASSET_NOT_FOUND_CODE`）", async () => {
    const { client } = makeClient({
      status: 404,
      json: { code: "ASSET_NOT_FOUND", message: "asset not found" },
    });
    const error = await failureOf(() =>
      client.mutateAssetTags({ assetIds: ["a1"], tagId: "color:red", operation: "assign" }),
    );
    expect(error.status).toBe(404);
    expect(error.code).toBe("ASSET_NOT_FOUND");
    expect(error.message).toBe("asset not found");
  });

  it("非 2xx 但体是不认识的形状（非对象 / 数组 / 字段不是非空字符串）→ 两格落空、回状态码那句 —— `:264-272`", async () => {
    // 与 `extractErrorMetadata` 那道形状闸同一条尺子：认不出来
    // 就当没有，**不编一个 code**。
    for (const json of [{ code: 5, message: 7 }, { code: "", message: "" }, ["nope"], "text"]) {
      const { client } = makeClient({ status: 500, json });
      const error = await failureOf(() => client.getAssets());
      expect(error.status).toBe(500);
      expect(error.code).toBeUndefined();
      expect(error.message).toBe("asset index request failed with status 500");
    }
  });

  it("非 2xx 且体里有 `code` 但**没有 `message`** → code 照带、message 落状态码那句 —— `:264-272`", async () => {
    const { client } = makeClient({ status: 403, json: { code: "FORBIDDEN" } });
    const error = await failureOf(() => client.getAssets());
    expect(error.status).toBe(403);
    expect(error.code).toBe("FORBIDDEN");
    expect(error.message).toBe("asset index request failed with status 403");
  });

  it("非 2xx 且 body **不是 JSON** → 仍报状态码那句，**不是** `not valid JSON`（`!ok` 在 `.json()` 之前就抛）—— `:264-272` 的顺序", async () => {
    const { client } = makeClient({ status: 502, rawBody: "<html>bad gateway</html>" });
    const error = await failureOf(() => client.getAssets());
    expect(error.status).toBe(502);
    expect(error.code).toBeUndefined();
    expect(error.message).toBe("asset index request failed with status 502");
  });

  it("2xx 但 body 不是 JSON → 报**契约破裂**，不是返回半个对象 —— `:267-271`", async () => {
    const { client } = makeClient({ status: 200, rawBody: "<html>oops</html>" });
    const error = await failureOf(() => client.getAssets());
    expect(error.status).toBe(200);
    expect(error.message).toBe("asset index response is not valid JSON (status 200)");
  });

  it("2xx 但 body **是空的** → 同一条契约破裂（空串不是合法 JSON）", async () => {
    const { client } = makeClient({ status: 200, rawBody: "" });
    const error = await failureOf(() => client.getAssets());
    expect(error.status).toBe(200);
    expect(error.message).toBe("asset index response is not valid JSON (status 200)");
  });

  it("`fetch` 直接抛（Error）→ status **0**，原始 message 带出来，不静默 —— `:258-263`", async () => {
    const { client } = makeClient({ networkError: new Error("ECONNREFUSED 127.0.0.1:8001") });
    const error = await failureOf(() => client.getAssets());
    expect(error.status).toBe(0);
    expect(error.message).toBe("asset index request failed: ECONNREFUSED 127.0.0.1:8001");
  });

  it("`fetch` 抛的**不是 Error** → 走 `String(error)` 那一支 —— `:261`", async () => {
    const { client } = makeClient({ networkError: "断了" });
    const error = await failureOf(() => client.getAssets());
    expect(error.status).toBe(0);
    expect(error.message).toBe("asset index request failed: 断了");
  });

  it("三条请求都过同一个网络跳：fetch 一抛，**三条都抛 status 0**", async () => {
    const { client } = makeClient({ networkError: new Error("down") });
    for (const run of [
      () => client.getAssets(),
      () => client.getCanvasAssetIds(),
      () => client.mutateAssetTags({ assetIds: ["a1"], tagId: "color:red", operation: "assign" }),
    ]) {
      expect((await failureOf(run)).status).toBe(0);
    }
  });
});

describe("产线那一跳：不注入 `fetchImpl` 就走全局 fetch —— `:203`", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("`CanvasToolDock.tsx:139` 只传 baseUrl ⇒ 桩得打在全局 `fetch` 上，且**构造之后**再打也生效", async () => {
    const calls: string[] = [];
    const client = new AssetIndexClient({ baseUrl: BASE_URL }); // 与产线同：不注入

    // `:203` 是 `(...args) => fetch(...args)` —— **调用期**才取 globalThis.fetch，
    // 不是构造期捕获的引用（与 `canvasTagsClient.ts:151` 同一条写法）。
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        calls.push(String(input));
        return new Response(JSON.stringify({ assets: [] }), { status: 200 });
      }),
    );

    expect(await client.getAssets()).toEqual([]);
    expect(calls).toEqual([`${BASE_URL}/api/assets`]);
  });
});
