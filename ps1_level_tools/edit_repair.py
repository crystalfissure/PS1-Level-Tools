# SPDX-License-Identifier: GPL-3.0-or-later
"""Edit Mode repair tools.

* Quad Fill             - fill an n-gon, a selected face patch or an open loop with quads. Handles odd
                          vertex counts (your choice of where the one triangle goes, or an added or
                          merged border vertex), uneven sides (the corners are chosen to fit) and
                          concave outlines (a tile-aligned grid inside, a blended border band outside).
                          A patch round a hole, or two loops one inside the other, is filled round the hole
                         : the tile grid round it, or rings of quads.
* Merge Wall Rows       - collapse thin stacked wall rows into panels at the target size.
* Find Unjoined Contacts - select places where surfaces touch without sharing vertices; optionally weld.
* Dissolve Loop Safely  - dissolve selected edge loops only when every face left is a quad or triangle.
"""
import math

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector, geometry, kdtree
from mathutils.geometry import delaunay_2d_cdt

from . import edit_common as E
from .geometry import signed_area as _area2

UP = E.UP


# ---------------------------------------------------------------------------
# 2D helpers
# ---------------------------------------------------------------------------

def _inside(p, poly):
    x, y = p
    c = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > y) != (y1 > y):
            xi = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
            if x < xi:
                c = not c
    return c


def _seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 <= 1e-18 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _poly_dist(p, poly):
    return min(_seg_dist(p, poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly)))


class Plane:
    """Projection of a loop onto its best-fit plane; horizontal loops use world X/Y so tile grids line up."""

    def __init__(self, W, facing=None):
        n = Vector()
        for i in range(len(W)):
            a, b = W[i], W[(i + 1) % len(W)]
            n.x += (a.y - b.y) * (a.z + b.z)
            n.y += (a.z - b.z) * (a.x + b.x)
            n.z += (a.x - b.x) * (a.y + b.y)
        if n.length < 1e-12:
            n = UP.copy()
        n.normalize()
        if facing is not None and n.dot(facing) < 0:
            n = -n
        self.normal = n
        self.origin = sum(W, Vector()) / len(W)
        if abs(n.z) > 0.9:
            self.u = Vector((1, 0, 0)) if n.z > 0 else Vector((-1, 0, 0))
            self.v = Vector((0, 1, 0))
            self.world_aligned = True
        else:
            u = UP.cross(n) if abs(n.z) < 0.99 else Vector((1, 0, 0))
            self.u = u.normalized()
            self.v = n.cross(self.u).normalized()
            self.world_aligned = False

    def to2(self, p):
        d = p - self.origin if not self.world_aligned else p
        return (d.dot(self.u), d.dot(self.v))

    def height(self, p):
        return (p - self.origin).dot(self.normal)

    def to3(self, xy, h):
        if self.world_aligned:
            x = self.u.x * xy[0]
            y = xy[1]
            n, o = self.normal, self.origin
            z = o.z - (n.x * (x - o.x) + n.y * (y - o.y)) / n.z      # on the plane, straight above (x, y)
            return Vector((x, y, z)) + n * h
        return self.origin + self.u * xy[0] + self.v * xy[1] + self.normal * h


# ---------------------------------------------------------------------------
# Grid (Coons patch) fill
# ---------------------------------------------------------------------------

def _turns(P2):
    N = len(P2)
    out = []
    for i in range(N):
        ax, ay = P2[i - 1]
        bx, by = P2[i]
        cx, cy = P2[(i + 1) % N]
        d1 = (bx - ax, by - ay)
        d2 = (cx - bx, cy - by)
        l1, l2 = math.hypot(*d1), math.hypot(*d2)
        if l1 < 1e-12 or l2 < 1e-12:
            out.append(0.0)
            continue
        cross = d1[0] * d2[1] - d1[1] * d2[0]
        dot = d1[0] * d2[0] + d1[1] * d2[1]
        out.append(math.atan2(cross, dot))     # positive = left turn (convex corner on a CCW loop)
    return out


def coons_candidates(P2, limit=24):
    """(score, a, b, k) for corner layouts of an even loop, best first."""
    N = len(P2)
    turns = _turns(P2)
    lens = [math.hypot(P2[(i + 1) % N][0] - P2[i][0], P2[(i + 1) % N][1] - P2[i][1]) for i in range(N)]
    starts = sorted(range(N), key=lambda i: -turns[i])[:max(4, min(N, limit))]
    out = []
    half = N // 2
    for a in range(1, half):
        b = half - a
        for k in starts:
            idx = [k, (k + a) % N, (k + a + b) % N, (k + 2 * a + b) % N]
            turn = sum(max(0.0, turns[i]) for i in idx)
            sides = []
            for s, cnt in zip(idx, (a, b, a, b)):
                sides.append(sum(lens[(s + j) % N] for j in range(cnt)) / cnt)
            r = ((sides[0] + sides[2]) / 2) / max((sides[1] + sides[3]) / 2, 1e-12)
            out.append((turn - 0.5 * abs(math.log(max(r, 1e-9))), a, b, k))
    out.sort(key=lambda x: -x[0])
    return out


def coons_grid(L, a, b, k):
    """Grid of boundary items G[i][j] (i 0..a, j 0..b); interior entries None. L is a cyclic list."""
    N = len(L)
    G = [[None] * (b + 1) for _ in range(a + 1)]
    for i in range(a + 1):
        G[i][0] = L[(k + i) % N]
        G[i][b] = L[(k + 2 * a + b - i) % N]
    for j in range(b + 1):
        G[a][j] = L[(k + a + j) % N]
        G[0][j] = L[(k + N - j) % N]
    return G


def coons_point(G, i, j, a, b, get):
    u, v = i / a, j / b
    c00, ca0, c0b, cab = get(G[0][0]), get(G[a][0]), get(G[0][b]), get(G[a][b])
    return ((1 - v) * get(G[i][0]) + v * get(G[i][b]) + (1 - u) * get(G[0][j]) + u * get(G[a][j])
            - ((1 - u) * (1 - v) * c00 + u * (1 - v) * ca0 + (1 - u) * v * c0b + u * v * cab))


def _coons_positions(P2, a, b, k):
    """pos[i][j]: the 2D Coons grid's points (the loop's own on its border)."""
    G = coons_grid(list(range(len(P2))), a, b, k)
    V2 = [Vector(p) for p in P2]
    pos = [[None] * (b + 1) for _ in range(a + 1)]
    for i in range(a + 1):
        for j in range(b + 1):
            if G[i][j] is not None:
                pos[i][j] = V2[G[i][j]]
    for i in range(1, a):
        for j in range(1, b):
            pos[i][j] = coons_point(G, i, j, a, b, lambda x: V2[x])
    return pos


def grid_quality(P2, a, b, k, pos=None):
    """(mean corner deviation from 90 degrees, 90th percentile edge aspect) of the 2D grid. `pos`: its points, when
    already worked out (_coons_positions)."""
    pos = pos or _coons_positions(P2, a, b, k)
    devs, aspects = [], []
    for i in range(a):
        for j in range(b):
            q = [pos[i][j], pos[i + 1][j], pos[i + 1][j + 1], pos[i][j + 1]]
            worst = 0.0
            for c in range(4):
                u, w = q[c - 1] - q[c], q[(c + 1) % 4] - q[c]
                if u.length < 1e-12 or w.length < 1e-12:
                    worst = 90.0
                    continue
                worst = max(worst, abs(math.degrees(u.angle(w)) - 90.0))
            devs.append(worst)
            lens = [(q[(c + 1) % 4] - q[c]).length for c in range(4)]
            aspects.append(max(lens) / max(min(lens), 1e-12))
    aspects.sort()
    return sum(devs) / len(devs), aspects[int(0.9 * (len(aspects) - 1))]


# Auto keeps a clean grid only when it is about this good; otherwise the tile grid is used
GRID_MAX_SKEW = 45.0        # mean worst-corner deviation from square, degrees (a circle grid is ~30)
GRID_MAX_ASPECT = 2.6       # 90th percentile longest/shortest edge (rulebook rule 34: 2.5)
# Quad Fill round holes skips its finer-grid held try where that grid's lattice over the patch has more cells than this
FINER_CELLS = 40000


def best_grid(P2, shift=0, strict=False):
    """(a, b, k, skew, aspect) of the best-shaped valid grid, or None. strict: Auto's quality bar."""
    scored = []
    for _s, a, b, k in coons_candidates(P2)[:60]:
        pos = _coons_positions(P2, a, b, k)
        if grid_valid(P2, a, b, k, pos):
            skew, aspect = grid_quality(P2, a, b, k, pos)
            scored.append((skew + 10.0 * math.log(max(aspect, 1.0)), a, b, k, skew, aspect))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0])
    if strict:
        scored = [x for x in scored if x[4] <= GRID_MAX_SKEW and x[5] <= GRID_MAX_ASPECT]
        if not scored:
            return None
    pick = scored[min(shift, len(scored) - 1)]
    return pick[1:]


def grid_valid(P2, a, b, k, pos=None):
    """Every quad of the 2D Coons grid winds the loop's way with real area (no folds). `pos`: as grid_quality."""
    pos = pos or _coons_positions(P2, a, b, k)
    total = abs(_area2(P2)) or 1.0
    sign = None
    for i in range(a):
        for j in range(b):
            q = [pos[i][j], pos[i + 1][j], pos[i + 1][j + 1], pos[i][j + 1]]
            ar = _area2([(p.x, p.y) for p in q])
            if abs(ar) < 1e-6 * total:
                return False
            s = ar > 0
            if sign is None:
                sign = s
            elif s != sign:
                return False
            # each corner of the quad must turn the same way (convex enough)
            for c in range(4):
                p0, p1, p2 = q[c - 1], q[c], q[(c + 1) % 4]
                cr = (p1.x - p0.x) * (p2.y - p1.y) - (p1.y - p0.y) * (p2.x - p1.x)
                if (cr > 0) != s and abs(cr) > 1e-9 * total:
                    return False
    return True


def fill_grid(paint, ob, loop, plane, a, b, k, role, example):
    M = ob.matrix_world
    inv = M.inverted_safe()
    W = {v: M @ v.co for v in loop}
    G = coons_grid(loop, a, b, k)
    for i in range(1, a):
        for j in range(1, b):
            p = coons_point(G, i, j, a, b, lambda v: W[v] if not isinstance(v, Vector) else v)
            G[i][j] = paint.bm.verts.new(inv @ p)
            W[G[i][j]] = p
    faces = []
    for i in range(a):
        for j in range(b):
            q = [G[i][j], G[i + 1][j], G[i + 1][j + 1], G[i][j + 1]]
            f = paint.face(q, role, example, 1.0, _uvs(paint, plane, [W[v] for v in q]))
            if f is not None:
                faces.append(f)
    return faces


def _uvs(paint, plane, pts):
    if plane.world_aligned:
        return paint.flat_uvs(pts)
    return [(plane.to2(p)[0] / paint.tile, plane.to2(p)[1] / paint.tile) for p in pts]


# ---------------------------------------------------------------------------
# Tile grid with a blended border
# ---------------------------------------------------------------------------

def _seg_hits_box(a, b, x0, y0, x1, y1):
    """Whether the segment a-b meets the closed box [x0, x1] x [y0, y1] (Liang-Barsky clip)."""
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-15:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True


def _cells_cut(P2, cell, offset, i0, i1, j0, j1):
    """The cells an outline edge passes through: a notch narrower than a cell can reach in between its corners and
    past them all without covering its centre, and its quad then laid over the faces beyond the outline (Quad Fill on
    big n-gons refused with faces lying on others or passing through them)."""
    cut = set()
    n = len(P2)
    for k in range(n):
        a, b = P2[k], P2[(k + 1) % n]
        ia = max(i0, math.floor((min(a[0], b[0]) - offset[0]) / cell))
        ib = min(i1 - 1, math.floor((max(a[0], b[0]) - offset[0]) / cell))
        ja = max(j0, math.floor((min(a[1], b[1]) - offset[1]) / cell))
        jb = min(j1 - 1, math.floor((max(a[1], b[1]) - offset[1]) / cell))
        for i in range(ia, ib + 1):
            for j in range(ja, jb + 1):
                if (i, j) not in cut:
                    x0, y0 = i * cell + offset[0], j * cell + offset[1]
                    if _seg_hits_box(a, b, x0, y0, x0 + cell, y0 + cell):
                        cut.add((i, j))
    return cut


def _cells_inside(P2, cell, margin, offset=(0.0, 0.0), holes=()):
    """The lattice cells inside the outline P2 and outside every hole, each corner `margin` or more from them all."""
    xs = [p[0] - offset[0] for p in P2]
    ys = [p[1] - offset[1] for p in P2]
    i0, i1 = math.floor(min(xs) / cell), math.ceil(max(xs) / cell)
    j0, j1 = math.floor(min(ys) / cell), math.ceil(max(ys) / cell)
    ok_pt = {}

    def good(i, j):
        if (i, j) not in ok_pt:
            p = (i * cell + offset[0], j * cell + offset[1])
            ok = _inside(p, P2) and _poly_dist(p, P2) >= margin
            # a hole and its edge are kept clear as the outline is
            ok_pt[(i, j)] = ok and not any(_inside(p, h) or _poly_dist(p, h) < margin for h in holes)
        return ok_pt[(i, j)]

    cells = set()
    if (i1 - i0) * (j1 - j0) > 250000:
        return cells
    cut = _cells_cut(P2, cell, offset, i0, i1, j0, j1)
    for h in holes:
        cut |= _cells_cut(h, cell, offset, i0, i1, j0, j1)
    for i in range(i0, i1):
        for j in range(j0, j1):
            if (i, j) in cut:
                continue
            if good(i, j) and good(i + 1, j) and good(i + 1, j + 1) and good(i, j + 1):
                c = ((i + .5) * cell + offset[0], (j + .5) * cell + offset[1])
                if _inside(c, P2) and not any(_inside(c, h) for h in holes):
                    cells.add((i, j))
    return cells


def _seg_cuts_cell(a, b, x0, y0, x1, y1, own, eps):
    """Whether the outline edge a-b cuts the cell [x0, x1] x [y0, y1] for a fill round holes: it passes through the
    cell's inside, touches a side between its corners (a T-junction there), or lies along a side other than as that
    whole side between two of the outline's own corners. `own(p)`: p is a cell corner that is an outline corner.
    The cell is grown by `eps` first: a rim edge on a lattice line lies a rounding hair off it (corners stored in single
    precision against a lattice worked out in double), and missed it a cell's side then ran over a rim corner."""
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] - (x0 - eps)), (dx, (x1 + eps) - a[0]), (-dy, a[1] - (y0 - eps)), (dy, (y1 + eps) - a[1])):
        if abs(p) < 1e-15:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    p0 = (a[0] + dx * t0, a[1] + dy * t0)
    p1 = (a[0] + dx * t1, a[1] + dy * t1)
    if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) <= 4 * eps:
        # touching at one point (a hair of edge, with the grown cell): only at an outline corner
        return not own(((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2))
    mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
    if x0 + eps < mx < x1 - eps and y0 + eps < my < y1 - eps:
        return True
    return not (own(a) and own(b))                  # along a side: the whole side, from corner to corner


def _row_inside(loops, y, xs):
    """For each x in `xs` (ascending), whether (x, y) lies inside an odd number of `loops`: _inside's test, for a
    whole row of points at once (inside the outline and in no hole, for an outline with holes inside it)."""
    import bisect
    cross = []
    for poly in loops:
        n = len(poly)
        for i in range(n):
            x0, y0 = poly[i]
            x1, y1 = poly[(i + 1) % n]
            if (y0 > y) != (y1 > y):
                cross.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
    cross.sort()
    return [(len(cross) - bisect.bisect_right(cross, x)) % 2 == 1 for x in xs]


def _cells_round_holes(P2, holes, cell, margin, offset, eps):
    """The lattice cells inside the outline P2 and outside every hole, for a fill round holes. As _cells_inside, but a
    cell's corner may be one of the outlines' own corners and its side one of their edges, so a patch that lies on the
    lattice is filled with its own tiles. Returns (cells, {lattice point: (loop number, index)} of those corners)."""
    loops = [P2] + list(holes)
    xs = [p[0] - offset[0] for p in P2]
    ys = [p[1] - offset[1] for p in P2]
    i0, i1 = math.floor(min(xs) / cell), math.ceil(max(xs) / cell)
    j0, j1 = math.floor(min(ys) / cell), math.ceil(max(ys) / cell)
    if (i1 - i0) * (j1 - j0) > 250000:
        return set(), {}
    snap = {}
    for n, loop in enumerate(loops):
        for k, p in enumerate(loop):
            i, j = round((p[0] - offset[0]) / cell), round((p[1] - offset[1]) / cell)
            if abs(i * cell + offset[0] - p[0]) <= eps and abs(j * cell + offset[1] - p[1]) <= eps:
                snap.setdefault((i, j), (n, k))

    def own(p):
        i, j = round((p[0] - offset[0]) / cell), round((p[1] - offset[1]) / cell)
        hit = snap.get((i, j))
        return hit is not None and math.hypot(*(loops[hit[0]][hit[1]][c] - p[c] for c in (0, 1))) <= 2 * eps

    # every outline edge in the lattice cells its box (grown by the margin) covers: a lattice point nearer an edge
    # than the margin finds it among its own cell's (the margin is under a cell), instead of measuring every edge
    near = {}
    for loop in loops:
        n = len(loop)
        for k in range(n):
            a, b = loop[k], loop[(k + 1) % n]
            for i in range(math.floor((min(a[0], b[0]) - margin - offset[0]) / cell),
                           math.floor((max(a[0], b[0]) + margin - offset[0]) / cell) + 1):
                for j in range(math.floor((min(a[1], b[1]) - margin - offset[1]) / cell),
                               math.floor((max(a[1], b[1]) + margin - offset[1]) / cell) + 1):
                    near.setdefault((i, j), []).append((a, b))
    # inside the outline and in no hole, a lattice row at a time
    cols = [i * cell + offset[0] for i in range(i0, i1 + 1)]
    inside = {j: _row_inside(loops, j * cell + offset[1], cols) for j in range(j0, j1 + 1)}
    mids = [(i + .5) * cell + offset[0] for i in range(i0, i1)]
    centre_in = {j: _row_inside(loops, (j + .5) * cell + offset[1], mids) for j in range(j0, j1)}

    def good(i, j):
        if (i, j) in snap:
            return True
        if not inside[j][i - i0]:
            return False
        p = (i * cell + offset[0], j * cell + offset[1])
        key = (math.floor((p[0] - offset[0]) / cell), math.floor((p[1] - offset[1]) / cell))
        return all(_seg_dist(p, a, b) >= margin for a, b in near.get(key, ()))

    ok_pt = {}
    cut = set()
    pad = 2 * eps / cell
    for loop in loops:
        n = len(loop)
        for k in range(n):
            a, b = loop[k], loop[(k + 1) % n]
            ia = max(i0, math.floor((min(a[0], b[0]) - offset[0]) / cell - pad))
            ib = min(i1 - 1, math.floor((max(a[0], b[0]) - offset[0]) / cell + pad))
            ja = max(j0, math.floor((min(a[1], b[1]) - offset[1]) / cell - pad))
            jb = min(j1 - 1, math.floor((max(a[1], b[1]) - offset[1]) / cell + pad))
            for i in range(ia, ib + 1):
                for j in range(ja, jb + 1):
                    if (i, j) not in cut:
                        x0, y0 = i * cell + offset[0], j * cell + offset[1]
                        if _seg_cuts_cell(a, b, x0, y0, x0 + cell, y0 + cell, own, eps):
                            cut.add((i, j))
    cells = set()
    for i in range(i0, i1):
        for j in range(j0, j1):
            if (i, j) in cut or not centre_in[j][i - i0]:
                continue
            corners = ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1))
            for c in corners:
                if c not in ok_pt:
                    ok_pt[c] = good(*c)
            if all(ok_pt[c] for c in corners):
                cells.add((i, j))
    return cells, snap


def _largest_component(cells):
    cells = set(cells)
    best = set()
    while cells:
        seed = cells.pop()
        comp, stack = {seed}, [seed]
        while stack:
            i, j = stack.pop()
            for n in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if n in cells:
                    cells.remove(n)
                    comp.add(n)
                    stack.append(n)
        if len(comp) > len(best):
            best = comp
    return best


def _remove_pinches(cells):
    """Drop cells so no lattice vertex is shared only by two diagonal cells (the outline must be simple)."""
    changed = True
    while changed and cells:
        changed = False
        corners = {}
        for (i, j) in cells:
            for c in ((i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)):
                corners.setdefault(c, []).append((i, j))
        for (x, y), owners in corners.items():
            if len(owners) == 2:
                (a, b) = owners
                if a[0] != b[0] and a[1] != b[1]:          # diagonal pair
                    def nb(c):
                        return sum((c[0] + dx, c[1] + dy) in cells for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))
                    cells.discard(min(owners, key=nb))
                    changed = True
                    break
        if changed:
            cells = _largest_component(cells)
    return cells


