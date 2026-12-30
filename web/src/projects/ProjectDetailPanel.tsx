/** 项目详情面板 ——第二级：面包屑 → 项目资产。
 *
 * ## 两块
 *
 * 1. **面包屑条**（`data-action-ui-id="project-detail.breadcrumb"`）：
 * 根钮（文案 `project.listTitle`）＋ 分隔箭头 ＋ 当前格（项目名）；
 * 根钮悬停时左侧展开一枚返回箭头（`ArrowLeft`，`w-0 … group-hover:mr-1.5
 * group-hover:w-4 group-hover:opacity-100` 是它的动效）。
 * 2. **项目资产**：区头（区名 ＋ ⓘ ＋ 右端刷新钮）＋ 卡片网格
 * （`grid-cols-[repeat(auto-fill,minmax(220px,1fr))]`）＋ 三态（空／失败／加载）。
 *
 * ## ★ · 「创作页」那一档已去掉
 *
 * 「**去掉中间这层 把之前生成的资产显示出来不就好了**」。
 * 「创作页」网格去掉——**本仓一个项目＝一块画布**
 * （`src/server/projects.py` 模块 docstring 立的降一层口径）⇒ 那张网格装的是**它自己**，
 * 点一下原地转圈。⇒ **整档去掉，标签行那一整条也去掉**（只剩一格的标签条没有可选项可做），
 * 页面直接列这个项目里的资产。
 *
 * ★ 去掉的三样，各自的去处：
 * - 「创作页」那一格 ＋ 它那张自指卡 —— **不重建**（用户要的就是去掉它）；
 * - 标签行 —— **不重建**（只有一格的分段控件）⇒ 那两枚埋点锚
 *   `project-detail.tabs` / `project-detail.tab` **随之下线**（无对相）；
 * - 标签气泡里那句 `project.tabs.localAssetsInfo` —— **改挂区头的 ⓘ**，文字一字未动
 *   （`PROJECT_ASSETS_INFO`，记录在 `projectDetailConstants.ts`）。
 *
 * ## 与本仓模型的差（整表在 `projectDetailConstants.ts` 头注）
 *
 * - **「打开」这一跳随自指卡一起去掉过**：那张自指卡上带一颗「打开」＝换画布
 *   （`POST /api/projects/switch`）。卡没了 ⇒ 当时这一跳在这儿也没了。
 *   ★ **更正（P-128）**：详情页补了「打开画布」（面板自己 `switchProject`，
 *   成功后页级导航进工作台），换画布入口不再只在列表页。
 * - **点资产＝新标签取原件**（照搜索那包已立的同例 `search/CanvasSearchOverlay.tsx` 的
 *   `handleNavigateFile`：`window.open(url, "_blank", "noopener,noreferrer")`）。
 *   本页用**锚**（`<a target="_blank" rel="noopener noreferrer">`）而不是 `window.open`：
 *   同样的到达，外加键盘/中键/右键"新标签打开"都在（本仓跑在浏览器里，
 *   没有"用系统默认程序打开"那种桌面能力，对应物就是新标签）。
 *
 * ## 三态与"取不到这一格"
 *
 * 项目名单读不出来 ⇒ 错误行 ＋ 重试（与 `ProjectsPanel` 同一把标准，不静默）；
 * 读出来但**名单里没有这一格** ⇒ 回项目库（`console.warn` 之后回调；
 * 本文件在**同一个 effect 里** warn ＋ 回调，主体不渲染）。
 *
 * 资产那一发**另算**：它挂了**不是**整页的失败（面包屑与项目名还在）⇒
 * 落区内的失败态（`role="alert"` ＋ 重试）。
 */

import { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  ChevronRight,
  Inbox,
  Info,
  RefreshCw,
  TriangleAlert,
} from "lucide-react";

