/** 技能包 —— 方案第四节组二「资源」，排版照第 8.2 节第六行（Ant `research-list`「模板 - 标准列表」，
 * **本页取简化形：列表＋开关，无详情**）。
 *
 * ## 这一页装的是先前住在浮层里的那一件
 *
 * 这一面此前是 `/_app/skills/` 的简化版（方案第四节该行写着"对应 `/_app/skills/`
 * （简化版）"）。本仓早先落成顶栏钮 ＋ `Dialog` 浮层（`SkillsEntry`），本页把浮层**搬进页面
 * 主体**：面板件本身一行未动。
 *
 * ## 为什么八页里它只有**一个面**
 *
 * 第 8.2 节给的四页形状各不相同（素材库＝页签／成片台＝上下两段／流程库＝左右双栏／模型台＝页内
 * 两页签），到这一页写的是"页头 → **卡片列表**"——**单一面，不套页签、不分段、不分栏**。
 * 内容槽里就挂那**一件**，页不另造按钮、不另加统计条（"**页面内常提供统计功能，供用户了解
 * 总体进展**"是**「模板 - 标准列表」那一节的正文**——`research-list.zh-CN.md`；第 8.2 节
 * 只引了它前一句。那是**模板的可选配套**，不是本页的显式要求）。
 *
 * ## ★ 与第 8.2 节字面的差（记录，不藏）
 *
 * 第 8.2 节那一行写的是"页头（标题＋**导入**）→ **卡片列表**（每张一个开关）"，括号里另注
 * "本页取简化形：列表＋开关，**无详情**"。对着现有这一件逐条核，**差在三处**：
 * | 第 8.2 节写的 | 实际拿到的 | 差在哪 |
 * |---|---|---|
 * | 页头带**导入** | 页头只有标题（`ShellPageFrame` 不给工具条）；且 `skills/` 全目录 grep「导入」**零命中** | 不只是**位置差**——这件**根本没有**这个动作（同流程库「新建」那一格） |
 * | **卡片**列表 | `SkillsPanel`＝**行列表**（`data-testid="skills-rows"`，每行一条横条） | 不是卡片网格；开关**有**（`skills-toggle-{name}`） |
 * | **无详情** | 面板每行自带「文件」展开面（读技能目录树＋文件内容） | 详情**在**，但它是**面板件的活**（读技能文件），本仓不动 |
 * ⇒ **本页照"先让它在这一页上、面板件不动"办**，不新造导入钮/卡片网格/去掉文件面（那是**改建面**）。
 * **这三处差异留给用户与复核岗判**。
 *
 * ## ★ 三态对账（第 8.1 节，记录）
 *
 * **失败态 ✓**（`skills-error`，`role="alert"`）——面板自带；
 * **空态：页这一层给全 ✓**：零技能时面板上方挂一张说明卡
 * （`data-testid="skills-page-empty"`），只说两件事——这是什么／本版为什么空。
 * （旧账里"空态只说目录名、没有能立刻做起的动作"那一格，**按新口径不再追求动作**：技能页
 * 不做文件管理面，没有"立刻能点"的安装/复制入口——见下条收窄。）
 * ★★ **口径收窄（e1 定案，已批扩面）**：技能页只回答"**你的 agent 会什么**"，
 * **不做文件管理面**——**不在用户页面显示技能目录路径、环境变量、`skill-permissions.json`、
 * "复制路径"按钮或任何安装/文件操作入口**。目录/env/JSON 属**开发面**，全部退回。
 * **页与面板两端都退干净**：本页最初那一版曾把三处目录＋复制路径摆上屏（整段删掉）；
 * `skillsConstants.ts` 的 `SKILLS_LOAD_NOTE`／`SKILLS_EMPTY_HINT` 已删，面板的
 * `skills-load-note` 已撤、**"零技能"空态整块撤出面板**（交给本页说明卡，消除重复），
 * 面板只留**筛到零条**的一行 `SKILLS_NO_MATCH_NOTE`（`data-testid="skills-empty"` 照用，
 * 真机走查 `e2e/controls/ops-skills.spec.ts` 的 skills-search 依赖它）。
 * ★ **加载中这一态在页与面板里都没有可见指示**——面板在 `rows === null` 时只渲染工具栏，
 * 列表区是空的。补它要么动面板件，要么给页面开一条读面板加载态的接口（那是**改建面**）
 * ⇒ **未补，记录待裁**。
 *
 * ## `/` 全局唤出（记录，不在本文件）
 *
 * ~~现在按 `/` 全局唤出清单的宿主是**顶栏钮那件**（`SkillsEntry.tsx:35-45` 的 keydown）。~~
 * ★ 更正（死挂载清理）：`SkillsEntry.tsx` **已删除**（原坐标失效、
 * 仅作历史出处）。**核不出继任宿主**——`web/src` 全树实读：`addEventListener("keydown")`
 * 共 7 处（`canvas/CanvasView.tsx`／`canvas/GroupCoachMark.tsx`／`editor/FullscreenShell.tsx`／
 * `editor/useCanvasShortcutGuard.ts` 两处／`help/HelpPanel.tsx`／`search/useGlobalSearchTrigger.ts`），
 * 认的键只有 Escape／Delete／Backspace／Enter／Space 与 `Ctrl/Cmd+K`，**没有一条认 `/`**；
 * `SKILLS_SLASH_KEY` 的活消费者只剩 `skills/SkillsPanel.tsx`（查询串前缀解析，不是监听器）⇒
 * **`/` 唤出清单当时无宿主**（下面那段旧文的前提同已过期——由紧随的
 * 更正条改，不再是"超出本文件范围、未改"）。
 * ~~本页**没有**接管它——第 8.2 节没写这一条，且顶栏要到**包 10** 才撤。**撤顶栏那天这一跳会断**，
 * 归**包 10** 决定它迁到哪（页内挂 keydown／全局快捷键层），本包不预支。~~
 * ★ 更正：~~「顶栏要到**包 10** 才撤」~~ **前提已过期**（顶栏那
 * 15 颗入口钮已撤、`SkillsEntry.tsx` 已删除），且「这一跳会断」**已兑现**（见上条
 * 更正：全树无 `/` 监听者）。本页至今**没有**接管它，迁址（页内挂 keydown／全局快捷键层）仍归
 * 负责人定，本次不预支。
 *
 * ## 客户端从哪来
 *
 * 生产：从 `resolveGatewayBaseUrl()`（网关基址唯一事实源）自建——与 `SkillsEntry` 同源
 * （★ 更正（死挂载清理）：该件已删除、仅作历史出处；同源写法＝
 * `createSkillsClient({ baseUrl: resolveGatewayBaseUrl() })`，实读全树**现仅本页一处**消费）；
 * 测试：注入假实现（`clients` prop）。
 *
 * ## ★ P-357：这一页到底给谁用——「Agent 技能」，以及零技能时的空态
 *
 * 「技能页面 目前没有技能 我还不知道怎么测试」。已核事实（写前逐条读）：
 * `GET /api/skills` 真回 `[]`、安装包不带任何本仓 `SKILL.md`、`canvas/skills_service.py` 的
 * 实现是"遍历本地目录加载"（零 DB、零安装入口）。**技能只对 AI 助手（agent）有意义**——
 * 它不是画布生成功能，不产生图片/视频。⇒ 本页在**页头说明**里定位成「Agent 技能」（h1 仍
 * 随导航写「技能包」——Why 见 `SKILLS_PAGE_TITLE`），并在零条时补一张说明卡，按收窄后的口径
 * **只说两件事**：
 *
 * 1. **这是什么**：给 AI 助手（agent）用的技能包，不是画布生成功能；
 * 2. **本版为什么空**：不随包带技能，技能由 agent 侧提供；这一页只反映 agent 当前会什么。
 *
 * ★ **空态什么时候挂**：不自己再发一条 GET（那会和面板的清单打架、也白打一次请求），而是
 * **"听见"面板的取数**——面板是本页唯一消费者，页面把它经手的 `SkillsClient` 包一层
 * （`observeSkillsClient`），面板 `listSkills()`／`runtimeSkills()` 读到什么，页面就知道几条。
 * 这样用户在面板点「重新加载」把技能取回来后，说明卡**跟着消失**；读失败时**不回调**
 * （"没读到"不能装成"没有"，宁可不挂卡）。Why 不改成面板加 `onRowsChange` 回调：那要动
 * `skills/SkillsPanel.tsx`＝扩面，本次不做。
 *
 * ★ **不做的事（同一条边界，别在后面又加回来）**：不显示技能目录路径／环境变量／
 * `skill-permissions.json`／不提供复制路径与任何安装、文件操作入口——技能页只回答
 * "你的 agent 会什么"，文件与配置归开发面（e1 定案）。
 */

