/** R3「环境」常量与本地诊断值脱敏（B65）—— 逐条钉死上屏面的行为。
 *
 * 期望值出处＝本件被测实现 `environmentConstants.ts`（2026-10-20 B65 口径）：
 * - 端点／文案／状态词／总况句；
 * - `redactBaseUrl`：base_url 才走的一支——userinfo 遮、search/hash 整段去、解析失败整段隐藏；
 * - `redactDiagnosticValue`：detail／hint／path／错误 message 共用的一支——URL、
 *   无 scheme userinfo、敏感键值、`\Users\<名>`／`/home/<名>`／UNC 前缀一并打码；
 * - `truncateDiagnosticValue`：长值居中截短，完整值由调用点放 `title`。
 *
 * ★ 已知边界（照实钉，不假装遮住）：`D:\alice\ffmpeg.exe` 这类**不在** `\Users\`／
 * `home|Users`／UNC 前缀位置的路径段，无法与正常路径区分，保持原样。
 */

import { describe, expect, it } from "vitest";

import {
  ENVIRONMENT_API_PATH,
  ENVIRONMENT_DIAGNOSTIC_MAX_LENGTH,
  ENVIRONMENT_ENTRY_LABEL,
  ENVIRONMENT_LOAD_FAILED,
  ENVIRONMENT_LOADING_HINT,
  ENVIRONMENT_LOADING_LABEL,
  ENVIRONMENT_PANEL_SUBTITLE,
  ENVIRONMENT_PANEL_TITLE,
  ENVIRONMENT_RETRY_LABEL,
  ENVIRONMENT_STATUS_MISSING,
  ENVIRONMENT_STATUS_OK,
  environmentSummaryText,
  redactBaseUrl,
  redactDiagnosticValue,
  truncateDiagnosticValue,
} from "./environmentConstants";

describe("environmentConstants：端点与文案", () => {
  it("端点逐字对后端 `ENVIRONMENT_ROUTE_PATH`", () => {
    expect(ENVIRONMENT_API_PATH).toBe("/api/environment");
  });

  it("小节名／标题／加载失败句／重试钮各一份（面板与偏好页共用同源字串）", () => {
    expect(ENVIRONMENT_ENTRY_LABEL).toBe("环境");
    expect(ENVIRONMENT_PANEL_TITLE).toBe("环境自检");
    expect(ENVIRONMENT_PANEL_SUBTITLE).toContain("不写日志、不上传");
    expect(ENVIRONMENT_LOADING_LABEL).toBe("正在自检环境…");
    expect(ENVIRONMENT_LOADING_HINT).toContain("最长约 12 秒");
    expect(ENVIRONMENT_LOAD_FAILED).toBe("环境自检失败");
    expect(ENVIRONMENT_RETRY_LABEL).toBe("重试");
  });

  it("状态词只有「正常／缺失」两种，且不靠颜色单独表达", () => {
    expect(ENVIRONMENT_STATUS_OK).toBe("正常");
    expect(ENVIRONMENT_STATUS_MISSING).toBe("缺失");
  });

  it("总况句：全绿说总数；有缺项说缺几项并带上总数", () => {
    expect(environmentSummaryText(4, 0)).toBe("4 项全部就绪");
    expect(environmentSummaryText(4, 2)).toBe("2 项需要处理（共 4 项）");
  });
});

describe("environmentConstants：base_url 专用脱敏", () => {
  it("遮 userinfo、整段去 search/hash（键名不可穷举，参数值一律不上屏）", () => {
    expect(redactBaseUrl("http://user:pass@10.0.0.5:6006/?token=SECRET&x=1#frag")).toBe(
      "http://***@10.0.0.5:6006/?…#…",
    );
  });

  it("无凭据、无参数的合法地址原样返回（避免 URL 规范化改掉诊断值）", () => {
    expect(redactBaseUrl("http://127.0.0.1:6006")).toBe("http://127.0.0.1:6006");
  });

  it("解析失败整段隐藏（fail-safe：宁可少一条诊断值，也不赌它不含凭据）", () => {
    expect(redactBaseUrl("not a url")).toBe("[地址无法解析，已隐藏]");
  });
});

