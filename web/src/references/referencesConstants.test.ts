/** O 族（引用与依赖）常量层 —— 路径构造与上屏文案逐条钉死。
 *
 * 期望值出处（逐条实读，不是转述）：
 * - 端点＝`src/canvas/canvas_references.py` 的 `CANVAS_REFERENCE_API`（三个值）
 *   与 `src/server/routers/dependencies.py` 的五条路由常量（`UPSTREAM_ROUTE` 至 `DELETE_DEPENDENCY_ROUTE`）；
 * - 上限＝同模块 `:122`（256 码元）／`:124`（100 条）；`vault_store/dependencies_repo.py` 的
 *   `DEFAULT_LINEAGE_DEPTH`（缺省 5）／`MAX_LINEAGE_DEPTH`（上限 50）；`asset_center/dto_models.py` 的 `MAX_INPUT_INDEX`（`input_index` 上限）；
 * - 角色 11 值＝`vault_store/dependencies_repo.py` 的 `ASSET_ROLES`（次序照枚举）；
 * - 上屏文案＝渲染端中文语言包 （`lineage.*`）、
 * /（`assetPreview.lineageTitle`／`viewLineage`）、
 * （`canvas.reference.*`）、（`assetRole.*`）。
 */

import { describe, expect, it } from "vitest";

import {
  ASSET_ROLES,
  ASSET_ROLE_LABELS,
  CANVAS_REFERENCES_CONTENT_API_PATH,
  CANVAS_REFERENCES_RESOLVE_API_PATH,
  CANVAS_REFERENCES_SEARCH_API_PATH,
  DEFAULT_LINEAGE_DEPTH,
  DEPENDENCIES_API_PATH,
  MAX_LINEAGE_DEPTH,
  MAX_REFERENCES_PER_RESOLVE,
  REFERENCES_LINEAGE_TITLE,
  REFERENCES_VIEW_LINEAGE,
  SEARCH_QUERY_MAX_CHARS,
  assetRoleLabel,
  canvasReferenceContentUrl,
  canvasReferenceResolvePath,
  canvasReferenceSearchPath,
  canvasReferenceStatusLabel,
  dependenciesCollectionPath,
  dependencyEdgePath,
  dependencyInputsPath,
  dependencyUpstreamPath,
  dependencyDownstreamPath,
  lineageAttachmentEntityLabel,
  lineageBrokenParentWithPath,
  lineageDepthLabel,
  lineageDepthTruncated,
  lineageLoadError,
  lineageNoSelection,
} from "./referencesConstants";

describe("referencesConstants：端点常量（逐字照后端）", () => {
  it("三个引用端点与依赖集合端点", () => {
    expect(CANVAS_REFERENCES_SEARCH_API_PATH).toBe("/api/canvas-references/search");
    expect(CANVAS_REFERENCES_RESOLVE_API_PATH).toBe("/api/canvas-references/resolve");
    expect(CANVAS_REFERENCES_CONTENT_API_PATH).toBe("/api/canvas-references/content");
    expect(DEPENDENCIES_API_PATH).toBe("/api/dependencies");
  });

  it("上限与角色表（值本身是契约）", () => {
    expect(SEARCH_QUERY_MAX_CHARS).toBe(256);
    expect(MAX_REFERENCES_PER_RESOLVE).toBe(100);
    expect(DEFAULT_LINEAGE_DEPTH).toBe(5);
    expect(MAX_LINEAGE_DEPTH).toBe(50);
    expect(ASSET_ROLES).toHaveLength(11);
    expect(ASSET_ROLES[0]).toBe("source");
    expect(ASSET_ROLES).toContain("reference");
    expect(ASSET_ROLES).toContain("audio_track");
  });
});

