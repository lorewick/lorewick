"""Discovery of local AI servers on the user's own machine.

Security principles (deliberately "transparent" design so that a security
review has no doubts about intent):

1. ONLY loopback (127.0.0.1 / localhost / ::1) is probed — the user's local
   machine. No external addresses, subnets, Wi-Fi networks, etc.
2. NO port-range scanning. Two fixed sources of addresses are checked:
   a) a hardcoded allowlist of documented default ports of popular local
      AI servers (see PORTS) — 15 specific ports, not a "port scanner";
   b) addresses the user connected to themselves earlier (remember() keeps
      loopback URLs only) — so an "eject" never loses a server the app has
      seen before.
3. Each address is checked with ONE read-only HTTP GET /v1/models (Ollama
   also supports /v1/models). No writes, no POST requests, no login attempts,
   no key guessing. Models are never loaded or started by the probe. A port
   answering 404 / non-JSON (an unrelated dev server on a shared port) is
   ignored; a server requiring an API key (401/403) is reported as
   "server present, models unknown".
4. Honest identification: User-Agent "Lorewick/<version> (local AI server
   discovery)" — the server sees who is knocking and why.
5. Short timeouts (0.6 s TCP connect / 1.5 s HTTP) and bounded parallel
   probing (at most 16 loopback sockets at once), no retries — the machine
   is not loaded, the network is not flooded. Parallel checks avoid the
   Windows loopback quirk where connecting to a closed port waits for the
   timeout instead of failing immediately.
6. The scan runs only on an explicit user action (a button in Settings) and
   every run is fully logged in journal.jsonl.
7. Only this is exposed: service name, URL and the model list from the
   /v1/models response. Nothing else is collected or stored.
"""

import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import storage
from .version import APP_VERSION

# Fixed allowlist: port -> name of known local AI servers. These are the
# documented default ports of popular local servers (researched 2026-12);
# several servers share a port, which is why 15 ports cover ~20 apps. This
# is not port-range scanning but a check whether familiar servers run on
# their documented default ports.
PORTS = {
    80: "TGI (Hugging Face)",
    1234: "LM Studio",
    1337: "Jan",
    3000: "Open WebUI",
    3001: "AnythingLLM",
    4891: "GPT4All",
    5000: "text-generation-webui / tabbyAPI",
    5001: "KoboldCpp",
    8000: "vLLM / FastChat / NVIDIA NIM",
    8080: "llama.cpp (old, Docker) / LocalAI / llamafile / Strata",
    8888: "Unsloth Studio",
    9931: "llama.cpp",
    9997: "Xinference",
    11434: "Ollama",
    30000: "SGLang",
}

USER_AGENT = f"Lorewick/{APP_VERSION} (local AI server discovery)"
TIMEOUT = 1.5
CONNECT_TIMEOUT = 0.6
SCAN_WORKERS = 16

# Sentinel returned by _probe when a server answers 401/403: it is an API
# server, it just needs a key (reported as "server present, models unknown").
AUTH_REQUIRED = object()

# The only hosts considered "the user's own machine".
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_loopback(url):
    """True only for http(s) URLs pointing at 127.0.0.1 / localhost / ::1."""
    try:
        parts = urllib.parse.urlsplit(str(url))
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    return (parts.hostname or "").lower() in _LOOPBACK_HOSTS


