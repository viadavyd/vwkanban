import { describe, expect, it } from "vitest";
import { guardLeave, keptNotice, mayLeave, unsavedQuestion } from "../src/lib/leave";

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

  it("passes on the notice of a screen that may close", () => {
    const off = guardLeave(() => "kept");
    expect(mayLeave()).toBe("kept");
    off();
  });

  it("says what is kept", () => {
    expect(keptNotice(1)).toBe(
      "1 change is kept in this browser; it is sent when you open the board again",
    );
    expect(keptNotice(2)).toBe(
      "2 changes are kept in this browser; they are sent when you open the board again",
    );
  });

  it("says what would be lost", () => {
    expect(unsavedQuestion(0, false)).toBeNull();
    expect(unsavedQuestion(1, false)).toBe("1 change isn't saved yet. Leave and lose it?");
    expect(unsavedQuestion(2, true)).toBe(
      "2 changes aren't saved yet. The open card has unsaved text. Leave and lose it?",
    );
  });
});
