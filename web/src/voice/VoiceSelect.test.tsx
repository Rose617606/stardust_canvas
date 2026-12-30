/** P-114：音频卡音色选择器（`VoiceSelect`）的行为契约。
 *
 * 钉的是**控件这一头**：搜索口径、默认项、自定义 voice ID 行、失败面与写回失败。
 * 生成体上的 `params.voice_id` 在 `MediaNode` 集成用例里钉（同一份选择器）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import {
  VoiceSelect,
  VOICE_LIST_ERROR_TESTID,
  VOICE_OPTION_CUSTOM_TESTID,
  VOICE_OPTION_DEFAULT_TESTID,
  VOICE_OPTION_TESTID,
  VOICE_SEARCH_TESTID,
  VOICE_SELECT_TESTID,
  VOICE_WRITE_ERROR_TESTID,
} from "./VoiceSelect";

const voiceApiMock = vi.hoisted(() => ({
  voices: [] as Array<{ voice_id: string; name: string }>,
  error: null as Error | null,
}));

vi.mock("./voiceApi", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./voiceApi")>();
  return {
    ...actual,
    createVoiceClient: () => ({
      listVoices: async () => {
        if (voiceApiMock.error !== null) throw voiceApiMock.error;
        return voiceApiMock.voices;
      },
      cloneVoice: async () => ({ voice_id: "" }),
      designVoice: async () => ({ voice_id: "", trial_audio_url: "" }),
      isolateVoice: async () => ({ ok: true, path: "" }),
    }),
  };
});

const VOICES = [
  { voice_id: "happy_1", name: "Happy Voice" },
  { voice_id: "audiobook_male_1", name: "沉稳男声" },
  { voice_id: "ttv_designed_1", name: "设计音色" },
];

afterEach(cleanup);

beforeEach(() => {
  voiceApiMock.voices = VOICES;
  voiceApiMock.error = null;
});

async function openSelect(): Promise<void> {
  fireEvent.click(screen.getByTestId(VOICE_SELECT_TESTID));
  await screen.findByTestId(VOICE_OPTION_DEFAULT_TESTID);
}

async function waitForCatalog(count = VOICES.length): Promise<void> {
  await waitFor(() =>
    expect(screen.getAllByTestId(VOICE_OPTION_TESTID)).toHaveLength(count),
  );
}

describe("VoiceSelect（P-114）", () => {
  it("搜索口径：trim + 小写，名称或 voice_id 包含即命中", async () => {
    render(<VoiceSelect nodeId="n1" value="" onSelect={vi.fn()} />);
    await openSelect();
    await waitForCatalog();

    fireEvent.change(screen.getByTestId(VOICE_SEARCH_TESTID), {
      target: { value: "  happy  " },
    });
    await waitFor(() =>
      expect(screen.getAllByTestId(VOICE_OPTION_TESTID)).toHaveLength(1),
    );
    expect(screen.getByTestId(VOICE_OPTION_TESTID).getAttribute("data-voice-id")).toBe(
      "happy_1",
    );

    fireEvent.change(screen.getByTestId(VOICE_SEARCH_TESTID), {
      target: { value: "  AUDIOBOOK  " },
    });
    await waitFor(() =>
      expect(screen.getAllByTestId(VOICE_OPTION_TESTID)).toHaveLength(1),
    );
    expect(screen.getByTestId(VOICE_OPTION_TESTID).getAttribute("data-voice-id")).toBe(
      "audiobook_male_1",
    );
  });

  it("默认项存在且可清空：点「服务端默认」⇒ onSelect('')", async () => {
    const onSelect = vi.fn();
    render(<VoiceSelect nodeId="n1" value="happy_1" onSelect={onSelect} />);
    await openSelect();

    expect(screen.getByTestId(VOICE_OPTION_DEFAULT_TESTID)).toBeInTheDocument();
    fireEvent.click(screen.getByTestId(VOICE_OPTION_DEFAULT_TESTID));

    expect(onSelect).toHaveBeenCalledWith("");
  });

  it("目录无精确匹配时出现自定义 voice ID 行，点击回传 trim 后的原值", async () => {
    const onSelect = vi.fn();
    render(<VoiceSelect nodeId="n1" value="" onSelect={onSelect} />);
    await openSelect();
    await waitForCatalog();

    fireEvent.change(screen.getByTestId(VOICE_SEARCH_TESTID), {
      target: { value: "  ttv_custom_9  " },
    });
    const custom = await screen.findByTestId(VOICE_OPTION_CUSTOM_TESTID);
    expect(custom.getAttribute("data-voice-id")).toBe("ttv_custom_9");
    fireEvent.click(custom);

    expect(onSelect).toHaveBeenCalledWith("ttv_custom_9");
  });

  it("清单失败 ⇒ role=alert 原话，默认项仍可用（不静默、不挡选择）", async () => {
    voiceApiMock.error = new Error("voices 502");
    render(<VoiceSelect nodeId="n1" value="" onSelect={vi.fn()} />);
    await openSelect();

    const alert = await screen.findByTestId(VOICE_LIST_ERROR_TESTID);
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toContain("voices 502");
    expect(screen.getByTestId(VOICE_OPTION_DEFAULT_TESTID)).toBeInTheDocument();
  });

  it("清单失败：连不上本地服务 ⇒ 中文人话（P-261）", async () => {
    voiceApiMock.error = new Error("Failed to fetch");
    render(<VoiceSelect nodeId="n1" value="" onSelect={vi.fn()} />);
    await openSelect();

    const alert = await screen.findByTestId(VOICE_LIST_ERROR_TESTID);
    expect(alert.textContent).toContain("连不上本地服务——确认它还在运行，然后重试。");
    expect(alert.textContent).not.toContain("Failed to fetch");
  });

  it("写回失败 ⇒ role=alert 亮出调用方原话", async () => {
    render(
      <VoiceSelect
        nodeId="n1"
        value=""
        onSelect={vi.fn()}
        writeError="节点已不在画布上"
      />,
    );
    const alert = screen.getByTestId(VOICE_WRITE_ERROR_TESTID);
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toBe("节点已不在画布上");
  });

  it("V-K4：当前值在清单第 3 条 ⇒ 提到首位且选中，其余两条保持原相对顺序", async () => {
    render(<VoiceSelect nodeId="n1" value="ttv_designed_1" onSelect={vi.fn()} />);
    await openSelect();
    await waitForCatalog();

    const options = screen.getAllByTestId(VOICE_OPTION_TESTID);
    expect(options[0].getAttribute("data-voice-id")).toBe("ttv_designed_1");
    expect(options[0].getAttribute("aria-selected")).toBe("true");
    expect(options.map((option) => option.getAttribute("data-voice-id"))).toEqual([
      "ttv_designed_1",
      "happy_1",
      "audiobook_male_1",
    ]);
  });

  it("V-K5：搜索框按 Escape ⇒ 弹层关闭、aria-expanded=false、焦点回触发钮", async () => {
    render(<VoiceSelect nodeId="n1" value="" onSelect={vi.fn()} />);
    await openSelect();
    await waitForCatalog();

    const trigger = screen.getByTestId(VOICE_SELECT_TESTID);
    fireEvent.keyDown(screen.getByTestId(VOICE_SEARCH_TESTID), { key: "Escape" });

    expect(screen.queryByTestId("media-node-voice-popover")).toBeNull();
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(trigger);
  });
});
