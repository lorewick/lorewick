"""Lorewick — QR code encoder, pure Python stdlib (no dependencies).

The app shows exactly one QR code: a short LAN URL carrying the access
token (``http://192.168.x.x:8766/?k=…``, typically ~45 characters). That
fits versions 1–5 of ISO/IEC 18004 at error-correction level M — up to 84
bytes in byte mode — so this module implements precisely that slice of the
spec:

  text → mode + count + data bits → terminator + pad codewords
       → Reed–Solomon ECC per block (GF(256), primitive poly 0x11D)
       → interleave → zigzag placement (function modules skipped)
       → try all 8 masks, keep the lowest penalty (the format area is left
         light during the evaluation pass, exactly like a mask chooser does)
       → draw the format information (BCH 15,5, XOR 0x5412).

The test suite cross-checks every produced matrix against the `qrcode`
package when it happens to be installed; the encoder itself never imports it.
"""

# --------------------------------------------------------------- GF(256)
# Arithmetic in GF(256) with the QR primitive polynomial 0x11D
# (x^8 + x^4 + x^3 + x^2 + 1). Tables are built once at import.

_EXP = [0] * 512  # anti-logarithms: _EXP[i] = 2^i (doubled for fast sums)
_LOG = [0] * 256  # logarithms: _LOG[x] = i such that 2^i = x


def _init_gf():
    x = 1
    for i in range(255):
        _EXP[i] = x
        _LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _EXP[i] = _EXP[i - 255]


_init_gf()


def _mul(a, b):
    """Multiply two GF(256) elements."""
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(n):
    """Generator polynomial for n ECC codewords, highest term first:
    the product of (x − α^i) for i = 0..n−1."""
    g = [1]
    for i in range(n):
        ng = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            ng[j] ^= c  # × x
            ng[j + 1] ^= _mul(c, _EXP[i])  # × α^i
        g = ng
    return g


def _rs_remainder(data, gen):
    """Remainder of data·x^n divided by gen (polynomial arithmetic mod 2);
    n = len(gen) − 1 ECC codewords."""
    n = len(gen) - 1
    rem = [0] * n
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        for j in range(n):
            rem[j] ^= _mul(gen[j + 1], factor)
    return rem


# ------------------------------------------------------- version tables
# Error-correction level M, versions 1–5: (total codewords, ECC codewords
# per block, number of blocks). Data codewords = total − ECC·blocks; the
# byte-mode capacity is floor((data·8 − 12)/8): 14, 26, 42, 62, 84 bytes.
# Every supported version splits into equal-sized blocks, which keeps the
# interleaving trivial (no short-block case).

_LEVEL_M = {
    1: (26, 10, 1),
    2: (44, 16, 1),
    3: (70, 26, 1),
    4: (100, 18, 2),
    5: (134, 24, 2),
}

# Alignment-pattern centre coordinates (spec Table E.1). A pattern whose
# centre lands inside one of the three finder+separator areas is omitted —
# the placement loop below applies exactly that rule.
_ALIGN_CENTERS = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
}

MAX_BYTES = 84  # byte-mode capacity of the largest supported version


def byte_capacity(version):
    """Byte-mode character capacity of a version at level M."""
    total, ec, blocks = _LEVEL_M[version]
    return ((total - ec * blocks) * 8 - 12) // 8


def pick_version(data_len):
    """Smallest version (1–5) whose byte-mode capacity fits the payload;
    raises ValueError when it is too long."""
    for v in range(1, 6):
        if byte_capacity(v) >= data_len:
            return v
    raise ValueError(f"QR payload too long: {data_len} bytes > {MAX_BYTES}")


# ------------------------------------------------------ codeword pipeline


