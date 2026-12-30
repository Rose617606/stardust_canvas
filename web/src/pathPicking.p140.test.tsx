/** P-140 红测：所有「路径类输入」必须能鼠标点选（文件框／文件夹框），手打保留为高级入口。
 *
 * ## 已核实的现状（2026-10-22 逐件读源码，HEAD `1060ab39`）
 *
 * | 实例 | 现役控件 | 现状 |
 * |---|---|---|
 * | ① 归档导入 zip | `ArchivePanel` 的 `archive-import-zip` | 纯文本输入，无选择钮 |
 * | ② 归档解包到 | `ArchivePanel` 的 `archive-import-dest` | 纯文本输入，无选择钮 |
 * | ③ 素材从磁盘导入 | **P-162 已把该入口从渲染树撤下**（`MediaAssetPicker` 只留「选择文件」） | 天然是系统文件框 |
 * | ④ 归档导出到 | `ArchivePanel` 的 `archive-export-dest` | 纯文本输入，无选择钮 |
 * | ⑤ 成片台拼接路径 | `MediaEditPanel` 的 `media-edit-concat-paths` | 纯 textarea 手打多行 |
 * | ⑥⑦ 合成音视频 | `MediaEditPanel` 的 `media-edit-embed-video` / `…-embed-audio` | 纯文本输入，无选择钮 |
 * | ⑧⑨ 唇形同步 | `MediaEditPanel` 的 `media-edit-lipsync-video` / `…-lipsync-audio` | 纯文本输入，无选择钮 |
 * | ⑩ 转写文本 | `MediaEditPanel` 的 `media-edit-asr-audio` | 纯文本输入，无选择钮 |
 * | ⑪ 人声去噪 | `VoicePanel` 的 `voice-isolate-path` | 纯文本输入，无选择钮 |
 * | ⑫⑬ 音色克隆 | `VoicePanel` 的 `voice-clone-audio` / `voice-clone-prompt-audio` | 纯文本输入，无选择钮（录制是另一来源，不是文件框） |
 * | ⑭ 附件挂接 | `EntityMaterials` 的 `asset-center-attachments-workspace-path` | 纯文本输入，无选择钮（「传文件」直接上传，不回填路径） |
 * | ⑮ 加入创作页 | `EntityMaterials` 的 `asset-center-materialize-path` | 纯文本输入，无选择钮（不做工作区选择器） |
 * | ⑯ 缺件手动定位 | `AssetSurfacePanel` 的 `asset-surface-missing-new-path` | 纯文本输入，无选择钮（不做原生打开对话框） |
 * | ⑰ 项目资产锚定 | `ProjectAssetsPanel` 的「文件绝对路径」 | 纯文本输入，无选择钮 |
 *
 * 共计 **16 处现役路径输入**（编号沿用旧表；③ 已被 P-162 撤下、不计缺口；⑥—⑰ 里
 * ⑫⑬⑮⑯⑰ 是扩展轮按源码扫出来的、班表 7 处之外的同类实例）。
 *
 * **不纳入判据的两类**（不是静默跳过，理由写在这里）：
 * - `AssetSurfacePanel` 的 `asset-surface-path-filter` / `asset-surface-folder-filter`
 *   是**查询过滤**（按路径/目录筛选列表），不是"选中一个文件去执行操作"的目标；
 * - `MediaImportForm`（H2/H3 贴路径/贴链接）仍是纯文本输入，但 P-162 已把它从渲染树
 *   撤下（`MediaAssetPicker` 不渲染、不消费 `onImport`），当前没有用户可达入口。
 * - 已经天然是系统文件框的既有面（不计红）：`MediaAssetPicker`、LUT 导入、ComfyUI
 *   工作流导入/运行输入上传、Misc HEIC、素材附件「传文件」。
 *
 * 用户原话（P-140）：「设计很有问题，应该直接鼠标点文件，这是共性问题」；
 * 追加实例⑤原话：「文件选取不是图形化界面，全靠路径，这只有程序员会习惯」。
 *
 * ## 本文件钉的契约（修法落地时按这个给钮）
 *
 * 1. 每个路径输入旁必须有一颗**按钮**（role=button），文案以「选择文件」或
 *    「选择文件夹／选择目录」开头；**保存落点**（P-140b 起）以「选择保存…」开头
 *    （`PathPickButton` 的 `save` 档，开的是系统保存框而不是目录框）；宿主可用
 *    `label` 覆盖成更贴切的名（归档导入＝「选择备份包」）；
 * 2. 点它必须真的打开选择器。jsdom 里没有系统文件框，选择器探针认四种现役实现：
 *    - 隐藏 `<input type="file">.click()`（浏览器最小面；`MediaAssetPicker` 已在用）；
 *    - `window.showOpenFilePicker` / `showSaveFilePicker` / `showDirectoryPicker`
 *      （File System Access API；导出落点对应 save picker）；
 *    - `window.stardustDesktop` 上的 preload 桥方法（Electron 主进程系统对话框）。
 *    **只要触发其中任意一种就算过**——判据是"用户能点出选择器"，不是押某一种实现；
 * 3. 原输入框仍在、仍可手打（P-140 明写"手打路径保留为高级入口"）。
 *
 * ## 为什么用「最近 DOM 距离」找配对的钮，而不写死 `data-testid`
 *
 * "输入旁"的视觉事实在 jsdom 里看不见（布局类只有真浏览器看得见）。这里退一步，
 * 用 DOM 距离判定"同一行"：从输入出发、找所有选择钮里离它最近的一颗，要求距离 ≤ 3。
 * 这样实现把钮放在 `<label>` 内、行容器内、或输入自身旁边都能过；而"给别的高斯
 * 输入配的钮"不会被误认（它更远）。若实现愿意给出 `${inputTestId}-pick` 的
 * testid，也直接认——那是更稳的锚，但不是唯一路径。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { ArchivePanel } from "./archive/ArchivePanel";
import type { ArchiveClient } from "./archive/archiveApi";
import type { AssetCenterClient } from "./assetCenter/assetCenterApi";
import {
  EntityAttachmentsEditor,
  MaterializeDialog,
  type EntityWithAttachments,
} from "./assetCenter/EntityMaterials";
import { AssetSurfacePanel } from "./assetSurface/AssetSurfacePanel";
import type { AssetSurfaceClientLike, AssetSurfaceRecord } from "./assetSurface/assetSurfaceApi";
import { MediaEditPanel } from "./edit/MediaEditPanel";
import type { MediaEditClient } from "./edit/mediaEditApi";
import { ProjectAssetsPanel } from "./projectAssets/ProjectAssetsPanel";
import type { ProjectAssetsClient } from "./projectAssets/projectAssetsApi";
import { PROJECT_ASSETS_ANCHOR_PATH_LABEL } from "./projectAssets/projectAssetsConstants";
import { resetTagRegistrySnapshot } from "./tags/tagRegistryStore";
import { MediaAssetPicker } from "./upload/MediaAssetPicker";
import { MEDIA_PICKER_CHOOSE_FILE, MEDIA_PICKER_TITLE } from "./upload/uploadConstants";
import { VoicePanel } from "./voice/VoicePanel";
import type { VoiceClient } from "./voice/voiceApi";

/** 这两处输入没有 testid（沿用原件的 `data-action-ui-id` 埋点）——测试侧给个名字。 */
const ENTITY_ATTACHMENTS_PATH_UI_ID = "asset-center-attachments-workspace-path";
const ENTITY_MATERIALIZE_PATH_UI_ID = "asset-center-materialize-path";

