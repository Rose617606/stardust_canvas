/** 文本版本常量的补充直测（主测试之外的判据格）。
 *
 * 两件：
 * 1. `shouldDisableVersionSave` 的**六格真值表**：脏值三态 × 有无版本；
 * 2. 「恢复前自动快照」标签识别串：代表性历史标签必须命中，非该形态不得误判——
 *    这两条正则要认历史数据，改词就会认不出旧快照。
 */

import { describe, expect, it } from "vitest";
import {
  isRestoreOperationNote,
  shouldDisableVersionSave,
} from "./textVersionConstants";

describe("shouldDisableVersionSave 六格真值表", () => {
  it.each([
    [undefined, true, false],
    [undefined, false, false],
    [true, true, false],
    [true, false, false],
    [false, true, true],
    [false, false, false],
  ])("dirty=%s, hasVersions=%s ⇒ %s", (dirty, hasVersions, expected) => {
    expect(
      shouldDisableVersionSave({
        dirty: dirty as boolean | undefined,
        hasVersions: hasVersions as boolean,
      }),
    ).toBe(expected);
  });
});

describe("恢复前自动快照的标签识别", () => {
  // 遗留格式兼容：保留早先落盘词形的样例（与现行词并存），证明双兼容。
  it.each([
    ["还原版本前自动保存", "早先版本中文整串"],
    ["恢复版本前自动保存", "现行中文整串"],
    ["Saved automatically before restoring a version", "旧格式英文整串"],
    ["还原「初稿」时自动保存", "早先版本中文模板（时）"],
    ["恢复「初稿」时自动保存", "现行中文模板（时）"],
    ["还原到「初稿」前自动保存", "早先版本中文模板（到…前）"],
    ["恢复到「初稿」前自动保存", "现行中文模板（到…前）"],
    ["Automatically saved before restoring to version 3", "新格式英文（before to）"],
    ["Automatically saved when restoring version 3", "新格式英文（when）"],
  ])("%s 命中（%s）", (note) => {
    expect(isRestoreOperationNote(note)).toBe(true);
  });

  it.each([
    ["手动保存", "普通备注"],
    ["", "空串"],
    ["还原版本前自动保存 ", "早先版本整串带尾随空格（整串不匹配）"],
    ["恢复版本前自动保存 ", "现行整串带尾随空格（整串不匹配）"],
    ["Automatically saved before restoring", "英文缺目标版本"],
    ["还原「初稿」前保存", "早先版本模板缺自动保存字样"],
    ["恢复「初稿」前保存", "现行模板缺自动保存字样"],
  ])("%s 不命中（%s）", (note) => {
    expect(isRestoreOperationNote(note)).toBe(false);
  });
});
