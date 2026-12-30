import { fileURLToPath } from "node:url";
import { configDefaults, defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// 草稿/审计快照目录（仅开发期存在于本仓，不参与测试收集）。
const SCRATCH_DIR = "temp";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      // 与 vite.config.ts 同一条 `@` → src（shadcn 组件按惯例写 @/ 导入，
      // 测试管线不同步这条别名就会在 resolve 期整批红）。
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./vitest.setup.ts"],
    // e2e/ 下两套 runner 分家（e1 裁决 2026-10-16）：真机层 = `*.spec.*`（Playwright 跑，
    // 本 vitest 排掉），桩层 = `e2e/stub/**/*.test.*`（本 vitest 收，走默认 include）。
    // ★ 草稿/审计快照目录不入测试（2026-11-02 e1 批准排除）：p114 探针测的是 2026-10-30
    //   已撤掉的卡内 VoiceSelect；其余是历史副本，不是现行契约。
    exclude: [...configDefaults.exclude, "e2e/**/*.spec.*", `${SCRATCH_DIR}/**`],
  },
});
