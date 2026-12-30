/** 顶栏「支持」—— 使用说明 ＋ 更新日志 ＋ 联系方式。
 *
 * ## 本仓落法（依据与取舍，都是**有意**的）
 * ★ 依据＝**Ant 规范**（`research-navigation.zh-CN.md` 的「实用工具」一节点名
 *   「网站帮助／客服信息」，并写「不要将页面内的操作放到实用工具中」）。
 * - **使用说明**＝复用已有的应用内说明书 `help/HelpPanel`（`instanceId="topbar"`——
 *   两份常驻挂载靠后缀消歧，见该件头注与 `HelpPanel.instances.test.tsx`）。不新造文档页。
 * - **更新日志**＝复用 `help/ChangelogPanel`——用户当日令
 *   「**更新日志 做到顶栏，可以弹出日志**」；形态与「使用说明」**同款弹出**（同一条外壳，
 *   见 `help/panelShell.ts`），**不新造独立页**。数据契约、以及「更新日志」与本机
 *   「日志文件」（打开/导出/上传）的区分这条更正，都记在 `help/changelogContent.ts`
 *   头注（唯一出处）。两块弹出位**一次只摊一块**：
 *   日志面板空态那颗「看看使用说明」按下时，先收日志再开说明书——换的是同一块纸的内容。
 * - **联系方式**＝环境变量 `VITE_SUPPORT_CONTACT`（「先空着」）：
 *   - 未配置 ⇒ 菜单项**不可点**（`pointer-events-none`＋`aria-disabled`），文案带
 *     「（未配置）」、原生 `title` 说明设置法——**不做点了没反应的假控件**。
 *   - 配了且形如 `http(s):`/`mailto:` ⇒ 新标签打开；纯文本（群号等）⇒ 小对话框＋复制。
 *     复制的失败不留静默（工程底线 7）：钮文案「复制／已复制／复制失败」三态。
 */

import { useCallback, useState } from "react";
import { LifeBuoy } from "lucide-react";

import { Button } from "../components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";
import { Dialog, DialogContent } from "../components/ui/dialog";
import { Tooltip, TooltipContent, TooltipTrigger } from "../components/ui/tooltip";
import { ChangelogPanel } from "../help/ChangelogPanel";
import { HelpPanel } from "../help/HelpPanel";
import { TOPBAR_ICON_BUTTON_CLASS } from "./topbarStyles";
import { useSupportPanelRequests, type SupportPanelId } from "./supportPanelChannel";

/** 链接形联系方式直接开新标签；其余（纯文本）走对话框。 */
const CONTACT_LINK_RE = /^(https?:\/\/|mailto:)/i;

/** Why 在组件体内读、不放模块顶：`vi.stubEnv` 的用例要按**渲染时点**取值。 */
function readContact(): string | undefined {
  const raw = import.meta.env.VITE_SUPPORT_CONTACT;
  return typeof raw === "string" && raw.trim() !== "" ? raw.trim() : undefined;
}

/** 剪贴板结果三态（失败不许静默——非安全上下文里 `navigator.clipboard` 会被拒）。 */
type CopyState = "idle" | "ok" | "fail";

