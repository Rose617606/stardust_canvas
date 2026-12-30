/** R 族「LUT 库」（A11）—— 路径常量、URL 构造器、回体形状与文案。
 *
 * ## 这四条口是谁（后端出处逐条实读）
 *
 * | 本文件这条 | 路由 | 本仓出处（py 装饰器） | 成功码 |
 * |---|---|---|---|
 * | `listLuts` | `GET /api/luts` | `src/server/routers/luts.py` 的 `list_luts_route` | 200 |
 * | `importLut` | `POST /api/luts/import` | `src/server/routers/luts.py` 的 `import_lut_route` | **201** |
 * | `loadLutContent` | `GET /api/luts/content?name=…` | `src/server/routers/luts.py` 的 `lut_content_route` | 200 |
 * | `deleteLut` | `DELETE /api/luts/{name}` | `src/server/routers/luts.py` 的 `delete_lut_route` | 200 |
 *
 * ## 这一面的边界（设计口径）
 *
 * **不在媒体编辑链上、也不是渲染参数**：LUT 的应用是**浏览器端 WebGL 调色**，
 * 后端只当文件库——只存／发 `.cube` 文本（**零 DB**、无渲染参数），
 * 四条口就是本条全部。故本仓接的是**库管理面**（那四条口），
 * 「在图上套 LUT」需要渲染端调色引擎，**本仓没有**，不在本次范围（已记录在案）。
 *
 * ## 「无」档
 *
 * 调色下拉的"无"档是一个哨兵值（`__none__`），选项名 `colorAdjust.lut.none`＝zh「无」。
 * 本仓**不做下拉**（没有调色画布，选了也没处套）⇒ 这个哨兵不进本文件；已记录在案。
 */

// ── 路径常量（契约对账读的就是这里；三条直用 ＋ 一条当集合前缀）──────────

/** `GET /api/luts` 与 `DELETE /api/luts/{name}` 的**集合前缀**（`luts.py` 的 `LUTS_LIST_ROUTE`／`LUTS_DELETE_ROUTE`）。
 * Why 一个常量供两条：后端那两条路由本来就同住一个集合路径下（`/api/luts` 与
 * `/api/luts/{name}`），另立一个值相同的常量只会多一份要同步的副本。 */
export const LUTS_API_PATH = "/api/luts";

/** `POST /api/luts/import`（`luts.py` 的 `LUTS_IMPORT_ROUTE`；`FileInterceptor("file")`，32MiB 闸）。 */
export const LUTS_IMPORT_API_PATH = "/api/luts/import";

/** `GET /api/luts/content?name=…`（`luts.py` 的 `LUTS_CONTENT_ROUTE`；找不到回 **400** 不是 404）。 */
export const LUTS_CONTENT_API_PATH = "/api/luts/content";

// ── URL 构造器（带基址；调用点统一 `doFetch(构造器(...), { method })`＝形状 C）──

/** `GET /api/luts`。 */
export function lutsListUrl(baseUrl: string): string {
  return `${baseUrl}${LUTS_API_PATH}`;
}

/** `POST /api/luts/import`。 */
export function lutsImportUrl(baseUrl: string): string {
  return `${baseUrl}${LUTS_IMPORT_API_PATH}`;
}

/** `GET /api/luts/content`——查询参数 `?name=${encodeURIComponent(name)}`
 *（本仓后端 `luts.py` 的 `lut_content_route` 也是查参 `name`，不是路径段）。 */
export function lutsContentUrl(baseUrl: string, name: string): string {
  return `${baseUrl}${LUTS_CONTENT_API_PATH}?name=${encodeURIComponent(name)}`;
}

/** `DELETE /api/luts/{name}`——名字段 `/${encodeURIComponent(name)}`。
 * 名里带 `/` 时必须被编码成一个段（否则会打到别的路由上）。 */
export function lutsDeleteUrl(baseUrl: string, name: string): string {
  return `${baseUrl}${LUTS_API_PATH}/${encodeURIComponent(name)}`;
}

// ── 回体形状（`src/server/routers/luts.py` 实读）────────────────────────

/** 列表里的一条（`luts.py` 的 `list_luts`，两处构造）。
 *
 * ★ **`isPreset` 的键差照实保留**（`luts.py` 头注的既有行为）：预设项带
 * `isPreset: true`、工作区项**根本没有这个键**；同名时工作区条目覆盖预设并**丢掉**
 * 标记（界面上它会从「预设」掉到「我的」）。
 */
export interface LutEntry {
  /** 文件名（含 `.cube` 后缀）。 */
  name: string;
  /** 字节数。 */
  sizeBytes: number;
  /** 毫秒时间戳。 */
  mtime: number;
  /** **只有预设项有**（工作区项该键缺席——见上面那条）。 */
  isPreset?: boolean;
}

/** `GET /api/luts` 回体（`luts.py` 的 `list_luts` 直接回 `{"luts": entries}`）。 */
export interface LutListResult {
  luts: LutEntry[];
}

/** `POST /api/luts/import` 回体（`luts.py` 的 `import_lut` 直接回 `{"name": …}`；**201**）。
 * `writeUnique` 撞名时回的是 `" (n)"` 后缀化的**落盘名**，不是上传原名。 */
export interface LutImportResult {
  name: string;
}

/** `GET /api/luts/content` 回体（`luts.py` 的 `lut_content_route` 直接回 `{"content": …}`；utf-8 全文）。 */
export interface LutContentResult {
  content: string;
}

