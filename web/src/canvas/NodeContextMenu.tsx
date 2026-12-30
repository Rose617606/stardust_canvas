/** 节点右键菜单 —— "右键节点 → 上下文菜单「分组」"那一条
 * （testId `canvas-group-from-menu`）。
 *
 * ## 与建节点菜单（`AddNodeMenu`）的关系
 *
 * 两张菜单长得像、但**不是同一张**：建组入口**不在建节点菜单里**（那是双击空白
 * 出来的），所以本仓也没有把它塞进 `AddNodeMenu`（早先考虑过的"自选方案"
 * 没有采用——那要给它加 selection 入参）。这里是一张独立的、只有一个条目的
 * 小菜单，与 `AddNodeMenu` 共用一样东西：视口夹取（`menuPosition.ts`）。
 *
 * ## 本版没做的几格
 *
 * - 右键菜单里还有别的条目（复制 / 删除 / 建组带名字…）：**本仓只做「分组」**；
 * - "右键的那个节点若不在选中集里"的处置**没有成文判据**：
 *   本版取"在选中集里就对整个选中集动手，不在就只对这一个节点动手"，
 *   判据仍是唯一的 `canGroup`（由调用方算好传 `disabled`）。
 *
 * ── shadcn 质感─────────────────────────────────────────────────
 *
 * 手搓浮层换成 ui/context-menu（Radix 骨架）：焦点环游（↑↓/Home/End）、
 * Escape / 点外关闭、开合动画（tw-animate-css 的 data-state 动画）都归
 * Radix，皮对浮层契约（--popover 底 + 发丝边 + 12px 浮层档圆角 + --shadow-pop）。
 * 父级契约一行未动：`position` / `disabled` / `onGroup` / `onClose` 照旧，
 * 视口夹取照旧，锚点（`data-action-ui-id` / `data-testid`）照旧在 DOM 上。
 *
 * 换成 ui/context-menu 后的两处机制差异：
 * 1. **锚点桥**：Radix 的 ContextMenu 锚点是它自己 Trigger 收到的 contextmenu
 *    事件的点位，没有"受控开在某坐标"的公开口。父级契约是"挂载即开在
 *    position"——所以挂载后在隐藏 Trigger 上**补派一发 contextmenu**（坐标取
 *    夹取后的点位），让 Radix 走自己的原生右键流程记锚点并开箱。事件必须
 *    `bubbles: true`（React 的委托监听在根容器上收）。
 * 2. **关闭的主动权**：Escape / 点外 / 选中条目，Radix 都只会调
 *    `onOpenChange(false)`——统一桥到 `onClose()`，由父级卸载（与手搓浮层同一条
 *    路径）。条目 onSelect 里 `preventDefault` 是为了不让 Radix 顺手自关——
 *    关菜单的时机留在父级（`handleGroupFromMenu`）手里，职责同先前。
 *
 * 条目形制：仍是一个 ui/button（ghost、通栏、28px 行高），`asChild` 挂进
 * ContextMenuItem——条目的 role/tabIndex/键盘行为由 Radix 给，UA reset 与
 * token 皮由 Button 给；`disabled` 两边都传：Radix 侧管键盘跳过与选中拦截，
 * Button 侧把 `disabled` 属性真的落到 `<button>` 上（CanvasView 集成测断言
 * 的就是这个属性）。
 *
 * ## P-409：不再和工具条同名，且说清"作用于谁"
 *
 * 现场：工具条与这张菜单都叫「分组」，可这张菜单实际作用于**当前选中的节点集**
 * （右键的节点在选中集里 ⇒ 对整个选中集动手；不在 ⇒ 只对它自己，而单个节点
 * `canGroup` 必假）——所以它从来不是"只分组右键的这一颗"。同名＋灰态无说明，
 * 用户分不清两个入口。处理（不改任何建组行为）：
 * - 条目名改成「把选中的节点建组」，与工具条「建组」区分开；
 * - 判据＋原因由 `canvasMenuState.resolveNodeGroupMenuState` 算好传 `action`
 *   （`{enabled, reason}`），本文件**只显示**；不可点时把 `reason` 渲染成条目里的
 *   第二行并挂 `title`（`disabled` 的 Button 带 `pointer-events-none`，原生 title 悬停不到）。
 */

import { useCallback, useEffect, useRef, type ReactNode } from "react";
import { clampMenuPosition } from "./menuPosition";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuTrigger,
} from "../components/ui/context-menu";
import { Button } from "../components/ui/button";
import type { CanvasMenuActionState } from "./canvasMenuState";

