import "@testing-library/jest-dom/vitest";

// jsdom 缺 ResizeObserver（@xyflow/react 的节点测量依赖它）。
// 这是测试环境垫片，不是被测对象的替身——被测的注册表/落盘/接线照走真代码。
class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
}

// ★ 甲（链 1b，2026-10-17）第二块垫片：**jsdom 自带的那一个 WebSocket 会真去连 TCP**
// （vitest 的 jsdom 环境用的是 undici 那实现）。而 `CanvasView` 一挂载就连 `/ws`
// （页面该有的行为，见 `src/canvas/CanvasView.tsx` 那条 effect）⇒ 每条渲染画布的用例
// 都在真拨号。**拨号目标＝`ws://localhost:3000/ws`**（jsdom 的页面 origin ＋ `/ws`——
// `resolveCanvasSocketUrl` 在相对基址那一格用的是**页面自己的 host**，不是
// `DEFAULT_GATEWAY_URL`；★ 2026-10-17 独立复核实读订正，原注释写 ~~127.0.0.1:8001~~ 是错的）。
//
// **两条读数并列照实记**（★ 独立复核要的口径；两条都真，别只信一条）：
// - **写岗实测**（2026-10-17 00:33，未加垫片；P-145 后现行口径 `--dir src/canvas/`）：`npx vitest run --dir src/canvas/` ⇒ **283 例全过**，
//   但多出 **36 条非受控错误**（`undici/lib/web/websocket/util.js fireEvent` →
//   `Serialized Error: { code: 'ERR_INVALID_ARG_TYPE' }`，逐条归到具体用例头上）；
// - **独立复核实测**（同日 01:3x，未加垫片、连跑两遍）：`25 files / 300 tests 全过`、
//   输出里 **0 条** error／unhandled 行（"36 条"复现不出）。
// ⇒ **两读并存**（差异未归因：例数 283→300 是他线增量，错误条数之差可能是环境/时序）。
// ★ **垫片保留的依据不靠那两条读数，靠第三条**：复核 用 `Proxy` 包住 `globalThis.WebSocket`
//   **只记不拦**、跑 `src/canvas/` ⇒ 实测 **39 次 `new WebSocket(...)`** ⇒ **"单测在真拨号"
//   这个前提成立**（垫片不是白加的）。
// 测试"过"而输出里躺非受控错误——那是假绿的一种（判据见纪律 #26：总数只证明跑过的那些格）。
//
// 与上面 ResizeObserver 同一条理由：**这是测试环境垫片，不是被测对象的替身**。
// 垫片只负责"别让单测去连真网关"——它**不触发任何事件**（`onopen`/`onmessage`/
// `onclose` 一个都不会响），于是被测的 `CanvasSocket` 在单测里停在"没连上"那一态，
// 与一条真实世界里连不上的连接同形。WS 客户端自己的行为照走真代码，它的用例在
// `src/canvas/canvasSocket.test.ts`（那里**显式注入**假实现，不走这个垫片）。
class WebSocketStub {
  readonly url: string;
  readyState = 0; // CONNECTING —— 像一条"拨出去还没回来"的连接
  constructor(url: string | URL) {
    this.url = String(url);
  }
  close(): void {}
  send(): void {}
  addEventListener(): void {}
  removeEventListener(): void {}
}
globalThis.WebSocket = WebSocketStub as unknown as typeof WebSocket;
