/** P-140 回填契约：**点选必须真的写进路径输入；读不到绝对路径必须当场说清**。
 *
 * 与 `pathPicking.p140.test.tsx` 的分工（两个文件互不重叠）：
 * - 那份钉「按钮存在 + 点了会开选择器」——是**入口**契约；
 * - 本文件钉「选完之后输入框里发生了什么」——是**回填**契约。
 *   入口契约全绿也证明不了功能可用：按钮能开框、但回执被丢掉，用户面前
 *   仍然是一次"选完像没选"的静默失败。这正是要防的"绿测替不可用功能背书"。
 *
 * ## 已核实的现状（2026-10-22 逐行读源码，HEAD `7522ea14`）
 *
 * - `components/path-pick-button.tsx` 的 `fileSystemPath` 只读 `(file as FileWithPath).path`；
 *   运行环境没给 `File.path` 时，`selectionPaths()` 回空表，`onPicked` 照样被调用；
 * - `archive/ArchivePanel.tsx` 的 `applyPickedPath` 与 `edit/MediaEditPanel.tsx` 的同名助手
 *   都只在 `selection.paths` 非空时写值，**空回执 = 静默什么都不做**；
 * - 两个面板里都**没有任何**提示文案（`role=alert/status` 的既有节点只报导入/导出进度）。
 *
 * ⇒ 今天的预期读数：**用例 A 绿（有 `path` 时回填成立）、用例 B 红（无 `path` 时界面无提示）**。
 *   用例 B 是**契约先立**：产品补上可见提示后应转绿。**不许**为了让这条变绿而放宽断言
 *   或改产品——它的红色就是当前 16/16 静默失败的证据。
 *
 * ## 用例 B 认的提示形态
 *
 * 用户只要求"界面上出现可见提示"，不押实现：
 * - `role="alert"` / `role="status"` / `aria-live` 区域，或任何**叶子元素**的文本；
 * - 文本必须同时含「失败语义」（读不到／拿不到／无法获取／不可用…）与「路径」，
 *   或直接写「请手打／请手动输入」——单纯一个「绝对路径」标签不算
 *   （`archiveConstants.ts` 的 placeholder 里本来就有"绝对路径"，不能被误认成提示）；
 * - 可见性用 jsdom 能判的三种：无 `hidden` 祖先、无 `aria-hidden`、`getComputedStyle`
 *   不是 `display:none`／`visibility:hidden`。布局级可见性只有真浏览器看得见，
 *   这里只保证"不是给屏幕阅读器/调试用的隐藏节点"。
 *
 * 不 mock 被测组件：两个面板都走真实渲染，真实 `PathPickButton`，只是替
 * jsdom 补上"系统对话框返回了文件"这一步（defineProperty 挂 `files`）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ArchivePanel } from "./archive/ArchivePanel";
import type { ArchiveClient } from "./archive/archiveApi";
import { PATH_PICK_SAVE_UNAVAILABLE_HINT } from "./components/path-pick-button";
import { MediaEditPanel } from "./edit/MediaEditPanel";
import type { MediaEditClient } from "./edit/mediaEditApi";

/** 提示文案的判据：失败语义 + 路径，或直接请用户手打（见文件头）。 */
const PATH_UNAVAILABLE_HINT_PATTERN =
  /(读不到|拿不到|无法(读取|获取|取得)|不能(读取|获取)|不可(读取|用)|不支持)[^。；\n]{0,24}(绝对路径|路径)|(绝对路径|路径)[^。；\n]{0,24}(读不到|拿不到|无法(读取|获取)|不可(读取|用))|请(手打|手动输入)/;

/** 选择器回执里的一个文件；`path`/`webkitRelativePath` 按需挂（jsdom 的原生值恒为空）。 */
interface PickedFileSpec {
  name: string;
  /** 桌面壳／较早版本的 Chromium 会给的本地绝对路径；不给＝模拟纯浏览器。 */
  path?: string;
  /** `webkitdirectory` 选中时 Chromium 会带上的相对尾巴。 */
  webkitRelativePath?: string;
}

function makePickedFile(spec: PickedFileSpec): File {
  const file = new File(["picked"], spec.name, { type: "application/octet-stream" });
  if (spec.path !== undefined) {
    Object.defineProperty(file, "path", { value: spec.path, configurable: true });
  }
  if (spec.webkitRelativePath !== undefined) {
    Object.defineProperty(file, "webkitRelativePath", {
      value: spec.webkitRelativePath,
      configurable: true,
    });
  }
  return file;
}

