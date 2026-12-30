/** 模型台 —— 只管「模型」；素材资产不在这页。
 *
 * ## 这一页装什么（0.3.7 恢复第三页签）
 *
 * **三页签**：
 *
 * | 页签 | 回答什么 | 面板 |
 * |---|---|---|
 * | **模型包** | 产品给你的（缺什么补什么：下载/安装） | `modelPacks/ModelPackPanel.tsx` |
 * | **模型目录** | 你自己已有的（只指路，不下载不安装） | `modelPacks/ModelDirectoryPanel.tsx` |
 * | **云端模型配置** | 云端 provider／MiniMax 凭据（桌面保险箱保存） | `cloudModels/CloudModelConfigPanel.tsx` |
 *
 * 前两词之别是确认过的口径（问题总表 P-307）：
 * **模型包＝产品给你的；模型目录＝你自己已有的** ⇒ 二者互补，不是重复功能。
 * 「云端模型配置」（P-412）早先退到 0.4；**0.3.7
 * 恢复**——面板、常量、桌面凭据桥与 preload 都已在库，缺的只是本页页签表
 * 这一跳。浏览器预览没有桌面桥时，面板自己显示「仅桌面端可用」，不白屏、不假装能存。
 *
 * ## 沿革（页签为什么加回来）
 *
 * - 模型包从偏好页移入本页（R5 的小节搬成页面主体）。
 * - P-140b：移除「模型目录」页签——当时判「云端模型清单与模型包
 *   功能重叠、当前不适用」；同日「音色」迁入素材库 ⇒ 页签壳整体退役。
 * - **P-307（重新定案）**：模型台**恢复两页签**——但「模型目录」的语义
 *   已经换了：今天是**本机模型目录寻址**（我已有的模型在哪），不是当年那份云端模型名册。
 *   ⇒ **10-23 的退役决定被推翻，不是借壳还阳**；P-140b 的旧判据（"本页没有页签"）
 *   随之作废。**音色仍留素材库，不随本项回迁。**
 * - **P-307 收口（已定）**：P-412 lane 2 加进来的第三页签
 *   「云端模型配置」**退 0.4** ⇒ 本页一度回到两页签；云端面板源码保留（`cloudModels/*`）。
 * - **0.3.7 调整**：恢复第三页签「云端模型配置」。这次不是新做面板，
 *   而是把**已经在库的界面入口**挂回页签表（P-412 的 Lane 1 桌面凭据保险箱从未撤）。
 *
 * ## 内容层为什么仍是 flex 列
 *
 * 模型包与模型目录两个面板根都是 `flex h-full min-h-0 flex-col`，内部滚动区靠 `flex-1`
 * 拿高度；云端面板根是 `flex min-h-0 flex-1 flex-col overflow-y-auto`（滚动的是它自己）。
 * `ShellPageFrame` 的内容槽已经是 `flex min-h-0 flex-1 flex-col`；页签内容层再给
 * `flex min-h-0 flex-1 flex-col`，面板外再包一层同形的 `h-full min-h-0` div——
 * 保持"面板的 `h-full` 有确定高度"这一条真机布局前提。早先的教训是：
 * 块级父级里 `flex-1` 不生效，面板自己的 `overflow-y-auto` 永远不触发，矮窗下内容
 * 被外层裁掉。这一条 jsdom 与 tsc 都看不见，真布局归真机复量。
 *
 * ## 内容列有可读宽度上限（P-307 五件套返工）
 *
 * 1440 下内容槽约 1192px：路径行与说明句横铺满屏（一行过百字），行内动作（移除／
 * 添加）被甩到 1200px 之外，扫读与点选都要横跨整屏。故在页签壳里加一层
 * `mx-auto w-full max-w-4xl` 的内容列（896px，Tailwind 宽度档，不新造数值）：
 * 页签条与面板共用同一条左边线，三页签宽度一致；**宽度上限是呈现约束，不改任何
 * 面板行为**。1024 下内容槽约 776px < 896 ⇒ 该列不生效、不留额外留白。
 * 高度链不变：新列仍是 `flex min-h-0 flex-1` 的列，面板的 `flex-1` 照样拿到有界高度。
 *
 * ## 客户端从哪来
 *
 * 生产：基址从 `resolveGatewayBaseUrl()`（网关基址唯一事实源）解析一次，构造两个客户端；
 * 测试：注入假实现（`clients` prop）。
 */

import { useState, type ReactNode } from "react";

import { resolveGatewayBaseUrl } from "../../canvas/constants";
import {
  CLOUD_MODELS_TAB_ID,
  CLOUD_MODELS_TAB_LABEL,
} from "../../cloudModels/cloudModelConstants";
import { CloudModelConfigPanel } from "../../cloudModels/CloudModelConfigPanel";
import { createModelDirectoryClient, type ModelDirectoryClient } from "../../modelPacks/modelDirectoryApi";
import { MODEL_DIRECTORY_TAB_LABEL } from "../../modelPacks/modelDirectoryConstants";
import { ModelDirectoryPanel } from "../../modelPacks/ModelDirectoryPanel";
import { createModelPackClient, type ModelPackClient } from "../../modelPacks/modelPackApi";
import { MODEL_PACK_ENTRY_LABEL } from "../../modelPacks/modelPackConstants";
import { ModelPackPanel } from "../../modelPacks/ModelPackPanel";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { ShellPageFrame } from "./ShellPageFrame";

