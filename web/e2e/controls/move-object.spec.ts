/**
 * 层 2 · 控件级 · 移物（移动对象）—— **dev 定稿后的控件链**
 *
 * 计划：move-object 控件测试计划（2026-10-19，不入本仓）
 * 契约定稿（e1 2026-10-19）：
 * - 图片卡「移动对象」→ **对话框**；label「位置描述」；testid：
 *   `move-object-dialog` / `move-object-position-input` / `move-object-submit` /
 *   `move-object-cancel` / `move-object-error`。
 * - **无框选层/选区示意图**；`image_paths` **1 条源图**；字段 `prompt` 必填，
 *   trim 后空/纯空白本地挡、不发 POST；最大 500。
 * - 成功：真 `POST /api/edit/move-object` → 201；卡上出现产物。
 * - 旧“两图（示意图+源图）”语义作废，不再按旧形状断言。
 *
 * ## 运行门槛
 * P-453（2026-11-08）起移物灰度：`MOVE_OBJECT_ENABLED=false`，入口可见但禁用。
 * - **默认路径**（不带 `E2E_MOVE_OBJECT_READY`）：跑「灰度期应 disabled」那一条；
 * - 开回后（`E2E_MOVE_OBJECT_READY=1`）：跑完整控件链。
 * 跑之前先回源读四处：`mediaEditOps.ts` / `media_editor.py` / `mediaEditApi.ts` /
 * `comfyui-workflows/` 的 `qwen_image_edit`。**不照旧记忆写。**
 *
 * ## 前置
 * 隔离工作区里必须已有一张**图片产品卡**（带 `media-node-edit-move-object`）。
 * 夹具：move-object 源图 512（runner 侧准备，不入本仓）。
 * 本文件不负责造卡；runner 用真 API 把夹具导入并建卡（同 gap-b1 的
 * `import-external` → `canvas/media-node`）。
 *
 * ## 不证明
 * 不证明移动质量、不证明模型语义、不证明云端轨；质量归 E 620/用户目检。
 * 不对 4xx/5xx 用 `page.route` 伪造；失败路径归 E 620 真栈。
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Page } from "@playwright/test";

import { bootWorkspace } from "../helpers/realKit";
import { skipIfAnyEnvMissing } from "../helpers/envGate";

// P-426 口径：缺隔离栈 env 时整文件跳过，不把环境缺失当产品红。
skipIfAnyEnvMissing(
  ["E2E_ISOLATION_ROOT", "E2E_GATEWAY_URL"],
  "移物灰度断言需要隔离栈（夹具导入＋真网关）",
);

const MOVE_OBJECT_API_PATH = "/api/edit/move-object";
const MOVE_OBJECT_BUTTON_TESTID = "media-node-edit-move-object";
const DIALOG_TESTID = "move-object-dialog";
const INPUT_TESTID = "move-object-position-input";
const SUBMIT_TESTID = "move-object-submit";
const ERROR_TESTID = "move-object-error";
const NOTE_TESTID = "media-node-edit-note";
const PROMPT_MAX_LENGTH = 500;
const RESPONSE_TIMEOUT_MS = 10 * 60_000;
const UI_TIMEOUT_MS = 20_000;
const MOVE_OBJECT_READY = process.env.E2E_MOVE_OBJECT_READY === "1";
const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(SPEC_DIR, "../../../..");
const DEFAULT_FIXTURE = path.resolve(
  REPO_ROOT,
  "temp", "2c-ab", "controls", "move-object-20261019", "move-object-source-512.png",
);
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

function ui(page: Page, testId: string) {
  return page.locator(`[data-testid="${testId}"]`);
}

function requireEnv(name: string): string {
  const value = process.env[name];
  if (value === undefined || value.trim() === "") {
    throw new Error(`${name} is required: run this spec against the isolated move-object stack`);
  }
  return value;
}

function assertUnderIsolationRoot(candidate: string): void {
  const root = path.resolve(requireEnv("E2E_ISOLATION_ROOT")).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  if (resolved !== root && !resolved.startsWith(`${root}${path.sep}`)) {
    throw new Error(`fixture escapes isolation root: ${resolved} (root=${root})`);
  }
}

async function apiJson(
  method: "POST",
  apiPath: string,
  payload: unknown,
): Promise<{ status: number; body: Record<string, unknown> }> {
  const gateway = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
  const response = await fetch(`${gateway}${apiPath}`, {
    method,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = (await response.json()) as Record<string, unknown>;
  return { status: response.status, body };
}

/** 用真 API 造一张图片产品卡（夹具进隔离根），再让页面加载它。 */
async function seedImageCard(): Promise<string> {
  const fixtureSource = process.env.E2E_MOVE_OBJECT_FIXTURE ?? DEFAULT_FIXTURE;
  if (!fs.existsSync(fixtureSource)) {
    throw new Error(`移物夹具不存在：${fixtureSource}（可用 E2E_MOVE_OBJECT_FIXTURE 指定）`);
  }
  const fixtureDir = path.join(requireEnv("E2E_ISOLATION_ROOT"), "fixtures");
  const fixturePath = path.join(fixtureDir, `move-object-${RUN_TAG}.png`);
  assertUnderIsolationRoot(fixturePath);
  fs.mkdirSync(fixtureDir, { recursive: true });
  fs.copyFileSync(fixtureSource, fixturePath);

  const imported = await apiJson("POST", "/api/files/import-external", { paths: [fixturePath] });
  expect(imported.status, "POST /api/files/import-external").toBe(201);
  const importedRows = imported.body.imported;
  if (!Array.isArray(importedRows) || importedRows.length !== 1) {
    throw new Error(`import-external imported shape: ${JSON.stringify(importedRows)}`);
  }
  const assetPath = (importedRows[0] as Record<string, unknown>).path;
  if (typeof assetPath !== "string" || assetPath === "") {
    throw new Error(`import-external asset path missing: ${JSON.stringify(importedRows[0])}`);
  }

  const node = await apiJson("POST", "/api/canvas/media-node", {
    assetPath,
    position: { x: 240, y: 220 },
  });
  expect(node.status, "POST /api/canvas/media-node").toBe(201);
  const nodeId = node.body.nodeId;
  if (typeof nodeId !== "string" || !/^[A-Za-z0-9_-]+$/.test(nodeId)) {
    throw new Error(`media-node nodeId shape: ${JSON.stringify(node.body)}`);
  }
  return nodeId;
}

