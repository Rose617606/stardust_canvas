/** 源码编辑器宿主：把 CodeMirror 挂进全屏浮层的容器 div。
 *
 * 节点卡片只显示截断的 Markdown 预览；进入编辑态才挂本组件。
 *
 * 生命周期约束：
 * 1. 布局副作用只建一次 `EditorView`，卸载时 `destroy()`；
 * 2. `initialValue` 只在挂载时读取一次，后续外部改稿走 `setValue` 重建 state；
 * 3. `readOnly` 通过 `Compartment` 重配，不重建 view——切只读不丢光标与历史；
 * 4. `updateListener` 分别通知文档、历史、选区三类信号。
 *
 * 主题颜色直连本仓契约 token：前景灰阶 ＋ 橙（链接/光标/选区）作交互信号；
 * 字号、行高、内容内边距与全屏壳的排版档对齐。
 */

import {
  forwardRef,
  useImperativeHandle,
  useLayoutEffect as useEditorLayoutEffect,
  useRef,
} from "react";
import type { RefObject } from "react";
import { Compartment, EditorState, type Extension } from "@codemirror/state";
import { EditorView, drawSelection, keymap } from "@codemirror/view";
import type { ViewUpdate } from "@codemirror/view";
import { HighlightStyle, syntaxHighlighting } from "@codemirror/language";
import {
  defaultKeymap,
  history,
  historyKeymap,
  indentWithTab,
  redo,
  redoDepth,
  undo,
  undoDepth,
} from "@codemirror/commands";
import { markdown, markdownLanguage } from "@codemirror/lang-markdown";
import { tags } from "@lezer/highlight";
import { SOURCE_EDITOR_UI_ID } from "./constants";

/** 颜色与排版值先命名，主题/语法表只消费名字，值本身集中在一处。 */
const CSS = {
  foreground: "var(--foreground)",
  mutedForeground: "var(--muted-foreground)",
  accent: "var(--accent)",
  accentInk: "var(--accent-ink)",
  muted: "var(--muted)",
  rule: "var(--rule)",
  mono: "var(--font-mono)",
  transparent: "transparent",
  full: "100%",
  inherit: "inherit",
  auto: "auto",
  underline: "underline",
  bodySize: "0.875rem",
  bodyLineHeight: "calc(1.25 / 0.875)",
  contentPadding: "16px 32px 16px 0",
  codeRadius: "3px",
  codePadding: "0.1em 0.3em",
  codeSize: "0.9em",
  heading1Size: "1.5em",
  heading2Size: "1.25em",
  heading3Size: "1.1em",
  weightHeavy: "700",
  weightStrong: "600",
  underlineOffset: "2px",
} as const;

const DISABLE_SPELLCHECK = "false";
const DISABLE_AUTOCORRECT = "off";
const DISABLE_AUTOCAPITALIZE = "off";

type DeclarationBlock = Record<string, string>;
type ThemeRule = readonly [selector: string, declarations: DeclarationBlock];

/** 表面与滚动容器：铺满宿主，字号/行高继承壳的排版档。 */
const SURFACE_THEME_RULES: readonly ThemeRule[] = [
  [
    "&",
    {
      height: CSS.full,
      backgroundColor: CSS.transparent,
      color: CSS.foreground,
      fontSize: CSS.bodySize,
    },
  ],
  ["&.cm-focused", { outline: "none" }],
  [
    ".cm-scroller",
    {
      height: CSS.full,
      overflow: CSS.auto,
      fontFamily: CSS.inherit,
      lineHeight: CSS.bodyLineHeight,
    },
  ],
  [".cm-line", { padding: "0" }],
];

/** 内容区：内边距跟着内容滚，滚动条才贴住窗格右缘。 */
const CONTENT_THEME_RULES: readonly ThemeRule[] = [
  [
    ".cm-content",
    {
      minHeight: CSS.full,
      padding: CSS.contentPadding,
      caretColor: CSS.accent,
    },
  ],
  [".cm-md-quote", { color: CSS.mutedForeground }],
  [
    ".cm-line:has(.cm-md-quote)",
    {
      borderLeft: `2px solid ${CSS.rule}`,
      paddingLeft: "12px",
    },
  ],
];

