/** 开生成任务的两条口的前端客户端（任务 9 第 2 段-b）单测。
 *
 * ## 契约从哪来（两条路由都是**我方自造**的，形状照本仓既定约定）
 *
 * - 列工作流 `GET /api/canvas/workflows`（200）
 *   → `{"workflows": [{"workflowId", "displayName", "mediaType"}]}`
 *   （`src/server/routers/generation.py` 的 `list_workflows_route`；行号引用已漂，改符号名；用例 `tests/server/test_workflow_list_route.py`）；
 * - 开卡 `POST /api/canvas/generation-task`（201）→ `{"nodeId"}`
 *   （`src/server/routers/generation.py` 的 `create_generation_task_route`；用例 `tests/server/test_generation_task_routes.py`）；
 * - 非 2xx 一律 `{code, message}`（`src/server/http_errors.py`）；网络层失败 status 0。
 *
 * 只把 `fetch` 换成假实现（网络边界），URL 拼接 / 请求体 / 回执形状闸 / 错误解析照走真代码。
 *
 * ## ★ 本模块立的两条判据（都在"发出去之前"拦，省一次注定失败的往返）
 *
 * 1. **节点类型取自工作流声明的 `media_type`**——`media_type` 可空、且**不是闭集**
 *    （`engines/workflow_library.py` 的 `WorkflowSummary` 写了"没声明就是 None，不编一个"）。
 *    没声明 / 声明成本包四种之外 ⇒ **当场拒**，不拿一个猜的类型去换一次生成；
 * 2. **位置必须是两个有限数**——后端 `canvas/position_canonical.py` 的 `is_finite_canvas_position`
 *    为假时整条写路径会**静默丢掉那个位置**（卡落原点、一句日志都没有），
 *    所以这一格在这里就挡住。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import paramSchemaFixtureJson from "../../../tests/fixtures/param_schema_views.json";
import {
  GENERATION_TASK_API_PATH,
  WORKFLOW_LIST_API_PATH,
} from "./constants";
import {
  GenerationTaskApiError,
  createGenerationTaskClient,
  generationTaskNodeTypeForMediaType,
  type WorkflowOption,
} from "./generationTaskApi";

const BASE_URL = "http://127.0.0.1:8001";

/** 后端夹具（不手抄；两份真实块：本地 H3 ＋ 云端薄适配器）。 */
const paramSchemaFixture = paramSchemaFixtureJson as unknown as {
  localH3T2V: Record<string, unknown>;
  cloudMiniMaxH3Max: Record<string, unknown>;
};

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function workflow(overrides: Partial<WorkflowOption> = {}): WorkflowOption {
  return { workflowId: "h3_t2v", displayName: "图生视频", mediaType: "video", ...overrides };
}

describe("generationTaskNodeTypeForMediaType", () => {
  it.each(["image", "video", "audio", "text"])("声明的是 %s：原样认", (mediaType) => {
    expect(generationTaskNodeTypeForMediaType(mediaType)).toBe(mediaType);
  });

  it.each([null, "", "mesh", "3d", "VIDEO"])(
    "「%s」不是本包能开的类型：回 null（不编一个）",
    (mediaType) => {
      // 「没声明」与「声明成本包不认的」在这一格同一个下场：菜单上那一条不可点，
      // 因为把它开成四种里的某一种都是**替服务端猜**（`media_type` 不是闭集）。
      expect(generationTaskNodeTypeForMediaType(mediaType)).toBeNull();
    },
  );
});

