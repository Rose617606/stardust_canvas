/** 标签六条路由的消费端 —— 对应 `useCanvasTags()` / `useTagRegistry()`
 * 那一层，**不带 React**。
 *
 * 坐标：路径常量 `TAG_REGISTRY_API_PATH` / `TAGS_API_PATH` / `TAG_ORDER_API_PATH`
 * 与 `tagApiPath(id)` / `tagImpactApiPath(id)`（均见本文件）。
 *
 * **契约方是后端**（`src/server/app.py`，本文件逐条对照，不猜）：
 * | 方法 | 路径 | 码 | 出网体 | app.py 处理函数 |
 * |---|---|---|---|---|
 * | GET | `api/canvas/tag-registry` | 200 | `{registry}` | `get_tag_registry_route` |
 * | POST | `api/canvas/tags` | **201** | `{registry, tag}` | `create_canvas_tag_route` |
 * | PATCH | `api/canvas/tags/:id` | 200 | `{registry, tag}` | `update_canvas_tag_route` |
 * | PUT | `api/canvas/tags/order` | 200 | `{registry}` | `reorder_canvas_tags_route` |
 * | GET | `api/canvas/tags/:id/impact` | 200 | `{tagId, assetCount, nodeCount}` | `get_canvas_tag_impact_route` |
 * | DELETE | `api/canvas/tags/:id` | 200 | `{ok, tagId, assetCount, nodeCount, registry, updatedAssets}` | `delete_canvas_tag_route` |
 *
 * ⚠️ **这张表以符号名定位**：`app.py` 的路由函数名是重核锚点；改后端之后
 * 行号会漂、符号名不会——按既定规矩，坐标引用以「路径 ＋ 符号名」为准，
 * 行号只作附注（本表不留行号）。
 * 重核命令：`grep -n '@app\.\(get\|post\|put\|patch\|delete\)("/api/canvas/tag' src/server/app.py`
 * **这一句是给下一位读者的**：改后端之后别只改代码，
 * 这张表一起核。
 *
 * **⚠️ 未知字段闸**：四条写路由各挂一个 `check_dto_gate`
 * （`server/dto_whitelist.py` 的 `DTO_ROUTE_TAGS_CREATE/UPDATE/ORDER/DELETE`，
 * 允许集见 `dto_whitelist.py` 的 `DTO_ALLOWED_FIELDS`）。**多给一个键就回 400 `INVALID_REQUEST`**。
 * 所以本文件建 body 时**只放该 DTO 声明过的键**，不"顺手"带上 tag 对象或 id。
 *
 * **⚠️ PATCH 的 `null` 不是"没给"**：`_extract_update_tag_request`（`src/server/app.py` 的 `_extract_update_tag_request`）
 * 判的是**键在不在**，`{"name": null}` 会回 400（后果是实打实的：一个只想改颜色的
 * 请求会连带把名字清空）。所以 `name` / `color` **只在有值时进 body**。
 */

import { CANVAS_API_PATH, resolveGatewayBaseUrl } from "../canvas/constants";
import type { CanvasTag, CanvasTagRegistry } from "./tagRegistry";

/** 可创建的标签种类只有一种（`src/server/app.py` 的 `_extract_create_tag_request` 那道闸用的是 `ONLY_CREATABLE_TAG_KIND`，
 * 常量本身从 `canvas.tag_registry` 导入）。 */
export const ONLY_CREATABLE_TAG_KIND = "keyword";

/** 结构化 409 的两个码（`src/canvas/tag_registry.py` 的 `CANVAS_TAG_REVISION_CONFLICT_CODE` / `CANVAS_TAG_DUPLICATE_NAME_CODE`）。 */
export const CANVAS_TAG_REVISION_CONFLICT_CODE = "CANVAS_TAG_REVISION_CONFLICT";
export const CANVAS_TAG_DUPLICATE_NAME_CODE = "CANVAS_TAG_DUPLICATE_NAME";

export const TAGS_API_PATH = `${CANVAS_API_PATH}/tags`;
export const TAG_REGISTRY_API_PATH = `${CANVAS_API_PATH}/tag-registry`;
export const TAG_ORDER_API_PATH = `${TAGS_API_PATH}/order`;

/** 单条标签的路径。`encodeURIComponent` 把 `color:red` 编成 `color%3Ared`。 */
export function tagApiPath(tagId: string): string {
  return `${TAGS_API_PATH}/${encodeURIComponent(tagId)}`;
}

export function tagImpactApiPath(tagId: string): string {
  return `${tagApiPath(tagId)}/impact`;
}

