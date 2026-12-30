/**
 * U8：全屏编辑壳的焦点管理（Tab 顺序 / 焦点陷阱 / 返还）。
 *
 * 判据按行业默认：打开后焦点进入对话框；焦点在最后一个控件时按 Tab 回到
 * 第一个控件、不逃到背景页；Escape 关闭后焦点回到触发钮。
 *
 * 现状：壳只做了 Escape 关闭（`useEscapeClose`），没有初始聚焦与焦点陷阱。
 * 两条缺口用 `it.fails` 钉红基线（与 `MoveObjectDialog` 同口径）；焦点返还
 * 由挂载方在 onClose 里做，本文件正面钉住这条已成立的契约。
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useRef, useState } from "react";
import { describe, expect, it } from "vitest";

import { FullscreenShell } from "./FullscreenShell";

function FocusHarness() {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        data-testid="focus-trigger"
        onClick={() => setOpen(true)}
      >
        打开
      </button>
      {open ? (
        <FullscreenShell
          hideClose
          onClose={() => {
            setOpen(false);
            triggerRef.current?.focus();
          }}
        >
          <input data-testid="fullscreen-inside" aria-label="正文" />
          <button type="button" data-testid="fullscreen-last">
            最后一个控件
          </button>
        </FullscreenShell>
      ) : null}
    </>
  );
}

function openHarness(): HTMLElement {
  render(<FocusHarness />);
  const trigger = screen.getByTestId("focus-trigger");
  trigger.focus();
  fireEvent.click(trigger);
  return trigger;
}

describe("FullscreenShell：U8 焦点管理", () => {
  it("打开后初始焦点进入对话框", () => {
    openHarness();

    const dialog = screen.getByRole("dialog");
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it("焦点在最后一个控件时按 Tab 不逃出对话框，回到第一个控件", () => {
    openHarness();
    const last = screen.getByTestId("fullscreen-last");
    const first = screen.getByTestId("fullscreen-inside");
    last.focus();

    const notPrevented = fireEvent.keyDown(last, { key: "Tab", code: "Tab" });

    expect(notPrevented).toBe(false);
    expect(document.activeElement).toBe(first);
  });

  it("Escape 关闭后焦点回到触发钮", async () => {
    const trigger = openHarness();
    const inside = screen.getByTestId("fullscreen-inside");
    inside.focus();

    fireEvent.keyDown(inside, { key: "Escape", code: "Escape" });

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.activeElement).toBe(trigger);
  });
});
