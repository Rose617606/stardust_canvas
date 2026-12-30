/** 模型包文件名可读名（SDXL 四分件专名）。
 *
 * 契约真源：`packaging/model-packs/starter.json` 的 `sdxl-inpaint` 包四件。
 * 名字错一个字面板就显示原始文件名（不崩，但用户读不懂），所以逐条钉住。
 */

import { describe, expect, it } from "vitest";

import {
  MODEL_PACK_FILE_DISPLAY_NAMES,
  modelFileDisplayName,
} from "./modelPackConstants";

const SDXL_FILE_DISPLAY_NAMES: ReadonlyArray<readonly [string, string]> = [
  ["sd_xl_inpaint_unet_fp16.safetensors", "SDXL 扩图 · UNET"],
  ["sd_xl_inpaint_vae_fp16.safetensors", "SDXL 扩图 · VAE"],
  ["sd_xl_clip_l_fp16.safetensors", "SDXL · CLIP-L"],
  ["sd_xl_clip_g_fp16.safetensors", "SDXL · CLIP-G"],
];

describe("MODEL_PACK_FILE_DISPLAY_NAMES · SDXL 四分件", () => {
  it.each(SDXL_FILE_DISPLAY_NAMES)("%s → %s", (fileName, displayName) => {
    expect(MODEL_PACK_FILE_DISPLAY_NAMES[fileName]).toBe(displayName);
    expect(modelFileDisplayName(fileName)).toBe(displayName);
  });
});
