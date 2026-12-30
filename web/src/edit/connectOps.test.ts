/** 视频卡「连线加工」三条（P-304）的判据单测。
 *
 * P-304 定形：**一个输入的放卡上，两个输入的做节点**——抽音／转写已留在视频卡上
 * （`CARD_VIDEO_EDIT_OPS`）；拼接／合成音视频／对口型改成**连线操作**：
 * 卡自己是主输入，上游素材卡连线进来当辅输入（P-297 的上游边就是画布表达
 * "谁和谁一起"的原生做法）。
 *
 * ★★ P-318 跨单依赖（验收硬性三条，缺一＝P-318 白做）：
 * ① 节点形态有 prompt 输入（对口型的 plan 是 `opens-dialog`，宿主据它开对话框）；
 * ② 空串**不发键**（`buildLipSyncCardBody` 的体里不出现 `prompt` 键）；
 * ③ 非空**逐字进请求体**（trim 后原样进 `prompt`）。
 * 判据与卡片（`MediaNode`）共用**同一个** `resolveCardVideoConnect`——两处各写一份
 * 就会漂（同 `cardGeneration.resolveCardGeneration` / `cardEdit.resolveCardEdit` 的 Why）。
 */

import { describe, expect, it } from "vitest";

import {
  CARD_AUDIO_CONNECT_OPS,
  CARD_CONNECT_LABELS,
  CARD_VIDEO_CONNECT_OPS,
  CONNECT_CONCAT_NEEDS_UPSTREAM_AUDIO,
  CONNECT_CONCAT_NEEDS_UPSTREAM_VIDEO,
  CONNECT_EMPTY_CARD_EMBED_AUDIO_NEEDS_VIDEO,
  CONNECT_EMPTY_CARD_LIP_SYNC_NEEDS_VIDEO,
  CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_AUDIOS,
  CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_VIDEOS,
  CONNECT_FILENAME_DOT_ONLY_REASON,
  CONNECT_FILENAME_EMPTY_AFTER_EXTENSION_REASON,
  CONNECT_FILENAME_FORBIDDEN_CHARS_REASON,
  CONNECT_UPSTREAM_AUDIO_PATH_INVALID_REASON,
  CONNECT_UPSTREAM_VIDEO_PATH_INVALID_REASON,
  buildConcatCardBody,
  buildEmbedAudioCardBody,
  buildLipSyncCardBody,
  collectUpstreamConnectInputs,
  describeIncomingConnectFeedback,
  formatConnectFeedback,
  incomingConnectKeyOf,
  resolveCardVideoConnect,
  resolveConnectFilename,
  splitIncomingConnectKey,
  splitUpstreamConnectInputs,
  stripKnownMediaExtension,
  upstreamConnectKeyOf,
  type ConnectUpstreamInputs,
} from "./connectOps";
import {
  CONCATENATE_VIDEOS_API_PATH,
  EMBED_AUDIO_API_PATH,
} from "./mediaEditApi";

/** 上游入参的两种写法（测试里少写括号）。 */
const NO_UPSTREAM: ConnectUpstreamInputs = { videoPaths: [], audioPaths: [] };

function videoCard(overrides: { id?: string; path?: string } = {}) {
  return {
    id: overrides.id ?? "v1",
    type: "video",
    data: { path: overrides.path ?? "media/face.mp4" },
  };
}

describe("卡片资格：只有带片子的视频产品卡有这三条", () => {
  it("非视频卡 ⇒ not-a-media-card", () => {
    const plan = resolveCardVideoConnect(
      { id: "i1", type: "image", data: { path: "media/a.png" } },
      "concat",
      NO_UPSTREAM,
    );
    expect(plan.state).toBe("not-a-media-card");
  });

  it("★ P-359 B：视频卡但没片（空 path）＋合音／对口型 ⇒ blocked，且有用户可读原因", () => {
    for (const op of ["embed-audio", "lip-sync"] as const) {
      const plan = resolveCardVideoConnect(
        { id: "v9", type: "video", data: {} },
        op,
        NO_UPSTREAM,
      );
      if (plan.state !== "blocked") {
        throw new Error(`${op} 应为 blocked，实为 ${plan.state}`);
      }
      expect(plan.reason, op).toBe(
        op === "embed-audio"
          ? CONNECT_EMPTY_CARD_EMBED_AUDIO_NEEDS_VIDEO
          : CONNECT_EMPTY_CARD_LIP_SYNC_NEEDS_VIDEO,
      );
      // 用户可读：说清"需要一张已有视频的卡"，不是"暂不支持"。
      expect(plan.reason, op).toContain("已有视频的卡");
    }
  });

  it("三条 op 的名字与顺序（按钮渲染序）钉住", () => {
    expect([...CARD_VIDEO_CONNECT_OPS]).toEqual(["concat", "embed-audio", "lip-sync"]);
    expect(CARD_CONNECT_LABELS["concat"]).toBe("拼接");
    expect(CARD_CONNECT_LABELS["embed-audio"]).toBe("合成音视频");
    expect(CARD_CONNECT_LABELS["lip-sync"]).toBe("对口型");
  });
});