import {
  PreviewFallback,
  PreviewFrame,
  PreviewImage,
  type PreviewKind,
} from "../components/preview-slot";
import { FailureDetail } from "../components/state-panel";
import { filesFailureCopyWithDetail, type FailureDisplay } from "../canvas/errorCopy";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "../components/ui/breadcrumb";
import { Button } from "../components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "../components/ui/tooltip";
import { FILE_PANEL_EMPTY_HINT, FILE_TYPE_BY_EXTENSION } from "../files/filesConstants";
import { localFileUrl } from "../files/filesApi";
import type { ScannedMediaFile } from "../files/filesApi";
import { localVideoThumbnailUrl } from "../preview/previewApi";
import { ProjectMediaApiError } from "./projectMediaApi";
import {
  PROJECT_ASSETS_CARD_ID,
  PROJECT_ASSETS_CARD_TEST_ID,
  PROJECT_ASSETS_EMPTY_TEST_ID,
  PROJECT_ASSETS_EMPTY_TITLE,
  PROJECT_ASSETS_ERROR_TEST_ID,
  PROJECT_ASSETS_ERROR_TITLE,
  PROJECT_ASSETS_GRID_TEST_ID,
  PROJECT_ASSETS_INFO,
  PROJECT_ASSETS_PAGE_SIZE,
  PROJECT_ASSETS_PANEL_ID,
  PROJECT_ASSETS_REFRESH_ID,
  PROJECT_ASSETS_REFRESH_LABEL,
  PROJECT_ASSETS_TEST_ID,
  PROJECT_ASSETS_TITLE,
  PROJECT_ASSETS_TRUNCATED_HINT,
  PROJECT_ASSETS_TRUNCATED_TEST_ID,
  PROJECT_DETAIL_BREADCRUMB_CURRENT_ID,
  PROJECT_DETAIL_BREADCRUMB_CURRENT_TEST_ID,
  PROJECT_DETAIL_BREADCRUMB_ID,
  PROJECT_DETAIL_BREADCRUMB_ROOT_ID,
  PROJECT_DETAIL_OPEN_CANVAS_ID,
  PROJECT_DETAIL_OPEN_CANVAS_LABEL,
  PROJECT_DETAIL_PANEL_TEST_ID,
} from "./projectDetailConstants";
import {
  PROJECTS_ENTRY_LABEL,
  PROJECTS_GRID_TEMPLATE_COLUMNS,
  PROJECTS_LOADING_LABEL,
  PROJECTS_RETRY_LABEL,
  type ProjectRow,
} from "./projectConstants";
import type { ProjectsClientLike } from "./projectsApi";

/** `scan-media` 的窄口 ——本文件只调这一条（`FilesClient` 二十来条，收窄＝夹具与替身都轻）。 */
export interface ProjectMediaClientLike {
  scanMedia(
    directory: string,
    limit?: number,
    signal?: AbortSignal,
  ): Promise<{ files: ScannedMediaFile[] }>;
}

/** 资产大类 ——五个桶：`scan-media` 只回媒体三类（后端的 `SCAN_MEDIA_EXTENSIONS`），
 * 认不出的扩展名落 `other`（走通用文件图标，**不是**不渲染）。 */
type AssetKind = "image" | "video" | "audio" | "other";

/** 一类一张图标 ——统一交给共享件 `PreviewFallback`
 * （它按 `PreviewKind` 出 image/video/audio/file 四支图标）。
 * 本表只做业务 `AssetKind` → 共享 `PreviewKind` 的一跳，不再各自维护一套 lucide 图标。 */
const ASSET_PREVIEW_KIND: Readonly<Record<AssetKind, PreviewKind>> = {
  image: "image",
  video: "video",
  audio: "audio",
  other: "file",
};

/** 进缩略图槽的类型 ——卡片预览统一（笔记第 1.3 节/第 6.3 节）的口径。
 *
 * 图片走 `/api/local-file?w=`（Pillow 缩略图）；视频走**本仓新增**的
 * `/api/local-video-thumbnail?path=&dir=`（绝对路径抽帧，`dir` 包含判）；
 * 音频仍不出图（笔记第 5 节修正 2：给音频抽帧没有语义）。
 * 两类都经 `PreviewImage` 自动追加 `w`（`THUMBNAIL_WIDTH_SUPPORTED=true`）。 */
