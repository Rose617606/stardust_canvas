/** 依赖客户端（O 族五支）——路径/方法/体/状态码逐条钉死。
 *
 * 期望值出处＝`src/server/routers/dependencies.py` 逐条实读：
 * - 三条读：200，体 `{asset_id, depth, nodes[]}`（upstream／downstream）与
 *   `{asset_id, inputs[]}`（inputs）（服务层 `:111-139`）；
 * - `POST /api/dependencies` → **201** `{id}`（`:285` 的 `status_code=201`，
 *   模块头 `:14-19` 记的「HTTP 服务框架 `@Post()` 默认 CREATED」）；
 * - `DELETE /api/dependencies/{id}` → **200** `{ok:true, deleted:boolean}`（`:328-330`），
 *   行不在也 200（幂等）；
 * - `DELETE` 非整数 id ⇒ 400 `{code:"INVALID_REQUEST"}`（`:326`，`ParseIntPipe` 句）。
 */

import { describe, expect, it, vi } from "vitest";

import { DependenciesApiError, createDependenciesClient } from "./dependenciesApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const UPSTREAM_BODY = {
  asset_id: "a1",
  depth: 5,
  nodes: [
    {
      id: 7,
      parent_id: "p1",
      parent_attachment_id: null,
      child_id: "a1",
      role: "source",
      depth: 1,
      parent_path: "in.png",
      parent_name: "in.png",
      parent_status: "active",
    },
  ],
};

describe("dependenciesApi：三条读", () => {
  it("upstream：不给 depth ⇒ 尾随 `?`（既有微差，服务端按空查询串收）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, UPSTREAM_BODY));
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    const data = await client.getUpstream("a1");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/dependencies/a1/upstream?");
    expect(init.method).toBe("GET");
    expect(data.nodes).toHaveLength(1);
    expect(data.depth).toBe(5);
  });

  it("upstream：给 depth ⇒ `?depth=N`", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, UPSTREAM_BODY));
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    await client.getUpstream("a1", 3);
    expect((fetchImpl.mock.calls[0] as unknown as [string])[0]).toBe(
      "http://gw/api/dependencies/a1/upstream?depth=3",
    );
  });

  it("downstream：对应路径", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ...UPSTREAM_BODY, nodes: [] }));
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    await client.getDownstream("a1", 2);
    expect((fetchImpl.mock.calls[0] as unknown as [string])[0]).toBe(
      "http://gw/api/dependencies/a1/downstream?depth=2",
    );
  });

  it("inputs：**永不带 depth**（后端那条没有 query DTO，多了会被 DTO 挡）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { asset_id: "a1", inputs: [] }));
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    const data = await client.getInputs("a1");
    expect((fetchImpl.mock.calls[0] as unknown as [string])[0]).toBe(
      "http://gw/api/dependencies/a1/inputs",
    );
    expect(data.inputs).toEqual([]);
  });

  it("回体不是对象 ⇒ 抛（不把坏形状当空数据吞掉）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, [1, 2, 3]));
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.getUpstream("a1")).rejects.toThrow(DependenciesApiError);
  });
});

describe("dependenciesApi：两条写", () => {
  it("addDependency：POST 集合口，201 回 {id}", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { id: 42 }));
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    const created = await client.addDependency({
      childId: "c1",
      parentId: "p1",
      role: "source",
    });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/dependencies");
    expect(init.method).toBe("POST");
    // 线上键名是后端的蛇形（DTO 白名单只认这六个）
    expect(JSON.parse(String(init.body))).toEqual({
      child_id: "c1",
      parent_id: "p1",
      role: "source",
    });
    expect(created.id).toBe(42);
  });

  it("addDependency：可选三格给了才进体", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { id: 1 }));
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    await client.addDependency({
      childId: "c1",
      role: "reference",
      inputIndex: 0,
      operation: "compose",
      metadata: { note: "hi" },
    });
    const [ , init ] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({
      child_id: "c1",
      role: "reference",
      input_index: 0,
      operation: "compose",
      metadata: { note: "hi" },
    });
  });

  it("addDependency：409 边已存在 ⇒ 带 code DEPENDENCY_EDGE_EXISTS", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(409, { code: "DEPENDENCY_EDGE_EXISTS", message: "this dependency edge already exists" }),
    );
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    await expect(
      client.addDependency({ childId: "c1", parentId: "p1", role: "source" }),
    ).rejects.toMatchObject({ status: 409, code: "DEPENDENCY_EDGE_EXISTS" });
  });

  it("removeDependency：DELETE `/{id}`，200 回 {ok, deleted}", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true, deleted: false }));
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.removeDependency(17);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/dependencies/17");
    expect(init.method).toBe("DELETE");
    expect(result).toEqual({ ok: true, deleted: false });
  });

  it("removeDependency：非整数 id 本地就拒（后端 `ParseIntPipe` 那一句）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true, deleted: false }));
    const client = createDependenciesClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.removeDependency("abc" as unknown as number)).rejects.toThrow(
      /numeric string/,
    );
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});

describe("dependenciesApi：网络层", () => {
  it("fetch 直接抛 ⇒ status 0", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("boom");
    });
    const client = createDependenciesClient({
      baseUrl: "http://gw",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(client.getInputs("a1")).rejects.toMatchObject({ status: 0 });
  });

  it("baseUrl 缺失 ⇒ 构造期就抛", () => {
    expect(() => createDependenciesClient({ baseUrl: "" })).toThrow(/baseUrl/);
  });
});
