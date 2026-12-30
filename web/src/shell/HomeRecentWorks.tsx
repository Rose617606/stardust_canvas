/** 首页「最近作品」（P-408）—— **标题／时间／操作的卡**，不是缩略图墙。
 *
 * 第一张永远是当前项目（「ws · 当前画布／项目 · 今天 14:29／回到画布」），
 * 后面跟 `scan-media` 读回的真实媒材（项目目录）。媒材卡的操作按类型给：
 * 图片/视频＝继续编辑（进画布）、音频＝播放（用 `/api/local-file` 在浏览器里打开）。
 * 没有缩略图的媒材画音频波形/文字槽，**不做假图**。
 */

import type { ReactElement, ReactNode } from "react";
import { ArrowRight, FileText, Image as ImageIcon, LayoutDashboard, Play } from "lucide-react";

import { Button } from "../components/ui/button";
import { Card } from "../components/ui/card";
import { FailureState } from "../components/state-panel";
import type { FailureDisplay } from "../canvas/errorCopy";
import type { ScannedMediaFile } from "../files/filesApi";
import { PROJECTS_RETRY_LABEL, type ProjectRow } from "../projects/projectConstants";
import {
  HOME_AUDIO_WAVE_BAR_HEIGHTS,
  HOME_MEDIA_EDIT_ACTION,
  HOME_MEDIA_KIND_LABELS,
  HOME_MEDIA_OPEN_ACTION,
  HOME_MEDIA_PLAY_ACTION,
  HOME_PROJECT_CARD_ACTION,
  HOME_PROJECT_CARD_KIND_LABEL,
  HOME_PROJECT_CARD_TITLE_SUFFIX,
  HOME_RECENT_WORKS_DESCRIPTION,
  HOME_RECENT_WORKS_SECTION_LABEL,
  HOME_TESTIDS,
  HOME_VIEW_ALL_LABEL,
} from "./homePageConstants";
import { displayTitleOf, mediaKindOf, previewSourceOf } from "./homeMedia";
import { formatHomeRelativeTimestamp } from "./homeTime";

export interface HomeRecentWorksProps {
  readonly current: ProjectRow;
  readonly files: readonly ScannedMediaFile[];
  readonly projectDir: string;
  readonly baseUrl: string;
  /** 扫描失败的中文主文案＋折叠详情；null＝没失败。 */
  readonly scanError: FailureDisplay | null;
  readonly onRetry: () => void;
  readonly onOpenProject: () => void;
  readonly onEditFile: (file: ScannedMediaFile) => void;
  readonly onOpenFile: (file: ScannedMediaFile) => void;
  readonly onViewAll: () => void;
}

function AudioWave(): ReactElement {
  return (
    <div
      role="img"
      aria-label="音频波形"
      className="flex h-[70px] w-24 items-center justify-center gap-0.5 rounded-[5px] bg-secondary"
    >
      {HOME_AUDIO_WAVE_BAR_HEIGHTS.map((height, index) => (
        <i
          key={index}
          aria-hidden="true"
          className="block w-0.5 rounded-[2px] bg-muted-foreground"
          style={{ height }}
        />
      ))}
    </div>
  );
}

function Thumbnail({
  file,
  projectDir,
  baseUrl,
}: {
  readonly file: ScannedMediaFile;
  readonly projectDir: string;
  readonly baseUrl: string;
}) {
  const kind = mediaKindOf(file.name);
  if (kind === "audio") return <AudioWave />;
  const source = previewSourceOf(file, projectDir, baseUrl);
  if (source === null) {
    return (
      <div className="grid h-[70px] w-24 place-items-center rounded-[5px] bg-secondary text-muted-foreground">
        <FileText className="size-5" aria-hidden="true" />
      </div>
    );
  }
  return (
    <img
      src={source}
      alt={file.name}
      loading="lazy"
      className="h-[70px] w-24 rounded-[5px] object-cover"
    />
  );
}

/** 卡内操作：文字＋图标，样式照版式基线的 `.work-type`（10px signal-text）。 */
function CardAction({
  label,
  icon,
  onClick,
  actionId,
}: {
  readonly label: string;
  readonly icon: ReactNode;
  readonly onClick: () => void;
  readonly actionId: string;
}) {
  // Why `py-1`：基线是 10px 文字行，但可点区域按本仓桌面 24px 基线补到 ~22px，
  // 不靠"字小所以目标也小"（ui-ux-pro-max 的 touch-target 一条）。
  // Why active：P-339 要求 active 与 hover 可辨——按下改走前景色并收掉下划线；
  // 两者都只改绘制属性（颜色／text-decoration-line），不碰盒模型，不引发布局位移。
  return (
    <button
      type="button"
      data-action-ui-id={actionId}
      onClick={onClick}
      className="mt-2 inline-flex cursor-pointer items-center gap-1 rounded-sm border-0 bg-transparent px-0 py-1 font-sans text-[10px] text-accent-ink transition-colors duration-150 hover:underline active:text-foreground active:no-underline focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
    >
      {icon}
      {label}
    </button>
  );
}

