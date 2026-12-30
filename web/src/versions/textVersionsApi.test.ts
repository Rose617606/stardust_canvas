/** 文本版本客户端（B10 · Q 族九条口）—— 路径/方法/体逐条钉死。
 *
 * 期望值出处＝`src/server/routers/text_versions.py` 与 `src/canvas/text_versions.py` 逐条实读：
 * - `GET /api/files/versions?path=|assetId=` → 200 `{versions, quota}`（py 路由 `:420`）
 * - `POST /api/files/versions` 体 `{assetId?,path?,title?,note?,noteSource?,nodeId?}` → **201**
 *   `{ok, version, deduped, prunedIds, quota}`（路由 `:446` 带 `status_code=201`）
 * - `POST /api/files/versions/summarize` → **201** `{title, note, wholeDocument}`（路由 `:484`）
 * - `GET /api/files/versions/{id}/content?offset=&limit=` → 200
 *   `{content, offset, length, totalBytes, eof, tier}`（服务 `:870`）
 * - `GET /api/files/versions/diff?from=&to=&offset=&limit=` → 200
 *   `{hunks, offset, total, truncated, coarse, addedLines, removedLines, tier}`（服务 `:941`）
 * - `POST /api/files/versions/{id}/restore` 体 `{autoSnapshotNote?,nodeId?}` → **201**
 *   `{ok, path, [autoSnapshot]}`（服务 `:1115`）
 * - `POST /api/files/versions/{id}/materialize` 无体 → **201** `{ok, assetId, path, name}`（服务 `:1163`）
 * - `PATCH /api/files/versions/{id}` 体 `{title?,note?,noteSource?,pinned?}` → 200 版本行（服务 `:807`）
 * - `DELETE /api/files/versions/{id}` → 200 `{ok:true}`（**查不到也 200**，路由 `:609`）
 */

import { describe, expect, it, vi } from "vitest";
import { TextVersionsApiError, createTextVersionsClient } from "./textVersionsApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function versionRow(overrides: Record<string, unknown> = {}) {
  return {
    id: "v-1",
    assetId: "a-1",
    seq: 1,
    title: "",
    note: "",
    noteSource: "manual",
    contentHash: "hash-1",
    contentBytes: 12,
    storedBytes: 10,
    codec: "zstd",
    storageKind: "full",
    objectState: "present",
    origin: "initial",
    pinned: false,
    createdAt: 1760000000000,
    ...overrides,
  };
}

