/** agent 聊天窗 —— **右侧边栏、按钮弹出**（不是整页）。
 *
 * ## 版式（版面计划·**Ant Design 定版式**）
 *
 * 版式依据＝Ant Design `Drawer` 的官方示例与 API（`antd demo Drawer basic-right` /
 * `antd demo Drawer size` / `antd demo Drawer render-in-current`；API 行：`placement` 默认
 * `right`、`size` 默认 **378px**、`mask` 默认 true 可关、`getContainer={false}` 可渲染在
 * 当前 DOM）。逐条落到本文件：
 *
 * | 面 | Ant Design 的口径 | 本文件 |
 * |---|---|---|
 * | 开合 | 受控 `open`＋`closable`；关闭钮位置可选 `start`/`end`（默认 start） | 受控 `Sheet open/onOpenChange`；关闭钮取 **`placement: 'end'`**（右上，与从右滑入同向），距边 16px |
 * | 宽度 | 默认 `378px`；小屏 `width="100%"`（官方移动端建议） | `≥576px → 378px`；`<576px → 100vw`（antd 栅格 sm=576） |
 * | 遮罩 | `mask` 默认 true，可关 | **关**（`mask={false}` 的等价）——聊天窗要和画布同时用 |
 * | 与画布 | `getContainer={false}` ⇒ 渲染在当前 DOM；示例容器 `position:relative; overflow:hidden` | `portal={false}` ＋ `absolute`，容器＝画布区（顶栏之下） |
 * | 头/身/脚 | 头固定、身滚动、`footer` 常驻底部 | 头 `h-14 px-6`／消息区 `overflow-y-auto`／输入区 `border-t px-6 py-4` |
 *
 * **为什么是 Drawer 这一型**（而不是常驻 Sider）：聊天是"喊一声就走"的辅助面，画布才是
 * 主工作区；Drawer 开合不改变画布布局（不挤压 ReactFlow 的坐标），关掉即回到全幅画布。
 * Ant Design 的 `Layout/Sider` 是**导航**（常驻、可折叠；`antd demo Layout side`／
 * `Layout responsive` 的 `breakpoint="lg" collapsedWidth="0"`），把聊天放进去会永久吃掉
 * 画布宽度。实现零件仍用本仓已落地的 shadcn `Sheet` / `Textarea` / `Button`（
 * antd 定版式、项目自带零件实现）。
 *
 * ## 形态与出处
 *
 * | 面 | 照谁 |
 * |---|---|
 * | 触发钮 | 画布右上角一颗常驻钮（与画布左上「文件」、右下「水印」同一排定位惯例） |
 * | 抽屉 | shadcn `Sheet`（`side="right"`，**非模态**：画布仍可点、可拖） |
 * | 输入框 | shadcn `Textarea`（多行；Enter 发送 / Shift+Enter 换行；**输入法合成中的 Enter 不发送**） |
 * | 消息 | 用户＝右对齐浅底气泡（`UserPromptBubble`，`const UserPromptBubble = reactExports.memo(...`；气泡类名 不变 `bg-foreground/5 px-3.5 py-2.5 rounded-xl`）；助手＝无泡正文（`TextMessage`，的 `text-body-15`） |
 * | 思考 | 折叠块（`ThinkingBlock`：Brain 图标＋「思考中/已思考」＋左侧细线） |
 * | 错误 | **产品话标题**＋原生 `<details>`「技术详情」（原始 content/码折叠；P-237）＋**手动**重试钮（`ErrorMessage` 一族；不自动重试） |
 * | 已停止 | Ban 图标＋「已停止」（`CancelledMessage`） |
 * | 文件 | Paperclip＋文件名（`FileAddedMessage`） |
 *
 * ## 消息型与入口（五型 / 六类行；照实记录，不假装全部现场可见）
 *
 * - `text`：用户发送 / `part_delta` 流式追加；
 * - `error`：网关 `error` 帧 / 本地发送失败；
 * - `cancelled`：首个取消终态帧（`session_cancelled` / `done`；P-241 前误写为“点停止”）；
 * - `thinking` / `file_added`：**模型与渲染都在**，但当前网关不推这两型
 *   （契约第 4 节只钉了 `part_delta` + `session_idle`，且两条都标「本仓不建」）⇒ 现场点不出来。
 *
 * ## 宽度与可达
 *
 * 抽屉 `w-full`（`<576px` 占满视口、不裁切）→ `min-[576px]:w-[378px]`（Ant Design 默认宽，
 * 常规窗口让出画布）。高度 `inset-y-0 h-full`（画布区内通高），消息区
 * `min-h-0 flex-1 overflow-y-auto`，输入区常驻底部。
 *
 * ## 非模态：点画布**不关**抽屉
 *
 * `modal={false}` ＋ 不画遮罩（`showOverlay={false}`）只是"画布可点"的一半；Radix 的
 * `DismissableLayer` 默认会在**外部 pointerdown** 时 dismiss ⇒ 点一下画布选节点，
 * 抽屉就没了。这里显式 `onInteractOutside` 阻止默认：关抽屉只有三条路——右上 ×、
 * 再点一次「助手」、Esc。Why：agent 的活儿就是"边说边改画布"，用户点画布是常态动作，
 * 不该被读成"关掉面板"。
 *
 * ## 两遍自查
 *
 * **第一遍·计划**：配色全部走既有 token（纸白 `--card`／墨 `--foreground`／灰发丝
 * `--border`／弱字 `--muted-foreground`；状态只在连接点与错误行用小面积 `--success`／
 * `--warning`／`--destructive`）——**本文件不新增任何色值**。字：Geist Sans，正文 13px／1.6，
 * 元信息 11–12px。版式＝「画布的一张边注」：一条发丝线分三段（头／消息／输入），
 * 消息体不上卡片、不叠投影；用户右对齐浅底泡（`UserPromptBubble`），助手无泡正文。
 * **第二遍·反默认**：砍掉两处 `·` 拼接的元信息串（`Enter 发送 · …`、`错误码 · 可重试`）
 * ——那是模板腔；改成整句白话。名字统一：入口钮与抽屉标题都叫「助手」（同一动作同一个词）。
 * 留下的一处记忆点＝思考块的左侧发丝线 ＋ 流式光标，其余保持安静。
 *
 * ## 本版不做（任务清单第 6 条）
 *
 * 多会话 tab、工具确认卡、模型/技能选择、附件 CDN、虚拟化。
 *
 * ## P-320 画布节点引用
 *
 * 形态（下发）：**A** 画布选中节点＝默认引用；**B** 输入框 `@` 唤起节点选择器精确追加；
 * 两者汇成同一个 `context.nodes`（id 去重、顺序稳定：选中在前、`@` 按正文出现顺序）；
 * **发送时拍快照**，不实时推。C 不做。
 *
 * 提及选择器挂在富文本提示词输入里；选中后把触发段换成 chip ＋空格，chip 的
 * 纯文本形态是 `@[<path>]`。本版输入框是纯 textarea（不是 Tiptap）⇒
 * 弹层用本仓 `components/ui/command.tsx`（cmdk）画，**键盘导航由本文件接管**（焦点必须
 * 留在 textarea 才不打断打字：cmdk 的 ↑↓/Enter 只有在它自己拿到焦点时才生效）。
 * 版式参考 Ant Design `Mentions`/`AutoComplete`（弹层贴输入框、单行候选、选中即回填），
 * 零件与配色仍走本仓 token。
 *
 * **两遍自查（P-320 返工）**：
 *
 * 1. **第一遍·计划**——引用是"画布边注"，不是彩色徽章：
 *    - 色：只用既有 token（纸白 `--popover`／墨 `--foreground`／发丝线 `--border`／
 *      弱字 `--muted-foreground`／胶囊底 `--secondary`；选中条用 `--ring`——见第二遍）。
 *    - 字：Geist Sans 一套；候选行 13px、类型尾注 11px、计数 11px。
 *    - 版式：弹层贴输入框上沿、与输入框同宽；候选行单行 44px（`h-11`：
 *      `group/row relative mx-2 flex h-11 w-[calc(100%_-_1rem)] items-center rounded-lg`），
 *      名字截断、类型靠右；
 *      chips 在输入框上方换行，名字最多 180px，计数是一句白话。
 *    - 原则：一条发丝线分三段，弹层是"同一张纸上的临时一页"，安静、只留一个橙信号。
 *
 * 2. **第二遍·反默认自检（相对第一遍改了什么 / 为什么）**：
 *    - `shadow-md` → `shadow-pop`：`shadow-md` 是 Tailwind 的通用档，本仓契约规定浮层
 *      只有 `--shadow-pop` 一个投影级（`ui/dialog` / `ui/dropdown-menu` / `ui/sheet`
 *      同款）——第一遍漏了这一格，第二遍按项目契约收回；
 *    - 原始节点类型（`image` / `text` / …）→ 中文标签（图片 / 文本 / …）：第一遍把内部
 *      枚举直接当成了界面文案；全窗其余文案是中文，类型尾注必须说人话（未知类型仍回退
 *      原值，不编造）；
 *    - 候选行 ~30px → 44px：第一遍的 `py-1.5` 低于 44px 触控下限，也比 `h-11` 矮；
 *      固定行高同时让 hover / 选中不改变布局（换选不位移）；
 *    - 键盘可达只做了 ↑↓/Enter：第一遍漏了"焦点离开 textarea 后弹层还挂着"（此时 Esc
 *      又被抽屉的 `onEscapeKeyDown` 拦下）；第二遍补 Tab / 失焦关闭，并把 textarea 在
 *      展开态接成 combobox（`aria-expanded` / `aria-controls` /
 *      `aria-activedescendant`），listbox 给中文名（cmdk 缺省是英文 "Suggestions"）；
 *    - 空态只有一句"没有匹配"：画布零节点时这句话是假的；第二遍拆成"画布上还没有可
 *      引用的节点"与"没有找到“<query>”"，并用 `role="status"` 让读屏播报；
 *    - 选中条 `--accent` → `--ring`：第一遍照搜索面用了 `--accent`（#f26a2e），核对
 *      它对选中底的对比只有 2.69:1，低于非文字图形 3:1 的下限；`theme.css` 自己写着
 *      这枚橙在亮底不达 3:1、亮版指示/焦点要走加深档 `--ring`（#d9551a）——第二遍
 *      按项目自己的规则换档，核对 3.51:1（底仍是 2px，不放大成色块）；
 *    - 横溢出：类型尾注加 `max-w-[40%] truncate`，chips 容器补 `role="group"` 并换行，
 *      弹层 `inset-x-0` 与输入框同宽；★ 真机量到**输入框自己**才是漏点——本仓跳过
 *      preflight ⇒ textarea 默认 `content-box`，`w-full` 算出的 329 只是**内容宽**，
 *      再加 `px-3`（24）与边框（2）后 border-box 是 355，整块面板因此多出 2px 横向
 *      滚动；补 `box-border`（＋ `max-w-full` 兜底）把它钉回父容器宽度。
 *      1024×700 与 1440×900 核对 `scrollWidth == clientWidth`（证据在交付回执）。
 * 3. **留下的记忆点**：一条 2px 橙左条是唯一彩色信号，其余保持纸白＋墨＋灰。
 *
 * ## 入口改造（GAIA 参照；「从入口开始就很丑」）
 *
 * 参照系＝GAIA UI（`theexperiencecompany/gaia-ui`，MIT；registry 已记录进
 * `components.json` 的 `@heygaia`）。**只取结构、不取皮肤**——GAIA 的件是
 * zinc 灰阶 + `#00bbff` 品牌蓝，整库搬入等于引入第二套主题（违反本仓契约），
 * 所以每一件都按本仓 token 重写，GAIA 给的是"怎么组织"，不是"什么颜色"：
 *
 * | 面 | GAIA 的件 | 本文件落地 | 行为不变 |
 * |---|---|---|---|
 * | 入口钮 | —（GAIA 无此件） | **圆形头像钮 48px**（用户终稿）：头像＝`/brand/chatbox-avatar.png`，可拖动、位置记在 `stardust.chat-launcher-position`，无可见文字、名字走 `aria-label="助手"` | 点开合、键盘可达（Enter/Space）照旧；拖≠点按 4px 阈值区分；**开面板即隐藏**（否则被抽屉压住半截） |
 * | 箱内顶部 | — | 品牌标（复用 `shell/BrandMark`，与顶栏/侧栏同源）；**不**与入口头像混用 | — |
 * | Composer 床 | `composer` | 床底 `--secondary`、卡档圆角 8px；聚焦环落床沿，textarea 自身去描边去环；床内上输入、下工具条（附加／模型／技能／发送）——四件同高 28px、同 ghost 底，技能是纯图标钮（不与其它件分家成描边方块） | Enter/Shift+Enter/输入法闸/`@` 选择器全照旧 |
 * | 助手角色区分 | `message-bubble` | 不搬 iMessage 气泡（橙蓝第二主题）；助手各行统一"头像 + 内容"（`AssistantRowShell`，头像＝同一张机器人图），用户仍右对齐浅底泡 | 六类行渲染与折叠行为照旧 |
 * | 忙碌信号 | `wave-spinner` | 三枚 `muted-foreground` 圆点 `animate-pulse` 相位错开（`WaveDots`），替代 LoaderCircle 转圈 | `role=status` 与文案照旧 |
 * | 空态 | `chat-demo` 的建议开场 | 只有身份标 + 一句诚实口径（回复模型未接入照实写）。**不放建议 chip**——没接线的动作点了尴尬 | — |
 * | 模型选择 | — | 四页签（语言→视频→图片→音频，中文全称）：语言模型进 `message.model`；媒体三类进 `selected_media_models`（网关拼 `<media_models>` 注入正文） | 各自一存储键 |
 * | 文件附加 | `composer` 的附件 | 真走 `POST /api/upload`，路径随帧 `attachments` 上送（网关拼 `<attachments>` 清单）；失败逐条出声 | 可删、可只发文件 |
 *
 * 两遍自查：第一遍计划如上；第二遍反默认——① 头像每行一颗（不是成组气泡），
 * 记忆点收敛到"一张脸"；② 空态不摆假动作；③ 忙碌信号不做转圈（转圈是系统腔，
 * 波形是应答感）；④ 模型弹层锚在整颗 composer 上方、与它同宽（第一版从按钮上方
 * 探出，真机截图里会盖住输入框正文）。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useStore } from "@xyflow/react";
import {
  AlertCircle,
  ArrowUp,
  Ban,
  Brain,
  Check,
  ChevronDown,
  ListTree,
  Paperclip,
  Square,
  Wrench,
} from "lucide-react";

import type { CanvasSocket } from "../canvas/canvasSocket";
import { resolveGatewayBaseUrl } from "../canvas/constants";
import { createGenerationTaskClient } from "../canvas/generationTaskApi";
import { Button } from "../components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "../components/ui/collapsible";
import {
  Command,
  CommandItem,
  CommandList,
} from "../components/ui/command";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "../components/ui/sheet";
import { Textarea } from "../components/ui/textarea";
import { cn } from "../lib/utils";
import type { ModelCatalogClient } from "../modelCatalog/modelCatalogApi";
import { BrandMark } from "../shell/BrandMark";
import { SkillPicker } from "./SkillPicker";
import { createSkillsClient } from "../skills/skillsApi";
import type { SkillsClient } from "../skills/skillsApi";
import { createUploadClient, type UploadClient } from "../upload/uploadApi";
import {
  findMentionTrigger,
  insertMentionAtTrigger,
  isReferenceEligible,
  readCanvasChatNode,
  resolveContextNodes,
  serializeMentionToken,
  toCanvasNodeAttachments,
  type CanvasChatNode,
  type CanvasNodeAttachment,
} from "./canvasChatContext";
import {
  CHAT_LOCAL_ERROR_SOCKET_NOT_OPEN,
  CHAT_MAX_CONTENT_LENGTH,
  CHAT_PENDING_REASON_AGENT_RUNNING,
  CHAT_TOOL_DEFAULT_TITLE,
  CHAT_TOOL_EMPTY_DETAIL,
  CHAT_TOOL_STATUS_COMPLETED,
  CHAT_TOOL_STATUS_ERROR,
  CHAT_TOOL_STATUS_PENDING,
  CHAT_TOOL_STATUS_RUNNING,
  type ChatFileAttachment,
  type ChatMessage,
} from "./chatMessages";
import {
  LAUNCHER_DRAG_THRESHOLD_PX,
  clampLauncherPosition,
  clampLauncherPositionToContainer,
  clearStoredLauncherPosition,
  readStoredLauncherPosition,
  storeLauncherPosition,
  type LauncherPosition,
} from "./chatLauncherPosition";
import {
  PROCESS_GROUP_ALL_DONE_TEXT,
  PROCESS_GROUP_DETAIL_CLOSE,
  PROCESS_GROUP_DETAIL_OPEN,
  PROCESS_GROUP_DETAIL_SEPARATOR,
  PROCESS_GROUP_RUNNING_PREFIX,
  PROCESS_STEP_UNIT,
  buildChatRows,
  summarizeProcessGroup,
} from "./chatProcessGroups";
import { toChatMessageModel } from "./chatModelPreference";
import {
  CHAT_MODEL_CATEGORIES,
  CHAT_MODEL_CATEGORY_LABELS,
  type ChatMediaModels,
  type ChatModelCategory,
} from "./chatModelPreference";
import { useAgentChat } from "./useAgentChat";
import {
  useChatModels,
  type ChatModelsState,
  type ChatWorkflowListClient,
} from "./useChatModels";

const CHAT_PANEL_ID = "agent-chat-panel";
/** 消息列表的滚动在消息区自己做。
 *
 * `absolute` 覆盖 Sheet 的 `fixed`：抽屉挂在画布容器里（`CanvasView` 的根是 `relative`），
 * 只占画布区、**不盖应用顶栏**（顶栏的搜索/账号是全局 chrome）。`portal={false}` 配套
 * ——等价于 Ant Design Drawer 的 `getContainer={false}`（`render-in-current` 示例）。
 * 宽度＝Ant Design `size` 默认 **378px**；`<576px`（antd 栅格 xs）占满视口——375px 下
 * 画布区只剩 ~150px（左侧导航吃掉大半），缩在容器里正文每行只有几个字。 */
