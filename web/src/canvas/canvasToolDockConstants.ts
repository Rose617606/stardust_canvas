/** 画布底部工具栏的常量（常驻横条形态）。
 *
 * 命名与分工照同族的做法（`comfyui/comfyuiLibraryConstants`／`luts/lutsConstants`）：
 * **埋点名**（`data-action-ui-id`，测试与真机都按它找）、**文案**、**落点类名**三样
 * 在这里各留一份，组件与用例都从这一处取（手写两份必然漂）。
 *
 * ★★ **本次改造的唯一依据**：
 * - 「节点等等相关操作都放到底部工具栏 和 figma 类似」——先前的"一颗浮钮 → 点开清单"
 *   （先前口径）**作废**，本文件改成**常驻底部横条**；
 * - 「双击也可以添加节点 之前是我错了」——**双击空白建节点
 *   恢复，与底栏并存**；之前"取消双击/双击无菜单"的口径作废（`CanvasPaneDoubleClick`
 *   已恢复）；
 * - 「框选节点的按钮也要有吧」——模式组是**三态**：选择（V）／框选（B）／小手（H），
 *   默认选择；空格+拖始终可临时平移。
 * - 横条上的创建钮顺序：文本／表格／图片／视频／音频／3D 导演台／ComfyUI 工作流。
 *
 * ★ 工具条是**常驻**底部横条 `canvas.tool-dock`
 * （`bottom: CANVAS_TOOL_DOCK_BOTTOM_PX(12)`、`left: 50%`；`aria-label` 是
 * `canvas.toolbar.label`＝**"画布工具"**，中文词表）。
 */

/**
 * 尾部那颗「画布工具」钮（点开：管理标签／LUT 库／水印设置／重载画布）。
 *
 * ★ 埋点名**仍用旧名**：真机与 E2E（`web/e2e/controls/*`）按这个 id 找它，改名等于
 * 把"标签管理器可达"那一路的牙全拔掉。**改名换的是皮，不是身份**——它仍是"工具清单
 * 的入口"，只是从圆钮变成長条尾端的一颗。
 */
export const CANVAS_TOOL_DOCK_TRIGGER_ACTION_ID = "canvas.tool-dock-trigger";

/** 工具清单那一层（Radix 菜单内容，portal 到 body）。**本仓新加的自动化钩子**。 */
export const CANVAS_TOOL_DOCK_MENU_ACTION_ID = "canvas.tool-dock-menu";

/** 清单里的「标签管理」那一条。
 *  ★ 不复用 `canvas.tag-manager-trigger`（那是**顶栏那颗**的埋点，已撤除并
 *  进 `App.entries.test.tsx` 的 `RETIRED_ENTRY_IDS`）——两个不同的东西不该共用一个名。 */
export const CANVAS_TOOL_DOCK_TAG_MANAGER_ACTION_ID = "canvas.tool-dock-tag-manager";

/** 清单里的「LUT 库」那一条（「位置可以放到底部画布工具条的
 *  画布工具中」——从画布左上角常驻排移进这份清单）。
 *
 *  ★ 文案**不在这里再写一份**：`luts/LutLibraryEntry.tsx` 的 `LUT_ENTRY_LABEL`
 *  是这个名字的唯一事实来源（写第二份必然漂）。 */
export const CANVAS_TOOL_DOCK_LUT_LIBRARY_ACTION_ID = "canvas.tool-dock-lut-library";

/** 清单里的「水印设置」那一条（「水印设置移动到画布工具里面」——
 *  从画布右下角常驻 chip 移进这份清单）。
 *
 *  ★ 文案**不在这里再写一份**：`canvas/watermarkConstants.ts` 的 `WATERMARK_CHIP_LABEL`
 *  是这个名字的唯一事实来源（写第二份必然漂）。 */
export const CANVAS_TOOL_DOCK_WATERMARK_ACTION_ID = "canvas.tool-dock-watermark-settings";

