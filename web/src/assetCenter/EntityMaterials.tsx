/** F 资产中心 · **第二半**（素材与挂接半）—— 三块面：附件编辑器 / 加入创作页 / agent 推荐。
 *
 * ## 本文件三块面
 *
 * | 行为 | 本仓 |
 * |---|---|
 * | 附件上传区（文件选择 / 工作区路径追加、逐行状态） | `EntityAttachmentsEditor` 的上传区 |
 * | 附件行（预览/名称/大小/提示词） | 同文件内的附件行组件 |
 * | 加入创作页对话框 | `MaterializeDialog` |
 * | agent 推荐（N 个、采纳/忽略） | `SuggestionsPanel` |
 *
 * ## 三处**有意的取舍**（记录不阻断）
 *
 * 1. **落画布只做「菜单支」**：本文件这颗钮走 `dropEntityById`；拖拽与悬停两支不接
 * （拖拽要先非 modal 化＋屏幕→flow 坐标换算，能力等价、必要性低）。
 * 这里只调 drop、不先 `ensureMaterialized()`——核对未物化也能落（后端自洽），
 * 但 `workspace-refs` 不记。
 * 2. **落画布之后画布不会自己刷新**：本仓的刷新缝（`canvasRefresh.ts`）
 *    只挂在画布子树里，浮层够不到 ⇒ 落完**出声叫人点顶栏「重新加载」**（B1 同款降级，不撒谎）。
 * 3. **没有封面裁剪**：裁剪要一整套画布几何，本文件只做「把某张图设为封面」
 *    （写 `metadata.coverBlobPath`）。
 */

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { PathPickButton, type PathPickSelection } from "../components/path-pick-button";
import {
  PreviewFallback,
  PreviewFrame,
  PreviewImage,
  type PreviewKind,
} from "../components/preview-slot";
import { Button } from "../components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogOverlay,
  DialogPortal,
} from "../components/ui/dialog";
import { Tooltip, TooltipContent, TooltipTrigger } from "../components/ui/tooltip";
import { cn } from "../lib/utils";
import {
  ENTITY_TYPE_LABELS,
  describeAssetCenterError,
} from "./entityLibrary";
import type {
  AppendAttachmentInput,
  AssetCenterClient,
  AssetEntity,
  EntityAttachment,
  Suggestion,
} from "./assetCenterApi";

/** `GET entities/:eid?fields=canvas` 回的实体 ＋ 附件表（后端 `get_entity_canvas` 的并集形状）。 */
export type EntityWithAttachments = AssetEntity & { attachments: EntityAttachment[] };

/** 附件行的中文名 —— `assetCenter.attachmentKind.*`。 */
const ATTACHMENT_KIND_LABELS: Readonly<Record<string, string>> = {
  image: "图片",
  video: "视频",
  audio: "音频",
  text: "文本",
  document: "文档",
};

/** 附件 kind → 共享兜底件的图标档。`document` 落通用文件图标；未知 kind 也落 `file`
 * （`AttachmentKind` 是有限枚举，但后端回体是可变的，防御性兜底不省）。 */
const ATTACHMENT_PREVIEW_KIND: Readonly<Record<string, PreviewKind>> = {
  image: "image",
  video: "video",
  audio: "audio",
  text: "text",
  document: "file",
};

function attachmentPreviewKind(kind: string): PreviewKind {
  return ATTACHMENT_PREVIEW_KIND[kind] ?? "file";
}

/** 移除附件确认框的文案（危险操作先确认）。 */
const ATTACHMENT_REMOVE_TEXT = {
  title: "移除附件？",
  description: (filename: string) => `将移除「${filename}」。删除后不可恢复。`,
  confirm: "移除",
  cancel: "取消",
} as const;

/** 用语改版：「挂接」→「添加为附件」，并说清不复制文件。 */
const ATTACHMENT_APPEND_LABEL = "添加为附件";
const ATTACHMENT_APPEND_TOOLTIP = "把已有文件添加为这条记录的附件，不复制文件";
const ATTACHMENT_APPENDED_NOTICE = (filename: string) => `已添加为附件「${filename}」`;

/**
 * Windows 绝对路径判据——与后端 `helpers.js_is_absolute_win32` 同源：
 * 首字符 `/` 或 `\`（含 UNC `\\server\share`），或盘符 `C:\` / `C:/`。
 */
