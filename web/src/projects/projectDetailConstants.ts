/** 项目详情（第二级）——上屏文案、埋点锚、资产区定义。
 *
 * ## ★ · 这一页的定位（本文件是它的文案面）
 *
 * 「**去掉中间这层 把之前生成的资产显示出来不就好了**」。⇒ 「创作页」那一格
 * **整档去掉**（那一格在本仓模型下装的就是它自己——**点一下原地转圈**），
 * 页面**直接列这个项目里的资产**。
 *
 * ★ 资产档是项目详情本来就该有的一档（页签键 `localAssets`），原本按
 * `comingSoon` 机制禁用着 ⇒ **本仓＝把那一档点亮**，不是发明新东西。
 *
 * ## 资产档的形态（逐块）
 *
 * | 块 | 做法 |
 * |---|---|
 * | 面板根 | `data-action-ui-id="local-assets.panel"` |
 * | 面板体 | 按项目列资产，每页 `PROJECT_ASSETS_PAGE_SIZE`（100）条 |
 * | 区头刷新钮 | `data-action-ui-id="local-assets.refresh"`（`aria-label` 取刷新文案） |
 * | 卡片网格 | `grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-4` |
 * | 一张卡 | 埋点锚 `local-assets.node-card` |
 * | 卡上次行 | 扩展名（后端回体里唯一真实的第二属性） |
 * | 缩略图槽 | 格档＝`relative flex shrink-0 items-center justify-center overflow-hidden bg-muted` ＋ `aspect-[4/3] w-full border-b border-border`；取不到图／不是图 ⇒ **同槽换图标兜底**（不是留白） |
 * | 空态 | 虚线框 ＋ 圆形图标槽 ＋ 题 ＋ 说明 |
 * | 失败态 | `role="alert"` ＋ 重试 |
 * | 加载态 | 空名单才让位给骨架；有名单时只转圈 |
 *
 * ## ★ 与本仓后端数据面的差（记录，不藏）
 *
 * | 面 | 本仓现状 | 处置 |
 * |---|---|---|
 * | 面板顶两张大钮（新建文件夹／上传文件） | 后端**没有**这两条口（`files_read.py` 的十条路由里没有 mkdir/上传到任意目录） | **不建**（摆了就是假控件） |
 * | 文件夹树 ＋ 面包屑 ＋ 拖拽移动 | `scan-media` P-197 起**递归扫子目录**，但回体仍是拍平的 `{name, absolutePath}`（没有相对路径/目录条目） | **不建**（没有目录这一层的数据）；记录 |
 * | 搜索 / 排序 / 网格-列表视图切换 / 多选批量 | 同上一行（口里没有这些参数） | **不建**；记录 |
 * | 右键菜单（打开／在文件夹中显示／重命名／移动／删除） | 后端只有切项目那一条写口 | **不建**；记录 |
 * | 卡上次行＝**文件大小** | `scan-media` 回体只有 `name` / `absolutePath` 两个键 | **换扩展名**（回体里唯一真实的第二属性）；记录 |
 * | 条目类型＝**全类文件**（含 `.txt/.md/.pdf/.docx`） | `scan-media` 只回**媒体**（`SCAN_MEDIA_EXTENSIONS` ＝ image/video/audio 三类） | **只列媒体**；记录（"列文件"这一格**没做到**） |
 * | 缩略图走 `?w=` 缩略分支 | 已接：图片走 `/api/local-file?w=`（Pillow）；视频走**本仓新增** `/api/local-video-thumbnail`（绝对路径抽帧，`dir` 包含判） | 图片/视频进 `<img>`；音频仍图标兜底 |
 * | 窗口化 ＋ 加载哨兵 | `scan-media` 没有游标 | **不接**；改"取 `PAGE_SIZE + 1` 条 ⇒ 多出来就说被截断" |
 */

// ── 资产区（上屏文案）──────────────────────────────

/** 区名：`projectAssets.title`＝「项目资产」。
 *
 * ★ 与标签词条 `project.tabs.localAssets`**同字不同键**——标签行已随
 * 「创作页」那一档一起去掉，这里取的是**面板自己的标题键**（区头用它）。 */
export const PROJECT_ASSETS_TITLE = "项目资产";

