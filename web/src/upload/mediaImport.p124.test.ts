/**
 * P-124 回归（第 2／3／4 格＋`pullAfterCreate` 四档＋reused-missing）：
 * 建卡链的三档"卡已建、但没套上"与文案分流。
 *
 * 口径（e1 2026-10-20 第三轮）：
 * - 第 2 格：广播先到（卡已上屏）时 pull 回"没变化"不许误报"拉回来的画布里没有它"；
 * - 第 3 格：本页有未保存本地改动 ⇒ pull 回 `blocked-local-changes`；**这一档没有 GET**，
 *   保存此刻不可能成功，唯一出口是重载（会丢本地改动）——文案按 v2/M3 如实写；
 * - 第 4 格：本链 stale 409 说「已建卡，请重新加载」；真·别的写者的破坏性 409
 *   不许被误标成「已建卡」；
 * - `pullAfterCreate` 四档：changed／unchanged／blocked-local-changes／skipped；
 * - reused-missing：blocked／skipped 两档里幂等命中但本页没有它，必须出声（mixed 也算）。
 *
 * 本件只打 `runMediaImport` 这一层（与 `mediaImport.test.ts` 同一假面）。
 * 当前未修产品红在目标断言；P-124 修后同一命令转绿。
 *
 * 第 1 格（媒体卡 201 后不许全量 POST）在 `CanvasView.p124.test.tsx`；
 * 原第 4 格 UI 红证保留在 P-124 红证记录（2026-10-20，不入本仓）的 historical-grid4-v1.test.tsx，
 * 只作历史，不作合并门。
 */

import { describe, expect, it, vi } from "vitest";

import { CanvasSaveError } from "../api/canvasClient";
import type { CanvasRefreshFn } from "../canvas/canvasRefresh";
import type { MediaLibrary } from "./mediaLibrary";
import { runMediaImport } from "./mediaImport";

const POSITION = { x: 200, y: 151 };

interface CardSpec {
  nodeId: string;
  reused: boolean;
}

function makeLibrary(cards: readonly CardSpec[]): MediaLibrary {
  let index = 0;
  return {
    listAssets: vi.fn(async () => []),
    uploadFile: vi.fn(async () => ({ relative: "x", path: "x", staged: false })),
    createMediaNode: vi.fn(async () => {
      const card = cards[index];
      index += 1;
      if (card === undefined) throw new Error("createMediaNode called more times than cards");
      return {
        nodeId: card.nodeId,
        assetId: `a-${card.nodeId}`,
        assetType: "image",
        reused: card.reused,
      };
    }),
    importExternal: vi.fn(async (paths: readonly string[]) => ({
      imported: paths.map((path, i) => ({ assetId: `a${i}`, path })),
      errors: [],
    })),
    importUrls: vi.fn(async () => ({ imported: [], errors: [] })),
  };
}

/** 当前类型只认 `CanvasRefreshFn`；修后多出的 `hasNode`／字符串结局用运行时注入，
 *  避免测试在未修产品上先死在 TS 编译（本文件跑 vitest，esbuild 直转）。 */
function optionsFor(
  cards: readonly CardSpec[],
  refresh: CanvasRefreshFn,
  extras: Record<string, unknown> = {},
): Parameters<typeof runMediaImport>[0] {
  const lines = cards.map((_card, i) => `D:\\p${i}.png`).join("\n");
  const options = {
    mode: "external" as const,
    text: lines,
    library: makeLibrary(cards),
    refresh,
    position: POSITION,
  };
  Object.assign(options, extras);
  return options;
}

function refreshReturning(value: string): CanvasRefreshFn {
  return (async () => value) as unknown as CanvasRefreshFn;
}

async function messageOf(action: () => Promise<unknown>): Promise<string> {
  try {
    await action();
  } catch (error) {
    return error instanceof Error ? error.message : String(error);
  }
  throw new Error("预期抛错，但没有抛");
}

describe("P-124 · 第 2 格：广播先到（hasNode=true）不许误报没上屏", () => {
  it("refresh 回 unchanged，但卡已在屏上 ⇒ 不抛「拉回来的画布里没有它」", async () => {
    const refresh: CanvasRefreshFn = async () => false;
    const options = optionsFor([{ nodeId: "media-1", reused: false }], refresh, {
      hasNode: () => true,
    });

    await expect(runMediaImport(options)).resolves.toBe(1);
  });
});

describe("P-124 · 第 3 格：本页有未保存改动 ⇒ 明说保存必败／重载会丢", () => {
  it("blocked-local-changes ⇒ 「保存不可能成功」＋「重载会丢弃」；旧串「先保存」不出现", async () => {
    const options = optionsFor(
      [{ nodeId: "media-1", reused: false }],
      refreshReturning("blocked-local-changes"),
      { hasNode: () => false },
    );

    await expect(runMediaImport(options)).rejects.toThrow("保存不可能成功");
    const message = await messageOf(() => runMediaImport(optionsFor(
      [{ nodeId: "media-1", reused: false }],
      refreshReturning("blocked-local-changes"),
      { hasNode: () => false },
    )));
    expect(message).toContain("重载会丢弃");
    expect(message).not.toContain("先保存");
  });
});

