/** D 族媒体编辑：卡片上各颗编辑钮的判据、请求体组装与上屏文案。
 *
 * 本模块覆盖图片/视频卡上的编辑 op：图层拆分、重绘、扩图、移动对象、文字编辑、
 * 超分、音频分离、字幕生成。每个 op 分两层：
 * 1. `resolveCard*Edit` 判断这张卡现在能不能开、开哪种交互（瞬发/模式层/对话框）；
 * 2. `build*CardBody` 在确认时组装请求体，并在本地拦截空路径、非法框、坏档位。
 *
 * 交互形态：
 * - 重绘/扩图/文字编辑开画布上的模式层（框选或整图 + 参数）；
 * - 移动对象/图层拆分开对话框收文字指令；
 * - 超分开分辨率浮层，并在云轨/本地轨之间选路；
 * - 抽音、字幕生成直接发请求。
 *
 * 判据原则：路径必须是工作区相对路径；不满足时回 `blocked` 并在卡上写明原因，
 * 不把注定失败的请求发出去。
 */

import {
  ASR_MEDIAKIT_API_PATH,
  ASR_WHISPER_API_PATH,
  IMAGE_EDIT_RESOLUTIONS,
  DEFAULT_MOVE_OBJECT_RESOLUTION,
  EXTRACT_AUDIO_API_PATH,
  VIDEO_UPSCALE_API_PATH,
  LAYER_DECOMPOSE_API_PATH,
  MOVE_OBJECT_API_PATH,
  MOVE_OBJECT_PROMPT_MAX_LENGTH,
  OUTPAINT_API_PATH,
  REDRAW_API_PATH,
  SUPER_RESOLUTION_API_PATH,
  TEXT_EDIT_API_PATH,
  type ImageEditResolution,
  type VideoUpscaleResolution,
  type VideoUpscaleBody,
  type LayerDecomposeBody,
  type MoveObjectImageBody,
  type NormalizedBBox,
  type OutpaintImageBody,
  type RedrawImageBody,
  type SuperResolutionBody,
  type TextEditImageBody,
} from "./mediaEditApi";
import { isWorkspaceRelativeMediaPath } from "./workspaceMediaPath";
export { isWorkspaceRelativeMediaPath };
// E96-Ⅶ-16：长边尺寸的标题/解释与生成卡参数**同一句**（`cardParams.ts` 是那张表的家）——
// 两处调的是同一个工作流输入 `82.largest_size`，两份文案就是两个概念。
import {
  QWEN_IMAGE_LAYERED_LARGEST_SIZE_HINT,
  QWEN_IMAGE_LAYERED_LARGEST_SIZE_LABEL,
} from "../canvas/cardParams";
import type { SourceScale } from "./imageCanvasPort";
import {
  type OutpaintOffsets,
  MAX_OUTPAINT_OUTPUT_SHORT_SIDE,
  OUTPAINT_ALIGNMENT,
} from "./outpaintComposite";
import { MAX_OUTPAINT_OUTPUT_LONGEST } from "./outpaintGeometry";
// 扩图分辨率默认值的**唯一来源**（同为 DTO 必填键的补值处；别在本文件另定义一份）。
import { DEFAULT_OUTPAINT_RESOLUTION } from "./outpaintPresets";

// ── op 名与标签（中文文案；每项与界面上的按钮一一对应）────────────────────

export type CardMediaEditOp =
  | "layer-decompose"
  | "redraw"
  | "outpaint"
  | "move-object"
  // ★ E96-Ⅶ-18：本仓新增的文字编辑入口。
  | "text-edit";
export type CardVideoEditOp = "super-resolution" | "extract-audio" | "asr";

/** 图片卡上的编辑项：前四条按工具条出现序排列；
 *  `text-edit` 是 E96-Ⅶ-18 新增，紧挨重绘——两者都开同一个框选层。 */
export const CARD_IMAGE_MEDIA_EDIT_OPS: readonly CardMediaEditOp[] = [
  "layer-decompose",
  "redraw",
  "text-edit",
  "outpaint",
  "move-object",
];

/** 视频卡上的编辑项：超分在第 1 位。 */
export const CARD_VIDEO_EDIT_OPS: readonly CardVideoEditOp[] = [
  "super-resolution",
  "extract-audio",
  "asr",
];

export const MEDIA_EDIT_LABELS: Record<CardMediaEditOp | CardVideoEditOp, string> = {
  "layer-decompose": "图层拆分", // `canvas.layerDecompose.label`
  redraw: "重绘", // `canvas.redraw.label`
  // ★ E96-Ⅶ-18：本仓新增口，用"文字编辑"说人话——
  // 电商场景是"把图上的字改掉"，不是"重绘"也不是"擦除"。
  "text-edit": "文字编辑",
  outpaint: "扩图", // `canvas.outpaint`
  "move-object": "移动对象", // `canvas.moveObject.label`
  "extract-audio": "音频分离", // `canvas.extractAudio`
  asr: "字幕生成", // `canvas.asr.label`
  // ★ 超分不能用带后端名的标题：本仓这枚钮可能打本地轨（FlashVSR），
  // 取名「超分」与图片轨那枚同名。
  "super-resolution": "超分",
};

// ── 缺口判词（缺的那件工具＋为什么，别写成"暂不支持"）────────────────────
//
// ⚑ 扩图那一句（原 `OUTPAINT_NEEDS_COMPOSE_REASON`）与重绘那一句
// （原 `REDRAW_NEEDS_REGION_REASON`）都已随缺口补齐而摘除（见模块头「三条交互式」那一节）。
// ⚑ 移物那一句（原 `MOVE_OBJECT_NEEDS_REGION_REASON`＝「要先框选物体并
// 生成选区示意图」）也摘除——方向变了：改成文字描述位置＋单图，不再需要示意图。
// 退役的判词按 #35 的约定划掉不删，原句留在模块头那一节的记录里。

/** 移物的交互型：**对话框**。它收的是文字而不是画布上的框，所以用 `opens_dialog`。 */
export const MOVE_OBJECT_INTERACTION = "opens_dialog";

/** ★ P-453：移动对象先**灰度禁用、不隐藏**。
 *
 * Why：它不是高频功能，而指令跟随还在优化；入口留着让人知道有这一件，
 * 禁用态把原因写在按钮下面（让人知道不是坏键）。工作流调好后把这一行改回
 * `true` 即恢复——`MoveObjectDialog` 与发单链路**一行不删**，判据
 * （`resolveCardMediaEdit` 的 `opens-dialog`）也保持不变，本开关只关入口。
 */
export const MOVE_OBJECT_ENABLED = false;

/** 灰度期的用户可见理由（必须让人知道不是坏键；与 `MOVE_OBJECT_ENABLED` 同生共死）。 */
export const MOVE_OBJECT_DISABLED_REASON = "暂不可用：指令跟随优化中";

/** 对话框上屏文案（本仓自定）。 */
export const MOVE_OBJECT_PROMPT_LABEL = "位置描述";
export const MOVE_OBJECT_PROMPT_PLACEHOLDER = "例如：把画面里的红方块移到右上角";
export const MOVE_OBJECT_SUBMIT_LABEL = "生成";
export const MOVE_OBJECT_CANCEL_LABEL = "取消";
export const MOVE_OBJECT_RUNNING_LABEL = "正在提交…";

// ── 图层拆分：opens_dialog（P-318）─────────────────────────
//
// 图层拆分用对话框：点了收一段拆分指令，再提交。
// 早期实现点了直发且把 `prompt` 写死 `""` ⇒ 用户写的拆分指令永远到不了模型
//（`qwen_image_layered` 的 manifest 明文声明 `prompt` 参数）。改开对话框收指令
// 后，指令才真正进入请求体。
// ⚑ P-370：对话框里那份「拆分指令」textarea **已删**——它和卡面
// 「提示词」长得像、作用不同，用户填错框 ⇒ 模型收到空指令（`116.value=""` 硬证据）。
// 现在只剩一份拆分描述＝卡面「提示词」草稿（P-371 起必填）。
// ⚑ E96：草稿**又改回可编辑**——只读预览被用户当成「无法键入」。
// 编辑只落在本地草稿，提交时才经 `updateNodeData` 同步回卡面（仍是同一份事实源）。
// 积分角标不搬：本仓没有计价层（同 `RegionSelectOverlay` 模块头第 9 条口径）。
export const LAYER_DECOMPOSE_INTERACTION = "opens_dialog";

/** 对话框上屏文案（**本仓自定**，P-370／P-371／E96 改）。
 *
 * ★ 旧文案「留空＝自动识别」**已撤**：E95 核对的空串产出全透明 0.0%（不可用），
 * 而对话框又和卡面「提示词」长得像、用户填错框 ⇒ 模型收到空指令
 * （硬证据 `116.value=""`）。现在拆分描述**只有一份**＝卡面「提示词」的当前草稿，
 * 本框可直接改、提交时同步回卡面；trim 后为空则提交禁用。
 *
 * ★ E96-Ⅶ-16：「无法键入」（改成可编辑之前的只读预览）。这句话必须**明说可改**
 * 并说清会同步回卡面——否则用户看见一个像预览的框，不会伸手去点。
 */
export const LAYER_DECOMPOSE_PROMPT_NOTICE =
  "拆分描述：可直接在这里改，提交时同步回卡面「提示词」（必填）";
