/** 搜索面的接线层。
 *
 * ## 十路来源（四路既有 ＋ 快捷操作（本地清单）＋ P-25 两条现成后端接口
 * ＋ P-25 三条全量列表）
 *
 * ★ P-309：原第 7 条「记忆」腿随偏好页记忆节撤除（记忆归 agent 自治，
 *   人肉搜索面无场景）；后端 `/api/memory/search` 与 MCP `memory` 工具未动。
 *
 * 每一类结果各发一发、再 `Promise.all` 合并；本前端（单工作区）落了下面这些：
 *
 * 0. **工作区取根**：`GET /api/workspace` → `dir`（文件那一路的前置，见下）；
 * 1. **画布节点**：`GET /api/canvas/search?query=&limit=20` → `matches`；
 * 2. **文件**：`GET /api/files/mention-search?workspace=&q=&limit=20` → `items`。
 *    它的 `workspace` 取**当前工作区根**——本前端没有工作区清单，改用
 *    `GET /api/workspace` 的 `dir`（`files_read.py:298-301` 自己写明"只读内存、不碰盘"，
 *    所以取一次缓存住即可，失败不缓存）。没有工作区（`dir` 为空）时**整支不发**。
 *
 * ★ **项目 ＋ 快捷操作补齐第四路与动作层**：
 *
 * 3. **项目**：`GET /api/projects` → `projects[]`，本地按 `scoreText([project.name])` 打分；
 * 4. **快捷操作**：`STATIC_RESULTS` 硬编码清单，**不发请求**（本地打分）。
 *
 * 这两路是"**本地结果**"——合成后**排一遍**（`sortResults`），与后端那两路各保各的序不同。
 *
 * ★ **P-25 追加三条腿**（三条现成后端接口，只接不改）；★ P-309 撤下记忆那条，现为两条：
 *
 * 5. **素材实体**：`GET /api/asset-center/search?q=&limit=20` → `{entities}`；
 * 6. **项目资产**：`GET /api/files/project-asset-mention-search?q=&limit=20` → `{items}`。
 *
 * 两条都只在**输入非空**后发（空查询闸在 `useCanvasSearch`，本文件不另设）。
 * 传输与逐条校验见 `searchApiLegs.ts`；结果塑形见 `searchResults.ts` 的两个 `build*Result`。
 *
 * ★ **P-25 追加三条「全量列表」腿**（不随查询变——开面第一次非空
 * 搜索各拉**一次全量**，之后本地过滤；缓存只在本次开面有效，关闭即弃）：
 *
 * 7. **流程库**：`GET /api/comfyui/workflows` → `{workflows}`；
 * 8. **技能包**：`GET /api/skills` → 裸数组；
 * 9. **音色**：`GET /api/speech/voices` → 裸数组。
 *
 * ★ P-140b：原第 11 条「模型目录」腿随模型台页签一起移除。
 *   （P-307 模型台恢复「模型包／模型目录」两页签；**搜索腿仍未接回**。）
 *
 * 三条腿的缓存与并发去重在 `searchListCache.ts`；本地过滤在 `searchResults.ts` 的三个
 * `build*Results`。一条腿失败照样只少一组结果（`settleSearchLeg`）。
 *
 * **动作层**（`executeSearchAction`）落在本文件：四条静态动作 ＋
 * 项目那一跳，翻译成本仓的 hash 导航（`useHashRoute`）。两类新结果复用既有动作型：
 * 素材实体＝`route:asset-center`、项目资产＝`route:asset-center-project-assets`
 * （页＋页签）。★ 记忆的 `settings:memory` 落点随 P-309 撤下（该节已不存在）。
 * 逐条落点见 `SEARCH_ACTION_SHELL_PAGES` 与 `handleExecuteAction` 的注释。
 *
 * **空查询那一屏**：本文件每开一次面取一次项目库、塑成
 * **默认组**（`defaultGroups`）递给对话框——见下面
 * `loadDefaultGroups` 那个 effect 与 `buildDefaultGroups` 的注。
 *
 * 未落的三处：多工作区遍历、`onNavigateSession` 导航、
 * 空白态三组里的 `recent`「最近访问」组（取数依赖「最近打开的工作区 ＋ 会话」，
 * 本部署没有这两样数据——缺口待后续批补齐）。
 *
 * ★ **项目那一路的形状**：本仓的项目库在网关那边、没有常驻 store ⇒ 落成
 * **每发取一次**（与另三路同形）。理由＝失败契约统一（`tagSearchLeg`），
 * 代价＝每发多一次本地目录扫（`GET /api/projects` 很轻）。
 *
 * ## 两处记录差异
 *
 * 1. **失败传播**：一路坏了不静默：错误必须上屏。★ **P-25 起口径为"一条腿失败不影响其他腿"**：
 *    八条网络腿各走 `settleSearchLeg`（内部仍走 `tagSearchLeg`），坏一条只少一组结果，
 *    其余腿照常上屏，错误条点名坏的那条（`searchLegErrors` → 对话框同一显示口）。
 *    ★ **每一发都带"是哪一路"**（`tagSearchLeg`，定案）：光说"搜索失败"
 *    用户不知道该修哪儿＝另一种静默；错误条因此是 `搜索失败（文件搜索）：…`。
 *    八条网络腿的标签与放法见 `searchLegs.ts` 模块头。
 * 2. **打开文件**：`onNavigateFile`＝`activateWorkspace(...)`
 *    ＋ `shell.openPath(absolutePath)`（**交系统默认程序**）。本仓库没有桌面层，
 *    等价物＝**新标签取原件** `/api/local-file?path=<绝对路径>`——
 *    既有做法＝`files/FilePanel.tsx` 头部"三处差异"第 2 条、`archive/ArchivePanel.tsx` 同款。
 *    绝对路径的拼法见 `absoluteWorkspacePath`。
 *
 * **挂在壳层**：本文件已从 `canvas/CanvasView.tsx` 移到
 * `shell/AppShell.tsx`，**全应用只挂一个实例**——顶栏搜索钮在所有页都显示，
 * 监听者也只有一处，首页/项目页才点得开。它因此**不再**依赖 `<ReactFlowProvider>`：
 * 画布定位走 `search/canvasFocusChannel.ts` 的跨层通道（window 事件 ＋ pending 槽，
 * 与 `shell/supportPanelChannel.ts` 同形）；画布侧由 `CanvasView` 里的
 * `CanvasFocusBridge` 收下请求、交给既有的 `useCanvasFocus`（只挪视口、不选中）。
 *
 * Why 用 `resolveGatewayBaseUrl` 而不是另起一份配置：与 `App.tsx` 的
 * `GATEWAY_BASE_URL` 是同一条规则（显式 env 优先、缺省同源代理），
 * 拆成两份迟早漂成两个地址。文件客户端同理（`createFilesClient` 缺省吃同一个函数）。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { resolveGatewayBaseUrl } from "../canvas/constants";
import { createFilesClient, localFileUrl } from "../files/filesApi";
import { createProjectsClient } from "../projects/projectsApi";
import { useHashRoute } from "../shell/useHashRoute";
import type { ShellPageId } from "../shell/shellConstants";
import { searchCanvasNodes } from "./canvasSearchClient";
import {
  buildAssetEntityResult,
  buildCanvasResult,
  buildDefaultGroups,
  buildFileResult,
  buildHubProjectResults,
  buildProjectAssetResult,
  buildSkillPackageResults,
  buildStaticResults,
  buildVoiceResults,
  buildWorkflowResults,
  sortResults,
  type FileSearchResult,
  type ResultGroup,
  type SearchResult,
} from "./searchResults";
import type { StaticRouteTarget } from "./searchStatic";
import { SEARCH_RESULT_LIMIT } from "./searchConstants";
import {
  SearchLegError,
  settleSearchLeg,
  tagSearchLeg,
  type SearchLegOutcome,
  type SearchListLegId,
} from "./searchLegs";
import {
  fetchSkillList,
  fetchVoiceList,
  fetchWorkflowList,
  searchAssetEntities,
  searchProjectAssetMentions,
} from "./searchApiLegs";
import {
  createSearchListCache,
  type SearchListCache,
  type SearchListRows,
} from "./searchListCache";
import { requestSupportPanel } from "../shell/supportPanelChannel";
import {
  ASSETS_PROJECT_ASSETS_TAB_ID,
  ASSETS_VOICES_TAB_ID,
  requestAssetsTab,
} from "../shell/shellFocusChannel";
import {
  CanvasSearchDialog,
  type SearchCloseMethod,
  type SearchCloseOptions,
} from "./CanvasSearchDialog";
import { requestCanvasNodeFocus } from "./canvasFocusChannel";
import { useGlobalSearchTrigger } from "./useGlobalSearchTrigger";

const GATEWAY_BASE_URL = resolveGatewayBaseUrl();

/** 画布结果的落点页。`navigateAndFocusCanvas`先导航到工作区、
 * 再 fire `canvas_focus`；本仓的单工作区对应物＝工作台页 ＋ 本通道。 */
