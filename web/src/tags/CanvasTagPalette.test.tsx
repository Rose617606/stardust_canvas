/** 画布调色板（P-164）—— B8／B9／B10／B11 的行为钉子（2026-10-22）。
 *
 * ## 本件钉什么（每条都是"用户点了会怎样"，不是"画出来了"）
 * - B8 `canvas.tag-dock-palette`：只列**彩色**标签、且**画布上确有资产**才上榜；
 *   计数＝画布上的资产数；空态给原始文案。
 * - B9 `canvas.toolbar-tag-filter`（`toggleTag`／`fitOverview`）：点一条 ⇒ 选中态
 *   翻 true 且视口框到**全部匹配节点**（`fitView` 的入参逐字）；再点一次收回。
 * - B10 `canvas.tag-filter-previous/-next`＋`canvas.tag-filter-status`（`stepFocus`）：
 *   多匹配时读数从「总览」起步，上一个/下一个逐节点聚焦（zoom 0.8）、首尾回绕；
 *   只命中一个节点时整条读数行不出现。
 * - B11 `canvas.tag-filter-clear`（`clearFilter`）：清掉选中态、读数行与清除钮一起收起，
 *   且不会再次框视口。★ 与 `TagManagerPanel` 的同名埋点**不是同一件东西**——这里
 *   按"在调色板壳内"定位，并断言壳内确有它。
 *
 * ## 夹具纪律
 * 替的是**网关**（资产表 store 的种子与名册快照），不是组件；`CanvasTagPalette`
 * 跑真身。视口方法（`useReactFlow` 的 `fitView`／`setCenter`／`getNode`）由一个
 * 受控替身记录——jsdom 没有布局，框视口的**入参**才是这一层的契约（真机几何不在此
 * 件作证）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider, type Node } from "@xyflow/react";
import { CanvasTagPalette } from "./CanvasTagPalette";
import {
  CANVAS_TAG_PALETTE_ACTION_ID,
  CANVAS_TAG_PALETTE_CLEAR_ACTION_ID,
  CANVAS_TAG_PALETTE_NEXT_ACTION_ID,
  CANVAS_TAG_PALETTE_PREVIOUS_ACTION_ID,
  CANVAS_TAG_PALETTE_TAG_ACTION_ID,
} from "../canvas/canvasToolDockConstants";
import {
  CANVAS_TAG_REGISTRY_VERSION,
  type CanvasTag,
  type CanvasTagRegistry,
} from "./tagRegistry";
import {
  createAssetIndexStore,
  getAssetIndexStore,
  setAssetIndexStore,
  type AssetIndexEntry,
} from "./assetIndex";
import { publishTagRegistry, resetTagRegistrySnapshot } from "./tagRegistryStore";
import { TAG_STRINGS, formatTagString } from "./tagStrings";

const COLOR_RED: CanvasTag = {
  id: "color:red",
  kind: "color",
  color: "#FF5F57",
  legacyNameKey: "canvasTags.preset.red",
};
const COLOR_BLUE: CanvasTag = {
  id: "color:blue",
  kind: "color",
  color: "#0A84FF",
  legacyNameKey: "canvasTags.preset.blue",
};
const KEYWORD_HERO: CanvasTag = { id: "keyword:hero", kind: "keyword", name: "英雄" };

const ASSET_A1: AssetIndexEntry = {
  id: "a1",
  path: "media/a1.png",
  tagIds: ["color:red", "keyword:hero"],
};
const ASSET_A2: AssetIndexEntry = { id: "a2", path: "media/a2.png", tagIds: ["color:red"] };

/** 三张卡、两个资产：a1 有两张卡（n1／n2），a2 有一张（n3）。 */
const THREE_NODES = [
  { id: "n1", position: { x: 0, y: 0 }, data: {}, assetId: "a1" },
  { id: "n2", position: { x: 0, y: 0 }, data: {}, assetId: "a1" },
  { id: "n3", position: { x: 0, y: 0 }, data: {}, assetId: "a2" },
] as unknown as Node[];

const ONE_NODE = [
  { id: "n1", position: { x: 0, y: 0 }, data: {}, assetId: "a1" },
] as unknown as Node[];

interface NodeGeometry {
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
}

/** 受控几何：`focusNode` 用 `position + measured` 算中心（群组内部节点那一支走
 *  `getInternalNode`，本件让它回 undefined，走 `getNode` 这条常规路）。 */
const NODE_GEOMETRY: Readonly<Record<string, NodeGeometry>> = {
  n1: { x: 100, y: 200, width: 40, height: 30 },
  n2: { x: 300, y: 100, width: 40, height: 30 },
  n3: { x: 500, y: 400, width: 40, height: 30 },
};

/** 视口替身：`vi.hoisted` 必须早于 import 求值。 */
const flowMock = vi.hoisted(() => ({
  fitView: vi.fn(async (_options?: unknown) => true),
  setCenter: vi.fn(async (_x: number, _y: number, _options?: unknown) => true),
  getNode: vi.fn((_nodeId: string): unknown => undefined),
  getInternalNode: vi.fn((_nodeId: string): unknown => undefined),
}));

