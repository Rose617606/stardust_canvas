/** 运行台客户端（B8）—— 第二半十条口的路径/方法/体逐条钉死（executable/editable 两条
 * 不做前端、无客户端方法，理由见报告栏 4）。
 *
 * 期望值出处＝`workflow_run.py`／`workflow_draft_params.py`／`comfyui_inputs.py`／
 * `comfyui_workflows.py` 的逐条实读（各 docstring 表），**没有手算的期望值**：
 * - `POST /api/comfyui/workflows/draft-parameters` → 200 `{workflow_id, workflow_title, source_sha256, draft_parameters[], [object_info_stale]}`
 * - `POST /api/comfyui/inputs/import` → multipart `file`＋`media_kind` → 200 `{filename, media_kind, workspace_path}`
 * - `POST /api/comfyui/workflows/{id}/run` → 200 `{ok:true, task_id}`；404 库无；400/502/503 `{code,message,retryable}`
 * - `GET /api/comfyui/runs/{id}/status` → 200 批状态十八格；404 `COMFYUI_BATCH_NOT_FOUND`；503
 * - `GET /api/comfyui/workflows/{id}/dependencies` → 200 `{workflow_id, models[]}`
 * - `GET /api/comfyui/node-workflows/{node}` → 200 详情键表；400 `INVALID_NODE_WORKFLOW`
 * - `POST /api/comfyui/runs` → 200 `{prompt_id, registered:true, summary:{queuedCount,runningCount}}`
 * - `POST /api/comfyui/workflows/edit` → 200 `{saved, workflow_id, [source_node_id], source_sha256, operations_applied, issues[]}`
 * - `POST /api/comfyui/workflows/save-node-workflow` → 200 `{saved, mode, workflow_id, source_node_id, source_sha256}`；409
 * - `POST /api/comfyui/runs/{id}/save-workflow` → 200 `{saved, mode, source_run_id, source_workflow_id, workflow_id}`
 */

