/** D 族媒体编辑「卡片那一格判断」—— 单元测（2026-10-11 链B·B14）。
 *
 * 钉的是**判据这一头**：哪张卡上挂哪条、点了发什么体、哪几条禁用及为什么。
 * 传输面（打哪条 URL、体键白名单）在 `mediaEditApi.test.ts`；卡片上屏在
 * `nodes/MediaNode.edit.test.tsx`。
 *
 * 期望值全部来自后端 DTO 表与实读（坐标逐条写在 `mediaEditOps.ts` 头注里），
 * 不来自我们的实现反推。
 */

import { describe, expect, it } from "vitest";
import {
  ASR_LANGUAGES,
  ASR_LANGUAGE_LABELS,
  CARD_IMAGE_MEDIA_EDIT_OPS,
  CARD_VIDEO_EDIT_OPS,
  DEFAULT_ASR_LANGUAGE,
  MEDIA_EDIT_LABELS,
  MOVE_OBJECT_DISABLED_REASON,
  MOVE_OBJECT_ENABLED,
  attachOutpaintPrompt,
  buildAsrCardRequest,
  buildLayerDecomposeCardBody,
  buildMoveObjectCardBody,
  buildOutpaintCardBody,
  buildRedrawCardBody,
  buildSuperResolutionCardBody,
  buildTextEditCardBody,
  defaultLipSyncFilename,
  defaultSuperResolutionResolution,
  isVideoUpscaleEligible,
  REDRAW_SOURCE_MAX_LONG_EDGE,
  redrawDownscaleDoneNotice,
  redrawDownscaleRunningSuffix,
  redrawDownscaleSentence,
  resolveCardMediaEdit,
  resolveCardVideoEdit,
  withRedrawDownscaleIgnored,
} from "./mediaEditOps";
import {
  ASR_MEDIAKIT_API_PATH,
  ASR_WHISPER_API_PATH,
  DEFAULT_MOVE_OBJECT_RESOLUTION,
  EXTRACT_AUDIO_API_PATH,
  VIDEO_UPSCALE_API_PATH,
  LAYER_DECOMPOSE_API_PATH,
  MOVE_OBJECT_API_PATH,
  MOVE_OBJECT_PROMPT_MAX_LENGTH,
  OUTPAINT_API_PATH,
  REDRAW_API_PATH,
  SUPER_RESOLUTION_API_PATH,
  TEXT_EDIT_API_PATH,
} from "./mediaEditApi";

const IMAGE_CARD = { id: "img-9", type: "image", data: { name: "图", path: "media/a.png" } };
const VIDEO_CARD = { id: "vid-3", type: "video", data: { name: "片", path: "media/clip.mp4" } };

describe("resolveCardMediaEdit：图片卡上那四条（图层拆分／重绘／扩图／移物）", () => {
  it("★ P-318：图层拆分 opens-dialog（→ `LayerDecomposePrompt`）；直发把 prompt 钉死空串，退役", () => {
    // ⚑ 2026-10-27 订正（纪律 #35 划掉不删）：原写 ~~「ready，体＝hook 那四格
    // （prompt 恒在、缺省空串）」~~——那一格把 `prompt` 写死 `""`，用户永远用不到
    // 自己的拆分指令（P-318 关①③双断）。这一条的交互型就是 `opens_dialog`
    // （弹 `LayerDecomposePrompt`：提示词/提交/关闭），
    // 点开先写提示词再提交才是正确对位。
    const plan = resolveCardMediaEdit(IMAGE_CARD, "layer-decompose");
    expect(plan).toEqual({
      state: "opens-dialog",
      op: "layer-decompose",
      interaction: "opens_dialog",
      path: LAYER_DECOMPOSE_API_PATH,
      sourcePath: "media/a.png",
      sourceNodeId: "img-9",
    });
  });

  it("★ P-318：图层拆分路径不是工作区相对路径 ⇒ blocked（与另三条同一条判据）", () => {
    const plan = resolveCardMediaEdit(
      { id: "img-9", type: "image", data: { path: "https://x/a.png" } },
      "layer-decompose",
    );
    expect(plan.state).toBe("blocked");
  });

  it("★ 移物：opens-dialog（2026-10-19 方向变更：单图＋位置描述；两图语义作废）", () => {
    // ⚑ 2026-10-19 订正（纪律 #35 划掉不删）：本行原断言 blocked，理由＝
    // 「缺框选＋选区示意图」。用户定稿改成**文字描述位置＋单图**（不再需要
    // 选区示意图）⇒ 判据从 blocked 改判 `opens-dialog`，旧判词
    // `MOVE_OBJECT_NEEDS_REGION_REASON` 退役。两图语义的撤法登记在
    // `mediaEditOps.ts` 的移物那一节。
    expect(resolveCardMediaEdit(IMAGE_CARD, "move-object")).toEqual({
      state: "opens-dialog",
      op: "move-object",
      interaction: "opens_dialog",
      path: MOVE_OBJECT_API_PATH,
      sourcePath: "media/a.png",
      sourceNodeId: "img-9",
    });
    // 另两条交互式的判据不动（2026-10-14 框选包／扩图包）。
    expect(resolveCardMediaEdit(IMAGE_CARD, "redraw").state).toBe("opens-mode");
    const outpaint = resolveCardMediaEdit(IMAGE_CARD, "outpaint");
    expect(outpaint.state).toBe("opens-mode");
  });

  it("★ 移物：路径不是工作区相对路径 ⇒ blocked（与另两条同一条判据）", () => {
    const plan = resolveCardMediaEdit(
      { id: "img-9", type: "image", data: { path: "https://x/a.png" } },
      "move-object",
    );
    expect(plan.state).toBe("blocked");
  });

  it("★ 文字编辑（E96-Ⅶ-18）：opens-mode 开框选层（框可选）", () => {
    // 与重绘同一层（它要的也是"图上框出来"），差别只在这条口的框是**可选**的、
    // 提示词里写的是"改成什么"。路径判据与另两条逐字同形。
    expect(resolveCardMediaEdit(IMAGE_CARD, "text-edit")).toEqual({
      state: "opens-mode",
      op: "text-edit",
      interaction: "opens_mode",
      path: TEXT_EDIT_API_PATH,
      sourcePath: "media/a.png",
      sourceNodeId: "img-9",
    });
    expect(
      resolveCardMediaEdit(
        { id: "img-9", type: "image", data: { path: "https://x/a.png" } },
        "text-edit",
      ).state,
    ).toBe("blocked");
  });

  it("不是图片卡（任务卡／视频卡）⇒ 五条都不挂", () => {
    for (const op of CARD_IMAGE_MEDIA_EDIT_OPS) {
      expect(resolveCardMediaEdit({ id: "t", type: "image", data: { model_id: "wf" } }, op).state).toBe(
        "not-an-image-card",
      );
      expect(resolveCardMediaEdit(VIDEO_CARD, op).state).toBe("not-an-image-card");
    }
  });
});

