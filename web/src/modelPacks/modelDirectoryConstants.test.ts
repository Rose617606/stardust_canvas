/** 模型目录（P-435）——单根快照的解析与上屏文案契约。 */

import { describe, expect, it } from "vitest";

import {
  MODEL_ACTIVE_SOURCES,
  MODEL_ACTIVE_SOURCE_LABELS,
  MODEL_DIRECTORY_ACTIVE_MISSING,
  MODEL_DIRECTORY_DEFAULT_HINT,
  MODEL_DIRECTORY_DEFAULT_MISSING,
  MODEL_DIRECTORY_INVALID_FALLBACK_WARNING,
  MODEL_DIRECTORY_NO_MODELS,
  MODEL_DIRECTORY_NOTICE_ALIGNED,
  MODEL_DIRECTORY_RESTART_NOTE,
  MODEL_DIRECTORY_SWITCHED_HINT,
  MODEL_DIRECTORY_TAB_LABEL,
  modelActiveSourceLabel,
  modelActiveSummary,
  modelDirectoryNoticeText,
  modelDirectorySwitchedHint,
  parseModelDirectoriesSnapshot,
  type ModelActiveDirectory,
} from "./modelDirectoryConstants";

function active(overrides: Partial<ModelActiveDirectory> = {}): ModelActiveDirectory {
  return {
    displayName: "Models（M 盘）",
    source: "user",
    exists: true,
    fileCount: 3,
    categoryCount: 2,
    notice: null,
    ...overrides,
  };
}

function snapshot(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return { schemaVersion: 2, active: active(), ...overrides };
}

describe("parseModelDirectoriesSnapshot", () => {
  it("schemaVersion 2：解析 active（单根）", () => {
    const parsed = parseModelDirectoriesSnapshot(snapshot());

    expect(parsed).not.toBeNull();
    expect(parsed?.schemaVersion).toBe(2);
    expect(parsed?.active?.displayName).toBe("Models（M 盘）");
    expect(parsed?.active?.source).toBe("user");
  });

  it("未知来源码响亮拒绝（不把半份快照交给面板）", () => {
    expect(
      parseModelDirectoriesSnapshot(
        snapshot({ active: active({ source: "mystery" as never }) }),
      ),
    ).toBeNull();
  });

  it("schemaVersion 2 缺 active / active 形状不对都拒绝", () => {
    expect(parseModelDirectoriesSnapshot({ schemaVersion: 2 })).toBeNull();
    expect(
      parseModelDirectoriesSnapshot(snapshot({ active: { displayName: "x" } })),
    ).toBeNull();
    expect(
      parseModelDirectoriesSnapshot(
        snapshot({ active: active({ fileCount: -1 }) }),
      ),
    ).toBeNull();
  });

  it("schemaVersion 1（旧网关）：降级为 active=null，不崩", () => {
    expect(
      parseModelDirectoriesSnapshot({
        schemaVersion: 1,
        saved: [],
        defaults: [],
        detected: [],
      }),
    ).toEqual({ schemaVersion: 1, active: null });
  });

  it("未知 schemaVersion 拒绝", () => {
    expect(parseModelDirectoriesSnapshot(snapshot({ schemaVersion: 3 }))).toBeNull();
    expect(parseModelDirectoriesSnapshot("nope")).toBeNull();
  });

  it("兼容旧快照多出来的 saved/defaults/detected 键（新 UI 不用）", () => {
    const parsed = parseModelDirectoriesSnapshot(
      snapshot({ saved: [], defaults: [], detected: [] }),
    );
    expect(parsed?.active?.displayName).toBe("Models（M 盘）");
  });
});

describe("来源与摘要", () => {
  it("三种来源码都有人话", () => {
    expect(MODEL_ACTIVE_SOURCES).toEqual(["user", "default", "invalid-fallback"]);
    for (const source of MODEL_ACTIVE_SOURCES) {
      expect(modelActiveSourceLabel(source)).toBe(MODEL_ACTIVE_SOURCE_LABELS[source]);
    }
  });

  it("存在的根：报文件数与类别数", () => {
    expect(modelActiveSummary(active())).toBe("检出 3 个模型文件（2 类）");
  });

  it("存在但空：明说没有检出", () => {
    expect(modelActiveSummary(active({ fileCount: 0, categoryCount: 0 }))).toBe(
      MODEL_DIRECTORY_NO_MODELS,
    );
  });

  it("目录不存在：先说不可用（不拿 0 个文件冒充空目录）", () => {
    expect(modelActiveSummary(active({ exists: false }))).toBe(
      MODEL_DIRECTORY_ACTIVE_MISSING,
    );
  });

  it("产品默认根首启未建：说自动创建，不说盘未连接", () => {
    expect(
      modelActiveSummary(active({ source: "default", exists: false })),
    ).toBe(MODEL_DIRECTORY_DEFAULT_MISSING);
  });

  it("配置无效已回退：给警告文案", () => {
    expect(
      modelActiveSummary(active({ source: "invalid-fallback", exists: false })),
    ).toBe(MODEL_DIRECTORY_INVALID_FALLBACK_WARNING);
  });
});

describe("提示文案", () => {
  it("对齐提示码有且只有一次的人话；未知码不编造", () => {
    expect(modelDirectoryNoticeText(MODEL_DIRECTORY_NOTICE_ALIGNED)).toContain(
      "对齐一次",
    );
    expect(modelDirectoryNoticeText("mystery")).toBeNull();
    expect(modelDirectoryNoticeText(null)).toBeNull();
  });

  it("切换成功提示带目录友好名并明确要重启应用", () => {
    expect(modelDirectorySwitchedHint("Models（M 盘）")).toBe(
      MODEL_DIRECTORY_SWITCHED_HINT.replace("{name}", "Models（M 盘）"),
    );
    expect(modelDirectorySwitchedHint("Models（M 盘）")).toContain("重启应用");
  });

  it("恢复默认提示也明确要重启应用", () => {
    expect(MODEL_DIRECTORY_DEFAULT_HINT).toContain("重启应用");
  });

  it("常驻重启说明同时含「重启」「生效」，不承诺即时热加载", () => {
    expect(MODEL_DIRECTORY_RESTART_NOTE).toContain("重启");
    expect(MODEL_DIRECTORY_RESTART_NOTE).toContain("生效");
    expect(MODEL_DIRECTORY_RESTART_NOTE).not.toMatch(/即时生效|立即生效|马上生效/);
  });

  it("页签名仍是「模型目录」", () => {
    expect(MODEL_DIRECTORY_TAB_LABEL).toBe("模型目录");
  });
});
