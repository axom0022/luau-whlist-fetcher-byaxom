#!/usr/bin/env python3
"""
Run the LuarMor loader + SDK in a real Lua VM (lupa, Lua 5.4) with a
stubbed Roblox environment. The SDK uses Roblox-patched syntax
(compound assignments like +=, and //, ^ operators), so compound
assignments are expanded first. HTTP calls are passed through to the
real luarmor API, and every loadstring() argument is captured.
"""
import re
import urllib.request
import urllib.error

from lupa.lua54 import LuaRuntime

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "Roblox/WinInet RobloxApp/0.0.0.0 (GlobalDist; RobloxDirectDownload)")

http_calls = []


def real_http(url, method="GET", body=None, headers=None):
    hdrs = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    data = body.encode() if isinstance(body, str) else body
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return None, str(e).encode()


def lua_http_get(*args):
    url = args[-1]
    http_calls.append(("GET", url, None))
    print(f"[http] GET {url}", flush=True)
    status, body = real_http(url, "GET")
    print(f"[http] -> {status} {len(body)}b", flush=True)
    return body.decode("utf-8", "replace")


def lua_http_post(*args):
    headers = None
    if len(args) >= 4 or (len(args) == 3 and not isinstance(args[-1], str)):
        url, body, headers = args[-3], args[-2], args[-1]
    else:
        url, body = args[-2], args[-1]
    http_calls.append(("POST", url, body))
    print(f"[http] POST {url} body={body!r} hdrs={headers}", flush=True)
    status, resp = real_http(url, "POST", body=body, headers=headers)
    print(f"[http] -> {status} {len(resp)}b", flush=True)
    return resp.decode("utf-8", "replace")


COMPOUND_OPS = ('//=', '..=', '+=', '-=', '*=', '/=', '%=', '^=')


def _is_word_char(c):
    return c.isalnum() or c == '_'


def _skip_long_bracket_at(text, i):
    """If text[i] starts a Lua long bracket string [[...]] or [=...[=...],
    return the index just past it. Otherwise return -1."""
    n = len(text)
    if i >= n or text[i] != '[':
        return -1
    # Check for [[
    if i + 1 < n and text[i + 1] == '[':
        j = i + 2
        while j < n:
            if text[j:j+2] == ']]':
                return j + 2
            j += 1
        return n  # unterminated
    # Check for [=...[=...]
    for k in range(1, 10):
        if i + k < n and text[i + k] == '[' and text[i+1:i+k] == '=' * (k - 1):
            close = ']' + '=' * (k - 1) + ']'
            j = i + k + 1
            while j < n:
                if text[j:j+len(close)] == close:
                    return j + len(close)
                j += 1
            return n  # unterminated
    return -1


def _skip_string_or_longbracket(text, i):
    """If text[i] starts a string ("...", '...') or long bracket string,
    return the index just past it. Otherwise return -1."""
    n = len(text)
    c = text[i]
    if c in ('"', "'"):
        j = i + 1
        while j < n:
            if text[j] == '\\':
                j += 2
                continue
            if text[j] == c:
                return j + 1
            j += 1
        return n
    return _skip_long_bracket_at(text, i)


def _ends_with_end(s):
    """Check if string s ends with the `end` keyword (word-boundary checked)."""
    s_stripped = s.rstrip()
    if len(s_stripped) < 3:
        return False
    if s_stripped[-3:] != 'end':
        return False
    if len(s_stripped) > 3 and _is_word_char(s_stripped[-4]):
        return False
    return True


