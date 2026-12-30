/** 本地建组 —— 「选中 ≥2 个节点 → 分组」那一下的**全部算法**。
 *
 * ## 为什么是"本地改节点"而不是发一条 REST
 *
 * 建组入口在工具条按钮 / 右键菜单上，改的是当前画布；改完随**常规落盘**送出去
 * 即可，不需要一条专供建组的 HTTP 路由。所以本模块只做纯函数：节点表 + 选中集进，
 * 新节点表出，不碰 React、不碰网络、不改入参。
 *
 * ## 本版只做 CREATE 那一支（已知限制）
 *
 * - **CREATE**：选中的全是外散节点 ⇒ 造组、把成员挂进去；
 * - **MERGE**（选中里有组）⇒ 本版回 `merge-unsupported`，**画布一格不动**、由调用
 *   方出声（不静默）。理由：合并要拆组、平移别人的孩子，是一整条独立算法，而本
 *   模块的判据只要"≥2 无父 ⇒ 点下去真出组"。
 *
 * ## 与后端落盘的四处**已知**差异（都写在各自代码旁）
 *
 * 1. 组节点**插在第一个孩子前面**（React Flow v12 要求父先于子），后端是**追加在最后**；
 * 2. `skippedNodeIds` 不细分原因（界面只用它报个数）；
 * 3. 不发 REST、不改 `assetId` / `data` 那些与组无关的字段；
 * 4. 服务端建组后的两段后处理（组几何校正、组间避让）**没有**对应物——它们是
 *    "守住整份画布不重叠"的服务端活，本模块只在选中的这几个节点上算包围盒
 *    （调用点注释在 `useCanvasDocument.applyLocalNodes`）。
 */

import type { CanvasFlowNode } from "./flowTypes";
import type { CanvasMode, Position, Size } from "../types/canvas";
import {
  GROUP_NODE_PADDING_BOTTOM,
  GROUP_NODE_PADDING_TOP,
  GROUP_NODE_PADDING_X,
  GROUP_NODE_PREFIX,
  GROUP_NODE_TYPE,
  GROUP_Z_INDEX,
  NODE_DEFAULT_SIZE_BY_TYPE,
} from "./constants";

/** 可点判据只看这三格（id 只为去重时认得出来）。
 *
 * `type` 是**可选**的：React Flow 的 `Node['type']` 本来就可以不写（缺省走 default
 * 节点），画布文档里也允许——所以"没有 type"的节点在这里按**非组**算。写成必填会让
 * `CanvasFlowNode` 传不进来（tsc 实测）。
 */
export interface GroupSelectionCandidate {
  id: string;
  type?: string;
  parentId?: string;
}

export interface LocalGroupInput {
  nodes: readonly CanvasFlowNode[];
  selectedIds: readonly string[];
  mode: CanvasMode;
  /** 造组 id 的**测试接缝**。 */
  newGroupId?: () => string;
}

/** 建组那一下的四种下场（**一个联合而不是几个布尔**：不会出现"又建成又没建成"）。 */
export type LocalGroupOutcome =
  | { kind: "created"; nodes: CanvasFlowNode[]; groupId: string; skippedNodeIds: string[] }
  | { kind: "nothing-to-group"; nodes: CanvasFlowNode[]; skippedNodeIds: string[] }
  | { kind: "merge-unsupported"; nodes: CanvasFlowNode[]; skippedNodeIds: string[] }
  | {
      kind: "incomplete-positions";
      nodes: CanvasFlowNode[];
      missingNodeIds: string[];
      skippedNodeIds: string[];
    };

