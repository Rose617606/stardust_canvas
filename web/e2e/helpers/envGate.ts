/**
 * 顶层 env 闸（P-426）：缺环境时**整文件跳过**，不再让模块顶层 `throw` 拖垮
 * `playwright test --list` 与整轮收集。
 *
 * 用法（只在模块顶层调用一次，每个 env 一次）：
 *
 * ```ts
 * import { requireEnvOrSkip } from "../helpers/envGate";
 * const BASE_URL = requireEnvOrSkip("E2E_BASE_URL", "本件需要隔离栈");
 * ```
 *
 * `test.skip(true, reason)` 在文件顶层调用 ⇒ Playwright 把**整文件**标成 skipped，
 * 任何 test/beforeAll 都不执行；文件其余顶层代码照常跑完以完成收集。
 * 缺 env 时返回**安全占位**：后续 `new URL`/`Number`/`path.resolve` 等顶层计算不会
 * 再炸（端口给 9、URL 给 127.0.0.1:9、路径给 `<missing>/`……）。
 *
 * 为什么必须做：Playwright 收集阶段只要有一个 spec 文件顶层抛错，整轮就报
 * `Total: 0 tests in 0 files`——**一个文件的缺 env 拖垮全部 90 个文件**。
 */
import { test } from "@playwright/test";

/** 缺 env ⇒ 整文件跳过并给出人话原因；返回值是安全占位。 */
export function requireEnvOrSkip(name: string, why: string): string {
  const raw = process.env[name];
  if (raw !== undefined && raw.trim() !== "") return raw;
  test.skip(true, `缺 ${name}：${why}（起栈与 env 清单见 web/e2e/README.md）`);
  return placeholderFor(name);
}

/** 只跳过、不取值：用于「多枚 env 缺一即停」的复合闸。
 *  全部在位时返回 `null`；否则标整文件跳过并返回原因（调用方可继续算占位常量）。 */
export function skipIfAnyEnvMissing(names: readonly string[], why: string): string | null {
  const missing = names.filter((name) => {
    const raw = process.env[name];
    return raw === undefined || raw.trim() === "";
  });
  if (missing.length === 0) return null;
  const reason = `缺 ${missing.join(" / ")}：${why}（起栈与 env 清单见 web/e2e/README.md）`;
  test.skip(true, reason);
  return reason;
}

/** 这些 env 里有没有缺的（只问不跳）——用于「模块顶层还有路径断言」的文件：
 *  缺 env 时跳过那些断言（占位路径当然不在隔离根下），其它断言照常执行。 */
export function anyEnvMissing(names: readonly string[]): boolean {
  return names.some((name) => {
    const raw = process.env[name];
    return raw === undefined || raw.trim() === "";
  });
}

/** 占位值：让缺 env 时的顶层计算（URL/端口/路径/实例号）不抛。 */
export function placeholderFor(name: string): string {
  // ★ 只认**结尾**的 PORT：`E2E_SUPPORT_CONTACT_MODE` 里也含 "PORT" 子串
  //   （SUPPORT），用 `/PORT/` 会把模式串喂成 "9"（实测踩过）。
  if (/PORT$/.test(name)) return "9";
  if (/(URL|BASE)$/.test(name)) return "http://127.0.0.1:9";
  if (/GENERATION$/.test(name)) return "1";
  if (/INSTANCE$/.test(name)) return "missing-instance";
  if (/(DIR|ROOT|JSON|FILE|PATH|LIBRARY|LOG|QUEUE)$/.test(name)) return "<missing>/";
  return "<missing>";
}