vi.mock("@xyflow/react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@xyflow/react")>();
  return {
    ...actual,
    // 只替换 CanvasTagPalette 取视口能力的那个口；ReactFlow 本体与 useStore 走真身。
    useReactFlow: (() => flowMock) as unknown as typeof actual.useReactFlow,
  };
});

function registryFixture(): CanvasTagRegistry {
  return {
    version: CANVAS_TAG_REGISTRY_VERSION,
    revision: 1,
    orderMode: "default",
    tags: [COLOR_RED, COLOR_BLUE, KEYWORD_HERO],
  };
}

function setAssets(assets: readonly AssetIndexEntry[]): void {
  getAssetIndexStore().setReady(
    assets,
    new Set(assets.map((asset) => asset.id)),
  );
}

const paletteElement = (): HTMLElement | null =>
  document.querySelector<HTMLElement>(`[data-action-ui-id="${CANVAS_TAG_PALETTE_ACTION_ID}"]`);

const tagItem = (tagId: string): HTMLElement | null =>
  document.querySelector<HTMLElement>(
    `[data-action-ui-id="${CANVAS_TAG_PALETTE_TAG_ACTION_ID}"][data-tag-id="${tagId}"]`,
  );

const statusElement = (): HTMLElement | null =>
  document.querySelector<HTMLElement>('[data-action-ui-id="canvas.tag-filter-status"]');

function renderPalette(nodes: Node[] = THREE_NODES): void {
  render(
    <ReactFlowProvider>
      <ReactFlow nodes={nodes} edges={[]} proOptions={{ hideAttribution: true }} />
      <CanvasTagPalette open onClose={() => {}} />
    </ReactFlowProvider>,
  );
}

/** 等调色板把画布节点读进来（首帧 store 还没有节点，计数会短暂为 0）。 */
async function findTagItem(tagId: string): Promise<HTMLElement> {
  return waitFor(() => {
    const element = tagItem(tagId);
    expect(element, `标签 ${tagId} 没上榜`).not.toBeNull();
    return element as HTMLElement;
  });
}

async function activateColorTag(): Promise<HTMLElement> {
  const item = await findTagItem(COLOR_RED.id);
  fireEvent.click(item);
  await waitFor(() => expect(item.getAttribute("aria-pressed")).toBe("true"));
  return item;
}

beforeEach(() => {
  setAssetIndexStore(createAssetIndexStore());
  resetTagRegistrySnapshot();
  publishTagRegistry(registryFixture());
  setAssets([ASSET_A1, ASSET_A2]);
  flowMock.fitView.mockClear();
  flowMock.setCenter.mockClear();
  flowMock.getInternalNode.mockReturnValue(undefined);
  flowMock.getNode.mockImplementation((nodeId: string) => {
    const geometry = NODE_GEOMETRY[nodeId];
    if (!geometry) return undefined;
    return {
      id: nodeId,
      position: { x: geometry.x, y: geometry.y },
      measured: { width: geometry.width, height: geometry.height },
    };
  });
});

afterEach(() => {
  cleanup();
  resetTagRegistrySnapshot();
  vi.clearAllMocks();
});

describe("B8 canvas.tag-dock-palette：榜单与计数", () => {
  it("只列彩色标签、且画布上确有资产的才上榜；计数＝画布上的资产数", async () => {
    renderPalette();
    const item = await findTagItem(COLOR_RED.id);
    // 未打标的蓝色标签不上榜；关键词不是这一层的候选（只列彩色）。
    expect(tagItem(COLOR_BLUE.id)).toBeNull();
    expect(tagItem(KEYWORD_HERO.id)).toBeNull();
    // 计数读数是"资产数"（a1＋a2＝2），不是节点数（3）。
    expect(item.textContent).toContain("人物");
    expect(item.textContent).toContain("2");
    expect(item.getAttribute("aria-label")).toBe(
      `人物: ${formatTagString(TAG_STRINGS.canvasAssetCount, { count: 2 })}`,
    );
    expect(paletteElement()?.getAttribute("aria-label")).toBe(TAG_STRINGS.colorLabels);
  });

  it("画布上没有已打标资产 ⇒ 原文案空态，一条标签钮都不画", async () => {
    setAssets([]);
    renderPalette();
    await waitFor(() =>
      expect(paletteElement()?.textContent).toContain(TAG_STRINGS.noTaggedAssets),
    );
    expect(
      document.querySelectorAll(`[data-action-ui-id="${CANVAS_TAG_PALETTE_TAG_ACTION_ID}"]`),
    ).toHaveLength(0);
  });

  it("关键词标签不算「彩色标签」：只有关键词的资产不上榜", async () => {
    setAssets([{ id: "a1", path: "media/a1.png", tagIds: ["keyword:hero"] }]);
    renderPalette(ONE_NODE);
    await waitFor(() =>
      expect(paletteElement()?.textContent).toContain(TAG_STRINGS.noTaggedAssets),
    );
    expect(tagItem(KEYWORD_HERO.id)).toBeNull();
  });
});

