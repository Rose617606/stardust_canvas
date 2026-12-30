/** R3「环境」面板（B65）—— 三态、重试、请求纪律、上屏脱敏逐条钉死。
 *
 * 期望值出处＝`EnvironmentPanel.tsx` 的实现契约（2026-10-20 R6）：
 * - 加载态 `role="status"`＋等待上限；成功态总况一行＋四格；失败态 `role="alert"`＋原话＋重试；
 * - 「重新检查」与「重试」走同一支 `load()`；连点只认最后一次回体（`requestSeqRef`）；
 * - `base_url`／`detail`／`hint`／`path`／错误 message 上屏前都过脱敏；字段白名单不整段 JSON；
 * - 面板不写日志、不落 localStorage/sessionStorage。
 *
 * ★ jsdom 不做布局：本件证的是**内容与状态**，不是 520 宽真机版式（归五件套真机走查）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { EnvironmentPanel } from "./EnvironmentPanel";
import type { EnvironmentClient } from "./environmentApi";
import {
  ENVIRONMENT_LOADING_LABEL,
  ENVIRONMENT_LOAD_FAILED,
  ENVIRONMENT_STATUS_MISSING,
  ENVIRONMENT_STATUS_OK,
  type EnvironmentCheck,
  type EnvironmentReport,
} from "./environmentConstants";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function check(overrides: Partial<EnvironmentCheck> = {}): EnvironmentCheck {
  return { ok: true, detail: "就绪", hint: null, ...overrides };
}

function makeReport(overrides: Partial<EnvironmentReport> = {}): EnvironmentReport {
  return {
    ok: true,
    comfyui: {
      ...check(),
      base_url: "http://127.0.0.1:6006",
      base_url_configured: true,
    },
    gpu: check({ detail: "NVIDIA RTX 5090" }),
    vram: { ...check({ detail: "显存 24 GB" }), total_gb: 24, required_gb: 24 },
    ffmpeg: { ...check({ detail: "ffmpeg 可用" }), path: "C:/apps/ffmpeg.exe" },
    ...overrides,
  };
}

function makeClient(getReport: EnvironmentClient["getReport"]): EnvironmentClient {
  return { getReport };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

describe("EnvironmentPanel：三态", () => {
  it("挂载即加载：role=status、写清等待上限、刷新钮暂不可点", () => {
    const pending = deferred<EnvironmentReport>();
    render(<EnvironmentPanel client={makeClient(() => pending.promise)} />);

    const loading = screen.getByTestId("environment-loading");
    expect(loading).toHaveAttribute("role", "status");
    expect(loading).toHaveAttribute("aria-live", "polite");
    expect(loading).toHaveTextContent(ENVIRONMENT_LOADING_LABEL);
    expect(loading).toHaveTextContent("最长约 12 秒");
    expect(screen.getByTestId("environment-refresh")).toBeDisabled();
  });

  it("成功态：总况一句＋四格；全绿时每格「正常」且不显示 hint", async () => {
    const client = makeClient(async () => makeReport());
    render(<EnvironmentPanel client={client} />);

    const summary = await screen.findByTestId("environment-summary");
    expect(summary).toHaveAttribute("role", "status");
    expect(summary).toHaveTextContent("4 项全部就绪");
    expect(screen.queryByTestId("environment-loading")).toBeNull();

    for (const id of ["comfyui", "gpu", "vram", "ffmpeg"]) {
      expect(screen.getByTestId(`environment-check-${id}`)).toBeInTheDocument();
      expect(screen.getByTestId(`environment-status-${id}`)).toHaveTextContent(
        ENVIRONMENT_STATUS_OK,
      );
      expect(screen.queryByTestId(`environment-hint-${id}`)).toBeNull();
    }
    // 诊断值只给 ComfyUI 地址与 ffmpeg 路径两枚；完整（已脱敏）值同时在 title 上。
    expect(screen.getByTestId("environment-diagnostic-comfyui")).toHaveTextContent(
      "http://127.0.0.1:6006",
    );
    expect(screen.getByTestId("environment-diagnostic-ffmpeg")).toHaveTextContent(
      "C:/apps/ffmpeg.exe",
    );
    expect(screen.getByTestId("environment-diagnostic-comfyui")).toHaveAttribute(
      "title",
      "http://127.0.0.1:6006",
    );
  });

  it("P-362：默认兜底（base_url_configured=false）不画 6006 地址行", async () => {
    const report = makeReport({
      ok: false,
      comfyui: {
        ...check({
          ok: false,
          detail: "ComfyUI 未响应",
          hint: "程序自带的 ComfyUI 只监听 127.0.0.1:18188",
        }),
        base_url: "http://127.0.0.1:6006",
        base_url_configured: false,
      },
    });
    render(<EnvironmentPanel client={makeClient(async () => report)} />);

    await screen.findByTestId("environment-summary");
    expect(screen.queryByTestId("environment-diagnostic-comfyui")).toBeNull();
    expect(screen.getByTestId("environment-check-comfyui")).not.toHaveTextContent("6006");
  });

  it("P-362：显式配置外部地址（base_url_configured=true）显示该地址", async () => {
    const report = makeReport({
      ok: false,
      comfyui: {
        ...check({
          ok: false,
          detail: "ComfyUI 未响应",
          hint: "试的是 http://10.0.0.5:8188/system_stats",
        }),
        base_url: "http://10.0.0.5:8188",
        base_url_configured: true,
      },
    });
    render(<EnvironmentPanel client={makeClient(async () => report)} />);

    await screen.findByTestId("environment-summary");
    expect(screen.getByTestId("environment-diagnostic-comfyui")).toHaveTextContent(
      "http://10.0.0.5:8188",
    );
    expect(screen.getByTestId("environment-check-comfyui")).not.toHaveTextContent("18188");
  });

  it("P-362：判据只认 base_url_configured，不按 base_url 值猜（显式 6006 仍显示）", async () => {
    const report = makeReport({
      comfyui: {
        ...check(),
        base_url: "http://127.0.0.1:6006",
        base_url_configured: true,
      },
    });
    render(<EnvironmentPanel client={makeClient(async () => report)} />);

    await screen.findByTestId("environment-summary");
    expect(screen.getByTestId("environment-diagnostic-comfyui")).toHaveTextContent(
      "http://127.0.0.1:6006",
    );
  });

  it("旧回体没有 base_url_configured（undefined）时保持原行为：显示地址", async () => {
    const report = makeReport({
      comfyui: { ...check(), base_url: "http://127.0.0.1:6006" },
    });
    render(<EnvironmentPanel client={makeClient(async () => report)} />);

    await screen.findByTestId("environment-summary");
    expect(screen.getByTestId("environment-diagnostic-comfyui")).toHaveTextContent(
      "http://127.0.0.1:6006",
    );
  });

  it("部分探针失败：总况按缺项计数，缺的那格「缺失」并显示可执行的 hint", async () => {
    const report = makeReport({
      ok: false,
      comfyui: {
        ...check({ ok: false, detail: "ComfyUI 未响应", hint: "启动 ComfyUI：http://127.0.0.1:6006" }),
        base_url: "http://127.0.0.1:6006",
      },
      vram: {
        ...check({ ok: false, detail: "显存 16 GB", hint: "本地轨至少需要 24 GB" }),
        total_gb: 16,
        required_gb: 24,
      },
      ffmpeg: {
        ...check({ ok: false, detail: "未找到 ffmpeg", hint: "安装 ffmpeg 并加入 PATH" }),
        path: null,
      },
    });
    render(<EnvironmentPanel client={makeClient(async () => report)} />);

    const summary = await screen.findByTestId("environment-summary");
    expect(summary).toHaveTextContent("3 项需要处理（共 4 项）");
    for (const id of ["comfyui", "vram", "ffmpeg"]) {
      expect(screen.getByTestId(`environment-status-${id}`)).toHaveTextContent(
        ENVIRONMENT_STATUS_MISSING,
      );
      expect(screen.getByTestId(`environment-hint-${id}`)).toHaveTextContent("怎么处理：");
    }
    expect(screen.getByTestId("environment-hint-comfyui")).toHaveTextContent(
      "启动 ComfyUI",
    );
    // 全绿的那格不显示「缺失」，也不该有 hint。
    expect(screen.getByTestId("environment-status-gpu")).toHaveTextContent(ENVIRONMENT_STATUS_OK);
    expect(screen.queryByTestId("environment-hint-gpu")).toBeNull();
    // 没解析到 ffmpeg ⇒ path=null ⇒ 不画路径行。
    expect(screen.queryByTestId("environment-diagnostic-ffmpeg")).toBeNull();
  });

  it("连不上本地服务（Failed to fetch）⇒ 中文人话（P-261）", async () => {
    const getReport = vi
      .fn<EnvironmentClient["getReport"]>()
      .mockRejectedValue(new TypeError("Failed to fetch"));
    render(<EnvironmentPanel client={makeClient(getReport)} />);

    const alert = await screen.findByTestId("environment-error");
    expect(alert).toHaveTextContent("连不上本地服务——确认它还在运行，然后重试。");
    expect(alert).not.toHaveTextContent("Failed to fetch");
  });

  it("失败态：role=alert＋脱敏后的原话＋重试；重试成功切回成功态", async () => {
    const getReport = vi
      .fn<EnvironmentClient["getReport"]>()
      .mockRejectedValueOnce(
        new Error(
          "environment request failed: http://user:pass@10.0.0.5:6006/?token=SECRET",
        ),
      )
      .mockResolvedValueOnce(makeReport());
    render(<EnvironmentPanel client={makeClient(getReport)} />);

    const alert = await screen.findByTestId("environment-error");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent(ENVIRONMENT_LOAD_FAILED);
    // 错误 message 也过同一支脱敏（B65 的缝就在这）。
    expect(alert).toHaveTextContent("http://***@10.0.0.5:6006/?…");
    expect(alert).not.toHaveTextContent("SECRET");
    expect(alert).not.toHaveTextContent("user:pass");

    fireEvent.click(screen.getByTestId("environment-retry"));
    expect(await screen.findByTestId("environment-summary")).toHaveTextContent(
      "4 项全部就绪",
    );
    expect(getReport).toHaveBeenCalledTimes(2);
  });
});

describe("EnvironmentPanel：上屏脱敏与请求纪律", () => {
  it("成功态也不把 base_url/detail/hint/path 里的凭据与用户名原样上屏", async () => {
    const report = makeReport({
      ok: false,
      comfyui: {
        ...check({
          ok: false,
          detail: "token: SECRET-DETAIL",
          hint: "打开 http://user:pass@10.0.0.5:6006/?token=SECRET-HINT#frag",
        }),
        base_url: "http://user:pass@10.0.0.5:6006/?token=SECRET-BASE#frag",
      },
      vram: {
        ...check({ ok: false, detail: "C:\\Users\\alice\\vram.log", hint: null }),
        total_gb: 16,
        required_gb: 24,
      },
      ffmpeg: {
        ...check({ ok: true, detail: "ffmpeg 可用", hint: null }),
        path: "C:\\Users\\alice\\ffmpeg.exe",
      },
    });
    render(<EnvironmentPanel client={makeClient(async () => report)} />);
    await screen.findByTestId("environment-summary");

    const bodyText = document.body.textContent ?? "";
    for (const secret of ["SECRET-DETAIL", "SECRET-HINT", "SECRET-BASE", "user:pass", "alice"]) {
      expect(bodyText, `上屏不该出现 ${secret}`).not.toContain(secret);
    }
    expect(screen.getByTestId("environment-diagnostic-comfyui")).toHaveTextContent(
      "http://***@10.0.0.5:6006/?…#…",
    );
    expect(screen.getByTestId("environment-diagnostic-ffmpeg")).toHaveTextContent(
      "C:\\Users\\***\\ffmpeg.exe",
    );
    expect(screen.getByTestId("environment-check-comfyui")).toHaveTextContent("token: ***");
    expect(screen.getByTestId("environment-hint-comfyui")).toHaveTextContent(
      "http://***@10.0.0.5:6006/?…#…",
    );
    expect(screen.getByTestId("environment-check-vram")).toHaveTextContent("C:\\Users\\***\\vram.log");
  });

  it("不写日志、不落 localStorage/sessionStorage", async () => {
    const consoleSpies = [
      vi.spyOn(console, "log"),
      vi.spyOn(console, "info"),
      vi.spyOn(console, "warn"),
      vi.spyOn(console, "error"),
      vi.spyOn(console, "debug"),
    ];
    const storageSpy = vi.spyOn(Storage.prototype, "setItem");

    const okClient = makeClient(async () => makeReport());
    const first = render(<EnvironmentPanel client={okClient} />);
    await screen.findByTestId("environment-summary");
    first.unmount();

    const errorClient = makeClient(async () => {
      throw new Error("environment request failed: boom");
    });
    render(<EnvironmentPanel client={errorClient} />);
    await screen.findByTestId("environment-error");

    for (const spy of consoleSpies) {
      expect(spy, `${spy.getMockName()} 不该被调用`).not.toHaveBeenCalled();
    }
    expect(storageSpy).not.toHaveBeenCalled();
  });

  it("「重新检查」走同一支 load：立即回加载态，回体后换新报告", async () => {
    const refreshed = makeReport({
      ok: false,
      gpu: check({ ok: false, detail: "nvidia-smi 超时", hint: "检查显卡驱动" }),
    });
    const getReport = vi
      .fn<EnvironmentClient["getReport"]>()
      .mockResolvedValueOnce(makeReport())
      .mockResolvedValueOnce(refreshed);
    render(<EnvironmentPanel client={makeClient(getReport)} />);
    await screen.findByTestId("environment-summary");

    fireEvent.click(screen.getByTestId("environment-refresh"));
    expect(screen.getByTestId("environment-loading")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByTestId("environment-summary")).toHaveTextContent(
        "1 项需要处理（共 4 项）",
      ),
    );
    expect(getReport).toHaveBeenCalledTimes(2);
  });

  it("连发两次只认最后一次回体（先发后到不覆盖新结果）", async () => {
    const first = deferred<EnvironmentReport>();
    const second = deferred<EnvironmentReport>();
    const firstClient = makeClient(() => first.promise);
    const secondClient = makeClient(() => second.promise);

    const { rerender } = render(<EnvironmentPanel client={firstClient} />);
    // 父级换了 client 引用 ⇒ effect 再发一次；第一次仍在飞。
    rerender(<EnvironmentPanel client={secondClient} />);

    await act(async () => {
      second.resolve(makeReport());
    });
    await screen.findByTestId("environment-summary");
    expect(screen.getByTestId("environment-summary")).toHaveTextContent("4 项全部就绪");

    // 旧请求晚到：ignored（requestSeqRef），不得把屏幕改回失败态。
    await act(async () => {
      first.resolve(
        makeReport({
          ok: false,
          comfyui: { ...check({ ok: false, detail: "旧结果", hint: "旧 hint" }), base_url: "http://old" },
        }),
      );
    });
    expect(screen.getByTestId("environment-summary")).toHaveTextContent("4 项全部就绪");
    expect(screen.queryByTestId("environment-error")).toBeNull();
  });
});
