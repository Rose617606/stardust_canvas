import { test, expect } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { CANVAS_JSON, COMFY_BASE, bootWorkspace, doubleClickBlankSpot } from "./helpers/realKit";

/**
 * 哨兵 · C-18 文生视频（t2v）全链 —— 真机层（**吃卡**）。
 *
 * 验的是「**从画布点下去 → 网关 → 卡 → 出片 → 产物回画布**」这条链通不通，
 * **不判模型画得好不好**（那一步归人）。报告分两行：自动化判据（机器判）／真人体感（用户判）。
 *
 * ## 判据（行为级四条；`execution_cached` 只作诊断、不判红）
 *   ① 输入变 ⇒ 产物 md5 必变：本枪以**唯一提示词**（含时间戳）提出输入，md5 记为基线；
 *      与历史产物比较需第二枪（同参/异参各一），本件只钉"本次输入真进了请求体"。
 *   ② 输入与 seed 未变 ⇒ 产物 md5 应相同：**需第二枪**（另立 C-19），本件不覆盖。
 *   ③ 耗时量级：记录 点生成→产物节点 出现 的毫秒数；断言落在合理窗口（>30s 且 <10min）。
 *   ④ `prompt_id` 与产物名同源（路径目录＝history id）＋ `status_str=success` ＋ `completed=true`。
 *
 * ## 五腿物证
 *   产物 mp4（字节/md5/sha256/ffprobe）／内嵌可解析／产物节点 id／derivation 边／抽帧（人工看）。
 *   ★ `execution_cached` 写进 `证据-state.json` 作诊断，**不参与断言**。
 *   ★★ **2026-10-17 实测订正**：它在 **`status.messages`** 的
 *      `["execution_cached", {"nodes":[…]}]` 事件里，**不在** `prompt[3].extra_data`
 *      （那里恒 `undefined`）。取证按前者读。
 *      实证：同一工作区两枪产物 md5 **逐字同 `74c5e9c9…`**，第二枪 `execution_cached`
 *      列出 19 个节点（含 `sampler`／`save`／`load_mask`）⇒ **201 是真的，但产物是上一枪的**
 *      ——**"绿着未验"的标本**；本 spec 的绿只证 201＋序列化，不证链路重算。
 *
 * 覆盖面：单枪成功档（h3_t2v）；卡创建、提示词保存、生成口 201、产物回画布、云端 history 同源；
 *   **跨层五样**（2026-10-17 补，e1 派）：①产物 `assetId` 在 `<ws>/.stardust/index.sqlite` 有 active 行；
 *   ②该行 `path` 指向的文件真在盘上；③**提交后短轮询队列表**：本条任务**真被记过**
 *   （`tracked_seen=true`），且记的时候 status 属于 `{queued, running}`（未知 ⇒ 红）；
 *   ④跑完后队列里**没有这条任务的在途记录**（按记录 `id` 复核，不靠字段重匹配）；
 *   ⑤**对已有工作区跑 `run_reconcile` 两轮**：第二轮必须是稳态——无孤儿、无缺失、
 *   无重复，且 active 行指向的文件都在盘上。
 *   ★ ③的命中依据必须写进证据，**三档优先级**（e1 2026-10-17 拍）：
 *     ① `cardId` 精确（`replaceNodeId`/`placeholderId`）；
 *     ② `prompt` 精确（`request.prompt` 与本枪逐字相同）；
 *     ③ `workspaceDir` 兜底——**必须再有 `model`/`mediaType`/`source` 佐证，单独不成立**。
 *   ★★ **`cardId` 精确档在群组执行这条路径上结构上不可能命中**：队列记录的 `replaceNodeId`
 *      是**执行节点** id（`e6a67bdf…`），不是画布上的测试卡 id（`a5cafe54…`）。后来人看到
 *      "走 ②/③"**不要以为 ① 坏了**——它没坏，是这条路径不产生那个字段。
 *   ★ `prompt` 档只在**本测试**语境下唯一（提示词带时间戳）；生产里两条任务同 prompt 很常见，
 *      **不能据此认为生产能靠 prompt 认任务**。证据里只记 `prompt_matches`。
 * 不覆盖面：②同参 md5（需第二枪）；失败档；多窗；
 *   队列“写过完成行”（**队列表按契约只存 queued/running**，跑完记录即移除 ⇒ 本条只证
 *   “队列里没有这条任务的在途记录”，不证“写过完成行”）；日志（另件
 *   `canvas-request-trace.spec.ts`）。
 * ★ 跑这条时**必须**给测试进程 `E2E_QUEUE_ROOT`（＝网关的 `STARDUST_DATA_DIR`）。不给就红：
 *   不许拿 `~/StardustCanvas` 猜（那是真实队列，不是本测试的数据根）。
 * 依据：《记录-20-auto 对照表》v1；`CanvasView` 的 `handleCreateGenerationTask`；
 *   `generationTaskApi.ts`（`POST /api/canvas/generation-task` 201 → `{nodeId}`）；
 *   `cardGeneration.ts`（同步口 `/api/generate/video`）；`MediaNode.tsx` 的生成块。
 * 刀：**本件无刀**（首枪不设牙；真机出片链条；牙以"失败即红＋五腿缺一即红"为结构牙，
 *   后续补对照）。
 * ★ **2026-10-17 首枪（12:11–12:15）**：链路全通、产物已出（348,409 B／md5 becb4c23…／
 *   864×480／5.17 s／h264+aac；prompt_id 4dfb7cc9…；status success＋completed；派生边
 *   执行节点 fdb6c306…→产物 70fd841f…；耗时 ≈199.4 s）。**spec 在"派生边源"断言处误判而红**
 *   （原写 source=任务卡；实际 source=执行节点）——已按实测订正。证据＝E 盘
 *   `C18-sentinel/证据-state.json`（由盘面/history 补齐，**未重跑生成**）。
 * ★ **"画面不符"已查清：不成立（2026-10-17，e1 核账）**——本件**没有画面断言**（判据只有
 *   md5／耗时／`prompt_id`／status；见上「不判模型画得好不好」）；提交的 prompt 是**哨兵串**
 *   （`自动化哨兵·清晨灯塔 <时间戳>`，为证明"输入真进了请求"＋破缓存），"期望灯塔"是
 *   **人读提示词得出的印象**，不是断言。⇒ **不存在"需要一份能出预期画面的配置"这个需求**；
 *   原稿把印象当判据，已订正。
 * 环境口径：`网关 8821〔数据根=%TEMP%/2c-e2e/data-a11y；scratch=%TEMP%/2c-e2e/ws-a11y〕
 *   ／vite 5173／浏览器＝npx playwright test 每测自起独立实例`。
 */
