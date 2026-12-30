/** 项目库客户端（A14）—— 三条口的请求形状、错误信封与回体清洗。
 *
 * 判据落点：**发出去的**（方法、URL、体）与**收回来的**（清洗后的形状 / 抛出的码）。
 */

import { describe, expect, it, vi } from "vitest";
import { ProjectsApiError, ProjectsClient, createProjectsClient } from "./projectsApi";
import {
  PROJECTS_API_PATH,
  PROJECTS_SWITCH_API_PATH,
  truncateProjectName,
} from "./projectConstants";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function clientWith(fetchImpl: typeof fetch) {
  return new ProjectsClient({ baseUrl: "http://gw", fetchImpl });
}

describe("ProjectsClient", () => {
  it("listProjects：GET /api/projects，信封里的三格都读回来", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({
        root: "D:\\根",
        current: "D:\\根\\当前",
        projects: [
          { name: "当前", dir: "D:\\根\\当前", canvasPath: "D:\\根\\当前\\canvas.json", isCurrent: true, updatedAt: 5 },
        ],
      }),
    ) as unknown as typeof fetch;
    const result = await clientWith(fetchImpl).listProjects();
    expect(fetchImpl).toHaveBeenCalledWith("http://gw/api/projects", { method: "GET" });
    expect(result.root).toBe("D:\\根");
    expect(result.projects).toHaveLength(1);
    expect(result.projects[0].isCurrent).toBe(true);
  });

  it("createProject：POST /api/projects，体键是 name（201 也照收）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ root: "r", project: { name: "新任务", dir: "r\\新任务", isCurrent: false } }, 201),
    ) as unknown as typeof fetch;
    const created = await clientWith(fetchImpl).createProject("新任务");
    expect(fetchImpl).toHaveBeenCalledWith("http://gw/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "新任务" }),
    });
    expect(created.name).toBe("新任务");
    expect(created.isCurrent).toBe(false);
    expect(created.createdAt).toBe(0); // 回体里没有这一格 ⇒ 兜底 0（与列表同一条清洗）
  });

  it("switchProject：POST /api/projects/switch，体键是 dir", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ ok: true, changed: true, dir: "D:\\根\\第二格", name: "第二格", previousDir: "D:\\根\\第一格" }),
    ) as unknown as typeof fetch;
    const result = await clientWith(fetchImpl).switchProject("D:\\根\\第二格");
    expect(fetchImpl).toHaveBeenCalledWith("http://gw/api/projects/switch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dir: "D:\\根\\第二格" }),
    });
    expect(result.changed).toBe(true);
    expect(result.previousDir).toBe("D:\\根\\第一格");
  });

  it("非 2xx：抛带码的 ProjectsApiError（码与句子都来自后端信封）", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({ code: "PROJECT_SWITCH_BUSY", message: "This project still has a running task" }, 409),
    ) as unknown as typeof fetch;
    await expect(clientWith(fetchImpl).switchProject("D:\\x")).rejects.toMatchObject({
      name: "ProjectsApiError",
      status: 409,
      code: "PROJECT_SWITCH_BUSY",
    });
  });

  it("网络层失败：包成 status 0（不静默、不当成 200）", async () => {
    const fetchImpl = vi.fn(async () => {
      throw new Error("boom");
    }) as unknown as typeof fetch;
    const failure = await clientWith(fetchImpl).listProjects().catch((error) => error);
    expect(failure).toBeInstanceOf(ProjectsApiError);
    expect((failure as ProjectsApiError).status).toBe(0);
    expect((failure as ProjectsApiError).message).toContain("boom");
  });

  it("回体清洗：projects 不是数组 ⇒ 抛；行里缺 name/dir ⇒ 丢掉那一行", async () => {
    const notArray = vi.fn(async () => jsonResponse({ root: "", current: "", projects: "不是数组" })) as unknown as typeof fetch;
    await expect(clientWith(notArray).listProjects()).rejects.toBeInstanceOf(ProjectsApiError);

    const mixed = vi.fn(async () =>
      jsonResponse({
        root: "r",
        current: "c",
        projects: [{ name: "好的", dir: "d" }, { name: 123, dir: "d2" }, "字符串", null],
      }),
    ) as unknown as typeof fetch;
    const result = await clientWith(mixed).listProjects();
    expect(result.projects.map((row) => row.name)).toEqual(["好的"]);
  });

  it("回体清洗：createdAt 缺／坏 ⇒ 0（存量兜底），给了数就原样留下", async () => {
    const fetchImpl = vi.fn(async () =>
      jsonResponse({
        root: "r",
        current: "c",
        projects: [
          { name: "有创建时间", dir: "d1", createdAt: 1760000000000, updatedAt: 5 },
          { name: "存量项目没这一格", dir: "d2", updatedAt: 5 },
          { name: "坏值", dir: "d3", createdAt: "昨天" },
        ],
      }),
    ) as unknown as typeof fetch;
    const result = await clientWith(fetchImpl).listProjects();
    expect(result.projects.map((row) => row.createdAt)).toEqual([1760000000000, 0, 0]);
  });

  it("回体清洗：isRoot 透传（根画布那一格）；缺省／坏值 ⇒ false", async () => {
    // P-270：后端 `_entry_for` 一直给这一格（契约测试钉着键集），前端此前把它丢了——
    // 丢掉之后界面分不清「根画布」与「一个叫根目录名的项目」。
    const fetchImpl = vi.fn(async () =>
      jsonResponse({
        root: "D:\\根",
        current: "D:\\根\\第一格",
        projects: [
          { name: "根", dir: "D:\\根", isCurrent: true, isRoot: true, updatedAt: 5 },
          { name: "第一格", dir: "D:\\根\\第一格", isCurrent: false, isRoot: false, updatedAt: 4 },
          { name: "存量", dir: "D:\\根\\存量", isCurrent: false, updatedAt: 3 },
          { name: "坏值", dir: "D:\\根\\坏值", isCurrent: false, isRoot: "yes", updatedAt: 2 },
        ],
      }),
    ) as unknown as typeof fetch;
    const result = await clientWith(fetchImpl).listProjects();
    expect(result.projects.map((row) => row.isRoot)).toEqual([true, false, false, false]);
  });

  it("坏 JSON ⇒ 抛（不当成空表）", async () => {
    const fetchImpl = vi.fn(async () => new Response("{ not json", { status: 200 })) as unknown as typeof fetch;
    await expect(clientWith(fetchImpl).listProjects()).rejects.toBeInstanceOf(ProjectsApiError);
  });

  it("baseUrl 缺失 ⇒ 构造期就抛（不让每个方法各自拼出坏 URL）", () => {
    expect(() => createProjectsClient({ baseUrl: "" })).toThrow();
  });
});

describe("truncateProjectName（判据）", () => {
  it("trim ＋ 按**码点**掐到 50（不是按 UTF-16 码元）", () => {
    expect(truncateProjectName("  任务  ")).toBe("任务");
    expect(truncateProjectName("")).toBe("");
    // 50 个 emoji：`"😂".length === 2` ⇒ 按码元切会劈坏字符；按码点切整整齐齐。
    const emojis = "😂".repeat(60);
    expect([...truncateProjectName(emojis)].length).toBe(50);
    expect(truncateProjectName(emojis).includes("\uFFFD")).toBe(false);
  });
});

describe("路径常量", () => {
  it("三条口两个常量（一个常量供 GET/POST 两条法）", () => {
    expect(PROJECTS_API_PATH).toBe("/api/projects");
    expect(PROJECTS_SWITCH_API_PATH).toBe("/api/projects/switch");
  });
});
