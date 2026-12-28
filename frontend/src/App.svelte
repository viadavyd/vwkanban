<script lang="ts">
  // Tiny history router: /login, / (dashboard) and /b/:id (board).
  import { getAuthConfig, me, type User } from "./lib/api/auth";
  import { installKeys } from "./lib/keys/dispatch";
  import { mayLeave } from "./lib/leave";
  import Board from "./routes/Board.svelte";
  import Dashboard from "./routes/Dashboard.svelte";
  import Login from "./routes/Login.svelte";

  const BOARD_PATH = /^\/b\/([0-9a-f-]{36})$/i;

  let path = $state(location.pathname);
  let user = $state<User | null>(null);
  let signupEnabled = $state(false);
  let ready = $state(false);
  let bootError = $state("");
  // The board we came back from, so the dashboard keeps it selected.
  let lastBoardId = $state<string | undefined>();
  // Shown on the dashboard: why the board closed on its own (removed from it, deleted), or
  // that it left unsent changes in the browser.
  let notice = $state("");

  const boardId = $derived(BOARD_PATH.exec(path)?.[1]);

  function navigate(to: string, replace = false) {
    if (location.pathname !== to) history[replace ? "replaceState" : "pushState"](null, "", to);
    path = to;
  }

  function route() {
    if (!user) navigate("/login", true);
    else if (path !== "/" && !BOARD_PATH.test(path)) navigate("/", true);
  }

  async function boot() {
    try {
      const [current, config] = await Promise.all([me(), getAuthConfig()]);
      user = current;
      signupEnabled = config.signup_enabled;
      route();
    } catch {
      bootError = "Cannot reach the server.";
    }
    ready = true;
  }

  // Who used this tab last. A page load clears what they left in memory (vim's registers,
  // for one), so another user can't paste it; the same user keeps it.
  let lastUserId = "";

  function onLoggedIn(u: User) {
    if (lastUserId && lastUserId !== u.id) return location.replace("/");
    user = u;
    navigate("/");
  }

  function onLoggedOut() {
    lastUserId = user?.id ?? lastUserId;
    user = null;
    lastBoardId = undefined;
    navigate("/login");
  }

  function openBoard(id: string) {
    notice = "";
    lastBoardId = id;
    navigate(`/b/${id}`);
  }

  function backToDashboard(why = "") {
    notice = why;
    lastBoardId = boardId ?? lastBoardId;
    navigate("/");
  }

  $effect(() => installKeys());

  $effect(() => {
    const onPop = () => {
      if (location.pathname !== path) {
        const may = mayLeave();
        if (may === false) {
          history.pushState(null, "", path); // stay: the board asks first
          return;
        }
        notice = may === true ? "" : may;
      }
      path = location.pathname;
      route();
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  });

  boot();
</script>

{#if !ready}
  <!-- booting -->
{:else if bootError}
  <p class="boot-error" role="alert">{bootError}</p>
{:else if !user || path === "/login"}
  <Login {signupEnabled} {onLoggedIn} />
{:else if boardId}
  {#key boardId}
    <Board id={boardId} {user} onback={backToDashboard} onloggedout={onLoggedOut} />
  {/key}
{:else}
  <Dashboard
    {user}
    initialSelected={lastBoardId}
    {notice}
    onopen={openBoard}
    onloggedout={onLoggedOut}
  />
{/if}

<style>
  :global(body) {
    margin: 0;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    background: var(--bg);
    color: var(--text);
  }
  .boot-error {
    padding: 1rem;
    color: var(--error);
  }
</style>