def _find_keyword(text, start, kw, in_str_state):
    """Find next occurrence of keyword kw at bracket-depth 0, respecting
    strings. Returns index or -1. in_str_state tracks string context
    (pass the current string state; we scan fresh)."""
    i = start
    n = len(text)
    depth = 0
    in_str = None
    while i < n:
        c = text[i]
        if in_str:
            if c == '\\':
                i += 2
                continue
            if c == in_str:
                in_str = None
            i += 1
            continue
        if c in ('"', "'"):
            in_str = c
            i += 1
            continue
        if c == '[':
            lb_end = _skip_long_bracket_at(text, i)
            if lb_end != -1:
                i = lb_end
                continue
        if c in '([':
            depth += 1
            i += 1
            continue
        if c in ')]':
            depth -= 1
            i += 1
            continue
        if depth == 0 and text.startswith(kw, i):
            before_ok = i == 0 or not _is_word_char(text[i - 1])
            after = i + len(kw)
            after_ok = after >= n or not _is_word_char(text[after])
            if before_ok and after_ok:
                return i
        i += 1
    return -1


def transform_if_expressions(text: str) -> str:
    """Wrap Roblox if-expressions: `x = if C then A else B end` becomes
    `x = (function() if C then return A else return B end end)()`.
    Handles `= if` and `( if` forms. Iterates so nested if-expressions
    inside wrappers are wrapped too."""
    for _ in range(10):
        new = _transform_if_expressions_once(text)
        if new == text:
            break
        text = new
    return text


def _transform_if_expressions_once(text: str) -> str:
    edits = []
    spans = []  # (start, end) of if-expressions already wrapped this pass
    i = 0
    n = len(text)
    in_str = None
    while i < n:
        c = text[i]
        if in_str:
            if c == '\\':
                i += 2
                continue
            if c == in_str:
                in_str = None
            i += 1
            continue
        if c in ('"', "'"):
            in_str = c
            i += 1
            continue
        # Check for long bracket strings [[ ... ]] or [=...[...]=...]
        if c == '[':
            lb_end = _skip_long_bracket_at(text, i)
            if lb_end != -1:
                i = lb_end
                continue
        # expression-position if: preceded by = ( , { or return
        is_expr_if = False
        if text.startswith('if', i):
            before_ok = i == 0 or not _is_word_char(text[i - 1])
            after_ok = i + 2 >= n or not _is_word_char(text[i + 2])
            if before_ok and after_ok:
                j = i - 1
                while j >= 0 and text[j] in ' \t':
                    j -= 1
                if j >= 0 and (text[j] in '=({,' or (j >= 5 and text[j-5:j+1] == 'return' and (j-6 < 0 or not _is_word_char(text[j-6])))):
                    is_expr_if = True
        if is_expr_if:
            # skip if nested inside an already-recorded span
            if not any(s <= i < e for s, e in spans):
                end = _parse_if_expression_end(text, i)
                if end > i:
                    body = text[i:end]
                    cond, a, b = _split_if_body(body)
                    if cond is not None:
                        # Add `return` before each expression-only branch so the
                        # wrapped function returns the branch value. Branches that
                        # already start with `return` are left alone.
                        new_body = _add_returns_to_branches(body)
                        # The obfuscator ALWAYS omits the if-expression's own
                        # `end`. _parse_if_expression_end stops at the `;`,
                        # `else`/`elseif`, closing bracket, or outer `end` —
                        # body never includes the if-expression's own `end`.
                        # Always append `end` for the if (even if body ends
                        # with a nested if's `end`, which is a different end).
                        new_body = new_body + " end"
                        repl = f"(function() {new_body} end)()"
                        edits.append((i, end, repl))
                        spans.append((i, end))
                        i = end
                        continue
        i += 1
    for start, end, repl in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:start] + repl + text[end:]
    return text


