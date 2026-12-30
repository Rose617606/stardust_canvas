/** `errorCopy` 的单测 —— 期望值出处：兜底句（订正 2026-10-14：原写 `G:` 指网关、grep 零命中——该句在渲染端同文）；后端码表 `workflow_run.py:107-117` 的 `INVALID_REQUEST_CODE` 一族；
 * 引擎标记前缀 `src/engines/comfyui_engine.py` 的 `ERROR_CODE_UNSUPPORTED_BACKEND_PREFIX`。自建几条的文案在本文件里逐字钉住（改文案会红，逼人来看报告）。
 */

import { describe, expect, it } from "vitest";
import {
  BACKEND_MISMATCH_COPY,
  BACKEND_NO_REASON_COPY,
  ENGINE_OFFLINE_COPY,
  OFFLINE_FAILURE_COPY,
  RECORD_FAILED_COPY,
  SUBMIT_FAILED_COPY,
  TECHNICAL_FAILURE_COPY,
  WORKFLOW_AUDIO_SLOT_COPY,
  WORKFLOW_GONE_COPY,
  WORKFLOW_IMAGE_SLOT_COPY,
  WORKFLOW_UNUSABLE_COPY,
  WORKFLOW_VIDEO_SLOT_COPY,
  UNRECOGNIZED_FAILURE_COPY,
  FILES_SCAN_FAILED_COPY,
  filesFailureCopyWithDetail,
  failureCopyWithDetail,
  failureReasonCopy,
  failureReasonFromError,
  groupFailureReasonCopy,
  GROUP_FAILURE_AGGREGATE_PREFIX_PATTERN,
  looksLikeEngineeringText,
  plainFailureCopy,
} from "./errorCopy";

describe("plainFailureCopy", () => {
  it("兜底句＝`canvas.errors.technical` 原句", () => {
    expect(TECHNICAL_FAILURE_COPY).toBe("生成服务异常，请重试；如果仍失败，请反馈问题。");
  });

  it("status 0（根本没到服务端）→ 离线那句，不冒充 HTTP", () => {
    expect(plainFailureCopy({ status: 0, message: "execute group failed: Failed to fetch" })).toBe(
      OFFLINE_FAILURE_COPY,
    );
  });

  it("★ 引擎不匹配：标记在 message 里（HTTP 层已被归成 500 INTERNAL_ERROR，按 code 判会漏）", () => {
    expect(
      plainFailureCopy({
        status: 500,
        code: "INTERNAL_ERROR",
        message: "unsupported-backend:minimax 本引擎只跑 'comfyui' 后端，这张载荷要的是 'minimax'——不许猜",
      }),
    ).toBe(BACKEND_MISMATCH_COPY);
  });

  it("按码查表：WORKFLOW_UNUSABLE / SUBMIT_FAILED / 两条 RECORD_* 各回自己的话", () => {
    expect(plainFailureCopy({ status: 400, code: "WORKFLOW_UNUSABLE", message: "x" })).toBe(
      WORKFLOW_GONE_COPY,
    );
    expect(plainFailureCopy({ status: 502, code: "SUBMIT_FAILED", message: "x" })).toBe(
      SUBMIT_FAILED_COPY,
    );
    expect(plainFailureCopy({ status: 503, code: "RECORD_PREFLIGHT_FAILED", message: "x" })).toBe(
      RECORD_FAILED_COPY,
    );
    expect(plainFailureCopy({ status: 503, code: "RECORD_PERSIST_FAILED", message: "x" })).toBe(
      RECORD_FAILED_COPY,
    );
  });

  it("P-487 防御：NODE_EXECUTING 按码翻中文（单张收口后后端闸仍在）", () => {
    expect(
      failureReasonCopy({
        code: "NODE_EXECUTING",
        message: "Node card-7 is already executing (executionId=exec-1).",
      }),
    ).toBe("这张卡正在生成中，不能同时生成两次——等当前这次结束后再试。");
  });

  it("没登记过的码 / 没有码：一律回兜底句（**不回后端原话**）", () => {
    expect(plainFailureCopy({ status: 400, code: "INVALID_REQUEST", message: "Group node not found: g1" })).toBe(
      TECHNICAL_FAILURE_COPY,
    );
    expect(plainFailureCopy({ message: "sync boom" })).toBe(TECHNICAL_FAILURE_COPY);
    expect(plainFailureCopy({})).toBe(TECHNICAL_FAILURE_COPY);
  });

  it("永远回一句非空的人话（调用方不再自己拼后端原话）", () => {
    for (const source of [
      { status: 0 },
      { status: 500, code: "INTERNAL_ERROR", message: "x" },
      { status: 200 },
      {},
    ]) {
      expect(plainFailureCopy(source).length).toBeGreaterThan(0);
    }
  });
});

