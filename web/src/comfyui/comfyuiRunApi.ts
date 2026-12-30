/** 运行台的传输面（B8）—— 第二半十条口，形制照 `comfyuiLibraryApi`／`assetCenterApi`
 * （描述表 `{method, path, payload}`；参数化路径走具名构造器；multipart 照 `uploadFile` 同例）。
 *
 * ## 契约对账
 *
 * 十条口＝5 条直用常量描述表（draft-parameters／inputs-import／runs／edit／save-node）
 * ＋5 条具名构造器（run／run-status／dependencies／node-workflows／save-run）
 * ＋1 条**复用已记录的列表口**（`GET /api/comfyui/workflows`，两处声明＝已有同例）。
 * **executable／editable 两条不在此件**（记录不做前端；理由见 `comfyuiRunConstants` 头注）。
 *
 * ## 错误面
 *
 * - 网络层失败 ⇒ `status: 0`，不静默；
 * - 非 2xx ⇒ `ComfyUiRunApiError(status, code?, message, retryable?)`——`retryable` 是
 *   失败表 `_FAILURE_TABLE`（`src/server/routers/workflow_run.py:140`；三元组）的结构化信号（**不许让调用方从状态码猜**）。
 */

import { COMFYUI_WORKFLOWS_API_PATH } from "./comfyuiLibraryConstants";
import {
  COMFYUI_INPUTS_IMPORT_API_PATH,
  COMFYUI_RUNS_API_PATH,
  COMFYUI_WORKFLOWS_DRAFT_PARAMETERS_API_PATH,
  COMFYUI_WORKFLOWS_EDIT_API_PATH,
  COMFYUI_WORKFLOWS_SAVE_NODE_API_PATH,
  type ComfyUiDependencies,
  type ComfyUiDraftParameters,
  type ComfyUiEditResult,
  type ComfyUiInputImportResult,
  type ComfyUiNodeWorkflowDetail,
  type ComfyUiRegisterRunResult,
  type ComfyUiRunResult,
  type ComfyUiRunStatus,
  type ComfyUiSaveNodeResult,
  type ComfyUiSaveRunResult,
} from "./comfyuiRunConstants";
import type { ComfyUiWorkflowList, ComfyUiWorkflowRow } from "./comfyuiLibraryConstants";

export type {
  ComfyUiDependencies,
  ComfyUiDraftParameter,
  ComfyUiDraftParameters,
  ComfyUiEditResult,
  ComfyUiInputImportResult,
  ComfyUiNodeWorkflowDetail,
  ComfyUiRegisterRunResult,
  ComfyUiRunResult,
  ComfyUiRunStatus,
  ComfyUiSaveNodeResult,
  ComfyUiSaveRunResult,
} from "./comfyuiRunConstants";

export type { ComfyUiWorkflowRow } from "./comfyuiLibraryConstants";

export class ComfyUiRunApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly retryable: boolean;

  constructor(status: number, code: string | undefined, message: string, retryable = false) {
    super(message);
    this.name = "ComfyUiRunApiError";
    this.status = status;
    this.code = code;
    this.retryable = retryable;
  }
}

export interface ComfyUiRunClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface ComfyUiRunClient {
  /** 列表（复用 B7 已记录那条口；两处声明＝已有同例）。 */
  listWorkflows(): Promise<ComfyUiWorkflowRow[]>;
  draftParameters(workflowId: string): Promise<ComfyUiDraftParameters>;
  /** 参考图上输入口（multipart；`mediaKind ∈ image|audio|video`）。 */
  importInput(file: File, mediaKind: string): Promise<ComfyUiInputImportResult>;
  /** 提交运行（提交即回；进度走 `runStatus`）。`overrides` 键＝`<节点id>.<输入名>`（inject 实读）。 */
  runWorkflow(
    workflowId: string,
    opts?: { overrides?: Record<string, unknown>; imagePaths?: string[] },
  ): Promise<ComfyUiRunResult>;
  runStatus(runId: string): Promise<ComfyUiRunStatus>;
  dependencies(workflowId: string): Promise<ComfyUiDependencies>;
  nodeWorkflow(sourceNodeId: string): Promise<ComfyUiNodeWorkflowDetail>;
  registerRun(promptId: string, sourceNodeId: string): Promise<ComfyUiRegisterRunResult>;
  /** 改图（ops；`expectedSourceSha256` 走 CAS——从 draft/preflight 的 `source_sha256` 来）。 */
  editWorkflow(
    workflowId: string,
    input: { operations: unknown[]; expectedSourceSha256?: string },
  ): Promise<ComfyUiEditResult>;
  saveNodeWorkflow(
    sourceNodeId: string,
    input: { mode: "save" | "save_as"; name?: string },
  ): Promise<ComfyUiSaveNodeResult>;
  saveRunWorkflow(
    runId: string,
    input: { mode: "copy" | "overwrite"; name?: string },
  ): Promise<ComfyUiSaveRunResult>;
}

