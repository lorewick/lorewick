"""Lorewick server entry point.

Run:  python3 run.py [--port N] [--no-browser] [--data-dir PATH]
Default port 8766; overridable via --port or the PORT environment variable.
--data-dir is resolved by run.py before imports; main validates it matches.

HTTP layer responsibilities:
- binds loopback only by default (the app has no auth; /api/state exposes the
  config). Optional LAN mode (Settings → Local network) rebinds to 0.0.0.0
  live: non-loopback clients then need the access token on every /api/* call
  (the QR code encodes http://<ip>:<port>/?k=<token>);
- anti-CSRF / anti-DNS-rebinding guard (Host + Origin checks) — kept in full
  for loopback clients;
- POST /api/* requires Content-Type: application/json (a foreign page cannot
  produce it without a CORS preflight, which this server never answers);
- request body limit;
- proper status codes (400/401/403/404/413/415/500/503) instead of 200+ok:false;
- Server-Sent Events for POST /api/generate/stream;
- static files from web/ with a realpath-checked sandbox (open to LAN clients:
  the static files are not secret, and X-Frame-Options DENY blocks embedding);
- security headers on every response.
"""

import argparse
import errno
import getpass
import gzip
import json
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "web")

# the app version — single source of truth in server/version.py (banner,
# scanner User-Agent and the backup manifest all read it from there)
from .version import APP_VERSION

# Refuse request bodies larger than this (the app is single-user; a browser
# never legitimately needs more). Protects against accidental/abusive floods.
MAX_BODY = 2 * 1024 * 1024
# Exception: the backup import carries a whole archive (base64-inflated), so
# it may legitimately be much larger than a config/chat request.
MAX_BODY_IMPORT = 64 * 1024 * 1024

from server import api, backup, characters, llm, osutil, paths, storage

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


class ClientGone(Exception):
    """The SSE client disconnected — stop producing frames (and tokens)."""


# Security headers on EVERY response (P1-10). CSP is the second line of
# defence after the escape-first markdown renderer: even a renderer bug
# could not load a script, frame, or connect anywhere but 'self'.
# 'unsafe-inline' in style-src is required — JS sets element.style and the
# markup carries inline styles; removing it is a separate cleanup task.
_CSP = (
    "default-src 'self'; script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; object-src 'none'; "
    "form-action 'self'"
)
# microphone is allowed only for our own origin (browser dictation);
# camera and geolocation stay off on every response
_PERMS = "camera=(), microphone=(self), geolocation=()"


# P2-04: cap on concurrent worker threads. ThreadingHTTPServer spawns one
# thread per connection without limit — on LAN that is a slowloris/DoS hole.
# Over the cap a connection is dropped with a quick 503 instead.
_MAX_WORKERS = 32
_SLOTS = threading.BoundedSemaphore(_MAX_WORKERS)

# P2-05: SSE keep-alive — an idle stream (the model is thinking) gets a
# comment ping this often, so NATs/proxies do not drop the connection.
_SSE_PING_INTERVAL = 15.0


def _send_security_headers(send):
    send("X-Content-Type-Options", "nosniff")
    send("X-Frame-Options", "DENY")
    send("Referrer-Policy", "no-referrer")
    send("Content-Security-Policy", _CSP)
    send("Permissions-Policy", _PERMS)


def _resolve_static_target(
    web_dir,
    url_path,
    pathmod=os.path,
    realpath=os.path.realpath,
    normcase=os.path.normcase,
):
    """Resolve a URL path to a file inside web_dir on every OS.

    URL separators are always '/', while os.path.normpath('/x') returns a
    leading backslash on Windows and os.path.join then treats it as an
    absolute path on the current drive (403 for every asset). Splitting the
    URL and joining components avoids that; the realpath check stays as the
    traversal/symlink sandbox.
    """
    raw = unquote(str(url_path or "").split("?", 1)[0].split("#", 1)[0])
    if "\x00" in raw:
        return None
    parts = []
    for piece in raw.replace("\\", "/").split("/"):
        if piece in ("", "."):
            continue
        # '..' escapes the root; ':' is a Windows drive/ADS separator.
        if piece == ".." or ":" in piece:
            return None
        parts.append(piece)
    root = realpath(str(web_dir))
    full = realpath(pathmod.join(root, *parts))
    root_cmp = normcase(root)
    full_cmp = normcase(full)
    if full_cmp != root_cmp and not full_cmp.startswith(root_cmp + pathmod.sep):
        return None
    return full


