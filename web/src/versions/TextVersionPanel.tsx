/** 文本版本文档级管理面：文档选择、历史列表、预览（正文/差异）、命名、恢复、复制到画布。
 *
 * 结构分三层：
 * - 纯函数（错误文案、偏好读写、标签/备注/差异行格式化）——不碰 React；
 * - 自定义钩子（选中文档、取数对账、命名流程、预览流程）——各管一段状态机；
 * - 展示子件（工具行、历史列、预览列、命名卡）——只负责把状态摆进既有的 DOM。
 *
 * 与宿主的分工：文档清单由宿主拉（本组件只画选择器）；「有没有新改动」由本组件拿
 * 当前正文摘要与最新版 `contentHash` 对表；缺省读正文走既有 nodes/detail 客户端。
 * 复制到画布分两跳：物化出新资产 → 交给后端落位引擎摆到源卡右侧（本组件只传
 * `assetId` 与 `sourceNodeId`，位置算法留在后端）。
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type UIEvent,
} from "react";
import {
  ChevronLeft,
  ChevronRight,
  Copy,
  GitCompare,
  History,
  Pencil,
  RotateCcw,
  Sparkles,
} from "lucide-react";

import { Button } from "../components/ui/button";
import { NativeSelect, NativeSelectOption } from "../components/ui/native-select";
import { createTextContentClient, type TextContentClient } from "../editor/textContentApi";
import { resolveGatewayBaseUrl } from "../canvas/constants";
import { createNodeOpsClient, type NodeOpsClient } from "../nodes/nodeOpsApi";
import * as VersionText from "./textVersionConstants";
import type {
  TextVersionContent,
  TextVersionDiff,
  TextVersionRow,
} from "./textVersionConstants";
import type { TextVersionsClient } from "./textVersionsApi";
import { sha256Hex } from "./textVersionDirty";

/** 一个可管版本的文本文档（画布上的 text 节点；`path` ＝ 版本键）。 */
export interface VersionDocument {
  nodeId: string;
  name: string;
  path: string;
}

export interface TextVersionPanelProps {
  client: TextVersionsClient;
  /** 画布上的文本文档清单（宿主拉；面板只喂选择器）。 */
  documents: VersionDocument[];
  /** 拉文档失败的口报（选择器下方照实显示）。 */
  documentsError?: string | null;
  /** 「重新加载文档」（宿主再拉一次画布）。 */
  onReloadDocuments?: () => void;
  /** 读当前盘上正文（判"有没有新改动"）；缺省走 `nodes/detail`（既有客户端）。 */
  loadCurrentContent?: (nodeId: string) => Promise<string>;
  /** 物化后的第二跳：把新资产摆到画布上（位置由后端落位引擎算，吃 `sourceNodeId`）。 */
  addNodeToCanvas?: (input: { assetId: string; sourceNodeId: string }) => Promise<void>;
}

const styles = {
  root: "flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4",
  header: "flex flex-col gap-0.5",
  title: "text-sm font-medium",
  subtitle: "text-xs text-muted-foreground",
  toolbarRow: "flex flex-wrap items-center gap-2",
  documentLabel: "flex items-center gap-1 text-xs text-muted-foreground",
  documentSelect: "h-7 py-0 pr-7 pl-2 text-xs",
  documentsError: "text-[11px] text-destructive",
  notice: "text-xs",
  alert: "text-xs text-destructive",
  body: "flex min-h-0 flex-1 gap-3",
  column: "flex min-w-0 flex-1 flex-col gap-2",
  historyHeader: "flex items-center gap-2",
  historyIcon: "text-muted-foreground",
  historyTitle: "text-xs font-medium uppercase tracking-wide text-muted-foreground",
  historyCount: "text-xs text-muted-foreground",
  historyLoading: "text-[11px] text-muted-foreground",
  empty: "py-6 text-center text-xs text-muted-foreground",
  row: "flex cursor-pointer flex-col gap-0.5 rounded-sm border border-border bg-card px-3 py-2 hover:border-muted-foreground/40",
  rowTop: "flex items-center gap-1.5",
  rowLabel: "min-w-0 flex-1 truncate text-xs font-medium",
  currentTag:
    "shrink-0 rounded-sm bg-secondary px-1.5 py-0.5 text-[10px] leading-none text-muted-foreground",
  renameButton:
    "shrink-0 cursor-pointer rounded-sm border-0 bg-transparent p-0.5 font-sans text-muted-foreground hover:text-foreground",
  rowNote: "truncate text-[11px] text-muted-foreground",
  rowTime: "text-[11px] text-muted-foreground/70",
  previewHeadingRow: "flex flex-wrap items-center gap-1",
  previewLabel: "min-w-0 flex-1 truncate text-xs font-medium",
  contentMissing: "text-[11px] text-muted-foreground",
  previewBody:
    "min-h-0 flex-1 overflow-y-auto rounded-sm border border-border bg-background px-3 py-2",
  diffStack: "flex flex-col gap-3",
  noChanges: "text-xs text-muted-foreground",
  hunkCard: "overflow-hidden rounded-md border border-border",
  hunkHeader: "bg-secondary/40 px-2 py-1 font-mono text-[11px] text-muted-foreground",
  hunkBody: "font-mono text-[11px] leading-relaxed",
  lineAdd: "flex gap-2 bg-success/15 px-2 py-px",
  lineDelete: "flex gap-2 bg-destructive/10 px-2 py-px",
  lineContext: "flex gap-2 px-2 py-px",
  lineNumber: "w-8 shrink-0 text-right text-muted-foreground",
  lineMarker: "w-3 shrink-0 text-muted-foreground",
  lineText: "whitespace-pre-wrap break-words",
  contentPre: "whitespace-pre-wrap break-words font-sans text-xs",
  previewLoading: "py-2 text-[11px] text-muted-foreground",
  previewPlaceholder: "py-6 text-center text-xs text-muted-foreground",
  namingCard: "flex flex-col gap-2 rounded-sm border border-border bg-card px-3 py-2",
  namingTitle: "text-xs font-medium",
  fieldLabel: "flex flex-col gap-1 text-[11px] text-muted-foreground",
  titleInput: "h-7 rounded-sm border border-border bg-background px-2 text-xs text-foreground",
  noteInput:
    "min-h-[64px] resize-none rounded-sm border border-border bg-background px-2 py-1 text-xs text-foreground",
  actionRow: "flex items-center gap-2",
} as const;

