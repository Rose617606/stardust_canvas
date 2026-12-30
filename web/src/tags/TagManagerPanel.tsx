/** 标签管理面板：名册加载、两组标签的展示与编辑、颜色切换、关键词新建/删除、
 * 拖拽排序、按标签筛选画布资产。
 *
 * 结构分四层：
 * 1. `useTagRegistrySession` —— 名册的加载 / 重试 / 写后采纳 / 失败重取；
 * 2. `useTagDrag` —— 原生指针事件驱动的组内拖拽（阈值 + 最近中心落点）；
 * 3. 行与结果区的纯展示子件（`TagEntryRow` / `FilterResultPanel` / `DeleteTagDialog`）；
 * 4. 面板壳负责状态编排与两组的拼装。
 *
 * 约定：
 * - 名册是渲染权威，先规范化再上屏；首帧用规范化后的种子名册，真名册回来前
 *   `data-loaded` 保持 `false`，自动化靠它划界。
 * - 写操作统一走 `applyMutation`：成功采纳应答里的名册；失败先重取名册再抛原错，
 *   避免修订号持续过期。
 * - 拖拽只做排序，不触发任何资产贴标；落点在 `kind` 相同的组内找。
 * - 删除关键词先弹确认框，确认后才发 DELETE；回执里的 `updatedAssets`
 *   同时喂给资产索引快照与画布节点的同步副本。
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type CompositionEvent as ReactCompositionEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { X } from "lucide-react";
import { Button } from "../components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogOverlay,
  DialogPortal,
} from "../components/ui/dialog";
import { cn } from "../lib/utils";
import {
  CANVAS_TAG_COLOR_PALETTE,
  getCanvasTagPresentationColor,
  isCanvasColorTag,
  isCanvasKeywordTag,
  isTagNameTaken,
  normalizeTagRegistry,
  validateCanvasTagName,
  type CanvasTag,
  type CanvasTagNameValidation,
  type CanvasTagRegistry,
} from "./tagRegistry";
import {
  TAG_NAME_INPUT_CLASS,
  useTagNameInputLimit,
  type TagNameInputLimit,
} from "./tagNameInput";
import { TAG_STRINGS, formatTagString, resolveTagName } from "./tagStrings";
import type { CanvasTagsClientLike } from "./canvasTagsClient";
import { requestAssetTagSync } from "./assetTagSync";
import {
  filterCanvasAssetsByTag,
  getAssetIndexStore,
  loadAssetIndex,
  summarizeCanvasTagDownloads,
  useAssetIndexSnapshot,
  type AssetIndexClientLike,
} from "./assetIndex";
import { publishTagRegistry } from "./tagRegistryStore";

/** 拖拽启动阈值（像素）：指针移动小于这个距离仍视为点击，不进入拖拽态。 */
export const DRAG_ACTIVATION_DISTANCE_PX = 4;

/** 面板上会被自动化与真机探针引用的挂点名。 */
const ACTION_ID = {
  panel: "canvas.tag-manager",
  scroll: "canvas.tag-manager-scroll",
  row: "canvas.tag-manager-row",
  dragHandle: "canvas.tag-manager-drag",
  colorIndicator: "canvas.tag-manager-color-indicator",
  keywordIndicator: "canvas.tag-manager-keyword-indicator",
  assetCount: "canvas.tag-manager-asset-count",
  newKeyword: "canvas.tag-manager-new",
  createRow: "canvas.tag-manager-create-row",
  createInput: "canvas.tag-manager-create-input",
  filterResult: "canvas.tag-filter-result",
  filterClear: "canvas.tag-filter-clear",
  filterItem: "canvas.tag-filter-item",
  deleteCancel: "canvas.tag-manager-delete-cancel",
  deleteConfirm: "canvas.tag-manager-delete-confirm",
} as const;

/** 删除确认框的文案（本部署没有撤销缓冲，所以明确写"不可恢复"）。 */
const DELETE_TAG_TEXT = {
  title: (name: string) => `删除标签「${name}」？`,
  description: (name: string) =>
    `「${name}」将从标签名册中删除，画布上已打此标签的素材会同步摘掉。删除后不可恢复。`,
  confirm: "删除",
  cancel: "取消",
} as const;

/** 面板相对定位包含块的开合方向。画布底部浮钮那档传 `above`。 */
export type TagManagerPanelPlacement = "below" | "above";

/** 空组提示。颜色组恒有七条，实际只会出现在关键词组。 */
const EMPTY_GROUP_HINT = "暂无标签，点击创建";

/** 面板壳：固定 340px 宽、最大高度随视口收、浮层底与浮层阴影。 */
const PANEL_SURFACE_CLASS =
  "absolute z-20 flex max-h-[min(42rem,70vh)] w-[340px] flex-col rounded-lg border border-border bg-popover font-sans text-left text-popover-foreground shadow-pop";

/**
 * 两档定位类，与上面的壳拼用：
 * - `below`：向下开、右缘对齐包含块，留 6px 呼吸缝；
 * - `above`：向上开、水平居中，同样留 6px。
 */
const TAG_MANAGER_PANEL_PLACEMENT_CLASS: Record<TagManagerPanelPlacement, string> = {
  below: "top-[calc(100%+6px)] right-0",
  above: "bottom-[calc(100%+6px)] left-1/2 -translate-x-1/2",
};

const PANEL_HEADER_CLASS = "flex flex-none items-center gap-2 border-b border-border px-2.5 py-2";
const PANEL_SCROLL_CLASS = "min-h-0 flex-1 overflow-y-auto px-2.5 pt-1 pb-2";
const GROUP_SECTION_CLASS = "border-t border-rule pt-2 first:border-t-0 first:pt-0.5";
const GROUP_HEADER_CLASS = "flex h-7 items-center justify-between px-0.5";
const GROUP_TITLE_CLASS = "cursor-help text-[12px] font-semibold text-muted-foreground";
const GROUP_BODY_CLASS = "flex flex-col gap-0.5";
const EMPTY_HINT_CLASS = "mx-1.5 my-1 text-[12px] text-muted-foreground";

