"""`vwk user create|passwd|remove|enable|list`, `vwk token create|list|revoke` and
`vwk board list|create|export|import` — manage accounts, agent tokens and boards from the
app container."""

import argparse
import asyncio
import getpass
import sys
import uuid
from typing import TextIO

import anyio
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from vwkanban.auth.models import ApiToken, User
from vwkanban.auth.tokens import create_token, list_tokens
from vwkanban.auth.users import create_user, find_user, set_password
from vwkanban.boards.deps import load_membership
from vwkanban.boards.handover import BoardsWithoutHeir, remove_user
from vwkanban.boards.models import BOARD_TITLE_MAX, Board, BoardMember, Card
from vwkanban.boards.routes import add_board
from vwkanban.boards.schemas import BoardTitle
from vwkanban.config import get_settings
from vwkanban.csvio.export import export_board
from vwkanban.csvio.import_ import ImportInvalid, parse
from vwkanban.db import make_engine, make_sessionmaker
from vwkanban.errors import ApiError
from vwkanban.ids import uuid7
from vwkanban.sync.ops import apply_import


class CliError(Exception):
    pass


def _say(text: object, file: TextIO | None = None) -> None:
    """Prints without control characters: names and titles are written by users, and an
    escape sequence in one could rewrite the admin's terminal."""
    clean = "".join(c if c.isprintable() or c in "\t\n" else "\ufffd" for c in str(text))
    print(clean, file=file or sys.stdout)


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != first:
        raise CliError("passwords do not match")
    return first


async def _get_user(db: AsyncSession, username: str) -> User:
    user = await find_user(db, username)
    if user is None:
        raise CliError(f"no user {username!r}")
    return user


async def _remove(db: AsyncSession, username: str) -> None:
    user = await _get_user(db, username)
    try:
        handed = await remove_user(db, user.id)
    except BoardsWithoutHeir as e:
        boards = "\n".join(f"  {title}  ({board_id})" for board_id, title in e.boards)
        raise CliError(
            f"{user.username} was not removed: these boards have no other member to pass to;"
            f" add one or delete the board first\n{boards}"
        ) from None
    if handed is None:
        raise CliError(f"user {user.username!r} is already disabled")
    await db.commit()
    for h in handed:
        _say(f"board {h.title!r} ({h.board_id}) now belongs to {h.new_owner}")
    _say(f"disabled {user.username}; they are logged out and off every board")


async def _enable(db: AsyncSession, username: str) -> None:
    user = await _get_user(db, username)
    if user.disabled_at is None:
        raise CliError(f"user {user.username!r} is not disabled")
    user.disabled_at = None
    await db.commit()
    _say(f"enabled {user.username}; their boards were not given back")


async def _token(db: AsyncSession, args: argparse.Namespace) -> None:
    user = await _get_user(db, args.username)
    if args.action == "list":
        for t in await list_tokens(db, user.id):
            used = f"{t.last_used_at:%Y-%m-%d %H:%M}" if t.last_used_at else "never used"
            _say(f"{t.id}\t{t.name}\t{t.created_at:%Y-%m-%d %H:%M}\t{used}")
        return
    if args.action == "create":
        name = args.name.strip()
        if not 1 <= len(name) <= 60:
            raise CliError("the name must be 1 to 60 characters")
        try:
            _, token = await create_token(db, user.id, name)
        except ValueError as e:
            raise CliError(str(e)) from None
        await db.commit()
        _say(token)
        _say("shown once: copy it now", file=sys.stderr)
        return
    try:
        token_id = uuid.UUID(args.id)
    except ValueError:
        raise CliError(f"not a token id: {args.id!r}") from None
    gone = await db.scalar(
        delete(ApiToken)
        .where(ApiToken.id == token_id, ApiToken.user_id == user.id)
        .returning(ApiToken.id)
    )
    if gone is None:
        raise CliError(f"{user.username} has no token {args.id}")
    await db.commit()
    _say(f"revoked {args.id}")


async def _find_board(db: AsyncSession, ref: str) -> Board:
    """A board by id, or by title (case-insensitive) when exactly one has it."""
    try:
        board = await db.get(Board, uuid.UUID(ref))
    except ValueError:
        board = None
    if board is not None:
        return board
    found = (await db.scalars(select(Board).where(func.lower(Board.title) == ref.lower()))).all()
    if not found:
        raise CliError(f"no board {ref!r}")
    if len(found) > 1:
        ids = "\n".join(f"  {b.id}" for b in found)
        raise CliError(f"{len(found)} boards are called {ref!r}; name one by its id:\n{ids}")
    return found[0]


async def _owner(db: AsyncSession, board: Board) -> str:
    return await db.scalar(
        select(User.username)
        .join(BoardMember, BoardMember.user_id == User.id)
        .where(BoardMember.board_id == board.id, BoardMember.role == "owner")
    )


