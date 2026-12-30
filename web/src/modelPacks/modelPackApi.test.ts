/** 模型包客户端（0.2.0 第一纵切）—— 请求形状、错误信封、状态解析。
 *
 * 契约真源（后端源码是唯一事实）：
 * - `src/server/routers/comfyui_models.py` 的 `MODEL_STATUS_PATH` / `MODEL_INSTALL_PATH` /
 *   `MODEL_CANCEL_PATH`；
 * - `src/comfyui_backend/model_pack.py` 头注「状态形状」。
 *
 * 本件钉五件事：
 * ① `getStatus` 是 GET 快照、带 `no-store`；
 * ② `install` 的两种入参（`{}` / `{"packs":[...]}`）、方法、路径、动作头；
 * ③ `cancel` 的 POST 路径、动作头与空对象体，受理/哨兵回体都能解析；
 * ④ 状态值只认白名单；未知状态、坏 JSON、坏形状一律抛 `ModelPackApiError`，不静默；
 * ⑤ 非 2xx 只读后端 `{code,message,retryable,phase,at}` 信封，不按 HTTP 码猜。
 */

import { describe, expect, it, vi } from "vitest";

import {
  ModelPackApiError,
  createModelPackClient,
  modelPackInstallBody,
  parseModelPackStatus,
} from "./modelPackApi";
import {
  MODEL_PACK_STATES,
  type ModelPackState,
} from "./modelPackConstants";

const BASE_URL = "http://gateway.test";
const GIB = 1024 ** 3;

/** 后端 `_file_snapshot` 的真实键形（camelCase；status 口原样回）。 */
const RAW_FILE = {
  file: "qwen_image_vae.safetensors",
  targetSubdir: "vae",
  relativePath: "vae/qwen_image_vae.safetensors",
  sizeBytes: GIB,
  installed: false,
  bytesOnDisk: 0,
  partialBytes: 0,
  license: "Apache-2.0",
  sha256: null,
  error: null,
};

/** 后端 `_pack_snapshot` 的真实键形。 */
const RAW_PACK = {
  id: "image",
  kind: "image",
  label: "图像基础包",
  fileCount: 1,
  totalBytes: GIB,
  installedBytes: 0,
  missingBytes: GIB,
  installed: false,
  files: [RAW_FILE],
};

function rawStatus(
  state: string = "missing",
  overrides: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    schemaVersion: 1,
    state,
    packs: [RAW_PACK],
    totalBytes: GIB,
    installedBytes: 0,
    missingBytes: GIB,
    operation: null,
    error: null,
    updatedAt: 0,
    ...overrides,
  };
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function firstCall(fetchImpl: ReturnType<typeof vi.fn>): [string, RequestInit] {
  return fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
}

describe("parseModelPackStatus", () => {
  it.each(MODEL_PACK_STATES)("解析已知状态：%s", (state: ModelPackState) => {
    const parsed = parseModelPackStatus(rawStatus(state));
    expect(parsed.state).toBe(state);
    expect(parsed.packs).toHaveLength(1);
    expect(parsed.packs[0]?.id).toBe("image");
    expect(parsed.packs[0]?.files[0]?.targetSubdir).toBe("vae");
    // 时间戳：后端秒级 epoch 归一成 ISO（不是把数字原样塞给面板）。
    expect(parsed.updatedAt).toMatch(/^\d{4}-\d{2}-\d{2}T/);
  });

  it.each([
    "not_installed",
    "not-installed",
    "INSTALLED",
    "",
  ])("未知状态 %j 响亮失败（不把未知状态塞给面板）", (state: string) => {
    expect(() => parseModelPackStatus(rawStatus(state))).toThrow(ModelPackApiError);
    expect(() => parseModelPackStatus(rawStatus(state))).toThrow(/state/);
  });

  it("缺 packs / packs 不是数组：响亮失败", () => {
    expect(() => parseModelPackStatus({ state: "missing" })).toThrow(ModelPackApiError);
    expect(() =>
      parseModelPackStatus({ state: "missing", packs: "image" }),
    ).toThrow(ModelPackApiError);
  });

  it("包内字段形状不对：响亮失败（不把半份快照交给面板）", () => {
    const broken = rawStatus("missing", {
      packs: [{ ...RAW_PACK, files: [{ ...RAW_FILE, sizeBytes: "big" }] }],
    });
    expect(() => parseModelPackStatus(broken)).toThrow(ModelPackApiError);
  });
});