class Handler(BaseHTTPRequestHandler):
    # P2-04: keep-alive (HTTP/1.1). Every response already carries an exact
    # Content-Length, so the browser can reuse pooled connections.
    protocol_version = "HTTP/1.1"
    # P2-04: socket timeout — a stalled or idle client (slowloris) must not
    # occupy a worker thread forever. SSE is unaffected: it only writes
    # frames and never blocks on a read while streaming.
    timeout = 30
    # Don't advertise the Python version in every response header.
    server_version = "Lorewick"
    sys_version = ""
    _head_only = False

    def version_string(self):
        return f"Lorewick/{APP_VERSION}"

    def log_message(self, fmt, *args):
        pass  # quiet console

    def handle(self):
        # P2-04: thread cap — over the limit, refuse fast and close.
        if not _SLOTS.acquire(blocking=False):
            try:
                # send_response() is unusable here: requestline/request_version
                # do not exist before the first request is parsed, so the
                # overload reply is written raw and deliberate
                self.wfile.write(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: text/plain; charset=utf-8\r\n"
                    b"Content-Length: 0\r\n"
                    b"Connection: close\r\n\r\n"
                )
            except OSError:
                pass
            self.close_connection = True
            return
        try:
            super().handle()
        except TimeoutError:
            pass  # idle keep-alive or a stalled client — close quietly
        finally:
            _SLOTS.release()

    def _send(self, code, ctype, data, extra_headers=None, cache="no-store"):
        extra = dict(extra_headers or {})
        # P2-03: gzip the text answers (HTML/CSS/JS/JSON) when the client
        # can take it; SSE never reaches here and binaries are not text/*.
        # mtime=0 keeps the compressed bytes deterministic.
        if "gzip" in (
            self.headers.get("Accept-Encoding") or ""
        ).lower() and ctype.startswith(("text/", "application/json")):
            data = gzip.compress(data, mtime=0)
            extra["Content-Encoding"] = "gzip"
            extra["Vary"] = "Accept-Encoding"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        # P2-02: API answers stay no-store; static files pass "no-cache"
        # (store + always revalidate — the browser then saves a full
        # re-download via ETag/304)
        self.send_header("Cache-Control", cache)
        # cheap hardening: never sniff types, never embed in a frame,
        # CSP + Permissions-Policy on every response (P1-10)
        _send_security_headers(self.send_header)
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if not self._head_only:
            self.wfile.write(data)

    def _json(self, code, payload):
        self._send(
            code,
            "application/json; charset=utf-8",
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )

    def _reject(self, code, msg):
        # BE-12: an early refusal (401/403/415/400/413) may leave an unread
        # body in rfile; on a keep-alive connection the next request would
        # be parsed out of those leftovers. Close instead of desyncing.
        self.close_connection = True
        self._json(code, {"ok": False, "error": msg})

    def _guard(self):
        """Anti CSRF / anti DNS-rebinding check. Returns None when allowed.

        - Host must be loopback: a malicious page that points its own domain
          at 127.0.0.1 (DNS rebinding) would otherwise read /api/state, which
          exposes the config (the API key itself is stripped since P1-12,
          replaced by api_key_set).
        - Origin, when present (browsers always send it on cross-origin
          requests), must be one of our own origins.
        """
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        if host not in (
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            "127.0.0.1",
            "localhost",
        ):
            return (403, "forbidden host")
        origin = self.headers.get("Origin")
        if origin is not None and origin not in (
            f"http://127.0.0.1:{port}",
            f"http://localhost:{port}",
        ):
            return (403, "forbidden origin")
        return None

    def _gate(self, path):
        """Access gate for every request. Returns None when allowed, else
        (code, message).

        Loopback clients keep the strict Host/Origin guard — the app is
        single-user by design and this machine always gets in without a
        token. Non-loopback clients may only reach the app when LAN mode is
        enabled, and every /api/* call must then carry the access token
        (?k=…, constant-time compared). Static files stay open for them: the
        files are not secret (the QR URL carries the token, and
        X-Frame-Options DENY blocks embedding).
        """
        ip = self.client_address[0]
        if ip.startswith("127.") or ip == "::1":
            return self._guard()
        cfg = storage.config_store.get()
        if not cfg.get("lan"):
            return (403, "LAN access is disabled")
        if path.startswith("/api/"):
            token = (parse_qs(urlparse(self.path).query).get("k") or [""])[0]
            expected = str(cfg.get("lan_token") or "")
            # compare_digest only accepts ASCII str or bytes; a hand-typed or
            # URL-mangled token can carry non-ASCII and raise TypeError, which
            # would kill the request with no response at all
            if not expected or not secrets.compare_digest(
                token.encode("utf-8", "ignore"), expected.encode("utf-8")
            ):
                return (401, "invalid or missing access token")
        return None

    def _request_rebind(self, new_host):
        """LAN toggle: answer first, then rebuild the server on the new bind
        address. The short delay lets the config response reach the client
        before the listening socket goes away."""
        srv = self.server
        srv.rebind_to = new_host
        threading.Timer(0.25, srv.shutdown).start()

    def _api_dispatch(self, method, path, body):
        try:
            payload = api.handle(method, path, body)
            if isinstance(payload, dict) and payload.get("rebind"):
                self._request_rebind(str(payload["rebind"]))
            self._json(200, payload)
        except api.ApiError as e:
            payload = {"ok": False, "error": str(e)}
            if e.key:  # machine-readable id the web UI translates via i18n
                payload["error_key"] = e.key
            self._json(e.code, payload)
        except llm.LLMError as e:
            self._json(
                503,
                {
                    "ok": False,
                    "error": f"Model unavailable: {e}",
                    "error_key": "err.model_unreachable",
                },
            )
        except ValueError as e:
            self._json(400, {"ok": False, "error": str(e)})
        except Exception as e:
            storage.log_operation("api_err", f"{path}: {type(e).__name__}: {e}")
            self._json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    # ---------------------------------------------------------------- GET

    def do_GET(self):
        path = self.path.split("?")[0]
        bad = self._gate(path)
        if bad:
            self._reject(*bad)
            return
        if path.startswith("/api/"):
            self._api_dispatch("GET", path, {})
            return
        self._serve_static(path)

    def do_HEAD(self):
        """HEAD = GET headers without the body (health checks, curl -I)."""
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    # ---------------------------------------------------------------- POST

    def do_POST(self):
        path = self.path.split("?")[0]
        bad = self._gate(path)
        if bad:
            self._reject(*bad)
            return
        # A browser can only send Content-Type: application/json cross-origin
        # after a CORS preflight, which this server deliberately does not
        # answer — so requiring it blocks CSRF from foreign pages.
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if path.startswith("/api/") and ctype != "application/json":
            self._reject(415, "POST /api/* requires Content-Type: application/json")
            return
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            self._reject(400, "bad Content-Length")
            return
        if length < 0:
            # a negative length is truthy and rfile.read(-1) would block until
            # EOF — reject it up front instead of hanging the worker thread
            self._reject(400, "bad Content-Length")
            return
        # character cards can carry a full character_book and a wallpaper is
        # a base64-inflated image — these routes get the generous limit.
        # import_png is here too: a wild PNG card embeds full character art and
        # routinely exceeds the plain limit, and it is the same card as JSON.
        limit = (
            MAX_BODY_IMPORT
            if path.rstrip("/")
            in (
                "/api/backup/import",
                "/api/characters/import",
                "/api/characters/parse",
                "/api/characters/import_png",
                "/api/characters/avatar/set",
                "/api/wallpaper/set",
            )
            else MAX_BODY
        )
        if length > limit:
            # drain (bounded) so the client can finish sending and still
            # receive the 413 cleanly, then reject
            try:
                self.rfile.read(min(length, 16 * 1024 * 1024))
            except OSError:
                pass
            self._reject(413, "request body too large")
            return
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(body, dict):
                body = {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            body = {}

        if path.rstrip("/") == "/api/generate/stream":
            self._serve_sse(path, body)
            return
        self._api_dispatch("POST", path, body)

    # ---------------------------------------------------------------- SSE

    def _serve_sse(self, path, body):
        """Streams a generation as Server-Sent Events.

        Frame format:  event: <name>\\n data: <json>\\n\\n
        Events: meta (generation started) · delta (text piece) ·
                done (finished, carries the saved message id) · error.
        """
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        # P2-04 (HTTP/1.1): the stream has no Content-Length — it ends with
        # the connection. Tell the client up front, and close for real below.
        self.send_header("Connection", "close")
        _send_security_headers(self.send_header)  # P1-10: every response
        self.end_headers()
        broken = {"flag": False}
        write_lock = threading.Lock()  # emit and the ping thread share wfile

        def emit(event, data):
            if broken["flag"]:
                raise ClientGone()
            frame = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            with write_lock:
                try:
                    self.wfile.write(frame.encode("utf-8"))
                    self.wfile.flush()
                except (OSError, ValueError):
                    broken["flag"] = True  # client went away
                    raise ClientGone() from None

        # P2-05: a reconnection hint for EventSource-style clients, then a
        # comment ping every _SSE_PING_INTERVAL seconds — mobile networks and
        # proxies drop silently idle connections while the model thinks.
        # Comment frames (": ...") and the retry line are ignored by the
        # client's frame parser (no data: → null).
        try:
            with write_lock:
                self.wfile.write(b"retry: 3000\n\n")
                self.wfile.flush()
        except (OSError, ValueError):
            storage.log_operation("stream_abort", path)
            self.close_connection = True
            return

        stop_ping = threading.Event()

        def ping_loop():
            while not stop_ping.wait(_SSE_PING_INTERVAL):
                with write_lock:
                    if broken["flag"]:
                        return
                    try:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                    except (OSError, ValueError):
                        broken["flag"] = True
                        return

        ping = threading.Thread(target=ping_loop, daemon=True)
        ping.start()
        try:
            api.handle_stream("POST", path, body, emit)
        except ClientGone:
            # The client aborted: the pipeline rolled the history back; nothing
            # else to do — the connection just closes.
            storage.log_operation("stream_abort", path)
        except Exception as e:
            storage.log_operation("stream_err", f"{type(e).__name__}: {e}")
            try:
                emit("error", {"error": f"{type(e).__name__}: {e}"})
            except Exception:
                pass
        finally:
            # P2-04: end the HTTP/1.1 response with the connection — without
            # this the handler would idle-wait for a next request instead of
            # signalling end-of-stream to the browser
            self.close_connection = True
            stop_ping.set()  # P2-05: the heartbeat thread stops with the stream

    # ---------------------------------------------------------------- static

    def _serve_static(self, path):
        if path in ("/", ""):
            path = "/index.html"
        # sandbox: the resolved path must stay inside web/ (anti traversal)
        full = _resolve_static_target(WEB_DIR, path)
        if not full:
            self._send(403, "text/plain; charset=utf-8", b"forbidden")
            return
        if os.path.isfile(full):
            ext = os.path.splitext(full)[1].lower()
            with open(full, "rb") as f:
                data = f.read()
                st = os.fstat(f.fileno())
            # P2-02: static assets revalidate instead of re-downloading —
            # ETag from the very handle the bytes came from (size+mtime),
            # Cache-Control: no-cache (a cached copy must be revalidated)
            etag = f'"{st.st_size:x}-{int(st.st_mtime):x}"'
            inbound = [
                t.strip() for t in (self.headers.get("If-None-Match") or "").split(",")
            ]
            if etag in inbound:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Vary", "Accept-Encoding")  # cacheable answer
                _send_security_headers(self.send_header)
                self.end_headers()
                return
            self._send(
                200,
                MIME.get(ext, "application/octet-stream"),
                data,
                extra_headers={"ETag": etag},
                cache="no-cache",
            )
        else:
            self._send(404, "text/plain; charset=utf-8", b"not found")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR allows a second process to bind the same port;
    # keep the strict Unix reuse behaviour only on POSIX and use an exclusive
    # bind on Windows so a busy port still reports the friendly error.
    allow_reuse_address = osutil.bind_reuse_allowed()

    def server_bind(self):
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _port_in_use(exc):
    """True for EADDRINUSE on POSIX or WSAEADDRINUSE (10048) on Windows."""
    return (
        getattr(exc, "errno", None) in (errno.EADDRINUSE, 10048)
        or getattr(exc, "winerror", None) == 10048
    )


def _bind_error_message(host, port, exc):
    alt = port + 1 if 0 < port < 65535 else (8767 if port == 8766 else 8766)
    if _port_in_use(exc):
        return (
            f"Port {port} on {host} is already in use.\n"
            f"Try another port: python run.py --port {alt}\n"
            "Or stop the program using this port and try again."
        )
    if (
        isinstance(exc, PermissionError)
        or getattr(exc, "errno", None)
        in (
            errno.EACCES,
            errno.EPERM,
        )
        or getattr(exc, "winerror", None) == 10013
    ):
        return (
            f"Cannot listen on {host}:{port}: permission denied.\n"
            f"Try another port: python run.py --port {alt}"
        )
    return f"Cannot start server on {host}:{port}: {exc}"


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="lorewick",
        description="Lorewick — chat with a lorebook memory (local, zero-dependency)",
    )
    ap.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8766")),
        help="listen port (default 8766, or $PORT)",
    )
    ap.add_argument(
        "--no-browser", action="store_true", help="do not open a browser window"
    )
    ap.add_argument(
        "--data-dir",
        dest="data_dir",
        metavar="PATH",
        help="data directory (default: portable ./data or the OS user-data dir; "
        "or $LOREWICK_DATA_DIR). Applied by run.py before imports",
    )
    ap.add_argument(
        "--backup-export",
        dest="backup_export",
        metavar="FILE",
        help="export all chats+lorebooks to FILE and exit "
        "(-.cmbk with --backup-password encrypts)",
    )
    ap.add_argument(
        "--backup-import",
        dest="backup_import",
        metavar="FILE",
        help="import chats+lorebooks from a backup FILE and exit "
        "(profiles are added as new chats)",
    )
    ap.add_argument(
        "--backup-password",
        dest="backup_password",
        metavar="PASS",
        help="backup password (export: encrypts the file; import: decrypts it)",
    )
    args = ap.parse_args(argv)

    if args.data_dir:
        requested = paths.resolve_data_dir(data_dir=args.data_dir)
        if not paths.same_path(requested, storage.DATA_DIR):
            print(
                "Lorewick: --data-dir must be resolved before server imports; "
                "start with: python run.py --data-dir PATH",
                file=sys.stderr,
            )
            return 2
    print(f"Data directory: {storage.DATA_DIR}", flush=True)

    # P1-09: one instance per data/ — the flock guards against a second
    # process silently overwriting the first one's files (thread locks do
    # not cross processes). The lock is normally taken at storage import
    # (before _bootstrap can write); ensure_data_lock() is idempotent and
    # re-reports an import-time failure here in a friendly way.
    try:
        storage.ensure_data_lock()
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        return 1

    if args.backup_export or args.backup_import:
        # standalone backup operations: run and exit, never start the server
        try:
            if args.backup_export:
                info = backup.export_to_file(args.backup_export, args.backup_password)
                enc = ", encrypted" if info["encrypted"] else ""
                print(
                    f"exported {info['profiles']} profiles to "
                    f"{info['filename']} ({info['bytes']} bytes{enc})"
                )
            else:
                password = args.backup_password
                if not password:
                    with open(args.backup_import, "rb") as f:
                        head = f.read(len(backup.MAGIC))
                    if head == backup.MAGIC:
                        if not sys.stdin.isatty():
                            print(
                                "backup is encrypted — pass --backup-password",
                                file=sys.stderr,
                            )
                            return 2
                        password = getpass.getpass("backup password: ")
                s = backup.import_from_file(args.backup_import, password)
                print(
                    f"imported {s['profiles']} profiles, {s['messages']} "
                    f"messages, {s['lorebook_entries']} lorebook entries"
                )
                for n in s["skipped"]:
                    print(f"note: skipped {n}")
        except (backup.BackupError, OSError) as e:
            print(f"backup failed: {e}", file=sys.stderr)
            return 2
        return 0

    # One-time idempotent cleanup for old auto-cloned library duplicates.
    try:
        merged = characters.dedupe_library()
        if merged:
            print(
                f"deduplicated {merged} duplicate character card(s)",
                flush=True,
            )
    except Exception as e:
        storage.log_operation("characters_dedupe_err", f"{type(e).__name__}: {e}"[:200])

    # automatic backups: once at start, then checked hourly (daily rotation)
    backup.auto_backup()

    def _autobackup_loop():
        while True:
            time.sleep(3600)
            try:
                backup.auto_backup()
            except Exception:
                pass

    threading.Thread(target=_autobackup_loop, daemon=True, name="autobackup").start()

    port = args.port
    api.SERVER_PORT = port
    # LAN mode persists across restarts: bind accordingly at boot
    host = "0.0.0.0" if storage.config_store.get().get("lan") else "127.0.0.1"
    first = True
    while True:
        try:
            srv = Server((host, port), Handler)
        except OSError as e:
            if host != "127.0.0.1" and not _port_in_use(e):
                # 0.0.0.0 refused (firewall, permissions…): fall back to the
                # safe default instead of dying — loopback always works
                print(
                    f"cannot bind {host}:{port}: {e} — falling back to 127.0.0.1",
                    file=sys.stderr,
                )
                storage.log_operation("lan_bind_fallback", str(e))
                host = "127.0.0.1"
                continue
            print(_bind_error_message(host, port, e), file=sys.stderr)
            return 1

        storage.log_operation("serve", f"host={host} port={port}")
        url = f"http://127.0.0.1:{port}/"
        print(f"Lorewick v{APP_VERSION} running: {url}", flush=True)
        if host == "0.0.0.0":
            ip = api.lan_ip()
            token = str(storage.config_store.get().get("lan_token") or "")
            if token and (ip != "127.0.0.1" or api.public_url()):
                print(f"LAN access:        {api.lan_access_url(token)}", flush=True)
        if first:
            print("Stop: Ctrl+C", flush=True)
            if not args.no_browser:
                threading.Timer(0.8, _open_browser, args=(url,)).start()
            first = False
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.", flush=True)
            srv.server_close()
            return 0
        finally:
            srv.server_close()
        # serve_forever returned: a LAN toggle asked for a rebind — rebuild
        # the server on the new address (loop until the bind sticks)
        new_host = getattr(srv, "rebind_to", None)
        if new_host and new_host != host:
            host = new_host


def _open_browser(url):
    try:
        webbrowser.open(url)
    except Exception:
        pass  # headless environments simply skip it


if __name__ == "__main__":
    sys.exit(main())
