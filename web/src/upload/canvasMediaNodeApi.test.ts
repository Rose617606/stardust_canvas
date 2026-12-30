/** `canvasMediaNodeApi` 的单测 —— 期望值来自实读坐标与后端契约。
 *
 * 出处：打包产物中按函数名可搜（压缩归档不在本机可读范围）。
 * - 出网 `{assetPath, sourceNodeIds?}`：`handlePluginInsertMediaNode`；
 * - 回执 `{nodeId, assetId, assetType, reused}`：后端 `service.create_media_node` 的
 *   docstring（`src/canvas/service.py` 的 `Canvas.create_media_node` 的 docstring，网关打包产物中按该函数名可搜）；
 * - `reused` 缺省语义：`booleanField(result, ["reused"])`。
 */

import { describe, expect, it, vi } from "vitest";
import { createMediaNodeClient } from "./canvasMediaNodeApi";

const BASE_URL = "http://gw.test";

interface Recorded {
  url: string;
  init: RequestInit;
}

function fakeFetch(responder: (recorded: Recorded) => Response | Promise<Response>) {
  const recorded: Recorded[] = [];
  const fetchImpl = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const entry = { url: String(url), init: init ?? {} };
    recorded.push(entry);
    return responder(entry);
  });
  return { fetchImpl: fetchImpl as unknown as typeof fetch, recorded };
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeClient(responder: (recorded: Recorded) => Response | Promise<Response>) {
  const { fetchImpl, recorded } = fakeFetch(responder);
  return { client: createMediaNodeClient({ baseUrl: BASE_URL, fetchImpl }), recorded };
}

describe("canvasMediaNodeApi", () => {
  it("POST /api/canvas/media-node，出网 {assetPath, position}；回执四格照读", async () => {
    const { client, recorded } = makeClient(() =>
      jsonResponse(201, {
        nodeId: "node-1",
        assetId: "asset-1",
        assetType: "image",
        reused: false,
      }),
    );

    const result = await client.createMediaNode({
      assetPath: "image/photo.png",
      position: { x: 12, y: 34 },
    });

    expect(recorded[0].url).toBe(`${BASE_URL}/api/canvas/media-node`);
    expect(recorded[0].init.method).toBe("POST");
    expect(JSON.parse(String(recorded[0].init.body))).toEqual({
      assetPath: "image/photo.png",
      position: { x: 12, y: 34 },
    });
    expect(result).toEqual({
      nodeId: "node-1",
      assetId: "asset-1",
      assetType: "image",
      reused: false,
    });
  });

  it("不带 position / sourceNodeIds 时 body 只有 assetPath（原文只带它）", async () => {
    const { client, recorded } = makeClient(() => jsonResponse(201, { nodeId: "node-2" }));

    await client.createMediaNode({ assetPath: "a.png" });

    expect(JSON.parse(String(recorded[0].init.body))).toEqual({ assetPath: "a.png" });
  });

  it("sourceNodeIds 非空才带上", async () => {
    const { client, recorded } = makeClient(() => jsonResponse(201, { nodeId: "node-3" }));

    await client.createMediaNode({ assetPath: "a.png", sourceNodeIds: ["n-9"] });

    expect(JSON.parse(String(recorded[0].init.body))).toEqual({
      assetPath: "a.png",
      sourceNodeIds: ["n-9"],
    });
  });

  it("`reused` 缺席 = false（只有明说 reused 才当幂等命中）", async () => {
    const { client } = makeClient(() => jsonResponse(201, { nodeId: "node-4" }));

    await expect(client.createMediaNode({ assetPath: "a.png" })).resolves.toMatchObject({
      reused: false,
      assetId: undefined,
      assetType: undefined,
    });
  });

  it("2xx 但 nodeId 不是非空串：抛形状不符（不拿半个回执当建好了）", async () => {
    const { client } = makeClient(() => jsonResponse(201, { assetId: "asset-1" }));

    await expect(client.createMediaNode({ assetPath: "a.png" })).rejects.toThrow(
      /shape mismatch/,
    );
  });

  it("非 2xx：读 {code, message}（后端错误体约定）", async () => {
    const { client } = makeClient(() =>
      jsonResponse(404, { code: "ASSET_NOT_FOUND", message: "asset not found: a.png" }),
    );

    await expect(client.createMediaNode({ assetPath: "a.png" })).rejects.toMatchObject({
      name: "MediaNodeApiError",
      status: 404,
      code: "ASSET_NOT_FOUND",
    });
  });

  it("网络层失败：status 0（不静默）", async () => {
    const { client } = makeClient(() => {
      throw new TypeError("Failed to fetch");
    });

    await expect(client.createMediaNode({ assetPath: "a.png" })).rejects.toMatchObject({
      status: 0,
      code: undefined,
    });
  });
});

describe("canvasMediaNodeApi · 边界形态", () => {
  it("空 sourceNodeIds：出网体省略该键（空数组不写入）", async () => {
    const { client, recorded } = makeClient(() => jsonResponse(201, { nodeId: "node-empty" }));

    await client.createMediaNode({ assetPath: "a.png", sourceNodeIds: [] });

    expect(JSON.parse(String(recorded[0].init.body))).toEqual({ assetPath: "a.png" });
  });

  it("非 2xx 且错误体不是 JSON：status 保留、code 缺省、message 用状态码兜底", async () => {
    const { client } = makeClient(() => new Response("not-json", { status: 500 }));

    await expect(client.createMediaNode({ assetPath: "a.png" })).rejects.toMatchObject({
      name: "MediaNodeApiError",
      status: 500,
      code: undefined,
      message: "create media node failed with status 500",
    });
  });

  it("回执的 assetId／assetType 非字符串：按缺席收 undefined，nodeId 仍承重", async () => {
    const { client } = makeClient(() =>
      jsonResponse(201, { nodeId: "node-5", assetId: 42, assetType: null }),
    );

    await expect(client.createMediaNode({ assetPath: "a.png" })).resolves.toEqual({
      nodeId: "node-5",
      assetId: undefined,
      assetType: undefined,
      reused: false,
    });
  });
});
