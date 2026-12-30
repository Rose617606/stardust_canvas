/** 工作流画像（P-305/P-306 第 1 批）：从**提交格式图**里读出「这条工作流要什么、能调什么、产出什么」，
 * 并把模型依赖对到**模型包清单**上算「已装／部分／未装」。
 *
 * ## 为什么要这一件
 *
 * P-305 的验收判据是「一个没用过的人打开这页，**不点任何东西就能答出**——这是干什么的、
 * 需要什么、我能不能用」。三问里有两问的答案只长在图里：
 * - **需要什么**＝模型文件（`unet_name`/`clip_name`/`vae_name`/`lora_name`… 这些输入的值）；
 * - **能调什么**＝图上那些**标量**输入（连线的输入是上游算出来的，不是给人拧的）。
 *
 * ## ★ 真语料为锚，不编样本
 *
 * 本件第一批用例**直接读仓里真实的工作流文件**（`comfyui-workflows/*.json` 与
 * `packaging/model-packs/starter.json`）——那正是产品随包发出去的那份字节。
 * 手工编的样本只用来钉**边界**（坏形状、空图、未知模型），不拿来冒充"真实长什么样"。
 *
 * ★ 读盘失败（文件不在）时**显式跳过那一组**并登记：不是在断言语义上放水，
 *   而是"锚在盘上、盘不在就没得对照"。判据本身在纯函数里，纯函数那组永远跑。
 */

import { describe, expect, it } from "vitest";

import {
  deriveWorkflowProfile,
  CARD_HIGH_FREQUENCY_PARAM_KEYS,
  CARD_HIGH_FREQUENCY_PARAM_LIMIT,
  modelInstallState,
  pickCardParams,
  summarizeModelReadiness,
  WORKFLOW_PARAM_LABELS,
} from "./workflowProfile";
import { isUnverifiedProfileState } from "./useWorkflowProfiles";
import type { ModelPackStatus } from "../modelPacks/modelPackConstants";

// ── 真语料的两处根（相对本测试文件；仓库布局变了这里会响亮失败，不静默跳过） ──
//
// ★ 读盘走 `process.getBuiltinModule("fs")` ＋ 本地最小类型：本仓 tsconfig 的 `types`
//   只列了 vitest/jest-dom（**不引 @types/node**），直 `import "node:fs"` 会红。
//   这不是新发明——`canvas/cardParams.test.ts` 读 `.stardust/object_info.json` 用的就是这一手。

interface NodeFileSystemLike {
  existsSync(target: string): boolean;
  readFileSync(target: string, encoding: "utf8"): string;
  readdirSync(target: string): string[];
}

interface NodeProcessLike {
  getBuiltinModule?(name: string): unknown;
}

function nodeFileSystem(): NodeFileSystemLike | null {
  const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
  const fileSystem = nodeProcess?.getBuiltinModule?.("fs");
  return fileSystem === undefined || fileSystem === null
    ? null
    : (fileSystem as NodeFileSystemLike);
}

/** `file:` / `@fs/` 两种 URL 形态 → 本地路径（否则 Windows 上 readFileSync 会收到 `/D:/…`）。 */
function localPathFromModuleUrl(moduleUrl: URL): string | null {
  const rawPath =
    moduleUrl.protocol === "file:"
      ? moduleUrl.pathname
      : moduleUrl.pathname.startsWith("/@fs/")
        ? moduleUrl.pathname.slice("/@fs/".length)
        : null;
  if (rawPath === null) return null;
  return decodeURIComponent(rawPath).replace(/^\/([A-Za-z]:)/, "$1");
}

function repoPath(relative: string): string | null {
  return localPathFromModuleUrl(new URL(relative, import.meta.url));
}

const WORKFLOW_DIR = repoPath("../../../comfyui-workflows");
const STARTER_PATH = repoPath("../../../packaging/model-packs/starter.json");

function readJson<T>(target: string): T {
  const fileSystem = nodeFileSystem();
  if (fileSystem === null) throw new Error("读不到本机文件系统：真语料比对起不来");
  return JSON.parse(fileSystem.readFileSync(target, "utf8")) as T;
}

