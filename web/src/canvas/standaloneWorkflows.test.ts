/** 卡上「按状态选模型」两张表的读盘核验（2026-10-30）。
 *
 * 判据在 `standaloneWorkflows.ts`；本件钉的是**表与盘不说谎**：
 * - 正向：表内每条工作流的货单真实存在、`media_type` 与行类型对上；
 *   t2i 行的货单 **无** `source` 落点（空白卡才能跑）、i2i 行**有**（且带
 *   `image_paths` ＋ `prompt` 两个落点——注入链的两格，见模块头 Why）。
 * - 反向：盘上**新出现的合格工作流**不在表里 ⇒ 红（防"加了工作流忘了挂表"）。
 *
 * 「合格」的判据（与调研定案同一把尺子，逐字来自 2026-10-30 调研结论）：
 * - **t2i 候选**＝`media_type` ∈ image/video ＋ 货单声明 `prompt` ＋ **无** `source`。
 *   盘上今天恰好有三条：`flux3_klein_t2i`（图）、`h3_t2v`（视频）、`h3_r2v`（视频，
 *   2026-10-30 接线批按用户令与 h3_t2v 同表）——编辑族全部带 `source`，永不会误伤
 *   （擦除/扩图/重绘/去背/图层/SDXL 的货单都声明了 `source`）。
 * - **i2i 候选**＝`media_type` ＝ image ＋ 声明 `prompt` ＋ `source` ＋ `image_paths`。
 *   这把尺子**分不出**"生成式 i2i"与"编辑族"——`flux3_klein_erase` 等编辑件的货单
 *   与 `qwen_image_edit` 同形。区分在**产品面**：编辑族走卡上编辑钮（请求体不带
 *   `model_id`，工作流绑定在后端 `media_edit.py` 那侧），前端没有一份可 import 的
 *   登记表。所以 i2i 的反向判据带一张**显式豁免表**（`EDIT_FAMILY_EXCLUSIONS`），
 *   每条豁免都必须**仍然满足 i2i 基判据**（过期豁免当场红）；新工作流若命中基判据
 *   又不在豁免表里 ⇒ 红，逼着开发者做一个显式决定：挂进 `CARD_I2I_WORKFLOWS`，
 *   或登记为编辑族豁免——不许静默。
 *
 * 期望值来源（只来自盘上原始内容，不从实现反推）：
 * | 期望 | 出处 |
 * |---|---|
 * | `flux3_klein_t2i` 无 `source`、media_type=image | `comfyui-workflows/flux3_klein_t2i.manifest.json` 的 `params`／`media_type` |
 * | `h3_t2v` 无 `source`、media_type=video | `comfyui-workflows/h3_t2v.manifest.json` 同两格 |
 * | `qwen_image_edit` 有 `source`（落点 `load_source.image`） | `comfyui-workflows/qwen_image_edit.manifest.json` 的 `params.source` |
 * | `image_paths` 能注入 qwen_image_edit | 同货单 `params.image_paths` → `load_source.image`；`qwen_image_edit.json` 的 `image_scale` 消费 `load_source` 输出（非死端）；`src/engines/comfyui_engine.py` 的 `_reference_params`（单件解包成字符串，docstring 点名 `load_source.image` 是单值落点） |
 */

import { describe, expect, it } from "vitest";
import {
  CARD_I2I_WORKFLOWS,
  CARD_T2I_WORKFLOWS,
  resolveCardModelOptions,
} from "./standaloneWorkflows";
import type { MediaKind } from "../upload/mediaKinds";

// ── 盘面读取（Node 内置模块按需取，类型在这里最小声明）────────────────────
//
// 与 `cardParams.test.ts` 同一条路：`@types/node` 不在 `web/tsconfig.json` 的 types
// 白名单里，用 `process.getBuiltinModule` 运行时取 fs，类型由本件最小声明兜住。

interface NodeFileSystem {
  readdirSync(path: string): string[];
  readFileSync(path: string, encoding: "utf8"): string;
}

