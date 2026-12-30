/**
 * 层 2 · 控件 · 模型台「模型包」（P-164 同期新增 UI）。
 *
 * ★ 2026-10-23（用户拍板）：模型台的「模型目录」（P-140b）与「音色」（迁素材库）
 * 两页签先后退役 ⇒ 当时本页只剩「模型包」一块，页签壳整体退役。本件入口随之从
 * "点页签"改为"直接落页"，并把旧锚 `models-tab-*` 钉成"一个都不许回来"。
 *
 * ★ **2026-10-27（用户重新拍板 · P-307）：模型台恢复两页签**——「模型包」（产品给你的：
 * 下载/安装）／「模型目录」（你自己已有的：只指路，不下载不安装）。P-140b 那条
 * "本页没有页签"的判据作废；**音色仍留素材库，不随本项回迁**。本件起手式仍是
 * "直接落页"——默认页签就是「模型包」，**面板落页即挂、不等点**；旧锚
 * `models-tab-*` 依旧一个都不许回来（新页签不带这套锚）。页签壳如实＝
 * **恰一个 tablist、三个 tab**（与 `ModelsPage.test.tsx` 的守卫同批）。
 * ★ **2026-11-07（用户改拍 · 0.3.7）**：恢复第三页签「云端模型配置」（P-412 界面入口）。
 *
 * ## 为什么这一份用 fake route
 *
 * 本轮**不跑真下载**：模型包安装会拉 GB 级权重，不是 e2e 该做的事。这里只钉
 * **UI 与客户端契约**：
 * - 真 gateway＋真 vite，页面、客户端、解析器全部跑真身；
 * - 仅把 `/canvas-api/api/runtime/models/{status,install,cancel}` 三条**后端口**
 *   换成可控快照（2xx；不用 4xx/5xx 造假）；
 * - 末跳断言落在出网体（`{}` vs `{packs:[...]}`）、按下的按钮与上屏状态。
 * 真装、真取消收口另排「最终包」，不在本件。
 *
 * ## 钉的六件事
 *
 * ① 模型台**三页签**（2026-10-27 P-307 恢复前两枚；2026-11-07 · 0.3.7 恢复云端第三枚；
 *    旧锚 `models-tab-*` 不复用），默认停在「模型包」⇒ 落页即挂载「模型包」面板，不等点；
 * ② 安装全部＝POST install body `{}`，受理后显示等待提示、轮询到 downloading 出取消钮；
 * ③ 单包安装＝POST install body `{"packs":["image"]}`；
 * ④ 取消钮**只在活跃 operation** 出现；点击＝POST cancel（body `{}`），受理出等待提示；
 * ⑤ 取消收口（state=cancelled + error.code=cancelled）＝状态「已取消」，不弹错误卡；
 * ⑥ 失败态错误卡可重试：重试按**同一目标**重发 install（这里目标为空 ⇒ body `{}`）。
 *
 * ## 环境
 * - `E2E_BASE_URL`（真 vite；例如 http://localhost:5372）必填；
 * - 本件不读 `E2E_GATEWAY_URL`——模型包三口全部由 fake route 接管，其余请求照走真网关。
 */

import { expect, test, type Locator, type Page, type Route } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

const BASE_URL = requireEnvOrSkip("E2E_BASE_URL", "run this spec against an isolated vite stack")
  .trim()
  .replace(/\/+$/, "");

test.setTimeout(120_000);

/** 面板埋点走 `data-testid`；Playwright 的 testIdAttribute 指向 `data-action-ui-id`，
 * 所以这里显式寻址（与 `models-preferences-misc.spec.ts` 的 `ui()` 同口径）。 */
function ui(page: Page, testId: string): Locator {
  return page.locator(`[data-testid="${testId}"]`);
}

const MODELS_PATH = "/#/models";
const MODELS_API_PATTERN = "**/canvas-api/api/runtime/models/**";

/** 模型台三页签（2026-10-27 P-307 恢复前两枚；2026-11-07 · 0.3.7 恢复云端第三枚）：
 *  标签文案与 `ModelsPage.tsx` 的 `MODELS_PAGE_TABS` 同值——顺序＝供货 → 寻址 → 凭据；
 *  默认停在「模型包」。 */
