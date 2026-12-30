/** 画布文档的类型定义 —— `<repo>/src/canvas/models.py` 的逐键对应。
 *
 * Why 逐键对应而不是自定义形状：后端是唯一的画布契约方（37 条路由已收官、
 * 后端零改动），前端类型必须与 `CanvasFile` / `CanvasNode` / `CanvasEdge` /
 * `DeletionIntent` 一一对应。"字段缺失 ≠ 值为 null"的约定同样适用于这里——
 * 可选键全部用 `?`，序列化时缺键就是缺键。
 */

export type CanvasMode = "freeform" | "workflow";

export type CanvasNodeType =
  | "image"
  | "video"
  | "audio"
  | "text"
  | "file"
  | "placeholder"
  | "table"
  | "group"
  | "sticker";

export interface Position {
  x: number;
  y: number;
}

export interface Size {
  width: number;
  height: number;
}

export interface CanvasNode {
  id: string;
  type: CanvasNodeType;
  /** 按 mode 分键——同一份 nodes 同时服务 freeform / workflow 两种视图。 */
  positions: Record<string, Position>;
  /** 旧字段，只对应当前 mode。权威在 sizes。（models.py:52） */
  size?: Size;
  sizes?: Record<string, Size>;
  /** 资产 UUID，仅资产支撑型有。 */
  assetId?: string;
  /** 所在帧组的 id。 */
  parentId?: string;
  /** 多图槽位组（另一种分组）。 */
  groupId?: string;
  round?: number;
  /** 懒创建的空卡。 */
  isEmpty?: boolean;
  data?: Record<string, unknown>;
  meta?: Record<string, unknown>;
}

export interface CanvasEdge {
  id: string;
  source: string;
  target: string;
  type: string;
  sourceHandle?: string;
  targetHandle?: string;
  data?: Record<string, unknown>;
}

export interface CanvasFile {
  version: number;
  mode: CanvasMode;
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  hiddenAssetIds?: string[];
}

/** 渲染端提交的删除举证（`src/canvas/models.py` 的 `DeletionIntent`）。 */
export interface DeletionIntent {
  operationId: string;
  version?: number;
  removedNodeIds: string[];
  removedEdgeIds?: string[];
  highBlastConfirmed?: boolean;
}

export interface SaveOptions {
  deletionIntent?: DeletionIntent;
}

/** 保存应答体的两种形状（app.py save_response_body）：成功只有 `ok`；
 * 被 fence 去重时多带 `superseded` 与 `revision`。 */
export type SaveResult =
  | { ok: true; superseded?: undefined; revision?: undefined }
  | { ok: true; superseded: true; revision: number };

export const CANVAS_MODES: readonly CanvasMode[] = ["freeform", "workflow"];

export const CANVAS_NODE_TYPES: readonly CanvasNodeType[] = [
  "image",
  "video",
  "audio",
  "text",
  "file",
  "placeholder",
  "table",
  "group",
  "sticker",
];
