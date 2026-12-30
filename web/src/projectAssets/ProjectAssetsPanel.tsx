/** 项目资产面板（P 族四条口的上屏件）。
 *
 * ## 挂点形态（本仓的落法）
 *
 * | 口 | 本仓 |
 * |---|---|
 * | `project-asset-mention-search` | 面板第一段（搜索框 ＋ 候选行；取数与 `files/mention-search` 并取后合成一个列表） |
 * | `anchor-project-asset` | 面板第二段（贴绝对路径 ＋ 锚定） |
 * | `project-asset-propagate` | **不挂入口**（#31：对象模型漏出来的东西 → 记录不做；客户端已补齐） |
 * | `files/track` | **不挂入口**（同上；入册由 headless worker 在项目归档导入时做） |
 *
 * 两处宿主（TipTap 提示词框、本地资产列表）在本仓都不在手 ⇒ 两段落成一个面板，
 * 段内每一格的行为契约见 `ProjectAssetsPanel.test.tsx` 那张表。
 *
 * ## 与 `files/FilePanel` 的分工
 *
 * `files/FilePanel`（A6 批）管的是 **I 族工作区文件**（`/api/files` 那一族：树/网格、
 * 改名、移动、删除）；本文件管的是 **P 族项目资产挂接**（锚点目录 ＋ 提及面），
 * 两条口在落差表里分属两族（I 与 P），**不重叠**。
 */

import { useState } from "react";
import { Search } from "lucide-react";

import { PathPickButton, type PathPickSelection } from "../components/path-pick-button";
import { Button } from "../components/ui/button";
import {
  PROJECT_ASSETS_ANCHOR_ACTION,
  PROJECT_ASSETS_ANCHOR_PATH_LABEL,
  PROJECT_ASSETS_ANCHOR_TITLE,
  PROJECT_ASSETS_EMPTY,
  PROJECT_ASSETS_LOADING,
  PROJECT_ASSETS_NO_MATCH,
  PROJECT_ASSETS_PANEL_TITLE,
  PROJECT_ASSETS_SEARCH_ACTION,
  PROJECT_ASSETS_SEARCH_LABEL,
  PROJECT_ASSETS_SEARCH_LIMIT_DEFAULT,
  PROJECT_ASSETS_TRUNCATED,
  projectAssetImportFailed,
  type AnchorProjectAssetResult,
  type ProjectAssetMentionResult,
} from "./projectAssetsConstants";
import type { ProjectAssetsClient } from "./projectAssetsApi";

export interface ProjectAssetsPanelProps {
  client: ProjectAssetsClient;
}

type SearchState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "ready"; query: string; result: ProjectAssetMentionResult };

/** 自建错误句（本面板独立成面，失败要看得见，规矩 #7）。 */
export const PROJECT_ASSETS_LOAD_FAILED = "项目资产搜索失败，请重试";

function formatMtime(mtimeMs: number | undefined): string {
  if (mtimeMs === undefined) return "";
  return new Date(mtimeMs).toLocaleString();
}

/** P-140：锚定路径的写回——只在运行环境给了绝对路径时改值（见 `PathPickButton` 头注）。 */
function applyPickedPath(
  selection: PathPickSelection,
  apply: (value: string) => void,
): void {
  const [picked] = selection.paths;
  if (picked !== undefined) apply(picked);
}

