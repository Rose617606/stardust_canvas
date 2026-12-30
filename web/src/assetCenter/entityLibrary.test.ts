/** `entityLibrary` 的纯逻辑单测 —— 期望值只来自后端契约与实读（渲染端 bundle `B:`）。
 *
 * 钉的五件事（改坏了会红）：
 * ① 类型/排序/视图的中文文案逐字；② `style_pack` 描述必填（`TYPE_RULES`）；
 * ③ 表单闸 = 名称去空白非空 ＋ 描述规则 ＋ 不在提交中；
 * ④ `use_count` 排序是**本地排**（useCount 降序，平手按 updatedAt 降序）；
 * ⑤ 错误码 → 中文（`KEY_ENTRIES` ＋ 中文串 321032-321054）。
 */

import { describe, expect, it } from "vitest";
import { AssetCenterApiError } from "./assetCenterApi";
import {
  ASSET_CENTER_TEXT,
  ENTITY_SORT_LABELS,
  ENTITY_TYPE_LABELS,
  canSubmitEntityForm,
  describeAssetCenterError,
  emptyByTypeText,
  isEntityDescriptionRequired,
  sortEntities,
  type EntityRow,
} from "./entityLibrary";

function row(id: string, useCount: number, updatedAt: number): EntityRow {
  return { id, name: id, type: "scene", description: "", updatedAt, useCount };
}

describe("中文文案（语言包逐字）", () => {
  it("五个类型的名字", () => {
    expect(ENTITY_TYPE_LABELS.character).toBe("角色");
    expect(ENTITY_TYPE_LABELS.scene).toBe("场景");
    expect(ENTITY_TYPE_LABELS.style_pack).toBe("风格包");
    expect(ENTITY_TYPE_LABELS.prop).toBe("道具");
    expect(ENTITY_TYPE_LABELS.custom).toBe("自定义");
  });

  it("两个排序档的名字", () => {
    expect(ENTITY_SORT_LABELS.updated_at).toBe("最近更新");
    expect(ENTITY_SORT_LABELS.use_count).toBe("使用次数");
  });

  it("工具栏与空态的关键句", () => {
    expect(ASSET_CENTER_TEXT.title).toBe("主体素材库");
    expect(ASSET_CENTER_TEXT.subtitle).toBe(
      "集中管理可复用的角色、场景、风格包、道具等素材，在创作页中随时调用",
    );
    expect(ASSET_CENTER_TEXT.searchPlaceholder).toBe("搜索主体名称、描述或文件名…");
    expect(ASSET_CENTER_TEXT.add).toBe("新建主体");
    expect(ASSET_CENTER_TEXT.importAction).toBe("导入主体压缩包");
    expect(ASSET_CENTER_TEXT.loading).toBe("主体加载中…");
    expect(ASSET_CENTER_TEXT.loadErrorTitle).toBe("主体素材库加载失败");
    expect(ASSET_CENTER_TEXT.entityEmptyTitle).toBe("还没有主体");
    expect(ASSET_CENTER_TEXT.entityEmptyBody).toBe(
      "添加一个主体，或把画布文件保存为主体，方便以后复用。",
    );
  });

  it("删除确认两句按本部署实情（不可恢复）", () => {
    // ★ 设计取舍：本部署无系统回收站（没有「回收站找回」）；实体删除口当前
    // 无 10 秒缓冲（`delete_entity_global` 直接回收站/永久删），故按实情写「不可恢复」。
    expect(ASSET_CENTER_TEXT.deleteNote).toBe("删除后将无法恢复");
    expect(ASSET_CENTER_TEXT.deleteDescription("船长")).toBe(
      "「船长」会被永久删除，创作页中的相关引用将一并清理。",
    );
    // 负判据：不得再承诺「回收站」找回（P-33 的产品红就是文案与行为不一致）。
    expect(ASSET_CENTER_TEXT.deleteNote).not.toContain("回收站");
    expect(ASSET_CENTER_TEXT.deleteDescription("船长")).not.toContain("回收站");
  });

  it("按类型筛选的空态句（assetSidebarPanel.emptyByType.*）", () => {
    expect(emptyByTypeText("all")).toBe("暂无主体");
    expect(emptyByTypeText("character")).toBe("暂无角色");
    expect(emptyByTypeText("prop")).toBe("暂无道具");
  });
});