interface NodeProcessLike {
  getBuiltinModule?: (name: string) => unknown;
}

/** Vitest 把 `import.meta.url` 改写成了 Vite 的 `http://…/@fs/<盘符>/…` 形态；
 * `file:` 与 `@fs/` 两种都要能落回本地路径（照 `cardParams.test.ts` 同名那份）。 */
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

/** 盘上 `comfyui-workflows/` 的每一条货单：id → 解析后的形状（坏件当场抛，不静默跳过）。 */
interface DiskManifest {
  readonly title: unknown;
  readonly mediaType: unknown;
  readonly params: Record<string, unknown>;
}

function readDiskManifests(): Map<string, DiskManifest> {
  const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
  const fileSystem = nodeProcess?.getBuiltinModule?.("fs") as NodeFileSystem | undefined;
  if (fileSystem === undefined) throw new Error("拿不到 fs——本测试必须在 Node 环境跑");
  const moduleUrl = new URL("../../../comfyui-workflows/", import.meta.url);
  const path = localPathFromModuleUrl(moduleUrl);
  if (path === null) throw new Error("import.meta.url 落不回本地路径");
  const manifests = new Map<string, DiskManifest>();
  for (const name of fileSystem.readdirSync(path)) {
    if (!name.endsWith(".manifest.json")) continue;
    const workflowId = name.slice(0, -".manifest.json".length);
    const raw: unknown = JSON.parse(
      fileSystem.readFileSync(`${path}/${name}`, "utf8"),
    );
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
      throw new Error(`货单 ${name} 不是对象`);
    }
    const record = raw as { title?: unknown; media_type?: unknown; params?: unknown };
    if (typeof record.params !== "object" || record.params === null || Array.isArray(record.params)) {
      throw new Error(`货单 ${name} 的 params 不是对象`);
    }
    manifests.set(workflowId, {
      title: record.title,
      mediaType: record.media_type,
      params: record.params as Record<string, unknown>,
    });
  }
  return manifests;
}

const diskManifests = readDiskManifests();

/** 盘上工作流 id 的全集（`<id>.json` 本体存在的才算——只有货单没有本体是半截件）。 */
function diskWorkflowIds(): Set<string> {
  const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
  const fileSystem = nodeProcess?.getBuiltinModule?.("fs") as NodeFileSystem | undefined;
  if (fileSystem === undefined) throw new Error("拿不到 fs——本测试必须在 Node 环境跑");
  const moduleUrl = new URL("../../../comfyui-workflows/", import.meta.url);
  const path = localPathFromModuleUrl(moduleUrl);
  if (path === null) throw new Error("import.meta.url 落不回本地路径");
  const ids = new Set<string>();
  for (const name of fileSystem.readdirSync(path)) {
    if (name.endsWith(".json") && !name.endsWith(".manifest.json")) {
      ids.add(name.slice(0, -".json".length));
    }
  }
  return ids;
}

// ── 两把候选判据（见模块头 Why）─────────────────────────────────────────

const GENERATION_MEDIA_TYPES: ReadonlySet<string> = new Set(["image", "video"]);

/** t2i 候选：能从**空白卡**跑的生成工作流（prompt 驱动、不吃源素材）。 */
function isT2iCandidate(workflowId: string): boolean {
  const manifest = diskManifests.get(workflowId);
  if (manifest === undefined) return false;
  if (typeof manifest.mediaType !== "string" || !GENERATION_MEDIA_TYPES.has(manifest.mediaType)) {
    return false;
  }
  return "prompt" in manifest.params && !("source" in manifest.params);
}

/** i2i 基判据：能吃**一张已放图的卡**跑的图片工作流（source ＋ image_paths ＋ prompt 三落点齐）。 */
function isI2iBaseCandidate(workflowId: string): boolean {
  const manifest = diskManifests.get(workflowId);
  if (manifest === undefined) return false;
  if (manifest.mediaType !== "image") return false;
  return (
    "prompt" in manifest.params &&
    "source" in manifest.params &&
    "image_paths" in manifest.params
  );
}