const CHAT_SHEET_CLASS =
  "absolute w-full gap-0 border-l border-border p-0 max-[575px]:fixed max-[575px]:inset-0 max-[575px]:h-full min-[576px]:w-[378px] min-[576px]:max-w-full";
/** 距底多少像素内算"贴底"——只有贴底时才跟着流式内容自动滚。 */
const CHAT_AUTO_SCROLL_THRESHOLD_PX = 72;
/** Chat Box 助手头像资产（设计稿 chatbox_logo.png，
 *  橙色耳机机器人；按等比 512px 公开化）。助手行/欢迎区共用这一张；入口钮与
 *  面板头用的是品牌标 `BrandMark`，**不混用**。 */
const CHATBOX_AVATAR_SRC = "/brand/chatbox-avatar.png";
/** 入口钮的 CSS 缺省位（无存储值时用）——与画布左上「文件」同一排定位惯例。 */
const CHAT_LAUNCHER_DEFAULT_CLASS = "top-3 right-3";
/** 候选行 / chips 的节点类型 → 界面文案。**内部枚举不上屏**：画布节点的 `type`
 *  是 `image` / `text` / `table` 这类实现值，直接展示等于把代码词汇漏给用户。
 *  未记录的类型回退原值（插件节点先如实显示，不编一个假名字）。 */
const CANVAS_NODE_TYPE_LABELS: Readonly<Record<string, string>> = {
  text: "文本",
  image: "图片",
  video: "视频",
  audio: "音频",
  table: "表格",
  group: "组",
  sticker: "贴纸",
  placeholder: "占位",
};

function canvasNodeTypeLabel(type: string): string {
  return CANVAS_NODE_TYPE_LABELS[type] ?? type;
}

function fileNameFromPath(path: string): string {
  const normalized = path.replace(/\\/g, "/");
  const parts = normalized.split("/");
  return parts[parts.length - 1] ?? path;
}

/** 画布根节点锚——React Flow 12.11.6 自己渲染的 `[data-testid="rf__wrapper"]`
 *  （`@xyflow/react` 的 `GraphView` 根 `div`）。聊天窗用它判断"我是不是挂在真画布上"，
 *  理由见 `CanvasFlowNodesBridge` 的头注。 */
const REACT_FLOW_HOST_SELECTOR = '[data-testid="rf__wrapper"]';

/** `@` 选择器的状态。`start`/`end` 是**待替换区间**（`@` 与 query 都在内）。 */
interface MentionPickerState {
  open: boolean;
  query: string;
  start: number;
  end: number;
  activeIndex: number;
}

const CLOSED_MENTION_PICKER: MentionPickerState = {
  open: false,
  query: "",
  start: 0,
  end: 0,
  activeIndex: 0,
};

/** 从 React Flow 的 store 里读画布节点（真实画布路径）。
 *
 * Why 这个桥：画布选中态的唯一权威是 React Flow 的节点表（`CanvasView` 拿
 * `controller.nodes` 过滤 `selected`，那就是同一份），而 React Flow 的 store 上下文
 * **不对外暴露**；聊天窗在真实页面里就挂在 `<ReactFlowProvider>` 内侧
 * （`CanvasView` 的两处挂载点都在 provider 里），直接在 provider 内侧读最省一层。
 *
 * ⚠️ `useStore` 在 provider **外**会抛（`@xyflow/react` 12.11.6 的 `useStore`：
 * `if (store === null) throw`）——而聊天窗在单测与"画布读失败"态里也会单独渲染。
 * 所以由父级先探画布根节点存在才挂本桥；探不到＝没有画布可选，引用面为空
 * （不报错、不伪造节点）。
 */
function CanvasFlowNodesBridge({
  onChange,
}: {
  onChange: (nodes: CanvasChatNode[]) => void;
}) {
  const nodes = useStore((state) => state.nodes);
  useEffect(() => {
    onChange(nodes.map(readCanvasChatNode));
  }, [nodes, onChange]);
  return null;
}

/** 引用 chip（选中默认引用 ＋ `@` 追加）。只读展示：画布选中态由画布自己改，
 *  `@` 追加的标记由正文承担（删标记即取消引用，`onDirectReferencesRemoved` 同义）。 */
function ContextChip({
  node,
}: {
  node: { id: string; name: string; type: string };
}) {
  const typeLabel =
    node.type === "" ? "" : canvasNodeTypeLabel(node.type);
  return (
    <span
      data-testid="agent-chat-context-chip"
      data-node-id={node.id}
      // 名字被 `truncate` 截断时，hover 用 title 给出全名（不是第二个视觉标签）。
      title={node.name}
      className="inline-flex max-w-[180px] items-center gap-1 rounded-full bg-secondary px-2 py-0.5 text-[11px] leading-4 text-secondary-foreground"
    >
      <span className="truncate">{node.name}</span>
      {typeLabel !== "" && (
        <span className="max-w-[40%] shrink-0 truncate text-muted-foreground">
          {typeLabel}
        </span>
      )}
    </span>
  );
}

function ContextChipList({
  nodes,
  onRemove,
}: {
  nodes: readonly CanvasChatNode[];
  onRemove: (node: CanvasChatNode) => void;
}) {
  if (nodes.length === 0) return null;
  return (
    // `role="group"`：`aria-label` 在裸 div（generic role）上会被读屏忽略；
    // 计数用 polite live region，节点增删时报一句，不打断正在输入的内容。
    <div
      className="flex flex-wrap items-center gap-1.5"
      data-testid="agent-chat-context-chips"
      role="group"
      aria-label="引用的画布节点"
    >
      <span
        aria-live="polite"
        className="text-[11px] text-muted-foreground"
      >
        引用 {nodes.length} 个节点
      </span>
      {nodes.map((node) => (
        // UX-11：移除钮是 chip 的**兄弟**节点——chip 自身保持只读（P-320 契约：
        // 画布选中态与正文 `@` 标记分别承担增删），不往 chip 里塞控件。
        <span key={node.id} className="inline-flex items-center gap-0.5">
          <ContextChip node={node} />
          <button
            type="button"
            aria-label={`移除引用 ${node.name}`}
            data-testid="agent-chat-context-remove"
            className="shrink-0 cursor-pointer rounded-sm p-0.5 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            onClick={() => onRemove(node)}
          >
            <span aria-hidden="true" className="block text-[11px] leading-none">
              ×
            </span>
          </button>
        </span>
      ))}
    </div>
  );
}

/** 过程行（思考/工具步骤）的共用外观：一行摘要 + 左侧发丝线内容。
 *  与思考块样式同一套 token/字号，不新造第二套视觉（P-225）。
 *  `min-h-6`＝桌面 24px 触控档（不采用 ui-ux-pro-max 的 44px 触屏标准），
 *  让整行都是可点区，而不是只有 12px 文字那一条。 */
const PROCESS_TRIGGER_CLASS =
  "flex min-h-6 w-full cursor-pointer items-center gap-2 rounded-sm border-0 bg-transparent px-0 py-0.5 text-left text-[12px] text-muted-foreground transition-colors motion-reduce:transition-none hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const PROCESS_CONTENT_CLASS =
  "mt-1.5 border-l-2 border-border pl-3 text-[12px] leading-[1.55] break-words whitespace-pre-wrap text-muted-foreground";
/** 过程组展开后的步骤列：与单行详情同一条发丝线，表示“这些是同一段过程”。 */
const PROCESS_GROUP_CONTENT_CLASS =
  "mt-1.5 flex flex-col gap-1 border-l-2 border-border pl-3";
