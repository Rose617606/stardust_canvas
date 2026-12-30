"use strict";

/**
 * 凭据保险箱 / Broker 的单元测试（node:test；假 safeStorage/fs/ipcMain）。
 *
 * 钉住的契约（P-412 lane 1）：
 *   1. 落盘是**密文**：文件字节不含 apiKey 明文；新实例能解回同一份配置。
 *   2. safeStorage 不可用 ⇒ 只存内存、**不写盘**（不回退明文）。
 *   3. 只接受白名单 target（assistant/minimax）；非白名单一律拒绝且不落盘。
 *   4. 渲染面只有 status/save/clear，**没有 getKey/getSecret/getItem**；
 *      status 只回 `{assistant:{configured}, minimax:{configured}}`，不回声密钥或尾号。
 *   5. 保险箱前缀可配：license 默认前缀拒绝 credential 键，credential 前缀拒绝 license 键。
 *   6. IPC 三频道；非信任发送方回 FORBIDDEN；未提供校验时 fail-closed。
 *
 * 测试只用假密钥（`sk-test-...`），不得出现真实凭据。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const {
  ASSISTANT_CREDENTIAL_KEY,
  CREDENTIAL_BROKER_CHANNELS,
  MINIMAX_CREDENTIAL_KEY,
  createCredentialBroker,
  readAssistantCredentials,
  readMinimaxCredentials,
  registerCredentialBrokerIpc,
} = require("../credentialBroker.js");
const { createSecureVault } = require("../credentialVault.js");
const { registerCredentialBroker, resolveCredentialVaultPath } = require("../main.js");

const CREDENTIAL_KEY_PREFIX = "stardust.credential.";
const VAULT_PATH = path.join("/tmp/credential-vault", "providers.bin");
const XOR_KEY = 0x5a;
const FAKE_ASSISTANT_KEY = "sk-test-assistant-0123456789";
const FAKE_MINIMAX_KEY = "sk-test-minimax-9876543210";

const ASSISTANT_PAYLOAD = Object.freeze({
  id: "acme",
  name: "Acme Cloud",
  protocol: "openai-compatible",
  baseUrl: "https://api.acme.test/v1",
  models: ["acme-chat", "acme-fast"],
  defaultModel: "acme-chat",
  apiKey: FAKE_ASSISTANT_KEY,
});

const MINIMAX_PAYLOAD = Object.freeze({
  apiKey: FAKE_MINIMAX_KEY,
  baseUrl: "https://api.minimax.cn",
  asrProvider: "platform",
  ttsProvider: "cloud",
  mediaEditProvider: "cloud",
});

/**
 * `status()` 的未配置元数据（e1 钉死的平铺键集）。
 * Why 用常量而不是每处手写：键集是本次契约的主角，散写一处漏一格就是假绿。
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

function fakeSafeStorage(available = true) {
  return {
    isEncryptionAvailable: () => available,
    encryptString: (plaintext) =>
      Buffer.from(
        Array.from(Buffer.from(String(plaintext), "utf8"), (byte) => byte ^ XOR_KEY),
      ),
    decryptString: (buffer) =>
      Buffer.from(Array.from(buffer, (byte) => byte ^ XOR_KEY)).toString("utf8"),
  };
}

function fakeFs() {
  const files = new Map();
  const calls = { mkdir: [], write: [], rename: [] };
  return {
    files,
    calls,
    readFileSync(filePath) {
      if (!files.has(filePath)) {
        const error = new Error("not found");
        error.code = "ENOENT";
        throw error;
      }
      return files.get(filePath);
    },
    mkdirSync(directory, options) {
      calls.mkdir.push({ directory, options });
    },
    writeFileSync(filePath, data, options) {
      calls.write.push({ filePath, options });
      files.set(filePath, Buffer.from(data));
    },
    renameSync(from, to) {
      calls.rename.push({ from, to });
      files.set(to, files.get(from));
      files.delete(from);
    },
  };
}

function silentLogger() {
  return { info() {}, warn() {}, error() {} };
}

function createCredentialVault(fsImpl, available = true) {
  return createSecureVault({
    filePath: VAULT_PATH,
    safeStorage: fakeSafeStorage(available),
    fsImpl,
    logger: silentLogger(),
    keyPrefix: CREDENTIAL_KEY_PREFIX,
  });
}

function makeIpcMain() {
  const handlers = new Map();
  return {
    handlers,
    ipcMain: {
      handle(channel, handler) {
        handlers.set(channel, handler);
      },
    },
  };
}

test("凭据保险箱：apiKey 落盘是密文（明文字节不出现），新实例能解回", () => {
  const fsImpl = fakeFs();
  const broker = createCredentialBroker({
    vault: createCredentialVault(fsImpl),
    logger: silentLogger(),
  });

  const assistantSaved = broker.save({ target: "assistant", value: ASSISTANT_PAYLOAD });
  assert.equal(assistantSaved.ok, true, assistantSaved.message);
  assert.equal(assistantSaved.persistent, true);
  assert.equal(assistantSaved.restartRequired, true);
  const minimaxSaved = broker.save({ target: "minimax", value: MINIMAX_PAYLOAD });
  assert.equal(minimaxSaved.ok, true, minimaxSaved.message);

  const bytes = fsImpl.files.get(VAULT_PATH).toString("utf8");
  assert.equal(bytes.includes(FAKE_ASSISTANT_KEY), false, "assistant apiKey 明文不许落盘");
  assert.equal(bytes.includes(FAKE_MINIMAX_KEY), false, "minimax apiKey 明文不许落盘");

  // 0600 / 0700 / tmp+rename 原子写。
  assert.ok(
    fsImpl.calls.write.every((call) => call.options?.mode === 0o600),
    "凭据文件必须以 0600 写入",
  );
  assert.ok(
    fsImpl.calls.mkdir.every((call) => call.options?.mode === 0o700),
    "凭据目录必须以 0700 创建",
  );
  assert.ok(
    fsImpl.calls.write.some((call) => call.filePath.includes(".tmp-")),
    "必须先写临时文件再 rename",
  );
  assert.ok(fsImpl.calls.rename.length >= 1, "必须用 rename 做原子替换");

  const reopened = createCredentialBroker({
    vault: createCredentialVault(fsImpl),
    logger: silentLogger(),
  });
  assert.deepEqual(reopened.status(), {
    assistant: {
      configured: true,
      id: "acme",
      name: "Acme Cloud",
      protocol: "openai-compatible",
      baseUrl: "https://api.acme.test/v1",
      models: ["acme-chat", "acme-fast"],
      defaultModel: "acme-chat",
    },
    minimax: {
      configured: true,
      baseUrl: "https://api.minimax.cn",
      asrProvider: "platform",
      ttsProvider: "cloud",
      mediaEditProvider: "cloud",
    },
  });

  const assistant = readAssistantCredentials(
    createCredentialVault(fsImpl),
    silentLogger(),
  );
  assert.equal(assistant.apiKey, FAKE_ASSISTANT_KEY);
  assert.equal(assistant.defaultModel, "acme-chat");
  assert.deepEqual(assistant.provider, {
    id: "acme",
    name: "Acme Cloud",
    protocol: "openai-compatible",
    baseUrl: "https://api.acme.test/v1",
    models: ["acme-chat", "acme-fast"],
    defaultModel: "acme-chat",
  });

  const minimax = readMinimaxCredentials(createCredentialVault(fsImpl), silentLogger());
  assert.deepEqual(minimax, {
    apiKey: FAKE_MINIMAX_KEY,
    baseUrl: "https://api.minimax.cn",
    asrProvider: "platform",
    ttsProvider: "cloud",
    mediaEditProvider: "cloud",
  });
});

/**
 * 静默覆盖写的根因闸（P-412 修复）：`status()` 必须回**非密钥**元数据，
 * 面板才能预填后保存而不把 baseUrl／云轨打回默认。
 * 键集按 e1 裁定逐字钉死：provider 字段**平铺**在 assistant 下，不嵌子对象。
 */
