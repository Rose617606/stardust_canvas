/** 标签六条路由的消费端 —— 契约方是后端 `src/server/app.py`（行号见 canvasTagsClient.ts 文件头）。
 *
 * 夹具纪律：假 `fetch` 只**记录请求、发应答**，不装被测物——`CanvasTagsClient` 是真身，
 * 走的是它自己的建 body / 解析 / 抛错全路径。
 */

import { describe, expect, it } from "vitest";
import { CanvasTagError, CanvasTagsClient } from "./canvasTagsClient";

interface RecordedRequest {
  url: string;
  method: string;
  headers: Record<string, string>;
  body: unknown;
}

interface Reply {
  status?: number;
  json?: unknown;
  /** 让响应体不是 JSON（契约破裂那一格）。 */
  invalidJson?: boolean;
  /** 让 fetch 直接抛（网络层失败那一格）。 */
  networkError?: string;
}

function makeClient(reply: Reply | Reply[]) {
  const recorded: RecordedRequest[] = [];
  const replies = Array.isArray(reply) ? [...reply] : [reply];
  let index = 0;

  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const next = replies[Math.min(index, replies.length - 1)];
    index += 1;
    if (next.networkError) throw new Error(next.networkError);

    const headers = (init?.headers ?? {}) as Record<string, string>;
    recorded.push({
      url: String(input),
      method: init?.method ?? "GET",
      headers,
      body: init?.body === undefined ? undefined : JSON.parse(String(init.body)),
    });

    const status = next.status ?? 200;
    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => {
        if (next.invalidJson) throw new SyntaxError("Unexpected token < in JSON");
        return next.json ?? {};
      },
    } as unknown as Response;
  }) as typeof fetch;

  return { client: new CanvasTagsClient({ baseUrl: "/canvas-api", fetchImpl }), recorded };
}

describe("构造", () => {
  it("baseUrl 缺失当场抛（每个方法都会拼出坏 URL，早失败）", () => {
    expect(() => new CanvasTagsClient({ baseUrl: "" })).toThrow(/baseUrl is required/);
  });
});

describe("六条路由的路径与方法", () => {
  it("GET 名册走 `/api/canvas/tag-registry`，出网体取 `{registry}` 那一层", async () => {
    const { client, recorded } = makeClient({ json: { registry: { version: 2, revision: 4, orderMode: "default", tags: [] } } });
    const registry = await client.getTagRegistry();
    expect(recorded[0].url).toBe("/canvas-api/api/canvas/tag-registry");
    expect(recorded[0].method).toBe("GET");
    expect(recorded[0].body).toBeUndefined();
    // 控制器多包了一层（`src/server/app.py` 的 `get_tag_registry_route`），客户端拆掉它——拿到的就是名册本身。
    expect(registry.revision).toBe(4);
  });

  it("id 里的冒号按 `encodeURIComponent` 出网", async () => {
    const { client, recorded } = makeClient({ json: { tagId: "color:red", assetCount: 0, nodeCount: 0 } });
    await client.getTagImpact("color:red");
    expect(recorded[0].url).toBe("/canvas-api/api/canvas/tags/color%3Ared/impact");
  });

  it("PUT 排序走 `/api/canvas/tags/order`，出网体取 `{registry}`（这条**没有 `tag`**）", async () => {
    const { client, recorded } = makeClient({ json: { registry: { version: 2, revision: 5, orderMode: "custom", tags: [] } } });
    const registry = await client.reorderTags(["color:red", "keyword:x"], 4);
    expect(recorded[0].url).toBe("/canvas-api/api/canvas/tags/order");
    expect(recorded[0].method).toBe("PUT");
    expect(registry.orderMode).toBe("custom");
  });
});

