/**
 * 哨兵 · C-01 新建文本卡 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：表B C-01「新建文本卡」→ 期望「卡出现在双击处」。
 * 路线（从入口走）：**双击画布空白 → 菜单「文本」→ 卡上屏**。
 *
 * 链路（读源登记，`CanvasView.tsx` 的 `handleCreateTextNode`）：双击 ⇒ 菜单 ⇒
 *   ⒈ `position = {x: Math.round(…), y: Math.round(…)}`——**取整**（后端 `_is_js_integer`
 *      闸；screenToFlowPosition 出的是浮点）；
 *   ⒉ `createTextNode({content, position})`＝`POST /api/canvas/text-node`（端点与签名
 *      见 `createTextNodeApi.ts`；content 非空——空串过不了 DTO 的 `IsNotEmpty`）；
 *   ⒊ `controller.load({history:"commit"})`——**重读画布让卡上屏**（+ 记撤销条目）。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 双击出现菜单（`canvas.add-node-menu`）且「文本」项在位
 *   ② 请求对   —— `createTextNode` 入参：`content` 非空、`position` 为**整数对**（取整闸）
 *   ③ 结果可见 —— **建后重读**（`getCanvas` 第二发）拿到含新卡的文档 ⇒ `rf__node-{新卡}` 上屏
 *
 * 覆盖面：建文本卡主链（成功档）；含"重读让卡上屏"这一跳的**机制**（getCanvas 被调 ≥2 次）。
 * 不覆盖面：失败档（`setPhase failed`，菜单留错误行）；「卡出现在双击处」的**几何**（jsdom
 *   不做布局——落点正确性归真机层/刀1 探）；真机可达归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`CanvasView.tsx:370-385`／`createTextNodeApi.ts`
 *      （端点与回执形状）／`AddNodeMenu.tsx`（菜单锚与"等 HTTP 建完再关菜单"）。
 * 有牙：待演练（阴性对照——建卡回执后不 setCanvas ⇒ "上屏"必红）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, waitFor } from "@testing-library/react";
import { installLayoutShim } from "@/canvas/canvasTestkit";
import type { CreateTextNodeFn, CreateTextNodeInput } from "@/canvas/createTextNodeApi";
import type { CanvasFile } from "@/types/canvas";
import { canvasWithGroup, makeCanvasClient, renderCanvasView } from "../helpers/canvasHarness";
import { byAnchor } from "../helpers/anchors";

beforeEach(() => {
  installLayoutShim();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** 建后盘上那份：多一张文本卡 t-new（"服务端建完"的物证）。 */
function canvasWithNewTextNode(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t-new", type: "text", positions: { workflow: { x: 100, y: 100 } }, data: { name: "新卡" } },
    ],
    edges: [],
  };
}

function boot(): { created: CreateTextNodeInput[]; container: HTMLElement } {
  const client = makeCanvasClient(canvasWithGroup());
  const created: CreateTextNodeInput[] = [];
  const createTextNode = vi.fn<CreateTextNodeFn>(async (input) => {
    created.push(input);
    // "服务端建完"：换掉盘上那份 ⇒ 建后重读（controller.load）能看到新卡（照 conflict
    // 测试的 createMediaNode setCanvas 手法）。
    client.setCanvas(canvasWithNewTextNode());
    return { nodeId: "t-new", assetId: "a-new", path: "new.md", contentLength: 1, created: true };
  });
  const { container } = renderCanvasView(client, createTextNode);
  return { created, container };
}

/** 双击画布空白 → 开菜单（坐标照 conflict 测试的 openAndPickMedia 写法）。 */
function openMenu(container: HTMLElement): void {
  fireEvent.dblClick(container.querySelector(".react-flow__pane") as HTMLElement, {
    clientX: 200.4,
    clientY: 150.6,
  });
}

describe("哨兵 C-01 · 新建文本卡", () => {
  it("①③ 双击 → 菜单「文本」⇒ 建后重读、新卡上屏", async () => {
    const { container } = boot();
    openMenu(container);
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="canvas.add-node-menu"]')).not.toBeNull(),
    );
    fireEvent.click(byAnchor("canvas.menu-add-text"));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t-new"]')).not.toBeNull(),
    );
  });

  it("② 请求对：入参 content 非空、position 为整数对（取整闸）", async () => {
    const { created, container } = boot();
    openMenu(container);
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="canvas.add-node-menu"]')).not.toBeNull(),
    );
    fireEvent.click(byAnchor("canvas.menu-add-text"));
    await waitFor(() => expect(created.length).toBeGreaterThan(0));
    const input = created[0];
    expect(input?.content.length ?? 0).toBeGreaterThan(0);
    expect(Number.isInteger(input?.position?.x)).toBe(true);
    expect(Number.isInteger(input?.position?.y)).toBe(true);
  });
});
