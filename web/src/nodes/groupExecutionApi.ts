/** 「跑这一组」按钮的传输面 —— `POST /api/canvas/execute-group`
 * （`src/server/routers/generation.py` 的 `execute_group_route`）。
 *
 * 契约（与后端那条路由的用例同源，`tests/server/test_execute_group_routes.py`）：
 *
 * - 入参 `{groupId}`（DTO 只有这一个字段，`@IsString() @IsNotEmpty()`；多一个键回 400）；
 * - 头 `x-session-id`（`SESSION_ID_HEADER`）——后端只当日志与
 *   `task:completed` 的标签，没传也 200（本仓照发，值见 `canvasSessionId`）；
 * - **200 两条路**：`noop`（组里没有可执行的节点）与 `started`（后台跑），
 *   出网同形状 `{executionId, totalLayers, executableCount, totalChildren,
 *   skipped:{nonExecutableCount}, message, noop}`；
 * - 非 2xx 回 `{code, message}`（组不在 / 不是组 / 重入 / 入参不合契约都是 400）。
 *
 * ⚠️ 本版**没有推送**（事件总线是空实现）：`started` 之后画布上的新节点要靠
 * 用户**刷新**才看得见——所以按钮的提示里必须带这一句（`GroupNode.tsx`）。
 */

import { createContext, useContext, useMemo } from "react";
import {
  EXECUTE_GROUP_API_PATH,
  resolveGatewayBaseUrl,
  SESSION_ID_HEADER,
} from "../canvas/constants";

/** 两种"查不到"的 HTTP 状态：404＝从没记录/未知，410＝过期（同一条 UI 处置）。 */
const HTTP_NOT_FOUND = 404;
const HTTP_GONE = 410;

/** 状态口 200 的合法 status 值（与后端 `EXECUTION_STATUS_*` 三个常量对齐）。 */
const GROUP_EXECUTION_STATUS_VALUES: ReadonlySet<string> = new Set([
  "running",
  "succeeded",
  "failed",
]);

/** 重跑失败。带 HTTP 状态码与后端业务码（`{code, message}` 错误体）。 */
export class ExecuteGroupError extends Error {
  readonly status: number;
  readonly code: string | undefined;
  /** 后端明确说"要不要重试"时带出来（`retryable`）；没带＝`undefined`。 */
  readonly retryable: boolean | undefined;

  constructor(
    status: number,
    code: string | undefined,
    message: string,
    retryable?: boolean,
  ) {
    super(message);
    this.name = "ExecuteGroupError";
    this.status = status;
    this.code = code;
    this.retryable = retryable;
  }
}

/** 200 的出网（noop / started 同形状）。
 *
 * ⚠️ 四个计数键是**后端契约上必有**的（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.run_layers`），但形状闸
 * （`readResult`）只钉 `noop`/`executionId`/`message`——计数缺席时不判整条回执失败，
 * 由渲染层照实说"没带计数"（`GroupNode.numberOrNull`，那三条用例是它的牙）。 */
export interface ExecuteGroupResult {
  executionId: string;
  totalLayers: number;
  executableCount: number;
  totalChildren: number;
  skipped: { nonExecutableCount: number };
  message: string;
  /** `true` = 组里没有可执行的节点，**没有**启动任何东西（这也是 200）。 */
  noop: boolean;
}

export interface ExecuteGroupClient {
  executeGroup(groupId: string): Promise<ExecuteGroupResult>;
  /** P-04：按 executionId 查组跑状态（只读；**绝不重发 execute-group**）。 */
  getExecutionStatus(executionId: string): Promise<GroupExecutionStatusResult>;
}

/** 状态口 200 的三个终态/在途值（后端 `group_execution.py` 的同名常量）。 */
export type GroupExecutionStatus = "running" | "succeeded" | "failed";

/** 状态口 200 的回执（**恰好五键**，计数不小于 0）。
 *
 * `error_message`（P-232b/P-232c）：成功/在途恒 `null`；失败/崩溃是 `task:completed`
 * 的**同一句**。旧服务没有这一键 ⇒ `readStatusResult` 按 `null` 兼容
 * （不把"没带"升级成"形状破裂"）；带了却不是字符串/null ⇒ 照旧报形状错。 */
export interface GroupExecutionStatusSnapshot {
  status: GroupExecutionStatus;
  completed: number;
  failed: number;
  pending: number;
  error_message: string | null;
}

/** 状态口的结果：查不到（404/410）是**合法的"不知道"**，不是异常、更不是 done。 */
export type GroupExecutionStatusResult =
  | GroupExecutionStatusSnapshot
  | { status: "unknown" };

/** 状态口的 URL（具名构造器：契约闸按它抽 `{}` 参数段）。 */
export function executeGroupStatusApiPath(executionId: string): string {
  return `${EXECUTE_GROUP_API_PATH}/${encodeURIComponent(executionId)}/status`;
}