describe("未知字段闸：body 只放该 DTO 声明过的键（`dto_whitelist.py` 的 `DTO_ALLOWED_FIELDS`）", () => {
  it("POST 建：恰好 `name` / `kind` / `revision` 三个键，`kind` 写死 `keyword`", async () => {
    const { client, recorded } = makeClient({ status: 201, json: { registry: {}, tag: {} } });
    await client.createTag({ name: "甲", revision: 3 });
    expect(recorded[0].method).toBe("POST");
    expect(Object.keys(recorded[0].body as object).sort()).toEqual(["kind", "name", "revision"]);
    expect(recorded[0].body).toEqual({ name: "甲", kind: "keyword", revision: 3 });
  });

  it("PATCH 只改名：body 里**没有 `color` 键**（给 `null` 会被 400，`src/server/app.py` 的 `_extract_update_tag_request`）", async () => {
    const { client, recorded } = makeClient({ json: { registry: {}, tag: {} } });
    await client.updateTag("keyword:甲", { revision: 6, name: "乙" });
    expect(recorded[0].method).toBe("PATCH");
    expect(recorded[0].body).toEqual({ revision: 6, name: "乙" });
    expect("color" in (recorded[0].body as object)).toBe(false);
  });

  it("PATCH 只改色：body 里**没有 `name` 键**", async () => {
    const { client, recorded } = makeClient({ json: { registry: {}, tag: {} } });
    await client.updateTag("color:red", { revision: 6, color: "#30D158" });
    expect(recorded[0].body).toEqual({ revision: 6, color: "#30D158" });
    expect("name" in (recorded[0].body as object)).toBe(false);
  });

  it("PATCH 两个都不给：只剩 `revision`（那一格的 400 由服务层说，不是形状错误）", async () => {
    const { client, recorded } = makeClient({ status: 400, json: { code: "CANVAS_TAG_FIELDS_REQUIRED", message: "x" } });
    await expect(client.updateTag("keyword:甲", { revision: 6 })).rejects.toBeInstanceOf(CanvasTagError);
    expect(recorded[0].body).toEqual({ revision: 6 });
  });

  it("PUT 排序：恰好 `tagIds` / `revision`", async () => {
    const { client, recorded } = makeClient({ json: { registry: {} } });
    await client.reorderTags(["a", "b"], 2);
    expect(Object.keys(recorded[0].body as object).sort()).toEqual(["revision", "tagIds"]);
  });

  it("DELETE：body 只有 `revision`，**id 在路径上不在 body 里**（`src/server/app.py` 的 `_extract_delete_tag_request`）", async () => {
    const { client, recorded } = makeClient({ json: { ok: true, tagId: "keyword:甲", assetCount: 0, nodeCount: 0, registry: {}, updatedAssets: [] } });
    await client.deleteTag("keyword:甲", 8);
    expect(recorded[0].method).toBe("DELETE");
    expect(recorded[0].body).toEqual({ revision: 8 });
    expect(recorded[0].url).toBe("/canvas-api/api/canvas/tags/keyword%3A%E7%94%B2");
  });
});

describe("错误体：两条结构化 409 的第三个字段不能丢", () => {
  it("CAS 撞车带 `revision`（服务端此刻的版本，客户端靠它重试）", async () => {
    const { client } = makeClient({
      status: 409,
      json: { code: "CANVAS_TAG_REVISION_CONFLICT", message: "Canvas tag registry revision mismatch", revision: 9 },
    });
    const error = await client.createTag({ name: "甲", revision: 3 }).catch((thrown) => thrown);
    expect(error).toBeInstanceOf(CanvasTagError);
    expect(error.status).toBe(409);
    expect(error.code).toBe("CANVAS_TAG_REVISION_CONFLICT");
    expect(error.revision).toBe(9);
    expect(error.tagId).toBeUndefined();
  });

  it("重名带 `tagId`（撞上的那一条是谁）", async () => {
    const { client } = makeClient({
      status: 409,
      json: { code: "CANVAS_TAG_DUPLICATE_NAME", message: "Canvas tag name already exists", tagId: "keyword:已有" },
    });
    const error = await client.createTag({ name: "甲", revision: 3 }).catch((thrown) => thrown);
    expect(error.tagId).toBe("keyword:已有");
    expect(error.revision).toBeUndefined();
  });

  it("400 带业务码（一一对应的那些码用来分支）", async () => {
    const { client } = makeClient({ status: 400, json: { code: "CANVAS_TAG_COLOR_NOT_DELETABLE", message: "Canvas color labels are fixed and cannot be deleted" } });
    const error = await client.deleteTag("color:red", 1).catch((thrown) => thrown);
    expect(error.status).toBe(400);
    expect(error.code).toBe("CANVAS_TAG_COLOR_NOT_DELETABLE");
  });
});

describe("两条兜底路径也走通", () => {
  it("2xx 但 body 不是 JSON → 报契约破裂，而不是返回半个对象", async () => {
    const { client } = makeClient({ status: 200, invalidJson: true });
    const error = await client.getTagRegistry().catch((thrown) => thrown);
    expect(error).toBeInstanceOf(CanvasTagError);
    expect(error.status).toBe(200);
    expect(error.message).toMatch(/not valid JSON/);
  });

  it("fetch 直接抛 → status 0，不静默吞掉", async () => {
    const { client } = makeClient({ networkError: "ECONNREFUSED" });
    const error = await client.getTagRegistry().catch((thrown) => thrown);
    expect(error.status).toBe(0);
    expect(error.message).toMatch(/ECONNREFUSED/);
  });

  it("错误体不是 JSON → 状态码照报，不掩盖", async () => {
    const { client } = makeClient({ status: 502, invalidJson: true });
    const error = await client.getTagRegistry().catch((thrown) => thrown);
    expect(error.status).toBe(502);
    expect(error.message).toMatch(/status 502/);
  });
});
