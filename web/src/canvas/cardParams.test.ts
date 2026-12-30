/** 卡上「参数 chip」的判据 —— 第一笔：`h3_t2v` 的宽高比（2026-10-17）。
 *
 * 规格来自协调者对齐单（参数 chip ＋ 卡内弹层 ＋ 六条策展参数）：
 * - 键用 **manifest 名**（本笔 `aspect_ratio`），不再写键约定 `115.aspect_ratio`；
 * - 值一律字符串；布尔/数组不上卡；
 * - manifest 只补 `h3_t2v.aspect_ratio` 一条，落点 `115.aspect_ratio`，后端零代码。
 *
 * 期望值来源（纪律 #2：只来自实读，不从实现反推）：
 *
 * | 期望 | 出处 |
 * |---|---|
 * | 键 `aspect_ratio`、落点 `115.aspect_ratio` | 本轮货单 `comfyui-workflows/h3_t2v.manifest.json`（本笔新增） |
 * | 取值集 8 档与缺省 `16:9 (Widescreen)` | `.stardust/object_info.json` 的 `ResolutionSelector.input.required.aspect_ratio`（`options` 8 档、`default: "1:1 (Square)"`）；**卡面缺省取工作流现值** `h3_t2v.json` 的 `115.inputs.aspect_ratio`，不是节点类缺省 |
 * | 非死端：`115` 的输出被 `140:131` 的 `width` / `height` 消费 | `h3_t2v.json`：`140:131.inputs.width = ["115", 0]`、`height = ["115", 1]` |
 * | summary 用 `｜`、不用中点串 | 协调者对齐单「chip summary 用 `5s ｜ 16:9` 这类」＋ MASTER 反默认自检 |
 * | 空串不写 | 协调者对齐单暗雷 #3 |
 * | 双键清零 | 协调者对齐单暗雷 #2（manifest 名与键约定同落点时，后写的静默赢） |
 */

import { describe, expect, it } from "vitest";
// 盘上的真货单 / 真工作流：`resolveJsonModule` 在编译期读进来，避免测试里引 Node 类型
// （`web/tsconfig.json` 的 `types` 只登记了 vitest/globals 与 jest-dom）。
import manifestJson from "../../../comfyui-workflows/h3_t2v.manifest.json";
import workflowJson from "../../../comfyui-workflows/h3_t2v.json";
import qwenManifestJson from "../../../comfyui-workflows/qwen_image_layered.manifest.json";
import qwenWorkflowJson from "../../../comfyui-workflows/qwen_image_layered.json";
import flashvsrManifestJson from "../../../comfyui-workflows/flashvsr_upscale.manifest.json";
import flashvsrWorkflowJson from "../../../comfyui-workflows/flashvsr_upscale.json";
import flux3ManifestJson from "../../../comfyui-workflows/flux3_klein_t2i.manifest.json";
import flux3WorkflowJson from "../../../comfyui-workflows/flux3_klein_t2i.json";
import paramSchemaViewsJson from "../../../tests/fixtures/param_schema_views.json";
import { resolveCardGeneration } from "../generation/cardGeneration";
import { readParamSchema, type ParamSchemaView } from "./paramSchema";
import {
  CARD_PARAM_MEDIA_TYPES,
  CARD_PARAM_SPECS,
  FLASHVSR_UPSCALE_HEIGHT_DEFAULT,
  FLASHVSR_UPSCALE_HEIGHT_LABEL,
  FLASHVSR_UPSCALE_HEIGHT_LEGACY_PARAM_KEYS,
  FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY,
  FLASHVSR_UPSCALE_INPUT_PIXEL_BUDGET,
  FLASHVSR_UPSCALE_NUMBER_BOUNDS,
  FLASHVSR_UPSCALE_OUTPUT_PIXEL_BUDGET,
  FLASHVSR_UPSCALE_SCALE,
  FLASHVSR_UPSCALE_WIDTH_DEFAULT,
  FLASHVSR_UPSCALE_WIDTH_LABEL,
  FLASHVSR_UPSCALE_WIDTH_LEGACY_PARAM_KEYS,
  FLASHVSR_UPSCALE_WIDTH_PARAM_KEY,
  FLUX3_KLEIN_T2I_ASPECT_RATIO_DEFAULT,
  FLUX3_KLEIN_T2I_ASPECT_RATIO_LABEL,
  FLUX3_KLEIN_T2I_ASPECT_RATIO_LEGACY_PARAM_KEYS,
  FLUX3_KLEIN_T2I_ASPECT_RATIO_OPTIONS,
  FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY,
  FLUX3_KLEIN_T2I_MEGAPIXELS_DEFAULT,
  FLUX3_KLEIN_T2I_MEGAPIXELS_LABEL,
  FLUX3_KLEIN_T2I_MEGAPIXELS_LEGACY_PARAM_KEYS,
  FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS,
  FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY,
  H3_ASPECT_RATIO_DEFAULT,
  H3_ASPECT_RATIO_LEGACY_PARAM_KEYS,
  H3_ASPECT_RATIO_OPTIONS,
  H3_ASPECT_RATIO_PARAM_KEY,
  QWEN_IMAGE_LAYERED_LARGEST_SIZE_DEFAULT,
  QWEN_IMAGE_LAYERED_LARGEST_SIZE_LABEL,
  QWEN_IMAGE_LAYERED_LARGEST_SIZE_LEGACY_PARAM_KEYS,
  QWEN_IMAGE_LAYERED_LARGEST_SIZE_PARAM_KEY,
  QWEN_IMAGE_LAYERED_LAYERS_DEFAULT,
  QWEN_IMAGE_LAYERED_LAYERS_LABEL,
  QWEN_IMAGE_LAYERED_LAYERS_LEGACY_PARAM_KEYS,
  QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY,
  QWEN_IMAGE_LAYERED_NUMBER_BOUNDS,
  canonicalNumberParamValue,
  canonicalSchemaNumberParamValue,
  deriveResolutionSize,
  isSelectableParamOption,
  mergeCardParam,
  PARAM_SUMMARY_SEPARATOR,
  resolveCardParams,
  roundHalfToEven,
  type ResolvedCardParam,
  type ResolvedSchemaCardParam,
} from "./cardParams";

interface WorkflowNode {
  class_type: string;
  inputs: Record<string, unknown>;
}

type WorkflowApi = Record<string, WorkflowNode>;

interface ManifestParam {
  node?: string;
  input?: string;
  allowed?: string[];
}

interface WorkflowManifest {
  params: Record<string, ManifestParam>;
}

interface ObjectInfoNode {
  input?: { required?: Record<string, unknown> };
}

interface ObjectInfoFile {
  object_info: Record<string, ObjectInfoNode>;
}

/** 只声明本测试用到的那一格（`@types/node` 不在 `web/tsconfig.json` 的 types 白名单里，
 * 直接 `import "node:fs"` 会让 `tsc` 报 TS2307；Node 22+ 的 `process.getBuiltinModule`
 * 运行时取内置模块，类型由这里最小声明兜住——不用 `any`、也不改 tsconfig）。 */
interface NodeFileSystem {
  readFileSync(path: string, encoding: "utf8"): string;
}

interface NodeProcessLike {
  getBuiltinModule?: (name: string) => unknown;
}

/** Vitest 把 `import.meta.url` 改写成了 Vite 的 `http://…/@fs/<盘符>/…` 形态；
 * `file:` 与 `@fs/` 两种都要能落回本地路径（否则 `readFileSync` 只收 file:// 会抛）。 */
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

/** 作者侧对照读**入库 fixture**（不是本机 `.stardust` 缓存）：
 * `<repo>/tests/fixtures/object_info_h3_resolution.json`。
 *
 * 来源见该文件 `provenance`（`.stardust/object_info.json` 1202 节点快照，
 * `fetched_at=2026-10-09T23:40:45Z`）；`aspect_ratio` 于 2026-11-07 按同一快照补入。
 * **入库件缺失即 fail**——skip 不是 pass（e1 口径）。
 */
function readObjectInfo(): ObjectInfoFile {
  const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
  const fileSystem = nodeProcess?.getBuiltinModule?.("fs") as NodeFileSystem | undefined;
  if (fileSystem === undefined) {
    throw new Error("拿不到 fs 内置模块，无法读取入库 object_info fixture");
  }
  const moduleUrl = new URL(
    "../../../tests/fixtures/object_info_h3_resolution.json",
    import.meta.url,
  );
  const path = localPathFromModuleUrl(moduleUrl);
  if (path === null) {
    throw new Error(`无法把模块 URL 落回本地路径：${moduleUrl.href}`);
  }
  return JSON.parse(fileSystem.readFileSync(path, "utf8")) as ObjectInfoFile;
}

const objectInfo = readObjectInfo();

/** `object_info` 的一格输入：`[类型, 配置]`（缺件 / 坏形状当场抛，别让 undefined 混进断言）。 */
type NodeInputEntry = readonly [string, Record<string, unknown>];

function objectInfoInput(nodeName: string, inputName: string): NodeInputEntry {
  const node = objectInfo.object_info[nodeName];
  if (node === undefined) throw new Error(`object_info 里没有节点 ${nodeName}`);
  const entry = node.input?.required?.[inputName];
  if (
    !Array.isArray(entry) ||
    entry.length !== 2 ||
    typeof entry[0] !== "string" ||
    typeof entry[1] !== "object" ||
    entry[1] === null
  ) {
    throw new Error(`object_info 的 ${nodeName}.${inputName} 不是 [类型, 配置] 形状`);
  }
  // 形状已逐格验过（长度 2、首格字符串、次格对象）——这里只是把 JSON 的宽类型收窄。
  return entry as unknown as NodeInputEntry;
}

