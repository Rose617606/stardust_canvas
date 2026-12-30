/** 首页（P-408）—— **照 《Stardust 视觉系统》（2026-10-30）
 *  的首页样张实现**。
 *
 * ## 这一页现在是什么
 *
 * 1. **Hero**（`HomeHero.tsx`）：设计稿的 5:7 左右骨架。
 *    日常返回＝「接着，把想法做成作品。」＋当前项目／上次打开＋「继续创作」；
 *    首次启动＝「从一张画布，开始第一部作品。」＋「新建项目／先看看画布」。
 *    右侧「从素材到作品」用**真实项目媒材**（图片卡/成片卡），没有媒材时只留提示词卡。
 * 2. **最近作品**（`HomeRecentWorks.tsx`）：**标题／时间／操作的卡**。
 *    第一张＝当前项目（回到画布），后面跟 `scan-media` 读回的真实媒材
 *    （图片/视频＝继续编辑，音频＝播放）。没有媒材就只画项目卡，不画空槽。
 *
 * ## 五处已按设计稿收口（P-408 台账）
 *
 * | 设计稿要 | 本仓 |
 * |---|---|
 * | Hero「接着，把想法做成作品。」 | 两行不变；首次启动另有整套文案 |
 * | 右侧「从素材到作品」视觉 | 点阵床＋信号线＋提示词/图片/成片三卡（真实媒材） |
 * | 最近作品卡（标题／时间／操作） | 卡（96×70 缩略图＋标题＋「类型 · 今天 14:18」＋操作） |
 * | 设计稿没有「快捷开始」 | 四钮与整节**删除**（`homeQuickStartChannel` 的收件方仍在画布侧，未改） |
 * | 主按钮只有一个 | 页内 `bg-primary` 按钮数＝1（Hero 主操作；最近作品卡的操作是文本钮） |
 *
 * ## 数据口径（不造假）
 *
 * - 当前项目＝`listProjects()` 的 `isCurrent`（后端恒把当前工作区列进来；空根时可能没有）。
 * - 最近作品＝`scan-media` 当前项目目录（与项目详情/成片台同一条口），取前 6 个。
 * - **时间列**：`scan-media` 默认只回 `{name, absolutePath}`。本仓给它
 *   加了 **opt-in 的 `includeMtime=1`**（默认回体不变），首页这一条调用才多要 `mtimeMs`。
 *   读不出时间就不画时间格——**不编 1970、不拿项目更新时间冒充文件时间**。
 *
 * ## 保留的历史约束
 *
 * - **居中栏不带 `w-full`**（真机 375 视口 87px 横滚事故）。本仓把上限从
 *   880px 放宽到设计稿的 `max-w-[1280px]`（首页样张是整幅版心，不是窄阅读栏），
 *   但**仍然不写 `w-full`**；牙在 `HomePage.test.tsx` 的 box-sizing 那条。
 * - **三态**：加载中 / 读失败（上屏＋可重试）/ 无项目（首次启动 Hero）。
 * - **切换失败不静默**：后端原始报错上屏（`home-notice`），不换页。
 */

import { useCallback, useEffect, useState } from "react";

import { resolveGatewayBaseUrl } from "../../canvas/constants";
import { filesFailureCopyWithDetail, type FailureDisplay } from "../../canvas/errorCopy";
import { CANVAS_RELOAD_EVENT_NAME } from "../../comfyui/comfyuiLibraryConstants";
import { Button } from "../../components/ui/button";
import { localFileUrl, type ScannedMediaFile } from "../../files/filesApi";
import {
  PROJECTS_LOADING_LABEL,
  PROJECTS_RETRY_LABEL,
  type ProjectRow,
} from "../../projects/projectConstants";
import { createProjectMediaClient, ProjectMediaApiError } from "../../projects/projectMediaApi";
import type { ProjectMediaClientLike } from "../../projects/ProjectDetailPanel";
import { createProjectsClient, type ProjectsClientLike } from "../../projects/projectsApi";
import { HomeHero } from "../HomeHero";
import { HomeRecentWorks } from "../HomeRecentWorks";
import { mediaKindOf, previewSourceOf } from "../homeMedia";
import { HOME_RECENT_WORK_LIMIT, HOME_TESTIDS } from "../homePageConstants";
import { useHashRoute } from "../useHashRoute";
import { ShellPageFrame } from "./ShellPageFrame";