/** 工具栏尾部那颗「标签筛选」钮（P-164）。调色板入口（`canvas.toolbar-tags`）；
 *  本仓是「横条＋尾部次级钮」，
 *  不把它塞进工具清单——它是同一排上的独立次级钮。 */
export const CANVAS_TOOL_DOCK_TAG_FILTER_ACTION_ID = "canvas.tool-dock-tag-filter";
export const CANVAS_TOOL_DOCK_TAG_FILTER_LABEL = "标签筛选";

/** 画布调色板浮层（`CanvasTagPalette`）。 */
export const CANVAS_TAG_PALETTE_ACTION_ID = "canvas.tag-dock-palette";
/** 调色板里的一条标签（`canvas.toolbar-tag-filter`）。 */
export const CANVAS_TAG_PALETTE_TAG_ACTION_ID = "canvas.toolbar-tag-filter";
export const CANVAS_TAG_PALETTE_PREVIOUS_ACTION_ID = "canvas.tag-filter-previous";
export const CANVAS_TAG_PALETTE_NEXT_ACTION_ID = "canvas.tag-filter-next";
export const CANVAS_TAG_PALETTE_CLEAR_ACTION_ID = "canvas.tag-filter-clear";
/** 上一个 / 下一个的无障碍名（`canvasTags.previousMatch` / `nextMatch`）。 */
export const CANVAS_TAG_PALETTE_PREVIOUS_LABEL = "上一个匹配";
export const CANVAS_TAG_PALETTE_NEXT_LABEL = "下一个匹配";

/** 清单里的「重载画布」那一条。
 *  ★ 顶栏那颗「重新加载」之前**无埋点、零测试覆盖**——归位时一并补上。 */
export const CANVAS_RELOAD_CANVAS_ACTION_ID = "canvas.reload-canvas";

/** 尾部「画布工具」钮的无障碍名/悬停文案 —— `canvas.toolbar.label`
 *  （"画布工具"）。★ 保持这个名字：帮助文案与实体库落卡提示都按它命名。 */
export const CANVAS_TOOL_DOCK_LABEL = "画布工具";

/** 「重载画布」的名字——顶栏那颗叫「重新加载」，归位时**改名**：它重载的是画布，
 *  不是整页、不是后端（定案："重新加载 = 重建画布组件"）。
 *  ★ 别与「整应用重载」混写：本条只重载画布。 */
export const CANVAS_RELOAD_CANVAS_LABEL = "重载画布";

// ── 底部工具栏：七颗创建钮──────────────────────────────────────────
//
// 埋点名与先前「双击 → 菜单」那套 `canvas.menu-add-*` **分开**：两个入口虽然走到
// 同一条创建链，但**入口身份不同**（菜单那套是"在菜单里挑"，工具栏这套是
// "在视口中心直接建 / 直达某一屏"）。共用一个名会让"哪条入口真的点过"失去判据。

/** 工具栏本体（`role="toolbar"` 那一条）的埋点名。本仓用 `canvas.tool-dock`
 * 给"工具清单"那一路，**本条另起一个名**
 *  ——它是**整个横条**，不是那份清单。真机按它量整条的矩形/可见性。 */
export const CANVAS_TOOLBAR_ACTION_ID = "canvas.toolbar";

