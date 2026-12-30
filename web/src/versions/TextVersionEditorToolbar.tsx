/** 全屏文本编辑器工具条上的版本两件钮：历史下拉 ＋ 保存版本（含命名对话框）。
 *
 * 接线形状：宿主（编辑器）给 `path`/`nodeId`/脏值账本/正文读取器/存前冲刷器；
 * 本钩子返回 `toolbarButtons`（无 path 时为 null，即整个版本面不出现）、
 * `dialog`（命名框，挂在编辑器同一棵 React 树里）与 `versionSaving`（状态胶囊读它）。
 *
 * 几个已记录的呈现选择：
 * - 成功通知原为 toast，本仓无 toast 层 ⇒ 落成内联 `role="status"` 行，带「命名」动作，
 *   2 秒自动收掉；
 * - 历史行只读（不做点击进预览），行列上只保留「命名」一枚钮；
 * - 清单拉取失败按仓规落 `console.error`，界面上仍呈现空态（不把错误糊到用户脸上）；
 * - 浮层是全屏壳的客人：壳在 z 10100，下拉与对话框分别抬到 10101/10100 才不被压。
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { History, Pencil, Save, Sparkles } from "lucide-react";

import { Button } from "../components/ui/button";
import { Dialog, DialogContent } from "../components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";
import { resolveGatewayBaseUrl } from "../canvas/constants";
import * as VersionText from "./textVersionConstants";
import type { TextVersionRow, TextVersionSummary } from "./textVersionConstants";
import { createTextVersionsClient, type TextVersionsClient } from "./textVersionsApi";
import { useVersionBaselineDirtySync, type TextDocumentDirty } from "./textVersionDirty";

/** 保存成功通知的自散时长（与 toast 的 2 秒对齐）。 */
const TEXT_VERSION_SAVED_NOTICE_MS = 2000;

/** 历史下拉里「打开版本面板」动作的文案；宿主没传回调时整条动作不渲染。 */
const TEXT_VERSION_PANEL_OPEN_LABEL = "打开版本面板";

const styles = {
  iconButton: "size-7 text-muted-foreground",
  menuContent: "z-[10101] w-64",
  menuEmpty: "px-3 py-6 text-center text-xs opacity-60",
  menuRow: "flex shrink-0 flex-col items-start gap-0.5 rounded-xs px-2 py-1.5",
  menuRowTop: "flex w-full items-center gap-1.5",
  menuLabel: "min-w-0 flex-1 truncate text-[13px]",
  menuCurrentTag:
    "shrink-0 rounded-xs bg-foreground px-1.5 py-0.5 text-[10px] leading-none text-background",
  renameButton:
    "shrink-0 cursor-pointer rounded-xs border-0 bg-transparent p-0.5 font-sans text-muted-foreground hover:text-foreground",
  menuNote: "w-full truncate text-[11px] text-muted-foreground",
  menuTime: "text-[11px] opacity-60",
  dialogContent: "z-[10101] max-w-md gap-4",
  dialogOverlay: "z-[10100]",
  dialogTitle: "text-sm font-medium",
  dialogBody: "flex flex-col gap-4",
  field: "flex flex-col gap-1.5",
  fieldHeader: "flex items-center justify-between",
  fieldLabel: "text-xs text-muted-foreground",
  aiButton:
    "flex cursor-pointer items-center gap-1 rounded-md border-0 bg-transparent px-1.5 py-0.5 font-sans text-xs text-muted-foreground hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50",
  titleInput:
    "h-8 w-full rounded-sm border border-border bg-background px-2.5 text-xs text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-ring",
  noteInput:
    "w-full resize-none rounded-sm border border-border bg-background px-2.5 py-2 text-xs text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-ring",
  generateError: "text-xs text-destructive",
  dialogFooter: "flex items-center justify-end gap-2",
  savedNotice: "flex items-center gap-1 text-[11px] text-muted-foreground",
  noticeRename:
    "cursor-pointer border-0 bg-transparent p-0 font-sans text-[11px] text-foreground underline underline-offset-2",
  saveError: "text-[11px] text-destructive",
} as const;

