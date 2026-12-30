/** 媒体节点（image / video / audio / file / **placeholder**）——**真卡片**版。
 *
 * （⚑ 补位轮：`placeholder` 卡也走这里——#1 的失败面与 #7 的在途半
 * **只住在**它上面（建卡 `placeholder_lifecycle.add_placeholder`／翻错 `fail_placeholder`），
 * 注册见 `registerDefaultNodes.ts` 文件头的「补位」段。状态面读的
 * `data.status`／`errorMessage`／`errorReason` 就是真卡键面：建卡键
 * `placeholder_lifecycle.py` 的 `add_placeholder` 的 `placeholder_data` 构造、失败补丁键 `fail_placeholder` 的 `patch`。）
 *
 * 早期版本是占位卡，理由是"后端零文件服务、`data` 里没有 URL"。那个缺口已经补上：
 * 后端 `/files/{*path}`（`src/server/routers/media_files.py`），节点 `data.path` 是工作区相对路径
 * （`canvas/asset_projection.py` 的 `build_asset_node_data`），URL 由
 * `api/mediaUrl.ts` 拼。
 *
 * ## 三种展示态，一种都不许空白
 *
 * | 态 | 触发 | 画什么 |
 * |---|---|---|
 * | `loading` | 挂载即有 `path` | 元素 + "加载中…" |
 * | `loaded` | `onLoad` | 元素（占位文案退场） |
 * | `failed` | `onError` | **失败文案 + path**，元素整个撤掉 |
 * | （无 `path`，普通卡） | `data.path` 缺失或空串 | "路径缺失" + name，**不发请求** |
 * | （无 `path`，`isEmpty` 空白卡） | P-359 用户故意建的空卡 | 空卡脸（「空白卡」+ 一句说明） |
 *
 * Why 失败之后要撤掉元素而不是留着：一个 `src` 已坏的 `<img>` 会留着浏览器的
 * 破图占位与重试行为，而且"失败态"看起来像"图还没加载完"——两种处境在屏幕上
 * 必须分得开。
 *
 * Why 失败文案要带 `path`：它就是排障入口。文件服务没起、路径打错、
 * 越界被 400 拒——三种原因在屏幕上长得一样，只有 path 能把人引到正确的方向。
 *
 * ## 提示词块（前端两格）
 *
 * 提示词入口是**节点上的 popover**：标题 `canvas.prompt`、控件 Tiptap
 * `RichPromptInput`、输入框埋点 `popover.prompt-input`、上限取所选模型。
 *
 * 本版只做**最小可用**：纯 `<textarea>` ＋ 「保存」——**不引 Tiptap、无 `@` 引用、
 * 无字数上限、无 copy / 字号控件**（下发说明第 1.2 节列的四项）。理由：Tiptap 是
 * **控件选型**，不是**契约**；契约是"**节点 `data.prompt` 是读侧认的那一格**"
 * （读侧 `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node` 的 `data.get("prompt")`；另一条写侧口
 * `src/canvas/generation_task_card.py:276` 也落这个键）。
 *
 * 落点照契约：存进**节点** `data.prompt`，走 `useUpdateNodeData()` 那条缝
 * （`canvas/nodeDataWrite.ts`）→ 画布文档的"改本地节点 + 常规落盘"。
 *
 * ★ 三条**不覆盖**（记录，别自己造）：
 * 1. **资产库 meta 那一层没有**：资产库 meta 是权威、节点 `data.prompt` 是副本；
 *    **本版没有 meta 层** ⇒ 节点 data 就是唯一载体。连带后果：带 `assetId` 的节点
 *    落盘时会**照既有剪枝**把 `data.prompt` 剪掉
 *    （`persistFile.ASSET_PROJECTED_DATA_KEYS`，那是"权威在资产库"的同一条规矩）
 *    ——本版不为此加例外（见 `MediaNode.prompt.test.tsx` 里那条哨兵）。
 * 2. **只落盘、不发给谁**：本版只做编辑 + 落盘。
 * 3. **真浏览器里没验**：jsdom 里没有排版/命中测试 ⇒ "点进去能编辑、刷新还在"这一格
 *    不在本文件判据内（要 5173 + 8001 两个服务）。
 *
 * ★ P-360：「草稿 ＋ 保存」两步仍然是刻意的取舍（防误写，保存语义不改），
 * 但**生成入口不许静默用旧值**——「生成」与「生成语音」发请求前都先走
 * `flushPromptDraft()`：草稿脏就先落进 `data.prompt`，写不进去就**不发**并把原因上屏。
 * 渲染期的可点/禁用判据也按草稿算（`generationNode`）——否则"存过的是空串、刚打了字
 * 没保存"会一直禁用按钮，用户看着字点不动，还是另一种静默。
 *
 * ## 生成块（夜班 B1「单卡能跑」）
 *
 * 任务卡（有 `data.model_id` 的媒体卡）上多一个「生成」：点了把**这一张卡**交给
 * `/api/generate/{image,video}`（本仓同步口＝建卡＋`execute_node` 单卡执行件；
 * 选路依据在 `generation/cardGeneration.ts` 的模块头）。
 *
 * 可见状态（不静默）：开着/轮询时按钮禁用；201 回执先报"已提交＋执行号"，
 * **随后顺着组跑状态口收口**（P-232c，见下面「201 后轮询」）：成功说"已完成＋刷新可见"、
 * 失败把后端 `error_message` 交给 `canvas/errorCopy.ts` 的统一映射（P-261：已知原因
 * 说人话、未知原因保留原句，`role=alert`）、查不到说"状态未知"。
 * 没有推送层 ⇒ 那句"刷新可见"是必须的（同「跑这一组」的记录）。音频卡在这条路上
 * 画出来但禁用——理由写在卡上（见 `cardGeneration.ts` 的「音频卡为什么不发语音口」）。★ P-109 起，
 * 音频卡另有一条**独立**的「生成语音」入口（见下面「语音块（P-109）」）——它不走
 * 这条判据，也不要求 `model_id`；生成块这一格对音频卡仍保持不变。
 *
 * ★ 三条**不覆盖**（记录，别自己造）：①点完**这张卡本身不被改写**——同步口建的是
 * 一张新卡由它起跑，产物经素材落地那一跳回画布（新节点 ＋ 血缘边）；
 * ②`source_node_id` / `replace_node_id` 照发，但本仓后端**收下不消费**（E 族已记录）；
 * ③**位置不发**（同步口 DTO 十二格里没有 `position`；复核实际运行抓到"多发它必 400"，已删）
 * ⇒ 新卡落在构造器缺省位 `{x:100,y:100}`——"卡片落点"要另立项处理。三条都已记录在案。
 * ⚠️ 埋点名是**本仓自定**的（`media-node-generate`）——入口就放在卡上，不挪用别的名字。
 *
 * ## 图片落点（P-231）
 *
 * 货单声明了 `params.image_paths.spots` 的工作流（现在只有 `h3_t2v`：首帧下标 0、
 * 尾帧下标 1），生成区里多**两格直接落点**（上传 / 选工作区已有图片）。判据与位置
 * 语义在 `canvas/cardImageSpots.ts`（前端对应 manifest，测试读盘对照），本文件只接线：
 *
 * - `handleGenerate` 把**直接落点**与**上游入边**合成一条 `image_paths`：直选按
 *   下标先占位，空位才由入边按顺序补；补不下 / 前面留洞 ⇒ 本地 `blocked`，不发请求
 *   （执行器 `_select_indexed_item` 按下标取图，落错位置比报错更坏）。
 * - 两格都空 ⇒ 空表 ⇒ `resolveCardGeneration` 照既有契约**整键不带** `image_paths`。
 * - 不重写生成链：`resolveCardGeneration` 与 `POST /api/generate/*` 一个字未改。
 *
 * ★ 两条**不覆盖**（记录）：①上传走 `POST /api/upload` 的既有链（与建卡菜单同一个口），
 * 本文件不发真网络；②后端仍会在同步口 201 之后的后台执行，卡上「刷新可见」口径不变。
 *
 * ## 语音块（P-109）
 *
 * 音频卡上多一个**独立于生成块**的「生成语音」：提示词取 `data.prompt`（trim 后非空
 * 才能点），点了调 `generationClient.generateSpeech`（`POST /api/generate/speech`）。
 * 三态同生成块：合成中禁用＋「正在合成…」、成功说清成品路径＋「刷新可见」、失败亮
 * 原因（P-261 起过统一映射：已知说人话、未知保留原句，`role=alert`）。
 *
 * ★ **为什么复用不了 `resolveCardGeneration`**：那条路的判据入口是 `data.model_id`
 *（`generation/cardGeneration.ts` 的 `resolveCardGeneration`），而**建卡口**的
 * `model_id` 是**工作流 id**（`engines/comfyui_engine.py`）；语音口却把同一格当
 * **TTS 模型名**读（`src/server/routers/generation.py` 的 `_build_tts_request`），
 * 于是音频卡在那条路上只能判 `blocked`（`cardGeneration.ts` 的
 * `AUDIO_NO_PORT_REASON`）。真实音频产品卡**根本没有 `model_id` 这一格**，
 * 所以这条入口只认卡类型 `audio`，**不要求 `model_id`**，也不改那条判据。
 *
 * ★ **为什么体里不带 `model_id`**：同上——带上去会被语音口误当 TTS 模型名。
 * 服务端由 `params.model_name`（本块不发）／缺省 `DEFAULT_SPEECH_MODEL` 兜底。
 *
 * ★ **为什么 `backend:"auto"`**：它不是路线选择，而是**保留字**——服务端按 env
 * `TTS_PROVIDER` 解析成当前轨（`canvas/tts_synthesizer.py` 的 `resolve_tts_track`；
 * 云 `minimax_tts`／本地 `local`），**绝不跨轨回退**。前端不猜轨，也不发
 * `comfyui`（语音口不认那个值）。音色从 `data.voiceId`／蛇形 `data.voice_id`
 * 读；有值才带 `params.voice_id`，没有就整键缺席（服务端缺省 `Friendly_Person`）。
 *
 * ## 音色选择器（P-114；收敛）
 *
 * 写回语义（未变）：选中音色经本条已有的 `updateNodeData` 写回节点：**驼峰 `voiceId`
 * （契约键）＋蛇形 `voice_id`（持久副本）同值**——驼峰是
 * `persistFile.ASSET_PROJECTED_DATA_KEYS` 的一员，有 assetId 的音频卡落盘时会被剪掉；
 * 蛇形本来就在 P-109 读侧兼容表里且不在剪枝表里（真机核对：只写驼峰时保存被内容
 * 哈希判成 noop，刷新即丢）。「用服务端默认音色」＝两键都写空串 ⇒ 生成体**整键不带
 * `params`**（与 P-109 的"未选则缺省"同一条契约）。
 *
 * ★ 用户复核（「音色出现三处；两个音色选择器打架」）后收敛为**一个真值、
 * 一个选择面**：唯一选择面＝下方「音色」分区里嵌入的 `VoicePanel`（行上「用这个音色」）；
 * 语音模型参数区**不再画 `voice_id`**（`SpeechModelParams` 的 `hiddenParamKeys`），
 * 卡内原 `VoiceSelect` 触发器撤掉，生成块只留一行**只读**「当前音色：…」＋指路。
 * 面板标题用 `hideTitle` 关掉，外部分区标题「音色」只出现一次。清单拉取失败在面板里
 * 亮原句（`role=alert`），**不阻断**「生成语音」；没有写入口（画布外渲染）时面板
 * 不挂「用这个音色」钮。音色浮层仍在 `VoiceSelect.tsx`（保留自身测试）。
 *
 * ★ 音色是**素材资产**，管理面（浏览/声音克隆/设计/去噪）迁入
 * 素材库的「音色」页签（`shell/pages/AssetsPage.tsx`）。卡内只留一枚「管理音色」链接
 * （`media-node-manage-voices`）：选择与写回在「音色」面板，链接只负责导航到素材库
 * 并切到该页签（`shellFocusChannel.openAssetsTab`）。
 *
 * ★ **不覆盖**（记录）：①产物由后端**已入册回画布**，本块不另接线，故提示里必须
 * 带「刷新可见」；②埋点名 `media-node-speech`／`media-node-speech-note`、
 * `media-node-voice-*` 与 `media-node-manage-voices` 是**本仓自定**。
 *
 * ## 图片小件块（夜班 B2）
 *
 * 图片产品卡（type=image ＋ 有 `data.path`）上多一排三条：**去背景／擦除／超分**——
 * 点了打 `/api/edit/*`（去背景／超分），结果由后端**同步**入册回画布（新节点）。
 * 三态同「生成」块：跑着（按钮禁用）／完成（说清成品已入画布、刷新可见）／失败
 *（亮原因：P-261 起过统一映射——已知说人话、未知保留后端 **user_message** 原句，
 *  `role=alert`）。
 *
 * ★ 两条**不覆盖**（记录）：①**擦除**判 `blocked`——那条口要"框选区域"
 *（`data URI ＋ bboxes`），框选工具本文件没做，卡上禁用并把缺口写清
 *（`edit/cardEdit.ts` 的模块头有逐条口径）；②三条的**埋点都是本仓自定**的
 *（`media-node-edit-*`）；本版没有 HD 面板那一层 ⇒ 不挪用别的锚名。
 *
 * ## D 族补面（链B·B14）
 *
 * 工具条能对上的六条 ⇒ 同一块形制补两处：
 *
 * | 卡 | 补的钮 | 工具项 | 能不能点 |
 * |---|---|---|---|
 * | 图片 | 图层拆分 | `layer-decompose` | 能（P-370／P-371／P-372；E96 可编辑）——点开对话框，拆分描述＝卡面「提示词」草稿（可在框里改、提交时同步，必填），另选长边尺寸与图层数 |
 * | 图片 | 重绘 | `redraw` | 能——点开框选层 |
 * | 图片 | **移动对象** | `move-object` | **灰度禁用**（P-453）——入口保留可见、不可点，原因写在按钮下；`MoveObjectDialog` 与发单链路保留，`MOVE_OBJECT_ENABLED` 改回 true 即恢复（方向变更：点开**对话框**写位置描述，按「单图＋prompt」发） |
 * | 图片 | **扩图** | `outpaint`（交互型） | **能**（已补）——点了开**画布上的扩图模式层**（`edit/OutpaintModeOverlay.tsx`）：拖框/选比例/选档位，确认后本卡把**原图 ＋ 四个扩边量（offsets）**拼成请求体发出去（P-252 起不再发预合成的整图；见下面「扩图那一块」） |
 * | 视频 | 音频分离 | `extract-audio` | 能（`instant` 型） |
 * | 视频 | 字幕生成 | `asr` | 能（配语言三档；`other` 换 whisper 支） |
 *
 * ★ 记录：①六条的**宿主形态是卡片块**（本仓没有浮排）；②**语言选择是组件态**；
 * ③视频那块**不带尺寸/范围校验**——`requiresDimensions: true` 那几项要图先量出宽高，
 * 本仓没有那个前置面，缺的正是判 blocked 那三条所缺的同一个模式层。
 *
 * ## 预览块（夜班 A8，J 族「文件预览与播放」七条口）
 *
 * 补的是落差表第 4-8 节那三个缺口：「长视频无转码流、音频无波形图、文本无降级路径」。
 * 四类卡各自的预览源（组件在 `preview/MediaPreview.tsx`，端点串只在
 * `preview/previewApi.ts` 里，约定 #67②）：
 *
 * | 卡 | 预览 | 端点 |
 * |---|---|---|
 * | video | `<video src>` ＋ `poster` ＋ 悬停预览层 | `video-playback`／`thumbnail`／`video-stream` |
 * | audio | 波形 ＋ `<audio>` | `peaks`（拉） |
 * | file | 文本摘录 | `text-preview`（拉） |
 * | image | **不动** | 图片缩略图走 `/files/?w=`（sharp），不在本族 |
 *
 * ★ 四条**不覆盖**（记录在案，别自己造）：
 * ① 三件挂在媒体卡上（本仓没有资产悬停卡面；文件面板＝A6 已落、
 *   资产中心＝A4/A5 已落，本文件都禁碰）；
 * ② `document/read` 与 `asset/{id}/metadata` **没有上屏消费者**——两条都只落客户端层
 *   （有单测，见 `preview/previewApi.test.ts`）；
 * ③ 波形拿不到时**退成只留播放器**（本仓没有客户端解码器）；
 * ④ 悬停预览层**不画**进度条（视觉自研）。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Handle,
  NodeResizer,
  Position,
  useReactFlow,
  useStore,
  type NodeProps,
} from "@xyflow/react";
// 卡面状态面的图标（#7/#1，夜班 B4）——lucide 同例＝AddNodeMenu／GroupToolbar。
// CircleAlert 是并发上限档那颗（B4 复核后补）。
import {
  CircleAlert,
  Flag,
  Image as ImageIcon,
  LoaderCircle,
  RotateCcw,
  SlidersHorizontal,
  Trash2,
  TriangleAlert,
  X,
  ZoomIn,
} from "lucide-react";
import {
  PreviewFallback,
  PreviewSkeleton,
  type PreviewKind,
} from "../components/preview-slot";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
// Dialog 素坯（Radix，仓里现成件）：图片放大查看层走它——Esc／点遮罩／焦点环是 Radix
// 自带的可访问性，不在卡上另造一套（见下面 `ImageZoomLightbox`）。
import { Dialog, DialogContent, DialogOverlay, DialogPortal } from "../components/ui/dialog";
// 「详细编辑」居中对话框：卡面只留媒体与入口，功能全部搬进窗里。
// 本文件**只做壳**——窗里承载的仍是本组件同一批 handler/state（不是第二套实现）。
import {
  MEDIA_DETAIL_OPEN_TESTID,
  MediaDetailDialog,
  MediaDetailSection,
} from "./MediaDetailDialog";// Tooltip 素坯：禁用原因走它（素坯核对第 2 节·B1 更正——见生成块注释）。
import { Tooltip, TooltipContent, TooltipTrigger } from "../components/ui/tooltip";
import { GATEWAY_BASE_URL, mediaFileUrl } from "../api/mediaUrl";
// P-131：同名文件在不同工作区不许共用浏览器缓存键——URL 带上当前工作区身份。
import { getWorkspaceCacheTag } from "../api/workspaceTag";
// J 族「文件预览与播放」三件（夜班 A8）：文本摘录 / 音频波形 / 悬停预览流。
// 三个 URL 构造器住在 `preview/previewApi.ts`（约定 #67②：端点串只许待在客户端模块）。
import { TextFilePreview, VideoHoverPreview } from "../preview/MediaPreview";
import { thumbnailUrl, videoPlaybackUrl } from "../preview/previewApi";
import { NodeTagLabels, useNodeTags } from "../tags/NodeTagLabels";
import { useUpdateNodeData } from "../canvas/nodeDataWrite";
import { NodeTitleRename } from "./NodeTitleRename";
// 拖角缩放：「卡片支持拖角调整大小…尺寸要持久化」。
// 写回缝与 data 那条同形——节点拿不到 controller（`canvas/nodeSizeWrite.ts`）。
import { useUpdateNodeSize } from "../canvas/nodeSizeWrite";
import { useCanvasSaveFailure } from "../canvas/canvasSaveStatus";
import { IMAGE_LIGHTBOX_Z_CLASS } from "../canvas/layerStack";
// P-261：失败原因在 UI 边界统一翻成人话（已知引擎码/已知原句 → 中文可行动句；
// 未知原因保留原句）。映射表只有一份，住 `canvas/errorCopy.ts`。
import {
  BACKEND_NO_REASON_COPY,
  failureCopyWithDetail,
  failureReasonCopy,
  failureReasonFromError,
} from "../canvas/errorCopy";
// UX-06：技术详情折叠形态与失败卡共用一份（`components/state-panel`）。
import { FailureDetail } from "../components/state-panel";
// 占位卡动作（P0）：删除走 A 族节点面那条 `nodeOpsApi`（与 `deleteNodes`
// 同一把 204 处理），停止/取消排队走生成观测那条 `generationOpsApi`（六条口的既有 client）
// ——本文件只接线，不另造传输面。
import { createNodeOpsClient } from "./nodeOpsApi";
import { useGenerationOpsClient } from "../generationOps/generationOpsApi";
// 时长那一格（链A·包A9，体验 #3）：判据与取值集在 `canvas/cardDuration.ts`，
// 控件在 `canvas/CardDurationControl`（"不是时长卡"时它自己整件不画——本文件不再判第二遍）。
import { CardDurationControl } from "../canvas/CardDurationControl";
// 参数 chip（补 qwen/flashvsr 四条数字）：策展参数的
// 卡内编辑面，判据在 `canvas/cardParams.ts`（表里没有的工作流不画）。
import { CardParamsControl } from "../canvas/CardParamsControl";
// P-461-B：schema 路径的提交体出口——旧原始键（`115.aspect_ratio`）不注入。
// 只在 schema 行可用时生效（清单失败仍走旧表/旧键，本段不清理旧数据）。
import { stripSchemaBindingKeys, type ParamSchemaView } from "../canvas/paramSchema";
// 图片落点（P-231）：货单声明了 `image_paths.spots` 的工作流，在生成区
// 画出「首帧/尾帧」两格直接落点（上传 / 选已有图）。判据与位置语义在
// `canvas/cardImageSpots.ts`；本文件只负责接线与"点得动才发"。
import { CardImageSpotsControl } from "../canvas/CardImageSpotsControl";
import {
  mergeImageSpotPaths,
  readStoredImagePaths,
  resolveCardImageSpots,
} from "../canvas/cardImageSpots";
// 选模型：判据在 `canvas/standaloneWorkflows.ts`，控件在
// `nodes/CardModelSelect.tsx`——**不复制第二套表**。
import { CardModelSelect } from "./CardModelSelect";
import { resolveCardModelDisplayName } from "../canvas/standaloneWorkflows";
import type { WorkflowOption } from "../canvas/generationTaskApi";
import { useListWorkflows } from "./workflowListApi";
// 音频舞台（卡面/详情共用：波形、播放机械、空白卡占位）。
import { AudioStage } from "./AudioStage";
import { fileNameFromPath } from "../components/media-slot/mediaSlotDisplay";
// 音色选择（P-114 的最小选择器 `VoiceSelect` 已不再挂这件；用户复核
// 「两个音色选择器打架」后，音色的唯一选择面是下方嵌入的 `VoicePanel`，本卡保留
// 它的双键写回语义与「用服务端默认」重置口）。
// 音频卡「音色」业务面：**嵌入完整音色面板**（与资产页同一个
// `VoicePanel`，`mode="studio"` 才有「音色设计」与「用这个音色」）。不复制第二套。
import { VoicePanel } from "../voice/VoicePanel";
import { createVoiceClient } from "../voice/voiceApi";
// 语音模型注册表与动态参数：读注册表画控件，不手写档位。
import { SpeechModelParams } from "../voice/SpeechModelParams";
import {
  buildSpeechWireParams,
  createSpeechModelsClient,
  supportedSpeechParamKeys,
  type SpeechModelEntry,
} from "../voice/speechModelsApi";
// 音色的**管理**入口归素材库（「模型台管模型，不管素材资产」）。
// 卡内只留一枚「管理音色」链接：导航＋投递页签走壳层同一条通道，不在画布里另造路由。
import { pageHash } from "../shell/useHashRoute";
import { ASSETS_VOICES_TAB_ID, openAssetsTab } from "../shell/shellFocusChannel";
import type { CanvasFlowEdge, CanvasFlowNode } from "../canvas/useCanvasDocument";
import type { CanvasNodeType } from "../types/canvas";
// 跨类型传参第一/二/三段（B 第三层）：边 → 上游 source id →
// 上游图片/视频/音频路径。四个纯函数在 `canvas/cardReferences.ts`（头注有口径），
// 本文件只接线。
import {
  getIncomingSourceIds,
  resolveReferenceAudios,
  resolveReferenceImages,
  resolveReferenceTexts,
  resolveReferenceVideos,
  type CardReferenceAssetLookup,
} from "../canvas/cardReferences";
// 资产快照：`assetMetadataStore` 的最小对应物（按资产 id 查 path/type）。
import {
  useAssetIndexSnapshot,
} from "../tags/assetIndex";
// 上游文本节点的正文读取（单卡生成传参）：走既有正文客户端
// （按 nodeId 读，`POST /api/canvas/nodes/detail`），不另造文件口。
import { useTextContentClient, type TextContentClient } from "../editor/textContentApi";
// 「生成」入口（夜班 B1「单卡能跑」）：判据与传输面都在 `generation/`，
// 本文件只做"画/点/说"三件事（见模块头「生成块」）。
import { resolveCardGeneration, type CardGenerateMedia } from "../generation/cardGeneration";
// P-267：显存不足只在入口**提示**（不禁用）——判据/文案都来自后端环境报告。
import { useEnvironmentReport } from "../environment/environmentReport";
import { VramHint } from "../environment/VramHint";
import {
  useGenerationClient,
  type GenerateImageVideoBody,
  type GenerateSpeechBody,
} from "../generation/generationApi";
// P-232c：201 之后顺着「组跑状态口」收口（单节点与组共用同一份执行状态表，
// 见 `canvas/group_execution.py` 的 `execute_node`）。节奏/退避/收手阈值**直接复用**
// `GroupNode` 导出的那组常量——两处各写一套就会在调参时悄悄分家。
import {
  useExecuteGroupClient,
  type GroupExecutionStatusResult,
} from "./groupExecutionApi";
import {
  GROUP_STATUS_POLL_BACKOFF_FACTOR,
  GROUP_STATUS_POLL_INITIAL_DELAY_MS,
  GROUP_STATUS_POLL_MAX_DELAY_MS,
  GROUP_STATUS_POLL_MAX_FAILURES,
} from "./GroupNode";
import { GROUP_RUN_POLL_MAX_MS } from "../canvas/constants";
// ★ P-284：执行成功的**产物上屏**那一跳。产物在服务端是 `canvas_materializer` 新建的
// 节点（"在途节点不会被原地填充"），本端必须补拉一次才看得见。走**建卡链同一条只拉
// 不落盘**的缝（`pullAfterCreate`：GET-only）而不是群组那条"先落盘再拉"——
// 服务端刚由生成链推进过版本，先 POST 必撞 409 `CANVAS_STALE_VERSION_REJECTED`
// （P-124 真机现场；`canvasRefresh.ts` 第二段 Why 是权威）。
import { useCanvasCreateRefresh } from "../canvas/canvasRefresh";
// ★ P-284 B：补拉把产物节点带上来之后，**把视口挪过去**。复用搜索面那条既有的
// "定位到画布节点"能力（`useCanvasFocus` → `createCanvasFocusScheduler` → `fitView`）：
// 它不是新造的第二条视口通道，而是全仓唯一那一条（`CanvasFocusBridge` 也在用它）。
import { useCanvasFocus } from "../search/useCanvasFocus";
// 「图片小件」三条入口（夜班 B2）：判据与传输面都在 `edit/`，
// 本文件只做"画/点/说"三件事（见模块头「图片小件块」）。
import {
  CARD_EDIT_LABELS,
  REMOVE_BG_OPAQUE_OUTPUT_NOTE,
  buildEraseCardBody,
  resolveCardEdit,
  type CardEditOp,
} from "../edit/cardEdit";
import {
  MediaEditApiError,
  useMediaEditClient,
  type AsrFileBody,
  type ImageEditResolution,
  type EnhanceImageBody,
  type ExtractAudioBody,
  type MediaEditResult,
  type RemoveBackgroundBody,
  type SuperResolutionPreviewResult,
} from "../edit/mediaEditApi";
// D 族另 11 条的**卡片那一块**（链B·B14）：图片卡补四条、视频卡新开一块。
// 判据在 `edit/mediaEditOps.ts`（与 B2 的 `cardEdit.ts` 各管各的 op 集，不重叠）。
import {
  ASR_LANGUAGES,
  ASR_LANGUAGE_LABELS,
  CARD_IMAGE_MEDIA_EDIT_OPS,
  CARD_VIDEO_EDIT_OPS,
  DEFAULT_ASR_LANGUAGE,
  LIP_SYNC_CLOUD_ONLY_CODE,
  MEDIA_EDIT_LABELS,
  MOVE_OBJECT_DISABLED_REASON,
  MOVE_OBJECT_ENABLED,
  buildLayerDecomposeCardBody,
  buildMoveObjectCardBody,
  buildOutpaintCardBody,
  buildRedrawCardBody,
  buildSuperResolutionCardBody,
  buildTextEditCardBody,
  defaultSuperResolutionResolution,
  redrawDownscaleDoneNotice,
  redrawDownscaleRunningSuffix,
  resolveCardMediaEdit,
  resolveCardVideoEdit,
  withRedrawDownscaleIgnored,
  type AsrLanguage,
  type CardMediaEditOp,
  type CardVideoEditOp,
  type SuperResolutionLocalResolution,
} from "../edit/mediaEditOps";
// 超分那枚分辨率小浮层：落在**节点卡上**
//（同一块视频工具区里，点在「超分」钮下面）。
import { SuperResolutionPopover } from "../edit/SuperResolutionPopover";
import {
  ImageSuperResolutionPopover,
  type ImageSuperResolutionTarget,
} from "../edit/ImageSuperResolutionPopover";
// 移物那一条的**对话框**（方向变更：单图＋位置描述）：
// 它不是画布上的一层，就挂在卡片自己的编辑块里（本组件状态驱动）。
import { MoveObjectDialog } from "../edit/MoveObjectDialog";
// 图层拆分那一条的**对话框**（P-318）；
// 与移物对话框同宿主同形制。
import { LayerDecomposeDialog, type LayerDecomposeSelection } from "../edit/LayerDecomposeDialog";
// 视频卡「连线加工」三条（P-304）：拼接／合成音视频／对口型。
// 卡自己是主输入，上游素材卡连线进来当辅输入（判据在 `edit/connectOps.ts`，
// 与 B1/B2/B14 同一条"卡片与判据共用同一个 resolve"的规矩）。
import {
  CARD_AUDIO_CONNECT_OPS,
  CARD_CONNECT_LABELS,
  CARD_VIDEO_CONNECT_OPS,
  CONNECT_MEDIA_NOUNS,
  LIP_SYNC_CLOUD_ONLY_NOTICE,
  LIP_SYNC_UNAVAILABLE_LABEL,
  buildLipSyncCardBody,
  collectUpstreamConnectInputs,
  describeIncomingConnectFeedback,
  formatConnectFeedback,
  formatConnectInputSummary,
  incomingConnectKeyOf,
  resolveCardVideoConnect,
  resolveConnectFilename,
  splitIncomingConnectKey,
  splitUpstreamConnectInputs,
  upstreamConnectKeyOf,
  type CardConnectOp,
} from "../edit/connectOps";
// 对口型那一条的**对话框**（P-304）：P-318 的提示词输入随操作一起搬进节点形态
//（「重建成没有提示词的版本＝P-318 白做」）；与图层拆分对话框同宿主同形制。
import { LipSyncDialog } from "../edit/LipSyncDialog";
// 扩图那一条的**模式层**（扩图接前端）：开层那一口走 context
//（画布上那一层挂在 `CanvasView`，节点由 React Flow 渲染、拿不到它的 prop——
// 与 `useUpdateNodeData` / `useMediaEditClient` 同一条理由）。
// 卡片这一头只做两件事：**开层** ＋ 收到整图之后**产出请求体并发出去**。
import { useOutpaintMode, type OutpaintConfirmPayload } from "../edit/OutpaintModeOverlay";
// 擦除／重绘那两条的**框选层**：与扩图那一层同一条理由走 context
//（画布上那一层挂在 `CanvasView`，节点由 React Flow 渲染、拿不到它的 prop）。
// 卡片这一头同样只做两件事：**开层** ＋ 收到「源图换的 PNG ＋ 千分框」之后产出请求体发出去。
import {
  useRegionSelect,
  type RegionSelectConfirmPayload,
} from "../edit/RegionSelectOverlay";
// 本文件全部类名已迁到 token 工具类，`mediaNode.css` / `mediaNodePrompt.css`
// 两条 import 随之摘除（同一处理口径——断链不删磁盘文件，等末轮统一清）。

const MEDIA_TYPE_LABELS: Partial<Record<CanvasNodeType, string>> = {
  image: "image",
  video: "video",
  audio: "audio",
  file: "file",
};

/** 元素里能内联显示的类型 → 元素标签。`file` **不在表里**：没有可内联的表示。 */
const INLINE_MEDIA_TAGS = {
  image: "img",
  video: "video",
  audio: "audio",
} as const;

/** 媒体卡卡头缺省名（「空值回落到该类型的默认名」）。
 *  `file` 没有用户可读的类型名，保持原来的「媒体」。 */
export const MEDIA_CARD_FALLBACK_NAMES: Partial<Record<CanvasNodeType, string>> = {
  image: "图片",
  video: "视频",
  audio: "音频",
};
export const MEDIA_CARD_FALLBACK_NAME = "媒体";

export function mediaCardFallbackName(type: CanvasNodeType): string {
  return MEDIA_CARD_FALLBACK_NAMES[type] ?? MEDIA_CARD_FALLBACK_NAME;
}

