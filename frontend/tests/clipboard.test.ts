import { describe, expect, it, vi } from "vitest";
import {
  EMPTY,
  NO_READ,
  READ_REFUSED,
  readClipboard,
  toClip,
  writeClipboard,
} from "../src/lib/editor/clipboard";

const refuse = () => Promise.reject(new DOMException("no", "NotAllowedError"));

describe("writeClipboard", () => {
  it("uses the Clipboard API where there is one", async () => {
    const legacyCopy = vi.fn(() => true);
    const writeText = vi.fn(async () => {});
    expect(await writeClipboard("a", { api: { writeText }, legacyCopy })).toBe(true);
    expect(writeText).toHaveBeenCalledWith("a");
    expect(legacyCopy).not.toHaveBeenCalled();
  });

  it("copies the old way without https, still within the key press", () => {
    const legacyCopy = vi.fn(() => true);
    void writeClipboard("a", { api: undefined, legacyCopy });
    expect(legacyCopy).toHaveBeenCalledWith("a"); // not after an await
  });

  it("tries the old way after a refusal, and says if that fails too", async () => {
    const api = { writeText: refuse };
    expect(await writeClipboard("a", { api, legacyCopy: () => true })).toBe(true);
    expect(await writeClipboard("a", { api, legacyCopy: () => false })).toBe(false);
  });
});

describe("readClipboard", () => {
  const read = (text: string) => readClipboard({ api: { readText: async () => text } });
  it("gives the text with plain line breaks, or the reason there is none", async () => {
    expect(await read("a\r\nb\rc")).toEqual({ text: "a\nb\nc" });
    expect(await read("")).toEqual({ error: EMPTY });
    expect(await readClipboard({ api: undefined })).toEqual({ error: NO_READ });
    expect(await readClipboard({ api: { readText: refuse } })).toEqual({ error: READ_REFUSED });
  });
});

describe("toClip", () => {
  const last = { text: "ab\ncd", linewise: false, blockwise: true };
  it("keeps the shape of our own copy; other text is lines if it ends with a break", () => {
    expect(toClip("ab\ncd", last, false)).toBe(last);
    expect(toClip("x\n", last, false)).toEqual({ text: "x\n", linewise: true, blockwise: false });
    expect(toClip("x\ny", null, false).linewise).toBe(false);
  });
  it("pastes no lines into a single-line field", () => {
    const line = { text: "x\n", linewise: true, blockwise: false };
    expect(toClip("x\n", line, true)).toEqual({ text: "x", linewise: false, blockwise: false });
  });
});
