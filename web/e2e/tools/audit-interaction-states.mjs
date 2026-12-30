#!/usr/bin/env node
/**
 * P-339 · 九页交互态巡检（hover / active / selected）——**只出清单，不改 UI**。
 *
 * ## 用法
 *
 * ```bash
 * # 先起一套真前端栈（vite + 网关）
 * node audit-interaction-states.mjs（在脚本所在目录运行） \
 *   --base http://localhost:5642 \
 *   --out  C:/Users/<user>/.claude/jobs/15be927c/tmp/p339-audit
 * ```
 *
 * - `--base`：前端入口（缺省 `E2E_BASE_URL` → `http://localhost:5642`）。
 * - `--out`：报告目录（缺省 `web/test-results/interaction-states/`，已被 .gitignore 忽略）。
 * - `--max-controls`：每页最多巡检多少个可见控件（缺省 200；其余只计数不巡检）。
 * - `--headed`：有头浏览器（排查用）；缺省 headless。
 * - `--help`：打印用法。
 *
 * 输出两个文件：
 * - `interaction-states.json`：机读明细（逐页、逐控件、缺哪态）。
 * - `interaction-states.md`：人读清单（`页面 → 控件 → 缺哪态`）。
 *
 * ## 判据（读了什么）
 *
 * - 控件＝可点/可选语义的**当前视口内**可见元素：`button`／`a[href]`／`summary`／
 *   `input[type=button|submit|checkbox|radio|range]`／`select`，以及
 *   `role=button|link|tab|menuitem|menuitemcheckbox|menuitemradio|option|switch|
 *   checkbox|radio|treeitem`。隐藏、禁用（`disabled` / `aria-disabled=true`）不计；
 *   视口外（含抽屉/首屏以下）不计——本轮是首屏巡检，滚动后的内容没扫。
 * - **hover / active**：用 CDP `CSS.forcePseudoState` 强制 `:hover` / `:hover+:active`，
 *   逐控件读 `getComputedStyle` 的视觉属性（颜色、背景、边框、阴影、轮廓、透明度、
 *   滤镜、变换、字重、文字装饰）。与默认态**完全相同** ⇒ 记「缺 hover」/「缺 active」。
 * - **selected**：只对**带可切换选中标记**的控件评估（`input.checked`、
 *   `aria-pressed`、`aria-selected`、`aria-checked`、`aria-current`、`data-state`
 *   的 on/off、checked/unchecked、active/inactive、selected/unselected；类名
 *   selected/active 只在当前已选中时评估）。判据有两条，任一成立即算有选中态：
 *   ① 同组（同父容器 / 同 testid）「已选中 vs 未选中」的 computed style 有差；
 *   ② 把标记切到「选中」与「未选中」各读一次，两次有差。
 *   两条都没有 ⇒ 记「缺 selected」。单个 `aria-pressed/selected/checked` 且没有
 *   同组对照、切属性也不改 computed style 的，记 **selected 不可判**（视觉可能由
 *   JS 换图标驱动），不冒充缺口；没有选中语义的控件记 `selected: null`（不适用）。
 *
 * ## 边界（别把清单当缺陷判决）
 *
 * - 只测 **CSS 计算样式**；JS 驱动的 hover/active 替换（mouseenter 改 DOM）、
 *   tooltip 弹出、canvas 内部绘制不在覆盖面。
 * - 强制伪类只改渲染态，不触发 React 的鼠标事件；选中态是临时改 DOM 标记后
 *   立刻恢复（不派发事件、不点业务按钮）。
 * - 同页多个控件同时强制 `:hover`/`:active`（连祖先一起，模拟真实 hover 路径）；
 *   依赖「只悬停一个」的 group-hover 场景可能读不到差异——已知限制，不自动判缺陷。
 * - 巡检期间注入 `transition/animation-duration:0s`，避免读到过渡中间帧；不写回源码。
 *
 * 依据：P-339（交互态脚本巡检，2026-11-06）；九页清单与加载判据照
 * `web/e2e/visual.spec.ts` 的 `PAGES` / `PAGE_LOADED_RULES`（只取最小面）。
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_OUT = path.resolve(HERE, "../../test-results/interaction-states");

const PAGES = [
  {
    id: "home",
    hash: "#/home",
    readyAny: ['[data-testid="home-hero"]'],
    loadingTexts: ["加载中..."],
  },
  {
    id: "workspace",
    hash: "#/workspace",
    readyAny: ['[data-action-ui-id="canvas.tool-dock-trigger"]'],
    // 画布节点是异步挂载的；只等工具条会让同一工作区两跑扫到不同数量的卡
    //（P-339 复跑实测：53 vs 19）。先等节点上屏（空画布给 5s 兜底），再做巡检。
    beforeReady: async (page) => {
      await page
        .waitForFunction(() => document.querySelectorAll(".react-flow__node").length > 0, {
          timeout: 5_000,
        })
        .catch(() => {});
    },
  },
  {
    id: "assets",
    hash: "#/assets",
    readyAny: [
      '[data-action-ui-id="asset-center-grid"]',
      '[data-action-ui-id="asset-center-list"]',
      '[data-action-ui-id="asset-center-empty-create"]',
      '[data-action-ui-id="asset-center-filtered-empty"]',
      '[data-action-ui-id="asset-center-load-error"]',
    ],
    loadingTexts: ["正在加载主体…"],
    beforeReady: async (page) => {
      const creative = page.locator('[data-action-ui-id="assets-section-creative"]');
      if ((await creative.count()) > 0) await creative.first().click();
    },
  },
  {
    id: "outputs",
    hash: "#/outputs",
    readyAny: ['[data-action-ui-id="outputs-upper"]'],
    loadingTexts: ["读取中…"],
  },
  {
    id: "workflows",
    hash: "#/workflows",
    readyAny: [
      '[data-testid="comfyui-library-empty"]',
      '[data-testid="comfyui-library-card"]',
      '[data-testid="comfyui-library-no-match"]',
      '[data-testid="comfyui-library-detail"]',
      '[data-testid="comfyui-library-error"]',
    ],
    loadingTexts: ["正在加载工作流…"],
  },
  {
    id: "models",
    hash: "#/models",
    readyAny: [
      '[data-testid="model-pack-state"]',
      '[data-testid="model-pack-load-error"]',
    ],
    loadingTexts: ["正在读取模型包状态…"],
  },
  {
    id: "skills",
    hash: "#/skills",
    readyAll: ['[data-testid="skills-stats"]'],
  },
  {
    id: "projects",
    hash: "#/projects",
    readyAny: ['[data-testid="projects-list"]', '[data-testid="projects-empty"]'],
    loadingTexts: ["加载中..."],
  },
  {
    id: "preferences",
    hash: "#/preferences",
    readyAny: ['[data-testid="preferences-appearance-panel"]'],
    loadingTexts: ["加载中…"],
  },
];

const CONTROL_SELECTOR = [
  "button",
  "a[href]",
  "summary",
  "select",
  "input[type=button]",
  "input[type=submit]",
  "input[type=checkbox]",
  "input[type=radio]",
  "input[type=range]",
  "[role=button]",
  "[role=link]",
  "[role=tab]",
  "[role=menuitem]",
  "[role=menuitemcheckbox]",
  "[role=menuitemradio]",
  "[role=option]",
  "[role=switch]",
  "[role=checkbox]",
  "[role=radio]",
  "[role=treeitem]",
].join(",");

/** 视觉状态的判据属性（`getComputedStyle` 名）。只收「看得见」的那些。 */
const STYLE_PROPS = [
  "color",
  "background-color",
  "background-image",
  "border-top-color",
  "border-right-color",
  "border-bottom-color",
  "border-left-color",
  "border-top-width",
  "border-right-width",
  "border-bottom-width",
  "border-left-width",
  "box-shadow",
  "outline-color",
  "outline-style",
  "outline-width",
  "text-decoration-color",
  "text-decoration-line",
  "opacity",
  "filter",
  "transform",
  // Tailwind 4 会把 `scale-*` / `translate-*` / `rotate-*` 编译成独立的 CSS
  // 变换属性，而不是塞进 `transform`；只读 `transform` 会漏掉 active:scale-*。
  "scale",
  "translate",
  "rotate",
  "font-weight",
];

