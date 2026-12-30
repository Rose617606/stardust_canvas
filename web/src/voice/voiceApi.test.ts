/** E 语音族客户端（B12）—— 路径/方法/体逐条钉死。
 *
 * 期望值出处＝`src/server/routers/voice_isolation.py` 逐条实读（下称「同件」；一律「路径＋符号名」
 * 为主键，见 `CLAUDE.md` §5.1）：
 * - `GET /api/speech/voices` → **200 裸数组**（同件 `speech_voices_route`；条目原样透传）
 * - `POST /api/speech/voice_clone` → **201** `{voice_id, demo_audio?, input_sensitive_type?}`
 *   （同件 `voice_clone_route`；体八键白名单 `VOICE_CLONE_FIELDS`，两格必填＝`audio_path`／三布尔可缺）
 * - `POST /api/speech/voice_design` → **201** `{voice_id, trial_audio_url}`（同件 `voice_design_route`）
 * - `POST /api/speech/voice_isolation` → **201** `{ok, path}`（同件 `voice_isolation_route`；
 *   体四键白名单 `VOICE_ISOLATION_FIELDS`）
 */

import { describe, expect, it, vi } from "vitest";
import { VoiceApiError, createVoiceClient } from "./voiceApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const VOICES_BODY = [
  {
    voice_id: "Chinese (Mandarin)_Warm_Girl",
    name: "温暖少女",
    language: "Chinese",
    gender: "女",
    accent: "Mandarin",
    age: "青年",
  },
  { voice_id: "Friendly_Person", name: "Friendly Person", language: "Chinese" },
];

describe("voiceApi：音色列表（GET /api/speech/voices）", () => {
  it("GET 裸数组：URL/方法/无体；条目原样回（含可选格）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, VOICES_BODY));
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    const voices = await client.listVoices();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit | undefined];
    expect(url).toBe("http://gw/api/speech/voices");
    expect(init?.method).toBe("GET");
    expect(init?.body).toBeUndefined();
    expect(voices).toHaveLength(2);
    expect(voices[0].voice_id).toBe("Chinese (Mandarin)_Warm_Girl");
    expect(voices[0].accent).toBe("Mandarin");
  });

  it("条目清洗：缺 voice_id 的行丢掉；name 缺/非串 ⇒ 回落 voice_id（防御，外部输入）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, [
        { name: "没有 id 的行" },
        { voice_id: "only_id" },
        { voice_id: "num_name", name: 7 },
        "不是对象",
      ]),
    );
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    const voices = await client.listVoices();
    expect(voices.map((voice) => voice.voice_id)).toEqual(["only_id", "num_name"]);
    expect(voices[0].name).toBe("only_id");
    expect(voices[1].name).toBe("num_name");
  });

  it("回体不是数组 ⇒ 空数组（不抛：列表面空态照常上屏）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: false }));
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    await expect(client.listVoices()).resolves.toEqual([]);
  });
});

