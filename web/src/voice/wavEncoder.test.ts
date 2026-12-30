/** 录音转 WAV（P-36c）—— 纯编码器逐字节钉死；解码口用假 AudioContext 注入。
 *
 * 期望值出处：RIFF/WAVE PCM 规范（44 字节头、chunkSize=文件长-8、fmt 16、
 * audioFormat=1、blockAlign=声道数×2、16-bit 小端样本）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { VOICE_CLONE_RECORD_EMPTY } from "./voiceConstants";
import {
  WAV_DECODE_FAILED_MESSAGE,
  WAV_DECODE_UNSUPPORTED_MESSAGE,
  convertRecordingToWav,
  encodeWavFromAudioBuffer,
  type AudioBufferLike,
} from "./wavEncoder";

afterEach(() => {
  vi.unstubAllGlobals();
});

function fakeAudioBuffer(channels: readonly Float32Array[], sampleRate: number): AudioBufferLike {
  return {
    numberOfChannels: channels.length,
    sampleRate,
    length: channels[0]?.length ?? 0,
    getChannelData: (index: number) => channels[index] ?? new Float32Array(0),
  };
}

function ascii(buffer: ArrayBuffer, offset: number, length: number): string {
  return String.fromCharCode(...new Uint8Array(buffer, offset, length));
}

describe("encodeWavFromAudioBuffer：RIFF/WAVE 头与 16-bit PCM", () => {
  it("单声道：44 字节头逐格正确，样本按 16-bit 小端点量化", () => {
    const buffer = encodeWavFromAudioBuffer(
      fakeAudioBuffer([Float32Array.from([0, 0.5, -0.5, 1])], 8000),
    );
    const view = new DataView(buffer);

    expect(buffer.byteLength).toBe(44 + 4 * 2);
    expect(ascii(buffer, 0, 4)).toBe("RIFF");
    expect(view.getUint32(4, true)).toBe(44); // chunkSize = 文件长 - 8
    expect(ascii(buffer, 8, 4)).toBe("WAVE");
    expect(ascii(buffer, 12, 4)).toBe("fmt ");
    expect(view.getUint32(16, true)).toBe(16); // fmt 子块长度
    expect(view.getUint16(20, true)).toBe(1); // PCM
    expect(view.getUint16(22, true)).toBe(1); // 单声道
    expect(view.getUint32(24, true)).toBe(8000); // 原采样率
    expect(view.getUint32(28, true)).toBe(8000 * 1 * 2); // byteRate
    expect(view.getUint16(32, true)).toBe(2); // blockAlign
    expect(view.getUint16(34, true)).toBe(16); // bitsPerSample
    expect(ascii(buffer, 36, 4)).toBe("data");
    expect(view.getUint32(40, true)).toBe(4 * 2); // dataSize

    expect(view.getInt16(44, true)).toBe(0);
    expect(view.getInt16(46, true)).toBe(16384); // 0.5 × 32767 = 16383.5 → round
    expect(view.getInt16(48, true)).toBe(-16384); // -0.5 × 32768
    expect(view.getInt16(50, true)).toBe(32767); // 正向满幅
  });

  it("多声道按算术平均下混成单声道（声道数/字节率与数据一致）", () => {
    const buffer = encodeWavFromAudioBuffer(
      fakeAudioBuffer(
        [Float32Array.from([1, -1]), Float32Array.from([-1, 1])],
        16000,
      ),
    );
    const view = new DataView(buffer);
    expect(buffer.byteLength).toBe(44 + 2 * 2);
    expect(view.getUint16(22, true)).toBe(1);
    expect(view.getUint32(24, true)).toBe(16000);
    expect(view.getUint32(28, true)).toBe(16000 * 2);
    expect(view.getUint32(40, true)).toBe(4);
    expect(view.getInt16(44, true)).toBe(0);
    expect(view.getInt16(46, true)).toBe(0);
  });

  it("越界样本夹到 [-1, 1]（不把 Int16 写溢出）", () => {
    const view = new DataView(
      encodeWavFromAudioBuffer(fakeAudioBuffer([Float32Array.from([2, -2])], 8000)),
    );
    expect(view.getInt16(44, true)).toBe(32767);
    expect(view.getInt16(46, true)).toBe(-32768);
  });

  it("坏输入拒绝：无声道 / 零长度 / 坏采样率", () => {
    expect(() => encodeWavFromAudioBuffer(fakeAudioBuffer([], 8000))).toThrow(/没有声道/);
    expect(() =>
      encodeWavFromAudioBuffer(fakeAudioBuffer([new Float32Array(0)], 8000)),
    ).toThrow(/长度为 0/);
    expect(() =>
      encodeWavFromAudioBuffer(fakeAudioBuffer([Float32Array.from([0])], 0)),
    ).toThrow(/采样率无效/);
  });
});

describe("convertRecordingToWav：解码 → WAV Blob（失败不产出 webm）", () => {
  it("成功：decodeAudioData 的结果编成 audio/wav（RIFF 开头）", async () => {
    const decoded = fakeAudioBuffer([Float32Array.from([0, 0.25])], 8000);
    class StubAudioContext {
      decodeAudioData(): Promise<AudioBuffer> {
        return Promise.resolve(decoded as unknown as AudioBuffer);
      }
      close(): Promise<void> {
        return Promise.resolve();
      }
    }
    vi.stubGlobal("AudioContext", StubAudioContext);

    const wav = await convertRecordingToWav(new Blob(["webm-bytes"], { type: "audio/webm" }));
    expect(wav.type).toBe("audio/wav");
    const bytes = await wav.arrayBuffer();
    expect(bytes.byteLength).toBe(44 + 2 * 2);
    expect(ascii(bytes, 0, 4)).toBe("RIFF");
  });

  it("解码失败：中文人话＋原话细节（不返回任何 Blob）", async () => {
    class FailingAudioContext {
      decodeAudioData(): Promise<AudioBuffer> {
        return Promise.reject(new Error("bad container"));
      }
      close(): Promise<void> {
        return Promise.resolve();
      }
    }
    vi.stubGlobal("AudioContext", FailingAudioContext);

    await expect(
      convertRecordingToWav(new Blob(["webm-bytes"], { type: "audio/webm" })),
    ).rejects.toThrow(new RegExp(`${WAV_DECODE_FAILED_MESSAGE}.*bad container`));
  });

  it("浏览器没有 AudioContext：中文人话拒绝（不退回原容器）", async () => {
    vi.stubGlobal("AudioContext", undefined);
    await expect(
      convertRecordingToWav(new Blob(["webm-bytes"], { type: "audio/webm" })),
    ).rejects.toThrow(WAV_DECODE_UNSUPPORTED_MESSAGE);
  });

  it("空录制：直接拒绝（不产出 44 字节的空 WAV 冒充成功）", async () => {
    await expect(convertRecordingToWav(new Blob([]))).rejects.toThrow(VOICE_CLONE_RECORD_EMPTY);
  });
});