/** 视频任务卡（`model_id` 就是工作流 id，见 `generationTaskApi.ts` 模块头）。 */
function videoCard(data: Record<string, unknown> = {}) {
  return { id: "n1", type: "video", data: { model_id: "h3_t2v", prompt: "x", ...data } };
}

/** 图片任务卡（`qwen_image_layered` 的 manifest 声明 `media_type: "image"`）。 */
function imageCard(modelId: string, data: Record<string, unknown> = {}) {
  return { id: "n1", type: "image", data: { model_id: modelId, prompt: "x", ...data } };
}

/** flashvsr 视频任务卡（manifest 声明 `media_type: "video"`）。 */
function flashvsrCard(data: Record<string, unknown> = {}) {
  return {
    id: "n1",
    type: "video",
    data: { model_id: "flashvsr_upscale", prompt: "x", ...data },
  };
}

/** P-319 新增的三类参数：旧用例钉的是**首批策展参数**的长度/顺序/摘要，
 * 先滤掉 seed／steps／cfg 再对照原期望——原行为断言一条不放松（不是改期望值）。 */
const P319_ADDED_PARAM_KEYS: readonly string[] = ["seed", "steps", "cfg"];

function withoutP319AddedParams<T extends { paramKey: string }>(params: readonly T[]): T[] {
  return params.filter((param) => !P319_ADDED_PARAM_KEYS.includes(param.paramKey));
}

describe("货单与工作流对齐（键、落点、非死端、缺省）", () => {
  const manifest = manifestJson as unknown as WorkflowManifest;
  const workflow = workflowJson as unknown as WorkflowApi;

  it("键用 manifest 名 `aspect_ratio`，落点是 `115.aspect_ratio`", () => {
    expect(H3_ASPECT_RATIO_PARAM_KEY).toBe("aspect_ratio");
    expect(manifest.params[H3_ASPECT_RATIO_PARAM_KEY]).toMatchObject({
      node: "115",
      input: "aspect_ratio",
    });
  });

  it("落点存在且是 scalar（字符串）——不是连线数组/对象", () => {
    const value = workflow["115"].inputs[H3_ASPECT_RATIO_PARAM_KEY];
    expect(typeof value).toBe("string");
  });

  it("非死端：`115` 的输出被 MiniMaxH3ImageToVideo 的 width/height 引用", () => {
    expect(workflow["140:131"].inputs.width).toEqual(["115", 0]);
    expect(workflow["140:131"].inputs.height).toEqual(["115", 1]);
  });

  it("卡面缺省＝工作流现值；manifest 的 allowed 与卡面选项逐字一致", () => {
    expect(workflow["115"].inputs[H3_ASPECT_RATIO_PARAM_KEY]).toBe(H3_ASPECT_RATIO_DEFAULT);
    expect(manifest.params[H3_ASPECT_RATIO_PARAM_KEY].allowed).toEqual(
      H3_ASPECT_RATIO_OPTIONS.map((option) => option.value),
    );
  });

  it("chip 摘要分隔符是 `｜`，不是 `·` 中点串（协调者对齐单 + MASTER 反默认自检）", () => {
    expect(PARAM_SUMMARY_SEPARATOR).toBe(" ｜ ");
    expect(PARAM_SUMMARY_SEPARATOR).not.toContain("·");
  });
});