/** 文本：在当前视口中心直接建一张文本卡（不再经过菜单）。 */
export const CANVAS_TOOLBAR_ADD_TEXT_ACTION_ID = "canvas.toolbar-add-text";
/** 表格：同文本（当前视口中心直接建）。 */
export const CANVAS_TOOLBAR_ADD_TABLE_ACTION_ID = "canvas.toolbar-add-table";
/** 图片：打开建节点菜单的**媒体屏**，预选 image。 */
export const CANVAS_TOOLBAR_ADD_IMAGE_ACTION_ID = "canvas.toolbar-add-image";
/** 视频：同上，预选 video。 */
export const CANVAS_TOOLBAR_ADD_VIDEO_ACTION_ID = "canvas.toolbar-add-video";
/** 音频：同上，预选 audio。 */
export const CANVAS_TOOLBAR_ADD_AUDIO_ACTION_ID = "canvas.toolbar-add-audio";
/** 3D 导演台：**占位**（未开放）——必须 disabled，不许假装能点。 */
export const CANVAS_TOOLBAR_ADD_DIRECTOR_3D_ACTION_ID = "canvas.toolbar-add-director-3d";
/** ComfyUI 工作流：打开建节点菜单的**工作流清单屏**。 */
export const CANVAS_TOOLBAR_ADD_WORKFLOW_ACTION_ID = "canvas.toolbar-add-comfyui-workflow";

/** 文本钮的文案。 */
export const CANVAS_TOOLBAR_ADD_TEXT_LABEL = "文本";
/** 表格钮的文案。 */
export const CANVAS_TOOLBAR_ADD_TABLE_LABEL = "表格";
/** 3D 导演台的文案（占位，未开放）。 */
export const CANVAS_TOOLBAR_ADD_DIRECTOR_3D_LABEL = "3D 导演台";
/** 3D 导演台不可点的原因——tooltip 文案（「未开放」）。 */
export const CANVAS_TOOLBAR_ADD_DIRECTOR_3D_UNAVAILABLE = "未开放";
/** ComfyUI 工作流钮的文案。 */
export const CANVAS_TOOLBAR_ADD_WORKFLOW_LABEL = "ComfyUI 工作流";

/** 画布没就绪（读失败态/独立挂载）时，创建钮与模式组的 tooltip——点了也建不了，明说。 */
export const CANVAS_TOOLBAR_CANVAS_NOT_READY = "画布尚未就绪";

// ── 模式组（选择／小手）——缺陷「底部工具栏没有选择工具啊」────────────────
// 模式组沿用 `canvas.toolbar.move-mode*` 这一族命名
// （Move V / Hand H 两档 menuitemradio，当前项打勾）。
// 本仓用**两态按钮组**（aria-pressed）而不是 split menu：两项都在台面上，少一跳。

/** 画布操作模式。`select`＝点选/拖节点（空白拖拽不动作）；`box`＝拖空白框选；
 *  `hand`＝拖空白平移。默认 `select`。 */
export type CanvasInteractionMode = "select" | "box" | "hand";

/** 「选择」钮的埋点（`canvas.toolbar.move-mode` 那一族）。 */
export const CANVAS_TOOLBAR_MODE_SELECT_ACTION_ID = "canvas.toolbar-mode-select";
/** 「框选」钮的埋点（「框选节点的按钮也要有吧」）。 */
export const CANVAS_TOOLBAR_MODE_BOX_ACTION_ID = "canvas.toolbar-mode-box";
/** 「小手」钮的埋点。 */
export const CANVAS_TOOLBAR_MODE_HAND_ACTION_ID = "canvas.toolbar-mode-hand";
/** 三钮的无障碍名/悬停文案（带快捷键，与按钮行为同一份）。 */
export const CANVAS_TOOLBAR_MODE_SELECT_LABEL = "选择（V）";
export const CANVAS_TOOLBAR_MODE_BOX_LABEL = "框选（B）";
export const CANVAS_TOOLBAR_MODE_HAND_LABEL = "小手（H）";
/** 模式组这一格的无障碍名。 */
export const CANVAS_TOOLBAR_MODE_GROUP_LABEL = "画布交互模式";
/** 模式组这一格的埋点（真机量三态按钮组用）。 */
export const CANVAS_TOOLBAR_MODE_GROUP_ACTION_ID = "canvas.toolbar-mode-group";