/**
 * 标签请求失败。除状态码与业务码外，还带上**两条结构化 409 各自的第三个字段**
 * （`src/server/app.py` 的 `canvas_tag_error_response` 分岔）：
 * - CAS 撞车 → `revision`（**服务端此刻的版本**，调用方拿它重试）；
 * - 重名 → `tagId`（撞上的那一条是谁）。
 *
 * Why 不把它们塌进 `message`：调用方**靠这三个字段重试/定位**，
 * 折成一句话客户端就只能瞎猜（与 ungroup 那条 400 同一条理由）。
 */
export class CanvasTagError extends Error {
  readonly status: number;
  readonly code: string | undefined;
  readonly revision: number | undefined;
  readonly tagId: string | undefined;

  constructor(
    status: number,
    code: string | undefined,
    message: string,
    extra: { revision?: number; tagId?: string } = {},
  ) {
    super(message);
    this.name = "CanvasTagError";
    this.status = status;
    this.code = code;
    this.revision = extra.revision;
    this.tagId = extra.tagId;
  }
}

export interface CanvasTagsClientOptions {
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
}

export interface CanvasTagMutation {
  registry: CanvasTagRegistry;
  tag: CanvasTag;
}

export interface CanvasTagImpact {
  tagId: string;
  assetCount: number;
  nodeCount: number;
}

/** `DELETE` 的出网体：删之前的两个数 + 删之后的两份状态（`src/server/app.py` 的 `delete_canvas_tag_route` 的 `updatedAssets`）。 */
export interface CanvasTagDeletion extends CanvasTagImpact {
  ok: true;
  registry: CanvasTagRegistry;
  /** 剥过归属之后的资产行——`tagIds` 是**剥过之后**那一份。 */
  updatedAssets: { id: string; tagIds: string[] }[];
}

export interface CreateTagRequest {
  name: string;
  /** 当前名册版本（CAS）。 */
  revision: number;
}

export interface UpdateTagRequest {
  revision: number;
  /** 只给 key 才进 body；`undefined` = 不改这一项。 */
  name?: string;
  color?: string;
}

/**
 * 六条路由的形状（**只列方法**）。UI 依赖这个接口而不是 `CanvasTagsClient` 类：
 * 类带私有字段，结构化类型下无法用对象字面量替代——而测试必须能注入假客户端。
 * Why 不写成 `Pick<CanvasTagsClient, ...>`：那样测试替身仍要满足类的私有成员约束。
 */
export interface CanvasTagsClientLike {
  getTagRegistry(): Promise<CanvasTagRegistry>;
  createTag(request: CreateTagRequest): Promise<CanvasTagMutation>;
  updateTag(tagId: string, request: UpdateTagRequest): Promise<CanvasTagMutation>;
  reorderTags(tagIds: readonly string[], revision: number): Promise<CanvasTagRegistry>;
  getTagImpact(tagId: string): Promise<CanvasTagImpact>;
  deleteTag(tagId: string, revision: number): Promise<CanvasTagDeletion>;
}

export class CanvasTagsClient implements CanvasTagsClientLike {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;

  constructor(options: CanvasTagsClientOptions) {
    // Why 构造期校验：baseUrl 缺失时每条路由都拼出坏 URL，而 fetch 的报错会把排障
    // 引向网络而不是配置（与 `CanvasClient` 同一条判据）。
    if (!options.baseUrl) {
      throw new Error("CanvasTagsClient: baseUrl is required");
    }
    this.baseUrl = options.baseUrl;
    this.fetchImpl = options.fetchImpl ?? ((...args) => fetch(...args));
  }

  async getTagRegistry(): Promise<CanvasTagRegistry> {
    const body = await this.requestJson<{ registry: CanvasTagRegistry }>({
      method: "GET",
      path: TAG_REGISTRY_API_PATH,
    });
    return body.registry;
  }

  /** 建标签。**只有 `keyword` 建得出来**（`src/server/app.py` 的 `_extract_create_tag_request` 的 `ONLY_CREATABLE_TAG_KIND`；颜色标签是预置的）。 */
  async createTag(request: CreateTagRequest): Promise<CanvasTagMutation> {
    // body 只放 DTO 声明过的三个键（`dto_whitelist.py` 的 `DTO_ALLOWED_FIELDS`）。
    return this.requestJson<CanvasTagMutation>({
      method: "POST",
      path: TAGS_API_PATH,
      body: { name: request.name, kind: ONLY_CREATABLE_TAG_KIND, revision: request.revision },
    });
  }

  /** 改名字或颜色。两个可选键**有值才进 body**——`null` 会被 400（见文件头）。 */
  async updateTag(tagId: string, request: UpdateTagRequest): Promise<CanvasTagMutation> {
    const body: Record<string, unknown> = { revision: request.revision };
    if (request.name !== undefined) body.name = request.name;
    if (request.color !== undefined) body.color = request.color;
    return this.requestJson<CanvasTagMutation>({
      method: "PATCH",
      path: tagApiPath(tagId),
      body,
    });
  }

