/** preview-slot 的单元直测：宽度桶边界 + 槽组件契约。
 *
 * 为什么单列一个文件：消费者测试都是"整卡场景"级，displayWidth 只有 48/240/480
 * 这些**不在桶上**的取值——`thumbnailWidthOf` 的 `<=` 改成 `<` 时全绿（变异 K2
 * 0F 实测），宽度桶这条核心算术没有任何一条直接钉住边界。本文件对每个桶的
 * 「恰好等于 / 桶−1 / 桶+1」三格分别断言 URL 的 `w` 参数，其中**恰好等于桶**
 * 那一格就是 `<=` 与 `<` 的唯一分水岭（末桶 2048 因封顶回落而两写同值，单独注明）。
 *
 * 未覆盖登记（不硬造）：
 * - `THUMBNAIL_WIDTH_SUPPORTED = false` 分支不可注入：它是模块内局部常量，
 *   `withThumbnailWidth` 直接读局部绑定，ESM 命名空间上的 spy 改不到它；
 *   产品件本批锁死，不为此加导出/依赖注入。该分支的变异（常量取反）已有现成
 *   用例咬住（变异 K3 多例红），缺口只在"开关为假"这一支的显式断言。
 * - `PreviewImage` 的 `placeholder` 行为由项目卡消费者测试覆盖，本文件不重复。
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  PREVIEW_FAILED_TEXT,
  PreviewFallback,
  PreviewFrame,
  PreviewImage,
  THUMBNAIL_WIDTH_SUPPORTED,
  withThumbnailWidth,
} from "./preview-slot";

/** 与产品同一组桶；测试独立抄一份，产品改桶而测试未同步时会立刻红。 */
const THUMBNAIL_WIDTH_BUCKETS = [64, 128, 256, 512, 1024, 2048] as const;
const LARGEST_BUCKET = THUMBNAIL_WIDTH_BUCKETS[THUMBNAIL_WIDTH_BUCKETS.length - 1];
const SAMPLE_URL = "https://example.test/media/photo.png";

/** jsdom 默认 DPR=1；显式写死，避免环境差异让桶读数漂移。 */
function setDevicePixelRatio(value: number): void {
  Object.defineProperty(window, "devicePixelRatio", {
    configurable: true,
    value,
  });
}

/** 走公开 API（`thumbnailWidthOf` 未导出），读生成 URL 的 `w` 参数。 */
function widthParamFor(displayWidth: number): string | null {
  return new URL(withThumbnailWidth(SAMPLE_URL, displayWidth)).searchParams.get(
    "w",
  );
}

afterEach(() => {
  // 先复原全局，再清 DOM——SSR 用例会把 window 短暂置为 undefined。
  vi.unstubAllGlobals();
  cleanup();
  setDevicePixelRatio(1);
});

describe("withThumbnailWidth 宽度桶边界", () => {
  beforeEach(() => setDevicePixelRatio(1));

  it.each(THUMBNAIL_WIDTH_BUCKETS)(
    "displayWidth 恰好等于桶 %i 时选该桶（<= 边界）",
    (bucket) => {
      expect(widthParamFor(bucket)).toBe(String(bucket));
    },
  );

  it.each(THUMBNAIL_WIDTH_BUCKETS)(
    "displayWidth 为桶 %i 前 1px 时仍选该桶",
    (bucket) => {
      expect(widthParamFor(bucket - 1)).toBe(String(bucket));
    },
  );

  it.each(THUMBNAIL_WIDTH_BUCKETS)(
    "displayWidth 为桶 %i 后 1px 时落到下一个桶（末桶封顶）",
    (bucket) => {
      const expected =
        THUMBNAIL_WIDTH_BUCKETS.find((candidate) => bucket + 1 <= candidate) ??
        LARGEST_BUCKET;
      expect(widthParamFor(bucket + 1)).toBe(String(expected));
    },
  );

  it("末桶 2048 恰好相等与超出后的封顶同为 2048（`<=`/`<` 在此不可区分）", () => {
    expect(widthParamFor(LARGEST_BUCKET)).toBe(String(LARGEST_BUCKET));
    expect(widthParamFor(LARGEST_BUCKET + 1)).toBe(String(LARGEST_BUCKET));
    expect(widthParamFor(4096)).toBe(String(LARGEST_BUCKET));
  });

  it("小数按物理宽向上取整后再进桶（63.5 → 64；64.1 → 128）", () => {
    expect(widthParamFor(63.5)).toBe("64");
    expect(widthParamFor(64.1)).toBe("128");
  });

  it("空 URL 原样返回，不追加参数", () => {
    expect(withThumbnailWidth("", 480)).toBe("");
  });
});

