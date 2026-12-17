// The 8-colour palette (backend boards/models.py COLORS). Columns pick one; tags get one
// from a hash of their name (plan §0 "Tags": no Tag table). The values, light and dark, are
// in src/theme.css.

export const PALETTE = {
  red: "var(--c-red)",
  yellow: "var(--c-yellow)",
  blue: "var(--c-blue)",
  green: "var(--c-green)",
  purple: "var(--c-purple)",
  orange: "var(--c-orange)",
  pink: "var(--c-pink)",
  gray: "var(--c-gray)",
} as const;

export type ColorName = keyof typeof PALETTE;

export const COLOR_NAMES = Object.keys(PALETTE) as ColorName[];
const NAMES = COLOR_NAMES;

/** The colour after `name` in palette order (`s c` cycles through them). */
export function nextColor(name: string): ColorName {
  return COLOR_NAMES[(COLOR_NAMES.indexOf(name as ColorName) + 1) % COLOR_NAMES.length];
}

export function colorOf(name: string): string {
  return PALETTE[name as ColorName] ?? PALETTE.gray;
}

/** FNV-1a over the tag name → a palette colour name; stable across clients. */
function tagColorName(tag: string): ColorName {
  let h = 0x811c9dc5;
  for (let i = 0; i < tag.length; i++) {
    h ^= tag.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return NAMES[(h >>> 0) % NAMES.length];
}

/** The background of a tag pill. */
export function tagColor(tag: string): string {
  return PALETTE[tagColorName(tag)];
}

/** The text that is readable on `tagColor(tag)`. */
export function tagTextColor(tag: string): string {
  return `var(--on-${tagColorName(tag)})`;
}
