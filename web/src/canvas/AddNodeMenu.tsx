/** 建节点菜单 —— 只建本仓库网关能背的那一类节点。
 *
 * 行为面：
 * - 根节点 `data-action-ui-id="canvas.add-node-menu"`，头部 `添加节点`，条目 `文本` /
 *   `剧本、广告词、品牌文案`，埋点 id `canvas.menu-add-text`；
 * - 点条目 → `onAddNode("text")` 那一支 → 成功关菜单；
 * - Escape / 点击菜单外关菜单（由 Radix 的 DismissableLayer 承担）；
 * - 菜单位置夹回视口（`useClampedMenuPosition` 的最小版，`menuPosition.ts`）。
 *
 * 本仓的两条创建口径：
 * 1. 走 HTTP 建路由：**等创建成功才关**、失败在菜单里显示错误（否则错误无处可看，
 *    违反不静默）。本地空节点不建——卡上的 `model_id`/资产必须是盘上真有的东西。
 * 2. 菜单条目＝文本/表格/图片/视频/音频 ＋ 生成任务。表格条目随 `TableNode` 落地
 *    （见下方 A7 注释）；图片/视频/音频需要已入 vault 的资产（空工作区没有）；
 *    菜单渲染面没有插件条目。
 *
 * ── 生成任务那一支 ────────────────────────
 *
 * 「生成任务」**列盘上真有哪几条工作流**（`GET /api/canvas/workflows`）——
 * 因为卡上的 `model_id` 就是工作流库里的 id（`src/engines/comfyui_engine.py` 的
 * `ComfyUIGenerateEngine.generate_image`），挑一条盘上不存在的等于造一张跑不动的卡。
 *
 * 两条硬边界（各由用例钉住）：
 * **不做参数表单、不做预览/缩略图、不做搜索/分组** —— 每行只有 显示名 + 工作流 id
 * （+ 它声明的类型），清单直接渲染（顺序由后端定），一个输入框都没有。
 *
 * ★ P-474：清单来自统一注册表合并视图，但**用户菜单只列本地且启用**
 * （`track !== "cloud" && enabled !== false`）。云行选型已放行、执行器未接——摆出来
 * 就是让用户建一张跑到执行才失败的卡；禁用行同理。注册表/GET/MCP 仍保留统一视图。
 * 执行器接入后删这条过滤与注释，补云轨真机用例。
 *
 * ★ 没声明 `media_type`（或声明的不是本仓四种）的那一条：**不可点**，并写明为什么。
 * 替服务端猜一个类型就是拿一张猜的卡去换一次生成（判据在
 * `generationTaskApi.generationTaskNodeTypeForMediaType`，**本文件不另写一份**）。
 *
 * ── 图片 / 视频 / 音频 三支────────────────────────────────
 *
 * 三条条目列**工作区里已入 vault 的该类型资产**（`GET /api/assets`）→ 挑一个 →
 * `POST /api/canvas/media-node` 落卡，与「生成任务」那一支同一个节奏
 * （挑一条 → 建卡 → 等成功才关菜单）。空的本地媒体节点不建：
 * 卡上必须有真资产，才不是一张跑不动的卡。
 *
 * ★ 上传那一格：这一屏同时是**空工作区的起步口**——工作区里一张图都没有时，
 * 「选择文件」直接把本地文件传进工作区（`POST /api/upload`），传完即以同一个
 * `assetPath` 建卡。
 *
 * ★ P-162：v1 媒体屏**只留「选择文件」**；H2/H3 两块导入入口
 * （从磁盘路径导入 / 从链接导入）及其 `handleImport` 已撤下。**底层链不动**：
 * `mediaImport.runMediaImport`、网关导入路由、后端 `files_import.import_urls`、
 * MCP `import-url` 全部保留；`onImport` prop 留在契约上供宿主/测试继续传。
 *
 * ★ P-359（根 P-271）：「只留选择文件」把**空节点那一路**一并压掉了——
 * 「我现在不选文件建立不了节点 懂了吗」，2→1 的结果卡建不出来（e1 判 P0）。
 * 现在媒体屏有**两条路**（P-271 判据）：`新建空白卡`（`onCreateBlankMediaNode`，
 * 可选 prop；宿主走画布文档的本地写口建卡）＋ `选择文件`。
 * 空白媒体卡是**有意保留的入口**：有些流程先要一张空卡占位。
 *
 * ★ P-161：系统文件框打开时 Radix 会先关菜单（焦点外移），隐藏 input
 * 若随菜单卸载，选完文件的 `change` 到不了 React 根。现在「选择文件」走
 * `stableFilePicker` 的菜单外单例 input（见该模块头）；菜单的开合行为不变。
 *
 * 不做的两样：
 * - 连线方向决定哪几支可点：本菜单没有连线来源这个上下文（既有两支也没有），
 *   不发明一个；
 * - 视频条目不带模型角标：本仓建的是**媒体卡**不是生成卡，角标会指错东西，不做。
 *
 * ── shadcn 质感───────────────────────────────────────────────
 *
 * 手搓浮层换成 ui/dropdown-menu（Radix 骨架）：焦点环游（↑↓/Home/End/typeahead）、
 * Escape / 点外关闭、开合动画归 Radix；皮对浮层契约（--popover 底 + 发丝边 +
 * 12px 浮层档圆角 + --shadow-pop）。**hooks / 两屏 state / 夹取 / 全部事件处理器
 * 一行未动**；三个入口埋点未改；`.add-node-menu-list` 测试锚未改。
 *
 * Radix 机制与本组件的接法（记录）：
 * 1. **锚点**：Radix 的 dropdown 锚点必须是真实元素（Trigger），没有"受控开在
 *    某坐标"的公开口。挂一个 0×0 的隐藏 Trigger 定位在夹取后的点位上——它只是
 *    定位桥（pointer-events-none + aria-hidden），可交互面只有浮层里的条目。
 * 2. **开关**：本组件只在"该开"时挂载（CanvasView 的 `addNodeMenu &&` 包着），
 *    所以 Root 用受控 `open`（恒真）。Radix 的关闭意愿（Escape / 点外）汇到
 *    `onOpenChange(false)` → `onClose()` → 父级卸载。
 * 3. **选中不自动关**：Radix 条目点完默认顺手关菜单；本仓"等创建成功才关"
 *    （模块头第 1 条），所以每个条目 onSelect 里 `preventDefault`——关的时机
 *    留在 `runCreate` 成功那一步，失败时菜单留在原地报错。
 * 4. **条目形制**：`DropdownMenuItem asChild` 落在 ui/button 上（行为属性由
 *    Radix 给、UA reset 与 token 皮由 Button 给）；`disabled` 两边都传——
 *    Radix 侧管键盘跳过与选中拦截，Button 侧把 `disabled` 属性真的落到
 *    `<button>` 上（AddNodeMenu.test 用 `.closest("button")` + toBeDisabled
 *    钉"不可点"那一行）。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { AudioLines, FileText, Image, Table as TableIcon, Video, Wand2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { MediaAssetPicker } from "../upload/MediaAssetPicker";
import { openStableFilePicker } from "../upload/stableFilePicker";
import {
  MediaImportCardCreatedError,
  type MediaImportMode,
} from "../upload/mediaImport";
// 建卡链的刷新缝（★ P-124）：GET-only、有未保存本地改动时不套服务端版。
// 与 `useCanvasRefresh`（群组轮询用的"先落盘再拉"那条）是两条缝，见 `canvasRefresh.ts`。
import { useCanvasCreateRefresh } from "./canvasRefresh";
import {
  MEDIA_KIND_LABELS,
  type MediaAssetOption,
  type MediaKind,
} from "../upload/mediaKinds";
import { MEDIA_PICKER_UPLOAD_FAILED } from "../upload/uploadConstants";
import {
  generationTaskNodeTypeForMediaType,
  type ListWorkflowsFn,
  type WorkflowOption,
} from "./generationTaskApi";
import { clampMenuPosition } from "./menuPosition";

/** 菜单估算宽高（`MENU_WIDTH_PX` = 240、`MENU_ESTIMATED_HEIGHT_PX` ≈ 头部+条目）。 */
const MENU_WIDTH_PX = 240;
const MENU_ESTIMATED_HEIGHT_PX = 150;

