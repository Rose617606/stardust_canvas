import { describe, expect, it } from "vitest";

import {
  CANVAS_WRITER_REVISIONS_PER_MS,
  HEADER_HIDE_ZOOM_THRESHOLD,
  NODE_HEADERS_HIDDEN_CLASS,
} from "./constants";

describe("画布常量", () => {
  it("写者序号、节点头隐藏阈值与 CSS 类名取值固定", () => {
    expect(CANVAS_WRITER_REVISIONS_PER_MS).toBe(1000);
    expect(HEADER_HIDE_ZOOM_THRESHOLD).toBe(0.15);
    expect(NODE_HEADERS_HIDDEN_CLASS).toBe("canvas-node-headers-hidden");
  });
});
