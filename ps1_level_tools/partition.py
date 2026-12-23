# SPDX-License-Identifier: GPL-3.0-or-later
"""Rooms & Walls ground: one wall per drop.

Pure geometry (numpy + mathutils, no bpy), like ground.py, whose fill and welding it reuses.

Build Ground (ground.py) needs regions nested inside each other, so two areas at different
heights can only meet through a ring of lower ground. That is what made the 2.2 planner stack
ledges round every high area. This builder takes a LABEL MAP instead: a grid where every cell
says which height class it belongs to (an area, a passage, rock, a court wall, a void...). The
map becomes a planar partition:

* Boundaries between classes are traced once as CHAINS that run from junction to junction.
  Both faces on either side use the same chain points, so they share vertices exactly.
* Every chain whose two sides differ in height gets ONE coursed wall from the lower height to
  the higher. A 4-tile drop is one wall, whoever the neighbours are.
* Wall rows sit on a global lattice of the wall course; a ramp's or a rock rim's are spread evenly
  up it. Walls meeting at a junction then share their heights there (_share_junction_rows): each
  takes the others' rows within its span, so no row ends in the middle of another's edge.
* Stairs are cut into a chain (a straight notch, a flight into the lower side). Tunnels notch
  the two chains they pass through and open the wall below their ceiling.
* Faces of the same class that touch merge into one surface, filled with the ground.py quad fill.

Classes
-------
FLAT  walkable, one height.
RAMP  walkable, height runs along a line (a sloped passage).
ROCK  unwalkable mass (mid-layer mountains). Its rim is flat at `z`; the inside rises into peaks.
WATER a basin: bed at z - depth, and a water surface at z (separate object).
VOID  nothing: walls facing it drop by `drop` (0 = an open edge, e.g. the edge of the world).
"""
from collections import namedtuple
from dataclasses import dataclass, field
import math

import numpy as np
from mathutils import Vector, noise

from . import ground as G


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

@dataclass
class HClass:
    name: str
    kind: str = 'FLAT'              # FLAT, RAMP, ROCK, WATER, VOID
    z: float = 0.0                  # scene units
    role: str = 'grass'             # surface role
    wall_role: str = 'rock'
    surface: bool = True            # False: walls only (e.g. a hall's wall ring under its roof)
    peaks: float = 0.0              # ROCK: how far the inside rises above the rim (scene units)
    drop: float = 0.0               # VOID: how far walls facing it drop (0 = open edge)
    depth: float = 1.0              # WATER: bed depth
    strata: float = 0.0             # walls owned by this class push their courses in/out this much
    rim_var: float = 0.0            # ROCK: the rim rises and falls by up to this much (scene units)
    rim_scale: float = 8.0          # ROCK: ... over about this distance (scene units)
    zfn: object = None              # ROCK: a function (x, y) -> rim height, used instead of z (+ rim_var)
    ramp: tuple = None              # RAMP: (line (N,2) array, s0, s1, z0, z1) - z runs from z0 at s0 to z1 at s1
    light: float = 1.1              # surface light (Tint), 1.0 = neutral
    apex: tuple = None              # ROCK: (x, y) of a peak - the top becomes a cone from the rim up to it
    apex_h: float = 0.0             # ROCK: how far the peak rises above the rim (scene units)
    coarse: float = 1.0             # surface quad size as a multiple of the spacing (unreachable rock: 2)
    owner: object = None            # anything the caller wants back per face (e.g. an area index)
    hang: bool = True               # False: no wall hangs from this class into a VOID (Fill Gaps' base: only the outer
                                    # cliff's foot, with no surface for a wall to hang from)
    foot: object = None             # VOID: a function (x, y) -> where walls facing it stop (no deeper than `drop`): the
                                    # ground beside a gap, so a cliff into it ends there rather than far below


@dataclass
class StairReq:
    name: str
    pos: tuple                      # (x, y) near the wall to cut
    lo: int                         # class index of the lower side
    hi: int                         # class index of the upper side
    width: float
    max_rise: float
    tread: float
    across: int = 3


@dataclass
class TunnelReq:
    name: str
    path: object                    # (N, 2) polyline from inside area A to inside area B, through rock
    a: int                          # class at the start
    b: int                          # class at the end
    z: float                        # floor height (both ends must be at this height)
    width: float
    height: float
    across: int = 3


@dataclass
class Cutter:
    name: str
    loops: list
    base_z: float


class PartitionError(G.GroundError):
    pass


# ---------------------------------------------------------------------------
# Label clean-up
# ---------------------------------------------------------------------------

