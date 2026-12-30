/** G 资产面常量（B13）—— 端点/构造器/体键/文案逐条钉死。
 *
 * 期望值出处（只许这两类）：
 * - 渲染端打包产物（压缩归档；外部参照只到「可搜函数名／片段」级）；
 * - 我方后端实读 `src/server/routers/assets.py`／`asset_surface.py`／`asset_tags.py`／
 *   `asset_tags_batch.py`／`assets_reconcile.py`（行号＝路径常量/装饰器那一行）。
 */

import { describe, expect, it } from "vitest";
import {
  ASSET_MERGE_CANDIDATE_ID_KEY,
  ASSET_METADATA_PATCH_KEY,
  ASSET_SURFACE_ASSETS_API_PATH,
  ASSET_SURFACE_RECONCILE_API_PATH,
  ASSET_SURFACE_TAGS_BATCH_API_PATH,
  ASSET_SURFACE_TEXT_ASSET_API_PATH,
  ASSET_TAGS_BATCH_ASSIGNMENTS_KEY,
  ASSET_TAGS_KEY,
  ASSET_TEXT_ASSET_CONTENT_KEY,
  ASSET_LOCATE_NEW_PATH_KEY,
  MAX_ASSET_TAG_ASSIGNMENTS_PER_BATCH,
  MISSING_LOCATE_FAILED,
  MISSING_LOCATE_LABEL,
  MISSING_MERGE_FAILED,
  MISSING_MERGE_LABEL,
  MISSING_REMOVE_FAILED,
  MISSING_REMOVE_LABEL,
  FILE_EXPLORER_ASSET_MISSING_LABEL,
  assetSurfaceFolderPath,
  assetSurfaceLocatePath,
  assetSurfaceMergeCandidatePath,
  assetSurfaceMetadataPath,
  assetSurfaceRemoveMissingPath,
  assetSurfaceTagsPath,
  isMissingAssetRecord,
  missingCandidateFoundLabel,
  missingMergeWithPathLabel,
} from "./assetSurfaceConstants";

describe("assetSurfaceConstants：端点常量（逐字对后端路径常量）", () => {
  it("四条字面路径", () => {
    // `src/server/routers/assets.py` 的 `GET_ALL_ASSETS_PATH` / `CREATE_TEXT_ASSET_PATH`；`asset_tags_batch.py:63`；`assets_reconcile.py` 的 `RECONCILE_PATH`
    expect(ASSET_SURFACE_ASSETS_API_PATH).toBe("/api/assets");
    expect(ASSET_SURFACE_TEXT_ASSET_API_PATH).toBe("/api/files/text-asset");
    expect(ASSET_SURFACE_TAGS_BATCH_API_PATH).toBe("/api/assets/tags/batch");
    expect(ASSET_SURFACE_RECONCILE_API_PATH).toBe("/api/assets/reconcile");
    // 与 API_PATHS 表同值（reconcile 那条渲染端
    // 没有——唯一调用方是桌面端主进程的资产核对口）
  });

  it("带路径参数的四个构造器（单段、encodeURIComponent）", () => {
    // 后端 `src/server/routers/asset_surface.py` 的 `GET_ASSETS_BY_FOLDER_PATH`／`UPDATE_ASSET_METADATA_PATH`、`asset_tags.py` 的 `_UPDATE_ASSET_TAGS_WHITELIST`／`_MERGE_CANDIDATE_WHITELIST`／`_LOCATE_MISSING_WHITELIST` 三张白名单表
    expect(assetSurfaceMetadataPath("a b")).toBe("/api/assets/a%20b/metadata");
    expect(assetSurfaceTagsPath("id/1")).toBe("/api/assets/id%2F1/tags");
    expect(assetSurfaceMergeCandidatePath("x")).toBe("/api/assets/x/merge-candidate");
    expect(assetSurfaceRemoveMissingPath("x")).toBe("/api/assets/x/remove-missing");
    expect(assetSurfaceLocatePath("x")).toBe("/api/assets/x/locate");
  });

  it("目录构造器＝集合前缀 + 一段（逗号归一不是前端的事——原样交给后端）", () => {
    expect(assetSurfaceFolderPath("media/sub")).toBe("/api/assets/media%2Fsub");
    expect(assetSurfaceFolderPath("media,sub")).toBe("/api/assets/media%2Csub");
  });
});

