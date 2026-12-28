"""Answers that hold a whole board (opening it, its CSV): one at a time, until sent."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from fastapi.responses import StreamingResponse

from vwkanban.auth.deps import Db
from vwkanban.boards.deps import Member, Membership
from vwkanban.limit import big_read

_PIECE = 64 * 1024


async def _in_turn(member: Member, db: Db) -> AsyncIterator[Membership]:
    await db.commit()  # no DB connection held while waiting
    async with big_read:
        yield member  # FastAPI comes back here once the response is sent


# The member, once it is this request's turn.
BigReader = Annotated[Membership, Depends(_in_turn)]


def big_response(
    body: bytes, media_type: str, headers: dict[str, str] | None = None
) -> StreamingResponse:
    """In pieces: the server waits for each to leave, while one big body would sit in its
    buffer after the turn has ended."""

    async def pieces() -> AsyncIterator[bytes]:
        for i in range(0, len(body), _PIECE):
            yield body[i : i + _PIECE]

    headers = {**(headers or {}), "Content-Length": str(len(body))}
    return StreamingResponse(pieces(), media_type=media_type, headers=headers)
