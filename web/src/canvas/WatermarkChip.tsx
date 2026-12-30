/** 水印 chip（A11 · R 族第 5 条口的界面面）—— 一颗钮 ＋ 一层小面板。
 *
 * ## ★ 位置变更（「水印设置移动到画布工具里面」）
 *
 * 画布右下角**不再常驻**本文件；入口改为底部「画布工具」清单里的「水印设置」一项
 * （`canvas/CanvasToolDock.tsx`）。⇒ 本文件拆成两半：
 * - `WatermarkDialog`（浮面那一半，可独立挂载）——工具清单用这一半，状态放在 Dock 的
 *   稳定层，菜单收起不会把面板一起卸载；面板里的 `enabled`／开关／状态行行为照旧搬过去；
 * - `WatermarkChip`（钮＋浮面的一体件）——对外 API 不变，保留其自有测试，供将来仍要
 *   "常驻 chip"形态的宿主复用；画布当前**不挂**它。
 *
 * ★ 入口的埋点与无障碍名**保持不变**（`canvas.watermark-settings`／「水印设置」）
 * ——行为契约那一层不许顺手改（#67①）。
 *
 * ## 本仓把两处合成**一处**（记录）
 *
 * 本仓的入口＝画布工具清单里的「水印设置」一项，点开一层小面板
 * （`canvas/CanvasToolDock.tsx`）；面板里就是开关那一节的**同一件**（名、说明、
 * 状态行、埋点全不变）。本仓**没有设置页**（`App.tsx` 模块头自述"设置页/技能/
 * 云网关页面全部划掉"）⇒ 入口与写口合成一处。
 *
 * ## 那条**不做**的可见性规则（有意，不是漏）
 *
 * 本仓**不做「关了就隐藏 chip」这条规则**：设置页是**另一个常驻入口**，本仓没有
 * 那个入口 ⇒ 照做会把开关**锁死在"关"**（钮没了、再也开不回来）。已把它写成用例
 * （`WatermarkChip.test.tsx` 最后一组）——是记录，不是遗忘。
 *
 * ## 那份「用户上次的选择」（逐条记录在 `watermarkConstants.ts` 件头）
 *
 * 本仓用 `localStorage` 当那份「用户上次的选择」，并在浮面首次挂载时推一次——
 * **只在存过值时推**（没存过就不碰网关，保持它自己的默认 `true`）。
 * 浮面在 Dock 里常挂 ⇒ 画布首屏必推一次。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Settings2 } from "lucide-react";

import { Button } from "../components/ui/button";
import { Dialog, DialogContent, DialogOverlay, DialogPortal } from "../components/ui/dialog";
import {
  WATERMARK_CHIP_LABEL,
  WATERMARK_ENABLED_STORAGE_KEY,
  WATERMARK_PANEL_TITLE,
  WATERMARK_REMOVE_DESC,
  WATERMARK_REMOVE_LABEL,
  WATERMARK_SAVE_FAILED,
  WATERMARK_STATUS_CURRENT_PREFIX,
  WATERMARK_STATUS_OFF,
  WATERMARK_STATUS_ON,
} from "./watermarkConstants";
import { createWatermarkClient, type WatermarkClient } from "./watermarkApi";
import { resolveGatewayBaseUrl } from "./constants";

/** 读那份落盘值。**坏值当没存过**——`localStorage` 里什么都可能是（别的版本、手改过、
 *  或是别的站点留下的同名键），解析不了就不拿它去盖网关的状态。
 *
 *  Why 用 try/catch：隐私模式/被禁 cookie 时读 `localStorage` 会**抛**（同源策略以外
 *  的失败模式），那时整个 chip 不该跟着炸。 */
export function readStoredWatermarkEnabled(): boolean | null {
  try {
    const raw = window.localStorage.getItem(WATERMARK_ENABLED_STORAGE_KEY);
    if (raw === "true") return true;
    if (raw === "false") return false;
    return null;
  } catch {
    return null;
  }
}

