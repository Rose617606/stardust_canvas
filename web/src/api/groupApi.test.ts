/** `POST /api/canvas/group` 前端客户端（2026-09-29 前端两格包一·件 1）单测。
 *
 * 契约从哪来（**后端这条路由已经收官**，不是我们自造的）：
 * - 路由 `src/server/app.py` 的 `group_route`（201；出网体逐字在 `:2966-2967`）；
 * - DTO `GroupNodesDto`：`{nodeIds, label, layout}`，`nodeIds` 有 `@ArrayMinSize(2)`、
 *   `label` 可选字符串、`layout` 可选且只认 `grid` / `vertical`
 *   （`src/server/dto_whitelist.py` 的 `DTO_ROUTE_GROUP`，逐字段闸 `src/server/app.py` 的 `_extract_group_nodes_request`）；
 * - 非 2xx 一律 `{code, message}`；网络层失败 status 0（与 `generationTaskApi` 同款）。
 *
 * 只把 `fetch` 换成假实现（网络边界），URL 拼接 / 请求体 / 回执形状闸 / 错误解析
 * 照走真代码。
 *
 * ## ★ 本模块的判据（简报 §一.1 点名的三格）
 *
 * `201`（建成）/ `400`（拒）/ **`groupId: null` 不算失败**——第三格最容易写错：
 * 它是"没有可建的东西"（选中里没有两个可用节点），**与"没建成"不是一回事**
 * （后端 `service.group_nodes` 的 `if not result["groupId"]` 那一支
 * 走的是**正常返回**，`src/canvas/service.py` 的 `Canvas.group_nodes`）。
 */

import { describe, expect, it, vi } from "vitest";
import { GROUP_API_PATH, GROUP_MIN_NODE_IDS } from "../canvas/constants";
import { GroupApiError, createGroupClient, type GroupNodesResult } from "./groupApi";

const BASE_URL = "http://127.0.0.1:8001";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** 建成那一格的回执（`src/canvas/service.py` 的 `Canvas.group_nodes` 返回的出网形状，`skippedNodes` 只在非空时出现）。 */
function createdBody(groupId = "group-1f0e"): Record<string, unknown> {
  return {
    groupId,
    addedNodes: [{ id: groupId, type: "group", positions: { workflow: { x: 0, y: 0 } } }],
    removedNodeIds: [],
    updatedNodes: [{ id: "a", type: "text", positions: { workflow: { x: 24, y: 48 } } }],
  };
}

/** 空操作那一格的回执（`src/canvas/service.py` 的 `Canvas.group_nodes`）：四张空表 + `groupId: null`，仍是 201。 */
function noopBody(): Record<string, unknown> {
  return { groupId: null, addedNodes: [], removedNodeIds: [], updatedNodes: [] };
}