export interface ExecuteGroupClientOptions {
  baseUrl: string;
  /** `x-session-id` 的值；缺省按标签页取（`canvasSessionId`）。 */
  sessionId?: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
}

/** 每标签页一个会话 id 的存储键（导出给用例——"刷新后照用同一个 id"是
 * `canvasSessionId` 的一半契约，钉住它就得能预置这个键）。 */
export const CANVAS_SESSION_STORAGE_KEY = "stardust-canvas-session-id";

let cachedSessionId: string | null = null;

/** 会话 id：进程内取一次、存 `sessionStorage`（同一标签页刷新不变）。
 *
 * Why 不每次现造：后端只是拿它当标签用，但"同一个标签页的两次重跑算不算同一次会话"
 * 在日志里得看得懂。存储不可用（无痕 / 被禁）时退化成"这次加载一个 id"——
 * 它不参与任何判定，退化不影响功能。
 */
export function canvasSessionId(): string {
  if (cachedSessionId === null) {
    cachedSessionId = readOrMintSessionId();
  }
  return cachedSessionId;
}

function readOrMintSessionId(): string {
  try {
    const store = globalThis.sessionStorage;
    const existing = store?.getItem(CANVAS_SESSION_STORAGE_KEY);
    if (existing !== null && existing !== undefined && existing !== "") {
      return existing;
    }
    const minted = mintSessionId();
    store?.setItem(CANVAS_SESSION_STORAGE_KEY, minted);
    return minted;
  } catch {
    // 存储被禁：不静默吞掉"功能坏了"——这里只丢一个标签的持久性（见 docstring）。
    return mintSessionId();
  }
}