describe("resolveCardParams：哪张卡有参数 chip", () => {
  it("h3_t2v 视频任务卡 ⇒ ready；当前值取缺省（16:9 宽屏），摘要 16:9", () => {
    const resolved = resolveCardParams(videoCard());
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(withoutP319AddedParams(resolved.params)).toHaveLength(1);
    expect(resolved.params[0].paramKey).toBe(H3_ASPECT_RATIO_PARAM_KEY);
    expect(resolved.params[0].value).toBe(H3_ASPECT_RATIO_DEFAULT);
    expect(resolved.summary).toBe("16:9");
    // chip summary 不用中点串（协调者对齐单 + MASTER 反默认自检）。
    expect(resolved.summary).not.toContain("·");
  });

  it("卡上已写过合法值 ⇒ 用它（不改写用户的选择）", () => {
    const resolved = resolveCardParams(
      videoCard({ params: { [H3_ASPECT_RATIO_PARAM_KEY]: "9:16 (Portrait Widescreen)" } }),
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(resolved.params[0].value).toBe("9:16 (Portrait Widescreen)");
    expect(resolved.summary).toBe("9:16");
  });

  it("坏值（不在 allowed / 不是字符串）⇒ 回缺省，不把坏值送去执行口", () => {
    for (const bad of ["1:2", 16 / 9, null, ["16:9 (Widescreen)"], { ratio: "16:9" }]) {
      const resolved = resolveCardParams(
        videoCard({ params: { [H3_ASPECT_RATIO_PARAM_KEY]: bad } }),
      );
      expect(resolved.state).toBe("ready");
      if (resolved.state !== "ready") continue;
      expect(resolved.params[0].value).toBe(H3_ASPECT_RATIO_DEFAULT);
    }
  });

  it("params 不是对象（数组 / 字符串 / 数字）⇒ 当没写过，回缺省", () => {
    for (const bad of [[], "x", 7]) {
      const resolved = resolveCardParams(videoCard({ params: bad }));
      expect(resolved.state).toBe("ready");
      if (resolved.state !== "ready") continue;
      expect(resolved.params[0].value).toBe(H3_ASPECT_RATIO_DEFAULT);
    }
  });

  it("gating：非视频 / 未注册工作流 / 产品卡 / 无 model_id ⇒ not-a-params-card", () => {
    const cases = [
      { id: "n1", type: "image", data: { model_id: "h3_t2v" } },
      { id: "n1", type: "audio", data: { model_id: "h3_t2v" } },
      { id: "n1", type: "file", data: { model_id: "h3_t2v" } },
      { id: "n1", type: "video", data: { model_id: "some_other_video" } },
      { id: "n1", type: "video", data: { path: "a.mp4" } },
      { id: "n1", type: "video", data: { model_id: "   " } },
    ];
    for (const node of cases) {
      expect(resolveCardParams(node)).toEqual({ state: "not-a-params-card" });
    }
  });

  it("★ 不拿 draftParameters 的 value 当卡上值（卡上值只认 data.params）", () => {
    const resolved = resolveCardParams(
      videoCard({
        params: {},
        draft_parameters: [
          {
            node_id: "115",
            parameter: H3_ASPECT_RATIO_PARAM_KEY,
            value: "1:1 (Square)",
          },
        ],
      }),
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(resolved.params[0].value).toBe(H3_ASPECT_RATIO_DEFAULT);
  });

  it("每卡 ≤3（首批策展口径）——本笔只有一条", () => {
    expect(withoutP319AddedParams(CARD_PARAM_SPECS.h3_t2v).length).toBeLessThanOrEqual(3);
    expect(withoutP319AddedParams(CARD_PARAM_SPECS.h3_t2v)).toHaveLength(1);
  });
});

describe("mergeCardParam：写回卡上 data.params", () => {
  it("合并：卡上原有的别的参数一个不丢", () => {
    const next = mergeCardParam(
      { duration: "8", "140:131.prompt": "留着我" },
      H3_ASPECT_RATIO_PARAM_KEY,
      "9:16 (Portrait Widescreen)",
      H3_ASPECT_RATIO_LEGACY_PARAM_KEYS,
    );
    expect(next).toEqual({
      duration: "8",
      "140:131.prompt": "留着我",
      aspect_ratio: "9:16 (Portrait Widescreen)",
    });
  });

  it("★ 双键清零：写 manifest 名时删掉键约定同落点（后写的静默赢）", () => {
    const next = mergeCardParam(
      {
        aspect_ratio: "16:9 (Widescreen)",
        "115.aspect_ratio": "16:9 (Widescreen)",
        duration: "8",
      },
      H3_ASPECT_RATIO_PARAM_KEY,
      "9:16 (Portrait Widescreen)",
      H3_ASPECT_RATIO_LEGACY_PARAM_KEYS,
    );
    expect(next.aspect_ratio).toBe("9:16 (Portrait Widescreen)");
    expect(next).not.toHaveProperty("115.aspect_ratio");
    expect(next.duration).toBe("8");
  });

  it("★ 空串不写：删键，而不是把 \"\" 注入工作流", () => {
    const next = mergeCardParam(
      { aspect_ratio: "16:9 (Widescreen)", duration: "8" },
      H3_ASPECT_RATIO_PARAM_KEY,
      "",
    );
    expect(next).not.toHaveProperty("aspect_ratio");
    expect(next.duration).toBe("8");
  });

  it("params 不是对象（数组 / 字符串 / null）⇒ 从空表合并，不炸", () => {
    for (const bad of [[], "x", null, 7]) {
      expect(
        mergeCardParam(bad, H3_ASPECT_RATIO_PARAM_KEY, "9:16 (Portrait Widescreen)"),
      ).toEqual({ aspect_ratio: "9:16 (Portrait Widescreen)" });
    }
  });
});

// ── qwen_image_layered：layers / largest_size（第二笔）────────────────────
//
// 期望值来源（纪律 #2：只来自实读，不从实现反推）：
// | 期望 | 出处 |
// |---|---|
// | 键 `layers`、落点 `118.layers` | `qwen_image_layered.manifest.json` 的 `params.layers` |
// | 键 `largest_size`、落点 `82.largest_size` | 同货单 `params.largest_size` |
// | 缺省 2 / 640 | `qwen_image_layered.json` 的 `118.inputs.layers`／`82.inputs.largest_size` |
// | 非死端 | `3.inputs.latent_image = ["118", 0]`；`78.inputs.image`／`71.inputs.pixels = ["82", 0]` |
// | 范围 0..16384 step 1 | 协调者摸底规格（数字边界只放 UI 本地，**不进 manifest**） |

describe("qwen_image_layered：键、落点、非死端、缺省（照摸底规格）", () => {
  const manifest = qwenManifestJson as unknown as WorkflowManifest;
  const workflow = qwenWorkflowJson as unknown as WorkflowApi;

  it("键用 manifest 名 `layers` / `largest_size`，落点是 118 / 82", () => {
    expect(QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY).toBe("layers");
    expect(QWEN_IMAGE_LAYERED_LARGEST_SIZE_PARAM_KEY).toBe("largest_size");
    expect(manifest.params[QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY]).toMatchObject({
      node: "118",
      input: "layers",
    });
    expect(manifest.params[QWEN_IMAGE_LAYERED_LARGEST_SIZE_PARAM_KEY]).toMatchObject({
      node: "82",
      input: "largest_size",
    });
  });

  it("落点存在且是 scalar（数字）——不是连线数组 / 对象", () => {
    expect(typeof workflow["118"].inputs.layers).toBe("number");
    expect(typeof workflow["82"].inputs.largest_size).toBe("number");
  });

  it("非死端：118 被 3.latent_image 引用；82 被 78.image / 71.pixels 引用", () => {
    expect(workflow["3"].inputs.latent_image).toEqual(["118", 0]);
    expect(workflow["78"].inputs.image).toEqual(["82", 0]);
    expect(workflow["71"].inputs.pixels).toEqual(["82", 0]);
  });

  it("卡面缺省＝工作流现值（2 / 640）；范围 0..16384 step 1", () => {
    expect(workflow["118"].inputs.layers).toBe(2);
    expect(workflow["82"].inputs.largest_size).toBe(640);
    expect(QWEN_IMAGE_LAYERED_LAYERS_DEFAULT).toBe("2");
    expect(QWEN_IMAGE_LAYERED_LARGEST_SIZE_DEFAULT).toBe("640");
    expect(QWEN_IMAGE_LAYERED_NUMBER_BOUNDS).toEqual({ min: 0, max: 16384, step: 1 });
  });

  it("★ manifest 不给数字参数写 min/max（比较会抛 TypeError ⇒ workflow-unusable）", () => {
    for (const key of [
      QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY,
      QWEN_IMAGE_LAYERED_LARGEST_SIZE_PARAM_KEY,
    ]) {
      expect(manifest.params[key]).not.toHaveProperty("min");
      expect(manifest.params[key]).not.toHaveProperty("max");
    }
  });

  it("规格表：两条都挂 number 控件、legacy 键照键约定命名", () => {
    const specs = withoutP319AddedParams(CARD_PARAM_SPECS.qwen_image_layered);
    expect(specs).toHaveLength(2);
    expect(specs[0]).toMatchObject({
      paramKey: QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY,
      control: "number",
      ...QWEN_IMAGE_LAYERED_NUMBER_BOUNDS,
      label: QWEN_IMAGE_LAYERED_LAYERS_LABEL,
      defaultValue: QWEN_IMAGE_LAYERED_LAYERS_DEFAULT,
      legacyParamKeys: QWEN_IMAGE_LAYERED_LAYERS_LEGACY_PARAM_KEYS,
    });
    expect(specs[1]).toMatchObject({
      paramKey: QWEN_IMAGE_LAYERED_LARGEST_SIZE_PARAM_KEY,
      control: "number",
      ...QWEN_IMAGE_LAYERED_NUMBER_BOUNDS,
      label: QWEN_IMAGE_LAYERED_LARGEST_SIZE_LABEL,
      defaultValue: QWEN_IMAGE_LAYERED_LARGEST_SIZE_DEFAULT,
      legacyParamKeys: QWEN_IMAGE_LAYERED_LARGEST_SIZE_LEGACY_PARAM_KEYS,
    });
  });

  it("★ E96-Ⅶ-16：尺寸参数用「长边尺寸」＋一句解释（旧词「最长边」不再出现）", () => {
    // `hint` 是这次补上的可选文案；用结构化读法，避免在实现之前就先让 tsc 红。
    const spec = CARD_PARAM_SPECS.qwen_image_layered[1] as unknown as {
      label: string;
      hint?: string;
    };
    expect(spec.label).toBe("长边尺寸");
    expect(spec.hint).toBeDefined();
    expect(spec.hint).toContain("较长那条边的像素");
    expect(spec.hint).toContain("短边按原图比例");
    expect(spec.hint).not.toContain("最长边");
  });
});

describe("resolveCardParams：qwen_image_layered 图片任务卡", () => {
  it("⇒ ready；两条数值参数按表顺序，缺省 2 / 640，摘要 `2 ｜ 640`", () => {
    const resolved = resolveCardParams(imageCard("qwen_image_layered"));
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(withoutP319AddedParams(resolved.params).map((param) => param.paramKey)).toEqual([
      QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY,
      QWEN_IMAGE_LAYERED_LARGEST_SIZE_PARAM_KEY,
    ]);
    expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
      "2",
      "640",
    ]);
    expect(withoutP319AddedParams(resolved.params).map((param) => param.control)).toEqual([
      "number",
      "number",
    ]);
    expect(resolved.summary).toBe("2 ｜ 640");
  });

  it("卡上已写过合法字符串 ⇒ 用它（不改写用户的选择）", () => {
    const resolved = resolveCardParams(
      imageCard("qwen_image_layered", { params: { layers: "5", largest_size: "1024" } }),
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
      "5",
      "1024",
    ]);
    expect(resolved.summary).toBe("5 ｜ 1024");
  });

  it("卡上是数字（旧数据）⇒ 归一成字符串，不把数字送去执行口", () => {
    const resolved = resolveCardParams(
      imageCard("qwen_image_layered", { params: { layers: 5, largest_size: 1024 } }),
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
      "5",
      "1024",
    ]);
    for (const param of resolved.params) expect(typeof param.value).toBe("string");
  });

  it("坏值（越界 / 小数 / 负数 / 非字符串）⇒ 回缺省，不把坏值送去执行口", () => {
    const badValues = ["16385", "-1", "2.5", "abc", "", " ", true, null, [], {}, NaN, Infinity];
    for (const bad of badValues) {
      const resolved = resolveCardParams(
        imageCard("qwen_image_layered", { params: { layers: bad, largest_size: bad } }),
      );
      expect(resolved.state).toBe("ready");
      if (resolved.state !== "ready") continue;
      expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
        "2",
        "640",
      ]);
    }
  });

  it("gating：图片卡 qwen ⇒ ready；视频卡 qwen / 图片卡 h3 ⇒ not-a-params-card", () => {
    expect(resolveCardParams(imageCard("qwen_image_layered")).state).toBe("ready");
    expect(
      resolveCardParams({ id: "n1", type: "video", data: { model_id: "qwen_image_layered" } }),
    ).toEqual({ state: "not-a-params-card" });
    expect(
      resolveCardParams({ id: "n1", type: "image", data: { model_id: "h3_t2v" } }),
    ).toEqual({ state: "not-a-params-card" });
  });

  it("每卡 ≤3（首批策展口径）——qwen 正好两条", () => {
    expect(withoutP319AddedParams(CARD_PARAM_SPECS.qwen_image_layered).length).toBeLessThanOrEqual(
      3,
    );
    expect(withoutP319AddedParams(CARD_PARAM_SPECS.qwen_image_layered)).toHaveLength(2);
  });

  it("媒体类型表与规格表同键（防两张表漂开）", () => {
    expect(Object.keys(CARD_PARAM_MEDIA_TYPES).sort()).toEqual(
      Object.keys(CARD_PARAM_SPECS).sort(),
    );
    expect(CARD_PARAM_MEDIA_TYPES.qwen_image_layered).toBe("image");
  });
});

describe("canonicalNumberParamValue：数字边界只放 UI 本地（不进 manifest）", () => {
  const bounds = QWEN_IMAGE_LAYERED_NUMBER_BOUNDS;

  it("整数串 / 整数数字 ⇒ 规范字符串（去空白、不留数字类型）", () => {
    expect(canonicalNumberParamValue("0", bounds)).toBe("0");
    expect(canonicalNumberParamValue("16384", bounds)).toBe("16384");
    expect(canonicalNumberParamValue(" 5 ", bounds)).toBe("5");
    expect(canonicalNumberParamValue(5, bounds)).toBe("5");
  });

  it("越界 / 小数 / 负数 / 空串 / 非数 ⇒ null（不写）", () => {
    for (const bad of [
      "16385",
      "-1",
      "2.5",
      "abc",
      "",
      " ",
      true,
      null,
      [],
      {},
      NaN,
      Infinity,
    ]) {
      expect(canonicalNumberParamValue(bad, bounds)).toBeNull();
    }
  });
});

describe("mergeCardParam：qwen 数值参数写回", () => {
  it("★ 值写字符串：写 5 不是数字 5", () => {
    const next = mergeCardParam(
      {},
      QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY,
      "5",
      QWEN_IMAGE_LAYERED_LAYERS_LEGACY_PARAM_KEYS,
    );
    expect(next).toEqual({ layers: "5" });
    expect(typeof next.layers).toBe("string");
  });

  it("★ 写不覆盖别人：seed 保留、旧键 118.layers 清零", () => {
    const next = mergeCardParam(
      { seed: "42", "118.layers": "7" },
      QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY,
      "5",
      QWEN_IMAGE_LAYERED_LAYERS_LEGACY_PARAM_KEYS,
    );
    expect(next).toEqual({ seed: "42", layers: "5" });
    expect(next).not.toHaveProperty("118.layers");
  });

  it("★ 空串不写：删键，而不是把 \"\" 注入工作流", () => {
    const next = mergeCardParam(
      { layers: "5", seed: "42" },
      QWEN_IMAGE_LAYERED_LAYERS_PARAM_KEY,
      "",
    );
    expect(next).toEqual({ seed: "42" });
    expect(next).not.toHaveProperty("layers");
  });

  it("写 largest_size 不动 layers（两格互不覆盖）", () => {
    const next = mergeCardParam(
      { layers: "5" },
      QWEN_IMAGE_LAYERED_LARGEST_SIZE_PARAM_KEY,
      "1024",
      QWEN_IMAGE_LAYERED_LARGEST_SIZE_LEGACY_PARAM_KEYS,
    );
    expect(next).toEqual({ layers: "5", largest_size: "1024" });
  });
});

