---
name: migration
description: Change the VWKanban PostgreSQL schema with a new additive Alembic migration (numbered 000N), matching models, field_meta, CSV and the API. Use when the user types /migration, or when a feature or fix adds or changes a table, column, index or constraint.
---

# /migration <what>

Migrations live in `backend/migrations/versions/000N_<name>.py` and the app runs
`alembic upgrade head` on start, so a bad migration breaks every deploy. Rules:
**additive only** and **never edit a migration that is on `main`**.

## 1. Plan the change
- Read design §2 (data model). Additive means: new tables, new nullable columns (or
  with a server default), new indexes and constraints that existing rows already meet.
- Renaming, dropping or narrowing a column is not additive. Stop and ask the user; the
  usual answer is add the new column, migrate reads, and drop the old one much later.

## 2. Write it
1. Change the model in the package's `models.py` (`boards/models.py` holds the board
   schema, `auth/` and `sync/` have their own).
2. Start the test DB if needed: `scripts/dev-db.sh`.
3. Generate: `cd backend && uv run alembic revision --autogenerate -m "<what>"`.
4. Rename the file and its ids to the next number, like the others:
   `0007_<snake_name>.py`, `revision = "0007"`, `down_revision = "0006"` (the current
   last file), and a docstring first line `"""<table>.<column> (<why>)`.
   See `0006_card_due_time.py` for the shape.
5. Read the generated ops and remove anything you didn't intend (autogenerate guesses).
   Write a real `downgrade()`.
6. `uv run alembic upgrade head`, then `uv run alembic downgrade -1` and `upgrade head`
   again to prove both ways work.

## 3. Follow the data through
A new card or status field usually also needs:
- the op payload and apply branch (`sync/schemas.py`, `sync/ops.py`), with a
  `field_meta` entry when it's written;
- the API schemas (`boards/schemas.py`) and the frontend types in `lib/sync/ops.ts`;
- CSV: `csvio/format.py` headers, `export.py`, `import_.py`, plus an export → import
  round-trip test in `backend/tests/csv/`;
- `backend/tests/api/test_board_schema.py` if it asserts the schema.

## 4. Verify and document
- `scripts/check.sh backend` (the test DB migrates itself).
- Update design §2 (data model) and add a line to §11 for a non-obvious choice.
