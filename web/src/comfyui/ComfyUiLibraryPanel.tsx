/** 工作流库（P-305 方案 A：**卡片网格 ＋ 抽屉详情，无缩略图**）。
 *
 * ## 这一件为什么长这样（判词与出处）
 *
 * | 用户要求 | 落成什么 |
 * |---|---|
 * | 「页面有点丑 重新找个组件 和整体风格不搭配」 | 表格＋7 颗平铺钮 → **卡片网格**（shadcn Card）＋ 每卡两颗主钮 ＋ 「⋯」菜单 |
 * | 「方案 A：卡片网格 ＋ 抽屉详情，**我们没图片**，能把事情说清楚就好」 | 卡片**无缩略图**；详情走右侧抽屉（shadcn Sheet） |
 * | 「工作流和模型是配套的」 | 每张卡片一行**模型就绪度**（几条小段 ＋「模型 2/4 已装」），抽屉里逐条列模型与安装状态 |
 * | 「兼容性检测，来源许可，管理（保留）」 | 抽屉里逐节：兼容性（环境自检）／来源与许可（模型许可）／资源文件（大小） |
 * | 10-26「前端不要明显暴露开源项目名称」 | 页面文案去项目名（改写处见 `comfyuiLibraryConstants` 的文案段） |
 *
 * ## 三态与失败面
 *
 * 加载／失败／空库／无匹配四态各自一块，**失败照实说**（走 `failureReasonFromError`：
 * 已知引擎码翻人话、未知保留原始报错）。画像读不出**不冒充「没有依赖」**——卡片显「读取失败」，
 * 抽屉里给原因。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { MoreHorizontal, Image as ImageIcon, Music2, Video } from "lucide-react";

import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardFooter, CardHeader } from "../components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";
import {
  Dialog,
  DialogContent,
  DialogOverlay,
  DialogPortal,
  type DialogReturnFocus,
} from "../components/ui/dialog";
import { failureReasonFromError } from "../canvas/errorCopy";
import type { EnvironmentClient } from "../environment/environmentApi";
import type { ModelPackStatus } from "../modelPacks/modelPackConstants";
import {
  COMFYUI_LIBRARY_CANCEL_LABEL,
  COMFYUI_LIBRARY_DELETE_CONFIRM_LABEL,
  COMFYUI_LIBRARY_DELETE_DIALOG_TITLE,
  COMFYUI_LIBRARY_DELETE_LABEL,
  COMFYUI_LIBRARY_DELETE_SUCCESS_NOTICE,
  COMFYUI_LIBRARY_DETAIL_LABEL,
  COMFYUI_LIBRARY_EDIT_DIALOG_DESCRIPTION,
  COMFYUI_LIBRARY_EDIT_DIALOG_TITLE,
  COMFYUI_LIBRARY_EDIT_LABEL,
  COMFYUI_LIBRARY_EDIT_NAME_LABEL,
  COMFYUI_LIBRARY_EDIT_SUMMARY_LABEL,
  COMFYUI_LIBRARY_EDIT_SUMMARY_PLACEHOLDER,
  COMFYUI_LIBRARY_EMPTY_DESCRIPTION,
  COMFYUI_LIBRARY_EMPTY_TITLE,
  COMFYUI_CARD_CONFIGURE_LABEL,
  COMFYUI_EDITOR_DIRECT_LINK_LABEL,
  COMFYUI_EDITOR_ENV_HREF,
  COMFYUI_EDITOR_ENV_LABEL,
  COMFYUI_EDITOR_EXPORT_LABEL,
  COMFYUI_EDITOR_NOT_RUNNING_HINT,
  COMFYUI_EDITOR_NOT_RUNNING_TITLE,
  COMFYUI_EDITOR_POPUP_BLOCKED,
  COMFYUI_EDITOR_RETRY_LABEL,
  COMFYUI_EDITOR_SYSTEM_BROWSER_FAILED,
  COMFYUI_EDITOR_STARTED_NOTICE,
  COMFYUI_EDITOR_STARTING_LABEL,
  COMFYUI_EDITOR_START_RUNTIME_LABEL,
  COMFYUI_LIBRARY_EXPORT_LABEL,
  COMFYUI_AUDIO_PLACEHOLDER_BODY,
  COMFYUI_AUDIO_PLACEHOLDER_TITLE,
  COMFYUI_CARD_FRAME_FIRST,
  COMFYUI_CARD_FRAME_HINT,
  COMFYUI_CARD_FRAME_LAST,
  COMFYUI_CARD_NO_FRAME,
  COMFYUI_LIBRARY_FILTER_ALL,
  COMFYUI_LIBRARY_FILTER_AUDIO,
  COMFYUI_LIBRARY_FILTER_IMAGE,
  COMFYUI_LIBRARY_FILTER_VIDEO,
  COMFYUI_LIBRARY_IMPORT_HINT,
  COMFYUI_LIBRARY_IMPORT_LABEL,
  COMFYUI_LIBRARY_IMPORT_SUCCESS_NOTICE,
  COMFYUI_LIBRARY_LOADING_LABEL,
  COMFYUI_LIBRARY_NAME_MAX_LENGTH,
  COMFYUI_LIBRARY_NO_MATCH_DESCRIPTION,
  COMFYUI_LIBRARY_NO_HIGH_FREQUENCY,
  COMFYUI_LIBRARY_NO_MATCH_TITLE,
  COMFYUI_LIBRARY_PROFILE_LOADING,
  COMFYUI_LIBRARY_REFRESH_LABEL,
  COMFYUI_LIBRARY_SAVE_LABEL,
  COMFYUI_LIBRARY_SEARCH_PLACEHOLDER,
  COMFYUI_LIBRARY_SUMMARY_MAX_LENGTH,
  COMFYUI_LIBRARY_TOOLBAR_FILTER_LABEL,
  COMFYUI_LIBRARY_UNVERIFIED_BADGE,
  COMFYUI_LIBRARY_UNVERIFIED_HINT,
  COMFYUI_CARD_STATUS_CHECKING,
  COMFYUI_CARD_STATUS_MISSING,
  COMFYUI_CARD_STATUS_READY,
  COMFYUI_CARD_STATUS_UNKNOWN,
  COMFYUI_CARD_STATUS_UNREADABLE,
  COMFYUI_CARD_STATUS_UNAVAILABLE,
  COMFYUI_CARD_STATUS_UNVERIFIED,
  comfyUiClearedBindingsLabel,
  comfyUiDeleteConfirmDescription,
  comfyUiDeleteFailedMessage,
  comfyUiImportFailedMessage,
  comfyUiMoreActionsLabel,
  comfyUiSaveFailedMessage,
  comfyUiCardReferenceBadge,
  COMFYUI_EDITOR_EXTERNAL_NOTE,
  COMFYUI_EDITOR_OPENED_NOTE,
  comfyUiEditorStartFailed,
  type ComfyUiWorkflowRow,
} from "./comfyuiLibraryConstants";
import { ComfyUiLibraryApiError, type ComfyUiLibraryClient } from "./comfyuiLibraryApi";
import {
  hasComfyUiEditorDesktopBridge,
  openComfyUiEditorInSystemBrowser,
} from "./comfyUiEditorLaunch";
import {
  pickCardParams,
  summarizeModelReadiness,
  workflowMediaTypeLabel,
  workflowParamChoices,
  workflowFrameCapability,
  workflowParamValueType,
  type WorkflowMediaType,
} from "./workflowProfile";
import {
  isUnverifiedProfileState,
  type WorkflowProfileMap,
  type WorkflowProfileState,
} from "./useWorkflowProfiles";
import {
  ComfyUiWorkflowDetailSheet,
  type ComfyUiErrorNotice,
} from "./ComfyUiWorkflowDetailSheet";

/** UX-08（第 5.7 节）：媒体类型用「图标＋文字」共同区分，不只靠颜色或单一文字口径。 */
function mediaTypeIcon(mediaType: WorkflowMediaType): ReactNode {
  const Icon = mediaType === "image" ? ImageIcon : mediaType === "video" ? Video : Music2;
  return <Icon aria-hidden="true" className="size-3" />;
}