const PROCESS_GROUP_DETAIL_CLASS = "shrink-0 text-[11px] text-muted-foreground";
/** 失败分句：`--destructive` 深红。亮版在纸白底 6.08:1、暗版在 `--popover` 底约 6.5:1，
 *  两版都过正文 4.5:1 门槛（真机核对；暗版要等主题切换过渡结束再观测）。 */
const PROCESS_GROUP_FAILURE_CLASS = "shrink-0 text-[11px] text-destructive";
const REASONING_EMPTY_TEXT = "（无思考内容）";

/** 工具状态 → 中文短语（OpenCode ToolPart.state.status 的四个取值）。 */
const TOOL_STATUS_LABELS: Readonly<Record<string, string>> = {
  [CHAT_TOOL_STATUS_PENDING]: "等待中",
  [CHAT_TOOL_STATUS_RUNNING]: "运行中",
  [CHAT_TOOL_STATUS_COMPLETED]: "已完成",
  [CHAT_TOOL_STATUS_ERROR]: "失败",
};

/** 助手行头像：耳机机器人资产（`CHATBOX_AVATAR_SRC`），圆形裁外形——
 *  原图机器人完整居中方图，`object-cover` 只切四角黑底，不碰头部与耳机。
 *  24px＝桌面紧凑档（24px 触控，不采用 44px）。纯装饰：`aria-hidden`
 *  + `alt=""`，角色信息由行内容自身承担（读屏不需要每行多听一次"助手头像"）。 */
function AssistantAvatar() {
  return (
    <span
      aria-hidden="true"
      data-testid="agent-chat-assistant-avatar"
      className="mt-0.5 size-6 flex-none overflow-hidden rounded-full"
    >
      <img
        src={CHATBOX_AVATAR_SRC}
        alt=""
        draggable={false}
        className="size-full object-cover"
      />
    </span>
  );
}

/** 助手各型行（正文/思考/工具/错误/停止/文件）的统一外壳：左头像 + 内容列。
 *  Why：角色区分靠"每行同一颗墨圆头像"这一颗记忆点，不新造气泡配色（版式仍是
 *  「画布边注」：正文无泡）。用户行=右对齐浅底泡，两者并置时角色一眼可辨。 */
function AssistantRowShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-w-0 items-start gap-2">
      <AssistantAvatar />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

/** 忙碌波形点（GAIA `wave-spinner` 的三点波形按本仓 token 裁剪）：三枚 muted 圆点
 *  `animate-pulse` 相位错开成波，替代 LoaderCircle 转圈——转圈是"系统忙"的通用腔，
 *  波形是"正在想"的应答感。动效降级双保险：本文件 `motion-reduce:animate-none` +
 *  theme.css base 层的全掐规则。 */
const WAVE_DOT_STAGGER_MS = 160;

function WaveDots() {
  return (
    <span
      aria-hidden="true"
      data-testid="agent-chat-wave"
      className="inline-flex h-3.5 items-center gap-[3px]"
    >
      {[0, 1, 2].map((index) => (
        <span
          key={index}
          data-testid="agent-chat-wave-dot"
          className="size-1 animate-pulse rounded-full bg-muted-foreground motion-reduce:animate-none"
          style={{ animationDelay: `${index * WAVE_DOT_STAGGER_MS}ms` }}
        />
      ))}
    </span>
  );
}

function UserTextRow({ message }: { message: ChatMessage }) {
  const attachments = message.canvasNodeAttachments ?? [];
  const files = message.fileAttachments ?? [];
  return (
    <div className="flex flex-col items-end" data-testid="agent-chat-user-message">
      <div className="max-w-[85%] rounded-xl bg-foreground/5 px-3.5 py-2.5 text-[13px] leading-[1.55] break-words whitespace-pre-wrap text-foreground">
        {message.content}
        {/* 只有引用/文件、没有正文的那条（允许）：气泡里也要看得见，
            否则屏上是一条空泡。正文非空时引用已经以 `@[path]` 标记形态在正文里。 */}
        {files.length > 0 && (
          <span className="mt-1 flex flex-wrap justify-end gap-1.5" data-testid="agent-chat-user-files">
            {files.map((file) => (
              <span
                key={file.path}
                title={file.path}
                className="inline-flex max-w-[180px] items-center gap-1 rounded-full bg-secondary px-2 py-0.5 text-[11px] leading-4 text-secondary-foreground"
              >
                <Paperclip className="size-3 shrink-0" aria-hidden="true" />
                <span className="truncate">{file.name}</span>
              </span>
            ))}
          </span>
        )}
        {message.content === "" && attachments.length > 0 && (
          <span className="flex flex-wrap justify-end gap-1.5">
            {attachments.map((attachment) => (
              <ContextChip key={attachment.id} node={attachment} />
            ))}
          </span>
        )}
      </div>
    </div>
  );
}

function AssistantTextRow({ message }: { message: ChatMessage }) {
  return (
    <AssistantRowShell>
      <div
        className="min-w-0 text-[13px] leading-[1.6] break-words whitespace-pre-wrap text-foreground"
        data-testid="agent-chat-assistant-message"
        // 流式判定锚（契约 CB-3.2）：本版没有 Markdown 渲染层，用 data-streaming 表示"还在长"。
        data-streaming={message.streaming === true ? "true" : undefined}
      >
        {message.content === "" ? (
          <span className="text-muted-foreground italic">（无内容）</span>
        ) : (
          message.content
        )}
        {message.streaming === true && (
          // 流式光标：本版没有 Markdown 渲染层的流式态，
          // 这里用最小的可见信号——"还在长"这件事不能只靠文字变多来暗示。
          <span
            aria-hidden="true"
            className="ml-0.5 inline-block h-3.5 w-1 animate-pulse bg-foreground/60 align-middle motion-reduce:animate-none"
          />
        )}
      </div>
    </AssistantRowShell>
  );
}

/** 思考块本体（不含行外壳）：单独存在时为一行；在过程组里作为可展开的一步。 */
function ThinkingBlock({ message }: { message: ChatMessage }) {
  // P-225：默认**折叠**。展开是用户动作——不跟随 streaming/快照重渲染重置
  //（旧行为“流式展开、结束自动收起”正是“中间过程全展开”）。
  const [expanded, setExpanded] = useState(false);

  return (
    <Collapsible
      open={expanded}
      onOpenChange={setExpanded}
      className="min-w-0"
      data-testid="agent-chat-thinking"
    >
      <CollapsibleTrigger className={PROCESS_TRIGGER_CLASS}>
        <Brain className="size-4 shrink-0" aria-hidden="true" />
        <span className="min-w-0 truncate">
          {message.streaming === true ? "思考中…" : "已思考"}
        </span>
        <ChevronDown
          className={cn(
            "size-3.5 shrink-0 transition-transform duration-200 motion-reduce:transition-none",
            expanded ? "" : "-rotate-90",
          )}
          aria-hidden="true"
        />
      </CollapsibleTrigger>
      <CollapsibleContent className={PROCESS_CONTENT_CLASS}>
        {message.content === "" ? REASONING_EMPTY_TEXT : message.content}
      </CollapsibleContent>
    </Collapsible>
  );
}

function ThinkingRow({ message }: { message: ChatMessage }) {
  return (
    <AssistantRowShell>
      <ThinkingBlock message={message} />
    </AssistantRowShell>
  );
}

/** 工具步骤本体（不含行外壳）：默认折叠，只露一行摘要（工具名/状态）；详情点开才见。
 *  内容与状态来自 `tool` part 的快照，不在渲染层再加工。 */
function ToolStepBlock({ message }: { message: ChatMessage }) {
  const [expanded, setExpanded] = useState(false);
  const title = message.title ?? CHAT_TOOL_DEFAULT_TITLE;
  const statusLabel =
    message.toolStatus === undefined
      ? null
      : (TOOL_STATUS_LABELS[message.toolStatus] ?? message.toolStatus);

  return (
    <Collapsible
      open={expanded}
      onOpenChange={setExpanded}
      className="min-w-0"
      data-testid="agent-chat-tool-step"
    >
      <CollapsibleTrigger className={PROCESS_TRIGGER_CLASS}>
        <Wrench className="size-4 shrink-0" aria-hidden="true" />
        <span className="min-w-0 truncate">{title}</span>
        {statusLabel !== null && (
          <span
            className={cn(
              "shrink-0 text-[11px]",
              message.toolStatus === CHAT_TOOL_STATUS_ERROR
                ? "text-destructive"
                : "text-muted-foreground",
            )}
          >
            {statusLabel}
          </span>
        )}
        <ChevronDown
          className={cn(
            "size-3.5 shrink-0 transition-transform duration-200 motion-reduce:transition-none",
            expanded ? "" : "-rotate-90",
          )}
          aria-hidden="true"
        />
      </CollapsibleTrigger>
      <CollapsibleContent className={PROCESS_CONTENT_CLASS}>
        <pre className="m-0 font-mono text-[11px] leading-[1.5] break-words whitespace-pre-wrap">
          {message.content === "" ? CHAT_TOOL_EMPTY_DETAIL : message.content}
        </pre>
      </CollapsibleContent>
    </Collapsible>
  );
}

function ToolStepRow({ message }: { message: ChatMessage }) {
  return (
    <AssistantRowShell>
      <ToolStepBlock message={message} />
    </AssistantRowShell>
  );
}

/** 一行摘要里的分句；失败分句带图标 + 深红字（不只靠颜色）。 */
function ProcessGroupDetailPartView({
  text,
  tone,
  separatorBefore,
}: {
  text: string;
  tone: "muted" | "danger";
  separatorBefore: boolean;
}) {
  return (
    <span className="flex shrink-0 items-center gap-1">
      {separatorBefore && (
        <span className={PROCESS_GROUP_DETAIL_CLASS}>
          {PROCESS_GROUP_DETAIL_SEPARATOR}
        </span>
      )}
      {tone === "danger" && (
        <AlertCircle
          data-testid="agent-chat-process-group-failure"
          className="size-3.5 shrink-0 text-destructive"
          aria-hidden="true"
        />
      )}
      <span
        className={
          tone === "danger"
            ? PROCESS_GROUP_FAILURE_CLASS
            : PROCESS_GROUP_DETAIL_CLASS
        }
      >
        {text}
      </span>
    </span>
  );
}

/**
 * 一次回复里的过程步骤组（P-225）：收起态**只有一行摘要**，点开才逐条显示。
 *
 * Why 还要在组内保留每条步骤自己的折叠：摘要回答“做了几步/有没有失败”，
 * 单条步骤的详情（命令输出等）只在真想看时再展开——两层各答一个问题，不用一次铺满。
 */
export function ChatProcessGroupRow({
  messages,
}: {
  messages: readonly ChatMessage[];
}) {
  const [expanded, setExpanded] = useState(false);
  const summary = summarizeProcessGroup(messages);
  const allDone = summary.total > 0 && summary.completed === summary.total;
  const status =
    summary.failed > 0 ? "error" : summary.running > 0 ? "running" : "done";

  return (
    <AssistantRowShell>
      <Collapsible
        open={expanded}
        onOpenChange={setExpanded}
        className="min-w-0"
        data-testid="agent-chat-process-group"
        data-status={status}
      >
        <CollapsibleTrigger
          className={PROCESS_TRIGGER_CLASS}
          // 读屏拿到整句（含“失败 N”）；视觉上失败分句单独着色 + 图标。
          aria-label={summary.label}
        >
          <ListTree className="size-4 shrink-0" aria-hidden="true" />
          <span className="min-w-0 truncate">
            {summary.running > 0 && PROCESS_GROUP_RUNNING_PREFIX}
            {summary.total} {PROCESS_STEP_UNIT}
          </span>
          <span className="flex min-w-0 items-center">
            <span className={PROCESS_GROUP_DETAIL_CLASS}>
              {PROCESS_GROUP_DETAIL_OPEN}
            </span>
            {allDone ? (
              <span className={PROCESS_GROUP_DETAIL_CLASS}>
                {PROCESS_GROUP_ALL_DONE_TEXT}
              </span>
            ) : (
              summary.detailParts.map((part, index) => (
                <ProcessGroupDetailPartView
                  key={part.text}
                  text={part.text}
                  tone={part.tone}
                  separatorBefore={index > 0}
                />
              ))
            )}
            <span className={PROCESS_GROUP_DETAIL_CLASS}>
              {PROCESS_GROUP_DETAIL_CLOSE}
            </span>
          </span>
          <ChevronDown
            className={cn(
              "size-3.5 shrink-0 transition-transform duration-200 motion-reduce:transition-none",
              expanded ? "" : "-rotate-90",
            )}
            aria-hidden="true"
          />
        </CollapsibleTrigger>
        <CollapsibleContent className={PROCESS_GROUP_CONTENT_CLASS}>
          {messages.map((message) =>
            message.type === "thinking" ? (
              <ThinkingBlock key={message.id} message={message} />
            ) : (
              <ToolStepBlock key={message.id} message={message} />
            ),
          )}
        </CollapsibleContent>
      </Collapsible>
    </AssistantRowShell>
  );
}

