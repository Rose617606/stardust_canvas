import { describe, expect, it } from "vitest";

import {
  CANVAS_BASE_VERSION_HEADER,
  CANVAS_VERSION_HEADER,
  WORKSPACE_GENERATION_HEADER,
  WORKSPACE_INSTANCE_HEADER,
  WRITER_REVISION_HEADER,
} from "./constants";

describe("画布线协议头", () => {
  it("五根自有头逐字冻结", () => {
    // 前 1 根：writer-revision 头（同款常量名）。
    expect(WRITER_REVISION_HEADER).toBe("x-stardust-canvas-writer-revision");
    // 后 2 根：我方延伸的版本凭证头（裁定 #18／#21①）。
    expect(CANVAS_VERSION_HEADER).toBe("x-stardust-canvas-version");
    expect(CANVAS_BASE_VERSION_HEADER).toBe("x-stardust-canvas-base-version");
    // workspace 两根：照 `src/server/app.py` 的 `create_app` 的写者栅栏头。
    expect(WORKSPACE_INSTANCE_HEADER).toBe("x-stardust-workspace-instance");
    expect(WORKSPACE_GENERATION_HEADER).toBe("x-stardust-workspace-generation");
  });
});