def _components(lab):
    """4-connected components of equal labels. Returns (comp id grid, [class of each comp]).
    Row runs joined with union-find: far fewer items than cells."""
    ny, nx = lab.shape
    starts, ends, rows, vals = [], [], [], []
    row_runs = []
    for i in range(ny):
        r = lab[i]
        cut = np.nonzero(np.diff(r))[0] + 1
        s0 = np.concatenate([[0], cut])
        e0 = np.concatenate([cut, [nx]])
        base = len(starts)
        starts += s0.tolist()
        ends += e0.tolist()
        vals += r[s0].tolist()
        rows += [i] * len(s0)
        row_runs.append((base, len(s0)))
    parent = list(range(len(starts)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for i in range(1, ny):
        pb, pn = row_runs[i - 1]
        cb, cn = row_runs[i]
        a, b = pb, cb
        while a < pb + pn and b < cb + cn:
            if starts[a] < ends[b] and starts[b] < ends[a] and vals[a] == vals[b]:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
            if ends[a] <= ends[b]:
                a += 1
            else:
                b += 1
    comp = np.empty((ny, nx), dtype=np.int32)
    ids = {}
    cls = []
    for k in range(len(starts)):
        r = find(k)
        if r not in ids:
            ids[r] = len(cls)
            cls.append(int(vals[k]))
        comp[rows[k], starts[k]:ends[k]] = ids[r]
    return comp, cls


def _fix_pinches(lab):
    """No two cells of a class may touch only at a corner (the traced outline would pinch)."""
    for _ in range(50):
        a, b = lab[:-1, :-1], lab[:-1, 1:]
        c, d = lab[1:, :-1], lab[1:, 1:]            # a b / c d  (rows go +y)
        p1 = (a == d) & (a != b) & (a != c)
        p2 = (b == c) & (b != a) & (b != d)
        if not (p1.any() or p2.any()):
            return lab
        I, J = np.nonzero(p1)
        lab[I, J + 1] = lab[I, J]                    # b takes a's class
        I, J = np.nonzero(p2 & ~p1)
        lab[I, J] = lab[I, J + 1]                    # a takes b's class
    return lab


def clean_labels(lab, min_cells, keep=()):
    """Fold specks smaller than min_cells into their most common neighbour, and fix pinches."""
    lab = lab.copy()
    for _ in range(4):
        comp, cls = _components(lab)
        sizes = np.bincount(comp.ravel(), minlength=len(cls))
        small = [c for c in range(len(cls)) if sizes[c] < min_cells and cls[c] not in keep]
        if not small:
            break
        ny, nx = lab.shape
        for c in small:
            I, J = np.nonzero(comp == c)
            nb = []
            for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ii, jj = I + di, J + dj
                ok = (ii >= 0) & (ii < ny) & (jj >= 0) & (jj < nx)
                vals = lab[ii[ok], jj[ok]]
                nb.extend(v for v in vals.tolist() if v != cls[c])
            if nb:
                lab[I, J] = max(set(nb), key=nb.count)
    return _fix_pinches(lab)


# ---------------------------------------------------------------------------
# Tracing: component loops, split into shared chains
# ---------------------------------------------------------------------------

def _trace(comp, ncomp):
    """Directed boundary loops for every component, component on the LEFT.
    Corners are ids i * (nx + 1) + j. Returns {comp: [[corner, ...], ...]}."""
    ny, nx = comp.shape
    W = nx + 1
    out = {}                                          # (comp, corner) -> [next corners]
    # horizontal edges between rows i-1 and i (corner row i), for i in 1..ny-1
    lo, hi = comp[:-1, :], comp[1:, :]
    I, J = np.nonzero(lo != hi)
    for i, j in zip((I + 1).tolist(), J.tolist()):
        a, b = int(comp[i - 1, j]), int(comp[i, j])  # a below, b above
        c0, c1 = i * W + j, i * W + j + 1
        out.setdefault((b, c0), []).append(c1)       # +x: the cell above is on the left
        out.setdefault((a, c1), []).append(c0)       # -x: the cell below is on the left
    le, ri = comp[:, :-1], comp[:, 1:]
    I, J = np.nonzero(le != ri)
    for i, j in zip(I.tolist(), (J + 1).tolist()):
        a, b = int(comp[i, j - 1]), int(comp[i, j])  # a left, b right
        c0, c1 = i * W + j, (i + 1) * W + j
        out.setdefault((a, c0), []).append(c1)       # +y: the left cell is on the left
        out.setdefault((b, c1), []).append(c0)       # -y: the right cell is on the left
    loops = {}
    used = set()
    for (c, start), nxts in out.items():
        for n0 in nxts:
            if (c, start, n0) in used:
                continue
            loop = [start]
            prev, cur = start, n0
            used.add((c, start, n0))
            guard = 0
            while cur != start or len(loop) == 0:
                loop.append(cur)
                cand = [n for n in out.get((c, cur), []) if (c, cur, n) not in used]
                if not cand:
                    break
                if len(cand) > 1:
                    # a pinch: keep turning left, round the current cell
                    din = _dir(prev, cur, W)
                    cand.sort(key=lambda n: -_turn(din, _dir(cur, n, W)))
                nxt = cand[0]
                used.add((c, cur, nxt))
                prev, cur = cur, nxt
                guard += 1
                if guard > 10_000_000:
                    raise PartitionError("Tracing ran away")
            loops.setdefault(c, []).append(loop)
    return loops


def _dir(a, b, W):
    ai, aj = divmod(a, W)
    bi, bj = divmod(b, W)
    return (bj - aj, bi - ai)


def _turn(d0, d1):
    return d0[0] * d1[1] - d0[1] * d1[0]           # >0 left


def _junctions(comp):
    """Corners where three or more components meet (or the border of the map)."""
    ny, nx = comp.shape
    P = np.pad(comp, 1, mode='constant', constant_values=-1)
    a, b, c, d = P[:-1, :-1], P[:-1, 1:], P[1:, :-1], P[1:, 1:]
    n = (1 + (b != a).astype(int) + ((c != a) & (c != b)).astype(int)
         + ((d != a) & (d != b) & (d != c)).astype(int))
    I, J = np.nonzero(n >= 3)
    return set((I * (nx + 1) + J).tolist())


@dataclass
class Chain:
    corners: list                   # canonical corner sequence
    closed: bool
    left: int                       # component on the left of the canonical direction
    right: int
    pts: list = None                # final (x, y) points, canonical direction
    z_left: list = None
    z_right: list = None
    notches: list = field(default_factory=list)   # [(kind, i0, i1, data)] chord index ranges


def _canon_open(seq):
    r = seq[::-1]
    return (tuple(seq), False) if tuple(seq) <= tuple(r) else (tuple(r), True)


def _canon_closed(seq):
    k = seq.index(min(seq))
    f = seq[k:] + seq[:k]
    r = [f[0]] + f[1:][::-1]
    return (tuple(f), False) if tuple(f) <= tuple(r) else (tuple(r), True)


def _split(loops, junc):
    """Loops -> chains. Returns (chains, comp_loops) where comp_loops[c] = [[(chain index, reversed)]]."""
    chains, index = [], {}
    comp_loops = {}
    for c, lps in loops.items():
        for lp in lps:
            ks = [i for i, v in enumerate(lp) if v in junc]
            refs = []
            if not ks:
                key, rev = _canon_closed(lp)
                refs.append((key, True, rev, lp))
            else:
                k0 = ks[0]
                rot = lp[k0:] + lp[:k0]
                ks = [i for i, v in enumerate(rot) if v in junc] + [len(rot)]
                rot = rot + [rot[0]]
                for s, e in zip(ks, ks[1:]):
                    seg = rot[s:e + 1]
                    key, rev = _canon_open(seg)
                    refs.append((key, False, rev, seg))
            out = []
            for key, closed, rev, seg in refs:
                if key not in index:
                    index[key] = len(chains)
                    chains.append(Chain(list(key), closed, c if not rev else -1, -1 if not rev else c))
                ch = chains[index[key]]
                if rev:
                    ch.right = c
                else:
                    ch.left = c
                out.append((index[key], rev))
            comp_loops.setdefault(c, []).append(out)
    return chains, comp_loops


# ---------------------------------------------------------------------------
# Chain geometry
# ---------------------------------------------------------------------------

def _dp(P, tol):
    """Douglas-Peucker on an open polyline (N, 2); keeps both ends. Returns kept indices."""
    n = len(P)
    if n < 3:
        return list(range(n))
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        A, B = P[a], P[b]
        ab = B - A
        L = math.hypot(ab[0], ab[1])
        mid = P[a + 1:b]
        if L < 1e-12:
            d = np.hypot(mid[:, 0] - A[0], mid[:, 1] - A[1])
        else:
            d = np.abs(ab[0] * (mid[:, 1] - A[1]) - ab[1] * (mid[:, 0] - A[0])) / L
        k = int(np.argmax(d))
        if d[k] > tol:
            m = a + 1 + k
            keep[m] = True
            stack += [(a, m), (m, b)]
    return list(np.nonzero(keep)[0])


def _turn_angle(a, b, c):
    u = (b[0] - a[0], b[1] - a[1])
    v = (c[0] - b[0], c[1] - b[1])
    lu, lv = math.hypot(*u), math.hypot(*v)
    if lu < 1e-12 or lv < 1e-12:
        return 0.0
    cs = max(-1.0, min(1.0, (u[0] * v[0] + u[1] * v[1]) / (lu * lv)))
    return math.acos(cs)


def _shape_chain(P, closed, spacing, tol, smooth=True):
    """Pixel-corner polyline -> simplified, evenly spaced points (ends kept exactly)."""
    P = np.asarray(P, float)
    if closed:
        # split a closed ring at its farthest pair and simplify each half
        k = int(np.argmax(np.hypot(P[:, 0] - P[0, 0], P[:, 1] - P[0, 1])))
        A = np.concatenate([P[:k + 1]])
        B = np.concatenate([P[k:], P[:1]])
        ia = _dp(A, tol)
        ib = _dp(B, tol)
        key = [A[i] for i in ia] + [B[i] for i in ib[1:-1]]
    else:
        key = [P[i] for i in _dp(P, tol)]
    # drop tiny segments unless they make a real corner
    changed = True
    while changed and len(key) > (3 if closed else 2):
        changed = False
        n = len(key)
        rng = range(n) if closed else range(1, n - 1)
        for i in rng:
            a, b, c = key[i - 1], key[i], key[(i + 1) % n]
            short = min(math.hypot(*(b - a)), math.hypot(*(c - b))) < 0.45 * spacing
            if short and _turn_angle(a, b, c) < math.radians(50):
                del key[i]
                changed = True
                break
    # resample every simplified segment on its own, so corners stay
    out = []
    n = len(key)
    segs = n if closed else n - 1
    for i in range(segs):
        a, b = key[i], key[(i + 1) % n]
        L = math.hypot(*(b - a))
        m = max(1, int(round(L / spacing)))
        for k in range(m):
            f = k / m
            out.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
    if not closed:
        out.append((float(key[-1][0]), float(key[-1][1])))
    if smooth and len(out) > 3:
        Q = [list(p) for p in out]
        n = len(Q)
        for _ in range(2):
            new = [q[:] for q in Q]
            rng = range(n) if closed else range(1, n - 1)
            for i in rng:
                a, b, c = Q[i - 1], Q[i], Q[(i + 1) % n]
                if _turn_angle(a, b, c) > math.radians(40):
                    continue                               # keep real corners crisp
                new[i][0] = b[0] + 0.35 * ((a[0] + c[0]) / 2 - b[0])
                new[i][1] = b[1] + 0.35 * ((a[1] + c[1]) / 2 - b[1])
            Q = new
        out = [tuple(q) for q in Q]
    return [(float(x), float(y)) for x, y in out]


# ---------------------------------------------------------------------------
# The build
# ---------------------------------------------------------------------------

def _ramp_z(cl, p):
    line, s0, s1, z0, z1 = cl.ramp
    A, B = line[:-1], line[1:]
    ab = B - A
    L2 = np.maximum((ab ** 2).sum(1), 1e-18)
    tt = np.clip(((p - A) * ab).sum(1) / L2, 0, 1)
    d = np.hypot(*(A + ab * tt[:, None] - p).T)
    k = int(np.argmin(d))
    seg = np.hypot(*ab.T)
    s = float(seg[:k].sum() + seg[k] * tt[k])
    if abs(s1 - s0) < 1e-9:
        return z1
    f = min(1.0, max(0.0, (s - s0) / (s1 - s0)))
    return z0 + (z1 - z0) * f


HAIRLINE = 0.03     # tiles: surfaces this close in height at a point meet there (past the 0.02-tile T-junction distance)


def _meet_hairlines(chains, tile, pinned):
    """Surfaces meeting at a chain point within HAIRLINE of each other's height (neighbouring peaks at their shared
    foot) meet at the highest of them: a hairline wall would collapse into zero-area faces once the mesh is snapped
    to the lattice, or leave corners within Check Level Mesh's T-junction distance of each other's edges. Decided per
    point over every chain through it, so a junction of three surfaces gives each one height in all its chains (each
    chain deciding alone met two of them and left the third a hair off: a T-junction). A surface-less side (a floor
    of your own vertices, a cliff's foot) keeps its height: the others come to it."""
    q = 1e-4 * tile
    at = {}
    for ch in chains:
        for k, p in enumerate(ch.pts):
            d = at.setdefault((round(p[0] / q), round(p[1] / q)), {})
            for comp, z in ((ch.left, ch.z_left[k]), (ch.right, ch.z_right[k])):
                if comp >= 0 and z is not None:
                    d[comp] = z if comp not in d else max(d[comp], z)
    met = {}
    for key, d in at.items():
        if len(d) < 2:
            continue
        order = sorted(d, key=d.get)
        group = [order[0]]
        for comp in order[1:] + [None]:
            if comp is not None and d[comp] - d[group[-1]] < HAIRLINE * tile:
                group.append(comp)
                continue
            if len(group) > 1:
                fixed = [d[g] for g in group if pinned[g]]
                top = max(fixed) if fixed else d[group[-1]]
                for g in group:
                    met[(key, g)] = top
            group = [comp]
    if not met:
        return
    for ch in chains:
        for k, p in enumerate(ch.pts):
            key = (round(p[0] / q), round(p[1] / q))
            if ch.left >= 0 and ch.z_left[k] is not None and (key, ch.left) in met:
                ch.z_left[k] = met[(key, ch.left)]
            if ch.right >= 0 and ch.z_right[k] is not None and (key, ch.right) in met:
                ch.z_right[k] = met[(key, ch.right)]


def _void_foot(void, p, top):
    """Where a wall from `top` facing `void` stops: `drop` below it, or higher at the void's foot (never above top)."""
    low = top - void.drop
    if void.foot is None:
        return low
    return min(top, max(low, void.foot(p)))


def _class_z(cl, p):
    if cl.kind == 'RAMP':
        return _ramp_z(cl, np.asarray(p, float))
    if cl.kind == 'WATER':
        return cl.z - cl.depth
    if cl.kind == 'VOID':
        return None
    if cl.kind == 'ROCK' and (cl.rim_var > 0 or cl.zfn is not None):
        base = cl.zfn(p) if cl.zfn is not None else cl.z
        if cl.rim_var <= 0:
            return base
        v = noise.noise(Vector((p[0] / cl.rim_scale, p[1] / cl.rim_scale, 11.3)))
        return base + cl.rim_var * (0.5 + 0.5 * v)
    return cl.z


def _nearer(old, new, z):
    """Of two flat heights a ramp at `z` could take at one point (`old` None for the first), the nearer to z."""
    return new if old is None or abs(new - z) < abs(old - z) else old


def _lattice_rows(lo, hi, course):
    zs = [lo]
    if course > 0:
        k = math.floor(lo / course) + 1
        while k * course < hi - 1e-9:
            z = k * course
            if z - lo > 0.35 * course and hi - z > 0.35 * course:
                zs.append(z)
            k += 1
    zs.append(hi)
    return zs


# one wall's plan, between working out its rows and building it (`rows_at` and `keys_at` are per point of its chain)
_WallPlan = namedtuple('_WallPlan', 'ci ch n segs lo_z hi_z hc hi_cls strata omit tunnel_rows constant cum nrm rows_at '
                                    'keys_at stair_sides')


def _share_junction_rows(plans, tile, course):
    """Give the walls standing on a junction one set of row heights there.

    Walls meet at a chain's end point, each with its own column of rows: a level wall's on the course lattice between
    its foot and its top, a ramp's or a rock rim's spread evenly up it. One column's row inside another's span is a
    T-junction on the other's edge (three areas at 0, 1 and 2 tiles with a 2-tile course left the 0-2 wall's corner
    edge running past the 1-tile corner of the other two). So the columns there share their heights: each keeps its
    foot and top (and a tunnel's ceiling, a flight's steps), takes the others' within its span, and moves a row of
    its own onto one of theirs less than 0.35 course away, as the lattice leaves out a row that near a foot or a top
    (two rock rims' rows a hair apart would be a sliver). A wall meets its next column with triangles, as the columns
    beside a stair flight do; one whose heights vary keeps each row's place up the wall, a new one between its
    neighbours'.

    Where more than two walls stand over one stretch of the line (the void's skirt and a pit's walls meet at a point),
    a shared row there would put more than two faces on an edge, which is worse than the T-junction: a height is
    shared only where at most two walls stand just below and just above it. `plans` are changed in place."""
    q = tile * 1e-6
    near = 0.35 * course if course > 0 else q
    at = {}
    for plan in plans:
        if plan.ch.closed:
            continue
        for k in {0, plan.n - 1}:
            if plan.rows_at[k] is not None:
                x, y = plan.ch.pts[k]
                at.setdefault((round(x / q), round(y / q)), []).append((plan, k))

    def kept(plan, k):
        """The heights a column keeps where they are: its foot and top, a tunnel's ceiling, a flight's steps."""
        zs = plan.rows_at[k]
        if k in plan.stair_sides or zs[-1] - zs[0] <= q:
            return set(zs)
        tops = [top for _idxs, top in plan.tunnel_rows]
        return {z for i, z in enumerate(zs) if i in (0, len(zs) - 1) or any(abs(z - top) <= q for top in tops)}

    def distinct(zs):
        out = []
        for z in sorted(zs):
            if not out or z - out[-1] > q:
                out.append(z)
        return out
    for ends in at.values():
        if len(ends) < 2:
            continue
        cols = [(plan, k) for plan, k in ends if plan.rows_at[k][-1] - plan.rows_at[k][0] > q]
        spans = [(plan.rows_at[k][0], plan.rows_at[k][-1]) for plan, k in cols]

        def shared(h):
            """At most two walls stand just below h and just above it."""
            return all(sum(1 for lo, hi in spans if lo < t < hi) <= 2 for t in (h - 10 * q, h + 10 * q))
        fixed = {z for plan, k in ends for z in kept(plan, k)}
        heights = distinct(fixed)
        for z in sorted(z for plan, k in cols for z in plan.rows_at[k] if z not in kept(plan, k)):
            if all(abs(z - h) >= near for h in heights):
                heights = distinct(heights + [z])
        # each column's own rows, a free one moved onto a shared height near it
        own = {}
        for plan, k in cols:
            zs, keys = plan.rows_at[k], plan.keys_at[k] if plan.keys_at is not None else None
            keep = kept(plan, k)
            rows = []
            for i, z in enumerate(zs):
                h = min(heights, key=lambda h: abs(h - z))
                if z not in keep and abs(h - z) < near and zs[0] + q < h < zs[-1] - q and shared(h):
                    z = h
                if not rows or z - rows[-1][0] > q:
                    rows.append((z, None if keys is None else keys[i]))
            own[id(plan), k] = rows
        heights = distinct(z for rows in own.values() for z, _key in rows) if own else []
        heights = distinct(heights + list(fixed))
        for plan, k in cols:
            rows = own[id(plan), k]
            lo, hi = rows[0][0], rows[-1][0]
            for h in heights:
                if lo + q < h < hi - q and all(abs(h - z) > q for z, _key in rows) and shared(h):
                    rows.append((h, None))
            rows.sort(key=lambda r: r[0])
            if plan.keys_at is not None:
                keys = [key for _z, key in rows]
                for i, key in enumerate(keys):
                    if key is None:       # a new row: its place between its neighbours'
                        a = max(j for j in range(i) if keys[j] is not None)
                        b = min(j for j in range(i + 1, len(keys)) if keys[j] is not None)
                        f = (rows[i][0] - rows[a][0]) / (rows[b][0] - rows[a][0])
                        keys[i] = keys[a] + (keys[b] - keys[a]) * f
                plan.keys_at[k] = keys
            plan.rows_at[k] = [z for z, _key in rows]       # a new list: a level wall's columns share one


def build(labels, x0, y0, cell, classes, spacing, tile, course, stairs=(), tunnels=(), cutters=(),
          simplify=None, seed=0, min_cells=None):
    """labels: (ny, nx) int array of class indices (row i = y, column j = x). Returns ground.BuildResult
    plus .face_class (class index per face) and .comps (per component: class, outer loop, holes)."""
    warnings = []
    lab = np.asarray(labels, dtype=np.int32)
    ny, nx = lab.shape
    if min_cells is None:
        min_cells = max(4, int((0.9 * tile / cell) ** 2))
    lab = clean_labels(lab, min_cells)
    comp, ccls = _components(lab)
    ncomp = len(ccls)
    loops = _trace(comp, ncomp)
    junc = _junctions(comp)
    chains, comp_loops = _split(loops, junc)
    W = nx + 1
    tol = simplify if simplify is not None else 0.3 * tile

    def corner_xy(cid):
        i, j = divmod(cid, W)
        return (x0 + j * cell, y0 + i * cell)

    for ch in chains:
        P = [corner_xy(c) for c in ch.corners]
        if ch.closed and len(P) > 1 and P[0] == P[-1]:
            P = P[:-1]
        cl_l = classes[ccls[ch.left]] if ch.left >= 0 else None
        cl_r = classes[ccls[ch.right]] if ch.right >= 0 else None
        smooth = not any(c is not None and c.kind == 'FLAT' and c.role == 'paving' for c in (cl_l, cl_r))
        ch.scale = min(c.coarse if c is not None else 1.0 for c in (cl_l, cl_r))
        ch.pts = _shape_chain(P, ch.closed, spacing * ch.scale, tol, smooth)

    # ---- per-component loops (checked for self-crossing; the offenders are re-traced plainly) ---
    def comp_loop_pts(c):
        out = []
        for lp in comp_loops[c]:
            pts = []
            refs = []
            for ci, rev in lp:
                seq = chains[ci].pts[::-1] if rev else chains[ci].pts
                if chains[ci].closed:
                    idx = list(range(len(seq)))
                    pts += list(seq)
                    refs += [(ci, (len(seq) - 1 - k) if rev else k) for k in idx]
                else:
                    n = len(seq)
                    pts += list(seq[:-1])
                    refs += [(ci, (n - 1 - k) if rev else k) for k in range(n - 1)]
            out.append((pts, refs))
        return out

    for attempt in range(3):
        bad = set()
        for c in comp_loops:
            for pts, refs in comp_loop_pts(c):
                if len(pts) < 3 or G.self_crosses(pts):
                    bad.update(ci for ci, k in refs)
        if not bad:
            break
        for ci in bad:
            ch = chains[ci]
            P = [corner_xy(c) for c in ch.corners]
            if ch.closed and len(P) > 1 and P[0] == P[-1]:
                P = P[:-1]
            ch.pts = _shape_chain(P, ch.closed, spacing * getattr(ch, 'scale', 1.0),
                                  tol * (0.5 if attempt == 0 else 0.2), smooth=False)
    else:
        warnings.append("Some outlines still cross themselves after re-tracing; raise the plan resolution")

    # ---- notches: stairs and tunnel mouths (straight chords cut into a chain) ---------------
    def find_chain(p, ca, cb):
        best = None
        for ci, ch in enumerate(chains):
            if ch.left < 0 or ch.right < 0:
                continue
            pair = {ccls[ch.left], ccls[ch.right]}
            if pair != {ca, cb}:
                continue
            P = np.asarray(ch.pts + ([ch.pts[0]] if ch.closed else []), float)
            d = float(np.min(_seg_dists(np.asarray(p, float)[None, :], P)))
            if best is None or d < best[0]:
                best = (d, ci)
        return best

    def notch(ci, p, width, across, kind, data):
        ch = chains[ci]
        pts = ch.pts
        n = len(pts)
        closed = ch.closed
        P = pts + ([pts[0]] if closed else [])
        cum = [0.0]
        for a, b in zip(P, P[1:]):
            cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        total = cum[-1]
        # nearest point
        best, bi, bt = None, 0, 0.0
        for i in range(len(P) - 1):
            a, b = P[i], P[i + 1]
            dx, dy = b[0] - a[0], b[1] - a[1]
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
            d = math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)
            if best is None or d < best:
                best, bi, bt = d, i, t
        s_mid = cum[bi] + bt * (cum[bi + 1] - cum[bi])
        margin = 0.35 * tile
        if not closed:
            if total < width + 2 * margin:
                return f"the wall there is only {total / tile:.1f} tiles long"
            s_mid = min(max(s_mid, width / 2 + margin), total - width / 2 - margin)
        elif total < width * 1.6:
            return "the wall there is too short"
        s0, s1 = s_mid - width / 2, s_mid + width / 2

        def at(s):
            if closed:
                s %= total
            i = max(k for k in range(len(cum) - 1) if cum[k] <= s + 1e-12)
            i = min(i, len(P) - 2)
            seg = cum[i + 1] - cum[i]
            t = 0.0 if seg == 0 else (s - cum[i]) / seg
            a, b = P[i], P[i + 1]
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        A, B = at(s0), at(s1)
        chord = [(A[0] + (B[0] - A[0]) * c / across, A[1] + (B[1] - A[1]) * c / across) for c in range(across + 1)]
        guard = 0.3 * width / across
        if closed:
            keep = []
            for i in range(n):
                rel = (cum[i] - s0) % total
                if rel <= (s1 - s0) + 1e-9:
                    continue
                q = pts[i]
                if math.hypot(q[0] - A[0], q[1] - A[1]) < guard or math.hypot(q[0] - B[0], q[1] - B[1]) < guard:
                    continue
                keep.append((rel, q))
            keep.sort()
            new = chord + [q for rel, q in keep]
            # the ring now starts at the chord; old notches move with their points
            old_notches = ch.notches
            ch.pts = new
            ch.notches = []
            for nn in old_notches:
                i0 = _find(new, nn[3]['chord'][0])
                if i0 is None:
                    return "it overlaps another cut on the same wall"
                ch.notches.append((nn[0], i0, i0 + len(nn[3]['chord']) - 1, nn[3]))
            i0 = 0
        else:
            before = [q for i, q in enumerate(pts) if cum[i] < s0 - 1e-9
                      and math.hypot(q[0] - A[0], q[1] - A[1]) >= guard]
            after = [q for i, q in enumerate(pts) if cum[i] > s1 + 1e-9
                     and math.hypot(q[0] - B[0], q[1] - B[1]) >= guard]
            if not before or not after:
                return "it is too close to the end of the wall"
            new = before + chord + after
            for nn in ch.notches:
                if _find(new, nn[3]['chord'][0]) is None or _find(new, nn[3]['chord'][-1]) is None:
                    return "it overlaps another cut on the same wall"
            old = ch.notches
            ch.pts = new
            ch.notches = []
            for nn in old:
                j0 = _find(new, nn[3]['chord'][0])
                ch.notches.append((nn[0], j0, j0 + len(nn[3]['chord']) - 1, nn[3]))
            i0 = len(before)
        data = dict(data)
        data['chord'] = chord
        ch.notches.append((kind, i0, i0 + across, data))
        return None

    for s in stairs:
        found = find_chain(s.pos, s.lo, s.hi)
        if found is None or found[0] > 6.0 * tile:
            warnings.append(f"Stairs '{s.name}': no wall between {classes[s.lo].name} and {classes[s.hi].name} "
                            "near the route")
            continue
        ci = found[1]
        snapshot = (list(chains[ci].pts), list(chains[ci].notches))
        err = notch(ci, s.pos, s.width, s.across, 'STAIRS', dict(req=s))
        if err:
            chains[ci].pts, chains[ci].notches = snapshot
            warnings.append(f"Stairs '{s.name}' skipped: {err}")

    tunnel_jobs = []
    for tn in tunnels:
        P = np.asarray(tn.path, float)
        ends = []
        for side, want, sample in (('a', tn.a, P), ('b', tn.b, P[::-1])):
            # walk from the area into the rock: the first place the class changes
            hit = None
            for k in range(1, len(sample)):
                ci_, cj_ = _cell_of(sample[k], x0, y0, cell, nx, ny)
                if ci_ is None:
                    break
                if ccls[comp[ci_, cj_]] != want:
                    hit = (sample[k - 1] + sample[k]) / 2
                    other = ccls[comp[ci_, cj_]]
                    break
            if hit is None:
                break
            ends.append((hit, want, other))
        if len(ends) < 2:
            warnings.append(f"Tunnel '{tn.name}': its path doesn't leave both areas")
            continue
        made = []
        snapshots = []
        for hit, want, other in ends:
            found = find_chain(hit, want, other)
            if found is None:
                warnings.append(f"Tunnel '{tn.name}' skipped: no wall between {classes[want].name} and "
                                f"{classes[other].name} where its path leaves {classes[want].name}")
                break
            ci = found[1]
            snapshots.append((ci, list(chains[ci].pts), list(chains[ci].notches)))
            err = notch(ci, tuple(hit), tn.width, tn.across, 'TUNNEL', dict(req=tn, area=want))
            if err:
                warnings.append(f"Tunnel '{tn.name}' skipped: {err}")
                break
            made.append((ci, want))
        if len(made) == 2:
            tunnel_jobs.append((tn, made))
        else:
            # a tunnel needs both mouths: a mouth already cut in the first wall would leave an opening onto rock
            for ci, pts, notches in reversed(snapshots):
                chains[ci].pts, chains[ci].notches = pts, notches

    # ---- heights of every chain point, seen from each side -----------------------------------
    ramp_met = {}       # (point, ramp component): the flat ground's height it took there
    q_pt = 1e-4 * tile
    for ch in chains:
        n = len(ch.pts)
        zl, zr = [], []
        cl = classes[ccls[ch.left]] if ch.left >= 0 else None
        cr = classes[ccls[ch.right]] if ch.right >= 0 else None
        for p in ch.pts:
            a = _class_z(cl, p) if cl is not None else None
            b = _class_z(cr, p) if cr is not None else None
            # a ramp meeting flat ground within a third of a tile takes its height exactly
            if a is not None and b is not None and abs(a - b) < 0.34 * tile:
                key = (round(p[0] / q_pt), round(p[1] / q_pt))
                if cl.kind == 'RAMP' and cr.kind != 'RAMP':
                    a = ramp_met[(key, ch.left)] = _nearer(ramp_met.get((key, ch.left)), b, a)
                elif cr.kind == 'RAMP' and cl.kind != 'RAMP':
                    b = ramp_met[(key, ch.right)] = _nearer(ramp_met.get((key, ch.right)), a, b)
            zl.append(a)
            zr.append(b)
        ch.z_left, ch.z_right = zl, zr
    if ramp_met:
        # ...and keeps it there in every chain through that point: at a corner where the ramp, the flat ground and a
        # third side meet, the ramp's side wall stood to the ramp's own height while its surface met the ground's, so
        # the wall's top stood above the surface's edge there (a notch, and once the walls meeting there share their
        # rows, an edge with the wall, the surface and that strip of wall over it)
        for ch in chains:
            for k, p in enumerate(ch.pts):
                key = (round(p[0] / q_pt), round(p[1] / q_pt))
                if ch.left >= 0 and ch.z_left[k] is not None and (key, ch.left) in ramp_met:
                    ch.z_left[k] = ramp_met[(key, ch.left)]
                if ch.right >= 0 and ch.z_right[k] is not None and (key, ch.right) in ramp_met:
                    ch.z_right[k] = ramp_met[(key, ch.right)]
    _meet_hairlines(chains, tile, [not classes[c].surface for c in ccls])

    acc = G.MeshAcc(tile)
    face_class = []

    def face(ids, role, cls_i, band=0, uv=None):
        before = len(acc.faces)
        acc.face(ids, role, band, uv)
        if len(acc.faces) > before:
            face_class.append(cls_i)

    # ---- surfaces ----------------------------------------------------------------------------
    stair_holes = {}          # comp -> [rect]
    for ci, ch in enumerate(chains):
        for kind, i0, i1, data in ch.notches:
            if kind != 'STAIRS':
                continue
            s = data['req']
            lo_left = ccls[ch.left] == s.lo
            lo_comp = ch.left if lo_left else ch.right
            chord = ch.pts[i0:i1 + 1]
            A, B = Vector(chord[0]), Vector(chord[-1])
            along = (B - A).normalized()
            leftn = Vector((-along.y, along.x))
            lower = leftn if lo_left else -leftn
            zl = classes[s.lo].z
            zh = classes[s.hi].z
            dh = zh - zl
            steps = max(1, int(math.ceil(dh / s.max_rise - 1e-6)))
            rows = []
            for k in range(steps + 1):
                d = (steps - k) * s.tread
                rows.append([(p[0] + lower.x * d, p[1] + lower.y * d) for p in chord])
            rect = list(rows[0]) + [rows[k][-1] for k in range(1, len(rows))] + \
                list(reversed(rows[-1][:-1])) + [rows[k][0] for k in range(len(rows) - 2, 0, -1)]
            data['rows'], data['steps'], data['rise'], data['z_lo'] = rows, steps, dh / steps, zl
            data['lo_comp'] = lo_comp
            data['rect'] = G.make_ccw(rect)
            stair_holes.setdefault(lo_comp, []).append((data['rect'], data, ci))

    cutter_holes = {}
    for cu in cutters:
        L0 = cu.loops[0]
        cx = sum(p[0] for p in L0) / len(L0)
        cy = sum(p[1] for p in L0) / len(L0)
        c_i, c_j = _cell_of((cx, cy), x0, y0, cell, nx, ny)
        if c_i is None:
            warnings.append(f"'{cu.name}' is outside the plan; not seated")
            continue
        cutter_holes.setdefault(int(comp[c_i, c_j]), []).extend((cu, L) for L in cu.loops)

    comps_out = []
    wverts, wfaces = [], []
    for c, lps in comp_loops.items():
        cl = classes[ccls[c]]
        loops_pts = []
        for lp in lps:
            pts, zs = [], []
            for ci, rev in lp:
                ch = chains[ci]
                seq = list(range(len(ch.pts)))
                if rev:
                    seq = seq[::-1]
                if not ch.closed:
                    seq = seq[:-1]
                own_left = (ch.left == c)
                for k in seq:
                    pts.append(ch.pts[k])
                    zs.append(ch.z_left[k] if own_left else ch.z_right[k])
            loops_pts.append((pts, zs))
        outers = [(p, z) for p, z in loops_pts if G.signed_area(p) > 0]
        holes = [(p, z) for p, z in loops_pts if G.signed_area(p) <= 0]
        comps_out.append(dict(comp=c, cls=ccls[c], outers=[p for p, z in outers], holes=[p for p, z in holes]))
        if cl.kind == 'VOID' or not cl.surface or not outers:
            continue
        if len(outers) > 1:
            warnings.append(f"'{cl.name}' traced with {len(outers)} outlines; using the largest")
        outer, oz = max(outers, key=lambda q: G.signed_area(q[0]))
        hole_loops = [h for h, z in holes]
        hole_z = [z for h, z in holes]
        extra = []
        for rect, data, ci in stair_holes.get(c, []):
            osegs = G.loop_segments(outer)
            inside = all(G.point_in_poly(p, outer) or min(G.dist_point_seg(p, a, b) for a, b in osegs) < 1e-6 * tile
                         for p in rect)
            if not inside or any(G.loops_cross(rect, h) and not G._share_chord(rect, h, tile) for h in hole_loops):
                warnings.append(f"Stairs '{data['req'].name}' run past the ground below them "
                                f"({cl.name}); move the areas apart")
            extra.append(rect)
        for cu, L in cutter_holes.get(c, []):
            z_here = _class_z(cl, L[0])
            if z_here is not None and abs(cu.base_z - z_here) > 0.1 * tile:
                warnings.append(f"'{cu.name}' sits {(cu.base_z - z_here) / tile:+.2f} tiles from the ground under it")
            extra.append(G.make_ccw(list(L)))
        try:
            pts, faces, n_fixed = G.fill_domain(outer, [G.make_ccw(list(h)) for h in hole_loops] + extra,
                                                spacing * cl.coarse)
        except Exception as exc:        # a bad outline: report it, keep building the rest
            warnings.append(f"Couldn't fill '{cl.name}': {exc}")
            continue
        # heights: boundary points keep the heights their chains gave them
        fixed_z = list(oz)
        for h, hz in zip(hole_loops, hole_z):
            hz_ccw = list(reversed(hz)) if G.signed_area(h) <= 0 else hz   # holes are passed through make_ccw
            fixed_z += hz_ccw
        for L in extra:
            fixed_z += [None] * len(L)
        if cl.kind == 'ROCK' and cl.apex is not None and len(pts) > n_fixed:
            # put a vertex exactly on the peak, so the cone comes to a point (the nearest free vertex moves)
            free = np.asarray(pts[n_fixed:], float)
            kk = n_fixed + int(np.argmin(np.hypot(free[:, 0] - cl.apex[0], free[:, 1] - cl.apex[1])))
            if G.point_in_poly(cl.apex, outer):
                pts = list(pts)
                pts[kk] = (float(cl.apex[0]), float(cl.apex[1]))
        zs = []
        bpts = np.asarray(outer + [p for h in hole_loops for p in h], float)
        for k, p in enumerate(pts):
            if k < len(fixed_z) and fixed_z[k] is not None:
                zs.append(fixed_z[k])
                continue
            z = _class_z(cl, p)
            if cl.kind == 'ROCK' and cl.apex is not None and k >= n_fixed:
                # a lathed rock: straight skirt (the wall) up to the rim, then a cone to the peak
                db = float(np.min(np.hypot(bpts[:, 0] - p[0], bpts[:, 1] - p[1])))
                dc = math.hypot(p[0] - cl.apex[0], p[1] - cl.apex[1])
                f = db / max(db + dc, 1e-9)
                z += cl.apex_h * f ** 0.9          # a near-straight cone up to a clear peak
            elif cl.kind == 'ROCK' and cl.peaks > 0 and k >= n_fixed:
                d = float(np.min(np.hypot(bpts[:, 0] - p[0], bpts[:, 1] - p[1])))
                f = min(1.0, d / (3.0 * tile))
                f = f * f * (3 - 2 * f)
                nz = 0.55 + 0.45 * noise.noise(Vector((p[0] / (5.0 * tile), p[1] / (5.0 * tile), seed * 0.73)))
                z += cl.peaks * f * nz
            zs.append(z)
        light = cl.light
        for f in faces:
            ids = [acc.v(pts[i][0], pts[i][1], zs[i], light) for i in f]
            face(ids, cl.role, ccls[c])
        if cl.kind == 'WATER':
            wp, wf, _ = G.fill_domain(outer, [G.make_ccw(list(h)) for h in hole_loops], spacing)
            b0 = len(wverts)
            wverts.extend((p[0], p[1], cl.z) for p in wp)
            wfaces.extend(tuple(b0 + i for i in f) for f in wf)

    # ---- walls -------------------------------------------------------------------------------
    plans = []
    for ci, ch in enumerate(chains):
        n = len(ch.pts)
        cl = classes[ccls[ch.left]] if ch.left >= 0 else None
        cr = classes[ccls[ch.right]] if ch.right >= 0 else None
        if cl is None or cr is None:
            continue
        lo_z, hi_z = [], []
        for k in range(n):
            a, b = ch.z_left[k], ch.z_right[k]
            if a is None and b is None:
                lo_z.append(None)
                hi_z.append(None)
                continue
            if a is None:                                 # left is void
                if cl.drop <= 0 or not cr.hang:
                    lo_z.append(None)
                    hi_z.append(None)
                    continue
                a = _void_foot(cl, ch.pts[k], b)
            if b is None:
                if cr.drop <= 0 or not cl.hang:
                    lo_z.append(None)
                    hi_z.append(None)
                    continue
                b = _void_foot(cr, ch.pts[k], a)
            lo_z.append(min(a, b))
            hi_z.append(max(a, b))
        valid = [k for k in range(n) if lo_z[k] is not None and hi_z[k] - lo_z[k] > 1e-6 * tile]
        if not valid:
            continue
        # which side is higher decides the owner (for colouring) and the strata direction
        mid = valid[len(valid) // 2]
        za = ch.z_left[mid] if ch.z_left[mid] is not None else -1e18
        zb = ch.z_right[mid] if ch.z_right[mid] is not None else -1e18
        hi_cls = ccls[ch.left] if za >= zb else ccls[ch.right]
        hi_is_left = za >= zb
        hc = classes[hi_cls]
        strata = hc.strata
        omit = set()
        stair_rows = None
        stair_sides = set()
        tunnel_rows = []
        for kind, i0, i1, data in ch.notches:
            if kind == 'STAIRS' and 'rows' in data:
                omit.update(range(i0, i1))
                zl_ = data['z_lo']
                stair_rows = sorted(set((stair_rows or []) + [zl_ + k * data['rise'] for k in range(data['steps'] + 1)]))
                stair_sides.update((i0 % n, i1 % n))
            elif kind == 'TUNNEL':
                tn = data['req']
                top = tn.z + tn.height
                tunnel_rows.append((set(range(i0, i1)), top))
        constant = all(c.kind in ('FLAT', 'WATER', 'VOID') or (c.kind == 'ROCK' and c.rim_var <= 0 and c.zfn is None)
                       for c in (cl, cr))
        segs = n if ch.closed else n - 1
        cum = [0.0]
        for k in range(segs):
            a, b = ch.pts[k], ch.pts[(k + 1) % n]
            cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        # normals toward the higher side (for strata)
        nrm = []
        for k in range(n):
            a = ch.pts[(k - 1) % n] if (ch.closed or k > 0) else ch.pts[k]
            b = ch.pts[(k + 1) % n] if (ch.closed or k < n - 1) else ch.pts[k]
            dx, dy = b[0] - a[0], b[1] - a[1]
            L = math.hypot(dx, dy) or 1.0
            lx, ly = -dy / L, dx / L
            nrm.append((lx, ly) if hi_is_left else (-lx, -ly))
        if constant:
            lo0, hi0 = lo_z[mid], hi_z[mid]
            zs = _lattice_rows(lo0, hi0, course)
            for _, top in tunnel_rows:
                if lo0 < top < hi0:
                    # Mandatory opening boundaries must be exact even when a
                    # regular course row is already within the weld tolerance.
                    zs = sorted([z for z in zs if abs(top - z) > 1e-6 * tile] + [top])
            rows_at = [zs] * n
            if stair_rows is not None:
                # A flight's side walls need a row at every step, but only on the two wall columns they
                # meet. Rows on the whole wall would be thin rows round a cliff for one flight
                # (rulebook rule 32); the columns beside a flight meet the plain panels with triangles.
                # (the side walls' rows are exactly the step heights, so those columns use exactly them)
                full = sorted(set([round(z, 9) for z in stair_rows] + [lo0, hi0]))
                full = [z for z in full if lo0 - 1e-9 <= z <= hi0 + 1e-9]
                for _, top in tunnel_rows:
                    if lo0 < top < hi0:
                        full = sorted([z for z in full if abs(top - z) > 1e-6 * tile] + [top])
                rows_at = [full if k in stair_sides else zs for k in range(n)]
        else:
            # heights vary along the wall (a rock rim, a ramp)
            rows_at = []
            # rows about one course tall in every column; a column that gains or loses a row
            # meets its neighbour with one triangle. Neighbouring columns differ by at most one
            # row, so where a wall dies away beside a tall one its last rows grow taller instead
            # of fanning out into slivers.
            ms = [None if lo_z[k] is None else max(1, int(round((hi_z[k] - lo_z[k]) / course))) for k in range(n)]
            for _ in range(2 if ch.closed else 1):
                for order in (range(n), range(n - 1, -1, -1)):
                    prev_m = None
                    for k in order:
                        if ms[k] is None:
                            prev_m = None
                            continue
                        if prev_m is not None:
                            ms[k] = min(ms[k], prev_m + 1)
                        prev_m = ms[k]
                    if ch.closed and ms[order[0]] is not None and prev_m is not None:
                        ms[order[0]] = min(ms[order[0]], prev_m + 1)
            for k in range(n):
                if lo_z[k] is None:
                    rows_at.append(None)
                    continue
                m_k = ms[k]
                zs = [lo_z[k] + (hi_z[k] - lo_z[k]) * r / m_k for r in range(m_k + 1)]
                for _, top in tunnel_rows:
                    if lo_z[k] < top < hi_z[k]:
                        zs = sorted([z for z in zs if abs(top - z) > 1e-6 * tile] + [top])
                rows_at.append(zs)
        # a wall whose heights vary pairs its columns' rows by their place up the column
        keys_at = None if constant else [None if zs is None else [r / max(len(zs) - 1, 1) for r in range(len(zs))]
                                         for zs in rows_at]
        plans.append(_WallPlan(ci, ch, n, segs, lo_z, hi_z, hc, hi_cls, strata, omit, tunnel_rows, constant, cum, nrm,
                               rows_at, keys_at, stair_sides if stair_rows is not None else set()))
    _share_junction_rows(plans, tile, course)
    for ci, ch, n, segs, lo_z, hi_z, hc, hi_cls, strata, omit, tunnel_rows, constant, cum, nrm, rows_at, keys_at, \
            _sides in plans:
        vid = {}

        def wv(k, r):
            key = (k, r)
            if key not in vid:
                zs_k = rows_at[k]
                z = zs_k[r]
                t = (z - zs_k[0]) / max(zs_k[-1] - zs_k[0], 1e-9)
                x, y = ch.pts[k]
                end = (not ch.closed) and (k == 0 or k == n - 1)
                if strata > 0 and 0 < r < len(zs_k) - 1 and not end and k not in notch_pts:
                    s = strata * noise.noise(Vector((cum[min(k, len(cum) - 1)] / (3.0 * tile), z / tile * 1.7,
                                                      seed * 1.31 + ci)))
                    x += nrm[k][0] * s
                    y += nrm[k][1] * s
                vid[key] = acc.v(x, y, z, 0.62 + 0.4 * t)
            return vid[key]
        notch_pts = set()
        for kind, i0, i1, data in ch.notches:
            notch_pts.update(range(max(0, i0 - 1), i1 + 2))
        for k in range(segs):
            j = (k + 1) % n
            if k in omit:
                continue
            if rows_at[k] is None or rows_at[j] is None:
                continue
            if hi_z[k] - lo_z[k] <= 1e-6 * tile and hi_z[j] - lo_z[j] <= 1e-6 * tile:
                continue
            below_top = None
            for idxs, top in tunnel_rows:
                if k in idxs:
                    below_top = top
            u0, u1 = cum[k] / tile, cum[k + 1] / tile
            A, B = rows_at[k], rows_at[j]
            if constant:
                KA, KB, eps = A, B, 1e-6 * tile
            else:                           # match rows by their fraction of the wall's height
                KA, KB = keys_at[k], keys_at[j]
                eps = 0.5 / max(len(A), len(B))
            ia = ib = 0
            if below_top is not None:
                # A tunnel ceiling is a shared boundary, not an optional row to
                # pair by fractional index. Start both columns at that boundary
                # before stitching the wall above the opening. Unequal row counts
                # otherwise connect a below-ceiling row to one above the ceiling.
                ceiling_a = next((r for r, z in enumerate(A) if abs(z - below_top) <= 1e-9), None)
                ceiling_b = next((r for r, z in enumerate(B) if abs(z - below_top) <= 1e-9), None)
                if ceiling_a is not None and ceiling_b is not None:
                    ia, ib = ceiling_a, ceiling_b
            while ia < len(A) - 1 or ib < len(B) - 1:
                can_a, can_b = ia < len(A) - 1, ib < len(B) - 1
                if can_a and can_b and (len(A) == len(B) or abs(KA[ia + 1] - KB[ib + 1]) < eps) and \
                        (constant is False or abs(KA[ia + 1] - KB[ib + 1]) < eps):
                    ids = (wv(k, ia), wv(j, ib), wv(j, ib + 1), wv(k, ia + 1))
                    zz = (A[ia], B[ib], B[ib + 1], A[ia + 1])
                    top_hit = ia + 1 == len(A) - 1 or ib + 1 == len(B) - 1
                    bot_hit = ia == 0 and ib == 0
                    ia += 1
                    ib += 1
                elif can_a and (not can_b or KA[ia + 1] < KB[ib + 1]):
                    ids = (wv(k, ia), wv(j, ib), wv(k, ia + 1))
                    zz = (A[ia], B[ib], A[ia + 1])
                    top_hit = ia + 1 == len(A) - 1
                    bot_hit = ia == 0 and ib == 0
                    ia += 1
                else:
                    ids = (wv(k, ia), wv(j, ib), wv(j, ib + 1))
                    zz = (A[ia], B[ib], B[ib + 1])
                    top_hit = ib + 1 == len(B) - 1
                    bot_hit = ia == 0 and ib == 0
                    ib += 1
                if below_top is not None and max(zz) <= below_top + 1e-9:
                    continue
                band = G.BANDS.index('crest') if top_hit else G.BANDS.index('foot') if bot_hit else \
                    G.BANDS.index('face')
                us = [u0, u1, u1, u0] if len(ids) == 4 else ([u0, u1, u0] if ids[2] == wv(k, ia) else [u0, u1, u1])
                face(ids, hc.wall_role, hi_cls, band, [(u, z / tile) for u, z in zip(us, zz)])

    # ---- stairs ------------------------------------------------------------------------------
    n_stairs = 0
    for ci, ch in enumerate(chains):
        for kind, i0, i1, data in ch.notches:
            if kind != 'STAIRS' or 'rows' not in data:
                continue
            rows, steps, rise, z_lo = data['rows'], data['steps'], data['rise'], data['z_lo']
            Wd = data['req'].across
            hi_c = data['req'].hi

            def sv(i, level, c):
                p = rows[i][c]
                return acc.v(p[0], p[1], z_lo + level * rise, 0.85 + 0.3 * level / steps)
            seq = []
            for i in range(steps):
                seq += [(i, i), (i, i + 1)]
            seq.append((steps, steps))
            for (ia, la), (ib, lb) in zip(seq, seq[1:]):
                for c in range(Wd):
                    face((sv(ia, la, c), sv(ia, la, c + 1), sv(ib, lb, c + 1), sv(ib, lb, c)), 'paving', hi_c)
            for c in (0, Wd):
                for i in range(steps):
                    for j in range(i + 1):
                        face((sv(i, j, c), sv(i + 1, j, c), sv(i + 1, j + 1, c), sv(i, j + 1, c)), 'rock', hi_c,
                             G.BANDS.index('face'))
            n_stairs += 1

    # ---- tunnels -----------------------------------------------------------------------------
    n_tunnels = 0
    for tn, made in tunnel_jobs:
        ends = []
        for ci, area_cls in made:
            ch = chains[ci]
            nn = [x for x in ch.notches if x[0] == 'TUNNEL' and x[3]['req'] is tn]
            if not nn:
                break
            chord = nn[0][3]['chord']
            ends.append(chord)
        if len(ends) != 2:
            continue
        A, B = ends
        P = np.asarray(tn.path, float)
        # orient each chord left-to-right looking along the path
        def orient(ch_pts, forward):
            a, b = Vector(ch_pts[0]), Vector(ch_pts[-1])
            k = int(np.argmin(np.hypot(P[:, 0] - (a.x + b.x) / 2, P[:, 1] - (a.y + b.y) / 2)))
            d = Vector(P[min(k + 1, len(P) - 1)] - P[max(k - 1, 0)])
            if not forward:
                d = -d
            left = Vector((-d.y, d.x))
            return ch_pts if (b - a).dot(left) < 0 else list(reversed(ch_pts))
        A = orient(A, True)
        B = orient(B, True)
        ca, cb = Vector(A[0]).lerp(Vector(A[-1]), 0.5), Vector(B[0]).lerp(Vector(B[-1]), 0.5)
        # the sub-path between the two mouths
        ka = int(np.argmin(np.hypot(P[:, 0] - ca.x, P[:, 1] - ca.y)))
        kb = int(np.argmin(np.hypot(P[:, 0] - cb.x, P[:, 1] - cb.y)))
        mid = [Vector(p) for p in P[min(ka, kb) + 1:max(ka, kb)]]
        if ka > kb:
            mid.reverse()
        spine = [ca] + mid + [cb]
        # resample the spine at ~1.5 tiles
        cumL = [0.0]
        for a, b in zip(spine, spine[1:]):
            cumL.append(cumL[-1] + (b - a).length)
        total = cumL[-1]
        m = max(2, int(round(total / (1.5 * tile))))
        stations = []
        for q in range(m + 1):
            s = total * q / m
            i = max(k for k in range(len(cumL) - 1) if cumL[k] <= s + 1e-9)
            i = min(i, len(spine) - 2)
            seg = cumL[i + 1] - cumL[i]
            f = 0.0 if seg < 1e-12 else (s - cumL[i]) / seg
            stations.append(spine[i].lerp(spine[i + 1], f))
        across = tn.across
        cross = []
        for q, c in enumerate(stations):
            if q == 0:
                cross.append([Vector(p) for p in A])
                continue
            if q == m:
                cross.append([Vector(p) for p in B])
                continue
            d = (stations[q + 1] - stations[q - 1]).normalized()
            left = Vector((-d.y, d.x))
            f = q / m
            w = (Vector(A[-1]) - Vector(A[0])).length * (1 - f) + (Vector(B[-1]) - Vector(B[0])).length * f
            cross.append([c + left * (w / 2) - left * (w * k / across) for k in range(across + 1)])
        zf, zt = tn.z, tn.z + tn.height
        rows_n = max(1, int(round(tn.height / course)))
        wall_z = [zf + tn.height * r / rows_n for r in range(rows_n + 1)]
        for q in range(m):
            X0, X1 = cross[q], cross[q + 1]
            for k in range(across):                        # floor
                face((acc.v(X0[k].x, X0[k].y, zf, 0.6), acc.v(X0[k + 1].x, X0[k + 1].y, zf, 0.6),
                      acc.v(X1[k + 1].x, X1[k + 1].y, zf, 0.6), acc.v(X1[k].x, X1[k].y, zf, 0.6)), 'floor', tn.a)
                face((acc.v(X0[k].x, X0[k].y, zt, 0.45), acc.v(X1[k].x, X1[k].y, zt, 0.45),
                      acc.v(X1[k + 1].x, X1[k + 1].y, zt, 0.45), acc.v(X0[k + 1].x, X0[k + 1].y, zt, 0.45)),
                     'rock', tn.a)
            for side in (0, across):                       # side walls
                for r in range(rows_n):
                    za, zb = wall_z[r], wall_z[r + 1]
                    face((acc.v(X0[side].x, X0[side].y, za, 0.5), acc.v(X1[side].x, X1[side].y, za, 0.5),
                          acc.v(X1[side].x, X1[side].y, zb, 0.5), acc.v(X0[side].x, X0[side].y, zb, 0.5)),
                         'rock', tn.a, G.BANDS.index('face'))
        n_tunnels += 1
        # the mouth walls need the tunnel's row heights: add them where the chain rows lack them
        # (the chain walls use the lattice + the ceiling row; intermediate tunnel rows may make
        # T-junctions on the mouth's two side edges, which is harmless)

    # ---- tidy ----------------------------------------------------------------------------------
    used = sorted(set(i for f in acc.faces for i in f))
    remap = {old: new for new, old in enumerate(used)}
    verts = [acc.verts[i] for i in used]
    faces = [tuple(remap[i] for i in f) for f in acc.faces]
    light = [acc.light[i] for i in used]
    if wverts:
        wused = sorted(set(i for f in wfaces for i in f))
        wmap = {old: new for new, old in enumerate(wused)}
        wverts = [wverts[i] for i in wused]
        wfaces = [tuple(wmap[i] for i in f) for f in wfaces]
    stats = dict(chains=len(chains), comps=ncomp, stairs=n_stairs, tunnels=n_tunnels,
                 walls=sum(1 for b in acc.bands if b))
    res = G.BuildResult(verts, faces, list(acc.roles), light, wverts, wfaces, {}, warnings, stats,
                        list(acc.bands), list(acc.uvs))
    res.face_class = face_class
    res.comps = comps_out
    res.labels = lab
    return res


MERGE_CLOSE = 0.11     # tiles: 0.23 m at the game's 2.048 m tile


def merge_close(res, dist, fixed=(), extra=('face_class',)):
    """Merge a build's vertices that lie closer than `dist` (scene units) into one, before the mesh is made.

    Fitting the lattice to real outlines and rows leaves a few vertices a hair apart: a corner a few centimetres
    from its neighbour, a row end just off the next wall's, each a sliver triangle or a short step nobody can see.

    `fixed`: points that must not move (a Fill's floor outline): a vertex within `dist` of one goes exactly onto it,
    and a group of close vertices keeps the fixed one; two fixed points are never merged together. Otherwise a group
    keeps its vertex used by the most faces, where it is, so straight rows stay straight. A face that a merge would
    pinch (a corner twice) or flatten to a line has that merge undone, so nothing is taken out of the surface but
    the slivers themselves; a face left with fewer than three corners (the sliver) goes, with its per-face values.
    Per-face lists (faces, roles, bands, uvs and `extra`) stay aligned. Returns the number of vertices merged."""
    if dist <= 0 or not res.faces:
        return 0
    from mathutils import Vector, kdtree
    V = [Vector(p) for p in res.verts]
    n = len(V)
    kd = kdtree.KDTree(n)
    for i, p in enumerate(V):
        kd.insert(p, i)
    kd.balance()
    pinned = {}
    for q in fixed:
        q = Vector(q)
        for _p, i, _d in kd.find_range(q, dist):
            if i not in pinned or (V[i] - q).length < (V[i] - pinned[i]).length:
                pinned[i] = q
    use = [0] * n
    for f in res.faces:
        for i in f:
            use[i] += 1
    parent = list(range(n))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        if not use[i]:
            continue
        for _p, j, d in kd.find_range(V[i], dist):
            if j <= i or not use[j]:
                continue
            a, b = root(i), root(j)
            if a == b:
                continue
            fa = {pinned[k].to_tuple(9) for k in (a, b) if k in pinned}
            if len(fa) > 1:
                continue                             # two fixed points stay two
            keep, drop = (a, b) if (a in pinned, use[a]) >= (b in pinned, use[b]) else (b, a)
            parent[drop] = keep
    target = [root(i) for i in range(n)]
    pos = [pinned.get(i, V[i]) for i in range(n)]

    def remap(face):
        out = []
        for k in face:
            r = target[k]
            if not out or out[-1] != r:
                out.append(r)
        if len(out) > 1 and out[0] == out[-1]:
            out.pop()
        return out

    for _round in range(4):
        bad = set()
        for f in res.faces:
            g = remap(f)
            if len(g) != len(set(g)) or (len(g) >= 3 and len(g) < len(f) and _flat(pos, g, dist)):
                bad.update(i for i in f if target[i] != i)
                bad.update(target[i] for i in f if target[i] != i)
        if not bad:
            break
        for i in range(n):
            if i in bad or target[i] in bad:
                target[i] = i
    moved = sum(1 for i in range(n) if target[i] != i)
    snapped = sum(1 for i in pinned if target[i] == i and (V[i] - pinned[i]).length > 0)
    if not moved and not snapped:
        return 0
    verts = [tuple(pos[target[i]]) for i in range(n)]
    keep_face, faces, uvs = [], [], []
    seen = set()
    for k, f in enumerate(res.faces):
        g = []
        corners = []
        for c, i in enumerate(f):
            r = target[i]
            if g and g[-1] == r:
                continue
            g.append(r)
            corners.append(c)
        if len(g) > 1 and g[0] == g[-1]:
            g.pop()
            corners.pop()
        key = frozenset(g)
        ok = len(g) >= 3 and key not in seen
        keep_face.append(ok)
        if ok:
            seen.add(key)
            faces.append(tuple(g))
            uv = res.uvs[k] if k < len(res.uvs) else None
            uvs.append([uv[c] for c in corners] if uv else uv)
    for name in ('roles', 'bands') + tuple(extra):
        seq = getattr(res, name, None)
        if seq is not None and len(seq) == len(keep_face):
            setattr(res, name, [x for x, ok in zip(seq, keep_face) if ok])
    res.faces = faces
    if len(res.uvs) == len(keep_face):
        res.uvs = uvs
    res.verts = verts
    used = sorted({i for f in faces for i in f})
    if len(used) < n:
        renum = {old: new for new, old in enumerate(used)}
        res.verts = [verts[i] for i in used]
        res.light = [res.light[i] for i in used] if len(res.light) == n else res.light
        res.faces = [tuple(renum[i] for i in f) for f in faces]
    return moved + snapped


def _flat(pos, face, dist):
    """True when a merged face has (almost) no area: its corners lie within a sliver of one line."""
    from mathutils import Vector
    p0 = pos[face[0]]
    nrm = Vector()
    for i in range(len(face)):
        a, b = pos[face[i]] - p0, pos[face[(i + 1) % len(face)]] - p0
        nrm += a.cross(b)
    longest = max((pos[face[i]] - pos[face[i - 1]]).length for i in range(len(face)))
    return 0.5 * nrm.length < 0.25 * dist * longest


def _find(pts, q):
    for i, p in enumerate(pts):
        if p == q:
            return i
    return None


def _cell_of(p, x0, y0, cell, nx, ny):
    j = int(math.floor((p[0] - x0) / cell))
    i = int(math.floor((p[1] - y0) / cell))
    if 0 <= i < ny and 0 <= j < nx:
        return i, j
    return None, None


def _seg_dists(P, L):
    A, B = L[:-1], L[1:]
    ab = B - A
    L2 = np.maximum((ab ** 2).sum(1), 1e-18)
    t = np.clip(((P[:, None, :] - A[None]) * ab[None]).sum(-1) / L2[None], 0, 1)
    proj = A[None] + ab[None] * t[..., None]
    return np.sqrt(((P[:, None, :] - proj) ** 2).sum(-1)).min(1)
