/** 现成后端搜索接口的传输面契约（P-25 第二笔；记忆那条随 P-309 撤下）。
 *
 * 两个端点逐条对齐后端与既有客户端常量：
 * - `GET /api/asset-center/search?q=&limit=` → 200 `{entities}`（`src/server/routers/asset_center.py` 的 `search`、
 *   `repo.py` 的 `row_to_entity_summary`）；
 * - `GET /api/files/project-asset-mention-search?q=&limit=` → 200 `{items, truncated}`
 *   （`server/routers/project_assets.py` 的 `project_asset_mention_search`、
 *   `mention_search.py` 的 `_search_entry` 的 `item`）。
 *
 * 这一份只测**传输与塑形**：URL 用哪个构造器、回体怎么读、坏条目怎么丢。
 * 「哪一路挂了」与上屏由 `CanvasSearchOverlay.test.tsx` 端到端咬。
 */

import { afterEach, describe, expect, it, vi } from "vitest";

import {
  SearchApiLegError,
  buildAssetEntitySearchUrl,
  buildMentionModelListUrl,
  buildProjectAssetSearchUrl,
  buildSkillListUrl,
  buildVoiceListUrl,
  buildWorkflowListUrl,
  fetchMentionModelList,
  fetchSkillList,
  fetchVoiceList,
  fetchWorkflowList,
  readMentionModelRows,
  readSkillRows,
  readVoiceRows,
  searchAssetEntities,
  searchProjectAssetMentions,
} from "./searchApiLegs";

const BASE_URL = "http://gw";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status });
}

interface FetchCall {
  url: string;
  method: string | undefined;
  signal: AbortSignal | null | undefined;
}

function installFetch(
  responder: (url: string) => Response | Promise<Response>,
): { calls: FetchCall[] } {
  const calls: FetchCall[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({
        url,
        method: init?.method,
        signal: init?.signal as AbortSignal | null | undefined,
      });
      return responder(url);
    }),
  );
  return { calls };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("URL 构造（复用既有客户端常量，不手拼魔法串）", () => {
  it("素材实体：/api/asset-center/search?q=&limit=（q 在前、limit 在后，与既有客户端同序）", () => {
    expect(buildAssetEntitySearchUrl(BASE_URL, "灯塔")).toBe(
      "http://gw/api/asset-center/search?q=%E7%81%AF%E5%A1%94&limit=20",
    );
  });

  it("项目资产：/api/files/project-asset-mention-search?q=&limit=（无 workspace 参数）", () => {
    expect(buildProjectAssetSearchUrl(BASE_URL, "猫")).toBe(
      "http://gw/api/files/project-asset-mention-search?q=%E7%8C%AB&limit=20",
    );
  });
});

