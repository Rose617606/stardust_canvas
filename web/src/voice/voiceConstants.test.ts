/** E 语音族常量（B12）—— 端点/构造器/文案/形状逐条钉死。
 *
 * 期望值出处（只许这两类）：
 * - 渲染端 bundle `B:`（`压缩归档`，`split("\n")` 数行）
 *   ／mcp-tools bundle `M:`（`resources/mcp-tools/dist/main.js`）；
 * - 我方后端实读 `src/server/routers/voice_isolation.py`（行号＝装饰器/常量那一行）。
 */

import { describe, expect, it } from "vitest";
import {
  VOICES_API_PATH,
  VOICE_CLONE_API_PATH,
  VOICE_DESIGN_API_PATH,
  VOICE_ISOLATION_API_PATH,
  voicesPath,
  voiceClonePath,
  voiceDesignPath,
  voiceIsolationPath,
  isolatedFilename,
  voiceAudioUrl,
  VOICE_SEARCH_PLACEHOLDER,
  VOICE_EMPTY_TEXT,
  VOICE_FILTER_LABELS,
  VOICE_USE_CUSTOM_PREFIX,
  VOICE_COPY_LABEL,
  VOICE_COPIED_LABEL,
  VOICE_ISOLATE_LABEL,
  VOICE_ISOLATE_RUNNING,
  VOICE_ISOLATE_OVER_LIMIT,
  VOICE_DESIGN_MISSING_FIELDS,
  VOICE_DESIGN_DESCRIPTION_LABEL,
  VOICE_DESIGN_TRIAL_TEXT_LABEL,
  VOICE_RESULT_VOICE_ID_LABEL,
  VOICE_CLONE_RECORD_NO_DEVICE,
  VOICE_CLONE_RECORD_PERMISSION_DENIED,
  VOICE_CLONE_RECORD_START_FAILED_TITLE,
  formatRecordingDuration,
  voiceRecordingErrorText,
  voiceRecordingFileName,
} from "./voiceConstants";

describe("voiceConstants：四条端点与构造器", () => {
  it("四条路径逐字对后端", () => {
    expect(VOICES_API_PATH).toBe("/api/speech/voices");
    expect(VOICE_CLONE_API_PATH).toBe("/api/speech/voice_clone");
    expect(VOICE_DESIGN_API_PATH).toBe("/api/speech/voice_design");
    expect(VOICE_ISOLATION_API_PATH).toBe("/api/speech/voice_isolation");
  });

  it("四个构造器＝基址拼路径（形状 C 的请求点用）", () => {
    expect(voicesPath("http://gw")).toBe("http://gw/api/speech/voices");
    expect(voiceClonePath("http://gw")).toBe("http://gw/api/speech/voice_clone");
    expect(voiceDesignPath("http://gw")).toBe("http://gw/api/speech/voice_design");
    expect(voiceIsolationPath("http://gw")).toBe("http://gw/api/speech/voice_isolation");
  });
});

describe("voiceConstants：隔离落点文件名（`handleVoiceIsolation` 逐字口径）", () => {
  it("取 basename、去掉扩展名、接 `-isolated`", () => {
    expect(isolatedFilename("audio/voice.wav")).toBe("voice-isolated");
    expect(isolatedFilename("a/b/c.mp3")).toBe("c-isolated");
  });

  it("无扩展名原样；basename 空（尾斜杠）回落到 `audio`（`?? \"audio\"`）", () => {
    expect(isolatedFilename("audio/raw")).toBe("raw-isolated");
    expect(isolatedFilename("audio/")).toBe("audio-isolated");
  });
});

