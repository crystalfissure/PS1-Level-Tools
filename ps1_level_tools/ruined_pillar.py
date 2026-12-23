# SPDX-License-Identifier: GPL-3.0-or-later
"""Ruined Pillar (Add Setpiece > Ruined Pillar, Find & Create tool:ruined_pillar): a column with a chipped, broken
top and, if asked, drums (and its capital) lying on their sides nearby. Seeded, so each one differs.

Built as a mesh in Python, like the Stone Cluster, not as a Live Revolve Profile: a revolve is the same all the way
round, and a broken top is not. The settings stay in the Redo panel (F9) and Adjust Settings rebuilds it.

Everything is in tiles and stays clean for Check Level Mesh, whatever the seed:

* the column is rings of 6 to 12 sides (twice that with Fluting), one band of quads between each ring and the next,
  no ring closer than a tenth of a tile to the one below it and no bottom cap: its foot is one flat loop at height 0,
  so Join Into Ground re-cuts the floor round it;
* the break is a column of points above each corner of the shaft, from a level ring up to that corner's own height
  (a tilted snap plus Jaggedness), cut into the same number of rows at every corner, so the rows meet without
  T-junctions and the sides stay flat; the top over it is quads and triangles from that jagged ring to an inner ring
  and a centre point, a height field over the circle, so no face hides or crosses another;
* a fallen drum is the shaft's own ring lying on one flat side, the faces on the ground left out: its foot is the
  flat loop round where it lies, a whole end quads (or a fan), a broken one a jagged fan; fallen pieces
  are kept half a tile apart from each other and from the column (a Scatter Radius too small is opened up).
"""
import math
import random

COURSE = 1.0                # the shaft's rows are at most a tile high, as the other pieces' courses are
FLUTE = 0.1                 # a flute's floor: this share inside the chord between two corners
APART = 0.5                 # the least gap between fallen pieces, and between them and the column
STEEP = 3.0                 # the steepest a break runs from one corner to the next (rise over width)
BASE_OUT = 0.3              # the plinth reaches this far past the shaft
BASE_H, STEP_H, TORUS_H = 0.3, 0.45, 0.6
FLARE_H, ABACUS_H, CAPITAL_OUT = 0.25, 0.3, 1.45

SIDES = (6, 12)


def ring_radii(m, n, R, fluted):
    """The radius of each of a ring's m points: R all round, or (fluted, m = 2n) R at the corners and a flute floor
    between them, inside the chord."""
    if m == n or not fluted:
        return [R] * m
    groove = R * math.cos(math.pi / n) * (1.0 - FLUTE)
    return [R if j % 2 == 0 else groove for j in range(m)]


def _shape(m, phase, jag, rnd):
    """A 0..1 value at each of m points round a ring: a tilted break (a cosine round the ring, its high side at a
    random angle) mixed with Jaggedness of noise, stretched so the lowest point is 0 and the highest 1."""
    phi = rnd.random() * math.tau
    s = [(1.0 - jag) * (0.5 + 0.5 * math.cos(phase + math.tau * j / m - phi)) + jag * rnd.random() for j in range(m)]
    lo, hi = min(s), max(s)
    return [(v - lo) / (hi - lo) if hi - lo > 1e-9 else 0.0 for v in s]


def _nonplanar(g, ids, tol):
    """Whether a quad's fourth corner is more than `tol` off the plane of the other three."""
    a, b, c, d = (g.verts[i] for i in ids)
    u = [b[k] - a[k] for k in range(3)]
    v = [c[k] - a[k] for k in range(3)]
    n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    ln = math.sqrt(sum(x * x for x in n))
    if ln < 1e-12:
        return True
    return abs(sum(n[k] * (d[k] - a[k]) for k in range(3)) / ln) > tol


def _quad(g, ids, part, tol=0.02):
    """A quad, or two triangles when it is not flat (a broken top's corners are at uneven heights)."""
    if _nonplanar(g, ids, tol):
        a, b, c, d = ids
        g.face((a, b, c), part)
        g.face((a, c, d), part)
    else:
        g.face(ids, part)


