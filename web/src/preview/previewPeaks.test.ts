/** 波形载荷的判据与整形 —— 期望值来自**后端实读 ＋ 实跑 8102**。
 *
 * 实跑那一枪（2026-10-11，8102 工作区 `e2e-ws-1009`）：
 * `GET /api/asset/peaks?path=a8-probe.wav&buckets=200` →
 * `{"peaks":[[-0.12472…,…]],"duration":1}` —— **外层数组是既定形状**
 * （的 `peaks: [ peaks ]`），内层是桶值。
 */

import { describe, expect, it } from "vitest";
import { isAudioPeaksPayload, peaksDurationSeconds, readPeaksChannel } from "./previewPeaks";

describe("波形载荷判据（三段逐条）", () => {
  it("真形状（单声道归一跑出来的）过", () => {
    expect(isAudioPeaksPayload({ peaks: [[0.5, -0.25]], duration: 1 })).toBe(true);
  });

  it("`peaks` 不是数组 → 不过（`Array.isArray(data.peaks)`）", () => {
    expect(isAudioPeaksPayload({ peaks: 0.5, duration: 1 })).toBe(false);
    expect(isAudioPeaksPayload({ duration: 1 })).toBe(false);
  });

  it("`duration` 不是数字 → 不过；布尔**不算数字**（JS 的 `typeof true` 是 boolean）", () => {
    expect(isAudioPeaksPayload({ peaks: [[0]], duration: "1" })).toBe(false);
    expect(isAudioPeaksPayload({ peaks: [[0]], duration: true })).toBe(false);
  });

  it("`duration` 非有限（NaN / Infinity）→ 不过", () => {
    expect(isAudioPeaksPayload({ peaks: [[0]], duration: Number.NaN })).toBe(false);
    expect(isAudioPeaksPayload({ peaks: [[0]], duration: Number.POSITIVE_INFINITY })).toBe(false);
  });

  it("null / 非对象 → 不过（`!data2` 那一半）", () => {
    expect(isAudioPeaksPayload(null)).toBe(false);
    expect(isAudioPeaksPayload("peaks")).toBe(false);
  });
});

describe("取声道与夹取", () => {
  it("取**第一条**声道（后端恒发一条：`peaks: [peaks]`）", () => {
    expect(readPeaksChannel({ peaks: [[0.1, 0.2], [0.9]], duration: 1 })).toEqual([0.1, 0.2]);
  });

  it("取幅度（负值翻正）、越界夹到 1", () => {
    expect(readPeaksChannel({ peaks: [[-0.5, 2, -3]], duration: 1 })).toEqual([0.5, 1, 1]);
  });

  it("桶里的脏值（字符串/null）当 0——一份手改过的缓存文件不该把柱子画到框外", () => {
    expect(
      readPeaksChannel({ peaks: [[0.4, "x", null, Number.NaN] as unknown as number[]], duration: 1 }),
    ).toEqual([0.4, 0, 0, 0]);
  });

  it("空声道 → 空数组（调用方据此不画）", () => {
    expect(readPeaksChannel({ peaks: [[]], duration: 1 })).toEqual([]);
    expect(readPeaksChannel({ peaks: [], duration: 1 })).toEqual([]);
  });

  it("时长：正数原样、0 或负 → 0（不画负宽度）", () => {
    expect(peaksDurationSeconds({ peaks: [[0]], duration: 1.5 })).toBe(1.5);
    expect(peaksDurationSeconds({ peaks: [[0]], duration: 0 })).toBe(0);
    expect(peaksDurationSeconds({ peaks: [[0]], duration: -1 })).toBe(0);
  });
});
