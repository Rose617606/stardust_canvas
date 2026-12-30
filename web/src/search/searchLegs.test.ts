import { describe, expect, it } from "vitest";
import {
  SEARCH_LEG_LABELS,
  SearchLegError,
  formatSearchFailure,
  settleSearchLeg,
  tagSearchLeg,
} from "./searchLegs";

/** 撤单的判定标准是 `name === "AbortError"`（WHATWG fetch 明文，见 `canvasSearchClient.ts`
 * 的 `isAbortError`）——这里造的正是那一类。 */
function abortError(): DOMException {
  return new DOMException("The operation was aborted.", "AbortError");
}

describe("tagSearchLeg", () => {
  it("成功原样穿出（不碰返回值）", async () => {
    await expect(tagSearchLeg("files", async () => [1, 2, 3])).resolves.toEqual([1, 2, 3]);
  });

  it("失败包成带来源的 `SearchLegError`：`source` 记路、message 与 cause 保住原来的", async () => {
    const cause = new Error("HTTP 500");
    const wrapped = await tagSearchLeg("files", async () => {
      throw cause;
    }).catch((error: unknown) => error);

    expect(wrapped).toBeInstanceOf(SearchLegError);
    expect((wrapped as SearchLegError).source).toBe("files");
    expect((wrapped as SearchLegError).message).toBe("HTTP 500");
    expect((wrapped as SearchLegError).cause).toBe(cause);
  });

  it("★ 撤单**原样**穿出（不包）——包了 hook 就认不出 `AbortError`，每换一个字都会闪一次错误态", async () => {
    const abort = abortError();
    const caught = await tagSearchLeg("canvas", async () => {
      throw abort;
    }).catch((error: unknown) => error);

    expect(caught).toBe(abort);
    expect(caught).not.toBeInstanceOf(SearchLegError);
  });

  it("原因不是 Error 也收（message 取 `String(cause)`）", async () => {
    const wrapped = await tagSearchLeg("workspace", async () => {
      throw "断了";
    }).catch((error: unknown) => error);

    expect((wrapped as SearchLegError).message).toBe("断了");
    expect((wrapped as SearchLegError).source).toBe("workspace");
  });
});

describe("settleSearchLeg（一条腿失败不影响其他腿）", () => {
  it("成功 ⇒ {ok:true, value}", async () => {
    await expect(settleSearchLeg("assetCenter", async () => ["hit"])).resolves.toEqual({
      ok: true,
      value: ["hit"],
    });
  });

  it("失败 ⇒ {ok:false, error}，error 带来源；**不抛**（让合并层拿得到其余腿）", async () => {
    const outcome = await settleSearchLeg("projectAssets", async () => {
      throw new Error("HTTP 500");
    });

    expect(outcome.ok).toBe(false);
    if (outcome.ok) throw new Error("unreachable");
    expect(outcome.error).toBeInstanceOf(SearchLegError);
    expect(outcome.error.source).toBe("projectAssets");
    expect(outcome.error.message).toBe("HTTP 500");
  });

  it("内层已经带过来源（如 files 腿里的 workspace 腿）⇒ 保留原来的来源，不改成外层名", async () => {
    const outcome = await settleSearchLeg("files", async () => {
      throw new SearchLegError("workspace", new Error("没工作区"));
    });

    expect(outcome.ok).toBe(false);
    if (outcome.ok) throw new Error("unreachable");
    expect(outcome.error.source).toBe("workspace");
  });

  it("★ 撤单**照旧穿出**（不落成一条假失败，也不让本轮冒错误条）", async () => {
    const abort = abortError();
    const caught = await settleSearchLeg("canvas", async () => {
      throw abort;
    }).catch((error: unknown) => error);
    expect(caught).toBe(abort);
  });
});

describe("SEARCH_LEG_LABELS", () => {
  it("九条路各有上屏名（对话框错误条用它拼「搜索失败（文件搜索）：…」；后三条是 P-25 第三笔的全量列表腿；记忆腿随 P-309 撤下）", () => {
    expect(SEARCH_LEG_LABELS).toEqual({
      canvas: "画布搜索",
      workspace: "工作区取根",
      files: "文件搜索",
      projects: "项目库",
      assetCenter: "素材实体搜索",
      projectAssets: "项目资产搜索",
      workflows: "工作流",
      skills: "技能包",
      voices: "音色",
    });
    expect(Object.keys(SEARCH_LEG_LABELS)).not.toContain("memory");
  });

  it("九枚上屏名互不相同（错误条靠它指路，撞名等于没指）", () => {
    expect(new Set(Object.values(SEARCH_LEG_LABELS)).size).toBe(9);
  });
});

describe("formatSearchFailure", () => {
  it("带来源的拼「搜索失败（路名）：原因」；不带的维持老文案", () => {
    expect(formatSearchFailure(new SearchLegError("projectAssets", new Error("后端炸了")))).toBe(
      "搜索失败（项目资产搜索）：后端炸了",
    );
    expect(formatSearchFailure(new Error("query must be a non-empty string"))).toBe(
      "搜索失败：query must be a non-empty string",
    );
  });
});
