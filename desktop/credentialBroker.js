"use strict";

/**
 * 模型凭据保险箱（Electron 主进程）— P-412 lane 1。
 *
 * ## 为什么在主进程
 * 助手 provider key 与 MiniMax 云轨 key 都是长期凭据；渲染层任何 JS 可读的持久层
 * （localStorage / IndexedDB / 明文文件）一旦被 XSS 拿到就等于泄露。本件复用
 * `credentialVault.js` 的保险箱机制（Windows safeStorage/DPAPI，macOS Keychain，
 * Linux libsecret），落盘是密文：
 *
 *     %APPDATA%\StardustCanvas\credentials\providers.bin
 *
 * 文件 0600、目录 0700、tmp+rename 原子写。safeStorage 不可用 ⇒ **只存内存、
 * 不回退明文**（与授权保险箱同一条硬规则）。
 *
 * ## 渲染层零密钥
 * preload 只暴露 `status() / save(payload) / clear(target)`：
 *   - `status()` 回**非密钥元数据**：`configured` 与 provider 的 id/name/protocol/
 *     baseUrl/models/defaultModel、MiniMax 的 baseUrl 与三条轨名；**任何路径都不含
 *     apiKey/secret/token**（含尾号）。面板靠这份元数据预填，避免“只换 key 保存”
 *     把 baseUrl 与云轨整条覆盖回默认（P-412 静默覆盖写修复）；
 *   - `save` 收明文（用户刚输入），主进程加密后落盘；
 *   - `clear` 按 target 删除。
 * **没有 getKey/getSecret/getItem**：解密只发生在主进程内，供 spawn 子进程时注入 env。
 *
 * ## 两种读取面（不可混用）
 *   - `status()`：非密钥元数据，唯一可跨 IPC 去渲染层的面；
 *   - `readAssistantCredentials` / `readMinimaxCredentials`：**含 apiKey 的全量记录**，
 *     只给主进程 spawn / env 注入用，禁止挂到 broker 或 preload 上。
 *
 * ## 两类条目
 *   - `stardust.credential.assistant`：`{id,name,protocol,baseUrl,models,defaultModel,apiKey}`
 *   - `stardust.credential.minimax`：`{apiKey, baseUrl?, asrProvider?, ttsProvider?, mediaEditProvider?}`
 *
 * ## 生效方式（v1）
 * 保存/清除后返回 `restartRequired:true` 与一句「重启应用后生效」；本版**不做热更新**
 * （不重写运行中的 opencode 配置、不 PATCH 后端 env）。
 */

const { createSecureVault } = require("./credentialVault.js");
// 轨名取值域的唯一事实源在 `backend.js`（它对着 Python 的 env 词汇表）；
// 本件只做存储前校验，不另抄一份名单。
const { MINIMAX_TRACK_VALUES, normalizeBaseUrl } = require("./backend.js");

const CREDENTIAL_VAULT_KEY_PREFIX = "stardust.credential.";
const ASSISTANT_CREDENTIAL_KEY = `${CREDENTIAL_VAULT_KEY_PREFIX}assistant`;
const MINIMAX_CREDENTIAL_KEY = `${CREDENTIAL_VAULT_KEY_PREFIX}minimax`;

/** target → 保险箱键。白名单即产品允许保存的两类凭据。 */
const CREDENTIAL_TARGETS = Object.freeze({
  assistant: ASSISTANT_CREDENTIAL_KEY,
  minimax: MINIMAX_CREDENTIAL_KEY,
});

const CREDENTIAL_BROKER_CHANNELS = Object.freeze({
  status: "stardust:credential-broker:status",
  save: "stardust:credential-broker:save",
  clear: "stardust:credential-broker:clear",
});

/**
 * 助手 provider 协议 → opencode 的 npm 适配器包。
 * Why 用同一张表校验与派生：协议名是存档值，npm 包是消费值；两处各写一份会漂。
 */
const ASSISTANT_PROVIDER_NPM_PACKAGES = Object.freeze({
  "openai-compatible": "@ai-sdk/openai-compatible",
  anthropic: "@ai-sdk/anthropic",
});

const ERROR_CODE_INVALID_TARGET = "INVALID_TARGET";
const ERROR_CODE_INVALID_PAYLOAD = "INVALID_PAYLOAD";
const ERROR_CODE_FORBIDDEN = "FORBIDDEN";
const ERROR_CODE_BROKER = "BROKER_ERROR";
const RESTART_NOTICE = "重启应用后生效";