// ── 卡面状态面（#7／#1，夜班 B4）────────────────────────────
//
// 文案出处（键名逐条标在下面各行）。
// ⚑ B4 对照复核第 3-1／3-2 节更正：**卡面槽位**的键是
// `canvas.multiImage.slotLoading`／`canvas.multiVideo.slotLoading`＝**「生成中…」（U+2026）**
// ⇒ 常量改为 U+2026 版。「排队中...」出处是 `canvas.pending`、
// `queue_paused` 另有专句 `canvas.queuePaused`（先前测试与注释把它锁成"排队中"，一并改齐）。
const FACE_FAILED_TITLE = "生成失败"; // `canvas.generationFailed`
const FACE_RECOVERABLE_TITLE = "结果待恢复"; // `canvas.generationRecovery.title`
const FACE_CONCURRENCY_TITLE = "已达并发上限"; // `canvas.concurrencyLimit.title`（中间档）
const FACE_RECOVERABLE_DESCRIPTION = "系统没有丢掉原任务，会自动核查并补回结果。"; // `canvas.generationRecovery.description`
const FACE_GENERATING_LABEL = "生成中…"; // `multiImage/multiVideo.slotLoading`（U+2026）
const FACE_PENDING_LABEL = "排队中..."; // `canvas.pending`
const FACE_QUEUE_PAUSED_LABEL = "已暂停排队"; // `canvas.queuePaused`（本仓写侧今天还不写这个状态——复核第 3-2 节）
// ⚑「还没生成」是**本仓自定**文案（既有空态与空卡都没有这一句；记录在案）。
const FACE_IDLE_LABEL = "还没生成";
// 空态下一步（P-275 返工）：ui-ux-pro-max Pre-Delivery Checklist 的
// 「错误/空态要给出下一步」——空卡不能只报"还没生成"就把人晾在那儿。
// 两档按卡的类型分流：任务卡指向卡内已有的生成块；没有生成入口的卡不假装有。
const FACE_IDLE_HINT = "想开始生成，先把提示词填好，再点「生成」。";
// 音频卡的生成入口是独立的「生成语音」块（P-109），不是「生成」。
const FACE_IDLE_AUDIO_HINT = "要合成语音，先把提示词填好，再点「生成语音」。";
const FACE_IDLE_NO_ACTION_HINT = "这张卡目前是空的。";
// ★ P-359：**用户建出来的空白媒体卡**（`isEmpty` 顶层哨兵）。
// 它不是"路径缺失"——后者是"文件丢/路径错"的排障面（`MISSING_PATH_HINT` 教用户
// 重新导入）；把用户故意建的空卡画成那句是假话。文案是本仓自定，
// 判据只有"别撒谎、别空白"。
const FACE_EMPTY_LABEL = "空白卡";
const FACE_EMPTY_HINT = "这张卡目前是空的。";
// 后端没给失败原因时的下一步（失败面不许只剩一个标题＋两个按钮）。
// 普通失败档**没有重试钮**（重试只在并发上限＋retryPayload 时画），所以这里
// 不能写"重试"——下一步只能是删卡重建，别指向一个不存在的按钮。
const FACE_FAILED_NO_REASON_DESCRIPTION = "这次失败没有给出原因。可以删掉这张卡，重新建一张。";
const FACE_CONCURRENCY_NO_REASON_DESCRIPTION =
  "现在同时生成的名额满了，可以稍后再试；删掉这张卡重新提交也行。";
//: 失败状态集（`placeholder_lifecycle.py` 的 `STATUS_ERROR`／`STATUS_RECOVERABLE_ERROR`／`STATUS_UNKNOWN`；`constants.ERROR_STATUSES` 那一族）。
const FAILURE_STATUSES = ["error", "recoverable_error", "status_unknown"] as const;
//: 并发上限档的 `errorReason` 码值（后端常量 `GENERATE_ERROR_CODE_CONCURRENCY_LIMIT`，
//: `placeholder_lifecycle.py` 的 `GENERATE_ERROR_CODE_CONCURRENCY_LIMIT`；五道闸过后恒写这一枚值（`build_implicit_concurrency_retry_options` 的 `errorReason`），再经 `fail_placeholder` 的 `patch["errorReason"]` 落节点）。
//: 对应 `variant === "concurrency_limit"`。
const CONCURRENCY_LIMIT_REASON = "concurrency_limit";
//: 在途状态集。
const GENERATING_STATUSES = ["generating", "pending", "queue_paused"] as const;
/** 不可重跑五态（后端 `canvas/group_execution.py` 的 `NON_RESUBMITTABLE_STATUS`；
 *  `NON_RESUBMITTABLE_STATUS`）。
 *
 * ★ 与 `GENERATING_STATUSES` **不是**同一套（在途 3 态 ⊂ 本集 5 态）：`recoverable_error`
 * / `status_unknown` 只在**本集**里——卡在这两档时 `execute_node` 会拒，所以前端
 * 也不许画重试钮（画了就是只会 400 的假按钮）。判据与后端**同一份名单**，别"统一"。 */
const NON_RESUBMITTABLE_STATUS = [
  "pending",
  "generating",
  "loading",
  "recoverable_error",
  "status_unknown",
] as const;
/** 能被执行器拾起的四种类型（后端 `group_execution._REEECUTABLE_NODE_TYPES`）。 */
const REEXECUTABLE_NODE_TYPES = ["image", "video", "audio", "text"] as const;

/** 这张卡现在能不能重跑——前端那一半的 `is_reexecutable_generation_node`
 *  （`canvas/group_execution.py`；后端 `execute_node` 用的是同一个函数）。
 *
 * Why 前端也要这一份：失败卡上画了「重试」就得点得动（「不许造假按钮」）。
 * 判据三条与后端完全同源：类型 ∈ 四种、`model_id` 非空、status 不在五态里。
 * ⚠️ `type` 用节点的 `resolvedType`（`NodeProps.type`），不是 `data.type`。 */
function isReexecutableGenerationNode(
  type: CanvasNodeType,
  data: Record<string, unknown> | undefined,
): boolean {
  if (!(REEXECUTABLE_NODE_TYPES as readonly string[]).includes(type)) return false;
  if (readString(data?.model_id) === "") return false;
  const status = readString(data?.status);
  if (status !== "" && (NON_RESUBMITTABLE_STATUS as readonly string[]).includes(status)) {
    return false;
  }
  return true;
}
const LOADING_TEXT = "加载中…";
const FAILED_TEXT = "加载失败";
const MISSING_PATH_TEXT = "路径缺失";
// 路径缺失的下一步（同上：错误态要可行动）。不提"路径缺失"四个字——那一句是
// 状态标签，重复会在 `getByText(/路径缺失/)` 这类读屏/自动化判据里制造两个同义节点。
const MISSING_PATH_HINT = "这个文件不在工作区，请重新导入；也可以删掉这张卡再做一次。";
// 媒体字节打不开（元素 onError）的下一步：先刷新，仍失败再重新导入。
const MEDIA_LOAD_FAILED_HINT = "文件打不开的话，先刷新画布；如果还是打不开，请重新导入。";

// ── 占位卡动作（P0）─────────────────────────────────────────
//
// 失败面动作区与排队控制（含 `aria-live="polite"`）。
// 文案取中文资源，逐条标键名。
//
// ★ 只启用**真有后端路由**的三条：删除＝`POST /api/canvas/placeholder/cleanup`（204）、
//   停止生成＝`POST /api/generation/cancel`（201，按 `node_id`）、取消排队＝
//   `POST /api/generation-queue/cancel`（201，按 `node_id`）。重试 / 反馈 / 继续排队
//   **没有后端路由**（`/api/generation/.../retry`、上报口、resume 口全仓实读零条）⇒
//   一律 disabled，并把「接口未接」写在卡上（不许造假按钮）。
const PLACEHOLDER_ACTIONS_TESTID = "media-node-placeholder-actions";
const PLACEHOLDER_NOTE_TESTID = "media-node-placeholder-note";
const PLACEHOLDER_DISABLED_REASON_TESTID = "media-node-placeholder-disabled-reason";

// 「删除」「重试」两条文案两组卡共用（`common.delete` / `common.retry`，
//）——占位卡的失败面与**生成卡的失败面**同一套词。
const CARD_DELETE_TEXT = "删除";
const CARD_RETRY_TEXT = "重试";
const PLACEHOLDER_DELETE_UNKNOWN_TEXT = "删除失败占位"; // `canvas.removeLocalPlaceholder`
const PLACEHOLDER_DELETE_BUSY_TEXT = "删除中…";
const PLACEHOLDER_CANCEL_TEXT = "停止生成"; // `canvas.cancelGeneration`
const PLACEHOLDER_CANCEL_BUSY_TEXT = "停止中…";
const PLACEHOLDER_RETRY_BUSY_TEXT = "重试中…"; // `canvas.retryGeneration.retrying`
const CARD_RETRY_BUSY_TEXT = "重试中…";
const PLACEHOLDER_REPORT_TEXT = "反馈"; // `canvas.mediaError.report`
const PLACEHOLDER_QUEUE_CANCEL_TEXT = "取消排队"; // `canvas.queueCancel`
const PLACEHOLDER_QUEUE_CANCEL_BUSY_TEXT = "取消排队中…";
const PLACEHOLDER_QUEUE_RESUME_TEXT = "继续排队"; // `canvas.queueResume`

/** 两条缺路由的动作，原因句直接上屏（禁用要一眼看得见为什么）。
 * ★ P-275-b：「重试」不在这一组了——它已经接了真路由
 *  （`POST /api/generation/retry`），不再有"接口未接"那一句。
 * ★ P-275 返工：原因句从**后端实现口吻**（"接口未接"）改成
 *   **用户下一步**（ui-ux-pro-max：「错误/空态要给出下一步」）。禁用事实不变，
 *   只是不再把后端路由表当作对用户说的话。 */
const PLACEHOLDER_REPORT_UNAVAILABLE_REASON = "反馈功能暂时用不了，这张卡请改用上面的按钮处理。";
const PLACEHOLDER_QUEUE_RESUME_UNAVAILABLE_REASON =
  "恢复排队暂时做不到，可以在画布上删掉这张卡重新提交。";

/** 重试提交成功那一句（`canvas.retryGeneration.submitted`，「已重新提交生成」）。 */
const PLACEHOLDER_RETRIED_TEXT = "生成任务已经重新提交。";

/** 成功回报：说清后端回了什么，不把「点过了」冒充「办成了」。 */
const PLACEHOLDER_DELETED_TEXT = "这张占位卡已经删掉了。";
const PLACEHOLDER_DELETED_UNKNOWN_TEXT = "本地占位已经清掉了。";
const PLACEHOLDER_CANCELLED_TEXT = "已停止生成。";
const PLACEHOLDER_NO_RUNNING_TASK_TEXT = "后端查不到正在跑的任务，节点保持原样。";
const PLACEHOLDER_QUEUE_CANCELLED_TEXT = "排队已经取消，节点转为暂停。";
const PLACEHOLDER_QUEUE_NOT_FOUND_TEXT = "后端没有这条排队记录，节点保持原样。";

/** 动作后那一拉的下场（`CanvasCreateRefresh.pull()` 的四个结局）逐档如实说。 */
const PLACEHOLDER_REFRESH_UNAVAILABLE_NOTE = " 请手动刷新一下：画布刷新通道还没接通。";
const PLACEHOLDER_REFRESH_BLOCKED_NOTE =
  " 因为没有自动刷新（本页还有未保存的改动），保存后请重新加载画布。";
const PLACEHOLDER_REFRESH_SKIPPED_NOTE = " 这次刷新还没排上（也许正赶上保存），请手动刷新查看。";
const PLACEHOLDER_REFRESH_FAILED_PREFIX = " 画布拉取失败：";
const PLACEHOLDER_REFRESH_FAILED_SUFFIX = "——请手动刷新当前页面。";

/** 动作钮的统一皮：quiet 次级钮（`ERROR_ACTION_BUTTON_CLASS` 的 token 版——
 *  细边、浅底、12px 字），图标 14px（`ERROR_ACTION_ICON_CLASS` 的 `size-3.5`）。
 *  ★ P-275 返工：高度从 `size="sm"`（24px）升到 `size="default"`（30px）——24px
 *  低于 ui-ux-pro-max 的触控目标基线，且失败处理是卡上的主要出路，应当比
 *  普通工具钮更「可点」。文字档随按钮档走（13px），不再缩到 12px。 */
const PLACEHOLDER_ACTION_BUTTON_CLASS = "flex-none gap-1 [&_svg]:size-3.5";
/** 删除是破坏性动作：静止保持次级钮（不喧宾夺主），hover 时字色转状态红。 */
const PLACEHOLDER_DESTRUCTIVE_ACTION_CLASS = `${PLACEHOLDER_ACTION_BUTTON_CLASS} hover:text-destructive`;

type PlaceholderActionKind = "delete" | "cancel-generation" | "cancel-queue" | "retry";

function placeholderActionErrorText(error: unknown): string {
  // P-261：已知引擎码/已知原句 → 中文可行动句；未知原因保留原句（不编、不吞）。
  // `GenerationOpsApiError` / `NodeOpsApiError` 的 `code` 一并带进映射，不丢码。
  return failureReasonFromError(error);
}

/** 画布媒体失败时的固定兜底尺寸（`MEDIA_FALLBACK_NODE_SIZE`，笔记第 1.6 节；
 * 第 5 节修正 3：兜底卡要放图标 + 文案，保持原高度会在小节点里挤爆）。 */
const MEDIA_FALLBACK_NODE_SIZE = { width: 350, height: 250 } as const;
// 视频 poster 的目标宽（`/api/thumbnail` 的 `?w=`）：定案 480。
const VIDEO_POSTER_THUMBNAIL_WIDTH = 480;

/** 节点类型 → 共享兜底件的图标档（画布只内联 image/video/audio，其余落通用文件）。 */
function previewKindOf(type: CanvasNodeType): PreviewKind {
  if (type === "image" || type === "video" || type === "audio") return type;
  return "file";
}
// ⚑ A8 更正（约定 #35 划掉不删）：本句原写 `此类型不可内联预览`（B4 时本仓自定）。
// 现在这一格改走 `Preview not supported`（`assetPreview.unsupportedText`）——
// 判据从"节点类型表"换成"后端说读不读得了"（`GET /api/asset/text-preview`），
// 句子由 `TextFilePreview` 自己出。

// 两处状态行共用（出现两次以上就抽常量，不抄两遍类名串）。
// 类型徽章＝胶囊（对样张的胶囊形制：18px 高、999 圆角、secondary 底）；note＝弱化文字档。
const MEDIA_BADGE_CLASS =
  "inline-flex h-[18px] flex-none items-center rounded-full bg-secondary px-2 text-[11px] leading-none text-secondary-foreground";
const MEDIA_NOTE_CLASS = "text-[11px] leading-[1.5] text-muted-foreground";
/** 失败/禁用/动作回执那一档（P-275 返工）：11px 在卡内作为**主反馈**偏小
 *  （状态标签/身份行仍走 11px 的 `MEDIA_NOTE_CLASS`，它们是配角）。
 *  对齐由调用处给（失败面居中、媒体失败提示左对齐），这里只收字号/行高/断词。 */
const MEDIA_FEEDBACK_CLASS = "max-w-full text-[12px] leading-[1.5] break-words";

// ── 提示词块（前端两格）────────────────────────────────────
//
// 埋点名 `popover.prompt-input` 沿用它自己的名字，
// 别另起（同 `canvas.group-button` / `canvas-group-from-menu` 的做法）。
const PROMPT_INPUT_UI_ID = "popover.prompt-input";
const PROMPT_LABEL = "提示词";
const PROMPT_SAVE_TEXT = "保存";
const PROMPT_INPUT_ROWS = 2;
const PROMPT_SAVED_TEXT = "内容已经写进节点，画布会自动落盘。";
/** ★ P-258：画布保存失败时卡面说的话。
 *
 * Why 必须换句、不能继续显示上面那句：`updateNodeData` 回 `true` 只表示"patch 已并进
 * 本地节点、已入队落盘"（`nodeDataWrite.ts` 的契约），它**看不见**随后队列那一发被
 * 服务端拒。E73 现场就是红条（409 STALE）与「已保存到节点上」同屏——两条互相打脸的
 * 实话。保存失败面的来源是 `useCanvasDocument.lastSaveFailed`（与画布横幅同源、
 * 但**关掉横幅不归假**——关横幅只表示"我知道了"，不表示"存上了"）。
 *
 * Why 文案**不点名按钮**（P-258 P2 复核）：只有冲突类失败（409）的横幅才有「重新加载」，
 * 网络/5xx 那类横幅只有「知道了」——卡面写死"重新加载"会指向一个不存在的按钮。
 * 这里只说"见画布上方提示"，动作由横幅按失败种类自己给。 */
const PROMPT_SAVE_FAILED_TEXT = "画布保存失败，内容还没写进磁盘——详情见画布上方提示。";
const PROMPT_NODE_GONE_TEXT = "画布上已经找不到这个节点，所以没能保存。";

/** 保存那一格的下场（一个联合而不是几个布尔：不会出现"又存上又没存上"）。 */
type PromptSaveState = "idle" | "saved" | "node-gone";

// ── 生成块（夜班 B1「单卡能跑」）─────────────────────────────
//
// 埋点名是本仓自定的（入口在卡上，见模块头「生成块」最后一段）。
const GENERATE_BUTTON_TESTID = "media-node-generate";
const GENERATE_NOTE_TESTID = "media-node-generate-note";
const GENERATE_BUTTON_TEXT = "生成";
/** 卡面那枚入口（「点『详细编辑』进居中对话框」）。 */
const MEDIA_DETAIL_OPEN_TEXT = "详细编辑";
/** 选模型写回失败（`updateNodeData` 回 false＝画布上已经没有这张卡）。 */
const MODEL_WRITE_FAILED_TEXT = "画布上已经找不到这个节点，工作流没能选上。";
// ── 单张生成（×N 收口）─────────────────────────────────
//
// 「后面还有 x2 x3 x4 暂时都不要了，一段提示词不会直接生成不一样的可控
// 变体的 只是在抽卡」。之前 ×N 由前端连发 N 个真实请求实现（后端同步口对
// `count>1` 一律 400）；现在 UI 不留 N 入口，点一次只发一发。后端同卡并发的
// `NODE_EXECUTING` 拒绝保留作**防御**（另一窗口/会话仍可能在同一张卡上开跑）。
const GENERATE_BUSY_TEXT = "正在开跑…";
const GENERATE_SUBMITTING_TEXT = "任务已送到生成入口，回执还没回来…";
/** 点击期判据落到 `not-a-task-card` 时的兜底句（正常路径到不了——按钮不给点）。 */
const GENERATE_UNAVAILABLE_TEXT = "当前状态下，这张卡无法生成。";
/** P-484：编辑浮层/对话框还没提交时，底栏「生成」与它**同名同为主 CTA**。
 *  E99 核对：超分浮层已开，落地却是 `POST /api/generate/video`、超分口 0 次——
 *  用户点的是底栏那颗，触发的是重新生成。底栏压住时必须把「哪一件没提交」说出来，
 *  否则禁用本身也会被读成"坏键"。 */
function generateBlockedByEditModeText(label: string): string {
  return `底栏「生成」暂时用不了：请先完成或取消「${label}」。`;
}
/** 底栏那行可见原因的锚（按钮禁用时 title 不出提示，原因必须上屏）。 */
const GENERATE_BLOCKED_BY_EDIT_TESTID = "media-node-generate-blocked-by-edit";

// ★ P-360：提示词是「草稿 ＋ 保存」两步，而生成读的是**已保存**的
// `data.prompt` —— 不点保存就静默用旧值（现场：填了新词、模型收到空/旧值）。
// 负责人定的修法＝**生成入口先 flush**（草稿脏就先落进节点 data，再按草稿发请求）。
// 两句话是本仓自定；判据是"写不进去就不许发"。
const PROMPT_DRAFT_FLUSH_FAILED_TEXT = "提示词没能保存，画布上找不到这张卡；这次请求没有发出。";
const PROMPT_DRAFT_WRITE_UNAVAILABLE_TEXT =
  "提示词写不进去，画布的写入口没接通；这次请求没有发出。";

/** 补拉 resolve 之后认产物最多试几次、每次隔多久（P-284 B）。
 *
 * Why 要重试：`pullAfterCreate` 的 `setNodes` 要等 React Flow 的批次 flush 才在
 * `getNodes()` 里可见——补拉 Promise resolve 的那一拍可能还读不到（本文件红测核对：
 * pull 已调用、下一拍 store 里也有节点，但 `.then` 当场读是空）。5 × 50ms 足够
 * 跨过一帧；上限固定，不会变成常驻轮询。 */
export const REVEAL_PRODUCT_MAX_ATTEMPTS = 5;
export const REVEAL_PRODUCT_RETRY_DELAY_MS = 50;

/** 补拉之后「这次新出现的产物节点」是哪一张（P-284 B）。
 *
 * 判据两格缺一不可：
 * 1. **不在点生成那一刻的快照里**（`knownNodeIds`）——画布上原有的产物不是这次的
 *    （一次生成可能要跑几分钟，期间画布别处还会变）；
 * 2. **有身份凭据**：`assetId`（落盘后由服务端投影到节点顶层）或 `data.path`
 *    （`asset_projection.build_asset_node_data` 无条件写它）。生成任务卡两者都没有，
 *    所以"服务端新建的那张空卡"不会被误认成产物。
 *
 * Why 只回第一个：一次生成的主产物只有一个（`count>1` 在本端被 400 挡掉，
 * `files` 组理论上可多份）。居中到第一个已足够让用户看见"东西出来了"，
 * 其余几份就在它旁边。 */
export function pickFreshGeneratedNodeId(
  nodes: readonly CanvasFlowNode[],
  knownNodeIds: ReadonlySet<string>,
): string | null {
  for (const node of nodes) {
    if (knownNodeIds.has(node.id)) continue;
    if (typeof node.assetId === "string" && node.assetId !== "") return node.id;
    const path = (node.data as Record<string, unknown> | undefined)?.path;
    if (typeof path === "string" && path !== "") return node.id;
  }
  return null;
}

/** 201 之后、状态口还没结算的那一句（P-232c）。
 *
 * **不再**把 201 当终局：后台可能随后失败（E19 的"400-after-201 仍显示已提交"）。
 * 终态由状态口的快照改写这一句；失败时这句**整句被替换**，不残留在卡面上。
 *
 * ★ P-277：**普通用户看不懂的内部标识不上屏**——执行号只在
 * 服务端日志与 201 回执里，卡面只说"正在生成"（「显示"正在生成"就好」）。 */
function generatePollingText(): string {
  return "正在生成…";
}

/** 状态口说 succeeded：执行终态（产物是否已落画布以画布更新为准——同 GroupNode 口径）。
 *
 * ★ P-277：成功与进行中同属"一切正常"，**不带执行号**（同一类内部标识）。失败/unknown
 * ⚑ P-275-a 更正：「失败档 内部编号 不要显示」。上面那句
 * ~~两档仍带执行号~~ 已撤回——五条失败/异常文案现在**一律不带执行号**（普通用户读不懂
 * 的内部标识不上屏；排障要的号只进日志与 201 回执），并按 P-317 三原则压成一句。 */
function generateSucceededText(): string {
  return "刷新一下就能看到产物：这次生成已经完成。";
}
/** 404/410：记录过期/服务重启。**这是"不知道"，不是成功**。 */
function generateStatusUnknownText(): string {
  return "这次生成的状态没能查到，请到画布上确认结果。";
}
/** 失败文案的固定前缀（标题/描述共用：标题已经说「生成失败」，描述只留原因）。 */
const GENERATE_FAILED_PREFIX = "生成失败：";

/** 状态口说 failed、但 `error_message` 是 null（后端没给原因）：照实说没给，不编。 */
function generateFailedWithoutReasonText(): string {
  return `${GENERATE_FAILED_PREFIX}${BACKEND_NO_REASON_COPY}`;
}
/** 失败原因上屏（P-232c 的主判据；P-261 起先过统一映射）。
 *
 * 只留「生成失败：<原因一句>」——原因本身来自后端：已知引擎码/已知原句翻成中文
 * 可行动句，未知原因保留原句。卡面不再包一层括号与执行号。 */
function generateFailedText(reason: string): string {
  return `${GENERATE_FAILED_PREFIX}${failureReasonCopy({ message: reason })}`;
}
/** 失败面描述句：本地失败时 `generateNote` 带着 `生成失败：` 前缀（标题已经说了），
 *  这里剥掉；不是这个前缀的（HTTP 失败/前端闸）直接透传。 */
function failureFaceReasonFromNote(note: string | null): string {
  if (note === null) return "";
  const trimmed = note.trim();
  if (!trimmed.startsWith(GENERATE_FAILED_PREFIX)) return trimmed;
  return trimmed.slice(GENERATE_FAILED_PREFIX.length).trim();
}
/** 连续查不到状态到数收手（阈值与 GroupNode 同源）。
 *
 * ★ 这是"查不到状态"，**不是"生成失败"**：状态口抛错不代表后台这次生成失败
 * （可能只是状态口暂时不可用）。所以落 `unknown`（非红），与 `status=failed` 分开；
 * 只有状态口明确回 `failed` 才走红色告警。 */
function generateStatusPollExhaustedText(): string {
  return "查询到此为止：连着好几次都没拿到生成状态——请到画布上确认结果。";
}
/** 到 5 分钟上限仍在 running：停在"还没跑完"，不当成功。 */
function generatePollTimeoutText(): string {
  return "查询先停下来了：任务迟迟没有跑完——请到画布上确认结果。";
}
/** started 却拿不到执行号（防御性退路）：查不了状态，只能请用户看画布。 */
const GENERATE_NO_EXECUTION_ID_TEXT = "请求已经发出去了，可执行状态查不到——请到画布上确认结果。";

// ── ★ P-358：生成时回显「这次吃了哪几路」 ──────────────────
//
// 「无法验证节点之间能否传参」：连线确实在传（四路参考＋三条加工），
// 缺的是**可见反馈**。回显的计数**只从真实发出去的请求体读**（`clickPlan.body`），
// 不按边数另算一份——`resolveCardGeneration` 是"发什么"的唯一判据，边数在它那里
// 会被去重/过滤/被工作流能力闸改判，另算一份必然与体漂。
const GENERATE_REFERENCES_TESTID = "media-node-generate-references";
const GENERATE_REFERENCES_PREFIX = "本次参考：";
const GENERATE_REFERENCES_UNUSED_PREFIX = "本次生成没有用上上游连线";

/** 回显的路线顺序（固定：图片 → 视频 → 音频 → 文本，读起来与例样一致）。
 *
 * ★ 名词**不在这里另写一份**（e1 口径）：与连线即见的「视频参考」同根，
 * 共用 `edit/connectOps.ts` 的 `CONNECT_MEDIA_NOUNS`——两处显示、一张名词表。 */
const GENERATION_REFERENCE_ROUTES = ["image", "video", "audio", "text"] as const;

/** 语音口那句同形提示（TTS 体里没有参考素材三格）。 */
const SPEECH_REFERENCES_TESTID = "media-node-speech-references";
const SPEECH_REFERENCE_SUPPORT_HINT = "语音生成只认卡上的提示词，不接收参考素材。";

/** 「未参与」那句点名的接收面（按卡类型；视频细分的落点取决于工作流货单）。 */
const GENERATION_REFERENCE_SUPPORT_BY_MEDIA: Record<CardGenerateMedia, string> = {
  image: "参考只收图片；提示词则接受上游文本拼接",
  video: "图片、视频、音频参考是否可用，要看工作流货单；提示词里会一并带上上游的文字。",
  // 生成块的 audio 支永远到不了（判据先 blocked），这里只是把类型补全，与语音口同句。
  audio: SPEECH_REFERENCE_SUPPORT_HINT,
};

/** 本次生成**实际吃进**的参考路线（四路各几路；文本只有 0/1）。 */
export interface GenerationReferenceCounts {
  readonly image: number;
  readonly video: number;
  readonly audio: number;
  readonly text: number;
}

/** 读体里的路径桶条数：非数组/非字符串/空串一律不计（防御：体是外部输入那一侧）。 */
function referencePathCount(value: unknown): number {
  if (!Array.isArray(value)) return 0;
  return value.filter((item) => typeof item === "string" && item.trim() !== "").length;
}

/**
 * 从**真实发出去的体**里数参考路线（P-358 的唯一计数口径）。
 *
 * - 图片/视频/音频：体里对应那三个路径桶的条数（`resolveCardGeneration` 已滤空串）；
 * - 文本：上游文本正文**确实拼进了 prompt** 才算一路——不只看"有没有正文"，
 *   还要在最终 `prompt` 里找得到它（`composePromptWithReferenceText` 原值内嵌）。
 *
 * `body` 收 `unknown`：调用方给的是 DTO 体，这里按外部输入做防御性取值。
 */
export function summarizeGenerationReferences(
  body: unknown,
  upstreamTextContent: string,
): GenerationReferenceCounts {
  const record =
    typeof body === "object" && body !== null ? (body as Record<string, unknown>) : {};
  const prompt = typeof record.prompt === "string" ? record.prompt : "";
  const trimmedText = typeof upstreamTextContent === "string" ? upstreamTextContent.trim() : "";
  return {
    image: referencePathCount(record.image_paths),
    video: referencePathCount(record.video_paths),
    audio: referencePathCount(record.audio_paths),
    text: trimmedText !== "" && prompt.includes(trimmedText) ? 1 : 0,
  };
}

/** 「本次参考：图片 2、视频 1、…」；一路都没吃 ⇒ `null`（由调用方决定说不说"未参与"）。 */
export function formatGenerationReferencesCount(
  counts: GenerationReferenceCounts,
): string | null {
  const parts: string[] = [];
  for (const route of GENERATION_REFERENCE_ROUTES) {
    const count = counts[route];
    if (count > 0) parts.push(`${CONNECT_MEDIA_NOUNS[route]} ${count}`);
  }
  return parts.length === 0 ? null : `${GENERATE_REFERENCES_PREFIX}${parts.join("、")}`;
}

/** 连了边却一路都没吃进体时的回显：**不静默**，点名这张卡只吃什么。 */
export function formatGenerationReferencesUnused(supportHint: string): string {
  return `${GENERATE_REFERENCES_UNUSED_PREFIX}。该模型能接收的内容有限，只有这些：${supportHint}。`;
}

/** 生成那一格的下场。`polling` = 201 已回、状态口尚未结算（P-232c）。 */
type GenerateRunState =
  | "idle"
  | "submitting"
  | "polling"
  | "succeeded"
  | "unknown"
  | "failed";

// ── 语音块（P-109）─────────────────────────────────────────
//
// 为什么不复用 `resolveCardGeneration`、为什么不带 `model_id`、`backend:"auto"`
// 由谁选轨——三条都在模块头「语音块（P-109）」里。这里只放卡片这一头要用的词。
const SPEECH_BUTTON_TESTID = "media-node-speech";
const SPEECH_RETRY_TESTID = "media-node-speech-retry";
const SPEECH_NOTE_TESTID = "media-node-speech-note";
const SPEECH_BLOCK_TESTID = "media-node-speech-block";
/** 生成块里的**只读**当前音色行（唯一选择面在下方「音色」面板，用户复核）。 */
const SPEECH_CURRENT_VOICE_TESTID = "media-node-speech-current-voice";
/** 「用服务端默认」重置口（清空 voiceId/voice_id 双键；不是第二个选择器）。 */
const SPEECH_USE_DEFAULT_VOICE_TESTID = "media-node-voice-use-default";
const SPEECH_VOICE_WRITE_ERROR_TESTID = "media-node-speech-voice-write-error";
const SPEECH_DEFAULT_VOICE_LABEL = "服务端默认";
const SPEECH_VOICE_CHANGE_HINT = "到下方「音色」面板重新选择";
const SPEECH_USE_DEFAULT_VOICE_TEXT = "恢复为服务端默认音色";
const SPEECH_BUTTON_TEXT = "生成语音";
const SPEECH_RETRY_TEXT = "重新生成";
const SPEECH_RUNNING_TEXT = "正在合成…";
/** 语音口的保留字：服务端按 env `TTS_PROVIDER` 解析成当前轨（见模块头）。 */
const SPEECH_BACKEND_AUTO = "auto";
/** 文件名前缀：产物落 `<workspace>/audio/txt2audio-<nodeId>.mp3` 一族（后端补扩展名）。 */
const SPEECH_FILENAME_PREFIX = "txt2audio-";
const SPEECH_PROMPT_REQUIRED_REASON = "得先写好要念的文字（提示词），语音才能合成。";
/** 音色写回失败那句（`updateNodeData` 回 false＝画布上已经没有这个节点）。 */
const VOICE_WRITE_FAILED_TEXT = "画布上已经找不到这个节点，音色没能保存。";
/** 音色从模型台迁入素材库后，卡内只留一枚**管理入口**——选择面在下方
 * 「音色」面板（收敛：原来卡内那枚 `VoiceSelect` 与面板/参数下拉三处并存，
 *  现在只留面板一个选择器），管理（浏览/声音克隆/设计/去噪）仍去素材库-音色。 */
const MANAGE_VOICES_TEXT = "管理音色";
const MANAGE_VOICES_TESTID = "media-node-manage-voices";
const MANAGE_VOICES_UI_ID = "media-node.manage-voices";

/** 成功那一句：**必须**带"刷新可见"——后端已入册回画布，本版没有推送层。 */
function speechSubmittedText(outputPath: string): string {
  return `${outputPath} 已经合成好了，成品也回到画布了，刷新一下就能看到。`;
}

/** 语音那一格的下场。 */
type SpeechRunState = "idle" | "submitting" | "done" | "failed";

// ── 图片小件块（夜班 B2）────────────────────────────────────
//
// 三条的名字在 `edit/cardEdit.ts` 的 `CARD_EDIT_LABELS`（按钮与用例共用一处）。
const CARD_EDIT_OPS: readonly CardEditOp[] = ["remove-bg", "erase", "sr"];const EDIT_RUNNING_LABEL = "正在跑…";
const EDIT_NOTE_TESTID = "media-node-edit-note";
/** 跑着时的提示（两条块共用一句，跑哪条写在句子里）。 */
function editRunningText(op: AnyCardEditOp): string {
  return `「${cardEditLabel(op)}」正在处理…`;
}
/** P-53：成功回体里「收下但不生效」的参数要在卡面上说清。
 *
 * Why 不能只藏在回体里：用户点了「超分」、界面回「完成」——如果 `tool_version`
 * 根本没生效却没人说，那就是"以为改了、其实没改"的静默。原因文案来自货单，
 * 这里只负责直接拼上去（不改写）。
 */
