/** J 族「文件预览与播放」的**端点常量、缺省值与上屏文案** —— 每一项都带出处。
 *
 * 坐标（仓库约定）：本仓库源码按「路径 ＋ 符号名」引用；行号只作附注。
 *
 * ⚠️ 端点是 `/` 开头的导出常量：契约对账
 * （`tests/contract/test_frontend_backend_routes.py`）要求它们**落在真请求点上**才算数，
 * 所以它们只准住在客户端模块里、不许写进组件（约定 #67②）。
 */

// ── 端点 ─────────────────────────
//
// 三条资产预览口是**同一个注释组**（文字摘录 ＋ 只读元数据补全）；缩略图/流式/波形/播放散在 Files 与
// 媒体两组里——它们的公共点是"出的是字节或预计算 JSON，不是实体"。
export const ASSET_TEXT_PREVIEW_API_PATH = "/api/asset/text-preview"; //
export const DOCUMENT_READ_API_PATH = "/api/internal/document/read"; //
export const THUMBNAIL_ROUTE_PREFIX = "/api/thumbnail/"; //
/** 本地绝对路径视频抽帧（**本仓新增**）——项目资产卡用。
 *
 * 服务端 `files_read.serve_local_video_thumbnail`：`path`/`dir` 双绝对路径，
 * `dir` 包含判（realpath/commonpath），越界 400 `PATH_OUT_OF_ROOT`。
 */
export const LOCAL_VIDEO_THUMBNAIL_API_PATH = "/api/local-video-thumbnail";
export const VIDEO_STREAM_API_PATH = "/api/asset/video-stream"; //
export const VIDEO_PLAYBACK_API_PATH = "/api/asset/video-playback"; // （构造器的对应）
export const AUDIO_PEAKS_API_PATH = "/api/asset/peaks"; //

// ── 缺省值（构造器的形参缺省）────────────────────────
/** 文本摘录条数（缺省 200）。 */
export const DEFAULT_TEXT_PREVIEW_CHARS = 200; //
/** 分页读的起点（**1 起**，不是 0）。 */
export const DEFAULT_DOCUMENT_READ_OFFSET = 1; //
/** 分页读一页几行（缺省 2000）。 */
export const DEFAULT_DOCUMENT_READ_LIMIT = 2000; //
/** 悬停预览流的高度上限（缺省 480）。 */
export const DEFAULT_VIDEO_STREAM_MAX_HEIGHT = 480; //
/** 画布播放的高度上限（缺省 1080）。 */
export const DEFAULT_VIDEO_PLAYBACK_MAX_HEIGHT = 1080; //
/** 波形桶数（缺省 200；服务端夹在 50…4096）。 */
export const DEFAULT_AUDIO_PEAKS_BUCKETS = 200; //

// ── 预览的交互口径（悬停预览）──────
/** 悬停预览每圈只放前 5 秒，到点回到 0 重放（`PREVIEW_LOOP_LIMIT_S`）。 */
export const PREVIEW_LOOP_LIMIT_S = 5; //

// ── 上屏文案（取自语言包）──────────────────────
/** 文本摘录为空（`assetPreview.emptyText`）。 */
export const TEXT_PREVIEW_EMPTY_TEXT = "（空文件）"; //
/** 这一种文本读不了（`assetPreview.unsupportedText`）。 */
export const TEXT_PREVIEW_UNSUPPORTED_TEXT = "暂不支持预览此文件"; //
/** 流预览起不来（`assetPreview.videoUnavailable`）。 */
export const VIDEO_PREVIEW_UNAVAILABLE_TEXT = "预览暂不可用"; //
