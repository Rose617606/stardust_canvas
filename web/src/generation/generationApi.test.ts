/** `/api/generate/*` 六条口的传输面 —— 单元测（2026-10-10 夜班 B1）。
 *
 * 每个用例盯的都是**一条可复现的契约**（出处行号写在 `generationApi.ts` 的模块头）：
 * 打哪条 URL、用什么方法、body 的键（蛇形，照 DTO）、会话头、成功体怎么读、
 * 失败体怎么折成人话、形状不对时**宁可报错也不拿半个回执**。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createGenerationClient,
  GenerateApiError,
  GENERATE_IMAGE_API_PATH,
  GENERATE_IMAGE_SUBMIT_API_PATH,
  GENERATE_VIDEO_API_PATH,
  GENERATE_VIDEO_SUBMIT_API_PATH,
  GENERATE_SPEECH_API_PATH,
  GENERATE_SPEECH_SUBMIT_API_PATH,
} from "./generationApi";
import { SESSION_ID_HEADER } from "../canvas/constants";

const BASE_URL = "http://gw.test";
const SESSION_ID = "sess-test";

type FetchCall = { url: string; init: RequestInit };

/** 假 fetch：记下每次调用，回一份给定的响应。**不装被测物**——被测的就是发请求这一跳。 */
function fakeFetch(
  payload: unknown,
  status = 201,
): { fetchImpl: typeof fetch; calls: FetchCall[] } {
  const calls: FetchCall[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init: init ?? {} });
    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => payload,
    } as Response;
  }) as unknown as typeof fetch;
  return { fetchImpl, calls };
}

function clientWith(payload: unknown, status = 201) {
  const { fetchImpl, calls } = fakeFetch(payload, status);
  const client = createGenerationClient({
    baseUrl: BASE_URL,
    sessionId: SESSION_ID,
    fetchImpl,
  });
  return { client, calls };
}