// ══════════════════════════════════════════════════════════════════════
// 图层拆分请求体（P-318 立；P-370／P-371／P-372 改，2026-10-29）。
//
// - P-370／P-371：拆分描述＝**卡面「提示词」的当前草稿**，且**必填**——空/纯空白
//   在本地就抛（不发请求）；「留空＝自动识别」那句承诺已撤（E95 空串产出全透明）。
// - P-314：第五格 `largest_size`（640 是工作流现值，1024／1360 是清晰档）。
// - P-372：第六格 `layers`（2–16384 的整数；对话框给 2/3/4/5 四档快捷值）。
//
// 客户端白名单 `LAYER_DECOMPOSE_KEYS` 与后端 `LAYER_DECOMPOSE_FIELDS` 一一对应。
// ══════════════════════════════════════════════════════════════════════

describe("buildLayerDecomposeCardBody：图层拆分请求体", () => {
  it("★ 用户写的字进 prompt 原样发（trim 过）＋ 两格参数逐值进体", () => {
    const body = buildLayerDecomposeCardBody({
      nodeId: "img-7",
      imagePath: "media/p.png",
      prompt: "  把人物和背景分开  ",
      largestSize: 640,
      layers: 2,
    });
    expect(body).toEqual({
      image_path: "media/p.png",
      prompt: "把人物和背景分开",
      largest_size: 640,
      layers: 2,
      source_node_id: "img-7",
      filename: "layer-decompose-img-7",
    });
  });

  it("★ P-371：提示词空串 ⇒ 本地抛错（不再发空串让模型自己猜）", () => {
    expect(() =>
      buildLayerDecomposeCardBody({
        nodeId: "img-7",
        imagePath: "media/p.png",
        prompt: "",
        largestSize: 640,
        layers: 2,
      }),
    ).toThrow(/提示词/);
  });

  it("★ P-371：纯空白同样抛（trim 口径与界面上那条禁用同一份判据）", () => {
    expect(() =>
      buildLayerDecomposeCardBody({
        nodeId: "img-7",
        imagePath: "media/p.png",
        prompt: "   \n  ",
        largestSize: 640,
        layers: 2,
      }),
    ).toThrow(/提示词/);
  });

  it("★ P-314：长边尺寸逐值进体（largest_size）——三个档位都要原样发", () => {
    for (const largestSize of [640, 1024, 1360] as const) {
      const body = buildLayerDecomposeCardBody({
        nodeId: "img-7",
        imagePath: "media/p.png",
        prompt: "拆人物和背景",
        largestSize,
        layers: 2,
      });
      expect(body.largest_size).toBe(largestSize);
    }
  });

  it("★ P-372：图层数逐值进体（layers）——对话框四档都要原样发", () => {
    for (const layers of [2, 3, 4, 5] as const) {
      const body = buildLayerDecomposeCardBody({
        nodeId: "img-7",
        imagePath: "media/p.png",
        prompt: "拆人物和背景",
        largestSize: 640,
        layers,
      });
      expect(body.layers).toBe(layers);
    }
  });

  it("★ P-314 防御：长边尺寸不是 1–16384 的整数 ⇒ 本地拦下（不把坏值送进工作流）", () => {
    for (const bad of [0, -1, 1.5, Number.NaN, 16385]) {
      expect(() =>
        buildLayerDecomposeCardBody({
          nodeId: "img-7",
          imagePath: "media/p.png",
          prompt: "拆人物和背景",
          largestSize: bad,
          layers: 2,
        }),
      ).toThrow(/largest_size/);
    }
  });

  it("★ P-372 防御：图层数不是 2–16384 的整数 ⇒ 本地拦下（后端同一域）", () => {
    for (const bad of [0, 1, -1, 1.5, Number.NaN, 16385]) {
      expect(() =>
        buildLayerDecomposeCardBody({
          nodeId: "img-7",
          imagePath: "media/p.png",
          prompt: "拆人物和背景",
          largestSize: 640,
          layers: bad,
        }),
      ).toThrow(/layers/);
    }
  });

  it("★ 防御：源图路径为空 ⇒ 本地把话说清（不浪费一次 400 往返）", () => {
    expect(() =>
      buildLayerDecomposeCardBody({
        nodeId: "img-7",
        imagePath: "  ",
        prompt: "x",
        largestSize: 640,
        layers: 2,
      }),
    ).toThrow(/image_path/);
  });
});

// ══════════════════════════════════════════════════════════════════════
// 扩图接前端（2026-10-14）：判据由 blocked 改 `opens-mode`，体构造那层落到本件。
// 几何在 `outpaintGeometry.test.ts`、合成在 `outpaintComposite.test.ts`、
// 上屏与开层后的确认回链在 `OutpaintModeOverlay.test.tsx` 与
// `nodes/MediaNode.edit.test.tsx`。
// ══════════════════════════════════════════════════════════════════════

const OUTPAINT_CARD = {
  id: "img-9",
  type: "image",
  data: { name: "图", path: "media/a.png", width: 1024, height: 768 },
};

describe("resolveCardMediaEdit：扩图那一格（交互型 opens_mode）", () => {
  it("★ ready 形态＝opens-mode（不是 instant，也不是 blocked）", () => {
    const plan = resolveCardMediaEdit(OUTPAINT_CARD, "outpaint");
    expect(plan).toEqual({
      state: "opens-mode",
      op: "outpaint",
      interaction: "opens_mode", // 逐字引述（outpaint: "opens_mode"）
      path: OUTPAINT_API_PATH,
      sourcePath: "media/a.png",
      sourceNodeId: "img-9",
    });
  });

  it("★ 路径不是工作区相对路径 ⇒ blocked（这一格回 invalid_path）", () => {
    const plan = resolveCardMediaEdit(
      { id: "img-9", type: "image", data: { path: "https://x/a.png" } },
      "outpaint",
    );
    expect(plan.state).toBe("blocked");
  });

  it("不发明：非图片卡／无 path ⇒ 仍是 not-an-image-card（不因扩图破例）", () => {
    expect(
      resolveCardMediaEdit({ id: "t", type: "image", data: { model_id: "wf" } }, "outpaint").state,
    ).toBe("not-an-image-card");
    expect(resolveCardMediaEdit(VIDEO_CARD, "outpaint").state).toBe("not-an-image-card");
  });
});