/** 区名的 ⓘ 说明：`project.tabs.localAssetsInfo`——**整句按原值**。
 * （原本挂在这一档的标签气泡上；标签行去掉后**改挂区头**，文字一字未动。） */
export const PROJECT_ASSETS_INFO = "项目资产保存在本机";

/** 刷新钮名：`localAssets.refresh`＝「刷新」。 */
export const PROJECT_ASSETS_REFRESH_LABEL = "刷新";

/** 空态题：`projectAssets.emptyStateTitle`——**整句按原值**。 */
export const PROJECT_ASSETS_EMPTY_TITLE = "这个项目还没有资产";

/** 失败态题：`projectAssets.errorTitle`——**整句按原值**。 */
export const PROJECT_ASSETS_ERROR_TITLE = "加载失败";

/** 每页条数（100）。
 *
 * ★ 本仓**多发一条**（`PAGE_SIZE + 1`）当下限哨：回体多出来 ⇒ 说明被截断了，
 * 区底明说一句（截断不许静默，工程规范 #7）。 */
export const PROJECT_ASSETS_PAGE_SIZE = 100;

/** 到上限那句话（**本仓措辞**；本面按 `PAGE_SIZE + 1` 判截断，不做游标分页）。
 * 说"前 N 个"不说"最近 N 个"：后端排序是 `(mediaPriority, -mtime)`（音频 → 视频 → 图片，
 * 各自按时间降序），**不是**单纯按时间。 */
export const PROJECT_ASSETS_TRUNCATED_HINT = `只显示前 ${PROJECT_ASSETS_PAGE_SIZE} 个文件`;

// ── 埋点锚（沿用既有 id；约定 #67①）──────────────────────────────

export const PROJECT_DETAIL_BREADCRUMB_ID = "project-detail.breadcrumb";
export const PROJECT_DETAIL_BREADCRUMB_ROOT_ID = "project-detail.breadcrumb-root";
export const PROJECT_DETAIL_BREADCRUMB_CURRENT_ID = "project-detail.breadcrumb-current";

/** 资产面板根。 */
export const PROJECT_ASSETS_PANEL_ID = "local-assets.panel";
/** 区头那颗刷新钮。 */
export const PROJECT_ASSETS_REFRESH_ID = "local-assets.refresh";
/** 一张资产卡。 */
export const PROJECT_ASSETS_CARD_ID = "local-assets.node-card";

/** 列表卡上那一跳的埋点锚（**本仓加法**：整卡可点，独立锚是新增，记录）。 */
export const PROJECTS_ROW_DETAIL_ID = "projects-row-detail";

/** 列表卡整卡／双击＝「打开」（P-128）：整卡覆盖层的锚。 */
export const PROJECTS_ROW_OPEN_ID = "projects-row-open";

/** 列表卡上的「详情」动作名（**本仓加法**：卡上新增这颗独立钮，记录）。 */
export const PROJECT_DETAIL_ACTION_LABEL = "详情";

/** 详情页「打开画布」（**本仓加法**：P-128；开画布＝切画布＋跳工作台）。 */
export const PROJECT_DETAIL_OPEN_CANVAS_LABEL = "打开画布";
export const PROJECT_DETAIL_OPEN_CANVAS_ID = "project-detail.open-canvas";

// ── 测试锚（本仓惯例：行为契约用 `data-testid` 钉）────────────────────

export const PROJECT_DETAIL_PANEL_TEST_ID = "project-detail-panel";
export const PROJECT_ASSETS_TEST_ID = "project-assets";
export const PROJECT_ASSETS_GRID_TEST_ID = "project-assets-grid";
export const PROJECT_ASSETS_CARD_TEST_ID = "project-assets-card";
export const PROJECT_ASSETS_EMPTY_TEST_ID = "project-assets-empty";
export const PROJECT_ASSETS_ERROR_TEST_ID = "project-assets-error";
export const PROJECT_ASSETS_TRUNCATED_TEST_ID = "project-assets-truncated";
export const PROJECT_DETAIL_BREADCRUMB_CURRENT_TEST_ID = "project-detail-breadcrumb-current";

/** 进详情的动作名：`project.openDetail`＝「进入项目详情」。
 * 卡上不带字（列表卡整卡可点）⇒ 卡上那颗**只在无障碍名里用它**。 */
export const PROJECT_DETAIL_ENTER_LABEL = "打开项目详情";
