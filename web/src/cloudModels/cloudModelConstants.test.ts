/** 云端模型配置的纯规则：模型列表解析与两条取值域闸。
 *
 * 这些函数是「外部输入先校验」的那一格：原生 select / textarea 给的都是字符串，
 * 进凭据桥之前必须收敛成白名单值或去重后的列表。
 */

import { describe, expect, it } from "vitest";

import {
  ASSISTANT_PROTOCOL_VALUES,
  MINIMAX_ASR_TRACK_OPTIONS,
  MINIMAX_TTS_TRACK_OPTIONS,
  isAssistantProtocol,
  isMinimaxTrackValue,
  parseModelIds,
} from "./cloudModelConstants";

describe("parseModelIds", () => {
  it("逗号（中英文）与换行都切；去空白、去重、保序", () => {
    expect(parseModelIds(" model-b,model-a\nmodel-b，model-c ")).toEqual([
      "model-b",
      "model-a",
      "model-c",
    ]);
  });

  it("空串／只有分隔符 ⇒ 空列表（不发假模型）", () => {
    expect(parseModelIds("")).toEqual([]);
    expect(parseModelIds(" , \n ， ")).toEqual([]);
  });
});

describe("取值域闸", () => {
  it("协议只认白名单两档", () => {
    expect(ASSISTANT_PROTOCOL_VALUES).toEqual(["openai-compatible", "anthropic"]);
    expect(isAssistantProtocol("anthropic")).toBe(true);
    expect(isAssistantProtocol("openai-compatible")).toBe(true);
    expect(isAssistantProtocol("evil-protocol")).toBe(false);
    expect(isAssistantProtocol("")).toBe(false);
  });

  it("云轨按各自名单校验（ASR 没有 cloud_worker，TTS 有）", () => {
    expect(isMinimaxTrackValue(MINIMAX_ASR_TRACK_OPTIONS, "platform")).toBe(true);
    expect(isMinimaxTrackValue(MINIMAX_ASR_TRACK_OPTIONS, "cloud_worker")).toBe(false);
    expect(isMinimaxTrackValue(MINIMAX_TTS_TRACK_OPTIONS, "cloud_worker")).toBe(true);
    expect(isMinimaxTrackValue(MINIMAX_TTS_TRACK_OPTIONS, "platform")).toBe(false);
  });
});