/** 页签 id＝稳定寻址面（不靠下标/文案）。云端那枚在 `cloudModels/cloudModelConstants`。 */
export const MODELS_PACKS_TAB_ID = "model-packs";
export const MODELS_DIRECTORIES_TAB_ID = "model-directories";

/** 默认落地页签：产品供货在前（缺什么补什么），寻址在后。 */
export const DEFAULT_MODELS_TAB_ID = MODELS_PACKS_TAB_ID;

/** 本页要的客户端（形制同 `AssetsPageClients`）。 */
export interface ModelsPageClients {
  readonly modelPacks: ModelPackClient;
  readonly modelDirectories: ModelDirectoryClient;
}

interface ModelsTab {
  readonly id: string;
  readonly label: string;
  readonly render: (clients: ModelsPageClients) => ReactNode;
}

/** 页签表＝唯一事实来源：顺序、标签、装哪个面板都在这一处。 */
export const MODELS_PAGE_TABS: readonly ModelsTab[] = [
  {
    id: MODELS_PACKS_TAB_ID,
    label: MODEL_PACK_ENTRY_LABEL,
    render: (clients) => <ModelPackPanel client={clients.modelPacks} />,
  },
  {
    id: MODELS_DIRECTORIES_TAB_ID,
    label: MODEL_DIRECTORY_TAB_LABEL,
    render: (clients) => <ModelDirectoryPanel client={clients.modelDirectories} />,
  },
  {
    id: CLOUD_MODELS_TAB_ID,
    label: CLOUD_MODELS_TAB_LABEL,
    // 面板自己走桌面凭据桥（`window.stardustDesktop.credentialBroker`），不取本页的网关客户端。
    render: () => <CloudModelConfigPanel />,
  },
];

/** 生产路径：基址解析一次。 */
function createModelsPageClients(): ModelsPageClients {
  const baseUrl = resolveGatewayBaseUrl();
  return {
    modelPacks: createModelPackClient({ baseUrl }),
    modelDirectories: createModelDirectoryClient({ baseUrl }),
  };
}

export interface ModelsPageProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  readonly clients?: ModelsPageClients;
}

export function ModelsPage({ clients: injected }: ModelsPageProps = {}) {
  const [clients] = useState<ModelsPageClients>(
    () => injected ?? createModelsPageClients(),
  );

  return (
    <ShellPageFrame pageId="models" title="模型台">
      <Tabs
        defaultValue={DEFAULT_MODELS_TAB_ID}
        className="flex min-h-0 flex-1 flex-col"
      >
        {/* 内容列：把页签条与面板收在同一条可读宽度里（Why 见文件头注）。
            ★ 必须保住 `flex min-h-0 flex-1 flex-col`——面板的滚动区靠这条链拿高度。 */}
        <div
          data-testid="models-content-column"
          className="mx-auto flex w-full max-w-4xl min-h-0 flex-1 flex-col gap-2"
        >
          <div className="flex flex-none px-4 pt-3">
            <TabsList aria-label="模型台分区">
              {MODELS_PAGE_TABS.map((tab) => (
                <TabsTrigger key={tab.id} value={tab.id}>
                  {tab.label}
                </TabsTrigger>
              ))}
            </TabsList>
          </div>
          {MODELS_PAGE_TABS.map((tab) => (
            <TabsContent
              key={tab.id}
              value={tab.id}
              // ★ `data-[state=inactive]:hidden` 是**真机逮出来的必需项**（P-307）：
              // 本仓跳过 preflight（`theme.css` 只 import theme ＋ utilities）⇒ UA 的
              // `[hidden] { display: none }` 会被这里的 `flex` 类盖掉，Radix 留在 DOM 里的
              // 非活动内容空壳照样 `flex-1` 分走一半高度——真机核对两页签各 366px，
              // 活动面板被推到底部、上方一大块空白。`data-*` 变体特异度高于 `.flex`，
              // 这条把非活动壳真正藏掉。jsdom 不做布局，牙在 `ModelsPage.test.tsx` 的结构断言。
              className="flex min-h-0 flex-1 flex-col data-[state=inactive]:hidden"
            >
              {/* 内容层＝flex 列（Why 见文件头注）：面板的 flex-1 滚动区靠它拿到有界高度。 */}
              <div className="flex h-full min-h-0 flex-col">{tab.render(clients)}</div>
            </TabsContent>
          ))}
        </div>
      </Tabs>
    </ShellPageFrame>
  );
}