const rowTestId = (versionId: string): string => `version-row-${versionId}`;
const currentTagTestId = (versionId: string): string => `version-current-${versionId}`;
const renameTestId = (versionId: string): string => `version-rename-${versionId}`;

/** 行激活键：Enter 与空格都算「按下这一行」。 */
const ROW_ACTIVATION_KEYS: ReadonlySet<string> = new Set(["Enter", " "]);

/** 键盘激活：只吞激活键（先阻止默认再回调），其余键直接放行。 */
function runRowActivation(
  event: { key: string; preventDefault: () => void },
  activate: () => void,
): void {
  if (!ROW_ACTIVATION_KEYS.has(event.key)) return;
  event.preventDefault();
  activate();
}

const describeError = (error: unknown): string =>
  error instanceof Error ? error.message : String(error);

/** 差异开关偏好：缺省开，只有存成 "0" 才算关。 */
function readDiffPreference(): boolean {
  try {
    return window.localStorage.getItem(VersionText.TEXT_VERSION_DIFF_PREF_KEY) !== "0";
  } catch {
    return true;
  }
}

function writeDiffPreference(enabled: boolean): void {
  try {
    window.localStorage.setItem(VersionText.TEXT_VERSION_DIFF_PREF_KEY, enabled ? "1" : "0");
  } catch {
    // 存储不可用只丢偏好，不改变本次会话里的开关状态。
  }
}

/** 标签解析器：先建「版本号表」，再逐行解析；行数兜底给最早的位置号。 */
function makeVersionLabeler(
  rows: readonly TextVersionRow[],
): (version: TextVersionRow) => string {
  const numbers = VersionText.textVersionNumbers(rows);
  const fallbackPosition = rows.length + 1;
  return (version: TextVersionRow): string => {
    const position = numbers.get(version.id) ?? fallbackPosition;
    return VersionText.resolveTextVersionLabel(version, position);
  };
}

/** 某条恢复动作指向的源版本；不是恢复行或缺源 id 时没有。 */
function sourceVersionOf(
  version: TextVersionRow,
  rows: readonly TextVersionRow[],
): TextVersionRow | undefined {
  if (version.origin !== "restore") return undefined;
  const sourceId = version.restoredFromVersionId;
  if (!sourceId) return undefined;
  return rows.find((row) => row.id === sourceId);
}

/** 历史行的备注：恢复动作留下的通用备注，改写成点名来源版本的契约文案。 */
function historyNoteOf(
  version: TextVersionRow,
  rows: readonly TextVersionRow[],
  labelOf: (row: TextVersionRow) => string,
): string {
  const stored = version.note.trim();
  if (!VersionText.isRestoreOperationNote(stored)) return stored;
  const source = sourceVersionOf(version, rows);
  return source ? VersionText.restoreTargetNote(labelOf(source)) : stored;
}

function hunkHeaderText(hunk: VersionText.TextVersionDiffHunk): string {
  const oldRange = `${hunk.oldStart},${hunk.oldCount}`;
  const newRange = `${hunk.newStart},${hunk.newCount}`;
  return "@@ -" + oldRange + " +" + newRange + " @@";
}

function diffLineClassName(kind: string): string {
  switch (kind) {
    case "add":
      return styles.lineAdd;
    case "del":
      return styles.lineDelete;
    default:
      return styles.lineContext;
  }
}

function diffMarker(kind: string): string {
  if (kind === "add") return "+";
  if (kind === "del") return "-";
  return " ";
}

/** 命名卡要用的一版三格；`noteSource` 归一成两档（其余值按 manual 处理）。 */
interface VersionFormSeed {
  versionId: string;
  title: string;
  note: string;
  noteSource: "manual" | "ai";
}

function versionFormOf(version: TextVersionRow): VersionFormSeed {
  return {
    versionId: version.id,
    title: version.title,
    note: version.note,
    noteSource: version.noteSource === "ai" ? "ai" : "manual",
  };
}

/** 当前正文摘要 vs 最新版哈希：一致＝不脏、不一致＝脏、摘要不可得＝未知。 */
async function resolveDirtyFlag(
  latestHash: string,
  readCurrentContent: () => Promise<string>,
): Promise<boolean | undefined> {
  const currentHash = await sha256Hex(await readCurrentContent());
  return currentHash === undefined ? undefined : currentHash !== latestHash;
}

function requestContentPage(
  client: TextVersionsClient,
  versionId: string,
  offset: number,
): Promise<TextVersionContent> {
  return client.readVersionContent(versionId, {
    offset,
    limit: VersionText.TEXT_VERSION_CONTENT_PAGE_BYTES,
  });
}

function useSelectedDocument(documents: VersionDocument[]): {
  selectedPath: string;
  selected: VersionDocument | null;
  chooseDocument: (path: string) => void;
} {
  const [selectedPath, setSelectedPath] = useState("");
  const selected = useMemo(
    () => documents.find((document) => document.path === selectedPath) ?? null,
    [documents, selectedPath],
  );

  // 宿主可能换整份清单：选中的那份没了就退回第一份；一份都没有就清空选择。
  useEffect(() => {
    if (documents.length === 0) {
      if (selectedPath !== "") setSelectedPath("");
      return;
    }
    if (!documents.some((document) => document.path === selectedPath)) {
      setSelectedPath(documents[0]!.path);
    }
  }, [documents, selectedPath]);

  return { selectedPath, selected, chooseDocument: setSelectedPath };
}