/** 编辑族豁免表（i2i 基判据命中、但走卡上编辑钮不进生成模型列表的那些）。
 *
 * 每条的依据（绑定都在后端 `media_edit.py` 那侧，前端请求体不带 `model_id`）：
 * - `flux3_klein_erase`：擦除产品默认轨（`edit/RegionSelectOverlay.tsx` 模块头「产品默认轨切到 flux3_klein_erase」）；
 * - `flux3_klein_outpaint`／`sdxl_inpaint_outpaint`：扩图（`edit/mediaEditOps.ts` 的扩图体那节）；
 * - `flux3_klein_redraw`：重绘（本地轨图片编辑，卡上编辑钮）；
 * - `flux3_klein_remove_bg`：去背景默认轨（`edit/cardEdit.ts` 的 `REMOVE_BG_OPAQUE_OUTPUT_NOTE`）；
 * - `qwen_image_layered`：图层拆分（`edit/mediaEditOps.ts` P-314/P-290 那节）；
 * - `h3_r2v`：**图生视频**（H3 全能参考生视频）——它是**视频**工作流、能跑空白卡的退化
 *   形态（不带源时就是 t2v）。空白卡形态只留 `h3_t2v`（真实文生视频），视频卡的「放图」
 *   形态留待接线批次定形（`h3_r2v` 与图卡参数注册表 `cardDuration/cardParams` 的挂表是
 *   同一件事——那边按工作流 id 键，挂上才会画时长/参数 chip；本批不决定）。据此挂 t2i
 *   表豁免。
 */
const EDIT_FAMILY_EXCLUSIONS: readonly string[] = [
  "flux3_klein_erase",
  "flux3_klein_outpaint",
  "flux3_klein_redraw",
  "flux3_klein_remove_bg",
  "qwen_image_layered",
  "sdxl_inpaint_outpaint",
];

/** t2i 候选豁免（同上理由的另一半）：能跑空白卡、但不进 t2i 表的那些。
 *
 * ★ 2026-10-30 接线批：`h3_r2v` **已挂进视频 t2i 行**（用户令「和 h3_t2v 同表」），
 * 所以它不再进豁免表——豁免表空着。将来再有「能跑空白卡但暂不挂表」的工作流，
 * 在这里登记一条并写清缘由。
 */
const T2I_REVIEWED_EXCLUSIONS: readonly string[] = [];

function tableIds(table: Readonly<Record<MediaKind, readonly string[]>>): Set<string> {
  return new Set(Object.values(table).flat());
}

// ── 正向：表内每条与盘对照 ──────────────────────────────────────────────