function editIgnoredText(ignored: Record<string, string>): string {
  const entries = Object.entries(ignored);
  if (entries.length === 0) return "";
  return `；这次没起作用的有：${entries
    .map(([name, reason]) => `${name}（${reason}）`)
    .join("、")}`;
}

/** 成功那一句：**同步口**——跑完才回，成品已入册回画布；无推送层 ⇒ 必须带"刷新可见"。
 *
 * `notice`：本次产物**口径**的一句（如去背景的白底/无 alpha，见
 * `REMOVE_BG_OPAQUE_OUTPUT_NOTE`）——与 `ignored`（参数没生效）分开摆，别混成一种话。 */
function editDoneText(
  label: string,
  outputPath: string,
  ignored: Record<string, string> = {},
  notice = "",
): string {
  return `「${label}」已经跑完；产物在 ${outputPath}。成品回到画布了，刷新一下即可看到。${notice}${editIgnoredText(ignored)}`;
}

/** P-358：加工结果行末尾补「主／上游」一句；空串＝不补（不显示一个只有标签的半句）。 */
function appendConnectInputSummary(note: string, summary: string): string {
  return summary === "" ? note : `${note} ${summary}`;
}

/** 图片小件那一格的下场（与生成块同形，但三条共用一格"当前跑的是谁"）。 */
type EditRunState = "idle" | "running" | "done" | "failed";

// ── B14：卡片上这批 op 的名字（跑着那句与完成那句共用一处）──────────────
//
// Why 一个查表函数而不是两张表各写一份：三处要用（跑着／完成／按钮），
// 少一次"改了按钮名忘了改提示语"的机会（DRY，同 `CARD_EDIT_LABELS` 的 Why）。
type AnyCardEditOp = CardEditOp | CardMediaEditOp | CardVideoEditOp;

function cardEditLabel(op: AnyCardEditOp): string {
  return op in CARD_EDIT_LABELS
    ? CARD_EDIT_LABELS[op as CardEditOp]
    : MEDIA_EDIT_LABELS[op as CardMediaEditOp | CardVideoEditOp];
}

/** 卡上那个名字（`data.name`）——扩图那一层拿它做框上那行说明。 */
function readCardName(data: Record<string, unknown> | undefined): string | null {
  const name = data?.name;
  return typeof name === "string" && name.trim() !== "" ? name : null;
}

/** 图片编辑工具每颗钮的「输入从哪来」小字（编辑工具区写清输入来源）。 */
const IMAGE_EDIT_INPUT_NOTES: Partial<Record<AnyCardEditOp, string>> = {
  "remove-bg": "不发提示词，直接按固定指令处理这张卡的图片。",
  erase: "框出想擦掉的位置（先打开框选层）",
  sr: "对本卡图片做直接放大",
  "layer-decompose": "在参数窗里填写拆分描述",
  redraw: "圈出要重画的区域（先打开框选层）",
  "text-edit": "先打开框选层；要改的文字可圈出来，也可以不圈",
  outpaint: "在扩图模式层里拖动边缘扩大画面，想写提示词也可以",
  "move-object": "在参数窗里填写移动位置的说明",
};
/** 每颗钮下面那行小字的 id（P-453：禁用理由用 `aria-describedby` 指到可见文本）。 */
function imageEditNoteId(op: AnyCardEditOp): string {
  return `media-node-edit-${op}-note`;
}

/** 编辑工具区顶部那句（讲清与提示词的关系——「编辑工具这里是共用一个提示词框吗」）。
 *
 * P-318：扩图有自己的一格（模式层里的提示词框）⇒ 算进"打开的窗里输入"；去背的产品 DTO
 * 只收 `image_path/source_node_id/filename`（货单虽有 `prompt -> pos.text`，路由不接），
 * 是固定指令 ⇒ 明说不读提示词（不假装卡面上方那格能生效）。
 *
 * P-453：移动对象那句跟着灰度开关走——关着说「暂不可用」，开回后并进"打开的窗里输入"，
 * 不让帮助句和按钮状态各说各话。 */
function imageEditInputSummary(moveObjectEnabled: boolean): string {
  const windowInput = moveObjectEnabled
    ? "重绘、文字编辑、扩图和移动对象的输入，都在打开的窗里完成"
    : `重绘、文字编辑和扩图的输入请统一在打开的窗里填写完成；移动对象${MOVE_OBJECT_DISABLED_REASON}`;
  return `上方那格提示词对编辑工具不起作用；${windowInput}。去背景是固定指令，不碰提示词。图层拆分沿用卡面「提示词」——在拆分窗里改了会直接同步回卡面。`;
}
const VIDEO_EDIT_INPUT_SUMMARY =
  "超分、分离音频、字幕会直接处理本卡（或上游）的素材；若走连线加工，得先把素材卡接到本卡。";

/** 视频那一块的埋点（与图片那块分开——两块不会同屏，但排查时要能分清）。 */
const VIDEO_EDIT_NOTE_TESTID = "media-node-edit-video-note";
const VIDEO_EDIT_BLOCK_TESTID = "media-node-edit-video";
const ASR_LANGUAGE_SELECT_TESTID = "media-node-edit-asr-language";
/** 音频卡「连线加工」块（P-304：音频只有拼接；与视频块的埋点分开）。 */
const AUDIO_CONNECT_BLOCK_TESTID = "media-node-edit-audio";
const AUDIO_EDIT_NOTE_TESTID = "media-node-edit-audio-note";
/** P-363：对口型「未开放」常驻标记（卡面徽标，不欠 hover）。 */
const LIP_SYNC_UNAVAILABLE_BADGE_TESTID = "media-node-edit-lip-sync-unavailable";
/** ★ P-358 第二步：连线即见——目标卡上的入边作用清单（连上就出现，不点任何按钮）。 */
export const CONNECT_FEEDBACK_TESTID = "media-node-connect-feedback";

type MediaLoadState = "loading" | "loaded" | "failed";

function readString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** 非空字符串才算"有值"——节点 id 别名那一路的 assetId 收窄（与 `cardReferences`
 * 的 path 收窄同一把标准）。 */
function readNonEmptyString(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

/** 旧式节点 id 里分隔"资产 id"与"克隆节点 id"的字符（`parseNodeId`，
 *：`id.lastIndexOf("~")`；后端同名常量 `_NODE_ID_CLONE_SEPARATOR`）。 */
const NODE_ID_CLONE_SEPARATOR = "~";

/** `data.referenceImageIds` / `data.referenceVideoIds` / `data.referenceAudioIds`
 *（持久化在节点上的参考素材 id 表）→ resolver 的入参形状。
 *
 * 非数组 ⇒ 按缺席处理（工程规范 #6：外部输入先校验；与 `cardReferences.ts` 差异 3
 * 同一口径）。元素非字符串 ⇒ 换成 `undefined` **保留位置**——图片 resolver 的
 * "位置对齐"分支要靠空位判断。
 */
function readReferenceIds(
  value: unknown,
): readonly (string | null | undefined)[] | undefined {
  if (!Array.isArray(value)) return undefined;
  return value.map((item) => (typeof item === "string" ? item : undefined));
}

/**
 * 上游文本节点 → 正文合并串（单卡生成传参）。
 *
 * 三处按复核整改：
 * 1. **选择判据交给 `resolveReferenceTexts`**：
 *    入边先查资产表命中 text 就 continue、未命中回落节点 `data.path`。
 *    逐 source 调它，是为了保住**读正文用的 nodeId**——本仓正文口按 nodeId 读
 *    （`textContentApi.ts` 的既有差异）。
 * 2. **按 path 去重**（`loadReferenceTextContent`：
 *    `[...new Set(paths.filter((path) => !!path))]`）——两个文本节点指向同一文件只拼一次。
 * 3. **并行读取**（工程规范 #8 禁循环内 I/O），
 *    `Promise.all` 保序 ⇒ 拼接顺序仍是 source 顺序。
 *
 * 读失败**抛出**——不静默降级成"没带参考"（本仓对普通路径失败更严，
 * 记录在模块头；这条正是复核要求"其中一条读失败仍报错且不发请求"）。
 */
export async function loadUpstreamTextContent(
  sourceIds: readonly string[],
  getNodeById: (nodeId: string) => CanvasFlowNode | undefined,
  client: TextContentClient,
  lookupAssetMeta?: CardReferenceAssetLookup,
): Promise<string> {
  // 选择 + 按 path 去重：逐 source 解析（保留 nodeId），path 当去重键。
  const selected: Array<{ nodeId: string; path: string }> = [];
  const seenPaths = new Set<string>();
  for (const sourceId of sourceIds) {
    const [path] = resolveReferenceTexts(
      [sourceId],
      undefined,
      lookupAssetMeta,
      getNodeById,
    );
    if (path === undefined || seenPaths.has(path)) continue;
    seenPaths.add(path);
    selected.push({ nodeId: sourceId, path });
  }
  if (selected.length === 0) return "";

  // 并行读；Promise.all 保序。任一条失败 ⇒ 整条 reject（调用方据此不发请求）。
  const contents = await Promise.all(
    selected.map(async ({ nodeId }) => {
      try {
        return (await client.loadTextContent(nodeId)).trim();
      } catch (error) {
        // P-261：内层原因先过统一映射（已知原因说人话），外层保留"读哪个节点"的上下文。
        throw new Error(
          `上游文本节点「${nodeId}」这次读取没有成功，具体的失败原因在下面：${failureReasonFromError(error)}`,
        );
      }
    }),
  );
  return contents.filter((content) => content.length > 0).join("\n\n");
}

/** 媒体元素 —— 库给的最少属性；`controls` 让音视频可操作。
 *
 * ## A8：两个 `src` 换了来源、视频多一个封面
 *
 * - **视频**：`src` 走 `/api/asset/video-playback`（"Browser-compatible
 *   H.264/AAC MP4 for canvas playback"），`poster` 走 `/api/thumbnail/{path}`
 *   （**视频与音频**的缩略图口）。长视频因此拿到"转码流 + 抽帧封面"，
 *   不再直接吃原始字节。
 * - **音频**：`src` 仍是 `/files/{path}`，波形另挂（`AudioWaveform`）。
 * - **图片**：不动——图片缩略图走 `/files/{path}?w=` 那条路（sharp），
 *   不是 `/api/thumbnail/`（后者只收视频/音频，`thumbnail.py` 模块头）。
 */
function MediaElement({
  tag,
  src,
  poster,
  onLoaded,
  onFailed,
  onPlayStateChange,
  fillVisibleArea = false,
}: {
  tag: "img" | "video" | "audio";
  src: string;
  /** 只有视频用（`<video poster>`）：一张抽帧封面，加载完成前先把它顶上。 */
  poster?: string;
  onLoaded: () => void;
  onFailed: () => void;
  /** 只有视频用：播放/暂停翻一下（悬停预览层靠它决定要不要让位）。 */
  onPlayStateChange?: (playing: boolean) => void;
  /** 静态图片卡：图元**填满卡体可视区、可收缩**——撤掉
   * `min-h-[120px]`／`max-h-[260px]` 两个固定档。Why 卡上那排固定高度的控件
   * （提示词/编辑钮）不缩，滚动又撤了 ⇒ 高度只能从图这一档出：剩余多少占多少，
   * `object-contain` 不变形；细节靠点击放大层看。**只给静态图片卡**：任务卡保留
   * 固定档＋卡内滚动（P-231 生成钮可达性），视频/音频不在此令内。 */
  fillVisibleArea?: boolean;
}) {
  const shared = {
    src,
    // 媒体块：占满可用高度、`object-contain` 不变形。Why 两个高度档要留着
    //（旧皮 `mediaNode.css` 的同一段注释，值不变）：非群组节点没有显式尺寸，
    // 只写 `flex-1 min-h-0` 时一张还没出固有尺寸的 `<img>` 会把框塌成 0 高；
    // 上限则是反面——大图不该把节点撑满视口。`fillVisibleArea` 那档是这条规矩的
    // **例外**，前提是静态图片卡盘上有显式尺寸（350×250 一族）——塌陷前提不成立。
    className: fillVisibleArea
      ? "min-h-0 w-full flex-1 rounded-sm bg-background object-contain"
      : "min-h-[120px] max-h-[260px] w-full flex-1 rounded-sm bg-background object-contain",
    onLoad: onLoaded,
    onError: onFailed,
    "data-testid": "media-node-element",
  } as const;
  if (tag === "img") {
    // Why `alt` 给空串：文件名已经在节点头部显示，重复念一遍对读屏是噪声。
    return <img {...shared} alt="" />;
  }
  if (tag === "video") {
    return (
      <video
        {...shared}
        poster={poster}
        controls
        preload="metadata"
        // `onLoad` 对 `<video>` 不保证触发（HTMLMediaElement 发的是 loadeddata 那一族）；
        // 两条都挂：单测仍用 `fireEvent.load`，真机靠 `onLoadedData` 摘掉骨架。
        onLoadedData={onLoaded}
        onPlay={() => onPlayStateChange?.(true)}
        onPause={() => onPlayStateChange?.(false)}
        onEnded={() => onPlayStateChange?.(false)}
      />
    );
  }
  return <audio {...shared} controls preload="metadata" onLoadedData={onLoaded} />;
}

// ── 媒体放大查看层（滚轮缩放 ＋ 拖拽平移 ＋ 图片/视频同源）──
//
// 「需要查看的内容可以点击放大」：卡上的缩略尺寸看不见细节，点一下开**只读**的
// 放大层。三件配套（Esc／点遮罩／关闭钮）都是关——Esc 与点遮罩是 Radix Dialog
// 的默认行为（素坯 `ui/dialog.tsx`），本文件只补关闭钮与测试锚。Why 走 Radix 而不是
// 手写 fixed 遮罩：焦点环、aria、滚动锁定这些模态可访问性不必重造。
// ★ 层里**滚轮**改缩放档、**按住拖**改平移档——
//   大图放大后必须能看清任意角落；视频与图片进同一扇层（卡面右上角统一放大钮）。
const IMAGE_LIGHTBOX_TESTID = "media-node-image-lightbox";
const IMAGE_LIGHTBOX_CLOSE_TESTID = "media-node-image-lightbox-close";
const IMAGE_LIGHTBOX_CLOSE_LABEL = "关闭放大图";
/** 详情窗预览位里的放大入口（P-398：窗内必须有一枚**看得见**的钮，不能只靠点图）。
 *  只有图片卡画它——视频自带播放控件、音频波形不是可放大的画面，不造假入口。 */
export const DETAIL_ZOOM_OPEN_TESTID = "media-node-detail-zoom-open";
const DETAIL_ZOOM_OPEN_LABEL = "放大预览";
/** 卡面右上角那枚统一的放大钮（图片/视频卡都有；空白卡没有可放大的东西不画）。 */
export const ZOOM_OPEN_TESTID = "media-node-zoom-open";
const ZOOM_OPEN_LABEL = "放大查看";
/** 缩放档的上下限与每档倍率（滚轮一格 ≈ 1.15×）。 */
const ZOOM_SCALE_MIN = 0.25;
const ZOOM_SCALE_MAX = 8;
const ZOOM_SCALE_STEP = 1.15;
/** 平移档安全界（px）：超过这个距离就是"把图拖丢"，钳回来还能找得到。 */
const ZOOM_PAN_LIMIT_PX = 20000;

function MediaZoomLightbox({
  kind,
  src,
  poster,
  alt,
  onClose,
}: {
  kind: "img" | "video";
  src: string;
  /** 只有视频用（`<video poster>`）：开层先把抽帧封面顶上。 */
  poster?: string;
  alt: string;
  onClose: () => void;
}) {
  const [scale, setScale] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const dragRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    originX: number;
    originY: number;
  } | null>(null);

  // 滚轮改缩放档。Why 用 React 的 `onWheel` 而不是原生非被动监听：Radix 的
  // `DialogContent` 挂载晚于本组件 effect（真机/测试同一条时序），一次性 effect 里
  // 读 `ref.current` 拿到的是 null，监听永远挂不上（本次红测逮到）。模态层已经
  // 由 Radix 锁住 body 滚动（`react-remove-scroll`），这里不需要 `preventDefault`。
  const handleWheel = (event: React.WheelEvent<HTMLDivElement>): void => {
    event.stopPropagation();
    setScale((current) => {
      const next = event.deltaY < 0 ? current * ZOOM_SCALE_STEP : current / ZOOM_SCALE_STEP;
      return Math.min(ZOOM_SCALE_MAX, Math.max(ZOOM_SCALE_MIN, next));
    });
  };

  const clampPan = (value: number): number =>
    Math.max(-ZOOM_PAN_LIMIT_PX, Math.min(ZOOM_PAN_LIMIT_PX, value));

  const handlePointerDown = (event: React.PointerEvent<HTMLElement>): void => {
    // 拖的是图/视频本身，不是层：别把点击穿到遮罩上变成"点遮罩关闭"。
    event.stopPropagation();
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originX: offset.x,
      originY: offset.y,
    };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };
  const handlePointerMove = (event: React.PointerEvent<HTMLElement>): void => {
    const drag = dragRef.current;
    if (drag === null || drag.pointerId !== event.pointerId) return;
    setOffset({
      x: clampPan(drag.originX + event.clientX - drag.startX),
      y: clampPan(drag.originY + event.clientY - drag.startY),
    });
  };
  const handlePointerUp = (event: React.PointerEvent<HTMLElement>): void => {
    if (dragRef.current?.pointerId === event.pointerId) dragRef.current = null;
  };

  const mediaTransform = `translate(${offset.x}px, ${offset.y}px) scale(${scale})`;
  const mediaPointerHandlers = {
    onPointerDown: handlePointerDown,
    onPointerMove: handlePointerMove,
    onPointerUp: handlePointerUp,
    // 图片缺省会触发 HTML5 原生拖出/拖放——在放大层里"拖"是平移，不是拖图。
    draggable: false,
  } as const;

  return (
    // `open` 常开（挂载即显示，卸载即关闭）——开合由宿主挂/卸本文件决定。
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogPortal>
        {/* Why 遮罩上再挂一手 onClick：Radix 模态对「外点关闭」走的是
            disableOutsidePointerEvents 的重定向路径，jsdom 下不触发（自动化看不见关）；
            显式 onClick 让「点遮罩＝关」不依赖那条路径。真机上两条路等价、幂等。 */}
        <DialogOverlay onClick={onClose} className={IMAGE_LIGHTBOX_Z_CLASS} />
        {/* 素坯的纸白皮（bg-popover／border／shadow-pop／p-6）对放大层是噪声：
            这里是「一张图浮在遮罩上」，纸皮整件撤掉。层本身满视口，缩放/平移的舞台
            （stage）再收一层 90vw/85vh 的兜底，超出的部分裁掉（overflow-hidden）。 */}
        <DialogContent
          // `overlayProps`：DialogContent 内部还会再渲染一层遮罩（`ui/dialog.tsx`），
          // 那一层也必须同档抬上来——只抬外层遮罩会在详情框上留一条没压暗的边。
          overlayProps={{ className: IMAGE_LIGHTBOX_Z_CLASS }}
          className={`${IMAGE_LIGHTBOX_Z_CLASS} h-[85vh] w-[90vw] max-w-none overflow-hidden border-0 bg-transparent p-0 shadow-none`}
          aria-label={alt}
          aria-describedby={undefined}
          data-testid={IMAGE_LIGHTBOX_TESTID}
        >
          <div
            data-zoom-stage
            data-zoom-scale={scale}
            onWheel={handleWheel}
            className="flex h-full w-full cursor-grab items-center justify-center overflow-hidden active:cursor-grabbing"
          >
            {kind === "img" ? (
              <img
                src={src}
                alt={alt}
                className="max-h-full max-w-full object-contain"
                style={{ transform: mediaTransform }}
                data-testid="media-node-image-lightbox-img"
                {...mediaPointerHandlers}
              />
            ) : (
              <video
                src={src}
                poster={poster}
                controls
                playsInline
                className="max-h-full max-w-full object-contain"
                style={{ transform: mediaTransform }}
                data-testid="media-node-zoom-video"
                {...mediaPointerHandlers}
              />
            )}
          </div>
          <Button
            type="button"
            variant="secondary"
            size="icon"
            className="absolute right-1 top-1 size-7 border border-border bg-card text-foreground shadow-sm hover:bg-secondary"
            data-testid={IMAGE_LIGHTBOX_CLOSE_TESTID}
            aria-label={IMAGE_LIGHTBOX_CLOSE_LABEL}
            onClick={onClose}
          >
            <X />
          </Button>
        </DialogContent>
      </DialogPortal>
    </Dialog>
  );
}

/**
 * P-461-B：schema 路径的提交体出口——旧原始键不注入（本段不清理卡上旧数据）。
 *
 * 只在当前工作流行带 schema 时生效：`115.aspect_ratio` 这类键约定拼写（以及任何
 * 数字节点 id 开头的绑定键）不进请求体；没有 schema 的旧卡行为一个字不改。
 * 非字符串值理论上已被 `cardGeneration.normalizeCardParams` 拦下；这里再防御一次
 * （形状不对就直接返回，不猜）。
 */
function stripSchemaBindingParamsFromBody(
  body: Record<string, unknown>,
  schema: ParamSchemaView | undefined,
): Record<string, unknown> {
  if (schema === undefined) return body;
  const rawParams = body.params;
  if (typeof rawParams !== "object" || rawParams === null || Array.isArray(rawParams)) {
    return body;
  }
  const params: Record<string, string> = {};
  for (const [key, value] of Object.entries(rawParams)) {
    if (typeof value !== "string") return body;
    params[key] = value;
  }
  const stripped = stripSchemaBindingKeys(params, schema);
  return stripped === params ? body : { ...body, params: stripped };
}

/** P-453：`moveObjectEnabled` 是**注入缝**（缺省＝`MOVE_OBJECT_ENABLED` 常量）——
 * 灰度期测试用它覆盖开关、走一遍"开回"那条路；生产不传＝按常量，不污染默认。 */
export interface MediaNodeProps extends NodeProps<CanvasFlowNode> {
  readonly moveObjectEnabled?: boolean;
}