  /** 整册重排。`tagIds` 必须是**当前每一条、且恰好一次**（`src/server/app.py` 的 `reorder_canvas_tags_route`：
   * 由服务那句「必须是全排列」拒；边界层**故意放行空表**）。 */
  async reorderTags(tagIds: readonly string[], revision: number): Promise<CanvasTagRegistry> {
    const body = await this.requestJson<{ registry: CanvasTagRegistry }>({
      method: "PUT",
      path: TAG_ORDER_API_PATH,
      body: { tagIds: [...tagIds], revision },
    });
    return body.registry;
  }

  /** 删这个标签之前先看会影响什么。**只读**，没有 CAS、没有 body（`src/server/app.py` 的 `get_canvas_tag_impact_route`）。 */
  async getTagImpact(tagId: string): Promise<CanvasTagImpact> {
    return this.requestJson<CanvasTagImpact>({
      method: "GET",
      path: tagImpactApiPath(tagId),
    });
  }

  /** 删标签并把归属从资产行上剥掉。颜色标签删不掉（400 `CANVAS_TAG_COLOR_NOT_DELETABLE`）。 */
  async deleteTag(tagId: string, revision: number): Promise<CanvasTagDeletion> {
    return this.requestJson<CanvasTagDeletion>({
      method: "DELETE",
      path: tagApiPath(tagId),
      body: { revision },
    });
  }

  private async requestJson<T>(init: {
    method: string;
    path: string;
    body?: unknown;
  }): Promise<T> {
    const requestInit: RequestInit = { method: init.method };
    if (init.body !== undefined) {
      requestInit.headers = { "Content-Type": "application/json" };
      requestInit.body = JSON.stringify(init.body);
    }

    let response: Response;
    try {
      response = await this.fetchImpl(`${this.baseUrl}${init.path}`, requestInit);
    } catch (error) {
      // 网络层失败（fetch 直接抛）：包成 status 0 的 CanvasTagError，不静默。
      const message = error instanceof Error ? error.message : String(error);
      throw new CanvasTagError(0, undefined, `canvas tag request failed: ${message}`);
    }

    if (response.ok) {
      try {
        return (await response.json()) as T;
      } catch (error) {
        // 2xx 但 body 不是 JSON：契约破裂，诚实报错而不是返回半个对象。
        throw new CanvasTagError(
          response.status,
          undefined,
          `canvas tag response is not valid JSON (status ${response.status})`,
        );
      }
    }

    const { code, message, revision, tagId } = await this.readErrorBody(response);
    throw new CanvasTagError(
      response.status,
      code,
      message ?? `canvas tag request failed with status ${response.status}`,
      { revision, tagId },
    );
  }

  /** 错误体解析：`{code, message}` + 两条 409 各自的第三个字段。 */
  private async readErrorBody(
    response: Response,
  ): Promise<{ code?: string; message?: string; revision?: number; tagId?: string }> {
    try {
      const body = (await response.json()) as Record<string, unknown>;
      return {
        code: typeof body.code === "string" ? body.code : undefined,
        message: typeof body.message === "string" ? body.message : undefined,
        revision: typeof body.revision === "number" ? body.revision : undefined,
        tagId: typeof body.tagId === "string" ? body.tagId : undefined,
      };
    } catch {
      return {};
    }
  }
}

/**
 * 节点侧（新建关键词）用的**默认客户端**。
 *
 * Why 需要它：节点组件（`NodeTagLabels`）拿不到 `CanvasToolDock` 手里的那份注入客户端
 * ——与 `getDefaultAssetIndexClient()` 同一条因由（模块级默认，节点在另一棵子树里）。
 * `CanvasToolDock` 若想把现成那份共享出来，可在挂载时 `setDefaultCanvasTagsClient(tagClient)`；
 * 没设置时按网关基址**懒建**一份（同一网关、同一组路由，无状态客户端多一份无副作用）。
 *
 * 测试注入：`setDefaultCanvasTagsClient(fake)`；用完 `resetDefaultCanvasTagsClient()`。
 */
let defaultCanvasTagsClient: CanvasTagsClientLike | null = null;

export function getDefaultCanvasTagsClient(): CanvasTagsClientLike {
  if (defaultCanvasTagsClient === null) {
    defaultCanvasTagsClient = new CanvasTagsClient({ baseUrl: resolveGatewayBaseUrl() });
  }
  return defaultCanvasTagsClient;
}

export function setDefaultCanvasTagsClient(client: CanvasTagsClientLike): void {
  defaultCanvasTagsClient = client;
}

export function resetDefaultCanvasTagsClient(): void {
  defaultCanvasTagsClient = null;
}