def column_heights(height, brk, base, capital):
    """(height, shaft foot, bottom of the part that breaks, highest and lowest corner of the break, the level ring
    under it, rows from that ring up to the break) in tiles. The height is raised to the least the column needs (a
    base and a capital take room). The lowest corner stands at least a tenth of a tile a row above the level ring,
    so no row of the break is thinner than that."""
    zs0 = TORUS_H if base else 0.0
    height = max(height, zs0 + (FLARE_H + ABACUS_H + 0.4 if capital == 'TOP' else 0.7))
    if capital == 'TOP':
        # the column stands whole: the break only chips its capital's top block
        bottom = height - ABACUS_H
        hi = height
        lo = hi - (0.06 + 0.16 * brk)
    else:
        bottom = zs0 + 0.3
        avail = height - bottom
        hi = height - 0.3 * brk * avail
        lo = min(max(hi - (0.12 + 0.6 * brk * avail), bottom + 0.1), hi - 0.06)
    rows = max(1, math.ceil((hi - lo + 0.1) / COURSE - 1e-6))
    floor = lo - 0.1 * rows
    if floor - bottom < 0.08:
        floor = bottom
        for _ in range(2):
            rows = max(1, math.ceil((hi - floor) / COURSE - 1e-6))
            lo = min(max(lo, bottom + 0.1 * rows), hi)
    return height, zs0, bottom, hi, lo, floor, rows


def column(g, sides, radius, height, brk, jag, rnd, fluting=False, base=True, capital='FALLEN'):
    """The standing column in G `g` (tiles, its foot at 0 round the origin). Returns its outer radius at the foot and
    its height."""
    n = sides
    m = 2 * n if fluting else n
    phase = math.pi / n
    ang = [phase + math.tau * j / m for j in range(m)]
    height, zs0, bottom, hi, lo, floor, rows = column_heights(height, brk, base, capital)
    r, rc = radius, radius * CAPITAL_OUT

    def plain(R):
        return [R] * m

    def flut(R):
        return ring_radii(m, n, R, fluting)

    def ring(radii, z):
        return g.ring([(radii[j] * math.cos(ang[j]), radii[j] * math.sin(ang[j]), z) for j in range(m)])

    anchors = []                                    # (radii, height, part of the band up to it)
    if base:
        rb = r + BASE_OUT
        anchors += [(plain(rb), 0.0, None), (plain(rb), BASE_H, 'ruin_plinth'), (plain(r * 1.1), STEP_H, 'ruin_step'),
                    (flut(r), TORUS_H, 'ruin_torus')]
    else:
        anchors.append((flut(r), 0.0, None))
    if capital == 'TOP':
        zs1 = height - FLARE_H - ABACUS_H
        anchors += [(flut(r), zs1, 'ruin_shaft'), (plain(rc), bottom, 'ruin_capital')]
        if floor > bottom + 1e-9:
            anchors.append((plain(rc), floor, 'ruin_abacus'))
        band_r, band_part = plain(rc), 'ruin_abacus'
    else:
        anchors.append((flut(r), floor, 'ruin_shaft'))
        band_r, band_part = flut(r), 'ruin_shaft'
    rings = [ring(anchors[0][0], anchors[0][1])]
    for (ra, za, _), (rb_, zb, part) in zip(anchors, anchors[1:]):
        courses = max(1, math.ceil((zb - za) / COURSE - 1e-6))
        for k in range(1, courses + 1):
            f = k / courses
            nxt = ring([a + (b - a) * f for a, b in zip(ra, rb_)], za + (zb - za) * f)
            g.band(rings[-1], nxt, lambda i, part=part: part)
            rings.append(nxt)

    # the break: each corner's column of points from the level ring up to its own height, the same rows at each
    s = _shape(m, phase, jag, rnd)
    if fluting:                                     # a flute floor breaks with the corners either side of it
        s = [s[j] if j % 2 == 0 else 0.5 * s[j] + 0.25 * (s[j - 1] + s[(j + 1) % m]) for j in range(m)]
    top = [hi - (hi - lo) * v for v in s]
    # no corner more than STEEP times the width of the side between them above its neighbour: a corner left low
    # beside a high one would stand closer than Check Level Mesh allows to the steep row edge running up to it
    run = [math.dist((band_r[j] * math.cos(ang[j]), band_r[j] * math.sin(ang[j])),
                     (band_r[(j + 1) % m] * math.cos(ang[(j + 1) % m]), band_r[(j + 1) % m] * math.sin(ang[(j + 1) % m])))
           for j in range(m)]
    for _ in range(3):
        for j in range(m):
            top[(j + 1) % m] = min(top[(j + 1) % m], top[j] + STEEP * run[j])
        for j in reversed(range(m)):
            top[j] = min(top[j], top[(j + 1) % m] + STEEP * run[j])
    chip =[1.0 - 0.15 * jag * rnd.random() for _ in range(m)]
    prev = rings[-1]
    for k in range(1, rows + 1):
        f = k / rows
        pts = []
        for j in range(m):
            R = band_r[j] * (chip[j] if k == rows else 1.0)
            pts.append((R * math.cos(ang[j]), R * math.sin(ang[j]), floor + (top[j] - floor) * f))
        nxt = g.ring(pts)
        g.band(prev, nxt, lambda i: band_part)
        prev = nxt
    jagged = prev

    # the broken top: the jagged ring, an inner ring under the corners, a centre point
    step = m // n
    r_in = 0.45 * min(band_r)
    spread = hi - lo
    inner_h = []
    for q in range(n):
        j = q * step
        near = (top[j - 1] + top[j] + top[(j + 1) % m]) / 3.0
        inner_h.append(max(floor + 0.03, near - jag * 0.3 * spread * rnd.random() - 0.02))
    inner = g.ring([(r_in * math.cos(ang[q * step]), r_in * math.sin(ang[q * step]), inner_h[q]) for q in range(n)])
    hc = sum(inner_h) / n + (rnd.random() - 0.5) * 0.2 * spread * jag
    g.verts.append((0.0, 0.0, max(floor + 0.03, hc)))
    centre = len(g.verts) - 1
    for q in range(n):
        q1 = (q + 1) % n
        j0, j1 = q * step, (q * step + step) % m
        if step == 2:
            g.face((jagged[j0], jagged[j0 + 1], inner[q]), 'ruin_break')
            _quad(g, (jagged[j0 + 1], jagged[j1], inner[q1], inner[q]), 'ruin_break')
        else:
            _quad(g, (jagged[j0], jagged[j1], inner[q1], inner[q]), 'ruin_break')
        g.face((inner[q], inner[q1], centre), 'ruin_break')
    return max(r + BASE_OUT if base else r, rc if capital == 'TOP' else 0.0), height