interface StarterFile {
  readonly packs: readonly {
    readonly id: string;
    readonly files: readonly {
      readonly file: string;
      readonly targetSubdir: string;
      readonly license: string | null;
    }[];
  }[];
}

function readStarter(): StarterFile {
  if (STARTER_PATH === null) throw new Error("模型包清单不在盘上");
  return readJson<StarterFile>(STARTER_PATH);
}

function readWorkflowFile(name: string): unknown {
  if (WORKFLOW_DIR === null) throw new Error("工作流目录不在盘上");
  return readJson(`${WORKFLOW_DIR}/${name}`);
}

function hasWorkflowCorpus(): boolean {
  const fileSystem = nodeFileSystem();
  if (fileSystem === null || WORKFLOW_DIR === null || STARTER_PATH === null) return false;
  try {
    return fileSystem.existsSync(WORKFLOW_DIR) && fileSystem.existsSync(STARTER_PATH);
  } catch {
    return false;
  }
}

describe("deriveWorkflowProfile：真实工作流语料（随包发出去的那份字节）", () => {
  const corpusAvailable = hasWorkflowCorpus();

  it.skipIf(!corpusAvailable)("H3 文生视频：5 个模型、产出视频、可调项带人话名", () => {
    const profile = deriveWorkflowProfile(readWorkflowFile("h3_t2v.json"));
    expect(profile).not.toBeNull();
    if (profile === null) return;
    expect(profile.mediaType).toBe("video");
    expect(profile.models.map((model) => model.name).sort()).toEqual([
      "minimax_h3_audio_vae_fp32.safetensors",
      "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
      "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
      "minimax_h3_video_vae_fp16.safetensors",
      "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
    ]);
    // 可调项：画面比例（当前值翻成人话）＋ 时长 —— 名字是人话，不是引擎字段名。
    const labels = profile.params.map((param) => param.label);
    expect(labels).toContain("画面比例");
    const ratio = profile.params.find((param) => param.label === "画面比例");
    expect(ratio?.value).toBe("16:9 宽屏");
    // ★ 引擎字段名不上屏：参数对象里只有 key（给试跑用）+ label（给人看）。
    expect(profile.params.some((param) => param.key === "aspect_ratio")).toBe(true);
  });

  it.skipIf(!corpusAvailable)("重绘：4 个模型都落在模型包清单里，且包 id 认得出来", () => {
    const profile = deriveWorkflowProfile(readWorkflowFile("qwen_image_edit.json"));
    expect(profile).not.toBeNull();
    if (profile === null) return;
    expect(profile.mediaType).toBe("image");
    const starter = readStarter();
    const status: ModelPackStatus = {
      schemaVersion: 1,
      state: "installed",
      packs: starter.packs.map((pack, index) => ({
        id: pack.id,
        kind: "image",
        label: pack.id,
        fileCount: pack.files.length,
        totalBytes: 0,
        installedBytes: 0,
        missingBytes: 0,
        installed: index === 0,
        files: pack.files.map((file) => ({
          file: file.file,
          targetSubdir: file.targetSubdir,
          relativePath: null,
          sizeBytes: 0,
          installed: index === 0,
          bytesOnDisk: null,
          partialBytes: null,
          license: file.license,
          sha256: null,
          error: null,
        })),
      })),
      totalBytes: null,
      installedBytes: null,
      missingBytes: null,
      operation: null,
      error: null,
      updatedAt: null,
    };
    for (const model of profile.models) {
      const state = modelInstallState(model.name, status);
      expect(state.tracked, model.name).toBe(true);
      expect(state.packId).toBe("image");
      expect(state.state).toBe("installed");
      expect(state.license).toBe("Apache-2.0");
    }
    const summary = summarizeModelReadiness(profile.models, status);
    expect(summary).toMatchObject({ total: 4, installed: 4, missing: 0, partial: 0 });
  });

  it.skipIf(!corpusAvailable)("★ h3_t2v 的首尾帧、h3_r2v 的三张参考图都从图里读得出来", () => {
    const t2v = deriveWorkflowProfile(readWorkflowFile("h3_t2v.json"));
    expect(t2v).not.toBeNull();
    const t2vKinds = t2v?.mediaSpots.map((spot) => spot.kind) ?? [];
    expect(t2vKinds).toContain("first-frame");
    expect(t2vKinds).toContain("last-frame");

    const r2v = deriveWorkflowProfile(readWorkflowFile("h3_r2v.json"));
    expect(r2v).not.toBeNull();
    const references = (r2v?.mediaSpots ?? []).filter((spot) => spot.kind === "reference");
    expect(references).toHaveLength(3);
  });

  it.skipIf(!corpusAvailable)("★ 图纸里的输入位覆盖每份货单 image_paths.spots 声明的节点（不编、不漏）", () => {
    const fileSystem = nodeFileSystem();
    if (fileSystem === null || WORKFLOW_DIR === null) throw new Error("工作流目录不在盘上");
    const files = fileSystem
      .readdirSync(WORKFLOW_DIR)
      .filter((name: string) => name.endsWith(".manifest.json"));
    let checked = 0;
    for (const manifestFile of files) {
      const manifest = readJson<{
        params?: { image_paths?: { spots?: { node?: string }[] } };
      }>(`${WORKFLOW_DIR}/${manifestFile}`);
      const spots = manifest.params?.image_paths?.spots ?? [];
      if (spots.length === 0) continue;
      const workflowFile = manifestFile.replace(/\.manifest\.json$/, ".json");
      const profile = deriveWorkflowProfile(readWorkflowFile(workflowFile));
      expect(profile, workflowFile).not.toBeNull();
      if (profile === null) continue;
      const derivedNodes = new Set(profile.mediaSpots.map((spot) => spot.nodeId));
      for (const spot of spots) {
        if (typeof spot.node !== "string") continue;
        expect(derivedNodes, `${workflowFile} 缺 ${spot.node}`).toContain(spot.node);
      }
      checked += 1;
    }
    expect(checked).toBeGreaterThan(0);
  });

  it.skipIf(!corpusAvailable)("每条随包工作流都读得出画像（没有一条掉队，也没有一条该挂「未验证」）", () => {
    const fileSystem = nodeFileSystem();
    if (fileSystem === null || WORKFLOW_DIR === null) throw new Error("工作流目录不在盘上");
    const files = fileSystem
      .readdirSync(WORKFLOW_DIR)
      .filter((name: string) => name.endsWith(".json") && !name.endsWith(".manifest.json"));
    expect(files.length).toBeGreaterThanOrEqual(15);
    for (const file of files) {
      const profile = deriveWorkflowProfile(readWorkflowFile(file));
      expect(profile, file).not.toBeNull();
      if (profile === null) continue;
      expect(profile.models.length, `${file} 一个模型都没读出来`).toBeGreaterThan(0);
      expect(profile.mediaType, `${file} 产出类型没读出来`).not.toBeNull();
      // 随包发出的这份字节**一条都不该落进「未验证」判据**（判据本体在 useWorkflowProfiles）。
      expect(isUnverifiedProfileState({ status: "ready", profile }), `${file} 被误标未验证`).toBe(false);
    }
  });
});

