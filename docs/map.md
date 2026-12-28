# Code map

Find your area below and read only the files it lists. Each area gives its files, the
rules that are easy to break, and the tests that cover it. Behaviour lives in
`docs/design.md` (§N).

## Auth: login, sessions, users (design §3.1)
- **Backend:** `backend/vwkanban/auth/`:
  - `routes.py`: the login, signup, logout, password and me endpoints
  - `sessions.py`: the cookie token, stored as sha256
  - `attempts.py`: counts password checks per account; `confirm_password` asks a logged-in user
    again (password change, new token)
  - `passwords.py`: argon2 in the thread pool, limited to 2
  - `origin.py`: CSRF; `origin_allowed` is reused by the WS
  - `bootstrap.py`: the admin from `.env`
  - `users.py` (`lock_user`: the row lock and the disabled check), `validation.py`
  - `deps.py`: the current user
  - also `cli.py` (`vwk user`) and `config.py` (`PUBLIC_URL` → secure cookies)
- **Frontend:** `routes/Login.svelte`, `components/PasswordOverlay.svelte` (dashboard `P`),
  `lib/password.ts`, `lib/api/auth.ts`
- **Rules:**
  - A route that checks a password belongs in the rate limit in `docker/nginx.conf`.
  - Logging in and changing a password both hold `users.py::lock_user`.
  - Every state-changing `/api` request is Origin-checked, which `main.py` sets up through
    the router dependency.
  - Hashing never runs on the event loop.
- **Tests:** `tests/api/test_auth.py`, `test_bootstrap.py`, `test_cli.py`,
  `tests/unit/test_passwords.py`, `tests/ws/test_password.py`,
  `frontend/tests/password.test.ts`, `e2e/app/login.spec.ts`, `password.spec.ts`

## Boards, dashboard, members (design §3.1)
- **Backend:** `backend/vwkanban/boards/`:
  - `routes.py`: CRUD; it also seeds the columns
  - `summary.py`: the dashboard tiles
  - `members.py`: list, add, remove, and the editor / viewer switch
  - `handover.py`: `vwk user remove` (disable a user, pass on their boards; design §3.7)
  - `big.py`: answers with a whole board, one at a time (design §3.1 Limits)
  - `deps.py`: `require_member` / `require_owner`, `lock_membership`, `refuse_viewer`
  - `models.py` (the whole schema), `schemas.py`
- **Frontend:** `routes/Dashboard.svelte`, `components/BoardTile.svelte`,
  `components/MembersOverlay.svelte`, `lib/keys/grid.ts`, `lib/api/boards.ts`
