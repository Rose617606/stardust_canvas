/** 开生成任务的两条口的传输面（任务 9 第 2 段-b）。
 *
 * | 这一条 | 路由 | 出网 |
 * |---|---|---|
 * | 盘上有哪几条工作流 | `GET /api/canvas/workflows`（200） | `{"workflows":[{"workflowId","displayName","mediaType"}]}` |
 * | 开一张卡 | `POST /api/canvas/generation-task`（201） | `{"nodeId"}` |
 *
 * 两条都是**本仓自造**的口，形状与用例：
 * `src/server/routers/generation.py` 的 `create_generation_task_route` 与 `list_workflows_route`（两条同文件路由）、`tests/server/test_generation_task_routes.py`、
 * `tests/server/test_workflow_list_route.py`。非 2xx 一律 `{code, message}`
 * （`src/server/http_errors.py`）；网络层失败 status 0。
 *
 * ## ★ 「用哪条工作流」这一格是本模块独有的判断，别在别处再写一份
 *
 * 卡上的 `model_id` **就是工作流库里的 id**（`MODEL_ID_KEY`（`src/engines/comfyui_engine.py` 的 `_read_submit_envelope`）取 `model_id`，
 * `library.load`（`src/engines/comfyui_engine.py` 的 `_load_injected_workflow`）随后载它；~~`src/engines/comfyui_engine.py` 的 `ComfyUIGenerateEngine.generate_image`~~ 已漂）：
 * 挑一条盘上不存在的工作流等于造一张跑不动的卡。
 * 所以节点类型**取自工作流自己声明的 `media_type`**，取值链只有一条：
 * `generationTaskNodeTypeForMediaType`。
 *
 * 它回 `null` 的两种情况（**都当场拒、一次网络都不发**）：
 * 1. **没声明**（`media_type: null`）——后端那侧刻意"不编一个"（见
 *    `engines/workflow_library.WorkflowSummary` 的不对称记录）；
 * 2. **声明成本仓四种之外**（`media_type` 不是闭集，`mesh` / `3d` 都合法）——
 *    替服务端挑四种里的一种发过去就是**猜**，而猜错的代价是一次生成。
 *
 * ## 两条"发出去之前先挡"的守卫（与 `executeGroup` 那条空 groupId 同一条理由）
 *
 * 挡掉的是**注定失败**的往返，报错说得清是谁的入参错：类型不在四种里（后端回 400）、
 * 位置不是两个有限数（写侧 `canvas/position_canonical.is_finite_canvas_position`
 * 为假时会**静默丢掉**那个位置，卡落在原点、一句日志都没有）。
 */

import {
  GENERATION_TASK_API_PATH,
  GENERATION_TASK_NODE_TYPES,
  WORKFLOW_LIST_API_PATH,
} from "./constants";
import { readParamSchema, type ParamSchemaView } from "./paramSchema";

/** 能开出来的四种节点类型（与后端那道闸同一条判据，见 `constants.GENERATION_TASK_NODE_TYPES`）。 */
export type GenerationTaskNodeType = (typeof GENERATION_TASK_NODE_TYPES)[number];

/** 清单里的一行（`GET /api/canvas/workflows` 的三格 ＋ P-474 的两个过滤键）。 */
export interface WorkflowOption {
  workflowId: string;
  displayName: string;
  /** 工作流声明的媒体类型；**没声明就是 null**（不是空串、也不是猜的 `"image"`）。 */
  mediaType: string | null;
  /**
   * P-474 统一注册表轨：`"local"`（目录扫描派生）或 `"cloud"`（注册表云行）。
   * 旧后端没有这一格 ⇒ `undefined`，按本地处理（菜单行为不变）。
   */
  track?: string;
  /**
   * P-474 条目开关。缺键 ⇒ 启用（旧后端/旧夹具没有这一格）。
   * `false` 的条目不进用户菜单；MCP 选型侧另有可读拒绝。
   */
  enabled?: boolean;
  /**
   * P-461-B：产品层参数 schema（可选）。**只有带 schema 的行才有这个键**；
   * 缺键/null/非法/版本≠1 一律省略（前端按 presence 判断，回落旧白名单）。
   */
  paramSchema?: ParamSchemaView;
}

/** 建卡的回执（`POST /api/canvas/generation-task` 的 201）。 */
export interface GenerationTaskResult {
  nodeId: string;
}

/** 列一次清单的函数签名（`AddNodeMenu` 的注入点；测试给假实现）。 */
export type ListWorkflowsFn = () => Promise<WorkflowOption[]>;

