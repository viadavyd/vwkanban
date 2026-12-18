"""Activity history (plan §3.1): who changed what on a board, newest first, read from the
op log. A row holds only what the client needs to describe the change, never a payload
(a card event carries the whole description)."""

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import Uuid, and_, case, cast, func, select

from vwkanban.auth.deps import Db
from vwkanban.boards.deps import Member
from vwkanban.boards.models import Card, Status
from vwkanban.sync.models import BoardEvent

router = APIRouter(prefix="/boards", tags=["sync"])

PAGE = 50
PAGE_MAX = 100


class HistoryEntry(BaseModel):
    """One event. A field the log doesn't tell is null (or empty): whether it was an undo
    isn't recorded at all, and a deleted column's name is gone."""

    seq: int
    created_at: dt.datetime
    actor: str  # the username when it happened
    kind: str
    card_id: uuid.UUID | None
    number: int | None
    title: str | None
    parent_id: uuid.UUID | None  # set if the card is a child
    is_done: bool | None
    children: int  # created, restored or deleted along with the card
    # The fields an update wrote (title, description, tags, date, is_done / name, color).
    fields: list[str]
    column_id: uuid.UUID | None
    column: str | None  # a column event: the name it got; a card event: its name today
    imported: int | None
    columns_created: int | None  # by an import
    updated: int | None  # by a replacing import (`vwk board import --replace`)
    removed: int | None  # cards deleted by one


class HistoryPage(BaseModel):
    events: list[HistoryEntry]
    next_before: int | None  # `before` of the next page; null at the end of the log


@router.get("/{board_id}/history")
async def board_history(
    member: Member,
    db: Db,
    before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1)] = PAGE,
) -> HistoryPage:
    """Newest first, paged by seq; `limit` is capped at 100."""
    limit = min(limit, PAGE_MAX)
    board_id = member.board.id
    # The page itself, on the (board_id, seq) primary key; one more row tells if it's the last.
    # The description (up to 20 000 characters) is dropped here, so each payload is unpacked
    # in full only once.
    light = BoardEvent.payload.delete_path(["data", "card", "description"]).label("payload")
    page = select(BoardEvent.seq, BoardEvent.created_at, BoardEvent.kind, light).where(
        BoardEvent.board_id == board_id
    )
    if before is not None:
        page = page.where(BoardEvent.seq < before)
    ev = page.order_by(BoardEvent.seq.desc()).limit(limit + 1).subquery().c

    data = ev.payload["data"]
    card, status = data["card"], data["status"]
    # card.delete logs only ids: the (soft-deleted) row still knows its number and title,
    # unless it was purged with its column.
    deleted_id = case((ev.kind == "card.delete", cast(data["id"].astext, Uuid)))
    status_id = func.coalesce(
        cast(card["status_id"].astext, Uuid),
        cast(status["id"].astext, Uuid),
        case((ev.kind == "status.delete", cast(data["id"].astext, Uuid))),
    )
    rows = await db.execute(
        select(
            ev.seq,
            ev.created_at,
            ev.kind,
            ev.payload["actor"]["username"].astext.label("actor"),
            func.coalesce(cast(card["id"].astext, Uuid), deleted_id).label("card_id"),
            func.coalesce(card["number"].as_integer(), Card.number).label("number"),
            func.coalesce(card["title"].astext, Card.title).label("title"),
            func.coalesce(cast(card["parent_card_id"].astext, Uuid), Card.parent_card_id).label(
                "parent_id"
            ),
            card["is_done"].as_boolean().label("is_done"),
            func.jsonb_array_length(data["children"]).label("children"),
            func.jsonb_array_length(data["deleted_ids"]).label("deleted"),
            func.coalesce(card["field_meta"], status["field_meta"]).label("field_meta"),
            status_id.label("column_id"),
            func.coalesce(status["name"].astext, Status.name).label("column"),
            data["created"].as_integer().label("imported"),
            func.jsonb_array_length(data["statuses_created"]).label("columns_created"),
            data["updated"].as_integer().label("updated"),
            case((ev.kind == "board.import", data["deleted"].as_integer())).label("removed"),
        )
        .outerjoin(Card, and_(Card.id == deleted_id, Card.board_id == board_id))
        .outerjoin(Status, and_(Status.id == status_id, Status.board_id == board_id))
        .order_by(ev.seq.desc())
    )
    found = rows.mappings().all()
    events = [
        HistoryEntry(
            **{k: r[k] for k in HistoryEntry.model_fields if k not in ("fields", "children")},
            fields=_written(r["field_meta"], r["seq"]) if r["kind"].endswith(".update") else [],
            children=r["children"] or max((r["deleted"] or 0) - 1, 0),
        )
        for r in found[:limit]
    ]
    return HistoryPage(events=events, next_before=events[-1].seq if len(found) > limit else None)


def _written(field_meta: dict, seq: int) -> list[str]:
    """The fields an event wrote: the ones its own seq stamped."""
    return [f for f, stamp in field_meta.items() if stamp["seq"] == seq]
