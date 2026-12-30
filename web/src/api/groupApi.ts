/** 建组的传输面 —— `POST /api/canvas/group`。
 *
 * | 这一条 | 路由 | 出网 |
 * |---|---|---|
 * | 把 ≥2 个节点框成一个组（或并进选中的第一个组） | `POST /api/canvas/group`（201） | `{groupId, addedNodes, removedNodeIds, updatedNodes, skippedNodes?}` |
 *
 * 形状与用例：`src/server/app.py` 的 `group_route`（路由）、`src/canvas/service.py` 的 `Canvas.group_nodes`
 * （服务，出网体由该方法返回）、DTO 闸 `src/server/dto_whitelist.py` 的 `DTO_ROUTE_GROUP`。
 * 非 2xx 一律 `{code, message}`（`src/server/http_errors.py`）；网络层失败 status 0。
 * 形状照同一族的 `web/src/canvas/generationTaskApi.ts` 的 `createGenerationTaskClient`。
 *
 * ## ★ 三格要说清（别混成一种）
 *
 * - `groupId: <string>` —— 建成了；
 * - `groupId: null` + 四张空表 —— **没有可建的东西**（选中里没有两个可用节点）。
 *   这一格回的是 **201**、是**正常返回**（`src/canvas/service.py` 的 `Canvas.group_nodes`），
 *   **不是失败**：把它当错误抛的人会把一次合法的空操作说成"建组失败"；
 * - **缺坐标 —— 结构化 400**（`code: "incomplete-positions"` + `mode` +
 *   `missingNodeIds`，`src/server/app.py` 的 `_group_refused_body`）。这一格与上面那格是
 *   两种不同的"没建成"：一个是"现在还不能做"，一个是"没有什么可做"。
 *
 * ## ★ 本模块与界面那条建组路的分工（别拿它跟界面混起来）
 *
 * 界面上的「分组」按钮/菜单项**走渲染器本地改节点 + 常规落盘**（store 方法
 * `instance.groupNodes(…)` ⇒ 纯函数 `groupNodesInCanvas`，调研记录「一.1」），
 * 落在 `web/src/canvas/groupNodes.ts` + `CanvasView.tsx`。
 * 本模块是**服务端那条等价物的传输面**（后端这条路由的调用方
 * 在别的路径上）。两份都在，但**只有一条**会写画布——界面那条。
 *
 * ## 两条"发出去之前先挡"的守卫
 *
 * 挡掉的是**注定失败**的往返：`nodeIds` 少于两个（DTO 的 `@ArrayMinSize(2)`，
 * `src/server/dto_whitelist.py` 的 `DTO_ROUTE_GROUP`；它上面那段说明）当场拒、一次网络都不发——与 `generationTaskApi`
 * 那两条同一条理由。
 */

import { GROUP_API_PATH, GROUP_LAYOUT_KINDS, GROUP_MIN_NODE_IDS } from "../canvas/constants";

/** 外层合法布局值（与后端 `GROUP_LAYOUT_KINDS` 同一条口径，只有这两个）。 */
export type GroupLayoutKind = (typeof GROUP_LAYOUT_KINDS)[number];

export interface GroupNodesInput {
  /** 要框起来的节点 id（DTO：必填、数组、至少两个、每个都是字符串）。 */
  nodeIds: readonly string[];
  /** 组名（DTO：可选）。★ 当前**没有命名入口**——label 是留给"将来的右键
   *  Group with name…"的（调研记录「一.1」），所以界面那条路不发它。 */
  label?: string;
  /** 孩子怎么重排（DTO：可选）。不传＝不重排（界面那条路故意不落盘坐标）。 */
  layout?: GroupLayoutKind;
}

/** 建组的回执（`POST /api/canvas/group` 的 201）。
 *
 * `addedNodes` / `updatedNodes` / `removedNodeIds` **只判容器是数组**，元素照收
 * 不逐格校验：节点级校验是写侧第一道闸的活，本模块多带一份只会与它漂
 * （与 `generationTaskApi.readWorkflow` 的「多带的键照收」同一条口径）。
 */
export interface GroupNodesResult {
  groupId: string | null;
  addedNodes: readonly unknown[];
  removedNodeIds: readonly unknown[];
  updatedNodes: readonly unknown[];
  /** 被跳过的 id（画布上没有 / 已经属于别的组）；**只在非空时出现**。 */
  skippedNodes?: readonly unknown[];
}