def _parse_if_expression_end(text: str, if_pos: int) -> int:
    """Find the index just past the matching `end` of the if starting at
    if_pos, counting nested if/end keywords (string-aware).

    The obfuscator omits `end` before `;else`/`;elseif`/`;else if`. When
    the if-expression already has its own `else` branch (seen_else=True),
    a subsequent `;` followed by `else` at depth 1 is the terminator —
    the `;` replaces the omitted `end`."""
    i = if_pos + 2  # skip the initial 'if' itself
    n = len(text)
    depth = 1
    in_str = None
    seen_else = False
    seen_else_branch = False  # set by `else`, not `elseif'
    bracket_depth = 0  # tracks ( [ { inside the if-expression
    while i < n:
        c = text[i]
        if in_str:
            if c == '\\':
                i += 2
                continue
            if c == in_str:
                in_str = None
            i += 1
            continue
        if c in ('"', "'"):
            in_str = c
            i += 1
            continue
        # Check for long bracket strings [[ ... ]] or [=...[...]=...]
        if c == '[':
            lb_end = _skip_long_bracket_at(text, i)
            if lb_end != -1:
                i = lb_end
                continue
        # track bracket depth: ( [ { increment, ) ] } decrement
        if c in '([{':
            bracket_depth += 1
            i += 1
            continue
        if c in ')]}':
            if bracket_depth == 0 and depth == 1:
                # if-expression is wrapped in (...)/[...]/{...}; the closing
                # bracket serves as the terminator (replaces the omitted end)
                return i
            bracket_depth -= 1
            i += 1
            continue
        if text.startswith('if', i):
            before_ok = i == 0 or not _is_word_char(text[i - 1])
            after_ok = i + 2 >= n or not _is_word_char(text[i + 2])
            if before_ok and after_ok:
                # not part of 'elseif'
                if i >= 2 and text[i - 2:i] == 'el':
                    i += 2
                    continue
                depth += 1
                i += 2
                continue
        # track if-expression's own else/elseif at any depth. The obfuscator
        # omits ALL if-expression `end`s, so nested if-expressions don't
        # decrement depth back to 1 before the outer `else`. The outer
        # if-expression's `else` may be at depth > 1.
        # If we've already seen an `else` branch (not `elseif`) and encounter
        # another `else`/`elseif` at depth 1, the if-expression has ended —
        # its `end` was omitted and this keyword belongs to an outer if.
        if text.startswith('elseif', i):
            cb = i == 0 or not _is_word_char(text[i - 1])
            ca = i + 6 >= n or not _is_word_char(text[i + 6])
            if cb and ca:
                if seen_else_branch and depth == 1:
                    return i  # if-expression ended; `elseif` is outer's
                seen_else = True
                i += 6
                continue
        if text.startswith('else', i):
            cb = i == 0 or not _is_word_char(text[i - 1])
            ca = i + 4 >= n or not _is_word_char(text[i + 4])
            if cb and ca:
                if seen_else_branch and depth == 1:
                    return i  # if-expression ended; `else` is outer's
                seen_else = True
                seen_else_branch = True
                i += 4
                continue
        if text.startswith('end', i):
            before_ok = i == 0 or not _is_word_char(text[i - 1])
            after_ok = i + 3 >= n or not _is_word_char(text[i + 3])
            if before_ok and after_ok:
                if depth == 1:
                    # The if-expression's own `end` was omitted by the
                    # obfuscator. This `end` belongs to the outer block —
                    # return its position, not past it, so the outer block's
                    # structure is preserved.
                    return i
                depth -= 1
                if depth == 0:
                    return i + 3
                i += 3
                continue
        # obfuscator omits `end` before `;` terminator. Since if-expression
        # branches are expressions (not statements), there are no `;` inside
        # branches. The first `;` after the if-expression's own `else`/`elseif`
        # is always the terminator — it replaces the omitted `end`. This holds
        # even when `else if` creates a nested if (depth > 1), because the
        # nested if-expression's `end` is also omitted.
        if c == ';' and seen_else:
            return i  # return position of ';', not past it
        i += 1
    return -1


