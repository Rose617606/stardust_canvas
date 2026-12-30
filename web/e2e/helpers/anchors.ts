/**
 * 哨兵寻址 helper —— 按锚取元素（桩层／真机层同源口径）。
 *
 * 现版：只查 `data-action-ui-id`（**现行埋点契约套**）。
 * ★ 升级挂账（e1 裁定二 · 2026-10-17，**探时真机核实后落**）：两属性并集
 *   `[data-action-ui-id="X"], [data-testid="X"]`（后者＝本仓自定测试口，卡域为主）；
 *   且落空时报「**两套都找了、都没命中**」（防单边盲区）。
 */
export function byAnchor(anchor: string): HTMLElement {
  const el = document.querySelector(`[data-action-ui-id="${anchor}"]`);
  if (el === null) throw new Error(`锚不存在（action-ui-id 套）：${anchor}`);
  return el as HTMLElement;
}
