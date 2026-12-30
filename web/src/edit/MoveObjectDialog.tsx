/** 移物对话框（**单图＋位置描述**）。
 *
 * ## 为什么是对话框，不是画布上的框选层
 *
 * 选区截图需要框选＋渲染，成本高——改成**文字描述位置**：用户只写
 * 「把画面里的红方块移到右上角」，前端发**单图＋prompt**。⇒ 本组件是这一格的
 * 交互面，宿主在图片卡的编辑块里（`MediaNode` 挂载）。
 *
 * ## 这一层管什么／不管什么
 *
 * - 管：受控输入、trim 校验、500 上限、提交中禁用提交钮、错误上屏、取消；
 * - 管：键盘焦点（P-121）——打开即聚焦输入、Tab/Shift+Tab 在对话框内环回、
 *   Escape 取消并在卸载时把焦点还给打开前的元素。行为与 `ui/dialog.tsx`
 *   （Radix Dialog）的默认可访问性一致，实现走 `lib/useDialogFocusTrap`
 *   （与新建项目、全屏编辑壳共用一份判据）；不直接套 Radix 是因为本组件是
 *   卡片内联面板（不 portal、无遮罩），套模态会改 DOM 结构与宿主契约；
 * - 不管：请求体与网络（`MediaNode` 调 `mediaEditClient.moveObjectImage`），
 *   也不管成功后的落卡（同族的 `submit*` 都在卡片那一头）。
 *
 * ★ 服务端失败时**对话框不关**：`error` 由宿主传下来，输入是组件态 ⇒ 原始报错与
 * 用户刚打的字都留在屏上（"保留输入、无假成功"）。成功才由宿主卸载本组件。
 */
import { useId, useRef, useState } from "react";
import { Button } from "../components/ui/button";
import { useDialogFocusTrap } from "../lib/useDialogFocusTrap";
import {
  IMAGE_EDIT_RESOLUTIONS,
  DEFAULT_MOVE_OBJECT_RESOLUTION,
  MOVE_OBJECT_PROMPT_MAX_LENGTH,
  type ImageEditResolution,
} from "./mediaEditApi";
import {
  MOVE_OBJECT_CANCEL_LABEL,
  MOVE_OBJECT_PROMPT_LABEL,
  MOVE_OBJECT_PROMPT_PLACEHOLDER,
  MOVE_OBJECT_RUNNING_LABEL,
  MOVE_OBJECT_SUBMIT_LABEL,
} from "./mediaEditOps";

export const MOVE_OBJECT_DIALOG_TESTID = "move-object-dialog";
export const MOVE_OBJECT_INPUT_TESTID = "move-object-position-input";
export const MOVE_OBJECT_SUBMIT_TESTID = "move-object-submit";
export const MOVE_OBJECT_CANCEL_TESTID = "move-object-cancel";
export const MOVE_OBJECT_ERROR_TESTID = "move-object-error";

/** 本地校验的两句（与后端 400 的话**同义但不同源**：本地先挡，不浪费往返）。 */
export const MOVE_OBJECT_EMPTY_PROMPT_ERROR = "请填写位置描述（不能只有空白）。";
export const MOVE_OBJECT_TOO_LONG_ERROR = `位置描述最多 ${MOVE_OBJECT_PROMPT_MAX_LENGTH} 个字符。`;

export interface MoveObjectDialogProps {
  /** 宿主正在发请求：提交钮禁用（输入与取消仍可用——关掉对话框不等于取消请求）。 */
  readonly running: boolean;
  /** 服务端失败的原始报错（宿主传下来；与本地错共用同一格）。 */
  readonly error: string | null;
  /** 本地校验通过后把**trim 过的**位置描述与输出分辨率交给宿主。 */
  readonly onConfirm: (prompt: string, resolution: ImageEditResolution) => void;
  readonly onCancel: () => void;
}

