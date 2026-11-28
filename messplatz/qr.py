"""Kleiner QR-Code-Erzeuger (Byte-Modus, Fehlerkorrektur M, Version 1–10) – nur Standardbibliothek.

Reicht für Adressen bis ca. 210 Zeichen, z. B. die Kopplungsadresse für das Handy.
Ergebnis als SVG: ``svg("http://…")``.
"""

from __future__ import annotations

# Version: (Fehlerkorrektur-Bytes je Block, [(Anzahl Blöcke, Datenbytes je Block), …]) für Stufe M
_M = {1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
      6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
      10: (26, [(4, 43), (1, 44)])}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42],
          9: [6, 26, 46], 10: [6, 28, 50]}
_REMAINDER = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}

# Galois-Feld GF(256) für Reed-Solomon
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gmul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs(data: list[int], n_ec: int) -> list[int]:
    gen = [1]
    for i in range(n_ec):
        gen = [a ^ b for a, b in zip(gen + [0], [0] + [_gmul(c, _EXP[i]) for c in gen])]
    msg = list(data) + [0] * n_ec
    for i in range(len(data)):
        coef = msg[i]
        if coef:
            for j in range(1, len(gen)):
                msg[i + j] ^= _gmul(gen[j], coef)
    return msg[len(data):]


def _bch(value: int, poly: int, bits: int) -> int:
    v = value << bits
    plen = poly.bit_length()
    while v.bit_length() >= plen:
        v ^= poly << (v.bit_length() - plen)
    return (value << bits) | v


def matrix(text: str) -> list[list[bool]]:
    data = text.encode("utf-8")
    for ver in range(1, 11):
        ec, groups = _M[ver]
        cap = sum(n * k for n, k in groups)
        if 4 + (8 if ver < 10 else 16) + 8 * len(data) <= cap * 8:
            break
    else:
        raise ValueError("Text zu lang für den QR-Code")
    # Bitstrom: Modus Byte, Länge, Daten, Abschluss, Füllbytes
    bits: list[int] = []

    def put(v: int, n: int) -> None:
        bits.extend((v >> (n - 1 - i)) & 1 for i in range(n))
    put(0b0100, 4)
    put(len(data), 8 if ver < 10 else 16)
    for b in data:
        put(b, 8)
    put(0, min(4, cap * 8 - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = [0xEC, 0x11]
    while len(words) < cap:
        words.append(pad[(len(words) - len(bits) // 8) % 2])
    # Blöcke, Fehlerkorrektur, verschränken
    blocks, pos = [], 0
    for n, k in groups:
        for _ in range(n):
            blocks.append(words[pos:pos + k])
            pos += k
    ecs = [_rs(b, ec) for b in blocks]
    final = [b[i] for i in range(max(len(b) for b in blocks)) for b in blocks if i < len(b)]
    final += [e[i] for i in range(ec) for e in ecs]
    stream = [(w >> (7 - i)) & 1 for w in final for i in range(8)] + [0] * _REMAINDER[ver]

    size = 17 + 4 * ver
    m: list[list[bool]] = [[False] * size for _ in range(size)]
    fixed = [[False] * size for _ in range(size)]

    def setf(r: int, c: int, v: bool) -> None:
        m[r][c] = v
        fixed[r][c] = True

    for r0, c0 in ((0, 0), (0, size - 7), (size - 7, 0)):           # Suchmuster mit Rand
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = r0 + r, c0 + c
                if 0 <= rr < size and 0 <= cc < size:
                    on = 0 <= r <= 6 and 0 <= c <= 6 and (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4))
                    setf(rr, cc, on)
    for i in range(8, size - 8):                                       # Taktlinien
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    al = _ALIGN[ver]
    last = len(al) - 1
    for i, r in enumerate(al):                                         # Ausrichtungsmuster (nicht an den Ecken)
        for j, c in enumerate(al):
            if (i, j) in ((0, 0), (0, last), (last, 0)):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    setf(r + dr, c + dc, max(abs(dr), abs(dc)) != 1)
    setf(size - 8, 8, True)                                            # immer dunkles Modul
    for i in range(9):                                                 # Platz für Formatinfo reservieren
        if not fixed[8][i]:
            setf(8, i, False)
        if not fixed[i][8]:
            setf(i, 8, False)
    for i in range(8):
        setf(8, size - 1 - i, False)
        if i < 7:
            setf(size - 1 - i, 8, False)
    if ver >= 7:                                                       # Versionsinfo
        vi = _bch(ver, 0x1F25, 12)
        for i in range(18):
            bit = bool((vi >> i) & 1)
            setf(i // 3, size - 11 + i % 3, bit)
            setf(size - 11 + i % 3, i // 3, bit)
    # Daten im Zickzack einsetzen
    idx = 0
    col = size - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        for k in range(size):
            r = size - 1 - k if up else k
            for c in (col, col - 1):
                if not fixed[r][c]:
                    m[r][c] = bool(stream[idx]) if idx < len(stream) else False
                    idx += 1
        up = not up
        col -= 2

    masks = [lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0,
             lambda r, c: (r + c) % 3 == 0, lambda r, c: (r // 2 + c // 3) % 2 == 0,
             lambda r, c: (r * c) % 2 + (r * c) % 3 == 0, lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
             lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0]

    def apply(mask: int) -> list[list[bool]]:
        out = [row[:] for row in m]
        f = masks[mask]
        for r in range(size):
            for c in range(size):
                if not fixed[r][c] and f(r, c):
                    out[r][c] = not out[r][c]
        fmt = _bch((0b00 << 3) | mask, 0x537, 10) ^ 0x5412          # Stufe M = 00
        fb = [(fmt >> i) & 1 for i in range(15)]
        for i in range(15):
            b = bool(fb[i])
            # um das Suchmuster oben links
            if i < 6:
                out[i][8] = b
            elif i < 8:
                out[i + 1][8] = b
            else:
                out[8][14 - i if i > 8 else 7] = b
            # oben rechts und unten links
            if i < 8:
                out[8][size - 1 - i] = b
            else:
                out[size - 15 + i][8] = b
        return out

    def penalty(g: list[list[bool]]) -> int:
        p = 0
        for line in g + [list(col) for col in zip(*g)]:
            run, prev = 0, None
            for v in line:
                run = run + 1 if v == prev else 1
                prev = v
                if run == 5:
                    p += 3
                elif run > 5:
                    p += 1
        for r in range(size - 1):
            for c in range(size - 1):
                if g[r][c] == g[r + 1][c] == g[r][c + 1] == g[r + 1][c + 1]:
                    p += 3
        dark = sum(map(sum, g))
        p += abs(dark * 100 // (size * size) - 50) // 5 * 10
        return p

    return min((apply(k) for k in range(8)), key=penalty)


def svg(text: str, scale: int = 6, border: int = 4) -> str:
    g = matrix(text)
    n = len(g) + 2 * border
    path = "".join(f"M{c + border},{r + border}h1v1h-1z" for r, row in enumerate(g) for c, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n * scale}" height="{n * scale}" '
            f'shape-rendering="crispEdges"><rect width="{n}" height="{n}" fill="#fff"/><path d="{path}" fill="#000"/></svg>')
