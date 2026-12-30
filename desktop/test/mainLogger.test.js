"use strict";

/**
 * P-238 红测：Electron 主进程日志必须落盘（此前 `createLogger` 只 console）。
 *
 * 钉住的行为契约：
 *   1. `createLogger({ logDir })` 初始化即创建 `main.log`；info/warn/error 都写盘，
 *      每行带 ISO 时间与级别；console 同时保留（不因落盘丢掉现场）；
 *   2. 按大小轮转：超过阈值 → `main.log.1`，只保留 N 份；最旧的被删除；
 *   3. 目录不可用：只降级到 console，不抛；首次错误在 console 报一次；
 *   4. 写盘失败：同样降级、不抛、首错只报一次（后续不再刷屏）；
 *   5. 敏感值（token/password/api_key/Authorization）不落盘；
 *   6. 落点与既有数据根同源：`resolveLogDir` = `resolveDataRoots().logDir`；
 *   7. `startApplication` 用注入的 `io.logDir` 建 logger（接线可测、不摸真实盘）。
 *
 * 全部临时目录 + fs 注入，不碰用户真实 `%APPDATA%`。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  MAIN_LOG_BACKUP_COUNT,
  MAIN_LOG_FILE_NAME,
  MAIN_LOG_MAX_BYTES,
  createLogger,
  redactSensitiveText,
  resolveDataRoots,
  resolveLogDir,
  startApplication,
} = require("../main.js");

function makeTempLogDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "stardust-mainlog-"));
}

function makeConsoleSpy() {
  const calls = { log: [], warn: [], error: [] };
  return {
    calls,
    consoleImpl: {
      log(...args) {
        calls.log.push(args.map((value) => String(value)).join(" "));
      },
      warn(...args) {
        calls.warn.push(args.map((value) => String(value)).join(" "));
      },
      error(...args) {
        calls.error.push(args.map((value) => String(value)).join(" "));
      },
    },
  };
}

function readMainLog(logDir) {
  return fs.readFileSync(path.join(logDir, MAIN_LOG_FILE_NAME), "utf8");
}

test("createLogger：初始化即建 main.log，info/warn/error 落盘且带时间/级别，console 保留", () => {
  const logDir = makeTempLogDir();
  try {
    const spy = makeConsoleSpy();
    const logger = createLogger({ logDir, consoleImpl: spy.consoleImpl });

    assert.ok(
      fs.existsSync(path.join(logDir, MAIN_LOG_FILE_NAME)),
      "createLogger 初始化后 main.log 必须已经存在（启动期就证明能写）",
    );

    logger.info("启动完成");
    logger.warn("端口被占用，正在重试");
    logger.error("后端意外退出", new Error("boom-exit"));

    const text = readMainLog(logDir);
    // 每行：[desktop/main] <ISO 时间> [级别] 消息
    assert.match(
      text,
      /\[desktop\/main\] \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z \[INFO\] 启动完成/,
      `info 行格式不对；实际：\n${text}`,
    );
    assert.match(text, /\[WARN\] 端口被占用，正在重试/, `warn 行缺失；实际：\n${text}`);
    assert.match(text, /\[ERROR\] 后端意外退出: .*boom-exit/s, `error 行（含详情）缺失；实际：\n${text}`);

    // console 必须同时保留（文件落盘不是替代）
    assert.match(spy.calls.log.join("\n"), /\[INFO\] 启动完成/);
    assert.match(spy.calls.warn.join("\n"), /\[WARN\] 端口被占用/);
    assert.match(spy.calls.error.join("\n"), /\[ERROR\] 后端意外退出/);
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("轮转：超过大小阈值 → main.log.1，保留 N 份，最旧被删除", () => {
  const logDir = makeTempLogDir();
  try {
    const spy = makeConsoleSpy();
    const maxBytes = 600;
    const backupCount = 2;
    const logger = createLogger({
      logDir,
      consoleImpl: spy.consoleImpl,
      maxBytes,
      backupCount,
    });

    // 每行约 250 B；写 9 行 ≈ 2.2 KB > (backupCount + 1) × 600，必然多次轮转。
    for (let index = 0; index < 9; index += 1) {
      logger.info(`ROTATE-${index}-${"x".repeat(180)}`);
    }

    const currentPath = path.join(logDir, MAIN_LOG_FILE_NAME);
    const firstBackup = `${currentPath}.1`;
    const secondBackup = `${currentPath}.2`;
    const thirdBackup = `${currentPath}.3`;

    assert.ok(fs.existsSync(firstBackup), "轮转后必须有 main.log.1");
    assert.ok(fs.existsSync(secondBackup), "第二次轮转后必须有 main.log.2");
    assert.equal(fs.existsSync(thirdBackup), false, `备份数必须受 N=${backupCount} 限制，不许出现 main.log.3`);

    for (const fileName of [MAIN_LOG_FILE_NAME, `${MAIN_LOG_FILE_NAME}.1`, `${MAIN_LOG_FILE_NAME}.2`]) {
      const size = fs.statSync(path.join(logDir, fileName)).size;
      assert.ok(size <= maxBytes, `${fileName} 超过阈值：${size} > ${maxBytes}`);
    }

    const retained = [secondBackup, firstBackup, currentPath]
      .map((filePath) => fs.readFileSync(filePath, "utf8"))
      .join("\n");
    assert.match(retained, /ROTATE-8-/, "最新一行必须在当前 main.log");
    assert.equal(retained.includes("ROTATE-0-"), false, "最旧的备份必须被删除（不是无限增长）");
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("目录不可用：不抛、console 保留、首错只打一次", () => {
  const root = makeTempLogDir();
  try {
    // 让 logDir 指向一个**文件**：mkdirSync 必然失败（不是目录）。
    const blockedPath = path.join(root, "blocked");
    fs.writeFileSync(blockedPath, "not a directory");
    const spy = makeConsoleSpy();

    let logger;
    assert.doesNotThrow(() => {
      logger = createLogger({ logDir: blockedPath, consoleImpl: spy.consoleImpl });
    });

    assert.doesNotThrow(() => {
      logger.info("目录不可用时仍要输出");
      logger.warn("第二条也不能抛");
    });

    assert.match(spy.calls.log.join("\n"), /目录不可用时仍要输出/);
    assert.match(spy.calls.warn.join("\n"), /第二条也不能抛/);
    assert.equal(spy.calls.error.length, 1, `首错只准打一次；实际：\n${spy.calls.error.join("\n")}`);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("写盘失败：不抛、降级为 console、首错只打一次", () => {
  const logDir = makeTempLogDir();
  try {
    const spy = makeConsoleSpy();
    // 初始化那次空写放行（建文件），之后任何非空写入都抛错，模拟盘满/权限被收回。
    let failWrites = false;
    const fsImpl = Object.create(fs);
    fsImpl.appendFileSync = (filePath, data, options) => {
      if (failWrites && String(data).length > 0) {
        throw new Error("injected EACCES: disk full");
      }
      return fs.appendFileSync(filePath, data, options);
    };

    const logger = createLogger({ logDir, consoleImpl: spy.consoleImpl, fsImpl });
    failWrites = true;

    assert.doesNotThrow(() => {
      logger.info("落盘会失败的一条");
      logger.warn("第二条只在 console");
      logger.error("第三条也不许抛");
    });

    assert.match(spy.calls.log.join("\n"), /落盘会失败的一条/);
    assert.match(spy.calls.warn.join("\n"), /第二条只在 console/);
    assert.match(spy.calls.error.join("\n"), /第三条也不许抛/);
    assert.equal(
      spy.calls.error.filter((line) => line.includes("日志")).length,
      1,
      `写盘失败首错只准打一次；实际 console.error：\n${spy.calls.error.join("\n")}`,
    );
    assert.equal(readMainLog(logDir), "", "失败前不得写入半行");
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("敏感值不落盘：token/password/api_key/Authorization Bearer 的值必须被隐藏", () => {
  const logDir = makeTempLogDir();
  try {
    const spy = makeConsoleSpy();
    const logger = createLogger({ logDir, consoleImpl: spy.consoleImpl });

    logger.info(
      "登录 password=hunter2 token: abc.def.ghi api_key=sk-live-123456 " +
        "Authorization: Bearer bearer-token-789",
    );
    logger.info('刷新响应 {"refresh_token": "json-secret-value"}');
    // camelCase 键没有下划线分隔，也必须命中（accessKeyNote 这类带后缀的仍不误杀）。
    logger.info(
      "camel 键 apiKey=camel-api-secret accessToken=camel-access-token " +
        "refreshToken=camel-refresh-token",
    );
    // 错误详情（stack/message）也是自由文本，同样不许把值带下去。
    logger.error("请求失败", new Error("password=stack-secret"));

    const text = readMainLog(logDir);
    for (const secret of [
      "hunter2",
      "abc.def.ghi",
      "sk-live-123456",
      "bearer-token-789",
      "json-secret-value",
      "camel-api-secret",
      "camel-access-token",
      "camel-refresh-token",
      "stack-secret",
    ]) {
      assert.equal(text.includes(secret), false, `敏感值落盘了：${secret}\n${text}`);
    }
    assert.match(text, /【已隐藏】/, `脱敏占位符缺失；实际：\n${text}`);
    // 反证：关键词本身（不是值）必须保留，否则现场线索被一起删掉。
    assert.match(text, /登录/);
    assert.match(text, /token/);
    assert.match(text, /请求失败/);
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("Authorization 非 Bearer 也不得落盘：Basic/Digest/Proxy 的值吃到行尾", () => {
  const logDir = makeTempLogDir();
  try {
    const spy = makeConsoleSpy();
    const logger = createLogger({ logDir, consoleImpl: spy.consoleImpl });

    logger.info("Authorization: Basic dXNlcjpwYXNzd29yZA==");
    logger.info(
      'Authorization: Digest username="digest-user", realm="digest-realm", ' +
        'nonce="digest-nonce", uri="/api", response="deadbeefcafe"',
    );
    logger.info("Proxy-Authorization: Basic cHJveHk6cHJveHlwYXNz");

    const text = readMainLog(logDir);
    for (const secret of [
      "dXNlcjpwYXNzd29yZA==",
      "digest-user",
      "digest-realm",
      "digest-nonce",
      "deadbeefcafe",
      "cHJveHk6cHJveHlwYXNz",
    ]) {
      assert.equal(text.includes(secret), false, `Authorization 凭据落盘了：${secret}\n${text}`);
    }
    assert.match(text, /Authorization: 【已隐藏】/);
    assert.match(text, /Proxy-Authorization: 【已隐藏】/);
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("Authorization JSON/字典形态：整名键也遮，WWW-Authenticate 不误遮", () => {
  const logDir = makeTempLogDir();
  try {
    const spy = makeConsoleSpy();
    const logger = createLogger({ logDir, consoleImpl: spy.consoleImpl });

    logger.info('请求头 {"authorization": "Basic json-basic-secret"}');
    logger.info('请求头 {"proxy-authorization": "Basic json-proxy-secret"}');
    logger.info("请求头 {'authorization': 'Basic dict-basic-secret'}");
    logger.info('WWW-Authenticate: Basic realm="corp-realm"');

    const text = readMainLog(logDir);
    for (const secret of ["json-basic-secret", "json-proxy-secret", "dict-basic-secret"]) {
      assert.equal(text.includes(secret), false, `JSON/字典 Authorization 凭据落盘了：${secret}\n${text}`);
    }
    assert.match(text, /"authorization": "【已隐藏】"/);
    assert.match(text, /"proxy-authorization": "【已隐藏】"/);
    // 反证：WWW-Authenticate 不是凭据字段，必须原样保留。
    assert.match(text, /WWW-Authenticate: Basic realm="corp-realm"/);
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("脱敏边界：secretary/tokenizer/passwordReset/accessKeyNote 不误杀，查询串不吞后续参数", () => {
  const logDir = makeTempLogDir();
  try {
    const spy = makeConsoleSpy();
    const logger = createLogger({ logDir, consoleImpl: spy.consoleImpl });

    logger.info("secretary=amy tokenizer=v2 passwordReset=false accessKeyNote=note");
    logger.info("GET /callback?token=qry-secret-123&user=bob&page=2");

    const text = readMainLog(logDir);
    for (const untouched of [
      "secretary=amy",
      "tokenizer=v2",
      "passwordReset=false",
      "accessKeyNote=note",
    ]) {
      assert.ok(text.includes(untouched), `键名被误杀：${untouched}\n${text}`);
    }
    assert.equal(text.includes("qry-secret-123"), false, `查询串 token 未脱敏：\n${text}`);
    assert.match(text, /token=【已隐藏】&user=bob&page=2/, `查询串后续参数被吞：\n${text}`);
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("日志注入：消息/堆栈里的 CR/LF 被转义，不能伪造级别行", () => {
  const logDir = makeTempLogDir();
  try {
    const spy = makeConsoleSpy();
    const logger = createLogger({ logDir, consoleImpl: spy.consoleImpl });

    logger.info("正常消息\n[ERROR] 伪造错误");
    logger.error("失败", new Error("第一行\r\n[WARN] 伪造警告"));

    const text = readMainLog(logDir);
    assert.match(text, /正常消息\\n\[ERROR\] 伪造错误/);
    assert.match(text, /第一行\\r\\n\[WARN\] 伪造警告/);
    const physicalLines = text.trimEnd().split("\n");
    assert.equal(physicalLines.length, 2, `一次日志必须只占一个物理行；实际：\n${text}`);
    assert.ok(
      physicalLines.every((line) => line.startsWith("[desktop/main] ")),
      `存在伪造的日志行：\n${text}`,
    );
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("轮转边界：未到阈值不轮转，跨过阈值才轮转", () => {
  const logDir = makeTempLogDir();
  try {
    const mainPath = path.join(logDir, MAIN_LOG_FILE_NAME);
    createLogger({
      logDir,
      consoleImpl: makeConsoleSpy().consoleImpl,
      maxBytes: 16 * 1024 * 1024,
    }).info("A");
    const baseBytes = fs.statSync(mainPath).size; // 含行尾的单条记录字节数

    const maxBytes = baseBytes * 2 + 10;
    const logger = createLogger({
      logDir,
      consoleImpl: makeConsoleSpy().consoleImpl,
      maxBytes,
      backupCount: 1,
    });
    // 第二条记录 = (baseBytes - 1) + 10 ⇒ 总计 maxBytes - 1。
    logger.info("x".repeat(10));
    assert.equal(fs.statSync(mainPath).size, maxBytes - 1, "前置：应恰好写满到阈值下 1 字节");
    assert.equal(fs.existsSync(`${mainPath}.1`), false, "未到阈值不得轮转");

    logger.info("C");
    assert.ok(fs.existsSync(`${mainPath}.1`), "跨过阈值必须轮转");
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("轮转边界：恰等于阈值不轮转（<= 不是 <）", () => {
  const logDir = makeTempLogDir();
  try {
    const mainPath = path.join(logDir, MAIN_LOG_FILE_NAME);
    createLogger({
      logDir,
      consoleImpl: makeConsoleSpy().consoleImpl,
      maxBytes: 16 * 1024 * 1024,
    }).info("A");
    const baseBytes = fs.statSync(mainPath).size;

    const maxBytes = baseBytes * 2;
    const logger = createLogger({
      logDir,
      consoleImpl: makeConsoleSpy().consoleImpl,
      maxBytes,
      backupCount: 1,
    });
    logger.info("B"); // 同名长度记录 ⇒ 总计恰好 maxBytes
    assert.equal(fs.statSync(mainPath).size, maxBytes);
    assert.equal(fs.existsSync(`${mainPath}.1`), false, "恰等于阈值不得轮转");

    logger.info("C"); // 再多一条 ⇒ 严格超过，必须轮转
    assert.ok(fs.existsSync(`${mainPath}.1`), "超过阈值必须轮转");
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("轮转：行尾 \\n 计入阈值（第二条比第一条多 1 字节即轮转）", () => {
  const logDir = makeTempLogDir();
  try {
    const mainPath = path.join(logDir, MAIN_LOG_FILE_NAME);
    createLogger({
      logDir,
      consoleImpl: makeConsoleSpy().consoleImpl,
      maxBytes: 16 * 1024 * 1024,
    }).info("A");
    const baseBytes = fs.statSync(mainPath).size; // 首条记录 B 字节（含行尾）

    const logger = createLogger({
      logDir,
      consoleImpl: makeConsoleSpy().consoleImpl,
      maxBytes: baseBytes * 2,
      backupCount: 1,
    });
    // 第二条消息多 1 字符 ⇒ 记录 B+1 字节；B + (B+1) = 2B+1 > 2B，必须轮转。
    // 区分性：若实现漏算行尾（incoming 按 B 算），B + B = 2B 恰好等于阈值 ⇒ 不轮转。
    logger.info("BB");
    assert.ok(fs.existsSync(`${mainPath}.1`), "行尾计入后 2B+1 必须轮转（漏算行尾会恰等于 2B 而不轮转）");
    assert.equal(fs.statSync(`${mainPath}.1`).size, baseBytes);
    assert.equal(fs.statSync(mainPath).size, baseBytes + 1);
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("轮转边界：单条记录超过阈值时完整写入，下一次写入前轮转", () => {
  const logDir = makeTempLogDir();
  try {
    const mainPath = path.join(logDir, MAIN_LOG_FILE_NAME);
    const maxBytes = 100; // 前缀本身就超过 100 B
    const logger = createLogger({
      logDir,
      consoleImpl: makeConsoleSpy().consoleImpl,
      maxBytes,
      backupCount: 1,
    });

    logger.info("x".repeat(200));
    const oversizeBytes = fs.statSync(mainPath).size;
    assert.ok(oversizeBytes > maxBytes, `单条记录应完整写入（允许短暂超阈值）；实际 ${oversizeBytes}`);
    assert.equal(fs.existsSync(`${mainPath}.1`), false, "空文件上的首条超长记录不产生空备份");

    logger.info("y");
    assert.ok(fs.existsSync(`${mainPath}.1`), "下一条写入前应把超长文件滚成备份");
    assert.equal(fs.statSync(`${mainPath}.1`).size, oversizeBytes);
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});

test("脱敏性能：64 KB 输入线性完成（< 500 ms，防 O(n²) 回归）", () => {
  const payload = `${"x".repeat(64 * 1024 - 30)}?token=perf-secret&user=bob`;
  const startedAt = process.hrtime.bigint();
  const output = redactSensitiveText(payload);
  const elapsedMs = Number(process.hrtime.bigint() - startedAt) / 1e6;
  assert.ok(elapsedMs < 500, `64 KB 脱敏耗时 ${elapsedMs.toFixed(1)} ms（疑似 O(n²)）`);
  assert.equal(output.includes("perf-secret"), false);
  assert.ok(output.includes("&user=bob"));
});

test("落点同源：resolveLogDir 与 resolveDataRoots().logDir 完全一致", () => {
  const app = {
    getPath(name) {
      return name === "appData"
        ? "C:\\Users\\tester\\AppData\\Roaming"
        : "C:\\Users\\tester\\Documents";
    },
  };
  const expected = path.join("C:\\Users\\tester\\AppData\\Roaming", "StardustCanvas", "logs");
  assert.equal(MAIN_LOG_FILE_NAME, "main.log", "落盘文件名必须是 main.log（P-238 的验收名）");
  assert.equal(resolveLogDir(app), expected);
  assert.equal(resolveDataRoots(app, {}).logDir, expected);
  assert.ok(MAIN_LOG_MAX_BYTES > 0);
  assert.ok(Number.isInteger(MAIN_LOG_BACKUP_COUNT) && MAIN_LOG_BACKUP_COUNT >= 1);
});

test("startApplication：io.logDir 生效，主进程启动日志落入 main.log", () => {
  const logDir = makeTempLogDir();
  try {
    const electronModule = {
      app: {
        requestSingleInstanceLock: () => false,
        // 有 io.logDir 时不该读真实 app 路径；抛错即证明没有另造回退路径。
        getPath() {
          throw new Error("io.logDir 已给定，不应读取真实路径");
        },
        on() {},
        quit() {},
        whenReady() {
          return Promise.resolve();
        },
      },
      protocol: { registerSchemesAsPrivileged() {} },
    };

    const state = startApplication(electronModule, {
      env: {},
      argv: [],
      platform: "win32",
      logDir,
    });

    assert.equal(typeof state.logger.info, "function", "startApplication 必须返回带 logger 的 state");
    const text = readMainLog(logDir);
    assert.match(text, /\[INFO\] 已有实例在运行，本次启动直接退出/, `启动日志未落盘；实际：\n${text}`);
  } finally {
    fs.rmSync(logDir, { recursive: true, force: true });
  }
});
