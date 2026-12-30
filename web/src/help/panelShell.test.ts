import { describe, expect, it } from "vitest";

import { floatingPanelClass, floatingPanelHiddenProps } from "./panelShell";

const FLOATING_PANEL_GEOMETRY =
  "fixed bottom-16 left-1/2 z-30 flex h-[min(320px,calc(100vh-96px))] w-[min(680px,calc(100vw-24px))] -translate-x-1/2 overflow-hidden rounded-lg border border-border bg-popover text-popover-foreground shadow-lg transition-transform duration-200 ease-out";

describe("页内弹出面板外壳", () => {
  it("开态：几何串＋translate-y-0", () => {
    expect(floatingPanelClass(true)).toBe(
      `${FLOATING_PANEL_GEOMETRY} translate-y-0`,
    );
  });

  it("关态：几何串＋下移＋停指针", () => {
    expect(floatingPanelClass(false)).toBe(
      `${FLOATING_PANEL_GEOMETRY} pointer-events-none translate-y-[calc(100%+80px)]`,
    );
  });

  it("开态隐藏属性：aria-hidden/inert 都为 false", () => {
    expect(floatingPanelHiddenProps(true)).toEqual({
      "aria-hidden": false,
      inert: false,
    });
  });

  it("关态隐藏属性：aria-hidden/inert 都为 true", () => {
    expect(floatingPanelHiddenProps(false)).toEqual({
      "aria-hidden": true,
      inert: true,
    });
  });
});
