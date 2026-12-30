/** 音频卡「语音模型 ＋ 动态参数」（2026-10-30 用户令）。
 *
 * 钉四件（用户原话与口径见 `voice/SpeechModelParams.tsx` / `voice/speechModelsApi.ts`）：
 * 1. 选到模型后**按注册表声明**画参数（speech-2.8-hd：音色/语速/情绪；seed-audio：
 *    语速/音量/音调，无情绪）；
 * 2. 换模型：新模型也支持的参数保留，不支持的**从卡上删掉**（不显示也不提交）；
 * 3. 生成体按当前模型白名单过滤（`volume → vol`），不与上一模型的档位串味；
 * 4. 清单失败照实说＋重试。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useCallback, useEffect, useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, useReactFlow, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import {
  GenerateClientProvider,
  type GenerationClient,
  type GenerateSpeechResult,
} from "../generation/generationApi";
import { WorkflowListProvider } from "./workflowListApi";
import type { SpeechModelEntry } from "../voice/speechModelsApi";
import { createAssetIndexStore, setAssetIndexStore } from "../tags/assetIndex";

const speechModelsMock = vi.hoisted(() => ({
  models: [] as SpeechModelEntry[],
  error: null as Error | null,
  calls: 0,
}));

vi.mock("../voice/speechModelsApi", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../voice/speechModelsApi")>();
  return {
    ...actual,
    createSpeechModelsClient: () => ({
      listSpeechModels: async () => {
        speechModelsMock.calls += 1;
        if (speechModelsMock.error !== null) throw speechModelsMock.error;
        return speechModelsMock.models;
      },
    }),
  };
});

const voicesMock = vi.hoisted(() => ({
  voices: [
    { voice_id: "voice-warm", name: "温暖少女" },
    { voice_id: "voice-deep", name: "沉稳男声" },
  ],
  error: null as Error | null,
}));

vi.mock("../voice/voiceApi", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../voice/voiceApi")>();
  return {
    ...actual,
    createVoiceClient: () => ({
      listVoices: async () => {
        if (voicesMock.error !== null) throw voicesMock.error;
        return voicesMock.voices;
      },
      cloneVoice: async () => ({ voice_id: "" }),
      designVoice: async () => ({ voice_id: "", trial_audio_url: "" }),
      isolateVoice: async () => ({ ok: true, path: "" }),
    }),
  };
});

const SPEECH_MODELS: SpeechModelEntry[] = [
  {
    id: "speech-2.8-hd",
    name: "Speech-2.8-HD",
    backend: "minimax_tts",
    params: {
      voice_id: { type: "select", label: "音色", options: ["Friendly_Person"], default: "Friendly_Person" },
      speed: { type: "slider", label: "语速", min: 0.5, max: 2, step: 0.25, default: "1" },
      emotion: {
        type: "select",
        label: "情绪",
        options: ["calm", "happy"],
        default: "",
        optional: true,
      },
    },
  },
  {
    id: "seed-audio-1.0",
    name: "Seed Audio 1.0",
    backend: "seedaudio",
    params: {
      speed: { type: "slider", label: "语速", min: 0.5, max: 2, step: 0.1, default: "1" },
      volume: { type: "slider", label: "音量", min: 0.5, max: 2, step: 0.1, default: "1" },
      pitch: { type: "slider", label: "音调", min: -12, max: 12, step: 1, default: "0" },
      sample_rate: { type: "select", label: "采样率", options: ["16000", "24000"], default: "24000" },
    },
  },
];

afterEach(cleanup);

beforeEach(() => {
  HTMLMediaElement.prototype.play = vi.fn(async () => {});
  HTMLMediaElement.prototype.pause = vi.fn();
  HTMLMediaElement.prototype.load = vi.fn();
  setAssetIndexStore(createAssetIndexStore());
  speechModelsMock.models = SPEECH_MODELS;
  speechModelsMock.error = null;
  speechModelsMock.calls = 0;
  voicesMock.error = null;
});

function fakeClient(): { client: GenerationClient; generateSpeech: ReturnType<typeof vi.fn> } {
  const generateSpeech = vi.fn(
    async (): Promise<GenerateSpeechResult> => ({ ok: true, path: "a.mp3", duration: 1 }),
  );
  const ok = { ok: true as const, nodeId: "n", executionId: "e", plan: {} };
  return {
    generateSpeech,
    client: {
      generateImage: vi.fn(async () => ok),
      submitImage: vi.fn(async () => ({ ok: true as const, task_id: "t", status: "p", media_type: "image" })),
      generateVideo: vi.fn(async () => ok),
      submitVideo: vi.fn(async () => ({ ok: true as const, task_id: "t", status: "p", media_type: "video" })),
      generateSpeech,
      submitSpeech: vi.fn(async () => ({ ok: true as const, task_id: "t", status: "p", media_type: "speech" })),
    },
  };
}

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "a1",
    type: overrides.type ?? "audio",
    data: overrides.data ?? {},
    selected: false,
    position: { x: 0, y: 0 },
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function StatefulCard({
  initialData,
  client,
}: {
  initialData: Record<string, unknown>;
  client?: GenerationClient;
}) {
  const [data, setData] = useState(initialData);
  const updateNodeData = useCallback((_nodeId: string, patch: Record<string, unknown>) => {
    setData((previous) => ({ ...previous, ...patch }));
    return true;
  }, []);
  const { setNodes } = useReactFlow<CanvasFlowNode>();
  useEffect(() => {
    setNodes([
      {
        id: "a1",
        type: "audio",
        position: { x: 0, y: 0 },
        positions: { workflow: { x: 0, y: 0 } },
        data,
      } as CanvasFlowNode,
    ]);
  }, [data, setNodes]);
  return (
    <NodeDataWriteProvider value={updateNodeData}>
      <GenerateClientProvider value={client ?? fakeClient().client}>
        <WorkflowListProvider value={async () => []}>
          <MediaNode {...nodeProps({ data })} />
        </WorkflowListProvider>
      </GenerateClientProvider>
    </NodeDataWriteProvider>
  );
}

function renderCard(initialData: Record<string, unknown>, client?: GenerationClient) {
  render(
    <ReactFlowProvider defaultNodes={[]}>
      <StatefulCard initialData={initialData} client={client} />
    </ReactFlowProvider>,
  );
  openMediaDetail();
}

async function pickSpeechModel(modelId: string): Promise<void> {
  const select = (await screen.findByTestId("speech-model-select")) as HTMLSelectElement;
  fireEvent.change(select, { target: { value: modelId } });
  await waitFor(() => expect((screen.getByTestId("speech-model-select") as HTMLSelectElement).value).toBe(modelId));
}

describe("P2 音频参数真话（2026-11-11）", () => {
  it("★ A：情绪/音量/音调三格各带常驻「仅云端」说明；语速/音色不带", async () => {
    renderCard({ name: "音卡", prompt: "念这段", voiceId: "voice-warm" });
    await pickSpeechModel("speech-2.8-hd");
    const emotionNote = screen.getByTestId("speech-param-cloud-only-emotion");
    expect(emotionNote.textContent).toContain("仅云端");
    expect(emotionNote.textContent).toContain("本机版会忽略");
    expect(screen.queryByTestId("speech-param-cloud-only-speed")).toBeNull();
    expect(screen.queryByTestId("speech-param-cloud-only-voice_id")).toBeNull();

    await pickSpeechModel("seed-audio-1.0");
    expect(screen.getByTestId("speech-param-cloud-only-volume").textContent).toContain("仅云端");
    expect(screen.getByTestId("speech-param-cloud-only-pitch").textContent).toContain("仅云端");
    expect(screen.queryByTestId("speech-param-cloud-only-speed")).toBeNull();
  });

  it("★ B：seed-audio 模型入口标注「暂不可用：仅云端未接」，仍可选、不删除", async () => {
    renderCard({ name: "音卡", prompt: "念这段", voiceId: "voice-warm" });
    const select = (await screen.findByTestId("speech-model-select")) as HTMLSelectElement;
    const seedOption = Array.from(select.options).find(
      (option) => option.value === "seed-audio-1.0",
    );
    expect(seedOption?.textContent).toContain("暂不可用");
    expect(seedOption?.textContent).toContain("仅云端未接");
    expect(
      Array.from(select.options).find((option) => option.value === "speech-2.8-hd")?.textContent,
    ).not.toContain("暂不可用");

    await pickSpeechModel("seed-audio-1.0");
    const note = screen.getByTestId("speech-model-cloud-unavailable");
    expect(note.textContent).toContain("暂不可用");
    expect(note.textContent).toContain("仅云端未接");
  });
});

describe("参数集随模型切换（照注册表画，不手写）", () => {
  it("speech-2.8-hd ⇒ 音色/语速/情绪；没有音量/音调/采样率", async () => {
    renderCard({ name: "音卡", prompt: "念这段", voiceId: "voice-warm" });
    await pickSpeechModel("speech-2.8-hd");
    // 音色已收敛到下方「音色」面板（2026-10-30 用户复核）：模型参数区不再画第二个音色选择器。
    expect(screen.queryByTestId("speech-param-voice_id")).toBeNull();
    expect(screen.getByTestId("speech-param-speed")).toBeTruthy();
    expect(screen.getByTestId("speech-param-emotion")).toBeTruthy();
    expect(screen.queryByTestId("speech-param-volume")).toBeNull();
    expect(screen.queryByTestId("speech-param-pitch")).toBeNull();
    // 真音色名只出现在**只读**的「当前音色」行（来自 /api/speech/voices）。
    await waitFor(() =>
      expect(screen.getByTestId("media-node-speech-current-voice").textContent).toContain(
        "温暖少女",
      ),
    );
  });

  it("seed-audio-1.0 ⇒ 语速/音量/音调；没有情绪；采样率不画（后端不消费）", async () => {
    renderCard({ name: "音卡", prompt: "念这段" });
    await pickSpeechModel("seed-audio-1.0");
    expect(screen.getByTestId("speech-param-speed")).toBeTruthy();
    expect(screen.getByTestId("speech-param-volume")).toBeTruthy();
    expect(screen.getByTestId("speech-param-pitch")).toBeTruthy();
    expect(screen.queryByTestId("speech-param-emotion")).toBeNull();
    expect(screen.queryByTestId("speech-param-sample_rate")).toBeNull();
  });
});

describe("换模型：支持的值保留、不支持的不提交", () => {
  it("从 speech-2.8-hd（speed=1.5, emotion=happy）切到 seed-audio ⇒ speed 保留、emotion 从卡上删掉", async () => {
    renderCard({
      name: "音卡",
      prompt: "念这段",
      speech_model_id: "speech-2.8-hd",
      speech_params: { speed: "1.5", emotion: "happy" },
    });
    await waitFor(() =>
      expect((screen.getByTestId("speech-model-select") as HTMLSelectElement).value).toBe(
        "speech-2.8-hd",
      ),
    );
    await pickSpeechModel("seed-audio-1.0");
    // Slider 是 Radix 复合件（Root 上 not an <input>）；读旁边那格数值。
    expect(screen.getByTestId("speech-param-speed-value").textContent).toBe("1.5");
    expect(screen.queryByTestId("speech-param-emotion")).toBeNull();
  });

  it("生成体按当前模型白名单过滤：seed-audio 不发 emotion；volume 映射成 vol", async () => {
    const fake = fakeClient();
    render(
      <ReactFlowProvider defaultNodes={[]}>
        <NodeDataWriteProvider value={() => true}>
          <GenerateClientProvider value={fake.client}>
            <WorkflowListProvider value={async () => []}>
              <MediaNode
                {...nodeProps({
                  data: {
                    name: "音卡",
                    prompt: "念这段",
                    voiceId: "voice-warm",
                    speech_model_id: "seed-audio-1.0",
                    speech_params: { speed: "1.25", volume: "1.5", emotion: "happy" },
                  },
                })}
              />
            </WorkflowListProvider>
          </GenerateClientProvider>
        </NodeDataWriteProvider>
      </ReactFlowProvider>,
    );
    openMediaDetail();
    // 等注册表到达（参数控件画出来）再点生成——模型未到时白名单为空，体里只有 voice。
    await screen.findByTestId("speech-param-speed");
    fireEvent.click(screen.getByTestId("media-node-speech"));
    await waitFor(() => expect(fake.generateSpeech).toHaveBeenCalledTimes(1));
    const body = fake.generateSpeech.mock.calls[0][0] as {
      model_id?: string;
      params?: Record<string, string>;
    };
    expect(body.model_id).toBe("seed-audio-1.0");
    expect(body.params).toMatchObject({ voice_id: "voice-warm", speed: "1.25", vol: "1.5" });
    // 上一模型留下的 emotion 不进 seed-audio 的体（模型没声明）。
    expect(body.params).not.toHaveProperty("emotion");
  });
});

describe("音色收敛：一个真值、一个选择面（2026-10-30 用户复核）", () => {
  it("参数区/生成块都不再出第二个选择器；分区标题「音色」只出现一次；当前音色只读显示", async () => {
    renderCard({ name: "音卡", prompt: "念这段", voiceId: "voice-warm" });
    await waitFor(() =>
      expect(screen.getByTestId("media-node-speech-current-voice").textContent).toContain(
        "温暖少女",
      ),
    );
    expect(screen.queryByTestId("speech-param-voice_id")).toBeNull();
    expect(screen.queryByTestId("media-node-voice-select")).toBeNull();
    expect(screen.queryByTestId("voice-panel-title")).toBeNull();
    expect(screen.getAllByText("音色", { exact: true })).toHaveLength(1);
    expect(screen.getByTestId("media-node-detail-section-voice")).toBeTruthy();
    expect(screen.getByTestId("voice-pick-voice-warm").getAttribute("aria-pressed")).toBe("true");
  });

  it("在音色面板点「用这个音色」⇒ 当前音色行同步、生成体用新值（没有第二份旧值）", async () => {
    const fake = fakeClient();
    renderCard({ name: "音卡", prompt: "念这段", voiceId: "voice-warm" }, fake.client);
    await waitFor(() =>
      expect(screen.getByTestId("media-node-speech-current-voice").textContent).toContain(
        "温暖少女",
      ),
    );
    await waitFor(() => expect(screen.getByTestId("voice-pick-voice-deep")).toBeTruthy());
    fireEvent.click(screen.getByTestId("voice-pick-voice-deep"));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-speech-current-voice").textContent).toContain(
        "沉稳男声",
      ),
    );
    expect(screen.getByTestId("voice-pick-voice-deep").getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByTestId("voice-pick-voice-warm").getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(screen.getByTestId("media-node-speech"));
    await waitFor(() => expect(fake.generateSpeech).toHaveBeenCalledTimes(1));
    const body = fake.generateSpeech.mock.calls[0][0] as { params?: Record<string, string> };
    expect(body.params).toMatchObject({ voice_id: "voice-deep" });
  });

  it("「恢复为服务端默认音色」⇒ 当前行回落、生成体整键没有 params", async () => {
    const fake = fakeClient();
    renderCard({ name: "音卡", prompt: "念这段", voiceId: "voice-warm" }, fake.client);
    await waitFor(() =>
      expect(screen.getByTestId("media-node-speech-current-voice").textContent).toContain(
        "温暖少女",
      ),
    );
    fireEvent.click(screen.getByTestId("media-node-voice-use-default"));
    await waitFor(() =>
      expect(screen.getByTestId("media-node-speech-current-voice").textContent).toContain(
        "服务端默认",
      ),
    );
    expect(screen.queryByTestId("media-node-voice-use-default")).toBeNull();
    fireEvent.click(screen.getByTestId("media-node-speech"));
    await waitFor(() => expect(fake.generateSpeech).toHaveBeenCalledTimes(1));
    const body = fake.generateSpeech.mock.calls[0][0] as Record<string, unknown>;
    expect(body).not.toHaveProperty("params");
  });

  it("写回失败 ⇒ 音色区 role=alert 出声，当前音色不改成未存上的值", async () => {
    const fake = fakeClient();
    render(
      <ReactFlowProvider defaultNodes={[]}>
        <NodeDataWriteProvider value={() => false}>
          <GenerateClientProvider value={fake.client}>
            <WorkflowListProvider value={async () => []}>
              <MediaNode
                {...nodeProps({
                  data: { name: "音卡", prompt: "念这段", voiceId: "voice-warm" },
                })}
              />
            </WorkflowListProvider>
          </GenerateClientProvider>
        </NodeDataWriteProvider>
      </ReactFlowProvider>,
    );
    openMediaDetail();
    await waitFor(() =>
      expect(screen.getByTestId("media-node-speech-current-voice").textContent).toContain(
        "温暖少女",
      ),
    );
    await waitFor(() => expect(screen.getByTestId("voice-pick-voice-deep")).toBeTruthy());
    fireEvent.click(screen.getByTestId("voice-pick-voice-deep"));
    const alert = await screen.findByTestId("media-node-speech-voice-write-error");
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toContain("音色没能保存");
    expect(screen.getByTestId("media-node-speech-current-voice").textContent).toContain("温暖少女");
  });

  it("音色清单失败 ⇒ 面板 role=alert 原话，但「生成语音」仍可点、仍发请求", async () => {
    voicesMock.error = new Error("voices 502");
    const fake = fakeClient();
    renderCard({ name: "音卡", prompt: "念这段" }, fake.client);
    await waitFor(() =>
      expect(screen.getByTestId("voice-library-status").getAttribute("role")).toBe("alert"),
    );
    const alert = screen.getByTestId("voice-library-status");
    expect(alert.textContent).toContain("voices 502");
    const button = screen.getByTestId("media-node-speech") as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    await waitFor(() => expect(fake.generateSpeech).toHaveBeenCalledTimes(1));
  });
});

describe("清单失败：照实说 ＋ 重试", () => {
  it("失败 ⇒ role=alert 原话 ＋ 重试钮", async () => {
    speechModelsMock.error = new Error("speech models 503");
    renderCard({ name: "音卡", prompt: "念这段" });
    const error = await screen.findByTestId("speech-model-error");
    expect(error.getAttribute("role")).toBe("alert");
    expect(error.textContent).toContain("speech models 503");
    const before = speechModelsMock.calls;
    fireEvent.click(screen.getByTestId("speech-model-retry"));
    await waitFor(() => expect(speechModelsMock.calls).toBeGreaterThan(before));
  });
});