/** 菜单估算宽高（一个条目的量级；夹取用）。 */
const MENU_WIDTH_PX = 180;
const MENU_ESTIMATED_HEIGHT_PX = 48;
/** 灰态说明那几行（P-409）：估算宁大勿小，避免贴底出界。 */
const MENU_DISABLED_HINT_HEIGHT_PX = 52;

/** P-409 的用户可见名（测试按同一契约钉）。原因的文案在 `canvasMenuState.ts`。 */
export const GROUP_MENU_ACTION_LABEL = "把选中的节点收进一组";

export interface NodeContextMenuProps {
  /** 锚点（屏幕坐标，右键那一下的 clientX/clientY）。 */
  position: { x: number; y: number };
  /** P-409：判据＋原因由 `resolveNodeGroupMenuState` 算好；本文件**只显示**。 */
  action: CanvasMenuActionState;
  onGroup: () => void;
  onClose: () => void;
}

export function NodeContextMenu({
  position,
  action,
  onGroup,
  onClose,
}: NodeContextMenuProps): ReactNode {
  // 隐藏 Trigger：只当"记锚点 + 开箱"的桥（见模块头「锚点桥」），不占布局、
  // 不可达（0×0 + aria-hidden）——可交互面只有浮层里的条目。
  const triggerRef = useRef<HTMLSpanElement | null>(null);
  // 本文件只把 `enabled` 映射到 disabled（判据来自 `resolveNodeGroupMenuState`）。
  const disabled = !action.enabled;

  const handleGroup = useCallback((): void => {
    if (disabled) return;
    onGroup();
  }, [disabled, onGroup]);

  // Radix 的任何关闭意愿（Escape / 点外 / 选中）都汇到这里，由父级卸载。
  const handleOpenChange = useCallback(
    (open: boolean): void => {
      if (!open) onClose();
    },
    [onClose],
  );

  // P-409：灰态的第二行说明会把菜单撑高；宽度也放宽到能容下那句人话。
  const clamped = clampMenuPosition(position, {
    width: disabled ? 260 : MENU_WIDTH_PX,
    height: MENU_ESTIMATED_HEIGHT_PX + (disabled ? MENU_DISABLED_HINT_HEIGHT_PX : 0),
  });

  // 锚点桥（机制见模块头第 1 条）：夹取后的点位喂给 Radix 自己的右键流程。
  useEffect(() => {
    triggerRef.current?.dispatchEvent(
      new MouseEvent("contextmenu", {
        bubbles: true,
        cancelable: true,
        clientX: clamped.x,
        clientY: clamped.y,
      }),
    );
  }, [clamped.x, clamped.y]);

  return (
    <ContextMenu modal={false} onOpenChange={handleOpenChange}>
      {/* modal 关掉是行为契约：旧皮关菜单的那一下 pointerdown 还会落到画布上
          （比如顺手选中别的节点）；modal（默认开）会用 pointer-events 拦掉它。 */}
      <ContextMenuTrigger
        ref={triggerRef}
        aria-hidden="true"
        className="fixed top-0 left-0 size-0"
      />
      <ContextMenuContent
        avoidCollisions={false}
        data-action-ui-id="canvas.node-context-menu"
        className={disabled ? "w-[260px]" : undefined}
      >
        <ContextMenuItem
          asChild
          disabled={disabled}
          onSelect={(event) => {
            // 不让 Radix 顺手自关（见模块头第 2 条）：关的时机归父级。
            event.preventDefault();
            handleGroup();
          }}
        >
          <Button
            type="button"
            variant="ghost"
            // 这一条给的是 testId（`canvas-group-from-menu`）——
            // 名字仍用，不改写成 `canvas.menu-group` 那种本仓自造样式。
            data-testid="canvas-group-from-menu"
            disabled={disabled}
            // P-409：灰态时 title 与第二行是同一句原因（灰态收不到悬停，见模块头）。
            title={action.reason ?? undefined}
            // 菜单条目形制：通栏左对齐 + 28px 行高 + 2px 内圆角（外 12px 容器不顶角）。
            className="h-auto min-h-7 w-full justify-start rounded-xs px-2.5 py-1"
          >
            <span className="flex min-w-0 flex-col items-start gap-0.5 text-left">
              <span>{GROUP_MENU_ACTION_LABEL}</span>
              {disabled && action.reason !== null && (
                <span
                  data-testid="canvas-group-from-menu-hint"
                  className="whitespace-normal text-[11px] leading-tight font-normal text-muted-foreground"
                >
                  {action.reason}
                </span>
              )}
            </span>
          </Button>
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  );
}
