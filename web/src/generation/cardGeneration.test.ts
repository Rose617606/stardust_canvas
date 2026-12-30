/** 「单卡跑」那一格判断：卡上有什么 ⇒ 发哪条口、发什么体 —— 单元测（2026-10-10 夜班 B1）。
 *
 * 判据与卡片共用**同一个** `resolveCardGeneration`（见 `cardGeneration.ts` 的 Why：
 * 卡片决定"画不画按钮/禁不禁用"、这层决定"发什么"，两处各写一份就会漂成
 * "点得动但发出去 400"）。
 *
 * 期望值出处（逐键）：`src/server/routers/generation.py` 的 DTO 表（E-16/E-17/E-⑨）
 * 与 `canvas/generation_task_card.py` 的卡形状；前端侧见 `cardGeneration.ts` 模块头。
 */

import { describe, expect, it } from "vitest";
import {
  DEFAULT_CARD_BACKEND,
  resolveCardGeneration,
  type CardGenerateNode,
} from "./cardGeneration";
import { GENERATE_IMAGE_API_PATH, GENERATE_VIDEO_API_PATH } from "./generationApi";

function card(overrides: Partial<CardGenerateNode>): CardGenerateNode {
  return {
    id: "card-1",
    type: "image",
    data: { model_id: "wf-1", prompt: "画一只猫" },
    ...overrides,
  };
}

