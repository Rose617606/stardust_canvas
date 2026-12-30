/** `GroupToolbar` 的单测。
 *
 * ① 不可见时不渲染（`visible=false` 连教练卡也不出）；
 * ② 可见时：分组钮在，且教练卡随后浮出（体验条 #5 的接线面，延迟取 500ms）；
 * ③ **P-291「跑这一组」入口**（2026-10-27）：钮在、点击回调走、在途/不可点两档禁用。
 *    执行链与提示不在这件里（本组件只做入口）——那两格由 `CanvasView.group.test.tsx`
 *    的集成测钉（真 React Flow 选中 → 建组/认组 → 落盘 → executeGroup → 提示）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { fireEvent } from "@testing-library/dom";
import { GroupToolbar, type GroupToolbarProps } from "./GroupToolbar";
import { GROUP_COACH_MARK_TITLE } from "./GroupCoachMark";
import type { CanvasMenuActionState } from "./canvasMenuState";

const ENABLED_GROUP_ACTION: CanvasMenuActionState = {
  enabled: true,
  reason: "把选中的 2 个以上节点收进一组（Ctrl+点击或框选都能多选）",
};

afterEach(() => {
  cleanup();
  localStorage.clear();
});

function runButton(): HTMLButtonElement | null {
  return document.querySelector('[data-action-ui-id="canvas.execute-group-button"]');
}

function renderToolbar(props: Partial<GroupToolbarProps> = {}): void {
  render(
    <GroupToolbar
      visible
      groupAction={ENABLED_GROUP_ACTION}
      onGroup={vi.fn()}
      runDisabledReason={null}
      running={false}
      onRun={vi.fn()}
      {...props}
    />,
  );
}

describe("GroupToolbar", () => {
  it("visible=false：什么都不画（教练卡与「跑这一组」都不挂）", () => {
    localStorage.clear();
    const { container } = render(
      <GroupToolbar
        visible={false}
        groupAction={ENABLED_GROUP_ACTION}
        onGroup={vi.fn()}
        runDisabledReason={null}
        running={false}
        onRun={vi.fn()}
      />,
    );

    expect(container.querySelector('[data-action-ui-id="canvas.group-button"]')).toBeNull();
    expect(runButton()).toBeNull();
    expect(screen.queryByText(GROUP_COACH_MARK_TITLE)).not.toBeInTheDocument();
  });

  it("visible=true：分组按钮在，教练卡随后浮出（#5 的接线面）", async () => {
    localStorage.clear();
    const { container } = render(
      <GroupToolbar
        visible
        groupAction={ENABLED_GROUP_ACTION}
        onGroup={vi.fn()}
        runDisabledReason={null}
        running={false}
        onRun={vi.fn()}
      />,
    );

    expect(container.querySelector('[data-action-ui-id="canvas.group-button"]')).not.toBeNull();
    expect(await screen.findByText(GROUP_COACH_MARK_TITLE, {}, { timeout: 1500 })).toBeInTheDocument();
  });

  it("「跑这一组」在，且点了就走 onRun（执行链在 CanvasView，不在本件）", () => {
    const onRun = vi.fn();
    renderToolbar({ onRun });

    const button = runButton();
    expect(button).not.toBeNull();
    expect(button).toHaveTextContent("跑这一组");
    expect(button?.disabled).toBe(false);

    fireEvent.click(button!);
    expect(onRun).toHaveBeenCalledTimes(1);
  });

  it("在途：钮转「正在开跑…」并禁用，点了不再发第二次", () => {
    const onRun = vi.fn();
    renderToolbar({ onRun, running: true });

    const button = runButton();
    expect(button).toHaveTextContent("正在开跑…");
    expect(button?.disabled).toBe(true);
    expect(button).toHaveAttribute("aria-busy", "true");

    fireEvent.click(button!);
    expect(onRun).not.toHaveBeenCalled();
  });

  it("不可点（多个组/画布没读完）：钮禁用，点了也不走 onRun", () => {
    const onRun = vi.fn();
    renderToolbar({ onRun, runDisabledReason: "选中里有多个组：一次只能跑一个组" });

    const button = runButton();
    expect(button?.disabled).toBe(true);
    fireEvent.click(button!);
    expect(onRun).not.toHaveBeenCalled();
  });

  it("建组钮不可点：disabled 且原因**看得见**（不只挂在悬停上），点了不走 onGroup", () => {
    const onGroup = vi.fn();
    const reason = "选中的节点都已在组里，不能再建组。";
    renderToolbar({ onGroup, groupAction: { enabled: false, reason } });

    const groupButton = document.querySelector<HTMLButtonElement>(
      '[data-action-ui-id="canvas.group-button"]',
    );
    expect(groupButton?.disabled).toBe(true);
    expect(groupButton).toHaveAttribute("title", reason);
    expect(screen.getByTestId("canvas-group-disabled-reason")).toHaveTextContent(reason);
    fireEvent.click(groupButton!);
    expect(onGroup).not.toHaveBeenCalled();
  });

  it("P-409：钮名＝「建组」（不与右键菜单同名），说明写清与框选的关系", () => {
    renderToolbar();

    const groupButton = document.querySelector<HTMLButtonElement>(
      '[data-action-ui-id="canvas.group-button"]',
    );
    expect(groupButton).not.toBeNull();
    expect(groupButton).toHaveTextContent("建组");
    expect(groupButton?.textContent).not.toBe("分组");
    expect(groupButton).toHaveAttribute(
      "title",
      "把选中的 2 个以上节点收进一组（Ctrl+点击或框选都能多选）",
    );
  });
});
