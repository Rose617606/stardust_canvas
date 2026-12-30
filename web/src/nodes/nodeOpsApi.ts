/** A 族「建节点面」七条口的消费端（**不带 React**）。
 *
 * 契约方是**后端**（`src/server/app.py` 的内联 `CanvasController` 那一族），逐条实读、不猜：
 *
 * | 方法 | 路径 | 码 | 出网体 | app.py |
 * |---|---|---|---|---|
 * | POST | `/api/canvas/nodes/delete` | **201** | `{removedNodeIds, removedEdgeIds}` | `delete_nodes_route`（`src/server/app.py:2767`） |
 * | POST | `/api/canvas/split-sub-images` | **200** | `{splitNodeIds, removed}` | `split_sub_images_route` |
 * | POST | `/api/canvas/text-node/apply-edits` | **201** | `{nodeId, status, …}`（**冲突也是 201**、不回正文） | `apply_edits_route` |
 * | POST | `/api/canvas/text-node/revert-edits` | **201** | `{nodeId, status, contentHash, content, results}`（**回全文**） | `revert_edits_route` |
 * | POST | `/api/canvas/table-node` | **201** | `{nodeId, tablePath, columnCount, rowCount, created}` | `table_node_route` |
 * | POST | `/api/canvas/add-node` | **201** | `{ok, nodeId}` | `add_node_route` |
 * | POST | `/api/canvas/file-node` | **201** | `{nodeId, assetId, fileType, viewMode, size, reused, warnings?}` | `file_node_route` |
 *
 * 三条会咬人的契约（逐条照后端，见 `app.py` 各路由 docstring）：
 *
 * 1. **`split-sub-images` 是 200，其余六条是 201**——这条路由的装饰器**显式**写了
 *    `@HttpCode(200)`，其余六条吃 HTTP 服务框架按方法给的 `CREATED` 默认值。
 *    **别把 201 推广到它**，也别把它的 200 推广到别人。
 * 2. **`apply-edits` 的「冲突」不是错误**：CAS 对不上与锚点冲突都回一个**正常响应**
 *    （`status:"conflict"` 在**体里**），所以这条路的失败面比别条窄——只有 400/404/500
 *    才抛。**与 `text-node` 改内容那条抛 409 刻意不同**。
 * 3. **`nodes/delete` 的 `nodeIds` 空表是 400**（DTO `@ArrayMinSize(1)`，
 *    实锚在 `src/server/app.py` 的 `_extract_valid_node_ids`）——服务层那句"空入参早退"是给内部调用者走的
 *    近路，路由这一格碰不到。所以这里**先在客户端挡下**（空表不发网）。
 */

import { resolveGatewayBaseUrl } from "../canvas/constants";
import {
  ADD_NODE_API_PATH,
  FILE_NODE_API_PATH,
  MAX_TEXT_EDITS_PER_REQUEST,
  NODES_DELETE_API_PATH,
  PLACEHOLDER_CLEANUP_API_PATH,
  SPLIT_SUB_IMAGES_API_PATH,
  TABLE_NODE_API_PATH,
  TEXT_NODE_APPLY_EDITS_API_PATH,
  TEXT_NODE_REVERT_EDITS_API_PATH,
} from "./nodeOpsConstants";

const GATEWAY_BASE_URL: string = resolveGatewayBaseUrl();

// ── 出网体形状（键名与后端一致，禁改名）────────────────────────────────

export interface DeleteNodesResult {
  removedNodeIds: string[];
  removedEdgeIds: string[];
}

export interface SplitSubImagesResult {
  splitNodeIds: string[];
  /** **这次拆出来的节点数**（服务 `updatedNodes.length`）——不是"删掉了几个"。 */
  removed: number;
}

export interface CanvasPosition {
  x: number;
  y: number;
}

export interface TableColumnInput {
  title?: string;
  type?: string;
  width?: number;
  visible?: boolean;
}

export interface TableRowInput {
  cells?: Record<string, unknown>;
}

export interface WriteTableNodeRequest {
  nodeId?: string;
  title?: string;
  position?: CanvasPosition;
  sourceNodeIds?: string[];
  columns?: TableColumnInput[];
  rows?: TableRowInput[];
  filter?: Record<string, unknown>;
  rowHeight?: string;
}

