import { expect, test, type APIRequestContext } from "@playwright/test";
import { mode, STATE } from "./helpers";

// Dashboard `T`: tokens for AI agents (design §3.8). The MCP protocol and tools are
// covered by backend/tests/api/test_mcp.py; this checks the keyboard flow end to end.

const password = process.env.ADMIN_PASSWORD ?? "change-me-too";

test.use({ storageState: STATE });

async function ping(request: APIRequestContext, token: string): Promise<number> {
  const r = await request.post("/api/mcp", {
    headers: { Authorization: `Bearer ${token}` },
    data: { jsonrpc: "2.0", id: 1, method: "ping" },
  });
  return r.status();
}

test("T creates a token shown once, which an agent can use until it is revoked", async ({
  page,
}) => {
  const name = `e2e agent ${Date.now()}`;
  await page.goto("/");
  await expect(mode(page)).toHaveText("-- DASHBOARD --");

  await page.keyboard.press("T");
  const dialog = page.getByRole("dialog", { name: "Agent tokens" });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("a");
  await page.keyboard.type(name);
  await page.keyboard.press("Enter");

  // Your password, so a stolen session can't make one. A wrong one can be corrected.
  const prompt = page.getByRole("dialog", { name: "Your password" });
  await expect(prompt.locator("input")).toBeFocused();
  await expect(prompt.locator("input")).toHaveAttribute("type", "password");
  await page.keyboard.type("not my password");
  await page.keyboard.press("Enter");
  await expect(prompt.getByRole("alert")).toHaveText("current password is wrong");
  await prompt.locator("input").fill(password);
  await page.keyboard.press("Enter");
  await expect(prompt).toBeHidden();

  const command = dialog.getByTestId("token-command");
  await expect(command).toContainText("/api/mcp");
  const token = /Bearer (vwk_[\w-]+)/.exec((await command.textContent()) ?? "")![1];
  expect(await ping(page.request, token)).toBe(200);

  const item = dialog.locator(`[data-token="${name}"]`);
  await expect(item).toHaveAttribute("aria-selected", "true");

  // Closed and opened again: the secret is gone, the token is still listed.
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(mode(page)).toHaveText("-- DASHBOARD --");
  await page.keyboard.press("T");
  await expect(item).toBeVisible();
  await expect(dialog.getByTestId("token-command")).toBeHidden();

  // Revoke it: select it, d, y to confirm.
  const names = await dialog
    .locator("[data-token]")
    .evaluateAll((els) => els.map((e) => e.getAttribute("data-token")));
  for (let i = 0; i < names.indexOf(name); i++) await page.keyboard.press("j");
  await expect(item).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("d");
  await page.keyboard.press("y");
  await expect(item).toBeHidden();
  expect(await ping(page.request, token)).toBe(401);
});