const TRANSITION_KILLER = `*, *::before, *::after {
  transition-duration: 0s !important;
  transition-delay: 0s !important;
  animation-duration: 0s !important;
  animation-delay: 0s !important;
}`;

const AUDIT_ATTR = "data-p339-audit-id";
const ANCESTOR_ATTR = "data-p339-ancestor-id";

function parseArgs(argv) {
  const args = {
    base: process.env.E2E_BASE_URL ?? "http://localhost:5642",
    out: DEFAULT_OUT,
    maxControls: 200,
    headed: false,
  };
  for (let index = 0; index < argv.length; index += 1) {
    const current = argv[index];
    if (current === "--base") args.base = argv[++index];
    else if (current === "--out") args.out = path.resolve(argv[++index]);
    else if (current === "--max-controls") {
      args.maxControls = Number.parseInt(argv[++index], 10);
    } else if (current === "--headed") args.headed = true;
    else if (current === "--help" || current === "-h") {
      console.log(
        "用法：node audit-interaction-states.mjs [--base URL] [--out DIR]（在脚本所在目录运行） " +
          "[--max-controls N] [--headed]",
      );
      process.exit(0);
    } else {
      throw new Error(`未知参数：${current}（--help 看用法）`);
    }
  }
  if (!Number.isFinite(args.maxControls) || args.maxControls <= 0) {
    throw new Error("--max-controls 必须是正整数");
  }
  return args;
}

