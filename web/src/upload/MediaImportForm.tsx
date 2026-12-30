/** 导入表单（H2/H3 的输入面）—— 一块 textarea ＋ 提交/取消。
 *
 * **纯输入件**：不碰网络、不碰画布（那条链在 `mediaImport.ts` 的 `runMediaImport`，
 * 由父级收口进它自己的节奏：成功关菜单、失败留菜单报错）。所以本文件只做三件事：
 * 收文本、挡空输入（原始文案在 `MEDIA_IMPORT_EMPTY_MESSAGE`）、把文本交给 `onSubmit`。
 *
 * ★ 这两张表单（H2/H3 输入面）的**件型与文案都是本仓自建**，已记录在案。
 * 件底：textarea 是
 * **原生元素**（本仓 `components/ui/` 无 textarea 件；与 `MediaNode` 的提示词框同例），
 * 两个按钮走 `ui/button` 素坯。
 */

import { useCallback, useRef, useState } from "react";

import { Button } from "../components/ui/button";
import {
  MEDIA_IMPORT_CANCEL_LABEL,
  MEDIA_IMPORT_EMPTY_MESSAGE,
  MEDIA_IMPORT_PLACEHOLDERS,
  MEDIA_IMPORT_SUBMIT_LABEL,
  type MediaImportMode,
} from "./mediaImport";

export interface MediaImportFormProps {
  mode: MediaImportMode;
  /** 忙（父级的"创建中"）——两个按钮都禁用，防连点。 */
  busy: boolean;
  /** 交上去（父级负责跑链 + 关菜单/报错）。 */
  onSubmit: (text: string) => void;
  onCancel: () => void;
}

export function MediaImportForm({
  mode,
  busy,
  onSubmit,
  onCancel,
}: MediaImportFormProps): React.JSX.Element {
  const [text, setText] = useState("");
  /** 空输入的出声位（本仓自建的最小形态）。 */
  const [emptyNotice, setEmptyNotice] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const handleSubmit = useCallback((): void => {
    if (busy) return;
    if (text.trim().length === 0) {
      setEmptyNotice(true);
      textareaRef.current?.focus();
      return;
    }
    setEmptyNotice(false);
    onSubmit(text);
  }, [busy, onSubmit, text]);

  return (
    <div className="flex flex-col gap-1.5 border-t border-border px-2 pt-2">
      <textarea
        ref={textareaRef}
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          if (emptyNotice) setEmptyNotice(false);
        }}
        placeholder={MEDIA_IMPORT_PLACEHOLDERS[mode]}
        rows={3}
        // 原生 textarea：本仓无 ui/textarea 件；行高/边线走 token（与 `MediaNode` 的
        // 提示词框同例：原生元素＋token 皮）。
        //
        // ★ `box-border` 是**必需**的（量岗真机抓过、已拍修）：本仓刻意不引
        // Tailwind preflight（见 `theme.css` 头注）⇒ `width` 算的是**内容盒**，`w-full` 的实际
        // 外框 ＝ 父内容宽 ＋ 18（`px-2` 16 ＋ 边框 2）⇒ 量岗读数「右越父 +10」。宿主
        // `[data-action-ui-id="canvas.add-node-menu"]`（`ui/dropdown-menu.tsx` 基类的
        // `overflow-x-hidden`）会让这根溢出**硬裁、滚不出来**：三档
        // （1440／1280／1024）真机验证**裁掉右缘 2px**（＝右边框 1px ＋ 右内边距 1px；裁进内容区
        // 0px，所以文字不会被裁，只有边线被切）。加 `box-border` 后 `w-full` 按边框盒算 ⇒
        // 外框＝父内容宽，右缘回到宿主内容盒内。数值与截图＝B1 宽出可见性量测（2026-10-13，不入本仓）
        // T4 行；同类同例＝`web/src/canvas/CardDurationControl.tsx` 的 `DurationNumberField` 与 `search/CanvasSearchDialog.tsx`
        // 的结果行（两处都带回归测试 ＋ 同款 Why）。
        className="box-border w-full resize-none rounded-sm border border-border bg-background px-2 py-1.5 text-[12px] leading-[1.5] text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      />
      {emptyNotice && (
        <p role="alert" className="text-[11px] text-destructive">
          {MEDIA_IMPORT_EMPTY_MESSAGE}
        </p>
      )}
      <div className="flex justify-end gap-1.5">
        <Button type="button" variant="ghost" size="sm" onClick={onCancel} disabled={busy}>
          {MEDIA_IMPORT_CANCEL_LABEL}
        </Button>
        <Button type="button" variant="secondary" size="sm" onClick={handleSubmit} disabled={busy}>
          {MEDIA_IMPORT_SUBMIT_LABEL}
        </Button>
      </div>
    </div>
  );
}
