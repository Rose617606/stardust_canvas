/**
 * 哨兵 · 写者栅栏身份头：**环境值 → 请求头 → 请求**三段全断（2026-10-17 e1 派单 ①）。
 *
 * 台账：《拼接面清单》第 ① 条——`App.tsx` 读 `VITE_CANVAS_WORKSPACE_INSTANCE` /
 * `VITE_CANVAS_WORKSPACE_GENERATION` → `CanvasClient` → 保存请求头；此前**零断言**。
 *
 * 三段（缺一段都不算）：
 *   ① 环境变量给了值 ⇒ **App 构造客户端时原样带上**（值逐字）；
 *   ② 值变成了请求头 ⇒ **头名与头值逐字对**（保存那一发，`saveCanvas`）；
 *   ③ 没给环境变量 ⇒ **头不带**（不是带空串）——最容易漏、最难察觉的一格。
 *
 * ★ 落点选择（e1 占用提醒的答复）：**全程 mock 环境值／mock 模块捕获构造参数**，
 *   **零处改 `App.tsx`**——不碰开发·链1a 的共享件。
 * ★ 判据要有牙：改坏任一段（env 不读／头名拼错／无值也发空串）都会红——
 *   见每段测试名与断言注释。
 * 覆盖面：App 的环境值读取＋CanvasClient 的头构造＋"无值不发"三分支（含空串变形档）。
 * 不覆盖面：后端栅栏的判定（428/409）——那是后端测；真实环境变量的注入（真机层另议）。
 *
 * 有牙：已演练——**两刀单跑（测试侧，不碰生产文件）**：
 *   刀1（① 期望值加 `-wrong`）⇒ **①🔴／②③🟢**，逐字 `expected 'ws-instance-灯塔-7c3a' to be
 *   'ws-instance-灯塔-7c3a-wrong'`（**弱刀·期望值**：段① 读的是真构造参数）；
 *   刀2（② 两根头名互换）⇒ **②🔴／①③🟢**，逐字 `expected 'ws-gen-鹤-91f2' to be
 *   'ws-instance-灯塔-7c3a'`（**弱刀·期望值**：段② 读的是真请求头）。
 *   ★ **变形数据档**（3a′）：显式空串 ⇒ 头仍不发——若实现把 `if (value)` 写成无条件赋值，
 *   这一格必红。收刀复绿 3/3。证据＝E 盘《桩层-身份头-只刀1.txt》《…只刀2.txt》
 *   《桩层-身份头-加变形数据-绿.txt》。
 *   ★ **强刀（e1 2026-10-17 授权，走变异程序：mutate_guard 副本还写＋sha 校验＋单刀单跑）**：
 *     刀3（`App.tsx` 两个环境值读取**恒 undefined**）⇒ **①🔴／②③🟢**，`expected undefined to be
 *     'ws-instance-灯塔-7c3a'`。★ ② 不红是**分段隔离的结果**（② 是客户端级、直接传值，不经
 *     App）；★ **③ 在刀3 下变绿＝假绿**（"无值不发"恒真）——**e1 预告的那一格实测成立**：
 *     ③ 的成立**被 ①② 的"有值"夹着**，读它时必须连 ①② 一起看。
 *     刀4（生产 `canvasClient.ts` 两根头**名互换**）⇒ **②🔴／①③🟢**，`expected 'ws-gen-鹤-91f2'
 *     to be 'ws-instance-灯塔-7c3a'`。
 *     恢复后 `git status` CLEAN、sha256 与变异前逐字相同；证据《桩层-身份头-强刀3/4.txt》。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

/** 变形值（不是顺手数字/单词）：若实现写死成常量或空串，断言会当场红。 */
const INSTANCE_VALUE = "ws-instance-灯塔-7c3a";
const GENERATION_VALUE = "ws-gen-鹤-91f2";

interface CapturedOptions {
  workspaceInstance?: string;
  workspaceGeneration?: string;
}

beforeEach(() => {
  vi.resetModules();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.doUnmock("@/api/canvasClient");
  vi.resetModules();
});

/** 动态 import App（模块级 `import.meta.env` 读取只发生在 import 时）。 */
async function importAppWithCapturingClient(): Promise<{
  App: (typeof import("@/App"))["default"];
  captured: () => CapturedOptions | null;
}> {
  let captured: CapturedOptions | null = null;
  vi.doMock("@/api/canvasClient", async (importOriginal) => {
    const actual = (await importOriginal()) as typeof import("@/api/canvasClient");
    class CapturingCanvasClient extends actual.CanvasClient {
      constructor(options: actual.CanvasClientOptions) {
        super(options);
        captured = {
          workspaceInstance: options.workspaceInstance,
          workspaceGeneration: options.workspaceGeneration,
        };
      }
    }
    return { ...actual, CanvasClient: CapturingCanvasClient };
  });
  const appModule = await import("@/App");
  return { App: appModule.default, captured: () => captured };
}

