/** 工作流画像的取数钩子 —— 每条例工作流**读一次图**（导出那条口），结果按 id 缓存。
 *
 * ## 为什么是一个钩子而不是各组件各拉一次
 *
 * 同一份数据三个人要看：卡片（模型就绪度）、抽屉（依赖/资源/参数）、右栏（能调什么）。
 * 三处各拉 = 三倍请求与三份可能不一致的状态；这里拉一次、按 id 发下去。
 *
 * ## 三条规矩
 *
 * - **只认已列出的 id**：清单没回来前不发请求（`workflowIds` 为空 ⇒ 零请求）；
 * - **一 id 一请求**：在途集合挡住 React 严格模式的双触发与重渲染重复拉取；
 * - **失败照实说**：`status: "failed"` 带原因，卡片显示「读不出」，**不冒充「没有依赖」**。
 */

import { useEffect, useRef, useState } from "react";

import type { ComfyUiLibraryClient } from "./comfyuiLibraryApi";
import { deriveWorkflowProfile, type WorkflowProfile } from "./workflowProfile";

export type WorkflowProfileState =
  | { readonly status: "loading" }
  | { readonly status: "ready"; readonly profile: WorkflowProfile }
  | {
      readonly status: "failed";
      readonly error: string;
      /** 图**本身**读不出形状（不是接口/网络失败）⇒ 这条要挂「未验证」标。
       *  为什么分开：**「没读到」不等于「认不出」**——网关没响应时说「未验证」等于替用户冤枉一条好件。 */
      readonly unreadable?: true;
    };

/** 「未验证」判据 —— 卡片与抽屉共用这一条，别两处各写一个 if。
 *
 * 只认两种「认不出」：
 * 1. 图本身读不出形状（`unreadable`）——导入件可能是别的环境导出的；
 * 2. 图能读、但保存节点不在识别表里 ⇒ 产出类型认不出（`mediaType === null`）。
 *
 * ★ 为什么**不把「没有模型文件」算进来**：纯文本/图像处理工作流本来就不需要模型文件，
 *   把空依赖当认不出会把正常件误标成「未验证」。
 */
export function isUnverifiedProfileState(state: WorkflowProfileState | undefined): boolean {
  if (state?.status === "ready") return state.profile.mediaType === null;
  if (state?.status === "failed") return state.unreadable === true;
  return false;
}

export type WorkflowProfileMap = Readonly<Record<string, WorkflowProfileState>>;

/** 只取「读图」一格：测试给替身时不必造整个库客户端。 */
export type WorkflowGraphSource = Pick<ComfyUiLibraryClient, "fetchWorkflowGraph">;

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** 列表 → 画像表（缺失的 id 自动补拉）。 */
export function useWorkflowProfiles(
  client: WorkflowGraphSource,
  workflowIds: readonly string[],
): WorkflowProfileMap {
  const [states, setStates] = useState<WorkflowProfileMap>({});
  // 在途集合用 ref：它不该引起重渲染，也必须在 effect 重跑之间活下来。
  const inflight = useRef<Set<string>>(new Set());
  // 卸载后不再 setState（挂载页切走时请求可能还在路上）。
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // ids 用串拼接当依赖键：调用方每次渲染都新建数组也不至于反复触发。
  const idsKey = workflowIds.join("\u0000");

  useEffect(() => {
    if (idsKey === "") return;
    const ids = idsKey.split("\u0000");
    const pending = ids.filter((id) => id !== "" && !inflight.current.has(id));
    if (pending.length === 0) return;
    for (const id of pending) inflight.current.add(id);
    setStates((current) => {
      const next: Record<string, WorkflowProfileState> = { ...current };
      for (const id of pending) {
        // 已经拿到的稳态不回到 loading（重复挂载时别闪）。
        if (next[id] === undefined) next[id] = { status: "loading" };
      }
      return next;
    });

    const client_ = client;
    for (const id of pending) {
      void (async () => {
        let next: WorkflowProfileState;
        try {
          const graph = await client_.fetchWorkflowGraph(id);
          const profile = deriveWorkflowProfile(graph);
          next =
            profile === null
              ? { status: "failed", error: "这条工作流的文件格式认不出来", unreadable: true }
              : { status: "ready", profile };
        } catch (error) {
          next = { status: "failed", error: errorText(error) };
        } finally {
          inflight.current.delete(id);
        }
        if (!alive.current) return;
        setStates((current) => ({ ...current, [id]: next }));
      })();
    }
  }, [client, idsKey]);

  return states;
}