/** `DELETE /api/luts/{name}` 回体（`luts.py` 的 `delete_lut`；**幂等**——不存在也 `{ok:true}`）。 */
export interface LutDeleteResult {
  ok: boolean;
}

// ── 出网错误码（`luts.py` 的 LUT_*_CODE 常量区不变）──────────────────

/** 400 `name query parameter is required`。 */
export const LUT_NAME_REQUIRED_CODE = "LUT_NAME_REQUIRED";
/** 400 `file is required`。 */
export const LUT_FILE_REQUIRED_CODE = "LUT_FILE_REQUIRED";
/** 400 `invalid LUT name`。 */
export const LUT_INVALID_NAME_CODE = "LUT_INVALID_NAME";
/** 400 `LUT name too long (max 200 bytes)`。 */
export const LUT_NAME_TOO_LONG_CODE = "LUT_NAME_TOO_LONG";
/** 400 `LUT name must end with .cube`。 */
export const LUT_EXTENSION_REQUIRED_CODE = "LUT_EXTENSION_REQUIRED";
/** 400 `LUT name uses a reserved device name`。 */
export const LUT_RESERVED_NAME_CODE = "LUT_RESERVED_NAME";
/** 400 `LUT not found: <名>`——**反直觉格：找不到回 400 不是 404**。 */
export const LUT_NOT_FOUND_CODE = "LUT_NOT_FOUND";
/** 403 `Built-in LUT presets cannot be deleted`。 */
export const LUT_PRESET_IMMUTABLE_CODE = "LUT_PRESET_IMMUTABLE";
/** 413 `File too large`（多部分表单解析的 `LIMIT_FILE_SIZE` 文案 →）。 */
export const LUT_FILE_TOO_LARGE_CODE = "LUT_FILE_TOO_LARGE";
/** 500（本仓按底线 7 把原句放进 message）。 */
export const LUT_INTERNAL_CODE = "LUT_INTERNAL";

// ── 文案（中文档）──────────────

/** 这个面叫什么——「调色」。
 * 本仓这一面只到"库"（没有套色画布）⇒ 入口钮上补一个「LUT」把话说准。 */
export const CANVAS_COLOR_ADJUST_LABEL = "调色";

/** LUT 段标题 `colorAdjust.groupLut`（zh「LUT」）。
 * ⚠️ 中文档这一项**就是英文 `LUT`**——保持不变，不译。 */
export const LUT_GROUP_LABEL = "LUT";

/** 两个分组名。 */
export const LUT_GROUP_PRESETS_LABEL = "预设";
export const LUT_GROUP_MINE_LABEL = "我的 LUT";

/** 导入钮 `colorAdjust.lut.import`（zh「导入」）。 */
export const LUT_IMPORT_LABEL = "导入";
/** 删除钮的无障碍名 `colorAdjust.lut.delete`（zh「删除」）。 */
export const LUT_DELETE_LABEL = "删除";

/** 删前确认句 `colorAdjust.lut.deleteConfirm`（zh「删除该 LUT？」）——
 * 走 `window.confirm`，**不是**自绘确认框。 */
export const LUT_DELETE_CONFIRM = "确定删除该 LUT？";

/** 两句失败文案 `colorAdjust.lut.errorImport`／`errorDelete`。 */
export const LUT_IMPORT_FAILED = "导入 LUT 未成功";
export const LUT_DELETE_FAILED = "删除 LUT 未成功";

/** 十个预设的显示名（`colorAdjust.lutPreset.<stem>` 不变）。
 * 键＝文件名去 `.cube` 后缀（`filename.replace(/\.cube$/i,"")`）；
 * **查不到就回文件名本身**（键查不到时以文件名为兜底）。 */
export const LUT_PRESET_DISPLAY_NAMES: Record<string, string> = {
  "01_Portrait_Warm": "人像 · 暖色",
  "02_Portrait_Soft": "人像 · 柔光",
  "03_Landscape_Vivid": "风光 · 鲜亮",
  "04_Natural_Slide": "自然 · 胶片",
  "05_Travel_Bright": "旅拍 · 通透",
  "06_Classic_BW": "经典 · 黑白",
  "07_Modern_BW": "现代 · 黑白",
  "08_Magazine_Look": "杂志质感",
  "09_Smooth_BW": "柔光 · 黑白",
  "10_Vintage_Instant": "复古 · 一次成像",
};

/** 文件选择器的 `accept`——`.cube`。 */
export const LUT_FILE_ACCEPT = ".cube";

/** 预设名的显示口径：去 `.cube` 后缀查表，查不到回文件名。 */
export function lutPresetDisplayName(filename: string): string {
  const stem = filename.replace(/\.cube$/i, "");
  return LUT_PRESET_DISPLAY_NAMES[stem] ?? filename;
}

/** 面板自造文案（**本仓加法**：库管理面是新增面，逐条已记录在案）。 */
export const LUT_LIBRARY_TITLE = "调色 LUT 库";
export const LUT_LIBRARY_SUBTITLE =
  "内置预设只读；导入的 .cube 存放在工作区 .stardust/luts，可删除。";
export const LUT_LIBRARY_EMPTY = "这个库现在是空的（既没有预设，也没有导入的）。";
export const LUT_LIBRARY_LOAD_FAILED = "加载 LUT 列表失败";
