/** ★ P-328（2026-10-28）：画布级提示**排成一列**（flex 堆叠）的结构回归。
 *
 * ## 现场（P-328）
 * 五条提示原来各自 `absolute top-14 left-1/2`：真机上「跑这一组」的失败提示（`z-56`、
 * DOM 在前）被保存失败横幅（`z-57`、DOM 在后）整条盖住——用户只看见保存横幅，
 * 不知道这次点跑被拦下了。修法：五条进**同一个** flex-col 容器
 * （`pointer-events-none absolute inset-x-0 top-14 z-[57] flex flex-col items-center gap-2`），
 * 每条自己只带 `pointer-events-auto`（容器不吃事件，横幅上的按钮照常可点）。
 *
 * ## 本文件的牙（改坏了哪一句会红）
 * - 把任意一条提示搬出容器（例如搬回 `absolute top-14 z-[56]`）⇒ 运行时「同一父元素 ＋
 *   直接子元素」断言红；没在运行时触发的那条由**源码结构守卫**（TypeScript AST）咬住；
 * - 容器去掉 `flex`/`flex-col`（不再是堆叠）⇒ 运行时与源码两处的容器 class 断言都红；
 * - 某条自己又带上 `absolute`/`top-*`/`left-*`/`inset-*`/`z-*` 等定位类 ⇒ 两处的
 *   「自带定位类」断言都红（那正是 P-328 之前那条病）。
 *
 * ## 覆盖面登记（哪些提示是运行时触发、哪些是源码结构守卫）—— 不许含糊
 * - **运行时真实触发（DOM 断言）**：
 *   ① `canvas-save-error` ＋ `canvas-run-group-notice`：P-328 原现场——保存被 409 拒 ⇒
 *      点「跑这一组」被 P-327 落盘闸拦下，两条提示同屏；
 *   ② `canvas-realign-error` ＋ `canvas-group-notice`：注一发广播帧让重对齐失败（P-112）＋
 *      选中「两个外散/一个外散 ＋ 一个已有组」点「分组」出黄条。
 * - **源码结构守卫（TS AST）**：`canvas-history-notice` 运行时造不出稳定现场——它要求
 *   `undo()` 撞上 `generating` 闸（当前态有在途节点、而候选态没有），公开 UI 上要先把
 *   一个节点做成"基线之后才进入在途"，该触发链不在本 lane 的可控范围内。AST 守卫断言的
 *   是它与另外四条**同挂一个 flex 堆叠容器的直接子树**、且自身开标签不带定位类；
 *   ★ 该守卫覆盖**全部五条**（不只是 history），所以「把任意一条搬走」它都会红。
 *
 * ## 不覆盖面
 * - 真实堆叠高度 / 谁压谁（像素）在 jsdom 里没有排版引擎——本文件钉的是**结构**
 *   （同一个 flex-col 容器 ＋ 直接子元素 ＋ 类名契约）；真机像素证据归 playwright lane。
 * - `canvas-history-notice` 的**触发文案**（`historyBlockedText`）由 `src/undo/undoApi.test.ts`
 *   那一线管，不在这里重复。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createEvent } from "@testing-library/dom";
import ts from "typescript";
import canvasViewSource from "./CanvasView.tsx?raw";
import { CanvasView } from "./CanvasView";
import { CanvasSaveError } from "../api/canvasClient";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { installLayoutShim } from "./canvasTestkit";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import {
  ExecuteGroupClientProvider,
  type ExecuteGroupResult,
  type GroupExecutionStatusResult,
} from "../nodes/groupExecutionApi";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

// ── 契约常量（生产件 `CanvasView.tsx` 的 P-328 提示块）──────────────────────

/** 五条画布级提示的 testid（顺序＝堆叠容器里的源码顺序，从 DOM 上往下读）。 */
const NOTICE_TEST_IDS = [
  "canvas-save-error",
  "canvas-realign-error",
  "canvas-run-group-notice",
  "canvas-history-notice",
  "canvas-group-notice",
] as const;

/** 堆叠容器**必须有**的 class（少了任何一条都不再是 P-328 要的那一列）。 */
const STACK_CONTAINER_REQUIRED_CLASSES = [
  "pointer-events-none",
  "absolute",
  "inset-x-0",
  "top-14",
  "z-[57]",
  "flex",
  "flex-col",
  "items-center",
  "gap-2",
] as const;

