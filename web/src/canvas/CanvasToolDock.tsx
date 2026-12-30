/** 画布底部工具栏（**按用户新口径改造成常驻横条**）。
 *
 * ## 一、口径（本次改造的唯一依据，原句）
 *
 * - 「节点等等相关操作都放到底部工具栏 和 figma 类似」；
 * - 「双击也可以添加节点 之前是我错了」（双击空白建节点**恢复**，
 *   与底栏**并存**——`CanvasPaneDoubleClick` 已恢复；之前"取消双击"作废）；
 * - 「底部工具栏没有选择工具啊 这是缺陷」＋「框选节点的按钮也要有吧」——模式组**三态**：
 *   选择（V）／框选（B）／小手（H），默认选择；
 * - 「去 shadcn 找组件，组件上有现有的底部工具栏按钮 文本 表格 图片 视频 音频
 *    3D导演台先占位（未开放）comfy ui工作流 这几个按钮」。
 *
 * ⇒ 先前"一颗浮钮 → 点开清单"的口径**作废**；本文件变成一条
 *   常驻底部居中横条，七颗创建钮按既定顺序排：文本／表格／图片／视频／音频／
 *   3D 导演台（disabled＋tooltip「未开放」）／ComfyUI 工作流；其后是**三态模式组**；
 *   尾端保留「标签筛选」（P-164，次级圆钮）与「画布工具」（管理标签／LUT 库／水印设置／重载画布）。
 *   ★ 工具条的落点是**常驻**底部居中（`bottom: 12`、`left: 50%`）——这次改回常驻横条。
 *
 * ## 二、七个按钮各自做什么（判据只在 `CanvasView`，本文件只负责“点在哪个屏”）
 *
 * 1. **文本／表格**：在**当前视口中心**直接建（`screenToFlowPosition` 换算，
 *    取整与撤销语义全走 `CanvasView` 现有回调，本文件不复制那一套）。
 * 2. **图片／视频／音频**：打开现有 `AddNodeMenu` 并**预选媒体类型**
 *    （给菜单加 `initialView`/`initialMediaKind` 显式 prop——不复制一套建卡逻辑）。
 *    Why 不直接建：媒体卡需要先挑一条已入 vault 的资产，那一屏归菜单。
 * 3. **ComfyUI 工作流**：打开 `AddNodeMenu` 的**工作流清单屏**（同一份清单，
 *    不另写一条列盘逻辑）。
 * 4. **3D 导演台**：占位。`disabled`，tooltip 文案「未开放」——**不得假装能点**。
 *
 * ## 二·五、模式组（三态）
 *
 * 模式组沿用 `canvas.toolbar.move-mode*` 这一族命名（Move V / Hand H 两档 menuitemradio）。本仓：
 * - **选择（V）**：点选/拖节点；空白拖拽不动作；
 * - **框选（B）**：拖空白出框选（React Flow `selectionOnDrag`＋`selectionMode=Partial`）；
 * - **小手（H）**：拖空白平移（`panOnDrag`）。
 * 三个按钮都在台面上（`aria-pressed` 可见），默认选择；Space+拖始终可临时平移。
 * 状态由 `CanvasView` 持有（键盘 V/B/H 与按钮写同一个 state）。
 *
 * ## 三、为什么菜单要朝上开（`side="top"`）
 *
 * 工具栏贴底：菜单若照旧向下开，媒体/工作流那两屏（高 300–400）必出屏。
 * 菜单自己的 `clampMenuPosition` 按 150px 估算夹取——那是“向下开”的标准。
 * ⇒ `AddNodeMenu` 新增 `side` prop，工具栏这一路传 `"top"`（朝上开），
 *   并把夹取高度按 0 算（见那个件的 `clamped` 一行）。
 * ★ 双击空白那一路仍传 `"bottom"`（保持原来的向下方向）——两条入口并存，方向各按各的锚点。
 *
 * ## 四、三样挂载副作用（**一个字都不许丢**，见件头旧注）
 *
 * `CanvasTagManager` 挂载时干的三件事，由本文件接管：
 * ① `setDefaultAssetIndexClient(assetIndexClient)`（胶囊上的叉要自己发请求）；
 * ② `loadAssetIndex(assetIndexClient)`（资产表）；
 * ③ `publishTagRegistry(await client.getTagRegistry())`（名册；拉不到静默，理由见 effect）。
 * 少了这三样，首屏节点上的标签胶囊是空的（真机核对踩过）。
 *
 * ## 五、埋点（全在 `canvasToolDockConstants.ts`）
 *
 * `canvas.toolbar-add-text/-table/-image/-video/-audio/-director-3d/-comfyui-workflow`
 * （七颗创建钮）；`canvas.toolbar-mode-select/-box/-hand`（三态模式组）；
 * `canvas.tool-dock-trigger`（尾部「画布工具」钮，**仍用旧名**，
 * E2E 与真机按它找）；`canvas.tool-dock-menu`（那份清单）；`canvas.tool-dock-tag-manager`
 * （管理标签）；`canvas.tool-dock-tag-filter`（标签筛选）；`canvas.reload-canvas`（重载画布）。
 *
 * ## 六、读失败态（`canvasReady={false}`）
 *
 * `CanvasView` 读失败那一支在 `<ReactFlowProvider>` **外面**（early return），
 * 创建钮要 `useReactFlow` ⇒ 本文件那一支只画**禁用态**（tooltip「画布未就绪」），
 * 尾部「画布工具」→「重载画布」照常可用（后端没起时它恰恰最有用）。
 */