/**
 * 模拟"用户在系统文件框里选完了"：把 files 挂到隐藏 input 上再发 change。
 *
 * Why 用 defineProperty 而不是 `fireEvent.change(input, { target: { files } })`：
 * jsdom 的 `files` 是**只读 getter**，赋值路径不可靠；显式定义 own property 是
 * jsdom 文件输入测试的通行做法，且走的是组件真实的 `onChange`。
 */
function choosePickedFiles(input: HTMLElement, files: readonly File[]): void {
  Object.defineProperty(input, "files", { value: files, configurable: true });
  fireEvent.change(input);
}

function isElementVisible(element: HTMLElement): boolean {
  if (element.hidden) return false;
  if (element.getAttribute("aria-hidden") === "true") return false;
  if (element.closest("[hidden]") !== null) return false;
  if (element.closest('[aria-hidden="true"]') !== null) return false;
  const style = window.getComputedStyle(element);
  return style.display !== "none" && style.visibility !== "hidden";
}

/**
 * 在面板里找"读不到绝对路径"的可见提示。
 *
 * 先看 live region（整段文本可能是拼出来的），再看叶子元素（提示可能是普通 `<p>`）；
 * 只认**文本**含判据的元素——placeholder / title / aria-label 都不算"上屏提示"。
 */
function findPathUnavailableHint(root: HTMLElement): { text: string; role: string | null } | null {
  const liveRegions = Array.from(
    root.querySelectorAll<HTMLElement>('[role="alert"], [role="status"], [aria-live]'),
  );
  const leaves = Array.from(root.querySelectorAll<HTMLElement>("*")).filter(
    (element) => element.children.length === 0,
  );
  for (const element of [...liveRegions, ...leaves]) {
    const text = (element.textContent ?? "").trim();
    if (text === "" || !PATH_UNAVAILABLE_HINT_PATTERN.test(text)) continue;
    if (!isElementVisible(element)) continue;
    return { text, role: element.getAttribute("role") };
  }
  return null;
}

function expectPathUnavailableHint(root: HTMLElement, context: string): void {
  const hint = findPathUnavailableHint(root);
  expect(
    hint,
    `${context}：选中的文件没有 \`path\` 时，界面没有任何可见提示。` +
      "契约要求给出「读不到绝对路径，请手打」一类的可见反馈（role=alert/status 或明确文案）；" +
      "当前实现是**静默吞掉回执**——用户点完选择器会以为操作生效了。",
  ).not.toBeNull();
}

function makeArchiveClient(): ArchiveClient {
  return {
    exportProjectZip: vi.fn(async () => ({
      filePath: "D:/workspace/proj.zip",
      size: 1,
      opencodeSessionCount: 0,
      dedupAliasCount: 0,
    })),
    importProjectZip: vi.fn(async () => ({
      targetDir: "D:/workspace/proj",
      name: "proj",
      originalName: "proj",
      opencodeSessionCount: 0,
      expectedOpencodeSessionCount: 0,
      opencodeImportError: null,
      rematerializedAliasCount: 0,
    })),
  };
}

function makeMediaEditClient(): MediaEditClient {
  return {
    removeBackground: vi.fn(),
    eraseImage: vi.fn(),
    enhanceImage: vi.fn(),
    concatenateVideos: vi.fn(async () => ({ ok: true as const, path: "out/merged.mp4" })),
    embedAudio: vi.fn(async () => ({ ok: true as const, path: "out/embedded.mp4" })),
    extractAudio: vi.fn(),
    asr: vi.fn(async () => ({ ok: true as const, text: "", segments: [] })),
    asrMediaKit: vi.fn(),
    asrWhisper: vi.fn(),
    lipSync: vi.fn(async () => ({ ok: true as const, path: "out/lip.mp4" })),
    redrawImage: vi.fn(),
    outpaintImage: vi.fn(),
    moveObjectImage: vi.fn(),
    textEditImage: vi.fn(),
    layerDecompose: vi.fn(),
    superResolution: vi.fn(),
    videoUpscale: vi.fn(),
    superResolutionPreview: vi.fn(),
  } as MediaEditClient;
}

afterEach(() => {
  cleanup();
  delete (window as Window & { stardustDesktop?: unknown }).stardustDesktop;
  vi.restoreAllMocks();
});

