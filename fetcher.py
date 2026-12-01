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
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default

def env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
script_key = os.environ.get('SCRIPT_KEY', '74d00b53-90db-4658-b8e0-bb4bd5884d9b')
public_url = os.environ.get('SCRIPT_URL', 'https://api.jnkie.com/api/v1/luascripts/public/8eef94199d5fda6409147795d93e7f4b924b765800ea1c5642f8311aea0e683a/download')
out_file = os.environ.get('OUT_FILE', 'script.lua')
hwid_file = os.environ.get('HWID_FILE', 'hwid.txt')
luarmor_key = os.environ.get('LUARMOR_KEY', '')
luarmor_script_id = os.environ.get('LUARMOR_SCRIPT_ID', '')
luarmor_out_file = os.environ.get('LUARMOR_OUT_FILE', 'luarmor_script.lua')
luarmor_sync_url = 'https://sdkapi-public.luarmor.net/sync'
flowauth_url = os.environ.get('FLOWAUTH_URL', '')
flowauth_out_file = os.environ.get('FLOWAUTH_OUT_FILE', 'flowauth_script.lua')
flowauth_credential = os.environ.get('FLOWAUTH_CREDENTIAL', '')
obscura_url = os.environ.get('OBSCURA_URL', '')
obscura_key = os.environ.get('OBSCURA_KEY', '')
obscura_out_file = os.environ.get('OBSCURA_OUT_FILE', 'obscura_script.lua')
obscura_keycheck_url = 'https://obscuravm.com/api/v1/keycheck'
obscura_load_base = 'https://obscuravm.com/k/'
generic_url = os.environ.get('GENERIC_URL', '')
generic_out_file = os.environ.get('GENERIC_OUT_FILE', 'generic_script.lua')
generic_method = os.environ.get('GENERIC_METHOD', 'GET').upper()
generic_headers = os.environ.get('GENERIC_HEADERS', '')
generic_body = os.environ.get('GENERIC_BODY', '')
generic_extract_regex = os.environ.get('GENERIC_EXTRACT_REGEX', '')
generic_max_hops = env_int('GENERIC_MAX_HOPS', 3)
generic_retries = env_int('GENERIC_RETRIES', 2)
generic_retry_delay = env_float('GENERIC_RETRY_DELAY', 3.0)
generic_timeout = env_int('GENERIC_TIMEOUT', 60)
generic_min_bytes = env_int('GENERIC_MIN_BYTES', 0)
generic_max_bytes = env_int('GENERIC_MAX_BYTES', 0)
generic_log_file = os.environ.get('GENERIC_LOG_FILE', 'generic_fetch.log')
generic_block_signatures = ('dumper got detected', 'blocked by', 'access denied', 'unauthorized', 'insufficient permissions', 'captcha', 'cloudflare', 'verify you are human', 'verification required', 'your request has been blocked', 'ip has been banned', 'not allowed')
generic_secret_headers = {'authorization', 'cookie', 'x-api-key', 'api-key', 'key', 'token', 'catcat128', 'signature', 'sig', 'clientsecret', 'secret'}
min_bytes = 800000
max_bytes = 4000000
user_agent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Roblox/WinInet RobloxApp/0.0.0.0 (GlobalDist; RobloxDirectDownload)'
delivery_re = re.compile('https://[^\\s\\"\')]+/api/v1/luascripts/(?:delivery|public)/([0-9a-fA-F]{64})((?:[/?][^\\s\\"\')]*)?)')

def get_hwid():
    if os.path.exists(hwid_file):
        with open(hwid_file) as f:
            h = f.read().strip()
            if h:
                return h
    import uuid
    h = str(uuid.uuid4()).upper()
    with open(hwid_file, 'w') as f:
        f.write(h)
    return h

class noredirect(urllib.request.HTTPRedirectHandler):

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def request(url, method='GET', body=None, headers=None, follow=False, timeout=60):
    hdrs = {'User-Agent': user_agent, 'Accept': '*/*'}
    if headers:
        hdrs.update(headers)
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(noredirect)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with opener.open(req, timeout=timeout) as r:
            return (r.status, dict(r.headers), r.read())
    except urllib.error.HTTPError as e:
        return (e.code, dict(e.headers), e.read())
    except Exception as e:
        return (None, {}, str(e).encode())

