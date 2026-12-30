/** 画布对齐虚线 —— 纯函数单测。
 *
 * 期望值来源：`压缩归档` 的
 * `resolveNodeAlignmentSnap`、`alignmentGuides`
 *、`getAlignmentReferenceIds`。
 * 每个 `it` 对应一条判据；删掉对应映射当场红。
 */

import { createElement } from "react";
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  ALIGNMENT_RELEASE_DISTANCE_PX,
  ALIGNMENT_SNAP_DISTANCE_PX,
  alignmentGuides,
  getAlignmentReferenceIds,
  resolveNodeAlignmentSnap,
  unionAlignmentRect,
  type AlignmentNode,
  type AlignmentReference,
} from "./alignmentGuides";
import { CanvasAlignmentGuidesOverlay } from "./CanvasAlignmentGuidesOverlay";

const VIEWPORT = { x: 0, y: 0, width: 1000, height: 800 };

function reference(id: string, rect: Omit<AlignmentReference, "id">): AlignmentReference {
  return { id, ...rect };
}

describe("resolveNodeAlignmentSnap：吸附与虚线", () => {
  it("左锚点在 5px 内 ⇒ 吸到参照左边缘，并给一条竖直虚线", () => {
    const result = resolveNodeAlignmentSnap({
      movingBounds: { x: 104, y: 100, width: 50, height: 50 },
      references: [reference("r1", { x: 100, y: 200, width: 100, height: 100 })],
      viewport: VIEWPORT,
      zoom: 1,
    });
    expect(result.delta).toEqual({ x: -4, y: 0 });
    expect(result.guides).toContainEqual({
      kind: "alignment",
      x1: 100,
      x2: 100,
      y1: 100,
      y2: 300,
    });
    expect(result.locks.x).toContain("align:r1:0:0");
  });

  it("超过 5px ⇒ 不吸、无虚线", () => {
    const result = resolveNodeAlignmentSnap({
      movingBounds: { x: 106, y: 100, width: 50, height: 50 },
      references: [reference("r1", { x: 100, y: 200, width: 100, height: 100 })],
      viewport: VIEWPORT,
      zoom: 1,
    });
    expect(result.delta).toEqual({ x: 0, y: 0 });
    expect(result.guides).toEqual([]);
  });

  it("屏幕阈值随 zoom 走：世界坐标 4px、zoom=2 ⇒ 8px 超 5px，不吸", () => {
    const result = resolveNodeAlignmentSnap({
      movingBounds: { x: 104, y: 100, width: 50, height: 50 },
      references: [reference("r1", { x: 100, y: 200, width: 100, height: 100 })],
      viewport: VIEWPORT,
      zoom: 2,
    });
    expect(result.delta.x).toBe(0);
  });

  it("已锁候选在 8px 内保留（release 比 snap 宽）", () => {
    const input = {
      movingBounds: { x: 106, y: 100, width: 50, height: 50 },
      references: [reference("r1", { x: 100, y: 200, width: 100, height: 100 })],
      viewport: VIEWPORT,
      zoom: 1,
    };
    const unlocked = resolveNodeAlignmentSnap(input, {});
    expect(unlocked.delta.x).toBe(0);
    const retained = resolveNodeAlignmentSnap(input, { x: "align:r1:0:0" });
    expect(retained.delta.x).toBe(-6);
    expect(retained.guides.length).toBeGreaterThan(0);
  });

  it("同时对齐 x/y 两轴 ⇒ 两轴都吸、两轴都给锁", () => {
    const result = resolveNodeAlignmentSnap({
      movingBounds: { x: 104, y: 304, width: 50, height: 50 },
      references: [reference("r1", { x: 100, y: 300, width: 100, height: 100 })],
      viewport: VIEWPORT,
      zoom: 1,
    });
    expect(result.delta).toEqual({ x: -4, y: -4 });
    expect(result.locks).toEqual({
      x: expect.stringContaining("align:r1:0:0"),
      y: expect.stringContaining("align:r1:0:0"),
    });
  });

  it("视口外的参照不参与吸附（先 intersectsViewport 过滤）", () => {
    const result = resolveNodeAlignmentSnap({
      movingBounds: { x: 104, y: 100, width: 50, height: 50 },
      references: [reference("off", { x: 2000, y: 200, width: 100, height: 100 })],
      viewport: VIEWPORT,
      zoom: 1,
    });
    expect(result.delta).toEqual({ x: 0, y: 0 });
    expect(result.guides).toEqual([]);
  });

  it("bypass / 非法 zoom / 被拖框不在视口内 ⇒ 全空", () => {
    const base = {
      movingBounds: { x: 104, y: 100, width: 50, height: 50 },
      references: [reference("r1", { x: 100, y: 200, width: 100, height: 100 })],
      viewport: VIEWPORT,
      zoom: 1,
    };
    expect(resolveNodeAlignmentSnap({ ...base, bypass: true }).delta).toEqual({ x: 0, y: 0 });
    expect(resolveNodeAlignmentSnap({ ...base, zoom: 0 }).delta).toEqual({ x: 0, y: 0 });
    expect(
      resolveNodeAlignmentSnap({
        ...base,
        movingBounds: { x: -200, y: -200, width: 20, height: 20 },
      }).delta,
    ).toEqual({ x: 0, y: 0 });
  });

  it("常数：snap=5、release=8", () => {
    expect(ALIGNMENT_SNAP_DISTANCE_PX).toBe(5);
    expect(ALIGNMENT_RELEASE_DISTANCE_PX).toBe(8);
  });
});

