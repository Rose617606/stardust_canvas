import { test, expect } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { bootWorkspace } from "./helpers/realKit";
import { requireEnvOrSkip } from "./helpers/envGate";

/**
 * 哨兵 · A 验导入（真机层）：**列表出现 → 库内回读 sha 一致 → 参数数一致 → 重进仍在**。
 *
 * 判据先写"改坏会不会红"：
 *   - 导入回 200 但列表刷不出来（最容易的假绿）⇒ **①红**；
 *   - 导入把结构"清洗"过（跑得动、但跑的不是源文件）⇒ **② sha 断言红**；
 *   - 导入丢参数 ⇒ **③ 数量对不上红**（与 ② 互证）。
 *
 * 三格 ＋ 收尾格：
 *   ① 列表出现（**不是看接口 200**）—— 取导入回执里的真实 id 去行上找；
 *   ② 库内回读：`GET …/<id>/export` 的字节 **sha256 与源文件逐字一致**；
 *   ③ `POST …/draft-parameters` 的 `draft_parameters` 条数 ＝ 源 JSON 的 scalar 输入数；
 *   收尾：**重进页面**（reload）后该行仍在。
 *
 * 覆盖面：导入写库 → 列表可见 → 库内读回字节同源 → 参数清单条数 → 重进仍在。
 * 不覆盖面：重名退避（`名字-1`）的详情（回执 id 已按真实值取，退避对断言无影响）；
 *   13 种非法文件名/超限的 400 档（后端单测覆盖）；跑起来能不能出片（C-18 另立）。
 * 依据：《记录-20-auto 对照表》v1；`comfyui_workflows.py` 的 `import_workflow_route` docstring
 *   （200 `{workflow}`／multipart 字段 `file`）；`workflow_draft_params.py`（回体 `draft_parameters`）。
 * 素材：`工作流件-e2e-fl2v-k4s-1015.json`（6256 B／sha256 `5c5e748c…`／提交格式／5.17 s 判过成）。
 * ★ 写库声明：导入写 `<repo>/comfyui-workflows/<id>.json`（占用表已登记）；**测试结束按 id 删除**。
 * ★★ **退场自证＝整目录前后快照比对**（e1 2026-10-17 加码）：测试前/后各列一次目录全部文件名，
 *   **两份必须完全相同**（多一个少一个都红）。只查"自己那份不在了"不够——它查不出
 *   "我还弄坏了别的文件"或"历次运行留下的、名字不是这次 id 的垃圾"。
 * ★ **治本方向（不是本线今天的活）**：测试不该往**产品工作流库**里写；正解是**指向独立的库目录**
 *   （配置项）。在配置分开之前，"目录前后一致"是唯一兜底；**靠清理保平安已被证明不可靠**
 *   （`fs.rmSync` 中文名静默没删，实测留了 4 份垃圾而测试全绿）。
 * 刀：**外部脚本（不在本文件内），本文件不含变异动作；本次未复跑**。
 *   跑没跑过：**已演练 2026-10-17**——两把中刀单跑（测试侧模拟服务端行为，不碰生产文件）。
 *   记录：E 盘《真机-A验导入-只刀A-杀列表.txt》《真机-A验导入-只刀B-改回读.txt》
 *     《真机-A验导入-终版.txt》。
 *   证明到哪：刀A（导入后的列表 GET 回"导入前那份"）⇒ **①🔴**，`expect(locator).toBeVisible`
 *     12s 超时、`element(s) not found`（**列表出现 ≠ 接口 200** 这一格成立）；
 *     刀B（把回读字节的 `SaveVideo` 换成同长度 `SaveVideX`）⇒ **②🔴**，
 *     `Expected "5c5e748c…" / Received "45c01abd…"`（长度校验仍过，**sha 咬住内容**）；
 *     收刀复绿 **1 passed**。
 *   不证明：③ 未单独下刀（计数断言依赖后端 object_info 回体，改动面在后端；今天
 *     `draft=33 = sourceScalars=33` 只作互证，**不冒充有牙**）；也不证明"跑起来能出片"（C-18 另立）。
 * 环境口径：`网关 8821〔数据根=%TEMP%/2c-e2e/data-a11y；scratch=%TEMP%/2c-e2e/ws-a11y〕
 *   ／vite 5173／浏览器＝npx playwright test 每测自起独立实例`。
 */
