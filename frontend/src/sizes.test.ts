import { describe, expect, it } from "vitest";
import { ROLES } from "./logic";
import { isFingerRole } from "./sizes";

describe("isFingerRole", () => {
  it("앱이 실제로 쓰는 손가락 역할 15개는 모두 손가락이다", () => {
    const fingers = ROLES.filter((r) => r !== "wrist");
    expect(fingers).toHaveLength(15);
    for (const role of fingers) expect(isFingerRole(role), role).toBe(true);
  });
  it("손목·팔·잘못된 이름은 손가락이 아니다", () => {
    for (const role of ["wrist", "clavicle", "deltoid", "upperarm", "forearm", "thumb0", "thumb4", "indexd", "index", "pinky10", "", null, undefined]) {
      expect(isFingerRole(role as string | null | undefined), String(role)).toBe(false);
    }
  });
});