const FILE_PICK_BUTTON_NAME = /^选择文件/;
const DIRECTORY_PICK_BUTTON_NAME = /^选择(文件夹|目录)/;
/** P-140b 新增「保存档」：导出落点要的是"保存到哪个新 .zip"，不是"选一个已存在的目录"。 */
const SAVE_PICK_BUTTON_NAME = /^选择保存/;
/** 归档导入 zip 的宿主自定义文案（`archiveConstants.ts` 的 `ARCHIVE_IMPORT_ZIP_PICK_LABEL`）。 */
const ARCHIVE_ZIP_PICK_BUTTON_NAME = /^选择备份包$/;

interface PickerProbe {
  openedCount: () => number;
  describeOpened: () => string;
  restore: () => void;
}

interface PickerWindowExtensions {
  stardustDesktop?: unknown;
  showOpenFilePicker?: unknown;
  showSaveFilePicker?: unknown;
  showDirectoryPicker?: unknown;
}

function pickerWindow(): PickerWindowExtensions {
  return window as unknown as PickerWindowExtensions;
}

/**
 * 选择器探针：只记"有没有被打开"，不替被测物做选择。
 * 三种实现并存是**兼容**不是放水——见文件头契约 2。
 */
function installPickerProbe(): PickerProbe {
  const opened: string[] = [];
  const inputClickSpy = vi.spyOn(HTMLInputElement.prototype, "click");
  // 只认 `<input type="file">` 的点击：文本框 `.click()`（聚焦）不算打开选择器，
  // 否则一个"点一下就聚焦"的假钮也能骗过本测试。
  inputClickSpy.mockImplementation(function (this: HTMLInputElement) {
    if (this.type === "file") {
      opened.push("input[type=file].click()");
    }
  });

  const extensionWindow = pickerWindow();
  const hadBridge = Object.prototype.hasOwnProperty.call(window, "stardustDesktop");
  const originalBridge = extensionWindow.stardustDesktop;
  // 只记"选择器类"桥方法：正常渲染时读 versions 之类的调用不算反馈/选择信号。
  const PICKER_BRIDGE_METHOD = /pick|choose|select|file|folder|directory|open|dialog|path/i;
  const bridge = new Proxy(
    {},
    {
      get(_target, property) {
        if (typeof property !== "string" || !PICKER_BRIDGE_METHOD.test(property)) {
          return undefined;
        }
        return () => {
          opened.push(`stardustDesktop.${property}()`);
          return Promise.resolve(null);
        };
      },
    },
  );
  extensionWindow.stardustDesktop = bridge;

  const hadShowOpenFilePicker = Object.prototype.hasOwnProperty.call(
    window,
    "showOpenFilePicker",
  );
  const originalShowOpenFilePicker = extensionWindow.showOpenFilePicker;
  extensionWindow.showOpenFilePicker = async () => {
    opened.push("showOpenFilePicker()");
    return [];
  };

  // 「导出到」这类**保存落点**在浏览器里的对位是 save picker（不是保存对话框）；
  // 探针不认它会把一个正确实现误判成"没打开选择器"。
  const hadShowSaveFilePicker = Object.prototype.hasOwnProperty.call(
    window,
    "showSaveFilePicker",
  );
  const originalShowSaveFilePicker = extensionWindow.showSaveFilePicker;
  extensionWindow.showSaveFilePicker = async () => {
    opened.push("showSaveFilePicker()");
    return {};
  };

  const hadShowDirectoryPicker = Object.prototype.hasOwnProperty.call(
    window,
    "showDirectoryPicker",
  );
  const originalShowDirectoryPicker = extensionWindow.showDirectoryPicker;
  extensionWindow.showDirectoryPicker = async () => {
    opened.push("showDirectoryPicker()");
    return {};
  };

  return {
    openedCount: () => opened.length,
    describeOpened: () => (opened.length === 0 ? "（一次都没触发）" : opened.join(", ")),
    restore: () => {
      inputClickSpy.mockRestore();
      if (hadBridge) {
        extensionWindow.stardustDesktop = originalBridge;
      } else {
        delete extensionWindow.stardustDesktop;
      }
      if (hadShowOpenFilePicker) {
        extensionWindow.showOpenFilePicker = originalShowOpenFilePicker;
      } else {
        delete extensionWindow.showOpenFilePicker;
      }
      if (hadShowSaveFilePicker) {
        extensionWindow.showSaveFilePicker = originalShowSaveFilePicker;
      } else {
        delete extensionWindow.showSaveFilePicker;
      }
      if (hadShowDirectoryPicker) {
        extensionWindow.showDirectoryPicker = originalShowDirectoryPicker;
      } else {
        delete extensionWindow.showDirectoryPicker;
      }
    },
  };
}

