/** `MediaImportForm` 的单测 —— 纯输入件的五条：占位随支、空输入挡下并出声、非空交上去、
 * 忙时两个按钮都禁用、取消回调。
 *
 * 文案是**我方自建**（这两张表单为自建面——见 `mediaImport.ts` 模块头），期望值取
 * `mediaImport.ts` 里那几个导出常量（改文案会红，逼人来看报告）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MediaImportForm } from "./MediaImportForm";
import {
  MEDIA_IMPORT_CANCEL_LABEL,
  MEDIA_IMPORT_EMPTY_MESSAGE,
  MEDIA_IMPORT_PLACEHOLDERS,
  MEDIA_IMPORT_SUBMIT_LABEL,
} from "./mediaImport";

afterEach(() => {
  cleanup();
});

function renderForm(overrides: Partial<React.ComponentProps<typeof MediaImportForm>> = {}) {
  const onSubmit = vi.fn();
  const onCancel = vi.fn();
  render(
    <MediaImportForm mode="external" busy={false} onSubmit={onSubmit} onCancel={onCancel} {...overrides} />,
  );
  return { onSubmit, onCancel };
}

describe("MediaImportForm", () => {
  it("占位随支（external 与 url 两句不同）", () => {
    const { unmount } = render(
      <MediaImportForm mode="external" busy={false} onSubmit={vi.fn()} onCancel={vi.fn()} />,
    );
    expect(screen.getByPlaceholderText(MEDIA_IMPORT_PLACEHOLDERS.external)).toBeInTheDocument();
    unmount();

    render(<MediaImportForm mode="url" busy={false} onSubmit={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByPlaceholderText(MEDIA_IMPORT_PLACEHOLDERS.url)).toBeInTheDocument();
  });

  it("★ 空输入：不交上去，就地出声（role=alert）；一打字就不吵了", () => {
    const { onSubmit } = renderForm();

    fireEvent.click(screen.getByText(MEDIA_IMPORT_SUBMIT_LABEL));

    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(MEDIA_IMPORT_EMPTY_MESSAGE);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "D:\\a.png" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("非空：把原文交上去（不在这一层解析——解析在 runMediaImport）", () => {
    const { onSubmit } = renderForm();

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "  D:\\a.png \n" } });
    fireEvent.click(screen.getByText(MEDIA_IMPORT_SUBMIT_LABEL));

    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit).toHaveBeenCalledWith("  D:\\a.png \n");
  });

  it("忙：两个按钮都禁用（防连点），提交按钮点了也不动", () => {
    const { onSubmit } = renderForm({ busy: true });

    expect(screen.getByText(MEDIA_IMPORT_SUBMIT_LABEL)).toBeDisabled();
    expect(screen.getByText(MEDIA_IMPORT_CANCEL_LABEL)).toBeDisabled();
    fireEvent.click(screen.getByText(MEDIA_IMPORT_SUBMIT_LABEL));
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("取消：回调一次", () => {
    const { onCancel } = renderForm();
    fireEvent.click(screen.getByText(MEDIA_IMPORT_CANCEL_LABEL));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("★ `<textarea>` 显式选了 `box-border`（真机抓过的溢出：本仓无 preflight）", () => {
    renderForm();

    // jsdom 不做排版 ⇒ 这条只钉「那个类还在」；真读数在真机（量岗报告 T4 行）。
    expect(screen.getByRole("textbox").className.split(/\s+/)).toContain("box-border");
  });
});
