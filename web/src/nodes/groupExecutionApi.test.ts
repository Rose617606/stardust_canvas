/** 「跑这一组」客户端的单测 —— 契约来自后端 `POST /api/canvas/execute-group`
 * （`src/server/routers/generation.py` 的 `execute_group_route`）：
 *
 * - 入参 `{groupId}`（DTO 只有这一个键，多键回 400），头 `x-session-id`；
 * - **200 两条路**（noop / started）同形状出网，见 `ExecuteGroupResult`；
 * - 非 2xx 回 `{code, message}`；网络失败 status 0。
 *
 * 只把 `fetch` 换成假实现（网络边界），URL 拼接 / 请求体 / 错误解析照走真代码。
 */

import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { GATEWAY_PROXY_PATH } from "../canvas/constants";
import {
  CANVAS_SESSION_STORAGE_KEY,
  ExecuteGroupError,
  canvasSessionId,
  createExecuteGroupClient,
  type ExecuteGroupResult,
} from "./groupExecutionApi";

const BASE_URL = "http://127.0.0.1:8001";

/** started 那条路的真回执（键序照后端构造处 `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.run_layers`）。 */
const STARTED: ExecuteGroupResult = {
  executionId: "exec-1",
  totalLayers: 2,
  executableCount: 3,
  totalChildren: 5,
  skipped: { nonExecutableCount: 2 },
  message: "Group execution started (3 node(s) across 2 layer(s)).",
  noop: false,
};

const NOOP: ExecuteGroupResult = {
  executionId: "exec-2",
  totalLayers: 0,
  executableCount: 0,
  totalChildren: 0,
  skipped: { nonExecutableCount: 0 },
  message: "Group g1 is empty — nothing to execute.",
  noop: true,
};

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

interface Captured {
  url: string;
  init: RequestInit;
}

// Why 收工厂而不是收 Response：`Response` 的 body 只能读一次——同一个对象发给
// 两次调用，第二次 `.json()` 会抛（"body already read"），用例会假红。
function capturingFetch(makeResponse: () => Response): {
  fetchMock: Mock<typeof fetch>;
  calls: Captured[];
} {
  const calls: Captured[] = [];
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    calls.push({ url: String(input), init: init ?? {} });
    return makeResponse();
  });
  return { fetchMock, calls };
}

beforeEach(() => {
  window.sessionStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  // 缺省基址那两条用例 stub 了 `VITE_CANVAS_GATEWAY_URL`——不擦掉会漏给后面的文件。
  vi.unstubAllEnvs();
});

