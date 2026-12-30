/** 扩图预设与比例表 —— 两张静态表 ＋ 中文名（扩图接前端）。
 *
 * ## 两张表是什么
 *
 * | 本文件 | 内容 |
 * |---|---|
 * | `OUTPAINT_PRESETS` | 六族预设 |
 * | `OUTPAINT_PRESET_ITEMS` | 族 → 比例项 |
 * | `DEFAULT_OUTPAINT_ITEM_ID` | `"general:original"` |
 * | `DEFAULT_OUTPAINT_RESOLUTION` | 分辨率那一格 |
 * | 各中文名 | 那一族的中文 i18n |
 *
 * ★ **两项形状决定**（已记录在案，别当成抄错）：
 * 1. 数值表**不存文案键**——本仓没有 i18n 运行时**也没有第二语言** ⇒ 落成**已经查好的中文**，
 * `ratioLabel` 是拉丁比例串（`1:1` / `9:16` …），`useCaseLabel`
 * 是那一格的中文（正方形／快拍／…）。
 * 2. `ratioLabel` 在 `general:original` 那一格取中文
 * （`canvas.outpaintRatio.original` = 原始比例），与同表其余中文口径一致。
 *
 * ★ **比例值保持字面写法**：`1.91` 就是 `1.91`（不重算成 `191/100`）、`3/4` 就是除法
 * 表达式（`3 / 4`）。数值等价即可，**别去"规整"它**。
 */

import { type ImageEditResolution } from "./mediaEditApi";

/** 六族——顺序固定。 */
export const OUTPAINT_PRESETS = [
  "general",
  "instagram",
  "facebook",
  "tiktok",
  "linkedin",
  "twitter",
] as const;
export type OutpaintPreset = (typeof OUTPAINT_PRESETS)[number];

/** 六族的中文名（`canvas.outpaintStylePreset.*`）——整句逐项对应。 */
export const OUTPAINT_PRESET_LABELS: Record<OutpaintPreset, string> = {
  general: "常规",
  instagram: "Instagram",
  facebook: "Facebook",
  tiktok: "TikTok",
  linkedin: "LinkedIn",
  twitter: "Twitter",
};

/** 比例表里的一项。`ratio === null` ＝「原始比例」（＝缺省框）。 */
export interface OutpaintRatioItem {
  /** 项 id（`general:1:1` 这一族）。 */
  readonly id: string;
  readonly ratio: number | null;
  /** 拉丁比例串（`1:1` / `9:16` / `1.91:1` …），按字面量写。 */
  readonly ratioLabel: string;
  /** 用途中文（正方形／快拍／竖版／…）；`general` 族没有这一格。 */
  readonly useCaseLabel: string | null;
}

