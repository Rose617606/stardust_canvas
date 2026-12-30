/** ComfyUI 库管理面客户端（B7）—— 库管理页半十条口的路径/方法/体逐条钉死。
 *
 * 期望值出处＝`src/server/routers/comfyui_workflows.py` 的逐条实读（每条路由的
 * docstring 表；本文件只引结论、不手算）：
 * - `GET /api/comfyui/workflows` → 200 `{workflows:[{id,name,title,source,node_count,node_types,agent_enabled}]}`
 * - `GET /api/comfyui/workflows/{id}` → 200 同上一条目形；404 `{code:"WORKFLOW_NOT_FOUND", message:"Workflow not found"}`
 * - `GET /api/comfyui/workflows/{id}/export` → 200 原始字节（**我方自造口**；浏览器取用型）
 * - `PATCH /api/comfyui/workflows/{id}/agent-access` → 体 `{enabled}` → 200 `{workflow_id, agent_enabled}`
 * - `PATCH /api/comfyui/workflows/{id}/metadata` → 体 `{displayName, shortDesc}` → 200 七键那一行
 * - `DELETE /api/comfyui/workflows/{id}` → 200 `{workflow_id, deleted:true}`
 * - `POST /api/comfyui/workflows/import` → multipart 字段 `file` → 200 `{workflow: 七键那一行}`
 * - `POST /api/comfyui/workflows/preflight` → 体 `{workflow_id}` → 200 `{ready, workflow_id, workflow_title, source_sha256, issues[], model_dependencies[], input_values[]}`
 * - `POST /api/comfyui/workflows/{id}/open` → 体 `{target:"new", open_editor:false}` → 200 `{status, workflow_id, node_id?}`（失败档带 `error`）
 * - `POST /api/comfyui/workflows/{id}/clear-deleted-bindings` → 200 `{workflow_id, cleared_node_ids}`
 */

import { describe, expect, it, vi } from "vitest";
import { ComfyUiLibraryApiError, createComfyUiLibraryClient } from "./comfyuiLibraryApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function row(overrides: Record<string, unknown> = {}) {
  return {
    id: "h3_t2v",
    name: "h3_t2v",
    title: "H3 文生视频",
    source: "user",
    node_count: 12,
    node_types: ["KSampler", "LoadImage"],
    agent_enabled: true,
    ...overrides,
  };
}

