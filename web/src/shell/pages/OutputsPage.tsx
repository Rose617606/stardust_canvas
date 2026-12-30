/** 成片台 ——「看进度」一页（P-304 重构；UX-10 页签）。
 *
 * ## 这一页装的是**生成观测**
 *
 * 生成观测是卡上的生命周期动作（早先散在卡上）；本页把它搬成一页，
 * 早先改版起与「二次加工」摞着。**P-304 把下半摘走了**：
 *
 * - 「成片台 看任务进度 没有问题，但是二次加工，应该在画布中进行」
 *   ——进度/观测是本职（**保留**）；二次加工是创作操作，放错了域（**迁出**）。
 * - 五卡去处：抽音/转写＝视频卡上**本来就有**（`CARD_VIDEO_EDIT_OPS` 的
 *   音频分离/字幕生成），面板那份是重复入口；拼接/合成音视频/对口型＝视频卡的
 *   **连线加工**（`edit/connectOps.ts`：卡是主输入、上游连线是辅输入；
 *   对口型的提示词对话框随迁，P-318 三条有测试钉住）。
 *
 * ## UX-10（第 5.6 节）：产物先于进度
 *
 * 「有真实历史产物时，默认展示『最近完成』，队列与历史可切换；没有产物则只给出
 * 真实空态。」⇒ 两个页签：
 *
 * - **最近完成**：当前项目目录的真实媒材（`scan-media`，与首页「最近作品」同一条口）；
 *   默认档＝首次读完有产物时停这；读失败只报失败＋重试，**不与空态并存**。
 * - **队列**：既有生成观测整段（UX-04 之后零任务只画空态；有任务才展开统计与筛选）。
 *   ★ `forceMount`：切到「最近完成」时观测段**仍然挂载**——5s 自动刷新不能因为
 *   换页签就停（用户切回队列要看到最新数），既有「观测段挂载」测试也靠它。
 *
 * ## 滚动（照计划第 5.3 节）
 *
 * 页级**单滚动**：`ShellPageFrame` 的内容槽本来就是 `overflow-auto`；面板根
 * 自然高度。
 *
 * ## 客户端从哪来
 *
 * 生产：从 `resolveGatewayBaseUrl()`（网关基址唯一事实源）自建，与原两入口同源；
 * 测试：注入假实现（`clients` prop）。
 */

import { useCallback, useRef, useState } from "react";

import { resolveGatewayBaseUrl } from "../../canvas/constants";
import { createGenerationOpsClient, type GenerationOpsClient } from "../../generationOps/generationOpsApi";
import { GenerationOpsPanel } from "../../generationOps/GenerationOpsPanel";
import { RecentOutputsPanel } from "../../generationOps/RecentOutputsPanel";
import {
  QUEUE_TAB_LABEL,
  RECENT_OUTPUTS_TAB_LABEL,
} from "../../generationOps/recentOutputsConstants";
import { createProjectMediaClient } from "../../projects/projectMediaApi";
import type { ProjectMediaClientLike } from "../../projects/ProjectDetailPanel";
import { createProjectsClient, type ProjectsClientLike } from "../../projects/projectsApi";
import { requestCanvasNodeFocus } from "../../search/canvasFocusChannel";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { useHashRoute } from "../useHashRoute";
import { ShellPageFrame } from "./ShellPageFrame";

/** 本页要的客户端（UX-10 起加项目与媒材两份；媒体编辑两口仍在画布卡上）。 */
export interface OutputsPageClients {
  readonly generationOps: GenerationOpsClient;
  /** 当前项目列表（取 `isCurrent` 的 dir 去扫产物）。 */
  readonly projects: ProjectsClientLike;
  /** 产物读取（`GET /api/files/scan-media`，与首页同一条口）。 */
  readonly media: ProjectMediaClientLike;
  /** `/api/local-file` 与视频抽帧口的基址（与其它客户端同源）。 */
  readonly baseUrl: string;
}

/** 生产路径的客户端：基址同源。 */
function createOutputsPageClients(): OutputsPageClients {
  const baseUrl = resolveGatewayBaseUrl();
  return {
    generationOps: createGenerationOpsClient({ baseUrl }),
    projects: createProjectsClient({ baseUrl }),
    media: createProjectMediaClient({ baseUrl }),
    baseUrl,
  };
}

