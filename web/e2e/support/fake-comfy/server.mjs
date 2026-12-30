/**
 * 最小假 ComfyUI（真 HTTP；e2e 外部边界替身）。
 *
 * 只实现生成链走到的那几个端点：`/prompt`、`/history/<id>`、`/view`、
 * `/system_stats`、`/object_info`、`/queue`、`/upload/image`、`/interrupt`。
 * 成功档回 **`.mp4`** 的 `images` 组（引擎的 `_flatten_outputs` 按扩展名认视频）；
 * 提交体里含 `FAKE_COMFY_FAIL_MARKER`（缺省 `2C_P284_FAIL`）时回 `status_str=error`。
 *
 * 用法与边界见同目录 `README.md`。零依赖（只用 Node 内置模块）。
 */
import http from "node:http";

const PORT = Number.parseInt(process.env.FAKE_COMFY_PORT ?? "8870", 10);
const FAIL_MARKER = process.env.FAKE_COMFY_FAIL_MARKER ?? "2C_P284_FAIL";
const HISTORY_DELAY_MS = 400;
const PROPOSALS = new Map();
let counter = 0;

function json(res, status, body) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    "content-type": "application/json",
    "content-length": Buffer.byteLength(payload),
  });
  res.end(payload);
}

function bytes(res, status, body, contentType) {
  res.writeHead(status, {
    "content-type": contentType,
    "content-length": body.length,
  });
  res.end(body);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => resolve(Buffer.concat(chunks)));
    req.on("error", reject);
  });
}

function handlePrompt(raw) {
  let text = raw.toString("utf8");
  let prompt = null;
  try {
    const body = JSON.parse(text);
    prompt = body.prompt ?? null;
    // 只在提交体上判失败标记；解析不了就按原串判。
    text = JSON.stringify(prompt);
  } catch {
    // keep raw text
  }
  counter += 1;
  const promptId = `fake-${counter}`;
  PROPOSALS.set(promptId, {
    started: Date.now(),
    fail: text.includes(FAIL_MARKER),
  });
  console.log(`[fake-comfy] prompt ${promptId} submitted${text.includes(FAIL_MARKER) ? " (fail marker)" : ""}`);
  return { prompt_id: promptId, number: counter, node_errors: {} };
}

function handleHistory(promptId) {
  const proposal = PROPOSALS.get(promptId);
  if (proposal === undefined) return {};
  if (Date.now() - proposal.started < HISTORY_DELAY_MS) return {};
  if (proposal.fail) {
    return {
      [promptId]: {
        status: {
          completed: false,
          status_str: "error",
          messages: [["execution_error", { exception_message: "fake-comfy failure marker matched" }]],
        },
        outputs: {},
      },
    };
  }
  const filename = `${promptId}_00000_.mp4`;
  return {
    [promptId]: {
      status: { completed: true, status_str: "success", messages: [] },
      outputs: { "2": { images: [{ filename, subfolder: "", type: "output" }] } },
    },
  };
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", `http://127.0.0.1:${PORT}`);
  const path = url.pathname;

  if (req.method === "POST" && path === "/prompt") {
    const raw = await readBody(req);
    json(res, 200, handlePrompt(raw));
    return;
  }
  if (req.method === "POST" && path === "/upload/image") {
    await readBody(req);
    json(res, 200, { name: "upload.png", subfolder: "", type: "input" });
    return;
  }
  if (req.method === "POST" && path === "/interrupt") {
    json(res, 200, {});
    return;
  }

  if (req.method === "GET" && path === "/system_stats") {
    json(res, 200, {
      system: { os: "nt", comfyui_version: "0.34.0-fake", python_version: "3.12-fake" },
      devices: [{ name: "fake-gpu", type: "cuda", vram_total: 0, vram_free: 0 }],
    });
    return;
  }
  if (req.method === "GET" && path === "/object_info") {
    json(res, 200, {});
    return;
  }
  if (req.method === "GET" && path === "/queue") {
    json(res, 200, { queue_running: [], queue_pending: [] });
    return;
  }
  if (req.method === "GET" && path.startsWith("/history/")) {
    json(res, 200, handleHistory(path.slice("/history/".length)));
    return;
  }
  if (req.method === "GET" && path === "/view") {
    const filename = url.searchParams.get("filename") ?? "out.mp4";
    // 非空字节即可：材料化只落盘、不探测编码。
    bytes(res, 200, Buffer.from(`FAKE-MP4 ${filename}`, "utf8"), "video/mp4");
    return;
  }

  json(res, 404, { error: { message: `unknown ${req.method} ${path}` } });
});

server.on("error", (error) => {
  console.error(`[fake-comfy] listen failed on 127.0.0.1:${PORT}: ${error.message}`);
  process.exitCode = 1;
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(
    `[fake-comfy] listening on http://127.0.0.1:${PORT} (fail marker: ${FAIL_MARKER})`,
  );
});
