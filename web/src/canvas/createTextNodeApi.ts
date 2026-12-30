/** 建文本节点的前端客户端 —— `POST /api/canvas/text-node` 建那一支（`src/server/app.py` 的 `text_node_route`）。
 *
 * 画布自身"双击空白建节点"那条路，本仓把两步压成一步：直接走这条建路由——节点一出生
 * 就是带 `path` 的资产节点，编辑器 / 落盘 / 刷新全链路都是已有代码照常工作。
 * ⚠️ **准确口径**：`POST /api/files/text-asset` 是**粘贴**路径的路由
 * （`createTextAsset`），不是建节点那条——**半对的拷贝比全错更难发现**。
 *
 * 回执形状与建那一支的出网同形（`src/server/app.py` 的 `text_node_route`）：
 * `{nodeId, assetId, path, contentLength, created:true}`；非 2xx 回 `{code, message}`。
 */

import { TEXT_NODE_API_PATH } from "./constants";

/** 建文本节点失败。带 HTTP 状态码与后端业务码（`{code, message}` 错误体）。 */
export class CreateTextNodeError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "CreateTextNodeError";
    this.status = status;
    this.code = code;
  }
}

export interface CreateTextNodeInput {
  content: string;
  name?: string;
  position?: { x: number; y: number };
}

/** 建那一支的出网（`src/server/app.py` 的 `text_node_route`）。 */
export interface CreateTextNodeResult {
  nodeId: string;
  assetId: string;
  path: string;
  contentLength: number;
  created: true;
}

/** 注入点用的函数签名（测试给假实现，生产由 App 绑定网关基址）。 */
export type CreateTextNodeFn = (input: CreateTextNodeInput) => Promise<CreateTextNodeResult>;

export interface CreateTextNodeApiOptions {
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
}

export function createTextNodeViaApi(
  options: CreateTextNodeApiOptions,
  input: CreateTextNodeInput,
): Promise<CreateTextNodeResult> {
  // Why 构造期校验：baseUrl 缺失时拼出坏 URL，fetch 的报错会把排障引向网络而不是配置
  // （与 `CanvasClient` 构造器同一条防御）。
  if (!options.baseUrl) {
    throw new Error("createTextNodeViaApi: baseUrl is required");
  }
  return requestTextNode(options, input);
}

async function requestTextNode(
  options: CreateTextNodeApiOptions,
  input: CreateTextNodeInput,
): Promise<CreateTextNodeResult> {
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));

  let response: Response;
  try {
    response = await fetchImpl(`${options.baseUrl}${TEXT_NODE_API_PATH}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    });
  } catch (error) {
    // 网络层失败（fetch 直接抛）：包成 status 0，不静默。
    const message = error instanceof Error ? error.message : String(error);
    throw new CreateTextNodeError(0, undefined, `create text node failed: ${message}`);
  }

  if (response.ok) {
    try {
      const payload = (await response.json()) as CreateTextNodeResult;
      // 建那一支的回执必须带 created:true 与 nodeId；形状不对 = 契约破裂，
      // 诚实报错而不是拿着半个回执去"建出"一个假节点。
      if (payload.created !== true || typeof payload.nodeId !== "string") {
        throw new CreateTextNodeError(
          response.status,
          undefined,
          `create text node response shape mismatch (status ${response.status})`,
        );
      }
      return payload;
    } catch (error) {
      if (error instanceof CreateTextNodeError) throw error;
      throw new CreateTextNodeError(
        response.status,
        undefined,
        `create text node response is not valid JSON (status ${response.status})`,
      );
    }
  }

  // 非 2xx：`{code, message}`；body 不是 JSON 时只有状态码（不掩盖状态）。
  let code: string | undefined;
  let message: string | undefined;
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    code = typeof body.code === "string" ? body.code : undefined;
    message = typeof body.message === "string" ? body.message : undefined;
  } catch {
    // body 不可解析：走下面的兜底措辞。
  }
  throw new CreateTextNodeError(
    response.status,
    code,
    message ?? `create text node failed with status ${response.status}`,
  );
}