const MENU_UI_ID = "canvas.add-node-menu";
const MENU_ADD_TEXT_UI_ID = "canvas.menu-add-text";
/** 表格条目（`canvas.menu-add-table`）。 */
const MENU_ADD_TABLE_UI_ID = "canvas.menu-add-table";
const MENU_ADD_GENERATION_TASK_UI_ID = "canvas.menu-add-generation-task";
// 三支的埋点 id。
const MENU_ADD_MEDIA_UI_IDS: Readonly<Record<MediaKind, string>> = {
  image: "canvas.menu-add-image",
  video: "canvas.menu-add-video",
  audio: "canvas.menu-add-audio",
};

/** 三支的说明文案（中文资源）。 */
const MENU_ADD_MEDIA_DESCRIPTIONS: Readonly<Record<MediaKind, string>> = {
  image: "海报、分镜、角色设计",
  video: "创意广告、动画、电影",
  audio: "音效、配音、音乐",
};

/** 三支的图标（本仓的图标语言是 lucide，三支同族取三枚）。 */
const MENU_ADD_MEDIA_ICONS: Readonly<Record<MediaKind, typeof Image>> = {
  image: Image,
  video: Video,
  audio: AudioLines,
};

const MEDIA_KIND_ORDER: readonly MediaKind[] = ["image", "video", "audio"];

