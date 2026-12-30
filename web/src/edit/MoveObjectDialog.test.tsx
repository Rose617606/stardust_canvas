/** 移物对话框（2026-10-19 定稿：单图＋位置描述）——单元测。
 *
 * 钉的是**这一层自己**能挡的那几格：空／纯空白、超长、提交中禁用、
 * 服务端失败原话上屏、取消。体构造在 `mediaEditOps.test.ts`；
 * 卡片接线（点开／成功落卡）在 `nodes/MediaNode.edit.test.tsx`。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import {
  MOVE_OBJECT_DIALOG_TESTID,
  MOVE_OBJECT_EMPTY_PROMPT_ERROR,
  MOVE_OBJECT_INPUT_TESTID,
  MOVE_OBJECT_SUBMIT_TESTID,
  MOVE_OBJECT_TOO_LONG_ERROR,
  MoveObjectDialog,
} from "./MoveObjectDialog";
import { MOVE_OBJECT_PROMPT_MAX_LENGTH } from "./mediaEditApi";

afterEach(cleanup);

function setup(overrides: Partial<Parameters<typeof MoveObjectDialog>[0]> = {}) {
  const onConfirm = vi.fn();
  const onCancel = vi.fn();
  const rendered = render(
    <MoveObjectDialog
      running={false}
      error={null}
      onConfirm={onConfirm}
      onCancel={onCancel}
      {...overrides}
    />,
  );
  const input = rendered.container.querySelector(
    `[data-testid="${MOVE_OBJECT_INPUT_TESTID}"]`,
  ) as HTMLTextAreaElement;
  const submit = rendered.container.querySelector(
    `[data-testid="${MOVE_OBJECT_SUBMIT_TESTID}"]`,
  ) as HTMLButtonElement;
  const cancel = rendered.container.querySelector(
    '[data-testid="move-object-cancel"]',
  ) as HTMLButtonElement;
  const error = rendered.container.querySelector(
    '[data-testid="move-object-error"]',
  ) as HTMLElement | null;
  return { ...rendered, onConfirm, onCancel, input, submit, cancel, error };
}

describe("MoveObjectDialog：位置描述那一格", () => {
  it("★ 对话框、标签、占位文案与三个 testid 都在", () => {
    const { container, input } = setup();
    expect(container.querySelector(`[data-testid="${MOVE_OBJECT_DIALOG_TESTID}"]`)).not.toBeNull();
    expect(container.textContent).toContain("位置描述");
    expect(input.placeholder).toBe("例如：把画面里的红方块移到右上角");
    expect(container.querySelector('[data-testid="move-object-submit"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="move-object-cancel"]')).not.toBeNull();
    expect(container.textContent).toContain("取消");
  });

  it("★ 空／纯空白 ⇒ 内联报错、**不调** onConfirm、输入保留", () => {
    const { container, input, submit, onConfirm } = setup();

    fireEvent.click(submit);
    // 错误节点是**这次渲染新挂的**——不能在点击前先取（那时它还不存在）。
    const emptyError = container.querySelector(
      '[data-testid="move-object-error"]',
    );
    expect(emptyError?.textContent).toBe(MOVE_OBJECT_EMPTY_PROMPT_ERROR);
    expect(emptyError?.getAttribute("role")).toBe("alert");
    expect(input.value).toBe("");

    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.click(submit);
    expect(
      container.querySelector('[data-testid="move-object-error"]')?.textContent,
    ).toBe(MOVE_OBJECT_EMPTY_PROMPT_ERROR);
    expect(input.value).toBe("   ");
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("★ 超长（>500）⇒ 内联报错、**不调** onConfirm、输入保留", () => {
    const { container, input, submit, onConfirm } = setup();
    const longPrompt = "长".repeat(MOVE_OBJECT_PROMPT_MAX_LENGTH + 1);

    fireEvent.change(input, { target: { value: longPrompt } });
    fireEvent.click(submit);

    expect(
      container.querySelector('[data-testid="move-object-error"]')?.textContent,
    ).toBe(MOVE_OBJECT_TOO_LONG_ERROR);
    expect(input.value).toBe(longPrompt);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("★ 500 字符边界放行（≤500）", () => {
    const { input, submit, onConfirm } = setup();
    const prompt = "长".repeat(MOVE_OBJECT_PROMPT_MAX_LENGTH);

    fireEvent.change(input, { target: { value: prompt } });
    fireEvent.click(submit);
    expect(onConfirm).toHaveBeenCalledWith(prompt, "2K");
  });

  it("★ 提交时去掉两端空白", () => {
    const { input, submit, onConfirm } = setup();

    fireEvent.change(input, { target: { value: "  把红方块移到右上角  " } });
    fireEvent.click(submit);
    expect(onConfirm).toHaveBeenCalledWith("把红方块移到右上角", "2K");
  });

  it("★ 分辨率可选 1K/2K/4K，默认 2K，选中值随提交交出", () => {
    const { container, input, submit, onConfirm } = setup();
    const select = container.querySelector(
      '[data-testid="move-object-resolution"]',
    ) as HTMLSelectElement;
    expect(select.value).toBe("2K");
    expect(Array.from(select.options).map((option) => option.value)).toEqual([
      "1K",
      "2K",
      "4K",
    ]);

    fireEvent.change(select, { target: { value: "1K" } });
    fireEvent.change(input, { target: { value: "移到左上角" } });
    fireEvent.click(submit);
    expect(onConfirm).toHaveBeenCalledWith("移到左上角", "1K");
  });

  it("★ 提交中：提交钮禁用（重入闸在卡片层，浮层这一格也不给第二下）", () => {
    const { submit, cancel } = setup({ running: true });
    expect(submit.disabled).toBe(true);
    expect(cancel.disabled).toBe(false);
  });

  it("★ 服务端失败：external error 原话上屏（与本地错共用同一格）", () => {
    const { error } = setup({ error: "移动对象失败：位置描述与画面不符。" });
    expect(error?.textContent).toBe("移动对象失败：位置描述与画面不符。");
  });

  it("★ 取消 ⇒ 只调 onCancel", () => {
    const { cancel, onCancel, onConfirm } = setup();
    fireEvent.click(cancel);
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
  });
});

// ── U8：焦点陷阱（P2；产品已实现，按普通 it 钉行为）────────────────────
// 判据按行业默认：打开即聚焦输入、Tab 不逃出 dialog、Escape 关闭并把焦点还给触发器。

function FocusHarness({ onCancel }: { onCancel: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button data-testid="focus-trigger" onClick={() => setOpen(true)}>
        打开
      </button>
      {open ? (
        <MoveObjectDialog
          running={false}
          error={null}
          onConfirm={vi.fn()}
          onCancel={() => {
            onCancel();
            setOpen(false);
          }}
        />
      ) : null}
    </>
  );
}

describe("MoveObjectDialog：U8 焦点管理", () => {
  it("初始焦点在位置描述输入", () => {
    const { input } = setup();
    expect(document.activeElement).toBe(input);
  });

  it("焦点在最后一个控件时按 Tab 不逃出对话框，回到输入", () => {
    const { input, submit } = setup();
    submit.focus();
    const notPrevented = fireEvent.keyDown(submit, { key: "Tab", code: "Tab" });
    expect(notPrevented).toBe(false);
    expect(document.activeElement).toBe(input);
  });

  it("Escape 调 onCancel（返还由真宿主/e2e 钉）", () => {
    const onCancel = vi.fn();
    render(<FocusHarness onCancel={onCancel} />);
    fireEvent.click(screen.getByTestId("focus-trigger"));
    const input = screen.getByTestId(MOVE_OBJECT_INPUT_TESTID);

    fireEvent.keyDown(input, { key: "Escape", code: "Escape" });

    // 本件只钉「Escape 要调 onCancel」；焦点返还是真宿主/ e2e 的判据，
    // harness 不自己还焦点（否则转绿只能证明测试壳在还）。
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId(MOVE_OBJECT_DIALOG_TESTID)).toBeNull();
  });
});
