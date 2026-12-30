/** G 资产面客户端（B13 · 九条口）—— 形制照 `tags/assetIndex.ts`
 * （类 ＋ 位置式 `this.requestJson(构造器(...), { method })`；契约对账的**形状 E**，
 * 见 `tests/contract/test_frontend_backend_routes.py:637` 那条既有做法注）。
 *
 * ## 各口的调用方逐条（谁调、在哪一格）
 *
 * | 这条口 | 消费者 | 位置 |
 * |---|---|---|
 * | `GET /api/assets` | 资产索引（标签计数/胶囊）＋文件浏览器（按路径 join 出缺失态） | `fetchAssets`（本仓已由 `tags/assetIndex.ts` 接走一处在先，本文件是**第二个请求点**——同例＝`GET /api/canvas` 同样两处） |
 * | `GET /api/assets/{folder:path}` | ★ **前端零消费者**（客户端方法存在，**没有人调它**） | 按 #31「对象模型漏出来的东西 → 记录、不重做」：界面给它一个"列出目录"入口是**本仓加法**（记录在说明第④节） |
 * | `POST /api/files/text-asset` | **画布粘贴纯文本**那一跳 | 本仓无该宿主（画布粘贴面归 A 族且不在本仓清单）⇒ 面板里一节（本仓加法） |
 * | `PATCH /api/assets/{id}/metadata` | **浏览器粘贴图片**时把来源写回（patch 三键 `source_type`/`source_page_url`/`source_page_title`） | 同上，宿主不在 ⇒ 面板里一节（本仓加法） |
 * | `PATCH /api/assets/{id}/tags` | ★ **前端零消费者**（唯一命中＝路径常量；走的是**批量突变**那条） | 同 #31；但**本仓后端那条口自带"喂得动两个前端下游"的形状**（`asset_tags.py` 模块 docstring）⇒ 面板把它接成"单行标签 toggle"（记录） |
 * | `PATCH /api/assets/tags/batch` | ★ **前端零消费者**（唯一命中＝路径常量） | 同 #31 ⇒ 面板"批量覆写所选行"（记录） |
 * | `POST /api/assets/:id/merge-candidate` | 文件浏览器缺失行的「合并候选」动作（UI 埋点 `missing-merge`） | 本仓无该宿主 ⇒ 面板"缺件"节（同一条埋点按原值迁移） |
 * | `POST /api/assets/:id/remove-missing` | 同族「移除记录」（UI 埋点 `missing-remove`） | 同上 |
 * | `POST /api/assets/:id/locate` | 同族「手动定位」（UI 埋点 `missing-locate`） | 面板用**新路径输入框**取 newPath（本仓无桌面层，记录） |
 * | `POST /api/assets/reconcile` | ★ **前端零消费者**——恢复流不在前端（`pendingRebuilds` 那一支按 `body.status === "skipped-locked"` 分支） | 本仓无桌面层 ⇒ 面板"对账"节一颗钮（记录） |
 *
 * ## 两条全局口径（与 `AssetIndexClient` 同一套标准）
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}` ⇒ `AssetSurfaceApiError(status, code?, message?)`。
 *
 * ## 回体清洗（外部输入防御；工程规范 #5/#6）
 *
 * 信封/裸数组/对象三格都在**运行时**判形状，判不出就抛（不 cast、不静默回空）：
 * "读不出来"与"一条都没有"必须分得开（`assetIndex.ts:226-231` 同一句 Why）。
 * 行级只做一件事：**不是对象的行丢掉**（外来的行可能是任何值）。
 */

import {
  ASSET_MERGE_CANDIDATE_ID_KEY,
  ASSET_METADATA_PATCH_KEY,
  ASSET_SURFACE_ASSETS_API_PATH,
  ASSET_SURFACE_RECONCILE_API_PATH,
  ASSET_SURFACE_TAGS_BATCH_API_PATH,
  ASSET_SURFACE_TAG_MUTATIONS_API_PATH,
  ASSET_SURFACE_TEXT_ASSET_API_PATH,
  ASSET_TAGS_BATCH_ASSIGNMENTS_KEY,
  ASSET_TAGS_KEY,
  ASSET_TEXT_ASSET_CONTENT_KEY,
  ASSET_LOCATE_NEW_PATH_KEY,
  assetSurfaceFolderPath,
  assetSurfaceLocatePath,
  assetSurfaceMergeCandidatePath,
  assetSurfaceMetadataPath,
  assetSurfaceRemoveMissingPath,
  assetSurfaceTagsPath,
  type AssetReconcileResult,
  type AssetSurfaceRecord,
  type AssetTagAssignment,
} from "./assetSurfaceConstants";

export type {
  AssetReconcileResult,
  AssetSurfaceRecord,
  AssetTagAssignment,
} from "./assetSurfaceConstants";