describe("描述必填规则（TYPE_RULES）", () => {
  it("只有风格包必填描述，其余四类都不必", () => {
    expect(isEntityDescriptionRequired("style_pack")).toBe(true);
    expect(isEntityDescriptionRequired("character")).toBe(false);
    expect(isEntityDescriptionRequired("scene")).toBe(false);
    expect(isEntityDescriptionRequired("prop")).toBe(false);
    expect(isEntityDescriptionRequired("custom")).toBe(false);
  });
});

describe("表单闸（canSubmit）", () => {
  const base = { type: "character" as const, name: "船长", description: "", submitting: false };

  it("名称去空白非空才许提交", () => {
    expect(canSubmitEntityForm(base)).toBe(true);
    expect(canSubmitEntityForm({ ...base, name: "   " })).toBe(false);
    expect(canSubmitEntityForm({ ...base, name: " 船长 " })).toBe(true);
  });

  it("风格包缺描述不许提交", () => {
    expect(canSubmitEntityForm({ ...base, type: "style_pack" })).toBe(false);
    expect(canSubmitEntityForm({ ...base, type: "style_pack", description: "赛博" })).toBe(true);
  });

  it("提交中不许再点", () => {
    expect(canSubmitEntityForm({ ...base, submitting: true })).toBe(false);
  });
});

describe("排序（本地排）", () => {
  it("updated_at 档原样（后端已按它排）", () => {
    const rows = [row("a", 1, 30), row("b", 9, 10)];
    expect(sortEntities(rows, "updated_at").map((r) => r.id)).toEqual(["a", "b"]);
  });

  it("use_count 档：使用次数降序，平手按 updatedAt 降序", () => {
    const rows = [row("a", 1, 30), row("b", 9, 10), row("c", 9, 50)];
    expect(sortEntities(rows, "use_count").map((r) => r.id)).toEqual(["c", "b", "a"]);
  });

  it("不改原数组（返回新数组）", () => {
    const rows = [row("a", 1, 30), row("b", 9, 10)];
    sortEntities(rows, "use_count");
    expect(rows.map((r) => r.id)).toEqual(["a", "b"]);
  });
});

describe("错误文案（formatAssetCenterError ＋ KEY_ENTRIES）", () => {
  it("认得出来的码各自一句人话", () => {
    expect(describeAssetCenterError(new AssetCenterApiError(404, "entity_not_found", "x"))).toBe(
      "主体不存在",
    );
    expect(describeAssetCenterError(new AssetCenterApiError(400, "invalid_request", "x"))).toBe(
      "请求参数有误",
    );
    expect(
      describeAssetCenterError(new AssetCenterApiError(400, "import_version_unsupported", "x")),
    ).toBe("无法解析该 zip 文件，仅支持上传兼容格式的主体包文件");
    expect(
      describeAssetCenterError(new AssetCenterApiError(400, "import_entity_conflict", "x")),
    ).toBe("该主体已存在");
  });

  it("认不出的码与不是 API 错误的东西都落「操作失败，请重试」", () => {
    expect(describeAssetCenterError(new AssetCenterApiError(400, "什么码", "x"))).toBe(
      "操作失败，请稍后重试",
    );
    expect(describeAssetCenterError(new Error("boom"))).toBe("操作失败，请稍后重试");
    expect(describeAssetCenterError("boom")).toBe("操作失败，请稍后重试");
  });

  it("网络层失败（status 0）说「检查网络」，不说「操作失败」", () => {
    expect(describeAssetCenterError(new AssetCenterApiError(0, undefined, "fetch failed"))).toBe(
      "网络连接异常，请检查网络后重试",
    );
  });
});