describe("拼接：卡是第一段，上游视频连线进来接在后面", () => {
  it("★ 卡＋一条上游视频 ⇒ ready；体＝{video_paths:[卡,上游], scale_mode:first, filename, source_node_id}", () => {
    const plan = resolveCardVideoConnect(videoCard(), "concat", {
      videoPaths: ["media/b.mp4"],
      audioPaths: [],
    });
    if (plan.state !== "ready") throw new Error(`应为 ready，实为 ${plan.state}`);
    expect(plan.path).toBe(CONCATENATE_VIDEOS_API_PATH);
    expect(plan.body).toEqual({
      video_paths: ["media/face.mp4", "media/b.mp4"],
      scale_mode: "first",
      filename: "concat-v1",
      source_node_id: "v1",
    });
  });

  it("buildConcatCardBody：多条上游按传入序接在卡后面（连线序＝拼接序）", () => {
    const body = buildConcatCardBody({
      nodeId: "v1",
      mainPath: "media/face.mp4",
      upstreamPaths: ["media/b.mp4", "media/c.mp4"],
    });
    expect(body.video_paths).toEqual(["media/face.mp4", "media/b.mp4", "media/c.mp4"]);
  });

  it("一条上游都没有 ⇒ blocked，原因说清要连线（不静默把单卡当一段）", () => {
    const plan = resolveCardVideoConnect(videoCard(), "concat", NO_UPSTREAM);
    if (plan.state !== "blocked") throw new Error(`应为 blocked，实为 ${plan.state}`);
    expect(plan.reason).toBe(CONNECT_CONCAT_NEEDS_UPSTREAM_VIDEO);
  });

  it("上游视频路径不是工作区相对路径 ⇒ blocked 点名（不发出去吃 400）", () => {
    const plan = resolveCardVideoConnect(videoCard(), "concat", {
      videoPaths: ["/files/x.mp4"],
      audioPaths: [],
    });
    if (plan.state !== "blocked") throw new Error(`应为 blocked，实为 ${plan.state}`);
    expect(plan.reason).toBe(CONNECT_UPSTREAM_VIDEO_PATH_INVALID_REASON);
  });
});

describe("音频⊕音频 拼接（P-304 e1 裁定：产物登记音频卡，容器 .mp4 不参与判定）", () => {
  function audioCard(overrides: { id?: string; path?: string } = {}) {
    return {
      id: overrides.id ?? "a1",
      type: "audio",
      data: { path: overrides.path ?? "media/voice.mp3" },
    };
  }

  it("★ 音频卡＋一条上游音频 ⇒ ready；体＝{video_paths:[卡,上游], scale_mode:first, filename, source_node_id}", () => {
    const plan = resolveCardVideoConnect(audioCard(), "concat", {
      videoPaths: [],
      audioPaths: ["media/voice2.mp3"],
    });
    if (plan.state !== "ready") throw new Error(`应为 ready，实为 ${plan.state}`);
    expect(plan.path).toBe(CONCATENATE_VIDEOS_API_PATH);
    expect(plan.body).toEqual({
      video_paths: ["media/voice.mp3", "media/voice2.mp3"],
      scale_mode: "first",
      filename: "concat-a1",
      source_node_id: "a1",
    });
  });

  it("音频卡：没有上游音频 ⇒ blocked 点名音频；只连视频不算（同类型才拼）", () => {
    const empty = resolveCardVideoConnect(audioCard(), "concat", NO_UPSTREAM);
    if (empty.state !== "blocked") throw new Error(`应为 blocked，实为 ${empty.state}`);
    expect(empty.reason).toBe(CONNECT_CONCAT_NEEDS_UPSTREAM_AUDIO);

    const videoOnly = resolveCardVideoConnect(audioCard(), "concat", {
      videoPaths: ["media/b.mp4"],
      audioPaths: [],
    });
    if (videoOnly.state !== "blocked") {
      throw new Error(`视频上游不算音频拼接，应为 blocked，实为 ${videoOnly.state}`);
    }
    expect(videoOnly.reason).toBe(CONNECT_CONCAT_NEEDS_UPSTREAM_AUDIO);
  });

  it("音频卡不做合音/对口型（主输入必须是视频）⇒ not-a-media-card", () => {
    for (const op of ["embed-audio", "lip-sync"] as const) {
      const plan = resolveCardVideoConnect(audioCard(), op, {
        videoPaths: [],
        audioPaths: ["media/voice2.mp3"],
      });
      expect(plan.state, op).toBe("not-a-media-card");
    }
  });

  it("CARD_AUDIO_CONNECT_OPS 只有拼接（音频卡不画另外两条）", () => {
    expect([...CARD_AUDIO_CONNECT_OPS]).toEqual(["concat"]);
  });
});

