/** 资产页（2026-10-30 信息架构重排）的行为契约。
 *
 * ## 用户原话（2026-10-30，带截图）
 *
 * 「资产页 的分类 还是有问题 ，其实资产主要两个管理角度 一个是创作角度的 角色 场景 道具 风格
 * 自定义，一个是项目角度的 文件账本只功能 不是一个大类引用和依赖是线 看资产的关系的，所以
 * 最上面的不要这么多按钮 也不要叫 按类型 按视角 这样的描述」
 *
 * 追加（同日）：「文件账本 也不用单列 放到项目文件中就好」——项目文件=一张列表/表格式的
 * 文件账本，项目资产降为一枚「只看项目资产」筛选；「引用与依赖」不再是顶层入口。
 *
 * ## 钉的事（改坏了会红）
 *
 * ① 顶层**只有两个入口**：创作资产／项目文件；**不出现**「按类型／按视角」与组区头；
 * ② 创作资产＝主体库为默认面，上方一排类型 chips（全部／角色／场景／风格包／道具／音色／自定义；
 *    2026-10-30 最终位次：音色在道具与自定义之间）；
 *    音色是**类型入口**不是第二个大类；面板自带的类型筛选条关掉（不许两排重复按钮）；
 * ③ 项目文件＝**一张列表**（`ProjectFilesView` 自带账本数据与「只看项目资产」筛选），
 *    不再单列「文件账本」入口、也不再单列「项目资产」子页签；
 * ④ 引用与依赖**不占顶层**：创作资产的「关系」钮与项目文件行内「关系」都按需打开
 *    ReferencesPanel 弹层（行内的带资产 id 预填）；
 * ⑤ 旧页签 id 深链全部映射到新结构（搜索面/画布入口的接线契约不断）；
 * ⑥ P-24：到过的面保持挂载（切走只是收起来），没到过的不建面（不发网）；
 * ⑦ 默认落「项目文件」——P-347（2026-10-29）的"开页即见在册生成物"继续成立。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ENTITY_TYPES } from "../../assetCenter/assetCenterConstants";
import { ENTITY_TYPE_LABELS } from "../../assetCenter/entityLibrary";
import { VOICE_ENTRY_LABEL } from "../../voice/voiceConstants";
import {
  ASSETS_PROJECT_ASSETS_TAB_ID,
  ASSETS_VOICES_TAB_ID,
  requestAssetsTab,
} from "../shellFocusChannel";
import {
  ASSETS_RELATIONS_LABEL,
  ASSETS_SECTIONS,
  ASSETS_SECTION_CREATIVE_ID,
  ASSETS_SECTION_PROJECT_ID,
  AssetsPage,
  CREATIVE_ASSET_ALL_ID,
  CREATIVE_ASSET_ALL_LABEL,
  CREATIVE_ASSET_TYPE_ENTRIES,
  DEFAULT_ASSETS_SECTION_ID,
  resolveAssetsLanding,
} from "./AssetsPage";

/** 主体库桩：把"页交给面板的筛选契约"记下来（页级 chips 驱动它，见②）。 */
const capturedLibrary = vi.hoisted(() => ({
  typeFilter: undefined as unknown,
  showTypeFilterRow: undefined as unknown,
}));
vi.mock("../../assetCenter/EntityLibraryPanel", () => ({
  EntityLibraryPanel: (props: { typeFilter?: unknown; showTypeFilterRow?: unknown }) => {
    capturedLibrary.typeFilter = props.typeFilter;
    capturedLibrary.showTypeFilterRow = props.showTypeFilterRow;
    return <div data-testid="panel-library" />;
  },
}));
/** 项目文件视图桩：本件只测"页把哪块放在哪、深链投到什么态"；表格自己的行为由
 *  `ProjectFilesView.test.tsx` 钉。 */