export const LAYER_DECOMPOSE_PROMPT_EMPTY_HINT = "先在本框写清图里有什么";
export const LAYER_DECOMPOSE_SUBMIT_LABEL = "开始拆分";
export const LAYER_DECOMPOSE_CANCEL_LABEL = "取消";

// ── 字幕生成：语言四档与两条支（坐标见模块头；P-51 新增 auto）─────────────

export type AsrLanguage = "auto" | "zh" | "en" | "other";

export const ASR_LANGUAGES: readonly AsrLanguage[] = ["auto", "zh", "en", "other"];
export const ASR_LANGUAGE_LABELS: Record<AsrLanguage, string> = {
  // `canvas.asr.language.auto`——与 F-05 面板复用同一枚标签。
  auto: "自动检测",
  zh: "中文", // `canvas.asr.language.zh`
  en: "英文", // `canvas.asr.language.en`
  other: "其他", // `canvas.asr.language.other`
};
// ★ P-51 本仓改动：UI 缺省＝`auto`。Why：本地轨按**请求 language** 选识别器，
// `auto` 才会跟随 worker 的 `ASR_SAPI_CULTURE`（缺省 zh-CN）；写成 `en`
// 会让中文素材默认走 en-US。
export const DEFAULT_ASR_LANGUAGE: AsrLanguage = "auto";

/** 语言映射：en⇒en、auto⇒auto，其余⇒zh。 */
export function mediaKitLanguage(language: AsrLanguage): "zh" | "en" | "auto" {
  if (language === "en") return "en";
  if (language === "auto") return "auto";
  return "zh";
}

/** 卡片给判据这一层的入参（与 `cardEdit.ts` 的 `CardEditNode` 同形）。 */
export interface CardMediaEditNode {
  id: string;
  type?: string | null;
  data?: Record<string, unknown> | null;
}

function readNonBlankString(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const text = value.trim();
  return text === "" ? null : value;
}

/** 源名去扩展名；空名回 `"audio"`。
 *
 * 用下标切分而不是正则：最后一个点若在末尾（或不存在点）就保留整名，
 * 与"去掉末尾扩展名"的可观察结果逐格一致。
 */
function sourceBase(videoPath: string): string {
  const name = videoPath.slice(videoPath.lastIndexOf("/") + 1);
  const lastDot = name.lastIndexOf(".");
  const baseName = lastDot === -1 || lastDot === name.length - 1 ? name : name.slice(0, lastDot);
  return baseName === "" ? "audio" : baseName;
}

export type AsrCardRequest =
  | { ok: false; reason: "invalid-path" }
  | { ok: true; route: "mediakit"; path: string; body: Record<string, unknown> }
  | { ok: true; route: "whisper"; path: string; body: Record<string, unknown> };

/** 两条传输路由名（与后端 `route` 字段同值；只在这里定义一次）。 */
const ASR_ROUTE_MEDIAKIT = "mediakit";
const ASR_ROUTE_WHISPER = "whisper";

/** 组装字幕生成请求：**恒发 video_path**；`other` 走 whisper，其余走 mediakit。 */
export function buildAsrCardRequest(
  node: CardMediaEditNode,
  language: AsrLanguage = DEFAULT_ASR_LANGUAGE,
): AsrCardRequest {
  const mediaPath = readNonBlankString(node.data?.path);
  if (mediaPath === null || !isWorkspaceRelativeMediaPath(mediaPath)) {
    return { ok: false, reason: "invalid-path" };
  }
  const base: Record<string, unknown> = {
    filename: `asr-${node.id}`,
    ...(node.id ? { source_node_id: node.id } : {}),
  };
  if (language === "other") {
    return {
      ok: true,
      route: ASR_ROUTE_WHISPER,
      path: ASR_WHISPER_API_PATH,
      body: { ...base, video_path: mediaPath },
    };
  }
  return {
    ok: true,
    route: ASR_ROUTE_MEDIAKIT,
    path: ASR_MEDIAKIT_API_PATH,
    body: { ...base, video_path: mediaPath, language: mediaKitLanguage(language) },
  };
}

// ── 两条判据（卡片与发请求两处共用；形制照 `cardEdit.resolveCardEdit`）───

/** 媒体编辑的交互形态表。
 *
 * 本文件落**三档**：`instant`（点了就发）、`opens_mode`（先开画布上的模式层，
 * 参数由那一层产）与 `opens_dialog`（先开对话框收文字）。其余形态本文件不涉及；
 * 用到时再补，不自造近义名。
 */
export const OUTPAINT_INTERACTION = "opens_mode";

export type CardMediaEditPlan =
  | { state: "not-an-image-card" }
  | { state: "blocked"; op: CardMediaEditOp; reason: string }
  | { state: "ready"; op: CardMediaEditOp; path: string; body: Record<string, unknown> }
  /** ★ 点了**先开模式层**：体要等那一层产出的整图才算得出来
   *（`image_data_uri` 是合成出来的），所以这一支**不背 body**，只背开层要的那几格。
   * ⚑ `redraw` 走的是**同一个开层口**（它要的也是"图上框出来"），
   * 差别只在层里多收一格提示词（见 `RegionSelectOverlay`）。
   * ⚑ E96-Ⅶ-18：`text-edit` 也走这一口（框可选、提示词写"改成什么"）。 */
  | {
      state: "opens-mode";
      op: "outpaint" | "redraw" | "text-edit";
      interaction: typeof OUTPAINT_INTERACTION;
      /** 传输面路径（扩图＝`OUTPAINT_API_PATH`／重绘＝`REDRAW_API_PATH`）
       *——确认时按它发。 */
      path: string;
      /** 源图的工作区相对路径（开层与取图都按它）。 */
      sourcePath: string;
      sourceNodeId: string;
    }
  /** ★ 移物方向变更＋ P-318（图层拆分）：点了**先开对话框**
   * 收一段文字，再按各自那条口发。移物收位置描述（体在提交时由
   * `buildMoveObjectCardBody` 产）；图层拆分收拆分指令（`buildLayerDecomposeCardBody`）。
   * 与 `opens-mode` 的分工：那一支要画布上的一层（框/整图），这一支只要一个受控输入框。
   */
  | {
      state: "opens-dialog";
      op: "move-object" | "layer-decompose";
      interaction: typeof MOVE_OBJECT_INTERACTION | typeof LAYER_DECOMPOSE_INTERACTION;
      /** 传输面路径（移物＝`MOVE_OBJECT_API_PATH`／图层拆分＝`LAYER_DECOMPOSE_API_PATH`）。 */
      path: string;
      /** 源的工作区相对路径。 */
      sourcePath: string;
      sourceNodeId: string;
    };

export type CardVideoEditPlan =
  | { state: "not-a-video-card" }
  | { state: "blocked"; op: CardVideoEditOp; reason: string }
  | { state: "ready"; op: "extract-audio"; path: string; body: Record<string, unknown> }
  | {
      state: "ready";
      op: "asr";
      route: "mediakit" | "whisper";
      path: string;
      body: Record<string, unknown>;
    }
  /** ★ 超分：点了**先开那枚分辨率小浮层**——体要等用户在层里
   * 按下「生成」才算数。
   *
   * **选轨口**（本支的 `route` 二值）：与 asr 支同形——那一条 `route` 二值选
   * mediakit／whisper，这一条选云／本地。两条路由都有真实后端口，不是本仓自造路径。
   */
  | {
      state: "opens-mode";
      op: "super-resolution";
      interaction: typeof SUPER_RESOLUTION_INTERACTION;
      /** `cloud` ＝云端原生超分；`local` ＝本仓本地轨（FlashVSR）。 */
      route: SuperResolutionRoute;
      /** 传输面路径（＝上面那条 route 对应的一条；确认时按它发）。 */
      path: string;
      /** 源片的工作区相对路径。 */
      sourcePath: string;
      sourceNodeId: string;
      /** 云轨需要的任务 id；本地轨为 `null`。 */
      providerTaskId: string | null;
    };

