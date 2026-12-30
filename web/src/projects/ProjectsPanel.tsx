/** 项目库面板（A14）—— 列项目、建项目、切画布三件事都在这一屏。
 *
 * ## 这一屏的构成
 *
 * | 位置 | 做法 |
 * |---|---|
 * | 项目库这一面 | 侧边栏「项目库」入口（`home-sidebar-nav-projects`）→ `/projects` 页 |
 * | 列表行 | 项目卡片（`project.listTitle`／`project.noProjects` 一族文案） |
 * | 空态 | 「暂无本地项目」＋「创建项目，整理你的创作。」 |
 * | 新建对话框 | `CreateProjectDialog`（本地/共创两个 kind；本仓只做本地——云判死） |
 * | 名字上限 | 输入框 `maxLength = PROJECT_NAME_MAX_CHARS = 50` ＋ `truncateProjectName`（按码点切） |
 * | 「打开」这一跳 | 本仓无壳 ⇒ `POST /api/projects/switch`（**形态差异，报告栏 4 记录**） |
 *
 * ## 三处**本仓措辞/本仓加法**
 *
 * ① 「打开」这颗钮的词；② 「当前」标记；③ 「项目根」这一行。
 *
 * ## 埋点与行为
 *
 * 建卡片那一族的三处 `data-action-ui-id` **按原值迁移**（行为面照旧，#67①）；
 * 本仓没有的宿主（侧边栏）那几处不硬套，入口另用 `projects-entry`（本仓加法）。
 *
 * ## 版式：两处照方案第 8.2 节补
 *
 * 方案 《应用外壳-多页结构方案》 项目那一行写的是
 * 「列表：页头（标题＋新建）→ 页签（本地/共创）＋搜索＋**排序** → **卡片网格（叠封面）**」。
 * 本次补的正是后两件里除页签之外的两样：
 *
 * ① **排序**——「排列顺序」＋三档「最近更新」／「字母顺序」／「最近创建」。
 *    词族＝`project.sort.*`（`project.sortLabel`「排列顺序」／`.updated`「最近更新」／
 *    `.name`「字母顺序」／`.created`「最近创建」）。
 *    形态照本仓既有的同一件：素材库那颗 `asset-center-sort`（`assetCenter/EntityLibraryPanel.tsx:550-580`
 *    ＝`DropdownMenuTrigger` 显示当前档 ＋ `DropdownMenuItem` 列档、选中打 `✓`）。
 *    交互依据 `data-list.zh-CN.md:77`「用户调整筛选项，结果即随之调整」——**改一下即重排**，不设提交钮。
 * ② **卡片网格**——容器从 `flex flex-col` 换成 CSS grid（**照**素材库网格那一句
 *    `assetCenter/EntityLibraryPanel.tsx:359`：`repeat(auto-fill, minmax(200px, 1fr))`），
 *    依据 `research-list.zh-CN.md:83`「用户无需以特定顺序浏览条目，将每个条目以富有吸引力的方式呈现。」
 *    ＋ `data-list.zh-CN.md:42`（网格档＝强调展示性）。**每卡一个封面位**（`aspect-[4/3]`，
 *    照 `assetCenter/EntityLibraryPanel.tsx:711` 卡片那支的封面格）。
 *
 * ★ **封面位的诚实边界（记录，不藏）**：`ProjectRow` 里**没有封面数据**
 *   （`web/src/projects/projectConstants.ts` 的 `ProjectRow`：name／dir／canvasPath／isCurrent／updatedAt／createdAt
 *   六格——`createdAt` 是 P7-6 批补的，与本条无关；**六格里一个图字段都没有**），
 *   后端那三条口也没吐过图 ⇒ 今日封面位恒走**本仓既有的"无图"兜底**——照借
 *   `EntityLibraryPanel.tsx:793` 那一句「无预览」。**这是数据面欠账，不是本仓的选择**：
 *   等哪天项目有缩略图（画布首帧或用户自选），换掉这一个 span 即可。
 *
 * ★ 两件**没做**（本次明令不做，不是漏）：页签（本地/共创，`P7-2`）与「点一条进详情」（`P7-5`）。
 *
 * ## 第三档「最近创建」落地（**P7-6 批·前端段**；后端段并行在给数据面）
 *
 * ① 上节①那颗排序控件补上第三档：`PROJECTS_SORT_MODES` 三档
 *    （`updated`／`created`／`name`）。档词按原值取 `project.sort.created`「最近创建」；
 *    算式＝**纯数值降序**（`b.createdAt - a.createdAt`），存量兜底 0 自然垫底、**不特判**。
 *    数据面 `ProjectRow.createdAt`（毫秒）同次补齐；**头部那句欠账记录的清账理由与
 *    「卡片不显示创建时间」的取舍都写在 `projectConstants.ts` 排序档那一段**（单一事实源）。
 * ② 第 8.5 节那条「**P7-6 欠账**」（《应用外壳-多页结构方案》 第 8.5 节）
 *    的**前端段已落地（后端段并行）**——落的是排序这一段的**数据面与档位**；
 *    **那条欠账的正身（详情整级：面包屑 → 标签行 → 内容网格）仍欠**，本次没动它。
 *
 * ## 「字母顺序」认数字（定案）
 *
 * `sort === "name"` 那一支补 `{ numeric: true }`（否则「第10期」排到「第2期」前）；
 * **locale 钉死 `zh-Hans-CN`**——两条定案的全文都在 `projectConstants.ts` 的
 * `PROJECTS_NAME_SORT_LOCALE`（单一事实源）。
 *
 * ## 第二级入口 ＋ 卡片抽出（项目详情页）
 *
 * ① **详情入口＝动作行里那颗「详情」钮**（`onOpenDetail`；P-128 改口径）：
 *    整卡／双击改成「打开」（换画布＋跳工作台），详情另给一颗明确按钮——**形态差异**，
 *    记录在 `ProjectCard.tsx` 头注与 `projectDetailConstants.ts`。
 *    本仓**独立页**那一跳由页负责（`shell/pages/ProjectsPage.tsx` 把 hash 推到第二段），
 *    面板只喊一声——`onOpenDetail` **不传**时动作行不摆「详情」钮（不摆假把手）。
 * ② **卡本身抽成 `ProjectCard`**：详情页要用**同一张脸**（#4：重复 >3 行必须抽取）。
 *    搬出来时 `data-*`／类名／`testid` **保持不变**；新增的只有覆盖式按钮那一层
 *    （见 `ProjectCard.tsx` 头注：卡里已有一颗真按钮，整卡再包一层会按钮嵌按钮）。
 */

