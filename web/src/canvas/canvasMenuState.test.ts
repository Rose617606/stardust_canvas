/** P-409（e1 接缝判据）：**判据＋原因**必须由同一个纯函数产出。
 *
 * 本文件不验 UI 长相（那是 `CanvasPaneMenu.test.tsx` / `NodeContextMenu.test.tsx` /
 * `GroupToolbar.test.tsx` 的事），只验：
 * ① `{enabled, reason}` 的形状——enabled=false 时 reason 必非空；
 * ② 判据变了，reason **跟着变**（不是两处各写一份文案）；
 * ③ 建组的可点判据只用 `canGroup` 一份，五档现场逐项钉：
 *    空集 / 单节点 / 两个外散（框选多选）/ 右键不在选中集 / 已在组里不足 2 个。
 */

import { describe, expect, it } from "vitest";
import {
  GROUP_ALREADY_GROUPED_REASON,
  GROUP_EMPTY_SELECTION_REASON,
  GROUP_MENU_ENABLED_HINT,
  GROUP_NOT_ENOUGH_REASON,
  GROUP_NOT_IN_SELECTION_REASON,
  GROUP_TOOLBAR_ENABLED_HINT,
  resolveCanvasPaneMenuState,
  resolveGroupActionState,
  resolveNodeGroupMenuState,
} from "./canvasMenuState";
import type { GroupSelectionCandidate } from "./groupNodes";

const outsiderA: GroupSelectionCandidate = { id: "a", type: "text" };
const outsiderB: GroupSelectionCandidate = { id: "b", type: "text" };
const outsiderC: GroupSelectionCandidate = { id: "c", type: "text" };
const childA: GroupSelectionCandidate = { id: "ca", type: "image", parentId: "g0" };
const childB: GroupSelectionCandidate = { id: "cb", type: "image", parentId: "g0" };
const group0: GroupSelectionCandidate = { id: "g0", type: "group" };
const group1: GroupSelectionCandidate = { id: "g1", type: "group" };

const ALL_NODES = [outsiderA, outsiderB, outsiderC, childA, childB, group0, group1];

describe("resolveCanvasPaneMenuState（撤销/重做）", () => {
  it("空栈：两条都灰，且 reason 说得出为什么", () => {
    const state = resolveCanvasPaneMenuState({ canUndo: false, canRedo: false });

    expect(state.undo).toEqual({ enabled: false, reason: "当前没有可撤销的步骤" });
    expect(state.redo).toEqual({ enabled: false, reason: "当前没有可重做的步骤" });
  });

  it("判据变了、原因跟着变：canRedo false→true 时 enabled 与 reason 同时翻", () => {
    const emptyRedo = resolveCanvasPaneMenuState({ canUndo: true, canRedo: false }).redo;
    const readyRedo = resolveCanvasPaneMenuState({ canUndo: true, canRedo: true }).redo;

    expect(emptyRedo).toEqual({ enabled: false, reason: "当前没有可重做的步骤" });
    expect(readyRedo).toEqual({ enabled: true, reason: "把刚才撤销的那一步再做一遍" });
    expect(emptyRedo.enabled).not.toBe(readyRedo.enabled);
    expect(emptyRedo.reason).not.toBe(readyRedo.reason);
  });

  it("可撤销/可重做时说明写真实语义（撤销栈前进，不是重跑生成）", () => {
    const state = resolveCanvasPaneMenuState({ canUndo: true, canRedo: true });

    expect(state.undo).toEqual({ enabled: true, reason: "撤销上一次操作" });
    expect(state.redo).toEqual({ enabled: true, reason: "把刚才撤销的那一步再做一遍" });
  });
});

describe("resolveGroupActionState（工具条 / 右键共用的建组判据）", () => {
  it("空集：不可点，reason 说先多选", () => {
    expect(resolveGroupActionState([], "toolbar")).toEqual({
      enabled: false,
      reason: GROUP_EMPTY_SELECTION_REASON,
    });
  });

  it("单节点：不可点，reason 说至少 2 个不在组里的节点", () => {
    expect(resolveGroupActionState([outsiderA], "toolbar")).toEqual({
      enabled: false,
      reason: GROUP_NOT_ENOUGH_REASON,
    });
  });

  it("两个外散（框选多选的常态）：可点；两个入口的可点说明按入口分", () => {
    expect(resolveGroupActionState([outsiderA, outsiderB], "toolbar")).toEqual({
      enabled: true,
      reason: GROUP_TOOLBAR_ENABLED_HINT,
    });
    expect(resolveGroupActionState([outsiderA, outsiderB], "node-menu")).toEqual({
      enabled: true,
      reason: GROUP_MENU_ENABLED_HINT,
    });
  });

  it("已在组里不足 2 个：两个孩子 ⇒ 不可点，reason 说都已在组里", () => {
    expect(resolveGroupActionState([childA, childB], "toolbar")).toEqual({
      enabled: false,
      reason: GROUP_ALREADY_GROUPED_REASON,
    });
    expect(resolveGroupActionState([group0], "toolbar")).toEqual({
      enabled: false,
      reason: GROUP_ALREADY_GROUPED_REASON,
    });
  });

  it("一个外散 + 一个已在组里：仍不够 2 个可进组的 ⇒ 不可点", () => {
    expect(resolveGroupActionState([outsiderA, childA], "toolbar")).toEqual({
      enabled: false,
      reason: GROUP_NOT_ENOUGH_REASON,
    });
  });

  it("组 + 外散 / 两个组：可点（canGroup 的含组两支）", () => {
    expect(resolveGroupActionState([group0, outsiderA], "toolbar").enabled).toBe(true);
    expect(resolveGroupActionState([group0, group1], "toolbar").enabled).toBe(true);
  });

  it("★ 判据变了、原因跟着变（不是只断言文案存在）", () => {
    const one = resolveGroupActionState([outsiderA], "toolbar");
    const two = resolveGroupActionState([outsiderA, outsiderB], "toolbar");
    const twoButOneIsGrouped = resolveGroupActionState([outsiderA, childA], "toolbar");
    const allGrouped = resolveGroupActionState([childA, childB], "toolbar");

    // 单 → 双：可点且换成可点说明
    expect([one.enabled, two.enabled]).toEqual([false, true]);
    expect(one.reason).toBe(GROUP_NOT_ENOUGH_REASON);
    expect(two.reason).toBe(GROUP_TOOLBAR_ENABLED_HINT);
    // 把第二个换成"已在组里"：判据退回不可点，原因也从"补选"变成"不够"
    expect(twoButOneIsGrouped.enabled).toBe(false);
    expect(twoButOneIsGrouped.reason).toBe(GROUP_NOT_ENOUGH_REASON);
    // 全是已在组里：原因再换一档
    expect(allGrouped.reason).toBe(GROUP_ALREADY_GROUPED_REASON);
    expect(new Set([one.reason, two.reason, allGrouped.reason]).size).toBe(3);
  });
});