const WINDOWS_ABSOLUTE_PATH_PATTERN = /^(?:[\\/]|[A-Za-z]:[\\/])/;

/** P-140：单值路径输入的写回——只在运行环境给了绝对路径时改值（见 `PathPickButton` 头注）。 */
function applyPickedPath(
  selection: PathPickSelection,
  apply: (value: string) => void,
): void {
  const [picked] = selection.paths;
  if (picked !== undefined) apply(picked);
}

export interface EntityMaterialsProps {
  client: AssetCenterClient;
  entity: EntityWithAttachments;
  /** 附件表变了（上传/设封面/prompt 写完）之后的回执 —— 宿主拿去重拉或出声。 */
  onChanged: (message: string) => void;
  onFailed: (message: string) => void;
}

/**
 * 附件编辑器 —— 挂在工作区文件、传本地文件、改提示词、设封面。
 *
 * ★ 写路径只有一条：**`PATCH entities/:eid {attachments: […]}` 是整表替换**
 * （后端 `update_entity` 的 `_replace_attachments`：先删光再插）。所以每一处小改
 * 都是"改本地数组 → 整表发一次"，不是打单条的 patch（除了 prompt 那条**有**单口）。
 */
export function EntityAttachmentsEditor({
  client,
  entity,
  onChanged,
  onFailed,
}: EntityMaterialsProps) {
  const [attachments, setAttachments] = useState<EntityAttachment[]>(entity.attachments);
  const [busy, setBusy] = useState(false);
  const [workspaceRelPath, setWorkspaceRelPath] = useState("");
  /** 等待确认移除的那一条附件（`null` ＝ 确认框没开）。 */
  const [removeTarget, setRemoveTarget] = useState<EntityAttachment | null>(null);
  // Why ref：同一帧里的第二次点击还可能看到旧闭包，state 挡不住并发确认。
  const removePendingRef = useRef(false);
  /** 触发钮（取消 / Escape / 点遮罩之后要把焦点还回去）。 */
  const removeTriggerRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    setAttachments(entity.attachments);
  }, [entity]);

  const coverBlobPath =
    typeof entity.metadata?.coverBlobPath === "string" ? entity.metadata.coverBlobPath : "";

  /** 整表替换：改完 attachments 数组就发一次 PATCH。 */
  const saveAll = useCallback(
    async (next: EntityAttachment[], message: string) => {
      setBusy(true);
      try {
        await client.updateEntity(entity.id, {
          attachments: next.map((row) => ({
            kind: row.kind,
            blobPath: row.blobPath,
            originalFilename: row.originalFilename,
            byteSize: row.byteSize,
            ...(row.meta === undefined ? {} : { meta: row.meta }),
          })),
        });
        setAttachments(next);
        onChanged(message);
      } catch (error) {
        onFailed(describeAssetCenterError(error));
      } finally {
        setBusy(false);
      }
    },
    [client, entity.id, onChanged, onFailed],
  );

  const handleUpload = useCallback(
    async (files: readonly File[]) => {
      if (files.length === 0) return;
      setBusy(true);
      try {
        const added: EntityAttachment[] = [];
        for (const file of files) {
          // 逐个传（blob 口一次一个文件，逐条上传、逐行出状态）。
          const blob = await client.uploadBlob(file);
          added.push({
            id: `pending-${blob.blobPath}`,
            entityId: entity.id,
            kind: blob.kind,
            blobPath: blob.blobPath,
            originalFilename: blob.originalFilename,
            byteSize: blob.byteSize,
            ord: attachments.length + added.length,
          });
        }
        await saveAll([...attachments, ...added], `已挂 ${added.length} 个附件`);
      } catch (error) {
        // 逐条失败不吞：说出是哪一步（上传或整表替换）失败。
        onFailed(describeAssetCenterError(error));
        setBusy(false);
      }
    },
    [attachments, client, entity.id, onFailed, saveAll],
  );

  const handleAppendFromWorkspace = useCallback(async () => {
    const pickedPath = workspaceRelPath.trim();
    if (pickedPath.length === 0) return;
    setBusy(true);
    try {
      // Why 分两口：图形选择回填的是**绝对路径**，而 `workspaceRelPath` 走后端
      // `safe_resolve`（绝对路径会被判成越界 `Path traversal detected`）；后端为
      // 绝对路径单开 `absolutePath`（`safe_resolve_allow_absolute`）。相对路径旧行为不变。
      const input: AppendAttachmentInput = WINDOWS_ABSOLUTE_PATH_PATTERN.test(pickedPath)
        ? { absolutePath: pickedPath }
        : { workspaceRelPath: pickedPath };
      const appended = await client.appendAttachmentFromWorkspace(entity.id, input);
      setWorkspaceRelPath("");
      // 这一条后端**自己就落了库**（不是整表替换）——所以要重拉一次才算数。
      onChanged(ATTACHMENT_APPENDED_NOTICE(appended.originalFilename ?? pickedPath));
    } catch (error) {
      onFailed(describeAssetCenterError(error));
    } finally {
      setBusy(false);
    }
  }, [client, entity.id, onChanged, onFailed, workspaceRelPath]);

  const handleRemove = useCallback(
    async (attachmentId: string) => {
      await saveAll(
        attachments.filter((row) => row.id !== attachmentId),
        "已移除附件",
      );
    },
    [attachments, saveAll],
  );

  /** 开确认框：记下触发钮（取消 / Escape / 点遮罩之后焦点还给它）。 */
  const openRemoveConfirm = useCallback((attachment: EntityAttachment, trigger: HTMLElement) => {
    removeTriggerRef.current = trigger;
    setRemoveTarget(attachment);
  }, []);

  const closeRemoveConfirm = useCallback(() => {
    setRemoveTarget(null);
  }, []);

  // 焦点在**关闭并卸载之后**才还（Why 不同步 focus：模态 FocusScope 还挂着时会把焦点
  // 抢回对话框；等它卸载完再还才落得住）。取消 / Escape / 点遮罩都走这里。
  useEffect(() => {
    if (removeTarget !== null) return;
    const trigger = removeTriggerRef.current;
    if (trigger === null) return;
    removeTriggerRef.current = null;
    trigger.focus();
  }, [removeTarget]);

  /**
   * 确认之后才走**原来的** `handleRemove`（只包一层确认，不复制整表替换那段）。
   * 失败仍走 `saveAll` 的 catch → `onFailed`（原有错误面，不新增静默失败）。
   */
  const confirmRemove = useCallback(async () => {
    const target = removeTarget;
    if (target === null || removePendingRef.current) return;
    removePendingRef.current = true;
    closeRemoveConfirm();
    try {
      await handleRemove(target.id);
    } finally {
      removePendingRef.current = false;
    }
  }, [handleRemove, removeTarget, closeRemoveConfirm]);

  const handleSetCover = useCallback(
    async (blobPath: string) => {
      setBusy(true);
      try {
        await client.updateEntity(entity.id, {
          metadata: { ...(entity.metadata ?? {}), coverBlobPath: blobPath },
        });
        onChanged("已设为封面");
      } catch (error) {
        onFailed(describeAssetCenterError(error));
      } finally {
        setBusy(false);
      }
    },
    [client, entity.id, entity.metadata, onChanged, onFailed],
  );

  const handlePrompt = useCallback(
    async (attachmentId: string, prompt: string) => {
      try {
        await client.patchAttachmentPrompt(attachmentId, prompt);
        onChanged("提示词已写入");
      } catch (error) {
        onFailed(describeAssetCenterError(error));
      }
    },
    [client, onChanged, onFailed],
  );

  return (
    <section className="flex flex-col gap-2" data-action-ui-id="asset-center-attachments">
      <div className="flex items-center justify-between">
        <span className="text-xs">
          附件 <span className="text-muted-foreground">（{attachments.length}）</span>
        </span>
        <label
          className={cn(
            "inline-flex cursor-pointer items-center rounded-sm px-2 py-1 text-[11px] text-secondary-foreground hover:bg-secondary",
            busy && "pointer-events-none opacity-50",
          )}
          data-action-ui-id="asset-center-attachments-upload"
        >
          传文件
          <input
            type="file"
            multiple
            className="hidden"
            data-action-ui-id="asset-center-attachments-upload-input"
            onChange={(event) => {
              const files = Array.from(event.target.files ?? []);
              event.target.value = "";
              void handleUpload(files);
            }}
          />
        </label>
      </div>

      <div className="flex items-center gap-1">
        <input
          type="text"
          value={workspaceRelPath}
          placeholder="或贴工作区里的相对路径"
          className="h-6 min-w-0 flex-1 rounded-sm border border-border bg-background px-2 text-[11px]"
          data-action-ui-id="asset-center-attachments-workspace-path"
          onChange={(event) => setWorkspaceRelPath(event.target.value)}
        />
        <PathPickButton
          kind="file"
          testId="asset-center-attachments-workspace-path-pick"
          disabled={busy}
          onPicked={(selection) => applyPickedPath(selection, setWorkspaceRelPath)}
        />
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={busy || workspaceRelPath.trim().length === 0}
              data-action-ui-id="asset-center-attachments-append"
              onClick={() => void handleAppendFromWorkspace()}
            >
              {ATTACHMENT_APPEND_LABEL}
            </Button>
          </TooltipTrigger>
          <TooltipContent>{ATTACHMENT_APPEND_TOOLTIP}</TooltipContent>
        </Tooltip>
      </div>

      {attachments.length === 0 ? (
        <p className="text-[11px] text-muted-foreground" data-action-ui-id="asset-center-attachments-empty">
          这个主体还没有附件。
        </p>
      ) : (
        <ul className="flex flex-col gap-1">
          {attachments.map((row) => (
            <AttachmentRow
              key={row.id}
              client={client}
              row={row}
              isCover={row.blobPath === coverBlobPath}
              busy={busy}
              onSetCover={() => void handleSetCover(row.blobPath)}
              onRemove={(trigger) => openRemoveConfirm(row, trigger)}
              onPrompt={(prompt) => void handlePrompt(row.id, prompt)}
            />
          ))}
        </ul>
      )}

      {/* 移除附件确认（点危险操作只弹确认、不发 API）。
          浮层走既有 `ui/dialog` 四件；取消 / Escape / 点遮罩由 Radix 收起并还焦点。 */}
      {removeTarget !== null && (
        <Dialog open onOpenChange={(next) => (!next ? closeRemoveConfirm() : undefined)}>
          <DialogPortal>
            <DialogOverlay />
            <DialogContent className="max-w-[420px] gap-3">
              <h2 className="text-sm font-medium">{ATTACHMENT_REMOVE_TEXT.title}</h2>
              <p className="text-xs text-muted-foreground">
                {ATTACHMENT_REMOVE_TEXT.description(removeTarget.originalFilename)}
              </p>
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={closeRemoveConfirm}
                  data-action-ui-id="asset-center-attachment-remove-cancel"
                >
                  {ATTACHMENT_REMOVE_TEXT.cancel}
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={() => void confirmRemove()}
                  data-action-ui-id="asset-center-attachment-remove-confirm"
                >
                  {ATTACHMENT_REMOVE_TEXT.confirm}
                </Button>
              </div>
            </DialogContent>
          </DialogPortal>
        </Dialog>
      )}
    </section>
  );
}

