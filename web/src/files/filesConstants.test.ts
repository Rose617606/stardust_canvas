/** 文件面删除确认三句的**逐字锁** —— 防止口径回退（e1 复核：此前无任何测试钉住）。
 *
 * 期望值出处：`filesConstants.ts` 的 `filePanelDeleteFileConfirm` /
 * `filePanelDeleteFolderConfirm` / `filePanelDeleteMultipleConfirm`（提交 `5cc4c778`）。
 *
 * Why 整句 `toBe` 而不是 `toContain("10 秒")`：旧句「删除后不可恢复。」也含「不可恢复」，
 * 任何宽断言都会让「10 秒内可撤销；之后不可恢复」被悄悄改回旧句时保持全绿。
 * 只有整句相等才能同时钉住措辞、标点与 `{name}`/`${count}` 的插值位置。
 */

import { describe, expect, it } from "vitest";
import {
  filePanelDeleteFileConfirm,
  filePanelDeleteFolderConfirm,
  filePanelDeleteMultipleConfirm,
} from "./filesConstants";

describe("文件面删除确认（逐字）", () => {
  it("删除文件：整句逐字（name 插值）", () => {
    expect(filePanelDeleteFileConfirm("a.txt")).toBe(
      '确定删除文件 "a.txt" 吗？删除后 10 秒内可撤销；之后不可恢复。',
    );
  });

  it("删除文件夹：整句逐字（name 插值）", () => {
    expect(filePanelDeleteFolderConfirm("a.txt")).toBe(
      '确定删除文件夹 "a.txt" 及其所有内容吗？删除后 10 秒内可撤销；之后不可恢复。',
    );
  });

  it("删除多选：整句逐字（count 插值）", () => {
    expect(filePanelDeleteMultipleConfirm(3)).toBe(
      "确定删除选中的 3 项吗？删除后 10 秒内可撤销；之后不可恢复。",
    );
  });
});

describe("负判据：不许承诺回收站", () => {
  it("三句都不出现「回收站」（曾有承诺；本部署无回收站可找回）", () => {
    const sentences = [
      filePanelDeleteFileConfirm("a.txt"),
      filePanelDeleteFolderConfirm("a.txt"),
      filePanelDeleteMultipleConfirm(3),
    ];
    for (const sentence of sentences) {
      expect(sentence).not.toContain("回收站");
    }
  });
});
