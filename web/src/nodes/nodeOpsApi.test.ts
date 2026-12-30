/** A 族「建节点面」七条口的消费端 —— 期望值**全部来自后端原句**（不是从我们的实现反推）。
 *
 * 后端坐标（`src/server/app.py` 内联路由，逐条实读）：
 * `nodes/delete` `:2642`（**201**）／`split-sub-images` `:2682`（**200**）／
 * `apply-edits` `:3029`（**201**，冲突也在体里）／`revert-edits` `:3072`（**201**，回全文）／
 * `table-node` `:3121`（**201**，`nodeId` 有无分建改两支）／`add-node` `:3203`（**201**）／
 * `file-node` `:3260`（**201**）。
 * `media-node` 不在此列——它由 A1 落在 `web/src/upload/canvasMediaNodeApi.ts`。
 *
 * ⚠️ 两条「状态码陷阱」写进用例：`split-sub-images` 是 **200**（那一行有
 * `@HttpCode(200)`），其余六条是 **201**（HTTP 服务框架按方法给的默认值）。
 *
 * ★ 2026-10-15 加一条失败面口径：**「连上了但回的东西不对」（2xx 非 JSON）与「压根没连上」
 * （fetch 拒绝）必须可区分**——前者带真 status/content-type、抛 `NodeOpsResponseParseError`；
 * 后者仍是 `status 0`。两条用例各钉一头 ＋ 一条把两者摆在一起对照。
 */

import { describe, expect, it, vi } from "vitest";
import {
  createNodeOpsClient,
  NodeOpsApiError,
  NodeOpsResponseParseError,
} from "./nodeOpsApi";

interface RecordedCall {
  url: string;
  init: RequestInit | undefined;
}

function makeFetchStub(reply: (url: string) => unknown = () => ({})) {
  const calls: RecordedCall[] = [];
  const fetchImpl = vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(reply(url)), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  });
  return { calls, fetchImpl };
}

function bodyOf(call: RecordedCall): unknown {
  return call.init?.body === undefined ? undefined : JSON.parse(String(call.init.body));
}

function makeClient(reply?: (url: string) => unknown) {
  const { calls, fetchImpl } = makeFetchStub(reply);
  const client = createNodeOpsClient({ baseUrl: "", fetchImpl: fetchImpl as unknown as typeof fetch });
  return { calls, client };
}

