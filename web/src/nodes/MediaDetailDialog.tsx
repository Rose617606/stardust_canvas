/** 「详细编辑」居中对话框 —— 媒体卡（图片/视频/音频）的统一承载面。
 *
 * 「卡面只保留媒体、放大/播放、必要的生成主钮或详细编辑入口；
 * 点『详细编辑』进**居中对话框**（复用 ui/dialog 素坯，参考文本卡编辑窗，
 * 不要全屏铺满）。对话框里承载全部现有功能与新增生成能力。
 * 详细编辑窗里可分区/滚动，但卡面无滚动。」
 *
 * ## 为什么是壳、不是第二套实现
 *
 * 这个组件**只做壳**：Dialog 素坯（Radix 的 Esc/遮罩/焦点环）＋ 标题栏 ＋ 可滚动内容区。
 * 承载什么由宿主（`MediaNode`）作为 children 传进来——提示词、模型选择、参数 chip、
 * 生成、编辑、连线加工仍是**同一批** handler/state（没有任何一份被复制到第二处）。
 * 「详细编辑」因此不是第二套生成实现，而是同一套 UI 的另一个宿主。
 *
 * ## 形态（与文本卡编辑窗同例，`editor/TextFullscreen.tsx`）
 *
 * - 宽 `min(720px, 视口-2rem)`、高 `min(85vh, 760px)`——居中、不是全屏铺满；
 * - 内容区 `overflow-y-auto`：卡上不许滚，功能挤不下就在窗里滚；
 * - 关闭三条路（✕／Esc／点遮罩）都汇到 `onClose`（Radix 的 dismiss 默认行为）。
 */

import { X } from "lucide-react";
import { Button } from "../components/ui/button";
import { FieldGroup, FieldLegend, FieldSet } from "../components/ui/field";
import { ScrollArea } from "../components/ui/scroll-area";
import { Dialog, DialogContent, DialogPortal } from "../components/ui/dialog";
import { MEDIA_DETAIL_DIALOG_Z_CLASS } from "../canvas/layerStack";

/** 对话框与内容区的测试锚（用例按它认「窗开着」与「窗里滚不滚」）。 */
export const MEDIA_DETAIL_DIALOG_TESTID = "media-node-detail-dialog";
export const MEDIA_DETAIL_BODY_TESTID = "media-node-detail-body";
/** 底栏（sticky footer：生成按钮与数量档位）。 */
export const MEDIA_DETAIL_FOOTER_TESTID = "media-node-detail-footer";
/** 卡面上那枚打开它的入口。 */
export const MEDIA_DETAIL_OPEN_TESTID = "media-node-detail-open";

const DETAIL_TITLE = "详细编辑";
const DETAIL_CLOSE_LABEL = "关闭详细编辑";

/** 详细编辑窗里的一个分区：官方 `FieldSet` ＋ `FieldLegend` 语义（取
 *  shadcn 的 `field` 注册项），分区之间用 `Separator`；首块无线。 */
export function MediaDetailSection({
  title,
  children,
  testid,
}: {
  title: string;
  children: React.ReactNode;
  testid?: string;
}) {
  return (
    <FieldSet
      // 本仓不引 preflight：原生 `fieldset` 自带 2px groove 边框，必须显式归零，
      // 只保留分区之间的顶部细线（首块无线）。
      className="m-0 min-w-0 border-0 border-t border-solid border-rule p-0 pt-3 first:border-t-0 first:pt-0"
      data-testid={testid}
      aria-label={title}
    >
      <FieldLegend className="m-0 text-[12px] leading-[1.3] font-semibold text-foreground">
        {title}
      </FieldLegend>
      <FieldGroup className="gap-2">{children}</FieldGroup>
    </FieldSet>
  );
}