describe("searchAssetEntities（GET /api/asset-center/search）", () => {
  it("回体 {entities} ⇒ 原样收下契约齐全的行；查询串与 GET 方法都钉住", async () => {
    const { calls } = installFetch(() =>
      jsonResponse(200, {
        entities: [
          {
            id: "e1",
            name: "灯塔",
            type: "scene",
            description: "海边灯塔",
            updatedAt: 1700000000000,
            useCount: 3,
            coverUrl: "/api/asset-center/entities/e1/cover",
          },
        ],
      }),
    );

    await expect(searchAssetEntities("灯塔", { baseUrl: BASE_URL })).resolves.toEqual([
      {
        id: "e1",
        name: "灯塔",
        type: "scene",
        description: "海边灯塔",
        updatedAt: 1700000000000,
        useCount: 3,
        coverUrl: "/api/asset-center/entities/e1/cover",
      },
    ]);
    expect(calls).toHaveLength(1);
    expect(calls[0]?.url).toBe(
      "http://gw/api/asset-center/search?q=%E7%81%AF%E5%A1%94&limit=20",
    );
    expect(calls[0]?.method).toBe("GET");
  });

  it("★ 字段缺失/类型不对 ⇒ 该条丢弃并记（console.error），同一回的其余条照收", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    installFetch(() =>
      jsonResponse(200, {
        entities: [
          { id: "e1", name: "灯塔", type: "scene", description: "", updatedAt: 1, useCount: 0 },
          { id: "e2", name: "坏类型", type: "not-a-type", description: "", updatedAt: 1, useCount: 0 },
          { id: 3, name: "缺 id", type: "scene", description: "", updatedAt: 1, useCount: 0 },
          "not-an-object",
        ],
      }),
    );

    const entities = await searchAssetEntities("灯塔", { baseUrl: BASE_URL });
    expect(entities.map((entity) => entity.id)).toEqual(["e1"]);
    expect(errorSpy).toHaveBeenCalledTimes(3);
  });

  it("回体不是 {entities: []} ⇒ 整路报错（信封坏了不拿半个回执当成功）", async () => {
    installFetch(() => jsonResponse(200, { entities: "nope" }));
    const error = await searchAssetEntities("灯塔", { baseUrl: BASE_URL }).catch(
      (caught: unknown) => caught,
    );
    expect(error).toBeInstanceOf(SearchApiLegError);
    expect((error as SearchApiLegError).status).toBe(200);
  });

  it("非 2xx ⇒ SearchApiLegError 带 status/code/message（后端 {code,message} 信封）", async () => {
    installFetch(() =>
      jsonResponse(500, { code: "INTERNAL_ERROR", message: "素材库炸了" }),
    );
    const error = await searchAssetEntities("灯塔", { baseUrl: BASE_URL }).catch(
      (caught: unknown) => caught,
    );
    expect(error).toBeInstanceOf(SearchApiLegError);
    expect((error as SearchApiLegError).status).toBe(500);
    expect((error as SearchApiLegError).code).toBe("INTERNAL_ERROR");
    expect((error as SearchApiLegError).message).toBe("素材库炸了");
  });

  it("空 q 不发网（后端 q 必填，回了也是 400）", async () => {
    const { calls } = installFetch(() => jsonResponse(200, { entities: [] }));
    await expect(searchAssetEntities("", { baseUrl: BASE_URL })).rejects.toBeInstanceOf(
      SearchApiLegError,
    );
    expect(calls).toHaveLength(0);
  });

  it("撤单原样穿出（不包成 SearchApiLegError，hook 要靠 AbortError 认它）", async () => {
    const abort = new DOMException("The operation was aborted.", "AbortError");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw abort;
      }),
    );
    const error = await searchAssetEntities("灯塔", { baseUrl: BASE_URL }).catch(
      (caught: unknown) => caught,
    );
    expect(error).toBe(abort);
    expect(error).not.toBeInstanceOf(SearchApiLegError);
  });

  it("取消信号原样交给 fetch", async () => {
    const { calls } = installFetch(() => jsonResponse(200, { entities: [] }));
    const controller = new AbortController();
    await searchAssetEntities("灯塔", { baseUrl: BASE_URL, signal: controller.signal });
    expect(calls[0]?.signal).toBe(controller.signal);
  });
});

describe("searchProjectAssetMentions（GET /api/files/project-asset-mention-search）", () => {
  it("回体 {items, truncated} ⇒ 收下 name/path/kind（score/mtimeMs 有才带）", async () => {
    const { calls } = installFetch(() =>
      jsonResponse(200, {
        items: [
          { name: "face.png", path: ".stardust/project-assets/face.png", kind: "image", score: 82, mtimeMs: 1 },
          { name: "notes.md", path: ".stardust/project-assets/notes.md", kind: "text" },
        ],
        truncated: false,
      }),
    );

    await expect(
      searchProjectAssetMentions("猫", { baseUrl: BASE_URL }),
    ).resolves.toEqual([
      { name: "face.png", path: ".stardust/project-assets/face.png", kind: "image", score: 82, mtimeMs: 1 },
      { name: "notes.md", path: ".stardust/project-assets/notes.md", kind: "text" },
    ]);
    expect(calls[0]?.url).toBe(
      "http://gw/api/files/project-asset-mention-search?q=%E7%8C%AB&limit=20",
    );
  });

  it("★ 坏条目丢弃并记，其余照收；items 不是数组 ⇒ 整路报错", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    installFetch(() =>
      jsonResponse(200, {
        items: [
          { name: "face.png", path: ".stardust/project-assets/face.png", kind: "image" },
          { name: "缺 path", kind: "image" },
        ],
        truncated: true,
      }),
    );
    const items = await searchProjectAssetMentions("猫", { baseUrl: BASE_URL });
    expect(items.map((item) => item.name)).toEqual(["face.png"]);
    expect(errorSpy).toHaveBeenCalledTimes(1);

    installFetch(() => jsonResponse(200, { items: null, truncated: false }));
    await expect(
      searchProjectAssetMentions("猫", { baseUrl: BASE_URL }),
    ).rejects.toBeInstanceOf(SearchApiLegError);
  });
});