/**
 * 浏览器侧助手：一次性装到 `window.__p339`，后续 evaluate 只调这些方法。
 * （page.evaluate 的闭包不会自动带 Node 侧函数——必须整段注入。）
 */
function installAuditApi({ attr, ancestorAttr, selector, maxControls, styleProps }) {
  const parentGroups = new WeakMap();
  let parentGroupSeq = 0;
  const parentGroupId = (element) => {
    if (!parentGroups.has(element)) {
      parentGroups.set(element, `p${parentGroupSeq}`);
      parentGroupSeq += 1;
    }
    return parentGroups.get(element);
  };

  const isVisibleAndEnabled = (element) => {
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    // 只巡检**当前视口内**的控件：首屏之外/抽屉外的 DOM 对用户此刻不可见，
    // 强行 force pseudo 会制造大量「看不见却算缺口」的噪声（P-339 首跑实测：
    // 快捷键面板在 y=1017，视口高 1000，仍被 rect>0 放进来）。
    if (
      rect.bottom <= 0 ||
      rect.right <= 0 ||
      rect.top >= window.innerHeight ||
      rect.left >= window.innerWidth
    ) {
      return false;
    }
    const style = getComputedStyle(element);
    if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") {
      return false;
    }
    if (element.disabled === true) return false;
    if (element.getAttribute("aria-disabled") === "true") return false;
    return true;
  };

  const labelOf = (element) => {
    const candidates = [
      element.getAttribute("data-testid"),
      element.getAttribute("data-action-ui-id"),
      element.getAttribute("aria-label"),
      element.getAttribute("title"),
      (element.innerText ?? "").replace(/\s+/g, " ").trim().slice(0, 48),
      element.getAttribute("name"),
      element.getAttribute("type"),
    ];
    return candidates.find((value) => value !== null && value !== "") ?? "(无标签)";
  };

  const selectDescriptorOf = (element) => {
    if (
      element instanceof HTMLInputElement &&
      (element.type === "checkbox" || element.type === "radio")
    ) {
      return { kind: "checked", original: element.checked };
    }
    for (const attribute of ["aria-pressed", "aria-selected", "aria-checked"]) {
      if (element.hasAttribute(attribute)) {
        return {
          kind: "attr",
          attr: attribute,
          selectedValue: "true",
          unselectedValue: "false",
          original: element.getAttribute(attribute),
        };
      }
    }
    if (element.hasAttribute("aria-current")) {
      const current = element.getAttribute("aria-current");
      if (current !== null && current !== "false") {
        return {
          kind: "attr-remove",
          attr: "aria-current",
          selectedValue: current,
          original: current,
        };
      }
    }
    if (element.hasAttribute("data-selected")) {
      return {
        kind: "data-selected",
        selectedValue: "true",
        unselectedValue: "false",
        original: element.getAttribute("data-selected"),
      };
    }
    const dataState = element.getAttribute("data-state");
    const selectedStates = ["on", "checked", "active", "selected"];
    const unselectedStates = ["off", "unchecked", "inactive", "unselected"];
    if (dataState !== null && selectedStates.includes(dataState)) {
      return {
        kind: "data-state",
        selectedValue: dataState,
        unselectedValue: {
          on: "off",
          checked: "unchecked",
          active: "inactive",
          selected: "unselected",
        }[dataState],
        original: dataState,
      };
    }
    if (dataState !== null && unselectedStates.includes(dataState)) {
      return {
        kind: "data-state",
        selectedValue: {
          off: "on",
          unchecked: "checked",
          inactive: "active",
          unselected: "selected",
        }[dataState],
        unselectedValue: dataState,
        original: dataState,
      };
    }
    // 类名选中态：无法可靠地给未选中控件“猜”一个类名，只评估当前已选中的那一批。
    const classNames = [
      "selected",
      "is-selected",
      "current",
      "is-current",
      "active",
      "is-active",
    ].filter((name) => element.classList.contains(name));
    if (classNames.length > 0) {
      return { kind: "class", classNames, original: classNames };
    }
    return null;
  };

  const applySelectState = (descriptor, state) => {
    const element = document.querySelector(`[${attr}="${descriptor.id}"]`);
    if (element === null) return false;
    const select = descriptor.select;
    if (select === null) return false;
    const selected = state === "selected";
    if (select.kind === "checked") {
      element.checked = selected;
    } else if (select.kind === "attr") {
      element.setAttribute(
        select.attr,
        selected ? select.selectedValue : select.unselectedValue,
      );
    } else if (select.kind === "attr-remove") {
      if (selected) element.setAttribute(select.attr, select.selectedValue);
      else element.removeAttribute(select.attr);
    } else if (select.kind === "data-selected") {
      element.setAttribute("data-selected", selected ? select.selectedValue : select.unselectedValue);
    } else if (select.kind === "data-state") {
      element.setAttribute("data-state", selected ? select.selectedValue : select.unselectedValue);
    } else if (select.kind === "class") {
      for (const className of select.classNames) element.classList.toggle(className, selected);
    }
    return true;
  };

  const restoreSelectState = (descriptor) => {
    const element = document.querySelector(`[${attr}="${descriptor.id}"]`);
    if (element === null) return;
    const select = descriptor.select;
    if (select === null) return;
    if (select.kind === "checked") {
      element.checked = select.original;
    } else if (select.kind === "attr") {
      element.setAttribute(select.attr, select.original);
    } else if (select.kind === "attr-remove") {
      if (select.original === null) element.removeAttribute(select.attr);
      else element.setAttribute(select.attr, select.original);
    } else if (select.kind === "data-selected") {
      element.setAttribute("data-selected", select.original);
    } else if (select.kind === "data-state") {
      element.setAttribute("data-state", select.original);
    } else if (select.kind === "class") {
      for (const className of select.classNames) element.classList.add(className);
    }
  };

  const selectedNowOf = (select) => {
    if (select === null) return false;
    if (select.kind === "checked") return select.original === true;
    if (select.kind === "attr") return select.original === "true";
    if (select.kind === "attr-remove") return true;
    if (select.kind === "data-selected") return select.original === "true";
    if (select.kind === "data-state") {
      return ["on", "checked", "active", "selected"].includes(select.original);
    }
    if (select.kind === "class") return true;
    return false;
  };

  const groupKeyOf = (element) => {
    const role = element.getAttribute("role");
    const hasToggle =
      element.hasAttribute("aria-pressed") ||
      element.hasAttribute("aria-selected") ||
      element.hasAttribute("aria-checked");
    // 同组选中态：Tabs / 分段控件 / 筛选 chips / 菜单单选项通常共享父容器，但各自的
    // testid／data-action-ui-id 往往是逐项命名的 ⇒ 不能拿单项 id 当组键，否则永远
    // 比不到「已选中 vs 未选中」的样式差（P-339 首跑实测：5 个 shortcuts tab 与
    // 4 个 workflows 筛选 chip 全假报缺 selected）。选中语义优先按父容器分组。
    if (hasToggle) {
      return `toggle|parent:${parentGroupId(element.parentElement ?? element)}`;
    }
    if (role !== null && role !== "") {
      return `role:${role}|parent:${parentGroupId(element.parentElement ?? element)}`;
    }
    const testid = element.getAttribute("data-testid");
    if (testid !== null && testid !== "") return `testid:${testid}`;
    const action = element.getAttribute("data-action-ui-id");
    if (action !== null && action !== "") return `action:${action}`;
    return null;
  };

  const readStyles = (ids) => {
    const result = {};
    for (const id of ids) {
      const element = document.querySelector(`[${attr}="${id}"]`);
      if (element === null) {
        result[id] = null;
        continue;
      }
      const style = getComputedStyle(element);
      const snapshot = {};
      for (const prop of styleProps) snapshot[prop] = style.getPropertyValue(prop);
      result[id] = snapshot;
    }
    return result;
  };

  const api = {
    collect() {
      const all = [...document.querySelectorAll(selector)];
      const controls = [];
      let skippedHiddenOrDisabled = 0;
      let ancestorIndex = 0;
      const markAncestors = (element) => {
        let parent = element.parentElement;
        while (parent !== null && parent !== document.body) {
          if (!parent.hasAttribute(ancestorAttr)) {
            parent.setAttribute(ancestorAttr, `a${ancestorIndex}`);
            ancestorIndex += 1;
          }
          parent = parent.parentElement;
        }
      };
      for (const element of all) {
        if (controls.length >= maxControls) break;
        if (!isVisibleAndEnabled(element)) {
          skippedHiddenOrDisabled += 1;
          continue;
        }
        const id = `c${controls.length}`;
        element.setAttribute(attr, id);
        markAncestors(element);
        const select = selectDescriptorOf(element);
        controls.push({
          id,
          tag: element.tagName.toLowerCase(),
          role: element.getAttribute("role"),
          testid: element.getAttribute("data-testid"),
          action: element.getAttribute("data-action-ui-id"),
          ariaLabel: element.getAttribute("aria-label"),
          text: (element.innerText ?? "").replace(/\s+/g, " ").trim().slice(0, 80),
          label: labelOf(element),
          groupKey: groupKeyOf(element),
          select,
          selectedNow: selectedNowOf(select),
        });
      }
      return {
        matched: all.length,
        scanned: controls.length,
        skippedHiddenOrDisabled,
        truncated: all.length > skippedHiddenOrDisabled + controls.length,
        controls,
      };
    },
    readStyles,
    apply(descriptors, state) {
      for (const descriptor of descriptors) applySelectState(descriptor, state);
    },
    restore(descriptors) {
      for (const descriptor of descriptors) restoreSelectState(descriptor);
    },
    cleanup() {
      for (const element of document.querySelectorAll(`[${attr}], [${ancestorAttr}]`)) {
        element.removeAttribute(attr);
        element.removeAttribute(ancestorAttr);
      }
    },
  };
  window.__p339 = api;
}

