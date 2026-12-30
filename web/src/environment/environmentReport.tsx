/** 环境报告的只读注入面：卡片/媒体编辑入口共用一份 `GET /api/environment`。
 *
 * Why context ＋ 模块级缓存：一张画布可能几十张卡，各发一发会变成重复请求；环境值
 * 在一次页面生命周期内几乎不变 ⇒ 合并成一发。测试经 Provider 注入时**不发请求**。
 * 读取失败不静默（`console.warn`），但按"没有报告"处理——不弹假警告，也不说成正常。
 */

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { resolveGatewayBaseUrl } from "../canvas/constants";
import { createEnvironmentClient } from "./environmentApi";
import type { EnvironmentReport } from "./environmentConstants";

const EnvironmentReportContext = createContext<EnvironmentReport | null | undefined>(undefined);

export interface EnvironmentReportProviderProps {
  /** 注入的报告；`null` ＝ 明确"没有报告"（同样不发请求）。 */
  readonly value: EnvironmentReport | null;
  readonly children: ReactNode;
}

export function EnvironmentReportProvider({ value, children }: EnvironmentReportProviderProps) {
  return (
    <EnvironmentReportContext.Provider value={value}>{children}</EnvironmentReportContext.Provider>
  );
}

let sharedReport: EnvironmentReport | null = null;
let sharedRequest: Promise<EnvironmentReport | null> | null = null;
// 一次页面生命周期只试一发：失败也记住，否则每张卡挂载都会重试。
let sharedAttempted = false;

/** 仅供测试：清掉模块级缓存（避免用例之间互相看到上一条的报告）。 */
export function resetEnvironmentReportCacheForTests(): void {
  sharedReport = null;
  sharedRequest = null;
  sharedAttempted = false;
}

function loadSharedReport(): Promise<EnvironmentReport | null> {
  if (sharedReport !== null) return Promise.resolve(sharedReport);
  if (sharedAttempted && sharedRequest === null) return Promise.resolve(null);
  if (sharedRequest === null) {
    sharedAttempted = true;
    sharedRequest = createEnvironmentClient({ baseUrl: resolveGatewayBaseUrl() })
      .getReport()
      .then((report) => {
        sharedReport = report;
        return report;
      })
      .catch((error: unknown) => {
        // 取不到就不提示，但必须留痕（否则"没提示"分不清是显存够还是请求失败）。
        console.warn("环境报告读取失败，显存提示暂不显示", error);
        return null;
      })
      .finally(() => {
        sharedRequest = null;
      });
  }
  return sharedRequest;
}

/** 取当前环境报告；`null` 表示"没有报告"（不要读成"环境正常"）。 */
export function useEnvironmentReport(): EnvironmentReport | null {
  const injected = useContext(EnvironmentReportContext);
  const [report, setReport] = useState<EnvironmentReport | null>(
    injected === undefined ? sharedReport : injected,
  );

  useEffect(() => {
    if (injected !== undefined) {
      setReport(injected);
      return;
    }
    if (sharedReport !== null) {
      setReport(sharedReport);
      return;
    }
    let cancelled = false;
    void loadSharedReport().then((loaded) => {
      if (!cancelled) setReport(loaded);
    });
    return () => {
      cancelled = true;
    };
  }, [injected]);

  return injected === undefined ? report : injected;
}
