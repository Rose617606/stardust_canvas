/** 编辑浮层家族的三件公共件：保存状态胶囊（TextSaveStatus）、Escape 关闭监听
 * （useEscapeClose）与旧的全屏壳本体（FullscreenShell）。
 *
 * 壳本体当前没有生产消费者。文本编辑窗改由 ui/dialog 的居中
 * 对话框承载（见 `editor/TextFullscreen.tsx`），全屏铺满的形态不再使用；本文件
 * 仍保留，是因为另两件还活着——保存状态胶囊被文本编辑窗消费，Escape 监听被
 * 表格编辑窗消费，壳本体只被两份专测引用。将来把这两件搬走时，壳可以一并删除。
 *
 * 浮层与画布之间的隔离分三层，各管一段：
 *
 * - 指针：整棵子树经 createPortal 挂到 document.body 下，画布收不到浮层上的指针事件；
 * - 键盘：根节点吞掉 keyDown/keyUp 的传播（Escape 例外，见下），
 *   useCanvasShortcutGuard 在捕获阶段拦 Delete/Backspace，避免焦点落在浮层上时
 *   把背后的画布节点删掉或触发浏览器后退；
 * - 右键：contextmenu 不冒泡，画布的右键菜单不会在浮层上弹出来。
 *
 * Escape 有一条教训：根节点早先对所有键都不放行，而关闭监听挂在 document 冒泡
 * 阶段，两者一夹，编辑时按 Escape 既关不掉也不落盘（最容易丢字的一格）。现在
 * Escape 放行，统一交给 useEscapeClose；其余键照旧吞掉。
 *
 * 保存胶囊有两个输入：草稿保存态与版本保存态。版本保存进行中时，胶囊立即显示
 * 「正在保存版本…」，压过草稿三档，也不走草稿那 400ms 的防闪烁——那是用户刚点
 * 了保存按钮、需要立刻看到反馈的一格。
 */

import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { findFocusableElements, useDialogFocusTrap } from "@/lib/useDialogFocusTrap";
import { cn } from "@/lib/utils";
import { CANVAS_CHROME_ATTRIBUTE, FULLSCREEN_EDITOR_CLASS } from "./constants";
import type { DraftSaveStatus } from "./useDebouncedDraftSave";
import { useCanvasShortcutGuard } from "./useCanvasShortcutGuard";
import { TEXT_VERSION_SAVING_STATUS } from "../versions/textVersionConstants";

/** 草稿「保存中」提示的防闪烁时长：状态持续满这么久才让胶囊出现。 */
const SAVING_HINT_DELAY_MS = 400;
/** 草稿「已保存」提示的自隐时长。 */
const SAVED_HINT_LINGER_MS = 1500;

const ESCAPE_KEY = "Escape";

/** 胶囊三个可见态的文案；键同时是可见态的名字。 */
const DRAFT_STATUS_LABELS = {
  saving: "正在保存…",
  saved: "已保存",
  failed: "保存失败",
} as const;

type VisibleStatus = keyof typeof DRAFT_STATUS_LABELS | null;
type TimerHandle = ReturnType<typeof setTimeout>;

const PILL_NEUTRAL_TONE = "bg-secondary text-muted-foreground";
const PILL_TONE_BY_STATUS: Record<keyof typeof DRAFT_STATUS_LABELS, string> = {
  saving: PILL_NEUTRAL_TONE,
  failed: "bg-destructive/10 text-destructive",
  saved: "bg-success/10 text-success",
};

const SAVE_STATUS_PILL_CLASS =
  "mr-1.5 flex-none rounded-full px-2 py-0.5 text-[11px] leading-none";
const SAVE_STATUS_UI_ID = "canvas-text-save-status";

// ── 可见态状态机 ─────────────────────────────────────────────────────
//
// 输入只有两个：草稿保存态与版本保存标志。先把输入折叠成一个状态键，
// 再按状态查一张执行表；effect 只负责「查表 → 执行」，不写任何分支语义。
// 每个执行体返回自己的卸载函数（挂过计时器的那几格负责清掉它）。

/** 版本保存态是独立的一格：它压过草稿三档，不参与草稿状态切换。 */
const VERSION_SAVING_STATE = "version-saving" as const;

