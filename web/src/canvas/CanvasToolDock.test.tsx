/** 画布底部工具栏（2026-10-13 包10 枪4 立；**2026-10-27 改成常驻横条**）——入口 ＋ 七钮 ＋ 尾端工具的接线钉子。
 *
 * ## 本件钉什么
 * 1. **底栏在画布底部中央**（落点＝设计 §9.6 第 6 行逐字：`absolute bottom-3
 *    left-1/2 -translate-x-1/2`）——埋点名与无障碍名一起钉；
 * 2. **七颗创建钮按用户逐字顺序**（文本→表格→图片→视频→音频→3D 导演台→ComfyUI 工作流）；
 *    **3D disabled＋tooltip「未开放」**（不许假装能点）；文本/表格在视口中心交给
 *    CanvasView 的创建回调；图片/视频/音频/ComfyUI 打开菜单对应屏；
 *    **模式组三态**（选择 V／框选 B／小手 H，默认选择，`aria-pressed` 可见）；
 * 3. **尾端「画布工具」⇒ 工具清单向上弹、**三条**在**（标签管理／LUT 库／重载画布）；
 * 4. **「重载画布」派 `CANVAS_RELOAD_EVENT_NAME`**（画布重建那一跳；`App` 收听，
 *    `App.entries.test.tsx` 那头另有"真重建"的钉子）＋清单收起；
 * 5. **「标签管理」⇒ 面板真开**（`canvas.tag-manager` 上屏、关得掉）；面板挂在
 *    **画布层**（锚点里）而不是 body 口袋里；**朝上开＝面板自己的 `placement="above"`**
 *    （收尾枪收编了枪4 那三条任意变体覆盖——方向两档的逐字断言在
 *    `tags/TagManagerPanel.test.tsx`，这里钉"本件确实传了 `above`"）；
 * 6. **挂载即拉**（接管原 `CanvasTagManager` 那三件，该件已删——2026-10-13 包10
 *    收尾枪（写岗）；节点上的标签胶囊**不开面板也要看得见**，见件头 ②）：名册灌进共享快照、
 *    资产表加载、默认资产客户端就位。
 *
 * ## 两处不在这里（登记，别当漏测）
 * - **版式/方向的真证据在真机**：jsdom 不做布局，"底栏/菜单/面板到底开在哪儿、有没有出屏"
 *   只能由真浏览器读数作证（2026-10-27 的 21 张截图与 28 条真机断言）。
 *   这里钉的是**结构契约**（落点类、菜单在触发钮上方由 `side="top"` 声明），不是像素。
 * - **弹出方向 `side="top"` 不在这里断言**：Radix 的 `data-side` 由 floating-ui 按
 *   真实几何算，jsdom 里全 0 的矩形算不出可信值——真机上以底栏与菜单的矩形关系为证。
 *
 * ## 夹具纪律（照 `tags/TagManagerPanel.test.tsx`）
 * 替的是**网关**（组件之外的外部系统），不是组件：`CanvasToolDock` / `TagManagerPanel`
 * 跑真身，假 client 只录请求、发手写应答。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider } from "@xyflow/react";
import { CanvasToolDock, type CanvasToolDockProps } from "./CanvasToolDock";
import {
  CANVAS_RELOAD_CANVAS_ACTION_ID,
  CANVAS_TAG_PALETTE_ACTION_ID,
  CANVAS_TOOLBAR_ADD_AUDIO_ACTION_ID,
  CANVAS_TOOLBAR_ADD_DIRECTOR_3D_ACTION_ID,
  CANVAS_TOOLBAR_ADD_DIRECTOR_3D_UNAVAILABLE,
  CANVAS_TOOLBAR_ADD_IMAGE_ACTION_ID,
  CANVAS_TOOLBAR_ADD_TABLE_ACTION_ID,
  CANVAS_TOOLBAR_ADD_TEXT_ACTION_ID,
  CANVAS_TOOLBAR_ADD_VIDEO_ACTION_ID,
  CANVAS_TOOLBAR_ADD_WORKFLOW_ACTION_ID,
  CANVAS_TOOLBAR_CANVAS_NOT_READY,
  CANVAS_TOOLBAR_MODE_BOX_ACTION_ID,
  CANVAS_TOOLBAR_MODE_BOX_LABEL,
  CANVAS_TOOLBAR_MODE_HAND_ACTION_ID,
  CANVAS_TOOLBAR_MODE_HAND_LABEL,
  CANVAS_TOOLBAR_MODE_SELECT_ACTION_ID,
  CANVAS_TOOLBAR_MODE_SELECT_LABEL,
  CANVAS_TOOL_DOCK_LUT_LIBRARY_ACTION_ID,
  CANVAS_TOOL_DOCK_MENU_ACTION_ID,
  CANVAS_TOOL_DOCK_TAG_FILTER_ACTION_ID,
  CANVAS_TOOL_DOCK_TAG_FILTER_LABEL,
  CANVAS_TOOL_DOCK_TAG_MANAGER_ACTION_ID,
  CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID,
  CANVAS_TOOL_DOCK_WATERMARK_ACTION_ID,
  TAG_MANAGER_PANEL_ACTION_ID,
} from "./canvasToolDockConstants";
import { CANVAS_RELOAD_EVENT_NAME } from "../comfyui/comfyuiLibraryConstants";
import { LUT_ENTRY_LABEL } from "../luts/LutLibraryEntry";
import { WATERMARK_CHIP_LABEL } from "./watermarkConstants";
import { TAG_STRINGS } from "../tags/tagStrings";
import { CANVAS_TAG_REGISTRY_VERSION, type CanvasTag, type CanvasTagRegistry } from "../tags/tagRegistry";
import type {
  CanvasTagDeletion,
  CanvasTagImpact,
  CanvasTagMutation,
  CanvasTagsClientLike,
} from "../tags/canvasTagsClient";
import {
  createAssetIndexStore,
  getAssetIndexStore,
  getDefaultAssetIndexClient,
  resetDefaultAssetIndexClient,
  setAssetIndexStore,
  type AssetIndexClientLike,
  type AssetIndexEntry,
} from "../tags/assetIndex";
import { resetTagRegistrySnapshot, useTagRegistrySnapshot } from "../tags/tagRegistryStore";

const TRIGGER_SELECTOR = `[data-action-ui-id="${CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID}"]`;
const MENU_SELECTOR = `[data-action-ui-id="${CANVAS_TOOL_DOCK_MENU_ACTION_ID}"]`;
const TAG_ITEM_SELECTOR = `[data-action-ui-id="${CANVAS_TOOL_DOCK_TAG_MANAGER_ACTION_ID}"]`;
const LUT_ITEM_SELECTOR = `[data-action-ui-id="${CANVAS_TOOL_DOCK_LUT_LIBRARY_ACTION_ID}"]`;
const WATERMARK_ITEM_SELECTOR = `[data-action-ui-id="${CANVAS_TOOL_DOCK_WATERMARK_ACTION_ID}"]`;
const RELOAD_ITEM_SELECTOR = `[data-action-ui-id="${CANVAS_RELOAD_CANVAS_ACTION_ID}"]`;
const PANEL_SELECTOR = `[data-action-ui-id="${TAG_MANAGER_PANEL_ACTION_ID}"]`;
const LUT_PANEL_SELECTOR = '[data-testid="lut-library-panel"]';
const LUT_CLOSE_SELECTOR = '[data-testid="lut-library-close"]';
const WATERMARK_PANEL_SELECTOR = '[data-testid="watermark-panel"]';
const WATERMARK_CLOSE_SELECTOR = '[data-testid="watermark-close"]';
const TAG_FILTER_SELECTOR = `[data-action-ui-id="${CANVAS_TOOL_DOCK_TAG_FILTER_ACTION_ID}"]`;
const PALETTE_SELECTOR = `[data-action-ui-id="${CANVAS_TAG_PALETTE_ACTION_ID}"]`;
const ADD_TEXT_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_ADD_TEXT_ACTION_ID}"]`;
const ADD_TABLE_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_ADD_TABLE_ACTION_ID}"]`;
const ADD_IMAGE_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_ADD_IMAGE_ACTION_ID}"]`;
const ADD_VIDEO_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_ADD_VIDEO_ACTION_ID}"]`;
const ADD_AUDIO_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_ADD_AUDIO_ACTION_ID}"]`;
const ADD_DIRECTOR_3D_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_ADD_DIRECTOR_3D_ACTION_ID}"]`;
const ADD_WORKFLOW_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_ADD_WORKFLOW_ACTION_ID}"]`;
const MODE_SELECT_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_MODE_SELECT_ACTION_ID}"]`;
const MODE_BOX_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_MODE_BOX_ACTION_ID}"]`;
const MODE_HAND_SELECTOR = `[data-action-ui-id="${CANVAS_TOOLBAR_MODE_HAND_ACTION_ID}"]`;

/** 七颗创建钮的**顺序契约**（用户逐字给的顺序；测试按它钉死）。 */
const ADD_BUTTON_SELECTORS = [
  ADD_TEXT_SELECTOR,
  ADD_TABLE_SELECTOR,
  ADD_IMAGE_SELECTOR,
  ADD_VIDEO_SELECTOR,
  ADD_AUDIO_SELECTOR,
  ADD_DIRECTOR_3D_SELECTOR,
  ADD_WORKFLOW_SELECTOR,
] as const;