/** 命名输入（对话框确认时交给保存链的三格）。 */
export interface TextVersionNameInput {
  title: string;
  note: string;
  noteSource: "manual" | "ai";
}

export interface UseTextVersionEditorPanelOptions {
  /** 版本键的边界拼法（渲染端恒发 path；后端以 assetId 为键、双拼法都收）。 */
  path?: string;
  /** 存版本体里的 nodeId（后端落位/追溯用）。 */
  nodeId?: string;
  /** 存版本前冲一次草稿落盘。 */
  flushBeforeSave?: () => Promise<void>;
  /** 编辑器的脏值账本。 */
  dirty?: TextDocumentDirty;
  /** 读当前正文（脏值基线对账用）。 */
  getContent?: () => string;
  /** 注入用（测试给替身）；缺省按网关基址自建。 */
  client?: TextVersionsClient;
  /** 宿主接「打开版本面板」入口；不给 ⇒ 下拉里不出现该动作（DOM 与旧形状一致）。 */
  onOpenVersionPanel?: () => void;
}

export interface TextVersionEditorPanel {
  versionSaving: boolean;
  /** null ＝ 版本面不可用（无 path／无客户端）。 */
  toolbarButtons: ReactNode;
  dialog: ReactNode;
  /** 本钩子实际使用的客户端（含缺省自建那一份）；宿主的面板与工具条共用同一个。 */
  client: TextVersionsClient;
}

/** 标签解析器：版本号表一次建好，逐行取位置号兜底。 */
function makeLabelResolver(
  versions: readonly TextVersionRow[],
): (version: TextVersionRow) => string {
  const numbers = VersionText.textVersionNumbers(versions);
  const fallbackPosition = versions.length + 1;
  return (version: TextVersionRow): string => {
    const position = numbers.get(version.id) ?? fallbackPosition;
    return VersionText.resolveTextVersionLabel(version, position);
  };
}

/** 某条恢复动作指向的源版本；不是恢复行或缺源 id 时没有。 */
function sourceVersionOf(
  version: TextVersionRow,
  versions: readonly TextVersionRow[],
): TextVersionRow | undefined {
  if (version.origin !== "restore") return undefined;
  const sourceId = version.restoredFromVersionId;
  if (!sourceId) return undefined;
  return versions.find((row) => row.id === sourceId);
}

/** 恢复动作留下的通用备注 → 点名来源版本的契约文案；其余保持不变。 */
function menuNoteOf(
  version: TextVersionRow,
  versions: readonly TextVersionRow[],
  labelOf: (row: TextVersionRow) => string,
): string {
  const stored = version.note.trim();
  if (!VersionText.isRestoreOperationNote(stored)) return stored;
  const source = sourceVersionOf(version, versions);
  return source ? VersionText.restoreTargetNote(labelOf(source)) : stored;
}

interface GeneratedTextSink {
  setTitle: (value: string) => void;
  setNote: (value: string) => void;
  markFromAi: () => void;
}

/** 把 AI 回体填进命名表单：两份都空＝没生成出东西，返回 false 让调用方报错。 */
function applyGeneratedText(
  summary: TextVersionSummary | null | undefined,
  sink: GeneratedTextSink,
): boolean {
  if (!summary) return false;
  const { title, note } = summary;
  if (!title && !note) return false;
  if (title) sink.setTitle(title);
  if (note) sink.setNote(note);
  sink.markFromAi();
  return true;
}

interface VersionFormSeed {
  title: string;
  note: string;
  noteSource: "manual" | "ai";
}

/** 对话框打开时要吃的这一版三格；`noteSource` 归一成两档。 */
function dialogFormOf(version: TextVersionRow): VersionFormSeed {
  return {
    title: version.title,
    note: version.note,
    noteSource: version.noteSource === "ai" ? "ai" : "manual",
  };
}

interface VersionHistoryMenuProps {
  versions: TextVersionRow[];
  labelOf: (version: TextVersionRow) => string;
  showCurrentTag: boolean;
  onRename: (version: TextVersionRow) => void;
  /** 「历史版本」触发钮的 ref——命名框关闭后把焦点还到这里。 */
  triggerRef?: RefObject<HTMLButtonElement | null>;
  /** 版本面板入口；不给 ⇒ 菜单动作不渲染。 */
  onOpenVersionPanel?: () => void;
}