describe("alignmentGuides：虚线段", () => {
  it("竖直段从被拖节点上沿拉到参照下沿（含两节点之间的空白）", () => {
    const guides = alignmentGuides(
      { x: 100, y: 50, width: 50, height: 50 },
      [reference("r1", { x: 100, y: 200, width: 100, height: 100 })],
      VIEWPORT,
      "x",
    );
    expect(guides).toContainEqual({
      kind: "alignment",
      x1: 100,
      x2: 100,
      y1: 50,
      y2: 300,
    });
  });

  it("水平段同理", () => {
    const guides = alignmentGuides(
      { x: 50, y: 100, width: 50, height: 50 },
      [reference("r1", { x: 200, y: 100, width: 100, height: 100 })],
      VIEWPORT,
      "y",
    );
    expect(guides).toContainEqual({
      kind: "alignment",
      y1: 100,
      y2: 100,
      x1: 50,
      x2: 300,
    });
  });

  it("没有相等锚点 ⇒ 空表", () => {
    expect(
      alignmentGuides(
        { x: 100, y: 50, width: 50, height: 50 },
        [reference("r1", { x: 101, y: 200, width: 100, height: 100 })],
        VIEWPORT,
        "x",
      ),
    ).toEqual([]);
  });
});

describe("getAlignmentReferenceIds：参照节点集合", () => {
  function node(overrides: Partial<AlignmentNode> & Pick<AlignmentNode, "id">): AlignmentNode {
    return { x: 0, y: 0, width: 100, height: 100, ...overrides };
  }

  it("排除被拖节点本身与它的后代；兄弟节点可当参照", () => {
    const nodes = [
      node({ id: "group", parentId: undefined }),
      node({ id: "moving", parentId: "group" }),
      node({ id: "child", parentId: "moving" }),
      node({ id: "sibling", parentId: "group" }),
      node({ id: "outside", parentId: undefined }),
    ];
    // 被拖的是 group 的 child：同 scope（group）的 sibling 可当参照，outside 不可。
    expect(getAlignmentReferenceIds(nodes, ["moving"])).toEqual(["sibling"]);
  });

  it("被拖的是顶层节点 ⇒ 其他顶层节点可当参照，子节点不参与", () => {
    const nodes = [
      node({ id: "a" }),
      node({ id: "b" }),
      node({ id: "child", parentId: "a" }),
    ];
    expect(getAlignmentReferenceIds(nodes, ["a"])).toEqual(["b"]);
  });

  it("隐藏 / 折叠节点排除；祖先隐藏也排除", () => {
    const nodes = [
      node({ id: "moving" }),
      node({ id: "hidden", hidden: true }),
      node({ id: "collapsed", collapsed: true }),
      node({ id: "group", hidden: true }),
      node({ id: "under-hidden", parentId: "group" }),
    ];
    expect(getAlignmentReferenceIds(nodes, ["moving"])).toEqual([]);
  });

  it("贴在被拖节点上的贴纸排除（sticker targetId 判据）", () => {
    const nodes = [
      node({ id: "moving" }),
      node({ id: "sticker", type: "sticker", data: { targetId: "moving" } }),
      node({ id: "other-sticker", type: "sticker", data: { targetId: "someone" } }),
    ];
    expect(getAlignmentReferenceIds(nodes, ["moving"])).toEqual(["other-sticker"]);
  });

  it("被拖节点自己折叠 ⇒ 整个参照集为空", () => {
    const nodes = [
      node({ id: "moving", collapsed: true }),
      node({ id: "other" }),
    ];
    expect(getAlignmentReferenceIds(nodes, ["moving"])).toEqual([]);
  });
});