import { FolderOpen } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "../components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";
import { useDialogFocusTrap } from "../lib/useDialogFocusTrap";
import { ProjectCard } from "./ProjectCard";
import type { ProjectMediaClientLike } from "./ProjectDetailPanel";
import {
  PROJECTS_ALREADY_NOTICE_PREFIX,
  PROJECTS_BACK_TO_ROOT_LABEL,
  PROJECTS_CANCEL_LABEL,
  PROJECTS_CREATED_NOTICE_PREFIX,
  PROJECTS_ENTRY_LABEL,
  PROJECTS_CREATE_DESCRIPTION,
  PROJECTS_CREATE_NAME_LABEL,
  PROJECTS_CREATE_NAME_PLACEHOLDER,
  PROJECTS_CREATE_SUBMIT_LABEL,
  PROJECTS_CREATE_TITLE,
  PROJECTS_CREATE_TRIGGER_LABEL,
  PROJECTS_CREATING_LABEL,
  PROJECTS_EMPTY_DESCRIPTION,
  PROJECTS_EMPTY_TITLE,
  PROJECTS_GRID_TEMPLATE_COLUMNS,
  PROJECTS_NAME_SORT_LOCALE,
  PROJECTS_LOADING_LABEL,
  PROJECTS_REFRESH_LABEL,
  PROJECTS_RETRY_LABEL,
  PROJECTS_ROOT_LABEL,
  PROJECTS_SEARCH_EMPTY_LABEL,
  PROJECTS_SEARCH_PLACEHOLDER,
  PROJECTS_SORT_DEFAULT,
  PROJECTS_SORT_LABEL,
  PROJECTS_SORT_LABELS,
  PROJECTS_SORT_MODES,
  PROJECTS_SWITCHED_NOTICE_PREFIX,
  PROJECT_NAME_INPUT_MAX_CHARS,
  truncateProjectName,
  type ProjectRow,
  type ProjectsSortMode,
} from "./projectConstants";
import { ProjectsApiError, type ProjectsClientLike } from "./projectsApi";