test("status：只回非密钥元数据（平铺键集），未配置时元数据全为 null，且不透传密钥", () => {
  const fsImpl = fakeFs();
  const broker = createCredentialBroker({
    vault: createCredentialVault(fsImpl),
    logger: silentLogger(),
  });

  assert.deepEqual(broker.status(), {
    assistant: EMPTY_ASSISTANT_STATUS,
    minimax: EMPTY_MINIMAX_STATUS,
  });

  assert.equal(broker.save({ target: "assistant", value: ASSISTANT_PAYLOAD }).ok, true);
  assert.equal(broker.save({ target: "minimax", value: MINIMAX_PAYLOAD }).ok, true);

  const result = broker.status();
  assert.deepEqual(result, {
    assistant: {
      configured: true,
      id: "acme",
      name: "Acme Cloud",
      protocol: "openai-compatible",
      baseUrl: "https://api.acme.test/v1",
      models: ["acme-chat", "acme-fast"],
      defaultModel: "acme-chat",
    },
    minimax: {
      configured: true,
      baseUrl: "https://api.minimax.cn",
      asrProvider: "platform",
      ttsProvider: "cloud",
      mediaEditProvider: "cloud",
    },
  });

  assert.deepEqual(
    Object.keys(result.assistant).sort(),
    ["baseUrl", "configured", "defaultModel", "id", "models", "name", "protocol"].sort(),
  );
  assert.deepEqual(
    Object.keys(result.minimax).sort(),
    ["asrProvider", "baseUrl", "configured", "mediaEditProvider", "ttsProvider"].sort(),
  );

  // 任何路径（含未来误加的字段）都不许把密钥/尾号带出去。
  const serialized = JSON.stringify(result);
  assert.equal(serialized.includes(FAKE_ASSISTANT_KEY), false, "status 不许回声 assistant 密钥");
  assert.equal(serialized.includes(FAKE_MINIMAX_KEY), false, "status 不许回声 minimax 密钥");
  assert.equal(serialized.includes(FAKE_MINIMAX_KEY.slice(-4)), false, "status 不许回声尾号");
});

