import sys

def _skip_escape(text, i):
    n = len(text)
    c = text[i + 1] if i + 1 < n else ''
    if c.isdigit():
        j = i + 1
        while j < n and j < i + 4 and text[j].isdigit():
            j += 1
        return j
    if c == 'x':
        j = i + 2
        while j < n and j < i + 4 and (text[j] in '0123456789abcdefABCDEF'):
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
                            prev_is_word = len(out) > 0 and out[-1] and (out[-1][-1].isalnum() or out[-1][-1] == '_')
                            out.append(' end;' if prev_is_word else 'end;')
                        else:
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
    print('len:', len(src), '->', len(fixed))
    from run_loader import expand_compound_assignments
    from lupa.lua54 import LuaRuntime as luaruntime
    sdk = expand_compound_assignments(fixed)
    lua = luaruntime()
    g = lua.globals()
    g._s = sdk
    lua.execute('\n        local f, err = load(_s, "chunk", "t")\n        print("compile:", type(f), tostring(err))\n    ')
