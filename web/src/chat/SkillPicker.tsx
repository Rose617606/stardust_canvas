/** Chat 的 **Skill 选择页**（是选择页，不是管理页）。
 *
 * ## 为什么不是 `SkillsEntry` / `SkillsPanel`
 *
 * `SkillsPanel` 是**管理面**：统计三块、搜索、启用/停用开关、重载、文件浏览。那些留在
 * 「技能包」页。聊天窗要的只是**挑一个技能插进草稿**——于是本文件只做三件事：
 * 列清单、搜索、点一行选中。一个开关都不放（放了就会有人以为这里能改配置）。
 *
 * ## 选中语义
 *
 * 输入框里 `/` 唤出技能候选，选中后把 `/{name}` 插进草稿。本版输入框是纯 textarea，
 * 由调用方在**当前光标处**插入 `/{name} ` 并关弹层、把焦点交回输入框。
 *
 * ## 数据
 *
 * 走真实 `SkillsClient.listSkills()`（`GET /api/skills`）；`enabled === false` 的行如实
 * 标「已停用」且不可选——停用的技能塞进草稿只会让 agent 找不到它。
 *
 * ## 措辞
 *
 * 入口与弹层标题统一用英文 **Skill**（「直接用 skill 这个单词」）；
 * 技能包页仍叫「技能」，本文件不改那边。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Search, Sparkles } from "lucide-react";
import { Dialog as DialogPrimitive } from "radix-ui";

import { Button } from "../components/ui/button";
import { Dialog, DialogContent } from "../components/ui/dialog";
import type { SkillsClient } from "../skills/skillsApi";
import type { SkillRow } from "../skills/skillsConstants";

/** 入口与弹层的统一词（改这里一处，两个面一起变）。 */
export const SKILL_PICKER_LABEL = "Skill";
const SKILL_PICKER_DESCRIPTION =
  "选择这一轮要加载的技能。选中的会写进输入框，并随消息告诉 agent 用哪个。";
const SKILL_PICKER_SEARCH_PLACEHOLDER = "搜索技能";
const SKILL_PICKER_EMPTY = "还没有可用的技能。";
const SKILL_PICKER_NO_MATCH = "没有匹配的技能";
const SKILL_PICKER_DISABLED_LABEL = "已停用";
const SKILL_PICKER_LOAD_ERROR = "技能清单没有读取成功，请稍后再试。";

/** 一行的说明：中文摘要优先，没有就用英文摘要，再没有才退回原始 description。 */
function skillDescription(row: SkillRow): string {
  const candidates = [row.summaryZh, row.summary, row.description];
  for (const candidate of candidates) {
    if (typeof candidate === "string" && candidate.trim() !== "") return candidate.trim();
  }
  return "";
}

export interface SkillPickerProps {
  readonly client: SkillsClient;
  /** 选中一行：调用方负责插入 `/{name}` 并把焦点交回输入框。 */
  readonly onPick: (name: string) => void;
  /** 受控开合（不传＝自管）。 */
  readonly open?: boolean;
  readonly onOpenChange?: (open: boolean) => void;
  /** 关闭后把焦点交给谁；缺省回入口钮。聊天窗传输入框（选完接着打字）。 */
  readonly returnFocus?: () => HTMLElement | null;
}

