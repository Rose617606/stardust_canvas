/** P-461-B 边界哨兵：白名单不新增、组件无公式/无 per-参数代码、界面/请求无内部 id。
 *
 * 这些是「通用参数面」的**结构性**判据（不是某一次点击的行为）：
 * - `CARD_PARAM_SPECS` 一条不加、不删（H3 绝不进白名单；megapixels 不属于旧表）；
 * - 组件源码里**没有分辨率公式、没有写死 multiple=32、没有具体参数名**——
 *   新增参数只改 schema，不改界面；
 * - schema 视图与解析结果不出现 `node`/`input`/`class_type`/`115.`/`140:`。
 */

import { describe, expect, it } from "vitest";
import paramSchemaViewsJson from "../../../tests/fixtures/param_schema_views.json";
import { CARD_PARAM_SPECS, resolveCardParams } from "./cardParams";
import { readParamSchema, type ParamSchemaView } from "./paramSchema";

interface NodeFileSystem {
  readFileSync(path: string, encoding: "utf8"): string;
}

interface NodeProcessLike {
  getBuiltinModule?: (name: string) => unknown;
}

/** Vitest 把 `import.meta.url` 改写成 Vite 的 `http://…/@fs/<盘符>/…`；两种都要落回本地路径。 */
function localPathFromModuleUrl(url: URL): string | null {
  const rawPath =
    url.protocol === "file:"
      ? url.pathname
      : url.pathname.startsWith("/@fs/")
        ? url.pathname.slice("/@fs/".length)
        : null;
  if (rawPath === null) return null;
  return decodeURIComponent(rawPath).replace(/^\/([A-Za-z]:)/, "$1");
}

function readSource(relativePath: string): string {
  const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
  const fileSystem = nodeProcess?.getBuiltinModule?.("fs") as NodeFileSystem | undefined;
  if (fileSystem === undefined) throw new Error("拿不到 fs 内置模块，无法做源码边界断言");
  const url = new URL(relativePath, import.meta.url);
  const path = localPathFromModuleUrl(url);
  if (path === null) throw new Error(`无法把模块 URL 落回本地路径：${url.href}`);
  return fileSystem.readFileSync(path, "utf8");
}

const fixture = paramSchemaViewsJson as unknown as {
  localH3T2V: Record<string, unknown>;
  cloudMiniMaxH3Max: Record<string, unknown>;
};

function parsed(raw: Record<string, unknown>): ParamSchemaView {
  const view = readParamSchema(raw);
  if (view === null) throw new Error("夹具 schema 应当可解析");
  return view;
}

function recursiveKeys(value: unknown): string[] {
  if (Array.isArray(value)) return value.flatMap(recursiveKeys);
  if (typeof value !== "object" || value === null) return [];
  return Object.entries(value as Record<string, unknown>).flatMap(([key, child]) => [
    key,
    ...recursiveKeys(child),
  ]);
}

describe("白名单：一条不加、不删（H3 绝不进 CARD_PARAM_SPECS）", () => {
  it("★ H3 两条的 spec 里没有 megapixels（新参数只走 schema；flux3 的旧条目不动）", () => {
    for (const modelId of ["h3_t2v", "h3_r2v"]) {
      expect(
        (CARD_PARAM_SPECS[modelId] ?? []).map((spec) => spec.paramKey),
        modelId,
      ).not.toContain("megapixels");
    }
    // e1 实读的 10 个 model_id（本段一条不加、不删）。
    expect(Object.keys(CARD_PARAM_SPECS)).toHaveLength(10);
  });

  it("★ h3_t2v / h3_r2v 的旧条目保持冻结（aspect_ratio ＋ seed）", () => {
    expect((CARD_PARAM_SPECS.h3_t2v ?? []).map((spec) => spec.paramKey)).toEqual([
      "aspect_ratio",
      "seed",
    ]);
    expect((CARD_PARAM_SPECS.h3_r2v ?? []).map((spec) => spec.paramKey)).toEqual([
      "aspect_ratio",
      "seed",
    ]);
  });

  it("schema 路径不依赖白名单：移除 h3_t2v 后仍能解析出三格", () => {
    const record = CARD_PARAM_SPECS as unknown as Record<string, unknown>;
    const saved = record.h3_t2v;
    try {
      delete record.h3_t2v;
      const resolved = resolveCardParams(
        { id: "n1", type: "video", data: { model_id: "h3_t2v", prompt: "x" } },
        { mediaType: "video", paramSchema: parsed(fixture.localH3T2V) },
      );
      expect(resolved.state).toBe("ready");
      if (resolved.state !== "ready") return;
      expect(resolved.params.map((param) => param.paramKey)).toEqual([
        "aspect_ratio",
        "megapixels",
        "seed",
      ]);
    } finally {
      record.h3_t2v = saved;
    }
  });
});

