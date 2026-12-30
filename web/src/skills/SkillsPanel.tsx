/** 技能清单面板（B9）—— 清单式：有什么 · 能干什么 · 快捷键；开关／文件／重新加载。
 *
 * ## 形态与口径（坐标见下）
 *
 * 账本「I 组 38」：「技能包本地 → 做（**清单式，后置**）——不做图形管理
 * 界面，做**清单格式显示在前端**（有什么 skill＋技能描述＋**快捷键**），agent 像 Claude Code
 * 用技能一样按需加载；**回收站/fork/权限不做**」。台账第 6 节类十二：「**调用键＝`/`**」。
 *
 * `/` 键语义：输入 `/` 唤出技能清单 → 选中把 `/{skill.name}` 插进草稿并高亮。本仓没有聊天窗
 * （产品化议程 ⑨）⇒ 本面板＝**清单宿主**：顶栏入口（`SkillsEntry`）＋**`/` 全局唤出**；
 * 「插入」半的宿主同缺 ⇒ 今日落成**每行「复制 /name」**（`/name` 可粘到任何地方），
 * 插入回归聊天窗时替换（已记录在案）。
 * ★ 死挂载者清理更正：`SkillsEntry.tsx` 连同它的用例**已随本次删除**（原坐标
 * 失效、不再引）。该件是「`/` 全局唤出」**唯一的宿主**（它的 window keydown）——而它自
 * 撤出顶栏起就已无生产挂载者 ⇒ **`/` 唤出当前没有活的宿主**（要恢复须重立；
 * 记录在交付记录，另见 `shell/pages/SkillsPage.tsx` 头注「`/` 全局唤出」节）。
 *
 * ## 两条照实
 *
 * - **运行时视图**与服务端同形（本仓无 OpenCode 运行时、恒走本地降级，`list_runtime_skills_route`）——
 *   面板照实标口径句，不假装它不一样；
 * - **toggle 的"重启 Agent"那一跳**（P-308，更正）：本仓随包的 opencode 1.18.18
 *   把 `Skill.state` / `Config.state` 做成实例级缓存，`skills.paths` 只在实例初始化时读——**没有进程内
 *   热重载**，`instance/dispose` 是实验性内部路由且会释放会话，产品不拿它做快捷路径。
 *   所以开关回话如实写「已切换（重启应用后生效）」：opencode 是桌面壳的子进程，
 *   重启应用会一起重启 Agent。**不画假的「立即生效」，也不画假的重启按钮。**
 * ★ **收窄（e1 定案）**：P-308 当时在面板头上加的 `skills-load-note` 那行
 *   （三处技能目录 ＋ `SKILL.md` ＋ `skill-permissions.json`）**已撤**——技能页只回答
 *   "你的 agent 会什么"，**目录／环境变量／JSON 属开发面**。同一次把「零技能」空态
 *   整块撤出面板（交给页面 `shell/pages/SkillsPage.tsx` 的说明卡，消除重复）；面板只留
 *   **筛到零条**的一行（`SKILLS_NO_MATCH_NOTE`）。加载机制的真值仍在
 *   `canvas/skills_service.py`（`all_skills_dirs()`／`read_skill_entry`／`is_skill_enabled`）。
 *
 * ## 版式（写岗）：补「统计」（出处＋坐标）
 *
 * 该清单 `research-list.zh-CN.md:73` 后半原句：「**页面内常提供统计功能，供用户了解总体进展。**」
 * ⇒ 面板顶上补一行三块：**技能／已启用／已停用**（三块的题**全用本仓既有常量词**
 * `SKILLS_PANEL_TITLE`／`SKILLS_ENABLED_LABEL`／`SKILLS_DISABLED_LABEL`，见 `skills/skillsConstants.ts`（★ 死挂载清理顺带改：之前按行号引的三处常量已因删行位移失效 ⇒ 按 `CLAUDE.md` 第 5.1 节只留符号名）；
 * **不新造词**）。
 *
 * ★ **取 `antd` 的 `card` 档、不取 `basic` 档**，依据两条：
 *   ① 本仓 设计规范 MASTER 那张圆角表直接把 `--radius-sm` 点名给「**统计块**」
 *      ⇒「统计自成一块」已是本仓既有语法；`card` 档（`antd demo statistic` 清单
 *      「card — In Card / Display statistic data in Card」）就是这个形。`basic` 档是
 *      `<Statistic title="…" value={…} />` **裸排**（无块），接不上那条 token 用法。
 *   ② 数字走 `tabular-nums`（`MASTER.md:164`：「数字场景统一 `font-variant-numeric: tabular-nums`
 *      （计数、耗时、百分比、revision 等宽对齐不跳动）」）。
 *
 * ★ **口径（防误读）**：三块数的是**当前清单的全量**（`rows`）——「总体进展」那一句
 *   见 `research-list.zh-CN.md:73`：读的是这一页装的那份清单，**不是搜索筛后的子集**；搜索只收窄下面的行，不动这三块。
 *   `rows === null`（读取中／读失败）时**整行不渲染**——不画零（画零就是把"没读到"装成"是 0"）。
 *
 * ★ 本文件的行列表保持**行列表**（`data-list.zh-CN.md:34` 行列表档），不改成卡片网格——
 *   那是 `P6-2`，负责人定档**保留**。
 */