/** 光标、选区、活动行与行号栏。选区选择器要盖过内置默认色。 */
const INTERACTION_THEME_RULES: readonly ThemeRule[] = [
  [".cm-cursor, .cm-dropCursor", { borderLeftColor: CSS.accent }],
  [
    "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground",
    {
      backgroundColor: "color-mix(in srgb, var(--accent) 22%, transparent)",
    },
  ],
  [
    ".cm-activeLine",
    {
      backgroundColor: "color-mix(in srgb, var(--muted) 45%, transparent)",
    },
  ],
  [
    ".cm-gutters",
    {
      backgroundColor: CSS.transparent,
      border: "none",
      color: CSS.mutedForeground,
    },
  ],
  [".cm-lineNumbers .cm-gutterElement", { color: CSS.mutedForeground }],
];

function buildSourceEditorTheme(): Extension {
  const spec: Record<string, DeclarationBlock> = {};
  for (const group of [
    SURFACE_THEME_RULES,
    CONTENT_THEME_RULES,
    INTERACTION_THEME_RULES,
  ]) {
    for (const [selector, declarations] of group) {
      spec[selector] = declarations;
    }
  }
  return EditorView.theme(spec);
}

const SOURCE_EDITOR_THEME = buildSourceEditorTheme();

const HEADING_HIGHLIGHT_RULES = [
  {
    tag: tags.heading1,
    color: CSS.foreground,
    fontSize: CSS.heading1Size,
    fontWeight: CSS.weightHeavy,
  },
  {
    tag: tags.heading2,
    color: CSS.foreground,
    fontSize: CSS.heading2Size,
    fontWeight: CSS.weightStrong,
  },
  {
    tag: tags.heading3,
    color: CSS.foreground,
    fontSize: CSS.heading3Size,
    fontWeight: CSS.weightStrong,
  },
  {
    tag: tags.heading,
    color: CSS.foreground,
    fontWeight: CSS.weightStrong,
  },
];

const INLINE_HIGHLIGHT_RULES = [
  {
    tag: tags.strong,
    color: CSS.foreground,
    fontWeight: CSS.weightHeavy,
  },
  { tag: tags.emphasis, fontStyle: "italic" },
  { tag: tags.strikethrough, textDecoration: "line-through" },
];

const MARKUP_HIGHLIGHT_RULES = [
  {
    tag: [tags.meta, tags.processingInstruction, tags.contentSeparator, tags.comment],
    color: CSS.mutedForeground,
  },
  {
    tag: tags.link,
    color: CSS.accentInk,
    textDecoration: CSS.underline,
    textUnderlineOffset: CSS.underlineOffset,
  },
  { tag: tags.url, color: CSS.mutedForeground },
  {
    tag: tags.monospace,
    color: CSS.foreground,
    fontFamily: CSS.mono,
    fontSize: CSS.codeSize,
    background: CSS.muted,
    borderRadius: CSS.codeRadius,
    padding: CSS.codePadding,
  },
];

// quote 必须最后定义：同标签后写覆盖；显式 class 让主题能画左侧竖线。
const QUOTE_HIGHLIGHT_RULES = [{ tag: tags.quote, class: "cm-md-quote" }];

const MARKDOWN_HIGHLIGHTING = syntaxHighlighting(
  HighlightStyle.define([
    ...HEADING_HIGHLIGHT_RULES,
    ...INLINE_HIGHLIGHT_RULES,
    ...MARKUP_HIGHLIGHT_RULES,
    ...QUOTE_HIGHLIGHT_RULES,
  ]),
);

/** 撤销 / 重做当前是否可用。 */
export interface HistoryAvailability {
  canUndo: boolean;
  canRedo: boolean;
}

/** 两枚按钮各自读一条历史深度：撤销看 undo 栈、重做看 redo 栈，互不依赖。 */
const HISTORY_DEPTH_READERS = [
  { flag: "canUndo", readDepth: undoDepth },
  { flag: "canRedo", readDepth: redoDepth },
] as const;

