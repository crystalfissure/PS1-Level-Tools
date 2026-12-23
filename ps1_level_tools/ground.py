# SPDX-License-Identifier: GPL-3.0-or-later
"""Ground & Water: layered quad ground from closed boundary loops.

Geometry routines using mathutils + bmesh. All lengths are in scene units; the
caller passes the tile size and spacing.

The model
---------
* Every closed loop is a REGION: an area of land at one height (LAND), a water
  basin whose surface sits at that height (WATER), or an opening (HOLE).
* Regions nest by containment. The outermost loop is the base ground.
* Where a region meets its parent there is an EDGE: a coursed WALL, a WALL
  with a stone CAP rim, or a sloped BANK. The loop marks the top of the edge
  (the crest); a bank - or a wall with LEAN - spreads from the crest toward the
  lower side.
* Every edge face carries a texture-flow BAND (crest / face / foot course) and
  UVs that run continuously along the wall (u = distance along the crest,
  v = height), so a transition texture spans its band once instead of
  restarting on every face.
* Walkable surfaces are filled with a world-aligned quad grid in the middle and
  loops that follow each boundary, so topology follows the features and there
  is never a centre pole.
* Stair markers cut a flight into a WALL edge: the riser opens, the flight's top
  row IS the terrace rim, and its footprint replaces the ground below.
* Cutters (other objects seated into the ground) remove the ground under their
  footprint, leaving an opening whose vertices sit exactly under theirs.
"""
from dataclasses import dataclass, field
import math

import bmesh
import numpy as np
from mathutils import Vector, noise
from mathutils.geometry import delaunay_2d_cdt, intersect_line_line_2d

from .edit_common import refresh_bmesh
from .guards import safe_grid_dimensions
from .geometry import signed_area


class GroundError(ValueError):
    """A problem with the ground's curves, markers or cutters that stops the build.

    `problems` lists every problem found in the stage that failed (one entry for a single problem), so a
    build with three overlapping curves says so once instead of stopping at the first pair. `str(exc)`
    is the one-line summary the operators report; `problems` is what they list."""

    def __init__(self, message, problems=None):
        super().__init__(message)
        self.problems = list(problems) if problems else [message]

    @classmethod
    def of(cls, problems):
        problems = list(problems)
        if len(problems) == 1:
            return cls(problems[0])
        return cls(f"{len(problems)} problems stop the ground from building (listed in the Info editor); "
                   f"first: {problems[0]}", problems)


# ---------------------------------------------------------------------------
# 2D helpers
# ---------------------------------------------------------------------------

def points_in_poly(pts, loop, chunk=4096):
    """Vectorised point_in_poly (same even-odd rule and edge convention) for many points. Only the points inside the
    loop's box are tested (half of the time a Build Ground spent here): one beyond it in y crosses no side, and
    one beyond it in x crosses none to its right or an even number, so is outside; the box is widened in x by far
    more than the crossing's rounding."""
    P = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    L = np.asarray(loop, dtype=np.float64)
    if not len(P) or L.ndim != 2 or len(L) < 3 or L.shape[1] < 2 or not np.isfinite(L[:, :2]).all():
        return _points_in_poly(P, L, chunk)
    x0, y0 = L[:, 0].min(), L[:, 1].min()       # (x, y) or (x, y, z) corners: only x and y count
    x1, y1 = L[:, 0].max(), L[:, 1].max()
    pad = 1e-6 * max(abs(x0), abs(x1), x1 - x0, 1e-300)
    near = np.nonzero((P[:, 0] >= x0 - pad) & (P[:, 0] <= x1 + pad) & (P[:, 1] >= y0) & (P[:, 1] <= y1))[0]
    if len(near) == len(P):
        return _points_in_poly(P, L, chunk)
    out = np.zeros(len(P), dtype=bool)
    if len(near):
        out[near] = _points_in_poly(P[near], L, chunk)
    return out


def _points_in_poly(P, L, chunk):
    """points_in_poly for every point of P (N, 2) against the loop L's corners."""
    xi, yi = L[:, 0], L[:, 1]
    xj, yj = np.roll(xi, 1), np.roll(yi, 1)
    dy = np.where(yj - yi == 0, 1.0, yj - yi)
    out = np.zeros(len(P), dtype=bool)
    for s in range(0, len(P), chunk):
        x = P[s:s + chunk, 0:1]
        y = P[s:s + chunk, 1:2]
        crosses = (yi > y) != (yj > y)
        xint = xi + (y - yi) * (xj - xi) / dy
        out[s:s + chunk] = ((crosses & (x < xint)).sum(axis=1) % 2) == 1
    return out


def point_in_poly(p, loop):
    x, y = p[0], p[1]
    inside = False
    n = len(loop)
    j = n - 1
    for i in range(n):
        xi, yi = loop[i][0], loop[i][1]
        xj, yj = loop[j][0], loop[j][1]
        if (yi > y) != (yj > y):
            xint = xi + (y - yi) * (xj - xi) / (yj - yi)
            if x < xint:
                inside = not inside
        j = i
    return inside


def dist_point_seg(p, a, b):
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 <= 0.0:
        return math.hypot(p[0] - ax, p[1] - ay)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def loop_segments(loop):
    return [(loop[i], loop[(i + 1) % len(loop)]) for i in range(len(loop))]


def bbox(loop):
    xs = [p[0] for p in loop]
    ys = [p[1] for p in loop]
    return min(xs), min(ys), max(xs), max(ys)


def _segment_boxes(loop):
    """Each side's (min x, max x, min y, max y) of a loop, and whether every coordinate is finite."""
    P = np.asarray([p[:2] for p in loop], dtype=np.float64).reshape(-1, 2)
    Q = np.roll(P, -1, axis=0)
    return (np.minimum(P[:, 0], Q[:, 0]), np.maximum(P[:, 0], Q[:, 0]),
            np.minimum(P[:, 1], Q[:, 1]), np.maximum(P[:, 1], Q[:, 1])), bool(np.isfinite(P).all())


def loops_cross(a, b, chunk=512):
    """Whether a side of loop `a` crosses or touches a side of loop `b`. The pairs of sides whose boxes meet are found
    with numpy (the same strict comparisons as before, which max and min do not round), and each goes, in the same
    order, to intersect_line_line_2d (a Build Plan of terrace bands spent 1.7 s here, now 0.1 s)."""
    ax0, ay0, ax1, ay1 = bbox(a)
    bx0, by0, bx1, by1 = bbox(b)
    if ax1 < bx0 or bx1 < ax0 or ay1 < by0 or by1 < ay0:
        return False
    (xa0, xa1, ya0, ya1), finite_a = _segment_boxes(a)
    (xb0, xb1, yb0, yb1), finite_b = _segment_boxes(b)
    if not (finite_a and finite_b):
        return _loops_cross_pairs(a, b)
    n, m = len(a), len(b)
    for s in range(0, n, chunk):
        e = min(s + chunk, n)
        apart = ((xa1[s:e, None] < xb0[None, :]) | (xb1[None, :] < xa0[s:e, None])
                 | (ya1[s:e, None] < yb0[None, :]) | (yb1[None, :] < ya0[s:e, None]))
        rows, cols = np.nonzero(~apart)
        for i, j in zip((rows + s).tolist(), cols.tolist()):
            p, q = a[i], a[(i + 1) % n]
            r, t = b[j], b[(j + 1) % m]
            if intersect_line_line_2d(Vector(p[:2]), Vector(q[:2]), Vector(r[:2]), Vector(t[:2])) is not None:
                return True
    return False


def _loops_cross_pairs(a, b):
    """loops_cross a pair of sides at a time (a loop with a coordinate that is not finite)."""
    sb = loop_segments(b)
    for p, q in loop_segments(a):
        for r, s in sb:
            if max(p[0], q[0]) < min(r[0], s[0]) or max(r[0], s[0]) < min(p[0], q[0]):
                continue
            if max(p[1], q[1]) < min(r[1], s[1]) or max(r[1], s[1]) < min(p[1], q[1]):
                continue
            if intersect_line_line_2d(Vector(p[:2]), Vector(q[:2]), Vector(r[:2]), Vector(s[:2])) is not None:
                return True
    return False


def self_crosses(loop):
    segs = loop_segments(loop)
    n = len(segs)
    for i in range(n):
        p, q = segs[i]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            r, s = segs[j]
            if intersect_line_line_2d(Vector(p[:2]), Vector(q[:2]), Vector(r[:2]), Vector(s[:2])) is not None:
                return True
    return False


CORNER_TURN = math.radians(25)  # an outline turning more than this at one point has a corner there


def offsets_foot(edge, bank, lean):
    """True when a region's foot is its outline offset point by point (a Bank, or a wall leaning back), where a
    sharp corner kept in the outline can fold the foot: Build Ground spaces such an outline evenly round, as before,
    and keeps the corners of the others (resample_closed's `corners`)."""
    return (edge == 'BANK' and bank > 0) or lean > 0


def resample_closed(points, spacing, min_points=6, corners=False):
    """Evenly spaced points around a closed polyline (x, y). `corners`: keep its sharp corners. Spaced evenly from
    its first point, an outline keeps a corner only when the corner falls on a spacing, so a region drawn 9.3 tiles
    long, or starting midway along a side, had its corners cut off; where that would cut one, each side between two
    corners is spaced evenly on its own instead (an outline keeping its corners anyway is spaced as before). Not for
    an outline whose foot is offset from it (offsets_foot): a kept corner on the inside of a bank's turn folded its
    foot where corners spaced away had not."""
    P = [Vector((p[0], p[1])) for p in points]
    if (P[0] - P[-1]).length < 1e-9 * max(spacing, 1e-9):
        P = P[:-1]
    P2 = P + [P[0]]
    cum = [0.0]
    for a, b in zip(P2, P2[1:]):
        cum.append(cum[-1] + (b - a).length)
    total = cum[-1]
    if total <= 0.0:
        raise GroundError("A region curve has no length (its points all sit in one place). Move its points apart, "
                          "or delete it")
    n = max(min_points, int(round(total / spacing)))
    if corners:
        kept = _keep_corners(P, n, spacing, min_points)
        if kept is not None:
            return kept
    out, j = [], 0
    for k in range(n):
        s = total * k / n
        while j < len(cum) - 2 and cum[j + 1] < s:
            j += 1
        seg = cum[j + 1] - cum[j]
        t = 0.0 if seg <= 0 else (s - cum[j]) / seg
        out.append(P2[j].lerp(P2[j + 1], t))
    return [(v.x, v.y) for v in out]


def _respace(run, spacing):
    """Points along an open polyline `run` from its first point, evenly spaced about `spacing` apart, its last point
    left out (it starts the next run)."""
    cum = [0.0]
    for a, b in zip(run, run[1:]):
        cum.append(cum[-1] + (b - a).length)
    total = cum[-1]
    m = max(1, int(round(total / spacing)))
    out, j = [], 0
    for k in range(m):
        s = total * k / m
        while j < len(cum) - 2 and cum[j + 1] < s:
            j += 1
        seg = cum[j + 1] - cum[j]
        t = 0.0 if seg <= 0 else (s - cum[j]) / seg
        out.append(run[j].lerp(run[j + 1], t))
    return out


def _keep_corners(P, n, spacing, min_points):
    """resample_closed's points for the closed polyline P with its sharp corners kept, each run between two corners
    spaced on its own; None when its n even spacings keep every corner anyway (within a thousandth of a spacing), or
    it has none. Corners nearer each other than half a spacing are one, the sharper."""
    near = 1e-4 * spacing
    Q = []
    for p in P:
        if not Q or (p - Q[-1]).length > near:
            Q.append(p)
    while len(Q) > 2 and (Q[-1] - Q[0]).length <= near:
        Q.pop()                         # a closed curve's last point on its first
    count = len(Q)
    if count < 3:
        return None
    cum = [0.0]
    for i in range(count):
        cum.append(cum[-1] + (Q[(i + 1) % count] - Q[i]).length)
    total = cum[-1]
    sharp = []
    for i in range(count):
        turn = abs((Q[i] - Q[i - 1]).angle_signed(Q[(i + 1) % count] - Q[i], 0.0))
        if turn > CORNER_TURN:
            sharp.append((i, turn))
    if not sharp:
        return None
    step = total / n
    if all(abs(cum[i] / step - round(cum[i] / step)) * step <= 1e-3 * spacing for i, _turn in sharp):
        return None                     # even spacing keeps them all: as before
    keep = []
    for i, turn in sharp:
        if keep and cum[i] - cum[keep[-1][0]] < 0.5 * spacing:
            if turn > keep[-1][1]:
                keep[-1] = (i, turn)
            continue
        keep.append((i, turn))
    if len(keep) > 1 and total - cum[keep[-1][0]] + cum[keep[0][0]] < 0.5 * spacing:
        last = keep.pop()
        if last[1] > keep[0][1]:
            keep[0] = last
    out = []
    for c, (i, _turn) in enumerate(keep):
        j = keep[(c + 1) % len(keep)][0]
        run, k = [Q[i]], i
        while True:
            k = (k + 1) % count
            run.append(Q[k])
            if k == j:
                break
        out.extend(_respace(run, spacing))
    if len(out) < max(3, min_points):
        return None
    return [(v.x, v.y) for v in out]


def make_ccw(loop):
    return loop if signed_area(loop) > 0 else list(reversed(loop))