function writeStoredWatermarkEnabled(enabled: boolean): void {
  try {
    window.localStorage.setItem(WATERMARK_ENABLED_STORAGE_KEY, enabled ? "true" : "false");
  } catch {
    // 写不进只是"下次打开显示旧值"——不值得把这一次成功的写入报成失败（底线 7 要的不是
    // 到处抛，是"别静默地把失败说成成功"；这一发**本来就不是**主请求）。
  }
}

export interface WatermarkChipProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  client?: WatermarkClient;
  /** 网关基址；缺省 `resolveGatewayBaseUrl()`。 */
  baseUrl?: string;
}

export interface WatermarkDialogProps {
  /** 受控开合。关着时整件不画（连 Dialog 根都不挂）。 */
  open: boolean;
  /** 关闭（关闭钮／Esc／遮罩都归到这一口）。 */
  onClose: () => void;
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  client?: WatermarkClient;
  /** 网关基址；缺省 `resolveGatewayBaseUrl()`。 */
  baseUrl?: string;
  /** 关闭后的焦点归还锚。★ 由调用方给：工具清单那一路的菜单项**随菜单卸载**，
   *  只能还给仍在场的「画布工具」钮（同 `ui/dialog.tsx` 的 `DialogReturnFocus`）。 */
  returnFocus?: () => HTMLElement | null;
}

/** 水印设置浮面（**不含入口钮**）。
 *
 * Why 拆出来：底部「画布工具」清单只借这一层。菜单是 Radix 弹出层，菜单项点完
 * 整份清单就卸载——浮面若长在菜单项里会被一起带走；所以浮面挂在宿主（Dock）的
 * 稳定层，菜单项只负责"发一个打开动作"。
 *
 * ★ 状态与副作用跟着浮面走（不只画皮）：`enabled`／写失败／busy，以及
 * 「挂载时把 localStorage 那份推一次」——Dock 常挂 ⇒ 与 chip 组件在画布首屏推一次同义。 */
