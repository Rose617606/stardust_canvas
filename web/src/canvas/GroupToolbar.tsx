/** 选择工具条 —— "选中 ≥2 节点 ⇒ 浮出的浮条"上的「分组」与「跑这一组」两颗钮
 * （分组按钮埋点 `canvas.group-button`；
 * 可点判据 `canGroup`；整组执行埋点 `canvas.execute-group-button`）
 *
 * ## 两处形态决定
 *
 * 1. **位置**：不贴着选区（那要选区几何，
 *    而 jsdom 里 React Flow 没有真尺寸、这条也没法用离线判据钉住。所以本版挂在
 *    画布容器**顶部居中**：位置是本仓自选；
 * 2. **显隐**：浮条只做「分组」「跑这一组」两颗，其余不在范围内。
 *
 * 判据（分组可点 / 跑谁）**不在这里**：本组件只收 `groupAction`（`{enabled, reason}`）
 * 与 `runDisabledReason`，判据由调用方算好——分组唯一一份判据是 `canGroup`
 *（`groupNodes.ts`，经 `canvasMenuState.resolveGroupActionState` 翻译成显示状态），
 * 跑谁唯一一份判据是 `resolveGroupRunTarget`（同文件）。
 *
 * ## 「跑这一组」（P-291）
 *
 * 「之前有跑这一组 应该是想要直接运行一整个流程，但这个功能没明显显示出来」。
 * 现场是**两步**：框选 → 成组 → 再去组卡头部点「跑这一组」；而工具条那颗钮叫「分组」、
 * 内部函数又叫 `runGroup`（其实只建组）——看名字像"跑"，用户找不到。
 * 落法（问题总表（不入本仓） P-291 条）：
 * **框选后工具条直接给「跑这一组」（▶ 图标＋文字，点了＝建组并立即执行）**；
 * 原「分组」保留给只想建组不跑的场景。
 *
 * 分工：**本组件只做入口（渲染与点击）**；认组/建组/落盘/发请求/提示全在 `CanvasView`。
 * Why 提示不挂在本组件里：建组那一支落盘后 `refreshIfChanged` 会按服务端版重套画布
 * （选中被清空）⇒ 工具条隐藏；提示若跟着工具条一起隐藏，用户就只看到"点了没反应"。
 * 所以运行提示走**画布级状态行**（与保存失败/历史提示同一层），跑这一组这件事不随选区消失。
 *
 * ★ 不覆盖：**不做状态口轮询**——完成态仍以组卡入口（`GroupNode` 的轮询）与画布更新为准；
 * 本入口只回「已开跑／没有可执行的／跑不起来」这一发的结果。要做全程盯表得把
 * `GroupNode` 那台状态机抽成共享件（需动 `GroupNode.tsx`，不在本 lane 允许文件内）。
 *
 * ## P-409：钮名从「分组」改成「建组」
 *
 * 现场：本钮与右键节点菜单那条都叫「分组」，用户分不清两个入口；钮自己的 tooltip
 * 只是复读「分组」，也没说清多选与框选的关系。处理（不改建组行为）：
 * 钮名＝「建组」（与旁边的「跑这一组」形成"建 vs 跑"）、tooltip 说明作用范围与两种
 * 多选手法（Ctrl+点击 / 底部工具栏的框选）。右键那条改叫「把选中的节点建组」。
 *
 * ## 教练卡（体验条 #5）
 *
 * 工具条露头（＝选中 ≥2）时，同域挂一张"分组"教练卡（`GroupCoachMark`），
 * 文案与两处形态决定见那个文件的模块头。它自带"看过就不再出"。
 */

import { useCallback, type ReactNode } from "react";
import { Boxes, Play } from "lucide-react";

import { Button } from "../components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "../components/ui/tooltip";
import { GroupCoachMark } from "./GroupCoachMark";
import type { CanvasMenuActionState } from "./canvasMenuState";

/** P-409：工具条这颗钮的用户可见名（不再与右键菜单同名「分组」）。 */
export const GROUP_TOOLBAR_GROUP_LABEL = "建组";

export interface GroupToolbarProps {
  /** 选中 ≥2 时露出（由调用方判）。 */
  visible: boolean;
  /** P-409：判据＋原因由 `resolveGroupActionState(选中, "toolbar")` 算好；本文件只显示。 */
  groupAction: CanvasMenuActionState;
  onGroup: () => void;
  /** 「跑这一组」不可点的原因；null＝可点（由调用方算，见模块头）。 */
  runDisabledReason: string | null;
  /** 运行请求在飞（按钮转「正在开跑…」并禁用）。 */
  running: boolean;
  onRun: () => void;
}

