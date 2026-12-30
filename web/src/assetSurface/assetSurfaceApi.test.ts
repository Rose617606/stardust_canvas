/** G 资产面客户端（B13）—— 路径/方法/体/回体逐条钉死。
 *
 * 期望值出处＝`src/server/routers/` 五件逐条实读：
 * - `assets.py` `:163`（GET `/api/assets`，200 `{assets}`）／`:200`（POST `/api/files/text-asset`，**201**）；
 * - `src/server/routers/asset_surface.py` 的 `get_assets_by_folder`（GET `/api/assets/{folder:path}`，200 **裸数组**）／`update_asset_metadata_route`（PATCH metadata，200）；
 * - `asset_tags.py` `:421`（PATCH 单条 tags，200）／`:449`（PATCH mutations/batch，200）／
 *   `:472`（merge-candidate，**201**）／`:511`（remove-missing，**201**）／`:537`（locate，**201**）；
 * - `asset_tags_batch.py` `:137`（PATCH `/api/assets/tags/batch`，200）；
 * - `assets_reconcile.py` `:102`（POST reconcile，**201**）。
 */

import { describe, expect, it, vi } from "vitest";
import { AssetSurfaceApiError, createAssetSurfaceClient } from "./assetSurfaceApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function clientWith(fetchImpl: ReturnType<typeof vi.fn>) {
  return createAssetSurfaceClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
}

function lastCall(fetchImpl: ReturnType<typeof vi.fn>): [string, RequestInit | undefined] {
  const call = fetchImpl.mock.calls[fetchImpl.mock.calls.length - 1];
  return call as unknown as [string, RequestInit | undefined];
}

describe("assetSurfaceApi：资产表（GET /api/assets 三种查询形态）", () => {
  it("不带查询＝全表；信封 `{assets}` 逐条回", async () => {
    const rows = [{ id: "a1", path: "media/a.png", type: "image", tagIds: ["color:red"] }];
    const fetchImpl = vi.fn(async () => jsonResponse(200, { assets: rows }));
    const client = clientWith(fetchImpl);
    const assets = await client.listAssets();
    const [url, init] = lastCall(fetchImpl);
    expect(url).toBe("http://gw/api/assets");
    expect(init?.method).toBe("GET");
    expect(assets).toEqual(rows);
  });

  it("带 `path` ⇒ `?path=<enc>`（单元素数组/空数组都是 200——不是 404）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { assets: [] }));
    await clientWith(fetchImpl).listAssets({ path: "media/a b.png" });
    expect(lastCall(fetchImpl)[0]).toBe("http://gw/api/assets?path=media%2Fa%20b.png");
  });

  it("带 `includeMetadata` ⇒ `&include=metadata`（`allAssetsWithMetadata` 同一变体）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { assets: [] }));
    await clientWith(fetchImpl).listAssets({ path: "a.png", includeMetadata: true });
    expect(lastCall(fetchImpl)[0]).toBe("http://gw/api/assets?path=a.png&include=metadata");
  });

  it("信封里没有 `assets` 数组 ⇒ 抛（「读不出来」与「一个资产都没有」要分得开）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true }));
    await expect(clientWith(fetchImpl).listAssets()).rejects.toThrow(AssetSurfaceApiError);
  });

  it("行清洗：不是对象的行丢掉（外部输入防御）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { assets: [{ id: "a", path: "p" }, 7, null, "x"] }));
    const assets = await clientWith(fetchImpl).listAssets();
    expect(assets).toHaveLength(1);
    expect(assets[0]?.id).toBe("a");
  });
});

describe("assetSurfaceApi：按目录列（GET /api/assets/{folder:path}）", () => {
  it("回体是**裸数组**（无信封——与列表那条是两个形状）；目录段 encodeURIComponent", async () => {
    const rows = [{ id: "b", path: "media/sub/b.png" }];
    const fetchImpl = vi.fn(async () => jsonResponse(200, rows));
    const assets = await clientWith(fetchImpl).listAssetsByFolder("media/sub");
    const [url, init] = lastCall(fetchImpl);
    expect(url).toBe("http://gw/api/assets/media%2Fsub");
    expect(init?.method).toBe("GET");
    expect(assets).toEqual(rows);
  });

  it("裸数组形状不对（回了信封）⇒ 抛", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { assets: [] }));
    await expect(clientWith(fetchImpl).listAssetsByFolder("media")).rejects.toThrow(
      AssetSurfaceApiError,
    );
  });
});

describe("assetSurfaceApi：新建文本资产（POST /api/files/text-asset，201）", () => {
  it("体只有一个键 `content`；回 `{ok, assetId, path}`", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { ok: true, assetId: "t1", path: "第一行.md" }),
    );
    const result = await clientWith(fetchImpl).createTextAsset("第一行\n正文");
    const [url, init] = lastCall(fetchImpl);
    expect(url).toBe("http://gw/api/files/text-asset");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ content: "第一行\n正文" });
    expect(result).toEqual({ ok: true, assetId: "t1", path: "第一行.md" });
  });
});

describe("assetSurfaceApi：元数据（PATCH /api/assets/{id}/metadata）", () => {
  it("体 `{patch}`；id 走 URL 且 encode；回 `{ok, metadata}`", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true, metadata: { description: "x" } }));
    const result = await clientWith(fetchImpl).updateAssetMetadata("id/1", { description: "x", model: null });
    const [url, init] = lastCall(fetchImpl);
    expect(url).toBe("http://gw/api/assets/id%2F1/metadata");
    expect(init?.method).toBe("PATCH");
    // null 值照发（服务端语义＝删键）——前端不替它删。
    expect(JSON.parse(String(init?.body))).toEqual({ patch: { description: "x", model: null } });
    expect(result.metadata).toEqual({ description: "x" });
  });
});

