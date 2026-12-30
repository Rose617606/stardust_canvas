import { test, expect } from "@playwright/test";
import { bootWorkspace, nodeCards, serverWriteTextNode } from "./helpers/realKit";

/**
 * 哨兵 · 多窗互播（真机层）：服务端写 ⇒ **两个独立浏览器窗口都对齐**。
 *
 * 判据先写"改坏会不会红"：
 *   - 广播没送达 B（例如只给发起页刷新）⇒ **B 的 count+1 断言超时红**；
 *   - 两窗共享同一个 context（缓存/会话串味）⇒ 不是多窗语义，测试结构错——故用**两个 context**。
 *
 * 三断言（真机形态）：
 *   点得到   —— 两窗都到"壳就绪"锚（各自独立 context）
 *   请求对   —— 服务端写真发（`POST /api/canvas/text-node` = 201，runner 侧）
 *   结果可见 —— **A、B 两窗**都各自从旧 count 走到 +1（web-first 断言自动重试）
 *
 * 覆盖面：广播接收端在两窗同时生效（甲-2 的自动化版）。
 * 不覆盖面：多窗**同时编辑**的冲突（保存失败档另立 ⑥）；Electron 多窗口（这是两 context）；
 *           冷加载链（甲-2 登记缺口①）。
 * 依据：《记录-20-auto 对照表》v1；`b0df4476`（WS 接收端）；`server-write-realign.spec.ts`
 *   的单窗版（本件是两窗版）。
 * 刀：**外部脚本（不在本文件内），本文件不含变异动作；本次未复跑**。
 *   跑没跑过：**已演练 2026-10-17**——中刀·断 B 网（外部把 `contextB.setOffline(true)` 注入后再跑）。
 *   记录：E 盘《真机-多窗互播-只刀断B网.txt》《真机-多窗与重连-复绿.txt》。
 *   证明到哪：红形状＝B 的 count+1 断言超时（`Expected 64 / Received 63`，20 次重试仍 63），
 *     咬的正是"B 没收到广播"；收刀复绿 `1 passed`。
 *   不证明：**多窗同时编辑**的冲突（保存失败档另立 ⑥）；Electron 多窗口（本件是两个 context）。
 * 环境口径：`网关 8821〔数据根=%TEMP%/2c-e2e/data-a11y；scratch=%TEMP%/2c-e2e/ws-a11y〕
 *   ／vite 5173／浏览器＝npx playwright test 每测自起独立实例`。
 */
test("层2 · 多窗互播：服务端写 ⇒ A、B 两窗都对齐", async ({ browser }) => {
  const contextA = await browser.newContext();
  const contextB = await browser.newContext();
  const pageA = await contextA.newPage();
  const pageB = await contextB.newPage();

  try {
    await bootWorkspace(pageA);
    await bootWorkspace(pageB);
    const countA = await nodeCards(pageA).count();
    const countB = await nodeCards(pageB).count();

    const status = await serverWriteTextNode("多窗互播哨兵");
    expect(status).toBe(201);

    // 广播应当同时送达两窗（各自独立 context，不共享缓存/会话）。
    await expect(nodeCards(pageA)).toHaveCount(countA + 1, { timeout: 8_000 });
    await expect(nodeCards(pageB)).toHaveCount(countB + 1, { timeout: 8_000 });
  } finally {
    await contextA.close();
    await contextB.close();
  }
});