import { useCallback, useMemo, useState } from "react";

import { resolveGatewayBaseUrl } from "../../canvas/constants";
import { createSkillsClient, type SkillRow, type SkillsClient } from "../../skills/skillsApi";
import { SkillsPanel } from "../../skills/SkillsPanel";
import { ShellPageFrame } from "./ShellPageFrame";

/** 本页要的客户端（只有一件，仍照同族四页的 `clients` 形制：一件也是一份出处）。 */
export interface SkillsPageClients {
  readonly skills: SkillsClient;
}

/** 生产路径：基址解析一次。 */
function createSkillsPageClients(): SkillsPageClients {
  return { skills: createSkillsClient({ baseUrl: resolveGatewayBaseUrl() }) };
}

// ── 页头定位（P-357）──────────────────────────────────────────────────
//
// Why 就地常量化（不进 `skills/skillsConstants.ts`）：本次允许改动的文件只有本页与它的用例；
// 更根子的理由是——这几条是**这一页的身份与空态**，不是面板的清单词表。

/** 页头标题。★ 仍是「技能包」**不是**偷懒：`shell/AppShell.test.tsx` 的「每页的页头写着那一页
 * 的页名」把 h1 钉死＝侧栏导航名（`shell/shellConstants.ts` 的 `SHELL_PAGES`），而本次允许
 * 改动的文件只有本页与它的用例 ⇒ 标题随导航，**「Agent 技能」的定位落在下面那句说明**。
 * 要把 h1 也改成「Agent 技能」，得同步改导航名＋那条守卫＝扩面（已记录在回执）。 */
