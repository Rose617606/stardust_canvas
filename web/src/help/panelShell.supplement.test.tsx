/** 页内弹出面板外壳的补充钉子（主测试 `panelShell.test.ts` 冻结不动）。
 *
 * 四类：
 * 1. 开/合两态 className 整串断言（几何片段只分组、拼接输出必须逐字不变）；
 * 2. 两态 hiddenProps（`aria-hidden` 与 `inert` 同进同出）；
 * 3. Escape：开着才监听、关着不截键、卸载后不再触发；
 * 4. 焦点释放：关面板时焦点若还在面板内要挪出去，面板外的不动。
 */

import { useRef } from "react";
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  floatingPanelClass,
  floatingPanelHiddenProps,
  useFloatingPanelShell,
  usePanelFocusRelease,
} from "./panelShell";

/** 外观契约：整串逐字（与冻结测试同一份字面量，拆片段后拼回不许变）。 */
const FLOATING_PANEL_GEOMETRY =
  "fixed bottom-16 left-1/2 z-30 flex h-[min(320px,calc(100vh-96px))] w-[min(680px,calc(100vw-24px))] -translate-x-1/2 overflow-hidden rounded-lg border border-border bg-popover text-popover-foreground shadow-lg transition-transform duration-200 ease-out";

afterEach(cleanup);

describe("面板外壳类名与隐藏属性（整串契约）", () => {
  it("开态整串：几何串＋translate-y-0", () => {
    expect(floatingPanelClass(true)).toBe(`${FLOATING_PANEL_GEOMETRY} translate-y-0`);
  });

  it("合态整串：几何串＋下移＋停指针", () => {
    expect(floatingPanelClass(false)).toBe(
      `${FLOATING_PANEL_GEOMETRY} pointer-events-none translate-y-[calc(100%+80px)]`,
    );
  });

  it("两态隐藏属性：开态双 false、合态双 true", () => {
    expect(floatingPanelHiddenProps(true)).toEqual({ "aria-hidden": false, inert: false });
    expect(floatingPanelHiddenProps(false)).toEqual({ "aria-hidden": true, inert: true });
  });
});

function ShellProbe({
  open,
  onOpenChange,
}: {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
}): React.ReactElement {
  useFloatingPanelShell(open, onOpenChange);
  return <span />;
}

function pressEscape(): void {
  act(() => {
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  });
}

describe("Escape 关闭", () => {
  it("开着时按 Esc 回调一次 false；别的键不触发", () => {
    const onOpenChange = vi.fn();
    render(<ShellProbe open onOpenChange={onOpenChange} />);

    act(() => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "a" }));
    });
    expect(onOpenChange).not.toHaveBeenCalled();

    pressEscape();
    expect(onOpenChange).toHaveBeenCalledTimes(1);
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("关着时不监听（Esc 不触发）；卸载后也不再触发", () => {
    const onOpenChange = vi.fn();
    const { rerender, unmount } = render(
      <ShellProbe open={false} onOpenChange={onOpenChange} />,
    );
    pressEscape();
    expect(onOpenChange).not.toHaveBeenCalled();

    rerender(<ShellProbe open onOpenChange={onOpenChange} />);
    pressEscape();
    expect(onOpenChange).toHaveBeenCalledTimes(1);

    unmount();
    pressEscape();
    expect(onOpenChange).toHaveBeenCalledTimes(1);
  });
});

function FocusProbe({ open }: { readonly open: boolean }): React.ReactElement {
  const panelRef = useRef<HTMLDivElement | null>(null);
  usePanelFocusRelease(open, panelRef);
  return (
    <div>
      <button data-testid="outside">外面</button>
      <div ref={panelRef} data-testid="panel">
        <button data-testid="inside">里面</button>
      </div>
    </div>
  );
}

/** 面板里挂一个 SVG：活动焦点是它时（非 HTMLElement）关合不许抛、不许调 blur。 */
function SvgFocusProbe({ open }: { readonly open: boolean }): React.ReactElement {
  const panelRef = useRef<HTMLDivElement | null>(null);
  usePanelFocusRelease(open, panelRef);
  return (
    <div ref={panelRef}>
      <svg data-testid="svg-inside" />
    </div>
  );
}

function focusByTestId(testId: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  if (element === null) throw new Error(`没找到 ${testId}`);
  element.focus();
  return element;
}

describe("关闭面板时的焦点释放", () => {
  it("焦点在面板内：开→合时挪出面板（blur 到文档）", () => {
    const { rerender } = render(<FocusProbe open />);
    const inside = focusByTestId("inside");
    expect(document.activeElement).toBe(inside);

    rerender(<FocusProbe open={false} />);
    expect(document.activeElement).not.toBe(inside);
  });

  it("焦点在面板外：关面板不动它", () => {
    const { rerender } = render(<FocusProbe open />);
    const outside = focusByTestId("outside");

    rerender(<FocusProbe open={false} />);
    expect(document.activeElement).toBe(outside);
  });

  it("开着的面板不抢焦点：焦点在内部时保持不动", () => {
    const { rerender } = render(<FocusProbe open={false} />);
    const inside = focusByTestId("inside");

    rerender(<FocusProbe open />);
    expect(document.activeElement).toBe(inside);
  });

  it("活动焦点是 SVG（非 HTMLElement）⇒ 不抛错、不调 blur，结束后复原 activeElement", () => {
    const { rerender } = render(<SvgFocusProbe open />);
    const svg = document.querySelector("svg");
    if (svg === null) throw new Error("没找到 svg");
    const blur = vi.fn();
    (svg as unknown as { blur: () => void }).blur = blur;
    Object.defineProperty(document, "activeElement", {
      get: () => svg,
      configurable: true,
    });
    try {
      expect(() => rerender(<SvgFocusProbe open={false} />)).not.toThrow();
      expect(blur).not.toHaveBeenCalled();
    } finally {
      // 复原：删掉实例上的覆盖属性，回到原型 getter。
      Reflect.deleteProperty(document, "activeElement");
    }
  });
});
