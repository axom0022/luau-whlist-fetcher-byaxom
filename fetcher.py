#!/usr/bin/env python3
"""
Fetcher for the Jnkie protected script behind the public loader entry.

Full chain (Delivery Protocol v2, as used by the official loader):
  1. GET the public download URL (follows the 302 to the CDN loader).
  2. Extract the delivery URL embedded in the loader.
  3. POST SCRIPT_KEY as text/plain to the delivery URL
     (?v=2&errors=text), with the HWID in an "x-hwid" header. The HWID
     must be present or the endpoint answers LDR-DENIED:HWID_REQUIRED.
     (Do NOT put the HWID in the body - that corrupts the key and
     yields LDR-DENIED:KEY_INVALID.)
  4. On 200 the response (or a redirect Location) is a signed CDN URL
     pointing at the actual script.
  5. GET that signed URL -> the script (~1MB).

Keeps retrying until it gets a complete script in the expected size
window, then saves it to OUT_FILE and exits. Backs off on Cloudflare
rate limits (429, honors Retry-After).
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from luarmor_hash import sign as luarmor_sign


def env_int(name, default):
    """Parse an int env var, falling back to the default on bad values."""
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def env_float(name, default):
    """Parse a float env var, falling back to the default on bad values."""
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


SCRIPT_KEY = os.environ.get("SCRIPT_KEY", "74d00b53-90db-4658-b8e0-bb4bd5884d9b")
PUBLIC_URL = os.environ.get("SCRIPT_URL",
    "https://api.jnkie.com/api/v1/luascripts/public/"
    "8eef94199d5fda6409147795d93e7f4b924b765800ea1c5642f8311aea0e683a/download")
OUT_FILE = os.environ.get("OUT_FILE", "script.lua")
HWID_FILE = os.environ.get("HWID_FILE", "hwid.txt")

# LuarMor settings
LUARMOR_KEY = os.environ.get("LUARMOR_KEY", "")
LUARMOR_SCRIPT_ID = os.environ.get("LUARMOR_SCRIPT_ID", "")
LUARMOR_OUT_FILE = os.environ.get("LUARMOR_OUT_FILE", "luarmor_script.lua")
LUARMOR_SYNC_URL = "https://sdkapi-public.luarmor.net/sync"

# FlowAuth settings
FLOWAUTH_URL = os.environ.get("FLOWAUTH_URL", "")
FLOWAUTH_OUT_FILE = os.environ.get("FLOWAUTH_OUT_FILE", "flowauth_script.lua")
FLOWAUTH_CREDENTIAL = os.environ.get("FLOWAUTH_CREDENTIAL", "")

# Obscura settings
OBSCURA_URL = os.environ.get("OBSCURA_URL", "")
OBSCURA_KEY = os.environ.get("OBSCURA_KEY", "")
OBSCURA_OUT_FILE = os.environ.get("OBSCURA_OUT_FILE", "obscura_script.lua")
OBSCURA_KEYCHECK_URL = "https://obscuravm.com/api/v1/keycheck"
OBSCURA_LOAD_BASE = "https://obscuravm.com/k/"

# Generic whitelist-service settings.
# Catch-all path for ANY other loader/whitelist service: configurable
# request (method/headers/body) + optional nested-URL hop following
# (loader -> bootstrapper chains) + strong timestamped logging.
GENERIC_URL = os.environ.get("GENERIC_URL", "")
GENERIC_OUT_FILE = os.environ.get("GENERIC_OUT_FILE", "generic_script.lua")
GENERIC_METHOD = os.environ.get("GENERIC_METHOD", "GET").upper()
GENERIC_HEADERS = os.environ.get("GENERIC_HEADERS", "")
GENERIC_BODY = os.environ.get("GENERIC_BODY", "")
GENERIC_EXTRACT_REGEX = os.environ.get("GENERIC_EXTRACT_REGEX", "")
GENERIC_MAX_HOPS = env_int("GENERIC_MAX_HOPS", 3)
GENERIC_RETRIES = env_int("GENERIC_RETRIES", 2)
GENERIC_RETRY_DELAY = env_float("GENERIC_RETRY_DELAY", 3.0)
GENERIC_TIMEOUT = env_int("GENERIC_TIMEOUT", 60)
GENERIC_MIN_BYTES = env_int("GENERIC_MIN_BYTES", 0)
GENERIC_MAX_BYTES = env_int("GENERIC_MAX_BYTES", 0)
GENERIC_LOG_FILE = os.environ.get("GENERIC_LOG_FILE", "generic_fetch.log")

# Signatures that indicate a block/error page instead of script content.
# Only applied to small bodies so big scripts mentioning these words
# are not misclassified.
GENERIC_BLOCK_SIGNATURES = (
    "dumper got detected",
    "blocked by",
    "access denied",
    "unauthorized",
    "insufficient permissions",
    "captcha",
    "cloudflare",
    "verify you are human",
    "verification required",
    "your request has been blocked",
    "ip has been banned",
    "not allowed",
)

# Header names whose values are redacted from the log.
GENERIC_SECRET_HEADERS = {
    "authorization", "cookie", "x-api-key", "api-key", "key", "token",
    "catcat128", "signature", "sig", "clientsecret", "secret",
}

MIN_BYTES = 800_000
MAX_BYTES = 4_000_000

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "Roblox/WinInet RobloxApp/0.0.0.0 (GlobalDist; RobloxDirectDownload)")

DELIVERY_RE = re.compile(
    r"https://[^\s\"')]+/api/v1/luascripts/"
    r"(?:delivery|public)/([0-9a-fA-F]{64})((?:[/?][^\s\"')]*)?)")


def get_hwid():
    """Stable per-machine HWID so retries reuse the same identity."""
    if os.path.exists(HWID_FILE):
        with open(HWID_FILE) as f:
            h = f.read().strip()
            if h:
                return h
    import uuid
    h = str(uuid.uuid4()).upper()
    with open(HWID_FILE, "w") as f:
        f.write(h)
    return h


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url, method="GET", body=None, headers=None, follow=False, timeout=60):
    hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    opener = (urllib.request.build_opener() if follow
              else urllib.request.build_opener(NoRedirect))
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()
    except Exception as e:
        return None, {}, str(e).encode()


def find_signed_url(raw: bytes):
    """Extract the signed CDN URL from a delivery response body."""
    text = raw.decode("utf-8", "replace").strip()
    if text.startswith("https://"):
        return text
    try:
        data = json.loads(text)
    except Exception:
        return None
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        for key in ("url", "signed_url", "download_url", "cdn_url", "script_url", "link"):
            v = data.get(key)
            if isinstance(v, str) and v.startswith("https://"):
                return v
    return None


def get_delivery_url():
    """GET the public entry URL (following redirects) and pull out the
    delivery endpoint embedded in the loader."""
    status, headers, raw = request(PUBLIC_URL, follow=True)
    if status != 200 or not raw:
        return None, status, raw
    m = DELIVERY_RE.search(raw.decode("utf-8", "replace"))
    if not m:
        return None, status, raw
    return m.group(0), status, raw


def luarmor_get_sync():
    """GET the LuarMor sync endpoint to get server time and node list."""
    status, headers, raw = request(LUARMOR_SYNC_URL, follow=True)
    if status != 200 or not raw:
        return None, status, raw
    try:
        return json.loads(raw.decode("utf-8", "replace")), status, raw
    except Exception:
        return None, status, raw


def luarmor_fetch_script(key: str, script_id: str):
    """Fetch a LuarMor script using the key-check protocol.

    1. GET /sync -> {st, cf, nodes:[...]}
    2. Pick a node, compute clienttime = os.time() + (st - now)
    3. GET {node}check_key?key=<key>&script_id=<id>
       with headers clienttime and catcat128=sign(key, script_id, clienttime)
    4. Response JSON contains the script (base64 or plaintext)
    """
    sync, status, raw = luarmor_get_sync()
    if sync is None:
        print(f"[luarmor] sync failed (status {status}): {raw[:120]!r}", flush=True)
        return None

    st = sync.get("st")
    nodes = sync.get("nodes", [])
    if not nodes:
        print(f"[luarmor] no nodes in sync response", flush=True)
        return None

    # Pick first node (or random)
    node = nodes[0]
    if not node.endswith("/"):
        node += "/"

    # clienttime = now + (st - now) = st (server time sync)
    import time as _time
    now = int(_time.time())
    clienttime = now + (st - now)

    check_url = f"{node}check_key?key={urllib.parse.quote(key)}&script_id={urllib.parse.quote(script_id)}"
    catcat128 = luarmor_sign(key, script_id, clienttime)

    print(f"[luarmor] node: {node}", flush=True)
    print(f"[luarmor] clienttime: {clienttime}, catcat128: {catcat128}", flush=True)
    print(f"[luarmor] GET {check_url}", flush=True)

    status, headers, raw = request(
        check_url, follow=True,
        headers={
            "clienttime": str(clienttime),
            "catcat128": catcat128,
        })

    print(f"[luarmor] check_key status: {status}, {len(raw)}b", flush=True)

    if status != 200:
        print(f"[luarmor] check_key failed ({status}): {raw.decode('utf-8', 'replace')[:200]}", flush=True)
        return None

    # Try to parse JSON response
    try:
        resp = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        # Maybe plaintext script
        text = raw.decode("utf-8", "replace")
        if text.startswith("--[[") or "superflow_bytecode" in text or "loadstring" in text:
            return text
        print(f"[luarmor] non-JSON response: {text[:200]!r}", flush=True)
        return None

    # JSON response - look for script content
    print(f"[luarmor] JSON keys: {list(resp.keys()) if isinstance(resp, dict) else type(resp)}", flush=True)

    if isinstance(resp, dict):
        # Common field names for script content
        for field in ("script", "data", "content", "lua", "code", "body"):
            val = resp.get(field)
            if isinstance(val, str) and val:
                return val
        # Maybe base64 encoded
        for field in ("script_b64", "data_b64", "encoded"):
            val = resp.get(field)
            if isinstance(val, str) and val:
                import base64
                try:
                    return base64.b64decode(val).decode("utf-8", "replace")
                except Exception:
                    pass
        # Maybe the whole response is the script
        if "code" in resp and resp["code"] == 0:
            # Check for nested data
            data = resp.get("data")
            if isinstance(data, str):
                return data
            if isinstance(data, dict):
                for field in ("script", "content", "lua", "code"):
                    val = data.get(field)
                    if isinstance(val, str) and val:
                        return val

    print(f"[luarmor] could not extract script from response: {resp!r}"[:200], flush=True)
    return None


def flowauth_decode_byte_string(s):
    """Decode a Lua byte-string like '\\104\\116\\116\\112' into 'http'.
    Handles decimal \\ddd escapes (1-3 digits) and passes through other chars."""
    out = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c == '\\' and i + 1 < n and s[i + 1].isdigit():
            j = i + 1
            while j < n and s[j].isdigit() and (j - i - 1) < 3:
                j += 1
            out.append(chr(int(s[i + 1:j])))
            i = j
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def flowauth_extract_bootstrapper_url(loader_text):
    """Extract the bootstrapper URL from a FlowAuth loader script.

    The loader stores the URL as an obfuscated byte string:
        local url="\\104\\116\\116\\112\\115\\58\\47\\47..."
    We find the url= assignment and decode it.
    """
    # Pattern: url="...byte escapes..."
    # The byte string may contain \\ddd escapes and literal chars
    m = re.search(r'url\s*=\s*"((?:\\.|[^"\\])*)"', loader_text)
    if m:
        return flowauth_decode_byte_string(m.group(1))
    return None


def flowauth_fetch_from_loader(loader_url):
    """Fetch a FlowAuth bootstrapper by downloading the loader first,
    parsing the obfuscated bootstrapper URL, then downloading it.

    1. GET the loader URL
    2. Parse the obfuscated byte-string URL from the loader
    3. GET the bootstrapper URL -> the script
    """
    print(f"[flowauth] GET loader: {loader_url}", flush=True)
    status, headers, raw = request(loader_url, follow=True)
    if status != 200 or not raw:
        print(f"[flowauth] loader fetch failed (status {status}): {raw[:120]!r}", flush=True)
        return None

    loader_text = raw.decode("utf-8", "replace")
    bootstrapper_url = flowauth_extract_bootstrapper_url(loader_text)
    if not bootstrapper_url:
        print(f"[flowauth] could not extract bootstrapper URL from loader", flush=True)
        return None

    print(f"[flowauth] bootstrapper URL: {bootstrapper_url}", flush=True)
    status, headers, raw = request(bootstrapper_url, follow=True)
    if status != 200 or not raw:
        print(f"[flowauth] bootstrapper fetch failed (status {status}): {raw[:120]!r}", flush=True)
        return None

    return raw.decode("utf-8", "replace")


def flowauth_fetch_direct(bootstrapper_url):
    """Fetch a FlowAuth bootstrapper directly (no loader needed)."""
    print(f"[flowauth] GET bootstrapper: {bootstrapper_url}", flush=True)
    status, headers, raw = request(bootstrapper_url, follow=True)
    if status != 200 or not raw:
        print(f"[flowauth] bootstrapper fetch failed (status {status}): {raw[:120]!r}", flush=True)
        return None
    return raw.decode("utf-8", "replace")


def obscura_extract_script_id(url):
    """Extract the script ID/token from an Obscura URL.

    Accepts:
      - https://api.obscuravm.com/scripts/<id>
      - https://obscuravm.com/k/<token>
    Returns the ID/token string.
    """
    # Strip trailing slashes
    url = url.rstrip("/")
    # /scripts/<id>
    m = re.search(r'/scripts/(\d+)$', url)
    if m:
        return m.group(1)
    # /k/<token>
    m = re.search(r'/k/([^/]+)$', url)
    if m:
        return m.group(1)
    # Bare ID
    if url.isdigit():
        return url
    return None


def obscura_check_key(script_id, key, hwid=None):
    """Call the Obscura keycheck API to validate a key.

    GET https://obscuravm.com/api/v1/keycheck?script_id=<id>&key=<key>&hwid=<hwid>&uid=<uid>
    Returns the parsed JSON response dict, or None on failure.
    """
    if hwid is None:
        hwid = get_hwid()
    params = urllib.parse.urlencode({
        "script_id": script_id,
        "key": key,
        "hwid": hwid,
        "uid": "",
    })
    check_url = f"{OBSCURA_KEYCHECK_URL}?{params}"
    print(f"[obscura] keycheck: {check_url}", flush=True)
    status, headers, raw = request(check_url, follow=True)
    print(f"[obscura] keycheck status: {status}, {len(raw)}b", flush=True)
    if status != 200:
        print(f"[obscura] keycheck failed ({status}): {raw.decode('utf-8', 'replace')[:200]}", flush=True)
        return None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        print(f"[obscura] keycheck non-JSON response: {raw[:200]!r}", flush=True)
        return None


def obscura_fetch_script(script_id):
    """Fetch an Obscura-protected script.

    Obscura's /k/<token> endpoint only serves the script to the actual
    Obscura VM runtime. Non-runtime requests are detected and blocked
    with a "dumper got detected" message. This function attempts the
    fetch and reports the result honestly.

    1. GET https://obscuravm.com/k/<script_id>
    2. Check if response is the actual script or a block message
    """
    load_url = f"{OBSCURA_LOAD_BASE}{script_id}"
    print(f"[obscura] GET script: {load_url}", flush=True)
    status, headers, raw = request(
        load_url, follow=True,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
            "Referer": "https://www.roblox.com/",
        })

    print(f"[obscura] fetch status: {status}, {len(raw)}b", flush=True)

    if status != 200:
        print(f"[obscura] fetch failed ({status}): {raw.decode('utf-8', 'replace')[:200]}", flush=True)
        return None

    text = raw.decode("utf-8", "replace")

    # Check for block/detection messages
    if "dumper got detected" in text or "blocked by Obscura" in text:
        print(f"[obscura] BLOCKED: {text.strip()}", flush=True)
        print("[obscura] Obscura detected a non-runtime request. The script is", flush=True)
        print("[obscura] only served to the Obscura VM runtime with proper anti-tamper", flush=True)
        print("[obscura] headers. Cannot fetch outside a Roblox executor.", flush=True)
        return None

    # Check if it looks like a Lua script
    if text.startswith("--") or "return" in text[:200] or "loadstring" in text[:200]:
        print(f"[obscura] fetched {len(text)} bytes of Lua script", flush=True)
        return text

    # Check for blocked page
    if "Protected by Obscura" in text:
        print(f"[obscura] BLOCKED: protected endpoint, no script content", flush=True)
        return None

    print(f"[obscura] unexpected response (first 200 chars): {text[:200]!r}", flush=True)
    return None


class GenericLog:
    """Strong log for the generic path: every step is timestamped and
    written to stdout AND the log file (GENERIC_LOG_FILE)."""

    def __init__(self, path):
        self.path = path
        self.fh = None
        if path:
            try:
                self.fh = open(path, "a")
            except OSError as e:
                print(f"[generic] could not open log file {path}: {e}", flush=True)

    def log(self, level, msg):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{level:<5}] {msg}"
        print(line, flush=True)
        if self.fh:
            self.fh.write(line + "\n")
            self.fh.flush()

    def close(self):
        if self.fh:
            self.fh.close()
            self.fh = None


def generic_parse_headers(raw):
    """Parse custom headers from env.

    Accepts either a JSON object ({"K": "V", ...}) or a simple
    "K1: V1; K2: V2" / newline-separated list.
    """
    headers = {}
    if not raw:
        return headers
    raw = raw.strip()
    if not raw:
        return headers
    # JSON object form
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                for k, v in data.items():
                    headers[str(k)] = str(v)
                return headers
        except Exception:
            pass
    # "K: V; K2: V2" form
    for part in re.split(r"[;\n]", raw):
        if ":" in part:
            k, v = part.split(":", 1)
            headers[k.strip()] = v.strip()
    return headers


def generic_redact_headers(headers):
    """Redact secret-looking header values before logging."""
    out = {}
    for k, v in headers.items():
        if k.lower() in GENERIC_SECRET_HEADERS:
            out[k] = "***redacted***"
        else:
            out[k] = v
    return out


def generic_looks_like_script(text):
    """Heuristic: does this text look like Lua script content?"""
    head = text.lstrip()[:300]
    if not head:
        return False
    if head.startswith((
        "return ", "local ", "function ", "--[[", "--", "loadstring",
        "require ", "getgenv", "game:", "task.", "spawn", "pcall",
    )):
        return True
    return any(marker in head for marker in ("loadstring", "getgenv", "game:", "task.wait"))


def generic_extract_url(text, regex):
    """Extract a nested download URL from a response body.

    If a custom regex is given, its first capture group is used.
    Otherwise: try JSON url-ish fields, then quoted/plain https URLs
    (preferring ones that look like script/asset/download endpoints).
    """
    if regex:
        m = re.search(regex, text)
        if m:
            return m.group(1).strip()
        return None

    # JSON url fields
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            for key in ("url", "script_url", "download_url", "cdn_url",
                        "script", "link", "bootstrapper", "bootstrapper_url"):
                v = data.get(key)
                if isinstance(v, str) and v.startswith(("http://", "https://")):
                    return v
    except Exception:
        pass

    # Plain https URLs
    candidates = re.findall(r"https?://[^\s\"'<>\\)\]\}]+", text)
    if not candidates:
        return None
    preferred = [u for u in candidates
                 if re.search(r"(script|lua|asset|download|get|\.lua|bootstrapper)", u)]
    return preferred[0] if preferred else candidates[0]


def generic_request(url, method, headers, body, log, retries, delay, timeout):
    """Request with retries + strong logging. Returns (status, headers, raw, ok)."""
    data = None if not body else (body.encode() if isinstance(body, str) else body)
    last_status, last_headers, last_raw = None, {}, b""
    for attempt in range(1, retries + 2):
        t0 = time.time()
        status, rheaders, raw = request(url, method=method, body=data,
                                        headers=headers, follow=True,
                                        timeout=timeout)
        elapsed_ms = (time.time() - t0) * 1000
        last_status, last_headers, last_raw = status, rheaders, raw
        if headers:
            log.log("DEBUG", f"request headers: {generic_redact_headers(headers)}")
        if body:
            body_preview = body if len(body) <= 100 else body[:100] + "..."
            log.log("DEBUG", f"request body: {body_preview!r}")
        log.log("INFO",
                f"{method} {url} -> status={status}, {len(raw)}b, "
                f"{elapsed_ms:.0f}ms, content-type={rheaders.get('Content-Type', '-')}, "
                f"location={rheaders.get('Location', '-')}")

        if status == 200 and raw:
            return status, rheaders, raw, True

        retryable = status is None or status == 429 or status >= 500
        if retryable and attempt <= retries:
            if status == 429:
                try:
                    wait = float(rheaders.get("Retry-After", delay))
                except (TypeError, ValueError):
                    wait = delay
            else:
                wait = delay
            log.log("WARN",
                    f"retryable status {status}, backing off {wait}s "
                    f"(attempt {attempt}/{retries + 1})")
            time.sleep(wait)
            continue

        log.log("ERROR", f"request failed: status={status}, {len(raw)}b")
        return status, rheaders, raw, False

    log.log("ERROR", f"request failed after {retries + 1} attempts: status={last_status}")
    return last_status, last_headers, last_raw, False


def generic_fetch_from_url(entry_url, log, max_hops, retries, delay, timeout,
                           regex, headers, body, method, min_bytes, max_bytes):
    """Fetch through the generic whitelist-service chain.

    Follows nested URLs extracted from each response (loader ->
    bootstrapper -> script) up to max_hops hops. Returns
    (script_text, error_message).
    """
    current = entry_url
    for hop in range(max_hops + 1):
        log.log("INFO", f"--- hop {hop}/{max_hops}: {current} ---")
        status, _rheaders, raw, ok = generic_request(
            current, method, headers, body, log, retries, delay, timeout)
        if not ok:
            return None, f"request to {current} failed (status {status})"

        text = raw.decode("utf-8", "replace")
        if not text.strip():
            return None, f"empty body from {current}"

        # Block / error page detection (small bodies only)
        if len(text) < 4096:
            lowered = text.lower()
            for sig in GENERIC_BLOCK_SIGNATURES:
                if sig in lowered:
                    log.log("WARN",
                            f"block-signature {sig!r} in response from "
                            f"{current}: {text.strip()[:200]!r}")
                    return None, f"blocked/error page from {current} ({sig!r})"

        # Decision: prefer following a nested URL (loader -> bootstrapper
        # chain). Only accept content as final when there is no nested
        # URL to follow, or when an explicit MIN_BYTES size window marks
        # this content as the payload itself.
        explicit_size_ok = (min_bytes and len(text) >= min_bytes
                            and not (max_bytes and len(text) > max_bytes))
        if explicit_size_ok:
            log.log("INFO", f"hop {hop}: meets MIN_BYTES={min_bytes} "
                            f"({len(text)}b), accepting as final")
            return text, None

        # Otherwise it's a loader: extract the nested URL and follow it.
        next_url = generic_extract_url(text, regex)
        if next_url and next_url != current and hop < max_hops:
            log.log("INFO", f"hop {hop}: extracted nested URL -> {next_url}")
            current = next_url
            continue

        # No followable URL: accept as final only if it looks like a
        # script, otherwise it's likely an unparseable loader/page.
        if generic_looks_like_script(text):
            if max_bytes and len(text) > max_bytes:
                log.log("WARN",
                        f"content {len(text)}b exceeds MAX_BYTES={max_bytes}, "
                        "treating as non-script")
                return None, (f"content from {current} exceeds MAX_BYTES")
            log.log("INFO", f"hop {hop}: no nested URL, looks like script "
                            f"content ({len(text)}b), accepting as final")
            return text, None

        if regex:
            return None, (f"EXTRACT_REGEX did not match in response "
                          f"from {current}")
        return None, (f"no nested URL found in response from {current} "
                      f"(first 200 chars: {text[:200]!r})")

    return None, f"exhausted {max_hops + 1} hops without final script"


def main():
    # Generic path: catch-all for any other whitelist/loader service
    if GENERIC_URL:
        print("[*] Generic whitelist-service fetch enabled", flush=True)
        log = GenericLog(GENERIC_LOG_FILE)
        try:
            log.log("INFO", f"generic config: method={GENERIC_METHOD}, "
                            f"max_hops={GENERIC_MAX_HOPS}, retries={GENERIC_RETRIES}, "
                            f"timeout={GENERIC_TIMEOUT}s, "
                            f"min_bytes={GENERIC_MIN_BYTES}, max_bytes={GENERIC_MAX_BYTES}, "
                            f"extract_regex={GENERIC_EXTRACT_REGEX or '(auto)'}")
            headers = generic_parse_headers(GENERIC_HEADERS)
            if headers:
                log.log("INFO", f"custom headers: "
                                f"{generic_redact_headers(headers)}")
            urls = [u.strip() for u in GENERIC_URL.split(",") if u.strip()]
            script, err = None, None
            for entry in urls:
                script, err = generic_fetch_from_url(
                    entry, log, GENERIC_MAX_HOPS, GENERIC_RETRIES,
                    GENERIC_RETRY_DELAY, GENERIC_TIMEOUT, GENERIC_EXTRACT_REGEX,
                    headers, GENERIC_BODY, GENERIC_METHOD,
                    GENERIC_MIN_BYTES, GENERIC_MAX_BYTES)
                if script is not None:
                    break
                log.log("WARN", f"entry {entry} failed: {err}, "
                                f"trying next entry" if len(urls) > 1 else f"entry {entry} failed: {err}")
            if script:
                with open(GENERIC_OUT_FILE, "w") as f:
                    f.write(script)
                log.log("SUCCESS", f"saved {len(script)} bytes -> {GENERIC_OUT_FILE}")
                print(f"[SUCCESS] Generic script: {len(script)} bytes -> {GENERIC_OUT_FILE}", flush=True)
                sys.exit(0)
            log.log("ERROR", f"generic fetch failed: {err}")
            print(f"[!] Generic fetch failed: {err}", flush=True)
            sys.exit(1)
        finally:
            log.close()

    # Obscura path: if OBSCURA_URL is set, fetch the protected script
    if OBSCURA_URL:
        script_id = obscura_extract_script_id(OBSCURA_URL)
        if not script_id:
            print(f"[!] Could not extract script ID from URL: {OBSCURA_URL}", flush=True)
            sys.exit(1)
        print(f"[*] Obscura fetch: script_id={script_id}", flush=True)

        # If a key is provided, validate it first
        if OBSCURA_KEY:
            result = obscura_check_key(script_id, OBSCURA_KEY)
            if result:
                code = result.get("code", "UNKNOWN")
                valid = result.get("valid", code == "KEY_VALID")
                print(f"[obscura] keycheck result: code={code}, valid={valid}", flush=True)
                if not valid:
                    msg = result.get("message", "")
                    print(f"[obscura] key invalid: {msg}", flush=True)
                    sys.exit(1)
            else:
                print("[obscura] keycheck failed, proceeding with fetch anyway", flush=True)

        script = obscura_fetch_script(script_id)
        if script:
            with open(OBSCURA_OUT_FILE, "w") as f:
                f.write(script)
            print(f"[SUCCESS] Obscura script: {len(script)} bytes -> {OBSCURA_OUT_FILE}", flush=True)
            sys.exit(0)
        else:
            print("[!] Obscura fetch failed (blocked or no content)", flush=True)
            sys.exit(1)

    # FlowAuth path: if FLOWAUTH_URL is set, fetch the bootstrapper
    if FLOWAUTH_URL:
        if "/v1/loaders/" in FLOWAUTH_URL:
            # Loader URL: download loader, parse bootstrapper URL, download bootstrapper
            script = flowauth_fetch_from_loader(FLOWAUTH_URL)
        else:
            # Direct bootstrapper URL: download directly
            script = flowauth_fetch_direct(FLOWAUTH_URL)
        if script:
            with open(FLOWAUTH_OUT_FILE, "w") as f:
                f.write(script)
            print(f"[SUCCESS] FlowAuth script: {len(script)} bytes -> {FLOWAUTH_OUT_FILE}", flush=True)
            sys.exit(0)
        else:
            print("[!] FlowAuth fetch failed", flush=True)
            sys.exit(1)

    # LuarMor path: if LUARMOR_KEY is set, use the LuarMor key-check protocol
    if LUARMOR_KEY:
        print(f"[*] LuarMor fetch: key={LUARMOR_KEY[:8]}... script_id={LUARMOR_SCRIPT_ID}", flush=True)
        script = luarmor_fetch_script(LUARMOR_KEY, LUARMOR_SCRIPT_ID)
        if script:
            with open(LUARMOR_OUT_FILE, "w") as f:
                f.write(script)
            print(f"[SUCCESS] LuarMor script: {len(script)} bytes -> {LUARMOR_OUT_FILE}", flush=True)
            sys.exit(0)
        else:
            print("[!] LuarMor fetch failed", flush=True)
            sys.exit(1)

    hwid = get_hwid()
    print(f"[*] HWID: {hwid}", flush=True)
    attempt_no = 0
    while True:
        attempt_no += 1
        print(f"[attempt {attempt_no}] GET public loader: {PUBLIC_URL}", flush=True)
        delivery_url, status, raw = get_delivery_url()
        if delivery_url is None:
            print(f"[attempt {attempt_no}] loader fetch status {status}, "
                  f"no delivery URL ({raw[:120]!r}), retrying", flush=True)
            time.sleep(5)
            continue
        print(f"[attempt {attempt_no}] delivery: {delivery_url}", flush=True)

        if "?" in delivery_url:
            delivery_url = delivery_url.split("?")[0]
        post_url = f"{delivery_url}?v=2&errors=text"
        payload = SCRIPT_KEY.encode()

        print(f"[attempt {attempt_no}] POST key -> {post_url}", flush=True)
        status, headers, raw = request(
            post_url, method="POST", body=payload,
            headers={"Content-Type": "text/plain", "x-hwid": hwid})

        if status == 429:
            retry_after = float(headers.get("Retry-After", 60))
            print(f"[attempt {attempt_no}] 429 rate limited, backing off {retry_after}s", flush=True)
            time.sleep(retry_after + 2)
            continue

        if status in (400, 401, 403):
            print(f"[attempt {attempt_no}] denied ({status}): "
                  f"{raw.decode('utf-8', 'replace')[:200]}", flush=True)
            time.sleep(5)
            continue

        if status not in (200, 302, 303, 307, 308):
            print(f"[attempt {attempt_no}] delivery status {status}, retrying", flush=True)
            time.sleep(5)
            continue

        signed = headers.get("Location") or find_signed_url(raw)
        if not signed:
            print(f"[attempt {attempt_no}] no signed URL in response "
                  f"({raw[:120]!r}), retrying", flush=True)
            time.sleep(5)
            continue
        print(f"[attempt {attempt_no}] signed URL: {signed}", flush=True)

        s2, h2, body = request(signed, follow=True)
        if s2 != 200 or not body:
            print(f"[attempt {attempt_no}] script download failed (status {s2}), retrying", flush=True)
            time.sleep(5)
            continue

        if MIN_BYTES <= len(body) <= MAX_BYTES:
            with open(OUT_FILE, "wb") as f:
                f.write(body)
            print(f"[SUCCESS] attempt {attempt_no}: {len(body)} bytes -> {OUT_FILE}", flush=True)
            sys.exit(0)
        else:
            print(f"[attempt {attempt_no}] downloaded {len(body)} bytes "
                  f"(outside expected window), retrying", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
