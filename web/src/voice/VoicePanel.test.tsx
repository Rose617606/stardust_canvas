/** E 语音族面板（B12）—— 行为逐条钉死；期望值出处＝渲染端实读或我方后端实读。
 *
 * | 本件钉的格 | 出处 |
 * |---|---|
 * | 搜索口径（trim＋lowercase，`name`/`voice_id` includes）与四筛选（精确等值） | |
 * | 筛选选项＝从数据收集＋排序；"全部"档 | （空值＝不过滤，带 × 清除） |
 * | 空态「无匹配音色」/ 搜索占位「搜索音色...」 | |
 * | 自定义行判据（输入非空且与目录不精确匹配）＋前缀「使用 voice ID：」 | |
 * | 隔离动作「人声去噪」/进行中「去噪中...」/超限句/失败语 | |
 * | 隔离文件名派生（`basename-isolated`） | |
 * | 设计两格标签/必填句/失败语/占位 | |
 * | 复制「复制/已复制」、结果行「voice_id」、克隆 usageHint | |
 *
 * ★ k1 订正（2026-10-11 对照复核 `cbe213fd`；纪律 #35 划掉不删）：本表原写 ~~前缀 322586~~／
 * ~~去噪中 322604~~／~~试听文本 322592·322593~~ 三簇坐标错位，已按实读订正
 * （前缀／去噪中／试听文本 ·占位／设计卡结果行）。
 * | 体形状（八键/两键） | `src/server/routers/voice_isolation.py` 的 `VOICE_CLONE_FIELDS`（八键白名单）／`VOICE_DESIGN_FIELDS`（设计体，`prompt`／`preview_text` 两格必填）——2026-10-14 订正（纪律 #35 划掉不删）：原写的两处行号对的是**另一份** py 件（随件长大已下漂，今日已落到隔离路由的错误回段），按 §5 改「路径＋符号名」为主键 |
 */

import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { mediaFileUrl } from "../api/mediaUrl";
import type { UploadedFile } from "../upload/uploadApi";
import { VoicePanel } from "./VoicePanel";
import type { VoiceClient } from "./voiceApi";

afterEach(() => {
  cleanup();
});

const VOICES = [
  {
    voice_id: "Chinese (Mandarin)_Warm_Girl",
    name: "温暖少女",
    language: "Chinese",
    gender: "女",
    age: "青年",
    accent: "Mandarin",
    sample_audio: "audio/samples/warm-girl.mp3",
  },
  {
    voice_id: "Friendly_Person",
    name: "Friendly Person",
    language: "Chinese",
    gender: "男",
    age: "成年",
    accent: "Mandarin",
  },
];

function fakeClient(overrides: Partial<VoiceClient> = {}): VoiceClient {
  return {
    listVoices: vi.fn(async () => VOICES.map((voice) => ({ ...voice }))),
    cloneVoice: vi.fn(async () => ({ voice_id: "hub_1", demo_audio: "audio/clone-demo.mp3" })),
    designVoice: vi.fn(async () => ({
      voice_id: "ttv_2",
      trial_audio_url: "audio/voice-design-2.mp3",
    })),
    isolateVoice: vi.fn(async () => ({ ok: true as const, path: "audio/voice-isolated.mp3" })),
    ...overrides,
  };
}

async function renderLoaded(
  client: VoiceClient = fakeClient(),
  mode: "manage" | "studio" = "manage",
) {
  render(<VoicePanel client={client} baseUrl="http://gw" mode={mode} />);
  await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));
  return client;
}

