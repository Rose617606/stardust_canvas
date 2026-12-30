/** 默认节点注册 —— 把本仓的节点组件装进 NodeRegistry。
 *
 * 注册范围按包规格第 4 步：text / media 系 / group 三类。
 * ~~`placeholder` / `table` / `sticker` 不注册——画布会回落到 React Flow 默认节点框
 * （可看可拖，不可编辑），它们的自定义组件已记录在案。~~
 *
 * ## ⚑ 补位（`placeholder` 的注册补位）——`placeholder` **必须**注册
 *
 * 上面那句划掉的是 `placeholder`：失败/在途态**只住在** `type="placeholder"` 的卡上
 *（建卡 `placeholder_lifecycle.add_placeholder`／`placeholder_batch.create_placeholder`；
 * 翻错 `fail_placeholder`），不注册的后果＝这些卡在真机上落 React Flow 默认节点框：
 * **一张空白**（已复核确认：失败卡 `9e3c45a5` 渲染成 `react-flow__node-default`、
 * `media-node-face-failed` 零个；#1「失败跳脸」与 #7 的在途半全靠这一条才活着）。
 * 它映射到 `MediaNode`：状态面读的就是 `data.status`/`errorMessage`/`errorReason`
 * 那几格，与真实卡键面逐一对上
 *（`placeholder_lifecycle.py` 的 `add_placeholder` 建卡键 ＋ `fail_placeholder` 失败补丁键）。
 *
 * ## `table` / `sticker` 的记录决定（**改钉两处：两个都注册了**）
 *
 * - ~~`table`：后端有表格节点面……但**前端表格卡没有组件**……将来做表格卡时**注册一张
 *   自己的卡**，不进 `MediaNode`（它不是媒体卡：没有 `path`/媒体元素/提示词那一套）。~~
 *   **★ A7：那个"将来"就是现在**——`web/src/nodes/TableNode.tsx` 落地并
 *   在下面**注册**（`type: "table"` → `TableNode`），卡面为只读预览；**全屏表格编辑器
 *   没做**（列/行/筛选/行高/附件四套 UI 是一整件事），已记录在案。
 *   仍然**不进 `MediaNode`**（原判据不变：它不是媒体卡）。
 * - ~~`sticker`：类型在模型里（`src/canvas/models.py` 的 `CanvasNodeType` / `constants.py` 的 `CANVAS_NODE_TYPES`），但本仓
 *   **既没有产出方、也没有组件**（`grep sticker src/server` 无路由）。将来若做贴纸卡再注册。~~
 *   **★「贴纸（sticker）写了为何前端不暴露出来 暴露出来 注册吧」**：
 *   `web/src/nodes/StickerNode.tsx` 落地并在下面**注册**（`type: "sticker"` →
 *   `StickerNode`）。8 个内建资产见 `stickerAssets.ts`。
 *
 *   ⚠️ **注册 ≠ 能新建**：本仓 `POST /api/canvas/add-node` **强制要 `assetId`**
 *   （`src/server/app.py` 的 `_extract_add_node_request`：`ASSET_ID_REQUIRED_MESSAGE`
 *   照实 `assetId must be a non-empty string`），而 sticker **永远没有 assetId**
 *   （`src/canvas/constants.py` 照实「table / placeholder / group / sticker
 *   永远没有 assetId」）⇒ **注册后只有画布 JSON 里本来就有的贴纸会上屏；UI 里造不出
 *   新贴纸。** "没有产出方"这个事实没变（`grep sticker src/server` 仍无建贴纸路由）。
 *
 * 今天**没有**任何已记录类型回落 React Flow 默认框——`placeholder`（补位）、
 * `table`（A7）、`sticker` 三者都已有组件；`sticker` 的差别只在"能上屏、不能新建"。
 */

import { NodeRegistry } from "../canvas/NodeRegistry";
import { TextNode } from "./TextNode";
import { MediaNode } from "./MediaNode";
import { GroupNode } from "./GroupNode";
import { TableNode } from "./TableNode";
import { StickerNode } from "./StickerNode";

const BOTH_MODES = ["freeform", "workflow"] as const;

export function registerDefaultNodes(registry: NodeRegistry): NodeRegistry {
  registry.register({ type: "text", supportedModes: [...BOTH_MODES] }, TextNode);
  for (const mediaType of ["image", "video", "audio", "file"] as const) {
    registry.register({ type: mediaType, supportedModes: [...BOTH_MODES] }, MediaNode);
  }
  // 占位卡（补位，见文件头）：失败/在途/空态三张脸都在 MediaNode 里；`placeholder`
  // 不在上面 media 循环里——它不按"媒体类型"分表，四个媒体类型共用一个组件。
  registry.register({ type: "placeholder", supportedModes: [...BOTH_MODES] }, MediaNode);
  registry.register({ type: "group", supportedModes: [...BOTH_MODES] }, GroupNode);
  // 表格卡（A7）：见文件头那段的更正——`table` 不再回落 React Flow 默认框。
  registry.register({ type: "table", supportedModes: [...BOTH_MODES] }, TableNode);
  // 贴纸卡：见文件头那段的更正——`sticker` 不再回落默认框；
  // ⚠️ 注册只保证"盘上已有的贴纸能上屏"，不提供新建入口（add-node 要 assetId）。
  registry.register({ type: "sticker", supportedModes: [...BOTH_MODES] }, StickerNode);
  return registry;
}
