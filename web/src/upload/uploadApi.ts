/** H1 上传管的传输面 —— 五条口。
 *
 * | 这一条 | 路由 | 出网 / 回执 |
 * |---|---|---|
 * | 传一个文件 | `POST /api/upload` | multipart `file`（+ 可选 `staging=true`）→ `{ok, relative, id?, staged?, enrollError?}` |
 * | 提交暂存 | `POST /api/upload/commit` | `{paths, operationId, contextPaths?}` → `{committed:[{from,to}], attachment_refs?}` |
 * | 收尾 | `POST /api/upload/commit/finalize` | `{operationId}` → `acknowledged / terminal / retry` |
 * | 撤销提交 | `POST /api/upload/commit/abort` | `{operationId, paths}` → `aborted / pending` |
 * | 删暂存 | `POST /api/upload/staging/delete` | `{paths}` → best-effort，失败吞掉 |
 *
 * ## ★ 为什么 `deleteStagedFiles` 失败只 warn、不抛（**有意为之，不是吞错**）
 *
 * 它是**提交/放弃之后的一次清理**，不是用户这一发请求的结果：
 * - 失败留下的只是工作区里的临时文件（下次上传/清理还能再删），**不损坏任何用户数据**；
 * - 抛错会打断正在收尾的上传/发布流程——用户的文件其实已经提交成功，却因为
 *   "暂存目录没扫干净"收到一条失败提示，属于用噪音换假安全；
 * - 这一格的设计就是清理失败不拦主流程：`catch` 后加一行 `warn` 留痕，
 *   排障从日志看，不占上屏面。
 *
 * ⇒ A 档第 5 处判定：**有意如此，不改行为**（与其余四处"后端原因
 * 被吞"不同——那条链上**没有需要用户看见的失败**）。
 *
 * ## 本仓走到哪两条（另记）
 *
 * 界面这一批只消费 `uploadFile`（**直传**那一支，画布文件选择器与插件上传的链）
 * + `listAssets`。`commitFiles / finalizeCommit / abortCommit / deleteStagedFiles`
 * 是聊天附件那条 staging → commit → finalize 链的四条口：本仓只做传输面
 * （形制与错误映射照设计），消费方是下一批（资产面板 / 暂存流）。
 *
 * ## 三条全局口径
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，不静默（与 `createTextNodeApi` 同款）；
 * - 非 2xx 一律读 `{code, message}`（upload 那条还要读 `error` / `error_code` 两格别名
 *   ——按 `message ?? error` / `error_code ?? code` 取）；
 * - 形状不对 = 契约破裂：当场抛，不拿半个回执去当成功（`uploadCommitResponse` 那套
 *   逐条校验）。
 */

import { AssetIndexClient } from "../tags/assetIndex";
import { createMiscClient } from "../misc/miscApi";
import { convertHeicFileForUpload, type HeicPreviewFn } from "./heicUpload";
import { mediaAssetsForKind, type MediaAssetOption, type MediaKind } from "./mediaKinds";
import {
  IMPORT_EXTERNAL_API_PATH,
  IMPORT_URL_API_PATH,
  UPLOAD_API_PATH,
  UPLOAD_COMMIT_ABORT_API_PATH,
  UPLOAD_COMMIT_API_PATH,
  UPLOAD_COMMIT_FINALIZE_API_PATH,
  UPLOAD_STAGING_DELETE_API_PATH,
} from "./uploadConstants";

/**
 * 后端 422 体里那个业务码（`upload_commit.py` 的 `error_code` 键）。
 *
 * ⚠️ **绑定名不等于值**是有意的：契约对账的抽取器会把「字面量恰好等于某个导出常量名」
 * 的串当作符号再解析一次（自引用 → 递归过深 → 整套用例炸）。值一个字符都不许动
 * （它是与后端 `canvas/upload_commit.py` 一致的业务码）——所以动的只能是名字。
 */
export const UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_CODE = "UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED";

