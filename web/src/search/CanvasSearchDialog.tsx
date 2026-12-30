/** 全局搜索面：输入、筛选、结果分组与选中分派。
 *
 * 壳层＝Dialog（Radix）＋ Command（cmdk）：开合动画、焦点圈、Escape、点外关闭
 * 归 Dialog；↑↓/Enter/悬停选中/滚动归 Command。结果全部由 `runSearch` 供数
 * （`shouldFilter={false}`），本组件只做分组、筛选、选中与分派。
 *
 * 四处不显眼但必须保持不变的机制：
 *
 * 1. **选中态桥**：cmdk 的选中是"值"，本组件的选中是"序号"。`Command` 的
 *    `value` 取当前序号对应结果的 id，`onValueChange` 再按 id 反查序号；
 *    结果变少时把序号夹回末条（clamp effect）。
 * 2. **关闭都带理由**：Escape → "keyboard"；点外 → "dialog"（可聚焦目标另有
 *    焦点归还分档）；选中结果 → "select"。Root 因此不给 `onOpenChange`，
 *    无理由的自关不该绕过关闭方法契约。
 * 3. **对话框不命名**：不渲染 Title/Description——挂同名 label 会与输入框的
 *    aria-label 在无障碍树上撞成两个同名节点；Description 一侧显式关闭。
 * 4. **关闭即卸载**：本面只在打开时挂载；卸载时撤掉在飞请求、取消待执行的帧。
 *
 * 空查询那一屏由 `defaultGroups` 三态驱动：缺省＝老用法（空态）、`null`＝
 * 取数未回（不出空态，避免一闪而过的假信息）、数组＝整组替换搜索分组。
 */

import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";
import type { ReactElement, RefObject } from "react";
import { Loader2, Search } from "lucide-react";

import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Command, CommandGroup, CommandItem, CommandList } from "@/components/ui/command";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { cn } from "@/lib/utils";
import { useCanvasSearch } from "./useCanvasSearch";
import {
  groupResults,
  primaryFilterGroupOf,
  PRIMARY_FILTER_GROUPS,
  resultMatchesPrimaryFilter,
  resultTypeLabel,
  formatRelativeTime,
  type FileSearchResult,
  type PrimaryFilterGroup,
  type PrimaryFilterId,
  type ResultGroup,
  type SearchResult,
} from "./searchResults";
import {
  SEARCH_SCOPE_ARIA_LABEL,
  INITIAL_SELECTED_INDEX,
  SEARCH_EMPTY_SUBTITLE,
  SEARCH_EMPTY_TITLE_TEMPLATE,
  SEARCH_FOOTER_CLOSE_LABEL,
  SEARCH_FOOTER_KEYS,
  SEARCH_FOOTER_NAVIGATE_LABEL,
  SEARCH_FOOTER_OPEN_LABEL,
  SEARCH_INPUT_ARIA_LABEL,
  SEARCH_INPUT_PLACEHOLDER,
  SEARCH_LOADING_LABEL,
  SEARCH_RESULTS_ARIA_LABEL,
} from "./searchConstants";
import { formatSearchFailure } from "./searchLegs";
import { FOCUSABLE_ELEMENTS_SELECTOR, isFocusableElement } from "../lib/useDialogFocusTrap";

/** 关闭原因。遥测层本组件不实现，但方法名留在关闭回调上，将来接遥测不用改调用点。 */
export type SearchCloseMethod = "select" | "keyboard" | "dialog";

/** 关闭时要不要把焦点还给打开前的触发钮；点外到可聚焦控件时由调用方说“不还”，
 *  `focusTarget` 是那个控件（重开面/卸载后补 focus 用）。 */
export interface SearchCloseOptions {
  restoreFocus?: boolean;
  focusTarget?: HTMLElement | null;
}