def loop_normals(loop, smooth=1):
    """Unit normals pointing LEFT of the direction of travel (inward for a CCW loop)."""
    n = len(loop)
    out = []
    for i in range(n):
        acc = Vector((0.0, 0.0))
        for k in range(-smooth, smooth + 1):
            a = Vector(loop[(i + k - 1) % n][:2])
            b = Vector(loop[(i + k + 1) % n][:2])
            t = b - a
            if t.length > 0:
                t.normalize()
                acc += Vector((-t.y, t.x))
        out.append(acc.normalized() if acc.length > 1e-12 else Vector((0.0, 0.0)))
    return out


def offset_loop(loop, dist):
    """Offset a CCW loop to its left (inward) by dist; negative = outward."""
    ns = loop_normals(loop, smooth=1)
    return [(p[0] + n.x * dist, p[1] + n.y * dist) for p, n in zip(loop, ns)]


def _signed_distance(loop, xs, ys):
    """Signed distance from every grid point (xs x ys) to a closed loop: positive inside, negative outside."""
    P = np.array(loop, dtype=np.float64)
    A, B = P, np.roll(P, -1, axis=0)
    X, Y = np.meshgrid(xs, ys)
    Q = np.stack([X.ravel(), Y.ravel()], axis=1)
    best = np.full(len(Q), np.inf)
    inside = np.zeros(len(Q), dtype=bool)
    for a, b in zip(A, B):
        ab = b - a
        L2 = float(ab @ ab) or 1e-30
        t = np.clip(((Q - a) @ ab) / L2, 0.0, 1.0)
        d = np.hypot(*(Q - (a + t[:, None] * ab)).T)
        best = np.minimum(best, d)
        cond = (a[1] > Q[:, 1]) != (b[1] > Q[:, 1])
        xcross = a[0] + (Q[:, 1] - a[1]) * (b[0] - a[0]) / ((b[1] - a[1]) or 1e-30)
        inside ^= cond & (Q[:, 0] < xcross)
    return np.where(inside, best, -best).reshape(len(ys), len(xs))


def _contours(F, xs, ys):
    """Closed loops where F crosses 0 (marching squares; saddles split by the cell's middle)."""
    ny, nx = F.shape
    pts, segs = {}, []

    def edge_pt(key):
        if key not in pts:
            (i0, j0), (i1, j1) = key
            f0, f1 = F[j0, i0], F[j1, i1]
            t = f0 / (f0 - f1) if f0 != f1 else 0.5
            pts[key] = (xs[i0] + (xs[i1] - xs[i0]) * t, ys[j0] + (ys[j1] - ys[j0]) * t)
        return key
    for j in range(ny - 1):
        for i in range(nx - 1):
            c = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
            v = [F[q[1], q[0]] > 0 for q in c]
            if all(v) or not any(v):
                continue
            e = [tuple(sorted((c[k], c[(k + 1) % 4]))) for k in range(4)]
            cut = [k for k in range(4) if v[k] != v[(k + 1) % 4]]
            if len(cut) == 2:
                segs.append((edge_pt(e[cut[0]]), edge_pt(e[cut[1]])))
            else:
                mid = (F[j, i] + F[j, i + 1] + F[j + 1, i + 1] + F[j + 1, i]) / 4 > 0
                pairs = [(k, (k + 1) % 4) for k in range(4) if v[k] != v[(k + 1) % 4]]
                a, b, c2, d = pairs[0][0], pairs[1][0], pairs[2][0], pairs[3][0]
                if mid == v[0]:
                    segs.append((edge_pt(e[a]), edge_pt(e[d])))
                    segs.append((edge_pt(e[b]), edge_pt(e[c2])))
                else:
                    segs.append((edge_pt(e[a]), edge_pt(e[b])))
                    segs.append((edge_pt(e[c2]), edge_pt(e[d])))
    link = {}
    for a, b in segs:
        link.setdefault(a, []).append(b)
        link.setdefault(b, []).append(a)
    loops, seen = [], set()
    for start in link:
        if start in seen:
            continue
        loop, prev, cur = [start], None, start
        seen.add(start)
        while True:
            nxts = [q for q in link[cur] if q != prev and q not in seen]
            if not nxts:
                break
            prev, cur = cur, nxts[0]
            seen.add(cur)
            loop.append(cur)
        if len(loop) >= 3 and start in link[cur]:
            loops.append([pts[k] for k in loop])
    return loops


def inradius(loop, spacing, step=None):
    """About how far the middle of a loop is from its edge: the widest circle that fits inside (within about a grid
    step: a quarter of the spacing, or `step`)."""
    step = max(step if step is not None else spacing / 4.0, 1e-6)
    x0, y0, x1, y1 = bbox(loop)
    xs = np.arange(x0, x1 + step, step)
    ys = np.arange(y0, y1 + step, step)
    return float(_signed_distance(loop, xs, ys).max())


def offset_loops(loop, dist, spacing):
    """Offset a CCW loop to its left (inward) by dist, negative = outward, as CCW loops. A plain offset of the
    points first, which keeps corners; where that folds over itself (a tight bay, a reflex corner where two curves
    were merged), the outline at that distance from the loop instead, which rounds the trouble spots and may come
    out as several loops (an inward offset can split) or none (it closed up)."""
    plain = offset_loop(loop, dist)
    if len(plain) >= 3 and not self_crosses(plain) and signed_area(plain) > 0:
        return [plain]
    step = max(spacing / 4.0, 1e-6)
    x0, y0, x1, y1 = bbox(loop)
    m = abs(dist) + 3 * step
    xs = np.arange(x0 - m, x1 + m + step, step)
    ys = np.arange(y0 - m, y1 + m + step, step)
    F = _signed_distance(loop, xs, ys) - dist
    out = []
    for L in _contours(F, xs, ys):
        if abs(signed_area(L)) > (2 * spacing) ** 2:
            out.append(make_ccw(L))
    return out


# ---------------------------------------------------------------------------
# Quad fill of a 2D domain (outer loop minus holes)
# ---------------------------------------------------------------------------

def _scene_tile():
    """The scene's tile, for fills whose caller does not pass one (2.048 when there is no scene to read)."""
    try:
        import bpy
        from .core_settings import resolve_tile_size
        return resolve_tile_size(bpy.context.scene)
    except Exception:
        return 2.048


FILL_SLIVER = 0.02      # an outline point this near (in spacings) to a fill triangle of other outline points spans it


def _spanned_point(P3, ids, pts, n_fixed, tol):
    """Another outline point on a side of the triangle P3 (within tol) or inside it, or None."""
    xs, ys = [p[0] for p in P3], [p[1] for p in P3]
    lo_x, hi_x, lo_y, hi_y = min(xs) - tol, max(xs) + tol, min(ys) - tol, max(ys) + tol
    area = signed_area(P3)
    for k in range(n_fixed):
        if k in ids:
            continue
        q = pts[k]
        if not (lo_x <= q[0] <= hi_x and lo_y <= q[1] <= hi_y):
            continue
        if any(dist_point_seg(q, P3[e], P3[(e + 1) % 3]) < tol for e in range(3)):
            return k
        if all(signed_area([P3[e], P3[(e + 1) % 3], q]) * area > 0 for e in range(3)):
            return k
    return None


def _height(P3):
    """The triangle's least height: twice its area over its longest side."""
    longest = max(math.dist(P3[e], P3[(e + 1) % 3]) for e in range(3))
    return 2 * abs(signed_area(P3)) / longest if longest > 0 else 0.0


SPAN_STEPS = 6          # how many outline points apart two corners of such a triangle can be


def _between_corners(k, ids, loop_ranges):
    """Whether outline point k lies along its loop between two corners of the triangle ids, a few points apart."""
    for start, n in loop_ranges:
        if start <= k < start + n:
            break
    else:
        return False
    corners = [(i - start) for i in ids if start <= i < start + n]
    at = k - start
    for a in corners:
        for b in corners:
            ahead = (b - a) % n
            if 1 < ahead <= SPAN_STEPS and 0 < (at - a) % n < ahead:
                return True
    return False


def fill_domain(outer, holes, spacing=2.048, ring=True, grid_origin=(0.0, 0.0), tile=None, *, basin=False, _separate=False):
    """Quad-dominant fill.

    Returns (points, faces, n_fixed): points[0:n_fixed] are the input loop points
    in order (outer, then each hole), unmoved, so callers can share vertices.
    `tile` (default: the scene's) sets the smallest spacing allowed, 1/16 of a tile.
    """
    x0, y0, x1, y1 = bbox(outer)
    _, _, spacing = safe_grid_dimensions(x1 - x0, y1 - y0, spacing, _scene_tile() if tile is None else tile)
    # Refuse oversized fills instead of clipping the domain and losing its rim.
    # This check runs before boundary buckets and CDT allocate geometry.
    # Area-based, matching the grid-core limit below, so long thin grounds (rivers,
    # paths, shorelines) that were valid in earlier builds are not refused.
    if (math.ceil((x1 - x0) / spacing) + 1) * (math.ceil((y1 - y0) / spacing) + 1) > 250000:
        raise GroundError("Ground is too large for this spacing; raise Spacing")
    loops = [outer] + list(holes)
    pts, edges, loop_ranges = [], [], []
    for L in loops:
        start = len(pts)
        pts.extend((float(p[0]), float(p[1])) for p in L)
        n = len(L)
        edges.extend((start + i, start + (i + 1) % n) for i in range(n))
        loop_ranges.append((start, n))
    n_fixed = len(pts)
    segs = [(pts[a], pts[b]) for a, b in edges]
    cell = spacing
    buckets = {}
    for si, (a, b) in enumerate(segs):
        x0, x1 = sorted((a[0], b[0]))
        y0, y1 = sorted((a[1], b[1]))
        for ix in range(int(math.floor(x0 / cell)) - 1, int(math.floor(x1 / cell)) + 2):
            for iy in range(int(math.floor(y0 / cell)) - 1, int(math.floor(y1 / cell)) + 2):
                buckets.setdefault((ix, iy), []).append(si)

    def near_boundary(p, d):
        # d never exceeds one cell here, so the 3x3 neighbourhood covers it
        ix, iy = int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell))
        for si in buckets.get((ix, iy), ()):
            a, b = segs[si]
            if dist_point_seg(p, a, b) < d:
                return True
        return False

    def inside_domain(p):
        if not point_in_poly(p, outer):
            return False
        return not any(point_in_poly(p, h) for h in holes)

    extra = []
    if ring:
        # One loop that follows each boundary, one spacing into the domain.
        for li, L in enumerate(loops):
            sign = 1.0 if li == 0 else -1.0      # outer: inward (left); holes: outward
            for q in offset_loop(make_ccw(list(L)), spacing * sign):
                if inside_domain(q) and not near_boundary(q, 0.6 * spacing):
                    extra.append(q)
    if _separate:
        # Opposing offsets can put several generated points in almost the
        # same spot in a small basin. Thin the inner ring only, never a rim.
        gap = min(.1 * spacing, .05 * tile)
        occupied, kept = {}, []
        for p in extra:
            i, j = (math.floor(c / gap) for c in p)
            if any(math.dist(p, q) < gap for x in range(i-1, i+2) for y in range(j-1, j+2)
                   for q in occupied.get((x, y), ())):
                continue
            occupied.setdefault((i, j), []).append(p)
            kept.append(p)
        extra = kept
    ring_hash = {}
    for e in extra:
        ring_hash.setdefault((int(math.floor(e[0] / cell)), int(math.floor(e[1] / cell))), []).append(e)
    # World-aligned grid core
    x0, y0, x1, y1 = bbox(outer)
    gx0 = math.floor((x0 - grid_origin[0]) / spacing) * spacing + grid_origin[0]
    gy0 = math.floor((y0 - grid_origin[1]) / spacing) * spacing + grid_origin[1]
    nx = int(math.ceil((x1 - gx0) / spacing)) + 1
    ny = int(math.ceil((y1 - gy0) / spacing)) + 1
    if nx * ny > 250000:
        raise GroundError("Ground is too large for this spacing; raise Spacing")
    min_d = 0.6 * spacing if ring else 0.45 * spacing
    grid = [(gx0 + i * spacing, gy0 + j * spacing) for j in range(ny) for i in range(nx)]
    ok = points_in_poly(grid, outer) if grid else np.zeros(0, dtype=bool)
    for h in holes:
        if ok.any():
            ok &= ~points_in_poly(grid, h)
    for q, inside in zip(grid, ok):
        if not inside or near_boundary(q, min_d):
            continue
        key = (int(math.floor(q[0] / cell)), int(math.floor(q[1] / cell)))
        if any(math.hypot(q[0] - e[0], q[1] - e[1]) < 0.55 * spacing
               for dx in (-1, 0, 1) for dy in (-1, 0, 1) for e in ring_hash.get((key[0] + dx, key[1] + dy), ())):
            continue
        extra.append(q)
    all_pts = pts + extra
    eps = 1e-7 * spacing
    out = delaunay_2d_cdt([Vector(p) for p in all_pts], edges, [], 0, eps, True)
    o_verts, _, o_faces, o_orig, _, _ = out
    # Map output verts back to input indices where possible (keep exact coordinates)
    remap = []
    new_pts = list(all_pts)
    for vi, v in enumerate(o_verts):
        orig = [k for k in o_orig[vi] if k < len(all_pts)]
        if orig:
            remap.append(orig[0])
        else:
            remap.append(len(new_pts))
            new_pts.append((v.x, v.y))
    cand, cents, spans, thin = [], [], [], []
    for f in o_faces:
        ids = [remap[i] for i in f]
        if len(set(ids)) < 3:
            continue
        P3 = [new_pts[i] for i in ids]
        if abs(signed_area(P3)) < 1e-6 * spacing * spacing:
            continue            # a sliver along collinear boundary points: its centroid sits on the edge
        if all(i < n_fixed for i in ids):
            if _height(P3) < FILL_SLIVER * spacing:
                thin.append(ids)        # three outline points almost in line: decided below
                continue
            spanned = _spanned_point(P3, ids, new_pts, n_fixed, FILL_SLIVER * spacing)
            if spanned is not None and _between_corners(spanned, ids, loop_ranges):
                spans.append(ids)       # decided once the rest of the fill is known
                continue
        cand.append(ids)
        cents.append((sum(p[0] for p in P3) / 3.0, sum(p[1] for p in P3) / 3.0))
    keep = points_in_poly(cents, outer) if cents else np.zeros(0, dtype=bool)
    for h in holes:
        if keep.any():
            keep &= ~points_in_poly(cents, h)
    tris = [ids for ids, k in zip(cand, keep) if k]
    # A triangle of three outline points reaching over the outline point between two of them, along an
    # outline almost straight there (as one slid onto the lattice is), left that point a T-junction on its long
    # side. When its own outline edge (the next one along) already has a face, it is a second face on that edge,
    # lying outside the outline although its centroid can test inside by a hair: it goes. Any other is judged by
    # its centroid, as every triangle is
    used = {frozenset((t[e], t[(e + 1) % len(t)])) for t in tris for e in range(len(t))}
    outline = {frozenset(e) for e in edges}
    late = []
    for ids in spans:
        own = [frozenset((ids[e], ids[(e + 1) % 3])) for e in range(3)]
        own = [e for e in own if e in outline]
        if own and any(e in used for e in own):
            continue
        late.append(ids)
    if late:
        lc = [(sum(new_pts[i][0] for i in t) / 3.0, sum(new_pts[i][1] for i in t) / 3.0) for t in late]
        lk = points_in_poly(lc, outer)
        for h in holes:
            if lk.any():
                lk &= ~points_in_poly(lc, h)
        tris += [t for t, k in zip(late, lk) if k]
    # A sliver of three outline points almost in line (an outline slid onto the lattice runs straight
    # through several) has a centroid on the outline, so it can test inside whichever side it lies. It stays only
    # where it closes a gap: no other face on its outline edges, and another face on each of its other edges
    used = {frozenset((t[e], t[(e + 1) % len(t)])) for t in tris for e in range(len(t))}
    for ids in thin:
        sides = [frozenset((ids[e], ids[(e + 1) % 3])) for e in range(3)]
        if all((e not in used) if e in outline else (e in used) for e in sides):
            tris.append(ids)
            used.update(sides)
    faces = join_to_quads(new_pts, tris)
    new_pts = relax(new_pts, faces, n_fixed, iterations=6)
    if basin and ring and tile and not _separate:
        def slivers(points, polygons):
            return sum(1 for f in polygons if len(f) == 3 and min(f) >= n_fixed
                       and _height([points[i] for i in f]) < .025 * tile)
        crowding = slivers(new_pts, faces)
        if crowding:
            retry, other, _ = fill_domain(outer, holes, spacing, ring, grid_origin, tile, _separate=True)
            if slivers(retry, other) < crowding:
                return retry, other, n_fixed
    return new_pts, faces, n_fixed


