/** 媒体卡「详细编辑」的测试辅助。
 *
 * 卡面只留媒体与入口；提示词/模型/参数/生成/编辑/连线加工全部搬进「详细编辑」窗
 * （`nodes/MediaDetailDialog.tsx`，Radix Portal 挂到 `document.body`）。
 *
 * 受影响的旧用例统一走这里：
 * - `openMediaDetail()`：点卡面那枚入口（没有就不动——比如状态面/空白卡没画）；
 * - `detailContainer()`：窗内容的查询根（Portal 在 body，`container` 里查不到）。
 */
import { fireEvent, screen } from "@testing-library/react";

/** 卡面入口的 testid（与 `MediaDetailDialog` 的导出一致；测试里直接写串防循环 import）。 */
export const DETAIL_OPEN_TESTID_FOR_TESTS = "media-node-detail-open";

/** 打开「详细编辑」窗；返回是否点到了入口。 */
export function openMediaDetail(): boolean {
  const button = screen.queryByTestId(DETAIL_OPEN_TESTID_FOR_TESTS);
  if (button === null) return false;
  fireEvent.click(button);
  return true;
}

/** 窗内容的查询根。Portal 挂到 body ⇒ 与 `render()` 返回的 container 不是同一棵。 */
export function detailContainer(): HTMLElement {
  return document.body;
}
