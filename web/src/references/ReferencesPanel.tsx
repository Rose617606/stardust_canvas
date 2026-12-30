/** 引用面板（O 族六条口的上屏件）。
 *
 * ## 挂点形态（本仓的落法，已记录在案）
 *
 * 本仓没有提示词编辑器里的 TipTap mention 层，也没有"资产悬停卡"那一层（两者都在别的包里）
 * ⇒ 本文件把**引用三支**（search / resolve / content）与**依赖三读**（upstream /
 * downstream / inputs）落成**一个面板的两个页签**（形制照 `versions/TextVersionPanel`
 * 的同例：面板本体按同一屏布局做；宿主另定）。面内每一格的行为契约见
 * `ReferencesPanel.test.tsx` 那张表。
 *
 * ## 两处照实（不是漏做）
 *
 * - **`available` 不挂状态标签**：只有问题态才上屏（`canvas.reference.` 前缀下
 *   没有 available 键）；
 * - **依赖两条写口（POST／DELETE `/api/dependencies`）本面板不挂入口**：它们
 *   在前端**零消费者**（唯一命中＝路径常量表里那两行）——
 *   按 #31 判据「对象模型漏出来的东西 → 记录不做」；客户端已补齐（契约绳子要它落在真请求点上）。
 *
 * ## 两处补挂（P-19／P-20）
 *
 * - **依赖树资产行可点**：`LineageTree` 的 `onSelectAsset`一路传到
 *   `AssetRow`（有回调才可点）。本仓在面板里传了回调
 *   （`<LineageTree … onSelectAsset={setAssetId} />`）⇒ 行可点：
 *   资产 ID 输入框切到它，血缘树以它为根重查（不新造跳转／定位）。
 * - **可用性检查的反馈**：pending 时状态取 `resolution?.status ?? "checking"`，
 *   芯片按 `canvas.reference.checking` 上屏「检查中」（
 *   中文表 `canvas.reference.checking`＝「检查中」⇒ 本面板照用这条加载文案；整批都可用这一格**没有文案**
 *   （`status === "available"` 回空标签，`canvas.reference.` 下也没有
 *   available 键），而本面板的「检查可用性」是自建动作入口 ⇒ 补一行自建状态文案
 *   「全部可用」（P-20；已记录在案）。
 */

import { useMemo, useState } from "react";
import { Search } from "lucide-react";

import { Button } from "../components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { LineageTree } from "./LineageTree";
import {
  REFERENCES_ASSET_ID_LABEL,
  REFERENCES_CHECK_ACTION,
  REFERENCES_CHECKING,
  REFERENCES_EMPTY,
  REFERENCES_LOADING,
  REFERENCES_LOAD_FAILED,
  REFERENCES_PANEL_TITLE,
  REFERENCES_SEARCH_ACTION,
  REFERENCES_SEARCH_LABEL,
  REFERENCES_SUBJECT_LABEL,
  REFERENCES_TAB_LINEAGE,
  REFERENCES_TAB_REFERENCES,
  canvasReferenceStatusLabel,
  type CanvasReference,
  type CanvasReferenceCandidate,
  type CanvasReferenceStatus,
} from "./referencesConstants";
import {
  canvasReferenceIdentity,
  type CanvasReferencesClient,
} from "./canvasReferencesApi";
import type { DependenciesClient } from "./dependenciesApi";

export interface ReferencesPanelProps {
  referencesClient: CanvasReferencesClient;
  dependenciesClient: DependenciesClient;
  /** 资产 id 预填（资产页行内「关系」把这一行的资产 id 带进来，
   *  依赖树一开就以它为根；缺省空串＝不筛选）。 */
  initialAssetId?: string;
}

/** 搜索面的三态（与 `LineageTree` 里的同一条规矩：失败必上屏，不静默）。 */
type SearchState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "ready"; candidates: CanvasReferenceCandidate[] };

/** 整批可用的完成反馈 —— **自建文案**（`status === "available"` 在状态表里回空标签，
 *；`canvas.reference.` 语言包里没有 available 键）。本面板的「检查可用性」
 * 是自建动作入口，不加这一行用户就看不到"检查完了、都没问题"（P-20）。 */
const REFERENCES_CHECK_ALL_AVAILABLE = "全部可用";

