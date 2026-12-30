/** 卡上「参数 chip」的判据（h3 宽高比；另四条数字参数）。
 *
 * 协调者对齐单：参数 chip ＋ 卡内弹层 ＋ 八条策展参数（不是全量、不是折叠全量；
 * 其中 `duration` 是卡上单独的滑杆，不进这枚 chip）：
 * `h3_t2v` 的 `duration`（卡上单独的滑杆控件，已切 manifest 名）／
 * `aspect_ratio`；
 * `qwen_image_layered` 的 `layers`／`largest_size`；
 * `flashvsr_upscale` 的 `width`／`height`。
 * 枚举只有 `aspect_ratio`；数字参数按同一张表补四条，**枚举逻辑不随数字参数改动**。
 * P-285：`flux3_klein_t2i` 的 `aspect_ratio`／`megapixels` 两条枚举参数
 * （`megapixels` 在节点上是 FLOAT，卡面只出三档固定值；理由见那一节的注释）。
 *
 * ## 这一格的链路（与 `cardDuration.ts` 模块头同一串逐跳，只是键换成 manifest 名）
 *
 * ```
 * 卡 data.params.aspect_ratio = "9:16 (Portrait Widescreen)"   ← 本模块写（值必须是字符串）
 *   → cardGeneration.ts 的 normalizeCardParams                 （字符串直接透传）
 *   → POST /api/generate/video {params:{aspect_ratio:"…"}}
 *   → group_execution.py 的 read_string_record                 （只收字符串，其余静默丢）
 *   → workflow_library.inject：货单声明了 `aspect_ratio` ⇒ 落 `115.aspect_ratio`
 *   → 写进 ResolutionSelector 的 inputs.aspect_ratio
 *   → `115` 的两个输出被 `140:131`（MiniMaxH3ImageToVideo）的 width/height 消费（非死端）
 * ```
 *
 * ## 为什么键用 manifest 名，而不是键约定 `115.aspect_ratio`
 *
 * 协调者对齐单要求「键用 manifest 名」。manifest 名是**稳定的逻辑参数名**：
 * 以后工作流节点 id 变了（重新导出一份 ComfyUI 图就会变），卡上的 `data.params`
 * 不用跟着迁移；落点由货单说了算（`workflow_library.py` 的 `_resolve_landings`：
 * 声明优先、键约定兜底）。同一个落点的旧键约定名（本例是 `115.aspect_ratio`）
 * 在写入时必须清掉——`inject` 按 dict 序先后写同一落点，**后写的静默赢**。
 *
 * ## 为什么取值集来自工作流节点
 *
 * 卡上的 `model_id` 是**工作流 id**（`generationTaskApi.ts` 模块头），不是模型目录的
 * 模型 id。`MiniMax-H3` 目录里的 `aspect_ratio` 是 `adaptive／16:9／4:3／1:1／
 * 3:4／9:16／21:9`（`src/canvas/model_registries.py` 的 `VIDEO_MODELS`）；而这条工作流
 * 的落地节点 `ResolutionSelector` 只认 `.stardust/object_info.json` 里那八档带括号的串
 * （`1:1 (Square)` … `21:9 (Ultrawide)`）。把模型目录的值直接灌进工作流 = 注入一个
 * 节点不认的枚举，是静默错。所以取值集照**节点定义**，卡面标签只剥掉括号里的英文注
 * （`16:9 (Widescreen)` → 卡上显示 `16:9`，注入仍用整串）。
 *
 * ## 卡面缺省为什么取工作流现值（`16:9 (Widescreen)`）
 *
 * 三个候选缺省不是一回事：节点类默认 `1:1 (Square)`、模型目录默认 `adaptive`、
 * 盘上工作流现值 `16:9 (Widescreen)`。卡面是「这条任务将怎么跑」的对应 ⇒ 用户没动过
 * 这一格时，卡上显示的必须等于**工作流文件里那一格**（否则 chip 一出现就撒谎）。
 * 测试单元 4「值与默认值一致」钉的就是这一条。
 *
 * ## 数字参数：范围只在 UI 本地（**历史成因已被 D-08 拆掉**）
 *
 * qwen/flashvsr 的四格是整数输入。卡链把 `data.params` 的值**一律以字符串**送进
 * `read_string_record`；manifest 若声明 `min/max`，
 * `_require_within_bounds` 会拿字符串和数字比 `<` ⇒ `TypeError` ⇒ 整次生成
 * `workflow-unusable`（当时的暗雷 #2）。**D-08 之后后端已改成
 * 数字字符串照数字比较**（`workflow_library._comparison_operand`），这条限制不再成立；
 * 但旧白名单这一批参数**不在本段迁移**，范围/步进仍只活在 `CARD_PARAM_SPECS` 与
 * 控件的 `<input min/max/step>` 上（读与写共用 `canonicalNumberParamValue` 一套标准）。
 * 新 schema 路径的参数范围由适配器产出的 schema 携带（`min`/`max`/`step`）。
 *
 * ## 卡类型闸
 *
 * 任务卡的 `type` 来自工作流 manifest 的 `media_type`（`generationTaskApi.ts`）。
 * `qwen_image_layered` 是图片工作流 ⇒ 只有图片卡能画它的参数；`h3_t2v` /
 * `flashvsr_upscale` 是视频工作流。`CARD_PARAM_MEDIA_TYPES` 与
 * `CARD_PARAM_SPECS` 同键，由 `cardParams.test.ts` 逐项对照守着（防两张表漂开）。
 *
 * ## 已知边界（记录，不在本文件解决）
 *
 * 1. `duration` **已切 manifest 名**（P-285）：`cardDuration.ts` 的
 *    `H3_DURATION_PARAM_KEY = "duration"`，旧键 `140:133.value` 只读回落、写时清零；
 *    控件仍是卡上单独的滑杆（`CardDurationControl`），不进这枚 chip。其余五条策展
 *    参数已全部上卡。
 * 2. `allowed` 在 manifest 与前端各有一份：前端读不到后端货单（运行时没有这条接口，
 *    而 `draftParameters` 是异步的、且对齐单第 10 条明确「不拿 draftParameters 的
 *    value 当卡上值」）。两份一致性由 `cardParams.test.ts` 读盘逐项对照守着。
 * 3. 旧白名单这批参数的范围仍只在本表；**manifest 已能安全声明 `min/max`**
 *    （D-08 修掉了「字符串与数字比 `<` 抛 `TypeError`」，见上面「数字参数」段的
 *    历史说明）。P-461-B 起新参数走 schema 携带边界，旧表等第二段迁移。
 */

import {
  mergeCardParam,
  readNonBlankString,
  readParamsObject,
} from "./cardParamCore";
import {
  SCHEMA_CONTROL_BOOLEAN,
  SCHEMA_CONTROL_ENUM,
  SCHEMA_CONTROL_MEDIA,
  SCHEMA_CONTROL_NUMBER,
  SCHEMA_CONTROL_SEED,
  SCHEMA_CONTROL_TEXT,
  schemaParamIsVisible,
  type ParamSchemaParam,
  type ParamSchemaResolutionDisplay,
  type ParamSchemaView,
} from "./paramSchema";

/** 卡面选项：`value` 是注入工作流的那一格（完全一致），`label` 是卡上给人看的。
 *
 * `disabled`（P-285 起）：值**源上存在、但本地轨未验证**的档（例：flux3 的 4K＝16.0 MP，
 * 节点声明了 max 16.0，但本地轨没有任何 16MP 出片核对）。它仍要画出来——用户得知道
 * 节点有这档、只是这台机器没验过；但它**不是合法值**：`resolveCardParams` 不认它
 * （旧数据/手写值回缺省），控件里它也不可被选中（`isSelectableParamOption` 一套标准）。
 */
export interface CardParamOption {
  readonly value: string;
  readonly label: string;
  readonly disabled?: boolean;
}