def find_signed_url(raw: bytes):
    text = raw.decode('utf-8', 'replace').strip()
    if text.startswith('https://'):
        return text
    try:
        data = json.loads(text)
    except Exception:
        return None
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        for key in ('url', 'signed_url', 'download_url', 'cdn_url', 'script_url', 'link'):
            v = data.get(key)
            if isinstance(v, str) and v.startswith('https://'):
                return v
    return None

def get_delivery_url():
    status, headers, raw = request(public_url, follow=True)
    if status != 200 or not raw:
        return (None, status, raw)
    m = delivery_re.search(raw.decode('utf-8', 'replace'))
    if not m:
        return (None, status, raw)
    return (m.group(0), status, raw)

def luarmor_get_sync():
    status, headers, raw = request(luarmor_sync_url, follow=True)
    if status != 200 or not raw:
        return (None, status, raw)
    try:
        return (json.loads(raw.decode('utf-8', 'replace')), status, raw)
    except Exception:
        return (None, status, raw)

def luarmor_fetch_script(key: str, script_id: str):
    sync, status, raw = luarmor_get_sync()
    if sync is None:
        print(f'[luarmor] sync failed (status {status}): {raw[:120]!r}', flush=True)
        return None
    st = sync.get('st')
    nodes = sync.get('nodes', [])
    if not nodes:
        print(f'[luarmor] no nodes in sync response', flush=True)
        return None
    node = nodes[0]
    if not node.endswith('/'):
        node += '/'
    import time as _time
    now = int(_time.time())
    clienttime = now + (st - now)
    check_url = f'{node}check_key?key={urllib.parse.quote(key)}&script_id={urllib.parse.quote(script_id)}'
    catcat128 = luarmor_sign(key, script_id, clienttime)
    print(f'[luarmor] node: {node}', flush=True)
    print(f'[luarmor] clienttime: {clienttime}, catcat128: {catcat128}', flush=True)
    print(f'[luarmor] GET {check_url}', flush=True)
    status, headers, raw = request(check_url, follow=True, headers={'clienttime': str(clienttime), 'catcat128': catcat128})
    print(f'[luarmor] check_key status: {status}, {len(raw)}b', flush=True)
    if status != 200:
        print(f"[luarmor] check_key failed ({status}): {raw.decode('utf-8', 'replace')[:200]}", flush=True)
        return None
    try:
        resp = json.loads(raw.decode('utf-8', 'replace'))
    except Exception:
        text = raw.decode('utf-8', 'replace')
        if text.startswith('--[[') or 'superflow_bytecode' in text or 'loadstring' in text:
            return text
        print(f'[luarmor] non-JSON response: {text[:200]!r}', flush=True)
        return None
    print(f'[luarmor] JSON keys: {(list(resp.keys()) if isinstance(resp, dict) else type(resp))}', flush=True)
    if isinstance(resp, dict):
        for field in ('script', 'data', 'content', 'lua', 'code', 'body'):
            val = resp.get(field)
            if isinstance(val, str) and val:
                return val
        for field in ('script_b64', 'data_b64', 'encoded'):
            val = resp.get(field)
            if isinstance(val, str) and val:
                import base64
                try:
                    return base64.b64decode(val).decode('utf-8', 'replace')
                except Exception:
                    pass
        if 'code' in resp and resp['code'] == 0:
            data = resp.get('data')
            if isinstance(data, str):
                return data
            if isinstance(data, dict):
                for field in ('script', 'content', 'lua', 'code'):
                    val = data.get(field)
                    if isinstance(val, str) and val:
                        return val
    print(f'[luarmor] could not extract script from response: {resp!r}'[:200], flush=True)
    return None

def flowauth_decode_byte_string(s):
    out = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c == '\\' and i + 1 < n and s[i + 1].isdigit():
            j = i + 1
            while j < n and s[j].isdigit() and (j - i - 1 < 3):
                j += 1
            out.append(chr(int(s[i + 1:j])))
            i = j
        else:
            out.append(c)
            i += 1
    return ''.join(out)

