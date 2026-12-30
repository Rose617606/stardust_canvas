/** 工作流画像 —— 「这条工作流**要什么、能调什么、产出什么**」，全部从**提交格式图**（工作流
 * 本体的那份字节）里读出来，再把模型依赖对到**模型包清单**上算「已装／部分／未装」。
 *
 * ## 为什么从图里读，而不是从货单（manifest）里读
 *
 * 货单里有更漂亮的 `params.allowed` / `ignored_params` 人话理由，但它**只活在盘上**——
 * 现有出口（清单/详情七键、参数草稿、预检）都不带它；而图**已经有一条现成的真出口**
 * （`GET /api/comfyui/workflows/{id}/export`，产品自己的「导出工作流」）。
 * P-305/P-306 的验收三问里，「需要什么／能不能用」必须**引擎没起来也答得出**，
 * 所以取数口径定在**不需要 ComfyUI 在线**的那一条上（参数草稿要引擎，不算）。
 *
 * 记录（不是漏做）：货单里的 `params.allowed`（如画面比例 8 档全集）与
 * `ignored_params`（「本地轨暂不支持参考图…」）本轮**没能上屏**；要说得更全，
 * 得让清单/详情行带上货单字段（契约加法，归下一轮）。
 *
 * ## 三条判据（都写死在函数里，不散落在组件）
 *
 * 1. **什么算模型**：入参值是**非空字符串**且以模型后缀结尾（`.safetensors` / `.ckpt` /
 *    `.pt` / `.pth` / `.bin` / `.gguf` / `.sft` / `.onnx`）。按名字去重（同一模型被
 *    两处加载只算一件）；**空串不算**（同「看不见就不算数」口径）。
 * 2. **什么算可调项**：入参是**标量**（string/number/boolean）且键名在
 *    `WORKFLOW_PARAM_LABELS` 白名单里。连线值（`[节点id, 序号]` 数组）是上游算的，
 *    **不是给人拧的**，一律跳过；白名单外的引擎字段（`sampler_name` / `pre_cfg` /
 *    `kv_ratio`…）也跳过——P-306 的要求就是「不要把这些参数摆给人」。
 * 3. **什么算产出**：保存节点的类名决定（`SaveImage` → 图片，`SaveVideo` →
 *    视频，`SaveAudio` → 音频）。认不出就照实 `null`，不挑一种当缺省。
 *
 * ## 安装状态跟谁对齐
 *
 * 复用**模型包自己的判据**（`modelPackFileState`：`installed === true` 才算已装，
 * `null` 是「后端也不知道」不许当缺件）。本文件不另造第三套三态。
 */

import {
  modelPackFileState,
  type ModelPackStatus,
  type ModelPackUnitState,
} from "../modelPacks/modelPackConstants";

// ── 图里的键（提交格式的形状：`{"<节点id>": {class_type, inputs}}`）────────

const NODE_KEY_CLASS_TYPE = "class_type";
const NODE_KEY_INPUTS = "inputs";
const NODE_KEY_META = "_meta";
const NODE_KEY_META_TITLE = "title";

/** 模型权重后缀（与后端 `media_editor_local.MODEL_FILE_SUFFIXES` 同一族；前端判据自持一份
 *  ——它是**展示**用的识别，不是引擎校验，不该跨层借后端常量）。 */
const MODEL_FILE_SUFFIXES: readonly string[] = [
  ".safetensors",
  ".ckpt",
  ".pt",
  ".pth",
  ".bin",
  ".gguf",
  ".sft",
  ".onnx",
];

/** 产出节点类名 → 媒体类型（认不出 ⇒ `null`）。 */
const OUTPUT_NODE_MEDIA_TYPES: Readonly<Record<string, WorkflowMediaType>> = {
  SaveImage: "image",
  SaveVideo: "video",
  SaveAudio: "audio",
  SaveAnimatedWEBP: "image",
  VHS_VideoCombine: "video",
};

/** 输入口节点类名 → 它要人给什么（只认「人给的素材」，不认中间运算节点）。 */
const INPUT_NODE_KINDS: Readonly<Record<string, "image" | "video" | "audio">> = {
  LoadImage: "image",
  LoadImageMask: "image",
  LoadVideo: "video",
  LoadAudio: "audio",
};