/** 这张卡 + 这条 op 现在什么处境（图片那四条）。 */
export function resolveCardMediaEdit(
  node: CardMediaEditNode,
  op: CardMediaEditOp,
): CardMediaEditPlan {
  const isImage = typeof node.type === "string" && node.type === "image";
  const imagePath = readNonBlankString(node.data?.path);
  // 编辑要有图可编：任务卡（只有 model_id）与空卡上不给这四条入口。
  if (!isImage || imagePath === null) return { state: "not-an-image-card" };

  if (op === "redraw") {
    // ★ 框选那一层落地 ⇒ 这一格从 blocked 改判 opens-mode。
    // 判据只剩"图在不在"＋"路径发不发得出去"两条，与下面扩图那一格同形。
    if (!isWorkspaceRelativeMediaPath(imagePath)) {
      return { state: "blocked", op, reason: "路径不是工作区相对路径。" };
    }
    return {
      state: "opens-mode",
      op: "redraw",
      interaction: OUTPAINT_INTERACTION,
      path: REDRAW_API_PATH,
      sourcePath: imagePath,
      sourceNodeId: node.id,
    };
  }
  if (op === "text-edit") {
    // ★ E96-Ⅶ-18：文字编辑开**同一个框选层**（框可选、提示词必填）。判据与另两条同形：
    // 图在 ＋ 路径发得出去。交互型按"图上框出来"归 opens_mode。
    if (!isWorkspaceRelativeMediaPath(imagePath)) {
      return { state: "blocked", op, reason: "路径不是工作区相对路径。" };
    }
    return {
      state: "opens-mode",
      op: "text-edit",
      interaction: OUTPAINT_INTERACTION,
      path: TEXT_EDIT_API_PATH,
      sourcePath: imagePath,
      sourceNodeId: node.id,
    };
  }
  if (op === "outpaint") {
    // ★ 合成件与模式层都在了 ⇒ 这一格从 blocked 改判 opens-mode。
    // 判据只剩"图在不在"这一条（`isImage` ＋ 非空 path，上面那两句已经判过）；
    // 不在入口处要求"尺寸已量"：本文件改在**合成前**用图自己的 naturalWidth/Height 兜，
    // 所以不需要"没量过就不给点"这道门。
    if (!isWorkspaceRelativeMediaPath(imagePath)) {
      return { state: "blocked", op, reason: "路径不是工作区相对路径。" };
    }
    return {
      state: "opens-mode",
      op: "outpaint",
      interaction: OUTPAINT_INTERACTION,
      path: OUTPAINT_API_PATH,
      sourcePath: imagePath,
      sourceNodeId: node.id,
    };
  }
  if (op === "layer-decompose") {
    // ★ P-318：从 ready 直发改 opens-dialog。旧直发把 prompt 钉死空串，
    // `qwen_image_layered` 明明吃 prompt（manifest params 声明）＝关①③双断。
    // 判据与另三条同形：图在 ＋ 路径发得出去。
    if (!isWorkspaceRelativeMediaPath(imagePath)) {
      return { state: "blocked", op, reason: "路径不是工作区相对路径。" };
    }
    return {
      state: "opens-dialog",
      op,
      interaction: LAYER_DECOMPOSE_INTERACTION,
      path: LAYER_DECOMPOSE_API_PATH,
      sourcePath: imagePath,
      sourceNodeId: node.id,
    };
  }
  if (op === "move-object") {
    // ★ 不再需要框选＋选区示意图——改成文字描述位置＋单图。
    // 判据只剩"图在不在"＋"路径发不发得出去"两条（与重绘／扩图同形）。
    if (!isWorkspaceRelativeMediaPath(imagePath)) {
      return { state: "blocked", op, reason: "路径不是工作区相对路径。" };
    }
    return {
      state: "opens-dialog",
      op,
      interaction: MOVE_OBJECT_INTERACTION,
      path: MOVE_OBJECT_API_PATH,
      sourcePath: imagePath,
      sourceNodeId: node.id,
    };
  }
  // 四条 op 上面已全部处置；`op` 在这里收窄成 never。给 `CardMediaEditOp` 加新成员
  // 而忘了写分支时，这一行在编译期就红（不许新增一条静默落不进任何 state 的 op）。
  return op satisfies never as never;
}

// ── 图层拆分：产出请求体那一层（P-318）─────────────────────

/** P-314：长边尺寸那一格——**影响清晰度的真旋钮**（640 是工作流文件现值）。
 *
 * Why 是档位而不是任意值：判据是"给参数/档位"；三档覆盖"快（默认）／清晰／
 * 更清晰"的实际取舍，比一个能输错数的自由框更难出错。1024／1360 来自问题总表
 * P-314 的判别实验（1360 是用户那张源图的长边）。
 *
 * ★ 与卡上 `qwen_image_layered` 的「长边尺寸」同一含义（`cardParams.ts`），但**不共用
 * 那份表**：卡参数是"生成卡"的策展面（可写任意 0–16384），本对话框是图层拆分那次
 * 请求的三档快捷值。两者都落到同一个工作流输入 `82.largest_size`。
 *
 * ★ E96-Ⅶ-16：标题与解释**直接引用** `cardParams.ts` 的同名常量——
 * 两处调同一个输入，两个说法就是两个概念（曾被反馈「最长边」看不懂）。 */
export const LAYER_DECOMPOSE_LARGEST_SIZE_PARAM_KEY = "largest_size";
export const LAYER_DECOMPOSE_LARGEST_SIZE_LABEL = QWEN_IMAGE_LAYERED_LARGEST_SIZE_LABEL;
export const LAYER_DECOMPOSE_LARGEST_SIZE_HINT = QWEN_IMAGE_LAYERED_LARGEST_SIZE_HINT;
export const LAYER_DECOMPOSE_LARGEST_SIZE_DEFAULT = 640;
export const LAYER_DECOMPOSE_LARGEST_SIZE_MIN = 1;
export const LAYER_DECOMPOSE_LARGEST_SIZE_MAX = 16384;
export interface LayerDecomposeLargestSizeOption {
  readonly value: number;
  readonly label: string;
}
export const LAYER_DECOMPOSE_LARGEST_SIZE_OPTIONS: readonly LayerDecomposeLargestSizeOption[] = [
  { value: 640, label: "640（快·默认）" },
  { value: 1024, label: "1024（更清晰）" },
  { value: 1360, label: "1360（更清晰，更慢）" },
];

/** P-372：图层数那一格——`qwen_image_layered` 的真正层数（工作流 `118.layers`）。
 *
 * Why 补在对话框而不是卡参数：图层数原来只挂在「生成卡」的参数面板上，而生成卡
 * 建不出来（图层拆分是拿**已有图**编辑）⇒ 事实上钉死 2。档位取 2/3/4/5：2 是工作流
 * 文件现值（模型出 layers+1 帧），3 起是官方建议的可用分层；5 以上收益递减。
 *
 * ★ 后端收**任意合法整数**（2–16384），不锁死四档——档位是前端快捷值，
 * 接口本身没理由拒绝 6 这类合法值（同 `largest_size` 的口径）。
 */
export const LAYER_DECOMPOSE_LAYERS_PARAM_KEY = "layers";
export const LAYER_DECOMPOSE_LAYERS_LABEL = "图层数";
export const LAYER_DECOMPOSE_LAYERS_HINT = "层数越多越慢、越吃显存；官方建议从 3 层起。";
export const LAYER_DECOMPOSE_LAYERS_DEFAULT = 2;
export const LAYER_DECOMPOSE_LAYERS_MIN = 2;
export const LAYER_DECOMPOSE_LAYERS_MAX = 16384;
export interface LayerDecomposeLayersOption {
  readonly value: number;
  readonly label: string;
}
export const LAYER_DECOMPOSE_LAYERS_OPTIONS: readonly LayerDecomposeLayersOption[] = [
  { value: 2, label: "2 层" },
  { value: 3, label: "3 层" },
  { value: 4, label: "4 层" },
  { value: 5, label: "5 层" },
];

/** 固有那条的告知（P-314）：**必须说在前面**，用户才不会把"补画"当成渲染故障。
 *
 * 事实来源＝问题总表 P-314／P-290：`qwen_image_layered` 是空 latent ＋ 参考图的
 * **生成式分层**——每一层由模型按原图重新"想象"，被遮挡区与图层边缘必然被补画。
 * 这不是像素裁切，改模型或调档位都不会让补画消失；调大长边尺寸只能让补画**更清楚**。 */
export const LAYER_DECOMPOSE_INHERENT_NOTICE =
  "图层拆分是模型按原图重新「想象」每一层，不是像素裁切：被遮住的区域和图层边缘会被补画，放大看会发虚——这是模型特性，不是渲染坏了。";

/** `buildLayerDecomposeCardBody` 的入参：拆分用的提示词（卡面草稿）＋ 源图 ＋ 长边尺寸 ＋ 图层数。 */
export interface LayerDecomposeCardBodyInput {
  readonly nodeId: string;
  readonly imagePath: string;
  /** 卡面「提示词」的当前草稿；**必填**（trim 后为空 ⇒ 本函数本地抛错，不发请求）。 */
  readonly prompt: string;
  /** P-314：长边尺寸（用户选的档位；640＝工作流现值）。 */
  readonly largestSize: number;
  /** P-372：图层数（用户选的档位；2＝工作流现值）。 */
  readonly layers: number;
}

/** 图层拆分请求体——四格基础字段 ＋ P-314 的 `largest_size` ＋ P-372 的 `layers`。
 *
 * ★ P-370／P-371 为什么 prompt 必填：拆分描述只剩卡面「提示词」这一份
 * （对话框那份 textarea 已删）。旧承诺「留空＝自动识别」已验证不可用（E95 空串产出
 * 全透明 0.0%），且用户填错框时模型收到空指令（`116.value=""`）⇒ 空/纯空白在
 * **本地**就拦下，不浪费一次 400 往返、也不把空指令送进工作流。
 *
 * ★ P-372 为什么显式发 2：对话框上看到哪档就发哪档（同 `largest_size` 的
 * "所见即所发"）——不做"没改就不发"的隐式默认，否则工作流默认值一改，
 * 界面显示 2、实际却是别的值。
 *
 * ★ 防御（工程规范第 5 条，**只加不删**）：`image_path` 是 DTO 必填非空格
 *（`_check_not_empty`），缺了只会换回 400；本文件在本地就把话说清楚。长边尺寸／图层数
 * 不是合法整数就在本地拦下（后端同一值域，见 `LAYER_DECOMPOSE_LARGEST_SIZE_MIN`
 * 与 `LAYER_DECOMPOSE_LAYERS_MIN`）。
 */