describe("unionAlignmentRect：多选拖动外接框", () => {
  it("空表 ⇒ undefined", () => {
    expect(unionAlignmentRect([])).toBeUndefined();
  });

  it("取并集", () => {
    expect(
      unionAlignmentRect([
        { x: 10, y: 20, width: 30, height: 40 },
        { x: 100, y: 5, width: 20, height: 30 },
      ]),
    ).toEqual({ x: 10, y: 5, width: 110, height: 55 });
  });
});

// 渲染层属性期望值来源（全部是实读，不是我方反推）：
// - 压缩归档里 `.canvas-alignment-guides` 的同名规则：
//   `position:absolute; inset:0; width:100%; height:100%; pointer-events:none;
//    color: var(--canvas-alignment-guide)`
// - 同族规则：`line, path { fill:none; stroke:currentColor; stroke-width:1 }`
// - 同族规则：`[data-guide-kind='alignment'] line { stroke-dasharray: 2 3 }`
// 色值走**项目 token**（设计规范 MASTER §2.2 橙信号灯），不复现紫 hex——
// 这条是项目设计契约优先（纪律 #67③），不是实现偏差。
describe("CanvasAlignmentGuidesOverlay：渲染层属性（.canvas-alignment-guides 段）", () => {
  const frame = {
    guides: [{ kind: "alignment" as const, x1: 100, x2: 100, y1: 0, y2: 200 }],
    transform: [0, 0, 1] as [number, number, number],
  };

  it("SVG 拉满容器：width/height=100% ＋ h-full w-full（replaced element 不拉伸＝300×150）", () => {
    const { getByTestId } = render(createElement(CanvasAlignmentGuidesOverlay, { frame }));
    const svg = getByTestId("canvas-alignment-guides");
    expect(svg.getAttribute("width")).toBe("100%");
    expect(svg.getAttribute("height")).toBe("100%");
    const className = svg.getAttribute("class") ?? "";
    expect(className).toContain("h-full");
    expect(className).toContain("w-full");
  });

  it("虚线样式：dasharray 2 3、stroke-width 1、色走项目 token", () => {
    const { getByTestId } = render(createElement(CanvasAlignmentGuidesOverlay, { frame }));
    const line = getByTestId("canvas-alignment-guides").querySelector("line");
    expect(line).not.toBeNull();
    expect(line?.getAttribute("stroke-dasharray")).toBe("2 3");
    expect(line?.getAttribute("stroke-width")).toBe("1");
    expect(line?.getAttribute("stroke")).toBe("var(--accent)");
  });

  it("整幅线：竖线 y1=0/y2=100%，横线 x1=0/x2=100%（alignment 线拉满）", () => {
    // `NodeAlignmentGuides` 逐字：
    //   x1 = alignment && horizontal ? "0%" : String(x1)
    //   y1 = alignment && !horizontal ? "0%" : String(y1)
    //   x2 = alignment && horizontal ? "100%" : String(x2)
    //   y2 = alignment && !horizontal ? "100%" : String(y2)
    const vertical = render(
      createElement(CanvasAlignmentGuidesOverlay, {
        frame: {
          guides: [{ kind: "alignment" as const, x1: 100, x2: 100, y1: 20, y2: 40 }],
          transform: [0, 0, 1] as [number, number, number],
        },
      }),
    );
    const verticalLine = vertical
      .getByTestId("canvas-alignment-guides")
      .querySelector("line");
    expect(verticalLine?.getAttribute("x1")).toBe("100");
    expect(verticalLine?.getAttribute("x2")).toBe("100");
    expect(verticalLine?.getAttribute("y1")).toBe("0");
    expect(verticalLine?.getAttribute("y2")).toBe("100%");
    vertical.unmount();

    const horizontal = render(
      createElement(CanvasAlignmentGuidesOverlay, {
        frame: {
          guides: [{ kind: "alignment" as const, x1: 20, x2: 40, y1: 100, y2: 100 }],
          transform: [0, 0, 1] as [number, number, number],
        },
      }),
    );
    const horizontalLine = horizontal
      .getByTestId("canvas-alignment-guides")
      .querySelector("line");
    expect(horizontalLine?.getAttribute("x1")).toBe("0");
    expect(horizontalLine?.getAttribute("x2")).toBe("100%");
    expect(horizontalLine?.getAttribute("y1")).toBe("100");
    expect(horizontalLine?.getAttribute("y2")).toBe("100");
    horizontal.unmount();
  });

  it("没有 guides 时整件不画（display:none 的等价物）", () => {
    const { container } = render(
      createElement(CanvasAlignmentGuidesOverlay, {
        frame: { guides: [], transform: [0, 0, 1] as [number, number, number] },
      }),
    );
    expect(container.querySelector('[data-testid="canvas-alignment-guides"]')).toBeNull();
  });
});

