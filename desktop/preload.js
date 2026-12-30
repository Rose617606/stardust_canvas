"use strict";

/**
 * 桌面壳的唯一桥面：只暴露只读运行时版本、路径点选、**授权保险箱**，以及
 * **用系统浏览器打开 ComfyUI 编辑器**（P-465）。
 *
 * Why 只开这几格：页面（web/src）真正缺的系统能力只有——
 *   1. 读用户刚选中的文件在本机的绝对路径（标准 File API 刻意不给）；
 *   2. 开系统「选文件夹」对话框（浏览器只有 webkitdirectory，且同样拿不到目录绝对路径）；
 *   3. 让主进程用 safeStorage/DPAPI 保管 refresh 票（渲染层任何 JS 可读的持久层都不放）；
 *   4. 用系统默认浏览器打开本机 ComfyUI 前端（壳的 setWindowOpenHandler 拒绝新窗口，
 *      `window.open` 在壳里拿不到窗口；地址白名单在主进程）。
 * 其余 require / process / fs 一律不暴露；contextIsolation: true、nodeIntegration: false 不变。
 * ★ 授权桥**没有 getItem**：渲染层只能“存票/换票/登出/问有没有会话”，拿不到 refresh 明文。
 *
 * Why 文件路径走 `webUtils.getPathForFile` 而不是 `File.path`：Electron 32 起移除了
 * File.path 扩展，官方替代就是 webUtils.getPathForFile（见 electron.d.ts 的 WebUtils）。
 * 它必须在本进程（预加载）里对 File 对象求值，再把字符串交回主世界。
 */

const { contextBridge, ipcRenderer, webUtils } = require("electron");

const APP_BRIDGE_NAME = "stardustDesktop";

// 与 `desktop/main.js` 的 `PICK_DIRECTORY_CHANNEL` 同值。
// Why 只能两处同值：sandbox 预加载不能 require 本地模块，抽不了共用常量；
// 改一处必须同时改另一处（`main.js` 的同名常量注释也指回本行）。
const PICK_DIRECTORY_CHANNEL = "stardust:pick-directory";
// 导出归档的保存框频道（P-140b；与 `main.js` 的 `PICK_SAVE_FILE_CHANNEL` 同值）。
const PICK_SAVE_FILE_CHANNEL = "stardust:pick-save-file";
// 打开 ComfyUI 编辑器的系统浏览器频道（P-465；与 `main.js` 的
// `OPEN_COMFYUI_EDITOR_CHANNEL` 同值）。主进程负责地址白名单（只认本机回环）。
const OPEN_COMFYUI_EDITOR_CHANNEL = "stardust:open-comfyui-editor";

// 模型凭据桥频道（P-412 lane 1；与 `desktop/credentialBroker.js` 的
// `CREDENTIAL_BROKER_CHANNELS` 同值）。同样不能 require 本地模块，只能两处同值。
// ★ 只有 status/save/clear：**没有 getKey/getSecret**——解密只发生在主进程内。
const CREDENTIAL_BROKER_CHANNELS = Object.freeze({
  status: "stardust:credential-broker:status",
  save: "stardust:credential-broker:save",
  clear: "stardust:credential-broker:clear",
});

/** 把候选值收敛成「非空路径字符串」；否则 null——不拿空串冒充路径。 */
function normalizePath(candidate) {
  if (typeof candidate !== "string") {
    return null;
  }
  return candidate.trim() === "" ? null : candidate;
}

/**
 * 读一个文件在本机的绝对路径。
 * 取不到（JS 构造的 File、非 File 入参）→ null；异常只记日志，不把错误抛回页面。
 */
function readFilePath(file) {
  try {
    const filePath = normalizePath(webUtils.getPathForFile(file));
    if (filePath === null) {
      console.warn("[desktop/preload] webUtils 未返回文件绝对路径（可能不是磁盘上的文件）");
    }
    return filePath;
  } catch (error) {
    // Why 不抛：桥是页面点选流程的增强，读不到时页面应继续走既有回退（File.path/手打）。
    console.warn(`[desktop/preload] 读取文件绝对路径失败：${String(error)}`);
    return null;
  }
}

contextBridge.exposeInMainWorld(
  APP_BRIDGE_NAME,
  Object.freeze({
    versions: Object.freeze({
      electron: process.versions.electron,
      chrome: process.versions.chrome,
      node: process.versions.node,
    }),
    /** 文件点选：选中后把 File 交回来换绝对路径（同步；读不到 → null）。 */
    getPathForFile: (file) => readFilePath(file),
    /** 目录点选：主进程开系统对话框，返回目录绝对路径（取消 → null）。 */
    pickDirectory: () => ipcRenderer.invoke(PICK_DIRECTORY_CHANNEL),
    /** 导出归档的保存框：返回 .zip 目标绝对路径（取消 → null）。 */
    pickSaveFile: () => ipcRenderer.invoke(PICK_SAVE_FILE_CHANNEL),
    /**
     * 用系统默认浏览器打开本机 ComfyUI 前端（P-465）：成功 → true，地址不合格/打开失败 → false。
     * ★ 地址白名单在主进程（只认 http(s) + 本机回环 + 根路径）；这里不做任何透传判断。
     */
    openComfyUiEditor: (url) => ipcRenderer.invoke(OPEN_COMFYUI_EDITOR_CHANNEL, url),
    /**
     * 模型凭据（P-412 lane 1）：只暴露「问配置状态 / 保存 / 清除」。
     * ★ 没有读取口：status 只回**非密钥元数据**（configured ＋ provider/baseUrl/轨名），
     *   **任何路径都不回 apiKey/尾号**。
     */
    credentialBroker: Object.freeze({
      status: () => ipcRenderer.invoke(CREDENTIAL_BROKER_CHANNELS.status),
      save: (payload) => ipcRenderer.invoke(CREDENTIAL_BROKER_CHANNELS.save, payload),
      clear: (target) => ipcRenderer.invoke(CREDENTIAL_BROKER_CHANNELS.clear, target),
    }),
  }),
);
