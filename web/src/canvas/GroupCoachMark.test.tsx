/** `GroupCoachMark` 的单测 —— 期望值来自坐标（机制
 *）与中文资源。
 *
 * 钉的这些事：
 * ① 延迟＝`useCoachMark` 那份缺省 **500**（**不是** sequence 支的 400）＋到点才浮出；
 * ② 关闭钮是 **ui/button 素坯**（素坯审计回执 ①：行为原样、元素种类自研）＋`aria-label="关闭"`；
 * ③ 「我知道了」/ × / Esc / 8s 超时**四条关法都记账**（`dismiss` 里 `persistSeen()`）；
 * ④ 悬停暂停、离开重启；
 * ⑤ 记过账 ⇒ 不再出（含坏 JSON 容错）；埋点 id 就那一个。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import {
  COACH_MARK_AUTO_DISMISS_MS,
  COACH_MARK_DISMISSED_STORAGE_KEY,
  COACH_MARK_OPEN_DELAY_MS,
  COACH_MARK_PLACEMENT_GAP_PX,
  COACH_MARK_VIEWPORT_MARGIN_PX,
  COACH_MARK_Z_INDEX,
  GROUP_COACH_MARK_CTA,
  GROUP_COACH_MARK_DESC,
  GROUP_COACH_MARK_TITLE,
  GroupCoachMark,
  resolveCoachMarkPlacement,
} from "./GroupCoachMark";

const SHORT_DELAY_MS = 20;
const SHORT_AUTO_CLOSE_MS = 60;

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
});

function dismissed(): string[] {
  return JSON.parse(localStorage.getItem(COACH_MARK_DISMISSED_STORAGE_KEY) ?? "[]") as string[];
}

describe("GroupCoachMark", () => {
  it("P-409：教练卡点名的入口＝工具条「建组」，多选手法写「框选」", () => {
    expect(GROUP_COACH_MARK_DESC).toContain("「建组」");
    expect(GROUP_COACH_MARK_DESC).toContain("框选");
  });

  it("两个缺省常数（延迟 500＝useCoachMark 缺省；8s 自动关）", () => {
    expect(COACH_MARK_OPEN_DELAY_MS).toBe(500);
    expect(COACH_MARK_AUTO_DISMISS_MS).toBe(8000);
  });

  it("没看过时先不出，到点才浮出（文案逐字）", async () => {
    render(<GroupCoachMark openDelayMs={SHORT_DELAY_MS} />);
    expect(screen.queryByText(GROUP_COACH_MARK_TITLE)).not.toBeInTheDocument();

    expect(await screen.findByText(GROUP_COACH_MARK_TITLE, {}, { timeout: 1000 })).toBeInTheDocument();
    expect(screen.getByText(GROUP_COACH_MARK_DESC)).toBeInTheDocument();
    expect(screen.getByText(GROUP_COACH_MARK_CTA)).toBeInTheDocument();
    expect(
      document.querySelector('[data-action-ui-id="coach-mark-canvas-group-intro"]'),
    ).not.toBeNull();
  });

  it("★ 关闭钮＝ui/button 素坯（`data-slot=button`、带压 UA 皮的 border-0），aria-label 原样", async () => {
    render(<GroupCoachMark openDelayMs={SHORT_DELAY_MS} />);
    const close = await screen.findByLabelText("关闭", {}, { timeout: 1000 });

    // 素坯审计回执 ①：裸 `<button>` 在本仓（不引 preflight）会落 UA 默认皮。
    expect(close.getAttribute("data-slot")).toBe("button");
    expect(close.className).toContain("border-0");
    expect(close.tagName).toBe("BUTTON");
  });

  it("点「我知道了」：关掉 + 记账（存的就是那个键与 markId）", async () => {
    render(<GroupCoachMark openDelayMs={SHORT_DELAY_MS} />);
    fireEvent.click(await screen.findByText(GROUP_COACH_MARK_CTA, {}, { timeout: 1000 }));

    expect(screen.queryByText(GROUP_COACH_MARK_TITLE)).not.toBeInTheDocument();
    expect(dismissed()).toEqual(["canvas-group-intro"]);
  });

  it("× 也能关，同样记账；坏 JSON 当没看过（容错，不崩）", async () => {
    localStorage.setItem(COACH_MARK_DISMISSED_STORAGE_KEY, "{不是数组");
    render(<GroupCoachMark openDelayMs={SHORT_DELAY_MS} />);

    const close = await screen.findByLabelText("关闭", {}, { timeout: 1000 });
    fireEvent.click(close);

    expect(screen.queryByText(GROUP_COACH_MARK_TITLE)).not.toBeInTheDocument();
    expect(dismissed()).toContain("canvas-group-intro");
  });

  it("★ Escape 关（捕获阶段那条）：关掉 + 记账", async () => {
    render(<GroupCoachMark openDelayMs={SHORT_DELAY_MS} />);
    await screen.findByText(GROUP_COACH_MARK_TITLE, {}, { timeout: 1000 });

    fireEvent.keyDown(window, { key: "Escape" });

    expect(screen.queryByText(GROUP_COACH_MARK_TITLE)).not.toBeInTheDocument();
    expect(dismissed()).toContain("canvas-group-intro");
  });

  it("★ 8s 自动关：到点自己关，**同样记账**", async () => {
    render(<GroupCoachMark openDelayMs={SHORT_DELAY_MS} autoCloseMs={SHORT_AUTO_CLOSE_MS} />);
    await screen.findByText(GROUP_COACH_MARK_TITLE, {}, { timeout: 1000 });

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, SHORT_AUTO_CLOSE_MS * 3));
    });

    expect(screen.queryByText(GROUP_COACH_MARK_TITLE)).not.toBeInTheDocument();
    expect(dismissed()).toContain("canvas-group-intro");
  });

  it("★ 悬停暂停、离开重启", async () => {
    render(<GroupCoachMark openDelayMs={SHORT_DELAY_MS} autoCloseMs={SHORT_AUTO_CLOSE_MS} />);
    const card = (await screen.findByText(GROUP_COACH_MARK_TITLE, {}, { timeout: 1000 }))
      .closest('[data-action-ui-id="coach-mark-canvas-group-intro"]') as HTMLElement;

    fireEvent.pointerEnter(card);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, SHORT_AUTO_CLOSE_MS * 3));
    });
    // 悬停期间：超时也不关。
    expect(screen.getByText(GROUP_COACH_MARK_TITLE)).toBeInTheDocument();

    fireEvent.pointerLeave(card);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, SHORT_AUTO_CLOSE_MS * 3));
    });
    // 离开之后计时器重启 ⇒ 到点关。
    expect(screen.queryByText(GROUP_COACH_MARK_TITLE)).not.toBeInTheDocument();
  });

  // ══════════════════════════════════════════════════════════════════
  // ★ P-31（2026-10-19 用户验收）：CTA 被壳 header 盖住 —— 卡片必须
  //   portal 到 body（逃出画布滚动/裁切容器）＋按视口上下翻转。
  // ══════════════════════════════════════════════════════════════════

  it("★ P-31：卡片 portal 到 body，position:fixed，z-index 高于画布浮层（不被 header/裁切吃掉）", async () => {
    const { container } = render(
      <div data-testid="host">
        <GroupCoachMark openDelayMs={SHORT_DELAY_MS} />
      </div>,
    );
    const title = await screen.findByText(GROUP_COACH_MARK_TITLE, {}, { timeout: 1000 });
    const card = title.closest(
      '[data-action-ui-id="coach-mark-canvas-group-intro"]',
    ) as HTMLElement | null;
    expect(card).not.toBeNull();

    // Why：卡片原来挂在工具条容器里，被画布内容槽的 `overflow-auto` 裁掉、命中落到
    // 壳 `<header>`（P-31 真机现场）。portal 到 body 是"逃出裁切＋盖过 header"的判据。
    expect(container.contains(card)).toBe(false);
    expect(document.body.contains(card)).toBe(true);
    expect(card!.style.position).toBe("fixed");
    expect(card!.style.zIndex).toBe(String(COACH_MARK_Z_INDEX));
    expect(card!.getAttribute("data-placement")).toMatch(/^(top|bottom)$/);
  });

  it("★ P-31：定位算法 —— 上方放不下就朝下开；放得下朝上", () => {
    const viewport = { width: 1_200, height: 800 };
    const card = { width: 260, height: 130 };

    // 贴着视口顶部（画布工具条就在这一档）：上方 100px 只够 84 => 翻到下面。
    const nearTop = resolveCoachMarkPlacement({
      anchor: { top: 100, bottom: 140, left: 300, right: 500 },
      card,
      viewport,
    });
    expect(nearTop.placement).toBe("bottom");
    expect(nearTop.top).toBe(140 + COACH_MARK_PLACEMENT_GAP_PX);

    // 视口中部（上方 400px 够 130）：维持"贴按钮上方、右对齐"。
    const middle = resolveCoachMarkPlacement({
      anchor: { top: 400, bottom: 440, left: 300, right: 500 },
      card,
      viewport,
    });
    expect(middle.placement).toBe("top");
    expect(middle.top).toBe(400 - COACH_MARK_PLACEMENT_GAP_PX - card.height);
    expect(middle.left).toBe(500 - card.width);
  });

  it("★ P-31：窄视口/矮视口 —— 水平夹进视口、下方也不够时给 maxHeight（卡片自带滚动）", () => {
    const card = { width: 260, height: 200 };

    const narrow = resolveCoachMarkPlacement({
      anchor: { top: 100, bottom: 140, left: 20, right: 100 },
      card,
      viewport: { width: 320, height: 800 },
    });
    // 右对齐会算出 -160 ⇒ 夹到左边距 8；x 方向永远在视口内。
    expect(narrow.left).toBe(COACH_MARK_VIEWPORT_MARGIN_PX);
    expect(narrow.left + card.width).toBeLessThanOrEqual(320 - COACH_MARK_VIEWPORT_MARGIN_PX);

    const short = resolveCoachMarkPlacement({
      anchor: { top: 20, bottom: 60, left: 100, right: 300 },
      card,
      viewport: { width: 800, height: 250 },
    });
    expect(short.placement).toBe("bottom");
    expect(short.maxHeight).toBe(250 - 60 - COACH_MARK_PLACEMENT_GAP_PX - COACH_MARK_VIEWPORT_MARGIN_PX);
    expect(short.top + (short.maxHeight ?? 0)).toBeLessThanOrEqual(250 - COACH_MARK_VIEWPORT_MARGIN_PX);
  });

  it("记过账 ⇒ 到点也不再出（挂载后等足延迟仍是空的）", async () => {
    localStorage.setItem(COACH_MARK_DISMISSED_STORAGE_KEY, JSON.stringify(["canvas-group-intro"]));

    render(<GroupCoachMark openDelayMs={SHORT_DELAY_MS} />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, SHORT_DELAY_MS * 3));
    });

    expect(screen.queryByText(GROUP_COACH_MARK_TITLE)).not.toBeInTheDocument();
  });
});

describe("补测（0F 缺口）：重算与宽度兜底", () => {
  function makeRect(top: number, bottom: number, left: number, right: number): DOMRect {
    return {
      top,
      bottom,
      left,
      right,
      width: right - left,
      height: bottom - top,
      x: left,
      y: top,
      toJSON: () => ({}),
    } as DOMRect;
  }

  function cardElement(): HTMLElement {
    const title = screen.getByText(GROUP_COACH_MARK_TITLE);
    const card = title.closest('[data-action-ui-id="coach-mark-canvas-group-intro"]');
    if (card === null) throw new Error("教练卡没画出来");
    return card as HTMLElement;
  }

  /** 用可变矩形替换全元素测量（卡片按 role、锚点按 span 分辨），测试内复原。 */
  function installRectPatch(state: { anchor: DOMRect; card: DOMRect }): () => void {
    const original = Element.prototype.getBoundingClientRect;
    Element.prototype.getBoundingClientRect = function getRect(this: Element): DOMRect {
      if (this.getAttribute("role") === "dialog") return state.card;
      if (this.tagName === "SPAN") return state.anchor;
      return makeRect(0, 0, 0, 0);
    };
    return () => {
      Element.prototype.getBoundingClientRect = original;
    };
  }

  it("ResizeObserver 回调触发重新测量：贴顶时翻到下方", async () => {
    let fireObserver: (() => void) | null = null;
    const observeSpy = vi.fn();
    const disconnectSpy = vi.fn();
    class FakeResizeObserver {
      observe = observeSpy;
      unobserve(): void {}
      disconnect = disconnectSpy;
      constructor(callback: () => void) {
        fireObserver = callback;
      }
    }
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);
    const state = {
      anchor: makeRect(400, 440, 300, 500),
      card: makeRect(500, 500, 0, 260), // 高度 0 ⇒ 初始朝上
    };
    const restoreRect = installRectPatch(state);
    try {
      const { unmount } = render(
        <GroupCoachMark openDelayMs={SHORT_DELAY_MS} autoCloseMs={60_000} />,
      );
      await screen.findByText(GROUP_COACH_MARK_TITLE, {}, { timeout: 1000 });
      const card = cardElement();

      // 观察器必须盯住卡片本体（role=dialog 那个节点）。
      expect(observeSpy).toHaveBeenCalledWith(card);
      expect(card.getAttribute("data-placement")).toBe("top");
      expect(fireObserver).not.toBeNull();

      // 锚点贴顶且卡片有高度 ⇒ 上方放不下；观察器回调必须触发重算。
      state.anchor = makeRect(100, 140, 300, 500);
      state.card = makeRect(500, 700, 0, 260);
      act(() => {
        fireObserver?.();
      });

      expect(card.getAttribute("data-placement")).toBe("bottom");
      expect(card.style.top).toBe("148px");

      // 卸载必须退订观察器（否则回调会打到已卸载组件上）。
      unmount();
      expect(disconnectSpy).toHaveBeenCalled();
    } finally {
      restoreRect();
      vi.unstubAllGlobals();
    }
  });

  it("捕获阶段 scroll 重算：子元素上的非冒泡 scroll 也触发测量", async () => {
    const state = {
      anchor: makeRect(400, 440, 300, 500),
      card: makeRect(500, 500, 0, 260), // 高度 0 ⇒ 初始朝上
    };
    const restoreRect = installRectPatch(state);
    try {
      const { container } = render(
        <GroupCoachMark openDelayMs={SHORT_DELAY_MS} autoCloseMs={60_000} />,
      );
      await screen.findByText(GROUP_COACH_MARK_TITLE, {}, { timeout: 1000 });
      const card = cardElement();
      expect(card.getAttribute("data-placement")).toBe("top");

      state.anchor = makeRect(100, 140, 300, 500);
      state.card = makeRect(500, 700, 0, 260);
      const scroller = document.createElement("div");
      container.appendChild(scroller);
      act(() => {
        // scroll 不冒泡：只有 window 捕获阶段那条监听能收到它。
        scroller.dispatchEvent(new Event("scroll", { bubbles: false }));
      });

      expect(card.getAttribute("data-placement")).toBe("bottom");
      expect(card.style.top).toBe("148px");
    } finally {
      restoreRect();
    }
  });

  it("卡片量到 0 宽时按兜底 260 定位（left＝240）", async () => {
    const state = {
      anchor: makeRect(400, 440, 300, 500),
      card: makeRect(500, 500, 0, 0), // 宽 0 ⇒ 必须用兜底宽度
    };
    const restoreRect = installRectPatch(state);
    try {
      render(<GroupCoachMark openDelayMs={SHORT_DELAY_MS} autoCloseMs={60_000} />);
      await screen.findByText(GROUP_COACH_MARK_TITLE, {}, { timeout: 1000 });
      const card = cardElement();
      // 锚点右缘 500；兜底宽 260 ⇒ 左缘 240（不兜底则是 500）。
      expect(card.style.left).toBe("240px");
    } finally {
      restoreRect();
    }
  });
});