/** 名册夹具：七条预置色（`preset` 一族无 `name`、靠 `legacyNameKey`）＋ 一条关键词。
 *  ★ 必须**与种子不同**（种子就是那七条）——不然"名册灌进去了没有"这一格会被
 *  "首帧本来就是种子"糊过去（`TagManagerPanel.test.tsx` 头注里同一个坑）。 */
function registryFixture(): CanvasTagRegistry {
  const presets: CanvasTag[] = [
    { id: "color:blue", kind: "color", color: "#0A84FF", legacyNameKey: "canvasTags.preset.blue" },
    { id: "color:purple", kind: "color", color: "#BF5AF2", legacyNameKey: "canvasTags.preset.purple" },
    { id: "color:orange", kind: "color", color: "#FF9F0A", legacyNameKey: "canvasTags.preset.orange" },
    {
      id: "color:deep-purple",
      kind: "color",
      color: "#5E3DF5",
      legacyNameKey: "canvasTags.preset.deepPurple",
    },
    { id: "color:red", kind: "color", color: "#FF5F57", legacyNameKey: "canvasTags.preset.red" },
    { id: "color:green", kind: "color", color: "#30D158", legacyNameKey: "canvasTags.preset.green" },
    { id: "color:yellow", kind: "color", color: "#FFD60A", legacyNameKey: "canvasTags.preset.yellow" },
  ];
  return {
    version: CANVAS_TAG_REGISTRY_VERSION,
    revision: 4,
    orderMode: "default",
    tags: [...presets, { id: "keyword:scene", kind: "keyword", name: "场景" }],
  };
}

