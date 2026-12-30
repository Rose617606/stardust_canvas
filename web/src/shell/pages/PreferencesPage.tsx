/** 偏好 —— P-310 手测后的正面形态；P-309 记忆节收口。
 *
 * ## 这一页现在装什么（左小节导航＝三节）
 * 1. **外观**：主题亮/暗（真偏好；“自己的主题”）；
 * 2. **环境**：**运行环境＋环境自检合并成一节**（P-310「环境双节重叠」），
 *    版本/关于落在这节底部（P-312：版本是环境事实）；
 * 3. **帮助与支持**：使用说明/更新日志（P-310「聚帮助文档」；诊断包在说明面板内）。
 *
 * ## 撤掉的「记忆」节（P-309）
 *
 * **记忆是 agent 自治数据，agent 自己存、自己查**——依据是
 * 「记忆应是对应 opencode 的记忆吧……这里要搜索干嘛？搜了也不看啊」「都是为 agent 的
 * 服务的东西，**可以让 agent 自己搞**」。⇒ 撤掉的是**人肉管理面**（列表／表单／搜索／
 * 新建／删除），不是记忆能力本身：
 * - **能力在哪**：agent 工具层——MCP 工具 `memory`（`mcp_server` 的 memory 模块，
 *   一个 `action` 收 `list/search/read/write/delete`；后端 `src/server/routers/memory.py`
 *   五条路由未动），由 agent 自己读写；
 * - **为何不搬成只读面**：产品口径是“这件事不该由人做”，摆一个只读面板仍是诱饵
 *   （P-310 撤杂项同一条原则：引擎的归引擎、agent 的归 agent）；
 * - **同批收口的入口**：全局搜索的「记忆」腿与快捷操作「记忆管理」条原本都落到本页这一节
 *   ——留下就是死跳转，已一并撤（见 `search/CanvasSearchOverlay.tsx` 与 `searchStatic.ts`）；
 *   `shell/shellFocusChannel.ts` 的“偏好小节”通道也随之整段删除（与早先删
 *   模型台页签通道同一口径：没有收件方的通道不许留成诱饵）。
 *
 * ## 撤掉的那一节：杂项（三件各有去处，不是“换个地方摆”）
 * - **界面语言**：顶栏「中英」是**唯一入口**；本仓没有 i18n 字符串层，
 *   English 档自标“暂不可用”＝摆设（P-01/P-310）。本页那节删掉，不另留第二处。
 * - **HEIC 预览**：消费点是聊天附件（本仓未建）；“应在选图时自动转”
 *   ——那是使用现场的能力，不是设置项。本页只把它从设置页撤下（自动转另立）。
 * - **网页媒体下载**：原 `misc/MiscPanel.tsx` 头注（已随 P-310 僵尸件清理删除）自证
 *   “渲染端零消费者，唯一调用方＝agent 的 MCP 工具”；它是 agent 的工具，不该拼成
 *   人肉表单（P-306 同族）。
 * - `misc/MiscPanel.tsx` 与它的用例已随 P-310 僵尸件清理删除；`miscConstants.ts` /
 *   `miscApi.ts` 保留——顶栏语言菜单仍在用，直测也保留。
 *
 * ## 为什么“偏好”这个名字站得住（P-310 命名结论）
 * 先前“改名设置”的判断基于“四节没有一节是账号级偏好”。一旦有**主题亮暗**这类
 * 真偏好，名字就站得住 ⇒ 页名保持「偏好」（`shellConstants.ts` 未动）。
 *
 * ## 左小节导航为什么走 `Tabs` 的竖直档（既有口径，未变）
 * `components/ui/tabs.tsx` 的竖档天然落成“左列＋右内容”（根只在横向档 `flex-col`）；
 * 用它＝换档，不新造 nav 件。Ant 规范对“<7 项不建议分组”的张力仍记录在
 * 先前的文件头注与测试头注里（本文件不改形状，只改内容）。
 *
 * ## 客户端从哪来
 * 运行环境/环境自检两件各自从 `resolveGatewayBaseUrl()` 自建（网关基址唯一事实源）⇒
 * 本页把基址解析一次、两处共用。测试注入假实现（`clients` prop）。
 */

