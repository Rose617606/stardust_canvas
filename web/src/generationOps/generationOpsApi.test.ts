/** 生成观测客户端（B6）—— 六条口的路径/方法/体逐条钉死。
 *
 * 期望值出处＝四个路由 py 的逐条实读（`generation_queue.py`／`generation_task_query.py`／
 * `generation_metrics.py` 的 docstring 表），**没有手算的期望值**：
 * - `GET /api/generation-queue/summary` → 200 `{queued,running,total,updatedAt,items[]}`
 * - `POST /api/generation-queue/cancel` → 201 `{ok,paused}`
 * - `POST /api/generation/cancel` → 201 `{ok,cancelled,[dismissed],task_ids}`
 * - `POST /api/generation/ledger/force-clear` → 201 `{ok,clearedRecords,nodeReset}`
 * - `GET /api/generate/tasks/{task_id}/query` → 200 P/S、404、409、400
 * - `GET /api/generate/metrics` → 200 `{active_generation_records:{…}}`
 */

import { describe, expect, it, vi } from "vitest";
import { createGenerationOpsClient, GenerationOpsApiError } from "./generationOpsApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("generationOpsApi：六条口逐条", () => {
  it("队列汇总：GET /api/generation-queue/summary（回体原样）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        queued: 2,
        running: 1,
        total: 3,
        updatedAt: 1760000000000,
        items: [
          { model: "H3 文生视频", mediaType: "video", source: "canvas", queued: 2, running: 1, total: 3 },
        ],
      }),
    );
    const client = createGenerationOpsClient({ baseUrl: "http://gw", fetchImpl });
    const summary = await client.queueSummary();
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/generation-queue/summary");
    expect(init.method).toBe("GET");
    expect(summary.total).toBe(3);
    expect(summary.items[0]?.model).toBe("H3 文生视频");
  });

  it("队列取消：POST /api/generation-queue/cancel，体＝{node_id}", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { ok: true, paused: true }));
    const client = createGenerationOpsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.cancelQueuedNode("n-1");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/generation-queue/cancel");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ node_id: "n-1" });
    expect(result).toEqual({ ok: true, paused: true });
  });

  it("生成取消：POST /api/generation/cancel——preserve_original 只在给真时出现", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { ok: true, cancelled: true, task_ids: ["t-1"] }),
    );
    const client = createGenerationOpsClient({ baseUrl: "http://gw", fetchImpl });
    await client.cancelGeneration("n-2");
    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ node_id: "n-2" });
    await client.cancelGeneration("n-2", { preserveOriginal: true });
    const [, init2] = fetchImpl.mock.calls[1] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init2.body))).toEqual({ node_id: "n-2", preserve_original: true });
  });

  it("清账：POST /api/generation/ledger/force-clear", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { ok: true, clearedRecords: 2, nodeReset: true }),
    );
    const client = createGenerationOpsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.forceClearLedger("n-3");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/generation/ledger/force-clear");
    expect(JSON.parse(String(init.body))).toEqual({ node_id: "n-3" });
    expect(result.clearedRecords).toBe(2);
  });

  it("生成重试：POST /api/generation/retry，体＝{node_id}，201 回体原样", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, {
        ok: true,
        nodeId: "n-4",
        executionId: "exec-retry",
        plan: { status: "running" },
        retriedFrom: "ph-1",
      }),
    );
    const client = createGenerationOpsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.retryGeneration("n-4");

    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/generation/retry");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ node_id: "n-4" });
    expect(result).toEqual({
      ok: true,
      nodeId: "n-4",
      executionId: "exec-retry",
      plan: { status: "running" },
      retriedFrom: "ph-1",
    });
  });

  it("任务查询：GET /api/generate/tasks/{task_id}/query（task_id 过 encodeURIComponent）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        ok: true,
        task_id: "t/1",
        status: "succeeded",
        result: { ok: true, prompt_id: "t/1", outputs: ["a.png"] },
        asset: { path: "a.png", paths: ["a.png"] },
      }),
    );
    const client = createGenerationOpsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.queryTask("t/1");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/generate/tasks/t%2F1/query");
    expect(init.method).toBe("GET");
    expect(result.status).toBe("succeeded");
    expect(result.asset?.paths).toEqual(["a.png"]);
  });

  it("指标：GET /api/generate/metrics（只认 active_generation_records 那一半）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        active_generation_records: {
          total: 4,
          by_phase: {
            cloud_pending: 3,
            local_materialization_pending: 1,
            needs_user_action: 0,
          },
          by_disposition: {
            cloud_transient: 0,
            local_transient: 1,
            unknown_after_submit: 0,
            shutdown: 0,
            none: 3,
          },
        },
      }),
    );
    const client = createGenerationOpsClient({ baseUrl: "http://gw", fetchImpl });
    const metrics = await client.metrics();
    expect(metrics.active_generation_records.total).toBe(4);
    expect(metrics.active_generation_records.by_disposition.none).toBe(3);
  });

  it("★ 失败不静默：非 2xx 读 {code,message} 抛 GenerationOpsApiError；连不上＝status 0", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(404, { code: "TASK_NOT_FOUND", message: "task_id not found" }),
    );
    const client = createGenerationOpsClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.queryTask("gone")).rejects.toMatchObject({
      status: 404,
      code: "TASK_NOT_FOUND",
    });

    const boom = vi.fn(async () => {
      throw new TypeError("fetch failed");
    });
    const client2 = createGenerationOpsClient({ baseUrl: "http://gw", fetchImpl: boom });
    await expect(client2.queueSummary()).rejects.toMatchObject({ status: 0 });
    await expect(client2.queueSummary()).rejects.toBeInstanceOf(GenerationOpsApiError);
  });
});