// ── flashvsr_upscale：width / height（第二笔的第二批）─────────────────────
//
// 期望值来源（纪律 #2：只来自实读）：
// | 期望 | 出处 |
// |---|---|
// | 键 `width` / `height` | `flashvsr_upscale.manifest.json` 的 `params.width` / `.height` |
// | 落点 `flashvsr_ksampler.width` / `.height` | 同货单的 `node` / `input` |
// | 缺省 576 / 1024（工作流成功枪 `576×1024／scale=2`） | `flashvsr_upscale.json` 的 `flashvsr_ksampler.inputs.width/height` |
// | 非死端 | `flashvsr_decoder.inputs.latent = ["flashvsr_ksampler", 0]` |
// | 范围 128..2048 step 64 | P-93：单字段上限 2048（成功枪 `576×1024／scale=2` 的输出 1152×2048） |
// | 输入面积预算 589,824 | 输出预算 1152×2048 ÷ scale²（576×1024 正好用满，32GB 已验证） |

describe("flashvsr_upscale：键、落点、非死端、缺省（照摸底规格）", () => {
  const manifest = flashvsrManifestJson as unknown as WorkflowManifest;
  const workflow = flashvsrWorkflowJson as unknown as WorkflowApi;

  it("键用 manifest 名 `width` / `height`，落点是 flashvsr_ksampler", () => {
    expect(FLASHVSR_UPSCALE_WIDTH_PARAM_KEY).toBe("width");
    expect(FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY).toBe("height");
    expect(manifest.params[FLASHVSR_UPSCALE_WIDTH_PARAM_KEY]).toMatchObject({
      node: "flashvsr_ksampler",
      input: "width",
    });
    expect(manifest.params[FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY]).toMatchObject({
      node: "flashvsr_ksampler",
      input: "height",
    });
  });

  it("落点存在且是 scalar（数字）——不是连线数组 / 对象", () => {
    expect(typeof workflow["flashvsr_ksampler"].inputs.width).toBe("number");
    expect(typeof workflow["flashvsr_ksampler"].inputs.height).toBe("number");
  });

  it("非死端：ksampler 被 flashvsr_decoder.latent 引用", () => {
    expect(workflow["flashvsr_decoder"].inputs.latent).toEqual(["flashvsr_ksampler", 0]);
  });

  it("卡面缺省＝工作流现值（576 / 1024）；范围 128..2048 step 64", () => {
    expect(workflow["flashvsr_ksampler"].inputs.width).toBe(576);
    expect(workflow["flashvsr_ksampler"].inputs.height).toBe(1024);
    expect(FLASHVSR_UPSCALE_WIDTH_DEFAULT).toBe("576");
    expect(FLASHVSR_UPSCALE_HEIGHT_DEFAULT).toBe("1024");
    expect(FLASHVSR_UPSCALE_NUMBER_BOUNDS).toEqual({ min: 128, max: 2048, step: 64 });
  });

  it("★ 面积预算由成功枪派生（不许写 589,824 魔法数）：1152×2048 ÷ scale²", () => {
    // 成功枪 576×1024／scale=2 ⇒ 输出 1152×2048 = 2,359,296 px（32GB 已验证预算）。
    expect(FLASHVSR_UPSCALE_SCALE).toBe(2);
    expect(FLASHVSR_UPSCALE_OUTPUT_PIXEL_BUDGET).toBe(1152 * 2048);
    expect(FLASHVSR_UPSCALE_INPUT_PIXEL_BUDGET).toBe(589_824);
    // 缺省那一枪正好用满输入预算：576×1024 = 589,824。
    expect(Number(FLASHVSR_UPSCALE_WIDTH_DEFAULT) * Number(FLASHVSR_UPSCALE_HEIGHT_DEFAULT)).toBe(
      FLASHVSR_UPSCALE_INPUT_PIXEL_BUDGET,
    );
  });

  it("★ manifest 不给数字参数写 min/max（比较会抛 TypeError ⇒ workflow-unusable）", () => {
    for (const key of [FLASHVSR_UPSCALE_WIDTH_PARAM_KEY, FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY]) {
      expect(manifest.params[key]).not.toHaveProperty("min");
      expect(manifest.params[key]).not.toHaveProperty("max");
    }
  });

  it("规格表：两条都挂 number 控件、legacy 键照键约定命名", () => {
    const specs = withoutP319AddedParams(CARD_PARAM_SPECS.flashvsr_upscale);
    expect(specs).toHaveLength(2);
    expect(specs[0]).toMatchObject({
      paramKey: FLASHVSR_UPSCALE_WIDTH_PARAM_KEY,
      control: "number",
      ...FLASHVSR_UPSCALE_NUMBER_BOUNDS,
      label: FLASHVSR_UPSCALE_WIDTH_LABEL,
      defaultValue: FLASHVSR_UPSCALE_WIDTH_DEFAULT,
      legacyParamKeys: FLASHVSR_UPSCALE_WIDTH_LEGACY_PARAM_KEYS,
    });
    expect(specs[1]).toMatchObject({
      paramKey: FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY,
      control: "number",
      ...FLASHVSR_UPSCALE_NUMBER_BOUNDS,
      label: FLASHVSR_UPSCALE_HEIGHT_LABEL,
      defaultValue: FLASHVSR_UPSCALE_HEIGHT_DEFAULT,
      legacyParamKeys: FLASHVSR_UPSCALE_HEIGHT_LEGACY_PARAM_KEYS,
    });
  });
});

describe("resolveCardParams：flashvsr_upscale 视频任务卡", () => {
  it("⇒ ready；两条数值参数按表顺序，缺省 576 / 1024，摘要 `576 ｜ 1024`", () => {
    const resolved = resolveCardParams(flashvsrCard());
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(withoutP319AddedParams(resolved.params).map((param) => param.paramKey)).toEqual([
      FLASHVSR_UPSCALE_WIDTH_PARAM_KEY,
      FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY,
    ]);
    expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
      "576",
      "1024",
    ]);
    expect(withoutP319AddedParams(resolved.params).map((param) => param.control)).toEqual([
      "number",
      "number",
    ]);
    expect(resolved.summary).toBe("576 ｜ 1024");
  });

  it("卡上已写过合法字符串 ⇒ 用它（不改写用户的选择）", () => {
    const resolved = resolveCardParams(
      flashvsrCard({ params: { width: "1920", height: "2048" } }),
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
      "1920",
      "2048",
    ]);
    expect(resolved.summary).toBe("1920 ｜ 2048");
  });

  it("卡上是数字（旧数据）⇒ 归一成字符串", () => {
    const resolved = resolveCardParams(
      flashvsrCard({ params: { width: 1920, height: 2048 } }),
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
      "1920",
      "2048",
    ]);
    for (const param of resolved.params) expect(typeof param.value).toBe("string");
  });

  it("坏值（越界 / 不在步进上 / 小数 / 非字符串）⇒ 回缺省", () => {
    const badValues = ["577", "127", "2049", "576.5", "abc", "", " ", true, null, [], {}, NaN];
    for (const bad of badValues) {
      const resolved = resolveCardParams(
        flashvsrCard({ params: { width: bad, height: bad } }),
      );
      expect(resolved.state).toBe("ready");
      if (resolved.state !== "ready") continue;
      expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
        "576",
        "1024",
      ]);
    }
  });

  it("gating：视频卡 flashvsr ⇒ ready；图片卡 flashvsr ⇒ not-a-params-card", () => {
    expect(resolveCardParams(flashvsrCard()).state).toBe("ready");
    expect(
      resolveCardParams({ id: "n1", type: "image", data: { model_id: "flashvsr_upscale" } }),
    ).toEqual({ state: "not-a-params-card" });
  });

  it("每卡 ≤3（首批策展口径）——flashvsr 正好两条", () => {
    expect(withoutP319AddedParams(CARD_PARAM_SPECS.flashvsr_upscale).length).toBeLessThanOrEqual(
      3,
    );
    expect(withoutP319AddedParams(CARD_PARAM_SPECS.flashvsr_upscale)).toHaveLength(2);
  });

  it("媒体类型表：flashvsr = video，且与规格表同键", () => {
    expect(CARD_PARAM_MEDIA_TYPES.flashvsr_upscale).toBe("video");
    expect(Object.keys(CARD_PARAM_MEDIA_TYPES).sort()).toEqual(
      Object.keys(CARD_PARAM_SPECS).sort(),
    );
  });
});

describe("canonicalNumberParamValue：flashvsr 的 128..2048 step 64", () => {
  const bounds = FLASHVSR_UPSCALE_NUMBER_BOUNDS;

  it("min / 步进点 / max 合法", () => {
    expect(canonicalNumberParamValue("128", bounds)).toBe("128");
    expect(canonicalNumberParamValue("192", bounds)).toBe("192");
    expect(canonicalNumberParamValue("576", bounds)).toBe("576");
    expect(canonicalNumberParamValue("1024", bounds)).toBe("1024");
    expect(canonicalNumberParamValue("2048", bounds)).toBe("2048");
  });

  it("越界 / 不在步进上 / 小数 ⇒ null", () => {
    for (const bad of ["127", "577", "2049", "576.5", "0", "-128"]) {
      expect(canonicalNumberParamValue(bad, bounds)).toBeNull();
    }
  });
});