function mintSessionId(): string {
  const cryptoApi = globalThis.crypto;
  if (cryptoApi !== undefined && typeof cryptoApi.randomUUID === "function") {
    return `canvas-web-${cryptoApi.randomUUID()}`;
  }
  return `canvas-web-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/** 环境变量缺省时的网关基址（与 `App.tsx` / `textContentApi.ts` 同一条口径：
 * 显式 URL 或同源 `/canvas-api` 代理——dev 代理在 `vite.config.ts`）。 */
export const DEFAULT_EXECUTE_GROUP_BASE_URL = resolveGatewayBaseUrl();

export function createExecuteGroupClient(
  options: ExecuteGroupClientOptions,
): ExecuteGroupClient {
  // Why 构造期校验：baseUrl 缺失时拼出坏 URL，fetch 的报错会把排障引向网络而不是配置
  // （与 `createTextNodeViaApi` 同一条防御）。
  if (!options.baseUrl) {
    throw new Error("createExecuteGroupClient: baseUrl is required");
  }
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));
  const sessionId = options.sessionId ?? canvasSessionId();

  return {
    async executeGroup(groupId: string): Promise<ExecuteGroupResult> {
      // 空 `groupId` 后端必回 400（DTO 的 `@IsNotEmpty()`）——本层先挡，
      // 省掉一次注定失败的往返，且报错里说得清是调用方没给值。
      if (typeof groupId !== "string" || groupId === "") {
        throw new ExecuteGroupError(
          0,
          undefined,
          "execute group: groupId must be a non-empty string",
        );
      }

      let response: Response;
      try {
        response = await fetchImpl(`${options.baseUrl}${EXECUTE_GROUP_API_PATH}`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            [SESSION_ID_HEADER]: sessionId,
          },
          body: JSON.stringify({ groupId }),
        });
      } catch (error) {
        // 网络层失败（fetch 直接抛）：包成 status 0，不静默。
        const message = error instanceof Error ? error.message : String(error);
        throw new ExecuteGroupError(0, undefined, `execute group failed: ${message}`);
      }

      if (response.ok) {
        let payload: unknown;
        try {
          payload = await response.json();
        } catch {
          throw new ExecuteGroupError(
            response.status,
            undefined,
            `execute group response is not valid JSON (status ${response.status})`,
          );
        }
        return readResult(payload, response.status);
      }

      // 非 2xx：`{code, message}`；body 不是 JSON 时只有状态码（不掩盖状态）。
      const failure = await readErrorBody(response);
      throw new ExecuteGroupError(
        response.status,
        failure.code,
        failure.message ?? `execute group failed with status ${response.status}`,
        failure.retryable,
      );
    },

    async getExecutionStatus(
      executionId: string,
    ): Promise<GroupExecutionStatusResult> {
      // 与 `executeGroup` 同一条防御：空 id 后端必回 404，本层先挡，报错说得清是谁没给值。
      if (typeof executionId !== "string" || executionId === "") {
        throw new ExecuteGroupError(
          0,
          undefined,
          "group execution status: executionId must be a non-empty string",
        );
      }

      let response: Response;
      try {
        response = await fetchImpl(
          `${options.baseUrl}${executeGroupStatusApiPath(executionId)}`,
          {
            method: "GET",
            headers: { [SESSION_ID_HEADER]: sessionId },
          },
        );
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        throw new ExecuteGroupError(
          0,
          undefined,
          `group execution status failed: ${message}`,
        );
      }

      // 404/410 = 从来没记录 / 过期 / 重启丢了。**这是合法的"不知道"**：
      // 折成 `{status:"unknown"}` 交给 UI 说"请查画布"，绝不抛成失败、更不当 done。
      if (response.status === HTTP_NOT_FOUND || response.status === HTTP_GONE) {
        return { status: "unknown" };
      }

      if (response.ok) {
        let payload: unknown;
        try {
          payload = await response.json();
        } catch {
          throw new ExecuteGroupError(
            response.status,
            undefined,
            `group execution status response is not valid JSON (status ${response.status})`,
          );
        }
        return readStatusResult(payload, response.status);
      }

      const failure = await readErrorBody(response);
      throw new ExecuteGroupError(
        response.status,
        failure.code,
        failure.message ??
          `group execution status failed with status ${response.status}`,
        failure.retryable,
      );
    },
  };
}

function readStatusResult(payload: unknown, status: number): GroupExecutionStatusSnapshot {
  // 形状不对 = 契约破裂：宁可报错也不拿半个回执断言"跑完了/还早"。
  if (typeof payload !== "object" || payload === null) {
    throw new ExecuteGroupError(
      status,
      undefined,
      `group execution status response shape mismatch (status ${status})`,
    );
  }
  const record = payload as Record<string, unknown>;
  const validStatus =
    typeof record.status === "string" && GROUP_EXECUTION_STATUS_VALUES.has(record.status);
  const counts = [record.completed, record.failed, record.pending];
  const validCounts = counts.every(
    (value) => typeof value === "number" && Number.isFinite(value) && value >= 0,
  );
  // P-232c：缺键 = 旧服务（四键）⇒ null；显式 null ⇒ null；字符串照收。
  // 其它类型是契约破裂——不把它 String() 成一句假的"失败原因"。
  const rawErrorMessage = record.error_message;
  const validErrorMessage =
    rawErrorMessage === undefined ||
    rawErrorMessage === null ||
    typeof rawErrorMessage === "string";
  if (!validStatus || !validCounts || !validErrorMessage) {
    throw new ExecuteGroupError(
      status,
      undefined,
      `group execution status response shape mismatch (status ${status})`,
    );
  }
  return {
    status: record.status as GroupExecutionStatus,
    completed: record.completed as number,
    failed: record.failed as number,
    pending: record.pending as number,
    error_message: typeof rawErrorMessage === "string" ? rawErrorMessage : null,
  };
}

interface ExecuteGroupErrorBody {
  code: string | undefined;
  message: string | undefined;
  retryable: boolean | undefined;
}

/** 非 2xx 的错误体：`{code, message, retryable?}`；body 不可解析时三格全空。 */
async function readErrorBody(response: Response): Promise<ExecuteGroupErrorBody> {
  try {
    const body = (await response.json()) as {
      code?: unknown;
      message?: unknown;
      retryable?: unknown;
    };
    return {
      code: typeof body.code === "string" ? body.code : undefined,
      message: typeof body.message === "string" ? body.message : undefined,
      retryable: typeof body.retryable === "boolean" ? body.retryable : undefined,
    };
  } catch {
    return { code: undefined, message: undefined, retryable: undefined };
  }
}

function readResult(payload: unknown, status: number): ExecuteGroupResult {
  // 形状不对 = 契约破裂：宁可诚实报错，也不拿半个回执去渲染一句假的"已启动"。
  if (
    typeof payload !== "object" ||
    payload === null ||
    typeof (payload as ExecuteGroupResult).noop !== "boolean" ||
    typeof (payload as ExecuteGroupResult).executionId !== "string" ||
    typeof (payload as ExecuteGroupResult).message !== "string"
  ) {
    throw new ExecuteGroupError(
      status,
      undefined,
      `execute group response shape mismatch (status ${status})`,
    );
  }
  return payload as ExecuteGroupResult;
}

/**
 * 注入点。Why 用 context 而不是把 client 当 prop 传下来：群组节点是 React Flow 按
 * `nodeTypes` 表渲染的（与 `TextContentClient` 同一条理由）——测试从这里注入假
 * client，**不装被测物本身**。
 */
const ExecuteGroupClientContext = createContext<ExecuteGroupClient | null>(null);

export const ExecuteGroupClientProvider = ExecuteGroupClientContext.Provider;

export function useExecuteGroupClient(): ExecuteGroupClient {
  const injected = useContext(ExecuteGroupClientContext);
  // Why useMemo：没有 provider 时每次 render 现造一个，会让它成为"每次都是新对象"
  // 的依赖（与 `useTextContentClient` 同一条防御）。
  return useMemo(
    () => injected ?? createExecuteGroupClient({ baseUrl: DEFAULT_EXECUTE_GROUP_BASE_URL }),
    [injected],
  );
}