describe("createGenerationTaskClient · 列工作流", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("GET 那条路由，把 workflows 解成清单", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return jsonResponse(200, {
        workflows: [
          { workflowId: "a", displayName: "甲", mediaType: "image" },
          { workflowId: "b", displayName: "b", mediaType: null },
        ],
      });
    });
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    const result = await client.listWorkflows();

    expect(result).toEqual([
      { workflowId: "a", displayName: "甲", mediaType: "image" },
      { workflowId: "b", displayName: "b", mediaType: null },
    ]);
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(`${BASE_URL}${WORKFLOW_LIST_API_PATH}`);
    expect(calls[0].init.method).toBe("GET");
  });

  it("盘上一条都没有：回空清单（合法状态，不是错误）", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(200, { workflows: [] }));
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    expect(await client.listWorkflows()).toEqual([]);
  });

  it("行里多带了将来的字段：照收（只读要用的三格）", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(200, {
        workflows: [{ workflowId: "a", displayName: "甲", mediaType: "image", extra: 1 }],
      }),
    );
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    expect(await client.listWorkflows()).toEqual([
      { workflowId: "a", displayName: "甲", mediaType: "image" },
    ]);
  });

  it("★ P-474：track/enabled 两格照收；缺键不补（旧后端行为不变）", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(200, {
        workflows: [
          {
            workflowId: "MiniMax-H3",
            displayName: "云 H3",
            mediaType: "video",
            track: "cloud",
            enabled: false,
          },
          { workflowId: "h3_t2v", displayName: "本地", mediaType: "video" },
        ],
      }),
    );
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    expect(await client.listWorkflows()).toEqual([
      {
        workflowId: "MiniMax-H3",
        displayName: "云 H3",
        mediaType: "video",
        track: "cloud",
        enabled: false,
      },
      { workflowId: "h3_t2v", displayName: "本地", mediaType: "video" },
    ]);
  });

  it("★ P-474：track/enabled 给了就必须是正确类型（非法类型按形状破裂拒绝）", async () => {
    const invalidRows = [
      { workflowId: "a", displayName: "甲", mediaType: "image", track: 1 },
      { workflowId: "a", displayName: "甲", mediaType: "image", enabled: "false" },
    ];
    for (const invalidRow of invalidRows) {
      const fetchMock = vi.fn(async () =>
        jsonResponse(200, { workflows: [invalidRow] }),
      );
      const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
      const pending = client.listWorkflows();
      await expect(pending).rejects.toThrow(GenerationTaskApiError);
      await pending.catch((error: unknown) => {
        expect((error as GenerationTaskApiError).status).toBe(200);
        expect((error as GenerationTaskApiError).message).toContain("shape");
      });
    }
  });

  it("行少了 displayName：形状不对，诚实报错（不拿半个清单去渲染一行空白）", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(200, { workflows: [{ workflowId: "a" }] }),
    );
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    const pending = client.listWorkflows();
    await expect(pending).rejects.toThrow(GenerationTaskApiError);
    await pending.catch((error: unknown) => {
      expect((error as GenerationTaskApiError).status).toBe(200);
      expect((error as GenerationTaskApiError).message).toContain("shape");
    });
  });

  it("mediaType 不是字符串也不是 null：形状不对（这一格决定能不能开）", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(200, { workflows: [{ workflowId: "a", displayName: "甲", mediaType: 7 }] }),
    );
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    await expect(client.listWorkflows()).rejects.toThrow(GenerationTaskApiError);
  });

  it("目录配错（500）：带状态码与后端码，别当成空清单", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(500, { code: "INTERNAL_ERROR", message: "工作流目录不存在：/nope" }),
    );
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    const pending = client.listWorkflows();
    await expect(pending).rejects.toThrow(GenerationTaskApiError);
    await pending.catch((error: unknown) => {
      const typed = error as GenerationTaskApiError;
      expect(typed.status).toBe(500);
      expect(typed.code).toBe("INTERNAL_ERROR");
      expect(typed.message).toContain("/nope");
    });
  });

  it("网络失败（fetch 直接抛）：status 0，不静默", async () => {
    const fetchMock = vi.fn(async () => {
      throw new Error("connection refused");
    });
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    const pending = client.listWorkflows();
    await expect(pending).rejects.toThrow(GenerationTaskApiError);
    await pending.catch((error: unknown) => {
      expect((error as GenerationTaskApiError).status).toBe(0);
      expect((error as GenerationTaskApiError).message).toContain("connection refused");
    });
  });

  it("baseUrl 缺失：构造期拒绝（坏 URL 的排障别引向网络）", () => {
    expect(() => createGenerationTaskClient({ baseUrl: "" })).toThrow("baseUrl is required");
  });
});

