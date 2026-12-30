/** 卡上「按状态选模型」的两张表与过滤判据。
 *
 * 图片卡（空白卡＋已放图的卡）都要有选模型／参数／生成数量／
 * 生成钮；**按模型真实能力来，没有的口不画**。方案已定案（本文件照案实现，不重新选型）：
 *
 * - **t2i（空白卡可列）**：仅 `flux3_klein_t2i`——它的货单 `params` **无** `source`
 *   （不吃源素材）、`media_type: "image"`；视频行预置 `h3_t2v`（`media_type: "video"`、
 *   同样无 `source`；它的 `image_paths` 是**可选**首/尾帧图口，声明了 `index` 落点，
 *   不传时注入侧摘线不写值——空白卡 t2v 正是这条语义）。
 * - **i2i（已放图的卡可列）**：`qwen_image_edit`——货单声明 `source`（落点
 *   `load_source.image`）＋ `image_paths`（同落点）。注入链五跳逐条核实过：
 *   ① `resolveCardGeneration` 对图片卡也写提交体 `image_paths`
 *  （`generation/cardGeneration.ts`——参考图那格不设媒种闸）；
 *   ② 图片 DTO 十二格收 `image_paths`（`src/server/routers/generation.py`
 *   的 `IMAGE_FIELD_CHECKS`）；
 *   ③ 引擎 `_reference_params` 上传工作区文件、**单件解包成字符串**
 *  （`src/engines/comfyui_engine.py`——docstring 点名 `load_source.image` 是单值落点，
 *   多件不解包、响亮失败）；
 *   ④ `workflow_library.inject` 按货单声明落 `load_source.image`
 *  （`src/engines/workflow_library.py` 的 `inject`）；
 *   ⑤ `load_source`（`LoadImage`）的输出被 `qwen_image_edit.json` 的 `image_scale`
 *  （`FluxKontextImageScale`）消费——非死端。
 * - 其余带 `source` 的是**编辑族**（擦除/扩图/重绘/去背/图层拆分等，走卡上编辑钮，
 *   请求体不带 `model_id`、工作流绑定在后端 `media_edit.py` 那侧）——不进这两张表。
 *   它们与 `qwen_image_edit` 在货单形状上**分不开**，i2i 的反向逐项对照因此带一张显式
 *   豁免表（见 `standaloneWorkflows.test.ts` 的 `EDIT_FAMILY_EXCLUSIONS`）。
 *
 * ## 明确不做（模型没有这个口，不画假口）
 *
 * 画质档、背景档（货单无对应参数）；生成数量 ×N 已定为
 * 单张生成，本组件与生成链都不再有 N 入口。音频行两边恒空：音频没有直跑口
 * （`generation/cardGeneration.ts` 的 `AUDIO_NO_PORT_REASON`）。
 *
 * ## 为什么表单开一个模块
 *
 * 「哪张卡能列谁」是**一份判据**：控件（`nodes/CardModelSelect.tsx`）拿它过滤清单，
 * 下一批接线（`MediaNode`）也要拿它定缺省——两处各写一份就会出现"菜单里列得出、
 * 发出去却跑不通"这种两边各自看起来都对的组合（同 `cardParams.resolveCardParams`
 * 与 `generationTaskNodeTypeForMediaType` 的 Why）。表与盘的一致性由
 * `standaloneWorkflows.test.ts` 读盘逐项对照守着（双向：漏挂 ⇒ 红，挂错 ⇒ 红）。
 *
 * ## 组件选型（追加令：看过 ReUI / Magic UI 两个 registry）
 *
 * `npx shadcn search` 只读看全：ReUI 的 ui 件里没有朴素 select/combobox（它家
 * select 是 shadcn 基底组合；`autocomplete` 是输入框形态、还拖 `@base-ui/react`
 * 新依赖，且 portal 浮层与卡内浮层既有做法相抵——`CardParamsControl` 模块头：
 * 卡上这类参数面板**不做 portal**）；Magic UI 全是动效/装饰件（shimmer-button、
 * border-beam 等），没有表单控件。**结论＝照旧用现有 shadcn 素坯**（卡上控件皮照
 * `CardParamsControl`），零新增依赖。
 */

import type { MediaKind } from "../upload/mediaKinds";
import type { WorkflowOption } from "./generationTaskApi";

/** 空白卡（没有源素材）可列的工作流，按媒种分行。**行内 id 必须真实存在**——
 * 卡上的 `model_id` 就是工作流 id（`generationTaskApi.ts` 模块头），挂一条盘上
 * 没有的 id 等于造一张跑不动的卡。一致性由 `standaloneWorkflows.test.ts` 守着。
 *
 * ★ 接线口径：「`h3_r2v` 挂进视频卡的模型表，和 `h3_t2v`
 * 同表」——它是**全能参考生视频**（货单 `comfyui-workflows/h3_r2v.manifest.json`，
 * `media_type: "video"`、无 `source`、`image_paths.spots` 三格 `load_ref_1/2/3`）。
 * 空白卡也能选它（不填参考图＝退化的文生视频），所以和 h3_t2v 同属 t2i 行；
 * 它的三个参考图槽由 `canvas/cardImageSpots.ts` 的对应表按同一份货单画。 */