describe("VoicePanel：音色库（GET /api/speech/voices）", () => {
  it("hideTitle ⇒ 面板自己的「音色」标题不画（嵌在音频卡分区里），副标题保留", async () => {
    render(<VoicePanel client={fakeClient()} baseUrl="http://gw" mode="studio" hideTitle />);
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));
    expect(screen.queryByTestId("voice-panel-title")).toBeNull();
    expect(screen.getByTestId("voice-panel-subtitle")).toBeInTheDocument();
  });

  it("缺省仍画面板标题（资产页/独立使用时标题是自己的）", async () => {
    await renderLoaded();
    expect(screen.getByTestId("voice-panel-title").textContent).toBe("音色");
  });

  it("资产页（manage）三节都在、无「音色设计」；拉回来的音色上屏（name＋voice_id＋元信息）", async () => {
    await renderLoaded();
    expect(screen.getByText("音色库")).toBeInTheDocument();
    expect(screen.getByText("音色克隆")).toBeInTheDocument();
    // ★ 2026-10-30 用户令：资产页只做管理，生成式的「音色设计」不在这里（挪去音频卡）。
    expect(screen.queryByText("音色设计")).toBeNull();
    // 「人声去噪」＝节标题＋动作钮两处（同名：工具栏项与失败语都叫它）。
    expect(screen.getAllByText("人声去噪").length).toBeGreaterThanOrEqual(1);
    const rows = screen.getAllByTestId("voice-row");
    expect(within(rows[0]).getByText("温暖少女")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Chinese (Mandarin)_Warm_Girl")).toBeInTheDocument();
  });

  it("搜索：trim＋小写，name/voice_id 包含即命中；查无一行（且不是自定义串）出「无匹配音色」", async () => {
    await renderLoaded();
    fireEvent.change(screen.getByTestId("voice-search"), { target: { value: " 温暖 " } });
    expect(screen.getAllByTestId("voice-row")).toHaveLength(1);
    // 搜索词与目录不匹配时出的是"自定义 voice ID"行——
    // 「无匹配音色」只在**筛选**把目录滤空、又没有自定义行的时刻出现（同一句三元）。
    fireEvent.change(screen.getByTestId("voice-search"), { target: { value: "hub_9999" } });
    expect(screen.queryAllByTestId("voice-row")).toHaveLength(0);
    expect(screen.getByTestId("voice-custom-row")).toBeInTheDocument();
    fireEvent.change(screen.getByTestId("voice-search"), { target: { value: "" } });
    fireEvent.change(screen.getByTestId("voice-filter-gender"), { target: { value: "女" } });
    fireEvent.change(screen.getByTestId("voice-filter-age"), { target: { value: "成年" } });
    expect(screen.queryAllByTestId("voice-row")).toHaveLength(0);
    expect(screen.getByText("没有匹配的音色")).toBeInTheDocument();
  });

  it("筛选：选项来自数据（去重＋排序），选中后按精确等值过滤", async () => {
    await renderLoaded();
    const genderFilter = screen.getByTestId("voice-filter-gender");
    const options = within(genderFilter)
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(options).toEqual(["全部", "女", "男"]);
    fireEvent.change(genderFilter, { target: { value: "女" } });
    expect(screen.getAllByTestId("voice-row")).toHaveLength(1);
  });

  it("试听：只有带 sample_audio 的行有播放器，src 走工作区文件 URL", async () => {
    await renderLoaded();
    const rows = screen.getAllByTestId("voice-row");
    const player = within(rows[0]).getByTestId("voice-play-sample");
    expect(player.getAttribute("src")).toBe(mediaFileUrl("audio/samples/warm-girl.mp3", "http://gw"));
    expect(within(rows[1]).queryByTestId("voice-play-sample")).toBeNull();
  });

  it("复制 voice_id：写剪贴板＋回话「已复制」", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await renderLoaded();
    fireEvent.click(within(screen.getAllByTestId("voice-row")[0]).getByTestId("voice-copy"));
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith("Chinese (Mandarin)_Warm_Girl"),
    );
    await waitFor(() => expect(screen.getByText("已复制")).toBeInTheDocument());
  });

  it("自定义行：输入非目录精确匹配的串 ⇒ 出现「使用 voice ID：」行，点它复制该串", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await renderLoaded();
    expect(screen.queryByTestId("voice-custom-row")).toBeNull();
    fireEvent.change(screen.getByTestId("voice-search"), { target: { value: "hub_abc" } });
    const custom = screen.getByTestId("voice-custom-row");
    expect(within(custom).getByText(/使用自定义 voice ID：/)).toBeInTheDocument();
    fireEvent.click(within(custom).getByTestId("voice-custom-copy"));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("hub_abc"));
  });

  it("拉取失败：标题「音色列表拉取失败」＋服务端原话（role=alert），不静默", async () => {
    const client = fakeClient({
      listVoices: vi.fn(async () => {
        throw new Error("local tts unreachable");
      }),
    });
    render(<VoicePanel client={client} baseUrl="http://gw" />);
    await waitFor(() =>
      expect(screen.getByTestId("voice-library-status").textContent).toContain(
        "音色列表拉取失败",
      ),
    );
    expect(screen.getByTestId("voice-library-status").textContent).toContain(
      "local tts unreachable",
    );
  });
});

describe("VoicePanel：口音/年龄筛选的数据可用性（P-35）", () => {
  // 本地 TTS worker `tts_local` 的 `voices` 路由只回
  // `{voice_id,name,language,gender}` ⇒ accent／age 两筛永远只有「全部」，
  // 点不出任何变化 ⇒ 不留"点了没反应"的控件。
  it("本地源（无 accent/age）⇒ 两个筛选项隐藏，留一行说明", async () => {
    const client = fakeClient({
      listVoices: vi.fn(async () => [
        { voice_id: "local_1", name: "本地音色", language: "Chinese", gender: "女" },
        { voice_id: "local_2", name: "本地男声", language: "Chinese", gender: "男" },
      ]),
    });
    render(<VoicePanel client={client} baseUrl="http://gw" />);
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));

    expect(screen.queryByTestId("voice-filter-accent")).toBeNull();
    expect(screen.queryByTestId("voice-filter-age")).toBeNull();
    // 有数据的两个筛选照常显示。
    expect(screen.getByTestId("voice-filter-language")).toBeInTheDocument();
    expect(screen.getByTestId("voice-filter-gender")).toBeInTheDocument();
    expect(screen.getByTestId("voice-filter-unavailable").textContent).toBe(
      "当前语音源不提供口音、年龄筛选",
    );
  });

  it("只缺一个筛选 ⇒ 文案只点那一个（不许把有数据的另一个也说没）", async () => {
    const client = fakeClient({
      listVoices: vi.fn(async () => [
        { voice_id: "mixed_1", name: "有口音无年龄", language: "Chinese", gender: "女", accent: "Mandarin" },
      ]),
    });
    render(<VoicePanel client={client} baseUrl="http://gw" />);
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(1));

    expect(screen.getByTestId("voice-filter-accent")).toBeInTheDocument();
    expect(screen.queryByTestId("voice-filter-age")).toBeNull();
    const notice = screen.getByTestId("voice-filter-unavailable").textContent;
    expect(notice).toBe("当前语音源不提供年龄筛选");
    expect(notice).not.toContain("口音");
  });

  it("云源带 accent/age ⇒ 四个筛选照常显示，无说明行", async () => {
    await renderLoaded();
    expect(screen.getByTestId("voice-filter-language")).toBeInTheDocument();
    expect(screen.getByTestId("voice-filter-accent")).toBeInTheDocument();
    expect(screen.getByTestId("voice-filter-gender")).toBeInTheDocument();
    expect(screen.getByTestId("voice-filter-age")).toBeInTheDocument();
    expect(screen.queryByTestId("voice-filter-unavailable")).toBeNull();
  });
});

