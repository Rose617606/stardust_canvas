/** 「媒体编辑」面板（自建面，#31）—— 单元测（2026-10-11 链B·B14）。
 *
 * 四节：拼接／嵌音／唇形（渲染端零消费者 ⇒ 自建）＋ 转写文本（agent 面
 * 的 F-05，渲染端零直调 ⇒ 自建）。钉的是"填了字段、点了钮 ⇒ 客户端收到什么体"，
 * 以及两条出入口纪律：必填为空前端拦、失败把服务端原话亮出来（role=alert）。
 * 假 client 从 props 注入——**不装被测物**。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor, within } from "@testing-library/react";
import { MediaEditPanel } from "./MediaEditPanel";
import { MediaEditApiError, type MediaEditClient } from "./mediaEditApi";
import { EnvironmentReportProvider } from "../environment/environmentReport";
import type { EnvironmentCheck, EnvironmentReport } from "../environment/environmentConstants";
import { VRAM_WARNING_TESTID } from "../environment/vramWarning";

afterEach(cleanup);

function environmentCheck(overrides: Partial<EnvironmentCheck> = {}): EnvironmentCheck {
  return { ok: true, detail: "就绪", hint: null, ...overrides };
}

function environmentReport(overrides: Partial<EnvironmentReport> = {}): EnvironmentReport {
  return {
    ok: true,
    comfyui: { ...environmentCheck(), base_url: "http://127.0.0.1:6006" },
    gpu: environmentCheck({ detail: "NVIDIA RTX 4090" }),
    vram: {
      ...environmentCheck({ detail: "显存 24 GB" }),
      total_gb: 24,
      required_gb: 24,
    },
    ffmpeg: { ...environmentCheck(), path: "C:/apps/ffmpeg.exe" },
    ...overrides,
  };
}

function renderWithReport(report: EnvironmentReport, client: MediaEditClient) {
  return render(
    <EnvironmentReportProvider value={report}>
      <MediaEditPanel client={client} />
    </EnvironmentReportProvider>,
  );
}

function fakeClient(overrides: Partial<MediaEditClient> = {}): MediaEditClient {
  return {
    removeBackground: vi.fn(),
    eraseImage: vi.fn(),
    enhanceImage: vi.fn(),
    concatenateVideos: vi.fn(async () => ({ ok: true as const, path: "output_files/edit/merged.mp4" })),
    embedAudio: vi.fn(async () => ({ ok: true as const, path: "output_files/edit/embedded.mp4" })),
    extractAudio: vi.fn(),
    asr: vi.fn(async () => ({ ok: true as const, text: "你好", segments: [] })),
    asrMediaKit: vi.fn(),
    asrWhisper: vi.fn(),
    lipSync: vi.fn(async () => ({ ok: true as const, path: "output_files/edit/lip.mp4" })),
    redrawImage: vi.fn(),
    outpaintImage: vi.fn(),
    moveObjectImage: vi.fn(),
    textEditImage: vi.fn(),
    layerDecompose: vi.fn(),
    ...overrides,
  } as MediaEditClient;
}

function id<T extends HTMLElement>(container: HTMLElement, testId: string): T {
  const found = container.querySelector(`[data-testid="${testId}"]`);
  if (found === null) throw new Error(`找不到 ${testId}`);
  return found as T;
}

describe("MediaEditPanel：显存提示（P-267）", () => {
  it("★ vram.ok=false ⇒ 面板顶部逐字显示后端 hint，提交入口仍可用", () => {
    const backendHint = "显存 16 GB，低于本地轨要求 24 GB：请换 ≥24GB 显卡或用云卡。";
    const report = environmentReport({
      ok: false,
      vram: {
        ...environmentCheck({ ok: false, detail: "16 GB", hint: backendHint }),
        total_gb: 16,
        required_gb: 24,
      },
    });
    const client = fakeClient();
    const { container } = renderWithReport(report, client);

    const warning = container.querySelector(
      `[data-testid="${VRAM_WARNING_TESTID}"]`,
    ) as HTMLElement | null;
    expect(warning).not.toBeNull();
    expect(warning?.textContent).toBe(backendHint);
    expect(id<HTMLButtonElement>(container, "media-edit-submit-concat").disabled).toBe(false);
  });

  it("★ 行为级跟随：后端 required_gb=99 ＋ 自定义 hint ⇒ 面板逐字跟着变", () => {
    const backendHint = "显存 12 GB，低于支持配置 99 GB：请换卡或用云卡（COMFYUI_BASE_URL）。";
    const report = environmentReport({
      ok: false,
      vram: {
        ...environmentCheck({ ok: false, detail: "12 GB", hint: backendHint }),
        total_gb: 12,
        required_gb: 99,
      },
    });
    const { container } = renderWithReport(report, fakeClient());
    expect(
      container.querySelector(`[data-testid="${VRAM_WARNING_TESTID}"]`)?.textContent,
    ).toBe(backendHint);
  });

  it("vram.ok=true ⇒ 面板没有显存提示", () => {
    const { container } = renderWithReport(environmentReport(), fakeClient());
    expect(container.querySelector(`[data-testid="${VRAM_WARNING_TESTID}"]`)).toBeNull();
  });
});

describe("MediaEditPanel：四节各自发什么", () => {
  it("★ 拼接：路径按行拆、空行丢掉；体＝{video_paths, filename, scale_mode}", async () => {
    const client = fakeClient();
    const { container } = render(<MediaEditPanel client={client} />);

    fireEvent.change(id(container, "media-edit-concat-paths"), {
      target: { value: "media/a.mp4\n\n  media/b.mp4  \n" },
    });
    fireEvent.change(id(container, "media-edit-concat-filename"), {
      target: { value: "成片" },
    });
    fireEvent.click(id(container, "media-edit-submit-concat"));

    await waitFor(() => expect(client.concatenateVideos).toHaveBeenCalledTimes(1));
    expect(client.concatenateVideos).toHaveBeenCalledWith({
      video_paths: ["media/a.mp4", "media/b.mp4"],
      filename: "成片",
      scale_mode: "first",
    });
    await waitFor(() =>
      expect(id(container, "media-edit-status-concat").textContent).toContain("merged.mp4"),
    );
  });

  it("拼接：只填一条 ⇒ 前端拦下、不发请求（后端那句 `at least 2 elements` 不用跑一趟）", () => {
    const client = fakeClient();
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-concat-paths"), {
      target: { value: "media/only.mp4" },
    });
    fireEvent.click(id(container, "media-edit-submit-concat"));
    expect(client.concatenateVideos).not.toHaveBeenCalled();
    expect(id(container, "media-edit-status-concat").getAttribute("role")).toBe("alert");
  });

  it("★ 嵌音：体＝{video_path, audio_path, filename, replace}（filename 必填那一格也挡住）", async () => {
    const client = fakeClient();
    const { container } = render(<MediaEditPanel client={client} />);

    fireEvent.change(id(container, "media-edit-embed-video"), { target: { value: "media/v.mp4" } });
    fireEvent.change(id(container, "media-edit-embed-audio"), { target: { value: "media/a.mp3" } });
    fireEvent.click(id(container, "media-edit-submit-embed"));
    // filename 空着 ⇒ 先拦（embed DTO 的 filename 是必填非空）
    expect(client.embedAudio).not.toHaveBeenCalled();

    fireEvent.change(id(container, "media-edit-embed-filename"), { target: { value: "合成" } });
    fireEvent.click(id(container, "media-edit-submit-embed"));
    await waitFor(() => expect(client.embedAudio).toHaveBeenCalledTimes(1));
    expect(client.embedAudio).toHaveBeenCalledWith({
      video_path: "media/v.mp4",
      audio_path: "media/a.mp3",
      filename: "合成",
      replace: false,
    });
  });

  // W-300（协调者改判：方案②）：后端 `_extract_lip_sync_request` 把 filename 当必填
  // （`_check_not_empty`），前端留空就该**补一个默认名**（源名＋时间戳）而不是发空键
  // 吃 400，也不做内联必填拦截。
  it("★ 唇形（W-300）：filename 空着 ⇒ 自动补「源名-时间戳」并照常请求", async () => {
    const client = fakeClient();
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-lipsync-video"), {
      target: { value: "media/face.mp4" },
    });
    fireEvent.change(id(container, "media-edit-lipsync-audio"), {
      target: { value: "media/voice.mp3" },
    });
    fireEvent.click(id(container, "media-edit-submit-lipsync"));

    await waitFor(() => expect(client.lipSync).toHaveBeenCalledTimes(1));
    const body = vi.mocked(client.lipSync).mock.calls[0][0];
    expect(body.video_path).toBe("media/face.mp4");
    expect(body.audio_path).toBe("media/voice.mp3");
    expect(body.filename).toMatch(/^face-\d{8}-\d{6}$/);
  });

  it("★ 唇形：填了 filename ⇒ 体＝{video_path, audio_path, filename}", async () => {
    const client = fakeClient();
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-lipsync-video"), {
      target: { value: "media/face.mp4" },
    });
    fireEvent.change(id(container, "media-edit-lipsync-audio"), {
      target: { value: "media/voice.mp3" },
    });
    fireEvent.change(id(container, "media-edit-lipsync-filename"), {
      target: { value: "口型成片" },
    });
    fireEvent.click(id(container, "media-edit-submit-lipsync"));

    await waitFor(() => expect(client.lipSync).toHaveBeenCalledTimes(1));
    expect(client.lipSync).toHaveBeenCalledWith({
      video_path: "media/face.mp4",
      audio_path: "media/voice.mp3",
      filename: "口型成片",
    });
  });

  it("★ P-318 唇形提示词：填了 ⇒ 请求体带 prompt（trim）", async () => {
    const client = fakeClient();
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-lipsync-video"), {
      target: { value: "media/face.mp4" },
    });
    fireEvent.change(id(container, "media-edit-lipsync-audio"), {
      target: { value: "media/voice.mp3" },
    });
    const promptBox = id(container, "media-edit-lipsync-prompt");
    expect(promptBox).not.toBeNull();
    fireEvent.change(promptBox, { target: { value: "  说这句话时看向镜头  " } });
    fireEvent.click(id(container, "media-edit-submit-lipsync"));

    await waitFor(() => expect(client.lipSync).toHaveBeenCalledTimes(1));
    const body = vi.mocked(client.lipSync).mock.calls[0][0];
    expect(body.prompt).toBe("说这句话时看向镜头");
  });

  it("★ P-318 唇形提示词留空 ⇒ 请求体**不带** prompt 键（不改旧契约）", async () => {
    const client = fakeClient();
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-lipsync-video"), {
      target: { value: "media/face.mp4" },
    });
    fireEvent.change(id(container, "media-edit-lipsync-audio"), {
      target: { value: "media/voice.mp3" },
    });
    fireEvent.click(id(container, "media-edit-submit-lipsync"));

    await waitFor(() => expect(client.lipSync).toHaveBeenCalledTimes(1));
    const body = vi.mocked(client.lipSync).mock.calls[0][0];
    expect(body).not.toHaveProperty("prompt");
  });

  it("★ 口型云限：code=LIP_SYNC_CLOUD_ONLY ⇒ 上屏响应 message 短句、按钮仍可点、内部原因不上屏", async () => {
    const message = "对口型需要云端版本";
    const client = fakeClient({
      lipSync: vi.fn(async () => {
        throw new MediaEditApiError(500, "LIP_SYNC_CLOUD_ONLY", message);
      }),
    });
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-lipsync-video"), {
      target: { value: "media/face.mp4" },
    });
    fireEvent.change(id(container, "media-edit-lipsync-audio"), {
      target: { value: "media/voice.mp3" },
    });
    const submit = id<HTMLButtonElement>(container, "media-edit-submit-lipsync");
    fireEvent.click(submit);

    const card = id(container, "media-edit-card-lipsync");
    await waitFor(() =>
      expect(within(card).getByRole("status").textContent).toBe(message),
    );
    await waitFor(() => expect(submit.disabled).toBe(false));
    const status = within(card).getByRole("status");
    expect(status.textContent).not.toContain("内部原因不应上屏");
    // 分支身份：云限必须是 status，不许同时出现通用失败的 alert。
    expect(within(card).queryByRole("alert")).toBeNull();
    // 用户看到的是人话：实现词一个都不许上屏。
    for (const implementationWord of ["通道", "ComfyUIClient", "upload_image", "local"]) {
      expect(status.textContent).not.toContain(implementationWord);
    }
  });

  it("★ 口型：其它 500 不冒充云限（只按 code 特判）", async () => {
    const cloudMessage = "对口型需要云端版本";
    const client = fakeClient({
      lipSync: vi.fn(async () => {
        throw new MediaEditApiError(500, "INTERNAL_SERVER_ERROR", "其它失败原话");
      }),
    });
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-lipsync-video"), {
      target: { value: "media/face.mp4" },
    });
    fireEvent.change(id(container, "media-edit-lipsync-audio"), {
      target: { value: "media/voice.mp3" },
    });
    fireEvent.click(id(container, "media-edit-submit-lipsync"));

    const card = id(container, "media-edit-card-lipsync");
    await waitFor(() =>
      expect(within(card).getByRole("alert").textContent).toContain("其它失败原话"),
    );
    const alert = within(card).getByRole("alert");
    // 非云限 500 只走通用失败：云限的 status 短句/它的 code 都不许出现。
    expect(within(card).queryByRole("status")).toBeNull();
    expect(alert.textContent).not.toContain(cloudMessage);
    expect(alert.textContent).not.toContain("LIP_SYNC_CLOUD_ONLY");
  });

  it("★ 转写文本（F-05）：体＝{audio_path, language}；成功把 text 亮出来", async () => {
    const client = fakeClient({
      asr: vi.fn(async () => ({
        ok: true as const,
        text: "第一句。第二句。",
        segments: [],
        provider: "mediakit",
      })),
    });
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-asr-audio"), {
      target: { value: "media/voice.mp3" },
    });
    fireEvent.click(id(container, "media-edit-submit-asr"));

    await waitFor(() => expect(client.asr).toHaveBeenCalledTimes(1));
    expect(client.asr).toHaveBeenCalledWith({ audio_path: "media/voice.mp3", language: "auto" });
    await waitFor(() =>
      expect(id(container, "media-edit-status-asr").textContent).toContain("第一句"),
    );
  });

  it("★ 失败不静默：图片编辑族 user_message 那句原话上屏（role=alert）", async () => {
    const client = fakeClient({
      concatenateVideos: vi.fn(async () => {
        throw new Error("本地轨的工作流 'flashvsr_upscale' 取不到");
      }),
    });
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-concat-paths"), {
      target: { value: "media/a.mp4\nmedia/b.mp4" },
    });
    fireEvent.click(id(container, "media-edit-submit-concat"));
    await waitFor(() =>
      expect(id(container, "media-edit-status-concat").getAttribute("role")).toBe("alert"),
    );
    expect(id(container, "media-edit-status-concat").textContent).toContain("flashvsr_upscale");
  });

  it("★ P-261：已知引擎码 workflow-unusable ⇒ 中文人话（英文原话不上屏）", async () => {
    const client = fakeClient({
      concatenateVideos: vi.fn(async () => {
        throw new MediaEditApiError(
          500,
          "WORKFLOW_UNUSABLE",
          "workflow-unusable: no image_paths slot",
        );
      }),
    });
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-concat-paths"), {
      target: { value: "media/a.mp4\nmedia/b.mp4" },
    });
    fireEvent.click(id(container, "media-edit-submit-concat"));

    await waitFor(() =>
      expect(id(container, "media-edit-status-concat").getAttribute("role")).toBe("alert"),
    );
    const alert = id(container, "media-edit-status-concat");
    expect(alert.textContent).toContain("当前工作流没有图片输入位");
    expect(alert.textContent).not.toContain("no image_paths slot");
    expect(alert.textContent).not.toContain("workflow-unusable");
  });

  it("★ P-261：未知英文原因保留原话（不编、不吞）", async () => {
    const client = fakeClient({
      concatenateVideos: vi.fn(async () => {
        throw new MediaEditApiError(500, "SOMETHING_NEW", "a brand new engine failure");
      }),
    });
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-concat-paths"), {
      target: { value: "media/a.mp4\nmedia/b.mp4" },
    });
    fireEvent.click(id(container, "media-edit-submit-concat"));

    await waitFor(() =>
      expect(id(container, "media-edit-status-concat").getAttribute("role")).toBe("alert"),
    );
    expect(id(container, "media-edit-status-concat").textContent).toContain(
      "a brand new engine failure",
    );
  });

  it("跑着的时候钮禁用（连点两下只发一次）", async () => {
    const deferred: { release: (() => void) | null } = { release: null };
    const client = fakeClient({
      concatenateVideos: vi.fn(
        () =>
          new Promise<{ ok: true; path: string }>((resolve) => {
            deferred.release = () => resolve({ ok: true, path: "x.mp4" });
          }),
      ),
    });
    const { container } = render(<MediaEditPanel client={client} />);
    fireEvent.change(id(container, "media-edit-concat-paths"), {
      target: { value: "media/a.mp4\nmedia/b.mp4" },
    });
    const button = id<HTMLButtonElement>(container, "media-edit-submit-concat");
    fireEvent.click(button);
    fireEvent.click(button);
    expect(client.concatenateVideos).toHaveBeenCalledTimes(1);
    expect(button.disabled).toBe(true);
    deferred.release?.();
    await waitFor(() =>
      expect(id(container, "media-edit-status-concat").textContent).toContain("x.mp4"),
    );
  });
});
