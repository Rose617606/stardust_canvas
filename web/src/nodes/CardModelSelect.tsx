/** 卡上「选模型」——一行可见的选择框。
 *
 * 「把 chip 换成真正的选择框（一行可见的 select：左边当前模型名＋右边展开
 * 箭头；展开后是列表，每项带一句能力说明：文生图 / 图片编辑 / 支持参考图）。
 * 列表数据仍来自真实工作流表；空/失败照实说。选中后立即刷新下方参数与生成区。」
 *
 * ## 形态
 *
 * - 触发器＝一整行按钮（左：当前模型名／未选模型；右：展开箭头），**始终可见**；
 * - 展开＝同一块内的列表（不 portal、不裁切），每项两行：名称 ＋ 能力说明；
 * - 当前选择不在本次可选列表（旧数据/手改/工作流换状态）⇒ 列表里以禁用项如实显示。
 *
 * ## 数据与判据
 *
 * 判据（这张卡此刻能列谁）仍只住 `canvas/standaloneWorkflows.ts`（`resolveCardModelOptions`）；
 * 能力说明是**展示层**的一份小表（`CARD_MODEL_CAPABILITY_NOTES`），由测试对照（逐条核对）
 * 「表内每条都有说明」——不是第二份工作流清单。
 *
 * ## 参考图能力
 *
 * 按模型能力显示一行：有槽的模型写「支持参考图（在下方『生成』区选择）」；
 * 吃本卡源图的写「原图：本卡素材」；不吃的写「该模型不支持参考图」——不许画假槽。
 */

import { useCallback, useState } from "react";
import { ChevronDown } from "lucide-react";
import { Button } from "../components/ui/button";
import type { WorkflowOption } from "../canvas/generationTaskApi";
import { WORKFLOWS_PAGE_LABEL } from "../shell/shellConstants";
import {
  CARD_MODEL_CAPABILITY_NOTES,
  resolveCardModelDisplayName,
  resolveCardModelOptions,
  resolveCardReferenceHint,
} from "../canvas/standaloneWorkflows";

/** 触发器（一行选择框）。 */
export const CARD_MODEL_CHIP_TESTID = "canvas-card-model-chip";
/** 展开后的列表。 */
export const CARD_MODEL_LIST_TESTID = "canvas-card-model-list";
/** 列表里的一项：`canvas-card-model-option-<workflowId>`。 */
export function cardModelOptionTestId(workflowId: string): string {
  return `canvas-card-model-option-${workflowId}`;
}
/** 「暂无可选模型」的 testid。 */
export const CARD_MODEL_EMPTY_TESTID = "canvas-card-model-empty";
/** 清单加载中的 testid（P-461-B：加载中不显示空态/重试）。 */
export const CARD_MODEL_LOADING_TESTID = "canvas-card-model-loading";
/** 清单失败提示的 testid（带 role="alert"）。 */
export const CARD_MODEL_ERROR_TESTID = "canvas-card-model-error";
/** 禁用原因的 testid（常驻可见）。 */
export const CARD_MODEL_DISABLED_REASON_TESTID = "canvas-card-model-disabled-reason";
/** 参考图能力那一行。 */
export const CARD_MODEL_REFERENCE_HINT_TESTID = "canvas-card-model-reference-hint";

const TRIGGER_LABEL_WHEN_UNSELECTED = "未选工作流";
const FIELD_LABEL = "工作流";
const EMPTY_OPTIONS_TEXT = `没有可选的工作流：当前状态没有匹配的已登记工作流。去「${WORKFLOWS_PAGE_LABEL}」确认这条工作流存在，或重试。`;
const DISABLED_REASON_FALLBACK = "当前不能换工作流。";
const CURRENT_OPTION_SUFFIX = "（当前，本状态不可选）";
const UNKNOWN_CAPABILITY = "能力未登记";
const RETRY_TEXT = "重试";

export interface CardModelSelectProps {
  /** 卡的媒种（音频卡没有生成口，不接本文件）。 */
  kind: "image" | "video";
  /** 卡上有没有源素材（已放图的卡 ⇒ i2i 表；空白卡 ⇒ t2i 表）。 */
  hasSource: boolean;
  /** 卡上现在选的工作流 id（`data.model_id`；没选过就是 null）。 */
  currentModelId: string | null;
  /** 盘上清单（宿主用 `generationTaskApi.listWorkflows` 拉好后传入；组件不发请求）。 */
  workflows: readonly WorkflowOption[];
  /** 清单拉取失败时宿主给的那句话（非空 ⇒ `role="alert"` 按原值显示）。 */
  loadError?: string | null;
  /** P-461-B：清单加载中。**加载中不显示空态/重试**（空表 ≠ 没有工作流）。 */
  loading?: boolean;
  /** 选中即回调（带工作流 id 与货单显示名）——**写回 data 是宿主的事**。 */
  onModelPick: (workflowId: string, displayName: string) => void;
  disabled?: boolean;
  /** 禁用原因（常驻上屏；缺省给一句兜底说明，不空着）。 */
  disabledReason?: string;
  /** 重新拉清单（空态/失败态给一颗「重试」：
   *  「空目录态要把原因说清……给一句人话＋重试/去流程库的动作」）。 */
  onRetry?: () => void;
}

