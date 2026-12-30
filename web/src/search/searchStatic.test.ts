import { describe, expect, it } from "vitest";
import {
  STATIC_RESULTS,
  type StaticResultAction,
  type StaticSearchEntry,
} from "./searchStatic";
import { buildStaticResults, scoreText } from "./searchResults";
import {
  COMMAND_GROUP_LABEL,
  COMMAND_RESULT_CATEGORY,
  HELP_GROUP_LABEL,
  HELP_RESULT_CATEGORY,
  PLUGIN_GROUP_LABEL,
  PLUGIN_RESULT_CATEGORY,
  SEARCH_SCORE_EXACT,
  SEARCH_SCORE_PREFIX,
  SEARCH_SCORE_SUBSTRING,
  SKILL_GROUP_LABEL,
  SKILL_RESULT_CATEGORY,
} from "./searchConstants";

function findByTitle(title: string): StaticSearchEntry | undefined {
  return STATIC_RESULTS.find((entry) => entry.title === title);
}

function withCategory(category: string): StaticSearchEntry[] {
  return STATIC_RESULTS.filter((entry) => entry.category === category);
}

function withActionType(type: StaticResultAction["type"]): StaticSearchEntry[] {
  return STATIC_RESULTS.filter((entry) => entry.action.type === type);
}

describe("STATIC_RESULTS（硬编码清单，搜索框会话族打包产物中逐字 `const STATIC_RESULTS = [`）", () => {
  it("★ P-309＋P-313 合并后本仓收 16 条：操作 3 ＋ Skill 2 ＋ Plugin 1 ＋ 帮助 10", () => {
    expect(STATIC_RESULTS).toHaveLength(16);
    expect(withCategory(COMMAND_RESULT_CATEGORY)).toHaveLength(3);
    expect(withCategory(SKILL_RESULT_CATEGORY)).toHaveLength(2);
    expect(withCategory(PLUGIN_RESULT_CATEGORY)).toHaveLength(1);
    expect(withCategory(HELP_RESULT_CATEGORY)).toHaveLength(10);
    // ★ P-309 收口：`command:memory`（落到偏好页记忆节）不许回来——该节已不存在。
    expect(STATIC_RESULTS.map((entry) => entry.id)).not.toContain("command:memory");
    // ★ P-313：Plugin 市场宿主不存在，推荐项不许指向它。
    expect(STATIC_RESULTS.map((entry) => entry.id)).not.toContain("plugin:market");
  });

  it("★ 摆回的那条 `help:changelog`（搜索包 S1 件一）：中文资源文案 ＋ chunk 关键词原值 ＋ route 动作形状", () => {
    const entry = STATIC_RESULTS.find((e) => e.id === "help:changelog");
    expect(entry).toBeDefined();
    expect(entry?.category).toBe(HELP_RESULT_CATEGORY);
    // 文案取中文资源那份，不是 chunk 里的英文 fallback。
    expect(entry?.title).toBe("打开更新日志");
    expect(entry?.subtitle).toBe("查看最新产品更新内容。");
    // keywords 取该分包原值（搜索框会话族打包产物中逐字，语言包里没有这个键）。
    expect(entry?.keywords).toEqual(["changelog", "release note", "update", "更新日志", "版本", "更新"]);
    // 动作**照数据形状**（搜索框会话族打包产物中逐字 `action: { type: "route", target: "changelog" }`）——
    // 落点由动作层翻译（面板不是页，见 `CanvasSearchOverlay`），数据本身不改造。
    expect(entry?.action).toEqual({ type: "route", target: "changelog" });
    // 它**不是** `preferred`（搜索框会话族打包产物中无该字段）——别顺手给一个。
    expect(entry?.preferred).toBeUndefined();
  });

  it("次序：`help:changelog` 紧挨在 `help:share` 之后（20 条的次序＝同分时的展示序）", () => {
    const ids = STATIC_RESULTS.map((entry) => entry.id);
    expect(ids.indexOf("help:changelog")).toBe(ids.indexOf("help:share") + 1);
    expect(ids[ids.length - 1]).toBe("help:changelog");
  });

  it("id 一律 `<分类>:<名>` 且全表唯一（id 兼作 cmdk 的选中值）", () => {
    const ids = STATIC_RESULTS.map((entry) => entry.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const entry of STATIC_RESULTS) {
      expect(entry.id.startsWith(`${entry.category}:`)).toBe(true);
    }
  });

  it("每条都有关键词表（空表＝这条只能靠标题撞，等于半条不摆）", () => {
    for (const entry of STATIC_RESULTS) {
      expect(entry.keywords.length).toBeGreaterThan(0);
      expect(entry.title.length).toBeGreaterThan(0);
      expect(entry.subtitle.length).toBeGreaterThan(0);
    }
  });

  it("★ P-313 `preferred` 那 4 条（6 条里 new-session 整条不摆；Plugin 市场宿主不存在，已撤）", () => {
    expect(STATIC_RESULTS.filter((entry) => entry.preferred).map((entry) => entry.id)).toEqual([
      "command:new-project",
      "command:settings",
      "skill:open",
      "help:shortcuts",
    ]);
  });

  it("动作四型：route 9 条 ／ settings 1 条 ／ new-project 1 条 ／ query 5 条（P-313 后快捷键改投 help 面板）", () => {
    expect(withActionType("route")).toHaveLength(9);
    expect(withActionType("settings")).toHaveLength(1);
    expect(withActionType("new-project")).toHaveLength(1);
    expect(withActionType("query")).toHaveLength(5);
  });

  it("`query` 那 5 条的词逐字（点了＝把词回填输入框重搜，搜索框会话族打包产物中逐字 `setQuery(result.action.query);`）", () => {
    expect(
      withActionType("query").map((entry) =>
        entry.action.type === "query" ? entry.action.query : "",
      ),
    ).toEqual(["session history", "model", "agent mode", "export", "settings"]);
  });

  it("四枚分组标题互不相同（「操作／帮助／Skill／Plugin」，别抄成同一个）", () => {
    expect(
      new Set([COMMAND_GROUP_LABEL, HELP_GROUP_LABEL, SKILL_GROUP_LABEL, PLUGIN_GROUP_LABEL]).size,
    ).toBe(4);
  });

  it("标题逐字取中文语言包，不是 chunk 里的英文 fallback", () => {
    expect(findByTitle("打开设置")).toBeDefined();
    expect(findByTitle("打开主体素材库")).toBeDefined();
    expect(findByTitle("快捷键")).toBeDefined();
    expect(findByTitle("Open Settings")).toBeUndefined();
  });
});

