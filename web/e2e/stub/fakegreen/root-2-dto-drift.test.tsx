/**
 * 回归钉 · 根因 ②「前端 DTO 文案/码与后端漂移」—— 5 条（4 条文案 ＋ 1 条码）。
 *
 * ## 依据（逐字来自审计报告）
 * 替身一致性扫描报告（2026-10-17，不入本仓）§5.2 根因表：
 * > 「前端 DTO 文案/码与后端漂移｜**5**｜4 条文案＋1 条码（`ASSET_NOT_TRACKED`）」
 *
 * 代表条目（§4.1，逐字）：
 * - A-8：「`web/src/upload/canvasMediaNodeApi.test.ts:111`｜404 `{code:"ASSET_NOT_FOUND"}`｜
 *   media-node 按**路径**查 ⇒ **404 `ASSET_NOT_TRACKED`**（`src/canvas/service.py` 的
 *   `AssetNotTrackedError`；`src/server/app.py` 的 `map_error_to_http`）；`ASSET_NOT_FOUND`
 *   是 add-node 按 id 查那条」——**咬**（测试断言 `code`）。
 * - A-9：「`web/src/upload/uploadApi.test.ts:340`｜400 message `"urls must not be empty"`｜
 *   真文案 `"urls should not be empty"`（`src/server/routers/upload_import.py` 的
 *   `SHOULD_NOT_BE_EMPTY_MESSAGE` ＋ 字段名 `urls`）」——**咬**（断言 message）。
 * - A-10：「`web/src/canvas/createTextNodeApi.test.ts:65`｜400 message
 *   `"content must not be empty"`｜真文案 `"content must be a non-empty string"`
 *   （`src/server/app.py` 的 `TEXT_CONTENT_REQUIRED_MESSAGE`）」——**咬**。
 * - A-11：「`web/src/canvas/generationTaskApi.test.ts:257`｜400 message
 *   `"modelId must not be empty"`｜真文案 `"modelId must be a non-empty string"`
 *   （`src/server/routers/generation.py` 的 `MODEL_ID_REQUIRED_MESSAGE`）」——**咬**。
 * - A-12：「`web/src/generation/generationApi.test.ts:242`｜400 message
 *   `"prompt should not be empty"`｜真文案 `"prompt must be a non-empty string"`
 *   （`src/server/routers/generation.py` 的 `PROMPT_REQUIRED_MESSAGE`）」——**咬**。
 *
 * ## 这条钉补的是哪一格
 * 这 5 条的客户端都是**透传 `{code, message}`**（不自己造句）——所以测试绿不绿，
 * 全看**替身喂的是哪一句**。旧替身喂的是漂移文案，测试再把漂移文案断言成"契约"。
 * 本钉把 5 个替身全部换成**后端逐字文案/码**，并断言客户端原样带出；
 * 同时逐条断言**不等于旧漂移值**——旧写法（把漂移文案当契约）改回来时当场红。
 *
 * ## 三断言（每条 drift case 都过一遍）
 * ① 点得到/可调用 —— 对应客户端方法可调用并真的发请求。
 * ② 请求对 —— URL／方法／body 关键键与真实路由一致。
 * ③ 结果可见/该红的形状 —— 抛错对象的 `status`／`code`／`message` 逐字等于真服务值，
 *    且**不等于**旧漂移值。
 *
 * 覆盖面：5 条 DTO 漂移的**响应侧读取**（客户端不吞码、不改写 message）。
 * 不覆盖面：后端实现本身；请求侧别的假绿（见《报告-前端断言假绿候选》R/L 两根因，
 *   不属本根因，未在此重复）。
 *
 * ## 有牙记录（刀）
 * 刀（中·改 mock 返回）：把 A-9 的响应体 message 改回旧漂移文案 `"urls must not be empty"`
 *   ⇒ 该 case 的 `message` 断言红（逐字不等于真文案）；其余 4 case 仍绿。
 *   日志与恢复 sha256 见回传消息。
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { createTextNodeViaApi } from "@/canvas/createTextNodeApi";
import {
  createGenerationTaskClient,
  type WorkflowOption,
} from "@/canvas/generationTaskApi";
import { createGenerationClient } from "@/generation/generationApi";
import { createMediaNodeClient } from "@/upload/canvasMediaNodeApi";
import { createUploadClient } from "@/upload/uploadApi";

const BASE_URL = "http://gateway.test";

/** 五条客户端错误的公共可读面（类名各不相同，读的都是这三格）。 */
interface WireErrorShape {
  status?: unknown;
  code?: unknown;
  message?: unknown;
}

interface DriftCase {
  readonly id: string;
  readonly real: { readonly status: number; readonly code: string; readonly message: string };
  /** 旧替身里那个**漂移值**——本钉显式断言结果不等于它。 */
  readonly drifted: { readonly code?: string; readonly message: string };
  readonly method: string;
  readonly path: string;
  readonly expectedBody: Record<string, unknown>;
  readonly run: (fetchImpl: typeof fetch) => Promise<unknown>;
}

const WORKFLOW: WorkflowOption = {
  workflowId: "wf-1",
  displayName: "文生图",
  mediaType: "image",
};

