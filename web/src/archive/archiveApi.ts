/** 项目归档客户端（B11 · N 族两条 zip 口）—— 形制照 `versions/textVersionsApi.ts`
 * ／`luts/lutsApi.ts`（带基址的具名构造器 ＋ `doFetch(构造器(...), { method: "POST" })`；
 * 契约对账的形状 C）。
 *
 * ## 两条全局口径
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}` ⇒ `ArchiveApiError(status, code?, message?)`。
 *   本族后端的码（`project_archive.py` 实读）：`INVALID_REQUEST`（400——DTO 首条消息／
 *   入参类：目的地落工作区内、归档不合规、路径不存在）、`INVALID_JSON`（400）、
 *   `PAYLOAD_TOO_LARGE`（413）、`INTERNAL_ERROR`（500）、
 *   `OPENCODE_SESSION_STORE_UNAVAILABLE`（503——五条内部口的差异 2 号；zip 两条不走它）。
 *
 * ## 体（**宽收**，键一个不多）
 *
 * 两条路由无 whitelist（自创面），但**给了就必须是非空字符串**（空串回 400
 * `should not be empty`）⇒ 客户端对空串**不发这个键**（`destPath`／`destDir`）。
 */

import {
  ARCHIVE_EXPORT_DEST_KEY,
  ARCHIVE_IMPORT_DEST_KEY,
  ARCHIVE_IMPORT_ZIP_KEY,
  archiveExportZipPath,
  archiveImportZipPath,
  type ArchiveExportResult,
  type ArchiveImportResult,
} from "./archiveConstants";

export type { ArchiveExportResult, ArchiveImportResult } from "./archiveConstants";

export class ArchiveApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "ArchiveApiError";
    this.status = status;
    this.code = code;
  }
}

export interface ArchiveClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface ArchiveClient {
  /** `POST /api/projects/archive/export-zip`——不给落点 ⇒ 服务端按缺省造
   * （工作区同级目录 `<项目名>-<时间戳>.zip`）。 */
  exportProjectZip(destPath?: string): Promise<ArchiveExportResult>;
  /** `POST /api/projects/archive/import-zip`——不给落点目录 ⇒ 服务端按缺省造
   * （工作区同级目录下、按归档原名新建）。 */
  importProjectZip(params: { zipPath: string; destDir?: string }): Promise<ArchiveImportResult>;
}

const readJsonBody = async (response: Response): Promise<unknown> => {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
};

function readFailure(status: number, payload: unknown): ArchiveApiError {
  const record =
    typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : typeof record.error === "string"
        ? record.error
        : `project archive request failed with HTTP ${status}`;
  return new ArchiveApiError(status, code, message);
}

/** 「给了才发」的判据：undefined／空串／纯空白都不发（服务端对空串回 400）。 */
function optionalPath(value: string | undefined): string | undefined {
  if (value === undefined) return undefined;
  const trimmed = value.trim();
  return trimmed === "" ? undefined : trimmed;
}

export function createArchiveClient(options: ArchiveClientOptions): ArchiveClient {
  // Why 构造期校验：baseUrl 缺失时每个方法都会拼出坏 URL，fetch 的报错会把排障引向网络。
  if (!options.baseUrl) {
    throw new Error("ArchiveClient: baseUrl is required");
  }
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  const call = async <T>(run: () => Promise<Response>): Promise<T> => {
    let response: Response;
    try {
      response = await run();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new ArchiveApiError(0, undefined, `project archive request failed: ${message}`);
    }
    const payload = await readJsonBody(response);
    if (!response.ok) {
      throw readFailure(response.status, payload);
    }
    return payload as T;
  };

  return {
    exportProjectZip(destPath) {
      const body: Record<string, unknown> = {};
      const destination = optionalPath(destPath);
      if (destination !== undefined) body[ARCHIVE_EXPORT_DEST_KEY] = destination;
      return call<ArchiveExportResult>(() =>
        doFetch(archiveExportZipPath(options.baseUrl), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }),
      );
    },

    importProjectZip(params) {
      const body: Record<string, unknown> = { [ARCHIVE_IMPORT_ZIP_KEY]: params.zipPath.trim() };
      const destination = optionalPath(params.destDir);
      if (destination !== undefined) body[ARCHIVE_IMPORT_DEST_KEY] = destination;
      return call<ArchiveImportResult>(() =>
        doFetch(archiveImportZipPath(options.baseUrl), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }),
      );
    },
  };
}