test.setTimeout(12 * 60_000);

const SCRATCH_ROOT = path.dirname(CANVAS_JSON);
const EVIDENCE_DIR = "E:/H3云端卡备份/测试产物-20261017/C18-sentinel";
// ComfyUI 基址来自 realKit（E2E_COMFY_URL，默认 6006）——两棵树可各配一套。
/** ffprobe（本机 FFmpeg 8.0.1）；可用 `FFPROBE` 环境变量覆盖。 */
const FFPROBE = process.env.FFPROBE ?? "D:/software/FFmpeg/ffmpeg-8.0.1-essentials_build/bin/ffprobe.exe";
const FFMPEG = process.env.FFMPEG ?? "D:/software/FFmpeg/ffmpeg-8.0.1-essentials_build/bin/ffmpeg.exe";

/** 跑对账用的 Python：先看 `E2E_PYTHON`，再按两种常见 cwd 找 worktree 的 venv。 */
function resolvePython(): string | null {
  const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
  const candidates = [
    (process.env.E2E_PYTHON ?? "").trim(),
    path.resolve(process.cwd(), "..", ".venv", "Scripts", "python.exe"),
    path.resolve(repoRoot, ".venv", "Scripts", "python.exe"),
  ];
  return candidates.find((candidate) => candidate !== "" && fs.existsSync(candidate)) ?? null;
}

/** 对账脚本：对**已有工作区**跑两轮，第二轮必须已是稳态（孤儿/缺失都为 0）。 */
const RECONCILE_SCRIPT = [
  "import json, os, sys",
  "from collections import Counter",
  "from canvas.vault import Vault",
  "from canvas.vault_reconcile import load_ignore_patterns, run_reconcile",
  "workspace = sys.argv[1]",
  "vault = Vault(workspace)",
  "patterns = load_ignore_patterns(workspace)",
  "first = run_reconcile(workspace_dir=workspace, repo=vault, ignore_patterns=patterns)",
  "second = run_reconcile(workspace_dir=workspace, repo=vault, ignore_patterns=patterns)",
  "rows = list(vault.list_all())",
  "paths = Counter(str(row.get('path', '')) for row in rows)",
  "ids = Counter(str(row.get('id', '')) for row in rows)",
  "duplicates_by_path = sorted(p for p, count in paths.items() if count > 1)",
  "duplicates_by_id = sorted(i for i, count in ids.items() if count > 1)",
  "active_paths = [str(row.get('path', '')) for row in rows if row.get('status') == 'active']",
  "missing_files = [p for p in active_paths if p != '' and not os.path.exists(os.path.join(workspace, p))]",
  "print(json.dumps({",
  "  'first': first, 'second': second,",
  "  'duplicates_by_path': duplicates_by_path, 'duplicates_by_id': duplicates_by_id,",
  "  'active_count': len(active_paths), 'missing_files_count': len(missing_files),",
  "  'missing_files_sample': missing_files[:20],",
  "}))",
].join("\n");

