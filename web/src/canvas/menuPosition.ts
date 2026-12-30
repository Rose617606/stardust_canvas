/** 浮层（建节点菜单 / 右键菜单）的视口夹取 —— `useClampedMenuPosition` 的最小版。
 *
 * 抽出来单列的原因：画布上现在有两张浮层都要夹（建节点菜单——工具栏朝上/双击朝下、右键节点的菜单），
 * 一份重复写两遍必然漂（工程规范第 4 条）。
 * ★ 建节点菜单由底部工具栏打开、**朝上开**（`side="top"`）——那一档
 *   只夹 x（高度按 0 算），见 `AddNodeMenu` 的 `clamped`。
 */

/** 距视口边缘的最小空隙。 */
export const MENU_VIEWPORT_MARGIN_PX = 8;

export interface MenuSize {
  width: number;
  height: number;
}

/** 把菜单左上角夹回视口内。菜单比视口还大时，退到左上角空隙处（不回负数）。 */
export function clampMenuPosition(
  requested: { x: number; y: number },
  size: MenuSize,
): { x: number; y: number } {
  const maxX = window.innerWidth - size.width - MENU_VIEWPORT_MARGIN_PX;
  const maxY = window.innerHeight - size.height - MENU_VIEWPORT_MARGIN_PX;
  return {
    x: Math.min(
      Math.max(requested.x, MENU_VIEWPORT_MARGIN_PX),
      Math.max(maxX, MENU_VIEWPORT_MARGIN_PX),
    ),
    y: Math.min(
      Math.max(requested.y, MENU_VIEWPORT_MARGIN_PX),
      Math.max(maxY, MENU_VIEWPORT_MARGIN_PX),
    ),
  };
}
