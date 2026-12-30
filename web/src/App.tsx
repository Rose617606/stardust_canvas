/** 应用壳 —— 最小可用：一个标题栏 + 画布。设置页 / 技能面板 / 云网关页面
 * 全部划掉（调研记录第五节：它们不挡"看 / 拖 / 存"）。 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { Search } from "lucide-react";

import { Button } from "./components/ui/button";
import { CanvasClient } from "./api/canvasClient";
// P-131：媒体 URL 的工作区缓存标记。身份来自 `GET /api/workspace`（路由与客户端都在
// 文件族里，`files/filesApi.ts` 的 `getWorkspace`）——不另造第二条取法。
import { createFilesClient } from "./files/filesApi";
import { syncWorkspaceCacheTag } from "./api/workspaceTag";
import { CanvasView } from "./canvas/CanvasView";
// 应用外壳：侧边栏（三组八页）＋ 内容区。
// ★ 不引路由库——八页用 hash 够用，且产品最终跑在 Electron 的 `file://` 下，
//   `history` 那条路在那儿刷新即 404（理由见 `shell/useHashRoute.ts` 头注）。
// ★ 顶栏剩三钮：搜索／支持／中英（＋一条分隔线，在搜索与那两样之间）。
//   「随时可回退」仍然成立——把下面那个 `<AppShell>` 换回裸 `<CanvasView>` 即回到没有外壳的样子。
import { AppShell } from "./shell/AppShell";
// 品牌图形（logo 换新）：顶栏左端的 mark，几何与 favicon／桌面图标同源。
import { BrandMark } from "./shell/BrandMark";
// 品牌名/宣传语（品牌定稿）：用户可见品牌名 Stardust；内部标识统一 stardust 前缀。
import { BRAND_HEADLINE, BRAND_NAME } from "./shell/brandConstants";
import { NodeRegistry } from "./canvas/NodeRegistry";
// P-270：侧栏「当前项目」那一格的数据口（`GET /api/projects`，与项目页同一个客户端）。
import { createProjectsClient } from "./projects/projectsApi";
import { registerDefaultNodes } from "./nodes/registerDefaultNodes";
import { resolveGatewayBaseUrl } from "./canvas/constants";
import { createTextNodeViaApi, type CreateTextNodeFn } from "./canvas/createTextNodeApi";
import { createGenerationTaskClient } from "./canvas/generationTaskApi";
import { requestGlobalSearch } from "./search/useGlobalSearchTrigger";
// ★ 标签管理器的 import 已撤——它收进了画布底部中央的**画布小工具浮钮**
// （`canvas/CanvasToolDock.tsx`，那一件里重挂的面板＋它接管的挂载副作用，
// 理由与选择逐条写在那件头注里）。顶栏这一层不再认识它。
// 顶栏「实用工具」两样——支持／中英，分别由 TopbarSupportMenu /
// TopbarLanguageMenu 落地；帮助入口在「支持」→「使用说明」。
// 依据＝Ant「实用工具」（`research-navigation.zh-CN.md:152` 点名 网站帮助/客服/语言切换/登录
// 工具；`:170`「不要将页面内的操作放到实用工具中」）。
import { TopbarSupportMenu } from "./shell/TopbarSupportMenu";
import { TopbarLanguageMenu } from "./shell/TopbarLanguageMenu";
// ★ 原挂顶栏的 15 个入口件已撤（依据＝Ant 规范「实用工具」
// 那节末句「**不要将页面内的操作放到实用工具中**」，`research-navigation.zh-CN.md:170`；
// 且这 15 件的面板**七页**里本来就各挂着一份（核对：第 8 页「工作台」
// 挂 0 个面板——它就是画布本体），见下面 JSX 处那条注。
// 形态取舍记录仍留在各面板头注里（本文件不留副本）。
// ★ 这一条**必须留着**——它不是入口，是画布重建事件（工作流库「使用」成功后派发）。
import { CANVAS_RELOAD_EVENT_NAME } from "./comfyui/comfyuiLibraryConstants";
// ★ 文本版本的临时顶栏入口已撤（`TextVersionEntry` 的 import 与
// 挂载点整段删）——版本面接进了**全屏文本编辑器的工具条**
// （`editor/TextFullscreen.tsx`：撤销/重做 │ 历史版本▾ 保存版本）。
// 该件连同用例已删除（无生产挂载者）；文档级管理面只剩
// `TextVersionPanel` 裸件（仍无挂载者，头注已更正）。
// ★ 原挂顶栏的这 15 件：`MemoryEntry`／`ReferencesEntry`／`ProjectAssetsEntry`／
// `ArchiveEntry`／`VoiceEntry`／`MiscEntry`／`AssetSurfaceEntry`／`MediaEditEntry`／
// `ProjectsEntry`／`AssetCenterEntry`／`GenerationOpsEntry`／`ModelCatalogEntry`／
// `ComfyUiLibraryEntry`／`ComfyUiRunConsoleEntry`／`SkillsEntry`——除 `ReferencesEntry`
// 外已全删（件＋用例；判据＝零生产挂载者）；`ReferencesEntry` 未删的原因（常量
// `REFERENCES_ENTRY_LABEL` 仍被 `shell/pages/AssetsPage.tsx` 的 `ASSETS_RELATIONS_DIALOG_TITLE`
// 消费）注在它自己的头注里。

// 写者栅栏的两根身份值（x-stardust-workspace-instance / generation）。
// ★ 这里只留**入口**：值是可选的（缺省 undefined = 不带这两个头，后端
// 未配环境变量时栅栏整体不生效）。"开栅栏"还缺一整条链——值从哪生成、
// 怎么传到渲染端、与后端环境变量同批改——记录在说明（协调方核出，勿再踩）。
const WORKSPACE_INSTANCE = import.meta.env.VITE_CANVAS_WORKSPACE_INSTANCE || undefined;
const WORKSPACE_GENERATION = import.meta.env.VITE_CANVAS_WORKSPACE_GENERATION || undefined;

// 网关基址：显式配置走绝对 URL（生产反代场景）；缺省走同源 /canvas-api 代理
// （vite dev 与 vite preview 的 server.proxy / preview.proxy）。
const GATEWAY_BASE_URL = resolveGatewayBaseUrl();

export default function App() {
  // 注册表与客户端在挂载期建一次（画布生命周期的两个根对象）。
  const [registry] = useState(() => registerDefaultNodes(new NodeRegistry()));
  const client = useMemo(
    () =>
      new CanvasClient({
        baseUrl: GATEWAY_BASE_URL,
        workspaceInstance: WORKSPACE_INSTANCE,
        workspaceGeneration: WORKSPACE_GENERATION,
      }),
    [],
  );
  // 重新加载 = 重建画布组件（CanvasView 挂载即 load）。
  const [reloadKey, setReloadKey] = useState(0);
  // 工作流库面板「使用」成功后派 `CANVAS_RELOAD_EVENT_NAME`（B7）——本仓是单体壳，
  // 等价动作＝重建画布（新节点靠重读上屏；派发处见 navigateWithWorkflow）。
  // 只加这一条收听，别的不动。
  useEffect(() => {
    const reloadCanvas = () => setReloadKey((key) => key + 1);
    window.addEventListener(CANVAS_RELOAD_EVENT_NAME, reloadCanvas);
    return () => window.removeEventListener(CANVAS_RELOAD_EVENT_NAME, reloadCanvas);
  }, []);
  // 建节点入口的客户端（同 CanvasClient 一条网关基址口径）。
  const createTextNode = useMemo<CreateTextNodeFn>(
    () => (input) => createTextNodeViaApi({ baseUrl: GATEWAY_BASE_URL }, input),
    [],
  );
  // 开生成任务的两条口（列工作流 + 建卡）：与上面同一条网关基址。
  const generationTaskClient = useMemo(
    () => createGenerationTaskClient({ baseUrl: GATEWAY_BASE_URL }),
    [],
  );
  // P-131：工作区身份那一发（`GET /api/workspace` → `{dir}`）。Why 复用文件族客户端：
  // 那条路由/回体清洗已经在 `filesApi.ts` 有一份，抄第二份就是两个事实源。
  const filesClient = useMemo(() => createFilesClient({ baseUrl: GATEWAY_BASE_URL }), []);
  // P-270：侧栏「当前项目」名（壳层常驻）。同一条网关基址，与项目页各自建一份客户端
  // （客户端无状态、只包基址；共享一个实例不是必要耦合）。
  const projectsClient = useMemo(
    () => createProjectsClient({ baseUrl: GATEWAY_BASE_URL }),
    [],
  );
  const loadWorkspaceDir = useCallback(async (): Promise<string> => {
    const info: unknown = await filesClient.getWorkspace();
    // 外部输入先校验（工程规范 #6）：回体没有可用 dir 就是契约破裂，抛出交给
    // `syncWorkspaceCacheTag` 记 warning 并把标记清空——不许拿半截数据当身份。
    const dir =
      info !== null && typeof info === "object" && typeof (info as { dir?: unknown }).dir === "string"
        ? (info as { dir: string }).dir.trim()
        : "";
    if (dir === "") throw new Error("GET /api/workspace 回体里没有 dir");
    return dir;
  }, [filesClient]);
  // 非画布页（如素材库的音色试听）也走 `/files/` 取工作区相对文件（P-131）——
  // 那里不挂 CanvasView，所以在壳层补这一发；画布页那一发在 `CanvasView` 挂载 effect 里
  // （它必须排在 `getCanvas` 前面）。两发同源同键，旧发后到由模块内的代次判据丢弃。
  useEffect(() => {
    void syncWorkspaceCacheTag(loadWorkspaceDir);
  }, [loadWorkspaceDir]);

  return (
    // 外壳布局用工具类（h-full 吃 styles.css 里 html/body/#root:100% 的全局口径）。
    <div className="flex h-full flex-col">
      {/* 顶栏 52px：形制完全对样张 设计样张 workbench-dark 的
          .topbar——--header-bg 黑底、暖白标题、发丝分隔线、右侧动作组 gap 8px。
          顶栏作用域派生色（muted/line/hover）按 MASTER 第八节用透明度改写自
          --header-fg（等价 color-mix 派生，不新调色）。 */}
      <header className="flex h-[52px] flex-none items-center gap-5 border-b border-header-foreground/15 bg-header px-4 text-header-foreground">
        <div className="flex min-w-0 items-center gap-2.5">
          {/* 品牌 mark（logo 换新，替代原 CSS 占位色块；橙的出场点之一
              （MASTER 第 5.1 节），纯装饰。几何单一来源＝`shell/BrandMark.tsx` 头注。 */}
          <BrandMark className="size-6 flex-none" />
          {/* 品牌放大：标 18→24px、字名 14→16px；副标语字号不动。 */}
          <div className="text-base font-semibold tracking-[0.2px]">
            {BRAND_NAME}
          </div>
          <div className="font-sans text-[12px] text-header-foreground/60">
            {BRAND_HEADLINE}
          </div>
        </div>
        <div className="ml-auto flex flex-none items-center gap-2">
          {/* 搜索的第二个入口。事件派发方在侧栏，**顶栏是收听方**——本仓顶栏
              这颗是**第二个入口**（Ant「实用工具」点名全局搜索，
              `research-navigation.zh-CN.md:152`）。 */}
          {/* apimart 按钮语法：主 CTA 翻黑后黑顶栏上不可再用 default（黑上加黑），
              顶栏三钮统一 secondary 浅钮（黑顶浅钮）；active 白块黑字
              反向反转（黑顶上墨黑块会隐形）。键帽原走 primary-foreground 系，primary
              翻黑白后改黑系（foreground/35·75），否则白钮上白键帽隐形。 */}
          <Button
            type="button"
            variant="secondary"
            data-action-ui-id="global-search.trigger"
            className="active:bg-header-foreground active:text-header"
            onClick={requestGlobalSearch}
          >
            <Search aria-hidden="true" />
            搜索
            {/* 键帽：mono 仅三处的合法出场位之一（MASTER 第三节）。 */}
            <span className="rounded-sm border border-foreground/35 px-[5px] py-[3px] font-mono text-[11px] leading-none text-foreground/75">
              Ctrl K
            </span>
          </Button>
          {/* ★★ 原 15 颗顶栏入口钮在此撤除（主体库／生成观测／
              模型目录／工作流库／运行台／技能／记忆／导入导出／引用与依赖／项目资产／
              音色／杂项／资产面／媒体编辑／项目库）。
              依据＝Ant 规范「实用工具」那节末句「**不要将页面内的操作放到实用工具中**」
              （`research-navigation.zh-CN.md:170`）——这 15 件正是"页面内的操作"。
              功能不丢的凭据：**七页里本来就各挂着一份同一批面板**（第 8 页「工作台」是
              画布本体、挂 0 个），逐页清点＝
              素材库 4（主体库／资产面／引用与依赖／项目资产）／模型台 2（模型目录／音色）／
              成片台 2（媒体编辑／生成观测）／偏好 2（记忆／杂项）／项目 2（项目归档／项目库）／
              技能页 1（技能）／流程库 2（工作流库／运行台）＝ **15，与撤掉的 15 一一对应**。
              各件的形态差异记录仍在各自入口件头注里。
              ★ 当时的清点口径保持不回改；今天模型台为三页签（P-307 恢复
              「模型包／模型目录」）、素材库为五块（音色居末位，P-140b 迁入）。 */}
          {/* ★ 原 `<TextVersionEntry />` 临时入口**在此撤除**——
              版本面已接进全屏文本编辑器工具条（`editor/TextFullscreen.tsx` 的
              工具条组装处），身份（`path`／`nodeId`）由 `nodes/TextNode.tsx` 的
              编辑器挂载处透传。
              入口四条（工具条「文本编辑」／空节点快捷区／双击／
              对话区 diff-review「查看」）本仓只有**双击**这一条（其余三条未接）。 */}
          {/* ★★ 原挂在这里的**两颗临时入口**都收进画布了——
              `<CanvasTagManager/>`（标签管理器）
              与「重新加载」，现在都在画布**底部中央**的**画布小工具浮钮**里
              （`canvas/CanvasToolDock.tsx`：一颗浮钮 → 点开向上弹清单 → 上面两条
              ＝「管理标签」与「重载画布」）。
              ★ 改名不丢行为：「重新加载」→ **「重载画布」**（说准它重载的是
              画布：`setReloadKey` → `<CanvasView key={reloadKey}>`），并**补上它一直
              没有的埋点** `canvas.reload-canvas`（此前零测试覆盖，`App.entries.test.tsx`
              头注"边界 2"里记着）。
              ★ 为什么不是把 `<CanvasTagManager/>` 直接搬过去（触发钮黑顶配色 / 面板壳
              朝下开 / 落进菜单内容会被裁，三条）见那个件的头注"三"。 */}
          {/* 分隔线：**它自己留着**——线左边的搜索与线右边的常驻两样仍是两组。
              线左边那两颗**临时**入口已撤净（文本版本撤除、标签管理器与「重新加载」
              收编进画布浮钮）；`App.entries.test.tsx` 钉着不许回流。 */}
          <span aria-hidden="true" className="h-5 w-px bg-header-foreground/15" />
          {/* 实用工具两样（icon 钮紧排布——1024 视口下左组已占 563-993，
              再上三颗带字宽钮会挤到品牌区；先量观测值见方案第 9.6 节第 4b 条）。 */}
          <TopbarSupportMenu />
          <TopbarLanguageMenu baseUrl={GATEWAY_BASE_URL} />
        </div>
      </header>
      <AppShell
        projectsClient={projectsClient}
        workspace={
          <CanvasView
            key={reloadKey}
            registry={registry}
            client={client}
            loadWorkspaceDir={loadWorkspaceDir}
            createTextNode={createTextNode}
            generationTaskClient={generationTaskClient}
          />
        }
      />
    </div>
  );
}
