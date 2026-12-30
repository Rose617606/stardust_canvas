/** 画布对齐虚线的渲染层 —— `NodeAlignmentGuides`。
 *
 * 线段按 viewport transform 换算成屏幕坐标；`kind === "alignment"` 的线
 * 拉成**整幅宽/高**（`x1 = 0%` / `x2 = 100%`），其余段画端帽。本仓目前只有
 * alignment 一种（space 分布线未做），所以每条都按整幅画。
 *
 * 虚线色取 `--accent`（画布橙信号灯）。
 */

import type { AlignmentGuideFrame } from "./useCanvasAlignmentGuides";

const GUIDE_STROKE = "var(--accent)";
// 虚线节奏 2 实 3 虚是既定视觉值，不是可自由发挥的装饰。
const GUIDE_DASH = "2 3";
const GUIDE_STROKE_WIDTH = 1;

export function CanvasAlignmentGuidesOverlay({
  frame,
}: {
  frame: AlignmentGuideFrame;
}) {
  if (frame.guides.length === 0) return null;
  const [tx, ty, zoom] = frame.transform;
  return (
    <svg
      className="pointer-events-none absolute inset-0 z-[60] h-full w-full"
      // ★ SVG 是 replaced element：只写 `inset-0` 且 width/height:auto 时，
      // 浏览器按固有尺寸 300×150 画，不跟容器拉伸（真机逮到：虚线 y 坐标 >150
      // 被裁掉，DOM 有 line 但屏幕上看不见）。显式给 100% 两轴。
      width="100%"
      height="100%"
      data-action-ui-id="canvas.alignment-guides"
      data-testid="canvas-alignment-guides"
      aria-hidden="true"
    >
      {frame.guides.map((guide, index) => {
        const vertical = guide.x1 === guide.x2;
        const horizontal = guide.y1 === guide.y2;
        if (vertical) {
          const x = guide.x1 * zoom + tx;
          return (
            <line
              key={`${index}-x`}
              x1={x}
              y1={0}
              x2={x}
              y2="100%"
              stroke={GUIDE_STROKE}
              strokeWidth={GUIDE_STROKE_WIDTH}
              strokeDasharray={GUIDE_DASH}
            />
          );
        }
        if (horizontal) {
          const y = guide.y1 * zoom + ty;
          return (
            <line
              key={`${index}-y`}
              x1={0}
              y1={y}
              x2="100%"
              y2={y}
              stroke={GUIDE_STROKE}
              strokeWidth={GUIDE_STROKE_WIDTH}
              strokeDasharray={GUIDE_DASH}
            />
          );
        }
        return null;
      })}
    </svg>
  );
}