describe("组件无公式、无 per-参数代码（新参数零 UI 改动）", () => {
  const source = readSource("./CardParamsControl.tsx");

  it("★ 组件源码没有分辨率公式 / 写死 multiple=32", () => {
    expect(source).not.toMatch(/Math\.sqrt/);
    expect(source).not.toMatch(/1024\s*\*\s*1024/);
    expect(source).not.toMatch(/multiple\s*(?:={2,3}|:)\s*32/);
  });

  it("★ 组件源码不点名任何具体参数（megapixels / aspect_ratio 都不出现）", () => {
    expect(source).not.toContain("megapixels");
    expect(source).not.toContain("aspect_ratio");
    expect(source).not.toContain("verifiedMax === 0.4");
  });

  it("派生公式只在 cardParams.ts（同一份源码里能找到 Math.sqrt）", () => {
    const cardParamsSource = readSource("./cardParams.ts");
    expect(cardParamsSource).toMatch(/Math\.sqrt/);
  });
});

describe("界面/视图/请求不见 ComfyUI 内部形状", () => {
  it("★ 两个真夹具递归扫描：没有 node/input/spots/index/class_type/inputs", () => {
    for (const raw of [fixture.localH3T2V, fixture.cloudMiniMaxH3Max]) {
      const keys = recursiveKeys(raw);
      for (const forbidden of ["node", "input", "spots", "index", "class_type", "inputs"]) {
        expect(keys, `${forbidden} 出现在视图里`).not.toContain(forbidden);
      }
    }
  });

  it("★ 解析后的参数文本（键/标签/值/摘要）没有 `115.` / `140:` / class_type", () => {
    const resolved = resolveCardParams(
      {
        id: "n1",
        type: "video",
        data: {
          model_id: "h3_t2v",
          prompt: "x",
          params: { "115.aspect_ratio": "1:1 (Square)" },
        },
      },
      { mediaType: "video", paramSchema: parsed(fixture.localH3T2V) },
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    const text = JSON.stringify({
      summary: resolved.summary,
      params: resolved.params.map((param) => ({
        key: param.paramKey,
        label: param.label,
        value: param.value,
        hint: param.hint ?? "",
        summary: param.summary,
      })),
    });
    expect(text).not.toMatch(/115\.|140:|class_type|"inputs"/);
  });

  it("新参数零 UI：合成 schema 多一格 number ⇒ resolve 自动出现（组件按 control 分派）", () => {
    const raw = JSON.parse(JSON.stringify(fixture.localH3T2V)) as Record<string, unknown>;
    (raw.params as Record<string, Record<string, unknown>>).new_knob = {
      label: "新旋钮",
      control: "number",
      default: 0.5,
      min: 0,
      max: 1,
      step: 0.05,
      integer: false,
      options: null,
      group: "basic",
      order: 99,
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
    const resolved = resolveCardParams(
      { id: "n1", type: "video", data: { model_id: "h3_t2v", prompt: "x" } },
      { mediaType: "video", paramSchema: parsed(raw) },
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(resolved.params.map((param) => param.paramKey)).toContain("new_knob");
  });
});
