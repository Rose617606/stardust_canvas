/**
 * 回归钉 · 根因 ①「画布保存未带 base-version（真 409）」—— 8 处（A-1~6 ＋ S-3/S-4）。
 *
 * ## 依据（逐字来自审计报告）
 * 替身一致性扫描报告（2026-10-17，不入本仓）§5.2 根因表：
 * > 「画布保存未带 base-version（真 **409**）｜**8**｜`canvasClient` 6＋`writer-fence` 2」
 *
 * 代表条目（§4.1 A-1~6，逐字）：
 * > 「`web/src/api/canvasClient.test.ts:74,75,93,94,120,199`｜`POST /api/canvas` → **201**
 * > （未先 `getCanvas`，不带 `x-stardust-canvas-base-version`）｜**409 `CANVAS_STALE_VERSION_REJECTED`**」
 *
 * 另一现场（§2.1 S-3/S-4，逐字）：
 * > 「`web/e2e/stub/writer-fence-headers.test.tsx:106-114`｜直接注入 `fetchImpl`：
 * > `POST /api/canvas` → **201** `{ok:true, revision:1}`（未先 `getCanvas`）｜**409**」
 *
 * 真契约坐标：`src/server/app.py` 的 `map_error_to_http`（409 `CANVAS_STALE_VERSION_REJECTED`）
 * ＋ 保存路由 `require_base_version=True`；`src/canvas/service.py` 的 `_persist_pipeline`
 * 在 `base_version is None` 时抛 `CanvasStaleVersionRejectedError`；文案表
 * `src/canvas/errors.py` 的 `_STALE_VERSION_MESSAGE["missing_version"]`。
 *
 * ## 这条钉补的是哪一格
 * 既有件已覆盖的**不重复**：
 * - `web/e2e/stub/writer-fence-headers.test.tsx` 三段（①②③）＝ instance／generation 两根头；
 * - `e2e/helpers/stubEnv.ts` 的 `ok` 已由状态码派生（`status < 400`），不再恒真；
 * - `web/src/api/canvasClient.test.ts:170-241` ＝ 凭证「领到／换发／被拒不换」的**客户端状态机**。
 *
 * **仍未覆盖的形态**：没有一条测试让替身**按真服务语义拒收**「未领凭证的保存」——
 * 现有 `canvasClient.test.ts:72-129` 的三发仍是**无条件 201** 的替身（正是审计说的假绿写法：
 * 未 `getCanvas` 却 mock 成功）。本钉把替身改成「契约执行者」：同一动作在真契约下必须 409；
 * 领到凭证后同一保存必须被受理。**把 mock 改回 201，本钉当场红**（见有牙记录）。
 *
 * ## 三断言
 * ① 点得到/可调用 —— `CanvasClient.saveCanvas` 在未载入时也可调用（发出 POST）。
 * ② 请求对 —— POST `/api/canvas`、无 base-version（客户端不编值）、writer-revision 在位、
 *    body 逐键等于画布；领凭证后同一请求带 `x-stardust-canvas-base-version: <GET 响应头那张>`。
 * ③ 结果可见/该红的形状 —— 未领凭证 ⇒ `CanvasSaveError` 409
 *    `CANVAS_STALE_VERSION_REJECTED`（不是 201 成功）；领凭证后 ⇒ resolve `{ok:true}`。
 *
 * 覆盖面：客户端 ↔ 服务端版本凭证的**接受/拒绝**语义（用本地契约执行型 fetch 替身）。
 * 不覆盖面：后端实现本身、真实网络、UI 冲突提示（后者已由
 *   `web/src/canvas/CanvasView.group.test.tsx:384` 与
 *   `web/src/canvas/useCanvasDocument.conflict.test.tsx:318` 覆盖）。
 *
 * ## 有牙记录（刀）
 * 刀（中·改 mock 返回）：把本地契约替身的 POST 分支改成审计里那种「无条件 201」——
 *   预期 ③ 的 `rejects`／409 断言红，形状＝`expected promise to reject` 类失败；
 *   日志与恢复 sha256 见回传消息。
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { CanvasClient, CanvasSaveError } from "@/api/canvasClient";
import {
  CANVAS_API_PATH,
  CANVAS_BASE_VERSION_HEADER,
  CANVAS_VERSION_HEADER,
  WRITER_REVISION_HEADER,
} from "@/canvas/constants";
import type { CanvasFile } from "@/types/canvas";

const BASE_URL = "http://gateway.test";
const FIXED_NOW_MS = 1_700_000_000_000;
const TIME_FLOOR = FIXED_NOW_MS * 1000;

/** 两张 64 位十六进制假哈希（形状同 `canvas_version` 的稳定哈希；值本身不参与判据）。 */
const VERSION_A = "a".repeat(64);
const VERSION_B = "b".repeat(64);

const STALE_CODE = "CANVAS_STALE_VERSION_REJECTED";
/** `src/canvas/errors.py` 的 `_STALE_VERSION_MESSAGE["missing_version"]`，逐字。 */
const MISSING_VERSION_MESSAGE =
  "Canvas save was rejected because it carried no base version credential. " +
  "Reload the canvas to pick up the current version.";

function emptyCanvas(): CanvasFile {
  return { version: 1, mode: "workflow", nodes: [], edges: [] };
}

interface RecordedRequest {
  method: string;
  headers: Record<string, string>;
  body: unknown;
}

