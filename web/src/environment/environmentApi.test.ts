/** R3「环境」客户端（B65）—— 请求形状、回体白名单、两层失败逐条钉死。
 *
 * 期望值出处＝`environmentApi.ts` 的实现契约（2026-10-20 R6）：
 * - 形状 B：`fetchImpl(`${baseUrl}${ENVIRONMENT_API_PATH}`, { method: "GET", signal })`；
 * - 200 的四格对象才收；缺键／类型不对一律 `EnvironmentApiError`（半份报告不往下传）；
 * - 200 的 `ok:false` 是**正常回体**（探针缺项），不抛；
 * - 非 2xx 读 `{code,message}`；网络失败／超时包成 `status:0`；
 * - 字段白名单：只回 `ok/detail/hint/base_url/base_url_configured/path/total_gb/required_gb`，
 *   后端多给的键不上屏。
 */

import { describe, expect, it, vi } from "vitest";

import {
  EnvironmentApiError,
  createEnvironmentClient,
  parseEnvironmentReport,
} from "./environmentApi";
import { ENVIRONMENT_REQUEST_TIMEOUT_MS } from "./environmentConstants";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function reportPayload() {
  return {
    ok: false,
    comfyui: {
      ok: false,
      detail: "ComfyUI 未响应",
      hint: "先启动 ComfyUI，再点「重新检查」",
      base_url: "http://127.0.0.1:6006",
      base_url_configured: false,
    },
    gpu: { ok: true, detail: "NVIDIA RTX 5090", hint: null },
    vram: { ok: false, detail: "显存 16 GB", hint: "本地轨至少需要 24 GB", total_gb: 16, required_gb: 24 },
    ffmpeg: { ok: true, detail: "ffmpeg 可用", hint: null, path: "C:/apps/ffmpeg.exe" },
  };
}

describe("environmentApi：请求纪律", () => {
  it("GET {baseUrl}/api/environment，带 AbortSignal；不带查询串/请求体", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, reportPayload()));
    const client = createEnvironmentClient({ baseUrl: "http://gw", fetchImpl });
    await client.getReport();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/environment");
    expect(init.method).toBe("GET");
    expect(init.signal).toBeInstanceOf(AbortSignal);
    expect(init.body).toBeUndefined();
  });

  it("构造期校验：baseUrl 必填、timeoutMs 必须是正数", () => {
    expect(() => createEnvironmentClient({ baseUrl: "" })).toThrow("baseUrl is required");
    expect(() =>
      createEnvironmentClient({ baseUrl: "http://gw", timeoutMs: 0 }),
    ).toThrow("timeoutMs must be a positive number");
    expect(ENVIRONMENT_REQUEST_TIMEOUT_MS).toBe(20_000);
  });

  it("网络失败包成 status:0，原话保留（不静默）", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("socket down");
    });
    const client = createEnvironmentClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.getReport().catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(EnvironmentApiError);
    expect(failure).toMatchObject({
      status: 0,
      message: "environment request failed: socket down",
    });
  });

  it("超时主动中断并包成 status:0（不把用户留在「正在自检」）", async () => {
    const fetchImpl = vi.fn(
      (_url: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(new Error("aborted")));
        }),
    );
    const client = createEnvironmentClient({
      baseUrl: "http://gw",
      fetchImpl: fetchImpl as unknown as typeof fetch,
      timeoutMs: 10,
    });
    const failure = await client.getReport().catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(EnvironmentApiError);
    expect(failure).toMatchObject({
      status: 0,
      message: "environment request timed out after 10 ms",
    });
  });
});