describe("assetSurfaceApi：标签（单条 PATCH /:id/tags 与批量 PATCH /tags/batch）", () => {
  it("单条：体 `{tagIds}`（空数组合法＝清空）；回 `{ok, tagIds}` 是写后那一份", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true, tagIds: [] }));
    const result = await clientWith(fetchImpl).updateAssetTags("a1", []);
    const [url, init] = lastCall(fetchImpl);
    expect(url).toBe("http://gw/api/assets/a1/tags");
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(String(init?.body))).toEqual({ tagIds: [] });
    expect(result.tagIds).toEqual([]);
  });

  it("批量覆写：体 `{assignments}`（键名＝assetId/tagIds）；回 `{ok, updatedAssets}`", async () => {
    const updated = [{ id: "a1", tagIds: ["color:red"] }];
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true, updatedAssets: updated }));
    const result = await clientWith(fetchImpl).updateAssetTagsBatch([
      { assetId: "a1", tagIds: ["color:red"] },
    ]);
    const [url, init] = lastCall(fetchImpl);
    expect(url).toBe("http://gw/api/assets/tags/batch");
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(String(init?.body))).toEqual({
      assignments: [{ assetId: "a1", tagIds: ["color:red"] }],
    });
    expect(result.updatedAssets).toEqual(updated);
  });

  it("批量回体缺 `updatedAssets` ⇒ 抛（不静默回空）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true }));
    await expect(
      clientWith(fetchImpl).updateAssetTagsBatch([{ assetId: "a1", tagIds: [] }]),
    ).rejects.toThrow(AssetSurfaceApiError);
  });
});

describe("assetSurfaceApi：缺件三件（merge / remove / locate，全 201）", () => {
  it("merge-candidate：体 `{candidateId}`", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { ok: true }));
    await clientWith(fetchImpl).mergeCandidate("a1", "c1");
    const [url, init] = lastCall(fetchImpl);
    expect(url).toBe("http://gw/api/assets/a1/merge-candidate");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ candidateId: "c1" });
  });

  it("remove-missing：**不发体**（后端一个 body 参数都不收，`asset_tags.py` 的 `remove_missing_route`）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { ok: true }));
    await clientWith(fetchImpl).removeMissing("a1");
    const [url, init] = lastCall(fetchImpl);
    expect(url).toBe("http://gw/api/assets/a1/remove-missing");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBeUndefined();
  });

  it("locate：体 `{newPath}`（绝对路径原样发）；400/500 两档都读错误体", async () => {
    const okFetch = vi.fn(async () => jsonResponse(201, { ok: true }));
    await clientWith(okFetch).locateMissing("a1", "D:\\ws\\media\\a.png");
    const [url, init] = lastCall(okFetch);
    expect(url).toBe("http://gw/api/assets/a1/locate");
    expect(JSON.parse(String(init?.body))).toEqual({ newPath: "D:\\ws\\media\\a.png" });

    const badFetch = vi.fn(async () =>
      jsonResponse(400, { code: "INVALID_REQUEST", message: "Missing asset not found: a1" }),
    );
    const error = await clientWith(badFetch)
      .locateMissing("a1", "nope")
      .catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(AssetSurfaceApiError);
    expect((error as AssetSurfaceApiError).status).toBe(400);
    expect((error as AssetSurfaceApiError).code).toBe("INVALID_REQUEST");
    expect((error as AssetSurfaceApiError).message).toBe("Missing asset not found: a1");
  });
});

describe("assetSurfaceApi：对账（POST /api/assets/reconcile，201）", () => {
  it("不发体；回体是那一轮结果对象原样（蛇形键 `marked_missing` 等）", async () => {
    const result = { status: "completed", walked: 3, marked_missing: 1, candidates_set: 0, duration_ms: 12 };
    const fetchImpl = vi.fn(async () => jsonResponse(201, result));
    const received = await clientWith(fetchImpl).triggerReconcile();
    const [url, init] = lastCall(fetchImpl);
    expect(url).toBe("http://gw/api/assets/reconcile");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBeUndefined();
    expect(received).toEqual(result);
  });

  it("skipped-locked 也是 201（锁没抢到不是错误）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { status: "skipped-locked", duration_ms: 0 }));
    await expect(clientWith(fetchImpl).triggerReconcile()).resolves.toEqual({
      status: "skipped-locked",
      duration_ms: 0,
    });
  });
});

describe("assetSurfaceApi：错误与网络层", () => {
  it("非 2xx ⇒ 读 `{code, message}` 两键信封", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(404, { code: "ASSET_NOT_FOUND", message: "Asset not found: a1" }));
    const error = await clientWith(fetchImpl)
      .updateAssetMetadata("a1", {})
      .catch((caught: unknown) => caught);
    expect((error as AssetSurfaceApiError).status).toBe(404);
    expect((error as AssetSurfaceApiError).code).toBe("ASSET_NOT_FOUND");
  });

  it("网络层直接抛 ⇒ `status: 0`，不静默", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("fetch failed");
    });
    const error = await clientWith(fetchImpl)
      .triggerReconcile()
      .catch((caught: unknown) => caught);
    expect((error as AssetSurfaceApiError).status).toBe(0);
    expect((error as AssetSurfaceApiError).message).toContain("fetch failed");
  });
});
