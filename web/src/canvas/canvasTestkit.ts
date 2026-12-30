/** 画布集成测的环境垫片（React Flow 要测量/矩阵那几样 jsdom 没有的能力）。
 *
 * 与 `LayoutResizeObserver`（`CanvasView.test.tsx:84`）、`CanvasSearchOverlay.test.tsx` 里那两份是**同一套**——
 * 这两处本轮**没动**（本次改动只碰建组那几件，不去动别人家的测试文件），所以这里是第三份。
 * 抽成模块是为了让新测试（`CanvasView.group.test.tsx`）不再手抄一遍；
 * 将来要收口就三处一起换成它（记录在"没做"清单里）。
 */

import { vi } from "vitest";

export const FLOW_WIDTH = 800;
export const FLOW_HEIGHT = 600;
export const NODE_WIDTH = 160;
export const NODE_HEIGHT = 80;

class LayoutResizeObserver implements ResizeObserver {
  private readonly callback: ResizeObserverCallback;
  private readonly notified = new Set<Element>();

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
  }

  observe(target: Element): void {
    if (this.notified.has(target)) return;
    this.notified.add(target);
    const rect = target.getBoundingClientRect();
    const contentRect = {
      x: rect.x,
      y: rect.y,
      top: rect.top,
      left: rect.left,
      right: rect.right,
      bottom: rect.bottom,
      width: rect.width,
      height: rect.height,
      toJSON: () => ({}),
    };
    this.callback([{ target, contentRect } as unknown as ResizeObserverEntry], this);
  }

  unobserve(target: Element): void {
    this.notified.delete(target);
  }

  disconnect(): void {
    this.notified.clear();
  }
}

// jsdom 也没有 `DOMMatrixReadOnly`——xyflow 的 `updateNodeInternals` 拿它从
// 视口的 computed transform 里抠出 zoom。
class DOMMatrixReadOnlyShim {
  readonly m22: number;

  constructor(transform?: string) {
    const scale = /scale\(([-0-9.]+)\)/.exec(transform ?? "");
    const matrix = /matrix\(([^)]+)\)/.exec(transform ?? "");
    this.m22 = scale ? Number(scale[1]) : matrix ? Number(matrix[1].split(",")[3]) : 1;
  }
}

/** 元素量出来的宽高（jsdom 里没有排版引擎，只能照规矩编）。
 *
 * ★ 顺序：**先看元素自己声明的行内宽高，再落到固定框**。Why 不能一律给固定框：
 * React Flow 会拿量到的尺寸回写节点（`useCanvasDocument.onNodesChange` 的
 * `dimensions` 分支：`target.size = dimensions`，群组再并进 `sizes[mode]`），
 * 而**声明了尺寸的节点**（群组框：`width`/`height` → 行内 `style`）在浏览器里量出来
 * 就是它自己声明的那个数——一律回 160×80 会把本地刚算出来的组几何**覆盖成一个假数**，
 * 于是"落盘 file 里的组框尺寸"这一格就再也钉不住了（真机上是幂等回写：量到 608 写回 608）。
 */
function measuredSize(element: Element): { width: number; height: number } {
  if (element.classList?.contains("react-flow")) {
    return { width: FLOW_WIDTH, height: FLOW_HEIGHT };
  }
  if (!element.classList?.contains("react-flow__node")) {
    return { width: 0, height: 0 };
  }
  const declaredWidth = Number.parseFloat((element as HTMLElement).style?.width ?? "");
  const declaredHeight = Number.parseFloat((element as HTMLElement).style?.height ?? "");
  return {
    width: Number.isFinite(declaredWidth) ? declaredWidth : NODE_WIDTH,
    height: Number.isFinite(declaredHeight) ? declaredHeight : NODE_HEIGHT,
  };
}

/** 装三样垫片：ResizeObserver、DOMMatrixReadOnly、元素尺寸读取。 */
export function installLayoutShim(): void {
  vi.stubGlobal("ResizeObserver", LayoutResizeObserver);
  vi.stubGlobal("DOMMatrixReadOnly", DOMMatrixReadOnlyShim);
  Element.prototype.getBoundingClientRect = function getBoundingClientRect(this: Element): DOMRect {
    const { width, height } = measuredSize(this);
    return {
      x: 0,
      y: 0,
      top: 0,
      left: 0,
      right: width,
      bottom: height,
      width,
      height,
      toJSON: () => ({}),
    } as DOMRect;
  };
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get(this: HTMLElement): number {
      return measuredSize(this).width;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: HTMLElement): number {
      return measuredSize(this).height;
    },
  });
}
