/** 图生成卡上的「图片落点」—— manifest `params.image_paths.spots` 的**前端对应表**。
 *
 * ## 为什么需要这一层
 *
 * 货单已经声明了落点（`comfyui-workflows/h3_t2v.manifest.json`）：
 *
 * ```json
 * "image_paths": {
 *   "spots": [
 *     { "node": "load_first_frame", "input": "image", "index": 0 },
 *     { "node": "load_last_frame",  "input": "image", "index": 1 }
 *   ]
 * }
 * ```
 *
 * 但运行时前端**读不到后端货单**（没有这条接口；同 `cardParams.ts` 模块头「已知边界 2」）。
 * 所以这层照同例把落点逐条对应成一张表，并由测试读盘核验（`cardImageSpots.test.ts`），
 * 防止两边漂开。**卡面判据只认这张表**：表里没有的工作流，一格都不画——不猜。
 *
 * ## 位置语义（0 基）
 *
 * `index` 不是装饰：执行器按它从 `image_paths` 里取第 N 项
 *（`src/engines/workflow_library.py` 的 `SPEC_KEY_INDEX` 与 `_select_indexed_item`）。
 * 所以卡上第一格永远写数组下标 0、第二格写下标 1；**空位不能留**——执行器按位置取值，
 * 中间空着时后面的图会落错位置（甚至 `_reference_params` 在空路径上直接失败）。
 *
 * ## 与上游入边的合并
 *
 * `MediaNode.handleGenerate` 原本就把入边图交给 `resolveCardGeneration` 的
 * `imagePaths`。直接落点 UI 出现之后，两个来源要合成一条**位置数组**：
 *
 * 1. 直接选的图先按自己的下标占位（卡上看得见的优先）；
 * 2. 上游空出来的位置按入边顺序补；
 * 3. 补完之后上游还有图 ⇒ `blocked` 并点名「没有去处」——执行器对全下标货单
 *    （`_reject_extra_indexed_items`）会响亮失败，不能等到同步口 201 之后的后台才炸。
 *
 * 两格都空 ⇒ 返回空表；调用方据此**整键缺席**（`cardGeneration.ts` 的既有契约）。
 */

export interface CardImageSpot {
  /** 货单节点 id（`load_first_frame` / `load_last_frame`）。 */
  readonly node: string;
  /** 货单输入名（两格都是 `image`）。 */
  readonly input: string;
  /** **0 基**位置：`image_paths[index]`。 */
  readonly index: number;
  /** 卡上给人看的名字（首帧 / 尾帧）。 */
  readonly label: string;
}

export interface CardImageSpotSpec {
  /** 提交体里那个键（`image_paths`）。 */
  readonly paramKey: string;
  /** 落点表（顺序＝ manifest 的 `spots` 顺序）。 */
  readonly spots: readonly CardImageSpot[];
}

/** 提交体键：与货单同名、与执行器同名（不翻译，见 `generationApi.ts` 模块头）。 */
export const IMAGE_PATHS_PARAM_KEY = "image_paths";

/** 卡上的两格人话标签。 */
export const FIRST_FRAME_LABEL = "首帧";
export const LAST_FRAME_LABEL = "尾帧";
/** 参考图槽的前缀（`h3_r2v` 的三格：参考图 1/2/3，**不是**首尾帧）。 */
export const REFERENCE_IMAGE_LABEL_PREFIX = "参考图";
function referenceImageLabel(index: number): string {
  return `${REFERENCE_IMAGE_LABEL_PREFIX} ${index + 1}`;
}

/** 工作流 id → 图片落点。**表里没有的，就没有这一格**（同 `CARD_PARAM_SPECS`）。
 *
 * ★ 早先接线批：`h3_r2v`（全能参考生视频）的货单 `image_paths.spots` 是三格
 * `load_ref_1/2/3`（没有首尾帧语义）——这里照实对应，由 `cardImageSpots.test.ts`
 * 读盘核验；**组件里不写第二套描述**（`CardImageSpotsControl` 只按这张表画）。 */
