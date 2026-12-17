import { describe, expect, it } from "vitest";
import { checkPasswordForm } from "../src/lib/password";

describe("checkPasswordForm", () => {
  it("accepts a valid change", () => {
    expect(checkPasswordForm("old", "new-pass", "new-pass")).toBeNull();
  });

  it("points at the first field to fix", () => {
    expect(checkPasswordForm("", "", "")?.field).toBe("current");
    expect(checkPasswordForm("old", "short", "short")?.field).toBe("next");
    expect(checkPasswordForm("old", "x".repeat(1025), "x".repeat(1025))?.field).toBe("next");
    expect(checkPasswordForm("old", "new-pass", "new-pasS")?.field).toBe("repeat");
  });

  it("counts characters as the server does, and keeps spaces", () => {
    expect(checkPasswordForm("old", "😀😀😀😀", "😀😀😀😀")?.field).toBe("next"); // 4, not 8
    expect(checkPasswordForm("old", "new-pass ", "new-pass")?.field).toBe("repeat");
  });
});