describe("voiceConstants：上屏文案（zh 档逐字；坐标＝渲染端 bundle 语言包）", () => {
  it("音色库四条：搜索占位/空态/四个筛选名/自定义行前缀", () => {
    expect(VOICE_SEARCH_PLACEHOLDER).toBe("输入音色名称搜索"); //
    expect(VOICE_EMPTY_TEXT).toBe("没有匹配的音色"); //
    // 性别/年龄两档末两位已在 k1 订正（2026-10-11 复核 `cbe213fd`）：性别／年龄。
    expect(VOICE_FILTER_LABELS).toEqual(["语言", "口音", "性别", "年龄"]); //
    expect(VOICE_USE_CUSTOM_PREFIX).toBe("使用自定义 voice ID："); // （k1 订正；原写 ~~322586~~）
  });

  it("复制/已复制（声音克隆卡与设计卡的共用文案，两处同值）", () => {
    expect(VOICE_COPY_LABEL).toBe("复制"); //／322584
    expect(VOICE_COPIED_LABEL).toBe("已复制"); //／322583
  });

  it("人声去噪三条：动作名/进行中/超限说明（`canvas.voiceIsolate*`）", () => {
    expect(VOICE_ISOLATE_LABEL).toBe("人声去噪"); //
    expect(VOICE_ISOLATE_RUNNING).toBe("正在去噪…"); // （k1 订正；原写 ~~322604~~）
    expect(VOICE_ISOLATE_OVER_LIMIT).toBe("音频超过 300 秒时不能去噪"); //
  });

  it("设计表单：两格标签/必填句/结果行标签", () => {
    expect(VOICE_DESIGN_DESCRIPTION_LABEL).toBe("音色描述"); //
    expect(VOICE_DESIGN_TRIAL_TEXT_LABEL).toBe("试听文本"); // （k1 订正；原写 ~~322592~~）
    expect(VOICE_DESIGN_MISSING_FIELDS).toBe("音色描述与试听文本均为必填。"); //
    expect(VOICE_RESULT_VOICE_ID_LABEL).toBe("voice_id"); // （克隆卡）／322596（设计卡；k1 订正，原写 ~~322593~~）
  });
});

describe("voiceConstants：录制样本（P-36b/c 的落盘名/计时/错误人话）", () => {
  it("录制容器 → 统一 .wav（webm/mp4/ogg/空 type 都落 .wav，名字必须跟上传字节一致）", () => {
    expect(voiceRecordingFileName(new Blob(["x"], { type: "audio/webm;codecs=opus" }), 123)).toBe(
      "voice-sample-123.wav",
    );
    expect(voiceRecordingFileName(new Blob(["x"], { type: "audio/mp4" }), 456)).toBe(
      "voice-sample-456.wav",
    );
    expect(voiceRecordingFileName(new Blob(["x"], { type: "audio/ogg" }), 789)).toBe(
      "voice-sample-789.wav",
    );
    expect(voiceRecordingFileName(new Blob(["x"]), 1)).toBe("voice-sample-1.wav");
  });

  it("计时显示 mm:ss；负数/NaN 按 0（不把坏读数当时间）", () => {
    expect(formatRecordingDuration(0)).toBe("00:00");
    expect(formatRecordingDuration(9)).toBe("00:09");
    expect(formatRecordingDuration(65)).toBe("01:05");
    expect(formatRecordingDuration(600)).toBe("10:00");
    expect(formatRecordingDuration(-3)).toBe("00:00");
    expect(formatRecordingDuration(Number.NaN)).toBe("00:00");
  });

  it("启动错误 → 中文人话：权限拒绝/无设备各一句，其余带原文", () => {
    expect(voiceRecordingErrorText(new DOMException("d", "NotAllowedError"))).toBe(
      VOICE_CLONE_RECORD_PERMISSION_DENIED,
    );
    expect(voiceRecordingErrorText(new DOMException("d", "SecurityError"))).toBe(
      VOICE_CLONE_RECORD_PERMISSION_DENIED,
    );
    expect(voiceRecordingErrorText(new DOMException("d", "NotFoundError"))).toBe(
      VOICE_CLONE_RECORD_NO_DEVICE,
    );
    expect(voiceRecordingErrorText(new Error("boom"))).toBe(
      `${VOICE_CLONE_RECORD_START_FAILED_TITLE}：boom`,
    );
  });
});

describe("voiceConstants：试听 URL（云 URL 与工作区路径两格）", () => {
  it("http(s) 原样（云轨 trial 下载失败时就是 URL，`src/canvas/tts_cloud.py` 的 `CloudTtsSynthesizer.design_voice`）", () => {
    expect(voiceAudioUrl("https://cdn.example.com/trial.mp3", "http://gw")).toBe(
      "https://cdn.example.com/trial.mp3",
    );
    expect(voiceAudioUrl("HTTP://cdn/t.mp3", "http://gw")).toBe("HTTP://cdn/t.mp3");
  });

  it("工作区相对路径走 /files/{path}（先例 `nodes/MediaNode.tsx` 的 `mediaFileUrl(path)`）", () => {
    expect(voiceAudioUrl("audio/a b.mp3", "http://gw")).toBe("http://gw/files/audio/a%20b.mp3");
  });
});