const ERROR_TITLE_PROCESS_RETRYABLE = "消息没有处理完成，请重试";
const ERROR_TITLE_PROCESS_FINAL = "消息没有处理完，请稍后再试";
const ERROR_TITLE_SEND_FAILED = "消息没有发出去，请检查连接后重试";
const ERROR_TITLE_STOP_FAILED = "停止请求没有发出去，请检查连接后重试";
const CHAT_STOP_FAILED_PREFIX = "停止请求";
const ERROR_DETAILS_SUMMARY = "技术详情";

/**
 * 错误气泡的**产品话标题**（P-237）。
 *
 * 语义分格（不可混用）：网关已受理后的错误帧不能说“没发出去”，只有本地
 * socket 未建立/POST 失败才是发送失败；停止失败单独一格。原始 content/错误码
 * 一律收进下方 `<details>`，标题不重复码。
 */
function describeChatErrorTitle(message: ChatMessage): string {
  if (message.error?.error_code === CHAT_LOCAL_ERROR_SOCKET_NOT_OPEN) {
    return message.content.startsWith(CHAT_STOP_FAILED_PREFIX)
      ? ERROR_TITLE_STOP_FAILED
      : ERROR_TITLE_SEND_FAILED;
  }
  return message.error?.retryable === true
    ? ERROR_TITLE_PROCESS_RETRYABLE
    : ERROR_TITLE_PROCESS_FINAL;
}

function ErrorRow({
  message,
  connected,
  busy,
  onRetry,
}: {
  message: ChatMessage;
  connected: boolean;
  busy: boolean;
  onRetry: (
    text: string,
    attachments?: CanvasNodeAttachment[],
  ) => boolean;
}) {
  const error = message.error;
  const retryPayload = message.retryPayload ?? "";
  const retryAttachments = message.retryCanvasNodeAttachments;
  // 正文为空但有引用也算可重试（只有引用的那一发失败时，气泡上没有文字可再发）。
  const canRetry =
    error?.retryable === true &&
    (retryPayload !== "" || (retryAttachments?.length ?? 0) > 0);
  const title = describeChatErrorTitle(message);
  const errorCode = error?.error_code ?? "UNKNOWN_ERROR";

  return (
    <AssistantRowShell>
      <div
        role="alert"
        data-testid="agent-chat-error"
        className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-[12px] leading-[1.5] text-destructive"
      >
        <p
          data-testid="agent-chat-error-title"
          className="m-0 flex items-center gap-1.5 font-medium"
        >
          <AlertCircle className="size-3.5 shrink-0" aria-hidden="true" />
          {title}
        </p>
        {/* 原生 details/summary：键盘可达；技术原始内容与码只在展开后呈现。 */}
        <details
          data-testid="agent-chat-error-details"
          className="mt-1 text-[11px] leading-[1.5] text-foreground"
        >
          <summary className="cursor-pointer select-none rounded-sm font-medium text-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50">
            {ERROR_DETAILS_SUMMARY}
          </summary>
          <div className="mt-1 flex flex-col gap-1 border-l-2 border-destructive/30 pl-2">
            {message.content !== "" && (
              <p className="m-0 break-words whitespace-pre-wrap">{message.content}</p>
            )}
            <p className="m-0">
              错误码 <code className="font-mono text-foreground">{errorCode}</code>
            </p>
            <p className="m-0">
              {error?.retryable === true ? "可重试（不会自动重试）" : "不可重试"}
            </p>
          </div>
        </details>
        {canRetry && (
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="mt-2"
            disabled={busy || !connected}
            // 有引用快照才带第二参（无引用时调用形状与旧契约一致）。
            onClick={() =>
              retryAttachments !== undefined && retryAttachments.length > 0
                ? onRetry(retryPayload, retryAttachments)
                : onRetry(retryPayload)
            }
          >
            重试
          </Button>
        )}
      </div>
    </AssistantRowShell>
  );
}

function CancelledRow() {
  return (
    <AssistantRowShell>
      <div
        className="flex items-center gap-2 text-[12px] text-muted-foreground"
        data-testid="agent-chat-cancelled"
      >
        <Ban className="size-4 shrink-0" aria-hidden="true" />
        已停止
      </div>
    </AssistantRowShell>
  );
}

function FileAddedRow({ message }: { message: ChatMessage }) {
  const fileName = fileNameFromPath(message.content);
  return (
    <AssistantRowShell>
      <div
        className="flex items-center gap-2 text-[12px] text-muted-foreground"
        data-testid="agent-chat-file-added"
      >
        <Paperclip className="size-4 shrink-0" aria-hidden="true" />
        <span className="min-w-0 truncate">{fileName === "" ? "文件" : fileName}</span>
      </div>
    </AssistantRowShell>
  );
}

export interface ChatMessageRowProps {
  message: ChatMessage;
  connected: boolean;
  busy: boolean;
  onRetry: (
    text: string,
    attachments?: CanvasNodeAttachment[],
  ) => boolean;
}

/** 一条消息 → 对应的行。**导出是给测试面用的**：`thinking` / `file_added` 当前没有
 *  网关帧入口（契约第 4 节只钉了 `part_delta` / `session_idle`），只能直接构造 `ChatMessage`
 *  来验渲染；不导出的话这两型只有"读代码"一种验法。 */
export function ChatMessageRow({
  message,
  connected,
  busy,
  onRetry,
}: ChatMessageRowProps) {
  switch (message.type) {
    case "text":
      return message.role === "user" ? (
        <UserTextRow message={message} />
      ) : (
        <AssistantTextRow message={message} />
      );
    case "thinking":
      return <ThinkingRow message={message} />;
    case "tool_step":
      return <ToolStepRow message={message} />;
    case "error":
      return (
        <ErrorRow
          message={message}
          connected={connected}
          busy={busy}
          onRetry={onRetry}
        />
      );
    case "cancelled":
      return <CancelledRow />;
    case "file_added":
      return <FileAddedRow message={message} />;
    default:
      return null;
  }
}

export interface ChatMessageListProps {
  messages: readonly ChatMessage[];
  connected: boolean;
  busy: boolean;
  onRetry: (
    text: string,
    attachments?: CanvasNodeAttachment[],
  ) => boolean;
}

/** 消息列表 → 行。**连续 ≥2 条过程行**在这里收成一层摘要（P-225）；
 *  其余消息直接交给 `ChatMessageRow`。列表顺序＝消息到达顺序，正文不因分组改位。 */
export function ChatMessageList({
  messages,
  connected,
  busy,
  onRetry,
}: ChatMessageListProps) {
  const rows = buildChatRows(messages);
  return (
    <>
      {rows.map((row) =>
        row.kind === "process-group" ? (
          <ChatProcessGroupRow key={row.id} messages={row.messages} />
        ) : (
          <ChatMessageRow
            key={row.message.id}
            message={row.message}
            connected={connected}
            busy={busy}
            onRetry={onRetry}
          />
        ),
      )}
    </>
  );
}

function BusyTip({ reasons }: { reasons: string[] }) {
  const running = reasons.includes(CHAT_PENDING_REASON_AGENT_RUNNING);
  return (
    <div
      role="status"
      className="flex items-center gap-2 text-[12px] text-muted-foreground"
      data-testid="agent-chat-busy"
    >
      <WaveDots />
      {running ? "助手正在处理…" : "正在发送…"}
    </div>
  );
}

/** 空态（打开助手的第一屏）：身份标（机器人头像）+ 一句口径 + 真实示例。
 *  UX-11（第 5.4 节）：示例必须是**真能发出去的句子**——点击只帮用户把话
 *  填进输入框（还能改），不替用户发、也不造假动作。示例按当前上下文过滤：选了文本卡
 *  才给「总结选中的文本」，选了图片卡才给图片改写提示。
 *  Why 与「不放建议 chip」不冲突：那次反对的是**没接线的动作**，这里的示例
 *  走的是普通发送路径（填字→发送），点下去一定有效。 */
