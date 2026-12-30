/** 跨层焦点通道（`search/canvasFocusChannel.ts`）的行为契约。
 *
 * 钉三件事：
 * 1. **挂起槽不丢请求**——非工作台页点搜索结果时，事件早于画布挂载；
 *    收件方挂载那一刻要把最新一条消费掉。
 * 2. **实时请求照常送达**——画布已经挂着时，事件当场转给 `useCanvasFocus`；
 *    并且槽要清掉，下次挂载不许把旧请求重放一遍。
 * 3. **外部输入先验再收**——空 id / 非字符串不派发、不转交（不静默，留 console）。
 *
 * 与 `shell/supportPanelChannel.test.tsx` 同一套测法（同一形状的第二个消费者）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render } from "@testing-library/react";

import {
  CANVAS_FOCUS_EVENT,
  consumePendingCanvasFocus,
  requestCanvasNodeFocus,
  useCanvasFocusRequests,
} from "./canvasFocusChannel";

function FocusProbe({ onRequest }: { readonly onRequest: (nodeId: string) => void }): null {
  useCanvasFocusRequests(onRequest);
  return null;
}

afterEach(() => {
  cleanup();
  consumePendingCanvasFocus();
  vi.restoreAllMocks();
});

describe("canvasFocusChannel", () => {
  it("事件早于挂载：请求进挂起槽，收件方挂载时消费（导航后画布才挂的那条路）", () => {
    const onRequest = vi.fn();
    requestCanvasNodeFocus("n-beta");
    expect(onRequest).not.toHaveBeenCalled();

    render(<FocusProbe onRequest={onRequest} />);

    expect(onRequest).toHaveBeenCalledTimes(1);
    expect(onRequest).toHaveBeenCalledWith("n-beta");
    // 消费过即清槽：再挂一次不许重放。
    cleanup();
    render(<FocusProbe onRequest={onRequest} />);
    expect(onRequest).toHaveBeenCalledTimes(1);
  });

  it("后到覆盖先到：挂起槽只留最新一条（连点两条结果，只有最后一条算数）", () => {
    const onRequest = vi.fn();
    requestCanvasNodeFocus("n-alpha");
    requestCanvasNodeFocus("n-beta");

    render(<FocusProbe onRequest={onRequest} />);

    expect(onRequest).toHaveBeenCalledTimes(1);
    expect(onRequest).toHaveBeenCalledWith("n-beta");
  });

  it("画布已挂着：实时事件当场送达，并清掉挂起槽（下次挂载不重放）", () => {
    const onRequest = vi.fn();
    render(<FocusProbe onRequest={onRequest} />);

    requestCanvasNodeFocus("n-beta");

    expect(onRequest).toHaveBeenCalledTimes(1);
    expect(onRequest).toHaveBeenCalledWith("n-beta");
    expect(consumePendingCanvasFocus()).toBeNull();
  });

  it("外部输入先验再收：空的 / 非字符串的明细不派发、不转交，且不静默", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const onRequest = vi.fn();
    render(<FocusProbe onRequest={onRequest} />);

    // 派发侧：空 id 直接拒绝（连事件都不发），并留一条 console.error。
    requestCanvasNodeFocus("");
    expect(consumePendingCanvasFocus()).toBeNull();

    // 收听侧：任何脚本都能派同名事件——明细坏掉时要说一声，不许静默吞。
    window.dispatchEvent(new CustomEvent(CANVAS_FOCUS_EVENT, { detail: 42 }));

    expect(onRequest).not.toHaveBeenCalled();
    // 两处都出声：派发侧那条（空 id）＋ 收听侧那条（坏明细）。
    expect(errorSpy).toHaveBeenCalledTimes(2);
  });
});