def flowauth_extract_bootstrapper_url(loader_text):
    m = re.search('url\\s*=\\s*"((?:\\\\.|[^"\\\\])*)"', loader_text)
    if m:
        return flowauth_decode_byte_string(m.group(1))
    return None

def flowauth_fetch_from_loader(loader_url):
    print(f'[flowauth] GET loader: {loader_url}', flush=True)
    status, headers, raw = request(loader_url, follow=True)
    if status != 200 or not raw:
        print(f'[flowauth] loader fetch failed (status {status}): {raw[:120]!r}', flush=True)
        return None
    loader_text = raw.decode('utf-8', 'replace')
    bootstrapper_url = flowauth_extract_bootstrapper_url(loader_text)
    if not bootstrapper_url:
        print(f'[flowauth] could not extract bootstrapper URL from loader', flush=True)
        return None
    print(f'[flowauth] bootstrapper URL: {bootstrapper_url}', flush=True)
    status, headers, raw = request(bootstrapper_url, follow=True)
    if status != 200 or not raw:
        print(f'[flowauth] bootstrapper fetch failed (status {status}): {raw[:120]!r}', flush=True)
        return None
    return raw.decode('utf-8', 'replace')

def flowauth_fetch_direct(bootstrapper_url):
    print(f'[flowauth] GET bootstrapper: {bootstrapper_url}', flush=True)
    status, headers, raw = request(bootstrapper_url, follow=True)
    if status != 200 or not raw:
        print(f'[flowauth] bootstrapper fetch failed (status {status}): {raw[:120]!r}', flush=True)
        return None
    return raw.decode('utf-8', 'replace')

def obscura_extract_script_id(url):
    url = url.rstrip('/')
    m = re.search('/scripts/(\\d+)$', url)
    if m:
        return m.group(1)
    m = re.search('/k/([^/]+)$', url)
    if m:
        return m.group(1)
    if url.isdigit():
        return url
    return None

def obscura_check_key(script_id, key, hwid=None):
    if hwid is None:
        hwid = get_hwid()
    params = urllib.parse.urlencode({'script_id': script_id, 'key': key, 'hwid': hwid, 'uid': ''})
    check_url = f'{obscura_keycheck_url}?{params}'
    print(f'[obscura] keycheck: {check_url}', flush=True)
    status, headers, raw = request(check_url, follow=True)
    print(f'[obscura] keycheck status: {status}, {len(raw)}b', flush=True)
    if status != 200:
        print(f"[obscura] keycheck failed ({status}): {raw.decode('utf-8', 'replace')[:200]}", flush=True)
        return None
    try:
        return json.loads(raw.decode('utf-8', 'replace'))
    except Exception:
        print(f'[obscura] keycheck non-JSON response: {raw[:200]!r}', flush=True)
        return None

def obscura_fetch_script(script_id):
    load_url = f'{obscura_load_base}{script_id}'
    print(f'[obscura] GET script: {load_url}', flush=True)
    status, headers, raw = request(load_url, follow=True, headers={'User-Agent': user_agent, 'Accept': '*/*', 'Referer': 'https://www.roblox.com/'})
    print(f'[obscura] fetch status: {status}, {len(raw)}b', flush=True)
    if status != 200:
        print(f"[obscura] fetch failed ({status}): {raw.decode('utf-8', 'replace')[:200]}", flush=True)
        return None
    text = raw.decode('utf-8', 'replace')
    if 'dumper got detected' in text or 'blocked by Obscura' in text:
        print(f'[obscura] BLOCKED: {text.strip()}', flush=True)
        print('[obscura] Obscura detected a non-runtime request. The script is', flush=True)
        print('[obscura] only served to the Obscura VM runtime with proper anti-tamper', flush=True)
        print('[obscura] headers. Cannot fetch outside a Roblox executor.', flush=True)
        return None
    if text.startswith('--') or 'return' in text[:200] or 'loadstring' in text[:200]:
        print(f'[obscura] fetched {len(text)} bytes of Lua script', flush=True)
        return text
    if 'Protected by Obscura' in text:
        print(f'[obscura] BLOCKED: protected endpoint, no script content', flush=True)
        return None
    print(f'[obscura] unexpected response (first 200 chars): {text[:200]!r}', flush=True)
    return None

