/** 扩图 offsets 计算件 —— 产品路径「原图 ＋ 四个扩边量」（P-252）。
 *
 * ## 这一件为什么不再在「白底合成」上做
 *
 * 早期产品路径（P-252 之前）在前端把原图贴到白底画布上，整张
 * 合成图当 `image_data_uri` 发出去。SDXL 扩图（`sdxl_inpaint_outpaint`）的
 * `ImagePadForOutpaint` 会把收到的整图**再扩一次**：白边被当成源图内容，
 * 既有二次扩边，白边也会被回贴烧进源区（`source` 是那张合成图）。
 *
 * ⇒ 现在前端**只发原图**，扩边量（left/top/right/bottom）由这一件按用户框算好
 * 交给路由；工作流里 `pad.left/top/right/bottom` 与 `composite.x/y` 由货单从
 * 同一组参数注入（多点落位），源区像素由 `ImageCompositeMasked` 照原像素回贴。
 *
 * ## 三条产品口径（P-452 更正第 3 条）
 *
 * 1. **输出＝扩边后的画布尺寸**（不是原图尺寸）；
 * 2. **扩边量一律 8 的倍数**——`InpaintModelConditioning` 会把像素居中裁到 8 的倍数，
 *    不是 8 的倍数时回贴会错位 ≤3px；源图宽高不是 8 的倍数时，最终画布按 8 向下取整
 *    （`outpaintOutputSize` 如实算给 UI/回体用）；
 * 3. **输出短边 ≤1536**（最初写的是「最长边」，后更正为短边）——
 *    源图短边 >1536 时**先等比缩到短边 1536 再扩图**（长边 round 后 snap 到 8 的倍数，
 *    `outpaintSourceScaledSize`）；缩放后输出短边仍 >1536、或输出长边 >8000 时**明确报错**，
 *    不静默缩。
 *
 * ## 与几何件的关系
 *
 * `rectToPixelParams`仍然产出 targetWidth/Height/offsetX/Y；
 * 这一件只把它折成工作流要的四个扩边量，并做 8 对齐与上限校验。几何本身没改。
 */

import {
  type ImageCanvasPort,
  blobToDataUri,
  domImageCanvasPort,
} from "./imageCanvasPort";
import {
  MAX_OUTPAINT_OUTPUT_LONGEST,
  type OutpaintPixelParams,
} from "./outpaintGeometry";

/** 合成/扩图这条链要的浏览器设施（旧名保留，调用方与用例都按这个名字写）。 */
export type OutpaintCompositePort = ImageCanvasPort;

export { blobToDataUri };

/** 扩边量对齐（`InpaintModelConditioning` 按 8 裁）。 */
export const OUTPAINT_ALIGNMENT = 8;

/** 产品上限：输出**短边** ≤1536（后更正为短边口径）。
 *
 * ★ 与 `outpaintGeometry.MAX_OUTPAINT_OUTPUT_LONGEST`（8000）是两套判据：那一套是
 * 长边通用上限，这一套是扩图产品的短边上限。此后确认两者都判。
 */
export const MAX_OUTPAINT_OUTPUT_SHORT_SIDE = 1536;

/** 原图相对目标画布的四个扩边量（像素，全部是 `OUTPAINT_ALIGNMENT` 的倍数）。 */
export interface OutpaintOffsets {
  readonly left: number;
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
}

/** 目标画布的最终像素尺寸（8 对齐后的真实输出）。 */
export interface OutpaintOutputSize {
  readonly width: number;
  readonly height: number;
}

function assertFiniteNumber(name: string, value: number): void {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(`扩图：${name} 必须是有限数（收到 ${String(value)}）`);
  }
}

function assertInteger(name: string, value: number): void {
  assertFiniteNumber(name, value);
  if (!Number.isInteger(value)) {
    throw new Error(`扩图：${name} 必须是整数（收到 ${String(value)}）`);
  }
}

function assertPositiveInteger(name: string, value: number): void {
  assertInteger(name, value);
  if (value <= 0) {
    throw new Error(`扩图：${name} 必须是正整数（收到 ${String(value)}）`);
  }
}

/** 向下取到 8 的倍数。 */
function floorToAlignment(value: number): number {
  return Math.floor(value / OUTPAINT_ALIGNMENT) * OUTPAINT_ALIGNMENT;
}

