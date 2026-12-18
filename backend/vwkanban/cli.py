"""`vwk user create|passwd|remove|enable|list` and `vwk token create|list|revoke` — manage
accounts and agent tokens from the app container."""

import argparse
import asyncio
import getpass
import sys
import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from vwkanban.auth.models import ApiToken, User
from vwkanban.auth.tokens import create_token, list_tokens
from vwkanban.auth.users import create_user, find_user, set_password
from vwkanban.boards.handover import BoardsWithoutHeir, remove_user
from vwkanban.config import get_settings
from vwkanban.db import make_engine, make_sessionmaker


class CliError(Exception):
    pass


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
        print(f"board {h.title!r} ({h.board_id}) now belongs to {h.new_owner}")
    print(f"disabled {user.username}; they are logged out and off every board")


async def _enable(db: AsyncSession, username: str) -> None:
    user = await _get_user(db, username)
    if user.disabled_at is None:
        raise CliError(f"user {user.username!r} is not disabled")
    user.disabled_at = None
    await db.commit()
    print(f"enabled {user.username}; their boards were not given back")


async def _token(db: AsyncSession, args: argparse.Namespace) -> None:
    user = await _get_user(db, args.username)
    if args.action == "list":
        for t in await list_tokens(db, user.id):
            used = f"{t.last_used_at:%Y-%m-%d %H:%M}" if t.last_used_at else "never used"
            print(f"{t.id}\t{t.name}\t{t.created_at:%Y-%m-%d %H:%M}\t{used}")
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
        print(token)
        print("shown once: copy it now", file=sys.stderr)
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
    print(f"revoked {args.id}")


async def _run(args: argparse.Namespace) -> None:
    engine = make_engine(get_settings().database_url)
    try:
        async with make_sessionmaker(engine)() as db:
            if args.group == "token":
                return await _token(db, args)
            if args.action == "list":
                for name, created, disabled in await db.execute(
                    select(User.username, User.created_at, User.disabled_at).order_by(User.username)
                ):
                    print(f"{name}\t{created:%Y-%m-%d %H:%M}" + ("\tdisabled" if disabled else ""))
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
                print(f"created user {user.username}")
            else:  # passwd
                user = await _get_user(db, args.username)
                try:
                    await set_password(db, user, password)
                except ValueError as e:
                    raise CliError(str(e)) from None
                await db.commit()
                print(f"password changed for {user.username}; their sessions were logged out")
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
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        asyncio.run(_run(args))
    except CliError as e:
        print(f"vwk: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
