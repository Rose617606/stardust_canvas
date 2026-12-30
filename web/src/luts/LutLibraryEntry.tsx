/** LUT 库入口（A11）—— 一颗钮 ＋ 一层浮面（形制照当时的
 * `canvas/` 那两颗常驻入口「文件」／「帮助」，以及 `archive/ArchiveEntry` 的
 * 「钮带浮层」结构）。★ 早先死挂载者清理更正：同例之一
 * `archive/ArchiveEntry.tsx` 已删除（旧坐标失效、不再引）——同形的当时落点＝
 * 同句前半的 `canvas/` 两颗常驻入口，以及**本文件自身**（当时有生产挂载者、未随清理删）。
 *
 * ## ★ 位置变更
 *
 * 「位置可以放到底部画布工具条的 画布工具中」——画布左上角**不再常驻**本文件；
 * 入口改为底部「画布工具」清单里的「LUT 库」一项（`canvas/CanvasToolDock.tsx`）。
 * ⇒ 本文件拆成两半：
 * - `LutLibraryDialog`（钮＋浮面里的**浮面**那一半，可独立挂载）——工具清单用这一半，
 *   状态放在 Dock 的稳定层，菜单收起不会把对话框一起卸载；
 * - `LutLibraryEntry`（钮＋浮面的一体件）——保留原 API 与其自有测试，供将来仍要
 *   "常驻钮"形态的宿主复用；画布当前**不挂**它。
 *
 * ## 入口是**本仓加法**（记录）
 *
 * 本仓没有渲染端调色引擎 ⇒
 * 这一面只到**库**（四条口），落成"入口 ＋ 库管理浮层"：
 * 名取「LUT 库」把话说准（叫「调色」会让人以为点开能套色——那是另一种行为）。
 *
 * ## 挂点为什么在画布上、不在顶栏
 *
 * 两链并行的共享件是 `web/src/App.tsx`（链B·B12 也在册）；本仓既有同例
 * （`CanvasView.tsx` 的「文件」入口当时就是为了绕开它而挂在画布这一层的）
 * ——这一面照这条走，`App.tsx` **零改动**。
 */

import { useRef, useState } from "react";
import { SlidersHorizontal } from "lucide-react";

import { Button } from "../components/ui/button";
import { Dialog, DialogContent, DialogOverlay, DialogPortal } from "../components/ui/dialog";
import { resolveGatewayBaseUrl } from "../canvas/constants";
import { createLutsClient, type LutsClient } from "./lutsApi";
import { LUT_LIBRARY_TITLE } from "./lutsConstants";
import { LutLibraryPanel } from "./LutLibraryPanel";

/** 入口钮名（**本仓加法**，见文件头）。 */
export const LUT_ENTRY_LABEL = "LUT 库";

export interface LutLibraryEntryProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  client?: LutsClient;
  /** 网关基址；缺省 `resolveGatewayBaseUrl()`。 */
  baseUrl?: string;
}

export interface LutLibraryDialogProps {
  /** 受控开合。关着时整件不画（连 Dialog 根都不挂）。 */
  open: boolean;
  /** 关闭（关闭钮／Esc／遮罩都归到这一口）。 */
  onClose: () => void;
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  client?: LutsClient;
  /** 网关基址；缺省 `resolveGatewayBaseUrl()`。 */
  baseUrl?: string;
  /** 关闭后的焦点归还锚。★ 由调用方给：工具清单那一路的菜单项**随菜单卸载**，
   *  只能还给仍在场的「画布工具」钮（同 `ui/dialog.tsx` 的 `DialogReturnFocus`）。 */
  returnFocus?: () => HTMLElement | null;
}

/** LUT 库的浮面（**不含入口钮**）。
 *
 * Why 拆出来：底部「画布工具」清单只借这一层。菜单是 Radix 弹出层，菜单项点完
 * 整份清单就卸载——浮面若长在菜单项里会被一起带走；所以浮面挂在宿主（Dock）的
 * 稳定层，菜单项只负责"发一个打开动作"。 */
export function LutLibraryDialog({
  open,
  onClose,
  client: injected,
  baseUrl,
  returnFocus,
}: LutLibraryDialogProps) {
  const [panelClient] = useState<LutsClient>(
    () => injected ?? createLutsClient({ baseUrl: baseUrl ?? resolveGatewayBaseUrl() }),
  );
  if (!open) return null;

  return (
    <Dialog open onOpenChange={(next) => (next ? undefined : onClose())}>
      <DialogPortal>
        <DialogOverlay />
        {/* U8 ③：关闭后焦点回锚点——受控开合没有 DialogTrigger，Radix 默认
            只认 triggerRef（null 时仍 preventDefault 吞掉回退）⇒ 由调用方指名归还锚。 */}
        <DialogContent
          returnFocus={returnFocus}
          className="h-[min(560px,80vh)] max-w-[640px] gap-0 p-0"
          aria-label={LUT_LIBRARY_TITLE}
        >
          <div className="flex items-center gap-2 border-b border-border px-4 py-2">
            <span className="text-xs font-medium">{LUT_LIBRARY_TITLE}</span>
            {/* 本仓 ui/dialog 没有自带 Close（见 `ui/dialog.tsx` 头注第 1 条）
                ⇒ 自备一颗，位置同浮层右上。 */}
            {/* 裸 <button> 吃 UA 三签名（底/边/光标；字族那一格
                另由 theme.css 的 base 规则接回，`font-sans` 是防御性冗余）；按
                `ui/button.tsx` 的 `buttonVariants` 基类（`border-0`／`cursor-pointer`／`font-sans`）补齐 reset。 */}
            <button
              type="button"
              className="ml-auto border-0 bg-transparent cursor-pointer font-sans text-xs text-muted-foreground hover:text-foreground"
              data-testid="lut-library-close"
              onClick={onClose}
            >
              关闭
            </button>
          </div>
          <LutLibraryPanel client={panelClient} />
        </DialogContent>
      </DialogPortal>
    </Dialog>
  );
}

export function LutLibraryEntry({ client: injected, baseUrl }: LutLibraryEntryProps = {}) {
  const [open, setOpen] = useState(false);
  // U8 ③：关闭弹层后的归还锚（入口钮常驻，不受弹层开合影响）。
  const entryRef = useRef<HTMLButtonElement | null>(null);

  return (
    <>
      <Button
        ref={entryRef}
        type="button"
        variant="secondary"
        size="sm"
        aria-expanded={open}
        aria-label={LUT_ENTRY_LABEL}
        data-testid="lut-library-entry"
        data-action-ui-id="color-adjust.lut-library-entry"
        onClick={() => setOpen((current) => !current)}
      >
        <SlidersHorizontal aria-hidden="true" />
        {LUT_ENTRY_LABEL}
      </Button>
      <LutLibraryDialog
        open={open}
        onClose={() => setOpen(false)}
        client={injected}
        baseUrl={baseUrl}
        returnFocus={() => entryRef.current}
      />
    </>
  );
}