describe("表内每条：货单在盘上、media_type 对上、source 键按状态站对边", () => {
  it("t2i 表：media_type 与行类型一致，params 无 source；本体与货单 title 都在", () => {
    for (const kind of Object.keys(CARD_T2I_WORKFLOWS) as MediaKind[]) {
      for (const workflowId of CARD_T2I_WORKFLOWS[kind]) {
        const manifest = diskManifests.get(workflowId);
        expect(manifest, `${workflowId} 的货单不在盘上`).toBeDefined();
        expect(manifest?.mediaType, `${workflowId} 的 media_type`).toBe(kind);
        expect(manifest?.params, `${workflowId} 是 t2i，货单不许声明 source`).not.toHaveProperty(
          "source",
        );
        expect(diskWorkflowIds().has(workflowId), `${workflowId} 的工作流本体不在盘上`).toBe(true);
        expect(typeof manifest?.title, `${workflowId} 的 title（显示名来自它）`).toBe("string");
      }
    }
  });

  it("i2i 表：media_type=image，params 有 source ＋ image_paths ＋ prompt（注入链三落点）", () => {
    for (const kind of Object.keys(CARD_I2I_WORKFLOWS) as MediaKind[]) {
      for (const workflowId of CARD_I2I_WORKFLOWS[kind]) {
        const manifest = diskManifests.get(workflowId);
        expect(manifest, `${workflowId} 的货单不在盘上`).toBeDefined();
        expect(manifest?.mediaType, `${workflowId} 的 media_type`).toBe(kind);
        expect(manifest?.params, `${workflowId} 是 i2i，货单必须声明 source`).toHaveProperty("source");
        expect(manifest?.params).toHaveProperty("image_paths");
        expect(manifest?.params).toHaveProperty("prompt");
        expect(diskWorkflowIds().has(workflowId), `${workflowId} 的工作流本体不在盘上`).toBe(true);
      }
    }
  });

  it("qwen_image_edit 的 image_paths 落点真实存在：load_source 是 LoadImage，输出被 image_scale 消费（非死端）", () => {
    const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
    const fileSystem = nodeProcess?.getBuiltinModule?.("fs") as NodeFileSystem | undefined;
    const moduleUrl = new URL("../../../comfyui-workflows/qwen_image_edit.json", import.meta.url);
    const path = localPathFromModuleUrl(moduleUrl);
    const workflow: unknown = JSON.parse(fileSystem?.readFileSync(path ?? "", "utf8") ?? "{}");
    const nodes = workflow as Record<string, { class_type?: string; inputs?: Record<string, unknown> }>;
    expect(nodes.load_source?.class_type).toBe("LoadImage");
    const hasConsumer = Object.values(nodes).some(
      (node) =>
        typeof node === "object" &&
        node !== null &&
        Object.values(node.inputs ?? {}).some(
          (value) => Array.isArray(value) && value[0] === "load_source",
        ),
    );
    expect(hasConsumer, "load_source 的输出没人消费＝假接线").toBe(true);
  });

  it("音频行两边都必须空（音频没有直跑口——cardGeneration 的 AUDIO_NO_PORT_REASON）", () => {
    expect(CARD_T2I_WORKFLOWS.audio).toEqual([]);
    expect(CARD_I2I_WORKFLOWS.audio).toEqual([]);
  });

  it("两张表内部无重复 id（同一工作流挂两行＝选它的语义没人答得上来）", () => {
    for (const table of [CARD_T2I_WORKFLOWS, CARD_I2I_WORKFLOWS]) {
      const ids = tableIds(table);
      expect(ids.size).toBe(Object.values(table).flat().length);
    }
  });
});

// ── 反向：盘上合格工作流不许漏挂 ────────────────────────────────────────

describe("反向：盘上合格工作流不在表里 ⇒ 红", () => {
  it("t2i 候选全集（− t2i 豁免）＝t2i 表（新加一条 prompt 驱动、无 source 的工作流而不挂表 ⇒ 这条红）", () => {
    const candidates = [...diskManifests.keys()]
      .filter((workflowId) => isT2iCandidate(workflowId))
      .filter((workflowId) => !T2I_REVIEWED_EXCLUSIONS.includes(workflowId))
      .sort();
    expect(candidates).toEqual([...tableIds(CARD_T2I_WORKFLOWS)].sort());
  });

  it("★ 视频 t2i 行＝h3_t2v ＋ h3_r2v（2026-10-30 用户令：r2v 与 t2v 同表）", () => {
    expect(CARD_T2I_WORKFLOWS.video).toEqual(["h3_t2v", "h3_r2v"]);
    // 两条都在盘上、都是 video、都不吃 source（空白卡可列的前提）。
    for (const workflowId of CARD_T2I_WORKFLOWS.video) {
      const manifest = diskManifests.get(workflowId);
      expect(manifest?.mediaType).toBe("video");
      expect(manifest?.params).not.toHaveProperty("source");
    }
  });

  it("i2i 候选（基判据 − 编辑族豁免）＝i2i 表", () => {
    const candidates = [...diskManifests.keys()]
      .filter((workflowId) => isI2iBaseCandidate(workflowId))
      .filter((workflowId) => !EDIT_FAMILY_EXCLUSIONS.includes(workflowId))
      .sort();
    expect(candidates).toEqual([...tableIds(CARD_I2I_WORKFLOWS)].sort());
  });

  it("★ 豁免表不许过期：每条豁免必须仍命中它那道基判据（编辑/新工作流换轨后旧豁免要清）", () => {
    for (const workflowId of EDIT_FAMILY_EXCLUSIONS) {
      expect(
        isI2iBaseCandidate(workflowId),
        `豁免 ${workflowId} 已不满足 i2i 基判据——编辑轨换工作流了就把它从豁免表删掉`,
      ).toBe(true);
    }
    for (const workflowId of T2I_REVIEWED_EXCLUSIONS) {
      expect(
        isT2iCandidate(workflowId),
        `豁免 ${workflowId} 已不满足 t2i 候选判据——工作流换轨了就把它从豁免表删掉`,
      ).toBe(true);
    }
  });

  it("两表互不重叠（同一工作流既是 t2i 又是 i2i ＝状态判据自相矛盾）", () => {
    const t2i = tableIds(CARD_T2I_WORKFLOWS);
    const i2i = tableIds(CARD_I2I_WORKFLOWS);
    for (const workflowId of i2i) {
      expect(t2i.has(workflowId), `${workflowId} 同时挂在两张表里`).toBe(false);
    }
  });
});