describe("buildStaticResults", () => {
  it("空查询回空表（`scoreText` 对空 q 回 null ⇒ 一条都不进）", () => {
    expect(buildStaticResults("")).toEqual([]);
    expect(buildStaticResults("   ")).toEqual([]);
  });

  it("标题**精确**命中：分 ＝ 100 ＋ 分类权重 ＋ preferred 16", () => {
    const [result] = buildStaticResults("打开设置");
    expect(result.title).toBe("打开设置");
    expect(result.score).toBe(SEARCH_SCORE_EXACT + 54 + 16);
  });

  it("关键词精确命中（`plugin manager` 这一格）：100 ＋ 58（`plugin:mine` 不 preferred，故没有 ＋16）", () => {
    const mine = buildStaticResults("plugin manager").find((entry) => entry.id === "plugin:mine");
    expect(mine?.score).toBe(SEARCH_SCORE_EXACT + 58);
  });

  it("关键词**前缀**命中（`plu` 打在 `plugin manager` 上）：82 ＋ 58", () => {
    const mine = buildStaticResults("plu").find((entry) => entry.id === "plugin:mine");
    expect(mine?.score).toBe(SEARCH_SCORE_PREFIX + 58);
  });

  it("**子串**命中（`收起` 只出现在副标题中间）：58 ＋ 44（这条不 preferred）", () => {
    const results = buildStaticResults("收起");
    expect(results.map((entry) => entry.id)).toEqual(["help:session-history"]);
    expect(results[0].score).toBe(SEARCH_SCORE_SUBSTRING + 44);
  });

  it("中文关键词同样命中（「素材」打到「打开主体库」那条）", () => {
    expect(buildStaticResults("素材").map((entry) => entry.id)).toContain(
      "command:asset-center",
    );
  });

  it("多字段取**最高**分，不是累加（title/subtitle/关键词同时中 100 也只算一次）", () => {
    const results = buildStaticResults("设置");
    expect(results.map((entry) => entry.id)).toEqual(["command:settings"]);
    expect(results[0].score).toBe(SEARCH_SCORE_EXACT + 54 + 16);
  });

  it("结果带 category/title/subtitle/action，`data` 里是那条静态条目", () => {
    const [result] = buildStaticResults("快捷键");
    expect(result.category).toBe(HELP_RESULT_CATEGORY);
    expect(result.title).toBe("快捷键");
    // ★ P-313：本仓没有快捷键设置页；改投使用说明面板（面板里有快捷键一节）。
    expect(result.subtitle).toBe("查看全局搜索、画布操作等常用快捷键。");
    expect(result.action).toEqual({ type: "route", target: "help" });
    // ★ 这一条结果**没有** `data`、也没有 `time`（只带 id/category/title/subtitle/keywords/action）
    expect(result).not.toHaveProperty("data");
    expect(result).not.toHaveProperty("time");
  });

  it("结果 id 直接用条目 id（`id: item.id`，搜索框会话族打包产物中可搜）", () => {
    expect(buildStaticResults("快捷键")[0].id).toBe("help:shortcuts");
  });
});