export class AssetSurfaceApiError extends Error {
  readonly status: number;
  /** 后端 `{code, message}` 里的那一格；读不到就是 `undefined`（不编一个默认值）。 */
  readonly code: string | undefined;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = "AssetSurfaceApiError";
    this.status = status;
    this.code = code;
  }
}

export interface TextAssetResult {
  ok: true;
  assetId: string;
  path: string;
}

export interface AssetMetadataUpdateResult {
  ok: boolean;
  metadata: Record<string, unknown>;
}

export interface AssetTagsUpdateResult {
  ok: boolean;
  tagIds: string[];
}

export interface AssetTagsBatchUpdateResult {
  ok: boolean;
  updatedAssets: { id: string; tagIds: string[] }[];
}

/** 批量突变（`PATCH /api/assets/tags/mutations/batch`）的出参形状。
 *
 * ★ P-164：资产面板的**唯一**标签写路由。前端走的就是这条
 * （`updateAssignments` → `mutateAssetTagsBatch`）；`tags/batch`
 * 在前端**零消费者**且本后端尚未建路由，UI 不再走它。 */
export interface AssetTagMutationResult {
  ok: boolean;
  updatedAssets: { id: string; tagIds: string[] }[];
}

export type AssetTagMutationOperation = "assign" | "remove";

export interface AssetSurfaceClientLike {
  /** `GET /api/assets`（`?path=`／`?include=metadata` 两个查询可同给）。 */
  listAssets(options?: { path?: string; includeMetadata?: boolean }): Promise<AssetSurfaceRecord[]>;
  /** `GET /api/assets/{folder:path}`——**裸数组**。 */
  listAssetsByFolder(folder: string): Promise<AssetSurfaceRecord[]>;
  /** `POST /api/files/text-asset`——201。 */
  createTextAsset(content: string): Promise<TextAssetResult>;
  /** `PATCH /api/assets/{assetId}/metadata`——`patch` 顶层浅合并，`null` 删键。 */
  updateAssetMetadata(
    assetId: string,
    patch: Record<string, unknown>,
  ): Promise<AssetMetadataUpdateResult>;
  /** `PATCH /api/assets/{assetId}/tags`——整份覆写。 */
  updateAssetTags(assetId: string, tagIds: readonly string[]): Promise<AssetTagsUpdateResult>;
  /** `PATCH /api/assets/tags/batch`——逐条资产整份覆写。 */
  updateAssetTagsBatch(
    assignments: readonly AssetTagAssignment[],
  ): Promise<AssetTagsBatchUpdateResult>;
  /** `PATCH /api/assets/tags/mutations/batch`——一批资产各贴/摘**同一条**标签。
   *
   * 可选：旧注入替身没有这一格（P-164 之前的面板只走覆写路由）。生产客户端
   * （`createAssetSurfaceClient`）一定实现它；面板在缺它时不让批量入口发请求，
   * 而不是回退到"原始 tagIds 覆写"那条会 404 的路。 */
  mutateAssetTags?(request: {
    assetIds: readonly string[];
    tagId: string;
    operation: AssetTagMutationOperation;
  }): Promise<AssetTagMutationResult>;
  /** `POST /api/assets/{assetId}/merge-candidate`——201。 */
  mergeCandidate(assetId: string, candidateId: string): Promise<{ ok: true }>;
  /** `POST /api/assets/{assetId}/remove-missing`——201（不发体）。 */
  removeMissing(assetId: string): Promise<{ ok: true }>;
  /** `POST /api/assets/{assetId}/locate`——201。 */
  locateMissing(assetId: string, newPath: string): Promise<{ ok: true }>;
  /** `POST /api/assets/reconcile`——201（不发体）。 */
  triggerReconcile(): Promise<AssetReconcileResult>;
}

export interface AssetSurfaceClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