export function SkillPicker({
  client,
  onPick,
  open,
  onOpenChange,
  returnFocus,
}: SkillPickerProps) {
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false);
  const isControlled = open !== undefined;
  const isOpen = isControlled ? open : uncontrolledOpen;

  const [rows, setRows] = useState<readonly SkillRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  const setOpen = useCallback(
    (next: boolean): void => {
      if (!isControlled) setUncontrolledOpen(next);
      onOpenChange?.(next);
    },
    [isControlled, onOpenChange],
  );

  // 每次打开都重拉一次清单：技能可能刚在技能页里改过。关闭态不请求（不白占网络）。
  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setQuery("");
    setLoading(true);
    setError(null);
    client
      .listSkills()
      .then((list) => {
        if (cancelled) return;
        setRows(list);
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        const message = cause instanceof Error ? cause.message : String(cause);
        console.warn("[skill-picker] 技能清单读取失败", cause);
        setRows([]);
        setError(message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [client, isOpen]);

  // 打开就把焦点交给搜索框（技能多时先能打）。
  useEffect(() => {
    if (!isOpen) return;
    const timer = window.setTimeout(() => searchRef.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, [isOpen]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (needle === "") return rows;
    return rows.filter((row) => {
      const haystack = [row.name, row.displayNameZh, row.summaryZh, row.summary, row.description]
        .filter((value): value is string => typeof value === "string")
        .join(" ")
        .toLowerCase();
      return haystack.includes(needle);
    });
  }, [rows, query]);

  const pick = (row: SkillRow): void => {
    if (row.enabled === false) return;
    onPick(row.name);
    setOpen(false);
  };

  return (
    <>
      <Button
        ref={triggerRef}
        type="button"
        variant="ghost"
        size="icon"
        className="size-7 flex-none"
        data-testid="skill-picker"
        aria-label={SKILL_PICKER_LABEL}
        title={SKILL_PICKER_LABEL}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        onClick={() => setOpen(true)}
      >
        <Sparkles strokeWidth={1.5} aria-hidden="true" />
      </Button>
      <Dialog open={isOpen} onOpenChange={setOpen}>
        <DialogContent
          data-testid="skill-picker-dialog"
          returnFocus={returnFocus ?? (() => triggerRef.current)}
          className="gap-0 p-0 motion-reduce:animate-none motion-reduce:duration-0 sm:max-w-[520px]"
        >
          <header className="flex items-start justify-between gap-4 border-b border-border px-4 py-3">
            <div className="flex min-w-0 flex-col gap-0.5">
              <DialogPrimitive.Title className="text-sm font-medium">
                {SKILL_PICKER_LABEL}
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="text-[11px] text-muted-foreground">
                {SKILL_PICKER_DESCRIPTION}
              </DialogPrimitive.Description>
            </div>
            <DialogPrimitive.Close asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="关闭"
                data-testid="skill-picker-close"
              >
                <span aria-hidden="true">×</span>
              </Button>
            </DialogPrimitive.Close>
          </header>

          <div className="border-b border-border px-4 py-2">
            <label className="flex items-center gap-2 rounded-md border border-input px-2 py-1.5 focus-within:ring-2 focus-within:ring-ring">
              <Search className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              <input
                ref={searchRef}
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={SKILL_PICKER_SEARCH_PLACEHOLDER}
                aria-label={SKILL_PICKER_SEARCH_PLACEHOLDER}
                data-testid="skill-picker-search"
                className="min-w-0 flex-1 border-0 bg-transparent text-[12px] text-foreground outline-none placeholder:text-muted-foreground"
              />
            </label>
          </div>

          <div
            className="max-h-[60vh] overflow-y-auto p-1.5"
            role="listbox"
            aria-label="技能列表"
            data-testid="skill-picker-list"
          >
            {loading ? (
              <p className="m-0 px-2 py-3 text-[12px] text-muted-foreground">正在读取技能…</p>
            ) : error !== null ? (
              <p
                role="alert"
                className="m-0 px-2 py-3 text-[12px] leading-relaxed text-destructive"
                data-testid="skill-picker-error"
              >
                {SKILL_PICKER_LOAD_ERROR}
              </p>
            ) : filtered.length === 0 ? (
              <p
                role="status"
                className="m-0 px-2 py-3 text-[12px] leading-relaxed text-muted-foreground"
                data-testid="skill-picker-empty"
              >
                {rows.length === 0 ? SKILL_PICKER_EMPTY : SKILL_PICKER_NO_MATCH}
              </p>
            ) : (
              filtered.map((row) => {
                const disabled = row.enabled === false;
                const description = skillDescription(row);
                return (
                  <button
                    key={row.name}
                    type="button"
                    role="option"
                    aria-selected={false}
                    aria-disabled={disabled || undefined}
                    disabled={disabled}
                    data-testid="skill-picker-row"
                    data-skill-name={row.name}
                    data-disabled={disabled ? "true" : undefined}
                    onClick={() => pick(row)}
                    className="flex w-full cursor-pointer flex-col items-start gap-0.5 rounded-md border-0 bg-transparent px-2 py-2 text-left hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:bg-transparent"
                  >
                    <span className="flex w-full items-center gap-2">
                      <span className="min-w-0 truncate text-[13px] text-foreground">
                        /{row.name}
                      </span>
                      {disabled && (
                        <span className="shrink-0 text-[11px] text-muted-foreground">
                          {SKILL_PICKER_DISABLED_LABEL}
                        </span>
                      )}
                    </span>
                    {description !== "" && (
                      <span className="w-full truncate text-[11px] text-muted-foreground">
                        {description}
                      </span>
                    )}
                  </button>
                );
              })
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
