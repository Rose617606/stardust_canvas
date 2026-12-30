import { test, expect } from "@playwright/test";
import { bootWorkspace, canvasNodeCountOnDisk, createTextCard, nodeCards } from "./helpers/realKit";

/**
 * 哨兵 · 画布闭环（真机层）—— 建卡 → 落盘 → 重载不丢。
 *
 * 判据源头：E 盘《记录-23-auto-刀1探-判据预写》§一＋§六 读数（探于 2026-10-17 凌晨跑通）：
 *   ① 建卡上屏（节点 1）→ ③ 落盘（canvas.json 439B 含 1 节点）→ ④ 重载不丢（仍 1）。
 *
 * 三断言（真机形态）：
 *   点得到   —— 双击 →「文本」可从真布局点到（探时已验；本哨兵保持同路径）
 *   请求对   —— 建卡经真实链路落盘：**盘上 canvas.json 真出现节点**（fs 轮询）
 *   结果可见 —— 卡上屏；**重载后仍在**（前后 count 相等——相对量，抗工作区残留）
 *
 * 覆盖面：闭环主链（成功档；单页）。
 * 不覆盖面：多页/多窗；编辑入口（探②观察：双击＝选中、**编辑入口待定**——入口定了再立哨兵）；
 *           失败档；反档（记录-23 §六 ⑦：造法重设计在下批）。
 * 依据：《记录-20-auto 对照表》v1；`记录-23`（判据预写＋读数）。
 * 有牙：待演练（阴性对照——重载后故意改盘 ⇒ "不丢"必红；随首跑补）。
 */
test("层2 · 画布闭环：建卡 → 落盘 → 重载不丢", async ({ page }) => {
  await bootWorkspace(page);

  // ① 建卡
  await createTextCard(page);

  // ③ 请求对（真落盘）：轮询盘上文件真含节点
  await expect.poll(() => canvasNodeCountOnDisk(), { timeout: 5_000 }).toBeGreaterThanOrEqual(1);
  const countBeforeReload = await nodeCards(page).count();
  expect(countBeforeReload).toBeGreaterThanOrEqual(1);

  // ④ 结果可见（重载不丢）——前后相对量相等
  await page.reload();
  await bootWorkspace(page);
  await expect(nodeCards(page)).toHaveCount(countBeforeReload);
});