export interface CanvasSearchDialogProps {
  /** 一发搜索的执行体（收 query 与取消信号）——**已经塑形好的结果**：两路来源
   * 由接线层合并并用 `build*Result` 造好，对话框只管分组、筛选、选中、分派。 */
  runSearch: (query: string, signal: AbortSignal) => Promise<SearchResult[]>;
  onClose(method: SearchCloseMethod, options?: SearchCloseOptions): void;
  /** 打开时把焦点送进输入框（`requestAnimationFrame`）。 */
  onOpenFocusRequest?(): void;
  onNavigateNode(nodeId: string): void;
  /** 文件结果的出口。 */
  onNavigateFile(result: FileSearchResult): void;
  /** 带 `action` 的那类结果的出口。**返回 `false` ＝ 别关这面**；本仓当前
   *  四支恒真，接口留着是为了不动调用点的契约。 */
  onExecuteAction?(result: SearchResult): boolean | void;
  /** 空查询那一屏的**默认组**。三态见模块头：
   *  缺省（`undefined`）＝本面没有这条数据 ⇒ 空查询照旧走空态；
   *  `null` ＝取数还没回来；数组 ⇒ 整组替换 `groupResults(results)` 的位置。 */
  defaultGroups?: readonly ResultGroup[] | null;
  /** 默认组那一路的取数错误（空查询下 `runSearch` 一发都不发，错误走同一个显示口）。 */
  defaultGroupsError?: Error | null;
  /** 本发里**挂了的那几条腿**：一条腿失败不影响其余腿，错误与结果同时上屏；
   *  空查询那一屏不显示它（那屏不发搜索腿）。缺省＝老用法。 */
  searchLegErrors?: readonly Error[];
}

// ── 对话框状态机 ──────────────────────────────────────────────────────

interface DialogState {
  readonly query: string;
  readonly selectedIndex: number;
  readonly primaryFilter: PrimaryFilterId;
}

type DialogAction =
  | { readonly kind: "type"; readonly value: string }
  | { readonly kind: "apply-suggested-query"; readonly value: string }
  | { readonly kind: "move-selection"; readonly index: number }
  | { readonly kind: "clamp-selection"; readonly itemCount: number }
  | { readonly kind: "switch-filter"; readonly filter: PrimaryFilterId }
  | { readonly kind: "reset" };

const FRESH_DIALOG_STATE: DialogState = {
  query: "",
  selectedIndex: INITIAL_SELECTED_INDEX,
  primaryFilter: "all",
};

/** 状态迁移：只在值真变了时换新对象——与按字段 setState 的"同值不重渲染"对齐。 */
function reduceDialogState(state: DialogState, action: DialogAction): DialogState {
  switch (action.kind) {
    case "type":
      return action.value === state.query ? state : { ...state, query: action.value };
    case "apply-suggested-query":
      // 查询型动作是"换个词再搜一次"，不是导航：词回填、选中归零、面不关。
      if (action.value === state.query && state.selectedIndex === INITIAL_SELECTED_INDEX) {
        return state;
      }
      return { ...state, query: action.value, selectedIndex: INITIAL_SELECTED_INDEX };
    case "move-selection":
      return action.index === state.selectedIndex
        ? state
        : { ...state, selectedIndex: action.index };
    case "clamp-selection": {
      const limit = action.itemCount === 0 ? INITIAL_SELECTED_INDEX : action.itemCount - 1;
      const clamped = Math.min(state.selectedIndex, limit);
      return clamped === state.selectedIndex ? state : { ...state, selectedIndex: clamped };
    }
    case "switch-filter":
      if (
        action.filter === state.primaryFilter &&
        state.selectedIndex === INITIAL_SELECTED_INDEX
      ) {
        return state;
      }
      return {
        ...state,
        primaryFilter: action.filter,
        selectedIndex: INITIAL_SELECTED_INDEX,
      };
    case "reset":
      return state.query === FRESH_DIALOG_STATE.query &&
        state.selectedIndex === FRESH_DIALOG_STATE.selectedIndex &&
        state.primaryFilter === FRESH_DIALOG_STATE.primaryFilter
        ? state
        : FRESH_DIALOG_STATE;
  }
  return state;
}

// ── 取数视图的纯函数 ──────────────────────────────────────────────────

/** 一行结果 ＋ 它在**平铺序**里的下标（行尾埋点与选中序号都吃它）。 */
interface IndexedResultRow {
  readonly item: SearchResult;
  readonly flatIndex: number;
}

interface IndexedResultGroup {
  readonly id: string;
  readonly label: string;
  readonly rows: readonly IndexedResultRow[];
}

