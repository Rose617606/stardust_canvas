/** 侧栏「当前项目」那一格（P-270）。
 *
 * ## 为什么放在侧栏
 *
 * P-270 需求：**「切进项目后看不到『当前项目』名，也没有直接回『根画布』的入口；
 * 只能绕项目列表」**。本项目之前只有项目页能看出"哪一格是当前"（卡片上的「当前」徽标），
 * 一离开项目页这个信息就没了。侧栏是**每一页都在**的那层壳（`AppShell` 常驻），
 * 所以身份指示放这里，一处即可（不另造页面、不碰顶栏——顶栏 1024 视口已经挤）。
 *
 * ## 数据从哪来
 *
 * `GET /api/projects`（与项目页同一个客户端、同一条口）的 `projects[]` 里
 * `isCurrent` 那一行。**不按列表首项猜**：后端按最近更新排序，当前项不一定排第一。
 *
 * ## 根画布为什么显示「根画布」而不是目录名
 *
 * 根画布在回体里也是一行——它的 `name` 只是项目根目录的 basename（桌面壳＝产品数据目录名）。
 * 拿它当项目名就是**假项目名**（「根画布/默认项目时不要显示假项目名」）。
 * 判据只认后端 `_entry_for` 的 `isRoot`（`os.path.normcase` 比较；前端自己比字符串
 * 会在 Windows 大小写/斜杠上抖动）。
 *
 * ## 失败时显示什么
 *
 * **什么都不显示**（整格不渲染），并留一条 `console.warn`（工程规范 #7 禁止静默失败）。
 * Why 不摆占位/假名字：这一格是"我在哪"的身份指示，编一个名字比空着更糟。
 *
 * ## 刷新时机
 *
 * 挂载读一次 ＋ 听 `CANVAS_RELOAD_EVENT_NAME`——项目页/首页换画布成功后派的就是它，
 * 所以换完项目回到壳里，这一格当场跟手（不必刷新页面）。
 */

import { FolderOpen } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { CANVAS_RELOAD_EVENT_NAME } from "../comfyui/comfyuiLibraryConstants";
import { cn } from "../lib/utils";
import {
  PROJECTS_ROOT_CANVAS_LABEL,
  type ProjectRow,
} from "../projects/projectConstants";
import type { ProjectsClientLike } from "../projects/projectsApi";

/** 这一格的身份标签（**本仓措辞**，记录）。 */
const CURRENT_PROJECT_LABEL = "当前项目";

/** 收起态只有图标：可访问名字里补上"点它会做什么"。展开态的可见文本自己就是名字，
 *  再加 aria-label 反而会踩 `label-content-name-mismatch`（同 ProjectsPanel 排序钮那个坑）。 */
const CURRENT_PROJECT_OPEN_HINT = "打开项目页";

type CurrentProjectState =
  | { kind: "loading" }
  | { kind: "ready"; label: string; dir: string }
  /** 读不出来，或回体里没有 `isCurrent` 那一行（契约破裂）——整格不渲染。 */
  | { kind: "none" };

export interface SidebarCurrentProjectProps {
  /** 项目客户端（生产由 `App.tsx` 建；测试注入假实现）。 */
  readonly client: ProjectsClientLike;
  /** 侧栏是否收成图标条：收起后只画图标（文字不渲染，但可访问名字仍在）。 */
  readonly collapsed?: boolean;
  /** 点它去项目页（项目切换与回根画布入口都在那一页）。 */
  readonly onOpenProjects: () => void;
}

export function SidebarCurrentProject({
  client,
  collapsed = false,
  onOpenProjects,
}: SidebarCurrentProjectProps) {
  const [state, setState] = useState<CurrentProjectState>({ kind: "loading" });

  const load = useCallback(async () => {
    try {
      const result = await client.listProjects();
      const current: ProjectRow | undefined = result.projects.find(
        (row) => row.isCurrent,
      );
      if (!current || current.name === "") {
        // 后端恒把当前工作区列进表里（`list_projects` 的兜底那一支）；没有就是契约破裂。
        // 不拿列表首项冒充——那会把"另一个项目"的名字贴到当前身份上。
        console.warn(
          "[shell] GET /api/projects 回体里没有当前项目那一行，侧栏不显示项目名",
        );
        setState({ kind: "none" });
        return;
      }
      setState({
        kind: "ready",
        // 根画布＝项目根自己：目录名不是项目名（见文件头注）。
        label:
          current.isRoot === true ? PROJECTS_ROOT_CANVAS_LABEL : current.name,
        dir: current.dir,
      });
    } catch (error) {
      // 不静默（工程规范 #7）；也不摆假名字（这一格是身份指示，空着比编一个强）。
      console.warn("[shell] 读当前项目失败，侧栏不显示项目名：", error);
      setState({ kind: "none" });
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  // 换画布成功后派的就是这一条既有通道（项目页/首页都在派）——不发明第二条刷新信号。
  useEffect(() => {
    const refresh = () => void load();
    window.addEventListener(CANVAS_RELOAD_EVENT_NAME, refresh);
    return () => window.removeEventListener(CANVAS_RELOAD_EVENT_NAME, refresh);
  }, [load]);

  // 换页也重读一次：真机验收撞到的一格——网关刚起/重启时首读失败（那一刻整格按
  // 「不摆假名字」收掉），此后不换页就一直是空的。"换页即自愈"用既有的 hashchange，
  // 不引新的状态管理；代价＝每跳一页多一条 GET /api/projects（目录扫描，很轻）。
  useEffect(() => {
    const refresh = () => void load();
    window.addEventListener("hashchange", refresh);
    return () => window.removeEventListener("hashchange", refresh);
  }, [load]);

  if (state.kind !== "ready") return null;

  return (
    <div className="shrink-0 border-b border-border px-2 pb-2">
      <button
        type="button"
        data-testid="sidebar-current-project"
        data-action-ui-id="shell-current-project"
        // `title` 给「名字 ＋ 完整路径」：展开态名字可能被 truncate，收起态则只剩图标
        // ——两种形态都靠它兜底提示（收起态另配 aria-label，见下）。
        title={`${state.label}：${state.dir}`}
        // 收起态没有可见文本 ⇒ 用 aria-label 补名字（可见=空，不存在名字不匹配）。
        aria-label={
          collapsed
            ? `${CURRENT_PROJECT_LABEL}：${state.label}（${CURRENT_PROJECT_OPEN_HINT}）`
            : undefined
        }
        onClick={onOpenProjects}
        className={cn(
          // P-339 族 3：巡检判据 `activeDiff = styleDiffers(hover, active)`——悬停是
          // 不透明 `bg-secondary`，按下取同一色的 60% 透明度，两档 computed 值不同。
          "flex w-full cursor-pointer items-center rounded-sm border-0 bg-transparent text-left transition-colors duration-150 hover:bg-secondary active:bg-secondary/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          collapsed
            ? "justify-center px-0 py-1.5"
            : "flex-col items-start gap-0.5 px-2 py-1.5",
        )}
      >
        {collapsed ? (
          <FolderOpen aria-hidden="true" className="size-4 text-muted-foreground" />
        ) : (
          <>
            <span className="font-sans text-[11px] text-muted-foreground">
              {CURRENT_PROJECT_LABEL}
            </span>
            <span className="w-full truncate font-sans text-[13px] text-foreground">
              {state.label}
            </span>
          </>
        )}
      </button>
    </div>
  );
}
