/** 画布视口定位：把视口挪到指定节点上——留白 0.2、动画 400ms、单节点缩放上限 1×。
 *
 * **两条承重事实：**
 *
 * 1. **只挪视口、不选中节点**——这条链路唯一碰的是视口；选择状态归画布自己管，
 *    本钩子的入参只有节点 id，没有"选中"这个口子。
 * 2. **尺寸没量好就不 fit**——节点还没量出宽高时包围盒是 0×0，fit 会算出荒唐缩放；
 *    所以要把"等 measured"这一格交给调度器轮询，量不出来就放弃，宁可视口不动。
 *
 * 调用方必须站在画布 Provider 里（本钩子依赖 `useReactFlow`）；跨层来的请求
 * 先经 `canvasFocusChannel` 收口，再由桥接件转成一次本钩子的调用。
 */

import { useCallback, useEffect, useRef } from "react";
import { useReactFlow } from "@xyflow/react";
import { createCanvasFocusScheduler, type CanvasFocusScheduler } from "./canvasFocusScheduler";
import {
  CANVAS_FOCUS_DURATION_MS,
  CANVAS_FOCUS_MAX_ZOOM,
  CANVAS_FOCUS_PADDING,
} from "./searchConstants";

/** 搜索定位的起跑延迟（毫秒）：点击即开始等尺寸，不需要额外等待。 */
export const SEARCH_FOCUS_DELAY_MS = 0;

type ReactFlowHandle = ReturnType<typeof useReactFlow>;

/** 一个节点的宽高是否都已落进 React Flow 的内部记录。 */
function isNodeMeasured(instance: ReactFlowHandle, nodeId: string): boolean {
  const measured = instance.getInternalNode(nodeId)?.measured;
  return Boolean(measured && measured.width && measured.height);
}

/** 目标里只要有一个没量好就不能 fit：0×0 的包围盒会把缩放带偏。 */
function areAllNodesMeasured(instance: ReactFlowHandle, nodeIds: readonly string[]): boolean {
  return nodeIds.every((nodeId) => isNodeMeasured(instance, nodeId));
}

/** 带视口动画落到目标节点的包围盒上。 */
function moveViewportToNodes(instance: ReactFlowHandle, nodeIds: readonly string[]): void {
  void instance.fitView({
    nodes: nodeIds.map((nodeId) => ({ id: nodeId })),
    padding: CANVAS_FOCUS_PADDING,
    maxZoom: CANVAS_FOCUS_MAX_ZOOM,
    duration: CANVAS_FOCUS_DURATION_MS,
  });
}

/** 装配调度器：测量判据与落点动作都从同一个读取口取"当前这一代"实例。 */
function createViewportScheduler(readInstance: () => ReactFlowHandle): CanvasFocusScheduler {
  return createCanvasFocusScheduler({
    isMeasured: (nodeIds) => areAllNodesMeasured(readInstance(), nodeIds),
    fit: ({ nodeIds }) => moveViewportToNodes(readInstance(), nodeIds),
  });
}

export function useCanvasFocus(): (nodeId: string) => void {
  const reactFlow = useReactFlow();

  // Why 收进 ref：调度器在组件生命周期里只建一次，而它的闭包必须读到最近一次
  // 渲染拿到的实例——旧闭包捕获旧 store 的风险由这个"最新一份"消除。
  const latestReactFlowRef = useRef(reactFlow);
  latestReactFlowRef.current = reactFlow;

  // Why 懒建而不是 useMemo：调度器自带计时器与请求 token，实例的存续必须与组件
  // 同寿，不能押在 React 对缓存是否保留的策略上。
  const schedulerRef = useRef<CanvasFocusScheduler | null>(null);
  const ensureScheduler = (): CanvasFocusScheduler => {
    let scheduler = schedulerRef.current;
    if (scheduler === null) {
      scheduler = createViewportScheduler(() => latestReactFlowRef.current);
      schedulerRef.current = scheduler;
    }
    return scheduler;
  };
  const scheduler = ensureScheduler();

  useEffect(() => {
    // 组件卸载时作废在飞的请求：计时器撤掉、token 换新，之后到的回调一律无效。
    return () => {
      scheduler.dispose();
    };
  }, [scheduler]);

  return useCallback(
    (nodeId: string): void => {
      scheduler.request({ nodeIds: [nodeId], delayMs: SEARCH_FOCUS_DELAY_MS });
    },
    [scheduler],
  );
}
