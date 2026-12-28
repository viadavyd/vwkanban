# VWKanban

A fast, keyboard-first (vim-style) kanban with real-time collaboration. One
`docker compose up` runs it: PostgreSQL, the app (FastAPI) and nginx serving the web UI.
It fits a 1 GB VPS. MIT licensed.

## Quick start

You need Docker with the Compose plugin. The images are prebuilt, so nothing is compiled
on your server.

```sh
git clone https://github.com/viadavyd/vwkanban.git
cd vwkanban
cp .env.example .env
chmod 600 .env    # it holds passwords: nobody else on the server may read it
```

Edit four values in `.env`:

| Variable | Set it to |
|---|---|
| `PUBLIC_URL` | the exact address people open, e.g. `http://kanban.example.com` (scheme, host and port if not 80) |
| `POSTGRES_PASSWORD` | a long random string, e.g. from `openssl rand -hex 16` |
| `ADMIN_PASSWORD` | the first admin's password, 8+ characters (the user is `ADMIN_USERNAME`, default `admin`). Easy ones like `password123` are refused |
| `HTTP_PORT` | the host port nginx listens on (default `80`) |

Then start it and check that it is up:

```sh
docker compose up -d --wait
curl http://localhost/api/healthz
```

`curl` should print `{"status":"ok","db":"ok"}`. Use your `HTTP_PORT` if it isn't 80. Open
`PUBLIC_URL` in a browser and log in as the admin. The admin is created on first start,
when there are no users yet. Changing `ADMIN_PASSWORD` later does nothing; use
`vwk user passwd` instead. If you can't log in, run `docker compose logs app`: "NO ADMIN
CREATED" there says what is wrong with the password. Fix it in `.env` and run
`docker compose up -d` again.

