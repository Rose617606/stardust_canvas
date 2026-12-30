"use strict";

/**
 * 通用主进程保险箱（Electron）—— 从原授权会话保险箱机制中抽出的**纯存储件**。
 *
 * ## 为什么必须在主进程
 * 渲染进程的 localStorage/sessionStorage/任何 JS 可读的持久层，XSS 都能读；
 * 长期凭据必须放在主进程保险箱：Windows 用 Electron `safeStorage`（DPAPI，
 * 绑定当前 Windows 用户），macOS Keychain / Linux libsecret 由 safeStorage 自理；
 * 落盘的是密文，文件权限 0600、tmp+rename 原子写。
 *
 * ## 不可用时
 * `safeStorage.isEncryptionAvailable()` 为 false（无钥匙串/策略禁用）⇒ **内存保险箱**：
 * 本次会话可用，重启要重配；**绝不回退明文磁盘**。
 *
 * ## 键前缀隔离
 * 同一套机制按调用方传入的 `keyPrefix` 分文件/分前缀使用，互不越权读写。
 */

const nodeFs = require("node:fs");
const path = require("node:path");

const VAULT_FILE_VERSION = 1;
const VAULT_KEY_PREFIX = "stardust.secure.";

function isAllowedVaultKey(key, keyPrefix) {
  return (
    typeof key === "string" &&
    key.startsWith(keyPrefix) &&
    key.length <= 200
  );
}

function safeWarn(logger, message, error) {
  try {
    if (error === undefined) logger.warn(message);
    else logger.warn(message, error);
  } catch {
    // 日志器坏了不影响主流程。
  }
}

function safeError(logger, message, error) {
  try {
    logger.error(message, error);
  } catch {
    // 同上。
  }
}

/**
 * 建一个主进程保险箱。
 * `safeStorage` 与 `fsImpl` 注入是为了单测（`node --test` 里没有 Electron）。
 */
function createSecureVault({
  filePath,
  safeStorage,
  fsImpl = nodeFs,
  logger = console,
  keyPrefix = VAULT_KEY_PREFIX,
}) {
  if (typeof keyPrefix !== "string" || keyPrefix.trim() === "") {
    throw new TypeError("keyPrefix 必须是非空字符串");
  }
  const resolvedKeyPrefix = keyPrefix;
  let entries = null;

  function encryptionAvailable() {
    try {
      if (
        safeStorage === null ||
        typeof safeStorage !== "object" ||
        typeof safeStorage.isEncryptionAvailable !== "function" ||
        safeStorage.isEncryptionAvailable() !== true
      ) {
        return false;
      }
      // Linux 无 keyring 时 safeStorage 会退成 basic_text（可逆混淆，不是加密）——
      // 那不算“加密存储”，按不可用处理（只存内存，不落盘）。
      if (typeof safeStorage.getSelectedStorageBackend === "function") {
        if (safeStorage.getSelectedStorageBackend() === "basic_text") return false;
      }
      return true;
    } catch (error) {
      safeWarn(logger, "[secure-vault] 查 safeStorage 可用性失败", error);
      return false;
    }
  }

  function load() {
    if (entries !== null) return entries;
    entries = new Map();
    if (!encryptionAvailable()) {
      safeWarn(
        logger,
        "[secure-vault] safeStorage 不可用——凭据只存内存，重启需重新配置（不落明文）",
      );
      return entries;
    }
    let encrypted;
    try {
      encrypted = fsImpl.readFileSync(filePath);
    } catch (error) {
      if (error?.code !== "ENOENT") {
        safeWarn(logger, "[secure-vault] 读保险箱失败，按空处理", error);
      }
      return entries;
    }
    try {
      const plaintext = safeStorage.decryptString(encrypted);
      const parsed = JSON.parse(String(plaintext));
      const rawEntries =
        parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)
          ? parsed.entries
          : null;
      if (rawEntries === null || typeof rawEntries !== "object") return entries;
      for (const [key, value] of Object.entries(rawEntries)) {
        if (isAllowedVaultKey(key, resolvedKeyPrefix) && typeof value === "string") {
          entries.set(key, value);
        }
      }
    } catch (error) {
      safeWarn(logger, "[secure-vault] 解密/解析保险箱失败，按空处理", error);
    }
    return entries;
  }

  function persist() {
    if (!encryptionAvailable()) return false;
    let encrypted;
    try {
      const plaintext = JSON.stringify({
        version: VAULT_FILE_VERSION,
        entries: Object.fromEntries(load()),
      });
      encrypted = safeStorage.encryptString(plaintext);
    } catch (error) {
      safeError(logger, "[secure-vault] 加密失败", error);
      return false;
    }
    try {
      fsImpl.mkdirSync(path.dirname(filePath), { recursive: true, mode: 0o700 });
      const tempPath = `${filePath}.tmp-${process.pid}-${Date.now()}`;
      fsImpl.writeFileSync(tempPath, encrypted, { mode: 0o600 });
      fsImpl.renameSync(tempPath, filePath);
      return true;
    } catch (error) {
      safeError(logger, "[secure-vault] 写保险箱失败（本次会话仍在内存）", error);
      return false;
    }
  }

  return {
    get(key) {
      if (!isAllowedVaultKey(key, resolvedKeyPrefix)) return null;
      return load().get(key) ?? null;
    },
    set(key, value) {
      if (!isAllowedVaultKey(key, resolvedKeyPrefix) || typeof value !== "string") return false;
      load().set(key, value);
      return persist();
    },
    remove(key) {
      if (!isAllowedVaultKey(key, resolvedKeyPrefix)) return false;
      const existed = load().delete(key);
      persist();
      return existed;
    },
    clear() {
      load().clear();
      persist();
    },
    isPersistent() {
      return encryptionAvailable();
    },
    filePath,
  };
}

module.exports = {
  VAULT_KEY_PREFIX,
  createSecureVault,
};