// ── 可调项白名单（引擎输入名 → 人话）──────────────────────────────────────
//
// 只收**用户真的会为该工作流改**的那些；顺序即界面顺序（先内容、再尺寸、再质量、最后随机）。
// 新增档＝加一行，别在组件里写 if。

export const WORKFLOW_PARAM_LABELS: Readonly<Record<string, string>> = {
  prompt: "提示词",
  text: "提示词",
  positive: "提示词",
  negative_prompt: "反向提示词",
  negative: "反向提示词",
  width: "宽度",
  height: "高度",
  aspect_ratio: "画面比例",
  megapixels: "像素量",
  duration: "时长",
  seconds: "时长",
  fps: "帧率",
  frames: "帧数",
  frame_count: "帧数",
  batch_size: "张数",
  steps: "采样步数",
  cfg: "引导强度",
  cfg_scale: "引导强度",
  denoise: "重绘幅度",
  strength: "影响强度",
  layers: "图层数",
  largest_size: "放大到（长边）",
  scale: "放大倍数",
  seed: "随机种子",
  noise_seed: "随机种子",
};

// ── 卡片高频参数（b5 第 10 节：**尚未确定**）──────────────────────────
//
// "卡面放哪几个高频参数"还没定；本表是**实现假设**，不改既定口径时只动这一张表。
// 判据与出处（不是前端自编）：
// - 键是画像 `WorkflowParam.key`（引擎输入名）；画像本身从**工作流本体**（导出口那份图）
//   的标量 `inputs` 读出（manifest 的 `params.allowed` 没有前端出口，已记录在案）；
// - 取最常用的一小撮：先内容（提示词），再画幅/时长；同义键取先命中的那一枚；
// - **只返回该工作流真有的**（缺的项不占位），最多 3 条（b5 第 10 节的上限）。

// ★ 「工作流卡片找那个参数 提示词不用放了」——**prompt/text/positive
//   一律不上卡**；只取其余常用项（比例、时长、种子、像素量/宽高、质量档）。
export const CARD_HIGH_FREQUENCY_PARAM_KEYS: readonly string[] = [
  "aspect_ratio",
  "duration",
  "seconds",
  "seed",
  "noise_seed",
  "megapixels",
  "width",
  "height",
  "steps",
  "cfg",
  "cfg_scale",
];
export const CARD_HIGH_FREQUENCY_PARAM_LIMIT = 3;

/** 货单键 ↔ 图输入名的别名（货单写 `seed`、图上输入叫 `noise_seed` 这种）。 */
export const CARD_PARAM_KEY_ALIASES: Readonly<Record<string, string>> = {
  noise_seed: "seed",
  seconds: "duration",
  cfg_scale: "cfg",
};

/**
 * 卡片高频参数。
 * @param allowedManifestKeys 货单 `params` 的键集合（**manifest 真有的**）；`undefined`＝
 *   这条信息还没拿到/拿不到 ⇒ 退回图里的真实参数（不因缺信息把卡清空）。空数组＝货单
 *   明确一个都没声明 ⇒ 卡片不画参数。
 */
export function pickCardParams(
  params: readonly WorkflowParam[],
  allowedManifestKeys?: readonly string[],
): readonly WorkflowParam[] {
  const byKey = new Map(params.map((param) => [param.key, param]));
  const allowed = allowedManifestKeys === undefined ? null : new Set(allowedManifestKeys);
  const picked: WorkflowParam[] = [];
  const seenLabels = new Set<string>();
  for (const key of CARD_HIGH_FREQUENCY_PARAM_KEYS) {
    const param = byKey.get(key);
    if (param === undefined) continue;
    if (allowed !== null) {
      const alias = CARD_PARAM_KEY_ALIASES[key];
      const declared = allowed.has(key) || (alias !== undefined && allowed.has(alias));
      if (!declared) continue;
    }
    // 同义键（duration/seconds、seed/noise_seed）只占一格：按 label 去重。
    if (seenLabels.has(param.label)) continue;
    seenLabels.add(param.label);
    picked.push(param);
    if (picked.length >= CARD_HIGH_FREQUENCY_PARAM_LIMIT) break;
  }
  return picked;
}

/** 参数值类型（卡片选控件用；只认图上那三种标量）。 */
export function workflowParamValueType(
  rawValue: string | number | boolean,
): "string" | "number" | "boolean" {
  return typeof rawValue === "boolean" ? "boolean" : typeof rawValue === "number" ? "number" : "string";
}