# ---------------------------------------------------------------------------
# Lattice fill (Spyro 1 ground): the world grid runs up to every outline
# ---------------------------------------------------------------------------
#
# Measured on the welded Near meshes of 100 Spyro 1-3 levels: Spyro 1 ground is one world-
# aligned lattice whose vertices are slid onto each wall foot, not a grid cut by the outline. Where the
# outline crosses a cell corner-to-corner the cell is split along that diagonal (one triangle each side);
# poles and triangles therefore sit on the outline, against the wall, and open ground stays a clean grid.
# The ring fill above instead puts an offset loop round every outline and its triangles one cell out, in
# open ground. 'Fill: Lattice' on Build Ground uses the functions below.

def _project_on_loop(p, A, B):
    """Nearest point on the closed polyline with segments A[i] -> B[i] to point p."""
    d = B - A
    L2 = (d ** 2).sum(1)
    L2[L2 == 0] = 1e-30
    t = np.clip(((p - A) * d).sum(1) / L2, 0.0, 1.0)
    Q = A + d * t[:, None]
    return Q[int(np.argmin(((Q - p) ** 2).sum(1)))]


def conform_loop(loop, spacing, origin=(0.0, 0.0), corner_angle=35.0):
    """The lattice path an outline runs along: [((i, j), (x, y)), ...] in the outline's order.

    Consecutive entries are lattice neighbours, straight or diagonal. Each lattice vertex is slid onto
    the outline (at most 0.75 of a cell), and the outline's sharp corners pin the nearest one exactly.
    A 90-degree turn round a cell corner becomes a diagonal step (one triangle) when the cut corner lies
    further from the outline than the diagonal does. Returns [] when the outline is under about a cell."""
    s = float(spacing)
    o = np.asarray(origin, dtype=np.float64)
    P = np.asarray([(p[0], p[1]) for p in loop], dtype=np.float64)
    A, B = P, np.roll(P, -1, axis=0)
    keys = []
    for a, b in zip(A, B):
        m = max(1, int(math.ceil(np.linalg.norm(b - a) / (s / 8.0))))
        for t in range(m):
            q = a + (b - a) * (t / m)
            k = (int(round((q[0] - o[0]) / s)), int(round((q[1] - o[1]) / s)))
            if not keys or keys[-1] != k:
                keys.append(k)
    if len(keys) > 1 and keys[0] == keys[-1]:
        keys.pop()
    path = []
    for idx, k in enumerate(keys):
        path.append(k)
        nk = keys[(idx + 1) % len(keys)]
        while max(abs(nk[0] - path[-1][0]), abs(nk[1] - path[-1][1])) > 1:
            c = path[-1]
            path.append((c[0] + (nk[0] > c[0]) - (nk[0] < c[0]), c[1] + (nk[1] > c[1]) - (nk[1] < c[1])))
    changed = True
    while changed and len(path) >= 3:
        changed = False
        seen = {}
        for idx, k in enumerate(path):
            if k in seen:
                j = seen[k]
                # a revisit: drop the shorter way round between the two visits
                path = path[:j] + path[idx:] if idx - j <= len(path) - (idx - j) else path[j:idx]
                changed = True
                break
            seen[k] = idx
        n = len(path)
        for idx in range(n):
            if n >= 3 and path[(idx - 1) % n] == path[(idx + 1) % n]:
                del path[idx]
                changed = True
                break

    def lat(k):
        return o + np.array(k, dtype=np.float64) * s

    def turns(a, b, c):
        da = (b[0] - a[0], b[1] - a[1])
        dc = (c[0] - b[0], c[1] - b[1])
        return (abs(da[0]) + abs(da[1]) == 1 and abs(dc[0]) + abs(dc[1]) == 1
                and da[0] * dc[0] + da[1] * dc[1] == 0)

    n = len(path)
    # start on a vertex that is not a square turn, and never cut it, so the wrap-around stays connected
    start = next((i for i in range(n) if not turns(path[i - 1], path[i], path[(i + 1) % n])), 0)
    path = path[start:] + path[:start]
    out = []
    for idx in range(n):
        # the previous vertex is the last one KEPT, so two neighbouring corners are never both cut
        b = path[idx]
        if idx == 0:
            out.append(b)
            continue
        a = out[-1]
        c = out[0] if idx == n - 1 else path[idx + 1]
        if turns(a, b, c):
            pb, mid = lat(b), (lat(a) + lat(c)) / 2
            if (np.linalg.norm(_project_on_loop(pb, A, B) - pb)
                    > np.linalg.norm(_project_on_loop(mid, A, B) - mid)):
                continue
        out.append(b)
    path = out
    if len(path) < 3 or len(set(path)) != len(path) or any(
            max(abs(p[0] - q[0]), abs(p[1] - q[1])) != 1 for p, q in zip(path, path[1:] + path[:1])):
        return []
    G = np.array([lat(k) for k in path])
    pin = {}
    cos_lim = math.cos(math.radians(corner_angle))
    for c in range(len(P)):
        u, w = P[c] - P[c - 1], P[(c + 1) % len(P)] - P[c]
        nu, nw = np.linalg.norm(u), np.linalg.norm(w)
        if nu < 1e-12 or nw < 1e-12 or np.dot(u, w) / (nu * nw) >= cos_lim:
            continue
        j = int(np.argmin(((G - P[c]) ** 2).sum(1)))
        if np.linalg.norm(G[j] - P[c]) < 0.75 * s:
            pin[j] = P[c]
    res = []
    for idx, k in enumerate(path):
        if idx in pin:
            q = pin[idx]
        else:
            g = G[idx]
            q = _project_on_loop(g, A, B)
            v = q - g
            L = np.linalg.norm(v)
            if L > 0.75 * s:
                q = g + v * (0.75 * s / L)
        res.append((k, (float(q[0]), float(q[1]))))
    return res


def lattice_fill(outer, holes, spacing, origin=(0.0, 0.0)):
    """Fill a domain whose loops came from conform_loop. Same contract as fill_domain:
    (points, faces, n_fixed), points[0:n_fixed] are the loop points in order (outer, then holes).
    Every face is a lattice cell, or half of one split along a loop's diagonal step."""
    s = float(spacing)
    o = (float(origin[0]), float(origin[1]))
    loops = [outer] + list(holes)
    pts, key_of = [], {}
    for L in loops:
        for k, p in L:
            if k in key_of:
                raise GroundError("Two outlines pass the same lattice point")
            key_of[k] = len(pts)
            pts.append(p)
    n_fixed = len(pts)
    diag = set()
    for L in loops:
        for (ka, _), (kb, _) in zip(L, L[1:] + L[:1]):
            if abs(ka[0] - kb[0]) == 1 and abs(ka[1] - kb[1]) == 1:
                diag.add(((min(ka[0], kb[0]), min(ka[1], kb[1])), 0 if (ka[0] - kb[0]) == (ka[1] - kb[1]) else 1))
    if any((cell, 1 - d) in diag for cell, d in diag):
        raise GroundError("Two outline steps cross in one lattice cell")
    ks = list(key_of)
    i0, i1 = min(k[0] for k in ks), max(k[0] for k in ks)
    j0, j1 = min(k[1] for k in ks), max(k[1] for k in ks)

    def pos(k):
        i = key_of.get(k)
        return pts[i] if i is not None else (o[0] + k[0] * s, o[1] + k[1] * s)

    cand = []
    for i in range(i0, i1):
        for j in range(j0, j1):
            c = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
            if ((i, j), 0) in diag:
                parts = ([c[0], c[1], c[2]], [c[0], c[2], c[3]])
            elif ((i, j), 1) in diag:
                parts = ([c[0], c[1], c[3]], [c[1], c[2], c[3]])
            else:
                parts = (c,)
            cand.extend(parts)
    # Inside or outside is decided on the unslid lattice, where each loop runs exactly along cell edges and
    # diagonals, so every cell or half cell is wholly on one side (slid points could put a centroid across).
    cents = [(sum(k[0] for k in part) / len(part), sum(k[1] for k in part) / len(part)) for part in cand]
    xy = [[k for k, _ in L] for L in loops]
    keep = points_in_poly(cents, xy[0]) if cents else np.zeros(0, dtype=bool)
    for h in xy[1:]:
        if keep.any():
            keep &= ~points_in_poly(cents, h)
    faces = []
    for part, k in zip(cand, keep):
        if not k:
            continue
        if signed_area([pos(q) for q in part]) <= 1e-4 * s * s:
            # a slid vertex folded this cell: dropping it would leave a hole, so the caller rings this domain
            raise GroundError("A lattice cell folds over")
        ids = []
        for q in part:
            if q not in key_of:
                p = pos(q)
                key_of[q] = len(pts)
                pts.append(p)
            ids.append(key_of[q])
        faces.append(ids)
    return pts, faces, n_fixed


def _face_area(P):
    return signed_area(P)


def _area_xy(X, Y, f):
    """geometry.signed_area of face `f`'s corners in the coordinate lists X and Y: the same terms, added by the same
    builtin sum."""
    if len(f) == 4:
        a, b, c, d = f
        xa, ya, xb, yb, xc, yc, xd, yd = X[a], Y[a], X[b], Y[b], X[c], Y[c], X[d], Y[d]
        return 0.5 * sum((xa * yb - xb * ya, xb * yc - xc * yb, xc * yd - xd * yc, xd * ya - xa * yd))
    if len(f) == 3:
        a, b, c = f
        xa, ya, xb, yb, xc, yc = X[a], Y[a], X[b], Y[b], X[c], Y[c]
        return 0.5 * sum((xa * yb - xb * ya, xb * yc - xc * yb, xc * ya - xa * yc))
    n = len(f)
    return 0.5 * sum([X[f[i]] * Y[f[(i + 1) % n]] - X[f[(i + 1) % n]] * Y[f[i]] for i in range(n)])


