/** 引用与依赖的**入口** —— 顶栏一颗钮 ＋ 一个浮层装 `ReferencesPanel`。
 *
 * ## 为什么入口是这个形状（有意的口径差，已记录在案）
 *
 * 本仓前端是**一个画布壳**（`App.tsx`：顶栏 ＋ `CanvasView`），既没有 TipTap 提示词层、
 * 也没有资产悬停卡那一层（两处宿主都在别的包里）⇒ 吞掉那两个挂点、把入口落成**顶栏钮**，
 * 浮层里装的仍是两族原来的面（候选列表 ＋ 可用性；三段依赖树）。
 *
 * 形状照 `MemoryEntry` / `TextVersionEntry` 的同例：顶栏钮 ＋ 自持客户端的浮层。
 *
 * ★ 早先死挂载者清理更正（本文件**没删**，两条一起记）：
 * 1. 上句那两处同例（`MemoryEntry.tsx`／`TextVersionEntry.tsx`）**均已随本次删除**
 *    （原坐标失效、不再引）——同形（钮＋自持客户端浮层）的现役同例＝
 *    `luts/LutLibraryEntry.tsx`。
 * 2. 本文件的 `ReferencesEntry` 组件同样是**零生产挂载者**（只剩自己的用例），但**未删**：
 *    同文件导出的 `REFERENCES_ENTRY_LABEL` 仍被 `shell/pages/AssetsPage.tsx` 生产消费
 *    （★ 早先更正：资产页重排后不再有「引用与依赖」页签，这枚常量改作**关系弹层
 *    的标题**——仍是真消费，见 `AssetsPage.tsx` 的 `ASSETS_RELATIONS_DIALOG_TITLE`），
 *    删文件会带红、且常量挪家要先动那个页面——「删文件时 tsc 当场报错」本身就是提醒，
 *    留给后续处理。
 *
 * ## 客户端从哪来
 *
 * 生产：`createCanvasReferencesClient` / `createDependenciesClient`
 * （`resolveGatewayBaseUrl()` 是网关基址的唯一事实源）；
 * 测试：注入假实现（两个 `*Client` prop）。`App.tsx` 只挂这一颗钮，不碰基址口径。
 */

import { useMemo, useState } from "react";
import { Network } from "lucide-react";

import { Button } from "../components/ui/button";
import { Dialog, DialogContent, DialogOverlay, DialogPortal } from "../components/ui/dialog";
import { resolveGatewayBaseUrl } from "../canvas/constants";
import { createCanvasReferencesClient, type CanvasReferencesClient } from "./canvasReferencesApi";
import { createDependenciesClient, type DependenciesClient } from "./dependenciesApi";
import { ReferencesPanel } from "./ReferencesPanel";

/** 顶栏钮上的字（面板标题见 `referencesConstants.REFERENCES_PANEL_TITLE`）。 */
export const REFERENCES_ENTRY_LABEL = "引用与依赖";

export interface ReferencesEntryProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  referencesClient?: CanvasReferencesClient;
  dependenciesClient?: DependenciesClient;
}

export function ReferencesEntry({
  referencesClient: injectedReferences,
  dependenciesClient: injectedDependencies,
}: ReferencesEntryProps = {}) {
  const [referencesClient] = useState<CanvasReferencesClient>(
    () => injectedReferences ?? createCanvasReferencesClient({ baseUrl: resolveGatewayBaseUrl() }),
  );
  const [dependenciesClient] = useState<DependenciesClient>(
    () => injectedDependencies ?? createDependenciesClient({ baseUrl: resolveGatewayBaseUrl() }),
  );
  const [open, setOpen] = useState(false);
  const panel = useMemo(
    () => ({ referencesClient, dependenciesClient }),
    [referencesClient, dependenciesClient],
  );

  return (
    <>
      <Button
        type="button"
        variant="secondary"
        data-action-ui-id="references-entry"
        className="active:bg-header-foreground active:text-header"
        onClick={() => setOpen(true)}
      >
        <Network aria-hidden="true" />
        {REFERENCES_ENTRY_LABEL}
      </Button>
      {open && (
        <Dialog open onOpenChange={(next) => (!next ? setOpen(false) : undefined)}>
          <DialogPortal>
            <DialogOverlay />
            <DialogContent className="h-[min(640px,84vh)] max-w-[640px] gap-0 p-0">
              <ReferencesPanel
                referencesClient={panel.referencesClient}
                dependenciesClient={panel.dependenciesClient}
              />
            </DialogContent>
          </DialogPortal>
        </Dialog>
      )}
    </>
  );
}