describe("建节点面七条口", () => {
  it("nodes/delete 打 POST /api/canvas/nodes/delete，体 {nodeIds}", async () => {
    const { calls, client } = makeClient(() => ({
      removedNodeIds: ["n1"],
      removedEdgeIds: ["e1"],
    }));
    await expect(client.deleteNodes(["n1"])).resolves.toEqual({
      removedNodeIds: ["n1"],
      removedEdgeIds: ["e1"],
    });
    expect(calls[0].url).toBe("/api/canvas/nodes/delete");
    expect(calls[0].init?.method).toBe("POST");
    expect(bodyOf(calls[0])).toEqual({ nodeIds: ["n1"] });
  });

  it("split-sub-images 打 POST /api/canvas/split-sub-images，体 {nodeId, imageIds}", async () => {
    const { calls, client } = makeClient(() => ({ splitNodeIds: ["a"], removed: 1 }));
    await expect(client.splitSubImages({ nodeId: "g1", imageIds: ["m1", "m2"] })).resolves.toEqual({
      splitNodeIds: ["a"],
      removed: 1,
    });
    expect(calls[0].url).toBe("/api/canvas/split-sub-images");
    expect(bodyOf(calls[0])).toEqual({ nodeId: "g1", imageIds: ["m1", "m2"] });
  });

  it("table-node 建那一支：体只带给了的键（八个全可选，传 {} 合法）", async () => {
    const { calls, client } = makeClient(() => ({
      nodeId: "t1",
      tablePath: ".stardust/tables/t1.htable",
      columnCount: 1,
      rowCount: 0,
      created: true,
    }));
    const created = await client.writeTableNode({});
    expect(created.created).toBe(true);
    expect(calls[0].url).toBe("/api/canvas/table-node");
    expect(bodyOf(calls[0])).toEqual({});

    await client.writeTableNode({ title: "预算", position: { x: 10, y: 20 }, rowHeight: "medium" });
    expect(bodyOf(calls[1])).toEqual({
      title: "预算",
      position: { x: 10, y: 20 },
      rowHeight: "medium",
    });
  });

  it("file-node 打 POST /api/canvas/file-node（viewMode 只在给值时进体）", async () => {
    const { calls, client } = makeClient(() => ({
      nodeId: "f1",
      assetId: "a1",
      fileType: "file",
      viewMode: "card",
      size: 12,
      reused: false,
    }));
    const result = await client.createFileNode({ assetPath: "docs/a.pdf" });
    expect(result.fileType).toBe("file");
    expect(bodyOf(calls[0])).toEqual({ assetPath: "docs/a.pdf" });
    await client.createFileNode({ assetPath: "docs/a.pdf", viewMode: "preview", width: 320 });
    expect(bodyOf(calls[1])).toEqual({
      assetPath: "docs/a.pdf",
      viewMode: "preview",
      width: 320,
    });
  });

  it("add-node 打 POST /api/canvas/add-node，体五个键按需（按 assetId 不是路径）", async () => {
    const { calls, client } = makeClient(() => ({ ok: true, nodeId: "n9" }));
    await expect(
      client.addNode({ assetId: "asset-1", position: { x: 1, y: 2 }, targetNodeId: "t" }),
    ).resolves.toEqual({ ok: true, nodeId: "n9" });
    expect(calls[0].url).toBe("/api/canvas/add-node");
    expect(bodyOf(calls[0])).toEqual({
      assetId: "asset-1",
      position: { x: 1, y: 2 },
      targetNodeId: "t",
    });
  });

  it("apply-edits 打 POST /api/canvas/text-node/apply-edits（**冲突也是 2xx**，体里 status）", async () => {
    const { calls, client } = makeClient(() => ({
      nodeId: "n1",
      status: "conflict",
      contentHash: "h2",
    }));
    const result = await client.applyEdits({
      nodeId: "n1",
      expectedContentHash: "h1",
      edits: [{ annotationId: "a1", exact: "原文", replacement: "新文" }],
    });
    expect(result.status).toBe("conflict");
    expect(calls[0].url).toBe("/api/canvas/text-node/apply-edits");
    // 条目形状逐字引述后端 `AnchoredDocumentTextEditFields`（`src/server/dto_whitelist_models.py`）：
    // `annotationId`/`exact`/`replacement` 必填，其余可选——**不是** `{id, anchor, text}` 那一套。
    expect(bodyOf(calls[0])).toEqual({
      nodeId: "n1",
      expectedContentHash: "h1",
      edits: [{ annotationId: "a1", exact: "原文", replacement: "新文" }],
    });
  });

  it("revert-edits 打 POST /api/canvas/text-node/revert-edits，回**全文** content", async () => {
    const { calls, client } = makeClient(() => ({
      nodeId: "n1",
      status: "applied",
      contentHash: "h3",
      content: "全文在这里",
      results: [{ annotationId: "a1", status: "applied" }],
    }));
    const result = await client.revertEdits({
      nodeId: "n1",
      edits: [{ annotationId: "a1", exact: "原文", replacement: "新文" }],
    });
    expect(result.content).toBe("全文在这里");
    expect(calls[0].url).toBe("/api/canvas/text-node/revert-edits");
    expect(bodyOf(calls[0])).toEqual({
      nodeId: "n1",
      edits: [{ annotationId: "a1", exact: "原文", replacement: "新文" }],
    });
  });
});

