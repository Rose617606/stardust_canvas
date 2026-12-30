/** 扩图 offsets 计算件 —— 单元测（P-252，2026-10-25；P-452 2026-11-08 改短边口径）。
 *
 * 钉的是产品路径的四件事：
 * 1. **不再有白底合成**：`loadOutpaintSource` 按**原图自身像素**建画布、贴 (0,0)，
 *    产出的是原图（PNG 换壳），不是"扩好的整图"；源图短边 >1536 时先等比缩到短边 1536；
 * 2. `pixelParamsToOutpaintOffsets` 把框/偏移折成四个扩边量，**一律 8 的倍数**；
 * 3. 输出**短边** ≤1536、长边 ≤8000，超了**明确报错**（不静默缩；P-452 先短边后长边）；
 * 4. `outpaintSourceScaledSize` 是源图缩放的唯一算法（P-452，预览/判限/提交共用）。
 *
 * jsdom 没有真画布 ⇒ 走注入端口；被测的是"建多大、贴哪儿、算成哪四个数"。
 */

import { describe, expect, it, vi } from "vitest";
import {
  MAX_OUTPAINT_OUTPUT_SHORT_SIDE,
  OUTPAINT_ALIGNMENT,
  type OutpaintCompositePort,
  blobToDataUri,
  loadOutpaintSource,
  measureImageSize,
  outpaintOutputSize,
  outpaintSourceScaledSize,
  pixelParamsToOutpaintOffsets,
} from "./outpaintComposite";
import { MAX_OUTPAINT_OUTPUT_LONGEST } from "./outpaintGeometry";

interface Call {
  op: string;
  args: unknown[];
}

function fakePort(
  options: {
    context?: boolean;
    imageSize?: { naturalWidth: number; naturalHeight: number };
  } = {},
): {
  port: OutpaintCompositePort;
  calls: Call[];
  canvasSize: { width: number; height: number } | null;
} {
  const calls: Call[] = [];
  const state: { canvasSize: { width: number; height: number } | null } = { canvasSize: null };
  const imageSize = options.imageSize ?? { naturalWidth: 1001, naturalHeight: 701 };
  const port: OutpaintCompositePort = {
    async loadImage(url: string) {
      calls.push({ op: "loadImage", args: [url] });
      return imageSize;
    },
    createCanvas(width: number, height: number) {
      state.canvasSize = { width, height };
      calls.push({ op: "createCanvas", args: [width, height] });
      return {
        getContext(kind: string) {
          calls.push({ op: "getContext", args: [kind] });
          if (options.context === false) return null;
          return {
            set fillStyle(value: string) {
              calls.push({ op: "fillStyle", args: [value] });
            },
            fillRect(x: number, y: number, w: number, h: number) {
              calls.push({ op: "fillRect", args: [x, y, w, h] });
            },
            drawImage(image: unknown, x: number, y: number, w?: number, h?: number) {
              calls.push({ op: "drawImage", args: [image, x, y, w, h] });
            },
          };
        },
        async toPngBlob() {
          calls.push({ op: "toPngBlob", args: [] });
          return new Blob(["png"], { type: "image/png" });
        },
      };
    },
  };
  return {
    port,
    calls,
    get canvasSize() {
      return state.canvasSize;
    },
  };
}

/** 1024×768 的默认框（原图大小、无扩边）。 */
const DEFAULT_PARAMS = { targetWidth: 1024, targetHeight: 768, offsetX: 0, offsetY: 0 };

describe("loadOutpaintSource：原图换壳（不铺白底、不扩边、不缩放）", () => {
  it("★ 按**原图自身像素**建画布，图贴 (0,0)，没有铺底", async () => {
    const fake = fakePort();
    const source = await loadOutpaintSource("http://x/a.png", fake.port);

    expect(fake.canvasSize).toEqual({ width: 1001, height: 701 });
    const ops = fake.calls.map((call) => call.op);
    // loadImage → createCanvas → getContext → drawImage → toPngBlob
    expect(ops).toEqual(["loadImage", "createCanvas", "getContext", "drawImage", "toPngBlob"]);
    expect(ops).not.toContain("fillRect"), "产品路径不许再铺白底（P-252 的根因）";
    expect(ops).not.toContain("fillStyle");
    expect(fake.calls.find((call) => call.op === "drawImage")?.args.slice(1)).toEqual([0, 0, undefined, undefined]);
    expect(source.width).toBe(1001);
    expect(source.height).toBe(701);
    expect(source.imageDataUri.startsWith("data:image/png;base64,")).toBe(true);
  });

  it("拿不到 2d 上下文 ⇒ 当场报错（不把空画布发出去）", async () => {
    const fake = fakePort({ context: false });
    await expect(loadOutpaintSource("http://x/a.png", fake.port)).rejects.toThrow(/2d 上下文/);
  });

  it("★ 防御：地址为空串 ⇒ 不发（回文说清是地址那格）", async () => {
    const fake = fakePort();
    await expect(loadOutpaintSource("   ", fake.port)).rejects.toThrow(/地址/);
    expect(fake.calls).toEqual([]);
  });
});

