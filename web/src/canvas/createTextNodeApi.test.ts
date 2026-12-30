/** 建文本节点客户端的单测 —— 契约来自后端 `POST /api/canvas/text-node` 建那一支
 * （`src/server/app.py` 的 `text_node_route`）：201 + `{nodeId, assetId, path, contentLength, created:true}`；
 * 非 2xx 回 `{code, message}`；网络失败 status 0。
 *
 * 只把 `fetch` 换成假实现（网络边界），URL 拼接 / 请求体 / 错误解析照走真代码。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { NEW_TEXT_NODE_CONTENT } from "./constants";
import { CreateTextNodeError, createTextNodeViaApi } from "./createTextNodeApi";

const BASE_URL = "http://127.0.0.1:8001";
const FLOW_POSITION = { x: 320, y: 180 };

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("createTextNodeViaApi", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("成功：POST 到 text-node 路由，body 带 content 与 position，回执整包解析", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return jsonResponse(201, {
        nodeId: "node-1",
        assetId: "asset-1",
        path: "Untitled.md",
        contentLength: 1,
        created: true,
      });
    });

    const result = await createTextNodeViaApi(
      { baseUrl: BASE_URL, fetchImpl: fetchMock },
      { content: NEW_TEXT_NODE_CONTENT, position: FLOW_POSITION },
    );

    expect(result).toEqual({
      nodeId: "node-1",
      assetId: "asset-1",
      path: "Untitled.md",
      contentLength: 1,
      created: true,
    });
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(`${BASE_URL}/api/canvas/text-node`);
    expect(calls[0].init.method).toBe("POST");
    const headers = calls[0].init.headers as Record<string, string>;
    expect(headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(String(calls[0].init.body))).toEqual({
      content: NEW_TEXT_NODE_CONTENT,
      position: FLOW_POSITION,
    });
  });

  it("400：抛 CreateTextNodeError，带状态码与后端业务码", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(400, { code: "INVALID_REQUEST", message: "content must not be empty" }),
    );

    const pending = createTextNodeViaApi(
      { baseUrl: BASE_URL, fetchImpl: fetchMock },
      { content: NEW_TEXT_NODE_CONTENT },
    );

    await expect(pending).rejects.toThrow(CreateTextNodeError);
    await pending.catch((error: unknown) => {
      expect(error).toBeInstanceOf(CreateTextNodeError);
      const typed = error as CreateTextNodeError;
      expect(typed.status).toBe(400);
      expect(typed.code).toBe("INVALID_REQUEST");
      expect(typed.message).toContain("content must not be empty");
    });
  });

  it("网络失败（fetch 直接抛）：status 0，不静默", async () => {
    const fetchMock = vi.fn(async () => {
      throw new Error("connection refused");
    });

    const pending = createTextNodeViaApi(
      { baseUrl: BASE_URL, fetchImpl: fetchMock },
      { content: NEW_TEXT_NODE_CONTENT },
    );

    await expect(pending).rejects.toThrow(CreateTextNodeError);
    await pending.catch((error: unknown) => {
      expect((error as CreateTextNodeError).status).toBe(0);
    });
  });

  it("baseUrl 缺失：构造期拒绝（坏 URL 的排障别引向网络）", () => {
    expect(() =>
      createTextNodeViaApi({ baseUrl: "" }, { content: NEW_TEXT_NODE_CONTENT }),
    ).toThrow("baseUrl is required");
  });

  it("2xx 但 body 不是 JSON：契约破裂，诚实报错", async () => {
    const fetchMock = vi.fn(async () => new Response("<html>oops</html>", { status: 201 }));
    const pending = createTextNodeViaApi(
      { baseUrl: BASE_URL, fetchImpl: fetchMock },
      { content: NEW_TEXT_NODE_CONTENT },
    );
    await expect(pending).rejects.toThrow(CreateTextNodeError);
    await pending.catch((error: unknown) => {
      expect((error as CreateTextNodeError).status).toBe(201);
    });
  });
});
