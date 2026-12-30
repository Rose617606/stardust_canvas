/** 表格大浮层编辑器（P-269）—— `TableFullscreen`＋
 * `TableToolbar`＋ `TableEditor`的**最小可改面**。
 *
 * ## 本文件的覆盖面
 *
 * | 面 | 本仓 |
 * |---|---|
 * | 大浮层＋× | ✅ `role="dialog"` 的整屏浮层 ＋ 标题栏 × |
 * | 单元格编辑 | ✅ text / number 两档（附件列还没宿主，记录在案） |
 * | 加行 | ✅「添加行」 |
 * | 加列 | ✅「添加列」（text 类型；类型选择对话框不做，记录在案） |
 * | 列改名 | ✅ 表头输入框直接改 |
 * | 删行 / 删列 | ✅ 行尾 / 表头各一个删除钮（按行/列删，不是按选中删） |
 * | 外部冲突提示（P-321） | ✅ **本仓加法**：外部 `tableRevision` 前进且本地有未落盘改动时，保留本地并挂两条显式出口（见 `TableNode.tsx` 头注 P-321） |
 * | 筛选 / 行高 / 附件 / 撤销重做 / 行拖拽 | ❌ 不做（各需要独立的后端/状态面），已记录在回执 |
 *
 * ## 位置为什么必须 portal 到 `document.body`
 *
 * React Flow 的视口是一个带 `transform: translate(...) scale(...)` 的元素；`position: fixed`
 * 的后代会被这个 transform 当成新的包含块（CSS 规范），浮层会跟着画布缩放/平移而不是贴屏。
 * `TextFullscreen` 同因，`FullscreenShell.tsx` 走 `createPortal`——本文件照同一条路。
 *
 * ## 数据面
 *
 * 组件是**受控**的：文档由 `TableNode` 持有（卡面预览与编辑器读同一份 state），
 * 每次改动调 `onChange(next)`；落盘（防抖 / 关闭时冲刷 / 失败上屏）全在 `TableNode`。
 * 这样"卡面预览跟着编辑走"不需要第二条同步链。
 */

import type { MouseEvent as ReactMouseEvent } from "react";
import { createPortal } from "react-dom";
import { Plus, Table as TableIcon, Trash2, X } from "lucide-react";

import { Button } from "../components/ui/button";
import { useDialogFocusTrap } from "../lib/useDialogFocusTrap";
import { useCanvasShortcutGuard } from "../editor/useCanvasShortcutGuard";
import { useEscapeClose } from "../editor/FullscreenShell";
import {
  TABLE_NUMBER_COLUMN_TYPE,
  cellTextOf,
  tableDocumentWithCell,
  tableDocumentWithColumnAppended,
  tableDocumentWithColumnRemoved,
  tableDocumentWithColumnTitle,
  tableDocumentWithRowAppended,
  tableDocumentWithRowRemoved,
  type TableDocument,
} from "./tableDocument";

/** 表格浮层自己的 z 档：高于画布（含节点浮条 z-10）与文本全屏壳（10100），
 *  这样从表格卡打开时不会被任何画布层压住。 */
const TABLE_EDITOR_LAYER_CLASS = "z-[10150]";

/** 落盘状态（由 `TableNode` 喂）。 */
export type TableSaveState = "idle" | "saving" | "saved" | "failed";

const SAVE_STATE_LABELS: Record<Exclude<TableSaveState, "idle">, string> = {
  saving: "正在保存…",
  saved: "已保存",
  failed: "保存失败",
};

export interface TableEditorProps {
  title: string;
  tableDocument: TableDocument;
  saveState: TableSaveState;
  /** 写失败的后端原始报错（不静默）。 */
  saveError: string | null;
  /** 写成功但资产注册失败的告警（后端 `enrollError`）。 */
  enrollWarning: string | null;
  /** P-321：盘上被别处改过、本地又有未保存改动（两边都没被覆盖，等用户选出口）。 */
  conflict: boolean;
  /** 出口①：保留本地（明确覆盖盘上）。 */
  onKeepLocal(): void;
  /** 出口②：用盘上的版本（丢弃本地）。 */
  onUseServer(): void;
  onChange(next: TableDocument): void;
  onClose(): void;
}

