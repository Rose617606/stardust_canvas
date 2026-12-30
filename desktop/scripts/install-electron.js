"use strict";

/**
 * Electron 44 起二进制改为「首次使用时下载」，`npm install` 本身不再触发。
 * 本脚本把它补回安装期，并固定国内镜像（GitHub Releases 在当前网络不可达）。
 *
 * 覆盖方式：设置环境变量 ELECTRON_MIRROR（如官方源或内网镜像）。
 */

const { spawnSync } = require("node:child_process");

const DEFAULT_ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/";

const electronMirror = process.env.ELECTRON_MIRROR || DEFAULT_ELECTRON_MIRROR;
const installScriptPath = require.resolve("electron/install.js");

const result = spawnSync(process.execPath, [installScriptPath], {
  stdio: "inherit",
  env: { ...process.env, ELECTRON_MIRROR: electronMirror },
});

if (result.error !== undefined) {
  console.error(`[desktop/postinstall] 启动 Electron 安装脚本失败：${String(result.error)}`);
  process.exit(1);
}

if (result.status !== 0) {
  console.error(`[desktop/postinstall] Electron 二进制安装失败，退出码=${String(result.status)}`);
  process.exit(result.status === null ? 1 : result.status);
}

console.log(`[desktop/postinstall] Electron 二进制就绪（mirror=${electronMirror}）`);
