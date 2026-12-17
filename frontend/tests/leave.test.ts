import { describe, expect, it } from "vitest";
import { guardLeave, mayLeave, unsavedQuestion } from "../src/lib/leave";

describe("leave guard", () => {
  it("allows leaving without a guard, else asks it", () => {
    expect(mayLeave()).toBe(true);
    const off = guardLeave(() => false);
    expect(mayLeave()).toBe(false);
    off();
    expect(mayLeave()).toBe(true);
  });

  it("a closed screen doesn't remove the next screen's guard", () => {
    const offOld = guardLeave(() => true);
    const offNew = guardLeave(() => false);
    offOld();
    expect(mayLeave()).toBe(false);
    offNew();
  });

  it("says what would be lost", () => {
    expect(unsavedQuestion(0, false)).toBeNull();
    expect(unsavedQuestion(1, false)).toBe("1 change isn't saved yet. Leave and lose it?");
    expect(unsavedQuestion(2, true)).toBe(
      "2 changes aren't saved yet. The open card has unsaved text. Leave and lose it?",
    );
  });
});