class genericlog:

    def __init__(self, path):
        self.path = path
        self.fh = None
        if path:
            try:
                self.fh = open(path, 'a')
            except OSError as e:
                print(f'[generic] could not open log file {path}: {e}', flush=True)

    def log(self, level, msg):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{level:<5}] {msg}"
        print(line, flush=True)
        if self.fh:
            self.fh.write(line + '\n')
            self.fh.flush()

    def close(self):
        if self.fh:
            self.fh.close()
            self.fh = None

def generic_parse_headers(raw):
    headers = {}
    if not raw:
        return headers
    raw = raw.strip()
    if not raw:
        return headers
    if raw.startswith('{'):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                for k, v in data.items():
                    headers[str(k)] = str(v)
                return headers
        except Exception:
            pass
    for part in re.split('[;\\n]', raw):
        if ':' in part:
            k, v = part.split(':', 1)
            headers[k.strip()] = v.strip()
    return headers

def generic_redact_headers(headers):
    out = {}
    for k, v in headers.items():
        if k.lower() in generic_secret_headers:
            out[k] = '***redacted***'
        else:
            out[k] = v
    return out

def generic_looks_like_script(text):
    head = text.lstrip()[:300]
    if not head:
        return False
    if head.startswith(('return ', 'local ', 'function ', '--[[', '--', 'loadstring', 'require ', 'getgenv', 'game:', 'task.', 'spawn', 'pcall')):
        return True
    return any((marker in head for marker in ('loadstring', 'getgenv', 'game:', 'task.wait')))

def generic_extract_url(text, regex):
    if regex:
        m = re.search(regex, text)
        if m:
            return m.group(1).strip()
        return None
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            for key in ('url', 'script_url', 'download_url', 'cdn_url', 'script', 'link', 'bootstrapper', 'bootstrapper_url'):
                v = data.get(key)
                if isinstance(v, str) and v.startswith(('http://', 'https://')):
                    return v
    except Exception:
        pass
    candidates = re.findall('https?://[^\\s\\"\'<>\\\\)\\]\\}]+', text)
    if not candidates:
        return None
    preferred = [u for u in candidates if re.search('(script|lua|asset|download|get|\\.lua|bootstrapper)', u)]
    return preferred[0] if preferred else candidates[0]

def generic_request(url, method, headers, body, log, retries, delay, timeout):
    data = None if not body else body.encode() if isinstance(body, str) else body
    last_status, last_headers, last_raw = (None, {}, b'')
    for attempt in range(1, retries + 2):
        t0 = time.time()
        status, rheaders, raw = request(url, method=method, body=data, headers=headers, follow=True, timeout=timeout)
        elapsed_ms = (time.time() - t0) * 1000
        last_status, last_headers, last_raw = (status, rheaders, raw)
        if headers:
            log.log('DEBUG', f'request headers: {generic_redact_headers(headers)}')
        if body:
            body_preview = body if len(body) <= 100 else body[:100] + '...'
            log.log('DEBUG', f'request body: {body_preview!r}')
        log.log('INFO', f"{method} {url} -> status={status}, {len(raw)}b, {elapsed_ms:.0f}ms, content-type={rheaders.get('Content-Type', '-')}, location={rheaders.get('Location', '-')}")
        if status == 200 and raw:
            return (status, rheaders, raw, True)
        retryable = status is None or status == 429 or status >= 500
        if retryable and attempt <= retries:
            if status == 429:
                try:
                    wait = float(rheaders.get('Retry-After', delay))
                except (TypeError, ValueError):
                    wait = delay
            else:
                wait = delay
            log.log('WARN', f'retryable status {status}, backing off {wait}s (attempt {attempt}/{retries + 1})')
            time.sleep(wait)
            continue
        log.log('ERROR', f'request failed: status={status}, {len(raw)}b')
        return (status, rheaders, raw, False)
    log.log('ERROR', f'request failed after {retries + 1} attempts: status={last_status}')
    return (last_status, last_headers, last_raw, False)