function domDistance(first: Element, second: Element): number {
  const firstAncestors: Element[] = [];
  for (let node: Element | null = first; node !== null; node = node.parentElement) {
    firstAncestors.push(node);
  }
  let secondDepth = 0;
  for (let node: Element | null = second; node !== null; node = node.parentElement) {
    const firstDepth = firstAncestors.indexOf(node);
    if (firstDepth >= 0) {
      return firstDepth + secondDepth;
    }
    secondDepth += 1;
  }
  return Number.POSITIVE_INFINITY;
}

/** 找离该输入最近的一颗「选择…」钮；距离 ≤ 3 才算"旁"。 */
function findPickButton(
  input: HTMLElement,
  inputLabel: string,
  expectedName: RegExp,
): HTMLElement {
  const testId = input.getAttribute("data-testid");
  const explicit = testId === null ? null : screen.queryByTestId(`${testId}-pick`);
  if (explicit !== null) {
    expect(explicit).toHaveAccessibleName(expectedName);
    return explicit;
  }

  // 按**可访问名**取候选（`name` 选项就是 accessible name）：图标钮只给
  // `aria-label="选择文件"` 也认；不再用 `textContent` 二次过滤，避免把纯图标钮
  // 误判成"没有按钮"。
  const candidates = screen.queryAllByRole("button", { name: expectedName });
  expect(
    candidates.length,
    `路径输入 ${inputLabel} 旁没有「选择文件／选择文件夹」按钮（找到 ${candidates.length} 颗候选）`,
  ).toBeGreaterThan(0);

  const ranked = candidates
    .map((button) => ({ button, distance: domDistance(input, button) }))
    .sort((left, right) => left.distance - right.distance);
  const nearest = ranked[0];
  expect(
    nearest.distance,
    `最近的「选择…」按钮离输入 ${inputLabel} 有 ${nearest.distance} 层 DOM（>3 不算"旁"）`,
  ).toBeLessThanOrEqual(3);
  return nearest.button;
}

