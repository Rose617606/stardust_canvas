/** 「单卡跑」那一格判断：**这一张卡** ⇒ 发哪条口、发什么体（B1）。
 *
 * ★ **体按键逐一对 DTO 白名单，多一个都不发**（B1 更正，见下）。
 * 同步口那两条 DTO 是**十二格**（backend／model_id／prompt／display_prompt／params／
 * source_node_id／replace_node_id／source_tool／filename／image_paths／text_paths／count；
 * 本仓 `dto_whitelist.py` 的 `DTO_ROUTE_GENERATE_VIDEO` 逐格同源）——**没有 `position`**。
 * 本文件曾把点击卡的位置当建卡落点发出去（自加的键），复核时运行抓到它必 400
 * （`property position should not exist`），已删掉（后端不收）：
 * 真 `create_app` ＋ TestClient 的复核枪已证——带 `position` → 400 `INVALID_REQUEST`；
 * 同一体去掉 `position` → 201。
 *
 * 连带后果：新卡落在建卡构造器缺省位 `{x:100,y:100}`，
 * 不是"点在哪儿就叠在哪儿"——"卡片落点"要另开专项处理，本仓不发明键。
 *
 * ## 单卡跑走后端哪条路
 *
 * 选定＝**同步口**（图片 `/api/generate/image`、视频 `/api/generate/video`）。依据：
 *
 * 1. **卡上那一下打的就是这两条**：图片提交 `/api/generate/image`、视频提交
 *    `/api/generate/video`；重试路把 `replaceNodeId` 填成**卡自己**——
 *    台账第 9.6 条的「空卡点卡上生成目标就是它自己」。
 * 2. **它是本仓唯一"真跑一张卡"的口**：`src/server/routers/generation.py` 的 `_handle_generate` 在同步口里调
 *    `CanvasGroupExecutor.execute_node`（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.execute_node`，
 *    自述"单节点执行入口，/api/generate/image|video 用"）——建卡 → 起跑 → 产物经
 *    素材落地那一跳回画布（新节点 ＋ 血缘边）。**这条内部执行件没有独立 HTTP 路由**：
 *    全仓 `execute_node` 只有这一处调用点（`grep -rn execute_node src/`）。
 * 3. **另外三个候选为什么落选**：
 *    - `submit` 三支：直投引擎，**不碰画布上的卡**（无卡、无血缘边，
 *      载荷也不带 `replace_node_id`）——它们是 MCP 工具面与 B2「卡外生成面」的口；
 *    - `workflow_run.py`（`POST /api/comfyui/workflows/{id}/run`）：工作流管理面的直跑
 *      （overrides／count 面），同样与"哪张卡"无关；
 *    - group 执行面的单卡支：**不存在**——`execute()` 对非组 id 当场 400
 *      （`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.execute_node` 的
 *      `BadRequestError`），"单卡"只住在 `execute_node`，而它的入口就是这里的同步口。
 *
 * ## 音频卡为什么**不发**语音口
 *
 * 本仓音频卡不走语音口：那条路缺省 backend `"minimax_tts"`、`filename: txt2audio-<nodeId>`；
 * 但**两边的卡不是同一个物种**：本仓建卡口要求 `model_id` 是**工作流 id**
 * （`generation_task_card.py` 的 `_require_model_id`），而语音口把 `model_id`
 * 当 **TTS 模型名**读（`generation.py:_build_tts_request`）——照语音口那一发做会
 * **跑错引擎**（拿工作流 id 去问 TTS 上游），而且悄悄换掉了这张卡声明的任务。
 * 所以音频卡判 `blocked`，把缺口写在卡上。补口的落点另记。
 *
 * ## 参考图那一格（B 第三层，跨类型传参的终点）
 *
 * 上游图片卡的 `data.path` 经 `cardReferences` 的两个纯函数
 * （`getIncomingSourceIds`；`resolveReferenceImages`）解析成**工作区相对路径**，
 * 再经 `resolveCardGeneration(node, { imagePaths })` 写进提交体 `image_paths`。
 *
 * - **路径形态**：只收 `data.path`（工作区相对 POSIX）。`mediaUrl()`／`/files/…`／
 *   http URL 会被后端按"非工作区文件"跳过——等于没带（不在本层转换）。
 * - **为空整键缺席**：本仓后端 `_extract_generate_request` 把空表当没带
 *   （`generation.py` 的 `if value:`）——少发一个空键。
 * - **能力闸**：视频工作流必须列在 `IMAGE_REFERENCE_VIDEO_WORKFLOWS` 里才放行
 *   （Why 见那张集合）。
 * - **`source` 能力模型（P-517）**：`CARD_MODEL_REFERENCE_CAPABILITY[modelId] === "source"`
 *   的货单（`qwen_image_edit`）＝原图＝**本卡素材**（单图，`node.data.path` 非空字符串）。
 *   本卡素材优先于入边图——该货单的 `image_paths`/`source` 落点是单值
 *   `load_source.image`，多件必 400，所以此模型下入边图被忽略（不新增 blocked）；
 *   无本卡素材（无 `data.path`）才回退 `references` 的既有行为（防御路径）。
 *
 * ## 参考视频那一格（跨类型传参）
 *
 * 上游**视频卡**的资产路径经 `cardReferences.resolveReferenceVideos` 解析成
 * 工作区相对路径，再由 `resolveCardGeneration(node, { videoPaths })` 写进提交体
 * `video_paths`（空表原本就缺席，与本仓"为空整键缺席"同结果；本仓 DTO 视频口
 * 十五格认它）。
 *
 * - **为空整键缺席**：与 `image_paths` 同一口径（后端 `_extract_generate_request`
 *   把空表当没带，`generation.py` 的 `if value:`）。
 * - **能力闸**：只有货单声明了 `params.video_paths` 落点的视频工作流才放行，
 *   判据见 `VIDEO_REFERENCE_VIDEO_WORKFLOWS`。
 *
 * ## 参考音频那一格（跨类型传参）
 *
 * 上游**音频卡**的资产路径经 `cardReferences.resolveReferenceAudios` 解析成
 * 工作区相对路径，再由 `resolveCardGeneration(node, { audioPaths })` 写进提交体
 * `audio_paths`（本仓视频口十五格认它）。**音频参考只能走同步口
 * `/api/generate/video`**——异步 `/api/generate/video/submit` 对任何 `audio_paths`
 * 一律 400 `INVALID_AUDIO_PATH`（`generation.py` 的 `_video_submit_refusal`，既有行为）。
 *
 * - **为空整键缺席**：与另两个桶同一口径。
 * - **能力闸**：只有货单声明了 `params.audio_paths` 落点的视频工作流才放行，
 *   判据见 `AUDIO_REFERENCE_VIDEO_WORKFLOWS`。
 * - 图片卡不带这一格（图片 DTO 十二格不收它——`tests/server/test_generate_routes.py`
 *   有现真值）。
 *
 * ## 参考文本那一格（跨类型传参）
 *
 * 上游**文本卡**的 `data.path` 经 `cardReferences.resolveReferenceTexts` 解析成
 * 工作区相对路径，再由 `resolveCardGeneration(node, { textPaths })` 写进提交体
 * `text_paths`。
 *
 * 后端两跳：`generation.py` 的 `text_paths → referenceTextIds`（写进新建任务卡），
 * 执行器 `compose_media_prompt` 读文件内容，用
 * `compose_prompt_with_reference_text` 拼进 prompt。**执行器不把 `text_paths`
 * 交给引擎**——引擎的 `_reference_params` 只放行图/视频/音频三个桶。
 *
 * - **图片与视频两条同步口都收**：图片 DTO 十二格、视频 DTO 十五格都含 `text_paths`
 *   （`dto_whitelist.py` 的同源表）。
 * - **为空整键缺席**：与另三个桶同一口径。
 *
 * ## FlashVSR 宽高预算闸（P-93）
 *
 * `flashvsr_upscale` 的 `width/height` 单格上限已是 128..2048 step 64
 * （`cardParams.ts` 的 `FLASHVSR_UPSCALE_NUMBER_BOUNDS`），但单格合法不等于组合安全：
 * 1024×1024 = 1,048,576 px 是成功枪（576×1024，32GB 已验证）的 1.78 倍。所以
 * **提交前**再算一次宽×高，超过 `FLASHVSR_UPSCALE_INPUT_PIXEL_BUDGET`
 * （= 1152×2048 ÷ scale² = 589,824）⇒ `blocked`。
 *
 * - 有效值：`data.params.width ?? "576"`、`data.params.height ?? "1024"`
 *   （缺省即工作流现值；只缺一格时另一格按缺省补）。
 * - 存量数据里不是 128..2048 或不是 64 倍数的值同样 `blocked` 并**点名那个键**——
 *   不能只靠 UI（绕过控件的旧卡、手改的 JSON 都会到这里）。
 * - 历史键（`flashvsr_ksampler.width/height`）：canonical 优先；只有历史键时按
 *   历史键判，并在提交前归一成 manifest 名、删掉历史键（与 `mergeCardParam` 的
 *   清理同口径）。Why：`inject` 按 dict 序写同一落点、后写者静默赢；两个键同时
 *   提交时，"闸看到的值"与"实际落进工作流的值"可能不是同一个。
 * - **不静默钳制**：把 1024 悄悄换成 576 等于替用户改了生成尺寸。按
 *   UX 标准（有上限、不 OOM、大值给提示），给 `blocked` ＋卡上内联原因，让人自己调。
 * - 面积只能是 64×64=4,096 的整数倍 ⇒ 预算上方的第一格可表示面积是 593,920
 *   （320×1856），而 589,825 这样的值在步进网格上不存在。
 * - 只对 `flashvsr_upscale` 生效；其他工作流零改动。
 *
 * ## 为什么把判断提成一个导出函数
 *
 * 卡片要拿它决定**画不画按钮／禁不禁用**，发请求要拿它决定**发什么体**。两处各写一份，
 * 就会出现"点得动、发出去 400"这种两边各自看起来都对的组合（同
 * `generationTaskNodeTypeForMediaType` 的 Why）。
 */

