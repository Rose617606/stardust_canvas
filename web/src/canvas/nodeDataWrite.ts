/** 「按节点改 data」那一口的注入点 —— `updateNodeData`（**转述**：`压缩归档`
 * 是打包产物、不在本机可读范围，只能到"可搜函数名"级——
 * 对照锚只有函数名本身，没有字面引文级证据）。
 *
 * ⚠️ **这个文件里没有任何请求代码**（没有 URL、没有 fetch）：它只是一条**缝**，把
 * 画布文档那一层（`useCanvasDocument.updateNodeData` —— 全仓唯一"改本地节点再常规
 * 落盘"的口）接到 React Flow 的节点组件上。媒体节点是 React Flow 按 `nodeTypes` 表
 * 渲染的，拿不到 `CanvasView` 手里的 controller，所以只能走 context 注入
 * （与 `CanvasRefreshFn` / `ExecuteGroupClient` / `TextContentClient` 同一条理由）。
 *
 * 契约（`CanvasDocumentController.updateNodeData` 满足它）：
 * - 回 `true` = 命中那个节点，patch 已并进它的 `data`，并且**已入队落盘**（80ms 防抖 → 队列）；
 * - 回 `false` = **一格没动**（画布上没有这个 id，或 patch 不是普通对象）——
 *   调用方出声，别装作存上了。
 *
 * Why 缺省是 `null`（而不是在这里现造一个实现）：这一口的实现在**画布文档**那一层，
 * 没有文档就没有这口。没装 provider 时调用方（`MediaNode` 的提示词块）**整个不画**
 * ——**降级，不是撒谎**：画一个"点不动"的编辑框比不画更坏（用户会以为它坏了）。
 *
 * ~~⚠️ **当时的现状**：`CanvasView` **还没有**挂这个 provider——
 * 挂点只能是 `CanvasView`，而它当时被列为只读、不许改动；
 * ⇒ **先记录、等授权后再接那一行**。在此之前，界面里看不见提示词块
 * （**不是"没有入口"，是"入口还没接线"**）。~~
 *
 * ⚠️ **上面那段已被推翻（划掉留痕、不删）**：授权后接线，
 * **现已挂上**——`CanvasView.tsx` 的 `NodeDataWriteProvider`（import ＋
 * `<NodeDataWriteProvider value={controller.updateNodeData}>` 一处 ＋ 闭合标签一处；★ 旧稿写的行号已漂，改按符号名引用）。
 * 所以画布上现在**看得见**提示词块；盯着这一层的是 `CanvasView.prompt.test.tsx` 那两条
 * （把 provider 摘掉 ⇒ 两条当场红）。上段留痕，
 * 是因为"这里出过一次什么"要看得见。
 */

import { createContext, useContext } from "react";

/** 按节点改 `data`：`true` = 落上了（且已入队落盘），`false` = 一格没动。 */
export type UpdateNodeDataFn = (nodeId: string, patch: Record<string, unknown>) => boolean;

const NodeDataWriteContext = createContext<UpdateNodeDataFn | null>(null);

export const NodeDataWriteProvider = NodeDataWriteContext.Provider;

export function useUpdateNodeData(): UpdateNodeDataFn | null {
  return useContext(NodeDataWriteContext);
}