export interface MediaDetailDialogProps {
  open: boolean;
  onClose: () => void;
  /** 固定在对话框底栏的东西（生成按钮必须 sticky footer，
   *  任何滚动位置都在）。 */
  footer?: React.ReactNode;
  /** UX-05（第 5.3 节）：左栏固定预览——图片/视频/波形在当前素材位
   *  可见，参数在右栏滚动。不传则退回单列（与旧形态一致）。 */
  preview?: React.ReactNode;
  children: React.ReactNode;
}

export function MediaDetailDialog({
  open,
  onClose,
  footer,
  preview,
  children,
}: MediaDetailDialogProps) {
  if (!open) return null;
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogPortal>
        {/* 详情档 `MEDIA_DETAIL_DIALOG_Z_CLASS`（`canvas/layerStack.ts`）：画布工具浮坞
            z-[57]（见 `OutpaintModeOverlay` / `FilePanel` 的同款约定），对话框必须到 60，
            否则会被浮坞压住；放大层再高一档（`IMAGE_LIGHTBOX_Z_CLASS`，P-398）。
            ★ UX-05：桌面宽档 1080px（第 5.3 节「约 960–1080px 双栏」；原 720px
            单列档作废）——窄屏仍按 `calc(100vw-2rem)` 收，不做全屏编辑器。 */}
        <DialogContent
          className={`${MEDIA_DETAIL_DIALOG_Z_CLASS} flex h-[min(85vh,760px)] w-[min(1080px,calc(100vw-2rem))] max-w-none flex-col gap-0 overflow-hidden p-0`}
          aria-label={DETAIL_TITLE}
          aria-describedby={undefined}
          data-testid={MEDIA_DETAIL_DIALOG_TESTID}
        >
          <div className="flex flex-none items-center gap-2 border-b border-border px-4 py-2.5">
            <span className="text-[14px] leading-[1.3] font-semibold text-foreground">
              {DETAIL_TITLE}
            </span>
            <span className="min-w-0 flex-1 truncate text-[11px] leading-[1.3] text-muted-foreground" />
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="size-7 flex-none"
              data-testid="media-node-detail-close"
              aria-label={DETAIL_CLOSE_LABEL}
              onClick={onClose}
            >
              <X aria-hidden="true" />
            </Button>
          </div>
          {/* ★ UX-05 布局：≥960px 双栏（左预览固定、右参数滚动）；窄屏单列
              （预览折到参数上方）。Why 用容器宽度媒体查询而不是窗口宽度：本组件
              只在画布宿主里出现，容器≈窗口，但 min-[960px] 不被外层断点影响。 */}
          <div
            className="flex min-h-0 flex-1 flex-col min-[960px]:flex-row"
            data-testid="media-node-detail-layout"
            data-layout={preview ? "split" : "single"}
          >
            {preview ? (
              <div
                className="flex min-h-0 flex-none flex-col gap-2 border-b border-rule px-4 py-3 min-[960px]:w-[42%] min-[960px]:border-b-0 min-[960px]:border-r"
                data-testid="media-node-detail-preview-column"
              >
                {preview}
              </div>
            ) : null}
            {/* 内容区：官方 `ScrollArea`（取 shadcn `scroll-area` 注册项）——
                卡上不滚，窗里滚（「详细编辑窗里可分区/滚动，但卡面无滚动」）。
                ★ UX-05：`min-w-0` 必给——flex 项默认 `min-width:auto`，右栏会被长内容
                  （如语音块那行）撑到 655px、顶出对话框右边界；真机 1024 复现后修。 */}
            <ScrollArea className="min-h-0 min-w-0 flex-1" data-testid={MEDIA_DETAIL_BODY_TESTID}>
              <div className="flex min-w-0 flex-col gap-3 px-4 py-3">
                {children}
              </div>
            </ScrollArea>
          </div>
          {footer ? (
            <div
              className="flex flex-none flex-col gap-1 border-t border-border bg-popover px-4 py-2.5"
              data-testid={MEDIA_DETAIL_FOOTER_TESTID}
            >
              {footer}
            </div>
          ) : null}
        </DialogContent>
      </DialogPortal>
    </Dialog>
  );
}
