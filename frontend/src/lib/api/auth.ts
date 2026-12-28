import { ApiError, request } from "./client";

export interface User {
  id: string;
  username: string;
}

export interface AuthConfig {
  signup_enabled: boolean;
}

export const getAuthConfig = () => request<AuthConfig>("GET", "/auth/config");

export const login = (username: string, password: string) =>
  request<User>("POST", "/auth/login", { username, password });

export const signup = (username: string, password: string) =>
  request<User>("POST", "/auth/signup", { username, password });

export const logout = () => request<void>("POST", "/auth/logout");

/** Changes your own password: your other sessions end and your agent tokens are revoked;
 * this browser gets a new session (a new cookie). */
export const changePassword = (current_password: string, new_password: string) =>
  request<void>("POST", "/auth/password", { current_password, new_password });

/** The logged-in user, or null when there is no valid session. */
export async function me(): Promise<User | null> {
  try {
    return await request<User>("GET", "/auth/me");
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) return null;
    throw e;
  }
}

/** A personal token for AI agents (the MCP endpoint, `/api/mcp`); acts as you. */
export interface ApiToken {
  id: string;
  name: string;
  created_at: string;
  last_used_at: string | null;
}

export const listTokens = () => request<ApiToken[]>("GET", "/auth/tokens");

/** `password` is your own. The secret `token` is returned only here, once. */
export const createToken = (name: string, password: string) =>
  request<ApiToken & { token: string }>("POST", "/auth/tokens", { name, password });

export const revokeToken = (id: string) => request<void>("DELETE", `/auth/tokens/${id}`);

/** The command that connects Claude Code to this server's MCP endpoint with `token`. */
export function mcpSetupCommand(origin: string, token: string): string {
  return (
    `claude mcp add --transport http vwkanban ${origin}/api/mcp ` +
    `--header "Authorization: Bearer ${token}"`
  );
}