interface HistoryMenuEntryProps {
  version: TextVersionRow;
  index: number;
  label: string;
  note: string;
  showCurrentTag: boolean;
  onRename: (version: TextVersionRow) => void;
}

function HistoryMenuEntry({
  version,
  index,
  label,
  note,
  showCurrentTag,
  onRename,
}: HistoryMenuEntryProps) {
  return (
    <div className={styles.menuRow}>
      <div className={styles.menuRowTop}>
        <span className={styles.menuLabel}>{label}</span>
        {index === 0 && showCurrentTag ? (
          <span className={styles.menuCurrentTag}>{VersionText.TEXT_VERSION_CURRENT_TAG}</span>
        ) : null}
        <button
          type="button"
          aria-label={VersionText.TEXT_VERSION_NAME_LABEL}
          title={VersionText.TEXT_VERSION_NAME_LABEL}
          data-action-ui-id="canvas-text-version-rename"
          onClick={(event) => {
            // 命名钮吞冒泡（不把点击带给下拉壳）；收菜单与开命名框由上层一起做。
            event.stopPropagation();
            onRename(version);
          }}
          className={styles.renameButton}
        >
          <Pencil size={12} strokeWidth={1.5} aria-hidden="true" />
        </button>
      </div>
      {note !== "" ? (
        <span className={styles.menuNote} title={note}>
          {note}
        </span>
      ) : null}
      <span className={styles.menuTime}>
        {VersionText.formatVersionTimestamp(version.createdAt)}
      </span>
    </div>
  );
}

