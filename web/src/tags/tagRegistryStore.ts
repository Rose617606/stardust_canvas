/** 名册的共享快照 —— 「同一 key 全局一份缓存」的最小实现。
 *
 * 为什么要共享而不是各读各的：**两个读点在两棵子树里**——标签面板挂在顶栏
 * （`App.tsx`），节点上的标签胶囊在画布节点里（`CanvasView` 的子树）。React Query
 * 那种"同一 key 全局一份缓存"我们这边没有，所以退化成模块级快照。
 *
 * **不在这里发请求**：名册由标签面板拉（它本来就要拉），拉完 `publish` 进来。
 * 节点胶囊只读——没名册时它什么都不画（不是画一个空壳）。
 */

import { useSyncExternalStore } from "react";
import { normalizeTagRegistry, type CanvasTagRegistry } from "./tagRegistry";
import { seedTagRegistry } from "./tagRegistry";

export interface TagRegistrySnapshot {
  /** `null` = 还没拉到过（与"拉到了、名册是空的"分得开）。 */
  registry: CanvasTagRegistry | null;
}

let snapshot: TagRegistrySnapshot = { registry: null };
const listeners = new Set<() => void>();

const subscribe = (listener: () => void): (() => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

const getSnapshot = (): TagRegistrySnapshot => snapshot;

/** 面板拉到名册后灌进来（规范化一次，与面板渲染用的是同一份判据）。 */
export function publishTagRegistry(raw: unknown): void {
  snapshot = { registry: normalizeTagRegistry(raw) };
  for (const listener of listeners) listener();
}

/** 测试用：清回"没拉到过"。 */
export function resetTagRegistrySnapshot(): void {
  snapshot = { registry: null };
  for (const listener of listeners) listener();
}

/** 读名册；**没拉到过就回种子**（与面板首帧同款，`data ?? seedTagRegistry()`）。 */
export function useTagRegistrySnapshot(): CanvasTagRegistry {
  const current = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
  return current.registry ?? seedTagRegistry();
}