/** 已知枚举档位的可选值（目前只有画面比例；认不出返回 null ⇒ 用文本框）。
 *  值＝引擎原始值（提交要用），label＝中文人话。 */
export function workflowParamChoices(
  key: string,
): readonly { value: string; label: string }[] | null {
  if (key !== "aspect_ratio") return null;
  return Object.entries(ENUM_VALUE_LABELS).map(([value, label]) => ({ value, label }));
}

/** 画面比例的英文档位 → 中文（档位取值：`1:1 (Square)` … `21:9 (Ultrawide)`）。 */
const ENUM_VALUE_LABELS: Readonly<Record<string, string>> = {
  "1:1 (Square)": "1:1 方形",
  "2:3 (Portrait Photo)": "2:3 竖版照片",
  "3:2 (Photo)": "3:2 横版照片",
  "3:4 (Portrait Standard)": "3:4 竖版",
  "4:3 (Standard)": "4:3 横版",
  "9:16 (Portrait Widescreen)": "9:16 竖屏",
  "16:9 (Widescreen)": "16:9 宽屏",
  "21:9 (Ultrawide)": "21:9 超宽屏",
};

/** 引擎值 → 人话（认不出原值返回：宁可不翻，也不猜）。 */
export function humanizeWorkflowValue(value: unknown): string {
  if (typeof value === "boolean") return value ? "开" : "关";
  if (typeof value === "number") return Number.isFinite(value) ? String(value) : "—";
  if (typeof value !== "string") return "—";
  const trimmed = value.trim();
  if (trimmed === "") return "空";
  const known = ENUM_VALUE_LABELS[trimmed];
  return known ?? trimmed;
}

// ── 形状 ────────────────────────────────────────────────────────────────

export type WorkflowMediaType = "image" | "video" | "audio";

/** 素材输入位的种类（从图里的 Load* 节点读；**首尾帧/参考图**是用户最关心的能力）。 */
export type WorkflowMediaSpotKind =
  | "first-frame"
  | "last-frame"
  | "reference"
  | "source-image"
  | "mask"
  | "video"
  | "audio";

export interface WorkflowMediaSpot {
  readonly kind: WorkflowMediaSpotKind;
  readonly nodeId: string;
  readonly label: string;
}

/** 载入素材的节点类名（只认这几种；中间运算节点不算"输入位"）。 */
const MEDIA_LOADER_CLASSES: ReadonlySet<string> = new Set([
  "LoadImage",
  "LoadImageMask",
  "LoadVideo",
  "LoadAudio",
]);

const MEDIA_SPOT_LABELS: Readonly<Record<WorkflowMediaSpotKind, string>> = {
  "first-frame": "首帧",
  "last-frame": "尾帧",
  reference: "参考图",
  "source-image": "源图",
  mask: "遮罩",
  video: "视频素材",
  audio: "音频素材",
};

/** 节点 id/标题 → 输入位种类（顺序承重：首/尾帧先认，再参考图，再遮罩/源图）。 */
function classifyMediaSpot(nodeId: string, nodeType: string, title: string): WorkflowMediaSpotKind {
  const haystack = `${nodeId} ${title}`.toLowerCase();
  if (/首帧|first[_ -]?frame/.test(haystack)) return "first-frame";
  if (/尾帧|last[_ -]?frame/.test(haystack)) return "last-frame";
  if (/参考图|load_ref|ref_image|reference/.test(haystack)) return "reference";
  if (/遮罩|mask/.test(haystack)) return "mask";
  if (nodeType === "LoadVideo") return "video";
  if (nodeType === "LoadAudio") return "audio";
  return "source-image";
}

/** 视频卡的首尾帧/参考图能力（卡片与详情共用这一条，别两处各判一遍）。 */
export function workflowFrameCapability(profile: WorkflowProfile): {
  readonly firstFrame: boolean;
  readonly lastFrame: boolean;
  readonly references: number;
} {
  return {
    firstFrame: profile.mediaSpots.some((spot) => spot.kind === "first-frame"),
    lastFrame: profile.mediaSpots.some((spot) => spot.kind === "last-frame"),
    references: profile.mediaSpots.filter((spot) => spot.kind === "reference").length,
  };
}

export interface WorkflowModelRef {
  /** 模型文件名（与模型包清单的 `file` 对位）。 */
  readonly name: string;
  /** 哪个类把它读进来的（只作「为什么需要它」的一句解释，不上屏字段名）。 */
  readonly nodeType: string;
}