import { useState, type ReactNode } from "react";

import { resolveGatewayBaseUrl } from "../../canvas/constants";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { ENVIRONMENT_ENTRY_LABEL } from "../../environment/environmentConstants";
import { createEnvironmentClient, type EnvironmentClient } from "../../environment/environmentApi";
import { createRuntimeClient, type RuntimeClient } from "../../runtime/runtimeApi";
import {
  APPEARANCE_SECTION_LABEL,
  HELP_SECTION_LABEL,
} from "../preferences/preferencesConstants";
import { EnvironmentSection } from "../preferences/EnvironmentSection";
import { PreferencesHelpSection } from "../preferences/PreferencesHelpSection";
import { ThemePreferencePanel } from "../preferences/ThemePreferencePanel";
import { ShellPageFrame } from "./ShellPageFrame";

/** 本页两件各自要的客户端 ＋ 那份共用的网关基址（形制同 `ModelsPageClients`）。 */
export interface PreferencesPageClients {
  /** 环境自检。**可选**：旧注入方（页面测试里那包替身）可能没有这一项——缺省时
   *  用同一个 `baseUrl` 自建（不发往别处）；生产路径恒给（`createPreferencesPageClients`）。 */
  readonly environment?: EnvironmentClient;
  /** 运行环境（安装/启动/停止）。**可选**，口径同上。 */
  readonly runtime?: RuntimeClient;
  /** 两个客户端**同源**（一次解析，多处共用）。 */
  readonly baseUrl: string;
}

/** 本页内部解析后的客户端包：`environment`/`runtime` 一定在。 */
interface ResolvedPreferencesPageClients {
  readonly environment: EnvironmentClient;
  readonly runtime: RuntimeClient;
  readonly baseUrl: string;
}

export type PreferencesSectionId =
  | "appearance"
  | "environment"
  | "help";

interface PreferencesSection {
  readonly id: PreferencesSectionId;
  readonly label: string;
  readonly render: (clients: ResolvedPreferencesPageClients) => ReactNode;
}

/** 小节表＝唯一事实来源：**顺序、标签、装哪个面板都在这一处**。
 *
 * 标签一律引用各件已有的/本文件新定的常量（**本页不新造字串**）。顺序＝
 * 外观 → 环境 → 帮助与支持（记忆节已按 P-309 撤出，见文件头）。
 * 默认落在第一项（外观）——用户点开偏好第一眼就是“自己的主题”。 */
export const PREFERENCES_PAGE_SECTIONS: readonly PreferencesSection[] = [
  {
    id: "appearance",
    label: APPEARANCE_SECTION_LABEL, // 外观
    render: () => <ThemePreferencePanel />,
  },
  {
    id: "environment", // 运行环境＋环境自检合并（P-310）
    label: ENVIRONMENT_ENTRY_LABEL, // 环境
    render: (clients) => (
      <EnvironmentSection runtime={clients.runtime} environment={clients.environment} />
    ),
  },
  {
    id: "help",
    label: HELP_SECTION_LABEL, // 帮助与支持
    render: () => <PreferencesHelpSection />,
  },
];

/** 落地小节＝表里的第一个。（写死字面值而不是 `SECTIONS[0].id`：那样“默认在第一个”
 * 就成了同义反复，表被重排也没人吭声。测试拿它跟表首比对。） */
export const DEFAULT_PREFERENCES_SECTION_ID: PreferencesSectionId = "appearance";

function findPreferencesSection(id: string): PreferencesSection | undefined {
  return PREFERENCES_PAGE_SECTIONS.find((section) => section.id === id);
}

/** 生产路径：基址解析一次，两个客户端同源。 */
function createPreferencesPageClients(): ResolvedPreferencesPageClients {
  const baseUrl = resolveGatewayBaseUrl();
  return {
    environment: createEnvironmentClient({ baseUrl }),
    runtime: createRuntimeClient({ baseUrl }),
    baseUrl,
  };
}

/** 注入包 → 内部解析包。缺 `environment`/`runtime`（旧注入方）时用同一个 `baseUrl`
 * 自建——Why 不抛：本页的注入口是给测试用的，旧替身不该因为多了一个面板就整页崩；
 * 真正的契约由生产工厂 `createPreferencesPageClients()` 保证（它恒给两项）。 */
