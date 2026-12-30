/** S 族「杂项」常量与判据 —— 逐格钉出处（实读或后端实读）。
 *
 * | 本件钉的格 | 出处 |
 * |---|---|
 * | 三条端点值 | 后端 `src/canvas/misc_ops.py` 的 `I18N_LANG_PATH`／`HEIC_PREVIEW_PATH`／`WEB_MEDIA_PATH`（端点常量） |
 * | `toStardustLang`（`zh`→`zh-Hans`、其余原样、空回空） | 桌面端主进程打包产物中该函数的映射表，逐字 |
 * | `isHeicFilename`／`extensionFromFilename` | 渲染端 逐字（含 `?`/`#` 先截） |
 * | 语言两个选项值／标签 | 渲染端设置页 （`{value:"en",label:"English"}`／`{value:"zh",label:"中文"}`） |
 * | 语言三句 zh 文案 | 渲染端 i18n／|
 * | 五操作／质量档／容器档／字幕格式／播放列表档 | MCP 工具 `web_media` 的 inputSchema（打包产物中按工具名可搜；k2 订正已落）＋后端九条校验（`canvas/misc_ops.py` 的 `validate_web_media_request`） |
 * | 两条服务端原句 | 后端 `src/canvas/misc_ops.py` 的 `_attempt_error_text`（逐字） |
 */

import { describe, expect, it } from "vitest";

import {
  AUDIO_CONTAINER_OPTIONS,
  HEIC_PREVIEW_API_PATH,
  I18N_LANG_API_PATH,
  I18N_LANG_EFFECTIVE_UI_VALUE,
  MAX_ITEMS_MAX,
  MAX_ITEMS_MIN,
  ONLY_HEIC_MESSAGE,
  PLAYLIST_MODE_OPTIONS,
  SUBTITLE_FORMAT_OPTIONS,
  VIDEO_CONTAINER_OPTIONS,
  VIDEO_QUALITY_OPTIONS,
  WEB_MEDIA_API_PATH,
  WEB_MEDIA_DEFAULT_FORM,
  WEB_MEDIA_OPERATIONS,
  buildWebMediaRequest,
  extensionFromFilename,
  heicPreviewPath,
  i18nLangPath,
  isHeicFilename,
  isUiLanguageAvailable,
  toStardustLang,
  webMediaPath,
} from "./miscConstants";

describe("miscConstants：端点与构造器", () => {
  it("三条端点值逐字（后端装饰器行实读）", () => {
    expect(I18N_LANG_API_PATH).toBe("/api/i18n/lang");
    expect(HEIC_PREVIEW_API_PATH).toBe("/api/media/heic-preview");
    expect(WEB_MEDIA_API_PATH).toBe("/api/web-media/yt-dlp");
  });

  it("构造器＝基址＋端点（三条各一条）", () => {
    expect(i18nLangPath("http://gw")).toBe("http://gw/api/i18n/lang");
    expect(webMediaPath("http://gw")).toBe("http://gw/api/web-media/yt-dlp");
  });

  it("heic 构造器把文件名放进 `?filename=` 且编码（`encodeURIComponent` 编码）", () => {
    expect(heicPreviewPath("http://gw", "photo.heic")).toBe(
      "http://gw/api/media/heic-preview?filename=photo.heic",
    );
    expect(heicPreviewPath("http://gw", "中文 图.HEIC")).toBe(
      "http://gw/api/media/heic-preview?filename=%E4%B8%AD%E6%96%87%20%E5%9B%BE.HEIC",
    );
  });
});

describe("miscConstants：toStardustLang（渲染端逐字）", () => {
  it("zh ⇒ zh-Hans；en 原样；空回空；其它原样透传", () => {
    expect(toStardustLang("zh")).toBe("zh-Hans");
    expect(toStardustLang("en")).toBe("en");
    expect(toStardustLang("")).toBe("");
    expect(toStardustLang("ja")).toBe("ja");
  });
});

describe("miscConstants：界面语言可用性（P-01 诚实化）", () => {
  it("本版本只有中文可切换；English 标不可用；勾选态取实际界面语言", () => {
    expect(isUiLanguageAvailable("zh")).toBe(true);
    expect(isUiLanguageAvailable("en")).toBe(false);
    expect(I18N_LANG_EFFECTIVE_UI_VALUE).toBe("zh");
  });
});