describe("buildOutpaintCardBody：产出请求体那一层（P-252：原图 ＋ 四个 offsets）", () => {
  const OFFSETS = { left: 64, top: 16, right: 128, bottom: 32 };

  it("★ 九键逐字；aspect_ratio＝最终画布宽高比（DTO 必填）；resolution 固定 2K", () => {
    expect(
      buildOutpaintCardBody({
        nodeId: "img-9",
        imageDataUri: "data:image/png;base64,AAAA",
        offsets: OFFSETS,
        targetWidth: 1536,
        targetHeight: 1024,
      }),
    ).toEqual({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      aspect_ratio: 1.5,
      source_node_id: "img-9",
      filename: "outpaint-img-9",
      offset_left: 64,
      offset_top: 16,
      offset_right: 128,
      offset_bottom: 32,
    });
  });

  it("★ 只发白名单那九键（多一个都 400 —— DTO 是 OUTPAINT_FIELDS）", () => {
    const body = buildOutpaintCardBody({
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      offsets: OFFSETS,
      targetWidth: 1024,
      targetHeight: 768,
    });
    expect(Object.keys(body).sort()).toEqual([
      "aspect_ratio",
      "filename",
      "image_data_uri",
      "offset_bottom",
      "offset_left",
      "offset_right",
      "offset_top",
      "resolution",
      "source_node_id",
    ]);
    expect(body.aspect_ratio).toBeCloseTo(1024 / 768, 10);
    // ★ 形状里**没有**预合成图/目标图那种键：原图 ＋ 四个扩边量。
    expect(body).not.toHaveProperty("target_width");
    expect(body).not.toHaveProperty("image_data_uri_composited");
  });

  it("★ 防御：data URI 空／尺寸非正非有限 ⇒ 当场报错", () => {
    const base = {
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      offsets: OFFSETS,
      targetWidth: 1024,
      targetHeight: 768,
    };
    expect(() => buildOutpaintCardBody({ ...base, imageDataUri: "  " })).toThrow(/data URI/);
    expect(() => buildOutpaintCardBody({ ...base, targetWidth: 0 })).toThrow(/targetWidth/);
    expect(() => buildOutpaintCardBody({ ...base, targetHeight: Number.NaN })).toThrow(/targetHeight/);
  });

  it("★ 防御：offsets 不是 8 的倍数／负数／非整数／超上限 ⇒ 本地说清", () => {
    const base = {
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      offsets: OFFSETS,
      targetWidth: 1024,
      targetHeight: 768,
    };
    expect(() =>
      buildOutpaintCardBody({ ...base, offsets: { ...OFFSETS, left: 100 } }),
    ).toThrow(/offset_left.*8 的倍数/);
    expect(() =>
      buildOutpaintCardBody({ ...base, offsets: { ...OFFSETS, top: -8 } }),
    ).toThrow(/offset_top.*≥0 的整数/);
    expect(() =>
      buildOutpaintCardBody({ ...base, offsets: { ...OFFSETS, right: 12.5 } }),
    ).toThrow(/offset_right.*≥0 的整数/);
    expect(() =>
      buildOutpaintCardBody({ ...base, offsets: { ...OFFSETS, bottom: 8008 } }),
    ).toThrow(/offset_bottom.*8000/);
  });

  it("M6 ★ 防御放宽（P-452 e1 决定）：offset_bottom 1544 按「防荒唐值 8000」放行", () => {
    const body = buildOutpaintCardBody({
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      offsets: { ...OFFSETS, bottom: 1544 },
      targetWidth: 1024,
      targetHeight: 768,
    });
    expect(body.offset_bottom).toBe(1544);
  });

  it("M5 ★ 防御：targetWidth 必须是 8 的倍数（保留）", () => {
    const base = {
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      offsets: OFFSETS,
      targetWidth: 1024,
      targetHeight: 768,
    };
    expect(() => buildOutpaintCardBody({ ...base, targetWidth: 1004 })).toThrow(
      /targetWidth.*8 的倍数/,
    );
  });
});

describe("buildOutpaintCardBody：P-452 输出短边 / 长边口径", () => {
  const OFFSETS = { left: 0, top: 0, right: 0, bottom: 0 };
  const BASE = {
    nodeId: "img-9",
    imageDataUri: "data:image/png;base64,AAAA",
    offsets: OFFSETS,
  };

  it("M1 2736×1536：短边 1536 放行；aspect_ratio＝2736/1536", () => {
    const body = buildOutpaintCardBody({ ...BASE, targetWidth: 2736, targetHeight: 1536 });
    expect(body.aspect_ratio).toBeCloseTo(2736 / 1536, 10);
    expect(body.offset_left).toBe(0);
  });

  it("M2 1024×2048：旧「单维 1536 上限」作废，放行", () => {
    const body = buildOutpaintCardBody({ ...BASE, targetWidth: 1024, targetHeight: 2048 });
    expect(body.aspect_ratio).toBeCloseTo(0.5, 10);
  });

  it("M3 2048×2048：短边 2048 >1536 ⇒ 报错含「短边」与 1536", () => {
    expect(() =>
      buildOutpaintCardBody({ ...BASE, targetWidth: 2048, targetHeight: 2048 }),
    ).toThrow(/输出短边 2048.*1536/);
  });

  it("M4 8192×1024：长边 8192 >8000 ⇒ 报错含「长边」与 8000", () => {
    expect(() =>
      buildOutpaintCardBody({ ...BASE, targetWidth: 8192, targetHeight: 1024 }),
    ).toThrow(/输出长边 8192.*8000/);
  });

  it("G4 两个上限同时超 ⇒ 先报短边（顺序钉死）", () => {
    let message = "";
    try {
      buildOutpaintCardBody({ ...BASE, targetWidth: 8192, targetHeight: 1600 });
    } catch (error) {
      message = error instanceof Error ? error.message : String(error);
    }
    expect(message).toContain("输出短边 1600");
    expect(message).not.toContain("输出长边");
  });
});