// ── P-25 第三笔：四条「全量列表」腿 ─────────────────────────────────────────

const WORKFLOW_ROW = {
  id: "wf-h3",
  name: "h3_video",
  title: "H3 视频工作流",
  source: "user",
  node_count: 12,
  node_types: ["LoadImage", "MiniMaxH3"],
  agent_enabled: true,
};

const SKILL_ROW = {
  name: "paper-collage",
  summary: "paper collage explainer",
  summaryZh: "纸片拼贴讲解",
  description: "把知识点做成纸片动画",
  enabled: true,
  source: "local",
  tools: ["Read"],
  tags: ["design"],
  tagsCn: ["设计"],
  creator: "hub",
  triggerWords: ["拼贴"],
  guidePrompt: "",
  guidePromptEn: "",
  displayNameZh: "纸片拼贴",
  version: "1.0.0",
  updatedAt: 1_700_000_000_000,
};

const VOICE_ROW = {
  voice_id: "hub_voice_warm",
  name: "温暖男声",
  language: "zh",
  gender: "male",
};

const MODEL_ROW = {
  id: "minimax-h3",
  type: "video",
  display_name: "MiniMax H3",
  model_name: "MiniMax-H3",
  mention_name: "h3",
  description: "",
  icon_url: "",
  visibility: "",
  series_id: "minimax",
};

describe("列表腿 URL（复用各自客户端常量，不手拼魔法串）", () => {
  it("四条全量列举口的 URL 逐字对位", () => {
    expect(buildWorkflowListUrl(BASE_URL)).toBe("http://gw/api/comfyui/workflows");
    expect(buildSkillListUrl(BASE_URL)).toBe("http://gw/api/skills");
    expect(buildVoiceListUrl(BASE_URL)).toBe("http://gw/api/speech/voices");
    expect(buildMentionModelListUrl(BASE_URL)).toBe("http://gw/api/mention-models");
  });
});

describe("fetchWorkflowList（GET /api/comfyui/workflows）", () => {
  it("读 {workflows} 信封；GET、无查询参数", async () => {
    const { calls } = installFetch(() => jsonResponse(200, { workflows: [WORKFLOW_ROW] }));
    await expect(fetchWorkflowList({ baseUrl: BASE_URL })).resolves.toEqual([WORKFLOW_ROW]);
    expect(calls).toHaveLength(1);
    expect(calls[0]?.url).toBe("http://gw/api/comfyui/workflows");
    expect(calls[0]?.method).toBe("GET");
  });

  it("★ 缺字段/类型不对 ⇒ 丢弃该条并记；同回其余条照收；重复 id 去重", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    installFetch(() =>
      jsonResponse(200, {
        workflows: [
          WORKFLOW_ROW,
          WORKFLOW_ROW,
          { ...WORKFLOW_ROW, id: "wf-bad", node_types: "NotAnArray" },
          { ...WORKFLOW_ROW, id: "wf-bad2", agent_enabled: "yes" },
          "not-an-object",
        ],
      }),
    );
    const rows = await fetchWorkflowList({ baseUrl: BASE_URL });
    expect(rows.map((row) => row.id)).toEqual(["wf-h3"]);
    expect(errorSpy).toHaveBeenCalledTimes(3);
  });

  it("信封坏了 ⇒ 整路报错；非 2xx ⇒ SearchApiLegError（带 status/code/message）", async () => {
    installFetch(() => jsonResponse(200, { workflows: "nope" }));
    await expect(fetchWorkflowList({ baseUrl: BASE_URL })).rejects.toBeInstanceOf(
      SearchApiLegError,
    );

    installFetch(() => jsonResponse(500, { code: "INTERNAL_ERROR", message: "流程库炸了" }));
    const error = await fetchWorkflowList({ baseUrl: BASE_URL }).catch(
      (caught: unknown) => caught,
    );
    expect(error).toBeInstanceOf(SearchApiLegError);
    expect((error as SearchApiLegError).status).toBe(500);
    expect((error as SearchApiLegError).message).toBe("流程库炸了");
  });

  it("空表 ⇒ 空数组、不报错", async () => {
    installFetch(() => jsonResponse(200, { workflows: [] }));
    await expect(fetchWorkflowList({ baseUrl: BASE_URL })).resolves.toEqual([]);
  });
});

