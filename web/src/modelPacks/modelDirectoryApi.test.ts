/** 模型目录客户端（P-435）：GET 快照 / POST set-active / 恢复默认 / 错误信封。 */

import { describe, expect, it, vi } from "vitest";

import {
  ModelDirectoryApiError,
  createModelDirectoryClient,
} from "./modelDirectoryApi";
import type { ModelDirectoriesSnapshot } from "./modelDirectoryConstants";

const BASE_URL = "http://gateway.test";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function snapshot(): ModelDirectoriesSnapshot {
  return {
    schemaVersion: 2,
    active: {
      displayName: "Models（M 盘）",
      source: "user",
      exists: true,
      fileCount: 3,
      categoryCount: 2,
      notice: null,
    },
  };
}

function firstCall(fetchImpl: ReturnType<typeof vi.fn>): [string, RequestInit] {
  const call = fetchImpl.mock.calls[0];
  if (call === undefined) throw new Error("fetch 没有被调用");
  return [String(call[0]), (call[1] ?? {}) as RequestInit];
}

describe("createModelDirectoryClient.getDirectories", () => {
  it("GET /api/runtime/models/directories，显式 no-store，解析单根 active", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, snapshot()));
    const client = createModelDirectoryClient({ baseUrl: BASE_URL, fetchImpl });

    const body = await client.getDirectories();

    const [url, init] = firstCall(fetchImpl);
    expect(url).toBe(`${BASE_URL}/api/runtime/models/directories`);
    expect(init.method).toBe("GET");
    expect(init.cache).toBe("no-store");
    expect(body.active?.displayName).toBe("Models（M 盘）");
    expect(body.active?.source).toBe("user");
  });

  it("2xx 但 active 未知来源码：抛 ModelDirectoryApiError", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        schemaVersion: 2,
        active: { ...snapshot().active, source: "mystery" },
      }),
    );
    const client = createModelDirectoryClient({ baseUrl: BASE_URL, fetchImpl });

    await expect(client.getDirectories()).rejects.toBeInstanceOf(ModelDirectoryApiError);
  });

  it("2xx 但缺 active：抛错，不把半份快照交给面板", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { schemaVersion: 2 }));
    const client = createModelDirectoryClient({ baseUrl: BASE_URL, fetchImpl });

    await expect(client.getDirectories()).rejects.toBeInstanceOf(ModelDirectoryApiError);
  });

  it("坏 JSON：抛错，不静默回空快照", async () => {
    const fetchImpl = vi.fn(
      async () =>
        new Response("{not-json", {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    const client = createModelDirectoryClient({ baseUrl: BASE_URL, fetchImpl });

    await expect(client.getDirectories()).rejects.toBeInstanceOf(ModelDirectoryApiError);
  });
});

describe("createModelDirectoryClient.setActive", () => {
  it("POST set-active：动作头＋JSON 体 {action,path}", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, snapshot()));
    const client = createModelDirectoryClient({ baseUrl: BASE_URL, fetchImpl });

    await client.setActive("D:\\Models");

    const [url, init] = firstCall(fetchImpl);
    expect(url).toBe(`${BASE_URL}/api/runtime/models/directories`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      action: "set-active",
      path: "D:\\Models",
    });
    const headers = new Headers(init.headers);
    expect(headers.get("X-Stardust-Runtime-Action")).toBe("1");
    expect(headers.get("Content-Type")).toContain("application/json");
  });

  it("恢复默认：POST {action:set-active, useDefault:true}", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, snapshot()));
    const client = createModelDirectoryClient({ baseUrl: BASE_URL, fetchImpl });

    await client.setActiveDefault();

    const [, init] = firstCall(fetchImpl);
    expect(JSON.parse(String(init.body))).toEqual({
      action: "set-active",
      useDefault: true,
    });
  });

  it("非 2xx：读后端信封 code/message/retryable", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(409, {
        code: "operation-in-progress",
        message: "模型下载正在进行，结束后再改模型目录。",
        retryable: true,
      }),
    );
    const client = createModelDirectoryClient({ baseUrl: BASE_URL, fetchImpl });

    await expect(client.setActive("D:\\Models")).rejects.toMatchObject({
      status: 409,
      code: "operation-in-progress",
      retryable: true,
    });
  });
});

describe("createModelDirectoryClient.updateDirectories（旧 add/remove 兼容）", () => {
  it("仍按旧契约发 add", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, snapshot()));
    const client = createModelDirectoryClient({ baseUrl: BASE_URL, fetchImpl });

    await client.updateDirectories("add", "D:\\Models");

    const [, init] = firstCall(fetchImpl);
    expect(JSON.parse(String(init.body))).toEqual({
      action: "add",
      path: "D:\\Models",
    });
  });
});