describe("environmentConstants：通用诊断值脱敏", () => {
  it("带 scheme 的 URL：userinfo 遮，search/hash 整段去（未知键名也去）", () => {
    expect(redactDiagnosticValue("https://host/path?X-Amz-Signature=SECRET")).toBe(
      "https://host/path?…",
    );
    expect(redactDiagnosticValue("https://host/path?foo=SECRET#frag")).toBe(
      "https://host/path?…#…",
    );
    expect(redactDiagnosticValue("https://host/path#foo=SECRET")).toBe("https://host/path#…");
    expect(redactDiagnosticValue("http://user:pass@10.0.0.5:6006/?token=SECRET")).toBe(
      "http://***@10.0.0.5:6006/?…",
    );
  });

  it("无 scheme 的 userinfo：user:pass@host:port 与 user@host:port 都遮用户段", () => {
    expect(redactDiagnosticValue("user:pass@10.0.0.5:6006")).toBe("***@10.0.0.5:6006");
    expect(redactDiagnosticValue("alice@10.0.0.5:6006")).toBe("***@10.0.0.5:6006");
  });

  it("敏感键值：裸键冒号（含 header 整段）、JSON 引号键、等号形态都换 `***`", () => {
    expect(redactDiagnosticValue("token: SECRET")).toBe("token: ***");
    expect(redactDiagnosticValue("Authorization: Bearer SECRET")).toBe("Authorization: ***");
    expect(redactDiagnosticValue('{"token":"SECRET"}')).toBe('{"token":***}');
    expect(redactDiagnosticValue('"api_key":"sk-live"')).toBe('"api_key":***');
    expect(redactDiagnosticValue("password=secret")).toBe("password=***");
  });

  it("非敏感键名不误伤（无判据，乱打会毁掉诊断值）", () => {
    expect(redactDiagnosticValue("foo=bar")).toBe("foo=bar");
    expect(redactDiagnosticValue("the token bucket is full")).toBe("the token bucket is full");
  });

  it("家目录与 UNC：`\\Users\\<名>`、`/home/<名>`、`\\\\server\\share` 打码", () => {
    expect(redactDiagnosticValue("C:\\Users\\alice\\ffmpeg.exe")).toBe(
      "C:\\Users\\***\\ffmpeg.exe",
    );
    expect(redactDiagnosticValue("/home/alice/ffmpeg")).toBe("/home/***/ffmpeg");
    expect(redactDiagnosticValue("\\\\fileserver\\alice-share\\tool.exe")).toBe(
      "\\\\***\\***\\tool.exe",
    );
    expect(redactDiagnosticValue("\\\\server\\Users\\alice\\ffmpeg.exe")).toBe(
      "\\\\***\\***\\***\\ffmpeg.exe",
    );
  });

  it("已知边界：不在家目录前缀位置的盘符路径段保持原样", () => {
    expect(redactDiagnosticValue("D:\\alice\\ffmpeg.exe")).toBe("D:\\alice\\ffmpeg.exe");
  });
});

describe("environmentConstants：截短", () => {
  it("短值原样；长值居中截短，头尾都留", () => {
    expect(truncateDiagnosticValue("short")).toBe("short");
    expect(truncateDiagnosticValue("abcdefghij", 10)).toBe("abcdefghij");
    // maxLength=10 ⇒ keptPerSide=4，中间一个省略号，总长 9。
    expect(truncateDiagnosticValue("0123456789abcdef", 10)).toBe("0123…cdef");
  });

  it("默认上限是 64；边界 maxLength<=1 只回省略号", () => {
    expect(ENVIRONMENT_DIAGNOSTIC_MAX_LENGTH).toBe(64);
    const long = "x".repeat(ENVIRONMENT_DIAGNOSTIC_MAX_LENGTH + 1);
    expect(truncateDiagnosticValue(long)).toHaveLength(63);
    expect(truncateDiagnosticValue("abc", 1)).toBe("…");
    expect(truncateDiagnosticValue("abc", 0)).toBe("…");
  });
});