// ── resolveCardModelOptions：过滤判据这一格 ─────────────────────────────

describe("resolveCardModelOptions：按状态过滤盘上清单", () => {
  const option = (workflowId: string, mediaType: string, displayName: string) => ({
    workflowId,
    displayName,
    mediaType,
  });

  it("空白图片卡：只留 t2i 表内、且 mediaType 对得上的行", () => {
    const workflows = [
      option("flux3_klein_t2i", "image", "出图（FLUX3 Klein）"),
      option("qwen_image_edit", "image", "重绘（Qwen）"),
      option("h3_t2v", "video", "H3 文生视频"),
      option("qwen_image_layered", "image", "图层拆分"),
    ];
    const options = resolveCardModelOptions("image", false, workflows);
    expect(options.map((row) => row.workflowId)).toEqual(["flux3_klein_t2i"]);
  });

  it("已放图的图片卡：只留 i2i 表内的行（编辑族被表挡在外面）", () => {
    const workflows = [
      option("qwen_image_edit", "image", "重绘（Qwen）"),
      option("qwen_image_layered", "image", "图层拆分"),
      option("flux3_klein_t2i", "image", "出图（FLUX3 Klein）"),
    ];
    const options = resolveCardModelOptions("image", true, workflows);
    expect(options.map((row) => row.workflowId)).toEqual(["qwen_image_edit"]);
  });

  it("E96：已有视频的视频卡仍列 h3_t2v/h3_r2v，不被空 i2i 表吞掉", () => {
    const workflows = [
      option("h3_t2v", "video", "H3 文生视频"),
      option("h3_r2v", "video", "H3 全能参考"),
      option("qwen_image_edit", "image", "Qwen 图片编辑"),
    ];
    const options = resolveCardModelOptions("video", true, workflows);
    expect(options.map((row) => row.workflowId)).toEqual(["h3_t2v", "h3_r2v"]);
  });

  it("mediaType 对不上的行不算（表挂错了媒种也不放行——同一把尺子再挡一道）", () => {
    const workflows = [option("flux3_klein_t2i", "video", "标错媒种的行")];
    expect(resolveCardModelOptions("image", false, workflows)).toEqual([]);
    expect(resolveCardModelOptions("video", false, workflows)).toEqual([]);
  });

  it("mediaType 缺声明（null）的行不算——没有声明就没有可开的卡（generationTaskNodeTypeForMediaType 同判据）", () => {
    const rows = [{ workflowId: "flux3_klein_t2i", displayName: "没声明的行", mediaType: null }];
    expect(resolveCardModelOptions("image", false, rows)).toEqual([]);
  });
});