type StatusKey = DraftSaveStatus | typeof VERSION_SAVING_STATE;

/** 执行体拿到的上下文；全部是「读/写这一格状态」的最小口子。 */
interface StatusMachineContext {
  readonly savingSeen: boolean;
  readonly rememberSavingSeen: (seen: boolean) => void;
  readonly show: (status: VisibleStatus) => void;
}

type StatusExecutor = (context: StatusMachineContext) => () => void;

const NO_CLEANUP: () => void = () => {};

/** 版本保存：清掉草稿可见态，立即让位给版本文案；无计时器。 */
function runVersionSavingState(context: StatusMachineContext): () => void {
  context.rememberSavingSeen(false);
  context.show(null);
  return NO_CLEANUP;
}

/** 草稿保存中：先安静，持续满防闪烁时长后才现身；计时器负责记「看见过 saving」。 */
function runSavingState(context: StatusMachineContext): () => void {
  context.show(null);
  const hintTimer: TimerHandle = setTimeout(() => {
    context.rememberSavingSeen(true);
    context.show("saving");
  }, SAVING_HINT_DELAY_MS);
  return () => clearTimeout(hintTimer);
}

/** 草稿失败：立即显示，无计时器。 */
function runFailedState(context: StatusMachineContext): () => void {
  context.rememberSavingSeen(false);
  context.show("failed");
  return NO_CLEANUP;
}

/** 草稿已保存：只有见过 saving 才显示「已保存」，并在自隐时长后消失。 */
function runSavedState(context: StatusMachineContext): () => void {
  if (!context.savingSeen) {
    return runQuietState(context);
  }
  context.rememberSavingSeen(false);
  context.show("saved");
  const lingerTimer: TimerHandle = setTimeout(() => {
    context.show(null);
  }, SAVED_HINT_LINGER_MS);
  return () => clearTimeout(lingerTimer);
}

/** 空档：草稿空闲，或「已保存」但从未显示过保存中——什么都不显示。 */
function runQuietState(context: StatusMachineContext): () => void {
  context.rememberSavingSeen(false);
  context.show(null);
  return NO_CLEANUP;
}

const STATE_EXECUTORS: Record<StatusKey, StatusExecutor> = {
  [VERSION_SAVING_STATE]: runVersionSavingState,
  idle: runQuietState,
  saving: runSavingState,
  saved: runSavedState,
  failed: runFailedState,
};

/** 胶囊文字：版本保存态压过草稿三档；草稿可见态为空就不显示。 */
function labelFor(versionSaving: boolean, visible: VisibleStatus): string | null {
  if (versionSaving) return TEXT_VERSION_SAVING_STATUS;
  return visible === null ? null : DRAFT_STATUS_LABELS[visible];
}

/** 胶囊配色：版本保存与空态都走中性灰档；失败红、已保存绿，保存中也是中性灰。 */
function toneFor(versionSaving: boolean, visible: VisibleStatus): string {
  if (versionSaving || visible === null) return PILL_NEUTRAL_TONE;
  return PILL_TONE_BY_STATUS[visible];
}

/** 保存状态胶囊。
 *
 * 状态机有三档可见态与两条时长规则：saving 要持续 400ms 才显示（防闪烁），
 * saved 只在「刚显示过 saving」之后出现、并自己隐去（1500ms）；failed 立即显示。
 * 版本保存态（versionSaving）是最高优先档：清掉草稿可见态、立即显示版本文案。
 */
export function TextSaveStatus({
  draftStatus,
  versionSaving = false,
}: {
  draftStatus: DraftSaveStatus;
  versionSaving?: boolean;
}) {
  const [visibleStatus, setVisibleStatus] = useState<VisibleStatus>(null);
  const savingSeenRef = useRef(false);

  const statusKey: StatusKey = versionSaving ? VERSION_SAVING_STATE : draftStatus;

  useEffect(() => {
    const executor = STATE_EXECUTORS[statusKey];
    return executor({
      savingSeen: savingSeenRef.current,
      rememberSavingSeen: (seen) => {
        savingSeenRef.current = seen;
      },
      show: setVisibleStatus,
    });
  }, [statusKey]);

  const label = labelFor(versionSaving, visibleStatus);
  if (label === null) return null;
  return (
    <div
      data-action-ui-id={SAVE_STATUS_UI_ID}
      role="status"
      aria-live="polite"
      className={cn(SAVE_STATUS_PILL_CLASS, toneFor(versionSaving, visibleStatus))}
    >
      {label}
    </div>
  );
}