function expectPickerOpensFor(
  input: HTMLElement,
  inputLabel: string,
  expectedName: RegExp,
): void {
  const button = findPickButton(input, inputLabel, expectedName);
  const before = pickerProbe.openedCount();
  fireEvent.click(button);
  expect(
    pickerProbe.openedCount(),
    `${inputLabel} 的选择按钮点了没反应：${pickerProbe.describeOpened()}`,
  ).toBeGreaterThan(before);
}

function expectPickerOpens(inputTestId: string, expectedName: RegExp): void {
  expectPickerOpensFor(screen.getByTestId(inputTestId), inputTestId, expectedName);
}

/** 没有 `data-testid` 的输入按原件埋点找（`EntityMaterials` 的两处）。 */
function inputByActionUiId(actionUiId: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-action-ui-id="${actionUiId}"]`);
  expect(element, `找不到路径输入 ${actionUiId}`).not.toBeNull();
  return element as HTMLElement;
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

function makeVoiceClient(): VoiceClient {
  return {
    listVoices: vi.fn(async () => []),
    cloneVoice: vi.fn(async () => ({ voice_id: "hub_1" }) as never),
    designVoice: vi.fn(async () => ({ voice_id: "ttv_2" }) as never),
    isolateVoice: vi.fn(async () => ({ ok: true as const, path: "audio/isolated.mp3" })),
  };
}

function makeAssetCenterClient(): AssetCenterClient {
  const notUsed = () => {
    throw new Error("未预期调用");
  };
  return {
    listEntities: notUsed as never,
    getEntity: notUsed as never,
    createEntity: notUsed as never,
    updateEntity: vi.fn(async () => ({ id: "e1" }) as never),
    deleteEntity: notUsed as never,
    search: notUsed as never,
    libraryStatus: notUsed as never,
    listWorkspaceRefs: notUsed as never,
    createEntityFromPaths: notUsed as never,
    importEntity: notUsed as never,
    exportEntityUrl: (entityId: string) => `/x/${entityId}`,
    exportEntitiesBatchUrl: () => null,
    resolveUrl: (path: string) => path,
    uploadBlob: vi.fn(async (file: File) => ({
      blobPath: `blobs/${file.name}`,
      byteSize: 3,
      kind: "image" as const,
      originalFilename: file.name,
    })),
    appendAttachmentFromWorkspace: vi.fn(async () => ({
      id: "att-9",
      originalFilename: "c.png",
    }) as never),
    getAttachment: notUsed as never,
    attachmentBlobUrl: (id: string) => `/blob/${id}`,
    attachmentPlaybackUrl: (id: string) => `/play/${id}`,
    blobPreviewUrl: (blobPath: string) => `/preview/${blobPath}`,
    blobPlaybackUrl: (blobPath: string) => `/blay/${blobPath}`,
    lookupAttachment: notUsed as never,
    patchAttachmentPrompt: vi.fn(async () => ({ id: "att-1" }) as never),
    materializeEntity: vi.fn(async () => ({ workspacePath: "/ws/x", agentPayload: {} })),
    unmaterializeEntity: notUsed as never,
    dropEntityToCanvas: notUsed as never,
    createSuggestion: notUsed as never,
    listPendingSuggestions: vi.fn(async () => []),
    approveSuggestion: vi.fn(async () => ({}) as never),
    rejectSuggestion: vi.fn(async () => ({}) as never),
  };
}

function makeEntity(): EntityWithAttachments {
  return {
    id: "e1",
    type: "character",
    name: "船长",
    description: "",
    schema: {},
    metadata: {},
    useCount: 0,
    createdAt: 0,
    updatedAt: 0,
    deletedAt: null,
    recycledAt: null,
    attachments: [],
  };
}

const MISSING_ASSET_ROW: AssetSurfaceRecord = {
  id: "missing-1",
  path: "media/lost.png",
  type: "image",
  name: "lost.png",
  status: "missing",
  tagIds: [],
};

function makeAssetSurfaceClient(): AssetSurfaceClientLike {
  return {
    listAssets: vi.fn(async () => [MISSING_ASSET_ROW]),
    listAssetsByFolder: vi.fn(async () => []),
    createTextAsset: vi.fn(async () => ({ ok: true as const, assetId: "t1", path: "第一行.md" })),
    updateAssetMetadata: vi.fn(async () => ({ ok: true, metadata: {} })),
    updateAssetTags: vi.fn(async () => ({ ok: true, tagIds: [] })),
    updateAssetTagsBatch: vi.fn(async () => ({ ok: true, updatedAssets: [] })),
    mergeCandidate: vi.fn(async () => ({ ok: true as const })),
    removeMissing: vi.fn(async () => ({ ok: true as const })),
    locateMissing: vi.fn(async () => ({ ok: true as const })),
    triggerReconcile: vi.fn(async () => ({ status: "completed", duration_ms: 1 })),
  };
}

function makeProjectAssetsClient(): ProjectAssetsClient {
  return {
    searchProjectAssetMentions: vi.fn(async () => ({ items: [], truncated: false })),
    anchorProjectAssets: vi.fn(async () => ({ ok: true, anchored: [] })),
    propagateProjectAssetEvents: vi.fn(async () => ({
      ok: true,
      relinked: 0,
      rekeyed: 0,
      removed: 0,
      noop: 0,
      failed: 0,
    })),
    trackFile: vi.fn(async () => ({
      ok: true,
      id: "as-1",
      path: "x.png",
      type: "image",
      metadata: {},
    })),
  };
}

// 探针在**渲染前**就装好：实现很可能按"桥/File System Access API 是否可用"决定
// 要不要渲染选择钮；渲染后才装会把正确实现误判成"没有按钮"。
let pickerProbe: PickerProbe;

beforeEach(() => {
  pickerProbe = installPickerProbe();
});

afterEach(() => {
  cleanup();
  pickerProbe.restore();
  resetTagRegistrySnapshot();
  vi.restoreAllMocks();
});

describe("P-140 · 归档面板：三个路径输入都要能点选", () => {
  it("① 备份包（.zip）路径：旁有「选择备份包」按钮，点一下打开文件选择器", () => {
    render(<ArchivePanel client={makeArchiveClient()} baseUrl="http://gw" />);
    expectPickerOpens("archive-import-zip", ARCHIVE_ZIP_PICK_BUTTON_NAME);
  });

  it("② 恢复到这个文件夹：旁有「选择文件夹」按钮，点一下打开目录选择器", () => {
    render(<ArchivePanel client={makeArchiveClient()} baseUrl="http://gw" />);
    expectPickerOpens("archive-import-dest", DIRECTORY_PICK_BUTTON_NAME);
  });

  it("④ 保存备份到：旁有「选择保存位置」按钮，点一下打开保存对话框", () => {
    render(<ArchivePanel client={makeArchiveClient()} baseUrl="http://gw" />);
    expectPickerOpens("archive-export-dest", SAVE_PICK_BUTTON_NAME);
  });

  it("手打路径仍是高级入口：三个输入都还在、改值仍然生效", () => {
    render(<ArchivePanel client={makeArchiveClient()} baseUrl="http://gw" />);
    for (const [testId, value] of [
      ["archive-import-zip", "D:/in/proj.zip"],
      ["archive-import-dest", "D:/out"],
      ["archive-export-dest", "D:/export/proj.zip"],
    ] as const) {
      const input = screen.getByTestId(testId) as HTMLInputElement;
      fireEvent.change(input, { target: { value } });
      expect(input.value).toBe(value);
    }
  });
});

describe("P-140 · 成片台拼接：多行路径要能点选", () => {
  it("⑤ 拼接路径旁有「选择文件」按钮，点一下打开文件选择器", () => {
    render(<MediaEditPanel client={makeMediaEditClient()} />);
    expectPickerOpens("media-edit-concat-paths", FILE_PICK_BUTTON_NAME);
  });

  it("⑤ 手打多行仍是高级入口：textarea 还在、按行内容保留", () => {
    render(<MediaEditPanel client={makeMediaEditClient()} />);
    const textarea = screen.getByTestId("media-edit-concat-paths") as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "media/a.mp4\nmedia/b.mp4" } });
    expect(textarea.value).toBe("media/a.mp4\nmedia/b.mp4");
  });
});

describe("P-140 · ③ 素材导入现役形态：只剩系统文件框", () => {
  // P-162（2026-10-22 用户拍板）已把「从磁盘路径导入」整块入口撤下。这个实例
  // 现在天然满足 P-140；本组作为**回归牙**，防止入口被恢复成手打路径形态。
  it("「选择文件」按钮点一下真的打开文件选择器", () => {
    render(
      <MediaAssetPicker
        kind="image"
        assets={[]}
        busy={false}
        onPick={vi.fn()}
        onUploadFile={vi.fn()}
      />,
    );
    expect(screen.getByText(MEDIA_PICKER_TITLE, { exact: false })).toBeInTheDocument();
    const button = screen.getByRole("button", { name: MEDIA_PICKER_CHOOSE_FILE });
    const before = pickerProbe.openedCount();
    fireEvent.click(button);
    expect(
      pickerProbe.openedCount(),
      `「选择文件」点了没打开选择器：${pickerProbe.describeOpened()}`,
    ).toBeGreaterThan(before);
  });
});

// ── 以下为「纯手打路径」的扩展面（源码逐处实读；不是照班表名字抄）──────

describe("P-140 · 成片台其余四条口：五处路径输入都要能点选", () => {
  it("⑥ 合成音视频·视频路径旁有「选择文件」按钮，点一下打开文件选择器", () => {
    render(<MediaEditPanel client={makeMediaEditClient()} />);
    expectPickerOpens("media-edit-embed-video", FILE_PICK_BUTTON_NAME);
  });

  it("⑦ 合成音视频·音频路径旁有「选择文件」按钮，点一下打开文件选择器", () => {
    render(<MediaEditPanel client={makeMediaEditClient()} />);
    expectPickerOpens("media-edit-embed-audio", FILE_PICK_BUTTON_NAME);
  });

  it("⑧ 唇形同步·视频路径旁有「选择文件」按钮，点一下打开文件选择器", () => {
    render(<MediaEditPanel client={makeMediaEditClient()} />);
    expectPickerOpens("media-edit-lipsync-video", FILE_PICK_BUTTON_NAME);
  });

  it("⑨ 唇形同步·音频路径旁有「选择文件」按钮，点一下打开文件选择器", () => {
    render(<MediaEditPanel client={makeMediaEditClient()} />);
    expectPickerOpens("media-edit-lipsync-audio", FILE_PICK_BUTTON_NAME);
  });

  it("⑩ 转写文本·音频路径旁有「选择文件」按钮，点一下打开文件选择器", () => {
    render(<MediaEditPanel client={makeMediaEditClient()} />);
    expectPickerOpens("media-edit-asr-audio", FILE_PICK_BUTTON_NAME);
  });
});

describe("P-140 · 语音面板：三处路径输入都要能点选", () => {
  async function renderVoicePanel(): Promise<void> {
    render(<VoicePanel client={makeVoiceClient()} baseUrl="http://gw" />);
    // 等库加载落定（空库），避免用例结束时才回来的 setState 造成 act 噪声。
    await screen.findByTestId("voice-empty");
  }

  it("⑪ 人声去噪·音频路径旁有「选择文件」按钮，点一下打开文件选择器", async () => {
    await renderVoicePanel();
    expectPickerOpens("voice-isolate-path", FILE_PICK_BUTTON_NAME);
  });

  it("⑫ 音色克隆·样本音频路径旁有「选择文件」按钮，点一下打开文件选择器", async () => {
    await renderVoicePanel();
    expectPickerOpens("voice-clone-audio", FILE_PICK_BUTTON_NAME);
  });

  it("⑬ 音色克隆·提示音频路径旁有「选择文件」按钮，点一下打开文件选择器", async () => {
    await renderVoicePanel();
    expectPickerOpens("voice-clone-prompt-audio", FILE_PICK_BUTTON_NAME);
  });
});

describe("P-140 · 资产中心：两处路径输入都要能点选", () => {
  it("⑭ 附件·工作区相对路径旁有「选择文件」按钮，点一下打开文件选择器", () => {
    render(
      <EntityAttachmentsEditor
        client={makeAssetCenterClient()}
        entity={makeEntity()}
        onChanged={() => {}}
        onFailed={() => {}}
      />,
    );
    expectPickerOpensFor(
      inputByActionUiId(ENTITY_ATTACHMENTS_PATH_UI_ID),
      ENTITY_ATTACHMENTS_PATH_UI_ID,
      FILE_PICK_BUTTON_NAME,
    );
  });

  it("⑮ 加入创作页·工作区绝对路径旁有「选择文件夹」按钮，点一下打开目录选择器", () => {
    render(
      <MaterializeDialog
        open
        client={makeAssetCenterClient()}
        entityId="e1"
        onClose={() => {}}
        onDone={() => {}}
        onFailed={() => {}}
      />,
    );
    expectPickerOpensFor(
      inputByActionUiId(ENTITY_MATERIALIZE_PATH_UI_ID),
      ENTITY_MATERIALIZE_PATH_UI_ID,
      DIRECTORY_PICK_BUTTON_NAME,
    );
  });
});

describe("P-140 · 资产面缺件：手动定位的新路径要能点选", () => {
  it("⑯ 缺件·新路径旁有「选择文件」按钮，点一下打开文件选择器", async () => {
    render(<AssetSurfacePanel client={makeAssetSurfaceClient()} />);
    const row = await screen.findByTestId("asset-surface-row");
    fireEvent.click(row);
    const input = await screen.findByTestId("asset-surface-missing-new-path");
    expectPickerOpensFor(input, "asset-surface-missing-new-path", FILE_PICK_BUTTON_NAME);
  });
});

describe("P-140 · 项目资产锚定：绝对路径要能点选", () => {
  it("⑰ 锚定·文件绝对路径旁有「选择文件」按钮，点一下打开文件选择器", () => {
    render(<ProjectAssetsPanel client={makeProjectAssetsClient()} />);
    const input = screen.getByLabelText(PROJECT_ASSETS_ANCHOR_PATH_LABEL);
    expectPickerOpensFor(input, "project-assets-anchor-path", FILE_PICK_BUTTON_NAME);
  });
});