describe("resolveCardGeneration：哪张卡有「生成」入口", () => {
  it("图片任务卡（有 model_id＋prompt）⇒ ready，打同步口 /api/generate/image", () => {
    const plan = resolveCardGeneration(card({}));
    expect(plan.state).toBe("ready");
    if (plan.state !== "ready") return;
    expect(plan.media).toBe("image");
    expect(plan.path).toBe(GENERATE_IMAGE_API_PATH);
  });

  it("★ 体逐键：文件名照 `img2image-<节点id>`、model_id 是卡上那份、source/replace 都指**它自己**", () => {
    const plan = resolveCardGeneration(card({ id: "card-7" }));
    if (plan.state !== "ready") throw new Error("应当 ready");
    // `toEqual` 是**全等**：多一个键（历史上曾有 `position`）在这里当场红。
    expect(plan.body).toEqual({
      backend: DEFAULT_CARD_BACKEND,
      model_id: "wf-1",
      prompt: "画一只猫",
      filename: "img2image-card-7",
      // 卡上「生成/重试」发的那两格（打包产物中按请求体字段可搜）：目标就是它自己
      //（台账 §九-6）。我方后端收下不消费（E 族已登记）——照发，等它接上。
      source_node_id: "card-7",
      replace_node_id: "card-7",
    });
  });

  it("★ 上游图（references.imagePaths）⇒ body 写 image_paths；空串占位被滤掉", () => {
    // 跨类型传参终点（2026-10-17 B 第三层）：`resolveReferenceImages` 在"位置对齐"
    // 分支里会保留空串占位（`cardReferences.ts` 差异 3），这里只送真实路径。
    const plan = resolveCardGeneration(card({ id: "card-7" }), {
      imagePaths: ["images/a.png", "", "images/b.png"],
    });
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body).toEqual({
      backend: DEFAULT_CARD_BACKEND,
      model_id: "wf-1",
      prompt: "画一只猫",
      filename: "img2image-card-7",
      source_node_id: "card-7",
      replace_node_id: "card-7",
      image_paths: ["images/a.png", "images/b.png"],
    });
  });

  it("不传 references（或空表 / 全空串）⇒ image_paths 整键缺席（后端把空表当没带）", () => {
    const emptyCases: Array<Parameters<typeof resolveCardGeneration>[1]> = [
      undefined,
      {},
      { imagePaths: [] },
      { imagePaths: ["", ""] },
    ];
    for (const references of emptyCases) {
      const plan = resolveCardGeneration(card({ id: "card-7" }), references);
      if (plan.state !== "ready") throw new Error("应当 ready");
      expect(plan.body).not.toHaveProperty("image_paths");
    }
  });

  it("★ 上游视频（references.videoPaths）⇒ 视频体写 video_paths；空串占位被滤掉", () => {
    // 跨类型传参第二刀（2026-10-17）：`resolveReferenceVideos` 的输出就是这一格。
    // `flashvsr_upscale` 的货单有 `params.video_paths → load_video.file` 落点
    //（`comfyui-workflows/flashvsr_upscale.manifest.json`）。
    const plan = resolveCardGeneration(
      card({ id: "v7", type: "video", data: { model_id: "flashvsr_upscale", prompt: "放大" } }),
      { videoPaths: ["media/up.mp4", ""] },
    );
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.path).toBe(GENERATE_VIDEO_API_PATH);
    expect(plan.body.video_paths).toEqual(["media/up.mp4"]);
  });

  it("不传 videoPaths（或空表 / 全空串）⇒ video_paths 整键缺席", () => {
    const emptyCases: Array<Parameters<typeof resolveCardGeneration>[1]> = [
      undefined,
      {},
      { videoPaths: [] },
      { videoPaths: ["", ""] },
    ];
    for (const references of emptyCases) {
      const plan = resolveCardGeneration(
        card({ id: "v7", type: "video", data: { model_id: "flashvsr_upscale", prompt: "放大" } }),
        references,
      );
      if (plan.state !== "ready") throw new Error("应当 ready");
      expect(plan.body).not.toHaveProperty("video_paths");
    }
  });

  it("图片卡不会被 references.videoPaths 带出 video_paths（该键只属视频口）", () => {
    const plan = resolveCardGeneration(card({ id: "card-7" }), {
      videoPaths: ["media/up.mp4"],
    });
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body).not.toHaveProperty("video_paths");
  });

  it("★ 上游音频（references.audioPaths）⇒ h3_lipsync 视频体写 audio_paths；空串占位被滤掉", () => {
    // 跨类型传参第三刀（2026-10-17）：`resolveReferenceAudios` 的输出就是这一格。
    // 实读货单：只有 `h3_lipsync.manifest.json` 有 `params.audio_paths → load_audio.audio`
    // 落点（见 `AUDIO_REFERENCE_VIDEO_WORKFLOWS`）。
    const plan = resolveCardGeneration(
      card({ id: "v7", type: "video", data: { model_id: "h3_lipsync", prompt: "对上口型" } }),
      { audioPaths: ["media/up.mp3", ""] },
    );
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.path).toBe(GENERATE_VIDEO_API_PATH);
    expect(plan.body.audio_paths).toEqual(["media/up.mp3"]);
  });

  it("不传 audioPaths（或空表 / 全空串）⇒ audio_paths 整键缺席", () => {
    const emptyCases: Array<Parameters<typeof resolveCardGeneration>[1]> = [
      undefined,
      {},
      { audioPaths: [] },
      { audioPaths: ["", ""] },
    ];
    for (const references of emptyCases) {
      const plan = resolveCardGeneration(
        card({ id: "v7", type: "video", data: { model_id: "h3_lipsync", prompt: "对上口型" } }),
        references,
      );
      if (plan.state !== "ready") throw new Error("应当 ready");
      expect(plan.body).not.toHaveProperty("audio_paths");
    }
  });

  it("图片卡不会被 references.audioPaths 带出 audio_paths（该键只属视频口；图片 DTO 也不收）", () => {
    const plan = resolveCardGeneration(card({ id: "card-7" }), {
      audioPaths: ["media/up.mp3"],
    });
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body).not.toHaveProperty("audio_paths");
  });

  it("★ 上游文本（references.textPaths）⇒ 图片体写 text_paths；空串占位被滤掉", () => {
    // 跨类型传参第四刀（2026-10-27）：`resolveReferenceTexts` 的输出就是这一格。
    // 后端收下后落卡的 `referenceTextIds`，执行器读文件拼 prompt；不交给引擎。
    const plan = resolveCardGeneration(card({ id: "card-7" }), {
      textPaths: ["notes/brief.md", "", "notes/style.md"],
    });
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body.text_paths).toEqual(["notes/brief.md", "notes/style.md"]);
  });

  it("★ 上游文本 ⇒ 视频体同样写 text_paths（视频 DTO 十五格认它）", () => {
    const plan = resolveCardGeneration(
      card({ id: "v7", type: "video", data: { model_id: "h3_t2v", prompt: "做成视频" } }),
      { textPaths: ["notes/brief.md"] },
    );
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.path).toBe(GENERATE_VIDEO_API_PATH);
    expect(plan.body.text_paths).toEqual(["notes/brief.md"]);
  });

  it("不传 textPaths（或空表 / 全空串）⇒ text_paths 整键缺席", () => {
    const emptyCases: Array<Parameters<typeof resolveCardGeneration>[1]> = [
      undefined,
      {},
      { textPaths: [] },
      { textPaths: ["", ""] },
    ];
    for (const references of emptyCases) {
      const plan = resolveCardGeneration(card({ id: "card-7" }), references);
      if (plan.state !== "ready") throw new Error("应当 ready");
      expect(plan.body).not.toHaveProperty("text_paths");
    }
  });

  it('★ 体里恒不出现 position 这一格（同步口 DTO 十二格没有它——⚑ 2026-10-10 夜订正）', () => {
    // 证据链（对照复核 §2.1 与我复跑一致；脚本＝`repro_position.py`（B1 复现脚本，不入本仓））：
    //   真 create_app ＋ TestClient ＋ 替身引擎：
    //   带 position  → 400 {"code":"INVALID_REQUEST","message":"property position should not exist"}
    //   去掉 position → 201 {"ok":true,"nodeId":…,"executionId":…,"plan":{…}}
    // 这条位置本来是**自加键**（十二格里没有），三条验收门都抓不到它。
    const plan = resolveCardGeneration(card({ id: "card-7" }));
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body).not.toHaveProperty("position");
  });

  it("卡上有自己的 backend ⇒ 用它；没有 ⇒ 缺省 comfyui（我方唯一执行者）", () => {
    const withBackend = resolveCardGeneration(
      card({ data: { model_id: "wf-1", prompt: "x", backend: "comfyui" } }),
    );
    if (withBackend.state !== "ready") throw new Error("应当 ready");
    expect(withBackend.body.backend).toBe("comfyui");

    const blank = resolveCardGeneration(
      card({ data: { model_id: "wf-1", prompt: "x", backend: "   " } }),
    );
    if (blank.state !== "ready") throw new Error("应当 ready");
    expect(blank.body.backend).toBe(DEFAULT_CARD_BACKEND);
  });

  it("params 只在非空对象时带上（空表不带——多一个空键只会让载荷看着像给过一份）", () => {
    const plan = resolveCardGeneration(
      card({ data: { model_id: "wf-1", prompt: "x", params: { steps: "20" } } }),
    );
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body.params).toEqual({ steps: "20" });

    const empty = resolveCardGeneration(
      card({ data: { model_id: "wf-1", prompt: "x", params: {} } }),
    );
    if (empty.state !== "ready") throw new Error("应当 ready");
    expect(empty.body).not.toHaveProperty("params");
  });

  // ★ C2（2026-10-17）：数字参数**不许静默丢**。
  // 执行器 `group_execution.read_string_record` 逐值判 `isinstance(item, str)`
  // （`readStringRecord` 同一口径，parity 钉在 `tests/canvas/test_group_executor.py`）
  // ⇒ 数字在提交后会被丢掉、工作流回默认值，用户以为改了其实没改。
  // 选甲（前端提交前归一）：DTO 契约是 `Record<string,string>`，且 `cardDuration.ts`
  // 已按同一条路走（写字符串，ComfyUI 收载荷时按输入类型强转）。
  it("★ 数字参数 ⇒ 提交前归一成字符串（后端只收字符串值，否则静默丢）", () => {
    const plan = resolveCardGeneration(
      card({
        data: {
          model_id: "wf-1",
          prompt: "x",
          params: { "140:133.value": 10, "3.cfg": 7.5, "3.seed": 0 },
        },
      }),
    );
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body.params).toEqual({
      "140:133.value": "10",
      "3.cfg": "7.5",
      "3.seed": "0",
    });
  });

  // ★ C2 必修（2026-10-17）：布尔值一律 blocked，**不归一成字符串**。
  // 下游 ComfyUI 的 BOOLEAN 输入强转是 `bool(val)`（`ComfyUI/execution.py` 的
  // `if input_type == "BOOLEAN": val = bool(val)`）——任何非空字符串都是 True
  // ⇒ 把 false 归一成 "false" 送到 BOOLEAN 输入会变成 True，是**静默反向**。
  // 仓内确有 BOOLEAN 落点：`comfyui-workflows/flashvsr_upscale.json` 的
  // `offload` / `tiny_long`（货单声明落点，且 `media_type: "video"` 会出现在生成菜单）。
  it('★ 布尔参数（true/false）⇒ 同样 blocked，不归一（BOOLEAN 用 bool(val)，"false" 也是 True）', () => {
    for (const value of [false, true]) {
      const plan = resolveCardGeneration(
        card({ data: { model_id: "wf-1", prompt: "x", params: { offload: value } } }),
      );
      expect(plan.state).toBe("blocked");
      if (plan.state !== "blocked") continue;
      expect(plan.reason).toContain("offload");
      expect(plan.reason).toContain("params");
    }
  });

  it("★ params 里有非标量值（对象/数组/null）⇒ blocked 并点名那个键（不许静默丢）", () => {
    const cases: Record<string, unknown>[] = [
      { nested: { a: 1 } },
      { list: [1, 2] },
      { missing: null },
    ];
    for (const params of cases) {
      const plan = resolveCardGeneration(
        card({ data: { model_id: "wf-1", prompt: "x", params } }),
      );
      expect(plan.state).toBe("blocked");
      if (plan.state !== "blocked") continue;
      expect(plan.reason).toContain(Object.keys(params)[0]);
      expect(plan.reason).toContain("params");
    }
  });

  it("★ 非有限数字（NaN/Infinity）⇒ blocked：JSON 会把它写成 null，后端照样静默丢", () => {
    for (const value of [Number.NaN, Number.POSITIVE_INFINITY]) {
      const plan = resolveCardGeneration(
        card({ data: { model_id: "wf-1", prompt: "x", params: { steps: value } } }),
      );
      expect(plan.state).toBe("blocked");
      if (plan.state !== "blocked") continue;
      expect(plan.reason).toContain("steps");
    }
  });
});