const capturedProjectFiles = vi.hoisted(() => ({
  onlyProjectAssets: undefined as unknown,
  onOnlyProjectAssetsChange: undefined as unknown,
  onOpenRelations: undefined as unknown,
}));
vi.mock("../../assetSurface/ProjectFilesView", () => ({
  ProjectFilesView: (props: {
    onlyProjectAssets: boolean;
    onOnlyProjectAssetsChange: (next: boolean) => void;
    onOpenRelations: (asset: { id: string; name: string }) => void;
  }) => {
    capturedProjectFiles.onlyProjectAssets = props.onlyProjectAssets;
    capturedProjectFiles.onOnlyProjectAssetsChange = props.onOnlyProjectAssetsChange;
    capturedProjectFiles.onOpenRelations = props.onOpenRelations;
    return <div data-testid="panel-project-files" />;
  },
}));
/** 引用面板桩：记下资产 id 预填这一格（行内「关系」要把 id 带进来）。 */
const capturedReferences = vi.hoisted(() => ({
  initialAssetId: undefined as unknown,
}));
vi.mock("../../references/ReferencesPanel", () => ({
  ReferencesPanel: (props: { initialAssetId?: string }) => {
    capturedReferences.initialAssetId = props.initialAssetId;
    return <div data-testid="panel-references" />;
  },
}));
// 音色面板桩把 props 记下来：搬宿主不许把接线搬丢（baseUrl 供试听 URL）。
const capturedVoice = vi.hoisted(() => ({
  voiceClient: undefined as unknown,
  baseUrl: undefined as unknown,
}));
vi.mock("../../voice/VoicePanel", () => ({
  VoicePanel: (props: { client: unknown; baseUrl: unknown }) => {
    capturedVoice.voiceClient = props.client;
    capturedVoice.baseUrl = props.baseUrl;
    return <div data-testid="panel-voices" />;
  },
}));

afterEach(() => {
  cleanup();
  capturedLibrary.typeFilter = undefined;
  capturedLibrary.showTypeFilterRow = undefined;
  capturedProjectFiles.onlyProjectAssets = undefined;
  capturedProjectFiles.onOnlyProjectAssetsChange = undefined;
  capturedProjectFiles.onOpenRelations = undefined;
  capturedReferences.initialAssetId = undefined;
  capturedVoice.voiceClient = undefined;
  capturedVoice.baseUrl = undefined;
});

/** 切顶层入口 —— Radix `TabsTrigger` 在 mousedown 上换值（真人也一样）。 */
function switchSection(label: string): void {
  fireEvent.mouseDown(screen.getByRole("tab", { name: label }));
}

/** 创作资产里的类型 chip（普通 Button，click 即可）。 */
function clickTypeChip(label: string): void {
  fireEvent.click(screen.getByRole("button", { name: label }));
}

/** 某一层面板是否被"收起来"（非活动层：aria-hidden=true 或 hidden 类）。 */
function isLayerHidden(testId: string): boolean {
  const layer = screen.getByTestId(testId);
  return layer.getAttribute("aria-hidden") === "true" || layer.classList.contains("hidden");
}