describe("buildOutpaintCardBody：P-318 扩图提示词进请求体", () => {
  const OFFSETS = { left: 0, top: 0, right: 0, bottom: 0 };
  const BASE = {
    nodeId: "img-9",
    imageDataUri: "data:image/png;base64,AAAA",
    offsets: OFFSETS,
    targetWidth: 1024,
    targetHeight: 768,
  };

  it("★ 填了提示词 ⇒ `prompt` 逐字进体（两端空白去掉）", () => {
    expect(buildOutpaintCardBody({ ...BASE, prompt: "  把海面续成黄昏  " }).prompt).toBe(
      "把海面续成黄昏",
    );
  });

  it("★ 留空／纯空白 ⇒ **不带** prompt 键（模板默认扩图提示词照旧）", () => {
    expect(buildOutpaintCardBody({ ...BASE, prompt: "" })).not.toHaveProperty("prompt");
    expect(buildOutpaintCardBody({ ...BASE, prompt: "   " })).not.toHaveProperty("prompt");
    expect(buildOutpaintCardBody(BASE)).not.toHaveProperty("prompt");
  });

  it("★ MediaNode 只透传 offsets（禁改文件面）⇒ 提示词随 offsets 边车进体", () => {
    // 2026-10-27 文件面隔离：扩图的体在 `nodes/MediaNode.tsx` 里组装，本笔禁改它；
    // 它把 payload 的 offsets 原样转交 ⇒ 提示词用 symbol 边车挂在 offsets 上。
    const offsets = attachOutpaintPrompt(OFFSETS, "把海面续成黄昏");
    const body = buildOutpaintCardBody({ ...BASE, offsets });
    expect(body.prompt).toBe("把海面续成黄昏");
    // 几何四格与九键形状一字不动（symbol 不参与 Object.entries/JSON）。
    expect(body.offset_left).toBe(0);
    expect(Object.keys(body)).toHaveLength(10);
  });

  it("★ 显式 prompt 优先于边车（将来 MediaNode 补一行透传时不用改这里）", () => {
    const offsets = attachOutpaintPrompt(OFFSETS, "边车");
    expect(buildOutpaintCardBody({ ...BASE, offsets, prompt: "显式" }).prompt).toBe("显式");
  });
});

// ══════════════════════════════════════════════════════════════════════
// 重绘接框选（2026-10-14 框选包）：判据由 blocked 改 `opens-mode`，
// 体构造那层落到本件；框选那一层在 `RegionSelectOverlay.test.tsx`。
// ══════════════════════════════════════════════════════════════════════

describe("resolveCardMediaEdit：重绘那一格（交互型 opens_mode）", () => {
  it("★ ready 形态＝opens-mode（不是 instant，也不是 blocked）", () => {
    expect(resolveCardMediaEdit(OUTPAINT_CARD, "redraw")).toEqual({
      state: "opens-mode",
      op: "redraw",
      interaction: "opens_mode", // 逐字引述（redraw: "opens_mode"）
      path: REDRAW_API_PATH,
      sourcePath: "media/a.png",
      sourceNodeId: "img-9",
    });
  });

  it("★ 路径不是工作区相对路径 ⇒ blocked（这一格回 invalid_path）", () => {
    const plan = resolveCardMediaEdit(
      { id: "img-9", type: "image", data: { path: "https://x/a.png" } },
      "redraw",
    );
    expect(plan.state).toBe("blocked");
  });

  it("不发明：非图片卡／无 path ⇒ 仍是 not-an-image-card（不因重绘破例）", () => {
    expect(
      resolveCardMediaEdit({ id: "t", type: "image", data: { model_id: "wf" } }, "redraw").state,
    ).toBe("not-an-image-card");
    expect(resolveCardMediaEdit(VIDEO_CARD, "redraw").state).toBe("not-an-image-card");
  });
});

describe("buildRedrawCardBody：整图重绘的请求体（2026-11-11 框选/档位收口）", () => {
  it("★ 只发协议必需＋提示词：无 model、无 aspect_ratio、无 <bbox> token；bbox 固定整图", () => {
    expect(
      buildRedrawCardBody({
        nodeId: "img-9",
        imageDataUri: "data:image/png;base64,AAAA",
        prompt: "换成蓝天",
      }),
    ).toEqual({
      image_data_uri: "data:image/png;base64,AAAA",
      bbox: { x1: 0, y1: 0, x2: 999, y2: 999 },
      resolution: "2K",
      prompt: "换成蓝天",
      source_node_id: "img-9",
      filename: "redraw-img-9",
    });
  });

  it("★ 提示词不再拼 `<bbox>` token（FLUX3 本地轨不解析；云轨未接）", () => {
    const body = buildRedrawCardBody({
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "把猫变成狗",
    });
    expect(body.prompt).toBe("把猫变成狗");
    expect(body.prompt).not.toMatch(/<bbox>/);
  });

  it("★ 只发白名单那些键（多一个都 400 —— DTO 是 REDRAW_FIELDS）", () => {
    const body = buildRedrawCardBody({
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "换成蓝天",
    });
    expect(Object.keys(body).sort()).toEqual([
      "bbox",
      "filename",
      "image_data_uri",
      "prompt",
      "resolution",
      "source_node_id",
    ]);
  });

  it("★ 参考图那一格是选配：不给就不发那个键（`attachments[0]` 没有时发 undefined）", () => {
    const withRef = buildRedrawCardBody({
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "换成蓝天",
      referenceImageDataUri: "data:image/png;base64,BBBB",
    });
    expect(withRef.reference_image_data_uri).toBe("data:image/png;base64,BBBB");
    const without = buildRedrawCardBody({
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "换成蓝天",
    });
    expect("reference_image_data_uri" in without).toBe(false);
  });

  it("★ 防御：data URI 空／prompt 空 ⇒ 当场报错", () => {
    const base = {
      nodeId: "img-9",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "换成蓝天",
    };
    expect(() => buildRedrawCardBody({ ...base, imageDataUri: "  " })).toThrow(/data URI/);
    expect(() => buildRedrawCardBody({ ...base, prompt: "   " })).toThrow(/提示词/);
  });
});

// ══════════════════════════════════════════════════════════════════════
// 移物改「单图＋位置描述」（2026-10-19 定稿）：两图语义作废。
// 体构造落本件；对话框在 `MoveObjectDialog.tsx`。
// ══════════════════════════════════════════════════════════════════════

