/** H27：项目卡「打开 / 详情」两枚动作钮的**当前渲染形态**。
 *
 * ★ 本测只钉渲染 class：今天该钮**不是**四档映射消费者（没 `variant`/`data-action-tier`，
 *   靠 Button 默认 `default`）；将来若改接 `actionTierProps("primary")`，因为
 *   `ACTION_TIER_VARIANTS.primary === "default"`，class 不变、本测仍绿。故它**不声称**
 *   守“四档单一映射”，只守这两颗钮当下长什么样、以及点的是哪一颗。
 */

import { fireEvent, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ProjectCard } from "./ProjectCard";
import { PROJECTS_ROW_DETAIL_ID, PROJECTS_ROW_OPEN_ID } from "./projectDetailConstants";
import type { ProjectRow } from "./projectConstants";
import { buttonVariants } from "../components/ui/button";
import { cn } from "../lib/utils";

const ROW: ProjectRow = {
  name: "项目甲",
  dir: "D:/ws/a",
  canvasPath: "D:/ws/a/canvas.json",
  isCurrent: false,
  updatedAt: 0,
  createdAt: 0,
};

function renderCard() {
  const onOpen = vi.fn();
  const onOpenDetail = vi.fn();
  const view = render(
    <ProjectCard row={ROW} onOpen={onOpen} onOpenDetail={onOpenDetail} />,
  );
  const open = view.container.querySelector<HTMLButtonElement>(
    '[data-action-ui-id="projects-open"]',
  );
  const detail = view.container.querySelector<HTMLButtonElement>(
    `[data-action-ui-id="${PROJECTS_ROW_DETAIL_ID}"]`,
  );
  if (open === null || detail === null) throw new Error("项目卡动作钮不在");
  return { ...view, onOpen, onOpenDetail, open, detail };
}

describe("H27 项目卡动作钮渲染形态", () => {
  it("「打开」= default 皮肤、「详情」= ghost；各自的项目类也在（类列表精确等值）", () => {
    const { open, detail } = renderCard();
    expect(open.className).toBe(
      cn(buttonVariants({ variant: "default", size: "default" }), "relative z-10 h-7"),
    );
    expect(detail.className).toBe(
      cn(buttonVariants({ variant: "ghost", size: "default" }), "relative z-10 h-7"),
    );
  });

  it("点「打开」只走 onOpen；点「详情」只走 onOpenDetail（钉的是哪颗钮）", () => {
    const { open, detail, onOpen, onOpenDetail } = renderCard();

    fireEvent.click(open);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpenDetail).not.toHaveBeenCalled();

    fireEvent.click(detail);
    expect(onOpenDetail).toHaveBeenCalledTimes(1);
    expect(onOpen).toHaveBeenCalledTimes(1);
  });
});

// ── P-432（2026-11-06）：封面是纯展示层，不得拦截整卡点击 ──────────────────
//
// e1 真机实测：卡中心/左上的 `elementFromPoint` 命中 `projects-cover-placeholder`
// （连同它的整棵封面子树），只有右下角 -6px 能命中 `projects-row-open` ⇒ 整卡/双击
// 打开失效。修法＝封面根 `pointer-events-none`（点击穿透到下面那张覆盖层），
// 版式/颜色类一个不动。
//
// ★ jsdom 不做 hit-testing、也不做布局 ⇒ 这里只能钉「穿透类在不在」；真机 z-order
//   与整卡/双击/详情三路的命中由 2c 用 `elementFromPoint` 复验。
describe("P-432 · 封面不拦截整卡点击", () => {
  it("封面根带 pointer-events-none（纯展示层 ⇒ 点击穿透到整卡打开覆盖层）", () => {
    const onOpen = vi.fn();
    const view = render(<ProjectCard row={ROW} onOpen={onOpen} />);

    // 前置：无 media ⇒ 走兜底封面，证明确实渲染了会被命中的那一棵子树，
    // 不是对着空壳断言。
    expect(
      view.container.querySelector('[data-testid="projects-cover-placeholder"]'),
    ).not.toBeNull();

    // 封面根 = 卡（`li`）的第一个 `div` 直系子层（`ProjectCover` 的 `div.ref`）。
    // 不能取 `placeholder.parentElement`，也不能取 `frame.parentElement`：
    //   - placeholder 的**直接**父层是 `PreviewFrame` 内部的 `absolute inset-0` 包层；
    //   - `projects-cover` 的**直接**父层是 Radix 的
    //     `data-radix-aspect-ratio-wrapper`（`class` 为空）——实测 DOM 认定。
    const card = view.container.querySelector<HTMLElement>("li");
    const frame = view.container.querySelector<HTMLElement>(
      '[data-testid="projects-cover"]',
    );
    const coverRoot = card?.querySelector<HTMLElement>(":scope > div") ?? null;
    if (
      card === null ||
      frame === null ||
      coverRoot === null ||
      !coverRoot.contains(frame)
    ) {
      throw new Error("封面根不在");
    }

    expect(coverRoot.className).toContain("pointer-events-none");
  });
});