export function buildLayerDecomposeCardBody(
  input: LayerDecomposeCardBodyInput,
): LayerDecomposeBody {
  if (typeof input.imagePath !== "string" || input.imagePath.trim() === "") {
    throw new Error("图层拆分：源图路径不能为空（后端 `image_path` 那格必填非空）。");
  }
  const prompt = typeof input.prompt === "string" ? input.prompt.trim() : "";
  if (prompt === "") {
    throw new Error(
      "图层拆分：提示词不能为空——拆分会用卡片上的「提示词」，先写清图里有什么（必填）。",
    );
  }
  const largestSize = input.largestSize;
  if (
    typeof largestSize !== "number" ||
    !Number.isInteger(largestSize) ||
    largestSize < LAYER_DECOMPOSE_LARGEST_SIZE_MIN ||
    largestSize > LAYER_DECOMPOSE_LARGEST_SIZE_MAX
  ) {
    throw new Error(
      `图层拆分：largest_size 必须是 ${LAYER_DECOMPOSE_LARGEST_SIZE_MIN}–${LAYER_DECOMPOSE_LARGEST_SIZE_MAX} 的整数（实际 ${String(largestSize)}）。`,
    );
  }
  const layers = input.layers;
  if (
    typeof layers !== "number" ||
    !Number.isInteger(layers) ||
    layers < LAYER_DECOMPOSE_LAYERS_MIN ||
    layers > LAYER_DECOMPOSE_LAYERS_MAX
  ) {
    throw new Error(
      `图层拆分：layers 必须是 ${LAYER_DECOMPOSE_LAYERS_MIN}–${LAYER_DECOMPOSE_LAYERS_MAX} 的整数（实际 ${String(layers)}）。`,
    );
  }
  return {
    image_path: input.imagePath,
    prompt,
    largest_size: largestSize,
    layers,
    source_node_id: input.nodeId,
    filename: `layer-decompose-${input.nodeId}`,
  };
}

// ── 扩图：产出请求体那一层（P-252 产品路径）─────────────────
//
// ## 发原图，不发现场合成的整图
//
// 早期实现把前端合成好的白底整图当 `image_data_uri` 发。SDXL 工作流收到整图会
// **再扩一次**：白边被当源图内容，二次扩边＋白边回贴烧进源区。⇒ 现在体里是
// **原图**＋四个扩边量：
//
// ```ts
// {
//   image_data_uri: 原图,
//   resolution,  // DTO 必填；货单 ignored，固定常量（界面不摆档位）
//   offset_left, offset_top, offset_right, offset_bottom,
//   source_node_id, filename
// }
// ```
//
// 四个 offsets 由模式层按用户框算好（`pixelParamsToOutpaintOffsets`），路由只校验
// 与透传；工作流货单把它们同时落到 `pad.*` 与 `composite.x/y`。
// ★ `aspect_ratio` **仍发**（DTO 必填 number），由 `targetWidth/targetHeight`
// 算出；货单 `ignored_params.aspect_ratio` 明写它不驱动生成。撤掉的只是**分辨率控件**。

/** 扩图提示词的**边车**键（P-318）。
 *
 * Why 用 symbol 挂在 `offsets` 上：扩图的请求体在 `nodes/MediaNode.tsx` 的
 * `submitOutpaint` 里组装，而本次允许面**只有** `web/src/edit/`（禁改 MediaNode）。
 * 它把 `payload.offsets` **原值**转交给 `buildOutpaintCardBody` ⇒ 提示词随这个对象
 * 走一个 symbol：不改几何四格的形状（`Object.entries`/JSON 都不看 symbol），
 * 也不引入全局可变状态。将来 MediaNode 补一行 `prompt: payload.prompt` 时，
 * 本文件无需再改（显式 `prompt` 优先）。
 */
export const OUTPAINT_PROMPT_KEY: unique symbol = Symbol("outpaint.prompt");

export type OutpaintOffsetsWithPrompt = OutpaintOffsets & {
  readonly [OUTPAINT_PROMPT_KEY]?: string;
};

/** 把提示词挂到 `offsets` 边车上；空白不挂（留空＝模板默认扩图提示词）。 */
export function attachOutpaintPrompt(
  offsets: OutpaintOffsets,
  prompt: string,
): OutpaintOffsetsWithPrompt {
  const value = typeof prompt === "string" ? prompt.trim() : "";
  if (value === "") return offsets;
  return { ...offsets, [OUTPAINT_PROMPT_KEY]: value };
}

/** `buildOutpaintCardBody` 的入参：原图 ＋ 四个扩边量 ＋ 最终画布尺寸 ＋ 提示词。 */
export interface OutpaintCardBodyInput {
  readonly nodeId: string;
  /** **原图**（PNG 换壳：不铺白底、不扩边）。 */
  readonly imageDataUri: string;
  readonly offsets: OutpaintOffsetsWithPrompt;
  /** 最终画布尺寸（8 对齐后的真实输出，不是原图尺寸）。 */
  readonly targetWidth: number;
  readonly targetHeight: number;
  /** 用户写的扩图指令（P-318）；缺省/空白＝货单模板默认提示词（`pos.text`）。 */
  readonly prompt?: string;
}

/** 扩图请求体的形状：基础五格 ＋ 四个 offsets（`OUTPAINT_FIELDS`）。 */
export interface OutpaintImageBodyWithOffsets extends OutpaintImageBody {
  offset_left: number;
  offset_top: number;
  offset_right: number;
  offset_bottom: number;
}

function assertOutpaintOffset(name: string, value: number): void {
  // `Number.isInteger` 对非数字/NaN/无穷一律为 false，等价于原来的四连检查。
  const isNonNegativeInteger = Number.isInteger(value) && value >= 0;
  if (!isNonNegativeInteger) {
    throw new Error(`扩图：${name} 必须是 ≥0 的整数（收到 ${String(value)}）。`);
  }
  if (value % OUTPAINT_ALIGNMENT !== 0) {
    throw new Error(
      `扩图：${name} 必须是 ${OUTPAINT_ALIGNMENT} 的倍数（收到 ${value}；InpaintModelConditioning 按 8 对齐）。`,
    );
  }
  // P-452 G3（e1 决定）：单格 offset 上限从 1536 放宽到 8000——这里只防
  // 「荒唐值」（与后端 `MAX_OUTPAINT_OFFSET_PX` 同一数值）；产品短边 1536 由前端对
  // **成对**的 targetWidth/Height 判（见 `assertOutpaintOutputWithinLimits`），单格本身
  // 撑不出合法输出。1544 这类旧口径下会拒的值现在必须放行。
  if (value > MAX_OUTPAINT_OUTPUT_LONGEST) {
    throw new Error(
      `扩图：${name} 不能超过 ${MAX_OUTPAINT_OUTPUT_LONGEST}px（收到 ${value}）。`,
    );
  }
}

/** 单值校验：正整数 ＋ 8 的倍数（上限由成对判限负责，见下）。 */
function assertOutpaintTarget(name: string, value: number): void {
  // 同上：`Number.isInteger` 已覆盖"非数字/非有限值/非整数"三档，只需再判正负。
  const isPositiveInteger = Number.isInteger(value) && value > 0;
  if (!isPositiveInteger) {
    throw new Error(`扩图：${name} 必须是正整数（收到 ${String(value)}）。`);
  }
  if (value % OUTPAINT_ALIGNMENT !== 0) {
    throw new Error(
      `扩图：${name} 必须是 ${OUTPAINT_ALIGNMENT} 的倍数（收到 ${value}；最终画布按 8 对齐）。`,
    );
  }
}

/** 成对判限（P-452 G4）：先**输出短边 ≤1536**，再**输出长边 ≤8000**，顺序钉死。
 *
 * Why 先短边后长边：两个上限同时超时，用户最该先知道的是产品口径那一道标准（短边）；
 * 报错顺序已定，测试钉住，别改。
 */
function assertOutpaintOutputWithinLimits(targetWidth: number, targetHeight: number): void {
  const shortSide = Math.min(targetWidth, targetHeight);
  if (shortSide > MAX_OUTPAINT_OUTPUT_SHORT_SIDE) {
    throw new Error(
      `扩图：输出短边 ${shortSide}px 不能超过 ${MAX_OUTPAINT_OUTPUT_SHORT_SIDE}px` +
        `（收到 ${targetWidth}×${targetHeight}）。`,
    );
  }
  const longestSide = targetWidth >= targetHeight ? targetWidth : targetHeight;
  if (longestSide > MAX_OUTPAINT_OUTPUT_LONGEST) {
    throw new Error(
      `扩图：输出长边 ${longestSide}px 不能超过 ${MAX_OUTPAINT_OUTPUT_LONGEST}px` +
        `（收到 ${targetWidth}×${targetHeight}）。`,
    );
  }
}

/** 扩图请求体——基础五格 ＋ 四个 offsets ＋ P-318 的可选提示词。
 *
 * ★ 防御（工程规范第 5 条，**只加不删**）：路由与货单都会再校验一遍；这里先在本地
 * 把话说清楚（坏值不该等到 400 才发现）。8 对齐/上限与 `outpaintComposite.ts` 同源。
 *
 * ★ 提示词**只增不改**：空白不发 `prompt` 键（旧调用形状与模板默认扩图提示词一字不动）；
 * 用户写了才带上。取值优先级＝显式 `input.prompt` ＞ `offsets` 上的 symbol 边车
 *（MediaNode 只透传 offsets，见 `attachOutpaintPrompt` 的 Why）。
 */
