/** I 族二十条口的消费端（**不带 React**）。
 *
 * 本模块包含：
 * - 客户端方法（`listFiles` /
 *   `mkdir` / `rename` / `forkRename` / `move` / `copy` / `deleteFiles` / `writeContent` /
 *   `readContent` / `fileUrl` / `fileUrlById`）；
 * - 契约方是**后端**（`<repo>/src/server/routers/`），逐条核对、不猜：
 *
 * | 方法 | 路径 | 码 | 出网体 | 后端 |
 * |---|---|---|---|---|
 * | GET | `/api/workspace` | 200 | `{dir}` | `files_read.py:442` 的 `get_workspace` |
 * | POST | `/api/workspace` | **201** | `{ok, dir}`（无参、不写状态） | `files_read.py:448` 的 `set_workspace` |
 * | GET | `/api/files` | 200 | `{files, folders}` | `files_read.py:455` 的 `files_list` |
 * | GET | `/api/files/scan-media` | 200 | `{files}` | `files_read.py:466` 的 `scan_media` |
 * | GET | `/api/files/workspace-summary` | 200 | `{counts}` | `files_read.py:495` 的 `workspace_summary` |
 * | GET | `/api/files/mention-search` | 200 | `{items, truncated}` | `files_read.py:516` 的 `mention_search` |
 * | POST | `/api/files/check-conflicts` | **201** | `{ok, conflicts}` | `files_read.py:550` 的 `check_conflicts_route` |
 * | GET | `/api/files/dirs` | 200 | `{ok, dirs, errors?}` | `files_read.py:574` 的 `files_dirs` |
 * | GET | `/api/files/content` | 200 | `{content}` | `files_read.py:581` 的 `file_content` |
 * | GET | `/api/local-file` | 200 | 原字节 | `files_read.py:611` 的 `serve_local_file` |
 * | POST | `/api/files/mkdir` | **201**（撞同名文件 **409** `PATH_CONFLICT`——P-32） | `{ok}` | `file_writes.py:438` 的 `mkdir_route` |
 * | POST | `/api/files/rename` | **201** | `{ok, new_path, new_name}` | `file_writes.py:451` 的 `rename_route` |
 * | POST | `/api/files/fork-rename` | **201** | `{ok, new_path, new_id, new_name, type}` | `file_writes.py:466` 的 `fork_rename_route` |
 * | POST | `/api/files/move` | **201** | `{ok}` | `file_writes.py:485` 的 `move_route` |
 * | POST | `/api/files/copy` | **201** | `{ok}` | `file_writes.py:510` 的 `copy_route` |
 * | POST | `/api/files/duplicate` | **201** | `{duplicated}` | `file_writes.py:525` 的 `duplicate_route` |
 * | POST | `/api/files/delete` | **201** | `{ok}` | `file_writes.py:540` 的 `delete_route` |
 * | PUT | `/api/files/content` | 200 | `{ok, path, assetId?, enrollError?}` | `file_writes.py:555` 的 `write_content_route` |
 * | POST | `/api/files/adopt` | 200／**207** | `{paths, adopted, errors}` | `file_writes.py:584` 的 `adopt_route` |
 * | GET | `/files/id/{asset_id}` | 200／404 | 原字节 | `src/server/routers/files_by_id.py` 的 `serve_asset_file_by_id` |
 *
 * **请求体的键一个不多**：八条写口各有一个白名单 DTO（`src/server/routers/file_writes.py` 的 `_MKDIR_WHITELIST` 等六组常量），
 * 多给一个键回 400 `INVALID_REQUEST`（与标签族同一条闸）。
 *
 * **两处「不写状态」的坑（照后端，别按名字想）**：`POST /api/workspace` 名字叫 set、
 * 实际是读（`files_read.py:448` 的 `set_workspace` docstring 自己写明）；`content` 的 404 **有体**、`local-file` 的
 * 404 **无体**（`file_writes.py` 同级的两条路由，别统一）。
 */