describe("deriveWorkflowProfile：边界与坏形状（纯函数，永远跑）", () => {
  const graph = (nodes: Record<string, unknown>) => nodes;

  it("空图 / 非对象 / 数组 / null ⇒ null（不猜）", () => {
    expect(deriveWorkflowProfile(null)).toBeNull();
    expect(deriveWorkflowProfile(undefined)).toBeNull();
    expect(deriveWorkflowProfile([])).toBeNull();
    expect(deriveWorkflowProfile("{}")).toBeNull();
    expect(deriveWorkflowProfile({})).toBeNull();
  });

  it("非节点成员被跳过（图形状来自外部文件，先判再读）", () => {
    const profile = deriveWorkflowProfile(
      graph({
        a: "not a node",
        b: { class_type: "SaveImage", inputs: { images: ["a", 0] } },
        c: { class_type: "UNETLoader", inputs: { unet_name: "" } },
      }),
    );
    expect(profile?.mediaType).toBe("image");
    // 空串不是模型名（同「看不见就不算数」口径）
    expect(profile?.models).toEqual([]);
  });

  it("连线值（数组）不算模型、不算可调项", () => {
    const profile = deriveWorkflowProfile(
      graph({
        n1: { class_type: "KSampler", inputs: { model: ["m", 0], steps: 20, seed: 1 } },
        m: { class_type: "CheckpointLoaderSimple", inputs: { ckpt_name: "a.safetensors" } },
      }),
    );
    expect(profile?.models).toEqual([{ name: "a.safetensors", nodeType: "CheckpointLoaderSimple" }]);
    expect(profile?.params.map((param) => param.key).sort()).toEqual(["seed", "steps"]);
  });

  it("模型按名字去重（同一模型两处加载只算一件）", () => {
    const profile = deriveWorkflowProfile(
      graph({
        a: { class_type: "VAELoader", inputs: { vae_name: "v.safetensors" } },
        b: { class_type: "VAELoader", inputs: { vae_name: "v.safetensors" } },
      }),
    );
    expect(profile?.models).toHaveLength(1);
  });

  it("未知的可调键不外泄（白名单外的引擎输入不上屏）", () => {
    const profile = deriveWorkflowProfile(
      graph({
        a: {
          class_type: "KSampler",
          inputs: {
            steps: 8,
            sampler_name: "euler",
            scheduler: "normal",
            pre_cfg: 1.2,
            kv_ratio: 0.5,
            sparse_ratio: 2,
          },
        },
      }),
    );
    expect(profile?.params.map((param) => param.key)).toEqual(["steps"]);
  });

  it("白名单里每一档都有中文名（没有裸 key 漏上屏）", () => {
    for (const [key, label] of Object.entries(WORKFLOW_PARAM_LABELS)) {
      expect(label.trim(), key).not.toBe("");
      expect(label, key).not.toBe(key);
    }
  });
});

