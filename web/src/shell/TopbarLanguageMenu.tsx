/** 顶栏「中英」—— 语言设置的**唯一入口**（P-310 收成唯一）。
 *
 * ## 本仓落法
 * **唯一入口**：偏好页那一节已随 P-310 撤除（“语言重复，只留一处”）——
 * 本文件是语言设置的唯一入口（写链压成一步直发语言值；常量与映射全部复用
 * `misc/miscConstants`，不另起一套）。
 * ★ 形态记录：**前端界面文案不随此设置翻转**——本仓没有 i18n 字符串层，这个设置
 *   落的是**后端侧偏好**（原 `misc/MiscPanel.tsx` 头注的同一条记录；该文件已随 P-310
 *   僵尸件清理删除，记录迁到这里，不新造第二份口径）。
 *   P-01（负责人定案，诚实化）：English 档标 `aria-disabled` ＋ 可见说明
 *   「这一版的界面只有中文」；POST **保留**（记录偏好），但状态行只说
 *   「已经记下：…（界面仍为中文）」，**不许**说「已应用」。
 * 当前档标「✓」照 `ProjectsPanel` 排序菜单的同一做法——但按**实际界面语言**标
 * （`I18N_LANG_EFFECTIVE_UI_VALUE`），不是"上次点过哪档"。
 */

import { useState } from "react";
import { Languages } from "lucide-react";

import { Button } from "../components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "../components/ui/tooltip";
import { cn } from "../lib/utils";
import { createMiscClient, type MiscClient } from "../misc/miscApi";
import {
  I18N_LANG_EFFECTIVE_UI_VALUE,
  I18N_LANG_UI_OPTIONS,
  MISC_LANGUAGE_RECORDED_PREFIX,
  MISC_LANGUAGE_STATUS_SUFFIX,
  MISC_LANGUAGE_UI_UNAVAILABLE_NOTE,
  isUiLanguageAvailable,
  toStardustLang,
  type I18nLangUiValue,
} from "../misc/miscConstants";
import { resolveGatewayBaseUrl } from "../canvas/constants";
import { TOPBAR_ICON_BUTTON_CLASS } from "./topbarStyles";

/** 两档的值域直接从常量表推（`as const` ⇒ "zh" | "en"），不重写一遍。 */
type UiLang = I18nLangUiValue;

export interface TopbarLanguageMenuProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建（同形参照＝
   *  `luts/LutLibraryEntry.tsx` 的 `LutLibraryEntryProps.client`：`client` 注入 ＋ 缺省自建）。 */
  client?: MiscClient;
  /** 网关基址；缺省 `resolveGatewayBaseUrl()`。 */
  baseUrl?: string;
}

export function TopbarLanguageMenu({ client: injected, baseUrl }: TopbarLanguageMenuProps = {}) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  // client 构造期要 baseUrl（miscApi 里缺了会 throw），所以缺省链在这里收口。
  const [client] = useState<MiscClient>(
    () => injected ?? createMiscClient({ baseUrl: baseUrl ?? resolveGatewayBaseUrl() }),
  );

  const apply = async (value: UiLang) => {
    if (running) return;
    setRunning(true);
    setStatus(null);
    try {
      // POST 保留：English 也照发（记录后端侧偏好）；但界面不翻转，
      // 状态行只承诺"记下了"，不承诺"已生效"（P-01）。
      await client.setLanguage(toStardustLang(value));
      const label = I18N_LANG_UI_OPTIONS.find((option) => option.value === value)?.label ?? value;
      setStatus(`${MISC_LANGUAGE_RECORDED_PREFIX}${label}${MISC_LANGUAGE_STATUS_SUFFIX}`);
    } catch (error) {
      setStatus(`设置失败：${error instanceof Error ? error.message : String(error)}`);
    } finally {
      setRunning(false);
    }
  };

  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <Tooltip>
        <TooltipTrigger asChild>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="语言"
              data-action-ui-id="topbar.language-trigger"
              className={TOPBAR_ICON_BUTTON_CLASS}
            >
              <Languages aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
        </TooltipTrigger>
        <TooltipContent>语言</TooltipContent>
      </Tooltip>
      <DropdownMenuContent align="end">
        {I18N_LANG_UI_OPTIONS.map((option) => {
          const uiAvailable = isUiLanguageAvailable(option.value);
          return (
            // onSelect 阻止 Radix 的"点选即关"——状态行（已记录/失败）就住在菜单里，
            // 关了反馈就丢了；菜单仍可点外部/Escape 收起（Radix 自带）。
            <DropdownMenuItem
              key={option.value}
              asChild
              onSelect={(event) => event.preventDefault()}
            >
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className={cn("w-full justify-start", !uiAvailable && "text-muted-foreground")}
                data-action-ui-id={`topbar.language-${option.value}`}
                // aria-disabled（不是原生 disabled）：English 仍可点——点它是"记录偏好"，
                // 不是"切换界面"；原生 disabled 会连 POST 一起掐掉（P-01 要求保留写链）。
                aria-disabled={uiAvailable ? undefined : true}
                disabled={running}
                onClick={() => void apply(option.value)}
              >
                {I18N_LANG_EFFECTIVE_UI_VALUE === option.value ? "✓" : ""}
                {option.label}
                {!uiAvailable && (
                  <span
                    data-testid={`topbar.language-${option.value}-note`}
                    className="text-muted-foreground"
                  >
                    {MISC_LANGUAGE_UI_UNAVAILABLE_NOTE}
                  </span>
                )}
              </Button>
            </DropdownMenuItem>
          );
        })}
        {status !== null && (
          <p
            role="status"
            data-testid="topbar-language-status"
            className="m-0 px-2 py-1 text-[11px] text-muted-foreground"
          >
            {status}
          </p>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
