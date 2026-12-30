// [假绿降级 2026-10-18] 本文件为单元/桩层测试，断言顶栏节点存在性，不证明端到端。
// 端到端真环境覆盖见：e2e/controls/global-search.spec.ts:588（工作台真点击→对话框开→输入聚焦→默认组真 GET；e1 已复核）。
// 具体条目：W-235（顶栏搜索钮只断存在）→ global-search.spec.ts:588；
//   ★ 首页/项目页是 P-25 产品红（global-search.spec.ts:648/:674），不是同一覆盖，不得混算。
/** 顶栏**挂载**的钉子（B7 立，2026-10-13 包10 枪1 翻面；枪3、枪4 各再收）。
 *
 * ## Why 有这一颗
 * B6 复核 k1 实证「摘掉顶栏挂载 ⇒ 全量 771 全绿零红」——入口件自己的用例全绿、
 * 而 App 里那一行挂载**零覆盖**（摘掉没人喊）。所以本件渲染**真 App**、钉挂载本身。
 *
 * ## 2026-10-13 翻面（包10 枪1）
 * 原钉子钉的是"**十六颗入口钮都挂上了**"（主体库＝A4／生成观测＋模型目录＝B6／
 * 工作流库＝B7／运行台＝B8／技能＝B9／文本版本＋记忆＝B10／导入导出＝链B·B11／
 * 引用与依赖＋项目资产＝链A·A10／音色＝链B·B12／杂项＝链A·A12／资产面＝链B·B13／
 * 媒体编辑＝链B·B14／项目库＝链A·A14）。
 *
 * **枪1 撤掉了其中 15 颗**，依据＝Ant 规范「实用工具」那节末句「**不要将页面内的操作
 * 放到实用工具中**」（Ant Design 规范研究·导航篇；
 * 定案见 《应用外壳-多页结构方案》 §九）。
 * ⇒ **钉子翻面**：从那 15 颗"必须在顶栏"，翻成"**不许再回到顶栏**"。
 *
 * ## 翻面之后，"功能没丢"由谁钉（枪1 那 15 颗）
 * 那 15 件的**面板**七页里本来就各挂着一份（素材库 4／模型台 2／成片台 2／偏好 2／
 * 项目 2／技能包 1／流程库 2 ＝ 15，与撤掉的 15 一一对应；第 8 页「工作台」是画布本体、
 * 挂 0 个面板），各页自己的用例
 * （`shell/pages/*Page.test.tsx`）钉的就是那些面板。**本件只管顶栏这一处**——
 * 两边合起来才是"入口撤了、功能还在"的完整凭据。
 *
 * ## 2026-10-13 再收一颗（包10 枪3）
 * 第 16 颗（文本版本，`text-version-entry`）同样撤出——它本就是**临时入口**（造它时
 * 编辑器挂点尚在禁碰清单里）。枪3 把版本面接进**全屏文本编辑器工具条**
 * （`editor/TextFullscreen.tsx`），
 * 于是它也进 `RETIRED_ENTRY_IDS`。**"功能没丢"的新凭据换了地方**：
 * `nodes/TextNode.editor.test.tsx`（双击 → 工具条两件钮在）＋
 * `editor/TextFullscreen.versionToolbar.test.tsx`（两件钮接线行为）。
 *
 * ## 2026-10-13 最后两颗（包10 枪4）
 * 枪1 之后顶栏还剩的两颗**临时**入口一并收走，**都进了画布**——落点是画布**底部中央**
 * 的**画布小工具浮钮**（`canvas/CanvasToolDock.tsx`：一颗浮钮 → 点开向上弹清单 →
 * 「管理标签」＋「重载画布」）：
 * - **标签管理器**（`canvas.tag-manager-trigger`，原 `<CanvasTagManager/>`）⇒ 进
 *   `RETIRED_ENTRY_IDS`（它属"页面内的操作"那一类，`:170` 同一条理）。
 * - **「重新加载」**（它当年**没有埋点**——见下面"边界 2"）⇒ 归位时**改名「重载画布」**
 *   并补上埋点 `canvas.reload-canvas`；**边界 2 那笔账在本枪结清**。
 * **"功能没丢"的新凭据**：`canvas/CanvasToolDock.test.tsx`（浮钮落点 / 清单两项 /
 * 重载派事件 / 标签面板真开 / 挂载即拉的副作用）＋**本文件下面那三格**
 * （浮钮在画布层且不在顶栏／清单两项在且重载项有埋点／点「重载画布」画布真重建）。
 * ⇒ 顶上从六件落到**三钮**：搜索／支持／中英（＋一条分隔线）。
 *
 * 入口钮的挂点名走 `data-action-ui-id`（与件内先例一致，面板才用 `data-testid`）。
 *
 * ## 两条已知边界（复核岗 2026-10-13 实测标出，登记在此免得沉底）
 * 1. **本件只钉 `header` 这一处**：件若被挂到 App 里 header 之外的别处，此件不咬（设计如此）。
 * 2. ~~**「重新加载」钮没有 `data-action-ui-id`**，因此**"顶上还留着什么"那一格钉不到它**
 *    ——"枪1 之后顶上还留着什么"里，只有它零覆盖。~~ **2026-10-13 枪4 结清**：
 *    它已改名「重载画布」、带埋点 `canvas.reload-canvas`、挂在画布浮钮的清单里，
 *    **下面最后一格钉着它**（点它 ⇒ 画布真重建）。"顶栏那一格"不再有零覆盖的件。
 * 3. `RETIRED_ENTRY_IDS` 是**手抄字符串**，不与入口件的 import 锚定：今天 17/17 与实状一致
 *    （前 15 颗复核岗核过；第 16 颗由枪3 交付报告附证；第 17 颗由枪4 交付报告附证）；
 *    但**若将来某个入口件改了 `data-action-ui-id`，本件会拿旧 id 继续绿**。这是它的
 *    结构性弱点，**现状不构成缺陷**。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import App from "./App";
import {
  getWorkspaceCacheTag,
  resetWorkspaceCacheTagForTests,
} from "./api/workspaceTag";

afterEach(() => {
  cleanup();
  // P-131：壳层会写模块级的工作区标记——收尾清掉，别让它漏进下一条用例。
  resetWorkspaceCacheTagForTests();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

class LayoutResizeObserver implements ResizeObserver {
  constructor(private readonly callback: ResizeObserverCallback) {}

  observe(target: Element): void {
    const rect = target.getBoundingClientRect();
    const contentRect = {
      x: rect.x,
      y: rect.y,
      top: rect.top,
      left: rect.left,
      right: rect.right,
      bottom: rect.bottom,
      width: rect.width,
      height: rect.height,
      toJSON: () => ({}),
    };
    this.callback([{ target, contentRect } as unknown as ResizeObserverEntry], this);
  }

  unobserve(): void {}
  disconnect(): void {}
}

class DOMMatrixReadOnlyShim {
  readonly m22 = 1;
}

/** 画布那一跳只发 GET：空画布即可（本测试只关心顶栏挂载与画布浮钮）。
 *  ★ 返回 fetch 替身：枪4 那格要数"画布重读了几次"。
 *  ★ `headers` 是**必须**的（枪4 实跑抓的）：`CanvasClient.getCanvas` 要读响应头上的
 *  画布版本凭证（`api/canvasClient.ts:132` 的 `response.headers.get(...)`）——早先这个
 *  替身没给 `headers`，那一跳当场抛 `undefined.get`，画布**一直**落在错误态（顶栏那几格
 *  不看画布，所以没人发现）。补上它才是这份替身本来要的"空画布即可"。 */
