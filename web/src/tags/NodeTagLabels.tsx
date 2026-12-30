/** 节点上的标签胶囊。
 *
 * ## 数据链（逐段核过）
 *
 * 节点组件把 `tagIds={meta2?.tagIds}`（来自 `useAssetMeta(nodeId)`——**资产元数据 store**，
 * 不是 `node.data`）交给头部；头部用 `useNodeTagColors(tagIds)` 求色，`hasColorTag` 为真时
 * 在头部右侧渲染这一行（`ml-auto w-max shrink-0 pl-2`，
 * `data-action-ui-id="canvas.node-tag-label-row"`）。
 *
 * ## ★ 三条承重的判据（少一条画出来的东西就不对）
 *
 * 1. **只画彩色标签**：resolver 是
 *    `resolveTagIds(tagIds, registry).filter(isCanvasColorTag)`——
 *    **关键字标签不上画布**（`canvasTags.keywordInfo`＝"与画布标签不同，**关键词不会显示在画布上**，
 *    可用于关联、搜索和筛选素材。"）。
 * 2. **最多一条**：`.slice(0, MAX_VISIBLE_CANVAS_TAG_COLORS)`，而
 *    `MAX_VISIBLE_CANVAS_TAG_COLORS = MAX_COLOR_TAGS_PER_ASSET = 1`；
 *    `NodeTagLabels` 自己还再 `slice(0, NODE_TAG_MAX_VISIBLE_COLORS)`，那个也等于 1。
 * 3. **位置在节点头部右侧**（`ml-auto … shrink-0 pl-2`）——**不是**浮在节点左下角。
 *
 * ## 怎么挂上去
 *
 * 不包注册表里的组件（那会让 `NodeRegistry` 交回"替身"——基座有一条断言钉着这件事）。
 * 由**节点组件自己**在头里渲一个 `<NodeTagLabels/>`，`tagIds` 从
 * `useNodeTags(nodeId, data)` 取（本组件在画布子树里，够得到 `useReactFlow`）。
 * 接线在 `nodes/MediaNode.tsx` / `nodes/TextNode.tsx` 的头部各一行（已授权）。
 *
 * ## P-164：贴标入口
 *
 * - **快选钮只在"选中 ∧ 资产还没有任何标签 ∧ 不处于多选"时出现**——
 *   判据 `visible && !isMultiSelect && nodeId && assetMeta?.path && !assetMeta.tagIds?.length`。
 *   已打标签后要换色/摘除：摘胶囊上的叉，快选钮随"无标签"重新出现。
 * - **挑选面板是两层语义**：画布标签（七色，单选替换）＋关键词（可多选、不上画布）。
 *   `applied` 读的是资产行的**完整** `tagIds`，不是节点上那一条彩色胶囊——否则
 *   关键词永远显示"未贴"（toggle 会一直发 assign）。
 * - **写路由只有一条**：`PATCH /api/assets/tags/mutations/batch`
 *   （`{assetIds, tagId, operation}`，经 `assetIndex.mutateAssetTag`）。彩色 `assign`
 *   由后端做"新色置首、旧色全摘"（`canvas/asset_tags.py` 的
 *   `mutate_canvas_asset_tag_ids`），前端不自己拼整份 `tagIds`。
 * - **新建关键词格**（本组件补）：
 *   入口按钮 `aria-label` = `canvasTags.newKeyword`「新建关键词」、
 *   `data-action-ui-id="canvas.node-tag-create"`；
 *   点开一行输入（`canvasTags.keywordPlaceholder`「输入关键词」，
 *   `canvas.node-tag-create-input`）。建完**立即贴到当前节点**：
 *   建完紧接着 `updateAssignments(tagId, assets, "assign")`，本文件同样走
 *   `mutateAssetTag(..., "assign")`。
 *   **同名不建第二条**：显示名与名册里已有条目相同 ⇒ 直接贴那一条。
 */

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useNodeId, useReactFlow, useStore } from "@xyflow/react";
import { Check, Plus, Tag as TagIcon } from "lucide-react";
import { Button } from "../components/ui/button";
import { cn } from "../lib/utils";
import {
  Dialog,
  DialogContent,
  DialogOverlay,
  DialogPortal,
} from "../components/ui/dialog";
import {
  getCanvasTagPresentationColor,
  isCanvasColorTag,
  isCanvasKeywordTag,
  resolveTagIds,
  validateCanvasTagName,
  type CanvasTag,
  type CanvasTagRegistry,
} from "./tagRegistry";
import {
  getDefaultAssetIndexClient,
  mutateAssetTag,
  removeAssetTag,
  useAssetIndexSnapshot,
} from "./assetIndex";
import { getDefaultCanvasTagsClient } from "./canvasTagsClient";
import { publishTagRegistry, useTagRegistrySnapshot } from "./tagRegistryStore";
import { TAG_NAME_INPUT_CLASS, useTagNameInputLimit } from "./tagNameInput";
import { TAG_STRINGS, resolveTagName } from "./tagStrings";
// 换壳后：这条 `import "./tagManager.css"` 摘了——本文件的类全改走 token
// 工具类之后，该表里 `.node-tag-*` 一族就已零引用；`TagManagerPanel` 也换完后，
// 旧表整份零引用。**磁盘文件保留**（留待统一清理）。

