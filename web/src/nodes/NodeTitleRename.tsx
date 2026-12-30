/** 卡头标题重命名——五类卡共用。
 *
 * 「文本 表格 图片 视频 音频卡片都可以自定义命名 重命名 这样 agent 对话框中
 * 就可以对上号了」。交互口径（同一套，五类卡不许各写一份）：
 *
 * - 双击标题 → 行内输入框（自动聚焦并全选，换字不换眼）；
 * - `Enter` 或失焦保存，`Esc` 取消（取消**不写**，原标题按原值回来）；
 * - 空值（只含空白）照写空串，**显示回落**到调用方给的该类型默认名
 *   （调用方用 `title` 传"已回落过的显示名"，`fallbackTitle` 只做输入框占位）；
 * - 写 `data.name`：聊天窗 `readCanvasChatNode` 与发帧体都读这一键
 *   （`chat/canvasChatContext.ts`），所以改完卡头，`@` 清单与帧里的 name 跟着变；
 * - 写失败/没接上写入口 ⇒ 卡头下出 `role="alert"` **出声**，不装存上了。
 *
 * Why 单独抽件：五个卡组件的头部形制不同（媒体卡带标签槽、表格卡带图标、文本卡
 * 独占一行），但"双击→输入→落键→出错"这一套行为只有一份——各自实现必然漂移
 * （比如某一类忘了 Esc 取消，或者把空值写成 `undefined` 把键删了）。
 *
 * 取消失败那一格不存在（取消只是关闭输入框）；失败时输入框也关闭——保留一个
 * 打不开的输入框反而让用户以为还能重试同一次保存。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { useUpdateNodeData } from "../canvas/nodeDataWrite";

export const NODE_TITLE_RENAME_INPUT_TESTID = "node-title-rename-input";
export const NODE_TITLE_RENAME_ERROR_TESTID = "node-title-rename-error";

const RENAME_INPUT_LABEL = "重命名卡片标题";
const MISSING_CHANNEL_MESSAGE = "当前画布没有接上改名通道，名字没保存。";
const WRITE_FAILED_MESSAGE = "名字没保存：画布上没有这张卡，或改名没有被接受。";
const DEFAULT_DISPLAY_CLASS = "truncate text-[13px] font-semibold";
const INPUT_CLASS =
  "nodrag nopan box-border h-6 w-full min-w-0 rounded-sm border border-ring bg-background px-1 text-[13px] font-semibold text-foreground focus:outline-none";

export interface NodeTitleRenameProps {
  nodeId: string;
  /** 当前**显示名**（调用方已按类型回落；空数据时就是默认名）。 */
  title: string;
  /** 该类型的默认名：输入框占位用（清空后显示什么由调用方的 `title` 决定）。 */
  fallbackTitle: string;
  /** 标题展示的排版类（各卡头形制不同，只换皮不换行为）。 */
  displayClassName?: string;
}

export function NodeTitleRename({
  nodeId,
  title,
  fallbackTitle,
  displayClassName = DEFAULT_DISPLAY_CLASS,
}: NodeTitleRenameProps) {
  const updateNodeData = useUpdateNodeData();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  // 同一次编辑只落一次：`Enter` 提交后输入框卸载，浏览器仍可能再派发 `blur`；
  // 没有这道闸就会写两遍（写入口是防抖落盘，但第二次写会覆盖成同样的值并多一次 revision）。
  const settledRef = useRef(false);

  useEffect(() => {
    if (!editing) return;
    const input = inputRef.current;
    if (input === null) return;
    input.focus();
    input.select();
  }, [editing]);

  const startEditing = useCallback(
    (event: React.MouseEvent<HTMLSpanElement>): void => {
      // 双击标题不能冒到画布（画布双击会缩放/打开别的面）。
      event.stopPropagation();
      event.preventDefault();
      settledRef.current = false;
      setDraft(title);
      setError(null);
      setEditing(true);
    },
    [title],
  );

  const cancelEditing = useCallback((): void => {
    settledRef.current = true;
    setEditing(false);
    setDraft(title);
    setError(null);
  }, [title]);

  const commit = useCallback((): void => {
    if (settledRef.current) return;
    settledRef.current = true;
    setEditing(false);
    const nextName = draft.trim();
    // 没改（含双击后直接 Enter）就不写：避免每次打开都推一次无意义的落盘。
    if (nextName === title.trim()) {
      setError(null);
      return;
    }
    if (updateNodeData === null) {
      setError(MISSING_CHANNEL_MESSAGE);
      return;
    }
    if (!updateNodeData(nodeId, { name: nextName })) {
      setError(WRITE_FAILED_MESSAGE);
      return;
    }
    setError(null);
  }, [draft, nodeId, title, updateNodeData]);

  return (
    <span className="flex min-w-0 flex-1 flex-col gap-0.5">
      {editing ? (
        <input
          ref={inputRef}
          className={INPUT_CLASS}
          data-testid={NODE_TITLE_RENAME_INPUT_TESTID}
          aria-label={RENAME_INPUT_LABEL}
          placeholder={fallbackTitle}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            // 输入法组字中的 Enter/Esc 归输入法（选了候选词再提交，不是改名完成）。
            if (event.nativeEvent.isComposing) return;
            if (event.key === "Enter") {
              event.preventDefault();
              event.stopPropagation();
              commit();
            } else if (event.key === "Escape") {
              event.preventDefault();
              event.stopPropagation();
              cancelEditing();
            }
          }}
          onBlur={commit}
          onPointerDown={(event) => event.stopPropagation()}
          onDoubleClick={(event) => event.stopPropagation()}
        />
      ) : (
        <span
          className={`min-w-0 cursor-text ${displayClassName}`}
          data-node-header-title
          title={`${title}（双击改名）`}
          onDoubleClick={startEditing}
        >
          {title}
        </span>
      )}
      {error !== null ? (
        <span
          className="text-[10px] leading-snug text-destructive"
          role="alert"
          data-testid={NODE_TITLE_RENAME_ERROR_TESTID}
        >
          {error}
        </span>
      ) : null}
    </span>
  );
}
