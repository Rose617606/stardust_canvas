/** ComfyUI 库管理面的传输面（B7）—— 十条口，形制照 `assetCenterApi`／`generationOpsApi`
 * （描述表 `{method, path}`；参数化路径走具名构造器）。
 *
 * ## 契约对账的绳子怎么接的
 *
 * 请求点一律写成**描述表** `{ method, path, payload }`（抽取器认的形状 A）；带路径参数的
 * 五条走**具名构造器**（`${}` 直接写进描述表会让抽取器只咬到半个模板）。导出那条走
 * **形状 F**（浏览器取用型：`exportWorkflowUrl` 拼基址给 `<a href download>`，没有 fetch 调用点）。
 *
 * ## 两条全局口径
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}` ⇒ `ComfyUiLibraryApiError(status, code?, message?)`。
 *   （六码族与业务句都在服务端 —— 例：404 `{code:"WORKFLOW_NOT_FOUND", message:"Workflow not found"}`、
 *   404 `{code:"COMFYUI_BATCH_NOT_FOUND"}` 那一族不归本半。）
 */

import {
  COMFYUI_WORKFLOWS_API_PATH,
  COMFYUI_WORKFLOWS_IMPORT_API_PATH,
  COMFYUI_WORKFLOWS_PARAM_KEYS_API_PATH,
  COMFYUI_WORKFLOWS_PREFLIGHT_API_PATH,
  type ComfyUiAgentAccessResult,
  type ComfyUiClearBindingsResult,
  type ComfyUiDeleteResult,
  type ComfyUiEditorOpenResult,
  type ComfyUiManifestParamKeys,
  type ComfyUiOpenResult,
  type ComfyUiPreflightResult,
  type ComfyUiWorkflowList,
  type ComfyUiWorkflowRow,
} from "./comfyuiLibraryConstants";

// 形状从常量件来、从这里**再导出**：面板/入口只 import 这一个传输面件（同 `assetCenterApi` 的用法）。
export type {
  ComfyUiAgentAccessResult,
  ComfyUiClearBindingsResult,
  ComfyUiDeleteResult,
  ComfyUiEditorOpenResult,
  ComfyUiManifestParamKeys,
  ComfyUiOpenResult,
  ComfyUiPreflightIssue,
  ComfyUiPreflightResult,
  ComfyUiWorkflowRow,
} from "./comfyuiLibraryConstants";

export class ComfyUiLibraryApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "ComfyUiLibraryApiError";
    this.status = status;
    this.code = code;
  }
}

export interface ComfyUiLibraryClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface ComfyUiLibraryClient {
  /** 盘上有哪几条工作流（`{workflows}` 信封拆开，回行表）。 */
  listWorkflows(): Promise<ComfyUiWorkflowRow[]>;
  /** 一条工作流的详情（与清单条同形的那七个键）。 */
  getWorkflow(workflowId: string): Promise<ComfyUiWorkflowRow>;
  /** 导出的**完整 URL**（浏览器取用型，`<a href download>` 直接吃；不走 fetch）。 */
  exportWorkflowUrl(workflowId: string): string;
  /** 工作流**本体**（提交格式图）：读导出那条口的字节、解析成对象。
   *
   *  Why 借导出这条口而不另开一条：卡片/详情要答「需要哪些模型、能调什么」，这两件事
   *  只长在图里，而清单/详情七键不带它；导出是**已有的产品口**（防锁定卖点），
   *  同一条路既给人下载、也给页面读——不开第二套判据。
   *  ★ 形状不对（不是对象）由调用方判（本方法只保证「读到了、解析得开」）。 */
  fetchWorkflowGraph(workflowId: string): Promise<unknown>;
  setAgentAccess(workflowId: string, enabled: boolean): Promise<ComfyUiAgentAccessResult>;
  setWorkflowMetadata(
    workflowId: string,
    metadata: { displayName: string; shortDesc: string },
  ): Promise<ComfyUiWorkflowRow>;
  deleteWorkflow(workflowId: string): Promise<ComfyUiDeleteResult>;
  /** 导入一条工作流（multipart 字段名 `file`，与 `uploadFile` 同一形状）。 */
  importWorkflow(file: File): Promise<ComfyUiWorkflowRow>;
  /** 跑前预检（只发 `workflow_id` 支；`source_node_id` 支属第二半的卡上入口）。 */
  preflight(workflowId: string): Promise<ComfyUiPreflightResult>;
  openWorkflow(
    workflowId: string,
    opts?: { position?: { x: number; y: number } },
  ): Promise<ComfyUiOpenResult>;
  /** 打开 ComfyUI 前端改这条工作流：后端探活＋给**安全打开地址**。
   *  不可达时抛 `ComfyUiLibraryApiError`（code `COMFYUI_NOT_RUNNING`）。 */
  openInComfyUi(workflowId: string): Promise<ComfyUiEditorOpenResult>;
  /** 每条工作流货单声明的参数名（批量；卡片按它过滤高频参数）。**可选**：测试替身/
   *  旧宿主没有这一条时，卡片退回"图里的真实参数"。 */
  listManifestParamKeys?(): Promise<ComfyUiManifestParamKeys>;
  /** 清掉指向已删工作流的画布绑定（缘由＝删除之后防幽灵绑定）。 */
  clearDeletedBindings(workflowId: string): Promise<ComfyUiClearBindingsResult>;
}

