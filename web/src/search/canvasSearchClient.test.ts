import { describe, expect, it, vi } from "vitest";
import {
  CanvasSearchError,
  buildCanvasSearchUrl,
  isAbortError,
  readMatchesField,
  searchCanvasNodes,
} from "./canvasSearchClient";
import { CANVAS_SEARCH_PATH, SEARCH_RESULT_LIMIT } from "./searchConstants";

function makeFetchMock(
  responses: Array<{ status: number; body: unknown }>,
): { fetchImpl: typeof fetch; calls: Array<{ url: string; init?: RequestInit }> } {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const fetchImpl = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      calls.push({ url: String(input), init });
      const next = responses.shift();
      if (!next) return new Response(JSON.stringify({ count: 0, matches: [] }), { status: 200 });
      return new Response(JSON.stringify(next.body), { status: next.status });
    },
  ) as unknown as typeof fetch;
  return { fetchImpl, calls };
}

describe("buildCanvasSearchUrl", () => {
  it("只带 query 与 limit 两个参数，limit 恒 20（搜索框会话族打包产物中逐字 `new URLSearchParams({ query: q, limit: \"20\" })`）", () => {
    const url = buildCanvasSearchUrl("/canvas-api", "甲", SEARCH_RESULT_LIMIT);
    expect(url).toBe(`${"/canvas-api"}${CANVAS_SEARCH_PATH}?query=%E7%94%B2&limit=20`);
  });

  it("不发 fields —— 这一发请求里没有这个参数（搜索框会话族打包产物中逐字 `new URLSearchParams({ query: q, limit: \"20\" })`）", () => {
    const url = buildCanvasSearchUrl("/canvas-api", "甲", SEARCH_RESULT_LIMIT);
    expect(url).not.toContain("fields");
  });

  it("查询串照样过 URL 编码（空格、&、= 不许撕开查询串）", () => {
    const url = buildCanvasSearchUrl("/x", "a b&c=d", SEARCH_RESULT_LIMIT);
    expect(url).toContain("query=a+b%26c%3Dd");
    expect(url).toContain("limit=20");
  });
});

describe("readMatchesField", () => {
  it("matches 不是数组时回空表（readArrayField，搜索框会话族打包产物中逐字 `return Array.isArray(row[key]) ? row[key] : [];`）", () => {
    expect(readMatchesField(null)).toEqual([]);
    expect(readMatchesField({ matches: "nope" })).toEqual([]);
    expect(readMatchesField({})).toEqual([]);
  });

  it("matches 是数组时原样取出", () => {
    const matches = [{ id: "n1" }];
    expect(readMatchesField({ count: 1, matches })).toBe(matches);
  });
});

describe("searchCanvasNodes", () => {
  it("命中回数组；请求是 GET", async () => {
    const { fetchImpl, calls } = makeFetchMock([
      { status: 200, body: { count: 1, matches: [{ id: "n-alpha", name: "甲" }] } },
    ]);

    const matches = await searchCanvasNodes("甲", { baseUrl: "http://x", fetchImpl });

    expect(matches).toEqual([{ id: "n-alpha", name: "甲" }]);
    expect(calls).toHaveLength(1);
    expect(calls[0].init?.method).toBe("GET");
    expect(calls[0].url).toBe(`http://x${CANVAS_SEARCH_PATH}?query=%E7%94%B2&limit=20`);
  });

  it("后端 400（query 必填那道闸）抛 CanvasSearchError，带 status 与业务 code", async () => {
    const { fetchImpl } = makeFetchMock([
      {
        status: 400,
        body: { code: "INVALID_REQUEST", message: "query must be a non-empty string" },
      },
    ]);

    await expect(
      searchCanvasNodes("甲", { baseUrl: "http://x", fetchImpl }),
    ).rejects.toMatchObject({
      name: "CanvasSearchError",
      status: 400,
      code: "INVALID_REQUEST",
      message: "query must be a non-empty string",
    });
  });

  it("后端 400（limit=0 那道形状闸）同样抛，不吞成空结果", async () => {
    const { fetchImpl } = makeFetchMock([
      {
        status: 400,
        body: {
          code: "INVALID_REQUEST",
          message: "limit must be an integer greater than or equal to 1",
        },
      },
    ]);

    await expect(searchCanvasNodes("甲", { baseUrl: "http://x", fetchImpl })).rejects.toMatchObject(
      { status: 400, code: "INVALID_REQUEST" },
    );
  });

  it("传输层失败包成 status 0 的 CanvasSearchError（不静默）", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    }) as unknown as typeof fetch;

    await expect(searchCanvasNodes("甲", { baseUrl: "http://x", fetchImpl })).rejects.toMatchObject(
      { name: "CanvasSearchError", status: 0 },
    );
  });

  it("abort 原样抛出 AbortError，不包成 CanvasSearchError（换查询不算失败）", async () => {
    const controller = new AbortController();
    const fetchImpl = vi.fn(async () => {
      controller.abort();
      throw new DOMException("The operation was aborted.", "AbortError");
    }) as unknown as typeof fetch;

    const promise = searchCanvasNodes("甲", {
      baseUrl: "http://x",
      fetchImpl,
      signal: controller.signal,
    });
    // 判据与生产代码**同源**（`isAbortError`），不另写一份 `instanceof`——
    // jsdom 的 DOMException 不是 Error 子类，另写一份会得出相反的结论。
    await expect(promise).rejects.toSatisfy(isAbortError);
    await expect(promise).rejects.not.toBeInstanceOf(CanvasSearchError);
  });

  it("空查询就地拒（后端 query 必填，`src/server/app.py` 的 `_query_integer`），一个请求都不发", async () => {
    const { fetchImpl, calls } = makeFetchMock([]);

    await expect(searchCanvasNodes("", { baseUrl: "http://x", fetchImpl })).rejects.toMatchObject({
      name: "CanvasSearchError",
      status: 0,
    });
    expect(calls).toHaveLength(0);
  });

  it("缺 baseUrl 就地拒（配置错不该伪装成网络错）", async () => {
    await expect(searchCanvasNodes("甲", { baseUrl: "" })).rejects.toMatchObject({ status: 0 });
  });
});
