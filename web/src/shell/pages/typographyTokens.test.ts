/** H5：UX-02 六级排版 token 的**具体值**。
 *
 * `theme.css?raw` 在 vitest 里是空串（现有 `typographyHierarchy.test.tsx` 头注已登记），
 * 这里按本仓既有先例用 `process.getBuiltinModule("fs")` 直读源文件；断的是设计表
 * 落下来的值，不是 class 名。另钉一条：全局 `-0.011em` 字距已按审计摘除，不许回来。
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

function readThemeCss(): string {
  const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
  const fileSystem = nodeProcess?.getBuiltinModule?.("fs") as NodeFileSystem | undefined;
  if (fileSystem === undefined) throw new Error("process.getBuiltinModule('fs') 不可用");
  const resolved = localPathFromModuleUrl(new URL("../../theme.css", import.meta.url));
  // Vitest 的 import.meta.url 也可能是普通 http URL（无 @fs 前缀）；此时退回 cwd，
  // 测试入口固定在 web/，相对 src/theme.css。
  const cwd = nodeProcess?.cwd?.();
  const path = resolved ?? (cwd === undefined ? null : `${cwd}/src/theme.css`);
  if (path === null) throw new Error("theme.css 路径解析失败");
  return fileSystem.readFileSync(path, "utf8");
}

function tokenValue(css: string, name: string): string | undefined {
  const match = new RegExp(`--${name}:\\s*([^;]+);`).exec(css);
  return match?.[1]?.trim();
}

describe("主题排版 token 值（UX-02）", () => {
  const css = readThemeCss();

  it.each([
    ["text-page-title", "1rem"],
    ["text-section-title", "0.875rem"],
    ["text-card-title", "0.8125rem"],
    ["text-body", "0.8125rem"],
    ["text-caption", "0.75rem"],
    ["text-meta", "0.6875rem"],
  ])("--%s = %s", (name, expected) => {
    expect(tokenValue(css, name)).toBe(expected);
  });

  it("全局 -0.011em 负字距已摘除，不许回来", () => {
    expect(css).not.toMatch(/letter-spacing\s*:\s*-0\.011em/);
  });
});