export function buildOutpaintCardBody(input: OutpaintCardBodyInput): OutpaintImageBodyWithOffsets {
  if (typeof input.imageDataUri !== "string" || input.imageDataUri.trim() === "") {
    throw new Error("扩图：data URI 不能为空（DTO 那格是必填非空）。");
  }
  assertOutpaintTarget("targetWidth", input.targetWidth);
  assertOutpaintTarget("targetHeight", input.targetHeight);
  // P-452 G4：8000 长边闸的第二道保险（第一道在 OutpaintModeOverlay 的确认跳）；
  // 先短边后长边，与 `outpaintComposite.pixelParamsToOutpaintOffsets` 同一顺序。
  assertOutpaintOutputWithinLimits(input.targetWidth, input.targetHeight);
  assertOutpaintOffset("offset_left", input.offsets.left);
  assertOutpaintOffset("offset_top", input.offsets.top);
  assertOutpaintOffset("offset_right", input.offsets.right);
  assertOutpaintOffset("offset_bottom", input.offsets.bottom);
  const explicitPrompt = typeof input.prompt === "string" ? input.prompt.trim() : "";
  const sidecarPrompt = input.offsets[OUTPAINT_PROMPT_KEY] ?? "";
  const prompt = explicitPrompt !== "" ? explicitPrompt : sidecarPrompt.trim();
  return {
    image_data_uri: input.imageDataUri,
    // DTO 必填、货单忽略：固定档位只用于过契约，界面不再摆"调了也没用"的档位。
    resolution: DEFAULT_OUTPAINT_RESOLUTION,
    // ★ DTO 必填 number（无 IsPositive）：由最终画布尺寸算出，不是用户可调参数。
    aspect_ratio: input.targetWidth / input.targetHeight,
    source_node_id: input.nodeId,
    filename: `outpaint-${input.nodeId}`,
    offset_left: input.offsets.left,
    offset_top: input.offsets.top,
    offset_right: input.offsets.right,
    offset_bottom: input.offsets.bottom,
    // 空白不发键：留空＝货单模板默认提示词（`pos.text` 原句）。
    ...(prompt === "" ? {} : { prompt }),
  };
}

// ── 重绘：产出请求体那一层──────────────────────────────

/** 重绘的 DTO 必填档位；货单 `ignored_params.resolution` 明写不生效 ⇒ 固定 2K，
 * 界面不摆控件（同类参数一并清掉）。 */
export const DEFAULT_REDRAW_RESOLUTION: ImageEditResolution = "2K";

/** 重绘的 DTO 必填框。框没有消费方（本地货单 ignored、云轨未接），界面不再画框；
 * 这里发**整图框**只为满足 DTO 必填，语义上等价于"整图重绘"。 */
export const FULL_IMAGE_BBOX: NormalizedBBox = { x1: 0, y1: 0, x2: 999, y2: 999 };

/** `buildRedrawCardBody` 的入参：整图 ＋ 提示词 ＋（可选的）参考图。 */
export interface RedrawCardBodyInput {
  readonly nodeId: string;
  /** 源图换的那张 PNG（`blobToDataUri` 之后）。 */
  readonly imageDataUri: string;
  readonly prompt: string;
  /** 参考图（选配；本仓暂没有这一格）。 */
  readonly referenceImageDataUri?: string | undefined;
}

/** 重绘请求体：固定档位 ＋ 整图框 ＋ 可选参考图与提示词。
 *
 * `model` 不在这里发；`reference_image_data_uri` 与 `aspect_ratio` 没有值就不发键——
 * 同一件事，少一次"空串是不是合法值"的判断。
 *
 * ★ 防御（工程规范第 5 条，**只加不删**）：退化框/空提示词若一路走到后端，会换回
 * 域内闸或 DTO 的 `prompt should not be empty`。本文件在**本地**就把话说清楚。
 */
/** 千分框判据（`NormalizedBBoxDto`）：四边 0–999 整数，且 x1<x2、y1<y2。
 *
 * Why 抽出来：重绘与文字编辑两条口收同一套判断（工程规范第 4 条），
 * 各写一份迟早一边改了另一边没改。
 */
function isValidNormalizedBBox(bbox: unknown): bbox is NormalizedBBox {
  if (typeof bbox !== "object" || bbox === null) return false;
  const candidate = bbox as Record<string, unknown>;
  const isIntegerInRange = (value: unknown): boolean =>
    Number.isInteger(value) && (value as number) >= 0 && (value as number) <= 999;
  return (
    isIntegerInRange(candidate.x1) &&
    isIntegerInRange(candidate.y1) &&
    isIntegerInRange(candidate.x2) &&
    isIntegerInRange(candidate.y2) &&
    (candidate.x1 as number) < (candidate.x2 as number) &&
    (candidate.y1 as number) < (candidate.y2 as number)
  );
}

/** ★ 云端红线（08 要求写明）：本文件不再发 `model`，也不再拼 `<bbox>` token。
 * 后果与边界：
 * - 本地轨：`flux3_klein_redraw` 的货单把 `model/bbox/resolution/aspect_ratio` 全列进
 *   `ignored_params`，只消费 `prompt`；本文件发的 `bbox`/`resolution` 是 DTO 必填的
 *   **协议默认值**（整图框＋2K），不驱动生成。
 * - 云轨：`CloudMediaEditor.run` **恒抛 `MediaEditUnsupportedError`**（真调用未接），
 *   `select_cloud_endpoint` 在没有 `model` 时回落 nano-banana 端点——今天行为无差。
 *   **接云那天必须恢复 `model`/token 或按轨 gate**，否则 Seedream 支永远选不中。
 * - 错误标签：路由 `redraw_route` 按 `model` 选 label；无 `model` 时 `error`
 *   字段会写「Image redraw」。该字段只进日志/内部错误串，**用户面 `user_message`
 *   是同一句原始原因**（前端读它），不受影响。
 */
export function buildRedrawCardBody(input: RedrawCardBodyInput): RedrawImageBody {
  if (typeof input.imageDataUri !== "string" || input.imageDataUri.trim() === "") {
    throw new Error("重绘：data URI 不能为空（DTO 那格是必填非空）。");
  }
  const prompt = input.prompt;
  if (typeof prompt !== "string" || prompt.trim() === "") {
    throw new Error("重绘：提示词不能为空（DTO 那格是必填非空）。");
  }
  return {
    image_data_uri: input.imageDataUri,
    // DTO 必填、货单忽略：整图框＋固定档位只过契约，界面不再摆框/档位。
    bbox: { ...FULL_IMAGE_BBOX },
    resolution: DEFAULT_REDRAW_RESOLUTION,
    prompt,
    ...(typeof input.referenceImageDataUri === "string" && input.referenceImageDataUri.trim() !== ""
      ? { reference_image_data_uri: input.referenceImageDataUri }
      : {}),
    source_node_id: input.nodeId,
    filename: `redraw-${input.nodeId}`,
  };
}

// ── P-447：重绘前按长边尺寸预缩放（方案 1a 纯前端）────────────────────────
//
// 机制（e1 定案，源码已核）：`flux3_klein_redraw` 的工作流里原图同时进
// 三处（`reference_latents.images.image0`／`vae_encode.pixels`／`image_size.image`），
// 工作流侧只改 `ReferenceMultiLatent.resolution` 无效（方案 3 拒绝）；在工作流里加
// `ImageScaleToMaxDimension` 会被「老安装工作流存在即跳过」挡住、还会放大小图
// （方案 2 不采用）⇒ 唯一老安装也生效的做法是**发请求前在前端把源图长边缩到 2048**。
// 框选是 0–999 千分坐标：等比缩放整图，框不用换算；重绘 payload 无 mask。

/** 重绘源图的长边尺寸上限（全仓只此一处；`RegionSelectOverlay` 只给 redraw 传它）。 */
export const REDRAW_SOURCE_MAX_LONG_EDGE = 2048;

/** 这一次真的缩了吗（原缩同尺寸＝没缩）。 */
function isSourceDownscaled(scale: SourceScale | undefined): scale is SourceScale {
  return (
    scale !== undefined &&
    (scale.fromWidth !== scale.toWidth || scale.fromHeight !== scale.toHeight)
  );
}

/** 缩放那一句（不含句末标点）；未缩放回**空串**——≤2048 的上屏一个字都不加。
 *
 * Why 用「长边尺寸」不用「最长边」：曾被反馈「最长边」看不懂（E96-Ⅶ-16 同一口径）。
 */
export function redrawDownscaleSentence(scale: SourceScale | undefined): string {
  if (!isSourceDownscaled(scale)) return "";
  return (
    `源图 ${scale.fromWidth}×${scale.fromHeight} 的长边超过 ${REDRAW_SOURCE_MAX_LONG_EDGE}：` +
    `已缩到长边尺寸 ${REDRAW_SOURCE_MAX_LONG_EDGE}（${scale.toWidth}×${scale.toHeight}）再重绘`
  );
}

/** 执行中 note 的后缀（缩放场景才加；卡面在执行期间就说清"在缩图"）。 */
export function redrawDownscaleRunningSuffix(scale: SourceScale | undefined): string {
  const sentence = redrawDownscaleSentence(scale);
  return sentence === "" ? "" : `（${sentence}，请稍候）`;
}

/** 完成 note 的那一句（含回体报的成品尺寸；回体尺寸坏掉就不编一个 0×0）。 */
export function redrawDownscaleDoneNotice(
  scale: SourceScale | undefined,
  output?: { readonly width: number; readonly height: number },
): string {
  const sentence = redrawDownscaleSentence(scale);
  if (sentence === "") return "";
  const hasOutput =
    output !== undefined &&
    Number.isFinite(output.width) &&
    Number.isFinite(output.height) &&
    output.width > 0 &&
    output.height > 0;
  return `${sentence}${hasOutput ? `；成品 ${output.width}×${output.height}` : ""}。`;
}