/**
 * 从当前 state 读两枚可用性。
 *
 * 用读者表而不是两条并列表达式：新增历史按钮时只加一行，且两枚标志的求值
 * 没有先后分支可循（各自读各自的栈，任一深度非零即可用）。
 */
export function historyAvailability(state: EditorState): HistoryAvailability {
  const availability: HistoryAvailability = { canUndo: false, canRedo: false };
  for (const { flag, readDepth } of HISTORY_DEPTH_READERS) {
    availability[flag] = readDepth(state) > 0;
  }
  return availability;
}

type HistoryListenerRef = RefObject<
  ((availability: HistoryAvailability) => void) | undefined
>;

/** 历史可用性的唯一广播口：挂载、文档变更、重建 state 三处共用同一条路径。 */
function publishHistoryAvailability(
  listenerRef: HistoryListenerRef,
  state: EditorState,
): void {
  listenerRef.current?.(historyAvailability(state));
}

export interface SourceEditorHandle {
  getValue(): string;
  /** 重建 state 改文档（**历史随之清空**）。 */
  setValue(value: string): void;
  getSelectedText(): string;
  /** 按**文档偏移**取一段（不是按行）。越界自动夹到 `[0, doc.length]`。 */
  getText(from: number, to: number): string;
  getCaretPosition(): number;
  setSelection(from: number, to: number): void;
  clearSelection(): void;
  replaceRange(from: number, to: number, value: string): void;
  replaceDocument(value: string): void;
  focus(): void;
  undo(): boolean;
  redo(): boolean;
}

export interface CodeMirrorSourceEditorProps {
  initialValue: string;
  readOnly?: boolean;
  /** 文档变了。参数是**读当前文档的闭包**，不是当时的字符串。 */
  onDocumentChange?: (readValue: () => string) => void;
  onSelectionChange?: () => void;
  onHistoryAvailabilityChange?: (availability: HistoryAvailability) => void;
}

/** 与渲染同频更新 ref，供只建一次的 EditorView 读到最新 props。 */
function useLatestRef<T>(value: T): RefObject<T> {
  const latest = useRef(value);
  latest.current = value;
  return latest;
}

function clampOffset(position: number, docLength: number): number {
  return Math.min(Math.max(position, 0), docLength);
}

function clampRange(
  from: number,
  to: number,
  docLength: number,
): { start: number; end: number } {
  const start = clampOffset(from, docLength);
  const end = clampOffset(to, docLength);
  return { start, end: end < start ? start : end };
}

interface TextChange {
  from: number;
  to: number;
  insert: string;
}

function createTextChange(from: number, to: number, insert: string): TextChange {
  return { from, to, insert };
}

function dispatchTextChange(
  view: EditorView,
  change: TextChange,
  caretOffset: number,
): void {
  const selection = { anchor: caretOffset };
  const transaction = { changes: change, selection, scrollIntoView: true };
  view.dispatch(transaction);
}

function dispatchCaret(view: EditorView, offset: number): void {
  const selection = { anchor: offset };
  view.dispatch({ selection });
}

function dispatchSelection(view: EditorView, anchor: number, head: number): void {
  const selection = { anchor, head };
  const effects = EditorView.scrollIntoView(anchor, { y: "center" });
  view.dispatch({ selection, effects });
}

function documentText(view: EditorView): string {
  return view.state.doc.toString();
}

interface SourceEditorBindings {
  editorViewRef: RefObject<EditorView | null>;
  stateFactoryRef: RefObject<((doc: string) => EditorState) | null>;
  initialDocRef: RefObject<string>;
  selectionListenerRef: RefObject<(() => void) | undefined>;
  historyListenerRef: HistoryListenerRef;
}

/** 命令面：全部从当前 view 读取/执行，实例在组件生命周期内保持稳定。 */
class SourceEditorController implements SourceEditorHandle {
  constructor(private readonly bindings: SourceEditorBindings) {}

  private get currentView(): EditorView | null {
    return this.bindings.editorViewRef.current;
  }

