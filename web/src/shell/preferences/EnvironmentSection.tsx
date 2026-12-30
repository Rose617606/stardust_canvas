/** 「环境」小节 —— 运行环境＋环境自检**合并成一节**（P-310）。
 *
 * ## 合并的是什么
 * 「运行环境和环境页重叠」。两件面板各自成立、但**不该各占一个导航项**：
 * - 运行环境（R4）：安装/启动/停止，是首启主路径；
 * - 环境自检（R3）：诊断只读，是出问题时的证据。
 * ⇒ 同一节里上下两半（各自保留自己的标题与滚动），导航上只剩一条「环境」。两件面板
 * 一行未改（改动范围不含 `runtime/`／`environment/`）。
 *
 * ## 「关于」为什么在这里（P-312）
 * 版本是**环境事实**，不是账号事实。账号钮里的「关于」已撤，版本落在本节底部
 * （`package.json` 真值，不用会漂的字符串）。
 *
 * ## 版式取舍
 * 版式：上下等分（`flex-1`）＋一条发丝线作断句；底部一行版本是“关于”的全部内容，
 * 不做对话框、不做卡片。颜色零 hex、全 token。
 * 取舍：✗ 不给两半各起一颗“去安装/去自检”的大 CTA ⇒ 面板自己已有动作钮，
 * 重复入口会打架；✗ 想把版本做成右上角小徽章 ⇒ 那是装饰，用户要的是“这是哪个版本”，
 * 平铺一行最省；✓ 保留“两件面板同节、各自可滚”的形态。
 */

import pkg from "../../../package.json";

import { BrandMark } from "../BrandMark";
import { BRAND_HEADLINE, BRAND_NAME } from "../brandConstants";
import { EnvironmentPanel } from "../../environment/EnvironmentPanel";
import type { EnvironmentClient } from "../../environment/environmentApi";
import { RuntimeEnvironmentPanel } from "../../runtime/RuntimeEnvironmentPanel";
import type { RuntimeClient } from "../../runtime/runtimeApi";

const APP_VERSION: string = pkg.version;
const ABOUT_NAME = BRAND_NAME;
const ABOUT_SLOGAN = BRAND_HEADLINE;

export interface EnvironmentSectionProps {
  readonly runtime: RuntimeClient;
  readonly environment: EnvironmentClient;
}

export function EnvironmentSection({ runtime, environment }: EnvironmentSectionProps) {
  return (
    <section
      data-testid="panel-environment"
      aria-label="环境"
      className="flex h-full min-h-0 flex-col"
    >
      <div className="flex min-h-0 flex-1 flex-col">
        <div
          data-testid="preferences-environment-runtime"
          className="flex min-h-0 flex-1 flex-col"
        >
          <RuntimeEnvironmentPanel client={runtime} />
        </div>
        <div role="separator" className="h-px flex-none bg-border" />
        <div
          data-testid="preferences-environment-check"
          className="flex min-h-0 flex-1 flex-col"
        >
          <EnvironmentPanel client={environment} />
        </div>
      </div>

      {/* 「关于」= 版本真值；P-312 定案：版本是环境事实，归环境页。 */}
      <div
        data-testid="preferences-about-version"
        className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 border-t border-border px-4 py-2 text-[11px] text-muted-foreground"
      >
        {/* 「关于」行的产品图形（logo 换新）：纯装饰；名与版本**文字内容**不动。
            品牌放大：标 16→24px、名 11→12px（信息条密排，只提一档）。 */}
        <BrandMark className="size-6 flex-none self-center" />
        <span className="text-[12px] font-medium text-foreground">{ABOUT_NAME}</span>
        <span className="font-mono">v{APP_VERSION}</span>
        <span>{ABOUT_SLOGAN}</span>
      </div>
    </section>
  );
}
