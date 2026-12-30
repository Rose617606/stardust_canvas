/** 项目卡 ——列表页那张脸。
 *
 * ## 从哪来（**搬家，不是重写**）
 *
 * 这一张的 DOM 与类名来自 `ProjectsPanel.tsx` 里那张卡（定稿：
 * 封面位 `aspect-[4/3]` ＋ 名字行 ＋ 目录行 ＋ 右端「打开」），**一个类名都没改**。
 * 抽出来的缘由＝详情页当初也要用同一张脸（约定 #4：重复 >3 行必须抽取）。
 *
 * ## ★ 更正（删一条已死的口子，不是顺手改样子）
 *
 * 详情页**不再渲染这张卡**了：它那一级原有一条「创作页」档，装的**就是这一格自己**
 * （「去掉中间这层 把之前生成的资产显示出来不就好了」）⇒ 那一档连同这张卡
 * 一起撤掉，详情页改成直接列项目里的资产（`ProjectDetailPanel.tsx`）。
 * ⇒ 当初为它开的两处口子**只剩一处有主**：
 *
 * 1. ~~`cover` 槽（详情页传真缩略图~~ —— **已删**：唯一的消费者没了，留着就是
 * 一条没有主的口子，而它的头注还会继续撒谎说"详情页传缩略图"。真缩略图这一能力
 * 搬去了资产卡（`ProjectDetailPanel.tsx` 的 `AssetCard`，每张图一条），**没丢**。
 * 2. `onOpenDetail`：**留着**（列表页在用）。
 *
 * ★ 「打开」＝本仓既有的那一跳（`POST /api/projects/switch` 换画布）；不做"另开
 * 窗口"的入口。这条口径早在列表页就记录过，本文件照旧，不在此另立。
 */

import { Button } from "../components/ui/button";
import { ProjectCover } from "./ProjectCover";
import type { ProjectMediaClientLike } from "./ProjectDetailPanel";
import {
  PROJECT_DETAIL_ACTION_LABEL,
  PROJECT_DETAIL_ENTER_LABEL,
  PROJECTS_ROW_DETAIL_ID,
  PROJECTS_ROW_OPEN_ID,
} from "./projectDetailConstants";
import {
  PROJECTS_CURRENT_BADGE_LABEL,
  PROJECTS_OPEN_LABEL,
  PROJECTS_UPDATED_LABEL,
  formatProjectUpdatedAt,
  type ProjectRow,
} from "./projectConstants";

export interface ProjectCardProps {
  readonly row: ProjectRow;
  /** 动作行里那颗「详情」钮（P-128 起整卡＝「打开」，详情不再占整卡）。 */
  readonly onOpenDetail?: () => void;
  /** 「打开」那一跳（换画布）。 */
  readonly onOpen: () => void;
  readonly openDisabled?: boolean;
  /** 封面取数口（`scan-media` 窄口）。不传＝只画渐变兜底（单测/无媒体口宿主）。 */
  readonly media?: ProjectMediaClientLike;
  /** `/api/local-file` 的基址（与页里其它客户端同源）。 */
  readonly baseUrl?: string;
}

