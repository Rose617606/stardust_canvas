/** 显存提示（P-267）—— 单一判据来源在**后端**。
 *
 * 三把尺子：
 * 1. 纯函数：`vram.ok === true` ⇒ 不提示；`false` ⇒ 后端 `hint` **逐字**；
 * 2. 组件：页面文本必须**逐字等于**后端 hint（行为级跟随——把 `required_gb` 改成 99
 *    / 换一条自定义 hint，页面跟着变；这比"源码里没有 24"更能挡住间接常量/比较符花样）；
 * 3. 结构：本模块源码里**不得出现**阈值重算（`required_gb` 参与比较、`>= 24` 一类）。
 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import { VramHint } from "./VramHint";
import { VRAM_WARNING_TESTID, vramWarningText } from "./vramWarning";
import type { EnvironmentCheck, EnvironmentReport } from "./environmentConstants";
// 源码断言用 Vite 的 `?raw`（避免依赖 Node 类型；tsconfig 的 `types` 不含 node）。
import vramWarningSource from "./vramWarning.ts?raw";
import vramHintSource from "./VramHint.tsx?raw";

afterEach(cleanup);

function check(overrides: Partial<EnvironmentCheck> = {}): EnvironmentCheck {
  return { ok: true, detail: "就绪", hint: null, ...overrides };
}

function makeReport(overrides: Partial<EnvironmentReport> = {}): EnvironmentReport {
  return {
    ok: true,
    comfyui: { ...check(), base_url: "http://127.0.0.1:6006" },
    gpu: check({ detail: "NVIDIA RTX 4090" }),
    vram: { ...check({ detail: "显存 24 GB" }), total_gb: 24, required_gb: 24 },
    ffmpeg: { ...check(), path: "C:/apps/ffmpeg.exe" },
    ...overrides,
  };
}

describe("vramWarningText：只读后端的 ok/hint", () => {
  it("vram.ok=true ⇒ 不提示", () => {
    expect(vramWarningText(makeReport())).toBeNull();
  });

  it("vram.ok=false ⇒ 逐字返回后端 hint（不拼接、不重算阈值）", () => {
    const hint =
      "显存 16 GB，低于本地轨要求 24 GB：① 换显存 ≥24 GB 的 NVIDIA 卡；② 或用云卡跑 ComfyUI。";
    const report = makeReport({
      ok: false,
      vram: { ...check({ ok: false, detail: "16 GB", hint }), total_gb: 16, required_gb: 24 },
    });
    expect(vramWarningText(report)).toBe(hint);
  });

  it("vram.ok=false 但 hint 为空 ⇒ 退回同一格的 detail（不静默丢警告）", () => {
    const report = makeReport({
      ok: false,
      vram: {
        ...check({ ok: false, detail: "拿不到显存总量", hint: null }),
        total_gb: null,
        required_gb: 24,
      },
    });
    expect(vramWarningText(report)).toBe("拿不到显存总量");
  });

  it("没有报告 ⇒ 不提示", () => {
    expect(vramWarningText(null)).toBeNull();
  });
});

describe("VramWarning：页面跟着后端值走", () => {
  it("★ 行为级跟随：required_gb=99 ＋ 自定义 hint ⇒ 页面逐字显示该 hint", () => {
    const backendHint = "显存 12 GB，低于支持配置 99 GB：请换卡或用云卡（COMFYUI_BASE_URL）。";
    const report = makeReport({
      ok: false,
      vram: {
        ...check({ ok: false, detail: "12 GB", hint: backendHint }),
        total_gb: 12,
        required_gb: 99,
      },
    });
    render(<VramHint report={report} />);
    expect(screen.getByTestId(VRAM_WARNING_TESTID).textContent).toBe(backendHint);
  });

  it("vram.ok=true ⇒ 不渲染提示行", () => {
    render(<VramHint report={makeReport()} />);
    expect(screen.queryByTestId(VRAM_WARNING_TESTID)).toBeNull();
  });
});

describe("源码结构：前端不重算阈值（单一判据来源）", () => {
  it("提示模块不出现 required_gb／`>= 24` 这类阈值比较", () => {
    for (const text of [vramWarningSource, vramHintSource]) {
      expect(text).not.toContain("required_gb");
      // 两类常见绕法一起挡：直接字面量、反向比较/夹取常量。
      expect(text).not.toMatch(/>=\s*24|>\s*23|<\s*25|<=\s*24/);
    }
  });
});
