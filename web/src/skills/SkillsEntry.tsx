/** 技能入口（P-308）—— agent 对话框里的「技能」钮 ＋ 弹层（**只补入口这一跳**）。
 *
 * ## 为什么有这件（口径与出处）
 *
 * 定位：页面放在 agent 对话框；最终机制是**文件式加载告知**
 * ——不做 MCP 工具、不做 per-agent 注册，agent 按 system prompt 里写明的三处目录
 * 自己发现/加载技能（`opencode/assistant.json` 给随包脑；MCP `server/discover` 的
 * `instructions` 给任意其他 agent）。本组件只负责**人从这里进得去**：
 * 一颗钮 ＋ 一个弹层，内容直接复用既有 `SkillsPanel`（一行未重画）。
 *
 * ## 版式（Ant Design 定版式）
 *
 * 依据＝`antd demo Modal basic`＋`antd doc Modal`：Modal 默认 **title ＋ 内容 ＋ 底栏**；
 * 不需要默认底栏时官方给的是 `footer={null}`；右上关闭钮 `closable` 默认 true。
 * 本组件逐条落：
 *
 * | 面 | Ant Design 的口径 | 本组件 |
 * |---|---|---|
 * | 头 | `title` 在头左、关闭钮在头右 | 头＝发丝线下方一句标题＋一句口径，关闭钮右上 |
 * | 身 | 内容区可滚 | `max-h-[70vh]`，面板自己 `overflow-y-auto` |
 * | 底栏 | `footer={null}`＝不要默认按钮 | **不要底栏**（增删启停都在行内，弹层不设提交） |
 * | 宽 | `width` 默认 520；内容密集可放大 | `sm:max-w-[800px]`（<sm 仍吃公共 `max-w-[calc(100%-2rem)]`，不溢出） |
 *
 * ## 零件（shadcn 显式来源）
 *
 * `components/ui/dialog.tsx` 是**本仓拷贝的 shadcn new-york 官方源码**（头注逐条记录了
 * 与官方的 6 处差别）；它只导出 `Dialog / DialogPortal / DialogOverlay / DialogContent`
 * 四件（官方 Header/Title/Description/Close 整块裁掉）。因此本组件**不手搓弹层**，
 * 缺的三枚（Title/Description/Close）从同一个 `radix-ui` 原语直接取——与
 * `dialog.tsx` 内 `DialogPrimitive` 是同一个包、同一套行为。
 *
 * ## 挂载点（本组件不改 chat）
 *
 * 本组件不改 `web/src/chat/`；挂载点由聊天窗接入（P-320），挂载只差一行。
 *
 * ```tsx
 * // AgentChatSidebar.tsx 输入区（Paperclip 那一排）：
 * const [skillsClient] = useState(() =>
 *   createSkillsClient({ baseUrl: resolveGatewayBaseUrl() }),
 * );
 * <SkillsEntry client={skillsClient} />
 * ```
 *
 * 客户端必须在调用方**建一次**（与 `SkillsPage` 同源：`resolveGatewayBaseUrl()`）——
 * 每次渲染新建一个会让面板的 `useEffect` 依赖 `client` 反复重拉清单。
 *
 * ## 版式取舍
 *
 * 色全走既有 token（弹层 `--popover` 纸白、发丝线 `--border`、墨字
 * `--foreground`、弱字 `--muted-foreground`；**本组件不新增任何色值**）。字＝Geist Sans，
 * 标题 14px/500、口径 11px、面板内部复用 12/11px。版式＝「一张工具抽屉」：头发丝线
 * 分两段（头／列表），消息体不上卡片、不叠第二层边框；弹层自身用公共 `shadow-pop`。
 * 砍掉三样——① 不做 Ant 默认 OK/Cancel 底栏（没有提交语义）；
 * ② 不在入口钮上加技能计数徽标（面板顶上已有统计，重复＝噪音）；③ 不写「技能 · 管理」
 * 这类「·」元信息串，口径句用一整句白话。留下的唯一记忆点＝行列表的发丝线节奏，其余安静。
 *
 * ## 可达
 *
 * 弹层有名字（`DialogPrimitive.Title`）与描述（`Description`），Esc／点遮罩可关，
 * 关闭后焦点回到入口钮（`returnFocus`——`dialog.tsx` 头注解释过 Radix 无 trigger 时
 * 会把焦点丢给 body）。
 */

import { useRef, useState } from "react";
import { Sparkles, X } from "lucide-react";
import { Dialog as DialogPrimitive } from "radix-ui";

import { Button } from "../components/ui/button";
import { Dialog, DialogContent } from "../components/ui/dialog";
import type { SkillsClient } from "./skillsApi";
import {
  SKILLS_ENTRY_CLOSE_LABEL,
  SKILLS_ENTRY_DIALOG_DESCRIPTION,
  SKILLS_ENTRY_DIALOG_TITLE,
  SKILLS_ENTRY_LABEL,
} from "./skillsConstants";
import { SkillsPanel } from "./SkillsPanel";

export interface SkillsEntryProps {
  /** 技能客户端（调用方建一次；测试可注入替身）。 */
  readonly client: SkillsClient;
  /** 受控开合；不传＝组件自管（聊天窗通常自管就够）。 */
  readonly open?: boolean;
  readonly onOpenChange?: (open: boolean) => void;
  /** 入口钮文案；缺省「技能」（与弹层标题同词）。 */
  readonly label?: string;
}

export function SkillsEntry({
  client,
  open,
  onOpenChange,
  label = SKILLS_ENTRY_LABEL,
}: SkillsEntryProps) {
  const triggerRef = useRef<HTMLButtonElement>(null);
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false);
  const isControlled = open !== undefined;
  const isOpen = isControlled ? open : uncontrolledOpen;

  const setOpen = (next: boolean): void => {
    if (!isControlled) setUncontrolledOpen(next);
    onOpenChange?.(next);
  };

  return (
    <>
      <Button
        ref={triggerRef}
        type="button"
        variant="secondary"
        size="sm"
        data-testid="skills-entry"
        onClick={() => setOpen(true)}
      >
        <Sparkles strokeWidth={1.5} aria-hidden="true" />
        {label}
      </Button>
      <Dialog open={isOpen} onOpenChange={setOpen}>
        <DialogContent
          data-testid="skills-entry-dialog"
          returnFocus={() => triggerRef.current}
          // `motion-reduce`：弹层开合是"回答人的动作"，仍给减少动效的用户留一条零动画的路
          //（公共 dialog.tsx 的 animate-in/out 不改，只在调用侧压掉）。
          className="gap-0 p-0 motion-reduce:animate-none motion-reduce:duration-0 sm:max-w-[800px]"
        >
          <header className="flex items-start justify-between gap-4 border-b border-border px-4 py-3">
            <div className="flex min-w-0 flex-col gap-0.5">
              <DialogPrimitive.Title className="text-sm font-medium">
                {SKILLS_ENTRY_DIALOG_TITLE}
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="text-[11px] text-muted-foreground">
                {SKILLS_ENTRY_DIALOG_DESCRIPTION}
              </DialogPrimitive.Description>
            </div>
            <DialogPrimitive.Close asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label={SKILLS_ENTRY_CLOSE_LABEL}
                data-testid="skills-entry-close"
              >
                <X aria-hidden="true" />
              </Button>
            </DialogPrimitive.Close>
          </header>
          {/* 面板自带 p-4 / overflow-y-auto；这里只给它一个高度上限，不再套第二层卡片。 */}
          <div className="flex max-h-[70vh] min-h-0 flex-col">
            <SkillsPanel client={client} hideTitle />
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
