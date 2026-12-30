/** 入口「助手」悬浮钮的位置记忆（拖完位置要留住）。
 *
 * 同一口径＝`shell/preferences/themePreference.ts`：`stardust.*` 键名族、`StorageLike`
 * 注入（测试可替身）、读坏值回缺省、写失败只记日志（本次会话仍生效）。缺省位
 * 不落在本文件——无存储值时组件回 legacy 的 CSS `top-3 right-3`，由样式层给。
 */

/** 本机存储键（与 `stardust.*` 族同前缀）。 */
export const CHAT_LAUNCHER_STORAGE_KEY = "stardust.chat-launcher-position";

/** 拖≠点的位移阈值（px）：pointer 位移没超过它不算拖拽，尾随 click 照常开面板。 */
export const LAUNCHER_DRAG_THRESHOLD_PX = 4;

export interface LauncherPosition {
  readonly left: number;
  readonly top: number;
}

/** 二维尺寸：定位容器（bounds）与按钮自身（size）共用同形。 */
export interface LauncherRect {
  readonly width: number;
  readonly height: number;
}

/** 只取读写删三格：测试可注入会抛错的替身；生产缺省 `window.localStorage`。 */
export type LauncherStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;

/** 形状校验：只认非负有限数（存储是外部输入，坏值一律当"没有"）。 */
export function isLauncherPosition(value: unknown): value is LauncherPosition {
  if (typeof value !== "object" || value === null) return false;
  const record = value as Record<string, unknown>;
  return (
    typeof record.left === "number" &&
    Number.isFinite(record.left) &&
    record.left >= 0 &&
    typeof record.top === "number" &&
    Number.isFinite(record.top) &&
    record.top >= 0
  );
}

/** 拿本机存储；隐私模式/被禁 cookie 时 `window.localStorage` 的**取属性**本身会抛。 */
function defaultStorage(): LauncherStorage | null {
  try {
    if (typeof window === "undefined") return null;
    return window.localStorage;
  } catch (error) {
    console.warn(
      "[chat-launcher] 本机存储不可用，按钮位置只在本次会话生效",
      error,
    );
    return null;
  }
}

/** 读位置；无值/坏 JSON/形状不对/读写抛错一律回 null（回 legacy 缺省位，不白屏）。 */
export function readStoredLauncherPosition(
  storage: LauncherStorage | null = defaultStorage(),
): LauncherPosition | null {
  if (storage === null) return null;
  try {
    const raw = storage.getItem(CHAT_LAUNCHER_STORAGE_KEY);
    if (raw === null || raw === "") return null;
    const parsed: unknown = JSON.parse(raw);
    return isLauncherPosition(parsed) ? { left: parsed.left, top: parsed.top } : null;
  } catch (error) {
    console.warn("[chat-launcher] 读取按钮位置失败，回缺省位", error);
    return null;
  }
}

/** 写位置；存储不可用只记日志（state 已生效，本次会话内位置不丢）。 */
export function storeLauncherPosition(
  position: LauncherPosition,
  storage: LauncherStorage | null = defaultStorage(),
): void {
  if (storage === null) {
    console.warn("[chat-launcher] 本机存储不可用，按钮位置无法记住");
    return;
  }
  try {
    storage.setItem(CHAT_LAUNCHER_STORAGE_KEY, JSON.stringify(position));
  } catch (error) {
    console.warn("[chat-launcher] 保存按钮位置失败（本次会话仍生效）", error);
  }
}

/** 把位置钳进定位容器（画布根）内，取整像素。
 *  Why 0 下限/容差：容器比钮还小（jsdom 或极端压缩窗）时 `max*` 为负会倒转区间，
 *  退化成贴 0——钮仍可点，不抛、不闪。 */
export function clampLauncherPosition(
  position: LauncherPosition,
  bounds: LauncherRect,
  size: LauncherRect,
): LauncherPosition {
  const maxLeft = Math.max(0, bounds.width - size.width);
  const maxTop = Math.max(0, bounds.height - size.height);
  const clampAxis = (value: number, max: number): number =>
    Math.min(Math.max(0, Math.round(value)), max);
  return { left: clampAxis(position.left, maxLeft), top: clampAxis(position.top, maxTop) };
}

/** UX-01：独立纯函数——把位置钳进容器；null 回 null（无拖拽记录时用 CSS 缺省位）。 */
export function clampLauncherPositionToContainer(
  position: LauncherPosition | null,
  bounds: LauncherRect,
  size: LauncherRect,
): LauncherPosition | null {
  if (position === null) return null;
  return clampLauncherPosition(position, bounds, size);
}

/** UX-01：清掉存储位置（"恢复默认位置"）——清完组件回 CSS 缺省位。 */
export function clearStoredLauncherPosition(
  storage: LauncherStorage | null = defaultStorage(),
): void {
  if (storage === null) {
    console.warn("[chat-launcher] 本机存储不可用，按钮位置无法复位");
    return;
  }
  try {
    storage.removeItem(CHAT_LAUNCHER_STORAGE_KEY);
  } catch (error) {
    console.warn("[chat-launcher] 清除按钮位置失败", error);
  }
}