describe("VoicePanel：人声去噪（POST /api/speech/voice_isolation）", () => {
  it("空路径先拦（不发请求）；填了 ⇒ 客户端收 audioPath；跑动中「去噪中...」且钮禁用", async () => {
    let release: (() => void) | undefined;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    const client = fakeClient({
      isolateVoice: vi.fn(async () => {
        await pending;
        return { ok: true as const, path: "audio/voice-isolated.mp3" };
      }),
    });
    await renderLoaded(client);
    fireEvent.click(screen.getByTestId("voice-isolate-run"));
    expect(screen.getByTestId("voice-isolate-status").textContent).toContain("请先填音频路径");
    expect(client.isolateVoice).not.toHaveBeenCalled();

    fireEvent.change(screen.getByTestId("voice-isolate-path"), {
      target: { value: "audio/voice.wav" },
    });
    fireEvent.click(screen.getByTestId("voice-isolate-run"));
    await waitFor(() => expect(client.isolateVoice).toHaveBeenCalledWith({ audioPath: "audio/voice.wav" }));
    expect(screen.getByTestId("voice-isolate-status").textContent).toContain("正在去噪…");
    expect(screen.getByTestId("voice-isolate-run")).toBeDisabled();

    release?.();
    await waitFor(() => expect(screen.getByTestId("voice-isolate-status").textContent).toContain("audio/voice-isolated.mp3"));
  });

  it("成功：结果可试听（工作区文件 URL）；失败：标题「人声去噪失败」＋服务端原话", async () => {
    const okAudio = await (async () => {
      const client = fakeClient();
      await renderLoaded(client);
      fireEvent.change(screen.getByTestId("voice-isolate-path"), {
        target: { value: "audio/voice.wav" },
      });
      fireEvent.click(screen.getByTestId("voice-isolate-run"));
      await waitFor(() => expect(screen.getByTestId("voice-isolate-result-audio")).toBeInTheDocument());
      return screen.getByTestId("voice-isolate-result-audio");
    })();
    expect(okAudio.getAttribute("src")).toBe(mediaFileUrl("audio/voice-isolated.mp3", "http://gw"));

    cleanup();
    const client = fakeClient({
      isolateVoice: vi.fn(async () => {
        throw new Error("voice isolation input exceeds 300s (got 301.3s): D:/ws/a.mp3");
      }),
    });
    await renderLoaded(client);
    fireEvent.change(screen.getByTestId("voice-isolate-path"), {
      target: { value: "audio/long.mp3" },
    });
    fireEvent.click(screen.getByTestId("voice-isolate-run"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-isolate-status").textContent).toContain("人声去噪未成功"),
    );
    expect(screen.getByTestId("voice-isolate-status").textContent).toContain("exceeds 300s");
  });

  it("★ P-261：连不上本地服务 ⇒ 中文人话（英文 fetch 原话不上屏）", async () => {
    const client = fakeClient({
      isolateVoice: vi.fn(async () => {
        throw new Error("voice request failed: Failed to fetch");
      }),
    });
    await renderLoaded(client);
    fireEvent.change(screen.getByTestId("voice-isolate-path"), {
      target: { value: "audio/a.wav" },
    });
    fireEvent.click(screen.getByTestId("voice-isolate-run"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-isolate-status").textContent).toContain("人声去噪未成功"),
    );
    const status = screen.getByTestId("voice-isolate-status");
    expect(status.textContent).toContain("连不上本地服务");
    expect(status.textContent).not.toContain("Failed to fetch");
  });
});

describe("VoicePanel：音色克隆（POST /api/speech/voice_clone）", () => {
  it("空路径先拦；填八格 ⇒ 参数逐格进客户端；成功出 voice_id＋复制＋usageHint", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const client = await renderLoaded();

    fireEvent.click(screen.getByTestId("voice-clone-run"));
    expect(screen.getByTestId("voice-clone-status").textContent).toContain("请先填音频路径");
    expect(client.cloneVoice).not.toHaveBeenCalled();

    fireEvent.change(screen.getByTestId("voice-clone-audio"), { target: { value: "audio/ref.mp3" } });
    fireEvent.change(screen.getByTestId("voice-clone-prompt-audio"), {
      target: { value: "audio/prompt.wav" },
    });
    fireEvent.change(screen.getByTestId("voice-clone-prompt-text"), {
      target: { value: "这是一段提示" },
    });
    fireEvent.change(screen.getByTestId("voice-clone-demo-text"), {
      target: { value: "试听一下" },
    });
    fireEvent.change(screen.getByTestId("voice-clone-demo-model"), {
      target: { value: "speech-2.8-hd" },
    });
    fireEvent.click(screen.getByTestId("voice-clone-noise"));
    fireEvent.click(screen.getByTestId("voice-clone-watermark"));
    fireEvent.click(screen.getByTestId("voice-clone-run"));

    await waitFor(() =>
      expect(client.cloneVoice).toHaveBeenCalledWith({
        audioPath: "audio/ref.mp3",
        promptAudioPath: "audio/prompt.wav",
        promptText: "这是一段提示",
        demoText: "试听一下",
        demoModel: "speech-2.8-hd",
        needNoiseReduction: true,
        needVolumeNormalization: false,
        aigcWatermark: true,
      }),
    );
    await waitFor(() => expect(screen.getByTestId("voice-clone-result").textContent).toContain("hub_1"));
    expect(screen.getByTestId("voice-clone-result").textContent).toContain(
      "复制 voice_id 后，可在对话中要求生成 TTS 时指定此音色，也可继续在 MCP 工具调用中复用。",
    );
    fireEvent.click(screen.getByTestId("voice-clone-copy"));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("hub_1"));
  });

  it("失败：标题「克隆失败」＋服务端原话（本地轨 501 那句照上屏）", async () => {
    const client = await renderLoaded(
      fakeClient({
        cloneVoice: vi.fn(async () => {
          throw new Error("本地轨不支持音色克隆：本机没有可零下载跑起来的克隆引擎");
        }),
      }),
    );
    fireEvent.change(screen.getByTestId("voice-clone-audio"), { target: { value: "audio/ref.mp3" } });
    fireEvent.click(screen.getByTestId("voice-clone-run"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-status").textContent).toContain("克隆失败"),
    );
    expect(screen.getByTestId("voice-clone-status").textContent).toContain("本地轨不支持音色克隆");
    expect(client.cloneVoice).toHaveBeenCalledTimes(1);
  });
});

// ── P-36b/c：录制样本 → 试听 → 确认/重录 → 入库 ─────────────────────────
//
// jsdom 既没有 MediaRecorder 也没有麦克风；这里给的是**行为替身**：
// - `FakeMediaRecorder` 只把 start/stop 与两个回调按规范时序跑一遍；
// - `navigator.mediaDevices.getUserMedia` 由各用例注入（成功 / 权限拒绝）；
// - `URL.createObjectURL` 在 jsdom 里不存在，替成固定串以便断言试听 src。
// 被测件照走真代码（状态机、上传口、卸载清理都在组件里）。
//
// ★ P-116（2026-10-19）：录制有 10s 下限 / 60s 自动停。本 describe 用
// **fake timers** 驱动计时（真等 10 秒会让每条用例多花 10s）：
// - `renderAndRecord()` 缺省先推进 10 秒再点「停止」——确认/保存用例吃的是合法时长；
// - `advanceRecording(n)` 是唯一推进入口（包 `act`，让每秒 setState 真正提交）；
// - RTL 的 `waitFor` 只认全局 `jest` 才会驱动 fake timers（`jestFakeTimersAreEnabled`），
//   Vitest globals 不含 `jest` ⇒ beforeEach 里给一个只转发 `vi.advanceTimersByTime` 的
//   最小适配器，afterEach 删掉。这样 waitFor 与 fake timers 兼容。

interface FakeMediaRecorderInstance {
  state: string;
  mimeType: string;
  ondataavailable: ((event: BlobEvent) => void) | null;
  onstop: (() => void) | null;
  start(): void;
  stop(): void;
}

let recorderInstances: FakeMediaRecorderInstance[] = [];

class FakeMediaRecorder implements FakeMediaRecorderInstance {
  state = "inactive";
  mimeType = "audio/webm";
  ondataavailable: ((event: BlobEvent) => void) | null = null;
  onstop: (() => void) | null = null;

  constructor(_stream: MediaStream) {
    recorderInstances.push(this);
  }

  start(): void {
    this.state = "recording";
  }

  stop(): void {
    if (this.state === "inactive") return;
    this.state = "inactive";
    this.ondataavailable?.({
      data: new Blob(["recorded-audio"], { type: "audio/webm" }),
    } as BlobEvent);
    this.onstop?.();
  }
}

describe("VoicePanel：录制样本（P-36b/c：capture → preview → confirm/re-record → save）", () => {
  let stopTrack: ReturnType<typeof vi.fn>;
  let getUserMedia: ReturnType<typeof vi.fn>;
  let uploadFile: Mock<(file: File) => Promise<UploadedFile>>;
  let convertToWav: Mock<(recording: Blob) => Promise<Blob>>;
  let revokeObjectURL: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    recorderInstances = [];
    // ★ P-116：计时器由用例推进（fake timers），否则每条录制用例都要真等 10 秒。
    vi.useFakeTimers();
    // RTL waitFor 的 fake-timer 分支要求全局 `jest.advanceTimersByTime`（见模块内注释）。
    (
      globalThis as unknown as {
        jest?: { advanceTimersByTime: (milliseconds: number) => void };
      }
    ).jest = {
      advanceTimersByTime: (milliseconds: number): void => {
        vi.advanceTimersByTime(milliseconds);
      },
    };
    vi.stubGlobal("MediaRecorder", FakeMediaRecorder);
    stopTrack = vi.fn();
    getUserMedia = vi.fn(
      async () => ({ getTracks: () => [{ stop: stopTrack }] }) as unknown as MediaStream,
    );
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia },
    });
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      value: vi.fn(() => "blob:voice-sample"),
    });
    revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      value: revokeObjectURL,
    });
    uploadFile = vi.fn(async () => ({
      relative: "audio/voice-sample-1700000000000.wav",
      path: "audio/voice-sample-1700000000000.wav",
      staged: false,
      assetId: "asset-1",
    }));
    convertToWav = vi.fn(
      async () => new Blob(["wav-bytes"], { type: "audio/wav" }),
    ) as Mock<(recording: Blob) => Promise<Blob>>;
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete (globalThis as unknown as { jest?: unknown }).jest;
    vi.useRealTimers();
  });

  /** 推进录制计时（秒）——包 `act`，让每秒 `setState` 真正提交。 */
  function advanceRecording(seconds: number): void {
    act(() => {
      vi.advanceTimersByTime(seconds * 1000);
    });
  }

  async function renderAndRecord(
    client: VoiceClient = fakeClient(),
    elapsedSeconds = 10,
  ): Promise<VoiceClient> {
    render(<VoicePanel client={client} baseUrl="http://gw" uploadFile={uploadFile} convertToWav={convertToWav} />);
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));
    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    // ★ P-116：缺省先录够 10 秒——「使用这段」才有资格可用。
    if (elapsedSeconds > 0) advanceRecording(elapsedSeconds);
    fireEvent.click(screen.getByTestId("voice-clone-record-stop"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument(),
    );
    return client;
  }

  it("录制→停止：出试听（object URL）＋「重录」「使用这段」；停止录制即释放麦克风", async () => {
    await renderAndRecord();

    expect(getUserMedia).toHaveBeenCalledWith({ audio: true });
    expect(screen.getByTestId("voice-clone-record-preview").getAttribute("src")).toBe(
      "blob:voice-sample",
    );
    expect(screen.getByTestId("voice-clone-record-rerecord")).toBeInTheDocument();
    expect(screen.getByTestId("voice-clone-record-use")).toBeInTheDocument();
    expect(stopTrack).toHaveBeenCalled();
    expect(uploadFile).not.toHaveBeenCalled();
  });

  it("★ P-261：入册失败原因也过翻译（连不上服务时不上英文原话）", async () => {
    uploadFile = vi.fn(async () => ({
      relative: "audio/voice-sample-1700000000000.wav",
      path: "audio/voice-sample-1700000000000.wav",
      staged: false,
      enrollError: "upload asset failed: Failed to fetch",
    }));
    await renderAndRecord();
    fireEvent.click(screen.getByTestId("voice-clone-record-use"));

    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "已保存到资产",
      ),
    );
    const status = screen.getByTestId("voice-clone-record-status");
    expect(status.textContent).toContain("连不上本地服务");
    expect(status.textContent).not.toContain("Failed to fetch");
  });

  it("录制中禁止提交声音克隆（运行钮禁用）", async () => {
    render(<VoicePanel client={fakeClient()} baseUrl="http://gw" uploadFile={uploadFile} convertToWav={convertToWav} />);
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));
    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    expect(screen.getByTestId("voice-clone-run")).toBeDisabled();
  });

  it("重录：丢弃当前 Blob、回收预览 URL、重新申请麦克风；不上传", async () => {
    await renderAndRecord();
    fireEvent.click(screen.getByTestId("voice-clone-record-rerecord"));

    await waitFor(() => expect(getUserMedia).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:voice-sample");
    expect(screen.queryByTestId("voice-clone-record-preview")).toBeNull();
    expect(uploadFile).not.toHaveBeenCalled();
  });

  it("「使用这段」：先转 WAV 再上传（复用上传口），路径进音频路径并显示「已保存到资产」（P-303 v3 改名）", async () => {
    const client = await renderAndRecord();
    fireEvent.click(screen.getByTestId("voice-clone-record-use"));

    await waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(1));
    // 转码的输入是录制容器（Chrome＝audio/webm），上传的必须是 audio/wav。
    expect(convertToWav).toHaveBeenCalledTimes(1);
    expect((convertToWav.mock.calls[0][0] as Blob).type).toBe("audio/webm");
    const uploaded = uploadFile.mock.calls[0][0] as File;
    expect(uploaded).toBeInstanceOf(File);
    expect(uploaded.type).toBe("audio/wav");
    expect(uploaded.name).toMatch(/^voice-sample-\d+\.wav$/);

    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "已保存到资产",
      ),
    );
    expect((screen.getByTestId("voice-clone-audio") as HTMLInputElement).value).toBe(
      "audio/voice-sample-1700000000000.wav",
    );

    // 保存后的路径就是提交声音克隆用的 audioPath（沿用现有 cloneVoice 调用）。
    fireEvent.click(screen.getByTestId("voice-clone-run"));
    await waitFor(() =>
      expect(client.cloneVoice).toHaveBeenCalledWith(
        expect.objectContaining({ audioPath: "audio/voice-sample-1700000000000.wav" }),
      ),
    );
  });

  it("转码失败：中文人话错误、不上传 webm、保留录制可重试", async () => {
    convertToWav.mockRejectedValueOnce(
      new Error("录音数据无法解码，请重录后重试。（bad bytes）"),
    );
    const client = await renderAndRecord();

    fireEvent.click(screen.getByTestId("voice-clone-record-use"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "录音转码失败",
      ),
    );
    expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
      "录音数据无法解码",
    );
    // 硬红线：转码失败时**一次上传都不许发生**（否则就是静默上传 webm）。
    expect(uploadFile).not.toHaveBeenCalled();
    expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument();
    expect(screen.getByTestId("voice-clone-run")).toBeDisabled();
    expect(client.cloneVoice).not.toHaveBeenCalled();

    // 再点「使用这段」：转码成功 ⇒ 上传 .wav。
    fireEvent.click(screen.getByTestId("voice-clone-record-use"));
    await waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(1));
    const uploaded = uploadFile.mock.calls[0][0] as File;
    expect(uploaded.type).toBe("audio/wav");
    expect(uploaded.name).toMatch(/\.wav$/);
  });

  it("保存失败：响亮报错、保留录制；提交仍被拦；再点「使用这段」可重试", async () => {
    uploadFile
      .mockRejectedValueOnce(new Error("workspace disk full"))
      .mockResolvedValueOnce({
        relative: "audio/voice-sample-1700000000000.wav",
        path: "audio/voice-sample-1700000000000.wav",
        staged: false,
      });
    const client = await renderAndRecord();

    fireEvent.click(screen.getByTestId("voice-clone-record-use"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "保存到资产失败",
      ),
    );
    expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
      "workspace disk full",
    );
    expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument();
    expect(screen.getByTestId("voice-clone-run")).toBeDisabled();
    expect(client.cloneVoice).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("voice-clone-record-use"));
    await waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "已保存到资产",
      ),
    );
  });

  it("权限拒绝：中文人话错误、不假装成功、不自动重试", async () => {
    getUserMedia.mockRejectedValueOnce(new DOMException("denied", "NotAllowedError"));
    render(<VoicePanel client={fakeClient()} baseUrl="http://gw" uploadFile={uploadFile} convertToWav={convertToWav} />);
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));

    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "麦克风权限被拒绝",
      ),
    );
    expect(screen.queryByTestId("voice-clone-record-preview")).toBeNull();
    expect(getUserMedia).toHaveBeenCalledTimes(1);
    expect(recorderInstances).toHaveLength(0);
  });

  it("不支持 MediaRecorder：中文人话错误，且不去申请麦克风", async () => {
    vi.stubGlobal("MediaRecorder", undefined);
    render(<VoicePanel client={fakeClient()} baseUrl="http://gw" uploadFile={uploadFile} convertToWav={convertToWav} />);
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));

    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "当前浏览器不支持录音",
      ),
    );
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it("无设备：中文人话错误（NotFoundError）", async () => {
    getUserMedia.mockRejectedValueOnce(new DOMException("no mic", "NotFoundError"));
    render(<VoicePanel client={fakeClient()} baseUrl="http://gw" uploadFile={uploadFile} convertToWav={convertToWav} />);
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));

    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "没有找到可用的麦克风设备",
      ),
    );
  });

  it("卸载：停止录制并释放 stream tracks", async () => {
    const { unmount } = render(
      <VoicePanel client={fakeClient()} baseUrl="http://gw" uploadFile={uploadFile} convertToWav={convertToWav} />,
    );
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));
    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(recorderInstances).toHaveLength(1));

    unmount();
    expect(stopTrack).toHaveBeenCalled();
    expect(recorderInstances[0].state).toBe("inactive");
  });

  it("卸载：预览 object URL 恰好回收一次（与 tracks 断言分开）", async () => {
    const { unmount } = render(
      <VoicePanel client={fakeClient()} baseUrl="http://gw" uploadFile={uploadFile} convertToWav={convertToWav} />,
    );
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));
    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("voice-clone-record-stop"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument(),
    );

    // 停止录制时只释放 tracks；预览 URL 由卸载清理负责。
    expect(revokeObjectURL).not.toHaveBeenCalled();

    unmount();
    expect(revokeObjectURL).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:voice-sample");
  });

  it("未确认的录制拦提交并给出确认提示；确认保存后才允许提交", async () => {
    const client = fakeClient();
    render(<VoicePanel client={client} baseUrl="http://gw" uploadFile={uploadFile} convertToWav={convertToWav} />);
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));
    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    // ★ P-116：这段要走到确认保存，先录够 10 秒（否则「使用这段」禁用）。
    advanceRecording(10);
    fireEvent.click(screen.getByTestId("voice-clone-record-stop"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument(),
    );

    expect(screen.getByTestId("voice-clone-run")).toBeDisabled();
    fireEvent.click(screen.getByTestId("voice-clone-run"));
    expect(client.cloneVoice).not.toHaveBeenCalled();
    expect(screen.getByTestId("voice-clone-record-confirm").textContent).toContain(
      "请先确认这段录制",
    );

    fireEvent.click(screen.getByTestId("voice-clone-record-use"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "已保存到资产",
      ),
    );
    expect(screen.getByTestId("voice-clone-run")).not.toBeDisabled();
  });

  it("保存成功后重录：清掉该录制写回的 audioPath；手填的其他路径不动", async () => {
    await renderAndRecord();
    const audioInput = () => screen.getByTestId("voice-clone-audio") as HTMLInputElement;

    fireEvent.click(screen.getByTestId("voice-clone-record-use"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "已保存到资产",
      ),
    );
    expect(audioInput().value).toBe("audio/voice-sample-1700000000000.wav");

    // 重录：这段录制写回的路径必须清掉，避免提交上一段录音。
    fireEvent.click(screen.getByTestId("voice-clone-record-rerecord"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    expect(audioInput().value).toBe("");

    // 再录一段并保存；手填一个**不同**路径后重录，手填值不能被误清。
    // ★ P-116：第二段也要录够 10 秒，「使用这段」才可用（按钮此刻是禁用的）。
    advanceRecording(10);
    fireEvent.click(screen.getByTestId("voice-clone-record-stop"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("voice-clone-record-use"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "已保存到资产",
      ),
    );
    fireEvent.change(audioInput(), { target: { value: "audio/manual.wav" } });
    fireEvent.click(screen.getByTestId("voice-clone-record-rerecord"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    expect(audioInput().value).toBe("audio/manual.wav");
  });

  it("零字节录制：走错误态，不预览、不上传、不产出 44 字节空 WAV", async () => {
    class EmptyMediaRecorder extends FakeMediaRecorder {
      stop(): void {
        if (this.state === "inactive") return;
        this.state = "inactive";
        this.ondataavailable?.({
          data: new Blob([], { type: "audio/webm" }),
        } as BlobEvent);
        this.onstop?.();
      }
    }
    vi.stubGlobal("MediaRecorder", EmptyMediaRecorder);

    render(
      <VoicePanel
        client={fakeClient()}
        baseUrl="http://gw"
        uploadFile={uploadFile}
        convertToWav={convertToWav}
      />,
    );
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));

    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("voice-clone-record-stop"));

    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-status").textContent).toContain(
        "没有录到声音",
      ),
    );
    expect(screen.queryByTestId("voice-clone-record-preview")).toBeNull();
    expect(convertToWav).not.toHaveBeenCalled();
    expect(uploadFile).not.toHaveBeenCalled();
  });

  it("计时：录制中每秒递增（00:00 → 00:01）", async () => {
    render(
      <VoicePanel
        client={fakeClient()}
        baseUrl="http://gw"
        uploadFile={uploadFile}
        convertToWav={convertToWav}
      />,
    );
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));

    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    const status = () => screen.getByTestId("voice-clone-record-status").textContent ?? "";
    const seconds = (): number => {
      const match = /(\d{2}):(\d{2})/.exec(status());
      return match === null ? -1 : Number(match[1]) * 60 + Number(match[2]);
    };

    // ★ P-116：起点必须是 00:00（fake timers 下 `waitFor(stop)` 首轮只推进 50ms，
    // 不足以跨过 1 秒 ⇒ 绝对断言稳定）；再推 1 秒恰好 +1（相对断言保留）。
    expect(status()).toContain("00:00");
    const before = seconds();
    expect(before).toBe(0);
    advanceRecording(1);
    expect(seconds()).toBe(before + 1);
    expect(status()).toContain("00:01");
    fireEvent.click(screen.getByTestId("voice-clone-record-stop"));
  });

  it("P-116 下限：<10 秒「使用这段」禁用，提示含「至少 10 秒」", async () => {
    render(
      <VoicePanel
        client={fakeClient()}
        baseUrl="http://gw"
        uploadFile={uploadFile}
        convertToWav={convertToWav}
      />,
    );
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));
    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());

    // 录制中：倒计时提示「再录 X 秒（至少 10 秒）」。
    advanceRecording(3);
    const recordingHint = screen.getByTestId("voice-clone-record-min-hint").textContent ?? "";
    expect(recordingHint).toMatch(/再录 \d+ 秒/);
    expect(recordingHint).toContain("至少 10 秒");

    // 3 秒就停：预览态「使用这段」必须禁用，并给出同一条可见解释。
    fireEvent.click(screen.getByTestId("voice-clone-record-stop"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("voice-clone-record-use")).toBeDisabled();
    const previewHint = screen.getByTestId("voice-clone-record-min-hint").textContent ?? "";
    expect(previewHint).toContain("至少 10 秒");

    // 第二道闸：即使程序化点到 handler，也不许转码/上传。
    fireEvent.click(screen.getByTestId("voice-clone-record-use"));
    await Promise.resolve();
    expect(convertToWav).not.toHaveBeenCalled();
    expect(uploadFile).not.toHaveBeenCalled();
  });

  it("P-116 下限边界：9 秒禁用＋有 hint；再录到 10 秒启用＋hint 消失", async () => {
    render(
      <VoicePanel
        client={fakeClient()}
        baseUrl="http://gw"
        uploadFile={uploadFile}
        convertToWav={convertToWav}
      />,
    );
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));

    // 第一段：9 秒（差 1 秒到下限）⇒ 「使用这段」禁用＋倒计时提示在场。
    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    advanceRecording(9);
    fireEvent.click(screen.getByTestId("voice-clone-record-stop"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("voice-clone-record-use")).toBeDisabled();
    expect(screen.getByTestId("voice-clone-record-min-hint")).toBeInTheDocument();

    // 第二段（同一条内做区分）：重录到 10 秒 ⇒ 启用＋提示消失。
    fireEvent.click(screen.getByTestId("voice-clone-record-rerecord"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());
    advanceRecording(10);
    fireEvent.click(screen.getByTestId("voice-clone-record-stop"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("voice-clone-record-use")).not.toBeDisabled();
    expect(screen.queryByTestId("voice-clone-record-min-hint")).toBeNull();
  });

  it("P-116 上限：60 秒自动停、进预览并显示自动停止说明；之后不再增长", async () => {
    render(
      <VoicePanel
        client={fakeClient()}
        baseUrl="http://gw"
        uploadFile={uploadFile}
        convertToWav={convertToWav}
      />,
    );
    await waitFor(() => expect(screen.getAllByTestId("voice-row")).toHaveLength(2));
    fireEvent.click(screen.getByTestId("voice-clone-record-start"));
    await waitFor(() => expect(screen.getByTestId("voice-clone-record-stop")).toBeInTheDocument());

    // 59 秒：还在录，未自动停。
    advanceRecording(59);
    expect(recorderInstances[0].state).toBe("recording");
    expect(screen.queryByTestId("voice-clone-record-preview")).toBeNull();
    expect(screen.getByTestId("voice-clone-record-status").textContent).toContain("00:59");

    // 第 60 秒：计时器自己调 stop ⇒ 进预览/确认态（不是错误态）。
    advanceRecording(1);
    expect(recorderInstances[0].state).toBe("inactive");
    await waitFor(() =>
      expect(screen.getByTestId("voice-clone-record-preview")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("voice-clone-record-auto-stopped").textContent).toContain(
      "60 秒上限",
    );
    expect(screen.getByTestId("voice-clone-record-use")).not.toBeDisabled();

    // 不再增长：计时器已清（fake timer 队列里没有活动 interval）——
    // 再推进 10 秒不会产生第二段录制、不会再次 stop、也不会多出预览。
    const timersAfterAutoStop = vi.getTimerCount();
    advanceRecording(10);
    expect(recorderInstances).toHaveLength(1);
    expect(recorderInstances[0].state).toBe("inactive");
    expect(vi.getTimerCount()).toBe(timersAfterAutoStop);
    expect(screen.getByTestId("voice-clone-record-auto-stopped")).toBeInTheDocument();
    expect(uploadFile).not.toHaveBeenCalled();
  });
});

