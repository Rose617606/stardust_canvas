/**
 * 哨兵：禁止 spec 在**模块顶层**抛 `throw`（P-426 防回归）。
 *
 * 为什么：Playwright 收集阶段只要一个 spec 文件顶层 throw，整轮就报
 * `Total: 0 tests in 0 files`——**一个文件缺 env 拖垮全部文件**。
 * 缺 env 的写法应是 `test.skip(true, "缺 <NAME>：…")`（见 `helpers/envGate.ts`）。
 *
 * 扫描口径：`web/e2e/**\/*.spec.ts`；用轻量词法扫描（去注释/字符串）跟踪花括号，
 * 区分「函数体」与「普通块」：
 * - 在 `function` / 方法 / 箭头函数（含 `test()` 与 `test.describe()` 回调）体内的
 *   `throw` **不算**（被执行时才触发，不会拖垮收集）；
 * - 在模块顶层、顶层 `if`/`for`/`try` 等普通块内的 `throw` **算**（模块加载即执行）。
 * 零依赖（只用 Node 内置模块）。退出码非 0＝命中。
 *
 * 用法（在 `web/` 下）：`node e2e/helpers/check-toplevel-throws.mjs`
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const E2E_DIR = path.resolve(HERE, "..");
const CONTROL_KEYWORDS = new Set(["if", "for", "while", "switch", "catch"]);
const BLOCK_PREFIXES = new Set(["else", "try", "finally", "do"]);

function walk(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules" || entry.name === "support") continue;
      out.push(...walk(full));
    } else if (entry.name.endsWith(".spec.ts")) {
      out.push(full);
    }
  }
  return out;
}

/** 注释与字符串替换成空格（保留换行与长度），防止其中的花括号/throw 干扰。 */
function blankCommentsAndStrings(text) {
  let out = "";
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    const next = text[i + 1];
    if (ch === "/" && next === "/") {
      while (i < text.length && text[i] !== "\n") {
        out += " ";
        i += 1;
      }
      continue;
    }
    if (ch === "/" && next === "*") {
      out += "  ";
      i += 2;
      while (i < text.length && !(text[i] === "*" && text[i + 1] === "/")) {
        out += text[i] === "\n" ? "\n" : " ";
        i += 1;
      }
      if (i < text.length) {
        out += "  ";
        i += 2;
      }
      continue;
    }
    if (ch === '"' || ch === "'" || ch === "`") {
      const quote = ch;
      out += " ";
      i += 1;
      while (i < text.length) {
        const current = text[i];
        if (current === "\\") {
          out += " ";
          i += 1;
          if (i < text.length) {
            out += text[i] === "\n" ? "\n" : " ";
            i += 1;
          }
          continue;
        }
        if (current === quote) {
          out += " ";
          i += 1;
          break;
        }
        out += current === "\n" ? "\n" : " ";
        i += 1;
      }
      continue;
    }
    out += ch;
    i += 1;
  }
  return out;
}

function tokenize(text) {
  const tokens = [];
  const re = /[A-Za-z_$][\w$]*|=>|[^\s]/g;
  let match;
  while ((match = re.exec(text)) !== null) {
    tokens.push({ value: match[0], index: match.index });
  }
  return tokens;
}

/** 从 `)` 往回找配对的 `(` 下标（找不到回 -1）。 */
function matchingOpenParen(tokens, closeIndex) {
  let depth = 0;
  for (let i = closeIndex; i >= 0; i -= 1) {
    const value = tokens[i].value;
    if (value === ")") depth += 1;
    else if (value === "(") {
      depth -= 1;
      if (depth === 0) return i;
    }
  }
  return -1;
}

/** 这个 `{` 是不是**函数体**（不是普通块／对象字面量／类体）。
 *
 * 只看上一个 token 不够：带返回类型的函数体前面是类型记号（`function f(): void {`、
 * `foo(): Array<string> {`），上一个 token 不是 `)`。所以往回跨过类型记号找最近的
 * `)`，再判它的 `(` 前是不是控制关键字；找不到 `)` 或先撞到语句边界就按普通块处理。 */
function opensFunctionBody(tokens, braceIndex) {
  const prev = tokens[braceIndex - 1]?.value;
  if (prev === "=>") return true;
  if (prev !== undefined && BLOCK_PREFIXES.has(prev)) return false;
  // 返回类型里可能有对象类型字面量（`(): { a: string } => …` 不对，但
  // `(): { name: string }[] {` 很常见）：往回扫时**跳过成对的 `{}`**，继续找 `)`。
  let typeBraceDepth = 0;
  for (let i = braceIndex - 1; i >= 0 && braceIndex - i <= 120; i -= 1) {
    const value = tokens[i].value;
    if (value === "}") {
      typeBraceDepth += 1;
      continue;
    }
    if (value === "{") {
      if (typeBraceDepth > 0) {
        typeBraceDepth -= 1;
        continue;
      }
      return false; // 撞到上一段代码的块起点
    }
    if (typeBraceDepth > 0) continue;
    if (value === ")") {
      const openIndex = matchingOpenParen(tokens, i);
      const owner = openIndex > 0 ? tokens[openIndex - 1].value : undefined;
      return !CONTROL_KEYWORDS.has(owner);
    }
    if (value === ";" || value === "=") return false;
  }
  return false;
}

/** 模块顶层 throw 的行号（1-based）。 */
function topLevelThrows(text) {
  const blank = blankCommentsAndStrings(text);
  const tokens = tokenize(blank);
  const braceStack = []; // { isFunction: boolean }
  const findings = [];

  const lineAt = (index) => {
    let line = 1;
    for (let i = 0; i < index; i += 1) if (text[i] === "\n") line += 1;
    return line;
  };
  const inFunction = () => braceStack.some((frame) => frame.isFunction);

  for (let i = 0; i < tokens.length; i += 1) {
    const token = tokens[i];
    if (token.value === "{") {
      braceStack.push({ isFunction: opensFunctionBody(tokens, i) });
    } else if (token.value === "}") {
      braceStack.pop();
    } else if (token.value === "throw") {
      const next = tokens[i + 1]?.value;
      // `{ throw: 1 }` 之类的属性名不是语句。
      if (next === ":" || next === "," || next === "}") continue;
      if (!inFunction()) findings.push(lineAt(token.index));
    }
  }
  return findings;
}

const files = walk(E2E_DIR).sort();
const hits = [];
for (const file of files) {
  const text = fs.readFileSync(file, "utf8");
  for (const line of topLevelThrows(text)) {
    hits.push({ file: path.relative(E2E_DIR, file).replaceAll("\\", "/"), line });
  }
}

if (hits.length === 0) {
  console.log(`OK: ${files.length} spec files, no module-top-level throw.`);
  process.exit(0);
}

console.error(`FAIL: 模块顶层 throw ${hits.length} 处（会让 playwright 收集整轮归零）：`);
for (const hit of hits) {
  console.error(`  ${hit.file}:${hit.line}`);
}
console.error('改用 `test.skip(true, "缺 <NAME>：…")`（见 helpers/envGate.ts）。');
process.exit(1);
