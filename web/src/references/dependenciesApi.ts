/** 依赖客户端（O 族五支）—— **不带 React**。
 *
 * 对位关系：
 * - 三条读（upstream / downstream / inputs）＝ 依赖树（`LineageTree.tsx` 的
 *   「查看依赖」浮层），三段数据来自三条独立请求；
 * - 两条写（`POST /api/dependencies`、`DELETE /api/dependencies/{id}`）＝
 *   **界面零消费者**——它们是**对象模型漏出来的口**（服务层有、界面没接），
 *   按 #31 判据**只记录、不照做**：本客户端把两支补齐（契约绳子要它落在一个真请求点上），
 *   **界面不挂入口**。
 * - 契约方是**后端**（`<repo>/src/server/routers/dependencies.py`）。
 *
 * | 方法 | 路径 | 码 | 出网体 | 回体 | 后端 |
 * |---|---|---|---|---|---|
 * | GET | `…/{assetId}/upstream[?depth=]` | 200 | — | `{asset_id, depth, nodes[]}` | `get_upstream` |
 * | GET | `…/{assetId}/downstream[?depth=]` | 200 | — | `{asset_id, depth, nodes[]}` | `get_downstream` |
 * | GET | `…/{assetId}/inputs` | 200 | — | `{asset_id, inputs[]}` | `get_inputs` |
 * | POST | `/api/dependencies` | **201** | 六键（蛇形） | `{id}` | `add_dependency` |
 * | DELETE | `/api/dependencies/{id}` | 200 | — | `{ok, deleted}` | `remove_dependency` |
 */

import {
  dependenciesCollectionPath,
  dependencyDownstreamPath,
  dependencyEdgePath,
  dependencyInputsPath,
  dependencyUpstreamPath,
  type AddDependencyInput,
  type DependencyDownstreamNode,
  type DependencyInputNode,
  type DependencyInputs,
  type DependencyLineage,
  type DependencyUpstreamNode,
} from "./referencesConstants";

export type {
  AddDependencyInput,
  DependencyDownstreamNode,
  DependencyInputNode,
  DependencyInputs,
  DependencyLineage,
  DependencyNode,
  DependencyUpstreamNode,
} from "./referencesConstants";

/** `ParseIntPipe` 的拒绝句（`src/server/routers/dependencies.py` 的 `PARSE_INT_FAILED_MESSAGE` 同值）。 */
export const PARSE_INT_FAILED_MESSAGE = "Validation failed (numeric string is expected)";

/** `^\-?\d+$`（`src/server/routers/dependencies.py` 的 `_PARSE_INT_RE`）——不是 `Number()`（后者收下划线/空白）。 */
const PARSE_INT_RE = /^-?\d+$/;

export class DependenciesApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "DependenciesApiError";
    this.status = status;
    this.code = code;
  }
}

export interface DependenciesClientOptions {
  baseUrl: string;
  fetchImpl?: typeof fetch;
}

export interface DependenciesClient {
  getUpstream(assetId: string, depth?: number): Promise<DependencyLineage>;
  getDownstream(assetId: string, depth?: number): Promise<DependencyLineage>;
  getInputs(assetId: string): Promise<DependencyInputs>;
  /** **界面零消费者**（见文件头）——客户端补齐，界面不挂入口。 */
  addDependency(input: AddDependencyInput): Promise<{ id: number }>;
  /** 同上。`dependencyId` 是**边 id**，不是资产 id；行不在也 200（幂等）。 */
  removeDependency(dependencyId: number): Promise<{ ok: boolean; deleted: boolean }>;
}

function readFailure(status: number, payload: unknown): DependenciesApiError {
  const record =
    typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : `dependency request failed with HTTP ${status}`;
  return new DependenciesApiError(status, code, message);
}

/**
 * 回体必须是一个**对象**（不是数组、不是 null）。
 *
 * Why 不让坏形状静默变成空数据：`nodes` / `inputs` 是界面上"这里没有依赖"的唯一依据，
 * 把一份 `[1,2,3]` 当"没有依赖"吞掉，界面会**报平安**——那是 #7 的静默失败。
 */