const ROW_CONTAINER_CLASS = "-mx-1.5 rounded-sm px-1.5 transition-colors hover:bg-muted";
const ROW_LINE_CLASS = "flex items-center gap-2 py-[5px]";
const DRAG_HANDLE_CLASS =
  "w-[18px] flex-none cursor-grab touch-none border-0 bg-transparent p-0 text-center font-sans text-[11px] leading-none tracking-tighter text-muted-foreground active:cursor-grabbing";
const COLOR_SWATCH_CLASS =
  "block size-5 cursor-pointer rounded-full border border-border p-0 transition-colors hover:border-foreground/60 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";
const KEYWORD_DELETE_BUTTON_CLASS =
  "flex size-5 flex-none cursor-pointer items-center justify-center rounded-full border border-border bg-transparent p-0 font-sans text-[14px] leading-none text-muted-foreground transition-colors hover:border-destructive hover:text-destructive focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";
const COUNT_BUTTON_CLASS =
  "min-w-5 flex-none cursor-pointer rounded-full border border-input bg-transparent px-1.5 py-0.5 text-center font-sans text-[11px] tabular-nums text-secondary-foreground transition-colors hover:text-foreground";
const COUNT_BUTTON_ACTIVE_CLASS =
  "bg-muted border-transparent font-medium text-foreground hover:text-foreground";
const ROW_MESSAGE_CLASS = "mt-1 mb-0.5 ml-[54px] text-[12px] break-words text-destructive";
const PALETTE_POPOVER_CLASS =
  "absolute top-[calc(100%+4px)] left-0 z-[5] flex gap-1 rounded-sm border border-border bg-popover p-1.5 shadow-pop";

const CREATE_ROW_CONTAINER_CLASS = "-mx-1.5 rounded-sm px-1.5";
const FILTER_PANEL_CLASS = "flex flex-none flex-col gap-1.5 border-t border-border px-2.5 py-2";
const FILTER_HEADER_CLASS = "flex items-center justify-between gap-2";
const FILTER_COUNT_CLASS = "text-[12px] text-muted-foreground";
const FILTER_EMPTY_CLASS = "mx-0.5 my-0 text-[12px] text-muted-foreground";
const FILTER_LIST_CLASS = "m-0 flex max-h-[40vh] list-none flex-col overflow-y-auto p-0";
const FILTER_ITEM_CLASS =
  "flex min-w-0 flex-col gap-0.5 rounded-sm border-t border-muted px-0.5 py-1 first:border-t-0";
const STATUS_LINE_CLASS =
  "m-0 flex-none border-t border-border px-2.5 py-1.5 text-[12px] break-words text-destructive";

/** 两组的显示配置。顺序即渲染顺序：画布标签在前，关键词在后。 */
const TAG_GROUPS = [
  { kind: "color", label: TAG_STRINGS.colorLabels, info: TAG_STRINGS.canvasLabelInfo },
  { kind: "keyword", label: TAG_STRINGS.keywords, info: TAG_STRINGS.keywordInfo },
] as const;

/** 把 `items` 中 `fromIndex` 的条目移动到 `toIndex`，返回新数组。 */
function moveWithin<T>(items: readonly T[], fromIndex: number, toIndex: number): T[] {
  const next = items.slice();
  const [moved] = next.splice(fromIndex, 1);
  next.splice(toIndex, 0, moved);
  return next;
}

/** 按给定 id 次序取标签；缺 id 直接跳过（调用方传的是全表 id，正常不会缺）。 */
function orderTagsByIds(tags: readonly CanvasTag[], orderedIds: readonly string[]): CanvasTag[] {
  const tagById = new Map(tags.map((tag) => [tag.id, tag]));
  const ordered: CanvasTag[] = [];
  for (const id of orderedIds) {
    const tag = tagById.get(id);
    if (tag !== undefined) ordered.push(tag);
  }
  return ordered;
}

/**
 * 计算一次组内换位之后的**整份名册 id 次序**。
 *
 * 只有同 `kind` 的两个 id 才产生新次序；以下三种情况返回 `null`
 * （调用方据此不发写请求）：
 * - 起点与落点是同一条；
 * - 任一 id 不在名册里；
 * - 两者分属不同组（跨组拖拽不换位）。
 *
 * 返回值总是包含名册里全部 id——后端要求排序请求给出完整排列。
 */
export function computeReorderedTagIds(
  tags: readonly CanvasTag[],
  activeId: string,
  overId: string,
): string[] | null {
  if (activeId === overId) return null;

  const activeTag = tags.find((tag) => tag.id === activeId);
  const overTag = tags.find((tag) => tag.id === overId);
  if (activeTag === undefined || overTag === undefined || activeTag.kind !== overTag.kind) {
    return null;
  }

  const colorTags = tags.filter(isCanvasColorTag);
  const keywordTags = tags.filter(isCanvasKeywordTag);
  const reordersColorGroup = activeTag.kind === "color";
  const sourceGroup = reordersColorGroup ? colorTags : keywordTags;
  const fromIndex = sourceGroup.findIndex((tag) => tag.id === activeId);
  const toIndex = sourceGroup.findIndex((tag) => tag.id === overId);
  // 组内找不到（比如 kind 是 color 却没有 color 值的异常条目）：不发写入。
  if (fromIndex < 0 || toIndex < 0) return null;

  const reorderedGroup = moveWithin(sourceGroup, fromIndex, toIndex);
  const merged = reordersColorGroup
    ? reorderedGroup.concat(keywordTags)
    : colorTags.concat(reorderedGroup);
  return merged.map((tag) => tag.id);
}

