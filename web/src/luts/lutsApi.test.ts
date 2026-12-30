/** LUT 库客户端（A11 · R 族四条口）—— 路径/方法/体/回体逐条钉死。
 *
 * 期望值出处＝**两处实读**：
 * ① 我方后端 `src/server/routers/luts.py`（`:474`／`:484`／`:531`／`:555` 四条装饰器）；
 * ② 渲染端那四个 hook（打包产物中按函数名可搜）——
 *    `handleListLuts`／`handleImportLut`／
 *    `handleLoadLutContent`／`handleDeleteLut`。
 *
 * 逐条对下（**本文件的期望值就是照这两处抄的，不是照我们的实现反推的**）：
 *
 * | 这条 | 方法＋路径 | 体 | 回体怎么读（逐字） |
 * |---|---|---|---|
 * | `listLuts` | `GET /api/luts` | 无 | `data.luts ?? []`（**缺键回空数组**） |
 * | `importLut` | `POST /api/luts/import` | `FormData`，字段名 `file`、文件名带原名 | `await resp.json()` ⇒ `{name}` |
 * | `loadLutContent` | `GET /api/luts/content?name=<enc>` | 无 | `data.content` |
 * | `deleteLut` | `DELETE /api/luts/<enc>` | 无 | **丢掉回体**（只 await，不看 json） |
 *
 * ★ 这四个 hook 全靠 `gatewayFetch` **非 2xx 就抛**（`performGatewayFetch
 * :340383-340420` 的 `throw new GatewayHttpError`）——所以本客户端同形：非 2xx 抛
 * `LutsApiError`，调用方 `catch` 里出声（`ColorAdjustDialog` 的两处 catch
 * 两处 catch 就是这么用的）。
 */

import { describe, expect, it, vi } from "vitest";

import { LutsApiError, createLutsClient } from "./lutsApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const PRESET_ENTRY = {
  name: "01_Portrait_Warm.cube",
  sizeBytes: 1024,
  mtime: 1_700_000_000_000,
  isPreset: true,
};

const USER_ENTRY = { name: "我的调色.cube", sizeBytes: 512, mtime: 1_700_000_001_000 };

describe("lutsApi：四条口逐条", () => {
  it("列表：GET /api/luts，回体读 luts 键（预设带 isPreset、工作区件不带）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { luts: [PRESET_ENTRY, USER_ENTRY] }));
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    const luts = await client.listLuts();

    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit | undefined];
    expect(url).toBe("http://gw/api/luts");
    expect(init?.method ?? "GET").toBe("GET");
    expect(luts).toEqual([PRESET_ENTRY, USER_ENTRY]);
    expect(luts[0]?.isPreset).toBe(true);
    expect(luts[1]?.isPreset).toBeUndefined();
  });

  it("列表：回体缺 luts 键 ⇒ 空数组（`data.luts ?? []`，:432069）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, {}));
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    await expect(client.listLuts()).resolves.toEqual([]);
  });

  it("导入：POST /api/luts/import，multipart 字段名 file、文件名带原名，不手写 Content-Type", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { name: "调色 (1).cube" }));
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });
    const file = new File(["LUT_3D_SIZE 2\n"], "调色.cube", { type: "application/octet-stream" });

    const result = await client.importLut(file);

    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/luts/import");
    expect(init.method).toBe("POST");
    // 逐字：`form.append("file", file, file.name)`——字段名 file、第三参是文件名。
    expect(init.body).toBeInstanceOf(FormData);
    const form = init.body as FormData;
    const sent = form.get("file");
    expect(sent).toBeInstanceOf(File);
    expect((sent as File).name).toBe("调色.cube");
    // ★ 不许手写 Content-Type：手写会把 multipart 的 boundary 丢掉（浏览器自己带）。
    expect(init.headers).toBeUndefined();
    expect(result.name).toBe("调色 (1).cube");
  });

  it("读内容：GET /api/luts/content?name=<encodeURIComponent>，回体读 content 键", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { content: "LUT_3D_SIZE 2\n" }));
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    const text = await client.loadLutContent("人像 暖调.cube");

    const [url] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    // 逐字：`/api/luts/content?name=${encodeURIComponent(name2)}`。
    expect(url).toBe("http://gw/api/luts/content?name=%E4%BA%BA%E5%83%8F%20%E6%9A%96%E8%B0%83.cube");
    expect(text).toBe("LUT_3D_SIZE 2\n");
  });

  it("删除：DELETE /api/luts/<encodeURIComponent>，丢回体（不看 json）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true }));
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    await expect(client.deleteLut("a/b.cube")).resolves.toBeUndefined();

    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    // 名里带 `/` 必须被编码成一个段——否则会打到另一条路由上。
    expect(url).toBe("http://gw/api/luts/a%2Fb.cube");
    expect(init.method).toBe("DELETE");
  });
});