/** 所有参数共用的几格（键、旧键、标题、可选解释、缺省）。 */
interface CardParamSpecBase {
  /** manifest 名（`h3_t2v.manifest.json` 等的 `params` 键）。 */
  readonly paramKey: string;
  /** 同一个落点可能被旧键约定写过的名字——写入时一并删掉（暗雷 #2）。 */
  readonly legacyParamKeys: readonly string[];
  /** 卡上那一行的标题。 */
  readonly label: string;
  /** 标题下面的一句人话解释（可选；只在「光看名字看不懂」的参数上给）。
   *
   * Why 放在表里而不是控件里：这是**参数语义**（这个值到底影响什么），不是控件形态；
   * 控件只负责画，换宿主（卡面/对话框）不用各写一句。 */
  readonly hint?: string;
  /** 卡面缺省：**工作流文件现值**（字符串——执行口只收字符串）。 */
  readonly defaultValue: string;
  /** 高级参数（P-319）：只在「详细编辑」页的「高级」折叠里画，且**不进摘要**。
   *
   * Why 不进摘要：摘要的语义是「卡面一瞥能看到的策展参数」；steps/cfg 是调参/排障
   * 才动的格子，塞进摘要会让每张卡的摘要都变长（卡面只展示原有摘要）。 */
  readonly advanced?: boolean;
}

/** 枚举控件（h3 宽高比）。`control` 省略即枚举——条目本身零改动。 */
export interface CardParamOptionSpec extends CardParamSpecBase {
  readonly control?: "option";
  /** 取值集（完全一致；manifest 的 `allowed` 与本表由测试逐项对照）。 */
  readonly options: readonly CardParamOption[];
}

/** 数字控件。边界只在**本表 + UI 本地**，manifest 里不写（暗雷 #2）。 */
export interface CardParamNumberSpec extends CardParamSpecBase {
  readonly control: "number";
  readonly min: number;
  readonly max: number;
  readonly step: number;
  /** 小数输入（P-319，只对 `cfg` 放开）：走 `canonicalDecimalParamValue`。
   *
   * Why 不新开 `control: "decimal"`：`cardParams.test.ts` 里既有用例按
   * 「`control !== "number"` ⇒ 是枚举档（有 `options`）」判档；新增联合分支会让那段
   * 冻结代码编译红。附加字段在同一联合里，语义一样、类型面最小。 */
  readonly allowDecimal?: boolean;
  /** seed 输入（P-319）：**字符串整数**，大数原值（不经 `Number` 丢精度）。
   *
   * 仍标 `control: "number"`（理由同上）；读/写按本字段分派到
   * `canonicalSeedParamValue`。 */
  readonly seed?: boolean;
  /** 每轮随机（P-319）：h3 三条货单顶层 `randomize_seed: true`。
   *
   * 开 ⇒ seed 输入禁用＋不写/不带 seed（让后端 `apply_random_seed` 每轮只抽一次）；
   * 关 ⇒ 可编辑并把具体 seed 完全带进提交体。 */
  readonly randomizeSeed?: boolean;
}

/** 一条策展参数的声明（表按工作流 id 建；表里没有的工作流就没有 chip）。 */
export type CardParamSpec = CardParamOptionSpec | CardParamNumberSpec;

/** 数字参数的边界（UI 本地校验的唯一来源）。 */
export interface CardParamNumberBounds {
  readonly min: number;
  readonly max: number;
  readonly step: number;
}

/** 卡片给这一层的入参：id／type／data 三格（与 `cardDuration` / `cardGeneration` 同形）。 */
export interface CardParamsNode {
  id: string;
  type?: string | null;
  data?: Record<string, unknown> | null;
}

/** 解开之后的一格：值已经归一（合法值或缺省），摘要给 chip 用。 */
interface ResolvedCardParamBase {
  readonly paramKey: string;
  readonly legacyParamKeys: readonly string[];
  readonly label: string;
  readonly hint?: string;
  readonly value: string;
  readonly summary: string;
  /** 高级参数（P-319）：控件收进「高级」折叠、不进摘要。 */
  readonly advanced?: boolean;
  /** seed 输入（P-319）：渲染 seed 行（输入＋随机按钮）。 */
  readonly seed?: boolean;
  /** 每轮随机（P-319）：seed 行换成「每轮随机」开关。 */
  readonly randomizeSeed?: boolean;
}

export interface ResolvedOptionCardParam extends ResolvedCardParamBase {
  readonly control?: "option";
  readonly options: readonly CardParamOption[];
}

export interface ResolvedNumberCardParam extends ResolvedCardParamBase {
  readonly control: "number";
  readonly min: number;
  readonly max: number;
  readonly step: number;
  readonly allowDecimal?: boolean;
}

/** schema 路径的控件族：认不出的 control 归 `unknown`（只读原值展示，不造假控件）。 */
export type SchemaCardParamControl =
  | "enum"
  | "number"
  | "seed"
  | "text"
  | "boolean"
  | "media"
  | "unknown";

/** schema 路径解析出的一格（P-461-B C5）。
 *
 * Why 与旧两型并列而不是改旧型：旧两型是白名单的冻结形状（`options` 必填、
 * `control` 只有 option/number），改它们会连带改旧用例的判档；schema 路径多出的
 * `source` / `schemaControl` / `display` / `verifiedMax` 只在这一型上出现。
 */
export interface ResolvedSchemaCardParam extends ResolvedCardParamBase {
  readonly source: "schema";
  readonly control: SchemaCardParamControl;
  /** 后端下发的 `control`（原值；未知值照存，供只读展示/排障）。 */
  readonly schemaControl: string;
  readonly options?: readonly CardParamOption[];
  readonly min?: number;
  readonly max?: number;
  readonly step?: number;
  readonly integer?: boolean;
  readonly display?: ParamSchemaResolutionDisplay;
  readonly verifiedMax?: number | null;
  readonly unverifiedHint?: string | null;
  readonly unit?: string;
  readonly help?: string;
  readonly required?: boolean;
}

export type ResolvedCardParam =
  | ResolvedOptionCardParam
  | ResolvedNumberCardParam
  | ResolvedSchemaCardParam;

export type CardParams =
  | { state: "not-a-params-card" }
  | { state: "ready"; params: readonly ResolvedCardParam[]; summary: string };

/** 卡上拿到的工作流行（`WorkflowOption` 结构上满足；不反向依赖清单模块）。 */
export interface CardParamWorkflowRow {
  readonly mediaType?: string | null;
  readonly paramSchema?: ParamSchemaView | null;
}

/** chip 摘要的分隔符：协调者对齐单点名用 `｜`，**不用** `·` 中点串。 */
export const PARAM_SUMMARY_SEPARATOR = " ｜ ";

export const H3_ASPECT_RATIO_PARAM_KEY = "aspect_ratio";
export const H3_ASPECT_RATIO_LEGACY_PARAM_KEYS = ["115.aspect_ratio"] as const;
export const H3_ASPECT_RATIO_LABEL = "宽高比";
/** 工作流文件现值（`h3_t2v.json` 的 `115.inputs.aspect_ratio`）。 */
export const H3_ASPECT_RATIO_DEFAULT = "16:9 (Widescreen)";

/** `.stardust/object_info.json` 里 `ResolutionSelector` 的 `options`，完全、同序。
 *
 * Why 一份两处用（`h3_t2v` ＋ `flux3_klein_t2i`）：两张卡的落点都是同一个节点类
 * `ResolutionSelector`（`comfy_extras.nodes_resolution`）——可选值由节点定义说了算，
 * 各写一份 8 档只会多出一次漂开的机会（manifest 只决定「哪张卡有这格」）。 */
const RESOLUTION_SELECTOR_ASPECT_RATIO_VALUES: readonly string[] = [
  "1:1 (Square)",
  "2:3 (Portrait Photo)",
  "3:2 (Photo)",
  "3:4 (Portrait Standard)",
  "4:3 (Standard)",
  "9:16 (Portrait Widescreen)",
  "16:9 (Widescreen)",
  "21:9 (Ultrawide)",
];

/** 卡面标签＝枚举串里比例那一截（`16:9 (Widescreen)` → `16:9`）。 */
function aspectRatioOption(value: string): CardParamOption {
  return { value, label: value.split(" (")[0] };
}

export const H3_ASPECT_RATIO_OPTIONS: readonly CardParamOption[] =
  RESOLUTION_SELECTOR_ASPECT_RATIO_VALUES.map(aspectRatioOption);