  getValue(): string {
    return (
      this.currentView?.state.doc.toString() ??
      this.bindings.initialDocRef.current
    );
  }

  setValue(value: string): void {
    const view = this.currentView;
    const createState = this.bindings.stateFactoryRef.current;
    if (!view || !createState) return;
    if (documentText(view) === value) return;
    view.setState(createState(value));
    publishHistoryAvailability(this.bindings.historyListenerRef, view.state);
    this.bindings.selectionListenerRef.current?.();
  }

  getSelectedText(): string {
    const view = this.currentView;
    if (!view) return "";
    const { from, to } = view.state.selection.main;
    return from === to ? "" : view.state.sliceDoc(from, to);
  }

  getText(from: number, to: number): string {
    const view = this.currentView;
    if (!view) return "";
    const { start, end } = clampRange(from, to, view.state.doc.length);
    return view.state.sliceDoc(start, end);
  }

  getCaretPosition(): number {
    return this.currentView?.state.selection.main.head ?? 0;
  }

  setSelection(from: number, to: number): void {
    const view = this.currentView;
    if (!view) return;
    const { start, end } = clampRange(from, to, view.state.doc.length);
    dispatchSelection(view, start, end);
  }

  clearSelection(): void {
    const view = this.currentView;
    if (!view) return;
    const { from, to } = view.state.selection.main;
    if (from === to) return;
    dispatchCaret(view, to);
  }

  replaceRange(from: number, to: number, value: string): void {
    const view = this.currentView;
    if (!view) return;
    dispatchTextChange(
      view,
      createTextChange(from, to, value),
      from + value.length,
    );
  }

  replaceDocument(value: string): void {
    const view = this.currentView;
    if (!view) return;
    const change = createTextChange(0, view.state.doc.length, value);
    dispatchTextChange(view, change, 0);
  }

  focus(): void {
    this.currentView?.focus();
  }

  undo(): boolean {
    const view = this.currentView;
    return view ? undo(view) : false;
  }

  redo(): boolean {
    const view = this.currentView;
    return view ? redo(view) : false;
  }
}

interface EditorObservers {
  documentListenerRef: RefObject<
    ((readValue: () => string) => void) | undefined
  >;
  selectionListenerRef: RefObject<(() => void) | undefined>;
  historyListenerRef: HistoryListenerRef;
}

function createUpdateHandler(
  observers: EditorObservers,
): (update: ViewUpdate) => void {
  return (update) => {
    if (update.docChanged) {
      observers.documentListenerRef.current?.(() =>
        update.view.state.doc.toString(),
      );
      publishHistoryAvailability(observers.historyListenerRef, update.state);
    }
    if (update.docChanged || update.selectionSet) {
      observers.selectionListenerRef.current?.();
    }
  };
}

function createHistoryLayer(): Extension {
  return history();
}

function createSelectionLayer(): Extension {
  return drawSelection();
}

function createMarkdownLayer(): Extension {
  return markdown({ base: markdownLanguage });
}

const EDITOR_KEY_BINDINGS = [
  ...defaultKeymap,
  ...historyKeymap,
  indentWithTab,
];

const TEXT_INPUT_POLICY = {
  spellcheck: DISABLE_SPELLCHECK,
  autocorrect: DISABLE_AUTOCORRECT,
  autocapitalize: DISABLE_AUTOCAPITALIZE,
} as const;

function createKeymapLayer(): Extension {
  return keymap.of(EDITOR_KEY_BINDINGS);
}

function createContentAttributesLayer(): Extension {
  return EditorView.contentAttributes.of(TEXT_INPUT_POLICY);
}

function readOnlyExtension(locked: boolean): Extension {
  return EditorState.readOnly.of(locked);
}

function editableExtension(locked: boolean): Extension {
  return EditorView.editable.of(!locked);
}

function editabilityExtensions(locked: boolean): Extension[] {
  return [readOnlyExtension(locked), editableExtension(locked)];
}