function AttachmentRow({
  client,
  row,
  isCover,
  busy,
  onSetCover,
  onRemove,
  onPrompt,
}: {
  client: AssetCenterClient;
  row: EntityAttachment;
  isCover: boolean;
  busy: boolean;
  onSetCover: () => void;
  onRemove: (trigger: HTMLButtonElement) => void;
  onPrompt: (prompt: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [prompt, setPrompt] = useState("");
  // 卡片预览统一（笔记 1.4／5-修正2 节）：**只对 image/video 出图**。
  // - image 走 attachment blob；video 走 `blobs/preview`（服务端已有 ffmpeg 抽帧口，
  //   `asset_center.py` 的 `serve_uploaded_blob_preview`），且**只有 blobPath
  //   非空时**才拼 URL；
  // - **宽度不在这里写死**：`PreviewImage` 按 `displayWidth` 追加 `w`
  //   （`THUMBNAIL_WIDTH_SUPPORTED=true`），这里再传一个会拼出重复的 `w` 参数。
  // - audio/text/document 不出图，只给类型图标——给音频抽帧没有语义，还多一条 ffmpeg 任务。
  const previewSrc =
    row.kind === "image"
      ? client.attachmentBlobUrl(row.id)
      : row.kind === "video" && row.blobPath.trim().length > 0
        ? client.blobPreviewUrl(row.blobPath)
        : undefined;
  const previewKind = attachmentPreviewKind(row.kind);
  const showsImage =
    (row.kind === "image" || row.kind === "video") && previewSrc !== undefined;

  return (
    <li
      className="flex items-start gap-2 border border-border bg-background p-1.5"
      data-action-ui-id="asset-center-attachment-row"
      data-attachment-id={row.id}
    >
      <div className="size-10 shrink-0 overflow-hidden rounded-sm">
        <PreviewFrame ratio="1/1" className="size-full">
          {showsImage ? (
            <PreviewImage
              src={previewSrc}
              displayWidth={160}
              alt=""
              fallback={<PreviewFallback kind={previewKind} compact />}
            />
          ) : (
            <PreviewFallback kind={previewKind} compact />
          )}
        </PreviewFrame>
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="truncate text-[11px]" title={row.originalFilename}>
          {row.originalFilename}
          {isCover ? <span className="ml-1 text-muted-foreground">（封面）</span> : null}
        </span>
        <span className="text-[10px] text-muted-foreground">
          {ATTACHMENT_KIND_LABELS[row.kind] ?? row.kind} · {Math.max(1, Math.round(row.byteSize / 1024))} KB
        </span>
        {expanded && (
          <div className="mt-1 flex items-center gap-1">
            <input
              type="text"
              value={prompt}
              placeholder="给这条附件的提示词（只在空时写入）"
              className="h-6 min-w-0 flex-1 rounded-sm border border-border bg-background px-2 text-[11px]"
              data-action-ui-id="asset-center-attachment-prompt"
              onChange={(event) => setPrompt(event.target.value)}
            />
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={prompt.trim().length === 0}
              data-action-ui-id="asset-center-attachment-prompt-save"
              onClick={() => onPrompt(prompt.trim())}
            >
              写
            </Button>
          </div>
        )}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1">
        {row.kind === "image" && !isCover && (
          <button
            type="button"
            disabled={busy}
            className="rounded-sm border border-border px-1.5 py-0.5 text-[10px] hover:bg-secondary"
            data-action-ui-id="asset-center-attachment-set-cover"
            onClick={onSetCover}
          >
            设封面
          </button>
        )}
        <button
          type="button"
          className="rounded-sm border border-border px-1.5 py-0.5 text-[10px] hover:bg-secondary"
          data-action-ui-id="asset-center-attachment-prompt-toggle"
          onClick={() => setExpanded((value) => !value)}
        >
          提示词
        </button>
        <button
          type="button"
          disabled={busy}
          className="rounded-sm border border-border px-1.5 py-0.5 text-[10px] text-destructive hover:bg-secondary"
          data-action-ui-id="asset-center-attachment-remove"
          onClick={(event) => onRemove(event.currentTarget)}
        >
          移除
        </button>
      </div>
    </li>
  );
}

/**
 * 「加入创作页」 —— 本仓前端**没有工作区清单这个量**（同 A4 说明第⑤-3 节 的
 * `workspace-refs` 一格），所以这里用**贴一个工作区绝对路径**。
 * 工作区清单缺失的提示语不做（本仓无对位入口）。
 */
export function MaterializeDialog({
  open,
  client,
  entityId,
  onClose,
  onDone,
  onFailed,
}: {
  open: boolean;
  client: AssetCenterClient;
  entityId: string;
  onClose: () => void;
  onDone: (message: string) => void;
  onFailed: (message: string) => void;
}) {
  const [workspacePath, setWorkspacePath] = useState("");
  const [busy, setBusy] = useState(false);
  if (!open) return null;

  const submit = async () => {
    setBusy(true);
    try {
      const result = await client.materializeEntity(entityId, workspacePath.trim());
      onDone(`已加入创作页：${result.workspacePath}`);
    } catch (error) {
      onFailed(describeAssetCenterError(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="mt-2 flex flex-col gap-1 border-t border-border pt-2"
      data-action-ui-id="asset-center-materialize"
    >
      <label className="text-[11px] text-muted-foreground">
        加入哪个创作页（工作区绝对路径）
      </label>
      <div className="flex items-center gap-1">
        <input
          type="text"
          value={workspacePath}
          className="h-6 min-w-0 flex-1 rounded-sm border border-border bg-background px-2 text-[11px]"
          data-action-ui-id="asset-center-materialize-path"
          onChange={(event) => setWorkspacePath(event.target.value)}
        />
        <PathPickButton
          kind="directory"
          testId="asset-center-materialize-path-pick"
          disabled={busy}
          onPicked={(selection) => applyPickedPath(selection, setWorkspacePath)}
        />
        <Button
          type="button"
          size="sm"
          disabled={busy || workspacePath.trim().length < 2}
          data-action-ui-id="asset-center-materialize-submit"
          onClick={() => void submit()}
        >
          加入
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={onClose}>
          收起
        </Button>
      </div>
    </div>
  );
}

/**
 * agent 推荐面板 —— `SuggestionPanel`：可折叠、逐条采纳/忽略。
 *
 * 消费方是 agent（`POST suggestions` 由它建）；本文件只做"看到 ＋ 采纳/忽略"这一半，
 * 建的那条口只进客户端（无用户侧建建议的 UI 触发点）。
 */
export function SuggestionsPanel({ client }: { client: AssetCenterClient }) {
  const [rows, setRows] = useState<Suggestion[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      setRows(await client.listPendingSuggestions());
    } catch (error2) {
      // 不静默：面板自己出错误行。
      setError(describeAssetCenterError(error2));
    }
  }, [client]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const act = useCallback(
    async (kind: "approve" | "reject", suggestionId: string) => {
      setBusy(true);
      try {
        if (kind === "approve") await client.approveSuggestion(suggestionId);
        else await client.rejectSuggestion(suggestionId);
        await reload();
      } catch (error2) {
        setError(describeAssetCenterError(error2));
      } finally {
        setBusy(false);
      }
    },
    [client, reload],
  );

  if (rows.length === 0 && error === null) return null;

  return (
    <div className="border-b border-border px-4 py-2" data-action-ui-id="asset-center-suggestions">
      {/* 本仓跳过 preflight ⇒ 裸钮吃 UA 四签名（底 `#f0f0f0`／
          `2px outset` 边／Arial 字／default 光标，真机核对四项全中）。基类按 `ui/button.tsx:32`
          的家法补齐（`border-0`／`bg-transparent`／`cursor-pointer`／`font-sans`）。 */}
      <button
        type="button"
        className="border-0 bg-transparent cursor-pointer font-sans text-xs"
        data-action-ui-id="asset-center-suggestions-toggle"
        onClick={() => setOpen((value) => !value)}
      >
        agent 推荐了 {rows.length} 个 {open ? "收起" : "展开"}
      </button>
      {error !== null && (
        <p className="mt-1 text-[11px] text-destructive" data-action-ui-id="asset-center-suggestions-error">
          加载推荐失败: {error}
        </p>
      )}
      {open && (
        <ul className="mt-2 flex flex-col gap-1">
          {rows.map((row) => (
            <SuggestionRow
              key={row.id}
              suggestion={row}
              busy={busy}
              onApprove={() => void act("approve", row.id)}
              onReject={() => void act("reject", row.id)}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function SuggestionRow({
  suggestion,
  busy,
  onApprove,
  onReject,
}: {
  suggestion: Suggestion;
  busy: boolean;
  onApprove: () => void;
  onReject: () => void;
}): ReactNode {
  const name = typeof suggestion.suggested?.name === "string" ? suggestion.suggested.name : "（无名）";
  const type = suggestion.suggested?.type;
  const typeLabel = typeof type === "string" && type in ENTITY_TYPE_LABELS
    ? ENTITY_TYPE_LABELS[type as keyof typeof ENTITY_TYPE_LABELS]
    : "—";
  const description =
    typeof suggestion.suggested?.description === "string" ? suggestion.suggested.description : "";
  return (
    <li
      className="flex items-center gap-2 border border-border bg-background p-1.5"
      data-action-ui-id="asset-center-suggestion-row"
      data-suggestion-id={suggestion.id}
    >
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="truncate text-[11px]">
          {name} <span className="text-muted-foreground">· {typeLabel}</span>
        </span>
        {description.length > 0 && (
          <span className="truncate text-[10px] text-muted-foreground">{description}</span>
        )}
      </div>
      <Button
        type="button"
        variant="secondary"
        size="sm"
        disabled={busy}
        data-action-ui-id="asset-center-suggestion-approve"
        onClick={onApprove}
      >
        采纳
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        disabled={busy}
        data-action-ui-id="asset-center-suggestion-reject"
        onClick={onReject}
      >
        忽略
      </Button>
    </li>
  );
}
