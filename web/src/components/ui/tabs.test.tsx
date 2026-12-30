/** P-339 族 4「页签」交互态契约：`TabsTrigger` 基类必须带 hover / active 两档。
 *
 * 这里只钉**类名契约**——jsdom 不做 CSS 级联与布局，computed style 的判定
 * 由 P-339 巡检脚本在 Chromium 里复跑（`audit-interaction-states.mjs`：
 * `hoverDiff = styleDiffers(baseline, hover)`、`activeDiff = styleDiffers(hover, active)`）。
 *
 * 为什么除任务点名的两档外还钉两条 opacity（`active:opacity-80` /
 * `data-[state=active]:active:opacity-80`）：
 * - 巡检的 `STYLE_PROPS` **只读 `transform`，不读 `scale`**；而项目锁的 Tailwind 4.3.3
 *   把 `scale-*` 编译成 **`scale` 属性**（不是 `transform`）⇒ 单靠 `active:scale-[0.98]`
 *   在巡检里读不出 active 差（2026-11-06 用 `tailwindcss@4.3.3` 的 `compile()` 实测：
 *   `.active\:scale-\[0\.98\]:active { scale: 0.98; }`，Chromium 计算 `transform` 仍为 `none`）。
 * - 选中项的 hover 规则 `data-[state=active]:hover:opacity-90` 特异度 (0,3,0)，
 *   `active:opacity-80` (0,2,0) 压不过它 ⇒ 选中项另需同特异度的
 *   `data-[state=active]:active:opacity-80`；实测生成顺序该规则在后（同特异度时后者赢）。
 * - 未选中项（`data-state=inactive`）不吃 data 前缀那份，故 `active:opacity-80` 两态都要。
 * 四条缺一不可；删任一条后真机巡检会在选中/未选中某一档记「缺 active」。
 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";

import { Tabs, TabsList, TabsTrigger } from "./tabs";

afterEach(cleanup);

/** hover / active 两档的完整类名契约（按空白切 token，整颗比对）。 */
const REQUIRED_INTERACTION_TOKENS = [
  "data-[state=active]:hover:opacity-90",
  "active:scale-[0.98]",
  "active:opacity-80",
  "data-[state=active]:active:opacity-80",
] as const;

/** 静态选中口径（P-339 族 4 不得改动的那两格）。 */
const STATIC_SELECTED_TOKENS = [
  "data-[state=active]:bg-ink-block",
  "data-[state=active]:text-ink-block-foreground",
] as const;

function classTokensOf(element: Element): string[] {
  return (element.getAttribute("class") ?? "")
    .split(/\s+/)
    .filter((token) => token !== "");
}

function renderTriggers() {
  const { container } = render(
    <Tabs defaultValue="recent">
      <TabsList aria-label="测试分区">
        <TabsTrigger value="recent">最近</TabsTrigger>
        <TabsTrigger value="queue">队列</TabsTrigger>
      </TabsList>
    </Tabs>,
  );
  const triggers = [...container.querySelectorAll('[data-slot="tabs-trigger"]')];
  expect(triggers).toHaveLength(2);
  return triggers;
}

describe("TabsTrigger 交互态类名契约（P-339 族 4 页签）", () => {
  it("选中与未选中两个 Trigger 都带 hover / active 两档", () => {
    for (const trigger of renderTriggers()) {
      const tokens = classTokensOf(trigger);
      for (const required of REQUIRED_INTERACTION_TOKENS) {
        expect(tokens, `缺少交互态类名：${required}`).toContain(required);
      }
    }
  });

  it("静态选中口径不动：黑块反白仍在", () => {
    for (const trigger of renderTriggers()) {
      const tokens = classTokensOf(trigger);
      for (const required of STATIC_SELECTED_TOKENS) {
        expect(tokens, `静态选中类名被改动：${required}`).toContain(required);
      }
    }
  });
});