const THUMBNAIL_MEDIA_KINDS: ReadonlySet<string> = new Set(["image", "video"]);

/** 上屏用的一条资产（`scan-media` 的一行 ⇒ 这一件）。 */
interface ProjectAsset {
  readonly name: string;
  /** 盘上全路径 ——只进卡的 `title`（悬停看得见；上屏那一行是名字，同 `ProjectCard` 的目录行）。 */
  readonly absolutePath: string;
  /** `<a href>` 直接吃的地址（`/api/local-file?path=`，原件字节）。 */
  readonly href: string;
  readonly kind: AssetKind;
  /** 卡上次行：扩展名大写（本口回体里没有文件大小 ——见 Constants 头注）。 */
  readonly extension: string;
}

/** 扩展名 ⇒ 业务类型；认不出 ⇒ `other`。 */
function assetKindOf(name: string): AssetKind {
  const dot = name.lastIndexOf(".");
  if (dot < 0) return "other";
  const kind = FILE_TYPE_BY_EXTENSION[name.slice(dot).toLowerCase()];
  return kind === "image" || kind === "video" || kind === "audio" ? kind : "other";
}

/** 回体一行 ⇒ 上屏一件（**纯函数**：扩展名、类型、地址三条都在这儿定）。 */
export function toProjectAsset(file: ScannedMediaFile, baseUrl: string): ProjectAsset {
  const dot = file.name.lastIndexOf(".");
  return {
    name: file.name,
    absolutePath: file.absolutePath,
    href: localFileUrl(file.absolutePath, baseUrl),
    kind: assetKindOf(file.name),
    // 没有扩展名 ⇒ 次行留空（不是编一个占位串）：卡上少一行，好过多一行假话。
    extension: dot < 0 ? "" : file.name.slice(dot + 1).toUpperCase(),
  };
}

/** 这一格是不是名单里的那一格。**路径按大小写不敏感比**：
 * 同一个目录在两边可能一个来自路由（地址栏原样）一个来自后端（`str(path)`），
 * Windows 上 `D:\根` 与 `d:\根` 是同一个目录——严格相等会把用户挡在"回列表"那一格。 */
function isSameProjectDir(left: string, right: string): boolean {
  return (
    left.trim().replace(/[\\/]+$/, "").toLowerCase() ===
    right.trim().replace(/[\\/]+$/, "").toLowerCase()
  );
}

export interface ProjectDetailPanelProps {
  /** 列表口（找这一格）。 */
  readonly client: ProjectsClientLike;
  /** 资产口（`GET /api/files/scan-media?dir=&limit=`）。 */
  readonly media: ProjectMediaClientLike;
  /** `/api/local-file` 的基址（`localFileUrl` 第二参；与页里其它客户端同源）。 */
  readonly baseUrl: string;
  /** 路由第二段＝这一格的目录（`useHashRoute().param`）。 */
  readonly projectDir: string;
  /** 回项目库（面包屑根；也是"取不到这一格"时的落点）。 */
  readonly onBackToProjects: () => void;
  /** 打开画布（P-128）：本文件先 switchProject，成功后由页级导航进工作台。
   * 不传给旧注入方＝不摆这颗钮（与 `ProjectsPanel.onOpenDetail` 同一把标准）。 */
  readonly onOpenCanvas?: () => void;
}

type DetailState =
  | { kind: "loading" }
  | { kind: "ready"; row: ProjectRow | null }
  | { kind: "failed"; message: string };

type AssetsState =
  | { kind: "loading" }
  | { kind: "ready"; assets: readonly ProjectAsset[]; truncated: boolean }
  /** P-393：`copy` 是「中文主文案＋折叠详情」——后端英文原串只进详情。 */
  | { kind: "failed"; copy: FailureDisplay };