/** 「收下但不生效」那两格在缩放场景要改口：旧安装的货单不会被更新，卡面不能再说
 * "跟随源图"（那是**未缩放的**源图口径，说出去就是假话）。
 *
 * 只替换货单真的报了的那两格；别的键与入参对象一律不动（DRY：两格共用一句真话）。 */
const REDRAW_DOWNSCALE_IGNORED_TAILS: Readonly<Record<string, string>> = {
  resolution: "分辨率档位设置不生效",
  aspect_ratio: "宽高比设置不生效",
};

export function withRedrawDownscaleIgnored(
  ignored: Record<string, string>,
  scale: SourceScale | undefined,
): Record<string, string> {
  if (!isSourceDownscaled(scale)) return ignored;
  const sentence = redrawDownscaleSentence(scale);
  const patched: Record<string, string> = { ...ignored };
  for (const name of Object.keys(patched)) {
    if (Object.hasOwn(REDRAW_DOWNSCALE_IGNORED_TAILS, name)) {
      patched[name] = `${sentence}；${REDRAW_DOWNSCALE_IGNORED_TAILS[name]}`;
    }
  }
  return patched;
}

// ── 移物：单图＋位置描述──────────────────────────────────────
//
// 移物体：`image_paths` 恰 1 条源图，另发 `prompt`（位置描述）。
// 选区示意图这件工具**不再需要**（撤法见 `mediaEditApi.ts` 的 `MoveObjectImageBody`）。
//
// 体五格：`image_paths`／`prompt`／`resolution`（缺省 2K）／`source_node_id`／
// `filename`。

/** `buildMoveObjectCardBody` 的入参：对话框交回来的位置描述 ＋ 源图。 */
export interface MoveObjectCardBodyInput {
  readonly nodeId: string;
  readonly sourcePath: string;
  readonly prompt: string;
  /** 输出最长边档位；缺省仍为 2K。 */
  readonly resolution?: ImageEditResolution;
}

/** 移物请求体（单图＋位置描述）。 */
export function buildMoveObjectCardBody(input: MoveObjectCardBodyInput): MoveObjectImageBody {
  if (typeof input.sourcePath !== "string" || input.sourcePath.trim() === "") {
    throw new Error("移动对象：源图路径不能为空（后端 `image_paths` 那格必填）。");
  }
  if (typeof input.prompt !== "string" || input.prompt.trim() === "") {
    throw new Error("移动对象：位置描述不能为空（后端 DTO 那格 `prompt` 必填非空）。");
  }
  if (input.prompt.length > MOVE_OBJECT_PROMPT_MAX_LENGTH) {
    throw new Error(
      `移动对象：位置描述最多 ${MOVE_OBJECT_PROMPT_MAX_LENGTH} 个字符（后端 DTO 同一上限）。`,
    );
  }
  const resolution = input.resolution ?? DEFAULT_MOVE_OBJECT_RESOLUTION;
  if (!IMAGE_EDIT_RESOLUTIONS.includes(resolution)) {
    throw new Error(`移动对象：resolution 必须是 ${IMAGE_EDIT_RESOLUTIONS.join(" / ")} 之一。`);
  }
  return {
    image_paths: [input.sourcePath],
    prompt: input.prompt,
    resolution,
    source_node_id: input.nodeId,
    filename: `move-object-${input.nodeId}`,
  };
}

// ── 文字编辑：有框／无框（E96-Ⅶ-18）────────────────────────
//
// 体五格：`image_data_uri`（框选层把源图换成 PNG）／`bbox`（**可选**）／`prompt`
// （必填）／`source_node_id`／`filename`。与重绘那条的差别只在两处：
// ① 框可有可无（无框＝整图按提示词改）；② 框不序列化进 prompt——本地轨直接
//    把 `bbox` 渲染成蒙版，不需要 Seedream 那个 `<bbox>` 令牌。

export interface TextEditCardBodyInput {
  readonly nodeId: string;
  /** 源图换的 PNG（框选层产）。 */
  readonly imageDataUri: string;
  /** 框出要改的字（千分整数 0–999）；不给＝整图按提示词改。 */
  readonly bbox?: NormalizedBBox | undefined;
  /** 改成什么（必填、trim 后非空）。 */
  readonly prompt: string;
}

/** 文字编辑的请求体（★ E96-Ⅶ-18，本仓新增；无框时**不发** `bbox` 键）。 */
export function buildTextEditCardBody(input: TextEditCardBodyInput): TextEditImageBody {
  if (typeof input.imageDataUri !== "string" || input.imageDataUri.trim() === "") {
    throw new Error("文字编辑：data URI 不能为空（后端那格必填非空）。");
  }
  if (typeof input.prompt !== "string" || input.prompt.trim() === "") {
    throw new Error("文字编辑：请写清要改成什么（后端 DTO 那格 `prompt` 必填非空）。");
  }
  if (input.bbox !== undefined && input.bbox !== null && !isValidNormalizedBBox(input.bbox)) {
    throw new Error(
      `文字编辑：框（bbox）必须是四个 0–999 的整数，且 x1<x2、y1<y2（收到 ${JSON.stringify(input.bbox)}）。`,
    );
  }
  return {
    image_data_uri: input.imageDataUri,
    // 无框＝不发这个键（后端与本地轨都按"整图提示词"分支走）。
    ...(input.bbox !== undefined && input.bbox !== null ? { bbox: input.bbox } : {}),
    prompt: input.prompt,
    source_node_id: input.nodeId,
    filename: `text-edit-${input.nodeId}`,
  };
}

// ── 视频超分：两条轨与那一格选轨口（已定「双轨 双路由」）────────
//
// ## 一枚钮 ＋ 选轨口
//
// 「**双轨 双路由（API ＋ 自己的卡）**」已定 ⇒ 两条路由都做：
// 云轨走 `VIDEO_UPSCALE_API_PATH`；本地轨走
// `SUPER_RESOLUTION_API_PATH`。选轨口与 asr 支同形（`route` 二值）。
//
// ## 可见性判据降级成选轨
//
// 云轨需要同时满足：源片有 path、有 providerTaskId、backend 是 minimax_v3、
// 源片是 768P、模型名认得出 MiniMax-H3。本仓节点上 `providerTaskId` 常为空，
// 本地轨产物更没有它 ⇒ 本文件把"够不够格走云轨"降级成选轨：够格走云轨，
// 不够格走本地轨，**钮照画**。
//
// ## 体（两条轨两套键）
//
// - 本地轨：`video_path`／`resolution`／`filename` 三格必填非空 ＋ `source_node_id`
//   可选 ⇒ **四格**（`resolution` 默认 1080p，2K 留作显式选项）；
// - 云轨：多一格 `provider_task_id` 必填非空 ⇒ **五格**；`resolution` 取值域恰一枚
//   `"2K"`。
// ★ `filename` 两条都取 `sr-<nodeId>`。

/** 选轨口的两档（＝ `cardEdit.ts` 之外的第二处 `route` 二值；形制照 asr 支）。 */
export type SuperResolutionRoute = "local" | "cloud";

/** 超分的交互型：先开分辨率浮层。 */
export const SUPER_RESOLUTION_INTERACTION = "opens_mode";

/** 云轨的分辨率：DTO 取值域恰一枚。
 *
 * 类型**钉在那一枚**（不是 `string`）：钉住之后"体里递了个别串"在编译期就发不出去。
 *
 * ★ **超分甜点是 1080p** ⇒ 本地轨默认改成 1080p；
 * 这一枚**只留给云轨**（它的 DTO 收不下别的档，跟着改就是把云轨打挂）。
 */
export const H3_TARGET_RESOLUTION: VideoUpscaleResolution = "2K";

/** 本地轨（FlashVSR）的分辨率档：默认 1080p，2K 留作**显式选项**。
 *
 * Why 两档就够：「超分甜点是 1080p」——默认压到甜点，2K 只在用户明说要时发。
 * 本地 DTO（`SuperResolutionDto`）的 `resolution` 只要求非空字符串、**不锁值域**；
 * 前端仍收窄成这两档，免得把"没设计过的档"静默发下去。
 */
export const SUPER_RESOLUTION_LOCAL_RESOLUTIONS = ["1080p", "2K"] as const;
export type SuperResolutionLocalResolution =
  (typeof SUPER_RESOLUTION_LOCAL_RESOLUTIONS)[number];

/** 本地轨的默认档（超分甜点＝1080p）。 */
export const SUPER_RESOLUTION_LOCAL_DEFAULT_RESOLUTION: SuperResolutionLocalResolution = "1080p";

/** **按轨给默认**（P-87b）：本地轨 1080p／云轨仍 2K。
 *
 * Why 不能共用一个默认：同一个浮层同时驱动两条轨，而云轨 DTO 的取值域恰一枚
 * `"2K"`（`@IsIn(["2K"])`）——把 1080p 设成全局默认就是把云轨打挂。
 */
export function defaultSuperResolutionResolution(
  route: SuperResolutionRoute,
): SuperResolutionLocalResolution {
  return route === "cloud" ? H3_TARGET_RESOLUTION : SUPER_RESOLUTION_LOCAL_DEFAULT_RESOLUTION;
}

/** 云轨够格判据用到的三个字面量。 */
export const VIDEO_UPSCALE_BACKEND = "minimax_v3";
export const VIDEO_UPSCALE_GENERATED_768P = "768P";
export const VIDEO_UPSCALE_MODEL_ID = "MiniMax-H3";

