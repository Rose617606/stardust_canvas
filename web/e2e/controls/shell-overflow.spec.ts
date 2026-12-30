/**
 * 层 2 · 控制 · H29 全站横向溢出扫描（1024 / 1440）
 *
 * ## 被测路由从哪来（★ 本文件的承重约束）
 * **不手写页面清单**：直接 import 生产的路由注册表
 * `src/shell/shellConstants.ts` 的 `SHELL_PAGES`（侧栏九页）＋ `SHELL_HIDDEN_PAGES`
 * （登录／我的账号／订阅三页），拼成"路由面"全集。以后加页只改注册表，本测自动跟上——
 * 手写列表会在下一次加页时漏扫，漏扫本身就是新的假绿。
 *
 * ## 判据（两格，缺一不可）
 * 1. `document.documentElement.scrollWidth <= window.innerWidth` —— 整页级横向溢出。
 * 2. 页面级滚动容器 `scrollWidth <= clientWidth` —— 页面内部横向滚动。判定"页面级"
 *    的条件：`[data-shell-page]` 内的元素、`overflow-x: auto|scroll`、且宽度不小于页根
 *    宽度的 90%（窄滚动条/代码块等局部件不在此列，H13 那种另测）。
 *
 * ★ 为什么第 2 格不能省（2026-11-02 实测）：`ShellPageFrame` 的内容槽带
 *   `overflow-auto`，会把"页面内容比视口宽"**吸收成内容槽自己的横向滚动**；
 *   `documentElement.scrollWidth` 因此仍是视口宽。只按第 1 格，去掉
 *   页面根上的 `box-border` 那一刀**是绿的**——那正是本测要抓的
 *   "页面要横向滚"的缺陷。第 2 格覆盖内容槽及页面自己那层布局滚动容器
 *   （页面布局层、首页窄栏内层都各有一层），不扫任意局部件。
 *
 * ## 授权三页：降级 vs 覆盖（12/12 的前提）
 * 网关未挂授权面（`STARDUST_LICENSE_MOUNT` 缺省关）时，登录／我的账号／订阅三页渲染
 * `license-unavailable` 空态——这不是完整页面布局，**不计入"已覆盖"**（9/12），但仍参与
 * 溢出测量并照常断言（空态也不能横向溢出）。页壳错误边界出现的路由同样标为 error、不计入覆盖。
 *
 * 要让这三条真实布局计入覆盖（12/12），起网关时设 `STARDUST_LICENSE_MOUNT=1`，并用隔离的
 * `LICENSE_SERVICE_DB_PATH`（生产自带接线：同进程、非 mock、不额外起服务）。
 * 2026-11-02 以 `f18ea29f` 实测：真挂载下两档均 12/12、0 降级、0 溢出。
 *
 * ## 覆盖面
 * 两条宽度 × 路由面全集的**首屏空数据态**；项目详情（`#/projects/<param>`）在空数据态
 * 不可达，不覆盖；弹层／交互态／跨浏览器不覆盖。
 */

import { test, expect, type Page } from "@playwright/test";

import {
  SHELL_HIDDEN_PAGES,
  SHELL_PAGES,
} from "../../src/shell/shellConstants";

const SCAN_WIDTHS = [1024, 1440] as const;
const VIEWPORT_HEIGHT = 900;
const PAGE_ROOT_TIMEOUT_MS = 20_000;
const LICENSE_SETTLE_TIMEOUT_MS = 12_000;
const CONTENT_SETTLE_TIMEOUT_MS = 5_000;
const CONTENT_POLL_INTERVAL_MS = 100;
const STABLE_FRAMES = 8;
const SCAN_TIMEOUT_MS = 300_000;
/** 页面级滚动容器的最小宽度占比：低于此值的是局部件（代码块/局部列表），不参与。 */
const PAGE_SCROLLER_MIN_WIDTH_RATIO = 0.9;
/** 失败信息里的元素标签只取前几个 class，够定位即可。 */
const PAGE_SCROLLER_LABEL_CLASS_COUNT = 2;

type RouteEntry = {
  readonly id: string;
  readonly label: string;
  readonly hidden: boolean;
};

/** 路由面全集＝侧栏九页 ＋ 隐藏三页（顺序保持注册表顺序）。 */
const ROUTES: readonly RouteEntry[] = [
  ...SHELL_PAGES.map((page) => ({ id: page.id, label: page.label, hidden: false })),
  ...SHELL_HIDDEN_PAGES.map((page) => ({ id: page.id, label: page.label, hidden: true })),
];

type PageScroller = {
  readonly label: string;
  readonly scrollWidth: number;
  readonly clientWidth: number;
};

type Measurement = {
  readonly routeId: string;
  readonly routeLabel: string;
  readonly width: number;
  readonly scrollWidth: number;
  readonly innerWidth: number;
  readonly bodyScrollWidth: number;
  readonly pageScrollers: readonly PageScroller[];
  readonly degraded: string | null;
};

