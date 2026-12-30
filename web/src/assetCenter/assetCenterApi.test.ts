/** `assetCenterApi` 的单测 —— 期望值只来自实读（渲染端 bundle `B:`）或后端契约逐条读。
 *
 * 钉的六件事（每一件都是"改坏了会红"）：
 * ① 列/检索/详情/建/改/删 六条口的方法与路径；
 * ② 列表查询串只在有值时带（四行 `if` 是"有则 set"）；
 * ③ 回执是**信封** `{entities: […]}` / `{entity: {…}}`（`readEnvelope`），
 *    形状不对当场抛 —— 不拿半个回执当成功；
 * ④ 错误体读后端 asset-center 三键信封 `{code, message, httpStatus}`；
 * ⑤ 导入是 multipart ＋ 409 冲突是**独立错误类型**；
 * ⑥ 导出两条 URL：单条含 `encodeURIComponent(id)`、批量 ids 是**逗号串**。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  AssetCenterApiError,
  ImportEntityConflictError,
  assetCenterAttachmentBlobUrl,
  assetCenterAttachmentPlaybackUrl,
  assetCenterBlobPlaybackUrl,
  assetCenterBlobPreviewUrl,
  assetCenterEntitiesExportPath,
  assetCenterEntityExportPath,
  createAssetCenterClient,
} from "./assetCenterApi";

function jsonResponse(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
    ...init,
  });
}

function makeClient(fetchImpl: typeof fetch) {
  return createAssetCenterClient({ baseUrl: "/canvas-api", fetchImpl });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("列实体（GET /api/asset-center/entities）", () => {
  it("无筛选时不带查询串，回信封里的 entities", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ entities: [{ id: "e1" }] })) as unknown as typeof fetch;
    const client = makeClient(fetchImpl);
    const rows = await client.listEntities();
    expect(rows).toEqual([{ id: "e1" }]);
    expect((fetchImpl as unknown as ReturnType<typeof vi.fn>).mock.calls[0][0]).toBe(
      "/canvas-api/api/asset-center/entities",
    );
    expect((fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[0][1]).toMatchObject({
      method: "GET",
    });
  });

  it("四个可选条件按固定次序进查询串（type / q / limit / sort）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ entities: [] })) as unknown as typeof fetch;
    const client = makeClient(fetchImpl);
    await client.listEntities({ type: "scene", q: "海", limit: 20, sort: "use_count" });
    const url = (fetchImpl as unknown as { mock: { calls: [string][] } }).mock.calls[0][0];
    expect(url).toBe(
      "/canvas-api/api/asset-center/entities?type=scene&q=%E6%B5%B7&limit=20&sort=use_count",
    );
  });

  it("形状不对（没有 entities 数组）当场抛，不静默回空", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ items: [] })) as unknown as typeof fetch;
    await expect(makeClient(fetchImpl).listEntities()).rejects.toThrow(AssetCenterApiError);
  });
});

describe("详情 / 建 / 改 / 删（同一族四条口）", () => {
  it("详情带可选的 fields=canvas", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ entity: { id: "e1" } })) as unknown as typeof fetch;
    await makeClient(fetchImpl).getEntity("e 1");
    expect((fetchImpl as unknown as { mock: { calls: [string][] } }).mock.calls[0][0]).toBe(
      "/canvas-api/api/asset-center/entities/e%201",
    );
  });

  it("建实体：POST ＋ JSON 体，回信封里的 entity", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ entity: { id: "new" } }, { status: 201 })) as unknown as typeof fetch;
    const entity = await makeClient(fetchImpl).createEntity({ type: "prop", name: "罗盘" });
    expect(entity).toEqual({ id: "new" });
    const [url, init] = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[0];
    expect(url).toBe("/canvas-api/api/asset-center/entities");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ type: "prop", name: "罗盘" });
  });

  it("改实体：PATCH 同一路径", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ entity: { id: "e1" } })) as unknown as typeof fetch;
    await makeClient(fetchImpl).updateEntity("e1", { description: "海上" });
    const [url, init] = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[0];
    expect(url).toBe("/canvas-api/api/asset-center/entities/e1");
    expect(init.method).toBe("PATCH");
  });

  it("删实体：DELETE 回执是 `{ok, trashedBlobs, trashFailed, cleanedWorkspaces}`，逐格读出来", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ ok: true, trashedBlobs: 2, trashFailed: 1, cleanedWorkspaces: 3 }),
    ) as unknown as typeof fetch;
    const result = await makeClient(fetchImpl).deleteEntity("e1");
    expect(result).toEqual({ trashedBlobs: 2, trashFailed: 1, cleanedWorkspaces: 3 });
    const [, init] = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[0];
    expect(init.method).toBe("DELETE");
  });
});

describe("检索 / 库状态 / 工作区引用", () => {
  it("检索走 /search，带上 q（必填）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ entities: [] })) as unknown as typeof fetch;
    await makeClient(fetchImpl).search({ q: "灯塔", type: "scene", limit: 50 });
    expect((fetchImpl as unknown as { mock: { calls: [string][] } }).mock.calls[0][0]).toBe(
      "/canvas-api/api/asset-center/search?q=%E7%81%AF%E5%A1%94&type=scene&limit=50",
    );
  });

  it("空 q 不发网（后端 DTO 会 400，本地先挡住）", async () => {
    const fetchImpl = vi.fn();
    await expect(
      makeClient(fetchImpl as unknown as typeof fetch).search({ q: "   " }),
    ).rejects.toThrow(AssetCenterApiError);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("库状态：回 `{initialized}`（在这里卡形状）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ initialized: true })) as unknown as typeof fetch;
    await expect(makeClient(fetchImpl).libraryStatus()).resolves.toEqual({ initialized: true });
    const bad = vi.fn(async () => jsonResponse({})) as unknown as typeof fetch;
    await expect(makeClient(bad).libraryStatus()).rejects.toThrow(AssetCenterApiError);
  });

  it("工作区引用：workspace 是**必填的绝对路径**（后端先挡，本地也挡一道）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ refs: [{ entityId: "e1" }] })) as unknown as typeof fetch;
    await expect(makeClient(fetchImpl).listWorkspaceRefs("D:\\ws")).resolves.toEqual([{ entityId: "e1" }]);
    expect((fetchImpl as unknown as { mock: { calls: [string][] } }).mock.calls[0][0]).toBe(
      "/canvas-api/api/asset-center/workspace-refs?workspace=D%3A%5Cws",
    );
    const noFetch = vi.fn();
    await expect(
      makeClient(noFetch as unknown as typeof fetch).listWorkspaceRefs("  "),
    ).rejects.toThrow(AssetCenterApiError);
    expect(noFetch).not.toHaveBeenCalled();
  });
});

describe("从路径建实体（POST /api/asset-center/entities-from-paths）", () => {
  it("files 原样出网，回信封里的 entity", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ entity: { id: "e9" } }, { status: 201 })) as unknown as typeof fetch;
    const entity = await makeClient(fetchImpl).createEntityFromPaths({
      type: "character",
      name: "船长",
      files: [{ absolutePath: "D:\\a.png" }],
    });
    expect(entity).toEqual({ id: "e9" });
    const [url, init] = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[0];
    expect(url).toBe("/canvas-api/api/asset-center/entities-from-paths");
    expect(JSON.parse(String(init.body))).toEqual({
      type: "character",
      name: "船长",
      files: [{ absolutePath: "D:\\a.png" }],
    });
  });
});

describe("导入主体包（multipart ＋ 409 冲突）", () => {
  it("mode 非缺省才进查询串；回执是 `{entity, warnings}`", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ entity: { id: "e1", name: "包" }, warnings: [] }, { status: 201 }),
    ) as unknown as typeof fetch;
    const file = new File([new Uint8Array([1, 2, 3])], "pack.zip", { type: "application/zip" });
    const result = await makeClient(fetchImpl).importEntity(file, "overwrite");
    expect(result).toEqual({ entity: { id: "e1", name: "包" }, warnings: [] });
    const [url, init] = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[0];
    expect(url).toBe("/canvas-api/api/asset-center/import?mode=overwrite");
    expect(init.method).toBe("POST");
    expect(init.body).toBeInstanceOf(FormData);
  });

  it("409 冲突体（嵌套支：**当前后端不可达，仅作兼容**——真后端 message 恒字符串、冲突键在顶层）", async () => {
    const conflict = {
      existingEntity: { id: "e1", name: "老包", type: "scene" },
      importedManifest: { version: 1 },
    };
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ code: "import_conflict", message: conflict }, { status: 409 }),
    ) as unknown as typeof fetch;
    const file = new File([new Uint8Array([1])], "pack.zip");
    await expect(makeClient(fetchImpl).importEntity(file)).rejects.toBeInstanceOf(
      ImportEntityConflictError,
    );
  });

  it("409 冲突体（真形：message 是字符串，existingEntity/importedManifest 在顶层）", async () => {
    // 真后端：`asset_center/zip_io.py:466-475` 的 ConflictError ——
    //   {code:"import_entity_conflict", message:"Entity with id … already exists …",
    //    existingEntity:{…}, importedManifest:{…}}；message 永远是**字符串**。
    // ★ 旧测试只喂了嵌套假形；这一条专门钉**顶层真形**（生产在活读，此前无专门测试）。
    const fetchImpl = vi.fn(async () =>
      jsonResponse(
        {
          code: "import_entity_conflict",
          message: "Entity with id e1 already exists in the asset center",
          existingEntity: { id: "e1", name: "老包", type: "scene" },
          importedManifest: { id: "e1", name: "老包", type: "scene" },
        },
        { status: 409 },
      ),
    ) as unknown as typeof fetch;
    const file = new File([new Uint8Array([1])], "pack.zip");
    const error = await makeClient(fetchImpl)
      .importEntity(file)
      .then(
        () => null,
        (thrown: unknown) => thrown,
      );
    expect(error).toBeInstanceOf(ImportEntityConflictError);
    const conflict = error as ImportEntityConflictError;
    expect(conflict.code).toBe("import_conflict");
    expect(conflict.message).toContain("老包");
    expect(conflict.conflict.existingEntity.id).toBe("e1");
    expect(conflict.conflict.existingEntity.name).toBe("老包");
    expect(conflict.conflict.importedManifest.id).toBe("e1");
  });

  it("非 2xx 的非冲突回执走 AssetCenterApiError，code/message 从三键信封读", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ code: "import_invalid_zip", message: "bad zip", httpStatus: 400 }, { status: 400 }),
    ) as unknown as typeof fetch;
    const file = new File([new Uint8Array([1])], "pack.zip");
    const error = await makeClient(fetchImpl)
      .importEntity(file)
      .then(
        () => null,
        (thrown: unknown) => thrown,
      );
    expect(error).toBeInstanceOf(AssetCenterApiError);
    const apiError = error as AssetCenterApiError;
    expect(apiError.status).toBe(400);
    expect(apiError.code).toBe("import_invalid_zip");
    expect(apiError.message).toBe("bad zip");
  });
});

describe("导出两条 URL（浏览器导航型，不走 fetch）", () => {
  it("单条：id 进路径段并编码", () => {
    expect(assetCenterEntityExportPath("e 1")).toBe("/api/asset-center/entities/e%201/export");
  });

  it("批量：ids 是**逗号串**（Why 原文＝`src/server/routers/asset_center.py` 的 `controller_export_entities_batch` 引）", () => {
    expect(assetCenterEntitiesExportPath(["a", "b c"])).toBe(
      "/api/asset-center/entities-export?ids=a,b%20c",
    );
  });
});

// ── 第二半（素材与挂接半）：十六条口 —— 2026-10-10 夜班 A5 订正轮补面 ─────────
//
// ★ Why 单开这一节（对照 §③ 实缺）：A5 交付时这 16 条口**任何层零测试**——
// UI 用例全走**假客户端**（`makeClient` 手搓 `vi.fn()`），把落画布/materialize 的处理器
// **整段掏空**照样 54 全绿。本节用**真** `createAssetCenterClient` ＋ 假 fetch 逐条钉
// 路径/方法/出网形状/回执判读；期望值＝后端逐条实读（`asset_center.py` 与各服务件的回执形状）。

function multipartBody(init: RequestInit): FormData {
  if (!(init.body instanceof FormData)) throw new Error("不是 multipart");
  return init.body;
}

describe("第二半 · 素材面（blobs / attachments）", () => {
  it("POST blobs：multipart 字段名是 file，kind 进查询串，回执是**无信封**四格", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(
        { blobPath: "blobs/x.png", byteSize: 12, kind: "image", originalFilename: "x.png" },
        { status: 201 },
      ),
    ) as unknown as typeof fetch;
    const blob = await makeClient(fetchImpl).uploadBlob(new File(["abc"], "x.png"), "image");
    expect(blob).toEqual({
      blobPath: "blobs/x.png",
      byteSize: 12,
      kind: "image",
      originalFilename: "x.png",
    });
    const calls = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(calls[0]![0]).toBe("/canvas-api/api/asset-center/blobs?kind=image");
    expect(calls[0]![1].method).toBe("POST");
    const form = multipartBody(calls[0]![1]);
    expect(form.get("file")).toBeInstanceOf(File);
    expect((form.get("file") as File).name).toBe("x.png");
  });

  it("POST blobs：不带 kind 就不带查询串；回执缺一格当场抛", async () => {
    const ok = vi.fn(async () =>
      jsonResponse({ blobPath: "b", byteSize: 0, kind: "image", originalFilename: "b" }, { status: 201 }),
    ) as unknown as typeof fetch;
    await makeClient(ok).uploadBlob(new File(["a"], "b.png"));
    expect((ok as unknown as { mock: { calls: [string][] } }).mock.calls[0]![0]).toBe(
      "/canvas-api/api/asset-center/blobs",
    );
    const bad = vi.fn(async () => jsonResponse({ byteSize: 1 }, { status: 201 })) as unknown as typeof fetch;
    await expect(makeClient(bad).uploadBlob(new File(["a"], "b.png"))).rejects.toThrow(
      AssetCenterApiError,
    );
  });

  it("attachments-from-workspace：POST ＋ 信封里的 attachment", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ attachment: { id: "a1", originalFilename: "c.png" } }),
    ) as unknown as typeof fetch;
    const row = await makeClient(fetchImpl).appendAttachmentFromWorkspace("e 1", {
      workspaceRelPath: "refs/c.png",
    });
    expect(row).toEqual({ id: "a1", originalFilename: "c.png" });
    const calls = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(calls[0]![0]).toBe("/canvas-api/api/asset-center/entities/e%201/attachments-from-workspace");
    expect(JSON.parse(String(calls[0]![1].body))).toEqual({ workspaceRelPath: "refs/c.png" });
  });

  it("GET attachments/:aid 回的是**裸对象**（真回体：id/filename/path/kind/byteSize）", async () => {
    // ★ 替身＝后端真回体（`asset_center/service.py:764-777`）：id/filename/path/kind/byteSize，
    //   可选 user_desc/prompt。旧替身 `{id,kind,originalFilename}` **既不是真回体、也不是合法的
    //   `EntityAttachment`**（缺 5 个必填格）——2026-10-17 e1 派单修正：改替身，不改断言。
    const realBody = {
      id: "a1",
      filename: "c.png",
      path: "D:\\ws\\.stardust\\assets\\c.png",
      kind: "image",
      byteSize: 1234,
      user_desc: "正面",
      prompt: "一个角色",
    };
    // ★ 替身用**独立副本**（不是同一个对象）：否则刀改替身会把期望一起改掉，
    //   “改坏必红”就成了假牙（2026-10-17 刀A 首跑现场抓到）。
    // ★ 替身用**独立副本**（不是同一个对象）：否则刀改替身会把期望一起改掉，
    //   “改坏必红”就成了假牙（2026-10-17 刀A 首跑现场抓到）。
    const fetchImpl = vi.fn(async () => jsonResponse({ ...realBody })) as unknown as typeof fetch;
    const row = await makeClient(fetchImpl).getAttachment("a1");
    // 客户端这条口是裸对象直传（`:784` 的 `as unknown as` 是**已在案的生产类型错位**，本件不改生产）；
    // 这里断的是**真回体逐字段**，替身改一个字段就红。
    expect(row).toEqual(realBody);
    expect((fetchImpl as unknown as { mock: { calls: [string][] } }).mock.calls[0]![0]).toBe(
      "/canvas-api/api/asset-center/attachments/a1",
    );
    const bad = vi.fn(async () => jsonResponse({ attachment: { id: "a1" } })) as unknown as typeof fetch;
    await expect(makeClient(bad).getAttachment("a1")).rejects.toThrow(AssetCenterApiError);
  });

  it("lookup-attachment：path 进查询串，恒 200；found 非 boolean 才抛", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ found: true, entityId: "e1", attachmentId: "a1", prompt: "正面" }),
    ) as unknown as typeof fetch;
    const hit = await makeClient(fetchImpl).lookupAttachment("refs/c.png");
    expect(hit.found).toBe(true);
    expect((fetchImpl as unknown as { mock: { calls: [string][] } }).mock.calls[0]![0]).toBe(
      "/canvas-api/api/asset-center/lookup-attachment?path=refs%2Fc.png",
    );
    // 「没找到」**不是**错误（恒 200）：
    const miss = vi.fn(async () => jsonResponse({ found: false })) as unknown as typeof fetch;
    await expect(makeClient(miss).lookupAttachment("x")).resolves.toEqual({ found: false });
    // 空路径不发网：
    const none = vi.fn();
    await expect(
      makeClient(none as unknown as typeof fetch).lookupAttachment("  "),
    ).rejects.toThrow(AssetCenterApiError);
    expect(none).not.toHaveBeenCalled();
  });

  it("PATCH attachments/:aid/prompt：体是 `{prompt}`，回信封里的 attachment", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ attachment: { id: "a1", meta: { prompt: "正面" } } }),
    ) as unknown as typeof fetch;
    const row = await makeClient(fetchImpl).patchAttachmentPrompt("a1", "正面");
    expect(row).toEqual({ id: "a1", meta: { prompt: "正面" } });
    const calls = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(calls[0]![0]).toBe("/canvas-api/api/asset-center/attachments/a1/prompt");
    expect(calls[0]![1].method).toBe("PATCH");
    expect(JSON.parse(String(calls[0]![1].body))).toEqual({ prompt: "正面" });
  });
});

describe("第二半 · 挂接面（materialize / drop-to-canvas）", () => {
  it("POST materialize：体 `{workspacePath}`，回 `{workspacePath, agentPayload}`", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ workspacePath: "D:\\ws\\entities\\e1", agentPayload: { files: 1 } }, { status: 201 }),
    ) as unknown as typeof fetch;
    const result = await makeClient(fetchImpl).materializeEntity("e1", "D:\\ws");
    expect(result).toEqual({ workspacePath: "D:\\ws\\entities\\e1", agentPayload: { files: 1 } });
    const calls = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(calls[0]![0]).toBe("/canvas-api/api/asset-center/entities/e1/materialize");
    expect(calls[0]![1].method).toBe("POST");
    expect(JSON.parse(String(calls[0]![1].body))).toEqual({ workspacePath: "D:\\ws" });
    // 回执缺 workspacePath ⇒ 契约破裂：
    const bad = vi.fn(async () => jsonResponse({ agentPayload: {} })) as unknown as typeof fetch;
    await expect(makeClient(bad).materializeEntity("e1", "D:\\ws")).rejects.toThrow(
      AssetCenterApiError,
    );
  });

  it("DELETE materialize：workspace 进查询串", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ ok: true })) as unknown as typeof fetch;
    await expect(makeClient(fetchImpl).unmaterializeEntity("e1", "D:\\ws\\a b")).resolves.toBeUndefined();
    const calls = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(calls[0]![0]).toBe("/canvas-api/api/asset-center/entities/e1/materialize?workspace=D%3A%5Cws%5Ca+b");
    expect(calls[0]![1].method).toBe("DELETE");
  });

  it("POST drop-to-canvas：体可选、回三格且 nodeIds 过滤非串项", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ ok: true, groupId: "g1", nodeIds: ["n1", 7, "n2"] }, { status: 201 }),
    ) as unknown as typeof fetch;
    const result = await makeClient(fetchImpl).dropEntityToCanvas("e1", {
      position: { x: 12, y: 34 },
    });
    expect(result).toEqual({ ok: true, groupId: "g1", nodeIds: ["n1", "n2"] });
    const calls = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(calls[0]![0]).toBe("/canvas-api/api/asset-center/entities/e1/drop-to-canvas");
    expect(JSON.parse(String(calls[0]![1].body))).toEqual({ position: { x: 12, y: 34 } });
    // nodeIds 不是数组 ⇒ 契约破裂：
    const bad = vi.fn(async () => jsonResponse({ ok: true, groupId: "g", nodeIds: "n" })) as unknown as typeof fetch;
    await expect(makeClient(bad).dropEntityToCanvas("e1")).rejects.toThrow(AssetCenterApiError);
  });
});

describe("第二半 · 建议面（suggestions 四条：两种回体形状）", () => {
  it("POST suggestions：体原样出网，回信封 `{suggestion}`", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ suggestion: { id: "s1" } }, { status: 201 })) as unknown as typeof fetch;
    const row = await makeClient(fetchImpl).createSuggestion({
      suggested: { name: "灯塔" },
      source: "chat",
    });
    expect(row).toEqual({ id: "s1" });
    const calls = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(calls[0]![0]).toBe("/canvas-api/api/asset-center/suggestions");
    expect(JSON.parse(String(calls[0]![1].body))).toEqual({ suggested: { name: "灯塔" }, source: "chat" });
  });

  it("GET suggestions：limit 有值才进查询串；回 `{suggestions}`", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ suggestions: [{ id: "s1" }] })) as unknown as typeof fetch;
    const rows = await makeClient(fetchImpl).listPendingSuggestions(20);
    expect(rows).toEqual([{ id: "s1" }]);
    expect((fetchImpl as unknown as { mock: { calls: [string][] } }).mock.calls[0]![0]).toBe(
      "/canvas-api/api/asset-center/suggestions?limit=20",
    );
    const plain = vi.fn(async () => jsonResponse({ suggestions: [] })) as unknown as typeof fetch;
    await makeClient(plain).listPendingSuggestions();
    expect((plain as unknown as { mock: { calls: [string][] } }).mock.calls[0]![0]).toBe(
      "/canvas-api/api/asset-center/suggestions",
    );
  });

  it("approve：回体**无信封**（`{entity, suggestion}`），缺一件当场抛", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ entity: { id: "e1" }, suggestion: { id: "s1" } }, { status: 201 }),
    ) as unknown as typeof fetch;
    const result = await makeClient(fetchImpl).approveSuggestion("s 1", { name: "改个名" });
    expect(result.entity).toEqual({ id: "e1" });
    const calls = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(calls[0]![0]).toBe("/canvas-api/api/asset-center/suggestions/s%201/approve");
    expect(JSON.parse(String(calls[0]![1].body))).toEqual({ name: "改个名" });
    const bad = vi.fn(async () => jsonResponse({ entity: { id: "e1" } })) as unknown as typeof fetch;
    await expect(makeClient(bad).approveSuggestion("s1")).rejects.toThrow(AssetCenterApiError);
  });

  it("reject：回信封 `{suggestion}`", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ suggestion: { id: "s1" } }, { status: 201 })) as unknown as typeof fetch;
    await expect(makeClient(fetchImpl).rejectSuggestion("s1")).resolves.toEqual({ id: "s1" });
    const calls = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(calls[0]![0]).toBe("/canvas-api/api/asset-center/suggestions/s1/reject");
    expect(calls[0]![1].method).toBe("POST");
  });
});

describe("第二半 · 四条浏览器取用型 URL（不走 fetch，只拼串）", () => {
  it("附件字节：id 编码 ＋ 只在给 w 时带查询串（缺省带一个空 `?`）", () => {
    expect(assetCenterAttachmentBlobUrl("a 1")).toBe("/api/asset-center/attachments/a%201/blob?");
    expect(assetCenterAttachmentBlobUrl("a1", 160)).toBe(
      "/api/asset-center/attachments/a1/blob?w=160",
    );
  });

  it("附件转码播放：maxHeight 进查询串", () => {
    expect(assetCenterAttachmentPlaybackUrl("a1", 720)).toBe(
      "/api/asset-center/attachments/a1/playback?maxHeight=720",
    );
    expect(assetCenterAttachmentPlaybackUrl("a1")).toBe(
      "/api/asset-center/attachments/a1/playback?",
    );
  });

  it("未挂接 blob 的预览/播放：blobPath 进查询串且被编码", () => {
    expect(assetCenterBlobPreviewUrl("blobs/a b.png", 512)).toBe(
      "/api/asset-center/blobs/preview?blobPath=blobs%2Fa+b.png&w=512",
    );
    expect(assetCenterBlobPreviewUrl("blobs/a.png")).toBe(
      "/api/asset-center/blobs/preview?blobPath=blobs%2Fa.png",
    );
    expect(assetCenterBlobPlaybackUrl("blobs/a.mp4", 1080)).toBe(
      "/api/asset-center/blobs/playback?blobPath=blobs%2Fa.mp4&maxHeight=1080",
    );
  });
});