// 超时 20s：App 是动态 import（`vi.resetModules` 后每次重载模块图），单测默认 5s 不够。
describe("哨兵 · 写者栅栏身份头（三段）", { timeout: 20_000 }, () => {
  it("① 环境值 ⇒ App 构造客户端时原样带上（值逐字）", async () => {
    vi.stubEnv("VITE_CANVAS_WORKSPACE_INSTANCE", INSTANCE_VALUE);
    vi.stubEnv("VITE_CANVAS_WORKSPACE_GENERATION", GENERATION_VALUE);
    installMockBackend([{ method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY }]);

    const { App, captured } = await importAppWithCapturingClient();
    render(<App />);

    await waitFor(() => expect(captured()).not.toBeNull());
    // 改坏：env 名拼错／读取被短路 ⇒ 这两条红。
    expect(captured()?.workspaceInstance).toBe(INSTANCE_VALUE);
    expect(captured()?.workspaceGeneration).toBe(GENERATION_VALUE);
  });

  it("② 值 ⇒ 请求头：头名与头值逐字对（保存那一发）", async () => {
    const { CanvasClient } = await import("@/api/canvasClient");
    const { WORKSPACE_INSTANCE_HEADER, WORKSPACE_GENERATION_HEADER } = await import(
      "@/canvas/constants"
    );
    const requestInits: RequestInit[] = [];
    const fetchImpl = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      requestInits.push(init ?? {});
      return {
        ok: true,
        status: 201,
        headers: new Headers(),
        json: async () => ({ ok: true, revision: 1 }),
      } as unknown as Response;
    });
    const client = new CanvasClient({
      baseUrl: "http://gateway.test",
      fetchImpl,
      workspaceInstance: INSTANCE_VALUE,
      workspaceGeneration: GENERATION_VALUE,
    });
    await client.saveCanvas({ version: 1, mode: "workflow", nodes: [], edges: [] });

    const headers = requestInits[0]?.headers as Record<string, string>;
    // 改坏：头名改动／值被 trim 或改写／只在 GET 发而不在 POST 发 ⇒ 这两条红。
    expect(headers[WORKSPACE_INSTANCE_HEADER]).toBe(INSTANCE_VALUE);
    expect(headers[WORKSPACE_GENERATION_HEADER]).toBe(GENERATION_VALUE);
  });

  it("③ 无环境值 ⇒ 头不带（不是空串）＋ App 构造参数为 undefined", async () => {
    // 3a：客户端层——不给值 ⇒ 两个头**不存在**（空串也算违反）。
    const { CanvasClient } = await import("@/api/canvasClient");
    const { WORKSPACE_INSTANCE_HEADER, WORKSPACE_GENERATION_HEADER } = await import(
      "@/canvas/constants"
    );
    const requestInits: RequestInit[] = [];
    const fetchImpl = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      requestInits.push(init ?? {});
      return {
        ok: true,
        status: 201,
        headers: new Headers(),
        json: async () => ({ ok: true, revision: 1 }),
      } as unknown as Response;
    });
    const client = new CanvasClient({ baseUrl: "http://gateway.test", fetchImpl });
    await client.saveCanvas({ version: 1, mode: "workflow", nodes: [], edges: [] });
    const headers = requestInits[0]?.headers as Record<string, string>;
    // 改坏：把 `if (value)` 写成无条件赋值 ⇒ 这里会拿到 ""／undefined，第一条红。
    expect(headers).not.toHaveProperty(WORKSPACE_INSTANCE_HEADER);
    expect(headers).not.toHaveProperty(WORKSPACE_GENERATION_HEADER);

    // 3a′ **变形数据**：显式给**空串**（≠ 缺省）⇒ 仍然**不发**这两个头。
    //   （App 读 env 用 `|| undefined`，空串会变 undefined；客户端这一层也必须自己挡。）
    const emptyStringClient = new CanvasClient({
      baseUrl: "http://gateway.test",
      fetchImpl,
      workspaceInstance: "",
      workspaceGeneration: "",
    });
    await emptyStringClient.saveCanvas({ version: 1, mode: "workflow", nodes: [], edges: [] });
    const emptyStringHeaders = requestInits[1]?.headers as Record<string, string>;
    expect(emptyStringHeaders).not.toHaveProperty(WORKSPACE_INSTANCE_HEADER);
    expect(emptyStringHeaders).not.toHaveProperty(WORKSPACE_GENERATION_HEADER);

    // 3b：App 层——没给环境变量 ⇒ 构造客户端时两格都是 undefined（不是空串）。
    installMockBackend([{ method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY }]);
    const { App, captured } = await importAppWithCapturingClient();
    render(<App />);
    await waitFor(() => expect(captured()).not.toBeNull());
    expect(captured()?.workspaceInstance).toBeUndefined();
    expect(captured()?.workspaceGeneration).toBeUndefined();
  });
});