import {
  FLASHVSR_UPSCALE_HEIGHT_DEFAULT,
  FLASHVSR_UPSCALE_HEIGHT_LEGACY_PARAM_KEYS,
  FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY,
  FLASHVSR_UPSCALE_INPUT_PIXEL_BUDGET,
  FLASHVSR_UPSCALE_NUMBER_BOUNDS,
  FLASHVSR_UPSCALE_WIDTH_DEFAULT,
  FLASHVSR_UPSCALE_WIDTH_LEGACY_PARAM_KEYS,
  FLASHVSR_UPSCALE_WIDTH_PARAM_KEY,
  canonicalNumberParamValue,
} from "../canvas/cardParams";
import { CARD_MODEL_REFERENCE_CAPABILITY } from "../canvas/standaloneWorkflows";
import {
  GENERATE_IMAGE_API_PATH,
  GENERATE_VIDEO_API_PATH,
} from "./generationApi";
import { composePromptWithReferenceText } from "./promptComposition";

/** 卡上 `backend` 的缺省值（`engines/comfyui_engine.py` 的 `ENGINE_BACKEND`）＝本仓唯一执行者的名字。
 *  同步口那侧会把客户端送的任何非空值归一成它
 *（`src/server/routers/generation.py` 的 `_handle_generate`），这里只是不空着送。 */
