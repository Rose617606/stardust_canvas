/** S 族「杂项」客户端 —— 行为逐条钉死；期望值出处＝后端实读（`misc_ops.py`）或压缩归档实读（`B:` 行）。
 *
 * | 本件钉的格 | 出处 |
 * |---|---|
 * | heic 请求：`POST` ＋ `?filename=` ＋ `application/octet-stream` | `createHeicPreviewObjectUrl`（实读） |
 * | heic 非 HEIC 名**不发请求** | `if (!isHeicFilename(filename)) return null;`（实读） |
 * | heic 一切失败吞成"没预览"（`catch { return null }` 的同格语义）——本件落成带原话的 `{ok:false}`（登记） | |
 * | i18n 体＝`{lang}`、回体 `{ok,lang}`（200） | 后端 `src/canvas/misc_ops.py` 的 `i18n_set_lang` |
 * | yt-dlp 体＝请求键原样、回体 `{ok,type,metadata|error}`（**失败也是 2xx**） | 后端 `src/canvas/misc_ops.py` 的 `WebMedia.execute` |
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import { MiscApiError, createMiscClient } from "./miscApi";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function jsonResponse(status: number, payload: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => payload,
  } as unknown as Response;
}

function blobResponse(status: number, blob: Blob): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    blob: async () => blob,
    json: async () => undefined,
  } as unknown as Response;
}

function stubCreateObjectURL(url: string) {
  const spy = vi.fn(() => url);
  (URL as unknown as { createObjectURL: unknown }).createObjectURL = spy;
  (URL as unknown as { revokeObjectURL: unknown }).revokeObjectURL = vi.fn();
  return spy;
}

describe("MiscClient：语言（POST /api/i18n/lang）", () => {
  it("体＝{lang}，POST；200 ⇒ {ok,lang} 原样回", async () => {
    const fetchImpl = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse(200, { ok: true, lang: "zh-Hans" }),
    );
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    const result = await client.setLanguage("zh-Hans");
    expect(result).toEqual({ ok: true, lang: "zh-Hans" });
    const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://gw/api/i18n/lang");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ lang: "zh-Hans" });
  });

  it("400 两键信封 ⇒ 抛 MiscApiError（带 code 与原话）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(400, { code: "INVALID_JSON", message: "bad" }),
    );
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    await expect(client.setLanguage("en")).rejects.toBeInstanceOf(MiscApiError);
    await expect(client.setLanguage("en")).rejects.toMatchObject({ status: 400, code: "INVALID_JSON" });
  });
});

describe("MiscClient：HEIC 预览（POST /api/media/heic-preview）", () => {
  it("非 HEIC 文件名 ⇒ 不发请求、回守门第一句", async () => {
    const fetchImpl = vi.fn();
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    const result = await client.previewHeic("photo.jpg", new ArrayBuffer(4));
    expect(fetchImpl).not.toHaveBeenCalled();
    expect(result).toEqual({ ok: false, message: "只能转换 HEIC/HEIF 格式的文件" });
  });

  it("成功：POST 原始字节（octet-stream）＋`?filename=` 编码；blob ⇒ object URL", async () => {
    const createObjectURL = stubCreateObjectURL("blob:heic-1");
    const blob = new Blob([new Uint8Array([1, 2, 3])], { type: "image/jpeg" });
    const fetchImpl = vi.fn(async (_url: string, _init?: RequestInit) => blobResponse(201, blob));
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    const bytes = new Uint8Array([9, 8, 7]).buffer;
    const result = await client.previewHeic("图.heic", bytes);
    expect(result).toEqual({ ok: true, url: "blob:heic-1" });
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://gw/api/media/heic-preview?filename=%E5%9B%BE.heic");
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/octet-stream");
    expect(init.body).toBe(bytes);
  });

  it("500 四级链全灭 ⇒ {ok:false} 带服务端原话（不抛、不建 object URL）", async () => {
    const createObjectURL = stubCreateObjectURL("blob:never");
    const fetchImpl = vi.fn(async () =>
      jsonResponse(500, {
        code: "INTERNAL_ERROR",
        message: "HEIC conversion failed: sharp: …",
      }),
    );
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    const result = await client.previewHeic("a.heic", new ArrayBuffer(2));
    expect(result).toEqual({ ok: false, message: "HEIC conversion failed: sharp: …" });
    expect(createObjectURL).not.toHaveBeenCalled();
  });

  it("网络层炸 ⇒ {ok:false}（`catch { return null }` 的同格语义）", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("network down");
    });
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    const result = await client.previewHeic("a.heic", new ArrayBuffer(2));
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.message).toContain("network down");
  });
});

describe("MiscClient：网页媒体（POST /api/web-media/yt-dlp）", () => {
  it("体＝请求键原样（只发给了的键），POST；201 成功体原样回", async () => {
    const fetchImpl = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse(201, { ok: true, type: "inspect", metadata: { id: "x", title: "t" } }),
    );
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    const request = { type: "inspect" as const, url: "https://example.com/v" };
    const result = await client.webMedia(request);
    expect(result.ok).toBe(true);
    expect(result.metadata).toEqual({ id: "x", title: "t" });
    const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://gw/api/web-media/yt-dlp");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual(request);
  });

  it("失败体（仍是 2xx，`{ok:false,error}`）原样回——不当异常", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { ok: false, type: "inspect", error: "yt-dlp download failed: HTTP 404" }),
    );
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    const result = await client.webMedia({ type: "inspect", url: "https://example.com/v" });
    expect(result.ok).toBe(false);
    expect(result.error).toBe("yt-dlp download failed: HTTP 404");
  });

  it("非 2xx（如 413 体上限）⇒ 抛 MiscApiError", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(413, { code: "PAYLOAD_TOO_LARGE", message: "too big" }),
    );
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    await expect(
      client.webMedia({ type: "inspect", url: "https://example.com/v" }),
    ).rejects.toMatchObject({ status: 413, code: "PAYLOAD_TOO_LARGE" });
  });

  it("回体不是对象 ⇒ 抛（不许静默给个空壳）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, "not-an-object"));
    const client = createMiscClient({ baseUrl: "http://gw", fetchImpl: fetchImpl as unknown as typeof fetch });
    await expect(
      client.webMedia({ type: "inspect", url: "https://example.com/v" }),
    ).rejects.toBeInstanceOf(MiscApiError);
  });

  it("baseUrl 缺失 ⇒ 构造期抛（先例＝VoiceClient 同款防御）", () => {
    expect(() => createMiscClient({ baseUrl: "" })).toThrow();
  });
});

describe("MiscClient：解构安全（previewHeic 单独传走后仍可调用）", () => {
  it("解构出的 previewHeic 用真客户端发请求并解出对象 URL（不丢 this）", async () => {
    const createObjectURL = stubCreateObjectURL("blob:destructured-heic");
    const heicFile = new File([new Uint8Array([1, 2, 3])], "photo.heic", {
      type: "image/heic",
    });
    const fetchImpl = vi.fn(async (_url: string, _init?: RequestInit) =>
      blobResponse(201, new Blob([new Uint8Array([4, 5])], { type: "image/jpeg" })),
    );
    // 真客户端 + 解构：原型方法在此形态下会丢 this，请求根本发不出去。
    const { previewHeic } = createMiscClient({
      baseUrl: "http://gw",
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    const result = await previewHeic(heicFile.name, heicFile);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(result).toEqual({ ok: true, url: "blob:destructured-heic" });
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    const [url, init] = fetchImpl.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://gw/api/media/heic-preview?filename=photo.heic");
    expect(init.method).toBe("POST");
  });
});
