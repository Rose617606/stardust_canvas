/** 更新日志 —— 顶栏「支持」菜单里弹出来的那一块。
 *
 * ## 一、这一格要做什么（已有落点）
 * 「**更新日志 做到顶栏，可以弹出日志**」——**不是独立页**。
 * 宿主＝`shell/TopbarSupportMenu` 的第三项（与「使用说明」「联系方式」并列）；形态＝
 * **与「使用说明」同款的页内弹出**（外壳从 `panelShell.ts` 取，两块弹出位共用一串类名）。
 * 这一格的形态来源与"顶栏那组的『日志』其实是日志文件"这条更正，都记在
 * `changelogContent.ts` 的头注里（单一事实来源，不在这里抄第二遍）。
 *
 * ## 二、两遍自查（frontend-design 的流程，两遍都留痕）
 *
 * **第一遍（计划）**
 * - 颜色：零 hex 全走 token，且**不新调色**——底 `--popover`、发丝线 `--border`、
 *   正文 `--foreground`、meta／逐条 `--muted-foreground`、版本小签底 `--muted`。
 *   ★ **橙一枚都不用**：契约（设计规范 MASTER 第一节／第 2.2 节）把橙钉死在"画布过程信号"，
 *   而"看更新记录"不是画布过程。版本签**不用橙色**（不采用
 *   `border-brand-accent/40 text-brand-accent`）——记录在此。
 * - 字：一套字族两条嗓音——**数据用等宽**（版本号 `font-mono`，本仓同例＝`TopbarAccountMenu`
 *   「关于」里 `font-mono text-xs` 的那行版本）、**人话用无衬线**（副题 13px semibold、
 *   逐条 12px/1.6 与 `HelpPanel` 同一把尺）。日期**不进等宽**——等宽只留一枚，面板才有重音。
 * - 版式：**一列，新在最上**；每条＝一行"日期 …版本签"＋副题＋逐条，条与条之间一条发丝线
 *   （不是卡片：行语法按"日期／资讯／类型"三列折叠成一条竖列）。
 * - 原则：① 与使用说明**同一块纸**（同一个外壳、同一个贴底位）；② 数据/人话两条嗓音；
 *   ③ **诚实优先**——没有条目就直说，不摆假条目、不摆空骨架；④ 安静——这条面板不需要重音。
 *
 * **第二遍（反默认自检，改了什么照实记）**
 * - ✗ 草稿里每条是一张**卡**（圆角＋同款软阴影）⇒ 这正是"SaaS 卡片套件"那张默认脸，
 *   而且行语法是**表**不是卡 ⇒ 改成平铺行 ＋ 发丝线（一条阴影都不加）。
 * - ✗ 草稿的版本签用了橙色 ⇒ 与项目契约直接冲突（橙＝画布过程信号）⇒ 换灰签
 *   （`bg-muted` ＋ `border-border` 的弱底小签）。**与项目契约冲突时以契约为准**，
 *   这条按规矩记在这里。
 * - ✗ 草稿想让日期也走等宽 ⇒ "到处贴等宽数据标签"是模板脸；本仓等宽的语义只有
 *   "版本号"这一处 ⇒ 日期回归常规小字，等宽收成一枚。
 * - ✓ 保留：贴底非模态（快捷键面板的几何）、空态三件（Ant「空状态」）。
 *
 * **第三遍（写第一版内容那天；只动了一处，记录在此）**：面板要有内容了 ⇒
 * "去使用说明"那颗钮**从只住空态改成底部常挂**（`ChangelogHelpFooter`，同一枚埋点
 * `changelog.panel.help`、同一句文案）。反默认自检照做：草稿曾想给它一颗**新色**的钮
 * 或加一发图标 ⇒ 都撤了——它不是新动作，是同一条出路的第二个位置，长相与空态那颗一致
 * 才对（`secondary`＋`sm`，零新色、零新图标；与"④ 安静"不冲突：一条发丝线 ＋ 一颗小钮）。
 *
 * ## 三、行为面（行为契约，别改）
 * 常驻挂载（关着也在 DOM 里，`aria-hidden` ＋ `pointer-events-none`，**非模态**）、portal 到
 * `document.body`、Escape 关、关闭钮在右上角——四条都在 `panelShell.ts` 里，坐标同处。
 *
 * ★ **一处本仓增强（记录，复核点名）**：本面板加了 `role="region"` ＋
 * `aria-labelledby`（指面板标题），好让读屏能把这块浮层报成一个有名字的区域。
 * 快捷键面板**没有这两个属性**——属**增强不是回归**
 * （只多报一个名字，不改任何语义），按 #67①「语义属性按原值迁移」的口径在这里记一条。
 * ★ 同族的一条**已知家族级事实**（复核确认）：~~关着的面板其钮**仍在 tab 序里**（`aria-hidden`
 * 不摘 tab 序）——面板家族同病，本包不单独治。~~ **★ 更正（#35 划掉不删）**：这条
 * 已由 a11y 首扫修复**治掉**——关着时在 `aria-hidden` 之外补一发 `inert`（整棵子树不可聚焦），
 * 属性出处＝`panelShell.ts` 的 `floatingPanelHiddenProps`（Why ＋ 受控三属性在那边头注）；
 * 真机验证（修前/修后）已记录在案：关着时 60 次 Tab 落进面板的次数由 12/18（首页/画布页）→ 0。
 *
 * ## 四、三态与取数口
 * `load` 缺省走 `changelogContent.loadChangelogEntries`（**今天读本地常量＝第一版内容**，
 * 第一版内容已落；远端源挂起，见 `changelogContent.ts` 件头注"远端那半"——**别去接**）。
 * 加载／失败／空三态都在这件里，失败面是 `role="alert"` ＋ 照实报错 ＋ 重试钮（失败不静默）。
 * ★ 三态里只有"空态"**出厂不可达**了（第一版内容之后，缺省取数口不再回空表）——它留给
 * "将来接了真源、源回了空表"那一格，用例仍钉着它（注入空 loader）。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { History, X } from "lucide-react";

import { Button } from "../components/ui/button";
import {
  CHANGELOG_HELP_ACTION,
  CHANGELOG_EMPTY_HINT,
  CHANGELOG_EMPTY_TITLE,
  CHANGELOG_FAILED_TITLE,
  CHANGELOG_LOADING,
  CHANGELOG_PANEL_TITLE,
  CHANGELOG_RETRY,
  loadChangelogEntries,
  type ChangelogEntry,
} from "./changelogContent";
import { floatingPanelClass, floatingPanelHiddenProps, useFloatingPanelShell, usePanelFocusRelease } from "./panelShell";

/** 埋点名：本格**没有同款弹出面板**（更新日志是独立路由），故这四枚是本仓自起，
 *  命名照用本仓 `<件>.<部位>` 的两段式（`topbar.support-*` 一族）。 */