describe("★★ P-359 B：空主卡 ⇒ 同类型上游整桶当输入（第一条即主）", () => {
  function emptyVideoCard(id = "v9") {
    return { id, type: "video", data: {} };
  }
  function emptyAudioCard(id = "a9") {
    return { id, type: "audio", data: {} };
  }

  it("★ 空视频卡 + 两条视频上游 ⇒ ready；video_paths＝整桶（连线序），主不重复", () => {
    const plan = resolveCardVideoConnect(emptyVideoCard(), "concat", {
      videoPaths: ["media/a.mp4", "media/b.mp4"],
      audioPaths: [],
    });
    if (plan.state !== "ready") throw new Error(`应为 ready，实为 ${plan.state}`);
    expect(plan.path).toBe(CONCATENATE_VIDEOS_API_PATH);
    // 空卡自己不是一段 ⇒ 体里就是整桶：第一条是"主"（`scale_mode:first` 的基准），
    // 其余按连线序跟上；**不出现两次**同一条路径（不重复主）。
    expect(plan.body).toEqual({
      video_paths: ["media/a.mp4", "media/b.mp4"],
      scale_mode: "first",
      filename: "concat-v9",
      source_node_id: "v9",
    });
  });

  it("空视频卡 + 三条上游 ⇒ 顺序＝连线序，第一条仍是主", () => {
    const plan = resolveCardVideoConnect(emptyVideoCard(), "concat", {
      videoPaths: ["media/c.mp4", "media/a.mp4", "media/b.mp4"],
      audioPaths: [],
    });
    if (plan.state !== "ready") throw new Error(`应为 ready，实为 ${plan.state}`);
    expect(plan.body).toEqual({
      video_paths: ["media/c.mp4", "media/a.mp4", "media/b.mp4"],
      scale_mode: "first",
      filename: "concat-v9",
      source_node_id: "v9",
    });
  });

  it("★ 空视频卡 + 1 条同类型上游 ⇒ blocked，原因说清「至少两条」", () => {
    const plan = resolveCardVideoConnect(emptyVideoCard(), "concat", {
      videoPaths: ["media/a.mp4"],
      audioPaths: [],
    });
    if (plan.state !== "blocked") throw new Error(`应为 blocked，实为 ${plan.state}`);
    expect(plan.reason).toBe(CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_VIDEOS);
    expect(plan.reason).toContain("至少两条");
  });

  it("空视频卡 + 0 条 ⇒ 同一句（<2 是同一把尺子）；连进来的音频不算视频", () => {
    for (const upstream of [
      NO_UPSTREAM,
      { videoPaths: [], audioPaths: ["media/v1.mp3", "media/v2.mp3"] },
    ]) {
      const plan = resolveCardVideoConnect(emptyVideoCard(), "concat", upstream);
      if (plan.state !== "blocked") {
        throw new Error(`应为 blocked，实为 ${plan.state}`);
      }
      expect(plan.reason).toBe(CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_VIDEOS);
    }
  });

  it("空视频卡 + 上游视频路径不是工作区相对路径 ⇒ blocked 点名（不发出去吃 400）", () => {
    const plan = resolveCardVideoConnect(emptyVideoCard(), "concat", {
      videoPaths: ["media/a.mp4", "/files/x.mp4"],
      audioPaths: [],
    });
    if (plan.state !== "blocked") throw new Error(`应为 blocked，实为 ${plan.state}`);
    expect(plan.reason).toBe(CONNECT_UPSTREAM_VIDEO_PATH_INVALID_REASON);
  });

  it("空卡 + 合音／对口型 ⇒ blocked，各自可读原因（不是 not-a-media-card 的灰按钮）", () => {
    for (const op of ["embed-audio", "lip-sync"] as const) {
      const plan = resolveCardVideoConnect(emptyVideoCard(), op, {
        videoPaths: [],
        audioPaths: ["media/voice.mp3"],
      });
      if (plan.state !== "blocked") {
        throw new Error(`${op} 应为 blocked，实为 ${plan.state}`);
      }
      expect(plan.reason, op).toBe(
        op === "embed-audio"
          ? CONNECT_EMPTY_CARD_EMBED_AUDIO_NEEDS_VIDEO
          : CONNECT_EMPTY_CARD_LIP_SYNC_NEEDS_VIDEO,
      );
    }
  });

  it("★ 空音频卡 + 两条音频上游 ⇒ ready；体是整桶（source_node_id＝空卡 id）", () => {
    const plan = resolveCardVideoConnect(emptyAudioCard(), "concat", {
      videoPaths: ["media/x.mp4"],
      audioPaths: ["media/v1.mp3", "media/v2.mp3"],
    });
    if (plan.state !== "ready") throw new Error(`应为 ready，实为 ${plan.state}`);
    expect(plan.body).toEqual({
      video_paths: ["media/v1.mp3", "media/v2.mp3"],
      scale_mode: "first",
      filename: "concat-a9",
      source_node_id: "a9",
    });
  });

  it("空音频卡 + 1 条 ⇒ blocked，原因按音频说（同类型才拼）", () => {
    const plan = resolveCardVideoConnect(emptyAudioCard(), "concat", {
      videoPaths: [],
      audioPaths: ["media/v1.mp3"],
    });
    if (plan.state !== "blocked") throw new Error(`应为 blocked，实为 ${plan.state}`);
    expect(plan.reason).toBe(CONNECT_EMPTY_CARD_NEEDS_UPSTREAM_AUDIOS);
    expect(plan.reason).toContain("至少两条");
  });

  it("★ 有主卡回归：两条上游 ⇒ [主, 上游1, 上游2]（主不重复，空卡改动不越过边界）", () => {
    const plan = resolveCardVideoConnect(videoCard(), "concat", {
      videoPaths: ["media/b.mp4", "media/c.mp4"],
      audioPaths: [],
    });
    if (plan.state !== "ready") throw new Error(`应为 ready，实为 ${plan.state}`);
    expect(plan.body).toEqual({
      video_paths: ["media/face.mp4", "media/b.mp4", "media/c.mp4"],
      scale_mode: "first",
      filename: "concat-v1",
      source_node_id: "v1",
    });
  });
});