function installLayoutShim(): ReturnType<typeof vi.fn> {
  vi.stubGlobal("ResizeObserver", LayoutResizeObserver);
  vi.stubGlobal("DOMMatrixReadOnly", DOMMatrixReadOnlyShim);
  const fetchMock = vi.fn(async () => ({
    ok: true,
    status: 200,
    headers: new Headers(),
    json: async () => ({ version: 1, mode: "workflow", nodes: [], edges: [] }),
  }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

/** 包10 枪1 撤出顶栏的 15 颗 ＋ 枪3 撤出的临时入口 1 颗 ＋ 枪4 收进画布浮钮的 1 颗
 * （撤除理由与"功能没丢"的凭据见文件头注）。`text-version-entry` 是包10 枪3（2026-10-13）
 * 撤的：版本面接进了**全屏文本编辑器工具条**（`editor/TextFullscreen.tsx`，
 * 挂点）。`canvas.tag-manager-trigger` 是枪4 撤的：
 * 标签管理器收进了画布底部中央的浮钮（`canvas/CanvasToolDock.tsx`）。
 */
const RETIRED_ENTRY_IDS = [
  "asset-center-entry",
  "generation-ops-entry",
  "model-catalog-entry",
  "comfyui-library-entry",
  "comfyui-run-console-entry",
  "skills-entry",
  "memory-entry",
  "archive-entry",
  "references-entry",
  "project-assets-entry",
  "voice-entry",
  "misc-entry",
  "asset-surface-entry",
  "media-edit-entry",
  "projects-entry",
  // 包10 枪3：版本面板的临时顶栏入口（搬进编辑器工具条后撤）。
  "text-version-entry",
  // 包10 枪4：标签管理器的临时顶栏入口（收进画布浮钮后撤；★ 那个 id 是**顶栏那颗**的，
  // 浮钮里那条**另起了一个名** `canvas.tool-dock-tag-manager`——两个不同的东西不共名）。
  "canvas.tag-manager-trigger",
] as const;

/** 包10 枪3 起，版本两件钮**归编辑器工具条**（不在顶栏）——它们若出现在 header 里，
 *  就是"页面内的操作又跑回顶栏"（Ant 规范 `research-navigation.zh-CN.md:170` 同一条理）。
 *  与 `RETIRED_ENTRY_IDS` 同一套判据、同一个查询面（header）：分开一张表是因为
 *  这两颗**从来没在顶栏里待过**，不是"撤回来"的件。 */
const EDITOR_OWNED_VERSION_IDS = [
  "canvas-text-version-history",
  "canvas-text-version-save",
] as const;

/** 包10 枪4 起**归画布**的两颗（画布小工具浮钮 ＋ 它清单里的两条）——同一个判据、
 *  同一个查询面（header）：它们若出现在顶栏，就是"页面内的操作又跑回顶栏"。 */
const CANVAS_DOCK_OWNED_IDS = [
  "canvas.tool-dock-trigger",
  "canvas.tool-dock-tag-manager",
  "canvas.reload-canvas",
] as const;

const CANVAS_TOOL_DOCK_TRIGGER_SELECTOR = '[data-action-ui-id="canvas.tool-dock-trigger"]';

describe("App 顶栏挂载", () => {
  it("撤掉的入口钮不许再回到顶栏（枪1 的 15 颗 ＋ 枪3 的文本版本 1 颗 ＋ 枪4 的标签管理器 1 颗）", () => {
    installLayoutShim();
    const { container } = render(<App />);
    const header = container.querySelector("header");
    expect(header, "顶栏本身不在，本钉子失去意义").not.toBeNull();
    for (const entryId of RETIRED_ENTRY_IDS) {
      expect(
        header?.querySelector(`[data-action-ui-id="${entryId}"]`),
        `入口 ${entryId} 又回到顶栏了——它属"页面内的操作"，该在它的八页/编辑器/画布里`,
      ).toBeNull();
    }
  });

  it("版本两件钮的家在编辑器工具条，不在顶栏（包10 枪3）", () => {
    installLayoutShim();
    const { container } = render(<App />);
    const header = container.querySelector("header");
    for (const entryId of EDITOR_OWNED_VERSION_IDS) {
      expect(
        header?.querySelector(`[data-action-ui-id="${entryId}"]`),
        `${entryId} 出现在顶栏了——它的家是全屏文本编辑器工具条`,
      ).toBeNull();
    }
  });

  it("画布小工具那三件的家在画布里，不在顶栏（包10 枪4）", () => {
    installLayoutShim();
    const { container } = render(<App />);
    const header = container.querySelector("header");
    for (const entryId of CANVAS_DOCK_OWNED_IDS) {
      expect(
        header?.querySelector(`[data-action-ui-id="${entryId}"]`),
        `${entryId} 出现在顶栏了——它的家是画布底部中央的画布小工具浮钮`,
      ).toBeNull();
    }
  });

  // 题名与列举对齐（复核 2026-10-13 抓过一次：题名「六件」而列举只写了 5 名）：
  // 枪4 之后**三钮全有埋点**，列举与题名一一对得上（当年那颗零覆盖的「重新加载」已归画布）。
  it("枪1/枪2/枪3/枪4 之后顶上的三钮：搜索／支持／中英（全是常驻）", () => {
    installLayoutShim();
    const { container } = render(<App />);
    const header = container.querySelector("header");
    for (const keptId of [
      "global-search.trigger",
      // 包10 枪2 的实用工具两样（2026-10-13，常驻）。
      "topbar.support-trigger",
      "topbar.language-trigger",
    ]) {
      expect(
        header?.querySelector(`[data-action-ui-id="${keptId}"]`),
        `顶上这件不该少：${keptId}`,
      ).not.toBeNull();
    }
  });

  it("顶栏品牌名＝Stardust、主句＝新宣传语；旧名不在（2026-10-28 品牌定稿）", () => {
    installLayoutShim();
    const { container } = render(<App />);
    const header = container.querySelector("header");
    expect(header?.textContent).toContain("Stardust");
    expect(header?.textContent).toContain("AI 视频，告别按秒计费。");
  });
});

describe("App 画布小工具浮钮（包10 枪4）", () => {
  it("浮钮挂在画布里（底中那一颗），且不在顶栏", () => {
    installLayoutShim();
    const { container } = render(<App />);
    expect(
      container.querySelector(CANVAS_TOOL_DOCK_TRIGGER_SELECTOR),
      "画布底的画布工具浮钮不在——枪4 收编的那两颗就没有入口了",
    ).not.toBeNull();
    expect(container.querySelector("header")?.querySelector(CANVAS_TOOL_DOCK_TRIGGER_SELECTOR)).toBeNull();
  });

  it("点开浮钮 ⇒ 清单两项在；「重载画布」带着枪4 补的埋点（此前它零覆盖）", async () => {
    installLayoutShim();
    const { container } = render(<App />);
    fireEvent.keyDown(
      container.querySelector(CANVAS_TOOL_DOCK_TRIGGER_SELECTOR) as HTMLElement,
      { key: "Enter" },
    );
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="canvas.reload-canvas"]')).not.toBeNull(),
    );
    expect(
      document.querySelector('[data-action-ui-id="canvas.tool-dock-tag-manager"]'),
      "清单里的「管理标签」不在",
    ).not.toBeNull();
  });

  it("点「重载画布」⇒ 画布真重建（整棵换掉且再读一次）", async () => {
    const fetchMock = installLayoutShim();
    const { container } = render(<App />);
    const canvasBefore = container.querySelector(".react-flow");
    expect(canvasBefore, "画布本体不在——这一格测不到重建").not.toBeNull();
    const canvasLoadsBefore = countCanvasLoads(fetchMock);

    fireEvent.keyDown(
      container.querySelector(CANVAS_TOOL_DOCK_TRIGGER_SELECTOR) as HTMLElement,
      { key: "Enter" },
    );
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="canvas.reload-canvas"]')).not.toBeNull(),
    );
    fireEvent.click(document.querySelector('[data-action-ui-id="canvas.reload-canvas"]') as HTMLElement);

    // ① 画布**整棵换了**（`<CanvasView key={reloadKey}>` 那颗 key 翻了 —— React 卸载重建）。
    await waitFor(() =>
      expect(
        container.querySelector(".react-flow"),
        "画布没重建：还是原来那个 DOM 节点",
      ).not.toBe(canvasBefore),
    );
    // ② 重建即重读：GET /api/canvas 又发了一发（挂载那个 effect）。
    await waitFor(() =>
      expect(
        countCanvasLoads(fetchMock),
        "重建后没有再读画布（挂载即读那一跳没跑）",
      ).toBeGreaterThan(canvasLoadsBefore),
    );
  });
});

