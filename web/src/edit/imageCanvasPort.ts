/** 浏览器画布那三件设施 ＋「源图 → PNG blob」——**框选/重绘／扩图共用**。
 *
 * ## 这一件为什么存在（抽取的来由，不是新能力）
 *
 * 「一张图 → 一张新画布 → PNG blob」这条链，扩图那条 op 与擦除／重绘这条 op **都要**：
 * - 扩图（P-252 起）：**按原图自身像素**建画布、贴 (0,0)——只把原图换成 PNG 换壳，
 *   扩边信息走 `offset_left/top/right/bottom`（`loadOutpaintSource`，
 *   `outpaintComposite.ts`）。旧路径「建目标尺寸画布、铺白底、把原图贴到偏移处」
 *   （`compositeOutpaintCanvas`）已退役，别再照那套改；
 * - 擦除／重绘：按**原图自身像素**建画布、把原图贴到 (0,0)（`loadSourceAsPngBlob`，
 *   调用点 `handleErase`／`handleRedraw`）。
 *
 * 两边的差只在"建多大 / 铺不铺底 / 贴哪儿"；**加载图片、建画布、导出 PNG** 这三件事完全一致
 * ⇒ 抽成这一件（工程规范第 4 条：重复超过 3 行必须抽取）。`outpaintComposite.ts` 的
 * `OutpaintCompositePort` 从本文件**转出**（旧名保留，调用方一个字不用改）。
 *
 * ## 端口为什么是注入的
 *
 * 直接摸 `document.createElement("canvas")` / `new Image()`，jsdom 里测不出行为
 * （没有真画布）。把这三件事收成一口端口，缺省实现就是那几句、测试注假的——
 * 被测的是"建什么尺寸的画布、把图贴在哪、导出什么"，不是浏览器的绘图结果。
 */

// ── 端口（那三句浏览器设施）─────────────────────────────────────────

/** 2d 上下文里这两件 op 用到的四件事（也只用了这几件）。
 *
 * P-447：缩放贴图时还要两格平滑设置。它们**可选**——旧假端口没有这两格也能跑，
 * 真 2d 上下文本来就有（不缩放时一格都不碰）。 */
export interface ImageCanvasContext {
  fillStyle: string;
  fillRect(x: number, y: number, width: number, height: number): void;
  /** 贴图：给全五参＝按指定矩形缩放贴（扩图/预缩放用）；只给 (x, y) ＝按图自身像素贴
   *（擦除／重绘／文字编辑的旧路径，`drawImage(img, 0, 0)` 就是那一句）。 */
  drawImage(image: unknown, x: number, y: number, width?: number, height?: number): void;
  imageSmoothingEnabled?: boolean;
  imageSmoothingQuality?: "low" | "medium" | "high";
}

/** 一张可导出 PNG 的画布。 */
export interface ImageCanvasHandle {
  getContext(kind: "2d"): ImageCanvasContext | null;
  toPngBlob(): Promise<Blob>;
}

/** 这一族要的浏览器设施（缺省＝真 DOM；测试注假件）。 */
export interface ImageCanvasPort {
  loadImage(url: string): Promise<{ naturalWidth: number; naturalHeight: number }>;
  createCanvas(width: number, height: number): ImageCanvasHandle;
}