/** 一条资产最多画几条彩色标签。（`MAX_VISIBLE_CANVAS_TAG_COLORS` = 1） */
export const MAX_VISIBLE_CANVAS_TAG_COLORS = 1;

/**
 * 移除节点标签确认框的文案（危险操作先确认）。
 * ★ 本部署没有撤销缓冲 ⇒ 统一写「删除后不可恢复」。
 */
const TAG_REMOVE_TEXT = {
  title: (name: string) => `移除标签「${name}」？`,
  description: (name: string) => `将从该素材上移除「${name}」。删除后不可恢复。`,
  confirm: "移除",
  cancel: "取消",
} as const;

/**
 * 纯函数：一组 `tagIds` → **该画在节点上的**标签。
 *
 * 三道判据：
 * ① `resolveTagIds`（名册里没有的 id 直接丢）
 * ② `filter(isCanvasColorTag)`（**关键字不上画布**）
 * ③ `slice(0, 1)`
 */
export function nodeTagLabels(tagIds: readonly string[] | undefined, registry: CanvasTagRegistry): CanvasTag[] {
  return resolveTagIds(tagIds, registry)
    .filter(isCanvasColorTag)
    .slice(0, MAX_VISIBLE_CANVAS_TAG_COLORS);
}

type NodeWithAsset = { assetId?: string; data?: Record<string, unknown> };

function readAssetId(node: NodeWithAsset | undefined): string | undefined {
  // 节点层的 `assetId` 优先，`data.assetId` 是副本兜底（与 `persistFile.assetIdOf` 同标准）。
  const direct =
    typeof node?.assetId === "string" && node.assetId.length > 0 ? node.assetId : undefined;
  const mirrored = node?.data?.assetId;
  return (
    direct ?? (typeof mirrored === "string" && mirrored.length > 0 ? mirrored : undefined)
  );
}

/** 节点 `data.tagIds` 那份副本（`assetTagSync` 维护的同一格）——资产索引没到时兜底。 */
function readNodeTagIds(node: NodeWithAsset | undefined): string[] | undefined {
  const value = node?.data?.tagIds;
  if (!Array.isArray(value)) return undefined;
  return value.filter((candidate): candidate is string => typeof candidate === "string");
}

/**
 * 这个节点挂的是哪条资产 —— 用 `useNodeId()` 从 React Flow 里取，
 * **不需要节点组件往下传**（胶囊要能自己发摘除请求）。
 */
export function useNodeAssetId(): string | undefined {
  const nodeId = useNodeId();
  const { getNode } = useReactFlow();
  if (!nodeId) return undefined;
  return readAssetId(getNode(nodeId) as NodeWithAsset | undefined);
}

/**
 * 这个节点的**完整** `tagIds` —— 资产行优先，节点 `data.tagIds` 副本兜底。
 *
 * Why 不能只读资产行：资产索引是附加数据（`loadAssetIndex` 失败时不抛），
 * 而节点上的副本已经能表达"有没有标签"。没有它，索引一次没拉到，快选钮的
 * "仅当没有标签"判据就会把已打标的节点也当成空的。
 */