describe("textVersionsApi：九条口逐条", () => {
  it("清单：GET /api/files/versions?path=（按 path 定位）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        versions: [versionRow()],
        quota: {
          documentStoredBytes: 10,
          workspaceStoredBytes: 10,
          workspaceQuotaExceeded: false,
          maxPerDocument: 50,
        },
      }),
    );
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.listVersions({ path: "a b.md" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/versions?path=a+b.md");
    expect(init.method).toBe("GET");
    expect(result.versions[0]?.origin).toBe("initial");
    expect(result.quota.maxPerDocument).toBe(50);
  });

  it("清单：assetId 与 path 都给时两条都发；都没给＝空查询串", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { versions: [], quota: {} }));
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    await client.listVersions({ assetId: "a-1", path: "d.md" });
    expect((fetchImpl.mock.calls[0] as unknown as [string])[0]).toBe(
      "http://gw/api/files/versions?assetId=a-1&path=d.md",
    );
    await client.listVersions({});
    expect((fetchImpl.mock.calls[1] as unknown as [string])[0]).toBe(
      "http://gw/api/files/versions?",
    );
  });

  it("保存版本：POST /api/files/versions，体只带给了的键（含 noteSource/nodeId）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, {
        ok: true,
        version: versionRow(),
        deduped: false,
        prunedIds: [],
        quota: {},
      }),
    );
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const saved = await client.saveVersion({
      path: "d.md",
      title: "初稿",
      noteSource: "manual",
      nodeId: "n-1",
    });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/versions");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      path: "d.md",
      title: "初稿",
      noteSource: "manual",
      nodeId: "n-1",
    });
    expect(saved.ok).toBe(true);
    expect(saved.deduped).toBe(false);
  });

  it("保存版本：一个键都没给＝空对象体（服务端 404 文档查不到）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { ok: true, version: versionRow() }));
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    await client.saveVersion({});
    const init = (fetchImpl.mock.calls[0] as unknown as [string, RequestInit])[1];
    expect(JSON.parse(String(init.body))).toEqual({});
  });

  it("补摘要：POST /api/files/versions/summarize ⇒ 201 {title, note, wholeDocument}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { title: "初始版本", note: "全文 12 字节", wholeDocument: true }),
    );
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const summary = await client.summarizeVersion({ path: "d.md", versionId: "v-1" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/versions/summarize");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ path: "d.md", versionId: "v-1" });
    expect(summary.wholeDocument).toBe(true);
  });

  it("版本正文：GET {id}/content?offset=0&limit=262144（字节窗口两键都发）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        content: "# 标题",
        offset: 0,
        length: 8,
        totalBytes: 8,
        eof: true,
        tier: "S",
      }),
    );
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const page = await client.readVersionContent("v-1", { offset: 0, limit: 262144 });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/versions/v-1/content?offset=0&limit=262144");
    expect(init.method).toBe("GET");
    expect(page.eof).toBe(true);
  });

  it("版本正文：缺省 offset=0、不发 limit（服务端按 512KB 夹）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { content: "", eof: true }));
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    await client.readVersionContent("v-1");
    expect((fetchImpl.mock.calls[0] as unknown as [string])[0]).toBe(
      "http://gw/api/files/versions/v-1/content?offset=0",
    );
  });

  it("差异：GET /api/files/versions/diff?from=（缺 to＝对当前盘上）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        hunks: [],
        offset: 0,
        total: 0,
        truncated: false,
        coarse: false,
        addedLines: 0,
        removedLines: 0,
        tier: "S",
      }),
    );
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const diff = await client.diffVersion({ from: "v-1" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/versions/diff?from=v-1");
    expect(init.method).toBe("GET");
    expect(diff.total).toBe(0);
  });

  it("差异：to/offset/limit 给了才进查询串", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { hunks: [] }));
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    await client.diffVersion({ from: "v-1", to: "v-2", offset: 1, limit: 5 });
    expect((fetchImpl.mock.calls[0] as unknown as [string])[0]).toBe(
      "http://gw/api/files/versions/diff?from=v-1&to=v-2&offset=1&limit=5",
    );
  });

  it("恢复：POST {id}/restore，体＝{autoSnapshotNote}（nodeId 给了才带）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { ok: true, path: "d.md", autoSnapshot: versionRow({ id: "v-2" }) }),
    );
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const restored = await client.restoreVersion("v-1", { autoSnapshotNote: "恢复「初始版本」时自动保存" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/versions/v-1/restore");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ autoSnapshotNote: "恢复「初始版本」时自动保存" });
    expect(restored.autoSnapshot?.id).toBe("v-2");
  });

  it("物化：POST {id}/materialize 空对象体 ⇒ 201 {ok, assetId, path, name}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { ok: true, assetId: "a-9", path: "初稿.md", name: "初稿.md" }),
    );
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const created = await client.materializeVersion("v-1");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/versions/v-1/materialize");
    expect(init.method).toBe("POST");
    expect(created.assetId).toBe("a-9");
  });

  it("改名：PATCH {id}（体＝{title, note, noteSource}）⇒ 200 版本行", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, versionRow({ title: "初稿" })));
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const updated = await client.updateVersion("v-1", {
      title: "初稿",
      note: "改了什么",
      noteSource: "manual",
    });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/versions/v-1");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(String(init.body))).toEqual({
      title: "初稿",
      note: "改了什么",
      noteSource: "manual",
    });
    expect(updated.title).toBe("初稿");
  });

  it("删除：DELETE {id} ⇒ 200 {ok:true}（查不到也 200——静默跳过）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true }));
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.removeVersion("v-x");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/files/versions/v-x");
    expect(init.method).toBe("DELETE");
    expect(result).toEqual({ ok: true });
  });

  it("失败面：404 读 {code,message} ⇒ TextVersionsApiError（状态＋码＋原话）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(404, {
        code: "TEXT_VERSION_DOCUMENT_NOT_FOUND",
        message: "Document not found (assetId: -, path: d.md)",
      }),
    );
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.listVersions({ path: "d.md" }).catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(TextVersionsApiError);
    const apiError = failure as TextVersionsApiError;
    expect(apiError.status).toBe(404);
    expect(apiError.code).toBe("TEXT_VERSION_DOCUMENT_NOT_FOUND");
    expect(apiError.message).toContain("Document not found");
  });

  it("失败面：网络层直接抛 ⇒ status 0，不静默", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("boom");
    });
    const client = createTextVersionsClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.listVersions({ path: "d.md" }).catch((error: unknown) => error);
    expect((failure as TextVersionsApiError).status).toBe(0);
    expect((failure as TextVersionsApiError).message).toContain("boom");
  });
});