test("status：minimax 只填 key 时 configured=true、可选元数据为 null", () => {
  const broker = createCredentialBroker({
    vault: createCredentialVault(fakeFs()),
    logger: silentLogger(),
  });
  assert.equal(
    broker.save({ target: "minimax", value: { apiKey: FAKE_MINIMAX_KEY } }).ok,
    true,
  );
  assert.deepEqual(broker.status().minimax, {
    configured: true,
    baseUrl: null,
    asrProvider: null,
    ttsProvider: null,
    mediaEditProvider: null,
  });
});

test("凭据保险箱：safeStorage 不可用 ⇒ 只存内存、不写盘、不回退明文", () => {
  const fsImpl = fakeFs();
  const broker = createCredentialBroker({
    vault: createCredentialVault(fsImpl, false),
    logger: silentLogger(),
  });

  const saved = broker.save({ target: "minimax", value: MINIMAX_PAYLOAD });
  assert.equal(saved.ok, true);
  assert.equal(saved.persistent, false, "内存模式必须回报 persistent=false");
  assert.equal(fsImpl.files.size, 0, "safeStorage 不可用时不许写盘");
  assert.deepEqual(broker.status(), {
    assistant: EMPTY_ASSISTANT_STATUS,
    minimax: {
      configured: true,
      baseUrl: "https://api.minimax.cn",
      asrProvider: "platform",
      ttsProvider: "cloud",
      mediaEditProvider: "cloud",
    },
  });
  assert.equal(readMinimaxCredentials(createCredentialVault(fsImpl, false), silentLogger()), null);
});

test("凭据保险箱：非白名单 target 拒绝保存/清除，且不落盘", () => {
  const fsImpl = fakeFs();
  const broker = createCredentialBroker({
    vault: createCredentialVault(fsImpl),
    logger: silentLogger(),
  });

  const saved = broker.save({ target: "other", value: { apiKey: FAKE_MINIMAX_KEY } });
  assert.equal(saved.ok, false);
  assert.equal(saved.code, "INVALID_TARGET");
  const cleared = broker.clear("other");
  assert.equal(cleared.ok, false);
  assert.equal(cleared.code, "INVALID_TARGET");
  assert.equal(fsImpl.files.size, 0);
});