/** 名册网关替身。四条写路一律"没安排就炸"——用例必须显式安排，免得断言在
 *  "其实什么都没发生"时也绿（同 `TagManagerPanel.test.tsx` 的夹具纪律）。 */
class FakeTagsClient implements CanvasTagsClientLike {
  loadCount = 0;

  constructor(private readonly current: CanvasTagRegistry) {}

  async getTagRegistry(): Promise<CanvasTagRegistry> {
    this.loadCount += 1;
    return structuredClone(this.current);
  }

  async createTag(): Promise<CanvasTagMutation> {
    throw new Error("本件不发这条");
  }
  async updateTag(): Promise<CanvasTagMutation> {
    throw new Error("本件不发这条");
  }
  async reorderTags(): Promise<CanvasTagRegistry> {
    throw new Error("本件不发这条");
  }
  async getTagImpact(): Promise<CanvasTagImpact> {
    throw new Error("本件不发这条");
  }
  async deleteTag(): Promise<CanvasTagDeletion> {
    throw new Error("本件不发这条");
  }
}

/** 资产表替身：空表即可（本件不钉计数列，那只在面板自己的用例里）。 */
class FakeAssetIndex implements AssetIndexClientLike {
  loadCount = 0;

  async getAssets(): Promise<AssetIndexEntry[]> {
    this.loadCount += 1;
    return [];
  }
  async getCanvasAssetIds(): Promise<Set<string>> {
    return new Set<string>();
  }
  async mutateAssetTags(): Promise<{ id: string; tagIds: string[] }[]> {
    throw new Error("本件不发这条");
  }
}

/** 读共享快照的探针——"名册灌进来了没有"只能从读点看（`useTagRegistrySnapshot` 是
 *  节点胶囊读的那个口）。数字与种子（7 条）不同才算数。 */
function RegistryProbe() {
  const registry = useTagRegistrySnapshot();
  return <span data-testid="canvas-tool-dock-registry-probe">{registry.tags.length}</span>;
}

function renderDock() {
  const tags = new FakeTagsClient(registryFixture());
  const assetIndex = new FakeAssetIndex();
  const view = render(
    <>
      <CanvasToolDock client={tags} assetIndexClient={assetIndex} />
      <RegistryProbe />
    </>,
  );
  return { ...view, tags, assetIndex };
}

/** P-164：调色板要 `useReactFlow`（生产由 `CanvasView` 的 provider 承载）。
 *  本组只钉入口与互斥，不铺节点——空画布下调色板给空态即可。 */
function renderDockWithPalette() {
  const tags = new FakeTagsClient(registryFixture());
  const assetIndex = new FakeAssetIndex();
  const view = render(
    <ReactFlowProvider>
      <CanvasToolDock client={tags} assetIndexClient={assetIndex} paletteEnabled />
    </ReactFlowProvider>,
  );
  return { ...view, tags, assetIndex };
}

/** 2026-10-27：底部工具栏的"画布就绪"态（七颗创建钮可用）。
 *  创建回调走可注入的假实现——本件只钉"点在哪个屏/交给谁"，建卡链在 CanvasView 那一侧测。 */
function renderDockWithCanvas(overrides: Partial<CanvasToolDockProps> = {}) {
  const tags = new FakeTagsClient(registryFixture());
  const assetIndex = new FakeAssetIndex();
  const onCreateTextNode = vi.fn(async () => {});
  const onCreateTableNode = vi.fn(async () => {});
  const onOpenAddNodeMenu = vi.fn();
  const onInteractionModeChange = vi.fn();
  const view = render(
    <ReactFlowProvider>
      <CanvasToolDock
        client={tags}
        assetIndexClient={assetIndex}
        canvasReady
        onCreateTextNode={onCreateTextNode}
        onCreateTableNode={onCreateTableNode}
        onOpenAddNodeMenu={onOpenAddNodeMenu}
        interactionMode="select"
        onInteractionModeChange={onInteractionModeChange}
        {...overrides}
      />
    </ReactFlowProvider>,
  );
  return {
    ...view,
    tags,
    assetIndex,
    onCreateTextNode,
    onCreateTableNode,
    onOpenAddNodeMenu,
    onInteractionModeChange,
  };
}