describe("createGroupClient", () => {
  it("构造期就校验 baseUrl：缺了当场抛（不拼一个坏 URL 让报错指向网络）", () => {
    expect(() => createGroupClient({ baseUrl: "" })).toThrow(/baseUrl is required/);
  });

  it("★ 201 建成：POST 这条路由、body 只有 DTO 收的键、回执按形状解出来", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return jsonResponse(201, createdBody());
    });
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    const result: GroupNodesResult = await client.groupNodes({ nodeIds: ["a", "b"] });

    expect(result.groupId).toBe("group-1f0e");
    expect(result.addedNodes).toHaveLength(1);
    expect(result.removedNodeIds).toEqual([]);
    expect(result.updatedNodes).toHaveLength(1);
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(`${BASE_URL}${GROUP_API_PATH}`);
    expect(calls[0].init.method).toBe("POST");
    expect(calls[0].init.headers).toEqual({ "Content-Type": "application/json" });
    // 键的取舍有后果：DTO 那道闸 `forbidNonWhitelisted` 是真跑的
    // （`src/server/app.py` 的 `_extract_group_nodes_request`），没给的 `label` / `layout` **不许出现在 body 里**。
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ nodeIds: ["a", "b"] });
  });

  it("★ `groupId: null` 不算失败：四张空表照样 resolve（「没有可建的」不是错误）", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(201, noopBody()));
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    const result = await client.groupNodes({ nodeIds: ["a", "b"] });

    expect(result.groupId).toBeNull();
    expect(result.addedNodes).toEqual([]);
  });

  it("有 id 被跳过：`skippedNodes` 只在非空时出现，出现就照收", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(201, {
        ...noopBody(),
        skippedNodes: [{ nodeId: "a", reason: "already-grouped", parentId: "group-9" }],
      }),
    );
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    const result = await client.groupNodes({ nodeIds: ["a", "b"] });
    expect(result.skippedNodes).toEqual([
      { nodeId: "a", reason: "already-grouped", parentId: "group-9" },
    ]);
  });

  it("label / layout 给了才带上（两个都是可选）", async () => {
    const bodies: unknown[] = [];
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      bodies.push(JSON.parse(String(init?.body)));
      return jsonResponse(201, createdBody());
    });
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    await client.groupNodes({ nodeIds: ["a", "b"], label: "分组", layout: "vertical" });

    expect(bodies[0]).toEqual({ nodeIds: ["a", "b"], label: "分组", layout: "vertical" });
  });

  it("★ 400：结构化拒（缺坐标那条）——status / code / message 三格都带出来", async () => {
    // `_group_refused_body`（`src/server/app.py` 的 `_group_refused_body`）：code / mode /
    // missingNodeIds / message 四格，**不是**通用映射那一句。
    const fetchMock = vi.fn(async () =>
      jsonResponse(400, {
        code: "incomplete-positions",
        mode: "workflow",
        missingNodeIds: ["b"],
        message: "Cannot group nodes: 1 participant(s) lack workflow positions.",
      }),
    );
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    const pending = client.groupNodes({ nodeIds: ["a", "b"] });
    await expect(pending).rejects.toThrow(GroupApiError);
    await pending.catch((error: unknown) => {
      const apiError = error as GroupApiError;
      expect(apiError.status).toBe(400);
      expect(apiError.code).toBe("incomplete-positions");
      expect(apiError.message).toContain("lack workflow positions");
      expect(apiError.name).toBe("GroupApiError");
    });
  });

  it("非 2xx 且 body 不是 JSON：只报状态码（不掩盖状态）", async () => {
    const fetchMock = vi.fn(
      async () => new Response("<html>502</html>", { status: 502 }),
    );
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    await expect(client.groupNodes({ nodeIds: ["a", "b"] })).rejects.toMatchObject({
      status: 502,
      code: undefined,
      message: "group nodes failed with status 502",
    });
  });

  it("网络层失败（fetch 直接抛）：包成 status 0，不静默", async () => {
    const fetchMock = vi.fn(async () => {
      throw new Error("connection refused");
    });
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    await expect(client.groupNodes({ nodeIds: ["a", "b"] })).rejects.toMatchObject({
      status: 0,
      message: expect.stringContaining("connection refused"),
    });
  });

  it("201 但回执缺 groupId：形状不对，诚实报错（不拿半个回执当建好了）", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(201, { addedNodes: [], removedNodeIds: [], updatedNodes: [] }),
    );
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    await expect(client.groupNodes({ nodeIds: ["a", "b"] })).rejects.toMatchObject({
      status: 201,
      message: expect.stringContaining("shape mismatch"),
    });
  });

  it("201 但四张表缺一格：形状不对", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(201, { groupId: "g", addedNodes: [], removedNodeIds: [] }),
    );
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    await expect(client.groupNodes({ nodeIds: ["a", "b"] })).rejects.toMatchObject({
      status: 201,
      message: expect.stringContaining("shape mismatch"),
    });
  });

  it("★ 发出去之前先挡：nodeIds 少于两个 —— 一次网络都不发", async () => {
    // DTO 的 `@ArrayMinSize(2)` 注定会 400，
    // 这与 `generationTaskApi` 那两条"发出去之前先挡"同一条理由。
    const fetchMock = vi.fn(async () => jsonResponse(201, createdBody()));
    const client = createGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    await expect(client.groupNodes({ nodeIds: ["只有我一个"] })).rejects.toMatchObject({
      status: 0,
      message: expect.stringContaining(String(GROUP_MIN_NODE_IDS)),
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