def lying(G, sections, sides, fluting, rnd, jag, broken_low=0.0, broken_high=0.0):
    """A piece of the column lying on its side along X, centred on the origin, on one flat side at height 0, the
    faces on the ground left out. `sections` are (outer radius, fluted, position along X, part of the band up to it),
    in order along X. A broken end (`broken_low`, `broken_high`: how deep the break bites, in tiles) is a jagged fan,
    a whole end a flat one. Returns (G, half length, outer radius)."""
    g = G()
    n = sides
    m = 2 * n if fluting else n
    R_max = max(sec[0] for sec in sections)
    h = R_max * math.cos(math.pi / n)               # the axis: one flat side (two faces, fluted) on the ground
    ang = [-math.pi / 2 - math.pi / n + math.tau * j / m for j in range(m)]

    def radii(R, fl):
        rr = ring_radii(m, n, R, fl and fluting)
        if m == 2 * n and abs(R - R_max) < 1e-9:
            rr[1] = R * math.cos(math.pi / n)       # the point between the two lowest corners: on the ground too
        return rr

    def ring(R, fl, u, push=None):
        rr = radii(R, fl)
        pts = []
        for j in range(m):
            z = rr[j] * math.sin(ang[j]) + h
            pts.append((u + (push[j] if push else 0.0), rr[j] * math.cos(ang[j]), 0.0 if abs(z) < 1e-9 else z))
        return g.ring(pts)

    def bite(depth):
        return [depth * v for v in _shape(m, 0.0, jag, rnd)] if depth > 0 else None

    low_push, high_push = bite(broken_low), bite(broken_high)
    rings = []
    for k, (R, fl, u, part) in enumerate(sections):
        push = low_push if k == 0 else [-d for d in high_push] if (k == len(sections) - 1 and high_push) else None
        nxt = ring(R, fl, u, push)
        if rings:
            g.band(rings[-1], nxt, lambda i, part=part: part)
        rings.append(nxt)

    def end(ring_ids, u, push, outward):
        if push:
            g.verts.append((u + outward * -(sum(push) / m + 0.3 * rnd.random() * max(push)), 0.0, h))
            c = len(g.verts) - 1
            for j in range(m):
                a, b = ring_ids[j], ring_ids[(j + 1) % m]
                g.face((a, b, c) if outward > 0 else (b, a, c), 'ruin_break')
            return
        ids = ring_ids if outward > 0 else ring_ids[::-1]
        g.cap(ids, 'QUADS' if m == n else 'FAN', 'ruin_end')

    end(rings[0], sections[0][2], low_push, -1)
    end(rings[-1], sections[-1][2], high_push, 1)
    # leave out the faces lying on the ground: the piece is open underneath, its foot the loop round them
    keep = [k for k, f in enumerate(g.faces) if not all(abs(g.verts[i][2]) < 1e-9 for i in f)]
    g.faces = [g.faces[k] for k in keep]
    g.parts = [g.parts[k] for k in keep]
    half = max(abs(sections[0][2]), abs(sections[-1][2]))
    return g, half, R_max