import { useCallback, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import {
  AudioLines,
  Box,
  BoxSelect,
  FileText,
  Hand,
  Image,
  MousePointer2,
  Palette,
  RotateCw,
  Settings2,
  SlidersHorizontal,
  Table as TableIcon,
  Tag,
  Video,
  Wrench,
  Workflow,
  type LucideIcon,
} from "lucide-react";
import { useReactFlow, useStore } from "@xyflow/react";

import { Button } from "../components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "../components/ui/tooltip";
import { CANVAS_RELOAD_EVENT_NAME } from "../comfyui/comfyuiLibraryConstants";
import { MEDIA_KIND_LABELS, type MediaKind } from "../upload/mediaKinds";
import { TagManagerPanel } from "../tags/TagManagerPanel";
import { CanvasTagPalette } from "../tags/CanvasTagPalette";
import { CanvasTagsClient, type CanvasTagsClientLike } from "../tags/canvasTagsClient";
import {
  AssetIndexClient,
  loadAssetIndex,
  setDefaultAssetIndexClient,
  type AssetIndexClientLike,
} from "../tags/assetIndex";
import { publishTagRegistry } from "../tags/tagRegistryStore";
import { TAG_STRINGS } from "../tags/tagStrings";
import { LUT_ENTRY_LABEL, LutLibraryDialog } from "../luts/LutLibraryEntry";
import { WatermarkDialog } from "./WatermarkChip";
import { WATERMARK_CHIP_LABEL } from "./watermarkConstants";
import { resolveGatewayBaseUrl } from "./constants";
import { MENU_VIEWPORT_MARGIN_PX } from "./menuPosition";
import {
  CANVAS_RELOAD_CANVAS_ACTION_ID,
  CANVAS_RELOAD_CANVAS_LABEL,
  CANVAS_TOOLBAR_ACTION_ID,
  CANVAS_TOOLBAR_ADD_AUDIO_ACTION_ID,
  CANVAS_TOOLBAR_ADD_DIRECTOR_3D_ACTION_ID,
  CANVAS_TOOLBAR_ADD_DIRECTOR_3D_LABEL,
  CANVAS_TOOLBAR_ADD_DIRECTOR_3D_UNAVAILABLE,
  CANVAS_TOOLBAR_ADD_IMAGE_ACTION_ID,
  CANVAS_TOOLBAR_ADD_TABLE_ACTION_ID,
  CANVAS_TOOLBAR_ADD_TABLE_LABEL,
  CANVAS_TOOLBAR_ADD_TEXT_ACTION_ID,
  CANVAS_TOOLBAR_ADD_TEXT_LABEL,
  CANVAS_TOOLBAR_ADD_VIDEO_ACTION_ID,
  CANVAS_TOOLBAR_ADD_WORKFLOW_ACTION_ID,
  CANVAS_TOOLBAR_ADD_WORKFLOW_LABEL,
  CANVAS_TOOLBAR_CANVAS_NOT_READY,
  CANVAS_TOOLBAR_MODE_BOX_ACTION_ID,
  CANVAS_TOOLBAR_MODE_BOX_LABEL,
  CANVAS_TOOLBAR_MODE_GROUP_ACTION_ID,
  CANVAS_TOOLBAR_MODE_GROUP_LABEL,
  CANVAS_TOOLBAR_MODE_HAND_ACTION_ID,
  CANVAS_TOOLBAR_MODE_HAND_LABEL,
  CANVAS_TOOLBAR_MODE_SELECT_ACTION_ID,
  CANVAS_TOOLBAR_MODE_SELECT_LABEL,
  CANVAS_TOOL_DOCK_LABEL,
  CANVAS_TOOL_DOCK_LUT_LIBRARY_ACTION_ID,
  CANVAS_TOOL_DOCK_MENU_ACTION_ID,
  CANVAS_TOOL_DOCK_POSITION_CLASS,
  CANVAS_TOOL_DOCK_ROW_CLASS,
  CANVAS_TOOL_DOCK_SURFACE_CLASS,
  CANVAS_TOOL_DOCK_TAG_FILTER_ACTION_ID,
  CANVAS_TOOL_DOCK_TAG_FILTER_LABEL,
  CANVAS_TOOL_DOCK_TAG_MANAGER_ACTION_ID,
  CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID,
  CANVAS_TOOL_DOCK_WATERMARK_ACTION_ID,
  TAG_MANAGER_PANEL_ANCHOR_CLASS,
  type CanvasInteractionMode,
} from "./canvasToolDockConstants";

/** 建节点菜单的两种直达屏（工具栏只开这两类；「类型总览」屏留给菜单自己的旧入口）。 */
export type CanvasToolDockAddNodeMenuView = "media" | "workflows";

/** 工具栏「打开建节点菜单」时交给 `CanvasView` 的一整份请求。 */
export interface CanvasToolDockAddNodeMenuRequest {
  view: CanvasToolDockAddNodeMenuView;
  /** 媒体屏预选哪一支（view="media" 时必给）。 */
  mediaKind?: MediaKind;
  /** 菜单锚点（屏幕坐标，取触发钮左上角）——菜单据此朝上开。 */
  screen: { x: number; y: number };
  /** 节点落点（**当前视口中心**的画布坐标；媒体卡/生成卡建在这个点上）。 */
  flow: { x: number; y: number };
}

export interface CanvasToolDockProps {
  /** 网关基址；缺省 `resolveGatewayBaseUrl()`（同画布其余入口：说明书／LUT／水印
   *  那几件都是这么自解析的——`App.tsx` 是共享件，本文件不经它传参）。 */
  baseUrl?: string;
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  client?: CanvasTagsClientLike;
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  assetIndexClient?: AssetIndexClientLike;
  /** P-164：调色板要 `useReactFlow`。**缺省 false**（独立挂载/测试没有 provider）；
   *  画布正常态由 `CanvasView` 显式传 `true`，读失败态传 `false`（尾部「画布工具」仍要能点
   *  「重载画布」）。 */
  paletteEnabled?: boolean;
  /** 画布就绪（本文件在 `<ReactFlowProvider>` 内）。缺省 false＝读失败态/独立挂载：
   *  七颗创建钮一律禁用（tooltip「画布未就绪」），尾部工具清单照常可用。 */
  canvasReady?: boolean;
  /** 文本钮：在视口中心建一张文本卡（`CanvasView.handleCreateTextNode`，含取整与撤销语义）。 */
  onCreateTextNode?: (flowPosition: { x: number; y: number }) => Promise<void>;
  /** 表格钮：同文本（`CanvasView.handleCreateTableNode`）。 */
  onCreateTableNode?: (flowPosition: { x: number; y: number }) => Promise<void>;
  /** 媒体三支／ComfyUI 工作流：打开 `AddNodeMenu` 的对应屏（不复制建卡逻辑）。 */
  onOpenAddNodeMenu?: (request: CanvasToolDockAddNodeMenuRequest) => void;
  /** 画布操作模式（三态）：选择（V）／框选（B）／小手（H）。缺省 `select`。 */
  interactionMode?: CanvasInteractionMode;
  /** 模式切换（底栏按钮 → CanvasView 的 state；键盘 V/B/H 也写同一个 state）。 */
  onInteractionModeChange?: (mode: CanvasInteractionMode) => void;
}

/** 创建钮的一条规格（七颗按既定顺序排；**顺序就是契约**，测试按它钉）。 */
interface AddButtonSpec {
  actionId: string;
  label: string;
  Icon: LucideIcon;
  kind: "text" | "table" | "media" | "director3d" | "workflows";
  mediaKind?: MediaKind;
}

const ADD_BUTTON_SPECS: readonly AddButtonSpec[] = [
  {
    actionId: CANVAS_TOOLBAR_ADD_TEXT_ACTION_ID,
    label: CANVAS_TOOLBAR_ADD_TEXT_LABEL,
    Icon: FileText,
    kind: "text",
  },
  {
    actionId: CANVAS_TOOLBAR_ADD_TABLE_ACTION_ID,
    label: CANVAS_TOOLBAR_ADD_TABLE_LABEL,
    Icon: TableIcon,
    kind: "table",
  },
  {
    actionId: CANVAS_TOOLBAR_ADD_IMAGE_ACTION_ID,
    label: MEDIA_KIND_LABELS.image,
    Icon: Image,
    kind: "media",
    mediaKind: "image",
  },
  {
    actionId: CANVAS_TOOLBAR_ADD_VIDEO_ACTION_ID,
    label: MEDIA_KIND_LABELS.video,
    Icon: Video,
    kind: "media",
    mediaKind: "video",
  },
  {
    actionId: CANVAS_TOOLBAR_ADD_AUDIO_ACTION_ID,
    label: MEDIA_KIND_LABELS.audio,
    Icon: AudioLines,
    kind: "media",
    mediaKind: "audio",
  },
  {
    actionId: CANVAS_TOOLBAR_ADD_DIRECTOR_3D_ACTION_ID,
    label: CANVAS_TOOLBAR_ADD_DIRECTOR_3D_LABEL,
    Icon: Box,
    kind: "director3d",
  },
  {
    actionId: CANVAS_TOOLBAR_ADD_WORKFLOW_ACTION_ID,
    label: CANVAS_TOOLBAR_ADD_WORKFLOW_LABEL,
    Icon: Workflow,
    kind: "workflows",
  },
];

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** 触发钮的屏幕锚点。防御：jsdom/未布局时矩形全 0 ⇒ 退到菜单自己会夹取的那个边距。 */
function screenAnchorOf(element: HTMLElement): { x: number; y: number } {
  const rect = element.getBoundingClientRect();
  if (!(rect.width > 0) || !(rect.height > 0)) {
    return { x: MENU_VIEWPORT_MARGIN_PX, y: MENU_VIEWPORT_MARGIN_PX };
  }
  return { x: rect.left, y: rect.top };
}

interface ToolDockButtonProps {
  actionId: string;
  label: string;
  Icon: LucideIcon;
  disabled?: boolean;
  /** disabled 时 tooltip 的文案原因（如「未开放」「画布未就绪」）。 */
  disabledReason?: string;
  /** 两态/三态组的选中态（`aria-pressed`；只在组内按钮上传）。 */
  pressed?: boolean;
  /** 只画图标（模式组用）：无障碍名仍走 `aria-label`。 */
  iconOnly?: boolean;
  onClick?: (event: ReactMouseEvent<HTMLButtonElement>) => void;
}

/**
 * 工具栏上的一颗按钮（Tooltip ＋ shadcn Button）。
 *
 * ★ disabled 时**必须**包一层 span 当 TooltipTrigger：Button 的 disabled 带
 * `pointer-events-none`，直接挂在按钮上 hover/focus 都到不了 ⇒ 用户永远看不到
 * 「未开放」这句解释——那就成了"假 disabled"（需求点名不许）。
 */
function ToolDockButton({
  actionId,
  label,
  Icon,
  disabled = false,
  disabledReason,
  pressed,
  iconOnly = false,
  onClick,
}: ToolDockButtonProps): React.JSX.Element {
  const button = (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      disabled={disabled}
      data-action-ui-id={actionId}
      aria-label={label}
      aria-pressed={pressed}
      onClick={onClick}
      className={`h-8 gap-1.5 px-2 text-[12px] ${
        // 三态组的选中态：走项目既有"黑＝活跃态"语言（Button 的 active 同族）。
        pressed
          ? "bg-ink-block text-ink-block-foreground hover:bg-ink-block/90 hover:text-ink-block-foreground"
          : ""
      }`}
    >
      <Icon aria-hidden="true" />
      {iconOnly ? null : <span className="hidden xl:inline">{label}</span>}
    </Button>
  );
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        {disabled ? (
          <span
            tabIndex={0}
            role="group"
            aria-label={`${label}（${disabledReason ?? CANVAS_TOOLBAR_CANVAS_NOT_READY}）`}
            className="inline-flex cursor-not-allowed rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          >
            {button}
          </span>
        ) : (
          button
        )}
      </TooltipTrigger>
      <TooltipContent>{disabled ? (disabledReason ?? CANVAS_TOOLBAR_CANVAS_NOT_READY) : label}</TooltipContent>
    </Tooltip>
  );
}

