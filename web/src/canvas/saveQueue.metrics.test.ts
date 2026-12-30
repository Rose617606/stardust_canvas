/** metrics 字段集的契约钉子。
 *
 * 读方（横幅、诊断、测试）直接按字段名读计数；字段集既不能少、也不能多出未登记项。
 * 本件把「8 个键、初值全 0」钉死——初值由字段名单生成，这张断言防名单与接口漂移。
 */

import { describe, expect, it } from "vitest";
import type { SaveCanvasFn } from "./saveQueue";
import { PersistSaveQueue } from "./saveQueue";

const EXPECTED_METRIC_KEYS = [
  "enqueued",
  "actualSaves",
  "superseded",
  "skippedNoop",
  "failedSaves",
  "maxDepth",
  "inFlight",
  "pending",
];

describe("PersistQueueMetrics 字段集", () => {
  it("新队列的 metrics 恰好 8 个键，且初值全 0", () => {
    const saveCanvas: SaveCanvasFn = async () => ({ ok: true });
    const queue = new PersistSaveQueue({ saveCanvas });
    const metrics = queue.getMetrics();

    expect(Object.keys(metrics).sort()).toEqual([...EXPECTED_METRIC_KEYS].sort());
    for (const key of EXPECTED_METRIC_KEYS) {
      expect(metrics[key as keyof typeof metrics]).toBe(0);
    }
  });
});
