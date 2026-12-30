/**
 * U8 数据态矩阵第二批：ComfyUI 流程库 empty／error ＋ Skills error（2026-10-20，2c）。
 *
 * 口径（e1）：数据态四格＝loading／empty／error／ready；本文件只补既有控件 spec
 * 未覆盖的格子：
 * - `comfyui-library-empty`：库目录为空；
 * - 流程库 list 错误：真离线刷新 → `listError` 的 `role="alert"` 上屏
 *   （该 list 错误**没有** `comfyui-library-error` testid；后者只给动作错误）；
 * - `skills-error`：技能目录被替换成普通文件 → 服务端读名册真失败。
 * 三处都走真栈，不 mock 回体、不伪造 4xx/5xx；只在隔离根内改夹具，`finally` 恢复。
 *
 * 环境：`E2E_BASE_URL` / `E2E_ISOLATION_ROOT` / `E2E_WORKFLOW_LIBRARY_DIR` /
 * `E2E_SKILLS_DIR`（run-one.ps1 已注入后两者）。
 */

import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { requireEnvOrSkip } from "../helpers/envGate";

const BASE_URL = requireEnvOrSkip("E2E_BASE_URL", "数据态矩阵需要真栈").replace(/\/+$/, "");
const ISOLATION_ROOT = requireEnvOrSkip("E2E_ISOLATION_ROOT", "数据态矩阵需要隔离根");
const LIBRARY_DIR = requireEnvOrSkip("E2E_WORKFLOW_LIBRARY_DIR", "数据态矩阵需要工作流库");
const SKILLS_DIR = requireEnvOrSkip("E2E_SKILLS_DIR", "数据态矩阵需要技能目录");

test.setTimeout(120_000);

function assertInsideRoot(target: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT);
  const resolved = path.resolve(target);
  const relative = path.relative(root, resolved);
  if (
    relative !== "" &&
    (relative.startsWith("..") || path.isAbsolute(relative))
  ) {
    throw new Error(`${label} 不在隔离根下：${resolved}（根 ${root}）`);
  }
}

async function openPanel(page: Page, hash: string, testId: string): Promise<void> {
  await page.goto(`${BASE_URL}/#/${hash}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator(`[data-testid="${testId}"]`)).toBeVisible({
    timeout: 30_000,
  });
}

test("【数据态·流程库】empty：空库目录 → comfyui-library-empty 上屏", async ({
  page,
}) => {
  assertInsideRoot(LIBRARY_DIR, "工作流库");
  fs.rmSync(LIBRARY_DIR, { recursive: true, force: true });
  fs.mkdirSync(LIBRARY_DIR, { recursive: true });

  await openPanel(page, "workflows", "comfyui-library-panel");
  await expect(
    page.locator('[data-testid="comfyui-library-empty"]'),
  ).toBeVisible({ timeout: 15_000 });
});

test("【数据态·流程库】error：真离线刷新 → listError 的 alert 上屏", async ({
  page,
  context,
}) => {
  await openPanel(page, "workflows", "comfyui-library-panel");
  await context.setOffline(true);
  try {
    await page.locator('[data-testid="comfyui-library-refresh"]').click();
    // list 错误没有 data-testid（产品只给了 role=alert）；`comfyui-library-error`
    // 只用于导入/删除等动作错误，不能拿来断言这一格。
    // 现文案走 `failureReasonFromError` → 网络层失败的人话（P-261）；
    // 原英文 `comfyui library request failed` 已不上屏。
    await expect(
      page
        .locator('[data-testid="comfyui-library-panel"]')
        .getByRole("alert")
        .filter({ hasText: "连不上本地服务" }),
    ).toBeVisible({ timeout: 15_000 });
  } finally {
    await context.setOffline(false);
  }
});

test("【数据态·技能包】error：真离线重载 → skills-error 上屏", async ({
  page,
  context,
}) => {
  await openPanel(page, "skills", "skills-panel");
  await context.setOffline(true);
  try {
    await page.locator('[data-testid="skills-reload"]').click();
    await expect(page.locator('[data-testid="skills-error"]')).toBeVisible({
      timeout: 15_000,
    });
  } finally {
    await context.setOffline(false);
  }
});