/** 数"画布被读了几次"——只认**恰好落在 `/api/canvas` 上**的那些 GET：
 *  同前缀的 `…/api/canvas/tag-registry`（名册）与 `/api/assets`（资产表）都不算。
 *  ★ 资产表那一条会**顺带**发一发 `/api/canvas`（`AssetIndexClient.getCanvasAssetIds`，
 *  见 `tags/assetIndex.ts:233-239`）⇒ 这个计数是"≥ 画布读"的口径，够判"重建即重读"；
 *  精确到"就是那一发"由真机的网络记录作证（交付报告真机栏）。 */
function countCanvasLoads(fetchMock: ReturnType<typeof vi.fn>): number {
  return fetchMock.mock.calls.filter((call) => {
    const input = call[0];
    const url = typeof input === "string" ? input : String((input as { url?: string })?.url ?? "");
    return url.endsWith("/api/canvas");
  }).length;
}

describe("App 工作区身份（P-131）", () => {
  it("壳层取当前工作区目录：媒体 URL 的缓存标记在非画布页也已就位", async () => {
    const fetchMock = installLayoutShim();
    // 「直接落在非画布页」的那条入口：壳层这一发把 `GET /api/workspace` 的 dir 写进标记，
    // 音色面板的试听 URL（同一个 `/files/` 口）才有正确的缓存键。
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const body = String(input).includes("/api/workspace")
        ? { dir: "D:\\ws\\第一格" }
        : { version: 1, mode: "workflow", nodes: [], edges: [] };
      return { ok: true, status: 200, headers: new Headers(), json: async () => body };
    });

    render(<App />);

    await waitFor(() => expect(getWorkspaceCacheTag()).toBe("D:\\ws\\第一格"));
  });
});
