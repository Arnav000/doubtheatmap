import { describe, expect, it } from "vitest";
import { armFor, iou, latestPerRegion, sameRegion } from "@/lib/pilot";

const HOTSPOT = "00000000-0000-4000-8000-0000000000a1";
const participant = (n: number) => `00000000-0000-4000-8000-00000000000${n}`;

describe("armFor", () => {
  // The same vectors are pinned in services/ai/tests/test_pilot.py, so the
  // analysis recomputes exactly the arm the web app assigned.
  it.each([
    [1, "treatment"],
    [2, "treatment"],
    [3, "control"],
    [4, "treatment"],
    [5, "control"],
  ] as const)("participant %i is in %s", (n, arm) => {
    expect(armFor(participant(n), HOTSPOT)).toBe(arm);
  });

  it("ignores letter case in the ids", () => {
    expect(armFor(participant(3).toUpperCase(), HOTSPOT.toUpperCase())).toBe("control");
  });

  it("splits a large group roughly in half", () => {
    const arms = Array.from({ length: 2000 }, () => armFor(crypto.randomUUID(), HOTSPOT));
    const treated = arms.filter((a) => a === "treatment").length;
    expect(treated).toBeGreaterThan(900);
    expect(treated).toBeLessThan(1100);
  });
});

describe("regions", () => {
  const a = { x: 0.1, y: 0.1, w: 0.2, h: 0.2 };

  it("measures overlap", () => {
    expect(iou(a, a)).toBeCloseTo(1);
    expect(iou(a, { x: 0.5, y: 0.5, w: 0.1, h: 0.1 })).toBe(0);
    expect(iou(a, { x: 0.2, y: 0.1, w: 0.2, h: 0.2 })).toBeCloseTo(1 / 3);
  });

  it("treats half or more overlap as one region", () => {
    expect(sameRegion(a, { x: 0.12, y: 0.1, w: 0.2, h: 0.2 })).toBe(true);
    expect(sameRegion(a, { x: 0.2, y: 0.1, w: 0.2, h: 0.2 })).toBe(false);
  });

  it("keeps the newest item per region and slide", () => {
    const items = [
      { id: "new", slideNumber: 1, bbox: a },
      { id: "old", slideNumber: 1, bbox: { ...a, x: 0.11 } },
      { id: "elsewhere", slideNumber: 1, bbox: { ...a, x: 0.6 } },
      { id: "other-slide", slideNumber: 2, bbox: a },
    ];
    expect(latestPerRegion(items).map((i) => i.id)).toEqual(["new", "elsewhere", "other-slide"]);
  });
});