// 参数化路径的具名构造器（私有；与 assetCenterApi 同一做法：值→符号表→声明）。
function comfyuiWorkflowPath(workflowId: string): string {
  return `${COMFYUI_WORKFLOWS_API_PATH}/${encodeURIComponent(workflowId)}`;
}

function comfyuiWorkflowAgentAccessPath(workflowId: string): string {
  return `${COMFYUI_WORKFLOWS_API_PATH}/${encodeURIComponent(workflowId)}/agent-access`;
}

function comfyuiWorkflowMetadataPath(workflowId: string): string {
  return `${COMFYUI_WORKFLOWS_API_PATH}/${encodeURIComponent(workflowId)}/metadata`;
}

function comfyuiWorkflowOpenPath(workflowId: string): string {
  return `${COMFYUI_WORKFLOWS_API_PATH}/${encodeURIComponent(workflowId)}/open`;
}

function comfyuiWorkflowOpenInComfyUiPath(workflowId: string): string {
  return `${COMFYUI_WORKFLOWS_API_PATH}/${encodeURIComponent(workflowId)}/open-in-comfyui`;
}

function comfyuiWorkflowClearDeletedBindingsPath(workflowId: string): string {
  return `${COMFYUI_WORKFLOWS_API_PATH}/${encodeURIComponent(workflowId)}/clear-deleted-bindings`;
}

/**
 * 导出的**路径**（客户端 `exportWorkflowUrl` 拼基址；浏览器 `<a href download>` 直接导航吃它）。
 *
 * ★ **形状 F**（浏览器取用型，没有 fetch 调用点）——契约对账的 `_BROWSER_URL_BUILDERS`
 * 里记录着它的名字；它是**本仓自造口**（防锁定卖点，见 `src/server/routers/comfyui_workflows.py` 的 `export_workflow_route`）。
 */
export function comfyUiWorkflowExportPath(workflowId: string): string {
  return `${COMFYUI_WORKFLOWS_API_PATH}/${encodeURIComponent(workflowId)}/export`;
}

/** 错误体两读法（本边界 `{code,message}`；`error` 那一别名与 upload 族同一处置）。 */
function readFailure(status: number, payload: unknown): ComfyUiLibraryApiError {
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
      : typeof record.error === "string"
        ? record.error
        : `comfyui library request failed with HTTP ${status}`;
  return new ComfyUiLibraryApiError(status, code, message);
}