const PANEL_UI_ID = "changelog.panel";
const PANEL_CLOSE_UI_ID = "changelog.panel.close";
const PANEL_HELP_UI_ID = "changelog.panel.help";
const PANEL_RETRY_UI_ID = "changelog.panel.retry";

/** 标题的元素 id（`aria-labelledby` 指它；与埋点名分开——一个是语义、一个是埋点）。 */
const PANEL_TITLE_ID = "changelog-panel-title";

/** 关闭钮的可访问名（本仓两块弹出位同一句）。 */
const PANEL_CLOSE_LABEL = "关闭";

/** 三个状态用**判别联合**（不是三个布尔）——`status` 一收，少一个组合状态。 */
type LoadState =
  | { readonly status: "loading" }
  | { readonly status: "ready"; readonly entries: readonly ChangelogEntry[] }
  | { readonly status: "failed"; readonly detail: string };

export interface ChangelogPanelProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 取数口（测试注入／将来换真源）；缺省＝`loadChangelogEntries`。 */
  load?: () => Promise<readonly ChangelogEntry[]>;
  /** 空态的建议操作；**缺省不渲染**——没给出路就不摆一颗点了没反应的钮。 */
  onOpenHelp?: () => void;
}

/** 一条更新记录：日期 …版本签 ／ 副题 ／ 逐条。 */
function ChangelogEntryRow({ entry }: { entry: ChangelogEntry }) {
  return (
    <li className="flex flex-col gap-1 border-b border-border pb-3 last:border-b-0 last:pb-0">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-[11px] text-muted-foreground">{entry.date}</span>
        <span className="rounded-sm bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
          {entry.version}
        </span>
      </div>
      <h3 className="m-0 text-[13px] leading-tight font-semibold text-foreground">
        {entry.subtitle}
      </h3>
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {entry.changelog.map((line) => (
          <li key={line} className="text-[12px] leading-[1.6] text-muted-foreground">
            {line}
          </li>
        ))}
      </ul>
    </li>
  );
}