function styleDiffers(before, after) {
  if (before === null || after === null) return null;
  for (const prop of STYLE_PROPS) {
    if (before[prop] !== after[prop]) return true;
  }
  return false;
}

async function waitForPageReady(page, target) {
  await page
    .locator('[data-action-ui-id="global-search.trigger"]')
    .first()
    .waitFor({ state: "visible", timeout: 30_000 });
  if (target.beforeReady !== undefined) await target.beforeReady(page);
  if (target.readyAll !== undefined) {
    for (const selector of target.readyAll) {
      await page.locator(selector).first().waitFor({ state: "visible", timeout: 30_000 });
    }
  }
  if (target.readyAny !== undefined) {
    await page.waitForFunction(
      (selectors) =>
        selectors.some((selector) => {
          const element = document.querySelector(selector);
          if (element === null) return false;
          const rect = element.getBoundingClientRect();
          return rect.width > 0 && rect.height > 0;
        }),
      target.readyAny,
      { timeout: 30_000 },
    );
  }
  for (const text of target.loadingTexts ?? []) {
    await page
      .getByText(text, { exact: true })
      .first()
      .waitFor({ state: "detached", timeout: 10_000 })
      .catch(() => {});
  }
  await page.waitForTimeout(250);
}

async function mapNodeIdsByAuditId(client, rootNodeId, selector) {
  // ★ 只能取一次 `DOM.getDocument`：重复取会刷新文档节点缓存，前一批 nodeId 失效，
  //   后续 `CSS.forcePseudoState` 会报 "Could not find node with given id"。
  const { nodeIds } = await client.send("DOM.querySelectorAll", {
    nodeId: rootNodeId,
    selector,
  });
  const mapping = new Map();
  for (const nodeId of nodeIds) {
    const { attributes } = await client.send("DOM.getAttributes", { nodeId });
    for (let index = 0; index < attributes.length; index += 2) {
      if (attributes[index] === AUDIT_ATTR) {
        mapping.set(attributes[index + 1], nodeId);
        break;
      }
    }
  }
  return mapping;
}