function expectRecord(payload: unknown, what: string): Record<string, unknown> {
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    throw new DependenciesApiError(200, "INVALID_DEPENDENCY_RESPONSE", `Invalid ${what} response`);
  }
  return payload as Record<string, unknown>;
}

function asLineage(payload: unknown, what: string): DependencyLineage {
  const row = expectRecord(payload, what);
  return {
    asset_id: typeof row.asset_id === "string" ? row.asset_id : "",
    depth: typeof row.depth === "number" ? row.depth : 0,
    nodes: Array.isArray(row.nodes)
      ? (row.nodes as (DependencyUpstreamNode | DependencyDownstreamNode)[])
      : [],
  };
}

/** 线上体＝**蛇形六键、给到的才进体**（后端 DTO 是 `forbidNonWhitelisted`，多给一个键就 400）。 */
export function buildAddDependencyBody(input: AddDependencyInput): Record<string, unknown> {
  const body: Record<string, unknown> = { child_id: input.childId };
  if (input.parentId !== undefined) body.parent_id = input.parentId;
  body.role = input.role;
  if (input.inputIndex !== undefined) body.input_index = input.inputIndex;
  if (input.operation !== undefined) body.operation = input.operation;
  if (input.metadata !== undefined) body.metadata = input.metadata;
  return body;
}

export function createDependenciesClient(
  options: DependenciesClientOptions,
): DependenciesClient {
  if (!options.baseUrl) {
    throw new Error("DependenciesClient: baseUrl is required");
  }
  const doFetch: typeof fetch =
    options.fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  const call = async <T>(run: () => Promise<Response>): Promise<T> => {
    let response: Response;
    try {
      response = await run();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new DependenciesApiError(0, undefined, `dependency request failed: ${message}`);
    }
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = undefined;
    }
    if (!response.ok) {
      throw readFailure(response.status, payload);
    }
    return payload as T;
  };

  return {
    getUpstream(assetId, depth) {
      return call<unknown>(() =>
        doFetch(dependencyUpstreamPath(assetId, options.baseUrl, depth), { method: "GET" }),
      ).then((payload) => asLineage(payload, "dependency upstream"));
    },

    getDownstream(assetId, depth) {
      return call<unknown>(() =>
        doFetch(dependencyDownstreamPath(assetId, options.baseUrl, depth), { method: "GET" }),
      ).then((payload) => asLineage(payload, "dependency downstream"));
    },

    getInputs(assetId) {
      return call<unknown>(() =>
        doFetch(dependencyInputsPath(assetId, options.baseUrl), { method: "GET" }),
      ).then((payload) => {
        const row = expectRecord(payload, "dependency inputs");
        return {
          asset_id: typeof row.asset_id === "string" ? row.asset_id : "",
          inputs: Array.isArray(row.inputs) ? (row.inputs as DependencyInputNode[]) : [],
        };
      });
    },

    addDependency(input) {
      return call<{ id: number }>(() =>
        doFetch(dependenciesCollectionPath(options.baseUrl), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(buildAddDependencyBody(input)),
        }),
      ).then((payload) => {
        const row = expectRecord(payload, "add dependency");
        if (typeof row.id !== "number") {
          throw new DependenciesApiError(200, "INVALID_DEPENDENCY_RESPONSE", "Invalid add dependency response");
        }
        return { id: row.id };
      });
    },

    removeDependency(dependencyId) {
      // Why 本地先过一遍 `ParseIntPipe` 的判据：后端那条非整数回 400，而"发出去再读回
      // 一句 400"是白跑；同一条正则两边都放（值本身是契约，见 PARSE_INT_RE 的 Why）。
      if (typeof dependencyId !== "number" || !PARSE_INT_RE.test(String(dependencyId))) {
        return Promise.reject(
          new DependenciesApiError(400, "INVALID_REQUEST", PARSE_INT_FAILED_MESSAGE),
        );
      }
      return call<{ ok: boolean; deleted: boolean }>(() =>
        doFetch(dependencyEdgePath(dependencyId, options.baseUrl), { method: "DELETE" }),
      ).then((payload) => {
        const row = expectRecord(payload, "remove dependency");
        return { ok: row.ok === true, deleted: row.deleted === true };
      });
    },
  };
}