// ── P-339 族 2 · 可点卡片（整卡）的交互态（2026-11-06）──────────────────────
//
// 巡检脚本 `audit-interaction-states.mjs` 的判据：
//   `hoverDiff = styleDiffers(baseline, hover)`、`activeDiff = styleDiffers(hover, active)`，
//   **只读控件自身的 computed style**——整卡这一族的控件是覆盖层
//   `projects-row-open`（`<li>` 不是控件）。修前覆盖层只有 `bg-transparent`，
//   hover/active 两档都空 ⇒ 下面第一条当场红。
// 可见反馈分两层：
//   ① 覆盖层：hover/active 各一档底色差（供巡检读）；
//   ② 卡根 `<li>`：用户真正看得见的那一层——悬停边框变浅、按下换边框＋底色。
// 这里按**完整 class token** 钉（子串会互相冒充：`hover:bg-secondary/10`
// 不属于静态类 `bg-transparent`）。

/** 元素上的完整 class token 集合（按空白切，空串剔掉）。 */
function classTokenSet(element: HTMLElement): Set<string> {
  return new Set(
    (element.getAttribute("class") ?? "").split(/\s+/).filter((token) => token !== ""),
  );
}

/** 取某伪态下 `bg-*` 的完整 token（`hover:bg-secondary/10` 原样返回）；没有 ⇒ null。 */
function pseudoBackgroundToken(tokens: Set<string>, state: "hover" | "active"): string | null {
  const prefix = `${state}:bg-`;
  const matched = [...tokens].filter((token) => token.startsWith(prefix));
  return matched.length > 0 ? matched[matched.length - 1] : null;
}

describe("P-339 族 2 · 整卡可点卡片的 hover / active", () => {
  it("覆盖层 projects-row-open：hover 与 active 各一档底色，且彼此不同", () => {
    const view = render(
      <ProjectCard row={ROW} onOpen={vi.fn()} onOpenDetail={vi.fn()} />,
    );
    const overlay = view.container.querySelector<HTMLElement>(
      `[data-action-ui-id="${PROJECTS_ROW_OPEN_ID}"]`,
    );
    if (overlay === null) throw new Error("整卡覆盖层不在");

    const tokens = classTokenSet(overlay);
    // 先证静态底在场（红的理由只许是「缺两档」，不许是「控件换了形」）。
    expect(tokens.has("bg-transparent")).toBe(true);
    const hoverBackground = pseudoBackgroundToken(tokens, "hover");
    const activeBackground = pseudoBackgroundToken(tokens, "active");
    expect(hoverBackground).not.toBeNull();
    expect(activeBackground).not.toBeNull();
    expect(activeBackground).not.toBe(hoverBackground);
  });

  it("卡根 <li>：悬停边框保留，按下另有边框与底色（可见反馈在这层）", () => {
    const view = render(
      <ProjectCard row={ROW} onOpen={vi.fn()} onOpenDetail={vi.fn()} />,
    );
    const card = view.container.querySelector<HTMLElement>("li");
    if (card === null) throw new Error("项目卡根不在");

    const tokens = classTokenSet(card);
    expect(tokens.has("hover:border-foreground/20")).toBe(true);
    expect(tokens.has("active:border-ink-block/40")).toBe(true);
    expect(tokens.has("active:bg-secondary/20")).toBe(true);
  });
});