describe("B9 canvas.toolbar-tag-filter：选中与框视口", () => {
  it("点一条 ⇒ 选中态翻 true、视口框到全部匹配节点（含同一资产的第二张卡）；再点收回", async () => {
    renderPalette();
    const item = await activateColorTag();

    expect(flowMock.fitView).toHaveBeenCalledTimes(1);
    expect(flowMock.fitView).toHaveBeenCalledWith({
      nodes: [{ id: "n1" }, { id: "n2" }, { id: "n3" }],
      padding: 0.2,
      maxZoom: 1,
      duration: 400,
    });

    fireEvent.click(item);
    await waitFor(() => expect(item.getAttribute("aria-pressed")).toBe("false"));
    // 再一次点击＝收回筛选，不再框视口。
    expect(flowMock.fitView).toHaveBeenCalledTimes(1);
    expect(paletteElement()?.textContent).not.toContain(TAG_STRINGS.clearFilter);
    expect(statusElement()).toBeNull();
  });
});

describe("B10 canvas.tag-filter-previous/-next/status：逐节点聚焦", () => {
  it("多匹配：读数从「总览」起步，下一个/上一个逐节点聚焦并首尾回绕", async () => {
    renderPalette();
    await activateColorTag();
    expect(statusElement()?.textContent).toContain("总览 / 3");

    const next = document.querySelector<HTMLElement>(
      `[data-action-ui-id="${CANVAS_TAG_PALETTE_NEXT_ACTION_ID}"]`,
    ) as HTMLElement;
    const previous = document.querySelector<HTMLElement>(
      `[data-action-ui-id="${CANVAS_TAG_PALETTE_PREVIOUS_ACTION_ID}"]`,
    ) as HTMLElement;

    fireEvent.click(next);
    await waitFor(() => expect(statusElement()?.textContent).toContain("1 / 3"));
    expect(flowMock.setCenter).toHaveBeenLastCalledWith(120, 215, {
      zoom: 0.8,
      duration: 400,
    });

    fireEvent.click(next);
    await waitFor(() => expect(statusElement()?.textContent).toContain("2 / 3"));
    expect(flowMock.setCenter).toHaveBeenLastCalledWith(320, 115, {
      zoom: 0.8,
      duration: 400,
    });

    fireEvent.click(previous);
    await waitFor(() => expect(statusElement()?.textContent).toContain("1 / 3"));

    // 从第一个再往前 ⇒ 回绕到最后一个（不是卡住）。
    fireEvent.click(previous);
    await waitFor(() => expect(statusElement()?.textContent).toContain("3 / 3"));
    expect(flowMock.setCenter).toHaveBeenLastCalledWith(520, 415, {
      zoom: 0.8,
      duration: 400,
    });
  });

  it("只命中一个节点 ⇒ 整条读数行（含上一个/下一个）不出现", async () => {
    setAssets([{ id: "a1", path: "media/a1.png", tagIds: ["color:red"] }]);
    renderPalette(ONE_NODE);
    await activateColorTag();
    expect(statusElement()).toBeNull();
    expect(
      document.querySelector(`[data-action-ui-id="${CANVAS_TAG_PALETTE_NEXT_ACTION_ID}"]`),
    ).toBeNull();
    expect(
      document.querySelector(`[data-action-ui-id="${CANVAS_TAG_PALETTE_PREVIOUS_ACTION_ID}"]`),
    ).toBeNull();
  });
});

describe("B11 canvas.tag-filter-clear：清除筛选", () => {
  it("点「清除筛选」⇒ 选中态、读数行、清除钮一起收回；不再框视口", async () => {
    renderPalette();
    const item = await activateColorTag();
    const palette = paletteElement() as HTMLElement;
    const clear = document.querySelector<HTMLElement>(
      `[data-action-ui-id="${CANVAS_TAG_PALETTE_CLEAR_ACTION_ID}"]`,
    ) as HTMLElement;
    // ★ 同名不同物：这里要的是调色板壳里那颗（`TagManagerPanel` 里另有一颗同名埋点）。
    expect(clear).not.toBeNull();
    expect(palette.contains(clear)).toBe(true);
    expect(clear.textContent).toContain(TAG_STRINGS.clearFilter);

    fireEvent.click(clear);
    await waitFor(() => expect(item.getAttribute("aria-pressed")).toBe("false"));
    expect(statusElement()).toBeNull();
    expect(
      document.querySelector(`[data-action-ui-id="${CANVAS_TAG_PALETTE_CLEAR_ACTION_ID}"]`),
    ).toBeNull();
    expect(flowMock.fitView).toHaveBeenCalledTimes(1);
    expect(flowMock.setCenter).not.toHaveBeenCalled();
  });
});