describe("voiceApi：音色克隆（POST /api/speech/voice_clone）", () => {
  it("必填只有 audio_path：不给可选格 ⇒ 体里只一个键", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { voice_id: "hub_1", demo_audio: "http://cdn/demo.mp3" }),
    );
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.cloneVoice({ audioPath: "audio/ref.mp3" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/speech/voice_clone");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ audio_path: "audio/ref.mp3" });
    expect(result.voice_id).toBe("hub_1");
    expect(result.demo_audio).toBe("http://cdn/demo.mp3");
  });

  it("八个键齐发：四字符串＋三布尔逐字进体（空格串不发）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { voice_id: "hub_2" }));
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    await client.cloneVoice({
      audioPath: "audio/ref.mp3",
      promptAudioPath: "audio/prompt.wav",
      promptText: "这是一段提示",
      demoText: "试听一下",
      demoModel: "speech-2.8-hd",
      needNoiseReduction: true,
      needVolumeNormalization: false,
      aigcWatermark: true,
    });
    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({
      audio_path: "audio/ref.mp3",
      prompt_audio_path: "audio/prompt.wav",
      prompt_text: "这是一段提示",
      demo_text: "试听一下",
      demo_model: "speech-2.8-hd",
      need_noise_reduction: true,
      need_volume_normalization: false,
      aigc_watermark: true,
    });
  });

  // k5 订正（2026-10-11 复核 `cbe213fd`）：用例名原写「服务端 `@IsOptional` 只挡 null；
  // 空串会踩 `isNotEmpty` 那族」**不确**——四个可选字符串只过 `IsString`，服务端收空串也不会拒；
  // 本用例钉的仍是"可选键不给就不发"这条**我方口径**（少发键＝少一种漂）。
  it("空串/纯空白可选项不发键（按可选键的缺省语义；服务端收空串不拒，两种做法都收）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { voice_id: "hub_3" }));
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    await client.cloneVoice({
      audioPath: "audio/ref.mp3",
      promptText: "   ",
      demoText: "",
      demoModel: "",
    });
    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ audio_path: "audio/ref.mp3" });
  });

  it("201 但回体缺 voice_id ⇒ 报错（不静默给空 id）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { demo_audio: "x.mp3" }));
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    const error = await client.cloneVoice({ audioPath: "a.mp3" }).catch((err: unknown) => err);
    expect(error).toBeInstanceOf(VoiceApiError);
    expect((error as VoiceApiError).message).toContain("voice_id");
  });
});

describe("voiceApi：音色设计（POST /api/speech/voice_design）", () => {
  it("体两键 {prompt, preview_text}；回 {voice_id, trial_audio_url}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(201, { voice_id: "ttv_9", trial_audio_url: "audio/voice-design-1.mp3" }),
    );
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.designVoice({ prompt: "温暖低沉的男声", previewText: "你好" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/speech/voice_design");
    expect(JSON.parse(String(init.body))).toEqual({
      prompt: "温暖低沉的男声",
      preview_text: "你好",
    });
    expect(result).toEqual({ voice_id: "ttv_9", trial_audio_url: "audio/voice-design-1.mp3" });
  });
});

describe("voiceApi：人声去噪（POST /api/speech/voice_isolation）", () => {
  it("体 {audio_path, filename}；filename 由路径派生（`basename-isolated`）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(201, { ok: true, path: "audio/voice-isolated.mp3" }));
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.isolateVoice({ audioPath: "audio/voice.wav" });
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/speech/voice_isolation");
    expect(JSON.parse(String(init.body))).toEqual({
      audio_path: "audio/voice.wav",
      filename: "voice-isolated",
    });
    expect(result).toEqual({ ok: true, path: "audio/voice-isolated.mp3" });
  });

  it("400 域内闸：码与原句进 VoiceApiError（两键信封）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(400, {
        code: "VOICE_ISOLATION_INVALID",
        message: "voice isolation input exceeds 300s (got 301.3s): D:/ws/audio/long.mp3",
      }),
    );
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    const error = await client
      .isolateVoice({ audioPath: "audio/long.mp3" })
      .catch((err: unknown) => err);
    expect(error).toBeInstanceOf(VoiceApiError);
    expect((error as VoiceApiError).status).toBe(400);
    expect((error as VoiceApiError).code).toBe("VOICE_ISOLATION_INVALID");
    expect((error as VoiceApiError).message).toContain("exceeds 300s");
  });

  it("网络层失败：包成 status 0，不静默", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    const client = createVoiceClient({ baseUrl: "http://gw", fetchImpl });
    const error = await client.listVoices().catch((err: unknown) => err);
    expect(error).toBeInstanceOf(VoiceApiError);
    expect((error as VoiceApiError).status).toBe(0);
    expect((error as VoiceApiError).message).toContain("Failed to fetch");
  });

  it("构造期：baseUrl 缺失当场抛（同族 archive/memory 客户端同一条防御）", () => {
    expect(() => createVoiceClient({ baseUrl: "" })).toThrow(/baseUrl is required/);
  });
});
