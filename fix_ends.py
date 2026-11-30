"""Fix obfuscator's omitted `end` keywords.

The superflow obfuscator sometimes writes `;else` / `;elseif` where standard
Lua needs `end else` / `end elseif` (the `end` closing the current block is
omitted, the `;` acts as separator). When `end` is already present
(`end;else`), we leave it alone.
"""
import sys


def _skip_escape(text, i):
    """Return the index after a Lua escape sequence starting at text[i] (which is '\\').
    Handles \\ddd (1-3 decimal digits), \\xhh (2 hex), \\z (skip whitespace),
    and simple \\c escapes."""
    n = len(text)
    c = text[i + 1] if i + 1 < n else ''
    if c.isdigit():
        j = i + 1
        while j < n and j < i + 4 and text[j].isdigit():
            j += 1
        return j
    if c == 'x':
        j = i + 2
        while j < n and j < i + 4 and text[j] in '0123456789abcdefABCDEF':
            j += 1
        return j
    if c == 'z':
        j = i + 2
        while j < n and text[j] in ' \t\n\r':
            j += 1
        return j
    return i + 2


def fix_omitted_ends(text: str) -> str:
    out = []
    i = 0
    n = len(text)
    in_str = None
    while i < n:
        c = text[i]
        if in_str:
            if c == '\\':
                # Append the full escape sequence (backslash + escaped char)
                j = _skip_escape(text, i)
                out.append(text[i:j])
                i = j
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
        if c == ';':
            j = i + 1
            while j < n and text[j] in ' \t':
                j += 1
            # Check if 'end' immediately precedes the ';' (the obfuscator
            # attaches 'end' to the preceding token, e.g. 'Kend;else').
            # Look back up to 3 chars (skipping whitespace) for 'end'.
            k = i - 1
            while k >= 0 and text[k] in ' \t':
                k -= 1
            preceded_by_end = k >= 2 and text[k - 2:k + 1] == 'end'
            for kw in ('elseif', 'else'):
                if text.startswith(kw, j):
                    cb = j == 0 or not (text[j - 1].isalnum() or text[j - 1] == '_')
                    ca = j + len(kw) >= n or not (text[j + len(kw)].isalnum() or text[j + len(kw)] == '_')
                    if cb and ca:
                        if not preceded_by_end:
                            # Insert 'end' before the ';'. If the preceding
                            # char is a word char, add a space to avoid
                            # gluing 'end' onto it (e.g. 'K;else' -> 'K end;else').
                            prev_is_word = (len(out) > 0 and out[-1] and
                                            (out[-1][-1].isalnum() or out[-1][-1] == '_'))
                            out.append(' end;' if prev_is_word else 'end;')
                        else:
                            # 'end' is present but may be glued to a word char
                            # (e.g. 'Kend;else' -> need 'K end;else').
                            # The 'end' is already in out; replace it with
                            # ' end' if preceded by a word char.
                            if k >= 3 and (text[k - 3].isalnum() or text[k - 3] == '_'):
                                out[-3:] = [' ', 'e', 'n', 'd']
                            out.append(';')
                        out.append(kw)
                        i = j + len(kw)
                        break
            else:
                out.append(c)
                i += 1
            continue
        out.append(c)
        i += 1
    return ''.join(out)


if __name__ == '__main__':
    src = open('/home/user/luarmor_sdk.lua').read()
    fixed = fix_omitted_ends(src)
    print("len:", len(src), "->", len(fixed))
    # quick compile check
    from run_loader import expand_compound_assignments
    from lupa.lua54 import LuaRuntime
    sdk = expand_compound_assignments(fixed)
    lua = LuaRuntime()
    g = lua.globals()
    g._S = sdk
    lua.execute('''
        local f, err = load(_S, "chunk", "t")
        print("compile:", type(f), tostring(err))
    ''')