/**
 * 同一网关基址的清单请求**单飞**（P-461-B e1 慢清单复验）。
 *
 * Why：chat 侧 `useChatModels`、详情参数区 `useListWorkflows`、建卡菜单各自都调
 * `listWorkflows()`，URL 完全相同。慢代理实测（5646→9146 6s）下，浏览器对同源
 * 并发 GET 是**串行**的（3 个并发 fetch 实测 6/12/18s 才回），于是详情那发排在
 * chat 的两发后面，12s 窗口内参数区永远等不到——不是解析失败，是**请求排队**。
 * 这里按 `baseUrl` 复用**在飞**的同一个 Promise：先到的请求代表所有消费者，
 * 后到的直接搭车；settle 即摘除（不缓存结果，重试仍会真发新请求）。
 *
 * 只对**生产缺省 fetch**生效：测试注入 `fetchImpl` 时一律直发，避免用例间串味。
 */
const workflowListInFlight = new Map<string, Promise<WorkflowOption[]>>();

/** 开生成任务失败。带 HTTP 状态码与后端业务码（`{code, message}` 错误体）。 */
export class GenerationTaskApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "GenerationTaskApiError";
    this.status = status;
    this.code = code;
  }
}

/**
 * 这条工作流能不能开、开成哪一种节点 —— **唯一的判据**。
 *
 * Why 提成一个导出函数而不是散在调用点：菜单要拿它决定**那一条可不可点**
 * （`AddNodeMenu`），客户端要拿它决定**发什么 `nodeType`**（`createGenerationTask`）。
 * 两处各写一份，就会出现"菜单上点得动、发出去却 400"这种两边各自看起来都对的组合。
 */
export function generationTaskNodeTypeForMediaType(
  mediaType: string | null,
): GenerationTaskNodeType | null {
  const known: readonly string[] = GENERATION_TASK_NODE_TYPES;
  if (typeof mediaType !== "string" || !known.includes(mediaType)) return null;
  return mediaType as GenerationTaskNodeType;
}

export interface GenerationTaskClient {
  listWorkflows(): Promise<WorkflowOption[]>;
  /** 用**这条工作流**开一张空卡（位置可选，不给就让后端落到默认点）。 */
  createGenerationTask(
    workflow: WorkflowOption,
    position: { x: number; y: number },
  ): Promise<GenerationTaskResult>;
}

export interface GenerationTaskClientOptions {
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
}

