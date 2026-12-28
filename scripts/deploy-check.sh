#!/usr/bin/env bash
# Plan §7 cold-deploy check, from a checkout without a .env (the README's quick start):
# cp .env.example .env, edit 4 values, docker compose up -d → healthy, then log in over
# plain HTTP with a non-localhost hostname. Fails if that takes 180 s or more.
#
#   scripts/deploy-check.sh [--build] [--keep] [--port 8089] [--host vwk.test] [--https]
#
#   --build  build the images from this checkout instead of pulling them
#   --keep   leave the stack (and its .env) running; otherwise `down -v` at the end
#   --host   the hostname in PUBLIC_URL (curl resolves it to 127.0.0.1, so no /etc/hosts)
#   --https  check compose.https.yaml instead, on https://localhost (ports 80 and 443 must
#            be free). Caddy signs localhost itself, so no domain is needed.
#
# It runs as compose project $VWK_PROJECT (default vwk-deploy-check), so it never touches
# another stack on this machine, e.g. your `vwkanban` one.
set -euo pipefail

build=() keep=0 port=8089 host=vwk.test https=0 limit=180
while [ $# -gt 0 ]; do
  case "$1" in
    --build) build=(--build) ;;
    --keep) keep=1 ;;
    --port) port=$2; shift ;;
    --host) host=$2; shift ;;
    --https) https=1 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
project=${VWK_PROJECT:-vwk-deploy-check}
url="http://$host:$port"
if [ "$https" -eq 1 ]; then host=localhost port=443 url=https://localhost; fi

cd "$(dirname "$0")/.."
if [ -e .env ]; then
  echo "deploy-check needs a fresh .env: run it in a clean checkout (this one has a .env)" >&2
  exit 2
fi

dc() { docker compose -p "$project" "$@"; }
finish() {
  status=$?
  if [ "$status" -ne 0 ]; then dc logs --tail 50 >&2 || true; fi
  if [ "$keep" -eq 0 ]; then
    dc down -v --remove-orphans >/dev/null 2>&1 || true
    rm -f .env
  fi
  rm -f "${jar:-}" "${headers:-}" "${ca:-}"
  exit "$status"
}
trap finish EXIT

# The 4 edits the README asks for.
cp .env.example .env
sed -i \
  -e "s|^PUBLIC_URL=.*|PUBLIC_URL=$url|" \
  -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(openssl rand -hex 16)|" \
  -e "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=$(openssl rand -hex 16)|" \
  -e "s|^HTTP_PORT=.*|HTTP_PORT=$port|" \
  .env
if [ "$https" -eq 1 ]; then
  sed -i 's|^#COMPOSE_FILE=|COMPOSE_FILE=|' .env
  grep -q '^COMPOSE_FILE=compose.yaml:compose.https.yaml$' .env
fi
admin=$(sed -n 's/^ADMIN_USERNAME=//p' .env)
password=$(sed -n 's/^ADMIN_PASSWORD=//p' .env)

start=$(date +%s)
dc up -d "${build[@]}" --wait --wait-timeout "$limit"