/** 组内离指针纵坐标最近的一行；距离相同取文档中出现更早的那行。 */
function closestRowTagId(groupElement: Element | null, pointerY: number): string | null {
  if (groupElement === null) return null;
  const rows = Array.from(groupElement.querySelectorAll<HTMLElement>("[data-tag-id]"));
  let closestTagId: string | null = null;
  let closestDistance = Number.POSITIVE_INFINITY;
  rows.forEach((row) => {
    const bounds = row.getBoundingClientRect();
    const rowCenterY = bounds.top + bounds.height / 2;
    const distance = Math.abs(rowCenterY - pointerY);
    if (distance < closestDistance) {
      closestDistance = distance;
      closestTagId = row.dataset.tagId ?? null;
    }
  });
  return closestTagId;
}

/** 把未知异常整理成可展示文案。 */
function describeError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

interface TagNameDraftInspection {
  validation: CanvasTagNameValidation;
  duplicate: boolean;
  /** 行内错误文案；没有时为空（只有"必填"与"重名"上屏）。 */
  inlineMessage: string | null;
  /** trim 之后的候选名。 */
  trimmedName: string;
  /** 是否整段跳过保存。 */
  skipSave: boolean;
}

/**
 * 一次算清草稿的校验、重名与保存判据，供渲染与提交两处共用。
 * 行内只展示"必填"与"重名"；超长在输入阶段已被长度闸截断。
 */
function inspectTagNameDraft(
  draft: string,
  currentLabel: string,
  resolvedNames: ReadonlyMap<string, string>,
  tagId: string,
): TagNameDraftInspection {
  const validation = validateCanvasTagName(draft);
  const duplicate = isTagNameTaken(draft, resolvedNames, tagId);
  const trimmedName = draft.trim();
  const inlineMessage = inlineNameErrorMessage(validation, duplicate);
  return {
    validation,
    duplicate,
    inlineMessage,
    trimmedName,
    skipSave: validation !== null || duplicate || trimmedName === currentLabel,
  };
}

/** 行内错误只上屏两类：重名优先，其次必填；超长由长度闸在输入时截断。 */
function inlineNameErrorMessage(
  validation: CanvasTagNameValidation,
  duplicate: boolean,
): string | null {
  if (duplicate) return TAG_STRINGS.nameTaken;
  if (validation === "required") return TAG_STRINGS.nameRequired;
  return null;
}

/** 名字输入的收尾动作：失焦；提交交给 onBlur。 */
function blurNameField(event: ReactKeyboardEvent<HTMLInputElement>): void {
  event.currentTarget.blur();
}

/** 行内名字输入的键盘动作：Enter 失焦；Escape 先复原草稿再失焦。 */
function handleInlineNameKeyDown(
  event: ReactKeyboardEvent<HTMLInputElement>,
  restoreDraft: () => void,
): void {
  switch (event.key) {
    case "Escape":
      restoreDraft();
      blurNameField(event);
      break;
    case "Enter":
      blurNameField(event);
      break;
    default:
      break;
  }
}

/** 新建关键词输入的键盘动作：Enter 提交、Escape 收起（两者都阻止默认行为）。 */
function handleComposerKeyDown(
  event: ReactKeyboardEvent<HTMLInputElement>,
  actions: { submit(): void; dismiss(): void },
): void {
  if (event.key === "Enter") {
    event.preventDefault();
    actions.submit();
    return;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    actions.dismiss();
  }
}

// ── 名册会话 ──────────────────────────────────────────────────────────────

interface TagRegistrySession {
  registry: CanvasTagRegistry;
  registryRaw: CanvasTagRegistry | null;
  loadError: string | null;
  reloading: boolean;
  reload(): Promise<CanvasTagRegistry>;
  applyMutation<T extends { registry: CanvasTagRegistry }>(run: () => Promise<T>): Promise<T>;
}

/**
 * 名册的加载与写后状态机。
 *
 * - 首载失败进入错误态；重试成功必须**清掉**错误，否则会出现"数据回来了、错误条还在"。
 * - 重试在途时复用同一发请求，连点不会重复打 GET。
 * - 写操作失败先重取名册再抛原错：修订号撞车后不重取，下一次写仍然会撞。
 * - 组件卸载后回包一律不 setState。
 */
function useTagRegistrySession(client: CanvasTagsClientLike): TagRegistrySession {
  const [registryRaw, setRegistryRaw] = useState<CanvasTagRegistry | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloading, setReloading] = useState(false);
  const aliveRef = useRef(true);
  const reloadPromiseRef = useRef<Promise<CanvasTagRegistry> | null>(null);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const reload = useCallback(async (): Promise<CanvasTagRegistry> => {
    const inFlight = reloadPromiseRef.current;
    if (inFlight !== null) return inFlight;

    setReloading(true);
    const attempt = (async (): Promise<CanvasTagRegistry> => {
      try {
        const next = await client.getTagRegistry();
        if (aliveRef.current) {
          setRegistryRaw(next);
          setLoadError(null);
        }
        return next;
      } catch (error) {
        // 只在已处于错误态时换原因；正常态保持 null，免得把别的错误面盖住。
        if (aliveRef.current) {
          setLoadError((previous) => (previous === null ? previous : describeError(error)));
        }
        throw error;
      } finally {
        if (aliveRef.current) setReloading(false);
        reloadPromiseRef.current = null;
      }
    })();
    reloadPromiseRef.current = attempt;
    return attempt;
  }, [client]);

  // 首载：面板自己拉一次；回到"已卸载"时丢弃回包。
  useEffect(() => {
    let subscribed = true;
    client
      .getTagRegistry()
      .then((next) => {
        if (subscribed) setRegistryRaw(next);
      })
      .catch((error: unknown) => {
        if (subscribed) setLoadError(describeError(error));
      });
    return () => {
      subscribed = false;
    };
  }, [client]);

  const registry = useMemo(() => normalizeTagRegistry(registryRaw), [registryRaw]);

  // 名册同时灌进共享快照：节点上的标签胶囊在读它，否则不开面板时胶囊是空的。
  useEffect(() => {
    if (registryRaw !== null) publishTagRegistry(registryRaw);
  }, [registryRaw]);

  const applyMutation = useCallback(
    async <T extends { registry: CanvasTagRegistry }>(run: () => Promise<T>): Promise<T> => {
      try {
        const result = await run();
        setRegistryRaw(result.registry);
        return result;
      } catch (error) {
        try {
          await reload();
        } catch {
          // 重取也失败时保留原始写错误，不用第二个错误覆盖第一个。
        }
        throw error;
      }
    },
    [reload],
  );

  return { registry, registryRaw, loadError, reloading, reload, applyMutation };
}