describe("assetSurfaceConstants：请求体键（逐字对后端 DTO 白名单）", () => {
  it("六个键字面量", () => {
    expect(ASSET_METADATA_PATCH_KEY).toBe("patch"); // `src/server/routers/asset_surface.py` 的 `_UPDATE_ASSET_METADATA_WHITELIST`
    expect(ASSET_TAGS_KEY).toBe("tagIds"); // `asset_tags.py` 的 `_UPDATE_ASSET_TAGS_WHITELIST`
    expect(ASSET_TAGS_BATCH_ASSIGNMENTS_KEY).toBe("assignments"); // `asset_tags_batch.py:66`
    expect(ASSET_MERGE_CANDIDATE_ID_KEY).toBe("candidateId"); // `asset_tags.py` 的 `_MERGE_CANDIDATE_WHITELIST`
    expect(ASSET_LOCATE_NEW_PATH_KEY).toBe("newPath"); // `asset_tags.py` 的 `_LOCATE_MISSING_WHITELIST`
    expect(ASSET_TEXT_ASSET_CONTENT_KEY).toBe("content"); // `assets.py` 的 `_CREATE_TEXT_ASSET_WHITELIST`
  });

  it("批量上限＝后端 `canvas/asset_tags.py` 的 `MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH`（定义处）", () => {
    expect(MAX_ASSET_TAG_ASSIGNMENTS_PER_BATCH).toBe(500);
  });
});

describe("assetSurfaceConstants：缺件三件的文案（zh 表逐字）", () => {
  it("六条字面 = `missing.*` zh 逐条（merge／locate／remove；三条失败语）", () => {
    expect(MISSING_MERGE_LABEL).toBe("合并候选");
    expect(MISSING_LOCATE_LABEL).toBe("手动定位");
    expect(MISSING_REMOVE_LABEL).toBe("移除记录");
    expect(MISSING_MERGE_FAILED).toBe("合并到候选失败");
    expect(MISSING_LOCATE_FAILED).toBe("定位失败");
    expect(MISSING_REMOVE_FAILED).toBe("移除记录未成功");
  });

  it("两条带参：`合并到: <path>` / `已找到候选: <path>`", () => {
    expect(missingMergeWithPathLabel("a/b.png")).toBe("合并到: a/b.png");
    expect(missingCandidateFoundLabel("a/b.png")).toBe("已找到候选: a/b.png");
  });

  it("行上缺失标记＝`fileExplorer.assetMissing`「资源丢失」", () => {
    expect(FILE_EXPLORER_ASSET_MISSING_LABEL).toBe("资源丢失");
  });
});

describe("assetSurfaceConstants：缺失行判据（`status === \"missing\"` ＋我方存储差异那一格）", () => {
  it("status 明说 missing ⇒ 是缺失行（逐字）", () => {
    expect(isMissingAssetRecord({ id: "a", path: "p", status: "missing" })).toBe(true);
  });

  it("status 恒 active 但挂着 candidate ⇒ 也算（我方投影的已登记存储差异——见件头注释）", () => {
    expect(
      isMissingAssetRecord({
        id: "a",
        path: "p",
        status: "active",
        candidate: { asset_id: "c", path: "q" },
      }),
    ).toBe(true);
  });

  it("普通行 ⇒ 不是", () => {
    expect(isMissingAssetRecord({ id: "a", path: "p", status: "active" })).toBe(false);
    expect(isMissingAssetRecord({ id: "a", path: "p" })).toBe(false);
  });
});