def _thin_xy(X, Y, f, area):
    """_thinness of face `f`, given its signed area (_area_xy)."""
    n = len(f)
    if n == 4:
        a, b, c, d = f
        xa, ya, xb, yb, xc, yc, xd, yd = X[a], Y[a], X[b], Y[b], X[c], Y[c], X[d], Y[d]
        longest2 = max(((xb - xa) ** 2 + (yb - ya) ** 2, (xc - xb) ** 2 + (yc - yb) ** 2,
                        (xd - xc) ** 2 + (yd - yc) ** 2, (xa - xd) ** 2 + (ya - yd) ** 2))
    elif n == 3:
        a, b, c = f
        xa, ya, xb, yb, xc, yc = X[a], Y[a], X[b], Y[b], X[c], Y[c]
        longest2 = max(((xb - xa) ** 2 + (yb - ya) ** 2, (xc - xb) ** 2 + (yc - yb) ** 2,
                        (xa - xc) ** 2 + (ya - yc) ** 2))
    else:
        longest2 = max((X[f[(e + 1) % n]] - X[f[e]]) ** 2 + (Y[f[(e + 1) % n]] - Y[f[e]]) ** 2 for e in range(n))
    if longest2 <= 0:
        return 0.0
    ratio = 2.0 * abs(area) / longest2
    if n == 3 or ratio > 0.6:
        return ratio
    corners = [(X[k], Y[k]) for k in f]
    least = min(dist_point_seg(corners[c], corners[e], corners[(e + 1) % n])
                for c in range(n) for e in range(n) if c != e and c != (e + 1) % n)
    return least / math.sqrt(longest2)


def relax(pts, faces, n_fixed, iterations=6, weight=0.5):
    """Laplacian relax of the free vertices, never flipping a face. Boundary loops stay put;
    a regular grid is its own average, so only the transition zone moves.

    Each face's area is worked out once a move, for the flip test and the thinness test both, with the
    coordinates in two flat lists and each free point's neighbours and faces listed once: the same sums in the same
    order as before, so the same points, three times as fast (a third of a Build Ground's time was spent here)."""
    nbr = {}
    for f in faces:
        for k in range(len(f)):
            a, b = f[k], f[(k + 1) % len(f)]
            nbr.setdefault(a, set()).add(b)
            nbr.setdefault(b, set()).add(a)
    vfaces = {}
    for fi, f in enumerate(faces):
        for i in f:
            vfaces.setdefault(i, []).append(fi)
    X = [p[0] for p in pts]
    Y = [p[1] for p in pts]
    F = [tuple(f) for f in faces]
    sign = [1.0 if _area_xy(X, Y, f) >= 0 else -1.0 for f in F]
    work = []                   # each free point in the order of nbr: its neighbours (a set's order: never changed)
    for i in nbr:
        if i >= n_fixed:
            ns = tuple(nbr[i])
            around = [(F[fi], sign[fi]) for fi in vfaces.get(i, ())]
            work.append((i, ns, len(ns), around, all(len(f) in (3, 4) for f, _s in around)))
    for _ in range(iterations):
        for i, ns, count, around, simple in work:
            ax = sum([X[j] for j in ns]) / count
            ay = sum([Y[j] for j in ns]) / count
            ox, oy = X[i], Y[i]
            nx = ox + (ax - ox) * weight
            ny = oy + (ay - oy) * weight
            X[i], Y[i] = nx, ny
            # never flipping a face round the point or closing it up; and never squeezing the faces round
            # it to a sliver: a corner left a hair from the far side is a T-junction in all but name (Check Level
            # Mesh counts one). A move is held back when the thinnest face round the point ends thinner than
            # RELAX_SLIVER and thinner than it was; one that leaves the thinnest face better off goes ahead, so
            # points that start bunched together still spread out
            ok, after = True, None
            for f, s in around:
                if simple and len(f) == 4:
                    a, b, c, d = f
                    xa, ya, xb, yb, xc, yc, xd, yd = X[a], Y[a], X[b], Y[b], X[c], Y[c], X[d], Y[d]
                    area = 0.5 * sum((xa * yb - xb * ya, xb * yc - xc * yb, xc * yd - xd * yc, xd * ya - xa * yd))
                    if area * s <= 0 or abs(area) < 1e-12:
                        ok = False
                        break
                    longest2 = max(((xb - xa) ** 2 + (yb - ya) ** 2, (xc - xb) ** 2 + (yc - yb) ** 2,
                                    (xd - xc) ** 2 + (yd - yc) ** 2, (xa - xd) ** 2 + (ya - yd) ** 2))
                    if longest2 <= 0:
                        t = 0.0
                    else:
                        t = 2.0 * abs(area) / longest2
                        if t <= 0.6:
                            t = _thin_xy(X, Y, f, area)
                elif simple:
                    a, b, c = f
                    xa, ya, xb, yb, xc, yc = X[a], Y[a], X[b], Y[b], X[c], Y[c]
                    area = 0.5 * sum((xa * yb - xb * ya, xb * yc - xc * yb, xc * ya - xa * yc))
                    if area * s <= 0 or abs(area) < 1e-12:
                        ok = False
                        break
                    longest2 = max(((xb - xa) ** 2 + (yb - ya) ** 2, (xc - xb) ** 2 + (yc - yb) ** 2,
                                    (xa - xc) ** 2 + (ya - yc) ** 2))
                    t = 2.0 * abs(area) / longest2 if longest2 > 0 else 0.0
                else:
                    area = _area_xy(X, Y, f)
                    if area * s <= 0 or abs(area) < 1e-12:
                        ok = False
                        break
                    t = _thin_xy(X, Y, f, area)
                if after is None or t < after:
                    after = t
            if not ok:
                X[i], Y[i] = ox, oy             # a face round it flipped (or closed up): put it back
                continue
            if after is not None and after < RELAX_SLIVER:
                X[i], Y[i] = ox, oy
                before = min(_thin_xy(X, Y, f, _area_xy(X, Y, f)) for f, _s in around)
                if before <= after:
                    X[i], Y[i] = nx, ny
    if all(len(p) == 2 for p in pts):
        return list(zip(X, Y))
    return [(x, y) + tuple(p[2:]) for x, y, p in zip(X, Y, pts)]     # any coordinate past y kept, as given


RELAX_SLIVER = 0.08     # relax never squeezes a face thinner than this share of its longest side


def _thinness(corners):
    """How close a face comes to a sliver: the least distance from a corner to a side it is not on, over its longest
    side (about 0.87 for an equilateral triangle, 1 for a square, 0 for a corner on the far side)."""
    n = len(corners)
    longest2 = max((corners[(e + 1) % n][0] - corners[e][0]) ** 2 + (corners[(e + 1) % n][1] - corners[e][1]) ** 2
                   for e in range(n))
    if longest2 <= 0:
        return 0.0
    ratio = 2.0 * abs(_face_area(corners)) / longest2
    if n == 3 or ratio > 0.6:
        return ratio            # a triangle's least height over its longest side; a quad this full is no sliver
    least = min(dist_point_seg(corners[c], corners[e], corners[(e + 1) % n])
                for c in range(n) for e in range(n) if c != e and c != (e + 1) % n)
    return least / math.sqrt(longest2)


def join_to_quads(pts, tris, min_score=0.2):
    """Pair triangles into convex, well-shaped quads (2D).

    Greedy best-first pairing, then augmenting paths (unpaired - pair - pair - unpaired)
    that re-pair neighbours to rescue stranded triangles. Maximises the number of quads
    without accepting bad shapes."""
    edge_tris = {}
    for ti, t in enumerate(tris):
        for k in range(3):
            a, b = t[k], t[(k + 1) % 3]
            edge_tris.setdefault((min(a, b), max(a, b)), []).append(ti)

    def quad_of(ta, tb, a, b):
        t1, t2 = tris[ta], tris[tb]
        o1 = [v for v in t1 if v not in (a, b)][0]
        o2 = [v for v in t2 if v not in (a, b)][0]
        i = t1.index(o1)
        return [o1, t1[(i + 1) % 3], o2, t1[(i + 2) % 3]]

    def quad_score(q):
        P = [Vector(pts[i]) for i in q]
        s = 0.0
        worst = 1.0
        for k in range(4):
            a, b, c = P[k - 1], P[k], P[(k + 1) % 4]
            u, v = a - b, c - b
            if u.length < 1e-12 or v.length < 1e-12:
                return None
            cr = u.x * v.y - u.y * v.x
            if k == 0:
                s = math.copysign(1.0, cr)
            elif math.copysign(1.0, cr) != s:
                return None
            worst = min(worst, 1.0 - abs(u.angle(v) - math.pi / 2) / (math.pi / 2))
        L = [(P[k] - P[(k + 1) % 4]).length for k in range(4)]
        return worst * min(1.0, 2.5 * min(L) / max(L))

    cand = {}                       # tri -> {neighbour tri: (score, quad)}
    for (a, b), ts in edge_tris.items():
        if len(ts) != 2:
            continue
        q = quad_of(ts[0], ts[1], a, b)
        sc = quad_score(q)
        if sc is not None and sc >= min_score:
            cand.setdefault(ts[0], {})[ts[1]] = (sc, q)
            cand.setdefault(ts[1], {})[ts[0]] = (sc, q)
    mate = {}
    order = sorted(((sc, x, y) for x, nb in cand.items() for y, (sc, _) in nb.items() if x < y), reverse=True)
    for sc, x, y in order:
        if x not in mate and y not in mate:
            mate[x], mate[y] = y, x

    def augment(u, depth=6):
        # alternating BFS: u -(free edge)- v =(matched)= w -(free)- ...
        prev = {u: None}
        frontier = [u]
        for _ in range(depth):
            nxt = []
            for x in frontier:
                for v in cand.get(x, {}):
                    if v in prev or v == x:
                        continue
                    if v not in mate:
                        # found: flip along the path
                        prev[v] = x
                        path = [v]
                        while prev[path[-1]] is not None:
                            path.append(prev[path[-1]])
                        path.reverse()                  # u, v1, w1, v2, w2, ..., end
                        for k in range(0, len(path) - 1, 2):
                            a_, b_ = path[k], path[k + 1]
                            mate[a_], mate[b_] = b_, a_
                        return True
                    w = mate[v]
                    if w in prev:
                        continue
                    prev[v] = x
                    prev[w] = v
                    nxt.append(w)
            frontier = nxt
            if not frontier:
                break
        return False

    for u in range(len(tris)):
        if u not in mate and u in cand:
            augment(u)
    faces, done = [], set()
    for x, y in mate.items():
        if x in done:
            continue
        done.update((x, y))
        faces.append(cand[x][y][1])
    faces.extend(t for ti, t in enumerate(tris) if ti not in mate)
    return faces


# ---------------------------------------------------------------------------
# Regions and the build
# ---------------------------------------------------------------------------

@dataclass(eq=False)
class Region:
    name: str
    loop: list                  # CCW (x, y), resampled
    z: float                    # land height / water surface height
    kind: str = 'LAND'          # LAND, WATER, HOLE
    edge: str = 'WALL'          # WALL, CAPPED, BANK
    bank: float = 1.5           # bank width (scene units)
    depth: float = 2.0          # water depth / hole drop (scene units)
    cap: float = 0.25           # unused: a CAPPED edge is one ring of ground faces set to Paving, not a separate rim
    lean: float = 0.0           # WALL/CAPPED/HOLE: degrees the wall leans back from vertical
    rings: int = 0              # Expand: terrace rings grown from the curve (see expand_regions)
    ring_width: float = 2.048   # Expand: width of each ring (scene units)
    ring_dir: str = 'OUT'       # Expand: OUT = rings outside the curve, IN = ledges inside it
    ring_edge: str = 'SAME'     # Expand: the rings' edges: SAME as the curve's, WALL or BANK
    parent: object = None
    children: list = field(default_factory=list)
    area: float = 0.0
    drawn: list = None          # Fill: Lattice: the loop before it was slid onto the lattice (_conform_regions)

    @property
    def floor_z(self):
        if self.kind == 'WATER':
            return self.z - self.depth
        return self.z


@dataclass
class StairMarker:
    name: str
    pos: tuple                  # (x, y)
    width: float
    max_rise: float
    tread: float
    across: int = 3


@dataclass
class Cutter:
    name: str
    loops: list                 # outline loops (x, y) CCW
    base_z: float               # lowest z of the object
    loop_base: list = None      # each loop's own lowest z (an object standing on two levels); None: base_z for all


@dataclass
class BuildResult:
    verts: list
    faces: list
    roles: list
    light: list
    water_verts: list
    water_faces: list
    ports: dict
    warnings: list
    stats: dict
    bands: list = field(default_factory=list)   # per face: index into BANDS
    uvs: list = field(default_factory=list)     # per face: [(u, v)] per corner in face order, or None


# Texture-flow bands on edge faces. 'surface' = walkable ground, treads and anything
# that is not part of an edge.
BANDS = ['surface', 'crest', 'face', 'foot']