/** 建组失败。带 HTTP 状态码与后端业务码（`{code, message}` 错误体）。 */
export class GroupApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "GroupApiError";
    this.status = status;
    this.code = code;
  }
}

export interface GroupClientOptions {
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
}

export interface GroupClient {
  /** 把 `nodeIds` 框成一个组（或并进选中的第一个组）。空操作回 `groupId: null`，不抛。 */
  groupNodes(input: GroupNodesInput): Promise<GroupNodesResult>;
}

export function createGroupClient(options: GroupClientOptions): GroupClient {
  // Why 构造期校验：baseUrl 缺失时拼出坏 URL，fetch 的报错会把排障引向网络而不是配置
  // （与 `createTextNodeViaApi` / `createGenerationTaskClient` 同一条防御）。
  if (!options.baseUrl) {
    throw new Error("createGroupClient: baseUrl is required");
  }
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));

  return {
    async groupNodes(input: GroupNodesInput): Promise<GroupNodesResult> {
      if (!Array.isArray(input.nodeIds) || input.nodeIds.length < GROUP_MIN_NODE_IDS) {
        // 守卫（见模块头）：DTO 的 `@ArrayMinSize(2)` 必然回 400，这一趟不发。
        throw new GroupApiError(
          0,
          undefined,
          `分不了组：nodeIds 至少要 ${GROUP_MIN_NODE_IDS} 个（拿到 ` +
            `${JSON.stringify(input.nodeIds)}）。`,
        );
      }

      // 键的取舍有后果：DTO 那道闸 `forbidNonWhitelisted` 在这条路由上真跑
      // （`src/server/app.py` 的 `_extract_group_nodes_request`）⇒ 没给的 `label` / `layout` 不许出现在 body 里。
      const body: Record<string, unknown> = { nodeIds: [...input.nodeIds] };
      if (input.label !== undefined) body.label = input.label;
      if (input.layout !== undefined) body.layout = input.layout;

      let response: Response;
      try {
        response = await fetchImpl(`${options.baseUrl}${GROUP_API_PATH}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
      } catch (error) {
        // 网络层失败（fetch 直接抛）：包成 status 0，不静默。
        const message = error instanceof Error ? error.message : String(error);
        throw new GroupApiError(0, undefined, `group nodes failed: ${message}`);
      }
      if (!response.ok) {
        throw await readFailure(response);
      }
      return readGroupResult(await readJson(response), response.status);
    },
  };
}

/** 2xx 之外的 body 一律 `{code, message}`；解不出来就只报状态码（不掩盖状态）。 */
async function readFailure(response: Response): Promise<GroupApiError> {
  let code: string | undefined;
  let message: string | undefined;
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    code = typeof body.code === "string" ? body.code : undefined;
    message = typeof body.message === "string" ? body.message : undefined;
  } catch {
    // body 不可解析：走下面的兜底措辞。
  }
  return new GroupApiError(
    response.status,
    code,
    message ?? `group nodes failed with status ${response.status}`,
  );
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new GroupApiError(
      response.status,
      undefined,
      `group nodes response is not valid JSON (status ${response.status})`,
    );
  }
}

/** 回执的形状闸：`groupId` 必须是**字符串或 null**（`null` 是合法的"空操作"），
 * 三张表必须是数组，`skippedNodes` 给了就必须是数组。 */
function readGroupResult(payload: unknown, status: number): GroupNodesResult {
  const candidate =
    typeof payload === "object" && payload !== null
      ? (payload as Record<string, unknown>)
      : {};
  const { groupId, addedNodes, removedNodeIds, updatedNodes, skippedNodes } = candidate;
  const shapeOk =
    (typeof groupId === "string" || groupId === null) &&
    Array.isArray(addedNodes) &&
    Array.isArray(removedNodeIds) &&
    Array.isArray(updatedNodes) &&
    (skippedNodes === undefined || Array.isArray(skippedNodes));
  if (!shapeOk) {
    throw new GroupApiError(
      status,
      undefined,
      `group nodes response shape mismatch (status ${status})`,
    );
  }
  const result: GroupNodesResult = {
    groupId,
    addedNodes,
    removedNodeIds,
    updatedNodes,
  };
  if (skippedNodes !== undefined) result.skippedNodes = skippedNodes;
  return result;
}