// ── document 监听注册器 ──────────────────────────────────────────────
//
// 监听的三要素（事件名、处理器、阶段）收进一个注册结构；挂与拆共用同一份
// 数据，避免「挂的时候写一遍、拆的时候再抄一遍」抄错阶段。

interface DocumentBinding {
  readonly eventName: "keydown";
  readonly capture: boolean;
}

type NativeKeyHandler = (event: KeyboardEvent) => void;

const ESCAPE_BINDING: DocumentBinding = { eventName: "keydown", capture: false };

/** 按注册项挂一条监听；返回只拆这一对的卸载函数。 */
function mountDocumentBinding(binding: DocumentBinding, handler: NativeKeyHandler): () => void {
  const { eventName, capture } = binding;
  document.addEventListener(eventName, handler, capture);
  return () => {
    document.removeEventListener(eventName, handler, capture);
  };
}

/** Escape 的前置判据：键名匹配、且没有内层浮层先消费。 */
function isOpenEscape(event: KeyboardEvent): boolean {
  if (event.key !== ESCAPE_KEY) return false;
  return event.defaultPrevented === false;
}

/** 关闭前收口传播：Escape 不再冒到画布/宿主热键。 */
function swallowEscape(event: KeyboardEvent): void {
  event.cancelBubble = true;
}

/** Escape 关闭：document 冒泡阶段接住 Escape，吞掉并关闭。
 *
 * 已被内层浮层消费过的 Escape（defaultPrevented）不再接手，否则会把宿主一层
 * 也一并关掉；enabled 为假时不注册任何监听。
 */
export function useEscapeClose(onClose: () => void, enabled = true): void {
  const listening = Boolean(enabled);
  useEffect(() => {
    if (!listening) return undefined;
    const handleEscape = (event: KeyboardEvent): void => {
      if (!isOpenEscape(event)) return;
      swallowEscape(event);
      onClose();
    };
    return mountDocumentBinding(ESCAPE_BINDING, handleEscape);
  }, [listening, onClose]);
}

/** 壳的初始焦点策略：正文区里第一个可聚焦元素；没有就退回默认（对话框本身）。 */
function useShellFocusTrap(contentRef: RefObject<HTMLDivElement | null>) {
  return useDialogFocusTrap({
    initialFocus: () => {
      const content = contentRef.current;
      if (content === null) return null;
      return findFocusableElements(content)[0] ?? null;
    },
  });
}

/** 除 Escape 外的键都在本层停住：画布不该看见浮层里的击键。 */
function keepNonEscapeKeysInside(event: React.KeyboardEvent<HTMLDivElement>): void {
  if (event.key !== ESCAPE_KEY) event.stopPropagation();
}

function stopEventPropagation(event: React.SyntheticEvent): void {
  if (!event.isPropagationStopped()) event.stopPropagation();
}

// ── 布局 ─────────────────────────────────────────────────────────────

const SHELL_ROOT_CLASS = "flex flex-col bg-background text-foreground";
const SHELL_HEADER_CLASS = "flex flex-none items-center gap-2 border-b border-border px-3 py-2";
const SHELL_HEADER_LEFT_CLASS = "flex min-w-0 flex-1 items-center";
const SHELL_HEADER_ACTIONS_CLASS = "flex flex-none items-center gap-1";
const SHELL_CLOSE_BUTTON_CLASS = "text-muted-foreground";
const SHELL_BODY_ROW_CLASS = "relative flex min-h-0 flex-1";
const SHELL_SCROLL_OWNED_CLASS = "h-full min-w-0 flex-1 overflow-hidden py-0 pr-0 pl-8";
const SHELL_SCROLL_HOSTED_CLASS = "h-full flex-1 overflow-y-auto px-8 py-4";
const CHROME_MARKER = { [CANVAS_CHROME_ATTRIBUTE]: "true" } as const;

