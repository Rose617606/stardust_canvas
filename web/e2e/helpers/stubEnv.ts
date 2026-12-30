/**
 * 桩层哨兵 · 环境骨架（mock 后端）＋「三断言」模板。
 *
 * ## 定位（Testing Trophy 口径）
 * 桩层 = 集成层：整页渲染 ＋ HTTP mock，守任务链的**前端半边**；真机层（Playwright）
 * 守「真布局真可达」。**两层不混判**。
 *
 * ## 三断言模板（每条任务链哨兵按此组织；覆盖不了的格子显式写 N/A ＋ 理由）
 *   ① 点得到   —— 用户动作在 DOM 上可执行。★ 桩层只证「元素在、事件可达」；
 *                「真机可见可点」归真机层（jsdom 不做布局，不许越权声称）。
 *   ② 请求对   —— 动作触发的 fetch 形状（method／url／body 关键键）与契约一致。
 *   ③ 结果可见 —— 界面按预期变化（DOM／属性断言）。
 *
 * ## 覆盖面与不覆盖面（#26：闸须自陈覆盖）
 * - 覆盖：整页挂载、动作→请求形状、界面状态变化。
 * - 不覆盖：真布局、真实网络、后端行为、视觉。
 *
 * 依据：《记录-20-auto-哨兵判据对照表》v1（Testing Trophy；Testing Library 核心原则）；
 *      mock 形状沿用本仓既有模式（`App.entries.test.tsx` 的 `vi.stubGlobal("fetch", …)`）。
 */
import { vi } from "vitest";

export interface MockRoute {
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  /** path 片段（`url.includes` 命中即可——够用且不引正则）。 */
  path: string;
  /** HTTP 状态码（缺省 200）。★ 201（建资源）／409（冲突）等按契约给值。 */
  status?: number;
  /** 回体；给函数则按 RequestInit 现算。 */
  respond: unknown | ((init?: RequestInit) => unknown);
}

export interface RecordedCall {
  method: string;
  url: string;
  /** JSON.parse 后的 body；无 body／非 JSON ⇒ undefined。 */
  body: unknown;
}

export interface MockBackend {
  /** 记下的全部请求（②「请求对」的断言对象）。 */
  calls: RecordedCall[];
  /** 按 path 片段筛调用。 */
  callsTo: (path: string) => RecordedCall[];
}

/** 空画布的最小合法回体（画布 GET 的默认路由用）。 */
export const EMPTY_CANVAS_BODY = {
  version: 1,
  mode: "workflow",
  nodes: [],
  edges: [],
};

/**
 * 装 fetch 替身（vi.stubGlobal）：
 * - 命中路由 ⇒ 200 ＋ JSON；**headers 必给**——`api/canvasClient.ts` 的 getCanvas 要读
 *   响应头上的版本凭证，缺了它画布会静默落错误态（`App.entries.test.tsx` 实跑抓过此坑）。
 * - ★ **未命中的请求不静默**：回 404 `{code:"MOCK_NO_ROUTE"}` 并照记——测试可断言
 *   「没有意料外的请求」（工程底线 7：禁止静默失败）。
 */
export function installMockBackend(routes: MockRoute[]): MockBackend {
  const calls: RecordedCall[] = [];
  const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.href
          : String((input as { url?: string } | null)?.url ?? input);
    const method = (init?.method ?? "GET").toUpperCase();
    let body: unknown;
    if (typeof init?.body === "string") {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    }
    calls.push({ method, url, body });
    const route = routes.find((r) => r.method === method && url.includes(r.path));
    if (route === undefined) {
      return {
        ok: false,
        status: 404,
        headers: new Headers(),
        json: async () => ({ code: "MOCK_NO_ROUTE", message: url }),
      };
    }
    const data =
      typeof route.respond === "function"
        ? (route.respond as (i?: RequestInit) => unknown)(init)
        : route.respond;
    const status = route.status ?? 200;
    return {
      // ★ `ok` 必须由状态码派生（fetch 口径：200–299 才算 ok）。
      //   起因（2026-10-17）：桩层一度恒回 `ok: true`，于是 `status: 500` 的 mock 被
      //   客户端当成成功——失败路径哨兵会**绿着未验**（F-02 失败档当场抓到）。
      ok: status >= 200 && status < 300,
      status,
      headers: new Headers(),
      json: async () => data,
    };
  });
  vi.stubGlobal("fetch", fetchMock);
  return {
    calls,
    callsTo: (path) => calls.filter((c) => c.url.includes(path)),
  };
}
