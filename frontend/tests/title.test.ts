import { describe, expect, it } from "vitest";
import { isTitle } from "../src/lib/title";

describe("isTitle: the title typed to delete a board", () => {
  it("takes the title as it looks on the screen", () => {
    expect(isTitle("Release plan", "Release plan")).toBe(true);
    expect(isTitle(" Release plan ", "Release  plan")).toBe(true);
    expect(isTitle("Мій план", "Мій план".normalize("NFD"))).toBe(true);
  });

  it("refuses anything else", () => {
    for (const typed of ["", " ", "y", "Release", "release plan", "Release plan 2"])
      expect(isTitle(typed, "Release plan"), typed).toBe(false);
  });
});