def generic_fetch_from_url(entry_url, log, max_hops, retries, delay, timeout, regex, headers, body, method, min_bytes, max_bytes):
    current = entry_url
    for hop in range(max_hops + 1):
        log.log('INFO', f'--- hop {hop}/{max_hops}: {current} ---')
        status, _rheaders, raw, ok = generic_request(current, method, headers, body, log, retries, delay, timeout)
        if not ok:
            return (None, f'request to {current} failed (status {status})')
        text = raw.decode('utf-8', 'replace')
        if not text.strip():
            return (None, f'empty body from {current}')
        if len(text) < 4096:
            lowered = text.lower()
            for sig in generic_block_signatures:
                if sig in lowered:
                    log.log('WARN', f'block-signature {sig!r} in response from {current}: {text.strip()[:200]!r}')
                    return (None, f'blocked/error page from {current} ({sig!r})')
        explicit_size_ok = min_bytes and len(text) >= min_bytes and (not (max_bytes and len(text) > max_bytes))
        if explicit_size_ok:
            log.log('INFO', f'hop {hop}: meets MIN_BYTES={min_bytes} ({len(text)}b), accepting as final')
            return (text, None)
        next_url = generic_extract_url(text, regex)
        if next_url and next_url != current and (hop < max_hops):
            log.log('INFO', f'hop {hop}: extracted nested URL -> {next_url}')
            current = next_url
            continue
        if generic_looks_like_script(text):
            if max_bytes and len(text) > max_bytes:
                log.log('WARN', f'content {len(text)}b exceeds MAX_BYTES={max_bytes}, treating as non-script')
                return (None, f'content from {current} exceeds MAX_BYTES')
            log.log('INFO', f'hop {hop}: no nested URL, looks like script content ({len(text)}b), accepting as final')
            return (text, None)
        if regex:
            return (None, f'EXTRACT_REGEX did not match in response from {current}')
        return (None, f'no nested URL found in response from {current} (first 200 chars: {text[:200]!r})')
    return (None, f'exhausted {max_hops + 1} hops without final script')