/** 本页要的客户端（形制同 `ProjectsPageClients`：一个 prop 注入全部）。 */
export interface HomePageClients {
  readonly projects: ProjectsClientLike;
  /** 当前项目媒材扫描（`GET /api/files/scan-media`，项目详情页同一条口）。 */
  readonly media: ProjectMediaClientLike;
  /** `/api/local-file` 与视频抽帧口的基址（与页里其它客户端同源）。 */
  readonly baseUrl: string;
}

type ProjectsState =
  | { readonly kind: "loading" }
  | { readonly kind: "ready"; readonly current: ProjectRow | null }
  | { readonly kind: "failed"; readonly message: string };

type WorksState =
  | { readonly kind: "idle" }
  | { readonly kind: "ready"; readonly files: readonly ScannedMediaFile[] }
  /** P-393：`copy` 是「中文主文案＋折叠详情」——后端英文原串只进详情。 */
  | { readonly kind: "failed"; readonly copy: FailureDisplay };

function createHomePageClients(): HomePageClients {
  const baseUrl = resolveGatewayBaseUrl();
  return {
    projects: createProjectsClient({ baseUrl }),
    media: createProjectMediaClient({ baseUrl }),
    baseUrl,
  };
}

export interface HomePageProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  readonly clients?: HomePageClients;
}

/** Hero 右侧场景用哪两张真实媒材：
 *  - 图片卡只认**图片**（头写「图片 · 已生成」，拿视频冒充就是假标签）；没有图片就整张不画；
 *  - 成片卡优先另一条视频，没有就退第二张有缩略图的。
 *  没有可画的就回 `null`——调用方据此**不画那张卡**（设计 README：没有真实数据就降级）。 */
function pickSceneMedia(
  files: readonly ScannedMediaFile[],
  projectDir: string,
  baseUrl: string,
): { readonly image: ScannedMediaFile | null; readonly output: ScannedMediaFile | null } {
  const drawable = files.filter(
    (file) => previewSourceOf(file, projectDir, baseUrl) !== null,
  );
  const image = drawable.find((file) => mediaKindOf(file.name) === "image") ?? null;
  const output =
    drawable.find((file) => file !== image && mediaKindOf(file.name) === "video") ??
    drawable.find((file) => file !== image) ??
    null;
  return { image, output };
}