/** 卡片菜单内容的 DOM 锚（`ui/dropdown-menu.tsx` 的 `data-slot`）。
 *
 * Why 用自家的 `data-slot` 而不是 Radix 内部属性：内部属性随版本变，`data-slot`
 * 是本仓自己的契约（P-331 焦点守卫认它，见 `PanelDialog` 的 `onFocusOutside`）。
 * `data-state` 是同一份自家契约里的另一格：`ui/dropdown-menu.tsx` 的退场动画就按
 * `data-[state=closed]` 写，只认「退场中」的菜单能把误伤面压到最小。 */
const DROPDOWN_MENU_CONTENT_SELECTOR =
  '[data-slot="dropdown-menu-content"][data-state="closed"]';

export interface ComfyUiLibraryPanelProps {
  readonly client: ComfyUiLibraryClient;
  /** 每条工作流的画像（页面统一取数；缺省空表＝还没读）。 */
  readonly profiles?: WorkflowProfileMap;
  /** 模型包状态（卡片/抽屉算「已装/缺失/部分」的唯一依据；`null`＝读不到）。 */
  readonly modelStatus?: ModelPackStatus | null;
  /** 兼容性那一节要它（只在抽屉打开时查）。 */
  readonly environment?: EnvironmentClient | null;
  /** 卡片上高频参数的改动（键＝`<节点id>.<输入名>`）；页面把它喂给右栏试跑。
   *  缺省时卡上的参数框只读。 */
  readonly cardOverrides?: Readonly<Record<string, Readonly<Record<string, string | boolean>>>>;
  readonly onCardOverrideChange?: (
    workflowId: string,
    key: string,
    value: string | boolean,
  ) => void;
  /** 每条工作流**货单**声明的参数名（键＝workflow id）。缺省/拿不到 ⇒ 卡片退回图里的真实参数。 */
  readonly manifestParamKeys?: Readonly<Record<string, readonly string[]>>;
  /** 卡片主操作「在 ComfyUI 中编辑」被「ComfyUI 未运行」挡住时，页面提供的启动入口
   *  （启动 + 轮询到 running）。缺省不画启动钮——死按钮比没有更糟。 */
  readonly onStartRuntime?: () => Promise<{ readonly ok: boolean; readonly message?: string }>;
  /** 清单拉取成功或变更后回传（页面据此决定给哪些 id 拉画像；**不重复发请求**）。 */
  readonly onListed?: (rows: readonly ComfyUiWorkflowRow[]) => void;
}

type FilterId = "all" | "image" | "video" | "audio";

// b5 第 2 节：「缺模型」不做常驻筛选页签，只在有问题时亮灯（状态行）——这里只留"看类型"。
const FILTERS: readonly { id: FilterId; label: string }[] = [
  { id: "all", label: COMFYUI_LIBRARY_FILTER_ALL },
  { id: "image", label: COMFYUI_LIBRARY_FILTER_IMAGE },
  { id: "video", label: COMFYUI_LIBRARY_FILTER_VIDEO },
  // 音频：本仓没有音频类工作流（语音走 TTS）——留位置，选中时显示如实占位。
  { id: "audio", label: COMFYUI_LIBRARY_FILTER_AUDIO },
];

/** 抽屉（Sheet 的 z-[60]）之上的层级：从抽屉里开的确认/编辑框必须抬到它上面（P-333）。
 *
 * Why 只抬本面板的壳、不改 `components/ui/dialog.tsx`：z-50 是全站对话框的默认层，
 * 而抽屉只有这一处；抬全局会让别处的弹窗莫名盖到抽屉上。非模态对话框 Radix 不画
 * 遮罩（`DialogOverlay` 对 modal=false 返回 null），所以只需抬内容这一层。 */
const PANEL_DIALOG_ABOVE_SHEET_CLASS = "z-[70]";

/** 失败原因上屏（P-261）：已知引擎码/已知原始报错 → 中文可行动句；未知原因保留原始报错。 */
function describeError(error: unknown): string {
  return failureReasonFromError(error);
}

/** 卡片状态（b5 第 2 节：自动体检、故障灯语义；**不设筛选页签/按钮**）。
 *
 * b5 第 10 节明确"状态具体指哪几个"尚未确定——本轮先落最小集「能否运行」：
 * 就绪 / 缺件；读不出、认不出、不可用、未知是同一判据的诚实边角。
 */