def _cell_outline(cells):
    """CCW outline of a pinch-free, hole-free cell set, as lattice points (i, j)."""
    nxt = {}
    for (i, j) in cells:
        for a, b in (((i, j), (i + 1, j)), ((i + 1, j), (i + 1, j + 1)),
                     ((i + 1, j + 1), (i, j + 1)), ((i, j + 1), (i, j))):
            if (b, a) in nxt.get(b, {}) or nxt.get(b, {}).get(a):
                pass
            nxt.setdefault(a, {})[b] = True
    directed = set()
    for a, outs in nxt.items():
        for b in outs:
            directed.add((a, b))
    boundary = {(a, b) for (a, b) in directed if (b, a) not in directed}
    follow = {}
    for a, b in boundary:
        follow.setdefault(a, []).append(b)
    if not boundary or any(len(v) != 1 for v in follow.values()):
        return None
    start = min(follow)
    loop = [start]
    cur = follow[start][0]
    while cur != start:
        loop.append(cur)
        cur = follow[cur][0]
        if len(loop) > len(boundary) + 1:
            return None
    if len(loop) != len(boundary):
        return None                      # more than one outline: holes
    return loop


def _cell_outlines(cells):
    """Every outline of a pinch-free cell set as lattice points (i, j): the outer one counter-clockwise, the edge of
    each hole in it clockwise. None when they are not simple loops."""
    directed = set()
    for (i, j) in cells:
        directed.update((((i, j), (i + 1, j)), ((i + 1, j), (i + 1, j + 1)),
                         ((i + 1, j + 1), (i, j + 1)), ((i, j + 1), (i, j))))
    follow = {}
    for a, b in directed:
        if (b, a) not in directed:
            follow.setdefault(a, []).append(b)
    if not follow or any(len(v) != 1 for v in follow.values()):
        return None
    loops, left = [], set(follow)
    while left:
        start = min(left)
        loop, cur = [start], follow[start][0]
        left.discard(start)
        while cur != start:
            if cur not in left:
                return None
            loop.append(cur)
            left.discard(cur)
            cur = follow[cur][0]
        loops.append(loop)
    return loops


def _join_in_world(bm, tris, matrix):
    """E.join_tris on `tris` judged in world space (a stretched or mirrored object would pair other triangles)."""
    return E.join_tris(bm, tris, matrix=matrix, **E.JOIN_LIMITS['fill'])