describe("createModelPackClient.getStatus", () => {
  it("GET /api/runtime/models/status，显式 no-store", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, rawStatus()));
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    const status = await client.getStatus();
    const [url, init] = firstCall(fetchImpl);
    expect(url).toBe(`${BASE_URL}/api/runtime/models/status`);
    expect(init.method).toBe("GET");
    expect(init.cache).toBe("no-store");
    expect(status.state).toBe("missing");
  });

  it("坏 JSON：抛 ModelPackApiError，不静默回空快照", async () => {
    const fetchImpl = vi.fn(
      async () =>
        new Response("{not-json", {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(client.getStatus()).rejects.toBeInstanceOf(ModelPackApiError);
  });

  it("后端回未知 state：getStatus 抛错（不静默降级成 missing）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, rawStatus("not_installed")));
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(client.getStatus()).rejects.toThrow(/known model pack state/);
  });

  it("2xx 但回体不是对象：抛 ModelPackApiError", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, ["missing"]));
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(client.getStatus()).rejects.toThrow(/JSON object/);
  });
});

describe("createModelPackClient.install", () => {
  it("不传包名：POST＋动作头＋空对象体 {}", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(202, { operationId: "op-1", state: "downloading", accepted: true }),
    );
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    const result = await client.install();
    const [url, init] = firstCall(fetchImpl);
    expect(url).toBe(`${BASE_URL}/api/runtime/models/install`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({});
    const headers = new Headers(init.headers);
    expect(headers.get("Content-Type")).toContain("application/json");
    expect(headers.get("X-Stardust-Runtime-Action")).toBe("1");
    expect(result.operationId).toBe("op-1");
    expect(result.accepted).toBe(true);
  });

  it("选包：body 为 {\"packs\":[\"image\"]}，方法/路径不变", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(202, { operationId: "op-2", state: "downloading", accepted: true }),
    );
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await client.install(["image"]);
    const [url, init] = firstCall(fetchImpl);
    expect(url).toBe(`${BASE_URL}/api/runtime/models/install`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ packs: ["image"] });
  });

  it("空数组按「全部」处理（后端会拒 {\"packs\":[]}）", () => {
    expect(modelPackInstallBody([])).toBe("{}");
    expect(modelPackInstallBody(undefined)).toBe("{}");
    expect(JSON.parse(modelPackInstallBody([" image ", ""]))).toEqual({ packs: ["image"] });
  });

  it.each([
    [400, "invalid-packs", false],
    [409, "operation-in-progress", false],
    [500, "MODEL_PACK_INTERNAL_ERROR", true],
  ])("HTTP %i：读信封 code/retryable，不按状态码猜", async (status, code, retryable) => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(status, {
        code,
        message: "后端原话",
        retryable,
        phase: "downloading",
        at: 1_760_000_000,
      }),
    );
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(client.install(["image"])).rejects.toMatchObject({
      status,
      code,
      retryable,
      phase: "downloading",
    });
  });

  it("非对象错误体：退到通用文案，不把 HTTP 码当唯一信息", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(500, "boom"));
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(client.install()).rejects.toMatchObject({
      status: 500,
      code: undefined,
      retryable: false,
      message: "模型包请求失败（HTTP 500）",
    });
  });

  it("2xx 但动作回体字段类型错：抛 ModelPackApiError（坏响应不静默）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(202, { operationId: 42 }));
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(client.install()).rejects.toBeInstanceOf(ModelPackApiError);
  });

  it("204 空体也合法（幂等回体可能不带 body）", async () => {
    const fetchImpl = vi.fn(async () => new Response(null, { status: 204 }));
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(client.install()).resolves.toEqual({
      operationId: null,
      state: null,
      accepted: null,
      operation: null,
    });
  });
});

describe("createModelPackClient.cancel", () => {
  it("POST /api/runtime/models/cancel＋动作头＋空对象体，解析受理回体", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(202, {
        operationId: "op-1",
        state: "downloading",
        accepted: true,
        operation: null,
      }),
    );
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    const result = await client.cancel();

    const [url, init] = firstCall(fetchImpl);
    expect(url).toBe(`${BASE_URL}/api/runtime/models/cancel`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({});
    const headers = new Headers(init.headers);
    expect(headers.get("Content-Type")).toContain("application/json");
    expect(headers.get("X-Stardust-Runtime-Action")).toBe("1");
    expect(result).toMatchObject({
      operationId: "op-1",
      state: "downloading",
      accepted: true,
    });
  });

  it("无活跃 operation 的 200 哨兵：operationId=null、accepted=false 原样解析", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        operationId: null,
        state: "cancelled",
        accepted: false,
        operation: null,
      }),
    );
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(client.cancel()).resolves.toEqual({
      operationId: null,
      state: "cancelled",
      accepted: false,
      operation: null,
    });
  });

  it("取消失败：读后端信封 code/retryable/phase，不按 HTTP 码猜", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(503, {
        code: "shutting-down",
        message: "模型包管家正在关停；稍后重启程序再试。",
        retryable: true,
        phase: null,
        at: 1_760_000_000,
      }),
    );
    const client = createModelPackClient({ baseUrl: BASE_URL, fetchImpl });
    await expect(client.cancel()).rejects.toMatchObject({
      status: 503,
      code: "shutting-down",
      retryable: true,
      phase: null,
      message: "模型包管家正在关停；稍后重启程序再试。",
    });
  });
});