describe("withThumbnailWidth DPR 与极端输入", () => {
  beforeEach(() => setDevicePixelRatio(1));

  it("DPR=2 按物理宽取桶（100 × 2 = 200 → 256）", () => {
    setDevicePixelRatio(2);
    expect(widthParamFor(100)).toBe("256");
  });

  it("DPR=2 时恰好落在桶上仍选该桶（32 × 2 = 64）", () => {
    setDevicePixelRatio(2);
    expect(widthParamFor(32)).toBe("64");
  });

  it("DPR=3 封顶按 2 算（200 × 3 = 600 → 若未封顶会进 1024，封顶后 400 → 512）", () => {
    setDevicePixelRatio(3);
    expect(widthParamFor(200)).toBe("512");
  });

  it("DPR=0 按 1 算（`|| 1` 兜底）", () => {
    setDevicePixelRatio(0);
    expect(widthParamFor(100)).toBe("128");
  });

  it("无 window（SSR/预渲染）时 DPR 按 1 算", () => {
    setDevicePixelRatio(2);
    vi.stubGlobal("window", undefined);
    try {
      // DPR=2 会得到 256；只有走 window === undefined 分支（DPR=1）才是 128。
      expect(widthParamFor(100)).toBe("128");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("NaN 与 Infinity 落到最大桶", () => {
    expect(widthParamFor(Number.NaN)).toBe(String(LARGEST_BUCKET));
    expect(widthParamFor(Number.POSITIVE_INFINITY)).toBe(String(LARGEST_BUCKET));
  });

  it("负数与 0 按最小 1px 取首个桶", () => {
    expect(widthParamFor(-10)).toBe("64");
    expect(widthParamFor(0)).toBe("64");
  });

  it("缩略开关导出值为开（关分支不可注入，见文件头注登记）", () => {
    expect(THUMBNAIL_WIDTH_SUPPORTED).toBe(true);
  });
});

describe("PreviewFrame 槽结构", () => {
  it("fill 槽不套比例壳：根节点直接挂子节点，状态锚仍在根上", () => {
    render(
      <PreviewFrame
        ratio="fill"
        className="size-10"
        dataTestId="frame"
        dataCoverState="idle"
      >
        <span data-testid="child" />
      </PreviewFrame>,
    );
    const root = screen.getByTestId("frame");
    expect(root.tagName).toBe("DIV");
    expect(root).toHaveAttribute("data-cover-state", "idle");
    expect(root).toHaveClass("relative", "overflow-hidden", "bg-muted", "size-10");
    expect(root.style.paddingBottom).toBe("");
    expect(screen.getByTestId("child").parentElement).toBe(root);
  });

  it("16/9 槽套比例壳：子节点落在 absolute inset-0 包层，比例落为 56.25%", () => {
    render(
      <PreviewFrame ratio="16/9" dataTestId="frame">
        <span data-testid="child" />
      </PreviewFrame>,
    );
    const root = screen.getByTestId("frame");
    expect(root).toHaveClass("relative", "overflow-hidden", "bg-muted");
    const wrapper = screen.getByTestId("child").parentElement;
    expect(wrapper).not.toBeNull();
    if (wrapper === null) throw new Error("子节点必须挂在比例壳的包层里");
    expect(wrapper).toHaveClass("absolute", "inset-0");
    expect(wrapper.parentElement).toBe(root);
    // 比例撑高在今天挂在 Radix 的外层壳上（testid/类名落在内层 div）。
    const ratioShell = root.parentElement;
    expect(ratioShell).not.toBeNull();
    if (ratioShell === null) throw new Error("比例壳必须包住带 testid 的内层");
    expect(ratioShell).toHaveAttribute("data-radix-aspect-ratio-wrapper");
    expect(parseFloat(ratioShell.style.paddingBottom)).toBeCloseTo(56.25, 2);
  });
});

describe("PreviewImage 槽契约", () => {
  beforeEach(() => setDevicePixelRatio(1));

  it("imgTestId 落在真正的 <img> 上，且懒加载/异步解码/不可拖拽保持", () => {
    render(
      <PreviewImage
        src="https://example.test/media/a.png"
        displayWidth={48}
        alt="示例图"
        imgTestId="preview-img"
        fallback={<span data-testid="fallback" />}
      />,
    );
    const image = screen.getByTestId("preview-img");
    expect(image.tagName).toBe("IMG");
    expect(image).toHaveAttribute(
      "src",
      "https://example.test/media/a.png?w=64",
    );
    expect(image).toHaveAttribute("alt", "示例图");
    expect(image).toHaveAttribute("loading", "lazy");
    expect(image).toHaveAttribute("decoding", "async");
    expect(image).toHaveAttribute("draggable", "false");
    expect(image).toHaveClass("opacity-0", "object-cover");
  });

  it("onLoad 后淡入（opacity-100）", () => {
    render(
      <PreviewImage
        src="https://example.test/media/a.png"
        displayWidth={48}
        imgTestId="preview-img"
        fallback={<span />}
      />,
    );
    const image = screen.getByTestId("preview-img");
    fireEvent.load(image);
    expect(image).toHaveClass("opacity-100");
  });

  it("onError 卸载 <img>、回兜底并回调 error", () => {
    const onFallback = vi.fn();
    render(
      <PreviewImage
        src="https://example.test/media/a.png"
        displayWidth={48}
        imgTestId="preview-img"
        onFallback={onFallback}
        fallback={<span data-testid="fallback" />}
      />,
    );
    fireEvent.error(screen.getByTestId("preview-img"));
    expect(onFallback).toHaveBeenCalledTimes(1);
    expect(onFallback).toHaveBeenCalledWith("error");
    expect(screen.queryByTestId("preview-img")).toBeNull();
    expect(screen.getByTestId("fallback")).toBeInTheDocument();
  });

  it("空 src 直接画兜底，且不发 onFallback（empty 档预留）", () => {
    const onFallback = vi.fn();
    render(
      <PreviewImage
        src=""
        displayWidth={48}
        onFallback={onFallback}
        fallback={<span data-testid="fallback" />}
      />,
    );
    expect(screen.getByTestId("fallback")).toBeInTheDocument();
    expect(screen.queryByRole("img")).toBeNull();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it("换源等于重新挂载：新图阶段回到 loading（opacity-0）", () => {
    const { rerender } = render(
      <PreviewImage
        src="https://example.test/media/a.png"
        displayWidth={48}
        imgTestId="preview-img"
        fallback={<span />}
      />,
    );
    fireEvent.load(screen.getByTestId("preview-img"));
    expect(screen.getByTestId("preview-img")).toHaveClass("opacity-100");
    rerender(
      <PreviewImage
        src="https://example.test/media/b.png"
        displayWidth={48}
        imgTestId="preview-img"
        fallback={<span />}
      />,
    );
    expect(screen.getByTestId("preview-img")).toHaveClass("opacity-0");
  });
});

describe("PreviewFallback 文案", () => {
  it("failed 且无 title 时默认补失败文案并走 destructive 色", () => {
    render(<PreviewFallback kind="file" failed />);
    expect(screen.getByText(PREVIEW_FAILED_TEXT)).toHaveClass(
      "text-destructive",
    );
  });
});