def drum(G, sides, radius, length, fluting, rnd, jag, broken):
    """A fallen drum of the shaft, `length` tiles long; `broken`: its far end snapped off jagged."""
    half = length / 2
    bite = (0.06 + 0.22 * jag) * length if broken else 0.0
    return lying(G, [(radius, True, -half, None), (radius, True, half, 'ruin_drum')], sides, fluting, rnd, jag,
                 broken_high=bite)


def fallen_capital(G, sides, radius, fluting, rnd, jag):
    """The capital lying on its side: a stub of the shaft broken off at one end, the flare, the top block."""
    rc = radius * CAPITAL_OUT
    stub = 0.4
    total = stub + FLARE_H + ABACUS_H
    u0 = -total / 2
    secs = [(radius, True, u0, None), (radius, True, u0 + stub, 'ruin_drum'),
            (rc, False, u0 + stub + FLARE_H, 'ruin_capital'), (rc, False, u0 + total, 'ruin_abacus')]
    return lying(G, secs, sides, fluting, rnd, jag, broken_low=0.05 + 0.2 * jag)


def scatter(pieces, foot, radius, rnd):
    """Places [(x, y, turn)] for pieces of bounding radius [rho], round a column of radius `foot`, within `radius`
    of its centre, at least APART from each other and from it. A radius too small is opened up half a tile at a time.
    Returns (places, the radius used)."""
    out = []
    used = max(radius, foot + APART + (max(pieces) if pieces else 0.0))
    for rho in pieces:
        while True:
            placed = None
            for _ in range(300):
                inner = foot + APART + rho
                if used < inner:
                    break
                a = rnd.random() * math.tau
                d = math.sqrt(inner * inner + (used * used - inner * inner) * rnd.random())
                p = (d * math.cos(a), d * math.sin(a))
                if all(math.dist(p, (x, y)) >= rho + r2 + APART for (x, y, _t), r2 in zip(out, pieces)):
                    placed = p
                    break
            if placed is not None:
                out.append((placed[0], placed[1], rnd.random() * math.tau))
                break
            used += 0.5
    return out, used


def build(G, sides=8, radius=0.55, height=3.5, brk=0.5, jag=0.5, seed=0, fluting=False, base=True,
          capital='FALLEN', drums=2, scatter_radius=3.0):
    """The ruined pillar in a G (tiles). Returns (G, notes): notes has 'height' (the column's, raised if it had to
    be), 'pieces' (fallen pieces) and 'scatter' (the scatter radius used)."""
    sides = max(SIDES[0], min(SIDES[1], int(sides)))
    radius = max(0.3, radius)
    brk = max(0.0, min(1.0, brk))
    jag = max(0.0, min(1.0, jag))
    g = G()
    foot, h = column(g, sides, radius, height, brk, jag, random.Random(f'{seed}:column'), fluting, base, capital)
    rnd = random.Random(f'{seed}:fallen')
    parts = []
    for k in range(max(0, int(drums))):
        length = rnd.uniform(0.75, 1.0)
        parts.append(drum(G, sides, radius, length, fluting, rnd, jag, broken=k == 0 or rnd.random() < 0.5))
    if capital == 'FALLEN':
        parts.append(fallen_capital(G, sides, radius, fluting, rnd, jag))
    rhos = [math.hypot(half, R) for _p, half, R in parts]
    places, used = scatter(rhos, foot, scatter_radius, rnd)
    for (piece, _half, _R), (x, y, turn) in zip(parts, places):
        g.add(piece, x, y, 0.0, turn)
    return g, dict(height=h, pieces=len(parts), scatter=used)