import { resolveGatewayBaseUrl } from "../canvas/constants";
import {
  ADOPT_IDEMPOTENCY_HEADER,
  FILES_ADOPT_API_PATH,
  FILES_API_PATH,
  FILES_CHECK_CONFLICTS_API_PATH,
  FILES_CONTENT_API_PATH,
  FILES_COPY_API_PATH,
  FILES_DELETE_API_PATH,
  FILES_DIRS_API_PATH,
  FILES_DUPLICATE_API_PATH,
  FILES_FORK_RENAME_API_PATH,
  FILES_MENTION_SEARCH_API_PATH,
  FILES_MKDIR_API_PATH,
  FILES_MOVE_API_PATH,
  FILES_RENAME_API_PATH,
  FILES_SCAN_MEDIA_API_PATH,
  FILES_WORKSPACE_SUMMARY_API_PATH,
  LOCAL_FILE_API_PATH,
  WORKSPACE_API_PATH,
} from "./filesConstants";

/** 网关基址（与 `api/mediaUrl.ts` 的 `GATEWAY_BASE_URL` 同源：`resolveGatewayBaseUrl`）。 */
const GATEWAY_BASE_URL: string = resolveGatewayBaseUrl();

/** 按资产 id 取文件的路由前缀（本仓路由常量）。
 *
 * ⚠️ **故意不导出**：`export const X = "/files/id/"` 会被契约抽取器当成一条**路径声明**
 * （值以 `/` 开头），而后端那条路由归一后是 `/files/id/{}` —— 对不上就会红。
 * 这一条没有 UI 调用点（消费点在画布媒体面，本仓那处在
 * `nodes/MediaNode.tsx`＝本仓禁碰件），所以它照 A4 的做法留在**客户端层**（有单测），
 *  */
const ASSET_FILE_ROUTE_PREFIX = "/files/id/"; //

/** `scan-media` 的缺省条数（本仓路由常量，缺省 `limit = 3`）。 */
export const SCAN_MEDIA_DEFAULT_LIMIT = 3;

// ── 出网体形状（键名与后端一致，禁改名）────────────────────────────────

export interface WorkspaceInfo {
  dir: string;
}

/** `GET /api/files/mention-search` 的一条命中。
 * 后端出网体（`mention_search.py:_search_entry`，照）：
 * `{name, path, kind, score?, mtimeMs?}`——`kind` 是 `classify_kind` 的五档
 * （image/video/audio/text/other），`score` 只在带查询那一支、`mtimeMs` 只在
 * stat 得手时出（键整个缺席）。 */
export interface MentionSearchItem {
  name: string;
  path: string;
  kind: string;
  score?: number;
  mtimeMs?: number;
  [key: string]: unknown;
}

/** `GET /api/files/mention-search` 的应答体（`truncated` 恒出）。 */
export interface MentionSearchResult {
  items: MentionSearchItem[];
  truncated: boolean;
}

/** `readArrayField(data, "items")`（搜索框会话族打包产物中可搜）加 `truncated` 的读出：
 * 体不是对象、或 `items` 不是数组 → 空表。它挡的是"应答体形状不对"——不抛、不猜。 */
function readMentionSearchResult(body: unknown): MentionSearchResult {
  if (!body || typeof body !== "object") return { items: [], truncated: false };
  const row = body as Record<string, unknown>;
  return {
    items: Array.isArray(row.items) ? (row.items as MentionSearchItem[]) : [],
    truncated: row.truncated === true,
  };
}

export interface FileListEntry {
  name: string;
  path: string;
  type: string;
  folder: string;
  size: number;
  url: string;
  mtime: number;
}

export interface FileListResult {
  files: FileListEntry[];
  folders: string[];
}

export interface ScannedMediaFile {
  name: string;
  absolutePath: string;
  /** 文件修改时间（毫秒）。**默认缺席**：`scan-media` 只回 name/absolutePath；
   *  首页「最近作品」卡需要时间列，才用 `includeMtime=1` 走 opt-in 多要这一格（P-408）。 */
  mtimeMs?: number;
}

export interface WorkspaceMediaCounts {
  image: number;
  video: number;
  audio: number;
  text: number;
}

export interface FileConflict {
  name: string;
  sourcePath?: string;
  existingKind: "file" | "folder";
}

export interface CheckConflictItem {
  name: string;
  sourcePath?: string;
  kind?: "file" | "folder";
}

export interface FileDirsResult {
  ok: true;
  dirs: string[];
  errors?: { path: string; code: string }[];
}

export interface RenameResult {
  ok: true;
  new_path: string;
  new_name: string;
}

export interface ForkRenameResult {
  ok: true;
  new_path: string;
  new_id: string;
  new_name: string;
  type: string;
}

export interface DuplicatedFile {
  src: string;
  dst: string;
  id?: string;
  enrollError?: string;
}