/** 一张资产卡 ——版式：4:3 媒体槽（`bg-muted`）＋ 槽底一条 hairline ＋ 槽外两行字。
 * 分工（媒体槽／题／说明各归各件）参照 shadcn `empty` 官方件，
 * **尺寸与颜色一律取本仓 token**（工具给骨架，项目契约是皮）。 */
function AssetCard({
  asset,
  projectDir,
}: {
  asset: ProjectAsset;
  projectDir: string;
}) {
  const previewKind = ASSET_PREVIEW_KIND[asset.kind];
  const showThumbnail = THUMBNAIL_MEDIA_KINDS.has(asset.kind);
  // 视频绝对路径不能直接吃 `/api/thumbnail`（它只吃工作区相对路径）；走新口的
  // `dir` 包含判（`path` 必须在 `projectDir` 内）。图片仍走 `/api/local-file`。
  const previewSrc =
    asset.kind === "video"
      ? localVideoThumbnailUrl(asset.absolutePath, projectDir)
      : asset.href;
  return (
    <li className="min-w-0">
      <a
        href={asset.href}
        target="_blank"
        rel="noopener noreferrer"
        title={asset.absolutePath}
        data-testid={PROJECT_ASSETS_CARD_TEST_ID}
        data-action-ui-id={PROJECT_ASSETS_CARD_ID}
        // `text-foreground no-underline` 两件**不是装饰**：本仓刻意不引 Tailwind preflight
        // （`theme.css` 头注 :8-12），裸 `<a>` 会吃 UA 的蓝字＋下划线（同坑同例＝
        // `ProjectCard.tsx` 头注里那两颗裸 `<button>` 吃到的灰框灰底）。
        className="flex h-full min-w-0 cursor-pointer flex-col overflow-hidden rounded-lg border border-border bg-card text-foreground no-underline transition-colors duration-150 hover:border-foreground/20 focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
      >
        {/* 卡片预览统一：比例从 4:3 改 1:1（笔记第 5 节修正 4：项目资产的网格卡
            用 `aspect-square`）。失败兜底由 `PreviewImage` 收口，
            不再自己维护 `failed` state。 */}
        <PreviewFrame
          ratio="1/1"
          className="w-full shrink-0 border-b border-border"
        >
          {showThumbnail ? (
            <PreviewImage
              src={previewSrc}
              displayWidth={240}
              objectFit="cover"
              // 这张卡的 `alt` **不能给空串**：`ProjectDetailPanel.test.tsx` 把
              // “图片这一格”钉成 `role="img"` 且 `alt === 文件名`（空 alt 会变成
              // presentation，`getAllByRole("img")` 当场数不到）。笔记第 6.3 节 的
              // “卡内 alt=''”在这里让位于现有钉子；其余卡（主体/附件/记忆）仍给空。
              alt={asset.name}
              fallback={<PreviewFallback kind={previewKind} />}
            />
          ) : (
            <PreviewFallback kind={previewKind} />
          )}
        </PreviewFrame>
        <span className="flex min-w-0 flex-col gap-0.5 p-3">
          <span className="truncate text-[13px]">{asset.name}</span>
          <span className="truncate text-[11px] text-muted-foreground">{asset.extension}</span>
        </span>
      </a>
    </li>
  );
}

/** 空态 ——形制：虚线框 ＋ 圆形图标槽 ＋ 题 ＋ 说明。
 * 说明那句**借本仓既有的 `fileExplorer.localStorageHint`**（"生成的文件会显示在这里。"，
 * `files/filesConstants.ts` 的 `FILE_PANEL_EMPTY_HINT`，同仓不造第二个说法）——
 * "上传文件或新建文件夹"那两颗钮本仓**没有**（后端无此口）⇒ 不照那句话贴
 * （照原句贴＝指向不存在的动作）。 */