/** 缺省端口＝那三句（`document.createElement` / `new Image()` / `canvas.toBlob`）。 */
export const domImageCanvasPort: ImageCanvasPort = {
  loadImage(url: string) {
    return new Promise((resolve, reject) => {
      const image = new Image();
      // Why 加 crossOrigin：图与画布同源（走 dev 代理 / 线上同源）时它无害；
      // 不同源时缺了它 drawImage 会把画布污染成"不可导出"，症状是 toBlob 拿到 null
      // ——一个跟"合成失败"长得一样的静默失败。
      image.crossOrigin = "anonymous";
      image.onload = () => resolve(image);
      image.onerror = () => reject(new Error(`画布：源图加载失败（${url}）`));
      image.src = url;
    });
  },
  createCanvas(width: number, height: number) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    return {
      getContext: (kind) => canvas.getContext(kind) as ImageCanvasContext | null,
      toPngBlob: () =>
        new Promise((resolve, reject) => {
          canvas.toBlob((blob) => {
            // Why 不静默：toBlob 回 null 唯一的原因就是导出失败（画布被污染 / 尺寸超限），
            // 这时把 null 当成 Blob 发出去，后端收到的是字符串 "null" —— 报错会指向后端。
            if (blob === null) {
              reject(new Error("画布：导出 PNG 失败（toBlob 回了 null）"));
              return;
            }
            resolve(blob);
          }, "image/png");
        }),
    };
  },
};

/** Blob → `data:` URI（`blobToDataUri`，调用点）。
 * Why 失败要抛而不是回空串：这一格的下游是 `image_data_uri`／`bbox` 那一族体，DTO 那些格
 * `@IsNotEmpty()` —— 回空串的结果是 400，报错指向"请求体不合法"，而真因在本机的读文件那一跳。
 */
export function blobToDataUri(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = reader.result;
      if (typeof result !== "string" || result === "") {
        reject(new Error("画布：读 blob 没有拿到 data URI"));
        return;
      }
      resolve(result);
    };
    reader.onerror = () => {
      reject(new Error(`画布：读 blob 失败（${String(reader.error ?? "未知原因")}）`));
    };
    reader.readAsDataURL(blob);
  });
}

// ── 源图 → PNG（`loadSourceAsPngBlob`）──────────────────────────────

/** 一张 PNG blob 连同它自己的像素尺寸。 */
export interface SourcePng {
  readonly blob: Blob;
  /** **实际发出去**的 PNG 宽高（P-447 缩放后；未缩放＝原图）。 */
  readonly width: number;
  readonly height: number;
  /** 原图自身的宽高（`payload.sourceScale.from*` 用；未缩放时与上面两格相同）。 */
  readonly sourceWidth: number;
  readonly sourceHeight: number;
}

/** P-447：一次预缩放的结论——缩后尺寸 ＋ 有没有真的缩。 */
export interface SourceDownscalePlan {
  readonly width: number;
  readonly height: number;
  readonly scaled: boolean;
}

/** P-447：原图 → 实际发出 PNG 的那两对尺寸（框选层交料、卡面上屏共用）。 */
export interface SourceScale {
  readonly fromWidth: number;
  readonly fromHeight: number;
  readonly toWidth: number;
  readonly toHeight: number;
}

/** 画布边长必须是正整数（画布尺寸是整数；坏值在这里就拦下，不造 0×0 的画布）。 */
function assertSourceDimension(name: string, value: number): void {
  if (!Number.isFinite(value) || !Number.isInteger(value) || value <= 0) {
    throw new Error(`框选：${name} 必须是正整数（收到 ${String(value)}）`);
  }
}

/** P-447：重绘前按**长边尺寸**算缩后尺寸（方案 1a 纯前端预缩放）。
 *
 * Why 只缩长边、短边按同一比例四舍五入：等比缩放不改宽高比 ⇒ 框选用的 0–999
 * 千分坐标（`regionSelect.ts`）不用换算、`aspect_ratio` 仍取原图比例。
 * Why 不超过就**不缩放**：绝不放大小图（工作流侧加 `ImageScaleToMaxDimension`
 * 会放大 1024 这类小图，方案 2 已否）；长边超 1px（如 2049）也算超。
 */
export function planSourceDownscale(
  width: number,
  height: number,
  maxLongEdge: number,
): SourceDownscalePlan {
  assertSourceDimension("源图宽尺寸", width);
  assertSourceDimension("源图高尺寸", height);
  assertSourceDimension("长边尺寸", maxLongEdge);
  const longEdge = Math.max(width, height);
  if (longEdge <= maxLongEdge) return { width, height, scaled: false };
  const scale = maxLongEdge / longEdge;
  const scaledShort = Math.max(1, Math.round(Math.min(width, height) * scale));
  return width >= height
    ? { width: maxLongEdge, height: scaledShort, scaled: true }
    : { width: scaledShort, height: maxLongEdge, scaled: true };
}

