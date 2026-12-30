/**
 * Stardust Canvas 品牌图形（渲染原图提取的高保真 PNG）。
 *
 * ## 为什么从手绘 SVG 换成提取 PNG
 * 手绘 SVG 是临摹近似，逐项调坐标
 * 始终贴合不上原图、还反复出裁切碎片。**改为直接从原图提取高保真透明 PNG**
 *（设计稿 logodesign.png 左上品牌区，色度键去黑底、保留抗锯齿），
 * 几何与原图逐像素一致，彻底消除 viewBox／路径手绘误差。
 *
 * ## 资产来源（单一事实来源）
 * - 位图：`web/public/brand/stardust-mark.png`（291×224，透明背景）。
 *   提取法：设计稿 logodesign.png 左上品牌区（像素 x∈[93,384] y∈[162,386]），
 *   以四角中位色估计黑底 (14,14,14)，按与黑底的色度距离生成 alpha（保抗锯齿、去黑底），
 *   再按内容裁边。重提取脚本：`extract_mark_png.py`（不入本仓）。
 *   亮底／暗底均已验证无黑边。
 * - 桌面图标：`desktop/icons/stardust.ico` 已从这份 PNG 重采样（深色圆角方牌＋标，
 *   七档 16–256），脚本 `make_desktop_ico.py`（不入本仓）。**未重打包安装包**。
 * - 矢量参考：`web/public/brand/stardust-mark.svg` 是早期的手绘近似版，
 *   **仅作历史参考、应用内不再渲染**；它不等于原图几何，别拿它当准绳——要矢量请从
 *   上面的 PNG 重新描摹。
 *
 * ## 用法
 * 顶栏／侧栏／偏好「关于」等处与文字名并排的品牌图形；纯装饰，默认 `aria-hidden`。
 * `<img>` + `objectFit:contain` 撑满调用方给的方形盒，不变形、不裁切。
 * 品牌橙 #FF8A00 已由位图自带（不随主题／currentColor 变——品牌色不是语义色）。
 */

import { cn } from "../lib/utils";

/** 品牌标位图资产（public 目录，构建期按原值拷出）。 */
const BRAND_MARK_SRC = "/brand/stardust-mark.png";
/** 位图固有宽高比（291:224）；alt 用产品名，纯装饰时 aria-hidden 由调用语境决定。 */
const BRAND_MARK_ALT = "Stardust Canvas";

export interface BrandMarkProps {
  /** 尺寸类（如 `size-[18px]`/`size-7`）；不传则撑满父容器。 */
  readonly className?: string;
}

export function BrandMark({ className }: BrandMarkProps) {
  // Why <img> + contain：品牌标是固定宽高比的位图，调用方给的是方形盒（如 size-7）。
  // objectFit:contain 让整颗标在盒内完整缩放、不裁切不变形——这正是之前手绘 SVG
  // viewBox 裁碎碎片的反面：位图路线把"显示完整标"交给浏览器缩放，不再有坐标系问题。
  // 尺寸只由 className 决定：内联 width/height:100% 会压过调用方的 size-7/size-6，
  // 让标撑满父级并遮挡页面（真机事故）。未传 className 时才默认 size-full。
  return (
    <img
      src={BRAND_MARK_SRC}
      alt={BRAND_MARK_ALT}
      aria-hidden="true"
      draggable={false}
      className={cn("block", className || "size-full")}
      style={{ objectFit: "contain" }}
    />
  );
}