describe("comfyuiLibraryApi：十条口逐条", () => {
  it("列举：GET /api/comfyui/workflows，读 {workflows} 信封", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { workflows: [row()] }));
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const rows = await client.listWorkflows();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows");
    expect(init.method).toBe("GET");
    expect(rows).toHaveLength(1);
    expect(rows[0]?.title).toBe("H3 文生视频");
    expect(rows[0]?.agent_enabled).toBe(true);
  });

  it("详情：GET /api/comfyui/workflows/{id}（id 进 URL 要编码）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, row({ id: "a b" })));
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const detail = await client.getWorkflow("a b");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/a%20b");
    expect(init.method).toBe("GET");
    expect(detail.node_count).toBe(12);
  });

  it("导出：URL 由客户端拼基址，形状＝{id}/export（浏览器取用，不走 fetch）", () => {
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl: vi.fn() });
    expect(client.exportWorkflowUrl("a b")).toBe("http://gw/api/comfyui/workflows/a%20b/export");
  });

  it("agent 开关：PATCH {id}/agent-access，体＝{enabled:false}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, { workflow_id: "h3_t2v", agent_enabled: false }),
    );
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.setAgentAccess("h3_t2v", false);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/h3_t2v/agent-access");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(String(init.body))).toEqual({ enabled: false });
    expect(result.agent_enabled).toBe(false);
  });

  it("元数据：PATCH {id}/metadata，体＝{displayName, shortDesc}（两键都发，路由要它们）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, row({ title: "新名字" })));
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const updated = await client.setWorkflowMetadata("h3_t2v", {
      displayName: "新名字",
      shortDesc: "简介",
    });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/h3_t2v/metadata");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(String(init.body))).toEqual({ displayName: "新名字", shortDesc: "简介" });
    expect(updated.title).toBe("新名字");
  });

  it("删除：DELETE {id}，回体 {workflow_id, deleted:true}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, { workflow_id: "h3_t2v", deleted: true }),
    );
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.deleteWorkflow("h3_t2v");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/h3_t2v");
    expect(init.method).toBe("DELETE");
    expect(result.deleted).toBe(true);
  });

  it("导入：POST multipart 字段名 file（照 uploadFile 先例），读 {workflow}", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { workflow: row({ id: "in1" }) }));
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const file = new File([JSON.stringify({ "1": { class_type: "X" } })], "in1.json", {
      type: "application/json",
    });
    const imported = await client.importWorkflow(file);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/import");
    expect(init.method).toBe("POST");
    const body = init.body as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect((body.get("file") as File).name).toBe("in1.json");
    expect(imported.id).toBe("in1");
  });

  it("预检：POST /api/comfyui/workflows/preflight，体＝{workflow_id}（只发 workflow_id 支）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        ready: false,
        workflow_id: "h3_t2v",
        workflow_title: "H3 文生视频",
        source_sha256: "a".repeat(64),
        issues: [
          {
            type: "missing_input",
            node_id: "140:131",
            node_type: "MiniMaxH3WanDirector",
            parameter: "prompt",
            media_kind: "image",
          },
        ],
        model_dependencies: [],
        input_values: [],
      }),
    );
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.preflight("h3_t2v");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/preflight");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ workflow_id: "h3_t2v" });
    expect(result.ready).toBe(false);
    expect(result.issues[0]?.parameter).toBe("prompt");
  });

  it("打开：POST {id}/open，体＝{target:new, open_editor:false}；position 只在给时出现", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, { status: "opened", workflow_id: "h3_t2v", node_id: "n-1" }),
    );
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.openWorkflow("h3_t2v");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/h3_t2v/open");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ target: "new", open_editor: false });
    expect(result.status).toBe("opened");
    expect(result.node_id).toBe("n-1");

    await client.openWorkflow("h3_t2v", { position: { x: 10, y: 20 } });
    const [, init2] = fetchImpl.mock.calls[1] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init2.body))).toEqual({
      target: "new",
      open_editor: false,
      position: { x: 10, y: 20 },
    });
  });

  it("清绑定：POST {id}/clear-deleted-bindings（无体语义，空对象体）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, { workflow_id: "gone", cleared_node_ids: ["n-2"] }),
    );
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.clearDeletedBindings("gone");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/gone/clear-deleted-bindings");
    expect(init.method).toBe("POST");
    expect(result.cleared_node_ids).toEqual(["n-2"]);
  });

  it("失败面：非 2xx 读 {code,message} ⇒ ComfyUiLibraryApiError（状态＋码＋原话）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(404, { code: "WORKFLOW_NOT_FOUND", message: "Workflow not found" }),
    );
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.getWorkflow("missing").catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(ComfyUiLibraryApiError);
    const apiError = failure as ComfyUiLibraryApiError;
    expect(apiError.status).toBe(404);
    expect(apiError.code).toBe("WORKFLOW_NOT_FOUND");
    expect(apiError.message).toBe("Workflow not found");
  });

  it("失败面：网络层直接抛 ⇒ status 0，不静默", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("boom");
    });
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.listWorkflows().catch((error: unknown) => error);
    const apiError = failure as ComfyUiLibraryApiError;
    expect(apiError.status).toBe(0);
    expect(apiError.message).toContain("boom");
  });

  it("读工作流本体：GET {id}/export（与「导出」同一条口），回体解析成对象", async () => {
    const graph = { "1": { class_type: "SaveImage", inputs: { images: ["2", 0] } } };
    const fetchImpl = vi.fn(async () => jsonResponse(200, graph));
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const body = await client.fetchWorkflowGraph("a b");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/comfyui/workflows/a%20b/export");
    expect(init.method).toBe("GET");
    expect(body).toEqual(graph);
  });

  it("读工作流本体失败：非 2xx 走同一条 {code,message} 读法", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(404, { code: "WORKFLOW_NOT_FOUND", message: "Workflow not found" }),
    );
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.fetchWorkflowGraph("missing").catch((error: unknown) => error);
    const apiError = failure as ComfyUiLibraryApiError;
    expect(apiError.status).toBe(404);
    expect(apiError.code).toBe("WORKFLOW_NOT_FOUND");
  });

  it("读工作流本体失败：回体不是 JSON ⇒ 明确报错（不当成空图）", async () => {
    const fetchImpl = vi.fn(async () => new Response("<html>nope</html>", { status: 200 }));
    const client = createComfyUiLibraryClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.fetchWorkflowGraph("w").catch((error: unknown) => error);
    const apiError = failure as ComfyUiLibraryApiError;
    expect(apiError.message).toContain("not valid JSON");
  });
});