// P-261：失败卡的原因翻译（与 `plainFailureCopy` 口径相反——未知原因必须保留原话）。
// 现场原话 `workflow-unusable: no image_paths slot` 来自 2026-10-27 P-275 返工实测；
// 旧回体的组跑状态口会把它包成 `1 node(s) failed: card-7 (...)`（P-275 起后端改发
// 中文聚合句，这些旧壳用例保留作兼容层的牙）。
describe("failureReasonCopy（P-261：已知原因说人话，未知原因保留原话）", () => {
  it("★ 现场原话 `workflow-unusable: no image_paths slot` ⇒ 中文可行动句", () => {
    expect(
      failureReasonCopy({ message: "workflow-unusable: no image_paths slot" }),
    ).toBe(WORKFLOW_IMAGE_SLOT_COPY);
    expect(WORKFLOW_IMAGE_SLOT_COPY).toContain("没有图片输入位");
    expect(WORKFLOW_IMAGE_SLOT_COPY).not.toContain("workflow-unusable");
  });

  it("★ P-267：组跑聚合壳里的中文原因 ⇒ 只留原因，不显示内部 id/英文前缀", () => {
    expect(
      failureReasonCopy({
        message:
          "1 node(s) failed: card-7 (本地运行时未启动或不可达——请先在「环境」页点「启动」。)",
      }),
    ).toBe("本地运行时未启动或不可达——请先在「环境」页点「启动」。");
    expect(
      failureReasonCopy({
        message: "2 node(s) failed: a (原因甲); b (原因乙)",
      }),
    ).toBe("原因甲；原因乙");
  });

  it("聚合壳认不全 ⇒ 原样保留（不吞未知形状）", () => {
    expect(failureReasonCopy({ message: "1 node(s) failed: card-7 裸原因" })).toBe(
      "1 node(s) failed: card-7 裸原因",
    );
  });

  it("★ P-267 补牙：非数字前缀的旧壳不许被剥（未知形状原样上屏）", () => {
    // 原因刻意用 `boom` 而不是 `Connection refused`：后者会命中
    // ENGINE_UNREACHABLE_MARKERS，剥壳前后都翻成同一句离线文案，咬不住
    // `^\\d+` 放宽成 `^.*` 这一刀。未知原因才能把「是否剥壳」暴露出来。
    const message = "abc node(s) failed: n-abc (boom)";
    expect(failureReasonCopy({ message })).toBe(message);
  });

  it("★ P-267 补牙：中文聚合句里夹着非数字旧壳也不许剥", () => {
    const message = "失败 2 个任务：abc node(s) failed: n-abc (boom)";
    expect(failureReasonCopy({ message })).toBe(message);
  });

  it("组跑状态口包一层也认（不是前缀匹配，按片段认）", () => {
    expect(
      failureReasonCopy({
        message: "1 node(s) failed: card-7 (workflow-unusable: no image_paths slot)",
      }),
    ).toBe(WORKFLOW_IMAGE_SLOT_COPY);
  });

  it("★ P-275：后端新中文聚合句原样直出——不二次包裹、不露内部 id", () => {
    // P-275（2026-11-04）起 `run_layers` 的 `error_message` 已是用户面中文；
    // 前端不再需要（也不该）剥这一层。旧英文壳的剥法见上面 P-267 那两条——
    // 那是给历史回体/旧状态快照留的兼容层，不能一起删。
    const message = "失败 2 个任务：原因甲；原因乙";
    expect(failureReasonCopy({ message })).toBe(message);
    expect(failureCopyWithDetail({ message })).toEqual({ text: message });
    expect(failureReasonCopy({ message })).not.toContain("node(s) failed");
    expect(failureReasonCopy({ message })).not.toContain("card-7");
  });

  it("视频/音频输入位各自回各的句子", () => {
    expect(
      failureReasonCopy({ message: "workflow-unusable: no video_paths slot" }),
    ).toBe(WORKFLOW_VIDEO_SLOT_COPY);
    expect(
      failureReasonCopy({ message: "workflow-unusable: no audio_paths slot" }),
    ).toBe(WORKFLOW_AUDIO_SLOT_COPY);
  });

  it("workflow-unusable 没有落点细节 ⇒ 通用句（仍是中文可行动句）", () => {
    expect(failureReasonCopy({ message: "1 node(s) failed: workflow-unusable" })).toBe(
      WORKFLOW_UNUSABLE_COPY,
    );
    expect(failureReasonCopy({ code: "WORKFLOW_UNUSABLE", message: "boom" })).toBe(
      WORKFLOW_UNUSABLE_COPY,
    );
  });

  it("后端不匹配标记 ⇒ 与 plainFailureCopy 同一句（分工不同、文案不分家）", () => {
    expect(
      failureReasonCopy({
        code: "INTERNAL_ERROR",
        message: "unsupported-backend:minimax 本引擎只跑 'comfyui' 后端",
      }),
    ).toBe(BACKEND_MISMATCH_COPY);
  });

  it("引擎/本地服务连不上 ⇒ 启动那句（不把 httpx / fetch 原话端给用户）", () => {
    expect(
      failureReasonCopy({ message: "发活失败：All connection attempts failed" }),
    ).toBe(ENGINE_OFFLINE_COPY);
    expect(
      failureReasonCopy({ message: "generate image failed: Failed to fetch" }),
    ).toBe(OFFLINE_FAILURE_COPY);
  });

  it("已知引擎码（submit-transport-failed 等）⇒ 查表，不回英文", () => {
    expect(
      failureReasonCopy({
        code: "submit-transport-failed",
        message: "发活失败：httpx.ConnectError",
      }),
    ).toBe(ENGINE_OFFLINE_COPY);
    expect(
      failureReasonCopy({ code: "execution-failed", message: "ComfyUI crashed" }),
    ).not.toContain("ComfyUI");
  });

  it("未知原因 ⇒ 原话（不编造、不改写）", () => {
    expect(failureReasonCopy({ message: "a brand new engine failure" })).toBe(
      "a brand new engine failure",
    );
    expect(
      failureReasonCopy({ code: "NEW_CODE", message: "a brand new engine failure" }),
    ).toBe("a brand new engine failure");
  });

  it("外部码是 __proto__ / constructor ⇒ 不从对象原型取到非文案值", () => {
    expect(failureReasonCopy({ code: "__proto__", message: "mystery" })).toBe("mystery");
    expect(failureReasonCopy({ code: "constructor", message: "mystery" })).toBe("mystery");
    expect(plainFailureCopy({ code: "__proto__", message: "mystery" })).toBe(
      TECHNICAL_FAILURE_COPY,
    );
  });

  it("无 message ⇒ 既有「后端未给原因」口径", () => {
    expect(failureReasonCopy({})).toBe(BACKEND_NO_REASON_COPY);
    expect(failureReasonCopy({ message: "   " })).toBe(BACKEND_NO_REASON_COPY);
    expect(BACKEND_NO_REASON_COPY).toBe("后端未给原因。");
  });

  it("failureReasonFromError 带上 Error.code（不丢码）；未知 Error 保留原话", () => {
    const coded = Object.assign(new Error("boom"), { code: "WORKFLOW_UNUSABLE" });
    expect(failureReasonFromError(coded)).toBe(WORKFLOW_UNUSABLE_COPY);
    expect(failureReasonFromError(new Error("a brand new engine failure"))).toBe(
      "a brand new engine failure",
    );
    expect(failureReasonFromError(null)).toBe(BACKEND_NO_REASON_COPY);
    // 注入 client 不可信：非 Error 但带 {code,message} 的抛出值也照同一张表翻。
    expect(
      failureReasonFromError({ code: "WORKFLOW_UNUSABLE", message: "boom" }),
    ).toBe(WORKFLOW_UNUSABLE_COPY);
  });
});

