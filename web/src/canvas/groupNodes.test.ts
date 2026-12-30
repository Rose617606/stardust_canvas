/** 本地建组（选中 → 组节点 + 成员 `parentId`）的单测 —— 2026-09-29 前端两格包一·件 2/3 的地基。
 *
 * 判据与算法照两条：
 * - 可点判据 `canGroup`：实读打包产物（**转述**——压缩归档不在本机可读范围，
 *   逐字引述与锚点见调研报告 §一.1）；粒度＝无组选中 ⇒ ≥2 无父；含组 ⇒ ≥1 外部或 ≥2 组；
 * - 建组本身：后端 `src/canvas/group_ops.py` 的 CREATE 支（`:626-698`）＋包围盒
 *   `:384-429`——两侧前端同一套建组几何（坐标见本文件各断言旁）。
 *
 * ★ 本文件钉的是**几何与形状**：jsdom 里 React Flow 没有真尺寸，组框长什么样在浏览器里
 * 才看得见——所以"落盘 file 里组节点与成员 parentId 对不对"这件事，只能在这里与
 * 集成测（`CanvasView.group.test.tsx`）里用**数值**钉死。
 */

import { describe, expect, it } from "vitest";
import {
  canGroup,
  groupSelectedNodes,
  orderParentsBeforeChildren,
  resolveGroupRunTarget,
} from "./groupNodes";
import { GROUP_NODE_PREFIX, GROUP_NODE_TYPE, GROUP_Z_INDEX } from "./constants";
import type { CanvasFlowNode } from "./flowTypes";
import type { CanvasNodeType, Position } from "../types/canvas";

const TEST_GROUP_ID = "group-test-0001";

/** 造一个流节点：位置表按 mode 给，RF 的 `position` 取 workflow 那一格。 */
function flowNode(
  id: string,
  type: CanvasNodeType,
  positions: Record<string, Position>,
  extra: Partial<CanvasFlowNode> = {},
): CanvasFlowNode {
  return {
    id,
    type,
    position: positions.workflow ?? { x: 0, y: 0 },
    positions,
    data: {},
    ...extra,
  };
}

function grouped(
  nodes: readonly CanvasFlowNode[],
  selectedIds: readonly string[],
  mode: "freeform" | "workflow" = "workflow",
): ReturnType<typeof groupSelectedNodes> {
  return groupSelectedNodes({
    nodes,
    selectedIds,
    mode,
    newGroupId: () => TEST_GROUP_ID,
  });
}

describe("canGroup（可点判据）", () => {
  const loose = flowNode("a", "text", { workflow: { x: 0, y: 0 } });
  const loose2 = flowNode("b", "text", { workflow: { x: 200, y: 0 } });
  const child = flowNode("c", "image", { workflow: { x: 0, y: 0 } }, { parentId: "g0" });
  const group0 = flowNode("g0", "group", { workflow: { x: 0, y: 0 } });
  const group1 = flowNode("g1", "group", { workflow: { x: 0, y: 0 } });

  it("空选 / 单个无父：不可点", () => {
    expect(canGroup([])).toBe(false);
    expect(canGroup([loose])).toBe(false);
  });

  it("两个无父：可点（无组选中那一支：≥2 无父）", () => {
    expect(canGroup([loose, loose2])).toBe(true);
  });

  it("一个无父 + 一个已有父：不可点（有父的那个进不去组）", () => {
    expect(canGroup([loose, child])).toBe(false);
  });

  it("含组那一支：单个组自己不可点；组 + 一个外部可点；两个组可点", () => {
    expect(canGroup([group0])).toBe(false);
    expect(canGroup([group0, loose])).toBe(true);
    expect(canGroup([group0, group1])).toBe(true);
    // 组 + 它自己的孩子：这个孩子已经是"有父"的，不算外部 ⇒ 不可点。
    expect(canGroup([group0, child])).toBe(false);
  });
});