describe("createExecuteGroupClient", () => {
  it("started：POST 到 execute-group，body 只有 groupId，带 x-session-id 头", async () => {
    const { fetchMock, calls } = capturingFetch(() => jsonResponse(200, STARTED));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "sess-fixed",
      fetchImpl: fetchMock,
    });

    const result = await client.executeGroup("group-1");

    expect(result).toEqual(STARTED);
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(`${BASE_URL}/api/canvas/execute-group`);
    expect(calls[0].init.method).toBe("POST");
    const headers = calls[0].init.headers as Record<string, string>;
    expect(headers["Content-Type"]).toBe("application/json");
    expect(headers["x-session-id"]).toBe("sess-fixed");
    // ★ body 里**只有** groupId：后端 DTO 的未知键闸会回 400（`check_dto_gate`）。
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ groupId: "group-1" });
  });

  it("noop 也是 2xx：照常解析回执，不当失败", async () => {
    const { fetchMock } = capturingFetch(() => jsonResponse(200, NOOP));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    await expect(client.executeGroup("group-1")).resolves.toMatchObject({
      noop: true,
      executableCount: 0,
    });
  });

  it("未给 sessionId：自己取一个稳定的（同一个 client 两次调用同一个值）", async () => {
    const { fetchMock, calls } = capturingFetch(() => jsonResponse(200, NOOP));
    const client = createExecuteGroupClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    await client.executeGroup("group-1");
    await client.executeGroup("group-1");

    const first = (calls[0].init.headers as Record<string, string>)["x-session-id"];
    const second = (calls[1].init.headers as Record<string, string>)["x-session-id"];
    expect(first).toBeTruthy();
    expect(first).toBe(second);
    expect(first).toBe(canvasSessionId());
  });

  it("sessionStorage 里已有会话 id：直接沿用（同一标签页刷新不换身份）", async () => {
    // 模块里有进程内缓存，要验证"读存储"这一支必须先换一份模块。
    vi.resetModules();
    window.sessionStorage.setItem(CANVAS_SESSION_STORAGE_KEY, "seeded-session");
    const freshModule = await import("./groupExecutionApi");
    const { fetchMock, calls } = capturingFetch(() => jsonResponse(200, NOOP));

    const client = freshModule.createExecuteGroupClient({
      baseUrl: BASE_URL,
      fetchImpl: fetchMock,
    });
    await client.executeGroup("group-1");

    expect((calls[0].init.headers as Record<string, string>)["x-session-id"]).toBe("seeded-session");
  });

  it("存储不可用（无痕 / 被禁）：不抛，退化成一个当次加载有效的 id", async () => {
    vi.resetModules();
    const getItemSpy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("SecurityError: storage disabled");
    });
    const freshModule = await import("./groupExecutionApi");
    const { fetchMock, calls } = capturingFetch(() => jsonResponse(200, NOOP));

    const client = freshModule.createExecuteGroupClient({
      baseUrl: BASE_URL,
      fetchImpl: fetchMock,
    });
    await client.executeGroup("group-1");

    expect((calls[0].init.headers as Record<string, string>)["x-session-id"]).toMatch(/^canvas-web-/);
    getItemSpy.mockRestore();
  });

  it("400：抛 ExecuteGroupError，带状态码与后端业务码", async () => {
    const { fetchMock } = capturingFetch(() =>
      jsonResponse(400, { code: "INVALID_REQUEST", message: "Group node not found: g9" }),
    );
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = await client.executeGroup("g9").catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ExecuteGroupError);
    const typed = error as ExecuteGroupError;
    expect(typed.status).toBe(400);
    expect(typed.code).toBe("INVALID_REQUEST");
    expect(typed.message).toBe("Group node not found: g9");
  });

  it("非 2xx 且 body 不是 JSON：状态码不丢，措辞兜底", async () => {
    const { fetchMock } = capturingFetch(() => new Response("<html>502</html>", { status: 502 }));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = (await client.executeGroup("g1").catch((caught: unknown) => caught)) as ExecuteGroupError;

    expect(error).toBeInstanceOf(ExecuteGroupError);
    expect(error.status).toBe(502);
    expect(error.code).toBeUndefined();
    expect(error.message).toContain("502");
  });

  it("200 但 body 不是 JSON：不拿半个回执装成功", async () => {
    const { fetchMock } = capturingFetch(() => new Response("not json", { status: 200 }));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = (await client.executeGroup("g1").catch((caught: unknown) => caught)) as ExecuteGroupError;

    expect(error).toBeInstanceOf(ExecuteGroupError);
    expect(error.status).toBe(200);
    expect(error.message).toContain("not valid JSON");
  });

  it("200 但形状不对（缺 noop）：报形状不符，不猜", async () => {
    const { fetchMock } = capturingFetch(() => jsonResponse(200, { executionId: "exec-1" }));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = (await client.executeGroup("g1").catch((caught: unknown) => caught)) as ExecuteGroupError;

    expect(error).toBeInstanceOf(ExecuteGroupError);
    expect(error.message).toContain("shape mismatch");
  });

  // ── 缺省基址：`VITE_CANVAS_GATEWAY_URL` 的两支（其余用例一律显式注入 baseUrl）──

  it("未设 VITE_CANVAS_GATEWAY_URL：缺省基址落到同源 /canvas-api 代理", async () => {
    // Why 换模块：缺省基址是**模块级**常量，取一次就定死；要验它就得让模块重新求值。
    vi.resetModules();
    vi.stubEnv("VITE_CANVAS_GATEWAY_URL", "");
    const freshModule = await import("./groupExecutionApi");

    expect(freshModule.DEFAULT_EXECUTE_GROUP_BASE_URL).toBe(GATEWAY_PROXY_PATH);

    const { fetchMock, calls } = capturingFetch(() => jsonResponse(200, NOOP));
    const client = freshModule.createExecuteGroupClient({
      baseUrl: freshModule.DEFAULT_EXECUTE_GROUP_BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });
    await client.executeGroup("g1");

    // 代理会剥掉前缀（`vite.config.ts:14-20`），所以出网就是这条相对路径。
    expect(calls[0].url).toBe(`${GATEWAY_PROXY_PATH}/api/canvas/execute-group`);
  });

  it("设了 VITE_CANVAS_GATEWAY_URL：缺省基址就是它（不再走同源代理）", async () => {
    vi.resetModules();
    vi.stubEnv("VITE_CANVAS_GATEWAY_URL", "http://127.0.0.1:9001");
    const freshModule = await import("./groupExecutionApi");

    expect(freshModule.DEFAULT_EXECUTE_GROUP_BASE_URL).toBe("http://127.0.0.1:9001");
  });

  it("200 但缺计数字段：**照收**——要不要为它报警是渲染层的决定（见 GroupNode 的三条用例）", async () => {
    const countLess = { executionId: "exec-9", message: "started", noop: false };
    const { fetchMock } = capturingFetch(() => jsonResponse(200, countLess));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    await expect(client.executeGroup("g1")).resolves.toMatchObject({
      noop: false,
      executionId: "exec-9",
    });
  });

  it("空 groupId：一次往返都不发（后端必回 400）", async () => {
    const { fetchMock } = capturingFetch(() => jsonResponse(200, NOOP));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = (await client.executeGroup("").catch((caught: unknown) => caught)) as ExecuteGroupError;

    expect(error).toBeInstanceOf(ExecuteGroupError);
    expect(error.status).toBe(0);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("网络层失败：包成 status 0，原因带在消息里（不静默）", async () => {
    const fetchMock = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = (await client.executeGroup("g1").catch((caught: unknown) => caught)) as ExecuteGroupError;

    expect(error).toBeInstanceOf(ExecuteGroupError);
    expect(error.status).toBe(0);
    expect(error.message).toContain("Failed to fetch");
  });

  it("缺 baseUrl：构造期就抛（别等到拼出坏 URL 才报网络错）", () => {
    expect(() => createExecuteGroupClient({ baseUrl: "" })).toThrow(/baseUrl/);
  });
});