def _split_if_body(body: str):
    """body = 'if C then A [else B] end'. Returns (cond, a, b)."""
    # cond: between 'if' and first top-level 'then'
    i = 2  # skip 'if'
    n = len(body)
    in_str = None
    depth = 0
    then_pos = -1
    while i < n:
        c = body[i]
        if in_str:
            if c == '\\':
                i += 2
                continue
            if c == in_str:
                in_str = None
            i += 1
            continue
        if c in ('"', "'"):
            in_str = c
            i += 1
            continue
        if c == '[':
            lb_end = _skip_long_bracket_at(body, i)
            if lb_end != -1:
                i = lb_end
                continue
        if c in '([':
            depth += 1
        elif c in ')]':
            depth -= 1
        elif depth == 0 and body.startswith('then', i):
            cb = i == 0 or not _is_word_char(body[i - 1])
            ca = i + 4 >= n or not _is_word_char(body[i + 4])
            if cb and ca:
                then_pos = i
                break
        i += 1
    if then_pos < 0:
        return None, None, None
    cond = body[2:then_pos].strip()
    # find top-level else and the matching end
    i = then_pos + 4
    ifdepth = 1
    else_pos = -1
    end_pos = -1
    in_str = None
    while i < n:
        c = body[i]
        if in_str:
            if c == '\\':
                i += 2
                continue
            if c == in_str:
                in_str = None
            i += 1
            continue
        if c in ('"', "'"):
            in_str = c
            i += 1
            continue
        if c == '[':
            lb_end = _skip_long_bracket_at(body, i)
            if lb_end != -1:
                i = lb_end
                continue
        if body.startswith('if', i):
            cb = i == 0 or not _is_word_char(body[i - 1])
            ca = i + 2 >= n or not _is_word_char(body[i + 2])
            if cb and ca and not (i >= 2 and body[i - 2:i] == 'el'):
                ifdepth += 1
                i += 2
                continue
        if body.startswith('end', i):
            cb = i == 0 or not _is_word_char(body[i - 1])
            ca = i + 3 >= n or not _is_word_char(body[i + 3])
            if cb and ca:
                ifdepth -= 1
                if ifdepth == 0:
                    end_pos = i
                    break
                i += 3
                continue
        if ifdepth == 1 and body.startswith('elseif', i):
            cb = i == 0 or not _is_word_char(body[i - 1])
            ca = i + 6 >= n or not _is_word_char(body[i + 6])
            if cb and ca:
                # treat as 'else' + nested 'if': skip past 'else', the 'if'
                # check below counts it at ifdepth >= 1
                if else_pos < 0:
                    else_pos = i
                i += 4
                continue
        if ifdepth == 1 and body.startswith('else', i):
            cb = i == 0 or not _is_word_char(body[i - 1])
            ca = i + 4 >= n or not _is_word_char(body[i + 4])
            if cb and ca:
                if else_pos >= 0:
                    # already in else branch; leave for normal skip
                    i += 4
                    continue
                else_pos = i
                i += 4
                continue
        i += 1
    if end_pos < 0:
        # obfuscator omitted `end`; the body runs to the end of the string
        end_pos = n
    a = body[then_pos + 4:else_pos if else_pos >= 0 else end_pos].strip()
    b = None
    if else_pos >= 0:
        b = body[else_pos + 4:end_pos].strip()
    return cond, a, b


