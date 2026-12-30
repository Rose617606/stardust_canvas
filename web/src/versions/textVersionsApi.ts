/** 文本版本客户端 —— 九条口，形制照 `filesApi` 的"具名构造器 + `doFetch`"
 * 一族（`doFetch(构造器(...), { method: "X" })`；参数化路径全部走具名构造器，
 * 契约对账的**形状 C** 认的就是这个形状）。
 *
 * ## 契约对账
 *
 * 九个请求点＝九个具名构造器（全在 `textVersionConstants.ts`）。**两个查询键的位置**：
 * - 清单：`?assetId=&path=`（两个键给了才带）；
 * - 正文：`?offset=&limit=`（offset 恒发，limit 给了才发）；
 * - 差异：`?from=` 必发，`to`/`offset`/`limit` 给了才发。
 *
 * ## 两条全局口径
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}` ⇒ `TextVersionsApiError(status, code?, message?)`。
 *   ★ 后端逐族新码（`text_versions.py` 的 `TEXT_VERSION_*_CODE` 常量块）：`TEXT_VERSION_NOT_FOUND`／
 *   `TEXT_VERSION_DOCUMENT_NOT_FOUND`／`TEXT_VERSION_BUDGET_EXCEEDED`（413）等。
 */

import {
  TEXT_VERSION_CONTENT_PAGE_BYTES,
  textVersionContentPath,
  textVersionMaterializePath,
  textVersionPath,
  textVersionRestorePath,
  textVersionsCollectionPath,
  textVersionsDiffPath,
  textVersionsListPath,
  textVersionsSummarizePath,
  type TextVersionContent,
  type TextVersionDiff,
  type TextVersionListResult,
  type TextVersionMaterializeResult,
  type TextVersionRestoreResult,
  type TextVersionRow,
  type TextVersionSaveResult,
  type TextVersionSummary,
} from "./textVersionConstants";

export type {
  TextVersionContent,
  TextVersionDiff,
  TextVersionDiffHunk,
  TextVersionDiffLine,
  TextVersionListResult,
  TextVersionMaterializeResult,
  TextVersionQuota,
  TextVersionRestoreResult,
  TextVersionRow,
  TextVersionSaveResult,
  TextVersionSummary,
} from "./textVersionConstants";

export class TextVersionsApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "TextVersionsApiError";
    this.status = status;
    this.code = code;
  }
}

/** 存版本请求体（`SaveTextVersionDto`，`src/server/routers/text_versions.py` 的 `_save_body_gate`：六键白名单，全可选）。 */
export interface TextVersionSaveRequest {
  assetId?: string;
  path?: string;
  title?: string;
  note?: string;
  noteSource?: "manual" | "ai";
  nodeId?: string;
}

/** 改名/改备注请求体（`UpdateTextVersionDto`，`src/server/routers/text_versions.py` 的 `_update_body_gate`：四键白名单）。 */
export interface TextVersionUpdateRequest {
  title?: string;
  note?: string;
  noteSource?: "manual" | "ai";
  pinned?: boolean;
}

export interface TextVersionsClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface TextVersionsClient {
  listVersions(ref: { assetId?: string; path?: string }): Promise<TextVersionListResult>;
  saveVersion(request: TextVersionSaveRequest): Promise<TextVersionSaveResult>;
  summarizeVersion(request: {
    assetId?: string;
    path?: string;
    versionId?: string;
    baseVersionId?: string;
  }): Promise<TextVersionSummary>;
  readVersionContent(
    versionId: string,
    range?: { offset?: number; limit?: number },
  ): Promise<TextVersionContent>;
  diffVersion(params: {
    from: string;
    to?: string;
    offset?: number;
    limit?: number;
  }): Promise<TextVersionDiff>;
  restoreVersion(
    versionId: string,
    body?: { autoSnapshotNote?: string; nodeId?: string },
  ): Promise<TextVersionRestoreResult>;
  materializeVersion(versionId: string): Promise<TextVersionMaterializeResult>;
  updateVersion(versionId: string, patch: TextVersionUpdateRequest): Promise<TextVersionRow>;
  removeVersion(versionId: string): Promise<{ ok: boolean }>;
}

const readJsonBody = async (response: Response): Promise<unknown> => {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
};

function readFailure(status: number, payload: unknown): TextVersionsApiError {
  const record =
    typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : typeof record.error === "string"
        ? record.error
        : `text versions request failed with HTTP ${status}`;
  return new TextVersionsApiError(status, code, message);
}

