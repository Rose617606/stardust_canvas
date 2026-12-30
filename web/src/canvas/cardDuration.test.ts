/** 生成任务卡上「时长」那一格的判据 —— 单元测（2026-10-11 链A·包A9，体验 #3；2026-10-17 切 manifest 名）。
 *
 * 期望值来源（纪律 #2：只来自实读或实跑，不许手算、不许从我方实现反推）：
 *
 * | 期望 | 出处 |
 * |---|---|
 * | 取值集 `4..15`、缺省 `5` | 渲染端打包产物里的 H3 条目（**可搜索片段**：`id: "MiniMax-H3"` ／ `label: "时长"`）：`params.duration` 的 `options` 为 `["4"…"15"]`、`default` 为 `"5"` |
 * | 键 `duration`、落点 `140:133.value` | 盘上真货单 `comfyui-workflows/h3_t2v.manifest.json` 的 `params.duration = {node: "140:133", input: "value"}`（`workflow_library.py` 的 `_resolve_landings`：声明优先） |
 * | 旧键 `140:133.value` | 切 manifest 名前卡上写的键约定名（`_split_landing_key` 的 `<节点id>.<输入名>`）；现在**只读回落、写时清零** |
 * | 工作流现值 `5`、`140:133` 非死端 | `comfyui-workflows/h3_t2v.json`：`"140:133".inputs.value = 5`；`"140:132".inputs["values.a"] = ["140:133", 0]` |
 * | 值必须是**字符串** | `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.read_string_record` 的 `read_string_record`（只收 `isinstance(item, str)`，其余**静默丢**） |
 *
 * 这几条都是"这个模块坏了会红"的判别格：改小取值集、改落点键、把值写成数字、把旧键回落丢掉，下面都当场红。
 */

import { describe, expect, it } from "vitest";
// 盘上的真货单 / 真工作流：`resolveJsonModule` 在编译期读进来，避免测试里引 Node 类型
// （`web/tsconfig.json` 的 `types` 只登记了 vitest/globals 与 jest-dom）。
import manifestJson from "../../../comfyui-workflows/h3_t2v.manifest.json";
import workflowJson from "../../../comfyui-workflows/h3_t2v.json";
import {
  CARD_DURATION_SPECS,
  H3_DURATION_DEFAULT_SECONDS,
  H3_DURATION_LEGACY_PARAM_KEYS,
  H3_DURATION_OPTIONS_SECONDS,
  H3_DURATION_PARAM_KEY,
  nearestDurationOption,
  resolveCardDuration,
  withDurationParam,
} from "./cardDuration";

interface WorkflowNode {
  class_type: string;
  inputs: Record<string, unknown>;
}

type WorkflowApi = Record<string, WorkflowNode>;

interface ManifestParam {
  node?: string;
  input?: string;
  min?: number;
  max?: number;
}

interface WorkflowManifest {
  params: Record<string, ManifestParam>;
}

/** 视频任务卡（`model_id` 就是工作流 id，见 `generationTaskApi.ts` 模块头）。 */
function videoCard(modelId: string, data: Record<string, unknown> = {}) {
  return { id: "n1", type: "video", data: { model_id: modelId, ...data } };
}

describe("取值集与落点（照 H3 档与盘上工作流实读）", () => {
  it("取值集就是 MiniMax-H3 声明的那十二档", () => {
    expect(H3_DURATION_OPTIONS_SECONDS).toEqual([
      "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15",
    ]);
  });

  it("缺省是声明里的 default（5 秒）", () => {
    expect(H3_DURATION_DEFAULT_SECONDS).toBe("5");
  });

  it("键＝manifest 名 `duration`（不再是键约定 `140:133.value`）", () => {
    expect(H3_DURATION_PARAM_KEY).toBe("duration");
  });

  it("旧键只有一个：`140:133.value`（切名之前卡上写的键约定）", () => {
    expect(H3_DURATION_LEGACY_PARAM_KEYS).toEqual(["140:133.value"]);
  });

  it("表里的 h3_t2v 条目把旧键带在身上（写入时清键的唯一来源）", () => {
    expect(CARD_DURATION_SPECS.h3_t2v.legacyParamKeys).toEqual(["140:133.value"]);
  });
});

