/** 产品层参数 schema 的**客户端解析**（P-461-B C5，2026-11-07）。
 *
 * 契约来源（逐条回源）：
 * - 后端视图形状与 21 键：`<repo>/src/canvas/param_schema.py`
 *   （`PARAM_VIEW_KEYS`、`_param_view`、`validate_param_schema_view`）；
 * - 两个真实块：`<repo>/tests/fixtures/param_schema_views.json`
 *   （`localH3T2V` / `cloudMiniMaxH3Max`）——本文件**直接读这份**，不手抄字段；
 * - 客户端口径：宽松解析（校验必需字段＋类型、未知非绑定键放行、绑定键拒收、
 *   `version !== 1` 降级），**不按“恰好 21 键”做门**。
 */

import { describe, expect, it } from "vitest";
import viewsFixture from "../../../tests/fixtures/param_schema_views.json";
import {
  PARAM_SCHEMA_VERSION,
  readParamSchema,
  schemaParamIsVisible,
  stripSchemaBindingKeys,
  type ParamSchemaView,
} from "./paramSchema";

const fixture = viewsFixture as unknown as {
  localH3T2V: Record<string, unknown>;
  cloudMiniMaxH3Max: Record<string, unknown>;
};

function parsed(raw: Record<string, unknown>): ParamSchemaView {
  const view = readParamSchema(raw);
  if (view === null) throw new Error("期望可解析，实际被拒");
  return view;
}

/** 深拷一份 fixture（逐用例改一格，不动共享对象）。 */
function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