export interface WriteContentResult {
  ok: true;
  path: string;
  assetId?: string;
  enrollError?: string;
}

export interface AdoptError {
  source: string;
  destination?: string;
  code: string;
  message: string;
}

export interface AdoptEntry {
  source: string;
  destination: string;
  attachment_id?: string;
}

export interface AdoptResult {
  paths: string[];
  adopted: AdoptEntry[];
  errors: AdoptError[];
}

// ── 失败面 ────────────────────────────────────────────────────────────

export class FilesApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "FilesApiError";
    this.status = status;
    this.code = code;
  }
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

async function readErrorBody(response: Response): Promise<{ code?: string; message?: string }> {
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    return {
      code: typeof body.code === "string" ? body.code : undefined,
      message: typeof body.message === "string" ? body.message : undefined,
    };
  } catch {
    // 空体（`local-file` 的 404 就是空体）——不是错误，回空对象让调用方按状态码说话。
    return {};
  }
}

// ── 取用型 URL（形状 F：浏览器自己去取，没有 fetch 调用点）──────────────

/** 绝对路径 → `/api/local-file?path=`（浏览器 `<img src>` 一族直接吃）。
 *
 * Why 单独存在：工作区**外**的文件（adopt 的源、桌面拖进来的原件）拿不到
 * 工作区相对路径，这时走的就是这条（`isAbsoluteLocalPath(source)`）。 */
export function localFileUrl(absolutePath: string, baseUrl: string = GATEWAY_BASE_URL): string {
  return `${baseUrl}${LOCAL_FILE_API_PATH}?path=${encodeURIComponent(absolutePath)}`;
}

/** 资产 id → `/files/id/:id`（本仓路由常量）。
 *
 * ⚠️ 后端那条路由**必须排在** `media_files` 的 `/files/{requested_path:path}` **之前**
 * （说明见 `src/server/routers/files_by_id.py` 的模块 docstring；`tests/files_by_id_test.py` 的 `test_次序判别_两种包含次序是两种行为` 盯着它），否则会被当成工作区相对路径。 */
export function assetFileUrl(assetId: string, baseUrl: string = GATEWAY_BASE_URL): string {
  return `${baseUrl}${ASSET_FILE_ROUTE_PREFIX}${encodeURIComponent(assetId)}`;
}

// ── 带查询串的路径构造器（函数形态，不是常量）────────────────────────

/** `GET /api/files/content?path=`。
 *
 * ⚠️ 这三条查询串走 `encodeURIComponent`（空格 → `%20`），**不是** `URLSearchParams`
 * （空格 → `+`）——那三条就是模板里直接 `encodeURIComponent`。
 * 两者服务端都解得开，但保持 `encodeURIComponent` 写法（规矩 #1），且 `+` 在少数反代上会被二次解码。
 *
 * ★ **基址由调用方给**（形制同 `filesMentionSearchPath`）：缺了它这一发在 vite dev
 * （5330）上落到 SPA 兜底、回一份 `index.html`（HTTP 200 假绿），`JSON.parse` 当场炸。 */
export function filesContentPath(relativePath: string, baseUrl: string): string {
  return `${baseUrl}${FILES_CONTENT_API_PATH}?path=${encodeURIComponent(relativePath)}`;
}

/** `GET /api/files/scan-media?dir=&limit=`。
 *
 * ★ **基址由调用方给**，但**缺省空串＝相对路径**——那是给既有调用方
 * `projects/projectMediaApi.ts` 留的：它**自己拼基址**（头注记着为什么自建），缺省换成
 * 非空值会把它拼成双前缀。本文件客户端一律**显式**传 `baseUrl`（回归测试钉着两个方向）。 */
export function filesScanMediaPath(
  directory: string,
  limit: number = SCAN_MEDIA_DEFAULT_LIMIT,
  baseUrl: string = "",
): string {
  return `${baseUrl}${FILES_SCAN_MEDIA_API_PATH}?dir=${encodeURIComponent(directory)}&limit=${limit}`;
}

/** `GET /api/files/scan-media?...&includeMtime=1`（P-408 首页「最近作品」卡的时间列）。
 *
 * 为什么单开一条构造器而不是在调用点拼后缀：本仓的路由契约抽取器按**函数返回值**认
 * 路径，调用点上再拼 `&includeMtime=1` 会被它当成路径的一部分（会红）。这里把
 * opt-in 放进查询串里，路由仍是 `/api/files/scan-media`；默认口 `filesScanMediaPath`
 * 的回体形状不变（后端默认回体逐项对照）。
 */