def _add_returns_to_branches(body: str) -> str:
    """Add `return` before each expression-only branch in an if-expression body.

    body = 'if C then A [else B] [elseif C2 then A2] ... end'
    For each `then` and each bare `else` (not `elseif` or `else if`), if the
    branch doesn't already start with `return`, prepend `return `.
    `elseif` is copied as-is (its branch is handled by the `then` after it).
    `else if` (two keywords) is left as-is (the `if` starts a new statement).
    """
    out = []
    i = 0
    n = len(body)
    in_str = None
    while i < n:
        c = body[i]
        if in_str:
            if c == '\\':
                out.append(c)
                out.append(body[i + 1])
                i += 2
                continue
            out.append(c)
            if c == in_str:
                in_str = None
            i += 1
            continue
        if c in ('"', "'"):
            in_str = c
            out.append(c)
            i += 1
            continue
        if c == '[':
            lb_end = _skip_long_bracket_at(body, i)
            if lb_end != -1:
                out.append(body[i:lb_end])
                i = lb_end
                continue
        # 'elseif' is a single keyword - copy as-is
        if body.startswith('elseif', i):
            cb = i == 0 or not _is_word_char(body[i - 1])
            ca = i + 6 >= n or not _is_word_char(body[i + 6])
            if cb and ca:
                out.append('elseif')
                i += 6
                continue
        # bare 'else' (not 'elseif')
        if body.startswith('else', i):
            cb = i == 0 or not _is_word_char(body[i - 1])
            ca = i + 4 >= n or not _is_word_char(body[i + 4])
            if cb and ca:
                out.append('else')
                i += 4
                # skip whitespace, preserving it
                while i < n and body[i] in ' \t':
                    out.append(body[i])
                    i += 1
                # if next is 'if', it's 'else if' — the else branch is itself
                # an if-expression. Insert `return ` so it becomes
                # `else return if ...` and gets wrapped in the next pass.
                if body.startswith('if', i):
                    cb2 = i == 0 or not _is_word_char(body[i - 1])
                    ca2 = i + 2 >= n or not _is_word_char(body[i + 2])
                    if cb2 and ca2:
                        out.append('return ')
                        continue
                # check if next is 'return'
                if body.startswith('return', i):
                    cb2 = i == 0 or not _is_word_char(body[i - 1])
                    ca2 = i + 6 >= n or not _is_word_char(body[i + 6])
                    if cb2 and ca2:
                        out.append('return')
                        i += 6
                        continue
                out.append('return ')
                continue
        # 'then' - insert 'return ' after if branch doesn't start with 'return'
        if body.startswith('then', i):
            cb = i == 0 or not _is_word_char(body[i - 1])
            ca = i + 4 >= n or not _is_word_char(body[i + 4])
            if cb and ca:
                out.append('then')
                i += 4
                # skip whitespace, preserving it
                while i < n and body[i] in ' \t':
                    out.append(body[i])
                    i += 1
                # check if next is 'return'
                if body.startswith('return', i):
                    cb2 = i == 0 or not _is_word_char(body[i - 1])
                    ca2 = i + 6 >= n or not _is_word_char(body[i + 6])
                    if cb2 and ca2:
                        out.append('return')
                        i += 6
                        continue
                out.append('return ')
                continue
        out.append(c)
        i += 1
    return ''.join(out)


def find_lhs_start(text: str, op_start: int) -> int:
    """Walk backward from op_start to the start of the LHS expression.
    Handles names, chained [..] (with nesting) and .field access."""
    j = op_start - 1
    n = len(text)
    # skip whitespace
    while j >= 0 and text[j] in ' \t':
        j -= 1
    if j < 0:
        return -1
    start = None
    while j >= 0:
        c = text[j]
        if c.isalnum() or c == '_':
            k = j
            while k >= 0 and (text[k].isalnum() or text[k] == '_'):
                k -= 1
            j = k
            start = k + 1
            # allow .field before the name
            if j >= 0 and text[j] == '.':
                k = j - 1
                while k >= 0 and (text[k].isalnum() or text[k] == '_'):
                    k -= 1
                if k >= 0 and (text[k].isalnum() or text[k] == '_'):
                    j = k
                    start = k + 1
                else:
                    return start
            continue
        if c == ']':
            # find matching [ backward
            depth = 0
            k = j
            while k >= 0:
                if text[k] == ']':
                    depth += 1
                elif text[k] == '[':
                    depth -= 1
                    if depth == 0:
                        break
                k -= 1
            if depth != 0:
                return -1
            start = k
            j = k - 1
            # after a ] group, allow another ] group or .field
            continue
        # anything else ends the LHS
        break
    return start if start is not None else -1


