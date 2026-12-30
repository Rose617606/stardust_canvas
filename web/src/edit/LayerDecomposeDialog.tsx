/** 图层拆分对话框（P-318 立，P-370／P-371／P-372 改）。
 *
 * ## 为什么是对话框
 *
 * 早期实现点了**直发**且把 `prompt` 写死空串 ⇒ 用户写的拆分指令永远到不了模型。
 * 本组件补上对话框这一层（积分角标不搬：没有计价层），宿主在图片卡的编辑块里
 * （`MediaNode` 挂载）。
 *
 * ## ★ P-370／P-371：两框合一，提示词必填
 *
 * 早期对话框里有一个「拆分指令」textarea，和卡面「提示词」长得像、作用不同——
 * 用户填错框 ⇒ 模型收到空指令（硬证据 `116.value=""`）。现在**只有一份**：
 * 拆分描述＝卡面「提示词」的当前草稿（`MediaNode` 的 `promptDraft`）。
 *
 * ## ★ E96-Ⅶ-16：这一份草稿**可编辑**
 *
 * P-370 一度把它做成**只读预览**，「无法键入」——看着像输入框却点不动。
 * 现在框里可直接改（本地草稿），**提交时由宿主 `updateNodeData` 同步回卡面**，
 * 仍是同一份事实源（不新造第二份状态）；提示语明说"可改、会同步"。
 *
 * 旧文案「留空＝自动识别」**已撤**（E95 空串产出全透明 0.0%）：提示词 trim 后为空时
 * 提交钮禁用并指路"先在本框写清图里有什么"；`buildLayerDecomposeCardBody` 在本地同样
 * 对空 prompt 抛错（两层同一判据）。
 *
 * ## P-372：图层数
 *
 * 图层数原来只挂在「生成卡」参数上，而生成卡建不出来 ⇒ 事实上钉死 2。本对话框
 * 补「图层数」下拉（2/3/4/5，默认 2＝工作流现值）。
 *
 * ## 这一层管什么／不管什么
 *
 * - 管：可编辑的拆分描述草稿、两格参数（长边尺寸／图层数）、空提示词禁用、
 *   提交中禁用提交钮、键盘焦点（Tab 环回、Escape 取消，走 `lib/useDialogFocusTrap`，
 *   与移物对话框同一份判据）；
 * - 不管：请求体与网络（`MediaNode` 调 `mediaEditClient.layerDecompose`，
 *   体由 `buildLayerDecomposeCardBody` 产；草稿也在宿主提交时同步回卡面），
 *   不管成功后的落卡。
 *
 * ★ 服务端失败时**对话框不关**：`error` 由宿主传下来（同移物对话框那条口径），
 * 输入保留；成功才由宿主卸载本组件。
 */
import { useId, useRef, useState } from "react";
import { Button } from "../components/ui/button";
import { NativeSelect, NativeSelectOption } from "../components/ui/native-select";
import { useDialogFocusTrap } from "../lib/useDialogFocusTrap";
import {
  LAYER_DECOMPOSE_CANCEL_LABEL,
  LAYER_DECOMPOSE_INHERENT_NOTICE,
  LAYER_DECOMPOSE_LAYERS_DEFAULT,
  LAYER_DECOMPOSE_LAYERS_HINT,
  LAYER_DECOMPOSE_LAYERS_LABEL,
  LAYER_DECOMPOSE_LAYERS_OPTIONS,
  LAYER_DECOMPOSE_LARGEST_SIZE_DEFAULT,
  LAYER_DECOMPOSE_LARGEST_SIZE_HINT,
  LAYER_DECOMPOSE_LARGEST_SIZE_LABEL,
  LAYER_DECOMPOSE_LARGEST_SIZE_OPTIONS,
  LAYER_DECOMPOSE_PROMPT_EMPTY_HINT,
  LAYER_DECOMPOSE_PROMPT_NOTICE,
  LAYER_DECOMPOSE_SUBMIT_LABEL,
  MEDIA_EDIT_RUNNING_LABEL,
} from "./mediaEditOps";

export const LAYER_DECOMPOSE_DIALOG_TESTID = "layer-decompose-dialog";
export const LAYER_DECOMPOSE_PROMPT_PREVIEW_TESTID = "layer-decompose-prompt-preview";
export const LAYER_DECOMPOSE_PROMPT_NOTICE_TESTID = "layer-decompose-prompt-notice";
export const LAYER_DECOMPOSE_PROMPT_EMPTY_HINT_TESTID = "layer-decompose-prompt-empty-hint";
export const LAYER_DECOMPOSE_LAYERS_TESTID = "layer-decompose-layers";
export const LAYER_DECOMPOSE_LARGEST_SIZE_TESTID = "layer-decompose-largest-size";
export const LAYER_DECOMPOSE_SUBMIT_TESTID = "layer-decompose-submit";
export const LAYER_DECOMPOSE_CANCEL_TESTID = "layer-decompose-cancel";
export const LAYER_DECOMPOSE_ERROR_TESTID = "layer-decompose-error";