async function forceAll(client, mapping, pseudoClasses) {
  for (const nodeId of mapping.values()) {
    await client.send("CSS.forcePseudoState", { nodeId, forcedPseudoClasses: pseudoClasses });
  }
}

async function nextFrame(page) {
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => resolve(null))));
}

async function auditPage(page, client, target, args) {
  await page.goto(`${args.base.replace(/\/$/, "")}/${target.hash}`, {
    waitUntil: "domcontentloaded",
  });
  await waitForPageReady(page, target);
  // 把真实鼠标挪开：`beforeReady` 会点分区页签（assets），鼠标停在控件上会让**基线**
  // 已带 `:hover` ⇒ 再强制 `:hover` 读不到差，假报「缺 hover」（P-339 族4 排查实证：
  // assets 创作资产/最近完成/环境 三格）。
  await page.mouse.move(0, 0);
  await page.addStyleTag({ content: TRANSITION_KILLER });
  await page.evaluate(installAuditApi, {
    attr: AUDIT_ATTR,
    ancestorAttr: ANCESTOR_ATTR,
    selector: CONTROL_SELECTOR,
    maxControls: args.maxControls,
    styleProps: STYLE_PROPS,
  });

  const collected = await page.evaluate(() => window.__p339.collect());
  const ids = collected.controls.map((control) => control.id);

  if (ids.length === 0) {
    return {
      id: target.id,
      hash: target.hash,
      ...collected,
      selectedApplicable: 0,
      selectedNotEvaluable: 0,
      unmeasurable: 0,
      missing: [],
      affectedControls: 0,
      missingStateCounts: { hover: 0, active: 0, selected: 0 },
    };
  }

  const baseline = await page.evaluate((controlIds) => window.__p339.readStyles(controlIds), ids);
  // 真实鼠标悬停会把 :hover 同时加到控件**和它的祖先**上；只强制控件会漏掉
  // 父子选择器（如卡片的 group-hover）——这里连祖先一起强制，避免假「缺 hover」。
  const { root } = await client.send("DOM.getDocument", { depth: -1 });
  const controlNodes = await mapNodeIdsByAuditId(client, root.nodeId, `[${AUDIT_ATTR}]`);
  const ancestorNodes = await mapNodeIdsByAuditId(client, root.nodeId, `[${ANCESTOR_ATTR}]`);
  const nodeMapping = new Map([...controlNodes, ...ancestorNodes]);
  await forceAll(client, nodeMapping, ["hover"]);
  await nextFrame(page);
  const hover = await page.evaluate((controlIds) => window.__p339.readStyles(controlIds), ids);
  await forceAll(client, nodeMapping, ["hover", "active"]);
  await nextFrame(page);
  const active = await page.evaluate((controlIds) => window.__p339.readStyles(controlIds), ids);
  await forceAll(client, nodeMapping, []);

  const selectable = collected.controls.filter((control) => control.select !== null);
  const selected = {};
  if (selectable.length > 0) {
    const selectableIds = selectable.map((control) => control.id);
    await page.evaluate(
      (descriptors) => window.__p339.apply(descriptors, "unselected"),
      selectable,
    );
    await nextFrame(page);
    const unselectedStyles = await page.evaluate(
      (controlIds) => window.__p339.readStyles(controlIds),
      selectableIds,
    );
    await page.evaluate((descriptors) => window.__p339.apply(descriptors, "selected"), selectable);
    await nextFrame(page);
    const selectedStyles = await page.evaluate(
      (controlIds) => window.__p339.readStyles(controlIds),
      selectableIds,
    );
    await page.evaluate((descriptors) => window.__p339.restore(descriptors), selectable);
    for (const control of selectable) {
      selected[control.id] = styleDiffers(unselectedStyles[control.id], selectedStyles[control.id]);
    }
  }

  // 选中态的第二判据：同组（同 testid / action）「已选中 vs 未选中」的样式差。
  // 类名驱动的选中态（React 直接换 class）不会随 aria-current 的增删变化；
  // 只切属性会假报「缺 selected」，和同组未选中项比才看得见真实视觉差。
  const groups = new Map();
  for (const control of collected.controls) {
    if (control.groupKey === null) continue;
    const bucket = groups.get(control.groupKey) ?? [];
    bucket.push(control);
    groups.set(control.groupKey, bucket);
  }
  const groupSelected = new Map();
  for (const [groupKey, group] of groups) {
    const selectedMembers = group.filter((control) => control.selectedNow);
    const unselectedMembers = group.filter((control) => !control.selectedNow);
    if (selectedMembers.length === 0 || unselectedMembers.length === 0) continue;
    let differs = false;
    for (const prop of STYLE_PROPS) {
      const selectedValues = new Set(
        selectedMembers.map((control) => baseline[control.id]?.[prop]),
      );
      const unselectedValues = new Set(
        unselectedMembers.map((control) => baseline[control.id]?.[prop]),
      );
      if ([...selectedValues].some((value) => !unselectedValues.has(value))) {
        differs = true;
        break;
      }
    }
    groupSelected.set(groupKey, differs);
  }

  const missing = [];
  const missingStateCounts = { hover: 0, active: 0, selected: 0 };
  let unmeasurable = 0;
  let selectedApplicable = 0;
  let selectedNotEvaluable = 0;
  for (const control of collected.controls) {
    const hoverDiff = styleDiffers(baseline[control.id], hover[control.id]);
    const activeDiff = styleDiffers(hover[control.id], active[control.id]);
    const groupResult =
      control.groupKey === null ? null : (groupSelected.get(control.groupKey) ?? null);
    const toggleResult = control.select === null ? null : (selected[control.id] ?? null);
    let selectedDiff = null;
    if (groupResult === true || toggleResult === true) {
      selectedDiff = true;
    } else if (groupResult === false) {
      selectedDiff = false;
    } else if (toggleResult === false) {
      // 单个 aria-pressed/selected/checked 控件、同组没有选中对照、切属性也不改
      // computed style：视觉变化可能由 JS 换图标/文字驱动，CSS 层判不了 ⇒ 记不可测，
      // 不冒充缺口（P-339 首跑：media-node-audio-toggle 被假报缺 selected）。
      if (control.select !== null && control.select.kind === "attr") {
        selectedNotEvaluable += 1;
      } else {
        selectedDiff = false;
      }
    }
    if (selectedDiff !== null) selectedApplicable += 1;
    if (hoverDiff === null || activeDiff === null) unmeasurable += 1;
    const states = [];
    if (hoverDiff === false) {
      states.push("hover");
      missingStateCounts.hover += 1;
    }
    if (activeDiff === false) {
      states.push("active");
      missingStateCounts.active += 1;
    }
    if (selectedDiff === false) {
      states.push("selected");
      missingStateCounts.selected += 1;
    }
    if (states.length > 0) {
      missing.push({
        control: control.label,
        tag: control.tag,
        role: control.role,
        testid: control.testid,
        action: control.action,
        text: control.text,
        missing: states,
      });
    }
  }

  await page.evaluate(() => window.__p339.cleanup());

  return {
    id: target.id,
    hash: target.hash,
    ...collected,
    selectedApplicable,
    selectedNotEvaluable,
    unmeasurable,
    missingStateCounts,
    affectedControls: missing.length,
    missing,
  };
}