describe("失败面", () => {
  it("非 2xx 抛 NodeOpsApiError（带状态码与后端 code）", async () => {
    const fetchImpl = vi.fn(
      async () =>
        new Response(JSON.stringify({ code: "ASSET_NOT_FOUND", message: "Asset not found" }), {
          status: 404,
          headers: { "content-type": "application/json" },
        }),
    );
    const client = createNodeOpsClient({ baseUrl: "", fetchImpl: fetchImpl as unknown as typeof fetch });
    await expect(client.addNode({ assetId: "x" })).rejects.toMatchObject({
      name: "NodeOpsApiError",
      status: 404,
      code: "ASSET_NOT_FOUND",
    });
  });

  it("deleteNodes 空表**不发网**（后端 DTO ArrayMinSize(1) ⇒ 空表必 400；先挡下）", async () => {
    const { calls, client } = makeClient(() => ({ removedNodeIds: [], removedEdgeIds: [] }));
    await expect(client.deleteNodes([])).rejects.toBeInstanceOf(NodeOpsApiError);
    expect(calls).toEqual([]);
  });

  it("★ 200 但体不是 JSON ⇒ NodeOpsResponseParseError（真 status/content-type 都在）——不是「没连上」", async () => {
    const fetchImpl = vi.fn(
      async () =>
        new Response("<!doctype html><html><body>not json</body></html>", {
          status: 200,
          headers: { "content-type": "text/html" },
        }),
    );
    const client = createNodeOpsClient({ baseUrl: "", fetchImpl: fetchImpl as unknown as typeof fetch });

    const error = await client.addNode({ assetId: "x" }).catch((thrown: unknown) => thrown);

    expect(error).toBeInstanceOf(NodeOpsResponseParseError);
    expect(error).toMatchObject({ status: 200, contentType: "text/html" });
    // 排障要的两样：消息里一眼看出是"回的东西不对"，体开头留证（html 指纹）。
    expect((error as Error).message).toContain("连上了、回的东西不对");
    expect((error as NodeOpsResponseParseError).bodySnippet).toContain("<!doctype html>");
    // 这一支**不许**占用"没连上"的哨兵值。
    expect((error as NodeOpsApiError).status).not.toBe(0);
  });

  it("★ 真·网络失败（fetch 直接拒绝）⇒ 仍是 status 0 的 NodeOpsApiError", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const client = createNodeOpsClient({ baseUrl: "", fetchImpl: fetchImpl as unknown as typeof fetch });

    const error = await client.addNode({ assetId: "x" }).catch((thrown: unknown) => thrown);

    expect(error).toBeInstanceOf(NodeOpsApiError);
    expect((error as NodeOpsApiError).status).toBe(0);
  });

  it("★ 两类**可区分**：200 非 JSON（回的东西不对） vs fetch 拒绝（没连上）", async () => {
    const badBodyClient = createNodeOpsClient({
      baseUrl: "",
      fetchImpl: (async () =>
        new Response("<!doctype html>", {
          status: 200,
          headers: { "content-type": "text/html" },
        })) as unknown as typeof fetch,
    });
    const offlineClient = createNodeOpsClient({
      baseUrl: "",
      fetchImpl: (async () => {
        throw new TypeError("Failed to fetch");
      }) as unknown as typeof fetch,
    });

    const badBody = await badBodyClient.addNode({ assetId: "x" }).catch((thrown: unknown) => thrown);
    const offline = await offlineClient.addNode({ assetId: "x" }).catch((thrown: unknown) => thrown);

    expect(badBody).toBeInstanceOf(NodeOpsResponseParseError);
    expect(offline).not.toBeInstanceOf(NodeOpsResponseParseError);
    expect((badBody as NodeOpsApiError).status).toBe(200);
    expect((offline as NodeOpsApiError).status).toBe(0);
  });
});

describe("占位卡清理（P0「占位卡失败/排队动作」，2026-10-27）", () => {
  it("★ POST /api/canvas/placeholder/cleanup，体 {placeholderId}；204 无体 ⇒ resolves undefined", async () => {
    const fetchImpl = vi.fn(async () => new Response(null, { status: 204 }));
    const client = createNodeOpsClient({
      baseUrl: "",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.cleanupPlaceholder("ph-1")).resolves.toBeUndefined();

    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/canvas/placeholder/cleanup");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ placeholderId: "ph-1" });
  });

  it("★ 空 id 在客户端挡下（后端 `@IsNotEmpty()` 必 400——不发网换一个 400）", async () => {
    const fetchImpl = vi.fn();
    const client = createNodeOpsClient({
      baseUrl: "",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const error = await client.cleanupPlaceholder("  ").catch((thrown: unknown) => thrown);

    expect(error).toBeInstanceOf(NodeOpsApiError);
    expect((error as NodeOpsApiError).status).toBe(0);
    expect((error as NodeOpsApiError).message).toContain("placeholderId must not be empty");
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("★ 失败 ⇒ 后端 {code, message} 原话上抛（不静默）", async () => {
    const fetchImpl = vi.fn(
      async () =>
        new Response(
          JSON.stringify({ code: "PLACEHOLDER_CLEANUP_FAILED", message: "清理被拒：画布正忙" }),
          { status: 500, headers: { "content-type": "application/json" } },
        ),
    );
    const client = createNodeOpsClient({
      baseUrl: "",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const error = await client.cleanupPlaceholder("ph-1").catch((thrown: unknown) => thrown);

    expect(error).toBeInstanceOf(NodeOpsApiError);
    expect((error as NodeOpsApiError).status).toBe(500);
    expect((error as NodeOpsApiError).code).toBe("PLACEHOLDER_CLEANUP_FAILED");
    expect((error as NodeOpsApiError).message).toBe("清理被拒：画布正忙");
  });
});
