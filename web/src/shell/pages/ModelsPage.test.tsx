/** 模型台页（P-307 两页签 + 0.3.7 恢复云端第三页签）的行为契约。
 *
 * ## 沿革（为什么是这三个页签、为什么不是借壳还阳）
 *
 * - 2026-10-23（P-140b 用户拍板）：「模型目录」页签移除——当时判「云端模型清单与
 *   模型包功能重叠、当前不适用」。同日「音色」迁入素材库 ⇒ 页签壳整体退役。
 * - **2026-10-27 用户重新拍板（P-307）**：模型台**恢复两页签**——「模型包」（产品给你的：
 *   下载/安装）／「模型目录」（你自己已有的：只指路，不下载不安装）。**这是用户推翻
 *   10-23 的退役决定，不是借壳还阳**；旧判据（"本页没有页签"）随之作废。
 *   **音色仍留素材库，不随本项回迁。**
 * - **2026-11-05 第一批收口（用户已拍）**：「云端模型配置」第三页签（P-412 lane 2）
 *   退 0.4——本页一度回到两个页签；`cloudModels/*` 源码保留，不是删除。
 * - **2026-11-07（用户改拍 · 0.3.7）**：恢复第三页签「云端模型配置」——把已在库的
 *   界面入口挂回本页；面板自身逻辑与桌面凭据桥未改，故本件只在页面层钉挂载关系，
 *   面板自己的控件/文案归 `cloudModels/CloudModelConfigPanel.test.tsx`。
 *
 * ## 所以本件现在钉的是
 *
 * ① 页头「模型台」；
 * ② **恰好三个页签**：模型包／模型目录／云端模型配置（顺序＝供货 → 寻址 → 凭据）；
 *    **无「音色」**（音色仍留素材库）；
 * ③ 默认停在「模型包」——模型包面板直接挂在页签内容里，**不等点**；
 * ④ 点页签 → 对应面板挂上、前一个面板**换掉（不是叠）**；
 * ⑤ 注入的两个 client 各自原样传给对应面板；
 * ⑥ 面板外那层是 **flex 列**（面板自己的 `flex-1／overflow-y-auto` 全靠它才生效）；
 * ⑦ 云端页签点开 ⇒ 云端面板挂载；切走 ⇒ 换掉（不是叠、不是常挂）。
 *
 * ★ 本件**证不了**的：布局外观、面板铺不铺得开、滚动区好不好使——jsdom 不做布局。
 *   真机判据＝滚的必须是面板自己那层：面板盒＝内容槽高、`clientH < scrollH` 且推到
 *   max 能到 `scrollHeight − clientHeight`、末节滚到底看得见。
 *
 * 面板一律打桩：本件测的是**页**（谁在哪儿、什么时候挂）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import type { ModelDirectoryClient } from "../../modelPacks/modelDirectoryApi";
import { MODEL_DIRECTORY_TAB_LABEL } from "../../modelPacks/modelDirectoryConstants";
import { MODEL_PACK_ENTRY_LABEL } from "../../modelPacks/modelPackConstants";
import type { ModelPackClient } from "../../modelPacks/modelPackApi";
import {
  CLOUD_MODELS_TAB_ID,
  CLOUD_MODELS_TAB_LABEL,
} from "../../cloudModels/cloudModelConstants";
import {
  MODELS_DIRECTORIES_TAB_ID,
  MODELS_PACKS_TAB_ID,
  MODELS_PAGE_TABS,
  ModelsPage,
  type ModelsPageClients,
} from "./ModelsPage";

const captured = vi.hoisted(() => ({
  modelPacksClient: undefined as unknown,
  modelDirectoriesClient: undefined as unknown,
}));

vi.mock("../../modelPacks/ModelPackPanel", () => ({
  ModelPackPanel: (props: { client: unknown }) => {
    captured.modelPacksClient = props.client;
    return <div data-testid="panel-model-packs" />;
  },
}));

vi.mock("../../modelPacks/ModelDirectoryPanel", () => ({
  ModelDirectoryPanel: (props: { client: unknown }) => {
    captured.modelDirectoriesClient = props.client;
    return <div data-testid="panel-model-directories" />;
  },
}));

// 云端面板同样打桩：本件测的是**页**（第三页签该在什么时候挂它），面板自己的
// 控件与文案（含无桌面桥时的「仅桌面端可用」）归 `cloudModels/CloudModelConfigPanel.test.tsx`。
vi.mock("../../cloudModels/CloudModelConfigPanel", () => ({
  CloudModelConfigPanel: () => <div data-testid="panel-cloud-models" />,
}));

afterEach(() => {
  cleanup();
  captured.modelPacksClient = undefined;
  captured.modelDirectoriesClient = undefined;
  vi.restoreAllMocks();
});

/** 切页签必须走 `mouseDown`：Radix 的 `TabsTrigger` 在 mousedown 上换值
 *  （同 `AssetsPage.test.tsx` 的 helper；只发 click 不切）。 */