/** 空态：状态提示 ＋ 帮助引导 ＋ 建议操作（Ant「空状态」三件；Ant Design 规范研究·空状态篇）。
 *
 * ★ **出处照实（复核 F4 更正，按 #35 划掉不删）**：~~"取 shadcn 官方 `Empty` 作骨架"~~——
 * 那句**比事实大**：件**没取**、也没落成 `ui/empty.tsx`，源码里指不出这个件。实际依据＝**Ant 规范正文**
 * （上引那件，「设计原则」／「使用场景」两节的"状态提示／帮助引导／建议操作"三件）。shadcn 那次**只走到"搜件"**
 * （`search_items_in_registries` 搜到 `empty`／`badge`、`get_item_examples_from_registries "empty-demo"`
 * 取到官方示例源码，只作形状参照）；**为什么不落成一个 shadcn 件**＝本仓范围只含 `shell/**` 与 `help/**`，
 * 新增 `components/ui/**` 件在范围之外（记录于此，免得下一位读成"仓里有这个件"）。
 * 眼下这几十行是**手写 token 组装**，不是取来的件。 */
function ChangelogEmptyState({ onOpenHelp }: { onOpenHelp?: () => void }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 text-center">
      {/* 图标只做"这是有意的空"的信号，不抢字——故压到 muted 一档。 */}
      <span
        aria-hidden="true"
        className="flex size-9 items-center justify-center rounded-full bg-muted text-muted-foreground"
      >
        <History className="size-4" />
      </span>
      <p className="m-0 text-[13px] font-medium text-foreground">{CHANGELOG_EMPTY_TITLE}</p>
      <p className="m-0 max-w-[300px] text-[12px] leading-[1.6] text-muted-foreground">
        {CHANGELOG_EMPTY_HINT}
      </p>
      {onOpenHelp && (
        <Button
          type="button"
          variant="secondary"
          size="sm"
          data-action-ui-id={PANEL_HELP_UI_ID}
          onClick={onOpenHelp}
        >
          {CHANGELOG_HELP_ACTION}
        </Button>
      )}
    </div>
  );
}

/** 面板底部的出路：去「使用说明」（现在——**不再只住空态**）。
 *
 * Why 加它（不是装饰）：第一版内容落了之后，出厂取数口回的就是内容 ⇒
 * 面板一开就是"有内容态"，只住空态的那颗「看看使用说明」在生产上**再没人点得到**。
 * 而"日志 ↔ 使用说明"的换页本就是有意做的动作（两块弹出位几何重合、走 `openSupportPanel`
 * 一条互斥口，见 `shell/TopbarSupportMenu.tsx` 的头注）⇒ 出路挪到面板底部常驻：
 * 两态都在、同一枚埋点 `changelog.panel.help`、同一句文案（`CHANGELOG_HELP_ACTION`）。
 *
 * ★ 形状（第二遍自检的延续）：一条 `border-t` 发丝线与页头那条 `border-b` 对位；
 * 钮用 `secondary` ＋ `sm`——与空态那颗**同一档**（同一个动作，两处长相不该两样）；
 * **不新调色**，与面板本体同一块纸。
 */
function ChangelogHelpFooter({ onOpenHelp }: { onOpenHelp: () => void }) {
  return (
    <div className="flex shrink-0 items-center border-t border-border px-3 py-2">
      <Button
        type="button"
        variant="secondary"
        size="sm"
        data-action-ui-id={PANEL_HELP_UI_ID}
        onClick={onOpenHelp}
      >
        {CHANGELOG_HELP_ACTION}
      </Button>
    </div>
  );
}

/** 失败态：说清哪一步没成、把真实报错摊出来、给一条重试的真路（工程底线 7：不许静默失败）。 */
function ChangelogFailure({ detail, onRetry }: { detail: string; onRetry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-2">
      <p className="m-0 text-[13px] font-medium text-foreground">{CHANGELOG_FAILED_TITLE}</p>
      {/* break-all：网络层那句常是一长串无空格的地址/栈。 */}
      <p className="m-0 break-all text-[12px] leading-[1.6] text-muted-foreground">{detail}</p>
      <Button
        type="button"
        variant="secondary"
        size="sm"
        data-action-ui-id={PANEL_RETRY_UI_ID}
        onClick={onRetry}
      >
        {CHANGELOG_RETRY}
      </Button>
    </div>
  );
}