function AssetsEmptyState() {
  return (
    <div
      data-testid={PROJECT_ASSETS_EMPTY_TEST_ID}
      role="status"
      aria-live="polite"
      className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-border/70 px-4 py-14 text-center"
    >
      <span
        aria-hidden="true"
        className="flex size-11 items-center justify-center rounded-full bg-muted text-muted-foreground"
      >
        <Inbox size={20} strokeWidth={1.5} />
      </span>
      <div className="flex flex-col gap-1">
        <p className="text-[14px] font-medium text-foreground">{PROJECT_ASSETS_EMPTY_TITLE}</p>
        <p className="max-w-sm text-[11px] text-muted-foreground">{FILE_PANEL_EMPTY_HINT}</p>
      </div>
    </div>
  );
}

/** 失败态 ——形制：`role="alert"` ＋ 原句 ＋ 重试。
 *
 * P-393：主句用人话；原码/英文原串收进「查看详情」的折叠（默认收起）。 */
function AssetsErrorState({
  message,
  detail,
  onRetry,
}: {
  message: string;
  detail?: string;
  onRetry: () => void;
}) {
  return (
    <div
      data-testid={PROJECT_ASSETS_ERROR_TEST_ID}
      role="alert"
      className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-border/70 px-4 py-14 text-center"
    >
      <span
        aria-hidden="true"
        className="flex size-11 items-center justify-center rounded-full bg-muted text-muted-foreground"
      >
        <TriangleAlert size={20} strokeWidth={1.5} />
      </span>
      <div className="flex flex-col gap-1">
        <p className="text-[14px] font-medium text-foreground">{PROJECT_ASSETS_ERROR_TITLE}</p>
        <p className="max-w-md text-[11px] text-muted-foreground">{message}</p>
        <FailureDetail
          detail={detail}
          testId={detail === undefined ? undefined : `${PROJECT_ASSETS_ERROR_TEST_ID}-detail`}
        />
      </div>
      <Button type="button" variant="secondary" onClick={onRetry}>
        {PROJECTS_RETRY_LABEL}
      </Button>
    </div>
  );
}

