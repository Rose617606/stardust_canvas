/**
 * 层 2 · 控件全量 · R14（语音面板 · 克隆／设计／筛选 15 个控件）
 *
 * 宿主：`web/src/shell/pages/AssetsPage.tsx`（「素材库」页 →「音色」页签，末位）→
 * `web/src/voice/VoicePanel.tsx`。
 * ★ 2026-10-23（用户拍板）：音色从模型台迁入素材库；面板件一行未动，搬的是宿主。
 * 链路台账：记忆媒体语音族链路勘测（2026-10-17，不入本仓）第三节。
 *
 * ## 覆盖（15 个控件 → 15 条测试）
 * `voice-clone-audio` / `-clone-copy` / `-clone-demo-model` / `-clone-demo-text` /
 * `-clone-prompt-audio` / `-clone-prompt-text` / `-clone-run` / `-custom-copy` /
 * `-design-copy` / `-design-preview` / `-design-prompt` / `-design-run` /
 * `-filter-accent` / `-filter-age` / `-filter-gender`
 *
 * ## 真实环境（不 mock 客户端；仅 P-35 一条用 `page.route` 喂音色回体 fixture）
 * - 浏览器 → vite（5225）`/canvas-api` 代理 → `server.entry.main` 隔离网关（8875）；
 * - 音色库来自**真本地 TTS worker**（随包外置的 tts_local 组件，127.0.0.1:7862，
 *   Windows SAPI）——`GET /api/speech/voices` 的条目是本机真实安装的嗓音；
 * - 克隆输入音频由该 worker 真合成到隔离工作区（`POST /tts`），不是夹具；
 * - 克隆／设计两条 POST 走**真路由**（`voice_isolation.py` 的 `voice_clone_route` /
 *   `voice_design_route`），末跳是服务端 501 回执体 ＋ UI 失败面 ＋ 盘上无残留占位件 ＋
 *   同一 `X-Request-Id` 的 `uvicorn.access` 行与 `[req:<号>]` 日志行。
 *
 * ## 云端成功支的阻塞（本轮实测，不是跳过）
 * `TTS_PROVIDER=local` 时，本地轨对 `clone_voice` / `design_voice` 按设计**响亮拒**
 * （`tts_local.py:269-277` ⇒ 501 `SPEECH_TRACK_UNSUPPORTED`）。云轨需要的
 * `MINIMAX_CLOUD_BASE_URL` / `MINIMAX_API_KEY` 在本机未配置；本机唯一的 MiniMax 平台
 * key 对 `voice_clone` / `voice_design` 的套餐能力均回 `2061 your current token plan
 * not support model`（探针只读、值掩码）。⇒ 云轨成功结果（以及只在成功结果上才出现的
 * `voice-clone-copy` / `voice-design-copy`）记 `⛔阻塞`，本文件用「阻塞证据」测试锁住
 * 可见边界（501 ⇒ 无结果行 ⇒ 无复制钮），不伪造成功。
 *
 * ## 写路径隔离（e1 硬边界）
 * `E2E_ISOLATION_ROOT` 之下：工作区（`E2E_CANVAS_JSON` 的父目录）、
 * `workspace/output_files/media_edit`（克隆/设计占位件落点）、日志文件。
 * `beforeAll` 先做静态断言（越界即红）＋ 真 HTTP 认库探针（设计 501 ⇒ 盘上无新文件），
 * 再真合成一段克隆输入音频。
 *
 * ## 重跑口径（同一数据目录、不清库）
 * 每条测试的输入带进程唯一 `RUN_TAG`；请求谓词必须命中**本次 token**，日志断言必须命中
 * **本次 `X-Request-Id`**。第二次运行不依赖第一次留下的任何文件/行。
 *
 * ## 环境变量（runner 侧必须给）
 * - `E2E_BASE_URL=http://localhost:5225`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8875`
 * - `E2E_CANVAS_JSON=<ROOT>/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=C:/Users/<user>/AppData/Local/Temp/2c-e2e/controls-r14`
 * - `E2E_LOG_FILE=<ROOT>/logs/backend.log`
 * - `E2E_TTS_WORKER_URL=http://127.0.0.1:7862`
 *
 * ## 定位器口径
 * `VoicePanel.tsx` 的控件全部用 `data-testid`（根 div 才有 `data-action-ui-id`）；
 * 本文件统一用 `[data-testid="…"]` 精确寻址，导航页签用 `data-action-ui-id`。
 */