describe("合成音视频：卡是视频，上游音频连线进来", () => {
  it("★ 卡＋一条上游音频 ⇒ ready；体＝{video_path, audio_path, filename, replace:false, source_node_id}", () => {
    const plan = resolveCardVideoConnect(videoCard(), "embed-audio", {
      videoPaths: [],
      audioPaths: ["media/voice.mp3"],
    });
    if (plan.state !== "ready") throw new Error(`应为 ready，实为 ${plan.state}`);
    expect(plan.path).toBe(EMBED_AUDIO_API_PATH);
    expect(plan.body).toEqual({
      video_path: "media/face.mp4",
      audio_path: "media/voice.mp3",
      filename: "embed-v1",
      replace: false,
      source_node_id: "v1",
    });
  });

  it("没有上游音频 ⇒ blocked；多条上游音频 ⇒ blocked（只收一条，不静默挑第一条）", () => {
    for (const audioPaths of [[], ["media/a.mp3", "media/b.mp3"]]) {
      const plan = resolveCardVideoConnect(videoCard(), "embed-audio", {
        videoPaths: [],
        audioPaths,
      });
      if (plan.state !== "blocked") {
        throw new Error(`audioPaths=${audioPaths.length} 应为 blocked，实为 ${plan.state}`);
      }
    }
  });

  it("buildEmbedAudioCardBody：replace 固定 false（混音；卡上不做第二套开关）", () => {
    const body = buildEmbedAudioCardBody({
      nodeId: "v1",
      videoPath: "media/face.mp4",
      audioPath: "media/voice.mp3",
    });
    expect(body).toEqual({
      video_path: "media/face.mp4",
      audio_path: "media/voice.mp3",
      filename: "embed-v1",
      replace: false,
      source_node_id: "v1",
    });
  });
});

