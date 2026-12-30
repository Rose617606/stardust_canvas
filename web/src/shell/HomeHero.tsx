/** 首页 Hero（P-408）—— 版式基线的左右 5:7 骨架，两个模式（日常返回／首次启动）。
 *
 * 右侧不是通用插画：**真实项目媒材**（项目目录 scan-media 读回的图片/视频）放在
 * 图片卡与成片卡里；没有媒材就只留提示词卡与信号线（版式说明「没有真实数据
 * 就降级为简洁起步面」）。提示词那句是样张固定文案（不是伪造的项目数据）。
 */

import { ArrowRight, Check, FileText, Image as ImageIcon, Play, Sparkles } from "lucide-react";

import { Button } from "../components/ui/button";
import { Card } from "../components/ui/card";
import type { ScannedMediaFile } from "../files/filesApi";
import {
  HOME_CONTINUE_LABEL,
  HOME_FIRST_DESCRIPTION,
  HOME_FIRST_EYEBROW,
  HOME_FIRST_META,
  HOME_FIRST_TITLE,
  HOME_LAST_OPENED_PREFIX,
  HOME_LOCAL_SAVED_SUFFIX,
  HOME_NEW_PROJECT_LABEL,
  HOME_RETURN_DESCRIPTION,
  HOME_RETURN_EYEBROW_PREFIX,
  HOME_RETURN_TITLE_LINE_1,
  HOME_RETURN_TITLE_LINE_2,
  HOME_SCENE_IMAGE_HEAD,
  HOME_SCENE_LABEL,
  HOME_SCENE_LINE_PATH,
  HOME_SCENE_OUTPUT_STATUS,
  HOME_SCENE_OUTPUT_SUFFIX,
  HOME_SCENE_PROMPT_HEAD,
  HOME_SCENE_PROMPT_TEXT,
  HOME_TESTIDS,
  HOME_TRY_CANVAS_LABEL,
  HOME_VIEW_PROJECT_LABEL,
} from "./homePageConstants";
import { previewSourceOf } from "./homeMedia";
import { formatHomeAbsoluteTimestamp } from "./homeTime";

export interface HomeHeroProps {
  readonly mode: "return" | "first";
  readonly projectName: string;
  readonly updatedAt: number;
  readonly imageMedia: ScannedMediaFile | null;
  readonly outputMedia: ScannedMediaFile | null;
  readonly projectDir: string;
  readonly baseUrl: string;
  readonly onContinue: () => void;
  readonly onViewProject: () => void;
  readonly onNewProject: () => void;
  readonly onTryCanvas: () => void;
}

/** 场景卡上的媒体图；没有可画的图就整张卡不出现（不画假图）。 */
function SceneImage({ file, projectDir, baseUrl, className }: {
  readonly file: ScannedMediaFile;
  readonly projectDir: string;
  readonly baseUrl: string;
  readonly className: string;
}) {
  const source = previewSourceOf(file, projectDir, baseUrl);
  if (source === null) return null;
  return <img src={source} alt={file.name} loading="lazy" className={className} />;
}