export const CARD_IMAGE_SPOT_SPECS: Readonly<Record<string, CardImageSpotSpec>> = {
  h3_t2v: {
    paramKey: IMAGE_PATHS_PARAM_KEY,
    spots: [
      { node: "load_first_frame", input: "image", index: 0, label: FIRST_FRAME_LABEL },
      { node: "load_last_frame", input: "image", index: 1, label: LAST_FRAME_LABEL },
    ],
  },
  h3_r2v: {
    paramKey: IMAGE_PATHS_PARAM_KEY,
    spots: [
      { node: "load_ref_1", input: "image", index: 0, label: referenceImageLabel(0) },
      { node: "load_ref_2", input: "image", index: 1, label: referenceImageLabel(1) },
      { node: "load_ref_3", input: "image", index: 2, label: referenceImageLabel(2) },
    ],
  },
};

/** 工作流 id → 它能挂在哪种任务卡上（取货单 `media_type`；与 `CARD_PARAM_MEDIA_TYPES`
 * 同一道闸，防止「图片卡贴 h3_t2v」这种发不出去的组合也画控件）。 */
export const CARD_IMAGE_SPOT_MEDIA_TYPES: Readonly<Record<string, "image" | "video">> = {
  h3_t2v: "video",
  h3_r2v: "video",
};

/** 卡片给这一层的入参：id／type／data 三格（与 `cardGeneration` / `cardParams` 同形）。 */
export interface CardImageSpotsNode {
  id: string;
  type?: string | null;
  data?: Record<string, unknown> | null;
}

export type CardImageSpots =
  | { state: "not-a-spot-card" }
  | {
      state: "ready";
      paramKey: string;
      spots: readonly CardImageSpot[];
      /** 每个落点的当前值（工作区相对路径；空串＝这一格没给）。 */
      values: readonly string[];
    };

/** 非空字符串才算"有图"——两端空白的值按"没给"处理（同 `readNonBlankString`）。 */
function readNonBlankPath(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value.trim() : null;
}

/** 节点上存的位置数组（`data.image_paths`）→ 逐格值；坏数据一律按空。
 *
 * Why 不 throw：这是显示/提交前的**归一**，不是契约校验。非数组（旧数据、手改 JSON）
 * 只代表"没有直接落点"，交给上游入边那条老路即可；真正的输入校验在合成时逐格做。
 */
export function readStoredImagePaths(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => readNonBlankPath(item) ?? "");
}

/** 按落点下标写回位置数组（0 基；中间的洞补空串，保证下标不漂）。
 *
 * 空串＝清这一格（与 `mergeCardParam` 的"空串删键"同一条：删除意图用空值表达）。
 */
export function withImageSpotValue(
  current: unknown,
  index: number,
  path: string,
): string[] {
  const next = readStoredImagePaths(current);
  while (next.length <= index) next.push("");
  next[index] = readNonBlankPath(path) ?? "";
  return next;
}

/** 合成卡上的判据：哪张卡画图片落点、每一格当前是什么。 */
export function resolveCardImageSpots(node: CardImageSpotsNode): CardImageSpots {
  if (node.type !== "image" && node.type !== "video") return { state: "not-a-spot-card" };
  const modelId = readNonBlankString(node.data?.model_id);
  if (modelId === null) return { state: "not-a-spot-card" };
  const spec = CARD_IMAGE_SPOT_SPECS[modelId];
  const mediaType = CARD_IMAGE_SPOT_MEDIA_TYPES[modelId];
  if (spec === undefined || mediaType !== node.type) return { state: "not-a-spot-card" };

  // 表是静态的；这里仍按下标排一次——落点顺序决定提交体顺序，不许依赖对象字面量顺序。
  const spots = [...spec.spots].sort((left, right) => left.index - right.index);
  const stored = readStoredImagePaths(node.data?.image_paths);
  // `values` 与提交体同形：**下标就是位置**（不是 spots 的枚举序），调用方直接按
  // `spot.index` 取，合成时也按同一条判据写。
  const maxIndex = spots[spots.length - 1]?.index ?? -1;
  return {
    state: "ready",
    paramKey: spec.paramKey,
    spots,
    values: Array.from({ length: maxIndex + 1 }, (_, index) => stored[index] ?? ""),
  };
}