interface CanvasToolDockAddButtonsProps {
  onCreateTextNode?: (flowPosition: { x: number; y: number }) => Promise<void>;
  onCreateTableNode?: (flowPosition: { x: number; y: number }) => Promise<void>;
  onOpenAddNodeMenu?: (request: CanvasToolDockAddNodeMenuRequest) => void;
  onNotice: (message: string | null) => void;
}

/**
 * 画布就绪态的七颗创建钮。
 *
 * Why 单列一个组件：它要 `useReactFlow`/`useStore`（必须在 provider 内），而
 * `CanvasToolDock` 在**读失败态**没有 provider——条件挂载这个子件，hooks 才合法。
 */
function CanvasToolDockAddButtons({
  onCreateTextNode,
  onCreateTableNode,
  onOpenAddNodeMenu,
  onNotice,
}: CanvasToolDockAddButtonsProps): React.JSX.Element {
  const { screenToFlowPosition } = useReactFlow();
  const domNode = useStore((state) => state.domNode);
  /** 建卡请求在途：文本/表格两颗先禁掉，防止连点建出两张。 */
  const [pending, setPending] = useState<"text" | "table" | null>(null);

  /** 当前视口中心的画布坐标。
   *
   * Why 取 `.react-flow`（`domNode`）而不是外层容器：外层可能带页头/留白，
   * 用户眼睛里的"画布中心"是那块 `.react-flow` 的中心。
   * jsdom/未布局（矩形 0×0）时退到窗口尺寸——独立挂载的测试与"首帧还没量到"
   * 都不会算出 NaN。 */
  const viewportCenterFlow = useCallback((): { x: number; y: number } | null => {
    const rect = domNode?.getBoundingClientRect();
    const measured = rect !== undefined && rect.width > 0 && rect.height > 0;
    const left = measured ? rect.left : 0;
    const top = measured ? rect.top : 0;
    const width = measured ? rect.width : window.innerWidth;
    const height = measured ? rect.height : window.innerHeight;
    const flow = screenToFlowPosition({ x: left + width / 2, y: top + height / 2 });
    if (!Number.isFinite(flow.x) || !Number.isFinite(flow.y)) return null;
    return flow;
  }, [domNode, screenToFlowPosition]);

  const runCreate = useCallback(
    (kind: "text" | "table", label: string, action: (flowPosition: { x: number; y: number }) => Promise<void>): void => {
      if (pending !== null) return;
      const flow = viewportCenterFlow();
      if (flow === null) {
        onNotice("画布还没准备好，稍后再试。");
        return;
      }
      onNotice(null);
      setPending(kind);
      void action(flow)
        .catch((error: unknown) => {
          // 不静默：建卡失败必须出声（菜单那条路有自己的 alert；工具栏这条路在本条上方浮一条）。
          onNotice(`建${label}节点失败：${messageOf(error)}`);
        })
        .finally(() => {
          setPending(null);
        });
    },
    [onNotice, pending, viewportCenterFlow],
  );

  const openMenu = useCallback(
    (
      view: CanvasToolDockAddNodeMenuView,
      mediaKind: MediaKind | undefined,
      event: ReactMouseEvent<HTMLButtonElement>,
    ): void => {
      const flow = viewportCenterFlow();
      if (flow === null) {
        onNotice("画布还没准备好，稍后再试。");
        return;
      }
      if (!onOpenAddNodeMenu) return;
      onNotice(null);
      onOpenAddNodeMenu({ view, mediaKind, screen: screenAnchorOf(event.currentTarget), flow });
    },
    [onNotice, onOpenAddNodeMenu, viewportCenterFlow],
  );

  return (
    <>
      {ADD_BUTTON_SPECS.map((spec) => {
        switch (spec.kind) {
          case "director3d":
            return (
              <ToolDockButton
                key={spec.actionId}
                actionId={spec.actionId}
                label={spec.label}
                Icon={spec.Icon}
                disabled
                disabledReason={CANVAS_TOOLBAR_ADD_DIRECTOR_3D_UNAVAILABLE}
              />
            );
          case "text":
            return (
              <ToolDockButton
                key={spec.actionId}
                actionId={spec.actionId}
                label={spec.label}
                Icon={spec.Icon}
                disabled={pending !== null || !onCreateTextNode}
                disabledReason={CANVAS_TOOLBAR_CANVAS_NOT_READY}
                onClick={() => {
                  if (!onCreateTextNode) return;
                  runCreate("text", spec.label, onCreateTextNode);
                }}
              />
            );
          case "table":
            return (
              <ToolDockButton
                key={spec.actionId}
                actionId={spec.actionId}
                label={spec.label}
                Icon={spec.Icon}
                disabled={pending !== null || !onCreateTableNode}
                disabledReason={CANVAS_TOOLBAR_CANVAS_NOT_READY}
                onClick={() => {
                  if (!onCreateTableNode) return;
                  runCreate("table", spec.label, onCreateTableNode);
                }}
              />
            );
          case "media":
            return (
              <ToolDockButton
                key={spec.actionId}
                actionId={spec.actionId}
                label={spec.label}
                Icon={spec.Icon}
                disabled={!onOpenAddNodeMenu}
                disabledReason={CANVAS_TOOLBAR_CANVAS_NOT_READY}
                onClick={(event) => openMenu("media", spec.mediaKind, event)}
              />
            );
          case "workflows":
            return (
              <ToolDockButton
                key={spec.actionId}
                actionId={spec.actionId}
                label={spec.label}
                Icon={spec.Icon}
                disabled={!onOpenAddNodeMenu}
                disabledReason={CANVAS_TOOLBAR_CANVAS_NOT_READY}
                onClick={(event) => openMenu("workflows", undefined, event)}
              />
            );
        }
      })}
    </>
  );
}