describe("mergeCardParam：flashvsr 数值参数写回", () => {
  it("★ 值写字符串：width 写下去是 `1920` 不是 1920", () => {
    const next = mergeCardParam(
      {},
      FLASHVSR_UPSCALE_WIDTH_PARAM_KEY,
      "1920",
      FLASHVSR_UPSCALE_WIDTH_LEGACY_PARAM_KEYS,
    );
    expect(next).toEqual({ width: "1920" });
    expect(typeof next.width).toBe("string");
  });

  it("★ 写不覆盖别人：seed 保留、旧键 flashvsr_ksampler.width 清零", () => {
    const next = mergeCardParam(
      { seed: "42", "flashvsr_ksampler.width": "1280" },
      FLASHVSR_UPSCALE_WIDTH_PARAM_KEY,
      "1920",
      FLASHVSR_UPSCALE_WIDTH_LEGACY_PARAM_KEYS,
    );
    expect(next).toEqual({ seed: "42", width: "1920" });
    expect(next).not.toHaveProperty("flashvsr_ksampler.width");
  });

  it("★ 空串不写：删键，而不是把 \"\" 注入工作流", () => {
    const next = mergeCardParam(
      { width: "1920", seed: "42" },
      FLASHVSR_UPSCALE_WIDTH_PARAM_KEY,
      "",
    );
    expect(next).toEqual({ seed: "42" });
    expect(next).not.toHaveProperty("width");
  });

  it("写 height 不动 width（两格互不覆盖）", () => {
    const next = mergeCardParam(
      { width: "1920" },
      FLASHVSR_UPSCALE_HEIGHT_PARAM_KEY,
      "1024",
      FLASHVSR_UPSCALE_HEIGHT_LEGACY_PARAM_KEYS,
    );
    expect(next).toEqual({ width: "1920", height: "1024" });
  });
});

// ── flux3_klein_t2i：aspect_ratio / megapixels（P-285）────────────────────
//
// 期望值来源（纪律 #2：只来自实读，不从实现反推）：
// | 期望 | 出处 |
// |---|---|
// | 键 `aspect_ratio` / `megapixels`，落点都是 `resolution` 节点 | `comfyui-workflows/flux3_klein_t2i.manifest.json` 的 `params` |
// | 落点节点类 = `ResolutionSelector` | `flux3_klein_t2i.json` 的 `resolution.class_type` |
// | 宽高比 8 档、逐字同序 | `.stardust/object_info.json` 的 `object_info.ResolutionSelector.input.required.aspect_ratio[1].options` |
// | megapixels 是 FLOAT：0.1..16.0 step 0.1，默认 1.0 | 同前，`…megapixels` 的 `[类型, 配置]` |
// | 卡面缺省 `16:9 (Widescreen)` / `1.0` | `flux3_klein_t2i.json` 的 `resolution.inputs.aspect_ratio` / `.megapixels` |
// | 非死端 | `latent.inputs.width = ["resolution", 0]`、`height = ["resolution", 1]` |
// | 4K（16.0）禁用 | 本地轨没有任何 16MP 出片的实测记录（P-285 禁止凭空造已验证档） |

describe("flux3_klein_t2i：键、落点、非死端、缺省（与 object_info 比对）", () => {
  const manifest = flux3ManifestJson as unknown as WorkflowManifest;
  const workflow = flux3WorkflowJson as unknown as WorkflowApi;

  it("键用 manifest 名，落点都是 `resolution`（节点类＝ResolutionSelector）", () => {
    expect(FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY).toBe("aspect_ratio");
    expect(FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY).toBe("megapixels");
    expect(manifest.params[FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY]).toMatchObject({
      node: "resolution",
      input: "aspect_ratio",
    });
    expect(manifest.params[FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY]).toMatchObject({
      node: "resolution",
      input: "megapixels",
    });
    expect(workflow["resolution"].class_type).toBe("ResolutionSelector");
  });

  it("非死端：resolution 的两个输出被 EmptyFlux2LatentImage 的 width/height 消费", () => {
    expect(workflow["latent"].class_type).toBe("EmptyFlux2LatentImage");
    expect(workflow["latent"].inputs.width).toEqual(["resolution", 0]);
    expect(workflow["latent"].inputs.height).toEqual(["resolution", 1]);
  });

  it("卡面缺省＝工作流现值（16:9 宽屏 / 1.0）", () => {
    expect(workflow["resolution"].inputs[FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY]).toBe(
      FLUX3_KLEIN_T2I_ASPECT_RATIO_DEFAULT,
    );
    expect(workflow["resolution"].inputs[FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY]).toBe(
      Number(FLUX3_KLEIN_T2I_MEGAPIXELS_DEFAULT),
    );
  });

  it("宽高比 8 档：逐字同序、无重复；卡面标签只剥括号注", () => {
    const values = FLUX3_KLEIN_T2I_ASPECT_RATIO_OPTIONS.map((option) => option.value);
    expect(values).toHaveLength(8);
    expect(new Set(values).size).toBe(8);
    // 卡面标签只剥括号注（与 h3 同一把尺子）：`16:9 (Widescreen)` → `16:9`。
    expect(FLUX3_KLEIN_T2I_ASPECT_RATIO_OPTIONS[6]).toEqual({
      value: "16:9 (Widescreen)",
      label: "16:9",
    });
  });

  it("宽高比 8 档＝object_info 的 options 逐字、同序", () => {
    const [, config] = objectInfoInput("ResolutionSelector", "aspect_ratio");
    expect(config.options).toEqual(
      FLUX3_KLEIN_T2I_ASPECT_RATIO_OPTIONS.map((option) => option.value),
    );
  });

  it("清晰度三档：1K/2K/4K；16.0 禁用并注明（本地轨未验证）", () => {
    expect(FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS.map((option) => option.value)).toEqual([
      "1.0",
      "4.0",
      "16.0",
    ]);
    expect(FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS.map((option) => option.label)).toEqual([
      "1K",
      "2K",
      "4K（本地轨未验证）",
    ]);
    // 4K 是唯一禁用档：本地轨没有 16MP 出片实测。
    expect(
      FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS.filter((option) => option.disabled === true).map(
        (option) => option.value,
      ),
    ).toEqual(["16.0"]);
    expect(FLUX3_KLEIN_T2I_MEGAPIXELS_DEFAULT).toBe("1.0");
  });

  it("清晰度三档落在 object_info 的 FLOAT 边界内、都在 0.1 步进上", () => {
    const [inputType, config] = objectInfoInput("ResolutionSelector", "megapixels");
    expect(inputType).toBe("FLOAT");
    expect(config).toMatchObject({ default: 1.0, min: 0.1, max: 16.0, step: 0.1 });

    const min = config.min as number;
    const max = config.max as number;
    const step = config.step as number;
    for (const option of FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS) {
      const value = Number(option.value);
      expect(Number.isFinite(value)).toBe(true);
      expect(value).toBeGreaterThanOrEqual(min);
      expect(value).toBeLessThanOrEqual(max);
      // object_info 的步进锚点是 min（与 `canonicalNumberParamValue` 同一条口径）。
      const steps = (value - min) / step;
      expect(Math.abs(steps - Math.round(steps))).toBeLessThan(1e-9);
    }
  });

  it("规格表：两条枚举控件、legacy 键照键约定命名（`resolution.<input>`）", () => {
    const specs = withoutP319AddedParams(CARD_PARAM_SPECS.flux3_klein_t2i);
    expect(specs).toHaveLength(2);
    expect(specs[0]).toMatchObject({
      paramKey: FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY,
      legacyParamKeys: FLUX3_KLEIN_T2I_ASPECT_RATIO_LEGACY_PARAM_KEYS,
      label: FLUX3_KLEIN_T2I_ASPECT_RATIO_LABEL,
      defaultValue: FLUX3_KLEIN_T2I_ASPECT_RATIO_DEFAULT,
      options: FLUX3_KLEIN_T2I_ASPECT_RATIO_OPTIONS,
    });
    expect(specs[1]).toMatchObject({
      paramKey: FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY,
      legacyParamKeys: FLUX3_KLEIN_T2I_MEGAPIXELS_LEGACY_PARAM_KEYS,
      label: FLUX3_KLEIN_T2I_MEGAPIXELS_LABEL,
      defaultValue: FLUX3_KLEIN_T2I_MEGAPIXELS_DEFAULT,
      options: FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS,
    });
    for (const spec of specs) expect(spec.control).not.toBe("number");
    expect(FLUX3_KLEIN_T2I_ASPECT_RATIO_LABEL).toBe("宽高比");
    expect(FLUX3_KLEIN_T2I_MEGAPIXELS_LABEL).toBe("清晰度");
    expect(FLUX3_KLEIN_T2I_ASPECT_RATIO_LEGACY_PARAM_KEYS).toEqual(["resolution.aspect_ratio"]);
    expect(FLUX3_KLEIN_T2I_MEGAPIXELS_LEGACY_PARAM_KEYS).toEqual(["resolution.megapixels"]);
  });

  it("★ 默认值本身必须是可选档（禁用档不许当缺省）", () => {
    for (const spec of CARD_PARAM_SPECS.flux3_klein_t2i) {
      if (spec.control === "number") continue;
      expect(isSelectableParamOption(spec.options, spec.defaultValue)).toBe(true);
    }
  });
});