describe("★★ 对口型（P-318 跨单依赖：三条硬性逐格）", () => {
  it("★ ① 节点形态有 prompt 输入：对口型的 plan 是 opens-dialog（宿主据它开对话框）", () => {
    const plan = resolveCardVideoConnect(videoCard(), "lip-sync", {
      videoPaths: [],
      audioPaths: ["media/voice.mp3"],
    });
    if (plan.state !== "opens-dialog") {
      throw new Error(`应为 opens-dialog，实为 ${plan.state}`);
    }
    expect(plan.op).toBe("lip-sync");
    expect(plan.videoPath).toBe("media/face.mp4");
    expect(plan.audioPath).toBe("media/voice.mp3");
    expect(plan.nodeId).toBe("v1");
  });

  it("★ ② 空串不发键：prompt 空串/纯空白 ⇒ 体里不出现 prompt 键（旧四格请求不变）", () => {
    for (const prompt of ["", "   "]) {
      const body = buildLipSyncCardBody({
        nodeId: "v1",
        videoPath: "media/face.mp4",
        audioPath: "media/voice.mp3",
        prompt,
      });
      expect(body).not.toHaveProperty("prompt");
    }
  });

  it("★ ③ 非空逐字进请求体：trim 后原样进 prompt（内部空白一字不动）", () => {
    const body = buildLipSyncCardBody({
      nodeId: "v1",
      videoPath: "media/face.mp4",
      audioPath: "media/voice.mp3",
      prompt: "  说这句话时看向镜头  ",
    });
    expect(body.prompt).toBe("说这句话时看向镜头");
    const inner = buildLipSyncCardBody({
      nodeId: "v1",
      videoPath: "media/face.mp4",
      audioPath: "media/voice.mp3",
      prompt: "重读「时间」两个字",
    });
    expect(inner.prompt).toBe("重读「时间」两个字");
  });

  it("体的其余四格与面板（P-318 前）同契约：video_path/audio_path/filename/source_node_id", () => {
    const body = buildLipSyncCardBody({
      nodeId: "v1",
      videoPath: "media/face.mp4",
      audioPath: "media/voice.mp3",
      prompt: "",
    });
    expect(body.video_path).toBe("media/face.mp4");
    expect(body.audio_path).toBe("media/voice.mp3");
    expect(body.filename).toBe("lipsync-v1");
    expect(body.source_node_id).toBe("v1");
  });

  it("没有上游音频 ⇒ blocked；多条 ⇒ blocked（同一把尺子）", () => {
    for (const audioPaths of [[], ["media/a.mp3", "media/b.mp3"]]) {
      const plan = resolveCardVideoConnect(videoCard(), "lip-sync", {
        videoPaths: [],
        audioPaths,
      });
      if (plan.state !== "blocked") {
        throw new Error(`audioPaths=${audioPaths.length} 应为 blocked，实为 ${plan.state}`);
      }
    }
  });

  it("上游音频路径不是工作区相对路径 ⇒ blocked 点名音频", () => {
    const plan = resolveCardVideoConnect(videoCard(), "lip-sync", {
      videoPaths: [],
      audioPaths: ["https://example.com/a.mp3"],
    });
    if (plan.state !== "blocked") throw new Error(`应为 blocked，实为 ${plan.state}`);
    expect(plan.reason).toBe(CONNECT_UPSTREAM_AUDIO_PATH_INVALID_REASON);
  });
});