/** 每条提示自己**必须有**的 class（容器不吃事件，命中目标在提示自己身上）。 */
const NOTICE_REQUIRED_CLASS = "pointer-events-auto";

/** 提示自己**不许**带的定位类（P-328 之前每条各带一套 `absolute top-14 z-5x`）。 */
const POSITIONING_TOKEN_PATTERNS: readonly RegExp[] = [
  /^(?:absolute|fixed|sticky)$/,
  /^top-/,
  /^bottom-/,
  /^left-/,
  /^right-/,
  /^inset-/,
  /^z-/,
  /^-?translate-x-/,
];

function isPositioningToken(token: string): boolean {
  return POSITIONING_TOKEN_PATTERNS.some((pattern) => pattern.test(token));
}

// ── 运行时（DOM）断言：五条提示共处一条 flex 堆叠 ───────────────────────────

/**
 * 断言：给定的这几条提示是**同一个容器的直接子元素**，该容器带齐 P-328 那套
 * flex 堆叠 class；每条提示自己只带 `pointer-events-auto`、不带任何定位类。
 *
 * 这是 P-328 的**结构判据**（jsdom 没有排版引擎，钉不了像素高度/谁压谁）：
 * 只要有一条被搬出这个容器（或容器不再是 flex-col 堆叠），这里就红。
 */
function assertSingleFlexStack(testIds: readonly string[]): HTMLElement {
  const notices = testIds.map((testId) => screen.getByTestId(testId));
  const stack = notices[0].parentElement;
  if (stack === null) {
    throw new Error(`第一条提示 ${testIds[0]} 没有父元素——它不在任何堆叠容器里`);
  }
  for (const notice of notices) {
    expect(
      notice.parentElement,
      `${notice.getAttribute("data-testid")} 的父元素不是同一条堆叠容器`,
    ).toBe(stack);
  }
  // 直接子元素：容器里除这几条提示之外不许再包一层（搬出去/包一层壳都在这里红）。
  expect(stack.children).toHaveLength(notices.length);
  notices.forEach((notice, index) => {
    expect(stack.children[index]).toBe(notice);
  });
  for (const requiredClass of STACK_CONTAINER_REQUIRED_CLASSES) {
    expect(
      stack.classList.contains(requiredClass),
      `堆叠容器缺 class「${requiredClass}」（现在：${stack.className}）`,
    ).toBe(true);
  }
  for (const notice of notices) {
    const testId = notice.getAttribute("data-testid") ?? "（无 testid）";
    expect(
      notice.classList.contains(NOTICE_REQUIRED_CLASS),
      `${testId} 缺「${NOTICE_REQUIRED_CLASS}」（整条会吃不掉？）`,
    ).toBe(true);
    const positioningClasses = Array.from(notice.classList).filter(isPositioningToken);
    expect(positioningClasses, `${testId} 自己带了定位类（又回到 P-328 之前那条病）`).toEqual([]);
  }
  return stack;
}

// ── 源码结构守卫（TypeScript AST）──────────────────────────────────────────

interface NoticeJsxNode {
  readonly testId: string;
  readonly element: ts.JsxElement | ts.JsxSelfClosingElement;
  readonly openingElement: ts.JsxOpeningElement | ts.JsxSelfClosingElement;
}

function jsxAttributeNameText(attribute: ts.JsxAttribute): string {
  // `data-testid` 在 TS 的 JSX 扫描器里是**带连字符的标识符**（`scanJsxIdentifier` 允许 `-`）；
  // 万一哪天变成 namespaced name，`getText()` 仍能取到原始文案。两条都兜住，别拿 `.text` 硬猜。
  return ts.isIdentifier(attribute.name) ? attribute.name.text : attribute.name.getText();
}

function findJsxAttribute(
  element: ts.JsxOpeningElement | ts.JsxSelfClosingElement,
  name: string,
): ts.JsxAttribute | null {
  for (const property of element.attributes.properties) {
    if (ts.isJsxAttribute(property) && jsxAttributeNameText(property) === name) return property;
  }
  return null;
}

function stringAttributeValue(attribute: ts.JsxAttribute): string | null {
  const initializer = attribute.initializer;
  if (initializer === undefined) return null;
  if (ts.isStringLiteral(initializer)) return initializer.text;
  if (
    ts.isJsxExpression(initializer) &&
    initializer.expression !== undefined &&
    ts.isStringLiteral(initializer.expression)
  ) {
    return initializer.expression.text;
  }
  return null;
}

