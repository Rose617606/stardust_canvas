import { test, expect } from "@playwright/test";
import {
  bootWorkspace,
  canvasJsonMtimeMs,
  countCanvasUpdatedFrames,
  createTextCard,
  nodeCards,
  serverWriteTextNode,
} from "./helpers/realKit";

/**
 * 哨兵 · 服务端写 ⇒ 页面自动对齐（真机层）—— ★ **甲后新判据**（`记录-16` 那个病的治本守卫）。
 *
 * 判据源头：E 盘《记录-23-auto-刀1探-判据预写》§二 ⑤⑥＋§六读数（探于 2026-10-17 凌晨）：
 *   ⑤ 服务端写（runner 直打网关，不经页面）⇒ **1.5s 内节点 1→2 自动上屏**、收 `canvas_updated` 帧=1；
 *   ⑥ 页面自身拖卡保存 ⇒ 新增帧 **0**、新增 GET **0**（自触发回环不发生）。
 * ★ 分界值（e1 2026-10-17 建议）：**≤3s**（首测 1.5s，留余量）。
 *
 * 覆盖面：单页对齐主链（无未保存改动档——正档）＋无回环（相对量断言，抗工作区残留）。
 * 不覆盖面：反档（有未保存改动 ⇒ "按兵不动"——`记录-23` §六⑦ 造法重设计在下批）；
 *           多窗互播（甲-2 双窗已实测，本哨兵不重复）；冷加载链（甲-2 登记缺口①）。
 * 依据：《记录-20-auto 对照表》v1；`记录-23`；甲-2 `b0df4476`（接收端与判据来源）。
 * 有牙：待演练（阴性对照——断开广播 ⇒ "对齐"必红；随首跑补）。
 */

test("层2 · 服务端写 ⇒ 页面自动对齐（≤3s；首测 1.5s）", async ({ page }) => {
  const frames = countCanvasUpdatedFrames(page); // ★ 必须 goto 前挂
  await bootWorkspace(page);
  await createTextCard(page); // 先有一张卡（相对量基线）
  const before = await nodeCards(page).count();

  const status = await serverWriteTextNode("服务端写·对齐哨兵");
  expect(status).toBe(201); // 请求对（服务端侧）

  // 结果可见：≤3s 内页面**无人操作**自己多出这张卡
  await expect(nodeCards(page)).toHaveCount(before + 1, { timeout: 3_000 });
  // 机制物证：广播帧至少一发
  expect(frames()).toBeGreaterThanOrEqual(1);
});

test("层2 · 无回环：页面自身保存不收自己的帧", async ({ page }) => {
  const frames = countCanvasUpdatedFrames(page); // ★ goto 前挂
  await bootWorkspace(page);
  await createTextCard(page);
  const framesAfterCreate = frames();
  const mtimeBefore = canvasJsonMtimeMs();

  // 拖卡（页面自身动作 ⇒ 触发 80ms 防抖保存）
  // ★ 2026-10-17 复跑归因后修（两处）：
  //   1) 原来取 `.first()`＝**最老的卡**，工作区积累后它可能已在视口外 ⇒ 改取 `.last()`
  //      （刚 `createTextCard` 建的那张，必然落在空点上、在视口内）；
  //   2) 原来起点写死 `box.y + 16`——那是按"卡高 48px、zoom 0.77"调的；工作区积累后
  //      fitView 把 zoom 压到 ~0.19（卡只有 27×12px 实测），**+16 落到卡外**，
  //      `elementFromPoint`＝`react-flow__pane` ⇒ 拖的是画布、零保存请求 ⇒ "mtime 变"假红。
  //      改从**卡中心**起拖（任何缩放下都在卡内）。
  //   ★ **绕法声明（e1 2026-10-17 裁定）**：这是绕法；**根治＝每测重建工作区**
  //     （Fowler《Eradicating Non-Determinism》"Lack of Isolation"／Playwright 最佳实践
  //     "每测独立数据"）。写死像素偏移在 zoom 变化时必脆（实测 zoom 0.19 时卡仅 27×12px）。
  const card = nodeCards(page).last();
  const box = await card.boundingBox();
  if (box !== null) {
    const startX = box.x + box.width / 2;
    const startY = box.y + box.height / 2;
    await page.mouse.move(startX, startY);
    await page.mouse.down();
    await page.mouse.move(startX + 120, startY + 80, { steps: 12 });
    await page.mouse.up();
  }

  // ★ 先证"保存真发生了"（mtime 变）——否则"没保存所以也没帧"是假绿
  await expect.poll(() => canvasJsonMtimeMs(), { timeout: 5_000 }).not.toBe(mtimeBefore);
  // 再断言：期间新增 `canvas_updated` 帧 = 0（自触发回环不发生）
  expect(frames() - framesAfterCreate).toBe(0);
});