describe("pixelParamsToOutpaintOffsets：框＋偏移 ⇒ 四个扩边量（8 的倍数）", () => {
  it("★ 缺省框（原图大小、无偏移）⇒ 四个 0", () => {
    expect(pixelParamsToOutpaintOffsets(DEFAULT_PARAMS, 1024, 768)).toEqual({
      left: 0,
      top: 0,
      right: 0,
      bottom: 0,
    });
  });

  it("★ 1:1 放大 1.5x ⇒ 左上各 256/384，右下补到 1536×1536", () => {
    // rect {x:-0.25,y:-0.5,w:1.5,h:2} × 1024×768 ⇒ target 1536×1536、贴 (256,384)。
    const offsets = pixelParamsToOutpaintOffsets(
      { targetWidth: 1536, targetHeight: 1536, offsetX: 256, offsetY: 384 },
      1024,
      768,
    );
    expect(offsets).toEqual({ left: 256, top: 384, right: 256, bottom: 384 });
    expect(outpaintOutputSize(offsets, 1024, 768)).toEqual({ width: 1536, height: 1536 });
  });

  it("★ 源图宽高不是 8 的倍数 ⇒ 四个量按 8 对齐，最终尺寸由 8 向下取整后的源图决定", () => {
    // 源图 1001×701（floor8＝1000×696），目标 1300×900、贴 (100,50)。
    const offsets = pixelParamsToOutpaintOffsets(
      { targetWidth: 1300, targetHeight: 900, offsetX: 100, offsetY: 50 },
      1001,
      701,
    );
    expect(offsets).toEqual({ left: 96, top: 48, right: 208, bottom: 152 });
    for (const value of Object.values(offsets)) {
      expect(value % OUTPAINT_ALIGNMENT).toBe(0);
    }
    expect(outpaintOutputSize(offsets, 1001, 701)).toEqual({ width: 1304, height: 896 });
  });

  it("★ 源图不是 8 的倍数且该侧无扩边 ⇒ 最少补 8px，源区不被裁掉", () => {
    const offsets = pixelParamsToOutpaintOffsets(
      { targetWidth: 1001, targetHeight: 701, offsetX: 0, offsetY: 0 },
      1001,
      701,
    );
    expect(offsets).toEqual({ left: 0, top: 0, right: 8, bottom: 8 });
    expect(outpaintOutputSize(offsets, 1001, 701)).toEqual({ width: 1008, height: 704 });
  });

  it("★ 输出短边超过 1536 ⇒ 明确报错（不静默缩）", () => {
    expect(() =>
      pixelParamsToOutpaintOffsets(
        { targetWidth: 2048, targetHeight: 2048, offsetX: 512, offsetY: 640 },
        1024,
        768,
      ),
    ).toThrow(new RegExp(String(MAX_OUTPAINT_OUTPUT_SHORT_SIDE)));
  });

  it("★ 防御：源图尺寸非正／参数非有限数 ⇒ 当场报错，不许把坏值算成扩边", () => {
    expect(() => pixelParamsToOutpaintOffsets(DEFAULT_PARAMS, 0, 768)).toThrow(/sourceWidth/);
    expect(() => pixelParamsToOutpaintOffsets(DEFAULT_PARAMS, 1024, Number.NaN)).toThrow(
      /sourceHeight/,
    );
    expect(() =>
      pixelParamsToOutpaintOffsets({ ...DEFAULT_PARAMS, targetWidth: Number.POSITIVE_INFINITY }, 1024, 768),
    ).toThrow(/targetWidth/);
  });
});