// 凭据是用户粘贴的文本：超长/带换行的值通常是粘贴事故或 header 注入尝试，直接拒绝。
const MAX_SECRET_LENGTH = 4096;
const MAX_PROVIDER_NAME_LENGTH = 200;
const MAX_MODEL_COUNT = 100;
const MAX_MODEL_ID_LENGTH = 200;
// provider id 会进 `provider/model` 引用与 JSON 键：只收配置安全的字符集。
const PROVIDER_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

function failure(code, message) {
  return { ok: false, code, message };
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

function isPlainObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** provider id 校验与派生共用：它会进 JSON 键与 `provider/model` 引用。 */
function isValidProviderId(value) {
  return typeof value === "string" && PROVIDER_ID_PATTERN.test(value.trim());
}

/** 密文值只接受非空、有限长、不含换行的字符串；错误文案不回声值。 */
function isSafeSecret(value) {
  return (
    typeof value === "string" &&
    value.trim() !== "" &&
    value.length <= MAX_SECRET_LENGTH &&
    !/[\r\n]/.test(value)
  );
}

/** 可选表单项：undefined/null/空串 都按“没填”处理（表单留空是常态）。 */
function isAbsentOptional(value) {
  return value === undefined || value === null || value === "";
}

function sanitizeAssistantValue(value) {
  if (!isPlainObject(value)) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "assistant 凭据必须是对象");
  }
  const rawId = value.id;
  if (!isValidProviderId(rawId)) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 id 不合法");
  }
  const rawName = value.name;
  if (
    typeof rawName !== "string" ||
    rawName.trim() === "" ||
    rawName.trim().length > MAX_PROVIDER_NAME_LENGTH
  ) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 name 必须是非空字符串");
  }
  if (
    typeof value.protocol !== "string" ||
    !Object.prototype.hasOwnProperty.call(ASSISTANT_PROVIDER_NPM_PACKAGES, value.protocol)
  ) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 protocol 不受支持");
  }
  const baseUrl = normalizeBaseUrl(value.baseUrl);
  if (baseUrl === null) {
    return failure(
      ERROR_CODE_INVALID_PAYLOAD,
      "凭据字段 baseUrl 必须是 https 或本机回环 http 地址",
    );
  }
  if (!Array.isArray(value.models) || value.models.length === 0) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 models 必须是非空数组");
  }
  if (value.models.length > MAX_MODEL_COUNT) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 models 数量超出上限");
  }
  const models = [];
  for (const model of value.models) {
    if (
      typeof model !== "string" ||
      model.trim() === "" ||
      model.trim().length > MAX_MODEL_ID_LENGTH
    ) {
      return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 models 每一项都必须是非空字符串");
    }
    models.push(model.trim());
  }
  if (new Set(models).size !== models.length) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 models 不许重复");
  }
  const rawDefaultModel = value.defaultModel;
  if (typeof rawDefaultModel !== "string" || rawDefaultModel.trim() === "") {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 defaultModel 必须是非空字符串");
  }
  const defaultModel = rawDefaultModel.trim();
  if (!models.includes(defaultModel)) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 defaultModel 必须在 models 里");
  }
  if (!isSafeSecret(value.apiKey)) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 apiKey 必须是非空字符串");
  }
  return {
    ok: true,
    value: {
      id: rawId.trim(),
      name: rawName.trim(),
      protocol: value.protocol,
      baseUrl,
      models,
      defaultModel,
      apiKey: value.apiKey.trim(),
    },
  };
}

function sanitizeMinimaxValue(value) {
  if (!isPlainObject(value)) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "minimax 凭据必须是对象");
  }
  if (!isSafeSecret(value.apiKey)) {
    return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 apiKey 必须是非空字符串");
  }
  const sanitized = { apiKey: value.apiKey.trim() };

  if (!isAbsentOptional(value.baseUrl)) {
    if (typeof value.baseUrl !== "string") {
      return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据字段 baseUrl 必须是字符串");
    }
    const baseUrl = normalizeBaseUrl(value.baseUrl);
    if (baseUrl === null) {
      return failure(
        ERROR_CODE_INVALID_PAYLOAD,
        "凭据字段 baseUrl 必须是 https 或本机回环 http 地址",
      );
    }
    sanitized.baseUrl = baseUrl;
  }

  for (const field of Object.keys(MINIMAX_TRACK_VALUES)) {
    const rawValue = value[field];
    if (isAbsentOptional(rawValue)) continue;
    if (
      typeof rawValue !== "string" ||
      !MINIMAX_TRACK_VALUES[field].includes(rawValue)
    ) {
      return failure(ERROR_CODE_INVALID_PAYLOAD, `凭据字段 ${field} 不受支持`);
    }
    sanitized[field] = rawValue;
  }
  return { ok: true, value: sanitized };
}

