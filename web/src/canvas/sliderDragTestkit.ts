/** 拖 Radix 滑杆的**夹具**（测试用；2026-10-11 链A·包A9 订正批复核抓出拖拽路静默后抽）。
 *
 * 与 `canvasTestkit.ts` 同一性质：**环境垫片，不是被测对象的替身**——被测的组件、
 * 落盘链、Radix 自己的指针逻辑全走真代码，这里只补 jsdom 欠的两样。
 *
 * ## 为什么非要这两样（少一样，拖拽那一格就假绿/假红）
 *
 * 1. **根的 `getBoundingClientRect` 必须是真的**：Radix 从它算"指针落在哪一档"
 *    （`@radix-ui/react-slider/dist/index.mjs` 的 `getValueFromPointer(event.clientX)`），
 *    jsdom 默认回全 0 的框 ⇒ 拖到哪儿都算 min。
 * 2. **`setPointerCapture`/`hasPointerCapture` 要跟着 `pointerId` 走**：Radix 的
 *    `onPointerMove`/`onPointerUp` 头一句就是
 *    `if (target.hasPointerCapture(event.pointerId))`（同上 `:378`/`:382`）——
 *    捕获不成立，移动与松手**整段不响**（这一格实打实骗过一版夹具：三段都派给拇指，
 *    于是"拖轨道"假红）。
 * 3. **三段事件都派在"按下时拿到捕获"的那个元素上**：真浏览器里 `setPointerCapture`
 *    之后，该 pointerId 的后续事件**改投给捕获元素**——夹具照真路走。
 */

import { fireEvent } from "@testing-library/react";

/** 本夹具假定的轨道宽度（px）；拖到 `clientX = 这个值` 就是拖到 max。 */
export const SLIDER_TRACK_WIDTH_PX = 160;

/** 给滑杆根一个真尺寸的框（`getValueFromPointer` 读的就是它）。 */
export function stubSliderRect(element: Element): void {
  element.getBoundingClientRect = () =>
    ({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: SLIDER_TRACK_WIDTH_PX,
      bottom: 8,
      width: SLIDER_TRACK_WIDTH_PX,
      height: 8,
      toJSON: () => ({}),
    }) as DOMRect;
}

/** 装一套"指针捕获"（jsdom 没有真实现）：`setPointerCapture` 记下 pointerId，
 *  `hasPointerCapture` 按 id 回答——够 Radix 那两句 if 成立。 */
export function installPointerCapture(element: Element): void {
  const captured = new Set<number>();
  Object.assign(element, {
    setPointerCapture: (pointerId: number) => {
      captured.add(pointerId);
    },
    releasePointerCapture: (pointerId: number) => {
      captured.delete(pointerId);
    },
    hasPointerCapture: (pointerId: number) => captured.has(pointerId),
  });
}

/**
 * 把滑杆拖到**最右端**（值 = max）。
 *
 * `startTarget`＝按下时的那颗元素（拇指或轨道）——它同时是捕获元素，三段事件都派给它。
 * `thumbSelector` 用来在新渲染里重新取"当下的"元素（React 每次渲染都可能换节点）。
 */
export function dragSliderToMax(startTarget: Element): void {
  stubSliderRect(startTarget.closest("[data-slot=slider]") ?? startTarget);
  installPointerCapture(startTarget);
  const pointerId = 1;
  fireEvent.pointerDown(startTarget, { pointerId, clientX: 0 });
  fireEvent.pointerMove(startTarget, { pointerId, clientX: SLIDER_TRACK_WIDTH_PX });
  fireEvent.pointerUp(startTarget, { pointerId, clientX: SLIDER_TRACK_WIDTH_PX });
}