export interface WriteTableNodeResult {
  nodeId: string;
  tablePath: string;
  columnCount: number;
  rowCount: number;
  /** 建＝`true`／整份换掉一张已有表格＝`false`。 */
  created: boolean;
}

export interface CreateFileNodeRequest {
  assetPath: string;
  position?: CanvasPosition;
  sourceNodeIds?: string[];
  allowDuplicate?: boolean;
  viewMode?: string;
  width?: number;
  height?: number;
}

export interface CreateFileNodeResult {
  nodeId: string;
  assetId: string;
  fileType: string;
  viewMode: string;
  size: number;
  reused: boolean;
  warnings?: string[];
}

export interface AddNodeRequest {
  assetId: string;
  position?: CanvasPosition;
  sourceNodeId?: string;
  replaceNodeId?: string;
  targetNodeId?: string;
}

export interface AddNodeResult {
  ok: true;
  nodeId: string;
}

/** 一条锚点编辑（照后端 `AnchoredDocumentTextEditFields` 的形状，见 `src/server/dto_whitelist_models.py`）。 */
export interface AnchoredTextEdit {
  annotationId: string;
  targetIndex?: number;
  exact: string;
  prefix?: string;
  suffix?: string;
  occurrence?: number;
  replacement: string;
}

export interface ApplyEditsRequest {
  requestId?: string;
  editSessionId?: string;
  nodeId: string;
  expectedContentHash: string;
  edits: AnchoredTextEdit[];
}

export interface ApplyEditsResult {
  nodeId: string;
  /** `"applied"` / `"conflict"`——**冲突也走 2xx**（见模块头第 2 条）。 */
  status: string;
  contentHash?: string;
  appliedEdits?: unknown[];
}

export interface RevertEditsRequest {
  nodeId: string;
  edits: AnchoredTextEdit[];
}

export interface RevertEditsResult {
  nodeId: string;
  /** 部分成功也记 `"conflict"`（`appliedCount === edits.length ? applied : conflict`）。 */
  status: string;
  contentHash: string;
  /** **全文**——这一支把改完的正文整个回给客户端。 */
  content: string;
  results: unknown[];
}

// ── 失败面 ────────────────────────────────────────────────────────────

export class NodeOpsApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "NodeOpsApiError";
    this.status = status;
    this.code = code;
  }
}

/** `NodeOpsResponseParseError.bodySnippet` 的截断长度：给排障一眼，不给一份拷贝。 */
const BODY_SNIPPET_MAX_CHARS = 120;

/** 连上了、HTTP 也是 2xx，但**响应体不是 JSON** —— 与「压根没连上」必须分开的另一类。
 *
 * 病根（本文件修的就是它）：`response.json()` 的 SyntaxError 会落进 `postJson` 的兜底，
 * 被折成 `status 0`——而 `status 0` 正是"fetch 直接拒绝"用的同一个值。两种**修法相反**
 * 的病于是同一个症：真没连上（查后端进程）／连上了、回了 200 但回的东西不对
 * （查**路由/代理打偏**）。同例：`5330/api/files?` 曾回 **200 `text/html`**
 * （filesApi 假绿事故），当时是**人肉 curl** 才发现的。
 *
 * Why 新错误类、而不是把 `code` 编成 `INVALID_RESPONSE_BODY`：`code` 那一格的语义是
 * 「**后端错误体**里 `{code, message}` 说的那个码」（`readErrorBody` 现有语义如此）；这一支
 * 恰恰是"体都不是 JSON"——往那格里塞前端自造的码，会让下游把"后端说的"与"前端编的"
 * 混成一处。类名不同则一眼可辨（`instanceof`），且不动 `code` 的既有语义。
 *
 * Why 保留**真 status 与 content-type**（不折成 0）：`status 0` 的语义＝"**没有发生过
 * HTTP 交换**"（fetch 拒绝／本地前置挡下，如 `deleteNodes` 的空表早退）；解析失败时
 * 我们手里有真的 HTTP 码与 content-type，那正是能指向"打偏"的证据——折成 0 等于把
 * 已知信息扔掉。体开头留一小段，给排障一个当场可读的形状。
 */