export function useNodeAssetTagIds(): string[] | undefined {
  const nodeId = useNodeId();
  const { getNode } = useReactFlow();
  const { assets } = useAssetIndexSnapshot();
  if (!nodeId) return undefined;
  const node = getNode(nodeId) as NodeWithAsset | undefined;
  const assetId = readAssetId(node);
  if (!assetId) return undefined;
  const asset = assets.find((candidate) => candidate.id === assetId);
  return asset?.tagIds ?? readNodeTagIds(node);
}

/** 读这个节点的资产标签：节点 id → 节点上的 `assetId` → 资产表里的 `tagIds` → 名册解析。 */
export function useNodeTags(
  nodeId: string,
  data: Record<string, unknown> | undefined,
): CanvasTag[] {
  const { getNode } = useReactFlow();
  const { assets } = useAssetIndexSnapshot();
  const registry = useTagRegistrySnapshot();
  const node = getNode(nodeId) as NodeWithAsset | undefined;
  const assetId =
    readAssetId(node) ?? readAssetId({ data: data as Record<string, unknown> | undefined });
  if (!assetId) return [];
  const asset = assets.find((candidate) => candidate.id === assetId);
  return nodeTagLabels(asset?.tagIds ?? readNodeTagIds(node), registry);
}

/**
 * 摘掉一条标签。
 *
 * **两个下游都喂**（与写路由那条同一个规矩，少一个就有一半是旧的）：
 * ① `mergeAssetTagIds`（计数/筛选读的快照）② `requestAssetTagSync`（节点 `data.tagIds` 副本 → 落盘）。
 */
export function useNodeTagRemoval(): ((tag: CanvasTag) => void) | undefined {
  const assetId = useNodeAssetId();
  const client = getDefaultAssetIndexClient();
  const pendingRef = useRef<boolean>(false);
  if (!assetId || !client) return undefined; // 没得摘就别画那个叉

  return (tag: CanvasTag): void => {
    if (pendingRef.current) return; // 连点只发一次
    pendingRef.current = true;
    void (async () => {
      try {
        // 两个下游都在 `removeAssetTag` 里喂（那一条是"两半"唯一可断言的地方）。
        await removeAssetTag(client, assetId, tag.id);
      } catch (error) {
        // 不静默（工程规范底线 #7）：失败要有痕迹。
        console.error("[canvas] 摘标签失败:", error);
      } finally {
        pendingRef.current = false;
      }
    })();
  };
}

/**
 * 胶囊那一行。**纯展示**——`tags` 是入参。
 *
 * 调用方负责把它放进头部那条 `ml-auto` 的位置（见 `MediaNode` / `TextNode` 的头）。
 */
/**
 * 节点上的打标入口。
 *
 * | 项 | 做法 |
 * |---|---|
 * | 可见判据 | `visible: selected`（本壳没有交互式媒体那套概念 → 记录） |
 * | `aria-label` | `canvasTags.entry`「标签」 |
 * | `data-action-ui-id` | `canvas.node-tag-trigger` |
 * | `onPointerDown` / `onClick` | 都 `stopPropagation` |
 * | 点了 | 开**本组件内的挑选面板**（`CanvasTagPickerPanel` 的最小版） |
 *
 * 位置在节点头部右侧（`absolute -top-1 right-0`）。
 */
function NodeQuickTagTrigger({
  nodeId,
  open,
  onToggle,
}: {
  nodeId: string;
  open: boolean;
  onToggle(): void;
}): ReactNode {
  return (
    // 定位 `absolute -top-1 right-0`；
    // 包含块＝`.react-flow__node`。形制是 28px 圆钮（`size-7 rounded-full`），
    // 不是文字按钮——文字版会压住节点头部。
    <Button
      type="button"
      variant="secondary"
      size="icon"
      className="nodrag nopan nowheel absolute -top-1 right-0 z-10 size-7 flex-none rounded-full border border-border bg-popover shadow-pop hover:border-muted-foreground/40"
      aria-label={TAG_STRINGS.entry}
      aria-expanded={open}
      data-action-ui-id="canvas.node-tag-trigger"
      data-node-id={nodeId}
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => {
        event.stopPropagation();
        onToggle();
      }}
    >
      <TagIcon aria-hidden="true" />
    </Button>
  );
}