export function TopbarSupportMenu() {
  const [open, setOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [changelogOpen, setChangelogOpen] = useState(false);
  const [contactOpen, setContactOpen] = useState(false);
  const [copyState, setCopyState] = useState<CopyState>("idle");

  const contact = readContact();
  const isLink = contact !== undefined && CONTACT_LINK_RE.test(contact);

  /**
   * 一次只摊一块 —— 两块弹出位几何**逐像素重合**（同一个 `panelShell` 贴底位：同 x/y/w/h），
   * 两块同开时 DOM 里靠后的那块压在上面 ⇒ 用户点「使用说明」看着**像没反应**
   * （复核 F1 时实际验证：`elementFromPoint` 命中的是更新日志面板）。
   *
   * Why 收成一条函数而不是两处各写各的：不变量（"同时只有一块"）写在**一个地方**，
   * ~~三个入口（两个菜单项 ＋ 日志空态那颗「看看使用说明」）都走它~~——各写各的正是
   * F1 的来路（`setHelpOpen(true)` 当初就漏了另一手）。
   *
   * ★ （#35 划掉续写，原字见上）：入口**由三个变四个**——
   * 第四个＝**面板之外的 window 通道**（今天只有一个消费者：全局搜索里「更新日志」
   * 那条静态结果；用户在搜索里选中它 ⇒ 派 `stardust:open-support-panel` ⇒ 这里开面板）。
   * 它**也必须走同一条函数**，否则 F1 那类事故会从新入口照旧再来一次。
   * 通道与它的选型理由见 `supportPanelChannel.ts`；下面那条 `useCallback` 就是给它
   * 当监听口用的（身份稳定＝监听不反复重挂）。
   */
  const openSupportPanel = useCallback((panel: SupportPanelId): void => {
    setHelpOpen(panel === "help");
    setChangelogOpen(panel === "changelog");
  }, []);

  // 面板之外的入口（今天是全局搜索那条「更新日志」）走同一条口——见 `supportPanelChannel.ts`。
  useSupportPanelRequests(openSupportPanel);

  const copyContact = async () => {
    if (contact === undefined) return;
    try {
      await navigator.clipboard.writeText(contact);
      setCopyState("ok");
    } catch {
      setCopyState("fail");
    }
    window.setTimeout(() => setCopyState("idle"), 2000);
  };

  return (
    <>
      <DropdownMenu open={open} onOpenChange={setOpen}>
        <Tooltip>
          <TooltipTrigger asChild>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="支持"
                data-action-ui-id="topbar.support-trigger"
                className={TOPBAR_ICON_BUTTON_CLASS}
              >
                <LifeBuoy aria-hidden="true" />
              </Button>
            </DropdownMenuTrigger>
          </TooltipTrigger>
          <TooltipContent>支持</TooltipContent>
        </Tooltip>
        <DropdownMenuContent align="end">
          <DropdownMenuItem asChild>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start"
              data-action-ui-id="topbar.support-help"
              onClick={() => openSupportPanel("help")}
            >
              使用说明
            </Button>
          </DropdownMenuItem>
          <DropdownMenuItem asChild>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start"
              data-action-ui-id="topbar.support-changelog"
              onClick={() => openSupportPanel("changelog")}
            >
              更新日志
            </Button>
          </DropdownMenuItem>
          {contact === undefined ? (
            <DropdownMenuItem
              aria-disabled="true"
              data-action-ui-id="topbar.support-contact"
              title="未配置：设置环境变量 VITE_SUPPORT_CONTACT 后可用"
              className="pointer-events-none text-muted-foreground select-none"
            >
              联系方式（未配置）
            </DropdownMenuItem>
          ) : (
            <DropdownMenuItem asChild>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="w-full justify-start"
                data-action-ui-id="topbar.support-contact"
                onClick={() => {
                  if (isLink) {
                    window.open(contact, "_blank", "noopener,noreferrer");
                  } else {
                    setContactOpen(true);
                  }
                }}
              >
                联系方式
              </Button>
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <HelpPanel open={helpOpen} onOpenChange={setHelpOpen} instanceId="topbar" />
      {/* 空态那颗「看看使用说明」＝真换页：走同一条互斥口（收日志、开说明书）。 */}
      <ChangelogPanel
        open={changelogOpen}
        onOpenChange={setChangelogOpen}
        onOpenHelp={() => openSupportPanel("help")}
      />
      {contact !== undefined && !isLink && (
        <Dialog open={contactOpen} onOpenChange={setContactOpen}>
          <DialogContent aria-label="联系方式" className="max-w-sm">
            <div className="flex flex-col gap-1">
              <h2 className="text-[13px] font-semibold text-foreground">联系方式</h2>
              {/* break-all：群号/长链接这类值没有空格，不折行会撑破对话框。 */}
              <p className="m-0 break-all font-mono text-xs text-foreground">{contact}</p>
            </div>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void copyContact()}
              >
                {copyState === "ok" ? "已复制" : copyState === "fail" ? "复制失败" : "复制"}
              </Button>
              <Button type="button" variant="ghost" size="sm" onClick={() => setContactOpen(false)}>
                关闭
              </Button>
            </div>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}