describe("输出名（P-304 增量验收）：默认不变／空回落／非法前拦／逐字进体", () => {
  it("默认名不变：不给名字 ⇒ concat-/embed-/lipsync-<节点id>（回归）", () => {
    expect(
      buildConcatCardBody({
        nodeId: "v1",
        mainPath: "media/a.mp4",
        upstreamPaths: ["media/b.mp4"],
      }).filename,
    ).toBe("concat-v1");
    expect(
      buildEmbedAudioCardBody({
        nodeId: "v1",
        videoPath: "media/a.mp4",
        audioPath: "media/b.mp3",
      }).filename,
    ).toBe("embed-v1");
    expect(
      buildLipSyncCardBody({
        nodeId: "v1",
        videoPath: "media/a.mp4",
        audioPath: "media/b.mp3",
        prompt: "",
      }).filename,
    ).toBe("lipsync-v1");
  });

  it("空串／纯空白 ⇒ 二选一取 (b)：回落默认名（界面用占位「留空＝默认名」说明）", () => {
    for (const raw of ["", "   "]) {
      expect(resolveConnectFilename(raw)).toEqual({ ok: true, filename: null });
      const body = buildConcatCardBody({
        nodeId: "v1",
        mainPath: "media/a.mp4",
        upstreamPaths: ["media/b.mp4"],
        filename: raw,
      });
      expect(body.filename).toBe("concat-v1");
    }
  });

  it("★ 已知媒体扩展名剥离（e1 2026-10-28 裁定①）：x.mp4→x、a.b.mp4→a.b、x→x", () => {
    expect(stripKnownMediaExtension("x.mp4")).toBe("x");
    expect(stripKnownMediaExtension("a.b.mp4")).toBe("a.b");
    expect(stripKnownMediaExtension("x")).toBe("x");
    // 大小写不敏感、连续已知扩展名一起剥、未知扩展名保留。
    expect(stripKnownMediaExtension("X.MP4")).toBe("X");
    expect(stripKnownMediaExtension("x.mp4.mov")).toBe("x");
    expect(stripKnownMediaExtension("x.xyz")).toBe("x.xyz");
    expect(stripKnownMediaExtension("我的 配音.mp3")).toBe("我的 配音");

    for (const [raw, expected] of [
      ["x.mp4", "x"],
      ["a.b.mp4", "a.b"],
      ["x", "x"],
      ["X.MOV", "X"],
      ["我的 配音.WAV", "我的 配音"],
    ] as const) {
      expect(resolveConnectFilename(raw)).toEqual({ ok: true, filename: expected });
    }
    // 未知扩展名原样保留（后端会再追加 .mp4）。
    expect(resolveConnectFilename("x.xyz")).toEqual({ ok: true, filename: "x.xyz" });
  });

  it("只写已知扩展名（.mp4）⇒ 剥完为空，拦下而不是悄悄用默认名", () => {
    for (const raw of [".mp4", " .MP4 "]) {
      const check = resolveConnectFilename(raw);
      if (check.ok) throw new Error(`${JSON.stringify(raw)} 应被拦下`);
      expect(check.reason).toBe(CONNECT_FILENAME_EMPTY_AFTER_EXTENSION_REASON);
    }
  });

  it("builder 兜底也剥扩展名（直接调也不出双扩展）", () => {
    expect(
      buildConcatCardBody({
        nodeId: "v1",
        mainPath: "media/a.mp4",
        upstreamPaths: ["media/b.mp4"],
        filename: "x.mp4",
      }).filename,
    ).toBe("x");
    expect(
      buildLipSyncCardBody({
        nodeId: "v1",
        videoPath: "media/a.mp4",
        audioPath: "media/b.mp3",
        prompt: "",
        filename: "我的 片.MP4",
      }).filename,
    ).toBe("我的 片");
  });

  it("非空名字**逐字**进体：中文／大小写／空格原样（不 trim）", () => {
    const name = "My 拼接片 2026";
    expect(resolveConnectFilename(name)).toEqual({ ok: true, filename: name });

    const concat = resolveCardVideoConnect(
      videoCard(),
      "concat",
      { videoPaths: ["media/b.mp4"], audioPaths: [] },
      name,
    );
    if (concat.state !== "ready") throw new Error(`应为 ready，实为 ${concat.state}`);
    expect(concat.body.filename).toBe(name);

    const embed = resolveCardVideoConnect(
      videoCard(),
      "embed-audio",
      { videoPaths: [], audioPaths: ["media/voice.mp3"] },
      name,
    );
    if (embed.state !== "ready") throw new Error(`应为 ready，实为 ${embed.state}`);
    expect(embed.body.filename).toBe(name);

    const lip = resolveCardVideoConnect(
      videoCard(),
      "lip-sync",
      { videoPaths: [], audioPaths: ["media/voice.mp3"] },
      name,
    );
    if (lip.state !== "opens-dialog") throw new Error(`应为 opens-dialog，实为 ${lip.state}`);
    expect(lip.filename).toBe(name);
  });

  it("非法字符 / \\ : * ? \" < > | 逐字一枪 ⇒ blocked（前端拦下不发请求）", () => {
    for (const bad of ["a/b", "a\\b", "a:b", "a*b", "a?b", 'a"b', "a<b", "a>b", "a|b"]) {
      const plan = resolveCardVideoConnect(
        videoCard(),
        "concat",
        { videoPaths: ["media/b.mp4"], audioPaths: [] },
        bad,
      );
      if (plan.state !== "blocked") {
        throw new Error(`名字 ${JSON.stringify(bad)} 应 blocked，实为 ${plan.state}`);
      }
      expect(plan.reason).toBe(CONNECT_FILENAME_FORBIDDEN_CHARS_REASON);
    }
  });

  it("纯点号 .／..／...（含首尾空白）⇒ blocked（后端会把它们当空名回落随机名）", () => {
    for (const bad of [".", "..", "...", "....", " .. "]) {
      const plan = resolveCardVideoConnect(
        videoCard(),
        "concat",
        { videoPaths: ["media/b.mp4"], audioPaths: [] },
        bad,
      );
      if (plan.state !== "blocked") {
        throw new Error(`名字 ${JSON.stringify(bad)} 应 blocked，实为 ${plan.state}`);
      }
      expect(plan.reason).toBe(CONNECT_FILENAME_DOT_ONLY_REASON);
    }
  });

  it("非法名对三条 op 都是同一道闸（含音频卡拼接）", () => {
    const videoOps = ["concat", "embed-audio", "lip-sync"] as const;
    for (const op of videoOps) {
      const plan = resolveCardVideoConnect(
        videoCard(),
        op,
        { videoPaths: ["media/b.mp4"], audioPaths: ["media/voice.mp3"] },
        "a/b",
      );
      expect(plan.state, op).toBe("blocked");
    }
    const audio = resolveCardVideoConnect(
      { id: "a1", type: "audio", data: { path: "media/a.mp3" } },
      "concat",
      { videoPaths: [], audioPaths: ["media/b.mp3"] },
      "a/b",
    );
    expect(audio.state).toBe("blocked");
  });
});

