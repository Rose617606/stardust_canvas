/** 「源图 → PNG data URI」那半件 —— 单元测（2026-10-14 框选包）。
 *
 * 钉的是 `loadSourceAsPngBlob`（`handleErase` 第一句）的行为：
 * **按原图自身的像素建画布 → 把原图贴在 (0,0) → 导出 PNG**，并把量到的宽高一起交出来
 * （`aspect_ratio` 那一格要用，省第二趟加载）。
 *
 * jsdom 没有真画布 ⇒ 走注入端口（与 `outpaintComposite.test.ts` 同一种注入法）：
 * 被测的是**建/贴/导出这三件事与它们的次序**，不是浏览器的绘图结果。
 */

import { describe, expect, it } from "vitest";
import {
  type ImageCanvasPort,
  blobToDataUri,
  domImageCanvasPort,
  loadSourceAsPngBlob,
  planSourceDownscale,
} from "./imageCanvasPort";

interface Call {
  op: string;
  args: unknown[];
}

interface Fake {
  readonly port: ImageCanvasPort;
  readonly calls: Call[];
  /** 建画布那一跳记下来的尺寸（没建过是 `null`）。 */
  readonly size: () => { width: number; height: number } | null;
  /** 2d 上下文上的平滑设置（没设过是 `null`；设过就记最终值）。 */
  readonly smoothing: () => { enabled: boolean | undefined; quality: string | undefined } | null;
}

function fakePort(
  options: {
    context?: boolean;
    size?: { naturalWidth: number; naturalHeight: number };
    /** 故意让端口违反自己的契约（回 null）——用来测下游那道闸。 */
    nullBlob?: boolean;
  } = {},
): Fake {
  const calls: Call[] = [];
  let size: { width: number; height: number } | null = null;
  let smoothingContext: {
    imageSmoothingEnabled?: boolean;
    imageSmoothingQuality?: "low" | "medium" | "high";
  } | null = null;
  const port: ImageCanvasPort = {
    async loadImage(url: string) {
      calls.push({ op: "loadImage", args: [url] });
      return options.size ?? { naturalWidth: 640, naturalHeight: 480 };
    },
    createCanvas(width: number, height: number) {
      size = { width, height };
      calls.push({ op: "createCanvas", args: [width, height] });
      const context = {
        fillStyle: "",
        imageSmoothingEnabled: undefined as boolean | undefined,
        imageSmoothingQuality: undefined as "low" | "medium" | "high" | undefined,
        fillRect() {
          calls.push({ op: "fillRect", args: [] });
        },
        drawImage(_image: unknown, x: number, y: number, w?: number, h?: number) {
          calls.push({ op: "drawImage", args: [x, y, w, h] });
        },
      };
      smoothingContext = context;
      return {
        getContext(kind: string) {
          calls.push({ op: "getContext", args: [kind] });
          if (options.context === false) return null;
          return context;
        },
        async toPngBlob(): Promise<Blob> {
          calls.push({ op: "toPngBlob", args: [] });
          if (options.nullBlob === true) {
            // 造假：端口契约不许回 null —— 这里故意违反，测的是下游那道闸认不认。
            return null as unknown as Blob;
          }
          return new Blob(["png"], { type: "image/png" });
        },
      };
    },
  };
  return {
    port,
    calls,
    size: () => size,
    smoothing: () =>
      smoothingContext === null
        ? null
        : {
            enabled: smoothingContext.imageSmoothingEnabled,
            quality: smoothingContext.imageSmoothingQuality,
          },
  };
}