import { useCallback, useEffect, useState } from "react";
import { Button } from "../components/ui/button";
import {
  SKILLS_COPY_SHORTCUT_LABEL,
  SKILLS_DISABLED_LABEL,
  SKILLS_ENABLED_LABEL,
  SKILLS_FILES_LABEL,
  SKILLS_FILES_LOADING,
  SKILLS_FILE_LOADING,
  SKILLS_FILE_TOO_LARGE,
  SKILLS_NO_MATCH_NOTE,
  SKILLS_PANEL_SUBTITLE,
  SKILLS_PANEL_TITLE,
  SKILLS_RELOAD_DONE_NOTICE,
  SKILLS_RELOAD_LABEL,
  SKILLS_RUNTIME_NOTE,
  SKILLS_SEARCH_PLACEHOLDER,
  SKILLS_SLASH_KEY,
  SKILLS_STAT_KEYS,
  SKILLS_STAT_TITLES,
  SKILLS_VIEW_ALL_LABEL,
  SKILLS_VIEW_RUNTIME_LABEL,
  countSkills,
  skillShortcut,
  skillsCopiedNotice,
  skillsToggleNotice,
  type SkillFileContent,
  type SkillFilesResult,
  type SkillRow,
  type SkillTreeEntry,
} from "./skillsConstants";
import type { SkillsClient } from "./skillsApi";

export interface SkillsPanelProps {
  client: SkillsClient;
  /** 宿主已有同名标题时（如 `SkillsEntry` 的弹层）不再重复画 `<h2>`；副题与口径行保留。 */
  hideTitle?: boolean;
}

function describeError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** 复制调用键失败时给用户看的头一句（本地常量：本次允许改动的文件不含
 * `skillsConstants.ts`，故就地常量化；将来迁回常量表时连这条一起搬）。
 *
 * Why 不吞：早期实现把 `navigator.clipboard?.writeText?.()` 包在 `try` 里、失败也照样
 * 发「已复制」——用户会以为 `/name` 已在剪贴板里，实际粘贴出来是旧内容。工程底线
 * 第 7 条「禁止静默失败」：写不进去必须说，并留一条可查日志。成功文案不变
 * （仍走 `skillsCopiedNotice`）。 */
const SKILLS_COPY_FAILED_PREFIX = "复制失败";
const SKILLS_CLIPBOARD_UNAVAILABLE_REASON = "当前环境没有可用的剪贴板";

/** 行显示名（`displayNameZh` 优先，缺了退回 `name`——键都在 `list_skills` 的键表里）。 */
function skillDisplayName(skill: SkillRow): string {
  return skill.displayNameZh !== "" ? skill.displayNameZh : skill.name;
}

/** 行摘要（中文优先；三格都能空——空串照空，不编）。 */
function skillSummary(skill: SkillRow): string {
  return skill.summaryZh || skill.summary || skill.description;
}

function matchesQuery(skill: SkillRow, rawQuery: string): boolean {
  const query = rawQuery.trim();
  if (query === "") return true;
  // `/` 开头＝按快捷键过滤（输了斜杠就筛）。
  if (query.startsWith(SKILLS_SLASH_KEY)) {
    return skill.name.toLowerCase().includes(query.slice(1).toLowerCase());
  }
  const needle = query.toLowerCase();
  return (
    skill.name.toLowerCase().includes(needle) ||
    skillDisplayName(skill).toLowerCase().includes(needle) ||
    skillSummary(skill).toLowerCase().includes(needle) ||
    skill.triggerWords.some((word) => word.toLowerCase().includes(needle))
  );
}

