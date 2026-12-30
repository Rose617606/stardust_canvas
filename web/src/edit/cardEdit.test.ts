/** 「图片卡上的三条小件」那一格判断：这张卡 ⇒ 哪条口、发什么体 —— 单元测（2026-10-10 夜班 B2）。
 *
 * 判据与卡片共用**同一个** `resolveCardEdit`（Why 见 `cardEdit.ts`）。
 * 期望值出处：三个 hook（打包产物中按函数名可搜：去背景／擦除／
 * 超分）＋ 我方 DTO 白名单（`src/server/routers/media_edit.py` 的 `REMOVE_BACKGROUND_FIELDS`／`ERASE_FIELDS`／`ENHANCE_IMAGE_FIELDS`）。
 */

import { describe, expect, it } from "vitest";
import { buildEraseCardBody, resolveCardEdit, type CardEditNode } from "./cardEdit";
import {
  ENHANCE_IMAGE_API_PATH,
  ERASE_API_PATH,
  REMOVE_BACKGROUND_API_PATH,
} from "./mediaEditApi";

function card(overrides: Partial<CardEditNode>): CardEditNode {
  return {
    id: "img-1",
    type: "image",
    data: { name: "一张图", path: "media/商品图.png" },
    ...overrides,
  };
}

describe("resolveCardEdit：哪张卡有入口", () => {  it("产品图卡（image ＋ path）⇒ 去背景 ready，打 remove-background", () => {
    const plan = resolveCardEdit(card({}), "remove-bg");
    expect(plan.state).toBe("ready");
    if (plan.state !== "ready") return;
    expect(plan.path).toBe(REMOVE_BACKGROUND_API_PATH);
    // 体逐键（全等）：文件名照 `remove-bg-<nodeId>` 的命名约定。
    expect(plan.body).toEqual({
      image_path: "media/商品图.png",
      source_node_id: "img-1",
      filename: "remove-bg-img-1",
    });
  });

  it("超分：不再发 `tool_version`（货单 ignored；2026-11-11 参数收口）", () => {
    const plan = resolveCardEdit(card({ id: "img-9" }), "sr");
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.path).toBe(ENHANCE_IMAGE_API_PATH);
    expect(plan.body).toEqual({
      image_path: "media/商品图.png",
      source_node_id: "img-9",
      filename: "sr-img-9",
    });
  });

  it("超分目标宽高：显式值进体；缺省不带，非正整数当场拒绝", () => {
    const plan = resolveCardEdit(card({ id: "img-9" }), "sr", {
      targetWidth: 640,
      targetHeight: 480,
    });
    if (plan.state !== "ready") throw new Error("应当 ready");
    expect(plan.body).toMatchObject({ target_width: 640, target_height: 480 });

    const onlyWidth = resolveCardEdit(card({ id: "img-9" }), "sr", { targetWidth: 640 });
    if (onlyWidth.state !== "ready") throw new Error("应当 ready");
    expect(onlyWidth.body).toHaveProperty("target_width", 640);
    expect(onlyWidth.body).not.toHaveProperty("target_height");
    expect(() => resolveCardEdit(card({ id: "img-9" }), "sr", { targetWidth: 0 })).toThrow(
      "目标宽度",
    );
  });

  it("★ 擦除 ⇒ opens-mode（框选那一层落地了，2026-10-14 框选包）——不是 instant，也不再 blocked", () => {
    // ⚑ 2026-10-14 订正（纪律 #35 划掉不删）：本行原断言擦除恒 blocked（缺口＝画布上的框选）。
    // 框选层落地之后改成 `opens-mode`（真实交互型 `NODE_TOOL_INTERACTION.erase`，
    //），判词 `ERASE_NEEDS_REGION_REASON` 退役。
    expect(resolveCardEdit(card({}), "erase")).toEqual({
      state: "opens-mode",
      op: "erase",
      interaction: "opens_mode", // 逐字引述（erase: "opens_mode"）
      path: ERASE_API_PATH,
      sourcePath: "media/商品图.png",
      sourceNodeId: "img-1",
    });
  });

  it("★ 擦除那一格也要正经路径（取图走 `fileUrl(sourceImagePath)`）", () => {
    const plan = resolveCardEdit(card({ data: { path: "https://x/a.png" } }), "erase");
    expect(plan.state).toBe("blocked");
    expect(plan.state === "blocked" ? plan.reason : "").toContain("工作区");
  });

  it("没有 path 的卡（任务卡／空卡）⇒ 三条都不给入口（编辑要有图可编）", () => {
    expect(resolveCardEdit(card({ data: { model_id: "wf" } }), "remove-bg").state).toBe(
      "not-an-image-card",
    );
  });

  it("非图片卡（video／audio／file/text）⇒ 不是这张卡的入口", () => {
    expect(resolveCardEdit(card({ type: "video" }), "remove-bg").state).toBe("not-an-image-card");
    expect(resolveCardEdit(card({ type: "file" }), "sr").state).toBe("not-an-image-card");
  });

  it("path 是空串与缺失同一格（`@IsNotEmpty` 那侧也放不过空）", () => {
    expect(resolveCardEdit(card({ data: { path: "" } }), "remove-bg").state).toBe(
      "not-an-image-card",
    );
  });
});

// ══════════════════════════════════════════════════════════════════════
// 擦除接框选（2026-10-14 框选包）：判据由 blocked 改 `opens-mode`，
// 体构造那层落到本件；框选那一层在 `RegionSelectOverlay.test.tsx`。
// ══════════════════════════════════════════════════════════════════════

describe("buildEraseCardBody：单张擦除的请求体（2026-11-11 框选/档位收口）", () => {
  it("★ 只发协议必需＋提示词：无 bboxes、无 aspect_ratio；resolution 固定 2K", () => {
    expect(
      buildEraseCardBody({
        nodeId: "img-1",
        imageDataUri: "data:image/png;base64,AAAA",
        prompt: "擦掉画面左侧的行人",
      }),
    ).toEqual({
      image_data_uri: "data:image/png;base64,AAAA",
      resolution: "2K",
      prompt: "擦掉画面左侧的行人",
      source_node_id: "img-1",
      filename: "erase-img-1",
    });
  });

  it("★ 提示词前后空白 trim；空/纯空白 ⇒ 当场报错（界面也必填，两边同判）", () => {
    const body = buildEraseCardBody({
      nodeId: "img-1",
      imageDataUri: "data:image/png;base64,AAAA",
      prompt: "  擦掉行人  ",
    });
    expect(body.prompt).toBe("擦掉行人");
    expect(() =>
      buildEraseCardBody({
        nodeId: "img-1",
        imageDataUri: "data:image/png;base64,AAAA",
        prompt: "   ",
      }),
    ).toThrow(/描述/);
  });

  it("★ 防御：data URI 空 ⇒ 当场报错（DTO 那格必填非空）", () => {
    expect(() =>
      buildEraseCardBody({
        nodeId: "img-1",
        imageDataUri: "  ",
        prompt: "擦掉行人",
      }),
    ).toThrow(/data URI/);
  });
});