function readNonBlankString(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

/** 合成成功 / 失败两态：失败那一句要能直接上屏（`role=alert`）。 */
export type MergedImageSpotPaths =
  | { ok: true; imagePaths: string[] }
  | { ok: false; reason: string };

/** 前面有洞时卡上那句原因：说清"哪一格、为什么不能空"（不静默提交）。 */
export function imageSpotGapReason(spot: CardImageSpot): string {
  return (
    `「${spot.label}」排在第 ${spot.index + 1} 个图片位置，前面还空着——` +
    "执行器按位置取图，中间空着会让后面的图落错位置。" +
    `先把前面的位置填上（或接一张上游图片补位），否则生成会被挡住。`
  );
}

/** 上游多出来的图没有落点：点名数量与可用落点（执行器会响亮失败，前端先拦）。 */
function extraReferenceReason(
  spots: readonly CardImageSpot[],
  leftover: number,
): string {
  const how = spots.map((spot) => spot.label).join(" / ");
  return (
    `上游还有 ${leftover} 张图没有去处：这条工作流只有 ${spots.length} 个图片落点` +
    `（${how}）。先断开多出来的上游图片，或清掉卡上直选的图再生成。`
  );
}

/**
 * 直接落点 ＋ 上游入边 → 提交体 `image_paths` 的**唯一**合成判据。
 *
 * - 直接值按 `spot.index` 落位；空串＝这一格没给；
 * - 上游路径按顺序补空位（同一路径不重复占位）；
 * - 补完仍有上游图 / 前面留洞 ⇒ `ok:false`，调用方**不许提交**；
 * - 全部为空 ⇒ `ok:true` + 空数组（调用方整键不发）。
 */
export function mergeImageSpotPaths(
  spots: readonly CardImageSpot[],
  directValues: readonly string[],
  referencePaths: readonly string[],
): MergedImageSpotPaths {
  const ordered = [...spots]
    .filter((spot) => Number.isInteger(spot.index) && spot.index >= 0)
    .sort((left, right) => left.index - right.index);
  if (ordered.length === 0) {
    return {
      ok: true,
      imagePaths: referencePaths.filter((path) => readNonBlankPath(path) !== null),
    };
  }

  const maxIndex = ordered[ordered.length - 1].index;
  const slots: string[] = Array.from({ length: maxIndex + 1 }, () => "");
  for (const spot of ordered) {
    slots[spot.index] = readNonBlankPath(directValues[spot.index]) ?? "";
  }

  // 直接值先占位；同一条路径不重复占两个位置（否则首/尾帧会拿到同一张图）。
  const used = new Set(slots.filter((path) => path !== ""));
  const pending: string[] = [];
  for (const path of referencePaths) {
    const value = readNonBlankPath(path);
    if (value === null || used.has(value)) continue;
    used.add(value);
    pending.push(value);
  }
  for (let index = 0; index < slots.length && pending.length > 0; index += 1) {
    if (slots[index] !== "") continue;
    const next = pending.shift();
    if (next === undefined) break;
    slots[index] = next;
  }
  if (pending.length > 0) {
    return { ok: false, reason: extraReferenceReason(ordered, pending.length) };
  }

  // 前面有洞、后面却有值：把值往前挪是改用户意图，静默补空串又会被执行器判失败
  // ⇒ 只能明确挡住（空落点由上面那一轮上游图补过，这里剩下的都是真洞）。
  for (const spot of ordered) {
    const hasLaterValue = slots.slice(spot.index + 1).some((path) => path !== "");
    if (slots[spot.index] === "" && hasLaterValue) {
      return { ok: false, reason: imageSpotGapReason(spot) };
    }
  }

  // 尾部空位只是"没给这一格"，不该变成提交体里的空串（后端/执行器都不收空路径）。
  const imagePaths = [...slots];
  while (imagePaths.length > 0 && imagePaths[imagePaths.length - 1] === "") {
    imagePaths.pop();
  }
  return { ok: true, imagePaths };
}
