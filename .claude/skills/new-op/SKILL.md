---
name: new-op
description: Add a new op kind (a new kind of board mutation, like card.archive) to VWKanban across the backend schema, apply_op, the client builder, optimistic apply, undo inverse and multi-client tests. Use when the user types /new-op, or when a feature or fix needs a board change no existing op kind can express.
---

# /new-op <kind>

Every board mutation is an op that goes through `sync/ops.py::apply_op` (design §3.2,
§3.3). A new kind touches the same eight places every time. Miss one and either undo,
optimistic UI or the other clients silently break.

## 0. First check you need one
Read design §3.2 and §3.3 and the existing kinds in `backend/vwkanban/sync/schemas.py`
(`card.create|update|delete|move|restore`, `status.create|update|move|delete`). Prefer
a new field on an existing kind (e.g. `card.update`) when the change is "set a value".
A new kind is a protocol change: confirm the name and payload with the user.

## 1. Backend
1. **Schema** — `backend/vwkanban/sync/schemas.py`:
   - a `…Data(_Strict)` model for the payload (`extra="forbid"` comes from `_Strict`);
   - a class `Xxx(_OpBase)` with `kind: Literal["thing.verb"]` and `data: …Data`;
     undo-only kinds validate `self.undo` like `CardRestore`;
   - add it to the `Op` union.
2. **Apply** — `backend/vwkanban/sync/ops.py`: a `case Xxx():` in `_apply()` that calls a
   new `async def _xxx(ctx, op) -> dict`. Model it on the nearest existing function.
   - Positions only from `_key_in(...)` / `fracindex.key_between`. Never trust a client
     position.
   - Every column you write updates `field_meta` for that field with the new seq.
   - Text-like fields check `ctx.stale(...)`; undos go through `ctx.undo_check(...)`.
   - A rule violation raises the existing reject path (error envelope + `op_id` +
     `current`); a reject consumes no seq.
   - Return the event payload the clients will apply.
3. **Schema change?** If it needs a column, use the `migration` skill first.

## 2. Frontend — `frontend/src/lib/sync/ops.ts`
4. **Type:** add the variant to the `Op` union (`OpBase & { kind: "thing.verb"; data: … }`).
5. **Builder:** `export function xxx(seq, …): Op` next to the others (`{ ...base(seq), kind, data }`).
6. **Inverse:** a `case` in `inverseOf(op, view)` that builds the op undoing it from the
   current `view` (return `null` only if it truly can't be undone, and say why).
7. **Apply:** a `case` in `applyEvent(state, ev)` (confirmed state) and in
   `applyOptimistic(view, op)` (pending state). Keep them consistent with the server.
   Check `lib/sync/store.ts` for kind-specific branches (`grep -n 'op.kind' store.ts`).
8. **Wire it** to an action with the `new-key` skill if users trigger it by key.

## 3. Tests (all required)
- **API:** `backend/tests/api/test_ops*.py` — accepted, rejected, field_meta updated,
  undo accepted and undo rejected when someone changed it since. Use
  `tests/api/ops_helpers.py::op_body`.
- **Multi-client:** `backend/tests/ws/` — two sockets (`ab` fixture), A sends, B sees the
  event, both converge (`converged(...)` in `test_walkthroughs.py`). Add the concurrency
  case to design §3.5 if it is a new one.
- **Client:** `frontend/tests/ops.test.ts` (builder, inverse, optimistic apply) and
  `store.test.ts` if the store branches on it.
- **CSV:** if the op changes something CSV exports, add an export → import round trip in
  `backend/tests/csv/`.

## 4. Verify and document
- `scripts/check.sh backend -k ops`, `scripts/check.sh backend tests/ws`,
  `scripts/check.sh frontend`, then the full `scripts/check.sh`.
- Add the kind to design §3.2 (the op list) and §3.3 if the apply rules differ, and to
  `docs/map.md` if you added a file.
