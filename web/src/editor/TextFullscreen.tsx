/** 文本编辑窗：一个居中对话框（宽 min(720px, 视口-2rem)，高 min(70vh, 560px)）。
 *
 * 进入编辑窗有三个入口：双击卡体、空态里的「自己编写内容」、选中浮条上的
 * 「编辑文本」。三个入口只是开法不同，开出的窗、编辑器、工具条与版本面板完全
 * 一致。组件名复用 TextFullscreen / SourceTextFullscreen——历史注释与测试都以
 * 这两个名字作锚，改名会把锚全打断。
 *
 * 这个文件真正细的一格是「关窗时要不要落盘」：
 *
 *   decideFullscreenCloseAction({ userEdited, externalUpdatedWhileEditing })
 *     ├─ 没产生编辑              → close-without-save   一个字都不写
 *     ├─ 编辑期间外部改过文稿    → show-conflict        交冲突解决（本仓未接）
 *     └─ 其余                    → flush-and-close      先把防抖里的字冲出去再关
 *
 * show-conflict 这一格当前进不去：外部修订同步与冲突解决界面都没接，判定输入
 * 恒为 false。保留这一支是为了让关闭决策三态齐全，将来接上同步时不用改判定。
 *
 * 编辑器种类在首次渲染时定下来：plain-text 走 textarea，其余走 CodeMirror 源码
 * 编辑器。之后 initialMarkdown 再变也不换种类——换掉等于把用户正在编辑的现场
 * 扔掉。注意本仓没有富文本编辑器那一支：rich-markdown 也落到 CodeMirror，这是
 * 已知差异，不是遗漏。
 *
 * 版本面板的挂法：工具条上，CodeMirror 分支是〔撤销 重做〕│〔历史版本▾〕
 * 〔保存版本〕，textarea 分支只挂后两件；命名对话框由 versionPanel.dialog 挂在
 * 同一个 DialogContent 里。存版本前先 flushDraftBeforeVersionSave——把防抖窗口
 * 里的正文送到落盘口；「正在保存版本…」由保存状态胶囊的 versionSaving 档显示。
 *
 * 未接的几块：外部修订同步、选区上报、查找条、批注、版本预览 overlay。它们连着
 * 网关路由与画布广播，本仓没有这些面。
 *
 * 换壳记要：渲染层曾整体换成 shadcn Button + lucide 图标（按钮 title 与禁用逻辑
 * 跟随状态、不变），纯文本分支的 textarea 用工具类重排；分流本身（两种编辑器
 * 二选一、种类只在首帧定）与关闭决策没有动过。
 */

import { memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { Redo2, Undo2, X, type LucideIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { useTextVersionEditorPanel } from "../versions/TextVersionEditorToolbar";
import { TextVersionPanel, type VersionDocument } from "../versions/TextVersionPanel";
import { useTextDocumentDirty } from "../versions/textVersionDirty";
import type { TextVersionsClient } from "../versions/textVersionsApi";
import { CodeMirrorSourceEditor, type HistoryAvailability, type SourceEditorHandle } from "./CodeMirrorSourceEditor";
import { TextSaveStatus } from "./FullscreenShell";
import { useCanvasShortcutGuard } from "./useCanvasShortcutGuard";
import { resolveTextEditorMode } from "./textEditorMode";
import { useDebouncedDraftSave, type DraftChangeHandler, type DraftSaveStatus } from "./useDebouncedDraftSave";
import { CANVAS_CHROME_ATTRIBUTE, SOURCE_EDITOR_SURFACE_UI_ID } from "./constants";
import type { TextEditorMode } from "./constants";

// ── 关闭决策 ──────────────────────────────────────────────────────────

export type FullscreenCloseAction = "close-without-save" | "show-conflict" | "flush-and-close";

interface CloseDecisionState {
  userEdited: boolean;
  externalUpdatedWhileEditing: boolean;
}

interface CloseRule {
  readonly applies: (state: CloseDecisionState) => boolean;
  readonly action: FullscreenCloseAction;
}

/** 顺序有语义：没有编辑优先于一切；冲突次之；其余才落盘再关。 */
const CLOSE_RULES: readonly CloseRule[] = [
  { applies: (state) => !state.userEdited, action: "close-without-save" },
  { applies: (state) => state.externalUpdatedWhileEditing, action: "show-conflict" },
];

const DEFAULT_CLOSE_ACTION: FullscreenCloseAction = "flush-and-close";

export function decideFullscreenCloseAction(state: {
  userEdited: boolean;
  externalUpdatedWhileEditing: boolean;
}): FullscreenCloseAction {
  const matched = CLOSE_RULES.find((rule) => rule.applies(state));
  return matched === undefined ? DEFAULT_CLOSE_ACTION : matched.action;
}

/** 把两个判定输入喂给决策函数；调用点只关心「这一步得到哪个动作」。 */
function planCloseAction(userEdited: boolean, externalUpdatedWhileEditing: boolean): FullscreenCloseAction {
  return decideFullscreenCloseAction({ userEdited, externalUpdatedWhileEditing });
}

// ── 编辑器种类 ────────────────────────────────────────────────────────

type EditorKind = "codemirror" | "textarea";

const CODE_MIRROR_EDITOR: EditorKind = "codemirror";
const TEXTAREA_EDITOR: EditorKind = "textarea";

const EDITOR_KIND_BY_MODE: Record<TextEditorMode, EditorKind> = {
  "plain-text": TEXTAREA_EDITOR,
  "rich-markdown": CODE_MIRROR_EDITOR,
  "source-markdown": CODE_MIRROR_EDITOR,
};

// ── DOM 标记与样式常量 ────────────────────────────────────────────────

const TEXT_EDITOR_DIALOG_LABEL = "文本编辑";
const UNDO_UI_ID = "canvas-text-undo";
const REDO_UI_ID = "canvas-text-redo";
const CLOSE_UI_ID = "canvas-text-close";

const TEXT_VERSION_PANEL_DIALOG_LABEL = "版本面板";
const TEXT_VERSION_PANEL_CLOSE_LABEL = "关闭版本面板";
const TEXT_VERSION_PANEL_DOCUMENT_FALLBACK_NAME = "当前文档";
/** 版本历史触发钮的测试锚：面板关闭后焦点归还的唯一落点。 */
const VERSION_HISTORY_TRIGGER_TEST_ID = "canvas-text-version-history-trigger";
/** 路径分段符：版本键恒用正斜杠，显示名兼容反斜杠（宿主可能给 Windows 路径）。 */
const PATH_SEGMENT_SEPARATOR = /[\\/]/u;

/** 面板文档选择器的显示名：取路径 basename，不引入新数据源。 */
function documentDisplayNameOf(path: string): string {
  const segments = path.split(PATH_SEGMENT_SEPARATOR).filter((segment) => segment.length > 0);
  return segments.at(-1) ?? TEXT_VERSION_PANEL_DOCUMENT_FALLBACK_NAME;
}

const EDITOR_DIALOG_CLASS =
  "flex h-[min(70vh,560px)] w-[min(720px,calc(100vw-2rem))] max-w-none flex-col gap-0 overflow-hidden p-0";
const DIALOG_HEADER_CLASS = "flex flex-none items-center gap-2 border-b border-border px-3 py-2";
const DIALOG_HEADER_SPACER_CLASS = "min-w-0 flex-1";
const DIALOG_HEADER_ACTIONS_CLASS = "flex flex-none items-center gap-1";
const DIALOG_BODY_CLASS = "relative flex min-h-0 flex-1";
const BODY_FRAME_CLASS = "h-full min-w-0 flex-1 overflow-hidden py-0 pr-0 pl-8";
const BODY_SURFACE_CLASS = "h-full min-h-0 w-full";
const TOOLBAR_DIVIDER_CLASS = "mx-1 h-4 w-px bg-border";
const GHOST_ICON_CLASS = "text-muted-foreground";
/** 面板对话框与编辑器同几何：面板自己管滚动，对话框只当框。 */
const VERSION_PANEL_DIALOG_CLASS =
  "flex h-[min(70vh,560px)] w-[min(720px,calc(100vw-2rem))] max-w-none flex-col gap-0 overflow-hidden p-0";
const VERSION_PANEL_CLOSE_CLASS = "absolute top-2 right-2 size-7 text-muted-foreground";
const PLAIN_EDITOR_CLASS =
  "box-border h-full w-full resize-none border-0 bg-transparent py-4 pr-8 font-sans text-[14px] leading-[1.4286] text-foreground caret-accent outline-none whitespace-pre-wrap break-words";
const CHROME_MARKER = { [CANVAS_CHROME_ATTRIBUTE]: "true" } as const;

// ── 小部件 ───────────────────────────────────────────────────────────

/** 撤销/重做与版本两件钮之间那道发丝竖线。 */
function ToolbarDivider() {
  return <div aria-hidden="true" className={TOOLBAR_DIVIDER_CLASS} />;
}

interface HistoryActionSpec {
  readonly label: string;
  readonly uiId: string;
  readonly icon: LucideIcon;
  readonly isAvailable: (availability: HistoryAvailability) => boolean;
  readonly invoke: (editor: SourceEditorHandle) => void;
}

/** 历史两件钮的动作表；顺序即渲染顺序（撤销在前）。 */
const HISTORY_ACTIONS: readonly HistoryActionSpec[] = [
  {
    label: "撤销",
    uiId: UNDO_UI_ID,
    icon: Undo2,
    isAvailable: (availability) => availability.canUndo,
    invoke: (editor) => {
      editor.undo();
    },
  },
  {
    label: "重做",
    uiId: REDO_UI_ID,
    icon: Redo2,
    isAvailable: (availability) => availability.canRedo,
    invoke: (editor) => {
      editor.redo();
    },
  },
];

/** 一次历史动作的完整执行：焦点先回编辑面，再跑表里记录的动作。 */
function runHistoryAction(
  editorRef: RefObject<SourceEditorHandle | null>,
  action: HistoryActionSpec,
): void {
  editorRef.current?.focus();
  const targetEditor = editorRef.current;
  if (targetEditor !== null) action.invoke(targetEditor);
}

/** 撤销/重做两个按钮：按钮文字、标记、可用判据与执行体全部来自动作表。 */
function HistoryActionButtons({
  editorRef,
  availability,
}: {
  editorRef: RefObject<SourceEditorHandle | null>;
  availability: HistoryAvailability;
}) {
  return (
    <>
      {HISTORY_ACTIONS.map((action) => {
        const Icon = action.icon;
        return (
          <Button
            key={action.uiId}
            type="button"
            variant="ghost"
            size="sm"
            title={action.label}
            disabled={!action.isAvailable(availability)}
            data-action-ui-id={action.uiId}
            onClick={() => runHistoryAction(editorRef, action)}
          >
            <Icon aria-hidden="true" />
            {action.label}
          </Button>
        );
      })}
    </>
  );
}

/** 工具条组装：CodeMirror 挂历史两件，textarea 只挂版本两件。 */
function EditorToolbar({
  isCodeMirror,
  editorRef,
  availability,
  versionButtons,
}: {
  isCodeMirror: boolean;
  editorRef: RefObject<SourceEditorHandle | null>;
  availability: HistoryAvailability;
  versionButtons: ReactNode;
}) {
  if (!isCodeMirror) return <>{versionButtons}</>;
  const hasVersions = Boolean(versionButtons);
  return (
    <>
      <HistoryActionButtons editorRef={editorRef} availability={availability} />
      {hasVersions ? <ToolbarDivider /> : null}
      {versionButtons}
    </>
  );
}

interface EditorDialogHeaderProps {
  draftStatus: DraftSaveStatus;
  versionSaving: boolean;
  toolbarActions: ReactNode;
  onClose: () => void;
}

/** 对话框头部：保存胶囊、工具条动作与关闭钮。 */
function EditorDialogHeader({ draftStatus, versionSaving, toolbarActions, onClose }: EditorDialogHeaderProps) {
  return (
    <div className={DIALOG_HEADER_CLASS}>
      <div className={DIALOG_HEADER_SPACER_CLASS} />
      <TextSaveStatus draftStatus={draftStatus} versionSaving={versionSaving} />
      <div className={DIALOG_HEADER_ACTIONS_CLASS}>
        {toolbarActions}
        <Button
          type="button"
          variant="ghost"
          size="icon"
          title="关闭"
          onClick={onClose}
          data-action-ui-id={CLOSE_UI_ID}
          className={GHOST_ICON_CLASS}
        >
          <X aria-hidden="true" />
        </Button>
      </div>
    </div>
  );
}

interface EditorSurfaceProps {
  isCodeMirror: boolean;
  initialMarkdown: string;
  codeMirrorRef: RefObject<SourceEditorHandle | null>;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  onDocumentChange: (readValue: () => string) => void;
  onInput: (event: React.FormEvent<HTMLTextAreaElement>) => void;
  onHistoryAvailabilityChange: (next: HistoryAvailability) => void;
}

/** 正文区：CodeMirror 与 textarea 二选一，几何与旧壳逐类一致。 */
function EditorSurface(props: EditorSurfaceProps) {
  return (
    <div className={DIALOG_BODY_CLASS}>
      {/* 左侧 32px 是给 CodeMirror 的静态栏距；data-diff-scroll-root 是 diff 滚动根的语义钩子。 */}
      <div className={BODY_FRAME_CLASS} data-diff-scroll-root="true">
        <div className={BODY_SURFACE_CLASS} data-action-ui-id={SOURCE_EDITOR_SURFACE_UI_ID}>
          {props.isCodeMirror ? (
            <CodeMirrorSourceEditor
              ref={props.codeMirrorRef}
              initialValue={props.initialMarkdown}
              onDocumentChange={props.onDocumentChange}
              onHistoryAvailabilityChange={props.onHistoryAvailabilityChange}
            />
          ) : (
            // 纯文本编辑面：透明底、无边框；排版与 CodeMirror 支逐档对齐
            // （字号 14px / 行高 1.4286 / 内边距的右与下在工具类里，左 0 由外层 pl-8 留位）。
            // box-border 是历史真机抓过的必需项：本仓刻意不引 preflight，textarea 的
            // UA 出厂 box-sizing 是 content-box，h-full + py-4 会高出容器 32px 并被祖先
            // 的 overflow-hidden 裁掉，长文滚到底时最后一行够不到。全局
            // base 层已补 border-box，这一条由必需转为冗余保留（类名不动）。
            <textarea
              ref={props.textareaRef}
              defaultValue={props.initialMarkdown}
              onInput={props.onInput}
              spellCheck={false}
              className={PLAIN_EDITOR_CLASS}
            />
          )}
        </div>
      </div>
    </div>
  );
}

// ── 行为钩子 ─────────────────────────────────────────────────────────

/** 正文读写口：关闭决策与版本保存都经由它取「当前编辑器里的正文」。 */
function useCurrentValueAccess(
  editorKind: EditorKind,
  initialMarkdown: string,
  codeMirrorRef: RefObject<SourceEditorHandle | null>,
  textareaRef: RefObject<HTMLTextAreaElement | null>,
) {
  const isCodeMirror = editorKind === CODE_MIRROR_EDITOR;

  const readCurrentValue = useCallback((): string => {
    if (isCodeMirror) return codeMirrorRef.current?.getValue() ?? initialMarkdown;
    return textareaRef.current?.value ?? initialMarkdown;
  }, [codeMirrorRef, initialMarkdown, isCodeMirror, textareaRef]);

  const focusCurrentEditor = useCallback((): void => {
    const focusTarget = isCodeMirror ? codeMirrorRef.current : textareaRef.current;
    focusTarget?.focus();
  }, [codeMirrorRef, isCodeMirror, textareaRef]);

  return { isCodeMirror, readCurrentValue, focusCurrentEditor };
}

/** 编辑信号的三步动作表；顺序即执行顺序（先记「改过」、再记脏、最后排队落盘）。 */
interface EditSignalContext {
  readonly userEditedRef: RefObject<boolean>;
  readonly markDirty: () => void;
  readonly scheduleDraftSaveFrom: (readContent: () => string) => void;
  readonly readValue: () => string;
}

type EditSignalStep = (context: EditSignalContext) => void;

const EDIT_SIGNAL_STEPS: readonly EditSignalStep[] = [
  (context) => {
    context.userEditedRef.current = true;
  },
  (context) => {
    context.markDirty();
  },
  (context) => {
    context.scheduleDraftSaveFrom(context.readValue);
  },
];

function useDocumentEditSignal(
  userEditedRef: RefObject<boolean>,
  markDirty: () => void,
  scheduleDraftSaveFrom: (readContent: () => string) => void,
) {
  return useCallback(
    (readValue: () => string): void => {
      const context: EditSignalContext = { userEditedRef, markDirty, scheduleDraftSaveFrom, readValue };
      EDIT_SIGNAL_STEPS.forEach((step) => step(context));
    },
    [markDirty, scheduleDraftSaveFrom, userEditedRef],
  );
}

const NO_HISTORY: HistoryAvailability = { canUndo: false, canRedo: false };

/** 编辑器的历史可用性账本；值没变时保持原对象，避免无谓重渲染。 */
function useHistoryAvailability() {
  const [availability, setAvailability] = useState<HistoryAvailability>(NO_HISTORY);
  const update = useCallback((next: HistoryAvailability): void => {
    setAvailability((current) =>
      current.canUndo === next.canUndo && current.canRedo === next.canRedo ? current : next,
    );
  }, []);
  return [availability, update] as const;
}

/** 挂上后把焦点放进编辑面：第一下敲字不该掉到画布上。 */
function useFocusOnMount(focusEditor: () => void): void {
  useEffect(() => {
    const frame = requestAnimationFrame(focusEditor);
    return () => cancelAnimationFrame(frame);
  }, [focusEditor]);
}

/** 一次性关闭闸：先占位者执行关闭，后来者一律当无事发生。 */
interface ClosureGate {
  spent: boolean;
}

function claimClosure(gate: ClosureGate): boolean {
  if (gate.spent) return false;
  gate.spent = true;
  return true;
}

/** 关闭动作的执行上下文：三种决策各自只取自己需要的那几件。 */
interface CloseExecutionContext {
  readonly finalize: (markdown?: string) => void;
  readonly primeDraft: () => void;
  readonly flushThenFinalize: () => void;
}

type CloseExecutor = (context: CloseExecutionContext) => void;

/** 关闭动作表：每个决策只做自己那一格；「先记最新正文」的内嵌次序收在执行体里。 */
const CLOSE_EXECUTORS: Record<FullscreenCloseAction, CloseExecutor> = {
  "close-without-save": (context) => {
    context.finalize();
  },
  "show-conflict": (context) => {
    // 冲突解决面未接：先把最新正文记进防抖口，然后停住。
    context.primeDraft();
  },
  "flush-and-close": (context) => {
    context.primeDraft();
    context.flushThenFinalize();
  },
};

/** 关窗序列：按关闭决策三态决定「直接关 / 冲突不关 / 先冲防抖再关」，并保证只关一次。 */
function useCloseSequence(params: {
  onClose: (markdown?: string) => void;
  onDraftChange: DraftChangeHandler | undefined;
  userEditedRef: RefObject<boolean>;
  externalUpdateRef: RefObject<boolean>;
  readCurrentValue: () => string;
  setLatestDraft: (content: string) => void;
  flushDraftSave: () => string;
}) {
  const { onClose, onDraftChange, userEditedRef, externalUpdateRef, readCurrentValue, setLatestDraft, flushDraftSave } = params;
  const gateRef = useRef<ClosureGate>({ spent: false });

  const finalizeClose = useCallback(
    (markdown?: string): void => {
      if (!claimClosure(gateRef.current)) return;
      onClose(markdown);
    },
    [onClose],
  );

  const handleClose = useCallback((): void => {
    if (gateRef.current.spent) return;
    const action = planCloseAction(userEditedRef.current, externalUpdateRef.current);
    CLOSE_EXECUTORS[action]({
      finalize: finalizeClose,
      primeDraft: () => setLatestDraft(readCurrentValue()),
      flushThenFinalize: () => {
        const pendingMarkdown = flushDraftSave();
        // 有落盘口时正文已交给它，onClose 不再重复带一份。
        finalizeClose(onDraftChange ? undefined : pendingMarkdown);
      },
    });
  }, [finalizeClose, flushDraftSave, onDraftChange, readCurrentValue, setLatestDraft, userEditedRef, externalUpdateRef]);

  const handleOpenChange = useCallback(
    (open: boolean): void => {
      if (!open) handleClose();
    },
    [handleClose],
  );

  return { handleClose, handleOpenChange };
}

/** 除 Escape 外的键都在本层停住；Escape 放行给 Radix 的 dismiss 链。 */
function keepNonEscapeKeysInside(event: React.KeyboardEvent<HTMLDivElement>): void {
  if (event.key !== "Escape") event.stopPropagation();
}

function stopEventPropagation(event: React.SyntheticEvent): void {
  if (!event.isPropagationStopped()) event.stopPropagation();
}

// ── 组件 ─────────────────────────────────────────────────────────────

export interface SourceTextFullscreenProps {
  /** 进编辑态那一刻的正文（CodeMirror 的初值；此后外部改动走 setValue）。 */
  initialMarkdown: string;
  /** 关闭时回调。**只在没有 onDraftChange 时**才带正文。 */
  onClose: (markdown?: string) => void;
  /** 落盘（TextNode 传的是 persistMarkdownDraft）。不给就退回「关的时候一次写」。 */
  onDraftChange?: DraftChangeHandler;
  /** codemirror = CodeMirror 源码编辑器；textarea = 纯文本分支（.txt）。 */
  editorKind: "codemirror" | "textarea";
  /** 版本键的边界拼法（documentPath）——没给就没有版本面。 */
  documentPath?: string;
  /** 存版本体里的节点身份（sourceNodeId）。 */
  nodeId?: string;
  /** 注入用（测试给替身）；缺省由版本钩子按网关基址自建。 */
  versionClient?: TextVersionsClient;
}

export function SourceTextFullscreen({ initialMarkdown, onClose, onDraftChange, editorKind, documentPath, nodeId, versionClient }: SourceTextFullscreenProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const codeMirrorRef = useRef<SourceEditorHandle | null>(null);
  const userEditedRef = useRef(false);
  // 外部修订同步没接：这一格永远是 false。保留判定输入，关闭决策保持三出口。
  const externalUpdateRef = useRef(false);

  // 画布快捷键闸：捕获期吞 Delete/Backspace，焦点不在编辑面时按一下不会删掉背后节点。
  useCanvasShortcutGuard(true);

  const draftSave = useDebouncedDraftSave(initialMarkdown, onDraftChange);
  const { setLatestDraft, scheduleDraftSaveFrom, flushDraftSave, flushDraftSaveAsync } = draftSave;

  // 编辑器自己的脏值账本：编辑 markDirty、存版本 clearDirty；版本面吃这一格。
  const documentDirty = useTextDocumentDirty();
  const markDirty = documentDirty.markDirty;

  const { isCodeMirror, readCurrentValue, focusCurrentEditor } = useCurrentValueAccess(editorKind, initialMarkdown, codeMirrorRef, textareaRef);

  const handleDocumentChange = useDocumentEditSignal(userEditedRef, markDirty, scheduleDraftSaveFrom);

  const handleInput = useCallback(
    (event: React.FormEvent<HTMLTextAreaElement>): void => {
      const field = event.currentTarget;
      handleDocumentChange(() => field.value);
    },
    [handleDocumentChange],
  );

  const [sourceHistory, updateSourceHistory] = useHistoryAvailability();

  useFocusOnMount(focusCurrentEditor);

  const { handleClose, handleOpenChange } = useCloseSequence({ onClose, onDraftChange, userEditedRef, externalUpdateRef, readCurrentValue, setLatestDraft, flushDraftSave });

  // 存版本前：先冲「当前编辑器里的正文」而不是最后一次防抖的值，再等写落地。
  const flushDraftBeforeVersionSave = useCallback(async (): Promise<void> => {
    setLatestDraft(readCurrentValue());
    const flushing = flushDraftSaveAsync();
    await flushing;
  }, [flushDraftSaveAsync, readCurrentValue, setLatestDraft]);

  // 完整版本面板的开关：只有历史下拉里的「打开版本面板」动作能把它打开。
  const [versionPanelOpen, setVersionPanelOpen] = useState(false);

  // 版本面板接线：path/nodeId 由宿主给；无 path ⇒ 面板整体不出现。
  const versionPanel = useTextVersionEditorPanel({
    client: versionClient,
    dirty: documentDirty,
    getContent: readCurrentValue,
    flushBeforeSave: flushDraftBeforeVersionSave,
    nodeId, path: documentPath,
    onOpenVersionPanel: () => setVersionPanelOpen(true),
  });

  // 面板的文档清单只有当前这一份：显示名取 path 的 basename，版本键仍用原 path。
  // 缺 nodeId 时不伪造身份（面板照实呈现空清单），不拿空串去查正文。
  const versionPanelDocuments = useMemo<VersionDocument[]>(() => {
    if (!documentPath || !nodeId) return [];
    return [{ nodeId, name: documentDisplayNameOf(documentPath), path: documentPath }];
  }, [documentPath, nodeId]);

  return (
    // Root 受控 open 恒真：挂载即开窗，关＝宿主把本组件卸下；三条 dismiss 路与 ✕
    // 钮都汇进同一条 handleClose（见 handleOpenChange）。
    <Dialog open onOpenChange={handleOpenChange}>
      <DialogContent
        {...CHROME_MARKER}
        aria-label={TEXT_EDITOR_DIALOG_LABEL}
        className={EDITOR_DIALOG_CLASS}
        // 初始焦点归编辑面（下面 rAF 效果执行）：不让 FocusScope 把开窗焦点抢给
        // 工具条第一颗钮（撤销）。
        onOpenAutoFocus={(event) => event.preventDefault()}
        onKeyDown={keepNonEscapeKeysInside}
        onKeyUp={stopEventPropagation}
        onContextMenu={stopEventPropagation}
      >
        <EditorDialogHeader
          draftStatus={draftSave.status}
          versionSaving={versionPanel.versionSaving}
          onClose={handleClose}
          toolbarActions={
            <EditorToolbar
              isCodeMirror={isCodeMirror}
              editorRef={codeMirrorRef}
              availability={sourceHistory}
              versionButtons={versionPanel.toolbarButtons}
            />
          }
        />
        <EditorSurface
          isCodeMirror={isCodeMirror}
          initialMarkdown={initialMarkdown}
          codeMirrorRef={codeMirrorRef}
          textareaRef={textareaRef}
          onDocumentChange={handleDocumentChange}
          onInput={handleInput}
          onHistoryAvailabilityChange={updateSourceHistory}
        />
        {/* 命名对话框挂在同一个 DialogContent 里；Radix 自己走 Portal，这里的挂位
            只定「同一棵 React 树」，不定 DOM 位置。 */}
        {versionPanel.dialog}
        {/* 完整版本面板：从历史下拉的「打开版本面板」进入。嵌套 Dialog 遵守 Radix
            的层栈——面板开着时 Esc 只由最顶层接走，不会穿透关闭全屏编辑器。 */}
        <Dialog
          open={versionPanelOpen}
          onOpenChange={(next) => {
            if (!next) setVersionPanelOpen(false);
          }}
        >
          <DialogContent
            data-testid="canvas-text-version-panel-dialog"
            role="dialog"
            aria-label={TEXT_VERSION_PANEL_DIALOG_LABEL}
            className={VERSION_PANEL_DIALOG_CLASS}
            // Why 手动归还焦点：Radix 模态内容关闭时无条件 preventDefault，而本框是
            // 受控开合、没有 DialogTrigger 可退，不接管就掉到 body；入口只有历史触发钮。
            onCloseAutoFocus={(event) => {
              const trigger = document.querySelector<HTMLElement>(
                `[data-testid="${VERSION_HISTORY_TRIGGER_TEST_ID}"]`,
              );
              if (!trigger || !trigger.isConnected) return;
              event.preventDefault();
              trigger.focus();
            }}
          >
            <TextVersionPanel client={versionPanel.client} documents={versionPanelDocuments} />
            <Button
              type="button"
              variant="ghost"
              size="icon"
              title={TEXT_VERSION_PANEL_CLOSE_LABEL}
              aria-label={TEXT_VERSION_PANEL_CLOSE_LABEL}
              data-action-ui-id="canvas-text-version-panel-close"
              data-testid="canvas-text-version-panel-close"
              onClick={() => setVersionPanelOpen(false)}
              className={VERSION_PANEL_CLOSE_CLASS}
            >
              <X aria-hidden="true" />
            </Button>
          </DialogContent>
        </Dialog>
      </DialogContent>
    </Dialog>
  );
}

export interface TextFullscreenProps {
  initialMarkdown: string;
  onClose: (markdown?: string) => void;
  onDraftChange?: DraftChangeHandler;
  /** .txt → 纯文本分支（isPlainText）。 */
  plain: boolean;
  /** 版本键的边界拼法（documentPath）——没给就没有版本面。 */
  documentPath?: string;
  /** 存版本体里的节点身份（sourceNodeId）。 */
  nodeId?: string;
  /** 注入用（测试给替身）；缺省由版本钩子按网关基址自建。 */
  versionClient?: TextVersionsClient;
}

/** 先定编辑器种类，再分派给源码编辑器宿主。 */
function TextFullscreenInner({ initialMarkdown, onClose, onDraftChange, plain, documentPath, nodeId, versionClient }: TextFullscreenProps) {
  // 只在首次渲染求值：进来之后正文再变，也不换编辑器种类。
  const [editorMode] = useState<TextEditorMode>(() => resolveTextEditorMode(initialMarkdown, plain));
  const editorKind = EDITOR_KIND_BY_MODE[editorMode];

  // 本仓没有富文本那一支：rich-markdown 也走 CodeMirror（已知差异，见文件头）。
  return (
    <SourceTextFullscreen
      initialMarkdown={initialMarkdown}
      onClose={onClose}
      onDraftChange={onDraftChange}
      editorKind={editorKind}
      documentPath={documentPath}
      nodeId={nodeId}
      versionClient={versionClient}
    />
  );
}

export const TextFullscreen = memo(TextFullscreenInner);