test.describe("移物控件级（灰度／定稿后）", () => {
  test("灰度期（MOVE_OBJECT_ENABLED=false）：入口可见但禁用，理由上屏，点不开对话框", async ({
    page,
  }) => {
    test.skip(
      MOVE_OBJECT_READY,
      "E2E_MOVE_OBJECT_READY=1 是开回后的全链；灰度断言只在默认路径跑",
    );
    const nodeId = await seedImageCard();
    await bootWorkspace(page);
    const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
    await expect(card).toBeVisible({ timeout: UI_TIMEOUT_MS });
    await card.locator('[data-testid="media-node-detail-open"]').click();
    await expect(page.locator('[data-testid="media-node-detail-dialog"]')).toBeVisible({
      timeout: UI_TIMEOUT_MS,
    });

    const button = page
      .locator(`[data-testid="${MOVE_OBJECT_BUTTON_TESTID}"]`)
      .first();
    await expect(button, "灰度期入口必须仍在（不隐藏）").toBeVisible({
      timeout: UI_TIMEOUT_MS,
    });
    await expect(button, "MOVE_OBJECT_ENABLED=false ⇒ 入口应 disabled").toBeDisabled();
    await expect(button).toHaveText(/移动对象/);

    // 禁用理由走按钮下面那行可见小字；aria-describedby 指过去（读屏可达）。
    const describedBy = await button.getAttribute("aria-describedby");
    expect(describedBy, "灰度禁用理由应挂到 aria-describedby").toBeTruthy();
    const reason = await button.evaluate((element) => {
      const id = element.getAttribute("aria-describedby");
      return id === null ? null : (document.getElementById(id)?.textContent ?? "").trim();
    });
    expect(reason, "灰度期可见理由").toBe("暂不可用：指令跟随优化中");

    // 原生 disabled 不派发 click：强点也不得开对话框。
    await button.click({ force: true }).catch(() => undefined);
    await page.waitForTimeout(300);
    await expect(page.locator(`[data-testid="${DIALOG_TESTID}"]`)).toHaveCount(0);
  });

  test("图片卡 → 移动对象 → 位置描述 → 提交可达", async ({ page }) => {
    test.skip(
      !MOVE_OBJECT_READY,
      "移物处于灰度（MOVE_OBJECT_ENABLED=false）；开回后 E2E_MOVE_OBJECT_READY=1 再跑全链",
    );
    test.setTimeout(RESPONSE_TIMEOUT_MS + 60_000);
    const nodeId = await seedImageCard();
    await bootWorkspace(page);
    const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
    await expect(card).toBeVisible({ timeout: UI_TIMEOUT_MS });
    const button = card.locator(`[data-testid="${MOVE_OBJECT_BUTTON_TESTID}"]`).first();
    await expect(button).toBeEnabled({ timeout: UI_TIMEOUT_MS });
    await button.click();

    const dialog = ui(page, DIALOG_TESTID);
    await expect(dialog).toBeVisible({ timeout: UI_TIMEOUT_MS });
    const input = ui(page, INPUT_TESTID);
    await expect(input).toBeVisible({ timeout: UI_TIMEOUT_MS });
    // 旧框选语义不得回潮：一旦出现 region-select 层，这条就红。
    await expect(page.locator('[data-testid^="region-select-"]')).toHaveCount(0);

    // 空/纯空白：本地挡、不 POST、保留输入。
    const requests: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && request.url().includes(MOVE_OBJECT_API_PATH)) {
        requests.push(request.postData() ?? "");
      }
    });
    await input.fill("   ");
    await ui(page, SUBMIT_TESTID).click();
    await expect(ui(page, ERROR_TESTID)).toBeVisible({ timeout: UI_TIMEOUT_MS });
    expect(await input.inputValue(), "空描述被本地挡后应保留输入").toBe("   ");
    expect(requests, "空/纯空白不得发 POST").toHaveLength(0);

    // 超长：textarea 的 maxLength 会把 fill 截到 500；要验“第二道提交校验”，
    // 必须用原生 setter + input 事件绕过 maxLength（对话框注释里写明这一格）。
    const tooLong = "移".repeat(PROMPT_MAX_LENGTH + 1);
    await input.evaluate((element, value) => {
      const textarea = element as HTMLTextAreaElement;
      const setter = Object.getOwnPropertyDescriptor(
        HTMLTextAreaElement.prototype,
        "value",
      )?.set;
      setter?.call(textarea, value);
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
    }, tooLong);
    await expect(input).toHaveValue(tooLong);
    await ui(page, SUBMIT_TESTID).click();
    await expect(ui(page, ERROR_TESTID)).toBeVisible({ timeout: UI_TIMEOUT_MS });
    expect(requests, "超长描述不得发 POST").toHaveLength(0);

    // 有效描述：恰一发 POST，体为 1 条源图＋prompt。
    const prompt = "把画面里的红方块移到右上角";
    await input.fill(prompt);
    const responsePromise = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname.endsWith(MOVE_OBJECT_API_PATH),
      { timeout: RESPONSE_TIMEOUT_MS },
    );
    await ui(page, SUBMIT_TESTID).click();
    const response = await responsePromise;
    const request = response.request();
    const body = request.postDataJSON() as Record<string, unknown>;
    expect(response.status(), `POST ${MOVE_OBJECT_API_PATH}`).toBe(201);
    expect(Array.isArray(body.image_paths), "image_paths 必须是数组").toBe(true);
    expect((body.image_paths as unknown[]).length, "文字描述模式只传 1 条源图").toBe(1);
    expect(body.prompt, "prompt 原样进请求体").toBe(prompt);
    expect(body.filename, "请求体应带产物名").toBeTruthy();
    expect(requests, "有效提交只发一发").toHaveLength(1);
    expect((requests[0] ?? "").length, "prompt 上限 500 不应被截断成空").toBeGreaterThan(0);
    expect(JSON.stringify(body)).toContain(prompt);

    const result = (await response.json()) as Record<string, unknown>;
    expect(result.ok, "201 回体必须是成功").toBe(true);
    expect(typeof result.path, "回体应带产物路径").toBe("string");
    await expect(ui(page, NOTE_TESTID)).toContainText(String(result.path), {
      timeout: UI_TIMEOUT_MS,
    });

    // 提交后对话框应收起；不把“还开着”当成功。
    await expect(dialog).toBeHidden({ timeout: UI_TIMEOUT_MS });
  });
});