// ── P-275 收尾（2026-11-04）：组跑聚合句逐条翻译，兄弟原因一个不丢 ─────────────
//
// 后端模板（`src/canvas/group_execution.py` 的 `GROUP_FAILED_USER_MESSAGE_TEMPLATE`）
// 逐字是 `"失败 {failed_count} 个任务：{reasons}"`。这里**按模板拼句**而不是手打
// 近似句——前缀若漂，本块与契约测试
// `tests/contract/test_组跑失败聚合句模板两侧对齐.py` 一起红。
const BACKEND_GROUP_FAILED_MESSAGE_TEMPLATE = "失败 {failed_count} 个任务：{reasons}";

function backendGroupFailedMessage(failedCount: number, reasons: readonly string[]): string {
  return BACKEND_GROUP_FAILED_MESSAGE_TEMPLATE.replace("{failed_count}", String(failedCount)).replace(
    "{reasons}",
    // 与后端 `GROUP_FAILED_REASON_SEPARATOR` 同值（契约测试钉住）。
    reasons.join("；"),
  );
}

describe("groupFailureReasonCopy（P-275 收尾：聚合句逐条说人话）", () => {
  it("★ `workflow-unusable: no image_paths slot` 在聚合句里 ⇒ 中文、去英文、去前缀", () => {
    const copy = groupFailureReasonCopy(
      backendGroupFailedMessage(1, ["workflow-unusable: no image_paths slot"]),
    );
    expect(copy).toBe(WORKFLOW_IMAGE_SLOT_COPY);
    expect(copy).not.toContain("workflow-unusable");
    expect(copy).not.toContain("失败 1 个任务");
  });

  it("★ `All connection attempts failed` 在聚合句里 ⇒ 中文、去英文", () => {
    const copy = groupFailureReasonCopy(
      backendGroupFailedMessage(1, ["发活失败：All connection attempts failed"]),
    );
    expect(copy).toBe(ENGINE_OFFLINE_COPY);
    expect(copy).not.toContain("All connection attempts failed");
  });

  it("★ 多原因：一条能翻、一条不认识 ⇒ 两条都在（兄弟原因不许被吞）", () => {
    const copy = groupFailureReasonCopy(
      backendGroupFailedMessage(2, [
        "workflow-unusable: no image_paths slot",
        "某个还没登记过的新原因",
      ]),
    );
    expect(copy).toBe(`${WORKFLOW_IMAGE_SLOT_COPY}；某个还没登记过的新原因`);
    expect(copy).toContain(WORKFLOW_IMAGE_SLOT_COPY);
    expect(copy).toContain("某个还没登记过的新原因");
    expect(copy).not.toContain("workflow-unusable");
  });

  it("非聚合句形状 ⇒ 原样返回（不拆、不翻、不猜）", () => {
    expect(groupFailureReasonCopy("workflow-unusable: no image_paths slot")).toBe(
      "workflow-unusable: no image_paths slot",
    );
    expect(groupFailureReasonCopy("失败 1 个任务")).toBe("失败 1 个任务");
    expect(groupFailureReasonCopy("1 node(s) failed: a (b)")).toBe("1 node(s) failed: a (b)");
  });

  it("空白原因段不额外造词：全空 ⇒ 空串；部分空 ⇒ 跳过空段", () => {
    expect(groupFailureReasonCopy(backendGroupFailedMessage(2, ["", "   "]))).toBe("");
    expect(groupFailureReasonCopy(backendGroupFailedMessage(3, ["", "原因甲", "  "]))).toBe(
      "原因甲",
    );
  });

  it("前缀常量认得后端模板原样拼出的句子（契约测试在 Python 侧再对一次）", () => {
    expect(
      GROUP_FAILURE_AGGREGATE_PREFIX_PATTERN.test(backendGroupFailedMessage(9, ["x"])),
    ).toBe(true);
  });
});

