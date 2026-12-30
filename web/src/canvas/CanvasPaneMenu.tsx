/** 画布右键面板菜单 —— K 族「撤销/重做」两条的宿主。
 *
 * ## 对位到哪几格（坐标法见 `undo/canvasHistory.ts` 模块头）
 *
 * | 行为 | 本仓 |
 * |---|---|
 * | 右键**空白画布**开这张菜单 | `CanvasView` 的 `onPaneContextMenu` 落锚点 |
 * | 「撤销」条目（`disabled: !canUndo`；埋点 `canvas.pane-menu-undo`） | `PaneMenuItem` |
 * | 「重做」条目（`disabled: !canRedo`；埋点 `canvas.pane-menu-redo`） | `PaneMenuItem` |
 * | 快捷键签（非 mac＝`Ctrl Z`／`Ctrl Shift Z`） | `undoConstants.resolveCanvasShortcutLabels` 同值 |
 *
 * ## 没做的几格
 *
 * 本菜单只落「撤销/重做」两条：上传＝H 族（本仓媒体挑选屏已接）、新建节点＝A 族
 * （由底部工具栏接）、粘贴＝剪贴板族（本仓未建）。其余留在各自家族。
 *
 * ## 皮与骨架
 *
 * 骨架照 `NodeContextMenu.tsx`（同仓既有做法）：Radix ContextMenu ＋ 隐藏 Trigger 锚点桥
 * ＋ Escape/点外关闭归 Radix、关闭主动权归父级。条目仍是 `ui/button`（ghost、通栏、
 * 28px 行高）＋ 右侧快捷键签。
 *
 * ## P-409：「重做」到底做什么，要在菜单里说出口
 *
 * 用户现场：无历史时「重做」只是一条灰字，看不出它指**撤销栈前进**（本文件调的是
 * `controller.redo()` → `CanvasHistory.forward()`，不是把生成重跑一遍）。
 * 处理（不改任何行为）：
 * - 判据＋原因由 `canvasMenuState.resolveCanvasPaneMenuState` 产出 `{enabled, reason}`
 *   （接缝判据：本文件**只显示**，不自己判 canUndo/canRedo）；
 * - 可点：`title` 写"重做上一次撤销的操作"（撤销同理）；
 * - 灰态：`title` 写"暂无可重做的操作"，**并在条目里渲染同一句**——`disabled` 的
 *   Button 带 `pointer-events-none`，原生 title 悬停不到，只写 title 等于没写。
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
import {
  CANVAS_REDO_LABEL,
  CANVAS_UNDO_LABEL,
  resolveCanvasShortcutLabels,
} from "../undo/undoConstants";
import type { CanvasMenuActionState, CanvasPaneMenuState } from "./canvasMenuState";

/** 菜单估算宽高（两个条目；夹取用）。 */
const MENU_WIDTH_PX = 200;
const MENU_ESTIMATED_HEIGHT_PX = 72;
/** 灰态说明多出来的行高（P-409：第二行 11px 字 ＋ 间距；估算宁大勿小，避免贴底出界）。 */
const MENU_DISABLED_HINT_ROW_PX = 20;

export interface CanvasPaneMenuProps {
  /** 锚点（屏幕坐标，右键那一下的 clientX/clientY）。 */
  position: { x: number; y: number };
  /** P-409：判据＋原因由 `resolveCanvasPaneMenuState` 算好；本文件**只显示**。 */
  state: CanvasPaneMenuState;
  onUndo: () => void;
  onRedo: () => void;
  onClose: () => void;
}

/** 一条菜单目（`PaneMenuItem` 的骨架：label ＋ 右侧快捷键签）。
 *
 * P-409：`action` 是 `{enabled, reason}` 的唯一形状——可点时 `title` 说"这条做什么"，
 * 灰态时 `title` ＋ 条目内第二行一起说"为什么是灰的"。Why 第二行必须可见：Button 基类
 * 带 `disabled:pointer-events-none`，灰态根本收不到悬停，原生 title 不会弹。
 * ★ 本文件不判断能不能点（`enabled` 来自调用方），只把它映射到 disabled/title/第二行。 */
