"""`vwk board export|import --replace|create|list` (plan §3.6 replace): the board becomes
the file, by card number, and the CLI round-trips with the app's own CSV."""

import csv
import io
import uuid

from sqlalchemy import text

from tests.api.helpers import add_member, add_user
from tests.api.ops_helpers import PW
from tests.api.test_cli import vwk
from tests.csv.helpers import export, fixture_board, new_board, rows


def to_csv(header: list[str], body: list[list[str]]) -> str:
    out = io.StringIO(newline="")
    writer = csv.writer(out, dialect="excel")
    writer.writerow(header)
    writer.writerows(body)
    return out.getvalue()


HEADER = ["id", "title", "status", "date", "parent", "is_done", "tags", "description"]


async def meta(engine, board, title) -> dict:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT field_meta FROM cards WHERE board_id = :b AND title = :t"),
                {"b": board, "t": title},
            )
        ).scalar_one()


async def number_of(engine, board, title) -> int:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT number FROM cards WHERE board_id = :b AND title = :t"),
                {"b": board, "t": title},
            )
        ).scalar_one()


async def test_replace_makes_the_board_match_the_file(c, database_url, engine):
    board = await fixture_board(c)
    body = rows(await export(c, board))
    untouched = await meta(engine, board, "'quoted' start")
    by_title = {r[1]: r for r in body}
    by_title["Plan the hackathon"][1] = "Plan the party"
    by_title["Done thing"][2] = "Doing"
    body.remove(by_title["'+1 for pizza"])  # cells keep the formula escape (plan §3.6)
    deleted_number = await number_of(engine, board, "Deleted later")
    body.append([str(deleted_number), "Deleted later", "Todo", "", "", "false", "", ""])
    body.append(["", "Brand new", "QA", "", "", "false", "x", ""])
    body.append(["", "New kid", "", "", by_title["Plan the hackathon"][0], "false", "", ""])
    edited = to_csv(HEADER, body)

    dry = vwk(database_url, "board", "import", board, "--replace", "--dry-run", stdin=edited)
    assert dry.returncode == 0, dry.stderr
    assert "would change" in dry.stdout
    r = vwk(database_url, "board", "import", "fixture ✓", "--replace", stdin=edited)
    assert r.returncode == 0, r.stderr
    assert "2 new, 3 updated, 1 deleted cards; new columns: QA" in r.stdout, r.stdout

    after = rows(await export(c, board))
    titles = [(r[1], r[2]) for r in after]
    assert titles[:5] == [
        ("Plan the party", "Todo"),
        ("Book a room", ""),
        ('\'=HYPERLINK("x")', ""),
        ("New kid", ""),
        ("Deleted later", "Todo"),
    ]
    assert ("Done thing", "Doing") in titles
    assert ("Brand new", "QA") in titles
    assert "'+1 for pizza" not in {t for t, _ in titles}
    # Cards the file didn't change keep their numbers and their stamps.
    assert await number_of(engine, board, "Deleted later") == deleted_number
    assert await meta(engine, board, "'quoted' start") == untouched

    # The board now is the file: replacing with its own export changes nothing.
    again = vwk(database_url, "board", "import", board, "--replace", stdin=to_csv(HEADER, after))
    assert again.returncode == 0, again.stderr
    assert "0 new, 0 updated, 0 deleted" in again.stdout
    assert rows(await export(c, board)) == after


async def test_cli_export_and_import_round_trip(c, database_url, engine, tmp_path):
    board = await fixture_board(c)
    first = await export(c, board)
    out = vwk(database_url, "board", "export", board, str(tmp_path / "board.csv"))
    assert out.returncode == 0, out.stderr
    assert (tmp_path / "board.csv").read_bytes() == first

    made = vwk(database_url, "board", "create", "Copy", "--owner", "alice")
    assert made.returncode == 0, made.stderr
    copy = made.stdout.strip()
    uuid.UUID(copy)
    r = vwk(database_url, "board", "import", copy, str(tmp_path / "board.csv"), "--replace")
    assert r.returncode == 0, r.stderr
    assert await export(c, copy) == first  # numbers kept, every field the same

    listed = vwk(database_url, "board", "list")
    assert f"{copy}\tCopy\talice\t" in listed.stdout


async def test_import_refusals(c, database_url, engine, alice):
    board, _ = await new_board(c, "Same")
    await new_board(c, "Same")
    r = vwk(database_url, "board", "import", "same", stdin="title\r\nx\r\n")
    assert r.returncode == 1 and "2 boards are called" in r.stderr
    r = vwk(database_url, "board", "import", "nope", stdin="title\r\nx\r\n")
    assert r.returncode == 1 and "no board" in r.stderr
    r = vwk(database_url, "board", "import", board, stdin="id,title\r\n1,\r\n")
    assert r.returncode == 1 and "title is empty" in r.stderr

    bob = await add_user(engine, "bob", PW)
    await add_member(engine, uuid.UUID(board), bob, "viewer")
    r = vwk(database_url, "board", "import", board, "--as", "bob", stdin="title\r\nx\r\n")
    assert r.returncode == 1, r.stdout
    assert rows(await export(c, board)) == []