/**
 * 挑选面板 —— 关键词/彩色标签的挑选面。
 *
 * **toggle 语义**：**已经贴上的点一下摘掉、没贴的点一下贴上**。两个下游都喂
 * （走 `mutateAssetTag`）。
 *
 * **新建关键词格**（本组件补）：
 * - 入口按钮：`aria-label` = `canvasTags.newKeyword`「新建关键词」，
 *   `data-action-ui-id="canvas.node-tag-create"`，可见内容＝加号＋`canvasTags.add`「添加」。
 *   红测契约（`p164Semantics.test.tsx` g）要求面板 `textContent` 含「新建关键词」，
 *   故在「添加」后补一个 `sr-only` 全名——**可见字不变**。
 * - 输入行：占位/`aria-label` = `canvasTags.keywordPlaceholder`「输入关键词」，
 *   `data-action-ui-id="canvas.node-tag-create-input"`。
 *   Enter / 失焦提交，Escape 取消。
 * - 提交闭包在父件（`createKeyword`）：同名复用已有标签、否则建完即贴当前节点。
 *
 * ⚠️ **仍未做的**：分组页签、颜色标签的"每资产最多一条"提示、拖拽锚点跟随、重命名编辑态。
 */
function CanvasTagPickerPanel({
  registry,
  appliedTagIds,
  onPick,
  onCreate,
  onClose,
}: {
  registry: CanvasTagRegistry;
  appliedTagIds: readonly string[];
  onPick(tag: CanvasTag): void;
  /** 建（或复用同名）关键词并**立即贴到当前节点**；失败时 reject。 */
  onCreate(name: string): Promise<void>;
  onClose(): void;
}): ReactNode {
  const applied = new Set(appliedTagIds);
  const colorTags = registry.tags.filter(isCanvasColorTag);
  const keywordTags = registry.tags.filter(isCanvasKeywordTag);
  /** 新建行是否开着。 */
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  /** 在途（连点闸）。 */
  const [creatingSaving, setCreatingSaving] = useState(false);
  const creatingSavingRef = useRef(false);
  /** 可读失败提示（本仓没有 toast 层，这一句落在面板里）。 */
  const [createError, setCreateError] = useState<string | null>(null);
  const createLimit = useTagNameInputLimit(() => setCreateError(TAG_STRINGS.nameLimitReached));

  const resetCreate = (): void => {
    setNewName("");
    setCreating(false);
  };

  /**
   * 新建关键词的逐支判定：空名＝静默收起；名字非法＝提示后收起；
   * 同名＝复用（父件做）；否则建。成功/失败都收起新建行；失败留一行可读提示。
   */
  const handleCreate = async (): Promise<void> => {
    if (creatingSavingRef.current) return;
    const name = newName.trim();
    if (!name) {
      resetCreate();
      return;
    }
    const validation = validateCanvasTagName(name);
    if (validation) {
      setCreateError(
        validation === "required" ? TAG_STRINGS.nameRequired : TAG_STRINGS.nameTooLong,
      );
      resetCreate();
      return;
    }
    creatingSavingRef.current = true;
    setCreatingSaving(true);
    try {
      await onCreate(name);
      setCreateError(null);
      resetCreate();
    } catch {
      // 只给稳定文案：服务端原始 message 可能带内部 id，不上屏（底线 #7 的日志在父件）。
      setCreateError(TAG_STRINGS.saveFailed);
      resetCreate();
    } finally {
      creatingSavingRef.current = false;
      setCreatingSaving(false);
    }
  };

  return (
    // 浮层皮对样张 `.float-panel`：--popover 底 + 发丝边 + 控件档圆角 + `--shadow-pop`。
    // 定位：**触发器下方、右缘对齐**（包含块＝`.react-flow__node`）——朝右开会在
    // 画布右缘出屏：面板是浮动定位，不绑死在节点右侧。
    // `visibility: visible`（内联，不靠样式表）：React Flow 在节点测量完成前给
    // `.react-flow__node` 打 `visibility:hidden`（真机上测量后即恢复；jsdom 里永远停在
    // hidden）。visibility 可被子元素覆盖——面板是"用户点开才挂"的浮层，自己声明
    // visible 才在无障碍树里（`getByRole`）看得到；内联是因为测试环境不加载 Tailwind 表。
    <div
      // `nodrag nopan nowheel`：面板挂在节点 DOM 内——不加，React Flow 会把输入框里的
      // 拖选当节点拖拽、把面板滚轮当画布缩放（与触发钮同一套类）。
      className="nodrag nopan nowheel absolute top-8 right-0 z-[11] max-h-[300px] w-56 overflow-y-auto rounded-sm border border-border bg-popover p-1 text-left shadow-pop"
      style={{ visibility: "visible" }}
      data-action-ui-id="canvas.tag-picker-panel"
    >
      <div className="flex items-center justify-between px-1.5 pt-0.5 pb-1 text-[12px] text-muted-foreground">
        <span title={TAG_STRINGS.canvasLabelInfo}>{TAG_STRINGS.colorLabels}</span>
        <button
          type="button"
          className="cursor-pointer border-0 bg-transparent text-[14px] leading-none text-muted-foreground hover:text-foreground"
          data-action-ui-id="canvas.tag-picker-close"
          aria-label={TAG_STRINGS.clearFilter}
          onClick={onClose}
        >
          ×
        </button>
      </div>
      <ul className="m-0 list-none p-0">
        {colorTags.map((tag) => (
          <TagPickerRow key={tag.id} tag={tag} on={applied.has(tag.id)} onPick={onPick} />
        ))}
      </ul>
      <div className="mx-1 my-1 border-t border-border/60" aria-hidden="true" />
      <div className="flex items-center justify-between pl-1.5 pr-1 pb-1">
        <span className="text-[12px] text-muted-foreground" title={TAG_STRINGS.keywordInfo}>
          {TAG_STRINGS.keywords}
        </span>
        {/* 新建关键词入口：可见字「添加」＋ 加号。 */}
        <button
          type="button"
          disabled={creating}
          aria-label={TAG_STRINGS.newKeyword}
          data-action-ui-id="canvas.node-tag-create"
          className="flex h-[22px] shrink-0 cursor-pointer items-center gap-0.5 rounded-full border border-border px-[7px] text-[11px] text-foreground/70 hover:border-foreground/80 hover:bg-secondary hover:text-foreground disabled:pointer-events-none disabled:opacity-50"
          onClick={() => {
            setNewName("");
            setCreating(true);
            setCreateError(null);
          }}
        >
          <Plus className="size-3" aria-hidden="true" />
          <span>{TAG_STRINGS.add}</span>
          {/* 红测契约（p164Semantics g）：面板文本要含「新建关键词」；可见字仍是「添加」。 */}
          <span className="sr-only">{TAG_STRINGS.newKeyword}</span>
        </button>
      </div>
      <ul className="m-0 list-none p-0">
        {keywordTags.map((tag) => (
          <TagPickerRow key={tag.id} tag={tag} on={applied.has(tag.id)} onPick={onPick} />
        ))}
      </ul>
      {creating ? (
        // 新建行：
        // 左边留一个关键词空心环，与下面的关键词行对齐。
        <div
          className="mt-1 flex items-center gap-1.5 px-1.5"
          data-action-ui-id="canvas.node-tag-create-row"
        >
          <span
            className="size-2 flex-none rounded-full border border-muted-foreground"
            aria-hidden="true"
            data-canvas-keyword-mark=""
          />
          <input
            autoFocus
            value={newName}
            disabled={creatingSaving}
            placeholder={TAG_STRINGS.keywordPlaceholder}
            aria-label={TAG_STRINGS.keywordPlaceholder}
            data-action-ui-id="canvas.node-tag-create-input"
            // 输入框要能按下拖选文字：`nodrag` 挡节点拖拽，`nopan` 挡画布平移，
            // `nowheel` 挡面板内滚动被当成画布缩放。共享皮不动，只在本处叠加。
            className={cn(TAG_NAME_INPUT_CLASS, "nodrag nopan nowheel")}
            onChange={(event) => setNewName(createLimit.acceptChange(event.target.value))}
            onCompositionStart={createLimit.startComposition}
            onCompositionEnd={(event) =>
              setNewName(createLimit.finishComposition(event.currentTarget.value))
            }
            onBlur={() => void handleCreate()}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void handleCreate();
              }
              if (event.key === "Escape") {
                event.preventDefault();
                event.stopPropagation();
                resetCreate();
              }
            }}
          />
        </div>
      ) : null}
      {createError !== null ? (
        <p className="mx-1.5 mt-1 mb-0.5 text-[12px] break-words text-destructive" role="alert">
          {createError}
        </p>
      ) : null}
    </div>
  );
}