/** 一次上传的回执（五格，`ok`/`relative` 必带）。 */
export interface UploadedFile {
  /** 工作区相对路径（POSIX）——它就是建媒体卡时写的 `assetPath`。 */
  relative: string;
  path: string;
  staged: boolean;
  /** 入册 id；直传那一支才有（staging 那一支不入册）。 */
  assetId?: string;
  /** 入册失败的缘故（`enrollError`）：文件在、册没入上。 */
  enrollError?: string;
}

export interface UploadCommitMapping {
  from: string;
  to: string;
}

export interface UploadCommitResult {
  committed: UploadCommitMapping[];
  attachmentRefs: { path: string; attachmentId: string }[];
}

/** `finalize` 的三个下场。 */
export type CommitFinalizeOutcome = "acknowledged" | "terminal" | "retry";

/** `abort` 的两个下场（**只有这两个**）。
 *
 * 判定：非 2xx 与网络失败都回 `pending`——抛错写在 `try` 里面、被自家 `catch`
 * 接住，所以连非 2xx 也回 `pending`。
 */
export type CommitAbortOutcome = "aborted" | "pending";

/** 导入族（H2/H3）回执里的一行。三口共用形状：`{id, path, type}`（import-url 多一个 `url`）。 */
export interface ImportedAssetRow {
  assetId: string;
  path: string;
  /** import-url 那一支才有（回执里带来源 URL）。 */
  url?: string;
}

/** 导入族回执：`imported` ＋（逐条失败时）`errors`——**逐条失败不炸批**（后端语义）。 */
export interface ImportResult {
  imported: ImportedAssetRow[];
  errors: { path: string; error: string }[];
}

/** 上传族请求失败。带 HTTP 状态码与后端业务码（`{code, message}` 错误体）。 */
export class UploadApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "UploadApiError";
    this.status = status;
    this.code = code;
  }
}

/**
 * 文件系统不支持安全发布（422）——为这一格单独一个错误类型
 * （`UploadCommitUnsupportedError`），调用方要能只接住它。
 */
export class UploadCommitUnsupportedError extends UploadApiError {
  constructor(status: number, message: string) {
    super(status, UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_CODE, message);
    this.name = "UploadCommitUnsupportedError";
  }
}

export interface UploadClient {
  /** 列工作区里该类型的媒体资产（`GET /api/assets` + 类型过滤）。 */
  listAssets(kind: MediaKind): Promise<MediaAssetOption[]>;
  /** 传一个文件进工作区；`staging: true` 走暂存世代目录。 */
  uploadFile(file: File, opts?: { staging?: boolean }): Promise<UploadedFile>;
  /** 把暂存文件提交为工作区里的正式文件（哈希 → 原子发布）。 */
  commitFiles(
    paths: readonly string[],
    operationId: string,
    contextPaths?: readonly string[],
  ): Promise<UploadCommitResult>;
  finalizeCommit(operationId: string): Promise<CommitFinalizeOutcome>;
  abortCommit(operationId: string, paths: readonly string[]): Promise<CommitAbortOutcome>;
  /** best-effort：失败只记日志，不抛。 */
  deleteStagedFiles(paths: readonly string[]): Promise<void>;
  /**
   * H2：把工作区**外**的文件（绝对路径）带进工作区。
   *
   * 规则：空表**不发网**；非 2xx 抛；
   * 回执 `imported` 只留**带非空 id 与 path** 的行（形状闸）。
   */
  importExternal(absolutePaths: readonly string[]): Promise<ImportResult>;
  /**
   * H3：从 URL 拉取（后端有 SSRF 门；逐条失败落 `errors[]`，**不炸批**）。
   *
   * 本文件是本仓自建的 UI 入口，传输面形状照后端契约
   * （`files_import.py` 的 `import_urls`）。
   */
  importUrls(urls: readonly string[]): Promise<ImportResult>;
}