export function createGenerationTaskClient(
  options: GenerationTaskClientOptions,
): GenerationTaskClient {
  // Why 构造期校验：baseUrl 缺失时拼出坏 URL，fetch 的报错会把排障引向网络而不是配置
  // （与 `createTextNodeViaApi` / `createExecuteGroupClient` 同一条防御）。
  if (!options.baseUrl) {
    throw new Error("createGenerationTaskClient: baseUrl is required");
  }
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));
  const shareListRequests = options.fetchImpl === undefined;

  const runListWorkflows = async (): Promise<WorkflowOption[]> => {
    let response: Response;
    try {
      response = await fetchImpl(`${options.baseUrl}${WORKFLOW_LIST_API_PATH}`, {
        method: "GET",
      });
    } catch (error) {
      // 网络层失败（fetch 直接抛）：包成 status 0，不静默。
      const message = error instanceof Error ? error.message : String(error);
      throw new GenerationTaskApiError(0, undefined, `list workflows failed: ${message}`);
    }
    if (!response.ok) {
      throw await readFailure(response, "list workflows");
    }
    return readWorkflows(await readJson(response, "list workflows"), response.status);
  };

  return {
    listWorkflows(): Promise<WorkflowOption[]> {
      if (!shareListRequests) return runListWorkflows();
      const key = options.baseUrl;
      const inFlight = workflowListInFlight.get(key);
      if (inFlight !== undefined) return inFlight;
      const pending = runListWorkflows().finally(() => {
        workflowListInFlight.delete(key);
      });
      workflowListInFlight.set(key, pending);
      return pending;
    },

    async createGenerationTask(
      workflow: WorkflowOption,
      position: { x: number; y: number },
    ): Promise<GenerationTaskResult> {
      const nodeType = generationTaskNodeTypeForMediaType(workflow.mediaType);
      if (nodeType === null) {
        // 守卫 ①（见模块头）：不替服务端挑一个类型，也不浪费一次明知会被拒的往返。
        throw new GenerationTaskApiError(
          0,
          undefined,
          `开不了：工作流 ${workflow.workflowId} 没声明能开的类型` +
            `（media_type=${JSON.stringify(workflow.mediaType)}）——能开的只有 ` +
            `${GENERATION_TASK_NODE_TYPES.join(" / ")} 这四种。`,
        );
      }
      if (!isFinitePosition(position)) {
        throw new GenerationTaskApiError(
          0,
          undefined,
          `开不了：position 必须是两个有限数（拿到 ${JSON.stringify(position)}）` +
            "——坏位置在写侧会被静默丢掉，卡会落在原点。",
        );
      }

      let response: Response;
      try {
        response = await fetchImpl(`${options.baseUrl}${GENERATION_TASK_API_PATH}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            nodeType,
            // ★ 卡上的 `model_id` = 工作流 id（后端那一侧它就是工作流库里的钥匙）。
            modelId: workflow.workflowId,
            position,
          }),
        });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        throw new GenerationTaskApiError(0, undefined, `create generation task failed: ${message}`);
      }
      if (!response.ok) {
        throw await readFailure(response, "create generation task");
      }
      const payload = await readJson(response, "create generation task");
      if (
        typeof payload !== "object" ||
        payload === null ||
        typeof (payload as GenerationTaskResult).nodeId !== "string"
      ) {
        // 形状不对 = 契约破裂：不拿半个回执去当"建好了"（建卡那条路由的 500
        // 就是"写完了却找不到那张卡"，这一格必须比它更早地把话说清楚）。
        throw new GenerationTaskApiError(
          response.status,
          undefined,
          `create generation task response shape mismatch (status ${response.status})`,
        );
      }
      return payload as GenerationTaskResult;
    },
  };
}

function isFinitePosition(position: { x: number; y: number }): boolean {
  return Number.isFinite(position.x) && Number.isFinite(position.y);
}

/** 2xx 之外的 body 一律 `{code, message}`；解不出来就只报状态码（不掩盖状态）。 */
async function readFailure(
  response: Response,
  what: string,
): Promise<GenerationTaskApiError> {
  let code: string | undefined;
  let message: string | undefined;
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    code = typeof body.code === "string" ? body.code : undefined;
    message = typeof body.message === "string" ? body.message : undefined;
  } catch {
    // body 不可解析：走下面的兜底措辞。
  }
  return new GenerationTaskApiError(
    response.status,
    code,
    message ?? `${what} failed with status ${response.status}`,
  );
}

async function readJson(response: Response, what: string): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new GenerationTaskApiError(
      response.status,
      undefined,
      `${what} response is not valid JSON (status ${response.status})`,
    );
  }
}

function readWorkflows(payload: unknown, status: number): WorkflowOption[] {
  const rows =
    typeof payload === "object" && payload !== null
      ? (payload as { workflows?: unknown }).workflows
      : undefined;
  if (!Array.isArray(rows)) {
    throw new GenerationTaskApiError(
      status,
      undefined,
      `list workflows response shape mismatch (status ${status})`,
    );
  }
  return rows.map((row) => readWorkflow(row, status));
}

/** 一行清单：三格的类型都要对。**多带的键照收**（清单将来加字段不该让菜单整条打不开）。 */
function readWorkflow(row: unknown, status: number): WorkflowOption {
  const candidate =
    typeof row === "object" && row !== null
      ? (row as {
          workflowId?: unknown;
          displayName?: unknown;
          mediaType?: unknown;
          track?: unknown;
          enabled?: unknown;
          paramSchema?: unknown;
        })
      : {};
  const { workflowId, displayName, mediaType, track, enabled } = candidate;
  if (
    typeof workflowId !== "string" ||
    typeof displayName !== "string" ||
    // `mediaType` 那一格：`null` = 后端真的查过货单、没声明；**缺键**是另一回事
    // （契约破裂）——两者在这里分开判，不合并成"反正都开不了"。
    !(mediaType === null || typeof mediaType === "string") ||
    // P-474：两格都是**可选**（旧后端没有）。给了就必须是正确类型，不给按
    // local/enabled 处理——与 `AddNodeMenu` 的过滤判据同一条（缺键不拦截）。
    (track !== undefined && typeof track !== "string") ||
    (enabled !== undefined && typeof enabled !== "boolean")
  ) {
    throw new GenerationTaskApiError(
      status,
      undefined,
      `list workflows response shape mismatch (status ${status})`,
    );
  }
  // P-461-B：schema 是**可选**的；解析失败/缺键/版本≠1 ⇒ 省略整个键（降级旧表），
  // **不抛**——一份坏 schema 不该让整条清单打不开。
  const paramSchema = readParamSchema(candidate.paramSchema);
  return {
    workflowId,
    displayName,
    mediaType,
    ...(track === undefined ? {} : { track }),
    ...(enabled === undefined ? {} : { enabled }),
    ...(paramSchema === null ? {} : { paramSchema }),
  };
}
