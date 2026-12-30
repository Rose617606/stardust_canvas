/** 技能客户端（B9）—— 六条口的路径/方法/体逐条钉死（permissions／upload-check 两条
 * 登记不做 UI、无客户端方法，理由见 `skillsConstants` 头注）。
 *
 * 期望值出处＝`skills.py` 与 `skills_service.py` 的逐条实读：
 * - `GET /api/skills` → 200 **裸数组**（`SkillRow[]`）
 * - `GET /api/skills/runtime` → 200 裸数组（降级＝同形）
 * - `POST /api/skills/{name}/toggle` 体 `{enabled}` → 200 `{ok, skill, userOverrides}`
 * - `GET /api/skills/{name}/files` → 200 `{skillName, skillPath, tree}`
 * - `GET /api/skills/{name}/file-content?path=` → 200 `{content, mimeType, [tooLarge]}`
 * - `POST /api/skills/reload` 体可空 → 200 `{ok:true}`
 */

import { describe, expect, it, vi } from "vitest";
import { SkillsApiError, createSkillsClient } from "./skillsApi";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function row(overrides: Record<string, unknown> = {}) {
  return {
    name: "paper-collage",
    summary: "Paper collage explainers",
    summaryZh: "纸片拼贴讲解",
    description: "纯文本能力",
    enabled: true,
    source: "user",
    tools: [],
    tags: [],
    tagsCn: [],
    creator: "",
    triggerWords: ["拼贴"],
    guidePrompt: "guide",
    guidePromptEn: "guide",
    displayNameZh: "纸片拼贴",
    version: "1.0.0",
    updatedAt: 1760000000000,
    ...overrides,
  };
}

describe("skillsApi：六条口逐条", () => {
  it("清单：GET /api/skills（裸数组）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, [row()]));
    const client = createSkillsClient({ baseUrl: "http://gw", fetchImpl });
    const rows = await client.listSkills();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/skills");
    expect(init.method).toBe("GET");
    expect(rows[0]?.name).toBe("paper-collage");
    expect(rows[0]?.displayNameZh).toBe("纸片拼贴");
  });

  it("运行时清单：GET /api/skills/runtime（降级同形）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, []));
    const client = createSkillsClient({ baseUrl: "http://gw", fetchImpl });
    const rows = await client.runtimeSkills();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/skills/runtime");
    expect(init.method).toBe("GET");
    expect(rows).toEqual([]);
  });

  it("开关：POST {name}/toggle，体＝{enabled:false}；回体四键（含 restartRequired）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        ok: true,
        skill: row({ enabled: false }),
        userOverrides: { "paper-collage": "deny" },
        restartRequired: true,
      }),
    );
    const client = createSkillsClient({ baseUrl: "http://gw", fetchImpl });
    const result = await client.toggleSkill("paper-collage", false);
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/skills/paper-collage/toggle");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ enabled: false });
    expect(result.skill.enabled).toBe(false);
    expect(result.userOverrides).toEqual({ "paper-collage": "deny" });
    // P-308：回执必须如实带重启信号（opencode 实例级缓存，无热重载）。
    expect(result.restartRequired).toBe(true);
  });

  it("文件树：GET {name}/files", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, {
        skillName: "paper-collage",
        skillPath: "/skills/paper-collage",
        tree: [
          { name: "SKILL.md", path: "SKILL.md", isDirectory: false, size: 12 },
          {
            name: "assets",
            path: "assets",
            isDirectory: true,
            children: [{ name: "a.png", path: "assets/a.png", isDirectory: false, size: 3 }],
          },
        ],
      }),
    );
    const client = createSkillsClient({ baseUrl: "http://gw", fetchImpl });
    const files = await client.skillFiles("paper-collage");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/skills/paper-collage/files");
    expect(init.method).toBe("GET");
    expect(files.tree[0]?.name).toBe("SKILL.md");
    expect(files.tree[1]?.children?.[0]?.path).toBe("assets/a.png");
  });

  it("文件内容：GET {name}/file-content?path=（两段都编码）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, { content: "# 技能", mimeType: "text/markdown" }),
    );
    const client = createSkillsClient({ baseUrl: "http://gw", fetchImpl });
    const content = await client.skillFileContent("a b", "目录/SKILL.md");
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(
      "http://gw/api/skills/a%20b/file-content?path=%E7%9B%AE%E5%BD%95%2FSKILL.md",
    );
    expect(init.method).toBe("GET");
    expect(content.content).toBe("# 技能");
  });

  it("超大文件：200 带 tooLarge（不是错误）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(200, { content: "", mimeType: "text/plain", tooLarge: true }),
    );
    const client = createSkillsClient({ baseUrl: "http://gw", fetchImpl });
    const content = await client.skillFileContent("paper-collage", "big.bin");
    expect(content.tooLarge).toBe(true);
  });

  it("重新加载：POST /api/skills/reload（无体语义＝空对象体）", async () => {
    const fetchImpl = vi.fn(async () => jsonResponse(200, { ok: true }));
    const client = createSkillsClient({ baseUrl: "http://gw", fetchImpl });
    await client.reloadSkills();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://gw/api/skills/reload");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({});
  });

  it("失败面：404 读 {code,message} ⇒ SkillsApiError（状态＋码＋原话）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse(404, { code: "SKILL_NOT_FOUND", message: 'Skill "x" not found' }),
    );
    const client = createSkillsClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.skillFiles("x").catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(SkillsApiError);
    const apiError = failure as SkillsApiError;
    expect(apiError.status).toBe(404);
    expect(apiError.code).toBe("SKILL_NOT_FOUND");
    expect(apiError.message).toBe('Skill "x" not found');
  });

  it("失败面：网络层直接抛 ⇒ status 0，不静默", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("boom");
    });
    const client = createSkillsClient({ baseUrl: "http://gw", fetchImpl });
    const failure = await client.listSkills().catch((error: unknown) => error);
    expect((failure as SkillsApiError).status).toBe(0);
    expect((failure as SkillsApiError).message).toContain("boom");
  });
});