tls=()
if [ "$https" -eq 1 ]; then
  # Trust Caddy's own authority, as a browser trusts a public one.
  ca=$(mktemp)
  for _ in $(seq 20); do
    dc exec -T caddy cat /data/caddy/pki/authorities/local/root.crt >"$ca" 2>/dev/null && break
    sleep 1
  done
  tls=(--cacert "$ca")
  # An http:// PUBLIC_URL must stop Caddy with a clear message, not serve plain HTTP.
  # (Caddy is meant to exit 1 here, so keep its status out of pipefail.)
  refused=$(dc run --rm --no-deps -T -e PUBLIC_URL=http://localhost caddy 2>&1 || true)
  grep -q 'must start with https://' <<<"$refused" ||
    { echo "FAIL: http:// PUBLIC_URL not refused" >&2; exit 1; }
fi
curl_() { curl -fsS "${tls[@]}" --resolve "$host:$port:127.0.0.1" "$@"; }
curl_ "$url/api/healthz" | grep -q '"status":"ok"'
curl_ "$url/" | grep -q '<div id="app">'

# Log in: the session cookie must be HttpOnly, and Secure only over HTTPS.
jar=$(mktemp) headers=$(mktemp)
curl_ -D "$headers" -c "$jar" -o /dev/null -H "Origin: $url" \
  -H 'Content-Type: application/json' \
  -d "{\"username\":\"$admin\",\"password\":\"$password\"}" "$url/api/auth/login"
cookie=$(grep -iE '^set-cookie: (__Host-)?vwk_session=' "$headers")
echo "$cookie" | grep -qi 'httponly'
if [ "$https" -eq 1 ]; then
  echo "$cookie" | grep -qi 'secure' || { echo "FAIL: the cookie isn't Secure" >&2; exit 1; }
elif echo "$cookie" | grep -qi 'secure'; then
  echo "FAIL: the session cookie is Secure over plain HTTP" >&2
  exit 1
fi
curl_ -b "$jar" "$url/api/auth/me" | grep -q "\"username\":\"$admin\""
fail() { echo "FAIL: $1" >&2; exit 1; }

# The protections that live in the containers' setup, not in the code.
code() { curl -s "${tls[@]}" --resolve "$host:$port:127.0.0.1" -o /dev/null -w '%{http_code}' "$@"; }
asset=$(curl_ "$url/" | grep -o '/assets/[^"]*\.js' | head -1)
for path in / "$asset" /api/healthz /api/nothing-here; do
  got=$(curl -s "${tls[@]}" --resolve "$host:$port:127.0.0.1" -o /dev/null -D - "$url$path")
  for h in "content-security-policy: default-src 'none'" 'x-content-type-options: nosniff' \
    'x-frame-options: deny'; do
    grep -qiF "$h" <<<"$got" || fail "$path has no $h"
  done
done
big=$(mktemp)
head -c 700000 /dev/zero | tr '\0' ' ' >"$big"
for path in /api/boards /api/mcp /api/auth/login; do
  [ "$(code --data-binary @"$big" -H 'Content-Type: application/json' "$url$path")" = 413 ] ||
    fail "$path takes a 700 KB body"
done
rm -f "$big"
dc exec -T web getent hosts db >/dev/null && fail "nginx can reach the database"
dc exec -T app python - <<'PY' || fail "the app container isn't locked down"
import pathlib
status = pathlib.Path("/proc/self/status").read_text()
assert "CapEff:\t0000000000000000" in status and "NoNewPrivs:\t1" in status, status
try:
    pathlib.Path("/app/x").write_text("x")
except OSError:
    pass
else:
    raise SystemExit("the filesystem is writable")
PY
if [ "$https" -eq 1 ]; then
  curl_ -o /dev/null -D - "$url/" | grep -qi '^strict-transport-security: max-age=' || fail "no HSTS"
  curl -sS -o /dev/null -w '%{http_code} %{redirect_url}' http://localhost/b/x |
    grep -q '^30[18] https://localhost/b/x$' || fail "http doesn't redirect to https"
  [ -z "$(dc port web 80 2>/dev/null | grep -v ':0$')" ] || fail "nginx is reachable past Caddy"
  board=$(curl_ -b "$jar" -H "Origin: $url" -H 'Content-Type: application/json' \
    -d '{"title":"https"}' "$url/api/boards" | sed 's/.*"id":"\([^"]*\)".*/\1/')
  # (the socket stays open until curl's time is up, hence `|| true`)
  ws=$(curl_ -i -N --http1.1 --max-time 3 -b "$jar" -H "Origin: $url" -H 'Connection: Upgrade' \
    -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
    -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' "$url/api/boards/$board/ws" 2>/dev/null |
    head -1 || true)
  [[ $ws == "HTTP/1.1 101"* ]] || fail "no WebSocket through Caddy: $ws"
  # The login limit must count the client's address: not Caddy's, nor one the client sends.
  codes=$(for i in 1 2 3 4 5 6 7; do
    curl -s "${tls[@]}" -o /dev/null -w '%{http_code} ' -H "Origin: $url" \
      -H "X-Forwarded-For: 203.0.113.$i" -H 'Content-Type: application/json' \
      -d '{"username":"x","password":"y"}' "$url/api/auth/login"
  done)
  [[ $codes == *429* ]] || fail "a made-up X-Forwarded-For gets past the login limit: $codes"
  caddy_ip=$(dc exec -T caddy hostname -i | tr -d '[:space:]')
  seen=$(dc logs --no-log-prefix web | awk '/"POST \/api\/auth\/login/ {print $1}' | sort -u)
  case $'\n'"$seen"$'\n' in
    *$'\n'"$caddy_ip"$'\n'* | *203.0.113.* | $'\n\n') fail "nginx counts logins by: $seen" ;;
  esac
fi
elapsed=$(($(date +%s) - start))

echo "deploy-check: healthy and logged in at $url in ${elapsed} s (limit ${limit} s)"
if [ "$elapsed" -ge "$limit" ]; then
  echo "FAIL: cold deploy took ${elapsed} s" >&2
  exit 1
fi