/** 按当前筛选收窄：逐组过滤，空组丢掉。 */
function narrowGroups(
  groups: readonly ResultGroup[],
  filter: PrimaryFilterId,
): ResultGroup[] {
  const narrowed: ResultGroup[] = [];
  for (const group of groups) {
    const items = group.items.filter((item) => resultMatchesPrimaryFilter(item, filter));
    if (items.length === 0) continue;
    narrowed.push({ id: group.id, label: group.label, items });
  }
  return narrowed;
}

/** 一次遍历同时产出"带下标的分组"与"平铺数组"——两者顺序天然一致。 */
function indexGroups(groups: readonly ResultGroup[]): {
  groups: IndexedResultGroup[];
  flat: SearchResult[];
} {
  const flat: SearchResult[] = [];
  const indexed: IndexedResultGroup[] = [];
  for (const group of groups) {
    const rows: IndexedResultRow[] = [];
    for (const item of group.items) {
      rows.push({ item, flatIndex: flat.length });
      flat.push(item);
    }
    indexed.push({ id: group.id, label: group.label, rows });
  }
  return { groups: indexed, flat };
}

/** 错误条的内容：主错误在前，本发挂掉的各条腿按合并层给的顺序跟在后面。 */
function collectFailures(
  primary: Error | null,
  legErrors: readonly Error[] | undefined,
  withLegErrors: boolean,
): readonly Error[] {
  const failures: Error[] = [];
  if (primary !== null) failures.push(primary);
  if (withLegErrors) failures.push(...(legErrors ?? []));
  return failures;
}

/** 无 `action` 的结果只有两类出口；调用方保证"先关面、再分派"的次序。 */
interface ResultNavigators {
  readonly openFile: (result: FileSearchResult) => void;
  readonly focusNode: (nodeId: string) => void;
}

function navigateByCategory(result: SearchResult, navigators: ResultNavigators): void {
  if (result.category === "file") {
    navigators.openFile(result);
    return;
  }
  if (result.category === "canvas") {
    navigators.focusNode(result.data.id);
  }
}

/** 把"聚焦输入框"排到下一帧；返回撤销函数，卸载时可以掐掉尚未执行的那一帧。 */
function focusInputOnNextFrame(input: RefObject<HTMLInputElement | null>): () => void {
  const frameHandle = requestAnimationFrame(() => {
    const field = input.current;
    if (field !== null) field.focus();
  });
  return () => {
    cancelAnimationFrame(frameHandle);
  };
}

// ── 子件 ──────────────────────────────────────────────────────────────

const FILTER_TAB_BASE_CLASS =
  "h-9 flex-none cursor-pointer border-0 border-b-2 border-solid bg-transparent px-2 font-sans text-[13px] whitespace-nowrap transition-colors";
const FILTER_TAB_ACTIVE_CLASS = "border-foreground font-semibold text-foreground";
const FILTER_TAB_IDLE_CLASS = "border-transparent text-muted-foreground hover:text-foreground";
const KEYCAP_CLASS =
  "rounded-sm border border-border bg-muted px-1.5 py-px font-mono leading-none text-secondary-foreground";

interface SearchInputBarProps {
  readonly inputRef: RefObject<HTMLInputElement | null>;
  readonly query: string;
  readonly loading: boolean;
  readonly onQueryChange: (value: string) => void;
}

/** 头部输入带：图标、输入框、加载指示。输入框**不带盒子**——这条横带就是
 *  它的框，所以不套 ui/input（套了反而要逐条压掉它的边框）。 */
function SearchInputBar({
  inputRef,
  query,
  loading,
  onQueryChange,
}: SearchInputBarProps): ReactElement {
  return (
    <div className="flex flex-none items-center gap-2.5 border-b border-border px-4">
      <Search aria-hidden="true" className="size-4 flex-none text-muted-foreground" />
      <input
        ref={inputRef}
        type="text"
        className="h-11 min-w-0 flex-1 border-0 bg-transparent text-[16px] text-foreground outline-none placeholder:text-muted-foreground"
        value={query}
        onChange={(event) => onQueryChange(event.target.value)}
        placeholder={SEARCH_INPUT_PLACEHOLDER}
        aria-label={SEARCH_INPUT_ARIA_LABEL}
        data-action-ui-id="global-search.input"
      />
      {loading && (
        <Loader2 aria-hidden="true" className="size-4 flex-none animate-spin text-muted-foreground" />
      )}
    </div>
  );
}