export const DEFAULT_CARD_BACKEND = "comfyui";

/** 能单卡跑的三种卡面（`MediaNode` 渲染的媒体节点里，image/video 有直跑口；audio 有缺口）。 */
export type CardGenerateMedia = "image" | "video" | "audio";

/** 卡片给这一层的入参：节点 id／类型／data 三格（**不多要**——位置那一格不发，
 * 见模块头：同步口 DTO 没有它）。 */
export interface CardGenerateNode {
  id: string;
  type?: string | null;
  data?: Record<string, unknown> | null;
}

export type CardGeneration =
  | { state: "not-a-task-card" }
  | { state: "blocked"; media: CardGenerateMedia; reason: string }
  | {
      state: "ready";
      media: CardGenerateMedia;
      path: string;
      body: Record<string, unknown>;
    };

const MEDIA_BY_NODE_TYPE: Record<string, CardGenerateMedia> = {
  image: "image",
  video: "video",
  audio: "audio",
};

/** 文件名前缀：`img2image-${nodeId}`、`img2video-${nodeId}`。 */
const FILENAME_PREFIX_BY_MEDIA: Record<"image" | "video", string> = {
  image: "img2image",
  video: "img2video",
};

const PROMPT_REQUIRED_REASON =
  "先在卡上写提示词，再点生成（这条口要求 prompt 非空）。";

/** 要求提示词的视频工作流（判据：
 * **不是"所有视频都要"，而是"声明了要的才拦"**）。
 * 依据（逐条回源核对）：
 * - `h3_t2v`：空串会静默落回 `comfyui-workflows/h3_t2v.json` 的 `140:131` 英文动作片占位词；
 * - `h3_lipsync`：货单 `comfyui-workflows/h3_lipsync.manifest.json` 的 `media_type`
 *   同为 `"video"` ⇒ `WorkflowLibrary.list_workflows` 会列出它、AddNodeMenu 会把它
 *   当可开的视频卡；它的 `params.prompt` 落点也是 `140:131`（`h3_lipsync.json`），
 *   默认值同是那段英文动作片占位词 ⇒ 与 `h3_t2v` 同一处境，空串放行同样会静默落回。
 * ★ 将来加视频工作流：要么在这里列出，要么改成由货单声明（数据驱动）——
 * 两条路都行，但**不许默认放行**：空串放行只有在"模型自己处理空提示词"时才成立。 */
const PROMPT_REQUIRED_VIDEO_WORKFLOWS: ReadonlySet<string> = new Set([
  "h3_t2v",
  "h3_lipsync",
  // ★ h3_r2v 的 prompt 落点也是 `140:131`（货单同值，
  // `comfyui-workflows/h3_r2v.manifest.json` 的 `params.prompt`）——空串会静默落回
  // 工作流里那段英文占位词，与 h3_t2v 同一处境，所以同样拦。
  "h3_r2v",
]);

/** 货单里**有 `image_paths` 落点**的视频工作流（B 第三层）。
 *
 * 依据（逐条回源核对 `comfyui-workflows/*.manifest.json`）：
 * - `h3_t2v.manifest.json` 的 `params.image_paths.spots` 两格
 *   （`load_first_frame`／`load_last_frame`）⇒ 参考图能落进工作流；
 * - `h3_lipsync` 与 `flashvsr_upscale` 的货单**没有** `image_paths` 键 ⇒
 *   引擎收到非空表会判 `workflow-unusable`，而且失败发生在同步口 201 之后的
 *   **后台**，前端看不到。
 *
 * 所以视频卡带上游图时，只有列在**这张集合**里的工作流才放行；不在集合里 ⇒
 * 本地 `blocked`。既有做法＝上面那张 `PROMPT_REQUIRED_VIDEO_WORKFLOWS` 的
 * "声明了才拦"——将来加视频工作流时，把它列到这里，或改成由货单声明（数据驱动）。 */
const IMAGE_REFERENCE_VIDEO_WORKFLOWS: ReadonlySet<string> = new Set(["h3_t2v", "h3_r2v"]);

