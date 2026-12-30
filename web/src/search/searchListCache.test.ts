/** 三条全量列表腿的「开面缓存」契约（P-25 第三笔；模型目录腿 2026-10-23 随页签移除）。
 *
 * 三条要钉死的：
 * 1. 成功 ⇒ 只拉一次（第二次 `load` 命中缓存，fetcher 不再跑）；
 * 2. 失败 ⇒ **不缓存**（下一次 `load` 重试）；
 * 3. 在飞 ⇒ 加入同一个 Promise（并发去重，连续输入不会各拉一发）。
 */

import { describe, expect, it, vi } from "vitest";

import { createSearchListCache } from "./searchListCache";
import type { VoiceInfo } from "../voice/voiceConstants";

const VOICE: VoiceInfo = {
  voice_id: "hub_voice_warm",
  name: "温暖男声",
  language: "zh",
  gender: "male",
  description: "低沉",
};

function cache() {
  return createSearchListCache(new AbortController().signal);
}

describe("createSearchListCache", () => {
  it("成功 ⇒ 第二次 load 命中缓存（fetcher 只跑一次）、返回同一份行", async () => {
    const listCache = cache();
    const fetcher = vi.fn(async () => [VOICE]);

    const first = await listCache.load("voices", fetcher);
    const second = await listCache.load("voices", fetcher);

    expect(first).toEqual({ ok: true, value: [VOICE] });
    expect(second).toEqual({ ok: true, value: [VOICE] });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it("★ 失败**不缓存**：下一次 load 会重试（第二次成功即落缓存）", async () => {
    const listCache = cache();
    const fetcher = vi
      .fn<() => Promise<VoiceInfo[]>>()
      .mockRejectedValueOnce(new Error("后端炸了"))
      .mockResolvedValueOnce([VOICE]);

    const first = await listCache.load("voices", fetcher);
    expect(first.ok).toBe(false);
    if (first.ok) throw new Error("unreachable");
    expect(first.error.source).toBe("voices");

    const second = await listCache.load("voices", fetcher);
    expect(second).toEqual({ ok: true, value: [VOICE] });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it("★ 在飞 ⇒ 加入同一个 Promise（并发 load 只起一发）", async () => {
    const listCache = cache();
    let resolve!: (rows: VoiceInfo[]) => void;
    const fetcher = vi.fn(
      () =>
        new Promise<VoiceInfo[]>((done) => {
          resolve = done;
        }),
    );

    const first = listCache.load("voices", fetcher);
    const second = listCache.load("voices", fetcher);
    expect(fetcher).toHaveBeenCalledTimes(1);

    resolve([VOICE]);
    await expect(first).resolves.toEqual({ ok: true, value: [VOICE] });
    await expect(second).resolves.toEqual({ ok: true, value: [VOICE] });
  });

  it("不同腿互不串：各自的缓存与在飞表分开", async () => {
    const listCache = cache();
    const workflowFetcher = vi.fn(async () => [
      {
        id: "wf",
        name: "wf",
        title: "流程",
        source: "user",
        node_count: 1,
        node_types: [],
        agent_enabled: false,
      },
    ]);
    const voiceFetcher = vi.fn(async () => [VOICE]);

    await listCache.load("workflows", workflowFetcher);
    await listCache.load("voices", voiceFetcher);
    await listCache.load("workflows", workflowFetcher);
    await listCache.load("voices", voiceFetcher);

    expect(workflowFetcher).toHaveBeenCalledTimes(1);
    expect(voiceFetcher).toHaveBeenCalledTimes(1);
  });
});