export interface WorkflowParam {
  /** 引擎输入名（给「手动试跑」对位用；**不上屏**）。 */
  readonly key: string;
  /** 这个输入落在哪个节点上（试跑 overrides 的键＝`<nodeId>.<key>`）。 */
  readonly nodeId: string;
  readonly label: string;
  /** 人话现值（上屏用；枚举翻成中文）。 */
  readonly value: string;
  /** 原始值（卡片参数框的起点；提交 overrides 也用它）。 */
  readonly rawValue: string | number | boolean;
}

export interface WorkflowInputNeed {
  readonly kind: "image" | "video" | "audio";
  readonly label: string;
}

export interface WorkflowProfile {
  readonly mediaType: WorkflowMediaType | null;
  readonly models: readonly WorkflowModelRef[];
  readonly params: readonly WorkflowParam[];
  readonly needs: readonly WorkflowInputNeed[];
  /** 图里的素材输入位（首帧/尾帧/参考图/源图…）——卡片上的「首尾帧」标识读它。 */
  readonly mediaSpots: readonly WorkflowMediaSpot[];
}

const MEDIA_TYPE_LABELS: Readonly<Record<WorkflowMediaType, string>> = {
  image: "图片",
  video: "视频",
  audio: "音频",
};

const INPUT_KIND_LABELS: Readonly<Record<"image" | "video" | "audio", string>> = {
  image: "图片素材",
  video: "视频素材",
  audio: "音频素材",
};

/** 预检 issue 的 `media_kind` → 人话（认不出原值返回，不猜）。 */
export function workflowMediaKindLabel(kind: string): string {
  const known = INPUT_KIND_LABELS[kind as "image" | "video" | "audio"];
  return known ?? kind;
}

export function workflowMediaTypeLabel(mediaType: WorkflowMediaType | null): string {
  return mediaType === null ? "未知产出" : MEDIA_TYPE_LABELS[mediaType];
}

/** 输入需求的一句人话（卡片/抽屉共用一句话，别两处各说各的）。 */
export function workflowNeedsText(profile: WorkflowProfile): string {
  const needs = profile.needs.map((need) => need.label);
  if (needs.length === 0) return "只要一段文字提示";
  return needs.join("、");
}

/** 带前缀的一行（没有素材输入时不再说成「要准备 只要一段文字提示」）。 */
export function workflowNeedsLine(profile: WorkflowProfile): string {
  return profile.needs.length === 0 ? workflowNeedsText(profile) : `要准备 ${workflowNeedsText(profile)}`;
}

// ── 纯函数：图 → 画像 ────────────────────────────────────────────────────

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isModelFileName(value: string): boolean {
  const lowered = value.toLowerCase();
  return MODEL_FILE_SUFFIXES.some((suffix) => lowered.endsWith(suffix));
}