describe("resolveCardGeneration：什么时候不给入口 / 什么时候禁用", () => {
  it("产品卡（有 path、没有 model_id）⇒ 不是任务卡，连行都不画", () => {
    expect(
      resolveCardGeneration(card({ type: "image", data: { name: "一张图", path: "media/a.png" } }))
        .state,
    ).toBe("not-a-task-card");
  });

  it("file / text 节点 ⇒ 不是任务卡", () => {
    expect(
      resolveCardGeneration(card({ type: "file", data: { model_id: "wf-1" } })).state,
    ).toBe("not-a-task-card");
    expect(
      resolveCardGeneration(card({ type: "text", data: { model_id: "wf-1" } })).state,
    ).toBe("not-a-task-card");
  });

  it("图片卡缺提示词 ⇒ blocked（DTO 那条 @IsNotEmpty 会被 400；本地先说清）", () => {
    const plan = resolveCardGeneration(card({ data: { model_id: "wf-1" } }));
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("image");
    expect(plan.reason).toContain("提示词");
  });

  it("**未登记在「必填」表里**的视频卡缺提示词 ⇒ 照样 ready（视频 DTO 的 prompt 是可选，别顺手拉平）", () => {
    const plan = resolveCardGeneration(card({ type: "video", data: { model_id: "wf-h3" } }));
    expect(plan.state).toBe("ready");
    if (plan.state !== "ready") return;
    expect(plan.path).toBe(GENERATE_VIDEO_API_PATH);
    expect(plan.body).not.toHaveProperty("prompt");
    expect(plan.body.filename).toBe("img2video-card-1");
  });

  // ★ 旧期望为什么变：2026-10-17 之前"视频卡缺提示词 ⇒ 照样 ready"是一刀切的
  //   （早先那条用例的标题），但本仓**按模型分叉**（`cardGeneration.ts` 的
  //   `PROMPT_REQUIRED_VIDEO_WORKFLOWS`）：H3 系列空串会静默落回工作流文件里的
  //   英文动作片占位词 ⇒ 必须拦；只有未登记的模型才放行空提示词。
  it("`h3_t2v` ＋ 空提示词 ⇒ blocked（空串会静默落回 `140:131` 的英文动作片占位词）", () => {
    const plan = resolveCardGeneration(
      card({ type: "video", data: { model_id: "h3_t2v" } }),
    );
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("video");
    expect(plan.reason).toContain("提示词");
  });

  it("`h3_lipsync` ＋ 空提示词 ⇒ blocked（货单同样声明 video、提示词节点 `140:131` 默认值同是占位词）", () => {
    // 证据（回源实读）：`comfyui-workflows/h3_lipsync.manifest.json` 的
    // `media_type` 是 `"video"`（⇒ `WorkflowLibrary.list_workflows` 会列出它、
    // AddNodeMenu 会当视频卡可开）；它的 `params.prompt` 落点 `140:131`
    // （`h3_lipsync.json`）默认值同样是一整段英文动作片占位词。
    const plan = resolveCardGeneration(
      card({ type: "video", data: { model_id: "h3_lipsync" } }),
    );
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("video");
    expect(plan.reason).toContain("提示词");
  });

  it('图片 ＋ 全空白提示词（"   "）⇒ blocked：判空口径是 trim 后为空（旧期望只看精确空串）', () => {
    // 旧期望：`prompt === ""` 才算空（DTO 的 `@IsNotEmpty` 口径）。但卡面这一层
    // 照编辑器 `countedText.trim().length > 0`——全空白
    // 在卡上等于"没写"，放行等于拿一个看不见的值去换一次生成。
    const plan = resolveCardGeneration(
      card({ type: "image", data: { model_id: "wf-1", prompt: "   " } }),
    );
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("image");
    expect(plan.reason).toContain("提示词");
  });

  it("★ 上游文本正文 ⇒ 拼进提交体 prompt（卡上 prompt 为空也可提交）", () => {
    const plan = resolveCardGeneration(
      card({ type: "image", data: { model_id: "wf-1", prompt: "" } }),
      { referenceTextContent: "  一张旧书店的照片  " },
    );
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body.prompt).toContain("<reference_text>");
    expect(plan.body.prompt).toContain("一张旧书店的照片");
    // 空 prompt ⇒ 参考正文兼作 user_prompt（恒拼主指令段）。
    expect(plan.body.prompt).toContain(
      "\n\n<user_prompt>\n一张旧书店的照片\n</user_prompt>",
    );
    expect(plan.body).not.toHaveProperty("text_paths");
  });

  it("★ 连点两次不套娃：写回的提交体再进 compose 字节不变", () => {
    const first = resolveCardGeneration(
      card({ type: "image", data: { model_id: "wf-1", prompt: "" } }),
      { referenceTextContent: "一张旧书店的照片" },
    );
    if (first.state !== "ready") throw new Error("第一次应当 ready");
    const second = resolveCardGeneration(
      card({ type: "image", data: { model_id: "wf-1", prompt: first.body.prompt } }),
      { referenceTextContent: "一张旧书店的照片" },
    );
    if (second.state !== "ready") throw new Error("第二次应当 ready");
    expect(second.body.prompt).toBe(first.body.prompt);
    // 前导句本身含 `<reference_text>` 字样，按真正的参考段标记（`\n\n<reference_text>\n`）计段数。
    expect(first.body.prompt.split("\n\n<reference_text>\n").length - 1).toBe(1);
  });

  it("卡上有 prompt ＋ 上游文本 ⇒ 两段都在（参考在前、用户提示词在后）", () => {
    const plan = resolveCardGeneration(card({ id: "card-7" }), {
      referenceTextContent: "参考正文",
    });
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body.prompt).toContain("<reference_text>\n参考正文\n</reference_text>");
    expect(plan.body.prompt).toContain("<user_prompt>\n画一只猫\n</user_prompt>");
  });

  it("渲染期只给 hasTextReference ⇒ 空 prompt 也 ready（按钮可点；点击时才读正文）", () => {
    const plan = resolveCardGeneration(
      card({ type: "image", data: { model_id: "wf-1", prompt: "" } }),
      { hasTextReference: true },
    );
    expect(plan.state).toBe("ready");
  });

  it("上游文本为空 ⇒ 空 prompt 仍 blocked（点击那一刻要拦）", () => {
    const plan = resolveCardGeneration(
      card({ type: "image", data: { model_id: "wf-1", prompt: "" } }),
      { referenceTextContent: "   " },
    );
    expect(plan.state).toBe("blocked");
  });

  it("★ `h3_t2v` ＋ 上游图 ⇒ ready 且体带 image_paths（货单有 `load_first_frame`／`load_last_frame` 落点）", () => {
    const plan = resolveCardGeneration(
      card({ type: "video", data: { model_id: "h3_t2v", prompt: "镜头推进" } }),
      { imagePaths: ["images/a.png"] },
    );
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.path).toBe(GENERATE_VIDEO_API_PATH);
    expect(plan.body.image_paths).toEqual(["images/a.png"]);
  });

  it("★ `h3_lipsync` / `flashvsr_upscale` ＋ 上游图 ⇒ blocked（货单没有 image_paths 落点，传了必 workflow-unusable）", () => {
    // 这两个 manifest 里没有 `image_paths` 键（grep `comfyui-workflows/*.manifest.json`）⇒
    // 引擎收到非空表会判 `workflow-unusable`，而失败发生在同步口 201 之后的**后台**，
    // 前端看不到。所以在点击这一刻本地拦住（先例＝`PROMPT_REQUIRED_VIDEO_WORKFLOWS`）。
    for (const modelId of ["h3_lipsync", "flashvsr_upscale"]) {
      const plan = resolveCardGeneration(
        card({ type: "video", data: { model_id: modelId, prompt: "镜头推进" } }),
        { imagePaths: ["images/a.png"] },
      );
      expect(plan.state).toBe("blocked");
      if (plan.state !== "blocked") continue;
      expect(plan.media).toBe("video");
      expect(plan.reason).toContain("参考图");
      expect(plan.reason).toContain(modelId);
    }
  });

  it("★ `h3_lipsync` ＋ 上游视频 ⇒ ready 且体带 video_paths（货单有 `load_video.file` 落点）", () => {
    const plan = resolveCardGeneration(
      card({ type: "video", data: { model_id: "h3_lipsync", prompt: "对上口型" } }),
      { videoPaths: ["media/up.mp4"] },
    );
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body.video_paths).toEqual(["media/up.mp4"]);
  });

  it("★ 视频工作流不在参考视频能力集合（h3_t2v）＋ 上游视频 ⇒ blocked 并点名工作流", () => {
    // `h3_t2v.manifest.json` 的 params 只有 prompt / duration / aspect_ratio /
    // image_paths——没有 `video_paths` 落点 ⇒ 引擎收到非空表会让整条工作流不可用，
    // 而失败在同步口 201 之后的**后台**，前端看不见。所以在点击这一刻本地拦住
    //（先例＝ `IMAGE_REFERENCE_VIDEO_WORKFLOWS` 那张集合）。
    const plan = resolveCardGeneration(
      card({ type: "video", data: { model_id: "h3_t2v", prompt: "镜头推进" } }),
      { videoPaths: ["media/up.mp4"] },
    );
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("video");
    expect(plan.reason).toContain("参考视频");
    expect(plan.reason).toContain("h3_t2v");
  });

  it("★ 视频工作流不在参考音频能力集合（h3_t2v）＋ 上游音频 ⇒ blocked 并点名工作流", () => {
    // `h3_t2v.manifest.json` 的 params 没有 `audio_paths` 落点 ⇒ 引擎收到非空音频桶
    // 会让整条工作流不可用（`workflow-unusable`），而失败在同步口 201 之后的**后台**，
    // 前端看不见。所以在点击这一刻本地拦住（判据见 `AUDIO_REFERENCE_VIDEO_WORKFLOWS`）。
    const plan = resolveCardGeneration(
      card({ type: "video", data: { model_id: "h3_t2v", prompt: "镜头推进" } }),
      { audioPaths: ["media/up.mp3"] },
    );
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("video");
    expect(plan.reason).toContain("参考音频");
    expect(plan.reason).toContain("h3_t2v");
  });

  it("★ h3_lipsync ＋ 上游视频＋音频同时带 ⇒ video_paths 与 audio_paths 两个键都在", () => {
    const plan = resolveCardGeneration(
      card({ type: "video", data: { model_id: "h3_lipsync", prompt: "对上口型" } }),
      { videoPaths: ["media/up.mp4"], audioPaths: ["media/up.mp3"] },
    );
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body.video_paths).toEqual(["media/up.mp4"]);
    expect(plan.body.audio_paths).toEqual(["media/up.mp3"]);
  });

  it("音频卡 ⇒ blocked：我方没有「把音频卡跑起来」的 HTTP 口（见报告栏 5 的登记）", () => {
    const plan = resolveCardGeneration(
      card({ type: "audio", data: { model_id: "wf-audio", prompt: "念这段" } }),
    );
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("audio");
    expect(plan.reason).toContain("音频");
  });
});

