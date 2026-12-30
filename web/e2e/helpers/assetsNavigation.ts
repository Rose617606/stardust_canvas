/**
 * 桩层专用入口：从真实入口走到「资产 → 创作资产」。
 *
 * Why 单独抽：M-01／M-02／M-03／M-06 四个哨兵都走同一条入口；入口一变
 * （`home-entry-assets` 从未存在，10-30 IA 又把 `assets-tab-library` 撤了），
 * 四处各写一遍就会各漏一遍。**缺锚立即抛错并指名**——不让缺失退化成 15s 超时。
 *
 * 现行路由（2026-10-30 后）：
 * 侧栏 `shell-nav-item[data-shell-page-id="assets"]` → 资产页 →
 * `assets-section-creative`（Radix Tabs，mousedown 换值，同 `AssetsPage.test.tsx:119`）。
 */
import { fireEvent } from "@testing-library/react";

import { byAnchor } from "./anchors";

export function enterCreativeAssets(): void {
  const navItem = document.querySelector<HTMLElement>(
    '[data-testid="shell-nav-item"][data-shell-page-id="assets"]',
  );
  if (navItem === null) {
    throw new Error(
      '侧栏「资产」导航项不在：期望 [data-testid="shell-nav-item"][data-shell-page-id="assets"]',
    );
  }
  fireEvent.click(navItem);
  // byAnchor 找不到会立即抛「锚不存在…assets-section-creative」，不是等待超时。
  fireEvent.mouseDown(byAnchor("assets-section-creative"));
}