describe("resolveCardParams：flux3_klein_t2i 图片任务卡", () => {
  it("⇒ ready；两条枚举按表顺序，缺省 16:9 / 1K，摘要 `16:9 ｜ 1K`", () => {
    const resolved = resolveCardParams(imageCard("flux3_klein_t2i"));
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(withoutP319AddedParams(resolved.params).map((param) => param.paramKey)).toEqual([
      FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY,
      FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY,
    ]);
    expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
      FLUX3_KLEIN_T2I_ASPECT_RATIO_DEFAULT,
      FLUX3_KLEIN_T2I_MEGAPIXELS_DEFAULT,
    ]);
    expect(resolved.summary).toBe("16:9 ｜ 1K");
  });

  it("卡上已写过合法值 ⇒ 用它（9:16 竖屏 ＋ 2K）", () => {
    const resolved = resolveCardParams(
      imageCard("flux3_klein_t2i", {
        params: {
          [FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY]: "9:16 (Portrait Widescreen)",
          [FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY]: "4.0",
        },
      }),
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
      "9:16 (Portrait Widescreen)",
      "4.0",
    ]);
    expect(resolved.summary).toBe("9:16 ｜ 2K");
  });

  it("★ 被禁的 4K（16.0）不得 resolve 成合法值 ⇒ 回缺省 1K", () => {
    const resolved = resolveCardParams(
      imageCard("flux3_klein_t2i", {
        params: { [FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY]: "16.0" },
      }),
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(resolved.params[1].value).toBe(FLUX3_KLEIN_T2I_MEGAPIXELS_DEFAULT);
    expect(resolved.summary).toBe("16:9 ｜ 1K");
  });

  it("坏值（不在取值集 / 数字类型 / 空串 / 非字符串）⇒ 回缺省", () => {
    const badValues = ["2.0", "1", 1.0, "abc", "", " ", true, null, [], {}, NaN];
    for (const bad of badValues) {
      const resolved = resolveCardParams(
        imageCard("flux3_klein_t2i", {
          params: {
            [FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY]: bad,
            [FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY]: bad,
          },
        }),
      );
      expect(resolved.state).toBe("ready");
      if (resolved.state !== "ready") continue;
      expect(withoutP319AddedParams(resolved.params).map((param) => param.value)).toEqual([
        FLUX3_KLEIN_T2I_ASPECT_RATIO_DEFAULT,
        FLUX3_KLEIN_T2I_MEGAPIXELS_DEFAULT,
      ]);
    }
  });

  it("gating：图片卡 flux3 ⇒ ready；视频卡 flux3 ⇒ not-a-params-card", () => {
    expect(resolveCardParams(imageCard("flux3_klein_t2i")).state).toBe("ready");
    expect(
      resolveCardParams({ id: "n1", type: "video", data: { model_id: "flux3_klein_t2i" } }),
    ).toEqual({ state: "not-a-params-card" });
  });

  it("媒体类型表：flux3 = image，且与规格表同键（防两张表漂开）", () => {
    expect(CARD_PARAM_MEDIA_TYPES.flux3_klein_t2i).toBe("image");
    expect(Object.keys(CARD_PARAM_MEDIA_TYPES).sort()).toEqual(
      Object.keys(CARD_PARAM_SPECS).sort(),
    );
    expect(
      withoutP319AddedParams(CARD_PARAM_SPECS.flux3_klein_t2i).length,
    ).toBeLessThanOrEqual(3);
  });
});

describe("isSelectableParamOption：禁用档不许被当成可选值", () => {
  it("存在且未禁用才是可选；禁用档与不存在的值一律否", () => {
    expect(isSelectableParamOption(FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS, "1.0")).toBe(true);
    expect(isSelectableParamOption(FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS, "4.0")).toBe(true);
    expect(isSelectableParamOption(FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS, "16.0")).toBe(false);
    expect(isSelectableParamOption(FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS, "2.0")).toBe(false);
    expect(isSelectableParamOption(FLUX3_KLEIN_T2I_MEGAPIXELS_OPTIONS, "")).toBe(false);
  });
});

describe("mergeCardParam：flux3 写回", () => {
  it("★ 写清晰度不动宽高比；旧键 resolution.megapixels 清零", () => {
    const next = mergeCardParam(
      {
        [FLUX3_KLEIN_T2I_ASPECT_RATIO_PARAM_KEY]: "1:1 (Square)",
        "resolution.megapixels": "16.0",
        seed: "42",
      },
      FLUX3_KLEIN_T2I_MEGAPIXELS_PARAM_KEY,
      "4.0",
      FLUX3_KLEIN_T2I_MEGAPIXELS_LEGACY_PARAM_KEYS,
    );
    expect(next).toEqual({ aspect_ratio: "1:1 (Square)", seed: "42", megapixels: "4.0" });
    expect(typeof next.megapixels).toBe("string");
    expect(next).not.toHaveProperty("resolution.megapixels");
  });
});

// ── P-319：seed / steps / cfg（只按货单声明上卡）────────────────────────────
//
// 用户口径（2026-11-05 拍板 B 案）：卡面只展示；seed 进「详细编辑」，
// steps／cfg 收进「高级」折叠。声明来源＝`comfyui-workflows/*.manifest.json`
// 顶层 `params`（盘点见 P319 参数声明盘点（2026-11-05，不入本仓））：
// - 10 条声明 seed；键用 manifest 名（h3 的落点输入叫 `noise_seed`，参数键仍是 `seed`）；
// - steps／cfg 只有 `flashvsr_upscale`、`qwen_image_layered` 两条声明。
//
// 本组只钉**声明表**这一头（`CARD_PARAM_SPECS` / `resolveCardParams`）；控件形态与
// 写回在 `CardParamsControl.test.tsx`，提交体在 `cardGeneration.test.ts`。
// 期望值只来自货单原始内容，不从实现反推。

/** 货单声明 seed 的 10 条工作流（逐条读 `comfyui-workflows/*.manifest.json` 的 `params.seed`）。 */
const SEED_DECLARING_WORKFLOWS = [
  "h3_lipsync",
  "h3_t2v",
  "h3_r2v",
  "flux3_klein_erase",
  "flux3_klein_outpaint",
  "flux3_klein_redraw",
  "flux3_klein_t2i",
  "qwen_image_layered",
  "flashvsr_upscale",
  "sdxl_inpaint_outpaint",
] as const;

/** 归一后允许的 seed 键名（P-319 任务书写明「`seed` 或 `noise_seed` 归一」）。 */
const SEED_PARAM_KEYS: readonly string[] = ["seed", "noise_seed"];

function specParamKeys(modelId: string): string[] {
  return (CARD_PARAM_SPECS[modelId] ?? []).map((spec) => spec.paramKey);
}

function workflowsDeclaringParam(paramKey: string): string[] {
  return Object.entries(CARD_PARAM_SPECS)
    .filter(([, specs]) => specs.some((spec) => spec.paramKey === paramKey))
    .map(([modelId]) => modelId)
    .sort();
}

describe("P-319 声明表：seed／steps／cfg 只按货单声明上卡", () => {
  it("A1：10 条声明 seed 的工作流各有且仅有一格 seed（seed／noise_seed 归一）", () => {
    const offenders: string[] = [];
    for (const modelId of SEED_DECLARING_WORKFLOWS) {
      const seedKeys = specParamKeys(modelId).filter((key) => SEED_PARAM_KEYS.includes(key));
      if (seedKeys.length !== 1) offenders.push(`${modelId}(${seedKeys.length})`);
    }
    expect(offenders, "这些工作流的 seed 格数不是 1").toEqual([]);
  });

  it("A1：denoise 与模型文件名／内部 id 不进任何 spec", () => {
    // 内部 id＝`115.aspect_ratio` / `140:129.noise_seed` 这类落点拼写。`legacyParamKeys`
    // 专门用来清理旧键、**不上卡**，所以不在本断言范围（描它会误伤现有清理逻辑）。
    // 模型文件名＝带 `.safetensors/.ckpt/.pth/.gguf/.bin` 这类扩展名的串。
    const internalNodeKey = /^\d+(?::\d+\.|\.)/;
    const modelFileName = /\.(safetensors|ckpt|pth|gguf|bin)\b/i;
    const offenders: string[] = [];
    for (const [modelId, specs] of Object.entries(CARD_PARAM_SPECS)) {
      for (const spec of specs) {
        if (spec.paramKey === "denoise") offenders.push(`${modelId}.denoise`);
        if (internalNodeKey.test(spec.paramKey)) offenders.push(`${modelId}:${spec.paramKey}`);
        const visibleStrings = [spec.paramKey, spec.label, spec.defaultValue];
        if (spec.hint !== undefined) visibleStrings.push(spec.hint);
        if (spec.control !== "number") {
          for (const option of spec.options) visibleStrings.push(option.value, option.label);
        }
        for (const text of visibleStrings) {
          if (modelFileName.test(text)) offenders.push(`${modelId}:${text}`);
        }
      }
    }
    expect(offenders, "spec 里漏进了 denoise／模型文件名／内部 id").toEqual([]);
  });

  it("A2：steps／cfg 只出现在 flashvsr_upscale 与 qwen_image_layered", () => {
    expect(workflowsDeclaringParam("steps")).toEqual(["flashvsr_upscale", "qwen_image_layered"]);
    expect(workflowsDeclaringParam("cfg")).toEqual(["flashvsr_upscale", "qwen_image_layered"]);
  });

  it("A2：flux3_klein_t2i 有 seed、没有 steps／cfg", () => {
    const keys = specParamKeys("flux3_klein_t2i");
    expect(keys.filter((key) => SEED_PARAM_KEYS.includes(key))).toHaveLength(1);
    expect(keys).not.toContain("steps");
    expect(keys).not.toContain("cfg");
  });

  it("A1：10 条工作流在各自卡型上都能 resolve 出唯一一格 seed", () => {
    const offenders: string[] = [];
    for (const modelId of SEED_DECLARING_WORKFLOWS) {
      // 卡型取自各自货单的 `media_type`（h3_* 与 flashvsr_upscale 是 video，其余 image）。
      const type =
        modelId.startsWith("h3_") || modelId === "flashvsr_upscale" ? "video" : "image";
      const resolved = resolveCardParams({
        id: "n1",
        type,
        data: { model_id: modelId, prompt: "x" },
      });
      if (resolved.state !== "ready") {
        offenders.push(`${modelId}:${resolved.state}`);
        continue;
      }
      const seedParams = resolved.params.filter((param) =>
        SEED_PARAM_KEYS.includes(param.paramKey),
      );
      if (seedParams.length !== 1) {
        offenders.push(`${modelId}:seed-count-${seedParams.length}`);
        continue;
      }
      if (typeof seedParams[0].value !== "string") {
        offenders.push(`${modelId}:seed-value-not-string`);
      }
    }
    expect(offenders, "这些工作流在卡上拿不到唯一一格 seed").toEqual([]);
  });
});