/** 超分浮层里的三句文案。
 *
 * ★ 标题取通用「超分」：本仓这枚钮**可能打本地轨**——把后端名写进标题就是一句假话。
 * 浮层里另有轨名一行如实说明这一次打哪条轨（`SUPER_RESOLUTION_ROUTE_LABELS`）。
 */
export const SUPER_RESOLUTION_TITLE = "超分";
export const SUPER_RESOLUTION_RESOLUTION_LABEL = "分辨率";
export const SUPER_RESOLUTION_CANCEL_LABEL = "取消";
export const SUPER_RESOLUTION_SUBMIT_LABEL = "生成";
/** 云轨徽标文案（上屏「H3 原生超分」）。 */
export const VIDEO_UPSCALE_NATIVE_BADGE = "H3 原生超分";

/** 这一次打哪条轨（本仓自定文案）。 */
export const SUPER_RESOLUTION_ROUTE_LABELS: Record<SuperResolutionRoute, string> = {
  cloud: VIDEO_UPSCALE_NATIVE_BADGE,
  local: "本地轨（FlashVSR）",
};

// ── P-94：只读预览的文案（本仓自定）──
//
// 撤法＝删后端预览路由并去掉弹层里的尺寸显示；这几句随之一并退役。

/** 预览成功那一句的前缀（值与它之间留一个空格，上屏是「实际输出 1152×2048」）。 */
export const SUPER_RESOLUTION_OUTPUT_SIZE_PREFIX = "实际输出";
/** 拉取中（短超时未到之前）。 */
export const SUPER_RESOLUTION_PREVIEW_LOADING_TEXT = "正在探测输出尺寸…";
/** 探测失败／超时／算不出源尺寸时**唯一**允许说的话——不编造尺寸。 */
export const SUPER_RESOLUTION_PREVIEW_FALLBACK_TEXT = "输出尺寸以实际产物为准";
/** 失败可重试：不在 loading 里干等，也不静默。 */
export const SUPER_RESOLUTION_PREVIEW_RETRY_LABEL = "重试";
/** 云轨：实际尺寸由云端产物定，本地探测不适用。 */
export const SUPER_RESOLUTION_CLOUD_SIZE_NOTE = "实际尺寸以产物为准";
/** 本地轨默认 1080p；2K 可选，但要把输出与资源成本写在选择旁边。 */
export const SUPER_RESOLUTION_LOCAL_2K_NOTE = "默认 1080p；2K 输出更大，也更耗时、更吃显存";

/** `1152×2048`（乘号 U+00D7；与「实际输出」前缀分开，测试与上屏同源）。 */
export function formatSuperResolutionOutputSize(width: number, height: number): string {
  return `${width}×${height}`;
}

/** 云轨够格判据：源片有路径、有 providerTaskId、backend 是 minimax_v3、
 * 源片是 768P、模型名认得出 MiniMax-H3，五项都满足才为真。
 *
 * 本仓节点没有资产 meta 层，只核模型名的前三格（`model_id`／`model`／
 * `params.model_name`）。⇒ 判定只会更严：少认就落到本地轨，不会误发云轨。
 */
export function isVideoUpscaleEligible(node: CardMediaEditNode): boolean {
  const data = node.data;
  if (data === null || data === undefined) return false;
  if (readNonBlankString(data.path) === null) return false;
  if (readNonBlankString(data.providerTaskId) === null) return false;
  if (data.backend !== VIDEO_UPSCALE_BACKEND) return false;
  const params = data.params;
  const resolution =
    typeof params === "object" && params !== null
      ? (params as Record<string, unknown>).resolution
      : undefined;
  if (resolution !== VIDEO_UPSCALE_GENERATED_768P) return false;
  const modelName =
    typeof params === "object" && params !== null
      ? (params as Record<string, unknown>).model_name
      : undefined;
  // 与字符串常量做全等比较本身就排除了非字符串（且区分大小写），不需要再判 typeof。
  const modelNameCandidates = [data.model_id, data.model, modelName];
  return modelNameCandidates.some((candidate) => candidate === VIDEO_UPSCALE_MODEL_ID);
}

/** `buildSuperResolutionCardBody` 的入参：选轨结果 ＋ 源片路径（＋可选的显式档）。 */
export interface SuperResolutionCardBodyInput {
  readonly nodeId: string;
  readonly route: SuperResolutionRoute;
  readonly videoPath: string;
  /** 云轨必填（DTO 那格 `@IsNotEmpty`）；本地轨传 `null`。 */
  readonly providerTaskId: string | null;
  /** ★ 显式选择（P-87b）：不传＝按轨给默认（本地 1080p／云轨 2K）。
   *
   * 本地轨可显式选 `"2K"`；云轨传 `"2K"` 以外 ⇒ 本地就挡（DTO `@IsIn(["2K"])`）。
   */
  readonly resolution?: SuperResolutionLocalResolution | undefined;
}

/** 超分请求体——两条轨两套键，逐格照各自的 DTO（见上面那一节）。
 *
 * ★ 本地轨默认 1080p、云轨固定 2K；显式传 `resolution` 时按传入值发，云轨只认 2K。
 *
 * ★ 防御（工程规范第 5 条，**只加不删**）：`video_path` 与 `provider_task_id` 都是
 * DTO 必填非空，缺了只会换回一个 400 而报错指向"请求体不合法"。本文件在**本地**
 * 就把话说清楚。
 */
export function buildSuperResolutionCardBody(
  input: SuperResolutionCardBodyInput,
): SuperResolutionBody | VideoUpscaleBody {
  if (typeof input.videoPath !== "string" || input.videoPath.trim() === "") {
    throw new Error("超分：videoPath 不能为空（两条 DTO 的 `video_path` 都是必填非空）。");
  }
  const resolution = input.resolution ?? defaultSuperResolutionResolution(input.route);
  const base = {
    video_path: input.videoPath,
    resolution,
    source_node_id: input.nodeId,
    filename: `sr-${input.nodeId}`,
  };
  if (input.route === "local") {
    if (!SUPER_RESOLUTION_LOCAL_RESOLUTIONS.includes(resolution)) {
      throw new Error(
        `超分（本地轨）：resolution 必须是 ${SUPER_RESOLUTION_LOCAL_RESOLUTIONS.join(" / ")} 之一。`,
      );
    }
    return base;
  }
  // 走到这里 route 恒为 cloud：DTO 的取值域恰一枚，别的档本地就挡（云轨不能被打挂）。
  if (resolution !== H3_TARGET_RESOLUTION) {
    throw new Error(
      `超分（云轨）：resolution 只能是 ${H3_TARGET_RESOLUTION}（DTO @IsIn 恰一枚）。`,
    );
  }
  const cloudProviderTaskId = readNonBlankString(input.providerTaskId);
  if (cloudProviderTaskId === null) {
    throw new Error(
      "超分（云轨）：providerTaskId 必填非空——它是云轨 DTO 与本口都会拒的一格；" +
        "没有它就说明这张卡不够格走云轨，应改走本地轨。",
    );
  }
  // 显式标注（不是就地回字面量）：并集返回位上的字面量会被 TS 拿第一支做多余属性检查，
  // 而这一支比第一支**恰多一格** `provider_task_id`。
  // `resolution` 显式再写一次：上面的 guard 已把它收窄成 `"2K"`，而 `base` 里那一格
  // 还是两档并集（TS 不对"跨变量"做关联收窄）。
  const cloudBody: VideoUpscaleBody = {
    ...base,
    resolution,
    provider_task_id: cloudProviderTaskId,
  };
  return cloudBody;
}

/** 这张卡 + 这条 op 现在什么处境（视频那三条）。 */
export function resolveCardVideoEdit(
  node: CardMediaEditNode,
  op: CardVideoEditOp,
  options: { language?: AsrLanguage } = {},
): CardVideoEditPlan {
  const isVideo = typeof node.type === "string" && node.type === "video";
  const videoPath = readNonBlankString(node.data?.path);
  if (!isVideo || videoPath === null) return { state: "not-a-video-card" };

  if (op === "super-resolution") {
    // 判据只剩"路径发不发得出去"这一条。
    if (!isWorkspaceRelativeMediaPath(videoPath)) {
      return { state: "blocked", op, reason: "路径不是工作区相对路径。" };
    }
    const route = isVideoUpscaleEligible(node) ? "cloud" : "local";
    return {
      state: "opens-mode",
      op,
      interaction: SUPER_RESOLUTION_INTERACTION,
      route,
      path:
        route === "cloud"
          ? VIDEO_UPSCALE_API_PATH
          : SUPER_RESOLUTION_API_PATH,
      sourcePath: videoPath,
      sourceNodeId: node.id,
      providerTaskId: route === "cloud" ? readNonBlankString(node.data?.providerTaskId) : null,
    };
  }

  if (op === "extract-audio") {
    if (!isWorkspaceRelativeMediaPath(videoPath)) {
      return { state: "blocked", op, reason: "路径不是工作区相对路径。" };
    }
    const filename = `${sourceBase(videoPath)}-audio`;
    return {
      state: "ready",
      op,
      path: EXTRACT_AUDIO_API_PATH,
      // 三格：文件名＝源名去扩展名＋-audio。
      body: { video_path: videoPath, source_node_id: node.id, filename },
    };
  }

  const request = buildAsrCardRequest(node, options.language ?? DEFAULT_ASR_LANGUAGE);
  if (!request.ok) {
    return { state: "blocked", op, reason: "路径不是工作区相对路径。" };
  }
  return { state: "ready", op, route: request.route, path: request.path, body: request.body };
}