describe("货单与工作流对齐（键、落点、非死端；盘上真文件）", () => {
  const manifest = manifestJson as unknown as WorkflowManifest;
  const workflow = workflowJson as unknown as WorkflowApi;

  it("manifest 的 `duration` 落在 `140:133` 的 `value`", () => {
    expect(manifest.params[H3_DURATION_PARAM_KEY]).toMatchObject({
      node: "140:133",
      input: "value",
    });
  });

  it("工作流现值是 5（卡面缺省与盘上那一格一致）", () => {
    expect(workflow["140:133"].inputs.value).toBe(5);
  });

  it("`140:133` 非死端：它是 `140:132` 的 `values.a` 的来源", () => {
    expect(workflow["140:132"].inputs["values.a"]).toEqual(["140:133", 0]);
  });

  it("★ manifest 的 `duration` 不写 `min` / `max`（卡链传字符串，比较会抛 TypeError）", () => {
    expect(manifest.params[H3_DURATION_PARAM_KEY].min).toBeUndefined();
    expect(manifest.params[H3_DURATION_PARAM_KEY].max).toBeUndefined();
  });
});

describe("resolveCardDuration：哪张卡有时长这一格", () => {
  it("h3_t2v 的视频任务卡：ready，没写过就用缺省 5", () => {
    expect(resolveCardDuration(videoCard("h3_t2v"))).toEqual({
      state: "ready",
      paramKey: H3_DURATION_PARAM_KEY,
      legacyParamKeys: H3_DURATION_LEGACY_PARAM_KEYS,
      options: H3_DURATION_OPTIONS_SECONDS,
      seconds: "5",
    });
  });

  it("卡上已经写过合法值 ⇒ 用它（不改写用户的选择）", () => {
    const resolved = resolveCardDuration(
      videoCard("h3_t2v", { params: { [H3_DURATION_PARAM_KEY]: "10" } }),
    );
    expect(resolved.state === "ready" && resolved.seconds).toBe("10");
  });

  it("★ 只有旧键 ⇒ 读时回落旧值（10，不是缺省 5）", () => {
    const resolved = resolveCardDuration(
      videoCard("h3_t2v", { params: { "140:133.value": "10" } }),
    );
    expect(resolved.state === "ready" && resolved.seconds).toBe("10");
  });

  it("★ 两键都有 ⇒ 新键优先", () => {
    const resolved = resolveCardDuration(
      videoCard("h3_t2v", {
        params: { [H3_DURATION_PARAM_KEY]: "10", "140:133.value": "12" },
      }),
    );
    expect(resolved.state === "ready" && resolved.seconds).toBe("10");
  });

  it("★ 新键是坏值 ⇒ 回缺省，不回落旧键（否则坏新值会复活旧值）", () => {
    const resolved = resolveCardDuration(
      videoCard("h3_t2v", {
        params: { [H3_DURATION_PARAM_KEY]: "99", "140:133.value": "10" },
      }),
    );
    expect(resolved.state === "ready" && resolved.seconds).toBe("5");
  });

  it("卡上那一格是坏值（不在取值集里）⇒ 回缺省，不把坏值带去执行口", () => {
    const resolved = resolveCardDuration(
      videoCard("h3_t2v", { params: { [H3_DURATION_PARAM_KEY]: "99" } }),
    );
    expect(resolved.state === "ready" && resolved.seconds).toBe("5");
  });

  it("卡上那一格不是字符串（数字 / null）⇒ 同样回缺省（执行口只认字符串）", () => {
    for (const bad of [10, null, ["10"], { seconds: 10 }]) {
      const resolved = resolveCardDuration(
        videoCard("h3_t2v", { params: { [H3_DURATION_PARAM_KEY]: bad } }),
      );
      expect(resolved.state === "ready" && resolved.seconds).toBe("5");
    }
  });

  it("params 不是对象（数组 / 字符串）⇒ 当没写过，回缺省", () => {
    for (const bad of [[], "x", 7]) {
      const resolved = resolveCardDuration(videoCard("h3_t2v", { params: bad }));
      expect(resolved.state === "ready" && resolved.seconds).toBe("5");
    }
  });

  it("别的视频工作流 ⇒ 不是这一格（落点键只对 h3_t2v 成立，不猜）", () => {
    expect(resolveCardDuration(videoCard("some_other_video"))).toEqual({
      state: "not-a-duration-card",
    });
  });

  it("图片 / 音频卡 ⇒ 不是这一格", () => {
    for (const type of ["image", "audio", "file", "text", "placeholder"]) {
      expect(
        resolveCardDuration({ id: "n1", type, data: { model_id: "h3_t2v" } }),
      ).toEqual({ state: "not-a-duration-card" });
    }
  });

  it("没有 model_id 的媒体卡（产品卡）⇒ 不是这一格", () => {
    expect(resolveCardDuration({ id: "n1", type: "video", data: { path: "a.mp4" } })).toEqual({
      state: "not-a-duration-card",
    });
  });

  it("model_id 全空白 / 非字符串 ⇒ 不是这一格（与建卡那把尺子同款：全空白不算有值）", () => {
    for (const bad of ["   ", 7, null, undefined]) {
      expect(
        resolveCardDuration({ id: "n1", type: "video", data: { model_id: bad } }),
      ).toEqual({ state: "not-a-duration-card" });
    }
  });

  it("data 整个缺席 ⇒ 不是这一格（不炸）", () => {
    expect(resolveCardDuration({ id: "n1", type: "video", data: undefined })).toEqual({
      state: "not-a-duration-card",
    });
  });
});