// ── 拖拽控制器 ────────────────────────────────────────────────────────────

interface DragSession {
  activeId: string;
  startY: number;
  moved: boolean;
  overId: string | null;
  groupElement: Element | null;
}

interface DragPreview {
  activeId: string;
  overId: string;
}

interface TagDragController {
  beginDrag(tagId: string, event: ReactPointerEvent<HTMLButtonElement>): void;
  preview: DragPreview | null;
}

/**
 * 原生指针事件驱动的组内拖拽。
 *
 * Why 全程挂 window 的**捕获**阶段：指针移动事件在到达 window 的冒泡段之前
 * 可能被其它监听器拦下；捕获阶段收得到，冒泡阶段收不到。拖拽必须"手一动就跟"。
 */
function useTagDrag(
  handleDrop: (activeId: string, overId: string) => void,
): TagDragController {
  const sessionRef = useRef<DragSession | null>(null);
  const [preview, setPreview] = useState<DragPreview | null>(null);
  const dropHandlerRef = useRef(handleDrop);
  dropHandlerRef.current = handleDrop;

  const beginDrag = useCallback(
    (tagId: string, event: ReactPointerEvent<HTMLButtonElement>): void => {
      // 只认主键；其它键不启动拖拽。
      const isPrimaryPointer = event.button === 0;
      if (!isPrimaryPointer) return;
      event.preventDefault();
      sessionRef.current = {
        activeId: tagId,
        startY: event.clientY,
        moved: false,
        overId: null,
        // 分组隔离：只在当前 kind 组的 DOM 子树里找落点，跨组结构上就落不进去。
        groupElement: event.currentTarget.closest("[data-tag-group]"),
      };
    },
    [],
  );

  useEffect(() => {
    const handleMove = (event: PointerEvent): void => {
      const session = sessionRef.current;
      if (session === null) return;
      const movedPastThreshold =
        session.moved ||
        Math.abs(event.clientY - session.startY) >= DRAG_ACTIVATION_DISTANCE_PX;
      if (!movedPastThreshold) return;

      session.moved = true;
      const overId = closestRowTagId(session.groupElement, event.clientY);
      session.overId = overId;
      setPreview(
        overId !== null && overId !== "" && overId !== session.activeId
          ? { activeId: session.activeId, overId }
          : null,
      );
    };

    const handleRelease = (): void => {
      const session = sessionRef.current;
      sessionRef.current = null;
      setPreview(null);
      if (session === null || !session.moved) return;
      const droppedOnOtherRow =
        session.overId !== null && session.overId !== "" && session.overId !== session.activeId;
      if (!droppedOnOtherRow) return;
      dropHandlerRef.current(session.activeId, session.overId as string);
    };

    window.addEventListener("pointermove", handleMove, true);
    window.addEventListener("pointerup", handleRelease, true);
    window.addEventListener("pointercancel", handleRelease, true);
    return () => {
      window.removeEventListener("pointermove", handleMove, true);
      window.removeEventListener("pointerup", handleRelease, true);
      window.removeEventListener("pointercancel", handleRelease, true);
    };
  }, []);

  return { beginDrag, preview };
}

// ── 行内子件 ──────────────────────────────────────────────────────────────

interface ColorTagControlProps {
  tag: CanvasTag;
  onChangeColor(color: string): void;
}