export function WatermarkDialog({
  open,
  onClose,
  client: injected,
  baseUrl,
  returnFocus,
}: WatermarkDialogProps) {
  const [chipClient] = useState<WatermarkClient>(
    () => injected ?? createWatermarkClient({ baseUrl: baseUrl ?? resolveGatewayBaseUrl() }),
  );
  /** `enabled` ＝网关那颗开关（`true` ＝打水印，后端默认）。 */
  const [enabled, setEnabled] = useState<boolean>(() => readStoredWatermarkEnabled() ?? true);
  /** 这次面板里要有话说吗（写失败的原句）。 */
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const push = useCallback(
    async (next: boolean): Promise<void> => {
      setBusy(true);
      try {
        const result = await chipClient.setWatermarkEnabled(next);
        // 以后端回的归一化值为准（它就是网关现在的状态）。
        setEnabled(result.enabled);
        writeStoredWatermarkEnabled(result.enabled);
        setFailure(null);
      } catch (error) {
        setFailure(error instanceof Error ? error.message : String(error));
      } finally {
        setBusy(false);
      }
    },
    [chipClient],
  );

  // 挂载时把落盘值推一次——**只在存过值时**。
  useEffect(() => {
    const stored = readStoredWatermarkEnabled();
    if (stored === null) return;
    void push(stored);
  }, [push]);

  // `checked = !(watermarkEnabled ?? true)`——这一颗是「去除水印」，
  // 选中 ＝ 水印被关掉。
  const removeChecked = !enabled;

  if (!open) return null;

  return (
    <Dialog open onOpenChange={(next) => (next ? undefined : onClose())}>
      <DialogPortal>
        <DialogOverlay />
        <DialogContent
          returnFocus={returnFocus}
          className="max-w-[440px] gap-0 p-0"
          aria-label={WATERMARK_PANEL_TITLE}
        >
          <div className="flex items-center gap-2 border-b border-border px-4 py-2">
            <span className="text-xs font-medium">{WATERMARK_PANEL_TITLE}</span>
            {/* 裸 <button> 吃 UA **三签名**——底 `#f0f0f0`／边 `2px outset`／
                光标 `default`（本仓跳过 preflight）。第四格「字族」早先**已**由 `theme.css` 的 base 规则
                `button{font-family:inherit}` 接回（该 base 规则已落库）⇒ 本处 `font-sans` 是**防御性
                冗余**（家法基类 `ui/button.tsx` 的 `Button` 基类本来就有它；那条 base 规则若被去掉，这一格仍不许漏）。
                按该家法补齐 reset。 */}
            <button
              type="button"
              className="ml-auto border-0 bg-transparent cursor-pointer font-sans text-xs text-muted-foreground hover:text-foreground"
              data-testid="watermark-close"
              onClick={onClose}
            >
              关闭
            </button>
          </div>
          <div
            className="flex flex-col gap-2 px-4 py-3"
            data-testid="watermark-panel"
            data-action-ui-id="settings.remove-watermark"
          >
            {/* 开关行：名＋说明一列、开关＋状态行一列。 */}
            <div className="flex flex-col gap-1">
              <span className="text-xs font-medium">{WATERMARK_REMOVE_LABEL}</span>
              <span className="text-xs leading-[1.5] text-muted-foreground">
                {WATERMARK_REMOVE_DESC}
              </span>
            </div>
            <div className="flex flex-col items-end gap-1">
              {/* ★ 素坯：shadcn 注册表里**有** `switch` 件（本仓 MCP 实搜命中），
                  Mantine 不引；但 `web/src/components/ui/**` 不在本仓可动清单内 ⇒ 不新增
                  ui 件，改用行内控件（同例＝`assetCenter/EntityLibraryPanel.tsx`
                  的行内 `role="checkbox"`）。语义属性：role=switch ＋
                  `data-action-ui-id="settings.remove-watermark-toggle"`。 */}
              <button
                type="button"
                role="switch"
                aria-checked={removeChecked}
                data-testid="settings.remove-watermark-toggle"
                data-action-ui-id="settings.remove-watermark-toggle"
                disabled={busy}
                className={
                  "relative h-5 w-9 flex-none rounded-full border border-border transition-colors " +
                  (removeChecked ? "bg-foreground" : "bg-muted") +
                  (busy ? " opacity-60" : "")
                }
                onClick={() => void push(removeChecked)}
              >
                <span
                  aria-hidden="true"
                  className={
                    "absolute top-[1px] size-4 rounded-full bg-background transition-[left] " +
                    (removeChecked ? "left-[18px]" : "left-[1px]")
                  }
                />
              </button>
              {/* 状态行：`aria-live="polite"` ＋「当前：{{status}}」。 */}
              <span
                className="text-xs whitespace-nowrap text-muted-foreground"
                aria-live="polite"
                data-testid="watermark-status"
              >
                {WATERMARK_STATUS_CURRENT_PREFIX}
                {removeChecked ? WATERMARK_STATUS_OFF : WATERMARK_STATUS_ON}
              </span>
            </div>
            {failure !== null && (
              <div className="text-xs" role="alert" data-testid="watermark-failure">
                <span className="font-medium text-destructive">{WATERMARK_SAVE_FAILED}</span>
                <span className="ml-1 break-all text-muted-foreground">{failure}</span>
              </div>
            )}
          </div>
        </DialogContent>
      </DialogPortal>
    </Dialog>
  );
}

export function WatermarkChip({ client: injected, baseUrl }: WatermarkChipProps = {}) {
  const [open, setOpen] = useState(false);
  // U8 ③：关闭弹层后的归还锚（入口钮常驻，不受弹层开合影响）。
  const chipRef = useRef<HTMLButtonElement | null>(null);

  return (
    <>
      <Button
        ref={chipRef}
        type="button"
        variant="secondary"
        size="sm"
        title={WATERMARK_CHIP_LABEL}
        aria-label={WATERMARK_CHIP_LABEL}
        aria-expanded={open}
        data-testid="canvas-watermark-settings"
        data-action-ui-id="canvas.watermark-settings"
        onClick={() => setOpen((current) => !current)}
      >
        {/* 那颗图标：`Settings2` size 14 strokeWidth 1.5。 */}
        <Settings2 size={14} strokeWidth={1.5} aria-hidden="true" />
        {WATERMARK_CHIP_LABEL}
      </Button>
      <WatermarkDialog
        open={open}
        onClose={() => setOpen(false)}
        client={injected}
        baseUrl={baseUrl}
        returnFocus={() => chipRef.current}
      />
    </>
  );
}
