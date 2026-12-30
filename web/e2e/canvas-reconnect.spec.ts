import { test, expect } from "@playwright/test";
import { bootWorkspace, nodeCards, serverWriteTextNode } from "./helpers/realKit";

/**
 * 哨兵 · 断线重连（真机层）：B 窗断网期间发生的服务端写，**复网后 B 能自己追平**。
 *
 * 判据先写"改坏会不会红"：
 *   - 复网后**不重新拉取/不补广播** ⇒ B 的 `count+1` 断言在 15s 内永远等不到 ⇒ 红；
 *   - 断网根本没生效 ⇒ 这条会"假装测了断线"——所以断网期间**必须留一条观测**
 *     （B 的 count 未变），并把它标成"观测"而非断言（不等待一个不会来的东西）。
 *
 * ★ 资料口径（e1 2026-10-17）：**不能靠"等一个不会来的东西"**——所以：
 *   断网阶段只做**一次**观测（不 sleep、不 poll 一个负结果）；
 *   复网阶段等的是**正向可观测信号**（B 的节点数 +1）。
 *
 * 三断言（真机形态）：
 *   点得到   —— B 到"壳就绪"锚；断网/复网由 Playwright context 切换
 *   请求对   —— 服务端写真发（201）
 *   结果可见 —— **复网后 B 自己对齐**（count → +1）
 *
 * 覆盖面：断线→复网后的追平（单窗；真网关真 WS）。
 * 不覆盖面：断网期间 UI 的"重连中"提示（本仓可能没有）；长时间断网的后退策略细节；多窗。
 * 依据：《记录-20-auto 对照表》v1；`b0df4476`（WS 接收端）；Fowler《Asynchronous Behavior》
 *   （无回执异步必须落成可观测信号再等）。
 * 有牙：已演练——**中刀·保持断网不复网**（注释掉 `setOffline(false)`）⇒ 复网断言超时红
 *   （`Expected 67 / Received 66`，15s 内 20+ 次仍 66）。恢复后 `1 passed`（连跑 ④ 2 passed）。
 *   证据＝E 盘《真机-断线重连-只刀不复网.txt》《…复绿.txt》。
 * 环境口径：`网关 8821〔数据根=%TEMP%/2c-e2e/data-a11y；scratch=%TEMP%/2c-e2e/ws-a11y〕
 *   ／vite 5173／浏览器＝npx playwright test 每测自起独立实例`。
 */
test("层2 · 断线重连：B 断网 → 服务端写 → 复网 ⇒ B 自己追平", async ({ browser }) => {
  const contextB = await browser.newContext();
  const pageB = await contextB.newPage();

  try {
    await bootWorkspace(pageB);
    const countBefore = await nodeCards(pageB).count();

    // 断网（WebSocket 也会断）。
    await contextB.setOffline(true);

    const status = await serverWriteTextNode("断线重连哨兵");
    expect(status).toBe(201);

    // **观测（非断言）**：断网期间 B 不该变——只读一次，不等待、不 poll 负结果。
    const countWhileOffline = await nodeCards(pageB).count();
    expect(countWhileOffline).toBe(countBefore);

    // 复网：等**正向可观测信号**（节点数 +1），而不是等"网络恢复"这个内部状态。
    await contextB.setOffline(false);
    await expect(nodeCards(pageB)).toHaveCount(countBefore + 1, { timeout: 15_000 });
  } finally {
    await contextB.close();
  }
});
