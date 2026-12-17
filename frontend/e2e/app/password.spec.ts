import { expect, test } from "@playwright/test";
import { mode, STATE } from "./helpers";

// Only what stays in the browser: the other specs share this user's password and session,
// and the route shares the login rate limit, so nothing here may reach the server
// (backend/tests/api/test_auth.py and tests/ws/test_password.py cover the change itself).

test.use({ storageState: STATE });

test("P opens the change password overlay: keyboard only, validated, Esc closes it", async ({
  page,
}) => {
  const sent: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/auth/password")) sent.push(r.url());
  });
  await page.goto("/");
  await expect(mode(page)).toHaveText("-- DASHBOARD --");

  await page.keyboard.press("P");
  const dialog = page.getByRole("dialog", { name: "Change password" });
  const alert = dialog.getByRole("alert");
  const current = dialog.getByLabel("Current password");
  const next = dialog.getByLabel("New password", { exact: true });
  const repeat = dialog.getByLabel("Repeat new password");
  await expect(current).toBeFocused();

  await page.keyboard.press("Enter");
  await expect(alert).toHaveText("Enter your current password");
  await page.keyboard.type("not-my-password?"); // `?` and letters are text here, not keys
  await expect(current).toHaveValue("not-my-password?");

  await page.keyboard.press("Tab");
  await expect(next).toBeFocused();
  await page.keyboard.type("short");
  await page.keyboard.press("Enter");
  await expect(alert).toHaveText("The new password must be 8-1024 characters");
  await expect(next).toBeFocused(); // selected, so typing replaces it
  await page.keyboard.type("long-enough-1");

  await page.keyboard.press("Tab");
  await expect(repeat).toBeFocused();
  await page.keyboard.type("long-enough-2");
  await page.keyboard.press("Enter");
  await expect(alert).toHaveText("The new passwords don't match");
  await expect(repeat).toBeFocused();

  // One level: back on the dashboard, and nothing typed is kept.
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(mode(page)).toHaveText("-- DASHBOARD --");
  await page.keyboard.press("P");
  await expect(current).toHaveValue("");
  await page.keyboard.press("Control+c");
  await expect(dialog).toBeHidden();
  expect(sent).toEqual([]);
});
