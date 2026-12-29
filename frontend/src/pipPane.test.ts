import { describe, expect, it } from "vitest";
import { fitBox, resizeBox } from "./PipPane";

const A = 16 / 9;
const start = { x: 300, y: 200, w: 320 };

describe("floating video window", () => {
  it("grows and shrinks from every corner when dragged along one axis only", () => {
    for (const edge of ["nw", "ne", "sw", "se"]) {
      const ox = edge.includes("w") ? -1 : 1, oy = edge.includes("n") ? -1 : 1;
      expect(resizeBox(start, edge, 60 * ox, 0, A, 960, 710).w).toBeGreaterThan(start.w);
      expect(resizeBox(start, edge, -60 * ox, 0, A, 960, 710).w).toBeLessThan(start.w);
      expect(resizeBox(start, edge, 0, -60 * oy, A, 960, 710).w).toBeLessThan(start.w);
    }
  });
  it("stays inside a low area even with a portrait video", () => {
    const b = fitBox({ x: 500, y: 500, w: 400 }, 9 / 20, 920, 280);
    expect(b.w / (9 / 20)).toBeLessThanOrEqual(280);
    expect(b.x + b.w).toBeLessThanOrEqual(920);
    expect(b.y).toBe(0);
  });
});