// ── FlashVSR 宽高预算闸（P-93，2026-10-19）────────────────────────────────
//
// 规格：单字段 128..2048 step 64；提交前再算宽×高 ≤ 589,824
// （= 1152×2048 ÷ scale²，成功枪 576×1024／scale=2 正好用满，32GB 已验证）。
// 按用户 2026-10-19 的 UX 标准（有上限、不 OOM、大值给提示）：超预算 blocked，
// **不静默钳制**（改宽或改高都会改掉用户意图）。
describe("resolveCardGeneration：FlashVSR 宽高预算闸（P-93）", () => {
  function flashvsrCard(params?: Record<string, unknown>): CardGenerateNode {
    return card({
      id: "v1",
      type: "video",
      data: {
        model_id: "flashvsr_upscale",
        prompt: "放大",
        ...(params === undefined ? {} : { params }),
      },
    });
  }

  it("576×1024 ⇒ ready；不传 params 也按缺省 576×1024 ⇒ ready", () => {
    expect(resolveCardGeneration(flashvsrCard({ width: "576", height: "1024" })).state).toBe(
      "ready",
    );
    expect(resolveCardGeneration(flashvsrCard()).state).toBe("ready");
  });

  it("★ 预算边界：589,824 px 放行（768×768 同面积也放行——闸看面积）", () => {
    // 64 步进 ⇒ 输入面积只能是 64×64=4,096 的整数倍；589,824 = 4,096×144。
    expect(resolveCardGeneration(flashvsrCard({ width: "768", height: "768" })).state).toBe(
      "ready",
    );
  });

  it("★ 预算上方的第一格可表示面积 593,920（320×1856）⇒ blocked", () => {
    // 面积只能是 4,096 的倍数（宽高都是 64 的倍数）⇒ 589,825 在步进网格上不存在；
    // 144 之后的下一个乘积是 145 = 5×29 ⇒ 320×1856 = 593,920，是最近的一格。
    const plan = resolveCardGeneration(flashvsrCard({ width: "320", height: "1856" }));
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("video");
    expect(plan.reason).toContain("589,824");
    expect(plan.reason).toContain("576×1024");
    expect(plan.reason).toContain("593,920");
    expect(plan.reason).toContain("OOM");
    expect(plan.reason).toContain("请调小宽或高");
  });

  it("1024×1024（1,048,576 px）⇒ blocked，理由点名预算与 OOM", () => {
    const plan = resolveCardGeneration(flashvsrCard({ width: "1024", height: "1024" }));
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("video");
    expect(plan.reason).toContain("589,824");
    expect(plan.reason).toContain("576×1024");
    expect(plan.reason).toContain("OOM");
    expect(plan.reason).toContain("请调小宽或高");
  });

  it("★ 缺 height ⇒ 用缺省 1024：只写 width=1024 ⇒ blocked（1024×1024）", () => {
    const plan = resolveCardGeneration(flashvsrCard({ width: "1024" }));
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.reason).toContain("1024×1024");
  });

  it("2048×256（524,288 px）⇒ ready（max 合法，面积仍在预算内）", () => {
    expect(resolveCardGeneration(flashvsrCard({ width: "2048", height: "256" })).state).toBe(
      "ready",
    );
  });

  it("★ 旧数据非法值也 blocked 并点名键（不只靠 UI）：非步进 / 越界 / 非数字串", () => {
    const cases: Array<{ key: string; params: Record<string, unknown> }> = [
      { key: "width", params: { width: "577", height: "1024" } },
      { key: "width", params: { width: "abc", height: "1024" } },
      { key: "width", params: { width: 4096, height: "1024" } },
      { key: "height", params: { width: "576", height: "2049" } },
      { key: "height", params: { width: "576", height: "1025" } },
    ];
    for (const { key, params } of cases) {
      const plan = resolveCardGeneration(flashvsrCard(params));
      expect(plan.state).toBe("blocked");
      if (plan.state !== "blocked") continue;
      expect(plan.reason).toContain(key);
      expect(plan.reason).toContain("128..2048");
    }
  });

  it("★ legacy 键绕过：只有 flashvsr_ksampler.width/height 时按旧键判，16384 ⇒ blocked", () => {
    // 旧卡可能只有改名前的键。`normalizeCardParams` 会原样带进提交体，而闸若只读
    // canonical `width/height`，就会拿缺省 576×1024 放行——工作流却收到 16384。
    const plan = resolveCardGeneration(
      flashvsrCard({
        "flashvsr_ksampler.width": "16384",
        "flashvsr_ksampler.height": "1024",
      }),
    );
    expect(plan.state).toBe("blocked");
    if (plan.state !== "blocked") return;
    expect(plan.media).toBe("video");
    expect(plan.reason).toContain("flashvsr_ksampler.width");
  });

  it("★ legacy 合法值 ⇒ 按旧键过闸，提交前归一成 manifest 名（旧键清零）", () => {
    const plan = resolveCardGeneration(
      flashvsrCard({
        seed: "42",
        "flashvsr_ksampler.width": "320",
        "flashvsr_ksampler.height": "512",
      }),
    );
    if (plan.state !== "ready") throw new Error(`应当 ready，实际 ${plan.state}`);
    expect(plan.body.params).toEqual({ seed: "42", width: "320", height: "512" });
  });

  it("★ canonical 与 legacy 并存 ⇒ canonical 优先，legacy 清零（不让 dict 顺序决定谁赢）", () => {
    const plan = resolveCardGeneration(
      flashvsrCard({
        width: "576",
        height: "1024",
        "flashvsr_ksampler.width": "16384",
        "flashvsr_ksampler.height": "16384",
      }),
    );
    if (plan.state !== "ready") throw new Error(`应当 ready，实际 ${plan.state}`);
    expect(plan.body.params).toEqual({ width: "576", height: "1024" });
  });

  it("其他工作流零改动：h3_t2v 带 width/height 超大值 ⇒ 照样 ready", () => {
    const plan = resolveCardGeneration(
      card({
        id: "h1",
        type: "video",
        data: {
          model_id: "h3_t2v",
          prompt: "镜头推进",
          params: { width: "16384", height: "16384" },
        },
      }),
    );
    expect(plan.state).toBe("ready");
  });
});