import fs from "node:fs";
import path from "node:path";

import {
  expect,
  test,
  type Page,
  type Request,
  type Response,
} from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated R14 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const LOG_FILE = requireEnv("E2E_LOG_FILE");
const TTS_WORKER_URL = requireEnv("E2E_TTS_WORKER_URL").replace(/\/+$/, "");

const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const OUTPUT_DIR = path.join(WORKSPACE_DIR, "output_files", "media_edit");

// 剪贴板复制控件（voice-custom-copy / 两条阻塞证据）要读回剪贴板；localhost 是安全上下文。
test.use({ permissions: ["clipboard-read", "clipboard-write"] });
test.setTimeout(180_000);

// ── 端点与请求身份 ─────────────────────────────────────────────────────

const GATEWAY_PROXY_PREFIX = "/canvas-api";
const VOICES_PATH = "/api/speech/voices";
const CLONE_PATH = "/api/speech/voice_clone";
const DESIGN_PATH = "/api/speech/voice_design";
const TRACK_UNSUPPORTED_CODE = "SPEECH_TRACK_UNSUPPORTED";

/** 本进程唯一标签：输入、请求谓词、日志 id 都靠它区分两次运行。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
const CLONE_INPUT_REL = `audio/r14-clone-input-${RUN_TAG}.wav`;
const CLONE_INPUT_ABS = path.join(WORKSPACE_DIR, ...CLONE_INPUT_REL.split("/"));

// ── 小件 ───────────────────────────────────────────────────────────────

function ui(page: Page, testId: string) {
  return page.locator(`[data-testid="${testId}"]`);
}

function gatewayPath(url: string): string {
  const pathname = new URL(url).pathname;
  if (pathname.startsWith(GATEWAY_PROXY_PREFIX)) {
    return pathname.slice(GATEWAY_PROXY_PREFIX.length);
  }
  return pathname;
}

function readLog(): string {
  try {
    return fs.readFileSync(LOG_FILE, "utf8");
  } catch {
    return "";
  }
}

function outputFiles(): string[] {
  try {
    return fs.readdirSync(OUTPUT_DIR).sort();
  } catch {
    return [];
  }
}

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the R14 isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside controls-r14.",
    );
  }
}

/** `GET /api/speech/voices`：音色库首次加载。 */
function isVoicesResponse(response: Response): boolean {
  return (
    response.request().method() === "GET" &&
    gatewayPath(response.url()) === VOICES_PATH
  );
}

/** POST 谓词必须带**本次请求身份**（本次 token 在请求体里），不许只匹配 URL 前缀。 */
function isSpeakPost(pathname: string, token: string) {
  return (response: Response): boolean => {
    const request = response.request();
    return (
      request.method() === "POST" &&
      gatewayPath(response.url()) === pathname &&
      (request.postData() ?? "").includes(token)
    );
  };
}

/** 起「素材库」→「音色」页签（末位），等首次音色库请求完成。
 *  ★ 2026-10-23：音色从模型台迁入素材库 ⇒ `#/assets` ＋ `assets-tab-voices`。 */
async function bootVoicePanel(page: Page): Promise<Array<Record<string, unknown>>> {
  await page.goto(`${BASE_URL}/#/assets`);
  const voicesResponse = page.waitForResponse(isVoicesResponse);
  await page.locator('[data-action-ui-id="assets-tab-voices"]').click();
  await ui(page, "voice-panel").waitFor();
  const response = await voicesResponse;
  expect(response.status(), "GET /api/speech/voices").toBe(200);
  const voices = (await response.json()) as Array<Record<string, unknown>>;
  expect(Array.isArray(voices), "voices response is a bare array").toBe(true);
  expect(voices.length, "real local TTS worker has at least one voice").toBeGreaterThan(0);
  // 回执到 ≠ 已上屏：等首行渲染完成，后面读 `<option>` 才不是读空目录的那一帧。
  // 30s：本机 SAPI worker 在其它路并行跑测试时会慢（实测出现过 5s 内未上屏的一枪，
  // 同日复跑 12s 内通过）——这是等真服务，不是重试。
  await expect(ui(page, "voice-row").first()).toBeVisible({ timeout: 30_000 });
  return voices;
}