/** 向上取到 8 的倍数。 */
function ceilToAlignment(value: number): number {
  return Math.ceil(value / OUTPAINT_ALIGNMENT) * OUTPAINT_ALIGNMENT;
}

/** 就近取到 8 的倍数（源图缩放后的长边用；round 之后 snap，见 P-452）。 */
function snapToAlignment(value: number): number {
  return Math.round(value / OUTPAINT_ALIGNMENT) * OUTPAINT_ALIGNMENT;
}

/** 源图尺寸 → 实际要发给模型的 PNG 尺寸（P-452）。
 *
 * 口径（用户/e1 定案）：1536 判的是**输出短边**。
 * - 源图短边 ≤1536 ⇒ **不缩放**（`scaled:false`、`scale:1`），如 2736×1536；
 * - 源图短边 >1536 ⇒ 等比缩到短边 1536，长边 `round` 后 **snap 到 8 的倍数**
 *   （例：3000×2000→2304×1536；3840×2160→2728×1536）。
 *
 * Why 长边也要 8 对齐：`outpaintOutputSize` 会把源图按 8 向下取整，缩放后的长边若带余数，
 * 用户看到的「已缩到 W×H」与实际输入尺寸会差几像素；先 snap 让提示与实际一致。
 *
 * ★ 这是**唯一**缩放算法：预览数值、档位判限、确认提交、`loadOutpaintSource` 全走它，
 * 不许在别处另算一套（双基准会静默错位）。
 */
export interface OutpaintScaledSourceSize {
  readonly width: number;
  readonly height: number;
  /** 缩放系数（未缩放＝1）。 */
  readonly scale: number;
  readonly scaled: boolean;
}

export function outpaintSourceScaledSize(
  sourceWidth: number,
  sourceHeight: number,
): OutpaintScaledSourceSize {
  assertPositiveInteger("sourceWidth", sourceWidth);
  assertPositiveInteger("sourceHeight", sourceHeight);
  const shortSide = Math.min(sourceWidth, sourceHeight);
  if (shortSide <= MAX_OUTPAINT_OUTPUT_SHORT_SIDE) {
    return { width: sourceWidth, height: sourceHeight, scale: 1, scaled: false };
  }
  const scale = MAX_OUTPAINT_OUTPUT_SHORT_SIDE / shortSide;
  if (sourceWidth <= sourceHeight) {
    return {
      width: MAX_OUTPAINT_OUTPUT_SHORT_SIDE,
      height: snapToAlignment(Math.round(sourceHeight * scale)),
      scale,
      scaled: true,
    };
  }
  return {
    width: snapToAlignment(Math.round(sourceWidth * scale)),
    height: MAX_OUTPAINT_OUTPUT_SHORT_SIDE,
    scale,
    scaled: true,
  };
}

/** 目标画布的最终尺寸：源图先按 8 向下取整，再加两侧扩边。
 *
 * Why 源图要向下取整：`InpaintModelConditioning` 把 `源图＋扩边` 居中裁到 8 的倍数，
 * 而扩边已是 8 的倍数 ⇒ 裁掉的只会是源图那一侧的余数（≤7px）。
 * 这个函数就是「最终真正会出多大」的唯一算法，UI 数值与请求体都从它取。
 */
export function outpaintOutputSize(
  offsets: OutpaintOffsets,
  sourceWidth: number,
  sourceHeight: number,
): OutpaintOutputSize {
  assertPositiveInteger("sourceWidth", sourceWidth);
  assertPositiveInteger("sourceHeight", sourceHeight);
  for (const [name, value] of Object.entries(offsets)) {
    assertInteger(`offsets.${name}`, value);
    if (value < 0) {
      throw new Error(`扩图：offsets.${name} 不能是负数（收到 ${String(value)}）`);
    }
  }
  return {
    width: floorToAlignment(sourceWidth) + offsets.left + offsets.right,
    height: floorToAlignment(sourceHeight) + offsets.top + offsets.bottom,
  };
}

/** `rectToPixelParams` 的像素结果 → 四个扩边量（**不判上限**，供档位试算用）。
 *
 * - 左/上：原图在目标画布里的位置，**向下**取到 8 的倍数（图略往左上贴）；
 * - 右/下：目标画布剩余空间，**向上**取到 8 的倍数（宁可多扩 1–7px，不把源区裁掉）；
 * - 源图宽高不是 8 的倍数且该侧余量为 0 时，最少补 8px——否则居中裁到 8 的倍数后
 *   源图会溢出画布、被 `composite` 裁掉一条（违反「源区像素逐像素不变」）。
 */
