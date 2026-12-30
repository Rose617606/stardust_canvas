/** 项目 —— 方案第 4 节组三「归档」，排版照第 8.2 节第七行（列表用 Ant `research-list`「模板 - 卡片列表」；
 * 详情用 `detail-page.zh-CN.md`「基础布局」）。
 *
 * ## 这一页装的两块
 *
 * ① **项目库**：应用内一整个**路由页**（`#/projects`）；
 * ② **项目归档**（导出/导入 zip）：方案第 4 节把它归进本页。
 * 本仓两块之前各自落成顶栏钮＋浮层（`ProjectsEntry`／`ArchiveEntry`），本页把两个浮层
 * **搬进页面主体**：面板件本身一行未动。
 *
 * ## ★ 先量后改：第 8.2 节说本页「唯一两级（列表→详情）」，量下来**只有第一级有件**（记录，不藏）
 *
 * 逐条带行号的量结果在 `ProjectsPage.test.tsx` 文件头注那张表里（同一份事实，不抄两遍）。
 * 一句话：**列表级＝`ProjectsPanel`；详情级无件、也无数据面**
 * （判据可重跑：`grep -rin creation src --include=*.ts --include=*.tsx | grep -v "shell/pages/ProjectsPage"`
 * ⇒ 0 命中——★ 那条 `-v` 不能省，本仓两件的注释里就有 "creation"（**排除前核对 3 处**命中，
 * 词根只有一个；不排除即命中自己）；
 * `components/ui/` 无面包屑原件；后端项目面只有 `src/server/routers/projects.py:110/126/142`
 * 三条路由，没有"列某项目的创作页或资产"那条口）
 * ⇒ **本页不造第二级**（"新建界面不是搬页"），差异逐条记录、留待裁定（见报告）。
 *
 * ## ★ 与第 8.2 节字面的差异（记录，不藏；照同族四包的写法办）
 *
 * | 方案第 8.2 节写的 | 实际拿到的 | 差在哪 |
 * |---|---|---|
 * | 列表＝**卡片网格（叠封面）** | `ProjectsPanel`＝`<ul>` **行列表**（名＋路径＋「打开」钮） | 不是网格、没有封面 |
 * | 页签（本地/**共创**） | 不存在（件只做本地） | **云判死**（`ProjectsPanel.tsx:10`） |
 * | 页头带**排序** | 只有搜索（面板搜索框段） | 排序未做 |
 * | 页头的新建 | **有**，落在**面板自己的页头**（面板页头段） | **位置差**（＝第 8.4 节具名例外二 口径） |
 * | 点一条 → **进详情** | 行上那颗是「**打开**」＝换画布（面板「打开」钮） | 不是"进详情"（本仓**有** hash 路由层 `shell/useHashRoute.ts`，但**只有 `#/<页 id>` 这一形态、无带参路由**；项目详情那一跳在壳外） |
 * | 详情**整级** | 无件无数据面 | **本仓不造**，交裁 |
 *
 * ## ★ 详情整级**已落地**（项目详情页包；上面那张表的两行按此更正）
 *
 * - **进法＝独立平铺页**（「将来要做就做独立平铺的详情页，别随手做成栏内翻」）
 *   ⇒ 路由形态 `#/projects/<encodeURIComponent(目录)>`（`shell/useHashRoute.ts` 的
 *   `readShellRouteFromHash`；**只有项目页吃第二段**）。
 * - **入口＝卡片动作行里的「详情」钮**（P-128 改口径：整卡／双击改为「打开」）
 *   ⇒ 本页把 `onOpenDetail` 接到路由上，`ProjectsPanel` 只喊一声。
 * - 那一级自己的两块（面包屑／项目资产）与它对本仓模型的差（`新建创作页`／`?tab=` 锚／
 *   窗口化／文件夹树不建…）逐条写在 `projects/projectDetailConstants.ts` 与
 *   `projects/ProjectDetailPanel.tsx` 头注。
 * - ★ **改口径**：详情级曾有一条「创作页」档——本仓
 *   "一个项目＝一块画布"⇒ 它装的是**它自己**（点一下原地转圈）。
 *   「**去掉中间这层 把之前生成的资产显示出来不就好了**」⇒ **整档去掉、标签行整条去掉**，
 *   页面直接列这个项目里的资产（本来就有「项目资产」那一档，本仓＝把它点亮）。
 *   ⇒ **详情页不再有自指的那张卡**（那颗「打开」长在自指卡上，随卡一起去掉）；
 *   本页给详情这一支**不接 `onSwitched`**，列表那一支一行未动。
 *   ★ **更正（P-128）**：详情页**补了「打开画布」**——`ProjectDetailPanel`
 *   自己先 `switchProject`，成功后由本页 `onOpenCanvas` 导航进工作台；
 *   换画布入口不再只在列表页，`onSwitched` 仍不接（重读事件只由列表页派）。
 * - **壳的页头照套**（`ShellPageFrame`，八页统一那一层）——详情页页头**就是面包屑**
 *   （没有独立标题栏）⇒ 本仓多一条 44px 的页头，**记录为人眼可判的差异**（真机截图另记）。
 *
 * ## 两段的位序，与"归档为什么在页底"（**本仓取舍**）
 *
 * ★ **UX-12 改口径**：归档**仍是页底一段，但默认折叠成一行**（原生 `<details>`
 *   「项目工具」，摘要写「备份当前项目 / 从备份恢复」）。依据＝第 5.10 节：
 *   「备份与恢复收进『项目工具』或高级分区；恢复属于高风险操作，不应与日常打开同级」。
 *   之前它常驻展开、占页面下半部 45%，与日常「打开」抢同一屏；现在展开才占高度，
 *   折叠时只留一条 12px 摘要行。`panel-archive` 在折叠态仍在 DOM 里（折叠≠卸载）。
 *
 * 列表＝本页主体（第 8.2 节的第一级），归档＝**页级**动作（导出当前项目／导入 zip，作用于整格）。
 * 第 8.2 节那一行**没写归档放哪**（归档是页级/全局动作）⇒ 位序借第 8.2 节硬规矩① 的思路
 * （"页级的…操作…**可**布置于页底"；那条管的是批量操作、措辞是"可"），**不是那条规矩本身**。
 * 不新造一层页签来装它：第 8.2 节那一行的页签是**列表内部**的 kind 过滤（本地/共创），
 * 拿它当页面分区＝另造一层概念。
 *
 * ## 客户端从哪来
 *
 * 生产：两个都从 `resolveGatewayBaseUrl()`（网关基址唯一事实源）自建，与两个入口同源；
 * ★ `ArchivePanel` 除了 client 还要 **baseUrl**（导出结果那条「打开归档文件」链接用它拼
 * `/api/local-file?path=`，`ArchivePanel.tsx` 的 `localFileUrl`），所以本页把基址解析一次、两处共用。
 * 测试：注入假实现（`clients` prop）。**搬页不许把行为丢了**：切画布成功那条重读事件
 * （`CANVAS_RELOAD_EVENT_NAME`）原在 `ProjectsEntry.tsx`，本页照旧接着派
 * （**同一条通道**，不发明第二条）。
 */