It serves plain HTTP, so anyone on the way can read passwords and boards. On the open
internet, turn on [HTTPS](#https).

## Accounts

There are no public signups by default. Add users from the server:

```sh
docker compose exec app vwk user create alice    # prompts for the password (8+ characters) twice
docker compose exec app vwk user passwd alice    # set a new password
docker compose exec app vwk user list
docker compose exec app vwk user remove alice    # disable the account
docker compose exec app vwk user enable alice    # let a removed user log in again
```

`remove` logs the user out and takes them off every board. Each board they own passes to the
editor who was added first, or to a viewer if it has no editor. If one of their boards has no other member, nothing changes and
the command lists those boards: add a member or delete the board, then try again. Their
cards stay, and the username stays taken. `enable` doesn't give boards back.

To change your own password, press `P` on the dashboard. This browser stays logged in, your
other devices are logged out, and your tokens for AI agents stop working (make new ones with
`T`). `vwk user passwd` does the same, and logs out every browser.

For scripts, `--password-stdin` reads the password from stdin:

```sh
printf '%s\n' "$PASSWORD" | docker compose exec -T app vwk user create bob --password-stdin
```

**Self-service signup:** set `ALLOW_SIGNUP=true` in `.env` and run `docker compose up -d`.
The login page then shows a "Sign up" link, and anyone who can reach the site can make an
account. A new board is private to its owner. Press `M` on a board to add members by
username. They can edit; `r` there switches a member to a viewer, who can only read, and back.

## Keys

Everything works from the keyboard. Press `?` on any screen for the complete list.
`Esc` / `Ctrl+C` always go back one level: field → card → board → dashboard.

- **Dashboard:** `h j k l` move, `Enter` opens, `a` new board, `r` rename, `d` delete
  (type the board's title to confirm), `P` change your password, `Q` log out.
- **Board:** `h l` columns, `j k` cards (with counts: `3j`), `gg`/`G` first/last card,
  `5G` 5th card, `/` search (`#tag`, `#12` = card 12) and `n`/`N` next/previous match,
  `i` open, `a`/`A` new card below/above, `Space` done, `y` copy, `x` mark for move,
  `p`/`P` paste or move it below/above, `d` delete, `u` undo, `Ctrl+r` redo,
  `s a/r/c/d` columns, `H`/`L` move a column, `M` members, `U` activity history,
  `E` export CSV, `I` import CSV.
- **Card:** `j k` rows, `i`/`a` edit in vim, `o`/`O` new child, `J`/`K` move a child,
  `Space` done, `d` delete a child, `u` undo, `Ctrl+r` redo. In a field: full vim, plus
  `:w`, `:wq` / `:x`, `:q`, `:q!` (drop my changes), `:w!` (save over a teammate's change)
  and `:e!` (take theirs).

## Backup and restore

Everything lives in PostgreSQL, in the `pgdata` volume. To make a backup:

```sh
(umask 077; docker compose exec -T db pg_dump -U vwkanban -Fc vwkanban > vwkanban.dump)
```

The dump holds every board and the password hashes, so keep it as private as `.env`. Copy `vwkanban.dump` off the server, e.g. from a nightly cron job. To restore it, replacing
everything in the database:

```sh
docker compose stop app
docker compose exec -T db pg_restore -U vwkanban -d vwkanban --clean --if-exists --single-transaction < vwkanban.dump
docker compose start app
```

A restore also brings back the logins and agent tokens of that day. If you restore because
someone got in, end them all before `start app`:

```sh
docker compose exec -T db psql -U vwkanban -c "TRUNCATE sessions, api_tokens"
```

To restore on a new server, run the quick start first, then the three commands above.

## HTTPS

The stack serves plain HTTP unless you turn HTTPS on. Then [Caddy](https://caddyserver.com)
runs in front of it, and gets and renews a free certificate by itself. You need:

- a domain whose DNS points at the server
- ports 80 and 443 free on the server and open in its firewall

Set two lines in `.env`:

```sh
COMPOSE_FILE=compose.yaml:compose.https.yaml
PUBLIC_URL=https://kanban.example.com
```

Then run:

```sh
docker compose up -d --wait
docker compose logs caddy    # "certificate obtained successfully"
```

If `PUBLIC_URL` starts with `http://`, Caddy stops and says so in `docker compose logs caddy`.
`http://` addresses redirect to `https://`, and everyone has to log in again. `HTTP_PORT` is
not used. To go back, remove the `COMPOSE_FILE` line, set `PUBLIC_URL` to the `http://`
address and run `docker compose up -d --remove-orphans`. Browsers remember for 30 days that
the site is HTTPS only (HSTS) and refuse the `http://` address until then.

If you set up Caddy by hand with an earlier version of this page, delete your
`compose.override.yaml`, `Caddyfile` and `real-ip.conf` first.

**Your own proxy instead:** leave `COMPOSE_FILE` out and set `PUBLIC_URL` to the `https://`
address. Set `HTTP_PORT=127.0.0.1:8080` so only the server itself reaches nginx, and have
the proxy forward to that port and set `X-Forwarded-For`. Mount `docker/real-ip.conf` into
`web` as `compose.https.yaml` does, so that logins are limited per client.

## Upgrade

```sh
docker compose pull && docker compose up -d
```

Database migrations run when the app starts. To stay on a release, set `VWK_VERSION` in
`.env` to a tag (default `latest`). A tag is safer: what runs changes only when you change
it. Make a [backup](#backup-and-restore) first.

## Building the images yourself

```sh
docker compose up -d --build
```

This builds the frontend with Node inside Docker. On a small VPS, use the prebuilt
images.

## Troubleshooting

- **Logging in or saving fails with "bad or missing Origin"**: `PUBLIC_URL` isn't the
  address in the browser's address bar. Scheme, host and port must match exactly, so an
  `https://` `PUBLIC_URL` doesn't work over plain HTTP (and the `Secure` cookie wouldn't
  be sent there either).
- **Everyone gets "too many requests" at login behind a proxy**: nginx sees only the
  proxy's address. Mount `docker/real-ip.conf` as described [above](#https).
- **`password authentication failed for user "vwkanban"` in the app's log**: `POSTGRES_PASSWORD`
  was changed after the database was created. Set the same one in the database:
  `docker compose exec db psql -U vwkanban -c '\password vwkanban'`, then
  `docker compose up -d`.
- **An exported CSV looks wrong in Excel**: where Excel splits cells at `;` (many European
  settings), don't double-click the file. Import it with Data → From Text/CSV and the comma as
  the delimiter. That also keeps a teammate's text after a `;` from running as a formula.
- **"a board holds at most …"**: a board has room for 10 000 cards and 5 MB of text.
- **"too many attempts for this user"**: someone guessed wrong passwords for that account too
  often. Browsers that are logged in keep working. Wait a minute, or clear the count with
  `docker compose restart app`.
- **Logs**: `docker compose logs app` (or `db`, `web`). `docker compose ps` shows health.

## Checks

- `scripts/deploy-check.sh`: run in a fresh checkout (no `.env`). It does the quick start
  with generated passwords on port 8089, waits until healthy, logs in over plain HTTP,
  prints the time (must be under 3 minutes) and removes everything again. From a checkout
  that has a `.env`, run `make deploy-check`, which uses a temporary clone. With `--https`
  it checks the HTTPS setup on `https://localhost` (ports 80 and 443 must be free).
- `make perf`: every performance target of the project (deploy time, memory, bundle size,
  board load, real-time latency, UI responsiveness), enforced, on a throwaway stack. It
  needs Docker, uv, Node 22 and sudo (for `tc netem`).

Development commands (tests, local dev servers, lint) are in [`AGENTS.md`](AGENTS.md#commands).

## License

[MIT](LICENSE)