function computeOutpaintOffsets(
  params: OutpaintPixelParams,
  sourceWidth: number,
  sourceHeight: number,
): OutpaintOffsets {
  assertPositiveInteger("sourceWidth", sourceWidth);
  assertPositiveInteger("sourceHeight", sourceHeight);
  assertPositiveInteger("targetWidth", params.targetWidth);
  assertPositiveInteger("targetHeight", params.targetHeight);
  assertInteger("offsetX", params.offsetX);
  assertInteger("offsetY", params.offsetY);
  if (params.offsetX < 0 || params.offsetY < 0) {
    throw new Error(
      `扩图：原图偏移不能是负数（收到 ${String(params.offsetX)}, ${String(params.offsetY)}）`,
    );
  }

  const left = floorToAlignment(params.offsetX);
  const top = floorToAlignment(params.offsetY);
  // 目标画布相对**对齐后的**贴图位置还剩多少——先夹到 0（四舍五入可能差 1px）。
  const desiredRight = Math.max(0, params.targetWidth - left - sourceWidth);
  const desiredBottom = Math.max(0, params.targetHeight - top - sourceHeight);
  let right = ceilToAlignment(desiredRight);
  let bottom = ceilToAlignment(desiredBottom);
  // 居中裁 8 的余数只能在源图右侧/下侧吃掉 ≤7px；该侧没有余量时补一格 8，保住源区。
  if (right === 0 && sourceWidth % OUTPAINT_ALIGNMENT !== 0) right = OUTPAINT_ALIGNMENT;
  if (bottom === 0 && sourceHeight % OUTPAINT_ALIGNMENT !== 0) bottom = OUTPAINT_ALIGNMENT;

  return { left, top, right, bottom };
}

/** 像素参数 → 8 对齐后的**真实输出尺寸**（P-452 G8：档位判限也走这一条）。
 *
 * 与 `pixelParamsToOutpaintOffsets` 的算法同源（共用 `computeOutpaintOffsets`），
 * 区别只在这条**不抛上限错**——档位界面要拿超限档位的真实输出来说清是短边还是长边超了。
 */
export function outpaintOutputSizeForPixelParams(
  params: OutpaintPixelParams,
  sourceWidth: number,
  sourceHeight: number,
): OutpaintOutputSize {
  return outpaintOutputSize(
    computeOutpaintOffsets(params, sourceWidth, sourceHeight),
    sourceWidth,
    sourceHeight,
  );
}

/** `rectToPixelParams` 的像素结果 → 工作流要的四个扩边量。
 *
 * 上限口径（更正）：先判**输出短边 ≤1536**，再判**输出长边 ≤8000**；
 * 先短边后长边的顺序（G4），两处都在超限时只报短边。
 *
 * ★ 用 ASCII 冒号＋空格（不是全角「：」）：本仓 UI 字体 Geist Sans 在 11px 下
 * 把 U+FF1A 渲染成 **2.23px** 宽（核对），截图/上屏几乎不可见；ASCII 冒号同字号
 * 清晰可读。**可见性优先于标点风格的一致**——复核定案保留 ASCII，
 * 不为这一句给错误行单独换 CJK 字体（代价更大）。
 */
export function pixelParamsToOutpaintOffsets(
  params: OutpaintPixelParams,
  sourceWidth: number,
  sourceHeight: number,
): OutpaintOffsets {
  const offsets = computeOutpaintOffsets(params, sourceWidth, sourceHeight);
  const output = outpaintOutputSize(offsets, sourceWidth, sourceHeight);
  const shortSide = Math.min(output.width, output.height);
  if (shortSide > MAX_OUTPAINT_OUTPUT_SHORT_SIDE) {
    throw new Error(
      `扩图: 输出短边 ${shortSide}px 超过上限 ${MAX_OUTPAINT_OUTPUT_SHORT_SIDE}px` +
        `（${output.width}×${output.height}；框本身撑超上限，请把框调小）`,
    );
  }
  const longestSide = Math.max(output.width, output.height);
  if (longestSide > MAX_OUTPAINT_OUTPUT_LONGEST) {
    throw new Error(
      `扩图: 输出长边 ${longestSide}px 超过上限 ${MAX_OUTPAINT_OUTPUT_LONGEST}px` +
        `（${output.width}×${output.height}；请把框调小）`,
    );
  }
  return offsets;
}