describe("resolveNodeGroupMenuState（右键节点的适用条件）", () => {
  it("右键节点不在选中集：不可点，reason 写清「先多选再右键」；动手对象只有它自己", () => {
    const state = resolveNodeGroupMenuState({
      nodes: ALL_NODES,
      selectedIds: [outsiderA.id, outsiderB.id],
      rightClickedNodeId: outsiderC.id,
    });

    expect(state).toEqual({
      enabled: false,
      reason: GROUP_NOT_IN_SELECTION_REASON,
      targetNodeIds: [outsiderC.id],
    });
  });

  it("右键节点在选中集：作用于整个选中集（不是只右键这一颗）", () => {
    const state = resolveNodeGroupMenuState({
      nodes: ALL_NODES,
      selectedIds: [outsiderA.id, outsiderB.id],
      rightClickedNodeId: outsiderA.id,
    });

    expect(state).toEqual({
      enabled: true,
      reason: GROUP_MENU_ENABLED_HINT,
      targetNodeIds: [outsiderA.id, outsiderB.id],
    });
  });

  it("空选中 + 右键一个节点：只算它自己 ⇒ 不可点，reason 写先多选", () => {
    const state = resolveNodeGroupMenuState({
      nodes: ALL_NODES,
      selectedIds: [],
      rightClickedNodeId: outsiderA.id,
    });

    expect(state.enabled).toBe(false);
    expect(state.reason).toBe(GROUP_NOT_IN_SELECTION_REASON);
    expect(state.targetNodeIds).toEqual([outsiderA.id]);
  });

  it("选中只有右键的这一个：在选中集里，但单节点不够 ⇒ 原因走「不够 2 个」", () => {
    const state = resolveNodeGroupMenuState({
      nodes: ALL_NODES,
      selectedIds: [outsiderA.id],
      rightClickedNodeId: outsiderA.id,
    });

    expect(state).toEqual({
      enabled: false,
      reason: GROUP_NOT_ENOUGH_REASON,
      targetNodeIds: [outsiderA.id],
    });
  });

  it("已在组里不足 2 个（两个孩子）：原因走「都已在组里」，与「不够」分档", () => {
    const state = resolveNodeGroupMenuState({
      nodes: ALL_NODES,
      selectedIds: [childA.id, childB.id],
      rightClickedNodeId: childA.id,
    });

    expect(state).toEqual({
      enabled: false,
      reason: GROUP_ALREADY_GROUPED_REASON,
      targetNodeIds: [childA.id, childB.id],
    });
  });

  it("★ 一条链上判据变三次，原因跟着变三次（节点菜单口）", () => {
    const onlyOneSelected = resolveNodeGroupMenuState({
      nodes: ALL_NODES,
      selectedIds: [outsiderA.id],
      rightClickedNodeId: outsiderA.id,
    });
    const twoSelected = resolveNodeGroupMenuState({
      nodes: ALL_NODES,
      selectedIds: [outsiderA.id, outsiderB.id],
      rightClickedNodeId: outsiderA.id,
    });
    const rightClickOutside = resolveNodeGroupMenuState({
      nodes: ALL_NODES,
      selectedIds: [outsiderA.id, outsiderB.id],
      rightClickedNodeId: outsiderC.id,
    });

    expect(onlyOneSelected.enabled).toBe(false);
    expect(onlyOneSelected.reason).toBe(GROUP_NOT_ENOUGH_REASON);
    expect(twoSelected.enabled).toBe(true);
    expect(twoSelected.reason).toBe(GROUP_MENU_ENABLED_HINT);
    expect(rightClickOutside.enabled).toBe(false);
    expect(rightClickOutside.reason).toBe(GROUP_NOT_IN_SELECTION_REASON);
    expect(
      new Set([onlyOneSelected.reason, twoSelected.reason, rightClickOutside.reason]).size,
    ).toBe(3);
  });
});
