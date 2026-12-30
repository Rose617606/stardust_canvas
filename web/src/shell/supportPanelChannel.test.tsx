/** 支持面板通道的行为契约（搜索包 S1 件一）。
 *
 * 钉三件事：① 派发的面板名**原样**落到监听口（两条都走得到）；② 明细不是面板名
 * （别处手滑的 `CustomEvent`）⇒ **不叫监听、也不静默**（控制台有明确一句）；
 * ③ 卸载即摘监听（组件没了还响应＝幽灵）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render } from "@testing-library/react";
import {
  SUPPORT_PANEL_EVENT,
  requestSupportPanel,
  useSupportPanelRequests,
  type SupportPanelId,
} from "./supportPanelChannel";

/** 探针：只把 hook 挂上（通道是 hook 与派发口，不需要真面板参与）。 */
function Probe({ onRequest }: { onRequest: (panel: SupportPanelId) => void }): null {
  useSupportPanelRequests(onRequest);
  return null;
}

describe("supportPanelChannel", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("派发的面板名原样落到监听口上（changelog / help 两条都走得到）", () => {
    const onRequest = vi.fn();
    render(<Probe onRequest={onRequest} />);

    requestSupportPanel("changelog");
    requestSupportPanel("help");

    expect(onRequest.mock.calls.map((call) => call[0])).toEqual(["changelog", "help"]);
  });

  it("明细不是面板名 ⇒ 不叫监听，且明确报错（不静默——静默吞掉＝点了没反应还得查半天）", () => {
    const onRequest = vi.fn();
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(<Probe onRequest={onRequest} />);

    window.dispatchEvent(new CustomEvent(SUPPORT_PANEL_EVENT, { detail: "settings" }));

    expect(onRequest).not.toHaveBeenCalled();
    expect(errorSpy).toHaveBeenCalled();
  });

  it("卸载后不再听（监听真的摘掉了）", () => {
    const onRequest = vi.fn();
    const { unmount } = render(<Probe onRequest={onRequest} />);

    unmount();
    requestSupportPanel("help");

    expect(onRequest).not.toHaveBeenCalled();
  });
});