// ── qwen_image_layered（layers / largest_size）───────────────────────
//
// 两个落点都是**数字输入**（`EmptyQwenImageLayeredLatentImage` 的 `layers`、
// `ImageScaleToMaxDimension` 的 `largest_size`）。范围照摸底规格；缺省照工作流
// 文件现值。**manifest 不写 min/max**（暗雷 #2）：卡链传字符串，后端拿字符串和
// 数字比 `<` 会抛 `TypeError` ⇒ 整次生成 `workflow-unusable`。边界只在本表 +
// `CardParamsControl` 的 `<input min/max/step>` 上做。
export const QWEN_IMAGE_LAYERED_NUMBER_BOUNDS: CardParamNumberBounds = {
  min: 0,
  max: 16384,
  step: 1,
};

export const QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY = "layers";
export const QWEN_IMAGE_LAYERED_LAYERS_LEGACY_PARAM_KEYS = ["118.layers"] as const;
export const QWEN_IMAGE_LAYERED_LAYERS_LABEL = "图层数";
/** 工作流文件现值（`qwen_image_layered.json` 的 `118.inputs.layers`）。 */
export const QWEN_IMAGE_LAYERED_LAYERS_DEFAULT = "2";

export const QWEN_IMAGE_LAYERED_LARGEST_SIZE_PARAM_KEY = "largest_size";
export const QWEN_IMAGE_LAYERED_LARGEST_SIZE_LEGACY_PARAM_KEYS = ["82.largest_size"] as const;
/** E96-Ⅶ-16：旧词「最长边」看不懂 ⇒ 改叫「长边尺寸」。
 *
 * 这是**同一个值**（工作流 `82.largest_size`），只改用户看见的名字：它设的是
 * 「输出图较长那条边的像素数」，短边由工作流按原图比例算——旧名字没说清
 * 「哪条边」「另一条边怎么办」，用户以为是宽高两个尺寸。 */
export const QWEN_IMAGE_LAYERED_LARGEST_SIZE_LABEL = "长边尺寸";
/** 与标题同一批补的解释（「输出图片较长那条边的像素，短边按原图比例跟着缩放」）。
 *
 * Why 和图层拆分对话框共用一句：两处调的是同一个工作流输入，两个说法就是两个概念。
 * 对话框（`edit/mediaEditOps.ts`）直接引用本常量，不另写一份。 */
export const QWEN_IMAGE_LAYERED_LARGEST_SIZE_HINT =
  "输出图片较长那条边的像素，短边按原图比例跟着缩放。越大越清晰，也越慢、越吃显存。";
/** 工作流文件现值（`qwen_image_layered.json` 的 `82.inputs.largest_size`）。 */
export const QWEN_IMAGE_LAYERED_LARGEST_SIZE_DEFAULT = "640";

// ── flashvsr_upscale（width / height）─────────────────────────────
//
// 落点是 `FlashVSR_SM_KSampler` 的 `width/height`；范围 `128..2048 step 64`
// （缺省 576/1024 都在步进上）。上限 2048 来自成功枪的输出边长（576/1024 经
// `scale=2` ⇒ 1152/2048），单格再大就会让输入面积越过已验证的 32GB 预算。
// 面积闸（宽×高）在提交前做——单看一格 1024×1024 也都"合法"，见
// `FLASHVSR_UPSCALE_INPUT_PIXEL_BUDGET` 的 Why。缺省对齐工作流成功枪
// `576×1024／scale=2`（默认档；`scale` 是同一节点的输入，但卡面
// 策展只暴露 width/height 两格）。同样**不写 manifest min/max**——理由与 qwen
// 那两条相同（暗雷 #2）。
export const FLASHVSR_UPSCALE_NUMBER_BOUNDS: CardParamNumberBounds = {
  min: 128,
  max: 2048,
  step: 64,
};

/** 成功枪的输出像素：`576×1024` 经 `scale=2` ⇒ `1152×2048`（32GB 显存已验证）。
 *
 * Why 是字面量：`1152×2048` 直接来自那一枪的核对（32GB 已验证），不拆成两个
 * 输出宽高常量再派生——这里只有倍率 `FLASHVSR_UPSCALE_SCALE` 与输入缺省由常量
 * 共享。三者的绑定由测试守着（`WIDTH_DEFAULT × HEIGHT_DEFAULT ==
 * INPUT_PIXEL_BUDGET`），任何一方漂开当场红。 */
export const FLASHVSR_UPSCALE_OUTPUT_PIXEL_BUDGET = 1152 * 2048;

/** 工作流 `flashvsr_ksampler` 的放大倍率（成功枪那一枪的 `scale`）。 */
export const FLASHVSR_UPSCALE_SCALE = 2;

/** 输入侧允许的最大像素面积＝输出预算 ÷ scale²（= 589,824，576×1024 正好用满）。
 *
 * Why 按面积而不是只看单格上限：64 步进下 1024×1024 的每一格都合法，面积却是
 * 1,048,576 px——成功枪的 1.78 倍。按 UX 标准（有上限、
 * 不 OOM、大值给提示），提交前要拿宽×高与这一格预算比；闸本身在
 * `cardGeneration.ts` 的 `resolveFlashvsrUpscaleParams`（读这里的两块常量）。 */
export const FLASHVSR_UPSCALE_INPUT_PIXEL_BUDGET =
  FLASHVSR_UPSCALE_OUTPUT_PIXEL_BUDGET /
  (FLASHVSR_UPSCALE_SCALE * FLASHVSR_UPSCALE_SCALE);

export const FLASHVSR_UPSCALE_WIDTH_PARAM_KEY = "width";
export const FLASHVSR_UPSCALE_WIDTH_LEGACY_PARAM_KEYS = ["flashvsr_ksampler.width"] as const;
export const FLASHVSR_UPSCALE_WIDTH_LABEL = "宽度";
/** 工作流文件现值（`flashvsr_upscale.json` 的 `flashvsr_ksampler.inputs.width`）。 */
export const FLASHVSR_UPSCALE_WIDTH_DEFAULT = "576";

export const FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY = "height";
export const FLASHVSR_UPSCALE_HEIGHT_LEGACY_PARAM_KEYS = ["flashvsr_ksampler.height"] as const;
export const FLASHVSR_UPSCALE_HEIGHT_LABEL = "高度";
/** 工作流文件现值（`flashvsr_upscale.json` 的 `flashvsr_ksampler.inputs.height`）。 */
export const FLASHVSR_UPSCALE_HEIGHT_DEFAULT = "1024";

// ── flux3_klein_t2i（P-285：aspect_ratio / megapixels）────────────────────
//
// 两个落点都在 `ResolutionSelector`（`comfy_extras.nodes_resolution`）：宽高比是 8 档
// 枚举，`megapixels` 是 FLOAT（0.1..16.0 step 0.1）。卡面这次只用**枚举控件**表达
// megapixels 的三档（1K/2K/4K），不新开浮点控件。
//
// Why 不复用 `CardParamNumberSpec`：它的标准（`canonicalNumberParamValue`）只收
// 非负十进制整数（`NUMBER_PARAM_PATTERN` ＋ `Number.isSafeInteger`），而这里要的是
// 小数。为了三档固定值把全仓数字参数的校验放宽成小数，会把 qwen/flashvsr 四条整数
// 输入（节点声明 INT）的判据一起改松——三档用枚举表达，值仍是字符串
// （`"1.0"/"4.0"/"16.0"`），语义最少、可验证面最大。
//
// Why 4K 禁用：`object_info` 声明 max 16.0，但本地轨没有任何 16MP 出片的核对记录
// （P-285 任务书：无法验证本地轨可承载就禁用并注明）。禁用档仍画出来——用户要
// 知道节点有这档、只是本机没验过；但它不可选，且 `resolveCardParams` 不认它
// （旧数据/手写值回缺省）。
//
// 类型那一跳（P-285 必核）：卡上值一律字符串 → `group_execution.read_string_record`
// 只收字符串 → `workflow_library.inject` 直接深拷进 `resolution.inputs.megapixels`
// （**本仓零转换**；该 manifest 不写 min/max，故 `_require_within_bounds` 不参与）。
// 上游接得住字符串：本机 ComfyUI 0.34.0（`ea33b154`，
// `D:\software\comfy_ui\ComfyUI\execution.py`）的 `validate_inputs` 对 FLOAT 输入
// 完整做 `if input_type == "FLOAT": val = float(val)`（min/max 检查在强转之后）
// ⇒ 提交体里的 `"4.0"` 到节点里是 4.0。
export const FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY = "aspect_ratio";
export const FLUX3_KLEIN_T2I_ASPECT_RATIO_LEGACY_PARAM_KEYS = ["resolution.aspect_ratio"] as const;
export const FLUX3_KLEIN_T2I_ASPECT_RATIO_LABEL = "宽高比";
/** 工作流文件现值（`flux3_klein_t2i.json` 的 `resolution.inputs.aspect_ratio`）。 */
export const FLUX3_KLEIN_T2I_ASPECT_RATIO_DEFAULT = "16:9 (Widescreen)";

