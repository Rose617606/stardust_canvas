/** P-409（2026-11-04）：右键空白画布的「撤销/重做」菜单。
 *
 * 用户现场（E97 §四十一）：「重做」在无历史时只是灰的——看不出它是
 * 「撤销栈前进」还是「重跑生成」，灰态也没有一句为什么。
 *
 * 本文件钉两件事：
 * ① 灰态必须有可读说明（`title` ＋ 菜单里看得见的一行），不是只灰不说话；
 * ② 可点时的说明写**真实语义**（撤销栈前进），不许让用户猜成重跑。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { CanvasPaneMenu } from "./CanvasPaneMenu";
import { resolveCanvasPaneMenuState } from "./canvasMenuState";

afterEach(cleanup);

function renderMenu(overrides: { canUndo?: boolean; canRedo?: boolean } = {}): void {
  render(
    <CanvasPaneMenu
      position={{ x: 120, y: 80 }}
      state={resolveCanvasPaneMenuState({
        canUndo: overrides.canUndo ?? true,
        canRedo: overrides.canRedo ?? true,
      })}
      onUndo={vi.fn()}
      onRedo={vi.fn()}
      onClose={vi.fn()}
    />,
  );
}

describe("CanvasPaneMenu · 撤销/重做语义（P-409）", () => {
  it("重做无历史：灰态带 title，菜单里还有一行看得见的「当前没有可重做的步骤」", async () => {
    renderMenu({ canUndo: true, canRedo: false });

    const redo = await screen.findByTestId("canvas-pane-redo");
    expect(redo).toBeDisabled();
    expect(redo).toHaveAttribute("title", "当前没有可重做的步骤");
    expect(screen.getByTestId("canvas-pane-redo-empty-hint")).toHaveTextContent(
      "当前没有可重做的步骤",
    );
  });

  it("重做可点：说明写的是撤销栈前进，不是重跑生成", async () => {
    renderMenu({ canUndo: true, canRedo: true });

    const redo = await screen.findByTestId("canvas-pane-redo");
    expect(redo).not.toBeDisabled();
    expect(redo).toHaveAttribute("title", "把刚才撤销的那一步再做一遍");
  });

  it("撤销无历史：同样给 title 与可见说明", async () => {
    renderMenu({ canUndo: false, canRedo: true });

    const undo = await screen.findByTestId("canvas-pane-undo");
    expect(undo).toBeDisabled();
    expect(undo).toHaveAttribute("title", "当前没有可撤销的步骤");
    expect(screen.getByTestId("canvas-pane-undo-empty-hint")).toHaveTextContent(
      "当前没有可撤销的步骤",
    );
  });
});