const MODELS_TABLIST_NAME = "模型台分区";
const MODEL_PACKS_TAB_LABEL = "模型包";
const MODEL_DIRECTORY_TAB_LABEL = "模型目录";
const CLOUD_MODELS_TAB_LABEL = "云端模型配置";

const GIB = 1024 ** 3;
const SECONDS_NOW = Math.floor(Date.now() / 1000);

/** 后端 `_file_snapshot` 的真实键形（camelCase；status 口原样回）。 */
const RAW_FILE = {
  file: "qwen_image_vae.safetensors",
  targetSubdir: "vae",
  relativePath: "vae/qwen_image_vae.safetensors",
  sizeBytes: GIB,
  installed: false,
  bytesOnDisk: 0,
  partialBytes: 0,
  license: "Apache-2.0",
  sha256: null,
  error: null,
};

function rawPack(id: string, label: string): Record<string, unknown> {
  return {
    id,
    kind: "image",
    label,
    fileCount: 1,
    totalBytes: GIB,
    installedBytes: 0,
    missingBytes: GIB,
    installed: false,
    files: [RAW_FILE],
  };
}

/** 活跃下载的 operation 形状（轮询口回；取消钮的判据是它存在且未收口）。 */
function downloadingOperation(packIds: readonly string[]): Record<string, unknown> {
  return {
    operationId: "op-e2e-1",
    kind: "install",
    phase: "downloading",
    progress: 0.25,
    packs: [...packIds],
    currentFile: RAW_FILE.file,
    filesTotal: 2,
    filesDone: 1,
    bytesTotal: GIB,
    bytesDone: GIB / 4,
    startedAt: SECONDS_NOW,
    finishedAt: null,
  };
}

function status(
  state: string,
  overrides: Record<string, unknown> = {},
): Record<string, unknown> {
  return {
    schemaVersion: 1,
    state,
    packs: [rawPack("image", "图像基础包"), rawPack("video", "视频基础包")],
    totalBytes: GIB * 2,
    installedBytes: 0,
    missingBytes: GIB * 2,
    operation: null,
    error: null,
    updatedAt: SECONDS_NOW,
    ...overrides,
  };
}

/** 测试侧可控的模型包后端替身（只接管三口；别的请求一律放行给真网关）。 */
class FakeModelPackBackend {
  snapshot: Record<string, unknown> = status("missing");
  readonly installBodies: unknown[] = [];
  readonly cancelBodies: unknown[] = [];
  /** 安装受理后**第一次** status 仍回旧快照（面板的受理提示要靠它露面），
   * 第二次（1.5s 轮询）才翻 downloading——与真网关"202 受理 ≠ 立刻开跑"同形。 */
  private pendingInstall: { readonly packIds: readonly string[] } | null = null;
  private servedStatusSinceInstall = false;

  async install(page: Page): Promise<void> {
    await page.route(MODELS_API_PATTERN, (route: Route) => this.handle(route));
  }

  private async handle(route: Route): Promise<void> {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;

    if (pathname.endsWith("/status")) {
      if (this.pendingInstall !== null) {
        if (!this.servedStatusSinceInstall) {
          this.servedStatusSinceInstall = true;
        } else {
          this.snapshot = status("downloading", {
            operation: downloadingOperation(this.pendingInstall.packIds),
          });
          this.pendingInstall = null;
          this.servedStatusSinceInstall = false;
        }
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(this.snapshot),
      });
      return;
    }
    if (pathname.endsWith("/install")) {
      this.installBodies.push(request.postDataJSON());
      const body = request.postDataJSON() as { packs?: string[] };
      const packIds = Array.isArray(body?.packs) ? body.packs : ["image", "video"];
      this.pendingInstall = { packIds };
      this.servedStatusSinceInstall = false;
      await route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          operationId: "op-e2e-1",
          state: "downloading",
          accepted: true,
        }),
      });
      return;
    }
    if (pathname.endsWith("/cancel")) {
      this.cancelBodies.push(request.postDataJSON());
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          operationId: null,
          state: "downloading",
          accepted: true,
          operation: null,
        }),
      });
      return;
    }
    await route.continue();
  }
}

