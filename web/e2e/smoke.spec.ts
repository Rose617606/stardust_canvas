import { test, expect } from "@playwright/test";

// 刀 0 基建 · 套件自证哨兵。作用＝证明「真机层套件从入口走到效果」这一环通。
// 不对应台账行——表 B（任务链台账）的哨兵从「探」之后按任务链逐条落地。
//
// 判据（三样齐的最小形）：
//   点得到   ：导航到 /（真布局、真渲染）
//   结果可见 ：顶栏「搜索」常驻钮可见（App.tsx 的 global-search.trigger；
//              常驻性另有单测背书——App.entries.test.tsx「顶上四钮全是常驻」）
// 依据：Playwright 最佳实践 —— 用户可见定位器 + web-first 断言。
// 有牙记录（房规：没咬过不算交付）：2026-10-16 三态演练——绿（真跑）／断连红／
// 错锚红，原始记录见 E 盘《记录-21-auto-刀0收官-首条哨兵跑通.md》。
test("壳能起：首页加载且全局搜索入口可见", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("global-search.trigger")).toBeVisible();
});
