/** `/api/edit/*` 三条图片小件口的传输面 —— 单元测（2026-10-10 夜班 B2）。
 *
 * 每条用例盯一条可复现的契约（出处行号在 `mediaEditApi.ts` 模块头）：
 * 打哪条 URL、发什么键（**逐一对 DTO 白名单，多一个都不发**）、
 * 成功体三键、失败体两种（图片编辑族 `{ok:false,error,user_message}`／本边界 `{code,message}`）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createMediaEditClient,
  MediaEditApiError,
  ASR_API_PATH,
  ASR_MEDIAKIT_API_PATH,
  ASR_WHISPER_API_PATH,
  CONCATENATE_VIDEOS_API_PATH,
  EMBED_AUDIO_API_PATH,
  ENHANCE_IMAGE_API_PATH,
  ERASE_API_PATH,
  EXTRACT_AUDIO_API_PATH,
  LAYER_DECOMPOSE_API_PATH,
  LIP_SYNC_API_PATH,
  MOVE_OBJECT_API_PATH,
  MOVE_OBJECT_PROMPT_MAX_LENGTH,
  OUTPAINT_API_PATH,
  REDRAW_API_PATH,
  REMOVE_BACKGROUND_API_PATH,
  SUPER_RESOLUTION_API_PATH,
  SUPER_RESOLUTION_PREVIEW_API_PATH,
  VIDEO_UPSCALE_API_PATH,
  TEXT_EDIT_API_PATH,
} from "./mediaEditApi";

const BASE_URL = "http://gw.test";
const OK_BODY = {
  ok: true,
  path: "output_files/edit/x.png",
  width: 512,
  height: 512,
  // P-53（2026-10-18）：成功体自报真生效／被忽略的参数。
  applied_params: [] as string[],
  ignored_params: {} as Record<string, string>,
};

type FetchCall = { url: string; init: RequestInit };

function fakeFetch(payload: unknown, status = 201) {
  const calls: FetchCall[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init: init ?? {} });
    return { ok: status >= 200 && status < 300, status, json: async () => payload } as Response;
  }) as unknown as typeof fetch;
  return { fetchImpl, calls };
}

function clientWith(payload: unknown, status = 201) {
  const { fetchImpl, calls } = fakeFetch(payload, status);
  return { client: createMediaEditClient({ baseUrl: BASE_URL, fetchImpl }), calls };
}

function bodyOf(call: FetchCall): Record<string, unknown> {
  return JSON.parse(String(call.init.body)) as Record<string, unknown>;
}

afterEach(() => vi.restoreAllMocks());

describe("mediaEditApi：三条口打哪条 URL、发什么键", () => {
  it("去背景：POST /api/edit/remove-background，键恰三格（image_path／source_node_id／filename）", async () => {
    const { client, calls } = clientWith(OK_BODY);
    const result = await client.removeBackground({
      image_path: "a1-e2e-probe.png",
      source_node_id: "card-1",
      filename: "remove-bg-card-1",
      // 故意多塞一个白名单外的键：出口必须没了它（B1 的教训——多一个键是 400）。
      ...({ position: { x: 1, y: 2 } } as Record<string, unknown>),
    });
    expect(calls[0].url).toBe(`${BASE_URL}${REMOVE_BACKGROUND_API_PATH}`);
    expect(calls[0].init.method).toBe("POST");
    expect(bodyOf(calls[0])).toEqual({
      image_path: "a1-e2e-probe.png",
      source_node_id: "card-1",
      filename: "remove-bg-card-1",
    });
    expect(result).toEqual(OK_BODY);
  });

  it("超分：POST /api/edit/enhance-image，tool_version 是写死的 professional", async () => {
    const { client, calls } = clientWith(OK_BODY);
    await client.enhanceImage({
      image_path: "a.png",
      source_node_id: "n1",
      filename: "sr-n1",
      tool_version: "professional",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${ENHANCE_IMAGE_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      image_path: "a.png",
      source_node_id: "n1",
      filename: "sr-n1",
      tool_version: "professional",
    });
  });

  it("擦除：POST /api/edit/erase（data URI＋resolution 必填，bboxes 照发）", async () => {
    const { client, calls } = clientWith(OK_BODY);
    await client.eraseImage({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      bboxes: [{ x1: 1, y1: 2, x2: 30, y2: 40 }],
      aspect_ratio: 1,
      source_node_id: "n1",
      filename: "erase-n1",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${ERASE_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      bboxes: [{ x1: 1, y1: 2, x2: 30, y2: 40 }],
      aspect_ratio: 1,
      source_node_id: "n1",
      filename: "erase-n1",
    });
  });

  it("P-53：成功体里的 applied_params／ignored_params 要读出来（上屏靠它们）", async () => {
    const { client } = clientWith({
      ...OK_BODY,
      applied_params: ["bbox"],
      ignored_params: { resolution: "本地轨按源图尺寸擦除，分辨率设置暂不生效" },
    });
    const result = await client.enhanceImage({ image_path: "a.png" });
    expect(result.applied_params).toEqual(["bbox"]);
    expect(result.ignored_params).toEqual({
      resolution: "本地轨按源图尺寸擦除，分辨率设置暂不生效",
    });
  });
});

describe("mediaEditApi：本地守卫（不浪费注定 400 的往返）", () => {
  it("image_path 空 / data URI 空 / resolution 不在三档 ⇒ 本地挡，不发请求", async () => {
    const { client, calls } = clientWith(OK_BODY);
    await expect(client.removeBackground({ image_path: "" })).rejects.toThrow(MediaEditApiError);
    await expect(client.enhanceImage({ image_path: "" })).rejects.toThrow(MediaEditApiError);
    await expect(
      client.eraseImage({ image_data_uri: "", resolution: "2K" }),
    ).rejects.toThrow(MediaEditApiError);
    await expect(
      client.eraseImage({
        image_data_uri: "data:image/png;base64,AA",
        // 故意给一个域外的值（TS 会拦——这里就是要测运行时那道闸，故强转）。
        resolution: "8K" as unknown as "1K" | "2K" | "4K",
      }),
    ).rejects.toThrow(MediaEditApiError);
    expect(calls).toHaveLength(0);
  });

  it("baseUrl 缺失当场抛（同族防御）", () => {
    expect(() => createMediaEditClient({ baseUrl: "" })).toThrow(/baseUrl/);
  });
});

describe("mediaEditApi：失败面（照后端两张体）", () => {
  it("★ 图片编辑族 500：`{ok:false,error,user_message}` ⇒ 亮 user_message（说人话的那句）", async () => {
    const { client } = clientWith(
      {
        ok: false,
        error: "Image remove background failed: 本地轨的工作流 'birefnet_remove_bg' 取不到：…",
        user_message: "本地轨的工作流 'birefnet_remove_bg' 取不到：…要落在那个目录下。",
      },
      500,
    );
    const error = await client
      .removeBackground({ image_path: "a.png" })
      .catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(MediaEditApiError);
    expect((error as MediaEditApiError).status).toBe(500);
    expect((error as MediaEditApiError).message).toContain("birefnet_remove_bg");
    expect((error as MediaEditApiError).message).toContain("目录");
    // 真的那句话（user_message）而不是 `… failed: …` 那层壳。
    expect((error as MediaEditApiError).message.startsWith("本地轨的工作流")).toBe(true);
  });

  it("本边界 400：`{code,message}` ⇒ status 与 code 都带出来", async () => {
    const { client } = clientWith(
      { code: "INVALID_REQUEST", message: "property position should not exist" },
      400,
    );
    const error = await client
      .removeBackground({ image_path: "a.png" })
      .catch((caught: unknown) => caught);
    expect((error as MediaEditApiError).status).toBe(400);
    expect((error as MediaEditApiError).code).toBe("INVALID_REQUEST");
  });

  it("★ P-261 运行时未启动 503：读结构字段 message ＋ hint，不靠硬编码文案", async () => {
    const message = "本地运行时未启动或不可达";
    const hint = "先点『启动运行时』，或把 COMFYUI_BASE_URL 指向云卡上的 ComfyUI";
    const { client } = clientWith(
      { ok: false, code: "runtime-not-running", message, hint },
      503,
    );
    const error = await client
      .removeBackground({ image_path: "a.png" })
      .catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(MediaEditApiError);
    expect((error as MediaEditApiError).status).toBe(503);
    expect((error as MediaEditApiError).code).toBe("runtime-not-running");
    // hint 单列一格（结构可读）＋上屏那句同时带上两句（卡片只渲染 message）。
    expect((error as MediaEditApiError).hint).toBe(hint);
    expect((error as MediaEditApiError).message).toContain(message);
    expect((error as MediaEditApiError).message).toContain(hint);
  });

  it("非 JSON / 网络层炸 ⇒ 都出声（status 或原话）", async () => {
    // 非 2xx ＋ 体解不开 ⇒ 兜底那句只带状态码（不掩盖状态；体读不出就没有可读的话）。
    const badBody500 = (async () =>
      ({
        ok: false,
        status: 500,
        json: async () => {
          throw new SyntaxError("Unexpected token <");
        },
      }) as unknown as Response) as unknown as typeof fetch;
    const error500 = await createMediaEditClient({ baseUrl: BASE_URL, fetchImpl: badBody500 })
      .removeBackground({ image_path: "a.png" })
      .catch((caught: unknown) => caught);
    expect((error500 as MediaEditApiError).status).toBe(500);
    expect((error500 as MediaEditApiError).message).toContain("status 500");

    // 2xx ＋ 体解不开 ⇒ 契约破裂那句（成功那一侧不能拿半个回执）。
    const badBody201 = (async () =>
      ({
        ok: true,
        status: 201,
        json: async () => {
          throw new SyntaxError("Unexpected token <");
        },
      }) as unknown as Response) as unknown as typeof fetch;
    await expect(
      createMediaEditClient({ baseUrl: BASE_URL, fetchImpl: badBody201 }).removeBackground({
        image_path: "a.png",
      }),
    ).rejects.toThrow(/not valid JSON/);

    const throwing = (async () => {
      throw new Error("connect refused");
    }) as unknown as typeof fetch;
    const error = await createMediaEditClient({ baseUrl: BASE_URL, fetchImpl: throwing })
      .enhanceImage({ image_path: "a.png" })
      .catch((caught: unknown) => caught);
    expect((error as MediaEditApiError).status).toBe(0);
    expect((error as MediaEditApiError).message).toContain("connect refused");
  });

  it("成功体形状不对（缺 path）⇒ 报形状破裂，不拿半个回执当成功", async () => {
    const { client } = clientWith({ ok: true, width: 1, height: 1 });
    await expect(client.removeBackground({ image_path: "a.png" })).rejects.toThrow(/shape mismatch/);
  });
});

// ══════════════════════════════════════════════════════════════════════
// D 族另 11 条口（2026-10-11 链B·B14）—— 三条文件口（F-01/02/03）＋ ASR 三条
// （F-05/F-14/F-15）＋ 图片编辑族四条（卡 1／4／5／6）＋ 卡 8 layer-decompose。
// 期望值逐条对 DTO 白名单（`src/server/routers/media_edit.py` 的 `*_FIELDS`）。
// ══════════════════════════════════════════════════════════════════════

describe("mediaEditApi：文件三件（拼接／嵌音／抽音）", () => {
  it("拼接：POST /api/edit/concatenate-videos，体恰六格（白名单外的丢掉）", async () => {
    const { client, calls } = clientWith({ ok: true, path: "output_files/edit/m.mp4" });
    await client.concatenateVideos({
      video_paths: ["a.mp4", "b.mp4"],
      filename: "m",
      scale_mode: "max",
      target_width: 1080,
      target_height: 1920,
      // 白名单外（concatenate DTO 没有它）
      ...({ position: { x: 1 } } as Record<string, unknown>),
    });
    expect(calls[0].url).toBe(`${BASE_URL}${CONCATENATE_VIDEOS_API_PATH}`);
    expect(calls[0].init.method).toBe("POST");
    expect(bodyOf(calls[0])).toEqual({
      video_paths: ["a.mp4", "b.mp4"],
      filename: "m",
      scale_mode: "max",
      target_width: 1080,
      target_height: 1920,
    });
  });

  it("★ 嵌音：filename 必填非空（DTO 那一格）⇒ 本地挡；齐了才发四格", async () => {
    const { client, calls } = clientWith({ ok: true, path: "output_files/edit/e.mp4" });
    await expect(
      client.embedAudio({ video_path: "v.mp4", audio_path: "a.mp3", filename: "" }),
    ).rejects.toThrow(MediaEditApiError);
    expect(calls).toHaveLength(0);

    await client.embedAudio({
      video_path: "v.mp4",
      audio_path: "a.mp3",
      filename: "e",
      replace: true,
    });
    expect(calls[0].url).toBe(`${BASE_URL}${EMBED_AUDIO_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      video_path: "v.mp4",
      audio_path: "a.mp3",
      filename: "e",
      replace: true,
    });
  });

  it("★ 抽音：201 里 `{ok:false,error}` 是**结果**不是异常（自己吞错那一格）", async () => {
    const { client, calls } = clientWith({ ok: false, error: "Video has no audio track" });
    const result = await client.extractAudio({ video_path: "v.mov", source_node_id: "n1" });
    expect(result).toEqual({ ok: false, error: "Video has no audio track" });
    expect(calls[0].url).toBe(`${BASE_URL}${EXTRACT_AUDIO_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({ video_path: "v.mov", source_node_id: "n1" });
  });

  it("抽音：成功带 warnings 时照收（`silent_video_failed` 那一格）", async () => {
    const { client } = clientWith({
      ok: true,
      path: "output_files/edit/v-audio.mp3",
      warnings: ["silent_video_failed"],
    });
    const result = await client.extractAudio({ video_path: "v.mp4" });
    expect(result).toEqual({
      ok: true,
      path: "output_files/edit/v-audio.mp3",
      warnings: ["silent_video_failed"],
    });
  });
});

describe("mediaEditApi：ASR 三条", () => {
  it("★ 转写文本（F-05）：体恰三格；成功回 text/segments（provider 缺省就不写这个键）", async () => {
    const { client, calls } = clientWith({
      ok: true,
      text: "你好",
      segments: [
        { start: 0, end: 1, segment_description: "你好", words: [{ word: "你好", start: 0, end: 1 }] },
      ],
    });
    const result = await client.asr({ audio_path: "a.mp3", language: "auto" });
    expect(calls[0].url).toBe(`${BASE_URL}${ASR_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({ audio_path: "a.mp3", language: "auto" });
    expect(result.text).toBe("你好");
    expect(result.segments[0].segment_description).toBe("你好");
    expect("provider" in result).toBe(false);
  });

  it("★ 字幕文件（mediakit）：201 in-band 失败 ⇒ 原样回 `{ok:false,error,error_code}`", async () => {
    const { client, calls } = clientWith({
      ok: false,
      error: "MediaKit ASR failed: upstream 503",
      error_code: "backend_error",
    });
    const result = await client.asrMediaKit({
      video_path: "v.mp4",
      language: "zh",
      filename: "asr-n1",
    });
    expect(result).toEqual({
      ok: false,
      error: "MediaKit ASR failed: upstream 503",
      error_code: "backend_error",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${ASR_MEDIAKIT_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({ video_path: "v.mp4", language: "zh", filename: "asr-n1" });
  });

  it("★ 字幕文件（whisper）：DTO 没有 language ⇒ 发了也不进体", async () => {
    const { client, calls } = clientWith({ ok: true, path: "output_files/edit/asr-n1.srt" });
    await client.asrWhisper({
      video_path: "v.mp4",
      filename: "asr-n1",
      source_node_id: "n1",
      // TS 层没有这个键；这里就是要测运行时白名单（JSON 里真发进来的那一格）
      ...({ language: "other" } as Record<string, unknown>),
    });
    expect(calls[0].url).toBe(`${BASE_URL}${ASR_WHISPER_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      video_path: "v.mp4",
      filename: "asr-n1",
      source_node_id: "n1",
    });
  });
});

describe("mediaEditApi：图片编辑族另四条（卡 1／4／5／6）与卡 8", () => {
  it("★ 重绘：bbox 是**必填嵌套对象**（缺 ⇒ 本地挡）；体键照 DTO 十格", async () => {
    const { client, calls } = clientWith(OK_BODY);
    await expect(
      client.redrawImage({
        image_data_uri: "data:image/png;base64,AA",
        prompt: "换个天",
        resolution: "2K",
      } as unknown as Parameters<typeof client.redrawImage>[0]),
    ).rejects.toThrow(MediaEditApiError);
    expect(calls).toHaveLength(0);

    await client.redrawImage({
      image_data_uri: "data:image/png;base64,AA",
      bbox: { x1: 10, y1: 20, x2: 300, y2: 400 },
      prompt: "换个天",
      resolution: "2K",
      model: "seedream_5_pro",
      source_node_id: "n1",
      filename: "redraw-n1",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${REDRAW_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      image_data_uri: "data:image/png;base64,AA",
      bbox: { x1: 10, y1: 20, x2: 300, y2: 400 },
      prompt: "换个天",
      resolution: "2K",
      model: "seedream_5_pro",
      source_node_id: "n1",
      filename: "redraw-n1",
    });
  });

  it("★ 扩图：aspect_ratio 必填（DTO 那条 `@IsNumber`）", async () => {
    const { client, calls } = clientWith(OK_BODY);
    await expect(
      client.outpaintImage({
        image_data_uri: "data:image/png;base64,AA",
        resolution: "2K",
      } as unknown as Parameters<typeof client.outpaintImage>[0]),
    ).rejects.toThrow(MediaEditApiError);
    expect(calls).toHaveLength(0);

    await client.outpaintImage({
      image_data_uri: "data:image/png;base64,AA",
      resolution: "2K",
      aspect_ratio: 1.7777777777777777,
    });
    expect(calls[0].url).toBe(`${BASE_URL}${OUTPAINT_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      image_data_uri: "data:image/png;base64,AA",
      resolution: "2K",
      aspect_ratio: 1.7777777777777777,
    });
  });

  it("★ 扩图：P-252 的四个 offsets 必须穿过出口白名单（少一格会被静默滤掉）", async () => {
    const { client, calls } = clientWith(OK_BODY);
    await client.outpaintImage({
      image_data_uri: "data:image/png;base64,AA",
      resolution: "2K",
      aspect_ratio: 1.5,
      offset_left: 64,
      offset_top: 16,
      offset_right: 128,
      offset_bottom: 32,
      source_node_id: "n1",
      filename: "outpaint-n1",
    });
    expect(bodyOf(calls[0])).toEqual({
      image_data_uri: "data:image/png;base64,AA",
      resolution: "2K",
      aspect_ratio: 1.5,
      offset_left: 64,
      offset_top: 16,
      offset_right: 128,
      offset_bottom: 32,
      source_node_id: "n1",
      filename: "outpaint-n1",
    });
  });

  it("★ P-318 扩图提示词：prompt 穿过出口白名单；留空不发键", async () => {
    const { client, calls } = clientWith(OK_BODY);
    await client.outpaintImage({
      image_data_uri: "data:image/png;base64,AA",
      resolution: "2K",
      aspect_ratio: 1.5,
      prompt: "把海面续成黄昏",
      source_node_id: "n1",
      filename: "outpaint-n1",
    });
    expect(bodyOf(calls[0])).toEqual({
      image_data_uri: "data:image/png;base64,AA",
      resolution: "2K",
      aspect_ratio: 1.5,
      prompt: "把海面续成黄昏",
      source_node_id: "n1",
      filename: "outpaint-n1",
    });

    await client.outpaintImage({
      image_data_uri: "data:image/png;base64,AA",
      resolution: "2K",
      aspect_ratio: 1.5,
      prompt: "",
    });
    expect(bodyOf(calls[1])).not.toHaveProperty("prompt");
  });

  it("★ 移物：image_paths **恰一条** ＋ prompt 必填（trim 后非空、≤500）", async () => {
    const { client, calls } = clientWith(OK_BODY);
    // 2026-10-19 定稿：两图（选区示意图＋源图）那一档作废 ⇒ 0 条与 2 条都本地挡。
    const badBodies = [
      { image_paths: [], prompt: "把红方块移到右上角", resolution: "2K" },
      { image_paths: ["a.png", "b.png"], prompt: "把红方块移到右上角", resolution: "2K" },
      { image_paths: ["a.png"], prompt: "", resolution: "2K" },
      { image_paths: ["a.png"], prompt: "   ", resolution: "2K" },
      {
        image_paths: ["a.png"],
        prompt: "长".repeat(MOVE_OBJECT_PROMPT_MAX_LENGTH + 1),
        resolution: "2K",
      },
    ];
    for (const body of badBodies) {
      await expect(
        client.moveObjectImage(body as unknown as Parameters<typeof client.moveObjectImage>[0]),
      ).rejects.toThrow(MediaEditApiError);
    }
    expect(calls).toHaveLength(0);

    await client.moveObjectImage({
      image_paths: ["media/a.png"],
      prompt: "把画面里的红方块移到右上角",
      resolution: "2K",
      source_node_id: "n1",
      filename: "move-n1",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${MOVE_OBJECT_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      image_paths: ["media/a.png"],
      prompt: "把画面里的红方块移到右上角",
      resolution: "2K",
      source_node_id: "n1",
      filename: "move-n1",
    });
  });

  it("★ 移物：prompt 500 字符边界放行（上限是 ≤500）", async () => {
    const { client, calls } = clientWith(OK_BODY);
    const prompt = "长".repeat(MOVE_OBJECT_PROMPT_MAX_LENGTH);
    await client.moveObjectImage({
      image_paths: ["media/a.png"],
      prompt,
      resolution: "2K",
    });
    expect(bodyOf(calls[0]).prompt).toBe(prompt);
  });

  it("★ 文字编辑（E96-Ⅶ-18）：有框发 bbox、无框不发该键；prompt 必填", async () => {
    const { client, calls } = clientWith(OK_BODY);
    // 必填三格：image_data_uri／prompt；bbox 可选但给了就要合法。
    const badBodies = [
      { image_data_uri: "", prompt: "改成中文" },
      { image_data_uri: "data:image/png;base64,AA", prompt: "" },
      { image_data_uri: "data:image/png;base64,AA", prompt: "   " },
      {
        image_data_uri: "data:image/png;base64,AA",
        prompt: "改成中文",
        bbox: { x1: 5, y1: 0, x2: 5, y2: 9 },
      },
    ];
    for (const body of badBodies) {
      await expect(
        client.textEditImage(body as unknown as Parameters<typeof client.textEditImage>[0]),
      ).rejects.toThrow(MediaEditApiError);
    }
    expect(calls).toHaveLength(0);

    await client.textEditImage({
      image_data_uri: "data:image/png;base64,AA",
      bbox: { x1: 10, y1: 20, x2: 300, y2: 400 },
      prompt: "把英文改成中文",
      source_node_id: "n1",
      filename: "text-edit-n1",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${TEXT_EDIT_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      image_data_uri: "data:image/png;base64,AA",
      bbox: { x1: 10, y1: 20, x2: 300, y2: 400 },
      prompt: "把英文改成中文",
      source_node_id: "n1",
      filename: "text-edit-n1",
    });

    // 无框：整图提示词分支——体里**没有** bbox 键。
    await client.textEditImage({
      image_data_uri: "data:image/png;base64,AA",
      prompt: "把包装上的英文改成中文",
    });
    expect(bodyOf(calls[1])).toEqual({
      image_data_uri: "data:image/png;base64,AA",
      prompt: "把包装上的英文改成中文",
    });
    expect(bodyOf(calls[1])).not.toHaveProperty("bbox");
  });

  it("唇形：filename 必填且进体；source_node_id 可选", async () => {
    const { client, calls } = clientWith({ ok: true, path: "output_files/edit/lip.mp4" });
    await client.lipSync({ video_path: "v.mp4", audio_path: "a.mp3", filename: "lip-1" });
    expect(calls[0].url).toBe(`${BASE_URL}${LIP_SYNC_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      video_path: "v.mp4",
      audio_path: "a.mp3",
      filename: "lip-1",
    });
  });

  it("★ 唇形：缺 filename／空 filename ⇒ 本地拒绝且不发请求（服务端 _check_not_empty 同口径 400）", async () => {
    const { client, calls } = clientWith({ ok: true, path: "output_files/edit/lip.mp4" });
    const invalidBodies = [{}, { filename: "" }];
    for (const extra of invalidBodies) {
      await expect(
        client.lipSync({
          video_path: "v.mp4",
          audio_path: "a.mp3",
          ...extra,
        } as unknown as Parameters<typeof client.lipSync>[0]),
      ).rejects.toThrow("lip sync：filename 必填非空");
    }
    expect(calls).toHaveLength(0);
  });

  it("★ P-318 对口型提示词：prompt 穿过出口白名单；留空不发键", async () => {
    const { client, calls } = clientWith({ ok: true, path: "output_files/edit/lip.mp4" });
    await client.lipSync({
      video_path: "v.mp4",
      audio_path: "a.mp3",
      filename: "lip",
      prompt: "说这句话时看向镜头",
    });
    expect(bodyOf(calls[0])).toEqual({
      video_path: "v.mp4",
      audio_path: "a.mp3",
      filename: "lip",
      prompt: "说这句话时看向镜头",
    });

    await client.lipSync({ video_path: "v.mp4", audio_path: "a.mp3", filename: "lip", prompt: "" });
    expect(bodyOf(calls[1])).not.toHaveProperty("prompt");
  });

  it("★ 图层拆分：回体是**四键**（ok＋asset_ids＋node_ids＋group_id，不做单产物那条 readResult）", async () => {
    const { client, calls } = clientWith({
      ok: true,
      asset_ids: ["a1", "a2"],
      node_ids: ["n1", "n2"],
      group_id: "g1",
    });
    const result = await client.layerDecompose({
      image_path: "media/a.png",
      prompt: "",
      source_node_id: "n1",
      filename: "layer-decompose-n1",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${LAYER_DECOMPOSE_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      image_path: "media/a.png",
      prompt: "",
      source_node_id: "n1",
      filename: "layer-decompose-n1",
    });
    expect(result).toEqual({
      ok: true,
      asset_ids: ["a1", "a2"],
      node_ids: ["n1", "n2"],
      group_id: "g1",
    });
  });

  it("★ P-314 图层拆分：长边尺寸（largest_size）逐值进请求体，白名单不吞", async () => {
    const { client, calls } = clientWith({
      ok: true,
      asset_ids: [],
      node_ids: [],
      group_id: "g1",
    });
    await client.layerDecompose({
      image_path: "media/a.png",
      prompt: "",
      largest_size: 1024,
      source_node_id: "n1",
      filename: "layer-decompose-n1",
    });
    expect(bodyOf(calls[0])).toEqual({
      image_path: "media/a.png",
      prompt: "",
      largest_size: 1024,
      source_node_id: "n1",
      filename: "layer-decompose-n1",
    });
  });

  it("图层拆分：回体形状不对（缺 group_id）⇒ 报形状破裂", async () => {
    const { client } = clientWith({ ok: true, asset_ids: [], node_ids: [] });
    await expect(client.layerDecompose({ image_path: "a.png" })).rejects.toThrow(/shape mismatch/);
  });
});

describe("mediaEditApi：视频超分两条口（2026-10-14 包 D，双轨双路由）", () => {
  it("★ 本地轨（卡 9）：POST /api/edit/super-resolution，体恰四格", async () => {
    const { client, calls } = clientWith({ ok: true, path: "output_files/edit/sr-n1.mp4" });
    const result = await client.superResolution({
      video_path: "media/a.mp4",
      resolution: "2K",
      filename: "sr-n1",
      source_node_id: "n1",
      // 白名单外的键：出口必须没了它（多一个键后端 400）
      ...({ provider_task_id: "pt-1" } as Record<string, unknown>),
    });
    expect(calls[0].url).toBe(`${BASE_URL}${SUPER_RESOLUTION_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      video_path: "media/a.mp4",
      resolution: "2K",
      filename: "sr-n1",
      source_node_id: "n1",
    });
    expect(result).toEqual({ ok: true, path: "output_files/edit/sr-n1.mp4" });
  });

  it("★ 本地轨：必填三格缺一 ⇒ 本地就挡，一跳都不发", async () => {
    const { client, calls } = clientWith({ ok: true, path: "x.mp4" });
    await expect(
      client.superResolution({ video_path: "", resolution: "2K", filename: "sr-n1" }),
    ).rejects.toThrow(MediaEditApiError);
    await expect(
      client.superResolution({ video_path: "a.mp4", resolution: "", filename: "sr-n1" }),
    ).rejects.toThrow(MediaEditApiError);
    await expect(
      client.superResolution({ video_path: "a.mp4", resolution: "2K", filename: "" }),
    ).rejects.toThrow(MediaEditApiError);
    expect(calls).toHaveLength(0);
  });

  it("★ 本地轨：in-band 失败（201 ＋ `{ok:false,error}`）是**返回值**、不是异常", async () => {
    const { client } = clientWith({ ok: false, error: "Super resolution failed: 上游回 503" });
    const result = await client.superResolution({
      video_path: "media/a.mp4",
      resolution: "2K",
      filename: "sr-n1",
    });
    expect(result).toEqual({ ok: false, error: "Super resolution failed: 上游回 503" });
  });

  it("★ 云轨（卡 11）：POST /api/edit/video-upscale，体恰五格", async () => {
    const { client, calls } = clientWith({ ok: true, path: "output_files/edit/sr-n1.mp4" });
    const result = await client.videoUpscale({
      video_path: "media/a.mp4",
      provider_task_id: "pt-1",
      resolution: "2K",
      filename: "sr-n1",
      source_node_id: "n1",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${VIDEO_UPSCALE_API_PATH}`);
    expect(bodyOf(calls[0])).toEqual({
      video_path: "media/a.mp4",
      provider_task_id: "pt-1",
      resolution: "2K",
      filename: "sr-n1",
      source_node_id: "n1",
    });
    expect(result).toEqual({ ok: true, path: "output_files/edit/sr-n1.mp4" });
  });

  it("★ 云轨：provider_task_id 必填非空（DTO 那格是 `@IsNotEmpty`）——缺 ⇒ 本地挡", async () => {
    const { client, calls } = clientWith({ ok: true, path: "x.mp4" });
    await expect(
      client.videoUpscale({
        video_path: "media/a.mp4",
        provider_task_id: "",
        filename: "sr-n1",
      }),
    ).rejects.toThrow(MediaEditApiError);
    expect(calls).toHaveLength(0);
  });

  it("★ 云轨：resolution 取值域恰一枚「2K」（DTO 的 `@IsIn([\"2K\"])`）", async () => {
    const { client, calls } = clientWith({ ok: true, path: "x.mp4" });
    await expect(
      client.videoUpscale({
        video_path: "media/a.mp4",
        provider_task_id: "pt-1",
        filename: "sr-n1",
        ...({ resolution: "4K" } as Record<string, unknown>),
      }),
    ).rejects.toThrow(MediaEditApiError);
    expect(calls).toHaveLength(0);
  });

  it("★ 云轨：in-band 失败是**四键**（`{ok:false,error,error_code,user_message}`）——体里多出的 `user_message` 不另读", async () => {
    const { client } = clientWith({
      ok: false,
      error: "Video upscale failed: 云端编辑未配置",
      error_code: "backend_error",
      user_message: "云端编辑未配置",
    });
    const result = await client.videoUpscale({
      video_path: "media/a.mp4",
      provider_task_id: "pt-1",
      filename: "sr-n1",
    });
    // 与 ASR 文件那两条共用读体 ⇒ 回的是**同一族形状**（`error` 那句里已经带着
    // 能照着做的原话；`user_message` 是 `error` 的壳内文，不另开一格）。
    expect(result).toEqual({
      ok: false,
      error: "Video upscale failed: 云端编辑未配置",
      error_code: "backend_error",
    });
  });
});

// ══════════════════════════════════════════════════════════════════════
// P-94：超分只读预览（我方新增口）
// ══════════════════════════════════════════════════════════════════════
//
// 契约由后端预览路由钉住（`{ok, output_width, output_height, params}`）；
// 这一面只钉"打哪条 URL／查询串两格／短超时／两态体怎么读"。

describe("mediaEditApi：超分只读预览（P-94）", () => {
  it("★ GET /api/edit/super-resolution/preview：查询串两格（GET、无体）", async () => {
    const { client, calls } = clientWith(
      {
        ok: true,
        output_width: 1152,
        output_height: 2048,
        params: { width: 576, height: 1024, scale: 2 },
      },
      200,
    );
    const result = await client.superResolutionPreview({
      video_path: "media/片 1.mp4",
      resolution: "1080p",
    });
    expect(calls[0].url).toBe(
      `${BASE_URL}${SUPER_RESOLUTION_PREVIEW_API_PATH}?video_path=media%2F%E7%89%87+1.mp4&resolution=1080p`,
    );
    expect(calls[0].init.method).toBe("GET");
    expect(calls[0].init.body).toBeUndefined();
    expect(result).toEqual({
      ok: true,
      output_width: 1152,
      output_height: 2048,
      params: { width: 576, height: 1024, scale: 2 },
    });
  });

  it("★ 探测失败是 in-band `{ok:false,error}`（200 返回值，不是异常）", async () => {
    const { client } = clientWith(
      { ok: false, error: "输出尺寸算不出（探测失败或源尺寸无效），以实际产物为准。" },
      200,
    );
    expect(
      await client.superResolutionPreview({
        video_path: "media/a.mp4",
        resolution: "1080p",
      }),
    ).toEqual({
      ok: false,
      error: "输出尺寸算不出（探测失败或源尺寸无效），以实际产物为准。",
    });
  });

  it("★ 成功体缺 params 或尺寸不是正有限数 ⇒ 报形状破裂（不拿半个回执当尺寸）", async () => {
    const missing = clientWith(
      { ok: true, output_width: 1152, output_height: 2048 },
      200,
    ).client;
    await expect(
      missing.superResolutionPreview({ video_path: "media/a.mp4" }),
    ).rejects.toThrow(/shape mismatch/);

    const zero = clientWith(
      {
        ok: true,
        output_width: 0,
        output_height: 2048,
        params: { width: 0, height: 1024, scale: 2 },
      },
      200,
    ).client;
    await expect(
      zero.superResolutionPreview({ video_path: "media/a.mp4" }),
    ).rejects.toThrow(/shape mismatch/);
  });

  it("★ video_path 必填非空：本地就挡，一跳都不发", async () => {
    const { client, calls } = clientWith(
      {
        ok: true,
        output_width: 1152,
        output_height: 2048,
        params: { width: 576, height: 1024, scale: 2 },
      },
      200,
    );
    await expect(
      client.superResolutionPreview({ video_path: "  ", resolution: "1080p" }),
    ).rejects.toThrow(MediaEditApiError);
    expect(calls).toHaveLength(0);
  });

  it("★ 短超时：到时 abort 并抛 MediaEditApiError（不静默挂着）", async () => {
    const fetchImpl = ((_input: RequestInfo | URL, init?: RequestInit) =>
      new Promise((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => reject(new Error("aborted")));
      })) as unknown as typeof fetch;
    const client = createMediaEditClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(
      client.superResolutionPreview({ video_path: "media/a.mp4" }, { timeoutMs: 5 }),
    ).rejects.toThrow(/super resolution preview failed/);
  });

  it("★ 边界错误体 `{code,message,retryable}` ⇒ 码与话都读出来", async () => {
    const { client } = clientWith(
      {
        code: "INVALID_REQUEST",
        message: "video_path 必须是工作区内的相对路径",
        retryable: false,
      },
      400,
    );
    await expect(
      client.superResolutionPreview({ video_path: "../x.mp4" }),
    ).rejects.toMatchObject({
      status: 400,
      code: "INVALID_REQUEST",
      message: "video_path 必须是工作区内的相对路径",
    });
  });
});
