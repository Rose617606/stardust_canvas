/** P-465：从渲染层打开 ComfyUI 前端（桌面壳走系统浏览器，纯浏览器走新窗口）。
 *
 * 现场：壳（`desktop/main.js` 的 `createMainWindow`）用 `setWindowOpenHandler` 对新窗口
 * 一律 deny。页面原先「先同步开 `about:blank`，等探活后 `location.replace`」在 Electron
 * 里拿到的就是 `null` ⇒ 上屏「浏览器拦住了新窗口」。
 *
 * 桌面桥（`desktop/preload.js` 的 `openComfyUiEditor`）把这一跳交给主进程
 * `shell.openExternal`——不依赖弹窗放行；地址白名单也在主进程（只认本机回环）。
 * 纯浏览器没有这格，继续走「用户手势里先开空白窗」的老路（见 `ComfyUiLibraryPanel`）。
 */

/** 桌面桥暴露的最小面；纯浏览器里 `window.stardustDesktop` 整格不存在。 */
interface ComfyUiEditorDesktopBridge {
  openComfyUiEditor?: (url: string) => unknown;
}

function desktopBridge(): ComfyUiEditorDesktopBridge | null {
  const candidate = (window as Window & { stardustDesktop?: unknown }).stardustDesktop;
  if (typeof candidate !== "object" || candidate === null) {
    return null;
  }
  return candidate as ComfyUiEditorDesktopBridge;
}

/** 当前环境有没有「系统浏览器打开」这一格（点按钮时判一次，决定要不要预开空白窗）。 */
export function hasComfyUiEditorDesktopBridge(): boolean {
  return typeof desktopBridge()?.openComfyUiEditor === "function";
}

/**
 * 交给主进程用系统浏览器打开；回执只认严格 `true`。
 * 失败（桥异形 / IPC 拒绝 / 抛错）→ false，由调用方给可点裸链兜底，**不冒充已打开**。
 */
export async function openComfyUiEditorInSystemBrowser(url: string): Promise<boolean> {
  const open = desktopBridge()?.openComfyUiEditor;
  if (typeof open !== "function") {
    return false;
  }
  try {
    return (await open(url)) === true;
  } catch (error) {
    // Why 不抛：桥只是打开方式的增强；失败要让页面落到「可点链接」兜底，而不是崩掉。
    console.warn("[ComfyUi] 系统浏览器打开 ComfyUI 失败，退回可点链接", error);
    return false;
  }
}