export function HomePage({ clients: injected }: HomePageProps = {}) {
  const [clients] = useState<HomePageClients>(() => injected ?? createHomePageClients());
  const { navigate } = useHashRoute();
  const [state, setState] = useState<ProjectsState>({ kind: "loading" });
  const [works, setWorks] = useState<WorksState>({ kind: "idle" });
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState(false);

  const load = useCallback(async () => {
    setState({ kind: "loading" });
    setWorks({ kind: "idle" });
    try {
      const result = await clients.projects.listProjects();
      // 当前项目：优先 `isCurrent`；后端恒把当前工作区列进来，但空根时可能一条都没有。
      const current =
        result.projects.find((item) => item.isCurrent) ?? result.projects[0] ?? null;
      setState({ kind: "ready", current });
      if (current === null) return;
      try {
        // 本客户端统一 opt-in `includeMtime=1`（见 projectMediaApi）：卡上的时间列要它。
        const scanned = await clients.media.scanMedia(current.dir, HOME_RECENT_WORK_LIMIT);
        setWorks({
          kind: "ready",
          files: scanned.files.slice(0, HOME_RECENT_WORK_LIMIT),
        });
      } catch (error) {
        // 扫描失败**不静默**（工程规范 #7），但也不拦整页：当前项目卡照常可用。
        // P-393：后端英文原串（`dir must be an absolute path`）不当主文案——
        // 已知码翻中文、未知码落兜底，原码与原串只进「查看详情」。
        const fromApi = error instanceof ProjectMediaApiError;
        setWorks({
          kind: "failed",
          copy: filesFailureCopyWithDetail({
            code: fromApi ? error.code : undefined,
            message: error instanceof Error ? error.message : String(error),
            fromApi,
          }),
        });
      }
    } catch (error) {
      setState({
        kind: "failed",
        message: error instanceof Error ? error.message : String(error),
      });
    }
  }, [clients]);

  useEffect(() => {
    void load();
  }, [load]);

  /** 「继续创作／回到画布」＝切到当前项目画布（与项目页 `handleSwitch` **同一条**动作序列）；
   *  已经是当前项目就只导航（不切、不派重读——画布没换）。 */
  const handleContinue = useCallback(async () => {
    if (state.kind !== "ready" || state.current === null || pending) return;
    const current = state.current;
    if (current.isCurrent) {
      navigate("workspace");
      return;
    }
    setPending(true);
    setNotice("");
    try {
      const result = await clients.projects.switchProject(current.dir);
      if (result.changed) window.dispatchEvent(new Event(CANVAS_RELOAD_EVENT_NAME));
      navigate("workspace");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : String(error));
    } finally {
      setPending(false);
    }
  }, [clients, navigate, pending, state]);

  const handleOpenFile = useCallback(
    (file: ScannedMediaFile) => {
      // ★ 不能用 `window.open(url, "_blank", "noopener,noreferrer")` 的返回值判弹窗是否
      //   被拦：带 `noopener` 时规范就返回 null（Chrome 核对），会把"已经打开"误报成
      //   "被拦截"。改用无特性串打开，再手工切断 opener。
      const opened = window.open(localFileUrl(file.absolutePath, clients.baseUrl), "_blank");
      if (opened === null) {
        // 弹窗被浏览器拦下不是静默失败：告诉用户原因与下一步（工程规范 #5/#7）。
        setNotice("浏览器拦截了新窗口；允许弹出窗口后再点「播放」。");
      } else {
        opened.opener = null;
      }
    },
    [clients.baseUrl],
  );

  const current = state.kind === "ready" ? state.current : null;
  const files = works.kind === "ready" ? works.files : [];
  const sceneMedia =
    current === null
      ? { image: null, output: null }
      : pickSceneMedia(files, current.dir, clients.baseUrl);

  return (
    <ShellPageFrame pageId="home" title="首页">
      <div className="min-h-0 flex-1 overflow-y-auto">
        {/* 居中宽栏：设计稿首页是整幅版心（上限 1280），不是窄阅读栏。
            ★ 不写 `w-full`（历史事故与牙见本文件头注「保留的历史约束」）。 */}
        <div
          data-testid={HOME_TESTIDS.column}
          className="mx-auto flex max-w-[1280px] flex-col"
        >
          {notice !== "" && (
            <p
              role="status"
              data-testid={HOME_TESTIDS.notice}
              className="px-7 pt-4 font-sans text-[12px] text-muted-foreground"
            >
              {notice}
            </p>
          )}

          {state.kind === "loading" && (
            <p
              data-testid={HOME_TESTIDS.recentLoading}
              className="px-7 py-6 font-sans text-[12px] text-muted-foreground"
            >
              {PROJECTS_LOADING_LABEL}
            </p>
          )}

          {state.kind === "failed" && (
            <div data-testid={HOME_TESTIDS.recentError} className="px-7 py-6">
              <p className="font-sans text-[12px] text-muted-foreground">{state.message}</p>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="mt-2"
                data-action-ui-id="home-recent-retry"
                onClick={() => void load()}
              >
                {PROJECTS_RETRY_LABEL}
              </Button>
            </div>
          )}

          {state.kind === "ready" && (
            <>
              <HomeHero
                mode={state.current === null ? "first" : "return"}
                projectName={state.current?.name ?? ""}
                updatedAt={state.current?.updatedAt ?? 0}
                imageMedia={sceneMedia.image}
                outputMedia={sceneMedia.output}
                projectDir={state.current?.dir ?? ""}
                baseUrl={clients.baseUrl}
                onContinue={() => void handleContinue()}
                onViewProject={() => navigate("projects")}
                onNewProject={() => navigate("projects")}
                onTryCanvas={() => navigate("workspace")}
              />
              {state.current === null ? null : (
                <HomeRecentWorks
                  current={state.current}
                  files={files}
                  projectDir={state.current.dir}
                  baseUrl={clients.baseUrl}
                  scanError={works.kind === "failed" ? works.copy : null}
                  onRetry={() => void load()}
                  onOpenProject={() => void handleContinue()}
                  onEditFile={() => navigate("workspace")}
                  onOpenFile={handleOpenFile}
                  onViewAll={() => navigate("assets")}
                />
              )}
            </>
          )}
        </div>
      </div>
    </ShellPageFrame>
  );
}
