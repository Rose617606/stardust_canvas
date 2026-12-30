/** 卡头改名（2026-10-30 用户令）——共用件行为 ＋ 五类卡接线。
 *
 * 用户原话：「文本 表格 图片 视频 音频卡片都可以自定义命名 重命名 这样 agent 对话框中
 * 就可以对上号了」。钉的契约：
 *
 * 1. 共用件（`NodeTitleRename`）：双击→输入；Enter/失焦保存；Esc 取消；空值回落默认名；
 *    写 `data.name`；写失败/没接通道时 `role="alert"` 出声；双击不冒到画布。
 * 2. 五类卡都真的把共用件装在卡头上：媒体三类（图片/视频/音频）＋ 文本 ＋ 表格。
 * 3. 聊天同步：改名后 `readCanvasChatNode` 与 `toCanvasNodeAttachments` 读到的 name
 *    就是新名（这两处都只读 `data.name`，见 `chat/canvasChatContext.ts`）。
 *
 * 表格另外钉一格：卡头优先 `data.name`，没改过才用建表时后端写的 `data.title`——
 * 改名不覆盖后端 title（两个键各管各的，聊天只认 name）。
 */

import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { useCallback, useEffect, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const readContent = vi.fn<(path: string) => Promise<string>>();
const writeContent = vi.fn<
  (request: { path: string; content: string }) => Promise<{ ok: true; path: string }>
>();
vi.mock("../files/filesApi", () => ({
  createFilesClient: () => ({ readContent, writeContent }),
}));

import {
  NODE_TITLE_RENAME_ERROR_TESTID,
  NODE_TITLE_RENAME_INPUT_TESTID,
  NodeTitleRename,
} from "./NodeTitleRename";
import { MediaNode } from "./MediaNode";
import { TextNode } from "./TextNode";
import { TableNode } from "./TableNode";
import { NodeDataWriteProvider, type UpdateNodeDataFn } from "../canvas/nodeDataWrite";
import { TextContentClientProvider, type TextContentClient } from "../editor/textContentApi";
import { readCanvasChatNode, toCanvasNodeAttachments } from "../chat/canvasChatContext";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

/** 卡头标题元素（每个渲染里应该只有一枚）。 */
function headerTitle(): HTMLElement {
  const element = document.querySelector("[data-node-header-title]");
  if (element === null) throw new Error("没找到卡头标题");
  return element as HTMLElement;
}

// ── 共用件：交互契约 ─────────────────────────────────────────────

interface HarnessState {
  dataName: string;
  updateCalls: Array<{ nodeId: string; patch: Record<string, unknown> }>;
}

/** 假卡：与真卡同一条接线（`title` 已按类型回落，写入口走 provider）。 */
function SharedHarness({
  initialName,
  fallbackTitle,
  acceptWrites = true,
  onState,
  withProvider = true,
}: {
  initialName: string;
  fallbackTitle: string;
  acceptWrites?: boolean;
  onState?: (state: HarnessState) => void;
  withProvider?: boolean;
}) {
  const [dataName, setDataName] = useState(initialName);
  const updateCalls: HarnessState["updateCalls"] = [];
  const update = useCallback<UpdateNodeDataFn>(
    (nodeId, patch) => {
      updateCalls.push({ nodeId, patch });
      if (!acceptWrites) return false;
      if (typeof patch.name === "string") setDataName(patch.name);
      return true;
    },
    [acceptWrites, updateCalls],
  );
  useEffect(() => {
    onState?.({ dataName, updateCalls });
  }, [dataName, onState, updateCalls]);
  const title = dataName.trim() === "" ? fallbackTitle : dataName;
  const card = <NodeTitleRename nodeId="n1" title={title} fallbackTitle={fallbackTitle} />;
  return withProvider ? <NodeDataWriteProvider value={update}>{card}</NodeDataWriteProvider> : card;
}

describe("NodeTitleRename：双击→输入→保存/取消", () => {
  it("双击标题出输入框（带当前名）；Enter 保存新名，卡面立刻变", () => {
    const latest: { current: HarnessState | null } = { current: null };
    render(
      <SharedHarness initialName="旧名" fallbackTitle="默认名" onState={(s) => (latest.current = s)} />,
    );
    fireEvent.doubleClick(headerTitle());
    const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID) as HTMLInputElement;
    expect(input.value).toBe("旧名");
    fireEvent.change(input, { target: { value: "新名" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(headerTitle().textContent).toBe("新名");
    expect(screen.queryByTestId(NODE_TITLE_RENAME_INPUT_TESTID)).toBeNull();
    expect(latest.current?.dataName).toBe("新名");
  });

  it("失焦保存（不按 Enter 也算数）", () => {
    render(<SharedHarness initialName="旧名" fallbackTitle="默认名" />);
    fireEvent.doubleClick(headerTitle());
    const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
    fireEvent.change(input, { target: { value: "点了别处" } });
    fireEvent.blur(input);
    expect(headerTitle().textContent).toBe("点了别处");
  });

  it("Esc 取消：一个字都不写，原标题回来", () => {
    const latest: { current: HarnessState | null } = { current: null };
    render(
      <SharedHarness initialName="旧名" fallbackTitle="默认名" onState={(s) => (latest.current = s)} />,
    );
    fireEvent.doubleClick(headerTitle());
    const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
    fireEvent.change(input, { target: { value: "不要这个" } });
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByTestId(NODE_TITLE_RENAME_INPUT_TESTID)).toBeNull();
    expect(headerTitle().textContent).toBe("旧名");
    expect(latest.current?.updateCalls).toHaveLength(0);
  });

  it("空值（只含空白）⇒ 写空串，显示回落到该类型的默认名", () => {
    const latest: { current: HarnessState | null } = { current: null };
    render(
      <SharedHarness initialName="旧名" fallbackTitle="默认名" onState={(s) => (latest.current = s)} />,
    );
    fireEvent.doubleClick(headerTitle());
    const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.blur(input);
    expect(headerTitle().textContent).toBe("默认名");
    expect(latest.current?.dataName).toBe("");
  });

  it("写失败 ⇒ role=alert 出声（不装存上了）", () => {
    render(
      <SharedHarness initialName="旧名" fallbackTitle="默认名" acceptWrites={false} />,
    );
    fireEvent.doubleClick(headerTitle());
    const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
    fireEvent.change(input, { target: { value: "新名" } });
    fireEvent.keyDown(input, { key: "Enter" });
    const alert = screen.getByTestId(NODE_TITLE_RENAME_ERROR_TESTID);
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toContain("名字没保存");
    expect(headerTitle().textContent).toBe("旧名");
  });

  it("没接上写入口（无 provider）⇒ 同样出声，不假装改上了", () => {
    render(
      <SharedHarness
        initialName="旧名"
        fallbackTitle="默认名"
        withProvider={false}
      />,
    );
    fireEvent.doubleClick(headerTitle());
    const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
    fireEvent.change(input, { target: { value: "新名" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByTestId(NODE_TITLE_RENAME_ERROR_TESTID).textContent).toContain(
      "没有接上改名通道",
    );
  });

  it("双击标题不冒到画布（父级的双击处理器不被触发）", () => {
    const parentDoubleClick = vi.fn();
    render(
      <div onDoubleClick={parentDoubleClick}>
        <SharedHarness initialName="旧名" fallbackTitle="默认名" />
      </div>,
    );
    fireEvent.doubleClick(headerTitle());
    expect(parentDoubleClick).not.toHaveBeenCalled();
  });
});

// ── 媒体三类（图片/视频/音频）────────────────────────────────────

function mediaNodeProps(type: string, data: Record<string, unknown>): NodeProps<CanvasFlowNode> {
  return {
    id: "r1",
    type,
    data,
    selected: false,
    position: { x: 0, y: 0 },
    positions: { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function StatefulMediaCard({
  type,
  initialData,
  onData,
}: {
  type: string;
  initialData: Record<string, unknown>;
  onData: (data: Record<string, unknown>) => void;
}) {
  const [data, setData] = useState(initialData);
  const update = useCallback<UpdateNodeDataFn>((_nodeId, patch) => {
    setData((previous) => ({ ...previous, ...patch }));
    return true;
  }, []);
  useEffect(() => {
    onData(data);
  }, [data, onData]);
  return (
    <ReactFlowProvider>
      <NodeDataWriteProvider value={update}>
        <MediaNode {...mediaNodeProps(type, data)} />
      </NodeDataWriteProvider>
    </ReactFlowProvider>
  );
}

const MEDIA_MEDIA_PATHS: Record<string, string> = {
  image: "media/a.png",
  video: "media/a.mp4",
  audio: "media/a.mp3",
};

describe.each(["image", "video", "audio"])("媒体卡（%s）", (type) => {
  it("双击改名 ⇒ 卡头变；聊天引用与发帧体的 name 同步变", async () => {
    let latest: Record<string, unknown> = {};
    render(
      <StatefulMediaCard
        type={type}
        initialData={{ name: "旧片", path: MEDIA_MEDIA_PATHS[type] }}
        onData={(data) => (latest = data)}
      />,
    );
    fireEvent.doubleClick(headerTitle());
    const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
    fireEvent.change(input, { target: { value: "新片" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(headerTitle().textContent).toBe("新片"));
    expect(latest.name).toBe("新片");
    const chatNode = readCanvasChatNode({ id: "r1", type, data: latest });
    expect(chatNode.name).toBe("新片");
    expect(toCanvasNodeAttachments([chatNode])[0]?.name).toBe("新片");
  });
});

it("媒体卡清空名字 ⇒ 卡头回落到该类型默认名（图片/视频/音频）", () => {
  render(
    <StatefulMediaCard
      type="video"
      initialData={{ name: "旧片", path: "media/a.mp4" }}
      onData={() => {}}
    />,
  );
  fireEvent.doubleClick(headerTitle());
  const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
  fireEvent.change(input, { target: { value: "" } });
  fireEvent.blur(input);
  expect(headerTitle().textContent).toBe("视频");
});

// ── 文本卡 ────────────────────────────────────────────────────

function fakeTextClient(content = "正文"): TextContentClient {
  return {
    loadTextContent: vi.fn(async () => content),
    saveTextContent: vi.fn(async () => {}),
  };
}

it("文本卡：双击标题改名 ⇒ data.name 换成新名、卡头同步", async () => {
  let latest: Record<string, unknown> = { name: "旧文本", path: "text/a.md" };
  function StatefulTextCard() {
    const [data, setData] = useState<Record<string, unknown>>({
      name: "旧文本",
      path: "text/a.md",
    });
    const update = useCallback<UpdateNodeDataFn>((_nodeId, patch) => {
      setData((previous) => ({ ...previous, ...patch }));
      return true;
    }, []);
    useEffect(() => {
      latest = data;
    }, [data]);
    return (
      <ReactFlowProvider>
        <TextContentClientProvider value={fakeTextClient()}>
          <NodeDataWriteProvider value={update}>
            <TextNode
              {...({
                id: "r1",
                type: "text",
                data,
                selected: false,
                position: { x: 0, y: 0 },
                positions: { workflow: { x: 0, y: 0 } },
              } as unknown as NodeProps<CanvasFlowNode>)}
            />
          </NodeDataWriteProvider>
        </TextContentClientProvider>
      </ReactFlowProvider>
    );
  }
  render(<StatefulTextCard />);
  await act(async () => {
    await Promise.resolve();
  });
  expect(headerTitle().textContent).toBe("旧文本");
  fireEvent.doubleClick(headerTitle());
  const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
  fireEvent.change(input, { target: { value: "改名后的文本" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(headerTitle().textContent).toBe("改名后的文本"));
  expect(latest.name).toBe("改名后的文本");
});

// ── 表格卡 ────────────────────────────────────────────────────

const EMPTY_DOC = JSON.stringify({
  version: 1,
  columns: [{ id: "c1", title: "文本", type: "text", visible: true }],
  rows: [],
});

it("表格卡：卡头优先 data.name；改名只写 name，不覆盖后端 title", async () => {
  readContent.mockResolvedValue(EMPTY_DOC);
  writeContent.mockResolvedValue({ ok: true, path: ".stardust/tables/a.htable" });
  let latest: Record<string, unknown> = {};
  function StatefulTableCard() {
    const [data, setData] = useState<Record<string, unknown>>({
      tablePath: ".stardust/tables/a.htable",
      title: "后端表名",
    });
    const update = useCallback<UpdateNodeDataFn>((_nodeId, patch) => {
      setData((previous) => ({ ...previous, ...patch }));
      return true;
    }, []);
    useEffect(() => {
      latest = data;
    }, [data]);
    return (
      <ReactFlowProvider>
        <NodeDataWriteProvider value={update}>
          <TableNode
            {...({
              id: "r1",
              data,
              selected: false,
              position: { x: 0, y: 0 },
            } as unknown as NodeProps<CanvasFlowNode>)}
          />
        </NodeDataWriteProvider>
      </ReactFlowProvider>
    );
  }
  render(<StatefulTableCard />);
  await act(async () => {
    await Promise.resolve();
  });
  expect(headerTitle().textContent).toBe("后端表名");
  fireEvent.doubleClick(headerTitle());
  const input = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
  fireEvent.change(input, { target: { value: "我的表" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(headerTitle().textContent).toBe("我的表"));
  expect(latest.name).toBe("我的表");
  expect(latest.title).toBe("后端表名");
  // 清空 ⇒ 回到后端 title（不是「未命名表格」：那一格只在没有 title 时兜底）。
  fireEvent.doubleClick(headerTitle());
  const again = screen.getByTestId(NODE_TITLE_RENAME_INPUT_TESTID);
  fireEvent.change(again, { target: { value: "" } });
  fireEvent.blur(again);
  await waitFor(() => expect(headerTitle().textContent).toBe("后端表名"));
});
