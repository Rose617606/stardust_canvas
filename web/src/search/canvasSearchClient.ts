/** 搜索客户端 —— 画布搜索请求。
 *
 * 三条口径：参数只有 `query` 与 `limit`（**不发 `fields`**）、`limit` 恒 `"20"`、
 * 取结果的键叫 `matches`。
 *
 * ⚠️ **本模块的一处取舍**：不把传输失败与
 * 400/500 应答**一起**吞成"没有结果"。后端把 `query` 定为必填（`src/server/app.py` 的 `search_canvas`
 * 明确写了理由：回 200 空会让客户端以为"搜过了、没有"），吞掉就等于把后端
 * 特意区分出来的那一格又抹平。所以这里让错误**抛出去**由调用方呈现。
 * 空查询的**客户端**闸（`query.trim()` 为空就 `clear()` 后返回）照做，正常路径根本发不出那个 400。
 */

import {
  CANVAS_SEARCH_PATH,
  SEARCH_LIMIT_PARAM,
  SEARCH_MATCHES_KEY,
  SEARCH_QUERY_PARAM,
  SEARCH_RESULT_LIMIT,
} from "./searchConstants";

/** 一条命中。`buildNodeSummary` 的形状（`node_views.py` 的 `build_node_summary`）+ `matchedField`
 * （`src/canvas/read_surface.py` 的 `search_nodes`）。所有字段都可能缺席——缺字段时用 `match.name ?? match.id` 兜底。 */
export interface CanvasNodeMatch {
  id: string;
  type?: string;
  name?: string;
  promptSnippet?: string;
  matchedField?: string;
  [key: string]: unknown;
}

/** 搜索失败。形状与 `CanvasSaveError` 同（status + 后端业务码），但**不是同一个类**——
 * 两者是两个契约（保存栅栏 vs 搜索入参），共用一个类名会让 catch 分不清该走哪条恢复路径。 */
export class CanvasSearchError extends Error {
  readonly status: number;
  readonly code: string | undefined;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "CanvasSearchError";
    this.status = status;
    this.code = code;
  }
}

export interface CanvasSearchOptions {
  /** 网关基址（同源代理前缀或绝对 URL）。 */
  baseUrl: string;
  /** 注入用（测试给假 fetch；生产缺省用全局 fetch）。 */
  fetchImpl?: typeof fetch;
  /** 取消信号：上一次搜索还在飞时换新查询，靠它撤单（`abortRef.current?.abort()`）。 */
  signal?: AbortSignal;
}

/** 拼查询串。次序：query 在前（`URLSearchParams({query, limit})`）。 */
export function buildCanvasSearchUrl(baseUrl: string, query: string, limit: number): string {
  const params = new URLSearchParams({
    [SEARCH_QUERY_PARAM]: query,
    [SEARCH_LIMIT_PARAM]: String(limit),
  });
  return `${baseUrl}${CANVAS_SEARCH_PATH}?${params.toString()}`;
}

/** 读数组字段：不是数组就当空表。
 * 它挡的是"应答体形状不对"——不抛、不猜，回空。 */
export function readMatchesField(body: unknown): CanvasNodeMatch[] {
  if (!body || typeof body !== "object") return [];
  const value = (body as Record<string, unknown>)[SEARCH_MATCHES_KEY];
  return Array.isArray(value) ? (value as CanvasNodeMatch[]) : [];
}

/**
 * 搜一次画布节点。命中回数组；失败抛 `CanvasSearchError`；被 abort 时抛 `AbortError`。
 *
 * Why abort 单独走：调用方要能区分"这次搜索被我自己撤了"（忽略）与"这次搜索坏了"（报错）。
 * 把 abort 也包成 `CanvasSearchError` 会让每次换查询都闪一次错误态。
 */
export async function searchCanvasNodes(
  query: string,
  options: CanvasSearchOptions,
): Promise<CanvasNodeMatch[]> {
  const { baseUrl, fetchImpl, signal } = options;
  if (!baseUrl) {
    // 构造期校验同 CanvasClient：基址缺失时每个请求都拼出坏 URL，
    // 而 fetch 的报错会把排障引向网络而不是配置。
    throw new CanvasSearchError(0, undefined, "searchCanvasNodes: baseUrl is required");
  }
  if (query === "") {
    // 契约闸：后端的 `query` 是 `@IsString() @IsNotEmpty()`，空串回 400（`src/server/app.py` 的 `_query_integer`）。
    // 与其发出去换一个 400，不如在这里就停下——调用方的空查询闸本就不该走到这。
    throw new CanvasSearchError(0, undefined, "searchCanvasNodes: query must not be empty");
  }

  const doFetch = fetchImpl ?? ((...args: Parameters<typeof fetch>) => fetch(...args));
  let response: Response;
  try {
    response = await doFetch(buildCanvasSearchUrl(baseUrl, query, SEARCH_RESULT_LIMIT), {
      method: "GET",
      signal,
    });
  } catch (error) {
    if (isAbortError(error)) throw error;
    const message = error instanceof Error ? error.message : String(error);
    throw new CanvasSearchError(0, undefined, `canvas search failed: ${message}`);
  }

  if (!response.ok) {
    const { code, message } = await readErrorBody(response);
    throw new CanvasSearchError(
      response.status,
      code,
      message ?? `canvas search failed with status ${response.status}`,
    );
  }

  try {
    return readMatchesField((await response.json()) as unknown);
  } catch (error) {
    if (isAbortError(error)) throw error;
    // 2xx 但 body 不是 JSON：契约破裂，诚实报错而不是回一个"没有结果"。
    throw new CanvasSearchError(
      response.status,
      undefined,
      `canvas search response is not valid JSON (status ${response.status})`,
    );
  }
}

/** abort 的判定。
 *
 * Why 不写成 `error instanceof Error && error.name === ...`：取消抛的是 `DOMException`，
 * 而**它是不是 `Error` 的子类跟宿主有关**（规范里是、jsdom 里不是）——同一段代码
 * 在测试里和在浏览器里结果不同，是最难查的那种分叉。改成鸭子判：只看 `name`。
 * 取消的判定标准就是 `name === "AbortError"`（WHATWG fetch 明文），不是继承关系。
 */
export function isAbortError(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    (error as { name?: unknown }).name === "AbortError"
  );
}

/** 错误体解析：`{code, message}`；body 不是 JSON 时只有状态码（不掩盖状态）。
 * 与 `canvasClient.readErrorBody` 同款——见本文件头"记录差异"上一条的说明。 */
async function readErrorBody(response: Response): Promise<{ code?: string; message?: string }> {
  try {
    const body = (await response.json()) as { code?: unknown; message?: unknown };
    return {
      code: typeof body.code === "string" ? body.code : undefined,
      message: typeof body.message === "string" ? body.message : undefined,
    };
  } catch {
    return {};
  }
}