/** 画布没就绪：同样七颗钮，全部禁用（3D 仍说「未开放」，其余说「画布未就绪」）。 */
function CanvasToolDockAddButtonsDisabled(): React.JSX.Element {
  return (
    <>
      {ADD_BUTTON_SPECS.map((spec) => (
        <ToolDockButton
          key={spec.actionId}
          actionId={spec.actionId}
          label={spec.label}
          Icon={spec.Icon}
          disabled
          disabledReason={
            spec.kind === "director3d"
              ? CANVAS_TOOLBAR_ADD_DIRECTOR_3D_UNAVAILABLE
              : CANVAS_TOOLBAR_CANVAS_NOT_READY
          }
        />
      ))}
    </>
  );
}

export function CanvasToolDock({
  baseUrl,
  client: injectedClient,
  assetIndexClient: injectedAssetIndex,
  paletteEnabled = false,
  canvasReady = false,
  onCreateTextNode,
  onCreateTableNode,
  onOpenAddNodeMenu,
  interactionMode = "select",
  onInteractionModeChange,
}: CanvasToolDockProps = {}) {
  const [tagClient] = useState<CanvasTagsClientLike>(
    () => injectedClient ?? new CanvasTagsClient({ baseUrl: baseUrl ?? resolveGatewayBaseUrl() }),
  );
  const [assetIndexClient] = useState<AssetIndexClientLike>(
    () =>
      injectedAssetIndex ?? new AssetIndexClient({ baseUrl: baseUrl ?? resolveGatewayBaseUrl() }),
  );
  const [menuOpen, setMenuOpen] = useState(false);
  const [tagManagerOpen, setTagManagerOpen] = useState(false);
  /** LUT 库对话框（入口移进「画布工具」清单）。
   *  ★ 状态必须放在**这里**（Dock 的稳定层），不能跟着菜单项走：Radix 菜单项点完
   *  整份清单卸载，浮面若长在菜单项里会被一起带走。 */
  const [lutLibraryOpen, setLutLibraryOpen] = useState(false);
  /** 水印设置对话框（入口从画布右下角移进「画布工具」清单）。
   *  同 LUT 那条：状态放 Dock 的稳定层，菜单收起带不走浮面。 */
  const [watermarkOpen, setWatermarkOpen] = useState(false);
  /** 对话框关闭后的焦点归还锚＝「画布工具」触发钮（菜单项已随菜单卸载，还不了它）。 */
  const toolDockTriggerRef = useRef<HTMLButtonElement | null>(null);
  /** 画布调色板（P-164）：与「管理标签」面板互斥——开一个就把另一个收起。 */
  const [paletteOpen, setPaletteOpen] = useState(false);
  /** 建卡失败的出声口（工具栏这条路没有菜单的 alert，浮在条上方）。 */
  const [notice, setNotice] = useState<string | null>(null);

  // ── 三样挂载副作用：逐条接管原 `CanvasTagManager` 的（见件头四；该件已删除——旧坐标 `tags/TagManagerPanel.tsx:972-993` 随之失效、不再引）。
  //    节点上的标签胶囊**不开面板也要看得见**，少了这三样，首屏节点上的标签是空的
  //    （那边真浏览器核对时踩过一次）。 ──────────
  useEffect(() => {
    setDefaultAssetIndexClient(assetIndexClient);
  }, [assetIndexClient]);

  useEffect(() => {
    void loadAssetIndex(assetIndexClient);
  }, [assetIndexClient]);

  useEffect(() => {
    void (async () => {
      try {
        publishTagRegistry(await tagClient.getTagRegistry());
      } catch {
        // 名册拉不到 → 节点胶囊按"没有名册"处理（不画关键字标签）。
        // **不在这里报错**：面板自己那条路有完整的失败态，这里是首屏的锦上添花
        //（同一条口径，别顺手加日志——它每挂载一次都会走一遍）。
      }
    })();
  }, [tagClient]);

  /** 「重载画布」＝派那条**现成的**画布重建事件（`App.tsx` 里挂
   *  `addEventListener(CANVAS_RELOAD_EVENT_NAME, …)` 的 `useEffect` 收听 ⇒ `setReloadKey`
   *  ⇒ `<CanvasView key={reloadKey}>` 整棵重建）。
   *  Why 走事件而不是回调：本文件挂在 `CanvasView` 里，而重建的那把 key 在 `App` 手里；
   *  派发方两处同走此名：`ComfyUiLibraryPanel.tsx` 的 `handleOpen`、
   *  `ProjectsPage.tsx` 的「使用工作流」那一跳——★ 引用一律用符号名，不用行号（行号会漂）。 */
  const reloadCanvas = useCallback((): void => {
    window.dispatchEvent(new CustomEvent(CANVAS_RELOAD_EVENT_NAME));
  }, []);

  return (
    // ★ 不要在这里再写 `relative`：它与落点里的 `absolute` 是同一类目（position），
    //   两份同时存在时由生成 CSS 的先后决定胜者——真机核对时 `relative` 赢 ⇒ 底栏掉回
    //   文档流、被挤到视口外（jsdom 看不出来）。`absolute` 本身已经是下面所有
    //   `bottom-full` 浮层的包含块。
    <div
      data-action-ui-id={CANVAS_TOOLBAR_ACTION_ID}
      role="toolbar"
      aria-label={CANVAS_TOOL_DOCK_LABEL}
      aria-orientation="horizontal"
      data-canvas-ready={canvasReady ? "true" : "false"}
      className={`${CANVAS_TOOL_DOCK_POSITION_CLASS} ${CANVAS_TOOL_DOCK_SURFACE_CLASS}`}
    >
      {/* 内层那一行：**只有它滚动**（窄屏时）。浮层（工具清单/标签面板/调色板/失败条）
          都挂在这一行**外面**——滚动容器会把 `bottom-full` 的绝对定位后代裁掉。
          里层不重新缩进，让 diff 只剩"多包一层"这个结构改动。 */}
      <div className={CANVAS_TOOL_DOCK_ROW_CLASS}>
      {/* 七颗创建钮（顺序＝既定顺序，测试钉死）。读失败态由 `canvasReady` 切禁用支。 */}
      {canvasReady ? (
        <CanvasToolDockAddButtons
          onCreateTextNode={onCreateTextNode}
          onCreateTableNode={onCreateTableNode}
          onOpenAddNodeMenu={onOpenAddNodeMenu}
          onNotice={setNotice}
        />
      ) : (
        <CanvasToolDockAddButtonsDisabled />
      )}
      {/* 模式组（缺陷「底部工具栏没有选择工具」「框选节点的按钮也要有」）：
          三态＝选择（V）／框选（B）／小手（H），默认选择。命名沿用 `canvas.toolbar.move-mode*`；本仓用
          **三个都在台面的 aria-pressed 按钮**，少一跳、状态可见。 */}
      <div role="separator" aria-orientation="vertical" className="mx-1 h-6 w-px bg-border" />
      <div
        role="group"
        aria-label={CANVAS_TOOLBAR_MODE_GROUP_LABEL}
        data-action-ui-id={CANVAS_TOOLBAR_MODE_GROUP_ACTION_ID}
        className="flex items-center gap-0.5"
      >
        <ToolDockButton
          actionId={CANVAS_TOOLBAR_MODE_SELECT_ACTION_ID}
          label={CANVAS_TOOLBAR_MODE_SELECT_LABEL}
          Icon={MousePointer2}
          iconOnly
          pressed={interactionMode === "select"}
          disabled={!canvasReady || onInteractionModeChange === undefined}
          disabledReason={CANVAS_TOOLBAR_CANVAS_NOT_READY}
          onClick={() => onInteractionModeChange?.("select")}
        />
        <ToolDockButton
          actionId={CANVAS_TOOLBAR_MODE_BOX_ACTION_ID}
          label={CANVAS_TOOLBAR_MODE_BOX_LABEL}
          Icon={BoxSelect}
          iconOnly
          pressed={interactionMode === "box"}
          disabled={!canvasReady || onInteractionModeChange === undefined}
          disabledReason={CANVAS_TOOLBAR_CANVAS_NOT_READY}
          onClick={() => onInteractionModeChange?.("box")}
        />
        <ToolDockButton
          actionId={CANVAS_TOOLBAR_MODE_HAND_ACTION_ID}
          label={CANVAS_TOOLBAR_MODE_HAND_LABEL}
          Icon={Hand}
          iconOnly
          pressed={interactionMode === "hand"}
          disabled={!canvasReady || onInteractionModeChange === undefined}
          disabledReason={CANVAS_TOOLBAR_CANVAS_NOT_READY}
          onClick={() => onInteractionModeChange?.("hand")}
        />
      </div>
      <div role="separator" aria-orientation="vertical" className="mx-1 h-6 w-px bg-border" />
      {/* 标签筛选钮（P-164）：工具条里的调色板入口。次级圆钮，不占创建钮的位序。 */}
      {paletteEnabled ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="size-8"
              aria-label={CANVAS_TOOL_DOCK_TAG_FILTER_LABEL}
              aria-expanded={paletteOpen}
              data-action-ui-id={CANVAS_TOOL_DOCK_TAG_FILTER_ACTION_ID}
              onClick={() => {
                setPaletteOpen((open) => !open);
                setTagManagerOpen(false);
              }}
            >
              <Palette aria-hidden="true" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{CANVAS_TOOL_DOCK_TAG_FILTER_LABEL}</TooltipContent>
        </Tooltip>
      ) : null}
      {/* 「画布工具」＝管理标签／LUT 库／水印设置／重载画布。★ 埋点名仍用旧名（E2E 按它找），
          无障碍名也保持"画布工具"——帮助文案与实体库落卡提示都按这个名字。 */}
      <DropdownMenu
        open={menuOpen}
        onOpenChange={(next) => {
          setMenuOpen(next);
          // 清单与调色板是同一块地盘的两种打开方式，别叠着。
          if (next) setPaletteOpen(false);
        }}
      >
        <Tooltip>
          <TooltipTrigger asChild>
            <DropdownMenuTrigger asChild>
              <Button
                ref={toolDockTriggerRef}
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 gap-1.5 px-2 text-[12px]"
                aria-label={CANVAS_TOOL_DOCK_LABEL}
                data-action-ui-id={CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID}
              >
                <Wrench aria-hidden="true" />
                <span className="hidden xl:inline">{CANVAS_TOOL_DOCK_LABEL}</span>
              </Button>
            </DropdownMenuTrigger>
          </TooltipTrigger>
          <TooltipContent>{CANVAS_TOOL_DOCK_LABEL}</TooltipContent>
        </Tooltip>
        {/* `side="top"`＝向上弹（落点在画布底部，向下没有位置——antd 那边
            `placement` 同义）。条目一律 asChild 落在 ui/button 上（本仓惯例）。 */}
        <DropdownMenuContent
          side="top"
          align="center"
          data-action-ui-id={CANVAS_TOOL_DOCK_MENU_ACTION_ID}
        >
          <DropdownMenuItem asChild>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start"
              data-action-ui-id={CANVAS_TOOL_DOCK_TAG_MANAGER_ACTION_ID}
              // ★ 这条是**开关**（开着时再点 = 收起），与它替下来的那颗触发钮同形：
              // 原 `CanvasTagManager` 的 `onClick={() => setOpen((value) => !value)}`
              //（旧坐标 `tags/TagManagerPanel.tsx:1009`；该件已删除、行号失效）。
              // **Why 必须有这一手**：面板的**错误态**（名册拉不到时）**不画关闭钮**
              //——旧触发钮靠"再点一次"收得掉，本文件若只做"打开"，错误态下面板就关不掉了
              //（真机走查：后端没起时正是这一态）。
              onClick={() => {
                setTagManagerOpen((open) => !open);
                setPaletteOpen(false);
              }}
            >
              <Tag aria-hidden="true" />
              {/* 文案取那条 label 的唯一一份（`canvasTags.manage`＝"管理标签"）。 */}
              {TAG_STRINGS.manage}
            </Button>
          </DropdownMenuItem>
          {/* LUT 库：入口从画布左上常驻排搬进这份清单。
              本项只发"打开"动作；对话框挂在下面 Dock 的稳定层（菜单收起带不走它）。 */}
          <DropdownMenuItem asChild>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start"
              aria-label={LUT_ENTRY_LABEL}
              data-action-ui-id={CANVAS_TOOL_DOCK_LUT_LIBRARY_ACTION_ID}
              onClick={() => {
                setLutLibraryOpen(true);
                // 三块浮面同一块地盘：开 LUT 库就收掉其余两件，别叠着。
                setTagManagerOpen(false);
                setPaletteOpen(false);
                setWatermarkOpen(false);
              }}
            >
              <SlidersHorizontal aria-hidden="true" />
              {LUT_ENTRY_LABEL}
            </Button>
          </DropdownMenuItem>
          {/* 水印设置：入口从画布右下角搬进这份清单。
              同 LUT 那条：本项只发"打开"动作；浮面挂在下面 Dock 的稳定层。 */}
          <DropdownMenuItem asChild>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start"
              aria-label={WATERMARK_CHIP_LABEL}
              data-action-ui-id={CANVAS_TOOL_DOCK_WATERMARK_ACTION_ID}
              onClick={() => {
                setWatermarkOpen(true);
                setLutLibraryOpen(false);
                setTagManagerOpen(false);
                setPaletteOpen(false);
              }}
            >
              <Settings2 aria-hidden="true" />
              {WATERMARK_CHIP_LABEL}
            </Button>
          </DropdownMenuItem>
          <DropdownMenuItem asChild>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start"
              data-action-ui-id={CANVAS_RELOAD_CANVAS_ACTION_ID}
              onClick={reloadCanvas}
            >
              <RotateCw aria-hidden="true" />
              {CANVAS_RELOAD_CANVAS_LABEL}
            </Button>
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      </div>
      {/* LUT 库浮面：挂在**内层滚动行之外**（与标签面板同一条理由——滚动容器会裁浮层），
          且不随工具清单卸载。portal 到 body，这里只借稳定层放状态。 */}
      <LutLibraryDialog
        open={lutLibraryOpen}
        onClose={() => setLutLibraryOpen(false)}
        returnFocus={() => toolDockTriggerRef.current}
      />
      {/* 水印设置浮面：同 LUT 那条——挂在滚动行之外、不随工具清单卸载。 */}
      <WatermarkDialog
        open={watermarkOpen}
        onClose={() => setWatermarkOpen(false)}
        returnFocus={() => toolDockTriggerRef.current}
      />
      {/* 建卡失败的出声口：浮在条上方（不占位、不推动横条）。 */}
      {notice !== null && (
        <div
          role="alert"
          className="absolute bottom-[calc(100%+8px)] left-1/2 w-[360px] max-w-[calc(100vw-24px)] -translate-x-1/2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-1.5 text-[12px] leading-[1.5] break-words text-destructive"
        >
          {notice}
        </div>
      )}
      {/* 面板的锚点（零尺寸，就在横条正上方）：面板**自己**按 `placement="above"` 朝上摆
          （早期从外面打的任意变体覆盖已撤；锚点只剩
          "定位包含块"一职，Why 与那 6px 的出处见常量文件）。关着时整段不挂载——一条口都不发。 */}
      {tagManagerOpen ? (
        <div className={TAG_MANAGER_PANEL_ANCHOR_CLASS}>
          <TagManagerPanel
            client={tagClient}
            assetIndexClient={assetIndexClient}
            placement="above"
            onClose={() => setTagManagerOpen(false)}
          />
        </div>
      ) : null}
      {/* 调色板：**常挂**（开着时才画）——筛选状态跟着组件走，关掉再开不会丢
          "当前筛的是哪条标签"。它要用 `useReactFlow`（必须在 provider 内）；
          错误态/独立挂载由 `paletteEnabled={false}` 整格不挂。 */}
      {paletteEnabled ? (
        <CanvasTagPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      ) : null}
    </div>
  );
}