function renderMarkdown(report) {
  const lines = [
    "# P-339 交互态巡检清单",
    "",
    `- 生成时间：${report.generatedAt}`,
    `- 入口：${report.baseUrl}`,
    `- 视口：${report.viewport.width}×${report.viewport.height}`,
    "- 判据：hover/active 用 CDP 强制伪类读 computed style；selected 对可切换标记做选中/未选中对比。",
    "",
    "| 页面 | 控件 | 缺哪态 |",
    "|---|---|---|",
  ];
  for (const page of report.pages) {
    if (page.missing.length === 0) {
      lines.push(`| ${page.id} | （无缺口） | — |`);
      continue;
    }
    for (const item of page.missing) {
      const label = item.control.replaceAll("|", "\\|");
      const text = (item.text ?? "").replaceAll("|", "\\|").trim();
      const display = text !== "" && !label.includes(text) ? `${label}「${text}」` : label;
      lines.push(`| ${page.id} | ${display} | ${item.missing.join(" / ")} |`);
    }
  }
  lines.push(
    "",
    `合计：**${report.totals.affectedControls} 个控件**有缺口，` +
      `**${report.totals.missingStateCount} 个「控件×态」缺口**` +
      `（hover ${report.totals.hover} / active ${report.totals.active} / selected ${report.totals.selected}）；` +
      `selected 不可判 ${report.totals.selectedNotEvaluable} 个；不可测 ${report.totals.unmeasurable} 个。`,
    "",
    "> 这是巡检清单，不是缺陷判决：只覆盖 CSS 计算样式；JS 驱动的 hover 替换、tooltip、",
    "> canvas 内部绘制不在覆盖面。未知归属的缺口由人工复核。",
  );
  return lines.join("\n");
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  fs.mkdirSync(args.out, { recursive: true });
  const browser = await chromium.launch({ headless: !args.headed });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  const client = await context.newCDPSession(page);
  await client.send("DOM.enable");
  await client.send("CSS.enable");

  const pages = [];
  for (const target of PAGES) {
    process.stdout.write(`[P-339] ${target.id} … `);
    try {
      const result = await auditPage(page, client, target, args);
      pages.push(result);
      console.log(`扫描 ${result.scanned}/${result.matched}，缺口 ${result.affectedControls} 个控件`);
    } catch (error) {
      console.log(`失败：${String(error?.message ?? error)}`);
      pages.push({
        id: target.id,
        hash: target.hash,
        error: String(error?.stack ?? error),
        matched: 0,
        scanned: 0,
        skippedHiddenOrDisabled: 0,
        truncated: false,
        controls: [],
        selectedApplicable: 0,
        selectedNotEvaluable: 0,
        unmeasurable: 0,
        affectedControls: 0,
        missing: [],
        missingStateCounts: { hover: 0, active: 0, selected: 0 },
      });
    }
  }

  const totals = pages.reduce(
    (accumulator, current) => {
      accumulator.affectedControls += current.affectedControls ?? 0;
      accumulator.missingStateCount += current.missing.reduce(
        (sum, item) => sum + item.missing.length,
        0,
      );
      accumulator.hover += current.missingStateCounts?.hover ?? 0;
      accumulator.active += current.missingStateCounts?.active ?? 0;
      accumulator.selected += current.missingStateCounts?.selected ?? 0;
      accumulator.selectedNotEvaluable += current.selectedNotEvaluable ?? 0;
      accumulator.unmeasurable += current.unmeasurable ?? 0;
      return accumulator;
    },
    {
      affectedControls: 0,
      missingStateCount: 0,
      hover: 0,
      active: 0,
      selected: 0,
      selectedNotEvaluable: 0,
      unmeasurable: 0,
    },
  );

  const report = {
    generatedAt: new Date().toISOString(),
    baseUrl: args.base,
    viewport: page.viewportSize(),
    pages,
    totals,
  };
  fs.writeFileSync(
    path.join(args.out, "interaction-states.json"),
    JSON.stringify(report, null, 2),
    "utf8",
  );
  fs.writeFileSync(path.join(args.out, "interaction-states.md"), renderMarkdown(report), "utf8");
  console.log(
    `[P-339] 完成：${totals.affectedControls} 个控件 / ${totals.missingStateCount} 个控件×态缺口` +
      `（hover ${totals.hover} / active ${totals.active} / selected ${totals.selected}）；` +
      `selected 不可判 ${totals.selectedNotEvaluable}；` +
      `报告：${args.out}`,
  );
  await browser.close();
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
