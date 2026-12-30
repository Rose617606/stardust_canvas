/** 工作流清单的注入点 —— 卡上「选模型」拉 `GET /api/canvas/workflows` 的那一跳。
 *
 * Why 要一条新缝：清单的传输面已经存在（`canvas/generationTaskApi.ts` 的
 * `listWorkflows`，建卡菜单在用），但**媒体节点是 React Flow 按 nodeTypes 渲染的**，
 * 拿不到 CanvasView 手里的 client（与 `nodeDataWrite` / `generationApi` 同一条理由）。
 * 这里只做注入，不复制协议：缺省实现就是 `createGenerationTaskClient` 那一个方法。
 *
 * 卡上「选模型」的判据在 `canvas/standaloneWorkflows.ts`（唯一一份）；本文件只负责
 * "清单从哪来"。测试从这里注入假清单，不装被测物本身。
 */

import { createContext, useContext, useMemo } from "react";
import {
  createGenerationTaskClient,
  type WorkflowOption,
} from "../canvas/generationTaskApi";
import { DEFAULT_GENERATION_BASE_URL } from "../generation/generationApi";

export type ListWorkflowsFn = () => Promise<WorkflowOption[]>;

const WorkflowListContext = createContext<ListWorkflowsFn | null>(null);

export const WorkflowListProvider = WorkflowListContext.Provider;

export function useListWorkflows(): ListWorkflowsFn {
  const injected = useContext(WorkflowListContext);
  // Why useMemo：没装 provider 时每次 render 现造一个，会让它成为"每次都换"的依赖
  //（与 `useGenerationClient` 同一条防御）。
  return useMemo(
    () =>
      injected ??
      (() => createGenerationTaskClient({ baseUrl: DEFAULT_GENERATION_BASE_URL }).listWorkflows()),
    [injected],
  );
}
