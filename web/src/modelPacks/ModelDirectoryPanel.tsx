/** 模型目录面板（P-435）——单根 UI：一个真源，一个卡。
 *
 * ## 这一面做什么
 *
 * 显示**当前模型根**（ComfyUI 实际使用、产品下载/已装判定同一个值）：
 * 友好名/目录名、来源、是否可用、检出文件数/类别数；
 * 操作只有「更改目录」（系统选文件夹，选中即 POST `set-active`）与
 * 「恢复默认」（POST `set-active` + `useDefault`）。没有手动输入、没有独立
 * 保存按钮、没有 saved/defaults/detected/额外目录列表。
 *
 * ## 不造假
 *
 * - 不渲染绝对路径（后端只回友好名；本面板也不接收/拼接路径）；
 * - 目录不可用就说「不可用」，不拿「0 个模型文件」冒充空目录；
 * - 切换失败 role=alert 亮后端人话；busy 时两个动作都禁用；
 * - 成功提示必带「重启应用」：配置是启动期读的，不承诺热加载。
 *
 * ## 重启
 *
 * 运行中允许切换（写同一份配置），但 ComfyUI 只在下次启动读；页头常驻说明，
 * 成功 note 再点一次，不让用户以为切完立刻生效。
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { failureReasonFromError } from "../canvas/errorCopy";
import { PathPickButton } from "../components/path-pick-button";
import { Button } from "../components/ui/button";
import { FailureState } from "../components/state-panel";
import type { ModelDirectoryClient } from "./modelDirectoryApi";
import {
  MODEL_DIRECTORY_ACTIVE_UNAVAILABLE,
  MODEL_DIRECTORY_CHANGE_LABEL,
  MODEL_DIRECTORY_DEFAULT_HINT,
  MODEL_DIRECTORY_LOAD_FAILED,
  MODEL_DIRECTORY_LOADING,
  MODEL_DIRECTORY_PANEL_INTRO,
  MODEL_DIRECTORY_PANEL_TITLE,
  MODEL_DIRECTORY_RESTART_NOTE,
  MODEL_DIRECTORY_RETRY_LABEL,
  MODEL_DIRECTORY_USE_DEFAULT_LABEL,
  modelActiveSourceLabel,
  modelActiveSummary,
  modelDirectoryNoticeText,
  modelDirectorySwitchedHint,
  type ModelActiveDirectory,
  type ModelDirectoriesSnapshot,
} from "./modelDirectoryConstants";

export interface ModelDirectoryPanelProps {
  readonly client: ModelDirectoryClient;
}

type PanelState =
  | { readonly status: "loading" }
  | { readonly status: "ready"; readonly snapshot: ModelDirectoriesSnapshot }
  | { readonly status: "error"; readonly error: string };

interface Note {
  readonly text: string;
  readonly failed: boolean;
}

const CARD_CLASS = "flex flex-col gap-2 rounded-xl border border-border p-3";
const HINT_CLASS = "text-[11px] leading-[1.5] text-muted-foreground";
const SUCCESS_CLASS = "text-[11px] leading-[1.5] text-success";
const ERROR_CLASS = "text-[11px] leading-[1.5] text-destructive";

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function summaryClass(active: ModelActiveDirectory): string {
  return active.exists && active.source !== "invalid-fallback"
    ? HINT_CLASS
    : ERROR_CLASS;
}

export function ModelDirectoryPanel({ client }: ModelDirectoryPanelProps) {
  const [state, setState] = useState<PanelState>({ status: "loading" });
  const [note, setNote] = useState<Note | null>(null);
  const [busy, setBusy] = useState(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const applySnapshot = useCallback((snapshot: ModelDirectoriesSnapshot): void => {
    setState({ status: "ready", snapshot });
    const notice = modelDirectoryNoticeText(snapshot.active?.notice ?? null);
    setNote(notice === null ? null : { text: notice, failed: false });
  }, []);

  const load = useCallback(async (): Promise<void> => {
    setBusy(true);
    try {
      const snapshot = await client.getDirectories();
      if (!mountedRef.current) return;
      applySnapshot(snapshot);
    } catch (error) {
      if (!mountedRef.current) return;
      setState({ status: "error", error: errorText(error) });
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }, [applySnapshot, client]);

  useEffect(() => {
    void load();
  }, [load]);

  const run = useCallback(
    async (
      action: () => Promise<ModelDirectoriesSnapshot>,
      successText: (snapshot: ModelDirectoriesSnapshot) => string,
    ): Promise<void> => {
      if (busy) return;
      setBusy(true);
      setNote(null);
      try {
        const snapshot = await action();
        if (!mountedRef.current) return;
        applySnapshot(snapshot);
        setNote({ text: successText(snapshot), failed: false });
      } catch (error) {
        if (!mountedRef.current) return;
        // UX-06：已知错误码走人话；未知原因保留原始信息，不吞线索。
        setNote({ text: failureReasonFromError(error), failed: true });
      } finally {
        if (mountedRef.current) setBusy(false);
      }
    },
    [applySnapshot, busy],
  );

  const changeDirectory = useCallback(
    (path: string): void => {
      void run(
        () => client.setActive(path),
        (snapshot) =>
          modelDirectorySwitchedHint(snapshot.active?.displayName ?? "新目录"),
      );
    },
    [client, run],
  );

  const useDefault = useCallback((): void => {
    void run(() => client.setActiveDefault(), () => MODEL_DIRECTORY_DEFAULT_HINT);
  }, [client, run]);

  const snapshot = state.status === "ready" ? state.snapshot : null;
  const active = snapshot?.active ?? null;

  return (
    <div
      data-testid="model-directory-panel"
      className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4"
    >
      <header className="flex flex-col gap-1">
        <h2 className="text-sm font-semibold text-foreground">
          {MODEL_DIRECTORY_PANEL_TITLE}
        </h2>
        <p className={HINT_CLASS}>{MODEL_DIRECTORY_PANEL_INTRO}</p>
        <p data-testid="model-directory-restart-note" className={HINT_CLASS}>
          {MODEL_DIRECTORY_RESTART_NOTE}
        </p>
      </header>

      {state.status === "loading" ? (
        <div
          data-testid="model-directory-loading"
          role="status"
          aria-live="polite"
          className={CARD_CLASS}
        >
          <span className="text-[12px] font-semibold text-foreground">
            {MODEL_DIRECTORY_LOADING}
          </span>
        </div>
      ) : null}

      {state.status === "error" ? (
        <FailureState
          message={MODEL_DIRECTORY_LOAD_FAILED}
          detail={state.error}
          retryLabel={MODEL_DIRECTORY_RETRY_LABEL}
          onRetry={() => {
            void load();
          }}
          testId="model-directory-error"
        />
      ) : null}

      {snapshot !== null && active === null ? (
        // 旧网关（schemaVersion 1）没有单根面：降级隐藏 active 卡，只留一句说明。
        <p data-testid="model-active-unavailable" className={HINT_CLASS}>
          {MODEL_DIRECTORY_ACTIVE_UNAVAILABLE}
        </p>
      ) : null}

      {snapshot !== null && active !== null ? (
        <section data-testid="model-active-directory" className={CARD_CLASS}>
          <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="flex min-w-0 flex-col gap-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      data-testid="model-active-name"
                      className="break-all text-sm font-semibold text-foreground"
                    >
                      {active.displayName}
                    </span>
                    <span data-testid="model-active-source" className={HINT_CLASS}>
                      {modelActiveSourceLabel(active.source)}
                    </span>
                  </div>
                  <span data-testid="model-active-exists" className={summaryClass(active)}>
                    {modelActiveSummary(active)}
                  </span>
                </div>
                <div className="flex flex-none flex-wrap items-center gap-2">
                  <PathPickButton
                    kind="directory"
                    testId="model-active-pick"
                    label={MODEL_DIRECTORY_CHANGE_LABEL}
                    ariaLabel={MODEL_DIRECTORY_CHANGE_LABEL}
                    disabled={busy}
                    onPicked={(selection) => {
                      const picked = selection.paths[0];
                      if (picked !== undefined) changeDirectory(picked);
                    }}
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    aria-label={MODEL_DIRECTORY_USE_DEFAULT_LABEL}
                    data-testid="model-active-use-default"
                    disabled={busy}
                    onClick={useDefault}
                  >
                    {MODEL_DIRECTORY_USE_DEFAULT_LABEL}
                  </Button>
                </div>
              </div>
              {note !== null ? (
                <span
                  data-testid="model-active-note"
                  role={note.failed ? "alert" : "status"}
                  className={note.failed ? ERROR_CLASS : SUCCESS_CLASS}
                >
                  {note.text}
                </span>
              ) : null}
        </section>
      ) : null}
    </div>
  );
}