import { useCallback, useState } from "react";

import { createArchiveClient, type ArchiveClient } from "../../archive/archiveApi";
import { ArchivePanel } from "../../archive/ArchivePanel";
import { resolveGatewayBaseUrl } from "../../canvas/constants";
import { CANVAS_RELOAD_EVENT_NAME } from "../../comfyui/comfyuiLibraryConstants";
import { ProjectDetailPanel, type ProjectMediaClientLike } from "../../projects/ProjectDetailPanel";
import { createProjectMediaClient } from "../../projects/projectMediaApi";
import { createProjectsClient, type ProjectsClientLike } from "../../projects/projectsApi";
import { ProjectsPanel } from "../../projects/ProjectsPanel";
import { useHashRoute } from "../useHashRoute";
import { ShellPageFrame } from "./ShellPageFrame";

/** 本页两段各自要的客户端 ＋ 那份共用的网关基址（形制同 `ModelsPageClients`）。
 *
 * `media`＝详情页缩略图那条口（`GET /api/files/scan-media?dir=`）——**窄口**：
 * 详情面板只声明它真调的那一条（`ProjectMediaClientLike`），生产路径给的是
 * `createProjectMediaClient`（**带基址**那一族；为什么不能借 `FilesClient` 那一条，
 * 见 `projects/projectMediaApi.ts` 头注——vite dev 上会 200 假绿地回 SPA 的 index.html）。 */
export interface ProjectsPageClients {
  readonly projects: ProjectsClientLike;
  readonly archive: ArchiveClient;
  readonly media: ProjectMediaClientLike;
  /** `ArchivePanel` 拼归档文件链接要用；与三个客户端**同源**（一次解析，几处共用）。 */
  readonly baseUrl: string;
}

/** 生产路径的客户端：基址同源（几个入口之前也是各调一次 `resolveGatewayBaseUrl()`）。 */
function createProjectsPageClients(): ProjectsPageClients {
  const baseUrl = resolveGatewayBaseUrl();
  return {
    projects: createProjectsClient({ baseUrl }),
    archive: createArchiveClient({ baseUrl }),
    media: createProjectMediaClient({ baseUrl }),
    baseUrl,
  };
}