const SKILLS_PAGE_TITLE = "技能包";

/** 页头说明（`ShellPageFrame` 的可选 description 那一格）：P-357 的定位句。 */
const SKILLS_PAGE_DESCRIPTION = "Agent 技能：给 AI 助手（agent）用的技能包；不是画布生成功能。";

// ── 空态（P-357，收窄后只说两件事）────────────────────────────

const SKILLS_EMPTY_HEADING = "还没有技能";

/** 第一件：**这是什么**。 */
const SKILLS_EMPTY_WHAT = "这是什么：给 AI 助手（agent）用的技能包，不是画布生成功能。";

/** 第二件：**本版为什么空**（技能由 agent 侧提供，不在这页）。 */
const SKILLS_EMPTY_WHY =
  "为什么是空的：本版不随包带技能，技能由 agent 侧提供；这一页只反映 agent 当前会什么。";

/** 零技能时挂在面板上方的说明卡（P-357）：只说两件事，**不给任何路径/安装/文件操作入口**。 */
function SkillsEmptyGuide() {
  return (
    <section
      data-testid="skills-page-empty"
      className="mx-4 mt-4 flex shrink-0 flex-col gap-2 rounded-sm border border-border bg-card px-4 py-3"
    >
      <h2 className="text-sm font-medium">{SKILLS_EMPTY_HEADING}</h2>
      <p className="text-xs">{SKILLS_EMPTY_WHAT}</p>
      <p className="text-xs">{SKILLS_EMPTY_WHY}</p>
    </section>
  );
}

