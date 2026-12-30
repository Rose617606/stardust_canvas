/** 录音转 WAV（P-36c）—— 浏览器录音容器 → 16-bit PCM WAV，**零新依赖**。
 *
 * ## 为什么必须有这一跳
 *
 * Chrome 的 `MediaRecorder` 出 `audio/webm`，而云端音色克隆只收 **mp3/m4a/wav**
 * （`src/canvas/tts_cloud.py` 的 `CLOUD_TTS_VOICE_CLONE_EXT_TO_MIME`）⇒ 不转码的话
 * 「确认→入库→提交声音克隆」在 Chrome 上必被服务端拒绝。这里用浏览器自带的
 * `AudioContext.decodeAudioData` 解码，再手写 WAV 头＋PCM 采样；不引入任何依赖。
 *
 * ## 产物口径
 *
 * - **单声道、原采样率**（任务定案的最小口径；克隆样本不需要立体声）。
 * - 16-bit 小端 PCM，标准 44 字节 RIFF/WAVE 头。
 * - 多声道输入按算术平均下混（不下混会让声道数/字节率跟样本数据对不上）。
 *
 * ## 失败面
 *
 * 解码/编码失败一律**抛出**（中文人话＋原始报错细节），调用方保留原始录制供重试；
 * **绝不**把 webm 按原值当 WAV 上传——那会把服务端拒绝伪装成一次"成功入库"。
 */

import {
  VOICE_CLONE_RECORD_EMPTY,
  VOICE_CLONE_RECORD_WAV_MIME,
} from "./voiceConstants";

const WAV_HEADER_BYTES = 44;
const WAV_AUDIO_FORMAT_PCM = 1;
/** 输出固定单声道（见模块头「产物口径」）。 */
const WAV_CHANNELS_MONO = 1;
const WAV_BITS_PER_SAMPLE = 16;
const PCM16_BYTES_PER_SAMPLE = WAV_BITS_PER_SAMPLE / 8;
/** RIFF chunkSize 的定义是「文件长度 - 8」（RIFF/WAVE 规范）。 */
const RIFF_SIZE_MARGIN = 8;
const PCM16_NEGATIVE_SCALE = 0x8000;
const PCM16_POSITIVE_SCALE = 0x7fff;
/** Float32 [-1, 1] → Int16：负半轴到 -32768，正半轴到 32767。 */
const PCM16_CLAMP_MIN = -1;
const PCM16_CLAMP_MAX = 1;

export const WAV_DECODE_UNSUPPORTED_MESSAGE = "当前浏览器不支持音频解码（AudioContext）。";
export const WAV_DECODE_FAILED_MESSAGE = "录音数据无法解码，请重录后重试。";
const WAV_NO_CHANNELS_MESSAGE = "录音没有声道，无法转成 WAV。";
const WAV_NO_FRAMES_MESSAGE = "录音长度为 0，无法转成 WAV。";
const WAV_BAD_SAMPLE_RATE_MESSAGE = "录音采样率无效，无法转成 WAV。";

/** 编码器只需要 `AudioBuffer` 的这四格（测试可用普通对象注入）。 */
export interface AudioBufferLike {
  readonly numberOfChannels: number;
  readonly sampleRate: number;
  readonly length: number;
  getChannelData(channel: number): Float32Array;
}

function writeAscii(view: DataView, offset: number, text: string): void {
  for (let index = 0; index < text.length; index += 1) {
    view.setUint8(offset + index, text.charCodeAt(index));
  }
}

/**
 * 纯函数：`AudioBuffer`（或同形对象）→ 单声道 16-bit PCM WAV 的 `ArrayBuffer`。
 *
 * 纯的意思：不碰 DOM、不发网、不读时钟；同样的输入必得同样的字节（可直接用
 * `DataView` 逐格断言头部与采样）。
 */