export function MoveObjectDialog({
  running,
  error,
  onConfirm,
  onCancel,
}: MoveObjectDialogProps) {
  const inputId = useId();
  const resolutionId = useId();
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const [prompt, setPrompt] = useState("");
  const [resolution, setResolution] = useState<ImageEditResolution>(
    DEFAULT_MOVE_OBJECT_RESOLUTION,
  );
  const [localError, setLocalError] = useState<string | null>(null);

  // Why 打开即聚焦输入：对话框一出现，用户的下一步就是写字；同时给 Tab 环
  // 一个环内起点（否则焦点还在卡片/画布上，Tab 会先走到对话框外面去）。
  // Escape 由 onCancel 关（与取消钮同一条路），卸载时焦点还给打开前的元素。
  const { dialogRef, handleKeyDown } = useDialogFocusTrap({
    onEscape: onCancel,
    initialFocus: () => inputRef.current,
  });

  const handleChange = (event: React.ChangeEvent<HTMLTextAreaElement>): void => {
    setPrompt(event.target.value);
    // 又动笔了 ⇒ 上一次本地判词作废（服务端原始报错保留到下一次提交）。
    setLocalError(null);
  };

  const handleSubmit = (): void => {
    if (running) return;
    const trimmed = prompt.trim();
    if (trimmed === "") {
      setLocalError(MOVE_OBJECT_EMPTY_PROMPT_ERROR);
      return;
    }
    // Why 量**原串**而不是 trim 后的串：上限要挡住"粘贴 501 个字"这一格；
    // 两端的空白不影响用户能否提交（后端也只看长度）。
    if (prompt.length > MOVE_OBJECT_PROMPT_MAX_LENGTH) {
      setLocalError(MOVE_OBJECT_TOO_LONG_ERROR);
      return;
    }
    setLocalError(null);
    onConfirm(trimmed, resolution);
  };

  const shownError = localError ?? error;

  return (
    <div
      ref={dialogRef}
      data-testid={MOVE_OBJECT_DIALOG_TESTID}
      // `nodrag nopan nowheel`＝卡上所有控件族共同的三个类（点/拖/滚不许穿到画布）。
      className="nodrag nopan nowheel flex w-full min-w-0 flex-col gap-2 rounded-lg border border-border bg-card p-2.5 shadow-sm"
      role="dialog"
      aria-label="移动对象"
      tabIndex={-1}
      onKeyDown={handleKeyDown}
    >
      <label
        htmlFor={inputId}
        className="text-[11px] leading-[1.3] font-semibold text-muted-foreground"
      >
        {MOVE_OBJECT_PROMPT_LABEL}
      </label>
      <textarea
        ref={inputRef}
        id={inputId}
        data-testid={MOVE_OBJECT_INPUT_TESTID}
        className="w-full resize-y rounded-sm border border-input bg-background px-1.5 py-1 font-sans text-[12px] leading-[1.4] text-foreground focus:border-ring focus:outline-none"
        rows={3}
        value={prompt}
        placeholder={MOVE_OBJECT_PROMPT_PLACEHOLDER}
        // 输入期就截断（粘贴超长串时浏览器直接挡）；提交时仍有第二道校验，
        // 因为 `fireEvent.change`／脚本赋值能绕过 maxLength（测试与外部输入）。
        maxLength={MOVE_OBJECT_PROMPT_MAX_LENGTH}
        onChange={handleChange}
        disabled={running}
      />
      <label
        htmlFor={resolutionId}
        className="flex min-w-0 items-center gap-2 text-[11px] leading-[1.3] text-muted-foreground"
      >
        <span className="shrink-0">输出分辨率</span>
        <select
          id={resolutionId}
          data-testid="move-object-resolution"
          className="h-6 min-w-0 flex-1 cursor-pointer rounded-sm border border-input bg-background px-2 text-[12px] text-foreground focus:border-ring focus:outline-none"
          value={resolution}
          disabled={running}
          onChange={(event) => setResolution(event.target.value as ImageEditResolution)}
        >
          {IMAGE_EDIT_RESOLUTIONS.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      </label>
      {shownError !== null ? (
        <span
          data-testid={MOVE_OBJECT_ERROR_TESTID}
          role="alert"
          className="text-[11px] leading-[1.3] text-destructive"
        >
          {shownError}
        </span>
      ) : null}
      <div className="flex items-center justify-end gap-2">
        {/* 取消在提交中也可用：它只关对话框，不发 abort（卡面仍会亮"正在跑"）；
            禁掉反而把人锁在弹层里。 */}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-testid={MOVE_OBJECT_CANCEL_TESTID}
          onClick={onCancel}
        >
          {MOVE_OBJECT_CANCEL_LABEL}
        </Button>
        <Button
          type="button"
          variant="default"
          size="sm"
          data-testid={MOVE_OBJECT_SUBMIT_TESTID}
          onClick={handleSubmit}
          disabled={running}
        >
          {running ? MOVE_OBJECT_RUNNING_LABEL : MOVE_OBJECT_SUBMIT_LABEL}
        </Button>
      </div>
    </div>
  );
}