/** 把一个 className 表达式里**静态**的文本片段收集起来（模板字面量只取字面段）。 */
function collectStaticText(node: ts.Node, pieces: string[]): void {
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
    pieces.push(node.text);
    return;
  }
  if (ts.isTemplateExpression(node)) {
    pieces.push(node.head.text);
    for (const span of node.templateSpans) pieces.push(span.literal.text);
    return;
  }
  ts.forEachChild(node, (child) => collectStaticText(child, pieces));
}

/** 开标签的 className 静态 token（模板里 `${...}` 分支不参与——那两支恰好都不带定位类）。 */
function staticClassTokens(
  opening: ts.JsxOpeningElement | ts.JsxSelfClosingElement,
): string[] {
  const classNameAttribute = findJsxAttribute(opening, "className");
  if (classNameAttribute === null) return [];
  const pieces: string[] = [];
  collectStaticText(classNameAttribute, pieces);
  return pieces
    .join(" ")
    .split(/\s+/)
    .filter((token) => token.length > 0);
}

function collectNoticeJsxNodes(sourceFile: ts.SourceFile): NoticeJsxNode[] {
  const found: NoticeJsxNode[] = [];
  const noticeIds: readonly string[] = NOTICE_TEST_IDS;
  const visit = (node: ts.Node): void => {
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) {
      const openingElement = ts.isJsxElement(node) ? node.openingElement : node;
      const testIdAttribute = findJsxAttribute(openingElement, "data-testid");
      const testId = testIdAttribute === null ? null : stringAttributeValue(testIdAttribute);
      if (testId !== null && noticeIds.includes(testId)) {
        found.push({ testId, element: node, openingElement });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sourceFile);
  return found;
}

/** 最近的 JSX 元素祖先 ＝ DOM 上的直接父元素（中间的 `{cond && …}` 表达式不算）。 */
function nearestJsxElementAncestor(node: ts.Node): ts.JsxElement | null {
  let current: ts.Node | undefined = node.parent;
  while (current !== undefined) {
    if (ts.isJsxElement(current)) return current;
    current = current.parent;
  }
  return null;
}

function isDescendantOf(node: ts.Node, ancestor: ts.Node): boolean {
  let current: ts.Node | undefined = node;
  while (current !== undefined) {
    if (current === ancestor) return true;
    current = current.parent;
  }
  return false;
}

function findCanvasViewFunction(sourceFile: ts.SourceFile): ts.FunctionDeclaration {
  const matches: ts.FunctionDeclaration[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isFunctionDeclaration(node) && node.name?.text === "CanvasView") matches.push(node);
    ts.forEachChild(node, visit);
  };
  visit(sourceFile);
  if (matches.length !== 1) {
    throw new Error(`CanvasView.tsx 里应恰好有一个名为 CanvasView 的函数声明，实际 ${matches.length} 个`);
  }
  return matches[0];
}

function parseCanvasViewSource(): ts.SourceFile {
  return ts.createSourceFile(
    "CanvasView.tsx",
    canvasViewSource,
    ts.ScriptTarget.Latest,
    /* setParentNodes */ true,
    ts.ScriptKind.TSX,
  );
}

// ── 画布挂载垫片（与 `CanvasView.group.test.tsx` 同一套手法）───────────────

/** 手动注帧的通道：`CanvasSocket` 被 mock 成把 `options.onMessage` 交出来。 */
const socketCapture = vi.hoisted(() => {
  let onMessage: ((message: unknown) => void) | null = null;
  return {
    setOnMessage: (handler: ((message: unknown) => void) | null): void => {
      onMessage = handler;
    },
    getOnMessage: (): ((message: unknown) => void) | null => onMessage,
  };
});

vi.mock("./canvasSocket", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./canvasSocket")>();
  return {
    ...actual,
    // 必须是 function 实现（CanvasView 用 `new CanvasSocket(...)` 建实例）。
    CanvasSocket: vi.fn().mockImplementation(function CanvasSocketMock(
      this: unknown,
      options: { onMessage: (message: unknown) => void },
    ) {
      socketCapture.setOnMessage(options.onMessage);
      return { connect: vi.fn(), disconnect: vi.fn() };
    }),
  };
});