function PaneMenuItem({
  label,
  shortcut,
  action,
  testId,
  dataActionUiId,
  onClick,
}: {
  label: string;
  shortcut: string[];
  action: CanvasMenuActionState;
  testId: string;
  dataActionUiId: string;
  onClick: () => void;
}): ReactNode {
  const disabled = !action.enabled;
  return (
    <ContextMenuItem
      asChild
      disabled={disabled}
      onSelect={(event) => {
        // 关菜单的时机归父级（同 `NodeContextMenu` 那条 Why）。
        event.preventDefault();
        if (!disabled) onClick();
      }}
    >
      <Button
        type="button"
        variant="ghost"
        // 埋点走 data-action-ui-id；testId 是本仓测试口。
        data-testid={testId}
        data-action-ui-id={dataActionUiId}
        disabled={disabled}
        title={action.reason ?? undefined}
        className="h-auto min-h-7 w-full justify-between rounded-xs px-2.5 py-1"
      >
        <span className="flex min-w-0 flex-col items-start gap-0.5 text-left">
          <span>{label}</span>
          {disabled && action.reason !== null && (
            <span
              data-testid={`${testId}-empty-hint`}
              className="text-[11px] leading-tight font-normal text-muted-foreground"
            >
              {action.reason}
            </span>
          )}
        </span>
        <span className="flex items-center gap-0.5 text-muted-foreground text-[11px]">
          {shortcut.map((token, index) => (
            <span key={token} className="inline-flex items-center">
              {index > 0 && (
                <span aria-hidden="true" className="mr-0.5 text-[10px] leading-none">
                  +
                </span>
              )}
              <span className="leading-none">{token}</span>
            </span>
          ))}
        </span>
      </Button>
    </ContextMenuItem>
  );
}

export function CanvasPaneMenu({
  position,
  state,
  onUndo,
  onRedo,
  onClose,
}: CanvasPaneMenuProps): ReactNode {
  // 隐藏 Trigger：只当"记锚点 + 开箱"的桥（同 NodeContextMenu 的锚点桥）。
  const triggerRef = useRef<HTMLSpanElement | null>(null);

  const handleOpenChange = useCallback(
    (open: boolean): void => {
      if (!open) onClose();
    },
    [onClose],
  );

  const handleUndo = useCallback((): void => {
    if (state.undo.enabled) onUndo();
  }, [state.undo.enabled, onUndo]);

  const handleRedo = useCallback((): void => {
    if (state.redo.enabled) onRedo();
  }, [state.redo.enabled, onRedo]);

  // P-409：灰态多了第二行说明 ⇒ 估算高度跟着涨，否则贴底时菜单会被视口夹掉。
  const disabledHintRows = Number(!state.undo.enabled) + Number(!state.redo.enabled);
  const clamped = clampMenuPosition(position, {
    width: MENU_WIDTH_PX,
    height: MENU_ESTIMATED_HEIGHT_PX + disabledHintRows * MENU_DISABLED_HINT_ROW_PX,
  });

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
      <ContextMenuTrigger
        ref={triggerRef}
        aria-hidden="true"
        className="fixed top-0 left-0 size-0"
      />
      <ContextMenuContent avoidCollisions={false} data-action-ui-id="canvas.pane-context-menu">
        <PaneMenuItem
          label={CANVAS_UNDO_LABEL}
          shortcut={resolveCanvasShortcutLabels("undo")}
          action={state.undo}
          testId="canvas-pane-undo"
          dataActionUiId="canvas.pane-menu-undo"
          onClick={handleUndo}
        />
        <PaneMenuItem
          label={CANVAS_REDO_LABEL}
          shortcut={resolveCanvasShortcutLabels("redo")}
          action={state.redo}
          testId="canvas-pane-redo"
          dataActionUiId="canvas.pane-menu-redo"
          onClick={handleRedo}
        />
      </ContextMenuContent>
    </ContextMenu>
  );
}
