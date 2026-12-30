/** 「外观」小节 —— 主题亮/暗（P-310）。
 *
 * ## 版式取舍
 * - 版式：Ant「模板 - 设置」（Ant Design 规范研究·表单篇
 *   「模板 - 设置」一节）——**即时生效模式**，一列设置行；“主题”一行，左侧标签＋说明、右侧选择器；
 * - 颜色：零 hex，全走 token（底 bg-background、行 border-border、正文 foreground、
 *   说明 muted-foreground、选中态用 Button default＝primary）。不引入新色；
 * - 字：标题 15px semibold、行标签 13px、说明 11px/1.6（与既有面板同一判据）；
 * - 状态：选择后即时上屏，下方一行“当前：亮色/暗色”作可见回执。
 * - ✗ 不用两张大卡片（亮/暗各一张预览图）⇒ 这是“主题市场”的模板脸，且要画两套
 *   假预览；本仓没有预览图资产 ⇒ 收成一列设置行＋两颗分段钮；
 * - ✗ 不加图标（太阳/月亮）⇒ 同一件事的第二个位置，且 lucide 的图标在本仓只作
 *   功能信号；主题有文字就够 ⇒ 不加；
 * - ✓ 保留：Ant 即时生效模式；选中态走 Button default（黑/亮反转是既有按钮语法）。
 *
 * ★ 不证颜色好不好看（jsdom 不解析 CSS）：真机截图归真机栏。
 */

import { Button } from "../../components/ui/button";
import { APPEARANCE_SECTION_LABEL } from "./preferencesConstants";
import {
  THEME_MODE_LABELS,
  THEME_MODES,
  useThemePreference,
  type ThemeMode,
} from "./themePreference";

const PANEL_HINT = "选择界面主题。选择会记在这台机器上，下次打开仍生效。";
const ROW_LABEL = "主题";
const ROW_HINT = "亮色适合白天，暗色适合长时间停留。";
const CURRENT_PREFIX = "当前：";

export function ThemePreferencePanel() {
  const { mode, setMode } = useThemePreference();

  return (
    <section
      data-testid="preferences-appearance-panel"
      aria-labelledby="preferences-appearance-title"
      className="flex h-full min-h-0 flex-col gap-4 overflow-y-auto p-4"
    >
      <div className="flex w-full max-w-[720px] flex-col gap-4">
        <header className="flex flex-col gap-1">
          <h2
            id="preferences-appearance-title"
            className="m-0 text-[15px] font-semibold text-foreground"
          >
            {APPEARANCE_SECTION_LABEL}
          </h2>
          <p className="m-0 text-[12px] leading-relaxed text-muted-foreground">{PANEL_HINT}</p>
        </header>

        <div className="flex flex-wrap items-center justify-between gap-3 rounded-sm border border-border px-3 py-3">
          <div className="flex min-w-0 flex-col gap-0.5">
            <span className="text-[13px] font-medium text-foreground">{ROW_LABEL}</span>
            <span className="text-[11px] leading-snug text-muted-foreground">{ROW_HINT}</span>
          </div>
          {/* 分组语义用 `role=group` ＋ 每颗 `aria-pressed`（不是伪 tab）；
              键盘可达性由真实 <button> 自带。 */}
          <div
            role="group"
            aria-label={ROW_LABEL}
            className="inline-flex items-center rounded-sm border border-border p-0.5"
          >
            {THEME_MODES.map((option: ThemeMode) => {
              const selected = option === mode;
              return (
                <Button
                  key={option}
                  type="button"
                  size="sm"
                  variant={selected ? "default" : "ghost"}
                  aria-pressed={selected}
                  data-testid={`preferences-theme-${option}`}
                  data-action-ui-id={`preferences.theme-${option}`}
                  onClick={() => setMode(option)}
                >
                  {THEME_MODE_LABELS[option]}
                </Button>
              );
            })}
          </div>
        </div>

        <p
          role="status"
          data-testid="preferences-theme-status"
          className="m-0 text-[11px] text-muted-foreground"
        >
          {CURRENT_PREFIX}
          {THEME_MODE_LABELS[mode]}
        </p>
      </div>
    </section>
  );
}
