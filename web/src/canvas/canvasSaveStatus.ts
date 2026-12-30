/** 画布保存失败面 · **卡片那一侧的注入点**（★ P-258）。
 *
 * ## 为什么要有它
 *
 * E73 现场：生成完成后保存画布被 409 `CANVAS_STALE_VERSION_REJECTED` 拒，画布顶部
 * 已经弹出红条（「画布已被其他写入者修改…重新加载」），而同一屏的媒体卡上仍写着
 * 「已保存到节点上（画布会自动落盘）」——**两条互相打脸的实话**。
 *
 * 根因不是卡片撒谎：`updateNodeData` 的返回值只表示"patch 已并进本地节点、已入队落盘"
 * （`nodeDataWrite.ts` 的契约），它**看不见**随后队列那一发被服务端拒。卡片的
 * "saved" 状态因此只覆盖到"交给队列"，而"真的落盘"这一格在 `useCanvasDocument`。
 *
 * 这一格把后者的结论（`controller.lastSaveFailed`）接到卡片上：保存失败时，卡片不再说
 * "已保存到节点上"，改说"还没落盘"（并指向画布上方的红条／它的「重新加载」动作）。
 * 不做"自动重试/自动覆盖"（见 `CanvasView` 的冲突横幅）。
 *
 * ## 为什么是布尔位、不是 `saveError` 对象
 *
 * 横幅可以被用户按「知道了」关掉（`dismissSaveError`），但"这些编辑还没进盘"不因关
 * 横幅而改变——用 `saveError` 当信号，关掉横幅后卡面会**倒回**「已保存到节点上」，
 * 又是一句假话。`lastSaveFailed` 的归假点只有"真落盘成功 / 整份服务端版套上"两处。
 *
 * ## 缺省值为什么是 `false`
 *
 * 与 `nodeDataWrite.ts` 同一条口径：没装 provider 时**降级、不撒谎**——卡片按
 * "没有失败面"处理（老树/单测里不装它，行为与从前一致）。生产装配点是
 * `CanvasView.tsx` 的 `<CanvasSaveStatusProvider>`。
 */

import { createContext, useContext } from "react";

const CanvasSaveStatusContext = createContext<boolean>(false);

export const CanvasSaveStatusProvider = CanvasSaveStatusContext.Provider;

/** 有没有"保存失败且尚未收口"这回事（`false`＝没有，或没装 provider）。 */
export function useCanvasSaveFailure(): boolean {
  return useContext(CanvasSaveStatusContext);
}
