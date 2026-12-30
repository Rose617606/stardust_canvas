/** 纯函数与存储读写的单测：`chatLauncherPosition.ts`（2026-10-30 入口钮可拖动）。
 *
 * 依据＝用户令「拖完位置要合理保存」＋工程底线（外部输入先校验、不静默失败）。
 * 覆盖：正常钳制、越界钳制、容器小于钮、坏存储值、读写抛错。
 * 2026-11-02 UX-01 追加：读回时按容器夹取（stored 位置可能因窗口 resize 跑出视口）。
 */

import { describe, expect, it, vi } from "vitest";

import {
  CHAT_LAUNCHER_STORAGE_KEY,
  LAUNCHER_DRAG_THRESHOLD_PX,
  clampLauncherPosition,
  clampLauncherPositionToContainer,
  clearStoredLauncherPosition,
  isLauncherPosition,
  readStoredLauncherPosition,
  storeLauncherPosition,
  type LauncherStorage,
} from "./chatLauncherPosition";

const BOUNDS = { width: 1200, height: 800 };
const SIZE = { width: 80, height: 28 };

function createFakeStorage(initial: Record<string, string> = {}): LauncherStorage & {
  readonly values: Map<string, string>;
} {
  const values = new Map(Object.entries(initial));
  return {
    values,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => {
      values.set(key, value);
    },
    removeItem: (key: string) => {
      values.delete(key);
    },
  };
}

describe("clampLauncherPosition", () => {
  it("容器内坐标原样保留（取整）", () => {
    expect(clampLauncherPosition({ left: 100.4, top: 50.6 }, BOUNDS, SIZE)).toEqual({
      left: 100,
      top: 51,
    });
  });

  it("越界钳到最大可放位置（钮不越过右下边）", () => {
    expect(clampLauncherPosition({ left: 5000, top: 5000 }, BOUNDS, SIZE)).toEqual({
      left: 1200 - 80,
      top: 800 - 28,
    });
  });

  it("负值钳到 0", () => {
    expect(clampLauncherPosition({ left: -40, top: -10 }, BOUNDS, SIZE)).toEqual({
      left: 0,
      top: 0,
    });
  });

  it("容器比钮还小：贴 0，不产生负数上界", () => {
    expect(
      clampLauncherPosition({ left: 200, top: 200 }, { width: 40, height: 10 }, SIZE),
    ).toEqual({ left: 0, top: 0 });
  });

  it("阈值常量为正（拖≠点的判据）", () => {
    expect(LAUNCHER_DRAG_THRESHOLD_PX).toBeGreaterThan(0);
  });
});

describe("isLauncherPosition", () => {
  it("拒收非对象/缺字段/负数/NaN/Infinity", () => {
    expect(isLauncherPosition(null)).toBe(false);
    expect(isLauncherPosition("100")).toBe(false);
    expect(isLauncherPosition({ left: 1 })).toBe(false);
    expect(isLauncherPosition({ left: -1, top: 2 })).toBe(false);
    expect(isLauncherPosition({ left: Number.NaN, top: 2 })).toBe(false);
    expect(isLauncherPosition({ left: 1, top: Number.POSITIVE_INFINITY })).toBe(false);
    expect(isLauncherPosition({ left: 1, top: 2 })).toBe(true);
  });
});

describe("readStoredLauncherPosition / storeLauncherPosition", () => {
  it("无值回 null（组件回 legacy 缺省位）", () => {
    expect(readStoredLauncherPosition(createFakeStorage())).toBeNull();
  });

  it("坏 JSON / 形状不对回 null", () => {
    const broken = createFakeStorage({ [CHAT_LAUNCHER_STORAGE_KEY]: "{not json" });
    expect(readStoredLauncherPosition(broken)).toBeNull();
    const wrongShape = createFakeStorage({
      [CHAT_LAUNCHER_STORAGE_KEY]: JSON.stringify({ left: "x", top: 1 }),
    });
    expect(readStoredLauncherPosition(wrongShape)).toBeNull();
  });

  it("写后读回同一份位置", () => {
    const storage = createFakeStorage();
    storeLauncherPosition({ left: 42, top: 24 }, storage);
    expect(readStoredLauncherPosition(storage)).toEqual({ left: 42, top: 24 });
  });

  it("读抛错不炸、回 null；写抛错只告警", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const throwing: LauncherStorage = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
      removeItem: () => {
        throw new Error("denied");
      },
    };
    expect(readStoredLauncherPosition(throwing)).toBeNull();
    expect(() => storeLauncherPosition({ left: 1, top: 2 }, throwing)).not.toThrow();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });
});

describe("clearStoredLauncherPosition（UX-01 恢复默认位置）", () => {
  it("清掉存储位置后读回 null", () => {
    const storage = createFakeStorage();
    storeLauncherPosition({ left: 42, top: 24 }, storage);
    expect(readStoredLauncherPosition(storage)).toEqual({ left: 42, top: 24 });
    clearStoredLauncherPosition(storage);
    expect(readStoredLauncherPosition(storage)).toBeNull();
    expect(storage.values.has(CHAT_LAUNCHER_STORAGE_KEY)).toBe(false);
  });

  it("清空不存在的键不抛", () => {
    expect(() => clearStoredLauncherPosition(createFakeStorage())).not.toThrow();
  });

  it("清除抛错只告警", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const throwing: LauncherStorage = {
      getItem: () => null,
      setItem: () => {},
      removeItem: () => {
        throw new Error("denied");
      },
    };
    expect(() => clearStoredLauncherPosition(throwing)).not.toThrow();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });
});

describe("clampLauncherPositionToContainer（UX-01 独立纯函数）", () => {
  it("null 位置回 null（无拖拽记录时用 CSS 缺省位）", () => {
    expect(clampLauncherPositionToContainer(null, BOUNDS, SIZE)).toBeNull();
  });

  it("容器内位置原样返回（取整）", () => {
    expect(
      clampLauncherPositionToContainer({ left: 100.4, top: 50.6 }, BOUNDS, SIZE),
    ).toEqual({ left: 100, top: 51 });
  });

  it("越界位置钳到最大可放位置", () => {
    expect(
      clampLauncherPositionToContainer({ left: 5000, top: 5000 }, BOUNDS, SIZE),
    ).toEqual({ left: 1200 - 80, top: 800 - 28 });
  });

  it("负值钳到 0", () => {
    expect(
      clampLauncherPositionToContainer({ left: -40, top: -10 }, BOUNDS, SIZE),
    ).toEqual({ left: 0, top: 0 });
  });

  it("容器比钮还小：贴 0", () => {
    expect(
      clampLauncherPositionToContainer({ left: 200, top: 200 }, { width: 40, height: 10 }, SIZE),
    ).toEqual({ left: 0, top: 0 });
  });
});
