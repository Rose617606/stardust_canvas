import { describe, expect, it, vi } from "vitest";
import {
  createTextContentClient,
  TextContentLoadError,
  TextContentSaveError,
  type TextContentClient,
} from "./textContentApi";
import { NODE_DETAIL_API_PATH, TEXT_NODE_API_PATH } from "./constants";

const BASE_URL = "/canvas-api";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("createTextContentClient · 读（★ 偏离：走 nodes/detail 而不是 /api/files/content）", () => {
  it("POST nodes/detail，取该节点的 textContent", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ nodes: [{ id: "n1", textContent: "正文" }] }));
    const client = createTextContentClient({
      baseUrl: BASE_URL,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.loadTextContent("n1")).resolves.toBe("正文");
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`${BASE_URL}${NODE_DETAIL_API_PATH}`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ nodeIds: ["n1"] });
  });

  it("节点不在返回里 / 没有 textContent 键 → 空串（不是 undefined）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ nodes: [{ id: "别的" }], missing: ["n1"] }));
    const client = createTextContentClient({
      baseUrl: BASE_URL,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(client.loadTextContent("n1")).resolves.toBe("");
  });

  it("4xx 抛 TextContentLoadError，带后端 {code,message} 原话（不静默回空）", async () => {
    const notFound = createTextContentClient({
      baseUrl: BASE_URL,
      fetchImpl: vi.fn(async () =>
        jsonResponse({ code: "INVALID_REQUEST", message: "nodeIds 必须是非空数组" }, 400),
      ) as unknown as typeof fetch,
    });
    await expect(notFound.loadTextContent("n1")).rejects.toBeInstanceOf(TextContentLoadError);
    // ★ 后端这句必须原样出来：读不到正文时，用户要能区分"没有内容"与"读不出来"。
    await expect(notFound.loadTextContent("n1")).rejects.toMatchObject({
      status: 400,
      code: "INVALID_REQUEST",
      message: "nodeIds 必须是非空数组",
    });
  });

  it("网络层失败也抛 TextContentLoadError（status 0，带底层 message）", async () => {
    const rejecting = createTextContentClient({
      baseUrl: BASE_URL,
      fetchImpl: vi.fn(async () => {
        throw new TypeError("network down");
      }) as unknown as typeof fetch,
    });
    await expect(rejecting.loadTextContent("n1")).rejects.toMatchObject({
      status: 0,
      message: expect.stringContaining("network down"),
    });
  });
});

describe("createTextContentClient · 写（★ 偏离：走 text-node 的改那一支）", () => {
  it("POST text-node {nodeId, content, mode:\"replace\"}", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse({ nodeId: "n1", created: false }, 201));
    const client = createTextContentClient({
      baseUrl: BASE_URL,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await expect(client.saveTextContent("n1", "改过的正文")).resolves.toBeUndefined();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`${BASE_URL}${TEXT_NODE_API_PATH}`);
    expect(init.method).toBe("POST");
    // 三格逐字：键名、内容原样、模式写死 replace（不吃服务端默认值）
    expect(JSON.parse(String(init.body))).toEqual({
      nodeId: "n1",
      content: "改过的正文",
      mode: "replace",
    });
  });

  it("写失败**抛**（带状态码），好让防抖那层记成 failed", async () => {
    const client = createTextContentClient({
      baseUrl: BASE_URL,
      fetchImpl: vi.fn(async () => jsonResponse({ code: "X" }, 409)) as unknown as typeof fetch,
    });

    await expect(client.saveTextContent("n1", "x")).rejects.toBeInstanceOf(TextContentSaveError);
    await expect(client.saveTextContent("n1", "x")).rejects.toMatchObject({ status: 409 });
  });

  it("构造期就挡住空 baseUrl（否则每个方法都拼出坏 URL，排障会跑偏到网络上）", () => {
    expect(() => createTextContentClient({ baseUrl: "" })).toThrow(/baseUrl is required/);
  });
});

describe("TextContentClient 契约自检", () => {
  it("两个方法都在（模板类型是契约，少一个这里就编译不过）", () => {
    const client: TextContentClient = createTextContentClient({
      baseUrl: BASE_URL,
      fetchImpl: vi.fn() as unknown as typeof fetch,
    });
    expect(typeof client.loadTextContent).toBe("function");
    expect(typeof client.saveTextContent).toBe("function");
  });
});