describe("P-452：源图短边超 1536 自动等比缩 / 输出短边判限", () => {
  it("P1 2736×1536（短边正好上限）⇒ 原样不缩", () => {
    expect(outpaintSourceScaledSize(2736, 1536)).toEqual({
      width: 2736,
      height: 1536,
      scale: 1,
      scaled: false,
    });
  });

  it("P2 3000×2000（横图）⇒ 2304×1536", () => {
    const size = outpaintSourceScaledSize(3000, 2000);
    expect(size.width).toBe(2304);
    expect(size.height).toBe(MAX_OUTPAINT_OUTPUT_SHORT_SIDE);
    expect(size.scaled).toBe(true);
    expect(size.scale).toBeCloseTo(0.768, 10);
  });

  it("P3 2000×3000（竖图）⇒ 1536×2304", () => {
    expect(outpaintSourceScaledSize(2000, 3000)).toMatchObject({
      width: MAX_OUTPAINT_OUTPUT_SHORT_SIDE,
      height: 2304,
      scaled: true,
    });
  });

  it("P4 2048×2048（方图）⇒ 1536×1536", () => {
    expect(outpaintSourceScaledSize(2048, 2048)).toMatchObject({
      width: 1536,
      height: 1536,
      scaled: true,
    });
  });

  it("P5 3840×2160 ⇒ 长边 round 后 snap 到 8 的倍数（2728×1536）", () => {
    expect(outpaintSourceScaledSize(3840, 2160)).toMatchObject({
      width: 2728,
      height: 1536,
      scaled: true,
    });
  });

  it("P6 1000×2000（短边 1000）⇒ 原样不缩", () => {
    expect(outpaintSourceScaledSize(1000, 2000)).toEqual({
      width: 1000,
      height: 2000,
      scale: 1,
      scaled: false,
    });
  });

  it("P7 loadOutpaintSource：3000×2000 ⇒ 画布 2304×1536、drawImage 五参、无铺底", async () => {
    const fake = fakePort({ imageSize: { naturalWidth: 3000, naturalHeight: 2000 } });
    const source = await loadOutpaintSource("http://x/a.png", fake.port);

    expect(fake.canvasSize).toEqual({ width: 2304, height: 1536 });
    const ops = fake.calls.map((call) => call.op);
    expect(ops).not.toContain("fillRect");
    expect(ops).not.toContain("fillStyle");
    expect(fake.calls.find((call) => call.op === "drawImage")?.args.slice(1)).toEqual([
      0,
      0,
      2304,
      1536,
    ]);
    expect(source.width).toBe(2304);
    expect(source.height).toBe(1536);
  });

  it("P8 loadOutpaintSource：2736×1536 ⇒ 画布原样、drawImage 两参", async () => {
    const fake = fakePort({ imageSize: { naturalWidth: 2736, naturalHeight: 1536 } });
    const source = await loadOutpaintSource("http://x/a.png", fake.port);

    expect(fake.canvasSize).toEqual({ width: 2736, height: 1536 });
    expect(fake.calls.find((call) => call.op === "drawImage")?.args.slice(1)).toEqual([
      0,
      0,
      undefined,
      undefined,
    ]);
    expect(source.width).toBe(2736);
    expect(source.height).toBe(1536);
  });

  it("P9 2736×1536 默认框 ⇒ offsets 全 0、输出 2736×1536（放行）", () => {
    const offsets = pixelParamsToOutpaintOffsets(
      { targetWidth: 2736, targetHeight: 1536, offsetX: 0, offsetY: 0 },
      2736,
      1536,
    );
    expect(offsets).toEqual({ left: 0, top: 0, right: 0, bottom: 0 });
    expect(outpaintOutputSize(offsets, 2736, 1536)).toEqual({ width: 2736, height: 1536 });
  });

  it("P10 2736×1536 放大 2x ⇒ 输出 5472×3072，短边 3072 超 1536 ⇒ 明确报错", () => {
    let message = "";
    try {
      pixelParamsToOutpaintOffsets(
        { targetWidth: 5472, targetHeight: 3072, offsetX: 0, offsetY: 0 },
        2736,
        1536,
      );
    } catch (error) {
      message = error instanceof Error ? error.message : String(error);
    }
    expect(message).toContain("输出短边 3072");
    expect(message).toContain(String(MAX_OUTPAINT_OUTPUT_SHORT_SIDE));
    expect(message).toContain("5472×3072");
  });

  it("P11 10000×1000 默认框 ⇒ 长边 10000 超 8000 ⇒ 明确报错", () => {
    let message = "";
    try {
      pixelParamsToOutpaintOffsets(
        { targetWidth: 10000, targetHeight: 1000, offsetX: 0, offsetY: 0 },
        10000,
        1000,
      );
    } catch (error) {
      message = error instanceof Error ? error.message : String(error);
    }
    expect(message).toContain("输出长边 10000");
    expect(message).toContain(String(MAX_OUTPAINT_OUTPUT_LONGEST));
    expect(message).toContain("10000×1000");
  });

  it("P12 8000×1536 默认框 ⇒ 恰好 8000×1536 放行（长边边界）", () => {
    const offsets = pixelParamsToOutpaintOffsets(
      { targetWidth: 8000, targetHeight: 1536, offsetX: 0, offsetY: 0 },
      8000,
      1536,
    );
    expect(outpaintOutputSize(offsets, 8000, 1536)).toEqual({ width: 8000, height: 1536 });
  });

  it("P13 2048×2048 默认框 ⇒ 短边 2048 超 1536 ⇒ 报错", () => {
    expect(() =>
      pixelParamsToOutpaintOffsets(
        { targetWidth: 2048, targetHeight: 2048, offsetX: 0, offsetY: 0 },
        2048,
        2048,
      ),
    ).toThrow(/输出短边 2048.*1536/);
  });

  it("P14 10000×10000 两个上限同时超 ⇒ 先报短边（G4 顺序钉死）", () => {
    let message = "";
    try {
      pixelParamsToOutpaintOffsets(
        { targetWidth: 10000, targetHeight: 10000, offsetX: 0, offsetY: 0 },
        10000,
        10000,
      );
    } catch (error) {
      message = error instanceof Error ? error.message : String(error);
    }
    expect(message).toContain("输出短边");
    expect(message).not.toContain("输出长边");
  });

  it("P15 2000×12000 ⇒ 缩后 1536×9216（短边合规、长边 >8000）⇒ 只报长边", () => {
    // 覆盖缺口（e1 复核补）：高窄图缩放后短边正好 1536，不能再误报短边；
    // 这一格钉住「先短边后长边」的判定顺序。
    const source = outpaintSourceScaledSize(2000, 12000);
    expect(source).toMatchObject({ width: 1536, height: 9216, scaled: true });
    let message = "";
    try {
      pixelParamsToOutpaintOffsets(
        { targetWidth: source.width, targetHeight: source.height, offsetX: 0, offsetY: 0 },
        source.width,
        source.height,
      );
    } catch (error) {
      message = error instanceof Error ? error.message : String(error);
    }
    expect(message).toContain("输出长边 9216");
    expect(message).toContain(String(MAX_OUTPAINT_OUTPUT_LONGEST));
    expect(message).not.toContain("输出短边");
  });
});