export function ChangelogPanel({ open, onOpenChange, load, onOpenHelp }: ChangelogPanelProps) {
  const mounted = useFloatingPanelShell(open, onOpenChange);
  const panelRef = useRef<HTMLDivElement | null>(null);
  // 关的时候焦点若还在面板里（点关闭钮／空态那颗钮都会），Chromium 会拒掉 aria-hidden——
  // 真机逮到的，见 `panelShell.ts` 的 `usePanelFocusRelease`。
  usePanelFocusRelease(open, panelRef);
  const [state, setState] = useState<LoadState>({ status: "loading" });

  // Why 用 useState 冻在挂载那一刻（本仓同款做法＝`shell/TopbarLanguageMenu` 的 client）：
  // 取数口是**注入的依赖**，不是每帧重算的值。若不冻，父件一次重渲染就会换掉它的身份
  // ⇒ `run` 换身份 ⇒ 取数 effect 再跑一遍（父组件若因本组件状态而重渲染，这就是个环）。
  const [loader] = useState(() => load ?? loadChangelogEntries);

  /** Why 带 cancelled 旗：组件卸载或取数口被换掉之后，迟到的结果不许再写 state。 */
  const run = useCallback((): (() => void) => {
    let cancelled = false;
    setState({ status: "loading" });
    void loader().then(
      (entries) => {
        if (!cancelled) setState({ status: "ready", entries });
      },
      (error: unknown) => {
        if (!cancelled) {
          setState({
            status: "failed",
            detail: error instanceof Error ? error.message : String(error),
          });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [loader]);

  // 常驻挂载 ⇒ 取数在挂载时就跑：等用户点开时，三态早已落定，不会闪一下"加载中"。
  useEffect(run, [run]);

  if (!mounted) return null;

  return createPortal(
    <div
      ref={panelRef}
      className={floatingPanelClass(open)}
      data-action-ui-id={PANEL_UI_ID}
      data-open={open ? "" : undefined}
      // 关着时的 `aria-hidden` ＋ `inert`：与「使用说明」同一处取（`panelShell.ts` 头注有 Why）。
      {...floatingPanelHiddenProps(open)}
      role="region"
      aria-labelledby={PANEL_TITLE_ID}
    >
      <div className="flex h-full min-h-0 w-full flex-col">
        <div className="relative flex h-9 shrink-0 items-center justify-center border-b border-border">
          <h2 id={PANEL_TITLE_ID} className="m-0 text-xs font-medium text-foreground">
            {CHANGELOG_PANEL_TITLE}
          </h2>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={PANEL_CLOSE_LABEL}
            data-action-ui-id={PANEL_CLOSE_UI_ID}
            className="absolute inset-y-0 right-2 my-auto size-7"
            onClick={() => onOpenChange(false)}
          >
            <X aria-hidden="true" />
          </Button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
          {state.status === "loading" && (
            <p role="status" className="m-0 text-[12px] text-muted-foreground">
              {CHANGELOG_LOADING}
            </p>
          )}
          {state.status === "failed" && <ChangelogFailure detail={state.detail} onRetry={run} />}
          {state.status === "ready" &&
            (state.entries.length === 0 ? (
              <ChangelogEmptyState onOpenHelp={onOpenHelp} />
            ) : (
              <ol className="m-0 flex list-none flex-col gap-3 p-0">
                {state.entries.map((entry) => (
                  <ChangelogEntryRow key={entry.version} entry={entry} />
                ))}
              </ol>
            ))}
        </div>
        {/* 底部出路：**有内容时也常挂**（Why 见 `ChangelogHelpFooter` 头注）。
            `onOpenHelp` 没给就不摆——没出口不摆一颗点不动的钮（同空态那条规矩，两处一致）。 */}
        {state.status === "ready" && state.entries.length > 0 && onOpenHelp && (
          <ChangelogHelpFooter onOpenHelp={onOpenHelp} />
        )}
      </div>
    </div>,
    document.body,
  );
}
