/** 主题偏好（亮/暗）——**本机记忆 ＋ 即时上屏**，P-310。
 *
 * ## 与 `theme.css` 的关系（先读后改，别自造第二套 token）
 * `theme.css` 的旧口径是「浅色唯一主题、暗版整体退役、无 data-theme 切换」。用户
 * 需求明确要「自己喜欢的主题 亮色和暗色」，所以本文件把**暗版值**从退役前的
 * 契约（`theme.css` `:root`）按原值取回，写进
 * `theme-dark.css` 的 `:root[data-theme="dark"]`——**变量名一个不改**（仍是
 * `--background`／`--foreground`…），只换同一组 token 的值。这不是第二套 token，
 * 是同一套 token 的暗色值映射。
 *
 * ## 为什么不跟随系统
 * 主题是**用户显式选择**且要记住；系统偏好会引入第三种状态（且与「浅色缺省」冲突）。
 * 缺省仍是亮色（主题契约的既有缺省）。
 *
 * ## 存储是外部输入
 * 读：坏值/空值/抛错一律回缺省；写：抛错只记日志、不阻断上屏（本次会话仍生效）。
 */

import { useCallback, useEffect, useState } from "react";

/** 本机存储键（与 `stardust.*` 族同前缀）。 */
export const THEME_STORAGE_KEY = "stardust.theme";

/** 同窗广播：偏好页改了主题，壳层/其它消费者立即同步（无需刷新）。 */
export const THEME_CHANGE_EVENT = "stardust:theme-change";

export type ThemeMode = "light" | "dark";

/** 缺省亮色（主题契约的既有缺省）。 */
export const DEFAULT_THEME_MODE: ThemeMode = "light";

/** 两档，顺序即界面顺序（亮在前）。 */
export const THEME_MODES: readonly ThemeMode[] = ["light", "dark"];

export const THEME_MODE_LABELS: Readonly<Record<ThemeMode, string>> = {
  light: "亮色",
  dark: "暗色",
};

/** 只取读写两格：测试可注入会抛错的替身；生产缺省 `window.localStorage`。 */
export type StorageLike = Pick<Storage, "getItem" | "setItem">;

export function isThemeMode(value: unknown): value is ThemeMode {
  return value === "light" || value === "dark";
}

/** 拿本机存储；隐私模式/被禁 cookie 时 `window.localStorage` 的**取属性**本身会抛。 */
function defaultStorage(): StorageLike | null {
  try {
    if (typeof window === "undefined") return null;
    return window.localStorage;
  } catch (error) {
    console.warn("[theme] 本机存储不可用，主题选择只在本次会话生效", error);
    return null;
  }
}

/** 读主题；坏值/空值/读写抛错一律回缺省（不白屏）。 */
export function readStoredThemeMode(storage: StorageLike | null = defaultStorage()): ThemeMode {
  if (storage === null) return DEFAULT_THEME_MODE;
  try {
    const raw = storage.getItem(THEME_STORAGE_KEY);
    return isThemeMode(raw) ? raw : DEFAULT_THEME_MODE;
  } catch (error) {
    console.warn("[theme] 读取主题偏好失败，按亮色处理", error);
    return DEFAULT_THEME_MODE;
  }
}

/** 写主题；存储不可用时只记日志（上屏仍由 `applyThemeMode` 负责，不静默失败）。 */
export function storeThemeMode(
  mode: ThemeMode,
  storage: StorageLike | null = defaultStorage(),
): void {
  if (storage === null) {
    console.warn("[theme] 本机存储不可用，主题选择无法记住");
    return;
  }
  try {
    storage.setItem(THEME_STORAGE_KEY, mode);
  } catch (error) {
    console.warn("[theme] 保存主题偏好失败（本次会话仍生效）", error);
  }
}

/** 只写 `data-theme`；颜色值全归 CSS token（JS 不碰任何 hex）。 */
export function applyThemeMode(mode: ThemeMode): void {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = mode;
}

/** 一次做完三件事：上屏、落盘、同窗广播。 */
export function setThemeMode(mode: ThemeMode): void {
  applyThemeMode(mode);
  storeThemeMode(mode);
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent<ThemeMode>(THEME_CHANGE_EVENT, { detail: mode }));
  }
}

export type ThemePreference = {
  readonly mode: ThemeMode;
  readonly setMode: (mode: ThemeMode) => void;
};

/** 组件侧读/写主题：首屏读存储并上屏；同窗事件与跨窗 storage 都同步。 */
export function useThemePreference(): ThemePreference {
  const [mode, setModeState] = useState<ThemeMode>(() => readStoredThemeMode());

  useEffect(() => {
    applyThemeMode(mode);
  }, [mode]);

  useEffect(() => {
    const sync = (event: Event): void => {
      // 同窗广播带 detail——存储不可用时也能同步（storage 事件读不到值）。
      if (event.type === THEME_CHANGE_EVENT) {
        const detail: unknown = (event as CustomEvent<unknown>).detail;
        if (isThemeMode(detail)) setModeState(detail);
        return;
      }
      // storage 事件：只认本键（key=null 是 clear()，也当主题变了）。
      if (event instanceof StorageEvent && event.key !== null && event.key !== THEME_STORAGE_KEY) {
        return;
      }
      setModeState(readStoredThemeMode());
    };
    window.addEventListener("storage", sync);
    window.addEventListener(THEME_CHANGE_EVENT, sync);
    return () => {
      window.removeEventListener("storage", sync);
      window.removeEventListener(THEME_CHANGE_EVENT, sync);
    };
  }, []);

  const setMode = useCallback((next: ThemeMode): void => {
    // 先落 state（同一帧内状态与 DOM 一致），再由 setThemeMode 上屏/落盘/广播。
    setModeState(next);
    setThemeMode(next);
  }, []);

  return { mode, setMode };
}