describe("miscConstants：HEIC 判据（渲染端逐字）", () => {
  it("extensionFromFilename：取末段扩展名折小写；`?`/`#` 之后先截掉", () => {
    expect(extensionFromFilename("photo.HEIC")).toBe("heic");
    expect(extensionFromFilename("dir/a.heif")).toBe("heif");
    expect(extensionFromFilename("plain")).toBe("plain");
    expect(extensionFromFilename("")).toBe("");
    // 第一句：`filename.split("?")[0]?.split("#")[0] ?? filename`。
    expect(extensionFromFilename("a.heic?w=200")).toBe("heic");
    expect(extensionFromFilename("a.heic#frag")).toBe("heic");
  });

  it("isHeicFilename：只认 heic/heif 两个扩展名（大小写不敏感）", () => {
    expect(isHeicFilename("photo.heic")).toBe(true);
    expect(isHeicFilename("photo.HEIF")).toBe(true);
    expect(isHeicFilename("photo.jpg")).toBe(false);
    expect(isHeicFilename("")).toBe(false);
    // ★ 无点裸名「heic」⇒ 渲染端 `split(".").pop()` 回**整名**、恰等于 `heic` ⇒ **true**。
    // ⚠️ 后端 `src/canvas/files_read_service.py` 的 `extension_of` 在同一格回 `""` ⇒ false
    // ——**这一格两端本来就不同**（渲染端函数与后端函数是两份），本包照**渲染端**逐字。
    expect(isHeicFilename("heic")).toBe(true);
  });
});

describe("miscConstants：yt-dlp 取值集（MCP 工具 schema 逐字）", () => {
  it("五操作次序照实读数组", () => {
    expect(WEB_MEDIA_OPERATIONS).toEqual([
      "inspect",
      "download_video",
      "download_audio",
      "download_subtitles",
      "download_thumbnail",
    ]);
  });

  it("质量/容器/字幕格式/播放列表档与两界限", () => {
    expect(VIDEO_QUALITY_OPTIONS).toEqual(["best", "2160p", "1080p", "720p", "480p"]);
    expect(VIDEO_CONTAINER_OPTIONS).toEqual(["mp4", "mkv", "webm"]);
    expect(AUDIO_CONTAINER_OPTIONS).toEqual(["mp3", "m4a", "wav"]);
    expect(SUBTITLE_FORMAT_OPTIONS).toEqual(["srt", "vtt"]);
    expect(PLAYLIST_MODE_OPTIONS).toEqual(["single", "all"]);
    expect(MAX_ITEMS_MIN).toBe(1);
    expect(MAX_ITEMS_MAX).toBe(50);
  });

  it("本地门的拒绝文案", () => {
    expect(ONLY_HEIC_MESSAGE).toBe("只能转换 HEIC/HEIF 格式的文件");
  });
});

describe("miscConstants：buildWebMediaRequest（只发当前操作相关的键）", () => {
  const base = WEB_MEDIA_DEFAULT_FORM;

  it("download_video：quality 空串不发／非空带值；container＝视频容器；format_id trim 非空才发", () => {
    const quiet = buildWebMediaRequest({ ...base, type: "download_video", url: " https://example.test/v ", quality: "", formatId: "  ", videoContainer: "mkv" });
    expect(quiet).not.toHaveProperty("quality");
    expect(quiet).not.toHaveProperty("format_id");
    expect(quiet.container).toBe("mkv");
    expect(quiet.url).toBe("https://example.test/v");

    const loud = buildWebMediaRequest({ ...base, type: "download_video", quality: "1080p", formatId: " 137 ", videoContainer: "webm" });
    expect(loud.quality).toBe("1080p");
    expect(loud.format_id).toBe("137");
    expect(loud.container).toBe("webm");
  });

  it("download_audio：container＝音频容器", () => {
    expect(buildWebMediaRequest({ ...base, type: "download_audio", audioContainer: "wav" }).container).toBe("wav");
  });

  it("max_items：all 档数字串转数值、非数字发原串、空串不发；single 档不发", () => {
    expect(buildWebMediaRequest({ ...base, playlistMode: "all", maxItems: " 25 " }).max_items).toBe(25);
    expect(buildWebMediaRequest({ ...base, playlistMode: "all", maxItems: " abc " }).max_items as unknown).toBe("abc");
    expect(buildWebMediaRequest({ ...base, playlistMode: "all", maxItems: "  " })).not.toHaveProperty("max_items");
    expect(buildWebMediaRequest({ ...base, playlistMode: "single", maxItems: "25" })).not.toHaveProperty("max_items");
  });

  it("url 两端 trim", () => {
    expect(buildWebMediaRequest({ ...base, url: "  https://example.test/a?b=1  " }).url).toBe("https://example.test/a?b=1");
  });
});