export const FLUX3_KLEIN_T2I_ASPECT_RATIO_OPTIONS: readonly CardParamOption[] =
  RESOLUTION_SELECTOR_ASPECT_RATIO_VALUES.map(aspectRatioOption);

export const FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY = "megapixels";
export const FLUX3_KLEIN_T2I_MEGAPIXELS_LEGACY_PARAM_KEYS = ["resolution.megapixels"] as const;
export const FLUX3_KLEIN_T2I_MEGAPIXELS_LABEL = "清晰度";
/** 工作流文件现值（`flux3_klein_t2i.json` 的 `resolution.inputs.megapixels` ＝ 1.0）。 */
export const FLUX3_KLEIN_T2I_MEGAPIXELS_DEFAULT = "1.0";

/** 三档：1K＝1.0MP／2K＝4.0MP／4K＝16.0MP（边长 ×2 ⇒ 像素 ×4，三档都在 0.1 步进上）。 */
export const FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS: readonly CardParamOption[] = [
  { value: "1.0", label: "1K" },
  { value: "4.0", label: "2K" },
  { value: "16.0", label: "4K（本地轨未验证）", disabled: true },
];

// ── P-319：seed／steps／cfg（B 案）───────────────────────────────
//
// 声明来源（逐条读盘，不从实现反推）：
// - `comfyui-workflows/*.manifest.json` 的 `params.seed`：10 条工作流（h3_lipsync／
//   h3_t2v／h3_r2v／flux3_klein_erase／outpaint／redraw／t2i／qwen_image_layered／
//   flashvsr_upscale／sdxl_inpaint_outpaint）；
// - steps／cfg：只有 `flashvsr_upscale` 与 `qwen_image_layered` 两条货单声明；
// - 缺省值＝各自工作流 JSON 的现值（h3 是 `140:129.inputs.noise_seed`，其余是
//   `sampler`／`3`／`flashvsr_ksampler` 的 `inputs.seed`／`steps`／`cfg`）。
//
// 边界：货单与工作流文件都**没有** min/max。这里只放**防溢出的宽边界**，不是产品
// 档位（待 e1 校准后再收紧）：
// - seed：与后端 `workflow_library.RANDOM_SEED_UPPER_BOUND = 2**53`（randbelow 的开
//   区间上界）同源 ⇒ 显式 seed 取 JS 安全整数上界；比较走十进制字符串，不经 Number；
// - steps：1..10000（整数）；
// - cfg：0..100、步进 0.1（小数标准只对 cfg 放开）。
export const CARD_PARAM_SEED_PARAM_KEY = "seed";
export const CARD_PARAM_SEED_LABEL = "种子";
/** 非 h3 卡上的「随机」按钮文案。 */
export const CARD_PARAM_SEED_RANDOMIZE_LABEL = "随机";
/** h3 卡的「每轮随机」开关文案（开 ⇒ seed 输入禁用、体里不带 seed）。 */
export const CARD_PARAM_SEED_RANDOM_LABEL = "每轮随机";
/** 「高级」折叠的入口文案（steps／cfg）。 */
export const CARD_PARAM_ADVANCED_LABEL = "高级";

export const CARD_PARAM_STEPS_PARAM_KEY = "steps";
export const CARD_PARAM_STEPS_LABEL = "步数";
export const CARD_PARAM_CFG_PARAM_KEY = "cfg";
export const CARD_PARAM_CFG_LABEL = "CFG";

export const CARD_PARAM_SEED_BOUNDS: CardParamNumberBounds = {
  min: 0,
  max: Number.MAX_SAFE_INTEGER,
  step: 1,
};
export const CARD_PARAM_STEPS_BOUNDS: CardParamNumberBounds = {
  min: 1,
  max: 10000,
  step: 1,
};
export const CARD_PARAM_CFG_BOUNDS: CardParamNumberBounds = {
  min: 0,
  max: 100,
  step: 0.1,
};

/** 各工作流的 seed 缺省＝工作流文件现值（逐条实读）。 */
export const H3_SEED_DEFAULT = "0";
export const FLUX3_KLEIN_SEED_DEFAULT = "0";
export const QWEN_IMAGE_LAYERED_SEED_DEFAULT = "331728509923362";
export const FLASHVSR_UPSCALE_SEED_DEFAULT = "1161955395";
export const SDXL_INPAINT_OUTPAINT_SEED_DEFAULT = "0";

export const H3_SEED_LEGACY_PARAM_KEYS = ["140:129.noise_seed"] as const;
export const FLUX3_KLEIN_SEED_LEGACY_PARAM_KEYS = ["sampler.seed"] as const;
export const QWEN_IMAGE_LAYERED_SEED_LEGACY_PARAM_KEYS = ["3.seed"] as const;
export const FLASHVSR_UPSCALE_SEED_LEGACY_PARAM_KEYS = ["flashvsr_ksampler.seed"] as const;
export const SDXL_INPAINT_OUTPAINT_SEED_LEGACY_PARAM_KEYS = ["sampler.seed"] as const;

export const QWEN_IMAGE_LAYERED_STEPS_PARAM_KEY = "steps";
export const QWEN_IMAGE_LAYERED_STEPS_LEGACY_PARAM_KEYS = ["3.steps"] as const;
/** 工作流文件现值（`qwen_image_layered.json` 的 `3.inputs.steps`）。 */
export const QWEN_IMAGE_LAYERED_STEPS_DEFAULT = "20";
export const QWEN_IMAGE_LAYERED_CFG_PARAM_KEY = "cfg";
export const QWEN_IMAGE_LAYERED_CFG_LEGACY_PARAM_KEYS = ["3.cfg"] as const;
/** 工作流文件现值（`qwen_image_layered.json` 的 `3.inputs.cfg`）。 */
export const QWEN_IMAGE_LAYERED_CFG_DEFAULT = "2.5";

export const FLASHVSR_UPSCALE_STEPS_PARAM_KEY = "steps";
export const FLASHVSR_UPSCALE_STEPS_LEGACY_PARAM_KEYS = ["flashvsr_ksampler.steps"] as const;
/** 工作流文件现值（`flashvsr_upscale.json` 的 `flashvsr_ksampler.inputs.steps`）。 */
export const FLASHVSR_UPSCALE_STEPS_DEFAULT = "1";
export const FLASHVSR_UPSCALE_CFG_PARAM_KEY = "cfg";
export const FLASHVSR_UPSCALE_CFG_LEGACY_PARAM_KEYS = ["flashvsr_ksampler.cfg"] as const;
/** 工作流文件现值（`flashvsr_upscale.json` 的 `flashvsr_ksampler.inputs.cfg`）。 */
export const FLASHVSR_UPSCALE_CFG_DEFAULT = "1";

/** 一条 seed 规格（主区、非 advanced；h3 三条带「每轮随机」）。 */
function seedParamSpec(options: {
  defaultValue: string;
  legacyParamKeys: readonly string[];
  randomizeSeed?: boolean;
}): CardParamNumberSpec {
  return {
    paramKey: CARD_PARAM_SEED_PARAM_KEY,
    legacyParamKeys: options.legacyParamKeys,
    label: CARD_PARAM_SEED_LABEL,
    control: "number",
    seed: true,
    ...(options.randomizeSeed === true ? { randomizeSeed: true } : {}),
    ...CARD_PARAM_SEED_BOUNDS,
    defaultValue: options.defaultValue,
  };
}