/** 对话框交回宿主的三格：两格参数＋本次拆分描述（提交时同步回卡面草稿）。 */
export interface LayerDecomposeSelection {
  readonly largestSize: number;
  readonly layers: number;
  readonly prompt: string;
}

export interface LayerDecomposeDialogProps {
  /** 卡面「提示词」的当前草稿（初始值；框里可改，提交时随 selection 交回宿主同步）。 */
  readonly prompt: string;
  /** 宿主正在发请求：两格参数与提交钮禁用（取消仍可用——关掉对话框不等于取消请求）。 */
  readonly running: boolean;
  /** 服务端失败的原始报错（宿主传下来；下一次提交时由宿主清）。 */
  readonly error: string | null;
  /** 提交时把所选的两格和本次草稿交给宿主（宿主负责同步回卡面并建请求体）。 */
  readonly onConfirm: (selection: LayerDecomposeSelection) => void;
  readonly onCancel: () => void;
}

export function LayerDecomposeDialog({
  prompt,
  running,
  error,
  onConfirm,
  onCancel,
}: LayerDecomposeDialogProps) {
  const layersId = useId();
  const largestSizeId = useId();
  // 提示框的可访问名走可见的提示语（`aria-labelledby`），不另写一句同义的无障碍文案。
  const promptNoticeId = useId();
  const promptRef = useRef<HTMLTextAreaElement | null>(null);
  const [draftPrompt, setDraftPrompt] = useState(() => prompt.trim());
  const [lastPrompt, setLastPrompt] = useState(prompt);
  // 卡面草稿真变了才同步；用户正在编辑的半截字不被同值重渲冲掉。
  if (lastPrompt !== prompt) {
    setLastPrompt(prompt);
    setDraftPrompt(prompt.trim());
  }
  // P-314：长边尺寸档位。缺省＝工作流现值 640（与界面显示一致——所见即所发）。
  const [largestSize, setLargestSize] = useState<number>(LAYER_DECOMPOSE_LARGEST_SIZE_DEFAULT);
  // P-372：图层数档位。缺省＝工作流现值 2（同"所见即所发"）。
  const [layers, setLayers] = useState<number>(LAYER_DECOMPOSE_LAYERS_DEFAULT);

  // 打开即聚焦提示词框：E96 用户要直接输入，不再落在只读预览/参数上。
  const { dialogRef, handleKeyDown } = useDialogFocusTrap({
    onEscape: onCancel,
    initialFocus: () => promptRef.current,
  });

  const trimmedPrompt = draftPrompt.trim();
  const promptMissing = trimmedPrompt === "";
  const submitDisabled = running || promptMissing;

  const handleSubmit = (): void => {
    // 防御：`disabled` 能挡鼠标，但 `dispatchEvent` 能绕过（同 MediaNode 的保存钮）。
    if (submitDisabled) return;
    onConfirm({ largestSize, layers, prompt: draftPrompt });
  };

  return (
    <div
      ref={dialogRef}
      data-testid={LAYER_DECOMPOSE_DIALOG_TESTID}
      // `nodrag nopan nowheel`＝卡上所有控件族共同的三个类（点/拖/滚不许穿到画布）。
      className="nodrag nopan nowheel flex w-full min-w-0 flex-col gap-2 rounded-lg border border-border bg-card p-2.5 shadow-sm"
      role="dialog"
      aria-label="图层拆分"
      tabIndex={-1}
      onKeyDown={handleKeyDown}
    >
      {/* E96：预览改成可编辑草稿；提交时由宿主同步回卡面，仍只有一份事实源。 */}
      <div className="flex flex-col gap-1">
        <span
          id={promptNoticeId}
          data-testid={LAYER_DECOMPOSE_PROMPT_NOTICE_TESTID}
          className="text-[11px] leading-[1.3] font-semibold text-muted-foreground"
        >
          {LAYER_DECOMPOSE_PROMPT_NOTICE}
        </span>
        <textarea
          ref={promptRef}
          data-testid={LAYER_DECOMPOSE_PROMPT_PREVIEW_TESTID}
          data-prompt-missing={promptMissing ? "true" : "false"}
          aria-labelledby={promptNoticeId}
          className="max-h-24 min-h-16 resize-y rounded-sm border border-input bg-background px-1.5 py-1 font-sans text-[12px] leading-[1.4] text-foreground focus:border-ring focus:outline-none"
          rows={3}
          value={draftPrompt}
          disabled={running}
          placeholder="写清图里有什么（必填）"
          onChange={(event) => setDraftPrompt(event.target.value)}
        />
      </div>
      {/* P-372：图层数——影响出几层（工作流 `118.layers`）。 */}
      <div className="flex items-center justify-between gap-2">
        <label
          htmlFor={layersId}
          className="text-[11px] leading-[1.3] font-semibold text-muted-foreground"
        >
          {LAYER_DECOMPOSE_LAYERS_LABEL}
        </label>
        {/* 件＝仓里的 shadcn `NativeSelect`（表单控件；不手搓裸 select）。 */}
        <NativeSelect
          id={layersId}
          data-testid={LAYER_DECOMPOSE_LAYERS_TESTID}
          size="sm"
          className="h-7 w-auto rounded-sm bg-background py-0 pr-7 pl-1.5 text-[12px]"
          value={String(layers)}
          disabled={running}
          onChange={(event) => setLayers(Number(event.target.value))}
        >
          {LAYER_DECOMPOSE_LAYERS_OPTIONS.map((option) => (
            <NativeSelectOption key={option.value} value={option.value}>
              {option.label}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      <p className="m-0 text-[10px] leading-[1.5] text-muted-foreground">
        {LAYER_DECOMPOSE_LAYERS_HINT}
      </p>
      {/* P-314：可调那条＝长边尺寸档位（三档＝三个实际取舍）。 */}
      <div className="flex items-center justify-between gap-2">
        <label
          htmlFor={largestSizeId}
          className="text-[11px] leading-[1.3] font-semibold text-muted-foreground"
        >
          {LAYER_DECOMPOSE_LARGEST_SIZE_LABEL}
        </label>
        <NativeSelect
          id={largestSizeId}
          data-testid={LAYER_DECOMPOSE_LARGEST_SIZE_TESTID}
          size="sm"
          className="h-7 w-auto rounded-sm bg-background py-0 pr-7 pl-1.5 text-[12px]"
          value={String(largestSize)}
          disabled={running}
          onChange={(event) => setLargestSize(Number(event.target.value))}
        >
          {LAYER_DECOMPOSE_LARGEST_SIZE_OPTIONS.map((option) => (
            <NativeSelectOption key={option.value} value={option.value}>
              {option.label}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      {/* 取舍说明单独一行：放在标签旁会在窄卡里折成两行、断在词中间（截图量过）。 */}
      <p className="m-0 text-[10px] leading-[1.5] text-muted-foreground">
        {LAYER_DECOMPOSE_LARGEST_SIZE_HINT}
      </p>
      {/* P-314 固有那条：**明说**补画是模型特性（不是渲染故障），换个模型/档位也不会消失。 */}
      <p className="m-0 rounded-sm border border-border bg-muted px-1.5 py-1 text-[10px] leading-[1.5] text-muted-foreground">
        {LAYER_DECOMPOSE_INHERENT_NOTICE}
      </p>
      {error !== null ? (
        <span
          data-testid={LAYER_DECOMPOSE_ERROR_TESTID}
          role="alert"
          className="text-[11px] leading-[1.3] text-destructive"
        >
          {error}
        </span>
      ) : null}
      {/* P-371：空提示词时指路卡面那个框——用户眼睛在弹层里，得说清往哪走。 */}
      {promptMissing ? (
        <span
          data-testid={LAYER_DECOMPOSE_PROMPT_EMPTY_HINT_TESTID}
          role="status"
          className="text-[11px] leading-[1.3] text-destructive"
        >
          {LAYER_DECOMPOSE_PROMPT_EMPTY_HINT}
        </span>
      ) : null}
      <div className="flex items-center justify-end gap-2">
        {/* 取消在提交中也可用：它只关对话框，不发 abort（卡面仍会亮"正在跑"）。 */}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-testid={LAYER_DECOMPOSE_CANCEL_TESTID}
          onClick={onCancel}
        >
          {LAYER_DECOMPOSE_CANCEL_LABEL}
        </Button>
        <Button
          type="button"
          variant="default"
          size="sm"
          data-testid={LAYER_DECOMPOSE_SUBMIT_TESTID}
          onClick={handleSubmit}
          disabled={submitDisabled}
        >
          {running ? MEDIA_EDIT_RUNNING_LABEL : LAYER_DECOMPOSE_SUBMIT_LABEL}
        </Button>
      </div>
    </div>
  );
}
