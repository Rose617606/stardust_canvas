/** 诊断包出口的传输面单测（2026-10-17 前端按钮包）。
 *
 * 契约从哪来（**后端这条路由已经收官**，不是我们自造的）：
 * - 路由 `src/server/routers/diagnostics.py` 的 `create_diagnostics_bundle`
 *   （`POST /api/diagnostics/bundle`，200；出网三键 `bundle_path` / `bytes` / `created_at`）；
 * - 非 2xx 一律 `{code, message}`（`src/server/http_errors.py::error_response`）；
 *   网络层失败 status 0（与 `web/src/api/groupApi.ts` 同款）。
 *
 * 只把 `fetch` 换成假实现（网络边界），URL 拼接 / 回执形状闸 / snake_case→camelCase
 * 转换 / 错误解析照走真代码。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GATEWAY_PROXY_PATH } from "../canvas/constants";
import {
  DIAGNOSTICS_BUNDLE_PATH,
  DiagnosticsApiError,
  requestDiagnosticsBundle,
} from "./diagnosticsApi";

const EXPECTED_URL = `${GATEWAY_PROXY_PATH}${DIAGNOSTICS_BUNDLE_PATH}`;
const BUNDLE_PATH = "C:\\Users\\tester\\AppData\\Roaming\\Stardust\\diagnostics\\bundle-1.zip";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

describe("requestDiagnosticsBundle", () => {
  it("路径常量与后端 `diagnostics.py::DIAGNOSTICS_BUNDLE_PATH` 逐字同值", () => {
    expect(DIAGNOSTICS_BUNDLE_PATH).toBe("/api/diagnostics/bundle");
    expect(EXPECTED_URL).toBe("/canvas-api/api/diagnostics/bundle");
  });

  it("POST 这条路由、无请求体；回执 snake_case 转 camelCase", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, {
        bundle_path: BUNDLE_PATH,
        bytes: 2048,
        created_at: "2026-10-17T12:34:56Z",
      }),
    );

    const result = await requestDiagnosticsBundle();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(EXPECTED_URL);
    expect(init.method).toBe("POST");
    // 后端"一个参数都不读"（落点不可被请求方影响）⇒ 本模块也不许带 body。
    expect(init.body).toBeUndefined();
    expect(result).toEqual({
      bundlePath: BUNDLE_PATH,
      bytes: 2048,
      createdAt: "2026-10-17T12:34:56Z",
    });
    // 内存形状里不许留着 snake_case 的键（渗进组件就会有人读错）。
    expect(result).not.toHaveProperty("bundle_path");
    expect(result).not.toHaveProperty("created_at");
  });

  it("非 2xx：抛 DiagnosticsApiError，status / code / message 三格都带出来", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(500, {
        code: "DIAGNOSTICS_BUNDLE_FAILED",
        message: "打包失败：日志目录不可写",
      }),
    );

    await expect(requestDiagnosticsBundle()).rejects.toMatchObject({
      name: "DiagnosticsApiError",
      status: 500,
      code: "DIAGNOSTICS_BUNDLE_FAILED",
      message: "打包失败：日志目录不可写",
    });
  });

  it("错误体解不出来：只报状态码，不掩盖状态", async () => {
    fetchMock.mockResolvedValue(new Response("not json", { status: 503 }));

    await expect(requestDiagnosticsBundle()).rejects.toMatchObject({
      status: 503,
      code: undefined,
      message: "export diagnostics bundle failed with status 503",
    });
  });

  it("网络层失败：包成 status 0（不静默）", async () => {
    fetchMock.mockRejectedValue(new Error("Failed to fetch"));

    const failure = await requestDiagnosticsBundle().catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(DiagnosticsApiError);
    expect((failure as DiagnosticsApiError).status).toBe(0);
    expect((failure as DiagnosticsApiError).message).toContain("Failed to fetch");
  });

  it("2xx 但回执缺键 / 类型不对：契约破裂，抛错（不拿半个回执当成功）", async () => {
    fetchMock.mockResolvedValue(
      // `bytes` 是字符串 —— 后端出网是数字，这是形状破裂。
      jsonResponse(200, { bundle_path: BUNDLE_PATH, bytes: "2048", created_at: "2026-10-17T12:34:56Z" }),
    );

    await expect(requestDiagnosticsBundle()).rejects.toBeInstanceOf(DiagnosticsApiError);
  });
});