describe("createGenerationTaskClient · 建卡", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("POST 那条路由：body 三格 = nodeType / modelId / position", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return jsonResponse(201, { nodeId: "node-1" });
    });
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    const result = await client.createGenerationTask(workflow(), { x: 200, y: 151 });

    expect(result).toEqual({ nodeId: "node-1" });
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(`${BASE_URL}${GENERATION_TASK_API_PATH}`);
    expect(calls[0].init.method).toBe("POST");
    const headers = calls[0].init.headers as Record<string, string>;
    expect(headers["Content-Type"]).toBe("application/json");
    // ★ `modelId` 就是工作流 id（后端那一侧它就是工作流库里的 id：
    // `src/engines/comfyui_engine.py` 的 `_load_injected_workflow` 的 `library.load(model_id)`；~~:275-278~~ 已漂）。
    expect(JSON.parse(String(calls[0].init.body))).toEqual({
      nodeType: "video",
      modelId: "h3_t2v",
      position: { x: 200, y: 151 },
    });
  });

  it("类型跟着工作流走：声明 image 就发 image", async () => {
    const bodies: unknown[] = [];
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      bodies.push(JSON.parse(String(init?.body)));
      return jsonResponse(201, { nodeId: "node-2" });
    });
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    await client.createGenerationTask(workflow({ mediaType: "image" }), { x: 1, y: 2 });
    expect((bodies[0] as { nodeType: string }).nodeType).toBe("image");
  });

  it("★ 没声明类型的工作流：一次网络都不发，当场拒（不替服务端猜一个类型）", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(201, { nodeId: "node-3" }));
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    const pending = client.createGenerationTask(workflow({ mediaType: null }), { x: 1, y: 2 });

    await expect(pending).rejects.toThrow(GenerationTaskApiError);
    await pending.catch((error: unknown) => {
      const typed = error as GenerationTaskApiError;
      expect(typed.status).toBe(0);
      // 报错要点名是哪条工作流——菜单上那几条长得都差不多。
      expect(typed.message).toContain("h3_t2v");
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("声明成本包四种之外（mesh）：同样当场拒", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(201, { nodeId: "node-4" }));
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    await expect(
      client.createGenerationTask(workflow({ mediaType: "mesh", workflowId: "mesh_wf" }), {
        x: 1,
        y: 2,
      }),
    ).rejects.toThrow(GenerationTaskApiError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("位置不是两个有限数：也当场拒（写侧会把坏位置静默丢掉）", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(201, { nodeId: "node-5" }));
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    await expect(
      client.createGenerationTask(workflow(), { x: Number.NaN, y: 2 }),
    ).rejects.toThrow(GenerationTaskApiError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("201 但 body 没有 nodeId：形状不对，诚实报错（不拿半个回执去当「建好了」）", async () => {
    const fetchMock = vi.fn(async () => jsonResponse(201, {}));
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    const pending = client.createGenerationTask(workflow(), { x: 1, y: 2 });
    await expect(pending).rejects.toThrow(GenerationTaskApiError);
    await pending.catch((error: unknown) => {
      const typed = error as GenerationTaskApiError;
      expect(typed.status).toBe(201);
      expect(typed.message).toContain("shape");
    });
  });

  it("400：带状态码与后端业务码", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(400, { code: "INVALID_REQUEST", message: "modelId must not be empty" }),
    );
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    const pending = client.createGenerationTask(workflow(), { x: 1, y: 2 });
    await expect(pending).rejects.toThrow(GenerationTaskApiError);
    await pending.catch((error: unknown) => {
      const typed = error as GenerationTaskApiError;
      expect(typed.status).toBe(400);
      expect(typed.code).toBe("INVALID_REQUEST");
      expect(typed.message).toContain("modelId must not be empty");
    });
  });

  it("500（写完却找不到那张卡）：带码，不静默当成成功", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(500, { code: "INTERNAL_ERROR", message: "generation task node not found" }),
    );
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    await expect(client.createGenerationTask(workflow(), { x: 1, y: 2 })).rejects.toThrow(
      GenerationTaskApiError,
    );
  });

  it("网络失败：status 0，不静默", async () => {
    const fetchMock = vi.fn(async () => {
      throw new Error("connection refused");
    });
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
    const pending = client.createGenerationTask(workflow(), { x: 1, y: 2 });
    await expect(pending).rejects.toThrow(GenerationTaskApiError);
    await pending.catch((error: unknown) => {
      expect((error as GenerationTaskApiError).status).toBe(0);
    });
  });
});