describe("groupSelectedNodes（本地建组：组节点 + 成员 parentId）", () => {
  it("★ 两个无父节点 ⇒ 建成：包围盒、内边距、孩子转相对坐标、parentId 指向组", () => {
    const a = flowNode("n-a", "text", { workflow: { x: 0, y: 0 } }, {
      size: { width: 100, height: 100 },
    });
    const b = flowNode("n-b", "text", { workflow: { x: 200, y: 100 } }, {
      size: { width: 100, height: 50 },
    });
    const nodes = [a, b];

    const outcome = grouped(nodes, ["n-a", "n-b"]);
    expect(outcome.kind).toBe("created");
    if (outcome.kind !== "created") return;

    expect(outcome.groupId).toBe(TEST_GROUP_ID);
    expect(outcome.skippedNodeIds).toEqual([]);

    const group = outcome.nodes.find((node) => node.id === TEST_GROUP_ID);
    expect(group).toBeDefined();
    expect(group?.type).toBe(GROUP_NODE_TYPE);
    // 包围盒：minX 0 / minY 0 / maxX 300 / maxY 150
    // → 位置 (0−24, 0−48)、尺寸 (300+48, 150+48+24)（group_ops.py:384-429 的两个内边距）
    expect(group?.positions).toEqual({ workflow: { x: -24, y: -48 } });
    expect(group?.size).toEqual({ width: 348, height: 222 });
    expect(group?.sizes).toEqual({ workflow: { width: 348, height: 222 } });
    // z 序：负数（group_ops.py:71）——组排在内容之后。
    expect(group?.meta).toEqual({ zIndex: GROUP_Z_INDEX });
    // ★ 今天没有命名入口（打包产物中按注释语意转述）：组名留空，
    // 落盘剪枝会把空 data 剪掉（persistFile.ts:183-187）。
    expect(group?.data).toEqual({});

    // 成员：parentId 指到组，坐标转成**相对**组的（绝对 − 组原点）。
    const childA = outcome.nodes.find((node) => node.id === "n-a");
    const childB = outcome.nodes.find((node) => node.id === "n-b");
    expect(childA?.parentId).toBe(TEST_GROUP_ID);
    expect(childA?.positions).toEqual({ workflow: { x: 24, y: 48 } });
    expect(childA?.position).toEqual({ x: 24, y: 48 }); // RF 当前视图位置同步
    expect(childB?.parentId).toBe(TEST_GROUP_ID);
    expect(childB?.positions).toEqual({ workflow: { x: 224, y: 148 } });

    // ★ 组节点必须排在孩子**前面**：React Flow v12 要求父先于子，
    // 否则子被当成根节点并告警（`@xyflow/system/dist/esm/index.js:1712-1714,1739`）。
    // 后端把组**追加在最后**（group_ops.py:692 一带），本仓把组排在孩子前面，这是**登记过的偏离**。
    const ids = outcome.nodes.map((node) => node.id);
    expect(ids.indexOf(TEST_GROUP_ID)).toBeLessThan(ids.indexOf("n-a"));
  });

  it("孩子没有 size ⇒ 用按类型的默认尺寸撑包围盒（text 400×600，用户拍板）", () => {
    const a = flowNode("n-a", "text", { workflow: { x: 0, y: 0 } });
    const b = flowNode("n-b", "text", { workflow: { x: 0, y: 500 } });

    const outcome = grouped([a, b], ["n-a", "n-b"]);
    expect(outcome.kind).toBe("created");
    if (outcome.kind !== "created") return;

    const group = outcome.nodes.find((node) => node.id === TEST_GROUP_ID);
    // 用户 2026-10-28 拍板：文本卡默认 footprint 400×600（改为 400×600，不再用 350×500）。
    // maxY = 500 + 600 = 1100 → 高 1100 + 48 + 24 = 1172；maxX = 400 → 宽 400 + 48 = 448
    expect(group?.size).toEqual({ width: 448, height: 1172 });
    expect(group?.positions).toEqual({ workflow: { x: -24, y: -48 } });
  });

  it("画布上没有的 id / 已在别的组里的孩子 ⇒ 跳过（不静默吞掉，落在 skippedNodeIds 里）", () => {
    const a = flowNode("n-a", "text", { workflow: { x: 0, y: 0 } }, {
      size: { width: 10, height: 10 },
    });
    const b = flowNode("n-b", "text", { workflow: { x: 50, y: 0 } }, {
      size: { width: 10, height: 10 },
    });
    const child = flowNode("n-child", "image", { workflow: { x: 0, y: 0 } }, { parentId: "g0" });

    const outcome = grouped([a, b, child], ["n-a", "n-child", "n-b", "ghost"]);
    expect(outcome.kind).toBe("created");
    if (outcome.kind !== "created") return;
    expect(outcome.skippedNodeIds.sort()).toEqual(["ghost", "n-child"]);
    // 别人的孩子**一格没动**。
    const untouched = outcome.nodes.find((node) => node.id === "n-child");
    expect(untouched?.parentId).toBe("g0");
    expect(untouched?.positions).toEqual({ workflow: { x: 0, y: 0 } });
  });

  it("同一个 id 传两次只算一次 ⇒ 单节点传两次仍是「没有可建的」", () => {
    const a = flowNode("n-a", "text", { workflow: { x: 0, y: 0 } });

    const outcome = grouped([a], ["n-a", "n-a"]);
    expect(outcome.kind).toBe("nothing-to-group");
    expect(outcome.nodes).toEqual([a]);
  });

  it("选中里只有 1 个可用节点 ⇒ nothing-to-group，画布原样（对应后端 `groupId: null` 那一格）", () => {
    const a = flowNode("n-a", "text", { workflow: { x: 0, y: 0 } });
    const child = flowNode("n-child", "image", { workflow: { x: 0, y: 0 } }, { parentId: "g0" });

    const outcome = grouped([a, child], ["n-a", "n-child"]);
    expect(outcome.kind).toBe("nothing-to-group");
    expect(outcome.nodes).toEqual([a, child]);
  });

  it("★ 选中里有组 ⇒ merge-unsupported：本版**只做建组**，并组那条路没抄（画布原样）", () => {
    const a = flowNode("n-a", "text", { workflow: { x: 0, y: 0 } });
    const group0 = flowNode("g0", "group", { workflow: { x: 0, y: 0 } });

    const outcome = grouped([a, group0], ["g0", "n-a"]);
    expect(outcome.kind).toBe("merge-unsupported");
    expect(outcome.nodes).toEqual([a, group0]);
  });

  it("★ 当前模式缺坐标 ⇒ incomplete-positions（原样退回，不给人编一个原点）", () => {
    const a = flowNode("n-a", "text", {
      workflow: { x: 0, y: 0 },
      freeform: { x: 1, y: 2 },
    });
    const b = flowNode("n-b", "text", { freeform: { x: 0, y: 0 } }); // 没有 workflow 坐标

    const outcome = grouped([a, b], ["n-a", "n-b"], "workflow");
    expect(outcome.kind).toBe("incomplete-positions");
    if (outcome.kind !== "incomplete-positions") return;
    expect(outcome.missingNodeIds).toEqual(["n-b"]);
    expect(outcome.nodes).toEqual([a, b]);
  });

  it("★ 多模式一起转：每个模式各算一份包围盒，孩子在各模式下都转相对", () => {
    const a = flowNode(
      "n-a",
      "text",
      { workflow: { x: 0, y: 0 }, freeform: { x: 0, y: 0 } },
      { size: { width: 100, height: 100 } },
    );
    const b = flowNode(
      "n-b",
      "text",
      { workflow: { x: 200, y: 0 }, freeform: { x: 100, y: 0 } },
      { size: { width: 100, height: 100 } },
    );

    const outcome = grouped([a, b], ["n-a", "n-b"], "workflow");
    expect(outcome.kind).toBe("created");
    if (outcome.kind !== "created") return;

    const group = outcome.nodes.find((node) => node.id === TEST_GROUP_ID);
    // workflow：宽 300+48=348；freeform：宽 200+48=248；高都是 100+72=172
    expect(group?.positions).toEqual({
      workflow: { x: -24, y: -48 },
      freeform: { x: -24, y: -48 },
    });
    expect(group?.sizes).toEqual({
      workflow: { width: 348, height: 172 },
      freeform: { width: 248, height: 172 },
    });
    // 旧字段 `size` 只对应当前模式（group_ops.py:663-666）
    expect(group?.size).toEqual({ width: 348, height: 172 });

    const childB = outcome.nodes.find((node) => node.id === "n-b");
    expect(childB?.positions).toEqual({
      workflow: { x: 224, y: 48 },
      freeform: { x: 124, y: 48 },
    });
  });

  it("某个模式缺人 ⇒ 那个模式整个不参与（不给它编坐标），当前模式照建", () => {
    const a = flowNode("n-a", "text", { workflow: { x: 0, y: 0 } }, {
      size: { width: 100, height: 100 },
    });
    const b = flowNode(
      "n-b",
      "text",
      { workflow: { x: 200, y: 0 }, freeform: { x: 0, y: 0 } },
      { size: { width: 100, height: 100 } },
    );

    const outcome = grouped([a, b], ["n-a", "n-b"], "workflow");
    expect(outcome.kind).toBe("created");
    if (outcome.kind !== "created") return;

    const group = outcome.nodes.find((node) => node.id === TEST_GROUP_ID);
    expect(group?.positions).toEqual({ workflow: { x: -24, y: -48 } });
    expect(group?.sizes).toEqual({ workflow: { width: 348, height: 172 } });
    // b 的 freeform 坐标**一格没动**（那个模式没参与）。
    expect(outcome.nodes.find((node) => node.id === "n-b")?.positions.freeform).toEqual({
      x: 0,
      y: 0,
    });
  });

  it("纯函数：入参的节点数组与节点对象都不许被改", () => {
    const a = flowNode("n-a", "text", { workflow: { x: 0, y: 0 } }, {
      size: { width: 10, height: 10 },
    });
    const b = flowNode("n-b", "text", { workflow: { x: 20, y: 0 } }, {
      size: { width: 10, height: 10 },
    });
    const nodes = [a, b];

    grouped(nodes, ["n-a", "n-b"]);

    expect(nodes).toHaveLength(2);
    expect(nodes[0]).toBe(a);
    expect(a.parentId).toBeUndefined();
    expect(a.positions).toEqual({ workflow: { x: 0, y: 0 } });
  });

  it("没给 newGroupId 时：id 走 `group-` 前缀（createGroupNodeId 同款兜底）", () => {
    const a = flowNode("n-a", "text", { workflow: { x: 0, y: 0 } }, {
      size: { width: 10, height: 10 },
    });
    const b = flowNode("n-b", "text", { workflow: { x: 20, y: 0 } }, {
      size: { width: 10, height: 10 },
    });

    const outcome = groupSelectedNodes({
      nodes: [a, b],
      selectedIds: ["n-a", "n-b"],
      mode: "workflow",
    });
    expect(outcome.kind).toBe("created");
    if (outcome.kind !== "created") return;
    expect(outcome.groupId.startsWith(GROUP_NODE_PREFIX)).toBe(true);
  });
});