/** 读 `RequestInit.headers` 的三种形态（Headers／数组／普通对象）——照 `canvasClient.test.ts` 的既有读法。 */
function readHeader(init: RequestInit | undefined, name: string): string | undefined {
  const headers = init?.headers;
  if (headers instanceof Headers) return headers.get(name) ?? undefined;
  if (Array.isArray(headers)) {
    const found = headers.find(([key]) => key.toLowerCase() === name.toLowerCase());
    return found?.[1];
  }
  if (headers && typeof headers === "object") {
    const record = headers as Record<string, string>;
    const key = Object.keys(record).find((candidate) => candidate.toLowerCase() === name.toLowerCase());
    return key ? record[key] : undefined;
  }
  return undefined;
}

function jsonResponse(
  status: number,
  body: unknown,
  headers: Record<string, string> = {},
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

/**
 * 本地契约执行型替身（不是"又一个假世界"）：
 * - GET `/api/canvas` ⇒ 200 画布 ＋ 响应头 `x-stardust-canvas-version`（载入领凭证）；
 * - POST `/api/canvas`：缺 `x-stardust-canvas-base-version` ⇒ **409 缺凭证**（真服务语义）；
 *   凭证不符 ⇒ **409 陈旧**；相符 ⇒ 201 `{ok:true}` 并换发新凭证。
 *
 * Why 把判据写进替身：审计指出的假绿正是"替身无条件 201"——替身只有执行真契约，
 * 才能让"未领凭证也成功"的写法在该红的时候红。
 */
function createContractServer(): {
  fetchImpl: typeof fetch;
  requests: RecordedRequest[];
} {
  const requests: RecordedRequest[] = [];
  let diskVersion = VERSION_A;

  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const method = (init?.method ?? "GET").toUpperCase();
    const headers = init?.headers;
    let body: unknown;
    if (typeof init?.body === "string") {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    }
    requests.push({
      method,
      headers:
        headers instanceof Headers
          ? Object.fromEntries(headers.entries())
          : Array.isArray(headers)
            ? Object.fromEntries(headers)
            : ((headers as Record<string, string> | undefined) ?? {}),
      body,
    });

    const url = String(input);
    if (!url.endsWith(CANVAS_API_PATH)) {
      return jsonResponse(404, { code: "MOCK_NO_ROUTE", message: url });
    }

    if (method === "GET") {
      return jsonResponse(200, emptyCanvas(), { [CANVAS_VERSION_HEADER]: diskVersion });
    }

    if (method === "POST") {
      const baseVersion = readHeader(init, CANVAS_BASE_VERSION_HEADER);
      if (baseVersion === undefined) {
        // 真服务：`require_base_version=True` ＋ `base_version is None` ⇒ 409 缺凭证。
        return jsonResponse(409, { code: STALE_CODE, message: MISSING_VERSION_MESSAGE });
      }
      if (baseVersion !== diskVersion) {
        return jsonResponse(409, {
          code: STALE_CODE,
          message:
            "Canvas save was rejected because its base version is stale: the canvas " +
            "changed since this document was loaded. Reload the canvas to reconcile.",
        });
      }
      diskVersion = VERSION_B;
      return jsonResponse(201, { ok: true }, { [CANVAS_VERSION_HEADER]: diskVersion });
    }

    return jsonResponse(405, { code: "MOCK_METHOD_NOT_ALLOWED", message: method });
  }) as typeof fetch;

  return { fetchImpl, requests };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("根因 ① · 画布保存未带 base-version（真 409）", () => {
  it("未领凭证保存 ⇒ 真契约 409；领凭证后同一保存带凭证被受理（假绿的 201 写法会红）", async () => {
    const server = createContractServer();
    const client = new CanvasClient({
      baseUrl: BASE_URL,
      fetchImpl: server.fetchImpl,
      now: () => FIXED_NOW_MS,
    });

    // ① 可调用：没载入过就保存（审计里那三发 201 的动作）。
    const uncredentialedSave = client.saveCanvas(emptyCanvas());
    const caught = await uncredentialedSave.catch((error: unknown) => error);

    // ③ 该红的形状：真服务不是 201，而是 409 ＋ 业务码；文案逐字来自 `_STALE_VERSION_MESSAGE`。
    if (!(caught instanceof CanvasSaveError)) {
      throw new Error(`预期 CanvasSaveError，实际是 ${String(caught)}`);
    }
    expect(caught.status).toBe(409);
    expect(caught.code).toBe(STALE_CODE);
    expect(caught.message).toBe(MISSING_VERSION_MESSAGE);

    // ② 请求对：POST /api/canvas；客户端**不替服务端编**凭证（头缺席）；
    //    writer-revision 在（首值＝时间水位）；body 逐键是画布本身。
    const firstSave = server.requests.find((request) => request.method === "POST");
    expect(firstSave).toBeDefined();
    expect(firstSave?.headers[CANVAS_BASE_VERSION_HEADER]).toBeUndefined();
    expect(firstSave?.headers[WRITER_REVISION_HEADER]).toBe(String(TIME_FLOOR));
    expect(firstSave?.body).toEqual(emptyCanvas());

    // 载入 ⇒ 从响应头领一张凭证。
    await client.getCanvas();
    const getRequest = server.requests.find((request) => request.method === "GET");
    expect(getRequest).toBeDefined();

    // 同一保存再发：这次必须带回 GET 响应头那张凭证，并被受理。
    const accepted = await client.saveCanvas(emptyCanvas());
    // ③ 结果可见：resolve 成功体（真 201 成功体只有 `{ok:true}`）。
    expect(accepted).toEqual({ ok: true });

    const saveRequests = server.requests.filter((request) => request.method === "POST");
    expect(saveRequests).toHaveLength(2);
    expect(saveRequests[1]?.headers[CANVAS_BASE_VERSION_HEADER]).toBe(VERSION_A);
    expect(saveRequests[1]?.headers[WRITER_REVISION_HEADER]).toBe(String(TIME_FLOOR + 1));
  });
});