/** 读当前正文的入口：给了外部读取器就只用它，否则按网关基址现造一个。 */
function useContentReader(
  loadCurrentContent?: (nodeId: string) => Promise<string>,
): (document: VersionDocument) => Promise<string> {
  const contentClient = useMemo<TextContentClient | null>(() => {
    if (loadCurrentContent) return null;
    try {
      return createTextContentClient({ baseUrl: resolveGatewayBaseUrl() });
    } catch {
      return null;
    }
  }, [loadCurrentContent]);

  return useCallback(
    async (document: VersionDocument): Promise<string> => {
      if (loadCurrentContent) return loadCurrentContent(document.nodeId);
      if (!contentClient) return "";
      return contentClient.loadTextContent(document.nodeId);
    },
    [contentClient, loadCurrentContent],
  );
}

function useNodeOpsClient(
  addNodeToCanvas?: (input: { assetId: string; sourceNodeId: string }) => Promise<void>,
): NodeOpsClient | null {
  return useMemo<NodeOpsClient | null>(() => {
    if (addNodeToCanvas) return null;
    try {
      return createNodeOpsClient({ baseUrl: resolveGatewayBaseUrl() });
    } catch {
      return null;
    }
  }, [addNodeToCanvas]);
}

interface VersionCatalog {
  rows: TextVersionRow[];
  dirtyFlag: boolean | undefined;
  isListing: boolean;
  errorText: string | null;
  notice: string | null;
  clearAlerts: () => void;
  reportError: (message: string) => void;
  reportNotice: (message: string) => void;
  refresh: () => Promise<void>;
}

