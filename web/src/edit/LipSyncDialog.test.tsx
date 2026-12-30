/** 对口型对话框（P-304 节点形态的 prompt 输入）—— 单元测。
 *
 * 钉的是对话框自己那一层：受控输入、**可空提交**（留空＝引擎默认，P-318 口径——
 * 不发键是 `buildLipSyncCardBody` 的事，对话框只管把 trim 过的字交出去）、
 * 提交中禁用提交钮、服务端失败原话上屏（role=alert，对话框不关）。
 * 形制照 `LayerDecomposeDialog`（P-318 先例），宿主在 `MediaNode` 的视频编辑块。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import {
  LIPSYNC_CLOUD_NOTICE_TESTID,
  LIPSYNC_DIALOG_TESTID,
  LIPSYNC_INPUT_TESTID,
  LipSyncDialog,
} from "./LipSyncDialog";

afterEach(cleanup);

describe("LipSyncDialog", () => {
  it("★ 提交前就有「需云端」前置提示（修单 §二.1，不靠点完 500）", () => {
    render(<LipSyncDialog running={false} error={null} onConfirm={() => {}} onCancel={() => {}} />);
    const notice = screen.getByTestId(LIPSYNC_CLOUD_NOTICE_TESTID);
    expect(notice.textContent).toContain("需要云端版本");
    expect(notice.textContent).toContain("本机版提交会失败");
    // 提示必须在输入框之前（用户先读到，再决定要不要提交）。
    const input = screen.getByTestId(LIPSYNC_INPUT_TESTID);
    expect(
      notice.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("提示词标签＋占位上屏（与成片台面板 P-318 那格同词，迁移不改口）", () => {
    render(<LipSyncDialog running={false} error={null} onConfirm={() => {}} onCancel={() => {}} />);
    expect(screen.getByTestId(LIPSYNC_DIALOG_TESTID).getAttribute("role")).toBe("dialog");
    expect(screen.getByTestId(LIPSYNC_INPUT_TESTID)).not.toBeNull();
    expect(screen.getByText("提示词（可留空）")).not.toBeNull();
  });

  it("确认把 trim 过的提示词交给宿主；纯空白交空串（空串不发键在体那一层管）", () => {
    const onConfirm = vi.fn();
    render(
      <LipSyncDialog running={false} error={null} onConfirm={onConfirm} onCancel={() => {}} />,
    );
    fireEvent.change(screen.getByTestId(LIPSYNC_INPUT_TESTID), {
      target: { value: "  说这句话时看向镜头  " },
    });
    fireEvent.click(screen.getByTestId("lipsync-submit"));
    expect(onConfirm).toHaveBeenCalledWith("说这句话时看向镜头");

    fireEvent.change(screen.getByTestId(LIPSYNC_INPUT_TESTID), { target: { value: "   " } });
    fireEvent.click(screen.getByTestId("lipsync-submit"));
    expect(onConfirm).toHaveBeenLastCalledWith("");
  });

  it("取消交还宿主；提交中提交钮禁用、取消仍可用", () => {
    const onCancel = vi.fn();
    const { rerender } = render(
      <LipSyncDialog running={false} error={null} onConfirm={() => {}} onCancel={onCancel} />,
    );
    fireEvent.click(screen.getByTestId("lipsync-cancel"));
    expect(onCancel).toHaveBeenCalledTimes(1);

    rerender(
      <LipSyncDialog running error={null} onConfirm={() => {}} onCancel={onCancel} />,
    );
    const submit = screen.getByTestId("lipsync-submit") as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.click(submit);
    expect(screen.getByTestId("lipsync-cancel")).not.toBeNull();
  });

  it("服务端失败原话上屏（role=alert），输入保留", () => {
    render(
      <LipSyncDialog
        running={false}
        error="对口型需要云端版本"
        onConfirm={() => {}}
        onCancel={() => {}}
      />,
    );
    fireEvent.change(screen.getByTestId(LIPSYNC_INPUT_TESTID), {
      target: { value: "看向镜头" },
    });
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toBe("对口型需要云端版本");
    expect((screen.getByTestId(LIPSYNC_INPUT_TESTID) as HTMLTextAreaElement).value).toBe(
      "看向镜头",
    );
  });
});