/** 挑选面板的一行：彩色走色点、关键词走空心环（marker 两档）。 */
function TagPickerRow({
  tag,
  on,
  onPick,
}: {
  tag: CanvasTag;
  on: boolean;
  onPick(tag: CanvasTag): void;
}): ReactNode {
  return (
    <li>
      <button
        type="button"
        // 贴上的那一条走橙**文字**档（`--accent-ink`；样张 `.ftab[aria-pressed=true]`
        // 的同一用法：选中态用小面积橙信号，不做底色）。
        className={`flex w-full cursor-pointer items-center gap-1.5 rounded-sm border-0 px-1.5 py-1 text-left text-[13px] hover:bg-secondary ${
          on ? "text-accent-ink" : "text-foreground"
        }`}
        data-action-ui-id="canvas.tag-picker-item"
        data-tag-id={tag.id}
        aria-pressed={on}
        onClick={() => onPick(tag)}
      >
        {isCanvasColorTag(tag) ? (
          <span
            className="size-2 flex-none rounded-full"
            aria-hidden="true"
            style={{ backgroundColor: getCanvasTagPresentationColor(tag.color) }}
          />
        ) : (
          // 关键词环：空心圆。
          <span
            className="size-2 flex-none rounded-full border border-muted-foreground"
            aria-hidden="true"
            data-canvas-keyword-mark=""
          />
        )}
        <span className="min-w-0 flex-1 truncate">{resolveTagName(tag)}</span>
        {on ? <Check className="size-3 flex-none" aria-hidden="true" /> : null}
      </button>
    </li>
  );
}