function cardStatus(
  row: ComfyUiWorkflowRow,
  state: WorkflowProfileState | undefined,
  summary: ReturnType<typeof summarizeModelReadiness> | null,
): { text: string; tone: "ok" | "warn" | "error" | "muted" } {
  if (!row.agent_enabled) return { text: COMFYUI_CARD_STATUS_UNAVAILABLE, tone: "muted" };
  if (state === undefined || state.status === "loading") {
    return { text: COMFYUI_CARD_STATUS_CHECKING, tone: "muted" };
  }
  if (state.status === "failed") {
    return isUnverifiedProfileState(state)
      ? { text: COMFYUI_CARD_STATUS_UNVERIFIED, tone: "warn" }
      : { text: COMFYUI_CARD_STATUS_UNREADABLE, tone: "error" };
  }
  if (summary === null) return { text: COMFYUI_CARD_STATUS_UNKNOWN, tone: "muted" };
  if (summary.missing + summary.partial > 0) {
    return { text: COMFYUI_CARD_STATUS_MISSING, tone: "warn" };
  }
  if (summary.untracked > 0 || summary.unknown > 0) {
    return { text: COMFYUI_CARD_STATUS_UNKNOWN, tone: "muted" };
  }
  return { text: COMFYUI_CARD_STATUS_READY, tone: "ok" };
}

/** 状态色（文字本身已表达状态，色只做余光）。 */
const CARD_STATUS_CLASS: Readonly<Record<"ok" | "warn" | "error" | "muted", string>> = {
  ok: "text-success",
  warn: "text-warning",
  error: "text-destructive",
  muted: "text-muted-foreground",
};

