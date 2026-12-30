/// <reference types="vite/client" />

// 前端消费的 VITE_ 环境变量（前端审查 2026-10-08 D-3）：拼错键名此前静默
// 降级（undefined 走缺省分支），现在至少有类型位可查。三键全非密钥（前端
// bundle 里的东西=公开，密钥纪律见仓库根 CLAUDE.md）。
interface ImportMetaEnv {
  /** 网关绝对地址（生产反代/注入场景）；缺省走同源 /canvas-api 代理路径 */
  readonly VITE_CANVAS_GATEWAY_URL?: string;
  /** 工作区实例身份（与后端 STARDUST_WORKSPACE_INSTANCE_ID 成对） */
  readonly VITE_CANVAS_WORKSPACE_INSTANCE?: string;
  /** 工作区代际身份（与后端 STARDUST_WORKSPACE_GENERATION 成对） */
  readonly VITE_CANVAS_WORKSPACE_GENERATION?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