interface ShellHeaderProps {
  headerLeft?: ReactNode;
  saveStatus?: ReactNode;
  toolbarActions?: ReactNode;
  hideClose: boolean;
  onClose: () => void;
}

/** 标题栏：左扩展位、保存胶囊、工具条动作与关闭钮。 */
function ShellHeader({ headerLeft, saveStatus, toolbarActions, hideClose, onClose }: ShellHeaderProps) {
  return (
    <div className={SHELL_HEADER_CLASS}>
      <div className={SHELL_HEADER_LEFT_CLASS}>{headerLeft}</div>
      {saveStatus}
      <div className={SHELL_HEADER_ACTIONS_CLASS}>
        {toolbarActions}
        {hideClose ? null : (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            title="关闭"
            onClick={onClose}
            data-action-ui-id="canvas-text-close"
            className={SHELL_CLOSE_BUTTON_CLASS}
          >
            <X aria-hidden="true" />
          </Button>
        )}
      </div>
    </div>
  );
}

interface ShellBodyProps {
  contentRef: RefObject<HTMLDivElement | null>;
  editorOwnsScroll: boolean;
  children: ReactNode;
}

/** 正文区：外壳给滚动条，或把滚动交给编辑器自己（editorOwnsScroll）。 */
function ShellBody({ contentRef, editorOwnsScroll, children }: ShellBodyProps) {
  return (
    <div className={SHELL_BODY_ROW_CLASS}>
      <div
        ref={contentRef}
        className={editorOwnsScroll ? SHELL_SCROLL_OWNED_CLASS : SHELL_SCROLL_HOSTED_CLASS}
        data-diff-scroll-root="true"
      >
        {children}
      </div>
    </div>
  );
}

export interface FullscreenShellProps {
  /** 标题栏左侧的扩展位（冲突/版本面板的头部控件等）。 */
  headerLeft?: ReactNode;
  /** 保存状态指示（通常传 TextSaveStatus）。 */
  saveStatus?: ReactNode;
  /** 工具条动作（撤销/重做/版本等）。 */
  toolbarActions?: ReactNode;
  /** true = 不渲染右上角关闭钮。 */
  hideClose?: boolean;
  /** true = 滚动条归正文编辑器自己（如 .cm-scroller）；false = 外层给 overflow-y-auto。 */
  editorOwnsScroll?: boolean;
  onClose: () => void;
  children: ReactNode;
}

/** 全屏编辑壳：portal 到 document.body 的 role=dialog 容器。 */
export function FullscreenShell({ headerLeft, saveStatus, toolbarActions, hideClose = false, editorOwnsScroll = false, onClose, children }: FullscreenShellProps) {
  // 键盘规矩的先后：捕获期闸（Delete/Backspace）→ 冒泡期 Escape 关闭。
  useCanvasShortcutGuard(true);
  useEscapeClose(onClose);

  const contentRef = useRef<HTMLDivElement | null>(null);
  // Escape 不交给焦点陷阱：它归 document 上的 useEscapeClose，陷阱只拦 Tab。
  const { dialogRef, handleKeyDown: trapKeyDown } = useShellFocusTrap(contentRef);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>): void => {
    // 次序有语义：先本层吞键（Escape 放行），再让陷阱处理 Tab（Escape 在陷阱里也放行）。
    keepNonEscapeKeysInside(event);
    trapKeyDown(event);
  };

  return createPortal(
    <div
      ref={dialogRef}
      role="dialog"
      aria-label="文本编辑"
      tabIndex={-1}
      {...CHROME_MARKER}
      className={cn(FULLSCREEN_EDITOR_CLASS, SHELL_ROOT_CLASS)}
      onKeyDown={handleKeyDown}
      onKeyUp={stopEventPropagation}
      onContextMenu={stopEventPropagation}
    >
      <ShellHeader
        headerLeft={headerLeft}
        saveStatus={saveStatus}
        toolbarActions={toolbarActions}
        hideClose={hideClose}
        onClose={onClose}
      />
      <ShellBody contentRef={contentRef} editorOwnsScroll={editorOwnsScroll}>
        {children}
      </ShellBody>
    </div>,
    document.body,
  );
}