describe("buildMoveObjectCardBody：单图＋位置描述（两图语义作废）", () => {
  it("★ 体恰五格：image_paths 恰一条源图、prompt 原样、resolution 默认 2K", () => {
    expect(
      buildMoveObjectCardBody({
        nodeId: "img-9",
        sourcePath: "media/a.png",
        prompt: "把画面里的红方块移到右上角",
      }),
    ).toEqual({
      image_paths: ["media/a.png"],
      prompt: "把画面里的红方块移到右上角",
      resolution: "2K",
      source_node_id: "img-9",
      filename: "move-object-img-9",
    });
    // 两个常量是**对外契约**（前端本地校验与后端 400 同一口径）。
    expect(DEFAULT_MOVE_OBJECT_RESOLUTION).toBe("2K");
    expect(MOVE_OBJECT_PROMPT_MAX_LENGTH).toBe(500);
  });

  it("★ 可显式选 1K/4K；非法档位本地拒绝", () => {
    expect(
      buildMoveObjectCardBody({
        nodeId: "img-9",
        sourcePath: "media/a.png",
        prompt: "移到左上角",
        resolution: "1K",
      }).resolution,
    ).toBe("1K");
    expect(
      buildMoveObjectCardBody({
        nodeId: "img-9",
        sourcePath: "media/a.png",
        prompt: "移到左上角",
        resolution: "4K",
      }).resolution,
    ).toBe("4K");
    expect(() =>
      buildMoveObjectCardBody({
        nodeId: "img-9",
        sourcePath: "media/a.png",
        prompt: "移到左上角",
        resolution: "8K" as never,
      }),
    ).toThrow(/resolution/);
  });

  it("★ 防御：源图空／prompt 空或纯空白／超长 ⇒ 本地就挡（不浪费注定 400 的往返）", () => {
    const base = { nodeId: "img-9", sourcePath: "media/a.png", prompt: "把红方块移到右上角" };
    expect(() => buildMoveObjectCardBody({ ...base, sourcePath: "  " })).toThrow(/源图/);
    expect(() => buildMoveObjectCardBody({ ...base, prompt: "" })).toThrow(/位置描述/);
    expect(() => buildMoveObjectCardBody({ ...base, prompt: "   " })).toThrow(/位置描述/);
    expect(() =>
      buildMoveObjectCardBody({
        ...base,
        prompt: "长".repeat(MOVE_OBJECT_PROMPT_MAX_LENGTH + 1),
      }),
    ).toThrow(/500/);
  });

  it("★ 500 字符边界放行（上限是 ≤500，不是 <500）", () => {
    const prompt = "长".repeat(MOVE_OBJECT_PROMPT_MAX_LENGTH);
    expect(
      buildMoveObjectCardBody({ nodeId: "img-9", sourcePath: "media/a.png", prompt }).prompt,
    ).toBe(prompt);
  });
});

// ══════════════════════════════════════════════════════════════════════
// 文字编辑（E96-Ⅶ-18，2026-11-05）：有框／无框两格。
// 体构造落本件；框选层在 `RegionSelectOverlay.tsx`。
// ══════════════════════════════════════════════════════════════════════

describe("buildTextEditCardBody：文字编辑请求体（有框／无框）", () => {
  const base = {
    nodeId: "img-9",
    imageDataUri: "data:image/png;base64,AAAA",
    prompt: "把包装上的英文改成中文",
  };

  it("★ 有框：bbox 原样进体（本地轨据此造框内白/框外黑蒙版）", () => {
    const bbox = { x1: 100, y1: 200, x2: 300, y2: 400 };
    expect(buildTextEditCardBody({ ...base, bbox })).toEqual({
      image_data_uri: "data:image/png;base64,AAAA",
      bbox,
      prompt: "把包装上的英文改成中文",
      source_node_id: "img-9",
      filename: "text-edit-img-9",
    });
  });

  it("★ 无框：**不发 bbox 键**（不造假框；后端走整图提示词分支）", () => {
    const body = buildTextEditCardBody(base);
    expect(body).toEqual({
      image_data_uri: "data:image/png;base64,AAAA",
      prompt: "把包装上的英文改成中文",
      source_node_id: "img-9",
      filename: "text-edit-img-9",
    });
    expect("bbox" in body).toBe(false);
  });

  it("★ 防御：data URI 空／提示词空或纯空白／退化框 ⇒ 本地就挡", () => {
    expect(() => buildTextEditCardBody({ ...base, imageDataUri: "  " })).toThrow(/data URI/);
    expect(() => buildTextEditCardBody({ ...base, prompt: "" })).toThrow(/改成什么/);
    expect(() => buildTextEditCardBody({ ...base, prompt: "   " })).toThrow(/改成什么/);
    expect(() =>
      buildTextEditCardBody({ ...base, bbox: { x1: 5, y1: 0, x2: 5, y2: 9 } }),
    ).toThrow(/框/);
    expect(() =>
      buildTextEditCardBody({
        ...base,
        bbox: { x1: 0, y1: 0, x2: 1000, y2: 9 } as never,
      }),
    ).toThrow(/框/);
  });
});

describe("resolveCardVideoEdit：视频卡上那两条（音频分离／字幕生成）", () => {  it("★ 音频分离：ready，体＝hook 那三格（文件名＝源名去扩展名＋-audio）", () => {
    const plan = resolveCardVideoEdit(VIDEO_CARD, "extract-audio");
    expect(plan).toEqual({
      state: "ready",
      op: "extract-audio",
      path: EXTRACT_AUDIO_API_PATH,
      body: {
        video_path: "media/clip.mp4",
        source_node_id: "vid-3",
        filename: "clip-audio",
      },
    });
  });

  it("源名没有扩展名 ⇒ 回落 `audio` 那一支（`?? \"audio\"`）", () => {
    const plan = resolveCardVideoEdit(
      { id: "vid-4", type: "video", data: { path: "media/raw" } },
      "extract-audio",
    );
    expect(plan.state === "ready" ? plan.body.filename : null).toBe("raw-audio");
  });

  it("★ 字幕生成：中文 ⇒ mediakit 支，体里带 language=zh（buildAsrGatewayRequest）", () => {
    const plan = resolveCardVideoEdit(VIDEO_CARD, "asr", { language: "zh" });
    expect(plan).toEqual({
      state: "ready",
      op: "asr",
      route: "mediakit",
      path: ASR_MEDIAKIT_API_PATH,
      body: {
        filename: "asr-vid-3",
        source_node_id: "vid-3",
        video_path: "media/clip.mp4",
        language: "zh",
      },
    });
  });

  it("★ 字幕生成：英文 ⇒ 仍走 mediakit，language=en", () => {
    const plan = resolveCardVideoEdit(VIDEO_CARD, "asr", { language: "en" });
    expect(plan.state === "ready" ? plan.path : null).toBe(ASR_MEDIAKIT_API_PATH);
    expect(plan.state === "ready" ? plan.body.language : null).toBe("en");
  });

  it("★ 字幕生成：其他语言 ⇒ 换 whisper 支，体里**没有** language 键（whisper DTO 没有它）", () => {
    const plan = resolveCardVideoEdit(VIDEO_CARD, "asr", { language: "other" });
    expect(plan).toEqual({
      state: "ready",
      op: "asr",
      route: "whisper",
      path: ASR_WHISPER_API_PATH,
      body: {
        filename: "asr-vid-3",
        source_node_id: "vid-3",
        video_path: "media/clip.mp4",
      },
    });
  });

  it("★ 缺省语言＝auto（P-51 我方改动：UI 缺省从 en 改）", () => {
    // P-51：本地轨按请求 language 选识别器 ⇒ 缺省改成 auto（跟随 worker 的
    // `ASR_SAPI_CULTURE`）。这是**有意的产品口径变更**，登记在 `mediaEditOps.ts` 头注。
    expect(DEFAULT_ASR_LANGUAGE).toBe("auto");
    const plan = resolveCardVideoEdit(VIDEO_CARD, "asr");
    expect(plan.state === "ready" ? plan.body.language : null).toBe("auto");
  });

  it("★ 字幕生成：auto ⇒ 仍走 mediakit，language=auto（worker 跟 env culture）", () => {
    const plan = resolveCardVideoEdit(VIDEO_CARD, "asr", { language: "auto" });
    expect(plan).toEqual({
      state: "ready",
      op: "asr",
      route: "mediakit",
      path: ASR_MEDIAKIT_API_PATH,
      body: {
        filename: "asr-vid-3",
        source_node_id: "vid-3",
        video_path: "media/clip.mp4",
        language: "auto",
      },
    });
  });

  it("★ 音频那一支**恒发 video_path**：`isAsrAudioInput` 恒 false（判据如此）", () => {
    const request = buildAsrCardRequest(VIDEO_CARD, "zh");
    expect(request.ok).toBe(true);
    if (request.ok) {
      expect(request.body.video_path).toBe("media/clip.mp4");
      expect("audio_path" in request.body).toBe(false);
    }
  });

  it("不是视频卡 ⇒ 两条都不挂", () => {
    for (const op of CARD_VIDEO_EDIT_OPS) {
      expect(resolveCardVideoEdit(IMAGE_CARD, op).state).toBe("not-a-video-card");
      expect(
        resolveCardVideoEdit({ id: "t", type: "video", data: { model_id: "wf" } }, op).state,
      ).toBe("not-a-video-card");
    }
  });
});