// ── UX-06（2026-11-02）：工程串识别＋「人话主文案＋技术详情折叠」──────────────
// 审计 §5.8「`STARDUST_DATA_DIR` 放技术详情」/ §5.3「不可生成时直接写缺哪一项」。
describe("looksLikeEngineeringText（UX-06）", () => {
  it("认出环境变量/大写错误码/URL/Windows 路径/异常栈", () => {
    expect(looksLikeEngineeringText("STARDUST_DATA_DIR=C:\\Users\\a\\data")).toBe(true);
    expect(looksLikeEngineeringText("WORKFLOW_UNUSABLE")).toBe(true);
    expect(looksLikeEngineeringText("COMFYUI_BASE_URL 未设置")).toBe(true);
    expect(looksLikeEngineeringText("连不上 http://127.0.0.1:18188/system_stats")).toBe(true);
    expect(looksLikeEngineeringText("D:\\Models\\vae\\x.safetensors 不存在")).toBe(true);
    expect(looksLikeEngineeringText("Traceback (most recent call last):")).toBe(true);
  });

  it("中文人话/普通英文句子不算工程串（不误伤）", () => {
    expect(looksLikeEngineeringText("当前工作流没有图片输入位——换一个再试。")).toBe(false);
    expect(looksLikeEngineeringText("生成服务异常，请重试；如果仍失败，请反馈问题。")).toBe(false);
    expect(looksLikeEngineeringText("Timeout")).toBe(false);
  });
});