describe("readParamSchema：真实夹具（H3 本地 / 云端薄适配器）", () => {
  it("本地 H3 三格按 order 有序；megapixels 各字段取值符合清单", () => {
    const view = parsed(clone(fixture.localH3T2V) as Record<string, unknown>);
    expect(view.version).toBe(PARAM_SCHEMA_VERSION);
    expect(view.source).toBe("manifest:h3_t2v");
    expect(Object.keys(view.params)).toEqual(["aspect_ratio", "megapixels", "seed"]);

    const megapixels = view.params.megapixels;
    expect(megapixels.label).toBe("清晰度（MP）");
    expect(megapixels.control).toBe("number");
    expect(megapixels.default).toBe(0.4);
    expect(megapixels.min).toBe(0.1);
    expect(megapixels.max).toBe(16);
    expect(megapixels.step).toBe(0.1);
    expect(megapixels.integer).toBe(false);
    expect(megapixels.verifiedMax).toBe(0.4);
    expect(megapixels.unverifiedHint).toBe("未验证：可能显存不足/更慢");
    expect(megapixels.display).toEqual({
      kind: "resolution",
      aspectRatioParam: "aspect_ratio",
      multiple: 32,
    });

    const seed = view.params.seed;
    expect(seed.control).toBe("seed");
    expect(seed.default).toBe("0");
    expect(seed.randomizePerRun).toBe(true);
  });

  it("云端薄适配器同一形状：enum 选项与 visibleWhen 都能读", () => {
    const view = parsed(clone(fixture.cloudMiniMaxH3Max) as Record<string, unknown>);
    expect(view.source).toBe("cloud:MiniMax-H3-Max");
    expect(view.params.aspect_ratio.visibleWhen).toEqual({
      param: "image_mode",
      notEquals: "first-last-frame",
    });
    expect(view.params.image_mode.options?.map((option) => option.value)).toEqual([
      "reference",
      "first-last-frame",
      "text-to-video",
    ]);
    expect(view.params.duration.options).toHaveLength(11);
  });

  it("`version !== 1`（2 / 字符串 / 布尔 / 缺键）⇒ 整份降级为 null", () => {
    for (const version of [2, "1", true, undefined]) {
      const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
      if (version === undefined) delete raw.version;
      else raw.version = version;
      expect(readParamSchema(raw), `version=${String(version)}`).toBeNull();
    }
  });

  it("不是对象 / 缺 params / params 非对象 ⇒ null（不抛）", () => {
    for (const raw of [null, undefined, "x", 7, [], {}, { version: 1, source: "s" }]) {
      expect(readParamSchema(raw)).toBeNull();
    }
    const badParams = clone(fixture.localH3T2V) as Record<string, unknown>;
    badParams.params = [];
    expect(readParamSchema(badParams)).toBeNull();
  });

  it("required 字段缺/坏 ⇒ null（label / control / default）", () => {
    for (const key of ["label", "control", "default"]) {
      const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
      const params = raw.params as Record<string, Record<string, unknown>>;
      delete params.megapixels[key];
      expect(readParamSchema(raw), `缺 ${key}`).toBeNull();
    }
    const badLabel = clone(fixture.localH3T2V) as Record<string, unknown>;
    (badLabel.params as Record<string, Record<string, unknown>>).megapixels.label = "";
    expect(readParamSchema(badLabel)).toBeNull();
  });

  it("★ 绑定键拒收：node / input / spots / index / class_type / inputs（任意层级）", () => {
    for (const key of ["node", "input", "spots", "index", "class_type", "inputs"]) {
      const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
      const params = raw.params as Record<string, Record<string, unknown>>;
      params.megapixels[key] = "115";
      expect(readParamSchema(raw), `参数级 ${key}`).toBeNull();

      const topLevel = clone(fixture.localH3T2V) as Record<string, unknown>;
      topLevel[key] = "115";
      expect(readParamSchema(topLevel), `信封级 ${key}`).toBeNull();
    }
  });

  it("★ 未知非绑定键放行（不得硬编码恰好 21 键做门）", () => {
    const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
    raw.futureEnvelopeKey = { anything: true };
    const params = raw.params as Record<string, Record<string, unknown>>;
    params.megapixels.futureParamKey = "以后加的字段";
    const view = readParamSchema(raw);
    expect(view).not.toBeNull();
    expect(view?.params.megapixels.label).toBe("清晰度（MP）");
  });

  it("number/seed 的范围与缺省自洽；坏表 ⇒ null", () => {
    const cases: Array<(param: Record<string, unknown>) => void> = [
      (param) => {
        param.min = 16;
        param.max = 0.1;
      },
      (param) => {
        param.step = 0;
      },
      (param) => {
        param.step = -0.1;
      },
      (param) => {
        param.default = 0; // 低于 min 0.1
      },
      (param) => {
        param.default = "0.4"; // number 的缺省必须是数字
      },
      (param) => {
        param.min = "0.1";
      },
    ];
    for (const mutate of cases) {
      const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
      const params = raw.params as Record<string, Record<string, unknown>>;
      mutate(params.megapixels);
      expect(readParamSchema(raw)).toBeNull();
    }
  });

  it("seed 的 default 必须是十进制整数字符串（视图边界）", () => {
    const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
    const params = raw.params as Record<string, Record<string, unknown>>;
    params.seed.default = 0;
    expect(readParamSchema(raw)).toBeNull();
    params.seed.default = "00";
    expect(readParamSchema(raw)).not.toBeNull();
    params.seed.default = "-1";
    expect(readParamSchema(raw)).toBeNull();
  });

  it("enum 的 options 必须非空且 default 在可选档里", () => {
    const missing = clone(fixture.localH3T2V) as Record<string, unknown>;
    (missing.params as Record<string, Record<string, unknown>>).aspect_ratio.options = null;
    expect(readParamSchema(missing)).toBeNull();

    const badDefault = clone(fixture.localH3T2V) as Record<string, unknown>;
    (badDefault.params as Record<string, Record<string, unknown>>).aspect_ratio.default = "1:2";
    expect(readParamSchema(badDefault)).toBeNull();
  });

  it("visibleWhen 形状与引用：只认 {param, equals|notEquals}，引用必须在视图里", () => {
    const badOperator = clone(fixture.cloudMiniMaxH3Max) as Record<string, unknown>;
    const badParam = (badOperator.params as Record<string, Record<string, unknown>>).aspect_ratio;
    badParam.visibleWhen = { param: "image_mode", greaterThan: "x" };
    expect(readParamSchema(badOperator)).toBeNull();

    const missingTarget = clone(fixture.cloudMiniMaxH3Max) as Record<string, unknown>;
    (missingTarget.params as Record<string, Record<string, unknown>>).aspect_ratio.visibleWhen = {
      param: "absent",
      equals: "x",
    };
    expect(readParamSchema(missingTarget)).toBeNull();
  });

  it("display 只认 resolution 三键；引用目标必须存在且是 enum", () => {
    const badMultiple = clone(fixture.localH3T2V) as Record<string, unknown>;
    const megapixels = (badMultiple.params as Record<string, Record<string, unknown>>).megapixels;
    megapixels.display = { kind: "resolution", aspectRatioParam: "aspect_ratio", multiple: 0 };
    expect(readParamSchema(badMultiple)).toBeNull();

    const missingTarget = clone(fixture.localH3T2V) as Record<string, unknown>;
    (missingTarget.params as Record<string, Record<string, unknown>>).megapixels.display = {
      kind: "resolution",
      aspectRatioParam: "absent",
      multiple: 32,
    };
    expect(readParamSchema(missingTarget)).toBeNull();

    const nonEnumTarget = clone(fixture.localH3T2V) as Record<string, unknown>;
    (nonEnumTarget.params as Record<string, Record<string, unknown>>).megapixels.display = {
      kind: "resolution",
      aspectRatioParam: "seed",
      multiple: 32,
    };
    expect(readParamSchema(nonEnumTarget)).toBeNull();
  });

  it("未知 control 放行（只读渲染由消费方负责，不在解析层造假控件）", () => {
    const raw = clone(fixture.localH3T2V) as Record<string, unknown>;
    const params = raw.params as Record<string, Record<string, unknown>>;
    params.mystery = {
      label: "神秘控件",
      control: "slider",
      default: "whatever",
      group: "basic",
      order: 40,
      advanced: false,
      unit: "",
      help: "",
      required: false,
      visibleWhen: null,
      verifiedMax: null,
      unverifiedHint: null,
      display: null,
      randomizePerRun: false,
      mediaKind: null,
      maxItems: null,
    };
    const view = readParamSchema(raw);
    expect(view).not.toBeNull();
    expect(view?.params.mystery.control).toBe("slider");
  });
});

