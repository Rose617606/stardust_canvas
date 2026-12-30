/** 首页「快捷开始」的收件方 —— 必须挂在 `<ReactFlowProvider>` 里面（UX-07）。
 *
 * ## 为什么在画布里
 *
 * 建节点菜单的锚点＝屏幕坐标 ＋ **画布坐标**；后者只有 provider 内的
 * `useReactFlow().screenToFlowPosition` 算得出来。首页在壳层、拿不到这个上下文，
 * 两边由 `shell/homeQuickStartChannel.ts` 的窗口事件 ＋ 挂起槽连接
 * （与 `search/CanvasFocusBridge.tsx` 逐条同形）。
 *
 * ## 契约
 *
 * - 挂载即消费挂起槽：首页点快捷开始 → 先导航、画布后挂载，请求不许丢；
 * - 落点＝画布容器**视口中心**（与底栏建卡钮同一条取点口径：用户眼睛在中心）；
 * - 只上报坐标与 kind，菜单怎么开由宿主（`CanvasView`）决定——本文件不碰菜单状态。
 */

import { useCallback } from "react";
import { useReactFlow } from "@xyflow/react";
import type { RefObject } from "react";

import {
  useHomeQuickStartRequests,
  type HomeQuickStartKind,
} from "../shell/homeQuickStartChannel";

export interface HomeQuickStartRequest {
  readonly kind: HomeQuickStartKind;
  /** 菜单锚点（屏幕坐标＝容器视口中心）。 */
  readonly screen: { readonly x: number; readonly y: number };
  /** 节点落点（画布坐标，取整——后端坐标过整数闸）。 */
  readonly flow: { readonly x: number; readonly y: number };
}

export interface HomeQuickStartBridgeProps {
  /** 画布容器（`CanvasView` 的 `containerRef`）——量视口中心用。 */
  readonly containerRef: RefObject<HTMLDivElement | null>;
  readonly onRequest: (request: HomeQuickStartRequest) => void;
}

export function HomeQuickStartBridge({
  containerRef,
  onRequest,
}: HomeQuickStartBridgeProps): null {
  const { screenToFlowPosition } = useReactFlow();

  const handle = useCallback(
    (kind: HomeQuickStartKind): void => {
      const element = containerRef.current;
      // 容器不在（极端时序）：宁可不动作，也不拿 0×0 去点一个假锚点。
      if (element === null) return;
      const rect = element.getBoundingClientRect();
      const screen = { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
      const flow = screenToFlowPosition({ x: screen.x, y: screen.y });
      onRequest({
        kind,
        screen,
        flow: { x: Math.round(flow.x), y: Math.round(flow.y) },
      });
    },
    [containerRef, onRequest, screenToFlowPosition],
  );

  useHomeQuickStartRequests(handle);
  return null;
}