- **Rules:**
  - Every `/boards/{board_id}*` route uses `require_member` (or `require_owner`).
    Non-members get 404, editors get 403 on owner-only routes, and viewers on every write.
  - Anything that changes who is on a board takes `lock_user(share=True)` for a user it
    adds, then `lock_membership`, in that order (so it can't race `vwk user remove`).
    A role change takes `sync/ops.py::board_lock` before them.
  - A new way to write a board's content calls `refuse_viewer` with the role read under the
    board lock.
  - Add each new route to `tests/api/test_boards.py::BOARD_ROUTES`. A guard test fails on
    any route that's missing.
- **Tests:** `tests/api/test_boards.py`, `test_members.py`, `test_handover.py`, `test_board_schema.py`,
  `tests/ws/test_members.py`, `e2e/app/dashboard.spec.ts`, `viewer.spec.ts`

## MCP for AI agents (design §3.8)
- **Backend:**
  - `mcp/server.py`: `POST /api/mcp`, the JSON-RPC dispatch, bearer auth, the Origin check
  - `limit.py`: the per-token rate limit on tool calls
  - `mcp/tools.py`: one pydantic args model (its `inputSchema`) and one function per tool
  - `auth/tokens.py`: the tokens (sha256 in `api_tokens`) and `/api/auth/tokens`
  - `cli.py`: `vwk token create|list|revoke`
- **Frontend:** `components/TokensOverlay.svelte` (dashboard `T`), `lib/api/auth.ts`
- **Rules:**
  - A write tool builds an op and calls `apply_op`; never write cards from a tool.
  - A tool error the agent can fix is a result with `isError`, not a JSON-RPC error.
  - The endpoint never reads the session cookie; token routes never accept a token.
- **Tests:** `tests/api/test_mcp.py`, `tests/unit/test_limit.py`, `tests/ws/test_mcp.py`, `tests/api/test_cli.py`,
  `frontend/tests/keymap.test.ts`, `e2e/app/tokens.spec.ts`

## Ops and the apply pipeline (design §3.2, §3.3)
- **Backend:** `backend/vwkanban/sync/`:
  - `ops.py`: `apply_op` and `apply_import`; the only writer of cards and statuses
  - `schemas.py`: one model per op kind, `extra="forbid"`
  - `fracindex.py`: `key_between`, the only source of positions
  - `routes.py`: `POST /ops`
  - `models.py`: board_events
  - `history.py`: `GET /history`, the log as compact rows for the `U` overlay
- **Rules:**
  - Never write cards or statuses from a route.
  - A reject is the error envelope plus `op_id` and `current`, and consumes no seq.
  - Every written field updates `field_meta`. The checks are `_Ctx.stale` (text conflict)
    and `_Ctx.undo_check`.
  - Ids are client UUIDv7. Positions and numbers are assigned by the server.
  - **A new op kind needs:**
    - a schema in `sync/schemas.py`
    - an apply branch in `ops.py`
    - a builder and inverse in `frontend/src/lib/sync/ops.ts::inverseOf`
    - a multi-client test in `tests/ws/`
- **Tests:** `tests/api/test_ops*.py`, `test_history.py`, `tests/unit/test_fracindex.py`, `tests/ws/test_walkthroughs.py`

## Real time: WS, hub, presence (design §3.2, §3.4)
- **Backend:**
  - `sync/ws.py`: the handshake checks, in this order: Origin 4400 → session 4401 →
    board 4404 → member 4403. It answers `hello` under the board lock. `watch_sessions`
    (started in `main.py`) closes sockets whose session was revoked or expired.
  - `sync/hub.py`: one outbound queue per socket, never awaited under the lock.
- **Frontend:**
  - `lib/sync/socket.ts`: reconnect and pipelined sends
  - `lib/sync/queue.ts`: the offline queue, pending ops in `localStorage` per user, board and
    tab. `store.ts` decides what goes in and sends what it restores.
  - `lib/sync/store.ts`: `BoardStore`, which holds confirmed + pending; `view.kids` holds
    children; `submit()` resolves with the ack or reject; `undo()` / `redo()`
  - `lib/sync/cursors.ts`: shared cursors, ours throttled out and the others' kept per tab;
    `CardTile.svelte` shows them
  - `components/TopBar.svelte`: presence and the sync dot
- **Rules:**
  - Events apply strictly in seq order; a gap waits 1 s, then the client resyncs.
  - Resends keep their `op_id`.
  - Every change of `pending` in `store.ts` sets `unstored`, so `refresh()` stores the queue
    before anything is sent. A new op kind needs its fields in `ops.ts::writesOf`.
  - Logout, board delete, member removal and a dead session close the affected sockets.
  - Every realtime change needs a multi-client test.
- **Tests:** `tests/ws/test_ws.py` (incl. cursors), `test_sessions.py`, `test_storm.py`, `test_latency.py`,
  `frontend/tests/store.test.ts`, `offline.test.ts` (restore, against a fake server),
  `queue.test.ts`, `socket.test.ts`, `cursors.test.ts`, `e2e/app/realtime.spec.ts`, `offline-queue.spec.ts`

## Board view and board keys (design §4.3, §4.4)
- **Frontend:**
  - `routes/Board.svelte`: board actions, CSV and overlays
  - `components/Column.svelte`, `CardTile.svelte`
  - `lib/keys/board.ts`: selection movement
  - `lib/keys/search.ts`: matching and `n` / `N` (pure); `components/SearchBar.svelte`: the
    `/` line
  - `components/HistoryOverlay.svelte`: the `U` list; `lib/history.ts`: the sentence for
    each event and the card `Enter` opens (pure). A new op kind needs a sentence there.
  - `lib/sync/register.ts`: `y`, `d`, the x mark, and the text of refused changes
  - `lib/colors.ts`: matches the backend `COLORS`
  - `src/theme.css`: every colour of the app, light and dark. Components use its variables,
    never a hex value (`theme.test.ts` checks the contrast).
  - `lib/title.ts`: whether the text typed to delete a board is its title
  - `lib/leave.ts`: the guard that asks before work is lost, and the notice about what is kept (also used by `App.svelte`)
- **Undo:** `submit()` pushes `inverseOf(op)`, and `undo()` sends it with `undo: true`
  and `base_seq` set to the seq the original op got. `redo()` undoes the undo the same way
  (`redoOf(op)`).
- **Tests:** `frontend/tests/board-nav.test.ts`, `search.test.ts`, `history.test.ts`,
  `register.test.ts`,
  `ops.test.ts`, `leave.test.ts`, `e2e/app/board.spec.ts`, `board-ops.spec.ts`, `board-perf.spec.ts`,
  `search.spec.ts`, `history.spec.ts`, `unsaved.spec.ts`

## Card mode and vim fields (design §4.2)
- **Frontend:**
  - `components/CardView.svelte`
  - `lib/editor/VimField.svelte`: pushes the `field` mode
  - `lib/editor/bridge.ts::shouldLeaveField`
  - `lib/editor/session.ts::FieldSession`: the frozen `base_seq`, `:w!`, `:e!`
  - `lib/editor/vim.ts`: the only CodeMirror import
  - `lib/editor/clipboard.ts`: reading and writing the system clipboard (`"+`); `vim.ts` wires it
  - `lib/editor/load.ts`: the dynamic `import()`
- **Rules:**
  - Keep CodeMirror out of the entry chunk; `npm run size` checks it.
  - Push the `card` and `field` modes during component init, not in `$effect`.
  - Keys typed while the editor loads are queued and replayed.
  - Never lose text: an unsaved draft goes to the register.
- **Tests:** `frontend/tests/session.test.ts`, `bridge.test.ts`, `clipboard.test.ts`,
  `tests/ws/test_card_mode.py`, `e2e/app/clipboard.spec.ts`,
  `e2e/app/card-mode.spec.ts` (the `vim:` tests also run in Firefox), `card-realtime.spec.ts`

## Keys and modes (design §4.2, §4.3)
- **Frontend:**
  - `lib/keys/keymap.ts`: every key, with help text. `HELP_SECTIONS` / `helpRows()` and
    `EX_COMMANDS` are here too.
  - `lib/keys/dispatch.ts`: the single capture-phase listener and `pushMode()`
  - `lib/keys/access.ts`: the actions a viewer is refused, per screen
  - `components/HelpOverlay.svelte`
- **Rules:**
  - Keys are defined only in keymap.ts. Never add another `keydown` listener.
  - `Esc` / `Ctrl+C` go back exactly one level.
  - A new mode or overlay must go into `HELP_SECTIONS` for every screen that opens it.
  - A new board or card action goes into `CHANGES` in access.ts if it changes the board, else
    into the reading list of `access.test.ts` (which fails until it is in one).
- **Tests:** `frontend/tests/keymap.test.ts` (uniqueness and help coverage),
  `access.test.ts`, `dispatch.test.ts`, `e2e/app/help.spec.ts`

## CSV (design §3.6)
- **Backend:** `backend/vwkanban/csvio/`:
  - `routes.py`
  - `export.py`
  - `import_.py::parse`: pure; runs in the thread pool and reports every bad row
  - `format.py`: the headers and the formula escape
  - The write path is `sync/ops.py::apply_import` (append, or `_replace_rows`).
  - `cli.py`: `vwk board list|create|export|import [--replace]`
  - `sync/notify.py`: broadcasts events the CLI wrote (Postgres `NOTIFY`)
- **Frontend:** `routes/Board.svelte` (`exportCsv`, `pickCsv`, `picked`, `confirmImport`)
- **The repo's board:** `docs/board.csv`, synced by `.claude/skills/board/SKILL.md`
- **Rules:**
  - Clients never apply `board.import`; they resync instead.
  - Every CSV change needs an export → import round-trip test.
- **Tests:** `tests/csv/` (`test_replace.py`: the CLI), `tests/unit/test_csv_*.py`,
  `tests/ws/test_csv.py`, `e2e/app/csv.spec.ts`

## DB and migrations
- **Location:** `backend/migrations/versions/000N_*.py`; the models live in each package's
  `models.py`.
- **Rules:**
  - Migrations are additive.
  - Never edit an applied migration. Create a new one with
    `uv run alembic revision --autogenerate -m "..."`.
  - The app runs `upgrade head` on start.

## Deploy, CI, perf
- `compose.https.yaml`, `docker/Caddyfile`, `docker/real-ip.conf`: optional HTTPS; tested by
  `scripts/deploy-check.sh --https`
- `compose.yaml`, `docker/{app,web}.Dockerfile`, `.env.example`
- `docker/nginx.conf`, with `proxy-app.conf` (every location that proxies to the app includes
  it) and `security-headers.conf` (CSP and others; a location with its own `add_header` must
  include it again)
- `.github/workflows/ci.yml`: backend, frontend, the smoke test plus deploy-check, e2e, and
  publishing the images
- `scripts/`:
  - `dev-db.sh`
  - `check.sh`: the fast local gate
  - `e2e.sh`
  - `perf.sh`, `deploy-check.sh`, `mem-check.py`
  - also `Makefile`, `frontend/scripts/bundle-size.mjs`
- `README.md` is the user-facing deploy guide. Every command in it must have been run as
  written.

## Agent instructions and skills
- `AGENTS.md`: the rules and workflow for every AI agent; `CLAUDE.md` only imports it.
- `.claude/skills/<name>/SKILL.md`: `resume`, `feature`, `fix`, `new-op`, `new-key`,
  `migration`. The index is in `AGENTS.md`; update it when you add or rename a skill.
- **Rule:** when a recipe in a skill stops matching the code (a file moved, a function was
  renamed), fix the skill in the same PR.
