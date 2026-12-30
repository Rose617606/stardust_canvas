/** UX-02 排版层级契约（2026-11-02）。
 *
 * 依据＝《整体 UI 与交互优化审计》（2026-10-30） §4.2：
 * 页面名 16px/500、大分区 14px/550、卡片标题 13px/550、正文 12–13px、
 * 辅助 11–12px、技术数据用 mono；**中文正文与标签恢复正常字距**（不再全局 -0.011em）。
 *
 * 为什么用「语义 token 类名」当牙：jsdom 不做布局、也不算外部 CSS 字号；
 * 层级契约必须可机械核——类名不接 token 就红，真正字号归 theme.css 单一处
 *（`@theme` 六级 --text-* token，2026-11-02 落）。CSS 文件本身在 vitest 管线里
 * 被置空（`?raw`/`?inline` 均空串，实测），故 CSS 级断言改由**构建＋真机截图**证明，
 * 不在此伪造假牙。
 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";

import { ShellPageFrame } from "./ShellPageFrame";
import HOME_PAGE from "./HomePage.tsx?raw";
import HOME_RECENT_WORKS from "../HomeRecentWorks.tsx?raw";

afterEach(cleanup);

describe("ShellPageFrame 页头层级（9 页共用，天然跨页一致）", () => {
  it("页面名 = text-page-title / font-[550]", () => {
    const { getByRole } = render(<ShellPageFrame pageId="workspace" title="工作台" />);
    const heading = getByRole("heading", { level: 1 });
    expect(heading.classList.contains("text-page-title")).toBe(true);
    expect(heading.classList.contains("font-[550]")).toBe(true);
  });

  it("身份说明 = text-caption（12px）", () => {
    const { container } = render(
      <ShellPageFrame pageId="assets" title="资产" description="这里看素材" />,
    );
    const description = container.querySelector("header p");
    expect(description?.classList.contains("text-caption")).toBe(true);
  });
});

describe("HomePage / HomeRecentWorks 卡片标题接 token", () => {
  // P-408 把最近作品卡拆到 `HomeRecentWorks.tsx`：卡题 token 的牙必须跟着消费方走，
  // 否则"文件一搬，断言就静默空转"（HomePage 里仍有 text-card-title 也只是别的段）。
  const HOME_CARD_SOURCES = `${HOME_PAGE}\n${HOME_RECENT_WORKS}`;

  it("不再散写 text-[13px] font-medium，改用 text-card-title", () => {
    expect(HOME_CARD_SOURCES).toContain("text-card-title");
    // 卡片标题一处散写都不许留（辅助说明的 text-[12px] 不属卡题，不在此列）。
    expect(HOME_CARD_SOURCES.includes("text-[13px] font-medium")).toBe(false);
  });
});