/** 版本清单 ＋ 与当前正文的脏值对账。 */
function useVersionCatalog(
  client: TextVersionsClient,
  selected: VersionDocument | null,
  readCurrentContent: (document: VersionDocument) => Promise<string>,
): VersionCatalog {
  const [rows, setRows] = useState<TextVersionRow[]>([]);
  const [dirtyFlag, setDirtyFlag] = useState<boolean | undefined>(undefined);
  const [isListing, setIsListing] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const clearAlerts = useCallback((): void => {
    setNotice(null);
    setErrorText(null);
  }, []);
  const reportError = useCallback((message: string): void => setErrorText(message), []);
  const reportNotice = useCallback((message: string): void => setNotice(message), []);

  const refresh = useCallback(async (): Promise<void> => {
    if (!selected) {
      setRows([]);
      setDirtyFlag(undefined);
      return;
    }
    setIsListing(true);
    setErrorText(null);
    try {
      const { versions: listed } = await client.listVersions({ path: selected.path });
      setRows(listed);
      const latest = listed.at(0)?.contentHash;
      if (!latest) {
        setDirtyFlag(undefined);
        return;
      }
      setDirtyFlag(await resolveDirtyFlag(latest, () => readCurrentContent(selected)));
    } catch (error) {
      setRows([]);
      setDirtyFlag(undefined);
      setErrorText(describeError(error));
    } finally {
      setIsListing(false);
    }
  }, [client, readCurrentContent, selected]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  return {
    rows,
    dirtyFlag,
    isListing,
    errorText,
    notice,
    clearAlerts,
    reportError,
    reportNotice,
    refresh,
  };
}

interface NamingFlow {
  namingVersionId: string | null;
  titleDraft: string;
  noteDraft: string;
  isSummarizing: boolean;
  openNaming: (version: TextVersionRow) => void;
  closeNaming: () => void;
  changeTitle: (value: string) => void;
  changeNote: (value: string) => void;
  generate: () => Promise<void>;
  confirm: () => Promise<void>;
}

interface NamingFlowParams {
  client: TextVersionsClient;
  selected: VersionDocument | null;
  refresh: () => Promise<void>;
  beginAction: () => void;
  reportError: (message: string) => void;
  setSaving: (value: boolean) => void;
}

/** 命名卡的状态机：打开时吃该行三格，AI 填写只补空串，手改备注即回 manual。 */
function useNamingFlow({
  client,
  selected,
  refresh,
  beginAction,
  reportError,
  setSaving,
}: NamingFlowParams): NamingFlow {
  const [namingVersionId, setNamingVersionId] = useState<string | null>(null);
  const [titleDraft, setTitleDraft] = useState("");
  const [noteDraft, setNoteDraft] = useState("");
  const [noteSource, setNoteSource] = useState<"manual" | "ai">("manual");
  const [isSummarizing, setIsSummarizing] = useState(false);

  const openNaming = useCallback(
    (version: TextVersionRow): void => {
      const seed = versionFormOf(version);
      beginAction();
      setNamingVersionId(seed.versionId);
      setTitleDraft(seed.title);
      setNoteDraft(seed.note);
      setNoteSource(seed.noteSource);
      setIsSummarizing(false);
    },
    [beginAction],
  );

  const closeNaming = useCallback((): void => setNamingVersionId(null), []);

  const changeTitle = useCallback((value: string): void => setTitleDraft(value), []);

  const changeNote = useCallback((value: string): void => {
    setNoteDraft(value);
    setNoteSource("manual");
  }, []);

  const generate = useCallback(async (): Promise<void> => {
    if (!selected) return;
    setIsSummarizing(true);
    try {
      const generated = await client.summarizeVersion(
        namingVersionId
          ? { path: selected.path, versionId: namingVersionId }
          : { path: selected.path },
      );
      if (!generated || (!generated.title && !generated.note)) {
        reportError(
          `${VersionText.TEXT_VERSION_AI_NOTE}失败：${VersionText.TEXT_VERSION_SUMMARY_FAILED}`,
        );
        return;
      }
      if (generated.title) setTitleDraft(generated.title);
      if (generated.note) setNoteDraft(generated.note);
      setNoteSource("ai");
    } catch {
      reportError(
        `${VersionText.TEXT_VERSION_AI_NOTE}失败：${VersionText.TEXT_VERSION_SUMMARY_FAILED}`,
      );
    } finally {
      setIsSummarizing(false);
    }
  }, [client, namingVersionId, reportError, selected]);

  const confirm = useCallback(async (): Promise<void> => {
    if (!namingVersionId) return;
    beginAction();
    setSaving(true);
    try {
      const patch = {
        title: titleDraft.trim(),
        note: noteDraft.trim(),
        noteSource,
      };
      await client.updateVersion(namingVersionId, patch);
      setNamingVersionId(null);
      await refresh();
    } catch (error) {
      reportError(`${VersionText.TEXT_VERSION_SAVE_FAILED}：${describeError(error)}`);
    } finally {
      setSaving(false);
    }
  }, [
    beginAction,
    client,
    namingVersionId,
    noteDraft,
    noteSource,
    refresh,
    reportError,
    setSaving,
    titleDraft,
  ]);

  return {
    namingVersionId,
    titleDraft,
    noteDraft,
    isSummarizing,
    openNaming,
    closeNaming,
    changeTitle,
    changeNote,
    generate,
    confirm,
  };
}

interface PreviewFlowParams {
  client: TextVersionsClient;
  rows: TextVersionRow[];
  selected: VersionDocument | null;
  labelOf: (version: TextVersionRow) => string;
  beginAction: () => void;
  refresh: () => Promise<void>;
  reportError: (message: string) => void;
  reportNotice: (message: string) => void;
  addNodeToCanvas?: (input: { assetId: string; sourceNodeId: string }) => Promise<void>;
  nodeOps: NodeOpsClient | null;
}

interface PreviewFlow {
  targetVersion: TextVersionRow | undefined;
  olderVersion: TextVersionRow | undefined;
  newerVersion: TextVersionRow | undefined;
  diffEnabled: boolean;
  diffView: TextVersionDiff | null;
  pageContent: string;
  previewFailure: string | null;
  isPreviewPending: boolean;
  actionBusy: boolean;
  matchesCurrent: boolean;
  contentMissing: boolean;
  enterPreview: (versionId: string) => void;
  leavePreview: () => void;
  stepOlder: () => void;
  stepNewer: () => void;
  flipDiff: () => void;
  onBodyScroll: (event: UIEvent<HTMLDivElement>) => void;
  restoreTarget: () => Promise<void>;
  materializeTarget: () => Promise<void>;
}

/** 右栏预览：分页正文与差异页二选一；切版本时清掉三格缓存。 */
function usePreviewFlow({
  client,
  rows,
  selected,
  labelOf,
  beginAction,
  refresh,
  reportError,
  reportNotice,
  addNodeToCanvas,
  nodeOps,
}: PreviewFlowParams): PreviewFlow {
  const [previewTargetId, setPreviewTargetId] = useState<string | null>(null);
  const [diffEnabled, setDiffEnabled] = useState<boolean>(() => readDiffPreference());
  const [diffView, setDiffView] = useState<TextVersionDiff | null>(null);
  const [pageContent, setPageContent] = useState("");
  const [pageOffset, setPageOffset] = useState(0);
  const [pageEof, setPageEof] = useState(false);
  const [isPreviewPending, setIsPreviewPending] = useState(false);
  const [previewFailure, setPreviewFailure] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const pageLoadRef = useRef(false);

  // 换预览目标 ⇒ 差异、正文、分页游标作废，错误行也收掉。
  useEffect(() => {
    setDiffView(null);
    setPageContent("");
    setPageOffset(0);
    setPageEof(false);
    setPreviewFailure(null);
  }, [previewTargetId]);

  const loadPage = useCallback(
    async (versionId: string, offset: number): Promise<void> => {
      if (pageLoadRef.current) return;
      pageLoadRef.current = true;
      setIsPreviewPending(true);
      try {
        const page = await requestContentPage(client, versionId, offset);
        setPageContent((previous) => (offset === 0 ? page.content : previous + page.content));
        setPageEof(page.eof);
        setPageOffset(page.offset + page.length);
        setPreviewFailure(null);
      } catch (error) {
        setPreviewFailure(describeError(error));
      } finally {
        pageLoadRef.current = false;
        setIsPreviewPending(false);
      }
    },
    [client],
  );

  // 差异页：开关开着且手里还没有这一份差异时才拉；换目标由上面的重置清空。
  useEffect(() => {
    if (!previewTargetId || !diffEnabled || diffView) return;
    let live = true;
    const accept = (result: TextVersionDiff): void => {
      if (live) setDiffView(result);
    };
    const reject = (error: unknown): void => {
      if (live) setPreviewFailure(describeError(error));
    };
    const settle = (): void => {
      if (live) setIsPreviewPending(false);
    };
    setIsPreviewPending(true);
    client.diffVersion({ from: previewTargetId }).then(accept).catch(reject).finally(settle);
    return () => {
      live = false;
    };
  }, [client, diffEnabled, diffView, previewTargetId]);

  // 正文页：差异关着且第一页还没进来才拉。
  useEffect(() => {
    if (!previewTargetId || diffEnabled || pageOffset > 0) return;
    void loadPage(previewTargetId, 0);
  }, [diffEnabled, loadPage, pageOffset, previewTargetId]);

  const onBodyScroll = useCallback(
    (event: UIEvent<HTMLDivElement>): void => {
      if (!previewTargetId || diffEnabled || pageEof || pageLoadRef.current) return;
      const body = event.currentTarget;
      const distance = body.scrollHeight - body.scrollTop - body.clientHeight;
      if (distance > VersionText.TEXT_VERSION_SCROLL_LOAD_THRESHOLD_PX) return;
      void loadPage(previewTargetId, pageOffset);
    },
    [diffEnabled, loadPage, pageEof, pageOffset, previewTargetId],
  );

  const flipDiff = useCallback((): void => {
    setDiffEnabled((previous) => {
      const next = !previous;
      writeDiffPreference(next);
      return next;
    });
  }, []);

  const targetIndex = useMemo(
    () =>
      previewTargetId
        ? rows.findIndex((version) => version.id === previewTargetId)
        : -1,
    [previewTargetId, rows],
  );
  const targetVersion = targetIndex >= 0 ? rows[targetIndex] : undefined;
  const olderVersion = targetIndex >= 0 ? rows[targetIndex + 1] : undefined;
  const newerVersion = targetIndex > 0 ? rows[targetIndex - 1] : undefined;

  const enterPreview = useCallback(
    (versionId: string): void => {
      beginAction();
      setPreviewTargetId(versionId);
    },
    [beginAction],
  );

  const leavePreview = useCallback((): void => setPreviewTargetId(null), []);

  const stepOlder = useCallback((): void => {
    if (olderVersion) setPreviewTargetId(olderVersion.id);
  }, [olderVersion]);

  const stepNewer = useCallback((): void => {
    if (newerVersion) setPreviewTargetId(newerVersion.id);
  }, [newerVersion]);

  const restoreTarget = useCallback(async (): Promise<void> => {
    if (!targetVersion || !selected) return;
    beginAction();
    setActionBusy(true);
    try {
      const restored = await client.restoreVersion(targetVersion.id, {
        nodeId: selected.nodeId,
        // 备注点名被恢复的那一版：快照里装的是「即将被替换的现场」。
        autoSnapshotNote: VersionText.restoreTargetNote(labelOf(targetVersion)),
      });
      await refresh();
      reportNotice(
        restored?.autoSnapshot
          ? VersionText.TEXT_VERSION_RESTORED_WITH_SNAPSHOT
          : VersionText.TEXT_VERSION_RESTORED,
      );
      setPreviewTargetId(null);
    } catch {
      reportError(VersionText.TEXT_VERSION_RESTORE_FAILED);
    } finally {
      setActionBusy(false);
    }
  }, [
    beginAction,
    client,
    labelOf,
    refresh,
    reportError,
    reportNotice,
    selected,
    targetVersion,
  ]);

  const materializeTarget = useCallback(async (): Promise<void> => {
    if (!targetVersion || !selected) return;
    beginAction();
    setActionBusy(true);
    try {
      const created = await client.materializeVersion(targetVersion.id);
      if (!created?.ok) {
        reportError(VersionText.TEXT_VERSION_COPY_FAILED);
        return;
      }
      const placement = { sourceNodeId: selected.nodeId, assetId: created.assetId };
      // 第二跳失败不炸：新 md 已入册，摆位失败只留错误行（与物化结果分开报）。
      if (addNodeToCanvas) {
        await addNodeToCanvas(placement);
      } else if (nodeOps) {
        await nodeOps.addNode(placement);
      }
      reportNotice(VersionText.TEXT_VERSION_COPIED_TO_CANVAS);
    } catch {
      reportError(VersionText.TEXT_VERSION_COPY_FAILED);
    } finally {
      setActionBusy(false);
    }
  }, [
    addNodeToCanvas,
    beginAction,
    client,
    nodeOps,
    reportError,
    reportNotice,
    selected,
    targetVersion,
  ]);

  const matchesCurrent = diffView !== null && diffView.total === 0;
  const contentMissing = targetVersion?.objectState === "missing";

  return {
    targetVersion,
    olderVersion,
    newerVersion,
    diffEnabled,
    diffView,
    pageContent,
    previewFailure,
    isPreviewPending,
    actionBusy,
    matchesCurrent,
    contentMissing,
    enterPreview,
    leavePreview,
    stepOlder,
    stepNewer,
    flipDiff,
    onBodyScroll,
    restoreTarget,
    materializeTarget,
  };
}

function PanelHeading() {
  return (
    <header className={styles.header}>
      <h2 className={styles.title}>{VersionText.TEXT_VERSION_PANEL_TITLE}</h2>
      <p className={styles.subtitle}>{VersionText.TEXT_VERSION_PANEL_SUBTITLE}</p>
    </header>
  );
}

interface DocumentToolbarProps {
  documents: VersionDocument[];
  selectedPath: string;
  saveDisabled: boolean;
  saveTitle: string;
  onSelectDocument: (path: string) => void;
  onSave: () => void;
  onReload: () => void;
}

function DocumentToolbar({
  documents,
  selectedPath,
  saveDisabled,
  saveTitle,
  onSelectDocument,
  onSave,
  onReload,
}: DocumentToolbarProps) {
  return (
    <div className={styles.toolbarRow}>
      <label className={styles.documentLabel}>
        {VersionText.TEXT_VERSION_DOCUMENT_LABEL}
        <NativeSelect
          data-testid="version-document-select"
          className={styles.documentSelect}
          value={selectedPath}
          onChange={(event) => onSelectDocument(event.target.value)}
        >
          {documents.length === 0 ? (
            <NativeSelectOption value="">
              {VersionText.TEXT_VERSION_DOCUMENT_EMPTY}
            </NativeSelectOption>
          ) : null}
          {documents.map((document) => (
            <NativeSelectOption value={document.path} key={document.path}>
              {document.name}（{document.path}）
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </label>
      <Button
        type="button"
        title={saveTitle}
        data-testid="version-save"
        variant="secondary"
        size="sm"
        disabled={saveDisabled}
        onClick={onSave}
      >
        {VersionText.TEXT_VERSION_SAVE_TITLE}
      </Button>
      <Button
        type="button"
        data-testid="version-reload"
        variant="ghost"
        size="sm"
        onClick={onReload}
      >
        {VersionText.TEXT_VERSION_DOCUMENT_RELOAD}
      </Button>
    </div>
  );
}

interface PanelStatusProps {
  documentsError: string | null;
  notice: string | null;
  errorText: string | null;
}

function PanelStatusMessages({ documentsError, notice, errorText }: PanelStatusProps) {
  return (
    <>
      {documentsError !== null ? (
        <p data-testid="version-documents-error" className={styles.documentsError}>
          {documentsError}
        </p>
      ) : null}
      {notice !== null ? (
        <p role="status" data-testid="version-notice" className={styles.notice}>
          {notice}
        </p>
      ) : null}
      {errorText !== null ? (
        <p role="alert" data-testid="version-error" className={styles.alert}>
          {errorText}
        </p>
      ) : null}
    </>
  );
}

interface HistoryRowProps {
  version: TextVersionRow;
  index: number;
  displayNote: string;
  label: string;
  showCurrentTag: boolean;
  onOpen: (versionId: string) => void;
  onRename: (version: TextVersionRow) => void;
}

function HistoryRow({
  version,
  index,
  displayNote,
  label,
  showCurrentTag,
  onOpen,
  onRename,
}: HistoryRowProps) {
  return (
    <div
      role="button"
      tabIndex={0}
      data-testid={rowTestId(version.id)}
      className={styles.row}
      onClick={() => onOpen(version.id)}
      onKeyDown={(event) => runRowActivation(event, () => onOpen(version.id))}
    >
      <div className={styles.rowTop}>
        <span className={styles.rowLabel}>{label}</span>
        {index === 0 && showCurrentTag ? (
          <span data-testid={currentTagTestId(version.id)} className={styles.currentTag}>
            {VersionText.TEXT_VERSION_CURRENT_TAG}
          </span>
        ) : null}
        <button
          type="button"
          title={VersionText.TEXT_VERSION_NAME_LABEL}
          aria-label={VersionText.TEXT_VERSION_NAME_LABEL}
          data-testid={renameTestId(version.id)}
          className={styles.renameButton}
          onClick={(event) => {
            // 命名钮吞冒泡：点它只开命名卡，不顺手进预览。
            event.stopPropagation();
            onRename(version);
          }}
        >
          <Pencil aria-hidden="true" size={12} />
        </button>
      </div>
      {displayNote !== "" ? (
        <p className={styles.rowNote} title={displayNote}>
          {displayNote}
        </p>
      ) : null}
      <p className={styles.rowTime}>{VersionText.formatVersionTimestamp(version.createdAt)}</p>
    </div>
  );
}

interface HistoryColumnProps {
  rows: TextVersionRow[];
  isListing: boolean;
  dirtyFlag: boolean | undefined;
  labelOf: (version: TextVersionRow) => string;
  onOpen: (versionId: string) => void;
  onRename: (version: TextVersionRow) => void;
}

function HistoryColumn({
  rows,
  isListing,
  dirtyFlag,
  labelOf,
  onOpen,
  onRename,
}: HistoryColumnProps) {
  const showCurrentTag = VersionText.shouldShowCurrentVersionTag(dirtyFlag);
  return (
    <section className={styles.column}>
      <header className={styles.historyHeader}>
        <History aria-hidden="true" size={14} className={styles.historyIcon} />
        <span className={styles.historyTitle}>
          {VersionText.TEXT_VERSION_HISTORY_TITLE}
        </span>
        <span className={styles.historyCount}>{rows.length}</span>
        {isListing ? (
          <span className={styles.historyLoading}>{VersionText.TEXT_VERSION_LOADING}</span>
        ) : null}
      </header>

      {rows.length === 0 && !isListing ? (
        <p className={styles.empty}>{VersionText.TEXT_VERSION_EMPTY}</p>
      ) : null}

      {rows.map((version, index) => (
        <HistoryRow
          key={version.id}
          version={version}
          index={index}
          label={labelOf(version)}
          displayNote={historyNoteOf(version, rows, labelOf)}
          showCurrentTag={showCurrentTag}
          onOpen={onOpen}
          onRename={onRename}
        />
      ))}
    </section>
  );
}

function DiffStack({ diff }: { diff: TextVersionDiff | null }) {
  return (
    <div className={styles.diffStack}>
      {diff !== null && diff.hunks.length === 0 ? (
        <p className={styles.noChanges}>{VersionText.TEXT_VERSION_NO_CHANGES}</p>
      ) : null}
      {(diff?.hunks ?? []).map((hunk) => (
        <div key={`${hunk.oldStart}-${hunk.newStart}`} className={styles.hunkCard}>
          <div className={styles.hunkHeader}>{hunkHeaderText(hunk)}</div>
          <div className={styles.hunkBody}>
            {hunk.lines.map((line, lineIndex) => (
              <div
                key={`${hunk.oldStart}-${hunk.newStart}-${lineIndex}`}
                className={diffLineClassName(line.kind)}
              >
                <span className={styles.lineNumber}>{line.oldLine ?? ""}</span>
                <span className={styles.lineNumber}>{line.newLine ?? ""}</span>
                <span className={styles.lineMarker}>{diffMarker(line.kind)}</span>
                <span className={styles.lineText}>{line.text}</span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

interface PreviewColumnProps {
  targetVersion: TextVersionRow | undefined;
  olderEnabled: boolean;
  newerEnabled: boolean;
  label: string;
  diffEnabled: boolean;
  diffView: TextVersionDiff | null;
  pageContent: string;
  previewFailure: string | null;
  isPreviewPending: boolean;
  actionBusy: boolean;
  matchesCurrent: boolean;
  contentMissing: boolean;
  onBack: () => void;
  onOlder: () => void;
  onNewer: () => void;
  onFlipDiff: () => void;
  onCopy: () => void;
  onRestore: () => void;
  onBodyScroll: (event: UIEvent<HTMLDivElement>) => void;
}

function PreviewColumn({
  targetVersion,
  olderEnabled,
  newerEnabled,
  label,
  diffEnabled,
  diffView,
  pageContent,
  previewFailure,
  isPreviewPending,
  actionBusy,
  matchesCurrent,
  contentMissing,
  onBack,
  onOlder,
  onNewer,
  onFlipDiff,
  onCopy,
  onRestore,
  onBodyScroll,
}: PreviewColumnProps) {
  if (!targetVersion) {
    return (
      <section className={styles.column}>
        <p className={styles.previewPlaceholder}>
          选一条版本看内容与差异（点历史列表那一行进入预览）
        </p>
      </section>
    );
  }

  return (
    <section className={styles.column}>
      <div className={styles.previewHeadingRow}>
        <Button
          type="button"
          data-testid="version-preview-back"
          variant="ghost"
          size="sm"
          onClick={onBack}
        >
          <ChevronLeft aria-hidden="true" />
          {VersionText.TEXT_VERSION_BACK_LABEL}
        </Button>
        <span className={styles.previewLabel}>{label}</span>
        <Button
          type="button"
          title={VersionText.TEXT_VERSION_PREVIOUS_LABEL}
          data-testid="version-preview-previous"
          disabled={!olderEnabled}
          variant="ghost"
          size="sm"
          onClick={onOlder}
        >
          <ChevronLeft aria-hidden="true" />
        </Button>
        <Button
          type="button"
          title={VersionText.TEXT_VERSION_NEXT_LABEL}
          data-testid="version-preview-next"
          disabled={!newerEnabled}
          variant="ghost"
          size="sm"
          onClick={onNewer}
        >
          <ChevronRight aria-hidden="true" />
        </Button>
      </div>

      <div className={styles.previewHeadingRow}>
        <Button
          type="button"
          aria-pressed={diffEnabled}
          data-testid="version-diff-toggle"
          variant={diffEnabled ? "default" : "secondary"}
          size="sm"
          onClick={onFlipDiff}
        >
          <GitCompare aria-hidden="true" />
          {VersionText.TEXT_VERSION_DIFF_TOGGLE_LABEL}
        </Button>
        <Button
          type="button"
          data-testid="version-copy-to-canvas"
          disabled={actionBusy || contentMissing}
          variant="secondary"
          size="sm"
          onClick={onCopy}
        >
          <Copy aria-hidden="true" />
          {VersionText.TEXT_VERSION_COPY_TO_CANVAS_LABEL}
        </Button>
        <Button
          type="button"
          data-testid="version-restore"
          disabled={actionBusy || contentMissing || matchesCurrent}
          variant="secondary"
          size="sm"
          onClick={onRestore}
        >
          <RotateCcw aria-hidden="true" />
          {matchesCurrent
            ? VersionText.TEXT_VERSION_RESTORE_NO_CHANGES
            : VersionText.TEXT_VERSION_RESTORE_LABEL}
        </Button>
      </div>

      {contentMissing ? (
        <p className={styles.contentMissing}>{VersionText.TEXT_VERSION_CONTENT_MISSING_HINT}</p>
      ) : null}
      {diffEnabled && diffView !== null && (diffView.truncated || diffView.coarse) ? (
        <p className={styles.contentMissing}>
          {diffView.coarse
            ? VersionText.TEXT_VERSION_DIFF_COARSE
            : VersionText.textVersionDiffTruncatedNotice(diffView.hunks.length)}
        </p>
      ) : null}

      <div
        data-testid="version-preview-body"
        className={styles.previewBody}
        onScroll={onBodyScroll}
      >
        {previewFailure !== null ? <p className={styles.alert}>{previewFailure}</p> : null}
        {previewFailure === null && diffEnabled ? <DiffStack diff={diffView} /> : null}
        {previewFailure === null && !diffEnabled ? (
          <pre className={styles.contentPre}>{pageContent}</pre>
        ) : null}
        {isPreviewPending ? (
          <p className={styles.previewLoading}>{VersionText.TEXT_VERSION_LOADING}</p>
        ) : null}
      </div>
    </section>
  );
}

interface NamingCardProps {
  titleDraft: string;
  noteDraft: string;
  isSummarizing: boolean;
  isSaving: boolean;
  onTitleChange: (value: string) => void;
  onNoteChange: (value: string) => void;
  onGenerate: () => void;
  onCancel: () => void;
  onConfirm: () => void;
}

function NamingCard({
  titleDraft,
  noteDraft,
  isSummarizing,
  isSaving,
  onTitleChange,
  onNoteChange,
  onGenerate,
  onCancel,
  onConfirm,
}: NamingCardProps) {
  return (
    <div data-testid="version-name-dialog" className={styles.namingCard}>
      <p className={styles.namingTitle}>{VersionText.TEXT_VERSION_NAME_DIALOG_TITLE}</p>
      <label className={styles.fieldLabel}>
        {VersionText.TEXT_VERSION_TITLE_FIELD_LABEL}
        <input
          data-testid="version-title-input"
          className={styles.titleInput}
          value={titleDraft}
          maxLength={VersionText.TEXT_VERSION_TITLE_MAX_CHARS}
          onChange={(event) => onTitleChange(event.target.value)}
        />
      </label>
      <label className={styles.fieldLabel}>
        {VersionText.TEXT_VERSION_NOTE_FIELD_LABEL}
        <textarea
          data-testid="version-note-input"
          className={styles.noteInput}
          value={noteDraft}
          rows={4}
          maxLength={VersionText.TEXT_VERSION_NOTE_MAX_CHARS}
          placeholder={VersionText.TEXT_VERSION_NOTE_PLACEHOLDER}
          onChange={(event) => onNoteChange(event.target.value)}
        />
      </label>
      <div className={styles.actionRow}>
        <Button
          type="button"
          data-testid="version-ai-note"
          disabled={isSummarizing}
          variant="secondary"
          size="sm"
          onClick={onGenerate}
        >
          <Sparkles aria-hidden="true" />
          {isSummarizing
            ? VersionText.TEXT_VERSION_AI_NOTE_GENERATING
            : VersionText.TEXT_VERSION_AI_NOTE}
        </Button>
        <Button
          type="button"
          data-testid="version-name-cancel"
          disabled={isSaving}
          variant="ghost"
          size="sm"
          onClick={onCancel}
        >
          取消
        </Button>
        <Button
          type="button"
          data-testid="version-name-confirm"
          disabled={isSaving}
          variant="default"
          size="sm"
          onClick={onConfirm}
        >
          保存
        </Button>
      </div>
    </div>
  );
}

export function TextVersionPanel({
  client,
  documents,
  documentsError = null,
  onReloadDocuments,
  loadCurrentContent,
  addNodeToCanvas,
}: TextVersionPanelProps) {
  const { selectedPath, selected, chooseDocument } = useSelectedDocument(documents);
  const readCurrentContent = useContentReader(loadCurrentContent);
  const nodeOps = useNodeOpsClient(addNodeToCanvas);
  const {
    rows,
    dirtyFlag,
    isListing,
    errorText,
    notice,
    clearAlerts,
    reportError,
    reportNotice,
    refresh,
  } = useVersionCatalog(client, selected, readCurrentContent);
  const [isSaving, setIsSaving] = useState(false);
  const labelOf = useMemo(() => makeVersionLabeler(rows), [rows]);

  const naming = useNamingFlow({
    client,
    selected,
    refresh,
    beginAction: clearAlerts,
    reportError,
    setSaving: setIsSaving,
  });

  const preview = usePreviewFlow({
    client,
    rows,
    selected,
    labelOf,
    beginAction: clearAlerts,
    refresh,
    reportError,
    reportNotice,
    addNodeToCanvas,
    nodeOps,
  });

  const handleSave = useCallback(async (): Promise<void> => {
    if (!selected) return;
    clearAlerts();
    setIsSaving(true);
    try {
      const request = { nodeId: selected.nodeId, path: selected.path };
      const saved = await client.saveVersion(request);
      await refresh();
      if (!saved?.ok) {
        reportError(VersionText.TEXT_VERSION_SAVE_FAILED);
        return;
      }
      // 保存成功原是一条带「命名」动作的 toast；本仓无 toast 层，落成一条状态行。
      reportNotice(`${VersionText.TEXT_VERSION_SAVE_TITLE} · 已保存版本`);
    } catch (error) {
      reportError(`${VersionText.TEXT_VERSION_SAVE_FAILED}：${describeError(error)}`);
    } finally {
      setIsSaving(false);
    }
  }, [clearAlerts, client, refresh, reportError, reportNotice, selected]);

  const handleReload = useCallback((): void => {
    clearAlerts();
    onReloadDocuments?.();
    void refresh();
  }, [clearAlerts, onReloadDocuments, refresh]);

  const selectDocument = useCallback(
    (path: string): void => {
      chooseDocument(path);
      preview.leavePreview();
    },
    [chooseDocument, preview.leavePreview],
  );

  const saveDisabledForNoChanges = VersionText.shouldDisableVersionSave({
    dirty: dirtyFlag,
    hasVersions: rows.length > 0,
  });
  const saveDisabled = selected === null || isSaving || saveDisabledForNoChanges;

  return (
    <div className={styles.root} data-testid="version-panel">
      <PanelHeading />
      <DocumentToolbar
        documents={documents}
        selectedPath={selectedPath}
        saveDisabled={saveDisabled}
        saveTitle={
          saveDisabledForNoChanges
            ? VersionText.TEXT_VERSION_SAVE_NO_CHANGES
            : VersionText.TEXT_VERSION_SAVE_TITLE
        }
        onSelectDocument={selectDocument}
        onSave={() => void handleSave()}
        onReload={handleReload}
      />
      <PanelStatusMessages
        documentsError={documentsError}
        notice={notice}
        errorText={errorText}
      />

      <div className={styles.body}>
        <HistoryColumn
          rows={rows}
          isListing={isListing}
          dirtyFlag={dirtyFlag}
          labelOf={labelOf}
          onOpen={preview.enterPreview}
          onRename={naming.openNaming}
        />

        <PreviewColumn
          targetVersion={preview.targetVersion}
          olderEnabled={preview.olderVersion !== undefined}
          newerEnabled={preview.newerVersion !== undefined}
          label={preview.targetVersion ? labelOf(preview.targetVersion) : ""}
          diffEnabled={preview.diffEnabled}
          diffView={preview.diffView}
          pageContent={preview.pageContent}
          previewFailure={preview.previewFailure}
          isPreviewPending={preview.isPreviewPending}
          actionBusy={preview.actionBusy}
          matchesCurrent={preview.matchesCurrent}
          contentMissing={preview.contentMissing}
          onBack={preview.leavePreview}
          onOlder={preview.stepOlder}
          onNewer={preview.stepNewer}
          onFlipDiff={preview.flipDiff}
          onCopy={() => void preview.materializeTarget()}
          onRestore={() => void preview.restoreTarget()}
          onBodyScroll={preview.onBodyScroll}
        />
      </div>

      {naming.namingVersionId !== null ? (
        <NamingCard
          titleDraft={naming.titleDraft}
          noteDraft={naming.noteDraft}
          isSummarizing={naming.isSummarizing}
          isSaving={isSaving}
          onTitleChange={naming.changeTitle}
          onNoteChange={naming.changeNote}
          onGenerate={() => void naming.generate()}
          onCancel={naming.closeNaming}
          onConfirm={() => void naming.confirm()}
        />
      ) : null}
    </div>
  );
}