function EmptyState({
  suggestions,
  onPickSuggestion,
}: {
  suggestions: readonly string[];
  onPickSuggestion: (text: string) => void;
}) {
  return (
    <div
      className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center"
      data-testid="agent-chat-empty"
    >
      <span
        aria-hidden="true"
        className="size-10 flex-none overflow-hidden rounded-full"
      >
        <img
          src={CHATBOX_AVATAR_SRC}
          alt=""
          draggable={false}
          className="size-full object-cover"
        />
      </span>
      <div className="flex flex-col gap-1">
        <p className="m-0 text-[13px] text-foreground">和画布助手说点什么</p>
        {/* 只说**现在真能做**的事。以前这里写死"回复模型还没有接入"——模型选择做出来
            之后那句话就自相矛盾了；真有没有脑由网关的 pending_brain 提示在发送后如实说
            （见 `CHAT_PENDING_BRAIN_NOTICE`），空态不替它下结论。 */}
        <p className="m-0 text-[11px] leading-relaxed text-muted-foreground">
          用哪类模型、带哪些文件，都在下面选好再发。
        </p>
      </div>
      {suggestions.length > 0 && (
        <div
          className="mt-1 flex max-w-[280px] flex-wrap items-center justify-center gap-1.5"
          role="group"
          aria-label="示例问法"
        >
          {suggestions.map((text) => (
            <button
              key={text}
              type="button"
              data-testid="agent-chat-suggestion"
              className="max-w-full cursor-pointer truncate rounded-full border border-border bg-transparent px-2.5 py-1 text-[11px] leading-4 text-muted-foreground transition-colors hover:border-foreground/40 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              onClick={() => onPickSuggestion(text)}
            >
              {text}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** UX-11：按当前引用节点的类型挑 2–3 条真实示例（无上下文时只给通用两条）。 */
function suggestExamples(
  nodes: readonly CanvasChatNode[],
): readonly string[] {
  const hasText = nodes.some((node) => node.type === "text");
  const hasImage = nodes.some((node) => node.type === "image");
  const hasVideo = nodes.some((node) => node.type === "video");
  const examples: string[] = [];
  if (hasText) examples.push("总结选中的文本");
  if (hasImage) examples.push("根据这张图片写一条改写提示词");
  if (hasVideo) examples.push("根据这个视频写一条分镜提示词");
  examples.push("你能帮我做什么？");
  examples.push("帮我想三个视频选题");
  return examples.slice(0, 3);
}

/** 媒体三类的当前选中：只带真选过的（没选＝不带这个键，网关也就不注入那一段）。 */
function currentMediaModels(models: ChatModelsState): ChatMediaModels | null {
  const image = models.groups.image.currentId ?? undefined;
  const video = models.groups.video.currentId ?? undefined;
  const audio = models.groups.audio.currentId ?? undefined;
  if (image === undefined && video === undefined && audio === undefined) {
    return null;
  }
  return {
    ...(image !== undefined ? { image } : {}),
    ...(video !== undefined ? { video } : {}),
    ...(audio !== undefined ? { audio } : {}),
  };
}

/** 模型选择（四类各一页签，中文全称，选得中就用得上）。
 *
 * 数据只来自真实来源（`useChatModels`；两源按类目分工，P-405）：
 * - 语言/音频 → `GET /api/models` 的 `textModels` / `audioModels`；
 * - 图片/视频 → `GET /api/canvas/workflows`，按画布卡片表过滤（本地真能跑的才列）。
 * - 每页列真条目（名字 + provider），页头显示条数；
 * - **某一页没有模型**：该页自己如实说（空表/失败两句分开），不画空壳、不编条目；
 *   图片/视频的失败态给「重试」（可执行），不冒充"还没有模型"；
 * - 语言模型 → `message.model`（网关转脑）；图片/视频/音频 → `selected_media_models`
 *   （网关拼 `<media_models>` 清单注入正文，agent 调生成工具时按它选）。
 *
 * 页签顺序＝语言→视频→图片→音频；字用中文全称、不简写、不截断。
 */
function ModelPicker({
  models,
  open,
  onOpenChange,
  activeCategory,
}: {
  models: ChatModelsState;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  activeCategory: ChatModelCategory;
}) {
  const language = models.groups.language;
  const current =
    language.options.find((option) => option.id === language.currentId) ?? null;
  const totalOptions = CHAT_MODEL_CATEGORIES.reduce(
    (sum, category) => sum + models.groups[category].options.length,
    0,
  );

  if (totalOptions === 0) {
    // 拉取中不抢先报错；失败或四表皆空都给同一颗出口（不画空下拉）。
    return (
      <Button
        type="button"
        variant="ghost"
        size="sm"
        data-testid="agent-chat-model-empty"
        title={models.error ?? "模型台里还没有可用的模型"}
        onClick={() => {
          window.location.hash = "#/models";
        }}
      >
        {models.loading ? "读取模型…" : "去模型台配模型"}
      </Button>
    );
  }

  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      // 与同排的回形针/技能钮同高（h-7＝28px），三种钮同属一条工具条。
      className="h-7 max-w-[190px] px-2"
      data-testid="agent-chat-model-trigger"
      aria-haspopup="dialog"
      aria-expanded={open}
      title={current === null ? "选择模型" : `${current.provider} / ${current.label}`}
      onClick={() => onOpenChange(!open)}
    >
      <span className="truncate">{current?.label ?? "选择模型"}</span>
      <ChevronDown className="size-3 shrink-0" aria-hidden="true" />
      {/* 选中页签的类目名做尾注：一个钮要看得出"现在改的是哪一类"。 */}
      <span className="shrink-0 text-[11px] text-muted-foreground">
        {CHAT_MODEL_CATEGORY_LABELS[activeCategory]}
      </span>
    </Button>
  );
}

/** UX-11（第 5.4 节）：每个类目一句「这一格模型用在哪」——用户看得懂的能力说明，
 *  不靠 provider 代号（alpha/gamma/omega）当主信息。 */
const CHAT_MODEL_CAPABILITY_COPY: Readonly<Record<ChatModelCategory, string>> = {
  language: "用于本轮对话回复",
  video: "用于本轮视频生成调用",
  image: "用于本轮图片生成调用",
  audio: "用于本轮音频合成调用",
};

/** 四个子页面卡的弹层（锚在 composer 上方、与 composer 同宽：不盖住输入框内容以外的东西）。 */
function ModelPanel({
  models,
  activeCategory,
  onActiveCategoryChange,
  onPick,
}: {
  models: ChatModelsState;
  activeCategory: ChatModelCategory;
  onActiveCategoryChange: (category: ChatModelCategory) => void;
  onPick: (category: ChatModelCategory, modelId: string) => void;
}) {
  const group = models.groups[activeCategory];
  // 图片/视频的数据源是本地工作流清单（P-405）：空/失败的说法与目录两组不同。
  const isMediaCategory =
    activeCategory === "image" || activeCategory === "video";
  const categoryError = models.categoryErrors[activeCategory];
  return (
    <div
      // 宽 380（360–400）：能舒服放下"模型名 ＋ provider"；贴右沿向左展开，
      // 抽屉内宽只有 ~330，多出的部分落在画布上方，不裁字。
      className="absolute right-0 bottom-full z-30 mb-2 w-[min(380px,calc(100vw-2rem))] overflow-hidden rounded-lg border border-border bg-popover shadow-pop"
      data-testid="agent-chat-model-popover"
    >
      {/* 四个**可见分段卡**（不是一排小字开关）：每格带描边、选中态是墨块
          （本仓「黑＝活跃态」语法），12px 字、py 加高，一眼看出是四页。 */}
      <div
        className="grid grid-cols-4 gap-1.5 border-b border-border p-2"
        role="tablist"
        aria-label="模型分类"
      >
        {CHAT_MODEL_CATEGORIES.map((category) => (
          <button
            key={category}
            type="button"
            role="tab"
            id={`chat-model-tab-${category}`}
            aria-selected={category === activeCategory}
            aria-controls={`chat-model-panel-${category}`}
            data-testid={`agent-chat-model-tab-${category}`}
            // 页签不用 `truncate`：中文全称必须完整（用户钉死），宁可挤也不截字。
            className={cn(
              "cursor-pointer rounded-md border px-1 py-2 text-[12px] leading-tight whitespace-nowrap transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              category === activeCategory
                ? "border-foreground bg-foreground text-card"
                : "border-border bg-transparent text-muted-foreground hover:border-foreground/40 hover:text-foreground",
            )}
            onClick={() => onActiveCategoryChange(category)}
          >
            {CHAT_MODEL_CATEGORY_LABELS[category]}
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id={`chat-model-panel-${activeCategory}`}
        aria-labelledby={`chat-model-tab-${activeCategory}`}
        data-testid={`agent-chat-model-panel-${activeCategory}`}
        // ★ `key` 绑类目：不加的话切页签时 React 按子节点 key 复用旧行——目录里
        //   同类 id 会在不同表里重名（如 `gamma/gamma` 同时出现在语言与视频表），
        //   复用后旧行残留，核对"标题 19 个、实际 21 行"。换 key 强制整棵子树重建。
        key={activeCategory}
        className="max-h-[320px] overflow-y-auto p-1.5"
      >
        <p
          className="m-0 px-1.5 pt-1.5 text-[12px] font-medium text-foreground"
          data-testid="agent-chat-model-panel-title"
        >
          {group.options.length > 0
            ? `${CHAT_MODEL_CATEGORY_LABELS[activeCategory]} · ${group.options.length} 个`
            : CHAT_MODEL_CATEGORY_LABELS[activeCategory]}
        </p>
        {/* UX-11：能力句讲清这一格模型用在哪（比 provider 代号可读）。 */}
        <p
          className="m-0 px-1.5 pb-1.5 text-[11px] leading-4 text-muted-foreground"
          data-testid="agent-chat-model-capability"
        >
          {CHAT_MODEL_CAPABILITY_COPY[activeCategory]}
        </p>
        {group.options.length === 0 ? (
          models.loading ? (
            <p
              className="m-0 px-1.5 py-2 text-[12px] leading-relaxed text-muted-foreground"
              data-testid="agent-chat-model-panel-empty"
            >
              正在读取目录…
            </p>
          ) : categoryError !== null && isMediaCategory ? (
            /* 失败＝可执行错误（P-405）：不能写成"还没有图片模型"——用户会以为
               本地确实没装，实际只是清单这一发没读到。给一句产品话 + 真重试。 */
            <div
              role="alert"
              className="flex flex-col items-start gap-2 px-1.5 py-2"
              data-testid="agent-chat-model-panel-error"
              title={categoryError}
            >
              <p className="m-0 text-[12px] leading-relaxed text-destructive">
                本地工作流清单读取失败。
              </p>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-testid="agent-chat-model-retry"
                onClick={models.retry}
              >
                重试
              </Button>
            </div>
          ) : (
            <p
              className="m-0 px-1.5 py-2 text-[12px] leading-relaxed text-muted-foreground"
              data-testid="agent-chat-model-panel-empty"
            >
              {categoryError !== null
                ? "目录读取失败，暂时列不出模型。"
                : isMediaCategory
                  ? `本地还没有可用的${CHAT_MODEL_CATEGORY_LABELS[activeCategory]}。`
                  : `目录里还没有${CHAT_MODEL_CATEGORY_LABELS[activeCategory]}。`}
            </p>
          )
        ) : (
          group.options.map((option, index) => (
            <button
              // 目录里同一 id 可能重复（同模型两个显示名）⇒ 用「id＋序号」做 key，
              // 否则 React 会因重复 key 少渲染/错渲染。
              key={`${option.id}#${index}`}
              type="button"
              role="option"
              aria-selected={option.id === group.currentId}
              // UX-11：当前项给**看得见的勾选**（不只靠底色/粗体），机检也有锚点。
              data-current={option.id === group.currentId ? "true" : "false"}
              data-testid="agent-chat-model-option"
              data-model-id={option.id}
              className={cn(
                "flex w-full cursor-pointer items-center justify-between gap-3 rounded-md border-0 bg-transparent px-2 py-2 text-left text-[13px] text-foreground hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                option.id === group.currentId && "bg-muted",
              )}
              onClick={() => onPick(activeCategory, option.id)}
            >
              <span className="min-w-0 truncate">{option.label}</span>
              <span className="flex shrink-0 items-center gap-2">
                {option.provider !== "" && (
                  <span className="text-[11px] text-muted-foreground">
                    {option.provider}
                  </span>
                )}
                {option.id === group.currentId && (
                  <Check
                    aria-hidden="true"
                    data-testid="agent-chat-model-check"
                    className="size-3.5 text-foreground"
                  />
                )}
              </span>
            </button>
          ))
        )}
      </div>
    </div>
  );
}

function FileChip({
  file,
  onRemove,
}: {
  file: ChatFileAttachment;
  onRemove: () => void;
}) {
  return (
    <span
      data-testid="agent-chat-file-chip"
      className="inline-flex max-w-[220px] items-center gap-1 rounded-full bg-secondary/70 px-2 py-0.5 text-[11px] leading-4 text-secondary-foreground"
    >
      <Paperclip className="size-3 shrink-0" aria-hidden="true" />
      <span className="truncate" title={file.path}>
        {file.name}
      </span>
      <button
        type="button"
        aria-label={`移除 ${file.name}`}
        className="shrink-0 cursor-pointer rounded-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        onClick={onRemove}
      >
        ×
      </button>
    </span>
  );
}

export function AgentChatSidebar({
  socket,
  canvasNodes,
  modelCatalogClient,
  workflowClient: injectedWorkflowClient,
  uploadClient: injectedUploadClient,
  skillsClient: injectedSkillsClient,
}: {
  socket: CanvasSocket;
  /** 注入面：画布节点（React Flow 节点投影或测试假件）。缺省＝自己从 React Flow
   *  store 读（真实画布路径，见 `CanvasFlowNodesBridge`）。 */
  canvasNodes?: readonly CanvasChatNode[];
  /** 注入面：模型目录客户端（测试给替身；缺省走 `GET /api/models` 真链）。 */
  modelCatalogClient?: ModelCatalogClient;
  /** 注入面：本地工作流清单客户端（测试给替身；缺省走 `GET /api/canvas/workflows` 真链）。
   *  P-405：图片/视频两组的数据源。 */
  workflowClient?: ChatWorkflowListClient;
  /** 注入面：上传客户端（测试给替身；缺省走 `POST /api/upload` 真链）。 */
  uploadClient?: UploadClient;
  /** 注入面：技能客户端（测试给替身；缺省走 `GET /api/skills` 真链）。 */
  skillsClient?: SkillsClient;
}) {
  const [open, setOpen] = useState(false);
  const chat = useAgentChat(socket);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickToBottomRef = useRef(true);
  const composingRef = useRef(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  /** `@` 选中后要落回的光标位置（插入走 React 状态、光标得等重渲染后再设）。 */
  const pendingCaretRef = useRef<number | null>(null);

  // ── 入口钮拖动：位置从本机存储读回；null＝用 CSS 缺省位。
  // UX-01：读回原值先上状态；挂载后与容器 resize 时再按当前容器夹取
  //（窗口缩小后 stored 位置可能跑到视口外，核对 `x=2294, y=893` 完全不可见）。
  const launcherRef = useRef<HTMLButtonElement>(null);
  const [launcherPosition, setLauncherPosition] = useState<LauncherPosition | null>(
    () => readStoredLauncherPosition(),
  );
  /** 进行中的拖拽：起点client坐标 + 按钮相对定位容器的原点。 */
  const launcherDragRef = useRef<{
    readonly pointerId: number;
    readonly startX: number;
    readonly startY: number;
    readonly originLeft: number;
    readonly originTop: number;
    moved: boolean;
  } | null>(null);
  /** 最新落点（pointermove 每帧写；pointerup 用它落盘——state 闭包可能晚一帧）。 */
  const launcherPositionRef = useRef<LauncherPosition | null>(null);
  /** 拖拽尾巴上的那次 click 必须吞掉：否则松手就开/关面板（拖≠点）。 */
  const suppressLauncherClickRef = useRef(false);
  /** ★ P-308 挂载：技能客户端**只建一次**（每次渲染新建会让面板 useEffect 依赖反复重拉清单，
   *  与 `SkillsPage` 同源：`createSkillsClient({ baseUrl: resolveGatewayBaseUrl() })`）。 */  const [lazySkillsClient] = useState(() =>
    injectedSkillsClient ?? createSkillsClient({ baseUrl: resolveGatewayBaseUrl() }),
  );
  const skillsClient = injectedSkillsClient ?? lazySkillsClient;
  /** ★ 上传客户端与模型目录客户端同样**只建一次**（理由同上）。 */
  const [lazyUploadClient] = useState(() =>
    injectedUploadClient ??
    createUploadClient({ baseUrl: resolveGatewayBaseUrl() }),
  );
  const uploadClient = injectedUploadClient ?? lazyUploadClient;
  /** ★ P-405：本地工作流清单客户端同样**只建一次**（图片/视频两组的数据源）。 */
  const [lazyWorkflowClient] = useState<ChatWorkflowListClient>(() =>
    injectedWorkflowClient ??
    createGenerationTaskClient({ baseUrl: resolveGatewayBaseUrl() }),
  );
  const workflowClient = injectedWorkflowClient ?? lazyWorkflowClient;
  const chatModels = useChatModels(modelCatalogClient, workflowClient);
  /** 模型弹层开合与当前页签（锚在 composer 上方，故状态提到 composer 这一层）。 */
  const [modelPanelOpen, setModelPanelOpen] = useState(false);
  const [modelCategory, setModelCategory] = useState<ChatModelCategory>("language");
  const composerRef = useRef<HTMLDivElement>(null);

  // 点 composer 外面 / 按 Esc ⇒ 收起模型弹层（与 `@` 选择器同一条可达要求）。
  useEffect(() => {
    if (!modelPanelOpen) return;
    const handlePointerDown = (event: MouseEvent): void => {
      if (composerRef.current?.contains(event.target as Node)) return;
      setModelPanelOpen(false);
    };
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") setModelPanelOpen(false);
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [modelPanelOpen]);
  /** 这一条消息要带的文件（已真上传；发送时拍快照）。 */
  const [attachedFiles, setAttachedFiles] = useState<ChatFileAttachment[]>([]);
  const [fileError, setFileError] = useState<string | null>(null);
  /** 本轮**强制指定**的技能（chip 为准；正文里的 `/{name}` 只是可见痕迹）。 */
  const [selectedSkills, setSelectedSkills] = useState<string[]>([]);
  /** 正在上传的文件名（人话提示用；空＝没有在传）。 */
  const [uploadingNames, setUploadingNames] = useState<string[]>([]);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // ── P-320：画布节点来源（注入优先；否则从 React Flow store 读，探到画布根才挂桥）
  const [flowNodes, setFlowNodes] = useState<CanvasChatNode[]>([]);
  const [flowHostReady, setFlowHostReady] = useState(false);
  useEffect(() => {
    setFlowHostReady(document.querySelector(REACT_FLOW_HOST_SELECTOR) !== null);
  }, []);
  const nodeSource = canvasNodes ?? flowNodes;
  const referenceNodes = useMemo(
    () => nodeSource.filter(isReferenceEligible),
    [nodeSource],
  );
  /** UX-11：本轮**显式排除**的引用节点（用户点 chip 旁的 × 移除）。
   *  Why 用独立集合而不是改画布选中：画布选中态归画布自己（P-320 契约），
   *  聊天这边只决定"这一轮带不带它"。发送成功后清空（移除只对本轮生效）。 */
  const [excludedContextIds, setExcludedContextIds] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  /** A 选中 ＋ B `@` 标记汇成的同一个 `context.nodes`（id 去重、顺序稳定）。 */
  const contextNodes = useMemo(
    () =>
      resolveContextNodes(nodeSource, chat.input).filter(
        (node) => !excludedContextIds.has(node.id),
      ),
    [nodeSource, chat.input, excludedContextIds],
  );

  /** UX-11：移除一个引用节点——正文里有 `@[path]` 标记就一并删掉，再记入排除集。
   *  Why 删标记：否则下一帧重算 `resolveContextNodes` 又把它从正文带回来。 */
  const handleRemoveContextNode = (node: CanvasChatNode): void => {
    if (node.path !== undefined && node.path !== "") {
      const token = serializeMentionToken(node.path);
      if (token !== "" && chat.input.includes(token)) {
        // 连同标记后的一个空格一起收掉（插入时就是 `token + ' '`）。
        const nextInput = chat.input
          .split(`${token} `)
          .join("")
          .split(token)
          .join("");
        chat.setInput(nextInput);
      }
    }
    setExcludedContextIds((previous) => {
      const next = new Set(previous);
      next.add(node.id);
      return next;
    });
  };

  /** 空态示例：按当前引用节点类型过滤（UX-11）。 */
  const emptySuggestions = useMemo(
    () => suggestExamples(contextNodes),
    [contextNodes],
  );

  // ── P-320：`@` 选择器（触发判据见 `findMentionTrigger`）
  const [mention, setMention] = useState<MentionPickerState>(
    CLOSED_MENTION_PICKER,
  );
  const pickerItems = useMemo(() => {
    const query = mention.query.toLowerCase();
    if (query === "") return referenceNodes;
    // 按 `meta.name.toLowerCase().includes(query)` 过滤。
    return referenceNodes.filter((node) =>
      node.name.toLowerCase().includes(query),
    );
  }, [referenceNodes, mention.query]);

  /** cmdk 自己生成 listbox / option 的 id，且会覆盖传进去的 `id`——只能在挂载后
   *  从 DOM 读回来，供 textarea 的 combobox 语义（aria-controls / activedescendant）
   *  引用。Why 必须做：焦点始终留在 textarea，读屏要知道"哪一行是当前选中项"，
   *  只能靠 `aria-activedescendant`；否则 ↑↓ 只在视觉上换行。 */
  const pickerRef = useRef<HTMLDivElement>(null);
  const [pickerListId, setPickerListId] = useState<string | null>(null);
  const [activeOptionId, setActiveOptionId] = useState<string | null>(null);
  useEffect(() => {
    if (!mention.open) {
      setPickerListId(null);
      setActiveOptionId(null);
      return;
    }
    const root = pickerRef.current;
    if (root === null) return;
    const list = root.querySelector<HTMLElement>('[role="listbox"]');
    // 按**序号**取活动项，不按 `aria-selected`：cmdk 的选中值经它的 store 异步
    // 落到 DOM，effect 可能早一轮跑到；序号与 pickerItems 一一对应，稳定可取。
    const items = root.querySelectorAll<HTMLElement>("[cmdk-item]");
    const active = items[mention.activeIndex] ?? null;
    setPickerListId(list?.id ?? null);
    setActiveOptionId(active?.id ?? null);
  }, [mention.open, mention.activeIndex, pickerItems]);

  const syncMention = useCallback(
    (value: string, caret: number | null): void => {
      const trigger = findMentionTrigger(value, caret ?? value.length);
      setMention((previous) => {
        if (trigger === null) {
          return previous.open ? CLOSED_MENTION_PICKER : previous;
        }
        // 触发现场没变（同一个 `@query`、同一段区间）⇒ **保留键盘选中行**：
        // textarea 的 `select` 事件在一次按键里可能晚于 `keydown` 到达，若每次都重置
        // activeIndex，↑↓ 选中的行会被自己打回第一行。
        if (
          previous.open &&
          previous.query === trigger.query &&
          previous.start === trigger.start &&
          previous.end === trigger.end
        ) {
          return previous;
        }
        return {
          open: true,
          query: trigger.query,
          start: trigger.start,
          end: trigger.end,
          activeIndex: 0,
        };
      });
    },
    [],
  );

  const chooseNode = useCallback(
    (node: CanvasChatNode): void => {
      if (node.path === undefined) return;
      const next = insertMentionAtTrigger(
        chat.input,
        { query: mention.query, start: mention.start, end: mention.end },
        node.path,
      );
      chat.setInput(next.text);
      pendingCaretRef.current = next.caret;
      setMention(CLOSED_MENTION_PICKER);
    },
    [chat, mention.end, mention.query, mention.start],
  );

  // 插入标记后把光标落回插入点之后（`focus(triggerRange.from + 2)` 同义）。
  useEffect(() => {
    const caret = pendingCaretRef.current;
    if (caret === null) return;
    pendingCaretRef.current = null;
    const element = textareaRef.current;
    if (element === null) return;
    element.focus();
    element.setSelectionRange(caret, caret);
  }, [chat.input]);

  // 打开时把焦点交给输入框、并贴底（抽屉内容每次打开都重新挂载，autoFocus 也会兜一次）。
  useEffect(() => {
    if (!open) return;
    stickToBottomRef.current = true;
    const raf = requestAnimationFrame(() => {
      const element = scrollRef.current;
      if (element) element.scrollTop = element.scrollHeight;
    });
    return () => cancelAnimationFrame(raf);
  }, [open]);

  // 流式追加也走这里：`messages` 数组在每次 delta 都是新引用。
  useEffect(() => {
    if (!open || !stickToBottomRef.current) return;
    const element = scrollRef.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [open, chat.messages, chat.busy]);

  const handleScroll = (): void => {
    const element = scrollRef.current;
    if (!element) return;
    stickToBottomRef.current =
      element.scrollHeight - element.scrollTop - element.clientHeight <=
      CHAT_AUTO_SCROLL_THRESHOLD_PX;
  };

  // 只有引用、正文为空也允许发（`hasMessagePayload` 的附件支）。
  const canSend =
    (chat.input.trim() !== "" ||
      contextNodes.length > 0 ||
      attachedFiles.length > 0) &&
    !chat.busy &&
    chat.connected &&
    uploadingNames.length === 0;

  const handleSend = (): void => {
    if (!canSend) return;
    // 发送时拍快照：这一刻的 context.nodes 与文件表就是最终一份（之后改都不影响这一帧）。
    const messageModel = toChatMessageModel(chatModels.groups.language.currentId);
    if (
      chat.send(
        toCanvasNodeAttachments(contextNodes),
        attachedFiles,
        messageModel,
        currentMediaModels(chatModels),
        selectedSkills,
      )
    ) {
      stickToBottomRef.current = true;
      // 文件与技能随消息发走了：输入区清空，避免下一条重复带同一批。
      setAttachedFiles([]);
      setSelectedSkills([]);
      // P-391：排除集也只对本轮生效——按钮路径原漏了这一行，导致
      // 「点 × 移除引用 → 点发送 ⇒ 此后每轮都不再带该引用直到重挂」。
      // 与 Enter 路径（handleKeyDown）保持一致。
      setExcludedContextIds(new Set());
    }
  };

  const handleStop = (): void => {
    chat.stop();
  };

  /** 选文件：走隐藏 input（同例＝`upload/MediaAssetPicker`）。 */
  const handlePickFiles = (): void => {
    fileInputRef.current?.click();
  };

  /** 真上传（`POST /api/upload`）；失败的每一条都出声，不静默丢。 */
  const handleFilesPicked = async (
    event: React.ChangeEvent<HTMLInputElement>,
  ): Promise<void> => {
    const picked = Array.from(event.target.files ?? []);
    // 同一个文件再选一次也要能触发 change：清空 value 是既有写法。
    event.target.value = "";
    if (picked.length === 0) return;
    setFileError(null);
    setUploadingNames(picked.map((file) => file.name));
    const uploaded: ChatFileAttachment[] = [];
    const failures: string[] = [];
    for (const file of picked) {
      try {
        const result = await uploadClient.uploadFile(file);
        uploaded.push({ path: result.relative, name: file.name });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        console.warn(`[agent-chat] 文件上传失败：${file.name}`, error);
        failures.push(`${file.name}（${message}）`);
      }
    }
    setUploadingNames([]);
    if (uploaded.length > 0) {
      setAttachedFiles((previous) => {
        // 同路径去重：同一份文件重复选不该发两遍。
        const seen = new Set(previous.map((item) => item.path));
        return [...previous, ...uploaded.filter((item) => !seen.has(item.path))];
      });
    }
    if (failures.length > 0) {
      setFileError(`这些文件没有传上去：${failures.join("；")}`);
    }
  };

  const removeAttachedFile = (path: string): void => {
    setAttachedFiles((previous) => previous.filter((item) => item.path !== path));
  };

  /** 选中技能：两件事同时发生——
   *  ① 把 `/<name> ` 插进**当前光标处**（可见、用户能删）；
   *  ② 记一枚 chip（这一轮要应用它；**以 chip 为准**：删了正文文字但 chip 还在＝仍应用）。
   *  光标落到插入段之后，焦点交回输入框——「`/` 唤出、选中即写进草稿」的同义。 */
  const insertSkillToken = (name: string): void => {
    const element = textareaRef.current;
    const start = element?.selectionStart ?? chat.input.length;
    const end = element?.selectionEnd ?? start;
    const token = `/${name} `;
    chat.setInput(chat.input.slice(0, start) + token + chat.input.slice(end));
    // 复用 `@` 选择器那条「输入变化后落光标」的通道（不新建第二套机制）。
    pendingCaretRef.current = start + token.length;
    // 弹层关闭时 Radix 会把焦点还给入口钮；这里在它之后**再抢回来**（
    // 选完就接着打字）。用 setTimeout(0) 排在关闭动画/焦点恢复之后。
    window.setTimeout(() => {
      textareaRef.current?.focus();
    }, 0);
    setSelectedSkills((previous) =>
      previous.includes(name) ? previous : [...previous, name],
    );
  };

  const removeSelectedSkill = (name: string): void => {
    setSelectedSkills((previous) => previous.filter((item) => item !== name));
  };

  /** 计算按钮相对定位容器的原点；容器不存在（无 offsetParent）时回 null。 */
  const readLauncherOrigin = useCallback((): {
    bounds: { width: number; height: number };
    size: { width: number; height: number };
    left: number;
    top: number;
  } | null => {
    const element = launcherRef.current;
    if (element === null) return null;
    const parent = element.offsetParent;
    if (!(parent instanceof HTMLElement)) return null;
    const rect = element.getBoundingClientRect();
    const parentRect = parent.getBoundingClientRect();
    return {
      bounds: { width: parent.clientWidth, height: parent.clientHeight },
      size: { width: rect.width, height: rect.height },
      left: rect.left - parentRect.left,
      top: rect.top - parentRect.top,
    };
  }, []);

  /** 拖拽中挂在 window 上的监听（收尾时摘掉；不在每次渲染重挂）。 */
  const launcherDragCleanupRef = useRef<(() => void) | null>(null);

  /** UX-01：挂载后与容器 resize 时按当前容器重新夹取。
   *  Why ResizeObserver 优先：窗口缩小/侧栏展开都会改容器尺寸，只监听 window resize 会漏。
   *  夹取结果与当前一致则不 setState（避免无谓重渲染）。 */
  useEffect(() => {
    const clampToContainer = (): void => {
      const origin = readLauncherOrigin();
      if (origin === null) return;
      setLauncherPosition((current) => {
        const next = clampLauncherPositionToContainer(current, origin.bounds, origin.size);
        if (next === null || current === null) return current;
        return current.left === next.left && current.top === next.top ? current : next;
      });
    };
    clampToContainer();
    const parent = launcherRef.current?.offsetParent;
    if (typeof ResizeObserver !== "undefined" && parent instanceof HTMLElement) {
      const observer = new ResizeObserver(clampToContainer);
      observer.observe(parent);
      return () => observer.disconnect();
    }
    window.addEventListener("resize", clampToContainer);
    return () => window.removeEventListener("resize", clampToContainer);
  }, [readLauncherOrigin]);

  /** UX-01：恢复默认位置——清存储＋回 CSS 缺省位。 */
  const handleResetLauncherPosition = (): void => {
    clearStoredLauncherPosition();
    launcherPositionRef.current = null;
    setLauncherPosition(null);
  };

  useEffect(
    () => () => {
      launcherDragCleanupRef.current?.();
      launcherDragCleanupRef.current = null;
    },
    [],
  );

  const handleLauncherPointerDown = (
    event: React.PointerEvent<HTMLButtonElement>,
  ): void => {
    // 只认主键；副键/中键不进拖拽（与浏览器右键菜单不打架）。
    if (event.button !== 0) return;
    const origin = readLauncherOrigin();
    if (origin === null) return;
    const drag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originLeft: origin.left,
      originTop: origin.top,
      moved: false,
    };
    launcherDragRef.current = drag;
    // 捕获指针：真实浏览器里即使指针移出按钮，move/up 仍回到本钮。
    event.currentTarget.setPointerCapture?.(event.pointerId);

    // Why 同时挂 window 监听：`setPointerCapture` 在部分环境（含 jsdom）不生效，
    // 只靠元素上的 onPointerMove 会丢事件、拖动半路断线。window 监听是兜底，
    // 也是单测里 `fireEvent.pointerMove(window, …)` 能走通的唯一路径。
    const handleMove = (moveEvent: PointerEvent): void => {
      if (moveEvent.pointerId !== drag.pointerId) return;
      const deltaX = moveEvent.clientX - drag.startX;
      const deltaY = moveEvent.clientY - drag.startY;
      if (
        !drag.moved &&
        Math.abs(deltaX) < LAUNCHER_DRAG_THRESHOLD_PX &&
        Math.abs(deltaY) < LAUNCHER_DRAG_THRESHOLD_PX
      ) {
        return;
      }
      drag.moved = true;
      const current = readLauncherOrigin();
      if (current === null) return;
      const next = clampLauncherPosition(
        { left: drag.originLeft + deltaX, top: drag.originTop + deltaY },
        current.bounds,
        current.size,
      );
      launcherPositionRef.current = next;
      setLauncherPosition(next);
    };

    const finish = (): void => {
      launcherDragCleanupRef.current?.();
      launcherDragCleanupRef.current = null;
      launcherDragRef.current = null;
      if (!drag.moved) return;
      // 拖拽结束才算一次位置变更：吞掉尾随 click，并把位置落盘。
      suppressLauncherClickRef.current = true;
      const settled = launcherPositionRef.current;
      if (settled !== null) storeLauncherPosition(settled);
    };

    const handleUp = (upEvent: PointerEvent): void => {
      if (upEvent.pointerId !== drag.pointerId) return;
      finish();
    };

    window.addEventListener("pointermove", handleMove);
    window.addEventListener("pointerup", handleUp);
    window.addEventListener("pointercancel", handleUp);
    launcherDragCleanupRef.current = () => {
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", handleUp);
      window.removeEventListener("pointercancel", handleUp);
    };
  };

  const handleLauncherClick = (): void => {
    // 拖拽尾巴的 click：只清标记，不开合面板。
    if (suppressLauncherClickRef.current) {
      suppressLauncherClickRef.current = false;
      return;
    }
    setOpen((value) => !value);
  };

  const handleKeyDown = (
    event: React.KeyboardEvent<HTMLTextAreaElement>,
  ): void => {
    // `@` 选择器打开时，↑↓/Enter/Esc 归它（焦点在 textarea，cmdk 收不到这些键）。
    if (mention.open) {
      if (event.key === "Escape") {
        event.preventDefault();
        setMention(CLOSED_MENTION_PICKER);
        return;
      }
      // Tab 是"离开输入框"：弹层必须跟着收，否则焦点去了别的控件、弹层还挂在
      // 输入框上，且此时按 Esc 会被抽屉的 onEscapeKeyDown 拦下（关不掉）。
      // 不 preventDefault——Tab 的默认行为（移焦）要保留。
      if (event.key === "Tab") {
        setMention(CLOSED_MENTION_PICKER);
        return;
      }
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (pickerItems.length === 0) return;
        const step = event.key === "ArrowDown" ? 1 : -1;
        setMention((previous) => ({
          ...previous,
          activeIndex:
            (previous.activeIndex + step + pickerItems.length) %
            pickerItems.length,
        }));
        return;
      }
      if (event.key === "Enter" && !event.shiftKey) {
        // 输入法合成中的 Enter 不算选择（同发送那一道闸）。
        if (event.nativeEvent.isComposing || composingRef.current) return;
        event.preventDefault();
        const active =
          pickerItems[mention.activeIndex] ?? pickerItems[0] ?? null;
        if (active !== null) chooseNode(active);
        return;
      }
    }
    if (event.key !== "Enter" || event.shiftKey) return;
    // 中文输入法：确认候选词的那个 Enter 不能当发送（`isComposing` + 合成态双保险）。
    if (event.nativeEvent.isComposing || composingRef.current) return;
    // 空内容：不拦默认——Enter 就是普通换行（发送钮已禁用兜底）。
    if (chat.busy || !canSend) return;
    event.preventDefault();
    if (
      chat.send(
        toCanvasNodeAttachments(contextNodes),
        attachedFiles,
        toChatMessageModel(chatModels.groups.language.currentId),
        currentMediaModels(chatModels),
        selectedSkills,
      )
    ) {
      stickToBottomRef.current = true;
      setAttachedFiles([]);
      setSelectedSkills([]);
      // UX-11：移除只对本轮生效——发出去之后清空排除集。
      setExcludedContextIds(new Set());
    }
  };

  const showEmpty =
    chat.messages.length === 0 && !chat.busy && chat.notice === null;

  return (
    <>
      {/* 画布节点来源桥：只在真实画布（React Flow 已渲染）且宿主没注入时挂。
          它不画东西，只把 store 里的节点表同步进来（理由见组件头注）。 */}
      {canvasNodes === undefined && flowHostReady && (
        <CanvasFlowNodesBridge onChange={setFlowNodes} />
      )}
      <Button
        ref={launcherRef}
        type="button"
        variant="secondary"
        size="icon"
        // 位置两态：无拖拽记录＝CSS 缺省位（跟随画布容器）；拖过＝inline left/top
        // （不再吃 right，两个定位轴不并存，避免"右 3 + 左 900"这种自相矛盾的解）。
        // 形状：圆形头像钮——头像即入口，不再挂文字与品牌标。
        // 开面板即隐藏：抽屉 z-[60] 压得住 z-[57]，留着就是"半截被压住"的残影。
        // 关面板的唯一入口在抽屉右上角（×），入口钮不需要与它并存。
        className={cn(
          "absolute z-[57] size-12 touch-none overflow-hidden rounded-full border-border p-0 shadow-pop select-none transition-transform hover:scale-105 focus-visible:scale-105",
          open && "hidden",
          launcherPosition === null
            ? CHAT_LAUNCHER_DEFAULT_CLASS
            : "cursor-grab active:cursor-grabbing",
        )}
        style={
          launcherPosition === null
            ? undefined
            : { left: launcherPosition.left, top: launcherPosition.top }
        }
        data-testid="canvas-chat-launcher"
        data-action-ui-id="canvas-chat-launcher"
        aria-expanded={open}
        // `aria-controls` 是 IDREF：目标面板在关闭态被 Radix 卸载，挂着就是指向空 id
        // （axe aria-valid-attr-value incomplete）。只在面板真实存在时挂，语义才成立。
        aria-controls={open ? CHAT_PANEL_ID : undefined}
        aria-haspopup="dialog"
        // 圆形钮没有可见文字 ⇒ 名字只能走无障碍名（读屏/悬停提示各一条）。
        aria-label="助手"
        title="助手"
        // 键盘可达：Enter/Space 触发的 click 走同一条开合（拖拽只由指针发起）。
        onClick={handleLauncherClick}
        onPointerDown={handleLauncherPointerDown}
      >
        <img
          src={CHATBOX_AVATAR_SRC}
          alt=""
          draggable={false}
          className="size-full object-contain"
        />
      </Button>
      <Sheet open={open} onOpenChange={setOpen} modal={false}>
        <SheetContent
          id={CHAT_PANEL_ID}
          side="right"
          showOverlay={false}
          portal={false}
          className={CHAT_SHEET_CLASS}
          // 非模态抽屉：点画布不算"关抽屉"（理由见头注「非模态」一节）。
          onInteractOutside={(event) => event.preventDefault()}
          // `@` 选择器开着时，Esc 只关选择器（Radix 默认会把整个抽屉关掉）。
          onEscapeKeyDown={(event) => {
            if (mention.open) event.preventDefault();
          }}
        >
          <SheetHeader className="flex h-14 flex-row items-center gap-2 border-b border-border px-6 pr-16 py-0">
            {/* Chat Box 顶部的品牌标识（复用 `shell/BrandMark`，与顶栏/侧栏同源；
                入口的圆形头像钮用的是机器人资产，两者不混用）。 */}
            <span data-testid="agent-chat-brand" className="flex flex-none items-center">
              <BrandMark className="size-5" />
            </span>
            <SheetTitle className="text-[16px]">助手</SheetTitle>
            <span
              className={cn(
                "inline-flex items-center gap-1.5 text-[11px]",
                chat.connected ? "text-muted-foreground" : "text-warning",
              )}
              data-testid="agent-chat-connection"
            >
              <span
                aria-hidden="true"
                className={cn(
                  "size-1.5 rounded-full",
                  chat.connected ? "bg-success" : "bg-warning",
                )}
              />
              {chat.connected ? "已连接" : "未连接，重连中"}
            </span>
            {/* UX-01：入口钮被拖过后提供"恢复默认位置"；
                没拖过（走 CSS 缺省位）不显示，避免无意义按钮。 */}
            {launcherPosition !== null && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="ml-auto h-7 px-2 text-[12px] text-muted-foreground"
                onClick={handleResetLauncherPosition}
              >
                复位入口
              </Button>
            )}
          </SheetHeader>
          <SheetDescription className="sr-only">
            与画布助手的对话。Enter 发送，Shift+Enter 换行。
          </SheetDescription>

          <div
            ref={scrollRef}
            onScroll={handleScroll}
            className="min-h-0 flex-1 overflow-y-auto px-6 py-4"
            data-testid="agent-chat-messages"
            role="log"
            aria-label="对话消息"
          >
            {showEmpty ? (
              <EmptyState
                suggestions={emptySuggestions}
                onPickSuggestion={(text) => {
                  // UX-11：示例＝真的可发送的话——填进输入框并聚焦，用户可改可发。
                  chat.setInput(text);
                  requestAnimationFrame(() => textareaRef.current?.focus());
                }}
              />
            ) : (
              <div className="flex flex-col gap-4">
                <ChatMessageList
                  messages={chat.messages}
                  connected={chat.connected}
                  busy={chat.busy}
                  onRetry={chat.retry}
                />
                {/* 停止中不再显示“助手正在处理…”——那会让点了停止的界面看起来没停；
                    中间的“正在停止…”由下方 notice 承担（P-241）。 */}
                {chat.busy && !chat.cancelling && (
                  <BusyTip reasons={chat.pendingReasons} />
                )}
                {chat.notice !== null && (
                  <p
                    className="m-0 text-[11px] leading-[1.5] text-muted-foreground"
                    data-testid="agent-chat-notice"
                  >
                    {chat.notice}
                  </p>
                )}
              </div>
            )}
          </div>

          <div className="border-t border-border px-6 py-4">
            {contextNodes.length > 0 && (
              <div className="mb-2">
                <ContextChipList
                  nodes={contextNodes}
                  onRemove={handleRemoveContextNode}
                />
              </div>
            )}
            <div className="relative">
              {/* `@` 节点选择器：贴输入框上沿（版式照 Ant Design `Mentions`/`AutoComplete`
                  的弹层；零件＝本仓 ui/command）。焦点留在 textarea（键盘由 handleKeyDown
                  接管），列表用 cmdk 的受控 `value` 表达选中行。 */}
              {mention.open && (
                <div
                  ref={pickerRef}
                  // `shadow-pop`＝本仓唯一浮层投影档（MASTER 第四节；`shadow-md` 是
                  // Tailwind 通用档，会漂出契约）。`inset-x-0` 与输入框同宽 ⇒ 横向不溢出。
                  className="absolute inset-x-0 bottom-full z-20 mb-2 overflow-hidden rounded-lg border border-border bg-popover shadow-pop"
                  data-testid="agent-chat-mention-picker"
                  data-active-index={mention.activeIndex}
                >
                  <Command
                    shouldFilter={false}
                    value={pickerItems[mention.activeIndex]?.id ?? ""}
                    onValueChange={(nextValue) => {
                      const nextIndex = pickerItems.findIndex(
                        (item) => item.id === nextValue,
                      );
                      if (nextIndex < 0) return;
                      setMention((previous) => ({
                        ...previous,
                        activeIndex: nextIndex,
                      }));
                    }}
                  >
                    {/* cmdk 的 listbox 缺省 aria-label 是英文 "Suggestions"，
                        这里换中文；`py-1` 给首尾行留出浮层内边距。 */}
                    <CommandList label="画布节点候选" className="max-h-60 py-1">
                      {pickerItems.length === 0 ? (
                        <p
                          role="status"
                          className="m-0 px-3 py-3 text-center text-[12px] leading-relaxed break-words text-muted-foreground"
                          data-testid="agent-chat-mention-empty"
                        >
                          {referenceNodes.length === 0
                            ? "画布上还没有可引用的节点"
                            : `没有找到“${mention.query}”`}
                        </p>
                      ) : (
                        pickerItems.map((item) => (
                          <CommandItem
                            key={item.id}
                            value={item.id}
                            // 鼠标按下别把焦点从 textarea 抢走（否则选完还得再点回来）。
                            onMouseDown={(event) => event.preventDefault()}
                            onSelect={() => chooseNode(item)}
                            data-testid="agent-chat-mention-item"
                            data-node-id={item.id}
                            // 选中信号与搜索面同一套**行语言**（灰阶底 + 2px 橙左边条），
                            // 但档位取 `--ring`（#d9551a，亮底 3.51:1）而不是搜索面的
                            // `--accent`（#f26a2e，2.69:1 不达非文字图形 3:1）——理由见
                            // 头注第二遍；橙只做小信号，不做大底。
                            // `border-l-2` 两侧同宽＋`box-border`（本仓不引 preflight，
                            // 默认 content-box）⇒ 换选不位移。
                            // `h-11`＝候选行高，同时满足
                            // 44px 触控下限；`py-0` 抵消 CommandItem 基类的 `py-1.5`。
                            className="box-border mx-2 h-11 w-[calc(100%-16px)] cursor-pointer gap-2 rounded-lg border-l-2 border-l-transparent px-3 py-0 transition-colors data-[selected=true]:border-l-ring"
                          >
                            <span className="min-w-0 flex-1 truncate">
                              {item.name}
                            </span>
                            {item.type !== "" && (
                              <span className="max-w-[40%] shrink-0 truncate text-[11px] text-muted-foreground">
                                {canvasNodeTypeLabel(item.type)}
                              </span>
                            )}
                          </CommandItem>
                        ))
                      )}
                    </CommandList>
                  </Command>
                </div>
              )}
              {/* Composer 床（GAIA `composer` 的结构按本仓 token 落地）：整颗输入区是
                  一颗圆角 frost 床，床内上输入、下工具条——输入与它的动作同属一个面，
                  层次靠"床"而不是靠描边。token：床底 `--secondary`（frost），圆角落
                  卡档 8px；聚焦环落在床沿（`focus-within`），输入框自身不再画第二道环。 */}
              <div
                ref={composerRef}
                data-testid="agent-chat-composer"
                className="relative rounded-xl bg-secondary p-2 focus-within:ring-2 focus-within:ring-ring"
              >
                {/* 模型弹层：锚在整颗 composer 上方、与它同宽——不再从按钮上方探出来
                    盖住输入框正文（真机截图逮到的观感问题）。 */}
                {modelPanelOpen && (
                  <ModelPanel
                    models={chatModels}
                    activeCategory={modelCategory}
                    onActiveCategoryChange={setModelCategory}
                    onPick={(category, modelId) => {
                      chatModels.groups[category].select(modelId);
                      setModelPanelOpen(false);
                    }}
                  />
                )}
                {(attachedFiles.length > 0 ||
                  uploadingNames.length > 0 ||
                  fileError !== null ||
                  selectedSkills.length > 0) && (
                  <div className="mb-1.5 flex flex-col gap-1">
                    {selectedSkills.length > 0 && (
                      <div
                        className="flex flex-wrap items-center gap-1.5"
                        data-testid="agent-chat-skill-chips"
                        role="group"
                        aria-label="本轮指定的技能"
                      >
                        <span className="text-[11px] text-muted-foreground">本轮技能</span>
                        {selectedSkills.map((name) => (
                          <span
                            key={name}
                            data-testid="agent-chat-skill-chip"
                            data-skill-name={name}
                            className="inline-flex max-w-[200px] items-center gap-1 rounded-full bg-secondary px-2 py-0.5 text-[11px] leading-4 text-secondary-foreground"
                          >
                            <span className="truncate">/{name}</span>
                            <button
                              type="button"
                              aria-label={`移除技能 ${name}`}
                              className="shrink-0 cursor-pointer rounded-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                              onClick={() => removeSelectedSkill(name)}
                            >
                              ×
                            </button>
                          </span>
                        ))}
                      </div>
                    )}
                    {attachedFiles.length > 0 && (
                      <div
                        className="flex flex-wrap gap-1.5"
                        data-testid="agent-chat-file-chips"
                        role="group"
                        aria-label="已附加的文件"
                      >
                        {attachedFiles.map((file) => (
                          <FileChip
                            key={file.path}
                            file={file}
                            onRemove={() => removeAttachedFile(file.path)}
                          />
                        ))}
                      </div>
                    )}
                    {uploadingNames.length > 0 && (
                      <p
                        role="status"
                        className="m-0 text-[11px] text-muted-foreground"
                        data-testid="agent-chat-file-uploading"
                      >
                        正在上传 {uploadingNames.join("、")}…
                      </p>
                    )}
                    {fileError !== null && (
                      <p
                        role="alert"
                        className="m-0 text-[11px] leading-[1.5] text-destructive"
                        data-testid="agent-chat-file-error"
                      >
                        {fileError}
                      </p>
                    )}
                  </div>
                )}
                <Textarea
                  ref={textareaRef}
                  value={chat.input}
                  onChange={(event) => {
                    const value = event.target.value;
                    chat.setInput(value);
                    syncMention(value, event.currentTarget.selectionStart);
                  }}
                  // 点一下、或用左右/Home/End 挪光标，都可能把光标挪进/挪出一个 `@query`
                  // （每次 transaction 都判）。不用 `onSelect`：它在按键（含 Esc）之后
                  // 也会响，会把"Esc 关掉的"选择器当场重新叫起来。
                  onClick={(event) => {
                    syncMention(chat.input, event.currentTarget.selectionStart);
                  }}
                  onKeyUp={(event) => {
                    if (
                      event.key === "ArrowLeft" ||
                      event.key === "ArrowRight" ||
                      event.key === "Home" ||
                      event.key === "End"
                    ) {
                      syncMention(chat.input, event.currentTarget.selectionStart);
                    }
                  }}
                  onKeyDown={handleKeyDown}
                  onCompositionStart={() => {
                    composingRef.current = true;
                  }}
                  onCompositionEnd={() => {
                    composingRef.current = false;
                  }}
                  // 焦点离开输入框 ⇒ 关闭选择器（Tab 移焦走同一条路）。点候选行时
                  // mousedown 已 preventDefault，不会误触这里。
                  onBlur={() => setMention(CLOSED_MENTION_PICKER)}
                  // 展开态把 textarea 接成 combobox：焦点始终留在输入框（cmdk 的
                  // listbox 拿不到焦点），读屏只能靠 `aria-activedescendant` 知道
                  // 当前选中行。收起时撤掉 role，恢复原生 textarea 语义。
                  role={mention.open ? "combobox" : undefined}
                  aria-autocomplete={mention.open ? "list" : undefined}
                  aria-expanded={mention.open ? true : undefined}
                  aria-controls={
                    mention.open ? (pickerListId ?? undefined) : undefined
                  }
                  aria-activedescendant={
                    mention.open ? (activeOptionId ?? undefined) : undefined
                  }
                  autoFocus
                  rows={2}
                  maxLength={CHAT_MAX_CONTENT_LENGTH}
                  // 忙碌时禁用输入（契约 CB-5.1）：这一轮的发送口已经关，留一个能打字却发不出
                  // 的框只会让人以为按 Enter 有效。停止钮在下方常驻。
                  disabled={chat.busy}
                  placeholder={
                    chat.cancelling
                      ? "正在停止…（等待服务端确认）"
                      : chat.busy
                        ? "agent 正在处理…（可点停止）"
                        : chat.connected
                          ? "发消息给助手（Enter 发送，Shift+Enter 换行，@ 引用画布节点）"
                          : "未连接网关，正在重连…"
                  }
                  aria-label="消息输入"
                  data-testid="agent-chat-input"
                  className="box-border max-h-40 min-h-[44px] max-w-full resize-none overflow-y-auto border-0 bg-transparent px-1.5 py-1 shadow-none focus-visible:ring-0"
                />
                <div className="flex items-center justify-between gap-2 px-0.5 pt-1">
                  <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
                    {/* 文件选择（真附加，不是只亮一个回形针）。 */}
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="size-7 flex-none"
                      aria-label="添加文件"
                      title="添加文件"
                      data-testid="agent-chat-attach"
                      disabled={chat.busy}
                      onClick={handlePickFiles}
                    >
                      <Paperclip aria-hidden="true" />
                    </Button>
                    <input
                      ref={fileInputRef}
                      type="file"
                      multiple
                      hidden
                      data-testid="agent-chat-file-input"
                      onChange={(event) => {
                        void handleFilesPicked(event);
                      }}
                    />
                    {/* 模型选择（真实目录 / 无模型时引导去模型台）。 */}
                    <ModelPicker
                      models={chatModels}
                      open={modelPanelOpen}
                      onOpenChange={setModelPanelOpen}
                      activeCategory={modelCategory}
                    />
                    {/* ★ P-308：agent 对话框里的「技能」入口（弹层内容复用 SkillsPanel，
                        本文件只挂入口这一跳；组件自身的版式与行为不在本文件改）。 */}
                    {/* 技能**选择页**（不是管理页）：列出可用技能，点一行把 `/{name} `
                        插进当前光标处，然后关弹层、焦点回输入框（`/` 唤出的语义）。
                        管理面（开关/重载/文件/统计）留在技能包页。 */}
                    <SkillPicker
                      client={skillsClient}
                      onPick={insertSkillToken}
                      // 选完把焦点交回输入框（继续打字），而不是回到刚才那颗图标钮。
                      returnFocus={() => textareaRef.current}
                    />
                  </div>
                  {chat.busy ? (
                    <Button
                      type="button"
                      size="icon"
                      aria-label="停止"
                      title={
                        !chat.connected
                          ? "未连接，无法发送停止请求"
                          : chat.cancelling
                            ? "正在停止，等待服务端确认"
                            : "停止"
                      }
                      data-action-ui-id="agent-chat-stop"
                      className="size-8 flex-none rounded-full"
                      // 停止请求已发出、尚未终态：钮仍在但禁用，避免重复帧与“点了没反应”。
                      disabled={!chat.connected || chat.cancelling}
                      onClick={handleStop}
                    >
                      <Square className="size-3 fill-current" aria-hidden="true" />
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      size="icon"
                      aria-label="发送消息"
                      title="发送消息"
                      data-action-ui-id="agent-chat-send"
                      className="size-8 flex-none rounded-full"
                      disabled={!canSend}
                      onClick={handleSend}
                    >
                      <ArrowUp aria-hidden="true" />
                    </Button>
                  )}
                </div>
              </div>
            </div>
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