/** 一条 steps 规格（高级折叠；整数标准）。 */
function stepsParamSpec(
  legacyParamKeys: readonly string[],
  defaultValue: string,
): CardParamNumberSpec {
  return {
    paramKey: CARD_PARAM_STEPS_PARAM_KEY,
    legacyParamKeys,
    label: CARD_PARAM_STEPS_LABEL,
    control: "number",
    advanced: true,
    ...CARD_PARAM_STEPS_BOUNDS,
    defaultValue,
  };
}

/** 一条 cfg 规格（高级折叠；小数标准只在这里放开）。 */
function cfgParamSpec(
  legacyParamKeys: readonly string[],
  defaultValue: string,
): CardParamNumberSpec {
  return {
    paramKey: CARD_PARAM_CFG_PARAM_KEY,
    legacyParamKeys,
    label: CARD_PARAM_CFG_LABEL,
    control: "number",
    advanced: true,
    allowDecimal: true,
    ...CARD_PARAM_CFG_BOUNDS,
    defaultValue,
  };
}

/** 工作流 id → 它能挂在哪种任务卡上（卡类型取自工作流 manifest 的 `media_type`）。
 *
 * Why 单开一张表：`CARD_PARAM_SPECS` 按 model_id 查，`node.type` 却是卡的类型——
 * 只查前者会让「图片卡上贴着 h3_t2v」也画出参数（而那张卡根本发不出去）。两表
 * 同键由 `cardParams.test.ts` 逐项对照守着，防止各自增删后漂开。
 */
export type CardParamMediaType = "image" | "video";

export const CARD_PARAM_MEDIA_TYPES: Readonly<Record<string, CardParamMediaType>> = {
  h3_t2v: "video",
  // ★ 接线批：h3_r2v 的货单声明 `aspect_ratio → 115.aspect_ratio`（与 h3_t2v
  // 同一落点/同一档位），挂同一张表；它没有别的策展参数。
  h3_r2v: "video",
  // ★ P-319：其余 5 条声明 seed 的工作流（卡型取自各自货单的 `media_type`）。
  h3_lipsync: "video",
  qwen_image_layered: "image",
  flashvsr_upscale: "video",
  flux3_klein_t2i: "image",
  flux3_klein_erase: "image",
  flux3_klein_outpaint: "image",
  flux3_klein_redraw: "image",
  sdxl_inpaint_outpaint: "image",
};

/** 工作流 id → 这一卡上的策展参数。**表里没有的，就没有 chip。** */
export const CARD_PARAM_SPECS: Readonly<Record<string, readonly CardParamSpec[]>> = {
  h3_t2v: [
    {
      paramKey: H3_ASPECT_RATIO_PARAM_KEY,
      legacyParamKeys: H3_ASPECT_RATIO_LEGACY_PARAM_KEYS,
      label: H3_ASPECT_RATIO_LABEL,
      options: H3_ASPECT_RATIO_OPTIONS,
      defaultValue: H3_ASPECT_RATIO_DEFAULT,
    },
    // 顺序口径（P-319）：原有参数在前，seed 次之，steps/cfg 最后。
    seedParamSpec({
      defaultValue: H3_SEED_DEFAULT,
      legacyParamKeys: H3_SEED_LEGACY_PARAM_KEYS,
      randomizeSeed: true,
    }),
  ],
  // h3_r2v 与 h3_t2v 同落点/同档位（见 `CARD_PARAM_MEDIA_TYPES` 的注释）。
  h3_r2v: [
    {
      paramKey: H3_ASPECT_RATIO_PARAM_KEY,
      legacyParamKeys: H3_ASPECT_RATIO_LEGACY_PARAM_KEYS,
      label: H3_ASPECT_RATIO_LABEL,
      options: H3_ASPECT_RATIO_OPTIONS,
      defaultValue: H3_ASPECT_RATIO_DEFAULT,
    },
    seedParamSpec({
      defaultValue: H3_SEED_DEFAULT,
      legacyParamKeys: H3_SEED_LEGACY_PARAM_KEYS,
      randomizeSeed: true,
    }),
  ],
  // h3_lipsync 的货单只有 prompt／seed／参考素材，没有宽高比 ⇒ 只有 seed 一格。
  h3_lipsync: [
    seedParamSpec({
      defaultValue: H3_SEED_DEFAULT,
      legacyParamKeys: H3_SEED_LEGACY_PARAM_KEYS,
      randomizeSeed: true,
    }),
  ],
  qwen_image_layered: [
    {
      paramKey: QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY,
      legacyParamKeys: QWEN_IMAGE_LAYERED_LAYERS_LEGACY_PARAM_KEYS,
      label: QWEN_IMAGE_LAYERED_LAYERS_LABEL,
      control: "number",
      ...QWEN_IMAGE_LAYERED_NUMBER_BOUNDS,
      defaultValue: QWEN_IMAGE_LAYERED_LAYERS_DEFAULT,
    },
    {
      paramKey: QWEN_IMAGE_LAYERED_LARGEST_SIZE_PARAM_KEY,
      legacyParamKeys: QWEN_IMAGE_LAYERED_LARGEST_SIZE_LEGACY_PARAM_KEYS,
      label: QWEN_IMAGE_LAYERED_LARGEST_SIZE_LABEL,
      hint: QWEN_IMAGE_LAYERED_LARGEST_SIZE_HINT,
      control: "number",
      ...QWEN_IMAGE_LAYERED_NUMBER_BOUNDS,
      defaultValue: QWEN_IMAGE_LAYERED_LARGEST_SIZE_DEFAULT,
    },
    seedParamSpec({
      defaultValue: QWEN_IMAGE_LAYERED_SEED_DEFAULT,
      legacyParamKeys: QWEN_IMAGE_LAYERED_SEED_LEGACY_PARAM_KEYS,
    }),
    stepsParamSpec(QWEN_IMAGE_LAYERED_STEPS_LEGACY_PARAM_KEYS, QWEN_IMAGE_LAYERED_STEPS_DEFAULT),
    cfgParamSpec(QWEN_IMAGE_LAYERED_CFG_LEGACY_PARAM_KEYS, QWEN_IMAGE_LAYERED_CFG_DEFAULT),
  ],
  flashvsr_upscale: [
    {
      paramKey: FLASHVSR_UPSCALE_WIDTH_PARAM_KEY,
      legacyParamKeys: FLASHVSR_UPSCALE_WIDTH_LEGACY_PARAM_KEYS,
      label: FLASHVSR_UPSCALE_WIDTH_LABEL,
      control: "number",
      ...FLASHVSR_UPSCALE_NUMBER_BOUNDS,
      defaultValue: FLASHVSR_UPSCALE_WIDTH_DEFAULT,
    },
    {
      paramKey: FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY,
      legacyParamKeys: FLASHVSR_UPSCALE_HEIGHT_LEGACY_PARAM_KEYS,
      label: FLASHVSR_UPSCALE_HEIGHT_LABEL,
      control: "number",
      ...FLASHVSR_UPSCALE_NUMBER_BOUNDS,
      defaultValue: FLASHVSR_UPSCALE_HEIGHT_DEFAULT,
    },
    seedParamSpec({
      defaultValue: FLASHVSR_UPSCALE_SEED_DEFAULT,
      legacyParamKeys: FLASHVSR_UPSCALE_SEED_LEGACY_PARAM_KEYS,
    }),
    stepsParamSpec(FLASHVSR_UPSCALE_STEPS_LEGACY_PARAM_KEYS, FLASHVSR_UPSCALE_STEPS_DEFAULT),
    cfgParamSpec(FLASHVSR_UPSCALE_CFG_LEGACY_PARAM_KEYS, FLASHVSR_UPSCALE_CFG_DEFAULT),
  ],
  flux3_klein_t2i: [
    {
      paramKey: FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY,
      legacyParamKeys: FLUX3_KLEIN_T2I_ASPECT_RATIO_LEGACY_PARAM_KEYS,
      label: FLUX3_KLEIN_T2I_ASPECT_RATIO_LABEL,
      options: FLUX3_KLEIN_T2I_ASPECT_RATIO_OPTIONS,
      defaultValue: FLUX3_KLEIN_T2I_ASPECT_RATIO_DEFAULT,
    },
    {
      paramKey: FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY,
      legacyParamKeys: FLUX3_KLEIN_T2I_MEGAPIXELS_LEGACY_PARAM_KEYS,
      label: FLUX3_KLEIN_T2I_MEGAPIXELS_LABEL,
      options: FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS,
      defaultValue: FLUX3_KLEIN_T2I_MEGAPIXELS_DEFAULT,
    },
    seedParamSpec({
      defaultValue: FLUX3_KLEIN_SEED_DEFAULT,
      legacyParamKeys: FLUX3_KLEIN_SEED_LEGACY_PARAM_KEYS,
    }),
  ],
  // 三条 flux3 编辑工作流的货单只声明 seed（没有宽高比/清晰度这些卡面策展参数）。
  flux3_klein_erase: [
    seedParamSpec({
      defaultValue: FLUX3_KLEIN_SEED_DEFAULT,
      legacyParamKeys: FLUX3_KLEIN_SEED_LEGACY_PARAM_KEYS,
    }),
  ],
  flux3_klein_outpaint: [
    seedParamSpec({
      defaultValue: FLUX3_KLEIN_SEED_DEFAULT,
      legacyParamKeys: FLUX3_KLEIN_SEED_LEGACY_PARAM_KEYS,
    }),
  ],
  flux3_klein_redraw: [
    seedParamSpec({
      defaultValue: FLUX3_KLEIN_SEED_DEFAULT,
      legacyParamKeys: FLUX3_KLEIN_SEED_LEGACY_PARAM_KEYS,
    }),
  ],
  sdxl_inpaint_outpaint: [
    seedParamSpec({
      defaultValue: SDXL_INPAINT_OUTPAINT_SEED_DEFAULT,
      legacyParamKeys: SDXL_INPAINT_OUTPAINT_SEED_LEGACY_PARAM_KEYS,
    }),
  ],
};