const WORKSPACE_PAGE_ID: ShellPageId = "workspace";

/** `route` 动作的 target ⇒ 本仓九页里的那一页（`executeSearchAction` 的
 * `case "route"` 那一支）。
 *
 * ⚠️ **落点比 target 粗**（逐条记录，别当成漏做）：
 * - `skills-*` **四个 target 是同一页的四个页签**（`/skills?tab=…`）；
 *   本仓只有**一页**技能包（`shell/pages/SkillsPage.tsx`，页内不分页签）
 *   ⇒ 四个 target 落同一页；
 * - `asset-center` 是独立路由页，本仓对应物＝素材库页（九页里的 `assets`）。
 *
 * ★ `changelog` 与 `help` **不进这张表**——它们不是页：前者是顶栏「支持」里那块
 * 更新日志面板（「做到顶栏，可以弹出日志」），后者是使用说明面板（`help:shortcuts`;
 * 本仓没有快捷键设置页）。硬塞一格＝把"跳页"当"开面板"，那是另一种假接线。
 * 分派都在 `handleExecuteAction` 的 `case "route"` 里单独一支（`requestSupportPanel`）。
 * 带 changelog 的那条静态结果（`help:changelog`）在 `STATIC_RESULTS`，见 `searchStatic.ts`。
 * `projects` target 本仓没有条目发出它。
 *
 * ⇒ 表的**键**＝落点是壳页的那些 target（`StaticRouteTarget` 去掉 `"changelog"` 与
 * `"help"`，见 `ShellPageRouteTarget`）。 */