/** 起模型台（三口 fake 已就位）。★ 2026-10-27 P-307 两页签恢复，但默认页签＝「模型包」
 *  ⇒ 落页即挂载，仍无需点页签。 */
async function bootModelPacks(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}${MODELS_PATH}`);
  await expect(ui(page, "model-pack-panel")).toBeVisible();
}

test("【模型台·模型包】三页签如实（恰一个 tablist：模型包／模型目录／云端模型配置，默认模型包；旧锚一个都不在）；落页即挂载「模型包」面板，初始未安装不出取消钮（P-164）", async ({
  page,
}) => {
  const backend = new FakeModelPackBackend();
  await backend.install(page);

  await page.goto(`${BASE_URL}${MODELS_PATH}`);

  // ① 沿革：2026-10-23 模型目录（P-140b）与音色（迁素材库）先后退役；**2026-10-27 用户
  //    重新拍板（P-307）恢复两页签**（模型包／模型目录；非借壳还阳——语义已换成「本机目录
  //    寻址」；云端配置先于 11-05 退 0.4，又于 2026-11-07 用户改拍随 0.3.7 恢复）。`models-tab-*`
  //    是退役那套旧锚，一个都不许回来（新页签不带此锚）；页签壳如实＝**恰一个 tablist、三个 tab**，
  //    默认停在「模型包」——口径与 `ModelsPage.test.tsx` 的守卫同批。
  await expect(page.locator('[data-action-ui-id^="models-tab-"]')).toHaveCount(0);
  await expect(page.getByRole("tablist")).toHaveCount(1);
  const modelsTablist = page.getByRole("tablist", { name: MODELS_TABLIST_NAME });
  await expect(modelsTablist).toHaveCount(1);
  await expect(modelsTablist.getByRole("tab")).toHaveText([
    MODEL_PACKS_TAB_LABEL,
    MODEL_DIRECTORY_TAB_LABEL,
    CLOUD_MODELS_TAB_LABEL,
  ]);
  await expect(
    modelsTablist.getByRole("tab", { name: MODEL_PACKS_TAB_LABEL, exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(
    modelsTablist.getByRole("tab", { name: MODEL_DIRECTORY_TAB_LABEL, exact: true }),
  ).toHaveAttribute("aria-selected", "false");
  await expect(
    modelsTablist.getByRole("tab", { name: CLOUD_MODELS_TAB_LABEL, exact: true }),
  ).toHaveAttribute("aria-selected", "false");

  await expect(ui(page, "model-pack-panel")).toBeVisible();
  await expect(ui(page, "model-pack-state")).toHaveText("未安装", { timeout: 15_000 });

  // 没有活跃 operation ⇒ 没有取消钮。
  await expect(ui(page, "model-pack-cancel")).toHaveCount(0);
  await expect(ui(page, "model-pack-install-all")).toHaveText("安装全部");
  await expect(ui(page, "model-pack-install-image")).toBeVisible();
  await expect(ui(page, "model-pack-install-video")).toBeVisible();
});

test("【模型台·模型包】安装全部 ⇒ POST install body {}；受理提示上屏，轮询到 downloading 出取消钮", async ({
  page,
}) => {
  const backend = new FakeModelPackBackend();
  await backend.install(page);
  await bootModelPacks(page);
  await expect(ui(page, "model-pack-state")).toHaveText("未安装", { timeout: 15_000 });

  const installRound = page.waitForRequest(
    (request) =>
      request.method() === "POST" && request.url().endsWith("/api/runtime/models/install"),
  );
  await ui(page, "model-pack-install-all").click();
  const installRequest = await installRound;

  // ② 安装全部 = `{}`（不传 packs）。
  expect(installRequest.postDataJSON()).toEqual({});
  expect(backend.installBodies).toEqual([{}]);

  // 202 只代表受理；面板给等待提示，然后靠轮询翻到 downloading。
  await expect(ui(page, "model-pack-accepted")).toBeVisible({ timeout: 15_000 });
  await expect(ui(page, "model-pack-state")).toHaveText("下载中", { timeout: 15_000 });
  await expect(ui(page, "model-pack-operation")).toBeVisible();
  await expect(ui(page, "model-pack-cancel")).toBeVisible();
  await expect(ui(page, "model-pack-cancel")).toHaveText("取消下载");
});

test("【模型台·模型包】单包安装 ⇒ POST install body {\"packs\":[\"image\"]}", async ({ page }) => {
  const backend = new FakeModelPackBackend();
  await backend.install(page);
  await bootModelPacks(page);
  await expect(ui(page, "model-pack-state")).toHaveText("未安装", { timeout: 15_000 });

  const installRound = page.waitForRequest(
    (request) =>
      request.method() === "POST" && request.url().endsWith("/api/runtime/models/install"),
  );
  await ui(page, "model-pack-install-image").click();
  const installRequest = await installRound;

  expect(installRequest.postDataJSON()).toEqual({ packs: ["image"] });
  expect(backend.installBodies).toEqual([{ packs: ["image"] }]);
  await expect(ui(page, "model-pack-state")).toHaveText("下载中", { timeout: 15_000 });
});

test("【模型台·模型包】取消钮只在活跃时出现；点击 POST cancel（body {}）→ 等待提示；收口后不弹错误卡", async ({
  page,
}) => {
  const backend = new FakeModelPackBackend();
  backend.snapshot = status("downloading", {
    operation: downloadingOperation(["image", "video"]),
  });
  await backend.install(page);
  await bootModelPacks(page);

  const cancelButton = ui(page, "model-pack-cancel");
  await expect(cancelButton).toBeVisible({ timeout: 15_000 });
  await expect(cancelButton).toHaveText("取消下载");

  const cancelRound = page.waitForRequest(
    (request) =>
      request.method() === "POST" && request.url().endsWith("/api/runtime/models/cancel"),
  );
  await cancelButton.click();
  const cancelRequest = await cancelRound;

  // ④ 取消出网体＝空对象 `{}`。
  expect(cancelRequest.postDataJSON()).toEqual({});
  expect(backend.cancelBodies).toEqual([{}]);

  // 202/200 都只代表受理：按钮变「等待取消…」，面板不提前改状态。
  await expect(ui(page, "model-pack-cancel-accepted")).toBeVisible({ timeout: 15_000 });
  await expect(cancelButton).toHaveText("等待取消…");
  await expect(cancelButton).toBeDisabled();

  // ⑤ 收口：state=cancelled + error.code=cancelled ⇒ 「已取消」，错误卡不出现。
  backend.snapshot = status("cancelled", {
    operation: { ...downloadingOperation(["image", "video"]), phase: "cancelled", finishedAt: SECONDS_NOW },
    error: {
      code: "cancelled",
      message: "下载已取消",
      retryable: false,
      phase: "cancelled",
      at: SECONDS_NOW,
    },
  });
  await expect(ui(page, "model-pack-state")).toHaveText("已取消", { timeout: 10_000 });
  await expect(ui(page, "model-pack-error")).toHaveCount(0);
  await expect(ui(page, "model-pack-cancel")).toHaveCount(0);
});

test("【模型台·模型包】失败态错误卡可重试：按同一目标重发 install（空目标 ⇒ body {}）", async ({
  page,
}) => {
  const backend = new FakeModelPackBackend();
  backend.snapshot = status("failed", {
    error: {
      code: "download-failed",
      message: "模型下载失败；稍后重试。",
      retryable: true,
      phase: "failed",
      at: SECONDS_NOW,
    },
  });
  await backend.install(page);
  await bootModelPacks(page);

  const errorCard = ui(page, "model-pack-error");
  await expect(errorCard).toBeVisible({ timeout: 15_000 });
  await expect(ui(page, "model-pack-error-code")).toContainText("download-failed");
  await expect(ui(page, "model-pack-error-retry")).toBeVisible();

  const installRound = page.waitForRequest(
    (request) =>
      request.method() === "POST" && request.url().endsWith("/api/runtime/models/install"),
  );
  await ui(page, "model-pack-error-retry").click();
  const installRequest = await installRound;

  // ⑥ 重试不擅自扩大成「全部」：没有上次目标也没有活跃 operation ⇒ `{}`。
  expect(installRequest.postDataJSON()).toEqual({});
  await expect(ui(page, "model-pack-state")).toHaveText("下载中", { timeout: 15_000 });
});