describe("measureImageSize：模式层量源图尺寸那一跳", () => {
  it("读到 naturalWidth/Height 就回它（这一格是几何折算的原点）", async () => {
    const fake = fakePort();
    await expect(measureImageSize("http://x/a.png", fake.port)).resolves.toEqual({
      width: 1001,
      height: 701,
    });
  });

  it("★ 尺寸是 0（不是图／读坏了）⇒ 当场报错，不许把 0 带进几何", async () => {
    const zeroPort: OutpaintCompositePort = {
      async loadImage() {
        return { naturalWidth: 0, naturalHeight: 0 };
      },
      createCanvas() {
        throw new Error("不该走到建画布这一步");
      },
    };
    await expect(measureImageSize("http://x/a.png", zeroPort)).rejects.toThrow(/尺寸是 0/);
  });
});

describe("blobToDataUri：原图换壳要变成 image_data_uri 才发得出", () => {
  it("PNG blob ⇒ data:image/png;base64,…", async () => {
    const uri = await blobToDataUri(new Blob(["png-bytes"], { type: "image/png" }));
    expect(uri.startsWith("data:image/png;base64,")).toBe(true);
    expect(uri.length).toBeGreaterThan("data:image/png;base64,".length);
  });

  it("★ 读失败不静默：把 FileReader 的错误抛出去", async () => {
    const original = globalThis.FileReader;
    class FailingReader {
      error: unknown = new Error("boom");
      result: string | null = null;
      onerror: (() => void) | null = null;
      onload: (() => void) | null = null;
      readAsDataURL(): void {
        queueMicrotask(() => this.onerror?.());
      }
    }
    vi.stubGlobal("FileReader", FailingReader as unknown as typeof FileReader);
    try {
      await expect(blobToDataUri(new Blob(["x"]))).rejects.toThrow(/boom|读/);
    } finally {
      vi.stubGlobal("FileReader", original);
    }
  });

  it("★ loadOutpaintSource 依赖同一跳：读 blob 失败 ⇒ 整条拒绝，不交半成品", async () => {
    const original = globalThis.FileReader;
    class FailingReader {
      error: unknown = new Error("boom");
      result: string | null = null;
      onerror: (() => void) | null = null;
      onload: (() => void) | null = null;
      readAsDataURL(): void {
        queueMicrotask(() => this.onerror?.());
      }
    }
    vi.stubGlobal("FileReader", FailingReader as unknown as typeof FileReader);
    try {
      await expect(loadOutpaintSource("http://x/a.png", fakePort().port)).rejects.toThrow(/boom|读/);
    } finally {
      vi.stubGlobal("FileReader", original);
    }
  });
});