interface SearchFilterBarProps {
  readonly activeGroup: PrimaryFilterGroup;
  readonly selectedFilter: PrimaryFilterId;
  readonly onGroupClick: (group: PrimaryFilterGroup) => void;
  readonly onScopeChange: (value: string) => void;
}

/** 筛选带：顶层四组页签 ＋ 组内子筛下拉（"全部"组没有子筛）。 */
function SearchFilterBar({
  activeGroup,
  selectedFilter,
  onGroupClick,
  onScopeChange,
}: SearchFilterBarProps): ReactElement {
  return (
    <div className="flex flex-none items-center gap-1 border-b border-border px-4">
      {PRIMARY_FILTER_GROUPS.map((group) => {
        // 组选中态按"当前筛选属于哪一组"算：组内切子筛时组页签保持选中。
        const active = activeGroup.id === group.id;
        return (
          <button
            key={group.id}
            type="button"
            aria-pressed={active}
            data-action-ui-id={`global-search.filter.${group.id}`}
            // 形制是 2px 下划线、无圆角无底，所以不套 ui/button。本仓不引
            // preflight：裸 button 的 UA 边框与底色要显式压掉。选中态走墨黑
            // （"当前位置"归墨黑管），橙色只做小面积信号。
            className={cn(
              FILTER_TAB_BASE_CLASS,
              active ? FILTER_TAB_ACTIVE_CLASS : FILTER_TAB_IDLE_CLASS,
            )}
            onClick={() => onGroupClick(group)}
          >
            {group.label}
          </button>
        );
      })}
      {activeGroup.filters.length > 0 && (
        // 组内子筛用下拉：十几项摆成第二排会重新"看晕"。
        <div className="ml-auto flex-none">
          <NativeSelect
            aria-label={SEARCH_SCOPE_ARIA_LABEL}
            data-action-ui-id="global-search.filter.scope"
            size="sm"
            // 高度与页签行对齐；宽度封顶，长标签也不挤掉页签。
            className="h-9 w-auto max-w-[240px] rounded-sm bg-background py-0 pr-7 pl-2 text-[12px]"
            value={selectedFilter}
            onChange={(event) => onScopeChange(event.target.value)}
          >
            {activeGroup.filters.map((filter) => (
              <NativeSelectOption key={filter.id} value={filter.id}>
                {filter.label}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
      )}
    </div>
  );
}

/** 错误条：可以多条（一条腿失败不影响其他腿，每条各占一行）。 */
function SearchFailureNotice({
  errors,
}: {
  readonly errors: readonly Error[];
}): ReactElement | null {
  if (errors.length === 0) return null;
  return (
    <div
      role="alert"
      data-action-ui-id="global-search.error"
      className="mx-4 mb-2 rounded-sm border border-destructive/30 bg-destructive/10 px-3 py-2 text-[13px] text-destructive"
    >
      {errors.map((failure, position) => (
        <p key={`${position}:${failure.message}`} className="m-0">
          {formatSearchFailure(failure)}
        </p>
      ))}
    </div>
  );
}

interface SearchResultRowProps {
  readonly item: SearchResult;
  readonly flatIndex: number;
  readonly onSelect: (result: SearchResult) => void;
}

/** 单条结果行。`time` / `subtitle` 两键不是每一类都有（缺键与空值是两件事），
 *  所以用 `in` 收窄，不给缺键的类补空值。 */
function SearchResultRow({
  item,
  flatIndex,
  onSelect,
}: SearchResultRowProps): ReactElement {
  const itemTime = "time" in item ? item.time : undefined;
  const itemSubtitle = "subtitle" in item ? item.subtitle : undefined;
  const sideMeta = [
    itemTime !== undefined ? formatRelativeTime(itemTime) : "",
    resultTypeLabel(item),
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <CommandItem
      // cmdk 的选中按"值"走：用结果自己的稳定 id。
      value={item.id}
      onSelect={() => onSelect(item)}
      data-action-ui-id={`global-search.result.${item.category}.${flatIndex}`}
      // 选中态＝灰阶底（ui 层基类）＋ 2px 橙左边条（橙色只做小信号）。
      // `box-border` 必需：本仓不引 preflight，默认 content-box，不加它整行会
      // 比父级宽出一截、行尾 meta 被对话框右缘裁掉。
      className="box-border mx-2 h-auto w-[calc(100%-16px)] justify-start gap-3 border-l-2 border-l-transparent px-3 py-2.5 text-left whitespace-normal data-[selected=true]:border-l-accent"
    >
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="truncate text-[14px] font-medium">{item.title}</span>
        {itemSubtitle && (
          <span className="mt-0.5 truncate text-[12px] font-normal text-muted-foreground">
            {itemSubtitle}
          </span>
        )}
      </span>
      <span className="flex-none text-[11px] text-muted-foreground">{sideMeta}</span>
    </CommandItem>
  );
}

interface SearchResultGroupListProps {
  readonly groups: readonly IndexedResultGroup[];
  readonly onSelect: (result: SearchResult) => void;
}

/** 分组列表：组序由合并层给的数组序决定，组内保持平铺序。 */
function SearchResultGroupList({
  groups,
  onSelect,
}: SearchResultGroupListProps): ReactElement {
  return (
    <>
      {groups.map((group) => (
        <CommandGroup key={group.id} heading={group.label} className="mb-3">
          {group.rows.map((row) => (
            <SearchResultRow
              key={row.item.id}
              item={row.item}
              flatIndex={row.flatIndex}
              onSelect={onSelect}
            />
          ))}
        </CommandGroup>
      ))}
    </>
  );
}

function SearchLoadingNotice(): ReactElement {
  return (
    <div className="px-5 py-4 text-[13px] text-muted-foreground">
      {SEARCH_LOADING_LABEL}
    </div>
  );
}

interface SearchEmptyNoticeProps {
  readonly normalizedQuery: string;
  readonly title: string;
}

/** 空态：有词时标题带查询插值、副标题给下一步建议；空查询只用副标题。 */
function SearchEmptyNotice({
  normalizedQuery,
  title,
}: SearchEmptyNoticeProps): ReactElement {
  return (
    <div className="px-5 py-4" data-action-ui-id="global-search.empty">
      <p className="m-0 text-[14px] text-foreground">
        {normalizedQuery ? title : SEARCH_EMPTY_SUBTITLE}
      </p>
      {normalizedQuery && (
        <p className="mt-1.5 mb-0 text-[12px] text-muted-foreground">
          {SEARCH_EMPTY_SUBTITLE}
        </p>
      )}
    </div>
  );
}

/** 底栏键位说明：键帽是 mono 的合法出场位之一。 */
function SearchFooterHints(): ReactElement {
  return (
    <div className="flex h-9 flex-none items-center justify-end gap-2 border-t border-border px-4 text-[11px] text-muted-foreground">
      <span className={KEYCAP_CLASS}>{SEARCH_FOOTER_KEYS.navigate}</span>
      <span>{SEARCH_FOOTER_NAVIGATE_LABEL}</span>
      <span className="text-muted-foreground/50">/</span>
      <span className={KEYCAP_CLASS}>{SEARCH_FOOTER_KEYS.open}</span>
      <span>{SEARCH_FOOTER_OPEN_LABEL}</span>
      <span className="text-muted-foreground/50">/</span>
      <span className={KEYCAP_CLASS}>{SEARCH_FOOTER_KEYS.close}</span>
      <span>{SEARCH_FOOTER_CLOSE_LABEL}</span>
    </div>
  );
}

// ── 主件 ──────────────────────────────────────────────────────────────

export function CanvasSearchDialog({
  runSearch,
  onClose,
  onNavigateNode,
  onNavigateFile,
  onExecuteAction,
  defaultGroups,
  defaultGroupsError,
  searchLegErrors,
}: CanvasSearchDialogProps): React.ReactElement {
  const [dialogState, dispatch] = useReducer(reduceDialogState, FRESH_DIALOG_STATE);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const { results, loading, error, search, clear } = useCanvasSearch({ run: runSearch });

  // 一帧取数视图：查询归一 → 选分组来源 → 按筛选收窄 → 摊平编号 → 错误条/空态判据。
  // 集中成一个 memo，避免各组判据分散后互相打架。
  const catalog = useMemo(() => {
    const normalizedQuery = dialogState.query.trim();
    // 空查询 ⇒ 默认组（接线层塑好递进来）；有词 ⇒ 真结果分组。
    // `defaultGroups === null` 的中间态落成空表（配合下面的 pending 判据不出空态）。
    const sourceGroups =
      normalizedQuery === "" ? (defaultGroups ?? []) : groupResults(results);
    const indexed = indexGroups(narrowGroups(sourceGroups, dialogState.primaryFilter));
    const groupsPending = normalizedQuery === "" && defaultGroups === null;
    // 空查询那一屏的错误来自默认组那一路；有词时来自本发搜索的整发错误。
    const primaryError =
      normalizedQuery === "" ? (defaultGroupsError ?? null) : error;
    return {
      normalizedQuery,
      activeGroup: primaryFilterGroupOf(dialogState.primaryFilter),
      groups: indexed.groups,
      flatResults: indexed.flat,
      failures: collectFailures(primaryError, searchLegErrors, normalizedQuery !== ""),
      emptyTitle: SEARCH_EMPTY_TITLE_TEMPLATE.replace("{{query}}", normalizedQuery),
      // 默认组还在取（null）时不出空态：此刻既不是"没有结果"，也不该闪一下。
      // 主错误在场时同样不画空态——"搜不到"与"搜坏了"是两件事。
      showEmpty:
        !loading &&
        indexed.flat.length === 0 &&
        !groupsPending &&
        primaryError === null,
    };
  }, [
    dialogState.query,
    dialogState.primaryFilter,
    results,
    loading,
    error,
    defaultGroups,
    defaultGroupsError,
    searchLegErrors,
  ]);

  const closeWithReason = useCallback(
    (method: SearchCloseMethod, options?: SearchCloseOptions): void => {
      onClose(method, options);
    },
    [onClose],
  );

  const focusInput = useCallback((): void => {
    focusInputOnNextFrame(inputRef);
  }, []);

  const handleQueryChange = useCallback((value: string): void => {
    dispatch({ kind: "type", value });
  }, []);

  // cmdk 的选中是"值"、本组件是"序号"：按 id 反查回序号。
  const handleSelectionValueChange = useCallback(
    (nextValue: string): void => {
      const nextIndex = catalog.flatResults.findIndex((result) => result.id === nextValue);
      if (nextIndex < 0) return;
      dispatch({ kind: "move-selection", index: nextIndex });
    },
    [catalog.flatResults],
  );

  const handleSelect = useCallback(
    (result: SearchResult): void => {
      const action = "action" in result ? result.action : undefined;
      // ① 查询型动作在对话框内就地消化：词回填输入框、选中归零、焦点送回
      //    输入框，**不关面**——它是"换个词再搜一次"，不是一次导航。
      if (action?.type === "query") {
        dispatch({ kind: "apply-suggested-query", value: action.query });
        focusInput();
        return;
      }
      // ② 其余带动作的结果交给动作层；执行体说别关（false）就先留着。
      if (action !== undefined) {
        if (onExecuteAction?.(result) === false) return;
        closeWithReason("select");
        return;
      }
      // ③ 画布 / 文件：**先关、再按 category 分派**——反过来会让导航发生在
      //    一个即将卸载的树里。
      closeWithReason("select");
      navigateByCategory(result, { openFile: onNavigateFile, focusNode: onNavigateNode });
    },
    [closeWithReason, focusInput, onExecuteAction, onNavigateFile, onNavigateNode],
  );

  /** 点顶层分组页签：切到该组的"全部"档（`all` 组没有子筛）。 */
  const handleFilterGroupClick = useCallback(
    (group: PrimaryFilterGroup): void => {
      dispatch({ kind: "switch-filter", filter: group.filters[0]?.id ?? group.id });
      focusInput();
    },
    [focusInput],
  );

  /** 组内下拉换子筛。值域由 UI 的 option 列表限定；再收窄一次，防伪造值。 */
  const handleScopeChange = useCallback(
    (nextFilter: string): void => {
      const group = primaryFilterGroupOf(dialogState.primaryFilter);
      const offered = group.filters.some((filter) => filter.id === nextFilter);
      // 下拉里只可能点到本组 option；真出现越界值＝有代码绕过 UI，不静默接受。
      if (!offered) return;
      dispatch({ kind: "switch-filter", filter: nextFilter as PrimaryFilterId });
      focusInput();
    },
    [dialogState.primaryFilter, focusInput],
  );

  // 输入即搜（防抖/撤单/三态由 useCanvasSearch 承担）。
  useEffect(() => {
    search(dialogState.query);
  }, [dialogState.query, search]);

  // 关掉即卸载：把在飞的那一发撤掉。
  useEffect(() => () => clear(), [clear]);

  // 开面重置三件事 + 把焦点送回输入框（帧回调随卸载取消）。
  useEffect(() => {
    dispatch({ kind: "reset" });
    clear();
    const cancelFocusFrame = focusInputOnNextFrame(inputRef);
    return cancelFocusFrame;
  }, [clear]);

  // 结果变少时把选中序号夹回末条。
  useEffect(() => {
    dispatch({ kind: "clamp-selection", itemCount: catalog.flatResults.length });
  }, [catalog.flatResults.length]);

  return (
    // 组件只在打开时挂载；Root 受控 open 恒真。三条关闭路各自带理由（见模块
    // 头第 2 条），所以不给 onOpenChange。
    <Dialog open>
      <DialogContent
        overlayProps={{ "data-action-ui-id": "global-search.backdrop" }}
        onEscapeKeyDown={(event) => {
          // 不让 Radix 走无理由自关：Esc 的理由是 "keyboard"。
          event.preventDefault();
          closeWithReason("keyboard");
        }}
        onPointerDownOutside={(event) => {
          // 点外（含遮罩）＝"dialog"。点中可聚焦控件（含按钮里的 span/图标）
          // 时焦点留给它；只有空白/遮罩才把焦点还给打开前的触发钮。
          event.preventDefault();
          const original = event.detail?.originalEvent?.target ?? event.target;
          const targetElement = original instanceof Element ? original : null;
          const focusable = isFocusableElement(targetElement);
          const focusTarget = focusable
            ? targetElement?.closest<HTMLElement>(FOCUSABLE_ELEMENTS_SELECTOR) ?? null
            : null;
          closeWithReason("dialog", { restoreFocus: !focusable, focusTarget });
        }}
        aria-describedby={undefined}
        className="top-[12vh] left-1/2 flex max-h-[min(640px,72vh)] w-[min(640px,calc(100vw-32px))] translate-x-[-50%] translate-y-0 flex-col gap-0 overflow-hidden p-0"
        data-action-ui-id="global-search.dialog"
      >
        <Command
          shouldFilter={false}
          value={catalog.flatResults[dialogState.selectedIndex]?.id}
          onValueChange={handleSelectionValueChange}
          className="size-full"
        >
          <SearchInputBar
            inputRef={inputRef}
            query={dialogState.query}
            loading={loading}
            onQueryChange={handleQueryChange}
          />
          <SearchFilterBar
            activeGroup={catalog.activeGroup}
            selectedFilter={dialogState.primaryFilter}
            onGroupClick={handleFilterGroupClick}
            onScopeChange={handleScopeChange}
          />
          <CommandList
            label={SEARCH_RESULTS_ARIA_LABEL}
            className="min-h-0 flex-1 py-2"
            data-action-ui-id="global-search.results"
          >
            <SearchFailureNotice errors={catalog.failures} />
            <SearchResultGroupList groups={catalog.groups} onSelect={handleSelect} />
            {loading && results.length === 0 && <SearchLoadingNotice />}
            {catalog.showEmpty && (
              <SearchEmptyNotice
                normalizedQuery={catalog.normalizedQuery}
                title={catalog.emptyTitle}
              />
            )}
          </CommandList>
          <SearchFooterHints />
        </Command>
      </DialogContent>
    </Dialog>
  );
}
