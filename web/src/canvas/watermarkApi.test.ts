/** 水印配置客户端（A11 · R 族第 5 条口）—— 路径/方法/体/回体逐条钉死。
 *
 * 期望值出处＝**两处实读**：
 * ① 我方后端 `src/server/routers/watermark_config.py`（`:106` 装饰器；`:107-124` 处理函数）；
 * ② 那两处调用点——桌面端主进程（打包产物中按函数名可搜）：
 *    `broadcastWatermarkEnabled`（用户拨开关时推）与
 *    同名推送的另一处（网关起来时把落盘值推一次）；
 *    控制器 （`@HttpCode(200)`，体 `{enabled}` 整包宽收）。
 *
 * ★ 体**宽收**（`@Body()` 无 DTO）——多带的键不会被 400 拒；
 * 但本客户端**只发 `enabled` 这一个键**（照主进程那两处逐字 `JSON.stringify({ enabled })`）。
 */

import { describe, expect, it, vi } from "vitest";

import { WatermarkApiError, createWatermarkClient } from "./watermarkApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("watermarkApi：一条口逐条", () => {
  it("关：POST /api/watermark/config，体仅 {enabled:false}，回体 {ok,enabled} 照读", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true, enabled: false }));
    const client = createWatermarkClient({ baseUrl: "http://gw", fetchImpl });

    const result = await client.setWatermarkEnabled(false);

    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/watermark/config");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ enabled: false });
    expect(result).toEqual({ ok: true, enabled: false });
  });

  it("开：体 {enabled:true}（主进程逐字 `JSON.stringify({ enabled: watermarkEnabled })`）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true, enabled: true }));
    const client = createWatermarkClient({ baseUrl: "http://gw", fetchImpl });

    const result = await client.setWatermarkEnabled(true);

    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ enabled: true });
    // ★ 200 不是 201——显式 `@HttpCode(200)`。
    expect(result.enabled).toBe(true);
  });

  it("非 2xx ⇒ WatermarkApiError（带码与原句）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(400, { code: "INVALID_JSON", message: "invalid json body" }),
    );
    const client = createWatermarkClient({ baseUrl: "http://gw", fetchImpl });

    const failure = await client.setWatermarkEnabled(true).catch((e: unknown) => e);

    expect(failure).toBeInstanceOf(WatermarkApiError);
    expect((failure as WatermarkApiError).status).toBe(400);
    expect((failure as WatermarkApiError).code).toBe("INVALID_JSON");
  });

  it("网络层直接抛 ⇒ 包成 status 0，不静默", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const client = createWatermarkClient({ baseUrl: "http://gw", fetchImpl });

    const failure = await client.setWatermarkEnabled(false).catch((e: unknown) => e);

    expect((failure as WatermarkApiError).status).toBe(0);
    expect((failure as WatermarkApiError).message).toContain("Failed to fetch");
  });

  it("baseUrl 缺失 ⇒ 构造期就炸", () => {
    expect(() => createWatermarkClient({ baseUrl: "" })).toThrow(/baseUrl is required/);
  });
});