async def _board(db: AsyncSession, args: argparse.Namespace) -> None:
    if args.action == "list":
        cards = (
            select(func.count())
            .where(Card.board_id == Board.id, Card.deleted_at.is_(None))
            .scalar_subquery()
        )
        owner = (
            select(User.username)
            .join(BoardMember, BoardMember.user_id == User.id)
            .where(BoardMember.board_id == Board.id, BoardMember.role == "owner")
            .scalar_subquery()
        )
        rows = await db.execute(select(Board.id, Board.title, owner, cards).order_by(Board.title))
        for board_id, title, owner_name, count in rows:
            _say(f"{board_id}\t{title}\t{owner_name}\t{count} cards")
        return
    if args.action == "create":
        try:
            title = TypeAdapter(BoardTitle).validate_python(args.title)
        except ValidationError:
            raise CliError(f"the title must be 1 to {BOARD_TITLE_MAX} characters") from None
        user = await _get_user(db, args.owner)
        board = await add_board(db, user.id, title)
        await db.commit()
        _say(board.id)
        return
    board = await _find_board(db, args.board)
    if args.action == "export":
        body = await export_board(db, board.id)
        if args.file in (None, "-"):
            sys.stdout.buffer.write(body)
        else:
            await anyio.Path(args.file).write_bytes(body)
        return
    # import
    title = board.title  # the commit expires the row
    username = args.as_user or await _owner(db, board)
    user = await _get_user(db, username)
    member = await load_membership(db, board.id, user)
    if member is None:
        raise CliError(f"{user.username} is not a member of {board.title!r}")
    if args.file in (None, "-"):
        raw = sys.stdin.buffer.read()
    else:
        raw = await anyio.Path(args.file).read_bytes()
    try:
        parsed = await anyio.to_thread.run_sync(parse, raw)
        result = await apply_import(
            db, member, uuid7(), parsed, dry_run=args.dry_run, replace=args.replace, notify=True
        )
    except ImportInvalid as e:
        raise CliError(e.message) from None
    except ApiError as e:
        raise CliError(str(e.detail)) from None
    for warning in result["warnings"]:
        _say(f"warning: {warning}", file=sys.stderr)
    done = "would change" if args.dry_run else "changed"
    counts = f"{result['created']} new"
    if args.replace:
        counts += f", {result['updated']} updated, {result['deleted']} deleted"
    columns = ", ".join(result["statuses_created"]) or "none"
    _say(f"{done} {title!r}: {counts} cards; new columns: {columns}")


async def _run(args: argparse.Namespace) -> None:
    engine = make_engine(get_settings().database_url)
    try:
        async with make_sessionmaker(engine)() as db:
            if args.group == "token":
                return await _token(db, args)
            if args.group == "board":
                return await _board(db, args)
            if args.action == "list":
                for name, created, disabled in await db.execute(
                    select(User.username, User.created_at, User.disabled_at).order_by(User.username)
                ):
                    _say(f"{name}\t{created:%Y-%m-%d %H:%M}" + ("\tdisabled" if disabled else ""))
                return
            if args.action == "remove":
                return await _remove(db, args.username)
            if args.action == "enable":
                return await _enable(db, args.username)
            password = _read_password(args.password_stdin)
            if args.action == "create":
                try:
                    user = await create_user(db, args.username, password)
                except ValueError as e:
                    raise CliError(str(e)) from None
                if user is None:
                    raise CliError(f"user {args.username!r} already exists")
                await db.commit()
                _say(f"created user {user.username}")
            else:  # passwd
                user = await _get_user(db, args.username)
                try:
                    await set_password(db, user, password)
                except ValueError as e:
                    raise CliError(str(e)) from None
                await db.commit()
                _say(f"password changed for {user.username}; their sessions and agent tokens ended")
    finally:
        await engine.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vwk", description="VWKanban admin commands")
    sub = parser.add_subparsers(dest="group", required=True)
    user = sub.add_parser("user", help="manage users")
    actions = user.add_subparsers(dest="action", required=True)
    for name, help_ in (("create", "create a user"), ("passwd", "change a user's password")):
        p = actions.add_parser(name, help=help_)
        p.add_argument("username")
        p.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    for name, help_ in (
        ("remove", "disable a user and pass their boards to the earliest-added member"),
        ("enable", "let a removed user log in again (doesn't give their boards back)"),
    ):
        actions.add_parser(name, help=help_).add_argument("username")
    actions.add_parser("list", help="list users")

    token = sub.add_parser("token", help="manage a user's tokens for AI agents (MCP)")
    t_actions = token.add_subparsers(dest="action", required=True)
    p = t_actions.add_parser("create", help="create a token and print it (shown once)")
    p.add_argument("username")
    p.add_argument("name", help="what it is for, e.g. 'laptop agent'")
    t_actions.add_parser("list", help="list a user's tokens").add_argument("username")
    p = t_actions.add_parser("revoke", help="delete a token")
    p.add_argument("username")
    p.add_argument("id")

    board = sub.add_parser("board", help="list, create, export and import boards (CSV)")
    b_actions = board.add_subparsers(dest="action", required=True)
    b_actions.add_parser("list", help="list every board: id, title, owner, live cards")
    p = b_actions.add_parser("create", help="create a board with the seed columns; prints its id")
    p.add_argument("title")
    p.add_argument("--owner", required=True, help="the username that owns it")
    p = b_actions.add_parser("export", help="write the board as CSV")
    p.add_argument("board", help="its id, or its title")
    p.add_argument("file", nargs="?", help="where to write it (default: stdout)")
    p = b_actions.add_parser(
        "import", help="add a CSV's cards to the board, or with --replace make it match the file"
    )
    p.add_argument("board", help="its id, or its title")
    p.add_argument("file", nargs="?", help="the CSV (default: stdin)")
    p.add_argument(
        "--replace",
        action="store_true",
        help="update cards by number, add the new ones, delete the ones the file doesn't list",
    )
    p.add_argument("--dry-run", action="store_true", help="check and count, change nothing")
    p.add_argument("--as", dest="as_user", help="the member who makes it (default: the owner)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        asyncio.run(_run(args))
    except CliError as e:
        _say(f"vwk: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