/** 历史下拉：行不是可点条目（无 cursor-pointer、无单击面），只有「命名」是动作。 */
function VersionHistoryMenu({
  versions,
  labelOf,
  showCurrentTag,
  onRename,
  triggerRef,
  onOpenVersionPanel,
}: VersionHistoryMenuProps) {
  const [open, setOpen] = useState(false);
  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          ref={triggerRef}
          title={VersionText.TEXT_VERSION_HISTORY_TITLE}
          data-action-ui-id="canvas-text-version-history"
          data-testid="canvas-text-version-history-trigger"
          variant="ghost"
          size="icon"
          className={styles.iconButton}
        >
          <History size={16} strokeWidth={1.5} aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className={styles.menuContent}>
        {versions.length === 0 ? (
          <div className={styles.menuEmpty}>{VersionText.TEXT_VERSION_EMPTY}</div>
        ) : (
          versions.map((version, index) => (
            <HistoryMenuEntry
              key={version.id}
              version={version}
              index={index}
              label={labelOf(version)}
              note={menuNoteOf(version, versions, labelOf)}
              showCurrentTag={showCurrentTag}
              onRename={(target) => {
                setOpen(false);
                onRename(target);
              }}
            />
          ))
        )}
        {onOpenVersionPanel !== undefined ? (
          <DropdownMenuItem
            data-action-ui-id="canvas-text-version-panel"
            data-testid="canvas-text-version-panel-open"
            onSelect={() => {
              // Why 先收下拉再开宿主：两条动作都从菜单里发起，固定顺序才能保证
              // 菜单的焦点归还先跑完，面板随后接管焦点（否则下拉会浮在面板之上）。
              setOpen(false);
              onOpenVersionPanel();
            }}
          >
            {TEXT_VERSION_PANEL_OPEN_LABEL}
          </DropdownMenuItem>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

interface NameTextVersionDialogProps {
  version: TextVersionRow | null;
  /** 该版当前标签（标题输入的 placeholder）。 */
  fallbackLabel: string;
  saving: boolean;
  onClose: () => void;
  onConfirm: (input: TextVersionNameInput) => void;
  onGenerate: () => Promise<TextVersionSummary>;
  /** 关闭时把焦点还给版本历史入口。 */
  returnFocus?: () => HTMLElement | null;
}

function NameTextVersionDialog({
  version,
  fallbackLabel,
  saving,
  onClose,
  onConfirm,
  onGenerate,
  returnFocus,
}: NameTextVersionDialogProps) {
  const [titleDraft, setTitleDraft] = useState("");
  const [noteDraft, setNoteDraft] = useState("");
  const [noteSource, setNoteSource] = useState<"manual" | "ai">("manual");
  const [isSummarizing, setIsSummarizing] = useState(false);
  const [summaryFailure, setSummaryFailure] = useState<string | null>(null);
  const versionId = version?.id ?? null;

  // Why 只认版本 id：同一版被刷新替换成新回体时，不拿服务端值覆盖用户手里的草稿。
  useEffect(() => {
    if (!version) return;
    const seed = dialogFormOf(version);
    setTitleDraft(seed.title);
    setNoteDraft(seed.note);
    setNoteSource(seed.noteSource);
    setIsSummarizing(false);
    setSummaryFailure(null);
  }, [versionId]);

  const runGenerate = async (): Promise<void> => {
    setIsSummarizing(true);
    setSummaryFailure(null);
    try {
      const summary = await onGenerate();
      const applied = applyGeneratedText(summary, {
        setTitle: setTitleDraft,
        setNote: setNoteDraft,
        markFromAi: () => setNoteSource("ai"),
      });
      if (!applied) setSummaryFailure(VersionText.TEXT_VERSION_AI_NOTE_FAILED);
    } catch {
      setSummaryFailure(VersionText.TEXT_VERSION_AI_NOTE_FAILED);
    } finally {
      setIsSummarizing(false);
    }
  };

  return (
    <Dialog
      open={version !== null}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent
        overlayProps={{ className: styles.dialogOverlay }}
        data-action-ui-id="canvas-text-version-dialog"
        returnFocus={returnFocus}
        className={styles.dialogContent}
      >
        <h2 className={styles.dialogTitle}>{VersionText.TEXT_VERSION_NAME_DIALOG_TITLE}</h2>
        <div className={styles.dialogBody}>
          <div className={styles.field}>
            <div className={styles.fieldHeader}>
              <label htmlFor="text-version-title" className={styles.fieldLabel}>
                {VersionText.TEXT_VERSION_TITLE_FIELD_LABEL}
              </label>
              <button
                type="button"
                data-action-ui-id="canvas-text-version-ai-note"
                onClick={() => void runGenerate()}
                disabled={isSummarizing}
                className={styles.aiButton}
              >
                <Sparkles size={13} strokeWidth={1.5} aria-hidden="true" />
                {isSummarizing
                  ? VersionText.TEXT_VERSION_AI_NOTE_GENERATING
                  : VersionText.TEXT_VERSION_AI_NOTE}
              </button>
            </div>
            <input
              id="text-version-title"
              data-action-ui-id="canvas-text-version-title"
              value={titleDraft}
              maxLength={VersionText.TEXT_VERSION_TITLE_MAX_CHARS}
              placeholder={fallbackLabel}
              onChange={(event) => setTitleDraft(event.target.value)}
              className={styles.titleInput}
            />
          </div>
          <div className={styles.field}>
            <label htmlFor="text-version-note" className={styles.fieldLabel}>
              {VersionText.TEXT_VERSION_NOTE_FIELD_LABEL}
            </label>
            <textarea
              id="text-version-note"
              rows={4}
              data-action-ui-id="canvas-text-version-note"
              value={noteDraft}
              maxLength={VersionText.TEXT_VERSION_NOTE_MAX_CHARS}
              placeholder={VersionText.TEXT_VERSION_NOTE_PLACEHOLDER}
              onChange={(event) => {
                setNoteDraft(event.target.value);
                setNoteSource("manual");
              }}
              className={styles.noteInput}
            />
          </div>
          {summaryFailure !== null ? (
            <p role="alert" className={styles.generateError}>
              {summaryFailure}
            </p>
          ) : null}
        </div>
        <div className={styles.dialogFooter}>
          <Button
            variant="secondary"
            type="button"
            size="sm"
            onClick={onClose}
            disabled={saving}
          >
            取消
          </Button>
          <Button
            data-action-ui-id="canvas-text-version-confirm"
            type="button"
            size="sm"
            onClick={() => onConfirm({ title: titleDraft.trim(), note: noteDraft.trim(), noteSource })}
            disabled={saving}
          >
            {saving ? VersionText.TEXT_VERSION_SAVING_LABEL : VersionText.TEXT_VERSION_CONFIRM_SAVE}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

interface VersionCatalogState {
  rows: TextVersionRow[];
  isListing: boolean;
  refresh: () => Promise<void>;
}

/** 清单拉取：请求票号防「慢回体盖新回体」；失败呈现空态＋日志。 */
function useVersionCatalog(
  client: TextVersionsClient,
  path: string | undefined,
): VersionCatalogState {
  const [rows, setRows] = useState<TextVersionRow[]>([]);
  const [isListing, setIsListing] = useState(false);
  const requestTicketRef = useRef(0);

  const refresh = useCallback(async (): Promise<void> => {
    if (!path) return;
    const ticket = ++requestTicketRef.current;
    const stale = (): boolean => requestTicketRef.current !== ticket;
    setIsListing(true);
    try {
      const { versions: listed } = await client.listVersions({ path });
      if (!stale()) setRows(listed);
    } catch (error) {
      if (!stale()) setRows([]);
      // 界面呈现照旧是空态；仓规要求不静默，落一条日志。
      console.error("text version list failed", error);
    } finally {
      if (!stale()) setIsListing(false);
    }
  }, [client, path]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  return { rows, isListing, refresh };
}

interface SavedBannerState {
  savedBanner: TextVersionRow | null;
  showBanner: (version: TextVersionRow | null) => void;
}

/** 保存成功通知的寿命管理：设置后 2 秒自散。 */
function useSavedBanner(): SavedBannerState {
  const [savedBanner, setSavedBanner] = useState<TextVersionRow | null>(null);
  useEffect(() => {
    if (!savedBanner) return;
    const timer = setTimeout(() => setSavedBanner(null), TEXT_VERSION_SAVED_NOTICE_MS);
    return () => clearTimeout(timer);
  }, [savedBanner]);
  return { savedBanner, showBanner: setSavedBanner };
}

/** 编辑器接线：只取工具条＋命名框（预览面不经这里）。 */
export function useTextVersionEditorPanel(
  options: UseTextVersionEditorPanelOptions,
): TextVersionEditorPanel {
  const { path, nodeId, flushBeforeSave, dirty, getContent } = options;
  const [client] = useState<TextVersionsClient>(
    () => options.client ?? createTextVersionsClient({ baseUrl: resolveGatewayBaseUrl() }),
  );
  const catalog = useVersionCatalog(client, path);
  const [isSaving, setIsSaving] = useState(false);
  const [namingVersionId, setNamingVersionId] = useState<string | null>(null);
  const [saveFailure, setSaveFailure] = useState<string | null>(null);
  // 命名框关闭后的归还锚：菜单项随下拉卸载后，只剩触发钮还在场。
  const historyTriggerRef = useRef<HTMLButtonElement | null>(null);

  const isAvailable = Boolean(client && path);

  // 脏值基线对账：最新版哈希 vs 当前正文摘要。
  useVersionBaselineDirtySync({
    latestVersionHash: catalog.rows[0]?.contentHash,
    getContent,
    dirty,
    loading: catalog.isListing,
    saving: isSaving,
  });

  const notice = useSavedBanner();

  const saveCurrent = useCallback(async (): Promise<void> => {
    if (!path) return;
    setIsSaving(true);
    setSaveFailure(null);
    try {
      // 先冲草稿再存版本：防抖窗口里的正文必须先进落盘口。
      await flushBeforeSave?.();
      const request = nodeId ? { path, nodeId } : { path };
      const saved = await client.saveVersion(request);
      if (!saved?.ok) {
        setSaveFailure(VersionText.TEXT_VERSION_SAVE_FAILED);
        return;
      }
      dirty?.clearDirty();
      await catalog.refresh();
      notice.showBanner(saved.version);
    } catch {
      setSaveFailure(VersionText.TEXT_VERSION_SAVE_FAILED);
    } finally {
      setIsSaving(false);
    }
  }, [
    catalog.refresh,
    client,
    dirty,
    flushBeforeSave,
    nodeId,
    notice.showBanner,
    path,
  ]);

  const confirmRename = useCallback(
    async (input: TextVersionNameInput): Promise<void> => {
      if (!namingVersionId) return;
      setIsSaving(true);
      try {
        await client.updateVersion(namingVersionId, input);
        setNamingVersionId(null);
        await catalog.refresh();
      } catch {
        // 命名失败与保存失败同一句：用户看到的是同一条「保存版本失败」。
        setSaveFailure(VersionText.TEXT_VERSION_SAVE_FAILED);
      } finally {
        setIsSaving(false);
      }
    },
    [catalog.refresh, client, namingVersionId],
  );

  const generateSummary = useCallback((): Promise<TextVersionSummary> => {
    const request = namingVersionId
      ? { path: path ?? "", versionId: namingVersionId }
      : { path: path ?? "" };
    return client.summarizeVersion(request);
  }, [client, namingVersionId, path]);

  const labelOf = useMemo(
    () => makeLabelResolver(catalog.rows),
    [catalog.rows],
  );

  const namingTarget = useMemo(() => {
    if (!namingVersionId) return null;
    const fromRows = catalog.rows.find((version) => version.id === namingVersionId);
    if (fromRows) return fromRows;
    // 刚存完就点通知上的「命名」时，refresh 可能还没把它带回来——用通知里那份兜底。
    return notice.savedBanner?.id === namingVersionId ? notice.savedBanner : null;
  }, [catalog.rows, namingVersionId, notice.savedBanner]);

  const noChangesToSave = VersionText.shouldDisableVersionSave({
    dirty: dirty?.dirty,
    hasVersions: catalog.rows.length > 0,
  });
  const saveBlocked = isSaving || noChangesToSave;

  if (!isAvailable) {
    return { versionSaving: false, toolbarButtons: null, dialog: null, client };
  }

  const banner = notice.savedBanner;

  const toolbarButtons = (
    <>
      <VersionHistoryMenu
        versions={catalog.rows}
        labelOf={labelOf}
        showCurrentTag={VersionText.shouldShowCurrentVersionTag(dirty?.dirty)}
        triggerRef={historyTriggerRef}
        onOpenVersionPanel={options.onOpenVersionPanel}
        onRename={(version) => {
          notice.showBanner(null);
          setSaveFailure(null);
          setNamingVersionId(version.id);
        }}
      />
      <Button
        onClick={() => void saveCurrent()}
        disabled={saveBlocked}
        title={
          noChangesToSave
            ? VersionText.TEXT_VERSION_SAVE_NO_CHANGES
            : VersionText.TEXT_VERSION_SAVE_TITLE
        }
        data-action-ui-id="canvas-text-version-save"
        type="button"
        variant="ghost"
        size="icon"
        className={styles.iconButton}
      >
        <Save size={16} strokeWidth={1.5} aria-hidden="true" />
      </Button>
      {banner !== null ? (
        <span
          data-action-ui-id="canvas-text-version-saved-notice"
          role="status"
          className={styles.savedNotice}
        >
          {VersionText.TEXT_VERSION_SAVED}
          <button
            type="button"
            data-testid="canvas-text-version-notice-rename"
            data-action-ui-id="canvas-text-version-notice-rename"
            onClick={() => setNamingVersionId(banner.id)}
            className={styles.noticeRename}
          >
            {VersionText.TEXT_VERSION_NAME_LABEL}
          </button>
        </span>
      ) : null}
      {saveFailure !== null ? (
        <span role="alert" className={styles.saveError}>
          {saveFailure}
        </span>
      ) : null}
    </>
  );

  const dialog = (
    <NameTextVersionDialog
      version={namingTarget}
      fallbackLabel={namingTarget ? labelOf(namingTarget) : ""}
      saving={isSaving}
      returnFocus={() => historyTriggerRef.current}
      onClose={() => setNamingVersionId(null)}
      onConfirm={(input) => void confirmRename(input)}
      onGenerate={generateSummary}
    />
  );

  return { versionSaving: isSaving, toolbarButtons, dialog, client };
}