/** 真 React Flow + jsdom 吃时间（照同目录集成测的同一格上限）。 */
const INTEGRATION_TIMEOUT_MS = 20_000;
/** P-327 落盘闸失败那句话（与 `CanvasView.group.test.tsx` 同一条）。 */
const RUN_GATE_FAILURE_COPY = "还没能确认画布已落盘——稍后重试一次。";
/** 「选中里有组」时「分组」的出声句（`groupFailureMessage` 的 merge-unsupported 支）。 */
const MERGE_UNSUPPORTED_COPY = "本版只做建组";

/** 两个外散文本节点（t1 / t2）＋ 一个已有组 g0 带两个孩子（c1 / c2）。 */
function stackFixtureCanvas(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
      { id: "t2", type: "text", positions: { workflow: { x: 400, y: 0 } }, data: { name: "乙" } },
      {
        id: "g0",
        type: "group",
        positions: { workflow: { x: 0, y: 400 } },
        size: { width: 200, height: 200 },
        sizes: { workflow: { width: 200, height: 200 } },
        data: {},
      },
      {
        id: "c1",
        type: "image",
        positions: { workflow: { x: 20, y: 440 } },
        parentId: "g0",
        data: { name: "丙" },
      },
      {
        id: "c2",
        type: "image",
        positions: { workflow: { x: 60, y: 440 } },
        parentId: "g0",
        data: { name: "丁" },
      },
    ],
    edges: [],
  };
}

/** 会"回声"的假服务端（保存过的文件＝下一次 GET 的那一份）。 */
function makeEchoClient(initial: CanvasFile): CanvasDocumentClient & {
  savedFiles: CanvasFile[];
} {
  let current = structuredClone(initial);
  const savedFiles: CanvasFile[] = [];
  return {
    getCanvas: vi.fn(async () => structuredClone(current)),
    saveCanvas: vi.fn(async (file: CanvasFile): Promise<SaveResult> => {
      savedFiles.push(structuredClone(file));
      current = structuredClone(file);
      return { ok: true };
    }),
    savedFiles,
  };
}

function noopCreateTextNode(): CreateTextNodeFn {
  return vi.fn<CreateTextNodeFn>(async () => ({
    nodeId: "nobody",
    assetId: "nobody",
    path: "nobody.md",
    contentLength: 1,
    created: true,
  }));
}

function noopGenerationTaskClient(): GenerationTaskClient {
  return {
    listWorkflows: vi.fn(async () => []),
    createGenerationTask: vi.fn(async () => ({ nodeId: "nobody" })),
  };
}

const STARTED_RESULT: ExecuteGroupResult = {
  executionId: "exec-notice-stack-1",
  totalLayers: 1,
  executableCount: 2,
  totalChildren: 2,
  skipped: { nonExecutableCount: 0 },
  message: "started",
  noop: false,
};

function renderCanvasWithRunClient(
  client: CanvasDocumentClient,
  executeGroup: (groupId: string) => Promise<ExecuteGroupResult>,
): HTMLElement {
  const registry = registerDefaultNodes(new NodeRegistry());
  const getExecutionStatus = vi.fn(
    async (): Promise<GroupExecutionStatusResult> => ({ status: "unknown" as const }),
  );
  const { container } = render(
    <ExecuteGroupClientProvider value={{ executeGroup, getExecutionStatus }}>
      <CanvasView
        registry={registry}
        client={client}
        createTextNode={noopCreateTextNode()}
        generationTaskClient={noopGenerationTaskClient()}
      />
    </ExecuteGroupClientProvider>,
  );
  return container;
}

function nodeElement(container: HTMLElement, id: string): HTMLElement {
  const element = container.querySelector(`[data-testid="rf__node-${id}"]`);
  if (!(element instanceof HTMLElement)) throw new Error(`没找到节点元素：${id}`);
  return element;
}

/** jsdom 的 `MouseEventInit.view` 校验会抛错，d3-drag 又要它 ⇒ 实例上遮住只读 getter。 */
function mouseEventWithView(
  type: "mousedown" | "mouseup",
  element: HTMLElement,
  init: MouseEventInit,
): MouseEvent {
  const event = (
    type === "mousedown" ? createEvent.mouseDown(element, init) : createEvent.mouseUp(element, init)
  ) as MouseEvent;
  Object.defineProperty(event, "view", { value: window, configurable: true });
  return event;
}