export function filesScanMediaDetailsPath(
  directory: string,
  limit: number = SCAN_MEDIA_DEFAULT_LIMIT,
  baseUrl: string = "",
): string {
  return `${baseUrl}${FILES_SCAN_MEDIA_API_PATH}?dir=${encodeURIComponent(directory)}&limit=${limit}&includeMtime=1`;
}

/** `GET /api/files/workspace-summary?dir=`。
 *
 * ★ **基址由调用方给**（同 `filesContentPath`）。 */
export function filesWorkspaceSummaryPath(directory: string, baseUrl: string): string {
  return `${baseUrl}${FILES_WORKSPACE_SUMMARY_API_PATH}?dir=${encodeURIComponent(directory)}`;
}

/** `GET /api/files/mention-search?workspace=&q=&limit=`（＋ 的拼法）。
 *
 * `q` 与 `limit` **只在有值时进查询串**（后端 DTO 的 `@IsString` 对 `undefined` 放行、
 * 对空串不放行是另一回事——这里的判据只是"别送空值上去"）。
 *
 * ★ **基址由调用方给**（形制＝`archive`／`luts`／`memory` 一族「带基址的具名构造器」，
 * 也＝两路搜索都写 `gatewayFetchFromBase(workspace.gatewayUrl, …)`）。
 *
 * ★ **本文件五条 GET 构造器现同一形制**（补齐其余四条——它们之前只产同源相对路径）。
 * Why 必须带基址：**核对**不带基址的 `/api/…` 在 vite dev（5330）上回的是 SPA 的
 * `index.html`（200 假绿），消费方会拿一坨 HTML 去 `JSON.parse`——同族于「日志说成了、
 * 目录是空的」。 */
export function filesMentionSearchPath(
  query: {
    workspace: string;
    q?: string;
    limit?: number;
  },
  baseUrl: string,
): string {
  const params = new URLSearchParams({ workspace: query.workspace });
  if (query.q !== undefined && query.q !== "") params.set("q", query.q);
  if (query.limit !== undefined) params.set("limit", String(query.limit));
  return `${baseUrl}${FILES_MENTION_SEARCH_API_PATH}?${params.toString()}`;
}

// ── 客户端 ────────────────────────────────────────────────────────────

export interface FilesClientOptions {
  /** 网关基址（缺省＝`resolveGatewayBaseUrl()`）。 */
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}

export interface ListFilesQuery {
  type?: string;
  sort?: string;
}

export interface WriteContentRequest {
  path: string;
  content: string;
  unique?: boolean;
  /** P-418：页面卸载路径的冲刷用——`fetch(..., { keepalive: true })` 让请求在页面
   *  销毁后仍送达（常规 fetch 会在 unload 时被浏览器中止）。**只进 fetch init，
   *  不进请求体**（写口的白名单 DTO 多一个键就 400）。 */
  keepalive?: boolean;
}

export interface FilesClient {
  getWorkspace(signal?: AbortSignal): Promise<WorkspaceInfo>;
  setWorkspace(signal?: AbortSignal): Promise<WorkspaceInfo & { ok: true }>;
  listFiles(query?: ListFilesQuery, signal?: AbortSignal): Promise<FileListResult>;
  scanMedia(
    directory: string,
    limit?: number,
    signal?: AbortSignal,
  ): Promise<{ files: ScannedMediaFile[] }>;
  workspaceSummary(
    directory: string,
    signal?: AbortSignal,
  ): Promise<{ counts: WorkspaceMediaCounts }>;
  mentionSearch(
    query: { workspace: string; q?: string; limit?: number },
    signal?: AbortSignal,
  ): Promise<MentionSearchResult>;
  checkConflicts(
    request: { items: CheckConflictItem[]; targetDir?: string },
    signal?: AbortSignal,
  ): Promise<{ ok: true; conflicts: FileConflict[] }>;
  listDirs(signal?: AbortSignal): Promise<FileDirsResult>;
  readContent(relativePath: string, signal?: AbortSignal): Promise<string>;
  writeContent(request: WriteContentRequest, signal?: AbortSignal): Promise<WriteContentResult>;
  mkdir(relativePath: string, signal?: AbortSignal): Promise<{ ok: true }>;
  rename(relativePath: string, newName: string, signal?: AbortSignal): Promise<RenameResult>;
  forkRename(relativePath: string, newName: string, signal?: AbortSignal): Promise<ForkRenameResult>;
  move(paths: string[], target: string, signal?: AbortSignal): Promise<{ ok: true }>;
  copy(paths: string[], target: string, signal?: AbortSignal): Promise<{ ok: true }>;
  duplicate(paths: string[], signal?: AbortSignal): Promise<{ duplicated: DuplicatedFile[] }>;
  deleteFiles(paths: string[], signal?: AbortSignal): Promise<{ ok: true }>;
  adopt(
    paths: string[],
    targetDir: string,
    operationId?: string,
    signal?: AbortSignal,
  ): Promise<AdoptResult>;
}