export function createTextVersionsClient(options: TextVersionsClientOptions): TextVersionsClient {
  // Why 构造期校验：baseUrl 缺失时每个方法都会拼出坏 URL，fetch 的报错会把排障引向网络。
  if (!options.baseUrl) {
    throw new Error("TextVersionsClient: baseUrl is required");
  }
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  // Why 这一层：九条口共用的"发→读→判"三步；**请求点本身**留在各方法里
  // （契约对账的**形状 C** 认的是源码里那句 `doFetch(构造器(...), { method: "X" })`）。
  const handle = async <T>(response: Response): Promise<T> => {
    const payload = await readJsonBody(response);
    if (!response.ok) {
      throw readFailure(response.status, payload);
    }
    return payload as T;
  };

  const call = async <T>(run: () => Promise<Response>): Promise<T> => {
    try {
      return await handle<T>(await run());
    } catch (error) {
      if (error instanceof TextVersionsApiError) throw error;
      const message = error instanceof Error ? error.message : String(error);
      throw new TextVersionsApiError(0, undefined, `text versions request failed: ${message}`);
    }
  };

  // Why 不用一个 jsonInit 助手：请求点必须在**调用点直接可读**（契约抽取器按那句源码
  // 认这条绳子，同例 `files/filesApi.ts` 的 `getViaBuilder`；行号会漂，
  // 只留符号名，不再引行号）。
  const JSON_HEADERS = { "Content-Type": "application/json" };

  return {
    listVersions(ref) {
      return call<TextVersionListResult>(() =>
        doFetch(textVersionsListPath(ref, options.baseUrl), { method: "GET" }),
      );
    },

    saveVersion(request) {
      // 体只带给了的键（只展开存在的键）；一个都没给＝空对象体。
      const body: Record<string, unknown> = {};
      if (request.assetId) body.assetId = request.assetId;
      if (request.path) body.path = request.path;
      if (request.title !== undefined) body.title = request.title;
      if (request.note !== undefined) body.note = request.note;
      if (request.noteSource) body.noteSource = request.noteSource;
      if (request.nodeId) body.nodeId = request.nodeId;
      return call<TextVersionSaveResult>(() =>
        doFetch(textVersionsCollectionPath(options.baseUrl), {
          method: "POST",
          headers: JSON_HEADERS,
          body: JSON.stringify(body),
        }),
      );
    },

    summarizeVersion(request) {
      const body: Record<string, unknown> = {};
      if (request.assetId) body.assetId = request.assetId;
      if (request.path) body.path = request.path;
      if (request.versionId) body.versionId = request.versionId;
      if (request.baseVersionId) body.baseVersionId = request.baseVersionId;
      return call<TextVersionSummary>(() =>
        doFetch(textVersionsSummarizePath(options.baseUrl), {
          method: "POST",
          headers: JSON_HEADERS,
          body: JSON.stringify(body),
        }),
      );
    },

    readVersionContent(versionId, range) {
      const offset = range?.offset ?? 0;
      return call<TextVersionContent>(() =>
        doFetch(textVersionContentPath(versionId, offset, range?.limit, options.baseUrl), {
          method: "GET",
        }),
      );
    },

    diffVersion(params) {
      return call<TextVersionDiff>(() =>
        doFetch(textVersionsDiffPath(params, options.baseUrl), { method: "GET" }),
      );
    },

    restoreVersion(versionId, body) {
      const request: Record<string, unknown> = {};
      if (body?.autoSnapshotNote) request.autoSnapshotNote = body.autoSnapshotNote;
      if (body?.nodeId) request.nodeId = body.nodeId;
      return call<TextVersionRestoreResult>(() =>
        doFetch(textVersionRestorePath(versionId, options.baseUrl), {
          method: "POST",
          headers: JSON_HEADERS,
          body: JSON.stringify(request),
        }),
      );
    },

    materializeVersion(versionId) {
      // 无请求体绑定：`src/server/routers/text_versions.py` 的 `materialize_version` 不读 body——本文件发空对象体。
      return call<TextVersionMaterializeResult>(() =>
        doFetch(textVersionMaterializePath(versionId, options.baseUrl), {
          method: "POST",
          headers: JSON_HEADERS,
          body: JSON.stringify({}),
        }),
      );
    },

    updateVersion(versionId, patch) {
      return call<TextVersionRow>(() =>
        doFetch(textVersionPath(versionId, options.baseUrl), {
          method: "PATCH",
          headers: JSON_HEADERS,
          body: JSON.stringify(patch),
        }),
      );
    },

    removeVersion(versionId) {
      return call<{ ok: boolean }>(() =>
        doFetch(textVersionPath(versionId, options.baseUrl), { method: "DELETE" }),
      );
    },
  };
}

export { TEXT_VERSION_CONTENT_PAGE_BYTES };
