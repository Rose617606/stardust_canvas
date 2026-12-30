/** BrandMark（2026-10-30 改渲染原图提取 PNG）的渲染契约。
 *
 * 钉四件事：
 * ① 纯装饰——根 img 带 `aria-hidden`（与文字名并排，读屏只读文字）；
 * ② 指向高保真品牌位图 `/brand/stardust-mark.png`，`objectFit:contain` 完整缩放不裁切；
 * ③ **尺寸只由 className 决定**——内联 width/height 会压过调用方的 size-7/size-6，
 *    2026-10-30 真机事故（标撑满父级遮住页面）就是它，这条防回退；
 * ④ 未传 className 时默认 `size-full`（撑满调用方给的盒）。
 *
 * ★ 本件不证：视觉保真度（对照 设计稿 logodesign.png 真机截图栏）。
 */

import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";

import { BrandMark } from "./BrandMark";

describe("BrandMark", () => {
  it("根 img 纯装饰（aria-hidden），指向品牌位图且 contain 完整缩放", () => {
    const { container } = render(<BrandMark className="size-[18px]" />);
    const img = container.querySelector("img");
    expect(img, "BrandMark 必须渲染 img（原图提取 PNG 路线）").not.toBeNull();
    expect(img?.getAttribute("aria-hidden")).toBe("true");
    expect(img?.getAttribute("src")).toBe("/brand/stardust-mark.png");
    // objectFit:contain：整颗标在调用方给的盒内完整显示、不裁切不变形。
    expect(img?.style.objectFit).toBe("contain");
  });

  it("★ 尺寸只由 className 决定：内联不带 width/height（防撑满父级遮挡页面）", () => {
    const { container } = render(<BrandMark className="size-7" />);
    const img = container.querySelector("img");
    // 2026-10-30 真机事故回归钉：内联 width/height:100% 会压过 size-7 → 标撑满父级。
    expect(img?.style.width).toBe("");
    expect(img?.style.height).toBe("");
    // 尺寸类原样落到 className 上（block + 调用方给的 size-7）。
    expect(img?.className).toContain("size-7");
    expect(img?.className).toContain("block");
  });

  it("未传 className ⇒ 默认 size-full（撑满调用方盒）", () => {
    const { container } = render(<BrandMark />);
    const img = container.querySelector("img");
    expect(img?.className).toContain("size-full");
  });

  it("多实例各自独立渲染（img 无 id 依赖，防回退到撞 mask id 的手绘 SVG）", () => {
    const { container } = render(
      <>
        <BrandMark />
        <BrandMark />
      </>,
    );
    expect(container.querySelectorAll("img")).toHaveLength(2);
    // 手绘 SVG 才有 svg/mask；断言没有，锁定 PNG 路线。
    expect(container.querySelectorAll("svg")).toHaveLength(0);
    expect(container.querySelectorAll("mask")).toHaveLength(0);
  });
});