export function HomeRecentWorks({
  current,
  files,
  projectDir,
  baseUrl,
  scanError,
  onRetry,
  onOpenProject,
  onEditFile,
  onOpenFile,
  onViewAll,
}: HomeRecentWorksProps) {
  // 项目卡的封面用当前项目里第一张有缩略图的媒材（真实产物）；没有就画画布图标槽。
  const projectCover = files.find((file) => previewSourceOf(file, projectDir, baseUrl) !== null) ?? null;
  const projectTime = formatHomeRelativeTimestamp(current.updatedAt);

  return (
    <section
      data-testid={HOME_TESTIDS.recentWorks}
      aria-labelledby="home-recent-works-heading"
      className="px-7 pt-6 pb-7"
    >
      <div className="mb-3.5 flex items-center justify-between gap-3">
        <div>
          <h2
            id="home-recent-works-heading"
            className="font-sans text-[14px] font-semibold text-foreground"
          >
            {HOME_RECENT_WORKS_SECTION_LABEL}
          </h2>
          <p className="mt-0.5 font-sans text-[11px] text-muted-foreground">
            {HOME_RECENT_WORKS_DESCRIPTION}
          </p>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          data-action-ui-id="home-view-all"
          onClick={onViewAll}
        >
          {HOME_VIEW_ALL_LABEL}
          <ArrowRight className="size-3.5" aria-hidden="true" />
        </Button>
      </div>

      {scanError === null ? null : (
        <div className="mb-3.5">
          <FailureState
            message={scanError.text}
            detail={scanError.detail}
            retryLabel={PROJECTS_RETRY_LABEL}
            onRetry={onRetry}
            testId={HOME_TESTIDS.recentWorksError}
          />
        </div>
      )}

      {/* 窄窗 @media(max-width:1120px)：recent-grid 收成 1 列；1121 起 3 列。 */}
      <div className="grid grid-cols-1 gap-3.5 min-[1121px]:grid-cols-3">
        <Card
          data-testid={HOME_TESTIDS.recentWorkCard}
          className="grid grid-cols-[96px_minmax(0,1fr)] gap-3 rounded-lg border-border bg-card p-2.5 shadow-none"
        >
          {projectCover === null ? (
            <div className="grid h-[70px] w-24 place-items-center rounded-[5px] bg-secondary text-muted-foreground">
              <LayoutDashboard className="size-6" aria-hidden="true" />
            </div>
          ) : (
            <Thumbnail file={projectCover} projectDir={projectDir} baseUrl={baseUrl} />
          )}
          <div className="min-w-0">
            <h3 className="truncate font-sans text-card-title font-[550] text-foreground">
              {`${current.name}${HOME_PROJECT_CARD_TITLE_SUFFIX}`}
            </h3>
            <p className="mt-1 font-sans text-[10px] text-muted-foreground">
              {projectTime === ""
                ? HOME_PROJECT_CARD_KIND_LABEL
                : `${HOME_PROJECT_CARD_KIND_LABEL} · ${projectTime}`}
            </p>
            <CardAction
              label={HOME_PROJECT_CARD_ACTION}
              icon={<LayoutDashboard className="size-3" aria-hidden="true" />}
              onClick={onOpenProject}
              actionId="home-recent-project-action"
            />
          </div>
        </Card>

        {files.map((file) => {
          const kind = mediaKindOf(file.name);
          const kindLabel = HOME_MEDIA_KIND_LABELS[kind] ?? HOME_MEDIA_KIND_LABELS.other;
          const time = file.mtimeMs === undefined ? "" : formatHomeRelativeTimestamp(file.mtimeMs);
          const isPlayable = kind === "audio" || kind === "other";
          return (
            <Card
              key={file.absolutePath}
              data-testid={HOME_TESTIDS.recentWorkCard}
              data-media-kind={kind}
              className="grid grid-cols-[96px_minmax(0,1fr)] gap-3 rounded-lg border-border bg-card p-2.5 shadow-none"
            >
              <Thumbnail file={file} projectDir={projectDir} baseUrl={baseUrl} />
              <div className="min-w-0">
                <h3 className="truncate font-sans text-card-title font-[550] text-foreground">
                  {displayTitleOf(file.name)}
                </h3>
                <p className="mt-1 font-sans text-[10px] text-muted-foreground">
                  {time === "" ? kindLabel : `${kindLabel} · ${time}`}
                </p>
                <CardAction
                  label={
                    isPlayable
                      ? kind === "audio"
                        ? HOME_MEDIA_PLAY_ACTION
                        : HOME_MEDIA_OPEN_ACTION
                      : HOME_MEDIA_EDIT_ACTION
                  }
                  icon={
                    isPlayable ? (
                      kind === "audio" ? (
                        <Play className="size-3" aria-hidden="true" />
                      ) : (
                        <FileText className="size-3" aria-hidden="true" />
                      )
                    ) : (
                      <ImageIcon className="size-3" aria-hidden="true" />
                    )
                  }
                  onClick={() => (isPlayable ? onOpenFile(file) : onEditFile(file))}
                  actionId={`home-recent-action-${kind}`}
                />
              </div>
            </Card>
          );
        })}
      </div>
    </section>
  );
}