function buildBaseExtensions(observers: EditorObservers): Extension[] {
  return [
    createHistoryLayer(),
    createSelectionLayer(),
    createMarkdownLayer(),
    MARKDOWN_HIGHLIGHTING,
    SOURCE_EDITOR_THEME,
    EditorView.lineWrapping,
    createContentAttributesLayer(),
    createKeymapLayer(),
    EditorView.updateListener.of(createUpdateHandler(observers)),
  ];
}

interface MountedEditor {
  view: EditorView;
  createState: (doc: string) => EditorState;
}

function mountEditor(
  mountHost: HTMLDivElement,
  initialDoc: string,
  observers: EditorObservers,
  lockedRef: RefObject<boolean>,
  editability: Compartment,
): MountedEditor {
  const baseExtensions = buildBaseExtensions(observers);
  const createState = (doc: string): EditorState =>
    EditorState.create({
      doc,
      extensions: [
        ...baseExtensions,
        editability.of(editabilityExtensions(lockedRef.current)),
      ],
    });
  const view = new EditorView({
    state: createState(initialDoc),
    parent: mountHost,
  });
  return { view, createState };
}

function reconfigureEditability(
  view: EditorView,
  editability: Compartment,
  locked: boolean,
): void {
  view.dispatch({
    effects: editability.reconfigure(editabilityExtensions(locked)),
  });
}

function clearEditorSlots(
  viewSlot: RefObject<EditorView | null>,
  stateFactorySlot: RefObject<((doc: string) => EditorState) | null>,
): void {
  viewSlot.current = null;
  stateFactorySlot.current = null;
}

function destroyMountedEditor(mounted: MountedEditor): void {
  mounted.view.destroy();
}

export const CodeMirrorSourceEditor = forwardRef<
  SourceEditorHandle,
  CodeMirrorSourceEditorProps
>(function CodeMirrorSourceEditor(props, forwardedRef) {
  const {
    initialValue,
    readOnly = false,
    onDocumentChange: documentChanged,
    onSelectionChange: selectionChanged,
    onHistoryAvailabilityChange: historyChanged,
  } = props;

  const mountPointRef = useRef<HTMLDivElement | null>(null);
  const editorViewRef = useRef<EditorView | null>(null);
  const stateFactoryRef = useRef<((doc: string) => EditorState) | null>(null);
  const editabilityRef = useRef(new Compartment());

  const initialDocRef = useLatestRef(initialValue);
  const lockedRef = useLatestRef(readOnly);
  const documentListenerRef = useLatestRef(documentChanged);
  const selectionListenerRef = useLatestRef(selectionChanged);
  const historyListenerRef = useLatestRef(historyChanged);

  const sourceControllerRef = useRef<SourceEditorController | null>(null);
  if (sourceControllerRef.current === null) {
    sourceControllerRef.current = new SourceEditorController({
      editorViewRef,
      stateFactoryRef,
      initialDocRef,
      selectionListenerRef,
      historyListenerRef,
    });
  }

  useEditorLayoutEffect(() => {
    const mountHost = mountPointRef.current;
    if (!mountHost) return;
    const observers: EditorObservers = {
      documentListenerRef,
      selectionListenerRef,
      historyListenerRef,
    };
    const mounted = mountEditor(
      mountHost,
      initialDocRef.current,
      observers,
      lockedRef,
      editabilityRef.current,
    );
    editorViewRef.current = mounted.view;
    stateFactoryRef.current = mounted.createState;
    publishHistoryAvailability(historyListenerRef, mounted.view.state);
    return () => {
      clearEditorSlots(editorViewRef, stateFactoryRef);
      destroyMountedEditor(mounted);
    };
  }, []);

  useEditorLayoutEffect(() => {
    const view = editorViewRef.current;
    if (!view) return;
    reconfigureEditability(view, editabilityRef.current, readOnly);
  }, [readOnly]);

  useImperativeHandle(
    forwardedRef,
    () => sourceControllerRef.current as SourceEditorController,
    [],
  );

  return (
    <div
      ref={mountPointRef}
      className="h-full min-h-0 w-full"
      data-action-ui-id={SOURCE_EDITOR_UI_ID}
    />
  );
});
