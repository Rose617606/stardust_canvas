import { describe, expect, it } from "vitest";
import {
  FILES_ROUTE_PREFIX,
  GATEWAY_BASE_URL,
  encodePath,
  mediaFileUrl,
} from "./mediaUrl";
import { GATEWAY_PROXY_PATH } from "../canvas/constants";

/** 对照侧：`originalServeFile` 的独立重算——`/files/` 前缀 ＋ 路径逐段
 * `encodeURIComponent` 后用 `/` 拼回。
 *
 * Why 在测试里再抄一遍：这不是"实现写第二遍"，是**对照的另一侧**。
 * 把这条期望值写成 `"/files/" + path` 之类的简写，就等于把"编码没编码"
 * 这件事从断言里删掉了——而那正是这一格的承重点（文件名里有空格、`#`、`?`
 * 时不编码会拼出一条完全不同的 URL）。
 */
function originalServeFile(path: string): string {
  const encodePathOriginal = (p: string) =>
    p.split("/").map(encodeURIComponent).join("/");
  return `/files/${encodePathOriginal(path)}`;
}

describe("encodePath（逐段编码）", () => {
  it("逐段编码、斜杠原样保留", () => {
    expect(encodePath("media/sub/a.png")).toBe("media/sub/a.png");
  });

  it("空格 / # / ? / & 都要转义（它们会改掉 URL 的结构）", () => {
    // encodePath 用的是 encodeURIComponent，它**不**放过 # ? & ——
    // 换成 encodeURI 就会把 `a#b.png` 拼成一个带 fragment 的 URL、请求打到 `a` 上。
    expect(encodePath("media/a b.png")).toBe("media/a%20b.png");
    expect(encodePath("media/a#b.png")).toBe("media/a%23b.png");
    expect(encodePath("media/a?b.png")).toBe("media/a%3Fb.png");
    expect(encodePath("media/a&b.png")).toBe("media/a%26b.png");
  });

  it("非 ASCII 文件名按 UTF-8 逐字节转义", () => {
    expect(encodePath("media/中文 名.png")).toBe(
      "media/%E4%B8%AD%E6%96%87%20%E5%90%8D.png",
    );
  });

  it("点号与点段**不**被编码（与服务端那条 `..` 判据是两件事）", () => {
    // 编码层不负责防越界——防越界在服务端（`safe_resolve`）。这里只是不留假象：
    // `../x` 照样编成 `../x`，请求发得出去，由服务端拒。
    expect(encodePath("../outside/secret.txt")).toBe("../outside/secret.txt");
  });

  it("与对照侧重算逐字对照（多组输入）", () => {
    const samples = [
      "media/a.png",
      "media/sub/deep.png",
      "media/a b#c?d&e.png",
      "media/中文.png",
      "../x/y.txt",
      "a//b.png",
      "",
    ];
    for (const sample of samples) {
      expect(mediaFileUrl(sample, ""), sample).toBe(originalServeFile(sample));
    }
  });
});

describe("mediaFileUrl", () => {
  it("基址 + /files/ + 编码后的路径", () => {
    expect(mediaFileUrl("media/a.png", "http://127.0.0.1:8001")).toBe(
      "http://127.0.0.1:8001/files/media/a.png",
    );
  });

  it("缺省基址是同源代理前缀（vite dev/preview 的 /canvas-api）", () => {
    expect(GATEWAY_BASE_URL).toBe(GATEWAY_PROXY_PATH);
    expect(mediaFileUrl("media/a.png")).toBe(
      `${GATEWAY_PROXY_PATH}${FILES_ROUTE_PREFIX}media/a.png`,
    );
  });
});

describe("mediaFileUrl · 工作区缓存标记（P-131：两个工作区里的同名文件不许共用缓存键）", () => {
  const BASE = "http://gw";
  const DIR_A = "D:\\画布\\第一格";
  const DIR_B = "D:\\画布\\第二格";

  it("同一相对路径 ＋ 不同工作区标记 ⇒ URL 不同（浏览器缓存键随之分开）", () => {
    const urlA = mediaFileUrl("media/cover.png", BASE, DIR_A);
    const urlB = mediaFileUrl("media/cover.png", BASE, DIR_B);
    expect(urlA).not.toBe(urlB);
  });

  it("同一相对路径 ＋ 同一工作区标记 ⇒ 逐字稳定（渲染多次不变，缓存才命中）", () => {
    expect(mediaFileUrl("media/cover.png", BASE, DIR_A)).toBe(
      mediaFileUrl("media/cover.png", BASE, DIR_A),
    );
    // 标记走查询串，路径段原样（服务端 `/files/{path}` 只认 raw_path，查询串被忽略）。
    expect(mediaFileUrl("media/cover.png", BASE, DIR_A)).toBe(
      `${BASE}/files/media/cover.png?workspace=${encodeURIComponent(DIR_A)}`,
    );
  });

  it("不传标记 / 空标记 ⇒ 与旧行为逐字相同（不冒出 `?` 尾巴）", () => {
    const legacy = `${BASE}${FILES_ROUTE_PREFIX}${encodePath("media/a b.png")}`;
    expect(mediaFileUrl("media/a b.png", BASE)).toBe(legacy);
    expect(mediaFileUrl("media/a b.png", BASE, null)).toBe(legacy);
    expect(mediaFileUrl("media/a b.png", BASE, "")).toBe(legacy);
    // 空白 tag 不是身份：拼一个 `?workspace=` 空值出来只会让所有工作区又共用同一个键。
    expect(mediaFileUrl("media/a b.png", BASE, "   ")).toBe(legacy);
  });

  it("标记按 encodeURIComponent 编码（`#` / `?` / `&` / 反斜杠不许改 URL 结构）", () => {
    const tag = "D:\\工作 区#1?&";
    const url = mediaFileUrl("media/a.png", BASE, tag);
    // 钉住编码后的逐字形状：不编码的 `#` 会把后面吞成 fragment、`?` 会另起查询串。
    expect(url).toBe(
      `${BASE}/files/media/a.png?workspace=D%3A%5C%E5%B7%A5%E4%BD%9C%20%E5%8C%BA%231%3F%26`,
    );
    expect(url).not.toContain("#");
    expect(url.indexOf("?")).toBe(url.lastIndexOf("?"));
  });
});