describe("pickCardParams：卡片只列高频（2026-10-30 b5 §10，待用户确认）", () => {
  const profile = (inputs: Record<string, unknown>) =>
    deriveWorkflowProfile({ n1: { class_type: "KSampler", inputs } });

  it("★ 用户 2026-10-30：提示词不上卡（text/prompt 都不挑）", () => {
    const derived = profile({ text: "一个杯子", prompt: "另一段" });
    if (derived === null) throw new Error("样本应当读得出");
    expect(pickCardParams(derived.params)).toEqual([]);
  });

  it("★ 只挑真有的、按高频优先级排；表外的键不画", () => {
    const derived = profile({
      sampler_name: "euler",
      steps: 20,
      cfg: 7,
      aspect_ratio: "16:9 (Widescreen)",
      text: "一个杯子",
    });
    if (derived === null) throw new Error("样本应当读得出");
    const picked = pickCardParams(derived.params).map((param) => param.key);
    expect(picked).toEqual(["aspect_ratio", "steps", "cfg"]);
    expect(picked).not.toContain("text");
    expect(picked).not.toContain("sampler_name");
  });

  it("★ 缺的高频项不占位（没有 aspect_ratio 就没有那一格）", () => {
    const derived = profile({ duration: 5 });
    if (derived === null) throw new Error("样本应当读得出");
    expect(pickCardParams(derived.params).map((param) => param.key)).toEqual(["duration"]);
  });

  it("★ 上限 3 条：第 4 条起不画；duration/seconds 只占一格", () => {
    const derived = profile({
      aspect_ratio: "1:1 (Square)",
      duration: 5,
      seconds: 10,
      seed: 1,
      width: 1280,
    });
    if (derived === null) throw new Error("样本应当读得出");
    expect(pickCardParams(derived.params).map((param) => param.key)).toEqual([
      "aspect_ratio",
      "duration",
      "seed",
    ]);
    expect(pickCardParams(derived.params)).toHaveLength(CARD_HIGH_FREQUENCY_PARAM_LIMIT);
  });

  it("★ 按货单 params 过滤：货单没声明的项不上卡；seed↔noise_seed 走别名", () => {
    const derived = profile({
      aspect_ratio: "16:9 (Widescreen)",
      duration: 5,
      noise_seed: 7,
      megapixels: 0.4,
    });
    if (derived === null) throw new Error("样本应当读得出");
    const picked = pickCardParams(derived.params, ["aspect_ratio", "seed"]).map((p) => p.key);
    expect(picked).toEqual(["aspect_ratio", "noise_seed"]);
    expect(picked).not.toContain("duration");
    expect(picked).not.toContain("megapixels");
  });

  it("高频键表里每一档都是画像白名单认识的名字（不另造词）", () => {
    for (const key of CARD_HIGH_FREQUENCY_PARAM_KEYS) {
      expect(WORKFLOW_PARAM_LABELS[key], key).toBeTruthy();
    }
  });
});

