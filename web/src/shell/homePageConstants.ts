/** 首页（P-408）的文案与测量常量 —— 唯一出处是
 *  《Stardust 视觉系统》（2026-10-30） 的首页样张。
 *
 * ★ 这些句子**照实取自设计稿**，不是可自由改写的产品文案：改一个字 = 与设计稿不一致。
 *   样张里的「日常返回／首次启动」两套文案共用同一骨架（README 第 3 节）。
 */

/** 首启 Hero 的主操作（页头「新建项目」不在 P-408 五处台账内，未动页头）。 */
export const HOME_NEW_PROJECT_LABEL = "新建项目";

/** Hero · 日常返回。 */
export const HOME_RETURN_EYEBROW_PREFIX = "当前项目 · ";
export const HOME_RETURN_TITLE_LINE_1 = "接着，";
export const HOME_RETURN_TITLE_LINE_2 = "把想法做成作品。";
export const HOME_RETURN_DESCRIPTION = "回到上次的创作现场，接着连接素材、模型与结果。";
export const HOME_CONTINUE_LABEL = "继续创作";
export const HOME_VIEW_PROJECT_LABEL = "查看项目";
export const HOME_LAST_OPENED_PREFIX = "上次打开：";
export const HOME_LOCAL_SAVED_SUFFIX = " · 已保存到本地";

/** Hero · 首次启动。 */
export const HOME_FIRST_EYEBROW = "欢迎来到 Stardust Canvas";
export const HOME_FIRST_TITLE = "从一张画布，开始第一部作品。";
export const HOME_FIRST_DESCRIPTION =
  "把素材放到画布上，让 AI 帮你串起每一步，直到想法变成看得见的作品。";
export const HOME_TRY_CANVAS_LABEL = "先看看画布";
export const HOME_FIRST_META = "素材与作品都保存在你自己的机器上";

/** Hero 右侧「从素材到作品」示意。 */
export const HOME_SCENE_LABEL = "从素材到作品";
export const HOME_SCENE_PROMPT_HEAD = "创意与提示词";
export const HOME_SCENE_PROMPT_TEXT = "一只白色咖啡杯，柔和的自然光，安静的清晨。";
export const HOME_SCENE_IMAGE_HEAD = "图片 · 已生成";
export const HOME_SCENE_OUTPUT_SUFFIX = " · 成片";
export const HOME_SCENE_OUTPUT_STATUS = "已完成";
/** 设计稿的连线路径（viewBox 700×430，`preserveAspectRatio="none"` 拉伸到容器）。 */
export const HOME_SCENE_LINE_PATH = "M160 220 C250 220 250 150 340 150 S470 220 520 290";

/** 最近作品。 */
export const HOME_RECENT_WORKS_SECTION_LABEL = "最近作品";
export const HOME_RECENT_WORKS_DESCRIPTION = "真实产物优先，不用统计数字凑数。";
export const HOME_VIEW_ALL_LABEL = "查看全部";
export const HOME_PROJECT_CARD_TITLE_SUFFIX = " · 当前画布";
export const HOME_PROJECT_CARD_KIND_LABEL = "项目";
export const HOME_PROJECT_CARD_ACTION = "回到画布";
export const HOME_MEDIA_EDIT_ACTION = "继续编辑";
export const HOME_MEDIA_PLAY_ACTION = "播放";
export const HOME_MEDIA_OPEN_ACTION = "打开";

/** 媒材大类的中文名（与 `FILE_TYPE_BY_EXTENSION` 的五个值对齐；scan-media 只回前三类）。 */
export const HOME_MEDIA_KIND_LABELS: Readonly<Record<string, string>> = {
  image: "图片",
  video: "视频",
  audio: "音频",
  other: "文件",
};

/** 音频波形槽的 9 根柱高（px）：设计稿 `work-card .audio-thumb i` 的逐条值。 */
export const HOME_AUDIO_WAVE_BAR_HEIGHTS: readonly number[] = [18, 32, 48, 26, 40, 52, 22, 36, 16];

/** 最近作品取几张：一屏能看清的"接着干"短名单（全量归资产/项目页）。 */
export const HOME_RECENT_WORK_LIMIT = 6;

/** 测试与审计用的锚点（组件与测试共用同一串，避免"改名只改一边"）。 */
export const HOME_TESTIDS = {
  column: "home-column",
  hero: "home-hero",
  heroEyebrow: "home-hero-eyebrow",
  heroTitle: "home-hero-title",
  heroDescription: "home-hero-description",
  heroMeta: "home-hero-meta",
  heroScene: "home-hero-scene",
  heroSceneImage: "home-hero-scene-image",
  heroSceneOutput: "home-hero-scene-output",
  recentWorks: "home-recent-works",
  recentWorkCard: "home-recent-work-card",
  recentLoading: "home-recent-loading",
  recentError: "home-recent-error",
  recentWorksError: "home-recent-works-error",
  notice: "home-notice",
} as const;
