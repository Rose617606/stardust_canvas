/**
 * 哨兵 · B-8「组框不能放大缩小」（★ 钉缺 · 本仓"钉缺哨兵"首例）—— 桩层（vitest ＋ jsdom）
 *
 * 台账：`记录-09` B 类 #8 ／`记录-10`；用户原话：「画布节点都不能放大缩小 大小是固定的，
 * 你搞出组的概念，这个背景板却不能放大 覆盖这一组的节点」。
 * 现状（缺）：`GroupNode.tsx` 头注自陈——「NodeResizer 与九宫格裁切 UI 本版不做
 * （已记录在案）」。
 *
 * ── 钉缺口径（e1 裁定 ④⒜；形态＝本仓首例，写死在此备后例沿用）
 * 断言的是**正确口径**：组节点上存在缩放控制物（即 xyflow `NodeResizer` 的
 * DOM 产物 `.react-flow__resize-control`）。
 * 实现**不用 `it.fails`**——那会把"场景不成立"（组没渲染出来等）也吃成"预期失败"
 * ⇒ 假绿。改用 **outcome 形态**：场景断言照常红；只有"缩放控制有没有"这一段被包成
 * 预期管理——
 *   - 当前缺 ⇒ 绿（钉住"缺"这个事实）；
 *   - **到来信号**＝谁补上组框缩放 ⇒ 该段读到"通" ⇒ `expect(outcome).toBe("缺")` **红**
 *     ⇒ 找 e1 复走、改钉"通"（预期管理摘掉，回归普通断言）。
 * ★ 若修复走**异形机制**（不是 NodeResizer 的 DOM 物），本条仍是绿（判据物没出现）
 *   ——由复走时人工改判；这句写在此防静默。
 *
 * 覆盖面：组节点的"可缩放能力存在性"（DOM 物层面）。
 * 不覆盖面：真拖拽/真布局下的缩放行为（jsdom 不做布局）——归真机层（届时另立）。
 * 依据：《记录-20-auto-哨兵判据对照表》v1；`记录-09` B-8／`记录-10`／`GroupNode.tsx` 头注。
 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, waitFor } from "@testing-library/react";
import { installLayoutShim } from "@/canvas/canvasTestkit";
import { canvasWithGroup, makeCanvasClient, renderCanvasView } from "../helpers/canvasHarness";

beforeEach(() => {
  installLayoutShim();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("B-8 钉缺：组节点当前无缩放控制；补上之日本条变红（复走改钉通）", async () => {
  const client = makeCanvasClient(canvasWithGroup());
  const { container } = renderCanvasView(client);

  // ① 场景成立（普通断言——红就是红，不被预期管理掩盖）：组节点真渲染出来了。
  await waitFor(() =>
    expect(container.querySelector('[data-testid="rf__node-g0"]')).not.toBeNull(),
  );

  // ② 钉缺段：正确口径＝缩放控制物存在。
  let outcome: "缺" | "通";
  try {
    expect(container.querySelector(".react-flow__resize-control")).not.toBeNull();
    outcome = "通";
  } catch {
    outcome = "缺";
  }
  expect(outcome).toBe("缺");
});
