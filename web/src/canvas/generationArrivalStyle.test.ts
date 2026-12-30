/** H28：UX-14 生成完成反馈的**真值**（`generationArrival.css`）。
 *
 * 现有 `generationArrival.test.ts` 只钉类名/检测判据；CSS 源文件里的时长、颜色、
 * reduced-motion 直达终态一格没守。这里按 H5 同法用 `process.getBuiltinModule("fs")`
 * 直读源文件，逐值精确断言——不去 e2e 读 `getComputedStyle`（真机读数是手工证据，
 * 不是可复跑护栏）。
 */

import { describe, expect, it } from "vitest";

interface NodeFileSystem {
  readFileSync(path: string, encoding: "utf8"): string;
}

interface NodeProcessLike {
  getBuiltinModule?: (name: string) => unknown;
  cwd?: () => string;
}

function localPathFromModuleUrl(url: URL): string | null {
  const rawPath =
    url.protocol === "file:"
      ? url.pathname
      : url.pathname.startsWith("/@fs/")
        ? url.pathname.slice("/@fs/".length)
        : null;
  if (rawPath === null) return null;
  return decodeURIComponent(rawPath).replace(/^\/([A-Za-z]:)/, "$1");
}

function readArrivalCss(): string {
  const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
  const fileSystem = nodeProcess?.getBuiltinModule?.("fs") as NodeFileSystem | undefined;
  if (fileSystem === undefined) throw new Error("process.getBuiltinModule('fs') 不可用");
  const resolved = localPathFromModuleUrl(new URL("./generationArrival.css", import.meta.url));
  const cwd = nodeProcess?.cwd?.();
  const path = resolved ?? (cwd === undefined ? null : `${cwd}/src/canvas/generationArrival.css`);
  if (path === null) throw new Error("generationArrival.css 路径解析失败");
  return fileSystem.readFileSync(path, "utf8");
}

const CSS = readArrivalCss();

describe("UX-14 生成完成反馈 CSS 真值", () => {
  it("边亮起＝信号橙（不是品牌橙）", () => {
    expect(CSS).toMatch(/stroke:\s*var\(--signal-orange\);/);
    expect(CSS).not.toMatch(/stroke:\s*var\(--brand-orange\);/);
  });

  it("边亮 480ms、落卡 280ms（ease-out 一次 both）", () => {
    expect(CSS).toMatch(
      /animation:\s*generation-arrival-edge-glow\s+480ms\s+ease-out\s+1\s+both;/,
    );
    expect(CSS).toMatch(
      /animation:\s*generation-arrival-node-land\s+280ms\s+ease-out\s+1\s+both;/,
    );
  });

  it("prefers-reduced-motion 块存在且 animation:none（直达终态）", () => {
    expect(CSS).toMatch(
      /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*?animation:\s*none\s*;/,
    );
  });
});