export interface ProjectsPanelProps {
  client: ProjectsClientLike;
  /** 切换成功后的回调（`App.tsx` 用它重建画布）。不传＝只刷新列表。 */
  onSwitched?: (result: { dir: string; name: string }) => void;
  /** 进这一格的详情（动作行里那颗「详情」钮；P-128 起整卡＝「打开」，
   *  不再靠整卡进详情）。不传＝不摆这颗钮（卡本身仍可点＝「打开」）。 */
  onOpenDetail?: (row: ProjectRow) => void;
  /** 项目卡封面的取数口（`GET /api/files/scan-media?dir=` 窄口）。
   * 不传＝卡片只画渐变兜底（面板单测/无媒体口的宿主）。 */
  media?: ProjectMediaClientLike;
  /** `/api/local-file` 的基址（与页里其它客户端同源）。 */
  baseUrl?: string;
}

/** 面板的三态：加载中 / 读出来了 / 读不出来（**"读不出来"与"一条都没有"必须分得开**）。 */
type ListState =
  | { kind: "loading" }
  | { kind: "ready"; root: string; current: string; projects: ProjectRow[] }
  | { kind: "failed"; message: string };

export function ProjectsPanel({
  client,
  onSwitched,
  onOpenDetail,
  media,
  baseUrl,
}: ProjectsPanelProps) {
  const [state, setState] = useState<ListState>({ kind: "loading" });
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<ProjectsSortMode>(PROJECTS_SORT_DEFAULT);
  const [createOpen, setCreateOpen] = useState(false);
  const [draftName, setDraftName] = useState("");
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState<string>("");

  const createTriggerRef = useRef<HTMLButtonElement | null>(null);
  const closeCreateDialog = useCallback(() => {
    setCreateOpen(false);
    // Why 同步归还焦点：对话框一卸载焦点会掉到 body；先还给打开它的那颗钮
    // （取消/成功两条路另有 hook 的卸载归还在兜底）。
    createTriggerRef.current?.focus();
  }, []);
  // 打开即聚焦名字输入（对话框内第一个可聚焦元素）；Tab 在环内环回；
  // Escape 走取消那条路并把焦点还给「新建项目」钮。
  const { dialogRef: createDialogRef, handleKeyDown: handleCreateDialogKeyDown } =
    useDialogFocusTrap({ active: createOpen, onEscape: closeCreateDialog });

  const load = useCallback(async () => {
    setState({ kind: "loading" });
    try {
      const result = await client.listProjects();
      setState({ kind: "ready", root: result.root, current: result.current, projects: result.projects });
    } catch (error) {
      // 失败**不静默**（工程规范 #7）：状态行给出后端那句话，或者网络层那句话。
      setState({ kind: "failed", message: error instanceof Error ? error.message : String(error) });
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  const trimmedName = truncateProjectName(draftName);
  const rows = state.kind === "ready" ? state.projects : [];
  // P-270：当前这一格是不是**项目根自己**（根画布）。判据只认后端给的 `isRoot`
  // （`_entry_for` 用 `os.path.normcase` 比，前端自己比字符串会在 Windows 大小写/斜杠上抖动）。
  const atRoot = rows.find((row) => row.isCurrent)?.isRoot === true;
  const visibleRows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    // Why 先筛后排、且**先拷一份再排**：`sort` 会原地改数组，直接排 `state.projects`
    // 就是改 state（切档切回来时后端序已经没了）。
    const matched = needle === "" ? [...rows] : rows.filter((row) => row.name.toLowerCase().includes(needle));
    if (sort === "created") {
      // 「最近创建」＝**纯数值降序**（`b.createdAt - a.createdAt`）。
      // 存量项目的兜底值 0 靠数值大小自然垫底，**不特判**（加特判就是自造语义）。
      matched.sort((left, right) => right.createdAt - left.createdAt);
    }
    if (sort === "name") {
      // 认数字（`numeric: true`）——定案 #1：不认数字时 ICU 按**字符**比，
      // 「第10期」首字符 1 ＜「第2期」首字符 2 ⇒ 第10期 排到第2期 前，一眼像坏。
      // locale 钉死 `zh-Hans-CN`（不吃系统默认；两条定案的记录见 `PROJECTS_NAME_SORT_LOCALE`）。
      matched.sort((left, right) => left.name.localeCompare(right.name, PROJECTS_NAME_SORT_LOCALE, { numeric: true }));
    }
    // 「最近更新」档不排：`rows` 就是后端给的序（见 `PROJECTS_SORT_DEFAULT` 的 Why）。
    return matched;
  }, [rows, query, sort]);

  const handleCreate = useCallback(async () => {
    if (!trimmedName || pending) return;
    setPending(true);
    setNotice("");
    try {
      const created = await client.createProject(trimmedName);
      setCreateOpen(false);
      setDraftName("");
      await load();
      setNotice(`${PROJECTS_CREATED_NOTICE_PREFIX}${created.name}`);
    } catch (error) {
      // 后端带码（`PROJECT_EXISTS` / `PROJECT_NAME_INVALID`…）时把**它那句话**上屏。
      const message =
        error instanceof ProjectsApiError && error.message
          ? error.message
          : error instanceof Error
            ? error.message
            : String(error);
      setNotice(message);
    } finally {
      setPending(false);
    }
  }, [client, trimmedName, pending, load]);

  /** 换画布＝一颗动作（列表卡「打开」与 P-270 的「回到根画布」共用**同一条**序列，
   *  不另造第二条：switchProject → 状态行 → 重读列表 → 通知外面）。 */
  const switchTo = useCallback(
    async (dir: string) => {
      if (pending) return;
      setPending(true);
      setNotice("");
      try {
        const result = await client.switchProject(dir);
        setNotice(
          result.changed
            ? `${PROJECTS_SWITCHED_NOTICE_PREFIX}${result.name}`
            : `${PROJECTS_ALREADY_NOTICE_PREFIX}${result.name}`,
        );
        await load();
        // P-128：`changed=false` 也必须回调——「打开」是显式导航动作，
        // 当前项目再点一次也要跳工作台，不能因为后端判定"没换"就停在项目列表。
        onSwitched?.({ dir: result.dir, name: result.name });
      } catch (error) {
        setNotice(error instanceof Error ? error.message : String(error));
      } finally {
        setPending(false);
      }
    },
    [client, pending, load, onSwitched],
  );

  const handleSwitch = useCallback(
    (row: ProjectRow) => switchTo(row.dir),
    [switchTo],
  );

  return (
    <section className="relative flex h-full min-h-0 flex-col" data-testid="projects-panel">
      <header className="flex items-center gap-2 border-b border-border px-4 py-3">
        <h2 className="text-sm font-medium">{PROJECTS_ENTRY_LABEL}</h2>
        <div className="ml-auto flex items-center gap-2">
          <Button type="button" variant="secondary" data-action-ui-id="projects-refresh" onClick={() => void load()}>
            {PROJECTS_REFRESH_LABEL}
          </Button>
          <Button
            ref={createTriggerRef}
            type="button"
            data-action-ui-id="projects-create-open"
            onClick={() => {
              setDraftName("");
              setNotice("");
              setCreateOpen(true);
            }}
          >
            {PROJECTS_CREATE_TRIGGER_LABEL}
          </Button>
        </div>
      </header>

      {state.kind === "ready" && (
        <div className="flex items-center gap-2 px-4 py-2 text-[12px] text-muted-foreground">
          <span className="truncate" title={state.root}>
            {PROJECTS_ROOT_LABEL}：{state.root}
          </span>
          {/* 搜索 ＋ 排序同住工具栏（`data-list.zh-CN.md:186`：「在较小的空间中集成列表所需的
              常用功能，非常推荐使用。」——两件放在同一排，省工具栏空间）。 */}
          <div className="ml-auto flex items-center gap-2">
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={PROJECTS_SEARCH_PLACEHOLDER}
              aria-label={PROJECTS_SEARCH_PLACEHOLDER}
              data-action-ui-id="projects-search"
              className="h-7 w-48 rounded-md border border-border bg-transparent px-2 text-[12px] outline-none"
            />
            <DropdownMenu>
              {/* 形制照素材库那颗（`assetCenter/EntityLibraryPanel.tsx:550-580`）：触发器显示当前档，
                  Items 列档、选中打 `✓`。 */}
              <DropdownMenuTrigger
                // ★ 可见文本（当前档）进可访问名（a11y 首扫的 serious
                // `label-content-name-mismatch`，与素材库那颗同形、同判据）。
                // 这一格只有 `aria-label`（可见文本进可访问名；与素材库那颗同形、同判据）。
                aria-label={`${PROJECTS_SORT_LABEL}：${PROJECTS_SORT_LABELS[sort]}`}
                data-action-ui-id="projects-sort"
                // P-339：裸 button 没有 Button 变体自带的交互态，巡检判
                // 「缺 hover / 缺 active」（`hoverDiff`/`activeDiff` 都为空）。静态底是
                // `bg-secondary`，两档各取不同透明度：hover 80%、active 60% ＋ 按下微缩
                // ——三档逐级不同，computed style 才咬得住。
                className="inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-sm border-0 bg-secondary px-2.5 text-xs text-secondary-foreground hover:bg-secondary/80 active:bg-secondary/60 active:scale-[0.98]"
              >
                {PROJECTS_SORT_LABELS[sort]}
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" aria-label={PROJECTS_SORT_LABEL}>
                {PROJECTS_SORT_MODES.map((mode) => (
                  <DropdownMenuItem key={mode} asChild>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="w-full justify-start"
                      data-action-ui-id={`projects-sort-${mode}`}
                      onClick={() => setSort(mode)}
                    >
                      {sort === mode ? "✓" : ""}
                      {PROJECTS_SORT_LABELS[mode]}
                    </Button>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>
      )}

      {notice && (
        <p role="status" className="px-4 pb-1 text-[12px] text-muted-foreground" data-testid="projects-notice">
          {notice}
        </p>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-4">
        {/* P-270：从子项目**直接回根画布**。位置＝列表顶上——`GET /api/projects` 只列
            项目根底下的子目录，根画布自己不在表里（除非它正是当前工作区）⇒ 没有这一颗
            就只能绕，而绕也绕不回来。当前已在根上时不摆（不造一个已经在的位置）。 */}
        {state.kind === "ready" && !atRoot && (
          <div className="pt-3">
            <Button
              type="button"
              variant="secondary"
              className="w-full justify-start"
              data-action-ui-id="projects-open-root"
              data-testid="projects-root-entry"
              disabled={pending}
              onClick={() => void switchTo(state.root)}
            >
              <FolderOpen aria-hidden="true" />
              {PROJECTS_BACK_TO_ROOT_LABEL}
            </Button>
          </div>
        )}
        {state.kind === "loading" && <p className="py-6 text-center text-[12px] text-muted-foreground">{PROJECTS_LOADING_LABEL}</p>}
        {state.kind === "failed" && (
          <div className="py-6 text-center text-[12px] text-muted-foreground">
            <p data-testid="projects-error">{state.message}</p>
            <Button type="button" variant="secondary" className="mt-3" onClick={() => void load()}>
              {PROJECTS_RETRY_LABEL}
            </Button>
          </div>
        )}
        {state.kind === "ready" && visibleRows.length === 0 && (
          <div className="py-10 text-center" data-testid="projects-empty">
            {/* 空态两句（文案见本文件头注的构成表） */}
            <p className="text-[13px] font-medium">{query.trim() ? PROJECTS_SEARCH_EMPTY_LABEL : PROJECTS_EMPTY_TITLE}</p>
            {!query.trim() && <p className="mt-1 text-[12px] text-muted-foreground">{PROJECTS_EMPTY_DESCRIPTION}</p>}
          </div>
        )}
        {state.kind === "ready" && visibleRows.length > 0 && (
          // 卡片网格：容器与卡形逐条照 `research-list.zh-CN.md:83`／
          // `data-list.zh-CN.md:42`（引文「强调展示性。网格布局无特定浏览顺序，每个对象拥有更平等的展示机会…」），几何同素材库网格。
          <ul
            className="grid gap-3"
            style={{ gridTemplateColumns: PROJECTS_GRID_TEMPLATE_COLUMNS }}
            data-testid="projects-list"
          >
            {visibleRows.map((row) => (
              // 一张卡＝`ProjectCard`（抽出；详情页也用同一张脸）。
              // 搬出来时 DOM 与类名**保持不变**，只为两处共用。
              <ProjectCard
                key={row.dir}
                row={row}
                onOpen={() => void handleSwitch(row)}
                openDisabled={pending}
                onOpenDetail={onOpenDetail ? () => onOpenDetail(row) : undefined}
                media={media}
                baseUrl={baseUrl}
              />
            ))}
          </ul>
        )}
      </div>

      {createOpen && (
        <div
          ref={createDialogRef}
          role="dialog"
          aria-modal="true"
          aria-label={PROJECTS_CREATE_TITLE}
          data-action-ui-id="create-project-dialog"
          tabIndex={-1}
          onKeyDown={handleCreateDialogKeyDown}
          className="absolute inset-0 z-10 flex items-center justify-center bg-black/40 p-6"
        >
          <div className="w-full max-w-[420px] rounded-lg border border-border bg-card p-4 shadow-lg">
            <h3 className="text-[13px] font-semibold">{PROJECTS_CREATE_TITLE}</h3>
            <label className="mt-3 block text-[12px] text-muted-foreground" htmlFor="create-project-name">
              {PROJECTS_CREATE_NAME_LABEL}
            </label>
            <input
              id="create-project-name"
              value={draftName}
              maxLength={PROJECT_NAME_INPUT_MAX_CHARS}
              placeholder={PROJECTS_CREATE_NAME_PLACEHOLDER}
              data-action-ui-id="create-project-name-input"
              onChange={(event) => setDraftName(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  void handleCreate();
                }
              }}
              className="mt-1 h-8 w-full rounded-md border border-border bg-transparent px-2 text-[13px] outline-none"
            />
            <p className="mt-3 rounded-md bg-muted p-2 text-[11px] leading-5 text-muted-foreground">
              {PROJECTS_CREATE_DESCRIPTION}
            </p>
            <div className="mt-3 flex justify-end gap-2">
              <Button type="button" variant="ghost" disabled={pending} onClick={closeCreateDialog}>
                {PROJECTS_CANCEL_LABEL}
              </Button>
              <Button
                type="button"
                disabled={!trimmedName || pending}
                data-action-ui-id="create-project-submit"
                onClick={() => void handleCreate()}
              >
                {pending ? PROJECTS_CREATING_LABEL : PROJECTS_CREATE_SUBMIT_LABEL}
              </Button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