/** 只收非负十进制整数串（卡上数字参数的唯一形状）。 */
const NUMBER_PARAM_PATTERN = /^\d+$/;

/** seed 的十进制数字串（**不转 Number**——大数会丢精度）。 */
const SEED_DIGITS_PATTERN = /^\d+$/;

/** cfg 的十进制小数串：不接受指数/负号/多小数点。 */
const DECIMAL_PARAM_PATTERN = /^\d+(?:\.\d+)?$/;

/** 数字参数值 → 规范十进制字符串；坏值（越界 / 小数 / 负数 / 非数）回 `null`。
 *
 * 读（`resolveNumberParam`）与写（`CardParamsControl`）共用这一套标准：
 * 两处各写一份就会出现「卡上显示 5、写下去却是 5.0」这类两边各自看着都对的组合。
 *
 * Why 步进锚点是 `min`：HTML `<input type="number" step>` 的约束就是按 min 起算；
 * `width/height` 的 `128..2048 step 64` 里 576 合法（(576-128)/64=7）。
 */
export function canonicalNumberParamValue(
  raw: unknown,
  bounds: CardParamNumberBounds,
): string | null {
  // 防御：坏表（step <= 0 / min > max）不放开所有值，直接判坏。
  if (bounds.step <= 0 || bounds.min > bounds.max) return null;

  const parsed = parseIntegerValue(raw);
  if (parsed === null) return null;
  if (parsed < bounds.min || parsed > bounds.max) return null;
  if ((parsed - bounds.min) % bounds.step !== 0) return null;
  return String(parsed);
}

function parseIntegerValue(raw: unknown): number | null {
  if (typeof raw === "number") {
    return Number.isSafeInteger(raw) ? raw : null;
  }
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!NUMBER_PARAM_PATTERN.test(trimmed)) return null;
  const parsed = Number(trimmed);
  return Number.isSafeInteger(parsed) ? parsed : null;
}

/** seed 值 → 规范化十进制串；坏值（负数 / 非整数 / 越界 / 非数）回 `null`。
 *
 * Why 全程按字符串比大小：seed 合法上界是 JS 安全整数上界（与后端
 * `RANDOM_SEED_UPPER_BOUND = 2**53` 同源），16 位以上走 `Number` 会悄悄改数字——
 * 用户输入必须**完全进去、完全回来**（P-319 C1）。
 */
export function canonicalSeedParamValue(
  raw: unknown,
  bounds: CardParamNumberBounds,
): string | null {
  // 防御：seed 只接受步进 1 的整数表；坏表不放开所有值。
  if (bounds.step !== 1 || bounds.min > bounds.max) return null;
  const digits = readSeedDigits(raw);
  if (digits === null) return null;
  const normalized = digits.replace(/^0+(?=\d)/, "");
  if (compareDigits(normalized, String(bounds.min)) < 0) return null;
  if (compareDigits(normalized, String(bounds.max)) > 0) return null;
  return normalized;
}

function readSeedDigits(raw: unknown): string | null {
  if (typeof raw === "number") {
    // 旧数据可能是 number；只有安全整数才认（更大的数已经在 Number 里失真）。
    if (!Number.isSafeInteger(raw) || raw < 0) return null;
    return String(raw);
  }
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  return SEED_DIGITS_PATTERN.test(trimmed) ? trimmed : null;
}

/** 两个非负十进制整数串比大小（长度优先，再字典序；调用方已去前导零）。 */
function compareDigits(left: string, right: string): number {
  if (left.length !== right.length) return left.length < right.length ? -1 : 1;
  if (left === right) return 0;
  return left < right ? -1 : 1;
}

/** cfg 值 → 规范化小数字符串；坏值（越界 / 不在步进上 / 非数）回 `null`。
 *
 * 小数标准**只给 cfg**（spec 的 `allowDecimal`）：qwen 的常见值 7.5 走不了只收整数的
 * `canonicalNumberParamValue`；steps/宽高/图层数仍走整数那套标准。
 *
 * 步进锚点同整数标准（`min`）；按 step 的小数位归一后去尾零（"7.50" → "7.5"），
 * 卡链只收字符串。
 */
export function canonicalDecimalParamValue(
  raw: unknown,
  bounds: CardParamNumberBounds,
): string | null {
  if (bounds.step <= 0 || bounds.min > bounds.max) return null;
  let text: string | null;
  if (typeof raw === "number") {
    text = Number.isFinite(raw) ? String(raw) : null;
  } else if (typeof raw === "string") {
    text = raw.trim();
  } else {
    text = null;
  }
  if (text === null || !DECIMAL_PARAM_PATTERN.test(text)) return null;
  const parsed = Number(text);
  if (!Number.isFinite(parsed) || parsed < bounds.min || parsed > bounds.max) return null;
  const steps = (parsed - bounds.min) / bounds.step;
  if (Math.abs(steps - Math.round(steps)) > 1e-9) return null;
  const precision = decimalPlaces(bounds.step);
  return String(Number(parsed.toFixed(precision)));
}

function decimalPlaces(step: number): number {
  const text = String(step);
  const dotIndex = text.indexOf(".");
  return dotIndex === -1 ? 0 : text.length - dotIndex - 1;
}

// ── P-461-B：schema 数字标准 / 派生分辨率──────────────────────
//
// 与白名单数字标准的区别（e1 口径）：
// - **step 只作控件粒度**，不是值网格：0.92 / 2.07 直接可写；
// - 值只校验 `min`/`max` 与 `integer`（后端执行边界同一条）；
// - 派生分辨率的公式**只在本文件**（节点真公式：`total = megapixels*1024*1024`、
//   `scale = sqrt(total/(w*h))`、宽高分别 `round(x/multiple)*multiple`，Python
//   `round` 半分到偶）。组件只拿 `display.multiple` 调它，不写第二份公式。

/** 卡上 schema 数字参数的唯一形状：十进制整数/小数（不收指数、负号按 min 决定）。 */
const SCHEMA_DECIMAL_PATTERN = /^-?\d+(?:\.\d+)?$/;