// 参数化路径的具名构造器（私有；同例＝comfyuiLibraryApi）。
function comfyuiWorkflowRunPath(workflowId: string): string {
  return `${COMFYUI_WORKFLOWS_API_PATH}/${encodeURIComponent(workflowId)}/run`;
}

function comfyuiRunStatusPath(runId: string): string {
  return `/api/comfyui/runs/${encodeURIComponent(runId)}/status`;
}

function comfyuiWorkflowDependenciesPath(workflowId: string): string {
  return `${COMFYUI_WORKFLOWS_API_PATH}/${encodeURIComponent(workflowId)}/dependencies`;
}

function comfyuiNodeWorkflowPath(sourceNodeId: string): string {
  return `/api/comfyui/node-workflows/${encodeURIComponent(sourceNodeId)}`;
}

function comfyuiRunSaveWorkflowPath(runId: string): string {
  return `/api/comfyui/runs/${encodeURIComponent(runId)}/save-workflow`;
}

/** 错误体读法：本边界 `{code,message}` ＋ 直跑口的第三格 `retryable`。 */
function readFailure(status: number, payload: unknown): ComfyUiRunApiError {
  const record =
    typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
  const code =
    typeof record.code === "string"
      ? record.code
      : typeof record.error_code === "string"
        ? record.error_code
        : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : typeof record.user_message === "string"
        ? record.user_message
        : typeof record.error === "string"
          ? record.error
          : `comfyui run request failed with HTTP ${status}`;
  return new ComfyUiRunApiError(status, code, message, record.retryable === true);
}