describe("withDurationParam：写回卡上 data.params", () => {
  it("值写成**字符串**（执行口 read_string_record 只收字符串）", () => {
    expect(
      withDurationParam(undefined, H3_DURATION_PARAM_KEY, "10", H3_DURATION_LEGACY_PARAM_KEYS),
    ).toEqual({
      [H3_DURATION_PARAM_KEY]: "10",
    });
  });

  it("是**合并**不是覆盖：卡上原有的别的参数一个不丢", () => {
    const existing = { "140:131.prompt": "留着我", [H3_DURATION_PARAM_KEY]: "5" };
    expect(
      withDurationParam(existing, H3_DURATION_PARAM_KEY, "12", H3_DURATION_LEGACY_PARAM_KEYS),
    ).toEqual({
      "140:131.prompt": "留着我",
      [H3_DURATION_PARAM_KEY]: "12",
    });
  });

  it("原 params 不是对象 ⇒ 从空表起（不把坏形状带下去）", () => {
    for (const bad of [["a"], "x", 7, null]) {
      expect(
        withDurationParam(bad, H3_DURATION_PARAM_KEY, "6", H3_DURATION_LEGACY_PARAM_KEYS),
      ).toEqual({
        [H3_DURATION_PARAM_KEY]: "6",
      });
    }
  });

  it("原 params 里的坏值照原样留着（本函数只负责这一格，不替别人清账）", () => {
    expect(
      withDurationParam({ other: 42 }, H3_DURATION_PARAM_KEY, "6", H3_DURATION_LEGACY_PARAM_KEYS),
    ).toEqual({
      other: 42,
      [H3_DURATION_PARAM_KEY]: "6",
    });
  });

  it("★ 写新键时删旧键（同一落点两个键，后写的静默赢）", () => {
    expect(
      withDurationParam(
        { "140:131.prompt": "留着我", "140:133.value": "10" },
        H3_DURATION_PARAM_KEY,
        "12",
        H3_DURATION_LEGACY_PARAM_KEYS,
      ),
    ).toEqual({
      "140:131.prompt": "留着我",
      [H3_DURATION_PARAM_KEY]: "12",
    });
  });
});

describe("nearestDurationOption：滑杆落点吸附（nearestDuration 的语义）", () => {
  it("落在两档中间 ⇒ 取最近", () => {
    expect(nearestDurationOption(6.4, H3_DURATION_OPTIONS_SECONDS)).toBe("6");
    expect(nearestDurationOption(6.6, H3_DURATION_OPTIONS_SECONDS)).toBe("7");
  });

  it("超出两端 ⇒ 夹到端点", () => {
    expect(nearestDurationOption(0, H3_DURATION_OPTIONS_SECONDS)).toBe("4");
    expect(nearestDurationOption(99, H3_DURATION_OPTIONS_SECONDS)).toBe("15");
  });

  it("非有限数 ⇒ 回 null（调用方按「没给」办，不许编一个档）", () => {
    for (const bad of [Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
      expect(nearestDurationOption(bad, H3_DURATION_OPTIONS_SECONDS)).toBeNull();
    }
  });
});
