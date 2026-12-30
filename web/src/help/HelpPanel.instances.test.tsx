/** 说明书面板的**多宿主消歧**（2026-10-13 包10 枪2 的前置件）。
 *
 * ## Why 有这一颗
 * 2026-10-30 前这份面板有**两个宿主**：画布（`canvas/CanvasView.tsx` 的 `<HelpButton />`）与
 * 顶栏「支持」（包10 枪2）。★ 2026-10-30 用户令撤掉了画布那颗钮 ⇒ 生产只剩顶栏一个宿主；
 * 缺省档（不传 instanceId）保留给将来宿主，仍按既定字面出 id。
 * 面板是**常驻挂载**的（关着时也在 DOM 里，只是下移＋不可点），
 * 所以两个实例会**同时在 DOM 里**——埋点名不带实例后缀就撞成两份同 id，`querySelector`
 * 取谁全看文档顺序，将来的埋点统计也会把两处混成一笔。
 *
 * ## 钉死的两条边界
 * 1. **不传 `instanceId`**（缺省档）⇒ 埋点名**沿用既定字面**（打包产物中按埋点名可搜），
 *    **零回归**——这是"给新宿主让路"不能踩到老宿主的那条线。
 * 2. **传了** ⇒ 面板壳／页签／关闭钮**三处都**要带后缀。**漏任何一处，那一处还是撞的**
 *    ——所以这里三处逐个钉，不是只钉一处。
 *
 * 用法差别是刻意的：老宿主一行不改，新宿主显式声明自己是谁。
 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { HelpPanel } from "./HelpPanel";

afterEach(cleanup);

/** 面板 portal 到 `document.body`，所以查 `document` 而不是 `container`。 */
function ids(): string[] {
  return [...document.querySelectorAll("[data-action-ui-id]")].map(
    (el) => el.getAttribute("data-action-ui-id") ?? "",
  );
}

describe("HelpPanel 多宿主埋点名", () => {
  it("不传 instanceId：三处都沿用既定字面（缺省档，无后缀）", () => {
    render(<HelpPanel open onOpenChange={() => {}} />);
    const found = ids();
    expect(found).toContain("shortcuts.panel");
    expect(found).toContain("shortcuts.panel.close");
    expect(found.some((id) => id.startsWith("shortcuts.panel.tab."))).toBe(true);
    // 一个带后缀的都不该有——有就说明缺省档也被加了后缀
    expect(found.filter((id) => id.includes(".topbar"))).toEqual([]);
  });

  it("传 instanceId=topbar：面板壳／关闭钮／页签三处都带后缀（漏一处即撞）", () => {
    render(<HelpPanel open onOpenChange={() => {}} instanceId="topbar" />);
    const found = ids();
    expect(found).toContain("shortcuts.panel.topbar");
    expect(found).toContain("shortcuts.panel.close.topbar");
    expect(found.some((id) => id.startsWith("shortcuts.panel.tab.") && id.endsWith(".topbar"))).toBe(true);
    // 不带后缀的那三处一个都不许剩——剩一个就是还撞着
    expect(found).not.toContain("shortcuts.panel");
    expect(found).not.toContain("shortcuts.panel.close");
  });
});
