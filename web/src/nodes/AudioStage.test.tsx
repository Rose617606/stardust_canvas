/** 音频舞台（`AudioStage`）的**空白卡**结构契约（2026-10-30 用户复核）。
 *
 * 用户原话：「空白音频卡的波形占位上那句『还没有音频，选择文件或生成语音。』压在波形
 * 中间——挪到波形下方或叠一层底色，别和波形糊在一起。」
 *
 * 本件钉两条：
 * 1. 占位波形＋禁用播放钮＋下一步提示三件都在；
 * 2. 提示不是裸字压在波形条上——它有实底（`bg-card`）与描边（`border`），
 *    且在 DOM 顺序上排在波形之后（播放钮 z-10 盖在底条之上）。
 */

import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { AudioStage } from "./AudioStage";

afterEach(cleanup);

describe("AudioStage：空白音频卡", () => {
  it("占位波形＋禁用播放钮＋提示有实底/描边，不裸压在波形上", () => {
    render(<AudioStage path="" variant="card" />);
    const waveform = screen.getByTestId("media-node-waveform-placeholder");
    const hint = screen.getByTestId("media-node-audio-empty-hint");
    const toggle = screen.getByTestId("media-node-audio-toggle");

    expect(waveform).toBeInTheDocument();
    expect(hint.textContent).toContain("还没有音频，选择文件或生成语音。");
    expect(toggle).toBeDisabled();
    // DOM 顺序：提示排在波形之后（不是压在中线的裸字）。
    expect(
      waveform.compareDocumentPosition(hint) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(hint.className).toContain("bg-card");
    expect(hint.className).toContain("border");
    expect(hint.className).toContain("pointer-events-none");
  });

  it("详情窗变体同款（testid 带 -detail 后缀，提示也有实底）", () => {
    render(<AudioStage path="" variant="detail" />);
    expect(screen.getByTestId("media-node-waveform-placeholder")).toBeInTheDocument();
    const hint = screen.getByTestId("media-node-audio-empty-hint-detail");
    expect(hint.textContent).toContain("还没有音频");
    expect(hint.className).toContain("bg-card");
    expect(screen.getByTestId("media-node-audio-toggle-detail")).toBeDisabled();
  });
});
