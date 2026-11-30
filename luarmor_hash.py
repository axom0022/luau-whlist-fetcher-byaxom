m32 = 4294967295

def _c(d):
    return d & m32

def _e(f, g):
    return f ^ g

def _l(d, m):
    return _c(d << m)

def _n(d, m):
    return _c(d >> m)

def luarmor_hash(o: str) -> str:
    p = [1524013928, 62333482, 755453430, 3411017517]
    q = [451, 41992, 38477, 17184]
    r = len(o)
    s = 1
    while s <= r:
        t = 0
        for u in range(4):
            v = s - 1 + u
            if v < r:
                w = o.encode('latin-1')[v]
                t += w << 8 * u
        t = _c(t)
        for x in range(4):
            y = _e(p[x], t)
            z = p[(x + 1) % 4]
            y = _e(y, z)
            y = _c(_l(y, 5) + _n(y, 2) + q[x])
            a = x * 5 % 32
            b = _n(t, a)
            y = _e(y, b)
            y = _c(y)
            c = p[(x + 2) % 4]
            y = _c(y + c)
            p[x] = _c(y)
        s += 4
    for x in range(4):
        y = p[x]
        d = p[(x + 1) % 4]
        e = p[(x + 3) % 4]
        y = _c(y + d)
        y = _e(y, e)
        a = (x + 1) * 7 % 32
        y = _c(_l(y, a) + _n(y, 32 - a))
        p[x] = y
    return ''.join(('%08X' % p[x] for x in range(4)))

def sign(key: str, script_id: str, clienttime) -> str:
    msg = f'{key}_cfver1.0_{script_id}_time_{clienttime}'
    return luarmor_hash(msg)
if __name__ == '__main__':
    h = luarmor_hash('test_cfver1.0_abc_time_123')
    print('hash:', h, len(h))
    print('sign:', sign('BAfjuLxndwTvMBNiCyqMsXMaTcOqXpcr', 'abc', 1739703913))