export interface ProjectsPageProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  readonly clients?: ProjectsPageClients;
}

export function ProjectsPage({ clients: injected }: ProjectsPageProps = {}) {
  const [clients] = useState<ProjectsPageClients>(
    () => injected ?? createProjectsPageClients(),
  );
  // 路由第二段＝进哪一格的详情（`#/projects/<目录>`；`useHashRoute` 那张白名单只管项目页）。
  const { param, navigate } = useHashRoute();

  /** 切完画布：派那条重读画布的事件（与工作流库「使用」成功同一跳，别发明第二条通道）。 */
  const handleSwitched = useCallback(() => {
    window.dispatchEvent(new Event(CANVAS_RELOAD_EVENT_NAME));
    // P-128：显式「打开」在切完画布后必须进工作台；
    // 后端 `changed=false`（点的是当前项目）也走这里，不再停在项目列表。
    navigate("workspace");
  }, [navigate]);

  // ── 第二级：项目详情（独立平铺页 —— 别做成栏内翻）────────────
  // 详情＝独立平铺页，本仓用带第二段的 hash。
  // 带第二段的 hash。**壳的页头照套**（八页统一那一层），面包屑条落在页头之下。
  // ★ 「创作页」那一档去掉后，详情页的**自指卡**随之一起去掉
  // ⇒ 详情这一支不接 `onSwitched`（重读事件只由列表页的「打开」派，见下面这条）。
  // ★ 更正（P-128）：详情页也补了「打开画布」（面板自己 `switchProject`，
  // 成功后本页导航进工作台）——换画布入口不再只在列表页；`onSwitched` 仍不接。
  if (param) {
    return (
      <ShellPageFrame pageId="projects" title="项目">
        <ProjectDetailPanel
          client={clients.projects}
          media={clients.media}
          baseUrl={clients.baseUrl}
          projectDir={param}
          onBackToProjects={() => navigate("projects")}
          onOpenCanvas={() => navigate("workspace")}
        />
      </ShellPageFrame>
    );
  }

  return (
    <ShellPageFrame pageId="projects" title="项目">
      {/* 列表＝主体（`flex-1`，面板自己那份 `h-full` ＋ `overflow-y-auto` 就落在这一段里）；
          归档＝页底一段。**哪段多高留待排版调整**（本仓只钉位序，同成片台那一处的口径）。
          `max-h` 那一条是防短视口下归档把列表挤没（面板自带滚动区，超了它自己滚）；
          具体比例留待真机走查定。 */}
      <div className="flex h-full min-h-0 flex-col">
        <div
          className="flex min-h-0 flex-1 flex-col"
          data-action-ui-id="projects-list-section"
        >
          <ProjectsPanel
            client={clients.projects}
            onSwitched={handleSwitched}
            // 封面派生：列表卡也走详情页那条 `scan-media` 窄口（卡片预览统一）。
            // `baseUrl` 是 `/api/local-file` 的基址，与详情页/归档同源。
            media={clients.media}
            baseUrl={clients.baseUrl}
            // 「详情」钮 ⇒ 进详情（P-128：整卡／双击改为「打开」；
            // 整卡点击改为「打开」，详情走这颗钮）。
            // **独立页**⇒ 推路由，不是栏内翻。
            onOpenDetail={(row) => navigate("projects", row.dir)}
          />
        </div>
        {/* UX-12（第 5.10 节）：备份与恢复是低频、且恢复属高风险操作，
            收进**默认折叠**的「项目工具」——不再像之前那样占页面下半部 45%。
            主文案用「备份当前项目 / 从备份恢复」，`.zip` 等术语留在展开后的面板说明里。
            用原生 `<details>`：键盘可达与读屏语义免费（不引组件）。
            `panel-archive` 仍在 DOM 里（折叠不等于卸载），既有的传参与路由用例不受影响。 */}
        <details
          className="shrink-0 border-t border-border"
          data-action-ui-id="projects-tools-section"
          data-testid="projects-tools"
        >
          <summary className="cursor-pointer select-none px-4 py-3 text-[12px] text-muted-foreground">
            <span className="font-medium text-foreground">项目工具</span>
            <span className="ml-2">备份当前项目 / 从备份包恢复</span>
          </summary>
          <div className="flex max-h-[45vh] min-h-0 flex-col">
            <ArchivePanel client={clients.archive} baseUrl={clients.baseUrl} />
          </div>
        </details>
      </div>
    </ShellPageFrame>
  );
}