describe("P-124 · 第 4 格：409 按码分流，不按 message 猜", () => {
  it("本链 stale 409 ⇒ 「已建卡，请重新加载」，不冒充其他写入者", async () => {
    const refresh: CanvasRefreshFn = async () => {
      throw new CanvasSaveError(
        409,
        "CANVAS_STALE_VERSION_REJECTED",
        "Canvas save was rejected because its base version is stale.",
      );
    };
    const message = await messageOf(() =>
      runMediaImport(optionsFor([{ nodeId: "media-1", reused: false }], refresh, {
        hasNode: () => false,
      })),
    );

    expect(message).toContain("已建卡，请重新加载");
    expect(message).not.toContain("其他写入者");
  });

  it("真·别的写者的破坏性 409 不被误标成「已建卡」", async () => {
    const refresh: CanvasRefreshFn = async () => {
      throw new CanvasSaveError(
        409,
        "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
        "Canvas save was rejected because graph elements disappeared.",
      );
    };
    const message = await messageOf(() =>
      runMediaImport(optionsFor([{ nodeId: "media-1", reused: false }], refresh, {
        hasNode: () => false,
      })),
    );

    expect(message).not.toContain("已建卡");
    expect(message).toContain("没读回来");
  });
});

describe("P-124 · pullAfterCreate 四档映射", () => {
  it("changed ⇒ 直接成功，不查 hasNode", async () => {
    const options = optionsFor(
      [{ nodeId: "media-1", reused: false }],
      refreshReturning("changed"),
      { hasNode: () => false },
    );
    await expect(runMediaImport(options)).resolves.toBe(1);
  });

  it("unchanged 且新卡不在屏 ⇒ 「拉回来的画布里没有它」", async () => {
    const options = optionsFor(
      [{ nodeId: "media-1", reused: false }],
      refreshReturning("unchanged"),
      { hasNode: () => false },
    );
    await expect(runMediaImport(options)).rejects.toThrow("拉回来的画布里没有它");
  });

  it("blocked-local-changes 且新卡不在屏 ⇒ 「保存不可能成功」", async () => {
    const options = optionsFor(
      [{ nodeId: "media-1", reused: false }],
      refreshReturning("blocked-local-changes"),
      { hasNode: () => false },
    );
    await expect(runMediaImport(options)).rejects.toThrow("保存不可能成功");
  });

  it("skipped 且新卡不在屏 ⇒ 中性「重读被另一发抢先」，不冒充本地改动", async () => {
    const options = optionsFor(
      [{ nodeId: "media-1", reused: false }],
      refreshReturning("skipped"),
      { hasNode: () => false },
    );
    const message = await messageOf(() => runMediaImport(options));
    expect(message).toContain("重读被另一发");
    expect(message).not.toContain("未保存");
  });

  it("skipped 但卡已在屏 ⇒ 成功（presence 兜底）", async () => {
    const options = optionsFor(
      [{ nodeId: "media-1", reused: false }],
      refreshReturning("skipped"),
      { hasNode: () => true },
    );
    await expect(runMediaImport(options)).resolves.toBe(1);
  });
});

describe("P-124 · reused-missing（blocked / skipped / mixed）", () => {
  it("blocked＋全 reused 但本页没有它 ⇒ 「已经在盘上…本页画布上没有它」", async () => {
    const options = optionsFor(
      [{ nodeId: "reused-1", reused: true }],
      refreshReturning("blocked-local-changes"),
      { hasNode: () => false },
    );
    await expect(runMediaImport(options)).rejects.toThrow("本页画布上没有它");
  });

  it("skipped＋全 reused 但本页没有它 ⇒ 同样出声", async () => {
    const options = optionsFor(
      [{ nodeId: "reused-1", reused: true }],
      refreshReturning("skipped"),
      { hasNode: () => false },
    );
    await expect(runMediaImport(options)).rejects.toThrow("本页画布上没有它");
  });

  it("mixed：新卡在屏＋reused 缺 ⇒ reused-missing 出声", async () => {
    const options = optionsFor(
      [
        { nodeId: "fresh-1", reused: false },
        { nodeId: "reused-1", reused: true },
      ],
      refreshReturning("blocked-local-changes"),
      { hasNode: (nodeId: string) => nodeId === "fresh-1" },
    );
    await expect(runMediaImport(options)).rejects.toThrow("本页画布上没有它");
  });

  it("mixed：新卡缺＋reused 缺 ⇒ 先报新卡（保存必败）", async () => {
    const options = optionsFor(
      [
        { nodeId: "fresh-1", reused: false },
        { nodeId: "reused-1", reused: true },
      ],
      refreshReturning("blocked-local-changes"),
      { hasNode: () => false },
    );
    await expect(runMediaImport(options)).rejects.toThrow("保存不可能成功");
  });

  it("unchanged＋reused 缺 ⇒ 老口径仍是幂等预期（不抛）", async () => {
    const options = optionsFor(
      [{ nodeId: "reused-1", reused: true }],
      refreshReturning("unchanged"),
      { hasNode: () => false },
    );
    await expect(runMediaImport(options)).resolves.toBe(1);
  });
});
