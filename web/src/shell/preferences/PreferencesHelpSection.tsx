/** 「帮助与支持」小节 —— 把帮助文档聚进设置页（P-310）。
 *
 * ## 为什么是两颗入口钮，不是把说明书正文抄进来
 * 说明书/更新日志是**已有面板**（`help/HelpPanel`、`help/ChangelogPanel`），壳层已有
 * 一条唯一开口 `supportPanelChannel.requestSupportPanel`（顶栏「支持」与全局搜索都走它）。
 * 设置页再挂一份面板＝两个实例、两套开关、两份 DOM——正是 F1 那类事故的来路。
 * ⇒ 本节只做**指路**：点的动作与顶栏菜单完全同一条通道。
 *
 * ## 诊断包
 * 诊断包是 HelpPanel 底部的全局操作（日志/崩溃记录/环境自检，脱敏后出包）；本节
 * 不造第二颗导出钮，只说明它在哪。
 *
 * ## 版式取舍
 * 版式：Ant 设置模板的“行＋右侧钮”；两行发丝线分隔，零新色、零图标。
 * 取舍：✗ 三张功能卡 ⇒ 改成行；✗ 加“帮助中心”大标题 ⇒ 本节标题已足够；
 * ✓ 保留“诊断包在说明面板内”的诚实说明（不摆一颗点了没反应的钮）。
 */

import { Button } from "../../components/ui/button";
import { requestSupportPanel } from "../supportPanelChannel";
import { HELP_SECTION_LABEL } from "./preferencesConstants";

const PANEL_HINT = "使用说明、更新日志和故障诊断包都在支持面板里。";
const HELP_ROW_TITLE = "使用说明";
const HELP_ROW_HINT = "按页面了解能做什么、怎么走通。";
const HELP_ACTION = "打开使用说明";
const CHANGELOG_ROW_TITLE = "更新日志";
const CHANGELOG_ROW_HINT = "这个版本改了什么、修了什么。";
const CHANGELOG_ACTION = "打开更新日志";
const DIAGNOSTICS_HINT = "故障诊断包（日志、崩溃记录、环境自检）在使用说明面板底部导出。";

export function PreferencesHelpSection() {
  return (
    <section
      data-testid="preferences-help-panel"
      aria-labelledby="preferences-help-title"
      className="flex h-full min-h-0 flex-col gap-4 overflow-y-auto p-4"
    >
      <div className="flex w-full max-w-[720px] flex-col gap-4">
        <header className="flex flex-col gap-1">
          <h2
            id="preferences-help-title"
            className="m-0 text-[15px] font-semibold text-foreground"
          >
            {HELP_SECTION_LABEL}
          </h2>
          <p className="m-0 text-[12px] leading-relaxed text-muted-foreground">{PANEL_HINT}</p>
        </header>

        <div className="rounded-sm border border-border">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-3 py-3 last:border-b-0">
            <div className="flex min-w-0 flex-col gap-0.5">
              <span className="text-[13px] font-medium text-foreground">{HELP_ROW_TITLE}</span>
              <span className="text-[11px] leading-snug text-muted-foreground">
                {HELP_ROW_HINT}
              </span>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              data-testid="preferences-help-open"
              data-action-ui-id="preferences.help-open"
              onClick={() => requestSupportPanel("help")}
            >
              {HELP_ACTION}
            </Button>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 px-3 py-3">
            <div className="flex min-w-0 flex-col gap-0.5">
              <span className="text-[13px] font-medium text-foreground">{CHANGELOG_ROW_TITLE}</span>
              <span className="text-[11px] leading-snug text-muted-foreground">
                {CHANGELOG_ROW_HINT}
              </span>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              data-testid="preferences-help-changelog"
              data-action-ui-id="preferences.help-changelog"
              onClick={() => requestSupportPanel("changelog")}
            >
              {CHANGELOG_ACTION}
            </Button>
          </div>
        </div>

        <p className="m-0 text-[11px] leading-snug text-muted-foreground">{DIAGNOSTICS_HINT}</p>
      </div>
    </section>
  );
}