describe("P-140 回填 · 有绝对路径时必须写进输入框", () => {
  it("归档「恢复到这个文件夹」目录输入：选中目录后回填目录根", () => {
    render(<ArchivePanel client={makeArchiveClient()} baseUrl="http://gw" />);
    const input = screen.getByTestId("archive-import-dest");
    const pickerInput = screen.getByTestId("archive-import-dest-pick-input");

    choosePickedFiles(pickerInput, [
      makePickedFile({
        name: "a.zip",
        path: "D:/work/proj/sub/a.zip",
        webkitRelativePath: "proj/sub/a.zip",
      }),
    ]);

    // 目录档回填的是"所选目录根"：绝对文件路径减掉 webkitRelativePath 的层数。
    expect(input).toHaveValue("D:/work/proj");
  });

  it("成片台「合成音视频·视频路径」：选中文件后回填该绝对路径", () => {
    render(<MediaEditPanel client={makeMediaEditClient()} />);
    const input = screen.getByTestId("media-edit-embed-video");
    const pickerInput = screen.getByTestId("media-edit-embed-video-pick-input");

    choosePickedFiles(pickerInput, [
      makePickedFile({ name: "clip.mp4", path: "D:/media/clip.mp4" }),
    ]);

    expect(input).toHaveValue("D:/media/clip.mp4");
  });
});

describe("P-140 回填 · 读不到绝对路径时必须给出可见提示", () => {
  it("归档「恢复到这个文件夹」目录输入：无 path 时保留手打值，并提示读不到绝对路径", () => {
    const { container } = render(
      <ArchivePanel client={makeArchiveClient()} baseUrl="http://gw" />,
    );
    const input = screen.getByTestId("archive-import-dest");
    fireEvent.change(input, { target: { value: "D:/manual/out" } });
    const pickerInput = screen.getByTestId("archive-import-dest-pick-input");

    choosePickedFiles(pickerInput, [
      makePickedFile({ name: "a.zip", webkitRelativePath: "proj/a.zip" }),
    ]);

    // 不能拿文件名冒充路径：手打值必须原样保留。
    expect(input).toHaveValue("D:/manual/out");
    expectPathUnavailableHint(container, "归档「恢复到这个文件夹」");
  });

  it("成片台「合成音视频·视频路径」：无 path 时保留手打值，并提示读不到绝对路径", () => {
    const { container } = render(<MediaEditPanel client={makeMediaEditClient()} />);
    const input = screen.getByTestId("media-edit-embed-video");
    fireEvent.change(input, { target: { value: "D:/manual/clip.mp4" } });
    const pickerInput = screen.getByTestId("media-edit-embed-video-pick-input");

    choosePickedFiles(pickerInput, [makePickedFile({ name: "clip.mp4" })]);

    expect(input).toHaveValue("D:/manual/clip.mp4");
    expectPathUnavailableHint(container, "成片台「合成音视频·视频路径」");
  });
});

describe("P-140b 保存档 · 导出备份落点的桌面桥与浏览器回退", () => {
  it("桌面桥回 .zip 目标路径 ⇒ 原样回填「保存备份到」输入框", async () => {
    Object.defineProperty(window, "stardustDesktop", {
      value: { pickSaveFile: async () => "D:/out/proj.zip" },
      configurable: true,
    });
    render(<ArchivePanel client={makeArchiveClient()} baseUrl="http://gw" />);
    const input = screen.getByTestId("archive-export-dest");

    fireEvent.click(screen.getByTestId("archive-export-dest-pick"));

    await waitFor(() => expect(input).toHaveValue("D:/out/proj.zip"));
  });

  it("纯浏览器无桥：可见提示请手填、保留手打值，且不点开「打开」文件框", () => {
    const inputClickSpy = vi.spyOn(HTMLInputElement.prototype, "click");
    render(<ArchivePanel client={makeArchiveClient()} baseUrl="http://gw" />);
    const input = screen.getByTestId("archive-export-dest");
    fireEvent.change(input, { target: { value: "D:/manual/out.zip" } });

    fireEvent.click(screen.getByTestId("archive-export-dest-pick"));

    const hint = screen.getByTestId("archive-export-dest-pick-hint");
    expect(hint).toHaveTextContent(PATH_PICK_SAVE_UNAVAILABLE_HINT);
    // P-140b：失败提示必须被读屏立刻播报（产品把非 pending 的提示都升成 alert）。
    expect(hint).toHaveAttribute("role", "alert");
    expect(input).toHaveValue("D:/manual/out.zip");
    // 保存档没有等价回退：文件 input 开的是"打开"框，语义相反——不许拿它冒充保存框。
    expect(inputClickSpy).not.toHaveBeenCalled();
  });
});