// ── 「跑这一组」跑谁（P-291，2026-10-27）────────────────────────────────
//
// 选择工具条那颗「跑这一组」要回答的**唯一问题**：这次选中里，要执行的是哪个组？
// 判据只在这里一份（工具条只收结论、CanvasView 只按它建组/落盘/发请求）——
// 与 `canGroup` 同一条纪律：判"跑谁"和"点下去跑谁"必须同源，否则会出现
// "按钮说得通、点下去跑错组"。

describe("resolveGroupRunTarget（「跑这一组」跑谁）", () => {
  const groupA = flowNode("group-a", "group", { workflow: { x: 0, y: 0 } });
  const groupB = flowNode("group-b", "group", { workflow: { x: 200, y: 0 } });
  const childA1 = flowNode("child-a1", "image", { workflow: { x: 10, y: 10 } }, { parentId: "group-a" });
  const childA2 = flowNode("child-a2", "text", { workflow: { x: 50, y: 10 } }, { parentId: "group-a" });
  const childB = flowNode("child-b", "image", { workflow: { x: 250, y: 10 } }, { parentId: "group-b" });
  const loose1 = flowNode("loose-1", "text", { workflow: { x: 400, y: 0 } });
  const loose2 = flowNode("loose-2", "text", { workflow: { x: 600, y: 0 } });
  const orphan = flowNode("orphan", "image", { workflow: { x: 0, y: 300 } }, { parentId: "missing" });
  const nodes = [groupA, groupB, childA1, childA2, childB, loose1, loose2, orphan];

  it("选中里恰好一个组 ⇒ 跑那个组（组和它的孩子一起框中也一样）", () => {
    expect(resolveGroupRunTarget(nodes, ["group-a"])).toEqual({
      kind: "group",
      groupId: "group-a",
    });
    expect(resolveGroupRunTarget(nodes, ["group-a", "child-a1"])).toEqual({
      kind: "group",
      groupId: "group-a",
    });
  });

  it("选中全是同一个组的成员 ⇒ 跑它们共同的父组", () => {
    expect(resolveGroupRunTarget(nodes, ["child-a1", "child-a2"])).toEqual({
      kind: "group",
      groupId: "group-a",
    });
  });

  it("选中是外散节点（还没有组）⇒ create：先建组再跑", () => {
    expect(resolveGroupRunTarget(nodes, ["loose-1", "loose-2"])).toEqual({ kind: "create" });
    expect(resolveGroupRunTarget(nodes, ["loose-1"])).toEqual({ kind: "create" });
  });

  it("外散节点 + 别的组成员混选 ⇒ create（不替用户挑一个组来跑）", () => {
    expect(resolveGroupRunTarget(nodes, ["loose-1", "child-a1"])).toEqual({ kind: "create" });
  });

  it("成员分属两个组 ⇒ create（它们本来就不在同一个组里）", () => {
    expect(resolveGroupRunTarget(nodes, ["child-a1", "child-b"])).toEqual({ kind: "create" });
  });

  it("选中里有多个组 ⇒ ambiguous-groups，不猜跑哪个", () => {
    expect(resolveGroupRunTarget(nodes, ["group-a", "group-b"])).toEqual({
      kind: "ambiguous-groups",
      groupIds: ["group-a", "group-b"],
    });
    expect(resolveGroupRunTarget(nodes, ["group-a", "group-b", "child-a1"])).toEqual({
      kind: "ambiguous-groups",
      groupIds: ["group-a", "group-b"],
    });
  });

  it("悬空 parentId / 画布上没有的 id 都不认组", () => {
    expect(resolveGroupRunTarget(nodes, ["orphan", "loose-1"])).toEqual({ kind: "create" });
    expect(resolveGroupRunTarget(nodes, ["ghost"])).toEqual({ kind: "create" });
  });

  it("重复 id 只算一次", () => {
    expect(resolveGroupRunTarget(nodes, ["group-a", "group-a"])).toEqual({
      kind: "group",
      groupId: "group-a",
    });
  });
});