class MeshAcc:
    """Vertex-welding accumulator keyed on exact (rounded) coordinates."""

    def __init__(self, unit):
        self.q = unit * 1e-6
        self.map, self.verts, self.faces, self.roles, self.light = {}, [], [], [], {}
        self.bands, self.uvs = [], []

    def v(self, x, y, z, light=1.0):
        k = (round(x / self.q), round(y / self.q), round(z / self.q))
        i = self.map.get(k)
        if i is None:
            i = len(self.verts)
            self.map[k] = i
            self.verts.append((x, y, z))
            self.light[i] = light
        else:
            self.light[i] = min(self.light[i], light) if light < 1.0 else self.light[i]
        return i

    def face(self, ids, role, band=0, uv=None):
        if len(set(ids)) < len(ids):
            # a corner repeating the one before it (a wall column whose foot points were closed up) is
            # dropped, keeping the rest of the face: a quad with two corners on one point is a triangle
            keep = [k for k in range(len(ids)) if ids[k] != ids[k - 1]]
            ids = [ids[k] for k in keep]
            uv = [uv[k] for k in keep] if uv is not None else None
        if len(set(ids)) == len(ids) >= 3:
            self.faces.append(tuple(ids))
            self.roles.append(role)
            self.bands.append(band)
            self.uvs.append(uv)



# ---------------------------------------------------------------------------
# Overlapping curves merge; curves grow terrace rings
# ---------------------------------------------------------------------------

def union_loops(loops, tile=2.048):
    """The outlines of the union of CCW loops that overlap: (outer loops CCW, gap loops CW) from a constrained
    triangulation of all of them (triangles inside any loop), its boundary edges walked into loops."""
    verts, faces = [], []
    for L in loops:
        base = len(verts)
        verts += [Vector((p[0], p[1])) for p in L]
        faces.append(list(range(base, base + len(L))))
    out_v, _e, out_f, *_ = delaunay_2d_cdt(verts, [], faces, 1, 1e-7 * tile, False)
    directed = set()
    for f in out_f:
        if signed_area([out_v[i] for i in f]) < 0:
            f = list(reversed(f))
        for k in range(len(f)):
            directed.add((f[k], f[(k + 1) % len(f)]))
    nxt = {}
    for a, b in directed:
        if (b, a) not in directed:
            nxt.setdefault(a, []).append(b)
    outers, gaps = [], []
    used = set()
    for start in list(nxt):
        for first in nxt[start]:
            if (start, first) in used:
                continue
            loop, a, b = [start], start, first
            used.add((a, b))
            while b != start and len(loop) <= len(out_v):
                loop.append(b)
                cand = [c for c in nxt.get(b, []) if (b, c) not in used]
                if not cand:
                    break
                a, b = b, cand[0]
                used.add((a, b))
            if b != start or len(loop) < 3:
                continue
            pts = [(out_v[i].x, out_v[i].y) for i in loop]
            (outers if signed_area(pts) > 0 else gaps).append(pts)
    return outers, gaps


