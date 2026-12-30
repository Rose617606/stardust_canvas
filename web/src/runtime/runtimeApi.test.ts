/** 运行时管家客户端（设计 §2；产品未落地 ⇒ 红）。
 *
 * 契约：`createRuntimeClient({baseUrl, fetchImpl})` 四个方法——
 * `getStatus` GET `/api/runtime/comfyui/status`；
 * `install/start/stop` POST 同族路径，body `{}`，头 `X-Stardust-Runtime-Action: 1`。
 */

import { describe, expect, it, vi } from "vitest";

import { createRuntimeClient } from "./runtimeApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const STATUS = {
  schemaVersion: 1,
  state: "not-installed",
  installed: false,
  operation: null,
  paths: {},
  process: { pid: null, baseUrl: null, owned: false, recovered: false },
  health: { ok: false, checkedAt: null },
  generation: { baseUrl: null, external: false },
  error: null,
  updatedAt: "2026-10-22T00:00:00.000Z",
};

describe("runtimeApi", () => {
  it("getStatus：GET 状态口，带 no-store 缓存口径", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, STATUS));
    const client = createRuntimeClient({ baseUrl: "http://gw", fetchImpl });
    const status = await client.getStatus();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/runtime/comfyui/status");
    expect(init.method ?? "GET").toBe("GET");
    expect(init.cache).toBe("no-store");
    expect(status.state).toBe("not-installed");
  });

  it.each([
    ["install", "/api/runtime/comfyui/install"],
    ["start", "/api/runtime/comfyui/start"],
    ["stop", "/api/runtime/comfyui/stop"],
  ] as const)("%s：POST＋动作头＋空对象体", async (method, path) => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(202, { operationId: "op-1" }),
    );
    const client = createRuntimeClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client[method]();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`http://gw${path}`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({});
    const headers = new Headers(init.headers);
    expect(headers.get("X-Stardust-Runtime-Action")).toBe("1");
    expect(headers.get("Content-Type")).toContain("application/json");
    expect(result.operationId).toBe("op-1");
  });

  it("非 2xx 读 {code,message,retryable} 信封，不静默", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(500, {
        code: "RUNTIME_FAILED",
        message: "运行时失败",
        retryable: true,
      }),
    );
    const client = createRuntimeClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.getStatus()).rejects.toMatchObject({
      status: 500,
      code: "RUNTIME_FAILED",
      retryable: true,
    });
  });
});