// ── P-461-B C5：schema 优先、旧白名单兜底（2026-11-07）──────────────────────
//
// 契约（e1 已批六项）：
// - schema 路径不读白名单、不合并旧表；白名单条目一条不加、不删；
// - 旧卡同时带 `115.aspect_ratio` 与 schema 路径 ⇒ **schema 值胜**（旧原始键不参与读）；
// - 派生分辨率用节点真公式（`multiple` 来自 schema 的 `display`，公式只在 `cardParams.ts`）；
// - step 只作控件粒度，**不夹取**（0.92 / 2.07 原样可写）；
// - `visibleWhen` 只隐藏、不阻止提交；`required` 只携带、不强制。
const paramSchemaFixture = paramSchemaViewsJson as unknown as {
  localH3T2V: Record<string, unknown>;
  cloudMiniMaxH3Max: Record<string, unknown>;
};

function schemaViewFrom(raw: Record<string, unknown>): ParamSchemaView {
  const view = readParamSchema(raw);
  if (view === null) throw new Error("夹具 schema 应当可解析");
  return view;
}

/** 取一格 schema 参数（测试里不把联合类型当作“都有 min/max”用）。 */
function schemaParamOf(param: ResolvedCardParam | undefined): ResolvedSchemaCardParam {
  if (param === undefined || !("source" in param) || param.source !== "schema") {
    throw new Error("期望 schema 参数");
  }
  return param;
}

const H3_SCHEMA_WORKFLOW = {
  mediaType: "video",
  paramSchema: schemaViewFrom(paramSchemaFixture.localH3T2V),
} as const;

const CLOUD_SCHEMA_WORKFLOW = {
  mediaType: "video",
  paramSchema: schemaViewFrom(paramSchemaFixture.cloudMiniMaxH3Max),
} as const;

function specKeysForTest(modelId: string): string[] {
  return (CARD_PARAM_SPECS[modelId] ?? []).map((spec) => spec.paramKey);
}