describe("schemaParamIsVisible：visibleWhen 只隐藏（不参与提交）", () => {
  const view = parsed(clone(fixture.cloudMiniMaxH3Max) as Record<string, unknown>);

  it("notEquals：值不等于操作数 ⇒ 可见", () => {
    const param = view.params.aspect_ratio;
    expect(schemaParamIsVisible(param, new Map([["image_mode", "reference"]]))).toBe(true);
    expect(
      schemaParamIsVisible(param, new Map([["image_mode", "first-last-frame"]])),
    ).toBe(false);
  });

  it("equals：数值/布尔操作数按字符串归一比较", () => {
    const equalsNumber = {
      ...view.params.aspect_ratio,
      visibleWhen: { param: "image_mode", equals: 3 },
    };
    expect(schemaParamIsVisible(equalsNumber, new Map([["image_mode", "3"]]))).toBe(true);
    expect(schemaParamIsVisible(equalsNumber, new Map([["image_mode", "4"]]))).toBe(false);

    const equalsBool = {
      ...view.params.aspect_ratio,
      visibleWhen: { param: "image_mode", equals: true },
    };
    expect(schemaParamIsVisible(equalsBool, new Map([["image_mode", "true"]]))).toBe(true);
  });

  it("被引用参数没有值时：equals 不成立、notEquals 成立", () => {
    const param = view.params.aspect_ratio;
    expect(schemaParamIsVisible(param, new Map())).toBe(true);
    const equals = { ...param, visibleWhen: { param: "image_mode", equals: "x" } };
    expect(schemaParamIsVisible(equals, new Map())).toBe(false);
  });
});

describe("stripSchemaBindingKeys：旧原始键不注入请求（最小安全机制）", () => {
  const schema = parsed(clone(fixture.localH3T2V) as Record<string, unknown>);

  it("★ 走点号拼写、后缀是 schema 逻辑名 ⇒ 删（115.aspect_ratio / 140:129.noise_seed）", () => {
    const params = {
      "115.aspect_ratio": "1:1 (Square)",
      "140:129.noise_seed": "42",
      aspect_ratio: "9:16 (Portrait Widescreen)",
      megapixels: "0.92",
    };
    expect(stripSchemaBindingKeys(params, schema)).toEqual({
      aspect_ratio: "9:16 (Portrait Widescreen)",
      megapixels: "0.92",
    });
  });

  it("非数字节点名、后缀又不是 schema 逻辑名 ⇒ 保留（别的卡自己的旧键不误伤）", () => {
    const params = { "flashvsr_ksampler.width": "576", width: "576" };
    expect(stripSchemaBindingKeys(params, schema)).toBe(params);
  });

  it("★ 后缀不命中 schema 的旧键保留（`140:133.value`＝duration 旧键，不能误伤）", () => {
    const params = { "140:133.value": "10" };
    expect(stripSchemaBindingKeys(params, schema)).toBe(params);
  });

  it("★ 三键同卡：只剥 schema 覆盖的两枚，duration 旧键原样保留", () => {
    const params = {
      "115.aspect_ratio": "1:1 (Square)",
      "140:129.noise_seed": "42",
      "140:133.value": "10",
    };
    expect(stripSchemaBindingKeys(params, schema)).toEqual({ "140:133.value": "10" });
  });

  it("画布自己的键（source_node_id / replace_node_id / filename）原样保留", () => {
    const params = {
      source_node_id: "n1",
      replace_node_id: "n2",
      filename: "a.png",
    };
    expect(stripSchemaBindingKeys(params, schema)).toBe(params);
  });

  it("没有 schema / 没有 params ⇒ 原样返回", () => {
    const params = { "115.aspect_ratio": "1:1 (Square)" };
    expect(stripSchemaBindingKeys(params, null)).toBe(params);
    expect(stripSchemaBindingKeys(undefined, schema)).toBeUndefined();
    expect(stripSchemaBindingKeys(null, schema)).toBeNull();
  });

  it("不改原对象（请求体归一不回头改卡上数据）", () => {
    const params = { "115.aspect_ratio": "1:1 (Square)", aspect_ratio: "16:9 (Widescreen)" };
    const next = stripSchemaBindingKeys(params, schema);
    expect(next).not.toBe(params);
    expect(params["115.aspect_ratio"]).toBe("1:1 (Square)");
  });
});
