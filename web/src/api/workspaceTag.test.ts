import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mediaFileUrl } from "./mediaUrl";
import {
  getWorkspaceCacheTag,
  resetWorkspaceCacheTagForTests,
  syncWorkspaceCacheTag,
  workspaceCacheTagFromDir,
} from "./workspaceTag";

/** 每个用例都从"没有工作区身份"起步——模块级标记会跨用例存活，这是它的已知代价，
 * 也是这一串 `beforeEach`/`afterEach` 存在的理由（P-131 交付要求"证明不会跨测试泄漏"：
 * 先让它真泄漏一次，再看 reset 能不能清干净）。 */
beforeEach(() => {
  resetWorkspaceCacheTagForTests();
});

afterEach(() => {
  resetWorkspaceCacheTagForTests();
  vi.restoreAllMocks();
});

describe("workspaceCacheTagFromDir（身份 → 缓存标记）", () => {
  it("目录原样作为标记（只 trim 首尾空白）；缺省 / 空串 / 全空白 ⇒ null", () => {
    expect(workspaceCacheTagFromDir("D:\\ws\\第一格")).toBe("D:\\ws\\第一格");
    expect(workspaceCacheTagFromDir("  D:\\ws\\第一格  ")).toBe("D:\\ws\\第一格");
    expect(workspaceCacheTagFromDir("")).toBeNull();
    expect(workspaceCacheTagFromDir("   ")).toBeNull();
    expect(workspaceCacheTagFromDir(null)).toBeNull();
    expect(workspaceCacheTagFromDir(undefined)).toBeNull();
  });

  it("同一目录稳定、不同目录不同（缓存键的必要条件）", () => {
    const first = workspaceCacheTagFromDir("D:\\ws\\第一格");
    const second = workspaceCacheTagFromDir("D:\\ws\\第一格");
    const other = workspaceCacheTagFromDir("D:\\ws\\第二格");
    expect(first).toBe(second);
    expect(first).not.toBe(other);
  });
});

describe("syncWorkspaceCacheTag（唯一写入口）", () => {
  it("取到目录 ⇒ 标记就位，mediaFileUrl 拼出的 URL 与旧形状不同且可复现", async () => {
    await syncWorkspaceCacheTag(async () => "D:\\ws\\第一格");

    expect(getWorkspaceCacheTag()).toBe("D:\\ws\\第一格");
    expect(mediaFileUrl("media/a.png", "http://gw", getWorkspaceCacheTag())).toBe(
      "http://gw/files/media/a.png?workspace=D%3A%5Cws%5C%E7%AC%AC%E4%B8%80%E6%A0%BC",
    );
  });

  it("同一目录再同步一发 ⇒ 标记逐字不变（同一工作区内缓存不抖）", async () => {
    await syncWorkspaceCacheTag(async () => "D:\\ws\\第一格");
    const first = getWorkspaceCacheTag();
    await syncWorkspaceCacheTag(async () => "D:\\ws\\第一格");
    expect(getWorkspaceCacheTag()).toBe(first);
  });

  it("取目录失败 ⇒ 清空标记并留一条 warning（不静默、也不沿用上一格的身份）", async () => {
    await syncWorkspaceCacheTag(async () => "D:\\ws\\第一格");
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});

    await expect(
      syncWorkspaceCacheTag(async () => {
        throw new Error("GET /api/workspace 炸了");
      }),
    ).resolves.toBeNull();

    expect(getWorkspaceCacheTag()).toBeNull();
    expect(warn).toHaveBeenCalledTimes(1);
  });

  it("没有 loader（测试替身 / 旧客户端）⇒ 清空标记，不把上一格的身份留在模块里", async () => {
    await syncWorkspaceCacheTag(async () => "D:\\ws\\第一格");
    await syncWorkspaceCacheTag(undefined);
    expect(getWorkspaceCacheTag()).toBeNull();
  });

  it("旧发后到不盖新标记：切工作区时先发出的那一发可能后回来", async () => {
    let resolveOld!: (dir: string) => void;
    const oldRequest = new Promise<string>((resolve) => {
      resolveOld = resolve;
    });

    const firstSync = syncWorkspaceCacheTag(() => oldRequest);
    const secondSync = syncWorkspaceCacheTag(async () => "D:\\ws\\第二格");
    await secondSync;

    // 旧那一发晚到：它的结果必须被丢弃（否则切回的新标记会被旧格盖掉）。
    resolveOld("D:\\ws\\第一格");
    await firstSync;

    expect(getWorkspaceCacheTag()).toBe("D:\\ws\\第二格");
  });

  it("旧发在返回前会等到最新一发落定（否则画布会抢在标记写入前读）", async () => {
    let resolveNewer!: (dir: string) => void;
    const newerRequest = new Promise<string>((resolve) => {
      resolveNewer = resolve;
    });

    const oldSync = syncWorkspaceCacheTag(async () => "D:\\ws\\第一格");
    const newerSync = syncWorkspaceCacheTag(() => newerRequest);
    let oldSettled = false;
    void oldSync.then(() => {
      oldSettled = true;
    });

    // 让旧发自己的 loader 微任务跑完：它此刻应停在"等最新一发"。
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(oldSettled).toBe(false);
    expect(getWorkspaceCacheTag()).toBeNull();

    resolveNewer("D:\\ws\\第二格");
    await oldSync;
    expect(getWorkspaceCacheTag()).toBe("D:\\ws\\第二格");
    await newerSync;
  });

  it("reset 之后标记为空、代次也重置（跨用例不泄漏）", async () => {
    await syncWorkspaceCacheTag(async () => "D:\\ws\\第一格");
    expect(getWorkspaceCacheTag()).toBe("D:\\ws\\第一格");
    resetWorkspaceCacheTagForTests();
    expect(getWorkspaceCacheTag()).toBeNull();
  });
});