/** 提交格式图 → 画像。形状不对 ⇒ `null`（**不猜**：调用方据此说「读不出这条工作流」）。 */
export function deriveWorkflowProfile(graph: unknown): WorkflowProfile | null {
  if (!isRecord(graph)) return null;
  const nodeEntries = Object.entries(graph).filter(([, value]) => isRecord(value));
  if (nodeEntries.length === 0) return null;

  let mediaType: WorkflowMediaType | null = null;
  const models = new Map<string, WorkflowModelRef>();
  const params = new Map<string, WorkflowParam>();
  const needs = new Map<string, WorkflowInputNeed>();
  const mediaSpots = new Map<string, WorkflowMediaSpot>();

  for (const [nodeId, candidate] of nodeEntries) {
    const node = candidate as Record<string, unknown>;
    const classType = node[NODE_KEY_CLASS_TYPE];
    const nodeType = typeof classType === "string" ? classType : "";
    const outputMedia = OUTPUT_NODE_MEDIA_TYPES[nodeType];
    if (outputMedia !== undefined) {
      // 一条工作流可能有多个保存节点（图 + 视频）；**先到的赢**，不合成「混合产出」。
      mediaType ??= outputMedia;
    }
    const inputKind = INPUT_NODE_KINDS[nodeType];
    if (inputKind !== undefined) {
      needs.set(inputKind, { kind: inputKind, label: INPUT_KIND_LABELS[inputKind] });
    }
    if (MEDIA_LOADER_CLASSES.has(nodeType)) {
      const meta = node[NODE_KEY_META];
      const title =
        isRecord(meta) && typeof meta[NODE_KEY_META_TITLE] === "string"
          ? (meta[NODE_KEY_META_TITLE] as string)
          : "";
      const kind = classifyMediaSpot(nodeId, nodeType, title);
      mediaSpots.set(nodeId, { kind, nodeId, label: MEDIA_SPOT_LABELS[kind] });
    }
    const inputs = node[NODE_KEY_INPUTS];
    if (!isRecord(inputs)) continue;
    for (const [key, raw] of Object.entries(inputs)) {
      if (typeof raw !== "string" && typeof raw !== "number" && typeof raw !== "boolean") {
        // 连线（数组）／对象：上游给的，不是给人拧的。
        continue;
      }
      if (typeof raw === "string" && isModelFileName(raw) && raw.trim() !== "") {
        if (!models.has(raw)) models.set(raw, { name: raw, nodeType });
        continue;
      }
      const label = WORKFLOW_PARAM_LABELS[key];
      if (label === undefined || params.has(key)) continue;
      params.set(key, { key, nodeId, label, value: humanizeWorkflowValue(raw), rawValue: raw });
    }
  }

  return {
    mediaType,
    models: [...models.values()],
    params: [...params.values()],
    needs: [...needs.values()],
    mediaSpots: [...mediaSpots.values()],
  };
}

// ── 模型包对位：已装／部分／未装／未纳入清单／不知道 ────────────────────────

export type ModelReadinessState = ModelPackUnitState | "untracked";

export interface ModelInstallState {
  readonly state: ModelReadinessState;
  /** 模型包清单里有没有这一件（没有＝`untracked`，**不冒充缺件**）。 */
  readonly tracked: boolean;
  readonly packId: string | null;
  readonly packLabel: string | null;
  /** 许可（清单没写 ⇒ `null`）。 */
  readonly license: string | null;
  readonly targetSubdir: string | null;
  /** 清单记录的大小（字节）；没记录/未跟踪 ⇒ `null`。 */
  readonly sizeBytes: number | null;
}

export const MODEL_READINESS_LABELS: Readonly<Record<ModelReadinessState, string>> = {
  installed: "已安装",
  partial: "部分已装",
  missing: "未安装",
  unknown: "状态未知",
  untracked: "不在模型包清单",
};

/** 一件模型 → 安装状态。`status === null`（模型包读不到）⇒ 一律 `unknown`，不慌报缺。 */
export function modelInstallState(
  modelName: string,
  status: ModelPackStatus | null,
): ModelInstallState {
  if (status === null) {
    return {
      state: "unknown",
      tracked: false,
      packId: null,
      packLabel: null,
      license: null,
      targetSubdir: null,
      sizeBytes: null,
    };
  }
  for (const pack of status.packs) {
    for (const file of pack.files) {
      if (file.file !== modelName) continue;
      return {
        state: modelPackFileState(file),
        tracked: true,
        packId: pack.id,
        packLabel: pack.label,
        license: file.license,
        targetSubdir: file.targetSubdir,
        sizeBytes: file.sizeBytes,
      };
    }
  }
  return {
    state: "untracked",
    tracked: false,
    packId: null,
    packLabel: null,
    license: null,
    targetSubdir: null,
    sizeBytes: null,
  };
}

export interface ModelReadinessSummary {
  readonly total: number;
  readonly installed: number;
  readonly partial: number;
  readonly missing: number;
  readonly untracked: number;
  readonly unknown: number;
}

/** 一条工作流的模型总账（卡片上一行、抽屉里一句）。 */
export function summarizeModelReadiness(
  models: readonly WorkflowModelRef[],
  status: ModelPackStatus | null,
): ModelReadinessSummary {
  const summary = {
    total: models.length,
    installed: 0,
    partial: 0,
    missing: 0,
    untracked: 0,
    unknown: 0,
  };
  const counts: Record<ModelReadinessState, "installed" | "partial" | "missing" | "untracked" | "unknown"> = {
    installed: "installed",
    partial: "partial",
    missing: "missing",
    untracked: "untracked",
    unknown: "unknown",
  };
  for (const model of models) {
    summary[counts[modelInstallState(model.name, status).state]] += 1;
  }
  return summary;
}