describe("fetchSkillList（GET /api/skills，裸数组）", () => {
  it("裸数组原样收；GET、无查询参数", async () => {
    const { calls } = installFetch(() => jsonResponse(200, [SKILL_ROW]));
    await expect(fetchSkillList({ baseUrl: BASE_URL })).resolves.toEqual([SKILL_ROW]);
    expect(calls[0]?.url).toBe("http://gw/api/skills");
    expect(calls[0]?.method).toBe("GET");
  });

  it("★ 坏条目丢弃并记；重复 name 去重", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const rows = readSkillRows([
      SKILL_ROW,
      SKILL_ROW,
      { ...SKILL_ROW, name: "bad", triggerWords: [1] },
      { ...SKILL_ROW, name: "bad2", enabled: "yes" },
      null,
    ]);
    expect(rows.map((row) => row.name)).toEqual(["paper-collage"]);
    expect(errorSpy).toHaveBeenCalledTimes(3);
  });

  it("回体不是数组 ⇒ 整路报错；空表 ⇒ 空数组", async () => {
    installFetch(() => jsonResponse(200, { skills: [] }));
    await expect(fetchSkillList({ baseUrl: BASE_URL })).rejects.toBeInstanceOf(
      SearchApiLegError,
    );

    installFetch(() => jsonResponse(200, []));
    await expect(fetchSkillList({ baseUrl: BASE_URL })).resolves.toEqual([]);
  });
});

describe("fetchVoiceList（GET /api/speech/voices，裸数组）", () => {
  it("裸数组原样收；GET", async () => {
    const { calls } = installFetch(() => jsonResponse(200, [VOICE_ROW]));
    await expect(fetchVoiceList({ baseUrl: BASE_URL })).resolves.toEqual([VOICE_ROW]);
    expect(calls[0]?.url).toBe("http://gw/api/speech/voices");
  });

  it("★ 缺 voice_id/name ⇒ 丢弃并记；可选格类型不对也丢；重复 voice_id 去重", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const rows = readVoiceRows([
      VOICE_ROW,
      VOICE_ROW,
      { voice_id: "bad", name: "坏", gender: 42 },
      { name: "没有 id" },
      "not-an-object",
    ]);
    expect(rows.map((row) => row.voice_id)).toEqual(["hub_voice_warm"]);
    expect(errorSpy).toHaveBeenCalledTimes(3);
  });

  it("回体不是数组 ⇒ 整路报错；空表 ⇒ 空数组", async () => {
    installFetch(() => jsonResponse(200, "nope"));
    await expect(fetchVoiceList({ baseUrl: BASE_URL })).rejects.toBeInstanceOf(
      SearchApiLegError,
    );

    installFetch(() => jsonResponse(200, []));
    await expect(fetchVoiceList({ baseUrl: BASE_URL })).resolves.toEqual([]);
  });
});

describe("fetchMentionModelList（GET /api/mention-models，裸数组）", () => {
  it("九键条目按本腿子集收（可缺席格保留）；GET", async () => {
    const { calls } = installFetch(() => jsonResponse(200, [MODEL_ROW]));
    await expect(fetchMentionModelList({ baseUrl: BASE_URL })).resolves.toEqual([MODEL_ROW]);
    expect(calls[0]?.url).toBe("http://gw/api/mention-models");
    expect(calls[0]?.method).toBe("GET");
  });

  it("★ 缺 id/type/model_name ⇒ 丢弃并记；mention_name 缺席回落 model_name；重复 id 去重", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const rows = readMentionModelRows([
      MODEL_ROW,
      MODEL_ROW,
      { id: "m2", type: "image", model_name: "Model-2" },
      { id: "bad", type: "image" },
      { id: "bad2", type: "image", model_name: "x", display_name: 42 },
      "not-an-object",
    ]);
    expect(rows.map((row) => row.id)).toEqual(["minimax-h3", "m2"]);
    expect(rows[1]?.mention_name).toBe("Model-2");
    expect(errorSpy).toHaveBeenCalledTimes(3);
  });

  it("回体不是数组 ⇒ 整路报错；空表 ⇒ 空数组", async () => {
    installFetch(() => jsonResponse(200, { models: [] }));
    await expect(fetchMentionModelList({ baseUrl: BASE_URL })).rejects.toBeInstanceOf(
      SearchApiLegError,
    );

    installFetch(() => jsonResponse(200, []));
    await expect(fetchMentionModelList({ baseUrl: BASE_URL })).resolves.toEqual([]);
  });
});