export const CARD_T2I_WORKFLOWS: Readonly<Record<MediaKind, readonly string[]>> = {
  image: ["flux3_klein_t2i"],
  video: ["h3_t2v", "h3_r2v"],
  audio: [],
};

/** 已放图的卡可列的工作流（吃 `source` 的那批）。视频行恒空：盘上尚无
 * 「图生视频」形态的**独立**生成工作流（`h3_t2v` 的 `image_paths` 是**可选**首/尾帧、
 * `h3_r2v` 的 `image_paths` 是**可选**参考图，两条都在 t2i 行；它们不吃 `source`，
 * 所以不是 i2i）。 */
export const CARD_I2I_WORKFLOWS: Readonly<Record<MediaKind, readonly string[]>> = {
  image: ["qwen_image_edit"],
  video: [],
  audio: [],
};

/** 这张卡此刻能列谁（**本格唯一的判据**，控件与下一批接线共用）。
 *
 * 三道闸各守一格：
 * 1. **表闸**：workflowId 必须在当前状态（t2i／i2i）对应那张表的对应行里；
 * 2. **媒种闸**：行的 `mediaType` 必须与卡类型一致（表挂错媒种也不放行——
 *    与 `resolveCardParams` 的卡类型闸同一条理由：发不出去的组合不列）；
 * 3. **声明闸**：`mediaType` 为 `null`（货单没声明）的行不算——后端不编一个
 *    类型（`generationTaskApi.generationTaskNodeTypeForMediaType` 同判据）。
 */
export function resolveCardModelOptions(
  kind: MediaKind,
  hasSource: boolean,
  workflows: readonly WorkflowOption[],
): WorkflowOption[] {
  // Why 视频不看 hasSource：现有视频不是 h3_t2v/h3_r2v 的 `source` 输入，
  // 但这两条生成工作流仍可合法地从该卡发起（产物落下游）。若切到空的 i2i 表，
  // 通过文件创建的视频卡就会永远显示“暂无可选模型”（E96）。
  const table = kind === "video" || !hasSource ? CARD_T2I_WORKFLOWS : CARD_I2I_WORKFLOWS;
  const allowed = new Set(table[kind] ?? []);
  return workflows.filter((row) => allowed.has(row.workflowId) && row.mediaType === kind);
}

/** 当前 `model_id` 的显示名：清单里找得到 ⇒ 货单 title；找不到（旧数据/手改/
 * 工作流已删）⇒ **直接显示 id**——不冒充别家名字，也不静默空白。空白 ⇒ null。 */
export function resolveCardModelDisplayName(
  currentModelId: string | null,
  workflows: readonly WorkflowOption[],
): string | null {
  if (typeof currentModelId !== "string" || currentModelId.trim() === "") return null;
  const row = workflows.find((candidate) => candidate.workflowId === currentModelId);
  return row?.displayName ?? currentModelId;
}

// ── 模型能力说明（列表每项带一句能力说明）─────────────
//
// 这是**展示层**的一份小表（不是第二份工作流清单）：键必须仍在上面两张表里，
// 由 `standaloneWorkflows.test.ts` 逐项对照（漏写 ⇒ 红；多写 ⇒ 红）。
// 文案只描述**本仓已接上的形态**，不吹能力：
// - flux3_klein_t2i：货单无 `source`/`image_paths`（不吃参考图）；
// - qwen_image_edit：货单 `source`＋`image_paths` 都落 `load_source.image`（本卡这张图）；
// - h3_t2v：`image_paths.spots` 两格（首/尾帧）；
// - h3_r2v：`image_paths.spots` 三格（参考图 1/2/3）。
export const CARD_MODEL_CAPABILITY_NOTES: Readonly<Record<string, string>> = {
  flux3_klein_t2i: "文生图 · 不支持参考图",
  qwen_image_edit: "图片编辑 · 原图＝本卡素材",
  h3_t2v: "文生视频 · 首尾帧参考",
  h3_r2v: "全能参考生视频 · 支持 3 张参考图",
};

/** 参考图能力（展示层三档；与 `CARD_IMAGE_SPOT_SPECS` / qwen 的 source 同源）。 */
export type CardReferenceCapability = "none" | "source" | "spots";

export const CARD_MODEL_REFERENCE_CAPABILITY: Readonly<Record<string, CardReferenceCapability>> = {
  flux3_klein_t2i: "none",
  qwen_image_edit: "source",
  h3_t2v: "spots",
  h3_r2v: "spots",
};

/** 模型行下面那句参考图说明（「没有的模型要在模型行明说『不支持参考图』」）。 */
export function resolveCardReferenceHint(modelId: string | null): string {
  if (typeof modelId !== "string" || modelId.trim() === "") {
    return "选一个工作流后显示参考图能力。";
  }
  switch (CARD_MODEL_REFERENCE_CAPABILITY[modelId]) {
    case "spots":
      return "支持参考图（在下方「生成」区选择）。";
    case "source":
      return "原图：本卡素材（单图）。";
    case "none":
      return "该工作流不支持参考图。";
    default:
      return "该工作流的参考图能力未登记。";
  }
}