// ── 「二次加工」面板（自建面）的文案（改版）────────────────
//
// 面板收五条没有页面挂点的口（见 `MediaEditPanel.tsx` 头注）：
// 拼接／合音／抽音／唇形＋转写文本。卡标题一律动词短语，说明句统一“把 X 变成 Y”
//（版面计划第 6 节）。抽音＝「音频分离」、转写＝「字幕生成」；其余三条本文件自定。

export const MEDIA_EDIT_PANEL_TITLE = "二次加工";
export const MEDIA_EDIT_PANEL_SUBTITLE = "把已有素材再加工，不是重新生成。";

export const MEDIA_EDIT_CONCAT_SECTION_TITLE = "拼接视频";
export const MEDIA_EDIT_CONCAT_DESCRIPTION = "把多段视频按顺序接成一条。";
export const MEDIA_EDIT_EMBED_SECTION_TITLE = "合成音视频";
export const MEDIA_EDIT_EMBED_DESCRIPTION = "把一条音频合到视频上。";
export const MEDIA_EDIT_EXTRACT_SECTION_TITLE = "抽出音轨";
export const MEDIA_EDIT_EXTRACT_DESCRIPTION = "把视频里的声音抽成音频文件。";
export const MEDIA_EDIT_LIPSYNC_SECTION_TITLE = "对口型";
export const MEDIA_EDIT_LIPSYNC_DESCRIPTION = "让视频里的人物对上这段音频的口型。";
export const MEDIA_EDIT_ASR_TEXT_SECTION_TITLE = "转写文本";
export const MEDIA_EDIT_ASR_TEXT_DESCRIPTION = "把音频转成可复制的文字。";

// 主按钮一律动词化（版面计划第 3.1 节原则 4：不用「发送」）。
export const MEDIA_EDIT_CONCAT_SUBMIT_LABEL = "开始拼接";
export const MEDIA_EDIT_EMBED_SUBMIT_LABEL = "开始合成";
export const MEDIA_EDIT_EXTRACT_SUBMIT_LABEL = "抽出音轨";
export const MEDIA_EDIT_ASR_SUBMIT_LABEL = "开始转写";
export const MEDIA_EDIT_LIPSYNC_SUBMIT_LABEL = "开始对口型";
export const MEDIA_EDIT_RUNNING_LABEL = "正在提交…";

/** 成功状态词；产物路径进 `title`/复制，不当主显示（版面计划第 7 节）。 */
export const MEDIA_EDIT_OK_LABEL = "已受理";
export const MEDIA_EDIT_FAILED_PREFIX = "失败";
export const MEDIA_EDIT_COPY_LABEL = "复制路径";
export const MEDIA_EDIT_COPY_TEXT_LABEL = "复制文本";
export const MEDIA_EDIT_COPIED_LABEL = "已复制";
export const MEDIA_EDIT_COPY_FAILED_LABEL = "复制失败，请手动选择";

/** `scale_mode` 四档（`@IsIn(["first","max","min","custom"])`，`src/server/routers/media_edit.py` 的 `SCALE_MODES`）。 */
export const SCALE_MODE_OPTIONS = ["first", "max", "min", "custom"] as const;
export type ScaleModeOption = (typeof SCALE_MODE_OPTIONS)[number];
export const DEFAULT_SCALE_MODE: ScaleModeOption = "first";

/** F-05 的 `language` 三档＝`AsrMediaKitDto` 那张表（`ASR_LANGUAGE_VALUES`，`src/server/routers/media_edit.py`）。 */
export const ASR_TEXT_LANGUAGES = ["auto", "zh", "en"] as const;
export type AsrTextLanguage = (typeof ASR_TEXT_LANGUAGES)[number];
export const ASR_TEXT_LANGUAGE_LABELS: Record<AsrTextLanguage, string> = {
  auto: "自动检测", // `canvas.asr.language.auto`
  zh: "中文", // `canvas.asr.language.zh`
  en: "英文", // `canvas.asr.language.en`
};
export const DEFAULT_ASR_TEXT_LANGUAGE: AsrTextLanguage = "auto";

/** 表单文案（自定面 ⇒ 自定文案；行内同例＝A12 的 yt-dlp 那一节）。 */
export const MEDIA_EDIT_PATHS_LABEL = "路径（每行一条，至少两条）";
export const MEDIA_EDIT_FILENAME_LABEL = "文件名（可留空）";
export const MEDIA_EDIT_FILENAME_REQUIRED_LABEL = "文件名（必填）";
export const MEDIA_EDIT_SCALE_MODE_LABEL = "尺寸对齐方式";
export const MEDIA_EDIT_VIDEO_PATH_LABEL = "视频";
export const MEDIA_EDIT_AUDIO_PATH_LABEL = "音频";
export const MEDIA_EDIT_REPLACE_LABEL = "替换原音轨（不勾＝与原声混音）";
export const MEDIA_EDIT_ASR_LANGUAGE_LABEL = "识别语言";
export const MEDIA_EDIT_CONCAT_NEEDS_TWO = "至少要两条非空路径（后端那格是 ArrayMinSize(2)）。";
export const MEDIA_EDIT_REQUIRED_EMPTY = "必填项还空着。";
/** 唇形同步的 filename 留空占位（W-300 方案②：留空由前端补默认名）。 */
export const MEDIA_EDIT_FILENAME_OPTIONAL_PLACEHOLDER = "留空则自动命名";
/** P-318：对口型提示词那一格。
 *
 * 依据＝`h3_lipsync.manifest.json` 的 `params.prompt`（落点 `140:131` 的 `prompt`）。
 * 留空不带键（旧四格请求一字不动）；写了才发。
 */
export const MEDIA_EDIT_LIPSYNC_PROMPT_LABEL = "提示词（可留空）";
export const MEDIA_EDIT_LIPSYNC_PROMPT_PLACEHOLDER = "描述口型或表演要求，留空用默认";
/** 口型本地轨缺能力：后端 500＋专用 code（`LIP_SYNC_CLOUD_ONLY`）。
 *
 * 前端**只按这个 code** 认出这一格；用户句以**响应体的 `message` 为唯一来源**
 *（A 案：不在这里再放一份文案，避免两处文案漂移）。
 */
export const LIP_SYNC_CLOUD_ONLY_CODE = "LIP_SYNC_CLOUD_ONLY";

/** 按行拆路径（空行丢掉；两端空白去掉）——拼接多行框与槽位共用。 */
export function splitMediaPaths(value: string): string[] {
  const paths: string[] = [];
  for (const line of value.split("\n")) {
    const pathLine = line.trim();
    if (pathLine !== "") {
      paths.push(pathLine);
    }
  }
  return paths;
}

/** 拼接槽位：把第 index 条改成 next（空白＝移除该条）。 */
export function replaceMediaPathAt(value: string, index: number, next: string): string {
  const paths = splitMediaPaths(value);
  if (index < 0 || index >= paths.length) return value;
  if (next.trim() === "") {
    paths.splice(index, 1);
  } else {
    paths[index] = next;
  }
  return paths.join("\n");
}

/** 拼接槽位：移除第 index 条。 */
export function removeMediaPathAt(value: string, index: number): string {
  const paths = splitMediaPaths(value);
  if (index < 0 || index >= paths.length) return value;
  paths.splice(index, 1);
  return paths.join("\n");
}

/** 拼接槽位：上移/下移（越界直接返回）。 */
export function moveMediaPathAt(
  value: string,
  index: number,
  direction: -1 | 1,
): string {
  const paths = splitMediaPaths(value);
  const target = index + direction;
  if (index < 0 || index >= paths.length || target < 0 || target >= paths.length) {
    return value;
  }
  const [moved] = paths.splice(index, 1);
  if (moved === undefined) return value;
  paths.splice(target, 0, moved);
  return paths.join("\n");
}

/** 拼接多行框：把新选中的路径追加到末尾（P-140 追加语义）。 */
export function appendMediaPaths(value: string, picked: readonly string[]): string {
  if (picked.length === 0) return value;
  return [...splitMediaPaths(value), ...picked].join("\n");
}

/**
 * 唇形同步的默认输出名（W-300 方案②）：**源名＋本地时间戳**（`YYYYMMDD-HHMMSS`）。
 *
 * Why 由前端补而不是后端：`src/server/routers/media_edit.py` 的 `_extract_lip_sync_request`
 * 把 filename 当必填非空（`_check_not_empty`），但面板原来把它当可选、留空就不发键
 * ⇒ 用户稳定吃 400。前端补一个非空默认名即可满足既有 DTO，**不动后端契约**；
 * 时间戳保证同一源片重复提交时不互相覆盖。
 */
export function defaultLipSyncFilename(videoPath: string, now: Date = new Date()): string {
  const pad = (value: number): string => `${value}`.padStart(2, "0");
  const timestamp =
    `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}` +
    `-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  return `${sourceBase(videoPath)}-${timestamp}`;
}

/** 抽音的默认输出名：`${baseName}-audio`。
 *
 * 前端明确发 filename 而不是留空让后端兜：契约里有这一格
 * （`ExtractAudioBody.filename`，`mediaEditApi.ts` 的 `EXTRACT_AUDIO_KEYS`），
 * 有字段就显式给值。
 */
export function defaultExtractAudioFilename(videoPath: string): string {
  return `${sourceBase(videoPath)}-audio`;
}