export function ProjectCard({
  row,
  onOpenDetail,
  onOpen,
  openDisabled,
  media,
  baseUrl,
}: ProjectCardProps) {
  // UX-12：最近更新时间＝真实 `updatedAt`；存量项目读不出（0）不画。
  const updatedLabel = formatProjectUpdatedAt(row.updatedAt);
  return (
    <li
      data-action-ui-id="projects-row"
      className={`relative flex min-w-0 flex-col overflow-hidden rounded-lg border border-border bg-card${
        // P-339 族 2：hover/active 的**可见**反馈落在卡根——
        // 悬停边框变浅，按下再换边框＋底色；覆盖层那两档只供巡检读 computed。
        onOpenDetail
          ? " transition-colors hover:border-foreground/20 active:border-ink-block/40 active:bg-secondary/20"
          : ""
      }`}
    >
      {/* 整卡／双击＝「打开」（P-128）：覆盖层压在最下面；
          动作行里的「详情」「打开」按钮都在 z-10，优先接住点击。
          P-339 族 2：补 hover/active 底色差（巡检只读控件自身的 computed
          style；可见反馈见卡根那层）。 */}
      <button
        type="button"
        aria-label={`${PROJECTS_OPEN_LABEL}：${row.name}`}
        data-action-ui-id={PROJECTS_ROW_OPEN_ID}
        onClick={onOpen}
        disabled={openDisabled}
        className="absolute inset-0 z-0 cursor-pointer rounded-lg border-0 bg-transparent hover:bg-secondary/10 active:bg-secondary/30 focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none disabled:cursor-not-allowed"
      />
      {/* 封面位（`aspect-[4/3]` 照 `assetCenter/EntityLibraryPanel.tsx` 卡片那支）——
           卡片预览统一：不再恒走「无预览」，改由 `ProjectCover` 用现成的
          `scan-media` 派生**项目目录（含子目录，P-197）**首图；没有图/读取失败回稳定渐变 + 文件夹图标。
          ★ 两个裸 `<button>`（覆盖层与面包屑根）都显式写了 `border-0 bg-transparent`：本仓跳过
          preflight（`theme.css`），不写这两条的按钮吃 UA 的 `2px outset rgb(0,0,0)` 框与
          `ButtonFace rgb(240,240,240)` 底——两个值都不在本仓 token 表里（同坑同例＝`ui/tabs.tsx`
          头注差别 6）。★ 真机观测逮到（截图里卡外一圈灰框、面包屑根一圈灰框），
          与"配色零 hex 全走 token"那条约定相抵，当场修。 */}
      <ProjectCover row={row} media={media} baseUrl={baseUrl} />
      <div className="flex min-w-0 flex-col gap-2 p-3">
        <span className="flex min-w-0 items-center gap-2">
          <span className="truncate text-[13px]" data-testid="projects-row-name">
            {row.name}
          </span>
          {row.isCurrent && (
            // 「当前」＝面板内「当前位置」⇒ **归黑管不归橙**（规则 2.6／5，
            //  后续改）——与侧栏当前项同一对 token，八页口径一致。
            <span
              data-testid="projects-current-badge"
              className="shrink-0 rounded-sm bg-ink-block px-1.5 py-0.5 text-[11px] text-ink-block-foreground"
            >
              {PROJECTS_CURRENT_BADGE_LABEL}
            </span>
          )}
        </span>
        <span className="block truncate text-[11px] text-muted-foreground" title={row.dir}>
          {row.dir}
        </span>
        {updatedLabel !== null && (
          <span
            className="block text-[11px] text-muted-foreground"
            data-testid="projects-row-updated"
          >
            {PROJECTS_UPDATED_LABEL}：{updatedLabel}
          </span>
        )}
        <div className="flex items-center justify-end gap-1">
          {/* 两个明确动作（P-128）：详情＝只看这一格；打开＝换画布＋跳工作台。
              两颗都在 `relative z-10`，压在整卡覆盖层之上。 */}
          {onOpenDetail && (
            <Button
              type="button"
              variant="ghost"
              className="relative z-10 h-7"
              aria-label={`${PROJECT_DETAIL_ENTER_LABEL}：${row.name}`}
              data-action-ui-id={PROJECTS_ROW_DETAIL_ID}
              onClick={onOpenDetail}
            >
              {PROJECT_DETAIL_ACTION_LABEL}
            </Button>
          )}
          <Button
            type="button"
            // UX-12（第 5.10 节）：「打开」是**卡主操作**（新建项目是页主操作），
            // 「详情」保持弱操作（ghost）。
            // 注：这里**不显式传 variant**——Button 的缺省档即 UX-03 的 primary
            // 档（`ACTION_TIER_VARIANTS.primary === "default"`），渲染结果就是主操作。
            // 原注释写「升为 primary」读起来像调用处传了档位，实际没有
            //（改注释，不接映射——接映射不改变行为却多一层间接）。
            className="relative z-10 h-7"
            disabled={openDisabled}
            data-action-ui-id="projects-open"
            onClick={onOpen}
          >
            {PROJECTS_OPEN_LABEL}
          </Button>
        </div>
      </div>
    </li>
  );
}
