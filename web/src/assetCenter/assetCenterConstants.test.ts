/** `assetCenterConstants` 的单测 —— 期望值只来自实读（渲染端 bundle `B:`）或本仓库后端源码。
 *
 * 钉的三件事（改坏了会红）：
 * ① 七条路径常量逐字等于后端 `src/server/routers/asset_center.py` 的注册路径；
 * ② 实体类型/排序档与后端 `ENTITY_TYPES` / `ENTITY_SORT_MODES` 同集合同序（各 5 / 2）；
 * ③ 类型筛选条 = `["all", ...ENTITY_TYPES]`（`TYPE_CHIPS`），
 *    排序档 = `SORT_MODES`—— 不是我自己编的档。
 */

import { describe, expect, it } from "vitest";
import {
  ASSET_CENTER_ENTITIES_API_PATH,
  ASSET_CENTER_ENTITIES_EXPORT_API_PATH,
  ASSET_CENTER_ENTITIES_FROM_PATHS_API_PATH,
  ASSET_CENTER_IMPORT_API_PATH,
  ASSET_CENTER_LIBRARY_STATUS_API_PATH,
  ASSET_CENTER_SEARCH_API_PATH,
  ASSET_CENTER_WORKSPACE_REFS_API_PATH,
  ASSET_CENTER_VIEW_MODE_STORAGE_KEY,
  ASSET_CENTER_VIEW_MODES,
  ENTITY_SORT_MODES,
  ENTITY_TYPE_FILTERS,
  ENTITY_TYPES,
  VIEW_MODE_DEFAULT,
} from "./assetCenterConstants";

describe("路径常量（后端 asset_center.py 的注册路径逐字）", () => {
  it("七条口各自对得上", () => {
    expect(ASSET_CENTER_ENTITIES_API_PATH).toBe("/api/asset-center/entities");
    expect(ASSET_CENTER_LIBRARY_STATUS_API_PATH).toBe("/api/asset-center/library-status");
    expect(ASSET_CENTER_SEARCH_API_PATH).toBe("/api/asset-center/search");
    expect(ASSET_CENTER_WORKSPACE_REFS_API_PATH).toBe("/api/asset-center/workspace-refs");
    expect(ASSET_CENTER_ENTITIES_FROM_PATHS_API_PATH).toBe(
      "/api/asset-center/entities-from-paths",
    );
    expect(ASSET_CENTER_ENTITIES_EXPORT_API_PATH).toBe("/api/asset-center/entities-export");
    expect(ASSET_CENTER_IMPORT_API_PATH).toBe("/api/asset-center/import");
  });
});

describe("实体类型与排序档（与后端同一张表）", () => {
  it("五个类型、两个排序档，顺序固定", () => {
    expect(ENTITY_TYPES).toEqual(["character", "scene", "style_pack", "prop", "custom"]);
    expect(ENTITY_SORT_MODES).toEqual(["updated_at", "use_count"]);
  });

  it("筛选条 = all ＋ 五个类型（TYPE_CHIPS）", () => {
    expect(ENTITY_TYPE_FILTERS).toEqual(["all", ...ENTITY_TYPES]);
  });
});

describe("视图档与它的本地记忆键", () => {
  it("两档 grid / list，缺省 grid", () => {
    expect(ASSET_CENTER_VIEW_MODES).toEqual(["grid", "list"]);
    expect(VIEW_MODE_DEFAULT).toBe("grid");
  });

  it("本地记忆键逐字（`assetCenter.viewMode`）", () => {
    expect(ASSET_CENTER_VIEW_MODE_STORAGE_KEY).toBe("assetCenter.viewMode");
  });
});