describe("loadSourceAsPngBlob：`handleErase` 的第一句", () => {
  it("★ 按**原图自身的像素**建画布，把图贴在 (0,0)（不缩放、不铺底）", async () => {
    const fake = fakePort({ size: { naturalWidth: 1280, naturalHeight: 720 } });
    await loadSourceAsPngBlob("http://gw/files/media/a.png", fake.port);
    expect(fake.size()).toEqual({ width: 1280, height: 720 });
    expect(fake.calls.map((call) => call.op)).toEqual([
      "loadImage",
      "createCanvas",
      "getContext",
      "drawImage",
      "toPngBlob",
    ]);
    expect(fake.calls.filter((call) => call.op === "drawImage")[0].args).toEqual([
      0,
      0,
      undefined,
      undefined,
    ]);
    // 擦除要的是"原图换了个壳"⇒ 不铺底（与扩图那件铺白底刚好相反）。
    expect(fake.calls.some((call) => call.op === "fillRect")).toBe(false);
  });

  it("★ 宽高跟着 blob 一起交出来（`aspect_ratio` 那一格要用，省第二趟加载）", async () => {
    const fake = fakePort({ size: { naturalWidth: 1280, naturalHeight: 720 } });
    const result = await loadSourceAsPngBlob("http://gw/files/media/a.png", fake.port);
    expect(result.width).toBe(1280);
    expect(result.height).toBe(720);
    expect(result.blob.type).toBe("image/png");
  });

  it("★ 拿不到 2d 上下文 ⇒ 抛（不静默回一张空图）", async () => {
    const fake = fakePort({ context: false });
    await expect(loadSourceAsPngBlob("http://gw/files/media/a.png", fake.port)).rejects.toThrow(
      /2d/,
    );
  });

  it("★ 地址空 ⇒ 抛，且句子说得清是哪一跳", async () => {
    const fake = fakePort();
    await expect(loadSourceAsPngBlob("   ", fake.port)).rejects.toThrow(/地址/);
  });

  it("★ 尺寸是 0 的图 ⇒ 抛（不是当一张 0×0 的画布发出去）", async () => {
    const fake = fakePort({ size: { naturalWidth: 0, naturalHeight: 0 } });
    await expect(loadSourceAsPngBlob("http://gw/files/media/a.png", fake.port)).rejects.toThrow(
      /尺寸/,
    );
  });

  it("★ 导出的不是 blob ⇒ 抛（下游 `image_data_uri` 必填非空，放它过去就是 400 且指向后端）", async () => {
    const fake = fakePort({ nullBlob: true });
    await expect(loadSourceAsPngBlob("http://gw/files/media/a.png", fake.port)).rejects.toThrow(
      /PNG/,
    );
  });
});

describe("planSourceDownscale：重绘前按长边尺寸闸（P-447，方案 1a 前端预缩放）", () => {
  it("★ 8192×4416 长边超 2048 ⇒ 2048×1104（等比、短边四舍五入）", () => {
    expect(planSourceDownscale(8192, 4416, 2048)).toEqual({
      width: 2048,
      height: 1104,
      scaled: true,
    });
  });

  it("★ 长边恰好 2048 ⇒ 原样（不触发，尺寸/画布都不变）", () => {
    expect(planSourceDownscale(2048, 1152, 2048)).toEqual({
      width: 2048,
      height: 1152,
      scaled: false,
    });
  });

  it("★ 长边超 1px 就算超（2049×1000 ⇒ 2048×1000）", () => {
    expect(planSourceDownscale(2049, 1000, 2048)).toEqual({
      width: 2048,
      height: 1000,
      scaled: true,
    });
  });

  it("★ 竖图 4416×8192 ⇒ 1104×2048（缩的是长边，不是宽）", () => {
    expect(planSourceDownscale(4416, 8192, 2048)).toEqual({
      width: 1104,
      height: 2048,
      scaled: true,
    });
  });

  it("★ 方图 3000×3000 ⇒ 2048×2048", () => {
    expect(planSourceDownscale(3000, 3000, 2048)).toEqual({
      width: 2048,
      height: 2048,
      scaled: true,
    });
  });

  it("★ 4:3 与 16:9 两例（简报点名的 4096×3072 / 4096×2304）", () => {
    expect(planSourceDownscale(4096, 3072, 2048)).toEqual({
      width: 2048,
      height: 1536,
      scaled: true,
    });
    expect(planSourceDownscale(4096, 2304, 2048)).toEqual({
      width: 2048,
      height: 1152,
      scaled: true,
    });
  });

  it("★ 短边缩到 0 时兜住 1（画布不能是 0 高）", () => {
    expect(planSourceDownscale(8192, 1, 2048)).toEqual({
      width: 2048,
      height: 1,
      scaled: true,
    });
  });

  it("★ 非法尺寸（0／负／NaN）⇒ 抛错，不造一张 0×0 的画布", () => {
    expect(() => planSourceDownscale(0, 4416, 2048)).toThrow(/尺寸/);
    expect(() => planSourceDownscale(8192, -1, 2048)).toThrow(/尺寸/);
    expect(() => planSourceDownscale(Number.NaN, 4416, 2048)).toThrow(/尺寸/);
    expect(() => planSourceDownscale(8192, 4416, 2048.5)).toThrow(/长边/);
    expect(() => planSourceDownscale(8192.5, 4416, 2048)).toThrow(/尺寸/);
  });
});