describe("scoreText（搜索框会话族打包产物中 `function scoreText(fields, query) {`）", () => {
  it("精确 100 ／ 前缀 82 ／ 子串 58 ／ 不中 null", () => {
    expect(scoreText(["abc"], "abc")).toBe(SEARCH_SCORE_EXACT);
    expect(scoreText(["abcd"], "abc")).toBe(SEARCH_SCORE_PREFIX);
    expect(scoreText(["xabc"], "abc")).toBe(SEARCH_SCORE_SUBSTRING);
    expect(scoreText(["xyz"], "abc")).toBeNull();
  });

  it("大小写不敏感、两侧都 trim", () => {
    expect(scoreText(["  ABC "], " abc ")).toBe(SEARCH_SCORE_EXACT);
  });

  it("空查询恒 null（空输入不发请求那一格的上游）", () => {
    expect(scoreText(["abc"], "")).toBeNull();
    expect(scoreText(["abc"], "   ")).toBeNull();
  });

  it("空字段跳过、多字段取最高", () => {
    expect(scoreText(["", "abc"], "abc")).toBe(SEARCH_SCORE_EXACT);
  });
});

/** 16 条静态结果的完整快照：期望值内联，不引外部文件、不依赖运行期取数。
 *  逐条列出全部对外字段，任何一条的任一字段漂了，这一步会直接点名。 */
