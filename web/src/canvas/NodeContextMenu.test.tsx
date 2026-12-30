/** P-409（2026-11-04）：右键**节点**菜单。
 *
 * 用户现场：工具条和这张菜单原来都叫「分组」，两个入口同名；且这张菜单
 * 实际作用于**当前选中的节点集**（不是只对右键的那一个），名字与灰态都没说清。
 *
 * 本文件钉：
 * ① 条目名说清作用范围＝「选中的节点」，与工具条的「建组」不再同名；
 * ② 不可点时给出**看得见**的原因（多选手法写进句子里：Ctrl+点击 / 框选）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { NodeContextMenu } from "./NodeContextMenu";
import type { CanvasMenuActionState } from "./canvasMenuState";

afterEach(cleanup);

const NOT_IN_SELECTION_HINT =
  "右键的节点不在选中范围里：先多选 2 个以上节点（Ctrl+点击或框选），再右键其中任意一个。";

function renderMenu(action: CanvasMenuActionState = { enabled: true, reason: "把当前选中的节点收进一组。" }): void {
  render(
    <NodeContextMenu
      position={{ x: 80, y: 60 }}
      action={action}
      onGroup={vi.fn()}
      onClose={vi.fn()}
    />,
  );
}

describe("NodeContextMenu · 建组入口语义（P-409）", () => {
  it("可点：条目名说清作用于「选中的节点」，不再和工具条同名", async () => {
    renderMenu();

    const item = await screen.findByTestId("canvas-group-from-menu");
    expect(item).toHaveTextContent("把选中的节点收进一组");
    expect(item.textContent).not.toBe("分组");
    expect(item).toHaveAttribute("title", "把当前选中的节点收进一组。");
  });

  it("不可点：**只显示**调用方给的 reason（不自己判断），且这句人话看得见", async () => {
    renderMenu({ enabled: false, reason: NOT_IN_SELECTION_HINT });

    const item = await screen.findByTestId("canvas-group-from-menu");
    expect(item).toBeDisabled();
    expect(item).toHaveAttribute("title", NOT_IN_SELECTION_HINT);
    expect(screen.getByTestId("canvas-group-from-menu-hint")).toHaveTextContent(
      "右键的节点不在选中范围里",
    );
    expect(screen.getByTestId("canvas-group-from-menu-hint")).toHaveTextContent("框选");
  });

  it("判据与显示解耦：换成另一句 reason 也照原样上屏（本件不自己判断）", async () => {
    renderMenu({ enabled: false, reason: "外部算好的原因 A" });

    expect(await screen.findByTestId("canvas-group-from-menu")).toHaveAttribute(
      "title",
      "外部算好的原因 A",
    );
    expect(screen.getByTestId("canvas-group-from-menu-hint")).toHaveTextContent(
      "外部算好的原因 A",
    );
  });
});