/** 派生分辨率需要的边界（`ParamSchemaParam` 结构上满足）。 */
export interface SchemaNumberBounds {
  readonly min: number | null;
  readonly max: number | null;
  readonly integer: boolean;
}

/** schema 数字值 → 规范十进制串；坏值（越界 / 非数 / 非整数要求）回 `null`。
 *
 * **不按 step 取整**：`step` 是控件粒度，值只受 min/max/integer 约束。
 */
export function canonicalSchemaNumberParamValue(
  raw: unknown,
  bounds: SchemaNumberBounds,
): string | null {
  let text: string | null;
  if (typeof raw === "number") {
    text = Number.isFinite(raw) ? String(raw) : null;
  } else if (typeof raw === "string") {
    text = raw.trim();
  } else {
    text = null;
  }
  if (text === null || !SCHEMA_DECIMAL_PATTERN.test(text)) return null;
  const parsed = Number(text);
  if (!Number.isFinite(parsed)) return null;
  if (bounds.min !== null && parsed < bounds.min) return null;
  if (bounds.max !== null && parsed > bounds.max) return null;
  if (bounds.integer && !Number.isInteger(parsed)) return null;
  // `String(0.40)` → "0.4"；用户输入的 0.92/2.07 完全保留。
  return String(parsed);
}

/** schema seed 值 → 十进制整数字符串（大数不经 Number 丢精度）。 */
export function canonicalSchemaSeedParamValue(
  raw: unknown,
  bounds: Pick<SchemaNumberBounds, "min" | "max">,
): string | null {
  return canonicalSeedParamValue(raw, {
    min: bounds.min ?? 0,
    max: bounds.max ?? Number.MAX_SAFE_INTEGER,
    step: 1,
  });
}

/** Python `round` 的半分到偶（2.5→2、3.5→4；负数同理）。 */
export function roundHalfToEven(value: number): number {
  if (!Number.isFinite(value)) return Number.NaN;
  const floor = Math.floor(value);
  const fraction = value - floor;
  if (fraction < 0.5) return floor;
  if (fraction > 0.5) return floor + 1;
  return floor % 2 === 0 ? floor : floor + 1;
}

export interface DerivedResolutionSize {
  readonly width: number;
  readonly height: number;
}

/** 宽高比枚举串里比例那一截：`16:9 (Widescreen)` / 云端 `16:9` 都认。 */
const RATIO_PATTERN = /^(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)$/;

/**
 * 按节点真公式派生输出分辨率（**唯一一份公式**，见本段 Why）。
 *
 * `aspectRatio` 用枚举原值（可带括号注）；`multiple` 必须由调用方从 schema 的
 * `display.multiple` 传入——组件写死 32 会让第二个模型/另一条工作流显示错数。
 */
export function deriveResolutionSize(
  aspectRatio: string,
  megapixels: number,
  multiple: number,
): DerivedResolutionSize | null {
  if (!Number.isFinite(megapixels) || megapixels <= 0) return null;
  if (!Number.isFinite(multiple) || multiple <= 0) return null;
  const ratioPart = (aspectRatio.split(" (")[0] ?? "").trim();
  const match = RATIO_PATTERN.exec(ratioPart);
  if (match === null) return null;
  const ratioWidth = Number(match[1]);
  const ratioHeight = Number(match[2]);
  if (!(ratioWidth > 0) || !(ratioHeight > 0)) return null;
  const totalPixels = megapixels * 1024 * 1024;
  const scale = Math.sqrt(totalPixels / (ratioWidth * ratioHeight));
  const width = roundHalfToEven((ratioWidth * scale) / multiple) * multiple;
  const height = roundHalfToEven((ratioHeight * scale) / multiple) * multiple;
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) {
    return null;
  }
  return { width, height };
}

/** 这一格是不是“有参数区”的候选（卡型 ＋ model_id）——**不看白名单**。
 *
 * Why 单开：loading 态要在 schema 行到达前画出骨架，而那时白名单可能压根没有
 * 这张卡（白名单移除验收）；判据只能是卡型与工作流 id 两格。
 */
export function isCardParamsCandidate(node: CardParamsNode): boolean {
  if (node.type !== "image" && node.type !== "video") return false;
  return readNonBlankString(node.data?.model_id) !== null;
}

/** media 控件只读展示：字符串按原值；多值（schema 允许非空字符串数组）逗号拼接。 */
function schemaMediaDisplayValue(value: unknown): string {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) {
    return value.filter((item): item is string => typeof item === "string").join(", ");
  }
  return "";
}

/** schema 一格的当前值（字符串；坏值回缺省）。 */
function resolveSchemaParamValue(param: ParamSchemaParam, raw: unknown): string {
  switch (param.control) {
    case SCHEMA_CONTROL_ENUM: {
      if (typeof raw === "string") {
        const option = param.options?.find((candidate) => candidate.value === raw);
        if (option !== undefined && !option.disabled) return raw;
      }
      return typeof param.default === "string" ? param.default : "";
    }
    case SCHEMA_CONTROL_NUMBER:
      return canonicalSchemaNumberParamValue(raw, param) ?? String(param.default);
    case SCHEMA_CONTROL_SEED:
      return canonicalSchemaSeedParamValue(raw, param) ?? String(param.default);
    case SCHEMA_CONTROL_BOOLEAN:
      return typeof raw === "boolean" ? String(raw) : String(param.default === true);
    case SCHEMA_CONTROL_TEXT:
      return typeof raw === "string" ? raw : typeof param.default === "string" ? param.default : "";
    case SCHEMA_CONTROL_MEDIA:
      return schemaMediaDisplayValue(raw) || schemaMediaDisplayValue(param.default);
    default:
      if (typeof raw === "string") return raw;
      if (typeof raw === "number" || typeof raw === "boolean") return String(raw);
      if (typeof param.default === "string") return param.default;
      if (typeof param.default === "number" || typeof param.default === "boolean") {
        return String(param.default);
      }
      return "";
  }
}

/** 摘要用的一格值：枚举取选项标签，其余取规范值。 */
function schemaParamSummary(param: ParamSchemaParam, value: string): string {
  if (param.control !== SCHEMA_CONTROL_ENUM) return value;
  return param.options?.find((option) => option.value === value)?.label ?? value;
}

function schemaControlKind(control: string): SchemaCardParamControl {
  switch (control) {
    case SCHEMA_CONTROL_ENUM:
      return "enum";
    case SCHEMA_CONTROL_NUMBER:
      return "number";
    case SCHEMA_CONTROL_SEED:
      return "seed";
    case SCHEMA_CONTROL_TEXT:
      return "text";
    case SCHEMA_CONTROL_BOOLEAN:
      return "boolean";
    case SCHEMA_CONTROL_MEDIA:
      return "media";
    default:
      return "unknown";
  }
}

function toResolvedSchemaParam(
  paramKey: string,
  param: ParamSchemaParam,
  value: string,
): ResolvedSchemaCardParam {
  const base = {
    paramKey,
    legacyParamKeys: [] as readonly string[],
    label: param.label,
    ...(param.help === "" ? {} : { hint: param.help }),
    ...(param.advanced ? { advanced: true } : {}),
    ...(param.required ? { required: true } : {}),
    ...(param.unit === "" ? {} : { unit: param.unit }),
    ...(param.randomizePerRun ? { randomizeSeed: true } : {}),
    source: "schema" as const,
    schemaControl: param.control,
    value,
    summary: schemaParamSummary(param, value),
  };
  const control = schemaControlKind(param.control);
  if (control === "enum") {
    return {
      ...base,
      control,
      options: (param.options ?? []).map((option) => ({
        value: option.value,
        label: option.label,
        ...(option.disabled ? { disabled: true } : {}),
      })),
    };
  }
  if (control === "number" || control === "seed") {
    return {
      ...base,
      control,
      ...(control === "seed" ? { seed: true } : {}),
      min: param.min ?? 0,
      max: param.max ?? 0,
      step: param.step ?? 1,
      integer: param.integer,
      ...(param.display === null ? {} : { display: param.display }),
      verifiedMax: param.verifiedMax,
      unverifiedHint: param.unverifiedHint,
    };
  }
  return { ...base, control };
}