export class NodeOpsResponseParseError extends NodeOpsApiError {
  /** 响应头的 `content-type`（没声明就空串）；`text/html` 这类值就是"打偏"的指纹。 */
  readonly contentType: string;
  /** 体开头（压过空白、截断）——排障用，不是完整体。 */
  readonly bodySnippet: string;

  constructor(status: number, contentType: string, bodySnippet: string, cause: unknown) {
    super(
      status,
      undefined,
      `节点请求回了 HTTP ${status}，但响应体不是 JSON（content-type: ${contentType || "<未声明>"}）` +
        `——是「连上了、回的东西不对」（查路由/代理打偏），不是「没连上」。体开头：${bodySnippet}`,
    );
    this.name = "NodeOpsResponseParseError";
    this.contentType = contentType;
    this.bodySnippet = bodySnippet;
    if (cause !== undefined) this.cause = cause;
  }
}

async function readErrorBody(response: Response): Promise<{ code?: string; message?: string }> {
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    return {
      code: typeof body.code === "string" ? body.code : undefined,
      message: typeof body.message === "string" ? body.message : undefined,
    };
  } catch {
    return {};
  }
}

/** `undefined` 的键不进体（后端每条 DTO 都是白名单闸，多一个键就 400）。 */
function withoutUndefined(body: Record<string, unknown>): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(body)) {
    if (value !== undefined) result[key] = value;
  }
  return result;
}

// ── 客户端 ────────────────────────────────────────────────────────────

export interface NodeOpsClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}

export interface NodeOpsClient {
  deleteNodes(nodeIds: string[], signal?: AbortSignal): Promise<DeleteNodesResult>;
  /** 删掉一张占位卡（**204**，成功无响应体 ⇒ `Promise<void>`）。 */
  cleanupPlaceholder(placeholderId: string, signal?: AbortSignal): Promise<void>;
  splitSubImages(
    request: { nodeId: string; imageIds: string[] },
    signal?: AbortSignal,
  ): Promise<SplitSubImagesResult>;
  writeTableNode(
    request: WriteTableNodeRequest,
    signal?: AbortSignal,
  ): Promise<WriteTableNodeResult>;
  createFileNode(
    request: CreateFileNodeRequest,
    signal?: AbortSignal,
  ): Promise<CreateFileNodeResult>;
  addNode(request: AddNodeRequest, signal?: AbortSignal): Promise<AddNodeResult>;
  applyEdits(request: ApplyEditsRequest, signal?: AbortSignal): Promise<ApplyEditsResult>;
  revertEdits(request: RevertEditsRequest, signal?: AbortSignal): Promise<RevertEditsResult>;
}