/** 颜色标签的色点：点开调色板，选色后立即提交（失败由行内错误条承接）。 */
function ColorTagControl({ tag, onChangeColor }: ColorTagControlProps) {
  const [paletteOpen, setPaletteOpen] = useState(false);

  return (
    <div className="relative flex-none">
      <button
        type="button"
        className={COLOR_SWATCH_CLASS}
        aria-label={TAG_STRINGS.changeColor}
        aria-expanded={paletteOpen}
        data-action-ui-id={ACTION_ID.colorIndicator}
        style={{ backgroundColor: getCanvasTagPresentationColor(tag.color) }}
        onClick={() => setPaletteOpen((open) => !open)}
      />
      {paletteOpen ? (
        <div className={PALETTE_POPOVER_CLASS} role="group" aria-label={TAG_STRINGS.changeColor}>
          {CANVAS_TAG_COLOR_PALETTE.map((color) => (
            <button
              key={color}
              type="button"
              className={COLOR_SWATCH_CLASS}
              aria-label={color}
              data-swatch={color}
              style={{ backgroundColor: getCanvasTagPresentationColor(color) }}
              onClick={() => {
                setPaletteOpen(false);
                onChangeColor(color);
              }}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}

interface TagEntryRowProps {
  tag: CanvasTag;
  label: string;
  resolvedNames: ReadonlyMap<string, string>;
  assetCount: number;
  filterActive: boolean;
  dragging: boolean;
  onFilterToggle(): void;
  onUpdate(tagId: string, patch: { name?: string; color?: string }): Promise<void>;
  onDelete(tag: CanvasTag, trigger: HTMLElement): void;
  onDragStart(tagId: string, event: ReactPointerEvent<HTMLButtonElement>): void;
}

/** 输入框在 `aria-invalid` 时的描边色；与共用皮拼用。 */
const INVALID_NAME_INPUT_CLASS = "aria-[invalid=true]:border-destructive";

interface InlineNameEditorProps {
  tagId: string;
  value: string;
  busy: boolean;
  invalid: boolean;
  limit: TagNameInputLimit;
  onChange(value: string): void;
  onCommit(): void;
  onCancel(): void;
}

/** 行内改名输入框：长度闸、合成事件与键盘动作都收在这里。 */
function InlineNameEditor({
  tagId,
  value,
  busy,
  invalid,
  limit,
  onChange,
  onCommit,
  onCancel,
}: InlineNameEditorProps) {
  const handleChange = (event: ChangeEvent<HTMLInputElement>): void => {
    onChange(limit.acceptChange(event.target.value));
  };
  const handleCompositionEnd = (event: ReactCompositionEvent<HTMLInputElement>): void => {
    onChange(limit.finishComposition(event.currentTarget.value));
  };
  return (
    <input
      className={cn(TAG_NAME_INPUT_CLASS, INVALID_NAME_INPUT_CLASS)}
      value={value}
      disabled={busy}
      placeholder={TAG_STRINGS.namePlaceholder}
      aria-label={TAG_STRINGS.namePlaceholder}
      aria-invalid={invalid}
      data-tag-name-input={tagId}
      onChange={handleChange}
      onCompositionStart={limit.startComposition}
      onCompositionEnd={handleCompositionEnd}
      onBlur={onCommit}
      onKeyDown={(event) => handleInlineNameKeyDown(event, onCancel)}
    />
  );
}

interface FilterCountButtonProps {
  label: string;
  count: number;
  active: boolean;
  onToggle(): void;
}

/** 计数格同时是筛选开关：静止为描边胶囊，选中换成浅灰底加粗。 */
function FilterCountButton({ label, count, active, onToggle }: FilterCountButtonProps) {
  return (
    <button
      type="button"
      className={cn(COUNT_BUTTON_CLASS, active && COUNT_BUTTON_ACTIVE_CLASS)}
      data-action-ui-id={ACTION_ID.assetCount}
      aria-pressed={active}
      aria-label={formatTagString(TAG_STRINGS.filterByTag, { name: label })}
      title={formatTagString(TAG_STRINGS.hoverAssetCount, { count })}
      onClick={onToggle}
    >
      {count}
    </button>
  );
}

/** 名册里的一行：拖柄、色点或删除叉、内联名输入、计数/筛选格。 */
function TagEntryRow({
  tag,
  label,
  resolvedNames,
  assetCount,
  filterActive,
  dragging,
  onFilterToggle,
  onUpdate,
  onDelete,
  onDragStart,
}: TagEntryRowProps) {
  const [pendingName, setPendingName] = useState(label);
  const [nameSaving, setNameSaving] = useState(false);
  const [lineError, setLineError] = useState<string | null>(null);
  const nameLimit = useTagNameInputLimit(() => setLineError(TAG_STRINGS.nameLimitReached));

  // 外部名字变了（改名落地或服务端回包）时，草稿跟着换。
  useEffect(() => {
    setPendingName(label);
  }, [label]);

  const inspection = inspectTagNameDraft(pendingName, label, resolvedNames, tag.id);
  const invalid = inspection.inlineMessage !== null;
  const isColorTag = isCanvasColorTag(tag);

  const restorePendingName = useCallback((): void => {
    setPendingName(label);
  }, [label]);

  /** 提交改名：非法/重名/没变时整段跳过；有效但仅首尾空白差异时复原草稿。 */
  const commitNameDraft = useCallback(async (): Promise<void> => {
    const current = inspectTagNameDraft(pendingName, label, resolvedNames, tag.id);
    if (current.skipSave) {
      if (current.validation === null && !current.duplicate) setPendingName(label);
      return;
    }
    setNameSaving(true);
    try {
      await onUpdate(tag.id, { name: current.trimmedName });
    } catch {
      setPendingName(label);
      setLineError(TAG_STRINGS.saveFailed);
    } finally {
      setNameSaving(false);
    }
  }, [pendingName, label, onUpdate, resolvedNames, tag.id]);

  const pickColor = (color: string): void => {
    void onUpdate(tag.id, { color }).catch(() => setLineError(TAG_STRINGS.saveFailed));
  };

  return (
    <div
      className={cn(ROW_CONTAINER_CLASS, dragging && "opacity-60")}
      data-action-ui-id={ACTION_ID.row}
      data-tag-id={tag.id}
      data-dragging={dragging ? "true" : undefined}
    >
      <div className={ROW_LINE_CLASS}>
        <button
          type="button"
          className={DRAG_HANDLE_CLASS}
          aria-label={TAG_STRINGS.dragToSort}
          data-action-ui-id={ACTION_ID.dragHandle}
          onPointerDown={(event) => onDragStart(tag.id, event)}
        >
          ⠿
        </button>

        {isColorTag ? (
          <ColorTagControl tag={tag} onChangeColor={pickColor} />
        ) : (
          // 只有关键词有删除叉：颜色标签不可删（后端也拒绝这类请求）。
          <button
            type="button"
            className={KEYWORD_DELETE_BUTTON_CLASS}
            aria-label={TAG_STRINGS.delete}
            title={TAG_STRINGS.deleteKeywordInfo}
            data-action-ui-id={ACTION_ID.keywordIndicator}
            onClick={(event) => onDelete(tag, event.currentTarget)}
          >
            ×
          </button>
        )}

        <InlineNameEditor
          tagId={tag.id}
          value={pendingName}
          busy={nameSaving}
          invalid={invalid}
          limit={nameLimit}
          onChange={setPendingName}
          onCommit={() => void commitNameDraft()}
          onCancel={restorePendingName}
        />

        <FilterCountButton
          label={label}
          count={assetCount}
          active={filterActive}
          onToggle={onFilterToggle}
        />
      </div>

      {invalid ? (
        // 左缩进 54px＝拖柄 18 + 间距 8 + 色点/叉 20 + 间距 8，与输入框左边缘对齐。
        <p className={ROW_MESSAGE_CLASS}>{inspection.inlineMessage}</p>
      ) : null}
      {lineError ? <p className={ROW_MESSAGE_CLASS}>{lineError}</p> : null}
    </div>
  );
}

// ── 筛选结果与删除确认 ────────────────────────────────────────────────────

interface FilterResultPanelProps {
  assets: readonly { id: string; path: string; name?: string }[];
  onClear(): void;
}

/** 当前筛选标签命中、且在画布上的资产清单。 */
function FilterResultPanel({ assets, onClear }: FilterResultPanelProps) {
  return (
    <div className={FILTER_PANEL_CLASS} data-action-ui-id={ACTION_ID.filterResult}>
      <div className={FILTER_HEADER_CLASS}>
        <span className={FILTER_COUNT_CLASS}>
          {formatTagString(TAG_STRINGS.canvasAssetCount, { count: assets.length })}
        </span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          data-action-ui-id={ACTION_ID.filterClear}
          className="-mr-1 text-[12px] text-muted-foreground hover:text-foreground"
          onClick={onClear}
        >
          {TAG_STRINGS.clearFilter}
        </Button>
      </div>
      {assets.length === 0 ? (
        <p className={FILTER_EMPTY_CLASS}>{TAG_STRINGS.noTaggedAssets}</p>
      ) : (
        <ul className={FILTER_LIST_CLASS}>
          {assets.map((asset) => (
            <li
              key={asset.id}
              className={FILTER_ITEM_CLASS}
              data-action-ui-id={ACTION_ID.filterItem}
              data-asset-id={asset.id}
            >
              <span className="truncate text-[13px] font-medium">{asset.name ?? asset.id}</span>
              <span className="truncate font-mono text-[11px] text-muted-foreground">
                {asset.path}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface DeleteTagDialogProps {
  tag: CanvasTag;
  onCancel(): void;
  onConfirm(): void;
}

/** 关键词删除确认。取消 / Escape / 点遮罩都由 Radix 收起并交还焦点。 */
function DeleteTagDialog({ tag, onCancel, onConfirm }: DeleteTagDialogProps) {
  const displayName = resolveTagName(tag);
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onCancel();
      }}
    >
      <DialogPortal>
        {/* 面板所在工具浮坞的层级更低；对话框必须抬到其上，避免右半被压住。 */}
        <DialogOverlay className="z-[60]" />
        <DialogContent className="max-w-[420px] gap-3 z-[60]">
          <h2 className="text-sm font-medium">{DELETE_TAG_TEXT.title(displayName)}</h2>
          <p className="text-xs text-muted-foreground">
            {DELETE_TAG_TEXT.description(displayName)}
          </p>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={onCancel}
              data-action-ui-id={ACTION_ID.deleteCancel}
            >
              {DELETE_TAG_TEXT.cancel}
            </Button>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              onClick={onConfirm}
              data-action-ui-id={ACTION_ID.deleteConfirm}
            >
              {DELETE_TAG_TEXT.confirm}
            </Button>
          </div>
        </DialogContent>
      </DialogPortal>
    </Dialog>
  );
}

// ── 面板 ──────────────────────────────────────────────────────────────────

export interface TagManagerPanelProps {
  client: CanvasTagsClientLike;
  /** 资产表 + 画布资产集合的取数能力；计数与筛选都吃它。 */
  assetIndexClient: AssetIndexClientLike;
  onClose?: () => void;
  /** 开合方向；缺省 `below`（向下开、右缘对齐）。 */
  placement?: TagManagerPanelPlacement;
}

export function TagManagerPanel({
  client,
  assetIndexClient,
  onClose,
  placement = "below",
}: TagManagerPanelProps) {
  const { registry, registryRaw, loadError, reloading, reload, applyMutation } =
    useTagRegistrySession(client);

  const panelClassName = cn(
    PANEL_SURFACE_CLASS,
    TAG_MANAGER_PANEL_PLACEMENT_CLASS[placement],
  );

  // 行列表是名册的本地副本：拖拽预览与乐观换位都改这一份，名册回包后再对齐。
  const [localTags, setLocalTags] = useState<CanvasTag[]>(registry.tags);
  useEffect(() => {
    setLocalTags(registry.tags);
  }, [registry.tags]);

  const resolvedNames = useMemo(
    () => new Map(registry.tags.map((tag) => [tag.id, resolveTagName(tag)])),
    [registry.tags],
  );

  const [status, setStatus] = useState<string | null>(null);
  const [filterTagId, setFilterTagId] = useState<string | null>(null);
  const [composerOpen, setComposerOpen] = useState(false);
  const [keywordDraft, setKeywordDraft] = useState("");
  const [composerSaving, setComposerSaving] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<CanvasTag | null>(null);
  /** 触发删除确认的按钮：取消 / Escape / 点遮罩之后把焦点还回去。 */
  const deleteTriggerRef = useRef<HTMLElement | null>(null);
  /** 同一条标签在途删除只允许一次。 */
  const deletingIdsRef = useRef<Set<string>>(new Set());
  const composerLimit = useTagNameInputLimit(() => setStatus(TAG_STRINGS.nameLimitReached));

  // 资产索引是显示用的附加数据：入口可能已经拉过（节点胶囊不开面板也要显示），
  // 只有 store 还停在 idle 时这里才补拉一次。
  useEffect(() => {
    if (getAssetIndexStore().getSnapshot().status !== "idle") return;
    void loadAssetIndex(assetIndexClient);
  }, [assetIndexClient]);

  const assetSnapshot = useAssetIndexSnapshot();

  // 每行计数＝"在画布上、且打了这个标签的资产数"，与筛选共用入选判据。
  const { assetCountsByTag } = useMemo(
    () =>
      summarizeCanvasTagDownloads(
        assetSnapshot.assets,
        assetSnapshot.canvasAssetIds,
        registry.tags.map((tag) => tag.id),
      ),
    [assetSnapshot.assets, assetSnapshot.canvasAssetIds, registry.tags],
  );

  // 空字符串不是有效标签 id：与"没在筛"同义（状态里只会出现 null 或真实 id，
  // 这里仍按空值收口，避免异常名册让结果区空转）。
  const activeFilterTagId = filterTagId !== null && filterTagId !== "" ? filterTagId : null;

  const filteredAssets = useMemo(
    () =>
      activeFilterTagId === null
        ? []
        : filterCanvasAssetsByTag(
            assetSnapshot.assets,
            assetSnapshot.canvasAssetIds,
            activeFilterTagId,
          ),
    [assetSnapshot.assets, assetSnapshot.canvasAssetIds, activeFilterTagId],
  );

  /** 排序落地：先乐观换位，再发 PUT；失败回滚到名册的次序并提示。 */
  const commitReorder = useCallback(
    async (activeId: string, overId: string): Promise<void> => {
      const orderedIds = computeReorderedTagIds(localTags, activeId, overId);
      if (orderedIds === null) return;

      setLocalTags(orderTagsByIds(localTags, orderedIds));
      try {
        // 排序路由的应答体只有 `registry`，包一层交给公共骨架统一采纳。
        await applyMutation(async () => ({
          registry: await client.reorderTags(orderedIds, registry.revision),
        }));
      } catch {
        setLocalTags(registry.tags);
        setStatus(TAG_STRINGS.sortFailed);
      }
    },
    [applyMutation, client, localTags, registry.revision, registry.tags],
  );

  const drag = useTagDrag((activeId, overId) => {
    void commitReorder(activeId, overId);
  });

  const displayTags = useMemo(() => {
    if (drag.preview === null) return localTags;
    const reorderedIds = computeReorderedTagIds(
      localTags,
      drag.preview.activeId,
      drag.preview.overId,
    );
    return reorderedIds === null ? localTags : orderTagsByIds(localTags, reorderedIds);
  }, [drag.preview, localTags]);

  const dismissComposer = (): void => {
    setKeywordDraft("");
    setComposerOpen(false);
  };

  const handleKeywordDraftChange = (event: ChangeEvent<HTMLInputElement>): void => {
    setKeywordDraft(composerLimit.acceptChange(event.target.value));
  };

  const handleKeywordCompositionEnd = (event: ReactCompositionEvent<HTMLInputElement>): void => {
    setKeywordDraft(composerLimit.finishComposition(event.currentTarget.value));
  };

  const handleCreateKeyword = useCallback(async (): Promise<void> => {
    if (composerSaving) return;
    const name = keywordDraft.trim();
    if (name === "") {
      setKeywordDraft("");
      setComposerOpen(false);
      return;
    }
    const validation = validateCanvasTagName(name);
    const duplicate = isTagNameTaken(name, resolvedNames);
    if (validation !== null || duplicate) {
      setStatus(
        duplicate
          ? TAG_STRINGS.nameTaken
          : validation === "required"
            ? TAG_STRINGS.nameRequired
            : TAG_STRINGS.nameTooLong,
      );
      setKeywordDraft("");
      setComposerOpen(false);
      return;
    }
    setComposerSaving(true);
    try {
      await applyMutation(() =>
        client.createTag({ name, revision: registry.revision }),
      );
      setKeywordDraft("");
      setComposerOpen(false);
    } catch {
      setStatus(TAG_STRINGS.saveFailed);
    } finally {
      setComposerSaving(false);
    }
  }, [applyMutation, client, composerSaving, keywordDraft, registry.revision, resolvedNames]);

  const handleUpdate = useCallback(
    async (tagId: string, patch: { name?: string; color?: string }): Promise<void> => {
      await applyMutation(() =>
        client.updateTag(tagId, { ...patch, revision: registry.revision }),
      );
    },
    [applyMutation, client, registry.revision],
  );

  /** 删除的公共落点：在途去重 → 发 DELETE → 回执喂两个下游。 */
  const handleDelete = useCallback(
    async (tag: CanvasTag): Promise<void> => {
      if (deletingIdsRef.current.has(tag.id)) return;
      deletingIdsRef.current.add(tag.id);
      try {
        const deletion = await applyMutation(() =>
          client.deleteTag(tag.id, registry.revision),
        );
        // 回执里的 updatedAssets 有两个消费者，缺一个就有一半是旧数据：
        //   ① 资产索引快照（计数/筛选读它）；② 画布节点的 data 副本（窗口事件）。
        getAssetIndexStore().mergeAssetTagIds(deletion.updatedAssets);
        requestAssetTagSync(deletion.updatedAssets);
      } catch {
        setStatus(TAG_STRINGS.deleteFailed);
      } finally {
        deletingIdsRef.current.delete(tag.id);
      }
    },
    [applyMutation, client, registry.revision],
  );

  const requestDelete = useCallback((tag: CanvasTag, trigger: HTMLElement): void => {
    deleteTriggerRef.current = trigger;
    setPendingDelete(tag);
  }, []);

  const cancelDelete = useCallback((): void => {
    setPendingDelete(null);
  }, []);

  const confirmDelete = useCallback(async (): Promise<void> => {
    const target = pendingDelete;
    if (target === null) return;
    setPendingDelete(null);
    await handleDelete(target);
  }, [handleDelete, pendingDelete]);

  // 对话框卸载之后再把焦点还给触发钮，避免模态焦点管理把它抢回去。
  useEffect(() => {
    if (pendingDelete !== null) return;
    const trigger = deleteTriggerRef.current;
    if (trigger === null) return;
    deleteTriggerRef.current = null;
    trigger.focus();
  }, [pendingDelete]);

  if (loadError) {
    return (
      <div
        className={cn(panelClassName, "gap-2 p-3")}
        data-action-ui-id={ACTION_ID.panel}
        role="alert"
      >
        <p className="m-0 text-[13px] break-words text-destructive">
          读取标签名册失败：{loadError}
        </p>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="self-start border border-border"
          disabled={reloading}
          aria-busy={reloading}
          onClick={() => void reload().catch(() => undefined)}
        >
          重试
        </Button>
      </div>
    );
  }

  return (
    <div
      className={panelClassName}
      data-action-ui-id={ACTION_ID.panel}
      // 首帧与真名册可能长得一样（都从种子名册起步），自动化用这个属性划界。
      data-loaded={registryRaw === null ? "false" : "true"}
    >
      <div className={PANEL_HEADER_CLASS}>
        <span className="text-[14px] font-semibold">{TAG_STRINGS.manage}</span>
        {onClose ? (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label="关闭"
            onClick={onClose}
            className="ml-auto size-6 text-muted-foreground"
          >
            <X aria-hidden="true" />
          </Button>
        ) : null}
      </div>

      <div className={PANEL_SCROLL_CLASS} data-action-ui-id={ACTION_ID.scroll}>
        {TAG_GROUPS.map((group) => {
          const groupTags = displayTags.filter((tag) =>
            group.kind === "color" ? isCanvasColorTag(tag) : isCanvasKeywordTag(tag),
          );
          const composerVisible = group.kind === "keyword" && composerOpen;
          return (
            <section
              key={group.kind}
              data-tag-group={group.kind}
              className={GROUP_SECTION_CLASS}
            >
              <div className={GROUP_HEADER_CLASS}>
                <span className={GROUP_TITLE_CLASS} title={group.info}>
                  {group.label}
                </span>
                {group.kind === "keyword" ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={composerOpen}
                    aria-label={TAG_STRINGS.newKeyword}
                    data-action-ui-id={ACTION_ID.newKeyword}
                    className="-mr-1 text-[12px] text-muted-foreground hover:text-foreground"
                    onClick={() => {
                      setKeywordDraft("");
                      setComposerOpen(true);
                    }}
                  >
                    + {TAG_STRINGS.add}
                  </Button>
                ) : null}
              </div>

              <div className={GROUP_BODY_CLASS}>
                {groupTags.map((tag) => (
                  <TagEntryRow
                    key={tag.id}
                    tag={tag}
                    label={resolveTagName(tag)}
                    resolvedNames={resolvedNames}
                    assetCount={assetCountsByTag.get(tag.id) ?? 0}
                    filterActive={filterTagId === tag.id}
                    dragging={drag.preview?.activeId === tag.id}
                    onFilterToggle={() =>
                      setFilterTagId((current) => (current === tag.id ? null : tag.id))
                    }
                    onUpdate={handleUpdate}
                    onDelete={requestDelete}
                    onDragStart={drag.beginDrag}
                  />
                ))}

                {composerVisible ? (
                  // 新建行与数据行共用几何：两个占位格撑出同样的左边缘。
                  <div
                    className={CREATE_ROW_CONTAINER_CLASS}
                    data-action-ui-id={ACTION_ID.createRow}
                  >
                    <div className={ROW_LINE_CLASS}>
                      <span className="w-[18px] flex-none" aria-hidden="true" />
                      <span className="size-5 flex-none" aria-hidden="true" />
                      <input
                        className={TAG_NAME_INPUT_CLASS}
                        autoFocus
                        value={keywordDraft}
                        disabled={composerSaving}
                        placeholder={TAG_STRINGS.keywordPlaceholder}
                        aria-label={TAG_STRINGS.keywordPlaceholder}
                        data-action-ui-id={ACTION_ID.createInput}
                        onChange={handleKeywordDraftChange}
                        onCompositionStart={composerLimit.startComposition}
                        onCompositionEnd={handleKeywordCompositionEnd}
                        onBlur={() => void handleCreateKeyword()}
                        onKeyDown={(event) =>
                          handleComposerKeyDown(event, {
                            submit: () => void handleCreateKeyword(),
                            dismiss: dismissComposer,
                          })
                        }
                      />
                    </div>
                  </div>
                ) : null}

                {groupTags.length === 0 && !composerVisible ? (
                  <p className={EMPTY_HINT_CLASS}>{EMPTY_GROUP_HINT}</p>
                ) : null}
              </div>
            </section>
          );
        })}
      </div>

      {activeFilterTagId !== null ? (
        <FilterResultPanel assets={filteredAssets} onClear={() => setFilterTagId(null)} />
      ) : null}

      {status ? (
        // 这一行的文案以失败/拒绝为主，故走状态色的"失败红"。
        <p className={STATUS_LINE_CLASS} role="status">
          {status}
        </p>
      ) : null}

      {pendingDelete !== null ? (
        <DeleteTagDialog
          tag={pendingDelete}
          onCancel={cancelDelete}
          onConfirm={() => void confirmDelete()}
        />
      ) : null}
    </div>
  );
}