/** 货单里**有 `video_paths` 落点**的视频工作流（跨类型传参）。
 *
 * 依据（逐条回源核对 `comfyui-workflows/*.manifest.json` 的 `params`）：
 * - `flashvsr_upscale` → `video_paths: {node: "load_video", input: "file"}`
 * - `h3_lipsync` → `video_paths: {node: "load_video", input: "file"}`
 * - `h3_t2v` **没有** `video_paths` 键（它的参考素材落点只有 `image_paths`）；
 *   引擎收到非空视频桶会让整条工作流 `workflow-unusable`，而失败发生在同步口
 *   201 之后的**后台**，前端看不到。
 *
 * 所以视频卡带上游视频时，只有列在**这张集合**里的工作流才放行；不在集合里 ⇒
 * 本地 `blocked`。既有做法＝`IMAGE_REFERENCE_VIDEO_WORKFLOWS` 的"声明了才放"——
 * 将来加视频工作流时，把它列到这里，或改成由货单声明（数据驱动）。 */
const VIDEO_REFERENCE_VIDEO_WORKFLOWS: ReadonlySet<string> = new Set([
  "flashvsr_upscale",
  "h3_lipsync",
]);

/** 货单里**有 `audio_paths` 落点**的视频工作流（跨类型传参）。
 *
 * 依据（逐条回源核对 `comfyui-workflows/*.manifest.json` 的 `params`）：
 * - `h3_lipsync` → `audio_paths: {node: "load_audio", input: "audio"}`——**只有这一条**；
 * - `h3_t2v` / `flashvsr_upscale` **没有** `audio_paths` 键 ⇒ 引擎收到非空音频桶会让
 *   整条工作流 `workflow-unusable`，而失败发生在同步口 201 之后的**后台**，前端看不到。
 *
 * 所以视频卡带上游音频时，只有列在**这张集合**里的工作流才放行；不在集合里 ⇒
 * 本地 `blocked`。既有做法＝`VIDEO_REFERENCE_VIDEO_WORKFLOWS` 的"声明了才放"——
 * 将来加视频工作流时，把它列到这里，或改成由货单声明（数据驱动）。 */
const AUDIO_REFERENCE_VIDEO_WORKFLOWS: ReadonlySet<string> = new Set(["h3_lipsync"]);

/** 视频工作流没有参考视频落点时，卡上那句原因（点名工作流——排障从这里开始）。 */
function unsupportedVideoReferenceReason(modelId: string): string {
  return (
    `工作流 ${modelId} 没有参考视频的落点：带上游视频会让整条工作流不可用。` +
    "先断开上游视频，或改用支持参考视频的工作流（flashvsr_upscale / h3_lipsync）。"
  );
}

/** 视频工作流没有参考音频落点时，卡上那句原因（点名工作流——排障从这里开始）。 */
function unsupportedAudioReferenceReason(modelId: string): string {
  return (
    `工作流 ${modelId} 没有参考音频的落点：带上游音频会让整条工作流不可用。` +
    "先断开上游音频，或改用支持参考音频的工作流（h3_lipsync）。"
  );
}

/** 视频工作流没有参考图落点时，卡上那句原因（点名工作流——排障从这里开始）。 */
function unsupportedImageReferenceReason(modelId: string): string {
  return (
    `工作流 ${modelId} 没有参考图的落点：带上游图片会让整条工作流不可用。` +
    "先断开上游图片，或改用支持参考图的工作流（h3_t2v）。"
  );
}

const AUDIO_NO_PORT_REASON =
  "这张卡还不能单卡跑：音频没有直跑口（只有图片／视频两条同步口会真的执行一张卡）——先用「跑这一组」。";

/** `backend` / `model_id` 的判据：**trim 后非空**——与建卡构造器的
 * `is_non_empty_text`（`generation_task_card.py`）同一判据：全空白不算有值
 * （那是拿一个看不见的值去换一次生成）。本仓的 `backend` / `model_id` 写侧
 * 就是这么判的（空白被拒）⇒ 读到全空白按"没给"办。 */