/**
 * 等页面内容落定，再等布局宽度连续若干帧不变。
 *
 * Why 先等内容：空态与数据态的元素宽度可能不同，抓在"加载中"那一帧量到的宽度
 * 对整页溢出没有代表性。加载文案/`*-loading` 是各页共有的可见信号；超时只作兜底，
 * 不把慢页判成失败（本测管的是布局，不是加载性能）。
 */
async function waitForLayoutSettled(page: Page): Promise<void> {
  await page.evaluate(
    async ({ contentTimeoutMs, pollIntervalMs, stableFrames }) => {
      await document.fonts.ready;

      const contentDeadline = performance.now() + contentTimeoutMs;
      while (performance.now() < contentDeadline) {
        const hasLoadingText = /加载中|正在读取|正在加载/.test(document.body.innerText);
        const hasLoadingTestId = Array.from(
          document.querySelectorAll('[data-testid$="-loading"]'),
        ).some((element) => {
          if (!(element instanceof HTMLElement)) return false;
          const style = window.getComputedStyle(element);
          return style.display !== "none" && style.visibility !== "hidden";
        });
        if (!hasLoadingText && !hasLoadingTestId) break;
        await new Promise((resolve) => window.setTimeout(resolve, pollIntervalMs));
      }

      // 宽度连续 N 帧不变才算落定；上限与内容等待同窗，避免动画页把整测拖死。
      const stabilityDeadline = performance.now() + contentTimeoutMs;
      let previousWidth = -1;
      let stableCount = 0;
      while (stableCount < stableFrames && performance.now() < stabilityDeadline) {
        await new Promise((resolve) => window.requestAnimationFrame(resolve));
        const currentWidth = document.documentElement.scrollWidth;
        stableCount = currentWidth === previousWidth ? stableCount + 1 : 0;
        previousWidth = currentWidth;
      }
    },
    {
      contentTimeoutMs: CONTENT_SETTLE_TIMEOUT_MS,
      pollIntervalMs: CONTENT_POLL_INTERVAL_MS,
      stableFrames: STABLE_FRAMES,
    },
  );
}

/** 隐藏页的授权阶段落定：探测中/未挂载都算降级；没挂授权服务的栈不应无限等。 */
async function licenseDegradedReason(page: Page): Promise<string | null> {
  await page
    .locator('[data-testid="license-probing"]')
    .waitFor({ state: "detached", timeout: LICENSE_SETTLE_TIMEOUT_MS })
    .catch(() => undefined);

  const unavailableVisible = await page
    .locator('[data-testid="license-unavailable"]')
    .isVisible()
    .catch(() => false);
  if (unavailableVisible) return "license-unavailable";

  const probingVisible = await page
    .locator('[data-testid="license-probing"]')
    .isVisible()
    .catch(() => false);
  if (probingVisible) return "license-probing";

  return null;
}