function sanitizerForTarget(target) {
  return target === "assistant" ? sanitizeAssistantValue : sanitizeMinimaxValue;
}

function targetKey(target) {
  return Object.prototype.hasOwnProperty.call(CREDENTIAL_TARGETS, target)
    ? CREDENTIAL_TARGETS[target]
    : null;
}

/**
 * 读一条已存凭据并重新校验（历史版本/手改过的文件可能不符合当前 schema）。
 * 解析失败只记日志并回 null——不把损坏内容带进子进程 env。
 */
function readStoredValue(vault, key, sanitizer, logger) {
  const raw = vault.get(key);
  if (typeof raw !== "string") return null;
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch {
    // ★ 不把 JSON.parse 的 error 交给日志：V8 的解析错误会带输入片段，
    //   而输入就是解出来的凭据 JSON（含 apiKey）。只记“哪一条坏了”。
    safeWarn(logger, `[credential-broker] ${key} 不是合法 JSON，按未配置处理`);
    return null;
  }
  const sanitized = sanitizer(parsed);
  if (!sanitized.ok) {
    safeWarn(logger, `[credential-broker] ${key} 结构无效，按未配置处理`);
    return null;
  }
  return sanitized.value;
}

/** 绑死凭据前缀的保险箱工厂：调用方不必记 `keyPrefix`，避免误用 license 前缀。 */
function createCredentialVault(options = {}) {
  return createSecureVault({
    ...options,
    keyPrefix: CREDENTIAL_VAULT_KEY_PREFIX,
  });
}

/** 主进程内读助手凭据（provider 与 key 分开交，key 只进 spawn env）。 */
function readAssistantCredentials(vault, logger = console) {
  const value = readStoredValue(
    vault,
    ASSISTANT_CREDENTIAL_KEY,
    sanitizeAssistantValue,
    logger,
  );
  if (value === null) return null;
  const { apiKey, ...provider } = value;
  return { provider, defaultModel: value.defaultModel, apiKey };
}

/** 主进程内读 MiniMax 凭据（交给 `buildBackendEnv` 的 credentials 参数）。 */
function readMinimaxCredentials(vault, logger = console) {
  return readStoredValue(vault, MINIMAX_CREDENTIAL_KEY, sanitizeMinimaxValue, logger);
}

/**
 * status() 的未配置形态：键集必须完整（面板按字段名取值），值全为 null。
 * Why 冻结：这是跨 IPC 的共享常量，冻结后任何消费者都改不坏它。
 */
const EMPTY_ASSISTANT_STATUS = Object.freeze({
  configured: false,
  id: null,
  name: null,
  protocol: null,
  baseUrl: null,
  models: null,
  defaultModel: null,
});
const EMPTY_MINIMAX_STATUS = Object.freeze({
  configured: false,
  baseUrl: null,
  asrProvider: null,
  ttsProvider: null,
  mediaEditProvider: null,
});

/**
 * 已存助手记录 → status 可见元数据。
 * ★ 逐格点名，绝不 spread 整条记录：sanitize 结果含 apiKey，spread 会把密钥带上 IPC。
 */
function assistantStatusMetadata(value) {
  if (value === null) return { ...EMPTY_ASSISTANT_STATUS };
  return {
    configured: true,
    id: value.id,
    name: value.name,
    protocol: value.protocol,
    baseUrl: value.baseUrl,
    models: value.models,
    defaultModel: value.defaultModel,
  };
}

/** 已存 MiniMax 记录 → status 可见元数据（可选字段按存储原样，缺了就是 null）。 */
function minimaxStatusMetadata(value) {
  if (value === null) return { ...EMPTY_MINIMAX_STATUS };
  return {
    configured: true,
    baseUrl: value.baseUrl ?? null,
    asrProvider: value.asrProvider ?? null,
    ttsProvider: value.ttsProvider ?? null,
    mediaEditProvider: value.mediaEditProvider ?? null,
  };
}

/**
 * 渲染层可见的凭据 Broker：只有 status/save/clear。
 * 解密读取不在这个对象上——那两条只在主进程模块级函数里。
 *
 * `status()` 回体（**非密钥**，provider 字段平铺，未配置时值为 null）：
 *   `{ assistant: { configured, id, name, protocol, baseUrl, models, defaultModel },
 *      minimax: { configured, baseUrl, asrProvider, ttsProvider, mediaEditProvider } }`
 *
 * `save` 的载荷形状（后续模型台 UI 按此对接）：
 *   `save({ target: "assistant", value: { id, name, protocol, baseUrl, models,
 *     defaultModel, apiKey } })`
 *   `save({ target: "minimax", value: { apiKey, baseUrl?, asrProvider?,
 *     ttsProvider?, mediaEditProvider? } })`
 */