/** schema 路径：排序、可见性过滤、摘要；**不读白名单**。 */
function resolveSchemaCardParams(node: CardParamsNode, schema: ParamSchemaView): CardParams {
  const stored = readParamsObject(node.data?.params);
  const entries = Object.entries(schema.params).sort(
    ([leftName, left], [rightName, right]) =>
      left.order - right.order || leftName.localeCompare(rightName),
  );
  // 空信封（`params:{}`）不画空参数区：没有参数就没有“这一张卡有参数面”这回事。
  if (entries.length === 0) return NOT_A_PARAMS_CARD;
  const values = new Map<string, string>();
  for (const [name, param] of entries) {
    values.set(name, resolveSchemaParamValue(param, stored[name]));
  }
  const params: ResolvedSchemaCardParam[] = [];
  for (const [name, param] of entries) {
    if (!schemaParamIsVisible(param, values)) continue;
    params.push(toResolvedSchemaParam(name, param, values.get(name) ?? ""));
  }
  // `visibleWhen` 把全部参数都隐藏 ⇒ 与空 schema 同一下场：不是参数卡（不画空区、
  // 不出空摘要）。注意这只影响**界面**；data.params 的已存值仍按原值提交。
  if (params.length === 0) return NOT_A_PARAMS_CARD;
  // 摘要口径与旧表一致：只收主区参数；seed 与「高级」不进摘要（media 槽也不进，
  // 它是素材指针不是卡面可读的值）。
  const summaryParams = params.filter(
    (param) =>
      param.advanced !== true && param.control !== "seed" && param.control !== "media",
  );
  return {
    state: "ready",
    params,
    summary: summaryParams.map((param) => param.summary).join(PARAM_SUMMARY_SEPARATOR),
  };
}

const NOT_A_PARAMS_CARD: CardParams = { state: "not-a-params-card" };

function isNumberParamSpec(spec: CardParamSpec): spec is CardParamNumberSpec {
  return spec.control === "number";
}

/** 这一格取值集里，`value` 是不是一个**可选**档（存在且未被 `disabled` 禁用）。
 *
 * Why 单独一套标准：读（`resolveOptionParam`）与写（`CardParamsControl`）都要判
 * 「禁用档不算合法值」——两处各写一遍就会出现「卡上显示 1K、写下去却是 16.0」
 * 这种两边各自看着都对的组合（禁用档的来历见 `CardParamOption.disabled`）。
 */
export function isSelectableParamOption(
  options: readonly CardParamOption[],
  value: string,
): boolean {
  return options.some((option) => option.value === value && option.disabled !== true);
}

/** 读一格枚举：可选值按原值、坏值/禁用档/缺省回缺省；摘要取选项标签。 */
function resolveOptionParam(
  spec: CardParamOptionSpec,
  stored: Record<string, unknown>,
): ResolvedOptionCardParam {
  const raw = stored[spec.paramKey];
  const value =
    typeof raw === "string" && isSelectableParamOption(spec.options, raw)
      ? raw
      : spec.defaultValue;
  const option = spec.options.find((candidate) => candidate.value === value);
  return {
    paramKey: spec.paramKey,
    legacyParamKeys: spec.legacyParamKeys,
    label: spec.label,
    ...(spec.hint === undefined ? {} : { hint: spec.hint }),
    ...(spec.advanced === undefined ? {} : { advanced: spec.advanced }),
    options: spec.options,
    value,
    // 缺省保证在取值集里（表是死数据）；这里仍留兜底，坏表时显示原值而不是空白。
    summary: option?.label ?? value,
  };
}

/** 一格数字参数的公共形状（值已归一；三套标准共用）。 */
function resolvedNumberParam(
  spec: CardParamNumberSpec,
  value: string,
): ResolvedNumberCardParam {
  return {
    paramKey: spec.paramKey,
    legacyParamKeys: spec.legacyParamKeys,
    label: spec.label,
    ...(spec.hint === undefined ? {} : { hint: spec.hint }),
    ...(spec.advanced === undefined ? {} : { advanced: spec.advanced }),
    ...(spec.seed === true ? { seed: true } : {}),
    ...(spec.randomizeSeed === true ? { randomizeSeed: true } : {}),
    ...(spec.allowDecimal === true ? { allowDecimal: true } : {}),
    control: "number",
    min: spec.min,
    max: spec.max,
    step: spec.step,
    value,
    summary: value,
  };
}

/** 读一格：按控件类型分派（枚举 / 整数 / seed 字符串 / cfg 小数各一套标准）。 */
function resolveParam(
  spec: CardParamSpec,
  stored: Record<string, unknown>,
): ResolvedCardParam {
  if (!isNumberParamSpec(spec)) return resolveOptionParam(spec, stored);
  const raw = stored[spec.paramKey];
  if (spec.seed === true) {
    return resolvedNumberParam(
      spec,
      canonicalSeedParamValue(raw, spec) ?? spec.defaultValue,
    );
  }
  if (spec.allowDecimal === true) {
    return resolvedNumberParam(
      spec,
      canonicalDecimalParamValue(raw, spec) ?? spec.defaultValue,
    );
  }
  return resolvedNumberParam(
    spec,
    canonicalNumberParamValue(raw, spec) ?? spec.defaultValue,
  );
}

/**
 * 这张卡现在有没有参数 chip、每一格当前是什么值。**判据只有这一份**
 * （卡片画不画、chip 摘要、弹层里的当前值三处共用）。
 *
 * 四个「不是这一格」的格（都不猜、都不画控件）：
 * 1. 不是图片/视频卡（音频/文件/文本各支都没有这张表）；
 * 2. `model_id` 全空白／非字符串（与建卡那套标准同款：全空白不算有值）；
 * 3. `model_id` 不在 `CARD_PARAM_SPECS` 里（落点只对表内工作流成立）；
 * 4. 工作流声明的 `media_type` 与卡类型对不上（图片卡贴 h3_t2v 这类发不出去的组合）。
 *
 * 卡上那一格的**坏值**（枚举不在取值集 / 数字越界非整数 / 不是字符串）一律归一成
 * **缺省**：执行口只认字符串，送一个节点不认的枚举或越界值，云端那次生成是什么样
 * 没人知道。
 */
export function resolveCardParams(
  node: CardParamsNode,
  workflow?: CardParamWorkflowRow | null,
): CardParams {
  if (node.type !== "image" && node.type !== "video") return NOT_A_PARAMS_CARD;
  const modelId = readNonBlankString(node.data?.model_id);
  if (modelId === null) return NOT_A_PARAMS_CARD;

  // ★ P-461-B：schema 优先。命中时**不合并旧表**（两套判据并存只会重复出键；
  // 旧表只在 schema 不可用/请求失败时兜底）。schema 行没声明 mediaType 时按
  // 卡型放行——schema 自足，不再要求白名单记录。
  const schema = workflow?.paramSchema;
  if (schema !== undefined && schema !== null) {
    const declaredMediaType = workflow?.mediaType;
    if (typeof declaredMediaType === "string" && declaredMediaType !== node.type) {
      return NOT_A_PARAMS_CARD;
    }
    return resolveSchemaCardParams(node, schema);
  }

  const mediaType = CARD_PARAM_MEDIA_TYPES[modelId];
  const specs = CARD_PARAM_SPECS[modelId];
  if (mediaType === undefined || mediaType !== node.type || specs === undefined) {
    return NOT_A_PARAMS_CARD;
  }

  const stored = readParamsObject(node.data?.params);
  const params = specs.map((spec) => resolveParam(spec, stored));
  // ★ P-319 摘要口径：只收原有主区参数；seed 与 advanced（steps/cfg）不进摘要。
  // 卡面只展示原有摘要，不新增控件、不扩摘要。
  const summaryParams = params.filter(
    (param) => param.seed !== true && param.advanced !== true,
  );
  return {
    state: "ready",
    params,
    summary: summaryParams.map((param) => param.summary).join(PARAM_SUMMARY_SEPARATOR),
  };
}

// 写回那一口与 `cardDuration` 共用同一份（合并 / 空串删键 / 旧键清零三条闸）。
export { mergeCardParam };