// ── 多层祖先链（append-only，2026-11-20）────────────────────────────────
//
// 产品支持嵌套组：参照范围、被拖祖先与 affected 后代都必须按**整条**祖先链算。
// 若祖先链被截成单层：
// - 两个不同父下的拖动根找不到共同祖父 ⇒ 范围落到顶层，祖父与顶层旁支会被误收；
// - 孙代不再算 affected ⇒ 贴向孙代的贴纸会被误收成参照。
// 下面两组夹具分别咬这两处；单层化时断言会红。

describe("getAlignmentReferenceIds：多层祖先链（嵌套组）", () => {
  function chainNode(
    id: string,
    parentId?: string,
    extra: Partial<AlignmentNode> = {},
  ): AlignmentNode {
    return { id, parentId, x: 0, y: 0, width: 100, height: 100, ...extra };
  }

  it("共同范围取到祖父层；祖先层与整条链上的后代都不当参照（单层化会红）", () => {
    // 祖父 grand 下挂两个父（parent-a / parent-b），各自再挂一个被拖节点；
    // cousin 与两个父同层；outside 在顶层；sticker-grand 贴向孙代 deeper-a。
    const nested: AlignmentNode[] = [
      chainNode("grand"),
      chainNode("parent-a", "grand"),
      chainNode("parent-b", "grand"),
      chainNode("moving-a", "parent-a"),
      chainNode("moving-b", "parent-b"),
      chainNode("child-a", "moving-a"),
      chainNode("deeper-a", "child-a"),
      chainNode("cousin", "grand"),
      chainNode("outside"),
      chainNode("sticker-grand", "grand", {
        type: "sticker",
        data: { targetId: "deeper-a" },
      }),
    ];

    // 共同范围＝grand：只有同层的 cousin 可当参照。单层化会把 scope 丢成顶层，
    // 结果变成 grand / outside，且深层后代不再进 affected、贴纸被误收。
    expect(getAlignmentReferenceIds(nested, ["moving-a", "moving-b"])).toEqual(["cousin"]);

    // 单根更深一层：scope＝inner（第一层父）不变，但孙代 grandkid 仍属 affected——
    // 贴向它的 sticker 必须被排除；同层 brother 可当参照。
    const deep: AlignmentNode[] = [
      chainNode("outer"),
      chainNode("inner", "outer"),
      chainNode("moving", "inner"),
      chainNode("kid", "moving"),
      chainNode("grandkid", "kid"),
      chainNode("brother", "inner"),
      chainNode("sticker", "inner", { type: "sticker", data: { targetId: "grandkid" } }),
    ];

    expect(getAlignmentReferenceIds(deep, ["moving"])).toEqual(["brother"]);
  });
});
