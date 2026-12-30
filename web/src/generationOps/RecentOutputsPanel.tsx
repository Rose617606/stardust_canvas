/** UX-10（第 5.6 节）：成片台「最近完成」面板。
 *
 * ## 数据从哪来（不造假）
 *
 * 当前项目目录的真实媒材（`GET /api/files/scan-media`）——与首页「最近作品」、
 * 项目详情页同一条口。**没有文件就只画空态**：不画数量、趋势、时长，也不拿
 * "队列里的任务"冒充"产物"。
 *
 * ## 四种状态各答一件事
 *
 * | 状态 | 答什么 |
 * |---|---|
 * | loading | 正在读（骨架，不画假数量） |
 * | failed | 读失败＋重试（**不与空态并存**——"连不上"不等于"没有产物"） |
 * | empty | 真实空态＋「回到工作台」（注入了动作才画） |
 * | ready | 真实文件网格：图片走 `/api/local-file`、视频走抽帧口、音频/其它文字槽（不做假图） |
 */

import { useCallback, useEffect, useState } from "react";
import { Inbox } from "lucide-react";

import { FailureState, LoadingState, StateEmpty } from "../components/state-panel";
import { Button } from "../components/ui/button";
import { filesFailureCopyWithDetail, type FailureDisplay } from "../canvas/errorCopy";
import { ProjectMediaApiError } from "../projects/projectMediaApi";
import { FILE_TYPE_BY_EXTENSION } from "../files/filesConstants";
import { localFileUrl, type ScannedMediaFile } from "../files/filesApi";
import { MediaFileDialog, type MediaFileViewerKind } from "../preview/MediaFileDialog";
import { localVideoThumbnailUrl } from "../preview/previewApi";
import type { ProjectMediaClientLike } from "../projects/ProjectDetailPanel";
import type { ProjectsClientLike } from "../projects/projectsApi";
import {
  RECENT_OUTPUTS_EMPTY_DESCRIPTION,
  RECENT_OUTPUTS_EMPTY_TITLE,
  RECENT_OUTPUTS_GO_WORKSPACE_LABEL,
  RECENT_OUTPUTS_GRID_CLASS,
  RECENT_OUTPUTS_LIMIT,
  RECENT_OUTPUTS_LOADING_LABEL,
  RECENT_OUTPUTS_OPEN_ACTION_LABEL,
  RECENT_OUTPUTS_RETRY_LABEL,
  RECENT_OUTPUTS_TESTIDS,
} from "./recentOutputsConstants";

/** 文件扩展名 → 媒体大类；与首页/资产页同一张表，不另写一份。 */
function mediaKindOf(fileName: string): string {
  const dot = fileName.lastIndexOf(".");
  const extension = dot >= 0 ? fileName.slice(dot).toLowerCase() : "";
  return FILE_TYPE_BY_EXTENSION[extension] ?? "other";
}

/** 查看器只认四档；扩展名表里的未知档归 `other`（由查看器给可见出口，不画假播放器）。 */
function viewerKindOf(fileName: string): MediaFileViewerKind {
  const kind = mediaKindOf(fileName);
  return kind === "image" || kind === "video" || kind === "audio" ? kind : "other";
}

type LoadState =
  | { kind: "loading" }
  /** P-393：`copy` 是「中文主文案＋折叠详情」——后端英文原串只进详情。 */
  | { kind: "failed"; copy: FailureDisplay }
  | { kind: "ready"; files: ScannedMediaFile[]; projectDir: string };

export interface RecentOutputsPanelProps {
  readonly projects: ProjectsClientLike;
  readonly media: ProjectMediaClientLike;
  readonly baseUrl: string;
  /** 「回到工作台」动作；不注入则不画该钮（与 UX-04 空态同一口径）。 */
  readonly onGoToWorkspace?: () => void;
  /** 首次读完后回报产物条数（供页签决定默认档）；失败不回报。 */
  readonly onLoaded?: (count: number) => void;
}

/** 一张产物卡：媒体槽＋文件名（title 给完整路径）。
 *  音频/其它没有可画的缩略图——画文字槽，**不做假图**（与首页同一裁决）。
 *
 *  P-451：**整张卡是一个按钮**——「点击也没有反应」。点开走共用查看器
 *  （`preview/MediaFileDialog`）；媒体槽本身只负责"看起来像什么"，不再承担交互。 */
