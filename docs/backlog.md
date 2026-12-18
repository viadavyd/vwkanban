# Backlog

One line per item: `- [ ] <title> — <one-line why or scope>`. When you take an item,
change its box to `[~]`. When the PR is merged, move it to Done with the PR number.
Bugs go under Bugs. `/feature` and `/fix` read and update this file.

## Bugs
(none known)

## Next (small, high value; in priority order)
(empty: pick from Later)

## Later (bigger or needs a design decision first)
- [ ] OAuth login — schema ready: nullable `password_hash`, `user_identities` table to add
- [ ] 3-way text merge / CRDT for descriptions
- [ ] Multi-worker fan-out via `LISTEN/NOTIFY`
- [ ] Nesting deeper than 1
- [ ] Tag table with custom colours
- [ ] CSV replace mode
- [ ] Purge job for old soft-deleted cards
- [ ] Bundle- and image-size CI gates; automated fresh-VPS CI job
- [ ] Mobile layout · i18n

## Done
- MVP M0–M7 (PRs #1–#11), 2026-11-22
- Due date with an optional time (`YYYY-MM-DD HH:MM`) (PR #13), 2026-11-22
- Agent instructions for any AI client: `AGENTS.md` and the `resume`, `new-op`, `new-key`, `migration` skills (PR #14), 2026-12-11
- Unsent edits no longer lost silently when leaving a board or closing the tab (PR #15), 2026-12-17
- Sockets of revoked or expired sessions are closed within 30 s; an undo no longer gets stuck if the connection drops before the ack (PR #16), 2026-12-17
- Board keys: counts (`3j`, `5G`), `gg`, `G`, redo `Ctrl+r`, paste above `P` (PR #16), 2026-12-17
- Dark mode, following the system setting (PR #16), 2026-12-17
- Removed the M0 vim spike; the app e2e covers its cases (PR #16), 2026-12-17
- Accounts: change your own password (`P` on the dashboard); `vwk user remove` / `enable` with board handover (PR #16), 2026-12-17
- Search on the board: `/`, `n`, `N` (PR #16), 2026-12-17
- Activity history (`U` on the board) and child reorder (`J` / `K` in a card) (PR #17), 2026-12-17
- Offline queue: unsent changes stay in the browser and are sent when the board is opened again (PR #18), 2026-12-17
- Read-only members: `r` in the members list switches editor / viewer (PR #18), 2026-12-17
- System clipboard in text fields: `"+y`, `"+d`, `"+p`, `Ctrl+r +` (PR #19), 2026-12-17
- HTTPS with an automatic certificate: `compose.https.yaml` (PR #20), 2026-12-17
- HTTPS stops with a clear message when `PUBLIC_URL` is `http://` (PR #21), 2026-12-18
- Shared cursors: see which card each other member has selected (PR #23), 2026-12-18
- MCP for AI agents: `/api/mcp` with personal tokens (dashboard `T`, `vwk token`) (PR #25), 2026-12-18
- The project's cards live in `docs/board.csv`: `vwk board export|import --replace|create|list`, the `/board` skill, live updates from the CLI; local stack over plain HTTP, `.mcp.json` from env (PR #27), 2026-12-18