// ── P-04：按 executionId 查组状态（我方自定只读口）────────────────────
//
// 200 = `{status, completed, failed, pending, error_message}` 恰五键；
// `error_message`：成功/在途 null，失败/崩溃是 `task:completed` 那句原话（P-232b）；
// 旧服务缺这一键 ⇒ 按 null 兼容（不把旧服务判成形状破裂）。
// 404/410 = `{status:"unknown"}`（**不是异常、更不是 done**）；
// 5xx/网络失败 = 抛 `ExecuteGroupError`（由 UI 做有限重试）。

describe("getExecutionStatus", () => {
  const RUNNING = {
    status: "running",
    completed: 1,
    failed: 0,
    pending: 2,
    error_message: null,
  };

  it("GET 到 execute-group/{id}/status；id 走 encodeURIComponent，带 x-session-id", async () => {
    const { fetchMock, calls } = capturingFetch(() => jsonResponse(200, RUNNING));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "sess-fixed",
      fetchImpl: fetchMock,
    });

    await client.getExecutionStatus("exec/with space");

    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(
      `${BASE_URL}/api/canvas/execute-group/exec%2Fwith%20space/status`,
    );
    expect(calls[0].init.method).toBe("GET");
    const headers = calls[0].init.headers as Record<string, string>;
    expect(headers["x-session-id"]).toBe("sess-fixed");
    // 只读口：不带 body。
    expect(calls[0].init.body).toBeUndefined();
  });

  it("200 running：五键原样回", async () => {
    const { fetchMock } = capturingFetch(() => jsonResponse(200, RUNNING));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    await expect(client.getExecutionStatus("exec-1")).resolves.toEqual(RUNNING);
  });

  it("200 succeeded / failed：终态原样回（失败带原话）", async () => {
    for (const body of [
      { status: "succeeded", completed: 3, failed: 0, pending: 0, error_message: null },
      {
        status: "failed",
        completed: 1,
        failed: 2,
        pending: 0,
        error_message: "2 node(s) failed: n1 (boom); n2 (bust)",
      },
    ]) {
      const { fetchMock } = capturingFetch(() => jsonResponse(200, body));
      const client = createExecuteGroupClient({
        baseUrl: BASE_URL,
        sessionId: "s",
        fetchImpl: fetchMock,
      });
      await expect(client.getExecutionStatus("exec-1")).resolves.toEqual(body);
    }
  });

  it("200 失败带 error_message：原话逐字回（P-232c 的输入）", async () => {
    const FAILED = {
      status: "failed",
      completed: 0,
      failed: 1,
      pending: 0,
      error_message: "1 node(s) failed: card-7 (workflow-unusable: no image_paths slot)",
    };
    const { fetchMock } = capturingFetch(() => jsonResponse(200, FAILED));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    await expect(client.getExecutionStatus("exec-1")).resolves.toEqual(FAILED);
  });

  it("200 缺 error_message（旧服务四键）：按 null 兼容，不判形状破裂", async () => {
    const OLD_SERVICE = { status: "failed", completed: 0, failed: 1, pending: 0 };
    const { fetchMock } = capturingFetch(() => jsonResponse(200, OLD_SERVICE));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    await expect(client.getExecutionStatus("exec-1")).resolves.toEqual({
      ...OLD_SERVICE,
      error_message: null,
    });
  });

  it("200 error_message 类型不对（数字/对象）：形状不符 ⇒ 抛", async () => {
    for (const bad of [42, { message: "boom" }, ["boom"]]) {
      const { fetchMock } = capturingFetch(() =>
        jsonResponse(200, {
          status: "failed",
          completed: 0,
          failed: 1,
          pending: 0,
          error_message: bad,
        }),
      );
      const client = createExecuteGroupClient({
        baseUrl: BASE_URL,
        sessionId: "s",
        fetchImpl: fetchMock,
      });
      await expect(client.getExecutionStatus("exec-1")).rejects.toThrow(/shape mismatch/);
    }
  });

  it("200 缺计数：形状不符 ⇒ 抛（不拿 0 猜）", async () => {
    const { fetchMock } = capturingFetch(() =>
      jsonResponse(200, { status: "succeeded", completed: 1 }),
    );
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = (await client
      .getExecutionStatus("exec-1")
      .catch((caught: unknown) => caught)) as ExecuteGroupError;
    expect(error).toBeInstanceOf(ExecuteGroupError);
    expect(error.message).toContain("shape mismatch");
  });

  it("200 status 不在三值里：形状不符 ⇒ 抛（不把未知当 done）", async () => {
    const { fetchMock } = capturingFetch(() =>
      jsonResponse(200, { status: "done", completed: 1, failed: 0, pending: 0 }),
    );
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    await expect(client.getExecutionStatus("exec-1")).rejects.toThrow(/shape mismatch/);
  });

  it("404 ⇒ {status:'unknown'}（查不到是合法答案，不是 done、也不抛）", async () => {
    const { fetchMock } = capturingFetch(() =>
      jsonResponse(404, {
        code: "EXECUTION_NOT_FOUND",
        message: "group execution status is unknown (execution not found or expired)",
        retryable: false,
      }),
    );
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    await expect(client.getExecutionStatus("gone-1")).resolves.toEqual({
      status: "unknown",
    });
  });

  it("410 同样 ⇒ {status:'unknown'}", async () => {
    const { fetchMock } = capturingFetch(() =>
      jsonResponse(410, { code: "EXECUTION_NOT_FOUND", message: "gone", retryable: false }),
    );
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    await expect(client.getExecutionStatus("gone-1")).resolves.toEqual({
      status: "unknown",
    });
  });

  it("5xx ⇒ 抛 ExecuteGroupError（状态码与 retryable 都保留，交给 UI 有限重试）", async () => {
    const { fetchMock } = capturingFetch(() =>
      jsonResponse(503, { code: "SERVICE_UNAVAILABLE", message: "busy", retryable: true }),
    );
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = (await client
      .getExecutionStatus("exec-1")
      .catch((caught: unknown) => caught)) as ExecuteGroupError;
    expect(error).toBeInstanceOf(ExecuteGroupError);
    expect(error.status).toBe(503);
    expect(error.code).toBe("SERVICE_UNAVAILABLE");
    expect(error.retryable).toBe(true);
  });

  it("网络层失败 ⇒ status 0", async () => {
    const fetchMock = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = (await client
      .getExecutionStatus("exec-1")
      .catch((caught: unknown) => caught)) as ExecuteGroupError;
    expect(error.status).toBe(0);
    expect(error.message).toContain("Failed to fetch");
  });

  it("空 executionId：一次往返都不发", async () => {
    const { fetchMock } = capturingFetch(() => jsonResponse(200, RUNNING));
    const client = createExecuteGroupClient({
      baseUrl: BASE_URL,
      sessionId: "s",
      fetchImpl: fetchMock,
    });

    const error = (await client
      .getExecutionStatus("")
      .catch((caught: unknown) => caught)) as ExecuteGroupError;
    expect(error).toBeInstanceOf(ExecuteGroupError);
    expect(error.status).toBe(0);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