describe("collectUpstreamConnectInputs：边 → 上游素材路径（连线即输入的取数面）", () => {
  const nodes = new Map<string, { id: string; type: string; data: Record<string, unknown> }>(
    (
      [
        { id: "v-me", type: "video", data: { path: "media/me.mp4" } },
        { id: "v-up", type: "video", data: { path: "media/up.mp4" } },
        { id: "v-blank", type: "video", data: {} },
        { id: "a-up", type: "audio", data: { path: "media/voice.mp3" } },
        { id: "a-blank", type: "audio", data: { path: "   " } },
        { id: "i-up", type: "image", data: { path: "media/pic.png" } },
        { id: "t-up", type: "text", data: { path: "notes/a.md" } },
      ] as const
    ).map((node) => [node.id, node]),
  );
  const getNode = (id: string) => nodes.get(id);
  const edge = (source: string, target: string) => ({ source, target });

  it("按类型分桶：视频进 videoPaths、音频进 audioPaths；图/文不进", () => {
    const inputs = collectUpstreamConnectInputs(
      [edge("v-up", "v-me"), edge("a-up", "v-me"), edge("i-up", "v-me"), edge("t-up", "v-me")],
      getNode,
      "v-me",
    );
    expect(inputs.videoPaths).toEqual(["media/up.mp4"]);
    expect(inputs.audioPaths).toEqual(["media/voice.mp3"]);
  });

  it("连线序＝桶内顺序（拼接的先后就按这个来）", () => {
    const inputs = collectUpstreamConnectInputs(
      [edge("v-up", "v-me"), edge("a-up", "v-me"), edge("v-up", "v-me")],
      getNode,
      "v-me",
    );
    expect(inputs.videoPaths).toEqual(["media/up.mp4", "media/up.mp4"]);
    expect(inputs.audioPaths).toEqual(["media/voice.mp3"]);
  });

  it("空 path/纯空白 path 的上游不算素材（空白卡连着＝还没给料）", () => {
    const inputs = collectUpstreamConnectInputs(
      [edge("v-blank", "v-me"), edge("a-blank", "v-me")],
      getNode,
      "v-me",
    );
    expect(inputs.videoPaths).toEqual([]);
    expect(inputs.audioPaths).toEqual([]);
  });

  it("别人的边不进来；查不到的 source 跳过（防御，不抛）", () => {
    const inputs = collectUpstreamConnectInputs(
      [edge("v-up", "other"), edge("ghost", "v-me")],
      getNode,
      "v-me",
    );
    expect(inputs.videoPaths).toEqual([]);
    expect(inputs.audioPaths).toEqual([]);
  });
});

describe("渲染期取数键：keyOf/split 往返一致（zustand 选 primitive 防重渲）", () => {
  it("split(keyOf(x)) 与 x 等价；空输入的键是空串", () => {
    const inputs: ConnectUpstreamInputs = {
      videoPaths: ["media/a.mp4", "media/b.mp4"],
      audioPaths: ["media/v.mp3"],
    };
    expect(splitUpstreamConnectInputs(upstreamConnectKeyOf(inputs))).toEqual(inputs);
    expect(upstreamConnectKeyOf(NO_UPSTREAM)).toBe("");
    expect(splitUpstreamConnectInputs("")).toEqual(NO_UPSTREAM);
  });
});

