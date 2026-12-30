/** 首页「快捷开始」跨层通道的契约（UX-07）。
 *
 * 钉四件事：
 * ① 请求写进挂起槽 + 派事件（画布在听时当场收）；
 * ② 画布挂载时消费挂起槽——**事件早于监听者的那一跳不丢**（首页导航后才挂画布）；
 * ③ 挂载消费只算一次（消费后槽清空，重挂不重放）；
 * ④ 外部输入先验：非四种 kind 的 detail 拒收、不静默（console.warn）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";

import {
  HOME_QUICK_START_EVENT,
  consumeHomeQuickStart,
  requestHomeQuickStart,
  useHomeQuickStartRequests,
} from "./homeQuickStartChannel";

afterEach(() => {
  // 槽是模块级的——每个用例结束时清干净，避免串味。
  consumeHomeQuickStart();
});

describe("requestHomeQuickStart / consumeHomeQuickStart", () => {
  it("请求后挂起槽里有这一条；消费一次后清空", () => {
    requestHomeQuickStart("image");
    expect(consumeHomeQuickStart()).toBe("image");
    expect(consumeHomeQuickStart()).toBeNull();
  });

  it("派事件（detail＝kind）", () => {
    const listener = vi.fn();
    window.addEventListener(HOME_QUICK_START_EVENT, listener);
    requestHomeQuickStart("video");
    expect(listener).toHaveBeenCalledTimes(1);
    expect((listener.mock.calls[0][0] as CustomEvent).detail).toBe("video");
    window.removeEventListener(HOME_QUICK_START_EVENT, listener);
  });

  it("非法 kind 拒收并告警（不静默）", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    // @ts-expect-error 外部输入可以是任何值
    requestHomeQuickStart("pdf");
    expect(consumeHomeQuickStart()).toBeNull();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });
});

describe("useHomeQuickStartRequests", () => {
  it("挂载时消费挂起槽（导航先于画布挂载的那一跳不丢）", () => {
    requestHomeQuickStart("text");
    const handler = vi.fn();
    renderHook(() => useHomeQuickStartRequests(handler));
    expect(handler).toHaveBeenCalledWith("text");
    // 只消费一次：重挂不再重放。
    const second = vi.fn();
    renderHook(() => useHomeQuickStartRequests(second));
    expect(second).not.toHaveBeenCalled();
  });

  it("监听期间收到事件 ⇒ 交给 handler，且清掉槽", () => {
    const handler = vi.fn();
    renderHook(() => useHomeQuickStartRequests(handler));
    requestHomeQuickStart("import");
    expect(handler).toHaveBeenCalledWith("import");
    expect(consumeHomeQuickStart()).toBeNull();
  });

  it("非法 detail 不收", () => {
    const handler = vi.fn();
    renderHook(() => useHomeQuickStartRequests(handler));
    window.dispatchEvent(new CustomEvent(HOME_QUICK_START_EVENT, { detail: 42 }));
    expect(handler).not.toHaveBeenCalled();
  });
});