test("渲染面：只有 status/save/clear，没有 getKey/getSecret/getItem", () => {
  const broker = createCredentialBroker({
    vault: createCredentialVault(fakeFs()),
    logger: silentLogger(),
  });
  assert.deepEqual(Object.keys(broker).sort(), ["clear", "save", "status"]);
  for (const banned of ["getKey", "getSecret", "getItem", "get", "read"]) {
    assert.equal(banned in broker, false, `渲染面不许出现 ${banned}`);
  }

  broker.save({ target: "minimax", value: MINIMAX_PAYLOAD });
  const serializedStatus = JSON.stringify(broker.status());
  assert.equal(serializedStatus.includes(FAKE_MINIMAX_KEY), false, "status 不许回声密钥");
  assert.equal(serializedStatus.includes(FAKE_MINIMAX_KEY.slice(-4)), false, "status 不许回尾号");
});

test("前缀隔离：license 默认前缀拒绝 credential 键，credential 前缀拒绝 license 键", () => {
  const fsImpl = fakeFs();
  const defaultVault = createSecureVault({
    filePath: VAULT_PATH,
    safeStorage: fakeSafeStorage(true),
    fsImpl,
    logger: silentLogger(),
  });
  assert.equal(defaultVault.set(ASSISTANT_CREDENTIAL_KEY, "{}"), false);
  assert.equal(defaultVault.get(ASSISTANT_CREDENTIAL_KEY), null);

  const credentialVault = createCredentialVault(fsImpl);
  assert.equal(credentialVault.set(ASSISTANT_CREDENTIAL_KEY, "{}"), true);
  assert.equal(credentialVault.set(MINIMAX_CREDENTIAL_KEY, "{}"), true);
  assert.equal(credentialVault.set("stardust.license.session", "{}"), false);
  assert.equal(credentialVault.get("stardust.license.session"), null);
});

test("输入校验：缺 apiKey / 坏地址 / 未知协议 / 未知轨名都拒绝，错误文案不含密钥", () => {
  const broker = createCredentialBroker({
    vault: createCredentialVault(fakeFs()),
    logger: silentLogger(),
  });
  const badPayloads = [
    { target: "assistant", value: { ...ASSISTANT_PAYLOAD, apiKey: "" } },
    { target: "assistant", value: { ...ASSISTANT_PAYLOAD, apiKey: 42 } },
    { target: "assistant", value: { ...ASSISTANT_PAYLOAD, protocol: "openai" } },
    {
      target: "assistant",
      value: { ...ASSISTANT_PAYLOAD, baseUrl: "http://remote.example.com/v1" },
    },
    { target: "assistant", value: { ...ASSISTANT_PAYLOAD, defaultModel: "missing-model" } },
    { target: "assistant", value: { ...ASSISTANT_PAYLOAD, models: [] } },
    { target: "minimax", value: { apiKey: "" } },
    { target: "minimax", value: { apiKey: 42 } },
    {
      target: "minimax",
      value: { apiKey: FAKE_MINIMAX_KEY, asrProvider: "bogus" },
    },
    {
      target: "minimax",
      value: { apiKey: FAKE_MINIMAX_KEY, ttsProvider: 42 },
    },
    {
      target: "minimax",
      value: { apiKey: FAKE_MINIMAX_KEY, baseUrl: "http://remote.example.com" },
    },
    { target: "assistant" },
  ];

  for (const payload of badPayloads) {
    const result = broker.save(payload);
    assert.equal(result.ok, false, `必须拒绝：${JSON.stringify(payload.target)}`);
    const text = JSON.stringify(result);
    assert.equal(text.includes(FAKE_ASSISTANT_KEY), false, "错误体不许回声 assistant 密钥");
    assert.equal(text.includes(FAKE_MINIMAX_KEY), false, "错误体不许回声 minimax 密钥");
  }
});

