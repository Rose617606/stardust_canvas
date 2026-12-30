// [假绿降级 2026-10-18] 本文件为单元/桩层测试，断言 DOM 行序/存在性，不证明端到端。
// 端到端真环境覆盖见：e2e/controls/assets-entity-edit.spec.ts:1064（e1 已复核）。
// 具体条目：W-022（列表行点击 → 编辑对话框填充）→ assets-entity-edit.spec.ts:1064（真列表行点击→GET 详情→真库→编辑框填充）；
//   ★ 台账指本文件 :112-123，那实为「视图切换」用例（只断行序）；本文件从未点行。
/**
 * 哨兵 · M-06 排序／网格·列表切换 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：任务链台账（表B）M-06。路线（从入口走）：首页 → 侧栏「资产」→ 创作资产 →
 * 工具栏两控件（排序菜单／视图两钮）。
 *
 * ★ 判据钉的是**直通怪癖**（`assetCenter/entityLibrary.ts` 的 `sortEntities` 头注
 *   点名"容易抄错"）：`updated_at` 档**不排序**——直接照服务端次序（`[...rows]`）；
 *   只有 `use_count` 档本地重排（useCount 降序、平手按 updatedAt 降序）。
 * ★ 夹具按此设计：mock 的服务端次序与 use_count 次序**互为不同**（且含一对平手
 *   Charlie/Delta）⇒ 排序若直通（或没切档），次序断言必红——**阳性对照长在夹具里**。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 排序 trigger（Enter 展开菜单）＋视图两钮在 DOM 上
 *   ② 请求对   —— **两个切换都不许发新请求**（sort 不进查询串、视图是本地态；
 *                 `EntityLibraryPanel.tsx` 的拉取注释钉的就是"listOpts 只有 type/q"）
 *                 ⇒ 相对量：切换前后 `GET .../entities` 计数不变（且先证有拉过）
 *   ③ 结果可见 —— 默认档＝服务端次序原样；切「使用次数」⇒ 次序变、trigger 文案翻；
 *                 切回「最近更新」⇒ 回原序；视图切换 ⇒ 网格↔列表两容器互斥上屏
 *
 * 覆盖面：两控件切换链（**有数据**档）。
 * 不覆盖面：空态／加载失败态／筛选／批量（另立哨兵）；视图档的**本地记忆**
 *   （storage 键 `assetCenter.viewMode` 存在——本哨兵不断言它）；真机可达归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`entityLibrary.ts` sortEntities 头注。
 * 有牙：已演练——两刀＋一反证，各自独立成立：
 *   刀A（断"切排序"）⇒ it1🔴/it3🔴、**it2🟢**；刀B（断"切视图"）⇒ it2🔴/it3🔴、**it1🟢**
 *   （it1↔it2 互不牵连＝两控件判据各自独立）；
 *   刀C（计数期望改 `before+1`）⇒ it3🔴（"expected 1 to be 2"——计数比较实咬；实际值
 *   before=1／切换后=1 同刻入档）。
 *   ★ 如实记：两刀下 it3 都死在**上游 waitFor**、走不到计数断言——计数格的"造真重取"
 *   阳性对照需动 src（冻结）＝**挂账**（刀C 只证"比较会红"，不证"真重取会被抓"）。
 *   证据＝E 盘《桩层M06-对照-刀A断切排序.txt》《刀B断切视图.txt》《刀C计数断言反证.txt》。
 *   ★ 2026-11-02 入口重写后复演：`onSortChange` no-op ⇒ it1＋it3 红；`onViewModeChange` no-op
 *     ⇒ it2＋it3 红；view 切换触发 `reload()` ⇒ 仅 it3 红（补上"真重取"这条阳性对照；
 *     日志 `p389b-knife-m06-sort.log`／`-view.log`／`-reload.log`）。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "@/App";
import { byAnchor } from "../helpers/anchors";
import { enterCreativeAssets } from "../helpers/assetsNavigation";
import { EMPTY_CANVAS_BODY, installMockBackend } from "../helpers/stubEnv";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

/** 服务端次序（mock 数组序＝上屏原样，updated_at 档不排序）。 */
const SERVER_ORDER = ["e-charlie", "e-alpha", "e-bravo", "e-delta"];
/** use_count 档本地重排后的次序：Alpha(9) → Delta(5,u400)/Charlie(5,u200) 平手按 u 降 → Bravo(1)。 */
const USE_COUNT_ORDER = ["e-alpha", "e-delta", "e-charlie", "e-bravo"];

const ENTITIES = [
  { id: "e-charlie", name: "Charlie 主体", type: "character", description: "", updatedAt: 200, useCount: 5 },
  { id: "e-alpha", name: "Alpha 主体", type: "character", description: "", updatedAt: 100, useCount: 9 },
  { id: "e-bravo", name: "Bravo 主体", type: "character", description: "", updatedAt: 300, useCount: 1 },
  { id: "e-delta", name: "Delta 主体", type: "character", description: "", updatedAt: 400, useCount: 5 },
];

