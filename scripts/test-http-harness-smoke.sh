#!/usr/bin/env bash
# Self-test Tier 1 http-harness-smoke with a local mock Odoo login + load_menus.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/lib/http-harness-smoke.sh
source "$REPO/scripts/lib/http-harness-smoke.sh"

PORT="${HARNESS_MOCK_PORT:-18765}"
BASE="http://127.0.0.1:${PORT}"

mock_py="$(mktemp /tmp/harness-mock-server-XXXX.py)"
cat >"$mock_py" <<PY
from http.server import BaseHTTPRequestHandler, HTTPServer
import json

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/web/webclient/load_menus":
            body = json.dumps({"root": {"children": [], "id": "root"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/web/login":
            body = (
                b'<html><form action="/web/login" method="post">'
                b'<input type="hidden" name="csrf_token" value="mock-csrf-token"/>'
                b"</form></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        if self.path == "/web/login":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            if "csrf_token=mock-csrf-token" not in body:
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(303)
            self.send_header("Set-Cookie", "session_id=mock; Path=/")
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

HTTPServer(("127.0.0.1", ${PORT}), Handler).serve_forever()
PY

python3 "$mock_py" &
mock_pid=$!
cleanup() { kill "$mock_pid" 2>/dev/null || true; rm -f "$mock_py"; }
trap cleanup EXIT

for _ in $(seq 1 30); do
  if curl -sS -o /dev/null --max-time 1 "$BASE/web/login"; then
    break
  fi
  sleep 0.1
done

export STAGING_HARNESS_LOGIN="harness:secret"
unset STAGING_BASIC_AUTH_USER STAGING_BASIC_AUTH_PASSWORD

fail=0
if http_harness_smoke "$BASE"; then
  echo "$HARNESS_HTTP_MSG"
else
  rc=$?
  echo "$HARNESS_HTTP_MSG"
  if [[ "$rc" -eq 2 ]]; then
    echo "unexpected SKIP"
    fail=1
  else
    fail=1
  fi
fi

# Negative: HTML body should fail JSON check
echo
echo "==> negative: HTML load_menus body"
neg_py="$(mktemp /tmp/harness-mock-neg-XXXX.py)"
cat >"$neg_py" <<PY
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/web/login":
            body = (
                b'<html><input type="hidden" name="csrf_token" value="mock-csrf-token"/></html>'
            )
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/web/webclient/load_menus":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<!DOCTYPE html><html>error</html>")
            return
        self.send_response(404)
        self.end_headers()
    def do_POST(self):
        if self.path == "/web/login":
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode(
                "utf-8", errors="replace"
            )
            if "csrf_token=mock-csrf-token" not in body:
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(303)
            self.send_header("Set-Cookie", "session_id=mock; Path=/")
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

HTTPServer(("127.0.0.1", ${PORT}), Handler).serve_forever()
PY
kill "$mock_pid" 2>/dev/null || true
python3 "$neg_py" &
mock_pid=$!
sleep 0.3
if http_harness_smoke "$BASE"; then
  echo "FAIL  expected HTML body to fail"
  fail=1
else
  echo "$HARNESS_HTTP_MSG"
  if [[ "$HARNESS_HTTP_MSG" != *"HTML"* ]]; then
    fail=1
  fi
fi
rm -f "$neg_py"

# Negative: timestamped load_menus path (Odoo 19 returns 404; harness must use bare URL)
echo
echo "==> negative: timestamped load_menus path -> 404"
ts_py="$(mktemp /tmp/harness-mock-ts-XXXX.py)"
cat >"$ts_py" <<PY
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/web/login":
            body = (
                b'<html><input type="hidden" name="csrf_token" value="mock-csrf-token"/></html>'
            )
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/web/webclient/load_menus":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"root": {"children": [], "id": "root"}}')
            return
        if self.path.startswith("/web/webclient/load_menus/"):
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        if self.path == "/web/login":
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode(
                "utf-8", errors="replace"
            )
            if "csrf_token=mock-csrf-token" not in body:
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(303)
            self.send_header("Set-Cookie", "session_id=mock; Path=/")
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

HTTPServer(("127.0.0.1", ${PORT}), Handler).serve_forever()
PY
kill "$mock_pid" 2>/dev/null || true
python3 "$ts_py" &
mock_pid=$!
sleep 0.3
if http_harness_smoke "$BASE"; then
  echo "$HARNESS_HTTP_MSG"
else
  echo "FAIL  harness must GET bare /web/webclient/load_menus (timestamp suffix -> 404 on Odoo 19)"
  echo "$HARNESS_HTTP_MSG"
  fail=1
fi
rm -f "$ts_py"

echo
if [[ "$fail" -ne 0 ]]; then
  echo "test-http-harness-smoke: FAIL"
  exit 1
fi
echo "test-http-harness-smoke: PASS"
exit 0