// ══════════════════════════════════════════════════════════════════════
// 视频超分（2026-10-14 包 D，用户裁「双轨 双路由」）：一枚钮 ＋ 选轨口。
// 四条可见性判据在本仓**降级成选轨**，
// 不类推成"够不着就不画"——理由写在 `mediaEditOps.ts` 那一节。
// ══════════════════════════════════════════════════════════════════════

/** 判定为「H3 原生超分够格」的卡（四条判据**同时**成立）。 */
const H3_768P_CARD = {
  id: "vid-h3",
  type: "video",
  data: {
    name: "H3 片",
    path: "media/h3.mp4",
    providerTaskId: "pt-abc",
    backend: "minimax_v3",
    model_id: "MiniMax-H3",
    params: { resolution: "768P" },
  },
};

describe("resolveCardVideoEdit：超分那一格（交互型 opens_mode）", () => {
  it("★ 普通视频卡 ⇒ 走**本地轨**（FlashVSR ⇒ 卡 9 那条路由）", () => {
    expect(resolveCardVideoEdit(VIDEO_CARD, "super-resolution")).toEqual({
      state: "opens-mode",
      op: "super-resolution",
      interaction: "opens_mode", // 交互型：开层模式（协议值 "opens_mode"）
      route: "local",
      path: SUPER_RESOLUTION_API_PATH,
      sourcePath: "media/clip.mp4",
      sourceNodeId: "vid-3",
      providerTaskId: null,
    });
  });

  it("★ 够格的 H3 768P 片 ⇒ 走**云轨**（卡 11 那枚钮的对位）", () => {
    expect(resolveCardVideoEdit(H3_768P_CARD, "super-resolution")).toEqual({
      state: "opens-mode",
      op: "super-resolution",
      interaction: "opens_mode",
      route: "cloud",
      path: VIDEO_UPSCALE_API_PATH,
      sourcePath: "media/h3.mp4",
      sourceNodeId: "vid-h3",
      providerTaskId: "pt-abc",
    });
  });

  it("★ 四条判据逐条都能把路由打回本地轨（缺一条就不够格 ⇒ 选轨口仍给本地轨）", () => {
    const eligible = H3_768P_CARD.data;
    const cases: Array<[string, Record<string, unknown>]> = [
      ["没有 providerTaskId", { ...eligible, providerTaskId: undefined }],
      ["providerTaskId 是空串", { ...eligible, providerTaskId: "" }],
      ["backend 不是 minimax_v3", { ...eligible, backend: "other" }],
      ["源片不是 768P", { ...eligible, params: { resolution: "1080P" } }],
      ["params 整个没有", { ...eligible, params: undefined }],
      ["model_id 认不出是 MiniMax-H3", { ...eligible, model_id: "other-model", model: undefined }],
    ];
    for (const [why, data] of cases) {
      const plan = resolveCardVideoEdit(
        { id: "vid-h3", type: "video", data: data as Record<string, unknown> },
        "super-resolution",
      );
      expect(plan.state === "opens-mode" ? plan.route : null, why).toBe("local");
    }
  });

  it("★ 模型名候选任一对得上就够格（model_id／model／params.model_name 三格同判）", () => {
    for (const key of ["model_id", "model"] as const) {
      const plan = resolveCardVideoEdit(
        {
          id: "vid-h3",
          type: "video",
          data: {
            path: "media/h3.mp4",
            providerTaskId: "pt-abc",
            backend: "minimax_v3",
            params: { resolution: "768P" },
            [key]: "MiniMax-H3",
          },
        },
        "super-resolution",
      );
      expect(plan.state === "opens-mode" ? plan.route : null, key).toBe("cloud");
    }
    const viaParams = resolveCardVideoEdit(
      {
        id: "vid-h3",
        type: "video",
        data: {
          path: "media/h3.mp4",
          providerTaskId: "pt-abc",
          backend: "minimax_v3",
          params: { resolution: "768P", model_name: "MiniMax-H3" },
        },
      },
      "super-resolution",
    );
    expect(viaParams.state === "opens-mode" ? viaParams.route : null).toBe("cloud");
  });

  it("★ 路径不是工作区相对路径 ⇒ blocked（云轨那格是必填非空，发不出去）", () => {
    const plan = resolveCardVideoEdit(
      { id: "vid-3", type: "video", data: { path: "https://x/a.mp4" } },
      "super-resolution",
    );
    expect(plan.state).toBe("blocked");
    if (plan.state === "blocked") expect(plan.reason).toContain("工作区相对路径");
  });

  it("★ 路径上有前后空白：判据用 trim 后的样子，**发出去的仍是原串**（与另两条同口径）", () => {
    const plan = resolveCardVideoEdit(
      { id: "vid-3", type: "video", data: { path: "  media/clip.mp4  " } },
      "super-resolution",
    );
    expect(plan.state === "opens-mode" ? plan.sourcePath : null).toBe("  media/clip.mp4  ");
  });

  it("不发明：非视频卡／无 path ⇒ 仍是 not-a-video-card（不因超分破例）", () => {
    expect(resolveCardVideoEdit(IMAGE_CARD, "super-resolution").state).toBe("not-a-video-card");
    expect(
      resolveCardVideoEdit({ id: "t", type: "video", data: { model_id: "wf" } }, "super-resolution")
        .state,
    ).toBe("not-a-video-card");
  });
});

