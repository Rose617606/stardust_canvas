/** undo 口客户端 —— 对应两处消费者共用的那一发请求。
 *
 * 发法是**窄的**（后端模块头钉过这件事）：`POST` ＋ `Content-Type: application/json`
 * ＋ **没有 `body` 字段**。这里保持同一形状——多带一个体就是把这条窄路改宽。
 *
 * 判分支的是调用方（toast 那颗钮与面板 Ctrl+Z 走两套 switch，
 * 见 `FilePanel`）——所以本客户端**不**按状态码抛错：非 2xx 也把回体交出来，
 * 只有网络层失败（fetch 直接抛）才抛。
 */

import { GATEWAY_BASE_URL } from "../api/mediaUrl";
import { UNDO_API_PATH } from "./undoConstants";

/** 成功回体（`Undo.summarize` 第 1 支）。 */
export interface UndoSuccessBody {
  ok: true;
  restored?: string[];
}

/** 失败回体（`summarize` 第 2/3 支）——`failed[]` 只在 batch 全败或 partial 时出现。 */
export interface UndoFailureBody {
  ok: false;
  errorType: string;
  errorMessage?: string;
  restored?: string[];
  failed?: { path?: string; reason?: string }[];
}

/** 非 2xx 的**错误体**（网关全局兜底 `{code,message}`，`src/server/app.py`）。
 *
 * 与 2xx 业务失败体（`{ok:false,…}`）**不是同一形状**：这一支只有原因、没有
 * `errorType`。客户端仍照旧交回体，判读留给调用方（模块头注）。
 *
 * ★ 契约更正：空栈已从 `201 + {ok:false,errorType:"empty-stack"}` 改成
 * **`409 + {code:"UNDO_STACK_EMPTY", message:"Undo stack is empty"}`**
 * （`src/server/routers/undo.py`）——所以这一支不再只装"传输层故障"，业务失败也会走它。
 *
 * ★ 三②契约：`expired` → **410 `UNDO_TARGET_EXPIRED`**、
 * `path-conflict` → **409 `UNDO_PATH_CONFLICT`**、`partial` → **207**（仍 2xx，
 * 体是业务形状 `{ok:false,errorType:"partial",restored,failed}`，不落这一支）。
 * `responseOk` 仍是 `res.ok`：207 判真——前端"部分复原仍要刷新"的既有读法不用改。
 * `ok`/`errorType`/`errorMessage` 声明成 `undefined` 只为让 union 的属性访问保持类型安全。 */
export interface UndoHttpErrorBody {
  code?: string;
  message?: string;
  ok?: undefined;
  errorType?: undefined;
  errorMessage?: undefined;
}

export type UndoResponseBody = UndoSuccessBody | UndoFailureBody | UndoHttpErrorBody;

/** 一发 undo 的原始结果（**不**做分支判断）。 */
export interface UndoHttpResult {
  /** `res.ok`（200–299）。 */
  responseOk: boolean;
  status: number;
  statusText: string;
  /** 回体读不出（非 JSON/空体）＝ `null`（`res.json().catch(() => null)`）。 */
  body: UndoResponseBody | null;
}

export interface UndoClient {
  /** 发一发 `POST /api/operations/undo`；网络层失败会抛。 */
  undo(signal?: AbortSignal): Promise<UndoHttpResult>;
}

export interface UndoClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}

export function createUndoClient(options: UndoClientOptions = {}): UndoClient {
  const baseUrl = options.baseUrl ?? GATEWAY_BASE_URL;
  const fetchImpl: typeof fetch = options.fetchImpl ?? ((...args) => fetch(...args));

  return {
    async undo(signal) {
      // 形状 B 的直发点（契约抽取器按这一句认这条绳子，同例 `web/src/canvas/createTextNodeApi.ts` 的 `requestTextNode`）。
      const response = await fetchImpl(`${baseUrl}${UNDO_API_PATH}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal,
      });
      let body: UndoResponseBody | null = null;
      try {
        body = (await response.json()) as UndoResponseBody;
      } catch {
        body = null;
      }
      return {
        responseOk: response.ok,
        status: response.status,
        statusText: response.statusText,
        body,
      };
    },
  };
}
