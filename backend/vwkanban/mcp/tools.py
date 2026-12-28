"""The MCP tools (design §3.8). Each tool is a pydantic model of its arguments (its
`inputSchema`) and an async function. Reads check membership; every write is an op through
`sync/ops.py::apply_op`, so it is checked, logged, broadcast and shown in the history
like a browser's. Cards are named by their number (`#5`), columns by name or id."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from vwkanban.auth.models import User
from vwkanban.boards.deps import Membership, load_membership
from vwkanban.boards.models import Board, BoardMember, Card, Status
from vwkanban.boards.summary import dashboard
from vwkanban.ids import uuid7
from vwkanban.limit import big_read
from vwkanban.sync.hub import Hub
from vwkanban.sync.ops import apply_op
from vwkanban.sync.schemas import (
    CardCreate,
    CardCreateData,
    CardDelete,
    CardDeleteData,
    CardFields,
    CardMove,
    CardMoveData,
    CardUpdate,
    CardUpdateData,
)

SEARCH_LIMIT = 50


class ToolError(Exception):
    """Shown to the agent as a tool result with `isError` (it can correct itself)."""


@dataclass
class Caller:
    db: AsyncSession
    user: User
    client_id: uuid.UUID  # the token's id: field_meta and events name it as the client
    hub: Hub


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _BoardArgs(_Args):
    board_id: uuid.UUID = Field(description="The board's id, from list_boards")


class _CardArgs(_BoardArgs):
    number: int = Field(ge=1, description="The card's number on the board (#5 is 5)")


Position = Literal["top", "bottom"]


# --- helpers ---------------------------------------------------------------------------


async def _member(c: Caller, board_id: uuid.UUID) -> Membership:
    member = await load_membership(c.db, board_id, c.user)
    if member is None:
        raise ToolError("board not found (use list_boards for the ids you can open)")
    return member


async def _statuses(c: Caller, board_id: uuid.UUID) -> list[Status]:
    rows = await c.db.scalars(
        select(Status).where(Status.board_id == board_id).order_by(Status.position, Status.id)
    )
    return list(rows)


async def _column(c: Caller, board_id: uuid.UUID, name: str) -> Status:
    statuses = await _statuses(c, board_id)
    for s in statuses:
        if s.name.casefold() == name.strip().casefold() or str(s.id) == name.strip():
            return s
    names = ", ".join(s.name for s in statuses)
    raise ToolError(f"no column {name!r}; the columns are: {names}")


async def _card(c: Caller, board_id: uuid.UUID, number: int) -> Card:
    card = await c.db.scalar(
        select(Card)
        .where(Card.board_id == board_id, Card.number == number, Card.deleted_at.is_(None))
        # The session keeps objects across commits: re-read what an op just wrote.
        .execution_options(populate_existing=True)
    )
    if card is None:
        raise ToolError(f"no card #{number} on this board")
    return card


async def _live_list(c: Caller, card: Card | None = None, **where: Any) -> list[uuid.UUID]:
    """Ids of a column's top-level cards (`status_id`) or a card's children (`parent_id`),
    in board order, without `card`."""
    q = select(Card.id).where(Card.deleted_at.is_(None))
    if "status_id" in where:
        q = q.where(Card.status_id == where["status_id"], Card.parent_card_id.is_(None))
    else:
        q = q.where(Card.parent_card_id == where["parent_id"])
    if card is not None:
        q = q.where(Card.id != card.id)
    return list(await c.db.scalars(q.order_by(Card.position, Card.id)))


async def _place(
    c: Caller,
    board_id: uuid.UUID,
    ids: list[uuid.UUID],
    position: Position,
    after: int | None,
    before: int | None,
) -> dict[str, uuid.UUID | None]:
    """`after_id` / `before_id` for apply_op: next to a numbered card, or at the top or the
    bottom of the list (no neighbour = the end)."""
    for num, key in ((after, "after_id"), (before, "before_id")):
        if num is not None:
            other = await _card(c, board_id, num)
            if other.id not in ids:
                raise ToolError(f"#{num} is not in that list")
            return {key: other.id}
    if position == "top" and ids:
        return {"before_id": ids[0]}
    return {}


async def _op(c: Caller, member: Membership, op: Any) -> dict:
    ack = await apply_op(c.db, member, c.client_id, op, c.hub)
    return ack.event["data"]


async def _base_seq(c: Caller, member: Membership) -> int:
    """The board's seq now: a text write is refused only if another client wrote the field
    after this read (design §3.2)."""
    return await c.db.scalar(select(Board.seq).where(Board.id == member.board.id)) or 0


def _brief(card: Card, columns: dict[uuid.UUID, str]) -> dict:
    out: dict[str, Any] = {"number": card.number, "title": card.title}
    if card.status_id is not None:
        out["column"] = columns.get(card.status_id)
    out.update(is_done=card.is_done, tags=list(card.tags), date=card.due)
    return out


async def _card_out(c: Caller, board_id: uuid.UUID, number: int) -> dict:
    card = await _card(c, board_id, number)
    columns = {s.id: s.name for s in await _statuses(c, board_id)}
    out = _brief(card, columns)
    if card.parent_card_id is not None:
        out["parent"] = await c.db.scalar(select(Card.number).where(Card.id == card.parent_card_id))
    kids = await c.db.scalars(
        select(Card)
        .where(Card.parent_card_id == card.id, Card.deleted_at.is_(None))
        .order_by(Card.position, Card.id)
    )
    out.update(
        description=card.description,
        children=[{"number": k.number, "title": k.title, "is_done": k.is_done} for k in kids],
        created_at=card.created_at.isoformat(),
        updated_at=card.updated_at.isoformat(),
    )
    return out


# --- tools -----------------------------------------------------------------------------


class ListBoards(_Args):
    pass


async def list_boards(c: Caller, a: ListBoards) -> dict:
    items = await dashboard(c.db, c.user.id)
    return {
        "boards": [
            {
                "id": str(b.id),
                "title": b.title,
                "role": b.role,
                "cards": b.summary.total,
                "done": b.summary.done,
                "columns": {s.name: s.count for s in b.summary.by_status},
            }
            for b in items
        ]
    }


class GetBoard(_BoardArgs):
    pass


async def get_board(c: Caller, a: GetBoard) -> dict:
    member = await _member(c, a.board_id)
    await c.db.commit()  # no DB connection held while waiting (limit.py::big_read)
    async with big_read:
        return await _board_out(c, a, member)


async def _board_out(c: Caller, a: GetBoard, member: Membership) -> dict:
    statuses = await _statuses(c, a.board_id)
    cards = list(
        await c.db.scalars(
            select(Card)
            .where(Card.board_id == a.board_id, Card.deleted_at.is_(None))
            .order_by(Card.position, Card.id)
            .options(defer(Card.description))  # not in the answer
        )
    )
    kids: dict[uuid.UUID, list[Card]] = {}
    for card in cards:
        if card.parent_card_id is not None:
            kids.setdefault(card.parent_card_id, []).append(card)
    names = {s.id: s.name for s in statuses}
    columns = []
    for s in statuses:
        rows = []
        for card in cards:
            if card.status_id != s.id:
                continue
            row = _brief(card, names)
            del row["column"]
            if ch := kids.get(card.id):
                row["children"] = f"{sum(k.is_done for k in ch)}/{len(ch)} done"
            rows.append(row)
        columns.append({"id": str(s.id), "name": s.name, "cards": rows})
    members = await c.db.execute(
        select(User.username, BoardMember.role)
        .join(BoardMember, BoardMember.user_id == User.id)
        .where(BoardMember.board_id == a.board_id)
        .order_by(User.username)
    )
    return {
        "id": str(a.board_id),
        "title": member.board.title,
        "your_role": member.role,
        "columns": columns,
        "members": [{"username": u, "role": r} for u, r in members],
    }


class GetCard(_CardArgs):
    pass


async def get_card(c: Caller, a: GetCard) -> dict:
    await _member(c, a.board_id)
    return await _card_out(c, a.board_id, a.number)


class SearchCards(_BoardArgs):
    query: str = Field(
        min_length=1, max_length=200, description="Text in a title, description or tag"
    )
    include_done: bool = Field(default=True, description="Also return cards marked done")


async def search_cards(c: Caller, a: SearchCards) -> dict:
    await _member(c, a.board_id)
    pattern = "%" + a.query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    q = (
        select(Card)
        .where(
            Card.board_id == a.board_id,
            Card.deleted_at.is_(None),
            or_(
                Card.title.ilike(pattern),
                Card.description.ilike(pattern),
                func.array_to_string(Card.tags, " ").ilike(pattern),
            ),
        )
        .order_by(Card.number)
        .limit(SEARCH_LIMIT + 1)
        .options(defer(Card.description))
    )
    if not a.include_done:
        q = q.where(Card.is_done.is_(False))
    found = list(await c.db.scalars(q))
    names = {s.id: s.name for s in await _statuses(c, a.board_id)}
    return {
        "cards": [_brief(card, names) for card in found[:SEARCH_LIMIT]],
        "truncated": len(found) > SEARCH_LIMIT,
    }


class CreateCard(_BoardArgs):
    title: str = Field(min_length=1, max_length=300)
    column: str | None = Field(
        default=None, description="Column name or id; default the first column"
    )
    parent: int | None = Field(
        default=None, ge=1, description="Make it a checklist child of this card number instead"
    )
    description: str = ""
    tags: list[str] = []
    date: str | None = Field(default=None, description="Due date: YYYY-MM-DD or YYYY-MM-DD HH:MM")
    position: Position = "bottom"


async def create_card(c: Caller, a: CreateCard) -> dict:
    member = await _member(c, a.board_id)
    if a.parent is not None:
        if a.column is not None:
            raise ToolError("give column or parent, not both")
        parent = await _card(c, a.board_id, a.parent)
        place: dict[str, Any] = {"parent_id": parent.id}
        ids = await _live_list(c, parent_id=parent.id)
    else:
        if a.column is not None:
            status = await _column(c, a.board_id, a.column)
        else:
            statuses = await _statuses(c, a.board_id)
            if not statuses:
                raise ToolError("the board has no columns")
            status = statuses[0]
        place = {"status_id": status.id}
        ids = await _live_list(c, status_id=status.id)
    place.update(await _place(c, a.board_id, ids, a.position, None, None))
    data = CardCreateData(
        id=uuid7(),
        title=a.title,
        description=a.description,
        tags=a.tags,
        date=a.date,
        **place,
    )
    op = CardCreate(kind="card.create", op_id=uuid7(), base_seq=0, data=data)
    event = await _op(c, member, op)
    return await _card_out(c, a.board_id, event["card"]["number"])


class UpdateCard(_CardArgs):
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = Field(default=None, description="Replaces all the tags")
    date: str | None = Field(
        default=None, description="Due date YYYY-MM-DD[ HH:MM]; null clears it"
    )
    is_done: bool | None = None


async def update_card(c: Caller, a: UpdateCard) -> dict:
    member = await _member(c, a.board_id)
    card = await _card(c, a.board_id, a.number)
    sent = a.model_fields_set & {"title", "description", "tags", "date", "is_done"}
    if not sent:
        raise ToolError("give at least one of title, description, tags, date, is_done")
    fields = CardFields.model_validate({f: getattr(a, f) for f in sent})
    op = CardUpdate(
        kind="card.update",
        op_id=uuid7(),
        base_seq=await _base_seq(c, member),
        data=CardUpdateData(id=card.id, fields=fields),
    )
    await _op(c, member, op)
    return await _card_out(c, a.board_id, a.number)


class MoveCard(_CardArgs):
    column: str | None = Field(
        default=None, description="Target column name or id (a top-level card only)"
    )
    position: Position = "bottom"
    after: int | None = Field(default=None, ge=1, description="Place it just after this card")
    before: int | None = Field(default=None, ge=1, description="Place it just before this card")


async def move_card(c: Caller, a: MoveCard) -> dict:
    member = await _member(c, a.board_id)
    card = await _card(c, a.board_id, a.number)
    if card.parent_card_id is not None:
        if a.column is not None:
            raise ToolError("a checklist child has no column; it only moves among its siblings")
        place: dict[str, Any] = {"parent_id": card.parent_card_id}
        ids = await _live_list(c, card, parent_id=card.parent_card_id)
    else:
        status_id = (await _column(c, a.board_id, a.column)).id if a.column else card.status_id
        place = {"status_id": status_id}
        ids = await _live_list(c, card, status_id=status_id)
    place.update(await _place(c, a.board_id, ids, a.position, a.after, a.before))
    op = CardMove(
        kind="card.move",
        op_id=uuid7(),
        base_seq=0,
        data=CardMoveData(id=card.id, **place),
    )
    await _op(c, member, op)
    return await _card_out(c, a.board_id, a.number)


class DeleteCard(_CardArgs):
    pass


async def delete_card(c: Caller, a: DeleteCard) -> dict:
    member = await _member(c, a.board_id)
    card = await _card(c, a.board_id, a.number)
    op = CardDelete(kind="card.delete", op_id=uuid7(), base_seq=0, data=CardDeleteData(id=card.id))
    await _op(c, member, op)
    return {"deleted": a.number}


@dataclass(frozen=True)
class Tool:
    args: type[_Args]
    run: Callable[[Caller, Any], Awaitable[dict]]
    description: str
    read_only: bool


TOOLS: dict[str, Tool] = {
    "list_boards": Tool(
        ListBoards, list_boards, "List the boards you are a member of, with counts.", True
    ),
    "get_board": Tool(
        GetBoard,
        get_board,
        "A board's columns and their cards in order (no descriptions), and its members.",
        True,
    ),
    "get_card": Tool(
        GetCard, get_card, "One card in full: description, tags, due date, children.", True
    ),
    "search_cards": Tool(
        SearchCards,
        search_cards,
        "Find cards whose title, description or tags contain the text (case-insensitive).",
        True,
    ),
    "create_card": Tool(
        CreateCard,
        create_card,
        "Create a card in a column (default the first), or a checklist child of a card.",
        False,
    ),
    "update_card": Tool(
        UpdateCard,
        update_card,
        "Change a card's title, description, tags, due date or done mark. Only the fields "
        "given are written. Refused with a conflict if someone else just edited that field.",
        False,
    ),
    "move_card": Tool(
        MoveCard,
        move_card,
        "Move a card to another column or within its column (top, bottom, after or before "
        "a card). A checklist child moves among its siblings.",
        False,
    ),
    "delete_card": Tool(
        DeleteCard,
        delete_card,
        "Delete a card and its children. Board members can still see it in the history.",
        False,
    ),
}
