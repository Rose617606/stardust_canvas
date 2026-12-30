/**
 * 批次 13 控件 e2e 的**共享画布夹具**（测试专用，不进产品）。
 *
 * 只做三件事，全部走真网关 HTTP；供 `canvas-run-gate.spec.ts` 与
 * `canvas-doc-merge.spec.ts` 复用，避免两份夹具各写一套、迟早漂：
 *
 * 1. `ensureBaselineCanvas`：把隔离工作区整成**恰好两张文本卡**（名字固定、位置固定）；
 *    残留的组/媒体卡/旧文本卡经 `deletionIntent` 一次清掉。
 * 2. `appendTextNodeViaFullSave`：走真 `POST /api/canvas`（整份保存）追加第三张卡。
 *    Why 不用 `POST /api/canvas/text-node`：后者会广播 `canvas_updated`，本单要测的是
 *    **复连重对齐**两发 GET 的竞争，不能被广播提前触发。
 * 3. `ensureImageAsset`：按固定名入册一张真 PNG（`POST /api/upload` → vault），
 *    供 own-card 用例在媒体屏按资产行点名选中；重复跑按 `GET /api/assets` 命中复用。
 *
 * ★ 只写隔离根：调用方必须先把 `canvasJson` 落在 `E2E_ISOLATION_ROOT` 下（spec 的
 *   `beforeAll` 守这一格），本文件不替调用方猜数据根。
 */
import { expect, type APIRequestContext } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

/** 画布节点：只声明夹具读写要用到的键，其余原样透传。 */
export interface CanvasNodeRecord {
  id?: string;
  type?: string;
  positions?: { workflow?: { x?: number; y?: number } };
  parentId?: string;
  data?: { name?: string; path?: string; [key: string]: unknown };
  [key: string]: unknown;
}

/** 画布文件：`edges` 只读 id（删除举证要用）。 */
export interface CanvasDocRecord {
  version?: number;
  mode?: string;
  nodes: CanvasNodeRecord[];
  edges: Array<{ id?: unknown; [key: string]: unknown }>;
  [key: string]: unknown;
}

export interface BaselineNode {
  id: string;
  name: string;
}

export interface BaselineOptions {
  gatewayBase: string;
  canvasJson: string;
  /** 两张基线文本卡的文件名（＝`data.name`／`data.path`）。 */
  names: readonly [string, string];
  /** 两卡落点（workflow 坐标）；缺省取同一排。 */
  positions?: readonly [{ x: number; y: number }, { x: number; y: number }];
}

const DEFAULT_POSITIONS: readonly [{ x: number; y: number }, { x: number; y: number }] = [
  { x: 180, y: 160 },
  { x: 560, y: 160 },
];

/** 画布整份保存；返回原始 Response（调用方断 `ok` 与状态）。 */
export async function postFullCanvas(
  gatewayBase: string,
  doc: CanvasDocRecord,
  version: string,
  deletionIntent?: {
    version: number;
    operationId: string;
    removedNodeIds: string[];
    removedEdgeIds: string[];
  },
): Promise<Response> {
  const body: Record<string, unknown> = { ...doc };
  if (deletionIntent !== undefined) body.deletionIntent = deletionIntent;
  return fetch(`${gatewayBase}/api/canvas`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-stardust-canvas-base-version": version,
    },
    body: JSON.stringify(body),
  });
}

/** 读盘上那份 `canvas.json`（测试侧直读；只用于隔离根夹具）。 */
export function readDiskCanvas(canvasJson: string): CanvasDocRecord {
  return JSON.parse(fs.readFileSync(canvasJson, "utf8")) as CanvasDocRecord;
}

/** `GET /api/canvas` ＋ 版本凭证头。 */
export async function fetchCanvasWithVersion(
  gatewayBase: string,
): Promise<{ doc: CanvasDocRecord; version: string }> {
  const response = await fetch(`${gatewayBase}/api/canvas`);
  expect(response.status, "GET /api/canvas 应 200").toBe(200);
  const version = response.headers.get("x-stardust-canvas-version") ?? "";
  expect(version, "GET /api/canvas 缺版本凭证头").not.toBe("");
  return { doc: (await response.json()) as CanvasDocRecord, version };
}

/** 节点 workflow 坐标（读盘）；节点不在或坐标不完整回 null。 */
export function readNodePosition(
  canvasJson: string,
  nodeId: string,
): { x: number; y: number } | null {
  const node = readDiskCanvas(canvasJson).nodes.find((candidate) => candidate.id === nodeId);
  const workflow = node?.positions?.workflow;
  if (
    workflow === undefined ||
    typeof workflow.x !== "number" ||
    typeof workflow.y !== "number"
  ) {
    return null;
  }
  return { x: workflow.x, y: workflow.y };
}

function findTextNode(doc: CanvasDocRecord, name: string): CanvasNodeRecord | null {
  for (const node of doc.nodes) {
    if (node.type !== "text") continue;
    if (node.data?.name === name) return node;
  }
  return null;
}

/**
 * 把隔离工作区整成「恰好两张基线文本卡」。
 *
 * 步骤（全部真 HTTP）：
 * 1. 缺哪张就用 `POST /api/canvas/text-node` 建哪张（建卡路由会写 `.md` 与资产行）；
 * 2. 重读画布，按名字收两张；
 * 3. 整份保存＝只留这两张、边清空；其余节点 id 全部进 `deletionIntent`。
 *
 * 返回本次两张卡的 id（顺序与 `names` 一致）。
 */
