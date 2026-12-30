/** 「帮助与支持」小节的行为契约（P-310「聚帮助文档」）。
 *
 * 钉两件事：
 * ① 使用说明/更新日志各有一颗**真动作**钮（不是摆设）；
 * ② 两钮走壳层已有的 `requestSupportPanel` 通道——不新造第二套面板开关。
 *
 * ★ 面板本体归 `help/*` 自己的用例；本件只证「点了之后请求真的发出去了」。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { SUPPORT_PANEL_EVENT, type SupportPanelId } from "../supportPanelChannel";
import { PreferencesHelpSection } from "./PreferencesHelpSection";

let received: SupportPanelId[] = [];
const listener = (event: Event): void => {
  received.push((event as CustomEvent<SupportPanelId>).detail);
};

beforeEach(() => {
  received = [];
  window.addEventListener(SUPPORT_PANEL_EVENT, listener);
});

afterEach(() => {
  cleanup();
  window.removeEventListener(SUPPORT_PANEL_EVENT, listener);
  vi.restoreAllMocks();
});

describe("PreferencesHelpSection", () => {
  it("点「打开使用说明」⇒ 派 help 请求", () => {
    render(<PreferencesHelpSection />);
    fireEvent.click(screen.getByTestId("preferences-help-open"));
    expect(received).toEqual(["help"]);
  });

  it("点「打开更新日志」⇒ 派 changelog 请求", () => {
    render(<PreferencesHelpSection />);
    fireEvent.click(screen.getByTestId("preferences-help-changelog"));
    expect(received).toEqual(["changelog"]);
  });

  it("说明里点明诊断包在哪（不造第二颗入口）", () => {
    render(<PreferencesHelpSection />);
    expect(screen.getByTestId("preferences-help-panel").textContent ?? "").toContain("诊断包");
  });
});