export function HomeHero({
  mode,
  projectName,
  updatedAt,
  imageMedia,
  outputMedia,
  projectDir,
  baseUrl,
  onContinue,
  onViewProject,
  onNewProject,
  onTryCanvas,
}: HomeHeroProps) {
  const isReturn = mode === "return";
  const openedAt = isReturn ? formatHomeAbsoluteTimestamp(updatedAt) : "";
  // 读不出更新时间就不画这一格（显示 1970 是撒谎）；「本地项目已保存」仍然成立。
  const metaText = isReturn
    ? openedAt === ""
      ? HOME_LOCAL_SAVED_SUFFIX.trim()
      : `${HOME_LAST_OPENED_PREFIX}${openedAt}${HOME_LOCAL_SAVED_SUFFIX}`
    : HOME_FIRST_META;

  return (
    <div
      data-testid={HOME_TESTIDS.hero}
      className="grid grid-cols-1 border-b border-border min-[821px]:min-h-[430px] min-[821px]:grid-cols-[5fr_7fr]"
    >
      {/* 版式基线的响应式断点：≤1120 时拍成 32px 内边距 + 30px 标题；≤820 才单列。
          用 min/max 任意断点而不是 Tailwind 的 lg(1024)，否则 1024 视口会按桌面档排。 */}
      <div className="flex flex-col justify-center px-6 py-10 min-[821px]:p-8 min-[1121px]:p-12">
        <div
          data-testid={HOME_TESTIDS.heroEyebrow}
          className="flex items-center gap-1.5 font-sans text-[11px] font-semibold text-accent-ink"
        >
          {/* 「当前项目」是**当前态**标记：按 UX-13 用信号橙（选中/当前那一族），
              不用品牌橙——品牌橙只归 Logo/品牌图形/完成时刻星光（themeColorRoles 契约）。 */}
          <Sparkles className="size-3.5 text-signal-orange" aria-hidden="true" />
          {isReturn ? `${HOME_RETURN_EYEBROW_PREFIX}${projectName}` : HOME_FIRST_EYEBROW}
        </div>

        <h1
          data-testid={HOME_TESTIDS.heroTitle}
          className="mt-4 max-w-[420px] font-sans text-[36px] leading-[1.16] font-semibold tracking-[-0.035em] text-foreground max-[1120px]:text-[30px]"
        >
          {isReturn ? (
            <>
              <span className="block">{HOME_RETURN_TITLE_LINE_1}</span>
              <span className="block">{HOME_RETURN_TITLE_LINE_2}</span>
            </>
          ) : (
            HOME_FIRST_TITLE
          )}
        </h1>

        <p
          data-testid={HOME_TESTIDS.heroDescription}
          className="mt-4 max-w-[400px] font-sans text-[13px] leading-[1.7] text-muted-foreground"
        >
          {isReturn ? HOME_RETURN_DESCRIPTION : HOME_FIRST_DESCRIPTION}
        </p>

        <div className="mt-6 flex items-center gap-2.5">
          <Button
            type="button"
            className="h-9 px-4 text-[13px]"
            data-action-ui-id={isReturn ? "home-continue" : "home-new-project"}
            onClick={isReturn ? onContinue : onNewProject}
          >
            {isReturn ? HOME_CONTINUE_LABEL : HOME_NEW_PROJECT_LABEL}
            <ArrowRight className="size-4" aria-hidden="true" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="h-9 px-4 text-[13px]"
            data-action-ui-id={isReturn ? "home-view-project" : "home-try-canvas"}
            onClick={isReturn ? onViewProject : onTryCanvas}
          >
            {isReturn ? HOME_VIEW_PROJECT_LABEL : HOME_TRY_CANVAS_LABEL}
          </Button>
        </div>

        <div
          data-testid={HOME_TESTIDS.heroMeta}
          className="mt-4 flex items-center gap-2 font-sans text-[11px] text-muted-foreground"
        >
          {isReturn ? (
            <span className="size-1.5 rounded-full bg-success" aria-hidden="true" />
          ) : (
            <Check className="size-3.5" aria-hidden="true" />
          )}
          {metaText}
        </div>
      </div>

      <div
        data-testid={HOME_TESTIDS.heroScene}
        role="img"
        aria-label="素材经画布连接成作品的示意"
        className="relative min-h-[360px] overflow-hidden bg-bed bg-[radial-gradient(var(--dot)_1px,transparent_1px)] [background-size:18px_18px] min-[821px]:min-h-[430px]"
      >
        <span className="absolute left-[22px] top-[18px] flex items-center gap-1.5 font-sans text-[10px] text-muted-foreground">
          <span className="h-px w-3.5 bg-accent" aria-hidden="true" />
          {HOME_SCENE_LABEL}
        </span>

        <svg
          className="pointer-events-none absolute inset-0 size-full"
          viewBox="0 0 700 430"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <path
            d={HOME_SCENE_LINE_PATH}
            fill="none"
            strokeWidth="1.6"
            strokeDasharray="4 5"
            className="stroke-accent"
          />
          <circle cx="160" cy="220" r="4" className="fill-brand-orange" />
          <circle cx="340" cy="150" r="4" className="fill-brand-orange" />
          <circle cx="520" cy="290" r="5" className="fill-brand-orange" />
        </svg>

        <Card className="absolute left-[6%] top-[28%] w-[32%] gap-0 rounded-lg border-border bg-card py-0 pb-3 shadow-[var(--shadow-pop)]">
          <div className="flex items-center gap-1.5 border-b border-border px-2.5 py-2 font-sans text-[10px] font-medium">
            <FileText className="size-3.5 text-accent-ink" aria-hidden="true" />
            {HOME_SCENE_PROMPT_HEAD}
          </div>
          <p className="px-3 pt-2.5 font-sans text-[10px] leading-[1.6] text-muted-foreground">
            {HOME_SCENE_PROMPT_TEXT}
          </p>
        </Card>

        {imageMedia === null ? null : (
          <Card
            data-testid={HOME_TESTIDS.heroSceneImage}
            className="absolute left-[39%] top-[14%] w-[38%] gap-0 overflow-hidden rounded-lg border-border bg-card py-0 shadow-[var(--shadow-pop)]"
          >
            <div className="flex items-center gap-1.5 border-b border-border px-2.5 py-2 font-sans text-[10px] font-medium">
              <ImageIcon className="size-3.5 text-accent-ink" aria-hidden="true" />
              {HOME_SCENE_IMAGE_HEAD}
            </div>
            <SceneImage
              file={imageMedia}
              projectDir={projectDir}
              baseUrl={baseUrl}
              className="aspect-[16/10] w-full object-cover"
            />
          </Card>
        )}

        {outputMedia === null ? null : (
          <Card
            data-testid={HOME_TESTIDS.heroSceneOutput}
            className="absolute right-[4%] bottom-[10%] w-[40%] gap-0 overflow-hidden rounded-lg border-border bg-card py-0 shadow-[var(--shadow-pop)]"
          >
            <div className="relative">
              <SceneImage
                file={outputMedia}
                projectDir={projectDir}
                baseUrl={baseUrl}
                className="aspect-video w-full object-cover object-[50%_70%]"
              />
              <div className="absolute right-2.5 top-2.5 grid size-7 place-items-center rounded-full bg-black/80 text-white">
                <Play className="size-3.5" aria-hidden="true" />
              </div>
            </div>
            <div className="flex items-center justify-between px-2.5 py-2 font-sans text-[10px]">
              <strong className="font-medium">{`${projectName}${HOME_SCENE_OUTPUT_SUFFIX}`}</strong>
              <span className="text-success">{HOME_SCENE_OUTPUT_STATUS}</span>
            </div>
          </Card>
        )}
      </div>
    </div>
  );
}
