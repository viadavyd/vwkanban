import { describe, expect, it } from "vitest";
import { COLOR_NAMES } from "../src/lib/colors";
import css from "../src/theme.css?raw";

type Theme = Record<string, string>;

const vars = (block: string): Theme =>
  Object.fromEntries([...block.matchAll(/--([\w-]+):\s*(#[0-9a-f]+)/g)].map((m) => [m[1], m[2]]));

const [lightCss, darkCss] = css.split("@media (prefers-color-scheme: dark)");
const light = vars(lightCss);
const dark = vars(darkCss);

function luminance(hex: string): number {
  const h = hex.length === 4 ? hex.replace(/[0-9a-f]/g, "$&$&") : hex;
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(h.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio. */
function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// [foreground, backgrounds it is used on]
const TEXT: [string, string[]][] = [
  ["text", ["bg", "surface", "highlight", "selection", "vim-cursor", "match"]],
  ["muted", ["bg", "surface", "highlight", "match"]],
  ["faint", ["surface", "highlight", "match"]],
  ["link", ["surface"]],
  ["error", ["bg", "surface"]],
  ["banner-text", ["banner-bg"]],
  ["ok", ["bg"]],
  ["warning", ["surface", "highlight"]],
  ["sync-live", ["surface"]],
  ["sync-wait", ["surface"]],
  ["surface", ["text"]], // the login button
  ...COLOR_NAMES.map((c): [string, string[]] => [`on-${c}`, [`c-${c}`]]),
];
const LINES: [string, string[]][] = [
  ["border", ["bg", "surface", "highlight", "match"]],
  ["border-soft", ["bg", "surface"]],
  ["selected", ["bg", "surface", "highlight"]],
  ["match-edge", ["surface", "match"]],
  ["focus", ["surface"]],
  ["vim-cursor", ["highlight"]],
  ...COLOR_NAMES.map((c): [string, string[]] => [`c-${c}`, ["surface"]]),
];
// Kept as they always looked in light: the column name carries the meaning, not the yellow,
// and the block cursor has readable text on it.
const LIGHT_EXCEPTIONS = ["c-yellow on surface", "vim-cursor on highlight"];

const failures = (theme: Theme, pairs: [string, string[]][], min: number) =>
  pairs
    .flatMap(([fg, bgs]) => bgs.map((bg) => ({ fg, bg, ratio: contrast(theme[fg], theme[bg]) })))
    .filter(({ ratio }) => !(ratio >= min))
    .map(({ fg, bg }) => `${fg} on ${bg}`);

describe("theme.css", () => {
  it("defines the same colours in both themes", () => {
    expect(Object.keys(dark)).toEqual(Object.keys(light));
  });

  it("keeps text at 4.5:1 or more", () => {
    expect(failures(light, TEXT, 4.5)).toEqual([]);
    expect(failures(dark, TEXT, 4.5)).toEqual([]);
  });

  it("keeps borders and cursors at 3:1 or more", () => {
    expect(failures(light, LINES, 3).sort()).toEqual(LIGHT_EXCEPTIONS);
    expect(failures(dark, LINES, 3)).toEqual([]);
  });
});