test("IPC：注册三频道；信任发送方可用，非信任发送方回 FORBIDDEN", async () => {
  const { handlers, ipcMain } = makeIpcMain();
  const broker = createCredentialBroker({
    vault: createCredentialVault(fakeFs()),
    logger: silentLogger(),
  });
  const registered = registerCredentialBrokerIpc({
    ipcMain,
    broker,
    logger: silentLogger(),
    isTrustedSender: (event) => event?.trusted === true,
  });
  assert.equal(registered, true);
  assert.deepEqual(
    [...handlers.keys()].sort(),
    Object.values(CREDENTIAL_BROKER_CHANNELS).sort(),
  );

  const saved = await handlers.get(CREDENTIAL_BROKER_CHANNELS.save)(
    { trusted: true },
    { target: "minimax", value: { apiKey: FAKE_MINIMAX_KEY } },
  );
  assert.equal(saved.ok, true);
  const status = await handlers.get(CREDENTIAL_BROKER_CHANNELS.status)({ trusted: true });
  assert.deepEqual(status, {
    assistant: EMPTY_ASSISTANT_STATUS,
    minimax: {
      configured: true,
      baseUrl: null,
      asrProvider: null,
      ttsProvider: null,
      mediaEditProvider: null,
    },
  });
  const forbidden = await handlers.get(CREDENTIAL_BROKER_CHANNELS.status)({
    trusted: false,
  });
  assert.equal(forbidden.ok, false);
  assert.equal(forbidden.code, "FORBIDDEN");

  const cleared = await handlers.get(CREDENTIAL_BROKER_CHANNELS.clear)({ trusted: true }, "minimax");
  assert.equal(cleared.ok, true);
  assert.deepEqual(await handlers.get(CREDENTIAL_BROKER_CHANNELS.status)({ trusted: true }), {
    assistant: EMPTY_ASSISTANT_STATUS,
    minimax: EMPTY_MINIMAX_STATUS,
  });
});

test("IPC：未提供 isTrustedSender ⇒ fail-closed（一律拒绝）", async () => {
  const { handlers, ipcMain } = makeIpcMain();
  const broker = createCredentialBroker({
    vault: createCredentialVault(fakeFs()),
    logger: silentLogger(),
  });
  assert.equal(registerCredentialBrokerIpc({ ipcMain, broker, logger: silentLogger() }), true);
  const result = await handlers.get(CREDENTIAL_BROKER_CHANNELS.status)({ sender: {} });
  assert.equal(result.ok, false);
  assert.equal(result.code, "FORBIDDEN");
});

test("渲染桥面：preload 只定义 status/save/clear，没有读密钥的方法名", () => {
  const source = fs.readFileSync(path.join(__dirname, "..", "preload.js"), "utf8");
  assert.match(source, /credentialBroker: Object\.freeze\(\{/);
  for (const method of ["status", "save", "clear"]) {
    assert.match(source, new RegExp(`${method}: \\(`), `preload 必须暴露 ${method}`);
  }
  for (const banned of [
    "getKey",
    "getSecret",
    "getItem",
    "getProvider",
    "readCredential",
    "readAssistantCredentials",
    "readMinimaxCredentials",
  ]) {
    assert.doesNotMatch(
      source,
      new RegExp(`\\b${banned}\\s*:`),
      `preload 不许定义 ${banned}`,
    );
  }
});

test("落点：%APPDATA%\\StardustCanvas\\credentials\\providers.bin", () => {
  const appDataDir = "C:\\Users\\tester\\AppData\\Roaming";
  const app = {
    getPath(name) {
      assert.equal(name, "appData");
      return appDataDir;
    },
  };
  assert.equal(
    resolveCredentialVaultPath(app),
    path.join(appDataDir, "StardustCanvas", "credentials", "providers.bin"),
  );
});

test("主进程装配：注册 IPC 并回传保险箱，主进程可读回解密凭据", async () => {
  const { handlers, ipcMain } = makeIpcMain();
  const fsImpl = fakeFs();
  const app = {
    getPath(name) {
      assert.equal(name, "appData");
      return "/tmp/appdata";
    },
  };
  const webContents = { id: 1 };
  const vault = registerCredentialBroker(
    { ipcMain, safeStorage: fakeSafeStorage(true) },
    silentLogger(),
    app,
    () => ({ webContents }),
    fsImpl,
  );
  assert.ok(vault, "必须回传保险箱供主进程注入子进程 env");

  const saved = await handlers.get(CREDENTIAL_BROKER_CHANNELS.save)(
    { sender: webContents },
    { target: "assistant", value: ASSISTANT_PAYLOAD },
  );
  assert.equal(saved.ok, true);
  assert.equal(saved.persistent, true);

  const assistant = readAssistantCredentials(vault, silentLogger());
  assert.equal(assistant.apiKey, FAKE_ASSISTANT_KEY);
  assert.equal(assistant.provider.id, "acme");

  const untrusted = await handlers.get(CREDENTIAL_BROKER_CHANNELS.status)({ sender: {} });
  assert.equal(untrusted.ok, false);
  assert.equal(untrusted.code, "FORBIDDEN");
});