describe("loadSourceAsPngBlob：可选 maxLongEdge（P-447 重绘预缩放）；不给＝旧行为逐字不变", () => {
  it("★ 8192×4416 + maxLongEdge=2048 ⇒ 建 2048×1104 画布 ＋ 五参 drawImage ＋ high 平滑", async () => {
    const fake = fakePort({ size: { naturalWidth: 8192, naturalHeight: 4416 } });
    const result = await loadSourceAsPngBlob("http://gw/files/media/big.png", fake.port, {
      maxLongEdge: 2048,
    });
    expect(fake.size()).toEqual({ width: 2048, height: 1104 });
    expect(fake.calls.filter((call) => call.op === "drawImage")[0].args).toEqual([
      0,
      0,
      2048,
      1104,
    ]);
    expect(fake.smoothing()).toEqual({ enabled: true, quality: "high" });
    // 实际发出的 PNG 尺寸 ＋ 原图尺寸（payload.sourceScale 两对都要）。
    expect(result.width).toBe(2048);
    expect(result.height).toBe(1104);
    expect(result.sourceWidth).toBe(8192);
    expect(result.sourceHeight).toBe(4416);
    expect(result.blob.type).toBe("image/png");
  });

  it("★ 2048×1152 + maxLongEdge ⇒ 不缩放：两参 drawImage（旧行为逐字不变）", async () => {
    const fake = fakePort({ size: { naturalWidth: 2048, naturalHeight: 1152 } });
    await loadSourceAsPngBlob("http://gw/files/media/ok.png", fake.port, { maxLongEdge: 2048 });
    expect(fake.size()).toEqual({ width: 2048, height: 1152 });
    expect(fake.calls.filter((call) => call.op === "drawImage")[0].args).toEqual([
      0,
      0,
      undefined,
      undefined,
    ]);
    // 不缩放就不碰平滑设置（旧路径一个字不加）。
    expect(fake.smoothing()).toEqual({ enabled: undefined, quality: undefined });
  });

  it("★ 不给 maxLongEdge ⇒ 8192×4416 也按原图建画布（擦除/文字编辑不吃这个闸）", async () => {
    const fake = fakePort({ size: { naturalWidth: 8192, naturalHeight: 4416 } });
    const result = await loadSourceAsPngBlob("http://gw/files/media/big.png", fake.port);
    expect(fake.size()).toEqual({ width: 8192, height: 4416 });
    expect(fake.calls.filter((call) => call.op === "drawImage")[0].args).toEqual([
      0,
      0,
      undefined,
      undefined,
    ]);
    expect(result.width).toBe(8192);
    expect(result.sourceWidth).toBe(8192);
  });
});

describe("缺省端口＝真 DOM 那三件（不是假件、也不是空实现）", () => {
  it("三件都在（`loadImage` / `createCanvas` / 画布两个方法）", () => {
    expect(typeof domImageCanvasPort.loadImage).toBe("function");
    expect(typeof domImageCanvasPort.createCanvas).toBe("function");
    const handle = domImageCanvasPort.createCanvas(4, 4);
    expect(typeof handle.getContext).toBe("function");
    expect(typeof handle.toPngBlob).toBe("function");
  });

  it("★ jsdom 里 `getContext(\"2d\")` 回 null —— 这就是**端口必须可注入**的那条理由", () => {
    // 本仓 web 的 jsdom 没配 node-canvas ⇒ 真画布这一格在单测里永远是 null。
    // 写在这里当证据：本族的功能测一律走假端口，不靠"浏览器恰好能画"。
    expect(domImageCanvasPort.createCanvas(4, 4).getContext("2d")).toBeNull();
  });
});

describe("blobToDataUri：这一句从扩图那件搬来共用（`blobToDataUri`）", () => {
  it("真 FileReader 读一个 blob ⇒ 拿到 data URI", async () => {
    await expect(blobToDataUri(new Blob(["x"]))).resolves.toContain("data:");
  });
});