/** 族 → 比例项（`OUTPAINT_PRESET_ITEMS`）。 */
export const OUTPAINT_PRESET_ITEMS: Record<OutpaintPreset, readonly OutpaintRatioItem[]> = {
  general: [
    { id: "general:original", ratio: null, ratioLabel: "保持原比例", useCaseLabel: null },
    { id: "general:1:1", ratio: 1, ratioLabel: "1:1", useCaseLabel: null },
    { id: "general:3:4", ratio: 3 / 4, ratioLabel: "3:4", useCaseLabel: null },
    { id: "general:2:3", ratio: 2 / 3, ratioLabel: "2:3", useCaseLabel: null },
    { id: "general:9:16", ratio: 9 / 16, ratioLabel: "9:16", useCaseLabel: null },
    { id: "general:4:3", ratio: 4 / 3, ratioLabel: "4:3", useCaseLabel: null },
    { id: "general:3:2", ratio: 3 / 2, ratioLabel: "3:2", useCaseLabel: null },
    { id: "general:16:9", ratio: 16 / 9, ratioLabel: "16:9", useCaseLabel: null },
    { id: "general:4:5", ratio: 4 / 5, ratioLabel: "4:5", useCaseLabel: null },
    { id: "general:5:4", ratio: 5 / 4, ratioLabel: "5:4", useCaseLabel: null },
  ],
  instagram: [
    { id: "instagram:square", ratio: 1, ratioLabel: "1:1", useCaseLabel: "方形" },
    { id: "instagram:reel", ratio: 9 / 16, ratioLabel: "9:16", useCaseLabel: "限时动态" },
    { id: "instagram:portrait", ratio: 4 / 5, ratioLabel: "4:5", useCaseLabel: "纵向" },
    { id: "instagram:landscape", ratio: 1.91, ratioLabel: "1.91:1", useCaseLabel: "横向" },
    { id: "instagram:profile", ratio: 1, ratioLabel: "1:1", useCaseLabel: "头像" },
  ],
  facebook: [
    { id: "facebook:story", ratio: 9 / 16, ratioLabel: "9:16", useCaseLabel: "限时动态" },
    { id: "facebook:post", ratio: 1.91, ratioLabel: "1.91:1", useCaseLabel: "动态" },
    { id: "facebook:profile", ratio: 1, ratioLabel: "1:1", useCaseLabel: "头像" },
  ],
  tiktok: [{ id: "tiktok:video", ratio: 9 / 16, ratioLabel: "9:16", useCaseLabel: "视频" }],
  linkedin: [
    { id: "linkedin:post", ratio: 1.91, ratioLabel: "1.91:1", useCaseLabel: "动态" },
    { id: "linkedin:profile", ratio: 1, ratioLabel: "1:1", useCaseLabel: "头像" },
  ],
  twitter: [
    { id: "twitter:cover", ratio: 3, ratioLabel: "3:1", useCaseLabel: "封面图" },
    { id: "twitter:landscape", ratio: 2, ratioLabel: "2:1", useCaseLabel: "横向" },
    { id: "twitter:profile", ratio: 1, ratioLabel: "1:1", useCaseLabel: "头像" },
  ],
};

/** 缺省选中的那一项（`DEFAULT_OUTPAINT_ITEM_ID`）。 */
export const DEFAULT_OUTPAINT_ITEM_ID = "general:original";

/** 分辨率缺省＝`2K`（模式层里 `useState("2K")`）。
 * ★ 分辨率控件已收口，这个值是**构建层补 DTO 必填键的唯一来源**
 *（`mediaEditOps.ts` 从这里 import；不再另定义一份）。 */
export const DEFAULT_OUTPAINT_RESOLUTION: ImageEditResolution = "2K";

// ── 面板文案（zh i18n 原值，坐标见每行）────────────────────────────────

export const OUTPAINT_PANEL_TITLE = "扩图"; // `canvas.outpaint`
export const OUTPAINT_SCALE_LABEL = "缩放比例"; // `canvas.outpaintScale`
// ★ P-318：提示词那一格。本仓补这一格：`sdxl_inpaint_outpaint` 货单声明了 `prompt`
// （→ `pos.text`）⇒ 补一格用户指令；留空＝模板默认扩图提示词（不发键）。
// 文案自定面，不冒充语言包。
export const OUTPAINT_PROMPT_LABEL = "提示词";
export const OUTPAINT_PROMPT_PLACEHOLDER = "描述希望扩出的内容，留空用默认扩图提示";
export const OUTPAINT_PRESET_LABEL_TEXT = "预设"; // `canvas.outpaintPreset`
export const OUTPAINT_CONFIRM_LABEL = "生成"; // `canvas.outpaintGenerate`
export const OUTPAINT_CONFIRMING_LABEL = "生成中"; // `canvas.outpainting`
export const OUTPAINT_FAILED_MESSAGE = "扩图未成功，请重试"; // `canvas.outpaint.error`
export const OUTPAINT_CANCEL_LABEL = "取消"; // `common.cancel`（zh 那一格在；扩图面板自己那两处消费）