def merge_overlaps(regions, spacing, tile, warnings):
    """Region curves that cross each other merge into one region when they are the same kind at the same level:
    two overlapping Land curves make one shape (a plateau with a lobe, a bay). Crossing curves that differ are
    left for nest() to report. The merged region takes the largest curve's settings."""
    def same(a, b):
        return a.kind == b.kind and abs(a.z - b.z) <= 1e-4 * tile and (a.kind != 'HOLE' or abs(a.depth - b.depth) <= 1e-4 * tile)
    parent = list(range(len(regions)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, a in enumerate(regions):
        for j in range(i + 1, len(regions)):
            b = regions[j]
            if same(a, b) and loops_cross(a.loop, b.loop):
                parent[find(i)] = find(j)
    groups = {}
    for i in range(len(regions)):
        groups.setdefault(find(i), []).append(regions[i])
    out = []
    for members in groups.values():
        if len(members) == 1:
            out.append(members[0])
            continue
        outers, gaps = union_loops([m.loop for m in members], tile)
        names = ' + '.join(m.name for m in members)
        if len(outers) != 1:
            raise GroundError(f"The overlapping curves {names} could not be merged into one outline; move them "
                              "apart or overlap them more")
        lead = max(members, key=lambda m: abs(signed_area(m.loop)))
        loop = make_ccw(resample_closed(outers[0], spacing,
                                        corners=not offsets_foot(lead.edge, lead.bank, lead.lean)))
        merged = Region(names, loop, lead.z, lead.kind, lead.edge, lead.bank, lead.depth, lean=lead.lean,
                        rings=lead.rings, ring_width=lead.ring_width, ring_dir=lead.ring_dir, ring_edge=lead.ring_edge)
        merged.area = abs(signed_area(loop))
        out.append(merged)
        note = f"Merged {names} into one {lead.kind.title()} region"
        if gaps:
            note += f"; the {len(gaps)} gap(s) they enclose are filled (draw a Hole curve there to keep one)"
        warnings.append(note)
    regions[:] = out


def _snap(z, step):
    return round(z / step) * step if step > 0 else z


def expand_regions(regions, spacing, tile, level_step, warnings):
    """Grow each curve's Expand rings into regions of their own, before the final nesting. Rings take even steps
    between the curve's level and the level of the ground round it (its parent), snapped to the Level Step:
    Outward, each ring lies Ring Width further out, so a raised curve becomes a stepped hill and a sunken one a
    funnel; Inward, the rings are ledges inside the curve and the curve's own area (land, water or a hole) moves
    in by Rings x Ring Width, so a pit or a pond gets ledges down into it and a raised curve a stepped top.
    Each ring is a quad band between two outlines (the transition is lofted by the fill)."""
    if not any(r.rings > 0 for r in regions):
        return
    nest(regions)                               # where each curve sits, for its parent's level
    added = []
    for r in list(regions):
        if r.rings <= 0:
            continue
        p = r.parent
        if p is None or surface_z(p) is None:
            warnings.append(f"'{r.name}': Expand needs ground round the curve to step towards; it is the outermost "
                            "curve, so it has no rings")
            continue
        zp = surface_z(p)
        zr = zp - r.depth if r.kind == 'HOLE' else r.z
        n = r.rings
        heights = []
        for k in range(1, n + 1):
            f = k / (n + 1)
            h = _snap(zr + (zp - zr) * f if r.ring_dir == 'OUT' else zp + (zr - zp) * f, level_step)
            if abs(h - zp) < 1e-6 * tile or abs(h - zr) < 1e-6 * tile or (heights and abs(h - heights[-1]) < 1e-6 * tile):
                continue
            heights.append(h)
        if len(heights) < n:
            warnings.append(f"'{r.name}': only {len(heights)} of {n} Expand rings fit between its level and the "
                            "ground round it at this Level Step")
        if not heights:
            continue
        edge = r.edge if r.ring_edge == 'SAME' else r.ring_edge
        # A ring may not reach another curve (or another curve's rings), nor leave the ground round it: the rings
        # stop there rather than the build failing on a crossing the user never drew.
        others = [o.loop for o in regions if o is not r and o is not p] + [a.loop for a in added]
        loops, blocked = [], False
        for k in range(1, len(heights) + 1):
            d = -k * r.ring_width if r.ring_dir == 'OUT' else k * r.ring_width
            got = offset_loops(r.loop, d, spacing)
            if len(got) != 1:
                break                         # it split in two or closed up: the rings stop here
            L = make_ccw(resample_closed(got[0], spacing))
            if self_crosses(L) or (r.ring_dir == 'IN' and inradius(L, spacing) < 0.75 * spacing):
                break                         # folded, or too thin to fill: a sliver would hide faces
            if (loops_cross(L, p.loop) or not point_in_poly(L[0], p.loop)
                    or any(loops_cross(L, o) for o in others)):
                blocked = True
                break
            loops.append(L)
        if len(loops) < len(heights):
            why = ("they reach another curve or the edge of the ground round it" if blocked
                   else "the shape splits or closes up")
            warnings.append(f"'{r.name}': only {len(loops)} Expand ring(s) fit before {why}; narrow the rings")
            heights = heights[:len(loops)]
        if not heights:
            continue
        if r.ring_dir == 'OUT':
            for k, (L, h) in enumerate(zip(loops, heights), 1):
                added.append(Region(f"{r.name} ring {k}", L, h, 'LAND', edge, r.bank, r.depth, lean=r.lean))
            if r.kind == 'HOLE':
                r.depth = heights[0] - (zp - r.depth)
        else:
            rims = [r.loop] + loops[:-1]
            for k, (L, h) in enumerate(zip(rims, heights), 1):
                added.append(Region(f"{r.name} ledge {k}", L, h, 'LAND', edge, r.bank, r.depth, lean=r.lean))
            r.loop = loops[len(heights) - 1]
            if r.kind == 'HOLE':
                r.depth = heights[-1] - (zp - r.depth)
    for r in regions + added:
        r.parent = None
        r.children = []
        r.area = abs(signed_area(r.loop))
    regions.extend(added)


def nest(regions):
    """Give every region its parent (the smallest region it sits inside). Every nesting problem is collected
    before one GroundError reports them all: crossing pairs, regions inside a hole, outermost curves that
    are not Land."""
    problems = []
    regions.sort(key=lambda r: -r.area)
    for i, r in enumerate(regions):
        for other in regions[:i]:
            if loops_cross(r.loop, other.loop):
                problems.append(f"'{r.name}' crosses '{other.name}'. Curves that overlap merge only when they are "
                                "the same kind at the same level; otherwise nest one fully inside the other")
        best = None
        for other in regions[:i]:
            if point_in_poly(r.loop[0], other.loop):
                if best is None or other.area < best.area:
                    best = other
        r.parent = best
        if best is not None:
            best.children.append(r)
    for r in regions:
        if r.parent is not None and r.parent.kind == 'HOLE':
            problems.append(f"'{r.name}' is inside the hole '{r.parent.name}'. Nothing is built inside a hole; "
                            "move it out, or make the hole Land or Water")
    roots = [r for r in regions if r.parent is None]
    for r in roots:
        if r.kind != 'LAND':
            problems.append(f"'{r.name}' is the outermost curve, so it must be Land (it is {r.kind.title()})")
    if problems:
        raise GroundError.of(problems)
    return roots


def surface_z(r):
    """Height of the walkable surface of region r (None for holes)."""
    if r.kind == 'HOLE':
        return None
    return r.floor_z


FOOT_CLOSE = 0.1        # neighbouring foot points nearer than this share of the outline's spacing become one
INWARD_FOLD = 1.3       # a foot spreading inward further than this times the area's inradius folds through itself
                        # (random layouts: up to 1.24 built clean, from 1.46 they crossed)


def _close_up(foot, crest):
    """A bank's or leaning wall's foot with neighbouring points that the offset squeezed together (inside a
    bend) put on one point. Left a hair apart they made a sliver at the foot and a T-junction against it. The loop
    keeps one point per crest point, so the wall's columns still pair up; a repeated point closes that column to a
    triangle (MeshAcc.face), and the fill inside sees it once (_distinct)."""
    n = len(foot)
    if n < 4:
        return foot
    steps = sorted(math.hypot(crest[(i + 1) % n][0] - crest[i][0], crest[(i + 1) % n][1] - crest[i][1])
                   for i in range(n))
    near = FOOT_CLOSE * steps[n // 2]
    out = list(foot)
    for i in range(1, n):
        if math.hypot(out[i][0] - out[i - 1][0], out[i][1] - out[i - 1][1]) < near:
            out[i] = out[i - 1]
    if out[-1] != out[0] and math.hypot(out[-1][0] - out[0][0], out[-1][1] - out[0][1]) < near:
        last = out[-1]                  # the run at the end of the loop, closed up onto the first point
        k = n - 1
        while k > 0 and out[k] == last:
            out[k] = out[0]
            k -= 1
    if len(_distinct(out)) < 3:
        return foot
    return out


def _rungs_cross(crest, foot, chunk=256):
    """Whether two rungs of a bank (crest[i] -> foot[i], each column's line down the slope) cross: the bank's
    faces then pass through each other. A foot offset further than the middle of a small area does it with every
    point a tidy loop near the middle, which neither crosses itself nor comes near the far side of the crest."""
    A = np.asarray(crest, dtype=np.float64)
    B = np.asarray(foot, dtype=np.float64)
    n = len(A)
    if n < 2 or len(B) != n:
        return False
    span = float(np.ptp(A, axis=0).max()) or 1.0
    eps = 1e-9 * span * span

    def orient(p, q, r):          # broadcast: the sign of (q - p) x (r - p)
        return (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0])
    for s in range(0, n, chunk):
        a, b = A[s:s + chunk, None, :], B[s:s + chunk, None, :]
        c, d = A[None, :, :], B[None, :, :]
        hit = ((orient(a, b, c) * orient(a, b, d) < -eps * eps) & (orient(c, d, a) * orient(c, d, b) < -eps * eps))
        if hit.any():
            return True
    return False


def _foot_meets_itself(foot, crest):
    """Whether two stretches of a foot that are not neighbours along it come together (within FOOT_CLOSE of
    the outline's spacing): the bank from opposite sides of a small area meeting in its middle. It neither crosses
    itself nor turns round there, but its rows were built folded onto each other."""
    n = len(foot)
    steps = sorted(math.hypot(crest[(i + 1) % len(crest)][0] - crest[i][0], crest[(i + 1) % len(crest)][1] - crest[i][1])
                   for i in range(len(crest)))
    near = FOOT_CLOSE * steps[len(steps) // 2]
    if n < 3 or abs(signed_area(foot)) < near * near:
        return True             # closed up to next to nothing: the bank met itself across the whole area
    if n < 5:
        return False
    P = np.asarray(foot, dtype=np.float64)
    d2 = ((P[:, None, :] - P[None, :, :]) ** 2).sum(-1)
    idx = np.arange(n)
    apart = np.abs(idx[:, None] - idx[None, :])
    apart = np.minimum(apart, n - apart)
    return bool(((d2 < near * near) & (apart >= 3)).any())


def _distinct(loop):
    """A loop without a point that repeats the one before it (a closed-up foot). The very same list when nothing
    repeats: the lattice fill finds a region's slid loop by the loop it was given (_conform_regions)."""
    if all(p != loop[i - 1] for i, p in enumerate(loop)):
        return loop
    out = [p for i, p in enumerate(loop) if p != loop[i - 1]]
    return out if out else list(loop[:1])


def edge_info(r):
    """For region r against its parent: crest z, foot z, which side is lower, loops."""
    p = r.parent
    zp = surface_z(p)
    lean_w = math.tan(math.radians(max(0.0, min(r.lean, 60.0))))
    if r.kind == 'HOLE':
        raw = offset_loop(r.loop, r.depth * lean_w) if lean_w > 0 else r.loop
        foot = _close_up(raw, r.loop) if lean_w > 0 else r.loop
        return dict(z_hi=zp, z_lo=zp - r.depth, lower='inside', crest=r.loop, foot=foot, raw_foot=raw, style='WALL',
                    leaning=lean_w > 0)
    zr = surface_z(r)
    if abs(zr - zp) < 1e-9:
        return dict(z_hi=zp, z_lo=zp, lower=None, crest=r.loop, foot=r.loop, style='FLAT')
    raised = zr > zp
    style = r.edge
    crest = r.loop
    spread = 0.0
    if style == 'BANK':
        spread = r.bank                          # the bank spreads from the crest toward the lower side
    elif lean_w > 0:
        spread = abs(zr - zp) * lean_w           # a leaning wall does too, by height x tan(lean)
    raw = offset_loop(r.loop, -spread if raised else spread) if spread > 0 else r.loop
    foot = _close_up(raw, r.loop) if spread > 0 else r.loop
    return dict(z_hi=max(zr, zp), z_lo=min(zr, zp), lower='outside' if raised else 'inside',
                crest=crest, foot=foot, raw_foot=raw, style=style, leaning=style != 'BANK' and spread > 0)


def insert_notch(loop, pos, width, across):
    """Replace the part of a CCW loop around the point nearest `pos` by a straight chord of
    `across` segments. Returns (new_loop, index_of_chord_start)."""
    n = len(loop)
    best, bi, bt = None, 0, 0.0
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((pos[0] - a[0]) * dx + (pos[1] - a[1]) * dy) / L2))
        d = math.hypot(pos[0] - (a[0] + t * dx), pos[1] - (a[1] + t * dy))
        if best is None or d < best:
            best, bi, bt = d, i, t
    cum = [0.0]
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = cum[-1]
    s_mid = cum[bi] + bt * (cum[bi + 1] - cum[bi])
    if width >= total * 0.8:
        raise GroundError("the stairs are wider than this terrace edge allows. Move the marker to a longer edge, "
                          "or make the stairs narrower")

    def at(s):
        s %= total
        i = max(k for k in range(n) if cum[k] <= s)
        a, b = loop[i], loop[(i + 1) % n]
        seg = cum[i + 1] - cum[i]
        t = 0.0 if seg == 0 else (s - cum[i]) / seg
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    s0, s1 = s_mid - width / 2, s_mid + width / 2
    A, B = at(s0), at(s1)
    chord = [(A[0] + (B[0] - A[0]) * c / across, A[1] + (B[1] - A[1]) * c / across) for c in range(across + 1)]
    keep = []
    for i in range(n):
        s = cum[i]
        # distance along the loop from s0, wrapped
        rel = (s - s0) % total
        if rel <= (s1 - s0) + 1e-9 * total:
            continue
        keep.append((rel, loop[i]))
    keep.sort()
    # guard: keep neighbours at least a fraction of a segment away from the chord ends
    seg_min = 0.35 * width / across
    cleaned = [p for rel, p in keep
               if math.hypot(p[0] - A[0], p[1] - A[1]) > seg_min and math.hypot(p[0] - B[0], p[1] - B[1]) > seg_min]
    new_loop = chord + cleaned
    return new_loop, 0, best


FILLS = ('RINGS', 'LATTICE')


def _conform_regions(regions, notched, spacing):
    """Fill: Lattice. Slide each eligible region's loop onto the world lattice, in place.

    Eligible: the outermost region and regions whose edge is an upright Wall or Capped Wall, or level
    with the land around them; not banks or leaning walls (their foot is an offset of the crest, off the
    lattice) and not walls with stairs (the flight needs its notch). Returns ({id(loop): conformed},
    warnings). A loop that would cross itself, or come within a cell of another, keeps its ring fill."""
    out, notes, keyed = {}, [], {}
    for r in regions:
        if r in notched:
            continue
        if r.parent is not None:
            info = edge_info(r)
            if info['style'] not in ('WALL', 'CAPPED', 'FLAT') or info.get('leaning'):
                continue
        c = conform_loop(r.loop, spacing)
        xy = [p for _, p in c]
        if len(c) < 3 or signed_area(xy) <= 0 or self_crosses(xy):
            notes.append(f"'{r.name}' is too small or too tight for the lattice; it keeps the ring fill")
            continue
        keyed[r] = (c, xy)
    clash = set()
    owner = {}
    for r, (c, _) in keyed.items():
        for k, _ in c:
            if k in owner and owner[k] is not r:
                clash.update((r, owner[k]))
            owner[k] = r
    items = list(keyed.items())
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            if loops_cross(items[a][1][1], items[b][1][1]):
                clash.update((items[a][0], items[b][0]))
    for r in sorted(clash, key=lambda r: r.name):
        notes.append(f"'{r.name}' comes within a cell of another curve; it keeps the ring fill")
    for r, (c, xy) in keyed.items():
        if r in clash:
            continue
        r.drawn, r.loop = r.loop, xy
        out[id(r.loop)] = c
    return out, notes


def _cutter_owner(L, land, tile):
    """The region one outline of an object to seat stands on, or None (off the ground): the deepest holding all of
    it. Its middle can be elsewhere: a U-shaped wall round a raised area or a pond stands on the ground round it,
    with the area inside the U. An outline reaching past a deeper region's edge, or past the ground's, goes by its
    middle as before, so the build names that edge. `land`: (region, its bbox) for the regions to stand on, smallest
    first."""
    near = 1e-6 * tile
    x0, y0, x1, y1 = bbox(L)
    meets = [(r, b) for r, b in land
             if b[0] - near <= x1 and x0 <= b[2] + near and b[1] - near <= y1 and y0 <= b[3] + near]

    def holds(r, b):
        if not (b[0] - near <= x0 and x1 <= b[2] + near and b[1] - near <= y0 and y1 <= b[3] + near):
            return False
        segs = None
        for p in L:
            if not point_in_poly(p, r.loop):
                segs = segs or loop_segments(r.loop)
                if min(dist_point_seg(p, a, c) for a, c in segs) >= near:
                    return False
        return True
    whole = next((r for r, b in meets if holds(r, b)), None)
    if whole is not None and not any(r.area < whole.area and any(point_in_poly(p, r.loop) for p in L)
                                     for r, _b in meets):
        return whole
    centre = (sum(p[0] for p in L) / len(L), sum(p[1] for p in L) / len(L))
    return next((r for r, _b in meets if point_in_poly(centre, r.loop)), None)


def build(regions, markers, cutters, spacing, tile, course, rolling=0.0,
          rolling_size=8.0, seed=0, fill='RINGS', level_step=0.0):
    """Build the ground. Heights must already be snapped by the caller.

    fill='RINGS' (the default) fills each area with a world grid core and a loop following every
    boundary; fill='LATTICE' runs the world grid up to each eligible outline (see conform_loop)."""
    if fill not in FILLS:
        raise GroundError(f"Unknown fill '{fill}'")
    warnings = []
    if not regions:
        raise GroundError("No region curves to build from. Draw a closed curve and use Make from Curve > Ground Region "
                          "on it first")
    problems = []
    for r in regions:
        if len(r.loop) < 3 or self_crosses(r.loop):
            problems.append(f"'{r.name}' crosses itself; untangle the curve")
            continue
        r.area = abs(signed_area(r.loop))
        if r.area <= 1e-10 * tile * tile:
            problems.append(f"'{r.name}' encloses no usable area. Move its points apart to make a closed outline")
    if problems:
        raise GroundError.of(problems)
    merge_overlaps(regions, spacing, tile, warnings)
    expand_regions(regions, spacing, tile, level_step, warnings)
    nest(regions)

    # ---- stair markers: attach to the nearest WALL/CAPPED edge ------------------
    notches = {}      # region -> list of (marker, chord points)
    stair_sets = []
    for m in markers:
        best = None
        for r in regions:
            if r.parent is None or r.kind == 'HOLE':
                continue
            d = min(dist_point_seg(m.pos, a, b) for a, b in loop_segments(r.loop))
            if best is None or d < best[0]:
                best = (d, r)
        if best is None or best[0] > 4.0 * tile:
            warnings.append(f"Stair marker '{m.name}' is not within 4 tiles of a region edge; skipped")
            continue
        style = edge_info(best[1])['style']
        if style == 'BANK':
            warnings.append(f"Stair marker '{m.name}': '{best[1].name}' has a Bank edge. Stairs cut into Wall "
                            "or Capped Wall edges; a bank is already walkable")
            continue
        if style == 'FLAT':
            warnings.append(f"Stair marker '{m.name}': '{best[1].name}' is level with the land around it, "
                            "so there is nothing to climb")
            continue
        r = best[1]
        try:
            new_loop, _, _ = insert_notch(r.loop, m.pos, m.width, m.across)
        except GroundError as exc:
            warnings.append(f"Stair marker '{m.name}': {exc}")
            continue
        if self_crosses(new_loop):
            warnings.append(f"Stair marker '{m.name}' is too close to a sharp bend; skipped")
            continue
        # a second flight on the same wall must leave the earlier flights' notches intact
        clash = next((pm for pm, pc in notches.get(r, []) if _find_run(new_loop, pc) is None), None)
        if clash is not None:
            warnings.append(f"Stair marker '{m.name}' overlaps the stairs at '{clash.name}' on '{r.name}'; "
                            "skipped. Move it further along the wall")
            continue
        r.loop = new_loop
        notches.setdefault(r, []).append((m, new_loop[:m.across + 1]))
        if r.lean > 0:
            warnings.append(f"'{r.name}' has stairs, so its wall is built upright (Lean is ignored on a "
                            "wall with stairs)")
            r.lean = 0.0

    # ---- a bank or leaning wall must not fold over itself -------------------------------
    problems = []
    for r in regions:
        if r.parent is None:
            continue
        info = edge_info(r)
        foot = info['foot']
        if foot is r.loop:
            continue
        what = "bank" if info['style'] == 'BANK' else "leaning wall"
        # the foot as offset, before its squeezed points were closed up (closing them up can hide a fold), and
        # closed up, without its repeated points, for how near its stretches come
        raw = info.get('raw_foot', foot)
        once = _distinct(foot)
        if (self_crosses(raw) or signed_area(raw) <= 0 or _passes_far_side(r.loop, raw)
                or _foot_meets_itself(once, r.loop)):
            problems.append(f"The {what} of '{r.name}' folds over itself at its foot. "
                            + ("Narrow the bank" if what == "bank" else "Reduce Lean")
                            + " or smooth the tight bends in the curve")
            continue
        if info['lower'] == 'inside':
            # spreading inward further than the middle of the area is from its edge, the foot passes the
            # middle: a coarse outline (a few points at a large Spacing) neither crosses itself nor turns round,
            # and the far-side test skips the neighbouring stretches that are all of it, so the bank was built
            # folded through itself
            spread = max(math.hypot(f[0] - c[0], f[1] - c[1]) for f, c in zip(foot, r.loop))
            # measured on a coarse grid first (on a large area the fine one took seconds), finely only when close
            x0, y0, x1, y1 = bbox(r.loop)
            coarse = max(min(x1 - x0, y1 - y0) / 40.0, spacing / 4.0)
            middle = inradius(r.loop, spacing, coarse)
            if INWARD_FOLD * (middle + coarse) >= spread >= INWARD_FOLD * (middle - coarse):
                middle = inradius(r.loop, spacing, max(spacing / 4.0, spread / 20.0))
            # or less far, when the slope's lines from crest to foot cross on the way (below)
            if spread > INWARD_FOLD * middle or (spread > middle and _rungs_cross(r.loop, foot)):
                problems.append(f"The {what} of '{r.name}' reaches {spread / tile:.3g} tiles in, past the middle "
                                f"of the area inside it (about {middle / tile:.3g} tiles from its edge), so it would "
                                "fold through itself. "
                                + ("Narrow the bank" if what == "bank" else "Reduce Lean")
                                + " or make the area larger")
                continue
        if _rungs_cross(r.loop, foot):
            # the slope's lines from crest to foot cross, so its faces pass through each other: a foot
            # offset past the middle of a small area can be a tidy loop there, crossing nothing and near no far side
            problems.append(f"The {what} of '{r.name}' folds over itself at its foot. "
                            + ("Narrow the bank" if what == "bank" else "Reduce Lean")
                            + " or smooth the tight bends in the curve")
    if problems:
        raise GroundError.of(problems)

    lattice = {}
    if fill == 'LATTICE':
        lattice, notes = _conform_regions(regions, notches, spacing)
        warnings.extend(notes)

    # ---- stair geometry -------------------------------------------------------------
    for r, ms in notches.items():
        info = edge_info(r)
        for m, chord_pts in ms:
            # each flight remembers its own notch, so two flights on one wall never share one
            L = r.loop
            n = len(L)
            best_i = _find_run(L, chord_pts)
            chord = [L[(best_i + c) % n] for c in range(m.across + 1)]
            A, B = Vector(chord[0]), Vector(chord[-1])
            along = (B - A).normalized()
            left = Vector((-along.y, along.x))   # interior side of a CCW loop
            lower_dir = -left if info['lower'] == 'outside' else left
            dh = info['z_hi'] - info['z_lo']
            steps = max(1, int(math.ceil(dh / m.max_rise - 1e-6)))
            rise = dh / steps
            rows = []
            for k in range(steps + 1):
                d = (steps - k) * m.tread
                rows.append([(p[0] + lower_dir.x * d, p[1] + lower_dir.y * d) for p in chord])
            stair_sets.append(dict(region=r, marker=m, chord_start=best_i, rows=rows, steps=steps, rise=rise,
                                   z_lo=info['z_lo'], lower=info['lower']))
    stair_edges = {}   # region -> set of loop indices i whose riser column (i, i+1) is omitted
    for s in stair_sets:
        n = len(s['region'].loop)
        stair_edges.setdefault(s['region'], set()).update(
            (s['chord_start'] + c) % n for c in range(s['marker'].across))

    acc = MeshAcc(tile)
    ports = {}

    # ---- surfaces -----------------------------------------------------------------------
    def region_domain(r):
        """(outer loop, [hole loops]) of r's walkable surface, or None for holes."""
        if r.kind == 'HOLE':
            return None
        if r.parent is None:
            outer = r.loop
        else:
            info = edge_info(r)
            outer = info['foot'] if info['lower'] == 'inside' else info['crest']
        holes, capped, names, drawn = [], [], [], []
        for c in r.children:
            ci = edge_info(c)
            drawn.append(c.drawn)
            names.append(f"the bank of '{c.name}'" if (ci['style'] == 'BANK' and ci['lower'] == 'outside')
                         else f"the leaning wall of '{c.name}'" if (ci.get('leaning') and ci['lower'] == 'outside')
                         else f"'{c.name}'")
            if ci['lower'] == 'outside':      # raised child: its bank foot / wall base
                holes.append(ci['foot'])
                capped.append(False)
            else:                              # sunken child: its crest is our rim
                holes.append(ci['crest'])
                capped.append(ci['style'] == 'CAPPED')
        for s in stair_sets:
            owner = s['region'] if s['lower'] == 'inside' else s['region'].parent
            if owner is r:
                rows = s['rows']
                across = s['marker'].across
                rect = list(rows[0])                                   # front edge
                rect += [rows[k][across] for k in range(1, len(rows))]  # right side
                rect += list(reversed(rows[-1][:across]))               # chord back
                rect += [rows[k][0] for k in range(len(rows) - 2, 0, -1)]  # left side
                rect = make_ccw(rect)
                if not all(point_in_poly(p, outer) or dist_point_seg(p, *_nearest_seg(outer, p)) < 1e-6 * tile
                           for p in rect):
                    warnings.append(f"Stairs at '{s['marker'].name}' run outside the ground below them")
                holes.append(rect)
                capped.append(False)
                names.append(f"the stairs at '{s['marker'].name}'")
                drawn.append(None)
        return outer, holes, capped, names, drawn

    cutter_holes = {}
    land = sorted(((r, bbox(r.loop)) for r in regions if r.kind != 'HOLE'), key=lambda rb: rb[0].area)
    seated = 0
    for c in cutters:
        # each outline of the object goes into the region it stands on
        owned = [(L, z, _cutter_owner(L, land, tile))
                 for L, z in zip(c.loops, c.loop_base or [c.base_z] * len(c.loops))]
        if all(r is None for _L, _z, r in owned):
            warnings.append(f"Cutter '{c.name}' is outside the ground; skipped")
            continue
        if any(r is None for _L, _z, r in owned):
            warnings.append(f"Part of cutter '{c.name}' is outside the ground; that part is skipped")
        seated += 1
        for L, z, r in owned:
            if r is not None:
                cutter_holes.setdefault(r, []).append((c, L, z))

    stats = dict(regions=len(regions), stairs=len(stair_sets), cutters=len(cutters), seated=seated)
    # ---- every region's openings are checked before any region is filled, so one build reports them all
    domains = []
    problems = []
    for r in regions:
        dom = region_domain(r)
        if dom is None:
            continue
        outer, holes, capped, names, drawn = dom
        outer = make_ccw(_distinct(outer))
        holes = [_distinct(h) for h in holes]
        z = surface_z(r)
        for c, L, base in cutter_holes.get(r, []):
            if abs(base - z) > 0.1 * tile:
                said = (f"Cutter '{c.name}' sits {(base - z) / tile:+.2f} tiles from the ground under it; its base "
                        "won't meet the opening")
                if said not in warnings:
                    warnings.append(said)
            holes.append(L)
            capped.append(False)
            names.append(f"cutter '{c.name}'")
            drawn.append(None)
        outer_segs = loop_segments(outer)
        for h, nm in zip(holes, names):
            if not all(point_in_poly(p, outer) or min(dist_point_seg(p, a, b) for a, b in outer_segs) < 1e-6 * tile
                       for p in h):
                if nm.startswith('the stairs at '):
                    # a flight is not a bank: it runs one Tread per step out from its wall onto the lower ground
                    problems.append(f"{nm[0].upper() + nm[1:]} reach past the edge of '{r.name}': the flight runs one "
                                    "Tread per step onto the lower ground. Move the marker along the wall to where "
                                    "there is more room, or make the flight shorter: a larger Max Rise (fewer steps) "
                                    "or a smaller Tread")
                    continue
                problems.append(f"{nm[0].upper() + nm[1:]} reaches past the edge of '{r.name}'. "
                                "Move it inward, or make its bank narrower (or its Lean smaller)")
        for i in range(len(holes)):
            for j in range(i + 1, len(holes)):
                # and as drawn: a wall slid onto the lattice can come off another outline by a hair, which
                # no fill can weld, where the rings fill refuses the pair
                a, b = drawn[i] or holes[i], drawn[j] or holes[j]
                if ((loops_cross(holes[i], holes[j]) or (a is not holes[i] or b is not holes[j]) and loops_cross(a, b))
                        and not _share_chord(holes[i], holes[j], tile)):
                    problems.append(f"{names[i][0].upper() + names[i][1:]} and {names[j]} overlap on "
                                    f"'{r.name}'. Move them apart (or narrow a bank)")
        domains.append((r, outer, holes, capped, names))
    if problems:
        raise GroundError.of(problems)
    if fill == 'LATTICE':
        stats['lattice'] = stats['ringed'] = 0
    for r, outer, holes, capped, names in domains:
        z = surface_z(r)
        conformed = [lattice.get(id(L)) for L in [outer] + list(holes)] if lattice else [None]
        pts = None
        if all(c is not None for c in conformed):
            try:
                pts, faces, n_fixed = lattice_fill(conformed[0], conformed[1:], spacing)
                pts = relax(pts, faces, n_fixed, iterations=2)
                stats['lattice'] += 1
            except GroundError:
                pts = None
                warnings.append(f"'{r.name}': the lattice folds near a tight bend, so this area uses the ring fill")
        if pts is None:
            pts, faces, n_fixed = fill_domain(outer, holes, spacing, tile=tile, basin=r.kind == 'WATER')
            if fill == 'LATTICE':
                stats['ringed'] += 1
        fixed = set(range(n_fixed))
        base_role = 'floor' if r.kind == 'WATER' else 'grass'
        # cap rim: faces touching the crest loop of r (raised CAPPED region) become paving
        info = edge_info(r) if r.parent is not None else None
        cap_ids = set()
        if info and info['style'] == 'CAPPED' and info['lower'] == 'outside':
            cap_ids = set(range(len(outer)))
        start = len(outer)
        for h, cp in zip(holes, capped):
            if cp:
                cap_ids.update(range(start, start + len(h)))
            start += len(h)
        for f in faces:
            ids = []
            for i in f:
                x, y = pts[i]
                zz = z
                if rolling > 0 and i not in fixed:
                    zz += rolling * noise.noise(Vector((x / rolling_size, y / rolling_size, seed * 1.37)))
                ids.append(acc.v(x, y, zz, 1.1 if base_role == 'grass' else 0.6))
            role = base_role
            if cap_ids and sum(1 for i in f if i in cap_ids) >= 2:
                role = 'paving'
            acc.face(ids, role)
        if r.parent is None:
            ports['rim'] = [acc.v(p[0], p[1], z) for p in r.loop]

    # ---- edges: walls, banks, hole drops ------------------------------------------------
    edge_levels = {}
    for r in regions:
        if r.parent is None:
            continue
        info = edge_info(r)
        if info['style'] == 'FLAT' or info['z_hi'] - info['z_lo'] <= 1e-9:
            continue
        crest, foot = info['crest'], info['foot']
        z_hi, z_lo = info['z_hi'], info['z_lo']
        n = len(crest)
        dh = z_hi - z_lo
        omit = stair_edges.get(r, set())
        if info['style'] == 'BANK':
            slope_len = math.hypot(dh, r.bank)
            m = max(1, int(round(slope_len / course)))
        else:
            m = max(1, int(round(dh / course)))
        zs = [z_lo + dh * k / m for k in range(m + 1)]
        if r.kind == 'WATER' and z_lo < r.z < z_hi and all(abs(z - r.z) > 1e-6 * tile for z in zs):
            zs = sorted(zs + [r.z])
        # Stair flights cut into this wall need a row at every step on the two columns that meet the
        # flight's side walls (so the side walls share their vertices). Rows round the whole
        # wall would fill a cliff with thin rows for one flight (rulebook rule 32), so only the
        # columns beside a flight carry them, joined to the plain panels by triangles.
        side_cols = set()
        full = list(zs)
        if omit:
            lv = {round(z / (1e-6 * tile)): z for z in zs}
            for s in stair_sets:
                if s['region'] is r:
                    for k in range(s['steps'] + 1):
                        z = z_lo + k * s['rise']
                        lv.setdefault(round(z / (1e-6 * tile)), z)
                    side_cols.add(s['chord_start'] % n)
                    side_cols.add((s['chord_start'] + s['marker'].across) % n)
            full = sorted(lv.values())
        edge_levels[r] = full
        wall_role = 'rock'
        if info['style'] == 'BANK':
            wall_role = 'shore' if r.kind == 'WATER' else 'grass'
        col_zs = [full if i in side_cols else zs for i in range(n)]

        def wv(i, z):
            t = (z - z_lo) / dh if dh > 0 else 1.0       # 0 at foot, 1 at crest
            x = foot[i][0] + (crest[i][0] - foot[i][0]) * t
            y = foot[i][1] + (crest[i][1] - foot[i][1]) * t
            return acc.v(x, y, z, 0.7 + 0.35 * t)

        # texture flow: u runs along the crest (one seam per loop), v is world height, so a
        # course texture lines up across faces and a transition band is one continuous strip
        cum = [0.0]
        for i in range(n):
            a, b = crest[i], crest[(i + 1) % n]
            cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        eps = 1e-6 * tile

        def band_of(z0, z1):
            if abs(z1 - z_hi) <= eps and len(zs) > 2:
                return BANDS.index('crest')
            if abs(z0 - z_lo) <= eps and len(zs) > 2:
                return BANDS.index('foot')
            return BANDS.index('face') if len(zs) > 2 else BANDS.index('crest')

        if not side_cols:
            # No flight on this wall: build it exactly as it always was, in the same vertex and face order,
            # so walls without a flight rebuild identically.
            rows = [[wv(i, z) for i in range(n)] for z in zs]
            top = len(rows) - 2
            for k in range(len(rows) - 1):
                band = BANDS.index('crest') if k == top else BANDS.index('foot') if k == 0 else BANDS.index('face')
                v0, v1 = zs[k] / tile, zs[k + 1] / tile
                for i in range(n):
                    j = (i + 1) % n
                    u0, u1 = cum[i] / tile, cum[i + 1] / tile
                    acc.face((rows[k][i], rows[k][j], rows[k + 1][j], rows[k + 1][i]), wall_role, band,
                             [(u0, v0), (u1, v0), (u1, v1), (u0, v1)])
        for i in range(n if side_cols else 0):
            if i in omit:
                continue
            j = (i + 1) % n
            A, B = col_zs[i], col_zs[j]
            u0, u1 = cum[i] / tile, cum[i + 1] / tile
            ia = ib = 0
            while ia < len(A) - 1 or ib < len(B) - 1:
                can_a, can_b = ia < len(A) - 1, ib < len(B) - 1
                if can_a and can_b and abs(A[ia + 1] - B[ib + 1]) <= eps:
                    ids = (wv(i, A[ia]), wv(j, B[ib]), wv(j, B[ib + 1]), wv(i, A[ia + 1]))
                    zz = (A[ia], B[ib], B[ib + 1], A[ia + 1])
                    us = (u0, u1, u1, u0)
                    ia += 1
                    ib += 1
                elif can_a and (not can_b or A[ia + 1] < B[ib + 1]):
                    ids = (wv(i, A[ia]), wv(j, B[ib]), wv(i, A[ia + 1]))
                    zz = (A[ia], B[ib], A[ia + 1])
                    us = (u0, u1, u0)
                    ia += 1
                else:
                    ids = (wv(i, A[ia]), wv(j, B[ib]), wv(j, B[ib + 1]))
                    zz = (A[ia], B[ib], B[ib + 1])
                    us = (u0, u1, u1)
                    ib += 1
                acc.face(ids, wall_role, band_of(min(zz), max(zz)),
                         [(u, z / tile) for u, z in zip(us, zz)])
        if r.kind == 'HOLE':
            ports.setdefault('hole_' + r.name, [wv(i, z_lo) for i in range(n)])
        if r.kind == 'WATER':
            wz = r.z if z_lo <= r.z <= z_hi else z_hi
            ports.setdefault('waterline_' + r.name, [wv(i, wz) for i in range(n)])

    # ---- stairs ---------------------------------------------------------------------------
    for s in stair_sets:
        rows, steps, rise, z_lo = s['rows'], s['steps'], s['rise'], s['z_lo']
        W = s['marker'].across

        def sv(i, z, c):
            p = rows[i][c]
            return acc.v(p[0], p[1], z, 0.85 + 0.3 * (z - z_lo) / (steps * rise))

        def levels_between(a, b):
            # Flights can have different step heights. Share the wall's union of
            # elevations all the way through cheeks and risers, so an extra wall
            # row cannot terminate halfway along an unsplit stair edge.
            eps = 1e-6 * tile
            return [a] + [z for z in edge_levels[s['region']] if a + eps < z < b - eps] + [b]

        for i in range(steps):
            bottom, top = z_lo + i * rise, z_lo + (i + 1) * rise
            riser_levels = levels_between(bottom, top)
            for za, zb in zip(riser_levels, riser_levels[1:]):
                for c in range(W):
                    acc.face((sv(i, za, c), sv(i, za, c + 1), sv(i, zb, c + 1), sv(i, zb, c)), 'paving')
            for c in range(W):
                acc.face((sv(i, top, c), sv(i, top, c + 1), sv(i + 1, top, c + 1), sv(i + 1, top, c)), 'paving')
        for c in (0, W):
            for i in range(steps):
                cheek_levels = levels_between(z_lo, z_lo + (i + 1) * rise)
                for za, zb in zip(cheek_levels, cheek_levels[1:]):
                    acc.face((sv(i, za, c), sv(i + 1, za, c), sv(i + 1, zb, c), sv(i, zb, c)), 'rock',
                             BANDS.index('face'))

    # ---- water surfaces (separate object) -------------------------------------------------
    wverts, wfaces = [], []
    for r in regions:
        if r.kind != 'WATER':
            continue
        info = edge_info(r)
        crest, foot = info['crest'], info['foot']
        dh = info['z_hi'] - info['z_lo']
        t = (r.z - info['z_lo']) / dh if dh > 0 else 1.0
        line = [(f[0] + (c[0] - f[0]) * t, f[1] + (c[1] - f[1]) * t) for c, f in zip(crest, foot)]
        islands = []
        for c in r.children:
            ci = edge_info(c)
            if c.kind == 'LAND' and ci['z_hi'] > r.z + 1e-9:
                d2 = ci['z_hi'] - ci['z_lo']
                tt = (r.z - ci['z_lo']) / d2 if d2 > 0 else 0.0
                islands.append([(f[0] + (cc[0] - f[0]) * tt, f[1] + (cc[1] - f[1]) * tt)
                                for cc, f in zip(ci['crest'], ci['foot'])])
        pts, faces, _ = fill_domain(make_ccw(line), islands, spacing, tile=tile)
        base = len(wverts)
        wverts.extend((p[0], p[1], r.z) for p in pts)
        used = set(i for f in faces for i in f)
        wfaces.extend(tuple(base + i for i in f) for f in faces)
        stats.setdefault('water', 0)
        stats['water'] += 1
        del used

    # drop unused verts
    used = sorted(set(i for f in acc.faces for i in f))
    remap = {old: new for new, old in enumerate(used)}
    verts = [acc.verts[i] for i in used]
    faces = [tuple(remap[i] for i in f) for f in acc.faces]
    light = [acc.light[i] for i in used]
    stats['banded'] = sum(1 for b in acc.bands if b)
    ports = {k: [remap[i] for i in v if i in remap] for k, v in ports.items()}
    if wverts:
        wused = sorted(set(i for f in wfaces for i in f))
        wmap = {old: new for new, old in enumerate(wused)}
        wverts = [wverts[i] for i in wused]
        wfaces = [tuple(wmap[i] for i in f) for f in wfaces]
    return BuildResult(verts, faces, list(acc.roles), light, wverts, wfaces, ports, warnings, stats,
                       list(acc.bands), list(acc.uvs))


def fit_bank_corners(res, tile, quantum=0.):
    """Replace an almost flat triangle beside a bank quad by a shared five-corner patch.

    The tip of the triangle becomes a vertex of the bank edge. Three broad triangles
    cover the patch, keeping every boundary edge, vertex, port and water position.
    Test the actual snapped positions too. A lattice step can change which side of
    the chord a nearly collinear point lands on.
    """
    indices = [i for i, f in enumerate(res.faces) if len(f) == 3 and not res.bands[i]
               and res.roles[i] == 'grass' and not res.uvs[i]]
    if not indices:
        return 0
    xyz = np.asarray(res.verts, dtype=np.float64)
    final = np.round(xyz / quantum) * quantum if quantum else xyz
    tris = np.asarray([res.faces[i] for i in indices])
    limit = .02 * tile
    candidates = {}
    for j in range(3):
        a, tip, b = (final[tris[:, (j+k) % 3]] for k in range(3))
        d = b - a
        length = np.maximum(np.linalg.norm(d, axis=1), tile * 1e-10)
        along = np.einsum('ij,ij->i', tip - a, d) / length
        height = np.linalg.norm(np.cross(tip-a, d), axis=1) / length
        for k in np.flatnonzero((height <= limit) & (along > limit) & (length-along > limit)):
            ids = res.faces[indices[k]]
            edge = tuple(sorted((ids[j], ids[(j+2) % 3])))
            candidates[edge] = (indices[k], ids[(j+1) % 3])
    if not candidates:
        return 0
    # Only work on an interior edge with exactly two incident faces. Keep
    # any stairs, notches and pieces with unrelated surface roles untouched.
    adjacent = {pair: [] for pair in candidates}
    links = set()
    tips = {v for _, v in candidates.values()}
    for fi, f in enumerate(res.faces):
        for a, b in zip(f, f[1:] + f[:1]):
            pair = (min(a, b), max(a, b))
            if pair in adjacent:
                adjacent[pair].append((fi, a, b))
            if a in tips or b in tips:
                links.add(pair)
    used = set()
    for pair, (ti, tip) in candidates.items():
        if len(adjacent[pair]) != 2 or ti in used:
            continue
        qi, a, b = next(row for row in adjacent[pair] if row[0] != ti)
        f = res.faces[qi]
        if qi in used or len(f) != 4 or res.roles[qi] not in {'grass', 'paving'} or tip in f:
            continue
        j = f.index(a)
        c, d = f[(j+2) % 4], f[(j+3) % 4]
        if any(tuple(sorted((tip, v))) in links for v in (c, d)):
            continue
        patch = [(a, tip, d), (tip, c, d), (tip, b, c)]

        def suitable(pos):
            normal = np.cross(pos[b]-pos[a], pos[d]-pos[a])
            for p, q, r in patch:
                u, v = pos[q]-pos[p], pos[r]-pos[p]
                cross = np.cross(u, v)
                span = max(np.linalg.norm(side) for side in (u, v, v-u))
                if np.dot(cross, normal) <= 0 or np.linalg.norm(cross) <= limit * span:
                    return False
            return True

        if not suitable(final) or (quantum and not suitable(xyz)):
            continue
        uv = res.uvs[qi]
        if uv:
            by_vert = dict(zip(f, uv))
            direction = final[b] - final[a]
            t = float(np.dot(final[tip]-final[a], direction) / np.dot(direction, direction))
            by_vert[tip] = tuple(x + (y-x)*t for x, y in zip(by_vert[a], by_vert[b]))
        for k, face in zip((ti, qi, len(res.faces)), patch):
            coords = [by_vert[v] for v in face] if uv else None
            for seq, value in ((res.faces, face), (res.roles, res.roles[qi]),
                               (res.bands, res.bands[qi]), (res.uvs, coords)):
                if k == len(seq):
                    seq.append(value)
                else:
                    seq[k] = value
        used.update((ti, qi))
        links.update(tuple(sorted((tip, v))) for v in (c, d))
    res.stats['banded'] = sum(bool(b) for b in res.bands)
    return len(used) // 2


def _passes_far_side(crest, foot):
    """True when an offset foot has been pushed through to another part of the wall: some foot
    point is much closer to a distant stretch of the crest than to its own. (A tidy offset
    that went too far can stay uncrossed, e.g. a small circle offset past its centre.)"""
    n = len(crest)
    segs = loop_segments(crest)
    for i, f in enumerate(foot):
        own = math.hypot(f[0] - crest[i][0], f[1] - crest[i][1])
        if own <= 1e-9:
            continue
        for j, (a, b) in enumerate(segs):
            k = min((j - i) % n, (i - j) % n, (j + 1 - i) % n, (i - j - 1) % n)
            if k <= 2:
                continue            # neighbouring segments: sharp corners legitimately come close
            if dist_point_seg(f, a, b) < 0.5 * own:
                return True
    return False


def _find_run(loop, run):
    """Index where `run` (points copied from a loop) appears consecutively in `loop`, else None."""
    n = len(loop)
    for i in range(n):
        if loop[i] == run[0] and all(loop[(i + k) % n] == run[k] for k in range(len(run))):
            return i
    return None


def _share_chord(a, b, tile):
    """True when two loops only touch along shared points (a stair footprint against its terrace)."""
    key = lambda p: (round(p[0] / (1e-6 * tile)), round(p[1] / (1e-6 * tile)))
    return len({key(p) for p in a} & {key(p) for p in b}) >= 2


def _nearest_seg(loop, p):
    best = None
    for a, b in loop_segments(loop):
        d = dist_point_seg(p, a, b)
        if best is None or d < best[0]:
            best = (d, a, b)
    return best[1], best[2]


def orient_up(bm):
    """Make winding consistent across the connected surface, with walkable faces up."""
    refresh_bmesh(bm)
    if not bm.faces:
        return
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    refresh_bmesh(bm)
    for island in _islands(bm):
        up = sum(f.normal.z * f.calc_area() for f in island)
        if up < 0:
            bmesh.ops.reverse_faces(bm, faces=island)
            refresh_bmesh(bm)
    refresh_bmesh(bm)


def _islands(bm):
    seen, out = set(), []
    for f in bm.faces:
        if f in seen:
            continue
        stack, isl = [f], []
        seen.add(f)
        while stack:
            g = stack.pop()
            isl.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h not in seen:
                        seen.add(h)
                        stack.append(h)
        out.append(isl)
    return out


# ---------------------------------------------------------------------------
# Footprints for cutters
# ---------------------------------------------------------------------------

def footprint_loops(points_xy, faces, tile, enclosed=None):
    """Outline loops of the union of faces projected to XY (outer boundaries only). `enclosed`, a list: the inner
    boundaries left out are added to it (a ring of walls closes round the ground inside it)."""
    tris = []
    for f in faces:
        P = [points_xy[i] for i in f]
        a = signed_area(P)
        if abs(a) < 1e-6 * tile * tile:
            continue
        tris.append(list(f) if a > 0 else list(reversed(f)))
    if not tris:
        return []
    out = delaunay_2d_cdt([Vector(p) for p in points_xy], [], tris, 5, 1e-6 * tile, enclosed is not None)
    v, fs = out[0], out[2]
    if enclosed is not None:
        # ground no face covers that the outline closes round (inside a ring of walls): the triangulation keeps it
        # as a face of its own, made from no face of the object's, or leaves it out (an inner boundary, below)
        enclosed.extend([(v[i].x, v[i].y) for i in f] for f, made_from in zip(fs, out[5]) if not made_from)
    count = {}
    for f in fs:
        for k in range(len(f)):
            a, b = f[k], f[(k + 1) % len(f)]
            key = (min(a, b), max(a, b))
            count[key] = count.get(key, 0) + 1
    bnd = [k for k, c in count.items() if c == 1]
    adj = {}
    for a, b in bnd:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    loops, seen = [], set()
    for s in list(adj):
        if s in seen:
            continue
        loop, prev, cur = [s], None, s
        seen.add(s)
        ok = True
        while True:
            nxt = [x for x in adj[cur] if x != prev]
            if len(adj[cur]) != 2:
                ok = False
                break
            nx = nxt[0]
            if nx == s:
                break
            if nx in seen:
                ok = False
                break
            loop.append(nx)
            seen.add(nx)
            prev, cur = cur, nx
        if ok and len(loop) >= 3:
            loops.append([(v[i].x, v[i].y) for i in loop])
    # outer boundaries only: drop loops contained in another loop
    loops.sort(key=lambda L: -abs(signed_area(L)))
    outers = []
    for L in loops:
        if not any(point_in_poly(L[0], O) for O in outers):
            outers.append(make_ccw(L))
        elif enclosed is not None:
            enclosed.append(L)
    return outers
