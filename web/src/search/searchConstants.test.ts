import { describe, expect, it } from "vitest";

import {
  ASSET_ENTITY_GROUP_LABEL,
  ASSET_ENTITY_RESULT_CATEGORY,
  ASSET_ENTITY_TYPE_LABEL,
  AUDIO_EXTENSIONS,
  CANVAS_FOCUS_DURATION_MS,
  CANVAS_FOCUS_MAX_MEASURE_RETRIES,
  CANVAS_FOCUS_MAX_ZOOM,
  CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS,
  CANVAS_FOCUS_PADDING,
  CANVAS_GROUP_LABEL,
  CANVAS_RESULT_CATEGORY,
  CANVAS_SEARCH_PATH,
  CANVAS_TYPE_LABEL,
  CATEGORY_WEIGHTS,
  COMMAND_GROUP_LABEL,
  COMMAND_RESULT_CATEGORY,
  COMMAND_TYPE_LABEL,
  DEFAULT_RECOMMENDED_GROUP_LABEL,
  FILE_GROUP_LABEL,
  FILE_RESULT_CATEGORY,
  FILE_TYPE_LABEL,
  FILTER_GROUP_ACTIONS_LABEL,
  FILTER_GROUP_ASSETS_LABEL,
  FILTER_GROUP_CONTENT_LABEL,
  FILTER_LABEL_ALL,
  FILTER_LABEL_ALL_ACTIONS,
  FILTER_LABEL_ALL_ASSETS,
  FILTER_LABEL_ALL_CONTENT,
  FILTER_LABEL_ASSET_ENTITIES,
  FILTER_LABEL_AUDIO,
  FILTER_LABEL_FILES,
  FILTER_LABEL_STARDUST_PROJECTS,
  FILTER_LABEL_IMAGES,
  FILTER_LABEL_MODEL_CATALOG,
  FILTER_LABEL_PROJECT_ASSETS,
  FILTER_LABEL_SKILL_PACKAGES,
  FILTER_LABEL_TEXT,
  FILTER_LABEL_VIDEOS,
  FILTER_LABEL_VOICES,
  FILTER_LABEL_WORKFLOWS,
  HELP_GROUP_LABEL,
  HELP_RESULT_CATEGORY,
  HELP_TYPE_LABEL,
  STARDUST_PROJECT_GROUP_LABEL,
  STARDUST_PROJECT_RESULT_CATEGORY,
  STARDUST_PROJECT_RESULT_LIMIT,
  STARDUST_PROJECT_TYPE_LABEL,
  IMAGE_EXTENSIONS,
  INITIAL_SELECTED_INDEX,
  MODEL_CATALOG_GROUP_LABEL,
  MODEL_CATALOG_RESULT_CATEGORY,
  MODEL_CATALOG_TYPE_LABEL,
  OPEN_GLOBAL_SEARCH_EVENT,
  PREFERRED_RESULT_BONUS,
  PLUGIN_GROUP_LABEL,
  PLUGIN_RESULT_CATEGORY,
  PLUGIN_TYPE_LABEL,
  PROJECT_ASSET_GROUP_LABEL,
  PROJECT_ASSET_RESULT_CATEGORY,
  PROJECT_ASSET_TYPE_LABEL,
  RECOMMENDED_RESULT_LIMIT,
  RECOMMENDED_SCORE_BASE,
  SEARCH_DEBOUNCE_MS,
  SEARCH_EMPTY_SUBTITLE,
  SEARCH_EMPTY_TITLE_TEMPLATE,
  SEARCH_FOOTER_CLOSE_LABEL,
  SEARCH_FOOTER_KEYS,
  SEARCH_FOOTER_NAVIGATE_LABEL,
  SEARCH_FOOTER_OPEN_LABEL,
  SEARCH_INPUT_ARIA_LABEL,
  SEARCH_INPUT_PLACEHOLDER,
  SEARCH_LIMIT_PARAM,
  SEARCH_LOADING_LABEL,
  SEARCH_MATCHES_KEY,
  SEARCH_QUERY_PARAM,
  SEARCH_RESULT_LIMIT,
  SEARCH_RESULTS_ARIA_LABEL,
  SEARCH_SCORE_EXACT,
  SEARCH_SCORE_PREFIX,
  SEARCH_SCORE_SUBSTRING,
  SEARCH_SCOPE_ARIA_LABEL,
  SEARCH_SHORTCUT_KEY,
  SEARCH_TIME_DAYS_SUFFIX,
  SEARCH_TIME_HOURS_SUFFIX,
  SEARCH_TIME_MINUTES_SUFFIX,
  SEARCH_TIME_NOW,
  SKILL_GROUP_LABEL,
  SKILL_PACKAGE_GROUP_LABEL,
  SKILL_PACKAGE_RESULT_CATEGORY,
  SKILL_PACKAGE_TYPE_LABEL,
  SKILL_RESULT_CATEGORY,
  SKILL_TYPE_LABEL,
  TEXT_EXTENSIONS,
  VIDEO_EXTENSIONS,
  VOICE_GROUP_LABEL,
  VOICE_RESULT_CATEGORY,
  VOICE_TYPE_LABEL,
  WORKFLOW_GROUP_LABEL,
  WORKFLOW_RESULT_CATEGORY,
  WORKFLOW_TYPE_LABEL,
} from "./searchConstants";