// ── P-461-B C5：清单行的可选 `paramSchema`（2026-11-07）─────────────────────
//
// - 带 schema 的行 ⇒ 解析成 `paramSchema`（对象形状见 `paramSchema.ts`）；
// - 非法/缺/null/版本≠1 ⇒ **省略这个键**，不抛、不拖垮整条清单（旧后端/云行自然回落）；
// - 视图直接读后端夹具 `tests/fixtures/param_schema_views.json`，不手抄字段。
describe("createGenerationTaskClient · 参数 schema（P-461-B）", () => {
  it("★ 本地 H3 行带 paramSchema ⇒ 解析并挂在行上；其余三格逐字不变", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(200, {
        workflows: [
          {
            workflowId: "h3_t2v",
            displayName: "H3 文生视频",
            mediaType: "video",
            paramSchema: paramSchemaFixture.localH3T2V,
          },
          { workflowId: "flux3_klein_t2i", displayName: "FLUX3", mediaType: "image" },
        ],
      }),
    );
    const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });

    const rows = await client.listWorkflows();

    expect(rows[0]).toMatchObject({
      workflowId: "h3_t2v",
      displayName: "H3 文生视频",
      mediaType: "video",
    });
    expect(rows[0].paramSchema?.source).toBe("manifest:h3_t2v");
    expect(Object.keys(rows[0].paramSchema?.params ?? {})).toEqual([
      "aspect_ratio",
      "megapixels",
      "seed",
    ]);
    // 无 schema 的行**不带这个键**（不造空信封）。
    expect(rows[1]).not.toHaveProperty("paramSchema");
  });

  it("★ 版本≠1 / null / 非法 JSON 形状 ⇒ 省略键，不抛（清单其他行照常）", async () => {
    const versionTwo = {
      ...(paramSchemaFixture.localH3T2V as Record<string, unknown>),
      version: 2,
    };
    const withBinding = JSON.parse(
      JSON.stringify(paramSchemaFixture.localH3T2V),
    ) as Record<string, unknown>;
    (withBinding.params as Record<string, Record<string, unknown>>).megapixels.node = "115";
    const rowsPayload = [
      { workflowId: "a", displayName: "版2", mediaType: "video", paramSchema: versionTwo },
      { workflowId: "b", displayName: "绑定", mediaType: "video", paramSchema: withBinding },
      { workflowId: "c", displayName: "空", mediaType: "video", paramSchema: null },
      { workflowId: "d", displayName: "字符串", mediaType: "video", paramSchema: "x" },
    ];

    for (const row of rowsPayload) {
      const fetchMock = vi.fn(async () => jsonResponse(200, { workflows: [row] }));
      const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
      const rows = await client.listWorkflows();
      expect(rows, row.workflowId).toHaveLength(1);
      expect(rows[0]).not.toHaveProperty("paramSchema");
    }
  });

  it("字符串形式的 version / 缺 source ⇒ 也降级省略（不按半份视图猜）", async () => {
    const stringVersion = {
      ...(paramSchemaFixture.localH3T2V as Record<string, unknown>),
      version: "1",
    };
    const noSource = JSON.parse(JSON.stringify(paramSchemaFixture.localH3T2V)) as Record<
      string,
      unknown
    >;
    delete noSource.source;
    for (const paramSchema of [stringVersion, noSource]) {
      const fetchMock = vi.fn(async () =>
        jsonResponse(200, {
          workflows: [{ workflowId: "a", displayName: "甲", mediaType: "video", paramSchema }],
        }),
      );
      const client = createGenerationTaskClient({ baseUrl: BASE_URL, fetchImpl: fetchMock });
      const rows = await client.listWorkflows();
      expect(rows[0]).not.toHaveProperty("paramSchema");
    }
  });
});