/** 对象闸（数组/原始类型/null 都不算）。 */
function asRecord(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

/** 裸行清洗：不是对象的丢掉，其余不变（三十键里不认识的一律透传）。 */
function readAssetRows(value: unknown): AssetSurfaceRecord[] {
  if (!Array.isArray(value)) {
    throw new AssetSurfaceApiError(200, "asset surface response is not a JSON array");
  }
  return value.filter((row): row is AssetSurfaceRecord => asRecord(row) !== undefined);
}

export class AssetSurfaceClient implements AssetSurfaceClientLike {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;

  constructor(options: AssetSurfaceClientOptions) {
    // Why 构造期校验：baseUrl 缺失时每个方法都会拼出坏 URL，fetch 的报错会把排障引向网络。
    if (!options.baseUrl) throw new Error("AssetSurfaceClient: baseUrl is required");
    this.baseUrl = options.baseUrl;
    this.fetchImpl = options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));
  }

  async listAssets(
    options: { path?: string; includeMetadata?: boolean } = {},
  ): Promise<AssetSurfaceRecord[]> {
    // 查询串在这里拼（契约对账会截掉 `?` 之后那段——基线仍是 `/api/assets`）。
    // Why 手拼而不走 `URLSearchParams`：它把空格编成 `+`（表单语义）——服务端解码同值，
    // 但本仓其余查询串一律 `encodeURIComponent`（`%20`），两套写法并存只会让逐项对照多一格。
    const queryParts: string[] = [];
    if (options.path !== undefined) queryParts.push(`path=${encodeURIComponent(options.path)}`);
    if (options.includeMetadata) queryParts.push("include=metadata");
    const query = queryParts.join("&");
    const body = asRecord(
      await this.requestJson<unknown>(ASSET_SURFACE_ASSETS_API_PATH, {
        method: "GET",
        query: query ? `?${query}` : "",
      }),
    );
    if (!body || !Array.isArray(body.assets)) {
      throw new AssetSurfaceApiError(200, "assets response has no assets array");
    }
    return readAssetRows(body.assets);
  }

  async listAssetsByFolder(folder: string): Promise<AssetSurfaceRecord[]> {
    // 裸数组（与列表那条的信封是两个形状——两条路由本就不同形）。
    const body = await this.requestJson<unknown>(assetSurfaceFolderPath(folder));
    return readAssetRows(body);
  }

  async createTextAsset(content: string): Promise<TextAssetResult> {
    const body = asRecord(
      await this.requestJson<unknown>(ASSET_SURFACE_TEXT_ASSET_API_PATH, {
        method: "POST",
        payload: { [ASSET_TEXT_ASSET_CONTENT_KEY]: content },
      }),
    );
    if (!body || typeof body.assetId !== "string" || typeof body.path !== "string") {
      throw new AssetSurfaceApiError(201, "text asset response has no assetId/path");
    }
    return { ok: true, assetId: body.assetId, path: body.path };
  }

  async updateAssetMetadata(
    assetId: string,
    patch: Record<string, unknown>,
  ): Promise<AssetMetadataUpdateResult> {
    const body = asRecord(
      await this.requestJson<unknown>(assetSurfaceMetadataPath(assetId), {
        method: "PATCH",
        payload: { [ASSET_METADATA_PATCH_KEY]: patch },
      }),
    );
    const metadata = asRecord(body?.metadata);
    if (!body || !metadata) {
      throw new AssetSurfaceApiError(200, "asset metadata response has no metadata object");
    }
    return { ok: body.ok === true, metadata };
  }

  async updateAssetTags(assetId: string, tagIds: readonly string[]): Promise<AssetTagsUpdateResult> {
    const body = asRecord(
      await this.requestJson<unknown>(assetSurfaceTagsPath(assetId), {
        method: "PATCH",
        payload: { [ASSET_TAGS_KEY]: [...tagIds] },
      }),
    );
    if (!body || !Array.isArray(body.tagIds)) {
      throw new AssetSurfaceApiError(200, "asset tags response has no tagIds array");
    }
    return {
      ok: body.ok === true,
      tagIds: body.tagIds.filter((id): id is string => typeof id === "string"),
    };
  }

  async updateAssetTagsBatch(
    assignments: readonly AssetTagAssignment[],
  ): Promise<AssetTagsBatchUpdateResult> {
    const body = asRecord(
      await this.requestJson<unknown>(ASSET_SURFACE_TAGS_BATCH_API_PATH, {
        method: "PATCH",
        payload: {
          [ASSET_TAGS_BATCH_ASSIGNMENTS_KEY]: assignments.map((assignment) => ({
            assetId: assignment.assetId,
            tagIds: [...assignment.tagIds],
          })),
        },
      }),
    );
    if (!body || !Array.isArray(body.updatedAssets)) {
      throw new AssetSurfaceApiError(200, "asset tags batch response has no updatedAssets array");
    }
    const updatedAssets = body.updatedAssets.flatMap((entry) => {
      const record = asRecord(entry);
      if (!record || typeof record.id !== "string" || !Array.isArray(record.tagIds)) return [];
      return [
        {
          id: record.id,
          tagIds: record.tagIds.filter((id): id is string => typeof id === "string"),
        },
      ];
    });
    return { ok: body.ok === true, updatedAssets };
  }

  /** `PATCH /api/assets/tags/mutations/batch`——`{assetIds, tagId, operation}` 三键。 */
  async mutateAssetTags(request: {
    assetIds: readonly string[];
    tagId: string;
    operation: AssetTagMutationOperation;
  }): Promise<AssetTagMutationResult> {
    const body = asRecord(
      await this.requestJson<unknown>(ASSET_SURFACE_TAG_MUTATIONS_API_PATH, {
        method: "PATCH",
        // ⚠️ 白名单恰好这三个键（`MutateAssetTagsBatchDto`）——多一个回 400。
        payload: {
          assetIds: [...request.assetIds],
          tagId: request.tagId,
          operation: request.operation,
        },
      }),
    );
    if (!body || !Array.isArray(body.updatedAssets)) {
      throw new AssetSurfaceApiError(200, "asset tag mutation response has no updatedAssets array");
    }
    const updatedAssets = body.updatedAssets.flatMap((entry) => {
      const record = asRecord(entry);
      if (!record || typeof record.id !== "string" || !Array.isArray(record.tagIds)) return [];
      return [
        {
          id: record.id,
          tagIds: record.tagIds.filter((id): id is string => typeof id === "string"),
        },
      ];
    });
    return { ok: body.ok === true, updatedAssets };
  }

  async mergeCandidate(assetId: string, candidateId: string): Promise<{ ok: true }> {
    await this.requestJson<unknown>(assetSurfaceMergeCandidatePath(assetId), {
      method: "POST",
      payload: { [ASSET_MERGE_CANDIDATE_ID_KEY]: candidateId },
    });
    return { ok: true };
  }

  async removeMissing(assetId: string): Promise<{ ok: true }> {
    // 不发体：后端这条口一个 body 参数都不收（`asset_tags.py` 的 `remove_missing_route`；全局 parser 仍先跑）。
    await this.requestJson<unknown>(assetSurfaceRemoveMissingPath(assetId), { method: "POST" });
    return { ok: true };
  }

  async locateMissing(assetId: string, newPath: string): Promise<{ ok: true }> {
    await this.requestJson<unknown>(assetSurfaceLocatePath(assetId), {
      method: "POST",
      payload: { [ASSET_LOCATE_NEW_PATH_KEY]: newPath },
    });
    return { ok: true };
  }

  async triggerReconcile(): Promise<AssetReconcileResult> {
    const body = asRecord(
      await this.requestJson<unknown>(ASSET_SURFACE_RECONCILE_API_PATH, { method: "POST" }),
    );
    if (!body) {
      throw new AssetSurfaceApiError(201, "reconcile response is not a JSON object");
    }
    return body as AssetReconcileResult;
  }

  /** 两键错误信封的读取（形状闸＋非空串闸；与 `assetIndex.readErrorBody` 同一套标准）。 */
  private async readErrorBody(response: Response): Promise<{ code?: string; message?: string }> {
    try {
      const record = asRecord(await response.json());
      if (!record) return {};
      const code =
        typeof record.code === "string" && record.code.length > 0 ? record.code : undefined;
      const message =
        typeof record.message === "string" && record.message.length > 0
          ? record.message
          : undefined;
      return { code, message };
    } catch {
      return {};
    }
  }

  /**
   * 位式请求点（形状 E 的助手）：`path` 是路径或路径构造器的返回值，`query` 是查询串
   * （契约对账截 `?` 之后那段）。
   *
   * ⚠️ 缺省方法写在签名里（`= { method: "GET" }`）——契约抽取器**从这里读**缺省值，
   * 不是从它记忆里的"缺省就是 GET"（`test_frontend_backend_routes.py:636` 那条 Why）。
   *
   * ⚠️ `T` 只是给调用点的**读法标签**：本类每个调用点都传 `<unknown>`，回体一律先过
   * 运行时形状闸（`asRecord`／`readAssetRows`），**没有任何一处 cast 到具体类型**。
   */
  private async requestJson<T>(
    path: string,
    init: { method: string; payload?: unknown; query?: string } = { method: "GET" },
  ): Promise<T> {
    const requestInit: RequestInit = { method: init.method };
    if (init.payload !== undefined) {
      requestInit.headers = { "Content-Type": "application/json" };
      requestInit.body = JSON.stringify(init.payload);
    }
    let response: Response;
    try {
      response = await this.fetchImpl(`${this.baseUrl}${path}${init.query ?? ""}`, requestInit);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new AssetSurfaceApiError(0, `asset surface request failed: ${message}`);
    }
    if (!response.ok) {
      const { code, message } = await this.readErrorBody(response);
      throw new AssetSurfaceApiError(
        response.status,
        message ?? `asset surface request failed with status ${response.status}`,
        code,
      );
    }
    try {
      return (await response.json()) as T;
    } catch {
      throw new AssetSurfaceApiError(
        response.status,
        `asset surface response is not valid JSON (status ${response.status})`,
      );
    }
  }
}

/** 工厂（与 `createArchiveClient`／`createVoiceClient` 同形，调用点更短）。 */
export function createAssetSurfaceClient(options: AssetSurfaceClientOptions): AssetSurfaceClientLike {
  return new AssetSurfaceClient(options);
}