// ── ★★ P-358 第二步：连线即见的纯判据（边界/防御）────────────────────────
//
// 卡片层（`MediaNode.connectOps.test.tsx`）钉"上屏那几句"；这里钉**判据的边界**：
// 非媒体目标卡不说话、认不出的源类型说不参与、重复作用压计数、键往返不丢边。
describe("连线即见（P-358 第二步）：describeIncomingConnectFeedback 的边界", () => {
  const VIDEO_TARGET = { id: "v-me", type: "video", data: { path: "media/face.mp4" } };

  it("非 image/video/audio 目标卡 ⇒ 空表（file/占位卡没有可解释的接收面）", () => {
    expect(
      describeIncomingConnectFeedback({
        target: { id: "f-me", type: "file", data: { path: "docs/a.txt" } },
        edges: [{ id: "e1", sourceType: "image", sourcePath: "images/a.png" }],
      }),
    ).toEqual([]);
  });

  it("认不出的源类型 ⇒ 明说「目标卡不吃未知类型」（不静默、不抛）", () => {
    const lines = describeIncomingConnectFeedback({
      target: VIDEO_TARGET,
      edges: [{ id: "e1", sourceType: "mystery", sourcePath: "x" }],
    });
    expect(lines.map((line) => line.text)).toEqual([
      "这条线暂不参与（目标卡不吃未知类型）",
    ]);
  });

  it("库里查不到的源（sourceType 空）同走「未知类型」，不猜成媒体", () => {
    const lines = describeIncomingConnectFeedback({
      target: VIDEO_TARGET,
      edges: [{ id: "e1", sourceType: undefined, sourcePath: undefined }],
    });
    expect(lines.map((line) => line.text)).toEqual([
      "这条线暂不参与（目标卡不吃未知类型）",
    ]);
  });

  it("表格源 ⇒「目标卡不吃表格」（非媒体类型的名词逐类点名）", () => {
    const lines = describeIncomingConnectFeedback({
      target: VIDEO_TARGET,
      edges: [{ id: "e1", sourceType: "table", sourcePath: "tables/a.json" }],
    });
    expect(lines.map((line) => line.text)).toEqual(["这条线暂不参与（目标卡不吃表格）"]);
  });

  it("同一作用出现多次 ⇒ 汇总压成 ×N（每一条边仍然算到账上）", () => {
    const lines = describeIncomingConnectFeedback({
      target: { id: "i-me", type: "image", data: { path: "images/face.png" } },
      edges: [
        { id: "e1", sourceType: "image", sourcePath: "images/a.png" },
        { id: "e2", sourceType: "image", sourcePath: "images/b.png" },
      ],
    });
    expect(formatConnectFeedback(lines)).toBe("连线：图片参考 ×2");
  });

  it("音频卡：音频上游只进拼接汇总，不重复一句「音频参考」", () => {
    const lines = describeIncomingConnectFeedback({
      target: { id: "a-me", type: "audio", data: { path: "media/voice.mp3" } },
      edges: [{ id: "e1", sourceType: "audio", sourcePath: "media/voice2.mp3" }],
    });
    expect(lines.map((line) => line.text)).toEqual([
      "拼接上游（已连 1 条，至少 2 条可拼）",
    ]);
  });

  it("空入边 ⇒ 空表（不产生空句）", () => {
    expect(describeIncomingConnectFeedback({ target: VIDEO_TARGET, edges: [] })).toEqual([]);
    expect(formatConnectFeedback([])).toBeNull();
  });
});

describe("连线即见：入边键 keyOf/split 往返（含别人的边不进键）", () => {
  const nodes = new Map<string, { type: string; data: { path: string } }>([
    ["v-up", { type: "video", data: { path: "media/a.mp4" } }],
    ["t-up", { type: "text", data: { path: "texts/a.txt" } }],
    ["ghost", { type: "video", data: { path: "" } }],
  ]);
  const getNode = (nodeId: string) => nodes.get(nodeId);

  it("往返一致：边 id/类型/路径三格都回来了", () => {
    const edges = [
      { id: "v-up->v-me", source: "v-up", target: "v-me" },
      { id: "t-up->v-me", source: "t-up", target: "v-me" },
    ];
    const key = incomingConnectKeyOf(edges, getNode, "v-me");
    expect(splitIncomingConnectKey(key)).toEqual([
      { id: "v-up->v-me", sourceType: "video", sourcePath: "media/a.mp4" },
      { id: "t-up->v-me", sourceType: "text", sourcePath: "texts/a.txt" },
    ]);
  });

  it("别的目标卡的边不进键；空键拆回空表", () => {
    const key = incomingConnectKeyOf(
      [{ id: "v-up->other", source: "v-up", target: "other" }],
      getNode,
      "v-me",
    );
    expect(key).toBe("");
    expect(splitIncomingConnectKey("")).toEqual([]);
  });

  it("上游卡从空到有片 ⇒ 键会变（否则「还没有内容」会冒充新状态）", () => {
    const before = incomingConnectKeyOf(
      [{ id: "ghost->v-me", source: "ghost", target: "v-me" }],
      getNode,
      "v-me",
    );
    nodes.set("ghost", { type: "video", data: { path: "media/new.mp4" } });
    const after = incomingConnectKeyOf(
      [{ id: "ghost->v-me", source: "ghost", target: "v-me" }],
      getNode,
      "v-me",
    );
    expect(after).not.toBe(before);
  });
});