export function encodeWavFromAudioBuffer(audioBuffer: AudioBufferLike): ArrayBuffer {
  const channelCount = Math.floor(audioBuffer.numberOfChannels);
  const frameCount = Math.floor(audioBuffer.length);
  const sampleRate = Math.floor(audioBuffer.sampleRate);
  if (!Number.isFinite(channelCount) || channelCount < 1) {
    throw new Error(WAV_NO_CHANNELS_MESSAGE);
  }
  if (!Number.isFinite(frameCount) || frameCount < 1) {
    throw new Error(WAV_NO_FRAMES_MESSAGE);
  }
  if (!Number.isFinite(sampleRate) || sampleRate < 1) {
    throw new Error(WAV_BAD_SAMPLE_RATE_MESSAGE);
  }

  const channels: Float32Array[] = [];
  for (let channel = 0; channel < channelCount; channel += 1) {
    channels.push(audioBuffer.getChannelData(channel));
  }

  const dataBytes = frameCount * PCM16_BYTES_PER_SAMPLE;
  const buffer = new ArrayBuffer(WAV_HEADER_BYTES + dataBytes);
  const view = new DataView(buffer);

  writeAscii(view, 0, "RIFF");
  view.setUint32(4, WAV_HEADER_BYTES - RIFF_SIZE_MARGIN + dataBytes, true);
  writeAscii(view, 8, "WAVE");
  writeAscii(view, 12, "fmt ");
  view.setUint32(16, 16, true); // fmt 子块长度（PCM 固定 16）
  view.setUint16(20, WAV_AUDIO_FORMAT_PCM, true);
  view.setUint16(22, WAV_CHANNELS_MONO, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * WAV_CHANNELS_MONO * PCM16_BYTES_PER_SAMPLE, true);
  view.setUint16(32, WAV_CHANNELS_MONO * PCM16_BYTES_PER_SAMPLE, true); // blockAlign
  view.setUint16(34, WAV_BITS_PER_SAMPLE, true);
  writeAscii(view, 36, "data");
  view.setUint32(40, dataBytes, true);

  for (let frame = 0; frame < frameCount; frame += 1) {
    let mixed = 0;
    for (const channel of channels) mixed += channel[frame] ?? 0;
    const sample = Math.max(
      PCM16_CLAMP_MIN,
      Math.min(PCM16_CLAMP_MAX, mixed / channelCount),
    );
    const pcm =
      sample < 0 ? sample * PCM16_NEGATIVE_SCALE : sample * PCM16_POSITIVE_SCALE;
    view.setInt16(
      WAV_HEADER_BYTES + frame * PCM16_BYTES_PER_SAMPLE,
      Math.round(pcm),
      true,
    );
  }

  return buffer;
}

type AudioContextConstructor = new () => AudioContext;

/** `window.AudioContext`；老 Safari 只有 `webkitAudioContext`。 */
function resolveAudioContextConstructor(): AudioContextConstructor | undefined {
  if (typeof window === "undefined") return undefined;
  const candidate = window as unknown as {
    AudioContext?: AudioContextConstructor;
    webkitAudioContext?: AudioContextConstructor;
  };
  return candidate.AudioContext ?? candidate.webkitAudioContext;
}

/**
 * 录制 Blob（webm/ogg/mp4 皆可）→ `audio/wav` Blob。
 *
 * Why 解码放在确认时而不是停止时：用户可能重录，没必要为丢弃的 take 付转码成本。
 * 失败时抛中文人话（详情附原始报错）；调用方**不得**退回上传原录制容器。
 */
export async function convertRecordingToWav(recording: Blob): Promise<Blob> {
  if (recording.size === 0) {
    throw new Error(VOICE_CLONE_RECORD_EMPTY);
  }
  const AudioContextConstructor = resolveAudioContextConstructor();
  if (AudioContextConstructor === undefined) {
    throw new Error(WAV_DECODE_UNSUPPORTED_MESSAGE);
  }
  const bytes = await recording.arrayBuffer();
  const context = new AudioContextConstructor();
  try {
    let decoded: AudioBuffer;
    try {
      decoded = await context.decodeAudioData(bytes);
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      throw new Error(`${WAV_DECODE_FAILED_MESSAGE}（${detail}）`);
    }
    return new Blob([encodeWavFromAudioBuffer(decoded)], {
      type: VOICE_CLONE_RECORD_WAV_MIME,
    });
  } finally {
    try {
      await context.close();
    } catch {
      // 关不掉解码上下文不影响已经产出的 WAV；这里不覆盖转码结果。
    }
  }
}
