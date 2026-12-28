"""CSV export and import routes (plan §3.1)."""

import asyncio
import re
import uuid
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel

from vwkanban.auth.deps import Db
from vwkanban.boards.big import BigReader, big_response
from vwkanban.boards.deps import Member, refuse_viewer
from vwkanban.csvio.export import export_board
from vwkanban.csvio.import_ import MAX_BYTES, ImportInvalid, parse
from vwkanban.errors import ApiError
from vwkanban.ids import uuid7
from vwkanban.limit import limit_user
from vwkanban.sync.ops import apply_import

router = APIRouter(prefix="/boards", tags=["csv"])

# One import runs at a time: a 5 MB file takes up to 50 MB until its rows are written.
# Taken before any board lock, never while holding one.
_importing = asyncio.Lock()


def _filename(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip("-.") or "board"


@router.get("/{board_id}/export.csv", response_class=Response)
async def export_csv(member: BigReader, db: Db) -> Response:
    body = await export_board(db, member.board.id)
    title = member.board.title
    disposition = (
        f"attachment; filename=\"{_filename(title)}.csv\"; filename*=UTF-8''{quote(title)}.csv"
    )
    headers = {"Content-Disposition": disposition, "Cache-Control": "no-store"}
    return big_response(body, "text/csv; charset=utf-8", headers)


class ImportResult(BaseModel):
    created: int
    statuses_created: list[str]  # names of the columns the import added
    numbers: str  # "kept" (CSV ids are the card numbers) or "renumbered"
    warnings: list[str]
    seq: int | None  # the board.import event's seq; null on a dry run


async def _read_body(request: Request) -> bytes:
    """The raw CSV body, refused as soon as it passes MAX_BYTES (nginx caps it a little
    higher and answers with the same envelope)."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind != "text/csv":
        raise ApiError(415, "validation", "send the file as a text/csv body")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BYTES:
            raise ApiError(413, "validation", "file is larger than 5 MB")
        chunks.append(chunk)
    return b"".join(chunks)


# A little over MAX_BYTES, so that `_read_body` is the one that answers.
@router.post("/{board_id}/import", max_body_size=MAX_BYTES + 1024 * 1024)
async def import_csv(
    member: Member,
    db: Db,
    request: Request,
    dry_run: bool = False,
    client_id: uuid.UUID | None = None,
) -> ImportResult:
    """Appends the file's cards (plan §3.6), all or nothing, as one `board.import` event.
    `dry_run=1` validates and reports the same counts without writing (the `I` preview)."""
    refuse_viewer(member.role)  # before the upload; apply_import checks again, under the lock
    limit_user(request.app.state.create_limit, member.user.id)
    await db.commit()  # gives the connection back while we wait, read and parse
    async with _importing:
        raw = await _read_body(request)
        try:
            parsed = await anyio.to_thread.run_sync(parse, raw)
        except ImportInvalid as e:
            raise ApiError(422, "validation", e.message, {"rows": e.rows}) from None
        result = await apply_import(
            db, member, client_id or uuid7(), parsed, dry_run=dry_run, hub=request.app.state.hub
        )
    return ImportResult(**result)