export type ShellPageRouteTarget = Exclude<StaticRouteTarget, "changelog" | "help">;

export const SEARCH_ACTION_SHELL_PAGES: Readonly<Record<ShellPageRouteTarget, ShellPageId>> = {
  "asset-center": "assets",
  // P-25：页是素材库页，页内「项目资产」页签另走 `shellFocusChannel` 投递。
  "asset-center-project-assets": "assets",
  // P-25：全量列表的落点。前两枚直接落页；`asset-center-voices` 落素材库页，
  // 页内「音色」页签另走 `shellFocusChannel`（见 `handleExecuteAction` 的那条分支）。
  // ★ 音色从模型台迁入素材库，target 由 `models-voices` 改名而来。
  workflows: "workflows",
  skills: "skills",
  "asset-center-voices": "assets",
  "skills-community": "skills",
  "skills-plugins": "skills",
  "skills-mine-skills": "skills",
  "skills-mine-plugins": "skills",
};

/** 工作区根 ＋ 工作区相对路径 → 绝对路径。
 *
 * 做法：前导分隔符剥掉、尾部反斜杠剥掉、以 `/` 相接——**不"顺手"把 `/` 转成 `\`**：
 * Windows 上会得到 `D:\ws/a.png` 那种混用串，Node 与 Python 两端都吃。 */
export function absoluteWorkspacePath(workspacePath: string, relativePath: string): string {
  const normalized = relativePath.replace(/^[/\\]+/, "");
  return `${workspacePath.replace(/[/\\]+$/, "")}/${normalized}`;
}

