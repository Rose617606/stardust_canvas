/** 详情页缩略图口的契约（**基址拼接**是这条件的存在理由，钉死它）。 */

import { afterEach, describe, expect, it, vi } from "vitest";

import { createProjectMediaClient, ProjectMediaApiError } from "./projectMediaApi";

afterEach(() => {
  vi.restoreAllMocks();
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("createProjectMediaClient", () => {
  it("★ 请求 URL ＝ 基址 ＋ scan-media 路径（不带基址会命中 vite 的 index.html，200 假绿）", async () => {
    const urls: string[] = [];
    const client = createProjectMediaClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async (url: string) => {
        urls.push(url);
        return jsonResponse({ files: [{ name: "a.png", absolutePath: "D:\\ws\\a.png" }] });
      }) as unknown as typeof fetch,
    });
    const result = await client.scanMedia("D:\\ws 一格");
    // ★ 硬字面量（2026-10-14 据复核订正）：原写成 `` `/canvas-api${filesScanMediaPath(…)` ``——
    // 期望串的路径那一段是**拿被测函数自己算的**（自指）⇒ `filesScanMediaPath` 的缺省一变
    // （如改成 `GATEWAY_BASE_URL`）本件照样绿，钉不住双前缀。照 `filesApi.test.ts` 的写法钉死整串。
    expect(urls).toEqual([
      "/canvas-api/api/files/scan-media?dir=D%3A%5Cws%20%E4%B8%80%E6%A0%BC&limit=3&includeMtime=1",
    ]);
    expect(result.files).toEqual([{ name: "a.png", absolutePath: "D:\\ws\\a.png" }]);
  });

  it("P-408：本客户端统一 opt-in mtime（URL 带 includeMtime=1；坏值只丢附加格，不编假时间）", async () => {
    const urls: string[] = [];
    const client = createProjectMediaClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async (url: string) => {
        urls.push(url);
        return jsonResponse({
          files: [
            { name: "a.png", absolutePath: "D:\\ws\\a.png", mtimeMs: 1_760_000_000_000 },
            { name: "bad.png", absolutePath: "D:\\ws\\bad.png", mtimeMs: "不是数字" },
          ],
        });
      }) as unknown as typeof fetch,
    });

    const detailed = await client.scanMedia("D:\\ws");
    expect(urls[0]).toContain("&includeMtime=1");
    expect(detailed.files[0]).toEqual({
      name: "a.png",
      absolutePath: "D:\\ws\\a.png",
      mtimeMs: 1_760_000_000_000,
    });
    // 坏值不编假时间（该项只丢附加格，不丢整行）。
    expect(detailed.files[1]).toEqual({ name: "bad.png", absolutePath: "D:\\ws\\bad.png" });
  });

  it("P-408：mtimeMs 是 NaN/±Infinity 时丢掉附加格，不编假时间", async () => {
    // 直接给已 parse 的对象（不是 JSON 字符串）：NaN/Infinity 走不了 JSON.stringify，
    // 但 `typeof === "number"` 会让「只判类型」的实现把它们当合法时间。
    const client = createProjectMediaClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async () => ({
        ok: true,
        json: async () => ({
          files: [
            { name: "nan.png", absolutePath: "D:\\ws\\nan.png", mtimeMs: NaN },
            { name: "inf.png", absolutePath: "D:\\ws\\inf.png", mtimeMs: Infinity },
            {
              name: "ok.png",
              absolutePath: "D:\\ws\\ok.png",
              mtimeMs: 1_760_000_000_000,
            },
          ],
        }),
      })) as unknown as typeof fetch,
    });

    const result = await client.scanMedia("D:\\ws");
    expect(result.files).toEqual([
      { name: "nan.png", absolutePath: "D:\\ws\\nan.png" },
      { name: "inf.png", absolutePath: "D:\\ws\\inf.png" },
      {
        name: "ok.png",
        absolutePath: "D:\\ws\\ok.png",
        mtimeMs: 1_760_000_000_000,
      },
    ]);
  });

  it("缺 baseUrl ⇒ 构造期就抛（不许等到 JSON 解析失败才报）", () => {
    expect(() => createProjectMediaClient({ baseUrl: "" })).toThrow(/baseUrl is required/);
  });

  it("非 2xx ⇒ 抛（不静默回空）", async () => {
    const client = createProjectMediaClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async () => jsonResponse({}, 404)) as unknown as typeof fetch,
    });
    await expect(client.scanMedia("D:\\ws")).rejects.toThrow(/status 404/);
  });

  it("非 2xx 读后端 {code,message}：message 原话进错误（UI 才有原因可显示）", async () => {
    const client = createProjectMediaClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async () =>
        jsonResponse({ code: "SCAN_DENIED", message: "目录不在工作区内" }, 403),
      ) as unknown as typeof fetch,
    });
    await expect(client.scanMedia("D:\\ws")).rejects.toBeInstanceOf(ProjectMediaApiError);
    await expect(client.scanMedia("D:\\ws")).rejects.toMatchObject({
      status: 403,
      code: "SCAN_DENIED",
      message: "目录不在工作区内",
    });
  });

  it("回体不是对象 ／ files 不是数组 ⇒ 抛（「读不出来」不许伪装成「没有图」）", async () => {
    const notObject = createProjectMediaClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async () => jsonResponse("nope")) as unknown as typeof fetch,
    });
    await expect(notObject.scanMedia("D:\\ws")).rejects.toThrow(/not a JSON object/);
    const noArray = createProjectMediaClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async () => jsonResponse({ files: "nope" })) as unknown as typeof fetch,
    });
    await expect(noArray.scanMedia("D:\\ws")).rejects.toThrow(/no files array/);
  });

  it("行级清洗：认不出的行丢掉（缺字段／非字符串）", async () => {
    const client = createProjectMediaClient({
      baseUrl: "/canvas-api",
      fetchImpl: vi.fn(async () =>
        jsonResponse({
          files: [
            { name: "ok.png", absolutePath: "D:\\ws\\ok.png" },
            { name: "坏行（没路径）" },
            { name: 42, absolutePath: "D:\\ws\\x.png" },
            null,
          ],
        }),
      ) as unknown as typeof fetch,
    });
    const result = await client.scanMedia("D:\\ws");
    expect(result.files).toEqual([{ name: "ok.png", absolutePath: "D:\\ws\\ok.png" }]);
  });
});