function switchTab(label: string): void {
  fireEvent.mouseDown(screen.getByRole("tab", { name: label }));
}

describe("ModelsPage", () => {
  it("页头写着「模型台」", () => {
    render(<ModelsPage />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("模型台");
  });

  it("★ 恰好三个页签：模型包／模型目录／云端模型配置（顺序＝供货→寻址→凭据）；无音色", () => {
    render(<ModelsPage />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      MODEL_PACK_ENTRY_LABEL,
      MODEL_DIRECTORY_TAB_LABEL,
      CLOUD_MODELS_TAB_LABEL,
    ]);
    expect(screen.getAllByRole("tablist")).toHaveLength(1);
    expect(screen.getByRole("tablist").getAttribute("aria-label")).toBe("模型台分区");
    // 音色仍留素材库（2026-10-23 用户拍板），不随 P-307 回迁 ⇒ 本页不许有音色页签。
    expect(screen.queryByRole("tab", { name: "音色" })).toBeNull();
    // 页签表本身也恰好这三条（防止页签表加了第四条、渲染却没跟上）。
    expect(MODELS_PAGE_TABS.map((tab) => tab.id)).toEqual([
      MODELS_PACKS_TAB_ID,
      MODELS_DIRECTORIES_TAB_ID,
      CLOUD_MODELS_TAB_ID,
    ]);
  });

  it("★ 默认停在「模型包」：面板直接挂着，不等点页签", () => {
    render(<ModelsPage />);
    const packTab = screen.getByRole("tab", { name: MODEL_PACK_ENTRY_LABEL });
    const directoryTab = screen.getByRole("tab", { name: MODEL_DIRECTORY_TAB_LABEL });
    const cloudTab = screen.getByRole("tab", { name: CLOUD_MODELS_TAB_LABEL });
    expect(packTab).toHaveAttribute("data-state", "active");
    expect(packTab).toHaveAttribute("aria-selected", "true");
    expect(directoryTab).toHaveAttribute("aria-selected", "false");
    expect(cloudTab).toHaveAttribute("aria-selected", "false");
    expect(screen.getByTestId("panel-model-packs")).toBeInTheDocument();
    expect(screen.queryByTestId("panel-model-directories")).toBeNull();
    expect(screen.queryByTestId("panel-cloud-models")).toBeNull();
  });

  it("★ 切到「模型目录」：目录面板挂上、模型包面板换掉（不是叠）", () => {
    render(<ModelsPage />);
    switchTab(MODEL_DIRECTORY_TAB_LABEL);
    expect(screen.getByTestId("panel-model-directories")).toBeInTheDocument();
    expect(screen.queryByTestId("panel-model-packs")).toBeNull();
    expect(screen.getByRole("tab", { name: MODEL_PACK_ENTRY_LABEL })).toHaveAttribute(
      "aria-selected",
      "false",
    );
    expect(screen.getByRole("tab", { name: MODEL_DIRECTORY_TAB_LABEL })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    // 切回来也成立（两个方向都试，防「只能去不能回」）。
    switchTab(MODEL_PACK_ENTRY_LABEL);
    expect(screen.getByRole("tab", { name: MODEL_PACK_ENTRY_LABEL })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("tab", { name: MODEL_DIRECTORY_TAB_LABEL })).toHaveAttribute(
      "aria-selected",
      "false",
    );
    expect(screen.getByTestId("panel-model-packs")).toBeInTheDocument();
    expect(screen.queryByTestId("panel-model-directories")).toBeNull();
  });

  it("★ 键盘可达：聚焦页签后 ArrowRight／ArrowLeft 切页并带走焦点", async () => {
    // Radix Tabs 的方向键是「自动激活」：焦点到哪一页签，哪一页签就选中。
    // ★ Radix 的 RovingFocusGroup 用 `setTimeout(() => focusFirst(...))` 挪焦点，
    //   所以断言必须等这一拍（`waitFor`），不能同步读 aria-selected。
    //   这里钉键盘契约；真机布局/滚动归 2c。
    render(<ModelsPage />);
    const packTab = screen.getByRole("tab", { name: MODEL_PACK_ENTRY_LABEL });
    packTab.focus();
    expect(document.activeElement).toBe(packTab);

    const directoryTab = screen.getByRole("tab", { name: MODEL_DIRECTORY_TAB_LABEL });
    fireEvent.keyDown(packTab, { key: "ArrowRight" });
    await waitFor(() => {
      expect(directoryTab).toHaveAttribute("aria-selected", "true");
      expect(document.activeElement).toBe(directoryTab);
    });
    expect(screen.getByTestId("panel-model-directories")).toBeInTheDocument();

    const cloudTab = screen.getByRole("tab", { name: CLOUD_MODELS_TAB_LABEL });
    fireEvent.keyDown(directoryTab, { key: "ArrowRight" });
    await waitFor(() => {
      expect(cloudTab).toHaveAttribute("aria-selected", "true");
      expect(document.activeElement).toBe(cloudTab);
    });
    expect(screen.getByTestId("panel-cloud-models")).toBeInTheDocument();

    // 反方向也成立（防「只能去不能回」）。
    fireEvent.keyDown(cloudTab, { key: "ArrowLeft" });
    await waitFor(() => {
      expect(directoryTab).toHaveAttribute("aria-selected", "true");
      expect(document.activeElement).toBe(directoryTab);
    });
  });

  it("★ 切到「云端模型配置」：云端面板挂上、前一个面板换掉（不是叠）", () => {
    // 2026-11-07 用户改拍 · 0.3.7：第三页签恢复。这里钉页面层的挂载关系；
    // 面板自己的控件/文案（含无桌面桥时的「仅桌面端可用」）归面板测试件。
    render(<ModelsPage />);

    switchTab(CLOUD_MODELS_TAB_LABEL);
    expect(screen.getByTestId("panel-cloud-models")).toBeInTheDocument();
    expect(screen.queryByTestId("panel-model-packs")).toBeNull();
    expect(screen.queryByTestId("panel-model-directories")).toBeNull();
    expect(screen.getByRole("tab", { name: CLOUD_MODELS_TAB_LABEL })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("tab", { name: MODEL_PACK_ENTRY_LABEL })).toHaveAttribute(
      "aria-selected",
      "false",
    );

    // 切走：云端面板换掉（不是留在 DOM 里常挂），目录面板接上。
    switchTab(MODEL_DIRECTORY_TAB_LABEL);
    expect(screen.queryByTestId("panel-cloud-models")).toBeNull();
    expect(screen.getByTestId("panel-model-directories")).toBeInTheDocument();
  });

  it("★ 注入的两个 client 各自原样传给对应面板", () => {
    const clients = {
      modelPacks: {} as ModelPackClient,
      modelDirectories: {} as ModelDirectoryClient,
    } satisfies ModelsPageClients;
    render(<ModelsPage clients={clients} />);
    expect(captured.modelPacksClient).toBe(clients.modelPacks);
    switchTab(MODEL_DIRECTORY_TAB_LABEL);
    expect(captured.modelDirectoriesClient).toBe(clients.modelDirectories);
  });

  it("★ 面板在页面主体里、不在对话框里", () => {
    render(<ModelsPage />);
    const panel = screen.getByTestId("panel-model-packs");
    expect(panel.closest('[data-shell-page="models"]')).not.toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("★ 面板外那层是 flex 列 —— 面板自己的 `flex-1／overflow-y-auto` 全靠它才生效", () => {
    // 2026-10-12 链A 的真机回归：面板的 `flex-1／overflow-y-auto` 只在 **flex 父级**
    // 里算数；父级是块级盒子时高度落回内容自然高，矮窗下内容被裁且够不着。
    // ★ jsdom 不做布局 —— 这里的牙只能是**结构**的。
    render(<ModelsPage />);
    const panel = screen.getByTestId("panel-model-packs");
    const layer = panel.parentElement;
    expect(layer, "面板外那层内容层不见了").not.toBeNull();
    expect(layer?.classList.contains("flex"), "内容层不是 flex").toBe(true);
    expect(layer?.classList.contains("flex-col"), "内容层不是列方向").toBe(true);
    expect(layer?.classList.contains("h-full"), "内容层没接住内容槽的高度").toBe(true);
    expect(layer?.classList.contains("min-h-0"), "内容层缺 min-h-0，面板压不下来").toBe(true);
    expect(
      layer?.closest('[data-shell-page="models"]'),
      "内容层没挂在本页页壳里",
    ).not.toBeNull();
  });

  it("★ 页签条与面板同处一条可读宽度列（1440 上不横铺满屏）", () => {
    // 2026-10-27 五件套返工：内容槽约 1192px 时路径行与说明句横铺满屏、行内动作被甩到
    // 1200px 之外。修法＝在页签壳里加 `mx-auto w-full max-w-4xl` 的内容列。jsdom 不做
    // 布局 ⇒ 这里只钉**结构**（列在、上限在、页签条与面板都在列里、高度链没断）。
    render(<ModelsPage />);
    const column = screen.getByTestId("models-content-column");
    expect(column.classList.contains("mx-auto"), "内容列没有居中").toBe(true);
    expect(column.classList.contains("w-full"), "内容列没接满可用宽").toBe(true);
    expect(column.classList.contains("max-w-4xl"), "内容列的宽度上限被拿掉了").toBe(true);
    expect(column.contains(screen.getByRole("tablist")), "页签条不在内容列里").toBe(true);
    expect(
      column.contains(screen.getByTestId("panel-model-packs")),
      "面板不在内容列里",
    ).toBe(true);
    // 高度链：新列必须仍是 flex 列且 min-h-0，面板的 flex-1 才有界。
    expect(column.classList.contains("flex"), "内容列不是 flex").toBe(true);
    expect(column.classList.contains("flex-col"), "内容列不是列方向").toBe(true);
    expect(column.classList.contains("min-h-0"), "内容列缺 min-h-0，面板压不下来").toBe(true);
    expect(column.classList.contains("flex-1"), "内容列没接住内容槽高度").toBe(true);
  });

  it("★ 非活动页签内容必须显式藏掉（没有 preflight，`hidden` 属性会被 flex 盖掉）", () => {
    // 2026-10-27 真机逮出来的布局回归：本仓跳过 preflight ⇒ UA 的 `[hidden]` 被 `flex`
    // 盖掉，Radix 留在 DOM 里的非活动内容空壳仍 `flex-1` 分走一半高度（实测两页签各
    // 366px，活动面板被推到底部）。修法＝`data-[state=inactive]:hidden`。
    // jsdom 不做布局 ⇒ 这里只能钉**结构**：那颗类必须在（去掉它真机当场复现空白）。
    render(<ModelsPage />);
    const active = document.querySelector(
      '[data-slot="tabs-content"][data-state="active"]',
    );
    expect(active, "活动页签内容不见了").not.toBeNull();
    expect(
      active?.classList.contains("data-[state=inactive]:hidden"),
      "非活动页签的隐藏类被拿掉了：真机上非活动空壳会重新占高度",
    ).toBe(true);
  });

  it("页签 id 是稳定常量（不靠下标/文案寻址）", () => {
    expect(MODELS_PACKS_TAB_ID).toBe("model-packs");
    expect(MODELS_DIRECTORIES_TAB_ID).toBe("model-directories");
    // 云端那枚常量住 `cloudModelConstants`（面板与桌面桥的单一事实来源）；
    // 本页页签表必须按同一枚 id 挂它，不能另造字符串。
    expect(CLOUD_MODELS_TAB_ID).toBe("cloud-models");
    expect(MODELS_PAGE_TABS.map((tab) => tab.id)).toContain(CLOUD_MODELS_TAB_ID);
    render(<ModelsPage />);
    expect(screen.getByRole("tab", { name: MODEL_PACK_ENTRY_LABEL })).toHaveAttribute(
      "data-state",
      "active",
    );
    switchTab(MODEL_DIRECTORY_TAB_LABEL);
    expect(screen.getByRole("tab", { name: MODEL_DIRECTORY_TAB_LABEL })).toHaveAttribute(
      "data-state",
      "active",
    );
    switchTab(CLOUD_MODELS_TAB_LABEL);
    expect(screen.getByRole("tab", { name: CLOUD_MODELS_TAB_LABEL })).toHaveAttribute(
      "data-state",
      "active",
    );
  });
});