function TreeList({
  entries,
  onOpenFile,
}: {
  entries: SkillTreeEntry[];
  onOpenFile: (entry: SkillTreeEntry) => void;
}) {
  return (
    <ul className="flex flex-col gap-0.5 pl-3 text-[11px]">
      {entries.map((entry) => (
        <li key={entry.path}>
          {entry.isDirectory ? (
            <div className="flex flex-col gap-0.5">
              <span className="font-medium">
                {entry.name}/（{entry.children?.length ?? 0}）
              </span>
              {entry.children !== undefined ? (
                <TreeList entries={entry.children} onOpenFile={onOpenFile} />
              ) : null}
            </div>
          ) : (
            // 收尾：补 `border-0 bg-transparent font-sans`——原来只写了
            // `cursor-pointer`，底/边两格仍吃 UA（`#f0f0f0`／`2px outset`；家法 `ui/button.tsx:32`）。
            // `font-sans` 是防御性冗余：字族那一格实由 theme.css 的 base 规则 `button{font-family:inherit}` 接回。
            <button
              type="button"
              data-testid={`skills-tree-item-${entry.path}`}
              className="border-0 bg-transparent cursor-pointer font-sans underline-offset-2 hover:underline"
              onClick={() => onOpenFile(entry)}
            >
              {entry.name}
              {entry.size !== undefined ? ` · ${entry.size} B` : ""}
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}

export function SkillsPanel({ client, hideTitle = false }: SkillsPanelProps) {
  const [rows, setRows] = useState<SkillRow[] | null>(null);
  const [view, setView] = useState<"all" | "runtime">("all");
  const [search, setSearch] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [filesTarget, setFilesTarget] = useState<string | null>(null);
  const [filesData, setFilesData] = useState<SkillFilesResult | null>(null);
  const [filesLoading, setFilesLoading] = useState(false);
  const [filePath, setFilePath] = useState<string | null>(null);
  const [fileData, setFileData] = useState<SkillFileContent | null>(null);
  const [fileLoading, setFileLoading] = useState(false);

  const load = useCallback(
    async (nextView: "all" | "runtime") => {
      setErrorText(null);
      try {
        setRows(
          nextView === "runtime" ? await client.runtimeSkills() : await client.listSkills(),
        );
      } catch (error) {
        setRows(null);
        setErrorText(describeError(error));
      }
    },
    [client],
  );

  useEffect(() => {
    void load(view);
  }, [load, view]);

  const beginAction = () => {
    setNotice(null);
    setErrorText(null);
  };

  const replaceRow = (next: SkillRow) => {
    setRows((current) =>
      current === null ? current : current.map((row) => (row.name === next.name ? next : row)),
    );
  };

  const handleToggle = async (skill: SkillRow) => {
    beginAction();
    try {
      const result = await client.toggleSkill(skill.name, !skill.enabled);
      replaceRow(result.skill);
      setNotice(
        skillsToggleNotice(
          result.skill.name,
          result.skill.enabled,
          result.restartRequired,
        ),
      );
    } catch (error) {
      setErrorText(describeError(error));
    }
  };

  const handleFiles = async (skill: SkillRow) => {
    beginAction();
    setFilesTarget(skill.name);
    setFilesData(null);
    setFilePath(null);
    setFileData(null);
    setFilesLoading(true);
    try {
      setFilesData(await client.skillFiles(skill.name));
    } catch (error) {
      setErrorText(describeError(error));
    } finally {
      setFilesLoading(false);
    }
  };

  const handleOpenFile = async (entry: SkillTreeEntry) => {
    if (filesTarget === null || entry.isDirectory) return;
    beginAction();
    setFilePath(entry.path);
    setFileData(null);
    setFileLoading(true);
    try {
      setFileData(await client.skillFileContent(filesTarget, entry.path));
    } catch (error) {
      setErrorText(describeError(error));
    } finally {
      setFileLoading(false);
    }
  };

  const handleReload = async () => {
    beginAction();
    try {
      // P-16：后端在这条 POST 里同步重扫盘（失败会 500），不再是只 emit 的空转。
      await client.reloadSkills();
    } catch (error) {
      // 重扫失败：只报错面，**保留已上屏的旧清单**（不清成空态、也不重拉）。
      setErrorText(describeError(error));
      return;
    }
    setNotice(SKILLS_RELOAD_DONE_NOTICE);
    // 清单从 GET 取（唯一的清单出口）：不重拉就看不到盘上新增的技能。
    await load(view);
  };

  const handleCopyShortcut = async (skill: SkillRow) => {
    beginAction();
    const shortcut = skillShortcut(skill.name);
    // 防御性两查：`clipboard` 可能整个不存在（非安全上下文），`writeText` 也可能缺。
    const clipboard = navigator.clipboard;
    if (clipboard === undefined || typeof clipboard.writeText !== "function") {
      console.error(
        "[skills] 复制调用键失败：剪贴板不可用",
        skill.name,
        SKILLS_CLIPBOARD_UNAVAILABLE_REASON,
      );
      setErrorText(`${SKILLS_COPY_FAILED_PREFIX}：${SKILLS_CLIPBOARD_UNAVAILABLE_REASON}`);
      return;
    }
    try {
      await clipboard.writeText(shortcut);
    } catch (error) {
      console.error("[skills] 复制调用键失败", skill.name, error);
      setErrorText(`${SKILLS_COPY_FAILED_PREFIX}：${describeError(error)}`);
      return;
    }
    setNotice(skillsCopiedNotice(skill.name));
  };

  const filtered = (rows ?? []).filter((skill) => matchesQuery(skill, search));
  // 统计数**一遍算够**（不在渲染里按 key 重算三遍）；没读出来时是 null ⇒ 整行不画。
  const stats = rows === null ? null : countSkills(rows);

  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4"
      data-testid="skills-panel"
    >
      <header className="flex flex-col gap-0.5">
        {hideTitle ? null : <h2 className="text-sm font-medium">{SKILLS_PANEL_TITLE}</h2>}
        <p className="text-xs text-muted-foreground">{SKILLS_PANEL_SUBTITLE}</p>
        {/* ★ 收窄（e1 定案）：原来那行 `skills-load-note`（三处技能目录 ＋
            SKILL.md ＋ skill-permissions.json）**已撤**——目录/env/JSON 属开发面，技能页只
            回答"你的 agent 会什么"。加载机制见 `canvas/skills_service.py`（开发面自取）。 */}
      </header>

      {/* 统计：`card` 档三块，形制见文件头注；`rows === null` 时不画。 */}
      {stats !== null ? (
        <div className="flex flex-wrap items-center gap-2" data-testid="skills-stats">
          {SKILLS_STAT_KEYS.map((key) => (
            <div
              key={key}
              data-testid={`skills-stat-block-${key}`}
              className="flex min-w-[96px] flex-col gap-0.5 rounded-sm border border-border bg-card px-3 py-2"
            >
              <span className="text-[11px] text-muted-foreground">{SKILLS_STAT_TITLES[key]}</span>
              <span
                data-testid={`skills-stat-value-${key}`}
                className="text-[16px] font-medium tabular-nums text-foreground"
              >
                {stats[key]}
              </span>
            </div>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search"
          value={search}
          // 占位符不能当可访问名（读屏在输入后就不再读到它）——用同一句既有文案补 aria-label。
          aria-label={SKILLS_SEARCH_PLACEHOLDER}
          placeholder={SKILLS_SEARCH_PLACEHOLDER}
          className="h-7 w-64 rounded-sm border border-border bg-background px-2 text-xs"
          data-testid="skills-search"
          onChange={(event) => setSearch(event.target.value)}
        />
        <Button
          type="button"
          variant={view === "all" ? "default" : "secondary"}
          size="sm"
          data-testid="skills-view-all"
          onClick={() => setView("all")}
        >
          {SKILLS_VIEW_ALL_LABEL}
        </Button>
        <Button
          type="button"
          variant={view === "runtime" ? "default" : "secondary"}
          size="sm"
          data-testid="skills-view-runtime"
          onClick={() => setView("runtime")}
        >
          {SKILLS_VIEW_RUNTIME_LABEL}
        </Button>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-testid="skills-reload"
          onClick={() => void handleReload()}
        >
          {SKILLS_RELOAD_LABEL}
        </Button>
      </div>

      {view === "runtime" ? (
        <p data-testid="skills-runtime-note" className="text-[11px] text-muted-foreground">
          {SKILLS_RUNTIME_NOTE}
        </p>
      ) : null}

      {notice !== null ? (
        <p role="status" data-testid="skills-notice" className="text-xs">
          {notice}
        </p>
      ) : null}
      {errorText !== null ? (
        <p role="alert" data-testid="skills-error" className="text-xs text-destructive">
          {errorText}
        </p>
      ) : null}

      {/* 收窄：**"零技能"空态不归面板**（页面 `shell/pages/SkillsPage.tsx` 那张
          说明卡负责，消除重复）。这里只留**筛到零条**的反馈——`rows` 有内容、搜索把它滤空时
          才画；`rows.length === 0` 是真零条，不画。 */}
      {rows !== null && rows.length > 0 && filtered.length === 0 ? (
        <p data-testid="skills-empty" className="text-[11px] text-muted-foreground">
          {SKILLS_NO_MATCH_NOTE}
        </p>
      ) : null}

      {filtered.length > 0 ? (
        <div data-testid="skills-rows" className="flex flex-col gap-2">
          {filtered.map((skill) => (
            <div
              key={skill.name}
              data-testid="skills-row"
              data-skill-name={skill.name}
              className="flex min-w-0 flex-wrap items-center gap-2 rounded-sm border border-border bg-card px-3 py-2"
            >
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <div className="flex min-w-0 items-center gap-2">
                  <p className="truncate text-xs font-medium">{skillDisplayName(skill)}</p>
                  <span className="shrink-0 rounded-sm bg-secondary px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                    {skillShortcut(skill.name)}
                  </span>
                  <span className="shrink-0 text-[10px] text-muted-foreground">
                    {skill.enabled ? SKILLS_ENABLED_LABEL : SKILLS_DISABLED_LABEL}
                  </span>
                </div>
                <p className="truncate text-[11px] text-muted-foreground">{skillSummary(skill)}</p>
              </div>
              <div className="flex shrink-0 flex-wrap items-center gap-1">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-testid={`skills-toggle-${skill.name}`}
                  onClick={() => void handleToggle(skill)}
                >
                  {skill.enabled ? SKILLS_DISABLED_LABEL : SKILLS_ENABLED_LABEL}
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-testid={`skills-copy-${skill.name}`}
                  onClick={() => void handleCopyShortcut(skill)}
                >
                  {SKILLS_COPY_SHORTCUT_LABEL}
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  data-testid={`skills-files-${skill.name}`}
                  onClick={() => void handleFiles(skill)}
                >
                  {SKILLS_FILES_LABEL}
                </Button>
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {filesTarget !== null ? (
        <section
          data-testid="skills-files-panel"
          className="flex flex-col gap-2 rounded-sm border border-border bg-secondary/30 px-3 py-2"
        >
          <p className="text-xs font-medium">{filesTarget}</p>
          {filesLoading ? (
            <p className="text-[11px] text-muted-foreground">{SKILLS_FILES_LOADING}</p>
          ) : null}
          {filesData !== null ? (
            <div data-testid="skills-tree" className="text-[11px]">
              <TreeList entries={filesData.tree} onOpenFile={(entry) => void handleOpenFile(entry)} />
            </div>
          ) : null}
          {filePath !== null ? (
            <div className="rounded-sm border border-border bg-background px-2 py-1">
              <p className="text-[11px] font-medium text-muted-foreground">{filePath}</p>
              {fileLoading ? (
                <p className="text-[11px] text-muted-foreground">{SKILLS_FILE_LOADING}</p>
              ) : null}
              {fileData !== null ? (
                <div data-testid="skills-file-content">
                  {fileData.tooLarge === true ? (
                    <p className="text-[11px] text-muted-foreground">{SKILLS_FILE_TOO_LARGE}</p>
                  ) : fileData.mimeType.startsWith("image/") ? (
                    <img
                      data-testid="skills-file-image"
                      alt={filePath}
                      src={`data:${fileData.mimeType};base64,${fileData.content}`}
                      className="max-h-64 object-contain"
                    />
                  ) : (
                    <pre className="max-h-64 overflow-y-auto font-mono text-[11px] whitespace-pre-wrap">
                      {fileData.content}
                    </pre>
                  )}
                </div>
              ) : null}
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