export function ProjectAssetsPanel({ client }: ProjectAssetsPanelProps) {
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState<SearchState>({ kind: "idle" });
  const [anchorPath, setAnchorPath] = useState("");
  const [anchoring, setAnchoring] = useState(false);
  const [anchorResult, setAnchorResult] = useState<AnchorProjectAssetResult>();

  const runSearch = async () => {
    setSearch({ kind: "loading" });
    try {
      const result = await client.searchProjectAssetMentions(
        query,
        PROJECT_ASSETS_SEARCH_LIMIT_DEFAULT,
      );
      setSearch({ kind: "ready", query, result });
    } catch {
      setSearch({ kind: "error" });
    }
  };

  const runAnchor = async () => {
    const path = anchorPath.trim();
    if (path === "") return;
    setAnchoring(true);
    try {
      setAnchorResult(await client.anchorProjectAssets([{ path }]));
    } catch (error) {
      // 整批失败（网络/400）不是逐条 errors —— 也用同一张表落一行，别让它消失
      setAnchorResult({
        ok: false,
        anchored: [],
        errors: [
          {
            path,
            error: error instanceof Error ? error.message : String(error),
          },
        ],
      });
    } finally {
      setAnchoring(false);
    }
  };

  const items = search.kind === "ready" ? search.result.items : [];
  const emptyText =
    search.kind === "ready" && search.query.trim() !== ""
      ? PROJECT_ASSETS_NO_MATCH
      : PROJECT_ASSETS_EMPTY;

  return (
    // ★ `box-border` 是**必需**的（早先真机抓过）：本仓刻意不引 Tailwind preflight
    // （`theme.css` 头注「为何不整包 @import "tailwindcss"」一节有 Why）⇒ 全局没有 `box-sizing: border-box`；本根 `h-full` ＋ `p-4`
    // 在 content-box 下**总高＝容器高 ＋ 32px**，而素材库页签的容器是 `overflow-hidden` 的
    // TabsContent（`AssetsPage.tsx` 的内容层）⇒ 多出来那一截被裁掉 ⇒ **列表下面那一行
    // 「添加到 agent／锚定」滚到底也够不到**（它是列表滚动区的兄弟，滚列表救不了它；
    // 真机三档全中：输入可见 16/32、按钮 12/24；给根注入 border-box 后当场归 0）。
    // 同例＝`canvas/CardDurationControl.tsx` 的 `DurationNumberField`（注释「`box-border` 是宽度契约的一部分」，同一处根因、同一种局部收口）。
    // ★ P-388 起全局已有 `box-sizing: border-box`（theme.css base 层）⇒ 本条
    // `box-border` 由「必需」转为**冗余保留**（类名不动）；上面的历史记录仍是真的。
    <div className="box-border flex h-full w-full flex-col gap-4 p-4 text-sm">
      <div className="text-base font-medium text-foreground">{PROJECT_ASSETS_PANEL_TITLE}</div>

      {/* ── 段一：@ 提及候选 ────────────────────────────────────── */}
      <section className="flex min-h-0 flex-1 flex-col gap-2">
        <form
          className="flex items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void runSearch();
          }}
        >
          <input
            aria-label={PROJECT_ASSETS_SEARCH_LABEL}
            data-action-ui-id="asset-mention-list.search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="h-7 min-w-0 flex-1 rounded-[4px] border border-input bg-card px-2 text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
          />
          <Button type="submit" variant="secondary" size="sm">
            <Search aria-hidden="true" />
            {PROJECT_ASSETS_SEARCH_ACTION}
          </Button>
        </form>

        {search.kind === "loading" ? (
          <div className="text-xs text-muted-foreground">{PROJECT_ASSETS_LOADING}</div>
        ) : null}
        {search.kind === "error" ? (
          <div className="text-xs text-destructive">{PROJECT_ASSETS_LOAD_FAILED}</div>
        ) : null}
        {search.kind === "ready" && items.length === 0 ? (
          <div className="text-xs text-muted-foreground">{emptyText}</div>
        ) : null}

        {items.length > 0 ? (
          <div
            data-action-ui-id="asset-mention-list"
            className="flex min-h-0 flex-1 flex-col overflow-auto"
          >
            {items.map((item, index) => (
              <div
                key={`${item.path}`}
                data-action-ui-id={`asset-mention-row-${index}`}
                className="flex items-center gap-1.5 rounded-sm px-1 py-0.5 text-xs"
                title={item.path}
              >
                <span className="truncate text-foreground">{item.name}</span>
                <span className="rounded bg-muted px-1 text-[10px] text-muted-foreground">
                  {item.kind}
                </span>
                <span className="truncate font-mono text-[10px] text-muted-foreground">
                  {item.path}
                </span>
                <span className="ml-auto shrink-0 text-[10px] text-muted-foreground">
                  {formatMtime(item.mtimeMs)}
                </span>
              </div>
            ))}
          </div>
        ) : null}

        {search.kind === "ready" && search.result.truncated ? (
          <div className="text-xs text-muted-foreground italic">{PROJECT_ASSETS_TRUNCATED}</div>
        ) : null}
      </section>

      {/* ── 段二：锚定（「添加到 agent」那一跳）────────────────── */}
      <section className="flex flex-col gap-2 border-t border-border pt-3">
        <div className="text-xs font-medium text-muted-foreground">
          {PROJECT_ASSETS_ANCHOR_TITLE}
        </div>
        <div className="flex items-center gap-2">
          <input
            aria-label={PROJECT_ASSETS_ANCHOR_PATH_LABEL}
            value={anchorPath}
            onChange={(event) => setAnchorPath(event.target.value)}
            placeholder="D:/…"
            className="h-7 min-w-0 flex-1 rounded-[4px] border border-input bg-card px-2 font-mono text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
          />
          <PathPickButton
            kind="file"
            testId="project-assets-anchor-path-pick"
            disabled={anchoring}
            onPicked={(selection) => applyPickedPath(selection, setAnchorPath)}
          />
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={anchorPath.trim() === "" || anchoring}
            onClick={() => void runAnchor()}
          >
            {PROJECT_ASSETS_ANCHOR_ACTION}
          </Button>
        </div>

        {anchorResult && anchorResult.anchored.length > 0 ? (
          <ul className="flex flex-col">
            {anchorResult.anchored.map((row) => (
              <li
                key={row.path}
                className="flex items-center gap-1.5 py-0.5 text-xs text-foreground"
                title={row.path}
              >
                <span className="truncate">{row.filename}</span>
                <span className="truncate font-mono text-[10px] text-muted-foreground">
                  {row.path}
                </span>
              </li>
            ))}
          </ul>
        ) : null}

        {anchorResult?.errors?.length
          ? anchorResult.errors.map((row) => (
              <div key={`${row.path}:${row.error}`} className="text-xs text-destructive">
                {projectAssetImportFailed(row.path)}：{row.error}
              </div>
            ))
          : null}
      </section>
    </div>
  );
}