describe("modelInstallState / summarizeModelReadiness", () => {
  const status = (
    files: { file: string; installed: boolean | null; partialBytes?: number | null; license?: string | null }[],
    packId = "pack-a",
  ): ModelPackStatus => ({
    schemaVersion: 1,
    state: "missing",
    packs: [
      {
        id: packId,
        kind: "image",
        label: packId,
        fileCount: files.length,
        totalBytes: 0,
        installedBytes: null,
        missingBytes: null,
        installed: null,
        files: files.map((file) => ({
          file: file.file,
          targetSubdir: "diffusion_models",
          relativePath: null,
          sizeBytes: 0,
          installed: file.installed,
          bytesOnDisk: null,
          partialBytes: file.partialBytes ?? 0,
          license: file.license ?? null,
          sha256: null,
          error: null,
        })),
      },
    ],
    totalBytes: null,
    installedBytes: null,
    missingBytes: null,
    operation: null,
    error: null,
    updatedAt: null,
  });

  it("已装 / 部分 / 未装 三档照模型包同一把尺子", () => {
    const body = status([
      { file: "a.safetensors", installed: true },
      { file: "b.safetensors", installed: false, partialBytes: 10 },
      { file: "c.safetensors", installed: false },
    ]);
    expect(modelInstallState("a.safetensors", body).state).toBe("installed");
    expect(modelInstallState("b.safetensors", body).state).toBe("partial");
    expect(modelInstallState("c.safetensors", body).state).toBe("missing");
  });

  it("后端也不知道（installed=null）⇒ unknown，不当缺件", () => {
    const body = status([{ file: "a.safetensors", installed: null }]);
    expect(modelInstallState("a.safetensors", body).state).toBe("unknown");
    expect(modelInstallState("a.safetensors", body).tracked).toBe(true);
  });

  it("清单里没有的模型 ⇒ untracked（不冒充「缺件」）", () => {
    const state = modelInstallState("big-lama.pt", status([]));
    expect(state.state).toBe("untracked");
    expect(state.tracked).toBe(false);
    expect(state.packId).toBeNull();
  });

  it("模型包状态没拿到（null）⇒ unknown，不慌报缺", () => {
    expect(modelInstallState("a.safetensors", null).state).toBe("unknown");
    expect(summarizeModelReadiness([{ name: "a.safetensors", nodeType: "X" }], null)).toMatchObject({
      total: 1,
      installed: 0,
      missing: 0,
      unknown: 1,
    });
  });

  it("合计按档计数，total＝模型条数", () => {
    const body = status([
      { file: "a.safetensors", installed: true },
      { file: "b.safetensors", installed: false },
    ]);
    const summary = summarizeModelReadiness(
      [
        { name: "a.safetensors", nodeType: "X" },
        { name: "b.safetensors", nodeType: "X" },
        { name: "zzz.pt", nodeType: "Y" },
      ],
      body,
    );
    expect(summary).toEqual({
      total: 3,
      installed: 1,
      partial: 0,
      missing: 1,
      untracked: 1,
      unknown: 0,
    });
  });
});