async function readJsonBody(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

export function createComfyUiRunClient(options: ComfyUiRunClientOptions): ComfyUiRunClient {
  const fetchImpl = options.fetchImpl ?? fetch;

  async function requestJson(init: {
    method: string;
    path: string;
    payload?: unknown;
  }): Promise<unknown> {
    let response: Response;
    try {
      response = await fetchImpl(`${options.baseUrl}${init.path}`, {
        method: init.method,
        headers: { "Content-Type": "application/json" },
        body: init.payload === undefined ? undefined : JSON.stringify(init.payload),
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new ComfyUiRunApiError(0, undefined, `comfyui run request failed: ${message}`);
    }
    const payload = await readJsonBody(response);
    if (!response.ok) {
      throw readFailure(response.status, payload);
    }
    return payload;
  }

  return {
    async listWorkflows(): Promise<ComfyUiWorkflowRow[]> {
      const payload = await requestJson({
        method: "GET",
        path: COMFYUI_WORKFLOWS_API_PATH,
      });
      return (payload as ComfyUiWorkflowList).workflows;
    },

    async draftParameters(workflowId: string): Promise<ComfyUiDraftParameters> {
      const payload = await requestJson({
        method: "POST",
        path: COMFYUI_WORKFLOWS_DRAFT_PARAMETERS_API_PATH,
        payload: { workflow_id: workflowId },
      });
      return payload as ComfyUiDraftParameters;
    },

    async importInput(file: File, mediaKind: string): Promise<ComfyUiInputImportResult> {
      const form = new FormData();
      form.append("file", file, file.name);
      form.append("media_kind", mediaKind);
      let response: Response;
      try {
        response = await fetchImpl(`${options.baseUrl}${COMFYUI_INPUTS_IMPORT_API_PATH}`, {
          method: "POST",
          body: form,
        });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        throw new ComfyUiRunApiError(0, undefined, `comfyui run request failed: ${message}`);
      }
      const payload = await readJsonBody(response);
      if (!response.ok) {
        throw readFailure(response.status, payload);
      }
      return payload as ComfyUiInputImportResult;
    },

    async runWorkflow(
      workflowId: string,
      opts: { overrides?: Record<string, unknown>; imagePaths?: string[] } = {},
    ): Promise<ComfyUiRunResult> {
      // 条件键照既有手感（`...overrides ? {overrides} : {}`）：空表/缺省都不出现
      // （`src/server/routers/workflow_run.py` 的 `_build_payload` 照实）。
      const body: Record<string, unknown> = {};
      if (opts.overrides !== undefined) body.overrides = opts.overrides;
      if (opts.imagePaths !== undefined) body.image_paths = opts.imagePaths;
      const payload = await requestJson({
        method: "POST",
        path: comfyuiWorkflowRunPath(workflowId),
        payload: body,
      });
      return payload as ComfyUiRunResult;
    },

    async runStatus(runId: string): Promise<ComfyUiRunStatus> {
      const payload = await requestJson({
        method: "GET",
        path: comfyuiRunStatusPath(runId),
      });
      return payload as ComfyUiRunStatus;
    },

    async dependencies(workflowId: string): Promise<ComfyUiDependencies> {
      const payload = await requestJson({
        method: "GET",
        path: comfyuiWorkflowDependenciesPath(workflowId),
      });
      return payload as ComfyUiDependencies;
    },

    async nodeWorkflow(sourceNodeId: string): Promise<ComfyUiNodeWorkflowDetail> {
      const payload = await requestJson({
        method: "GET",
        path: comfyuiNodeWorkflowPath(sourceNodeId),
      });
      return payload as ComfyUiNodeWorkflowDetail;
    },

    async registerRun(promptId: string, sourceNodeId: string): Promise<ComfyUiRegisterRunResult> {
      const payload = await requestJson({
        method: "POST",
        path: COMFYUI_RUNS_API_PATH,
        payload: { prompt_id: promptId, source_node_id: sourceNodeId },
      });
      return payload as ComfyUiRegisterRunResult;
    },

    async editWorkflow(
      workflowId: string,
      input: { operations: unknown[]; expectedSourceSha256?: string },
    ): Promise<ComfyUiEditResult> {
      // `expected_source_sha256` 只在给时出现（`typeof … === "string"` 才透传，
      // `src/server/routers/comfyui_workflows.py` 的 `edit_workflow_route`）。
      const body: Record<string, unknown> = {
        workflow_id: workflowId,
        operations: input.operations,
      };
      if (input.expectedSourceSha256 !== undefined) {
        body.expected_source_sha256 = input.expectedSourceSha256;
      }
      const payload = await requestJson({
        method: "POST",
        path: COMFYUI_WORKFLOWS_EDIT_API_PATH,
        payload: body,
      });
      return payload as ComfyUiEditResult;
    },

    async saveNodeWorkflow(
      sourceNodeId: string,
      input: { mode: "save" | "save_as"; name?: string },
    ): Promise<ComfyUiSaveNodeResult> {
      const body: Record<string, unknown> = { source_node_id: sourceNodeId, mode: input.mode };
      if (input.name !== undefined && input.name !== "") body.name = input.name;
      const payload = await requestJson({
        method: "POST",
        path: COMFYUI_WORKFLOWS_SAVE_NODE_API_PATH,
        payload: body,
      });
      return payload as ComfyUiSaveNodeResult;
    },

    async saveRunWorkflow(
      runId: string,
      input: { mode: "copy" | "overwrite"; name?: string },
    ): Promise<ComfyUiSaveRunResult> {
      const body: Record<string, unknown> = { mode: input.mode };
      if (input.name !== undefined && input.name !== "") body.name = input.name;
      const payload = await requestJson({
        method: "POST",
        path: comfyuiRunSaveWorkflowPath(runId),
        payload: body,
      });
      return payload as ComfyUiSaveRunResult;
    },
  };
}