/** 组 id：`group-<uuid>`。`crypto.randomUUID` 缺席时才退化到时间戳 + 随机串。 */
export function createGroupNodeId(): string {
  const cryptoApi = globalThis.crypto;
  const randomUUID = cryptoApi?.randomUUID;
  if (typeof randomUUID === "function") {
    return `${GROUP_NODE_PREFIX}${randomUUID.call(cryptoApi)}`;
  }
  return `${GROUP_NODE_PREFIX}${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

/** 选中项的二分类：组节点 / 已挂在别人名下 / 可进组的外散节点。
 *
 * 判"能不能点"和"点下去算什么"必须共用这一条判据，否则会出现"点得动但什么也
 * 不发生"（或反过来）。 */
type SelectionRole = "group" | "nested" | "outsider";

function selectionRole(node: GroupSelectionCandidate): SelectionRole {
  if (node.type === GROUP_NODE_TYPE) return "group";
  return node.parentId ? "nested" : "outsider";
}

/** 节点表按 id 建索引（同 id 后写覆盖先写）。 */
function indexNodesById(
  nodes: readonly CanvasFlowNode[],
): Map<string, CanvasFlowNode> {
  const index = new Map<string, CanvasFlowNode>();
  nodes.forEach((node) => {
    index.set(node.id, node);
  });
  return index;
}

function toIdSet(ids: readonly string[]): Set<string> {
  return new Set(ids);
}

interface TriagedSelection {
  groups: CanvasFlowNode[];
  outsiders: CanvasFlowNode[];
  skippedNodeIds: string[];
}

/** 把选中 id 分诊到三堆：组节点、可进组的外散节点、被跳过的 id（画布上没有 /
 *  已挂在别的组里）。重复 id 只算一次。 */
function triage(
  nodes: readonly CanvasFlowNode[],
  selectedIds: readonly string[],
): TriagedSelection {
  const byId = indexNodesById(nodes);
  const triaged: TriagedSelection = { groups: [], outsiders: [], skippedNodeIds: [] };
  const seen = new Set<string>();
  selectedIds.forEach((nodeId) => {
    if (seen.has(nodeId)) return;
    seen.add(nodeId);
    const node = byId.get(nodeId);
    if (node === undefined) {
      triaged.skippedNodeIds.push(nodeId);
      return;
    }
    const role = selectionRole(node);
    if (role === "group") triaged.groups.push(node);
    else if (role === "nested") triaged.skippedNodeIds.push(nodeId);
    else triaged.outsiders.push(node);
  });
  return triaged;
}

/**
 * 可点判据：无组选中 ⇒ **≥2 个无父节点**；含组 ⇒ **≥1 个外部节点 或 ≥2 个组**。
 * 与建组分诊同一条判据（`selectionRole`），保证"判据说的"与"点下去发生的"一致。
 */
export function canGroup(selected: readonly GroupSelectionCandidate[]): boolean {
  const { groups, outsiders } = classifyCandidates(selected);
  if (groups.length === 0) return outsiders.length > 1;
  return outsiders.length > 0 || groups.length > 1;
}

/** 「跑这一组」这次要跑谁。 */
export type GroupRunTarget =
  /** 选中里认得出**唯一**一个组：直接跑它。 */
  | { kind: "group"; groupId: string }
  /** 选中里还没有组：先建组、再跑新建的那个。 */
  | { kind: "create" }
  /** 选中里认得出**多个**组：不猜跑哪一个（由调用方把按钮置灰并说明）。 */
  | { kind: "ambiguous-groups"; groupIds: string[] };

/** 选中 id → 画布上真实存在的节点（去重、跳过悬空 id，保持选中顺序）。 */
function collectSelectedNodes(
  nodes: readonly CanvasFlowNode[],
  selectedIds: readonly string[],
): CanvasFlowNode[] {
  const byId = indexNodesById(nodes);
  const picked: CanvasFlowNode[] = [];
  const seen = new Set<string>();
  selectedIds.forEach((nodeId) => {
    if (seen.has(nodeId)) return;
    seen.add(nodeId);
    const node = byId.get(nodeId);
    if (node !== undefined) picked.push(node);
  });
  return picked;
}

/**
 * 选中 → 「跑这一组」跑哪个组。**判据只此一份**（工具条只收结论）：
 *
 * 1. 选中里恰好一个组节点 ⇒ 跑它（组和它的孩子一起被框住是常态，多余的非组节点
 *    不改变目标——用户框的就是这个组）；
 * 2. 没有组节点、但选中的**全部**是同一组的成员 ⇒ 跑它们共同的父组（用户框住的
 *    是组的内部，组框本身可能没进框）；
 * 3. 其余 ⇒ `create`：交给 `groupSelectedNodes` 建组、建成再跑新组。这里**不替用户
 *    挑组**——外散节点混着某个组的成员、或成员分属两个组时，都不是"这一组"的语义，
 *    建组那条路会照实拒绝（`nothing-to-group` / `merge-unsupported`），由调用方出声；
 * 4. 选中里认出**多个**组 ⇒ `ambiguous-groups`：跑哪个都得猜，所以不做。
 *
 * "是不是组"与 `selectionRole` 同一条判据：显式 `type === "group"` 才算；成员认父时
 * 父**也必须在画布上且是组**（悬空 `parentId` 不认）。
 */
export function resolveGroupRunTarget(
  nodes: readonly CanvasFlowNode[],
  selectedIds: readonly string[],
): GroupRunTarget {
  const byId = indexNodesById(nodes);
  const selected = collectSelectedNodes(nodes, selectedIds);

  const explicitGroupIds: string[] = [];
  selected.forEach((node) => {
    if (node.type === GROUP_NODE_TYPE) explicitGroupIds.push(node.id);
  });
  if (explicitGroupIds.length === 1) {
    return { kind: "group", groupId: explicitGroupIds[0] };
  }
  if (explicitGroupIds.length > 1) {
    return { kind: "ambiguous-groups", groupIds: explicitGroupIds };
  }

  // 没有组节点：只有"选中的全都是同一个组的成员"才认父组——混着外散节点时不认。
  const parentIds = new Set<string>();
  for (let index = 0; index < selected.length; index += 1) {
    const { parentId } = selected[index];
    if (typeof parentId !== "string") return { kind: "create" };
    if (parentId.length === 0) return { kind: "create" };
    parentIds.add(parentId);
  }
  const [onlyParentId] = parentIds;
  if (onlyParentId !== undefined && parentIds.size === 1) {
    const parent = byId.get(onlyParentId);
    const parentIsGroup = parent !== undefined && parent.type === GROUP_NODE_TYPE;
    if (parentIsGroup) {
      const target: GroupRunTarget = { kind: "group", groupId: parent.id };
      return target;
    }
  }
  return { kind: "create" };
}

/** 分诊计数：给"不可点的原因"用，与 `canGroup` 共用同一份 `classifyCandidates`。
 *
 * Why 不直接让调用方各自数：判据（能不能点）与原因（为什么不能）一旦各写一份分诊，
 * 就会出现"判据说能点、原因说不行"的脱钩。 */
export function countGroupSelection(selected: readonly GroupSelectionCandidate[]): {
  groups: number;
  outsiders: number;
} {
  const { groups, outsiders } = classifyCandidates(selected);
  const groupsCount = groups.length;
  const outsidersCount = outsiders.length;
  return { groups: groupsCount, outsiders: outsidersCount };
}

function classifyCandidates(selected: readonly GroupSelectionCandidate[]): {
  groups: GroupSelectionCandidate[];
  outsiders: GroupSelectionCandidate[];
} {
  const groups: GroupSelectionCandidate[] = [];
  const outsiders: GroupSelectionCandidate[] = [];
  const seen = new Set<string>();
  selected.forEach((node) => {
    if (seen.has(node.id)) return;
    seen.add(node.id);
    const role = selectionRole(node);
    if (role === "group") groups.push(node);
    else if (role === "outsider") outsiders.push(node);
  });
  return { groups, outsiders };
}

/** 按类型的默认尺寸；未知类型与没有 type 同路，落 image 兜底档。
 *  ★ 与按 kind 的表**不是同一张表**（那张没有 table / sticker 两档），别顺手合并。 */
function defaultNodeSizeForType(nodeType: string | undefined): Size {
  const knownSize = NODE_DEFAULT_SIZE_BY_TYPE[nodeType ?? ""];
  return knownSize ?? NODE_DEFAULT_SIZE_BY_TYPE.image;
}

/**
 * 父先于子 —— React Flow v12 对 `nodes` 数组的**硬要求**：父在数组里排到孩子后面时，
 * 渲染器认不出父子、把孩子当根节点处理（逐帧告警，拖组也不带走孩子）。
 *
 * 两个入口都要过这一关（只有一份判据）：
 * ① **UI 建组**：`groupSelectedNodes` 现场排新数组；
 * ② **读回来的画布**：后端/MCP 建组把组追加在数组末尾，`useCanvasDocument` 套用
 *    画布时也要过一遍本函数。
 *
 * 判据：**不动父子关系**（那是 `parentId` 的事），只动**顺序**——每个节点都排在它的
 * 祖先之后；多个根与兄弟保持它们在入参里的相对次序（稳定）。返回新数组。
 *
 * 实现走"按入参顺序逐个发射，发射前先递归发射祖先（祖先先出）"：父一定落在它的
 * 第一个孩子之前，且不会越过任何在入参里排在更前面的无关节点。
 */
export function orderParentsBeforeChildren(
  nodes: readonly CanvasFlowNode[],
): CanvasFlowNode[] {
  const emitted = new Set<CanvasFlowNode>();
  const visiting = new Set<CanvasFlowNode>();
  const ordered: CanvasFlowNode[] = [];

  const emitAfterAncestors = (node: CanvasFlowNode): void => {
    // 已在结果里、或正在本次祖先链上（异常数据成环时）⇒ 不再深入，避免重复/死循环。
    if (emitted.has(node) || visiting.has(node)) return;
    visiting.add(node);
    const { parentId } = node;
    const hasParent = typeof parentId === "string" && parentId.length > 0;
    if (hasParent) {
      const parent = nodes.find((candidate) => candidate.id === parentId);
      if (parent !== undefined && parent !== node) emitAfterAncestors(parent);
    }
    visiting.delete(node);
    if (!emitted.has(node)) {
      emitted.add(node);
      ordered.push(node);
    }
  };

  for (const node of nodes) emitAfterAncestors(node);
  return ordered;
}

interface GroupChildInput {
  position: Position;
  size?: Size;
  type?: string;
}

interface GroupBounds {
  position: Position;
  size: Size;
}

/** 单个孩子占的矩形（左/上/右/下）与组包围盒的换算分开，边界读法只有一份。 */
function childEdges(child: GroupChildInput): {
  left: number;
  top: number;
  right: number;
  bottom: number;
} {
  const size: Size | undefined = child.size ?? defaultNodeSizeForType(child.type);
  // 坏 `size`（例如 `{}`）在这里取不到宽高、算术里传染成 NaN——这是已知并保留的
  // 行为：`??` 只挡 null / undefined，所以下面两行**故意**不强转数字。
  const width = (size as { width: number }).width;
  const height = (size as { height: number }).height;
  return {
    left: child.position.x,
    top: child.position.y,
    right: child.position.x + width,
    bottom: child.position.y + height,
  };
}

/** 孩子包围盒 + 内边距。
 *
 * ⚠️ 尺寸用的是 **`child.size ?? defaultNodeSizeForType(child.type)`**——**不是**
 * `sizes[mode]`。这一层只认节点自己的 `size` 旧字段；只有 `sizes[mode]` 的孩子会用
 * 默认尺寸撑框。
 */
function computeGroupBounds(children: readonly GroupChildInput[]): GroupBounds {
  let left = Number.POSITIVE_INFINITY;
  let top = Number.POSITIVE_INFINITY;
  let right = Number.NEGATIVE_INFINITY;
  let bottom = Number.NEGATIVE_INFINITY;
  children.forEach((child) => {
    const edges = childEdges(child);
    left = Math.min(left, edges.left);
    top = Math.min(top, edges.top);
    right = Math.max(right, edges.right);
    bottom = Math.max(bottom, edges.bottom);
  });
  const originX = left - GROUP_NODE_PADDING_X;
  const originY = top - GROUP_NODE_PADDING_TOP;
  const width = right - left + GROUP_NODE_PADDING_X * 2;
  const height = bottom - top + GROUP_NODE_PADDING_TOP + GROUP_NODE_PADDING_BOTTOM;
  return { position: { x: originX, y: originY }, size: { width, height } };
}

/** 参与计算的模式 = 当前模式 + 这些节点自己带过的模式（先出现先排）。 */
function collectModesInPlay(
  outsiders: readonly CanvasFlowNode[],
  mode: CanvasMode,
): string[] {
  const modes: string[] = [mode];
  for (const outsider of outsiders) {
    for (const candidate of Object.keys(outsider.positions ?? {})) {
      if (!modes.includes(candidate)) modes.push(candidate);
    }
  }
  return modes;
}

/** 某个模式有没有坐标：空 / 缺失都算没有（`{x:0,y:0}` 是合法坐标，算有）。 */
function hasPositionInMode(node: CanvasFlowNode, mode: string): boolean {
  return Boolean(node.positions?.[mode]);
}

/** 每个模式各算一份包围盒；某个模式缺任何一个参与者的坐标 ⇒ 那个模式**整个跳过**
 *  （不给它编一个原点）。
 *
 *  ★ 用 `positions?.[mode]` 而不是 RF 的 `position`：后者在投影时兜过 `{x:0,y:0}`，
 *  拿它当"有坐标"会把缺坐标那一格判成有。 */
function computeBoundsByMode(
  outsiders: readonly CanvasFlowNode[],
  modes: readonly string[],
): Map<string, GroupBounds> {
  const boundsByMode = new Map<string, GroupBounds>();
  modes.forEach((mode) => {
    if (!outsiders.every((outsider) => hasPositionInMode(outsider, mode))) return;
    const childInputs = outsiders.map((child) => ({
      position: child.positions[mode],
      size: child.size,
      type: child.type,
    }));
    boundsByMode.set(mode, computeGroupBounds(childInputs));
  });
  return boundsByMode;
}

/** 组节点本体：RF 当前视图位置 = 当前模式的包围盒原点；`positions`/`sizes` 带全模式。 */
function buildGroupNode(
  groupId: string,
  activeBounds: GroupBounds,
  boundsByMode: ReadonlyMap<string, GroupBounds>,
): CanvasFlowNode {
  const positions: Record<string, Position> = {};
  const sizes: Record<string, Size> = {};
  boundsByMode.forEach((bounds, mode) => {
    positions[mode] = bounds.position;
    sizes[mode] = bounds.size;
  });
  const { position, size } = activeBounds;
  return {
    id: groupId,
    type: GROUP_NODE_TYPE,
    position,
    positions,
    // 旧字段 `size` 对应**当前模式**的包围盒；`sizes` 带全模式。
    size,
    sizes,
    width: size.width,
    height: size.height,
    // 今天没有命名入口：组名留空。空 `data` 会在落盘剪枝时被剪掉，不写空对象进文件。
    data: {},
    meta: { zIndex: GROUP_Z_INDEX },
  };
}

/** 成员改挂到组下：坐标从绝对转成**相对组原点**（所有参与模式各转一份），
 *  RF 当前视图位置跟着当前模式走。非成员直接返回（同一个对象引用）。 */
function reparentChildren(
  nodes: readonly CanvasFlowNode[],
  childIds: ReadonlySet<string>,
  groupId: string,
  mode: CanvasMode,
  boundsByMode: ReadonlyMap<string, GroupBounds>,
): CanvasFlowNode[] {
  const nextNodes: CanvasFlowNode[] = [];
  for (let index = 0; index < nodes.length; index += 1) {
    const node = nodes[index];
    if (!childIds.has(node.id)) {
      nextNodes[nextNodes.length] = node;
      continue;
    }
    const nextPositions: Record<string, Position> = { ...(node.positions ?? {}) };
    for (const [candidate, bounds] of boundsByMode) {
      const absolute = node.positions?.[candidate];
      if (!absolute) continue;
      nextPositions[candidate] = {
        x: absolute.x - bounds.position.x,
        y: absolute.y - bounds.position.y,
      };
    }
    const relative = nextPositions[mode];
    const child: CanvasFlowNode = { ...node };
    child.positions = nextPositions;
    child.position = { x: relative.x, y: relative.y };
    child.parentId = groupId;
    nextNodes[nextNodes.length] = child;
  }
  return nextNodes;
}

/** 取当前模式那一格包围盒；没有就是"现在还不能建"。 */
function readActiveBounds(
  boundsByMode: ReadonlyMap<string, GroupBounds>,
  mode: string,
): GroupBounds | undefined {
  return boundsByMode.get(mode);
}

/** 建组：选中 ≥2 个无父节点 ⇒ 造组节点 + 把成员坐标转成相对、`parentId` 指向组。 */
export function groupSelectedNodes(input: LocalGroupInput): LocalGroupOutcome {
  const { nodes, selectedIds, mode } = input;
  const newGroupId = input.newGroupId ?? createGroupNodeId;
  const { groups, outsiders, skippedNodeIds } = triage(nodes, selectedIds);

  // 本版只做 CREATE（见模块头）。**不静默**：把下场说清楚，由调用方出声。
  if (groups.length > 0) return { kind: "merge-unsupported", nodes: [...nodes], skippedNodeIds };
  // 没有可建的：正常返回，不是错误。
  if (outsiders.length <= 1) return { kind: "nothing-to-group", nodes: [...nodes], skippedNodeIds };

  const boundsByMode = computeBoundsByMode(outsiders, collectModesInPlay(outsiders, mode));
  const activeBounds = readActiveBounds(boundsByMode, mode);
  if (activeBounds === undefined) {
    // 缺坐标那一格：与"没有可建的"**不是一回事**——一个是"现在还不能做"，
    // 一个是"没有什么可做"。
    const missingNodeIds = outsiders
      .filter((outsider) => !hasPositionInMode(outsider, mode))
      .map((outsider) => outsider.id);
    return {
      kind: "incomplete-positions",
      nodes: [...nodes],
      missingNodeIds,
      skippedNodeIds,
    };
  }

  const createdGroupId = newGroupId();
  const childIds = toIdSet(outsiders.map((outsider) => outsider.id));
  const nextNodes = reparentChildren(nodes, childIds, createdGroupId, mode, boundsByMode);

  // ★ 组节点插在**第一个孩子之前**（已知差异 ①）：React Flow v12 要求父节点在数组里
  // 排在孩子前面，否则告警并把孩子当根节点处理。判据本体＝`orderParentsBeforeChildren`
  // （读回来那条路也走它，只有这一份）。
  const orderedNodes = orderParentsBeforeChildren([
    ...nextNodes,
    buildGroupNode(createdGroupId, activeBounds, boundsByMode),
  ]);

  return { kind: "created", nodes: orderedNodes, groupId: createdGroupId, skippedNodeIds };
}