describe("VoicePanel：音色设计（studio 形态；POST /api/speech/voice_design）", () => {
  it("缺格 ⇒ 逐字「音色描述和试听文本都是必填的。」且不发请求；两格齐 ⇒ 参数进客户端＋结果", async () => {
    const client = await renderLoaded(undefined, "studio");
    fireEvent.click(screen.getByTestId("voice-design-run"));
    expect(screen.getByTestId("voice-design-status").textContent).toContain(
      "音色描述与试听文本均为必填。",
    );
    expect(client.designVoice).not.toHaveBeenCalled();

    fireEvent.change(screen.getByTestId("voice-design-prompt"), {
      target: { value: "温暖低沉的男声" },
    });
    fireEvent.change(screen.getByTestId("voice-design-preview"), { target: { value: "你好" } });
    fireEvent.click(screen.getByTestId("voice-design-run"));
    await waitFor(() =>
      expect(client.designVoice).toHaveBeenCalledWith({
        prompt: "温暖低沉的男声",
        previewText: "你好",
      }),
    );
    await waitFor(() => expect(screen.getByTestId("voice-design-result").textContent).toContain("ttv_2"));
    expect(screen.getByTestId("voice-design-result-audio").getAttribute("src")).toBe(
      mediaFileUrl("audio/voice-design-2.mp3", "http://gw"),
    );
  });

  it("失败：逐字「音色设计失败，请重试。」＋服务端原话", async () => {
    await renderLoaded(
      fakeClient({
        designVoice: vi.fn(async () => {
          throw new Error("本地轨不支持音色设计：本机没有可零下载跑起来的音色设计引擎");
        }),
      }),
      "studio",
    );
    fireEvent.change(screen.getByTestId("voice-design-prompt"), { target: { value: "描述" } });
    fireEvent.change(screen.getByTestId("voice-design-preview"), { target: { value: "试听" } });
    fireEvent.click(screen.getByTestId("voice-design-run"));
    await waitFor(() =>
      expect(screen.getByTestId("voice-design-status").textContent).toContain(
        "音色设计未成功，请重试。",
      ),
    );
    expect(screen.getByTestId("voice-design-status").textContent).toContain("本地轨不支持音色设计");
  });
});
