/**
 * 哨兵 · M-03 资产面浏览 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：表B M-03「资产面浏览」→ 期望「资产列出」。
 * 路线（从入口走）：首页 → 侧栏「资产」→ 创作资产 → 主体库列表。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 侧栏「资产」项在、资产页渲染、`assets-section-creative` 可点；
 *                点了真导航（hash 路由当场落定 #/assets）
 *   ② 请求对   —— `GET /api/asset-center/entities`（method ＋ url 形状）
 *   ③ 结果可见 —— mock 的实体上屏（名字文本可见）
 *
 * 覆盖面：入口链（首页→资产→创作资产）＋ 列表加载（**有数据**一档）。
 * 不覆盖面：空态／加载失败态／筛选／排序／批量（另立哨兵）；真机可达（真布局）归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1（Testing Trophy 集成层；信封形状照
 *      `assetCenter/assetCenterApi.ts` 与 `AssetEntitySummary`）。
 * 有牙：已演练——⒜ 自查（2026-10-17）：阴性对照 mock 空数据 ⇒「实体上屏」必红
 *   （证据 E 盘《桩层M03-对照-空数据必红.txt》）；⒝ **外部独立审计**（审计班 2026-10-17
 *   判词表＝假绿审计判词表（2026-10-17，不入本仓）：正向 5 发全红／
 *   反向 2 发全绿／无"顺手咬住"）。
 *   ★ 2026-11-02 入口重写后复演：卡片名改 X ⇒ 仅 it1 红；列表 path 尾斜杠 ⇒ it2 红
 *     （并连带 M-06 it3；日志 `p389b-knife-m03-name.log`／`p389b-knife-m03-path.log`）。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { enterCreativeAssets } from "../helpers/assetsNavigation";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

/** 一条实体摘要行（形状照 `AssetEntitySummary` 的七格）。 */
const ENTITY_SUMMARY = {
  id: "ent-0001",
  name: "哨兵测试主体",
  type: "character",
  description: "",
  updatedAt: 1,
  useCount: 0,
};

function boot() {
  // ★ 先落首页再 render：默认落地页是**工作台**（`DEFAULT_SHELL_PAGE_ID = "workspace"`），
  // 而 `useHashRoute` 的初始 state 读**渲染时**的 hash——本哨兵走「首页 → 点入口」那条路。
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    // 列表信封 `{entities:[…]}`；库状态卡形状 `{initialized}`（面板初始化依赖）。
    { method: "GET", path: "/api/asset-center/library-status", respond: { initialized: true } },
    { method: "GET", path: "/api/asset-center/entities", respond: { entities: [ENTITY_SUMMARY] } },
  ]);
  render(<App />);
  return backend;
}

describe("哨兵 M-03 · 资产面浏览", () => {
  it("①③ 首页点「素材库」⇒ 主体库页签在 ＋ 实体上屏", async () => {
    boot();
    enterCreativeAssets();
    await waitFor(() =>
      expect(document.body.textContent ?? "").toContain("哨兵测试主体"),
    );
  });

  it("② 列表请求形状：GET /api/asset-center/entities（逐字 pathname）", async () => {
    const backend = boot();
    enterCreativeAssets();
    // ★ 断言升级（审计班 M-P2 裁定 2026-10-17）：**逐字 pathname 相等**——不依赖
    //   helper 的 `url.includes` 片段匹配（那会让"路径后缀漂移"漏过；helper 的
    //   片段口径保留、自陈在案，此处只收紧本条的**关键断言**）。
    const listPath = (call: { url: string }): string =>
      new URL(call.url, "http://sentinel.local").pathname;
    // 桩层经 `/canvas-api` 代理前缀（`resolveGatewayBaseUrl()` 的同源代理形态）⇒
    // 按**结尾相等**锚定资源路径——足够防"后缀漂移"（`/entities-export` 不以此结尾），
    // 又不把前缀形态钉死（前缀随环境：代理／直连）。
    const isListCall = (call: { url: string }): boolean =>
      listPath(call).endsWith("/api/asset-center/entities");
    await waitFor(() =>
      expect(backend.calls.filter((call) => isListCall(call)).length).toBeGreaterThan(0),
    );
    const call = backend.calls.find((candidate) => isListCall(candidate));
    expect(call?.method).toBe("GET");
  });
});