export function MediaNode({
  id,
  data,
  type,
  selected,
  width,
  height,
  moveObjectEnabled = MOVE_OBJECT_ENABLED,
}: MediaNodeProps) {
  const [loadState, setLoadState] = useState<MediaLoadState>("loading");
  // A8：悬停预览层的两个开关（悬停才出现）。`videoPlaying` 那半是
  // **本仓加的让位规则**：真播放器一响，
  // 悬停层就撤——否则它会盖着一台正在出声的播放器，用户看到的画面与听到的对不上。
  const [hovered, setHovered] = useState(false);
  const [videoPlaying, setVideoPlaying] = useState(false);
  // 音频卡的波形/播放机械在 `nodes/AudioStage.tsx`（卡面与详情窗共用同一件；
  // 含空白卡的占位波形与禁用播放钮）。
  // 图片放大查看层（见 `MediaZoomLightbox`）：开＝浮层挂上。
  // ★ 视频也走这扇层（卡面右上角统一放大钮），状态名照旧不改（注释锚）。
  const [imageZoomOpen, setImageZoomOpen] = useState(false);
  // 关层后的焦点归处（P-398）：详情窗里打开时回那枚「放大预览」钮。
  // Why 打开时记、而不是关时猜：层一开，焦点已被 Radix 挪进层里，关时再找"谁开的"找不到。
  const zoomReturnFocusRef = useRef<HTMLElement | null>(null);
  // 按下点坐标（点击 vs 拖卡的守门）：浏览器在「按下→拖卡→松手」后仍会在原元素上
  // 派发 click，没有这道闸，拖完卡的松手那一下会误开放大层。fireEvent.click 这类
  // 没有前置 pointerdown 的合成点击（自动化/测试）不记坐标 ⇒ 视为点击放行。
  const imageZoomPressPointRef = useRef<{ x: number; y: number } | null>(null);
  // 标签胶囊：节点组件自己把 `tagIds` 喂给节点头部。
  // 这条链是 id → 节点上的 assetId → 资产表的 tagIds → 名册解析（见 `tags/NodeTagLabels.tsx`）。
  const tags = useNodeTags(id, data as Record<string, unknown> | undefined);
  const path = readString(data?.path);
  // NodeProps 把 type 定为 string | undefined；实际值就是节点文档的 type（CanvasNodeType）。
  const resolvedType = (type ?? "file") as CanvasNodeType;
  const fallbackName = mediaCardFallbackName(resolvedType);
  const name = readString(data?.name) || fallbackName;
  const badge = MEDIA_TYPE_LABELS[resolvedType] ?? "file";
  const inlineTag = INLINE_MEDIA_TAGS[resolvedType as keyof typeof INLINE_MEDIA_TAGS];

  // 换路径/换类型 ⇒ 回到 loading：否则上一张的 `failed`/`loaded` 会串到新源上
  //（共享件 `PreviewImage` 也按 src 重置，两处同一口径）。
  useEffect(() => {
    setLoadState("loading");
  }, [path, resolvedType]);

  // P-398：关放大层后把焦点还给打开它的钮（详情窗里的「放大预览」/ 卡面放大钮）。
  // Why 不在 onClose 里同步 focus、也不交给 Radix 的 onCloseAutoFocus：
  // 本层是「常开 Dialog ＋ 宿主卸载」，卸载路径不跑 Radix 的关闭焦点链；而它的
  // FocusScope 会在卸载后 `setTimeout(0)` 把焦点回收到上层（详情框容器）。本 effect
  // 在提交后排一个 0ms——排在 Radix 那个之后，最后落点才是用户按的那枚钮。
  useEffect(() => {
    if (imageZoomOpen) return;
    const target = zoomReturnFocusRef.current;
    if (target === null || !target.isConnected) return;
    const timer = window.setTimeout(() => {
      if (target.isConnected) target.focus();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [imageZoomOpen]);

  // ── 卡面状态面（#7／#1，夜班 B4）─────────────────────────
  //
  // `data.status`/`data.errorMessage` 是**占位生命周期**写的那两格（B3 之后：跑失败 ⇒
  // `status:"error"` ＋ `errorMessage` 那句后端原因）。卡面按它换脸（P-261：错误原因
  // 上屏前过 `canvas/errorCopy.ts` 的统一映射）：
  // 失败 ⇒ 整幅失败面（#1「失败跳脸」）；
  // 在途 ⇒ 转圈＋生成中/排队中（#7 的 loading 半）；都没有且无 path ⇒ 空卡面
  // （#7：占位图标＋身份行——现场卡面只见「媒体＋file＋路径缺失」）。
  const nodeStatus = readString(data?.status);
  const nodeErrorMessage = readString(data?.errorMessage);
  // 并发上限档的判据格：`errorReason` 是后端 `fail_placeholder` 落进节点 data 的那一格
  //（`placeholder_lifecycle.py` 的 `fail_placeholder` 写入的 `errorReason`，码值恒为 `concurrency_limit`）。
  const nodeErrorReason = readString(data?.errorReason);
  // 身份行：插件卡取绑定工作流名（现场那一格：`currentWorkflowId/Name` 前端之前零消费），
  // 任务卡回落到 `model_id`。两格都空 ⇒ 不是"有身份的空卡"，走原来的路径缺失面。
  const workflowIdentity =
    readString(data?.currentWorkflowName) ||
    readString(data?.currentWorkflowId) ||
    readString(data?.model_id);
  // 「详细编辑」窗的开关。卡面只留媒体与这一枚入口；
  // 窗里承载本组件原有的全部块（同一批 handler/state）。
  const [detailOpen, setDetailOpen] = useState(false);
  // 卡面工具条上的模型摘要：有 `model_id` 就显示它（清单到了再换货单 title，
  // 见 `resolveCardModelDisplayName` 的同一把标准——找不到就直接显示 id，不冒充）。
  const modelIdOnCard = readString(data?.model_id).trim();
  // 卡面摘要：任务卡显示模型（清单到了换货单 title）；插件卡回落到绑定的工作流名
  //（与 `workflowIdentity` 同一条取值链——身份不能因为"简洁空态"就整条消失）。
  const modelSummarySource =
    modelIdOnCard !== ""
      ? modelIdOnCard
      : readString(data?.currentWorkflowName) || readString(data?.currentWorkflowId);
  const modelSummary = modelSummarySource === "" ? null : modelSummarySource;
  // ★ P-359：**用户建出来的空白媒体卡**（P-271 空节点那一路）。
  // `isEmpty` 是节点**顶层**哨兵（不是 `data.isEmpty`；
  // 见 `generation_task_card.py` 的模块头第 3 条），而 React Flow 的 `NodeProps`
  // 只 Pick 固定几格、**不把自定义顶层字段传给组件** ⇒ 只能从 store 的 nodeLookup
  // 读（与下面 `hasUpstreamTextReference` 读边同一条路）。
  // 它只决定**画哪张空脸**：空卡不是"文件丢了"（`media-node-face-missing-path`
  // 那句"文件不在工作区里：重新导入"对空卡是假话）。
  const isEmptyBlankCard = useStore(
    // store 的静态类型是 `InternalNode<Node>`（默认泛型），而画布这一层装的是
    // `CanvasFlowNode`（`isEmpty` 是它自己的顶层字段）——这里断言回画布类型；
    // 运行时就是同一个对象（`CanvasView` 的 `nodes` 直传 React Flow）。
    (state) => (state.nodeLookup.get(id) as CanvasFlowNode | undefined)?.isEmpty === true,
  );
  // ⚠️ 生成任务卡**也带** `isEmpty: true`（`generation_task_card.py` 的建卡构造器
  // `{…, isEmpty: True}`）——所以"空卡脸"还要**没有工作流身份**才算：有 `model_id`
  // 的那张是"还没生成"（P-275 的空态指引），不是用户建出来的空卡。
  const isBlankCardFace = isEmptyBlankCard && workflowIdentity === "";

  // ── 占位卡动作（P0）──────────────────────────────────────
  //
  // 三档判据（与下面的 statusFace 共用，lift 出来是为了动作区与失败面同源）：
  // 失败族 / 在途族 / 两张动作口。只在 `placeholder` 那张卡上有这些动作，
  // 这里同样按卡类型收口（产品卡即使带 `status` 也不该出现删占位）。
  const isPlaceholderCard = resolvedType === "placeholder";
  const isFailureStatus = (FAILURE_STATUSES as readonly string[]).includes(nodeStatus);
  const isGeneratingStatus = (GENERATING_STATUSES as readonly string[]).includes(nodeStatus);
  const placeholderRecoverable = nodeStatus === "recoverable_error";
  // 三档优先级：recoverable > concurrency_limit > 普通失败。
  const placeholderConcurrencyLimit =
    isFailureStatus && !placeholderRecoverable && nodeErrorReason === CONCURRENCY_LIMIT_REASON;
  // 「重试」那一格的判据（仅并发上限档且 `retryPayload` 在）——
  // 只在**会给它这种判据的卡**上画（否则那个钮连"将来能修好"都算不上）。
  const placeholderHasRetryPayload = Boolean(data?.retryPayload);
  const placeholderRetryVisible = placeholderConcurrencyLimit && placeholderHasRetryPayload;

  const placeholderGenerationOps = useGenerationOpsClient();
  // 与 `CanvasView` 的 `defaultNodeOpsClient` 同一条降级：没注入就按默认网关现造一个。
  const placeholderNodeOps = useMemo(() => createNodeOpsClient(), []);
  // ★ P-284 已在这张卡上用过同一条缝（产物补拉）；占位动作复用它：**GET-only**，
  // 不 POST（服务端刚由动作路由推进过版本，先落盘会撞 409 `CANVAS_STALE_VERSION_REJECTED`）。
  const generateCanvasRefresh = useCanvasCreateRefresh();
  const [placeholderActionBusy, setPlaceholderActionBusy] = useState<PlaceholderActionKind | null>(
    null,
  );
  const [placeholderActionNote, setPlaceholderActionNote] = useState<string | null>(null);
  const [placeholderActionFailed, setPlaceholderActionFailed] = useState(false);
  // 防重入的硬闸：`disabled` 挡不住 `dispatchEvent`（同 `handleSavePrompt` 的防御），
  // state 也要等下一拍才落 —— 先用 ref 立票。
  const placeholderActionInFlightRef = useRef(false);

  /** 动作成功之后那一拉：按 `pull()` 的四档结局如实补一句（不把"没刷新"说成"刷新了"）。
   *
 * ★ 真机逮住的一格：`pull()` 的 "unchanged" 是**结构指纹**相同
   *（`canvasStructureSignature` 只比节点 id/type/assetId 与边 id），而「取消排队」在
   *  服务端只改 `data.status`（pending → queue_paused）⇒ 指纹相等、服务端版不套，
   *  卡面永远停在「排队中」。所以 "unchanged" 时再走一次 `reload()`（整份 GET 重读，
   *  **不 POST**）：`pull()` 刚过了两道"无未保存改动"的闸（否则回的是
   *  `blocked-local-changes`），此刻重读不会吞掉用户没存的编辑；这是本接口里唯一能
   *  套上"纯 data 变化"的 GET-only 出口。`reload()` 抛错照样落进下面的 catch。 */
  const refreshAfterPlaceholderAction = useCallback(
    async (baseNote: string): Promise<string> => {
      const refresh = generateCanvasRefresh;
      if (refresh === null) return `${baseNote}${PLACEHOLDER_REFRESH_UNAVAILABLE_NOTE}`;
      try {
        const outcome = await refresh.pull();
        if (outcome === "blocked-local-changes") {
          return `${baseNote}${PLACEHOLDER_REFRESH_BLOCKED_NOTE}`;
        }
        if (outcome === "skipped") {
          // "没轮到"不等于"卡还在"：广播可能已经套上了。以 store 里的实况为准。
          return refresh.hasNode(id)
            ? `${baseNote}${PLACEHOLDER_REFRESH_SKIPPED_NOTE}`
            : baseNote;
        }
        if (outcome === "unchanged") {
          // 结构没变 ≠ 数据没变（取消排队就是这一格）⇒ 整份重读把 data 套上。
          await refresh.reload();
        }
        return baseNote;
      } catch (error) {
        return `${baseNote}${PLACEHOLDER_REFRESH_FAILED_PREFIX}${placeholderActionErrorText(
          error,
        )}${PLACEHOLDER_REFRESH_FAILED_SUFFIX}`;
      }
    },
    [generateCanvasRefresh, id],
  );

  /** 三个动作共用一条节奏：置忙 → 干活 → 按需刷新 → 报结果；失败亮原因
   *  （P-261：已知说人话、未知保留原句）。 */
  const runPlaceholderAction = useCallback(
    async (
      kind: PlaceholderActionKind,
      action: () => Promise<string>,
      refreshAfter: boolean,
    ): Promise<void> => {
      if (placeholderActionInFlightRef.current) return;
      placeholderActionInFlightRef.current = true;
      setPlaceholderActionBusy(kind);
      setPlaceholderActionNote(null);
      setPlaceholderActionFailed(false);
      try {
        const text = await action();
        const finalText = refreshAfter ? await refreshAfterPlaceholderAction(text) : text;
        setPlaceholderActionNote(finalText);
        setPlaceholderActionFailed(false);
      } catch (error) {
        // 不许静默：后端 `{code,message}` 的原因上屏（P-261 映射后，`role=alert`）。
        setPlaceholderActionNote(placeholderActionErrorText(error));
        setPlaceholderActionFailed(true);
      } finally {
        placeholderActionInFlightRef.current = false;
        setPlaceholderActionBusy(null);
      }
    },
    [refreshAfterPlaceholderAction],
  );

  const handlePlaceholderDelete = useCallback((): void => {
    void runPlaceholderAction(
      "delete",
      async () => {
        // 204 ＝ 已受理（节点不在／不是占位符也回 204，幂等）——成功面按它说。
        await placeholderNodeOps.cleanupPlaceholder(id);
        return nodeStatus === "status_unknown"
          ? PLACEHOLDER_DELETED_UNKNOWN_TEXT
          : PLACEHOLDER_DELETED_TEXT;
      },
      true,
    );
  }, [id, nodeStatus, placeholderNodeOps, runPlaceholderAction]);

  const handlePlaceholderCancelGeneration = useCallback((): void => {
    void runPlaceholderAction(
      "cancel-generation",
      async () => {
        const result = await placeholderGenerationOps.cancelGeneration(id);
        // `cancelled` 的语义＝「有在途记录」（`generation_queue.py` 的 E-11 docstring）：
        // false 时如实说没有可停的，不冒充成功。
        return result.cancelled ? PLACEHOLDER_CANCELLED_TEXT : PLACEHOLDER_NO_RUNNING_TASK_TEXT;
      },
      true,
    );
  }, [id, placeholderGenerationOps, runPlaceholderAction]);

  const handlePlaceholderQueueCancel = useCallback((): void => {
    void runPlaceholderAction(
      "cancel-queue",
      async () => {
        const result = await placeholderGenerationOps.cancelQueuedNode(id);
        // `paused`＝「删到了排队记录」；false 时后端一个字节都没改（P-18 的差异），
        // 所以这句必须说"节点未改动"，别让用户以为暂停了。
        return result.paused ? PLACEHOLDER_QUEUE_CANCELLED_TEXT : PLACEHOLDER_QUEUE_NOT_FOUND_TEXT;
      },
      true,
    );
  }, [id, placeholderGenerationOps, runPlaceholderAction]);

  const handlePlaceholderRetry = useCallback((): void => {
    void runPlaceholderAction(
      "retry",
      async () => {
        // `handleRetryGeneration`：按 retryPayload 重新提交一次生成。
        // 本仓那条判据与建卡都在服务端（`retry_generation_route`）；这里只按回执说话。
        await placeholderGenerationOps.retryGeneration(id);
        return PLACEHOLDER_RETRIED_TEXT;
      },
      true,
    );
  }, [id, placeholderGenerationOps, runPlaceholderAction]);

  // ── 生成那一格的本地状态（P-232c／P-275）────────────────
  //
  // Why 声明在这里、不在「生成块」那一节：失败面的「重试／删除」动作区（下面
  // `statusFace` 那一段）与生成块**同一份状态两处消费**——声明必须在两处之前。
  const [generateState, setGenerateState] = useState<GenerateRunState>("idle");
  const [generateNote, setGenerateNote] = useState<string | null>(null);
  // ★ P-358：本次生成**实际吃进**的参考路线回显（与 `generateNote` 分两口状态：
  // 执行回执随轮询换句，回显只在本轮点击时重算；两句话各有各的生命周期）。
  const [generateReferencesNote, setGenerateReferencesNote] = useState<string | null>(null);
  // P-232c：201 回执里的执行号——状态口的查询键。终态后保留（只作内部状态和
  // 下一轮重置用），下一轮生成开始时先清空，绝不拿旧号去查新一次生成。
  const [generateExecutionId, setGenerateExecutionId] = useState<string | null>(null);
  // P-275-b：失败卡那两颗钮的进行中档（"retry" | "delete" | null）。
  const [cardActionBusy, setCardActionBusy] = useState<"retry" | "delete" | null>(null);
  // 防重入的硬闸（与 `placeholderActionInFlightRef` 同一条理由：`disabled` 挡不住
  // `dispatchEvent`，state 也要等下一拍才落）。
  const cardActionInFlightRef = useRef(false);
  // 前端那一半的 `is_reexecutable_generation_node`：只有真能重跑的卡才画「重试」
  // （画一个只会 400 的钮＝不许造的假按钮）。
  const canRetryGeneration = isReexecutableGenerationNode(
    resolvedType,
    data as Record<string, unknown> | undefined,
  );

  /** 失败卡「重试」（P-275-b）：打 `POST /api/generation/retry`，回执的执行号接管轮询。 */
  const handleCardRetry = useCallback(async (): Promise<void> => {
    if (cardActionInFlightRef.current) return;
    cardActionInFlightRef.current = true;
    setCardActionBusy("retry");
    try {
      const result = await placeholderGenerationOps.retryGeneration(id);
      // 防御性退路：外部注入的 client 不可信（形状闸本该保证非空字符串）。
      if (typeof result.executionId !== "string" || result.executionId === "") {
        setGenerateState("unknown");
        setGenerateNote(GENERATE_NO_EXECUTION_ID_TEXT);
        return;
      }
      setGenerateExecutionId(result.executionId);
      setGenerateState("polling");
      setGenerateNote(generatePollingText());
      // 服务端起跑后摘掉了失败残留键（status/errorMessage/…）⇒ 拉一次画布让卡面
      // 从失败脸翻回任务卡。**不 await、不参与判定**（与 P-284 成功补拉同一条取舍）。
      //
      // ★ 真机逮住的一格（与「取消排队」同一条 Why）：`pull()` 的
      // "unchanged" 是**结构指纹**相同（只比节点 id/type/assetId 与边 id），而"重试"
      // 在服务端只改 `data.status` 那几个键 ⇒ 指纹相等、服务端版不套，失败面永远
      // 留在卡上。所以 "unchanged" 时再走一次 `reload()`（整份 GET 重读，**不 POST**）：
      // `pull()` 刚过了两道"无未保存改动"的闸，此刻重读不会吞掉用户没存的编辑。
      if (generateCanvasRefresh !== null) {
        void (async () => {
          try {
            const outcome = await generateCanvasRefresh.pull();
            if (outcome === "unchanged") await generateCanvasRefresh.reload();
          } catch (error) {
            console.error("[media-node] 重试之后补拉画布失败", error);
          }
        })();
      }
    } catch (error) {
      // 不许静默：后端 `{code,message}` 的原因上屏（P-261 映射后，role=alert）。
      setGenerateState("failed");
      setGenerateNote(failureReasonFromError(error));
    } finally {
      cardActionInFlightRef.current = false;
      setCardActionBusy(null);
    }
  }, [generateCanvasRefresh, id, placeholderGenerationOps]);

  /** 失败卡「删除」（P-275-b）：A 族 `nodes/delete`（不是占位卡的 cleanup 口）。 */
  const handleCardDelete = useCallback(async (): Promise<void> => {
    if (cardActionInFlightRef.current) return;
    cardActionInFlightRef.current = true;
    setCardActionBusy("delete");
    try {
      await placeholderNodeOps.deleteNodes([id]);
      if (generateCanvasRefresh !== null) {
        await generateCanvasRefresh.pull();
      } else {
        // 没有刷新缝：服务端已删，界面这张卡还在——如实说，不冒充刷新过。
        setGenerateState("unknown");
        setGenerateNote(PLACEHOLDER_REFRESH_UNAVAILABLE_NOTE.trim());
      }
    } catch (error) {
      setGenerateState("failed");
      setGenerateNote(failureReasonFromError(error));
    } finally {
      cardActionInFlightRef.current = false;
      setCardActionBusy(null);
    }
  }, [generateCanvasRefresh, id, placeholderNodeOps]);

  /** 失败卡的「重试＋删除」两颗钮（失败面与生成块两处共用，testid 前缀由调用处给）。
   *
 * ★ P-275 返工：动作分主次——「重试」是恢复路径，走主 CTA（墨黑）；
   *  「删除」是破坏性出口，保持次级钮但 hover 转状态红。
   *  这里按 ui-ux-pro-max「动作主次」把两颗钮分开。 */
  const renderCardActions = (testIdPrefix: string): React.ReactNode =>
    canRetryGeneration ? (
      <>
        <Button
          type="button"
          variant="default"
          size="default"
          className={PLACEHOLDER_ACTION_BUTTON_CLASS}
          data-testid={`${testIdPrefix}-retry`}
          onClick={() => void handleCardRetry()}
          disabled={cardActionBusy !== null}
          aria-busy={cardActionBusy === "retry"}
        >
          {cardActionBusy === "retry" ? (
            <LoaderCircle className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
          ) : (
            <RotateCcw aria-hidden="true" />
          )}
          {cardActionBusy === "retry" ? CARD_RETRY_BUSY_TEXT : CARD_RETRY_TEXT}
        </Button>
        <Button
          type="button"
          data-action-tier="danger"
          variant="secondary"
          size="default"
          className={PLACEHOLDER_DESTRUCTIVE_ACTION_CLASS}
          data-testid={`${testIdPrefix}-delete`}
          onClick={() => void handleCardDelete()}
          disabled={cardActionBusy !== null}
          aria-busy={cardActionBusy === "delete"}
        >
          {cardActionBusy === "delete" ? (
            <LoaderCircle className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
          ) : (
            <Trash2 aria-hidden="true" />
          )}
          {cardActionBusy === "delete" ? PLACEHOLDER_DELETE_BUSY_TEXT : CARD_DELETE_TEXT}
        </Button>
      </>
    ) : null;

  /** 失败面（**非占位卡**）那一排：占位卡走自己那一排（`placeholderActionRow`）。 */
  const failedCardActions =
    isFailureStatus && !isPlaceholderCard && canRetryGeneration ? (
      // `nodrag nopan`：与卡内其他块同一条理由——不挂会被 React Flow 抢去做拖拽/平移。
      <div
        className="nodrag nopan flex max-w-full flex-wrap items-center justify-center gap-2"
        data-testid="media-node-failed-actions"
        role="group"
        aria-label="失败处理"
      >
        {renderCardActions("media-node-failed")}
      </div>
    ) : null;

  /** 失败面自己的动作回执（P-275 返工）。
   *
   * Why 不能只留在下面生成块那一行：失败面的 `min-h-full flex-none` 会把生成块
   * 推到卡内滚动区之外——重试被拒/删除失败的原因落在下面，用户当场看不见
   * （ui-ux-pro-max：error feedback 必须在问题旁边）。所以「失败面拥有动作区」时，
   * 回执也归失败面；生成块那一处随之让位（见下方 `generateNote` 的渲染条件）。 */
  const failedCardActionFeedback =
    failedCardActions !== null && generateNote !== null ? (
      <span
        className={`${MEDIA_FEEDBACK_CLASS} text-center ${
          generateState === "failed" ? "text-destructive" : "text-muted-foreground"
        }`}
        data-testid="media-node-failed-note"
        role={generateState === "failed" ? "alert" : "status"}
      >
        {generateNote}
      </span>
    ) : null;

  const placeholderActionBusyNow = placeholderActionBusy !== null;
  // 禁用原因：只列**这张卡上真画出来的**那些缺路由按钮（失败面/排队面各一组）。
  // ★ P-275-b：重试不在这一组了——它已经有真路由（`POST /api/generation/retry`）。
  const placeholderDisabledReasons: readonly string[] = isFailureStatus
    ? [PLACEHOLDER_REPORT_UNAVAILABLE_REASON]
    : nodeStatus === "queue_paused"
      ? [PLACEHOLDER_QUEUE_RESUME_UNAVAILABLE_REASON]
      : [];

  const placeholderActionRow =
    isPlaceholderCard && (isFailureStatus || nodeStatus === "pending" || nodeStatus === "queue_paused") ? (
      // `nodrag nopan`：与卡内其他块同一条理由——不挂会被 React Flow 抢去做拖拽/平移。
      // 顺序＝主操作在前（重试 / 取消 / 恢复），破坏性出口（删除）与禁用项（反馈）在后；
      // 与 Ant Design `Result status="error"` 的 `extra` 排法同一条主次约定。
      <div
        className="nodrag nopan flex max-w-full flex-wrap items-center justify-center gap-2"
        data-testid={PLACEHOLDER_ACTIONS_TESTID}
        role="group"
        aria-label={isFailureStatus ? "失败处理" : "排队控制"}
      >
        {isFailureStatus && placeholderRetryVisible ? (
          // 只在 concurrency_limit ＋ retryPayload 时给重试。
          // ★ P-275-b：真路由已接（`POST /api/generation/retry`）——
          // 这不再是"将来能修好"的灰钮，点下去就会按 retryPayload 重新提交。
          <Button
            type="button"
            variant="default"
            size="default"
            className={PLACEHOLDER_ACTION_BUTTON_CLASS}
            data-testid="media-node-placeholder-retry"
            onClick={handlePlaceholderRetry}
            disabled={placeholderActionBusyNow}
            aria-busy={placeholderActionBusy === "retry"}
          >
            {placeholderActionBusy === "retry" ? (
              <LoaderCircle className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
            ) : (
              <RotateCcw aria-hidden="true" />
            )}
            {placeholderActionBusy === "retry" ? PLACEHOLDER_RETRY_BUSY_TEXT : CARD_RETRY_TEXT}
          </Button>
        ) : null}
        {isFailureStatus ? (
          placeholderRecoverable ? (
            // recoverable 档只给「停止生成」；删除会丢掉待回填的结果。
            <Button
              type="button"
              variant="secondary"
              size="default"
              className={PLACEHOLDER_ACTION_BUTTON_CLASS}
              data-testid="media-node-placeholder-cancel"
              onClick={handlePlaceholderCancelGeneration}
              disabled={placeholderActionBusyNow}
              aria-busy={placeholderActionBusy === "cancel-generation"}
            >
              {placeholderActionBusy === "cancel-generation" ? (
                <LoaderCircle className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
              ) : (
                <X aria-hidden="true" />
              )}
              {placeholderActionBusy === "cancel-generation"
                ? PLACEHOLDER_CANCEL_BUSY_TEXT
                : PLACEHOLDER_CANCEL_TEXT}
            </Button>
          ) : (
            // 非 recoverable 档给「删除」；status_unknown 档的
            // 文案是「删除失败占位」，同一个 cleanup 口。
            <Button
              type="button"
              variant="secondary"
              size="default"
              className={PLACEHOLDER_DESTRUCTIVE_ACTION_CLASS}
              data-testid="media-node-placeholder-delete"
              onClick={handlePlaceholderDelete}
              disabled={placeholderActionBusyNow}
              aria-busy={placeholderActionBusy === "delete"}
            >
              {placeholderActionBusy === "delete" ? (
                <LoaderCircle className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
              ) : (
                <Trash2 aria-hidden="true" />
              )}
              {placeholderActionBusy === "delete"
                ? PLACEHOLDER_DELETE_BUSY_TEXT
                : nodeStatus === "status_unknown"
                  ? PLACEHOLDER_DELETE_UNKNOWN_TEXT
                  : CARD_DELETE_TEXT}
            </Button>
          )
        ) : nodeStatus === "pending" ? (
          <Button
            type="button"
            variant="secondary"
            size="default"
            className={PLACEHOLDER_ACTION_BUTTON_CLASS}
            data-testid="media-node-placeholder-queue-cancel"
            onClick={handlePlaceholderQueueCancel}
            disabled={placeholderActionBusyNow}
            aria-busy={placeholderActionBusy === "cancel-queue"}
          >
            {placeholderActionBusy === "cancel-queue" ? (
              <LoaderCircle className="animate-spin motion-reduce:animate-none" aria-hidden="true" />
            ) : (
              <X aria-hidden="true" />
            )}
            {placeholderActionBusy === "cancel-queue"
              ? PLACEHOLDER_QUEUE_CANCEL_BUSY_TEXT
              : PLACEHOLDER_QUEUE_CANCEL_TEXT}
          </Button>
        ) : (
          // 恢复（resume）口全仓零路由 ⇒ disabled；标题与下方可见原因同时给。
          <span className="inline-flex" title={PLACEHOLDER_QUEUE_RESUME_UNAVAILABLE_REASON}>
            <Button
              type="button"
              variant="secondary"
              size="default"
              className={PLACEHOLDER_ACTION_BUTTON_CLASS}
              data-testid="media-node-placeholder-queue-resume"
              disabled
            >
              <RotateCcw aria-hidden="true" />
              {PLACEHOLDER_QUEUE_RESUME_TEXT}
            </Button>
          </span>
        )}
        {isFailureStatus ? (
          // 上报口；本仓没有上报路由 ⇒ 永远 disabled（原因上屏）。
          <span className="inline-flex" title={PLACEHOLDER_REPORT_UNAVAILABLE_REASON}>
            <Button
              type="button"
              variant="secondary"
              size="default"
              className={PLACEHOLDER_ACTION_BUTTON_CLASS}
              data-testid="media-node-placeholder-report"
              disabled
            >
              <Flag aria-hidden="true" />
              {PLACEHOLDER_REPORT_TEXT}
            </Button>
          </span>
        ) : null}
      </div>
    ) : null;

  const placeholderActionFeedback = isPlaceholderCard ? (
    <>
      {placeholderDisabledReasons.length > 0 ? (
        <span
          className={`${MEDIA_FEEDBACK_CLASS} text-center text-muted-foreground`}
          data-testid={PLACEHOLDER_DISABLED_REASON_TESTID}
        >
          {placeholderDisabledReasons.join(" ")}
        </span>
      ) : null}
      {placeholderActionNote !== null ? (
        <span
          className={`${MEDIA_FEEDBACK_CLASS} text-center ${
            placeholderActionFailed ? "text-destructive" : "text-muted-foreground"
          }`}
          data-testid={PLACEHOLDER_NOTE_TESTID}
          role={placeholderActionFailed ? "alert" : "status"}
        >
          {placeholderActionNote}
        </span>
      ) : null}
    </>
  ) : null;

  // ★ P-267：本轮（本地）失败也要占**卡面**。`data.status`/`data.errorMessage` 只有
  // 占位生命周期会写；同步口建的生成任务卡跑失败时不写它 ⇒ 只认 `isFailureStatus`
  // 会让卡面停在「还没生成」，失败句只藏在详情区。判据＝本地 `generateState`
  // （同一份轮询状态），不另造第二份"这次失败了吗"。
  // 卡面复用下面那张失败面（标题＋原因）；动作仍走卡面工具条那一排（既有 testid 不变）。
  const localFailure = generateState === "failed" && !isFailureStatus;
  const localFailureReason = localFailure
    ? failureFaceReasonFromNote(generateNote)
    : "";

  let statusFace: React.ReactNode = null;
  if (isFailureStatus || localFailure) {
    const recoverable = placeholderRecoverable;
    const concurrencyLimit = placeholderConcurrencyLimit;
    const failedTitle = recoverable
      ? FACE_RECOVERABLE_TITLE
      : concurrencyLimit
        ? FACE_CONCURRENCY_TITLE
        : FACE_FAILED_TITLE;
    // 描述句链：recoverable ⇒ 固定描述句（**盖过**后端原因）；
    // 其余档（含并发档）⇒ 后端原因，先过 `canvas/errorCopy.ts` 的统一映射（P-261：
    // 已知引擎码/已知原句 → 中文可行动句；未知原因保留原句——
    // 本仓这条映射是自建，记录在 P-261 回执）。
    // ★ P-275 返工：后端没给原因时**不再留空**——失败面只剩标题＋按钮等于把下一步也藏了；
    // 这一档补一句"没拿到原因 + 怎么继续"（ui-ux-pro-max：错误态要给出下一步）。
    // ★ UX-06：工程串不默认横在用户脸上——主文案给可行动人话，
    // 原始报文/错误码收进「查看详情」折叠（第 5.8 节）。未知原因仍不吞（一键可见）。
    // ★ P-267：本地失败用**这句中文原因**（已由 `failureReasonCopy` 剥掉组跑聚合壳、
    // 翻成可行动句）；没有原因才落"没拿到原因"那一档。
    const failedDisplay = recoverable
      ? { text: FACE_RECOVERABLE_DESCRIPTION }
      : localFailure
        ? localFailureReason !== ""
          ? failureCopyWithDetail({ message: localFailureReason })
          : { text: FACE_FAILED_NO_REASON_DESCRIPTION }
        : nodeErrorMessage !== ""
          ? failureCopyWithDetail({ message: nodeErrorMessage })
          : {
              text: concurrencyLimit
                ? FACE_CONCURRENCY_NO_REASON_DESCRIPTION
                : FACE_FAILED_NO_REASON_DESCRIPTION,
            };
    const failedDescription = failedDisplay.text;
    statusFace = (
      // 卡内失败面：整幅居中——32px 图标（role=img＋aria-label）＋
      // 18px 标题＋描述句（line-clamp-4，全文走 Tooltip）。
      // 图标/字色三档：recoverable 走 muted 的 RetryIcon；concurrency
      // 走 muted 的 CircleAlert；其余走 destructive 的告警团。
      // ★ P-275 返工：`role="alert"`（错误必须被读屏宣告，ui-ux-pro-max Accessibility）；
      // 内边距/间距收紧一档，让 250 高的卡里动作区尽量在首屏内可达。
      <div
        // ★ 真机截图逮住的布局洞：先前是 `min-h-0 flex-1`——卡体只有
        // ~110px 时这一块被压得比内容矮，`justify-center` 的溢出**上下各溢一半**，
        // 顶上那一半落在滚动原点之外（推不回去），标题/icons 被裁、原因句还压到
        // 提示词块的分隔线下。改 `min-h-full flex-none`：内容矮时仍占满卡体并居中，
        // 内容高时按自然高度长高、由卡内滚动从**顶部**开始（内容盒高度＝容器高
        // ／`clientHeight < scrollHeight` 四条判据见前端约定「布局类只有真浏览器看得见」）。
        className={`flex ${
          // ★ P-267：本地失败面**与工具条同屏**（工具条承载重试/删除），不能像持久化
          // 失败面那样 `min-h-full flex-none` 独占卡体——那会把工具条挤出卡外
          // （与空卡面那一段同一条布局教训：空态只拿工具条之外的剩余高度）。
          // 持久化失败时工具条不画，仍照常占满卡体。
          localFailure ? "min-h-0 flex-1" : "min-h-full flex-none"
        } flex-col items-center justify-center gap-2.5 px-4 py-4 text-center`}
        data-testid="media-node-face-failed"
        role="alert"
      >
        {recoverable ? (
          <RotateCcw
            size={32}
            strokeWidth={1.75}
            className="text-muted-foreground"
            role="img"
            aria-label={failedTitle}
          />
        ) : concurrencyLimit ? (
          <CircleAlert
            size={32}
            strokeWidth={1.75}
            className="text-muted-foreground"
            role="img"
            aria-label={failedTitle}
          />
        ) : (
          <TriangleAlert
            size={32}
            strokeWidth={1.75}
            className="text-destructive"
            role="img"
            aria-label={failedTitle}
          />
        )}
        <div className="flex max-w-full flex-col items-center gap-1.5">
          <span
            className={`max-w-full text-[18px] leading-6 font-medium break-words ${
              recoverable || concurrencyLimit ? "text-foreground" : "text-destructive"
            }`}
            data-testid="media-node-failed-title"
          >
            {failedTitle}
          </span>
          {failedDescription !== "" ? (
            <Tooltip>
              <TooltipTrigger asChild>
                {/* 失败原因的可读性（P-275 返工）：
                    · 2 行改 4 行——失败原因常被截在第二行，用户看不到真正的原因；
                    · `tabIndex=0`——Tooltip 的触发面要能用键盘到（之前只有鼠标 hover）；
                    · `cursor-help` + focus ring——告诉用户"这里还能展开/聚焦"。
                    `line-clamp-4` 仍是**上限**：超长原因由 Tooltip 与卡内滚动兜底。 */}
                <span
                  className="line-clamp-4 max-w-full cursor-help rounded-sm text-center text-xs leading-5 break-words whitespace-pre-wrap text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                  tabIndex={0}
                  data-testid="media-node-failure-description"
                >
                  {failedDescription}
                </span>
              </TooltipTrigger>
              <TooltipContent className="max-w-[360px] whitespace-pre-wrap break-words leading-[1.5]">
                {failedDescription}
              </TooltipContent>
            </Tooltip>
          ) : null}
          {/* UX-06：原始报文/错误码折叠（默认收起）；已是人话时不存在这一块。 */}
          <FailureDetail detail={failedDisplay.detail} testId="media-node-failure-detail" />
        </div>
        {/* 动作区（P0）：那一排落在描述句下面。 */}
        {placeholderActionRow}
        {/* P-275-b：生成卡的失败面同样给「重试＋删除」（占位卡那一排住在上面的
            `placeholderActionRow`，两排互斥——只有一张卡时只会出现其一）。 */}
        {failedCardActions}
        {failedCardActionFeedback}
        {placeholderActionFeedback}
      </div>
    );
  } else if (isGeneratingStatus) {
    // 在途三档文案按槽位取值序：pending ⇒ `canvas.pending`；
    // queue_paused ⇒ `canvas.queuePaused`；生成中 ⇒ `multiImage/multiVideo.slotLoading`。
    const generatingLabel =
      nodeStatus === "pending"
        ? FACE_PENDING_LABEL
        : nodeStatus === "queue_paused"
          ? FACE_QUEUE_PAUSED_LABEL
          : FACE_GENERATING_LABEL;
    statusFace = (
      <div
        // 同失败面那一条真机修复：不许被压到内容以下再居中溢出。
        // P-275 返工：间距收紧、`aria-busy` 明示"这一块正在等"，图标转装饰
        // （可见文字已经念得出同一句，读屏不再重复）。
        className="flex min-h-full flex-none flex-col items-center justify-center gap-2 px-4 py-5 text-center"
        data-testid="media-node-face-generating"
        aria-busy="true"
      >
        <LoaderCircle
          size={28}
          strokeWidth={1.75}
          className="animate-spin text-muted-foreground motion-reduce:animate-none"
          aria-hidden="true"
        />
        <span
          role="status"
          className="text-[13px] leading-[1.4] font-medium text-muted-foreground"
        >
          {generatingLabel}
        </span>
        {/* 排队控制（P0）：排队给「取消排队」，暂停给「继续排队」
            （后者路由未接 ⇒ disabled＋可见原因）。 */}
        {placeholderActionRow}
        {placeholderActionFeedback}
      </div>
    );
  }

  // ── 提示词（见模块头「提示词块」）──────────────────────────────────────
  //
  // 读的那一格就是契约那一格：`data.prompt`（读侧 `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node` 的 `dispatch_node`）。
  const storedPrompt = readString(data?.prompt);
  const updateNodeData = useUpdateNodeData();
  // 拖角缩放：只在选中且装了写回缝时画手柄（降级不是撒谎——拖完存不上的框比不画更坏）。
  const updateNodeSize = useUpdateNodeSize();
  // ── 卡上「选模型」─────────────────────────────────────
  //
  // 判据（这张卡此刻能列谁）在 `canvas/standaloneWorkflows.ts`（唯一一份）；
  // 控件 `CardModelSelect` 只画/选/说，写回仍走本组件这一条 `updateNodeData`。
  // 清单只在**详细编辑打开时**拉一次（不给画布上每张卡都发请求）。
  const listWorkflows = useListWorkflows();
  const [workflowOptions, setWorkflowOptions] = useState<readonly WorkflowOption[]>([]);
  const [workflowLoadError, setWorkflowLoadError] = useState<string | null>(null);
  const [modelWriteError, setModelWriteError] = useState<string | null>(null);
  // P-461-B：清单是否已落定（成功或失败）。**不新增 state/请求**——用 ref 只为让
  // 参数区在首帧画骨架；成功回调本来就 setState 触发重渲，ref 的真假随之生效。
  const workflowLoadSettledRef = useRef(false);
  // 清单重试（空态/失败态那颗钮）：加一拍版本号让拉取 effect 重跑。
  const [workflowLoadVersion, setWorkflowLoadVersion] = useState(0);
  const retryWorkflows = useCallback((): void => {
    workflowLoadSettledRef.current = false;
    setWorkflowLoadVersion((current) => current + 1);
  }, []);
  useEffect(() => {
    if (!detailOpen) return;
    if (resolvedType !== "image" && resolvedType !== "video") return;
    let cancelled = false;
    listWorkflows().then(
      (rows) => {
        if (cancelled) return;
        workflowLoadSettledRef.current = true;
        setWorkflowOptions(rows);
        setWorkflowLoadError(null);
      },
      (error: unknown) => {
        if (cancelled) return;
        workflowLoadSettledRef.current = true;
        // 不静默：清单失败直接上屏（`CardModelSelect` 的 `role=alert` 那一段）。
        setWorkflowLoadError(error instanceof Error ? error.message : String(error));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [detailOpen, listWorkflows, resolvedType, workflowLoadVersion]);
  // 当前卡对应的清单行（参数 schema 从这一行来；同一份请求喂「选模型」与参数区）。
  const workflowRow =
    modelIdOnCard === ""
      ? undefined
      : workflowOptions.find((option) => option.workflowId === modelIdOnCard);
  // 行未到 ⇒ 参数区骨架（只对图片/视频任务卡有意义；判据在组件里）。
  const workflowLoading = !workflowLoadSettledRef.current && workflowRow === undefined;
  const handleModelPick = useCallback(
    (workflowId: string): void => {
      if (updateNodeData === null) return;
      setModelWriteError(null);
      const landed = updateNodeData(id, { model_id: workflowId });
      if (!landed) setModelWriteError(MODEL_WRITE_FAILED_TEXT);
    },
    [id, updateNodeData],
  );
  // ── 视频「生成模式」─────────────────────────────────
  //
  // 三档与 `model_id` 一一对应：文生视频/首尾帧 → `h3_t2v`，全能参考 → `h3_r2v`。
  // **不新增第三份状态**：真实状态只有 `model_id` ＋ `image_paths`；`videoModeHint`
  // 只是"用户刚点的是哪一档"的界面提示（不落盘、不进请求体），刷新后按
  // `model_id`＋槽位是否有值回落推导。切模式**不清** `image_paths`（不丢用户已选图）。
  const [videoModeHint, setVideoModeHint] = useState<"text" | "keyframes" | "reference" | null>(
    null,
  );
  const storedSpotValues = readStoredImagePaths((data as Record<string, unknown> | undefined)?.image_paths);
  const derivedVideoMode: "text" | "keyframes" | "reference" | null =
    modelIdOnCard === "h3_r2v"
      ? "reference"
      : modelIdOnCard === "h3_t2v"
        ? videoModeHint ?? (storedSpotValues.some((value) => value !== "") ? "keyframes" : "text")
        : null;
  const handleVideoModePick = useCallback(
    (mode: "text" | "keyframes" | "reference"): void => {
      if (updateNodeData === null) return;
      const nextModelId = mode === "reference" ? "h3_r2v" : "h3_t2v";
      setVideoModeHint(mode);
      const landed = updateNodeData(id, { model_id: nextModelId });
      if (!landed) setModelWriteError(MODEL_WRITE_FAILED_TEXT);
    },
    [id, updateNodeData],
  );
  // ── 单张生成（×N 收口）───────────────────────────────
  //
  // 详细编辑里不再有「生成数量」控件：一段提示词出不了可控变体，多抽只是抽卡。
  // 点一次只发一发；后端同卡并发拒绝保留作防御（见文件头同名注释）。
  const [promptDraft, setPromptDraft] = useState(storedPrompt);
  const [promptState, setPromptState] = useState<PromptSaveState>("idle");
  const [lastStoredPrompt, setLastStoredPrompt] = useState(storedPrompt);

  // 文档里那一格变了（重读画布 / 外面改了它）⇒ 草稿跟着走。
  //
  // Why 在**渲染里**对，而不是 `useEffect` 同步（实际运行改的，原写法见 git 历史）：
  // `useEffect` 跑在提交**之后的另一个任务**里，而挂载那一次的草稿本来就是
  // `useState(storedPrompt)` 给对的——挂载时再回写一次，会把"在这中间打进来的字"
  // 整段冲掉：并行池里 1/6 次把刚打的字冲成空串，`MediaNode.prompt.test.tsx:156`
  // 如实报红（探针实读：`onChange` 进来了 value="…" → `effect 跑：stored=""` →
  // `render#2 draft=""`）。渲染期对齐没有这个窗口：值真变了就在**这一次渲染里**对齐，
  // 值没变（含挂载）一个字不写。用户正在打的半截字仍然不在被对齐的对象里——
  // "存过的那一份"没变，谁也不许动草稿。
  if (lastStoredPrompt !== storedPrompt) {
    setLastStoredPrompt(storedPrompt);
    setPromptDraft(storedPrompt);
  }

  const handlePromptChange = useCallback((event: React.ChangeEvent<HTMLTextAreaElement>): void => {
    setPromptDraft(event.target.value);
    // 又编辑了 ⇒ 上一次"已保存"那句话作废（留着它就成了一句过期的实话）。
    setPromptState("idle");
  }, []);

  const handleSavePrompt = useCallback((): void => {
    // 没有写入口时按钮是 disabled 的；这里再挡一道——`dispatchEvent` 能绕过
    // `disabled`（与 `GroupToolbar` / `NodeContextMenu` 同款写法）。
    if (updateNodeData === null) return;
    // ★ 落点就是这一句：`{ prompt }` 进**这个节点**的 data（经画布文档那条本地写口）。
    const landed = updateNodeData(id, { prompt: promptDraft });
    setPromptState(landed ? "saved" : "node-gone");
  }, [id, promptDraft, updateNodeData]);

  /** ★ P-360：草稿与已存值不同（用户编辑过、还没点保存）。 */
  const promptDraftDiffers = promptDraft !== storedPrompt;

  /**
 * ★ P-360：把**当前草稿**同步进节点 `data.prompt` —— 生成入口先 flush。
   *
   * 回 `null` = 这一发可以按 `promptDraft` 走；回字符串 = 写不进去的原因，调用方
   * **必须放弃这一发**（不许发了再报、也不许拿 `data.prompt` 的旧值凑一发）。
   *
   * Why 放在生成入口而不是改成"输入即保存"：保存是用户的显式动作（防误写），语义不改；
   * 但"框里是新词、请求体是旧词"是静默失败（工程底线 7）。负责人定的修法就是这条折中。
   */
  const flushPromptDraft = useCallback((): string | null => {
    if (promptDraft === storedPrompt) return null; // 没编辑过：data 里就是眼前这份
    if (updateNodeData === null) return PROMPT_DRAFT_WRITE_UNAVAILABLE_TEXT;
    const landed = updateNodeData(id, { prompt: promptDraft });
    if (!landed) return PROMPT_DRAFT_FLUSH_FAILED_TEXT;
    // 真写上了才亮"已保存"（与点保存同一条回执；写失败不假装）。
    setPromptState("saved");
    return null;
  }, [id, promptDraft, storedPrompt, updateNodeData]);

  const promptInputId = `${id}-prompt-input`;
  // ★ P-258：画布保存失败面（与顶部红条同源；关掉横幅也不归假）。失败时"已保存到
  // 节点上"这句是假的——本地 patch 入了队，但那一发被服务端拒了（E73 的 409 STALE）。
  const canvasSaveFailed = useCanvasSaveFailure();
  const promptNote =
    promptState === "saved"
      ? canvasSaveFailed
        ? PROMPT_SAVE_FAILED_TEXT
        : PROMPT_SAVED_TEXT
      : promptState === "node-gone"
        ? PROMPT_NODE_GONE_TEXT
        : null;

  // ── 生成（见模块头「生成块」）───────────────────────────────────────
  //
  // "这张卡现在是什么处境 / 该发什么"的判据在 `generation/cardGeneration.ts`——
  // 卡片这一头只消费它（画不画、禁不禁用、发哪一条）。
  const generationClient = useGenerationClient();
  const cardNode = {
    id,
    type: resolvedType,
    data: data as Record<string, unknown> | undefined,
  };
  // ★ P-360：**渲染期判据也看草稿**（点击期同一个对象）——否则"存过的是空串、刚打了字
  // 还没保存"会一直禁用生成按钮（用户看得见字、点不动，还是另一种静默）。
  // 只覆盖 `prompt` 一格：`path`/`model_id`/`params` 那几格仍以节点 data 为准。
  const generationNode = promptDraftDiffers
    ? { ...cardNode, data: { ...(cardNode.data ?? {}), prompt: promptDraft } }
    : cardNode;
  // 上游是否有**带正文文件**的文本节点（渲染期只判"有没有这条通道"，不读文件）。
  // `canSubmit` 把"有上游文本/文本参考"当作空 prompt 的合法来源
  //；点击时 `loadUpstreamTextContent` 才读正文，拼完为空再拦。
  const hasUpstreamTextReference = useStore((state) =>
    state.edges.some((edge) => {
      if (edge.target !== id) return false;
      const source = state.nodeLookup.get(edge.source);
      if (source?.type !== "text") return false;
      const path = source.data?.path;
      return typeof path === "string" && path.length > 0;
    }),
  );
  // ★ P-304 连线加工的三条（拼接/合成音视频/对口型）：上游素材桶在**渲染期**就要
  // （按钮禁不禁用、缺什么说清）。zustand 的选择器按 `Object.is` 比对——直接回新对象
  // 会整拍重渲，所以这里压成 primitive 键再拆回桶（键化/拆开都在 `connectOps.ts`，
  // 有自己的单测）；点击时另行**现取一次**（与生成块"点击这一刻现取"同一口径）。
  const upstreamConnectKey = useStore((state) =>
    upstreamConnectKeyOf(
      collectUpstreamConnectInputs(
        state.edges,
        (nodeId) => state.nodeLookup.get(nodeId),
        id,
      ),
    ),
  );
  const upstreamConnect = useMemo(
    () => splitUpstreamConnectInputs(upstreamConnectKey),
    [upstreamConnectKey],
  );
  // ★ P-358 第二步：**连线即见**——拖一条线连上本卡，不点生成、不点
  // 加工，卡上立刻说清这条线干什么（参考/拼提示词/合音/拼接上游/不参与）。
  // 与上面那个桶键分开：`upstreamConnectKey` 只收加工能吃的视频/音频，图/文/表格的
  // 边它**看不见**（连上也不会本组件重渲）；这里收**全部**入边，压成 primitive 键
  // 才是 zustand 能 `Object.is` 比对的稳定值（键化/拆开都在 `connectOps.ts`）。
  const incomingConnectKey = useStore((state) =>
    incomingConnectKeyOf(
      state.edges,
      (nodeId) => state.nodeLookup.get(nodeId),
      id,
    ),
  );
  const incomingConnectEdges = useMemo(
    () => splitIncomingConnectKey(incomingConnectKey),
    [incomingConnectKey],
  );
  // 渲染期用**不带参考图**的判据：路径不影响"画不画/禁不禁用"（参考图在点击那一刻现取）。
  const generation = resolveCardGeneration(generationNode, {
    hasTextReference: hasUpstreamTextReference,
  });
  // 参考素材那条链的四个纯函数（见 `cardReferences.ts` 头注）：
  // `getIncomingSourceIds`、
  // `resolveReferenceImages`、`resolveReferenceVideos`
  //与 `resolveReferenceAudios`
  //。资产快照给"id → {path,type}"查表。
  const reactFlow = useReactFlow<CanvasFlowNode, CanvasFlowEdge>();
  // 上游文本正文：点击时按 sourceId 读（`loadUpstreamTextContent`），不在渲染期读。
  const textContentClient = useTextContentClient();
  // 失败切固定兜底尺寸、成功恢复（笔记第 1.6 节／第 5 节修正 3；`useMediaFallbackSize`）。
  // Why 走 RF 的 `updateNode`：节点包装盒的宽高由 RF 的 `width/height` 决定（盘上 `size`
  // 投影，见 `canvas/useCanvasDocument.ts` 的 `toFlowNode`）；卡根再写死宽高只会溢出。
  // Why 不写盘：尺寸变化走 `onNodesChange` 的 dimensions 支，那一支刻意不 `scheduleSave`
  //（同文件里的承重注释），所以兜底尺寸只是运行期外观，刷新后按盘上原尺寸重算。
  // 单测没有 store 节点 ⇒ `getNode` 返回 undefined，直接跳过，不发任何更新。
  const savedSizeRef = useRef<{
    width: number | undefined;
    height: number | undefined;
  } | null>(null);
  useEffect(() => {
    if (loadState === "failed") {
      const node = reactFlow.getNode(id);
      if (node === undefined) return;
      if (savedSizeRef.current === null) {
        savedSizeRef.current = {
          width: node.width ?? width,
          height: node.height ?? height,
        };
      }
      reactFlow.updateNode(id, {
        width: MEDIA_FALLBACK_NODE_SIZE.width,
        height: MEDIA_FALLBACK_NODE_SIZE.height,
      });
      return;
    }
    if (loadState === "loaded" && savedSizeRef.current !== null) {
      const saved = savedSizeRef.current;
      savedSizeRef.current = null;
      reactFlow.updateNode(id, { width: saved.width, height: saved.height });
    }
  }, [height, id, loadState, reactFlow, width]);
  const assetIndex = useAssetIndexSnapshot();
  const assetMetaById = useMemo(
    () => new Map(assetIndex.assets.map((asset) => [asset.id, asset])),
    [assetIndex.assets],
  );
  // ★ **节点 id 感知**的资产 lookup：快照只按资产 id 建表 ⇒ 这里现查三路回落：
  //   ① 节点层 `node.assetId`
  //   ② `node.data.assetId`（本仓节点 data 副本）
  //   ③ 历史式 `<assetId>~<cloneId>` id（`parseNodeId`）
  // 图片、视频与音频三个 resolver 共用同一个 lookup。
  const lookupAssetMeta = useCallback(
    (key: string) => {
      const direct = assetMetaById.get(key);
      if (direct) return direct;
      const node = reactFlow.getNode(key);
      const nodeAssetId =
        readNonEmptyString(node?.assetId) ?? readNonEmptyString(node?.data?.assetId);
      if (nodeAssetId) {
        const byAssetId = assetMetaById.get(nodeAssetId);
        if (byAssetId) return byAssetId;
      }
      const cloneSeparator = key.lastIndexOf(NODE_ID_CLONE_SEPARATOR);
      if (cloneSeparator > 0) {
        const byCloneParent = assetMetaById.get(key.slice(0, cloneSeparator));
        if (byCloneParent) return byCloneParent;
      }
      return undefined;
    },
    [assetMetaById, reactFlow],
  );
  const referenceImageIds = readReferenceIds(data?.referenceImageIds);
  const referenceVideoIds = readReferenceIds(data?.referenceVideoIds);
  const referenceAudioIds = readReferenceIds(data?.referenceAudioIds);
  // 生成那一格的三个状态（`generateState` / `generateNote` / `generateExecutionId`）
  // 与失败卡的两颗钮**声明在占位卡动作那一节**（同一份状态失败面与生成块都用，
  // 声明必须先于 `statusFace`——见那里的 Why）。
  // 状态口与「跑这一组」共用（单节点执行与组执行记录在同一张表）。
  const generateStatusClient = useExecuteGroupClient();
  // ★ P-284：成功终态后的**产物补拉**缝（`canvas_materializer` 在服务端新建产物节点，
  // 本端不补拉就只能等用户手动刷新——现场观测：执行 succeeded 后界面再无变化）。
  // 引用放 ref 里读（与 `GroupNode` 的 `refreshRef` 同一理由）：上层若没把引用钉住，
  // 每渲染一个新对象会让轮询 effect 重挂（表重启、连续失败计数清零）。
  // `generateCanvasRefresh` 在占位动作那一块已取（同一 context，一次取用两处）；
  // 没装 provider 时是 `null` ⇒ 降级回"手动刷新可见"的旧行为，不撒谎、不抛。
  const generateCanvasRefreshRef = useRef(generateCanvasRefresh);
  useEffect(() => {
    generateCanvasRefreshRef.current = generateCanvasRefresh;
  }, [generateCanvasRefresh]);
  // ★ P-284 B：点生成那一刻画布上已有的节点 id —— 成功补拉后用它认"这次新出现的
  // 产物"。取**点击时**而不是补拉前：`/ws` 广播可能抢在补拉之前把产物套进 store，
  // 那一拍再取快照会把产物算进"原来就有"，永远不会居中。
  const generateKnownNodeIdsRef = useRef<Set<string> | null>(null);
  // 视口定位走既有的 fitView 那条能力（`useCanvasFocus` → 焦点调度器 → `fitView`，
  // 与全局搜索同一个出口；Why 不自己调 `fitView`：新节点要在**量过尺寸之后**才 fit
  // 得准，调度器已经在轮询 `measured`，重写一遍就是第二条通道）。
  const focusCanvasNode = useCanvasFocus();
  // ★ 卸载闸**不能**复用轮询 effect 的 `cancelled`：`finish("succeeded")` 会同步
  // 翻 state ⇒ 那个 effect 的 cleanup 当场把 `cancelled` 置真，而补拉的 `.then`
  // 要等下一拍才跑——用它会**静默吞掉唯一一次定位**（本文件的红测咬到过）。
  const generateAliveRef = useRef(true);
  useEffect(() => {
    generateAliveRef.current = true;
    return () => {
      generateAliveRef.current = false;
    };
  }, []);
  // 重入闸走 **ref**：同一拍里连点两下时 state 还是旧值，ref 才是同步的
  //（`dispatchEvent` 还能绕过 `disabled`，见 `handleSavePrompt` 的那条同族注释）。
  const generateInflight = useRef(false);
  // P-267：一张卡只用这一份报告（模块级缓存合并成一发；测试经 Provider 注入）。
  const environmentReport = useEnvironmentReport();

  const handleGenerate = useCallback(async (): Promise<void> => {
    if (generation.state !== "ready" || generateInflight.current) return;
    // ★ P-232c：201 之后、状态口结算之前**不许再发第二轮**。按钮虽已禁用，但
    // `dispatchEvent` 绕得过 disabled（同 P-109 的重入注释）——闸必须在这一层。
    if (generateState === "submitting" || generateState === "polling") return;
    // ★ P-358：新一轮开始先清上一轮的回显——它只描述"上一次实际吃了什么"，
    // 本轮还没发就留着就是拿旧结果冒充（清在这里而不是发完之后：异步期间不留旧话）。
    setGenerateReferencesNote(null);
    // ★ P-360：先把未保存的草稿落进节点 data（写不进去就不发——不静默用旧值）。
    // 放在 `generateInflight` 之前：这一支是同步早退，不能留下一个永真的在途闸。
    const promptFlushIssue = flushPromptDraft();
    if (promptFlushIssue !== null) {
      setGenerateState("failed");
      setGenerateNote(promptFlushIssue);
      return;
    }
    generateInflight.current = true;
    // ★ P-284 B：先记下"点这一下之前"的节点集合（补拉回来后用它认产物）。
    generateKnownNodeIdsRef.current = new Set(
      reactFlow.getNodes().map((node) => node.id),
    );
    setGenerateState("submitting");
    // 新一次生成：旧执行号必须先清（否则新轮询可能拿旧号查——那正是"假状态"）。
    setGenerateExecutionId(null);
    setGenerateNote(GENERATE_SUBMITTING_TEXT);
    try {
      // ★ 点击这一刻现取一次（不拿渲染那一拍的快照）：边可能在两次渲染之间被接上或断开，
      // 而"按钮看着能点、体里却带着一张已经断开的图"就是一次静默发错。
      const sources = getIncomingSourceIds(reactFlow.getEdges(), id);
      // ★ 节点传参：上游文本节点的正文在**点击这一刻**读，
      // 拼进提交体 prompt（`effectivePrompt`）。读失败
      // 直接抛到下面 catch 亮原因（P-261 映射后）——不静默降级成"没带参考"。
      const upstreamTextContent = await loadUpstreamTextContent(
        sources,
        (nodeId) => reactFlow.getNode(nodeId),
        textContentClient,
        lookupAssetMeta,
      );
      const referenceImagePaths = resolveReferenceImages(
        sources,
        referenceImageIds,
        lookupAssetMeta,
        reactFlow.getNode,
      );
      // ★ P-231：卡上直接选的首帧/尾帧与上游入边合成**一条位置数组**。
      //   直接落点按自己的下标先占位，空位才由入边按顺序补；补不下 / 前面留洞
      //   都在这里挡住，不把一次注定落错位置的生成发出去（判据见 `cardImageSpots.ts`）。
      const spots = resolveCardImageSpots(cardNode);
      const mergedImagePaths =
        spots.state === "ready"
          ? mergeImageSpotPaths(spots.spots, spots.values, referenceImagePaths)
          : { ok: true as const, imagePaths: referenceImagePaths };
      if (!mergedImagePaths.ok) {
        setGenerateState("failed");
        setGenerateNote(mergedImagePaths.reason);
        return;
      }
      const clickPlan = resolveCardGeneration(generationNode, {
        imagePaths: mergedImagePaths.imagePaths,
        // 视频那一路：入边只查资产表——lookup 已做
        // 节点 id → 资产行换算，所以这里不需要 getNode。
        videoPaths: resolveReferenceVideos(sources, referenceVideoIds, lookupAssetMeta),
        // 音频那一路同形。
        audioPaths: resolveReferenceAudios(sources, referenceAudioIds, lookupAssetMeta),
        // 文本那一路：正文已读成串，由 `resolveCardGeneration` 拼进 prompt；
        // 不带 `text_paths`——同一次请求只拼一次（服务端拼留给组执行）。
        referenceTextContent: upstreamTextContent,
      });
      if (clickPlan.state !== "ready") {
        // 能力闸这类"只有带上参考图才成立"的 blocked 在这里才出现：也要出声、不发请求。
        setGenerateState("failed");
        setGenerateNote(
          clickPlan.state === "blocked" ? clickPlan.reason : GENERATE_UNAVAILABLE_TEXT,
        );
        return;
      }
      // ★ P-461-B：schema 行可用时，旧原始键（`115.aspect_ratio` / `140:129.noise_seed`）
      // 不进提交体——`inject` 按 dict 序后写者静默赢，旧键留着会让 "schema 值" 输给旧数据。
      const baseBody = stripSchemaBindingParamsFromBody(
        clickPlan.body,
        workflowRow?.paramSchema,
      ) as unknown as GenerateImageVideoBody;
      // ★ P-358：回显只数**即将发出去的这份体**（真实消费口径）。`sources` 只判
      // "有没有连边"：一路都没吃且确实连了边 ⇒ 明说"未参与"，不静默。
      if (sources.length > 0) {
        setGenerateReferencesNote(
          formatGenerationReferencesCount(
            summarizeGenerationReferences(baseBody, upstreamTextContent),
          ) ??
            formatGenerationReferencesUnused(
              GENERATION_REFERENCE_SUPPORT_BY_MEDIA[clickPlan.media],
            ),
        );
      }
      // ★ 单张生成（×N 收口）：点一次只发一发，体里不带 `count`。
      // 同卡并发由后端 `NODE_EXECUTING` 明确拒绝（防御，不在 UI 制造入口）。
      const result =
        clickPlan.media === "video"
          ? await generationClient.generateVideo(baseBody)
          : await generationClient.generateImage(baseBody);
      // 防御性退路：外部注入的 client 不可信（形状闸本该保证非空字符串）。
      if (typeof result.executionId !== "string" || result.executionId === "") {
        setGenerateState("unknown");
        setGenerateNote(GENERATE_NO_EXECUTION_ID_TEXT);
        return;
      }
      // ★ P-232c：201 只是"后台已开跑"，不是结论——换成在途句并起轮询，
      // 由状态口把 succeeded / failed（含原因，已过 P-261 映射）/ unknown 收口。
      setGenerateExecutionId(result.executionId);
      setGenerateState("polling");
      setGenerateNote(generatePollingText());
    } catch (error) {
      // 失败**不许静默**：把原因亮出来（后端 `{code, message}` 的 message，
      // P-261 映射：已知说人话、未知保留原句）。
      setGenerateState("failed");
      setGenerateNote(failureReasonFromError(error));
    } finally {
      generateInflight.current = false;
    }
  }, [
    cardNode,
    generationNode,
    flushPromptDraft,
    generation,
    generateState,
    generationClient,
    id,
    lookupAssetMeta,
    reactFlow,
    referenceImageIds,
    referenceVideoIds,
    referenceAudioIds,
    textContentClient,
    workflowRow,
  ]);

  // ── P-232c：201 之后轮状态口（照 GroupNode 的链式 setTimeout）──────────
  //
  // Why 链式而不是 setInterval：一轮没结算就发下一轮会在慢网下堆请求；链式保证
  // **一次只有一发在飞**。Why 第一拍等满一个间隔：201 刚回，0 秒再查没有信息量。
  // 终态/卸载/新一次生成（执行号变化）都由 effect cleanup 清掉 timer——不会留一条
  // 幽灵链在后台继续查。
  useEffect(() => {
    if (generateState !== "polling" || generateExecutionId === null) return;
    const executionId = generateExecutionId;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let consecutiveFailures = 0;
    let delay = GROUP_STATUS_POLL_INITIAL_DELAY_MS;
    const startedAtMs = Date.now();

    const finish = (
      state: Extract<GenerateRunState, "succeeded" | "unknown" | "failed">,
      note: string,
    ): void => {
      if (cancelled) return;
      // ★ P-284：成功终态 ⇒ 补拉一次画布，让服务端新建的产物节点自己上屏
      // （产物要等用户手动刷新才看得见）。
      // 三处取舍：
      // ① **不 await、不参与判定**——执行结论来自状态口（同 GroupNode 的口径）；
      //    这一发失败只记日志，不把"已完成"改写成"失败/未知"。
      // ② **只拉一次**：`pullAfterCreate` 是 GET-only（不 POST ⇒ 不撞 409 STALE），
      //    且不排 timer、不跟轮询走——"终态/卸载清 timer"那条不变量保持不变。
      // ③ **只在 succeeded 拉**：failed/unknown 没有确认存在的产物要上屏；unknown
      //    连"有没有产物"都不知道，拉了也可能把"不知道"渲染成"没有"。
      if (state === "succeeded") {
        // ★ P-284 B：补拉/广播把产物节点带上来之后，把视口挪到它身上。
        // Why 还要这一步：服务端只能保证"产物贴着生成卡"（P-284 B 服务端半），
        // 保不了"生成卡/视口在哪儿"——一次生成要跑几分钟，用户可能早把画布移到
        // 别处了。验收判据是"不刷新、不拖动，产物必须在视口内"。
        const revealFreshProduct = (): void => {
          const knownNodeIds = generateKnownNodeIdsRef.current;
          if (knownNodeIds === null) return;
          let attemptsLeft = REVEAL_PRODUCT_MAX_ATTEMPTS;
          const attempt = (): void => {
            if (!generateAliveRef.current) return;
            const freshNodeId = pickFreshGeneratedNodeId(
              reactFlow.getNodes(),
              knownNodeIds,
            );
            if (freshNodeId !== null) {
              focusCanvasNode(freshNodeId);
              return;
            }
            attemptsLeft -= 1;
            if (attemptsLeft > 0) {
              setTimeout(attempt, REVEAL_PRODUCT_RETRY_DELAY_MS);
            }
          };
          attempt();
        };
        const refresh = generateCanvasRefreshRef.current;
        if (refresh !== null) {
          void refresh.pull().then(revealFreshProduct).catch((error: unknown) => {
            // 不许静默：拉失败时界面还是旧图，排障要靠这一条。
            console.error("[media-node] 生成完成后补拉画布失败", error);
          });
        } else {
          // 没装补拉缝时，`/ws` 广播仍可能已经把产物套进 store：当场认一次。
          revealFreshProduct();
        }
      }
      setGenerateState(state);
      setGenerateNote(note);
    };

    const tick = async (): Promise<void> => {
      if (cancelled) return; // 卸载/换轮：在飞的那一拍落地什么都不做
      let snapshot: GroupExecutionStatusResult;
      try {
        snapshot = await generateStatusClient.getExecutionStatus(executionId);
      } catch {
        if (cancelled) return;
        // 查不到**不当执行失败**（可能只是状态口暂时不可用）：只数"连续"次数，
        // 中间成功一拍就清零；到数才收手（阈值与 GroupNode 同一组常量）。
        consecutiveFailures += 1;
        if (consecutiveFailures >= GROUP_STATUS_POLL_MAX_FAILURES) {
          // 查不到 ≠ 生成失败：不染红、不冒充 `status=failed`。
          finish("unknown", generateStatusPollExhaustedText());
          return;
        }
        delay = Math.min(
          delay * GROUP_STATUS_POLL_BACKOFF_FACTOR,
          GROUP_STATUS_POLL_MAX_DELAY_MS,
        );
        scheduleNext();
        return;
      }
      if (cancelled) return;
      if (snapshot.status === "unknown") {
        // 404/410：记录过期/重启。**绝不当成功**——这是"不知道"。
        finish("unknown", generateStatusUnknownText());
        return;
      }
      consecutiveFailures = 0;
      if (snapshot.status === "succeeded") {
        finish("succeeded", generateSucceededText());
        return;
      }
      if (snapshot.status === "failed") {
        // E19 的靶心：失败原因（`task:completed` 同一句）优先；没给原因就明说没给。
        const reason = snapshot.error_message;
        finish(
          "failed",
          reason !== null && reason.trim() !== ""
            ? generateFailedText(reason)
            : generateFailedWithoutReasonText(),
        );
        return;
      }
      // running：到上限就收手（不无限轮询）；停在"还没跑完"，不当成功。
      if (Date.now() - startedAtMs >= GROUP_RUN_POLL_MAX_MS) {
        finish("unknown", generatePollTimeoutText());
        return;
      }
      delay = Math.min(
        delay * GROUP_STATUS_POLL_BACKOFF_FACTOR,
        GROUP_STATUS_POLL_MAX_DELAY_MS,
      );
      scheduleNext();
    };

    function scheduleNext(): void {
      timer = setTimeout(() => {
        void tick();
      }, delay);
    }

    scheduleNext();
    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
    };
  }, [generateState, generateExecutionId, generateStatusClient]);

  // ── 语音块（P-109，见模块头「语音块（P-109）」）────────────────────────
  //
  // 只认卡类型，**不认 `model_id`**：真实音频产品卡没有那一格（这是本条入口与生成块
  // 最大的差别）。提示词读**当前草稿**；草稿脏时先 flush 进 `data.prompt` 再发（P-360）。
  // ★ P-360：语音口同一条规则——它读的也是提示词，框里那一份（草稿）才是用户眼前的。
  const speechPrompt = promptDraft.trim();
  const speechPromptIsBlank = speechPrompt === "";
  // P-114：卡上的音色（驼峰优先，兼容蛇形持久化键）。本地 state 是**选中后的即时值**，
  // 文档里那一格变了（重读画布／外面改了它）⇒ 在一次渲染里对齐——与提示词草稿同一条
  // 「渲染期对齐」写法（`useEffect` 会晚一拍，见提示词块那段核对注释）。
  const storedVoiceId = (readString(data?.voiceId) || readString(data?.voice_id)).trim();
  const [voiceId, setVoiceId] = useState(storedVoiceId);
  const [lastStoredVoiceId, setLastStoredVoiceId] = useState(storedVoiceId);
  const [voiceWriteError, setVoiceWriteError] = useState<string | null>(null);
  if (lastStoredVoiceId !== storedVoiceId) {
    setLastStoredVoiceId(storedVoiceId);
    setVoiceId(storedVoiceId);
  }
  const [speechState, setSpeechState] = useState<SpeechRunState>("idle");
  // ── 语音模型与参数─────────────────────────────────────
  //
  // 读 `GET /api/models/speech`（注册表裸数组，逐模型声明 params）→ 画控件 →
  // 写进 speech 生成体。**不在前端手写档位**（`voice/SpeechModelParams.tsx` 头注）。
  const voiceClient = useMemo(
    () => createVoiceClient({ baseUrl: GATEWAY_BASE_URL }),
    [],
  );
  const [speechModels, setSpeechModels] = useState<readonly SpeechModelEntry[]>([]);
  const [speechModelsError, setSpeechModelsError] = useState<string | null>(null);
  const [speechModelsVersion, setSpeechModelsVersion] = useState(0);
  const [speechVoices, setSpeechVoices] = useState<readonly { voice_id: string; name: string }[]>([]);
  /** 生成行**只读**显示用的音色名：真音色清单里有名字就用名字，否则如实显示 voice_id；
   *  空值＝服务端默认。名单拉不到时也不静默换值（显示 id，仍与卡上真值一致）。 */
  const voiceDisplayName =
    voiceId === ""
      ? SPEECH_DEFAULT_VOICE_LABEL
      : (speechVoices.find((voice) => voice.voice_id === voiceId)?.name ?? voiceId);
  const retrySpeechModels = useCallback((): void => {
    setSpeechModelsVersion((current) => current + 1);
  }, []);
  useEffect(() => {
    if (!detailOpen || resolvedType !== "audio") return;
    let cancelled = false;
    createSpeechModelsClient({ baseUrl: GATEWAY_BASE_URL })
      .listSpeechModels()
      .then(
        (rows) => {
          if (cancelled) return;
          setSpeechModels(rows);
          setSpeechModelsError(null);
        },
        (error: unknown) => {
          if (cancelled) return;
          setSpeechModelsError(error instanceof Error ? error.message : String(error));
        },
      );
    // 真音色名（「列表来自 /api/speech/voices」）；拉不到就退回注册表 options。
    voiceClient.listVoices().then(
      (voices) => {
        if (!cancelled) setSpeechVoices(voices.map((voice) => ({ voice_id: voice.voice_id, name: voice.name })));
      },
      () => {
        if (!cancelled) setSpeechVoices([]);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [detailOpen, resolvedType, speechModelsVersion, voiceClient]);
  const storedSpeechModelId = readString(data?.speech_model_id);
  const [speechModelId, setSpeechModelId] = useState(storedSpeechModelId);
  const [lastStoredSpeechModelId, setLastStoredSpeechModelId] = useState(storedSpeechModelId);
  if (lastStoredSpeechModelId !== storedSpeechModelId) {
    setLastStoredSpeechModelId(storedSpeechModelId);
    setSpeechModelId(storedSpeechModelId);
  }
  const readStoredSpeechParams = (value: unknown): Record<string, string> => {
    if (typeof value !== "object" || value === null || Array.isArray(value)) return {};
    const out: Record<string, string> = {};
    for (const [key, item] of Object.entries(value)) {
      if (typeof item === "string") out[key] = item;
    }
    return out;
  };
  const storedSpeechParamsKey = JSON.stringify(readStoredSpeechParams(data?.speech_params));
  const [speechParams, setSpeechParams] = useState<Record<string, string>>(() =>
    readStoredSpeechParams(data?.speech_params),
  );
  const [lastStoredSpeechParamsKey, setLastStoredSpeechParamsKey] = useState(storedSpeechParamsKey);
  if (lastStoredSpeechParamsKey !== storedSpeechParamsKey) {
    setLastStoredSpeechParamsKey(storedSpeechParamsKey);
    setSpeechParams(readStoredSpeechParams(data?.speech_params));
  }
  const selectedSpeechModel =
    speechModels.find((model) => model.id === speechModelId) ?? null;
  /** 换模型：新模型也支持的键保留，不支持的键**从卡上删掉**（不显示也不提交）。 */
  const handleSpeechModelPick = useCallback(
    (modelId: string): void => {
      if (updateNodeData === null) return;
      setSpeechModelId(modelId);
      const nextModel = speechModels.find((model) => model.id === modelId) ?? null;
      const supported = new Set(supportedSpeechParamKeys(nextModel));
      const nextParams: Record<string, string> = {};
      for (const [key, value] of Object.entries(speechParams)) {
        if (supported.has(key)) nextParams[key] = value;
      }
      setSpeechParams(nextParams);
      updateNodeData(id, { speech_model_id: modelId, speech_params: nextParams });
    },
    [id, speechModels, speechParams, updateNodeData],
  );
  const handleSpeechParamChange = useCallback(
    (key: string, value: string): void => {
      if (updateNodeData === null) return;
      setSpeechParams((current) => {
        const next = { ...current };
        if (value === "") {
          delete next[key];
        } else {
          next[key] = value;
        }
        updateNodeData(id, { speech_params: next });
        return next;
      });
    },
    [id, updateNodeData],
  );  const [speechNote, setSpeechNote] = useState<string | null>(null);
  // ★ P-358：语音口同一格回显。语音体里没有参考素材三格 ⇒ 只要连了边，本轮
  // 就必然"一路没吃"——如实说，不静默（没连边时不显示，不添噪音）。
  const [speechReferencesNote, setSpeechReferencesNote] = useState<string | null>(null);
  // 重入闸走 **ref**（与 `generateInflight` 同款）：同一拍连点时 state 还是旧值，
  // 而 `dispatchEvent` 还能绕过 `disabled`。
  const speechInflight = useRef(false);

  /** P-114：选中音色 ⇒ 写回**这个节点**的 data（与提示词保存同一条写口）。
   *  此后唯一调用面是下方「音色」面板行上的「用这个音色」与
   *  「用服务端默认音色」重置钮（卡内 `VoiceSelect` 已撤，避免第二份值）。
   *
   * 回 `false` = 节点已经不在画布上（或没装写入口）——必须出声，不能装作存上了。
   * 本地 state 先落一拍：下一次「生成语音」立即用新值，不等画布文档回渲染；
   * 文档那一格随后经上面的渲染期对齐保持同值。 */
  const handleVoiceSelect = useCallback(
    (nextVoiceId: string): void => {
      if (updateNodeData === null) return;
      setVoiceWriteError(null);
      // ★ 双键写（真机观测补）：`voiceId` 是 P-114 契约键，但它也是
      // `persistFile.ASSET_PROJECTED_DATA_KEYS` 的一员——**有 assetId 的音频卡**
      // （真实的媒体卡都有）落盘时会被剪掉（权威在资产库 meta；本仓没有那层）。
      // 蛇形 `voice_id` 本来就在 P-109 的读侧兼容表里，且**不在剪枝表**里 ⇒ 用它
      // 做持久副本。只写驼峰会让"选了音色，刷新就没了"——真机核对保存请求直接
      // 被判成 noop（内容哈希与上一版相同）。两键同值，读侧仍是驼峰优先。
      const patch = { voiceId: nextVoiceId, voice_id: nextVoiceId };
      const landed = updateNodeData(id, patch);
      if (landed) {
        setVoiceId(nextVoiceId);
      } else {
        setVoiceWriteError(VOICE_WRITE_FAILED_TEXT);
      }
    },
    [id, updateNodeData],
  );

  const handleGenerateSpeech = useCallback(async (): Promise<void> => {
    // UI 的 disabled 只是第一道；这里再挡一道（`dispatchEvent` 能绕过 disabled）。
    if (speechPrompt === "" || speechInflight.current) return;
    // ★ P-358：新一轮开始先清上一轮的回显（同生成块）。
    setSpeechReferencesNote(null);
    // ★ P-360：与「生成」同一条——未保存的草稿先落进节点 data，写不进去就不发。
    const promptFlushIssue = flushPromptDraft();
    if (promptFlushIssue !== null) {
      setSpeechState("failed");
      setSpeechNote(promptFlushIssue);
      return;
    }
    speechInflight.current = true;
    setSpeechState("submitting");
    setSpeechNote(SPEECH_RUNNING_TEXT);
    try {
      const body: GenerateSpeechBody = {
        // `auto` 是保留字：服务端按 env `TTS_PROVIDER` 选轨（模块头有坐标）。
        backend: SPEECH_BACKEND_AUTO,
        prompt: speechPrompt,
        filename: `${SPEECH_FILENAME_PREFIX}${id}`,
        source_node_id: id,
      };
      // 语音模型：选过才带 `model_id`（服务端缺省
      // `DEFAULT_SPEECH_MODEL`）。键名照后端 `_build_tts_request`。
      if (speechModelId !== "") {
        body.model_id = speechModelId;
      }
      // 参数按**当前模型注册表白名单**过滤后带（`buildSpeechWireParams`）：
      // 音色复用本卡 `voiceId`（与下方音色面板同一落点）；speed/emotion/
      // volume/pitch 只在模型声明且用户填过时进体；`volume` 映射成后端读的 `vol`。
      const wireParams = buildSpeechWireParams(selectedSpeechModel, speechParams);
      // 音色独立于模型：没选语音模型也要带（旧行为；模型白名单里本来也含 voice_id）。
      if (voiceId !== "") {
        wireParams.voice_id = voiceId;
      }
      if (Object.keys(wireParams).length > 0) {
        body.params = wireParams;
      }
      // ★ P-358：语音体只有提示词/文件名/音色——参考路线一条都不收。连了边就必须
      // 说清"未参与"（没连边不显示）；计数仍走同一把标准（体里真没有那些路径桶）。
      if (getIncomingSourceIds(reactFlow.getEdges(), id).length > 0) {
        setSpeechReferencesNote(
          formatGenerationReferencesCount(summarizeGenerationReferences(body, "")) ??
            formatGenerationReferencesUnused(SPEECH_REFERENCE_SUPPORT_HINT),
        );
      }
      const result = await generationClient.generateSpeech(body);
      setSpeechState("done");
      setSpeechNote(speechSubmittedText(result.path));
    } catch (error) {
      // 失败**不许静默**：亮原因（P-261 映射后，同生成块的口径）。
      setSpeechState("failed");
      setSpeechNote(failureReasonFromError(error));
    } finally {
      speechInflight.current = false;
    }
  }, [
    flushPromptDraft,
    generationClient,
    id,
    reactFlow,
    speechModelId,
    speechParams,
    selectedSpeechModel,
    speechPrompt,
    voiceId,
  ]);

  const speechButtonNode = (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="flex-none border border-border bg-card hover:border-muted-foreground/40 hover:bg-secondary"
      data-testid={SPEECH_BUTTON_TESTID}
      onClick={() => void handleGenerateSpeech()}
      disabled={speechPromptIsBlank || speechState === "submitting"}
    >
      {speechState === "submitting" ? SPEECH_RUNNING_TEXT : SPEECH_BUTTON_TEXT}
    </Button>
  );

  // ── 图片小件（见模块头「图片小件块」）────────────────────────────────
  //
  // "这张卡能不能跑这条、发什么体"的判据在 `edit/` 下两份：B2 的三条（`cardEdit.ts`）
  // 与 B14 补的四条（`mediaEditOps.ts`）。**两处判据各管各的 op 集、不重叠**——
  // 这一头只消费它们，判据不在卡片里另写一份。
  const mediaEditClient = useMediaEditClient();
  // `cardNode` 在生成块那一段已建（同一张卡的 id/type/data 三格）——两处共用一个对象。
  const imageEditEntries = [
    ...CARD_EDIT_OPS.map((op) => ({ op: op as AnyCardEditOp, plan: resolveCardEdit(cardNode, op) })),
    ...CARD_IMAGE_MEDIA_EDIT_OPS.map((op) => ({
      op: op as AnyCardEditOp,
      plan: resolveCardMediaEdit(cardNode, op),
    })),
  ];
  // 整排同判（同一张卡）：第一条不是"非图片卡"就整排画。
  const isImageCard = imageEditEntries[0].plan.state !== "not-an-image-card";
  // 禁用的那几条：理由**逐条**亮（B14 起有三条，两两理由不同——去重后一条一行）。
  const blockedReasons = Array.from(
    new Set(
      imageEditEntries
        .map((entry) => (entry.plan.state === "blocked" ? entry.plan.reason : null))
        .filter((reason): reason is string => reason !== null),
    ),
  );
  // 「当前在跑谁」（P-304 起含连线加工三条：`CardConnectOp` 与上面三族 op
  // 不同枚举，并进来让按钮的 running 面共用一格状态）。
  const [activeEditOp, setActiveEditOp] = useState<AnyCardEditOp | CardConnectOp | null>(
    null,
  );
  const [editState, setEditState] = useState<EditRunState>("idle");
  const [editNote, setEditNote] = useState<string | null>(null);
  const [showImageSuperResolutionPopover, setShowImageSuperResolutionPopover] =
    useState(false);
  // 重入闸走 ref（同生成块：同一拍里连点与 `dispatchEvent` 绕 `disabled` 都挡得住）。
  const editInflight = useRef(false);
  // 字幕生成那格的语言（三档，UI 缺省 en）——**组件态**，
  // 节点工具栏自己的状态（不进节点 data；记录在案）。
  const [asrLanguage, setAsrLanguage] = useState<AsrLanguage>(DEFAULT_ASR_LANGUAGE);

  // ── 扩图：开层 ＋ 收到整图之后发（扩图接前端）───────────────
  //
  // 这一条与另几条的形状差：它**不在点的那一下发请求**，而是先开画布上的模式层
  //（交互型）：等用户在层里把框摆好、按下「生成」，
  // 层把**原图 ＋ 四个扩边量**交回来（P-252：不再交预合成的整图），这里才产出
  // 请求体发出去。所以：
  // - 缺 body 那一格由 `buildOutpaintCardBody` 补（五格 ＋ P-252 的 offsets）；
  // - 「跑着/完成/失败」三态仍落在卡上，与另几条同一口径。
  const outpaintMode = useOutpaintMode();

  const submitOutpaint = useCallback(
    async (payload: OutpaintConfirmPayload): Promise<void> => {
      // 重入闸与另几条共用（层里连点两下：第一下已经把它关了，但按住 Enter 是可能的）。
      if (editInflight.current) return;
      editInflight.current = true;
      setActiveEditOp("outpaint");
      setEditState("running");
      setEditNote(editRunningText("outpaint"));
      try {
        const body = buildOutpaintCardBody({
          nodeId: cardNode.id,
          imageDataUri: payload.imageDataUri,
          offsets: payload.offsets,
          targetWidth: payload.targetWidth,
          targetHeight: payload.targetHeight,
        });
        const result = await mediaEditClient.outpaintImage(body);
        setEditState("done");
        setEditNote(
          editDoneText(cardEditLabel("outpaint"), result.path, result.ignored_params),
        );
      } catch (error) {
        // 失败**不许静默**：亮后端那句（图片编辑族 500 的 `user_message` 就是"能照着做"的一句）。
        setEditState("failed");
        setEditNote(failureReasonFromError(error));
      } finally {
        editInflight.current = false;
        // 回详情窗交给 `regionActive/outpaintActive` 那条 effect：**层真的关了**才回来
        //（这里强开会把详情压在还开着的层下面——真机现场）。
      }
    },
    [cardNode, mediaEditClient],
  );

  // ── 擦除／重绘：开框选层 ＋ 收到料之后发──────────────────
  //
  // 这两条与扩图同一种形状（都不是点了就发）：点了先开画布上的框选层
  //（交互型）：等用户框好、按下「擦除/发送」，
  // 层把**源图换的 PNG ＋ 千分框**交回来，这里才产出请求体发出去。所以：
  // - 体的形状由 `buildEraseCardBody`／`buildRedrawCardBody` 补
  // （逐项）；
  // - 「跑着/完成/失败」三态仍落在卡上，与另几条同一口径。
  const regionSelect = useRegionSelect();

  const submitRegion = useCallback(
    async (payload: RegionSelectConfirmPayload): Promise<void> => {
      // 重入闸与另几条共用（层里连点两下：第一下已经把它关了，但按住 Enter 是可能的）。
      if (editInflight.current) return;
      editInflight.current = true;
      // ★ P-447：只有重绘那一支带预缩放；≤2048（没有这一格）⇒ 下面两句都返回空串，
      // 上屏与旧行为完全一致。
      const sourceScale = payload.kind === "redraw" ? payload.sourceScale : undefined;
      setActiveEditOp(payload.kind);
      setEditState("running");
      setEditNote(`${editRunningText(payload.kind)}${redrawDownscaleRunningSuffix(sourceScale)}`);
      try {
        let result: MediaEditResult;
        if (payload.kind === "erase") {
          result = await mediaEditClient.eraseImage(
            buildEraseCardBody({
              nodeId: cardNode.id,
              imageDataUri: payload.imageDataUri,
              // ★ 框选已收口（无消费方）——只发提示词描述擦除目标。
              prompt: payload.prompt,
            }),
          );
        } else if (payload.kind === "text-edit") {
          // ★ E96-Ⅶ-18：有框改框内、无框改整图（体里不带 bbox 键）。
          result = await mediaEditClient.textEditImage(
            buildTextEditCardBody({
              nodeId: cardNode.id,
              imageDataUri: payload.imageDataUri,
              bbox: payload.bbox,
              prompt: payload.prompt,
            }),
          );
        } else {
          result = await mediaEditClient.redrawImage(
            buildRedrawCardBody({
              nodeId: cardNode.id,
              imageDataUri: payload.imageDataUri,
              // ★ 框选已收口（无消费方）——整图按提示词重绘。
              prompt: payload.prompt,
            }),
          );
        }
        setEditState("done");
        setEditNote(
          editDoneText(
            cardEditLabel(payload.kind),
            result.path,
            // ★ P-447：缩放场景把旧货单那两格原因改口成真话；未缩放原值回。
            withRedrawDownscaleIgnored(result.ignored_params, sourceScale),
            // 完成 note 带上「已缩」＋「成品尺寸」；未缩放回空串。
            redrawDownscaleDoneNotice(sourceScale, result),
          ),
        );
      } catch (error) {
        // 失败**不许静默**：亮后端那句（图片编辑族 500 的 `user_message` 就是"能照着做"的一句）。
        setEditState("failed");
        setEditNote(failureReasonFromError(error));
      } finally {
        editInflight.current = false;
        // 同扩图：回详情窗由「层已关」那条 effect 负责（不在这里强开）。
      }
    },
    [cardNode, mediaEditClient],
  );

  // ── 移物：开对话框 ＋ 提交（方向变更）──────────────────────
  //
  // 这一条**不是点了就发**：先开对话框收「位置描述」，用户按「生成」才产出
  // 请求体发出去。与扩图／框选那几条的差别：它不要画布上的层（不需要选区
  // 示意图），只要一个受控输入框 ⇒ 状态与弹层都住在本组件里。
  // 体五格（`image_paths` 恰一条源图／`prompt`／`resolution` 缺省 2K／
  // `source_node_id`／`filename`）由 `buildMoveObjectCardBody` 产。
  const [showMoveObjectDialog, setShowMoveObjectDialog] = useState(false);
  const [moveObjectError, setMoveObjectError] = useState<string | null>(null);
  const moveObjectPlan = resolveCardMediaEdit(cardNode, "move-object");

  const submitMoveObject = useCallback(
    async (prompt: string, resolution: ImageEditResolution): Promise<void> => {
      // P-453 灰度：入口已禁用；这里再挡一道（合成点击/脚本派发绕得过 disabled）。
      if (!moveObjectEnabled) return;
      if (editInflight.current) return;
      // 判据现取一次（不是拿渲染那一拍的结果）：开对话框期间卡上的路径可能被改掉，
      // 而"开框时看的那张卡"与"发的时候那张卡"不是同一张就是一次静默发错源图。
      const plan = resolveCardMediaEdit(cardNode, "move-object");
      if (plan.state !== "opens-dialog") {
        setShowMoveObjectDialog(false);
        return;
      }
      editInflight.current = true;
      setMoveObjectError(null);
      setActiveEditOp("move-object");
      setEditState("running");
      setEditNote(editRunningText("move-object"));
      try {
        const body = buildMoveObjectCardBody({
          nodeId: plan.sourceNodeId,
          sourcePath: plan.sourcePath,
          prompt,
          resolution,
        });
        const result = await mediaEditClient.moveObjectImage(body);
        setEditState("done");
        setEditNote(
          editDoneText(cardEditLabel("move-object"), result.path, result.ignored_params),
        );
        setShowMoveObjectDialog(false);
      } catch (error) {
        // 失败**不许静默**：卡面亮原因，对话框**不关**（输入保留，供用户改），
        // 并在对话框里同一格再亮一次——用户眼睛在弹层里。
        // P-261：两处用同一条映射后的文案（已知原因说人话，未知保留原句）。
        const message = failureReasonFromError(error);
        setEditState("failed");
        setEditNote(message);
        setMoveObjectError(message);
      } finally {
        editInflight.current = false;
      }
    },
    [cardNode, mediaEditClient, moveObjectEnabled],
  );

  // 图层拆分对话框（P-318 立；P-370／P-371／P-372 改）：早期实现点了直发、
  // prompt 写死空串；P-318 改成点开对话框收指令；P-370 再收成**两框合一**——拆分
  // 描述就取卡面「提示词」的当前草稿，对话框只只读预览＋选两格参数（必填由对话框
  // 与构建层两层同判）。状态与弹层都住在本组件里（与移物同一形制）。
  const [showLayerDecomposeDialog, setShowLayerDecomposeDialog] = useState(false);
  const [layerDecomposeError, setLayerDecomposeError] = useState<string | null>(null);
  // P-304：对口型对话框（连线加工那条的 prompt 输入）；失败原句由宿主传下去、
  // 对话框不关（同图层拆分口径），下一次点击/提交先清。
  const [showLipSyncDialog, setShowLipSyncDialog] = useState(false);
  const [lipSyncError, setLipSyncError] = useState<string | null>(null);
  // P-304 增量：连线加工三条共用的「输出名」（空/纯空白＝默认名；
  // 非法字符/纯点号由 `resolveCardVideoConnect` 判 blocked，按钮全禁用、不发请求）。
  const [connectFilename, setConnectFilename] = useState("");
  const layerDecomposePlan = resolveCardMediaEdit(cardNode, "layer-decompose");

  const submitLayerDecompose = useCallback(
    async (selection: LayerDecomposeSelection): Promise<void> => {
      if (editInflight.current) return;
      // 判据现取一次（同 submitMoveObject 那条 Why）：开对话框期间卡上的路径可能
      // 被改掉，"开框时看的那张卡"与"发的时候那张卡"不是同一张就是静默发错源图。
      const plan = resolveCardMediaEdit(cardNode, "layer-decompose");
      if (plan.state !== "opens-dialog" || plan.op !== "layer-decompose") {
        setShowLayerDecomposeDialog(false);
        return;
      }
      editInflight.current = true;
      setLayerDecomposeError(null);
      setActiveEditOp("layer-decompose");
      setEditState("running");
      setEditNote(editRunningText("layer-decompose"));
      try {
        // E96：弹层可编辑拆分描述。先同步回卡面，写不进去就不发，避免模型吃旧词。
        if (selection.prompt !== promptDraft) {
          if (updateNodeData === null) throw new Error(PROMPT_DRAFT_WRITE_UNAVAILABLE_TEXT);
          if (!updateNodeData(id, { prompt: selection.prompt })) {
            throw new Error(PROMPT_DRAFT_FLUSH_FAILED_TEXT);
          }
          setPromptDraft(selection.prompt);
          setLastStoredPrompt(selection.prompt);
        }
        const body = buildLayerDecomposeCardBody({
          nodeId: plan.sourceNodeId,
          imagePath: plan.sourcePath,
          prompt: selection.prompt,
          largestSize: selection.largestSize,
          layers: selection.layers,
        });
        const result = await mediaEditClient.layerDecompose(body);
        setEditState("done");
        setEditNote(
          editDoneText(cardEditLabel("layer-decompose"), `分离出 ${result.asset_ids.length} 个图层`),
        );
        setShowLayerDecomposeDialog(false);
      } catch (error) {
        // 失败**不许静默**：卡面亮原因，对话框**不关**（输入保留，供用户改），
        // 并在对话框里同一格再亮一次（同移物那条口径）。
        // P-261：两处用同一条映射后的文案（已知原因说人话，未知保留原句）。
        const message = failureReasonFromError(error);
        setEditState("failed");
        setEditNote(message);
        setLayerDecomposeError(message);
      } finally {
        editInflight.current = false;
      }
    },
    [cardNode, mediaEditClient, promptDraft, updateNodeData, id],
  );

  /** 从详情窗开层（擦除/重绘/扩图）时记一条：**层关掉之后把详情窗开回来**。
   *
   * Why 不用 overlay 的卸载回调：dev 下 StrictMode 会把 mount effect 双跑
   *（mount → cleanup → mount），卸载回调会被**假卸载**触发，详情窗刚关又开
   *（真机复现：点擦除后详情一直在、层被压在下面）。
   * 改成卡片侧监听 context 的 `active`：层真的关掉（request 置 null）才回来。
   */
  const editReturnToDetailRef = useRef(false);
  const regionActive = regionSelect?.active ?? null;
  const outpaintActive = outpaintMode?.active ?? null;
  useEffect(() => {
    if (detailOpen) return;
    if (regionActive !== null || outpaintActive !== null) return;
    if (!editReturnToDetailRef.current) return;
    editReturnToDetailRef.current = false;
    setDetailOpen(true);
  }, [detailOpen, outpaintActive, regionActive]);

  const handleEdit = useCallback(    async (op: AnyCardEditOp): Promise<void> => {
      // ⓪ 扩图：**开模式层**，不在这里发（体要等层里交回原图＋扩边量）。
      // ★ 这三条（擦除/重绘/扩图）从「详细编辑」**模态窗**里点出去时，
      // 必须先**关掉详情窗**——Radix 模态的遮罩与 `body{pointer-events:none}` 会把同 z 的
      // 框选层整片压住（真机观测：层已挂出、`elementFromPoint` 命中遮罩、body 锁 none）。
      // 层关（取消/Esc/成功）后由 `onClose` 把详情窗开回来；提示词草稿在组件 state 里，
      // 关窗不动它（不丢已填内容）。
      if (op === "outpaint") {
        const plan = resolveCardMediaEdit(cardNode, op);
        if (plan.state !== "opens-mode") return;
        if (outpaintMode === null) {
          // 降级，不是撒谎：没有那一层就说清"开不出来"，不把状态改成"跑着"。
          setEditState("failed");
          setEditNote("扩图依赖画布上的模式层，可这一层没有安装（在画布外渲染时就无法打开）。");
          return;
        }
        editReturnToDetailRef.current = true;
        setDetailOpen(false);
        outpaintMode.startOutpaint({
          nodeId: cardNode.id,
          sourcePath: plan.sourcePath,
          sourceName: readCardName(cardNode.data),
          onSubmit: (payload) => void submitOutpaint(payload),
        });
        return;
      }
      // ⓪' 擦除／重绘／文字编辑：**开框选层**（文字编辑 E96-Ⅶ-18
      // 复用同一层，框可选），同样不在这里发——体要等层里框出来 ＋ 源图换成 PNG
      //（`submitRegion` 那一头收料）。
      if (op === "erase" || op === "redraw" || op === "text-edit") {
        const plan =
          op === "erase" ? resolveCardEdit(cardNode, "erase") : resolveCardMediaEdit(cardNode, op);
        if (plan.state !== "opens-mode") return;
        if (regionSelect === null) {
          // 降级，不是撒谎：没有那一层就说清"开不出来"（同扩图那一支）。
          setEditState("failed");
          setEditNote("框选依赖画布上的那一层，可这一层没有安装（在画布外渲染时就无法打开）。");
          return;
        }
        editReturnToDetailRef.current = true;
        setDetailOpen(false);
        regionSelect.startRegionSelect({
          kind: op,
          nodeId: cardNode.id,
          sourcePath: plan.sourcePath,
          sourceName: readCardName(cardNode.data),
          onSubmit: (payload) => void submitRegion(payload),
        });
        return;
      }
      // ⓪'' 移物：**开对话框**收位置描述（方向变更），同样不在这里发——
      // 体要等用户按下对话框里的「生成」（`submitMoveObject` 那一头收字）。
      if (op === "move-object") {
        // P-453 灰度：按钮已 disabled；这里再挡一道（合成点击/脚本派发绕得过 disabled）。
        if (!moveObjectEnabled) return;
        const plan = resolveCardMediaEdit(cardNode, op);
        if (plan.state !== "opens-dialog") return;
        // 每次开都从干净的一格开始：上一次失败的原因不带进新一次。
        setMoveObjectError(null);
        setShowMoveObjectDialog(true);
        return;
      }
      // ⓪''' 图片超分：先收目标尺寸，确认后才发；留空仍由后端保持源图 ×4
      //（长边超 8192 时两维等比夹取，P-449）。
      if (op === "sr") {
        const plan = resolveCardEdit(cardNode, op);
        if (plan.state !== "ready") return;
        setShowImageSuperResolutionPopover(true);
        return;
      }
      // ① B14 的「图层拆分」：★ P-318 改**开对话框**（交互型）；
      // P-370 起不在这里发——
      // 体等对话框交回两格参数，提示词取卡面草稿，由 `submitLayerDecompose` 产出。
      if (op === "layer-decompose") {
        const plan = resolveCardMediaEdit(cardNode, op);
        if (plan.state !== "opens-dialog") return;
        // 每次开都从干净的一格开始：上一次失败的原因不带进新一次（同移物）。
        setLayerDecomposeError(null);
        setShowLayerDecomposeDialog(true);
        return;
      }
      const plan = resolveCardEdit(cardNode, op as CardEditOp);
      if (plan.state !== "ready" || editInflight.current) return;
      editInflight.current = true;
      setActiveEditOp(op);
      setEditState("running");
      setEditNote(editRunningText(op));
      try {
        // 到这里只剩「去背」一支：sr 已在上面开浮层后返回（类型检查逮到
        // 原来的 `op === "sr"` 三元是死码）；擦除/重绘/扩图/移物/图层拆分也各有出口。
        // 擦除那一支本版到不了（blocked 已在上面挡住），它的传输方法在
        // `mediaEditApi` 里备着（擦除功能用）。
        const result = await mediaEditClient.removeBackground(
          plan.body as unknown as RemoveBackgroundBody,
        );
        setEditState("done");
        setEditNote(
          editDoneText(
            cardEditLabel(op),
            result.path,
            result.ignored_params,
            // ★ FLUX3 去背是白底（无 alpha）——产物口径如实上屏，
            // 免得用户把"没有透明通道"当成抠图失败（见 `REMOVE_BG_OPAQUE_OUTPUT_NOTE`）。
            op === "remove-bg" ? REMOVE_BG_OPAQUE_OUTPUT_NOTE : "",
          ),
        );
      } catch (error) {
        // 失败**不许静默**：亮后端那句（图片编辑族 500 的 `user_message` 就是"能照着做"的一句）。
        setEditState("failed");
        setEditNote(failureReasonFromError(error));
      } finally {
        editInflight.current = false;
      }
    },
    [
      cardNode,
      mediaEditClient,
      moveObjectEnabled,
      outpaintMode,
      regionSelect,
      submitMoveObject,
      submitOutpaint,
      submitRegion,
    ],
  );

  const submitImageSuperResolution = useCallback(
    async (target: ImageSuperResolutionTarget): Promise<void> => {
      if (editInflight.current) return;
      const plan = resolveCardEdit(cardNode, "sr", target);
      if (plan.state !== "ready") {
        setShowImageSuperResolutionPopover(false);
        return;
      }
      editInflight.current = true;
      setActiveEditOp("sr");
      setEditState("running");
      setEditNote(editRunningText("sr"));
      try {
        const result = await mediaEditClient.enhanceImage(
          plan.body as unknown as EnhanceImageBody,
        );
        setEditState("done");
        setEditNote(editDoneText(cardEditLabel("sr"), result.path, result.ignored_params));
      } catch (error) {
        setEditState("failed");
        setEditNote(failureReasonFromError(error));
      } finally {
        editInflight.current = false;
        setShowImageSuperResolutionPopover(false);
      }
    },
    [cardNode, mediaEditClient],
  );

  // ── 视频那一块（B14）：音频分离／字幕生成 ────────────────────────────
  //
  // 两条的失败面**两种**：抛出来的（`{code,message}`／图片编辑族三键）走 catch；
  // **in-band 的**（抽音与 ASR 文件两条：201 ＋ `{ok:false,…}`）是**返回值**——
  // 也要按失败亮出来（`ok:false` 当成功报就是"静默失败"）。
  const videoEditPlans = CARD_VIDEO_EDIT_OPS.map((op) => ({
    op: op as AnyCardEditOp,
    opId: op,
    plan: resolveCardVideoEdit(cardNode, op, { language: asrLanguage }),
  }));
  const isVideoCard = videoEditPlans[0].plan.state !== "not-a-video-card";
  // ★ P-359 B：**用户建的空卡**也要画「连线加工」块——拼接可以全靠
  // 上游（同类型整桶当输入），卡自己不必有片子。判据两格：
  //   ① 有片子（`path` 非空）⇒ 原行为照旧；
  //   ② 没有片子但**是用户空卡脸**（`isBlankCardFace`：`isEmpty` 且无工作流身份）。
  // **生成任务卡不画**——它们也带 `isEmpty: true`（`generation_task_card.py` 的建卡
  // 构造器），但 `model_id`/`currentWorkflow*` 非空 ⇒ 不算空卡脸；任务卡的出路是
  // 「生成」，不是连线加工。判据与「空卡脸」同一处（`isBlankCardFace`），不另造第二份。
  // 上面那排**单输入**工具（音频分离／字幕生成）仍只画在有片子的视频卡上
  // （见 JSX 里的 `isVideoCard` 门）——空卡没有可加工的源，画出来就是只灰/假钮。
  const showsConnectBlockOnBlankCard = path.length > 0 || isBlankCardFace;
  const showsVideoConnectBlock = resolvedType === "video" && showsConnectBlockOnBlankCard;
  // 音频块同一把标准（P-359 B 收窄）：有片子照旧，用户空音频卡新增，任务卡不画。
  const showsAudioConnectBlock = resolvedType === "audio" && showsConnectBlockOnBlankCard;
  const videoBlockedReasons = Array.from(
    new Set(
      videoEditPlans
        .map((entry) => (entry.plan.state === "blocked" ? entry.plan.reason : null))
        .filter((reason): reason is string => reason !== null),
    ),
  );

  const handleVideoEdit = useCallback(
    async (op: CardVideoEditOp): Promise<void> => {
      const plan = resolveCardVideoEdit(cardNode, op, { language: asrLanguage });
      // ⓪ 超分：**开那枚分辨率小浮层**，不在这里发（交互型：
      // 点了先开层，按「生成」才提交、按「取消」＝ abandon）。
      if (op === "super-resolution") {
        if (plan.state !== "opens-mode") return;
        setSuperResolutionResolution(defaultSuperResolutionResolution(plan.route));
        setShowSuperResolutionPopover(true);
        return;
      }
      if (plan.state !== "ready" || editInflight.current) return;
      editInflight.current = true;
      setActiveEditOp(op);
      setEditState("running");
      setEditNote(editRunningText(op));
      try {
        if (plan.op === "extract-audio") {
          const result = await mediaEditClient.extractAudio(
            plan.body as unknown as ExtractAudioBody,
          );
          if (!result.ok) {
            setEditState("failed");
            // P-261：in-band 的失败原因也走同一张映射（未知保留原句）。
            setEditNote(failureReasonCopy({ message: result.error }));
          } else {
            setEditState("done");
            setEditNote(editDoneText(cardEditLabel(op), result.path));
          }
        } else {
          const body = plan.body as unknown as AsrFileBody;
          const result =
            plan.route === "whisper"
              ? await mediaEditClient.asrWhisper(body)
              : await mediaEditClient.asrMediaKit(body);
          if (!result.ok) {
            setEditState("failed");
            // P-261：in-band 的失败原因也走同一张映射（未知保留原句）。
            setEditNote(failureReasonCopy({ message: result.error }));
          } else {
            setEditState("done");
            setEditNote(editDoneText(cardEditLabel(op), result.path));
          }
        }
      } catch (error) {
        setEditState("failed");
        setEditNote(failureReasonFromError(error));
      } finally {
        editInflight.current = false;
      }
    },
    [asrLanguage, cardNode, mediaEditClient],
  );

  // ── 连线加工三条（P-304）：拼接／合成音视频／对口型 ─────────
  //
  // P-304 定形：**一个输入的放卡上，两个输入的做节点**——这三条都是两输入，
  // 落法＝卡自己是主输入（本卡的片子），上游素材卡**连线进来**当辅输入
  // （取数见上面 `upstreamConnect`）。判据在 `edit/connectOps.ts`，卡片只做
  // "画/点/说"。拼接/合成音视频点了就发（快动作）；对口型先开对话框收提示词
  //（P-318 的输入随操作搬进节点形态，体由 `buildLipSyncCardBody` 产——
  // 空串不发键、非空原值进请求体）。
  const connectPlans = CARD_VIDEO_CONNECT_OPS.map((op) => ({
    op,
    plan: resolveCardVideoConnect(cardNode, op, upstreamConnect, connectFilename),
  }));
  // 输出名判据单独留一份给输入框的红框/就近注（plan 里的同一条原因在下面从原因列表
  // 里滤掉，避免同一句在卡上出现两次）。
  const connectFilenameCheck = resolveConnectFilename(connectFilename);
  const connectFilenameError = connectFilenameCheck.ok ? null : connectFilenameCheck.reason;
  // 剥了已知扩展名时（x.mp4→x）把**保存名**就近亮出来——不让用户靠猜/靠 tooltip。
  const connectFilenameEffective =
    connectFilenameCheck.ok &&
    connectFilenameCheck.filename !== null &&
    connectFilenameCheck.filename !== connectFilename
      ? connectFilenameCheck.filename
      : null;
  // 音频卡只画「拼接」（P-304 e1 定案：音频⊕音频属于拼接；产物由后端记录音频卡）。
  const audioConnectPlans = CARD_AUDIO_CONNECT_OPS.map((op) => ({
    op,
    plan: resolveCardVideoConnect(cardNode, op, upstreamConnect, connectFilename),
  }));
  const audioConnectBlockedReasons = Array.from(
    new Set(
      audioConnectPlans
        .map((entry) => (entry.plan.state === "blocked" ? entry.plan.reason : null))
        .filter(
          (reason): reason is string =>
            reason !== null && reason !== connectFilenameError,
        ),
    ),
  );
  const lipSyncConnectPlan = connectPlans.find((entry) => entry.op === "lip-sync")?.plan;
  const connectBlockedReasons = Array.from(
    new Set(
      connectPlans
        .map((entry) => (entry.plan.state === "blocked" ? entry.plan.reason : null))
        .filter(
          (reason): reason is string =>
            reason !== null && reason !== connectFilenameError,
        ),
    ),
  );
  // ★ P-358 第二步：本卡**全部入边**各自的作用（拼成一句可读清单）。判据在
  // `edit/connectOps.ts`；这里只画。无入边 / 非图片/视频/音频卡 ⇒ `null`（整件不画，
  // 不添噪音）。连线变化由上面那个 primitive 键触发重渲——移除边时这句同步消失/更新。
  const connectFeedbackText = useMemo(
    () =>
      formatConnectFeedback(
        describeIncomingConnectFeedback({ target: cardNode, edges: incomingConnectEdges }),
      ),
    [cardNode, incomingConnectEdges],
  );

  /** 点击那一刻现取上游（渲染那一拍的连线可能已变——与生成块同一口径）。 */
  const connectInputsNow = useCallback(
    () =>
      collectUpstreamConnectInputs(
        reactFlow.getEdges(),
        (nodeId) => reactFlow.getNode(nodeId),
        id,
      ),
    [id, reactFlow],
  );

  const handleConnectOp = useCallback(
    (op: CardConnectOp): void => {
      const plan = resolveCardVideoConnect(
        cardNode,
        op,
        connectInputsNow(),
        connectFilename,
      );
      if (op === "lip-sync") {
        // ★ 把同类参数一并清掉——本机版对口型必 500
        //（`LIP_SYNC_CLOUD_ONLY`），入口已禁用；这里再挡一道（合成点击/脚本
        // 派发绕得过 disabled），不把用户送进一个注定失败的面板。
        void plan;
        return;
      }
      if (plan.state !== "ready" || editInflight.current) return;
      editInflight.current = true;
      setActiveEditOp(op);
      setEditState("running");
      setEditNote(`「${CARD_CONNECT_LABELS[op]}」正在处理…`);
      void (async () => {
        try {
          // ready 支按 op 分裂 ⇒ body 与 client 方法逐格对型，不必强转。
          const result =
            plan.op === "concat"
              ? await mediaEditClient.concatenateVideos(plan.body)
              : await mediaEditClient.embedAudio(plan.body);
          // ★ P-358：主/上游从**实际发出去的体**读——拼接体第一条即主（有主卡＝卡自己；
          // 空主卡＝同类型上游第一条，P-359 B 的契约），其余是上游；合音的主是卡上
          // 视频、上游是那条音频。失败分支不拼这一句（原因保持不变）。
          const inputSummary =
            plan.op === "concat"
              ? formatConnectInputSummary({
                  mainPath: plan.body.video_paths[0] ?? "",
                  upstreamPaths: plan.body.video_paths.slice(1),
                })
              : formatConnectInputSummary({
                  mainPath: plan.body.video_path,
                  upstreamPaths: [plan.body.audio_path],
                });
          setEditState("done");
          // 产物经后端 MediaAssetRecorder 落回画布（source_node_id 已随体带）——
          // 完成句复用卡上小件那条"成品已入画布"的口径。
          setEditNote(
            appendConnectInputSummary(
              editDoneText(CARD_CONNECT_LABELS[op], result.path),
              inputSummary,
            ),
          );
        } catch (error) {
          setEditState("failed");
          setEditNote(failureReasonFromError(error));
        } finally {
          editInflight.current = false;
        }
      })();
    },
    [cardNode, connectFilename, connectInputsNow, mediaEditClient],
  );

  /** 对口型对话框交字：体在 `buildLipSyncCardBody` 产（P-318 三条的执行点）。 */
  const submitLipSync = useCallback(
    (prompt: string): void => {
      const plan = resolveCardVideoConnect(
        cardNode,
        "lip-sync",
        connectInputsNow(),
        connectFilename,
      );
      if (plan.state !== "opens-dialog" || editInflight.current) return;
      editInflight.current = true;
      setActiveEditOp("lip-sync");
      setEditState("running");
      setEditNote(`「${CARD_CONNECT_LABELS["lip-sync"]}」正在处理…`);
      void (async () => {
        try {
          const result = await mediaEditClient.lipSync(
            buildLipSyncCardBody({
              nodeId: plan.nodeId,
              videoPath: plan.videoPath,
              audioPath: plan.audioPath,
              prompt,
              filename: plan.filename,
            }),
          );
          setEditState("done");
          // ★ P-358：对口型同形——主＝卡上视频、上游＝那条音频（体里那两格）。
          setEditNote(
            appendConnectInputSummary(
              editDoneText(CARD_CONNECT_LABELS["lip-sync"], result.path),
              formatConnectInputSummary({
                mainPath: plan.videoPath,
                upstreamPaths: [plan.audioPath],
              }),
            ),
          );
          // 成功才关：服务端失败对话框不关、原因留在对话框里（同图层拆分口径）。
          setShowLipSyncDialog(false);
        } catch (error) {
          // 失败**不许静默**：卡面亮原因、对话框不关（输入保留）并在对话框同一格
          // 再亮一次（同图层拆分那条口径）。云限那条的**用户话**（响应体 message，
          // 唯一来源）不经通用映射直接用；其余走 P-261 映射（已知码说人话）。
          const message =
            error instanceof MediaEditApiError && error.code === LIP_SYNC_CLOUD_ONLY_CODE
              ? error.message
              : failureReasonFromError(error);
          setEditState("failed");
          setEditNote(message);
          setLipSyncError(message);
        } finally {
          editInflight.current = false;
        }
      })();
    },
    [cardNode, connectFilename, connectInputsNow, mediaEditClient],
  );

  // ── 视频超分：开分辨率小浮层 ⇒ 生成 ⇒ 按选轨发 ────────────
  //
  // 这一条与扩图／框选那几条同一种形状（都**不是点了就发**）：点了先开层
  //（交互型）：用户在层里按下「生成」，这里才产出请求体
  // 发出去；关层＝abandon。
  // 与它们**不同的那一格**：这一层不收用户参数（分辨率**按轨给默认**：
  // 本地轨 1080p／云轨 2K，见 `defaultSuperResolutionResolution`），
  // 它收的是**选轨**——打哪条路由判据在 `resolveCardVideoEdit` 里定死，层只负责如实画。
  const [showSuperResolutionPopover, setShowSuperResolutionPopover] = useState(false);
  const [superResolutionResolution, setSuperResolutionResolution] =
    useState<SuperResolutionLocalResolution>(() => defaultSuperResolutionResolution("local"));

  const superResolutionPlan = resolveCardVideoEdit(cardNode, "super-resolution");

  // ── P-94：只读预览（本地轨开层时拉一次；云轨由云端产物定，不探测）─────────
  //
  // Why 先把三格取成字符串再 `useCallback`：`superResolutionPlan` 是每次渲染新造的
  // 对象，直接依赖它会让 loader 每次换身份 ⇒ 弹层 effect 反复重拉预览（读接口也会被
  // 打成轮询）。依赖收成字符串之后，只有源片/档位/客户端真变了才换 identity。
  const superResolutionPreviewSourcePath =
    superResolutionPlan.state === "opens-mode" ? superResolutionPlan.sourcePath : null;
  const superResolutionPreviewResolution =
    superResolutionPlan.state === "opens-mode" ? superResolutionResolution : null;
  const loadSuperResolutionPreview = useCallback(
    async (): Promise<SuperResolutionPreviewResult> => {
      if (
        superResolutionPreviewSourcePath === null ||
        superResolutionPreviewResolution === null
      ) {
        return { ok: false, error: "源片路径无效，无法使用。" };
      }
      return mediaEditClient.superResolutionPreview({
        video_path: superResolutionPreviewSourcePath,
        resolution: superResolutionPreviewResolution,
      });
    },
    [mediaEditClient, superResolutionPreviewResolution, superResolutionPreviewSourcePath],
  );

  const submitSuperResolution = useCallback(async (): Promise<void> => {
    if (editInflight.current) return;
    // 判据现取一次（不是拿渲染那一拍的结果）：卡上的路径可能在开层期间被改掉，
    // 而"开层时看的那张卡"与"发的时候那张卡"不是同一张就是一次静默发错源片。
    const plan = resolveCardVideoEdit(cardNode, "super-resolution");
    if (plan.state !== "opens-mode") {
      setShowSuperResolutionPopover(false);
      return;
    }
    editInflight.current = true;
    setActiveEditOp("super-resolution");
    setEditState("running");
    setEditNote(editRunningText("super-resolution"));
    try {
      const body = buildSuperResolutionCardBody({
        nodeId: plan.sourceNodeId,
        route: plan.route,
        videoPath: plan.sourcePath,
        providerTaskId: plan.providerTaskId,
        resolution: superResolutionResolution,
      });
      const result =
        plan.route === "cloud"
          ? await mediaEditClient.videoUpscale(
              body as Parameters<typeof mediaEditClient.videoUpscale>[0],
            )
          : await mediaEditClient.superResolution(
              body as Parameters<typeof mediaEditClient.superResolution>[0],
            );
      // ★ 两条都是「201 ＋ in-band」那一族 ⇒ `ok:false` 是**返回值**，也要按失败亮出来
      //（同抽音／ASR 文件那两条的口径：`ok:false` 当成功报就是"静默失败"）。
      if (!result.ok) {
        setEditState("failed");
        // P-261：in-band 的失败原因也走同一张映射（未知保留原句）。
        setEditNote(failureReasonCopy({ message: result.error }));
      } else {
        setEditState("done");
        setEditNote(editDoneText(cardEditLabel("super-resolution"), result.path));
      }
    } catch (error) {
      setEditState("failed");
      setEditNote(failureReasonFromError(error));
    } finally {
      editInflight.current = false;
      setShowSuperResolutionPopover(false);
    }
  }, [cardNode, mediaEditClient, superResolutionResolution]);

  /** 连线加工的「输出名」格（P-304 增量；视频/音频块共用这一格）。
   *
   * 空/纯空白＝默认名（占位「留空＝默认名」是界面上的说明，修单第 1.3 节取 (b)）；
   * 非法字符/纯点号 ⇒ 输入框红框＋就近红字，且三条按钮由 `resolveCardVideoConnect`
   * 判 blocked ⇒ 不发请求（修单第 1.4 节）。非空名字不 trim、**剥掉已知媒体扩展名**
   * 后进体（`x.mp4→x`，e1 定案①；未知扩展名保留）；剥过时就近亮「保存名」。 */
  const connectFilenameField = (
    <div className="flex w-full min-w-0 flex-col gap-0.5">
      <label className="flex w-full min-w-0 items-center gap-1.5" htmlFor={`${id}-connect-filename`}>
        <span className="shrink-0 text-[11px] leading-[1.3] text-muted-foreground">输出名</span>
        <input
          id={`${id}-connect-filename`}
          data-testid="media-node-connect-filename"
          type="text"
          className={`box-border h-6 min-w-0 flex-1 rounded-sm border bg-background px-1.5 text-[12px] text-foreground focus:border-ring focus:outline-none ${
            connectFilenameError === null ? "border-input" : "border-destructive"
          }`}
          value={connectFilename}
          onChange={(event) => setConnectFilename(event.target.value)}
          placeholder="空着就按默认命名"
          title="留空时按默认名命名；名字尾部如果带着 mp4、mov、mp3 这类常见音视频后缀，系统会把它剥掉。"
          aria-invalid={connectFilenameError !== null}
          aria-describedby={
            connectFilenameError === null
              ? connectFilenameEffective === null
                ? undefined
                : `${id}-connect-filename-effective`
              : `${id}-connect-filename-error`
          }
        />
      </label>
      {connectFilenameError !== null ? (
        <span
          id={`${id}-connect-filename-error`}
          data-testid="media-node-connect-filename-error"
          className="text-[11px] leading-[1.3] text-destructive"
          role="alert"
        >
          {connectFilenameError}
        </span>
      ) : connectFilenameEffective !== null ? (
        <span
          id={`${id}-connect-filename-effective`}
          data-testid="media-node-connect-filename-effective"
          className="text-[11px] leading-[1.3] text-muted-foreground"
        >
          保存名：{connectFilenameEffective}
        </span>
      ) : null}
    </div>
  );

  // ── 静态图片卡─────────────────────────────────────────
  //
  // 图片产品卡＋空白图片卡：卡体**不滚动**、图元填可视区、点击放大。
  // 判据＝image 类型 ＋ **不是任务卡**（`not-a-task-card`＝没有 `model_id`）。
  // Why 任务卡不在此列：P-231 真机核对过，250 高的任务卡不加卡内滚动时
  // 「生成」钮落在卡框外 ~220px——任务卡的滚动与固定高度档保持不变。
  const isStaticImageCard =
    resolvedType === "image" && generation.state === "not-a-task-card";
  /** 点击 vs 拖卡的阈值：React Flow 的节点拖拽 1px 起步，普通点击的手抖在 2px 上下；
   * 4px 取「抖动放行、拖拽拦下」的分界（见 `imageZoomPressPointRef` 注）。 */
  const IMAGE_ZOOM_CLICK_SLOP_PX = 4;
  /** 图片/视频卡（有片有图）⇒ 卡面右上角统一放大钮；空白卡没有可放大的东西不画。 */
  const showsZoomButton =
    (resolvedType === "image" || resolvedType === "video") && path.length > 0;
  /** 开放大层。`returnFocusTarget` 优先（按钮自己知道该把焦点还给谁）；
   *  点图的路径没有可聚焦元素，退回当前 activeElement（通常是 body，Radix 会忽略）。 */
  const handleZoomOpen = (returnFocusTarget?: HTMLElement | null): void => {
    zoomReturnFocusRef.current =
      returnFocusTarget ??
      (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    setImageZoomOpen(true);
  };
  /** 关放大层（开合＝宿主挂/卸，见 `MediaZoomLightbox` 头注）。 */
  const handleZoomClose = (): void => {
    setImageZoomOpen(false);
  };
  const handleImageZoomPointerDown = (event: React.PointerEvent): void => {
    imageZoomPressPointRef.current = { x: event.clientX, y: event.clientY };
  };
  const handleImageZoomClick = (event: React.MouseEvent): void => {
    const pressPoint = imageZoomPressPointRef.current;
    imageZoomPressPointRef.current = null;
    if (pressPoint !== null) {
      const dragDistance = Math.hypot(
        event.clientX - pressPoint.x,
        event.clientY - pressPoint.y,
      );
      // 拖卡后的松手 click：位移超阈＝用户在拖卡，不开层。
      if (dragDistance > IMAGE_ZOOM_CLICK_SLOP_PX) return;
    }
    handleZoomOpen();
  };

  // ★ P-484：详情窗里只要还有一个**等用户确认**的编辑面开着，
  // 底栏那颗「生成」就不许再触发重新生成。判据与各浮层真正上屏的条件逐条同源
  // （下面 JSX 的 `show… && plan.state === …`）——状态残留而浮层没画时不能误挡。
  const pendingEditModeLabel: string | null =
    showSuperResolutionPopover && superResolutionPlan.state === "opens-mode"
      ? cardEditLabel("super-resolution")
      : showImageSuperResolutionPopover
        ? cardEditLabel("sr")
        : moveObjectEnabled && showMoveObjectDialog && moveObjectPlan.state === "opens-dialog"
          ? cardEditLabel("move-object")
          : showLayerDecomposeDialog && layerDecomposePlan.state === "opens-dialog"
            ? cardEditLabel("layer-decompose")
            : showLipSyncDialog && lipSyncConnectPlan?.state === "opens-dialog"
              ? CARD_CONNECT_LABELS["lip-sync"]
              : null;

  // 生成钮那一颗（渲染时按"禁不禁用"决定要不要包 Tooltip——见下面那块）。
  // ★ UX-03：本钮是卡上的**主操作**（第 4.4 节）——之前穿的是
  //   ghost＋手写细边（看着像次级），与失败卡上走主 CTA 的「重试」同角色两种皮肤。
  //   现按四档契约统一走 primary（`lib/actionTiers.ts`），皮肤随档位映射。
  // ★ P-484：编辑面开着时由**同一拍**的 `pendingEditModeLabel` 压住这颗钮；
  //   `handleGenerate` 没有其它调用路径，所以 disabled 就是唯一入口闸，不另设 handler 守卫。
  const generateButtonNode = (
    <Button
      type="button"
      data-action-tier="primary"
      variant="default"
      size="sm"
      className="flex-none"
      data-testid={GENERATE_BUTTON_TESTID}
      onClick={handleGenerate}
      disabled={
        generation.state !== "ready" ||
        pendingEditModeLabel !== null ||
        generateState === "submitting" ||
        generateState === "polling"
      }
    >
      {generateState === "submitting" ? GENERATE_BUSY_TEXT : GENERATE_BUTTON_TEXT}
    </Button>
  );

  /** 「详细编辑」底栏：生成按钮固定在底栏，任何滚动位置都在；
   *  不满足条件时禁用并写一句原因（未选模型 / 缺提示词 / 工作流能力闸）。
   *  音频卡没有直跑生成口（入口是滚动区里的「生成语音」），底栏不给它造假按钮。 */
  // ★ UX-05（第 5.3 节）：底栏统一为「状态与校验在左、主操作在右」。
  //   缺项说明（未选模型/被阻断/生成回执）走左槽 `data-slot="status"`，生成主钮走
  //   右槽 `data-slot="actions"`。
  // ★ ×N 数量档位已收口（单张生成），右槽只剩生成主钮。
  const detailFooter =
    resolvedType === "audio" ? null : (
      <div className="nodrag nopan nowheel flex flex-col gap-1">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex min-w-0 flex-1 flex-col gap-0.5" data-slot="status">
            {/* P-484：编辑面没提交时，底栏主钮为什么压住——原因必须上屏
                （禁用钮的 title 常不触发，本仓同一条口径见生成块的 Tooltip 注释）。 */}
            {pendingEditModeLabel !== null && generation.state === "ready" ? (
              <span
                className={MEDIA_NOTE_CLASS}
                data-testid={GENERATE_BLOCKED_BY_EDIT_TESTID}
              >
                {generateBlockedByEditModeText(pendingEditModeLabel)}
              </span>
            ) : null}
            {generation.state === "not-a-task-card" ? (
              <span
                className="text-[11px] leading-[1.4] text-muted-foreground"
                data-testid="media-node-generate-hint"
              >
                选一个工作流后出现生成参数与生成按钮。
              </span>
            ) : generation.state === "blocked" ? (
              <span className={MEDIA_NOTE_CLASS}>{generation.reason}</span>
            ) : null}
            {generateNote !== null && failedCardActions === null ? (
              <span
                className={`min-w-0 break-words text-[12px] leading-[1.5] ${
                  generateState === "failed" ? "text-destructive" : "text-muted-foreground"
                }`}
                data-testid={GENERATE_NOTE_TESTID}
                data-generate-status={generateState}
                role={generateState === "failed" ? "alert" : "status"}
              >
                {generateNote}
              </span>
            ) : null}
            {/* ★ P-358：本次生成**实际吃进**的参考路线（从真实提交体数出来）。 */}
            {generateReferencesNote !== null ? (
              <span
                className="min-w-0 break-words text-[11px] leading-[1.4] text-muted-foreground"
                data-testid={GENERATE_REFERENCES_TESTID}
              >
                {generateReferencesNote}
              </span>
            ) : null}
          </div>
          <div className="flex flex-none flex-wrap items-center gap-1.5" data-slot="actions">
            {generation.state === "blocked" ? (
              // 禁用要**说清为什么**：Tooltip ＋ 可见内联文字并存（同卡面旧口径）。
              <Tooltip>
                <TooltipTrigger asChild>
                  <span className="inline-flex">{generateButtonNode}</span>
                </TooltipTrigger>
                <TooltipContent>{generation.reason}</TooltipContent>
              </Tooltip>
            ) : (
              generateButtonNode
            )}
          </div>
        </div>
        <VramHint report={environmentReport} />
      </div>
    );

  // ★ UX-05（第 5.3 节）：预览固定在左栏——图片可放大、视频可播放、
  //   音频波形在预览位；空白卡给真实空态（不画假媒体）。文件名仍留在「本卡素材」区。
  //   ★ 失败态与卡面**共用同一个 `loadState`**：文件读不出来时预览也换成一行说明，
  //   不把坏 `<img>/<video>` 留在窗里（与卡面「失败后撤元素」同一条口径；文案避开
  //   「加载失败」四字，免得与卡面提示在同一屏里按文本查询撞重）。
  const detailPreview =
    resolvedType === "audio" ? (
      <AudioStage path={path} variant="detail" />
    ) : resolvedType === "image" || resolvedType === "video" ? (
      path.length === 0 ? (
        <div
          className="flex min-h-[120px] flex-1 items-center justify-center rounded-sm border border-dashed border-border bg-background px-3 text-center text-[12px] leading-[1.5] text-muted-foreground"
          data-testid="media-node-detail-preview-empty"
        >
          还没有素材。在模式里选择素材后这里显示预览。
        </div>
      ) : loadState === "failed" ? (
        <div
          className="flex min-h-[120px] flex-1 items-center justify-center rounded-sm border border-dashed border-border bg-background px-3 text-center text-[12px] leading-[1.5] text-muted-foreground"
          data-testid="media-node-detail-preview-failed"
        >
          预览不可用（文件读不出来）。
        </div>
      ) : resolvedType === "image" ? (
        // P-398：预览位里补一枚**看得见**的放大入口（C1 原句：
        // 「窗内没有放大钮」）。点图那条旧路径保留——两条入口开的是同一份 lightbox 状态。
        // 只给图片：视频自带控件、音频波形不是可放大的画面，不画假按钮。
        <div className="relative flex min-h-0 flex-1 flex-col">
          <img
            data-testid="media-node-detail-preview-element"
            src={mediaFileUrl(path, GATEWAY_BASE_URL, getWorkspaceCacheTag())}
            alt=""
            draggable={false}
            onLoad={() => setLoadState("loaded")}
            onError={() => setLoadState("failed")}
            // 点图＝开只读放大层（与卡面同一入口，复用同一份 lightbox 状态）。
            className="max-h-full min-h-[120px] w-full flex-1 cursor-zoom-in rounded-sm bg-background object-contain"
            onClick={() => handleZoomOpen()}
          />
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="absolute right-1.5 top-1.5 flex-none shadow-pop"
            data-testid={DETAIL_ZOOM_OPEN_TESTID}
            aria-label={DETAIL_ZOOM_OPEN_LABEL}
            onClick={(event) => handleZoomOpen(event.currentTarget)}
          >
            <ZoomIn aria-hidden="true" />
            {DETAIL_ZOOM_OPEN_LABEL}
          </Button>
        </div>
      ) : (
        <video
          data-testid="media-node-detail-preview-element"
          src={videoPlaybackUrl(path, undefined, GATEWAY_BASE_URL, getWorkspaceCacheTag())}
          poster={thumbnailUrl(path, GATEWAY_BASE_URL, getWorkspaceCacheTag(), VIDEO_POSTER_THUMBNAIL_WIDTH)}
          controls
          preload="metadata"
          onLoadedData={() => setLoadState("loaded")}
          onError={() => setLoadState("failed")}
          className="max-h-full min-h-[120px] w-full flex-1 rounded-sm bg-background object-contain"
        />
      )
    ) : null;

  return (
    // 卡片皮同 TextNode（样张 `.node`）——两个节点卡是同一形制，只有 body 不同。
    // `data-status` 是占位卡状态钩子（`NodeShell` 的 `data-state` 同一用途，
    //）：失败/排队两族的自动化与排查都按它分流，不用读 `data-testid` 猜。
    <div
      className={`box-border flex h-full w-full min-w-[140px] flex-col rounded-xl border bg-card text-card-foreground shadow-sm transition-[border-color,box-shadow] duration-150 ${
        selected ? "border-accent ring-1 ring-accent" : "border-border hover:border-muted-foreground/40"
      }`}
      data-testid="canvas-media-node"
      data-status={nodeStatus === "" ? undefined : nodeStatus}
    >
      {/* 拖角缩放：选中才出手柄（React Flow NodeResizer），
          松手把尺寸写回节点 `size`（`useUpdateNodeSize` → 入队落盘）。
          ★ 音频卡**不画**（「音频卡不需要能拖动变大小」）：
            尺寸策略＝固定 footprint（与文本卡同口径：不挂缩放框，按盘上 `size`）。
          ★ 图片/视频卡保留。右上角手柄与「放大」钮重叠——放大钮 z-10 在上，
            拖右上角需要从按钮边缘外起手；其余三个角不受影响（记录在回执）。 */}
      {selected && updateNodeSize !== null && resolvedType !== "audio" ? (
        <NodeResizer
          minWidth={200}
          minHeight={160}
          isVisible={selected}
          onResizeEnd={(_event, params) => {
            updateNodeSize(id, { width: params.width, height: params.height });
          }}
        />
      ) : null}
      {/* `data-has-color-tag` 是**既有钩子**（`hasColorTag = tagColors.length > 0`），
          本仓库的 CSS 已经在用它：zoom < 0.15 时**没有**彩色标签的头整条隐、
          **有**的那条只隐标题、把标签留着。 */}
      <div
        className="flex flex-none items-center gap-[7px] px-[11px] pt-[9px] pb-[7px]"
        data-has-color-tag={tags.length > 0 ? "true" : "false"}
      >
        <NodeTitleRename nodeId={id} title={name} fallbackTitle={fallbackName} />
        <NodeTagLabels tags={tags} />
      </div>
      {/* 卡片体（「图片/视频/音频卡都不得出现卡内滚动条；不是简单
          overflow-hidden 把功能裁掉」）。
          ⇒ 卡面只放**媒体**与一排入口；提示词/模型/参数/生成/编辑/连线加工全部搬进
          「详细编辑」居中对话框（`MediaDetailDialog`，窗里可滚）。三类卡体统一
          `overflow-hidden`：媒体区 `flex-1 min-h-0` 吃掉剩余高度，控件不再把卡撑爆。
          `nowheel` 让滚轮滚画布而不是卡（卡本来就不滚了，留着防意外滚动条）。 */}
      <div
        className="nowheel flex min-h-0 flex-1 flex-col gap-1.5 px-[11px] pb-[10px] overflow-hidden"
      >
        {statusFace !== null ? (
          statusFace
        ) : path.length === 0 && resolvedType === "audio" ? (
          // 空白音频卡：不许只显示「空白卡／这张卡还没有内容」——
          // 静态波形占位 ＋ 禁用播放钮 ＋「还没有音频，选择文件或生成语音」。
          <AudioStage path="" variant="card" />
        ) : path.length === 0 && (workflowIdentity !== "" || isEmptyBlankCard) ? (
          // 空卡面（#7）：占位图标＋身份行＋一句本仓自己说的话。
          // P-275 返工：空态也要给下一步（`FACE_IDLE_HINT` / `FACE_IDLE_NO_ACTION_HINT`）；
          // 图标转装饰（可见的「还没生成」已经说明状态，读屏不重复念）。
          // ★ P-359：`isEmpty` 是**用户建出来的空白卡**（不是任务卡、也不是文件丢了）——
          // 走同一张空卡脸，但标题/说明用自己的两句，且不画空的身份行。
          // ★ 真机截图逮住：`min-h-0 flex-1` 曾把这一块压到内容高度以下；
          // 但卡体改为禁止滚动后，`min-h-full flex-none` 又会独占卡体，
          // 把后面的「详细编辑」工具条裁在卡外（E96 空白视频卡）。
          // Why 统一 `min-h-0 flex-1`：空态只拿工具条之外的剩余高度，既不独占也不溢出。
          <div
            className="flex min-h-0 flex-1 flex-col items-center justify-center gap-2 px-4 py-5 text-center"
            data-testid={isBlankCardFace ? "media-node-face-empty" : "media-node-face-idle"}
          >
            <ImageIcon
              size={28}
              strokeWidth={1.5}
              className="text-muted-foreground"
              aria-hidden="true"
            />
            <span className="text-[13px] leading-[1.4] font-medium text-muted-foreground">
              {isBlankCardFace ? FACE_EMPTY_LABEL : FACE_IDLE_LABEL}
            </span>
            <span
              className={`${MEDIA_FEEDBACK_CLASS} text-center text-muted-foreground`}
              data-testid="media-node-idle-hint"
            >
              {isBlankCardFace
                ? FACE_EMPTY_HINT
                : resolvedType === "audio"
                  ? FACE_IDLE_AUDIO_HINT
                  : generation.state === "not-a-task-card"
                    ? FACE_IDLE_NO_ACTION_HINT
                    : FACE_IDLE_HINT}
            </span>
            {/* 「空白媒体卡：卡面只保留简洁空态」——不再在空卡脸上
                堆工作流身份长串（模型名已在卡面工具条摘要里；选模型/选文件/生成都在
                「详细编辑」里）。 */}
          </div>
        ) : path.length === 0 ? (
          // 路径缺失：徽章＋状态标签＋**下一步**。这一档不是"空"，是"有卡没文件"——
          // 只报「路径缺失」等于把排障入口留给用户自己猜（P-275 返工）。
          <div
            className="flex flex-none flex-col gap-1.5"
            data-testid="media-node-face-missing-path"
            role="status"
          >
            <div className="flex flex-wrap items-center gap-1.5">
              <TriangleAlert
                size={14}
                strokeWidth={1.75}
                className="flex-none text-warning"
                aria-hidden="true"
              />
              <span className={MEDIA_BADGE_CLASS}>{badge}</span>
              <span className={MEDIA_NOTE_CLASS}>{MISSING_PATH_TEXT}</span>
            </div>
            <span
              className={`${MEDIA_FEEDBACK_CLASS} text-muted-foreground`}
              data-testid="media-node-missing-path-hint"
            >
              {MISSING_PATH_HINT}
            </span>
          </div>
        ) : (
          <>
            {inlineTag !== undefined && loadState === "failed" ? (
              // 失败态**占住位置**：`MediaUnpreviewableFallback` + 固定兜底尺寸
              //（笔记第 1.6 节／第 5 节修正 3）。失败时撤掉媒体元素、留兜底块。
              // P-275 返工：兜底下补一句下一步（刷新/重新导入）——文件名与路径已在下面那排。
              // ★ e1 硬观测：350×250 卡里 120px 兜底把「提示词」输入框
              //   顶到卡片底边之外（1024×700 核对 +17.47px，半截输入框）。兜底压到
              //   80px（图标 32＋「加载失败」仍完整），让输入框整框回到卡内；正常
              //   媒体元素的 `min-h-[120px]`（MediaElement）不动。
              <>
                <div className="flex min-h-[80px] flex-1 flex-col rounded-sm">
                  <PreviewFallback
                    kind={previewKindOf(resolvedType)}
                    title={FAILED_TEXT}
                    failed
                  />
                </div>
                <span
                  className={`${MEDIA_FEEDBACK_CLASS} text-muted-foreground`}
                  role="status"
                  data-testid="media-node-media-load-hint"
                >
                  {MEDIA_LOAD_FAILED_HINT}
                </span>
              </>
            ) : resolvedType === "audio" ? (
              // 音频卡：波形撑满 ＋ 真播放/暂停钮。
              // 舞台组件在卡面与详情窗共用（`nodes/AudioStage.tsx`），空卡占位也在里面。
              <AudioStage path={path} variant="card" />
            ) : inlineTag !== undefined ? (
              // 悬停区＝媒体元素那一块（不含下面的徽章行）：鼠标进来才挂预览层，
              // 请求因此是"悬停才发"（`Hover-only` 口径）。
              // ★ 图片这一块还是**点击放大的热区**——
              // `cursor-zoom-in` 给可供性；`onPointerDown`/`onClick` 是点击 vs 拖卡
              // 的守门对（按下记坐标、点击比位移，见 `imageZoomPressPointRef` 注）。
              // Why 不挂 `nodrag`：按住图片拖＝拖卡，挂了反而废掉拖拽。
              <div
                className={`relative flex min-h-0 flex-1 flex-col ${
                  resolvedType === "image" ? "cursor-zoom-in" : ""
                }`}
                onMouseEnter={() => setHovered(true)}
                onMouseLeave={() => setHovered(false)}
                onPointerDown={resolvedType === "image" ? handleImageZoomPointerDown : undefined}
                onClick={resolvedType === "image" ? handleImageZoomClick : undefined}
              >
                <MediaElement
                  tag={inlineTag}
                  // A8：视频走画布播放那条口，其余仍是 `/files/` 直吃。
                  src={
                    resolvedType === "video"
                      ? videoPlaybackUrl(
                          path,
                          undefined,
                          GATEWAY_BASE_URL,
                          getWorkspaceCacheTag(),
                        )
                      : mediaFileUrl(path, GATEWAY_BASE_URL, getWorkspaceCacheTag())
                  }
                  // P-131b：poster 也是工作区相对文件的字节口，同样带缓存键。
                  poster={
                    resolvedType === "video"
                      ? thumbnailUrl(
                          path,
                          GATEWAY_BASE_URL,
                          getWorkspaceCacheTag(),
                          VIDEO_POSTER_THUMBNAIL_WIDTH,
                        )
                      : undefined
                  }
                  onLoaded={() => setLoadState("loaded")}
                  onFailed={() => setLoadState("failed")}
                  onPlayStateChange={resolvedType === "video" ? setVideoPlaying : undefined}
                  fillVisibleArea={isStaticImageCard}
                />
                {/* 大媒体槽的加载骨架（笔记第 5 节修正 6：只给大槽，不给每卡脉冲）。
                    `pointer-events-none`：别挡住视频 controls 的第一下点击。 */}
                {loadState === "loading" &&
                (resolvedType === "image" || resolvedType === "video") ? (
                  <PreviewSkeleton className="pointer-events-none absolute inset-0" />
                ) : null}
                {resolvedType === "video" && hovered && !videoPlaying ? (
                  <VideoHoverPreview relativePath={path} />
                ) : null}
                {/* 统一的放大钮（右上角）：图片卡原来只有「点图」一个入口，视频卡没有——
                    两卡都有一枚看得见的钮。`stopPropagation`：
                    图片卡的媒体区 onClick 也是开层，别让钮的点击穿下去变成两下。 */}
                {showsZoomButton ? (
                  <Button
                    type="button"
                    variant="secondary"
                    size="icon"
                    className="nodrag nopan nowheel absolute right-1.5 top-1.5 z-10 size-6 flex-none rounded-full border border-border bg-popover/90 text-foreground shadow-pop hover:bg-secondary"
                    data-testid={ZOOM_OPEN_TESTID}
                    aria-label={ZOOM_OPEN_LABEL}
                    onPointerDown={(event) => event.stopPropagation()}
                    onClick={(event) => {
                      event.stopPropagation();
                      handleZoomOpen(event.currentTarget);
                    }}
                  >
                    <ZoomIn aria-hidden="true" />
                  </Button>
                ) : null}
              </div>
            ) : null}
            {inlineTag === undefined ? (
              // A8：没有内联元素的那几类（`file` 等）改走**文本降级路径**——
              // 读得了就给摘录、读不了就回 `Preview not supported`
              // （判据在后端 `text_preview` 的扩展名/尺寸闸，不在这里重复一份）。
              // 它是一个块（`<pre>`），所以独占一行、不与下面那排徽章同排。
              <TextFilePreview relativePath={path} />
            ) : null}
            <div className="flex flex-none flex-wrap items-center gap-1.5">
              <span className={MEDIA_BADGE_CLASS}>{badge}</span>
              {inlineTag !== undefined && loadState === "loading" ? (
                <span className={MEDIA_NOTE_CLASS}>{LOADING_TEXT}</span>
              ) : null}
              {/* 路径是排障入口，走 mono（MASTER 第 3 节「等宽仅三处」里的文件路径那一处）。 */}
              <span className="min-w-0 truncate font-mono text-[11px] text-muted-foreground">{path}</span>
            </div>
          </>
        )}
        {/* 卡面工具条：卡面只留**媒体 + 入口**——生成/编辑/参数/
            提示词全部搬进「详细编辑」。这是卡面唯一的动作面，也让三类卡长得一样。
            状态面（失败/在途）自带动作区，不挤这一条（状态面本身就是当前卡面）。 */}
        {/* ★ P-267：本地失败也占卡面（`statusFace` 非空），但动作仍归工具条——
            失败面自己不画动作时，这一排必须留着，否则失败卡上只剩一句话、没有出路。 */}
        {statusFace === null || localFailure ? (
          <div className="nodrag nopan flex flex-none flex-wrap items-center gap-1.5 border-t border-rule pt-[7px]">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="flex-none border border-border bg-card hover:border-muted-foreground/40 hover:bg-secondary"
              data-testid={MEDIA_DETAIL_OPEN_TESTID}
              onClick={() => setDetailOpen(true)}
            >
              <SlidersHorizontal aria-hidden="true" className="size-3.5" />
              {MEDIA_DETAIL_OPEN_TEXT}
            </Button>
            {/* E96：本轮提交/轮询失败时，重试必须留在**卡面**；只放在详细编辑
                Portal 里，用户关上窗就只剩一张失败卡，找不到恢复入口。 */}
            {generateState === "failed" && !isFailureStatus && canRetryGeneration ? (
              <span
                className="flex flex-wrap items-center gap-2"
                data-testid="media-node-generate-retry-actions"
                role="group"
                aria-label="失败处理"
              >
                {renderCardActions("media-node-generate")}
              </span>
            ) : null}
            {/* 语音走独立的同步口（没有 generation retry 执行号）：失败后重调同一条
                handleGenerateSpeech，复用当前提示词/模型/音色，不造一个必 400 的重试钮。 */}
            {resolvedType === "audio" && speechState === "failed" ? (
              <Button
                type="button"
                variant="default"
                size="sm"
                data-testid={SPEECH_RETRY_TESTID}
                onClick={() => void handleGenerateSpeech()}
                // 本钮只在 failed 档渲染；submitting 态归上面那颗主按钮管，
                // 在这里判 submitting 永远为假（tsc 逮到死比较）。
                disabled={speechPromptIsBlank}
              >
                <RotateCcw aria-hidden="true" />
                {SPEECH_RETRY_TEXT}
              </Button>
            ) : null}
            {modelSummary !== null ? (
              <span className="min-w-0 flex-1 truncate text-[11px] leading-[1.3] text-muted-foreground">
                {resolveCardModelDisplayName(modelIdOnCard, workflowOptions) ?? modelSummary}
              </span>
            ) : null}
          </div>
        ) : null}
        {/* 详细编辑窗：承载原有的**全部**块（提示词/模型/参数/生成/编辑/连线加工）。
            它们与卡面工具条共用同一批 handler/state——不是第二套生成实现。 */}
        <MediaDetailDialog
          open={detailOpen}
          onClose={() => setDetailOpen(false)}
          footer={detailFooter}
          preview={detailPreview}
        >
        {/* 分区：「本卡素材 / 模型与参数 / 提示词 / 生成 /
            编辑工具 / 标签」——同一块里的东西归拢，窗内仍可滚动。
            ★ UX-05：媒体本体已上移到左栏预览位，本区只留「换素材/文件名」。 */}
        {/* 「本卡素材」（单独成区；P-458 去掉空白卡的「选择文件」
            入口——文生视频/首尾帧/全能参考三档已能选相应素材，这枚是重复入口）。
            ★ UX-05：音频波形已上移到左栏预览位（`detailPreview`），本区不再重复渲染。
            ★ P-458：没有素材时**整区不画**——旧 else 分支会渲染一个空文件名 span，
            等于在窗里留一行空白；不补「暂无素材」之类的占位文案。 */}
        {path.length > 0 ? (
          <MediaDetailSection title="卡片素材" testid="media-node-detail-section-asset">
            {/* 已经有素材的卡：这一区显示素材**文件名**（卡面徽章行已有完整 path；
                这里再写一遍全路径会与卡面同屏出现两个同名文本，读屏/自动化都会认重）。 */}
            <span
              className="min-w-0 truncate font-mono text-[11px] leading-[1.3] text-muted-foreground"
              title={path}
              data-testid="media-node-detail-asset-path"
            >
              {fileNameFromPath(path)}
            </span>
          </MediaDetailSection>
        ) : null}
        {/* 选模型：图片/视频按 t2i·i2i 表；音频按语音模型注册表
            （`/api/models/speech`，参数集逐模型动态画）。 */}
        <MediaDetailSection
          // 图片/视频这一格选的是 ComfyUI 工作流（`model_id` 存 workflowId）；
          // 音频那格是真正的 TTS 模型 ⇒ 标题按媒种分开，不把工作流叫模型（P-403）。
          title={resolvedType === "image" || resolvedType === "video" ? "工作流与参数" : "模型与参数"}
          testid="media-node-detail-section-model"
        >
        {resolvedType === "audio" ? (
          <SpeechModelParams
            models={speechModels}
            loadError={speechModelsError}
            selectedModelId={speechModelId === "" ? null : speechModelId}
            values={{ ...speechParams, voice_id: voiceId }}
            voices={speechVoices}
            hiddenParamKeys={["voice_id"]}
            onPickModel={handleSpeechModelPick}
            onChange={handleSpeechParamChange}
            onRetry={retrySpeechModels}
          />
        ) : null}
        {resolvedType === "image" || resolvedType === "video" ? (
          <div className="flex flex-none flex-col gap-1">
            <CardModelSelect
              kind={resolvedType}
              hasSource={path.length > 0}
              currentModelId={modelIdOnCard === "" ? null : modelIdOnCard}
              workflows={workflowOptions}
              loadError={workflowLoadError}
              loading={workflowLoading}
              onModelPick={handleModelPick}
              onRetry={retryWorkflows}
            />
            {modelWriteError !== null ? (
              <span
                className="text-[11px] leading-[1.3] text-destructive"
                role="alert"
                data-testid="media-node-model-write-error"
              >
                {modelWriteError}
              </span>
            ) : null}
            {/* 视频「生成模式」：三档与 model_id 一一对应，
                模式由 model_id＋槽位推导；不新增第三份状态（见 `derivedVideoMode`）。 */}
            {resolvedType === "video" ? (
              <div className="flex flex-col gap-1">
                <span className="text-[11px] font-semibold text-muted-foreground">生成模式</span>
                <div
                  className="grid grid-cols-3 gap-1"
                  role="group"
                  aria-label="生成模式"
                  data-testid="media-node-video-mode"
                >
                  {(
                    [
                      ["text", "文生视频", "h3_t2v：无需首尾帧"],
                      ["keyframes", "首尾帧", "h3_t2v：需要填首帧与尾帧"],
                      ["reference", "全能参考", "h3_r2v，可带参考图 1/2/3"],
                    ] as const
                  ).map(([mode, label, hint]) => {
                    const selected = derivedVideoMode === mode;
                    return (
                      <button
                        key={mode}
                        type="button"
                        aria-pressed={selected}
                        title={hint}
                        data-testid={`media-node-video-mode-${mode}`}
                        className={`flex h-8 cursor-pointer flex-col items-center justify-center rounded-sm border px-1 text-[11px] leading-[1.2] transition-colors duration-150 ${
                          selected
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-border bg-card text-foreground hover:border-muted-foreground/40 hover:bg-secondary"
                        }`}
                        onClick={() => handleVideoModePick(mode)}
                      >
                        <span>{label}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ) : null}
          </div>
        ) : null}
        {/* 时长与参数 chip：跟着「模型与参数」归拢。
            判据都在各自模块（`cardDuration` / `cardParams`），不是时长/参数卡时整件不画。 */}
        <CardDurationControl node={{ id, type: resolvedType, data }} />
        <CardParamsControl
          node={{ id, type: resolvedType, data }}
          workflow={workflowRow}
          workflowLoading={workflowLoading}
        />
        </MediaDetailSection>
        <MediaDetailSection title="提示词" testid="media-node-detail-section-prompt">
        {/* 提示词块：**没接写入口就整个不画**——画一个点不动的编辑框比不画更坏
            （`nodeDataWrite.ts` 的缺省口径）。三个类名 `nodrag nopan nowheel` 是必需的：
            没有它们，在文本框里按下鼠标会被 React Flow 抢去做拖拽/平移。 */}
        {updateNodeData !== null ? (
          <div className="nodrag nopan nowheel flex flex-none flex-col gap-1">
            <textarea
              id={promptInputId}
              aria-label={PROMPT_LABEL}
              // 输入框皮：控件档圆角 + input 描边 + 沉底（`--background`，与卡面拉开一档）；
              // focus 走橙信号（MASTER 第 5.3 节）。
              // ★ `box-border`：本仓刻意不引 preflight，`w-full` 按**内容盒**算会把外框
              //   撑出父内容宽 14px（px-1.5 12 ＋ 边框 2）——375 宽真机核对卡体横向
              //   溢出的唯一来源（同 `MediaImportForm` 的 textarea 同例）。
              className="box-border w-full resize-y rounded-sm border border-input bg-background px-1.5 py-1 font-sans text-[12px] leading-[1.4] text-foreground focus:border-ring focus:outline-none"
              // 输入框的既有埋点名——用它自己的名字。
              data-action-ui-id={PROMPT_INPUT_UI_ID}
              rows={PROMPT_INPUT_ROWS}
              value={promptDraft}
              onChange={handlePromptChange}
            />
            <div className="flex items-center gap-1.5">
              <Button
                type="button"
                data-action-tier="secondary"
                variant="secondary"
                size="sm"
                data-testid="media-node-prompt-save"
                onClick={handleSavePrompt}
              >
                {PROMPT_SAVE_TEXT}
              </Button>
              {promptNote !== null ? (
                <span
                  // 结果提示：存上走弱化档，没存上走状态红（role 也跟着分，见下）。
                  className={`text-[11px] leading-[1.3] ${
                    promptState === "node-gone" ? "text-destructive" : "text-muted-foreground"
                  }`}
                  data-testid="media-node-prompt-note"
                  role={promptState === "node-gone" ? "alert" : "status"}
                >
                  {promptNote}
                </span>
              ) : null}
            </div>
          </div>
        ) : null}
        </MediaDetailSection>
        <MediaDetailSection title="生成" testid="media-node-detail-section-generate">
        {/* 图片落点（P-231）：只画在货单声明了 `image_paths.spots` 的任务卡上
            （h3_t2v 的首帧/尾帧；h3_r2v 的参考图 1/2/3）。判据在
            `canvas/cardImageSpots.ts`——不是落点卡时整件不画。 */}
        <CardImageSpotsControl node={cardNode} />
        {/* 没有图片落点的图片/视频卡（如 flux3_klein_t2i / qwen_image_edit）：生成区
            给一句兜底说明——按钮在底栏，别让这一区只剩空标题。 */}
        {resolvedType !== "audio" && resolveCardImageSpots(cardNode).state !== "ready" ? (
          <span className="text-[11px] leading-[1.4] text-muted-foreground" data-testid="media-node-generate-empty-hint">
            参数在上方；点底栏「生成」提交。参考图能力见工作流那一行的说明。
          </span>
        ) : null}
        {/* 未选模型的说明与数量档位在**底栏**（`detailFooter`）——那里任何滚动位置
            都看得见（sticky footer）。这里不重复画。 */}
        {/* 语音块（P-109）：只画在**音频卡**上，**不要求 `model_id`**——真实音频产品卡
            没有那一格。与生成块完全独立：那条路把 `model_id` 当工作流 id，语音口把
            同一格当 TTS 模型名 ⇒ 音频卡在那条路上只能 blocked（见模块头）。
            三个类名 `nodrag nopan nowheel` 与另两块同一条理由（防 React Flow 抢手势）。 */}
        {resolvedType === "audio" ? (
          <div
            className="nodrag nopan nowheel mt-0.5 flex flex-none flex-wrap items-center gap-1.5 border-t border-rule pt-[7px]"
            data-testid={SPEECH_BLOCK_TESTID}
          >
            {/* 音色的**唯一选择面**在下方「音色」面板（用户复核：参数下拉、
                生成块选择器、面板三处并存会打架）。这里只**只读**显示真正会随生成体
                提交的那个值，并指路；不再放第二个下拉/触发器。 */}
            <span
              className="min-w-0 break-words text-[11px] leading-[1.3] text-muted-foreground"
              data-testid={SPEECH_CURRENT_VOICE_TESTID}
            >
              当前音色：{voiceDisplayName}
            </span>
            {updateNodeData !== null ? (
              // ★ UX-05：双栏后右栏变窄（1024 时约 576px）——这句 `flex-none` 的
              //   max-content 宽会顶出右边界；给 `min-w-0 max-w-full` 让它换行。
              <span className="min-w-0 max-w-full break-words text-[11px] leading-[1.3] text-muted-foreground">
                {SPEECH_VOICE_CHANGE_HINT}
              </span>
            ) : null}
            {/* 管理入口：去素材库的「音色」页签（浏览/克隆/设计/去噪都在那一页）。
                href 保留键盘与状态栏语义；真实跳转走 `openAssetsTab`（导航＋投递页签
                一步完成，已在素材库时由实时监听接住）。 */}
            <a
              href={pageHash("assets")}
              data-testid={MANAGE_VOICES_TESTID}
              data-action-ui-id={MANAGE_VOICES_UI_ID}
              className="flex-none cursor-pointer rounded-sm px-1 py-1.5 text-[11px] leading-none text-muted-foreground underline underline-offset-2 transition-colors duration-150 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
              onClick={(event) => {
                // Why 拦默认跳转：路由是壳层的 hash 路由，交给 `openAssetsTab` 统一
                // 处理（它同时把「音色」页签请求投进 pending 槽），避免两套导航各走各的。
                event.preventDefault();
                openAssetsTab(ASSETS_VOICES_TAB_ID);
              }}
            >
              {MANAGE_VOICES_TEXT}
            </a>
            {speechPromptIsBlank ? (
              // 禁用要**说清为什么**：与生成块同款——Tooltip ＋ 可见的内联文字并存
              //（禁用钮不吃 hover，触发面在包壳 span 上）。
              <Tooltip>
                <TooltipTrigger asChild>
                  <span className="inline-flex">{speechButtonNode}</span>
                </TooltipTrigger>
                <TooltipContent>{SPEECH_PROMPT_REQUIRED_REASON}</TooltipContent>
              </Tooltip>
            ) : (
              speechButtonNode
            )}
            {speechPromptIsBlank ? (
              // ★ UX-05：同上——窄栏里长句要能换行，不顶出右边界。
              <span className={`min-w-0 max-w-full break-words ${MEDIA_NOTE_CLASS}`}>
                {SPEECH_PROMPT_REQUIRED_REASON}
              </span>
            ) : null}
            {speechNote !== null ? (
              <span
                // 结果提示：成功走弱化档，失败走状态红（role 也跟着分，与另两块同款）。
                // ★ P-109 真机首枪见过成功那句从按钮右侧溢出卡片右边界（≈491px 宽
                //   提示压在 463px 卡上）——长句给一个可收缩、可断词的下限，别把卡面
                //   撑出去（`min-width:auto` 的 flex 项按整句宽度排版）。
                className={`min-w-0 break-words text-[11px] leading-[1.3] ${
                  speechState === "failed" ? "text-destructive" : "text-muted-foreground"
                }`}
                data-testid={SPEECH_NOTE_TESTID}
                data-speech-status={speechState}
                role={speechState === "failed" ? "alert" : "status"}
              >
                {speechNote}
              </span>
            ) : null}
            {/* ★ P-358：语音口的参考路线回显（语音体不收参考素材；连了边就必须
                说清"未参与"，没连边不画——与生成块同一套生命周期）。 */}
            {speechReferencesNote !== null ? (
              <span
                className="min-w-0 break-words text-[11px] leading-[1.3] text-muted-foreground"
                data-testid={SPEECH_REFERENCES_TESTID}
              >
                {speechReferencesNote}
              </span>
            ) : null}
          </div>
        ) : null}
        </MediaDetailSection>
        {/* 音色：**嵌入完整的同一个 `VoicePanel`**（`mode="studio"`）
            ——列表/搜索/试听/克隆/设计都在；行上「用这个音色」写回本卡。用户
            复核「音色出现三处、两个选择器打架」后收敛：面板标题关掉（`hideTitle`），
            参数区不再画 `voice_id`，卡内 `VoiceSelect` 撤掉——本面板是**唯一选择面**。
            资产页用 `mode="manage"`（只有管理，无设计）。 */}
        {resolvedType === "audio" ? (
          <MediaDetailSection title="音色" testid="media-node-detail-section-voice">
            {/* 唯一选择面＝下面这面板；这一行只放「回到服务端默认」这个**重置口**和
                写失败原句（面板标题已关，分区标题只出现这一处）。 */}
            {updateNodeData !== null && (voiceId !== "" || voiceWriteError !== null) ? (
              <div className="flex flex-wrap items-center gap-2">
                {voiceId !== "" ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="flex-none border border-border bg-card"
                    data-testid={SPEECH_USE_DEFAULT_VOICE_TESTID}
                    onClick={() => handleVoiceSelect("")}
                  >
                    {SPEECH_USE_DEFAULT_VOICE_TEXT}
                  </Button>
                ) : null}
                {voiceWriteError !== null ? (
                  <span
                    className="min-w-0 break-words text-[11px] leading-[1.3] text-destructive"
                    role="alert"
                    data-testid={SPEECH_VOICE_WRITE_ERROR_TESTID}
                  >
                    {voiceWriteError}
                  </span>
                ) : null}
              </div>
            ) : null}
            <VoicePanel
              client={voiceClient}
              baseUrl={GATEWAY_BASE_URL}
              mode="studio"
              hideTitle
              selectedVoiceId={voiceId === "" ? undefined : voiceId}
              // 没有写入口时不给面板挂「用这个音色」——不画一颗点不动的钮。
              onPickVoice={
                updateNodeData === null
                  ? undefined
                  : (nextVoiceId) => handleVoiceSelect(nextVoiceId)
              }
            />
          </MediaDetailSection>
        ) : null}
        {/* ★ P-358 第二步：**连线即见**——本卡入边各自干什么。
            位置独立于「编辑工具」区（任务卡没有编辑工具，但连线反馈照样要有）；
            只有 image/video/audio 卡且真有入边时才画（判据在 `connectOps.ts`）。 */}
        {connectFeedbackText !== null ? (
          <div
            className="nodrag nopan mt-0.5 flex flex-none flex-col gap-0.5"
            data-testid={CONNECT_FEEDBACK_TESTID}
          >
            <span className="min-w-0 break-words text-[11px] leading-[1.4] text-muted-foreground">
              {connectFeedbackText}
            </span>
          </div>
        ) : null}
        {isImageCard || showsVideoConnectBlock || showsAudioConnectBlock ? (
        <MediaDetailSection title="编辑工具" testid="media-node-detail-section-tools">
        {/* ★ P-358 第二步：**连线即见**——本卡入边各自干什么。
            位置：语音块之后、下面那几块加工/编辑块之前——就是**加工块的入口处**：
            用户刚拖完一条线，眼睛落在"这张卡能拿这条线做什么"上；同时它**不在生成块里**
            （不掺生成状态那句），也不压在任何按钮上面（独占一行、纯文本）。
            只有 image/video/audio 卡、且真有入边时才画（判据见 `connectOps.ts` 的
            `describeIncomingConnectFeedback`；file/占位卡与无边卡整件不画）。 */}
        {/* 音频卡「连线加工」块（P-304；P-359 B 收窄门）：音频只有**拼接**一条。
            有片子的音频卡照旧，**用户空音频卡**也画（同类型上游整桶当输入），
            生成任务卡不画（判据见 `showsAudioConnectBlock`）。
            与视频块同形制（`nodrag nopan nowheel` ＋ 顶部细线）；主输入＝本卡音频，
            上游音频卡连线进来。产物容器仍是 `.mp4`，但后端按输入桶归为**音频卡**
            （e1 定案；见 `edit/connectOps.ts` 头注）。 */}
        {showsAudioConnectBlock ? (
          <div
            className="nodrag nopan nowheel mt-0.5 flex flex-none flex-wrap items-center gap-1.5 border-t border-rule pt-[7px]"
            data-testid={AUDIO_CONNECT_BLOCK_TESTID}
          >
            {connectFilenameField}
            {audioConnectPlans.map((entry) => {
              const blocked = entry.plan.state === "blocked";
              const running = activeEditOp === entry.op && editState === "running";
              return (
                <Button
                  key={entry.op}
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="flex-none border border-border bg-card hover:border-muted-foreground/40 hover:bg-secondary"
                  data-testid={`media-node-edit-${entry.op}`}
                  onClick={() => handleConnectOp(entry.op)}
                  disabled={blocked || editState === "running"}
                  title={entry.plan.state === "blocked" ? entry.plan.reason : undefined}
                >
                  {running ? EDIT_RUNNING_LABEL : CARD_CONNECT_LABELS[entry.op]}
                </Button>
              );
            })}
            {audioConnectBlockedReasons.map((reason) => (
              <span key={reason} className={MEDIA_NOTE_CLASS}>
                {reason}
              </span>
            ))}
            {editNote !== null && activeEditOp === "concat" ? (
              <span
                className={`min-w-0 break-words text-[11px] leading-[1.3] ${
                  editState === "failed" ? "text-destructive" : "text-muted-foreground"
                }`}
                data-testid={AUDIO_EDIT_NOTE_TESTID}
                data-edit-status={editState}
                role={editState === "failed" ? "alert" : "status"}
              >
                {editNote}
              </span>
            ) : null}
          </div>
        ) : null}
        {/* 图片小件块：只画在**图片产品卡**上（有 path；任务卡/空卡没有图可编）。
            块顶分隔线走 `--rule`（与生成／提示词两块同款）。 */}
        {isImageCard ? (
          <div
            className="nodrag nopan nowheel mt-0.5 flex flex-none flex-wrap items-center gap-1.5 border-t border-rule pt-[7px]"
            data-testid="media-node-edit"
          >
            <span className="w-full text-[11px] leading-[1.4] text-muted-foreground" data-testid="media-node-edit-input-note">
              {imageEditInputSummary(moveObjectEnabled)}
            </span>
            <div className="grid w-full grid-cols-2 gap-1.5">
            {imageEditEntries.map((entry) => {
              const blocked = entry.plan.state === "blocked";
              const running = activeEditOp === entry.op && editState === "running";
              // ★ P-453：移动对象灰度——入口保留可见、禁用；
              // 理由走按钮下面那行**可见小字**（disabled 元素的 title 常不触发）。
              const moveObjectGrayed = entry.op === "move-object" && !moveObjectEnabled;
              return (
                <div key={entry.op} className="flex min-w-0 flex-col gap-0.5">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="w-full justify-start border border-border bg-card hover:border-muted-foreground/40 hover:bg-secondary"
                    data-testid={`media-node-edit-${entry.op}`}
                    onClick={() => void handleEdit(entry.op)}
                    disabled={blocked || editState === "running" || moveObjectGrayed}
                    // 判据写在原地（不借上面那个布尔）——TS 的判别式联合要靠这一句收窄。
                    title={
                      moveObjectGrayed
                        ? MOVE_OBJECT_DISABLED_REASON
                        : entry.plan.state === "blocked"
                          ? entry.plan.reason
                          : undefined
                    }
                    // 读屏可达：把禁用理由挂到按钮上（指到下面那行可见文本）。
                    aria-describedby={
                      moveObjectGrayed ? imageEditNoteId(entry.op) : undefined
                    }
                  >
                    {running ? EDIT_RUNNING_LABEL : cardEditLabel(entry.op)}
                  </Button>
                  <span
                    id={imageEditNoteId(entry.op)}
                    className="min-w-0 text-[10px] leading-[1.3] text-muted-foreground"
                  >
                    {moveObjectGrayed
                      ? MOVE_OBJECT_DISABLED_REASON
                      : (IMAGE_EDIT_INPUT_NOTES[entry.op] ?? "")}
                  </span>
                </div>
              );
            })}
            </div>
            {blockedReasons.map((reason) => (
              // 禁用要**说清为什么**（缺的那件工具；B2 的三条见 `edit/cardEdit.ts`、
              // B14 的四条见 `edit/mediaEditOps.ts` —— 两处判词同一口径）。
              <span key={reason} className={MEDIA_NOTE_CLASS}>
                {reason}
              </span>
            ))}
            {showImageSuperResolutionPopover ? (
              <ImageSuperResolutionPopover
                running={activeEditOp === "sr" && editState === "running"}
                // E96-Ⅵ-13：档位要按原图比例换像素 ⇒ 浮层自己量这张源图（节点 data
                // 与资产索引都没有宽高）。这里只多传一条工作区相对路径，判据不动。
                sourcePath={path}
                onConfirm={(target) => void submitImageSuperResolution(target)}
                onCancel={() => setShowImageSuperResolutionPopover(false)}
              />
            ) : null}
            {/* 移物对话框（方向变更）：只在这一条**开得了**时画
                （`opens-dialog`；卡不是图片卡／路径发不出去时判据给的是别的 state）。
                P-453：灰度期开关关着时连存量开框状态也不画。 */}
            {moveObjectEnabled && showMoveObjectDialog && moveObjectPlan.state === "opens-dialog" ? (
              <MoveObjectDialog
                running={activeEditOp === "move-object" && editState === "running"}
                error={moveObjectError}
                onConfirm={(prompt, resolution) => void submitMoveObject(prompt, resolution)}
                onCancel={() => setShowMoveObjectDialog(false)}
              />
            ) : null}
            {/* 图层拆分对话框（P-318；P-370／P-371／P-372 改；E96 可编辑）：
                提示词来自卡面草稿（框里可直接改、提交时同步回卡面，必填），两格参数＝长边尺寸＋图层数。 */}
            {showLayerDecomposeDialog && layerDecomposePlan.state === "opens-dialog" ? (
              <LayerDecomposeDialog
                prompt={promptDraft}
                running={activeEditOp === "layer-decompose" && editState === "running"}
                error={layerDecomposeError}
                onConfirm={(selection) => void submitLayerDecompose(selection)}
                onCancel={() => setShowLayerDecomposeDialog(false)}
              />
            ) : null}
            {editNote !== null ? (
              <span
                className={`text-[11px] leading-[1.3] ${
                  editState === "failed" ? "text-destructive" : "text-muted-foreground"
                }`}
                data-testid={EDIT_NOTE_TESTID}
                data-edit-status={editState}
                role={editState === "failed" ? "alert" : "status"}
              >
                {editNote}
              </span>
            ) : null}
            <VramHint report={environmentReport} />
          </div>
        ) : null}
        {/* 视频那一块：**连线加工**只按类型画（P-359 B：空视频卡也能拼）；
            上面的单输入工具（音频分离／字幕生成）仍只画在**有片子的视频卡**上
            （视频工具条那两条；空卡没有片子可编）。语言三档沿用同一格。 */}
        {showsVideoConnectBlock ? (
          <div
            className="nodrag nopan nowheel mt-0.5 flex flex-none flex-wrap items-center gap-1.5 border-t border-rule pt-[7px]"
            data-testid={VIDEO_EDIT_BLOCK_TESTID}
          >
            <span className="w-full text-[11px] leading-[1.4] text-muted-foreground" data-testid="media-node-edit-video-input-note">
              {VIDEO_EDIT_INPUT_SUMMARY}
            </span>
            {isVideoCard ? (
              <>
                {videoEditPlans.map((entry) => {
                  const blocked = entry.plan.state === "blocked";
                  const running = activeEditOp === entry.op && editState === "running";
                  return (
                    <Button
                      key={entry.op}
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="flex-none border border-border bg-card hover:border-muted-foreground/40 hover:bg-secondary"
                      data-testid={`media-node-edit-${entry.op}`}
                      onClick={() => void handleVideoEdit(entry.opId)}
                      disabled={blocked || editState === "running"}
                      title={entry.plan.state === "blocked" ? entry.plan.reason : undefined}
                    >
                      {running ? EDIT_RUNNING_LABEL : cardEditLabel(entry.op)}
                    </Button>
                  );
                })}
                <label className="flex items-center gap-1" htmlFor={`${id}-asr-language`}>
                  <span className="text-[11px] text-muted-foreground">识别语言</span>
                  <select
                    id={`${id}-asr-language`}
                    className="h-7 rounded-sm border border-input bg-background px-1 text-[11px]"
                    data-testid={ASR_LANGUAGE_SELECT_TESTID}
                    value={asrLanguage}
                    onChange={(event) => setAsrLanguage(event.target.value as AsrLanguage)}
                  >
                    {ASR_LANGUAGES.map((language) => (
                      <option key={language} value={language}>
                        {ASR_LANGUAGE_LABELS[language]}
                      </option>
                    ))}
                  </select>
                </label>
              </>
            ) : null}
            {/* P-304 连线加工三条：卡是主输入，缺的辅输入靠**连线**补——
                禁用时 title＋注注明缺什么（不写"暂不支持"）。
                ★ 另起一行（`w-full` ＋ 顶部细线）：这两族操作**输入方式不同**
                （上面三条是单输入、点开即用；这三条要上游连线才有料）。分隔线是
                **结构性信息**不是装饰——不分行时卡一拉宽就混成一排，用户看不出
                "为什么这三条灰着"。不加文字标签：卡窄，标签只会挤掉按钮；禁用
                原因那几句已经把"缺什么"说清。 */}
            <div className="flex w-full flex-wrap items-center gap-1.5 border-t border-rule pt-[7px]">
              {connectFilenameField}
              {connectPlans.map((entry) => {
                const blocked = entry.plan.state === "blocked";
                const lipSyncUnavailable = entry.op === "lip-sync";
                const running = activeEditOp === entry.op && editState === "running";
                return (
                  <Button
                    key={entry.op}
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="flex-none border border-border bg-card hover:border-muted-foreground/40 hover:bg-secondary"
                    data-testid={`media-node-edit-${entry.op}`}
                    onClick={() => handleConnectOp(entry.op)}
                    disabled={blocked || lipSyncUnavailable || editState === "running"}
                    // 对口型本机必失败（修单第 2.1 节）：hover 就先告知"需云端"，不靠点完 500。
                    title={
                      entry.plan.state === "blocked"
                        ? entry.plan.reason
                        : entry.op === "lip-sync"
                          ? LIP_SYNC_CLOUD_ONLY_NOTICE
                          : undefined
                    }
                  >
                    {running
                      ? EDIT_RUNNING_LABEL
                      : CARD_CONNECT_LABELS[entry.op]}
                    {/* P-363：对口型**常驻**标「未开放」——与
                        `title` 的 hover 告知两段并用；按钮禁用/可点/在跑三态都在
                        （它说的是"这一条本版没开放"，不是"现在点不了"）。 */}
                    {entry.op === "lip-sync" ? (
                      <Badge
                        variant="outline"
                        className="rounded-sm px-1 py-0 text-[10px] leading-none font-normal text-muted-foreground"
                        data-testid={LIP_SYNC_UNAVAILABLE_BADGE_TESTID}
                      >
                        {LIP_SYNC_UNAVAILABLE_LABEL}
                      </Badge>
                    ) : null}
                  </Button>
                );
              })}
            </div>
            {[
              ...videoBlockedReasons,
              ...connectBlockedReasons,
              // ★ 对口型入口禁用后，把「为什么」常驻写出来（不靠 hover）。
              ...(connectPlans.some((entry) => entry.op === "lip-sync")
                ? [LIP_SYNC_CLOUD_ONLY_NOTICE]
                : []),
            ].map((reason) => (
              <span key={reason} className={MEDIA_NOTE_CLASS}>
                {reason}
              </span>
            ))}
            {editNote !== null ? (
              <span
                className={`text-[11px] leading-[1.3] ${
                  editState === "failed" ? "text-destructive" : "text-muted-foreground"
                }`}
                data-testid={VIDEO_EDIT_NOTE_TESTID}
                data-edit-status={editState}
                role={editState === "failed" ? "alert" : "status"}
              >
                {editNote}
              </span>
            ) : null}
            <VramHint report={environmentReport} />
            {/* 超分那枚分辨率小浮层：只在这一条**开得了层**时画
                （`opens-mode`；卡不是视频卡／路径发不出去时判据给的是别的 state）。 */}
            {showSuperResolutionPopover && superResolutionPlan.state === "opens-mode" ? (
              <SuperResolutionPopover
                route={superResolutionPlan.route}
                resolution={superResolutionResolution}
                onResolutionChange={setSuperResolutionResolution}
                running={editState === "running"}
                loadPreview={
                  superResolutionPlan.route === "local"
                    ? loadSuperResolutionPreview
                    : undefined
                }
                onConfirm={() => void submitSuperResolution()}
                onCancel={() => {
                  // 关层＝abandon（这一跳只发埋点、不发请求）。
                  setShowSuperResolutionPopover(false);
                }}
              />
            ) : null}
            {/* P-304 对口型对话框：只在这一条**开得了**时画（`opens-dialog`；
                卡不是视频卡／缺上游音频时判据给的是别的 state）。P-318 的提示词
                输入就在这一格里——空串不发键在 `buildLipSyncCardBody`。 */}
            {showLipSyncDialog && lipSyncConnectPlan?.state === "opens-dialog" ? (
              <LipSyncDialog
                running={editState === "running"}
                error={lipSyncError}
                onConfirm={submitLipSync}
                onCancel={() => setShowLipSyncDialog(false)}
              />
            ) : null}
          </div>
        ) : null}
        </MediaDetailSection>
        ) : null}
        </MediaDetailDialog>
      </div>
      {/* 媒体放大查看层：只读——卡上那些生成/编辑动作一个不进；
          Radix Portal 挂在画布外，关闭即卸载，画布回到初始状态。图片与视频同一扇层。 */}
      {imageZoomOpen && showsZoomButton ? (
        <MediaZoomLightbox
          kind={resolvedType === "video" ? "video" : "img"}
          src={
            resolvedType === "video"
              ? videoPlaybackUrl(path, undefined, GATEWAY_BASE_URL, getWorkspaceCacheTag())
              : mediaFileUrl(path, GATEWAY_BASE_URL, getWorkspaceCacheTag())
          }
          poster={
            resolvedType === "video"
              ? thumbnailUrl(path, GATEWAY_BASE_URL, getWorkspaceCacheTag(), VIDEO_POSTER_THUMBNAIL_WIDTH)
              : undefined
          }
          alt={name}
          onClose={handleZoomClose}
        />
      ) : null}
      <Handle type="target" position={Position.Left} />
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
