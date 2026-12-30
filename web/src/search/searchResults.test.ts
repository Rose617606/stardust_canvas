import { describe, expect, it } from "vitest";
import type { CanvasNodeMatch } from "./canvasSearchClient";
import type { MentionSearchItem } from "../files/filesApi";
import {
  buildAssetEntityResult,
  buildCanvasResult,
  buildDefaultGroups,
  buildFileResult,
  buildHubProjectResults,
  buildLocalResults,
  buildProjectAssetResult,
  buildRecommendedSearchResults,
  buildSkillPackageResults,
  buildStaticResults,
  buildVoiceResults,
  buildWorkflowResults,
  extensionFromPath,
  formatRelativeTime,
  groupResults,
  inferResultMediaFilter,
  isMediaFilter,
  readResultTime,
  resultMatchesPrimaryFilter,
  resultTypeLabel,
  sortResults,
  PRIMARY_FILTERS,
  PRIMARY_FILTER_GROUPS,
} from "./searchResults";
import { STATIC_RESULTS } from "./searchStatic";
import type { AssetEntitySummary } from "../assetCenter/assetCenterApi";
import type { ProjectRow } from "../projects/projectConstants";
import type { ProjectAssetMentionItem } from "../projectAssets/projectAssetsConstants";
import {
  ASSET_ENTITY_GROUP_LABEL,
  ASSET_ENTITY_RESULT_CATEGORY,
  ASSET_ENTITY_TYPE_LABEL,
  CANVAS_GROUP_LABEL,
  CANVAS_TYPE_LABEL,
  COMMAND_TYPE_LABEL,
  DEFAULT_RECOMMENDED_GROUP_LABEL,
  FILE_GROUP_LABEL,
  FILE_TYPE_LABEL,
  FILTER_GROUP_ACTIONS_LABEL,
  FILTER_GROUP_ASSETS_LABEL,
  FILTER_GROUP_CONTENT_LABEL,
  FILTER_LABEL_ALL,
  FILTER_LABEL_ALL_ACTIONS,
  FILTER_LABEL_ALL_ASSETS,
  FILTER_LABEL_ALL_CONTENT,
  FILTER_LABEL_ASSET_ENTITIES,
  FILTER_LABEL_STARDUST_PROJECTS,
  FILTER_LABEL_PROJECT_ASSETS,
  FILTER_LABEL_SKILL_PACKAGES,
  FILTER_LABEL_VOICES,
  FILTER_LABEL_WORKFLOWS,
  HELP_TYPE_LABEL,
  STARDUST_PROJECT_GROUP_LABEL,
  STARDUST_PROJECT_RESULT_CATEGORY,
  STARDUST_PROJECT_RESULT_LIMIT,
  STARDUST_PROJECT_TYPE_LABEL,
  PLUGIN_TYPE_LABEL,
  PROJECT_ASSET_GROUP_LABEL,
  PROJECT_ASSET_RESULT_CATEGORY,
  PROJECT_ASSET_TYPE_LABEL,
  RECOMMENDED_RESULT_LIMIT,
  RECOMMENDED_SCORE_BASE,
  SEARCH_RESULT_LIMIT,
  SEARCH_SCORE_EXACT,
  SEARCH_SCORE_PREFIX,
  SEARCH_SCORE_SUBSTRING,
  SKILL_PACKAGE_GROUP_LABEL,
  SKILL_PACKAGE_TYPE_LABEL,
  SKILL_TYPE_LABEL,
  VOICE_GROUP_LABEL,
  VOICE_TYPE_LABEL,
  WORKFLOW_GROUP_LABEL,
  WORKFLOW_TYPE_LABEL,
} from "./searchConstants";
import type { ComfyUiWorkflowRow } from "../comfyui/comfyuiLibraryConstants";
import type { SkillRow } from "../skills/skillsConstants";
import type { VoiceInfo } from "../voice/voiceConstants";

function match(overrides: Partial<CanvasNodeMatch>): CanvasNodeMatch {
  return { id: "n-1", ...overrides };
}

function fileItem(overrides: Partial<MentionSearchItem>): MentionSearchItem {
  return { name: "a.txt", path: "a.txt", kind: "text", ...overrides };
}

describe("buildCanvasResult", () => {
  it("标题取 name，缺席时回落到 id（搜索框会话族打包产物中的 `??`，逐字 `title: match.name ?? match.id,`）", () => {
    expect(buildCanvasResult(match({ name: "甲笔记" })).title).toBe("甲笔记");
    expect(buildCanvasResult(match({ id: "n-x" })).title).toBe("n-x");
  });

  it("name 是空串时**照收空串**，不退到 id —— `??` 不是 `||`（搜索框会话族打包产物中逐字 `title: match.name ?? match.id,`）", () => {
    const result = buildCanvasResult(match({ id: "n-x", name: "" }));
    expect(result.title).toBe("");
    expect(result.title).not.toBe("n-x");
  });

  it("副标题取 promptSnippet；缺席就是缺席（不填空串）", () => {
    expect(buildCanvasResult(match({ promptSnippet: "有关量子计算" })).subtitle).toBe("有关量子计算");
    expect(buildCanvasResult(match({})).subtitle).toBeUndefined();
  });

  it("id 带 canvas: 前缀（`canvas:${workspaceId}:${match.id}`，本前端为单工作区）", () => {
    expect(buildCanvasResult(match({ id: "n-1" })).id).toBe("canvas:n-1");
  });
});