const STATIC_RESULTS_SNAPSHOT: readonly StaticSearchEntry[] = [
  {
    id: "command:new-project",
    category: "command",
    title: "开始创作",
    subtitle: "开始创作。",
    keywords: ["new", "create", "project", "workspace", "新建", "创建", "项目", "工作区"],
    action: { type: "new-project" },
    preferred: true,
  },
  {
    id: "command:settings",
    category: "command",
    title: "打开设置",
    subtitle: "管理外观、账户、环境和应用设置。",
    keywords: ["setting", "settings", "preference", "theme", "language", "设置", "偏好", "主题", "语言"],
    action: { type: "settings", section: "general" },
    preferred: true,
  },
  {
    id: "command:asset-center",
    category: "command",
    title: "打开主体素材库",
    subtitle: "浏览多个创作页中可复用的资产。",
    keywords: ["asset", "assets", "resource", "material", "素材", "资产", "资源"],
    action: { type: "route", target: "asset-center" },
  },
  {
    id: "skill:open",
    category: "skill",
    title: "打开 Skill",
    subtitle: "浏览、启用和管理可复用 Skill。",
    keywords: ["skill", "skills", "ability", "tool", "template", "模板", "模版", "技能", "能力"],
    action: { type: "route", target: "skills-community" },
    preferred: true,
  },
  {
    id: "skill:mine",
    category: "skill",
    title: "管理我的 Skill",
    subtitle: "查看已安装和已启用的 Skill。",
    keywords: ["my skill", "installed skill", "enabled skill", "我的技能", "已启用技能", "已安装技能"],
    action: { type: "route", target: "skills-mine-skills" },
  },
  {
    id: "plugin:mine",
    category: "plugin",
    title: "管理已安装 Plugin",
    subtitle: "查看本地和已安装的 Plugin。",
    keywords: ["my plugin", "installed plugin", "plugin manager", "我的插件", "已安装插件", "插件管理"],
    action: { type: "route", target: "skills-mine-plugins" },
  },
  {
    id: "help:shortcuts",
    category: "help",
    title: "快捷键",
    subtitle: "查看全局搜索、画布操作等常用快捷键。",
    keywords: ["shortcut", "hotkey", "keyboard", "help", "快捷键", "热键", "帮助"],
    action: { type: "route", target: "help" },
    preferred: true,
  },
  {
    id: "help:create-skill",
    category: "help",
    title: "如何创建 Skill",
    subtitle: "Skill 是模板背后的可复用能力层。",
    keywords: ["how", "help", "create skill", "template", "skill", "怎么用", "帮助", "创建技能", "模板"],
    action: { type: "route", target: "skills-community" },
  },
  {
    id: "help:install-plugin",
    category: "help",
    title: "如何安装 Plugin",
    subtitle: "Plugin 位于 Skill 与插件页面中。",
    keywords: ["how", "help", "install plugin", "plugin", "怎么用", "帮助", "安装插件", "插件"],
    action: { type: "route", target: "skills-plugins" },
  },
  {
    id: "help:session-history",
    category: "help",
    title: "找回 Session 历史",
    subtitle: "使用创作页历史找回已收起或历史 Session。",
    keywords: ["history", "session", "chat", "recover", "find back", "历史", "找回", "会话", "对话"],
    action: { type: "query", query: "session history" },
  },
  {
    id: "help:templates",
    category: "help",
    title: "模板对应 Skill 和 Plugin",
    subtitle: "搜索 Skill、Plugin 和示例工作流，而不是单独的模板中心。",
    keywords: ["template", "templates", "skill", "plugin", "workflow", "模板", "模版", "技能", "插件"],
    action: { type: "route", target: "skills-community" },
  },
  {
    id: "help:model",
    category: "help",
    title: "模型选择帮助",
    subtitle: "模型选择在聊天输入区的模型选择器里完成。",
    keywords: ["model", "image model", "video model", "audio model", "模型", "图片模型", "视频模型", "音频模型"],
    action: { type: "query", query: "model" },
  },
  {
    id: "help:agent-mode",
    category: "help",
    title: "Agent 模式帮助",
    subtitle: "Agent 模式在聊天输入区的运行模式选择器里切换。",
    keywords: ["agent", "mode", "auto", "approval", "模式", "自动", "审批"],
    action: { type: "query", query: "agent mode" },
  },
  {
    id: "help:export",
    category: "help",
    title: "导出和下载帮助",
    subtitle: "下载类搜索会在当前上下文支持时映射到导出操作。",
    keywords: ["download", "export", "pdf", "markdown", "导出", "下载"],
    action: { type: "query", query: "export" },
  },
  {
    id: "help:share",
    category: "help",
    title: "分享与协作帮助",
    subtitle: "只有当前上下文支持分享时，才会展示可直接执行的分享操作。",
    keywords: ["share", "invite", "collaboration", "permission", "分享", "邀请", "协作", "权限"],
    action: { type: "query", query: "settings" },
  },
  {
    id: "help:changelog",
    category: "help",
    title: "打开更新日志",
    subtitle: "查看最新产品更新内容。",
    keywords: ["changelog", "release note", "update", "更新日志", "版本", "更新"],
    action: { type: "route", target: "changelog" },
  },
];

describe("STATIC_RESULTS 完整数据快照", () => {
  it("恰好 16 条且顺序不变，逐条 id/category/title/subtitle/keywords/action/preferred 与快照全等", () => {
    expect(STATIC_RESULTS).toHaveLength(16);
    expect(STATIC_RESULTS.map((entry) => entry.id)).toEqual(
      STATIC_RESULTS_SNAPSHOT.map((entry) => entry.id),
    );
    for (const [index, expected] of STATIC_RESULTS_SNAPSHOT.entries()) {
      // 整条比较；失败差异里带 id 与被改的字段，能定位到「第几条的哪个字段」。
      expect(
        STATIC_RESULTS[index],
        `第 ${index + 1} 条（${expected.id}）与快照不一致`,
      ).toStrictEqual(expected);
    }
  });
});

describe("STATIC_RESULTS 序列化基线", () => {
  it("JSON.stringify 与内联快照逐字节相同：含对象键序，键序漂移或字段增删都会红", () => {
    // 这是回归钉，不是来源证明：基线＝本文件既有快照常量的序列化形状。
    // `category` 若挪到首位、或任一条目增删字段，字符串当场不等。
    expect(JSON.stringify(STATIC_RESULTS)).toBe(JSON.stringify(STATIC_RESULTS_SNAPSHOT));
  });
});