test("【H29】路由面全站横向溢出扫描（1024 / 1440，路由取自生产注册表）", async ({ page }) => {
  test.setTimeout(SCAN_TIMEOUT_MS);

  const measurements: Measurement[] = [];
  const degradedSummary = new Map<number, string[]>();

  for (const width of SCAN_WIDTHS) {
    await page.setViewportSize({ width, height: VIEWPORT_HEIGHT });
    const degradedAtWidth: string[] = [];

    for (const route of ROUTES) {
      await page.goto(`/#/${route.id}`, { waitUntil: "domcontentloaded" });
      await expect(
        page.locator(`[data-shell-page="${route.id}"]`),
        `路由 ${route.id} 应渲染对应页壳（宽度 ${width}）`,
      ).toBeVisible({ timeout: PAGE_ROOT_TIMEOUT_MS });

      let degradedReason: string | null = null;
      if (route.hidden) {
        degradedReason = await licenseDegradedReason(page);
      }

      const boundaryVisible = await page
        .getByText("Something went wrong!", { exact: true })
        .isVisible()
        .catch(() => false);
      if (boundaryVisible) degradedReason = "shell-error-boundary";

      await waitForLayoutSettled(page);

      const measured = await page.evaluate(
        ({ routeId, minWidthRatio, labelClassCount }) => {
          const pageRoot = document.querySelector(`[data-shell-page="${routeId}"]`);
          const rootWidth = pageRoot instanceof HTMLElement ? pageRoot.clientWidth : 0;
          const pageScrollers: Array<{
            label: string;
            scrollWidth: number;
            clientWidth: number;
          }> = [];

          if (pageRoot !== null && rootWidth > 0) {
            // 页面级＝横向滚动且宽度接近页根；窄件（代码块/局部列表）不参与。
            const minimumWidth = Math.floor(rootWidth * minWidthRatio);
            for (const element of Array.from(pageRoot.querySelectorAll("*"))) {
              if (!(element instanceof HTMLElement)) continue;
              const style = window.getComputedStyle(element);
              if (style.overflowX !== "auto" && style.overflowX !== "scroll") continue;
              if (style.display === "none" || style.visibility === "hidden") continue;
              if (element.clientWidth < minimumWidth) continue;
              const classLabel = String(element.className)
                .trim()
                .split(/\s+/)
                .slice(0, labelClassCount)
                .join(" ");
              pageScrollers.push({
                label: `${element.tagName.toLowerCase()}[${classLabel}]`,
                scrollWidth: element.scrollWidth,
                clientWidth: element.clientWidth,
              });
            }
          }

          return {
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth,
            bodyScrollWidth: document.body.scrollWidth,
            pageScrollers,
          };
        },
        {
          routeId: route.id,
          minWidthRatio: PAGE_SCROLLER_MIN_WIDTH_RATIO,
          labelClassCount: PAGE_SCROLLER_LABEL_CLASS_COUNT,
        },
      );

      measurements.push({
        routeId: route.id,
        routeLabel: route.label,
        width,
        scrollWidth: measured.scrollWidth,
        innerWidth: measured.innerWidth,
        bodyScrollWidth: measured.bodyScrollWidth,
        pageScrollers: measured.pageScrollers,
        degraded: degradedReason,
      });

      const pageReading =
        measured.pageScrollers.length === 0
          ? "none"
          : measured.pageScrollers
              .map((scroller) => `${scroller.scrollWidth}/${scroller.clientWidth}`)
              .join(",");
      console.log(
        `[H29] ${width} ${route.id}: doc ${measured.scrollWidth}/${measured.innerWidth}` +
          `；page-scrollers ${pageReading}` +
          (degradedReason === null ? "" : `；degraded=${degradedReason}`),
      );

      if (degradedReason !== null) {
        degradedAtWidth.push(`${route.id}(${degradedReason})`);
      }
    }

    degradedSummary.set(width, degradedAtWidth);
    const coveredCount = ROUTES.length - degradedAtWidth.length;
    console.log(
      `[H29] width=${width} 扫描 ${ROUTES.length}/${ROUTES.length} 条路由；` +
        `计入覆盖 ${coveredCount}；降级/错误 ${degradedAtWidth.length}` +
        (degradedAtWidth.length > 0 ? `（${degradedAtWidth.join("、")}）` : ""),
    );
  }

  const anyDegraded = Array.from(degradedSummary.values()).some(
    (routes) => routes.length > 0,
  );
  if (anyDegraded) {
    console.log(
      "[H29] 有降级路由未计入覆盖；要 12/12 请在网关启动时设 " +
        "STARDUST_LICENSE_MOUNT=1 + 隔离 LICENSE_SERVICE_DB_PATH（真授权面同进程挂载，非 mock）",
    );
  }

  const overflows = measurements.flatMap((item) => {
    const violations: Array<{
      readonly item: Measurement;
      readonly scope: string;
      readonly scrollWidth: number;
      readonly clientWidth: number;
    }> = [];
    if (item.scrollWidth > item.innerWidth) {
      violations.push({
        item,
        scope: "document",
        scrollWidth: item.scrollWidth,
        clientWidth: item.innerWidth,
      });
    }
    for (const scroller of item.pageScrollers) {
      if (scroller.scrollWidth > scroller.clientWidth) {
        violations.push({
          item,
          scope: `page:${scroller.label}`,
          scrollWidth: scroller.scrollWidth,
          clientWidth: scroller.clientWidth,
        });
      }
    }
    return violations;
  });

  const overflowDetail = overflows
    .map(({ item, scope, scrollWidth, clientWidth }) => {
      const comparison =
        scope === "document"
          ? `scrollWidth=${scrollWidth} > innerWidth=${clientWidth}`
          : `scrollWidth=${scrollWidth} > clientWidth=${clientWidth}`;
      return (
        `${item.routeId} (${item.routeLabel}) @${item.width} [${scope}]: ${comparison}` +
        ` (body.scrollWidth=${item.bodyScrollWidth}` +
        (item.degraded === null ? "" : `, degraded=${item.degraded}`) +
        ")"
      );
    })
    .join("\n");

  const widthSummary = SCAN_WIDTHS.map((width) => {
    const degraded = degradedSummary.get(width) ?? [];
    return `${width}: ${ROUTES.length - degraded.length}/${ROUTES.length} 覆盖`;
  }).join("；");

  expect(
    overflows,
    `全站横向溢出 ${overflows.length} 处\n${overflowDetail}\n` +
      `扫描口径：${SCAN_WIDTHS.length} 个宽度 × ${ROUTES.length} 条路由；${widthSummary}`,
  ).toEqual([]);
});