async function findInDocument(selector: string): Promise<HTMLElement> {
  return waitFor(() => {
    const element = document.querySelector(selector);
    expect(element, selector).not.toBeNull();
    return element as HTMLElement;
  });
}

/** 开清单：Radix 菜单认 `Enter`（仓库先例＝`shell/TopbarAccountMenu.test.tsx`）。
 *  ★ **真鼠标那一路（click）由真机作证**——jsdom 里 Radix 的 pointerdown 分支
 *  不可信（不是"没测"，是"那一格测不了"，登记在件头）。 */
function openMenu(container: HTMLElement): void {
  fireEvent.keyDown(container.querySelector(TRIGGER_SELECTOR) as HTMLElement, { key: "Enter" });
}

beforeEach(() => {
  // 三份模块级单例都是共享的（名册快照 / 资产表 store / 默认资产客户端）——逐条清零。
  setAssetIndexStore(createAssetIndexStore());
  resetTagRegistrySnapshot();
  resetDefaultAssetIndexClient();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("画布底部工具栏：落点与入口", () => {
  it("浮钮在画布底部中央（落点＝设计定案那句），无障碍名走 `canvas.toolbar.label`", () => {
    const { container } = renderDock();
    const trigger = container.querySelector(TRIGGER_SELECTOR) as HTMLElement;
    expect(trigger).not.toBeNull();
    expect(trigger.getAttribute("aria-label")).toBe("画布工具");
    // 落点契约（手抄字面值——**不是**从常量文件反抄一遍，那样改常量两边一起漂）。
    // jsdom 不做布局，这一格钉的是"没人能悄悄把底栏挪走"，不是像素。
    // ★ 2026-10-27：落点在外层那条（`canvas.toolbar`）；触发钮的父级已是内层滚动行。
    const bar = container.querySelector('[data-action-ui-id="canvas.toolbar"]') as HTMLElement;
    expect(bar).not.toBeNull();
    const wrapperClass = bar.className;
    for (const placement of ["absolute", "bottom-3", "left-1/2", "-translate-x-1/2"]) {
      expect(wrapperClass, placement).toContain(placement);
    }
  });

  it("清单关着时一条都不露出（面板、LUT 库、水印设置、清单都不挂——入口不再常驻画布）", () => {
    renderDock();
    expect(document.querySelector(MENU_SELECTOR)).toBeNull();
    expect(document.querySelector(PANEL_SELECTOR)).toBeNull();
    expect(document.querySelector(LUT_ITEM_SELECTOR)).toBeNull();
    expect(document.querySelector(LUT_PANEL_SELECTOR)).toBeNull();
    expect(document.querySelector(WATERMARK_ITEM_SELECTOR)).toBeNull();
    expect(document.querySelector(WATERMARK_PANEL_SELECTOR)).toBeNull();
  });
});

describe("画布底部工具栏：工具清单", () => {
  it("点开 ⇒ 清单在（portal 到 body），**四条**：标签管理／LUT 库／水印设置／重载画布", async () => {
    const { container } = renderDock();
    openMenu(container);
    const menu = await findInDocument(MENU_SELECTOR);
    // 数量对账：条目不许悄悄多收/少收（2026-10-30 起 LUT 库、水印设置各占一条）。
    expect(menu.querySelectorAll('[data-slot="dropdown-menu-item"]').length).toBe(4);
    expect(menu.textContent).toContain(TAG_STRINGS.manage);
    expect(menu.textContent).toContain(LUT_ENTRY_LABEL);
    expect(menu.textContent).toContain(WATERMARK_CHIP_LABEL);
    expect(menu.textContent).toContain("重载画布");
    // 顺序契约：管理标签 → LUT 库 → 水印设置 → 重载画布（重载永远是最后一条）。
    const itemIds = Array.from(
      menu.querySelectorAll('[data-slot="dropdown-menu-item"][data-action-ui-id]'),
    ).map((element) => element.getAttribute("data-action-ui-id"));
    expect(itemIds).toEqual([
      CANVAS_TOOL_DOCK_TAG_MANAGER_ACTION_ID,
      CANVAS_TOOL_DOCK_LUT_LIBRARY_ACTION_ID,
      CANVAS_TOOL_DOCK_WATERMARK_ACTION_ID,
      CANVAS_RELOAD_CANVAS_ACTION_ID,
    ]);
    await findInDocument(TAG_ITEM_SELECTOR);
    await findInDocument(LUT_ITEM_SELECTOR);
    await findInDocument(WATERMARK_ITEM_SELECTOR);
    await findInDocument(RELOAD_ITEM_SELECTOR);
  });

  it("点「LUT 库」⇒ 库对话框真开（portal 到 body）；菜单收起也不把它带走；关闭钮收得掉", async () => {
    const { container } = renderDock();
    openMenu(container);
    const item = await findInDocument(LUT_ITEM_SELECTOR);
    // 键盘可达的前提：它是一颗真有名字的 button（Radix menuitem 由它承载）。
    expect(item.tagName).toBe("BUTTON");
    expect(item.getAttribute("aria-label") ?? item.textContent).toContain(LUT_ENTRY_LABEL);

    fireEvent.click(item);

    // 对话框挂在 body 上，且**菜单已经收起**——状态在 Dock 的稳定层，不随弹出层卸载。
    const panel = await findInDocument(LUT_PANEL_SELECTOR);
    expect(document.body.contains(panel)).toBe(true);
    await waitFor(() => expect(document.querySelector(MENU_SELECTOR)).toBeNull());

    fireEvent.click(await findInDocument(LUT_CLOSE_SELECTOR));
    await waitFor(() => expect(document.querySelector(LUT_PANEL_SELECTOR)).toBeNull());
  });

  it("LUT 库对话框 Esc 也收得掉；关后焦点回到「画布工具」钮（菜单项已随菜单卸载）", async () => {
    const { container } = renderDock();
    openMenu(container);
    fireEvent.click(await findInDocument(LUT_ITEM_SELECTOR));
    await findInDocument(LUT_PANEL_SELECTOR);

    fireEvent.keyDown(document.body, { key: "Escape" });
    await waitFor(() => expect(document.querySelector(LUT_PANEL_SELECTOR)).toBeNull());
    await waitFor(() =>
      expect(document.activeElement).toBe(container.querySelector(TRIGGER_SELECTOR)),
    );
  });

  it("点「水印设置」⇒ 水印面板真开；菜单收起不把它带走；关闭钮/Esc 都收得掉，焦点回触发钮", async () => {
    const { container } = renderDock();
    openMenu(container);
    const item = await findInDocument(WATERMARK_ITEM_SELECTOR);
    expect(item.tagName).toBe("BUTTON");
    expect(item.getAttribute("aria-label") ?? item.textContent).toContain(WATERMARK_CHIP_LABEL);

    fireEvent.click(item);
    const panel = await findInDocument(WATERMARK_PANEL_SELECTOR);
    expect(document.body.contains(panel)).toBe(true);
    await waitFor(() => expect(document.querySelector(MENU_SELECTOR)).toBeNull());

    fireEvent.click(await findInDocument(WATERMARK_CLOSE_SELECTOR));
    await waitFor(() => expect(document.querySelector(WATERMARK_PANEL_SELECTOR)).toBeNull());

    // 再开一次走 Esc：与 LUT 那条同规格，关后焦点回「画布工具」钮。
    openMenu(container);
    fireEvent.click(await findInDocument(WATERMARK_ITEM_SELECTOR));
    await findInDocument(WATERMARK_PANEL_SELECTOR);
    fireEvent.keyDown(document.body, { key: "Escape" });
    await waitFor(() => expect(document.querySelector(WATERMARK_PANEL_SELECTOR)).toBeNull());
    await waitFor(() =>
      expect(document.activeElement).toBe(container.querySelector(TRIGGER_SELECTOR)),
    );
  });

  it("点「重载画布」⇒ 派 CANVAS_RELOAD_EVENT_NAME（画布重建那一跳），清单收起", async () => {
    const heard: Event[] = [];
    const listener = (event: Event) => heard.push(event);
    window.addEventListener(CANVAS_RELOAD_EVENT_NAME, listener);
    try {
      const { container } = renderDock();
      openMenu(container);
      fireEvent.click(await findInDocument(RELOAD_ITEM_SELECTOR));
      expect(heard.length, "重载没派事件——画布不会重建").toBe(1);
      await waitFor(() => expect(document.querySelector(MENU_SELECTOR)).toBeNull());
    } finally {
      window.removeEventListener(CANVAS_RELOAD_EVENT_NAME, listener);
    }
  });

  it("点「标签管理」⇒ 面板真开（挂在画布层、锚点里；朝上开由面板自己的 `placement` 摆），关闭钮收得掉", async () => {
    const { container } = renderDock();
    openMenu(container);
    fireEvent.click(await findInDocument(TAG_ITEM_SELECTOR));

    const panel = await findInDocument(PANEL_SELECTOR);
    // 面板落在**本件的画布层**里（锚点），不是 body 的口袋——它的位置吃锚点。
    expect(container.contains(panel)).toBe(true);
    // 朝上开＝**面板自己的 prop** 摆的（收尾枪起；枪4 那三条任意变体覆盖已撤）。
    // 方向两档的逐字断言在 `tags/TagManagerPanel.test.tsx`——这里钉"本件确实传了
    // `above`"：传了才会出现这三条，且朝下那条不在。
    expect(panel.className).toContain("bottom-[calc(100%+6px)]");
    expect(panel.className).toContain("left-1/2");
    expect(panel.className).toContain("-translate-x-1/2");
    expect(panel.className).not.toContain("top-[calc(100%+6px)]");
    // 锚点只剩"包含块"一职（零尺寸、贴浮钮顶边中点）：翻面类一条都不许再挂在它身上
    //（旧机制的凭证长这样：`[&>div[data-action-ui-id='canvas.tag-manager']]:…`）。
    const anchorClass = panel.parentElement?.className ?? "";
    expect(anchorClass).not.toContain("canvas.tag-manager");

    fireEvent.click(panel.querySelector('button[aria-label="关闭"]') as HTMLElement);
    await waitFor(() => expect(document.querySelector(PANEL_SELECTOR)).toBeNull());
  });

  it("面板开着时再点「管理标签」⇒ 收起（开关，与它替下来的那颗触发钮同形）", async () => {
    const { container } = renderDock();
    openMenu(container);
    fireEvent.click(await findInDocument(TAG_ITEM_SELECTOR));
    await findInDocument(PANEL_SELECTOR);
    // 开关这条路是真机走查逼出来的：面板的**错误态**（后端没起时那一态）**不画关闭钮**
    // （`tags/TagManagerPanel.tsx:749-771`；2026-10-13 收尾枪订正——原 705-727 随删件后移），
    // 旧触发钮靠"再点一次"收得掉——本件不能丢这一手。
    openMenu(container);
    fireEvent.click(await findInDocument(TAG_ITEM_SELECTOR));
    await waitFor(() => expect(document.querySelector(PANEL_SELECTOR)).toBeNull());
  });
});

describe("画布底部工具栏：标签筛选钮（P-164／B7）", () => {
  it("`paletteEnabled` 缺省 false ⇒ 不画调色板钮（读失败态那支的闸）", () => {
    renderDock();
    expect(document.querySelector(TAG_FILTER_SELECTOR)).toBeNull();
    expect(document.querySelector(PALETTE_SELECTOR)).toBeNull();
  });

  it("`paletteEnabled` ⇒ 钮在（无障碍名「标签筛选」），点开/再点收起，`aria-expanded` 同步", async () => {
    const { container } = renderDockWithPalette();
    const button = container.querySelector(TAG_FILTER_SELECTOR) as HTMLElement;
    expect(button).not.toBeNull();
    expect(button.getAttribute("aria-label")).toBe(CANVAS_TOOL_DOCK_TAG_FILTER_LABEL);
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(document.querySelector(PALETTE_SELECTOR)).toBeNull();

    fireEvent.click(button);
    await findInDocument(PALETTE_SELECTOR);
    expect(button.getAttribute("aria-expanded")).toBe("true");

    fireEvent.click(button);
    await waitFor(() => expect(document.querySelector(PALETTE_SELECTOR)).toBeNull());
    expect(button.getAttribute("aria-expanded")).toBe("false");
  });

  it("与「管理标签」面板、工具清单三者互斥：开一个就收掉另一个", async () => {
    const { container } = renderDockWithPalette();

    // 管理器开着 → 点调色板钮 ⇒ 管理器收起、调色板打开。
    openMenu(container);
    fireEvent.click(await findInDocument(TAG_ITEM_SELECTOR));
    await findInDocument(PANEL_SELECTOR);
    fireEvent.click(container.querySelector(TAG_FILTER_SELECTOR) as HTMLElement);
    await findInDocument(PALETTE_SELECTOR);
    await waitFor(() => expect(document.querySelector(PANEL_SELECTOR)).toBeNull());

    // 调色板开着 → 开工具清单 ⇒ 调色板收起（清单不叠在调色板上）。
    openMenu(container);
    await findInDocument(MENU_SELECTOR);
    await waitFor(() => expect(document.querySelector(PALETTE_SELECTOR)).toBeNull());
  });
});

describe("画布底部工具栏：挂载即拉（接管原 `CanvasTagManager` 那三件）", () => {
  it("名册灌进共享快照（数字≠种子的 7 条）＋资产表加载＋默认资产客户端就位", async () => {
    const { tags, assetIndex } = renderDock();
    // ① 名册：节点胶囊读的就是这个口。
    await waitFor(() =>
      expect(screen.getByTestId("canvas-tool-dock-registry-probe").textContent).toBe("8"),
    );
    expect(tags.loadCount).toBe(1);
    // ② 默认资产客户端（胶囊上那个叉要自己发请求，拿不到 prop 时走它）。
    expect(getDefaultAssetIndexClient()).toBe(assetIndex);
    // ③ 资产表加载过一轮（状态从 idle 翻走）。
    await waitFor(() => expect(getAssetIndexStore().getSnapshot().status).toBe("ready"));
    expect(assetIndex.loadCount).toBe(1);
  });
});

describe("★ 2026-10-27 底部工具栏：七颗创建钮（用户逐字顺序）", () => {
  it("七颗钮按 文本→表格→图片→视频→音频→3D 导演台→ComfyUI 工作流 排列", () => {
    const { container } = renderDockWithCanvas();
    const rendered = Array.from(
      container.querySelectorAll('[data-action-ui-id^="canvas.toolbar-add-"]'),
    ).map((element) => element.getAttribute("data-action-ui-id"));
    expect(rendered).toEqual([
      CANVAS_TOOLBAR_ADD_TEXT_ACTION_ID,
      CANVAS_TOOLBAR_ADD_TABLE_ACTION_ID,
      CANVAS_TOOLBAR_ADD_IMAGE_ACTION_ID,
      CANVAS_TOOLBAR_ADD_VIDEO_ACTION_ID,
      CANVAS_TOOLBAR_ADD_AUDIO_ACTION_ID,
      CANVAS_TOOLBAR_ADD_DIRECTOR_3D_ACTION_ID,
      CANVAS_TOOLBAR_ADD_WORKFLOW_ACTION_ID,
    ]);
    // 选择器表本身也逐个在：防"顺序对了但某一颗没渲染"。
    for (const selector of ADD_BUTTON_SELECTORS) {
      expect(container.querySelector(selector), selector).not.toBeNull();
    }
  });

  it("文本／表格：在视口中心建（交给 CanvasView 的创建回调；本件不算坐标取整）", async () => {
    const { container, onCreateTextNode, onCreateTableNode } = renderDockWithCanvas();
    // jsdom 窗口 1024×768、无 `<ReactFlow>` 时本件退到窗口尺寸 ⇒ 中心 (512,384)；
    // 默认视口变换为恒等。
    const center = { x: 512, y: 384 };

    fireEvent.click(container.querySelector(ADD_TEXT_SELECTOR) as HTMLElement);
    await waitFor(() => expect(onCreateTextNode).toHaveBeenCalledWith(center));

    fireEvent.click(container.querySelector(ADD_TABLE_SELECTOR) as HTMLElement);
    await waitFor(() => expect(onCreateTableNode).toHaveBeenCalledWith(center));
  });

  it("建卡失败不静默：条上方浮出 role=alert，写明是哪一种节点建失败", async () => {
    const onCreateTextNode = vi.fn(async () => {
      throw new Error("connection refused");
    });
    const { container } = renderDockWithCanvas({ onCreateTextNode });
    fireEvent.click(container.querySelector(ADD_TEXT_SELECTOR) as HTMLElement);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("建文本节点失败");
    expect(alert.textContent).toContain("connection refused");
  });

  it("图片／视频／音频：打开菜单的媒体屏并**预选**对应类型（不复制建卡逻辑）", async () => {
    const { container, onOpenAddNodeMenu } = renderDockWithCanvas();
    for (const [selector, kind] of [
      [ADD_IMAGE_SELECTOR, "image"],
      [ADD_VIDEO_SELECTOR, "video"],
      [ADD_AUDIO_SELECTOR, "audio"],
    ] as const) {
      fireEvent.click(container.querySelector(selector) as HTMLElement);
      expect(onOpenAddNodeMenu).toHaveBeenLastCalledWith(
        expect.objectContaining({ view: "media", mediaKind: kind, flow: { x: 512, y: 384 } }),
      );
    }
    expect(onOpenAddNodeMenu).toHaveBeenCalledTimes(3);
  });

  it("ComfyUI 工作流：打开菜单的工作流清单屏（同一份清单，不另列一套）", () => {
    const { container, onOpenAddNodeMenu } = renderDockWithCanvas();
    fireEvent.click(container.querySelector(ADD_WORKFLOW_SELECTOR) as HTMLElement);
    expect(onOpenAddNodeMenu).toHaveBeenCalledTimes(1);
    expect(onOpenAddNodeMenu).toHaveBeenCalledWith(
      expect.objectContaining({ view: "workflows", flow: { x: 512, y: 384 } }),
    );
    const request = onOpenAddNodeMenu.mock.calls[0][0] as { mediaKind?: unknown };
    expect(request.mediaKind).toBeUndefined();
  });

  it("3D 导演台：**disabled**（不许假装能点）＋ tooltip 逐字「未开放」", async () => {
    const { container } = renderDockWithCanvas();
    const button = container.querySelector(ADD_DIRECTOR_3D_SELECTOR) as HTMLButtonElement;
    expect(button).not.toBeNull();
    expect(button.disabled).toBe(true);
    // Button 的 disabled 带 pointer-events-none ⇒ TooltipTrigger 是外面那层 span。
    const trigger = button.parentElement as HTMLElement;
    // a11y（P-427）：span 有 aria-label 但无有效角色 ⇒ axe serious。
    // 用 group 而不是 button：内部已有 disabled button，避免嵌套交互角色。
    expect(trigger).toHaveAttribute("role", "group");
    expect(trigger.getAttribute("aria-label")).toContain(CANVAS_TOOLBAR_ADD_DIRECTOR_3D_UNAVAILABLE);
    fireEvent.focus(trigger);
    const tip = await screen.findByText(CANVAS_TOOLBAR_ADD_DIRECTOR_3D_UNAVAILABLE);
    expect(tip).toBeInTheDocument();
  });

  it("★ 键盘：Tab 到 3D 触发器 ⇒ 可访问名与 tooltip 都读到「未开放」", async () => {
    const { container } = renderDockWithCanvas();
    const button = container.querySelector(ADD_DIRECTOR_3D_SELECTOR) as HTMLButtonElement;
    const trigger = button.parentElement as HTMLElement;

    // 等价于 userEvent.tab()：@testing-library/user-event 未装（本 lane 禁装依赖），
    // jsdom 也不做真实 Tab 遍历 ⇒ 用 focus() 复现「Tab 序到达该触发器」这一跳。
    // 前提是 span 真在 Tab 序里（tabIndex=0），否则键盘用户根本到不了。
    expect(trigger.getAttribute("tabindex")).toBe("0");
    trigger.focus();
    expect(document.activeElement).toBe(trigger);

    // (a) 焦点落在触发器上时，可访问名（aria-label）带「未开放」原因。
    expect(trigger.getAttribute("aria-label")).toContain(CANVAS_TOOLBAR_ADD_DIRECTOR_3D_UNAVAILABLE);

    // (b) tooltip 内容可见，且与可访问名同一句原因。
    const tip = await screen.findByRole("tooltip");
    expect(tip).toBeVisible();
    expect(tip).toHaveTextContent(CANVAS_TOOLBAR_ADD_DIRECTOR_3D_UNAVAILABLE);
  });

  it("画布没就绪（读失败态/独立挂载）：七颗全禁用，其余六颗写明「画布未就绪」", async () => {
    const { container } = renderDock(); // canvasReady 缺省 false
    for (const selector of ADD_BUTTON_SELECTORS) {
      expect((container.querySelector(selector) as HTMLButtonElement).disabled, selector).toBe(true);
    }
    // 非 3D 的那一颗：tooltip 说明是"画布没就绪"，不是"功能没做"。
    const textButton = container.querySelector(ADD_TEXT_SELECTOR) as HTMLButtonElement;
    fireEvent.focus(textButton.parentElement as HTMLElement);
    expect(await screen.findByText(CANVAS_TOOLBAR_CANVAS_NOT_READY)).toBeInTheDocument();
  });
});

describe("★ 2026-10-27 模式组：选择（V）／框选（B）／小手（H）", () => {
  it("默认「选择」：select aria-pressed=true，框选/小手=false；三钮无障碍名带快捷键", () => {
    const { container } = renderDockWithCanvas();
    const select = container.querySelector(MODE_SELECT_SELECTOR) as HTMLButtonElement;
    const box = container.querySelector(MODE_BOX_SELECTOR) as HTMLButtonElement;
    const hand = container.querySelector(MODE_HAND_SELECTOR) as HTMLButtonElement;
    expect(select).not.toBeNull();
    expect(box).not.toBeNull();
    expect(hand).not.toBeNull();
    expect(select.getAttribute("aria-pressed")).toBe("true");
    expect(box.getAttribute("aria-pressed")).toBe("false");
    expect(hand.getAttribute("aria-pressed")).toBe("false");
    expect(select.getAttribute("aria-label")).toBe(CANVAS_TOOLBAR_MODE_SELECT_LABEL);
    expect(box.getAttribute("aria-label")).toBe(CANVAS_TOOLBAR_MODE_BOX_LABEL);
    expect(hand.getAttribute("aria-label")).toBe(CANVAS_TOOLBAR_MODE_HAND_LABEL);
  });

  it("点框选/小手/选择 ⇒ 回调各自的值（状态由宿主 CanvasView 持有）", () => {
    const { container, onInteractionModeChange } = renderDockWithCanvas();
    fireEvent.click(container.querySelector(MODE_BOX_SELECTOR) as HTMLElement);
    expect(onInteractionModeChange).toHaveBeenLastCalledWith("box");
    fireEvent.click(container.querySelector(MODE_HAND_SELECTOR) as HTMLElement);
    expect(onInteractionModeChange).toHaveBeenLastCalledWith("hand");
    fireEvent.click(container.querySelector(MODE_SELECT_SELECTOR) as HTMLElement);
    expect(onInteractionModeChange).toHaveBeenLastCalledWith("select");
    expect(onInteractionModeChange).toHaveBeenCalledTimes(3);
  });

  it("选中态由 prop 驱动：hand 模式 ⇒ 小手 aria-pressed=true、其余 false", () => {
    const { container } = renderDockWithCanvas({ interactionMode: "hand" });
    expect(
      (container.querySelector(MODE_HAND_SELECTOR) as HTMLElement).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(
      (container.querySelector(MODE_SELECT_SELECTOR) as HTMLElement).getAttribute("aria-pressed"),
    ).toBe("false");
    expect(
      (container.querySelector(MODE_BOX_SELECTOR) as HTMLElement).getAttribute("aria-pressed"),
    ).toBe("false");
  });

  it("画布没就绪：三态按钮全禁用（tooltip「画布未就绪」）", () => {
    const { container } = renderDock();
    for (const selector of [MODE_SELECT_SELECTOR, MODE_BOX_SELECTOR, MODE_HAND_SELECTOR]) {
      expect((container.querySelector(selector) as HTMLButtonElement).disabled, selector).toBe(true);
    }
  });
});