def fill_tiles(paint, ob, loop, plane, cell, role, example, cdt_epsilon=1e-9, holes=(), with_cells=True, frame=False,
               found=None):
    """Tile-aligned quads inside, a border band of quads (and a few triangles) to the outline. `holes`: vertex loops
    inside the outline, left open (or as they are) with the band welded round each. `with_cells` False: the band alone,
    no new vertex (the outline's and holes' own triangles joined into quads). `frame`: triangulate inside a frame
    round the outline, as round holes (Border Rows' middle, whose outline runs straight through many points). `found`:
    (cells, offset) already worked out for an outline with no holes (fill_stitched's)."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    W = [M @ v.co for v in loop]
    P2 = [plane.to2(p) for p in W]
    if _area2(P2) < 0:
        raise ValueError('outline winding')
    HW = [[M @ v.co for v in h] for h in holes]
    H2 = [[plane.to2(p) for p in w] for w in HW]
    H = [plane.height(p) for p in W] + [plane.height(p) for w in HW for p in w]
    # the tile lattice, or the lattice shifted half a tile, whichever fits more whole cells
    best = (set(), (0.0, 0.0), {})
    if found is not None and not holes:
        best, with_cells = (found[0], found[1], {}), False
    for off in ((0.0, 0.0), (0.5, 0.0), (0.0, 0.5), (0.5, 0.5)) if with_cells else ():
        o = (off[0] * cell, off[1] * cell)
        if holes:
            # a corner of the outline (or of a hole) on the lattice is a cell's corner too: a patch on the tiles keeps
            # its own tiles
            found, snap = _cells_round_holes(P2, H2, cell, 0.45 * cell, o, 1e-4 * cell)
            c = _remove_pinches(_largest_component(found))
        else:
            c, snap = _remove_pinches(_largest_component(_cells_inside(P2, cell, 0.45 * cell, o))), {}
        if len(c) > len(best[0]):
            best = (c, o, snap)
    cells, offset, snap = best
    if holes:
        # round a hole the cells may make a ring: its outer and inner outlines both border the band
        outlines = _cell_outlines(cells) if cells else None
    else:
        outline = _cell_outline(cells) if cells else None
        outlines = [outline] if outline else None
    own_v = [list(loop)] + [list(h) for h in holes]
    own_2 = [P2] + H2
    bm = paint.bm
    lattice = {}
    faces = []
    mean_h = sum(H) / len(H)
    if outlines:
        for (i, j) in cells:
            for c in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)):
                if c not in lattice:
                    if c in snap:
                        lattice[c] = own_v[snap[c][0]][snap[c][1]]
                        continue
                    lattice[c] = bm.verts.new(inv @ plane.to3((c[0] * cell + offset[0], c[1] * cell + offset[1]), mean_h))
        for (i, j) in sorted(cells):
            q = [lattice[(i, j)], lattice[(i + 1, j)], lattice[(i + 1, j + 1)], lattice[(i, j + 1)]]
            f = paint.face(q, role, example, 1.0, _uvs(paint, plane, [M @ v.co for v in q]))
            if f is not None:
                faces.append(f)
        inner2 = [[own_2[snap[c][0]][snap[c][1]] if c in snap else (c[0] * cell + offset[0], c[1] * cell + offset[1])
                   for c in ol] for ol in outlines]
        inner_v = [lattice[c] for ol in outlines for c in ol]
    else:
        inner2, inner_v = [], []
    # band: constrained triangulation between the outline (and holes) and the lattice outline
    rings = [P2] + H2 + inner2
    pts = [Vector(p) for ring in rings for p in ring]
    edges, n = [], 0
    for ring in rings:
        m = len(ring)
        edges += [(n + i, n + (i + 1) % m) for i in range(m)]
        n += m
    verts_all = list(loop) + [v for h in holes for v in h] + inner_v
    framed, frame = frame, 0
    if holes or framed:
        # a frame well outside the outline, so the outline is not the triangulation's own edge (its hull): there three
        # border points in a line, the middle one a rounding hair outside, made a sliver with no area and a T-junction
        # (an outline split at the middle of its edges). Nothing is kept outside the outline.
        xs, ys = [p[0] for p in P2], [p[1] for p in P2]
        r = max(max(xs) - min(xs), max(ys) - min(ys), cell)
        pts += [Vector((min(xs) - r, min(ys) - r)), Vector((max(xs) + r, min(ys) - r)),
                Vector((max(xs) + r, max(ys) + r)), Vector((min(xs) - r, max(ys) + r))]
        frame = 4
    res = delaunay_2d_cdt(pts, edges, [], 0, cdt_epsilon * max(cell, 1e-9), True)
    out_v, _e, out_f, orig_v, _oe, _of = res
    mapping = []
    for i, ids in enumerate(orig_v):
        mine = [x for x in ids if x < len(verts_all)]
        if not mine and frame and ids and all(x >= len(verts_all) for x in ids):
            mapping.append(None)                    # a frame corner: only in faces outside the outline
            continue
        # two different border corners on one point seen square on (a step straight up, a slit doubling back, an
        # unwelded pair) would be filled as one, and the other's edges left with no face: a crack
        if not mine or len({verts_all[x] for x in mine}) > 1:
            raise ValueError('Seen square on, this outline folds over itself (it is too bent to lie flat as one sheet, '
                             'or it really crosses itself): split it into flatter parts, or fill the faces it came from '
                             'in parts')
        mapping.append(verts_all[mine[0]])
    tris = []
    for f in out_f:
        c = Vector((sum(out_v[i].x for i in f) / 3, sum(out_v[i].y for i in f) / 3))
        if not _inside((c.x, c.y), P2):
            continue
        if any(_inside((c.x, c.y), h) for h in H2):
            continue
        if inner2 and sum(_inside((c.x, c.y), ring) for ring in inner2) % 2:
            continue                    # inside the cells (within their outer outline, not in a hole of theirs)
        vs = [mapping[i] for i in f]
        if None in vs:
            continue
        a2 = _area2([tuple(out_v[i]) for i in f])
        if a2 < 0:
            vs.reverse()
        t = paint.face(vs, role, example, 1.0, _uvs(paint, plane, [M @ v.co for v in vs]))
        if t is not None:
            tris.append(t)
    if tris:
        quads, left = _join_in_world(bm, tris, M)
        band = quads + [f for f in left if f not in quads]
    else:
        band = []
    # heights: a smooth membrane between the outline's heights (planar outlines stay planar)
    inside_v = [v for c, v in lattice.items() if c not in snap]
    if inside_v and (max(H) - min(H)) > 1e-6 * cell:
        h = {v: plane.height(M @ v.co) for v in inside_v}
        fixed = {v: plane.height(M @ v.co) for v in list(loop) + [u for hole in holes for u in hole]}
        nb = {v: [e.other_vert(v) for e in v.link_edges] for v in inside_v}
        for _ in range(200):
            for v in inside_v:
                ns = nb[v]
                if ns:
                    h[v] = sum(h.get(x, fixed.get(x, mean_h)) for x in ns) / len(ns)
        for v in inside_v:
            p = M @ v.co
            v.co = inv @ (p + plane.normal * (h[v] - plane.height(p)))
    return [f for f in faces + band if f.is_valid]


# ---------------------------------------------------------------------------
# Rings round a hole (Clean Grid and Auto, round one hole)
# ---------------------------------------------------------------------------

def _ring_rows(Po, Ph, s, K):
    """rows[k][i] in 2D: row 0 the outline, row K the hole (its corner i + s against the outline's corner i), the rows
    between on straight spokes."""
    N = len(Po)
    a = [Vector(p) for p in Po]
    b = [Vector(Ph[(i + s) % N]) for i in range(N)]
    return [a] + [[a[i].lerp(b[i], k / K) for i in range(N)] for k in range(1, K)] + [b]


def rings_quality(Po, Ph, s, K):
    """(mean worst-corner deviation from square, 90th percentile edge aspect) of K rings of quads between the outline
    Po and the hole Ph (both counter-clockwise, as many corners), or None when a quad folds or has a reflex corner."""
    rows = _ring_rows(Po, Ph, s, K)
    N = len(Po)
    total = abs(_area2(Po)) or 1.0
    devs, aspects = [], []
    for k in range(K):
        for i in range(N):
            q = [rows[k][i], rows[k][(i + 1) % N], rows[k + 1][(i + 1) % N], rows[k + 1][i]]
            if _area2([(p.x, p.y) for p in q]) < 1e-6 * total:
                return None
            worst = 0.0
            for c in range(4):
                p0, p1, p2 = q[c - 1], q[c], q[(c + 1) % 4]
                if (p1.x - p0.x) * (p2.y - p1.y) - (p1.y - p0.y) * (p2.x - p1.x) < -1e-9 * total:
                    return None
                u, w = p0 - p1, p2 - p1
                if u.length < 1e-12 or w.length < 1e-12:
                    return None
                worst = max(worst, abs(math.degrees(u.angle(w)) - 90.0))
            devs.append(worst)
            lens = [(q[(c + 1) % 4] - q[c]).length for c in range(4)]
            aspects.append(max(lens) / max(min(lens), 1e-12))
    aspects.sort()
    return sum(devs) / len(devs), aspects[int(0.9 * (len(aspects) - 1))]


def best_rings(Po, Ph, shift=0, strict=False, limit=24):
    """(s, K, skew, aspect) of the best-shaped rings of quads from the outline Po to the hole Ph, or None. Both
    counter-clockwise with as many corners; s turns the hole against the outline (the nearest turns are tried), K is
    the number of rings, as many as keep the quads near square. strict: Auto's quality bar."""
    N = len(Po)
    if len(Ph) != N or N < 3:
        return None
    lens = [math.hypot(P[(i + 1) % N][0] - P[i][0], P[(i + 1) % N][1] - P[i][1]) for P in (Po, Ph) for i in range(N)]
    edge = sum(lens) / len(lens)
    if edge < 1e-12:
        return None
    def spoke(s, rows):
        return sum(math.hypot(Po[i][0] - Ph[(i + s) % N][0], Po[i][1] - Ph[(i + s) % N][1]) for i in rows) / len(rows)
    every = range(N)
    if N > 96:
        # a long ring: judge each turn by eight spokes first, then only the nearest turns by all of them
        probe = [k * N // 8 for k in range(8)]
        every = sorted(every, key=lambda s: (spoke(s, probe), s))[:3 * limit]
    spokes = {s: spoke(s, range(N)) for s in every}
    # equal turns (a regular ring) are a tie: settle it by position in the loop, not by rounding noise from the
    # object's transform, so a moved or rotated piece fills the same way
    unit = max(spokes.values()) or 1.0
    turns = sorted(spokes, key=lambda s: (round(spokes[s] / unit, 6), s))[:limit]
    scored = []
    for s in turns:
        K = max(1, int(round(spokes[s] / edge)))
        q = rings_quality(Po, Ph, s, K)
        if q is not None:
            scored.append((round(q[0] + 10.0 * math.log(max(q[1], 1.0)), 6), s, K, q[0], q[1]))
    if strict:
        scored = [x for x in scored if x[3] <= GRID_MAX_SKEW and x[4] <= GRID_MAX_ASPECT]
    if not scored:
        return None
    scored.sort(key=lambda x: (x[0], x[1]))
    return scored[min(shift, len(scored) - 1)][1:]


def rings_fit(ob, loop, hole, facing=None, shift=0, strict=False):
    """Whether rings of quads fit between the outline `loop` and one `hole` as they are. Quad Fill asks before it adds
    border vertices: on an open outline round a closed hole (a plaza's rim) they would leave the two counts unequal."""
    if len(loop) != len(hole) or len(loop) < 3:
        return False
    M = ob.matrix_world
    W = [M @ v.co for v in loop]
    plane = Plane(W, facing if facing is not None and facing.length > 1e-9 else None)
    Po = [plane.to2(p) for p in W]
    Ph = [plane.to2(M @ v.co) for v in hole]
    if _area2(Po) < 0:
        Po.reverse()
    if _area2(Ph) < 0:
        Ph.reverse()
    return best_rings(Po, Ph, shift, strict) is not None


def fill_rings(paint, ob, loop, hole, plane, s, K, role, example):
    """K rings of quads from the outline `loop` to `hole` (both counter-clockwise seen from the plane's side, as many
    corners), on straight spokes from outline corner i to hole corner i + s, welded to both."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    N = len(loop)
    Wo = [M @ v.co for v in loop]
    Wh = [M @ hole[(i + s) % N].co for i in range(N)]
    W = {}
    rows = [list(loop)]
    for k in range(1, K):
        row = []
        for i in range(N):
            p = Wo[i].lerp(Wh[i], k / K)
            v = paint.bm.verts.new(inv @ p)
            W[v] = p
            row.append(v)
        rows.append(row)
    rows.append([hole[(i + s) % N] for i in range(N)])
    W.update({v: p for v, p in zip(loop, Wo)})
    W.update({v: p for v, p in zip(rows[-1], Wh)})
    faces = []
    for k in range(K):
        for i in range(N):
            q = [rows[k][i], rows[k][(i + 1) % N], rows[k + 1][(i + 1) % N], rows[k + 1][i]]
            f = paint.face(q, role, example, 1.0, _uvs(paint, plane, [W[v] for v in q]))
            if f is not None:
                faces.append(f)
    return faces


# ---------------------------------------------------------------------------
# Border Rows: a row of quads along the outline and out from each hole, then a grid in the middle
# ---------------------------------------------------------------------------

ROW_CORNER_TURN = 60.0      # degrees: a convex corner turning more than this gets a corner quad where one fits
ROW_FAN_TURN = 60.0         # a reflex corner turning more than this gets a fan of corner quads round it
ROW_FAN_TWO = 125.0         # and past this a fan of two
ROW_MITRE_TURN = 132.0      # past this a mitred row point runs too far from its corner: that corner keeps no row
ROW_MIN_QUAD = 20.0         # the smallest corner a row quad may have, degrees
ROW_MAX_QUAD = 170.0        # and the largest (a corner nearer straight is a T-junction in the game)
ROW_MIN_TRI = 12.0
ROW_STRAIGHT = 178.0        # a clean grid with a corner over this has three corners in a line; it is not used (a
                            # round plaza's grid has 171-degree corners where its sides bend, so not ROW_MAX_QUAD)
ROW_CLEAR = 0.75            # a row point keeps this many row depths from every boundary edge but its own
ROW_MEET_JOIN = 0.45        # rows meeting halfway share a point where theirs are this many row depths apart or less
ROW_ACROSS = 1.5            # and this many beyond itself from the boundary straight across (the rows facing it)


def _cross2(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _seg_seg_dist(a, b, c, d, reach=None):
    """Distance between the segments a-b and c-d (0 where they cross). `reach`: any distance over it may come back
    as just over it (their boxes are further apart than that)."""
    if reach is not None and (min(a[0], b[0]) - max(c[0], d[0]) > reach or min(c[0], d[0]) - max(a[0], b[0]) > reach
                              or min(a[1], b[1]) - max(c[1], d[1]) > reach
                              or min(c[1], d[1]) - max(a[1], b[1]) > reach):
        return 2.0 * reach + 1e-12
    if (_cross2(c, d, a) > 0) != (_cross2(c, d, b) > 0) and (_cross2(a, b, c) > 0) != (_cross2(a, b, d) > 0):
        return 0.0
    return min(_seg_dist(a, c, d), _seg_dist(b, c, d), _seg_dist(c, a, b), _seg_dist(d, a, b))


class _Cells:
    """Items by the square cells their boxes cover, for Border Rows' near, crossing and inside tests."""

    def __init__(self, size):
        self.size, self.cells = size, {}

    def _keys(self, pts, pad):
        s = self.size
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        j0, j1 = math.floor((min(ys) - pad) / s), math.floor((max(ys) + pad) / s) + 1
        return [(i, j) for i in range(math.floor((min(xs) - pad) / s), math.floor((max(xs) + pad) / s) + 1)
                for j in range(j0, j1)]

    def add(self, item, pts):
        for k in self._keys(pts, 0.0):
            self.cells.setdefault(k, []).append(item)

    def near(self, pts, pad):
        out = {}
        for k in self._keys(pts, pad):
            for item in self.cells.get(k, ()):
                out[item] = True
        return out


def _angles_ok(Q, low, high):
    """Whether the 2D polygon Q winds counter-clockwise with every corner between `low` and `high` degrees."""
    n = len(Q)
    if _area2(Q) <= 0:
        return False
    for c in range(n):
        p0, p1, p2 = Q[c - 1], Q[c], Q[(c + 1) % n]
        if _cross2(p0, p1, p2) <= 0:
            return False
        ux, uy, wx, wy = p0[0] - p1[0], p0[1] - p1[1], p2[0] - p1[0], p2[1] - p1[1]
        lu, lw = math.hypot(ux, uy), math.hypot(wx, wy)
        if lu < 1e-12 or lw < 1e-12:
            return False
        a = math.degrees(math.acos(max(-1.0, min(1.0, (ux * wx + uy * wy) / (lu * lw)))))
        if a < low or a > high:
            return False
    return True


def _row_caps(P, rings, depth, eps):
    """(rings, caps): the quads cut off the end of every strip one row wide first (two convex corners side by side,
    near square, nothing inside or across), each ring without their two corners. A strip is eaten a quad at a time
    from its end, so a floor one tile wide keeps its own tiles."""
    rings = [list(ring) for ring in rings]
    caps = []
    edges = [(ring[i], ring[(i + 1) % len(ring)]) for ring in rings for i in range(len(ring))]
    gone = set()
    while True:
        best = None
        for r, ring in enumerate(rings):
            n = len(ring)
            if n < 6:
                continue
            for i in range(n):
                b1, c1, c2, b2 = ring[i - 1], ring[i], ring[(i + 1) % n], ring[(i + 2) % n]
                Q = [tuple(P[k]) for k in (b1, c1, c2, b2)]
                if len({b1, c1, c2, b2}) < 4 or not _angles_ok(Q, 55.0, 125.0):
                    continue
                sides = [math.dist(Q[k], Q[(k + 1) % 4]) for k in range(4)]
                if not all(0.5 * depth <= x <= 1.75 * depth for x in sides):
                    continue
                if _turns(Q)[1] < math.radians(ROW_CORNER_TURN) or _turns(Q)[2] < math.radians(ROW_CORNER_TURN):
                    continue
                key = (round(P[c1].x / depth, 4), round(P[c1].y / depth, 4), r, i)
                if best is None or key < best[0]:
                    if any(k not in (b1, c1, c2, b2) and _inside(tuple(P[k]), Q) for ring2 in rings for k in ring2):
                        continue
                    a, b = P[b1], P[b2]
                    if any(e not in gone and b1 not in e and b2 not in e
                           and _seg_seg_dist(a, b, P[e[0]], P[e[1]]) < eps for e in edges):
                        continue
                    best = (key, r, i)
        if best is None:
            return rings, caps
        _key, r, i = best
        ring = rings[r]
        n = len(ring)
        b1, c1, c2, b2 = ring[i - 1], ring[i], ring[(i + 1) % n], ring[(i + 2) % n]
        caps.append([b1, c1, c2, b2])
        gone.update({(b1, c1), (c1, c2), (c2, b2)})
        edges.append((b1, b2))
        rings[r] = [k for k in ring if k not in (c1, c2)]


class _RowPlan:
    """Where the row of quads along each boundary ring goes, in the plane (Border Rows).

    `P`: the boundary corners in 2D (Vectors), each once; `rings`: each ring as indices into P, the fill on the left of
    each (the outline counter-clockwise, holes clockwise). Every corner gets a row point straight in from it (a mitre,
    `depth` deep, less where its edges are short); a convex corner turning more than ROW_CORNER_TURN gets a corner quad
    on its two neighbours instead (their row points one), a reflex corner turning more than ROW_FAN_TURN a fan of
    corner quads. Where the boundary across is nearer than two rows, the rows from both sides meet halfway and share
    their points where they line up. A row point too near the boundary, or anywhere a face would fold, cross another
    or cover a corner, is held back a step at a time (corner quad, then mitre, the rows meeting, half as deep, then no
    row point: that corner keeps no row and the fill in the middle reaches the outline there). After plan(): `points`
    (2D) and `recipes` (heights: [(index into P, weight)]) of the new points, numbered from len(P); `faces` as point
    numbers; `middle`: [(outline, [holes])] of what the rows leave, as point numbers; `kept` how many corners kept no
    row."""

    def __init__(self, P, rings, depth, eps):
        rings, self.caps = _row_caps(P, rings, depth, eps)
        self.P, self.rings, self.depth, self.eps = P, rings, depth, eps
        self.bound = _Cells(depth)
        self.directed = set()
        for ring in rings:
            n = len(ring)
            for i in range(n):
                e = (ring[i], ring[(i + 1) % n])
                self.directed.add(e)
                self.bound.add(e, (P[e[0]], P[e[1]]))
        uses = {}
        self.spots, self.beside = _Cells(depth), {}
        for ring in rings:
            n = len(ring)
            for i, g in enumerate(ring):
                uses[g] = uses.get(g, 0) + 1
                self.beside.setdefault(g, {g}).update((ring[i - 1], ring[(i + 1) % n]))
        for g in sorted(uses):
            self.spots.add(g, (P[g],))
        self.info = []
        for ring in rings:
            n = len(ring)
            rows = []
            for i in range(n):
                a, v, b = P[ring[i - 1]], P[ring[i]], P[ring[(i + 1) % n]]
                u1, u2 = v - a, b - v
                e1, e2 = u1.length, u2.length
                row = dict(e1=e1, e2=e2, kind='mitre', scale=1.0, shared=None, corner=False, turn=0.0, meet=True)
                if e1 < 1e-9 * depth or e2 < 1e-9 * depth or uses[ring[i]] > 1 or (ring is rings[0] and n <= 4):
                    # a corner another ring passes too, or one on its neighbour; or an outline of one quad
                    row['kind'] = 'pin'
                else:
                    u1, u2 = u1 / e1, u2 / e2
                    row['n1'], row['n2'] = Vector((-u1.y, u1.x)), Vector((-u2.y, u2.x))
                    turn = math.degrees(math.atan2(u1.x * u2.y - u1.y * u2.x, u1.dot(u2)))
                    row['turn'] = turn
                    if turn >= ROW_MITRE_TURN:
                        row['kind'] = 'pin'
                    elif turn <= -ROW_FAN_TURN:
                        row['kind'], row['fan'] = 'fan', 1 if -turn < ROW_FAN_TWO else 2
                rows.append(row)
            # a row about `depth` deep, shallower where both edges are short (quads near square), evened out
            raw = [depth * min(1.0, max(0.6, 0.5 * (r['e1'] + r['e2']) / depth)) for r in rows]
            for i, r in enumerate(rows):
                r['d'] = 0.25 * raw[i - 1] + 0.5 * raw[i] + 0.25 * raw[(i + 1) % n]
            self.info.append(rows)
        self._corners()

    def _corners(self):
        """Corner quads on convex corners, nearest a right angle first; ties by position, so a moved or mirrored
        piece gets the same ones. Two corners one apart share their middle neighbour only where their corner quads
        meet at one point (the end of a strip two rows wide)."""
        d, P = self.depth, self.P
        pick = []
        for r, ring in enumerate(self.rings):
            rows = self.info[r]
            n = len(ring)
            if n < 5:
                continue
            for i, row in enumerate(rows):
                t = row['turn']
                if ROW_CORNER_TURN <= t <= 150.0 and 'n1' in row and 0.5 * d <= row['e1'] <= 1.75 * d \
                        and 0.5 * d <= row['e2'] <= 1.75 * d:
                    p = P[ring[i]]
                    pick.append((round(abs(t - 90.0), 3), round(p.x / d, 4), round(p.y / d, 4), r, i))
        for _a, _x, _y, r, i in sorted(pick):
            rows, ring, n = self.info[r], self.rings[r], len(self.rings[r])
            if rows[i]['corner'] or rows[i]['shared'] is not None:
                continue
            X = P[ring[i - 1]] + P[ring[(i + 1) % n]] - P[ring[i]]
            fine = True
            for k in (-1, 1):
                nb = rows[(i + k) % n]
                if nb['kind'] == 'fan' and 'n1' in nb:
                    # beside a reflex corner (a notch): its fan's nearest point must be the corner quad's fourth
                    near = P[ring[(i + k) % n]] + (nb['n1'] if k == 1 else nb['n2']) * nb['d']
                    fine = fine and (near - X).length < 0.2 * d
                elif nb['corner']:
                    fine = False
                elif nb['shared'] is not None:
                    c = nb['shared']
                    Y = P[ring[c - 1]] + P[ring[(c + 1) % n]] - P[ring[c]]
                    fine = fine and (X - Y).length < 0.05 * d
            if not fine:
                continue
            rows[i]['corner'] = True
            for k in (-1, 1):
                if rows[(i + k) % n]['shared'] is None and rows[(i + k) % n]['kind'] != 'fan':
                    rows[(i + k) % n]['shared'] = i

    def _demote(self, r, i):
        rows, n = self.info[r], len(self.rings[r])
        row = rows[i]
        if row['shared'] is not None:
            self._demote(r, row['shared'])
            return
        if row['corner']:
            row['corner'] = False
            for k in (-1, 1):
                if rows[(i + k) % n]['shared'] == i:
                    rows[(i + k) % n]['shared'] = None
        elif row['kind'] == 'fan':
            row['kind'] = 'mitre' if -row['turn'] <= ROW_MITRE_TURN else 'pin'
            for k in (-1, 1):
                if rows[(i + k) % n]['corner']:
                    # its corner quad met the fan's first point, which a mitre does not: that would leave a crack
                    self._demote(r, (i + k) % n)
        elif row['kind'] == 'mitre':
            if row.get('meeting'):
                row['meet'] = False
            elif row['scale'] > 0.75:
                row['scale'] = 0.5
            else:
                row['kind'] = 'pin'

    def _spike(self, ring, at, eps):
        """The points round a corner of the ring (the middle's outline or a hole of it) under 10 degrees, or of two
        of its edges that come within `eps` of each other without meeting; [] when it is clean."""
        n = len(ring)
        Q = [at(k) for k in ring]
        turn = 1.0 if _area2([tuple(q) for q in Q]) > 0 else -1.0
        for c in range(n):
            p0, p1, p2 = Q[c - 1], Q[c], Q[(c + 1) % n]
            u, w = p0 - p1, p2 - p1
            if u.length < 1e-12 or w.length < 1e-12:
                return [ring[c - 1], ring[c], ring[(c + 1) % n]]
            if _cross2(p0, p1, p2) * turn > 0 and u.angle(w) < math.radians(10.0):
                return [ring[c - 1], ring[c], ring[(c + 1) % n]]
        grid = _Cells(self.depth)
        for c in range(n):
            grid.add(c, (Q[c], Q[(c + 1) % n]))
        for c in range(n):
            a, b = Q[c], Q[(c + 1) % n]
            for d in grid.near((a, b), eps):
                if d != c and (d + 1) % n != c and (c + 1) % n != d and \
                        _seg_seg_dist(a, b, Q[d], Q[(d + 1) % n]) < eps:
                    return [ring[c], ring[(c + 1) % n], ring[d], ring[(d + 1) % n]]
        return []

    def _cracks(self, faces, middle):
        """The points of edges that the row faces and the middle (each with the fill on its left) do not cover from
        both sides, or ring edges they do not cover exactly once; [] when they tile the rings."""
        count = {}
        loops = [ids for ids, _who in faces] + [ring for loop, hs in middle for ring in [loop] + hs]
        for ids in loops:
            for c in range(len(ids)):
                e = (ids[c], ids[(c + 1) % len(ids)])
                count[e] = count.get(e, 0) + 1
        out = []
        for e in self.directed:
            if count.get(e, 0) != 1 or (e[1], e[0]) in count:
                out += e
        for e, k in count.items():
            if e not in self.directed and count.get((e[1], e[0]), 0) != k:
                out += e
        return sorted(set(out))

    def _has_row(self, r, i):
        row = self.info[r][i]
        return row['kind'] != 'pin' or row['corner'] or row['shared'] is not None

    def _pin(self, r, i):
        row = self.info[r][i]
        if row['shared'] is not None:
            self._demote(r, row['shared'])
        if row['corner']:
            self._demote(r, i)
        row['kind'] = 'pin'

    def _short_runs(self):
        """The corners in runs of one or two with a row, between corners without."""
        out = []
        for r, rows in enumerate(self.info):
            n = len(rows)
            has = [self._has_row(r, i) for i in range(n)]
            if all(has) or not any(has):
                continue
            start = next(i for i in range(n) if not has[i])
            run = []
            for k in range(1, n + 1):
                i = (start + k) % n
                if has[i]:
                    run.append(i)
                    continue
                if 0 < len(run) <= 2:
                    out += [(r, j) for j in run]
                run = []
        return out

    def _reach(self, o, p, own, length):
        """How far from o towards p (and on past it, up to `length` from o) the boundary is, but for edges at
        `own`; None when it is further."""
        d = p - o
        if d.length < 1e-12:
            return None
        d.normalize()
        far = o + d * length
        best = None
        for e in self.bound.near((o, far), 0.0):
            if own in e:
                continue
            a, b = self.P[e[0]], self.P[e[1]]
            s = b - a
            den = d.x * s.y - d.y * s.x
            if abs(den) < 1e-12:
                continue
            w = a - o
            t = (w.x * s.y - w.y * s.x) / den
            u = (w.x * d.y - w.y * d.x) / den
            if 0.0 <= t <= length and -1e-9 <= u <= 1.0 + 1e-9 and (best is None or t < best):
                best = t
        return best

    def _snap(self, p, tol, g):
        """The boundary corner within `tol` of p (the nearest; not g nor its neighbours), or None: a row point
        there is that corner (a strip one row wide)."""
        best = None
        for q in self.spots.near((p,), tol):
            dist = (self.P[q] - p).length
            if q not in self.beside[g] and dist < tol and (best is None or (dist, q) < best):
                best = (dist, q)
        return best[1] if best else None

    def _points(self, r, i, v):
        """The row points of corner i of ring r (2D), in the ring's order, each with how deep it is; [] when it keeps
        no row, None when no row point fits here as it is set."""
        row = self.info[r][i]
        row['meeting'] = False
        if row['kind'] == 'pin':
            return []
        s = row['d'] * row['scale']
        n1, n2 = row['n1'], row['n2']
        g = self.rings[r][i]
        if row['kind'] == 'fan':
            phi = math.radians(-row['turn'])
            m = 2 * row['fan']
            a1 = math.atan2(n1.y, n1.x)
            out = []
            for t in range(m + 1):
                ang = a1 - phi * t / m
                rad = s if t % 2 == 0 else s / math.cos(phi / m)
                p = v + Vector((math.cos(ang), math.sin(ang))) * rad
                q = self._snap(p, 0.2 * s, g)
                if q is not None:
                    out.append((q, None))
                    continue
                w = self._reach(v, p, g, 1.6 * rad)
                if w is not None and w < 1.6 * rad - 1e-9 * self.depth:
                    return None                     # the boundary across is nearer than a row each way
                out.append((p, s))
            return out
        b = n1 + n2
        if b.length < 1e-9:
            return None
        b.normalize()
        c = b.dot(n1)
        if c < 0.35:
            return None
        m = s / c
        w = self._reach(v, v + b, g, m + ROW_ACROSS * s)
        if w is None:
            return [(v + b * m, s)]
        q = self._snap(v + b * w, 0.2 * s, g) if 0.5 * s <= w <= 1.75 * m else None
        if q is not None:
            return [(q, None)]                      # one row reaches across: its point is the corner there
        if row['meet'] and w >= 0.8 * m:
            row['meeting'] = True                   # the rows from both sides meet halfway across
            return [(v + b * (0.5 * w), 0.5 * w * c)]
        return None

    def _build(self):
        P, d = self.P, self.depth
        base = len(P)
        points, depth_of, recipes, owner, own_edges, src, meets = [], [], [], [], [], [], []
        R = []                              # per ring, per corner: its row point numbers
        failed = []
        for r, ring in enumerate(self.rings):
            rows, n = self.info[r], len(ring)
            got = [None] * n
            for i in range(n):
                if rows[i]['corner']:
                    got[i] = []
                    a, c = ring[i - 1], ring[(i + 1) % n]
                    X = P[a] + P[c] - P[ring[i]]
                    q = self._snap(X, 0.2 * d, ring[i])
                    if q is not None:
                        rows[i]['X'] = q
                        continue
                    w = self._reach(P[ring[i]], X, ring[i], 1.6 * (X - P[ring[i]]).length)
                    if w is not None and w < 1.6 * (X - P[ring[i]]).length - 1e-9 * d:
                        failed.append((r, i))
                    rows[i]['X'] = base + len(points)
                    points.append(X)
                    depth_of.append(0.5 * (rows[i]['e1'] + rows[i]['e2']))
                    recipes.append([(a, 1.0), (c, 1.0), (ring[i], -1.0)])
                    owner.append((r, i))
                    src.append(P[ring[i]])
                    meets.append(False)
                    own_edges.append({(ring[(i + k) % n], ring[(i + k + 1) % n]) for k in (-2, -1, 0, 1)})
            for i in range(n):
                if rows[i]['corner']:
                    continue
                if rows[i]['shared'] is not None:
                    got[i] = [rows[rows[i]['shared']]['X']]
                    continue
                pts = self._points(r, i, P[ring[i]])
                if pts is None:
                    failed.append((r, i))
                    pts = []
                ids = []
                for p, dp in pts:
                    if dp is None:
                        ids.append(p)               # a boundary corner across
                        continue
                    ids.append(base + len(points))
                    points.append(p)
                    depth_of.append(dp)
                    recipes.append([(ring[i], 1.0)])
                    owner.append((r, i))
                    src.append(P[ring[i]])
                    meets.append(rows[i]['meeting'])
                    own_edges.append({(ring[i - 1], ring[i]), (ring[i], ring[(i + 1) % n])})
                got[i] = ids
            R.append(got)
        # points from both sides of a strip two rows wide that line up are one point
        same = list(range(base + len(points)))
        near = _Cells(d)
        for k, p in enumerate(points):
            best = None
            for j in near.near((p,), ROW_MEET_JOIN * d):
                # two rows meeting halfway take a point from each side a little way apart as one
                tol = (ROW_MEET_JOIN if meets[j] and meets[k] else 0.2) * d
                gap = (points[j] - p).length
                if gap < tol and (src[j] - src[k]).length > 0.3 * d and (best is None or (gap, j) < best):
                    best = (gap, j)
            if best is not None:
                root = same[base + best[1]]
                while same[root] != root:
                    root = same[root]
                same[base + k] = root
            near.add(k, (p,))
        for k in range(len(same)):
            while same[same[k]] != same[k]:
                same[k] = same[same[k]]
        joined = {}
        for k in range(len(points)):
            joined.setdefault(same[base + k], []).append(k)
        for root, ks in joined.items():
            if len(ks) > 1:
                points[root - base] = sum((points[k] for k in ks), Vector((0.0, 0.0))) / len(ks)
                recipes[root - base] = [(g, w / len(ks)) for k in ks for g, w in recipes[k]]
                own_edges[root - base] = set().union(*(own_edges[k] for k in ks))
        faces = []                          # (point numbers, owners)
        seen = {}

        def face(ids, who):
            ids = [same[k] for k in ids]
            out = []
            for k in ids:
                if not out or out[-1] != k:
                    out.append(k)
            while len(out) > 1 and out[0] == out[-1]:
                out.pop()
            if len(set(out)) < len(out):
                # it doubles back on itself: the side of a corner quad, which covers it (a strip one row wide)
                if abs(_area2([tuple(P[k] if k < base else points[k - base]) for k in out])) > 1e-6 * d * d:
                    failed.extend(who)
                return
            key = frozenset(out)
            if len(out) >= 3 and key in seen:
                seen[key].extend(who)                # the same face from the row across (a strip one row wide)
            elif len(out) >= 3:
                faces.append((out, list(who)))
                seen[key] = faces[-1][1]
            elif len(out) == 2:
                failed.extend(who)
        inner = []
        for r, ring in enumerate(self.rings):
            rows, n, got = self.info[r], len(ring), R[r]
            for i in range(n):
                j = (i + 1) % n
                if rows[i]['kind'] == 'fan' and rows[i]['shared'] is None and len(got[i]) > 1:
                    g = got[i]
                    for k in range(0, len(g) - 1, 2):
                        face([ring[i], g[k + 2], g[k + 1], g[k]], [(r, i)])
                if rows[i]['corner']:
                    face([ring[i - 1], ring[i], ring[j], rows[i]['X']], [(r, i)])
                    continue
                if rows[j]['corner']:
                    continue
                a = got[i][-1] if got[i] else ring[i]
                b = got[j][0] if got[j] else ring[j]
                if got[i] and got[j]:
                    face([ring[i], ring[j], b, a], [(r, i), (r, j)])
                elif got[i]:
                    face([ring[i], ring[j], a], [(r, i)])
                elif got[j]:
                    face([ring[i], ring[j], b], [(r, j)])
            seq = []
            for i in range(n):
                if not rows[i]['corner']:
                    seq += got[i] or [ring[i]]
            inner.append([same[k] for k in seq])
        return points, depth_of, recipes, owner, own_edges, faces, inner, failed

    def _middle(self, inner, at):
        """[(outline, [holes])] of what the rows leave: the rows' inner rings with every stretch two rows meet
        along taken out, traced with the fill on the left (at a corner where they touch, the turn most to the right,
        so each part is a simple loop); None where they do not trace cleanly."""
        count = {}
        order = []
        for seq in inner:
            for k in range(len(seq)):
                e = (seq[k], seq[(k + 1) % len(seq)])
                if e[0] == e[1]:
                    continue
                order.append(e)
                count[e] = count.get(e, 0) + 1
        left = []
        for e in order:
            back = (e[1], e[0])
            if back in self.directed:
                continue                            # along the boundary across, the other way: nothing between
            if count.get(back, 0) > 0 and count.get(e, 0) > 0:
                count[back] -= 1
                count[e] -= 1
                continue
            if count.get(e, 0) > 0:
                count[e] -= 1
                left.append(e)
        outs = {}
        for e in left:
            outs.setdefault(e[0], []).append(e)
        used = set()
        loops = []
        for start in left:
            if start in used:
                continue
            loop, e = [], start
            while e not in used:
                used.add(e)
                loop.append(e[0])
                choices = [f for f in outs.get(e[1], ()) if f not in used]
                if not choices:
                    if e[1] != start[0]:
                        return None
                    break
                if len(choices) == 1:
                    e = choices[0]
                    continue
                a, x = at(e[0]), at(e[1])
                back = math.atan2(a.y - x.y, a.x - x.x)

                def clockwise(f, x=x, back=back):
                    q = at(f[1])
                    return (back - math.atan2(q.y - x.y, q.x - x.x)) % (2 * math.pi) or 2 * math.pi
                e = min(choices, key=lambda f: (clockwise(f), f))
            if loop:
                loops.append(loop)
        outer, holes = [], []
        for loop in loops:
            for part in _split_at_repeats(loop):
                a2 = _area2([tuple(at(k)) for k in part])
                if abs(a2) < 1e-9 * self.depth * self.depth:
                    continue
                (outer if a2 > 0 else holes).append(part)
        out = [(loop, []) for loop in outer]
        for h in holes:
            # the smallest outline round it (a point of the hole's that is not on it)
            round_it = []
            for k, (loop, _hs) in enumerate(out):
                mine = set(loop)
                probe = next((at(q) for q in h if q not in mine), None)
                if probe is None:
                    return None
                if _inside(tuple(probe), [tuple(at(q)) for q in loop]):
                    round_it.append((abs(_area2([tuple(at(q)) for q in loop])), k))
            if not round_it:
                return None
            out[min(round_it)[1]][1].append(h)
        return out

    def plan(self):
        P, eps = self.P, self.eps
        for _round in range(60):
            points, depth_of, recipes, owner, own_edges, faces, inner, bad = self._build()
            bad = set(bad)

            def at(k):
                return P[k] if k < len(P) else points[k - len(P)]
            live = {k for ids, _who in faces for k in ids if k >= len(P)}

            def owners_of(k):
                return [owner[k - len(P)]] if k >= len(P) else []
            # each row point clear of the boundary but its own edges
            for k, p in enumerate(points):
                if k + len(P) not in live:
                    continue
                clear = ROW_CLEAR * depth_of[k]
                for e in self.bound.near((p,), clear):
                    if e not in own_edges[k] and _seg_dist(p, P[e[0]], P[e[1]]) < clear:
                        bad.add(owner[k])
                        break
            # every face unfolded and near square enough
            for ids, who in faces:
                Q = [at(k) for k in ids]
                if not _angles_ok(Q, ROW_MIN_QUAD if len(Q) == 4 else ROW_MIN_TRI, ROW_MAX_QUAD) or len(Q) > 4:
                    bad.update(who)
            if not bad:
                # (the slower checks only once the quicker pass: the next round would build again anyway)
                # no new edge crossing or touching the boundary or another new edge
                news = {}
                for ids, who in faces:
                    for c in range(len(ids)):
                        e = (ids[c], ids[(c + 1) % len(ids)])
                        if e not in self.directed and (e[1], e[0]) not in self.directed:
                            news.setdefault(tuple(sorted(e)), []).extend(who)
                grid = _Cells(self.depth)
                for e in news:
                    grid.add(e, (at(e[0]), at(e[1])))
                for e, who in news.items():
                    a, b = at(e[0]), at(e[1])
                    for f in self.bound.near((a, b), eps):
                        if e[0] not in f and e[1] not in f and _seg_seg_dist(a, b, P[f[0]], P[f[1]], eps) < eps:
                            bad.update(who)
                            break
                    for f in grid.near((a, b), eps):
                        if f != e and e[0] not in f and e[1] not in f and _seg_seg_dist(a, b, at(f[0]), at(f[1]), eps) < eps:
                            bad.update(who)
                            bad.update(news[f])
                            break
                # no corner of the boundary or of a row inside a row face
                spots = _Cells(self.depth)
                for k in list(range(len(P))) + sorted(live):
                    spots.add(k, (at(k),))
                for ids, who in faces:
                    Q = [tuple(at(k)) for k in ids]
                    for k in spots.near(Q, 0.0):
                        if k not in ids and _inside(tuple(at(k)), Q):
                            bad.update(who)
                            bad.update(owners_of(k))
                            break
            middle = None
            if not bad:
                middle = self._middle(inner, at)
                if middle is None:
                    bad.update(o for seq in inner for k in seq for o in owners_of(k))
                    if not bad:
                        raise ValueError('Border Rows found no clean way round this outline')
                else:
                    # what the rows leave must be a clean outline for the middle: no spike, no part touching another
                    for loop, hs in middle:
                        for ring in [loop] + hs:
                            spot = self._spike(ring, at, eps)
                            if spot:
                                bad.update(o for k in spot for o in owners_of(k))
                    # the row faces and the middle cover the rings exactly: each ring edge once, each new edge from
                    # both sides (an edge with a face on one side only is a crack)
                    gap = self._cracks(faces, middle)
                    if gap:
                        # the rows' own points, else the outline corners there (and their neighbours, whose corner
                        # quads or fans reach them)
                        bad.update(o for k in gap for o in owners_of(k))
                        for k in gap:
                            for r, ring in enumerate(self.rings):
                                if k in ring:
                                    i = ring.index(k)
                                    bad.update((r, (i + d) % len(ring)) for d in (-1, 0, 1)
                                               if self._has_row(r, (i + d) % len(ring)))
                        if not bad:
                            raise ValueError('Border Rows would leave a crack along this outline')
            if not bad:
                short = self._short_runs()
                if short:
                    # a row of one or two corners between corners with none is more triangles than quads
                    for r, i in short:
                        self._pin(r, i)
                    continue
                keep = sorted(live)
                renumber = {k: len(P) + n for n, k in enumerate(keep)}
                renumber.update({k: k for k in range(len(P))})
                self.points = [points[k - len(P)] for k in keep]
                self.recipes = [recipes[k - len(P)] for k in keep]
                self.faces = self.caps + [[renumber[k] for k in ids] for ids, _who in faces]
                self.middle = [([renumber[k] for k in loop], [[renumber[k] for k in h] for h in hs])
                               for loop, hs in middle]
                self.kept = sum(1 for rows in self.info for row in rows
                                if row['kind'] == 'pin' and row['shared'] is None and not row['corner'])
                return self
            for r, i in sorted(bad):
                self._demote(r, i)
        raise ValueError('Border Rows could not settle a row along this outline')


def fill_border_rows(paint, ob, loop, plane, size, odd, shift, role, example, notes, holes=()):
    """Border Rows: a row of quads along the outline `loop` (counter-clockwise seen from the plane's side) and out from
    each hole (clockwise), about `size` (world units) deep, each row point straight in from an outline corner; then
    in the middle a clean grid (rings of quads round one hole) where one fits near square, else the tile grid with a
    blended border, welded to the rows; where it is two rows wide the rows meet. Only where every corner takes a row:
    else (rows that stop and start leave more triangles and sharper quads than Auto's fill, measured on ported levels'
    n-gons) None, the mesh as it was, and the caller builds what Auto builds."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    rings_v = [list(loop)] + [list(h) for h in holes]
    index, verts = {}, []
    for ring in rings_v:
        for v in ring:
            if v not in index:
                index[v] = len(verts)
                verts.append(v)
    W = [M @ v.co for v in verts]
    P = [Vector(plane.to2(p)) for p in W]
    heights = [plane.height(p) for p in W]
    try:
        plan = _RowPlan(P, [[index[v] for v in ring] for ring in rings_v], size, 0.05 * paint.tile).plan()
    except ValueError:
        notes.append("border rows don't fit this outline")
        return None
    if plan.kept:
        notes.append(f"border rows don't fit at {E.plural(plan.kept, 'corner')} (too narrow there)")
        return None
    if not holes and len(loop) > 4 and any(len(ids) == 3 for ids in plan.faces):
        # rows with triangles where they meet: a clean grid of the whole outline, where one fits near square, has none
        notes.append('border rows would leave triangles here')
        faces = _clean_grid(paint, ob, loop, plane, odd, shift, role, example, notes)
        if faces is not None:
            return faces
        notes.pop()
    made = list(verts)
    for p, recipe in zip(plan.points, plan.recipes):
        h = sum(heights[k] * w for k, w in recipe)
        made.append(paint.bm.verts.new(inv @ plane.to3((p.x, p.y), h)))
    faces = []
    for ids in plan.faces:
        q = [made[k] for k in ids]
        f = paint.face(q, role, example, 1.0, _uvs(paint, plane, [M @ v.co for v in q]))
        if f is not None:
            faces.append(f)
    rows = len(faces)
    if rows:
        notes.append(f"a border row of {E.plural(rows, 'face')}")
    else:
        notes.append('no room for border rows')
    for loop_ids, hole_ids in plan.middle:
        faces += _fill_middle(paint, ob, [made[k] for k in loop_ids], [[made[k] for k in h] for h in hole_ids], plane,
                              size, odd, shift, role, example, notes)
    return faces


_COS_MIN_QUAD = math.cos(math.radians(ROW_MIN_QUAD))
_COS_MIN_TRI = math.cos(math.radians(ROW_MIN_TRI))
_COS_MAX_QUAD = math.cos(math.radians(ROW_MAX_QUAD))


def _face_cost(Q):
    """How far the 2D face Q is from square (0 square, up to 1; a triangle 1 more), or None when it folds, is not
    convex, or has a corner over ROW_MAX_QUAD or under ROW_MIN_QUAD (a triangle's under ROW_MIN_TRI): the same limits
    as the rows' own faces."""
    n = len(Q)
    worst = 0.0
    for c in range(n):
        p0, p1, p2 = Q[c - 1], Q[c], Q[(c + 1) % n]
        ux, uy, wx, wy = p0[0] - p1[0], p0[1] - p1[1], p2[0] - p1[0], p2[1] - p1[1]
        if wx * uy - wy * ux <= 0:
            return None
        lu, lw = math.hypot(ux, uy), math.hypot(wx, wy)
        if lu < 1e-12 or lw < 1e-12:
            return None
        cos = (ux * wx + uy * wy) / (lu * lw)
        if cos > (_COS_MIN_QUAD if n == 4 else _COS_MIN_TRI) or cos < _COS_MAX_QUAD:
            return None
        worst = max(worst, abs(cos))
    return worst + (1.0 if n == 3 else 0.0)


def _stitch(A, B, cell):
    """The faces between two rings, each a list of 2D points: A with the band on its left, B (the tile grid's
    outline) on its right, both the same way round. Each face takes one or two edges of the rings (a quad across, a
    quad round a corner of either, or a triangle where the counts cannot pair), chosen for the fewest triangles and the
    squarest quads (dynamic programming along both rings, within a window of each other, from three places to start).
    Returns faces as lists of ('a', i) and ('b', j), or None where no path joins them cleanly."""
    n = len(A)
    best = None
    for r in sorted({0, n // 3, (2 * n) // 3}):
        got = _stitch_from(A[r:] + A[:r], B, cell)
        if got is not None and (best is None or got[0] < best[0] - 1e-12):
            best = (got[0], [[(w, (k + r) % n) if w == 'a' else (w, k) for w, k in ids] for ids in got[1]])
    return best[1] if best else None


def _stitch_from(A, B, cell):
    """_stitch from A's first corner and the corner of B nearest it: (cost, faces) or None."""
    n, m = len(A), len(B)
    if n < 3 or m < 3:
        return None
    s = min(range(m), key=lambda j: ((B[j][0] - A[0][0]) ** 2 + (B[j][1] - A[0][1]) ** 2, j))
    Bs = [B[(s + j) % m] for j in range(m)]

    def run(P):
        out, total = [0.0], 0.0
        for k in range(len(P)):
            a, b = P[k], P[(k + 1) % len(P)]
            total += math.hypot(b[0] - a[0], b[1] - a[1])
            out.append(total)
        return ([x / total for x in out], total) if total > 0 else (None, 0.0)
    fa, la = run(A)
    fb, lb = run(Bs)
    if fa is None or fb is None:
        return None
    # the two run alongside: a face joins points no further apart along them than a few tiles
    win = max(0.12, 4.0 * cell / min(la, lb))
    lo, hi = [], []
    for i in range(n + 1):
        js = [j for j in range(m + 1) if abs(fa[i] - fb[j]) <= win]
        lo.append(js[0] if js else m + 1)
        hi.append(js[-1] if js else -1)

    def pos(w, k):
        return A[k % n] if w == 'a' else Bs[k % m]
    best = {(0, 0): (0.0, None, None)}
    for i in range(n + 1):
        for j in range(max(0, lo[i] - 2), min(m, hi[i] + 2) + 1):
            here = best.get((i, j))
            if here is None:
                continue
            steps = []
            if i < n and j < m:
                steps.append((i + 1, j + 1, (('a', i), ('a', i + 1), ('b', j + 1), ('b', j))))
            if i < n:
                steps.append((i + 1, j, (('a', i), ('a', i + 1), ('b', j))))
            if j < m:
                steps.append((i, j + 1, (('a', i), ('b', j + 1), ('b', j))))
            if i + 1 < n:
                steps.append((i + 2, j, (('a', i), ('a', i + 1), ('a', i + 2), ('b', j))))
            if j + 1 < m:
                steps.append((i, j + 2, (('a', i), ('b', j + 2), ('b', j + 1), ('b', j))))
            for ni, nj, ids in steps:
                if not (lo[ni] - 2 <= nj <= hi[ni] + 2):
                    continue
                c = _face_cost([pos(w, k) for w, k in ids])
                if c is None:
                    continue
                total = here[0] + c
                old = best.get((ni, nj))
                if old is None or total < old[0] - 1e-12:
                    best[(ni, nj)] = (total, (i, j), ids)
    if (n, m) not in best:
        return None
    total = best[(n, m)][0]
    faces, at = [], (n, m)
    while at != (0, 0):
        _c, prev, ids = best[at]
        faces.append([(w, k % n) if w == 'a' else (w, (s + k) % m) for w, k in ids])
        at = prev
    faces.reverse()
    return total, faces


def fill_stitched(paint, ob, loop, plane, cell, role, example, holes=(), keep=None):
    """Border Rows' middle: the tile grid inside `loop` (counter-clockwise) round `holes` (clockwise), each outline of
    it stitched to its ring with quads across (_stitch) instead of a triangulated band. None, the mesh untouched, where
    the grid's outlines do not pair one to one with the rings or a ring cannot be stitched cleanly; 'thin' where no
    tile fits inside. `keep` (a dict): given the cells found ('found'), for fill_tiles after it."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    P2 = [plane.to2(M @ v.co) for v in loop]
    H2 = [[plane.to2(M @ v.co) for v in h] for h in holes]
    if _area2(P2) <= 0 or any(_area2(h) >= 0 for h in H2):
        return None
    best = (set(), (0.0, 0.0))
    for off in ((0.0, 0.0), (0.5, 0.0), (0.0, 0.5), (0.5, 0.5)):
        o = (off[0] * cell, off[1] * cell)
        c = _remove_pinches(_largest_component(_cells_inside(P2, cell, 0.45 * cell, o, holes=H2)))
        if len(c) > len(best[0]):
            best = (c, o)
    cells, offset = best
    if keep is not None and not holes:
        keep['found'] = best
    if not cells:
        return 'thin'
    outlines = _cell_outlines(cells)
    if not outlines:
        return None

    def at(c):
        return (c[0] * cell + offset[0], c[1] * cell + offset[1])
    outer = [ol for ol in outlines if _area2([at(c) for c in ol]) > 0]
    inner = [ol for ol in outlines if _area2([at(c) for c in ol]) < 0]
    if len(outer) != 1 or len(inner) != len(holes):
        return None
    # each hole in exactly one of the grid's holes
    pairs = [(list(loop), P2, outer[0])]
    left = list(range(len(holes)))
    for ol in inner:
        poly = [at(c) for c in ol]
        mine = [k for k in left if _inside(H2[k][0], poly)]
        if len(mine) != 1:
            return None
        left.remove(mine[0])
        pairs.append((list(holes[mine[0]]), H2[mine[0]], ol))
    plans = []
    for ring, R2, ol in pairs:
        faces = _stitch(R2, [at(c) for c in ol], cell)
        if faces is None:
            return None
        plans.append((ring, ol, faces))
    lattice = {}
    mean_h = sum(plane.height(M @ v.co) for v in loop) / len(loop)
    for (i, j) in cells:
        for c in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)):
            if c not in lattice:
                lattice[c] = paint.bm.verts.new(inv @ plane.to3(at(c), mean_h))
    out = []
    for (i, j) in sorted(cells):
        q = [lattice[(i, j)], lattice[(i + 1, j)], lattice[(i + 1, j + 1)], lattice[(i, j + 1)]]
        f = paint.face(q, role, example, 1.0, _uvs(paint, plane, [M @ v.co for v in q]))
        if f is not None:
            out.append(f)
    for ring, ol, faces in plans:
        for ids in faces:
            q = [ring[k] if w == 'a' else lattice[ol[k]] for w, k in ids]
            f = paint.face(q, role, example, 1.0, _uvs(paint, plane, [M @ v.co for v in q]))
            if f is not None:
                out.append(f)
    # heights: a smooth membrane between the rings' heights (planar rings stay planar)
    fixed = {v: plane.height(M @ v.co) for v in list(loop) + [u for h in holes for u in h]}
    if max(fixed.values()) - min(fixed.values()) > 1e-6 * cell:
        inside_v = list(lattice.values())
        h = {v: mean_h for v in inside_v}
        nb = {v: [e.other_vert(v) for e in v.link_edges] for v in inside_v}
        for _ in range(200):
            for v in inside_v:
                ns = nb[v]
                if ns:
                    h[v] = sum(h.get(x, fixed.get(x, mean_h)) for x in ns) / len(ns)
        for v in inside_v:
            p = M @ v.co
            v.co = inv @ (p + plane.normal * (h[v] - plane.height(p)))
    return out


def _fill_middle(paint, ob, loop, holes, plane, size, odd, shift, role, example, notes, where=' in the middle'):
    """Border Rows' middle, inside the rows' inner ring `loop` (counter-clockwise) round `holes` (clockwise): rings of
    quads round one hole or a clean grid where one fits near square, else the tile grid stitched to the ring with
    quads across, else (or where no tile fits) the tile grid with a blended border. `where`: said after each."""
    M = ob.matrix_world
    unit = max(size, 1e-9)

    def first(ring):
        # start each ring at the same corner however it came: ties in the grid's layout go by position in the ring,
        # so a moved, stretched or mirrored piece fills the same way
        P2 = [plane.to2(M @ v.co) for v in ring]
        k = min(range(len(ring)), key=lambda i: (round(P2[i][0] / unit, 4), round(P2[i][1] / unit, 4), i))
        return ring[k:] + ring[:k]
    loop = first(list(loop))
    holes = [first(list(h)) for h in holes]
    if holes:
        hole = list(reversed(holes[0]))
        if len(holes) == 1 and len(hole) == len(loop):
            pick = best_rings([plane.to2(M @ v.co) for v in loop], [plane.to2(M @ v.co) for v in hole], shift,
                              strict=True)
            if pick:
                s, K, _skew, _aspect = pick
                notes.append(f"{E.plural(K, 'ring')} of {len(loop)} quads{where}")
                return fill_rings(paint, ob, loop, hole, plane, s, K, role, example)
    elif len(loop) <= 4:
        f = paint.face(loop, role, example, 1.0, _uvs(paint, plane, [M @ v.co for v in loop]))
        return [f] if f else []
    else:
        # One Triangle whatever Odd Count says: Split or Merge would cut a row quad's edge (and the outline was made
        # even before the rows)
        faces = _clean_grid(paint, ob, loop, plane, 'TRIANGLE', shift, role, example, notes, where)
        if faces is not None:
            return faces
    keep = {}
    faces = fill_stitched(paint, ob, loop, plane, size, role, example, holes=holes, keep=keep)
    if faces not in (None, 'thin'):
        notes.append(f'tile grid stitched with quads{where}')
        return faces
    notes.append(f'tile grid with a blended border{where}')
    return fill_tiles(paint, ob, [v for v in loop if v.is_valid], plane, size, role, example, holes=holes, frame=True,
                      found=keep.get('found'))


def _grid_straight(P2, a, b, k):
    """Whether a quad of the 2D Coons grid has a corner over ROW_STRAIGHT (three corners in a line)."""
    pos = _coons_positions(P2, a, b, k)
    for i in range(a):
        for j in range(b):
            q = [pos[i][j], pos[i + 1][j], pos[i + 1][j + 1], pos[i][j + 1]]
            for c in range(4):
                u, w = q[c - 1] - q[c], q[(c + 1) % 4] - q[c]
                if u.length > 1e-12 and w.length > 1e-12 and u.angle(w) > math.radians(ROW_STRAIGHT):
                    return True
    return False


def _clean_grid(paint, ob, loop, plane, odd, shift, role, example, notes, where=''):
    """Auto's clean grid of the loop (counter-clockwise), where one fits near square; else None, the mesh as it was."""
    M = ob.matrix_world
    bm = paint.bm
    even, merge = _make_even(bm, loop, M, 'TRIANGLE' if odd == 'TRIANGLE' else 'SPLIT', notes)
    # rounded a little: layouts that score the same (a strip on the tiles) are then told apart by position in the
    # loop, not by rounding noise from the object's transform
    unit = 1e-4 * max(paint.tile, 1e-9)
    P2 = [(round(x / unit) * unit, round(y / unit) * unit) for x, y in (plane.to2(M @ v.co) for v in even)]
    pick = best_grid(P2, shift, strict=True) if _area2(P2) > 0 else None
    if pick and _grid_straight(P2, *pick[:3]):
        pick = None                 # a quad with a straight corner (a T-junction in the game): not a clean grid
    if pick:
        a, b, k, _skew, _aspect = pick
        faces = fill_grid(paint, ob, even, plane, a, b, k, role, example)
        if merge is not None:
            nv, keep = merge
            bmesh.ops.pointmerge(bm, verts=[nv, keep], merge_co=keep.co)
            faces = [f for f in faces if f.is_valid]
        notes.append(f'grid {a} x {b}{where}')
        return faces
    if merge is not None:
        nv, _keep = merge
        if nv.is_valid:
            bm.verts.remove(nv)
        notes.pop()
    return None


# ---------------------------------------------------------------------------
# One loop
# ---------------------------------------------------------------------------

def _make_even(bm, loop, M, odd, notes):
    """Return (loop, merge_pair) with an even count. merge_pair: (virtual, keep) to merge after filling."""
    N = len(loop)
    if N % 2 == 0:
        return loop, None
    W = [M @ v.co for v in loop]
    lens = [(W[(i + 1) % N] - W[i]).length for i in range(N)]
    # Equal edges (a regular outline) are a tie; settle it by position in the loop, not by rounding noise
    # from the object's transform, so a moved or rotated piece fills the same way.
    unit = max(lens) or 1.0
    lens = [round(x / unit, 6) for x in lens]
    if odd == 'MERGE':
        i = min(range(N), key=lambda x: lens[x])
        a, b = loop[i], loop[(i + 1) % N]
        mid = (a.co + b.co) / 2
        bmesh.ops.pointmerge(bm, verts=[a, b], merge_co=mid)
        keep = a if a.is_valid else b
        notes.append('merged the shortest border edge')
        return [v for v in loop if v.is_valid and (v is keep or v not in (a, b))], None
    i = max(range(N), key=lambda x: (lens[x], -x))
    a, b = loop[i], loop[(i + 1) % N]
    e = E.edge_between(a, b)
    if odd == 'SPLIT' and e is not None:
        _ne, nv = bmesh.utils.edge_split(e, a, 0.5)
        for f in list(nv.link_faces):
            if len(f.verts) == 5:               # the neighbour gained a corner: split it back to a quad + triangle
                verts = list(f.verts)
                j = verts.index(nv)
                opp = verts[(j + 2) % 5]
                try:
                    bmesh.utils.face_split(f, nv, opp)
                except ValueError:
                    pass
        E.split_straight_corners(list(nv.link_faces), at=nv)     # a triangle neighbour: into two triangles
        notes.append('split the longest border edge')
        return loop[:i + 1] + [nv] + loop[i + 1:], None
    # TRIANGLE: a temporary middle vertex, merged into a corner after filling -> one triangle inside
    nv = bm.verts.new((a.co + b.co) / 2)
    notes.append('one triangle at the longest border edge')
    return loop[:i + 1] + [nv] + loop[i + 1:], (nv, a)


def resplit_faces(bm, faces):
    """Faces that gained corners (a split edge) back into quads and triangles, a triangle that gained one (a quad
    with a straight corner) into two. Returns how many were fixed."""
    fix = [f for f in faces if f.is_valid and len(f.verts) > 4]
    bent = E.split_straight_corners([f for f in faces if f.is_valid])
    if not fix:
        return bent
    res = bmesh.ops.triangulate(bm, faces=fix, quad_method='BEAUTY', ngon_method='BEAUTY')
    E.join_tris(bm, [f for f in res['faces'] if f.is_valid], **E.JOIN_LIMITS['fill'])
    return len(fix) + bent


def densify_loop(bm, loop, M, size, mode, notes, tally=None):
    """Add vertices along long border edges so each part is about `size` (world units) long.
    mode OPEN: only edges with no face (an open border); ALL: shared edges too, whose faces are then
    split back into quads and triangles. Returns the new loop. `tally` (a dict): add the counts to it instead of
    writing notes (an outline and its holes are told as one)."""
    if mode == 'KEEP' or size <= 0:
        return loop
    out = []
    touched = set()
    added = 0
    n = len(loop)
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        out.append(a)
        e = E.edge_between(a, b)
        if e is None:
            continue
        L = (M @ b.co - M @ a.co).length
        k = int(round(L / size))
        if k < 2 or (mode == 'OPEN' and e.link_faces):
            continue
        touched.update(e.link_faces)
        cur = a
        for j in range(k - 1):
            seg = E.edge_between(cur, b)
            _ne, nv = bmesh.utils.edge_split(seg, cur, 1.0 / (k - j))
            out.append(nv)
            cur = nv
            added += 1
    if tally is not None:
        tally['added'] = tally.get('added', 0) + added
        tally['fixed'] = tally.get('fixed', 0) + resplit_faces(bm, touched)
        return out
    if added:
        notes.append(f'{added} border vertices added')
    fixed = resplit_faces(bm, touched)
    if fixed:
        notes.append(f'{fixed} neighbouring faces re-split')
    return out


def fill_plain(paint, ob, loop, plane, role, example):
    """The outline's own triangles, joined into quads where they pair well: no new vertices, nothing outside the
    outline, and no flattening onto one plane (Blender triangulates the n-gon in 3D). Quad Fill's last held try,
    for outlines a grid cannot take cleanly."""
    M = ob.matrix_world
    f = paint.face(list(loop), role, example, 1.0, _uvs(paint, plane, [M @ v.co for v in loop]))
    if f is None:
        raise ValueError('The outline has too few distinct corners to fill')
    f.normal_update()
    # wound counter-clockwise round `plane.normal` in world space, as every fill is: fill_loop then turns the faces
    # of a mirrored object over (this one was turned already, so on a mirrored object it ended up facing down)
    shown = (E.normal_matrix(M) @ f.normal).dot(plane.normal)
    if (shown < 0) != (M.to_3x3().determinant() < 0):
        f.normal_flip()
    tris = bmesh.ops.triangulate(paint.bm, faces=[f], quad_method='BEAUTY', ngon_method='BEAUTY')['faces']
    quads, left = _join_in_world(paint.bm, tris, M)
    return [g for g in quads + [g for g in left if g not in quads] if g.is_valid]


def fill_loop(paint, ob, loop, method='AUTO', odd='TRIANGLE', cell=1.0, facing=None, shift=0, role=None,
              example=None, notes=None, plain=False, holes=()):
    """Fill one closed vertex loop. Returns the new faces, facing `facing` as Blender shows them. `plain`: the
    outline's own triangles joined into quads (fill_plain), whatever the method. `holes`: vertex loops inside the
    outline to fill round (each left open, or as it is), welded to the fill."""
    faces = _fill_loop(paint, ob, loop, method, odd, cell, facing, shift, role, example, notes, plain, holes)
    if ob.matrix_world.to_3x3().determinant() < 0:
        # The fill winds its faces counter-clockwise in world space. On a mirrored object that winding is
        # stored reversed, so Blender showed the new faces turned over (in earlier builds).
        faces = [f for f in faces if f is not None and f.is_valid]
        if faces:
            bmesh.ops.reverse_faces(paint.bm, faces=faces)
    return faces


def _fill_loop(paint, ob, loop, method='AUTO', odd='TRIANGLE', cell=1.0, facing=None, shift=0, role=None,
               example=None, notes=None, plain=False, holes=()):
    notes = notes if notes is not None else []
    M = ob.matrix_world
    bm = paint.bm
    every = list(loop) + [v for hole in holes for v in hole]
    if facing is None:
        acc = Vector()
        for v in every:
            for f in v.link_faces:
                acc += E.normal_matrix(M) @ f.normal
        facing = acc if acc.length > 1e-9 else UP
    if role is None:
        roles = [paint.role_of(f) for v in every for f in v.link_faces]
        roles = [r for r in roles if r]
        role = max(set(roles), key=roles.count) if roles else 'grass'
    if example is None:
        example = next((f for v in every for f in v.link_faces), None)
    t = paint.tile
    W = [M @ v.co for v in loop]
    plane = Plane(W, facing)
    P2 = [plane.to2(p) for p in W]
    if _area2(P2) < 0:
        loop = list(reversed(loop))
    if holes:
        return _fill_round_holes(paint, ob, loop, holes, plane, method, cell * t, shift, role, example, notes, plain)
    if len(loop) == 3:
        f = paint.face(loop, role, example, 1.0, _uvs(paint, plane, [M @ v.co for v in loop]))
        return [f] if f else []
    if len(loop) == 4 and method != 'TILES':
        f = paint.face(loop, role, example, 1.0, _uvs(paint, plane, [M @ v.co for v in loop]))
        return [f] if f else []
    if plain:
        notes.append("the outline's own triangles joined into quads")
        return fill_plain(paint, ob, loop, plane, role, example)
    if method == 'ROWS':
        if odd != 'TRIANGLE':
            loop, _merge = _make_even(bm, loop, M, odd, notes)     # the border split or merged: the rows stay even
        W = [M @ v.co for v in loop]
        if _area2([plane.to2(p) for p in W]) < 0:
            loop = list(reversed(loop))
        faces = fill_border_rows(paint, ob, loop, plane, cell * t, odd, shift, role, example, notes)
        if faces is not None:
            return faces
        method = 'AUTO'                                         # what Auto builds
    faces = []
    if method in {'AUTO', 'GRID'}:
        even, merge = _make_even(bm, loop, M, odd, notes)
        W = [M @ v.co for v in even]
        P2 = [plane.to2(p) for p in W]
        if _area2(P2) < 0:
            even = list(reversed(even))
            P2 = list(reversed(P2))
        pick = best_grid(P2, shift, strict=(method == 'AUTO'))
        if pick:
            a, b, k, _skew, _aspect = pick
            faces = fill_grid(paint, ob, even, plane, a, b, k, role, example)
            if merge is not None:
                nv, keep = merge
                bmesh.ops.pointmerge(bm, verts=[nv, keep], merge_co=keep.co)
                faces = [f for f in faces if f.is_valid]
            notes.append(f'grid {a} x {b}')
            return faces
        if merge is not None:
            nv, _keep = merge
            if nv.is_valid:
                bm.verts.remove(nv)
            notes.pop()                         # no triangle was needed after all
        if method == 'GRID':
            raise ValueError('No grid fits this outline without folding (it is too concave). Use Tile Grid, or Auto')
        notes.append('no clean grid was square enough')
        loop = [v for v in even if v.is_valid] if merge is None else loop
    W = [M @ v.co for v in loop]
    P2 = [plane.to2(p) for p in W]
    if _area2(P2) < 0:
        loop = list(reversed(loop))
    faces = fill_tiles(paint, ob, loop, plane, cell * t, role, example)
    notes.append('tile grid with a blended border')
    return faces


def _fill_round_holes(paint, ob, loop, holes, plane, method, size, shift, role, example, notes, plain):
    """Fill between the outline `loop` (counter-clockwise seen from the plane's side) and the holes inside it, each
    hole left open (or as it is). Clean Grid and Auto: rings of quads round one hole with as many corners as the
    outline; else, and for Tile Grid, the tile grid with a blended border, welded to the outline and to every hole.
    `size`: the tile grid's quad size in world units."""
    M = ob.matrix_world
    # each hole clockwise (the way round a face patch's hole runs)
    holes = [list(h) if _area2([plane.to2(M @ v.co) for v in h]) < 0 else list(reversed(h)) for h in holes]
    notes.append(f"round {E.plural(len(holes), 'hole')}")
    if plain:
        notes.append("the outline's own triangles joined into quads")
        return fill_tiles(paint, ob, loop, plane, size, role, example, holes=holes, with_cells=False)
    if method == 'ROWS':
        hole = list(reversed(holes[0]))
        if len(holes) == 1 and len(hole) == len(loop):
            # rings of quads from the outline to the hole are rows already, all the way round
            pick = best_rings([plane.to2(M @ v.co) for v in loop], [plane.to2(M @ v.co) for v in hole], shift,
                              strict=True)
            if pick:
                s, K, _skew, _aspect = pick
                notes.append(f"{E.plural(K, 'ring')} of {len(loop)} quads")
                return fill_rings(paint, ob, loop, hole, plane, s, K, role, example)
        faces = fill_border_rows(paint, ob, loop, plane, size, 'TRIANGLE', shift, role, example, notes, holes=holes)
        if faces is not None:
            return faces
        method = 'AUTO'                                         # what Auto builds
    if method in {'AUTO', 'GRID'}:
        hole = list(reversed(holes[0]))                 # counter-clockwise, as the outline runs
        pick = None
        if len(holes) == 1 and len(hole) == len(loop):
            pick = best_rings([plane.to2(M @ v.co) for v in loop], [plane.to2(M @ v.co) for v in hole], shift,
                              strict=(method == 'AUTO'))
        if pick:
            s, K, _skew, _aspect = pick
            notes.append(f"{E.plural(K, 'ring')} of {len(loop)} quads")
            return fill_rings(paint, ob, loop, hole, plane, s, K, role, example)
        if method == 'GRID':
            if len(holes) > 1:
                why = 'Clean Grid fills round one hole only (as rings of quads)'
            elif len(hole) != len(loop):
                why = (f'Clean Grid fills round a hole as rings of quads, which needs as many corners round the hole '
                       f'as round the outline ({len(hole)} and {len(loop)})')
            else:
                why = 'No rings of quads fit between the outline and the hole without folding'
            raise ValueError(why + '. Use Tile Grid, or Auto')
        if len(holes) == 1 and len(hole) == len(loop):
            notes.append('no rings were square enough')
    faces = fill_tiles(paint, ob, loop, plane, size, role, example, holes=holes)
    notes.append('tile grid with a blended border')
    return faces


def _split_at_repeats(loop):
    """A closed loop of vertices that passes one twice, as simple loops: each stretch between two passes of a vertex
    is cut out as its own loop. Loops of fewer than three are dropped."""
    out, stack, at = [], [], {}
    for v in loop:
        if v in at:
            i = at[v]
            out.append(stack[i:])
            for u in stack[i + 1:]:
                del at[u]
            del stack[i + 1:]
        else:
            at[v] = len(stack)
            stack.append(v)
    out.append(stack)
    return [part for part in out if len(part) >= 3]


def _unfilled_rim(rims, faces):
    """How many edges of the closed loops `rims` (the outline and holes as filled) have none of `faces` on them."""
    made = {f for f in faces if f is not None and f.is_valid}
    count = 0
    for rim in rims:
        rim = [v for v in rim if v.is_valid]
        for i in range(len(rim)):
            e = E.edge_between(rim[i], rim[(i + 1) % len(rim)])
            if e is not None and not any(f in made for f in e.link_faces):
                count += 1
    return count


def _open_inside(rims, faces, M, tile, before=()):
    """How many edges of `faces` have a face on one side only and do not lie along the outline or a hole: `rims` as
    they are after the fill, or `before` (their world points before it; a border vertex split in, or one an odd count
    merged into its neighbour, lies on one or the other)."""
    rims = [[v for v in rim if v.is_valid] for rim in rims]
    along = {frozenset((rim[i], rim[(i + 1) % len(rim)])) for rim in rims for i in range(len(rim))}
    odd = [e for e in dict.fromkeys(e for f in faces if f.is_valid for e in f.edges)
           if len(e.link_faces) == 1 and frozenset(e.verts) not in along]
    if not odd:
        return 0
    segs = [(M @ rim[i].co, M @ rim[(i + 1) % len(rim)].co) for rim in rims for i in range(len(rim))]
    segs += [(W[i], W[(i + 1) % len(W)]) for W in before for i in range(len(W))]
    tol = 1e-4 * tile

    def on_rim(p):
        return any((p - geometry.intersect_point_line(p, a, b)[0]).length < tol
                   and -1e-6 <= geometry.intersect_point_line(p, a, b)[1] <= 1.0 + 1e-6 for a, b in segs)
    count = 0
    for e in odd:
        a, b = (M @ v.co for v in e.verts)
        if not (on_rim(a) and on_rim(b) and on_rim((a + b) / 2)):
            count += 1
    return count


def _newell(W):
    """Newell's normal of a closed loop of points: twice its area as a vector."""
    n = Vector()
    for i in range(len(W)):
        a, b = W[i], W[(i + 1) % len(W)]
        n.x += (a.y - b.y) * (a.z + b.z)
        n.y += (a.z - b.z) * (a.x + b.x)
        n.z += (a.x - b.x) * (a.y + b.y)
    return n


def _apart_inside(P2, others, eps, shared=None):
    """Whether every loop of `others` (2D) lies inside the outline P2, clear of it by more than `eps`, and outside
    every other one of them. `shared[k]`: the indices of loop k's points that are corners of another loop too (a hole
    touching the outline or another hole at a corner), left out of the test."""
    free = [[p for i, p in enumerate(h) if not shared or i not in shared[k]] for k, h in enumerate(others)]
    if not all(free):
        return False
    for k, h in enumerate(free):
        if not all(_inside(p, P2) and _poly_dist(p, P2) > eps for p in h):
            return False
        if any(_inside(h[0], g) or _inside(f[0], others[k]) for g, f in zip(others[k + 1:], free[k + 1:])):
            return False
    return True


def _outer_and_holes(loops, facing, M, tile):
    """(outline, holes) from a face patch's outlines: the one round all the others seen square on to it, the rest its
    holes (a hole may touch the outline or another hole at a corner). None when the others do not lie inside it and
    apart, seen that way (a ring of walls: its top and its foot lie one over the other)."""
    W = [[M @ v.co for v in loop] for loop in loops]
    big = max(range(len(loops)), key=lambda i: (_newell(W[i]).length, -i))
    plane = Plane(W[big], facing)
    rest = [i for i in range(len(loops)) if i != big]
    count = {}
    for loop in loops:
        for v in set(loop):
            count[v] = count.get(v, 0) + 1
    shared = [{j for j, v in enumerate(loops[i]) if count[v] > 1} for i in rest]
    if not _apart_inside([plane.to2(p) for p in W[big]], [[plane.to2(p) for p in W[i]] for i in rest], 1e-4 * tile,
                         shared):
        return None
    return loops[big], [loops[i] for i in rest]


def _loop_side(loop, plane, M, P2, tile):
    """+1 when the faces along a closed loop lie inside it seen square on to `plane`, -1 when they lie outside, 0 when
    it has none (loose edges), only walls standing on it, or as many each way."""
    turn = 1.0 if _area2(P2) > 0 else -1.0
    n, vote = len(loop), 0
    for i in range(n):
        e = E.edge_between(loop[i], loop[(i + 1) % n])
        a, b = P2[i], P2[(i + 1) % n]
        run = math.hypot(b[0] - a[0], b[1] - a[1])
        if e is None or run < 1e-12:
            continue
        for f in e.link_faces:
            c = plane.to2(M @ f.calc_center_median())
            side = ((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / run     # > 0: on the left
            if abs(side) > 1e-3 * tile:                                     # a wall standing on the loop: neither
                vote += 1 if side * turn > 0 else -1
    return (vote > 0) - (vote < 0)


def _nested_loops(loops, M, tile):
    """[(outline, holes)] for selected closed edge loops, in their order. A loop inside another seen square on to it
    is a hole of the smallest loop round it, and the ring between them is filled: the gap between a hole's edge and an
    island's, a pit's foot and a pillar's, or two loose loops. Not when its own faces lie round it (the edge of another
    surface's hole, filled on its own), when the faces of the loop round it lie inside that one (the edge of a piece),
    or when the ring would be steeper than about 70 degrees (two openings one above the other): those are filled one
    by one, as before."""
    if len(loops) < 2:
        return [(loop, []) for loop in loops]
    W = [[M @ v.co for v in loop] for loop in loops]
    area = [_newell(w).length / 2 for w in W]
    unit = max(area) or 1.0
    order = sorted(range(len(loops)), key=lambda i: (-round(area[i] / unit, 6), i))
    outers = []                         # [(index, plane, its 2D outline, its side, [hole indices], [hole 2D])]
    hole_of = {}
    for i in order:
        for k, plane, P2, side, holes, holes2 in reversed(outers):
            mine = [plane.to2(p) for p in W[i]]
            if not _apart_inside(P2, [mine], 1e-4 * tile):
                continue
            if any(_inside(mine[0], h) for h in holes2):
                break                   # in one of its holes, and in no smaller loop there: a loop of its own
            heights = [plane.height(p) for p in W[i]]
            drop = abs(sum(heights) / len(heights) - sum(plane.height(p) for p in W[k]) / len(W[k]))
            gap = math.sqrt(abs(_area2(P2)) / math.pi) - math.sqrt(abs(_area2(mine)) / math.pi)
            if side <= 0 and _loop_side(loops[i], plane, M, mine, tile) >= 0 and drop <= 3.0 * max(gap, 0.0):
                holes.append(i)
                holes2.append(mine)
                hole_of[i] = k
            break
        if i not in hole_of:
            plane = Plane(W[i], None)
            P2 = [plane.to2(p) for p in W[i]]
            outers.append((i, plane, P2, _loop_side(loops[i], plane, M, P2, tile), [], []))
    inner = {k: hs for k, _p, _P2, _s, hs, _h2 in outers}
    return [(loops[i], [loops[j] for j in sorted(inner[i])]) for i in range(len(loops)) if i not in hole_of]


def _single_ngons(context):
    """Whether every selected patch is one face (no two selected faces share an edge)."""
    ob = context.edit_object
    bm = bmesh.from_edit_mesh(ob.data)
    picked = [f for f in bm.faces if f.select]
    return bool(picked) and not any(g.select and g is not f for f in picked for e in f.edges for g in e.link_faces)


def _own_triangles_cross(bm, M, picked):
    """Whether the triangles Blender draws the selected faces with pass through one another (ones not sharing a
    corner)."""
    from mathutils.bvhtree import BVHTree
    tris = [t for t in bm.calc_loop_triangles() if t[0].face.index in picked]
    if len(tris) < 2:
        return False
    pts, polys, corners = [], [], []
    for t in tris:
        polys.append((len(pts), len(pts) + 1, len(pts) + 2))
        pts += [M @ lp.vert.co for lp in t]
        corners.append({lp.vert for lp in t})
    tree = BVHTree.FromPolygons(pts, polys, epsilon=0.0)
    return any(not (corners[a] & corners[b]) for a, b in tree.overlap(tree) if a != b)


def _selection_faults(context):
    """{check: words} for the hidden and crossing faults the selected faces already have, before any fill: a fill
    over them keeps the overlap, in more faces than the one n-gon, so the guard's count rises without anything new."""
    from . import mesh_workshop
    ob = context.edit_object
    bm = bmesh.from_edit_mesh(ob.data)
    picked = {f.index for f in bm.faces if f.select}
    if not picked:
        return {}
    bm.faces.ensure_lookup_table()
    found = mesh_workshop.level_audit(context, ob, bm, hidden=True)
    offenders = found.get('offenders', {})
    words = {'hidden': 'lay on or inside other faces', 'crossing': 'passed through other faces'}
    out = {k: w for k, w in words.items() if picked & set(offenders.get(k, ()))}
    if 'crossing' not in out and _own_triangles_cross(bm, ob.matrix_world, picked):
        # an n-gon bent so far that Blender's own triangles for it pass through each other: it already crossed
        # itself as it was drawn, and any one-sheet fill of that outline folds the same way
        out['crossing'] = 'folded through itself'
        out.setdefault('hidden', 'lay on or inside other faces')
    # a vertex of another face poking a hair into the selection (not on its outline): any fill edge passing it makes a
    # T-junction the selection had in all but name
    from mathutils.bvhtree import BVHTree
    M = ob.matrix_world
    sel = [bm.faces[i] for i in sorted(picked)]
    own = {v for f in sel for v in f.verts}
    pts, polys = [], []
    for f in sel:
        polys.append(tuple(range(len(pts), len(pts) + len(f.verts))))
        pts += [M @ v.co for v in f.verts]
    tree = BVHTree.FromPolygons(pts, polys)
    reach = 0.05 * E.tile_of(context, ob)
    lo = [min(p[i] for p in pts) - reach for i in range(3)]
    hi = [max(p[i] for p in pts) + reach for i in range(3)]
    for v in bm.verts:
        if v in own or v.hide:
            continue
        p = M @ v.co
        if not all(lo[i] <= p[i] <= hi[i] for i in range(3)):
            continue
        hit = tree.find_nearest(p, reach)
        if hit[0] is not None and min((p - q).length for q in pts) > reach:
            out['tees'] = 'had another face\'s corner on it'
            break
    return out


class PS1_OT_quad_fill(bpy.types.Operator):
    """Fill with quads: selected faces (an n-gon or a patch, replaced) or selected closed edge loops (holes).
A patch round a hole, or a loop inside another, is filled round the hole and the hole is kept. Odd vertex counts,
uneven sides and concave outlines are handled; you choose the concession. Where the fill as set would leave a fault
it holds first (the other method, a finer or coarser grid, the border as it is, then the outline's own triangles
joined into quads) and says what it used"""
    bl_idname = 'ps1.quad_fill'
    bl_label = 'Quad Fill'
    bl_options = {'REGISTER', 'UNDO'}

    def check_generated_geometry(self):
        # every check, less one the selection already failed before the fill (a held try: _held_tries)
        relax = getattr(self, '_qf_relax', ())
        return tuple(k for k in E.GEOMETRY_CHECKS if k not in relax) if relax else True

    method: EnumProperty(name='Method', items=[
        ('AUTO', 'Auto', 'A clean grid when one fits the outline with near-square quads (round a hole: rings of '
                         'quads), otherwise a tile grid with a blended border'),
        ('GRID', 'Clean Grid', 'One grid of quads from the border (no centre pole); corners are chosen to fit. '
                               'Fails on strongly concave outlines. Round a hole: rings of quads, which need as many '
                               'corners round the hole as round the outline'),
        ('TILES', 'Tile Grid', 'Quads on the tile lattice inside, a border band of quads and a few triangles '
                               'out to the outline. Works for any simple outline, round holes too'),
        ('ROWS', 'Border Rows', 'Where every corner of the outline takes one: a row of quads round the outline (and '
                                'out from each hole), about a Grid Size deep, corner quads at its corners, and a '
                                'clean grid or the tile grid in the middle. Elsewhere what Auto builds')],
        default='ROWS')
    odd: EnumProperty(name='Odd Count', items=[
        ('TRIANGLE', 'One Triangle', 'Keep the border as it is; one triangle inside the fill'),
        ('SPLIT', 'Split Border Edge', 'Add a vertex in the longest border edge. An open border stays all quads; '
                                       'a neighbouring quad becomes a quad and a triangle'),
        ('MERGE', 'Merge Border Edge', 'Merge the shortest border edge into one vertex. A neighbouring quad '
                                       'becomes a triangle')], default='TRIANGLE')
    border: EnumProperty(name='Border Vertices', items=[
        ('OPEN', 'Add on Open Edges', 'Add vertices along long border edges that have no face on the other side, '
                                      'about one Grid Size apart, so the fill gets even rows. Shared edges stay'),
        ('KEEP', 'Keep', 'Use the border exactly as it is'),
        ('ALL', 'Add on All Edges', 'Also add vertices along edges shared with other faces; those faces are split '
                                    'into quads and triangles to stay clean')], default='OPEN')
    cell: FloatProperty(name='Grid Size (tiles)', step=25, default=1.0, min=0.1, max=20.0,
                        description='Tile Grid quad size, Border Rows row depth, and the spacing of vertices added '
                                    'along the border')
    shift: IntProperty(name='Grid Layout', default=0, min=0, max=50,
                       description='Try the next grid layout that fits, or the next turn of rings round a hole '
                                   '(0 = the best fit)')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        for p in ('method', 'odd', 'border', 'cell', 'shift'):
            self.layout.prop(self, p)

    def execute(self, context):
        start = dict(_qf_method=self.method, _qf_cell=self.cell, _qf_border=self.border, _qf_plain=False,
                     _qf_relax=(), _qf_note='', _qf_holes=True)
        self._qf_saw_holes = False
        return E.held_retries(self, context, self._build, self._held_tries(context, start), retry_refusals=True,
                              **start)

    def _held_tries(self, context, start):
        """Before refusing: the other fill, a finer and a coarser grid, the border as it is, then the outline's own triangles joined into quads
        (round a hole: the outline's and the holes' own corners, no new vertex); and, only where the selection
        already lay on, inside or through other faces (ported levels often overlap a little), the same again with
        that check left to Check Level Mesh, said in the report. Last, where the selection has a hole and no fill
        round it was clean, all of that again as before: a patch round a hole left as it is (the other patches
        filled), loops one inside another filled one by one."""
        found = {}
        yield from self._tries(context, start, found)
        if self._qf_saw_holes:
            # one try at a time: what a try may skip is judged from the build just before it
            yield dict(start, _qf_holes=False)
            for held in self._tries(context, start, found):
                yield dict(held, _qf_holes=False)

    def _tries(self, context, start, found):
        other = 'TILES' if self.method != 'TILES' else 'AUTO'
        tries = [dict(_qf_method=other), dict(_qf_method='TILES', _qf_cell=self.cell / 2),
                 dict(_qf_method='TILES', _qf_cell=min(20.0, self.cell * 2)), dict(_qf_border='KEEP', _qf_cell=self.cell),
                 dict(_qf_plain=True, _qf_note='a grid would not fit cleanly')]

        def worth(held):
            # round holes only, judged from the build just before: Auto with no rings is the Tile Grid build, so
            # that try would build the same again; and a finer grid over a big patch takes long for one try
            if held is tries[0] and other == 'TILES' and getattr(self, '_qf_as_tiles', False):
                return False
            if held is tries[1] and getattr(self, '_qf_extent', 0.0) / (self.cell / 2) ** 2 > FINER_CELLS:
                return False
            return True
        for held in tries:
            if worth(held):
                yield held
        if 'already' not in found:
            found['already'] = _selection_faults(context)
        already = found['already']
        if already:
            note = 'the selection already ' + ' and '.join(already.values()) + ' (kept; Check Level Mesh shows where)'
            for held in [start] + tries:
                if worth(held):
                    yield dict(held, _qf_relax=tuple(already), _qf_note=note)
        if _single_ngons(context):
            # the n-gon's own triangles, as Blender draws it: where they lie on, inside or through other faces, or meet
            # another face's corner, so did the n-gon on screen (part of an n-gon under a ledge counts as hidden only
            # once it is cut up). The other checks still stand.
            yield dict(_qf_plain=True, _qf_relax=('hidden', 'crossing', 'tees'),
                       _qf_note='the n-gon was already partly on, inside or through other faces (kept as it was; '
                                'Check Level Mesh shows where)')

    @E.guarded
    def _build(self, context):
        ob, bm, paint, t = E.start(context)
        method, cell, border_mode = self._qf_method, self._qf_cell, self._qf_border
        self._skipped = self._kept_holed = self._kept_nested = False
        self._qf_as_tiles, self._qf_extent = False, 0.0
        M = ob.matrix_world
        jobs = []                                   # (loop, facing, role, example)
        faces = E.selected_faces(bm)
        if faces:
            # each connected patch is replaced, in mesh order: a set gives them in memory order, so a selection of
            # several patches was filled in another order from run to run (and paired its triangles otherwise)
            todo = set(faces)
            for seed in faces:
                if seed not in todo:
                    continue
                todo.remove(seed)
                patch, stack = {seed}, [seed]
                while stack:
                    f = stack.pop()
                    for e in f.edges:
                        for g in e.link_faces:
                            if g in todo:
                                todo.remove(g)
                                patch.add(g)
                                stack.append(g)
                loops = E.region_boundary_loops(patch)
                if not loops:
                    self._skipped = True
                    continue
                facing = Vector()
                for f in patch:
                    facing += E.normal_matrix(M) @ f.normal * f.calc_area()
                holes = []
                # an outline that passes a corner twice (a hole touching it there) as its simple loops: which way the
                # outline is walked at that corner depends on the mesh's order, so it came as one figure-eight loop
                # or as two, and was filled two ways
                simple = [part for vs, _es in loops for part in _split_at_repeats(vs)]
                split = _outer_and_holes(simple, facing, M, t) if len(simple) > 1 else None
                if len(loops) == 1 and (split is None or not self._qf_holes):
                    loop, border = loops[0]                 # one outline (one touching itself, as before)
                elif not self._qf_holes:
                    # the last held tries, as before: the patch is left as it is
                    if split is None:
                        self._skipped = True
                    else:
                        self._kept_holed = True
                    continue
                elif split is None:
                    self._skipped = True
                    continue
                else:
                    # a patch round a hole (or round faces left unselected): fill round it, the hole kept as it is
                    loop, holes = split
                    border = [e for _vs, es in loops for e in es]
                    self._qf_saw_holes = True
                roles = [paint.role_of(f) for f in patch]
                roles = [r for r in roles if r]
                role = max(set(roles), key=roles.count) if roles else None
                inner = {v for f in patch for v in f.verts} - set(loop) - {v for hole in holes for v in hole}
                inner_edges = {e for f in patch for e in f.edges} - set(border)
                # keep an example face alive until the fill is made: copy its data via a stand-in, a face of the
                # material most of the patch has (ties: the one met first in mesh order), the same face every run
                first = {}
                count = {}
                for f in (f for f in faces if f in patch):
                    first.setdefault(f.material_index, f)
                    count[f.material_index] = count.get(f.material_index, 0) + 1
                stand_in = first[max(first, key=lambda m: (count[m], -list(first).index(m)))]
                # and the atlas tile most of those faces are on, painted by hand or Sprotile
                shown = [paint.shown_tile(f) for f in faces if f in patch and f.material_index == stand_in.material_index]
                tile = max(dict.fromkeys(shown), key=shown.count)
                jobs.append([loop, facing, role, patch, inner, inner_edges, holes, stand_in, tile])
        else:
            try:
                chains = E.selected_chains(bm, M, ignore_region_inside=False)
            except ValueError as exc:
                raise E.Refuse(str(exc)) from None
            # a loop inside another is a hole in it: the ring between the two is filled (_nested_loops); the last held
            # tries fill them one by one, as before
            closed = [verts for verts, cyclic, _side in chains if cyclic]
            nested = _nested_loops(closed, M, t)
            if not self._qf_holes:
                # the last held tries, as before: one fill for each loop, the ring between them dropped
                self._kept_nested = any(holes for _verts, holes in nested)
                nested = [(v, []) for v in closed]
            for verts, holes in nested:
                jobs.append([verts, None, None, set(), set(), set(), holes, None, None])
                self._qf_saw_holes = self._qf_saw_holes or bool(holes)
            if not jobs:
                raise E.Refuse("Select faces to refill (Face Select, 3), or a closed edge loop round a hole (Edge "
                               "Select, 2; Alt+click the hole's edge). Open edge runs are not filled")
        if not jobs:
            raise E.Refuse("The selected patch's outline meets itself at a corner, or its inner outlines do not lie "
                           "inside it seen square on (a ring of walls): select a patch with one clean outline, with or "
                           "without holes inside it")
        made, notes = [], []
        as_tiles = []                   # per job: a fill round holes that Auto made with the tile grid (no rings)
        for loop, facing, role, patch, inner, inner_edges, holes, ex, tile in jobs:
            told = len(notes)
            if patch:
                stand_in_mat = ex.material_index
                stand_in_role = paint.role_of(ex)
                bmesh.ops.delete(bm, geom=list(patch), context='FACES_ONLY')
                # in mesh order, not the sets' (memory) order: what is freed first is reused first, and a border zigzag
                # of equal triangles is paired by where its edges land (a quad and a triangle swapped places from run to
                # run, seed 3 case 18)
                E.remove_loose(bm, E.in_mesh_order(bm, inner_edges, bm.edges), E.in_mesh_order(bm, inner, bm.verts))
                example = None
            else:
                stand_in_mat = stand_in_role = None
                example = None
            if holes:
                # the outline and its holes take border vertices alike, told as one; not where rings of quads fit the
                # two as they are (an open plaza rim would get more corners than the closed loop inside it)
                tally = {}
                as_they_are = (border_mode == 'OPEN' and method in {'AUTO', 'GRID', 'ROWS'} and len(holes) == 1
                               and not self._qf_plain
                               and rings_fit(ob, [v for v in loop if v.is_valid], [v for v in holes[0] if v.is_valid],
                                             facing, self.shift, strict=(method != 'GRID')))
                border_here = 'KEEP' if as_they_are else border_mode
                loop = densify_loop(bm, [v for v in loop if v.is_valid], M, cell * t, border_here, notes, tally)
                holes = [densify_loop(bm, [v for v in h if v.is_valid], M, cell * t, border_here, notes, tally)
                         for h in holes]
                if tally.get('added'):
                    notes.append(f"{tally['added']} border vertices added")
                if tally.get('fixed'):
                    notes.append(f"{tally['fixed']} neighbouring faces re-split")
            else:
                loop = densify_loop(bm, [v for v in loop if v.is_valid], M, cell * t, border_mode, notes)
            rims = [[v for v in loop if v.is_valid]] + [[v for v in h if v.is_valid] for h in holes]
            rims_before = [[M @ v.co for v in rim] for rim in rims]
            try:
                new = fill_loop(paint, ob, rims[0], method, self.odd, cell,
                                facing if facing is not None and facing.length > 1e-9 else None, self.shift,
                                role or stand_in_role, example, notes, plain=self._qf_plain, holes=rims[1:])
            except ValueError as exc:
                raise E.Refuse(str(exc)) from None
            crack = _unfilled_rim(rims, new) if new else 0
            if crack:
                # an edge of the outline or a hole that no new face takes is a crack: Check Level Mesh does not count
                # a loose or open edge, so the result check would pass it
                raise E.Refuse(f"The fill would leave {E.plural(crack, 'border edge')} with no face on its side (seen "
                               "square on, the outline folds over itself or two of its corners lie on one point). "
                               "Fill the faces in flatter parts")
            seams = _open_inside(rims, new, M, t, rims_before) if new else 0
            if seams:
                # an edge inside the fill with a face on one side only is a crack the result check would not see
                raise E.Refuse(f"The fill would leave {E.plural(seams, 'crack')} inside it")
            if stand_in_mat is not None and not paint.role_mats:
                for f in new:
                    f.material_index = stand_in_mat
            if tile is not None:
                paint.tiles.update((f, tile) for f in new)
            made += new
            as_tiles.append(bool(holes) and method == 'AUTO' and not self._qf_plain
                            and 'tile grid with a blended border' in notes[told:])
            if holes:
                W = [M @ v.co for v in rims[0]]
                span = [max(p[i] for p in W) - min(p[i] for p in W) for i in range(3)]
                span.sort()
                self._qf_extent = max(self._qf_extent, span[1] * span[2] / (t * t))
        self._qf_as_tiles = bool(as_tiles) and all(as_tiles)
        E.finish(ob, bm, select=made)
        E.record(ob, 'quad_fill', self)
        quads = sum(1 for f in made if len(f.verts) == 4)
        tris = sum(1 for f in made if len(f.verts) == 3)
        held = []
        if self._qf_method != self.method:
            held.append({'TILES': 'Tile Grid', 'ROWS': 'Border Rows'}.get(self._qf_method, 'Auto'))
        if abs(self._qf_cell - self.cell) > 1e-9:
            held.append(f'Grid Size {self._qf_cell:g}')
        if self._qf_border != self.border:
            held.append('the border as it is')
        if self._qf_note:
            notes.append(self._qf_note)
        if held and not self._qf_plain:
            notes.append('held: ' + ', '.join(held) + ' (the settings as set do not build cleanly here)')
        if getattr(self, '_skipped', False):
            notes.append('a patch whose outline meets itself, or whose inner outlines are not inside it, was skipped')
        if getattr(self, '_kept_holed', False):
            notes.append('a patch round a hole was left as it was: no fill round the hole was clean')
        if getattr(self, '_kept_nested', False):
            notes.append('each loop was filled on its own, the inner ones over the outer fill: no fill of the ring '
                         'between them was clean')
        self._said = ({'INFO'}, f"{E.plural(quads, 'quad')}, {E.plural(tris, 'triangle')}"
                                + (f" ({'; '.join(dict.fromkeys(notes))})" if notes else ''))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Merge Wall Rows
# ---------------------------------------------------------------------------

def _appearance_boundary(edge, look):
    """Whether dissolving a shared edge would erase a surface boundary (E.Appearance, exact Tint)."""
    return look.boundary(edge) is not None


class PS1_OT_merge_wall_rows(bpy.types.Operator):
    """Collapse thin stacked rows in the selected wall faces into panels near the target size. Only
row lines inside the selection are removed; columns, outlines and appearance boundaries stay"""
    bl_idname = 'ps1.merge_wall_rows'
    bl_label = 'Merge Wall Rows'
    bl_options = {'REGISTER', 'UNDO'}

    panel: FloatProperty(name='Wall Panel Target (tiles)', step=25, default=2.0, min=0.0, max=50.0, description="Rows aim for this height: the wall gets the nearest whole number of rows (a 5-tile wall at 2 has 2 rows of 2.5), never thinner than the game's wall course. 0: the course")

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.guarded
    def execute(self, context):
        ob, bm = E.begin(context)          # finds and dissolves only: no new layers
        t = E.tile_of(context, ob)
        M = ob.matrix_world
        faces = E.selected_faces(bm)
        if not faces:
            self.report({'WARNING'}, 'Select the wall faces whose rows should merge (Face Select, 3)')
            return {'CANCELLED'}
        sel = set(faces)
        untouched = set(bm.faces) - sel
        look = E.Appearance(bm, tint_tol=1e-6)      # a row line is kept on any Tint difference at all
        # horizontal edges inside the selection = row lines
        lines = []
        protected = 0
        for e in E.edges_of(bm, faces):
            if len(e.link_faces) != 2 or not all(f in sel for f in e.link_faces):
                continue
            a, b = M @ e.verts[0].co, M @ e.verts[1].co
            d = b - a
            if d.length < 1e-9 or abs(d.normalized().z) > 0.35:
                continue
            if not all(E.is_vertical(f, M, 0.6) for f in e.link_faces):
                continue
            if _appearance_boundary(e, look):
                protected += 1
                continue
            lines.append(e)
        if not lines:
            self.report({'INFO'}, 'No removable row lines inside the selected wall faces'
                        + (f'; {protected} appearance boundaries protected' if protected else ''))
            return {'FINISHED'}
        # each wall on its own (the selected faces an edge joins): two walls standing at different heights each get
        # the rows that fit their own height, where one row set for the whole selection put a wall from 1 to 5 tiles
        # on rows at 1, 2 and 5
        tol = 0.05 * t
        _spacing, course, _step, _rise = E.game_profile(context)
        owner = {}
        for f in faces:
            if f in owner:
                continue
            owner[f] = f
            stack = [f]
            while stack:
                g = stack.pop()
                for e in g.edges:
                    for h in e.link_faces:
                        if h in sel and h not in owner:
                            owner[h] = f
                            stack.append(h)
        walls = {}
        for f in faces:
            walls.setdefault(owner[f], []).append(f)
        doomed, removed, counted = [], 0, 0
        for wall in walls.values():
            mine = set(wall)
            levels = []
            for e in sorted((e for e in lines if e.link_faces[0] in mine),
                            key=lambda e: ((M @ e.verts[0].co).z + (M @ e.verts[1].co).z) / 2):
                z = ((M @ e.verts[0].co).z + (M @ e.verts[1].co).z) / 2
                if levels and abs(levels[-1][0] - z) <= tol:
                    levels[-1][1].append(e)
                else:
                    levels.append([z, [e]])
            if not levels:
                continue
            zs = [(M @ v.co).z for f in wall for v in f.verts]
            zlo, zhi = min(zs), max(zs)
            span = zhi - zlo
            want = E.row_count(span / t, course, self.panel)      # never thinner than the course; 0: the course
            keep = set()
            for kz in (zlo + span * k / want for k in range(1, want)):
                best = min(range(len(levels)), key=lambda i: abs(levels[i][0] - kz))
                if abs(levels[best][0] - kz) < span / (2 * want):
                    keep.add(best)
            doomed += [e for i, (z, es) in enumerate(levels) if i not in keep for e in es]
            removed += len(levels) - len(keep)
            counted += len(levels)
        before = len(faces)
        region_verts = {v for f in faces for v in f.verts}
        if doomed:
            # the row vertices left between two edges go, except at a corner of the wall's outline (a gable's eaves,
            # which Blender's Dissolve Edges took, cutting the corner off)
            _dissolve_loop(bm, doomed)

        def merged():
            return [f for f in bm.faces if f.is_valid and f not in untouched
                    and all(v in region_verts for v in f.verts)]
        result = merged()
        ngons = [f for f in result if len(f.verts) > 4]
        # a merged panel whose side still carries a row vertex shared with a neighbour is an n-gon:
        # split it back into a quad and triangles at that vertex
        for f in ngons:
            if not f.is_valid:
                continue
            try:
                bmesh.ops.triangulate(bm, faces=[f], quad_method='BEAUTY', ngon_method='BEAUTY')
            except Exception:
                pass                     # counted and reported below: never left silently
        # Split panels pair back up through the shared join, which never joins across a role, band, UV or
        # Tint boundary (it marks them as temporary seams; the user's own seams stay as they were).
        E.join_tris(bm, [f for f in merged() if len(f.verts) == 3], matrix=M, **E.JOIN_LIMITS['rows'])
        result = merged()
        left = [f for f in result if len(f.verts) > 4]
        E.finish(ob, bm, select=left or result)
        E.record(ob, 'merge_wall_rows', self)
        after = len(result)
        if left:
            self.report({'WARNING'}, f"{len(left)} merged panel{'s' if len(left) != 1 else ''} could not be split "
                                     f"back into quads and triangles and {'are' if len(left) != 1 else 'is'} still "
                                     f"an n-gon (selected). Undo, or triangulate {'them' if len(left) != 1 else 'it'} "
                                     f"(Ctrl+T)")
            return {'FINISHED'}
        self.report({'INFO'}, f"{removed} of {counted} row lines removed; "
                              f"{before} faces became {after}"
                              + (f"; {len(ngons)} panel{'s' if len(ngons) != 1 else ''} kept a vertex on a side, a "
                                 f"corner of the wall's outline or one a neighbour shares (a triangle there)"
                                 if ngons else '')
                              + (f'; {protected} appearance boundaries protected' if protected else ''))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Find Unjoined Contacts
# ---------------------------------------------------------------------------

def _weld_world(bm, vertices, matrix, distance):
    """Weld to stable existing representatives using the actual world distance.

    A local-space scalar tolerance cannot handle non-uniform scale or shear.
    Each group is a star around its representative, so chaining nearby points
    cannot drag a vertex to a representative outside the requested distance.
    """
    bm.verts.index_update()
    vertices = sorted((v for v in vertices if v.is_valid), key=lambda v: v.index)
    kd = kdtree.KDTree(len(vertices))
    positions = [matrix @ v.co for v in vertices]
    for i, co in enumerate(positions):
        kd.insert(co, i)
    kd.balance()
    targetmap = {}
    for i, target in enumerate(vertices):
        if target in targetmap:
            continue
        for _co, j, _dist in kd.find_range(positions[i], distance):
            source = vertices[j]
            if j > i and source not in targetmap:
                targetmap[source] = target
    held = _hold_overshared(targetmap)
    if targetmap:
        bmesh.ops.weld_verts(bm, targetmap=targetmap)
    return held


def _hold_overshared(targetmap):
    """Take out of `targetmap` (in place) every weld that would leave an edge with three or more faces, and return
    the vertices held back.

    Two separate edges become one when both their ends weld together. That is the point of a weld between open
    edges (one face each), but a piece standing flush on another's edge (a ring wall on a plinth's rim, its bottom
    edge on the edge between the rim's top and side) would give that edge a third face: the non-manifold fin the
    original levels never have. Those contacts are left as they are, for the user to move or cut."""
    held = set()
    for _pass in range(16):
        if not targetmap:
            break
        rep = lambda v: targetmap.get(v, v)
        involved = set(targetmap) | set(targetmap.values())
        groups = {}
        for e in {e for v in involved for e in v.link_edges}:
            key = frozenset((rep(e.verts[0]), rep(e.verts[1])))
            if len(key) == 2:
                edges, faces = groups.setdefault(key, (set(), set()))
                edges.add(e)
                faces.update(e.link_faces)
        bad = [edges for edges, faces in groups.values() if len(edges) > 1 and len(faces) > 2]
        if not bad:
            break
        for edges in bad:
            for e in edges:
                for v in e.verts:
                    if v in targetmap:
                        held.add(v)
                        held.add(targetmap.pop(v))
    return held


def join_to_existing(bm, matrix, fresh, distance, only=None, hold=False):
    """Join vertices a builder just made (`fresh`) to the open geometry that was already there.

    A fresh vertex that lands on an existing open vertex is merged into it; one that lands on an existing
    open edge splits that edge and merges into the new vertex. Only fresh vertices ever move or go, and
    only open edges (one face) are split, so a closed surface is never given a third face on an edge.
    `only` (a set of vertices): join to nothing but the edges and vertices among them, and hold back a merge that
    would give an edge three faces. `hold`: hold back such merges whatever `only` is. Returns the number of fresh
    vertices that were joined.
    """
    # Lists in the order given, sets only to look things up: a set's order (by memory address) would let the same
    # join come out differently from run to run where a vertex is equally near two edges or anchors.
    order = [v for v in dict.fromkeys(fresh) if v.is_valid]
    fresh = set(order)
    if not fresh:
        return 0
    only = None if only is None else set(only)
    made = []
    for _pass in range(8):
        movers = [v for v in order if v.is_valid]
        kd = kdtree.KDTree(len(movers))
        W = {}
        for i, v in enumerate(movers):
            W[v] = matrix @ v.co
            kd.insert(W[v], i)
        kd.balance()
        splits = {}
        for e in bm.edges:
            # open geometry: an edge with one face, or a loose edge (the foot of an opening cut where a wall stood on
            # nothing keeps its floor line as loose edges until the piece welds onto it)
            if not (e.is_boundary or e.is_wire) or e.hide or any(v in fresh for v in e.verts):
                continue
            if only is not None and not (e.verts[0] in only and e.verts[1] in only):
                continue
            a, b = matrix @ e.verts[0].co, matrix @ e.verts[1].co
            length = (b - a).length
            if length < 1e-12:
                continue
            for _co, j, _dist in kd.find_range((a + b) / 2, length / 2 + distance):
                v = movers[j]
                f = (W[v] - a).dot(b - a) / (length * length)
                if 1e-4 < f < 1 - 1e-4 and (a.lerp(b, f) - W[v]).length <= distance:
                    best = splits.get(e)
                    if best is None or abs(f - 0.5) < abs(best[1] - 0.5):
                        splits[e] = (v, f)
        if not splits:
            break
        for e, (v, f) in sorted(splits.items(), key=lambda kv: -kv[1][1]):
            if e.is_valid and v.is_valid:
                _ne, nv = bmesh.utils.edge_split(e, e.verts[0], f)
                made.append(nv)
                if only is not None:
                    only.add(nv)            # the two halves of a split edge are still among them
        E.split_ngons_at(made)          # the existing face beside each split edge gained a corner
    anchors = [v for v in dict.fromkeys(made + [v for e in bm.edges if (e.is_boundary or e.is_wire) and not e.hide
                                                 for v in e.verts if v not in fresh
                                                 and (only is None or v in only)]) if v.is_valid]
    if not anchors:
        return 0
    kd = kdtree.KDTree(len(anchors))
    for i, v in enumerate(anchors):
        kd.insert(matrix @ v.co, i)
    kd.balance()
    targetmap = {}
    for v in order:
        if not v.is_valid:
            continue
        hits = sorted(kd.find_range(matrix @ v.co, distance), key=lambda h: h[2])
        for _co, j, _dist in hits:
            anchor = anchors[j]
            if anchor.is_valid and not any(e.other_vert(v) is anchor for e in v.link_edges):
                targetmap[v] = anchor
                break
    if only is not None or hold:
        _hold_overshared(targetmap)
    if targetmap:
        bmesh.ops.weld_verts(bm, targetmap=targetmap)
    return len(targetmap)


class PS1_OT_find_unjoined(bpy.types.Operator):
    """Select vertices where two surfaces touch without sharing vertices: duplicates at the same place and
open-edge vertices lying on another open edge. Weld joins them, except where joining would give an edge three
faces (those stay selected)"""
    bl_idname = 'ps1.find_unjoined'
    bl_label = 'Find Unjoined Contacts'
    bl_options = {'REGISTER', 'UNDO'}

    distance: FloatProperty(name='Distance (tiles)', step=1, default=0.02, min=0.0001, max=2.0, description="How close two vertices, or a vertex and an open edge, must be (tiles) to count as touching without being joined")
    weld: BoolProperty(name='Weld', default=False,
                       description='Merge the duplicates and split open edges where a vertex touches them')
    scope: EnumProperty(name='Look At', items=[
        ('OPEN', 'Open Edges', 'Only vertices on open (boundary) edges: where separate surfaces meet'),
        ('ALL', 'All Vertices', 'Every visible vertex')], default='OPEN')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.guarded
    def execute(self, context):
        ob, bm = E.begin(context)          # finds and dissolves only: no new layers
        t = E.tile_of(context, ob)
        M = ob.matrix_world
        d = self.distance * t
        every = self.scope == 'ALL'
        cand = [v for v in bm.verts if not v.hide and (every or v.is_boundary)]
        W = {v: M @ v.co for v in cand}
        kd = kdtree.KDTree(len(cand))
        for i, v in enumerate(cand):
            kd.insert(W[v], i)
        kd.balance()
        dup_pairs = []
        for i, v in enumerate(cand):
            for _co, j, _dist in kd.find_range(W[v], d):
                if j > i and E.edge_between(v, cand[j]) is None:
                    dup_pairs.append((v, cand[j]))
        # T-junctions: an open vertex on another open edge
        tees = []
        open_edges = [e for e in bm.edges if e.is_boundary and not e.hide]
        for e in open_edges:
            a, b = M @ e.verts[0].co, M @ e.verts[1].co
            L = (b - a).length
            if L < 1e-12:
                continue
            mid = (a + b) / 2
            for _co, j, _dist in kd.find_range(mid, L / 2 + d):
                v = cand[j]
                if v in e.verts or not v.is_boundary:
                    continue
                p = W[v]
                f = max(0.0, min(1.0, (p - a).dot(b - a) / (L * L)))
                if 1e-4 < f < 1 - 1e-4 and (a.lerp(b, f) - p).length <= d:
                    tees.append((e, v, f))
        best = {}
        for e, v, f in tees:                       # one weld point per open edge per pass
            if e not in best or abs(f - 0.5) < abs(best[e][2] - 0.5):
                best[e] = (e, v, f)
        extra = len(tees) - len(best)
        tees = list(best.values())
        found = {v for pair in dup_pairs for v in pair} | {v for _e, v, _f in tees}
        welded = 0
        held = set()
        if self.weld and (dup_pairs or tees):
            # split edges at touching vertices, then merge everything within the distance
            split = []
            for e, v, f in sorted(tees, key=lambda x: -x[2]):
                if e.is_valid and v.is_valid:
                    _ne, nv = bmesh.utils.edge_split(e, e.verts[0], f)
                    found.add(nv)
                    split.append(nv)
            E.split_ngons_at(split)
            for nv in split:            # a triangle beside a split edge took a corner on its side: two triangles
                if nv.is_valid:
                    E.split_straight_corners(list(nv.link_faces), at=nv)
            targets = [v for v in found if v.is_valid]
            before = len(bm.verts)
            held = {v for v in _weld_world(bm, targets, M, d) if v.is_valid}
            welded = before - len(bm.verts)
        # After a weld, select only what is still unjoined: the contacts held back, if any
        E.finish(ob, bm, select=list(held) if held else [v for v in found if v.is_valid])
        if self.weld:
            E.record(ob, 'find_unjoined_weld', self)
        message = (f"{E.plural(len(dup_pairs), 'duplicate pair')}, "
                   f"{E.plural(len(tees), 'vertex', 'vertices')} touching an open edge"
                   + (f"; {E.plural(welded, 'vertex', 'vertices')} merged" if self.weld else
                      ('; enable Weld to join' if found else ''))
                   + (f"; {extra} more on edges already used: run again" if extra else ''))
        if held:
            self.report({'WARNING'}, message + f"; {E.plural(len(held), 'vertex', 'vertices')} left unwelded and "
                                               "selected: welding them would give an edge three faces (a piece "
                                               "standing flush on another's edge). Move it in off the edge, or cut it")
        else:
            self.report({'INFO'}, message)
        return {'FINISHED'}


class PS1_OT_match_facing(bpy.types.Operator):
    """Turn the selected faces so they face the same way as the faces round them. Each connected patch is
made consistent, then agrees with its unselected neighbours; a patch with none faces up (a floor or deck),
or, standing upright (a free-standing wall), the way most of it faced. Unlike Blender's Recalculate Outside
it is safe on open surfaces and mirrored objects. Nothing selected: the whole mesh"""
    bl_idname = 'ps1.match_facing'
    bl_label = 'Match Facing'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.guarded
    def execute(self, context):
        from . import edit_fill
        ob, bm = E.begin(context)
        faces = E.selected_faces(bm) or [f for f in bm.faces if not f.hide]
        if not faces:
            raise E.Refuse('This mesh has no visible faces to turn (Alt+H reveals hidden ones)')
        before = {f: f.normal.copy() for f in faces}
        edit_fill._orient(bm, faces, ob.matrix_world, keep=True)
        turned = 0
        for f in faces:
            f.normal_update()
            turned += f.normal.dot(before[f]) < 0
        E.finish(ob, bm)
        E.record(ob, 'match_facing', self)
        self.report({'INFO'}, f"Turned {E.plural(turned, 'face')} of {len(faces)}" if turned
                    else f"All {E.plural(len(faces), 'face')} already face the right way")
        return {'FINISHED'}


class PS1_OT_cut_at_tile_line(bpy.types.Operator):
    """Cut the selected faces along a world tile line (X = n tiles, Y = n tiles, or a height), or along every
tile line that crosses them, so a wall or footing can start exactly on the lattice. The cuts are left selected"""
    bl_idname = 'ps1.cut_at_tile_line'
    check_generated_geometry = True
    bl_label = 'Cut at Tile Line'
    bl_options = {'REGISTER', 'UNDO'}

    axis: EnumProperty(name='Across', items=[
        ('X', 'X', 'A line of constant X (tiles)'), ('Y', 'Y', 'A line of constant Y (tiles)'),
        ('Z', 'Z', 'A height (tiles)'),
        ('XY', 'X and Y', 'Both: a line of constant X and one of constant Y')], default='X')
    every: BoolProperty(name='Every Tile Line', default=False,
                        description='Cut at every tile line crossing the selection instead of one')
    through_active: BoolProperty(name='Through Active Vertex', default=False,
                                 description='Cut on the tile line nearest the active vertex (Shift+click a vertex '
                                             'last) instead of the Line typed below; with none, nearest the middle '
                                             'of the selection')
    line: FloatProperty(name='Line (tiles)', step=25, default=0.0, min=-10000.0, max=10000.0,
                        description='World coordinate of the one line, in tiles. A line outside the selection '
                                    'cuts on the tile line inside it nearest to it')
    step: FloatProperty(name='Spacing (tiles)', step=25, default=1.0, min=0.05, max=100.0,
                        description='With Every Tile Line: the spacing of the lines')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'axis')
        lay.prop(self, 'every')
        if self.every:
            lay.prop(self, 'step')
        else:
            lay.prop(self, 'through_active')
            row = lay.row()
            row.enabled = not self.through_active
            row.prop(self, 'line')

    @E.guarded
    def execute(self, context):
        ob, bm, paint, t = E.start(context)
        faces = [f for f in bm.faces if f.select]
        if not faces:
            self.report({'WARNING'}, 'Select the faces to cut (Face Select, 3)')
            return {'CANCELLED'}
        M = ob.matrix_world
        inv = M.inverted_safe()
        active = None
        held = []
        if self.through_active and not self.every:
            active = bm.select_history.active
            if not isinstance(active, bmesh.types.BMVert):
                # no active vertex: the middle of the selection stands in for it
                pts = [M @ v.co for f in faces for v in f.verts]
                active = sum(pts, Vector()) / len(pts)
                held.append('no active vertex, so the tile line nearest the middle of the selection')
            else:
                active = M @ active.co
        plan = []                                       # (axis index, [world coordinates])
        for k in ([0, 1] if self.axis == 'XY' else ['XYZ'.index(self.axis)]):
            coords = [(M @ v.co)[k] for f in faces for v in f.verts]
            lo, hi = min(coords), max(coords)
            if self.every:
                s = self.step * t
                lines = [i * s for i in range(int(math.floor(lo / s)) + 1, int(math.ceil(hi / s)))]
            elif active is not None:
                lines = [math.floor(active[k] / t + 0.5) * t]   # the tile line nearest the active vertex
            else:
                lines = [self.line * t]
            lines = [c for c in lines if lo + 1e-6 * t < c < hi - 1e-6 * t]
            if not lines and not self.every:
                # the line asked for misses the selection (Line's default, 0, is the world's
                # origin): cut on the tile line inside the selection nearest it, and say so
                want = (active[k] if active is not None else self.line * t)
                inside = [i * t for i in range(int(math.floor(lo / t)) + 1, int(math.ceil(hi / t)))
                          if lo + 1e-6 * t < i * t < hi - 1e-6 * t]
                if inside:
                    lines = [min(inside, key=lambda c: (abs(c - want), c))]
                    held.append(f"{'XYZ'[k]} = {lines[0] / t:g} tiles, the tile line inside the selection nearest "
                                f"{want / t:g}" + (' (the active vertex)' if active is not None else ''))
            if lines:
                plan.append((k, lines))
                if not self.every and self.axis != 'XY':
                    self.line = lines[0] / t            # shown in F9
        if not plan:
            self.report({'WARNING'}, 'No tile line crosses the selected faces: the selection lies between two tile '
                        'lines. Select faces that reach across one, or turn on Every Tile Line with a smaller Spacing')
            return {'CANCELLED'}
        cut_edges = []
        geom = list(dict.fromkeys(list(faces) + [e for f in faces for e in f.edges] + [v for f in faces for v in f.verts]))
        for k, c in ((k, c) for k, lines in plan for c in lines):
            normal_world = Vector((0.0, 0.0, 0.0))
            normal_world[k] = 1.0
            # A world plane carried into object space: the normal transforms by the inverse transpose.
            n_local = (M.to_3x3().transposed() @ normal_world)
            if n_local.length < 1e-12:
                raise E.Refuse('The object is scaled to zero along that axis, so it cannot be cut across it. Pick another '
                               'Across, or set a non-zero Scale (Object Mode, N panel > Item)')
            n_local.normalize()
            point = inv @ (normal_world * c)
            result = bmesh.ops.bisect_plane(bm, geom=[g for g in geom if g.is_valid], dist=1e-5 * t,
                                            plane_co=point, plane_no=n_local, use_snap_center=False,
                                            clear_outer=False, clear_inner=False)
            cut = [g for g in result['geom_cut'] if isinstance(g, bmesh.types.BMEdge)]
            cut_edges += cut
            geom = list(dict.fromkeys([g for g in result['geom'] if g.is_valid]))
        # A line crossing a face that is not square to it leaves a 5-gon beside a triangle: keep to quads and
        # triangles, as the levels do. Only the faces the cuts reached (every corner a cut adds is an end of a cut
        # edge, including on an unselected face beside the selection): an n-gon elsewhere in the level is left alone.
        ngons = list(dict.fromkeys(f for e in cut_edges if e.is_valid for v in e.verts for f in v.link_faces
                                   if len(f.verts) > 4))
        if ngons:
            bmesh.ops.triangulate(bm, faces=ngons, quad_method='BEAUTY', ngon_method='BEAUTY')
        # a triangle beside the selection that a cut put a corner on is a quad with a straight corner: two triangles
        for v in dict.fromkeys(v for e in cut_edges if e.is_valid for v in e.verts):
            E.split_straight_corners(list(v.link_faces), at=v)
        bm.faces.ensure_lookup_table()
        E.finish(ob, bm, select=[e for e in cut_edges if e.is_valid])
        E.record(ob, 'cut_at_tile_line', self)
        count = sum(len(lines) for _k, lines in plan)
        if self.every:
            where = f"across {self.axis}"
        else:
            where = 'at ' + ', '.join(f"{'XYZ'[k]} = {c / t:g}" for k, lines in plan for c in lines) + ' tiles'
        self._said = ({'WARNING'} if held else {'INFO'}, f"{E.plural(count, 'cut')} {where}; the new edges are "
                      f"selected" + ''.join(f'; {h}' for h in held))        # said once the result check lets it stand
        return {'FINISHED'}


class PS1_OT_subdivide_edges_tiles(bpy.types.Operator):
    """Split the selected edges so each part is about a tile long (or the length you set), in world units.
Faces beside a split edge are re-split into quads and triangles, never left with extra corners.
Wall from Edges, Quad Fill and the other builders then make one row or column per part"""
    bl_idname = 'ps1.subdivide_edges_tiles'
    check_generated_geometry = True
    bl_label = 'Subdivide Edges by Tiles'
    bl_options = {'REGISTER', 'UNDO'}

    size: FloatProperty(name='Part Length (tiles)', step=25, default=1.0, min=0.05, max=100.0,
                        description='Each selected edge is split into parts about this long; an edge already '
                                    'shorter than one and a half parts is left alone')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.guarded
    def execute(self, context):
        ob, bm, paint, t = E.start(context)
        M = ob.matrix_world
        size = self.size * t
        edges = [e for e in bm.edges if e.select]
        if not edges:
            self.report({'WARNING'}, 'Select the edges to subdivide (Edge Select, 2)')
            return {'CANCELLED'}
        touched = set()
        runs = []                     # the vertices along each selected edge, in order, after splitting
        added = 0
        for e in edges:
            a, b = e.verts
            L = (M @ b.co - M @ a.co).length
            k = int(round(L / size))
            run = [a]
            if k >= 2:
                touched.update(e.link_faces)
                seg, cur = e, a
                for j in range(k - 1):
                    _ne, nv = bmesh.utils.edge_split(seg, cur, 1.0 / (k - j))
                    run.append(nv)
                    added += 1
                    seg, cur = E.edge_between(nv, b), nv
            run.append(b)
            runs.append(run)
        if not added:
            self.report({'INFO'}, f'Every selected edge is already shorter than {1.5 * self.size:g} tiles')
            return {'CANCELLED'}
        fixed = resplit_faces(bm, touched)
        parts = [E.edge_between(run[i], run[i + 1]) for run in runs for i in range(len(run) - 1)]
        E.finish(ob, bm, select=[e for e in parts if e is not None])
        E.record(ob, 'subdivide_edges_tiles', self)
        self._said = ({'INFO'}, f"{E.plural(added, 'vertex', 'vertices')} added: {E.plural(len(parts), 'part')} "
                                f"selected" + (f"; {E.plural(fixed, 'face')} beside them re-split" if fixed else ''))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Triangles to Quads and Tidy Quads
# ---------------------------------------------------------------------------

def _work_faces(bm):
    """(faces to work on, whether they are a selection): the selected faces, or every visible face."""
    picked = [f for f in bm.faces if f.select and not f.hide]
    return (picked, True) if picked else ([f for f in bm.faces if not f.hide], False)


TRI_REASONS = (('role', 'across a surface-role or band boundary'), ('tint', 'across a Tint change'),
               ('uv', 'across a UV break'), ('material', 'across a material change'),
               ('seam', 'at a seam or sharp edge'),
               ('shape', 'too bent or too thin to pair (Flatness / Shape Limit), or the odd one out'),
               ('alone', 'with no triangle beside them'))


def tri_reason_text(reasons):
    return ', '.join(f"{reasons[key]} {text}" for key, text in TRI_REASONS if reasons.get(key))


class PS1_OT_triangles_to_quads(bpy.types.Operator):
    """Pair triangles back into quads, in the selected faces or the whole mesh. Two triangles join only where
they read as one surface: the same surface role, Tint, material and UVs on both sides, and within the
flatness and shape limits. No n-gon is made, no open edge is touched and no vertex moves; the report says
how many triangles stayed and why"""
    bl_idname = 'ps1.triangles_to_quads'
    bl_label = 'Triangles to Quads'
    bl_options = {'REGISTER', 'UNDO'}

    face_angle: FloatProperty(name='Flatness Limit', subtype='ANGLE', default=E.JOIN_LIMITS['user']['face_angle'],
                              min=0.0, max=math.radians(180),
                              description='Join two triangles only when they fold by less than this')
    shape_angle: FloatProperty(name='Shape Limit', subtype='ANGLE', default=E.JOIN_LIMITS['user']['shape_angle'],
                               min=0.0, max=math.radians(180),
                               description='How far from a rectangle the joined quad may be (smaller: only '
                                           'well-shaped quads)')
    keep_render_diagonal: BoolProperty(name='Keep Render Diagonal', default=False,
                                       description='Keep Blender drawing the same triangles and exact corner UVs '
                                                   'and Tint. Joins convex pairs that fold by at most 0.25 degrees')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def execute(self, context):
        if self.keep_render_diagonal:
            ob = context.edit_object
            if ob is None:
                return {'CANCELLED'}
            mesh = ob.data
            if mesh.has_custom_normals or mesh.shape_keys is not None:
                self.report({'WARNING'}, 'Keep Render Diagonal needs a mesh without custom normals or shape keys')
                return {'CANCELLED'}
        return self._join(context)

    @E.guarded
    def _join(self, context):
        ob, bm = E.begin(context)          # joins only: no new layers
        faces, picked = _work_faces(bm)
        tris = [f for f in faces if len(f.verts) == 3]
        where = 'the selected faces' if picked else 'the mesh'
        if not tris:
            self.report({'INFO'}, f'No triangles in {where}')
            return {'FINISHED'}
        if self.keep_render_diagonal:
            made, left = E.join_tris_preserving_diagonal(ob, bm, tris, self.face_angle, self.shape_angle)
            if not made:
                self.report({'INFO'}, f'No matching, nearly flat triangle pairs in {where}')
                return {'CANCELLED'}
        else:
            made, left = E.join_tris(bm, tris, face_angle=self.face_angle, shape_angle=self.shape_angle,
                                     matrix=ob.matrix_world)
        reasons = E.why_triangles_stay(bm, left)
        E.finish(ob, bm, select=(made + left) if picked else None, preserve_uv=made if self.keep_render_diagonal else ())
        E.record(ob, 'triangles_to_quads', self)
        msg = f"{E.plural(len(made), 'pair')} of triangles joined into quads in {where}"
        if left:
            msg += f"; {E.plural(len(left), 'triangle')} left: {tri_reason_text(reasons)}"
        self.report({'INFO'}, msg)
        return {'FINISHED'}


def _plane_axes(normal):
    """The two world axes a face's tile lines run along (the way Paint.project_uvs maps it)."""
    ax, ay, az = (abs(c) for c in normal)
    return (0, 1) if az >= max(ax, ay) else (1, 2) if ax >= ay else (0, 2)


def _on_tile_line(pa, pb, axes, t, tol):
    for k in axes:
        if abs(pa[k] - pb[k]) <= tol and abs(pa[k] / t - round(pa[k] / t)) * t <= tol:
            return True
    return False


def _straight(a, b, c, cos_limit):
    """True when b lies on the straight line a -> c (world points)."""
    d1, d2 = b - a, c - b
    if d1.length < 1e-12 or d2.length < 1e-12:
        return False
    return d1.normalized().dot(d2.normalized()) >= cos_limit


def _opposite_edge(e, v):
    """At a vertex with four edges and four faces, the edge straight across from e (sharing no face with it)."""
    if len(v.link_edges) != 4 or len(v.link_faces) != 4:
        return None
    fs = set(e.link_faces)
    across = [x for x in v.link_edges if x is not e and not (set(x.link_faces) & fs)]
    return across[0] if len(across) == 1 else None


class _Tidy:
    """One pass of Tidy Quads: the straight lines (full edge-loop segments) that can go."""

    def __init__(self, bm, M, region, t, keep_tile_lines, max_side, flat_angle):
        self.bm, self.M, self.t = bm, M, t
        self.region = region
        self.keep, self.max_side = keep_tile_lines, max_side
        self.cos_flat = math.cos(flat_angle)
        self.cos_line = math.cos(math.radians(0.5))
        self.look = E.Appearance(bm)
        self.nm = E.normal_matrix(M)
        self.tol = 1e-4 * t
        self.W = {}

    def w(self, v):
        p = self.W.get(v)
        if p is None:
            p = self.W[v] = self.M @ v.co
        return p

    def classify(self):
        """{edge: None (can go) or why it stays} for the edges between two quads of the region."""
        out = {}
        for e in E.edges_of(self.bm, self.region):
            fs = e.link_faces
            if len(fs) != 2 or not all(f in self.region and len(f.verts) == 4 for f in fs):
                continue
            if self.look.boundary(e) is not None:
                out[e] = 'look'
                continue
            n0, n1 = ((self.nm @ f.normal).normalized() for f in fs)
            if n0.dot(n1) < self.cos_flat:
                out[e] = 'fold'
                continue
            if self.keep and _on_tile_line(self.w(e.verts[0]), self.w(e.verts[1]), _plane_axes(n0), self.t, self.tol):
                out[e] = 'tile'
                continue
            out[e] = None
        return out

    def chain(self, e0, ok):
        """The straight run of removable edges through e0, as (edges, vertices in order)."""
        edges, verts = [e0], list(e0.verts)
        for end in (0, 1):
            e = e0 if end == 0 else edges[-1]
            while True:
                v = verts[0] if end == 0 else verts[-1]
                e = edges[0] if end == 0 else edges[-1]
                o = _opposite_edge(e, v)
                if o is None or ok.get(o, 'x') is not None or o in edges:
                    break
                nxt = o.other_vert(v)
                prev = e.other_vert(v)
                if not _straight(self.w(prev), self.w(v), self.w(nxt), self.cos_line):
                    break
                if end == 0:
                    edges.insert(0, o)
                    verts.insert(0, nxt)
                else:
                    edges.append(o)
                    verts.append(nxt)
        return edges, verts

    def check(self, edges, verts):
        """None when the line can go (every vertex on it is left between two straight edges and then removed,
        so no n-gon or T-junction is made), else why not: 'inside', 'bent', 'look' or 'size'."""
        line = set(edges)
        for i, v in enumerate(verts):
            mine = [x for x in v.link_edges if x in line]
            perp = [x for x in v.link_edges if x not in line]
            end = i in (0, len(verts) - 1)
            if len(perp) != 2:
                return 'inside'
            if end and (len(v.link_edges) != 3 or len(v.link_faces) != 2
                        or not all(len(x.link_faces) == 1 for x in perp)):
                return 'inside'       # the line ends on faces it does not part: an n-gon or a T-junction
            a, b = (x.other_vert(v) for x in perp)
            pa, pv, pb = self.w(a), self.w(v), self.w(b)
            if not _straight(pa, pv, pb, self.cos_line):
                return 'bent'
            la, lb = (pv - pa).length, (pb - pv).length
            if self.max_side > 0 and la + lb > self.max_side + self.tol:
                return 'size'
            frac = la / max(la + lb, 1e-12)
            for e in mine:
                f1, f2 = e.link_faces
                if b in f1.verts:
                    f1, f2 = f2, f1
                if a not in f1.verts or b not in f2.verts:
                    return 'inside'
                lv1 = next(lp for lp in f1.loops if lp.vert is v)
                la1 = next(lp for lp in f1.loops if lp.vert is a)
                lb2 = next(lp for lp in f2.loops if lp.vert is b)
                if not self._between(lv1, la1, lb2, frac):
                    return 'look'
        return None

    def _between(self, lv, la, lb, frac):
        """The corner at the removed vertex is what the merged face will show there: UV and Tint in line."""
        for layer in self.look.uv:
            if (la[layer].uv.lerp(lb[layer].uv, frac) - lv[layer].uv).length > 1e-4:
                return False
        for layer in self.look.colour:
            if any(abs(x + (y - x) * frac - z) > self.look.tint_tol
                   for x, y, z in zip(la[layer], lb[layer], lv[layer])):
                return False
        return True

    def lines(self):
        """([(edges, verts)] that can go, {reason: count} for what stays)."""
        ok = self.classify()
        why = {}
        for reason in ok.values():
            if reason is not None:
                why[reason] = why.get(reason, 0) + 1
        seen, good = set(), []
        for e in sorted((e for e, r in ok.items() if r is None), key=lambda e: e.index):
            if e in seen:
                continue
            edges, verts = self.chain(e, ok)
            seen.update(edges)
            reason = self.check(edges, verts)
            if reason is None:
                good.append((edges, verts))
            else:
                why[reason] = why.get(reason, 0) + 1
        return good, why


TIDY_REASONS = (('tile', 'edge on a tile line', 'edges on tile lines'),
                ('look', 'edge or line at a role, Tint, UV or material change',
                 'edges or lines at role, Tint, UV or material changes'),
                ('fold', 'edge between faces that are not flat with each other',
                 'edges between faces that are not flat with each other'),
                ('inside', 'line that ends on faces it does not part (it would leave an n-gon or a T-junction)',
                 'lines that end on faces they do not part (they would leave an n-gon or a T-junction)'),
                ('bent', 'line whose crossing edges are not straight', 'lines whose crossing edges are not straight'),
                ('size', 'line that would make a quad bigger than the limit',
                 'lines that would make quads bigger than the limit'))


class PS1_OT_tidy_quads(bpy.types.Operator):
    """Merge flat quads of the same surface into bigger quads, in the selected faces or the whole mesh, by
removing whole straight lines of edges whose vertices each sit between two straight edges, so no n-gon or
T-junction appears. Role, Tint, UV and material boundaries stay. Keep Tile Lines (on) never removes an edge on
a tile line, so each face still takes one atlas cell; the report lists what was merged and what stayed"""
    bl_idname = 'ps1.tidy_quads'
    bl_label = 'Tidy Quads'
    bl_options = {'REGISTER', 'UNDO'}

    keep_tile_lines: BoolProperty(name='Keep Tile Lines', default=True,
                                  description='Never remove an edge lying on a tile line, and never make a quad '
                                              'bigger than one tile, so one face still maps one whole atlas cell '
                                              '(RULEBOOK 58). Off: merge across tile lines up to Max Quad Size')
    max_size: FloatProperty(name='Max Quad Size (tiles)', step=25, default=4.0, min=0.0, max=200.0,
                            description='With Keep Tile Lines off: no merged quad side longer than this. 0: no limit')
    flat_angle: FloatProperty(name='Flatness Limit', subtype='ANGLE', default=math.radians(1.0), min=0.0,
                              max=math.radians(30), description='Merge only faces that fold by less than this')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'keep_tile_lines')
        row = lay.row()
        row.enabled = not self.keep_tile_lines
        row.prop(self, 'max_size')
        lay.prop(self, 'flat_angle')

    @E.guarded
    def execute(self, context):
        ob, bm = E.begin(context)          # dissolves only: no new layers
        t = E.tile_of(context, ob)
        M = ob.matrix_world
        faces, picked = _work_faces(bm)
        quads = [f for f in faces if len(f.verts) == 4]
        where = 'the selected faces' if picked else 'the mesh'
        if len(quads) < 2:
            self.report({'INFO'}, f'Tidy Quads needs two or more quads in {where}')
            return {'FINISHED'}
        max_side = t if self.keep_tile_lines else self.max_size * t
        region = set(quads)
        outside = set(bm.faces) - region
        before = len(region)
        ngons_before = sum(len(f.verts) > 4 for f in bm.faces)
        removed = 0
        why = {}
        for _pass in range(256):
            E.refresh_bmesh(bm)
            tidy = _Tidy(bm, M, region, t, self.keep_tile_lines, max_side, self.flat_angle)
            good, why = tidy.lines()
            if not good:
                break
            taken, doomed, verts = set(), [], []
            for edges, line_verts in good:
                fs = {f for e in edges for f in e.link_faces}
                if fs & taken:
                    continue                  # one line per face a pass, so each merge is checked on its own
                taken |= fs
                doomed += edges
                verts += line_verts
                removed += 1
            bmesh.ops.dissolve_edges(bm, edges=doomed, use_verts=False, use_face_split=False)
            bmesh.ops.dissolve_verts(bm, verts=[v for v in dict.fromkeys(verts) if v.is_valid
                                                and len(v.link_edges) == 2])
            # Faces outside the region are never touched, so whatever is not one of them is the region
            region = {f for f in bm.faces if f not in outside and len(f.verts) == 4}
        if sum(len(f.verts) > 4 for f in bm.faces) > ngons_before:
            raise E.Refuse('Tidy Quads would have left an n-gon; the mesh was left as it was')
        after = len([f for f in region if f.is_valid])
        E.finish(ob, bm, select=list(region) if picked else None)
        E.record(ob, 'tidy_quads', self)
        kept = '; '.join(f"{E.plural(why[k], one, many)} kept" for k, one, many in TIDY_REASONS if why.get(k))
        if removed:
            msg = f"{E.plural(removed, 'line')} of edges removed: {before} quads became {after}"
        else:
            msg = f'Nothing merged in {where}'
        self.report({'INFO'}, msg + (f"; {kept}" if kept else ''))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Dissolve Loop Safely
# ---------------------------------------------------------------------------

def _dissolve_loop(bm, edges):
    """Dissolve `edges`, then the loop's vertices left between only two edges, as Blender's Dissolve Edges does,
    except a vertex where the open outline turns a corner: that stays a corner of the merged face."""
    loop_verts = list(dict.fromkeys(v for e in edges for v in e.verts))
    bmesh.ops.dissolve_edges(bm, edges=edges, use_verts=False, use_face_split=False)
    lone = [v for v in loop_verts if v.is_valid and len(v.link_edges) == 2
            and (not v.is_boundary or _straight_through(v))]
    if lone:
        bmesh.ops.dissolve_verts(bm, verts=lone)


def _straight_through(v, limit=math.radians(1.0)):
    a, b = (e.other_vert(v).co - v.co for e in v.link_edges)
    return a.length > 1e-12 and b.length > 1e-12 and abs(a.angle(b) - math.pi) < limit


def dissolve_loop_check(bm, edges, matrix):
    """Try the dissolve on a copy. Returns None when every face it leaves is a quad or a triangle with no straight
    corner, else (index of the vertex that blocks it, why)."""
    bm.verts.index_update()
    bm.edges.index_update()
    loop_ids = {v.index for e in edges for v in e.verts}
    ring_ids = {v.index for e in edges for f in e.link_faces for v in f.verts}
    work = bm.copy()
    try:
        if matrix is not None and abs(matrix.to_3x3().determinant()) > 1e-12:
            work.transform(matrix.to_3x3().to_4x4())
            if matrix.to_3x3().determinant() < 0:
                for f in work.faces:
                    f.normal_flip()
        work.verts.ensure_lookup_table()
        work.edges.ensure_lookup_table()
        orig = work.verts.layers.int.new('ps1_dissolve_orig')
        for v in work.verts:
            v[orig] = v.index
        _dissolve_loop(work, [work.edges[e.index] for e in edges])
        for f in work.faces:
            ids = [v[orig] for v in f.verts]
            if not any(i in ring_ids for i in ids):
                continue
            survivors = [v for v in f.verts if v[orig] in loop_ids]
            if len(f.verts) > 4:
                blocker = survivors[0] if survivors else f.verts[0]
                return blocker[orig], f'a face would get {len(f.verts)} corners (an n-gon)'
            straight = [loop.vert for loop in f.loops if abs(loop.calc_angle() - math.pi) < math.radians(1.0)]
            if straight:
                pick = next((v for v in straight if v[orig] in loop_ids), straight[0])
                return pick[orig], 'a face would have a corner on a straight line (a T-junction)'
            if f.calc_area() < 1e-12:
                return ids[0], 'a face would have no area'
        return None
    finally:
        work.free()


class PS1_OT_dissolve_loop_safe(bpy.types.Operator):
    """Dissolve the selected edge loops (Alt+click a loop in Edge Select), merging the faces either side, only
when every face left is a quad or a triangle: no n-gon, no T-junction, no corner cut off the outline. Otherwise
nothing changes, and the vertex in the way is selected and named"""
    bl_idname = 'ps1.dissolve_loop_safe'
    bl_label = 'Dissolve Loop Safely'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.guarded
    def execute(self, context):
        ob, bm = E.begin(context)          # dissolves only: no new layers
        t = E.tile_of(context, ob)
        M = ob.matrix_world
        edges = [e for e in bm.edges if e.select and not e.hide]
        if not edges:
            raise E.Refuse('Select the edge loop to dissolve (Edge Select, 2; Alt+click it)')
        odd = [e for e in edges if len(e.link_faces) != 2]
        if odd:
            rim = all(len(e.link_faces) < 2 for e in odd)
            raise E.Refuse(f"{E.plural(len(odd), 'selected edge')} {'has' if len(odd) == 1 else 'have'} "
                           f"{'one face' if rim else 'not exactly two faces'}: "
                           f"Dissolve Loop Safely merges the two faces either side of each edge, so select a loop "
                           f"{'inside the mesh, not along its open edge' if rim else 'with one face each side of every edge'}")
        blocked = dissolve_loop_check(bm, edges, M)
        if blocked is not None:
            index, why = blocked
            bm.verts.ensure_lookup_table()
            v = bm.verts[index]
            p = (M @ v.co) / t
            context.tool_settings.mesh_select_mode = (True, False, False)
            bm.select_mode = {'VERT'}
            bm.select_history.clear()
            E.finish(ob, bm, select=[v])
            bm.select_history.add(v)
            self.report({'WARNING'}, f"Not dissolved: at the selected vertex ({p.x:g}, {p.y:g}, {p.z:g} tiles) {why}. "
                                     "Dissolve or cut the edges that meet it first, or select a loop that runs "
                                     "right through")
            return {'FINISHED'}
        loop_verts = {v for e in edges for v in e.verts}
        ring_verts = {v for e in edges for f in e.link_faces for v in f.verts if v not in loop_verts}
        faces_before = len(bm.faces)
        _dissolve_loop(bm, edges)
        # a merged face keeps any loop vertex the dissolve left (a corner of the outline, or one with other edges)
        kept = ring_verts | {v for v in loop_verts if v.is_valid}
        merged = [f for f in dict.fromkeys(f for v in ring_verts if v.is_valid for f in v.link_faces)
                  if all(u in kept for u in f.verts)]
        E.finish(ob, bm, select=merged)
        E.record(ob, 'dissolve_loop_safe', self)
        self.report({'INFO'}, f"{E.plural(len(edges), 'edge')} dissolved: {faces_before} faces became "
                              f"{len(bm.faces)}, all quads and triangles")
        return {'FINISHED'}


CLASSES = (PS1_OT_quad_fill, PS1_OT_merge_wall_rows, PS1_OT_find_unjoined, PS1_OT_match_facing, PS1_OT_cut_at_tile_line,
           PS1_OT_subdivide_edges_tiles, PS1_OT_triangles_to_quads, PS1_OT_tidy_quads, PS1_OT_dissolve_loop_safe)


register, unregister = bpy.utils.register_classes_factory(CLASSES)