export function CanvasSearchOverlay(): React.ReactElement | null {
  const [open, setOpen] = useState(false);
  const { navigate, pageId } = useHashRoute();
  const files = useMemo(() => createFilesClient(), []);
  const projects = useMemo(() => createProjectsClient({ baseUrl: GATEWAY_BASE_URL }), []);
  // 工作区根缓存：只在**成功**那一格写（失败不缓存 ⇒ 下一发再试）。
  const workspaceDirRef = useRef<string | null>(null);
  // P-25：四条全量列表的**开面缓存**。开面建、关面弃（下方 effect）——
  // 空查询不会用到它（第一次非空搜索才 `load`），之后换字只本地过滤。
  const listCacheRef = useRef<SearchListCache | null>(null);
  // 空查询那一屏的默认组（件二）。三态：`null` ＝ 本发还没回来；数组 ＝ 可上屏；
  // 取数失败＝空数组 ＋ `defaultGroupsError` 非空（错误走对话框那个条，不静默）。
  const [defaultGroups, setDefaultGroups] = useState<readonly ResultGroup[] | null>(null);
  const [defaultGroupsError, setDefaultGroupsError] = useState<Error | null>(null);
  // 本发里**挂了的那几条腿**（P-25）：一条腿失败只少一组结果，错误条照旧点名，
  // 但不许把其余腿的结果一起吞掉（口径变更见 `searchLegs.ts` 的 `settleSearchLeg`）。
  const [searchLegErrors, setSearchLegErrors] = useState<readonly Error[]>([]);

  /** 打开前拿着焦点的元素（点击触发钮那条路就是 `global-search.trigger`）。
   *  Why 要自己记：本面由外部条件渲染卸载（`if (!open) return null`），不是 Radix
   *  自己关的 —— Radix 的 restore-focus 不会跑，Escape 后焦点会掉到 body（P-121）。 */
  const previouslyFocusedRef = useRef<HTMLElement | null>(null);
  /** 哪些关闭要归还焦点：Escape（keyboard）与点外空白/遮罩（dialog + restoreFocus）。
   *  选结果（select）会把焦点交给导航目标；点外到可聚焦控件时也不抢（focusTarget
   *  指那个控件，effect 里补一次 focus 兜底 preventDefault 压掉默认聚焦的情况）。 */
  const restoreFocusAfterCloseRef = useRef(false);
  /** 点外到可聚焦控件时的落点；用完即清（不留给下一次开面）。 */
  const focusTargetAfterCloseRef = useRef<HTMLElement | null>(null);
  const openSearch = useCallback((): void => {
    const active = document.activeElement;
    previouslyFocusedRef.current = active instanceof HTMLElement ? active : null;
    setOpen(true);
  }, []);
  useGlobalSearchTrigger(openSearch);

  /** 空查询默认组那一发的取数 —— **每开一次面取一次**。
   *
   * Why 每开一次：本仓项目库在网关那边、没有常驻 store ⇒
   * 与搜索那一路同一条做法（"每发取一次"）——这里只是把它同样用在"开面"这一格。
   *
   * Why **不**在开头把 `defaultGroups` 清回 `null`：留着上一次的组当底、新数据回来再替换
   * （重开面不闪空窗）；状态机那一步由对话框的 `groupsPending` 兜（首开那一格）。
   *
   * Why 失败落 `[]` ＋ 错误：组是空表（不上屏假数据），错误条照 `tagSearchLeg` 带上
   * 「项目库」这一路的名字——与输入后那一路的失败文案同形（同一件事两处一个说法）。 */
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setDefaultGroupsError(null);
    void tagSearchLeg("projects", async () => (await projects.listProjects()).projects).then(
      (rows) => {
        if (!cancelled) setDefaultGroups(buildDefaultGroups(rows));
      },
      (error: unknown) => {
        if (cancelled) return;
        setDefaultGroups([]);
        setDefaultGroupsError(error instanceof Error ? error : new Error(String(error)));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [open, projects]);

  /** 四条全量列表的开面缓存——**每开一次一份、关闭即弃**（P-25）。
   *
   * Why 绑在开面上、而不是逐发搜索信号上：`useCanvasSearch` 每换一个字就撤上一发；
   * 若列表腿用那一发的信号，换字会把在飞的**全量**拉取撤掉、下一发又重拉
   * （"只拉一次"当场失效）。开面信号只在关面时 abort。 */
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    listCacheRef.current = createSearchListCache(controller.signal);
    return () => {
      controller.abort();
      listCacheRef.current = null;
    };
  }, [open]);

  /** 取一条列表腿（缓存命中/在飞/新发三态由 `searchListCache` 管）。 */
  const loadListLeg = useCallback(
    <K extends SearchListLegId>(
      leg: K,
      fetcher: (signal: AbortSignal) => Promise<SearchListRows[K]>,
    ): Promise<SearchLegOutcome<SearchListRows[K]>> => {
      const cache = listCacheRef.current;
      if (cache === null) {
        // 防御：本组件只在开面时渲染对话框，正常路径走不到——真走到就明说，不静默当空结果。
        return Promise.resolve({
          ok: false,
          error: new SearchLegError(leg, new Error("搜索面未打开：列表缓存不存在")),
        });
      }
      return cache.load(leg, fetcher);
    },
    [],
  );

  const resolveWorkspaceDir = useCallback(
    async (signal: AbortSignal): Promise<string> => {
      const cached = workspaceDirRef.current;
      if (cached !== null) return cached;
      const info = await files.getWorkspace(signal);
      workspaceDirRef.current = info.dir;
      return info.dir;
    },
    [files],
  );

  const runSearch = useCallback(
    async (query: string, signal: AbortSignal): Promise<SearchResult[]> => {
      // 每一发先清上一发的腿错误；本发结束后只留这一发的（撤单那一发不写回）。
      setSearchLegErrors([]);
      // 八条网络腿并发（工作区取根并在文件腿内），**每条单独结算**：一条腿失败不影响
      // 其他腿（`settleSearchLeg`）。本地清单（快捷操作）不发请求。
      // （P-309 撤下 `memory` 腿、P-140b 撤下模型目录腿后，现为 8 条网络腿。）
      const [
        canvasOutcome,
        filesOutcome,
        projectsOutcome,
        assetCenterOutcome,
        projectAssetOutcome,
        workflowsOutcome,
        skillsOutcome,
        voicesOutcome,
      ] = await Promise.all([
        // 每一发都套 `tagSearchLeg`：挂的时候带上"是哪一路"（定案，
        // 见 `searchLegs.ts` 模块头——静默降级＝假阴性，报错比漏报安全）。
        settleSearchLeg("canvas", () =>
          searchCanvasNodes(query, { baseUrl: GATEWAY_BASE_URL, signal }),
        ),
        settleSearchLeg("files", async () => {
          const workspaceDir = await tagSearchLeg("workspace", () =>
            resolveWorkspaceDir(signal),
          );
          if (!workspaceDir) return [];
          const mention = await tagSearchLeg("files", () =>
            files.mentionSearch(
              { workspace: workspaceDir, q: query, limit: SEARCH_RESULT_LIMIT },
              signal,
            ),
          );
          return mention.items;
        }),
        // 项目那一类。本仓的项目库在网关那边，没有常驻 store
        // ⇒ 每发现取（`GET /api/projects`，很轻）；不是搜索时从 prop 读环境量。
        // ⇒ 落成**每发取一次**（失败契约统一，见模块头「项目那一路的形状」）。
        settleSearchLeg("projects", async () => (await projects.listProjects()).projects),
        // P-25：两条现成后端搜索接口（素材实体 / 项目资产；记忆随 P-309 撤下）。
        settleSearchLeg("assetCenter", () =>
          searchAssetEntities(query, { baseUrl: GATEWAY_BASE_URL, signal }),
        ),
        settleSearchLeg("projectAssets", () =>
          searchProjectAssetMentions(query, { baseUrl: GATEWAY_BASE_URL, signal }),
        ),
        // P-25：四条**全量列表**腿（不随查询变——开面第一次非空搜索各拉一次，
        // 之后走 `searchListCache`；成功才缓存、失败下一次搜索重试）。
        loadListLeg("workflows", (listSignal) =>
          fetchWorkflowList({ baseUrl: GATEWAY_BASE_URL, signal: listSignal }),
        ),
        loadListLeg("skills", (listSignal) =>
          fetchSkillList({ baseUrl: GATEWAY_BASE_URL, signal: listSignal }),
        ),
        loadListLeg("voices", (listSignal) =>
          fetchVoiceList({ baseUrl: GATEWAY_BASE_URL, signal: listSignal }),
        ),
      ]);

      const legErrors: SearchLegError[] = [
        canvasOutcome,
        filesOutcome,
        projectsOutcome,
        assetCenterOutcome,
        projectAssetOutcome,
        workflowsOutcome,
        skillsOutcome,
        voicesOutcome,
      ].flatMap((outcome) => (outcome.ok ? [] : [outcome.error]));
      setSearchLegErrors(legErrors);

      // 本地两支（项目 ＋ 快捷操作）：快捷操作是**本地清单**，项目腿挂了它照旧上屏。
      const localResults = sortResults([
        ...(projectsOutcome.ok
          ? buildHubProjectResults(projectsOutcome.value, query)
          : []),
        ...buildStaticResults(query),
      ]);

      return [
        ...localResults,
        ...(assetCenterOutcome.ok
          ? assetCenterOutcome.value.map(buildAssetEntityResult)
          : []),
        ...(projectAssetOutcome.ok
          ? projectAssetOutcome.value.map(buildProjectAssetResult)
          : []),
        ...(canvasOutcome.ok ? canvasOutcome.value.map(buildCanvasResult) : []),
        ...(filesOutcome.ok ? filesOutcome.value.map(buildFileResult) : []),
        // P-25：四条全量列表 → **本地过滤**（大小写不敏感、匹配名/描述/关键字段，
        // 上限 `SEARCH_RESULT_LIMIT`；次序保持源表序）。
        ...(workflowsOutcome.ok
          ? buildWorkflowResults(workflowsOutcome.value, query)
          : []),
        ...(skillsOutcome.ok
          ? buildSkillPackageResults(skillsOutcome.value, query)
          : []),
        ...(voicesOutcome.ok ? buildVoiceResults(voicesOutcome.value, query) : []),
      ];
    },
    [files, projects, resolveWorkspaceDir, loadListLeg],
  );

  const handleClose = useCallback(
    (method: SearchCloseMethod, options?: SearchCloseOptions): void => {
      restoreFocusAfterCloseRef.current =
        method === "keyboard" || options?.restoreFocus === true;
      focusTargetAfterCloseRef.current = options?.focusTarget ?? null;
      setOpen(false);
      // 腿错误不跨次保留：关面即清（下次开面/发搜索重新结算）。
      setSearchLegErrors([]);
    },
    [],
  );

  // Why 等 `open` 落成 false 再还焦点，而不在 handleClose 里同步 focus：Radix 的
  // 模态焦点圈在本面卸载前仍会监听 focusin，同步把焦点挪出去会被它拉回；等对话框
  // 真正卸载后再还给"打开前那个元素"，才落得住（e2e 核对症状：焦点掉 body）。
  useEffect(() => {
    if (open) return;
    const shouldRestore = restoreFocusAfterCloseRef.current;
    restoreFocusAfterCloseRef.current = false;
    const focusTarget = focusTargetAfterCloseRef.current;
    focusTargetAfterCloseRef.current = null;
    if (shouldRestore) {
      const target = previouslyFocusedRef.current;
      previouslyFocusedRef.current = null;
      if (target !== null && target.isConnected) target.focus();
      return;
    }
    // 点外到可聚焦控件：焦点留给它。preventDefault 可能压掉了浏览器默认聚焦，
    // 这里补一次（span/图标点中时 focusTarget 已是 closest 出来的按钮/输入框）。
    if (focusTarget !== null && focusTarget.isConnected) focusTarget.focus();
  }, [open]);

  /** 画布结果的出口（`onNavigateCanvasNode` → `navigateAndFocusCanvas`）。
   *
   * 次序＝**先导航、再投递**。
   * 当前不在工作台时，事件必然早于画布挂载——通道的 pending 槽把它留给画布挂载时
   * 消费，请求不丢（见 `canvasFocusChannel.ts` 头注「时序：pending 槽」）。
   * 只挪视口、不选中节点：选择语义留在 `useCanvasFocus` / 调度器那一头（既有事实）。 */
  const handleNavigateNode = useCallback(
    (nodeId: string): void => {
      if (pageId !== WORKSPACE_PAGE_ID) navigate(WORKSPACE_PAGE_ID);
      requestCanvasNodeFocus(nodeId);
    },
    [navigate, pageId],
  );

  /** `executeSearchAction` ——
   * **按 `action.type` 分派，不是按 `category`**（四支 switch：`open-project` /
   * `route` / `settings` / `new-project`；`query` 那一型在对话框里就被拦下了，走不到这里）。
   *
   * 返回 `false` ＝ **别关面**（项目被隐藏时先恢复可见性、失败就留着面；
   * 本仓没有"隐藏项目"这一层 ⇒ **四条真动作恒返回真**，这个返回值留着是为了不动调用点的契约。
   * `query` 那一支的 `false` 是**防御性的**，不是正常路径——它正常在对话框里就被拦下了）。 */
  const handleExecuteAction = useCallback(
    (result: SearchResult): boolean => {
      const action = "action" in result ? result.action : undefined;
      if (!action) return true;
      switch (action.type) {
        case "open-project":
          // `navigate({to:"/projects/$projectId"})`——本仓的
          // 对应物是 hash 第二段（`#/projects/<目录>`，见 `shell/useHashRoute.ts` 头注）。
          navigate("projects", action.projectId);
          return true;
        case "route":
          // ★ `changelog` 单独一支：它**不是页**——落点是顶栏「支持」里
          // 那块更新日志面板（「做到顶栏，可以弹出日志」），走 `supportPanelChannel`
          // 那条口，**不查 `SEARCH_ACTION_SHELL_PAGES`**（那张表的值域全是 `ShellPageId`）。
          // 本仓的 route→面板翻译是**有意**的形态差异，差异点在这里。
          if (action.target === "changelog") {
            requestSupportPanel("changelog");
            return true;
          }
          // ★ P-313：`help:shortcuts` 改投**使用说明面板**——本仓没有
          // "快捷键设置页"，偏好页里也没有快捷键一节；面板里这一节是真的（见
          // `helpContent.ts` 的「快捷键」）。与 changelog 同一形态：数据是 route，
          // 动作层把它翻译成"开面板"，不进 `SEARCH_ACTION_SHELL_PAGES` 那张页映射表。
          if (action.target === "help") {
            requestSupportPanel("help");
            return true;
          }
          // P-25：项目资产与音色都不是页、是素材库页里的一个页签——
          // 先导航、再投递（目标页后挂载也不丢，见 `shell/shellFocusChannel.ts` 的 pending 槽）。
          // ★ 音色从模型台迁入素材库（target 改名 `asset-center-voices`）；
          // 模型目录的搜索腿已随 P-140b 撤下（页签已恢复，腿未接回）。
          if (
            action.target === "asset-center-project-assets" ||
            action.target === "asset-center-voices"
          ) {
            navigate(SEARCH_ACTION_SHELL_PAGES[action.target]);
            requestAssetsTab(
              action.target === "asset-center-project-assets"
                ? ASSETS_PROJECT_ASSETS_TAB_ID
                : ASSETS_VOICES_TAB_ID,
            );
            return true;
          }
          navigate(SEARCH_ACTION_SHELL_PAGES[action.target]);
          return true;
        case "settings":
          // 本仓没有设置对话框，对应物＝偏好页。★ P-309：记忆那档随偏好页记忆节撤除
          // （记忆归 agent 自治），`section` 只剩 `general` ⇒ 只导航、无页内投递；
          // 偏好小节通道已整段删除（见 `shellFocusChannel.ts` 头注）。
          navigate("preferences");
          return true;
        case "new-project":
          // `requestNewProject()` 直接开新建项目对话框；
          // 本仓那颗钮长在项目页的面板里 ⇒ 落成"跳到项目页"。
          navigate("projects");
          return true;
        case "query":
          // **正常走不到这里**：对话框在 `handleSelect` 里就把它拦下了。
          // 真走到＝那条拦截坏了——**不静默**（静默吞掉的话用户点一下什么都没发生，
          // 与"点了没结果的假控件"是同一类事故）；留着面 + 一条日志，交给排障。
          console.error("search: a `query` action reached the executor (dialog interception broken)");
          return false;
      }
    },
    [navigate],
  );

  const handleNavigateFile = useCallback((result: FileSearchResult): void => {
    // 闸：工作区身份缺失就什么都不做——本前端对应"工作区根还没取到手"这一格
    // （正常路径取不到就走不到这里：那一发搜索本来也会失败）。
    const workspaceDir = workspaceDirRef.current;
    if (!workspaceDir) return;
    window.open(
      localFileUrl(absoluteWorkspacePath(workspaceDir, result.data.path)),
      "_blank",
      "noopener,noreferrer",
    );
  }, []);

  // `TopbarSearchDialogLazy` 的第一句就是 `if (!open) return null;`
  // ——关掉即卸载，搜索状态不跨次保留。
  if (!open) return null;

  return (
    <CanvasSearchDialog
      runSearch={runSearch}
      onClose={handleClose}
      onNavigateNode={handleNavigateNode}
      onNavigateFile={handleNavigateFile}
      onExecuteAction={handleExecuteAction}
      defaultGroups={defaultGroups}
      defaultGroupsError={defaultGroupsError}
      searchLegErrors={searchLegErrors}
    />
  );
}
