/** UX-13 颜色角色契约（2026-11-02）。
 *
 * 依据＝《整体 UI 与交互优化审计》（2026-10-30） §4.3＋§6.1：
 * - **品牌橙 `#FF8A00`**：Logo／品牌图形／完成时刻小面积星光；**不用于亮底小字**。
 * - **信号橙 `#F26A2E` 族**（既有 `--accent`，含 `--accent-ink` / `--ring`）：选中、焦点、
 *   当前连线、进行中的小面积状态。
 * - 每视图最多一个「橙色主角」；黑灰负责结构；成功/警告/失败仍走语义色。
 *
 * ## 为什么能读真 CSS 值
 * `theme.css?raw` 在 vitest 管线里被置空（实测 LEN 0，UX-02 的旧注成立）；本测试改走
 * `process.getBuiltinModule("fs")` 直读源文件——与 `canvas/cardParams.test.ts` /
 * `comfyui/workflowProfile.test.ts` 同一手（`@types/node` 不在 tsconfig types 白名单，
 * 直 import `node:fs` 会 TS2307，故用本地最小类型兜住，不改 tsconfig、不引依赖）。
 */

import { describe, expect, it } from "vitest";

interface NodeFileSystemLike {
  readFileSync(target: string, encoding: "utf8"): string;
  readdirSync(target: string): string[];
  statSync(target: string): { isDirectory(): boolean };
}

interface NodeProcessLike {
  getBuiltinModule?(name: string): unknown;
  cwd?(): string;
}

function nodeProcessLike(): NodeProcessLike {
  const nodeProcess = (globalThis as { process?: NodeProcessLike }).process;
  if (nodeProcess === undefined) {
    throw new Error("process 不可用——本测试需要 Node 运行时的 Vitest");
  }
  return nodeProcess;
}

function nodeFileSystem(): NodeFileSystemLike {
  const fileSystem = nodeProcessLike().getBuiltinModule?.("fs");
  if (fileSystem === undefined || fileSystem === null) {
    throw new Error("node:fs 不可用——本测试需要 Node 运行时的 Vitest");
  }
  return fileSystem as NodeFileSystemLike;
}

/** URL → 本地路径。三种形态都要落得回：
 *  - `file:`：Node 直跑；
 *  - `http://…/@fs/<盘符>/…`：Vite 的 fs URL；
 *  - `http://localhost:3000/src/…`：Vitest 改写后的项目相对形态（以 cwd 拼回）。
 * 不处理会让 Windows 上 readFileSync 收到 `/D:/…` 或 http URL。 */
function localPathFromModuleUrl(moduleUrl: URL): string {
  const nodeProcess = nodeProcessLike();
  if (moduleUrl.protocol === "file:") {
    return decodeURIComponent(moduleUrl.pathname).replace(/^\/([A-Za-z]:)/, "$1");
  }
  const pathname = moduleUrl.pathname;
  if (pathname.startsWith("/@fs/")) {
    return decodeURIComponent(pathname.slice("/@fs/".length)).replace(/^\/([A-Za-z]:)/, "$1");
  }
  if (pathname.startsWith("/src/") || pathname === "/src") {
    const cwd = nodeProcess.cwd?.();
    if (cwd === undefined) {
      throw new Error("process.cwd 不可用，无法把 Vitest 项目相对 URL 落回本地路径");
    }
    return `${cwd.replace(/\\/g, "/")}${decodeURIComponent(pathname)}`;
  }
  throw new Error(`无法从 URL 取本地路径：${moduleUrl.href}`);
}

const FS = nodeFileSystem();
/** `src/` 根（本文件在 `src/shell/pages/`）。 */
const SRC_ROOT = localPathFromModuleUrl(new URL("../../", import.meta.url)).replace(/\/+$/, "");
const THEME_CSS = FS.readFileSync(`${SRC_ROOT}/theme.css`, "utf8");

/** 取 `:root` 里某变量的声明值（首个匹配）。 */
function tokenValue(css: string, name: string): string | null {
  const match = css.match(new RegExp(`${name}\\s*:\\s*([^;]+);`));
  return match === null ? null : match[1].trim();
}

/** 递归收集 src 下的 .ts/.tsx 源文件（跳过测试文件）。 */
function collectSources(dir: string, acc: string[] = []): string[] {
  for (const entry of FS.readdirSync(dir)) {
    const full = `${dir}/${entry}`;
    if (FS.statSync(full).isDirectory()) {
      collectSources(full, acc);
    } else if (/\.(ts|tsx)$/.test(entry) && !/\.test\.(ts|tsx)$/.test(entry)) {
      acc.push(full);
    }
  }
  return acc;
}

describe("品牌橙 / 信号橙角色分离（token 契约）", () => {
  it("品牌橙 = #ff8a00（品牌源图主橙）", () => {
    expect(tokenValue(THEME_CSS, "--brand-orange")?.toLowerCase()).toBe("#ff8a00");
  });

  it("信号橙 = var(--accent)，值仍是既有 #f26a2e 族（不换色）", () => {
    expect(tokenValue(THEME_CSS, "--signal-orange")).toBe("var(--accent)");
    expect(tokenValue(THEME_CSS, "--accent")?.toLowerCase()).toBe("#f26a2e");
  });

  it("两色必须不同值：品牌橙 ≠ 信号橙", () => {
    expect(tokenValue(THEME_CSS, "--brand-orange")?.toLowerCase()).not.toBe(
      tokenValue(THEME_CSS, "--accent")?.toLowerCase(),
    );
  });

  it("Tailwind 命名空间已接：--color-brand-orange / --color-signal-orange", () => {
    expect(THEME_CSS).toContain("--color-brand-orange: var(--brand-orange)");
    expect(THEME_CSS).toContain("--color-signal-orange: var(--signal-orange)");
  });

  it("契约注释写明角色与禁则（品牌橙不用于亮底小字）", () => {
    expect(THEME_CSS).toContain("品牌橙");
    expect(THEME_CSS).toContain("信号橙");
    expect(THEME_CSS).toMatch(/品牌橙[\s\S]{0,400}?亮底小字/);
  });
});

describe("用法层：品牌橙不承担亮底文字色", () => {
  it("src 全量无品牌橙亮底文字类（含 token 绕过写法）", () => {
    // 只查 `text-brand-orange` 会漏掉 `text-[var(--brand-orange)]`——两者都是
    // 「把品牌橙当亮底文字色」，一起禁。
    const forbidden = ["text-brand-orange", "text-[var(--brand-orange)]"];
    const offenders = collectSources(SRC_ROOT).flatMap((file) => {
      const text = FS.readFileSync(file, "utf8");
      return forbidden
        .filter((token) => text.includes(token))
        .map((token) => `${file}: ${token}`);
    });
    expect(offenders).toEqual([]);
  });

  it("信号橙仍承担焦点：--ring 属信号族加深档", () => {
    expect(tokenValue(THEME_CSS, "--ring")?.toLowerCase()).toBe("#d9551a");
  });
});
