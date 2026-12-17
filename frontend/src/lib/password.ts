// The checks the change-password overlay makes before it asks the server (same length
// rules as backend auth/validation.py, which has the last word).

export const PASSWORD_MIN = 8;
export const PASSWORD_MAX = 1024;

export type PasswordField = "current" | "next" | "repeat";

/** What's wrong, and the field to fix; null when the form can be sent. */
export function checkPasswordForm(
  current: string,
  next: string,
  repeat: string,
): { field: PasswordField; message: string } | null {
  if (!current) return { field: "current", message: "Enter your current password" };
  const length = [...next].length; // code points, as the server counts
  if (length < PASSWORD_MIN || length > PASSWORD_MAX)
    return {
      field: "next",
      message: `The new password must be ${PASSWORD_MIN}-${PASSWORD_MAX} characters`,
    };
  if (next !== repeat) return { field: "repeat", message: "The new passwords don't match" };
  return null;
}
