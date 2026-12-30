/** 扩图预设与比例表 —— 单元测（2026-10-14 扩图接前端）。
 *
 * 钉的是**两张静态表**（`OUTPAINT_STYLE_PRESETS`、
 * `OUTPAINT_PRESET_ITEMS`）与它们的中文名（打包产物中按语言包键可搜）。
 * 期望值逐条来自实读，**不来自我们的实现反推**。
 */

import { describe, expect, it } from "vitest";
import {
  DEFAULT_OUTPAINT_ITEM_ID,
  DEFAULT_OUTPAINT_RESOLUTION,
  OUTPAINT_CONFIRMING_LABEL,
  OUTPAINT_CONFIRM_LABEL,
  OUTPAINT_FAILED_MESSAGE,
  OUTPAINT_PANEL_TITLE,
  OUTPAINT_PRESET_ITEMS,
  OUTPAINT_PRESET_LABELS,
  OUTPAINT_PRESET_LABEL_TEXT,
  OUTPAINT_PRESETS,
  OUTPAINT_SCALE_LABEL,
} from "./outpaintPresets";
import { IMAGE_EDIT_RESOLUTIONS } from "./mediaEditApi";

describe("扩图预设：六族与中文名（语言包键可搜）", () => {
  it("六族，顺序固定", () => {
    expect([...OUTPAINT_PRESETS]).toEqual([
      "general",
      "instagram",
      "facebook",
      "tiktok",
      "linkedin",
      "twitter",
    ]);
  });

  it("中文名逐字：通用／Instagram／Facebook／TikTok／LinkedIn／Twitter", () => {
    expect(OUTPAINT_PRESET_LABELS).toEqual({
      general: "常规",
      instagram: "Instagram",
      facebook: "Facebook",
      tiktok: "TikTok",
      linkedin: "LinkedIn",
      twitter: "Twitter",
    });
  });

  it("★ 每一族都有一张非空比例表（六族一个都不许空着）", () => {
    for (const preset of OUTPAINT_PRESETS) {
      expect(OUTPAINT_PRESET_ITEMS[preset].length, `${preset} 空表`).toBeGreaterThan(0);
    }
  });

  it("缺省项＝general:original（`DEFAULT_OUTPAINT_ITEM_ID`）", () => {
    expect(DEFAULT_OUTPAINT_ITEM_ID).toBe("general:original");
    const fallback = OUTPAINT_PRESET_ITEMS.general.find((item) => item.id === DEFAULT_OUTPAINT_ITEM_ID);
    expect(fallback).toBeDefined();
    // 原始比例那一项**没有比例值**（`ratio: null`）——它就是缺省框。
    expect(fallback?.ratio).toBeNull();
    expect(fallback?.ratioLabel).toBe("保持原比例"); // `canvas.outpaintRatio.original`
  });
});

describe("扩图预设：general 族十项", () => {
  it("id 与比例值逐条（含 3:4 / 2:3 / 9:16 / 4:5 这些＜1 的）", () => {
    expect(
      OUTPAINT_PRESET_ITEMS.general.map((item) => [item.id, item.ratio]),
    ).toEqual([
      ["general:original", null],
      ["general:1:1", 1],
      ["general:3:4", 3 / 4],
      ["general:2:3", 2 / 3],
      ["general:9:16", 9 / 16],
      ["general:4:3", 4 / 3],
      ["general:3:2", 3 / 2],
      ["general:16:9", 16 / 9],
      ["general:4:5", 4 / 5],
      ["general:5:4", 5 / 4],
    ]);
  });
});

describe("扩图预设：平台五族的「用途」中文名（语言包键可搜）", () => {
  it("instagram：正方形／快拍／竖版／横版／头像", () => {
    expect(OUTPAINT_PRESET_ITEMS.instagram.map((item) => [item.ratioLabel, item.useCaseLabel])).toEqual([
      ["1:1", "方形"],
      ["9:16", "限时动态"],
      ["4:5", "纵向"],
      ["1.91:1", "横向"],
      ["1:1", "头像"],
    ]);
  });

  it("facebook 三条、tiktok 一条、linkedin 两条、twitter 三条（比例逐条）", () => {
    expect(OUTPAINT_PRESET_ITEMS.facebook.map((item) => item.ratio)).toEqual([9 / 16, 1.91, 1]);
    expect(OUTPAINT_PRESET_ITEMS.tiktok.map((item) => item.ratio)).toEqual([9 / 16]);
    expect(OUTPAINT_PRESET_ITEMS.linkedin.map((item) => item.ratio)).toEqual([1.91, 1]);
    expect(OUTPAINT_PRESET_ITEMS.twitter.map((item) => item.ratio)).toEqual([3, 2, 1]);
    // 封面照片那一格（`canvas.outpaintRatio.cover`）。
    expect(OUTPAINT_PRESET_ITEMS.twitter[0].useCaseLabel).toBe("封面图");
  });

  it("★ 1.91:1 这类**非整数比例**逐字（1.91，不是 191/100 重算）", () => {
    const landscape = OUTPAINT_PRESET_ITEMS.instagram.find((item) => item.id === "instagram:landscape");
    expect(landscape?.ratio).toBe(1.91);
    expect(landscape?.ratioLabel).toBe("1.91:1");
  });
});

describe("扩图面板文案与缺省（语言包键可搜）", () => {
  it("标题／四项标签／两颗钮的中文逐字（取自语言包）", () => {
    expect(OUTPAINT_PANEL_TITLE).toBe("扩图"); // `canvas.outpaint`
    expect(OUTPAINT_SCALE_LABEL).toBe("缩放比例"); // `canvas.outpaintScale`
    expect(OUTPAINT_PRESET_LABEL_TEXT).toBe("预设"); // `canvas.outpaintPreset`
    expect(OUTPAINT_CONFIRM_LABEL).toBe("生成"); // `canvas.outpaintGenerate`
    expect(OUTPAINT_CONFIRMING_LABEL).toBe("生成中"); // `canvas.outpainting`
    expect(OUTPAINT_FAILED_MESSAGE).toBe("扩图未成功，请重试"); // `canvas.outpaint.error`
  });

  it("分辨率缺省＝2K（`useState(\"2K\")`；DTO 三档仍由后端校验）", () => {
    expect(DEFAULT_OUTPAINT_RESOLUTION).toBe("2K");
    expect([...IMAGE_EDIT_RESOLUTIONS]).toEqual(["1K", "2K", "4K"]);
  });
});