describe("environmentApi：回体与白名单", () => {
  it("200 的 ok:false 是正常回体（探针缺项），四格原样返回", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, reportPayload()));
    const client = createEnvironmentClient({ baseUrl: "http://gw", fetchImpl });
    const report = await client.getReport();
    expect(report.ok).toBe(false);
    expect(report.comfyui).toEqual({
      ok: false,
      detail: "ComfyUI 未响应",
      hint: "先启动 ComfyUI，再点「重新检查」",
      base_url: "http://127.0.0.1:6006",
      base_url_configured: false,
    });
    expect(report.vram.total_gb).toBe(16);
    expect(report.vram.required_gb).toBe(24);
    expect(report.ffmpeg.path).toBe("C:/apps/ffmpeg.exe");

    // 后端契约里两处可空：拿不到显存时 total_gb=null；没解析到 ffmpeg 时 path=null。
    const nullable = parseEnvironmentReport({
      ...reportPayload(),
      vram: { ...reportPayload().vram, total_gb: null },
      ffmpeg: { ...reportPayload().ffmpeg, path: null },
    });
    expect(nullable.vram.total_gb).toBeNull();
    expect(nullable.ffmpeg.path).toBeNull();
  });

  it("字段白名单：只收四格允许键，后端多给的 token/secret 不上屏", () => {
    const payload = {
      ...reportPayload(),
      token: "SECRET-TOP",
      comfyui: { ...reportPayload().comfyui, token: "SECRET-COMFY" },
      gpu: { ...reportPayload().gpu, secret: "SECRET-GPU" },
      vram: { ...reportPayload().vram, credential: "SECRET-VRAM" },
      ffmpeg: { ...reportPayload().ffmpeg, password: "SECRET-FFMPEG" },
    };
    const parsed = parseEnvironmentReport(payload);
    expect(Object.keys(parsed).sort()).toEqual(["comfyui", "ffmpeg", "gpu", "ok", "vram"]);
    expect(Object.keys(parsed.comfyui).sort()).toEqual([
      "base_url",
      "base_url_configured",
      "detail",
      "hint",
      "ok",
    ]);
    expect(Object.keys(parsed.gpu).sort()).toEqual(["detail", "hint", "ok"]);
    expect(Object.keys(parsed.vram).sort()).toEqual([
      "detail",
      "hint",
      "ok",
      "required_gb",
      "total_gb",
    ]);
    expect(Object.keys(parsed.ffmpeg).sort()).toEqual(["detail", "hint", "ok", "path"]);
    expect(JSON.stringify(parsed)).not.toContain("SECRET");
  });

  it("P-362：base_url_configured 透传 false/true；非布尔响亮抛", () => {
    const base = reportPayload();
    expect(parseEnvironmentReport(base).comfyui.base_url_configured).toBe(false);
    expect(
      parseEnvironmentReport({
        ...base,
        comfyui: { ...base.comfyui, base_url_configured: true },
      }).comfyui.base_url_configured,
    ).toBe(true);
    expect(() =>
      parseEnvironmentReport({
        ...base,
        comfyui: { ...base.comfyui, base_url_configured: "yes" },
      }),
    ).toThrow("environment.comfyui.base_url_configured must be a boolean");
  });

  it("缺整格／缺键／类型不对：响亮抛，不塞半份报告", () => {
    const missingVram = { ...reportPayload() } as Record<string, unknown>;
    delete missingVram.vram;
    expect(() => parseEnvironmentReport(missingVram)).toThrow(
      "environment.vram is not a JSON object",
    );
    expect(() => parseEnvironmentReport({ ...reportPayload(), ok: "yes" })).toThrow(
      "environment.ok must be a boolean",
    );
    expect(() =>
      parseEnvironmentReport({
        ...reportPayload(),
        vram: { ...reportPayload().vram, total_gb: "16" },
      }),
    ).toThrow("environment.vram.total_gb must be a number or null");
  });

  it("200 但不是 JSON：按形状错误抛（不是静默空报告）", async () => {
    const fetchImpl = vi.fn(async () => new Response("not-json", { status: 200 }));
    const client = createEnvironmentClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.getReport()).rejects.toThrow(
      "environment response is not a JSON object",
    );
  });
});

describe("environmentApi：非 2xx 错误面", () => {
  it("500 读 {code,message}：状态/码/原话都进 EnvironmentApiError", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(500, { code: "INTERNAL_ERROR", message: "probe assembly error" }),
    );
    const client = createEnvironmentClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.getReport().catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(EnvironmentApiError);
    expect(failure).toMatchObject({
      status: 500,
      code: "INTERNAL_ERROR",
      message: "probe assembly error",
    });
  });

  it("非 2xx 且回体不是 JSON：用默认句（带 HTTP 状态），code 缺省", async () => {
    const fetchImpl = vi.fn(async () => new Response("upstream down", { status: 503 }));
    const client = createEnvironmentClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.getReport().catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(EnvironmentApiError);
    expect(failure).toMatchObject({
      status: 503,
      code: undefined,
      message: "environment request failed with HTTP 503",
    });
  });
});
