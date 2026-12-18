---
name: board
description: Sync this repo's kanban board (VWKanban, on the local Docker stack) with docs/board.csv, the file that is the source of truth for the project's cards. Use when the user types /board, asks to show, add, move, close or edit cards or tasks of this project, to save or back up the board, to load the board from the file, or to bring the board back after the stack or its data was lost.
---

# /board [pull | push | status | <what to change>]

`docs/board.csv` is the truth: it is in git, so the cards survive anything that happens
to Docker. The board called **VWKanban** on the local stack is an interactive view of it.
Everything goes through the `vwk` CLI in the app container: no token, no certificate, no
MCP setup. Never write cards to the database by hand.

```
vwk() { docker compose exec -T app vwk "$@"; }    # from the repo root
vwk board export VWKanban > docs/board.csv         # pull: board → file
vwk board import VWKanban --replace --dry-run < docs/board.csv   # preview a push
vwk board import VWKanban --replace < docs/board.csv             # push: file → board
```

## The file (plan §3.6)
- Columns `id,title,status,date,parent,is_done,tags,description`; open and write it with
  a CSV library (Python `csv`, excel dialect), never with sed: descriptions hold commas,
  quotes and newlines. Text cells that start with `= + - @ '` carry one extra leading `'`.
- `id` is the card number (`#5`). Keep it. A new card has an empty id; the push gives it
  the next number, and the next pull writes it in.
- `status` is the column name; a new name makes a new column. `parent` is the parent's
  id: a checklist item (one level only), with an empty status.
- A row you remove is a card the push deletes (it can be brought back by putting the row
  back with its id). Rows are in board order: columns left to right, cards top to bottom.

## Steps
1. **Stack up?** `docker compose ps app`. If it isn't running, `docker compose up -d`. If
   it can't run, work on the file alone and say the board will follow on the next push.
2. **Board there?** `vwk board list`. If VWKanban is missing (new machine, lost volume):
   `vwk board create VWKanban --owner <username>` (ask the user for it if `vwk user list`
   shows more than one), then push. Nothing else is needed: numbers are kept.
3. **Compare before you write.** `now=$(mktemp); vwk board export VWKanban > "$now"`,
   then `git diff --no-index docs/board.csv "$now"`.
   - Only the board changed (someone used the UI): pull.
   - Only the file changed (git pull, your edit): push.
   - Both changed: merge the board's changes into the file by hand (row by row, by id),
     then push. A push overwrites the board, so never push a stale file.
4. **Change cards** the user asks for by editing the file, then push. Show the dry run's
   counts first; if it deletes any card the user didn't ask to delete, stop and ask.
5. **After a push, pull** so new cards get their numbers in the file.
6. **Commit** `docs/board.csv` when the user wants it saved (the `commit` skill;
   `docs(backlog): …`). On a feature branch, the file goes with that branch's PR.

## Report
One line per card changed (`#12 → Done`, `+ #29 Title`), then the push's counts.