const EXPECTED_IMAGE_EXTENSIONS = [
  "png",
  "jpg",
  "jpeg",
  "gif",
  "bmp",
  "webp",
  "svg",
  "ico",
  "tiff",
];

const EXPECTED_VIDEO_EXTENSIONS = ["mp4", "mov", "webm", "mkv", "avi", "m4v"];

const EXPECTED_AUDIO_EXTENSIONS = ["mp3", "wav", "m4a", "aac", "flac", "ogg"];

const EXPECTED_TEXT_EXTENSIONS = [
  "txt",
  "md",
  "markdown",
  "json",
  "csv",
  "tsv",
  "html",
  "css",
  "js",
  "jsx",
  "ts",
  "tsx",
  "py",
  "go",
  "rs",
  "java",
  "c",
  "cpp",
  "h",
  "hpp",
  "xml",
  "yaml",
  "yml",
];

const EXTENSION_CASES: ReadonlyArray<{
  name: string;
  actual: Set<string>;
  expected: string[];
}> = [
  { name: "IMAGE", actual: IMAGE_EXTENSIONS, expected: EXPECTED_IMAGE_EXTENSIONS },
  { name: "VIDEO", actual: VIDEO_EXTENSIONS, expected: EXPECTED_VIDEO_EXTENSIONS },
  { name: "AUDIO", actual: AUDIO_EXTENSIONS, expected: EXPECTED_AUDIO_EXTENSIONS },
  { name: "TEXT", actual: TEXT_EXTENSIONS, expected: EXPECTED_TEXT_EXTENSIONS },
];

describe("搜索扩展名表", () => {
  it("四张表的成员与插入次序逐字固定", () => {
    for (const { name, actual, expected } of EXTENSION_CASES) {
      expect(Array.from(actual), `${name} 成员或次序漂移`).toEqual(expected);
    }
  });

  it("四张表的 Set 大小正确且无重复项", () => {
    for (const { name, actual, expected } of EXTENSION_CASES) {
      expect(actual.size, `${name} Set 大小`).toBe(expected.length);
    }
  });
});

describe("搜索常量：请求契约（SC-K4 字面钉）", () => {
  it("路径、两个参数名与结果键逐字固定", () => {
    expect(CANVAS_SEARCH_PATH).toBe("/api/canvas/search");
    expect(SEARCH_QUERY_PARAM).toBe("query");
    expect(SEARCH_LIMIT_PARAM).toBe("limit");
    expect(SEARCH_MATCHES_KEY).toBe("matches");
  });
});

describe("搜索常量：时序与条数上限", () => {
  it("防抖 200ms、每工作区 20 条、项目 20 条、推荐 6 条", () => {
    expect(SEARCH_DEBOUNCE_MS).toBe(200);
    expect(SEARCH_RESULT_LIMIT).toBe(20);
    expect(STARDUST_PROJECT_RESULT_LIMIT).toBe(20);
    expect(RECOMMENDED_RESULT_LIMIT).toBe(6);
  });
});

