import { test, expect } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { bootWorkspace } from "./helpers/realKit";

/**
 * 哨兵 · W-03 就地试跑一条工作流（真机层）。
 *
 * ## 这条证什么 / 不证什么
 * **证**：工作流页右栏「运行台」能从**真库**选件 → 拉参数草稿 → 填一个参数 → 真发
 * `POST /api/comfyui/workflows/<id>/run`（200＋`task_id`）→ 状态面出现并轮询到**终态**。
 * **不证**：产物画面符合提示词（无像素判据）；不证 agent 聊天里那张“跑/改工作流确认卡”
 * 的等价性（本仓没有聊天窗，运行台是**替代面**）；不证 run-status 各字段的业务语义。
 *
 * ## 判据来源
 * - 组件与常量：`web/src/comfyui/ComfyUiRunConsolePanel.tsx` 的
 *   `comfyui-run-panel`／`comfyui-run-picker`／`comfyui-run-params`／
 *   `comfyui-run-submit`／`comfyui-run-status`；终态提示词
 *   `comfyuiRunConstants.ts` 的 `COMFYUI_RUN_TERMINAL_HINT = "已终态"`。
 * - 传输面：`comfyuiRunApi.ts` 的 `runWorkflow`（`POST …/{id}/run` → `{ok, task_id}`）与
 *   `runStatus`（`GET /api/comfyui/runs/{id}/status`；路径常量在 `comfyuiRunConstants.ts`）。
 *
 * ## 刀（先写预测红形状，未跑）
 * - 选件后草稿拉不回来 ⇒ `comfyui-run-params` 20s 内不出现（红在等待草稿）。
 * - 提交不发请求 ⇒ `waitForResponse(/run)` 超时（红在请求没发）。
 * - 发了但状态不轮询 ⇒ `comfyui-run-status` 不出现／终态 10 分钟不到（红在终态等待）。
 *
 * 环境：真网关 8822／vite 5174；ComfyUI 隧道 6006。**要卡**（真任务）。
 * 证据：`E:/H3云端卡备份/测试产物-20261017/W03-就地试跑/证据-state.json`。
 */

test.setTimeout(15 * 60_000);

const EVIDENCE_DIR = "E:/H3云端卡备份/测试产物-20261017/W03-就地试跑";
const WORKFLOW_ID = "h3_t2v";

test("层2 · W-03 就地试跑：选件 → 填参 → 真 run → 轮询到终态", async ({ page }) => {
  fs.mkdirSync(EVIDENCE_DIR, { recursive: true });
  await bootWorkspace(page);

  // ── 1) 进工作流页（右栏＝运行台）───────────────────────────────────────
  const navItem = page.locator('[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]');
  await expect(navItem).toBeVisible({ timeout: 20_000 });
  await navItem.click();

  const panel = page.locator('[data-testid="comfyui-run-panel"]');
  await expect(panel).toBeVisible({ timeout: 20_000 });
  const picker = page.locator('[data-testid="comfyui-run-picker"]');
  await expect(picker).toBeVisible({ timeout: 20_000 });

  // ── 2) 从真库选一条（选不到就响亮失败，不静默跳过）─────────────────────
  const optionCount = await picker.locator("option").count();
  expect(optionCount, "运行台选件框没有任何工作流（库为空或列表没拉回来）").toBeGreaterThan(1);
  try {
    await picker.selectOption(WORKFLOW_ID);
  } catch {
    throw new Error(
      `运行台选件框里找不到 ${WORKFLOW_ID}——现有 option：` +
        (await picker.locator("option").allTextContents()).join(" / "),
    );
  }

  // ── 3) 等参数草稿，填提示词（真参数名从草稿来，不手抄节点 id）───────────
  const paramsSection = page.locator('[data-testid="comfyui-run-params"]');
  await expect(paramsSection).toBeVisible({ timeout: 30_000 });
  const promptParam = paramsSection.locator('[data-testid$="-prompt"]').first();
  await expect(promptParam).toBeVisible({ timeout: 20_000 });
  const prompt = `自动化哨兵·W03 就地试跑 ${Date.now()}`;
  await promptParam.fill(prompt);

  // ── 4) 真提交：抓 run 请求（URL 身份＋请求体＋回执）────────────────────
  const runResponsePromise = page.waitForResponse(
    (response) =>
      response.url().includes(`/api/comfyui/workflows/${WORKFLOW_ID}/run`) &&
      response.request().method() === "POST",
    { timeout: 30_000 },
  );
  const submit = page.locator('[data-testid="comfyui-run-submit"]');
  await expect(submit).toBeVisible({ timeout: 20_000 });
  await submit.click();
  const runResponse = await runResponsePromise;
  expect(runResponse.status()).toBe(200);
  const runBody = (await runResponse.json()) as { ok?: boolean; task_id?: string };
  expect(runBody.ok).toBe(true);
  const taskId = runBody.task_id ?? "";
  expect(taskId).not.toBe("");
  expect(runResponse.request().postData() ?? "").toContain(prompt);

  // ── 5) 状态面出现，并等自动轮询到终态（每 3s 一次；上界 10 分钟）────────
  const statusSection = page.locator('[data-testid="comfyui-run-status"]');
  await expect(statusSection).toBeVisible({ timeout: 20_000 });
  await expect(statusSection.getByText("已终态")).toBeVisible({ timeout: 10 * 60_000 });

  // 终态行原样留证（成功/失败都记；本件不把“失败”当通过，也不重试盖）。
  const statusText = (await statusSection.textContent()) ?? "";
  expect(statusText).not.toContain("…");

  // ── 6) 归档 ────────────────────────────────────────────────────────────
  const state = {
    at: new Date().toISOString(),
    workflow_id: WORKFLOW_ID,
    prompt,
    task_id: taskId,
    run_request_body: runResponse.request().postData() ?? "",
    run_status_text: statusText,
    output_paths:
      (await statusSection.locator("li").allTextContents()).map((item) => item.trim()) ?? [],
  };
  fs.writeFileSync(path.join(EVIDENCE_DIR, "证据-state.json"), JSON.stringify(state, null, 2));
});