function boot() {
  // ★ 先落 hash 再 render（`useHashRoute` 初始 state 读渲染时的 hash；同 M-03 的坑注）。
  window.location.hash = "#/home";
  const backend = installMockBackend([
    { method: "GET", path: "/api/canvas", respond: EMPTY_CANVAS_BODY },
    { method: "GET", path: "/api/asset-center/library-status", respond: { initialized: true } },
    { method: "GET", path: "/api/asset-center/entities", respond: { entities: ENTITIES } },
  ]);
  render(<App />);
  return backend;
}

/** 首页 → 素材库 → 等 4 张卡上屏（进链最深的公共前置）。 */
async function enterLibrary(): Promise<void> {
  enterCreativeAssets();
  await waitFor(() =>
    expect(document.querySelectorAll('[data-action-ui-id="asset-center-entity-card"]').length).toBe(4),
  );
}

/** 容器内元素的 DOM 次序（读 `data-entity-id` 序列——不做文本解析）。 */
function domOrder(anchor: string): string[] {
  return Array.from(document.querySelectorAll(`[data-action-ui-id="${anchor}"]`)).map(
    (el) => el.getAttribute("data-entity-id") ?? "",
  );
}

/** 展开排序菜单（Enter 触发＝同 T-02 口径）。 */
async function openSortMenu(): Promise<void> {
  fireEvent.keyDown(byAnchor("asset-center-sort"), { key: "Enter" });
  await waitFor(() =>
    expect(document.querySelector('[data-action-ui-id="asset-center-sort-use_count"]')).not.toBeNull(),
  );
}

describe("哨兵 M-06 · 排序／视图切换", () => {
  it("③ 默认＝服务端次序原样；切「使用次数」⇒ 本地重排；切回 ⇒ 回原序", async () => {
    boot();
    await enterLibrary();
    // updated_at 档＝直通（不排序）——直通怪癖，是"容易抄错"的那一格。
    expect(domOrder("asset-center-entity-card")).toEqual(SERVER_ORDER);

    await openSortMenu();
    fireEvent.click(byAnchor("asset-center-sort-use_count"));
    await waitFor(() => expect(domOrder("asset-center-entity-card")).toEqual(USE_COUNT_ORDER));
    expect(byAnchor("asset-center-sort").textContent ?? "").toContain("使用次数");

    await openSortMenu();
    fireEvent.click(byAnchor("asset-center-sort-updated_at"));
    await waitFor(() => expect(domOrder("asset-center-entity-card")).toEqual(SERVER_ORDER));
    expect(byAnchor("asset-center-sort").textContent ?? "").toContain("最近更新");
  });

  it("③ 视图切换 ⇒ 网格↔列表互斥上屏（列表行序同当前排序）", async () => {
    boot();
    await enterLibrary();
    expect(document.querySelector('[data-action-ui-id="asset-center-grid"]')).not.toBeNull();
    expect(document.querySelector('[data-action-ui-id="asset-center-list"]')).toBeNull();

    fireEvent.click(byAnchor("asset-center-toolbar-view-list"));
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="asset-center-list"]')).not.toBeNull(),
    );
    expect(document.querySelector('[data-action-ui-id="asset-center-grid"]')).toBeNull();
    expect(domOrder("asset-center-entity-list-row")).toEqual(SERVER_ORDER);

    fireEvent.click(byAnchor("asset-center-toolbar-view-grid"));
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="asset-center-grid"]')).not.toBeNull(),
    );
    expect(document.querySelector('[data-action-ui-id="asset-center-list"]')).toBeNull();
  });

  it("② 两个切换都不发新请求（先证有拉过：计数 ≥1 且切换后不变）", async () => {
    const backend = boot();
    await enterLibrary();
    const isListCall = (call: { url: string }): boolean =>
      new URL(call.url, "http://sentinel.local").pathname.endsWith("/api/asset-center/entities");
    const before = backend.calls.filter(isListCall).length;
    expect(before).toBeGreaterThan(0); // 防"压根没拉过 ⇒ 计数不动"的假绿

    await openSortMenu();
    fireEvent.click(byAnchor("asset-center-sort-use_count"));
    await waitFor(() => expect(domOrder("asset-center-entity-card")).toEqual(USE_COUNT_ORDER));
    fireEvent.click(byAnchor("asset-center-toolbar-view-list"));
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="asset-center-list"]')).not.toBeNull(),
    );
    fireEvent.click(byAnchor("asset-center-toolbar-view-grid"));
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="asset-center-grid"]')).not.toBeNull(),
    );

    expect(backend.calls.filter(isListCall).length).toBe(before);
  });
});