export interface UploadClientOptions {
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
  /**
   * HEIC 预转换口（P-310）。缺省＝`createMiscClient({ baseUrl }).previewHeic`
   * （既有 `POST /api/media/heic-preview`，零新 API）。
   *
   * Why 放构造参数：上传咽嘴里要换文件格式，但换法本身（端点、四级解码链）属于
   * misc 客户端；这里只留一个可换的口，测试不用为"转 HEIC"搭真网络。
   */
  heicPreview?: HeicPreviewFn;
}

export function createUploadClient(options: UploadClientOptions): UploadClient {
  // Why 构造期校验：baseUrl 缺失时拼出坏 URL，fetch 的报错会把排障引向网络而不是配置
  // （与 `createTextNodeViaApi` / `createGenerationTaskClient` 同一条防御）。
  if (!options.baseUrl) {
    throw new Error("createUploadClient: baseUrl is required");
  }
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));
  const assetIndex = new AssetIndexClient({ baseUrl: options.baseUrl, fetchImpl });
  // 构造期只建口、不发网：非 HEIC 上传一个额外请求都不多；HEIC 才走 `previewHeic`
  // （默认实现是 misc 客户端那一支，与既有端点同一份契约）。
  // Why 懒建：默认实现依赖 misc 客户端——它不该在"创建上传客户端"这一刻就左右成败，
  // 只有真遇到 HEIC 时才需要它（也让非 HEIC 路径连一个对象都不多建）。
  let defaultHeicPreview: HeicPreviewFn | null = null;
  const heicPreview: HeicPreviewFn =
    options.heicPreview ??
    ((filename, bytes) => {
      defaultHeicPreview ??= createMiscClient({ baseUrl: options.baseUrl }).previewHeic;
      return defaultHeicPreview(filename, bytes);
    });

  /**
   * 一条 JSON 请求。**请求点写成描述表 `{ method, path }`**（形状照
   * `tags/canvasTagsClient.ts` 的 `requestJson` 一族的调用点）：契约对账的抽取器
   * 认的正是这个形状，`path` 必须是**能静态解析的常量表达式**——写成
   * `postJson(UPLOAD_API_PATH, body)` 这种"路径当参数"的形状，抽取器会解析成
   * `{}`（=一个参数段），五条声明就上不了绳（那等于没有绳子）。
   */
  async function requestJson(init: {
    method: string;
    path: string;
    payload?: unknown;
  }): Promise<Response> {
    try {
      return await fetchImpl(`${options.baseUrl}${init.path}`, {
        method: init.method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(init.payload),
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new UploadApiError(0, undefined, `upload request failed: ${message}`);
    }
  }

  return {
    async listAssets(kind: MediaKind): Promise<MediaAssetOption[]> {
      // 复用资产索引那条线（`GET /api/assets` 只有一份实现；契约对账里那条声明
      // 已经在账上），过滤判据只有 `mediaAssetsForKind` 一份。
      return mediaAssetsForKind(await assetIndex.getAssets(), kind);
    },

    async uploadFile(file: File, opts?: { staging?: boolean }): Promise<UploadedFile> {
      // P-310：HEIC 在进 FormData 之前换成 JPEG。做在咽喉里 ⇒ 四个选图宿主
      // （建卡菜单/详细编辑/图片落点/聊天附件）一起受益，且新增宿主不会漏。
      // 非 HEIC 直接返回同一实例：文件名、类型、字节与这条改动之前完全一致。
      const preparedFile = await convertHeicFileForUpload(file, heicPreview);
      const form = new FormData();
      form.append("file", preparedFile, preparedFile.name);
      if (opts?.staging) {
        // 只有这一格会带 `staging`。
        form.append("staging", "true");
      }

      let response: Response;
      try {
        response = await fetchImpl(`${options.baseUrl}${UPLOAD_API_PATH}`, {
          method: "POST",
          body: form,
        });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        throw new UploadApiError(0, undefined, `upload failed: ${message}`);
      }

      if (!response.ok) {
        const { code, message } = await readErrorBody(response);
        throw new UploadApiError(
          response.status,
          code,
          message ?? `upload failed with status ${response.status}`,
        );
      }

      let payload: unknown;
      try {
        payload = await response.json();
      } catch {
        throw new UploadApiError(
          response.status,
          undefined,
          `upload response is not valid JSON (status ${response.status})`,
        );
      }
      const record =
        typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
      // 判据：回执里必须有非空相对路径，否则按契约破裂抛。
      if (record.ok !== true || typeof record.relative !== "string" || record.relative.length === 0) {
        throw new UploadApiError(
          response.status,
          undefined,
          "upload failed: missing relative path in response",
        );
      }
      return {
        relative: record.relative,
        path: typeof record.path === "string" ? record.path : record.relative,
        staged: record.staged === true,
        assetId: typeof record.id === "string" && record.id.length > 0 ? record.id : undefined,
        enrollError: typeof record.enrollError === "string" ? record.enrollError : undefined,
      };
    },

    async commitFiles(
      paths: readonly string[],
      operationId: string,
      contextPaths?: readonly string[],
    ): Promise<UploadCommitResult> {
      const body: Record<string, unknown> = { paths: [...paths], operationId };
      if (contextPaths !== undefined && contextPaths.length > 0) {
        // 非空才带。
        body.contextPaths = [...contextPaths];
      }
      const response = await requestJson({ method: "POST", path: UPLOAD_COMMIT_API_PATH, payload: body });
      if (!response.ok) {
        const { code, message } = await readErrorBody(response);
        if (code === UPLOAD_COMMIT_SAFE_PUBLISH_UNSUPPORTED_CODE) {
          throw new UploadCommitUnsupportedError(
            response.status,
            message ?? "workspace filesystem does not support safe attachment publishing",
          );
        }
        throw new UploadApiError(
          response.status,
          code,
          message ?? `upload commit HTTP ${response.status}`,
        );
      }
      let payload: unknown;
      try {
        payload = await response.json();
      } catch {
        throw new UploadApiError(response.status, undefined, "invalid upload commit response");
      }
      const parsed = readCommitResponse(payload, paths);
      if (parsed === null) {
        throw new UploadApiError(response.status, undefined, "invalid upload commit response");
      }
      return parsed;
    },

    async finalizeCommit(operationId: string): Promise<CommitFinalizeOutcome> {
      let response: Response;
      try {
        response = await requestJson({
          method: "POST",
          path: UPLOAD_COMMIT_FINALIZE_API_PATH,
          payload: { operationId },
        });
      } catch (error) {
        // 这一格也按"待重试"收（只有 404/410 判 terminal）。
        if (error instanceof UploadApiError && error.code === undefined && error.status === 0) {
          return "retry";
        }
        throw error;
      }
      if (response.ok) return "acknowledged";
      return response.status === 404 || response.status === 410 ? "terminal" : "retry";
    },

    async abortCommit(operationId: string, paths: readonly string[]): Promise<CommitAbortOutcome> {
      if (paths.length === 0) return "aborted"; //
      // ★ 失败面：**只有两个下场**——`aborted` / `pending`。任何失败
      // （网络层、400/500、连同 409）都落回 `"pending"`；调用方
      // `requestCommittedFileAbort` 用 `Promise.all` 且**不接错误**——
      // "永不回抛"是那条链的承重性质。500 那格有牙（`uploadApi.test.ts`）。
      let response: Response;
      try {
        response = await requestJson({
          method: "POST",
          path: UPLOAD_COMMIT_ABORT_API_PATH,
          payload: { operationId, paths: [...paths] },
        });
      } catch (error) {
        // 网络层失败：打一句 warn、回 `pending`。
        const message = error instanceof Error ? error.message : String(error);
        console.warn("[upload] commit abort remains pending:", message);
        return "pending";
      }
      if (response.ok) return "aborted";
      if (response.status === 409) return "pending"; // 409 = 发布在途，这一格**不打 warn**
      console.warn(`[upload] commit abort remains pending: HTTP ${response.status}`);
      return "pending";
    },

    async deleteStagedFiles(paths: readonly string[]): Promise<void> {
      if (paths.length === 0) return; //
      try {
        const response = await requestJson({
          method: "POST",
          path: UPLOAD_STAGING_DELETE_API_PATH,
          payload: { paths: [...paths] },
        });
        if (!response.ok) {
          console.warn("[upload] delete staged files failed:", response.status);
        }
      } catch (error) {
        // 清理失败只留痕，不打断收尾（best-effort）。
        console.warn("[upload] delete staged files failed:", error);
      }
    },

    async importExternal(absolutePaths: readonly string[]): Promise<ImportResult> {
      // 空表直接回空、**不发网**。
      if (absolutePaths.length === 0) return { imported: [], errors: [] };
      const response = await requestJson({
        method: "POST",
        path: IMPORT_EXTERNAL_API_PATH,
        payload: { paths: [...absolutePaths] },
      });
      return readImportResponse(response, "import external", "path");
    },

    async importUrls(urls: readonly string[]): Promise<ImportResult> {
      // 与 H2 同一格：空表不发网（后端 DTO 也拒空数组，`@ArrayNotEmpty`）。
      if (urls.length === 0) return { imported: [], errors: [] };
      const response = await requestJson({
        method: "POST",
        path: IMPORT_URL_API_PATH,
        payload: { urls: [...urls] },
      });
      return readImportResponse(response, "import url", "url");
    },
  };
}

/**
 * 导入族回执的形状闸：非 2xx 抛；`imported` 里**只留带非空 `id` 与 `path` 的行**
 * （其余静默丢，逐条过滤）。
 *
 * `errors` 是"逐条失败不炸批"那一格（后端语义；界面用它报"失败 N 条"）——
 * 本文件把它读出来交给调用方出声，不吞（静默失败违 #7）。
 */
async function readImportResponse(
  response: Response,
  what: string,
  errorKey: "path" | "url",
): Promise<ImportResult> {
  if (!response.ok) {
    const { code, message } = await readErrorBody(response);
    throw new UploadApiError(
      response.status,
      code,
      message ?? `${what} failed with status ${response.status}`,
    );
  }
  let payload: { imported?: unknown; errors?: unknown };
  try {
    payload = (await response.json()) as typeof payload;
  } catch {
    throw new UploadApiError(
      response.status,
      undefined,
      `${what} response is not valid JSON (status ${response.status})`,
    );
  }
  if (!Array.isArray(payload.imported)) {
    throw new UploadApiError(
      response.status,
      undefined,
      `${what} response shape mismatch (status ${response.status})`,
    );
  }
  const imported: ImportedAssetRow[] = [];
  for (const row of payload.imported) {
    if (!row || typeof row !== "object") continue;
    const record = row as { id?: unknown; path?: unknown; url?: unknown };
    if (typeof record.id !== "string" || record.id.length === 0) continue;
    if (typeof record.path !== "string" || record.path.length === 0) continue;
    imported.push({
      assetId: record.id,
      path: record.path,
      url: typeof record.url === "string" ? record.url : undefined,
    });
  }
  const errors: ImportResult["errors"] = [];
  if (Array.isArray(payload.errors)) {
    for (const entry of payload.errors) {
      if (!entry || typeof entry !== "object") continue;
      const record = entry as { path?: unknown; url?: unknown; error?: unknown };
      const key = record[errorKey];
      if (typeof key !== "string") continue;
      errors.push({ path: key, error: typeof record.error === "string" ? record.error : "" });
    }
  }
  return { imported, errors };
}

/**
 * 提交操作的稳定 id。
 *
 * `SHA-256(JSON.stringify(paths))` 的前 16 字节，按 UUID 摆位，再套两行面罩：
 * `digest[6] = (digest[6] & 15) | 80`、`digest[8] = (digest[8] & 63) | 128`。
 * ⚠️ 这两行的字面量是**十进制**（`80` = 0x50、`128` = 0x80）：所以版本位落
 * `0101`（=5）而变体位落 `10xx`。这是写法定值，**不许顺手改成 0x80**——
 * 改了同一个批次的 operationId 就换了个值（它是提交幂等与所有权判定的钥匙）。
 * 后端形状闸收版本位 `[1-8]`、变体位 `[89ab]`（`canvas/upload_commit.py:73-77`），
 * 按此产生的值合法。
 * Why 稳定：同一个提交批次重试时 operationId 必须同值。
 */
export async function stableUploadCommitOperationId(paths: readonly string[]): Promise<string> {
  const digest = new Uint8Array(
    await crypto.subtle.digest("SHA-256", new TextEncoder().encode(JSON.stringify(paths))),
  ).slice(0, 16);
  digest[6] = ((digest[6] ?? 0) & 15) | 80;
  digest[8] = ((digest[8] ?? 0) & 63) | 128;
  const hex = [...digest].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/** 错误体解析：四格别名（`message ?? error`、`error_code ?? code`）。 */
async function readErrorBody(
  response: Response,
): Promise<{ code?: string; message?: string }> {
  try {
    const body = (await response.json()) as Record<string, unknown>;
    const message =
      typeof body.message === "string" && body.message.length > 0
        ? body.message
        : typeof body.error === "string" && body.error.length > 0
          ? body.error
          : undefined;
    const code =
      typeof body.error_code === "string" && body.error_code.length > 0
        ? body.error_code
        : typeof body.code === "string" && body.code.length > 0
          ? body.code
          : undefined;
    return { code, message };
  } catch {
    return {};
  }
}

/**
 * 提交回执的形状闸 —— 逐条抄 `uploadCommitResponse`：
 * `committed` 是数组、条数与请求路径数相等、每条都有非空 `from`/`to`、
 * `from` 的集合与请求完全一致。任一不成立回 `null`（调用方抛）。
 */
function readCommitResponse(
  payload: unknown,
  expectedPaths: readonly string[],
): UploadCommitResult | null {
  if (!payload || typeof payload !== "object") return null;
  const committed = (payload as { committed?: unknown }).committed;
  if (!Array.isArray(committed) || committed.length !== expectedPaths.length) return null;
  const mappings: UploadCommitMapping[] = [];
  for (const entry of committed) {
    if (!entry || typeof entry !== "object") return null;
    const record = entry as { from?: unknown; to?: unknown };
    if (
      typeof record.from !== "string" ||
      record.from.length === 0 ||
      typeof record.to !== "string" ||
      record.to.length === 0
    ) {
      return null;
    }
    mappings.push({ from: record.from, to: record.to });
  }
  const expected = new Set(expectedPaths);
  const actual = new Set(mappings.map((mapping) => mapping.from));
  if (actual.size !== expected.size) return null;
  for (const path of expected) {
    if (!actual.has(path)) return null;
  }

  // `attachment_refs` 是可选键；形状不对的条目**跳掉**（逐条过滤）。
  const committedPaths = new Set(mappings.map((mapping) => mapping.to));
  const attachmentRefs: UploadCommitResult["attachmentRefs"] = [];
  const rawRefs = (payload as { attachment_refs?: unknown }).attachment_refs;
  if (Array.isArray(rawRefs)) {
    const seen = new Set<string>();
    for (const entry of rawRefs) {
      if (!entry || typeof entry !== "object") continue;
      const record = entry as { path?: unknown; attachment_source?: unknown; attachment_id?: unknown };
      if (
        typeof record.path !== "string" ||
        !committedPaths.has(record.path) ||
        record.attachment_source !== "asset_vault" ||
        typeof record.attachment_id !== "string" ||
        record.attachment_id.length === 0
      ) {
        continue;
      }
      const key = `${record.path}:${record.attachment_id}`;
      if (seen.has(key)) continue;
      seen.add(key);
      attachmentRefs.push({ path: record.path, attachmentId: record.attachment_id });
    }
  }
  return { committed: mappings, attachmentRefs };
}