export function createNodeOpsClient(options: NodeOpsClientOptions = {}): NodeOpsClient {
  const baseUrl = options.baseUrl ?? GATEWAY_BASE_URL;
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  async function handle<T>(response: Response): Promise<T> {
    if (!response.ok) {
      const { code, message } = await readErrorBody(response);
      throw new NodeOpsApiError(
        response.status,
        code,
        message ?? `节点请求失败（HTTP ${response.status}）`,
      );
    }
    if (response.status === 204) return undefined as T;
    // Why 先 text 再手 parse（不用 `response.json()`）：解析失败时要拿得出**体的开头**当证据
    // ——`response.json()` 抛出来那一刻体已经被读完，事后一个字都拿不到；而"先复制再读"
    // 会把 happy path 的内存当代价（tee 的分支没人读就替对面缓冲）。
    // `Response.text()` 的 UTF-8 解码与 `json()` 同一套（都按规范剥 BOM）。
    // ★ 这条路抛出的 `NodeOpsResponseParseError` 是 `NodeOpsApiError` 的子类，
    // `postJson` 的兜底会直接重抛——不会被折成 status 0（见该类的 docstring）。
    const bodyText = await response.text();
    try {
      return JSON.parse(bodyText) as T;
    } catch (cause) {
      throw new NodeOpsResponseParseError(
        response.status,
        response.headers.get("content-type") ?? "",
        bodyText.slice(0, BODY_SNIPPET_MAX_CHARS).replace(/\s+/g, " "),
        cause,
      );
    }
  }

  async function postJson<T>(
    request: { method: string; path: string },
    body: unknown,
    signal?: AbortSignal,
  ): Promise<T> {
    try {
      const response = await doFetch(`${baseUrl}${request.path}`, {
        method: request.method,
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
        signal,
      });
      return await handle<T>(response);
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") throw error;
      if (error instanceof NodeOpsApiError) throw error;
      const message = error instanceof Error ? error.message : String(error);
      throw new NodeOpsApiError(0, undefined, message);
    }
  }

  return {
    deleteNodes(nodeIds, signal) {
      if (nodeIds.length === 0) {
        // 后端 DTO `@ArrayMinSize(1)`（`src/server/app.py` 的 `_extract_valid_node_ids`）——空表必 400，别发出去换一个 400。
        return Promise.reject(
          new NodeOpsApiError(0, undefined, "deleteNodes: nodeIds must not be empty"),
        );
      }
      return postJson<DeleteNodesResult>(
        { method: "POST", path: NODES_DELETE_API_PATH },
        { nodeIds },
        signal,
      );
    },

    cleanupPlaceholder(placeholderId, signal) {
      // 后端 `_extract_placeholder_id` 的 `@IsString() @IsNotEmpty()`：空串必 400，
      // 先在客户端挡下（与 `deleteNodes` 的空表早退同一条防御）。
      if (placeholderId.trim() === "") {
        return Promise.reject(
          new NodeOpsApiError(0, undefined, "cleanupPlaceholder: placeholderId must not be empty"),
        );
      }
      // 回 204、无响应体 ⇒ `handle` 走它那一支回 `undefined`（不是 `{}`）。
      return postJson<void>(
        { method: "POST", path: PLACEHOLDER_CLEANUP_API_PATH },
        { placeholderId },
        signal,
      );
    },

    splitSubImages(request, signal) {
      return postJson<SplitSubImagesResult>(
        { method: "POST", path: SPLIT_SUB_IMAGES_API_PATH },
        { nodeId: request.nodeId, imageIds: request.imageIds },
        signal,
      );
    },

    writeTableNode(request, signal) {
      return postJson<WriteTableNodeResult>(
        { method: "POST", path: TABLE_NODE_API_PATH },
        withoutUndefined({
          nodeId: request.nodeId,
          title: request.title,
          position: request.position,
          sourceNodeIds: request.sourceNodeIds,
          columns: request.columns,
          rows: request.rows,
          filter: request.filter,
          rowHeight: request.rowHeight,
        }),
        signal,
      );
    },

    createFileNode(request, signal) {
      return postJson<CreateFileNodeResult>(
        { method: "POST", path: FILE_NODE_API_PATH },
        withoutUndefined({
          assetPath: request.assetPath,
          position: request.position,
          sourceNodeIds: request.sourceNodeIds,
          allowDuplicate: request.allowDuplicate,
          viewMode: request.viewMode,
          width: request.width,
          height: request.height,
        }),
        signal,
      );
    },

    addNode(request, signal) {
      return postJson<AddNodeResult>(
        { method: "POST", path: ADD_NODE_API_PATH },
        withoutUndefined({
          assetId: request.assetId,
          position: request.position,
          sourceNodeId: request.sourceNodeId,
          replaceNodeId: request.replaceNodeId,
          targetNodeId: request.targetNodeId,
        }),
        signal,
      );
    },

    applyEdits(request, signal) {
      return postJson<ApplyEditsResult>(
        { method: "POST", path: TEXT_NODE_APPLY_EDITS_API_PATH },
        withoutUndefined({
          requestId: request.requestId,
          editSessionId: request.editSessionId,
          nodeId: request.nodeId,
          expectedContentHash: request.expectedContentHash,
          edits: request.edits,
        }),
        signal,
      );
    },

    revertEdits(request, signal) {
      return postJson<RevertEditsResult>(
        { method: "POST", path: TEXT_NODE_REVERT_EDITS_API_PATH },
        { nodeId: request.nodeId, edits: request.edits },
        signal,
      );
    },
  };
}

export { MAX_TEXT_EDITS_PER_REQUEST };