/**
 * 工具栏的**皮**（与落点分开：落点是定案，皮是观感）。
 * Figma 式横条：纸白底＋发丝边＋浮层阴影；高度由内容撑。
 * ★ **不在这一层做滚动**：尾部「管理标签」面板与调色板是**本条的绝对定位后代**
 * （`bottom-full` 朝上开）——一旦这里成为滚动容器，它们会被裁掉。
 * 滚动放在内层那一行（`CANVAS_TOOL_DOCK_ROW_CLASS`），它只装按钮、不装浮层。
 * 小屏靠**隐藏文字标签**（组件里 `hidden xl:inline`）＋内行横向滚动收窄。
 */
export const CANVAS_TOOL_DOCK_SURFACE_CLASS =
  "max-w-full rounded-lg border border-border bg-card shadow-pop";

/** 工具栏内层那一行：装按钮/分隔线/尾部两钮，**只有它滚动**（见上 Why）。 */
export const CANVAS_TOOL_DOCK_ROW_CLASS =
  "flex min-w-0 items-center gap-1 overflow-x-auto px-1.5 py-1";

/** 标签面板壳的挂点名（`tags/TagManagerPanel.tsx` 的 `data-action-ui-id`）。
 *  真机探针与用例按它找面板（"朝上开"由面板自己的 `placement` prop 承担，见下）。 */
export const TAG_MANAGER_PANEL_ACTION_ID = "canvas.tag-manager";

/**
 * 工具栏的落点 —— 定案类：`absolute bottom-3 left-1/2 -translate-x-1/2`
 * （底部居中、`bottom:12`；本仓底中之前为空位）。
 * **现在是一条常驻横条**（和 figma 类似），不再是一颗浮钮；
 * 落点一个字没动——皮在 `CANVAS_TOOL_DOCK_SURFACE_CLASS`。
 *
 * `flex` 与 `z-[57]` 是本仓画布层要的两样，都不是新规矩：
 * - `flex`：外框是量 `bottom-full` 的**包含块**——尾部标签面板/调色板以条顶边为基准
 *   朝上开（`bottom-[calc(100%+n)]`）。`flex` 让外框高度＝条高，不掺行内盒的下降部。
 * - `z-[57]`：与画布层其余浮层同档（画布提示列 `top-14` 那一列也是 `z-[57]`）。
 *   ★ 画布左上「文件/帮助」与右下「水印」的常驻入口已撤（保持简洁）；
 *   LUT 库／水印设置改住本工具清单——本条的落点契约不动。
 */
export const CANVAS_TOOL_DOCK_POSITION_CLASS =
  "absolute bottom-3 left-1/2 z-[57] flex -translate-x-1/2";

/**
 * 面板锚点 —— 面板的**定位包含块**（零尺寸，落在横条顶边中点：`bottom-full` 把它抬到
 * 条顶边、`left-1/2` 落在条中线上）。
 *
 * ★ **翻面已 prop 化**：面板壳自己按 `TagManagerPanel` 的
 * `placement="above"` 摆——两档定位类见 `tags/TagManagerPanel.tsx` 件头「开合方向 prop」
 * 一节与那件的 `TAG_MANAGER_PANEL_PLACEMENT_CLASS`。**早期从外面打的 Tailwind
 * 任意变体覆盖**（`[&>div[data-action-ui-id='canvas.tag-manager']]:top-auto`／
 * `:bottom-[6px]`／`:translate-x-1/2`）**已撤除**——外面不再认识壳类，那边改定位
 * 类不再需要跟着改这里（旧耦合点就此解除）。
 *
 * ⚠️ 锚点自己仍是**承重的**：面板 `above` 档的 6px 缝写在 `calc(100% + 6px)` 里，
 * 而 `100%` ＝ 本锚点的高度（= 0）——零尺寸与贴条顶边的位置就是那 6px 的出处
 * （真机观测：面板矩形在横条上方、缝 6px、居中、不出屏；1440／1024 两档）。
 */
export const TAG_MANAGER_PANEL_ANCHOR_CLASS = "absolute bottom-full left-1/2 z-10 h-0 w-0";