describe("buildFileResult（搜索框会话族打包产物中的 `.map` 回调）", () => {
  const ITEM = fileItem({
    name: "封面.png",
    path: "assets/封面.png",
    kind: "image",
    score: 42,
    mtimeMs: 1_700_000_000_000,
  });

  it("标题取 name、副标题取 path（搜索框会话族打包产物中逐字**拆开**：`title: item.name,` ／ `subtitle: item.path,`——跨两行，不合并成一行）", () => {
    const result = buildFileResult(ITEM);
    expect(result.title).toBe("封面.png");
    expect(result.subtitle).toBe("assets/封面.png");
  });

  it("id ＝ `file:${item.path}`（搜索框会话族打包产物中逐字 `id:` ＋ 模板串 `file:${workspace.workspaceId}:${item.path}`，本注简写作 `file:${workspaceId}:${item.path}`；本前端单工作区故省去工作区段）", () => {
    expect(buildFileResult(ITEM).id).toBe("file:assets/封面.png");
    expect(buildFileResult(ITEM).category).toBe("file");
  });

  it("time 取 `readTime(item)`（搜索框会话族打包产物中可搜）——后端键是 mtimeMs，缺席就是缺席", () => {
    expect(buildFileResult(ITEM).time).toBe(1_700_000_000_000);
    expect(buildFileResult(fileItem({})).time).toBeUndefined();
  });

  it("原始命中行原样进 data（`data: item`，搜索框会话族打包产物中逐字——媒体类型推断读它）", () => {
    expect(buildFileResult(ITEM).data).toBe(ITEM);
  });
});

describe("readResultTime", () => {
  it("按序取第一个存在的 mtime/updatedAt 类键（搜索框会话族打包产物中逐字 `function readTime(value) {`）", () => {
    expect(readResultTime({ updated_at: "2026-09-21" })).toBe("2026-09-21");
    expect(readResultTime({ mtimeMs: 123 })).toBe(123);
    expect(readResultTime({ mtime: "x" })).toBe("x");
  });

  it("一个都没有、或不是标量时回 undefined", () => {
    expect(readResultTime({})).toBeUndefined();
    expect(readResultTime({ mtimeMs: {} })).toBeUndefined();
    expect(readResultTime(null)).toBeUndefined();
  });
});

describe("extensionFromPath / inferResultMediaFilter", () => {
  it("扩展名先切查询串再取最后一个点之后（搜索框会话族打包产物中逐字 `function extensionFromPath(path) {`）", () => {
    expect(extensionFromPath("a/b/c.PNG")).toBe("png");
    expect(extensionFromPath("a/b.png?v=2")).toBe("png");
    expect(extensionFromPath("no-extension")).toBe("");
  });

  it("先看 data 的类型字段：type=image → image、type=text → text", () => {
    expect(inferResultMediaFilter(buildCanvasResult(match({ type: "image" })))).toBe("image");
    expect(inferResultMediaFilter(buildCanvasResult(match({ type: "text" })))).toBe("text");
    expect(inferResultMediaFilter(buildCanvasResult(match({ type: "video" })))).toBe("video");
    expect(inferResultMediaFilter(buildCanvasResult(match({ type: "audio" })))).toBe("audio");
  });

  it("类型字段认不出时退到路径扩展名（搜索框会话族打包产物中逐字 `const path = readStringField(data, \"path\") || result.subtitle || result.title;`）", () => {
    expect(
      inferResultMediaFilter(buildCanvasResult(match({ type: "file", path: "media/a.mp4" }))),
    ).toBe("video");
    expect(
      inferResultMediaFilter(buildCanvasResult(match({ type: "file", path: "text/a.md" }))),
    ).toBe("text");
  });

  it("都认不出回 null（群组节点不属于任何媒体类型）", () => {
    expect(inferResultMediaFilter(buildCanvasResult(match({ type: "group" })))).toBeNull();
  });
});

