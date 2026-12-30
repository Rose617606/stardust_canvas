/** 空白媒体卡 —— P-359（根 P-271）：**不选文件也能建节点**。
 *
 * ## 为什么必须有这一支
 *
 * 本仓 P-162 把"建卡"压成"必须先有 vault 资产"（`AddNodeMenu` 模块头的差异 2），于是：
 * - 「我现在不选文件建立不了节点 懂了吗」（P-359 原句）；
 * - 2→1 连线加工里的那个「1」（结果卡）只能拿某个输入文件本身冒充（根因判定）。
 *
 * 这里补回**本地建卡**那一支。刻意不走 HTTP：`POST /api/canvas/media-node` 与
 * `/api/canvas/add-node` 的 DTO 都强制 `assetId`（`server/app.py` 的
 * `_extract_placement_fields`／`_extract_add_node_request`），而空卡没有资产身份。
 * 本地写 store、随**常规落盘**送出去——本仓对应的口是画布文档的
 * `applyLocalNodes`（与建组同一条"改本地 → 80ms 防抖 → 队列"，`useCanvasDocument`
 * 的 `applyLocalNodes` 注释），所以这一支**不新增后端契约**。
 *
 * ## 三个形状决定（都有判据，不是随手写的）
 *
 * 1. **`isEmpty: true` 是节点顶层哨兵**（不是 `data.isEmpty`）——口径见
 *    `generation_task_card.py` 的模块头第 3 条；后端冷启动迁移按它**豁免**重写 id
 *    （`cold_load.node_needs_migration` 第一格），否则一张没有 `assetId` 的 image 节点
 *    会被判成"旧 id 体系"当场换 id。
 * 2. **`positions[mode]` 写当前视图**（`build_media_node` 写死 `workflow`，本支不那样做）：
 *    那张卡是"资产投影"，落位键写死的理由在 `media_node.build_media_node` 那边；
 *    用户在哪个视图里建，卡就得在哪个视图里看得见（`toFlowNode` 只读当前 mode 的坐标）。
 * 3. **`size` 用 `NODE_DEFAULT_SIZE_BY_TYPE` 的兜底档**：MediaNode 根是 `h-full w-full`，
 *    没有显式尺寸时包装盒按内容自量——空卡会缩成一小条。后端建卡也带 `size`
 *    （`media_node.build_media_node` 的 `resolved_size`；缺档回落 image 那一档，
 *    `node_size.default_node_size_for_type` 同一张表）。
 *
 * ⚠️ **本支不做"之后怎么填素材"**：空卡目前只能被连线（左右 Handle 在
 * `MediaNode` 末尾），没有"往这张卡里选文件"的入口——那是 P-271 方案 C
 * （卡下方创作面板）那一层，不在 P-359 范围内。它建出来的卡是**结果卡位**：
 * 与 2→1 连线加工用的是同一张媒体卡（同 type、同 Handle），不是第二种物种。
 */

import type { CanvasMode } from "../types/canvas";
import type { MediaKind } from "../upload/mediaKinds";
import { NODE_DEFAULT_SIZE_BY_TYPE } from "./constants";
import type { CanvasFlowNode } from "./flowTypes";

/** 卡名（节点头部 `data.name`）。三支各自一份——用户一眼能分清建的是哪种空白卡。 */
export const BLANK_MEDIA_NODE_NAME: Readonly<Record<MediaKind, string>> = {
  image: "空白图片卡",
  video: "空白视频卡",
  audio: "空白音频卡",
};

/** 节点 id：正常路径是**裸 uuid**（`media_node.py` 的 `str(uuid.uuid4())`、
 * `placeholder_lifecycle.py` 同款）。`empty-` 前缀反而是"要迁移的旧 id"标记
 * （`cold_load.is_empty_placeholder_id`），**不能借来用**；crypto 缺席的兜底串用
 * `blank-`（不是 `empty-`，不触发那条迁移）。 */
function defaultNewNodeId(): string {
  const randomUUID = globalThis.crypto?.randomUUID;
  if (typeof randomUUID === "function") {
    return randomUUID.call(globalThis.crypto);
  }
  // 兜底与 `createGroupNodeId` 同款（crypto 缺席时才退化）。
  return `blank-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function createBlankMediaNodeId(): string {
  return defaultNewNodeId();
}

export interface BlankMediaNodeInput {
  kind: MediaKind;
  /** 画布坐标（屏幕坐标已由宿主 `screenToFlowPosition` 换算过）。 */
  position: { x: number; y: number };
  /** 当前视图——落位只写这一格（见模块头第 2 条）。 */
  mode: CanvasMode;
  /** id 生成接缝（测试注入固定 id）；缺省裸 uuid。 */
  newNodeId?: () => string;
}

function isFiniteCoordinate(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** 取整并把 `-0` 归一成 `0`：`Math.round(-0.4)` 在 JS 里是 `-0`，而落盘
 * `JSON.stringify(-0)` 写的是 `0`——本地留一个 `-0` 会让"内存里的值与盘上那份"
 * 在 `Object.is` 下不相等（画布文档的对齐/去重判据用的就是它）。 */
function roundCoordinate(value: number): number {
  const rounded = Math.round(value);
  return Object.is(rounded, -0) ? 0 : rounded;
}

/** 建一张**空白媒体卡**（合法的画布节点，直接交给 `applyLocalNodes`）。
 *
 * 坐标取整：后端写侧只收 JS 整数（`app.py` 的 `_is_js_integer`；与
 * `CanvasView.handleCreateTextNode` 同一条 Why），`screenToFlowPosition` 出的是浮点。
 *
 * 坐标不是有限数时抛 `TypeError`——不造一张"点不着"的卡（NaN 落进 `positions`
 * 会让整张卡在画布上消失，而且写入 canvas.json 后整份文件都不健康）。 */
export function createBlankMediaNode(input: BlankMediaNodeInput): CanvasFlowNode {
  if (!isFiniteCoordinate(input.position.x) || !isFiniteCoordinate(input.position.y)) {
    throw new TypeError("createBlankMediaNode: position must contain finite x and y");
  }
  const x = roundCoordinate(input.position.x);
  const y = roundCoordinate(input.position.y);
  const size = NODE_DEFAULT_SIZE_BY_TYPE[input.kind] ?? NODE_DEFAULT_SIZE_BY_TYPE.image;
  return {
    id: (input.newNodeId ?? defaultNewNodeId)(),
    type: input.kind,
    position: { x, y },
    positions: { [input.mode]: { x, y } },
    size: { width: size.width, height: size.height },
    // ★ 与 `useCanvasDocument.toFlowNode` 同一口径：盘上的 `size` 必须**同时**写进
    // React Flow 的显式宽高，包装盒才按 350×350 排；只给 `size` 的话包装盒按内容自量，
    // 而 MediaNode 根是 `h-full w-full`——空卡会缩成一条（真机同款，见 `toFlowNode` 的 Why）。
    width: size.width,
    height: size.height,
    isEmpty: true,
    data: { name: BLANK_MEDIA_NODE_NAME[input.kind] },
  };
}