describe("referencesConstants：路径构造", () => {
  it("搜索：q 编码进查询串", () => {
    expect(canvasReferenceSearchPath("猫 图", "http://gw")).toBe(
      "http://gw/api/canvas-references/search?q=%E7%8C%AB%20%E5%9B%BE",
    );
  });

  it("搜索：空串也发 q=（默认值是空串，不是省略）", () => {
    expect(canvasReferenceSearchPath("", "http://gw")).toBe(
      "http://gw/api/canvas-references/search?q=",
    );
  });

  it("resolve：只有 include_metadata === true 才带真查询串（严格等值）", () => {
    // ★ 缺省那一格是**尾随 `?`**（同 `memoryListPath` / `files` 族的既有微差，已登记）——
    //   不这么写，路径就得靠一个三元表达式拼，契约对账的抽取器看不懂那段。
    expect(canvasReferenceResolvePath("http://gw", false)).toBe(
      "http://gw/api/canvas-references/resolve?",
    );
    expect(canvasReferenceResolvePath("http://gw", true)).toBe(
      "http://gw/api/canvas-references/resolve?include_metadata=true",
    );
  });

  it("content：ref 必带；w 给了才带", () => {
    expect(canvasReferenceContentUrl("stardust-ref:abc", "http://gw")).toBe(
      "http://gw/api/canvas-references/content?ref=stardust-ref%3Aabc",
    );
    expect(canvasReferenceContentUrl("stardust-ref:abc", "http://gw", 128)).toBe(
      "http://gw/api/canvas-references/content?ref=stardust-ref%3Aabc&w=128",
    );
  });
});

describe("referencesConstants：依赖五条的路径构造", () => {
  it("upstream／downstream：assetId 编码；不给 depth 时是尾随 `?`（同 resolve 微差）", () => {
    expect(dependencyUpstreamPath("a/b", "http://gw")).toBe(
      "http://gw/api/dependencies/a%2Fb/upstream?",
    );
    expect(dependencyUpstreamPath("a/b", "http://gw", 3)).toBe(
      "http://gw/api/dependencies/a%2Fb/upstream?depth=3",
    );
    expect(dependencyDownstreamPath("x", "http://gw")).toBe(
      "http://gw/api/dependencies/x/downstream?",
    );
  });

  it("inputs：**没有 depth**（后端那条也没有 query DTO）", () => {
    expect(dependencyInputsPath("x", "http://gw")).toBe(
      "http://gw/api/dependencies/x/inputs",
    );
  });

  it("集合与单边：POST 落集合，DELETE 落 `/{id}`", () => {
    expect(dependenciesCollectionPath("http://gw")).toBe("http://gw/api/dependencies");
    expect(dependencyEdgePath(17, "http://gw")).toBe("http://gw/api/dependencies/17");
  });
});

describe("referencesConstants：上屏文案", () => {
  it("依赖面的三段标题与两种独立态", () => {
    expect(REFERENCES_LINEAGE_TITLE).toBe("依赖");
    expect(REFERENCES_VIEW_LINEAGE).toBe("查看依赖");
    expect(lineageNoSelection()).toBe("先选一个资产，才能查看它的依赖关系");
  });

  it("带插值的句子照模板：`{{name}}` 位换成实参", () => {
    expect(lineageDepthLabel(2, 3)).toBe("2 层依赖 · 3 项");
    expect(lineageDepthTruncated(5)).toBe("深度上限是 5 层，更深的依赖没有展开");
    expect(lineageLoadError("boom")).toBe("加载时出错：boom");
    expect(lineageAttachmentEntityLabel("小明", "face.png")).toBe("小明 / face.png");
    expect(lineageBrokenParentWithPath("a/b.png")).toBe("来源已删除（路径：a/b.png）");
  });

  it("角色名走 `assetRole.*` 中文表（11 值全覆盖）", () => {
    expect(assetRoleLabel("source")).toBe("原始资产");
    expect(assetRoleLabel("reference")).toBe("参考图");
    expect(assetRoleLabel("audio_track")).toBe("音频轨");
    expect(assetRoleLabel("init_image")).toBe("起始图");
    expect(Object.keys(ASSET_ROLE_LABELS)).toHaveLength(11);
    // 未知角色不塌成空串 —— 回原值，免得界面上出现一格空白
    expect(assetRoleLabel("brand_new_role")).toBe("brand_new_role");
  });

  it("可用性四态文案（`canvas.reference.*`）", () => {
    // ★ `available` **没有文案**：对"可用"这一格不挂标签（只有问题态才上屏）——
    //   这不是我漏抄，逐字核过（`canvas.reference.` 前缀下无 available 键）。
    expect(canvasReferenceStatusLabel("available")).toBeUndefined();
    expect(canvasReferenceStatusLabel("deleted")).toBe("已删除");
    expect(canvasReferenceStatusLabel("missing")).toBe("文件缺失");
    expect(canvasReferenceStatusLabel("unavailable")).toBe("暂不可用");
  });
});