const DRIFT_CASES: readonly DriftCase[] = [
  {
    id: "A-8 media-node 按路径查的码是 ASSET_NOT_TRACKED（不是 add-node 的 ASSET_NOT_FOUND）",
    real: {
      status: 404,
      code: "ASSET_NOT_TRACKED",
      message:
        'Asset not tracked at "image/ghost.png". Import or generate the media into the ' +
        "workspace asset vault first, then retry.",
    },
    drifted: { code: "ASSET_NOT_FOUND", message: "asset not found: image/ghost.png" },
    method: "POST",
    path: "/api/canvas/media-node",
    expectedBody: { assetPath: "image/ghost.png" },
    run: (fetchImpl) =>
      createMediaNodeClient({ baseUrl: BASE_URL, fetchImpl }).createMediaNode({
        assetPath: "image/ghost.png",
      }),
  },
  {
    id: "A-9 import-url 的空表文案是 'urls should not be empty'",
    real: {
      status: 400,
      code: "INVALID_REQUEST",
      message: "urls should not be empty",
    },
    drifted: { message: "urls must not be empty" },
    method: "POST",
    path: "/api/files/import-url",
    expectedBody: { urls: ["http://x"] },
    run: (fetchImpl) =>
      createUploadClient({ baseUrl: BASE_URL, fetchImpl }).importUrls(["http://x"]),
  },
  {
    id: "A-10 text-node 的正文文案是 'content must be a non-empty string'",
    real: {
      status: 400,
      code: "INVALID_REQUEST",
      message: "content must be a non-empty string",
    },
    drifted: { message: "content must not be empty" },
    method: "POST",
    path: "/api/canvas/text-node",
    expectedBody: { content: "\n" },
    run: (fetchImpl) =>
      createTextNodeViaApi({ baseUrl: BASE_URL, fetchImpl }, { content: "\n" }),
  },
  {
    id: "A-11 generation-task 的 modelId 文案是 'modelId must be a non-empty string'",
    real: {
      status: 400,
      code: "INVALID_REQUEST",
      message: "modelId must be a non-empty string",
    },
    drifted: { message: "modelId must not be empty" },
    method: "POST",
    path: "/api/canvas/generation-task",
    expectedBody: {
      nodeType: "image",
      modelId: "wf-1",
      position: { x: 1, y: 2 },
    },
    run: (fetchImpl) =>
      createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl }).createGenerationTask(
        WORKFLOW,
        { x: 1, y: 2 },
      ),
  },
  {
    id: "A-12 generate/image 的 prompt 文案是 'prompt must be a non-empty string'",
    real: {
      status: 400,
      code: "INVALID_REQUEST",
      message: "prompt must be a non-empty string",
    },
    drifted: { message: "prompt should not be empty" },
    method: "POST",
    path: "/api/generate/image",
    expectedBody: {
      backend: "comfyui",
      model_id: "wf-1",
      prompt: "x",
      filename: "f",
    },
    run: (fetchImpl) =>
      createGenerationClient({ baseUrl: BASE_URL, sessionId: "sess-test", fetchImpl }).generateImage(
        { backend: "comfyui", model_id: "wf-1", prompt: "x", filename: "f" },
      ),
  },
];

interface RecordedCall {
  url: string;
  init: RequestInit;
}

/** 每条 case 一个"只回该 case 真契约错误体"的替身；记下请求用于 ②。 */
function makeStub(driftCase: DriftCase): {
  fetchImpl: typeof fetch;
  calls: RecordedCall[];
} {
  const calls: RecordedCall[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    calls.push({ url: String(input), init: init ?? {} });
    return new Response(JSON.stringify({ code: driftCase.real.code, message: driftCase.real.message }), {
      status: driftCase.real.status,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  return { fetchImpl, calls };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("根因 ② · 前端 DTO 文案/码与后端漂移（5 条）", () => {
  it("五个客户端按真服务文案/码原样带出；旧漂移值会被断言排除（假绿写法会红）", async () => {
    for (const driftCase of DRIFT_CASES) {
      const { fetchImpl, calls } = makeStub(driftCase);

      // ① 可调用：走真实客户端方法（发请求并进入错误分支）。
      const caught = await driftCase.run(fetchImpl).catch((error: unknown) => error);

      // ② 请求对：URL／方法／body 关键键逐条对真实路由。
      expect(calls, driftCase.id).toHaveLength(1);
      expect(calls[0]?.url, driftCase.id).toBe(`${BASE_URL}${driftCase.path}`);
      expect(calls[0]?.init.method, driftCase.id).toBe(driftCase.method);
      const sentBody = JSON.parse(String(calls[0]?.init.body)) as Record<string, unknown>;
      expect(sentBody, driftCase.id).toMatchObject(driftCase.expectedBody);

      // ③ 结果可见：status／code／message 逐字等于真服务值。
      const wireError = caught as WireErrorShape;
      expect(caught, driftCase.id).toBeInstanceOf(Error);
      expect(wireError.status, driftCase.id).toBe(driftCase.real.status);
      expect(wireError.code, driftCase.id).toBe(driftCase.real.code);
      expect(wireError.message, driftCase.id).toBe(driftCase.real.message);

      // ③ 该红的形状：不等于旧替身里的漂移值。
      if (driftCase.drifted.code !== undefined) {
        expect(wireError.code, driftCase.id).not.toBe(driftCase.drifted.code);
      }
      expect(wireError.message, driftCase.id).not.toBe(driftCase.drifted.message);
    }
  });
});
