/** 技能客户端（B9）—— 六条口，形制照 `comfyuiLibraryApi`／`assetCenterApi`
 * （描述表 `{method, path, payload}`；参数化路径走具名构造器）。
 *
 * ## 契约对账
 *
 * 六个请求点＝三条直用常量（list／runtime／reload）＋三个具名构造器
 * （toggle／files／file-content）。**permissions 与 upload-check 不在本文件**
 * （记录不做 UI、不建死客户端方法——理由见 `skillsConstants` 头注）。
 *
 * ## 两条全局口径
 *
 * - 网络层失败（fetch 直接抛）包成 `status: 0`，**不静默**；
 * - 非 2xx 读本边界的两键信封 `{code, message}` ⇒ `SkillsApiError(status, code?, message?)`。
 */

import {
  SKILLS_API_PATH,
  SKILLS_RELOAD_API_PATH,
  SKILLS_RUNTIME_API_PATH,
  type SkillFileContent,
  type SkillFilesResult,
  type SkillRow,
  type SkillToggleResult,
} from "./skillsConstants";

export type {
  SkillFileContent,
  SkillFilesResult,
  SkillRow,
  SkillToggleResult,
  SkillTreeEntry,
} from "./skillsConstants";

export class SkillsApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, code: string | undefined, message: string) {
    super(message);
    this.name = "SkillsApiError";
    this.status = status;
    this.code = code;
  }
}

export interface SkillsClientOptions {
  /** 网关基址（`resolveGatewayBaseUrl()` 是唯一事实源）。 */
  baseUrl: string;
  /** 注入用（测试给替身）；缺省 `fetch`。 */
  fetchImpl?: typeof fetch;
}

export interface SkillsClient {
  listSkills(): Promise<SkillRow[]>;
  /** 运行时视图（服务端恒走本地降级、形状同上——`src/server/routers/skills.py` 的 `list_runtime_skills_route`）。 */
  runtimeSkills(): Promise<SkillRow[]>;
  toggleSkill(name: string, enabled: boolean): Promise<SkillToggleResult>;
  skillFiles(name: string): Promise<SkillFilesResult>;
  skillFileContent(name: string, path: string): Promise<SkillFileContent>;
  /** 重新加载（体可空；`unloadedSkills`/`autoUpdate` 条件键本文件不发）。 */
  reloadSkills(): Promise<{ ok: boolean }>;
}

// 参数化路径的具名构造器（私有；同一口径＝comfyuiLibraryApi）。
function skillsTogglePath(name: string): string {
  return `${SKILLS_API_PATH}/${encodeURIComponent(name)}/toggle`;
}

function skillsFilesPath(name: string): string {
  return `${SKILLS_API_PATH}/${encodeURIComponent(name)}/files`;
}

function skillsFileContentPath(name: string, path: string): string {
  return `${SKILLS_API_PATH}/${encodeURIComponent(name)}/file-content?path=${encodeURIComponent(path)}`;
}

function readFailure(status: number, payload: unknown): SkillsApiError {
  const record =
    typeof payload === "object" && payload !== null ? (payload as Record<string, unknown>) : {};
  const code = typeof record.code === "string" ? record.code : undefined;
  const message =
    typeof record.message === "string"
      ? record.message
      : typeof record.error === "string"
        ? record.error
        : `skills request failed with HTTP ${status}`;
  return new SkillsApiError(status, code, message);
}

async function readJsonBody(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

export function createSkillsClient(options: SkillsClientOptions): SkillsClient {
  const fetchImpl = options.fetchImpl ?? fetch;

  async function requestJson(init: {
    method: string;
    path: string;
    payload?: unknown;
  }): Promise<unknown> {
    let response: Response;
    try {
      response = await fetchImpl(`${options.baseUrl}${init.path}`, {
        method: init.method,
        headers: { "Content-Type": "application/json" },
        body: init.payload === undefined ? undefined : JSON.stringify(init.payload),
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      throw new SkillsApiError(0, undefined, `skills request failed: ${message}`);
    }
    const payload = await readJsonBody(response);
    if (!response.ok) {
      throw readFailure(response.status, payload);
    }
    return payload;
  }

  return {
    async listSkills(): Promise<SkillRow[]> {
      const payload = await requestJson({
        method: "GET",
        path: SKILLS_API_PATH,
      });
      return payload as SkillRow[];
    },

    async runtimeSkills(): Promise<SkillRow[]> {
      const payload = await requestJson({
        method: "GET",
        path: SKILLS_RUNTIME_API_PATH,
      });
      return payload as SkillRow[];
    },

    async toggleSkill(name: string, enabled: boolean): Promise<SkillToggleResult> {
      const payload = await requestJson({
        method: "POST",
        path: skillsTogglePath(name),
        payload: { enabled },
      });
      return payload as SkillToggleResult;
    },

    async skillFiles(name: string): Promise<SkillFilesResult> {
      const payload = await requestJson({
        method: "GET",
        path: skillsFilesPath(name),
      });
      return payload as SkillFilesResult;
    },

    async skillFileContent(name: string, path: string): Promise<SkillFileContent> {
      const payload = await requestJson({
        method: "GET",
        path: skillsFileContentPath(name, path),
      });
      return payload as SkillFileContent;
    },

    async reloadSkills(): Promise<{ ok: boolean }> {
      const payload = await requestJson({
        method: "POST",
        path: SKILLS_RELOAD_API_PATH,
        payload: {},
      });
      return payload as { ok: boolean };
    },
  };
}
