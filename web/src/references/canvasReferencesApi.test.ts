/** 引用客户端（O 族三支）——路径/方法/体逐条钉死。
 *
 * 期望值出处＝`src/server/routers/canvas_references.py` 逐条实读：
 * - `GET /api/canvas-references/search?q=` → 200，**裸数组**（不是信封），
 *   每项 `{id,name,source,entityType,references[]}`（`src/server/routers/canvas_references.py` 的 `search_references`；
 *   形状造自 `src/canvas/canvas_references.py` 的 `SubjectReferenceSource.search`）。
 * - `POST /api/canvas-references/resolve` → 200 **裸数组**，每项
 *   `{reference,status,name?,metadata?}`（`src/server/routers/canvas_references.py` 的 `resolve_references`）；`?include_metadata=true` 严格等值
 *   （`src/server/routers/canvas_references.py` 的 `INCLUDE_METADATA_TRUE`）。
 * - `GET /api/canvas-references/content?ref=&w=` → 原字节（`FileResponse`，`src/server/routers/canvas_references.py` 的 `reference_content`）。
 * - 错误信封：400 `{code:"INVALID_REQUEST"}`、404 `{code:"REFERENCE_UNAVAILABLE"}`、
 *   500 `{code:"INTERNAL_ERROR"}`（`src/server/routers/canvas_references.py` 的 `_error_response`）。
 */

import { describe, expect, it, vi } from "vitest";

import {
  CanvasReferencesApiError,
  canvasReferenceIdentity,
  createCanvasReferencesClient,
  type CanvasReference,
} from "./canvasReferencesApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const CANDIDATE = {
  id: "ent-1",
  name: "小明",
  source: "subject" as const,
  entityType: "character",
  references: [
    {
      source: "subject" as const,
      scope: "ent-1",
      id: "att-1",
      name: "face.png",
      subjectName: "小明",
      kind: "image" as const,
    },
  ],
};

describe("canvasReferencesApi：搜索", () => {
  it("GET search?q=，回候选数组", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, [CANDIDATE]));
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    const candidates = await client.searchReferences("小明");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/canvas-references/search?q=%E5%B0%8F%E6%98%8E");
    expect(init.method).toBe("GET");
    expect(candidates).toHaveLength(1);
    expect(candidates[0]?.references[0]?.kind).toBe("image");
  });

  it("超 256 码元的查询串在前端截断（后端也截，两处同一条上限）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, []));
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    await client.searchReferences("a".repeat(300));
    const [url] = fetchImpl.mock.calls[0] as unknown as [string];
    expect(url.endsWith(`q=${"a".repeat(256)}`)).toBe(true);
  });

  it("非数组回体 ⇒ 当场抛（mapCanvasReferenceCandidates 的守卫逐条同形）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { items: [] }));
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.searchReferences("x")).rejects.toThrow(CanvasReferencesApiError);
  });

  it("候选里 references 有一条不合法 ⇒ 抛 `引用身份不合法`", async () => {
    const bad = { ...CANDIDATE, references: [{ source: "subject", id: "", scope: "e", name: "n", kind: "image" }] };
    const fetchImpl = vi.fn(async () => jsonResponse(200, [bad]));
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.searchReferences("x")).rejects.toThrow(/引用身份不合法/);
  });
});

describe("canvasReferencesApi：resolve", () => {
  it("POST resolve：体＝引用数组本体（不是 {references:…}），含 include_metadata 时才带查询串", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, [{ reference: CANDIDATE.references[0], status: "available" }]),
    );
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    const rows = await client.resolveReferences([CANDIDATE.references[0]], {
      includeMetadata: true,
    });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/canvas-references/resolve?include_metadata=true");
    expect(init.method).toBe("POST");
    expect(init.headers).toMatchObject({ "Content-Type": "application/json" });
    const sent = JSON.parse(String(init.body)) as unknown[];
    expect(Array.isArray(sent)).toBe(true);
    expect(sent).toHaveLength(1);
    expect(rows[0]?.status).toBe("available");
  });

  it("不带 include_metadata ⇒ 尾随 `?`（既有微差，服务端按空查询串收）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, []));
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    await client.resolveReferences([]);
    expect((fetchImpl.mock.calls[0] as unknown as [string])[0]).toBe(
      "http://gw/api/canvas-references/resolve?",
    );
  });

  it("超过 100 条 ⇒ 本地就拒（`body.length > 100` 那一句）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, []));
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    const tooMany = Array.from({ length: 101 }, () => CANDIDATE.references[0]);
    await expect(client.resolveReferences(tooMany)).rejects.toThrow(/引用清单不合法/);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("回体条数与请求条数不等 ⇒ 抛（`解析结果的条数和请求对不上`）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, []));
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    await expect(
      client.resolveReferences([CANDIDATE.references[0]]),
    ).rejects.toThrow(/条数和请求对不上/);
  });

  it("404 ⇒ CanvasReferencesApiError 带 code REFERENCE_UNAVAILABLE", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(404, { code: "REFERENCE_UNAVAILABLE", message: "Reference unavailable: x" }),
    );
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.resolveReferences([])).rejects.toMatchObject({
      status: 404,
      code: "REFERENCE_UNAVAILABLE",
    });
  });
});