export function ProjectDetailPanel({
  client,
  media,
  baseUrl,
  projectDir,
  onBackToProjects,
  onOpenCanvas,
}: ProjectDetailPanelProps) {
  const [state, setState] = useState<DetailState>({ kind: "loading" });
  const [assetsState, setAssetsState] = useState<AssetsState>({ kind: "loading" });
  /** 资产那一发在飞 ——只用来转刷新钮的圈；**不清空已有名单**
   * （`loading && nodes.length === 0` 才让位给骨架）。 */
  const [refreshing, setRefreshing] = useState(false);
  // P-128：详情页「打开画布」的进行态与失败句（失败不许静默）。
  const [openingCanvas, setOpeningCanvas] = useState(false);
  const [openCanvasError, setOpenCanvasError] = useState("");
  // 重发那一发的扳机：刷新钮与失败态那颗重试都拨它（拨一次＝重跑下面那个 effect）。
  const [reloadToken, setReloadToken] = useState(0);

  const load = useCallback(async () => {
    setState({ kind: "loading" });
    try {
      const result = await client.listProjects();
      setState({
        kind: "ready",
        row: result.projects.find((row) => isSameProjectDir(row.dir, projectDir)) ?? null,
      });
    } catch (error) {
      // 失败**不静默**（工程规范 #7）：状态行给后端那句话，或者网络层那句话。
      setState({ kind: "failed", message: error instanceof Error ? error.message : String(error) });
    }
  }, [client, projectDir]);

  useEffect(() => {
    void load();
  }, [load]);

  const row = state.kind === "ready" ? state.row : null;

  // 取不到这一格 ⇒ 回项目库（日志不静默）。
  useEffect(() => {
    if (state.kind !== "ready" || row) return;
    console.warn("[project-detail] redirect: project missing", { projectDir });
    onBackToProjects();
  }, [state.kind, row, projectDir, onBackToProjects]);

  // 资产那一发：拿这一格的目录问 `scan-media`。
  // **多发一条**（`PAGE_SIZE + 1`）当截断哨——回满还多 ⇒ 说明下面还有，区底明说一句。
  useEffect(() => {
    // 还没有这一格（加载中／正在跳回列表）⇒ 什么都别做。
    if (!row) return;
    let cancelled = false;
    setRefreshing(true);
    void (async () => {
      try {
        const result = await media.scanMedia(row.dir, PROJECT_ASSETS_PAGE_SIZE + 1);
        if (cancelled) return;
        const assets = result.files.map((file) => toProjectAsset(file, baseUrl));
        setAssetsState({
          kind: "ready",
          assets: assets.slice(0, PROJECT_ASSETS_PAGE_SIZE),
          truncated: assets.length > PROJECT_ASSETS_PAGE_SIZE,
        });
      } catch (error) {
        if (cancelled) return;
        // 拿不到资产**不静默**：原句上屏 ＋ 一颗重试。
        // P-393：已知码→中文、未知码→兜底；英文原串只进「查看详情」。
        const fromApi = error instanceof ProjectMediaApiError;
        setAssetsState({
          kind: "failed",
          copy: filesFailureCopyWithDetail({
            code: fromApi ? error.code : undefined,
            message: error instanceof Error ? error.message : String(error),
            fromApi,
          }),
        });
      } finally {
        if (!cancelled) setRefreshing(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [row, media, baseUrl, reloadToken]);

  const reloadAssets = useCallback(() => setReloadToken((previous) => previous + 1), []);

  // P-128：详情页也能直接进画布。先走同一条 `POST /api/projects/switch`，
  // 成功后才导航；失败把后端原句上屏，不静默停在原页。
  const openCanvas = useCallback(async () => {
    if (openingCanvas) return;
    setOpeningCanvas(true);
    setOpenCanvasError("");
    try {
      await client.switchProject(projectDir);
      onOpenCanvas?.();
    } catch (error) {
      setOpenCanvasError(error instanceof Error ? error.message : String(error));
    } finally {
      setOpeningCanvas(false);
    }
  }, [client, projectDir, onOpenCanvas, openingCanvas]);

  if (state.kind === "failed") {
    return (
      <div className="py-6 text-center text-[12px] text-muted-foreground">
        <p data-testid="project-detail-error">{state.message}</p>
        <Button type="button" variant="secondary" className="mt-3" onClick={() => void load()}>
          {PROJECTS_RETRY_LABEL}
        </Button>
      </div>
    );
  }

  // 加载中、以及"取不到这一格"（正在跳回列表）——都不渲染主体。
  if (!row) {
    return state.kind === "loading" ? (
      <p className="py-6 text-center text-[12px] text-muted-foreground">{PROJECTS_LOADING_LABEL}</p>
    ) : null;
  }

  return (
    <section
      data-testid={PROJECT_DETAIL_PANEL_TEST_ID}
      className="flex min-h-0 flex-1 flex-col overflow-hidden"
    >
      {/* 面包屑条——根钮上的返回箭头悬停才展开，动效类见下。 */}
      <div
        data-action-ui-id={PROJECT_DETAIL_BREADCRUMB_ID}
        className="flex shrink-0 items-center gap-2 border-b border-border px-4 py-2.5"
      >
        <Breadcrumb>
          <BreadcrumbList>
            <BreadcrumbItem>
              <BreadcrumbLink asChild>
                <button
                  type="button"
                  data-action-ui-id={PROJECT_DETAIL_BREADCRUMB_ROOT_ID}
                  onClick={onBackToProjects}
                  className="group flex h-8 cursor-pointer items-center rounded-lg border-0 bg-transparent text-[14px] text-muted-foreground transition-colors hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                >
                  <span
                    aria-hidden="true"
                    className="flex w-0 items-center overflow-hidden opacity-0 transition-all duration-150 group-hover:mr-1.5 group-hover:w-4 group-hover:opacity-100"
                  >
                    <ArrowLeft size={14} strokeWidth={1.5} />
                  </span>
                  {PROJECTS_ENTRY_LABEL}
                </button>
              </BreadcrumbLink>
            </BreadcrumbItem>
            <BreadcrumbSeparator>
              <ChevronRight size={14} strokeWidth={1.5} className="text-muted-foreground/40" />
            </BreadcrumbSeparator>
            <BreadcrumbItem>
              <BreadcrumbPage
                data-action-ui-id={PROJECT_DETAIL_BREADCRUMB_CURRENT_ID}
                data-testid={PROJECT_DETAIL_BREADCRUMB_CURRENT_TEST_ID}
                className="min-w-0 truncate text-[14px] font-semibold"
              >
                {row.name}
              </BreadcrumbPage>
            </BreadcrumbItem>
          </BreadcrumbList>
        </Breadcrumb>
        {onOpenCanvas && (
          <Button
            type="button"
            variant="secondary"
            className="ml-auto h-8"
            data-action-ui-id={PROJECT_DETAIL_OPEN_CANVAS_ID}
            disabled={openingCanvas}
            onClick={() => void openCanvas()}
          >
            {PROJECT_DETAIL_OPEN_CANVAS_LABEL}
          </Button>
        )}
      </div>

      {openCanvasError && (
        <p
          role="alert"
          data-testid="project-detail-open-error"
          className="border-b border-border px-4 py-1.5 text-[12px] text-destructive"
        >
          {openCanvasError}
        </p>
      )}

      {/* 资产区——区头（左：区名 ⓘ；右：刷新）＋ 网格/三态。 */}
      <div
        data-action-ui-id={PROJECT_ASSETS_PANEL_ID}
        data-testid={PROJECT_ASSETS_TEST_ID}
        className="flex min-h-0 flex-1 flex-col"
      >
        <div className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-border px-4">
          <span className="flex min-w-0 items-center gap-1.5 text-[14px] font-medium">
            {PROJECT_ASSETS_TITLE}
            {/* ⓘ 挂在外层 span 上（气泡挂触发器外层）。 */}
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="inline-flex cursor-help">
                  <Info size={14} strokeWidth={2.25} aria-hidden="true" className="opacity-60" />
                </span>
              </TooltipTrigger>
              <TooltipContent side="bottom" className="max-w-64">
                {PROJECT_ASSETS_INFO}
              </TooltipContent>
            </Tooltip>
          </span>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={PROJECT_ASSETS_REFRESH_LABEL}
            data-action-ui-id={PROJECT_ASSETS_REFRESH_ID}
            onClick={reloadAssets}
          >
            <RefreshCw size={15} className={refreshing ? "animate-spin" : undefined} />
          </Button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
          {assetsState.kind === "failed" ? (
            <AssetsErrorState
              message={assetsState.copy.text}
              detail={assetsState.copy.detail}
              onRetry={reloadAssets}
            />
          ) : assetsState.kind === "ready" && assetsState.assets.length > 0 ? (
            <>
              <ul
                data-testid={PROJECT_ASSETS_GRID_TEST_ID}
                className="grid gap-3"
                style={{ gridTemplateColumns: PROJECTS_GRID_TEMPLATE_COLUMNS }}
              >
                {assetsState.assets.map((asset) => (
                  <AssetCard
                    key={asset.href}
                    asset={asset}
                    projectDir={projectDir}
                  />
                ))}
              </ul>
              {assetsState.truncated && (
                // 截断**不静默**（工程规范 #7）：到上限时明说一句，别让用户以为这就是全部。
                <p
                  data-testid={PROJECT_ASSETS_TRUNCATED_TEST_ID}
                  className="pt-3 text-center text-[11px] text-muted-foreground"
                >
                  {PROJECT_ASSETS_TRUNCATED_HINT}
                </p>
              )}
            </>
          ) : assetsState.kind === "loading" || refreshing ? (
            // `kind === "loading"` 那一支是**首帧**（第一发还没发出去）：不判它，
            // 会闪一下"空态"再跳到名单（真机上就是一闪）。
            <p className="py-6 text-center text-[12px] text-muted-foreground">{PROJECTS_LOADING_LABEL}</p>
          ) : (
            <AssetsEmptyState />
          )}
        </div>
      </div>
    </section>
  );
}