describe("failureCopyWithDetail（UX-06）", () => {
  it("已知原因 ⇒ 人话当主文案，原话进折叠 detail", () => {
    const result = failureCopyWithDetail({ message: "workflow-unusable: no image_paths slot" });
    expect(result.text).toBe(WORKFLOW_IMAGE_SLOT_COPY);
    expect(result.detail).toBe("workflow-unusable: no image_paths slot");
  });

  it("未知但像工程串 ⇒ 保线索不吞原因：主文案给「未识别＋看详情」，原文进折叠", () => {
    const raw = "ENGINE_BOOT_FAILED: STARDUST_DATA_DIR not writable";
    const result = failureCopyWithDetail({ message: raw });
    expect(result.text).toBe(UNRECOGNIZED_FAILURE_COPY);
    expect(result.detail).toBe(raw);
  });

  it("未知但已是人话 ⇒ 原样上屏，不产生折叠（不制造假详情）", () => {
    const result = failureCopyWithDetail({ message: "a brand new engine failure" });
    expect(result.text).toBe("a brand new engine failure");
    expect(result.detail).toBeUndefined();
  });

  it("空原因 ⇒ 既有「后端未给原因」口径，无折叠", () => {
    const result = failureCopyWithDetail({});
    expect(result.text).toBe(BACKEND_NO_REASON_COPY);
    expect(result.detail).toBeUndefined();
  });

  it("显式 code 命中表 ⇒ 人话，原 code/message 进折叠", () => {
    const result = failureCopyWithDetail({ code: "WORKFLOW_UNUSABLE", message: "boom" });
    expect(result.text).toBe(WORKFLOW_UNUSABLE_COPY);
    expect(result.detail).toBe("boom");
  });
});

describe("filesFailureCopyWithDetail（P-393：文件读族）", () => {
  /** `src/server/routers/files_read.py` 的真码（逐条抄字符串，不从实现 import）。 */
  const FILE_READ_CODES = [
    "DIR_QUERY_REQUIRED",
    "DIR_NOT_ABSOLUTE",
    "DIR_NOT_DIRECTORY",
    "DIR_MUST_BE_DIRECTORY",
    "DIR_NOT_FOUND",
    "WORKSPACE_NOT_ABSOLUTE",
    "WORKSPACE_NOT_DIRECTORY",
    "WORKSPACE_NOT_FOUND",
    "PATH_QUERY_REQUIRED",
    "PATH_NOT_ABSOLUTE",
    "PATH_TRAVERSAL",
    "STARDUST_PATH_RESTRICTED",
    "FILE_NOT_FOUND",
    "PATH_OUT_OF_ROOT",
    "THUMBNAIL_UNSUPPORTED_TYPE",
    "THUMBNAIL_GENERATION_FAILED",
    "THUMBNAIL_WIDTH_OUT_OF_RANGE",
  ] as const;

  it.each(FILE_READ_CODES)("已知码 %s ⇒ 中文主文案，英文原串只进详情", (code) => {
    const raw = "dir must be an absolute path";
    const result = filesFailureCopyWithDetail({ code, message: raw, fromApi: true });
    expect(result.text).toMatch(/[\u4e00-\u9fff]/);
    expect(result.text).not.toContain(raw);
    expect(result.detail).toBe(`${code}: ${raw}`);
  });

  it("★ DIR_NOT_ABSOLUTE 的主文案点名「绝对路径」且不指不存在的设置项", () => {
    const result = filesFailureCopyWithDetail({
      code: "DIR_NOT_ABSOLUTE",
      message: "dir must be an absolute path",
      fromApi: true,
    });
    expect(result.text).toContain("绝对路径");
    expect(result.text).toContain("重新启动应用");
  });

  it("未知码 ⇒ 兜底中文（英文原串只进详情）", () => {
    const result = filesFailureCopyWithDetail({
      code: "A_FUTURE_CODE",
      message: "some brand new English failure",
      fromApi: true,
    });
    expect(result.text).toBe(FILES_SCAN_FAILED_COPY);
    expect(result.detail).toBe("A_FUTURE_CODE: some brand new English failure");
  });

  it("无码的 API 错误 ⇒ 兜底中文（不把英文兜底串当人话）", () => {
    const result = filesFailureCopyWithDetail({
      message: "scan-media failed with status 500",
      fromApi: true,
    });
    expect(result.text).toBe(FILES_SCAN_FAILED_COPY);
    expect(result.detail).toBe("scan-media failed with status 500");
  });

  it("非 API 错误的人话原样上屏（不制造假折叠）", () => {
    const result = filesFailureCopyWithDetail({ message: "scan 挂了" });
    expect(result.text).toBe("scan 挂了");
    expect(result.detail).toBeUndefined();
  });
});
