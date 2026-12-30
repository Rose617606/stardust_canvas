/** 首页「快捷开始」→ 画布的**跨层通道**（UX-07）。
 *
 * ## 为什么需要它
 *
 * 第 5.1 节要求首页给四个真动作（新建图片／新建视频／写文本／导入素材），不是
 * 再列一遍侧栏。首页住在壳层、画布住在工作台页，两边没有共享状态；建节点菜单的
 * 宿主是画布（`canvas/CanvasView.tsx` 的 `addNodeMenu` state，锚点要画布坐标）。
 * ⇒ 走窗口事件 ＋ 挂起槽，与 `search/canvasFocusChannel.ts` **逐条同形**
 * ——本文件是第三个消费者，不是新造机制。
 *
 * ## 时序（承重格）
 *
 * 首页点快捷开始 → 先 `navigate("workspace")`、画布随 React 提交才挂载 ⇒ **事件必然
 * 早于监听者**。只发事件会丢（=跳过去但没开菜单）。⇒ 模块级挂起槽存**最新一条**，
 * 画布挂载时消费；监听者在听时收到也把槽清掉，避免下次挂载重放。
 *
 * ## 输入校验
 *
 * 事件是任何脚本都能派的（外部输入）⇒ `detail` 只认四种 kind，其余拒收并告警
 * （工程底线 5/7：先校验再处理、不静默失败）。
 */

import { useEffect } from "react";

/** 事件名：照用仓内 `stardust:` 族（同 `CANVAS_FOCUS_EVENT`／`SUPPORT_PANEL_EVENT`）。 */
export const HOME_QUICK_START_EVENT = "stardust:home-quick-start";

/** 四种快捷开始（与第 5.1 节的四个入口一一对应）。 */
export type HomeQuickStartKind = "image" | "video" | "text" | "import";

const HOME_QUICK_START_KINDS: readonly HomeQuickStartKind[] = [
  "image",
  "video",
  "text",
  "import",
];

function isHomeQuickStartKind(value: unknown): value is HomeQuickStartKind {
  return (
    typeof value === "string" &&
    (HOME_QUICK_START_KINDS as readonly string[]).includes(value)
  );
}

/** 挂起槽：只存最新一条（连点两下时最后一次算数）。 */
let pendingKind: HomeQuickStartKind | null = null;

/** 首页调：记挂起槽并派事件。调用方负责先/后导航到工作台（两序都成立）。 */
export function requestHomeQuickStart(kind: HomeQuickStartKind): void {
  if (!isHomeQuickStartKind(kind)) {
    // 不静默（工程底线 7）：正常路径只有四个常量，走到这里是调用方传错。
    console.warn("[home-quick-start] 收到未知的快捷开始类型，已忽略", kind);
    return;
  }
  pendingKind = kind;
  window.dispatchEvent(new CustomEvent<HomeQuickStartKind>(HOME_QUICK_START_EVENT, { detail: kind }));
}

/** 画布/测试调：取走挂起槽（取一次即清）。 */
export function consumeHomeQuickStart(): HomeQuickStartKind | null {
  const kind = pendingKind;
  pendingKind = null;
  return kind;
}

/** 画布侧收件钩子：挂载即消费挂起槽；在听期间收到事件也交给 handler。 */
export function useHomeQuickStartRequests(
  handler: (kind: HomeQuickStartKind) => void,
): void {
  useEffect(() => {
    const onEvent = (event: Event): void => {
      const detail = (event as CustomEvent<unknown>).detail;
      if (!isHomeQuickStartKind(detail)) return;
      // 在听 ⇒ 槽里那条已经通过本事件送达，清掉防重放（同 canvasFocusChannel）。
      pendingKind = null;
      handler(detail);
    };
    window.addEventListener(HOME_QUICK_START_EVENT, onEvent);
    const pending = consumeHomeQuickStart();
    if (pending !== null) handler(pending);
    return () => window.removeEventListener(HOME_QUICK_START_EVENT, onEvent);
  }, [handler]);
}