function createCredentialBroker({ vault, logger = console } = {}) {
  if (
    vault === null ||
    typeof vault !== "object" ||
    typeof vault.get !== "function" ||
    typeof vault.set !== "function" ||
    typeof vault.remove !== "function"
  ) {
    throw new TypeError("credential broker 需要可用的保险箱实例");
  }

  function status() {
    return {
      assistant: assistantStatusMetadata(
        readStoredValue(vault, ASSISTANT_CREDENTIAL_KEY, sanitizeAssistantValue, logger),
      ),
      minimax: minimaxStatusMetadata(
        readStoredValue(vault, MINIMAX_CREDENTIAL_KEY, sanitizeMinimaxValue, logger),
      ),
    };
  }

  function save(payload) {
    if (!isPlainObject(payload)) {
      return failure(ERROR_CODE_INVALID_PAYLOAD, "凭据保存请求必须是对象");
    }
    const key = targetKey(payload.target);
    if (key === null) {
      return failure(ERROR_CODE_INVALID_TARGET, "不支持的凭据目标");
    }
    const sanitized = sanitizerForTarget(payload.target)(payload.value);
    if (!sanitized.ok) return sanitized;
    const persisted = vault.set(key, JSON.stringify(sanitized.value));
    if (!persisted) {
      // 内存模式不是失败：本次会话可用，重启后要重填。
      safeWarn(logger, `[credential-broker] ${payload.target} 凭据只存内存（safeStorage 不可用）`);
    }
    return {
      ok: true,
      persistent: persisted,
      restartRequired: true,
      notice: RESTART_NOTICE,
    };
  }

  function clear(target) {
    const key = targetKey(target);
    if (key === null) {
      return failure(ERROR_CODE_INVALID_TARGET, "不支持的凭据目标");
    }
    vault.remove(key);
    return { ok: true, restartRequired: true, notice: RESTART_NOTICE };
  }

  return { status, save, clear };
}

/** 注册三格 IPC；与授权保险箱同一套 fail-closed 口径（未给校验 ⇒ 全部拒绝）。 */
function registerCredentialBrokerIpc({
  ipcMain,
  broker,
  logger = console,
  isTrustedSender,
}) {
  if (ipcMain === undefined || typeof ipcMain.handle !== "function") {
    safeWarn(logger, "[credential-broker] 缺 ipcMain：凭据桥未注册（设置面不可用）");
    return false;
  }
  const trusted = typeof isTrustedSender === "function" ? isTrustedSender : () => false;
  if (typeof isTrustedSender !== "function") {
    safeWarn(logger, "[credential-broker] 未提供 isTrustedSender：所有凭据 IPC 请求将被拒绝");
  }
  const wrap = (handler) => async (event, payload) => {
    try {
      if (trusted(event) !== true) {
        return failure(ERROR_CODE_FORBIDDEN, "拒绝非主窗口的凭据请求");
      }
      return await handler(payload);
    } catch (error) {
      // ★ 只记异常类型：处理链路上可能持有解密值，error.message 不许进日志。
      safeWarn(
        logger,
        `[credential-broker] IPC 处理失败（${error?.name ?? "Error"}；详情省略，避免凭据入日志）`,
      );
      return failure(ERROR_CODE_BROKER, "凭据保险箱操作失败");
    }
  };
  try {
    ipcMain.handle(CREDENTIAL_BROKER_CHANNELS.status, wrap(() => broker.status()));
    ipcMain.handle(CREDENTIAL_BROKER_CHANNELS.save, wrap((payload) => broker.save(payload)));
    ipcMain.handle(CREDENTIAL_BROKER_CHANNELS.clear, wrap((target) => broker.clear(target)));
    return true;
  } catch (error) {
    safeError(logger, "[credential-broker] 注册凭据 IPC 失败", error);
    return false;
  }
}

module.exports = {
  ASSISTANT_CREDENTIAL_KEY,
  ASSISTANT_PROVIDER_NPM_PACKAGES,
  CREDENTIAL_BROKER_CHANNELS,
  CREDENTIAL_VAULT_KEY_PREFIX,
  MINIMAX_CREDENTIAL_KEY,
  RESTART_NOTICE,
  createCredentialBroker,
  createCredentialVault,
  isValidProviderId,
  readAssistantCredentials,
  readMinimaxCredentials,
  registerCredentialBrokerIpc,
};