class _LoopbackRedirects(urllib.request.HTTPRedirectHandler):
    """P1-14: urllib follows redirects by default — a local service could
    bounce the probe to an external URL or a cloud metadata address,
    breaking the loopback-only promise. Only loopback targets are
    followed; anything else is refused: returning None lets the 3xx
    surface as an HTTPError, so the probe simply fails."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_loopback(newurl):
            storage.log_operation("scan_redirect_blocked", str(newurl)[:200])
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


# the scanner's own opener: the explicitly passed handler REPLACES the
# default HTTPRedirectHandler (otherwise the default would pick up whatever
# this one refused and follow it anyway)
_OPENER = urllib.request.build_opener(_LoopbackRedirects)


def remember(url):
    """Remember a local server address for future scans (loopback only).

    Called when the user saves a connection. Remote addresses are refused —
    the app never keeps track of anything outside the machine.
    """
    url = str(url or "").strip().rstrip("/")
    if not url:
        return False
    if not _is_loopback(url):
        storage.log_operation("remember_skip", "non-loopback URL ignored")
        return False
    storage.remember_connection(url)
    storage.log_operation("remember", url)
    return True


def _probe(url):
    """One read-only GET /v1/models.

    Returns the model list, or AUTH_REQUIRED when the server answered
    401/403 (it is an API server, it just needs a key), or None when there
    is nothing OpenAI-compatible here (closed port, 404, non-JSON answer —
    e.g. an unrelated dev server on a shared port).
    """
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    try:
        # P1-14: the custom opener — never follow a redirect off loopback
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = data.get("data", []) if isinstance(data, dict) else []
        return [
            m.get("id") or m.get("name") or "?" for m in models if isinstance(m, dict)
        ]
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return AUTH_REQUIRED
        return None
    except Exception:
        return None


def _port_open(host, port):
    """Cheap TCP check on the user's machine (no HTTP request yet).

    A short connect timeout matters on Windows: connecting to a closed
    loopback port there waits out the timeout instead of failing at once,
    so the whole scan runs these checks in parallel below."""
    try:
        with socket.create_connection((host, port), timeout=CONNECT_TIMEOUT):
            return True
    except (TimeoutError, OSError):
        return False


def _host_port(url):
    """(host, port) of an http(s) URL, or None. Defaults: 80 / 443."""
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https"):
            return None
        return (parts.hostname or "").lower(), parts.port or (
            443 if parts.scheme == "https" else 80
        )
    except ValueError:
        return None


def scan_local():
    """Probes loopback: the port allowlist plus previously connected addresses.

    Returns [{service, url, models}]. `service` is None for remembered
    addresses (the frontend shows a localized label for those). Exclusively
    127.0.0.1 and its aliases — the external network is not touched at all.

    Checks run in a small bounded thread pool: the allowlist is fixed (15
    ports) and remembered URLs are capped at 8, so at most 16 local sockets
    are opened at once, each with a short timeout. Results are kept in the
    deterministic allowlist-first order.
    """
    found = []
    seen = set()  # (host, port) pairs already reported — no duplicate rows
    started = time.time()
    tasks = []
    for port, service in PORTS.items():
        tasks.append((f"http://127.0.0.1:{port}/v1", service))
    for url in storage.connections_store.get():
        tasks.append((str(url), None))

    def probe_url(url, service):
        hp = _host_port(url)
        if hp is None:
            return None
        if not _port_open(hp[0], hp[1]):
            return None  # nothing listening here — no server, move on
        models = _probe(url + "/models")
        if models is None and "/v1" not in (urllib.parse.urlsplit(url).path or ""):
            # a bare host URL: also try the standard /v1 prefix
            models = _probe(url + "/v1/models")
            if models is not None:
                url = url.rstrip("/") + "/v1"
        if models is None:
            return None  # nothing OpenAI-compatible here (404 / dev server)
        return hp, {
            "service": service,
            "url": url,
            "models": None if models is AUTH_REQUIRED else models,
        }

    storage.log_operation(
        "scan_local_start",
        f"ports={sorted(PORTS)} remembered={len(storage.connections_store.get())}",
    )
    if tasks:
        workers = min(SCAN_WORKERS, len(tasks))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda item: probe_url(*item), tasks))
    else:
        results = []
    for result in results:
        if not result:
            continue
        hp, entry = result
        if hp in seen:
            continue
        seen.add(hp)
        found.append(entry)
    storage.log_operation(
        "scan_local_done", f"found={len(found)} secs={round(time.time() - started, 1)}"
    )
    return found
