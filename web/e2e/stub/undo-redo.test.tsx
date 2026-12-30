/**
 * 哨兵 · C-21 撤销／重做 —— 桩层（vitest ＋ jsdom）
 *
 * 台账：表B C-21「撤销／重做」；期望「上一步被撤」（菜单口）＋键盘同效。
 * 路线（从入口走）：建一张文本卡（**用户动作**，重读后记撤销条目）→ **右键空白画布** →
 *   面板菜单「撤销」⇒ 新卡消失 → 再开菜单「重做」⇒ 新卡回来；键盘支 Ctrl+Z／Ctrl+Shift+Z 同效。
 *
 * 三断言（桩层形态）：
 *   ① 点得到   —— 右键空白出面板菜单（`canvas.pane-context-menu`）；「撤销」条目
 *                 （`canvas.pane-menu-undo`）／「重做」（`canvas.pane-menu-redo`）在且可点
 *   ② 请求对   —— N/A：本链纯前端（历史栈在**内存快照**里——`useCanvasDocument` 的
 *                 `stepHistory` 走 `history.undo(current)`→`applyHistoryState`，**不重拉**；
 *                 建卡那一发 POST 已由 C-01 钉过，不重复）
 *   ③ 结果可见 —— 撤销 ⇒ `rf__node-t-new` 消失（回到建前态）；重做 ⇒ 回屏；
 *                 键盘 Ctrl+Z／Ctrl+Shift+Z 各一次同效
 *
 * 覆盖面：历史栈主链（建→撤→重做）＋**菜单与键盘两个入口**。
 * 不覆盖面：多步栈的精细顺序（只验单步往返）；「被挡」提示（`history:blocked`→toast 那条）；
 *   真机可达（真布局）归真机层。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`CanvasView.tsx` 的 `runHistoryAction` 与
 *   键盘支（四道守卫：defaultPrevented／可编辑目标／composing／ctrl|meta+z）；
 *   `CanvasPaneMenu.tsx` 的锚点表。
 * 有牙：已演练——★ **每刀单跑，不合并**（同跑只证"至少一刀有效"）：
 *   刀A（it1 内摘「点撤销」）⇒ it1🔴／it2🟢；刀B（it1 内摘「点重做」）⇒ it1🔴／it2🟢；
 *   刀C（**生产侧**摘 `window keydown` 接线，跑完即恢复）⇒ **it2🔴／it1🟢**。
 *   ⇒ 2×2 成立：**it1 被 A、B 各打红一次；it2 被 C 打红一次**——两个测试各有各的牙，
 *   且菜单口／键盘口**反向也互不牵连**（每刀只红它打的那个）。收刀复绿 2/2。
 *   证据＝E 盘《桩层C21-对照-只刀A.txt》《…只刀B.txt》《…只刀C.txt》
 *   《…收刀复绿-四跑后.txt》；《…两刀.txt》只作"两刀同跑"旁证，不作牙证。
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

/** 建后盘上那份：多一张文本卡 t-new（"服务端建完"的物证；同 C-01）。 */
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

function boot(): { container: HTMLElement } {
  const client = makeCanvasClient(canvasWithGroup());
  const createTextNode = vi.fn<CreateTextNodeFn>(async (_input: CreateTextNodeInput) => {
    // "服务端建完"：换掉盘上那份 ⇒ 建后重读能看到新卡（同 C-01 手法）。
    client.setCanvas(canvasWithNewTextNode());
    return { nodeId: "t-new", assetId: "a-new", path: "new.md", contentLength: 1, created: true };
  });
  const { container } = renderCanvasView(client, createTextNode);
  return { container };
}

/** 建一张文本卡并等它上屏（前置；同时种下撤销条目）。 */
async function createCard(container: HTMLElement): Promise<void> {
  fireEvent.dblClick(container.querySelector(".react-flow__pane") as HTMLElement, {
    clientX: 200.4,
    clientY: 150.6,
  });
  await waitFor(() =>
    expect(document.querySelector('[data-action-ui-id="canvas.add-node-menu"]')).not.toBeNull(),
  );
  fireEvent.click(byAnchor("canvas.menu-add-text"));
  await waitFor(() =>
    expect(container.querySelector('[data-testid="rf__node-t-new"]')).not.toBeNull(),
  );
}

/** 右键空白画布 → 面板菜单。 */
function openPaneMenu(container: HTMLElement): void {
  fireEvent.contextMenu(container.querySelector(".react-flow__pane") as HTMLElement, {
    clientX: 100,
    clientY: 100,
  });
}

describe("哨兵 C-21 · 撤销／重做", () => {
  it("①③ 右键「撤销」⇒ 新卡消失；再「重做」⇒ 回来", async () => {
    const { container } = boot();
    await createCard(container);

    openPaneMenu(container);
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="canvas.pane-menu-undo"]')).not.toBeNull(),
    );
    fireEvent.click(byAnchor("canvas.pane-menu-undo"));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t-new"]')).toBeNull(),
    );

    openPaneMenu(container);
    await waitFor(() =>
      expect(document.querySelector('[data-action-ui-id="canvas.pane-menu-redo"]')).not.toBeNull(),
    );
    fireEvent.click(byAnchor("canvas.pane-menu-redo"));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t-new"]')).not.toBeNull(),
    );
  });

  it("③ 键盘：Ctrl+Z 撤销；Ctrl+Shift+Z 重做（window keydown 同款守卫）", async () => {
    const { container } = boot();
    await createCard(container);

    fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t-new"]')).toBeNull(),
    );

    fireEvent.keyDown(window, { key: "z", ctrlKey: true, shiftKey: true });
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t-new"]')).not.toBeNull(),
    );
  });
});