/** 菜单的两屏：种类 / 工作流清单 / 某一支媒体的资产清单。 */
export type MenuView = "types" | "workflows" | "media";

export interface AddNodeMenuProps {
  /** 菜单锚点（屏幕坐标）。 */
  position: { x: number; y: number };
  /**
   * ★ （底部工具栏改造）：菜单一开就落在哪一屏。
   * - `"media"`：直接列资产（`initialMediaKind` 定哪一支）；
   * - `"workflows"`：直接列盘上的工作流；
   * - 缺省 / `"types"`：旧的类型总览屏（菜单自己点进去的那套，行为不变）。
   *
   * 工具栏的 图片/视频/音频/ComfyUI 工作流 四颗钮就是靠这个 prop **直达**对应屏——
   * 不复制第二套建卡/列盘逻辑（菜单只负责显示条目）。
   */
  initialView?: MenuView;
  /** `initialView="media"` 时预选哪一支；缺省 `image`（与菜单旧行为一致）。 */
  initialMediaKind?: MediaKind;
  /**
   * 菜单朝哪边开。**缺省 "bottom"**（旧行为/独立测试不变）；底部工具栏那一路必须传
   * `"top"`——它贴底，向下开时媒体/工作流那两屏（高 300–400px）必出屏。
   * Why 用 prop 而不是猜：Radix 的 `avoidCollisions={false}` 是本文件刻意关的
   * （菜单位置由 `clampMenuPosition` 掌握），所以方向必须由宿主明说。
   */
  side?: "top" | "bottom";
  /** 节点落点的画布坐标（`flowPosition`）。由底部工具栏按
   *  **当前视口中心**算好送进来（媒体卡/生成卡建在这里）；双击空白入口送的是
   *  双击点换算出的画布坐标（两个入口并存，定稿）。 */
  flowPosition: { x: number; y: number };
  onClose: () => void;
  /** 点 文本 后建节点：成功 resolve（菜单关）、失败 reject（菜单留、显示错误）。 */
  onCreateTextNode: (flowPosition: { x: number; y: number }) => Promise<void>;
  /**
   * 点 **表格** 后建卡（夜班 A7）。**可选**：缺省＝不渲染这一条（既有宿主不受影响）。
   *
   * 建卡走 `POST /api/canvas/table-node`——**终态**：盘上落一张空 `.htable`
   * ＋ 画布上一张表格卡。（本地加节点的口要动 `useCanvasDocument`，不在本次范围。）
   */
  onCreateTableNode?: (flowPosition: { x: number; y: number }) => Promise<void>;
  /** 列盘上有哪几条工作流（App 绑定网关基址；测试注入假实现）。 */
  listWorkflows: ListWorkflowsFn;
  /** 挑中一条工作流 → 建卡：成功 resolve（菜单关）、失败 reject（菜单留、清单还在）。 */
  onCreateGenerationTask: (
    workflow: WorkflowOption,
    flowPosition: { x: number; y: number },
  ) => Promise<void>;
  /** 列工作区里某一支的已入 vault 资产（图片/视频/音频三支共用这一条）。 */
  listAssets: (kind: MediaKind) => Promise<MediaAssetOption[]>;
  /** 挑中一个资产 → 建媒体卡：成功 resolve（菜单关）、失败 reject（菜单留、清单还在）。 */
  onPickAsset: (
    asset: MediaAssetOption,
    flowPosition: { x: number; y: number },
  ) => Promise<void>;
  /** 选好一个本地文件 → 传进工作区并建卡（空工作区的起步口）。 */
  onUploadFile: (file: File, flowPosition: { x: number; y: number }) => Promise<void>;
  /**
   * ★ P-359（根 P-271）：**空节点那一路**——不选文件，直接建一张空白
   * 媒体卡（三支一致）。成功 resolve（菜单关）、失败 reject（菜单留、显示错误）。
   *
   * **可选**：缺省＝媒体屏不画「新建空白卡」（旧宿主/既有单测一格不动）。
   * 宿主建卡走的是画布文档的**本地写口**（`applyLocalNodes`，与建组同一条"改本地 →
   * 常规落盘"）——见 `CanvasView.handleCreateBlankMediaNode` 的长 Why。
   */
  onCreateBlankMediaNode?: (
    kind: MediaKind,
    flowPosition: { x: number; y: number },
  ) => Promise<void>;
  /**
   * H2/H3：贴路径 / 贴链接导入（夜班 A3）。
   *
   * ★ P-162：v1 菜单只留「选择文件」，本组件不再渲染那两块入口、
   * 也不再消费本 prop（原 `handleImport` 一并撤下）。**底层链保留**：`mediaImport.runMediaImport`、
   * 网关导入路由、后端 `files_import.import_urls` 与 MCP `import-url` 均未动。
   * prop 留在契约上（可选），宿主/测试继续传不影响任何行为。
   */
  onImport?: (
    mode: MediaImportMode,
    text: string,
    flowPosition: { x: number; y: number },
  ) => Promise<void>;
}

