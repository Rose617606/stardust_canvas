/** 对口型对话框（P-304）——节点形态的 prompt 输入。
 *
 * ## 为什么是对话框
 *
 * P-304 把对口型从成片台面板卡改成**节点（连线）形态**时，P-318 的提示词输入
 * 必须一起搬进来（「重建成没有提示词的版本＝P-318 白做」）。落法照图层拆分同例
 * （`LayerDecomposeDialog`）：点卡上「对口型」开这一层，
 * 写完按「开始对口型」提交。**留空＝引擎默认**（占位文案与面板 P-318 那格同词，
 * 迁移不改口）；**空串不发键**在 `buildLipSyncCardBody` 那一层管，本组件只交
 * trim 过的字。
 *
 * ## 这一层管什么／不管什么
 *
 * - 管：受控输入、可空提交、trim、提交中禁用提交钮、键盘焦点（打开即聚焦、
 *   Tab 环回、Escape 取消，走 `lib/useDialogFocusTrap`，与移物/图层拆分同一份判据）；
 * - 不管：请求体与网络（`MediaNode` 调 `mediaEditClient.lipSync`，体由
 *   `buildLipSyncCardBody` 产）。
 *
 * ★ 服务端失败时**对话框不关**：`error` 由宿主传下来（同图层拆分那条口径），
 * 输入保留；成功才由宿主卸载本组件。云限（`LIP_SYNC_CLOUD_ONLY`）那句用户话
 * 也走这一格——宿主按 code 取响应体 message（唯一出处），不在本文件再放一份文案。
 *
 * ★ **本机必失败的前置告知（P-304 修单第 2.1 节）**：对话框顶部常驻
 * `LIP_SYNC_CLOUD_ONLY_NOTICE`（"需要云端版本：本机版提交会失败"），用户**点提交
 * 之前**就能读到；卡上那把钮的 `title` 也同一句。Why 不直接禁用钮：P-318 的
 * prompt 输入与"空串不发键/非空按原值"契约都在这一刻，禁用会把那一格藏掉。
 *
 * ★ 打开即 `scrollIntoView({block:"nearest"})`：本对话框住在卡内可滚动体里，加了
 * 「输出名」格之后会被推到折叠线以下（真机验证时只露上半行、提交钮看不见）；
 * `nearest` 只滚卡内那一层，不牵动画布。jsdom 没有该方法，用可选调用守住单测。
 */
import { useEffect, useId, useRef, useState } from "react";
import { Button } from "../components/ui/button";
import { useDialogFocusTrap } from "../lib/useDialogFocusTrap";
import { LIP_SYNC_CLOUD_ONLY_NOTICE } from "./connectOps";
import {
  MEDIA_EDIT_LIPSYNC_PROMPT_LABEL,
  MEDIA_EDIT_LIPSYNC_PROMPT_PLACEHOLDER,
  MEDIA_EDIT_LIPSYNC_SUBMIT_LABEL,
  MEDIA_EDIT_RUNNING_LABEL,
} from "./mediaEditOps";

export const LIPSYNC_DIALOG_TESTID = "lipsync-dialog";
export const LIPSYNC_INPUT_TESTID = "lipsync-prompt-input";
export const LIPSYNC_SUBMIT_TESTID = "lipsync-submit";
export const LIPSYNC_CANCEL_TESTID = "lipsync-cancel";
export const LIPSYNC_CLOUD_NOTICE_TESTID = "lipsync-cloud-notice";

/** 取消那一枚（对话框自己的词；与图层拆分/移物同形）。 */
const LIPSYNC_DIALOG_CANCEL_LABEL = "取消";

export interface LipSyncDialogProps {
  /** 宿主正在发请求：提交钮禁用（输入与取消仍可用——关掉对话框不等于取消请求）。 */
  readonly running: boolean;
  /** 服务端失败的原始报错（宿主传下来；下一次提交时由宿主清）。 */
  readonly error: string | null;
  /** 提交时把 **trim 过**的提示词交给宿主（空串＝引擎默认，允许直接提交）。 */
  readonly onConfirm: (prompt: string) => void;
  readonly onCancel: () => void;
}

