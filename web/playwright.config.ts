import { defineConfig, devices } from "@playwright/test";

// 前端哨兵 · 真机层（E2E）配置 —— 刀 0 基建，2026-10-16。
//
// 标准依据（判据对照表＝E 盘《记录-20-auto-哨兵判据对照表》，以它为准）：
// - 定位器优先序：用户可见名（getByRole／getByText）优先，寻址不到才用锚。
//   锚＝项目自己的埋点契约 `data-action-ui-id`（纪律总表 #67①「埋点原样迁移」），
//   故 testIdAttribute 直指它——依据：Playwright 最佳实践
//   「use user-facing attributes and explicit contracts」。
// - 断言一律 web-first（自动等待重试）；禁手动 isVisible() 轮询、禁 sleep。
// - 重试 0：flake 先归因修根因，不靠重试盖（房规：没咬过不算交付＋Fowler 非确定性）。
export default defineConfig({
  testDir: "./e2e",
  // ★ 2026-10-17 配置洞：`e2e/stub/**/*.test.tsx` 是 **vitest** 文件，落在 testDir 内且命中
  //   Playwright 默认 testMatch ⇒ `npx playwright test` 会把它们当 Playwright 测试加载，
  //   实测直接崩（`Vitest failed to find the runner`，改前 `--list` 0 tests/0 files）。
  //   收窄到 `*.spec.ts`（真机 spec 全是这个后缀）；stub 仍由 vitest 跑。
  testMatch: ["**/*.spec.ts"],
  // 同机四写者共树（2026-10-16 夜班测试窗口表，不入本仓）：串行，不抢资源。
  workers: 1,
  fullyParallel: false,
  retries: 0,
  reporter: [["list"]],
  use: {
    // ★ 用 localhost 不用 127.0.0.1：本机 vite dev 只绑 IPv6（::1）——2026-10-16 实测
    // （记录-21）：127.0.0.1 连不上、localhost 通。
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:5173",
    // 失败留证走 trace（最佳实践：诊断用 trace viewer，不用视频）。
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    testIdAttribute: "data-action-ui-id",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  // webServer 待补：起「整套栈」（vite ＋ Python 网关）按窗口表报备后再配——
  // 网关端口走本线预留段 8821-8830（vite 的 /canvas-api 代理经 CANVAS_GATEWAY_URL
  // 指过去，见 vite.config.ts）；vite 5173 谁起谁报。
});
