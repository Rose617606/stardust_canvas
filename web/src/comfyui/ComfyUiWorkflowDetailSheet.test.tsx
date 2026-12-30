/** 详情抽屉直连契约（P-331/P-333）：**不经过 ComfyUiLibraryPanel** 的浮层焦点/外部点击分支。
 *
 * Why 直接渲染本件：`ComfyUiLibraryPanel.test.tsx` 只从面板路径间接覆盖
 * `suspendOutsideDismiss` 与 `onDelete(row, trigger)`；本文件把 ComfyUiWorkflowDetailSheet
 * 当独立组件，钉住三个行为：
 * 1. 抽屉删除钮把**自己**作为 trigger 交给宿主（P-333 的焦点归还锚）；
 * 2. `suspendOutsideDismiss=true` 时，点抽屉外**不**触发 onClose（面板级浮层在屏）；
 * 3. 点另一个 `role=dialog`（面板级浮层）时，即使 suspend 已翻回 false 也不关抽屉；
 *    点真正的抽屉外（body）才关。
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { ComfyUiWorkflowDetailSheet } from "./ComfyUiWorkflowDetailSheet";
import type {
  ComfyUiDetailActions,
  ComfyUiErrorNotice,
} from "./ComfyUiWorkflowDetailSheet";
import type { ComfyUiWorkflowRow } from "./comfyuiLibraryConstants";

const ROW: ComfyUiWorkflowRow = {
  id: "h3_t2v",
  name: "h3_t2v",
  title: "H3 文生视频",
  source: "user",
  node_count: 12,
  node_types: ["KSampler"],
  agent_enabled: true,
};

function actions(): ComfyUiDetailActions {
  return {
    onEdit: vi.fn(),
    onDelete: vi.fn(),
    onOpenInComfyUi: vi.fn(),
    exportHref: vi.fn(() => "/api/export"),
  };
}

function sheetElement(options: {
  readonly actions?: ComfyUiDetailActions;
  readonly suspendOutsideDismiss?: boolean;
  readonly onClose?: () => void;
  readonly error?: ComfyUiErrorNotice | null;
} = {}) {
  return (
    <ComfyUiWorkflowDetailSheet
      row={ROW}
      profileState={undefined}
      modelStatus={null}
      environment={null}
      error={options.error}
      suspendOutsideDismiss={options.suspendOutsideDismiss}
      actions={options.actions ?? actions()}
      onClose={options.onClose ?? vi.fn()}
    />
  );
}

function renderSheet(options: {
  readonly actions?: ComfyUiDetailActions;
  readonly suspendOutsideDismiss?: boolean;
  readonly onClose?: () => void;
  readonly error?: ComfyUiErrorNotice | null;
} = {}) {
  return render(sheetElement(options));
}

afterEach(cleanup);

/** Radix 的 pointerdown 监听挂在 effect 后的 setTimeout(0) 上；不等这一拍会「测不到」。 */
async function settlePointerOutsideListener() {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

describe("ComfyUiWorkflowDetailSheet · P-331/P-333 浮层边界", () => {
  it("抽屉删除钮把自身作为 trigger 交给 onDelete（焦点归还锚）", () => {
    const act = actions();
    renderSheet({ actions: act });
    const trigger = screen.getByTestId("comfyui-library-detail-delete");
    fireEvent.click(trigger);
    expect(act.onDelete).toHaveBeenCalledWith(ROW, trigger);
  });

  it("suspendOutsideDismiss 翻转时，点抽屉外的结果跟着翻转（正控 + 反控）", async () => {
    const suspendedClose = vi.fn();
    renderSheet({ suspendOutsideDismiss: true, onClose: suspendedClose });
    await settlePointerOutsideListener();
    fireEvent.pointerDown(document.body, { bubbles: true });
    fireEvent.click(document.body, { bubbles: true });
    expect(suspendedClose).not.toHaveBeenCalled();
    cleanup();

    const activeClose = vi.fn();
    renderSheet({ suspendOutsideDismiss: false, onClose: activeClose });
    await settlePointerOutsideListener();
    fireEvent.pointerDown(document.body, { bubbles: true });
    fireEvent.click(document.body, { bubbles: true });
    expect(activeClose).toHaveBeenCalledTimes(1);
  });

  it("悬停浮层已翻回 false 时，点另一个 role=dialog 不触发 onClose；点真正抽屉外才触发", async () => {
    const onClose = vi.fn();
    renderSheet({ suspendOutsideDismiss: false, onClose });
    await settlePointerOutsideListener();

    const panelDialog = document.createElement("div");
    panelDialog.setAttribute("role", "dialog");
    panelDialog.setAttribute("data-testid", "comfyui-library-delete-dialog");
    document.body.appendChild(panelDialog);
    fireEvent.pointerDown(panelDialog, { bubbles: true });
    fireEvent.click(panelDialog, { bubbles: true });
    expect(onClose).not.toHaveBeenCalled();
    panelDialog.remove();

    const outside = document.createElement("div");
    document.body.appendChild(outside);
    fireEvent.pointerDown(outside, { bubbles: true });
    fireEvent.click(outside, { bubbles: true });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("ComfyUiWorkflowDetailSheet · 2026-10-30 改版钉子", () => {
  it("★ Agent 是状态行，不是开关／按钮", () => {
    renderSheet();
    expect(screen.getByTestId("comfyui-library-detail-agent-status").textContent).toBe(
      "Agent 默认可用",
    );
    expect(screen.queryByTestId("comfyui-library-detail-agent-toggle")).toBeNull();
    expect(screen.queryByRole("switch")).toBeNull();
  });

  it("★ 旧数据关闭 Agent：如实说当前不可用，但仍不给开关", () => {
    render(
      <ComfyUiWorkflowDetailSheet
        row={{ ...ROW, agent_enabled: false }}
        profileState={undefined}
        modelStatus={null}
        environment={null}
        actions={actions()}
        onClose={vi.fn()}
      />,
    );
    expect(screen.getByTestId("comfyui-library-detail-agent-status").textContent).toContain(
      "当前不可用",
    );
    expect(screen.queryByRole("switch")).toBeNull();
  });

  it("★ 「检查能不能跑」不再是按钮（诊断自动跑，不设手动入口）", () => {
    renderSheet();
    expect(screen.queryByTestId("comfyui-library-detail-preflight")).toBeNull();
    expect(screen.queryByRole("button", { name: "检查能不能跑" })).toBeNull();
  });

  it("★ 主操作「在 ComfyUI 编辑」把行与焦点锚交给宿主（打开 ComfyUI 前端）", () => {
    const act = actions();
    renderSheet({ actions: act });
    const open = screen.getByTestId("comfyui-library-detail-open-in-comfyui");
    expect(open.textContent).toBe("在 ComfyUI 编辑");
    fireEvent.click(open);
    expect(act.onOpenInComfyUi).toHaveBeenCalledWith(ROW, open);
  });
});

describe("ComfyUiWorkflowDetailSheet · P-477 错误行整条换", () => {
  it("error 带裸链 ⇒ 文案旁有可点链接；换成不带裸链的 error ⇒ 链接随文案一起消失", () => {
    const { rerender } = renderSheet({
      error: {
        text: "浏览器拦住了新窗口——允许弹窗后再点一次「在 ComfyUI 编辑」。",
        fallbackHref: "http://127.0.0.1:18188",
      },
    });
    const link = screen.getByTestId("comfyui-library-editor-fallback-link");
    expect(link.getAttribute("href")).toBe("http://127.0.0.1:18188");
    expect(link.textContent).toBe("直接打开 ComfyUI");
    expect(screen.getByTestId("comfyui-library-error").textContent).toContain(
      "浏览器拦住了新窗口",
    );

    rerender(
      sheetElement({
        error: { text: "保存失败：metadata write failed", fallbackHref: null },
      }),
    );
    expect(screen.getByTestId("comfyui-library-error").textContent).toContain("保存失败");
    expect(screen.queryByTestId("comfyui-library-editor-fallback-link")).toBeNull();
  });
});