export function TableEditor({
  title,
  tableDocument,
  saveState,
  saveError,
  enrollWarning,
  conflict,
  onKeepLocal,
  onUseServer,
  onChange,
  onClose,
}: TableEditorProps): React.JSX.Element {
  // 与文本全屏同一套键盘规矩（P-44 口径）：Escape 放行到 document 由 useEscapeClose 关；
  // 其余键在面板内吞掉，别漏给画布；Delete/Backspace 走捕获期闸（焦点在壳上时也删不掉节点）。
  useCanvasShortcutGuard();
  useEscapeClose(onClose);

  // 焦点陷阱与文本全屏同一份判据（`lib/useDialogFocusTrap`）：Tab 在浮层内环回，
  // 关闭时把焦点还给打开前的元素。初始焦点落在第一个单元格输入上（没有行就落
  // 「添加行」——默认的"首个可聚焦元素"会是标题栏的 ×，不是干活的位置）。
  const { dialogRef, handleKeyDown: handleFocusTrapKeyDown } = useDialogFocusTrap({
    initialFocus: () => {
      const dialog = dialogRef.current;
      if (dialog === null) return null;
      return (
        dialog.querySelector<HTMLElement>("tbody input") ??
        dialog.querySelector<HTMLElement>('[data-action-ui-id="canvas.table-add-row"]')
      );
    },
  });

  const handlePanelKeyDown = (event: React.KeyboardEvent<HTMLDivElement>): void => {
    handleFocusTrapKeyDown(event);
    if (event.key === "Escape") return; // 归 useEscapeClose（P-44）
    event.stopPropagation();
  };

  const handleBackdropMouseDown = (event: ReactMouseEvent<HTMLDivElement>): void => {
    // 只认"点在遮罩本身"：点在面板内部拖选文字/输入不关。
    if (event.target === event.currentTarget) onClose();
  };

  const columns = tableDocument.columns;
  const rows = tableDocument.rows;
  const stateLabel = saveState === "idle" ? null : SAVE_STATE_LABELS[saveState];

  return createPortal(
    <div
      className={`fixed inset-0 ${TABLE_EDITOR_LAYER_CLASS} flex items-center justify-center bg-foreground/20 p-4`}
      data-testid="canvas-table-editor-backdrop"
      onMouseDown={handleBackdropMouseDown}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="表格编辑"
        tabIndex={-1}
        data-testid="canvas-table-editor"
        data-action-ui-id="canvas.table-editor"
        className="flex h-[min(760px,88vh)] w-[min(1180px,94vw)] flex-col overflow-hidden rounded-xl border border-border bg-background text-foreground shadow-pop outline-none"
        onKeyDown={handlePanelKeyDown}
        onKeyUp={(event) => event.stopPropagation()}
        onContextMenu={(event) => event.stopPropagation()}
      >
        <header className="flex flex-none items-center gap-2 border-b border-border px-4 py-2.5">
          <TableIcon aria-hidden="true" className="size-4 flex-none text-muted-foreground" />
          <h2 className="m-0 min-w-0 flex-1 truncate text-[14px] font-semibold" title={title}>
            {title}
          </h2>
          {stateLabel !== null && (
            <span
              role="status"
              aria-live="polite"
              className={`flex-none rounded-full px-2 py-0.5 text-[11px] leading-none ${
                saveState === "failed"
                  ? "bg-destructive/10 text-destructive"
                  : "bg-secondary text-muted-foreground"
              }`}
            >
              {stateLabel}
            </span>
          )}
          <Button
            type="button"
            variant="ghost"
            size="icon"
            title="关闭"
            aria-label="关闭"
            data-action-ui-id="canvas.table-close"
            onClick={onClose}
            className="text-muted-foreground"
          >
            <X aria-hidden="true" />
          </Button>
        </header>

        <div className="flex flex-none items-center gap-1.5 border-b border-border px-4 py-1.5">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-action-ui-id="canvas.table-add-row"
            onClick={() => onChange(tableDocumentWithRowAppended(tableDocument))}
          >
            <Plus aria-hidden="true" />
            添加行
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            data-action-ui-id="canvas.table-add-column"
            onClick={() => onChange(tableDocumentWithColumnAppended(tableDocument))}
          >
            <Plus aria-hidden="true" />
            添加列
          </Button>
          <span className="ml-auto text-[11px] text-muted-foreground">
            {rows.length} 行 · {columns.length} 列
          </span>
        </div>

        {/* P-321：冲突提示与两条显式出口（不允许"谁后写谁赢"的静默覆盖）。 */}
        {conflict && (
          <div
            role="alert"
            data-testid="canvas-table-editor-conflict"
            className="flex flex-none flex-wrap items-center gap-2 border-b border-warning/40 bg-warning/10 px-4 py-2 text-[12px] text-foreground"
          >
            <span className="min-w-0 flex-1 leading-snug">
              盘上的表格在别处被修改了，你还有未保存的改动。已保留你的版本，请选择：
            </span>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              data-action-ui-id="canvas.table-conflict-keep-local"
              onClick={onKeepLocal}
            >
              保留我的改动（覆盖盘上）
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              data-action-ui-id="canvas.table-conflict-use-server"
              onClick={onUseServer}
            >
              用盘上的版本（丢弃我的改动）
            </Button>
          </div>
        )}

        {saveError !== null && (
          <div
            role="alert"
            className="flex-none border-b border-destructive/30 bg-destructive/10 px-4 py-1.5 text-[12px] break-words text-destructive"
          >
            保存失败：{saveError}
          </div>
        )}
        {enrollWarning !== null && (
          <div
            role="status"
            className="flex-none border-b border-border bg-secondary px-4 py-1.5 text-[12px] break-words text-muted-foreground"
          >
            正文已写盘，但资产登记失败：{enrollWarning}
          </div>
        )}

        <div className="min-h-0 flex-1 overflow-auto" data-testid="canvas-table-editor-body">
          <table className="w-full border-collapse text-[12px]">
            <thead className="sticky top-0 z-10 bg-secondary">
              <tr>
                <th className="w-9 border-b border-border px-2 py-1 text-left text-[11px] font-normal text-muted-foreground">
                  #
                </th>
                {columns.map((column, columnIndex) => (
                  <th
                    key={column.id ?? `column-${columnIndex}`}
                    className="min-w-[160px] border-b border-border px-1 py-1 text-left font-medium"
                  >
                    <div className="flex items-center gap-0.5">
                      <input
                        value={column.title ?? ""}
                        aria-label={`第 ${columnIndex + 1} 列标题`}
                        onChange={(event) =>
                          onChange(
                            tableDocumentWithColumnTitle(tableDocument, columnIndex, event.target.value),
                          )
                        }
                        className="min-w-0 flex-1 rounded-sm border-0 bg-transparent px-1.5 py-0.5 text-[12px] font-medium outline-none focus-visible:ring-1 focus-visible:ring-ring"
                      />
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        title="删除列"
                        aria-label={`删除第 ${columnIndex + 1} 列`}
                        className="size-6 text-muted-foreground hover:text-destructive"
                        onClick={() => onChange(tableDocumentWithColumnRemoved(tableDocument, columnIndex))}
                      >
                        <Trash2 aria-hidden="true" className="size-3.5" />
                      </Button>
                    </div>
                  </th>
                ))}
                <th className="w-9 border-b border-border" aria-hidden="true" />
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr>
                  <td
                    colSpan={Math.max(1, columns.length) + 2}
                    className="px-3 py-10 text-center text-[12px] text-muted-foreground"
                    data-testid="canvas-table-editor-no-rows"
                  >
                    暂无数据 — 点上方「添加行」加一行
                  </td>
                </tr>
              )}
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex} className="hover:bg-secondary/60">
                  <td className="border-b border-border/60 px-2 py-0 text-[11px] text-muted-foreground">
                    {rowIndex + 1}
                  </td>
                  {columns.map((column, columnIndex) => (
                    <td
                      key={column.id ?? `column-${columnIndex}`}
                      className="border-b border-border/60 p-0"
                    >
                      <input
                        type={column.type === TABLE_NUMBER_COLUMN_TYPE ? "number" : "text"}
                        value={cellTextOf(row, column, columnIndex)}
                        aria-label={`${column.title ?? `第 ${columnIndex + 1} 列`} 第 ${rowIndex + 1} 行`}
                        onChange={(event) =>
                          onChange(
                            tableDocumentWithCell(
                              tableDocument,
                              rowIndex,
                              columnIndex,
                              event.target.value,
                            ),
                          )
                        }
                        className="h-8 w-full rounded-none border-0 bg-transparent px-2 text-[12px] outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
                      />
                    </td>
                  ))}
                  <td className="border-b border-border/60 px-1 text-right">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      title="删除行"
                      aria-label={`删除第 ${rowIndex + 1} 行`}
                      className="size-6 text-muted-foreground hover:text-destructive"
                      onClick={() => onChange(tableDocumentWithRowRemoved(tableDocument, rowIndex))}
                    >
                      <Trash2 aria-hidden="true" className="size-3.5" />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>,
    document.body,
  );
}