// ── P-319：seed／steps／cfg 的提交体（守卫）────────────────────────────────
//
// 用户口径（2026-11-05 拍板 B 案）：seed 按字符串收发（长整数不经 Number）；
// h3 默认「每轮随机」⇒ 提交体**不得**带 seed（让后端每轮只随机一次，避免两侧
// 都随机＝静默换种子）；同一 seed 两次构体必须逐键相同。
//
// 这几条当前已是绿（提交体原样透传字符串 params），保留为回归守卫——将来若在
// 提交层「补一个随机 seed」或把 seed 转成数字，这里会先红。
describe("resolveCardGeneration：seed／steps／cfg 提交体（P-319 守卫）", () => {
  it("seed 逐字透传：长整数字符串不经 Number（不丢精度）", () => {
    const plan = resolveCardGeneration(
      card({
        data: {
          model_id: "flux3_klein_t2i",
          prompt: "x",
          params: { seed: "123456789012345" },
        },
      }),
    );
    if (plan.state !== "ready") throw new Error(`应当 ready，实际 ${plan.state}`);
    expect(plan.body.params).toEqual({ seed: "123456789012345" });
    expect(typeof (plan.body.params as Record<string, unknown>).seed).toBe("string");
  });

  it("h3 默认「每轮随机」⇒ 卡上没有 seed 时体里也不得凭空补一个", () => {
    const plan = resolveCardGeneration(
      card({
        type: "video",
        data: {
          model_id: "h3_t2v",
          prompt: "x",
          params: { aspect_ratio: "16:9 (Widescreen)" },
        },
      }),
    );
    if (plan.state !== "ready") throw new Error(`应当 ready，实际 ${plan.state}`);
    const params = plan.body.params as Record<string, unknown>;
    expect(params).not.toHaveProperty("seed");
    expect(params).not.toHaveProperty("noise_seed");
  });

  it("同 seed 两次构体逐键相同（可复现）", () => {
    const node = card({
      data: { model_id: "flux3_klein_t2i", prompt: "x", params: { seed: "42" } },
    });
    const first = resolveCardGeneration(node);
    const second = resolveCardGeneration(node);
    if (first.state !== "ready" || second.state !== "ready") {
      throw new Error("两次都应当 ready");
    }
    expect(second.body.params).toEqual(first.body.params);
  });
});