/** 从音色库回体收集某字段的可选值（去重排序；缺字段＝空数组）。 */
function collectVoiceValues(
  voices: Array<Record<string, unknown>>,
  key: "accent" | "age",
): string[] {
  const seen = new Set<string>();
  for (const voice of voices) {
    const value = voice[key];
    if (typeof value === "string" && value !== "") seen.add(value);
  }
  return [...seen].sort();
}

/** P-35 说明行：按**实际缺失项**逐字生成（顺序＝口音→年龄）；都不缺 ⇒ null（不渲染）。 */
function expectedFilterNotice(accents: string[], ages: string[]): string | null {
  const hiddenLabels = [
    ...(accents.length === 0 ? ["口音"] : []),
    ...(ages.length === 0 ? ["年龄"] : []),
  ];
  return hiddenLabels.length === 0 ? null : `当前语音源不提供${hiddenLabels.join("、")}筛选`;
}

/** 断言一次克隆/设计 POST 的 501 回执体（两键信封）。 */
async function expectTrackUnsupported(
  response: Response,
  expectedMessagePrefix: string,
): Promise<string> {
  const text = await response.text();
  expect(response.status(), `${response.url()} -> ${text}`).toBe(501);
  const body = JSON.parse(text) as { code?: string; message?: string };
  expect(body.code).toBe(TRACK_UNSUPPORTED_CODE);
  expect(typeof body.message).toBe("string");
  expect(body.message).toContain(expectedMessagePrefix);
  return response.headers()["x-request-id"] ?? "";
}

/** 同一 `X-Request-Id` 的三行真日志：warning 行、access 行、501 状态。 */
async function expectLogForRequest(
  requestId: string,
  warningPrefix: string,
  postPath: string,
): Promise<void> {
  expect(requestId, "X-Request-Id header").toMatch(/^[0-9a-f]{8,}$/);
  await expect
    .poll(() => readLog(), { timeout: 10_000 })
    .toContain(`[req:${requestId}] server.routers.generation: ${warningPrefix}`);
  await expect
    .poll(() => readLog(), { timeout: 10_000 })
    .toContain(`[req:${requestId}] uvicorn.access:`);
  await expect
    .poll(() => readLog(), { timeout: 10_000 })
    .toContain(`"POST ${postPath} HTTP/1.1" 501`);
}

// ── 认库 / 隔离 / 真音频探针（每个 worker 一次）──────────────────────────