describe("资产页 · 顶层信息架构（2026-10-30 重排）", () => {
  it("页头是「资产」；说明压到一句（≤64 字）并把创作/项目两个角度说清", () => {
    render(<AssetsPage />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("资产");

    const description = screen.getByRole("heading", { level: 1 }).nextElementSibling;
    expect(description).not.toBeNull();
    const text = description?.textContent ?? "";
    expect(text).toContain("创作资产");
    expect(text).toContain("项目文件");
    expect(text.length, "页头说明要压到一两句，别放长段").toBeLessThanOrEqual(64);
  });

  it("★ 顶层只有两个入口（创作资产／项目文件），没有组区头、没有「按类型／按视角」字样", () => {
    render(<AssetsPage />);
    expect(screen.getAllByRole("tab").map((node) => node.textContent)).toEqual([
      "创作资产",
      "项目文件",
    ]);
    const pageText = document.body.textContent ?? "";
    expect(pageText).not.toContain("按类型");
    expect(pageText).not.toContain("按视角");
  });

  it("顶层入口表＝唯一事实来源（顺序与文案）", () => {
    expect(ASSETS_SECTIONS.map((section) => section.id)).toEqual([
      ASSETS_SECTION_CREATIVE_ID,
      ASSETS_SECTION_PROJECT_ID,
    ]);
    expect(ASSETS_SECTIONS.map((section) => section.label)).toEqual(["创作资产", "项目文件"]);
  });

  it("创作资产的类型入口＝全部／角色／场景／风格包／道具／音色／自定义（音色在道具与自定义之间）", () => {
    // 期望值**手写**（不从实现的 filter 反推）：用户 2026-10-30 最终位次。
    expect(CREATIVE_ASSET_TYPE_ENTRIES.map((entry) => entry.id)).toEqual([
      CREATIVE_ASSET_ALL_ID,
      "character",
      "scene",
      "style_pack",
      "prop",
      ASSETS_VOICES_TAB_ID,
      "custom",
    ]);
    expect(CREATIVE_ASSET_TYPE_ENTRIES.map((entry) => entry.label)).toEqual([
      CREATIVE_ASSET_ALL_LABEL,
      ENTITY_TYPE_LABELS.character,
      ENTITY_TYPE_LABELS.scene,
      ENTITY_TYPE_LABELS.style_pack,
      ENTITY_TYPE_LABELS.prop,
      VOICE_ENTRY_LABEL,
      ENTITY_TYPE_LABELS.custom,
    ]);
  });

  it("★ 默认落「项目文件」：列表开页可见（P-347），创作资产不挂载（不发网）", () => {
    render(<AssetsPage />);
    expect(DEFAULT_ASSETS_SECTION_ID).toBe(ASSETS_SECTION_PROJECT_ID);
    expect(screen.getByRole("tab", { name: "项目文件" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByTestId("panel-project-files")).toBeInTheDocument();
    expect(capturedProjectFiles.onlyProjectAssets).toBe(false);
    expect(screen.queryByTestId("panel-library")).toBeNull();
    expect(screen.queryByTestId("panel-voices")).toBeNull();
  });

  it("★ 切到创作资产：主体库挂载；类型筛选交给页级 chips（面板自带那排关掉，避免两排按钮）", () => {
    render(<AssetsPage />);
    switchSection("创作资产");
    expect(screen.getByTestId("panel-library")).toBeInTheDocument();
    expect(capturedLibrary.typeFilter).toBe(CREATIVE_ASSET_ALL_ID);
    expect(capturedLibrary.showTypeFilterRow).toBe(false);
    // 页级 chips 就是用户点名的五个类型＋全部＋音色（音色在道具与自定义之间）。
    for (const label of [
      CREATIVE_ASSET_ALL_LABEL,
      ...ENTITY_TYPES.map((type) => ENTITY_TYPE_LABELS[type]),
      VOICE_ENTRY_LABEL,
    ]) {
      expect(screen.getByRole("button", { name: label }), label).toBeInTheDocument();
    }
    // ★ 屏上顺序＝表顺序（2026-10-30 最终位次：音色在道具与自定义之间）。
    expect(
      screen
        .getAllByRole("button", {
          name: /^(全部|音色|角色|场景|风格包|道具|自定义)$/,
        })
        .map((node) => node.textContent),
    ).toEqual([
      CREATIVE_ASSET_ALL_LABEL,
      ENTITY_TYPE_LABELS.character,
      ENTITY_TYPE_LABELS.scene,
      ENTITY_TYPE_LABELS.style_pack,
      ENTITY_TYPE_LABELS.prop,
      VOICE_ENTRY_LABEL,
      ENTITY_TYPE_LABELS.custom,
    ]);
  });

  it("★ 五个类型 chips 逐个驱动主体库的 typeFilter；音色 chip 切到 VoicePanel（管理面）", () => {
    render(<AssetsPage />);
    switchSection("创作资产");

    for (const type of ENTITY_TYPES) {
      clickTypeChip(ENTITY_TYPE_LABELS[type]);
      expect(capturedLibrary.typeFilter, type).toBe(type);
      expect(isLayerHidden("assets-creative-library-layer"), type).toBe(false);
      expect(screen.queryByTestId("panel-voices")).toBeNull();
    }

    clickTypeChip(VOICE_ENTRY_LABEL);
    expect(screen.getByTestId("panel-voices")).toBeInTheDocument();
    expect(isLayerHidden("assets-creative-voices-layer")).toBe(false);
    expect(isLayerHidden("assets-creative-library-layer")).toBe(true);
    // 音色接线：client 与 baseUrl 原样传进 VoicePanel（它拼试听 `/files/…` URL）。
    expect(capturedVoice.voiceClient).toBeDefined();
    expect(typeof capturedVoice.baseUrl).toBe("string");
  });

  it("★ P-24：音色去过之后保持挂载；切回「角色」只是收起来，不卸载", () => {
    render(<AssetsPage />);
    switchSection("创作资产");
    clickTypeChip(VOICE_ENTRY_LABEL);
    const voicePanel = screen.getByTestId("panel-voices");

    clickTypeChip(ENTITY_TYPE_LABELS.character);
    expect(screen.getByTestId("panel-voices")).toBe(voicePanel);
    expect(isLayerHidden("assets-creative-voices-layer")).toBe(true);
    expect(isLayerHidden("assets-creative-library-layer")).toBe(false);
  });

  it("★ 切走再切回创作资产：主体库不卸载（P-24），只是整段收起来", () => {
    render(<AssetsPage />);
    switchSection("创作资产");
    const library = screen.getByTestId("panel-library");
    switchSection("项目文件");
    expect(screen.getByTestId("panel-library")).toBe(library);
    const creativeContent = library.closest('[data-slot="tabs-content"]');
    expect(creativeContent?.getAttribute("aria-hidden")).toBe("true");
  });

  it("★ 关系不是顶层入口：创作资产里的「关系」按需打开 ReferencesPanel 弹层（不带资产 id）", async () => {
    render(<AssetsPage />);
    switchSection("创作资产");
    // 未打开时没有弹层、也没有引用面板。
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: ASSETS_RELATIONS_LABEL }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("panel-references")).toBeInTheDocument();
    expect(capturedReferences.initialAssetId).toBeUndefined();
  });

  it("★ 项目文件行内「关系」经页打开同一弹层，并把资产 id 预填进面板", async () => {
    render(<AssetsPage />);
    const openRelations = capturedProjectFiles.onOpenRelations as (asset: {
      id: string;
      name: string;
    }) => void;
    act(() => openRelations({ id: "asset-1", name: "封面.png" }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("panel-references")).toBeInTheDocument();
    expect(capturedReferences.initialAssetId).toBe("asset-1");
  });

  it("★ 面板在页面主体里、不在对话框里（关系面板是唯一按需弹层）", () => {
    render(<AssetsPage />);
    const panel = screen.getByTestId("panel-project-files");
    expect(panel.closest('[data-shell-page="assets"]')).not.toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("资产页 · 旧页签深链映射（搜索面／画布入口契约不断）", () => {
  it("映射表＝唯一事实来源：每个旧 id 都落在新结构的具体一格", () => {
    expect(resolveAssetsLanding("library")).toEqual({
      section: ASSETS_SECTION_CREATIVE_ID,
      creativeType: CREATIVE_ASSET_ALL_ID,
      projectAssetsOpen: false,
      relationsOpen: false,
    });
    expect(resolveAssetsLanding(ASSETS_VOICES_TAB_ID)).toEqual({
      section: ASSETS_SECTION_CREATIVE_ID,
      creativeType: ASSETS_VOICES_TAB_ID,
      projectAssetsOpen: false,
      relationsOpen: false,
    });
    expect(resolveAssetsLanding("references")).toEqual({
      section: ASSETS_SECTION_CREATIVE_ID,
      creativeType: CREATIVE_ASSET_ALL_ID,
      projectAssetsOpen: false,
      relationsOpen: true,
    });
    expect(resolveAssetsLanding(ASSETS_PROJECT_ASSETS_TAB_ID)).toEqual({
      section: ASSETS_SECTION_PROJECT_ID,
      creativeType: CREATIVE_ASSET_ALL_ID,
      projectAssetsOpen: true,
      relationsOpen: false,
    });
    expect(resolveAssetsLanding("surface")).toEqual({
      section: ASSETS_SECTION_PROJECT_ID,
      creativeType: CREATIVE_ASSET_ALL_ID,
      projectAssetsOpen: false,
      relationsOpen: false,
    });
    expect(resolveAssetsLanding("not-a-tab")).toBeNull();
  });

  it("★ 深链「音色」⇒ 创作资产 + 音色 chip + 音色面板（先派发、后挂载也不丢）", async () => {
    requestAssetsTab(ASSETS_VOICES_TAB_ID);
    render(<AssetsPage />);
    await waitFor(() =>
      expect(screen.getByRole("tab", { name: "创作资产" })).toHaveAttribute(
        "aria-selected",
        "true",
      ),
    );
    expect(screen.getByRole("button", { name: VOICE_ENTRY_LABEL })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByTestId("panel-voices")).toBeInTheDocument();
  });

  it("★ 深链「项目资产」⇒ 项目文件 + 「只看项目资产」筛选打开", async () => {
    requestAssetsTab(ASSETS_PROJECT_ASSETS_TAB_ID);
    render(<AssetsPage />);
    await waitFor(() => expect(capturedProjectFiles.onlyProjectAssets).toBe(true));
    expect(screen.getByRole("tab", { name: "项目文件" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByTestId("panel-project-files")).toBeInTheDocument();
  });

  it("★ 深链「文件账本」⇒ 项目文件 + 全量账本（筛选保持关闭）", async () => {
    requestAssetsTab("surface");
    render(<AssetsPage />);
    await waitFor(() =>
      expect(screen.getByRole("tab", { name: "项目文件" })).toHaveAttribute(
        "aria-selected",
        "true",
      ),
    );
    expect(capturedProjectFiles.onlyProjectAssets).toBe(false);
  });

  it("★ 深链「引用与依赖」⇒ 创作资产 + 关系弹层按需打开", async () => {
    requestAssetsTab("references");
    render(<AssetsPage />);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByTestId("panel-references")).toBeInTheDocument();
    // 弹层开着时 Radix 把页面其余部分标成 aria-hidden ⇒ 取隐藏树里的页签。
    expect(
      screen.getByRole("tab", { name: "创作资产", hidden: true }),
    ).toHaveAttribute("aria-selected", "true");
  });

  it("★ 深链「主体库」⇒ 创作资产 + 全部类型", async () => {
    requestAssetsTab("library");
    render(<AssetsPage />);
    await waitFor(() =>
      expect(screen.getByRole("tab", { name: "创作资产" })).toHaveAttribute(
        "aria-selected",
        "true",
      ),
    );
    expect(screen.getByRole("button", { name: CREATIVE_ASSET_ALL_LABEL })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(capturedLibrary.typeFilter).toBe(CREATIVE_ASSET_ALL_ID);
  });

  it("★ 收到不认识的页签名 ⇒ 不切、console.error（外部事件不可信，不许静默）", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(<AssetsPage />);

    requestAssetsTab("not-a-tab");

    await waitFor(() => expect(errorSpy).toHaveBeenCalledTimes(1));
    // 不认识的值不改选中态：默认仍是「项目文件」。
    expect(screen.getByRole("tab", { name: "项目文件" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    errorSpy.mockRestore();
  });
});

describe("资产页 · 布局骨架（Ant 版式参考：Header/Content 分层 + 8pt 节奏）", () => {
  it("两个顶层内容层都是 flex 列、填满剩余高度（面板自己的 flex-1/overflow 全靠它）", () => {
    render(<AssetsPage />);
    for (const label of ["创作资产", "项目文件"]) {
      switchSection(label);
      const panel =
        label === "创作资产"
          ? screen.getByTestId("panel-library")
          : screen.getByTestId("panel-project-files");
      const content = panel.closest('[data-slot="tabs-content"]');
      expect(content, label).not.toBeNull();
      // `TabsContent` 必须直接挂在 `Tabs` 根下（包一层＝截断弹性链）。
      expect(content?.parentElement?.getAttribute("data-slot"), label).toBe("tabs");
      const wrapper = content?.firstElementChild;
      for (const token of ["flex", "flex-col", "h-full", "min-h-0"]) {
        expect(wrapper?.classList.contains(token), `${label}：内容层缺 ${token}`).toBe(true);
      }
      expect(content?.classList.contains("min-h-0"), label).toBe(true);
      expect(content?.classList.contains("overflow-hidden"), label).toBe(true);
    }
  });

  it("顶层切换条只有两项、没有第三个按钮（用户：最上面的不要这么多按钮）", () => {
    render(<AssetsPage />);
    const tablist = screen.getByRole("tablist");
    expect(within(tablist).getAllByRole("tab")).toHaveLength(2);
    expect(within(tablist).queryAllByRole("button")).toHaveLength(0);
  });
});

// ── P-339 · 交互态（hover / active，2026-11-06）──────────────────────────────
//
// 巡检脚本 `audit-interaction-states.mjs` 的判据：
//   `hoverDiff = styleDiffers(baseline, hover)`、`activeDiff = styleDiffers(hover, active)`，
//   只读 computed style。`active:scale-*` 编译成独立的 `scale` 属性，旧巡检的 STYLE_PROPS
//   不读它——本族必须**用背景色差**咬住两档，不靠缩放。
// 这里按**完整 class token** 钉住两档都存在且彼此不同（子串会互相冒充：
// `hover:bg-ink-block/90` 不属于静态类 `bg-ink-block`）。
// 红证：修前选中档 `hover:bg-ink-block` 与静态同值、active 被 ghost 同值墨黑盖住 ⇒ 下面当场红。

/** 元素上的完整 class token 集合（按空白切，空串剔掉）。 */
function classTokenSet(element: HTMLElement): Set<string> {
  return new Set(
    (element.getAttribute("class") ?? "").split(/\s+/).filter((token) => token !== ""),
  );
}

/** 取某伪态下 `bg-*` 的完整 token（`hover:bg-ink-block/90` 原样返回）；没有 ⇒ null。 */
function pseudoBackgroundToken(tokens: Set<string>, state: "hover" | "active"): string | null {
  const prefix = `${state}:bg-`;
  const matched = [...tokens].filter((token) => token.startsWith(prefix));
  return matched.length > 0 ? matched[matched.length - 1] : null;
}

/** 按埋点锚取一个元素（类型 chip 的稳定锚）。取不到当场红。 */
function uiAnchor(id: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-action-ui-id="${id}"]`);
  if (element === null) throw new Error(`找不到锚 ${id}`);
  return element;
}

describe("P-339 · 交互态（hover / active）", () => {
  it("类型 chip 选中档（全部）：hover /90、active /80，两档不同且不再与静态同值", () => {
    render(<AssetsPage />);
    switchSection("创作资产");

    const allChip = uiAnchor("assets-creative-type-all");
    expect(allChip.getAttribute("aria-pressed")).toBe("true");
    const tokens = classTokenSet(allChip);
    expect(tokens.has("bg-ink-block")).toBe(true); // 选中仍是黑块
    expect(tokens.has("text-ink-block-foreground")).toBe(true); // 字仍反白
    const hoverBackground = pseudoBackgroundToken(tokens, "hover");
    const activeBackground = pseudoBackgroundToken(tokens, "active");
    expect(hoverBackground).toBe("hover:bg-ink-block/90");
    expect(activeBackground).toBe("active:bg-ink-block/80");
    expect(activeBackground).not.toBe(hoverBackground);
    // 旧守卫（与静态同值）不许回流——它正是巡检判「缺 hover / 缺 active」的那一条。
    expect(tokens.has("hover:bg-ink-block")).toBe(false);
    // ghost 档的 active 也是同值墨黑：必须被 /80 合并掉，否则按下仍与静止同色。
    expect(tokens.has("active:bg-ink-block")).toBe(false);
  });
});