// ── P-517：source 能力模型（qwen_image_edit）⇒ 原图＝本卡素材 ──────────────
//
// 用户真机手测：图片卡选「重绘（Qwen-Image-Edit-2511 本地轨）」→ 提示词 → 生成
// ⇒ ComfyUI 400（`load_source` 留默认 `example.png`）。根因是本卡素材（`data.path`）
// 没进提交体；`CARD_MODEL_REFERENCE_CAPABILITY` 里 `qwen_image_edit === "source"`
// 即「原图：本卡素材（单图）」。
describe("resolveCardGeneration：source 能力模型原图＝本卡素材（P-517）", () => {
  const SOURCE_MODEL = "qwen_image_edit";

  it("★ source 模型 ＋ 本卡 data.path ⇒ body.image_paths 就是本卡素材（单图）", () => {
    const plan = resolveCardGeneration(
      card({
        id: "card-7",
        data: {
          model_id: SOURCE_MODEL,
          prompt: "换成黄色和绿色的方块",
          path: "images/样例.jpg",
        },
      }),
    );
    if (plan.state !== "ready") throw new Error(`应当 ready，实际 ${plan.state}`);
    expect(plan.body.image_paths).toEqual(["images/样例.jpg"]);
  });

  it("★ source 模型 ＋ 本卡素材 ＋ 入边图 ⇒ 仍只取本卡素材（入边被忽略）", () => {
    const plan = resolveCardGeneration(
      card({
        id: "card-7",
        data: {
          model_id: SOURCE_MODEL,
          prompt: "换成黄色和绿色的方块",
          path: "images/样例.jpg",
        },
      }),
      { imagePaths: ["images/up.png"] },
    );
    if (plan.state !== "ready") throw new Error(`应当 ready，实际 ${plan.state}`);
    expect(plan.body.image_paths).toEqual(["images/样例.jpg"]);
  });

  it("非 source 模型 ＋ 本卡 data.path（无 references）⇒ body 不带 image_paths（既有行为不变）", () => {
    const plan = resolveCardGeneration(
      card({
        id: "card-7",
        data: { model_id: "flux3_klein_t2i", prompt: "画一只猫", path: "images/样例.jpg" },
      }),
    );
    if (plan.state !== "ready") throw new Error(`应当 ready，实际 ${plan.state}`);
    expect(plan.body).not.toHaveProperty("image_paths");
  });

  it("source 模型 ＋ 无本卡 data.path ⇒ 回退 references 的 imagePaths（防御路径）", () => {
    const plan = resolveCardGeneration(
      card({ id: "card-7", data: { model_id: SOURCE_MODEL, prompt: "换成黄色和绿色的方块" } }),
      { imagePaths: ["images/up.png"] },
    );
    if (plan.state !== "ready") throw new Error(`应当 ready，实际 ${plan.state}`);
    expect(plan.body.image_paths).toEqual(["images/up.png"]);
  });
});
