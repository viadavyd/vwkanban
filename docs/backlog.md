# Backlog

One line per item: `- [ ] <title> — <one-line why or scope>`. When you take an item,
change its box to `[~]`. When the PR is merged, move it to Done with the PR number.
Bugs go under Bugs. `/feature` and `/fix` read and update this file.

## Bugs
(none known)

## Next (small, high value; in priority order)
- [ ] Search `/` on the board — decided: jump like vim: all cards stay visible, matches are highlighted, `n` / `N` go to the next / previous match
- [ ] Change your own password in the app — today only `vwk user passwd`; decided: the current browser stays logged in, all other sessions end
- [ ] Disable or remove a user (`vwk user`) — decided: each board they own passes to its earliest-added member (new join date on `board_members`; members from before it sort by username). Refuse, listing the boards, if one has no other member. Keep the user's row, disabled: cards and events reference it
- [ ] Activity / history UI — the data is already in `board_events` (the last 10,000 per board)
- [ ] Child reorder in card mode — a `card.move` with `parent_id` (keys to decide)

## Later (bigger or needs a design decision first)
- [ ] OAuth login — schema ready: nullable `password_hash`, `user_identities` table to add
- [ ] Viewer (read-only) role
- [ ] System-clipboard register `"+`
- [ ] 3-way text merge / CRDT for descriptions
- [ ] Multi-worker fan-out via `LISTEN/NOTIFY`
- [ ] Nesting deeper than 1
- [ ] Tag table with custom colours
- [ ] Shared cursors (who has which card selected)
- [ ] CSV replace mode
- [ ] Purge job for old soft-deleted cards
- [ ] Automatic TLS service in compose
- [ ] Bundle- and image-size CI gates; automated fresh-VPS CI job
- [ ] Persistent offline queue
- [ ] Mobile layout · i18n

## Done
- MVP M0–M7 (PRs #1–#11), 2026-11-22
- Due date with an optional time (`YYYY-MM-DD HH:MM`) (PR #13), 2026-11-22
- Agent instructions for any AI client: `AGENTS.md` and the `resume`, `new-op`, `new-key`, `migration` skills (PR #14), 2026-12-11
- Unsent edits no longer lost silently when leaving a board or closing the tab (PR #15), 2026-12-17
- Sockets of revoked or expired sessions are closed within 30 s; an undo no longer gets stuck if the connection drops before the ack (this batch), 2026-12-17
- Board keys: counts (`3j`, `5G`), `gg`, `G`, redo `Ctrl+r`, paste above `P` (this batch), 2026-12-17
- Dark mode, following the system setting (this batch), 2026-12-17
- Removed the M0 vim spike; the app e2e covers its cases (this batch), 2026-12-17