def main():
    if generic_url:
        print('[*] Generic whitelist-service fetch enabled', flush=True)
        log = genericlog(generic_log_file)
        try:
            log.log('INFO', f"generic config: method={generic_method}, max_hops={generic_max_hops}, retries={generic_retries}, timeout={generic_timeout}s, min_bytes={generic_min_bytes}, max_bytes={generic_max_bytes}, extract_regex={generic_extract_regex or '(auto)'}")
            headers = generic_parse_headers(generic_headers)
            if headers:
                log.log('INFO', f'custom headers: {generic_redact_headers(headers)}')
            urls = [u.strip() for u in generic_url.split(',') if u.strip()]
            script, err = (None, None)
            for entry in urls:
                script, err = generic_fetch_from_url(entry, log, generic_max_hops, generic_retries, generic_retry_delay, generic_timeout, generic_extract_regex, headers, generic_body, generic_method, generic_min_bytes, generic_max_bytes)
                if script is not None:
                    break
                log.log('WARN', f'entry {entry} failed: {err}, trying next entry' if len(urls) > 1 else f'entry {entry} failed: {err}')
            if script:
                with open(generic_out_file, 'w') as f:
                    f.write(script)
                log.log('SUCCESS', f'saved {len(script)} bytes -> {generic_out_file}')
                print(f'[SUCCESS] Generic script: {len(script)} bytes -> {generic_out_file}', flush=True)
                sys.exit(0)
            log.log('ERROR', f'generic fetch failed: {err}')
            print(f'[!] Generic fetch failed: {err}', flush=True)
            sys.exit(1)
        finally:
            log.close()
    if obscura_url:
        script_id = obscura_extract_script_id(obscura_url)
        if not script_id:
            print(f'[!] Could not extract script ID from URL: {obscura_url}', flush=True)
            sys.exit(1)
        print(f'[*] Obscura fetch: script_id={script_id}', flush=True)
        result = obscura_check_key(script_id, obscura_key)
        if result:
            code = result.get('code', 'UNKNOWN')
            msg = result.get('message', '')
            print(f'[obscura] keycheck result: code={code}, message={msg}', flush=True)
            if code == 'SCRIPT_ID_INCORRECT':
                print('[obscura] the script ID is incorrect or does not exist', flush=True)
                sys.exit(1)
            if obscura_key:
                valid = result.get('valid', code == 'KEY_VALID')
                if not valid:
                    print(f'[obscura] key invalid: {msg}', flush=True)
                    sys.exit(1)
        else:
            print('[obscura] keycheck failed, proceeding with fetch anyway', flush=True)
        script = obscura_fetch_script(script_id)
        if script:
            with open(obscura_out_file, 'w') as f:
                f.write(script)
            print(f'[SUCCESS] Obscura script: {len(script)} bytes -> {obscura_out_file}', flush=True)
            sys.exit(0)
        else:
            print('[!] Obscura fetch failed (blocked or no content)', flush=True)
            sys.exit(1)
    if flowauth_url:
        if '/v1/loaders/' in flowauth_url:
            script = flowauth_fetch_from_loader(flowauth_url)
        else:
            script = flowauth_fetch_direct(flowauth_url)
        if script:
            with open(flowauth_out_file, 'w') as f:
                f.write(script)
            print(f'[SUCCESS] FlowAuth script: {len(script)} bytes -> {flowauth_out_file}', flush=True)
            sys.exit(0)
        else:
            print('[!] FlowAuth fetch failed', flush=True)
            sys.exit(1)
    if luarmor_key:
        print(f'[*] LuarMor fetch: key={luarmor_key[:8]}... script_id={luarmor_script_id}', flush=True)
        script = luarmor_fetch_script(luarmor_key, luarmor_script_id)
        if script:
            with open(luarmor_out_file, 'w') as f:
                f.write(script)
            print(f'[SUCCESS] LuarMor script: {len(script)} bytes -> {luarmor_out_file}', flush=True)
            sys.exit(0)
        else:
            print('[!] LuarMor fetch failed', flush=True)
            sys.exit(1)
    hwid = get_hwid()
    print(f'[*] HWID: {hwid}', flush=True)
    attempt_no = 0
    while True:
        attempt_no += 1
        print(f'[attempt {attempt_no}] GET public loader: {public_url}', flush=True)
        delivery_url, status, raw = get_delivery_url()
        if delivery_url is None:
            print(f'[attempt {attempt_no}] loader fetch status {status}, no delivery URL ({raw[:120]!r}), retrying', flush=True)
            time.sleep(5)
            continue
        print(f'[attempt {attempt_no}] delivery: {delivery_url}', flush=True)
        if '?' in delivery_url:
            delivery_url = delivery_url.split('?')[0]
        post_url = f'{delivery_url}?v=2&errors=text'
        payload = script_key.encode()
        print(f'[attempt {attempt_no}] POST key -> {post_url}', flush=True)
        status, headers, raw = request(post_url, method='POST', body=payload, headers={'Content-Type': 'text/plain', 'x-hwid': hwid})
        if status == 429:
            retry_after = float(headers.get('Retry-After', 60))
            print(f'[attempt {attempt_no}] 429 rate limited, backing off {retry_after}s', flush=True)
            time.sleep(retry_after + 2)
            continue
        if status in (400, 401, 403):
            print(f"[attempt {attempt_no}] denied ({status}): {raw.decode('utf-8', 'replace')[:200]}", flush=True)
            time.sleep(5)
            continue
        if status not in (200, 302, 303, 307, 308):
            print(f'[attempt {attempt_no}] delivery status {status}, retrying', flush=True)
            time.sleep(5)
            continue
        signed = headers.get('Location') or find_signed_url(raw)
        if not signed:
            print(f'[attempt {attempt_no}] no signed URL in response ({raw[:120]!r}), retrying', flush=True)
            time.sleep(5)
            continue
        print(f'[attempt {attempt_no}] signed URL: {signed}', flush=True)
        s2, h2, body = request(signed, follow=True)
        if s2 != 200 or not body:
            print(f'[attempt {attempt_no}] script download failed (status {s2}), retrying', flush=True)
            time.sleep(5)
            continue
        if min_bytes <= len(body) <= max_bytes:
            with open(out_file, 'wb') as f:
                f.write(body)
            print(f'[SUCCESS] attempt {attempt_no}: {len(body)} bytes -> {out_file}', flush=True)
            sys.exit(0)
        else:
            print(f'[attempt {attempt_no}] downloaded {len(body)} bytes (outside expected window), retrying', flush=True)
            time.sleep(5)
if __name__ == '__main__':
    main()