function resolvePreferencesPageClients(
  injected: PreferencesPageClients | undefined,
): ResolvedPreferencesPageClients {
  const base = injected ?? createPreferencesPageClients();
  return {
    environment: base.environment ?? createEnvironmentClient({ baseUrl: base.baseUrl }),
    runtime: base.runtime ?? createRuntimeClient({ baseUrl: base.baseUrl }),
    baseUrl: base.baseUrl,
  };
}

export interface PreferencesPageProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建两个。 */
  readonly clients?: PreferencesPageClients;
}

export function PreferencesPage({ clients: injected }: PreferencesPageProps = {}) {
  const [clients] = useState<ResolvedPreferencesPageClients>(() =>
    resolvePreferencesPageClients(injected),
  );
  const [activeSectionId, setActiveSectionId] = useState<PreferencesSectionId>(
    DEFAULT_PREFERENCES_SECTION_ID,
  );

  return (
    <ShellPageFrame pageId="preferences" title="偏好">
      {/* 左小节导航 ＋ 右内容：走 `Tabs` 的**竖直档**（竖向＝左列，见文件头注"为什么"）。
          `gap-0` 收掉根那口 `gap-2`——间距归各段自己的留白（与四页横向档同一写法）。 */}
      <Tabs
        orientation="vertical"
        value={activeSectionId}
        // 认不出来的一律不动（口径同 `useHashRoute` 的兜底）：Radix 只会回注册过的值，
        // 但类型上是 string——不靠"它不会"，靠查表。
        onValueChange={(next) => {
          const known = findPreferencesSection(next);
          if (known !== undefined) setActiveSectionId(known.id);
        }}
        className="h-full min-h-0 gap-0"
      >
        {/* 左列：一条 `border-r` 断句；多宽归排版，本文件只钉位序。 */}
        <div className="flex shrink-0 flex-col border-r border-border p-2">
          <TabsList aria-label="偏好小节" variant="line">
            {PREFERENCES_PAGE_SECTIONS.map((section) => (
              <TabsTrigger
                key={section.id}
                value={section.id}
                data-action-ui-id={`preferences-section-${section.id}`}
              >
                {section.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </div>
        {/* 右内容：每段一个 `TabsContent`（只有当前那一段挂载 ⇒ 另一个不发网）。
            ★ **内容层必须是 flex 列**（早先链A 真机复量后回灌；与
            `AssetsPage.tsx`／`ModelsPage.tsx` 同形，五页一套写法）。
            为什么垫这一层：面板根的 `flex-1／min-h-0／overflow-y-auto` 只在 flex 父级
            里算数，而 `TabsContent` 给的是 `flex-1 outline-none`、**没有 `display`**。
            ★ **`flex` 不许写到 `TabsContent` 自己的 className 上**：本仓跳过 Tailwind
            preflight ⇒ 只剩 UA 的 `[hidden]{display:none}`，任何 `display` 工具类都盖得住
            它；而 Radix 非活动 `TabsContent` **盒子不卸载**（`hidden: !present` ＋
            `children: present && children`）⇒ 那个空盒子成了本行 flex 的第二个参与者。
            本页 `Tabs` 是竖直档（根落成 row）⇒ 症状是**半宽**：真机两档 × 两小节都量到
            活动面板 573px，摘掉 `flex` 立刻 1146px（读数见 pkg2pkg5 滚动修复取证（不入本仓））。
            ⇒ 这一层＝把内容槽做成**弹性列**；宽度由块级父级自然给满，高度用 `h-full`
            接住（`TabsContent` 是 `flex-1`，高度确定）。
            ★ jsdom 不做布局 —— 真布局的正确性归**真机复量**；本文件只钉结构。 */}
        {PREFERENCES_PAGE_SECTIONS.map((section) => (
          <TabsContent
            key={section.id}
            value={section.id}
            className="min-h-0 overflow-hidden"
          >
            <div className="flex h-full min-h-0 flex-col">{section.render(clients)}</div>
          </TabsContent>
        ))}
      </Tabs>
    </ShellPageFrame>
  );
}