/** 把面板自己的清单读取「听见」，转成页面这一层的行数。
 *
 * Why 用这招而不是页面自己再发一条 GET：面板是本页唯一的清单消费者，页面另发一条会让
 * "零条"与面板显示打架（一次成功一次失败时两张面互相矛盾），白打一次请求，而且面板
 * 「重新加载」把技能取回来时页面还挂着"还没有技能"——恰好骗在成功的当口。Why 不走
 * `onRowsChange` 回调：那要改 `skills/SkillsPanel.tsx`（本次＝扩面）。
 * 读失败**不回调**：宁可不挂卡，也不把"没读到"装成"没有"（面板自己会报错面）。 */
function observeSkillsClient(
  client: SkillsClient,
  onRowsRead: (rows: readonly SkillRow[]) => void,
): SkillsClient {
  return {
    async listSkills(): Promise<SkillRow[]> {
      const rows = await client.listSkills();
      onRowsRead(rows);
      return rows;
    },
    async runtimeSkills(): Promise<SkillRow[]> {
      const rows = await client.runtimeSkills();
      onRowsRead(rows);
      return rows;
    },
    toggleSkill: (name, enabled) => client.toggleSkill(name, enabled),
    skillFiles: (name) => client.skillFiles(name),
    skillFileContent: (name, path) => client.skillFileContent(name, path),
    reloadSkills: () => client.reloadSkills(),
  };
}

export interface SkillsPageProps {
  /** 注入用（测试给假实现）；缺省按网关基址自建。 */
  readonly clients?: SkillsPageClients;
}

export function SkillsPage({ clients: injected }: SkillsPageProps = {}) {
  const [clients] = useState<SkillsPageClients>(
    () => injected ?? createSkillsPageClients(),
  );
  // 清单条数：`null`＝还不知道（面板还没读回来，或读失败）——那时**不挂**说明卡。
  const [skillCount, setSkillCount] = useState<number | null>(null);

  const handleRowsRead = useCallback((rows: readonly SkillRow[]) => {
    setSkillCount(rows.length);
  }, []);

  const observedSkills = useMemo(
    () => observeSkillsClient(clients.skills, handleRowsRead),
    [clients.skills, handleRowsRead],
  );

  return (
    <ShellPageFrame
      pageId="skills"
      title={SKILLS_PAGE_TITLE}
      description={SKILLS_PAGE_DESCRIPTION}
    >
      {/* 零技能：说明卡挂在面板**上方**（同一内容槽的兄弟节点，不套包裹层——理由见下）。
          有技能时不挂；面板重新取到技能后跟着消失（`observeSkillsClient`）。 */}
      {skillCount === 0 ? <SkillsEmptyGuide /> : null}
      {/* 单一面：内容槽里就挂这一件。面板自带 `flex-1／min-h-0／overflow-y-auto`，
          直接落在页壳那个 flex 列里（不套包裹层——多一层只会多一处要维护的布局）。
          内容槽为什么要 `flex flex-col` 见 `ShellPageFrame.tsx` 里那段注释。
          ★ **"不套包裹层"这条约束，测试与类型都兜不住，只有真机看得见**——真机核对（本次
          复核）：套一层无 class 的 `<div>` ⇒ 本页 4 例**全绿**、
          `tsc --noEmit` **exit 0**，两道闸一声不响；而复核岗真机量到它是**真坏**
          （面板 787→4321 高、内部滚动失效、滚动挪到外层槽；坐标见
          2026-10-12 外壳包 6 独立复核记录第三节 C，不入本仓）⇒ **已列为真机走查的
          必查项**（量法：槽→面板之间多一层就量得到）。别把这条当"反正有测试管"。
          ★ P-357 的说明卡是**兄弟节点**，不是包裹层：`shrink-0` 让它不被压扁，面板照旧
          `flex-1／min-h-0` 自己滚。 */}
      <SkillsPanel client={observedSkills} />
    </ShellPageFrame>
  );
}