function bodyOf(call: FetchCall): Record<string, unknown> {
  return JSON.parse(String(call.init.body)) as Record<string, unknown>;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("createGenerationClient：构造与守卫", () => {
  it("baseUrl 缺失当场抛（拼坏 URL 会把排障引向网络而不是配置）", () => {
    expect(() => createGenerationClient({ baseUrl: "" })).toThrow(/baseUrl/);
  });

  it("图片口：modelId / prompt / backend / filename 任一为空 ⇒ 挡在本地，不发请求", async () => {
    const { client, calls } = clientWith({});
    const base = {
      backend: "comfyui",
      model_id: "wf-1",
      prompt: "画一只猫",
      filename: "img2image-n1",
    };
    await expect(client.generateImage({ ...base, model_id: "" })).rejects.toThrow(GenerateApiError);
    await expect(client.generateImage({ ...base, prompt: "" })).rejects.toThrow(GenerateApiError);
    await expect(client.generateImage({ ...base, backend: "" })).rejects.toThrow(GenerateApiError);
    await expect(client.generateImage({ ...base, filename: "" })).rejects.toThrow(GenerateApiError);
    expect(calls).toHaveLength(0);
  });

  it("视频口：prompt 可空（DTO 那一条是可选），但 modelId / backend / filename 仍是必填", async () => {
    const { client, calls } = clientWith({
      ok: true,
      nodeId: "n1",
      executionId: "exec-1",
      plan: {},
    });
    const result = await client.generateVideo({
      backend: "comfyui",
      model_id: "wf-1",
      prompt: "",
      filename: "img2video-n1",
    });
    expect(result.executionId).toBe("exec-1");
    expect(calls).toHaveLength(1);
    expect(bodyOf(calls[0])).not.toHaveProperty("prompt");
    await expect(
      client.generateVideo({ backend: "comfyui", model_id: "", prompt: "", filename: "f" }),
    ).rejects.toThrow(GenerateApiError);
    expect(calls).toHaveLength(1);
  });

  it("语音口：prompt 必填非空（DTO @IsString @IsNotEmpty —— 判的是**空串**，空白串照收）", async () => {
    const { client, calls } = clientWith({ ok: true, path: "a.mp3", duration: 1 });
    await expect(
      client.generateSpeech({ backend: "minimax_tts", prompt: "", filename: "txt2audio-n1" }),
    ).rejects.toThrow(GenerateApiError);
    expect(calls).toHaveLength(0);
    // 全空白串是**后端接受的入参**（`isNotEmpty` 的实现是 `value !== ""`）——
    // 别按 trim 加严：前端比后端严 = 挡掉一发后端本会收的活。
    await client.generateSpeech({ backend: "minimax_tts", prompt: "  ", filename: "f" });
    expect(calls).toHaveLength(1);
  });
});

describe("六条口：打哪条 URL、用什么方法、发什么体", () => {
  it("POST /api/generate/image（同步口）—— body 的键照 DTO 的蛇形名", async () => {
    const { client, calls } = clientWith({
      ok: true,
      nodeId: "card-2",
      executionId: "exec-9",
      plan: { layers: [["card-2"]] },
    });
    const result = await client.generateImage({
      backend: "comfyui",
      model_id: "wf-1",
      prompt: "落日下的旧书店",
      params: { steps: "20" },
      filename: "img2image-n1",
      source_node_id: "n1",
      replace_node_id: "n1",
      // 故意多塞一个白名单外的键（`position` 是历史 defect 的形状）：出口处必须没了它——
      // 同步口 DTO 十二格没有它，带它实跑必 400（模块头第 3 条）。
      ...({ position: { x: 12, y: 34 } } as Record<string, unknown>),
    });

    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(`${BASE_URL}${GENERATE_IMAGE_API_PATH}`);
    expect(calls[0].init.method).toBe("POST");
    expect(bodyOf(calls[0])).toEqual({
      backend: "comfyui",
      model_id: "wf-1",
      prompt: "落日下的旧书店",
      params: { steps: "20" },
      filename: "img2image-n1",
      source_node_id: "n1",
      replace_node_id: "n1",
    });
    expect(bodyOf(calls[0])).not.toHaveProperty("position");
    expect(
      (calls[0].init.headers as Record<string, string>)[SESSION_ID_HEADER],
    ).toBe(SESSION_ID);
    expect(result).toEqual({ ok: true, nodeId: "card-2", executionId: "exec-9", plan: { layers: [["card-2"]] } });
  });

  it("★ 参考图那一格：体带 image_paths ⇒ 原样进 JSON（白名单放行）；未知键仍被剥", async () => {
    // 跨类型传参的终点（2026-10-17 B 第三层）：上游图片卡的 `data.path` 经
    // `cardReferences.resolveReferenceImages` 之后就是这个键。两侧 DTO 都认它
    //（图片十二格；视频十五格）——但白名单不放行时
    // `pickWireBody` 会把它静默剥掉：等于"接线了、没通电"。
    const image = clientWith({ ok: true, nodeId: "n", executionId: "e", plan: {} });
    await image.client.generateImage({
      backend: "comfyui",
      model_id: "wf-1",
      prompt: "画一只猫",
      filename: "img2image-n1",
      image_paths: ["images/a.png"],
      // 未知键照旧被剥（白名单不是"全放行"）。
      ...({ position: { x: 1, y: 2 } } as Record<string, unknown>),
    });
    expect(bodyOf(image.calls[0]).image_paths).toEqual(["images/a.png"]);
    expect(bodyOf(image.calls[0])).not.toHaveProperty("position");

    const video = clientWith({ ok: true, nodeId: "n", executionId: "e", plan: {} });
    await video.client.generateVideo({
      backend: "comfyui",
      model_id: "h3_t2v",
      prompt: "镜头推进",
      filename: "img2video-n1",
      image_paths: ["images/b.png"],
    });
    expect(bodyOf(video.calls[0]).image_paths).toEqual(["images/b.png"]);
  });

  it("★ 参考视频那一格：体带 video_paths ⇒ 原样进 JSON（白名单放行）；未知键仍被剥", async () => {
    // 跨类型传参第二刀（2026-10-17）：上游视频卡的资产路径经
    // `cardReferences.resolveReferenceVideos` 之后就是这个键。视频口十五格认它
    //（我方 `dto_whitelist.py` 的视频口白名单）——但白名单不放行时
    // `pickWireBody` 会把它静默剥掉：等于"接线了、没通电"。
    const video = clientWith({ ok: true, nodeId: "n", executionId: "e", plan: {} });
    await video.client.generateVideo({
      backend: "comfyui",
      model_id: "flashvsr_upscale",
      prompt: "放大",
      filename: "img2video-n1",
      video_paths: ["media/up.mp4"],
      // 未知键照旧被剥（白名单不是"全放行"）。
      ...({ position: { x: 1, y: 2 } } as Record<string, unknown>),
    });
    expect(video.calls[0].url).toBe(`${BASE_URL}${GENERATE_VIDEO_API_PATH}`);
    expect(bodyOf(video.calls[0]).video_paths).toEqual(["media/up.mp4"]);
    expect(bodyOf(video.calls[0])).not.toHaveProperty("position");
  });

  it("★ 参考音频那一格：体带 audio_paths ⇒ 原样进 JSON（白名单放行）；未知键仍被剥", async () => {
    // 跨类型传参第三刀（2026-10-17）：上游音频卡的资产路径经
    // `cardReferences.resolveReferenceAudios` 之后就是这个键。视频口十五格认它
    //（我方 `dto_whitelist.py` 的视频口白名单）——但白名单不放行时
    // `pickWireBody` 会把它静默剥掉：等于"接线了、没通电"。
    const video = clientWith({ ok: true, nodeId: "n", executionId: "e", plan: {} });
    await video.client.generateVideo({
      backend: "comfyui",
      model_id: "h3_lipsync",
      prompt: "对上口型",
      filename: "img2video-n1",
      audio_paths: ["media/up.mp3"],
      // 未知键照旧被剥（白名单不是"全放行"）。
      ...({ position: { x: 1, y: 2 } } as Record<string, unknown>),
    });
    expect(video.calls[0].url).toBe(`${BASE_URL}${GENERATE_VIDEO_API_PATH}`);
    expect(bodyOf(video.calls[0]).audio_paths).toEqual(["media/up.mp3"]);
    expect(bodyOf(video.calls[0])).not.toHaveProperty("position");
  });

  it("★ 参考文本那一格：体带 text_paths ⇒ 原样进 JSON（白名单放行）；未知键仍被剥", async () => {
    // 跨类型传参第四刀（2026-10-27）：上游文本卡的 `data.path` 经
    // `cardReferences.resolveReferenceTexts` 之后就是这个键。图片十二格／视频十五格
    // 都认它——但白名单不放行时
    // `pickWireBody` 会把它静默剥掉：等于"接线了、没通电"。
    const image = clientWith({ ok: true, nodeId: "n", executionId: "e", plan: {} });
    await image.client.generateImage({
      backend: "comfyui",
      model_id: "wf-1",
      prompt: "按参考资料画",
      filename: "img2image-n1",
      text_paths: ["notes/brief.md"],
      ...({ position: { x: 1, y: 2 } } as Record<string, unknown>),
    });
    expect(bodyOf(image.calls[0]).text_paths).toEqual(["notes/brief.md"]);
    expect(bodyOf(image.calls[0])).not.toHaveProperty("position");

    const video = clientWith({ ok: true, nodeId: "n", executionId: "e", plan: {} });
    await video.client.generateVideo({
      backend: "comfyui",
      model_id: "h3_t2v",
      prompt: "按参考资料做成视频",
      filename: "img2video-n1",
      text_paths: ["notes/style.md"],
    });
    expect(video.calls[0].url).toBe(`${BASE_URL}${GENERATE_VIDEO_API_PATH}`);
    expect(bodyOf(video.calls[0]).text_paths).toEqual(["notes/style.md"]);
  });

  it("POST /api/generate/image/submit（提交口）—— 回体四键原样读（task_id 是蛇形，不改名）", async () => {
    const { client, calls } = clientWith({
      ok: true,
      task_id: "3f2a",
      status: "processing",
      media_type: "image",
    });
    const result = await client.submitImage({
      backend: "comfyui",
      model_id: "wf-1",
      prompt: "画一只猫",
      filename: "img2image-n1",
      // 故意多塞一个白名单外的键（历史 defect 的形状）：出口处必须没了它。
      ...({ position: { x: 1, y: 2 } } as Record<string, unknown>),
    });
    expect(calls[0].url).toBe(`${BASE_URL}${GENERATE_IMAGE_SUBMIT_API_PATH}`);
    expect(result).toEqual({
      ok: true,
      task_id: "3f2a",
      status: "processing",
      media_type: "image",
    });
    // 白名单：**不在 DTO 十二格里的键一律剥掉**（`position` 是历史自加键，实跑带它必 400；
    // 这里用同一个体再钉一道——多发一个键不是"被忽略"，是 400）。
    expect(bodyOf(calls[0])).not.toHaveProperty("position");
  });

  it("视频两条同形：/api/generate/video 与 /submit", async () => {
    const sync = clientWith({ ok: true, nodeId: "n", executionId: "e", plan: {} });
    await sync.client.generateVideo({
      backend: "comfyui",
      model_id: "wf-v",
      prompt: "镜头推进",
      filename: "img2video-n1",
    });
    expect(sync.calls[0].url).toBe(`${BASE_URL}${GENERATE_VIDEO_API_PATH}`);
    expect(bodyOf(sync.calls[0])).toMatchObject({ model_id: "wf-v", prompt: "镜头推进" });

    const submit = clientWith({
      ok: true,
      task_id: "t-1",
      status: "processing",
      media_type: "video",
    });
    await submit.client.submitVideo({
      backend: "comfyui",
      model_id: "wf-v",
      prompt: "",
      filename: "img2video-n1",
    });
    expect(submit.calls[0].url).toBe(`${BASE_URL}${GENERATE_VIDEO_SUBMIT_API_PATH}`);
    expect(bodyOf(submit.calls[0])).not.toHaveProperty("prompt");
  });

  it("语音同步口：成功体三键（subtitle_path 缺就不出现）", async () => {
    const { client, calls } = clientWith({ ok: true, path: "media/a.mp3", duration: 3.2 });
    const result = await client.generateSpeech({
      backend: "minimax_tts",
      prompt: "把这段念出来",
      filename: "txt2audio-n1",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${GENERATE_SPEECH_API_PATH}`);
    expect(result).toEqual({ ok: true, path: "media/a.mp3", duration: 3.2 });
    expect(result).not.toHaveProperty("subtitle_path");
  });

  it("语音提交口：/api/generate/speech/submit", async () => {
    const { client, calls } = clientWith({
      ok: true,
      task_id: "speech-abcdef123456",
      status: "processing",
      media_type: "speech",
    });
    const result = await client.submitSpeech({
      backend: "minimax_tts",
      prompt: "把这段念出来",
      filename: "txt2audio-n1",
    });
    expect(calls[0].url).toBe(`${BASE_URL}${GENERATE_SPEECH_SUBMIT_API_PATH}`);
    expect(result.task_id).toBe("speech-abcdef123456");
  });
});

describe("失败面：错误体怎么折成人话（不许静默、不许吞码）", () => {
  it("非 2xx 的 `{code, message}` ⇒ status 与 code 都带出来", async () => {
    const { client } = clientWith(
      { code: "INVALID_REQUEST", message: "prompt should not be empty" },
      400,
    );
    const error = await client
      .generateImage({ backend: "comfyui", model_id: "wf", prompt: "x", filename: "f" })
      .catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(GenerateApiError);
    expect((error as GenerateApiError).status).toBe(400);
    expect((error as GenerateApiError).code).toBe("INVALID_REQUEST");
    expect((error as GenerateApiError).message).toBe("prompt should not be empty");
  });

  it("提交口那种 `{ok:false, error, error_code}`（409 new_round / 400 UNKNOWN_BACKEND）⇒ 用 error_code 当码", async () => {
    const { client } = clientWith(
      {
        ok: false,
        error: "batch (count>1) is not supported by async endpoint",
        error_code: "BATCH_NOT_SUPPORTED_USE_SYNC",
      },
      409,
    );
    const error = await client
      .submitVideo({ backend: "comfyui", model_id: "wf", prompt: "", filename: "f" })
      .catch((caught: unknown) => caught);
    expect((error as GenerateApiError).status).toBe(409);
    expect((error as GenerateApiError).code).toBe("BATCH_NOT_SUPPORTED_USE_SYNC");
  });

  it("★ 语音同步口那条**201 里包着 ok:false**（`route()` 的 else 支）⇒ 按失败抛，码用小写的 error_code", async () => {
    const { client } = clientWith({
      ok: false,
      error: 'Backend "x" not registered',
      error_code: "client_error",
    });
    const error = await client
      .generateSpeech({ backend: "x", prompt: "念", filename: "f" })
      .catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(GenerateApiError);
    expect((error as GenerateApiError).status).toBe(201);
    expect((error as GenerateApiError).code).toBe("client_error");
    expect((error as GenerateApiError).message).toBe('Backend "x" not registered');
  });

  it("网络层炸（fetch 直接抛）⇒ status 0，不静默", async () => {
    const fetchImpl = (async () => {
      throw new Error("connect refused");
    }) as unknown as typeof fetch;
    const client = createGenerationClient({
      baseUrl: BASE_URL,
      sessionId: SESSION_ID,
      fetchImpl,
    });
    const error = await client
      .generateImage({ backend: "comfyui", model_id: "wf", prompt: "x", filename: "f" })
      .catch((caught: unknown) => caught);
    expect((error as GenerateApiError).status).toBe(0);
    expect((error as GenerateApiError).message).toContain("connect refused");
  });

  it("回体形状不对（同步口缺 nodeId）⇒ 报形状破裂，不拿半个回执当成功", async () => {
    const { client } = clientWith({ ok: true, executionId: "e" });
    await expect(
      client.generateImage({ backend: "comfyui", model_id: "wf", prompt: "x", filename: "f" }),
    ).rejects.toThrow(/shape mismatch/);
  });

  it("回体不是 JSON ⇒ 报状态码，不掩盖", async () => {
    const fetchImpl = (async () =>
      ({
        ok: true,
        status: 201,
        json: async () => {
          throw new SyntaxError("Unexpected token <");
        },
      }) as unknown as Response) as unknown as typeof fetch;
    const client = createGenerationClient({
      baseUrl: BASE_URL,
      sessionId: SESSION_ID,
      fetchImpl,
    });
    await expect(
      client.submitSpeech({ backend: "minimax_tts", prompt: "念", filename: "f" }),
    ).rejects.toThrow(/not valid JSON/);
  });
});

// ── 提交口幂等（P-473：超时重试 ⇒ 重复产出）──────────────────────────────
//
// 现场：第一次提交服务端已产出 `_00002_`，客户端等超时没收到结果，拿同一份体
// 又发了一次 ⇒ `_00003_`。修复口径：**同一次生成周期的重试必须沿用同一个
// `Idempotency-Key`，且请求体一个字节都不换**——后端按这个键把第二发重放回原任务。
// 只对"提交即回"的**图片/视频两条口**这么做；语音提交口保持单发（后端不读
// `Idempotency-Key`），同步生成口不重试（那条口后端没有幂等面）。

const SUBMIT_KEY_HEADER = "Idempotency-Key";
const SUBMIT_PAYLOAD = {
  ok: true,
  task_id: "t-1",
  status: "processing",
  media_type: "image",
};
const IMAGE_SUBMIT_BODY = {
  backend: "comfyui",
  model_id: "wf-1",
  prompt: "画一只猫",
  filename: "cat",
};

function headersOf(call: FetchCall): Record<string, string> {
  return (call.init.headers ?? {}) as Record<string, string>;
}

describe("提交口幂等：同一次生成周期的重试携带同一个 request id", () => {
  it("submitImage 每次调用都带 Idempotency-Key，且每次调用各发一枚（不是模板常量）", async () => {
    const { client, calls } = clientWith(SUBMIT_PAYLOAD);
    await client.submitImage(IMAGE_SUBMIT_BODY);
    await client.submitImage(IMAGE_SUBMIT_BODY);
    expect(calls).toHaveLength(2);
    const first = headersOf(calls[0])[SUBMIT_KEY_HEADER];
    const second = headersOf(calls[1])[SUBMIT_KEY_HEADER];
    expect(typeof first).toBe("string");
    expect(first.length).toBeGreaterThan(0);
    expect(typeof second).toBe("string");
    expect(second.length).toBeGreaterThan(0);
    expect(first).not.toBe(second);
  });

  it("显式 requestId ⇒ 原样进请求头（上层可把它的重试绑在同一个 id 上）", async () => {
    const { client, calls } = clientWith(SUBMIT_PAYLOAD);
    await client.submitImage(IMAGE_SUBMIT_BODY, { requestId: "p473-cycle-1" });
    expect(headersOf(calls[0])[SUBMIT_KEY_HEADER]).toBe("p473-cycle-1");
  });

  it("网络层失败 ⇒ 同一 requestId 重试一次，请求体一个字节不换", async () => {
    const calls: FetchCall[] = [];
    let attempt = 0;
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      attempt += 1;
      if (attempt === 1) throw new Error("socket hang up");
      return { ok: true, status: 201, json: async () => SUBMIT_PAYLOAD } as Response;
    }) as unknown as typeof fetch;
    const client = createGenerationClient({
      baseUrl: BASE_URL,
      sessionId: SESSION_ID,
      fetchImpl,
    });

    const result = await client.submitImage(IMAGE_SUBMIT_BODY);
    expect(result.task_id).toBe("t-1");
    expect(calls).toHaveLength(2);
    expect(headersOf(calls[0])[SUBMIT_KEY_HEADER]).toBe(
      headersOf(calls[1])[SUBMIT_KEY_HEADER],
    );
    expect(String(calls[0].init.body)).toBe(String(calls[1].init.body));
  });

  it("5xx 可重试（一次）——第二发成功就用第二发的回执", async () => {
    const calls: FetchCall[] = [];
    let attempt = 0;
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      attempt += 1;
      if (attempt === 1) {
        return {
          ok: false,
          status: 503,
          json: async () => ({ code: "UPSTREAM_BUSY", message: "busy" }),
        } as Response;
      }
      return { ok: true, status: 201, json: async () => SUBMIT_PAYLOAD } as Response;
    }) as unknown as typeof fetch;
    const client = createGenerationClient({
      baseUrl: BASE_URL,
      sessionId: SESSION_ID,
      fetchImpl,
    });

    const result = await client.submitImage(IMAGE_SUBMIT_BODY);
    expect(result.task_id).toBe("t-1");
    expect(calls).toHaveLength(2);
    expect(headersOf(calls[0])[SUBMIT_KEY_HEADER]).toBe(
      headersOf(calls[1])[SUBMIT_KEY_HEADER],
    );
  });

  it("4xx 不重试（参数错重发只会再错一次；409 更是幂等冲突，必须原样上抛）", async () => {
    for (const status of [400, 409]) {
      const calls: FetchCall[] = [];
      const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
        calls.push({ url: String(input), init: init ?? {} });
        return {
          ok: false,
          status,
          json: async () => ({ code: "IDEMPOTENCY_CONFLICT", message: "conflict" }),
        } as Response;
      }) as unknown as typeof fetch;
      const client = createGenerationClient({
        baseUrl: BASE_URL,
        sessionId: SESSION_ID,
        fetchImpl,
      });
      const error = await client
        .submitVideo({ ...IMAGE_SUBMIT_BODY, filename: "clip" })
        .catch((caught: unknown) => caught);
      expect((error as GenerateApiError).status).toBe(status);
      expect(calls).toHaveLength(1);
    }
  });

  it("重试耗尽（两发都 503）⇒ 抛最后一发的错，不无限重试", async () => {
    const calls: FetchCall[] = [];
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return {
        ok: false,
        status: 503,
        json: async () => ({ code: "UPSTREAM_BUSY", message: "busy" }),
      } as Response;
    }) as unknown as typeof fetch;
    const client = createGenerationClient({
      baseUrl: BASE_URL,
      sessionId: SESSION_ID,
      fetchImpl,
    });
    const error = await client
      .submitImage(IMAGE_SUBMIT_BODY)
      .catch((caught: unknown) => caught);
    expect((error as GenerateApiError).status).toBe(503);
    expect(calls).toHaveLength(2);
  });

  it("单发超时（到点 abort）⇒ 按可重试处置；两发都超时 ⇒ status 0 的 timeout 错", async () => {
    const calls: FetchCall[] = [];
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () =>
          reject(new DOMException("Aborted", "AbortError")),
        );
      });
    }) as unknown as typeof fetch;
    const client = createGenerationClient({
      baseUrl: BASE_URL,
      sessionId: SESSION_ID,
      fetchImpl,
      submitTimeoutMs: 10,
    });
    const error = await client
      .submitImage(IMAGE_SUBMIT_BODY)
      .catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(GenerateApiError);
    expect((error as GenerateApiError).status).toBe(0);
    expect((error as GenerateApiError).message).toMatch(/timed out after 10ms/);
    expect(calls).toHaveLength(2);
    expect(headersOf(calls[0])[SUBMIT_KEY_HEADER]).toBe(
      headersOf(calls[1])[SUBMIT_KEY_HEADER],
    );
  });
});

describe("提交口重试面：502 不补发；语音口不纳入幂等（e1 复核两条）", () => {
  it("502 不补发 —— 后端把「已发出但拿不回 id」折 502 retryable:false，补发会重复", async () => {
    const calls: FetchCall[] = [];
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return {
        ok: false,
        status: 502,
        json: async () => ({
          code: "SUBMIT_STATUS_UNKNOWN",
          message: "submit status is unknown",
          retryable: false,
        }),
      } as Response;
    }) as unknown as typeof fetch;
    const client = createGenerationClient({
      baseUrl: BASE_URL,
      sessionId: SESSION_ID,
      fetchImpl,
    });

    const error = await client
      .submitImage(IMAGE_SUBMIT_BODY)
      .catch((caught: unknown) => caught);
    expect((error as GenerateApiError).status).toBe(502);
    expect(calls).toHaveLength(1);
  });

  it("语音提交口不带 Idempotency-Key、503 也不补发（后端语音口不读该头，补发会起第二份 TTS）", async () => {
    const calls: FetchCall[] = [];
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return {
        ok: false,
        status: 503,
        json: async () => ({ code: "UPSTREAM_BUSY", message: "busy" }),
      } as Response;
    }) as unknown as typeof fetch;
    const client = createGenerationClient({
      baseUrl: BASE_URL,
      sessionId: SESSION_ID,
      fetchImpl,
    });

    const error = await client
      .submitSpeech({ backend: "minimax_tts", prompt: "念", filename: "speech" })
      .catch((caught: unknown) => caught);
    expect((error as GenerateApiError).status).toBe(503);
    expect(calls).toHaveLength(1);
    expect(headersOf(calls[0])[SUBMIT_KEY_HEADER]).toBeUndefined();
  });
});