// ── P-461-B 慢清单复验：同一 baseUrl 的清单请求单飞（2026-11-07）─────────────
//
// 2c 慢栈实测：chat 的 useChatModels 与详情参数区各自请求同一 URL；浏览器对同源
// 并发 GET 会串行（3 个并发 fetch 实测 6/12/18s 才回），详情那发排在第三 ⇒ 12s
// 窗口内参数区等不到。修法：在缺省 fetch 路径按 baseUrl 复用**在飞** Promise。
describe("P-461-B：清单请求单飞（慢清单排队）", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("★ 同一 baseUrl 的并发调用只发 1 个网络请求，两个调用拿到同一结果", async () => {
    const baseUrl = "http://127.0.0.1:9101/single-flight";
    let resolveFetch: (response: Response) => void = () => {};
    const fetchMock = vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          resolveFetch = resolve;
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const first = createGenerationTaskClient({ baseUrl }).listWorkflows();
    const second = createGenerationTaskClient({ baseUrl }).listWorkflows();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    resolveFetch(
      jsonResponse(200, {
        workflows: [{ workflowId: "h3_t2v", displayName: "H3", mediaType: "video" }],
      }),
    );
    const [firstRows, secondRows] = await Promise.all([first, second]);
    expect(firstRows).toEqual(secondRows);
    expect(firstRows[0]?.workflowId).toBe("h3_t2v");
  });

  it("settle 之后允许重发（单飞不是永久缓存，重试仍真发）", async () => {
    const baseUrl = "http://127.0.0.1:9101/retry-after-settle";
    const fetchMock = vi.fn(async () => jsonResponse(200, { workflows: [] }));
    vi.stubGlobal("fetch", fetchMock);

    const client = createGenerationTaskClient({ baseUrl });
    await client.listWorkflows();
    await client.listWorkflows();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("注入 fetchImpl 时不共享（测试/替身各自直发，互不串味）", async () => {
    const baseUrl = "http://127.0.0.1:9101/injected-fetch";
    const fetchA = vi.fn(async () => jsonResponse(200, { workflows: [] }));
    const fetchB = vi.fn(async () => jsonResponse(200, { workflows: [] }));

    await Promise.all([
      createGenerationTaskClient({ baseUrl, fetchImpl: fetchA }).listWorkflows(),
      createGenerationTaskClient({ baseUrl, fetchImpl: fetchB }).listWorkflows(),
    ]);
    expect(fetchA).toHaveBeenCalledTimes(1);
    expect(fetchB).toHaveBeenCalledTimes(1);
  });

  it("★ 失败也单飞：并发两发共享同一 rejection；settle 后重试会真发第二发（失败不缓存）", async () => {
    const baseUrl = "http://127.0.0.1:9101/single-flight-rejection";
    const fetchMock = vi.fn(async () => {
      throw new Error("network down");
    });
    vi.stubGlobal("fetch", fetchMock);

    const first = createGenerationTaskClient({ baseUrl }).listWorkflows();
    const second = createGenerationTaskClient({ baseUrl }).listWorkflows();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const firstError = await first.catch((error: unknown) => error);
    const secondError = await second.catch((error: unknown) => error);
    expect(firstError).toBeInstanceOf(GenerationTaskApiError);
    expect(secondError).toBeInstanceOf(GenerationTaskApiError);
    // 同一个在飞 Promise ⇒ 同一个 rejection 实例（不是两发各自包一层）。
    expect(firstError).toBe(secondError);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // settle 后失败条目必须已删：再调一次要真的再发（=2），不能把失败缓存住。
    await expect(
      createGenerationTaskClient({ baseUrl }).listWorkflows(),
    ).rejects.toBeInstanceOf(GenerationTaskApiError);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