export function CardModelSelect(props: CardModelSelectProps) {
  const [open, setOpen] = useState(false);

  // 防御：清单是宿主传进来的外部输入——形状不对按"没有清单"办，不炸整卡。
  const workflows = Array.isArray(props.workflows) ? props.workflows : [];
  const options = resolveCardModelOptions(props.kind, props.hasSource, workflows);
  const currentDisplay = resolveCardModelDisplayName(props.currentModelId, workflows);
  const loadError =
    typeof props.loadError === "string" && props.loadError.trim() !== "" ? props.loadError : null;
  const disabled = props.disabled === true;
  const loading = props.loading === true;
  const canOpen = options.length > 0 && !disabled && loadError === null;

  const currentIsPickable =
    props.currentModelId !== null &&
    options.some((row) => row.workflowId === props.currentModelId);
  const showCurrentUnpickable = props.currentModelId !== null && !currentIsPickable;
  const referenceHint = resolveCardReferenceHint(props.currentModelId);

  const handleToggle = useCallback(() => {
    if (canOpen) setOpen((current) => !current);
  }, [canOpen]);

  const handlePick = useCallback(
    (workflowId: string, displayName: string): void => {
      if (typeof props.onModelPick !== "function") return;
      setOpen(false);
      props.onModelPick(workflowId, displayName);
    },
    [props],
  );

  return (
    <div className="nodrag nopan nowheel flex flex-none flex-col gap-1.5">
      <span className="text-[11px] font-semibold text-muted-foreground">{FIELD_LABEL}</span>
      <Button
        type="button"
        variant="ghost"
        className="nodrag nopan nowheel flex h-9 w-full items-center justify-between gap-2 rounded-sm border border-input bg-background px-2 text-left text-[12px] font-normal text-foreground hover:border-muted-foreground/40 hover:bg-secondary"
        data-testid={CARD_MODEL_CHIP_TESTID}
        aria-label={FIELD_LABEL}
        aria-haspopup="listbox"
        aria-expanded={canOpen ? open : undefined}
        disabled={disabled}
        onClick={handleToggle}
      >
        <span className="min-w-0 truncate">{currentDisplay ?? TRIGGER_LABEL_WHEN_UNSELECTED}</span>
        <ChevronDown className="size-3.5 flex-none text-muted-foreground" aria-hidden="true" />
      </Button>
      {disabled ? (
        // 禁用原因常驻可见——不靠 hover（同例：hover 才显示≈等于没有）。
        <span
          className="text-[11px] leading-[1.3] text-muted-foreground"
          data-testid={CARD_MODEL_DISABLED_REASON_TESTID}
        >
          {typeof props.disabledReason === "string" && props.disabledReason.trim() !== ""
            ? props.disabledReason
            : DISABLED_REASON_FALLBACK}
        </span>
      ) : null}
      {loadError !== null ? (
        <span
          className="text-[11px] leading-[1.3] text-destructive"
          role="alert"
          data-testid={CARD_MODEL_ERROR_TESTID}
        >
          工作流清单没拉到：{loadError}
        </span>
      ) : null}
      {loading ? (
        <span
          className="text-[11px] leading-[1.4] text-muted-foreground"
          data-testid={CARD_MODEL_LOADING_TESTID}
          role="status"
        >
          工作流清单加载中…
        </span>
      ) : null}
      {/* 加载中 ≠ 空：清单还没到手时不许说「没有可选的工作流」，也不许给重试。 */}
      {!loading && options.length === 0 && !disabled && loadError === null ? (
        <span
          className="text-[11px] leading-[1.4] text-muted-foreground"
          data-testid={CARD_MODEL_EMPTY_TESTID}
        >
          {EMPTY_OPTIONS_TEXT}
        </span>
      ) : null}
      {!loading &&
      (options.length === 0 || loadError !== null) &&
      !disabled &&
      typeof props.onRetry === "function" ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="flex-none self-start border border-border bg-card"
          data-testid="canvas-card-model-retry"
          onClick={props.onRetry}
        >
          {RETRY_TEXT}
        </Button>
      ) : null}
      {open && canOpen ? (
        <ul
          className="m-0 flex list-none flex-col gap-0.5 rounded-sm border border-border bg-card p-1"
          data-testid={CARD_MODEL_LIST_TESTID}
          role="listbox"
          aria-label={FIELD_LABEL}
        >
          {options.map((row) => {
            const selected = row.workflowId === props.currentModelId;
            return (
              <li key={row.workflowId}>
                <button
                  type="button"
                  role="option"
                  aria-selected={selected}
                  data-testid={cardModelOptionTestId(row.workflowId)}
                  className={`flex w-full cursor-pointer flex-col gap-0.5 rounded-sm border-0 px-2 py-1.5 text-left text-[12px] hover:bg-secondary ${
                    selected ? "text-accent-ink" : "text-foreground"
                  }`}
                  onClick={() => handlePick(row.workflowId, row.displayName)}
                >
                  <span className="min-w-0 truncate">{row.displayName}</span>
                  <span className="min-w-0 truncate text-[10px] leading-[1.3] text-muted-foreground">
                    {CARD_MODEL_CAPABILITY_NOTES[row.workflowId] ?? UNKNOWN_CAPABILITY}
                  </span>
                </button>
              </li>
            );
          })}
          {showCurrentUnpickable ? (
            <li>
              <span
                className="flex w-full flex-col gap-0.5 px-2 py-1.5 text-[12px] text-muted-foreground"
                data-testid={cardModelOptionTestId(props.currentModelId ?? "")}
              >
                <span className="min-w-0 truncate">
                  {currentDisplay}
                  {CURRENT_OPTION_SUFFIX}
                </span>
              </span>
            </li>
          ) : null}
        </ul>
      ) : null}
      {/* 参考图能力：按模型能力说真话，没有槽就不画假槽。 */}
      <span
        className="text-[11px] leading-[1.4] text-muted-foreground"
        data-testid={CARD_MODEL_REFERENCE_HINT_TESTID}
      >
        {referenceHint}
      </span>
    </div>
  );
}