import { describe, expect, it, vi } from "vitest";
import { ComfyUiRunApiError, createComfyUiRunClient } from "./comfyuiRunApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("comfyuiRunApi：十条口逐条", () => {
  it("列表（复用既有口）：GET /api/comfyui/workflows", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        workflows: [
          {
            id: "h3_t2v",
            name: "h3_t2v",
            title: "H3 文生视频",
            source: "user",
            node_count: 3,
            node_types: ["X"],
            agent_enabled: true,
          },
        ],
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const rows = await client.listWorkflows();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows");
    expect(init.method).toBe("GET");
    expect(rows[0]?.id).toBe("h3_t2v");
  });

  it("参数草稿：POST /api/comfyui/workflows/draft-parameters，体＝{workflow_id}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        workflow_id: "h3_t2v",
        workflow_title: "H3 文生视频",
        source_sha256: "a".repeat(64),
        draft_parameters: [
          {
            node_id: "140:131",
            parameter: "prompt",
            label: "提示词",
            control: "textarea",
            value: "海边的猫",
          },
        ],
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const draft = await client.draftParameters("h3_t2v");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/draft-parameters");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ workflow_id: "h3_t2v" });
    expect(draft.source_sha256).toHaveLength(64);
    expect(draft.draft_parameters[0]?.parameter).toBe("prompt");
  });

  it("参考图上传：POST multipart，字段 file ＋ media_kind（次序照路由实读）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        filename: "hub-abc-ref.png",
        media_kind: "image",
        workspace_path: "ref.png",
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const file = new File([new Uint8Array([1, 2, 3])], "ref.png", { type: "image/png" });
    const result = await client.importInput(file, "image");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/inputs/import");
    expect(init.method).toBe("POST");
    const body = init.body as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect((body.get("file") as File).name).toBe("ref.png");
    expect(body.get("media_kind")).toBe("image");
    expect(result.workspace_path).toBe("ref.png");
  });

  it("提交运行：POST {id}/run，体＝{overrides?, image_paths?}（空的不带）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true, task_id: "t-1" }));
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.runWorkflow("h3_t2v", {
      overrides: { "140:131.prompt": "新提示词" },
      imagePaths: ["ref.png"],
    });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/h3_t2v/run");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      overrides: { "140:131.prompt": "新提示词" },
      image_paths: ["ref.png"],
    });
    expect(result.task_id).toBe("t-1");

    await client.runWorkflow("h3_t2v");
    const [, init2] = fetchImpl.mock.calls[1] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init2.body))).toEqual({});
  });

  it("运行失败面：502 带 {code, message, retryable}（retryable 是结构化信号）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(502, {
        code: "SUBMIT_FAILED",
        message: "cloud submit rejected",
        retryable: true,
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.runWorkflow("h3_t2v").catch((error: unknown) => error);
    const apiError = failure as ComfyUiRunApiError;
    expect(apiError.status).toBe(502);
    expect(apiError.code).toBe("SUBMIT_FAILED");
    expect(apiError.retryable).toBe(true);
  });

  it("运行状态：GET /api/comfyui/runs/{id}/status（批状态十八格原样）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        batch_id: "t-1",
        workflow_id: "h3_t2v",
        source_node_id: "",
        status: "running",
        terminal: false,
        requested_count: 1,
        submitted_count: 1,
        queued_count: 0,
        running_count: 1,
        materializing_count: 0,
        succeeded_count: 0,
        failed_count: 0,
        completed_count: 0,
        elapsed_ms: 1000,
        revision: 5,
        has_temporary_inputs: true,
        requires_workflow_save: true,
        runs: [{ prompt_id: "t-1", index: 0, status: "running", output_paths: [], output_node_ids: [] }],
        output_paths: [],
        output_node_ids: [],
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const status = await client.runStatus("t-1");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/runs/t-1/status");
    expect(init.method).toBe("GET");
    expect(status.batch_id).toBe("t-1");
    expect(status.status).toBe("running");
  });

  it("依赖：GET {id}/dependencies → {workflow_id, models}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, { workflow_id: "h3_t2v", models: [] }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.dependencies("h3_t2v");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/h3_t2v/dependencies");
    expect(init.method).toBe("GET");
    expect(result.models).toEqual([]);
  });

  it("按节点查：GET /api/comfyui/node-workflows/{node}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        id: "h3_t2v",
        name: "h3_t2v",
        title: "H3 文生视频",
        source: "user",
        node_count: 3,
        node_types: ["X"],
        inputs: [],
        outputs: [],
        link_count: 0,
        source_node_id: "n-1",
        effective_source: "node_draft",
        source_sha256: "b".repeat(64),
        current_workflow_id: "h3_t2v",
        state: "saved",
        has_unsaved_changes: false,
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const detail = await client.nodeWorkflow("n 1");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/node-workflows/n%201");
    expect(init.method).toBe("GET");
    expect(detail.current_workflow_id).toBe("h3_t2v");
  });

  it("登记外部跑批：POST /api/comfyui/runs，体＝{prompt_id, source_node_id}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        prompt_id: "p-1",
        registered: true,
        summary: { queuedCount: 1, runningCount: 0 },
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.registerRun("p-1", "n-1");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/runs");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ prompt_id: "p-1", source_node_id: "n-1" });
    expect(result.summary.queuedCount).toBe(1);
  });

  it("改图（ops）：POST /api/comfyui/workflows/edit，体＝{workflow_id, expected_source_sha256, operations}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        saved: true,
        workflow_id: "h3_t2v",
        source_sha256: "c".repeat(64),
        operations_applied: 1,
        issues: [],
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const operations = [
      { type: "set_node_parameter", node_id: "140:131", parameter: "prompt", value: "新词" },
    ];
    const result = await client.editWorkflow("h3_t2v", {
      operations,
      expectedSourceSha256: "a".repeat(64),
    });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/edit");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      workflow_id: "h3_t2v",
      expected_source_sha256: "a".repeat(64),
      operations,
    });
    expect(result.operations_applied).toBe(1);
  });

  it("存件：POST /api/comfyui/workflows/save-node-workflow（mode save / save_as 两档）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        saved: true,
        mode: "save_as",
        workflow_id: "h3_t2v-1",
        source_node_id: "n-1",
        source_sha256: "d".repeat(64),
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    await client.saveNodeWorkflow("n-1", { mode: "save_as", name: "h3_t2v-1" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/save-node-workflow");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      source_node_id: "n-1",
      mode: "save_as",
      name: "h3_t2v-1",
    });

    await client.saveNodeWorkflow("n-1", { mode: "save" });
    const [, init2] = fetchImpl.mock.calls[1] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init2.body))).toEqual({ source_node_id: "n-1", mode: "save" });
  });

  it("存为工作流：POST /api/comfyui/runs/{id}/save-workflow（mode copy / overwrite）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        saved: true,
        mode: "copy",
        source_run_id: "t-1",
        source_workflow_id: "h3_t2v",
        workflow_id: "h3_t2v-copy",
      }),
    );
    const client = createComfyUiRunClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.saveRunWorkflow("t-1", { mode: "copy", name: "h3_t2v-copy" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/runs/t-1/save-workflow");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ mode: "copy", name: "h3_t2v-copy" });
    expect(result.workflow_id).toBe("h3_t2v-copy");
  });
});