describe("lutsApi：失败面（两键信封 {code,message} ⇒ LutsApiError）", () => {
  it("400 LUT_NOT_FOUND ⇒ 带码与逐字原句（后端把原文 `LUT not found: <名>` 放进 message）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(400, { code: "LUT_NOT_FOUND", message: "LUT not found: 缺.cube" }),
    );
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    const failure = await client.loadLutContent("缺.cube").catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(LutsApiError);
    const apiError = failure as LutsApiError;
    expect(apiError.status).toBe(400);
    expect(apiError.code).toBe("LUT_NOT_FOUND");
    expect(apiError.message).toBe("LUT not found: 缺.cube");
  });

  it("403 LUT_PRESET_IMMUTABLE ⇒ 原样透传出网（删内置预设）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(403, {
        code: "LUT_PRESET_IMMUTABLE",
        message: "Built-in LUT presets cannot be deleted",
      }),
    );
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    const failure = await client.deleteLut("01_Portrait_Warm.cube").catch((e: unknown) => e);

    expect((failure as LutsApiError).status).toBe(403);
    expect((failure as LutsApiError).code).toBe("LUT_PRESET_IMMUTABLE");
  });

  it("413 LUT_FILE_TOO_LARGE ⇒ 原句 `File too large`（32MiB 闸）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(413, { code: "LUT_FILE_TOO_LARGE", message: "File too large" }),
    );
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    const failure = await client
      .importLut(new File(["x"], "big.cube"))
      .catch((e: unknown) => e);

    expect((failure as LutsApiError).status).toBe(413);
    expect((failure as LutsApiError).message).toBe("File too large");
  });

  it("网络层直接抛 ⇒ 包成 status 0，不静默（与同族客户端同一条口径）", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    const failure = await client.listLuts().catch((e: unknown) => e);

    expect(failure).toBeInstanceOf(LutsApiError);
    expect((failure as LutsApiError).status).toBe(0);
    expect((failure as LutsApiError).message).toContain("Failed to fetch");
  });

  it("baseUrl 缺失 ⇒ 构造期就炸（同族先例：别让每个方法拼出坏 URL）", () => {
    expect(() => createLutsClient({ baseUrl: "" })).toThrow(/baseUrl is required/);
  });
});

describe("lutsApi：失败面补钉（信封缺键与兜底）", () => {
  it("非 2xx 回体只有 error 键（无 message）⇒ message 取 error", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(500, { code: "LUT_INTERNAL", error: "backend exploded" }),
    );
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    const failure = await client.listLuts().catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(LutsApiError);
    const apiError = failure as LutsApiError;
    expect(apiError.status).toBe(500);
    expect(apiError.code).toBe("LUT_INTERNAL");
    expect(apiError.message).toBe("backend exploded");
  });

  it("非 2xx 回体不是 JSON ⇒ message 兜底 LUT request failed with HTTP <status>", async () => {
    const fetchImpl = vi.fn(
      async () => new Response("gateway down", { status: 502, statusText: "Bad Gateway" }),
    );
    const client = createLutsClient({ baseUrl: "http://gw", fetchImpl });

    const failure = await client.listLuts().catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(LutsApiError);
    const apiError = failure as LutsApiError;
    expect(apiError.status).toBe(502);
    expect(apiError.code).toBeUndefined();
    expect(apiError.message).toBe("LUT request failed with HTTP 502");
  });
});