// ── 父先于子（体验条 #11，2026-10-10 夜班 A2）─────────────────────────────
//
// React Flow v12 的硬要求：父节点要排在孩子**前面**（告警原句与本函数的两处入口见
// `groupNodes.ts::orderParentsBeforeChildren` 的 docstring）。这一组钉的是**顺序**
// 本身——UI 建组那条路有 `groupSelectedNodes` 的既有用例在钉，这里钉读回来那条路
// 也要用的同一条判据。

describe("orderParentsBeforeChildren", () => {
  it("后端序（组在数组末尾）→ 父挪到孩子前，其余次序不动", () => {
    const childA = flowNode("c-a", "image", { workflow: { x: 1, y: 1 } }, { parentId: "g" });
    const text = flowNode("t-b", "text", { workflow: { x: 2, y: 2 } });
    const group = flowNode("g", "group", { workflow: { x: 0, y: 0 } });

    const ordered = orderParentsBeforeChildren([childA, text, group]);

    expect(ordered.map((node) => node.id)).toEqual(["g", "c-a", "t-b"]);
    // 只动顺序、不动关系：parentId 原样。
    expect(ordered.find((node) => node.id === "c-a")?.parentId).toBe("g");
  });

  it("一父两子：父在**第一个**孩子之前（其余孩子的相对位次不变）", () => {
    const childA = flowNode("c-a", "image", { workflow: { x: 0, y: 0 } }, { parentId: "g" });
    const childB = flowNode("c-b", "image", { workflow: { x: 0, y: 0 } }, { parentId: "g" });
    const group = flowNode("g", "group", { workflow: { x: 0, y: 0 } });

    expect(orderParentsBeforeChildren([childA, childB, group]).map((node) => node.id)).toEqual([
      "g",
      "c-a",
      "c-b",
    ]);
  });

  it("父已经在孩子前面：原样（稳定，不重排）", () => {
    const group = flowNode("g", "group", { workflow: { x: 0, y: 0 } });
    const child = flowNode("c-a", "image", { workflow: { x: 0, y: 0 } }, { parentId: "g" });
    const other = flowNode("n", "text", { workflow: { x: 0, y: 0 } });

    expect(orderParentsBeforeChildren([group, child, other]).map((node) => node.id)).toEqual([
      "g",
      "c-a",
      "n",
    ]);
  });

  it("嵌套：父自己也是孩子时，外层父排到最前", () => {
    const inner = flowNode("inner", "group", { workflow: { x: 0, y: 0 } }, { parentId: "outer" });
    const leaf = flowNode("leaf", "image", { workflow: { x: 0, y: 0 } }, { parentId: "inner" });
    const outer = flowNode("outer", "group", { workflow: { x: 0, y: 0 } });

    expect(orderParentsBeforeChildren([leaf, inner, outer]).map((node) => node.id)).toEqual([
      "outer",
      "inner",
      "leaf",
    ]);
  });

  it("没有父子关系的数组：内容原样（但回一份新数组，不改入参）", () => {
    const input = [
      flowNode("n-1", "text", { workflow: { x: 0, y: 0 } }),
      flowNode("n-2", "image", { workflow: { x: 0, y: 0 } }),
    ];

    const ordered = orderParentsBeforeChildren(input);

    expect(ordered.map((node) => node.id)).toEqual(["n-1", "n-2"]);
    expect(ordered).not.toBe(input);
  });

  it("悬空 parentId（父不在数组里）：原样，不编一个父出来", () => {
    const orphan = flowNode("c-a", "image", { workflow: { x: 0, y: 0 } }, { parentId: "missing" });

    expect(orderParentsBeforeChildren([orphan]).map((node) => node.id)).toEqual(["c-a"]);
  });
});