export function ComfyUiLibraryPanel({
  client,
  profiles = {},
  modelStatus = null,
  environment = null,
  onListed,
  onStartRuntime,
  cardOverrides = {},
  onCardOverrideChange,
  manifestParamKeys,
}: ComfyUiLibraryPanelProps) {
  const [rows, setRows] = useState<ComfyUiWorkflowRow[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<FilterId>("all");
  const [detail, setDetail] = useState<ComfyUiWorkflowRow | null>(null);
  const [editing, setEditing] = useState<ComfyUiWorkflowRow | null>(null);
  const [deleting, setDeleting] = useState<ComfyUiWorkflowRow | null>(null);
  const [deletingBusy, setDeletingBusy] = useState(false);
  const [importing, setImporting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  /** 失败行：文案 ＋ 可选裸链，**合成一个对象**（P-477）。
   *
   * Why 不拆成两格 state（P-465 时的写法）：拆开后每一处「只换文案」的写入都会把上一次
   * 「打开 ComfyUI 失败」的裸链留在旁边——抽屉里于是出现「新的保存/删除失败 ＋ 指向旧
   * 上下文的链接」。一个对象 ⇒ 类型上不可能只换一半；裸链也只能与产生它的那条错误同在。
   */
  const [error, setError] = useState<ComfyUiErrorNotice | null>(null);
  /** 打开 ComfyUI 后的说明（含导出链接）——不进 error/notice，因为它带一个动作。 */
  const [editorNotice, setEditorNotice] = useState<
    { text: string; exportHref: string } | null
  >(null);
  /** ComfyUI 未运行：面板显示的启动/自检入口（不是错误 Toast）。 */
  const [editorBlocked, setEditorBlocked] = useState<ComfyUiWorkflowRow | null>(null);
  const [startingRuntime, setStartingRuntime] = useState(false);
  const [runtimeError, setRuntimeError] = useState<string | null>(null);
  const importInputRef = useRef<HTMLInputElement | null>(null);
  // ★ 回调用 ref 装：`reload` 是面板自己的加载闸，**不能因为调用方每次渲染换一个新
  //   箭头函数就重跑**（那会把「挂载拉一次」变成「每渲染拉一次」）。
  const onListedRef = useRef(onListed);
  onListedRef.current = onListed;
  // ── P-331：菜单关闭时的焦点去向 ─────────────────────────────────────
  // Radix 菜单关闭的默认动作是**把焦点还给触发器**。若这一击开的是非模态确认框，
  // 焦点会被从框内抢回卡片上的「更多」——落在对话框层外 ⇒ DismissableLayer 判成
  // 「焦点外出」，框一闪就关（核对：focusin 更多按钮 → dialog 卸载）。
  // ⇒ 开浮层的那两击不要这次归还：焦点留给新浮层（`menuOpensOverlayRef`）；
  //    浮层自己关的时候再按 `overlayReturnFocusRef` 还回原位。
  const moreButtonRefs = useRef(new Map<string, HTMLButtonElement>());
  const overlayReturnFocusRef = useRef<HTMLElement | null>(null);
  const menuOpensOverlayRef = useRef(false);

  const reload = useCallback(async () => {
    setLoading(true);
    setListError(null);
    try {
      const listed = await client.listWorkflows();
      setRows(listed);
      onListedRef.current?.(listed);
    } catch (error) {
      setRows(null);
      onListedRef.current?.([]);
      setListError(describeError(error));
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const beginAction = () => {
    setNotice(null);
    setError(null);
    setEditorNotice(null);
  };

  /** 写一条**不带裸链**的错误：裸链只属于「打开 ComfyUI 失败」那一格（P-465/P-477）。 */
  const reportError = (text: string) => {
    setError({ text, fallbackHref: null });
  };

  const replaceRow = (next: ComfyUiWorkflowRow) => {
    setRows((current) =>
      current === null ? current : current.map((row) => (row.id === next.id ? next : row)),
    );
    setDetail((current) => (current !== null && current.id === next.id ? next : current));
  };

  const handleImport = async (file: File | undefined) => {
    if (file === undefined || importing) return;
    beginAction();
    setImporting(true);
    try {
      await client.importWorkflow(file);
      setNotice(COMFYUI_LIBRARY_IMPORT_SUCCESS_NOTICE);
      await reload();
    } catch (error) {
      reportError(comfyUiImportFailedMessage(describeError(error)));
    } finally {
      setImporting(false);
    }
  };

  /** 打开 ComfyUI 前端改这条工作流（主操作）。
   *
   * P-465：桌面壳的 `setWindowOpenHandler` 对新窗口一律 deny——早先「先同步开
   * `about:blank`」在 Electron 里只会拿到 null。所以：
   * - **有桌面桥**（`desktop/preload.js` 的 `openComfyUiEditor`）：不预开窗，等后端
   *   探活给出回环地址后交主进程 `shell.openExternal`（不依赖弹窗放行）；
   * - **纯浏览器**：`window.open` 必须在用户手势里调，保留「先同步开空白窗」的老路；
   *   被拦/桥失败都照实说，并给一条可点裸链兜底。
   */
  const handleOpenInComfyUi = (row: ComfyUiWorkflowRow) => {
    beginAction();
    const useDesktopBridge = hasComfyUiEditorDesktopBridge();
    const popup = useDesktopBridge ? null : window.open("about:blank", "_blank");
    const failWithFallback = (message: string, url: string) => {
      setError({ text: message, fallbackHref: url });
    };
    void (async () => {
      try {
        const result = await client.openInComfyUi(row.id);
        if (result.status === "opened" && typeof result.url === "string" && result.url !== "") {
          if (useDesktopBridge) {
            const opened = await openComfyUiEditorInSystemBrowser(result.url);
            if (!opened) {
              failWithFallback(COMFYUI_EDITOR_SYSTEM_BROWSER_FAILED, result.url);
              return;
            }
          } else {
            if (popup === null) {
              // 浏览器拦住 ⇒ 没打开就是没打开，不许同时挂一条「已打开」的回话。
              failWithFallback(COMFYUI_EDITOR_POPUP_BLOCKED, result.url);
              return;
            }
            popup.opener = null;
            popup.location.replace(result.url);
          }
          setEditorNotice({
            text: COMFYUI_EDITOR_OPENED_NOTE,
            exportHref: client.exportWorkflowUrl(row.id),
          });
          return;
        }
        popup?.close();
        if (result.status === "external") {
          setEditorNotice({
            text: COMFYUI_EDITOR_EXTERNAL_NOTE,
            exportHref: client.exportWorkflowUrl(row.id),
          });
          return;
        }
        reportError(`打开 ComfyUI 失败：${result.status}`);
      } catch (error) {
        popup?.close();
        if (error instanceof ComfyUiLibraryApiError && error.code === "COMFYUI_NOT_RUNNING") {
          setRuntimeError(null);
          setEditorBlocked(row);
          return;
        }
        reportError(describeError(error));
      }
    })();
  };

  /** 「启动 ComfyUI」——页面提供真实启动 + 轮询到 running；这里只负责按钮态。 */
  const handleStartRuntime = async () => {
    if (onStartRuntime === undefined || startingRuntime) return;
    setStartingRuntime(true);
    setRuntimeError(null);
    const result = await onStartRuntime();
    setStartingRuntime(false);
    if (result.ok) {
      setEditorBlocked(null);
      setNotice(COMFYUI_EDITOR_STARTED_NOTICE);
      return;
    }
    setRuntimeError(comfyUiEditorStartFailed(result.message ?? "未知原因"));
  };

  const handleDelete = async () => {
    if (deleting === null || deletingBusy) return;
    const target = deleting;
    beginAction();
    setDeletingBusy(true);
    try {
      await client.deleteWorkflow(target.id);
    } catch (error) {
      reportError(comfyUiDeleteFailedMessage(describeError(error)));
      setDeletingBusy(false);
      return;
    }
    // 删除成功之后顺带清掉指向它的画布绑定（防幽灵绑定；本仓接线在这一跳 ——
    // 回话里带上清理数，一处都没清就只说删除成功）。
    let clearedCount = 0;
    try {
      const cleared = await client.clearDeletedBindings(target.id);
      clearedCount = cleared.cleared_node_ids.length;
    } catch (error) {
      reportError(`清理画布绑定失败：${describeError(error)}`);
    }
    setRows((current) => (current === null ? current : current.filter((row) => row.id !== target.id)));
    setDetail((current) => (current !== null && current.id === target.id ? null : current));
    setNotice(
      clearedCount > 0
        ? `${COMFYUI_LIBRARY_DELETE_SUCCESS_NOTICE}，${comfyUiClearedBindingsLabel(clearedCount)}`
        : COMFYUI_LIBRARY_DELETE_SUCCESS_NOTICE,
    );
    setDeleting(null);
    setDeletingBusy(false);
  };

  /** 画像 ＋ 模型状态 → 卡片上与筛选要用的那几个数（一处算，别两处各算一遍）。 */
  const cardFacts = (row: ComfyUiWorkflowRow) => {
    const state: WorkflowProfileState | undefined = profiles[row.id];
    const profile = state?.status === "ready" ? state.profile : null;
    const summary = profile === null ? null : summarizeModelReadiness(profile.models, modelStatus);
    return { state, profile, summary };
  };

  const filtered =
    rows === null
      ? []
      : rows.filter((row) => {
          const needle = search.trim().toLowerCase();
          if (
            needle !== "" &&
            !row.title.toLowerCase().includes(needle) &&
            !row.id.toLowerCase().includes(needle)
          ) {
            return false;
          }
          if (filter === "all") return true;
          return cardFacts(row).profile?.mediaType === filter;
        });

  /** 音频占位卡（先放一个位置在那）——**不可点、无按钮、不造假链路**。 */
  const renderAudioPlaceholder = (): ReactNode => (
    <Card
      key="audio-workflow-placeholder"
      data-testid="comfyui-library-audio-placeholder"
      className="gap-0 rounded-xl border-dashed border-border py-0 shadow-none"
    >
      <CardHeader className="gap-1 px-3 pt-3 pb-0">
        <div className="flex min-w-0 items-center justify-between gap-2">
          <span className="truncate text-xs font-medium text-muted-foreground">
            {COMFYUI_AUDIO_PLACEHOLDER_TITLE}
          </span>
          <Badge variant="outline" className="shrink-0">
            暂未接入
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="px-3 py-2">
        <p className="m-0 text-[11px] leading-snug text-muted-foreground">
          {COMFYUI_AUDIO_PLACEHOLDER_BODY}
        </p>
      </CardContent>
    </Card>
  );

  const renderCard = (row: ComfyUiWorkflowRow): ReactNode => {
    const { state, profile, summary } = cardFacts(row);
    const loadingProfile = state === undefined || state.status === "loading";
    const status = cardStatus(row, state, summary);
    const cardParams =
      profile === null
        ? []
        : pickCardParams(profile.params, manifestParamKeys?.[row.id]);
    const overrides = cardOverrides[row.id] ?? {};
    const frameCapability = profile === null ? null : workflowFrameCapability(profile);
    // 「未验证」判据与抽屉共用一条（`isUnverifiedProfileState`）：认不出产出才挂，
    // **空依赖不算**（纯文本/图像处理工作流本来就不需要模型文件）。
    const unverified = isUnverifiedProfileState(state);
    return (
      <Card
        key={row.id}
        data-testid="comfyui-library-card"
        data-workflow-id={row.id}
        className="gap-0 rounded-xl border-border py-0 shadow-none transition-colors hover:border-rule"
      >
        <CardHeader className="gap-1 px-3 pt-3 pb-0">
          <div className="flex min-w-0 items-start justify-between gap-2">
            <div className="flex min-w-0 flex-col gap-0.5">
              <button
                type="button"
                // ★ 本仓不引 preflight ⇒ 裸 <button> 会带 UA 的「灰底 + 2px outset + 内边距」；
                //   卡面标题要的是纯文字，这四档必须自己清掉（真机截图逮到的那一处）。
                // UX-08（第 5.7 节）：标题允许两行（line-clamp-2），不靠单行截断藏信息。
                // P-339 族 2：巡检读控件自身的 computed——
                // 悬停出下划线、按下收掉下划线（`active` 在 `hover` 之后排序，
                // 两档同开时以后者为准）；可见差在 `text-decoration-line`。
                className="line-clamp-2 min-w-0 cursor-pointer border-0 bg-transparent p-0 text-left text-[13px] font-medium leading-snug hover:underline active:text-foreground active:no-underline"
                title={row.title}
                data-testid={`comfyui-library-detail-open-${row.id}`}
                onClick={() => {
                  beginAction();
                  setDetail(row);
                }}
              >
                {row.title}
              </button>
              {/* UX-08（第 5.7 节）：技术 ID 作次要行（默认命名与标题相同时不重复画）。 */}
              {row.id === row.title ? null : (
                <p
                  className="m-0 truncate text-[10px] text-muted-foreground"
                  title={row.id}
                  data-testid={`comfyui-library-card-id-${row.id}`}
                >
                  {row.id}
                </p>
              )}
            </div>
            {profile?.mediaType != null ? (
              <Badge
                variant="secondary"
                className="shrink-0 gap-1"
                data-testid={`comfyui-library-card-media-${row.id}`}
              >
                {mediaTypeIcon(profile.mediaType)}
                {workflowMediaTypeLabel(profile.mediaType)}
              </Badge>
            ) : unverified ? (
              <Badge
                variant="outline"
                className="shrink-0"
                title={COMFYUI_LIBRARY_UNVERIFIED_HINT}
                data-testid={`comfyui-library-card-unverified-${row.id}`}
              >
                {COMFYUI_LIBRARY_UNVERIFIED_BADGE}
              </Badge>
            ) : null}
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-1 px-3 py-2">
          {/* 状态灯：自动算、只上文字（不是按钮）——最小集「就绪/缺件」＋诚实边角。 */}
          <p
            className={`m-0 flex items-center gap-1.5 text-[11px] leading-snug ${CARD_STATUS_CLASS[status.tone]}`}
            data-testid={`comfyui-library-card-status-${row.id}`}
          >
            <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-current" />
            <span className="min-w-0">{status.text}</span>
          </p>
          {profile?.mediaType === "video" && frameCapability !== null ? (
            <div
              className="flex flex-wrap items-center gap-1 text-[10px] leading-tight"
              data-testid={`comfyui-library-card-frames-${row.id}`}
            >
              {frameCapability.firstFrame || frameCapability.lastFrame ? (
                <>
                  {frameCapability.firstFrame ? (
                    <span className="rounded-sm border border-border px-1.5 py-0.5 text-foreground">
                      {COMFYUI_CARD_FRAME_FIRST}
                    </span>
                  ) : null}
                  {frameCapability.lastFrame ? (
                    <span className="rounded-sm border border-border px-1.5 py-0.5 text-foreground">
                      {COMFYUI_CARD_FRAME_LAST}
                    </span>
                  ) : null}
                  <span className="text-muted-foreground">{COMFYUI_CARD_FRAME_HINT}</span>
                  {frameCapability.references > 0 ? (
                    <span className="rounded-sm border border-border px-1.5 py-0.5 text-muted-foreground">
                      {comfyUiCardReferenceBadge(frameCapability.references)}
                    </span>
                  ) : null}
                </>
              ) : frameCapability.references > 0 ? (
                <span className="rounded-sm border border-border px-1.5 py-0.5 text-foreground">
                  {comfyUiCardReferenceBadge(frameCapability.references)}
                </span>
              ) : (
                <span className="text-muted-foreground">{COMFYUI_CARD_NO_FRAME}</span>
              )}
            </div>
          ) : null}
          {profile === null ? (
            <p
              className="m-0 line-clamp-2 text-[11px] leading-snug text-muted-foreground"
              data-testid={`comfyui-library-card-params-${row.id}`}
            >
              {loadingProfile ? COMFYUI_LIBRARY_PROFILE_LOADING : COMFYUI_LIBRARY_UNVERIFIED_HINT}
            </p>
          ) : (
            <div
              className="flex flex-col gap-1"
              data-testid={`comfyui-library-card-params-${row.id}`}
            >
              {cardParams.length === 0 ? (
                <span className="text-[11px] leading-snug text-muted-foreground">
                  {COMFYUI_LIBRARY_NO_HIGH_FREQUENCY}
                </span>
              ) : (
                cardParams.map((param) => {
                  const overrideKey = `${param.nodeId}.${param.key}`;
                  const current = overrides[overrideKey] ?? param.rawValue;
                  const choices = workflowParamChoices(param.key);
                  const valueType = workflowParamValueType(param.rawValue);
                  const controlTestId = `comfyui-library-card-param-${row.id}-${param.key}`;
                  const fieldClass =
                    "h-5 min-w-0 flex-1 rounded-sm border border-border bg-background px-1 text-[10px]";
                  const disabled = onCardOverrideChange === undefined;
                  return (
                    <label key={param.key} className="flex min-w-0 items-center gap-1.5">
                      <span className="w-12 shrink-0 truncate text-[10px] text-muted-foreground" title={param.label}>
                        {param.label}
                      </span>
                      {choices !== null ? (
                        <select
                          className={fieldClass}
                          value={String(current)}
                          disabled={disabled}
                          data-testid={controlTestId}
                          onChange={(event) => onCardOverrideChange?.(row.id, overrideKey, event.target.value)}
                        >
                          {choices.map((choice) => (
                            <option key={choice.value} value={choice.value}>
                              {choice.label}
                            </option>
                          ))}
                        </select>
                      ) : valueType === "boolean" ? (
                        <input
                          type="checkbox"
                          checked={current === true}
                          disabled={disabled}
                          data-testid={controlTestId}
                          onChange={(event) =>
                            onCardOverrideChange?.(row.id, overrideKey, event.target.checked)
                          }
                        />
                      ) : (
                        <input
                          type={valueType === "number" ? "number" : "text"}
                          className={fieldClass}
                          value={String(current)}
                          disabled={disabled}
                          title={param.value}
                          data-testid={controlTestId}
                          onChange={(event) =>
                            onCardOverrideChange?.(row.id, overrideKey, event.target.value)
                          }
                        />
                      )}
                    </label>
                  );
                })
              )}
            </div>
          )}
        </CardContent>
        <CardFooter className="mt-auto flex-wrap gap-1.5 px-3 pt-2 pb-3">
          <Button
            type="button"
            size="sm"
            data-testid={`comfyui-library-open-in-comfyui-${row.id}`}
            onClick={(event) => {
              overlayReturnFocusRef.current = event.currentTarget;
              handleOpenInComfyUi(row);
            }}
          >
            {COMFYUI_CARD_CONFIGURE_LABEL}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            data-testid={`comfyui-library-view-${row.id}`}
            onClick={() => {
              beginAction();
              setDetail(row);
            }}
          >
            {COMFYUI_LIBRARY_DETAIL_LABEL}
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="ml-auto px-1.5"
                aria-label={comfyUiMoreActionsLabel(row.title)}
                title={comfyUiMoreActionsLabel(row.title)}
                data-testid={`comfyui-library-more-${row.id}`}
                ref={(element) => {
                  if (element === null) moreButtonRefs.current.delete(row.id);
                  else moreButtonRefs.current.set(row.id, element);
                }}
              >
                <MoreHorizontal aria-hidden="true" className="size-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              // Why（P-331）：开浮层的那几项见 `menuOpensOverlayRef` 注释——取消这次
              // 焦点归还，焦点留在刚打开的浮层里；其余项（导出/点外关闭）保持 Radix 原状。
              onCloseAutoFocus={(event) => {
                if (!menuOpensOverlayRef.current) return;
                menuOpensOverlayRef.current = false;
                event.preventDefault();
              }}
            >
              <DropdownMenuItem asChild>
                <a
                  href={client.exportWorkflowUrl(row.id)}
                  download
                  data-testid={`comfyui-library-export-${row.id}`}
                  className="m-0 w-full cursor-pointer border-0 bg-transparent text-[13px] no-underline"
                >
                  {COMFYUI_LIBRARY_EXPORT_LABEL}
                </a>
              </DropdownMenuItem>
              <DropdownMenuItem asChild>
                <button
                  type="button"
                  className="m-0 w-full cursor-pointer border-0 bg-transparent p-0 text-left text-[13px]"
                  data-testid={`comfyui-library-edit-${row.id}`}
                  onClick={() => {
                    beginAction();
                    // 编辑框关闭时把焦点还回这颗「更多」；这一击同时拦掉菜单把焦点
                    // 抢回触发器（P-331）。
                    overlayReturnFocusRef.current = moreButtonRefs.current.get(row.id) ?? null;
                    menuOpensOverlayRef.current = true;
                    setEditing(row);
                  }}
                >
                  {COMFYUI_LIBRARY_EDIT_LABEL}
                </button>
              </DropdownMenuItem>
              <DropdownMenuItem asChild>
                <button
                  type="button"
                  className="m-0 w-full cursor-pointer border-0 bg-transparent p-0 text-left text-[13px] text-destructive"
                  data-testid={`comfyui-library-delete-${row.id}`}
                  onClick={() => {
                    beginAction();
                    overlayReturnFocusRef.current = moreButtonRefs.current.get(row.id) ?? null;
                    menuOpensOverlayRef.current = true;
                    setDeleting(row);
                  }}
                >
                  {COMFYUI_LIBRARY_DELETE_LABEL}
                </button>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </CardFooter>
      </Card>
    );
  };

  const isEmptyLibrary = rows !== null && rows.length === 0;
  // 音频筛选位没有真实条目 ⇒ 不是「无匹配」，而是如实的占位卡（不冒充搜不到）。
  const noMatch =
    filter !== "audio" && rows !== null && rows.length > 0 && filtered.length === 0;

  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3"
      data-testid="comfyui-library-panel"
    >
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search"
          value={search}
          aria-label={COMFYUI_LIBRARY_SEARCH_PLACEHOLDER}
          placeholder={COMFYUI_LIBRARY_SEARCH_PLACEHOLDER}
          className="h-7 w-36 rounded-sm border border-border bg-background px-2 text-xs"
          data-testid="comfyui-library-search"
          onChange={(event) => setSearch(event.target.value)}
        />
        <div
          role="group"
          aria-label={COMFYUI_LIBRARY_TOOLBAR_FILTER_LABEL}
          className="flex flex-wrap items-center gap-1"
        >
          {FILTERS.map((item) => (
            <button
              key={item.id}
              type="button"
              aria-pressed={filter === item.id}
              data-testid={`comfyui-library-filter-${item.id}`}
              onClick={() => setFilter(item.id)}
              // P-339：巡检要两档色差（`hoverDiff`/`activeDiff`）——选中档
              // 静态墨黑，hover /90、active /80；未选中档 hover 浅灰之外再补 active /60。
              className={
                filter === item.id
                  ? "h-7 cursor-pointer rounded-full bg-ink-block px-2.5 text-[11px] text-ink-block-foreground hover:bg-ink-block/90 active:bg-ink-block/80"
                  : "h-7 cursor-pointer rounded-full border border-border bg-transparent px-2.5 text-[11px] text-muted-foreground hover:bg-secondary active:bg-secondary/60"
              }
            >
              {item.label}
            </button>
          ))}
        </div>
        <input
          type="file"
          accept="application/json,.json"
          className="hidden"
          ref={importInputRef}
          data-testid="comfyui-library-import-input"
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            void handleImport(file);
          }}
        />
        <Button
          type="button"
          variant="secondary"
          size="sm"
          title={COMFYUI_LIBRARY_IMPORT_HINT}
          disabled={importing}
          data-testid="comfyui-library-import-button"
          onClick={() => importInputRef.current?.click()}
        >
          {COMFYUI_LIBRARY_IMPORT_LABEL}
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="ml-auto"
          data-testid="comfyui-library-refresh"
          onClick={() => void reload()}
        >
          {COMFYUI_LIBRARY_REFRESH_LABEL}
        </Button>
      </div>

      {detail === null && notice !== null ? (
        <p role="status" data-testid="comfyui-library-notice" className="text-xs">
          {notice}
        </p>
      ) : null}
      {detail === null && error !== null ? (
        <p role="alert" data-testid="comfyui-library-error" className="text-xs text-destructive">
          {error.text}
          {error.fallbackHref === null ? null : (
            <>
              {" "}
              <a
                data-testid="comfyui-library-editor-fallback-link"
                href={error.fallbackHref}
                target="_blank"
                rel="noopener noreferrer"
                className="underline underline-offset-2"
              >
                {COMFYUI_EDITOR_DIRECT_LINK_LABEL}
              </a>
            </>
          )}
        </p>
      ) : null}
      {detail === null && editorNotice !== null ? (
        <div role="status" data-testid="comfyui-library-editor-notice" className="flex flex-col gap-1">
          <p className="m-0 text-xs">{editorNotice.text}</p>
          <a
            href={editorNotice.exportHref}
            download
            className="w-fit text-[11px] text-accent-ink underline-offset-2 hover:underline"
          >
            {COMFYUI_EDITOR_EXPORT_LABEL}
          </a>
        </div>
      ) : null}

      {loading ? (
        <p className="m-0 text-xs text-muted-foreground">{COMFYUI_LIBRARY_LOADING_LABEL}</p>
      ) : listError !== null ? (
        <p role="alert" className="text-xs text-destructive">
          {listError}
        </p>
      ) : isEmptyLibrary ? (
        <div data-testid="comfyui-library-empty" className="flex flex-col gap-1 py-10">
          <p className="m-0 text-xs font-medium">{COMFYUI_LIBRARY_EMPTY_TITLE}</p>
          <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_EMPTY_DESCRIPTION}</p>
        </div>
      ) : noMatch ? (
        <div data-testid="comfyui-library-no-match" className="flex flex-col gap-1 py-10">
          <p className="m-0 text-xs font-medium">{COMFYUI_LIBRARY_NO_MATCH_TITLE}</p>
          <p className="m-0 text-[11px] text-muted-foreground">{COMFYUI_LIBRARY_NO_MATCH_DESCRIPTION}</p>
        </div>
      ) : (
        <div
          data-testid="comfyui-library-rows"
          // UX-08（第 5.7 节）：1440 两列、更宽三列——宁可少露一张，也不要每张都难读。
          className="grid grid-cols-1 gap-3 lg:grid-cols-2 2xl:grid-cols-3"
        >
          {filter === "audio" ? renderAudioPlaceholder() : filtered.map(renderCard)}
          {filter === "all" && search.trim() === "" ? renderAudioPlaceholder() : null}
        </div>
      )}

      <ComfyUiWorkflowDetailSheet
        row={detail}
        profileState={detail === null ? undefined : profiles[detail.id]}
        modelStatus={modelStatus}
        environment={environment}
        notice={notice}
        error={error}
        editorNotice={editorNotice}
        // 面板级浮层（删除确认/编辑框/启动 ComfyUI）在屏时，抽屉别把点给浮层的那一击
        // 当成「点外面」（P-333/P-307 同一条）。
        suspendOutsideDismiss={deleting !== null || editing !== null || editorBlocked !== null}
        actions={{
          // 抽屉里的编辑/删除钮都是对话框的「打开前焦点」：关闭后还回它（P-331/P-333）。
          // Why 由抽屉把触发钮传进来（P-333），不读 document.activeElement：键盘/鼠标
          // 激活的落点在 jsdom 里不可复现，且 Safari 点击按钮不聚焦——显式 trigger 才准。
          onEdit: (row, trigger) => {
            overlayReturnFocusRef.current = trigger;
            setEditing(row);
          },
          onDelete: (row, trigger) => {
            overlayReturnFocusRef.current = trigger;
            setDeleting(row);
          },
          onOpenInComfyUi: (row, trigger) => {
            overlayReturnFocusRef.current = trigger;
            handleOpenInComfyUi(row);
          },
          exportHref: (row) => client.exportWorkflowUrl(row.id),
        }}
        onClose={() => setDetail(null)}
      />

      {editing !== null ? (
        <EditWorkflowDialog
          row={editing}
          client={client}
          onClose={() => setEditing(null)}
          onSaved={(next) => {
            replaceRow(next);
            setEditing(null);
          }}
          onFailed={(message) => reportError(message)}
          // Why（P-333 复测）：编辑框关闭（取消/保存）把焦点还回打开它的那一颗
          //（抽屉编辑钮／卡上「更多」）。确认删除后行已卸载，isConnected 闸会跳过。
          returnFocus={() => overlayReturnFocusRef.current}
        />
      ) : null}

      {deleting !== null ? (
        <PanelDialog
          title={COMFYUI_LIBRARY_DELETE_DIALOG_TITLE}
          testId="comfyui-library-delete-dialog"
          // Why：取消/点外关闭把焦点还回**打开它的那一件**（卡上「更多」／抽屉删除钮）。
          // 用 ref 读当前值：确认删除后那一件已随行/抽屉卸载，`DialogContent` 的
          // isConnected 闸会跳过抢焦点（见 `ui/dialog.tsx` 的 `DialogContent` isConnected 闸）。
          returnFocus={() => overlayReturnFocusRef.current}
          onClose={() => setDeleting(null)}
        >
          <div className="flex flex-col gap-3">
            <p className="m-0 text-xs text-muted-foreground">
              {comfyUiDeleteConfirmDescription(deleting.title)}
            </p>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={deletingBusy}
                onClick={() => setDeleting(null)}
              >
                {COMFYUI_LIBRARY_CANCEL_LABEL}
              </Button>
              <Button
                type="button"
                variant="destructive"
                size="sm"
                disabled={deletingBusy}
                data-testid="comfyui-library-delete-confirm"
                onClick={() => void handleDelete()}
              >
                {COMFYUI_LIBRARY_DELETE_CONFIRM_LABEL}
              </Button>
            </div>
          </div>
        </PanelDialog>
      ) : null}

      {editorBlocked !== null ? (
        <PanelDialog
          title={COMFYUI_EDITOR_NOT_RUNNING_TITLE}
          testId="comfyui-editor-blocked-dialog"
          returnFocus={() => overlayReturnFocusRef.current}
          onClose={() => setEditorBlocked(null)}
        >
          <div className="flex flex-col gap-3">
            <p className="m-0 text-xs text-muted-foreground">{COMFYUI_EDITOR_NOT_RUNNING_HINT}</p>
            {startingRuntime ? (
              <p role="status" className="m-0 text-xs" data-testid="comfyui-editor-starting">
                {COMFYUI_EDITOR_STARTING_LABEL}
              </p>
            ) : null}
            {runtimeError !== null ? (
              <p role="alert" className="m-0 text-xs text-destructive" data-testid="comfyui-editor-start-error">
                {runtimeError}
              </p>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
              {onStartRuntime === undefined ? null : (
                <Button
                  type="button"
                  size="sm"
                  disabled={startingRuntime}
                  data-testid="comfyui-editor-start-runtime"
                  onClick={() => void handleStartRuntime()}
                >
                  {COMFYUI_EDITOR_START_RUNTIME_LABEL}
                </Button>
              )}
              <a
                href={COMFYUI_EDITOR_ENV_HREF}
                className="inline-flex h-7 items-center rounded-sm border border-border bg-background px-2 text-xs hover:bg-secondary"
                data-testid="comfyui-editor-environment"
              >
                {COMFYUI_EDITOR_ENV_LABEL}
              </a>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="comfyui-editor-retry"
                onClick={() => {
                  const row = editorBlocked;
                  setEditorBlocked(null);
                  if (row !== null) handleOpenInComfyUi(row);
                }}
              >
                {COMFYUI_EDITOR_RETRY_LABEL}
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => setEditorBlocked(null)}
              >
                {COMFYUI_LIBRARY_CANCEL_LABEL}
              </Button>
            </div>
          </div>
        </PanelDialog>
      ) : null}
    </div>
  );
}

/** 面板内对话框的共用壳（形制照 `EntityLibraryPanel.tsx` 的 `PanelDialog` 同例）。
 *
 * ★ `modal={false}`：失败回话（role=alert）住在**面板正文**里，而 Radix 模态会把
 * 背景整块 `aria-hidden` —— 弹窗开着时那条回话对屏幕阅读器（与测试查询）不可见。
 * 非模态不夺焦点、不藏背景，正好让「弹窗不关、错误在正文里」这一格成立
 * （同 A6 的 `modal={false}` 同例）。
 */
function PanelDialog({
  title,
  onClose,
  testId,
  returnFocus,
  children,
}: {
  title: string;
  onClose: () => void;
  testId?: string;
  /** 关闭时焦点归还目标（透传 `DialogContent.returnFocus`，见 `ui/dialog.tsx` 的 `returnFocus` 实现）。 */
  returnFocus?: DialogReturnFocus;
  children: ReactNode;
}) {
  const contentRef = useRef<HTMLDivElement | null>(null);
  return (
    <Dialog open modal={false} onOpenChange={(next) => (!next ? onClose() : undefined)}>
      <DialogPortal>
        <DialogOverlay />
        <DialogContent
          ref={contentRef}
          className={`max-w-[420px] gap-3 ${PANEL_DIALOG_ABOVE_SHEET_CLASS}`}
          data-testid={testId}
          returnFocus={returnFocus}
          // Why（P-331 真机复测）：卡片菜单退场时，菜单项若被居中的确认框
          // 盖住，会收到 pointerleave → Radix 菜单的 `onItemLeave` 把焦点移回**正在
          // 退场**的菜单内容；非模态框把这一跳当成「焦点外出」，框 29ms 就自关。
          // 这一跳不是用户操作：只拦「焦点落进**退场中**的菜单内容」（`data-state=closed`）
          // 这一种——点外/Escape/键盘移到别处、以及点开另一个仍在场的菜单，都按原状
          // 关闭。菜单随后卸载会把焦点丢到 body，这里把它拉回框内（否则 Tab 一下就出框自关）。
          onFocusOutside={(event) => {
            const target = event.target;
            if (!(target instanceof Element)) return;
            if (target.closest(DROPDOWN_MENU_CONTENT_SELECTOR) === null) return;
            event.preventDefault();
            window.setTimeout(() => {
              const content = contentRef.current;
              if (content !== null && !content.contains(document.activeElement)) {
                content.focus();
              }
            }, 0);
          }}
        >
          <h2 className="m-0 text-sm font-medium">{title}</h2>
          {children}
        </DialogContent>
      </DialogPortal>
    </Dialog>
  );
}

function EditWorkflowDialog({
  row,
  client,
  onClose,
  onSaved,
  onFailed,
  returnFocus,
}: {
  row: ComfyUiWorkflowRow;
  client: ComfyUiLibraryClient;
  onClose: () => void;
  onSaved: (next: ComfyUiWorkflowRow) => void;
  onFailed: (message: string) => void;
  /** 关闭时焦点归还目标（透传 PanelDialog → DialogContent，见 `ui/dialog.tsx` 的 `returnFocus` 实现）。 */
  returnFocus?: DialogReturnFocus;
}) {
  const [draftName, setDraftName] = useState(row.title);
  // ★ 简介是**写而不读**：本仓清单/详情七格里没有 `short_desc`（A1 已裁「存而不出」）
  //   ⇒ 这里起点只能是空串。保存会把旧简介覆盖成本次输入——已记录在案。
  const [draftShortDesc, setDraftShortDesc] = useState("");
  const [saving, setSaving] = useState(false);

  const save = async () => {
    const displayName = draftName.trim();
    if (displayName === "" || saving) return;
    setSaving(true);
    try {
      const next = await client.setWorkflowMetadata(row.id, {
        displayName,
        shortDesc: draftShortDesc.trim(),
      });
      onSaved(next);
    } catch (error) {
      onFailed(comfyUiSaveFailedMessage(describeError(error)));
    } finally {
      setSaving(false);
    }
  };

  return (
    <PanelDialog
      title={COMFYUI_LIBRARY_EDIT_DIALOG_TITLE}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <div data-testid="comfyui-library-edit-dialog" className="flex flex-col gap-3">
        <p className="m-0 text-xs text-muted-foreground">{COMFYUI_LIBRARY_EDIT_DIALOG_DESCRIPTION}</p>
        <label className="flex flex-col gap-1 text-xs">
          {COMFYUI_LIBRARY_EDIT_NAME_LABEL}
          <input
            type="text"
            value={draftName}
            disabled={saving}
            maxLength={COMFYUI_LIBRARY_NAME_MAX_LENGTH}
            className="h-7 rounded-sm border border-border bg-background px-2 text-xs"
            data-testid="comfyui-library-edit-name"
            onChange={(event) => setDraftName(event.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs">
          {COMFYUI_LIBRARY_EDIT_SUMMARY_LABEL}
          <textarea
            value={draftShortDesc}
            rows={4}
            disabled={saving}
            maxLength={COMFYUI_LIBRARY_SUMMARY_MAX_LENGTH}
            placeholder={COMFYUI_LIBRARY_EDIT_SUMMARY_PLACEHOLDER}
            className="rounded-sm border border-border bg-background px-2 py-1 text-xs"
            data-testid="comfyui-library-edit-summary"
            onChange={(event) => setDraftShortDesc(event.target.value)}
          />
        </label>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" size="sm" disabled={saving} onClick={onClose}>
            {COMFYUI_LIBRARY_CANCEL_LABEL}
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={draftName.trim() === "" || saving}
            data-testid="comfyui-library-edit-save"
            onClick={() => void save()}
          >
            {COMFYUI_LIBRARY_SAVE_LABEL}
          </Button>
        </div>
      </div>
    </PanelDialog>
  );
}