describe("搜索常量：13 个结果分类键", () => {
  it("分类键逐字固定（值与键同名）", () => {
    expect(CANVAS_RESULT_CATEGORY).toBe("canvas");
    expect(FILE_RESULT_CATEGORY).toBe("file");
    expect(STARDUST_PROJECT_RESULT_CATEGORY).toBe("hubProject");
    expect(ASSET_ENTITY_RESULT_CATEGORY).toBe("assetEntity");
    expect(PROJECT_ASSET_RESULT_CATEGORY).toBe("projectAsset");
    expect(WORKFLOW_RESULT_CATEGORY).toBe("workflow");
    expect(SKILL_PACKAGE_RESULT_CATEGORY).toBe("skillPackage");
    expect(VOICE_RESULT_CATEGORY).toBe("voice");
    expect(MODEL_CATALOG_RESULT_CATEGORY).toBe("modelCatalog");
    expect(SKILL_RESULT_CATEGORY).toBe("skill");
    expect(PLUGIN_RESULT_CATEGORY).toBe("plugin");
    expect(COMMAND_RESULT_CATEGORY).toBe("command");
    expect(HELP_RESULT_CATEGORY).toBe("help");
  });
});

describe("搜索常量：权重与打分", () => {
  it("CATEGORY_WEIGHTS 七类分值逐字固定", () => {
    expect(CATEGORY_WEIGHTS).toEqual({
      hubProject: 84,
      file: 72,
      canvas: 68,
      skill: 60,
      plugin: 58,
      command: 54,
      help: 44,
    });
  });

  it("三档相关度、preferred 加分与推荐基数逐字固定", () => {
    expect(SEARCH_SCORE_EXACT).toBe(100);
    expect(SEARCH_SCORE_PREFIX).toBe(82);
    expect(SEARCH_SCORE_SUBSTRING).toBe(58);
    expect(PREFERRED_RESULT_BONUS).toBe(16);
    expect(RECOMMENDED_SCORE_BASE).toBe(100);
  });
});

describe("搜索常量：26 个分组标题与类型标签", () => {
  it("十三个分组的 group/type 文案逐字固定", () => {
    expect(CANVAS_GROUP_LABEL).toBe("画布节点");
    expect(CANVAS_TYPE_LABEL).toBe("节点");
    expect(FILE_GROUP_LABEL).toBe("文件");
    expect(FILE_TYPE_LABEL).toBe("文件");
    expect(STARDUST_PROJECT_GROUP_LABEL).toBe("项目");
    expect(STARDUST_PROJECT_TYPE_LABEL).toBe("项目");
    expect(ASSET_ENTITY_GROUP_LABEL).toBe("素材实体");
    expect(ASSET_ENTITY_TYPE_LABEL).toBe("素材");
    expect(PROJECT_ASSET_GROUP_LABEL).toBe("项目资产");
    expect(PROJECT_ASSET_TYPE_LABEL).toBe("项目资产");
    // WORKFLOW_GROUP_LABEL 的值来自 shellConstants.WORKFLOWS_PAGE_LABEL；期望值写其字面。
    expect(WORKFLOW_GROUP_LABEL).toBe("工作流");
    expect(WORKFLOW_TYPE_LABEL).toBe("流程");
    expect(SKILL_PACKAGE_GROUP_LABEL).toBe("技能包");
    expect(SKILL_PACKAGE_TYPE_LABEL).toBe("技能包");
    expect(VOICE_GROUP_LABEL).toBe("音色");
    expect(VOICE_TYPE_LABEL).toBe("音色");
    expect(MODEL_CATALOG_GROUP_LABEL).toBe("模型目录");
    expect(MODEL_CATALOG_TYPE_LABEL).toBe("模型");
    expect(SKILL_GROUP_LABEL).toBe("Skill");
    expect(SKILL_TYPE_LABEL).toBe("Skill");
    expect(PLUGIN_GROUP_LABEL).toBe("插件");
    expect(PLUGIN_TYPE_LABEL).toBe("Plugin");
    expect(COMMAND_GROUP_LABEL).toBe("操作");
    expect(COMMAND_TYPE_LABEL).toBe("操作");
    expect(HELP_GROUP_LABEL).toBe("帮助");
    expect(HELP_TYPE_LABEL).toBe("帮助");
  });

  it("空查询默认推荐组标题逐字固定", () => {
    expect(DEFAULT_RECOMMENDED_GROUP_LABEL).toBe("推荐操作");
  });
});