interface CanvasNode {
  id?: string;
  type?: string;
  /** 后端写在**节点根**（`media_node.py` 的 `node["assetId"] = asset_id`），不在 `data` 里。 */
  assetId?: string;
  data?: Record<string, unknown>;
}

interface CanvasEdge {
  id?: string;
  source?: string;
  target?: string;
  type?: string;
  data?: Record<string, unknown>;
}

function readCanvasFile(): { nodes: CanvasNode[]; edges: CanvasEdge[] } {
  return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as {
    nodes: CanvasNode[];
    edges: CanvasEdge[];
  };
}

test("层2 · C-18 文生视频全链：画布点生成 → 云端出片 → 产物回画布", async ({ page }) => {
  fs.mkdirSync(EVIDENCE_DIR, { recursive: true });
  await bootWorkspace(page);

  const beforeDocument = readCanvasFile();
  const beforeIds = new Set(beforeDocument.nodes.map((node) => node.id));

  // ── 1) 双击空白 → 菜单「生成任务」→ 选 h3_t2v ──────────────────────────
  await doubleClickBlankSpot(page);
  const taskResponsePromise = page.waitForResponse(
    (response) =>
      response.url().includes("/api/canvas/generation-task") &&
      response.request().method() === "POST",
    { timeout: 20_000 },
  );
  await page.locator('[data-action-ui-id="canvas.menu-add-generation-task"]').click();
  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  await menu.getByText("h3_t2v").first().click();

  const taskResponse = await taskResponsePromise;
  expect(taskResponse.status()).toBe(201);
  const taskBody = (await taskResponse.json()) as { nodeId?: string };
  const cardId = taskBody.nodeId ?? "";
  expect(cardId).not.toBe("");

  const card = page.locator(`[data-testid="rf__node-${cardId}"]`);
  await expect(card).toBeVisible({ timeout: 20_000 });

  // ── 2) 填提示词（唯一输入，含时间戳）→ 保存 ─────────────────────────────
  const prompt = `自动化哨兵·清晨灯塔 ${Date.now()}`;
  const promptInput = card.locator('[data-action-ui-id="popover.prompt-input"]');
  await expect(promptInput).toBeVisible({ timeout: 20_000 });
  await promptInput.fill(prompt);
  await card.locator('[data-testid="media-node-prompt-save"]').click();
  await page.waitForTimeout(800);

  // ── 3) 点生成 → 抓 /api/generate/video 的 201 与请求体（输入真进了请求）──
  const generateResponsePromise = page.waitForResponse(
    (response) =>
      response.url().includes("/api/generate/video") && response.request().method() === "POST",
    { timeout: 30_000 },
  );
  const submitAt = Date.now();
  await card.locator('[data-testid="media-node-generate"]').click();
  const generateResponse = await generateResponsePromise;
  expect(generateResponse.status()).toBe(201);
  const generateRequestBody = generateResponse.request().postData() ?? "";
  expect(generateRequestBody).toContain(prompt);

  // ── 3b) 队列在途跟踪（2026-10-17 e1 派：tracked_seen 三段）──────────────
  // ★ 为什么要**提交后立刻**短轮询：队列表的记录跑完即移除；等产物出现再看，只能
  //   看到"已清空"，证不了"它曾经在过"。三段的次序是：先证它被记过 → 再证记的时候
  //   status 合法 → 最后证跑完后没有在途残留。
  // ★ 匹配依据三级（e1 2026-10-17 拍）：① `cardId` 精确；② `prompt` 精确；
  //   ③ `workspaceDir` 兜底——必须再有 `model`/`mediaType`/`source` 佐证，**单独不成立**。
  //   证据里分开写，兜底不许写成精确。
  const queueRoot = (process.env.E2E_QUEUE_ROOT ?? "").trim();
  expect(
    queueRoot,
    "E2E_QUEUE_ROOT 未设置：无法确定网关实际写的队列根（拒绝拿 ~/StardustCanvas 猜）",
  ).not.toBe("");
  const queuePath = path.join(queueRoot, ".stardust", "generation-queue.json");
  const normalizeDir = (value: string): string =>
    value.replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  const readQueueRecords = (): Array<Record<string, unknown>> => {
    const parsed = JSON.parse(fs.readFileSync(queuePath, "utf8")) as {
      schemaVersion?: unknown;
      records?: unknown;
    };
    if (parsed.schemaVersion !== 1 || !Array.isArray(parsed.records)) {
      throw new Error(
        `队列文件形状不对：schemaVersion=${String(parsed.schemaVersion)}，` +
          `records 是数组=${String(Array.isArray(parsed.records))}`,
      );
    }
    return parsed.records as Array<Record<string, unknown>>;
  };
  const trackedDeadline = Date.now() + 30_000;
  let trackedRecord: Record<string, unknown> | null = null;
  let trackedBasis: "cardId" | "prompt" | "workspaceDir" | null = null;
  let trackedAt: string | null = null;
  let queueFileSeen = false;
  while (Date.now() < trackedDeadline && trackedRecord === null) {
    if (fs.existsSync(queuePath)) {
      queueFileSeen = true;
      const records = readQueueRecords();
      // ① cardId 精确（群组执行路径上结构上不可能命中，见头注）。
      const exact = records.find(
        (record) => record.replaceNodeId === cardId || record.placeholderId === cardId,
      );
      if (exact !== undefined) {
        trackedRecord = exact;
        trackedBasis = "cardId";
        trackedAt = new Date().toISOString();
        break;
      }
      // ② prompt 精确（只在测试语境下唯一，见头注）。
      const promptMatch = records.find((record) => {
        const request = record.request;
        return (
          request !== null &&
          typeof request === "object" &&
          (request as Record<string, unknown>).prompt === prompt
        );
      });
      if (promptMatch !== undefined) {
        trackedRecord = promptMatch;
        trackedBasis = "prompt";
        trackedAt = new Date().toISOString();
        break;
      }
      // ③ workspaceDir 兜底：必须再有 model/mediaType/source 佐证，单独不成立。
      const expectedWorkspace = normalizeDir(SCRATCH_ROOT);
      const fallback = records.find((record) => {
        if (normalizeDir(String(record.workspaceDir ?? "")) !== expectedWorkspace) return false;
        const status = String(record.status);
        return (
          (status === "queued" || status === "running") &&
          String(record.model) === "h3_t2v" &&
          String(record.mediaType) === "video" &&
          String(record.source) === "canvas_group"
        );
      });
      if (fallback !== undefined) {
        trackedRecord = fallback;
        trackedBasis = "workspaceDir";
        trackedAt = new Date().toISOString();
        break;
      }
    }
    await page.waitForTimeout(250);
  }
  const trackedSeen = trackedRecord !== null;
  const trackedStatus = trackedRecord === null ? null : String(trackedRecord.status);
  const trackedRecordId =
    trackedRecord !== null && typeof trackedRecord.id === "string" ? trackedRecord.id : "";
  const trackedRequest = trackedRecord?.request;
  const trackedPromptMatches =
    trackedRequest !== null &&
    typeof trackedRequest === "object" &&
    (trackedRequest as Record<string, unknown>).prompt === prompt;
  // ★ 兜底档的佐证单独留一格：证明它不是"只靠 workspaceDir"命中的。
  const trackedCorroboration =
    trackedRecord === null || trackedBasis !== "workspaceDir"
      ? null
      : {
          model: trackedRecord.model ?? null,
          mediaType: trackedRecord.mediaType ?? null,
          source: trackedRecord.source ?? null,
          workspaceDir: trackedRecord.workspaceDir ?? null,
        };
  // ★ 先把读数落盘**再断言**：若 30s 没命中（或后面哪一段红），这个文件仍在，
  //   报告不必靠回忆复述"当时 basis 是哪一档"。
  fs.writeFileSync(
    path.join(EVIDENCE_DIR, "证据-tracked.json"),
    JSON.stringify(
      {
        at: new Date().toISOString(),
        card_id: cardId,
        prompt,
        queue_path: queuePath,
        queue_root_source: "E2E_QUEUE_ROOT",
        queue_file_seen: queueFileSeen,
        tracked_seen: trackedSeen,
        tracked_basis: trackedBasis,
        tracked_at: trackedAt,
        tracked_status: trackedStatus,
        tracked_record_id: trackedRecordId,
        tracked_prompt_matches: trackedPromptMatches,
        tracked_corroboration: trackedCorroboration,
        tracked_record: trackedRecord,
      },
      null,
      2,
    ),
  );
  // ① 它真的被账本记过（没记过 ⇒ ②③ 无从谈起，当场红）。
  expect(
    trackedSeen,
    `提交后 30s 内队列里没有引用本条任务的记录（queue=${queuePath}，` +
      `file_seen=${String(queueFileSeen)}）`,
  ).toBe(true);
  expect(trackedRecordId, "命中的队列记录没有 id（形状不合契约）").not.toBe("");
  // ② 记的时候 status 必须是契约里的两个在途字面量（未知 ⇒ 红，不许"未知也绿"）。
  expect(
    ["queued", "running"],
    `命中的队列记录 status=${String(trackedStatus)}（契约只允许 queued/running）`,
  ).toContain(trackedStatus ?? "");

  // ── 4) 轮询盘上：产物节点（新节点且 data.path 为 .mp4）──────────────────
  let product: CanvasNode | null = null;
  const deadline = Date.now() + 8 * 60_000;
  while (Date.now() < deadline) {
    const current = readCanvasFile();
    const candidate = current.nodes.find(
      (node) =>
        !beforeIds.has(node.id) &&
        typeof node.data?.path === "string" &&
        (node.data.path as string).endsWith(".mp4"),
    );
    if (candidate !== undefined) {
      product = candidate;
      break;
    }
    await page.waitForTimeout(5_000);
  }
  expect(product).not.toBeNull();
  const productId = product?.id ?? "";
  const productPath = (product?.data?.path as string) ?? "";
  const productAppearedAt = Date.now();

  // ── 5) 五腿物证 ────────────────────────────────────────────────────────
  const finalDocument = readCanvasFile();
  const derivationEdge = finalDocument.edges.find(
    (edge) => edge.target === productId && edge.type === "derivation",
  );
  expect(derivationEdge).toBeDefined();
  // ★ 2026-10-17 首枪实测订正：派生边的源是**执行节点**（提交时新建、`backend: "comfyui"`），
  //   **不是用户点的任务卡**；本枪盘面上任务卡→执行节点之间**没有边**。
  //   判据改钉"源节点与卡片同源 prompt"，不再拿 cardId 直接比。
  const executionNode = finalDocument.nodes.find((node) => node.id === derivationEdge?.source);
  expect(executionNode).toBeDefined();
  expect(executionNode?.data?.backend).toBe("comfyui");
  expect(executionNode?.data?.prompt).toBe(prompt);
  const taskCardNode = finalDocument.nodes.find((node) => node.id === cardId);
  expect(taskCardNode?.data?.prompt).toBe(prompt);

  const artifactAbsolutePath = path.join(SCRATCH_ROOT, productPath);
  expect(fs.existsSync(artifactAbsolutePath)).toBe(true);
  const artifactBytes = fs.readFileSync(artifactAbsolutePath);
  expect(artifactBytes.length).toBeGreaterThan(100_000);
  const md5 = crypto.createHash("md5").update(artifactBytes).digest("hex");
  const sha256 = crypto.createHash("sha256").update(artifactBytes).digest("hex");

  const ffprobeRaw = execFileSync(
    FFPROBE,
    ["-v", "error", "-show_entries", "stream=codec_name,width,height,duration:format=duration,format_name", "-of", "json", artifactAbsolutePath],
    { encoding: "utf8" },
  );
  const probe = JSON.parse(ffprobeRaw) as {
    streams?: Array<{ codec_name?: string; width?: number; height?: number; duration?: string }>;
    format?: { duration?: string; format_name?: string };
  };
  const videoStream = probe.streams?.find((stream) => (stream.width ?? 0) > 0 && (stream.height ?? 0) > 0);
  expect(videoStream).toBeDefined();
  expect(Number(probe.format?.duration ?? 0)).toBeGreaterThan(2);

  // ④ prompt_id 与产物名同源：`output_files/comfyui/<prompt_id>/<…>/<file>.mp4`
  const segments = productPath.split("/");
  const promptId = segments[2] ?? "";
  expect(promptId).not.toBe("");
  const historyResponse = await fetch(`${COMFY_BASE}/history/${promptId}`);
  expect(historyResponse.ok).toBe(true);
  const history = (await historyResponse.json()) as Record<string, {
    prompt?: unknown;
    status?: { status_str?: string; completed?: boolean; messages?: unknown };
  }>;
  const historyEntry = history[promptId];
  expect(historyEntry).toBeDefined();
  expect(historyEntry?.status?.status_str).toBe("success");
  expect(historyEntry?.status?.completed).toBe(true);

  // execution_cached：**只作诊断**（不判红）。
  // ★ 2026-10-17 实测订正：它**不在** `prompt[3].extra_data`（实测恒 undefined），
  //   而在 `status.messages` 的 `["execution_cached", {"nodes":[…]}]` 事件里。
  const statusMessages = Array.isArray(historyEntry?.status?.messages)
    ? (historyEntry?.status?.messages as unknown[])
    : [];
  const cachedEvent = statusMessages.find(
    (entry) => Array.isArray(entry) && entry[0] === "execution_cached",
  ) as [string, { nodes?: unknown }] | undefined;
  const executionCached = Array.isArray(cachedEvent?.[1]?.nodes)
    ? (cachedEvent?.[1]?.nodes as unknown[])
    : null;

  // ── 6) 抽一帧给人工看（自动化不判"好不好看"）────────────────────────────
  const framePath = path.join(EVIDENCE_DIR, "产物-首帧.jpg");
  execFileSync(FFMPEG, ["-y", "-i", artifactAbsolutePath, "-frames:v", "1", "-q:v", "2", framePath], {
    stdio: "ignore",
  });
  expect(fs.statSync(framePath).size).toBeGreaterThan(0);

  // ── 7) 跨层三样（只读；三个断言分开，红了能看出是哪一段）──────────────
  const assetId = product?.assetId ?? "";
  expect(assetId, "产物节点没有 assetId，无法核对资产行").not.toBe("");
  const assetDbPath = path.join(SCRATCH_ROOT, ".stardust", "index.sqlite");
  expect(fs.existsSync(assetDbPath), `资产库不在：${assetDbPath}`).toBe(true);

  // ★ WAL 库 + `readOnly:true` 在 -shm 不可用/网关没起时可能**连接失败**——那是环境问题，
  //   不是“资产行不存在”。先 readOnly；连接失败才退普通连接（**仍只跑 SELECT**），
  //   并把 fallback 记进证据，绝不把连接失败伪装成“行不存在”。
  const assetQueryScript = [
    "const {DatabaseSync}=require('node:sqlite');",
    "const db=new DatabaseSync(process.argv[1]%OPTS%);",
    "const row=db.prepare('SELECT id,path,status,size FROM assets WHERE id = ?').get(process.argv[2]);",
    "process.stdout.write(JSON.stringify(row ?? null));",
  ].join("");
  const runAssetQuery = (opts: string): string =>
    execFileSync(process.execPath, ["-e", assetQueryScript.replace("%OPTS%", opts), assetDbPath, assetId], {
      encoding: "utf8",
    });
  let assetDbFallback = false;
  let assetRow: { id?: string; path?: string; status?: string; size?: number } | null;
  try {
    assetRow = JSON.parse(runAssetQuery(",{readOnly:true}")) as typeof assetRow;
  } catch (readOnlyError) {
    try {
      assetRow = JSON.parse(runAssetQuery("")) as typeof assetRow;
      assetDbFallback = true;
    } catch (plainError) {
      throw new Error(
        `资产库连接失败（readOnly 与普通连接都失败，不是“行不存在”）：` +
          `readOnly=${String(readOnlyError)}；plain=${String(plainError)}`,
      );
    }
  }

  // ① 资产行在（按 assetId；只验这条链新产生的那一行）
  expect(assetRow, `资产库里没有 assetId=${assetId} 的行`).not.toBeNull();
  expect(assetRow?.status, "资产行不是 active").toBe("active");
  // ② 无孤儿：行里的 path 真在盘上
  expect(typeof assetRow?.path, "资产行没有 path").toBe("string");
  const assetFileExists = fs.existsSync(path.join(SCRATCH_ROOT, assetRow?.path ?? ""));
  expect(
    assetFileExists,
    `资产行指向的文件不存在：${assetRow?.path ?? ""}`,
  ).toBe(true);

  // ③ 队列结清。★ 队列表按契约只存 `queued`/`running`（`generation_ledger.py` 的
  //   `QUEUE_FILE_STATUSES`）；跑完记录即移除 ⇒ “结清”＝队列里**没有这条任务的记录**。
  //   ★ 路径不猜：必须由跑测的人给 `E2E_QUEUE_ROOT`（＝网关的 `STARDUST_DATA_DIR`）。
  //   路径与读数已在 3b 段解析/校验过，这里只复核文件仍在。
  expect(
    fs.existsSync(queuePath),
    `队列文件不存在：${queuePath}（网关可能没写这个根，或路径配错）`,
  ).toBe(true);
  const parsedQueue = JSON.parse(fs.readFileSync(queuePath, "utf8")) as {
    schemaVersion?: unknown;
    records?: unknown;
  };
  // ★ 空队列也必须是**合法**的空队列：文件不在/解析失败/结构不对都不能当“结清”混过去。
  expect(parsedQueue.schemaVersion, "队列文件 schemaVersion 不是 1").toBe(1);
  expect(Array.isArray(parsedQueue.records), "队列文件 records 不是数组").toBe(true);
  const queueRecords = parsedQueue.records as Array<Record<string, unknown>>;
  const taskIds = new Set([cardId, productId, executionNode?.id ?? ""].filter((id) => id !== ""));
  const relatedQueueRecords = queueRecords.filter((record) => {
    const ids: string[] = [];
    for (const key of ["placeholderId", "replaceNodeId"]) {
      const value = record[key];
      if (typeof value === "string") ids.push(value);
    }
    const target = record.canvasTarget;
    if (target !== null && typeof target === "object") {
      const targetNodeId = (target as Record<string, unknown>).nodeId;
      if (typeof targetNodeId === "string") ids.push(targetNodeId);
    }
    return ids.some((id) => taskIds.has(id));
  });
  // 相关记录只允许契约里的两个在途 status；出现未知 status ⇒ 红（不许“未知也绿”）。
  const QUEUE_FILE_STATUSES = new Set(["queued", "running"]);
  for (const record of relatedQueueRecords) {
    expect(
      QUEUE_FILE_STATUSES.has(String(record.status)),
      `队列里这条任务出现未登记的 status：${String(record.status)}（契约只允许 queued/running）`,
    ).toBe(true);
  }
  const stillQueued = relatedQueueRecords.filter(
    (record) => record.status === "running" || record.status === "queued",
  );
  expect(
    stillQueued,
    `队列里仍有这条任务的在途记录：${JSON.stringify(stillQueued)}`,
  ).toEqual([]);
  // ④ 用**3b 命中的记录 id** 复核：跑完后它必须不在。比按字段重匹配更硬——
  //   兜底（workspaceDir）命中的那条也覆盖得到。
  const trackedStillPresent =
    trackedRecordId !== "" && queueRecords.some((record) => record.id === trackedRecordId);
  expect(
    trackedStillPresent,
    `跑完后队列里仍留着 3b 命中的那条记录（id=${trackedRecordId}，basis=${String(trackedBasis)}）`,
  ).toBe(false);

  // ── 7b) 库与盘一致性核对（run_reconcile，2026-10-17 e1 派）─────────────
  // ★ "跑完没留孤儿" ≠ "有人核过"。对**已有工作区**跑两轮：第一轮允许把本轮
  //   新产物入册/清理，第二轮必须已是稳态（再跑一遍不动任何东西）。
  // ★ 不另起一条贵链路：挂在 C-18 后面，复用它的工作区与已出的片。
  const python = resolvePython();
  expect(python, "找不到 .venv 的 python.exe（可用 E2E_PYTHON 覆盖）").not.toBeNull();
  const pythonExe = python as string;
  const minimaxRoot = path.resolve(path.dirname(pythonExe), "..", "..");
  const reconcileRaw = execFileSync(pythonExe, ["-c", RECONCILE_SCRIPT, SCRATCH_ROOT], {
    cwd: minimaxRoot,
    encoding: "utf8",
    env: { ...process.env, PYTHONPATH: path.join(minimaxRoot, "src") },
    timeout: 120_000,
  });
  const reconcile = JSON.parse(reconcileRaw) as {
    first: Record<string, unknown>;
    second: Record<string, unknown>;
    duplicates_by_path: string[];
    duplicates_by_id: string[];
    active_count: number;
    missing_files_count: number;
    missing_files_sample: string[];
  };
  const secondOrphans = Number(reconcile.second.orphan_initial ?? -1);
  const secondMissing = Number(reconcile.second.missing_initial ?? -1);
  const secondMarkedMissing = Number(reconcile.second.marked_missing ?? -1);
  const secondEnrolled = Number(reconcile.second.enrolled ?? -1);
  const secondEvicted = Number(reconcile.second.evicted ?? -1);
  expect(
    reconcile.first.status,
    `第一轮对账没跑完：${JSON.stringify(reconcile.first)}`,
  ).toBe("completed");
  expect(
    reconcile.second.status,
    `第二轮对账没跑完：${JSON.stringify(reconcile.second)}`,
  ).toBe("completed");
  expect(reconcile.active_count, "工作区里没有 active 资产行——核对对象不存在").toBeGreaterThan(0);
  expect(secondOrphans, "对账稳态仍有孤儿（盘上有、库里无）").toBe(0);
  expect(secondMissing, "对账稳态仍有资产行指向不存在的文件").toBe(0);
  expect(secondMarkedMissing, "对账稳态仍在把 active 行标成 missing").toBe(0);
  expect(secondEnrolled, "对账稳态仍在入册新文件（第一轮没收干净）").toBe(0);
  expect(secondEvicted, "对账稳态仍在驱逐行（第一轮没收干净）").toBe(0);
  expect(reconcile.duplicates_by_path, "资产库里有重复 path").toEqual([]);
  expect(reconcile.duplicates_by_id, "资产库里有重复 id").toEqual([]);
  expect(
    reconcile.missing_files_count,
    `active 资产行指向的文件不存在（样例）：${JSON.stringify(reconcile.missing_files_sample)}`,
  ).toBe(0);

  // ── 8) 归档：证据-state.json 与产物同落（s03 缺过的格都补上）─────────────
  const state = {
    at: new Date().toISOString(),
    prompt,
    card_id: cardId,
    product_node_id: productId,
    product_path_relative: productPath,
    product_path_absolute: artifactAbsolutePath,
    artifact: { bytes: artifactBytes.length, md5, sha256, ffprobe: probe },
    derivation_edge: derivationEdge,
    prompt_id: promptId,
    execution_cached: executionCached,
    status_str: historyEntry?.status?.status_str ?? null,
    completed: historyEntry?.status?.completed ?? null,
    generate_request_body: generateRequestBody,
    timing: {
      submit_to_product_appeared_ms: productAppearedAt - submitAt,
    },
    cross_layer: {
      asset_id: assetId,
      asset_row: assetRow,
      asset_db_fallback_plain: assetDbFallback,
      asset_file_exists: assetFileExists,
      queue_path: queuePath,
      queue_root_source: "E2E_QUEUE_ROOT",
      queue_schema_version: parsedQueue.schemaVersion,
      queue_records_count: queueRecords.length,
      related_queue_records: relatedQueueRecords.length,
      still_queued_records: stillQueued.length,
      // ★ tracked_seen 三段：命中依据单独一格——`cardId`=精确，`workspaceDir`=兜底。
      queue_tracked_seen: trackedSeen,
      queue_tracked_basis: trackedBasis,
      queue_tracked_at: trackedAt,
      queue_tracked_status: trackedStatus,
      queue_tracked_record_id: trackedRecordId,
      queue_tracked_prompt_matches: trackedPromptMatches,
      queue_tracked_corroboration: trackedCorroboration,
      queue_tracked_still_present_at_end: trackedStillPresent,
      queue_tracked_record:
        trackedRecord === null
          ? null
          : {
              id: trackedRecord.id ?? null,
              model: trackedRecord.model ?? null,
              status: trackedRecord.status ?? null,
              replaceNodeId: trackedRecord.replaceNodeId ?? null,
              placeholderId: trackedRecord.placeholderId ?? null,
              workspaceDir: trackedRecord.workspaceDir ?? null,
              enqueuedAt: trackedRecord.enqueuedAt ?? null,
            },
    },
    reconcile: {
      first: reconcile.first,
      second: reconcile.second,
      duplicates_by_path: reconcile.duplicates_by_path,
      duplicates_by_id: reconcile.duplicates_by_id,
      active_count: reconcile.active_count,
      missing_files_count: reconcile.missing_files_count,
      missing_files_sample: reconcile.missing_files_sample,
    },
  };
  fs.writeFileSync(path.join(EVIDENCE_DIR, "证据-state.json"), JSON.stringify(state, null, 2));

  // ③ 耗时量级（单枪窗口；H3 首跑约 3~5 分钟，给 10 分钟上界）。
  expect(state.timing.submit_to_product_appeared_ms).toBeGreaterThan(30_000);
  expect(state.timing.submit_to_product_appeared_ms).toBeLessThan(10 * 60_000);
});