/** P-447：`loadSourceAsPngBlob` 的可选预缩放上限；不给＝旧行为完全不变。 */
export interface LoadSourceAsPngBlobOptions {
  /** 长边尺寸上限（重绘＝`REDRAW_SOURCE_MAX_LONG_EDGE`；擦除/文字编辑不传）。 */
  readonly maxLongEdge?: number | undefined;
}

/** 源图 → PNG blob（**原图自身的像素**，不铺底；P-447 可选择先按长边尺寸等比缩小）。
 *
 * ★ 与扩图那件的相反之处：扩图要的是"一张新画布 + 原图贴在某个偏移"，本条要的是
 * **原图换了个壳**（`image_data_uri` 那一格就是源图本身，擦/重绘的位置信息走 `bbox`）。
 *
 * ★ 宽高一起交出来是**本仓的省一趟**：另一处量的是资产 meta 的 `meta2.width/height`，
 * 本仓那两格不保证有，而这张图反正已经加载过了 ⇒ 顺手量一次，供 `aspect_ratio` 用。
 *
 * ★ P-447：给了 `maxLongEdge` 且长边超限时才建"缩后尺寸"的画布并用五参 `drawImage`
 * 缩放贴（`imageSmoothingQuality="high"`）；否则走旧路径（原尺寸画布＋两参贴图），
 * 旧调用方的行为一个字不变。
 */
export async function loadSourceAsPngBlob(
  srcImageUrl: string,
  port: ImageCanvasPort = domImageCanvasPort,
  options: LoadSourceAsPngBlobOptions = {},
): Promise<SourcePng> {
  if (typeof srcImageUrl !== "string" || srcImageUrl.trim() === "") {
    throw new Error("框选：源图地址不能为空");
  }
  const image = await port.loadImage(srcImageUrl);
  if (!Number.isFinite(image.naturalWidth) || !Number.isFinite(image.naturalHeight)) {
    throw new Error("框选：量不到源图尺寸（naturalWidth/Height 不是有限数）");
  }
  if (image.naturalWidth <= 0 || image.naturalHeight <= 0) {
    throw new Error("框选：源图尺寸是 0（这张图读不出宽高）");
  }
  const plan =
    options.maxLongEdge === undefined
      ? { width: image.naturalWidth, height: image.naturalHeight, scaled: false }
      : planSourceDownscale(image.naturalWidth, image.naturalHeight, options.maxLongEdge);
  const canvas = port.createCanvas(plan.width, plan.height);
  const context = canvas.getContext("2d");
  // Why 抛而不是往下走：拿不到 2d 上下文时画布是空的，导出的 PNG 是"一张全透明的图"
  // ——发出去模型擦了个寂寞，而报错不会指向本机。
  if (!context) throw new Error("Failed to get 2d context for source image");
  if (plan.scaled) {
    // Why 平滑：一次缩 4 倍时浏览器缺省插值会出锯齿/摩尔纹；`high` 是纯前端预缩放的
    // 画质第一档（e1 第 4 条：先这一档，d8 目视不合格再升后端 Lanczos）。
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = "high";
    context.drawImage(image, 0, 0, plan.width, plan.height);
  } else {
    context.drawImage(image, 0, 0);
  }
  const blob: unknown = await canvas.toPngBlob();
  if (!(blob instanceof Blob)) {
    throw new Error("框选：画布导出 PNG 失败（toBlob 没回一张图）");
  }
  return {
    blob,
    width: plan.width,
    height: plan.height,
    sourceWidth: image.naturalWidth,
    sourceHeight: image.naturalHeight,
  };
}
