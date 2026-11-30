"""Port of the custom 32-bit hash `a(o)` from Luarmor's public
key-check library (sdkapi-public.luarmor.net/library.lua).

The library signs requests with a header `catcat128` = a(key .. "_cfver1.0_"
.. script_id .. "_time_" .. clienttime), formatted as 4 x %08X hex words.
"""

M32 = 0xFFFFFFFF  # 2^32 - 1


def _c(d):
    return d & M32


def _e(f, g):
    """XOR of two 32-bit ints (bit-by-bit, as the Lua loop does)."""
    return f ^ g


def _l(d, m):
    """c(d * 2^m)  ==  (d << m) mod 2^32"""
    return _c(d << m)


def _n(d, m):
    """floor(d / 2^m) mod 2^32  ==  (d >> m) mod 2^32"""
    return _c(d >> m)


def luarmor_hash(o: str) -> str:
    """Port of Lua `a(o)`. Returns 32-char uppercase hex string."""
    p = [0x5AD69B68, 0x03B7222A, 0x2D074DF6, 0xCB4FFF2D]
    q = [0x01C3, 0xA408, 0x964D, 0x4320]
    r = len(o)
    s = 1
    # Lua is 1-based; Python list p/q are 0-based with p[0]=Lua p[1].
    while s <= r:
        t = 0
        for u in range(4):
            v = s - 1 + u
            if v < r:
                w = o.encode("latin-1")[v]  # o:byte(v+1)
                t += w << (8 * u)
        t = _c(t)
        for x in range(4):          # Lua x = 1..4 -> Python 0..3
            y = _e(p[x], t)
            z = p[(x + 1) % 4]       # Lua p[x%4+1]
            y = _e(y, z)
            y = _c(_l(y, 5) + _n(y, 2) + q[x])
            A = (x * 5) % 32         # Lua (x-1)*5%32 with x=py+1
            B = _n(t, A)
            y = _e(y, B)
            y = _c(y)
            C = p[(x + 2) % 4]       # Lua p[(x+1)%4+1]
            y = _c(y + C)
            p[x] = _c(y)
        s += 4
    for x in range(4):
        y = p[x]
        D = p[(x + 1) % 4]           # Lua p[x%4+1]
        E = p[(x + 3) % 4]           # Lua p[(x+2)%4+1]
        y = _c(y + D)
        y = _e(y, E)
        A = ((x + 1) * 7) % 32       # Lua x*7%32 with x=py+1
        y = _c(_l(y, A) + _n(y, 32 - A))
        p[x] = y
    return "".join("%08X" % p[x] for x in range(4))


def sign(key: str, script_id: str, clienttime) -> str:
    """catcat128 header value for a check_key request."""
    msg = f"{key}_cfver1.0_{script_id}_time_{clienttime}"
    return luarmor_hash(msg)


if __name__ == "__main__":
    # sanity: deterministic
    h = luarmor_hash("test_cfver1.0_abc_time_123")
    print("hash:", h, len(h))
    print("sign:", sign("BAfjuLxndwTvMBNiCyqMsXMaTcOqXpcr", "abc", 1739703913))