export function LipSyncDialog({ running, error, onConfirm, onCancel }: LipSyncDialogProps) {
  const inputId = useId();
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const [prompt, setPrompt] = useState("");

  // Why 打开即聚焦输入：对话框一出现，用户的下一步就是写字（同移物对话框 P-121 那条）。
  const { dialogRef, handleKeyDown } = useDialogFocusTrap({
    onEscape: onCancel,
    initialFocus: () => inputRef.current,
  });

  // Why 打开即滚进可视区：对话框住在卡内可滚动体里；加了「输出名」格之后它会被推到
  // 折叠线以下（真机验证：只露出提示的上半行，提交钮看不见）。`nearest` 只滚卡内
  // 那一层，不牵动画布；jsdom 没有 `scrollIntoView`，用可选调用守住单测。
  useEffect(() => {
    dialogRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [dialogRef]);

  const handleSubmit = (): void => {
    if (running) return;
    // 这一格没有本地「必填」判词（后端 prompt 可选）⇒ 没有本地错误面；trim 只为把
    // "纯空白"归一到引擎默认（与 `buildLipSyncCardBody` 同一条规则，两层一致）。
    onConfirm(prompt.trim());
  };

  return (
    <div
      ref={dialogRef}
      data-testid={LIPSYNC_DIALOG_TESTID}
      // `nodrag nopan nowheel`＝卡上所有控件族共同的三个类（点/拖/滚不许穿到画布）。
      className="nodrag nopan nowheel flex w-full min-w-0 flex-col gap-2 rounded-lg border border-border bg-card p-2.5 shadow-sm"
      role="dialog"
      aria-label="对口型"
      tabIndex={-1}
      onKeyDown={handleKeyDown}
    >
      {/* 本机必失败的前置告知（修单第 2.1 节）：在**提交之前**就让用户看到"需云端"，
          不靠点完 500。样式走既有 token（细线＋次级底），不新调色。 */}
      <p
        data-testid={LIPSYNC_CLOUD_NOTICE_TESTID}
        className="min-w-0 break-words rounded-sm border border-rule bg-secondary/40 px-1.5 py-1 text-[11px] leading-[1.35] text-muted-foreground"
      >
        {LIP_SYNC_CLOUD_ONLY_NOTICE}
      </p>
      <label
        htmlFor={inputId}
        className="text-[11px] leading-[1.3] font-semibold text-muted-foreground"
      >
        {MEDIA_EDIT_LIPSYNC_PROMPT_LABEL}
      </label>
      <textarea
        ref={inputRef}
        id={inputId}
        data-testid={LIPSYNC_INPUT_TESTID}
        className="w-full resize-y rounded-sm border border-input bg-background px-1.5 py-1 font-sans text-[12px] leading-[1.4] text-foreground focus:border-ring focus:outline-none"
        rows={3}
        value={prompt}
        placeholder={MEDIA_EDIT_LIPSYNC_PROMPT_PLACEHOLDER}
        onChange={(event) => setPrompt(event.target.value)}
        disabled={running}
      />
      {error !== null ? (
        <span
          data-testid="lipsync-error"
          role="alert"
          className="text-[11px] leading-[1.3] text-destructive"
        >
          {error}
        </span>
      ) : null}
      <div className="flex items-center justify-end gap-2">
        {/* 取消在提交中也可用：它只关对话框，不发 abort（卡面仍会亮"正在跑"）。 */}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-testid={LIPSYNC_CANCEL_TESTID}
          onClick={onCancel}
        >
          {LIPSYNC_DIALOG_CANCEL_LABEL}
        </Button>
        <Button
          type="button"
          variant="default"
          size="sm"
          data-testid={LIPSYNC_SUBMIT_TESTID}
          onClick={handleSubmit}
          disabled={running}
        >
          {running ? MEDIA_EDIT_RUNNING_LABEL : MEDIA_EDIT_LIPSYNC_SUBMIT_LABEL}
        </Button>
      </div>
    </div>
  );
}