describe("canvasReferencesApi：content", () => {
  it("loadReferenceText：GET content?ref=，回文本", async () => {
    const fetchImpl = vi.fn(
      async () => new Response("正文", { status: 200, headers: { "content-type": "text/plain" } }),
    );
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    const text = await client.loadReferenceText("stardust-ref:ent-1/att-1");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(
      "http://gw/api/canvas-references/content?ref=stardust-ref%3Aent-1%2Fatt-1",
    );
    expect(init.method).toBe("GET");
    expect(text).toBe("正文");
  });

  it("loadReferenceText 非 2xx：读后端 {code,message}，不写死 REFERENCE_UNAVAILABLE", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(404, { code: "ENTITY_NOT_FOUND", message: "引用文本已删除" }),
    );
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    // ★ 两个键都必须来自回体：连 code 一起改（写成别的码），断言仍要跟着走。
    await expect(client.loadReferenceText("stardust-ref:ent-1/att-1")).rejects.toMatchObject({
      status: 404,
      code: "ENTITY_NOT_FOUND",
      message: "引用文本已删除",
    });
  });

  it("referenceContentUrl：给 `?w=` 时带上宽度（缩略图那一支）", () => {
    const client = createCanvasReferencesClient({ baseUrl: "http://gw" });
    expect(client.referenceContentUrl("r1")).toBe(
      "http://gw/api/canvas-references/content?ref=r1",
    );
    expect(client.referenceContentUrl("r1", 64)).toBe(
      "http://gw/api/canvas-references/content?ref=r1&w=64",
    );
  });
});

describe("canvasReferencesApi：身份键", () => {
  it("canvasReferenceIdentity：字段顺序固定为 source/scope/id，entity 追加 target", () => {
    const base = {
      source: "subject" as const,
      scope: "ent-1",
      id: "att-1",
      name: "face.png",
      kind: "image" as const,
    };
    expect(canvasReferenceIdentity(base)).toBe('["subject","ent-1","att-1"]');
    expect(canvasReferenceIdentity({ ...base, target: "entity" as const })).toBe(
      '["subject","ent-1","att-1","entity"]',
    );
  });

  it("target=entity 三重约束：target 必须是 entity、source 必须是 subject、id 必须等于 scope", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, []));
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    const base = { source: "subject", scope: "ent-1", id: "ent-1", name: "小明", kind: "image" };
    const invalid = [
      // ① target 不是 "entity"
      { ...base, target: "subject" },
      // ② 来源不是 "subject"
      { ...base, source: "project", target: "entity" },
      // ③ id 与 scope 不等
      { ...base, id: "att-1", target: "entity" },
    ];
    for (const candidate of invalid) {
      await expect(
        client.resolveReferences([candidate as unknown as CanvasReference]),
      ).rejects.toThrow(/引用身份不合法/);
    }
    // 三条都该在本地就被拒（不白发网络请求）。
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("target=entity 三重约束全满足 ⇒ 放行，且请求体原样带 target", async () => {
    const entityRef: CanvasReference = {
      source: "subject",
      scope: "ent-1",
      id: "ent-1",
      name: "小明",
      kind: "image",
      target: "entity",
    };
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, [{ reference: entityRef, status: "available" }]),
    );
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    const rows = await client.resolveReferences([entityRef]);
    expect(rows[0]?.reference.target).toBe("entity");
    const sent = JSON.parse(
      String((fetchImpl.mock.calls[0] as unknown as [string, RequestInit])[1].body),
    ) as unknown[];
    expect(sent).toEqual([entityRef]);
  });
});

describe("canvasReferencesApi：网络层", () => {
  it("fetch 直接抛 ⇒ status 0，不静默", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("ECONNREFUSED");
    });
    const client = createCanvasReferencesClient({
      baseUrl: "http://gw",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(client.searchReferences("x")).rejects.toMatchObject({ status: 0 });
  });

  it("baseUrl 缺失 ⇒ 构造期就抛（别等到每个方法各自拼坏 URL）", () => {
    expect(() => createCanvasReferencesClient({ baseUrl: "" })).toThrow(/baseUrl/);
  });
});

describe("canvasReferencesApi：回体解析失败", () => {
  it("200 且 Content-Type 是 JSON、回体却非法：按无回体处理，抛 INVALID_REFERENCE_RESPONSE（status 200）", async () => {
    const fetchImpl = vi.fn(
      async () =>
        new Response("not-json", {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    const client = createCanvasReferencesClient({ baseUrl: "http://gw", fetchImpl });
    const caught = await client.searchReferences("x").then(
      () => undefined,
      (error: unknown) => error,
    );
    expect(caught).toBeInstanceOf(CanvasReferencesApiError);
    expect(caught).toMatchObject({
      name: "CanvasReferencesApiError",
      message: "搜索引用的返回格式不对",
      status: 200,
      code: "INVALID_REFERENCE_RESPONSE",
    });
  });
});