def _encode_codewords(payload, version):
    """Byte-mode encode the payload; return the interleaved codeword stream
    (data blocks followed by their Reed–Solomon ECC, column-interleaved)."""
    total, ec_n, blocks = _LEVEL_M[version]
    data_cap = total - ec_n * blocks
    bits = []

    def push(value, width):
        for k in range(width - 1, -1, -1):
            bits.append((value >> k) & 1)

    push(0b0100, 4)  # byte-mode indicator
    push(len(payload), 8)  # character count (8 bits for v1–9)
    for b in payload:
        push(b, 8)
    # terminator (up to four zero bits), then pad up to a byte boundary
    push(0, min(4, data_cap * 8 - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    # pad codewords 0xEC / 0x11 alternating until the capacity is full
    i = 0
    while len(bits) < data_cap * 8:
        push((0xEC, 0x11)[i & 1], 8)
        i += 1
    codewords = [
        int("".join(str(b) for b in bits[k * 8 : k * 8 + 8]), 2)
        for k in range(data_cap)
    ]

    # split into (equal-sized) data blocks, compute the ECC of each
    per = data_cap // blocks
    gen = _rs_generator(ec_n)
    data_blocks = [codewords[k * per : (k + 1) * per] for k in range(blocks)]
    ecc_blocks = [_rs_remainder(b, gen) for b in data_blocks]

    # column interleave: all data columns first, then all ECC columns
    out = []
    for k in range(per):
        for b in data_blocks:
            out.append(b[k])
    for k in range(ec_n):
        for b in ecc_blocks:
            out.append(b[k])
    return out


# --------------------------------------------------- function-module layout


def _function_modules(version):
    """Boolean mask: True where a function module sits (finders, separators,
    timing patterns, alignment patterns, reserved format/dark areas)."""
    size = version * 4 + 17
    fn = [[False] * size for _ in range(size)]

    def rect(r0, r1, c0, c1):
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                if 0 <= r < size and 0 <= c < size:
                    fn[r][c] = True

    # three finder patterns + their separators (8×8 reserved boxes each)
    rect(0, 7, 0, 7)  # top-left
    rect(0, 7, size - 8, size - 1)  # top-right
    rect(size - 8, size - 1, 0, 7)  # bottom-left
    # timing patterns (row 6 and column 6)
    rect(6, 6, 0, size - 1)
    rect(0, size - 1, 6, 6)
    # alignment patterns, skipping the ones that fall inside finder boxes
    for cr in _ALIGN_CENTERS[version]:
        for cc in _ALIGN_CENTERS[version]:
            if (cr, cc) in ((6, 6), (6, size - 7), (size - 7, 6)):
                continue
            rect(cr - 2, cr + 2, cc - 2, cc + 2)
    # dark module always sits at (size−8, 8); the format strips around it
    # are covered by the finder/separator boxes above except one cell here
    fn[size - 8][8] = True
    return fn, size


def _place_data(fn, size, codewords, flip):
    """Yield (row, col, dark) for every data module in zigzag order, with
    the mask already applied. Mirrors the reference walk exactly: two-column
    strips from the bottom-right corner, the direction alternating at every
    strip boundary (stateful — the parity trick breaks after the skipped
    timing column), column 6 never used, trailing remainder modules light
    before masking."""
    total_bits = len(codewords) * 8
    row = size - 1
    inc = -1  # first strip (rightmost) runs upward
    bit = 0
    col = size - 1
    while col > 0:
        # column 6 (the timing column) is never used: when the strip would
        # start there, shift it left — but the loop counter itself keeps
        # stepping by two, exactly like the reference range() walk
        start = col - 1 if col <= 6 else col
        while True:
            for c in (start, start - 1):
                if not fn[row][c]:
                    dark = False
                    if bit < total_bits:
                        dark = ((codewords[bit >> 3] >> (7 - (bit & 7))) & 1) == 1
                        bit += 1
                    if flip(row, c):
                        dark = not dark
                    yield row, c, dark
            row += inc
            if row < 0 or row >= size:
                row -= inc
                inc = -inc
                break
        col -= 2


# ----------------------------------------------------------- data masking


def _mask_fn(pattern):
    """The eight mask predicates, (row, col) → flip bit."""
    if pattern == 0:
        return lambda r, c: (r + c) % 2 == 0
    if pattern == 1:
        return lambda r, c: r % 2 == 0
    if pattern == 2:
        return lambda r, c: c % 3 == 0
    if pattern == 3:
        return lambda r, c: (r + c) % 3 == 0
    if pattern == 4:
        return lambda r, c: (r // 2 + c // 3) % 2 == 0
    if pattern == 5:
        return lambda r, c: (r * c) % 2 + (r * c) % 3 == 0
    if pattern == 6:
        return lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0
    return lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0


# ------------------------------------------------ function module drawing


def _draw_functions(size, version):
    """Draw every function module. Returns (values, fn): values[r][c] is
    True/False for function cells and None for data cells; fn marks the same
    cells. The format strips and the dark module are reserved but left light
    here — that is exactly the state the mask-evaluation pass sees; the real
    format bits are drawn afterwards on the winning mask only."""
    values = [[None] * size for _ in range(size)]
    fn = [[False] * size for _ in range(size)]

    def assign(r, c, dark):
        values[r][c] = dark
        fn[r][c] = True

    # three finder patterns with their separators (8×8 reserved boxes)
    for anchor_r, anchor_c in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = anchor_r + r, anchor_c + c
                if not (0 <= rr < size and 0 <= cc < size):
                    continue
                assign(
                    rr,
                    cc,
                    (0 <= r <= 6 and c in (0, 6))
                    or (0 <= c <= 6 and r in (0, 6))
                    or (2 <= r <= 4 and 2 <= c <= 4),
                )

    # alignment patterns; centres that land inside a finder+separator box
    # are omitted (the centre-cell check mirrors the reference exactly)
    skip = {(6, 6), (6, size - 7), (size - 7, 6)}
    for cr in _ALIGN_CENTERS[version]:
        for cc in _ALIGN_CENTERS[version]:
            if (cr, cc) in skip or values[cr][cc] is not None:
                continue
            for r in range(-2, 3):
                for c in range(-2, 3):
                    assign(
                        cr + r,
                        cc + c,
                        r in (-2, 2) or c in (-2, 2) or (r == 0 and c == 0),
                    )

    # timing patterns between the finder boxes
    for i in range(8, size - 8):
        if values[i][6] is None:
            assign(i, 6, i % 2 == 0)
        if values[6][i] is None:
            assign(6, i, i % 2 == 0)

    # format-information strips (two copies of 15 bits) + dark module:
    # reserved, light until _draw_format runs
    for r in list(range(6)) + [7, 8] + list(range(size - 7, size)):
        assign(r, 8, False)
    for c in list(range(size - 8, size)) + [7] + list(range(6)):
        assign(8, c, False)
    assign(size - 8, 8, False)
    return values, fn


# ------------------------------------------------------------------ penalty
# The four ISO 18004 penalty rules, equivalent to the reference
# implementation's lost_point (its Horspool skips are proven-equivalent
# optimisations; a plain scan gives the same totals).

_PAT_A = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)  # 10111010000
_PAT_B = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)  # 00001011101


def _lines(m):
    """Every row and every column of the matrix, as plain lists."""
    size = len(m)
    for r in range(size):
        yield m[r]
    for c in range(size):
        yield [m[r][c] for r in range(size)]


def _penalty(m):
    size = len(m)
    score = 0

    # rule 1: runs of five or more same-coloured modules (len − 2 points)
    for line in _lines(m):
        color = line[0]
        length = 1
        for cell in line[1:]:
            if cell == color:
                length += 1
            else:
                if length >= 5:
                    score += length - 2
                color = cell
                length = 1
        if length >= 5:
            score += length - 2

    # rule 2: 2×2 blocks of one colour (+3 each)
    for r in range(size - 1):
        row, nxt = m[r], m[r + 1]
        for c in range(size - 1):
            v = row[c]
            if v == row[c + 1] == nxt[c] == nxt[c + 1]:
                score += 3

    # rule 3: finder-like patterns bordered by four light modules (+40 each)
    for line in _lines(m):
        for i in range(size - 10):
            window = tuple(int(x) for x in line[i : i + 11])
            if window in (_PAT_A, _PAT_B):
                score += 40

    # rule 4: deviation of the dark share from 50% (10 points per 5%)
    dark = sum(map(sum, m))
    percent = float(dark) / (size * size)
    score += int(abs(percent * 100 - 50) / 5) * 10
    return score


# ------------------------------------------------------------- format info


def _bch15_remainder(value):
    """Remainder of value·x^10 modulo the BCH(15,5) generator 0x537."""
    g15 = 0b10100110111
    d = value << 10
    while d.bit_length() >= g15.bit_length():
        d ^= g15 << (d.bit_length() - g15.bit_length())
    return d


def _draw_format(m, size, mask):
    """Write the 15 format bits for error-correction level M (EC indicator
    00, so the five data bits are just the mask id) plus the dark module."""
    bits = ((mask << 10) | _bch15_remainder(mask)) ^ 0x5412

    def bit(i):
        return ((bits >> i) & 1) == 1

    # copy 1: vertical strip beside the top-left finder, then horizontal
    for i in range(15):
        if i < 6:
            m[i][8] = bit(i)
        elif i < 8:
            m[i + 1][8] = bit(i)
        else:
            m[size - 15 + i][8] = bit(i)
    for i in range(15):
        if i < 8:
            m[8][size - 1 - i] = bit(i)
        elif i == 8:
            m[8][7] = bit(i)
        else:
            m[8][14 - i] = bit(i)
    # copy 2 finishes the strips; the dark module is always on
    m[size - 8][8] = True


# ------------------------------------------------------------ public API


def matrix(text, version=None):
    """Encode text (UTF-8 bytes, byte mode, level M) into a square matrix of
    booleans (True = dark). `version` may be forced to 1–5 for tests."""
    payload = text.encode("utf-8")
    if version is None:
        version = pick_version(len(payload))
    if version not in _LEVEL_M:
        raise ValueError(f"unsupported QR version: {version}")
    codewords = _encode_codewords(payload, version)
    size = version * 4 + 17
    values, fn = _draw_functions(size, version)

    best = None
    best_score = None
    best_mask = 0
    for mask in range(8):
        flip = _mask_fn(mask)
        m = [row[:] for row in values]
        for r, c, dark in _place_data(fn, size, codewords, flip):
            m[r][c] = dark
        for r in range(size):  # safety net: no holes
            for c in range(size):
                if m[r][c] is None:
                    m[r][c] = False
        score = _penalty(m)
        if best_score is None or score < best_score:
            best_score = score
            best = m
            best_mask = mask

    _draw_format(best, size, best_mask)
    return best


def svg(text, scale=8, border=4):
    """Render the QR code for `text` as a standalone SVG string: white
    background, run-length-encoded dark modules, quiet-zone border."""
    m = matrix(text)
    size = len(m)
    dim = (size + 2 * border) * scale
    runs = []
    for r in range(size):
        c = 0
        row = m[r]
        while c < size:
            if row[c]:
                c0 = c
                while c < size and row[c]:
                    c += 1
                x = (border + c0) * scale
                y = (border + r) * scale
                w = (c - c0) * scale
                runs.append(f"M{x} {y}h{w}v{scale}h{-w}z")
            else:
                c += 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{dim}" height="{dim}" '
        f'viewBox="0 0 {dim} {dim}" shape-rendering="crispEdges">'
        f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>'
        f'<path d="{"".join(runs)}" fill="#000000"/>'
        f"</svg>"
    )