describe("P-461-B：schema 路径（H3 三格）", () => {
  it("★ H3 卡按 schema 出三格（宽高比 / 清晰度 / 种子），顺序与摘要按契约", () => {
    const resolved = resolveCardParams(videoCard(), H3_SCHEMA_WORKFLOW);
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(resolved.params.map((param) => param.paramKey)).toEqual([
      "aspect_ratio",
      "megapixels",
      "seed",
    ]);
    expect(resolved.summary).toBe("16:9 ｜ 0.4");

    const [aspect, , seed] = resolved.params;
    const megapixels = schemaParamOf(resolved.params[1]);
    expect(aspect.control).toBe("enum");
    expect(aspect.value).toBe("16:9 (Widescreen)");
    expect(aspect.summary).toBe("16:9");

    expect(megapixels.control).toBe("number");
    expect(megapixels.value).toBe("0.4");
    expect(megapixels.min).toBe(0.1);
    expect(megapixels.max).toBe(16);
    expect(megapixels.step).toBe(0.1);
    expect(megapixels.display).toEqual({
      kind: "resolution",
      aspectRatioParam: "aspect_ratio",
      multiple: 32,
    });
    expect(megapixels.verifiedMax).toBe(0.4);
    expect(megapixels.unverifiedHint).toBe("未验证：可能显存不足/更慢");

    expect(seed.control).toBe("seed");
    expect(seed.value).toBe("0");
    expect(seed.randomizeSeed).toBe(true);
    for (const param of resolved.params) expect(typeof param.value).toBe("string");
  });

  it("★ 旧卡带 `115.aspect_ratio` ＋ schema 路径 ⇒ schema 值胜（旧原始键不参与读）", () => {
    const resolved = resolveCardParams(
      videoCard({ params: { "115.aspect_ratio": "1:1 (Square)" } }),
      H3_SCHEMA_WORKFLOW,
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    const aspect = resolved.params.find((param) => param.paramKey === "aspect_ratio");
    expect(aspect?.value).toBe("16:9 (Widescreen)");
    expect(resolved.summary).toBe("16:9 ｜ 0.4");
    expect(resolved.params.map((param) => param.paramKey)).not.toContain("115.aspect_ratio");
  });

  it("★ 白名单移除后 H3 仍按 schema 出三格（不依赖 CARD_PARAM_SPECS）", () => {
    const record = CARD_PARAM_SPECS as unknown as Record<string, unknown>;
    const saved = record.h3_t2v;
    try {
      delete record.h3_t2v;
      const resolved = resolveCardParams(videoCard(), H3_SCHEMA_WORKFLOW);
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

  it("★ schema 命中时不合并旧表（不会重复出 aspect_ratio / seed）", () => {
    const resolved = resolveCardParams(videoCard(), H3_SCHEMA_WORKFLOW);
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    const counts = new Map<string, number>();
    for (const param of resolved.params) {
      counts.set(param.paramKey, (counts.get(param.paramKey) ?? 0) + 1);
    }
    expect([...counts.values()]).toEqual([1, 1, 1]);
    expect(specKeysForTest("h3_t2v")).toEqual(["aspect_ratio", "seed"]);
  });

  it("schema 不可用（行没带 / null）⇒ 旧白名单兜底，行为与不传 workflow 一致", () => {
    const withoutSchema = resolveCardParams(videoCard(), { mediaType: "video" });
    const withoutWorkflow = resolveCardParams(videoCard());
    expect(withoutSchema).toEqual(withoutWorkflow);
    if (withoutSchema.state !== "ready") return;
    expect(withoutSchema.params.map((param) => param.paramKey)).toEqual([
      "aspect_ratio",
      "seed",
    ]);
    expect(withoutSchema.summary).toBe("16:9");
  });

  it("schema 行的 mediaType 与卡型对不上 ⇒ 不是参数卡（与旧表同一条闸）", () => {
    expect(
      resolveCardParams(videoCard(), {
        mediaType: "image",
        paramSchema: H3_SCHEMA_WORKFLOW.paramSchema,
      }),
    ).toEqual({ state: "not-a-params-card" });
  });

  it("schema 路径不认识的卡型（audio/file）⇒ 不是参数卡", () => {
    expect(
      resolveCardParams(
        { id: "n1", type: "audio", data: { model_id: "h3_t2v" } },
        H3_SCHEMA_WORKFLOW,
      ),
    ).toEqual({ state: "not-a-params-card" });
  });

  it("坏值（越界 / 非数 / 非字符串）⇒ 回 schema 缺省，不夹取也不静默改值", () => {
    for (const bad of ["0.05", "16.1", "abc", true, null, [], {}]) {
      const resolved = resolveCardParams(
        videoCard({ params: { megapixels: bad } }),
        H3_SCHEMA_WORKFLOW,
      );
      expect(resolved.state).toBe("ready");
      if (resolved.state !== "ready") continue;
      expect(resolved.params.find((param) => param.paramKey === "megapixels")?.value).toBe("0.4");
    }
  });

  it("★ 0.92 / 2.07 原样可写（step 不是值网格）", () => {
    for (const value of ["0.92", "2.07"]) {
      const resolved = resolveCardParams(
        videoCard({ params: { megapixels: value } }),
        H3_SCHEMA_WORKFLOW,
      );
      expect(resolved.state).toBe("ready");
      if (resolved.state !== "ready") continue;
      const megapixels = schemaParamOf(
        resolved.params.find((param) => param.paramKey === "megapixels"),
      );
      expect(megapixels.value).toBe(value);
      expect(megapixels.verifiedMax).toBe(0.4);
      expect(resolved.summary).toBe(`16:9 ｜ ${value}`);
    }
  });
});

describe("P-461-B：派生分辨率与半分到偶", () => {
  it("★ 节点真公式（multiple=32）逐档比对", () => {
    expect(deriveResolutionSize("16:9 (Widescreen)", 0.4, 32)).toEqual({ width: 864, height: 480 });
    expect(deriveResolutionSize("16:9 (Widescreen)", 0.92, 32)).toEqual({ width: 1312, height: 736 });
    expect(deriveResolutionSize("16:9 (Widescreen)", 2.07, 32)).toEqual({ width: 1952, height: 1120 });
    expect(deriveResolutionSize("16:9 (Widescreen)", 1.0, 32)).toEqual({ width: 1376, height: 768 });
    expect(deriveResolutionSize("9:16 (Portrait Widescreen)", 0.4, 32)).toEqual({ width: 480, height: 864 });
  });

  it("★ multiple 来自调用方（同一档换 16 就有不同结果，防组件写死 32）", () => {
    expect(deriveResolutionSize("16:9 (Widescreen)", 1.0, 16)).toEqual({ width: 1360, height: 768 });
  });

  it("plain ratio（云端 `16:9`）也认；坏比例 / 坏 multiple / 坏像素 ⇒ null", () => {
    expect(deriveResolutionSize("16:9", 0.4, 32)).toEqual({ width: 864, height: 480 });
    for (const ratio of ["adaptive", "", "16", "16:0", "a:b", "16:9:4"]) {
      expect(deriveResolutionSize(ratio, 0.4, 32), ratio).toBeNull();
    }
    for (const multiple of [0, -32, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(deriveResolutionSize("16:9", 0.4, multiple), String(multiple)).toBeNull();
    }
    expect(deriveResolutionSize("16:9", Number.NaN, 32)).toBeNull();
    expect(deriveResolutionSize("16:9", 0, 32)).toBeNull();
  });

  it("roundHalfToEven 与 Python `round` 同口径", () => {
    expect(roundHalfToEven(2.4)).toBe(2);
    expect(roundHalfToEven(2.5)).toBe(2);
    expect(roundHalfToEven(2.6)).toBe(3);
    expect(roundHalfToEven(3.5)).toBe(4);
    expect(roundHalfToEven(-2.5)).toBe(-2);
    expect(roundHalfToEven(-3.5)).toBe(-4);
  });
});

describe("P-461-B：schema 数字尺子（只 min/max/integer，不按 step 网格）", () => {
  const megapixels = H3_SCHEMA_WORKFLOW.paramSchema.params.megapixels;

  it("0.92 / 2.07 / 0.41（不在 0.1 网格）都收", () => {
    expect(canonicalSchemaNumberParamValue("0.92", megapixels)).toBe("0.92");
    expect(canonicalSchemaNumberParamValue("2.07", megapixels)).toBe("2.07");
    expect(canonicalSchemaNumberParamValue("0.41", megapixels)).toBe("0.41");
    expect(canonicalSchemaNumberParamValue(0.4, megapixels)).toBe("0.4");
  });

  it("越界 / 非数 / 空串 / 布尔 ⇒ null（调用方回缺省）", () => {
    for (const bad of ["0.05", "16.1", "", " ", "abc", true, null, [], {}]) {
      expect(canonicalSchemaNumberParamValue(bad, megapixels), JSON.stringify(bad)).toBeNull();
    }
  });

  it("integer=true 只收整数（不按 step 网格）", () => {
    const integerParam = { ...megapixels, integer: true, min: 0, max: 100, step: 10 };
    expect(canonicalSchemaNumberParamValue("11", integerParam)).toBe("11");
    expect(canonicalSchemaNumberParamValue("11.5", integerParam)).toBeNull();
  });
});

describe("P-461-B：visibleWhen / required（只隐藏 / 只携带）", () => {
  it("★ visibleWhen 不满足 ⇒ 从渲染列表里消失；data.params 原样保留（不阻止提交）", () => {
    const node = {
      id: "n1",
      type: "video",
      data: {
        model_id: "MiniMax-H3",
        prompt: "x",
        params: { image_mode: "first-last-frame", aspect_ratio: "16:9" },
      },
    };
    const resolved = resolveCardParams(node, CLOUD_SCHEMA_WORKFLOW);
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(resolved.params.map((param) => param.paramKey)).not.toContain("aspect_ratio");
    expect(resolved.params.map((param) => param.paramKey)).toContain("image_mode");

    const plan = resolveCardGeneration(node);
    expect(plan.state).toBe("ready");
    if (plan.state !== "ready") return;
    expect(plan.body.params).toMatchObject({
      image_mode: "first-last-frame",
      aspect_ratio: "16:9",
    });
  });

  it("visibleWhen 满足时照常出现（reference 模式下宽高比可见）", () => {
    const resolved = resolveCardParams(
      {
        id: "n1",
        type: "video" as const,
        data: { model_id: "MiniMax-H3", prompt: "x", params: { image_mode: "reference" } },
      },
      CLOUD_SCHEMA_WORKFLOW,
    );
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(resolved.params.map((param) => param.paramKey)).toContain("aspect_ratio");
  });

  it("required 只携带到 resolved 参数上，不做强制校验", () => {
    const raw = JSON.parse(JSON.stringify(paramSchemaFixture.localH3T2V)) as Record<string, unknown>;
    const params = raw.params as Record<string, Record<string, unknown>>;
    params.megapixels.required = true;
    const view = schemaViewFrom(raw);
    const resolved = resolveCardParams(videoCard(), { mediaType: "video", paramSchema: view });
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    const megapixels = schemaParamOf(
      resolved.params.find((param) => param.paramKey === "megapixels"),
    );
    expect(megapixels.required).toBe(true);
  });
});

describe("P-461-B：新参数零 UI 改动 / 未知控件只读", () => {
  it("★ 合成 schema 新增参数 ⇒ resolve 自动带上（组件按控件分派，零 per-参数代码）", () => {
    const raw = JSON.parse(JSON.stringify(paramSchemaFixture.localH3T2V)) as Record<string, unknown>;
    const params = raw.params as Record<string, Record<string, unknown>>;
    params.strength = {
      label: "强度",
      control: "number",
      default: 0.5,
      min: 0,
      max: 1,
      step: 0.05,
      integer: false,
      options: null,
      group: "basic",
      order: 25,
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
    const resolved = resolveCardParams(videoCard(), {
      mediaType: "video",
      paramSchema: schemaViewFrom(raw),
    });
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(resolved.params.map((param) => param.paramKey)).toContain("strength");
    expect(resolved.params.find((param) => param.paramKey === "strength")?.value).toBe("0.5");
  });

  it("未知 control ⇒ 只读原样展示，不造假控件", () => {
    const raw = JSON.parse(JSON.stringify(paramSchemaFixture.localH3T2V)) as Record<string, unknown>;
    const params = raw.params as Record<string, Record<string, unknown>>;
    params.mystery = {
      label: "神秘控件",
      control: "slider",
      default: "raw-value",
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
    const resolved = resolveCardParams(videoCard(), {
      mediaType: "video",
      paramSchema: schemaViewFrom(raw),
    });
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    const mystery = schemaParamOf(
      resolved.params.find((param) => param.paramKey === "mystery"),
    );
    expect(mystery.control).toBe("unknown");
    expect(mystery.schemaControl).toBe("slider");
    expect(mystery.value).toBe("raw-value");
  });

  it("boolean / media 控件的解析值为字符串且只读（本段不假装可编辑）", () => {
    const raw = JSON.parse(JSON.stringify(paramSchemaFixture.localH3T2V)) as Record<string, unknown>;
    const params = raw.params as Record<string, Record<string, unknown>>;
    params.flag = {
      label: "开关",
      control: "boolean",
      default: false,
      group: "basic",
      order: 41,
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
    params.asset = {
      label: "素材",
      control: "media",
      default: null,
      group: "basic",
      order: 42,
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
    const resolved = resolveCardParams(videoCard(), {
      mediaType: "video",
      paramSchema: schemaViewFrom(raw),
    });
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    const flag = resolved.params.find((param) => param.paramKey === "flag");
    expect(flag?.control).toBe("boolean");
    expect(flag?.value).toBe("false");
    const asset = resolved.params.find((param) => param.paramKey === "asset");
    expect(asset?.control).toBe("media");
    expect(asset?.value).toBe("");
  });
});

// ── P-461-B 复核补丁（2026-11-07）：空 schema / visibleWhen 全隐藏 ⇒ 不是参数卡 ──
describe("P-461-B：空 schema / visibleWhen 全隐藏", () => {
  function enumParam(overrides: Record<string, unknown>): Record<string, unknown> {
    return {
      label: "枚举",
      control: "enum",
      default: "on",
      options: [{ value: "on", label: "开", disabled: false }],
      group: "basic",
      order: 10,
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
      ...overrides,
    };
  }

  it("★ schema 信封为空（params:{}）⇒ not-a-params-card（不画空参数区）", () => {
    const view = schemaViewFrom({ version: 1, source: "manifest:empty", params: {} });
    expect(
      resolveCardParams(videoCard(), { mediaType: "video", paramSchema: view }),
    ).toEqual({ state: "not-a-params-card" });
  });

  it("★ 参数全被 visibleWhen 隐藏 ⇒ not-a-params-card；data.params 原样保留（仍可提交）", () => {
    const view = schemaViewFrom({
      version: 1,
      source: "manifest:all-hidden",
      params: {
        first: enumParam({
          order: 10,
          visibleWhen: { param: "second", equals: "hide" },
        }),
        second: enumParam({
          order: 20,
          visibleWhen: { param: "first", equals: "hide" },
        }),
      },
    });
    const node = videoCard({ params: { first: "on", second: "on" } });
    expect(
      resolveCardParams(node, { mediaType: "video", paramSchema: view }),
    ).toEqual({ state: "not-a-params-card" });

    const plan = resolveCardGeneration(node);
    expect(plan.state).toBe("ready");
    if (plan.state !== "ready") return;
    expect(plan.body.params).toEqual({ first: "on", second: "on" });
  });

  it("部分隐藏但仍有可见参数 ⇒ 仍是参数卡（只影响空与全隐藏两档）", () => {
    const view = schemaViewFrom({
      version: 1,
      source: "manifest:partial",
      params: {
        gate: enumParam({ order: 10 }),
        hidden: enumParam({
          order: 20,
          visibleWhen: { param: "gate", equals: "hide" },
        }),
      },
    });
    const resolved = resolveCardParams(videoCard(), {
      mediaType: "video",
      paramSchema: view,
    });
    expect(resolved.state).toBe("ready");
    if (resolved.state !== "ready") return;
    expect(resolved.params.map((param) => param.paramKey)).toEqual(["gate"]);
    expect(resolved.summary).toBe("开");
  });
});