test.beforeAll(async () => {
  // 1) 静态路径断言：任何一个越界都不许往下跑。
  assertUnderIsolationRoot(WORKSPACE_DIR, "workspace dir");
  assertUnderIsolationRoot(OUTPUT_DIR, "output_files/media_edit");
  assertUnderIsolationRoot(LOG_FILE, "gateway log file");

  // 2) 网关真活着（真 HTTP；不是"端口能连"）。
  const healthy = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(healthy.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);

  // 3) 音色库认库：真本地 worker 的条目必须能穿过网关到本探针。
  const voices = await fetch(`${GATEWAY_URL}${VOICES_PATH}`);
  expect(voices.status, `GET ${VOICES_PATH}`).toBe(200);
  const rows = (await voices.json()) as Array<Record<string, unknown>>;
  expect(Array.isArray(rows) && rows.length > 0).toBe(true);
  for (const row of rows) {
    expect(typeof row.voice_id).toBe("string");
    expect((row.voice_id as string).length).toBeGreaterThan(0);
  }

  // 4) 认库探针（真写路径）：设计请求走真路由 ⇒ 501 且**盘上无新占位件**。
  const before = outputFiles();
  const canary = await fetch(`${GATEWAY_URL}${DESIGN_PATH}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prompt: `r14 canary ${RUN_TAG}`,
      preview_text: `r14 canary ${RUN_TAG}`,
    }),
  });
  expect(canary.status, "canary POST /api/speech/voice_design").toBe(501);
  const canaryBody = (await canary.json()) as { code?: string };
  expect(canaryBody.code).toBe(TRACK_UNSUPPORTED_CODE);
  await expect.poll(() => outputFiles(), { timeout: 10_000 }).toEqual(before);

  // 5) 真合成一段克隆输入音频（隔离工作区里；不是夹具）。
  fs.mkdirSync(path.dirname(CLONE_INPUT_ABS), { recursive: true });
  const synthesized = await fetch(`${TTS_WORKER_URL}/tts`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text: `R14 音色克隆输入 ${RUN_TAG}`,
      voice_id: "",
      speed: 1.0,
      output_path: CLONE_INPUT_ABS,
    }),
  });
  const synthesizedBody = (await synthesized.json()) as {
    ok?: boolean;
    path?: string;
  };
  expect(synthesized.status, "POST /tts (local worker)").toBe(200);
  expect(synthesizedBody.ok, "local worker synthesized the clone input").toBe(true);
  expect(fs.existsSync(CLONE_INPUT_ABS), "clone input on disk").toBe(true);
  expect(fs.statSync(CLONE_INPUT_ABS).size).toBeGreaterThan(0);
});

// ── 样板：voice-design-run（写音频路径 ＋ 云端拒绝的完整链）────────────────

test("【入口·素材库/音色】voice-design-run：空表单本地拦 → 填两格 → POST 501 回执（本地轨）→ 失败面上屏 → 盘上无残留 → 同 req 日志", async ({
  page,
}) => {
  await bootVoicePanel(page);

  // 跳 0：空表单 ⇒ 本地闸（不发请求）。
  let designPosts = 0;
  const countDesignPost = (request: Request) => {
    if (request.method() === "POST" && gatewayPath(request.url()) === DESIGN_PATH) {
      designPosts += 1;
    }
  };
  page.on("request", countDesignPost);
  await ui(page, "voice-design-run").click();
  await expect(ui(page, "voice-design-status")).toContainText(
    "音色描述与试听文本均为必填。",
  );
  expect(designPosts, "empty form must not POST").toBe(0);
  page.off("request", countDesignPost);

  // 跳 1-2：两格 onChange → state。
  const prompt = `r14 design prompt ${RUN_TAG}`;
  const preview = `r14 design preview ${RUN_TAG}`;
  await ui(page, "voice-design-prompt").fill(prompt);
  await ui(page, "voice-design-preview").fill(preview);
  await expect(ui(page, "voice-design-prompt")).toHaveValue(prompt);
  await expect(ui(page, "voice-design-preview")).toHaveValue(preview);

  // 跳 3：点「设计音色」→ runDesign → client.designVoice → POST（真路由）。
  const before = outputFiles();
  const designResponse = page.waitForResponse(isSpeakPost(DESIGN_PATH, RUN_TAG));
  await ui(page, "voice-design-run").click();
  const response = await designResponse;

  // 跳 4：请求体逐键（prompt / preview_text；无多余键）。
  expect(response.request().postDataJSON()).toEqual({
    prompt,
    preview_text: preview,
  });

  // 跳 5（末跳·服务端）：501 两键信封；本地轨响亮拒（云轨能力见文件头阻塞说明）。
  const requestId = await expectTrackUnsupported(
    response,
    "本地轨不支持音色设计",
  );

  // 跳 6（末跳·UI）：失败标题 ＋ 服务端原话；结果行不出现。
  await expect(ui(page, "voice-design-status")).toContainText("音色设计未成功，请重试。");
  await expect(ui(page, "voice-design-status")).toContainText("本地轨不支持音色设计");
  await expect(ui(page, "voice-design-result")).toHaveCount(0);

  // 末跳·盘：占位件被 `_discard_reserved_output` 清掉（无新文件、无 0 字节残留）。
  await expect.poll(() => outputFiles(), { timeout: 10_000 }).toEqual(before);

  // 末跳·日志：同一 X-Request-Id 的 warning 行与 uvicorn.access 行。
  await expectLogForRequest(requestId, "[speech/voice_design]", DESIGN_PATH);
});

// ── 音色库筛选 ─────────────────────────────────────────────────────────

test("【入口·素材库/音色】voice-filter-gender：选真实 Female 档 → setFilters.gender → 等值筛选上屏", async ({
  page,
}) => {
  await bootVoicePanel(page);

  const select = ui(page, "voice-filter-gender");
  await expect(select).toBeVisible();
  const options = await select.locator("option").allTextContents();
  // 真实目录（本机 SAPI 两把嗓音）两把都是 Female ⇒ 非空档只有 Female。
  expect(options).toContain("Female");

  const rows = ui(page, "voice-row");
  const total = await rows.count();
  expect(total).toBeGreaterThan(0);

  // 跳 1：onChange → setFilters.gender（非空档）。
  await select.selectOption("Female");
  await expect(select).toHaveValue("Female");
  await expect(rows).toHaveCount(total);
  for (let index = 0; index < total; index += 1) {
    await expect(rows.nth(index)).toContainText("Female");
  }

  // 反向：回「全部」⇒ 空值档不过滤，行数不变。
  await select.selectOption("");
  await expect(select).toHaveValue("");
  await expect(rows).toHaveCount(total);
});

test("【入口·素材库/音色】voice-filter-accent：无 accent 数据 ⇒ 控件隐藏；说明行按实际缺失项生成", async ({
  page,
}) => {
  const voices = await bootVoicePanel(page);
  const accents = collectVoiceValues(voices, "accent");
  const ages = collectVoiceValues(voices, "age");
  const select = ui(page, "voice-filter-accent");

  if (accents.length === 0) {
    // P-35：无可选值 ⇒ 控件收掉，不再留一个「只有全部」、点了没反应的死档。
    await expect(select).toHaveCount(0);
    // 收掉筛选不影响音色行本身（行全量仍在）。
    await expect(ui(page, "voice-row")).toHaveCount(voices.length);
  } else {
    await expect(select).toBeVisible();
    // 有数据 ⇒ 选项严格按数据派生（全部 + 去重排序）。
    expect(await select.locator("option").allTextContents()).toEqual(["全部", ...accents]);
    for (const accent of accents) {
      await select.selectOption(accent);
      await expect(select).toHaveValue(accent);
      await expect(ui(page, "voice-row")).toHaveCount(
        voices.filter((voice) => voice.accent === accent).length,
      );
    }
    await select.selectOption("");
    await expect(select).toHaveValue("");
    await expect(ui(page, "voice-row")).toHaveCount(voices.length);
  }

  // 说明行逐字＝**实际**缺失项：缺谁点谁，有数据的那个不许被说成缺失。
  const expectedNotice = expectedFilterNotice(accents, ages);
  const notice = ui(page, "voice-filter-unavailable");
  if (expectedNotice === null) {
    await expect(notice).toHaveCount(0);
  } else {
    await expect(notice).toHaveText(expectedNotice);
    for (const [label, values] of [["口音", accents], ["年龄", ages]] as const) {
      if (values.length > 0) await expect(notice).not.toContainText(label);
    }
  }
});

test("【入口·素材库/音色】voice-filter-age：无 age 数据 ⇒ 控件隐藏；说明行按实际缺失项生成", async ({
  page,
}) => {
  const voices = await bootVoicePanel(page);
  const accents = collectVoiceValues(voices, "accent");
  const ages = collectVoiceValues(voices, "age");
  const select = ui(page, "voice-filter-age");

  if (ages.length === 0) {
    // P-35：SAPI 的 Age 不经过 worker 的 `/voices` ⇒ 无可选值 ⇒ 控件收掉。
    await expect(select).toHaveCount(0);
    await expect(ui(page, "voice-row")).toHaveCount(voices.length);
  } else {
    await expect(select).toBeVisible();
    expect(await select.locator("option").allTextContents()).toEqual(["全部", ...ages]);
    for (const age of ages) {
      await select.selectOption(age);
      await expect(select).toHaveValue(age);
      await expect(ui(page, "voice-row")).toHaveCount(
        voices.filter((voice) => voice.age === age).length,
      );
    }
    await select.selectOption("");
    await expect(select).toHaveValue("");
    await expect(ui(page, "voice-row")).toHaveCount(voices.length);
  }

  const expectedNotice = expectedFilterNotice(accents, ages);
  const notice = ui(page, "voice-filter-unavailable");
  if (expectedNotice === null) {
    await expect(notice).toHaveCount(0);
  } else {
    await expect(notice).toHaveText(expectedNotice);
    for (const [label, values] of [["口音", accents], ["年龄", ages]] as const) {
      if (values.length > 0) await expect(notice).not.toContainText(label);
    }
  }
});

test("【入口·素材库/音色】voice-filter-unavailable：fixture 只缺年龄 ⇒ 说明行只点「年龄」，有数据的口音筛选照常", async ({
  page,
}) => {
  // P-35 的「只缺一个」分支真实本地目录造不出来（worker 只回 language/gender）⇒
  // 在 **HTTP 边界**喂一份只缺 age 的回体；客户端与面板本身不 mock。
  const fixture = [
    {
      voice_id: "p35-mandarin",
      name: "P35 普通话音色",
      language: "Chinese",
      gender: "Female",
      accent: "Mandarin",
    },
    {
      voice_id: "p35-plain",
      name: "P35 无口音音色",
      language: "Chinese",
      gender: "Male",
    },
  ];
  await page.route(/\/api\/speech\/voices$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(fixture),
    });
  });

  const voices = await bootVoicePanel(page);
  expect(voices).toHaveLength(fixture.length);

  // 缺 age ⇒ 只收 age；accent 有数据 ⇒ 照常显示，且等值筛仍工作。
  await expect(ui(page, "voice-filter-language")).toBeVisible();
  await expect(ui(page, "voice-filter-gender")).toBeVisible();
  const accent = ui(page, "voice-filter-accent");
  await expect(accent).toBeVisible();
  expect(await accent.locator("option").allTextContents()).toEqual(["全部", "Mandarin"]);
  await expect(ui(page, "voice-filter-age")).toHaveCount(0);

  // 说明行只说实际缺的那一个；不许把有数据的口音也捎上。
  const notice = ui(page, "voice-filter-unavailable");
  await expect(notice).toHaveText("当前语音源不提供年龄筛选");
  await expect(notice).not.toContainText("口音");

  await accent.selectOption("Mandarin");
  await expect(ui(page, "voice-row-name")).toHaveText(["P35 普通话音色"]);
  await accent.selectOption("");
  await expect(ui(page, "voice-row-name")).toHaveText(["P35 普通话音色", "P35 无口音音色"]);
});

// ── 自定义行复制 ───────────────────────────────────────────────────────

test("【入口·素材库/音色】voice-custom-copy：输入未命中 → 自定义行 → 复制 → 剪贴板逐字 → 标签「已复制」", async ({
  page,
}) => {
  await bootVoicePanel(page);
  const customVoiceId = `r14-custom-${RUN_TAG}`;

  // 跳 1：搜索框 onChange → query；与目录无精确匹配 ⇒ 自定义行上屏。
  await ui(page, "voice-search").fill(customVoiceId);
  await expect(ui(page, "voice-custom-row")).toBeVisible();
  await expect(ui(page, "voice-custom-row")).toContainText(customVoiceId);

  // 跳 2-3：CopyButton.copy → navigator.clipboard.writeText(trimmedQuery)。
  await ui(page, "voice-custom-copy").click();
  await expect(ui(page, "voice-custom-copy")).toHaveText("已复制");
  const clipboard = await page.evaluate(() => navigator.clipboard.readText());
  expect(clipboard).toBe(customVoiceId);
  await expect(ui(page, "voice-library-notice")).toHaveCount(0);
});

// ── 克隆表单四个字段（每格：onChange → state → 请求体逐键 → 501 回执）────

test("【入口·素材库/音色】voice-clone-audio：填路径 → 请求体 audio_path 逐字 → 501 → 失败面", async ({
  page,
}) => {
  await bootVoicePanel(page);
  await ui(page, "voice-clone-audio").fill(CLONE_INPUT_REL);
  await expect(ui(page, "voice-clone-audio")).toHaveValue(CLONE_INPUT_REL);

  const responsePromise = page.waitForResponse(isSpeakPost(CLONE_PATH, RUN_TAG));
  await ui(page, "voice-clone-run").click();
  const response = await responsePromise;

  expect(response.request().postDataJSON()).toEqual({
    audio_path: CLONE_INPUT_REL,
    need_noise_reduction: false,
    need_volume_normalization: false,
    aigc_watermark: false,
  });
  await expectTrackUnsupported(response, "本地轨不支持音色克隆");
  await expect(ui(page, "voice-clone-status")).toContainText("克隆失败");
  await expect(ui(page, "voice-clone-status")).toContainText("本地轨不支持音色克隆");
});

test("【入口·素材库/音色】voice-clone-prompt-audio：填提示音频路径 → 请求体 prompt_audio_path 逐字 → 501", async ({
  page,
}) => {
  await bootVoicePanel(page);
  const promptAudio = `audio/r14-prompt-${RUN_TAG}.wav`;
  await ui(page, "voice-clone-audio").fill(CLONE_INPUT_REL);
  await ui(page, "voice-clone-prompt-audio").fill(promptAudio);
  await ui(page, "voice-clone-prompt-text").fill(`r14 prompt text ${RUN_TAG}`);

  const responsePromise = page.waitForResponse(isSpeakPost(CLONE_PATH, RUN_TAG));
  await ui(page, "voice-clone-run").click();
  const response = await responsePromise;

  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body.prompt_audio_path).toBe(promptAudio);
  expect(body.prompt_text).toBe(`r14 prompt text ${RUN_TAG}`);
  await expectTrackUnsupported(response, "本地轨不支持音色克隆");
});

test("【入口·素材库/音色】voice-clone-prompt-text：填提示文本 → 请求体 prompt_text 逐字 → 501", async ({
  page,
}) => {
  await bootVoicePanel(page);
  const promptText = `r14 prompt text ${RUN_TAG}`;
  await ui(page, "voice-clone-audio").fill(CLONE_INPUT_REL);
  await ui(page, "voice-clone-prompt-audio").fill(`audio/r14-prompt-${RUN_TAG}.wav`);
  await ui(page, "voice-clone-prompt-text").fill(promptText);

  const responsePromise = page.waitForResponse(isSpeakPost(CLONE_PATH, RUN_TAG));
  await ui(page, "voice-clone-run").click();
  const response = await responsePromise;

  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body.prompt_text).toBe(promptText);
  await expectTrackUnsupported(response, "本地轨不支持音色克隆");
});

test("【入口·素材库/音色】voice-clone-demo-text：填试听文本（配 model）→ 请求体 demo_text 逐字 → 501", async ({
  page,
}) => {
  await bootVoicePanel(page);
  const demoText = `r14 demo text ${RUN_TAG}`;
  const demoModel = `r14-demo-model-${RUN_TAG}`;
  await ui(page, "voice-clone-audio").fill(CLONE_INPUT_REL);
  await ui(page, "voice-clone-demo-text").fill(demoText);
  await ui(page, "voice-clone-demo-model").fill(demoModel);

  const responsePromise = page.waitForResponse(isSpeakPost(CLONE_PATH, RUN_TAG));
  await ui(page, "voice-clone-run").click();
  const response = await responsePromise;

  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body.demo_text).toBe(demoText);
  expect(body.demo_model).toBe(demoModel);
  await expectTrackUnsupported(response, "本地轨不支持音色克隆");
});

test("【入口·素材库/音色】voice-clone-demo-model：只填试听模型 → 请求体 demo_model 逐字 → 501", async ({
  page,
}) => {
  await bootVoicePanel(page);
  const demoModel = `r14-demo-model-${RUN_TAG}`;
  await ui(page, "voice-clone-audio").fill(CLONE_INPUT_REL);
  await ui(page, "voice-clone-demo-model").fill(demoModel);

  const responsePromise = page.waitForResponse(isSpeakPost(CLONE_PATH, RUN_TAG));
  await ui(page, "voice-clone-run").click();
  const response = await responsePromise;

  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body.demo_model).toBe(demoModel);
  expect(body.demo_text).toBeUndefined();
  await expectTrackUnsupported(response, "本地轨不支持音色克隆");
});

// ── 克隆运行（完整末跳：回执体 ＋ UI ＋ 盘 ＋ 日志）──────────────────────

test("【入口·素材库/音色】voice-clone-run：点「克隆音色」→ POST → 501 回执 → 失败面 → 盘上无残留 → 同 req 日志", async ({
  page,
}) => {
  await bootVoicePanel(page);
  await ui(page, "voice-clone-audio").fill(CLONE_INPUT_REL);
  await expect(ui(page, "voice-clone-audio")).toHaveValue(CLONE_INPUT_REL);

  const before = outputFiles();
  const responsePromise = page.waitForResponse(isSpeakPost(CLONE_PATH, RUN_TAG));
  await ui(page, "voice-clone-run").click();
  const response = await responsePromise;

  // 跳 4：请求体逐键（本次音频路径 ＋ 三个布尔的有效值）。
  expect(response.request().postDataJSON()).toEqual({
    audio_path: CLONE_INPUT_REL,
    need_noise_reduction: false,
    need_volume_normalization: false,
    aigc_watermark: false,
  });

  // 跳 5（末跳·服务端）：501 两键信封。
  const requestId = await expectTrackUnsupported(
    response,
    "本地轨不支持音色克隆",
  );

  // 跳 6（末跳·UI）：失败标题 ＋ 服务端原话；结果行不出现。
  await expect(ui(page, "voice-clone-status")).toContainText("克隆失败");
  await expect(ui(page, "voice-clone-status")).toContainText("本地轨不支持音色克隆");
  await expect(ui(page, "voice-clone-result")).toHaveCount(0);

  // 末跳·盘：`voice-clone-demo-hub_*.mp3` 占位件不留（无新文件）。
  await expect.poll(() => outputFiles(), { timeout: 10_000 }).toEqual(before);

  // 末跳·日志：同一 X-Request-Id 的 warning 行与 uvicorn.access 行。
  await expectLogForRequest(requestId, "[speech/voice_clone]", CLONE_PATH);
});

// ── 设计表单两个字段 ───────────────────────────────────────────────────

test("【入口·素材库/音色】voice-design-prompt：填音色描述 → 请求体 prompt 逐字 → 501 回执", async ({
  page,
}) => {
  await bootVoicePanel(page);
  const prompt = `r14 design prompt ${RUN_TAG}`;
  const preview = `r14 design preview ${RUN_TAG}`;
  await ui(page, "voice-design-prompt").fill(prompt);
  await ui(page, "voice-design-preview").fill(preview);

  const responsePromise = page.waitForResponse(isSpeakPost(DESIGN_PATH, RUN_TAG));
  await ui(page, "voice-design-run").click();
  const response = await responsePromise;

  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body.prompt).toBe(prompt);
  expect(body.preview_text).toBe(preview);
  await expectTrackUnsupported(response, "本地轨不支持音色设计");
});

test("【入口·素材库/音色】voice-design-preview：填试听文本 → 请求体 preview_text 逐字 → 501 回执", async ({
  page,
}) => {
  await bootVoicePanel(page);
  const prompt = `r14 design prompt ${RUN_TAG}`;
  const preview = `r14 design preview ${RUN_TAG}`;
  await ui(page, "voice-design-prompt").fill(prompt);
  await ui(page, "voice-design-preview").fill(preview);

  const responsePromise = page.waitForResponse(isSpeakPost(DESIGN_PATH, RUN_TAG));
  await ui(page, "voice-design-run").click();
  const response = await responsePromise;

  const body = response.request().postDataJSON() as Record<string, unknown>;
  expect(body.preview_text).toBe(preview);
  expect(body.prompt).toBe(prompt);
  await expectTrackUnsupported(response, "本地轨不支持音色设计");
});

// ── 两条复制钮：只在成功结果行上存在 —— 云轨套餐阻塞 ─────────────────────

test("【阻塞证据·素材库/音色】voice-clone-copy：本地轨 501 后无结果行 ⇒ 复制钮不可达（云轨成功支待凭据）", async ({
  page,
}) => {
  await bootVoicePanel(page);
  await ui(page, "voice-clone-audio").fill(CLONE_INPUT_REL);

  const responsePromise = page.waitForResponse(isSpeakPost(CLONE_PATH, RUN_TAG));
  await ui(page, "voice-clone-run").click();
  const response = await responsePromise;
  await expectTrackUnsupported(response, "本地轨不支持音色克隆");

  // 产品边界：复制钮挂在 `cloneState.kind === "ok"` 的结果行里（VoicePanel.tsx:652-672），
  // 本地轨/云轨失败都没有这一行 ⇒ 本控件在无成功结果时不可触发。
  await expect(ui(page, "voice-clone-result")).toHaveCount(0);
  await expect(ui(page, "voice-clone-copy")).toHaveCount(0);
});

test("【阻塞证据·素材库/音色】voice-design-copy：本地轨 501 后无结果行 ⇒ 复制钮不可达（云轨成功支待凭据）", async ({
  page,
}) => {
  await bootVoicePanel(page);
  await ui(page, "voice-design-prompt").fill(`r14 design prompt ${RUN_TAG}`);
  await ui(page, "voice-design-preview").fill(`r14 design preview ${RUN_TAG}`);

  const responsePromise = page.waitForResponse(isSpeakPost(DESIGN_PATH, RUN_TAG));
  await ui(page, "voice-design-run").click();
  const response = await responsePromise;
  await expectTrackUnsupported(response, "本地轨不支持音色设计");

  // 产品边界：复制钮挂在 `designState.kind === "ok"` 的结果行里（VoicePanel.tsx:730-750）；
  // 无成功结果 ⇒ 本控件不可触发。
  await expect(ui(page, "voice-design-result")).toHaveCount(0);
  await expect(ui(page, "voice-design-copy")).toHaveCount(0);
});