async function readJsonBody(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

export function createComfyUiLibraryClient(
  options: ComfyUiLibraryClientOptions,
): ComfyUiLibraryClient {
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
      throw new ComfyUiLibraryApiError(0, undefined, `comfyui library request failed: ${message}`);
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

    async getWorkflow(workflowId: string): Promise<ComfyUiWorkflowRow> {
      const payload = await requestJson({
        method: "GET",
        path: comfyuiWorkflowPath(workflowId),
      });
      return payload as ComfyUiWorkflowRow;
    },

    exportWorkflowUrl(workflowId: string): string {
      return `${options.baseUrl}${comfyUiWorkflowExportPath(workflowId)}`;
    },

    async fetchWorkflowGraph(workflowId: string): Promise<unknown> {
      const url = `${options.baseUrl}${comfyUiWorkflowExportPath(workflowId)}`;
      let response: Response;
      try {
        // 导出带 `Content-Disposition: attachment`，对 `fetch` 无影响（浏览器只在**导航**
        // 到该 URL 时才当下载）——这里要的是同一份字节。
        response = await fetchImpl(url, { method: "GET" });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        throw new ComfyUiLibraryApiError(0, undefined, `comfyui library request failed: ${message}`);
      }
      const payload = await readJsonBody(response);
      if (!response.ok) {
        throw readFailure(response.status, payload);
      }
      if (payload === undefined) {
        throw new ComfyUiLibraryApiError(
          response.status,
          undefined,
          "workflow file is not valid JSON",
        );
      }
      return payload;
    },

    async setAgentAccess(
      workflowId: string,
      enabled: boolean,
    ): Promise<ComfyUiAgentAccessResult> {
      const payload = await requestJson({
        method: "PATCH",
        path: comfyuiWorkflowAgentAccessPath(workflowId),
        payload: { enabled },
      });
      return payload as ComfyUiAgentAccessResult;
    },

    async setWorkflowMetadata(
      workflowId: string,
      metadata: { displayName: string; shortDesc: string },
    ): Promise<ComfyUiWorkflowRow> {
      // 两键**都发**：路由的 `displayName` 与 `shortDesc` 都是必填格（缺键＝400，见 `src/server/routers/comfyui_workflows.py` 的 `set_workflow_metadata_route`）。
      const payload = await requestJson({
        method: "PATCH",
        path: comfyuiWorkflowMetadataPath(workflowId),
        payload: { displayName: metadata.displayName, shortDesc: metadata.shortDesc },
      });
      return payload as ComfyUiWorkflowRow;
    },

    async deleteWorkflow(workflowId: string): Promise<ComfyUiDeleteResult> {
      const payload = await requestJson({
        method: "DELETE",
        path: comfyuiWorkflowPath(workflowId),
      });
      return payload as ComfyUiDeleteResult;
    },

    async importWorkflow(file: File): Promise<ComfyUiWorkflowRow> {
      const form = new FormData();
      form.append("file", file, file.name);
      let response: Response;
      try {
        response = await fetchImpl(`${options.baseUrl}${COMFYUI_WORKFLOWS_IMPORT_API_PATH}`, {
          method: "POST",
          body: form,
        });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        throw new ComfyUiLibraryApiError(0, undefined, `comfyui library request failed: ${message}`);
      }
      const payload = await readJsonBody(response);
      if (!response.ok) {
        throw readFailure(response.status, payload);
      }
      return (payload as { workflow: ComfyUiWorkflowRow }).workflow;
    },

    async preflight(workflowId: string): Promise<ComfyUiPreflightResult> {
      const payload = await requestJson({
        method: "POST",
        path: COMFYUI_WORKFLOWS_PREFLIGHT_API_PATH,
        payload: { workflow_id: workflowId },
      });
      return payload as ComfyUiPreflightResult;
    },

    async openWorkflow(
      workflowId: string,
      opts: { position?: { x: number; y: number } } = {},
    ): Promise<ComfyUiOpenResult> {
      // `target`/`open_editor` 两格是**形状校验**（服务端不消费效果）——见
      // `src/server/routers/comfyui_workflows.py` 的 `open_workflow_route`；值按后端默认：
      // `{target:"new", open_editor:false}`（`_require_open_target`／`_require_open_editor`）。
      const payload = await requestJson({
        method: "POST",
        path: comfyuiWorkflowOpenPath(workflowId),
        payload:
          opts.position === undefined
            ? { target: "new", open_editor: false }
            : { target: "new", open_editor: false, position: opts.position },
      });
      return payload as ComfyUiOpenResult;
    },

    async listManifestParamKeys(): Promise<ComfyUiManifestParamKeys> {
      const payload = await requestJson({
        method: "GET",
        path: COMFYUI_WORKFLOWS_PARAM_KEYS_API_PATH,
      });
      return payload as ComfyUiManifestParamKeys;
    },

    async openInComfyUi(workflowId: string): Promise<ComfyUiEditorOpenResult> {
      const payload = await requestJson({
        method: "POST",
        path: comfyuiWorkflowOpenInComfyUiPath(workflowId),
        payload: {},
      });
      return payload as ComfyUiEditorOpenResult;
    },

    async clearDeletedBindings(workflowId: string): Promise<ComfyUiClearBindingsResult> {
      const payload = await requestJson({
        method: "POST",
        path: comfyuiWorkflowClearDeletedBindingsPath(workflowId),
        payload: {},
      });
      return payload as ComfyUiClearBindingsResult;
    },
  };
}