export interface OutputsPageProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  readonly clients?: OutputsPageClients;
}

/** 页头身份说明（P-304：把五卡的去处说清——迁走了不能让人找不到）。
 *
 * 词与画布卡上的按钮同名（抽音/转写/拼接/合成音视频/对口型），一处一事：
 * 这句只指路，不教用法。
 */
const OUTPUTS_PAGE_DESCRIPTION =
  "看生成跑批与在途状态；加工回到画布——抽音、转写在视频卡上，拼接、合成音视频、对口型把素材连线到视频卡即做。";

type OutputsTab = "recent" | "queue";

export function OutputsPage({ clients: injected }: OutputsPageProps = {}) {
  const [clients] = useState<OutputsPageClients>(
    () => injected ?? createOutputsPageClients(),
  );
  /* UX-04（第 5.6 节）：零任务空态的「回到工作台」走同一套 hash 路由（不新造跳转）。 */
  const { navigate } = useHashRoute();

  /* UX-10：默认档＝首次读完「有产物→最近完成；无产物→队列」。
     用户手动点过页签后不再自动改（`userPickedRef`）。 */
  const [tab, setTab] = useState<OutputsTab>("recent");
  const userPickedRef = useRef(false);

  const handleRecentLoaded = useCallback((count: number): void => {
    if (userPickedRef.current) return;
    setTab(count > 0 ? "recent" : "queue");
  }, []);

  const handleTabChange = useCallback((value: string): void => {
    userPickedRef.current = true;
    setTab(value === "queue" ? "queue" : "recent");
  }, []);

  /** P-385：失败任务「定位来源卡」——复用既有画布定位通道（`stardust:focus-canvas-node`），
   *  不新造路由。次序＝**先导航、再投递**（与 `CanvasSearchOverlay` 同一条）：
   *  画布要等 React 提交后才挂载，通道的 pending 槽接住这次请求。 */
  const handleLocateNode = useCallback(
    (nodeId: string): void => {
      navigate("workspace");
      requestCanvasNodeFocus(nodeId);
    },
    [navigate],
  );

  return (
    <ShellPageFrame pageId="outputs" title="成片台" description={OUTPUTS_PAGE_DESCRIPTION}>
      {/* 自然高度的单节；页级单滚动由页壳内容槽承担（计划第 5.3 节）。
          锚 `outputs-upper` 保留（既有测试/埋点按它寻址）；`outputs-lower`
          随下半摘除（P-304）。 */}
      <div className="flex flex-col" data-action-ui-id="outputs-upper">
        <Tabs value={tab} onValueChange={handleTabChange} className="gap-4">
          <TabsList aria-label="成片台视图">
            <TabsTrigger value="recent">{RECENT_OUTPUTS_TAB_LABEL}</TabsTrigger>
            <TabsTrigger value="queue">{QUEUE_TAB_LABEL}</TabsTrigger>
          </TabsList>
          {/* 两档都 forceMount：换页签不丢已读的数据（切回来不用重扫）、不重置观测轮询。
              ★ Radix 的 forceMount **不自动加 hidden**（真机 1440 截图实际验证两段同屏）——
              必须显式 `data-[state=inactive]:hidden`，否则最近完成与队列上下堆着。 */}
          <TabsContent
            value="recent"
            forceMount
            className="data-[state=inactive]:hidden"
            data-testid="outputs-tab-content-recent"
          >
            <RecentOutputsPanel
              projects={clients.projects}
              media={clients.media}
              baseUrl={clients.baseUrl}
              onGoToWorkspace={() => navigate("workspace")}
              onLoaded={handleRecentLoaded}
            />
          </TabsContent>
          <TabsContent
            value="queue"
            forceMount
            className="data-[state=inactive]:hidden"
            data-testid="outputs-tab-content-queue"
          >
            <GenerationOpsPanel
              client={clients.generationOps}
              onGoToWorkspace={() => navigate("workspace")}
              onLocateNode={handleLocateNode}
            />
          </TabsContent>
        </Tabs>
      </div>
    </ShellPageFrame>
  );
}