def expand_compound_assignments(text: str) -> str:
    """Expand Roblox compound assignments: a op= b  ->  a = a op b.
    Only applied outside string literals (both quote styles)."""
    out = []
    i = 0
    n = len(text)
    in_str = None
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == '\\':
                if i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
            elif c == in_str:
                in_str = None
            i += 1
            continue
        if c in ('"', "'"):
            in_str = c
            out.append(c)
            i += 1
            continue
        if c == '[':
            lb_end = _skip_long_bracket_at(text, i)
            if lb_end != -1:
                out.append(text[i:lb_end])
                i = lb_end
                continue
        op = next((o for o in COMPOUND_OPS if text.startswith(o, i)), None)
        if op:
            lhs_start = find_lhs_start(text, i)
            if lhs_start >= 0:
                # The LHS chars were already emitted into out; drop them
                out[len(out) - (i - lhs_start):] = []
                lhs = text[lhs_start:i].rstrip()
                base_op = op[:-1]  # '+=' -> '+'
                out.append(f"{lhs}={lhs}{base_op}")
                i += len(op)
                continue
            # no recognizable LHS: leave as-is
            out.append(c)
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def build_env():
    lua = LuaRuntime()
    g = lua.globals()
    g.lua_http_get_ref = lua_http_get
    g.lua_http_post_ref = lua_http_post
    g._ENV_TABLE = lua.table()
    g._captured = ""

    def get_service(name):
        svc = lua.table()
        if name == "HttpService":
            svc.HttpGet = lua_http_get
            svc.HttpPost = lua_http_post
            svc.Request = lua_http_post
        return svc

    game = lua.table()
    game.GetService = get_service
    game.HttpGet = lua_http_get
    game.HttpPost = lua_http_post
    g.game = game

    lua.execute("""
        function getgenv() return _ENV_TABLE end
        function setgenv(t) for k,v in pairs(t) do _ENV_TABLE[k]=v end end
        function warn(...) end
        function makefolder(...) return true end
        function readfile(...) return nil end
        function writefile(...) return true end
        loadstring = function(s, name, mode, ...)
            local f = load(s, name or "chunk", mode or "t")
            if f then
                if type(s) == 'string' and #s > 500 then
                    _captured = (_captured or '') .. s .. '\\n--[[SEG-END]]\\n'
                end
            end
            return f
        end
        task = {
            wait = function() end,
            spawn = function(f) if type(f)=='function' then f() end end,
            delay = function(_, f) if type(f)=='function' then f() end end,
            defer = function(f) if type(f)=='function' then f() end end,
            create = function(f)
                local t = {}
                function t:Fire() if type(f)=='function' then f() end end
                return t
            end,
        }
        syn = {
            HttpGet = lua_http_get_ref,
            HttpPost = lua_http_post_ref,
            get_data = function(u) return lua_http_get_ref(u) end,
            request = function(u, b, h) return lua_http_post_ref(u, b, h) end,
            callback = function(f) if type(f)=='function' then f() end end,
            queue_callback = function(f) if type(f)=='function' then f() end end,
        }
        http_get = lua_http_get_ref
        http_post = lua_http_post_ref
    """)
    return lua


def main():
    lua = build_env()
    loader = open("/home/user/luarmor_loader.lua").read()
    sdk = open("/home/user/luarmor_sdk.lua").read()

    # Pre-expand compound assignments and if-expressions in both files
    loader = transform_if_expressions(expand_compound_assignments(loader))
    sdk = transform_if_expressions(expand_compound_assignments(sdk))

    # Serve the transformed SDK via readfile so the loader skips its
    # HTTP fetch of the un-transformed (non-compiling) copy.
    g = lua.globals()
    g.readfile = lambda path: sdk if str(path).endswith(".lua") else None

    # Sanity: SDK must compile now
    g._SDK = sdk
    lua.execute('''
        local f, err = loadstring(_SDK)
        if type(f) ~= "function" then
            error("SDK compile failed: " .. tostring(err))
        end
    ''')
    print("[*] SDK compiles OK under Lua 5.4", flush=True)

    print("[*] executing loader...", flush=True)
    try:
        lua.execute(loader)
    except Exception as e:
        print(f"[!] loader execute raised: {e}", flush=True)

    captured = g._captured or ""
    if captured:
        with open("/home/user/captured_script.lua", "w") as f:
            f.write(captured)
        print(f"[+] captured {len(captured)} bytes -> captured_script.lua", flush=True)
    else:
        print("[!] no script captured", flush=True)
    print(f"[*] http calls: {len(http_calls)}", flush=True)
    for c in http_calls:
        print("   ", c[0], c[1], (c[2] or "")[:100], flush=True)


if __name__ == "__main__":
    main()