interface JsonRequest {
  method: string;
  path: string;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  /** 见 `WriteContentRequest.keepalive`（缺省不带这个键，普通请求不变）。 */
  keepalive?: boolean;
}

export function createFilesClient(options: FilesClientOptions = {}): FilesClient {
  const baseUrl = options.baseUrl ?? GATEWAY_BASE_URL;
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  async function handle<T>(response: Response): Promise<T> {
    if (!response.ok) {
      const { code, message } = await readErrorBody(response);
      throw new FilesApiError(
        response.status,
        code,
        message ?? `文件请求失败（HTTP ${response.status}）`,
      );
    }
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  async function requestJson<T>(request: JsonRequest): Promise<T> {
    const headers: Record<string, string> = { ...request.headers };
    let body: string | undefined;
    if (request.body !== undefined) {
      headers["content-type"] = "application/json";
      body = JSON.stringify(request.body);
    }
    try {
      const response = await doFetch(`${baseUrl}${request.path}`, {
        method: request.method,
        headers,
        body,
        signal: request.signal,
        // 只在真要 keepalive 时才出现这个键：其余请求的 init 形状与改前一致。
        ...(request.keepalive === true ? { keepalive: true } : {}),
      });
      return await handle<T>(response);
    } catch (error) {
      if (isAbortError(error)) throw error;
      if (error instanceof FilesApiError) throw error;
      const message = error instanceof Error ? error.message : String(error);
      throw new FilesApiError(0, undefined, message);
    }
  }

  /** 形状 C 的**外壳**：真正那一发写在调用点（`doFetch(构造器(...), { method: "GET" })`），
   * 这里只管错误映射与拆包——**基址是构造器的实参**（`…(…, baseUrl)`），路径构造必须在
   * 调用点**源码可读**（契约抽取器按那句写法认这条绳子，同 `canvasSearchClient.ts:111`）。 */
  async function getViaBuilder<T>(run: () => Promise<Response>): Promise<T> {
    try {
      return await handle<T>(await run());
    } catch (error) {
      if (isAbortError(error)) throw error;
      if (error instanceof FilesApiError) throw error;
      const message = error instanceof Error ? error.message : String(error);
      throw new FilesApiError(0, undefined, message);
    }
  }

  /** `GET /api/files` 的查询串（`urlWithParams` 形制：只把**有值**的参数拼进去）。
   *
   * ⚠️ 一处微差：无参数时发的是 `/api/files?`（尾随问号）——同一个路由、同等语义。
   * ★ **基址由调用方给**（同 `filesMentionSearchPath`，不取闭包是为了让它与其余
   * 四条构造器在调用点同形、一眼看得见基址从哪来）。 */
  function filesListPath(query: ListFilesQuery | undefined, baseUrl: string): string {
    const params = new URLSearchParams();
    if (query?.type !== undefined) params.set("type", query.type);
    if (query?.sort !== undefined) params.set("sort", query.sort);
    return `${baseUrl}${FILES_API_PATH}?${params.toString()}`;
  }

  return {
    getWorkspace(signal) {
      return requestJson<WorkspaceInfo>({ method: "GET", path: WORKSPACE_API_PATH, signal });
    },

    setWorkspace(signal) {
      // 无参、不写状态（`files_read.py:448` 的 `set_workspace`）——所以这一发**没有体**。
      return requestJson<WorkspaceInfo & { ok: true }>({
        method: "POST",
        path: WORKSPACE_API_PATH,
        signal,
      });
    },

    listFiles(query, signal) {
      return getViaBuilder<FileListResult>(() =>
        doFetch(filesListPath(query, baseUrl), { method: "GET", signal }),
      );
    },

    scanMedia(directory, limit, signal) {
      return getViaBuilder<{ files: ScannedMediaFile[] }>(() =>
        doFetch(filesScanMediaPath(directory, limit, baseUrl), { method: "GET", signal }),
      );
    },

    workspaceSummary(directory, signal) {
      return getViaBuilder<{ counts: WorkspaceMediaCounts }>(() =>
        doFetch(filesWorkspaceSummaryPath(directory, baseUrl), { method: "GET", signal }),
      );
    },

    mentionSearch(query, signal) {
      return getViaBuilder<unknown>(() =>
        doFetch(filesMentionSearchPath(query, baseUrl), { method: "GET", signal }),
      ).then(readMentionSearchResult);
    },

    checkConflicts(request, signal) {
      const body = { items: request.items, targetDir: request.targetDir };
      return requestJson<{ ok: true; conflicts: FileConflict[] }>({
        method: "POST",
        path: FILES_CHECK_CONFLICTS_API_PATH,
        body: stripUndefined(body),
        signal,
      });
    },

    listDirs(signal) {
      return requestJson<FileDirsResult>({ method: "GET", path: FILES_DIRS_API_PATH, signal });
    },

    async readContent(relativePath, signal) {
      const body = await getViaBuilder<{ content: string }>(() =>
        doFetch(filesContentPath(relativePath, baseUrl), { method: "GET", signal }),
      );
      return body.content;
    },

    writeContent(request, signal) {
      // `unique` 只在**真值**时进体（`unique2 ? {…, unique: true} : {…}`）；
      // 显式 `false` 与缺省同形（后端 `bool(payload.get("unique"))`）。
      const body: Record<string, unknown> = { path: request.path, content: request.content };
      if (request.unique) body.unique = true;
      return requestJson<WriteContentResult>({
        method: "PUT",
        path: FILES_CONTENT_API_PATH,
        body,
        signal,
        keepalive: request.keepalive,
      });
    },

    mkdir(relativePath, signal) {
      return requestJson<{ ok: true }>({
        method: "POST",
        path: FILES_MKDIR_API_PATH,
        body: { path: relativePath },
        signal,
      });
    },

    rename(relativePath, newName, signal) {
      return requestJson<RenameResult>({
        method: "POST",
        path: FILES_RENAME_API_PATH,
        body: { path: relativePath, new_name: newName },
        signal,
      });
    },

    forkRename(relativePath, newName, signal) {
      return requestJson<ForkRenameResult>({
        method: "POST",
        path: FILES_FORK_RENAME_API_PATH,
        body: { path: relativePath, new_name: newName },
        signal,
      });
    },

    move(paths, target, signal) {
      return requestJson<{ ok: true }>({
        method: "POST",
        path: FILES_MOVE_API_PATH,
        body: { paths, target },
        signal,
      });
    },

    copy(paths, target, signal) {
      return requestJson<{ ok: true }>({
        method: "POST",
        path: FILES_COPY_API_PATH,
        body: { paths, target },
        signal,
      });
    },

    duplicate(paths, signal) {
      return requestJson<{ duplicated: DuplicatedFile[] }>({
        method: "POST",
        path: FILES_DUPLICATE_API_PATH,
        body: { paths },
        signal,
      });
    },

    deleteFiles(paths, signal) {
      return requestJson<{ ok: true }>({
        method: "POST",
        path: FILES_DELETE_API_PATH,
        body: { paths },
        signal,
      });
    },

    adopt(paths, targetDir, operationId, signal) {
      // 幂等头**只在有值时**带上：给了非 UUID 会被后端 400（`file_writes.py` 的 `adopt_route` 校验）。
      const headers: Record<string, string> = {};
      if (operationId !== undefined) headers[ADOPT_IDEMPOTENCY_HEADER] = operationId;
      return requestJson<AdoptResult>({
        method: "POST",
        path: FILES_ADOPT_API_PATH,
        body: { paths, targetDir },
        headers,
        signal,
      });
    },
  };
}

/** `undefined` 的键不进体（`JSON.stringify` 本来就丢 `undefined`，这里显式一次
 * 是为了"体里没有这个键"这件事在源码里看得见）。 */
function stripUndefined(body: Record<string, unknown>): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(body)) {
    if (value !== undefined) result[key] = value;
  }
  return result;
}