test.setTimeout(120_000);

const SOURCE_PATH =
  "E:/H3云端卡备份/测试产物-20261015/05-端到端-修图到出片/工作流件-e2e-fl2v-k4s-1015.json";
const SOURCE_SHA256 = "5c5e748cd9b9425bb89ff506b025e94725cf0e8172d8e76c206cbcb88f54f401";
// ★ 必须由跑测的人给：写死开发树会让验证树上的“整目录前后快照自证”空转
//   （被写的库根本不是快照的那一个）。没给就红，不猜。
const LIBRARY_DIR = requireEnvOrSkip(
  "E2E_WORKFLOW_LIBRARY_DIR",
  "无法确定被测树的工作流库（拒绝默认到开发树）",
);

function sha256(buffer: Buffer): string {
  return crypto.createHash("sha256").update(buffer).digest("hex");
}

/** 删一个文件，遇 Windows 瞬态锁（`EBUSY`）重试退避——实测网关列库时会把文件短暂占住。
 *  ★ 只在清理用：最多约 4s；仍删不掉就抛出，让测试红（**垃圾不许绿着留下**）。 */
async function removeWithRetry(target: string): Promise<void> {
  for (let attempt = 0; attempt < 20; attempt += 1) {
    if (!fs.existsSync(target)) return;
    try {
      fs.unlinkSync(target);
      return;
    } catch (error) {
      if (attempt === 19) throw error;
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
  }
}

/** 源 JSON 的 scalar 输入数：submission 格式里 `inputs` 的值**不是数组**（数组＝连线）。 */
function countScalarInputs(document: Record<string, unknown>): number {
  let count = 0;
  for (const node of Object.values(document)) {
    if (typeof node !== "object" || node === null) continue;
    const inputs = (node as { inputs?: Record<string, unknown> }).inputs;
    if (typeof inputs !== "object" || inputs === null) continue;
    for (const value of Object.values(inputs)) {
      if (!Array.isArray(value)) count += 1;
    }
  }
  return count;
}

test("层2 · A 验导入：列表出现＋库内回读 sha 一致＋参数数一致＋重进仍在", async ({ page }) => {
  const sourceBytes = fs.readFileSync(SOURCE_PATH);
  expect(sha256(sourceBytes)).toBe(SOURCE_SHA256);
  const sourceDocument = JSON.parse(sourceBytes.toString("utf8")) as Record<string, unknown>;
  const expectedScalarCount = countScalarInputs(sourceDocument);

  // 退场自证的基线：整个库目录的文件名快照（排序后比）。
  const libraryFilesBefore = fs.readdirSync(LIBRARY_DIR).sort();

  await bootWorkspace(page);
  await page.locator('[data-testid="shell-sidebar"] [data-shell-page-id="workflows"]').click();
  await page.locator('[data-testid="comfyui-library-card"]').first().waitFor();

  let importedId = "";
  try {
    // 导入（UI 的 file input＝用户动作）。
    const importResponsePromise = page.waitForResponse(
      (response) =>
        response.url().includes("/api/comfyui/workflows/import") &&
        response.request().method() === "POST",
    );
    await page.locator('[data-testid="comfyui-library-import-input"]').setInputFiles(SOURCE_PATH);
    const importResponse = await importResponsePromise;
    expect(importResponse.status()).toBe(200);
    const importBody = (await importResponse.json()) as { workflow?: { id?: string } };
    importedId = importBody.workflow?.id ?? "";
    expect(importedId).not.toBe("");

    // ① 列表出现（不是看 200——刷不出来就是假绿）。
    const row = page.locator(
      `[data-testid="comfyui-library-card"][data-workflow-id="${importedId}"]`,
    );
    await expect(row).toBeVisible({ timeout: 10_000 });
    // ★ ① 的**原始读数**（不再只写"我看到了"）：定位器逐字 ＋ DOM 三格 ＋ 截图留档。
    const rowReading = await row.evaluate((element) => {
      const rect = element.getBoundingClientRect();
      return {
        testId: element.getAttribute("data-testid"),
        workflowId: element.getAttribute("data-workflow-id"),
        textContent: (element.textContent ?? "").trim().slice(0, 120),
        boundingBox: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
      };
    });
    const rowScreenshot = "E:/H3云端卡备份/测试产物-20261017/真机-A验导入-行读数.png";
    await row.screenshot({ path: rowScreenshot });
    // eslint-disable-next-line no-console
    console.log(
      `[import-roundtrip] rowLocator=${'[data-testid="comfyui-library-card"][data-workflow-id="' + importedId + '"]'} ` +
        `rowReading=${JSON.stringify(rowReading)} screenshot=${rowScreenshot}`,
    );

    // ② 库内回读：sha256 必须与源文件逐字一致（走浏览器 fetch，便于刀的 route 拦截）。
    const readback = await page.evaluate(async (url) => {
      const response = await fetch(url);
      if (!response.ok) return { status: response.status, base64: "" };
      const bytes = new Uint8Array(await response.arrayBuffer());
      let binary = "";
      const chunkSize = 0x2000;
      for (let index = 0; index < bytes.length; index += chunkSize) {
        binary += String.fromCharCode(...bytes.subarray(index, index + chunkSize));
      }
      return { status: response.status, base64: btoa(binary) };
    }, `/canvas-api/api/comfyui/workflows/${encodeURIComponent(importedId)}/export`);
    expect(readback.status).toBe(200);
    const readbackBytes = Buffer.from(readback.base64, "base64");
    expect(readbackBytes.length).toBe(sourceBytes.length);
    expect(sha256(readbackBytes)).toBe(SOURCE_SHA256);

    // ③ 参数数对得上。
    const draftResponse = await page.request.post(
      "/canvas-api/api/comfyui/workflows/draft-parameters",
      { data: { workflow_id: importedId } },
    );
    expect(draftResponse.status()).toBe(200);
    const draftBody = (await draftResponse.json()) as { draft_parameters?: unknown[] };
    const draftItems = draftBody.draft_parameters ?? [];
    // eslint-disable-next-line no-console
    console.log(
      `[import-roundtrip] id=${importedId} bytes=${readbackBytes.length} ` +
        `sha=${sha256(readbackBytes)} draft=${draftItems.length} sourceScalars=${expectedScalarCount}`,
    );
    expect(Array.isArray(draftItems)).toBe(true);
    expect(draftItems.length).toBe(expectedScalarCount);

    // 收尾：重进页面后仍在（"入仓的文件"与"库自己写的"两条路径的区别）。
    await page.reload();
    await page.locator('[data-testid="comfyui-library-card"]').first().waitFor({ timeout: 20_000 });
    await expect(
      page.locator(`[data-testid="comfyui-library-card"][data-workflow-id="${importedId}"]`),
    ).toBeVisible({ timeout: 10_000 });
  } finally {
    // 清理：只删本次导入的那一份（按 id，不做目录级清理）。
    // ★ 2026-10-17 实跑发现：`fs.rmSync` 在这条**中文文件名**路径上**静默没删**
    //   （首跑与两把刀各留一份，`ls` 四份残留、测试却绿）——与本机记忆
    //   「Node24 rmSync 中文路径静默崩溃」同族。改用 `unlinkSync`，并**加清理自证**：
    //   文件必须真的不在，否则本条红（清理失败也算测试失败，不能留垃圾还绿）。
    if (importedId !== "") {
      for (const suffix of [".json", ".manifest.json"]) {
        await removeWithRetry(path.join(LIBRARY_DIR, `${importedId}${suffix}`));
      }
      expect(fs.existsSync(path.join(LIBRARY_DIR, `${importedId}.json`))).toBe(false);
    }
    // ★★ 整目录退场自证：与测试前快照逐项相同（多一个少一个都红）。
    const libraryFilesAfter = fs.readdirSync(LIBRARY_DIR).sort();
    expect(libraryFilesAfter).toEqual(libraryFilesBefore);
  }
});