/** 菜单此刻在干什么。**一个联合而不是几个布尔**：不会出现"又忙又错"这种状态。
 *  `needsReload`（★ P-124）：失败是"卡已建好、只是画布没套上"那一类 ⇒ 给「重新加载」出口。
 *  `reloadDiscardsLocalChanges`（★ P-124/M3）：这一档**真的压着未保存改动**且没有 GET
 *  （凭证没换 ⇒ 保存必败）⇒ 重载前要二次确认，不许一键无声丢改动。 */
type MenuPhase =
  | { kind: "idle" }
  | { kind: "listing" }
  | { kind: "listing-ready" }
  | { kind: "creating" }
  | {
      kind: "failed";
      message: string;
      needsReload?: boolean;
      reloadDiscardsLocalChanges?: boolean;
    };

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function AddNodeMenu({
  position,
  flowPosition,
  initialView,
  initialMediaKind,
  side = "bottom",
  onClose,
  onCreateTextNode,
  onCreateTableNode,
  listWorkflows,
  onCreateGenerationTask,
  listAssets,
  onPickAsset,
  onUploadFile,
  onCreateBlankMediaNode,
}: AddNodeMenuProps): React.JSX.Element {
  const [view, setView] = useState<MenuView>(initialView ?? "types");
  const [phase, setPhase] = useState<MenuPhase>(
    initialView === undefined || initialView === "types" ? { kind: "idle" } : { kind: "listing" },
  );
  /** 列回来的清单；`null` = **还没列过**（与"列回来是空的"必须分得开）。 */
  const [workflows, setWorkflows] = useState<WorkflowOption[] | null>(null);
  /** 媒体那一屏在看哪一支（进那一屏时定下，此后不变）。 */
  const [mediaKind, setMediaKind] = useState<MediaKind>(initialMediaKind ?? "image");
  /** 建卡后的画布刷新缝（「重新加载」出口用它）；没装 provider 时为 null。 */
  const createRefresh = useCanvasCreateRefresh();
  /** 媒体清单；`null` = 还没列过（与上面同一条规矩）。 */
  const [assets, setAssets] = useState<MediaAssetOption[] | null>(null);
  /** 清单请求的序号：晚回来的旧应答不许盖住新的一次（关菜单/重试都会作废前面的）。 */
  const listTokenRef = useRef(0);
  /** ★ P-124/M3：重载已按过一次、等用户确认（这一步会丢未保存改动）。 */
  const [reloadArmed, setReloadArmed] = useState(false);

  const busy = phase.kind === "listing" || phase.kind === "creating";
  /**
   * P-474：用户菜单只列**本地且启用**的工作流。
   *
   * 统一注册表/`GET /api/canvas/workflows`/MCP 选型仍保留云行与禁用行；但执行器
   * 还没接云轨——把云行摆进菜单＝让用户建一张跑到执行才失败的卡（点进去才发现
   * "workflow-unusable"）。禁用行同理（MCP 侧会给可读的 "workflow … is disabled"，
   * 但 UI 不该先摆出来再拒）。
   *
   * 缺 `track`/`enabled` ⇒ 按本地/启用处理：旧后端没有这两格，菜单行为不变。
   * 执行器接入后，把这条过滤与上面的注释一起删，并补云轨的真机用例。
   */
  const visibleWorkflows =
    workflows === null
      ? null
      : workflows.filter(
          (workflow) => workflow.track !== "cloud" && workflow.enabled !== false,
        );

  // Radix 的关闭意愿（Escape / 点菜单外）汇到这里，由父级卸载（机制见模块头第 2 条）。
  const handleOpenChange = useCallback(
    (open: boolean): void => {
      if (!open) onClose();
    },
    [onClose],
  );

  /** 建东西那一下的公共节奏（文本与生成任务共用）：成功关菜单、失败留在菜单里报错。 */
  const runCreate = useCallback(
    (action: () => Promise<void>): void => {
      setPhase({ kind: "creating" });
      setReloadArmed(false);
      action().then(onClose).catch((error: unknown) => {
        // 见模块头第 1 条：本仓等 HTTP 建完再关菜单，所以这里必须收错。
        // ★ P-124：`MediaImportCardCreatedError`＝卡已建好、只是画布没套上（409/本地改动/
        // 没读到）⇒ 给「重新加载」出口。判据是类型，不是文案子串；只有
        // `local-changes-blocked` 那一档要二次确认（它真的会丢本地改动）。
        const cardCreated = error instanceof MediaImportCardCreatedError;
        setPhase({
          kind: "failed",
          message: messageOf(error),
          needsReload: cardCreated,
          reloadDiscardsLocalChanges: cardCreated && error.kind === "local-changes-blocked",
        });
      });
    },
    [onClose],
  );

  const handleAddText = useCallback((): void => {
    if (busy) return;
    runCreate(() => onCreateTextNode(flowPosition));
  }, [busy, flowPosition, onCreateTextNode, runCreate]);

  /** 表格那一支（同上形态：成功关菜单、失败留菜单并把错误显示在菜单里）。 */
  const handleCreateTableNode = useCallback((): void => {
    if (!onCreateTableNode) return;
    runCreate(() => onCreateTableNode(flowPosition));
  }, [busy, flowPosition, onCreateTableNode, runCreate]);

  /** 进清单那一屏（点条目、以及失败之后重试，走的是同一条）。 */
  const startListing = useCallback((): void => {
    setView("workflows");
    setPhase({ kind: "listing" });
    const token = listTokenRef.current + 1;
    listTokenRef.current = token;
    listWorkflows().then(
      (options) => {
        if (listTokenRef.current !== token) return; // 这一份已经没人要了
        setWorkflows(options);
        setPhase({ kind: "listing-ready" });
      },
      (error: unknown) => {
        if (listTokenRef.current !== token) return;
        setPhase({ kind: "failed", message: messageOf(error) });
      },
    );
  }, [listWorkflows]);

  const handlePickWorkflow = useCallback(
    (workflow: WorkflowOption): void => {
      if (busy) return;
      runCreate(() => onCreateGenerationTask(workflow, flowPosition));
    },
    [busy, flowPosition, onCreateGenerationTask, runCreate],
  );

  /**
   * 进媒体清单那一屏（点三支之一、以及失败之后重试，走的是同一条）。
   *
   * Why 与工作流那一条分开写而不是抽一个"列清单"的泛型：两条的**结果形状不同**
   * （`WorkflowOption` / `MediaAssetOption`）、消费点也不同（建卡 vs 建卡+刷新），
   * 唯一相同的只有"token 作废旧应答"那三行——抽出来要带泛型 + 两个 setter，
   * 读起来比现在更难核（规矩 #4 的"重复 >3 行才抽"这里不达标：两边各 12 行、
   * 但中间那两行不同）。
   */
  const startListingAssets = useCallback(
    (kind: MediaKind): void => {
      setView("media");
      setMediaKind(kind);
      setAssets(null); // 换一支就要重新列（旧那一支的行不许闪在屏幕上）
      setPhase({ kind: "listing" });
      const token = listTokenRef.current + 1;
      listTokenRef.current = token;
      listAssets(kind).then(
        (rows) => {
          if (listTokenRef.current !== token) return; // 这一份已经没人要了
          setAssets(rows);
          setPhase({ kind: "listing-ready" });
        },
        (error: unknown) => {
          if (listTokenRef.current !== token) return;
          setPhase({ kind: "failed", message: messageOf(error) });
        },
      );
    },
    [listAssets],
  );

  /**
   * ★ 按 `initialView` 在**挂载时**列一次（底部工具栏的直达屏）。
   *
   * Why 用 effect 而不是在渲染里调：列清单是副作用（打 HTTP），渲染必须纯净。
   * Why 用 `didInitRef` 闸：StrictMode 的双挂载/父级重渲都会再跑一遍 effect——
   * 再列一次会多打一发 GET，也会把用户已经挑到的状态顶掉。**只认第一次**。
   * 依赖留空是刻意的：`initialView` 是"挂载时的一次性指令"，后续变化由宿主换
   * `key` 重挂（`CanvasView` 就是这么做的）——不在这里追着 prop 变更重列。
   */
  const didInitRef = useRef(false);
  useEffect(() => {
    if (didInitRef.current) return;
    didInitRef.current = true;
    if (initialView === "workflows") startListing();
    else if (initialView === "media") startListingAssets(initialMediaKind ?? "image");
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 见上：只在挂载时按初始视图列一次
  }, []);

  const handlePickAsset = useCallback(
    (asset: MediaAssetOption): void => {
      if (busy) return;
      runCreate(() => onPickAsset(asset, flowPosition));
    },
    [busy, flowPosition, onPickAsset, runCreate],
  );

  /**
   * ★ P-359（根 P-271）：建**空白媒体卡**（不选文件）。
   *
   * 与另三条同一个节奏（成功关菜单、失败留菜单报错）；`kind` 取**当前媒体屏**那一支
   * （用户在 图片/视频/音频 哪一屏点的，就建哪一种空卡——三支一致）。
   */
  const handleCreateBlankMedia = useCallback((): void => {
    if (onCreateBlankMediaNode === undefined || busy) return;
    runCreate(() => onCreateBlankMediaNode(mediaKind, flowPosition));
  }, [busy, flowPosition, mediaKind, onCreateBlankMediaNode, runCreate]);

  const handleUploadFile = useCallback(
    (file: File): void => {
      if (busy) return;
      // 与另两条同一个节奏：传完 + 建完才关菜单；失败留在菜单里报错（清单还在）。
      runCreate(async () => {
        try {
          await onUploadFile(file, flowPosition);
        } catch (error) {
          // 文案这一格是 `${t2("assetPicker.upload.failed")}: ${msg}` 的 toast；
          // 本仓没有 toast 层，把同一个前缀写进菜单的 alert（`MEDIA_PICKER_UPLOAD_FAILED` 因此在
          // 这里被消费——之前它是个没人读的常量，夜班逐项对照 第③-6 节 点过）。
          throw new Error(`${MEDIA_PICKER_UPLOAD_FAILED}：${messageOf(error)}`);
        }
      });
    },
    [busy, flowPosition, onUploadFile, runCreate],
  );

  /** ★ P-124：「已建卡，请重新加载」那颗出口（409／本地改动挡了套用／没读回来）。
   *  走 `reload`（整份重读、以服务端版为准；会丢本地未保存改动——用户按了才算）。
   *  ★ M3：`discardsLocalChanges` 那一档（真·压着未保存改动）**必须先按一次确认**，
   *  按钮文案同时改成"确认重载（会丢弃未保存改动）"——不许一键无声丢。 */
  const handleReloadCanvas = useCallback(
    (discardsLocalChanges: boolean): void => {
      if (createRefresh === null) return;
      if (discardsLocalChanges && !reloadArmed) {
        setReloadArmed(true);
        return;
      }
      setReloadArmed(false);
      setPhase({ kind: "creating" });
      createRefresh
        .reload()
        .then(onClose)
        .catch((error: unknown) => {
          setPhase({
            kind: "failed",
            message: `重新加载失败：${messageOf(error)}`,
            needsReload: true,
            reloadDiscardsLocalChanges: discardsLocalChanges,
          });
        });
    },
    [createRefresh, onClose, reloadArmed],
  );

  // 朝上开（侧边工具栏贴底）时，`position` 是菜单**底边**的锚点——y 不需要"给菜单
  // 留 150px"的夹取（那一档是给向下开估的），否则锚点会被往上拽、菜单与工具栏之间
  // 空出一大截。x 的夹取两档同一条（宽度都是 240）。
  const clamped = clampMenuPosition(position, {
    width: MENU_WIDTH_PX,
    height: side === "top" ? 0 : MENU_ESTIMATED_HEIGHT_PX,
  });

  return (
    // 组件只在"该开"时挂载，Root 受控 open 恒真（机制见模块头第 2 条）。
    // modal 关掉是行为契约：旧皮关菜单的那一下 pointerdown 还会落到画布上；
    // modal（默认开）会用 pointer-events 拦掉它、还会锁滚动。
    <DropdownMenu open modal={false} onOpenChange={handleOpenChange}>
      <DropdownMenuTrigger asChild>
        {/* 0×0 隐藏 Trigger＝定位桥（机制见模块头第 1 条）：位置是夹取后的锚点，
            Content 以它为锚（sideOffset 4px 呼吸缝在 ui 层默认里）。 */}
        <span
          aria-hidden="true"
          tabIndex={-1}
          className="pointer-events-none fixed size-0"
          style={{ left: clamped.x, top: clamped.y }}
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent
        side={side}
        avoidCollisions={false}
        // 宽度锁 240px **不是随便定的**：`clampMenuPosition` 用的估算宽
        // `MENU_WIDTH_PX` 就是 240，皮一改宽度夹取就按错的算。12px 浮层档
        // 圆角 + --shadow-pop 来自 ui 层基类，这里不覆盖。
        className="flex w-[240px] select-none flex-col gap-0.5 p-2"
        data-action-ui-id={MENU_UI_ID}
      >
        {/* 头部「添加节点」。★ a11y 首扫修复：**这里是纯文本，不是标题**
            ——Radix 的 `DropdownMenuContent` 给这一层挂了 `role="menu"` ⇒ 标题元素
            成了 menu 的非法子元素（axe 文案：`Element has children which are not allowed: h4`，
            **critical `aria-required-children`**；同源还带一条 moderate `heading-order`）。
            处置＝文案与长相一字不动、只把"标题语义"降下来（`<div>`）——`role="menu"` 里只收
            menuitem／group，这是 RADIX 那一层带来的约束。 */}
        <div className="m-0 px-2 pb-1.5 text-[12px] font-semibold text-muted-foreground">
          添加节点
        </div>
        {view === "types" ? (
          <>
            <DropdownMenuItem
              asChild
              disabled={busy}
              onSelect={(event) => {
                // 不让 Radix 顺手自关（见模块头第 3 条）：关的时机归 runCreate。
                event.preventDefault();
                handleAddText();
              }}
            >
              <Button
                type="button"
                variant="ghost"
                data-action-ui-id={MENU_ADD_TEXT_UI_ID}
                disabled={busy}
                // 双行条目：Button 的 30px 定高不够装两行，h-auto 放开；whitespace-normal
                // 让长工作流名能折行（Button 基类默认 nowrap，工作流那条会溢出）。
                className="h-auto w-full justify-start gap-2.5 rounded-sm px-2 py-2 text-left whitespace-normal"
              >
                <FileText aria-hidden="true" className="text-muted-foreground" />
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span className="text-[14px] leading-tight font-medium">文本</span>
                  <span className="text-[12px] leading-tight font-normal text-muted-foreground">
                    剧本、广告词、品牌文案
                  </span>
                </span>
              </Button>
            </DropdownMenuItem>
            {/* 表格（条目顺序：文本→**表格**→图片→视频→音频）。
                ★ A7：`TableNode` 已落地并注册（注册既有做法见
                `registerDefaultNodes.ts` 文件头那段），条目随之接上。 */}
            {onCreateTableNode && (
              <DropdownMenuItem asChild onSelect={handleCreateTableNode}>
                <Button
                  type="button"
                  variant="ghost"
                  data-action-ui-id={MENU_ADD_TABLE_UI_ID}
                  disabled={busy}
                  className="h-auto w-full justify-start gap-2.5 rounded-sm px-2 py-2 text-left whitespace-normal"
                >
                  <TableIcon aria-hidden="true" className="text-muted-foreground" />
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className="text-[14px] leading-tight font-medium">表格</span>
                    <span className="text-[12px] leading-tight font-normal text-muted-foreground">
                      结构化的行列数据
                    </span>
                  </span>
                </Button>
              </DropdownMenuItem>
            )}
            {MEDIA_KIND_ORDER.map((kind) => {
              const MediaIcon = MENU_ADD_MEDIA_ICONS[kind];
              return (
                <DropdownMenuItem
                  key={kind}
                  asChild
                  disabled={busy}
                  onSelect={(event) => {
                    event.preventDefault();
                    startListingAssets(kind);
                  }}
                >
                  <Button
                    type="button"
                    variant="ghost"
                    data-action-ui-id={MENU_ADD_MEDIA_UI_IDS[kind]}
                    disabled={busy}
                    className="h-auto w-full justify-start gap-2.5 rounded-sm px-2 py-2 text-left whitespace-normal"
                  >
                    <MediaIcon aria-hidden="true" className="text-muted-foreground" />
                    <span className="flex min-w-0 flex-col gap-0.5">
                      <span className="text-[14px] leading-tight font-medium">
                        {MEDIA_KIND_LABELS[kind]}
                      </span>
                      <span className="text-[12px] leading-tight font-normal text-muted-foreground">
                        {MENU_ADD_MEDIA_DESCRIPTIONS[kind]}
                      </span>
                    </span>
                  </Button>
                </DropdownMenuItem>
              );
            })}
            <DropdownMenuItem
              asChild
              disabled={busy}
              onSelect={(event) => {
                event.preventDefault();
                startListing();
              }}
            >
              <Button
                type="button"
                variant="ghost"
                data-action-ui-id={MENU_ADD_GENERATION_TASK_UI_ID}
                disabled={busy}
                className="h-auto w-full justify-start gap-2.5 rounded-sm px-2 py-2 text-left whitespace-normal"
              >
                <Wand2 aria-hidden="true" className="text-muted-foreground" />
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span className="text-[14px] leading-tight font-medium">生成任务</span>
                  <span className="text-[12px] leading-tight font-normal text-muted-foreground">
                    挑一条工作流去开
                  </span>
                </span>
              </Button>
            </DropdownMenuItem>
          </>
        ) : view === "media" ? (
          <MediaAssetPicker
            kind={mediaKind}
            assets={assets}
            busy={busy}
            onPick={handlePickAsset}
            onUploadFile={handleUploadFile}
            openFilePicker={openStableFilePicker}
            // 可选契约：宿主不给就不画（旧宿主/单测不变）。
            onCreateBlankCard={onCreateBlankMediaNode ? handleCreateBlankMedia : undefined}
          />
        ) : (
          <>
            <div className="px-2 pb-1.5 text-[12px] font-semibold text-muted-foreground">
              挑一条工作流
            </div>
            {/* ★ `add-node-menu-list` 是测试锚不是样式类（AddNodeMenu.test.tsx:296
                取它、并钉"直接子元素就是那几行按钮"）——改名就红。布局改由工具类给，
                数值与旧表一致（gap 2px / 上限 240px / 纵向可滚）。 */}
            <div className="add-node-menu-list flex max-h-60 flex-col gap-0.5 overflow-y-auto">
              {phase.kind === "listing" && (
                <div className="px-2 py-2 text-[12px] text-muted-foreground">
                  正在读盘上的工作流…
                </div>
              )}
              {visibleWorkflows !== null && visibleWorkflows.length === 0 && (
                <div className="px-2 py-2 text-[12px] text-muted-foreground">
                  {workflows?.length === 0
                    ? "盘上一条工作流也没有"
                    : "没有可用的本地工作流"}
                </div>
              )}
              {visibleWorkflows?.map((workflow) => {
                // ★ 类型这一格**没有退路**（见模块头）：判据只有这一个函数。
                const openable = generationTaskNodeTypeForMediaType(workflow.mediaType) !== null;
                return (
                  <DropdownMenuItem
                    key={workflow.workflowId}
                    asChild
                    disabled={busy || !openable}
                    onSelect={(event) => {
                      event.preventDefault();
                      handlePickWorkflow(workflow);
                    }}
                  >
                    <Button
                      type="button"
                      variant="ghost"
                      disabled={busy || !openable}
                      className="h-auto w-full justify-start gap-2 rounded-sm px-2 py-2 text-left whitespace-normal"
                    >
                      <span className="flex min-w-0 flex-col gap-0.5">
                        <span className="text-[14px] leading-tight font-medium">
                          {workflow.displayName}
                        </span>
                        {/* 工作流 id 走 mono：它就是建卡时写进节点的那个 id（= 盘上工作流
                            库的主键），属 MASTER 第三节"等宽仅三处"里的**任务 ID** 那一处。 */}
                        <span className="font-mono text-[11px] leading-tight font-normal text-muted-foreground">
                          {workflow.workflowId}
                          {workflow.mediaType === null ? "" : ` · ${workflow.mediaType}`}
                        </span>
                      </span>
                      {!openable && (
                        <span className="ml-auto flex-none text-[11px] text-muted-foreground">
                          没声明能开的类型
                        </span>
                      )}
                    </Button>
                  </DropdownMenuItem>
                );
              })}
            </div>
          </>
        )}
        {phase.kind === "failed" && (
          <div
            role="alert"
            className="mx-1 mt-1 rounded-sm border border-destructive/30 bg-destructive/10 px-2 py-1.5 text-[12px] break-all text-destructive"
          >
            {phase.message}
          </div>
        )}
        {/* ★ P-124：卡已建好、只是画布没套上（409／本页有未保存改动／没读回来）⇒ 给重载出口。
            M3：真·有未保存改动那一档，第一次点只"上膛"，第二次才真重载（文案写明会丢）。 */}
        {phase.kind === "failed" && phase.needsReload === true && createRefresh !== null && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => handleReloadCanvas(phase.reloadDiscardsLocalChanges === true)}
            data-action-ui-id="media-import-reload-canvas"
            data-reload-armed={reloadArmed ? "true" : undefined}
            className="mx-1 mt-1 border border-border"
          >
            {phase.reloadDiscardsLocalChanges === true && reloadArmed
              ? "确认重载（会丢弃未保存改动）"
              : "重新加载"}
          </Button>
        )}
        {phase.kind === "failed" &&
          ((view === "workflows" && workflows === null) ||
            (view === "media" && assets === null)) && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={view === "workflows" ? startListing : () => startListingAssets(mediaKind)}
              className="mx-1 mt-1 border border-border"
            >
              重试
            </Button>
          )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