export function ReferencesPanel({
  referencesClient,
  dependenciesClient,
  initialAssetId = "",
}: ReferencesPanelProps) {
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState<SearchState>({ kind: "idle" });
  const [selected, setSelected] = useState<CanvasReference[]>([]);
  const [statuses, setStatuses] = useState<Record<string, CanvasReferenceStatus>>({});
  const [checking, setChecking] = useState(false);
  /** 最近一次检查整批都可用（问题态靠逐条标签上屏，这一格没有现成文案）。 */
  const [allAvailable, setAllAvailable] = useState(false);
  // Why 只读一次初值：行内「关系」换资产时由调用方换 `key` 重挂面板（见 AssetsPage），
  // 这里不做 prop→state 同步——那会把用户手输的资产 id 在无关重渲染时冲掉。
  const [assetId, setAssetId] = useState(initialAssetId);

  const selectedKeys = useMemo(
    () => new Set(selected.map((reference) => canvasReferenceIdentity(reference))),
    [selected],
  );

  const runSearch = async () => {
    setSearch({ kind: "loading" });
    // 换一批候选就丢掉旧的勾选与状态——否则状态会挂在另一批同形引用上（张冠李戴）
    setSelected([]);
    setStatuses({});
    setAllAvailable(false);
    try {
      const candidates = await referencesClient.searchReferences(query);
      setSearch({ kind: "ready", candidates });
    } catch {
      setSearch({ kind: "error" });
    }
  };

  const toggle = (reference: CanvasReference) => {
    const key = canvasReferenceIdentity(reference);
    // 勾选一变，上次"全部可用"就过期了——不重置会显示一个不覆盖当前勾选的结论
    setAllAvailable(false);
    setSelected((previous) =>
      previous.some((item) => canvasReferenceIdentity(item) === key)
        ? previous.filter((item) => canvasReferenceIdentity(item) !== key)
        : [...previous, reference],
    );
  };

  const runCheck = async () => {
    if (selected.length === 0) return;
    setChecking(true);
    setAllAvailable(false);
    try {
      const rows = await referencesClient.resolveReferences([...selected]);
      const next: Record<string, CanvasReferenceStatus> = {};
      for (const row of rows) {
        next[canvasReferenceIdentity(row.reference)] = row.status;
      }
      setStatuses(next);
      // 条数也要对齐：回体缺条时不能说"全部可用"（缺的那条既没标签也没结论）
      setAllAvailable(
        rows.length === selected.length && rows.every((row) => row.status === "available"),
      );
    } catch {
      // 失败也要有痕迹：整批塌成 `unavailable`（逐条报「引用不可用」的语义）
      const next: Record<string, CanvasReferenceStatus> = {};
      for (const reference of selected) {
        next[canvasReferenceIdentity(reference)] = "unavailable";
      }
      setStatuses(next);
      setAllAvailable(false);
    } finally {
      setChecking(false);
    }
  };

  return (
    // ★ `box-border` 是**必需**的（真机抓过）：本仓刻意不引 Tailwind preflight
    // （`theme.css` 头注「为何不整包 @import "tailwindcss"」有 Why）⇒ 全局没有 `box-sizing: border-box`；本根 `h-full` ＋ `p-4`
    // 在 content-box 下**总高＝容器高 ＋ 32px**，而素材库页签的容器是 `overflow-hidden` 的
    // TabsContent（`AssetsPage.tsx` 的内容层）⇒ 多出来那一截被裁掉，面板内滚动区的可视口少 16px，
    // **底部行动行（检查可用性／已选 N）滚到底也够不到**（真机三档全中：可见 8/24、4/16；
    // 给根注入 border-box 后当场归 0）。同例＝`canvas/CardDurationControl.tsx` 的输入框（`box-border` 那一格有同源 Why）
    // （同一处根因、同一种局部收口）。★ P-388 起全局已有 `box-sizing: border-box`
    // （theme.css base 层）⇒ 本条 `box-border` 由「必需」转为**冗余保留**（类名不动）；
    // 上面的历史结论仍成立。
    <div className="box-border flex h-full w-full flex-col gap-3 p-4 text-sm">
      <div className="text-base font-medium text-foreground">{REFERENCES_PANEL_TITLE}</div>
      <Tabs defaultValue="references" className="flex min-h-0 flex-1 flex-col gap-3">
        <TabsList>
          {/* 埋点：页签用 `data-action-ui-id={` + "`mention-tab-${key}`" + `}`；
              `references` 那一支沿用 `mention-tab-references` 这串名字。
              「依赖」页签是**本仓合并产物**（依赖树不独立成页签）——
              没有现成埋点可迁，本文件给一个同族的自建 id（已记录在案）。 */}
          <TabsTrigger value="references" data-action-ui-id="mention-tab-references">
            {REFERENCES_TAB_REFERENCES}
          </TabsTrigger>
          <TabsTrigger value="lineage" data-action-ui-id="mention-tab-lineage">
            {REFERENCES_TAB_LINEAGE}
          </TabsTrigger>
        </TabsList>

        {/* ── 引用段（search ＋ resolve ＋ content）──────────────────── */}
        {/* ⚠️ TabsContent 的 className **不许带 `flex`**：非活动的那个靠 Radix 的
            `hidden` 属性收起来，而 `display:flex` 会盖掉 `[hidden]` 的 `display:none`
            ——两个页签会各占一半高度（同款写法见 `help/HelpPanel.tsx` 的 `TabsContent` 与 `help/panelShell.ts`：
            外块只管滚动，flex 布局放进内层 div）。 */}
        <TabsContent value="references" className="min-h-0 flex-1 overflow-auto">
          <div className="flex flex-col gap-3">
          <form
            className="flex items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              void runSearch();
            }}
          >
            <input
              aria-label={REFERENCES_SEARCH_LABEL}
              data-action-ui-id="asset-mention-list.search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="主体名或文件名"
              className="h-7 min-w-0 flex-1 rounded-[4px] border border-input bg-card px-2 text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
            <Button type="submit" variant="secondary" size="sm">
              <Search aria-hidden="true" />
              {REFERENCES_SEARCH_ACTION}
            </Button>
          </form>

          {search.kind === "loading" ? (
            <div className="text-xs text-muted-foreground">{REFERENCES_LOADING}</div>
          ) : null}
          {search.kind === "error" ? (
            <div className="text-xs text-destructive">{REFERENCES_LOAD_FAILED}</div>
          ) : null}
          {search.kind === "ready" && search.candidates.length === 0 ? (
            <div className="text-xs text-muted-foreground">{REFERENCES_EMPTY}</div>
          ) : null}

          {search.kind === "ready" && search.candidates.length > 0 ? (
            <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-auto">
              {search.candidates.map((candidate) => (
                <section key={`${candidate.source}/${candidate.id}`} className="flex flex-col gap-1">
                  <div className="flex items-center gap-1.5 text-xs">
                    <span className="font-medium text-foreground">{candidate.name}</span>
                    {candidate.entityType ? (
                      <span className="rounded bg-muted px-1 text-[10px] text-muted-foreground">
                        {candidate.entityType}
                      </span>
                    ) : null}
                    <span className="rounded bg-muted px-1 text-[10px] text-muted-foreground">
                      {REFERENCES_SUBJECT_LABEL}
                    </span>
                  </div>
                  <ul className="flex flex-col pl-3">
                    {candidate.references.map((reference) => {
                      const key = canvasReferenceIdentity(reference);
                      const status = statuses[key];
                      const statusLabel = status ? canvasReferenceStatusLabel(status) : undefined;
                      return (
                        <li key={key}>
                          <label
                            className="flex cursor-pointer items-center gap-1.5 py-0.5 text-xs text-foreground"
                            title={reference.name}
                          >
                            <input
                              type="checkbox"
                              aria-label={reference.name}
                              checked={selectedKeys.has(key)}
                              onChange={() => toggle(reference)}
                            />
                            <span className="truncate">{reference.name}</span>
                            <span className="rounded bg-muted px-1 text-[10px] text-muted-foreground">
                              {reference.kind}
                            </span>
                            {statusLabel ? (
                              <span className="text-[10px] text-destructive">{statusLabel}</span>
                            ) : null}
                          </label>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              ))}
            </div>
          ) : null}

          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={selected.length === 0 || checking}
              onClick={() => void runCheck()}
            >
              {REFERENCES_CHECK_ACTION}
            </Button>
            <span className="text-xs text-muted-foreground">已选 {selected.length}</span>
            {/* 检查中 ⇒ `canvas.reference.checking`「检查中」（
                整批可用 ⇒ 自建完成反馈（`available` 无标签，见常量处 Why）。 */}
            {checking ? (
              <span className="text-xs text-muted-foreground">{REFERENCES_CHECKING}</span>
            ) : allAvailable ? (
              <span className="text-xs text-muted-foreground">
                {REFERENCES_CHECK_ALL_AVAILABLE}
              </span>
            ) : null}
          </div>
          </div>
        </TabsContent>

        {/* ── 依赖段（upstream ＋ downstream ＋ inputs）────────────── */}
        <TabsContent value="lineage" className="min-h-0 flex-1 overflow-auto">
          <div className="flex flex-col gap-3">
          <div className="flex items-center gap-2">
            <input
              aria-label={REFERENCES_ASSET_ID_LABEL}
              value={assetId}
              onChange={(event) => setAssetId(event.target.value)}
              className="h-7 min-w-0 flex-1 rounded-[4px] border border-input bg-card px-2 text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
          </div>
          <div className="min-h-0">
            {/* 点击资产行＝选中该资产：资产 ID 输入框切到它、三段血缘以它为根重查
                （见文件头「两处补挂」）。 */}
            <LineageTree
              assetId={assetId.trim()}
              client={dependenciesClient}
              onSelectAsset={setAssetId}
            />
          </div>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