// 换壳注记：原"自造的框+三点 svg"（`GroupIcon` 转述级不可读，故当时自造）
// 换壳时改用 lucide `Boxes`——多方块成组，语义最贴「把选中节点收进一组」
// （Group/Boxes 两选里 Group 在 lucide 是"人群"图标，不取）。
// 「跑这一组」的 ▶ 用 lucide `Play`（定案落法：▶ 图标＋文字）。

export function GroupToolbar({
  visible,
  groupAction,
  onGroup,
  runDisabledReason,
  running,
  onRun,
}: GroupToolbarProps): ReactNode {
  // 本文件只把 `enabled` 映射到 disabled（判据来自 `resolveGroupActionState`）。
  const disabled = !groupAction.enabled;

  // Why 除了 `disabled` 属性还要自己挡一道：浏览器的 `disabled` 只是**不派发** click，
  // 而测试（与任何 `dispatchEvent` 调用方）能绕过它把 click 直接送进来——那时
  // "不可点"的判据就只剩这一行代码。与 `NodeContextMenu` 同款写法。
  const handleGroup = useCallback((): void => {
    if (disabled) return;
    onGroup();
  }, [disabled, onGroup]);

  const handleRun = useCallback((): void => {
    if (runDisabledReason !== null || running) return;
    onRun();
  }, [onRun, runDisabledReason, running]);

  if (!visible) return null;
  const runTooltip = runDisabledReason ?? "跑这一组";
  return (
    // 浮条容器：画布顶部居中（位置口径见模块头第 1 条）。
    <div className="absolute top-3 left-1/2 z-[55] -translate-x-1/2 select-none">
      {/* 教练卡（体验条 #5）：工具条一露头就挂上——"选中 ≥2"这格由挂载本身表达；
          看一次就不再出（机制见 `GroupCoachMark.tsx` 模块头）。 */}
      <GroupCoachMark />
      <div className="flex items-center justify-center gap-2">
        {/* 工具条钮配 tooltip（Radix 骨架自带 hover 延迟与开合动画）。
            P-409：钮名从「分组」改成「建组」，tooltip 从复读钮名改成**说清关系**——
            它与右键菜单那条不再同名，并写明多选可用 Ctrl+点击或底部工具栏的框选。
            TooltipTrigger asChild 让触发行为长在本 Button 上，不多出一层按钮。 */}
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              // 这个按钮的埋点名就是 `canvas.group-button`（与建节点菜单
              // `canvas.add-node-menu` 同一种命名）——用它自己的名字，别另起。
              data-action-ui-id="canvas.group-button"
              disabled={disabled}
              // Why 除 tooltip 再挂 title：tooltip 只在悬停/聚焦时进 DOM；title 是
              // 这条说明的常驻可读口（测试也按同一契约钉它）。
              // P-409：可点/灰态的说明都来自 `resolveGroupActionState` 的 `reason`。
              title={groupAction.reason ?? undefined}
              onClick={handleGroup}
              // 浮层语义：--popover 底 + 发丝边 + 浮层阴影（对样张 .float-panel 的等价
              // 实现；阴影走 --shadow-pop，token 表里的全站唯一投影级）。
              className="border border-border bg-popover text-foreground shadow-pop hover:border-muted-foreground/40"
            >
              <Boxes aria-hidden="true" />
              <span>{GROUP_TOOLBAR_GROUP_LABEL}</span>
            </Button>
          </TooltipTrigger>
          <TooltipContent>{groupAction.reason ?? GROUP_TOOLBAR_GROUP_LABEL}</TooltipContent>
        </Tooltip>
        {/* 「跑这一组」＝本选区的主操作（P-291）：主 CTA 语法＝墨黑实心白字（MASTER 第 2.6 节），
            与左边的「分组」（ghost 浮层钮）形成"主/次"两级；▶ 图标照定案落法。
            埋点用整组执行钮自己的名字 `canvas.execute-group-button`。 */}
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="default"
              data-action-ui-id="canvas.execute-group-button"
              disabled={runDisabledReason !== null || running}
              aria-busy={running}
              onClick={handleRun}
              className="shadow-pop"
            >
              <Play aria-hidden="true" />
              <span>{running ? "正在开跑…" : "跑这一组"}</span>
            </Button>
          </TooltipTrigger>
          <TooltipContent>{runTooltip}</TooltipContent>
        </Tooltip>
      </div>
      {/* P-409：灰态原因**看得见**——按钮 disabled 后 pointer-events 被关掉，
          tooltip/title 都悬停不到，只写 title 等于没写。 */}
      {disabled && groupAction.reason !== null && (
        <p
          data-testid="canvas-group-disabled-reason"
          className="mt-1 text-center text-[11px] leading-tight text-muted-foreground"
        >
          {groupAction.reason}
        </p>
      )}
    </div>
  );
}