describe("搜索常量：搜索面文案", () => {
  it("输入区与结果区的文案固定", () => {
    // 省略号是三个点（...），不是单个 … ——逐字钉住。
    expect(SEARCH_INPUT_PLACEHOLDER).toBe("输入关键词，找项目、创作页、会话、媒体、文件或快捷操作...");
    expect(SEARCH_INPUT_ARIA_LABEL).toBe("全局搜索");
    expect(SEARCH_RESULTS_ARIA_LABEL).toBe("搜索结果");
    expect(SEARCH_LOADING_LABEL).toBe("搜索中");
  });

  it("空态标题模板与副标题固定", () => {
    expect(SEARCH_EMPTY_TITLE_TEMPLATE).toBe("“{{query}}”没有搜到相关内容");
    expect(SEARCH_EMPTY_SUBTITLE).toBe("可以试试别的关键词，或者调整筛选条件。");
  });

  it("底栏三文案与三枚按键说明逐字固定", () => {
    expect(SEARCH_FOOTER_NAVIGATE_LABEL).toBe("导航");
    expect(SEARCH_FOOTER_OPEN_LABEL).toBe("打开");
    expect(SEARCH_FOOTER_CLOSE_LABEL).toBe("关闭");
    expect(SEARCH_FOOTER_KEYS).toEqual({ navigate: "↑↓", open: "Enter", close: "Esc" });
  });
});

describe("搜索常量：相对时间四档后缀", () => {
  it("刚刚／分／时／天逐字固定", () => {
    expect(SEARCH_TIME_NOW).toBe("刚刚");
    expect(SEARCH_TIME_MINUTES_SUFFIX).toBe("分");
    expect(SEARCH_TIME_HOURS_SUFFIX).toBe("时");
    expect(SEARCH_TIME_DAYS_SUFFIX).toBe("天");
  });
});

describe("搜索常量：筛选页签（6＋3＋3＋aria＋7）", () => {
  it("顶层媒体类别六枚逐字固定", () => {
    expect(FILTER_LABEL_ALL).toBe("全部");
    expect(FILTER_LABEL_IMAGES).toBe("图片");
    expect(FILTER_LABEL_VIDEOS).toBe("视频");
    expect(FILTER_LABEL_TEXT).toBe("文本");
    expect(FILTER_LABEL_AUDIO).toBe("音频");
    expect(FILTER_LABEL_FILES).toBe("文件资产");
  });

  it("三个筛选组的组名逐字固定", () => {
    expect(FILTER_GROUP_CONTENT_LABEL).toBe("内容");
    expect(FILTER_GROUP_ASSETS_LABEL).toBe("资产");
    expect(FILTER_GROUP_ACTIONS_LABEL).toBe("动作");
  });

  it("三个「全部X」逐字固定", () => {
    expect(FILTER_LABEL_ALL_CONTENT).toBe("全部内容");
    expect(FILTER_LABEL_ALL_ASSETS).toBe("全部资产");
    expect(FILTER_LABEL_ALL_ACTIONS).toBe("全部动作");
  });

  it("组内子筛下拉的无障碍名逐字固定", () => {
    expect(SEARCH_SCOPE_ARIA_LABEL).toBe("筛选范围");
  });

  it("组内七枚子筛逐字固定", () => {
    expect(FILTER_LABEL_STARDUST_PROJECTS).toBe("项目");
    expect(FILTER_LABEL_ASSET_ENTITIES).toBe("素材实体");
    expect(FILTER_LABEL_PROJECT_ASSETS).toBe("项目资产");
    expect(FILTER_LABEL_WORKFLOWS).toBe("工作流");
    expect(FILTER_LABEL_SKILL_PACKAGES).toBe("技能包");
    expect(FILTER_LABEL_VOICES).toBe("音色");
    expect(FILTER_LABEL_MODEL_CATALOG).toBe("模型目录");
  });
});

describe("搜索常量：唤起事件与快捷键", () => {
  it("窗口事件名与快捷键键名逐字固定", () => {
    expect(OPEN_GLOBAL_SEARCH_EVENT).toBe("stardust:open-global-search");
    expect(SEARCH_SHORTCUT_KEY).toBe("k");
  });
});

describe("搜索常量：画布聚焦参数与初始选中下标", () => {
  it("五枚聚焦参数逐字固定", () => {
    expect(CANVAS_FOCUS_PADDING).toBe(0.2);
    expect(CANVAS_FOCUS_DURATION_MS).toBe(400);
    expect(CANVAS_FOCUS_MAX_ZOOM).toBe(1);
    expect(CANVAS_FOCUS_MEASURE_RETRY_INTERVAL_MS).toBe(50);
    expect(CANVAS_FOCUS_MAX_MEASURE_RETRIES).toBe(10);
  });

  it("搜索面打开时的初始选中下标为 0", () => {
    expect(INITIAL_SELECTED_INDEX).toBe(0);
  });
});