function readNonBlankString(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

/** `data.path` 的判据：**长度 > 0**（与 `cardReferences.nonEmptyString` 同口径，不 trim）
 * ——`source` 能力模型的原图（本卡素材）走这一格（P-517）。 */
function readNonEmptyPath(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function isNonEmptyRecord(value: unknown): value is Record<string, unknown> {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    Object.keys(value as Record<string, unknown>).length > 0
  );
}

/** `params` 归一的两种结局：整表可提交（值已全是字符串），或点名一个坏键。 */
type NormalizedCardParams =
  | { ok: true; params: Record<string, string> | null }
  | { ok: false; reason: string };

/** 非标量参数为什么要在**提交前**拦（C2 选甲）。
 *
 * 同步口 DTO 的 `params` 契约是 `Record<string,string>`（模块头那十二格），而执行器
 * `src/canvas/group_execution.py` 的 `read_string_record` 逐值判 `isinstance(item, str)`，
 * 数字/布尔会被**静默丢掉**——工作流回默认值，用户以为改了、其实没改。
 * 这条口径由测试钉在
 * `tests/canvas/test_group_executor.py` 的 `test_read_string_record_非对象恒回空表`；
 * **不改后端**（乙会把整条线契约改宽，且下游 `dict[str, str]` 标注与
 * `workflow_library.inject` 的"外部输入先校验"都按窄口写）。
 * `web/src/canvas/cardDuration.ts` 已按同一条路先走：值写字符串，ComfyUI 收载荷时
 * 按输入类型强转。
 *
 * 非标量（对象/数组/null）不猜一个字符串，直接 `blocked` 点名那个键——静默是这条
 * bug 的原形，换一种静默只是把事故藏回卡里。非有限数字同理：`JSON.stringify(NaN)`
 * 会写成 `null`，到了后端照样被丢。
 *
 * ★ 已知缺口（待另修）：本归一只覆盖**单卡**生成这条链
 * （`resolveCardGeneration` → `/api/generate/*`）。「跑这一组」仍走后端
 * `group_execution.py` 的 `read_string_record`，数字/布尔会在那条链上被静默丢；
 * 本文件不动后端契约（见上），缺口留档待另开包。
 */
function unsubmittableParamReason(key: string): string {
  return (
    `参数 params 里的 ${key} 不是可提交的标量（只收字符串/有限数字）` +
    "——执行器只保留字符串值，其他的会被静默丢掉。请改成字符串再提交。"
  );
}

/** 布尔参数为什么也拦（C2 必修）：与对象/数组同档，**不归一成字符串**。
 *
 * 下游 ComfyUI 的 BOOLEAN 输入强转是 `bool(val)`（`ComfyUI/execution.py` 的
 * `if input_type == "BOOLEAN": val = bool(val)`）——**任何非空字符串都是 True**。
 * 把 false 归一成 "false" 送到 BOOLEAN 输入会变成 True：正是 C2 要消灭的静默反向
 * （用户勾了关、实际开了）。仓内确有 BOOLEAN 落点：`comfyui-workflows/
 * flashvsr_upscale.json` 的 `offload` / `tiny_long`（货单声明了落点，且其
 * `media_type: "video"` 会出现在生成菜单）。字符串 "false" 同样救不了，所以前端
 * 无法安全代填布尔——只留工作流默认值这一条路。
 */
function unsubmittableBooleanParamReason(key: string): string {
  return (
    `参数 params 里的 ${key} 是布尔值，不能安全提交：ComfyUI 的 BOOLEAN 输入用 ` +
    'bool(val) 强转，字符串 "false" 也会变成 True。请改用工作流默认值（不传这个键）。'
  );
}

/** 卡上的 `params` → 提交体里的 `params`：字符串按原值、有限数字归一成字符串；
 * 布尔与非标量当场 `blocked`（Why 见上面两段）。
 *
 * 空表/非对象维持原判据：**不带** `params` 这一格（多一个空键只会让载荷看着像给过一份）。
 */
function normalizeCardParams(value: unknown): NormalizedCardParams {
  if (!isNonEmptyRecord(value)) return { ok: true, params: null };
  const params: Record<string, string> = {};
  for (const [key, item] of Object.entries(value)) {
    if (typeof item === "string") {
      params[key] = item;
      continue;
    }
    if (typeof item === "number") {
      // `String()` 与 JS 的数字转字符串同一口径（"7.5" / "0"）；非有限数没有可提交的形状。
      if (!Number.isFinite(item)) return { ok: false, reason: unsubmittableParamReason(key) };
      params[key] = String(item);
      continue;
    }
    // ★ 布尔不归一（C2 必修）：下游 BOOLEAN 用 `bool(val)` 强转，字符串 "false" 是 True。
    if (typeof item === "boolean") {
      return { ok: false, reason: unsubmittableBooleanParamReason(key) };
    }
    return { ok: false, reason: unsubmittableParamReason(key) };
  }
  return { ok: true, params };
}

/** 本闸只认这一个工作流 id（卡上 `model_id` 就是工作流 id，见 `generationTaskApi.ts`）。 */
const FLASHVSR_UPSCALE_WORKFLOW_ID = "flashvsr_upscale";

/** 像素数按千位分组（理由文案里读得出 589,824 / 1,048,576）。 */
function formatPixelCount(value: number): string {
  return value.toLocaleString("en-US");
}

/** 单格非法（越界 / 非步进 / 非整数串）时卡上那句原因：**点名键**。 */
function flashvsrUpscaleInvalidValueReason(key: string, value: string): string {
  const bounds = FLASHVSR_UPSCALE_NUMBER_BOUNDS;
  return (
    `参数 ${key} 的值「${value}」不合法：FlashVSR 宽高只收 ` +
    `${bounds.min}..${bounds.max}、且是 ${bounds.step} 的倍数的整数。` +
    "请改成合法值或删掉这一格。"
  );
}

/** 宽×高越过安全预算时卡上那句原因（成功枪的 576×1024 是参照线）。 */
function flashvsrUpscaleBudgetReason(width: number, height: number): string {
  return (
    `宽×高超过 FlashVSR 安全预算 ${formatPixelCount(FLASHVSR_UPSCALE_INPUT_PIXEL_BUDGET)}` +
    `（${FLASHVSR_UPSCALE_WIDTH_DEFAULT}×${FLASHVSR_UPSCALE_HEIGHT_DEFAULT}），` +
    "继续会 OOM；请调小宽或高" +
    `（当前 ${width}×${height} = ${formatPixelCount(width * height)}）。`
  );
}

/** 一格 FlashVSR 尺寸的「实际会提交的值」：canonical 优先 → 旧键 → 缺省。 */
interface EffectiveFlashvsrDimension {
  readonly value: string;
  /** 实际读到的键（走缺省时是 canonical 名——它不会被提交）。 */
  readonly key: string;
  /** 是否真的存过值（决定归一后要不要写 canonical 键）。 */
  readonly stored: boolean;
}

function readEffectiveFlashvsrDimension(
  params: Record<string, string>,
  canonicalKey: string,
  legacyKeys: readonly string[],
  defaultValue: string,
): EffectiveFlashvsrDimension {
  const canonical = params[canonicalKey];
  if (canonical !== undefined) {
    return { value: canonical, key: canonicalKey, stored: true };
  }
  for (const legacyKey of legacyKeys) {
    const legacy = params[legacyKey];
    if (legacy !== undefined) {
      return { value: legacy, key: legacyKey, stored: true };
    }
  }
  return { value: defaultValue, key: canonicalKey, stored: false };
}

type FlashvsrUpscaleParams =
  | { ok: true; params: Record<string, string> | null }
  | { ok: false; reason: string };

/** `flashvsr_upscale` 的提交前参数闸 ＋ legacy 归一。
 *
 * 判的是**实际会提交的有效值**：canonical 优先，缺 canonical 时读旧键
 * （`flashvsr_ksampler.width/height`），两格都过单格边界与面积预算。
 * 通过后把旧键归一成 manifest 名并删掉旧键——与 `mergeCardParam` 的清理同口径。
 *
 * Why 必须归一：`workflow_library.inject` 按 dict 序写同一落点、后写者静默赢；
 * 两个键一起提交时，"闸看到的值"与"实际落进工作流的值"可能不是同一个。
 * Why 不钳制值：改宽或改高都是改用户意图，悄悄替换等于把一次生成换成他没要的
 * 尺寸（见模块头「FlashVSR 宽高预算闸」）。
 */
function resolveFlashvsrUpscaleParams(
  params: Record<string, string> | null,
): FlashvsrUpscaleParams {
  if (params === null) return { ok: true, params: null };

  const width = readEffectiveFlashvsrDimension(
    params,
    FLASHVSR_UPSCALE_WIDTH_PARAM_KEY,
    FLASHVSR_UPSCALE_WIDTH_LEGACY_PARAM_KEYS,
    FLASHVSR_UPSCALE_WIDTH_DEFAULT,
  );
  const height = readEffectiveFlashvsrDimension(
    params,
    FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY,
    FLASHVSR_UPSCALE_HEIGHT_LEGACY_PARAM_KEYS,
    FLASHVSR_UPSCALE_HEIGHT_DEFAULT,
  );

  const widthValue = canonicalNumberParamValue(width.value, FLASHVSR_UPSCALE_NUMBER_BOUNDS);
  if (widthValue === null) {
    return { ok: false, reason: flashvsrUpscaleInvalidValueReason(width.key, width.value) };
  }
  const heightValue = canonicalNumberParamValue(height.value, FLASHVSR_UPSCALE_NUMBER_BOUNDS);
  if (heightValue === null) {
    return { ok: false, reason: flashvsrUpscaleInvalidValueReason(height.key, height.value) };
  }

  if (Number(widthValue) * Number(heightValue) > FLASHVSR_UPSCALE_INPUT_PIXEL_BUDGET) {
    return {
      ok: false,
      reason: flashvsrUpscaleBudgetReason(Number(widthValue), Number(heightValue)),
    };
  }

  // canonical 名是权威拼写：旧键一律删掉；只有旧键时把值搬到 canonical 名下。
  const next = { ...params };
  for (const legacyKey of [
    ...FLASHVSR_UPSCALE_WIDTH_LEGACY_PARAM_KEYS,
    ...FLASHVSR_UPSCALE_HEIGHT_LEGACY_PARAM_KEYS,
  ]) {
    delete next[legacyKey];
  }
  if (width.stored) next[FLASHVSR_UPSCALE_WIDTH_PARAM_KEY] = widthValue;
  if (height.stored) next[FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY] = heightValue;
  return { ok: true, params: next };
}

/** 参考图那一格（B 第三层）：跨类型传参的**终点**。
 *
 * 来源＝`cardReferences.resolveReferenceImages`（上游图片卡的 `data.path` ＋
 * `data.referenceImageIds`）；本函数只负责把它写进提交体。
 * 空串是 resolver 位置对齐分支留下的占位（`cardReferences.ts` 差异 3），一律滤掉。 */
export interface CardGenerationReferences {
  imagePaths?: readonly string[];
  /** 参考视频（`cardReferences.resolveReferenceVideos` 的输出）。空串占位同图片那一格滤掉。 */
  videoPaths?: readonly string[];
  /** 参考音频（`cardReferences.resolveReferenceAudios` 的输出）。空串占位同图片那一格滤掉。 */
  audioPaths?: readonly string[];
  /** 参考文本（`cardReferences.resolveReferenceTexts` 的输出）。
   *
   * 写进提交体 `text_paths`，后端 `_resolve_generate_reference_ids` 把它落到卡上的
   * `referenceTextIds`；执行器再读文件内容、用 `compose_prompt_with_reference_text`
   * 拼进 prompt。**执行器不会再把
   * `text_paths` 传给引擎**——引擎只放行图/视频/音频三个参考桶。
   *
   * ★ 单卡生成（`MediaNode`）走的是前端拼 prompt 那条：点击时读上游文本节点的
   * 正文，拼进提交体 `prompt`，**不传 `text_paths`**（同一次请求只拼一次）。
   * `textPaths` 留给组执行/其他调用方走服务端拼。 */
  textPaths?: readonly string[];
  /** 上游文本节点的正文（点击那一刻读出来的合并串）。
   *
   * 单卡生成走这一格：`resolveCardGeneration` 用
   * `composePromptWithReferenceText` 把它拼进 `prompt`，提交体**不带
   * `text_paths`**（同一次请求只拼一次）。为空串等同没有文本参考。 */
  referenceTextContent?: string;
  /** 卡上 prompt 为空、但上游有文本节点 ⇒ **可提交**（判据：
   * 「无上游文本且无文本参考才禁用」）。
   *
   * 只为**渲染期**判按钮用；真正提交时 `MediaNode` 会传 `referenceTextContent`，
   * 拼完仍为空才在点击那一刻拦下。 */
  hasTextReference?: boolean;
}

/** 这张卡现在是什么处境（**本仓唯一的判据**，卡片与发请求两处共用）。 */
export function resolveCardGeneration(
  node: CardGenerateNode,
  references?: CardGenerationReferences,
): CardGeneration {
  const media =
    typeof node.type === "string" ? MEDIA_BY_NODE_TYPE[node.type] : undefined;
  const data = node.data ?? {};
  const modelId = readNonBlankString(data.model_id);
  // 参考图路径：空串只是 resolver 的位置占位 ⇒ 不进体（后端把空表当没带）。
  const imagePaths = (references?.imagePaths ?? []).filter((path) => path !== "");
  // 参考视频路径：同一套标准（`resolveReferenceVideos` 不产空串占位，这里仍是防御）。
  const videoPaths = (references?.videoPaths ?? []).filter((path) => path !== "");
  // 参考音频路径：同一套标准（`resolveReferenceAudios` 同样不产空串占位）。
  const audioPaths = (references?.audioPaths ?? []).filter((path) => path !== "");
  // 参考文本路径：同一套标准（`resolveReferenceTexts` 同样不产空串占位）。
  const textPaths = (references?.textPaths ?? []).filter((path) => path !== "");
  // 任务卡＝有 `model_id` 的媒体卡（产品卡只有 path/assetId，没有这一格）。
  if (media === undefined || modelId === null) return { state: "not-a-task-card" };
  if (media === "audio") return { state: "blocked", media, reason: AUDIO_NO_PORT_REASON };

  // ★ P-517：`source` 能力模型的原图＝**本卡素材**（`node.data.path`，单图）。
  //   本卡素材优先于入边图——该货单 `image_paths`/`source` 落点是单值 `load_source.image`，
  //   多件必 400；此模型下入边图被忽略（不新增 blocked，只写注释）。
  //   无本卡素材才回退 references 的既有行为（防御路径）。
  const ownSourcePath = readNonEmptyPath(data.path);
  const effectiveImagePaths =
    CARD_MODEL_REFERENCE_CAPABILITY[modelId] === "source" && ownSourcePath !== null
      ? [ownSourcePath]
      : imagePaths;

  const cardPrompt = typeof data.prompt === "string" ? data.prompt : "";
  // 上游文本正文与卡上 prompt 合成**提交体 prompt**。
  // 参考为空 ⇒ 直接回卡上 prompt（连 trim 都不做）。
  const prompt = composePromptWithReferenceText(
    references?.referenceTextContent ?? "",
    cardPrompt,
  );
  // 判空口径：**trim 后为空**（`countedText.trim().length > 0`），不是精确空串；
  // 全空白在卡上等于"没写"。
  const promptIsBlank = prompt.trim() === "";
  // 图片：禁用条件是「trim 后为空 **且** 无上游文本 **且** 无文本参考」。
  // 单卡生成的上游正文在 `MediaNode` 点击时读出来
  // 拼进 prompt；渲染期只凭 `hasTextReference` 放行按钮，不在这里读文件。
  const hasTextReference =
    references?.hasTextReference === true ||
    (references?.referenceTextContent ?? "").trim() !== "";
  // ★ 注意 DTO 层 `@IsNotEmpty` 判的仍是精确空串（别拿 trim 的去改 DTO 口径）——
  //   本文件是**卡面/按钮**那一层，两层不要混；提交前 MediaNode 会保证 prompt 非空。
  if (media === "image" && promptIsBlank && !hasTextReference) {
    return { state: "blocked", media, reason: PROMPT_REQUIRED_REASON };
  }
  // ★ 视频：**按模型分叉，不是一刀切**：H3、注册表里
  //   `promptRequired: true` 的模型（Seedance/Veo/Beta 等）以及「续写」模式才禁用；
  //   **其余视频模型空提示词合法**，按钮可点、请求体照发空串。
  //   本仓两条视频工作流（`h3_t2v` / `h3_lipsync`）的提示词落点都是 `140:131`，
  //   空串会静默落回英文占位词 ⇒ 两条都拦。将来多模型时按同一判据扩这张表
  //   （或改成模型注册表驱动）。
  if (
    media === "video" &&
    PROMPT_REQUIRED_VIDEO_WORKFLOWS.has(modelId) &&
    promptIsBlank &&
    !hasTextReference
  ) {
    return { state: "blocked", media, reason: PROMPT_REQUIRED_REASON };
  }

  // ★ params 必须在**发出去之前**过归一（C2）：数字在卡上合法，
  //   但执行器只收字符串值——按原值透传等于静默丢；布尔与非法标量当场 blocked。
  const normalizedParams = normalizeCardParams(data.params);
  if (!normalizedParams.ok) {
    return { state: "blocked", media, reason: normalizedParams.reason };
  }

  // ★ FlashVSR 宽高预算闸（P-93）：单格边界＋跨字段面积。
  //   旧数据里的越界/非步进值也在这里拦（不只靠 UI）；只对 flashvsr_upscale 生效。
  //   legacy 旧键按“实际会提交的值”判，通过后归一成 manifest 名再进体。
  let submittedParams = normalizedParams.params;
  if (media === "video" && modelId === FLASHVSR_UPSCALE_WORKFLOW_ID) {
    const flashvsr = resolveFlashvsrUpscaleParams(submittedParams);
    if (!flashvsr.ok) {
      return { state: "blocked", media, reason: flashvsr.reason };
    }
    submittedParams = flashvsr.params;
  }

  // ★ 能力闸（B 第三层）：货单没有 `image_paths` 落点的视频工作流，
  //   带上游图必 `workflow-unusable`——而且失败在同步口 201 之后的后台，前端看不见。
  //   所以在这里拦（判据见 `IMAGE_REFERENCE_VIDEO_WORKFLOWS` 的 Why）。
  if (
    media === "video" &&
    effectiveImagePaths.length > 0 &&
    !IMAGE_REFERENCE_VIDEO_WORKFLOWS.has(modelId)
  ) {
    return { state: "blocked", media, reason: unsupportedImageReferenceReason(modelId) };
  }

  // ★ 参考视频能力闸：判据与上面那道同源——货单没有
  //   `video_paths` 落点的视频工作流，带上游视频必 `workflow-unusable`，且失败在
  //   同步口 201 之后的后台（前端看不见）。见 `VIDEO_REFERENCE_VIDEO_WORKFLOWS` 的 Why。
  if (media === "video" && videoPaths.length > 0 && !VIDEO_REFERENCE_VIDEO_WORKFLOWS.has(modelId)) {
    return { state: "blocked", media, reason: unsupportedVideoReferenceReason(modelId) };
  }

  // ★ 参考音频能力闸：判据与上面两道同源——货单没有
  //   `audio_paths` 落点的视频工作流，带上游音频必 `workflow-unusable`，且失败在
  //   同步口 201 之后的后台（前端看不见）。见 `AUDIO_REFERENCE_VIDEO_WORKFLOWS` 的 Why。
  if (media === "video" && audioPaths.length > 0 && !AUDIO_REFERENCE_VIDEO_WORKFLOWS.has(modelId)) {
    return { state: "blocked", media, reason: unsupportedAudioReferenceReason(modelId) };
  }

  const body: Record<string, unknown> = {
    backend: readNonBlankString(data.backend) ?? DEFAULT_CARD_BACKEND,
    model_id: modelId,
    filename: `${FILENAME_PREFIX_BY_MEDIA[media]}-${node.id}`,
    // 卡上那两格：目标就是它自己。本仓后端收下不消费
    //（E 族已记录）——照发，等它接上；另记。
    source_node_id: node.id,
    replace_node_id: node.id,
  };
  // ★ 现在空串已在上面的 `blocked` 里挡住（见那段差异记录）；
  //   这里保留"空串省略"作防御——绕过 `resolveCardGeneration` 直接调本函数的旧调用方，
  //   不会被这里悄悄补一个空 prompt 发出去。
  if (media === "video") {
    if (prompt !== "") body.prompt = prompt;
  } else {
    body.prompt = prompt;
  }
  if (submittedParams !== null) body.params = submittedParams;
  // 参考图只在"过滤后有真路径"时带（空表不带——后端把它当没带）。
  // `source` 能力模型走「生效后的图片表」（本卡素材优先，见上面 `effectiveImagePaths`）。
  if (effectiveImagePaths.length > 0) body.image_paths = [...effectiveImagePaths];
  // 参考视频同一口径：只属视频口（图片卡即使拿到 videoPaths 也不写这一格）。
  if (media === "video" && videoPaths.length > 0) body.video_paths = [...videoPaths];
  // 参考音频同一口径：只属视频口，且**只能走同步口**（异步 `/submit` 对 audio_paths
  // 一律 400 `INVALID_AUDIO_PATH`，见模块头「参考音频那一格」）。
  if (media === "video" && audioPaths.length > 0) body.audio_paths = [...audioPaths];
  // 参考文本：图片/视频两条同步口 DTO 都认 `text_paths`（图片十二格／视频十五格）；
  // 执行器在**建卡之后**读文件拼 prompt，所以这里直接带路径，不预先读内容。
  if (textPaths.length > 0) body.text_paths = [...textPaths];
  // ★ 到这里为止的键**逐一对过 DTO 白名单**（模块头）：一个自加的键都不带——
  // 多一个键不是"被忽略"，是 400 `property x should not exist`（运行见模块头）。

  return {
    state: "ready",
    media,
    path: media === "video" ? GENERATE_VIDEO_API_PATH : GENERATE_IMAGE_API_PATH,
    body,
  };
}