describe("resultMatchesPrimaryFilter", () => {
  it("all 恒真（搜索框会话族打包产物中逐字 `case \"all\":` ／ `return true;`）", () => {
    expect(resultMatchesPrimaryFilter(buildCanvasResult(match({ type: "group" })), "all")).toBe(
      true,
    );
  });

  it("媒体页签判的是推断出来的类型，不是分类（搜索框会话族打包产物中逐字 `case \"image\":` ／ `return (result.category === \"canvas\" || result.category === \"file\") && inferResultMediaFilter(result) === filter;`）", () => {
    const image = buildCanvasResult(match({ type: "image" }));
    expect(resultMatchesPrimaryFilter(image, "image")).toBe(true);
    expect(resultMatchesPrimaryFilter(image, "video")).toBe(false);
  });

  it("★ P-313 页签收口：顶层**四组**（全部／内容／资产／动作），不再横排十四个页签；记忆随 P-309 退役", () => {
    expect(PRIMARY_FILTER_GROUPS.map((group) => group.id)).toEqual([
      "all",
      "content",
      "assets",
      "actions",
    ]);
    expect(PRIMARY_FILTER_GROUPS.map((group) => group.label)).toEqual([
      FILTER_LABEL_ALL,
      FILTER_GROUP_CONTENT_LABEL,
      FILTER_GROUP_ASSETS_LABEL,
      FILTER_GROUP_ACTIONS_LABEL,
    ]);
    // 已撤的「快捷操作」页签不许借尸还魂（它与空查询第一屏的「推荐操作」同源重复）。
    expect(PRIMARY_FILTERS.map((filter) => filter.id)).not.toContain("quickAction");
    // 摊平后每个 id 恰出现一次（组级"全部X"与组内子筛各占一格）。
    const ids = PRIMARY_FILTERS.map((filter) => filter.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(isMediaFilter("all")).toBe(false);
    expect(isMediaFilter("content")).toBe(false);
    expect(isMediaFilter("file")).toBe(false);
    expect(isMediaFilter("hubProject")).toBe(false);
    expect(isMediaFilter("image")).toBe(true);
  });

  it("★ P-313 组内子筛：内容＝媒体四档；资产＝文件/素材/项目/…；动作＝操作/技能/插件/帮助", () => {
    const filtersOf = (id: string): string[] =>
      (PRIMARY_FILTER_GROUPS.find((group) => group.id === id)?.filters ?? []).map(
        (filter) => filter.id,
      );
    expect(filtersOf("content")).toEqual(["content", "image", "video", "text", "audio"]);
    expect(filtersOf("assets")).toEqual([
      "assets",
      "file",
      "assetEntity",
      "projectAsset",
      "hubProject",
      "workflow",
      "skillPackage",
      "voice",
    ]);
    expect(filtersOf("actions")).toEqual(["actions", "command", "skill", "plugin", "help"]);
    // 组级"全部X"的标签各说各的，不抄成同一个字。
    expect(PRIMARY_FILTERS.find((filter) => filter.id === "content")?.label).toBe(
      FILTER_LABEL_ALL_CONTENT,
    );
    expect(PRIMARY_FILTERS.find((filter) => filter.id === "assets")?.label).toBe(
      FILTER_LABEL_ALL_ASSETS,
    );
    expect(PRIMARY_FILTERS.find((filter) => filter.id === "actions")?.label).toBe(
      FILTER_LABEL_ALL_ACTIONS,
    );
  });

  it("★ P-313 组级聚合判据：内容＝画布/文件；资产＝文件与资源；动作＝静态四类", () => {
    const canvas = buildCanvasResult(match({ type: "image" }));
    const file = buildFileResult(fileItem({ name: "a.png", path: "a.png", kind: "image" }));
    const entity = buildAssetEntityResult(ENTITY);
    const command = buildStaticResults("打开设置")[0];
    expect(resultMatchesPrimaryFilter(canvas, "content")).toBe(true);
    expect(resultMatchesPrimaryFilter(file, "content")).toBe(true);
    expect(resultMatchesPrimaryFilter(entity, "content")).toBe(false);
    expect(resultMatchesPrimaryFilter(file, "assets")).toBe(true);
    expect(resultMatchesPrimaryFilter(entity, "assets")).toBe(true);
    expect(resultMatchesPrimaryFilter(command, "assets")).toBe(false);
    expect(resultMatchesPrimaryFilter(command, "actions")).toBe(true);
    expect(resultMatchesPrimaryFilter(canvas, "actions")).toBe(false);
    // 动作组内再细分到分类（操作/技能/插件/帮助）。
    expect(resultMatchesPrimaryFilter(command, "command")).toBe(true);
    expect(resultMatchesPrimaryFilter(command, "help")).toBe(false);
  });

  it("「文件资产」页签只留文件类（搜索框会话族打包产物中逐字**拆开**：`case \"file\":` ／ `return result.category === filter;`——跨两行，不合并成一行）", () => {
    const file = buildFileResult(fileItem({ name: "logo.svg", path: "logo.svg", kind: "image" }));
    const canvas = buildCanvasResult(match({ type: "image" }));
    expect(resultMatchesPrimaryFilter(file, "file")).toBe(true);
    expect(resultMatchesPrimaryFilter(canvas, "file")).toBe(false);
  });

  it("媒体页签同时收画布与文件两类（搜索框会话族打包产物中逐字 `return (result.category === \"canvas\" || result.category === \"file\") && inferResultMediaFilter(result) === filter;`）", () => {
    const fileImage = buildFileResult(
      fileItem({ name: "封面.png", path: "封面.png", kind: "image" }),
    );
    const fileText = buildFileResult(fileItem({ name: "notes.md", path: "notes.md", kind: "text" }));
    expect(resultMatchesPrimaryFilter(fileImage, "image")).toBe(true);
    expect(resultMatchesPrimaryFilter(fileImage, "text")).toBe(false);
    expect(resultMatchesPrimaryFilter(fileText, "text")).toBe(true);
  });
});

describe("groupResults", () => {
  it("收成一堆，组标题是语言包里的「画布节点」", () => {
    const groups = groupResults([
      buildCanvasResult(match({ id: "n-1" })),
      buildCanvasResult(match({ id: "n-2" })),
    ]);
    expect(groups).toHaveLength(1);
    expect(groups[0].label).toBe(CANVAS_GROUP_LABEL);
    // 读 `title` 而不是 `data.id`：`SearchResult` 现在有四类，`data` 只在三类上有
    // （静态结果没有这一键）——标题在这一格正好就是 id（夹具没给 name，搜索框会话族打包产物中的 `??`）。
    expect(groups[0].items.map((item) => item.title)).toEqual(["n-1", "n-2"]);
  });

  it("分组序＝CATEGORY_ORDER：文件在画布节点**之前**（file 第 4 位、canvas 第 5 位，搜索框会话族打包产物中逐字 `const CATEGORY_ORDER = [`）", () => {
    const groups = groupResults([
      buildCanvasResult(match({ id: "n-1" })),
      buildFileResult(fileItem({ name: "a.txt", path: "a.txt" })),
    ]);
    expect(groups.map((group) => group.id)).toEqual(["file", "canvas"]);
    expect(groups.map((group) => group.label)).toEqual([FILE_GROUP_LABEL, CANVAS_GROUP_LABEL]);
  });

  it("组内次序＝到达序（不重排；`sortResults` 的重排见模块头登记偏离）", () => {
    const groups = groupResults([
      buildFileResult(fileItem({ name: "b.txt", path: "b.txt" })),
      buildFileResult(fileItem({ name: "a.txt", path: "a.txt" })),
    ]);
    expect(groups[0].items.map((item) => item.title)).toEqual(["b.txt", "a.txt"]);
  });

  it("空结果回空组表", () => {
    expect(groupResults([])).toEqual([]);
  });
});

describe("resultTypeLabel", () => {
  it("类型标签按分类取（`CATEGORY_TYPE_LABEL_KEYS[result.category]`，搜索框会话族打包产物中可搜）：文件＝文件、画布＝节点", () => {
    expect(resultTypeLabel(buildFileResult(fileItem({})))).toBe(FILE_TYPE_LABEL);
    expect(resultTypeLabel(buildCanvasResult(match({})))).toBe(CANVAS_TYPE_LABEL);
  });
});

describe("formatRelativeTime", () => {
  const NOW = Date.parse("2026-09-21T12:00:00Z");

  it("四档阈值逐字：<1分 / <60分 / <24时 / 天（搜索框会话族打包产物中逐字 `function formatRelativeTime(time, t) {`）", () => {
    expect(formatRelativeTime(NOW - 30_000, NOW)).toBe("刚刚");
    expect(formatRelativeTime(NOW - 5 * 60_000, NOW)).toBe("5分");
    expect(formatRelativeTime(NOW - 3 * 3_600_000, NOW)).toBe("3时");
    expect(formatRelativeTime(NOW - 2 * 86_400_000, NOW)).toBe("2天");
  });

  it("★ 1 分钟边界两态：59.9s 仍是「刚刚」、到整 60s 才起「1分」", () => {
    expect(formatRelativeTime(NOW - 59_900, NOW)).toBe("刚刚");
    expect(formatRelativeTime(NOW - 60_000, NOW)).toBe("1分");
  });

  it("时间戳解析不着回空串（同样回 \"\"）", () => {
    expect(formatRelativeTime("not-a-date", NOW)).toBe("");
  });
});

// ── 本包（项目／快捷操作两类）──────────────────────────────────────────
//
// 夹具：`ProjectRow` 的形状取自 `projects/projectConstants.ts`（后端 `GET /api/projects`）。

function projectRow(overrides: Partial<ProjectRow> = {}): ProjectRow {
  return {
    name: "海外带货",
    dir: "D:\\proj\\海外带货",
    canvasPath: "D:\\proj\\海外带货\\canvas.json",
    isCurrent: false,
    updatedAt: 1_700_000_000_000,
    createdAt: 1_690_000_000_000,
    ...overrides,
  };
}

describe("buildHubProjectResults（搜索框会话族打包产物中 `function buildHubProjectResults(query, projects) {`）", () => {
  it("标题＝项目名、**没有副标题**（hubProject 结果里没有 subtitle 这一键）", () => {
    const [result] = buildHubProjectResults([projectRow({ name: "海外带货" })], "海外");
    expect(result.title).toBe("海外带货");
    expect("subtitle" in result).toBe(false);
  });

  it("id ＝ `stardust-project:<目录>`（`stardust-project:${project.id}`，本仓以目录为身份）", () => {
    const [result] = buildHubProjectResults([projectRow({ name: "甲", dir: "D:\\proj\\甲" })], "甲");
    expect(result.id).toBe("stardust-project:D:\\proj\\甲");
  });

  it("time 取 `updatedAt`（`time: project.updatedAt`）", () => {
    const [result] = buildHubProjectResults([projectRow({ updatedAt: 42 })], "海外");
    expect(result.time).toBe(42);
  });

  it("动作＝`open-project`，projectId 是那一格的目录（跳转入参）", () => {
    const [result] = buildHubProjectResults([projectRow({ name: "甲", dir: "D:\\proj\\甲" })], "甲");
    expect(result.action).toEqual({ type: "open-project", projectId: "D:\\proj\\甲" });
  });

  it("只按**项目名**打分（`scoreText([project.name], …)`，路径不进检索面）", () => {
    expect(buildHubProjectResults([projectRow({ name: "海外带货" })], "带货")).toHaveLength(1);
    expect(buildHubProjectResults([projectRow({ name: "海外带货", dir: "D:\\proj\\带货" })], "proj")).toEqual([]);
  });

  it("分 ＝ scoreText ＋ 84（hubProject 那一档的分类权重）", () => {
    const [exact] = buildHubProjectResults([projectRow({ name: "甲项目" })], "甲项目");
    const [prefix] = buildHubProjectResults([projectRow({ name: "甲项目" })], "甲");
    const [substring] = buildHubProjectResults([projectRow({ name: "甲项目" })], "项目");
    expect(exact.score).toBe(SEARCH_SCORE_EXACT + 84);
    expect(prefix.score).toBe(SEARCH_SCORE_PREFIX + 84);
    expect(substring.score).toBe(SEARCH_SCORE_SUBSTRING + 84);
  });

  it("**空查询一条不落**：分 ＝ 1 ＋ 84（搜索框会话族打包产物中逐字 `const score = normalizedQuery ? scoreText([project.name], normalizedQuery) : 1;`）——但空查询那一格上游不发搜索", () => {
    const results = buildHubProjectResults([projectRow({ name: "甲" }), projectRow({ name: "乙" })], "");
    expect(results).toHaveLength(2);
    expect(results.every((result) => result.score === 1 + 84)).toBe(true);
  });

  it("上限 20：**在源序上截断**（在循环里 `break`，不是排完再切，搜索框会话族打包产物中 `if (results.length === STARDUST_PROJECT_RESULT_LIMIT) break;`）", () => {
    const many = Array.from({ length: 25 }, (_unused, index) =>
      projectRow({ name: `项目${index}`, dir: `D:\\proj\\${index}` }),
    );
    expect(buildHubProjectResults(many, "项目")).toHaveLength(STARDUST_PROJECT_RESULT_LIMIT);
    expect(buildHubProjectResults(many, "项目").map((result) => result.title)).toEqual(
      many.slice(0, STARDUST_PROJECT_RESULT_LIMIT).map((row) => row.name),
    );
  });

  it("分类与类型标签（组标题＝「项目」、类型标签＝「项目」）", () => {
    const [result] = buildHubProjectResults([projectRow({ name: "甲" })], "甲");
    expect(result.category).toBe(STARDUST_PROJECT_RESULT_CATEGORY);
    expect(resultTypeLabel(result)).toBe(STARDUST_PROJECT_TYPE_LABEL);
  });
});

describe("sortResults（搜索框会话族打包产物中逐字 `function sortResults(results) {`）", () => {
  it("先按分降、同分按时间降", () => {
    // 三格夹具：分数两档、时间各不相同；断言整序（不只比 time），主键/次键各钉一遍。
    const highEarly = { id: "high-early", score: 90, time: 1_700_000_001_000 };
    const lowNew = { id: "low-new", score: 80, time: 1_700_000_009_000 };
    const highLate = { id: "high-late", score: 90, time: 1_700_000_005_000 };
    expect(sortResults([highEarly, lowNew, highLate]).map((result) => result.id)).toEqual([
      "high-late",
      "high-early",
      "low-new",
    ]);
  });

  it("★ 并列：同分按时间降；同分同时间保持到达序（稳定排序，本仓实现语义）", () => {
    const older = { id: "older", score: 90, time: 1_700_000_001_000 };
    const newer = { id: "newer", score: 90, time: 1_700_000_009_000 };
    expect(sortResults([older, newer]).map((result) => result.id)).toEqual(["newer", "older"]);

    const first = { id: "first", score: 90, time: 1_700_000_001_000 };
    const second = { id: "second", score: 90, time: 1_700_000_001_000 };
    expect(sortResults([first, second]).map((result) => result.id)).toEqual(["first", "second"]);
    expect(sortResults([second, first]).map((result) => result.id)).toEqual(["second", "first"]);
  });

  it("同分时缺时间的排在有时间的后面（搜索框会话族打包产物中逐字 `return timeB - timeA;` ／ `});`——而 `a.time ? … : 0`（节引）那一格，逐字 `const timeA = a.time ? new Date(a.time).getTime() || Number(a.time) || 0 : 0;`）", () => {
    const base = buildStaticResults("快捷键")[0];
    const timed = { ...base, time: 5 };
    const untimed = { ...base, time: undefined };
    expect(sortResults([untimed, timed]).map((result) => result.time)).toEqual([5, undefined]);
  });
});

describe("分类表扩展（本包新增 hubProject ／ command ／ skill ／ plugin ／ help）", () => {
  it("★ P-313：摊平表＝四组入口 ＋ 各自子筛（旧「快捷操作」/「14 页签」口径作废；记忆随 P-309 退役）", () => {
    expect(PRIMARY_FILTERS.map((filter) => filter.id)).toEqual([
      "all",
      "content",
      "image",
      "video",
      "text",
      "audio",
      "assets",
      "file",
      "assetEntity",
      "projectAsset",
      "hubProject",
      "workflow",
      "skillPackage",
      "voice",
      "actions",
      "command",
      "skill",
      "plugin",
      "help",
    ]);
    expect(PRIMARY_FILTERS.find((filter) => filter.id === "hubProject")?.label).toBe(
      FILTER_LABEL_STARDUST_PROJECTS,
    );
    expect(PRIMARY_FILTERS.find((filter) => filter.id === "help")?.label).toBe("帮助");
  });

  it("分组序＝CATEGORY_ORDER：项目 → 文件 → 画布节点 → Skill → 插件 → 操作 → 帮助（搜索框会话族打包产物中逐字 `const CATEGORY_ORDER = [`）", () => {
    const groups = groupResults([
      ...buildStaticResults("打开设置"),
      ...buildHubProjectResults([projectRow({ name: "设置" })], "设置"),
      buildFileResult(fileItem({ name: "a.txt", path: "a.txt" })),
      buildCanvasResult(match({ id: "n-1" })),
    ]);
    expect(groups.map((group) => group.id)).toEqual([
      "hubProject",
      "file",
      "canvas",
      "command",
    ]);
  });

  it("`hubProject` 页签只留项目类（搜索框会话族打包产物中：四行 case（`project`／`hubProject`／`session`／`file`）共用 `return result.category === filter;`）", () => {
    const project = buildHubProjectResults([projectRow({ name: "甲" })], "甲")[0];
    const canvas = buildCanvasResult(match({ type: "image" }));
    expect(resultMatchesPrimaryFilter(project, "hubProject")).toBe(true);
    expect(resultMatchesPrimaryFilter(canvas, "hubProject")).toBe(false);
  });

  it("★ P-313：动作组收四类静态结果、**不收**项目/文件/画布；组内再分到操作/技能/插件/帮助", () => {
    const command = buildStaticResults("打开设置")[0];
    const help = buildStaticResults("快捷键")[0];
    const project = buildHubProjectResults([projectRow({ name: "甲" })], "甲")[0];
    expect(resultMatchesPrimaryFilter(command, "actions")).toBe(true);
    expect(resultMatchesPrimaryFilter(help, "actions")).toBe(true);
    expect(resultMatchesPrimaryFilter(project, "actions")).toBe(false);
    expect(resultMatchesPrimaryFilter(buildCanvasResult(match({})), "actions")).toBe(false);
    expect(resultMatchesPrimaryFilter(command, "command")).toBe(true);
    expect(resultMatchesPrimaryFilter(help, "help")).toBe(true);
    expect(resultMatchesPrimaryFilter(help, "command")).toBe(false);
  });

  it("静态结果**不进**媒体档（四条媒体分支只认 canvas/file 两类，搜索框会话族打包产物中逐字 `return (result.category === \"canvas\" || result.category === \"file\") && inferResultMediaFilter(result) === filter;`）", () => {
    const help = buildStaticResults("快捷键")[0];
    expect(resultMatchesPrimaryFilter(help, "image")).toBe(false);
    expect(resultMatchesPrimaryFilter(help, "text")).toBe(false);
  });

  it("类型标签：操作＝操作 ／ 帮助＝帮助 ／ Skill＝Skill ／ Plugin＝Plugin", () => {
    const labels = STATIC_RESULTS.map((entry) => {
      const [result] = buildStaticResults(entry.title);
      return resultTypeLabel(result);
    });
    expect(labels).toContain(COMMAND_TYPE_LABEL);
    expect(labels).toContain(HELP_TYPE_LABEL);
    expect(labels).toContain(SKILL_TYPE_LABEL);
    expect(labels).toContain(PLUGIN_TYPE_LABEL);
  });
});

// ── P-25 第二笔：素材实体 / 项目资产 两类（现成后端搜索接口；记忆随 P-309 撤下）──

const ENTITY: AssetEntitySummary = {
  id: "e1",
  name: "灯塔",
  type: "scene",
  description: "海边灯塔",
  updatedAt: 1_700_000_000_000,
  useCount: 3,
};

const PROJECT_ASSET: ProjectAssetMentionItem = {
  name: "face.png",
  path: ".stardust/project-assets/face.png",
  kind: "image",
  score: 82,
  mtimeMs: 1_700_000_000_100,
};

describe("分类表扩展（P-25 第二笔：素材实体 / 项目资产）", () => {
  it("两条 builder：标题/副标题/时间/动作/id 各自对位（动作复用既有 route 型）", () => {
    expect(buildAssetEntityResult(ENTITY)).toMatchObject({
      id: "assetEntity:e1",
      category: ASSET_ENTITY_RESULT_CATEGORY,
      title: "灯塔",
      subtitle: "海边灯塔",
      time: 1_700_000_000_000,
      action: { type: "route", target: "asset-center" },
      data: ENTITY,
    });

    expect(buildProjectAssetResult(PROJECT_ASSET)).toMatchObject({
      id: "projectAsset:.stardust/project-assets/face.png",
      category: PROJECT_ASSET_RESULT_CATEGORY,
      title: "face.png",
      subtitle: ".stardust/project-assets/face.png",
      time: 1_700_000_000_100,
      action: { type: "route", target: "asset-center-project-assets" },
      data: PROJECT_ASSET,
    });
  });

  it("分组序＝CATEGORY_ORDER：项目 → 素材实体 → 项目资产 → 文件 → 画布节点 →（P-25 第三笔三类插在画布与静态四类之间）→ Skill → 插件 → 操作 → 帮助", () => {
    const groups = groupResults([
      ...buildStaticResults("打开设置"),
      ...buildHubProjectResults([projectRow({ name: "设置" })], "设置"),
      buildAssetEntityResult(ENTITY),
      buildProjectAssetResult(PROJECT_ASSET),
      buildFileResult(fileItem({ name: "a.txt", path: "a.txt" })),
      buildCanvasResult(match({ id: "n-1" })),
    ]);
    expect(groups.map((group) => group.id)).toEqual([
      "hubProject",
      "assetEntity",
      "projectAsset",
      "file",
      "canvas",
      "command",
    ]);
    expect(groups.map((group) => group.label)).toContain(ASSET_ENTITY_GROUP_LABEL);
    expect(groups.map((group) => group.label)).toContain(PROJECT_ASSET_GROUP_LABEL);
  });

  it("两个新页签只留本类（route 判据同 file/hubProject 那一支）", () => {
    const entity = buildAssetEntityResult(ENTITY);
    const projectAsset = buildProjectAssetResult(PROJECT_ASSET);
    const canvas = buildCanvasResult(match({}));

    expect(resultMatchesPrimaryFilter(entity, "assetEntity")).toBe(true);
    expect(resultMatchesPrimaryFilter(entity, "projectAsset")).toBe(false);
    expect(resultMatchesPrimaryFilter(projectAsset, "projectAsset")).toBe(true);
    expect(resultMatchesPrimaryFilter(projectAsset, "assetEntity")).toBe(false);
    expect(resultMatchesPrimaryFilter(canvas, "assetEntity")).toBe(false);
    // 记忆页签已随 P-309 撤下：类型层也不许再有这枚 id。
    expect(PRIMARY_FILTERS.map((filter) => filter.id)).not.toContain("memory");
  });

  it("两个新页签的标签（与分组标题同风格：两字／四字，不造英文）", () => {
    expect(PRIMARY_FILTERS.find((filter) => filter.id === "assetEntity")?.label).toBe(
      FILTER_LABEL_ASSET_ENTITIES,
    );
    expect(PRIMARY_FILTERS.find((filter) => filter.id === "projectAsset")?.label).toBe(
      FILTER_LABEL_PROJECT_ASSETS,
    );
  });

  it("类型标签：素材实体＝素材 ／ 项目资产＝项目资产", () => {
    expect(resultTypeLabel(buildAssetEntityResult(ENTITY))).toBe(ASSET_ENTITY_TYPE_LABEL);
    expect(resultTypeLabel(buildProjectAssetResult(PROJECT_ASSET))).toBe(
      PROJECT_ASSET_TYPE_LABEL,
    );
  });

  it("★ 两类**不进**媒体档（搜索框会话族打包产物中只认 canvas/file 两类）", () => {
    expect(resultMatchesPrimaryFilter(buildAssetEntityResult(ENTITY), "image")).toBe(false);
    expect(resultMatchesPrimaryFilter(buildProjectAssetResult(PROJECT_ASSET), "image")).toBe(
      false,
    );
  });
});

// ── P-25 第三笔：三条「全量列表 → 本地过滤」腿（模型目录腿 2026-10-23 随页签移除）──

const WORKFLOW: ComfyUiWorkflowRow = {
  id: "wf-h3",
  name: "h3_video",
  title: "H3 视频工作流",
  source: "user",
  node_count: 12,
  node_types: ["LoadImage", "MiniMaxH3"],
  agent_enabled: true,
};

const SKILL: SkillRow = {
  name: "paper-collage",
  summary: "paper collage explainer",
  summaryZh: "纸片拼贴讲解",
  description: "把知识点做成纸片动画",
  enabled: true,
  source: "local",
  tools: [],
  tags: ["design"],
  tagsCn: ["设计"],
  creator: "hub",
  triggerWords: ["拼贴"],
  guidePrompt: "",
  guidePromptEn: "",
  displayNameZh: "",
  version: "1.0.0",
  updatedAt: 1_700_000_000_000,
};

const VOICE: VoiceInfo = {
  voice_id: "stardust_voice_warm",
  name: "温暖男声",
  language: "zh",
  gender: "male",
  description: "低沉",
};

describe("分类表扩展（P-25 第三笔：流程库 / 技能包 / 音色）", () => {
  it("三个 builder：本地过滤命中 ⇒ 标题/副标题/动作/id 各自对位；大小写不敏感", () => {
    expect(buildWorkflowResults([WORKFLOW], "h3")).toEqual([
      {
        id: "workflow:wf-h3",
        category: "workflow",
        title: "H3 视频工作流",
        subtitle: "wf-h3",
        action: { type: "route", target: "workflows" },
        data: WORKFLOW,
      },
    ]);
    expect(buildSkillPackageResults([SKILL], "PAPER")).toEqual([
      {
        id: "skillPackage:paper-collage",
        category: "skillPackage",
        title: "paper-collage",
        subtitle: "纸片拼贴讲解",
        time: 1_700_000_000_000,
        action: { type: "route", target: "skills" },
        data: SKILL,
      },
    ]);
    expect(buildVoiceResults([VOICE], "STARDUST_VOICE_WARM")).toEqual([
      {
        id: "voice:stardust_voice_warm",
        category: "voice",
        title: "温暖男声",
        subtitle: "stardust_voice_warm",
        // ★ 2026-10-23：音色落点从模型台页签迁入素材库页签，target 由
        // `models-voices` 改名 `asset-center-voices`（页面随之为 #/assets）。
        action: { type: "route", target: "asset-center-voices" },
        data: VOICE,
      },
    ]);
  });

  it("★ 匹配名称/描述/关键字段：技能包的触发词与中文标签、音色的描述也能搜到", () => {
    expect(buildSkillPackageResults([SKILL], "拼贴")).toHaveLength(1);
    expect(buildSkillPackageResults([SKILL], "设计")).toHaveLength(1);
    expect(buildVoiceResults([VOICE], "低沉")).toHaveLength(1);
    expect(buildWorkflowResults([WORKFLOW], "LoadImage")).toHaveLength(1);
  });

  it("未命中 ⇒ 空表（本地过滤不是把全量当结果）", () => {
    expect(buildWorkflowResults([WORKFLOW], "不存在")).toEqual([]);
    expect(buildSkillPackageResults([SKILL], "不存在")).toEqual([]);
    expect(buildVoiceResults([VOICE], "不存在")).toEqual([]);
  });

  it("上限沿用 SEARCH_RESULT_LIMIT（过滤后按源序截断）", () => {
    const many = Array.from({ length: 25 }, (_unused, index) => ({
      ...WORKFLOW,
      id: `wf-${index}`,
      title: `工作流${index}`,
    }));
    const results = buildWorkflowResults(many, "工作流");
    expect(results).toHaveLength(SEARCH_RESULT_LIMIT);
    expect(results.map((result) => result.data.id)).toEqual(
      many.slice(0, SEARCH_RESULT_LIMIT).map((row) => row.id),
    );
  });

  it("三个新页签只留本类；类型标签与分组标题按各自页名", () => {
    const workflow = buildWorkflowResults([WORKFLOW], "h3")[0];
    const skill = buildSkillPackageResults([SKILL], "paper")[0];
    const voice = buildVoiceResults([VOICE], "温暖")[0];

    expect(resultMatchesPrimaryFilter(workflow, "workflow")).toBe(true);
    expect(resultMatchesPrimaryFilter(workflow, "voice")).toBe(false);
    expect(resultMatchesPrimaryFilter(skill, "skillPackage")).toBe(true);
    // 技能包是"页上的资源"，不是动作组里那条静态 Skill 快捷操作。
    expect(resultMatchesPrimaryFilter(skill, "actions")).toBe(false);
    expect(resultMatchesPrimaryFilter(voice, "voice")).toBe(true);
    expect(resultMatchesPrimaryFilter(voice, "image")).toBe(false);

    expect(resultTypeLabel(workflow)).toBe(WORKFLOW_TYPE_LABEL);
    expect(resultTypeLabel(skill)).toBe(SKILL_PACKAGE_TYPE_LABEL);
    expect(resultTypeLabel(voice)).toBe(VOICE_TYPE_LABEL);

    expect(PRIMARY_FILTERS.find((filter) => filter.id === "workflow")?.label).toBe(
      FILTER_LABEL_WORKFLOWS,
    );
    expect(PRIMARY_FILTERS.find((filter) => filter.id === "skillPackage")?.label).toBe(
      FILTER_LABEL_SKILL_PACKAGES,
    );
    expect(PRIMARY_FILTERS.find((filter) => filter.id === "voice")?.label).toBe(
      FILTER_LABEL_VOICES,
    );
  });

  it("分组序：流程库 → 技能包 → 音色 → 静态操作（原有相对次序不动；记忆类随 P-309 撤下）", () => {
    const groups = groupResults([
      ...buildWorkflowResults([WORKFLOW], "h3"),
      ...buildSkillPackageResults([SKILL], "paper"),
      ...buildVoiceResults([VOICE], "温暖"),
      ...buildStaticResults("打开设置"),
    ]);
    expect(groups.map((group) => group.id)).toEqual([
      "workflow",
      "skillPackage",
      "voice",
      "command",
    ]);
    expect(groups.map((group) => group.label)).toEqual([
      WORKFLOW_GROUP_LABEL,
      SKILL_PACKAGE_GROUP_LABEL,
      VOICE_GROUP_LABEL,
      "操作",
    ]);
  });
});

describe("buildLocalResults（搜索框会话族打包产物中逐字 `function buildLocalResults(query, workspaces, recentWorkspaces, projects, currentWorkspaceId) {`：本地两支合并后再排序）", () => {
  it("项目 ＋ 静态两支合并、**按分重排**（不是拼接序）：项目 184 ＞ 操作 170", () => {
    const results = buildLocalResults("设置", [projectRow({ name: "设置" })]);
    // 项目那条：title 精确 100 ＋ 分类权重 84 ＝ 184；静态那条：100 ＋ 54 ＋ preferred 16 ＝ 170
    expect(results.map((result) => result.category)).toEqual([
      STARDUST_PROJECT_RESULT_CATEGORY,
      "command",
    ]);
  });
});

// ── 搜索包 S1 件二：空查询默认组（`defaultGroups`，搜索框会话族打包产物中可搜）────────
//
// 三组＝最近访问／项目／推荐操作。本仓落**两组**：`recent` 那组的取数
// （`buildRecentSearchResults`，搜索框会话族打包产物中可搜）吃的是「最近打开的工作区（`openedAt` 序）」
// ＋「工作区里的会话」两样数据——本仓单工作区、无 MRU 记录、无会话面，**没有真数据源**
// ⇒ 不摆（假控件），缺口登记在报告与账本，不在这里贴补丁。

describe("buildRecommendedSearchResults（搜索框会话族打包产物中逐字 `function buildRecommendedSearchResults(currentWorkspaceId) {`）", () => {
  it("只收 `preferred` 那几条、次序＝清单序、分＝基数 − 序号（搜索框会话族打包产物中：`.filter((item) => item.preferred)` ＋ `.map((item, index) => ({ … score: 100 - index }))`）", () => {
    const results = buildRecommendedSearchResults();
    // ★ P-313：「打开 Plugin 市场」已去掉（本仓没有 Plugin 市场，宿主不存在）。
    expect(results.map((result) => result.id)).toEqual([
      "command:new-project",
      "command:settings",
      "skill:open",
      "help:shortcuts",
    ]);
    expect(results.map((result) => result.score)).toEqual([
      RECOMMENDED_SCORE_BASE,
      RECOMMENDED_SCORE_BASE - 1,
      RECOMMENDED_SCORE_BASE - 2,
      RECOMMENDED_SCORE_BASE - 3,
    ]);
  });

  it("★ P-313 每条推荐都有**真去处**（开始创作→项目页；设置→偏好页；技能→技能包页；快捷键→使用说明面板）", () => {
    const results = buildRecommendedSearchResults();
    expect(results.map((result) => result.action)).toEqual([
      { type: "new-project" },
      { type: "settings", section: "general" },
      { type: "route", target: "skills-community" },
      // ★ 快捷键改投「使用说明」面板（本仓没有快捷键设置页；面板里新增快捷键一节）。
      { type: "route", target: "help" },
    ]);
    // 保险：整张静态表里也不许再出现"Plugin 市场"这个不存在的去处。
    expect(STATIC_RESULTS.map((entry) => entry.title)).not.toContain("打开 Plugin 市场");
  });

  it("不吃 `query`——这一支只按清单序出（签名里那个 `currentWorkspaceId` 只用来滤 `requiresWorkspace`；本仓已无该字段的条目，故不接这一参，见函数注）", () => {
    expect(buildRecommendedSearchResults()).toHaveLength(
      STATIC_RESULTS.filter((entry) => entry.preferred).length,
    );
  });
});

describe("buildDefaultGroups（`defaultGroups`，搜索框会话族打包产物中可搜）", () => {
  function rows(count: number): ProjectRow[] {
    return Array.from({ length: count }, (_, index) => projectRow({ name: `项目${index}`, dir: `D:\proj\p${index}` }));
  }

  it("项目组：空查询收**全部**项目、每格分 1（搜索框会话族打包产物中逐字 `const hubProjects = buildHubProjectResults(\"\", projects);`）、源序保留、上限 20", () => {
    const groups = buildDefaultGroups(rows(25));
    const projectGroup = groups.find((group) => group.id === STARDUST_PROJECT_RESULT_CATEGORY);
    expect(projectGroup?.label).toBe(STARDUST_PROJECT_GROUP_LABEL);
    expect(projectGroup?.items).toHaveLength(STARDUST_PROJECT_RESULT_LIMIT);
    expect(projectGroup?.items.map((item) => item.title)).toEqual(
      rows(20).map((row) => row.name),
    );
  });

  it("项目空表 ⇒ 整组不摆（搜索框会话族打包产物中逐字 `...hubProjects.length > 0 ? [`——不许摆一个空壳组）", () => {
    const groups = buildDefaultGroups([]);
    expect(groups.map((group) => group.id)).toEqual(["recommended"]);
  });

  it("推荐操作组：恒在、条数＝`slice(0, 6)` 的结果（那一格没有长度闸，搜索框会话族打包产物中逐字 `items: recommendedResults.slice(0, 6)`）", () => {
    const groups = buildDefaultGroups(rows(3));
    const recommended = groups.find((group) => group.id === "recommended");
    expect(recommended?.label).toBe(DEFAULT_RECOMMENDED_GROUP_LABEL);
    expect(recommended?.label).toBe("推荐操作");
    const preferred = buildRecommendedSearchResults();
    expect(recommended?.items).toHaveLength(Math.min(preferred.length, RECOMMENDED_RESULT_LIMIT));
    expect(recommended?.items.map((item) => item.id)).toEqual(preferred.slice(0, 6).map((item) => item.id));
  });

  it("组序＝`defaultGroups` 数组序：项目在推荐操作**之前**（`recent` 那组本仓没落——见上面件二注；这条序**不是** `CATEGORY_ORDER` 的序）", () => {
    const groups = buildDefaultGroups(rows(3));
    expect(groups.map((group) => group.id)).toEqual([STARDUST_PROJECT_RESULT_CATEGORY, "recommended"]);
  });
});
