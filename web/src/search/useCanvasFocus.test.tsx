/** 画布聚焦钩子（`search/useCanvasFocus.ts`）的四条承重契约。
 *
 * 消费者面（搜索面板、全局热键）只看得见「点了结果视口动没动」，看不见钩子内部
 * 的四条纪律——本件以钩子级探针直接钉住它们：
 *
 * 1. **尺寸没量好不许 fit**：未 measured 时视口一次都不动，量好后的下一次请求恰好动一次。
 * 2. **落点参数逐字**：nodes 只含目标 id，留白 0.2、缩放上限 1×、动画 400ms。
 * 3. **卸载作废旧请求**：请求在飞时卸载，之后即使量好了也永不 fit。
 * 4. **实例换代读最新**：rerender 换新视口实例后，落点走新实例、旧实例不被调用。
 *
 * 视口方法由受控替身记录——jsdom 没有布局，**入参即契约**；真机几何不在此件作证。
 * 四个契约各对应一条变异刀：测量闸恒 true、卸载不 dispose、换代读旧闭包、
 * 参数从常量改成 0/2（本条仅作说明，不引用任何外部材料）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render } from "@testing-library/react";

import { useCanvasFocus } from "./useCanvasFocus";
import {
  CANVAS_FOCUS_MAX_MEASURE_RETRIES,
  CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS,
} from "./searchConstants";

interface NodeSize {
  readonly width: number;
  readonly height: number;
}

interface ViewportHandle {
  getInternalNode(nodeId: string): { measured?: Partial<NodeSize> } | undefined;
  fitView(options: unknown): Promise<boolean>;
}

/** 视口替身槽：`vi.hoisted` 必须早于 import 求值，钩子每次渲染都从这里取"当前实例"。 */
const viewportSlot = vi.hoisted(() => ({ current: null as unknown }));

vi.mock("@xyflow/react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@xyflow/react")>();
  return {
    ...actual,
    // 只替换取视口能力的那个口；钩子其余逻辑走真身。
    useReactFlow: (() => viewportSlot.current) as unknown as typeof actual.useReactFlow,
  };
});

const MEASURED_SIZE: NodeSize = { width: 120, height: 80 };

/**
 * 契约值故意写字面量：若改从 `searchConstants` 导入，常量被改坏时断言会跟着漂，
 * 测量闸也就失去了牙齿。
 */
const EXPECTED_FIT_OPTIONS = {
  padding: 0.2,
  maxZoom: 1,
  duration: 400,
} as const;

/** 一整轮测量预算：首次探测之外，最多重试 `CANVAS_FOCUS_MAX_MEASURE_RETRIES` 次。 */
const FULL_RETRY_BUDGET_MS =
  CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS * CANVAS_FOCUS_MAX_MEASURE_RETRIES;

interface ViewportDouble {
  readonly handle: ViewportHandle;
  readonly fitView: ReturnType<typeof vi.fn>;
  readonly getInternalNode: ReturnType<typeof vi.fn>;
}

function createViewportDouble(
  measuredSizes: Readonly<Record<string, NodeSize>>,
): ViewportDouble {
  const fitView = vi.fn(async (_options: unknown) => true);
  const getInternalNode = vi.fn((nodeId: string) => {
    const size = measuredSizes[nodeId];
    return size === undefined ? undefined : { measured: size };
  });
  return {
    handle: { fitView, getInternalNode } as unknown as ViewportHandle,
    fitView,
    getInternalNode,
  };
}

let focusCanvasNode: ((nodeId: string) => void) | null = null;

function FocusProbe(): null {
  focusCanvasNode = useCanvasFocus();
  return null;
}

function requestFocus(nodeId: string): void {
  if (focusCanvasNode === null) throw new Error("探针未挂载：先 render(<FocusProbe />)");
  focusCanvasNode(nodeId);
}

beforeEach(() => {
  vi.useFakeTimers();
  focusCanvasNode = null;
  viewportSlot.current = null;
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("useCanvasFocus", () => {
  it("尺寸没量好不动视口；量好后的下一次请求恰好 fit 一次", () => {
    const viewport = createViewportDouble({});
    viewportSlot.current = viewport.handle;
    render(<FocusProbe />);

    // 第一发：目标始终量不出来，整轮预算走完也不许 fit。
    requestFocus("n-pending");
    vi.advanceTimersByTime(FULL_RETRY_BUDGET_MS);
    expect(viewport.getInternalNode).toHaveBeenCalled();
    expect(viewport.fitView).not.toHaveBeenCalled();

    // 尺寸就绪后的第二发：恰好一次，不多不少。
    viewport.getInternalNode.mockReturnValue({ measured: MEASURED_SIZE });
    requestFocus("n-pending");
    vi.advanceTimersByTime(0);
    expect(viewport.fitView).toHaveBeenCalledTimes(1);
  });

  it("落点参数逐字：nodes 只含目标 id、留白 0.2、缩放上限 1×、动画 400ms", () => {
    const viewport = createViewportDouble({ "n-target": MEASURED_SIZE });
    viewportSlot.current = viewport.handle;
    render(<FocusProbe />);

    requestFocus("n-target");
    vi.advanceTimersByTime(0);

    expect(viewport.fitView).toHaveBeenCalledTimes(1);
    expect(viewport.fitView).toHaveBeenCalledWith({
      nodes: [{ id: "n-target" }],
      ...EXPECTED_FIT_OPTIONS,
    });
  });

  it("请求在飞时卸载：之后即使量好了也永不 fit", () => {
    const viewport = createViewportDouble({});
    viewportSlot.current = viewport.handle;
    render(<FocusProbe />);

    requestFocus("n-orphan");
    vi.advanceTimersByTime(0); // 首次探测已跑：未 measured，挂上重试计时器。
    cleanup();

    // 卸载后才量好：被作废的请求不许再碰视口。
    viewport.getInternalNode.mockReturnValue({ measured: MEASURED_SIZE });
    vi.advanceTimersByTime(FULL_RETRY_BUDGET_MS + CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS);
    expect(viewport.fitView).not.toHaveBeenCalled();
  });

  it("rerender 换新视口实例：落点走新实例，旧实例不被调用", () => {
    const staleViewport = createViewportDouble({}); // 旧实例：量不出尺寸
    const freshViewport = createViewportDouble({ "n-swap": MEASURED_SIZE });
    viewportSlot.current = staleViewport.handle;
    const { rerender } = render(<FocusProbe />);

    // 第一发在旧实例上等尺寸：首次探测未通过，重试计时器还挂着。
    requestFocus("n-swap");
    vi.advanceTimersByTime(0);
    expect(staleViewport.fitView).not.toHaveBeenCalled();

    // 换代：新实例已能量出目标，重试那一拍必须读新实例。
    viewportSlot.current = freshViewport.handle;
    rerender(<FocusProbe />);
    vi.advanceTimersByTime(CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS);

    expect(freshViewport.fitView).toHaveBeenCalledTimes(1);
    expect(freshViewport.fitView).toHaveBeenCalledWith({
      nodes: [{ id: "n-swap" }],
      ...EXPECTED_FIT_OPTIONS,
    });
    expect(staleViewport.fitView).not.toHaveBeenCalled();
  });
});