describe("buildSuperResolutionCardBody：产出请求体那一层（两条轨两套键）", () => {
  it("★ 本地轨默认 1080p（用户补令 2026-10-19：超分甜点＝1080p）；余下三格照卡 9（filename ＝ `sr-<nodeId>`）", () => {
    expect(
      buildSuperResolutionCardBody({
        nodeId: "vid-3",
        route: "local",
        videoPath: "media/clip.mp4",
        providerTaskId: null,
      }),
    ).toEqual({
      video_path: "media/clip.mp4",
      resolution: "1080p",
      source_node_id: "vid-3",
      filename: "sr-vid-3",
    });
  });

  it("★ 显式选 2K ⇒ 本地轨仍发 2K（2K 是显式选项，不是默认）", () => {
    expect(
      buildSuperResolutionCardBody({
        nodeId: "vid-3",
        route: "local",
        videoPath: "media/clip.mp4",
        providerTaskId: null,
        resolution: "2K",
      }),
    ).toEqual({
      video_path: "media/clip.mp4",
      resolution: "2K",
      source_node_id: "vid-3",
      filename: "sr-vid-3",
    });
  });

  it("★ 按轨给默认：本地 1080p／云轨 2K（云轨 DTO 取值域恰一枚，不能被打挂）", () => {
    expect(defaultSuperResolutionResolution("local")).toBe("1080p");
    expect(defaultSuperResolutionResolution("cloud")).toBe("2K");
  });

  it("★ 云轨：多一格 `provider_task_id`（本口独有的必填格）", () => {
    expect(
      buildSuperResolutionCardBody({
        nodeId: "vid-h3",
        route: "cloud",
        videoPath: "media/h3.mp4",
        providerTaskId: "pt-abc",
      }),
    ).toEqual({
      video_path: "media/h3.mp4",
      provider_task_id: "pt-abc",
      resolution: "2K",
      source_node_id: "vid-h3",
      filename: "sr-vid-h3",
    });
  });

  it("★ 云轨显式给别的档（1080p）⇒ 本地就挡：DTO `@IsIn([\"2K\"])` 收不下", () => {
    expect(() =>
      buildSuperResolutionCardBody({
        nodeId: "vid-h3",
        route: "cloud",
        videoPath: "media/h3.mp4",
        providerTaskId: "pt-abc",
        resolution: "1080p",
      }),
    ).toThrow(/2K/);
  });

  it("★ 云轨缺 providerTaskId ⇒ 本地就挡（DTO 那格必填；不许发一个会被 400 的体）", () => {
    expect(() =>
      buildSuperResolutionCardBody({
        nodeId: "vid-h3",
        route: "cloud",
        videoPath: "media/h3.mp4",
        providerTaskId: null,
      }),
    ).toThrow(/providerTaskId/);
    expect(() =>
      buildSuperResolutionCardBody({
        nodeId: "vid-h3",
        route: "cloud",
        videoPath: "media/h3.mp4",
        providerTaskId: "   ",
      }),
    ).toThrow(/providerTaskId/);
  });

  it("★ 视频路径不能为空（DTO 那格必填非空）", () => {
    expect(() =>
      buildSuperResolutionCardBody({
        nodeId: "vid-3",
        route: "local",
        videoPath: "  ",
        providerTaskId: null,
      }),
    ).toThrow(/videoPath/);
  });
});

describe("isVideoUpscaleEligible：云轨够格那四条**逐条**", () => {
  // ★ 2026-10-14 订正轮补：先前这一格只有 `resolveCardVideoEdit` 那条 `route` 断言兜着
  //（复核实测："删掉 providerTaskId 这条判据"的突变只咬 **1 failed**）⇒ 这里把谓词**逐条**
  // 钉一遍：删/改任何一条，本块都当场红。
  const eligibleData = {
    path: "media/h3.mp4",
    providerTaskId: "pt-abc",
    backend: "minimax_v3",
    model_id: "MiniMax-H3",
    params: { resolution: "768P" },
  };
  const nodeWith = (data: Record<string, unknown>) => ({ id: "vid-h3", type: "video", data });

  it("四条全中 ⇒ true", () => {
    expect(isVideoUpscaleEligible(nodeWith(eligibleData))).toBe(true);
  });

  it("★ 每条判据**单独**不成立 ⇒ false（删掉其中任一条的实现，本用例当场红）", () => {
    const criteria: Array<[string, Record<string, unknown>]> = [
      // ① 卡上有片子
      ["没有 path", { ...eligibleData, path: undefined }],
      ["path 是空串", { ...eligibleData, path: "   " }],
      // ② 卡上有 providerTaskId（那一格是必填非空）
      ["没有 providerTaskId", { ...eligibleData, providerTaskId: undefined }],
      ["providerTaskId 是空串", { ...eligibleData, providerTaskId: "" }],
      ["providerTaskId 全是空白", { ...eligibleData, providerTaskId: "   " }],
      // ③ 后端是 minimax_v3
      ["backend 不是 minimax_v3", { ...eligibleData, backend: "other" }],
      ["backend 缺失", { ...eligibleData, backend: undefined }],
      // ④ 源片是 768P 生成的
      ["源片不是 768P", { ...eligibleData, params: { resolution: "1080P" } }],
      ["params 整个没有", { ...eligibleData, params: undefined }],
      // ⑤ 模型名认得出 MiniMax-H3
      ["model_id 认不出", { ...eligibleData, model_id: "other-model" }],
    ];
    for (const [why, data] of criteria) {
      expect(isVideoUpscaleEligible(nodeWith(data)), why).toBe(false);
    }
  });

  it("★ 缺 providerTaskId 的那张卡：整支判据落**本地轨**，且不是「云轨缺格」的半成品", () => {
    const { providerTaskId: _omitted, ...withoutTaskId } = eligibleData;
    const plan = resolveCardVideoEdit(nodeWith(withoutTaskId), "super-resolution");
    expect(plan).toEqual({
      state: "opens-mode",
      op: "super-resolution",
      interaction: "opens_mode",
      route: "local",
      path: SUPER_RESOLUTION_API_PATH,
      sourcePath: "media/h3.mp4",
      sourceNodeId: "vid-h3",
      providerTaskId: null,
    });
  });
});