export function NodeTagLabels({
  tags,
}: {
  tags: readonly CanvasTag[];
}): ReactNode {
  const nodeId = useNodeId();
  const onRemove = useNodeTagRemoval();
  const { getNode } = useReactFlow();
  const assetId = useNodeAssetId();
  const assetTagIds = useNodeAssetTagIds();
  const registry = useTagRegistrySnapshot();
  const client = getDefaultAssetIndexClient();
  // 多选时快选钮收起——它只服务"这一张还没打标"。
  // 用 `useStore` 订阅选中数而不是 `getNode().selected`：别的节点被选中时本节点
  // 自己的 `selected` 不变，靠本节点重渲是收不到那次变化的。
  const selectedNodeCount = useStore((state) =>
    state.nodes.reduce((count, node) => count + (node.selected ? 1 : 0), 0),
  );
  const [pickerOpen, setPickerOpen] = useState(false);
  /** 等待确认移除的那条标签（`null` ＝ 确认框没开）。 */
  const [removeTarget, setRemoveTarget] = useState<CanvasTag | null>(null);
  /** 触发钮（取消 / Escape / 点遮罩之后要把焦点还回去）。 */
  const removeTriggerRef = useRef<HTMLElement | null>(null);
  // 焦点在**关闭并卸载之后**才还（Why 不在 close 里同步 focus：模态 FocusScope 还挂着时
  // 会把焦点抢回对话框，等它卸载完再还才落得住）。取消 / Escape / 点遮罩都走这里。
  // ⚠️ 必须在下面那个提前 return 之前——hook 不许条件调用。
  useEffect(() => {
    if (removeTarget !== null) return;
    const trigger = removeTriggerRef.current;
    if (trigger === null) return;
    removeTriggerRef.current = null;
    trigger.focus();
  }, [removeTarget]);
  const selected = Boolean(
    (getNode(nodeId ?? "") as { selected?: boolean } | undefined)?.selected,
  );

  const visible = tags.slice(0, MAX_VISIBLE_CANVAS_TAG_COLORS);
  // 没有可操作的东西就什么都不画（**位置**：绝对定位的祖先里最近的是 `.react-flow__node`）。
  if (!nodeId || (!selected && visible.length === 0)) return null;
  const canPick = Boolean(assetId && client);
  // ★ 判据：`selected && !isMultiSelect && assetMeta?.path &&
  // !assetMeta.tagIds?.length`。打了标签就不再出快选钮——换色/摘除走胶囊的叉，
  // 摘空之后它自己回来（不做"已打标也能改"的加法）。
  const canQuickTag =
    selected && selectedNodeCount <= 1 && Boolean(assetId) && (assetTagIds?.length ?? 0) === 0;

  const pick = (tag: CanvasTag): void => {
    if (!assetId || !client) return;
    // applied 必须读**完整** tagIds（含关键词）；只看节点上那一条彩色胶囊会
    // 把所有关键词都当成"没贴"，toggle 永远只发 assign。
    const already = (assetTagIds ?? visible.map((candidate) => candidate.id)).includes(tag.id);

    void mutateAssetTag(client, assetId, tag.id, already ? "remove" : "assign").catch((error) => {
      // 不静默（底线 #7）。
      console.error("[canvas] 打标失败:", error);
    });
  };

  /**
   * 新建关键词 ——「同名复用 / 建」两支 ＋「建完马上 assign」。
   *
   * 两条分支都**只发一条 tagId 写**：`mutateAssetTag` 的出网体是
   * `{assetIds, tagId, operation}`（白名单三键），前端不拼整份 `tagIds`。
   * 失败时向外抛：面板只上屏稳定文案（`canvasTags.saveFailed`），服务端原始 message
   * （可能带内部 id）只进日志。
   */
  const createKeyword = async (name: string): Promise<void> => {
    const assetClient = getDefaultAssetIndexClient();
    if (!assetId || !assetClient) {
      // 面板只在 `canPick`（assetId ∧ 客户端）时挂载；走到这里是契约破裂，别静默。
      console.error("[canvas] 新建关键词失败：资产索引未就绪");
      throw new Error("asset index is not ready");
    }
    const tagClient = getDefaultCanvasTagsClient();
    // 同名复用：判据是**显示名** trim 后全等，且在整份名册里找（不限 keyword），
    //。这样不会建出第二条同名标签。
    const duplicate = registry.tags.find((tag) => resolveTagName(tag).trim() === name);
    if (duplicate) {
      try {
        await mutateAssetTag(assetClient, assetId, duplicate.id, "assign");
      } catch (error) {
        // 同名复用走不到下方 create 的 try：面板只上屏稳定文案（saveFailed），
        // 原始错误就在这里落日志，不许静默（底线 #7）。
        console.error("[canvas] 新建关键词失败（同名复用）:", error);
        throw error;
      }
      return;
    }
    try {
      const created = await tagClient.createTag({ name, revision: registry.revision });
      publishTagRegistry(created.registry);
      // 建完立即贴到当前节点。
      await mutateAssetTag(assetClient, assetId, created.tag.id, "assign");
    } catch (error) {
      // 名册可能过期（同名 / 修订冲突）：重取一次，下一次尝试才走得到「同名复用」。
      // 建失败时回到名册可用状态（`recoverRegistryAfterError`）。
      try {
        publishTagRegistry(await tagClient.getTagRegistry());
      } catch {
        // 重取失败不盖住原始错误（同 TagManagerPanel 的 `applyMutation`）。
      }
      console.error("[canvas] 新建关键词失败:", error);
      throw error;
    }
  };

  const closeRemoveConfirm = (): void => {
    setRemoveTarget(null);
  };

  /**
   * 确认之后才走**原来的** `onRemove`（`useNodeTagRemoval`，不复制摘除逻辑）。
   * 连点确认由钩子里既有的 `pendingRef` 挡（同一时刻只发一次）。
   */
  const confirmRemove = (): void => {
    const target = removeTarget;
    if (target === null) return;
    closeRemoveConfirm();
    onRemove?.(target);
  };

  return (
    <>
      {canQuickTag ? (
        <NodeQuickTagTrigger
          nodeId={nodeId}
          open={pickerOpen}
          onToggle={() => setPickerOpen((value) => !value)}
        />
      ) : null}
      {pickerOpen && canPick ? (
        <CanvasTagPickerPanel
          registry={registry}
          appliedTagIds={assetTagIds ?? tags.map((tag) => tag.id)}
          onPick={pick}
          onCreate={createKeyword}
          onClose={() => setPickerOpen(false)}
        />
      ) : null}
      {visible.length > 0 ? renderLabelRow() : null}
      {/* 移除标签确认（点危险操作只弹确认、不发 API）。
          浮层走既有 `ui/dialog` 四件；取消 / Escape / 点遮罩由 Radix 收起并还焦点。 */}
      {removeTarget !== null && (
        <Dialog open onOpenChange={(next) => (!next ? closeRemoveConfirm() : undefined)}>
          <DialogPortal>
            {/* z-[60]：与 TagManager 同款——画布工具浮坞 z-[57]，对话框必须到 60
                （项目约定见 OutpaintModeOverlay / FilePanel），否则会被浮坞压住。 */}
            <DialogOverlay className="z-[60]" />
            <DialogContent className="max-w-[420px] gap-3 z-[60]">
              <h2 className="text-sm font-medium">
                {TAG_REMOVE_TEXT.title(resolveTagName(removeTarget))}
              </h2>
              <p className="text-xs text-muted-foreground">
                {TAG_REMOVE_TEXT.description(resolveTagName(removeTarget))}
              </p>
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={closeRemoveConfirm}
                  data-action-ui-id="canvas.node-tag-remove-cancel"
                >
                  {TAG_REMOVE_TEXT.cancel}
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={confirmRemove}
                  data-action-ui-id="canvas.node-tag-remove-confirm"
                >
                  {TAG_REMOVE_TEXT.confirm}
                </Button>
              </div>
            </DialogContent>
          </DialogPortal>
        </Dialog>
      )}
    </>
  );

  function renderLabelRow(): ReactNode {
    return (
    // 标签行：贴头部右端（`ml-auto`），最多一条（见 MAX_VISIBLE_CANVAS_TAG_COLORS）。
    <span
      className="ml-auto flex w-max flex-none gap-0.5 overflow-hidden"
      data-action-ui-id="canvas.node-tag-label-row"
    >
      {visible.map((tag) => {
        // `canRemove = Boolean(tag.id && onTagRemove)`——
        // 没有摘除通道时**不画那个叉**（不做一个按不动的假按钮）。
        const canRemove = Boolean(tag.id && onRemove);
        return (
          <span
            key={tag.id}
            // 胶囊底＝标签数据色（内联样式，来自名册，不是样式表值）；
            // 字色取 `--accent-foreground`（#141414）——契约里"彩色小底上的深字"这一档
            // 就是它。
            className="group/tag relative inline-flex items-center rounded-full border border-background/25 px-1.5 text-[11px] leading-4 whitespace-nowrap text-accent-foreground"
            data-action-ui-id="canvas.node-tag-label"
            data-tag-id={tag.id}
            data-tag-name={resolveTagName(tag)}
            style={{ backgroundColor: getCanvasTagPresentationColor(tag.color) }}
            title={resolveTagName(tag)}
          >
            {/* 文字不吃指针事件（胶囊压在节点上，吃了会把节点拖拽挡掉）；hover 时
                给它让出一格（旧皮靠 `.node-tag-label:hover .node-tag-label-text`
                的 padding-right），叉才不压字。 */}
            <span className="pointer-events-none group-hover/tag:pr-2.5">{resolveTagName(tag)}</span>
            {canRemove ? (
              <button
                type="button"
                // 叉平时不显形、hover 或键盘 focus 时才出来（
                // `pointer-events-none … group-hover/tag:pointer-events-auto` 的分法）。
                className="nodrag nopan nowheel absolute right-0.5 hidden size-3 cursor-pointer items-center justify-center rounded-full border-0 bg-background/80 p-0 text-[11px] leading-none text-foreground group-hover/tag:inline-flex focus-visible:inline-flex"
                aria-label={TAG_STRINGS.removeFromAsset}
                data-action-ui-id="canvas.node-tag-remove"
                // 两条都 `stopPropagation`——不点出节点的选中与拖拽。
                onPointerDown={(event) => event.stopPropagation()}
                onClick={(event) => {
                  event.stopPropagation();
                  // 先弹确认框，确认之后才走 `onRemove`（摘除）。
                  removeTriggerRef.current = event.currentTarget;
                  setRemoveTarget(tag);
                }}
              >
                ×
              </button>
            ) : null}
          </span>
        );
      })}
      </span>
    );
  }
}