function OutputTile({
  file,
  projectDir,
  baseUrl,
  onOpen,
}: {
  file: ScannedMediaFile;
  projectDir: string;
  baseUrl: string;
  onOpen: (file: ScannedMediaFile) => void;
}) {
  const kind = mediaKindOf(file.name);
  const source =
    kind === "video"
      ? localVideoThumbnailUrl(file.absolutePath, projectDir, baseUrl)
      : kind === "image"
        ? localFileUrl(file.absolutePath, baseUrl)
        : null;
  return (
    <li
      data-testid={RECENT_OUTPUTS_TESTIDS.item}
      data-media-kind={kind}
      title={file.absolutePath}
      className="min-w-0"
    >
      <button
        type="button"
        aria-label={`${RECENT_OUTPUTS_OPEN_ACTION_LABEL} ${file.name}`}
        onClick={() => onOpen(file)}
        className="group block w-full min-w-0 cursor-pointer rounded-md text-left focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        <div className="flex aspect-square w-full items-center justify-center overflow-hidden rounded-md border border-border bg-muted transition-colors group-hover:border-foreground/30">
          {source !== null ? (
            <img src={source} alt={file.name} loading="lazy" className="size-full object-cover" />
          ) : (
            <span className="font-sans text-[12px] text-muted-foreground">
              {kind === "audio" ? "音频" : "文件"}
            </span>
          )}
        </div>
        <p className="mt-1 truncate font-sans text-[12px] text-muted-foreground">{file.name}</p>
      </button>
    </li>
  );
}

export function RecentOutputsPanel({
  projects,
  media,
  baseUrl,
  onGoToWorkspace,
  onLoaded,
}: RecentOutputsPanelProps) {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [retryNonce, setRetryNonce] = useState(0);
  /** P-451：正在查看的产物（`null`＝查看器关着）。项目目录随卡一起记——视频封面口
   *  `local-video-thumbnail` 要 `dir` 做"允许根"（越界回 400），不能事后补猜。 */
  const [viewing, setViewing] = useState<{
    file: ScannedMediaFile;
    projectDir: string;
  } | null>(null);

  const load = useCallback(async (): Promise<void> => {
    setState({ kind: "loading" });
    try {
      const listed = await projects.listProjects();
      const current = listed.projects.find((item) => item.isCurrent) ?? listed.projects[0] ?? null;
      if (current === null) {
        // 没有当前项目 ⇒ 真实空态（不扫、不编）。
        setState({ kind: "ready", files: [], projectDir: "" });
        onLoaded?.(0);
        return;
      }
      const scanned = await media.scanMedia(current.dir, RECENT_OUTPUTS_LIMIT);
      const files = scanned.files.slice(0, RECENT_OUTPUTS_LIMIT);
      setState({ kind: "ready", files, projectDir: current.dir });
      onLoaded?.(files.length);
    } catch (error) {
      // 不静默（工程规范 #7）；失败不与空态并存。
      // P-393：已知码→中文、未知码→兜底；原码与英文原串只进「查看详情」。
      const fromApi = error instanceof ProjectMediaApiError;
      setState({
        kind: "failed",
        copy: filesFailureCopyWithDetail({
          code: fromApi ? error.code : undefined,
          message: error instanceof Error ? error.message : String(error),
          fromApi,
        }),
      });
    }
  }, [media, projects, onLoaded]);

  useEffect(() => {
    void load();
  }, [load, retryNonce]);

  if (state.kind === "loading") {
    return (
      <LoadingState
        label={RECENT_OUTPUTS_LOADING_LABEL}
        rows={2}
        testId={RECENT_OUTPUTS_TESTIDS.loading}
      />
    );
  }

  if (state.kind === "failed") {
    return (
      <FailureState
        message={state.copy.text}
        detail={state.copy.detail}
        retryLabel={RECENT_OUTPUTS_RETRY_LABEL}
        onRetry={() => setRetryNonce((value) => value + 1)}
        testId={RECENT_OUTPUTS_TESTIDS.error}
      />
    );
  }

  if (state.files.length === 0) {
    return (
      <StateEmpty
        icon={Inbox}
        title={RECENT_OUTPUTS_EMPTY_TITLE}
        description={RECENT_OUTPUTS_EMPTY_DESCRIPTION}
        action={
          onGoToWorkspace === undefined ? undefined : (
            <Button type="button" variant="secondary" size="sm" onClick={onGoToWorkspace}>
              {RECENT_OUTPUTS_GO_WORKSPACE_LABEL}
            </Button>
          )
        }
        testId={RECENT_OUTPUTS_TESTIDS.empty}
      />
    );
  }

  const viewingKind = viewing === null ? "other" : viewerKindOf(viewing.file.name);
  return (
    <>
      <ul data-testid={RECENT_OUTPUTS_TESTIDS.root} className={RECENT_OUTPUTS_GRID_CLASS}>
        {state.files.map((file) => (
          <OutputTile
            key={file.absolutePath}
            file={file}
            projectDir={state.projectDir}
            baseUrl={baseUrl}
            onOpen={(next) => setViewing({ file: next, projectDir: state.projectDir })}
          />
        ))}
      </ul>
      {/* 查看器：图片/视频/音频直接看/播；文本/其它给可见出口（组件内收口，见其头注）。 */}
      <MediaFileDialog
        open={viewing !== null}
        onClose={() => setViewing(null)}
        name={viewing?.file.name ?? ""}
        kind={viewingKind}
        src={viewing === null ? "" : localFileUrl(viewing.file.absolutePath, baseUrl)}
        poster={
          viewing !== null && viewingKind === "video"
            ? localVideoThumbnailUrl(viewing.file.absolutePath, viewing.projectDir, baseUrl)
            : undefined
        }
      />
    </>
  );
}