describe("标签与语言表（zh i18n 逐字，坐标见 mediaEditOps.ts 头注）", () => {
  it("七条新 op 的中文名逐字", () => {
    expect(MEDIA_EDIT_LABELS["layer-decompose"]).toBe("图层拆分");
    expect(MEDIA_EDIT_LABELS.redraw).toBe("重绘");
    expect(MEDIA_EDIT_LABELS.outpaint).toBe("扩图");
    expect(MEDIA_EDIT_LABELS["move-object"]).toBe("移动对象");
    expect(MEDIA_EDIT_LABELS["extract-audio"]).toBe("音频分离");
    expect(MEDIA_EDIT_LABELS.asr).toBe("字幕生成");
    // ★ 取名的差（登记）：label 取「超分」而非「H3 2K 超分」——那个名字里带
    // 后端名，而本仓这枚钮可能打本地轨（FlashVSR）⇒ 取「超分」（同图片轨那枚的叫法）。
    expect(MEDIA_EDIT_LABELS["super-resolution"]).toBe("超分");
  });

  it("★ 视频卡那三条的**顺序**（超分是第 1 项）", () => {
    expect([...CARD_VIDEO_EDIT_OPS]).toEqual(["super-resolution", "extract-audio", "asr"]);
  });

  it("★ P-453：移动对象默认灰度关闭（一行常量开回），理由写明不是坏键", () => {
    expect(MOVE_OBJECT_ENABLED).toBe(false);
    expect(MOVE_OBJECT_DISABLED_REASON).toContain("暂不可用");
    expect(MOVE_OBJECT_DISABLED_REASON).toContain("指令跟随优化中");
  });

  it("语言四档＝三档＋P-51 新增 auto，标签逐字", () => {
    expect([...ASR_LANGUAGES]).toEqual(["auto", "zh", "en", "other"]);
    // `canvas.asr.language.auto`——与 F-05 面板复用同一枚标签。
    expect(ASR_LANGUAGE_LABELS.auto).toBe("自动检测");
    expect(ASR_LANGUAGE_LABELS.zh).toBe("中文");
    expect(ASR_LANGUAGE_LABELS.en).toBe("英文");
    expect(ASR_LANGUAGE_LABELS.other).toBe("其他");
  });
});

describe("唇形同步默认输出名（W-300 方案②：源名＋时间戳）", () => {
  // 固定本地时间：2026-10-19 10:37:05 ⇒ 20261019-103705。
  const FIXED_NOW = new Date(2026, 9, 19, 10, 37, 5);

  it("取源名去扩展名＋本地时间戳", () => {
    expect(defaultLipSyncFilename("media/face.mp4", FIXED_NOW)).toBe("face-20261019-103705");
    expect(defaultLipSyncFilename("media/face", FIXED_NOW)).toBe("face-20261019-103705");
  });

  it("源名取不到 ⇒ 回落 audio（与 sourceBase 同一口径）", () => {
    expect(defaultLipSyncFilename("", FIXED_NOW)).toBe("audio-20261019-103705");
  });

  it("不同时刻不同名（同源片重复提交不互相覆盖）", () => {
    const later = new Date(2026, 9, 19, 10, 37, 6);
    expect(defaultLipSyncFilename("media/face.mp4", FIXED_NOW)).not.toBe(
      defaultLipSyncFilename("media/face.mp4", later),
    );
  });
});

// ── P-447：重绘预缩放的文案（卡面那一句与 ignored 原因替换）───────────────
//
// 判据：≤2048 一个字都不加（旧上屏逐字不变）；缩放场景用「长边尺寸」不用
// 「最长边」，且把旧货单里"跟随源图"的原因改口成真话（旧安装的货单不会更新）。

const DOWNSCALE = {
  fromWidth: 8192,
  fromHeight: 4416,
  toWidth: 2048,
  toHeight: 1104,
} as const;

describe("P-447：重绘预缩放文案", () => {
  it("★ 常量＝2048（全仓只此一处，不散在组件里）", () => {
    expect(REDRAW_SOURCE_MAX_LONG_EDGE).toBe(2048);
  });

  it("★ 缩放那一句：原图、长边尺寸 2048、缩后尺寸都在；不用「最长边」", () => {
    const sentence = redrawDownscaleSentence(DOWNSCALE);
    expect(sentence).toContain("8192×4416");
    expect(sentence).toContain("长边尺寸 2048");
    expect(sentence).toContain("2048×1104");
    expect(sentence).not.toContain("最长边");
  });

  it("★ 未缩放（不给 / 原缩同尺寸）⇒ 一句都不出（≤2048 不出现缩放句）", () => {
    expect(redrawDownscaleSentence(undefined)).toBe("");
    expect(
      redrawDownscaleSentence({
        fromWidth: 2048,
        fromHeight: 1152,
        toWidth: 2048,
        toHeight: 1152,
      }),
    ).toBe("");
    expect(redrawDownscaleRunningSuffix(undefined)).toBe("");
    expect(redrawDownscaleDoneNotice(undefined, { width: 512, height: 512 })).toBe("");
  });

  it("★ 执行中后缀与完成提示（完成那句带成品尺寸）", () => {
    expect(redrawDownscaleRunningSuffix(DOWNSCALE)).toContain("长边尺寸 2048");
    const done = redrawDownscaleDoneNotice(DOWNSCALE, { width: 512, height: 512 });
    expect(done).toContain("长边尺寸 2048");
    expect(done).toContain("成品 512×512");
    // 回体没给尺寸（0/NaN）⇒ 不编一个"成品 0×0"。
    expect(redrawDownscaleDoneNotice(DOWNSCALE, { width: 0, height: 0 })).not.toContain("成品");
  });

  it("★ ignored 原因替换：resolution／aspect_ratio 改口成真话；别的键与入参都别动", () => {
    const ignored = {
      resolution: "FLUX3 本地轨输出尺寸跟随源图，分辨率设置暂不生效",
      aspect_ratio: "FLUX3 本地轨输出宽高比跟随源图比例，比例设置暂不生效",
      bbox: "FLUX3 无框纯指令版不消费框选区域",
    };
    const replaced = withRedrawDownscaleIgnored(ignored, DOWNSCALE);
    expect(replaced.resolution).toContain("长边尺寸 2048");
    expect(replaced.resolution).toContain("分辨率档位设置不生效");
    expect(replaced.resolution).not.toContain("跟随源图");
    expect(replaced.aspect_ratio).toContain("宽高比设置不生效");
    expect(replaced.aspect_ratio).not.toContain("跟随源图");
    // 不相干的键逐字不动；入参对象不被就地改。
    expect(replaced.bbox).toBe(ignored.bbox);
    expect(ignored.resolution).toContain("跟随源图");
  });

  it("★ 未缩放 ⇒ ignored 原样（旧行为逐字不变）；缺的键不凭空长出来", () => {
    const ignored = { resolution: "FLUX3 本地轨输出尺寸跟随源图，分辨率设置暂不生效" };
    expect(withRedrawDownscaleIgnored(ignored, undefined)).toEqual(ignored);
    expect(withRedrawDownscaleIgnored({}, DOWNSCALE)).toEqual({});
  });
});