export async function ensureBaselineCanvas(options: BaselineOptions): Promise<BaselineNode[]> {
  const { gatewayBase, canvasJson, names } = options;
  const positions = options.positions ?? DEFAULT_POSITIONS;
  let current = await fetchCanvasWithVersion(gatewayBase);

  for (let index = 0; index < names.length; index += 1) {
    const name = names[index];
    if (findTextNode(current.doc, name) !== null) continue;
    const response = await fetch(`${gatewayBase}/api/canvas/text-node`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      // `content` 是后端必填的非空串（空串在传输层就 400）。
      body: JSON.stringify({ content: "b13 baseline", name, position: positions[index] }),
    });
    if (response.status !== 201) {
      throw new Error(`seed text-node ${name} failed: ${response.status} ${await response.text()}`);
    }
    current = await fetchCanvasWithVersion(gatewayBase);
  }

  const kept: CanvasNodeRecord[] = [];
  for (let index = 0; index < names.length; index += 1) {
    const name = names[index];
    const node = findTextNode(current.doc, name);
    if (node === null || typeof node.id !== "string") {
      throw new Error(`seed baseline 缺文本卡 ${name}（工作区 ${canvasJson}）`);
    }
    // ★ F5（2c 真栈评审）：保留的卡可能还挂着上一例的 `parentId`（指向即将删除的组）
    // ⇒ 整份保存被判 `CANVAS_INVALID_SAVE_REJECTED`，串行第二例起必红。
    // 复位时摘掉组关系键，并把落点归一到基线坐标（子卡坐标可能是相对父组的）。
    const {
      parentId: _parentId,
      extent: _extent,
      expandParent: _expandParent,
      ...standalone
    } = node;
    void _parentId;
    void _extent;
    void _expandParent;
    kept.push({
      ...standalone,
      positions: {
        ...(standalone.positions ?? {}),
        workflow: { x: positions[index].x, y: positions[index].y },
      },
    });
  }
  const keptIds = new Set(kept.map((node) => node.id));
  const removedNodeIds = current.doc.nodes
    .map((node) => (typeof node.id === "string" ? node.id : ""))
    .filter((id) => id !== "" && !keptIds.has(id));
  const removedEdgeIds = (current.doc.edges ?? [])
    .map((edge) => (typeof edge.id === "string" ? edge.id : ""))
    .filter((id) => id !== "");

  const next: CanvasDocRecord = {
    ...current.doc,
    version: 1,
    mode: typeof current.doc.mode === "string" ? current.doc.mode : "workflow",
    nodes: kept,
    edges: [],
  };
  const save = await postFullCanvas(gatewayBase, next, current.version, {
    version: 1,
    operationId: crypto.randomUUID(),
    removedNodeIds,
    removedEdgeIds,
  });
  if (!save.ok) {
    throw new Error(`seed baseline save failed: ${save.status} ${await save.text()}`);
  }
  return kept.map((node) => ({ id: node.id as string, name: String(node.data?.name) }));
}

/**
 * 走**整份保存**追加一张文本卡（不广播 —— 见模块头 Why 第 2 条）。
 *
 * 先写 `.md`（卡面读正文用），再整份保存。节点已存在时直接返回（可重复调用）。
 */
export async function appendTextNodeViaFullSave(
  options: { gatewayBase: string; canvasJson: string },
  node: { id: string; name: string; position: { x: number; y: number } },
): Promise<void> {
  const { gatewayBase, canvasJson } = options;
  const markdownPath = path.join(path.dirname(canvasJson), node.name);
  fs.writeFileSync(markdownPath, "b13 doc-merge fixture\n", "utf8");

  const current = await fetchCanvasWithVersion(gatewayBase);
  if (current.doc.nodes.some((candidate) => candidate.id === node.id)) return;
  const next: CanvasDocRecord = {
    ...current.doc,
    nodes: [
      ...current.doc.nodes,
      {
        id: node.id,
        type: "text",
        positions: { workflow: { ...node.position } },
        size: { width: 260, height: 120 },
        data: { name: node.name, path: node.name },
      },
    ],
  };
  const save = await postFullCanvas(gatewayBase, next, current.version);
  if (!save.ok) {
    throw new Error(`append text node save failed: ${save.status} ${await save.text()}`);
  }
}

/**
 * 按固定名入册一张 PNG（真 `POST /api/upload` → vault），返回资产 id。
 *
 * 重复跑复用：先 `GET /api/assets`，命中同名（path/name 的 basename）就不重传；
 * `_write_file_exclusive` 会在同名已存在时加后缀，重复上传会让媒体屏多出几行。
 */
export async function ensureImageAsset(
  request: APIRequestContext,
  gatewayBase: string,
  fileName: string,
  pngBase64: string,
): Promise<string> {
  const listed = await request.get(`${gatewayBase}/api/assets`);
  expect(listed.status(), "GET /api/assets 应 200").toBe(200);
  const body = (await listed.json()) as {
    assets?: Array<{ id?: string; path?: string; name?: string }>;
  };
  const existing = body.assets?.find((asset) => {
    const candidate = asset.path ?? asset.name ?? "";
    return candidate.split(/[\\/]/).pop() === fileName;
  });
  if (typeof existing?.id === "string" && existing.id !== "") return existing.id;

  const upload = await request.post(`${gatewayBase}/api/upload`, {
    multipart: {
      file: {
        name: fileName,
        mimeType: "image/png",
        buffer: Buffer.from(pngBase64, "base64"),
      },
    },
  });
  expect(upload.status(), `POST /api/upload（${fileName}）应 201`).toBe(201);
  const receipt = (await upload.json()) as { id?: string };
  expect(receipt.id, "upload 回体缺 assetId").toBeTruthy();
  return receipt.id as string;
}