/** 原图 → PNG data URI（不铺底、不扩边；P-452 起短边 >1536 时等比缩到短边 1536）。
 *
 * 这就是产品路径发出去的 `image_data_uri`。Why 重编码成 PNG：DTO 那格吃 data URI，
 * 而工作区源图是文件 URL；换成 PNG 是无损换壳（擦除/重绘那条链同款）。
 *
 * ★ 不复用 `loadSourceAsPngBlob`：它的错误文案是「框选：…」（住在共用端口文件里，
 * 本仓不动那个文件）；扩图面板上出现「框选」会误导排障。行为逐条一致。
 */
export interface OutpaintSourceImage {
  readonly imageDataUri: string;
  /** **实际发出的 PNG 尺寸**（可能已经过 P-452 的短边缩放，不是原图尺寸）。 */
  readonly width: number;
  readonly height: number;
}

export async function loadOutpaintSource(
  srcImageUrl: string,
  port: OutpaintCompositePort = domImageCanvasPort,
): Promise<OutpaintSourceImage> {
  if (typeof srcImageUrl !== "string" || srcImageUrl.trim() === "") {
    throw new Error("扩图：源图地址不能为空");
  }
  const image = await port.loadImage(srcImageUrl);
  if (!Number.isFinite(image.naturalWidth) || !Number.isFinite(image.naturalHeight)) {
    throw new Error("扩图：量不到源图尺寸（naturalWidth/Height 不是有限数）");
  }
  if (image.naturalWidth <= 0 || image.naturalHeight <= 0) {
    throw new Error("扩图：源图尺寸是 0（这张图读不出宽高）");
  }
  // P-452：短边 >1536 的源图先等比缩到短边 1536（与预览/判限共用同一算法）。
  const size = outpaintSourceScaledSize(image.naturalWidth, image.naturalHeight);
  const canvas = port.createCanvas(size.width, size.height);
  const context = canvas.getContext("2d");
  // Why 抛而不是往下走：拿不到 2d 上下文时画布是空的，导出的 PNG 是全透明
  // ——发出去模型扩了个寂寞，而报错不会指向本机。
  if (!context) throw new Error("扩图：拿不到 2d 上下文（导出原图失败）");
  if (size.scaled) {
    // 五参 drawImage＝按目标矩形缩放贴（默认双线性；本单不扩 imageSmoothingQuality）。
    context.drawImage(image, 0, 0, size.width, size.height);
  } else {
    context.drawImage(image, 0, 0);
  }
  const blob: unknown = await canvas.toPngBlob();
  if (!(blob instanceof Blob)) {
    throw new Error("扩图：画布导出原图失败（toBlob 没回一张图）");
  }
  return {
    imageDataUri: await blobToDataUri(blob),
    width: size.width,
    height: size.height,
  };
}

/** 把源图加载一次、读它的真实像素尺寸（模式层量尺寸那一跳）。
 *
 * `naturalWidth === 0` 是"图坏了/不是图"的信号，**当场报错**——放它过去的话，
 * 后面算出来的是 0×0 的目标画布，症状会跑到后端去。
 */
export async function measureImageSize(
  srcImageUrl: string,
  port: OutpaintCompositePort = domImageCanvasPort,
  label = "扩图",
): Promise<{ width: number; height: number }> {
  if (typeof srcImageUrl !== "string" || srcImageUrl.trim() === "") {
    throw new Error(`${label}：源图地址不能为空`);
  }
  const image = await port.loadImage(srcImageUrl);
  if (!Number.isFinite(image.naturalWidth) || !Number.isFinite(image.naturalHeight)) {
    throw new Error(`${label}：量不到源图尺寸（naturalWidth/Height 不是有限数）`);
  }
  if (image.naturalWidth <= 0 || image.naturalHeight <= 0) {
    throw new Error(`${label}：源图尺寸是 0（这张图读不出宽高）`);
  }
  return { width: image.naturalWidth, height: image.naturalHeight };
}