/** 点一下节点 ⇒ 选中（mousedown + mouseup + click 三下；见 `CanvasView.group.test.tsx` 模块头）。 */
function pressNode(container: HTMLElement, id: string, multi = false): void {
  if (multi) fireEvent.keyDown(document, { key: "Control", ctrlKey: true });
  const element = nodeElement(container, id);
  const init = { button: 0, ctrlKey: multi };
  fireEvent(element, mouseEventWithView("mousedown", element, init));
  fireEvent(window, mouseEventWithView("mouseup", element, init));
  fireEvent.click(element, { ctrlKey: multi });
}

function nodesRendered(container: HTMLElement): boolean {
  return container.querySelectorAll(".react-flow__node").length > 0;
}

function runButton(): HTMLButtonElement | null {
  return document.querySelector('[data-action-ui-id="canvas.execute-group-button"]');
}

function groupButton(): HTMLButtonElement | null {
  return document.querySelector('[data-action-ui-id="canvas.group-button"]');
}

function injectCanvasUpdatedFrame(): void {
  const onMessage = socketCapture.getOnMessage();
  if (onMessage === null) throw new Error("CanvasSocket 的 onMessage 没抓到（mock 没装好？）");
  onMessage({ type: "canvas_updated", origin: "internal" });
}

beforeEach(() => {
  socketCapture.setOnMessage(null);
  installLayoutShim();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// ── 运行时：DOM 结构 ────────────────────────────────────────────────────────

describe("P-328 · 画布级提示排成一列（运行时 DOM）", () => {
  it(
    "保存被 409 拒 ＋ 点「跑这一组」被落盘闸拦下 ⇒ 两条提示同屏、同一条 flex 堆叠容器、各自不自带定位类",
    async () => {
      // 失败链会 console.error（工程底线⑦）——别把预期内的失败刷到测试输出里。
      vi.spyOn(console, "error").mockImplementation(() => {});
      const client = makeEchoClient(stackFixtureCanvas());
      vi.mocked(client.saveCanvas).mockRejectedValue(
        new CanvasSaveError(409, "CANVAS_STALE_VERSION_REJECTED", "stale base version"),
      );
      const executeGroup = vi.fn(async (_groupId: string) => STARTED_RESULT);
      const container = renderCanvasWithRunClient(client, executeGroup);
      await waitFor(() => expect(nodesRendered(container)).toBe(true));

      pressNode(container, "t1");
      pressNode(container, "t2", true);
      await waitFor(() => expect(runButton()).not.toBeNull());
      fireEvent.click(runButton()!);

      // ① 保存失败横幅（controller.saveError）
      await screen.findByTestId("canvas-save-error");
      // ② 同一发被 P-327 落盘闸拦下的「跑这一组」失败提示——P-328 之前它整条被①盖住。
      const runNotice = await screen.findByTestId("canvas-run-group-notice");
      expect(runNotice).toHaveAttribute("data-run-status", "failed");
      expect(runNotice).toHaveTextContent(RUN_GATE_FAILURE_COPY);
      // 闸真的拦住了 executeGroup（这一条不是结构判据，但它钉住"这两条提示是同一现场"）。
      expect(executeGroup).not.toHaveBeenCalled();

      // ③ 结构判据：同一条 flex 堆叠容器的直接子元素，容器/自身类名契约成立。
      assertSingleFlexStack(["canvas-save-error", "canvas-run-group-notice"]);
    },
    INTEGRATION_TIMEOUT_MS,
  );

  it(
    "重对齐失败（P-112）＋ 点「分组」的出声 ⇒ 两条提示同屏、同一条 flex 堆叠容器、各自不自带定位类",
    async () => {
      // 重对齐失败也会 console.error（工程底线⑦）——同一条处置。
      vi.spyOn(console, "error").mockImplementation(() => {});
      const client = makeEchoClient(stackFixtureCanvas());
      const executeGroup = vi.fn(async (_groupId: string) => STARTED_RESULT);
      const container = renderCanvasWithRunClient(client, executeGroup);
      await waitFor(() => expect(nodesRendered(container)).toBe(true));
      // 等真 React Flow 把尺寸量完（与 S3 用例同一前置；量尺寸不回写本地改动）。
      await new Promise((resolve) => setTimeout(resolve, 0));

      // ① 注一发「画布变了」帧，让重对齐那一发 GET 失败 ⇒ P-112 的 `realignError` 横幅。
      vi.mocked(client.getCanvas).mockRejectedValueOnce(new Error("一次拉取抖动"));
      injectCanvasUpdatedFrame();
      const realignNotice = await screen.findByTestId("canvas-realign-error");
      expect(realignNotice).toHaveTextContent("一次拉取抖动");

      // ② 选中「一个外散节点 ＋ 一个已有组」点「分组」⇒ merge-unsupported 的黄条。
      pressNode(container, "t1");
      pressNode(container, "g0", true);
      await waitFor(() => expect(groupButton()).not.toBeNull());
      fireEvent.click(groupButton()!);
      const groupNotice = await screen.findByTestId("canvas-group-notice");
      expect(groupNotice).toHaveTextContent(MERGE_UNSUPPORTED_COPY);

      // ③ 结构判据：两条同处一条 flex 堆叠。
      assertSingleFlexStack(["canvas-realign-error", "canvas-group-notice"]);
    },
    INTEGRATION_TIMEOUT_MS,
  );
});

// ── 源码结构守卫：五条一起（含运行时造不出的 canvas-history-notice）────────

describe("P-328 · 源码结构守卫（TS AST）：五条提示同挂一条 flex 堆叠容器", () => {
  it("五个 testid 的最近 JSX 祖先元素是**同一个**容器，且该容器带齐 flex 堆叠那套 class", () => {
    const sourceFile = parseCanvasViewSource();
    const noticeNodes = collectNoticeJsxNodes(sourceFile);

    // 每个 testid 恰好一处（重复/缺失都响亮失败）。
    expect(noticeNodes.map((node) => node.testId).sort()).toEqual([...NOTICE_TEST_IDS].sort());

    const canvasViewFunction = findCanvasViewFunction(sourceFile);
    const ancestorByTestId = new Map<string, ts.JsxElement>();
    for (const node of noticeNodes) {
      expect(
        isDescendantOf(node.element, canvasViewFunction),
        `${node.testId} 不在 CanvasView 组件里（守卫锚错地方了？）`,
      ).toBe(true);
      const nearest = nearestJsxElementAncestor(node.element);
      if (nearest === null) {
        throw new Error(`${node.testId} 没有任何 JSX 元素祖先——它不在任何堆叠容器里`);
      }
      ancestorByTestId.set(node.testId, nearest);
    }

    // 同一容器：五条的最近 JSX 祖先必须是同一个节点对象（搬出去 ⇒ 这里红）。
    const container = ancestorByTestId.get(NOTICE_TEST_IDS[0]);
    if (container === undefined) throw new Error(`没取到 ${NOTICE_TEST_IDS[0]} 的祖先容器`);
    for (const testId of NOTICE_TEST_IDS) {
      expect(
        ancestorByTestId.get(testId) === container,
        `${testId} 的最近 JSX 祖先元素不是同一条堆叠容器（被搬出去了？）`,
      ).toBe(true);
    }
    const containerClasses = staticClassTokens(container.openingElement);
    for (const requiredClass of STACK_CONTAINER_REQUIRED_CLASSES) {
      expect(
        containerClasses,
        `堆叠容器缺 class「${requiredClass}」（现在：${containerClasses.join(" ")}）`,
      ).toContain(requiredClass);
    }
    // 容器自己就是定位层（absolute/top-14/z-[57] 在容器上，不在提示上）。
    expect(isPositioningToken("absolute")).toBe(true); // 自检：判据函数对正样本为真
    expect(containerClasses.filter(isPositioningToken)).toEqual(
      expect.arrayContaining(["absolute", "inset-x-0", "top-14", "z-[57]"]),
    );
  });

  it("五条提示各自的开标签只带 pointer-events-auto、不带任何定位类", () => {
    const sourceFile = parseCanvasViewSource();
    const noticeNodes = collectNoticeJsxNodes(sourceFile);
    expect(noticeNodes).toHaveLength(NOTICE_TEST_IDS.length);

    for (const node of noticeNodes) {
      const tokens = staticClassTokens(node.openingElement);
      expect(tokens, `${node.testId} 缺「${NOTICE_REQUIRED_CLASS}」`).toContain(
        NOTICE_REQUIRED_CLASS,
      );
      expect(
        tokens.filter(isPositioningToken),
        `${node.testId} 的开标签带了定位类（P-328 之前那条病）`,
      ).toEqual([]);
    }
  });
});
