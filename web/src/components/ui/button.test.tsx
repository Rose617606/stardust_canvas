/** `ui/button` 变体契约（P-339 第 16 颗补牙，2026-11-06）。
 *
 * Why 单列：ghost 的 `active:bg-ink-block` 是**继承来的按下态**（AssetsPage 未选中筛选 chip
 * 自己没有本地 active 类，吃了 ghost 的这档）；全仓此前没有 `button.test.tsx`，
 * 删掉这档只有真机巡检能发现。本文件只钉三类按钮的 token 存在性与 ghost 的两档不同，
 * 不复制组件实现、不测像素（jsdom 不做布局）。
 */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Button, buttonVariants } from "./button";

function tokensOf(variant: "default" | "secondary" | "ghost"): Set<string> {
  return new Set(buttonVariants({ variant }).split(/\s+/));
}

describe("ui/button 变体契约（P-339 #16）", () => {
  it("ghost：hover 底 secondary、active 底 ink-block（两档不同）、active 字色 ink-block-foreground", () => {
    const tokens = tokensOf("ghost");
    expect(tokens.has("hover:bg-secondary")).toBe(true);
    expect(tokens.has("active:bg-ink-block")).toBe(true);
    expect(tokens.has("active:text-ink-block-foreground")).toBe(true);
    // 两档必须是两个 token（不是把 hover 底复用成 active 底）——从集合里取**真实值**再比，
    // 不拿两个字面量互相比（那是恒真假断言，P-339 #16 复核抓过）。
    const hoverToken = [...tokens].find((token) => token.startsWith("hover:bg-"));
    const activeToken = [...tokens].find((token) => token.startsWith("active:bg-"));
    expect(hoverToken).toBe("hover:bg-secondary");
    expect(activeToken).toBe("active:bg-ink-block");
    expect(activeToken).not.toBe(hoverToken);

    // 再经真实渲染看一眼：类名确实落到 DOM 上，而不是只活在 cva 表里。
    render(<Button variant="ghost">ghost</Button>);
    const className = screen.getByRole("button", { name: "ghost" }).className;
    expect(className).toContain("hover:bg-secondary");
    expect(className).toContain("active:bg-ink-block");
    expect(className).toContain("active:text-ink-block-foreground");
  });

  it("default：active 底存在", () => {
    expect(tokensOf("default").has("active:bg-ink-block")).toBe(true);
  });

  it("secondary：active 底存在", () => {
    expect(tokensOf("secondary").has("active:bg-ink-block")).toBe(true);
  });
});
