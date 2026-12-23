# SPDX-License-Identifier: GPL-3.0-or-later
"""Edit Mode builders that grow shapes out of the mesh being edited.

* Roof / Hill / Peak    - a roof (cone, dome, gable, hip; with an eave) on the selected faces (a tower top, a hut),
                          or a grass hill or a rock peak out of the selected ground faces. Add Roof and
                          Grow Hill / Peak are kept as ids for scripts: each builds what it always did.
* Mountain Face from Edges - Wall from Edges in tiers: a rising (or dropping) face of rock with a grass
                          ledge between tiers, like Make from Curve > Mountain Face but joined to the mesh.

They work like the builders (edit_common): the selected outline stays where it is and the new
faces share its vertices, with surface roles, Tint and tile UVs; one undo step; F9 adjusts.
"""
import math
from random import Random

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector

from . import edit_common as E
from . import edit_edges

UP = E.UP


# ---------------------------------------------------------------------------
# Rings from an outline up to a point
# ---------------------------------------------------------------------------

def one_outline(bm):
    """(selected faces, their outline as an ordered vertex ring). Refuses anything else."""
    faces = E.selected_faces(bm)
    if not faces:
        raise E.Refuse('Select faces first (Face Select, 3)')
    loops = E.region_boundary_loops(faces)
    if len(loops) != 1:
        raise E.Refuse('Select one patch of faces with a single outline: no holes, one piece '
                       f'(this selection has {E.plural(len(loops), "outline")})')
    ring = loops[0][0]
    if len(ring) < 3:
        raise E.Refuse('The outline needs at least three corners')
    return faces, ring


def clear_region(bm, faces, ring):
    """Delete the selected faces and whatever they leave loose inside the outline; the outline stays."""
    keep = set(ring)
    inner_edges = {e for f in faces for e in f.edges}
    inner_verts = {v for f in faces for v in f.verts} - keep
    bmesh.ops.delete(bm, geom=list(faces), context='FACES_ONLY')
    E.remove_loose(bm, inner_edges, inner_verts,
                   keep_edge=lambda e: e.verts[0] in keep and e.verts[1] in keep and _on_ring(e, ring))


def _on_ring(e, ring):
    n = len(ring)
    pos = {v: i for i, v in enumerate(ring)}
    a, b = pos[e.verts[0]], pos[e.verts[1]]
    return (a - b) % n in (1, n - 1)


PROFILES = {
    # name: (plan factor from the outline to the centre, rise fraction), f runs 0 (outline) .. 1 (top)
    'CONE': lambda f: (1.0 - f, f),
    'DOME': lambda f: (math.cos(f * math.pi / 2), math.sin(f * math.pi / 2)),
    'HILL': lambda f: (1.0 - f, f * f * (3.0 - 2.0 * f)),
    'PEAK': lambda f: (1.0 - f, f ** 1.3),
    'FLARE': lambda f: (1.0 - f, f * f),
}

RIDGE_MERGE = 0.1          # tiles: ridge points closer than this are one point (a gap under it is a T-junction risk)


def _hull(points):
    """The convex hull of 2D points, counter-clockwise (the monotone chain algorithm)."""
    pts = sorted(set((round(p.x, 9), round(p.y, 9)) for p in points))
    if len(pts) < 3:
        return [Vector(p) for p in pts]

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return [Vector(p) for p in lower[:-1] + upper[:-1]]


def ridge_frame(points, ridge):
    """(centre, along, half length, half width) of the rectangle round the outline in plan that a gable or hip ridge
    runs along. LONG and SHORT take the smallest rectangle round it (any turn; a turned tower top works) and run the
    ridge along its long or short side; X and Y take the rectangle square to the world's axes."""
    pts = [p.to_2d() for p in points]
    if ridge in ('X', 'Y'):
        dirs = [Vector((1.0, 0.0))]
    else:
        hull = _hull(pts)
        dirs = []
        for a, b in zip(hull, hull[1:] + hull[:1]):
            d = b - a
            if d.length > 1e-9:
                dirs.append(d.normalized())
        dirs = dirs or [Vector((1.0, 0.0))]
    # Ties (a square, a shape with two equal rectangles round it) go to the side nearest the world's X axis, so the
    # ridge does not depend on the order of the outline's vertices (a mirrored object winds them the other way)
    size = max(max(p.x for p in pts) - min(p.x for p in pts), max(p.y for p in pts) - min(p.y for p in pts), 1e-9)
    tie = 1e-5 * size

    def nearer_x(a, b):
        return abs(a.x) > abs(b.x) + 1e-6
    best = None
    for u in dirs:
        if abs(u.x) < abs(u.y):
            u = Vector((u.y, -u.x)) if u.y > 0 else Vector((-u.y, u.x))     # the side square to it, nearer X
        u = u if u.x > 0 or (abs(u.x) < 1e-9 and u.y > 0) else -u
        v = Vector((-u.y, u.x))
        xs = [p.dot(u) for p in pts]
        ys = [p.dot(v) for p in pts]
        area = (max(xs) - min(xs)) * (max(ys) - min(ys))
        if best is None or area < best[0] - tie * size or (area < best[0] + tie * size and nearer_x(u, best[1])):
            best = (area, u, v, xs, ys)
    _area, u, v, xs, ys = best
    lx, ly = (max(xs) - min(xs)) / 2, (max(ys) - min(ys)) / 2
    centre = u * ((max(xs) + min(xs)) / 2) + v * ((max(ys) + min(ys)) / 2)
    if ridge == 'Y' or (ridge == 'LONG' and ly > lx + tie) or (ridge == 'SHORT' and lx > ly + tie):
        u, lx, ly = v, ly, lx
    return centre, u, lx, ly


def ridge_targets(points, ridge, hip, tile):
    """Where each outline point's column ends on a gable's or a hip's ridge: (one index per point into the ridge
    points, the ridge points in plan, in order along it). A gable's ridge runs the rectangle's full length, so its
    ends stand straight up over the short sides; a hip's stops half the width short of each end (a square hip is a
    pyramid). `hip` is one switch for both ends or (low end, high end) along the ridge (a gable with a hip end).
    Points closer than RIDGE_MERGE along the ridge share one ridge point; the ends stay at the ends."""
    centre, u, half_len, half_wid = ridge_frame(points, ridge)
    lo_hip, hi_hip = hip if isinstance(hip, tuple) else (hip, hip)
    lo = -(max(0.0, half_len - half_wid) if lo_hip else half_len)
    hi = max(0.0, half_len - half_wid) if hi_hip else half_len
    xs = [max(lo, min(hi, (p.to_2d() - centre).dot(u))) for p in points]
    order = sorted(set(xs))
    groups = []
    for x in order:
        if groups and x - groups[-1][-1] < RIDGE_MERGE * tile:
            groups[-1].append(x)
        else:
            groups.append([x])
    spots, at = [], {}
    for g in groups:
        if any(abs(x - lo) < 1e-9 for x in g):
            s = lo
        elif any(abs(x - hi) < 1e-9 for x in g):
            s = hi
        else:
            s = sum(g) / len(g)
        for x in g:
            at[x] = len(spots)
        c = centre + u * s
        spots.append(Vector((c.x, c.y, 0.0)))
    return [at[x] for x in xs], spots


def turns_back(which):
    """True when the columns' ridge points do not run one way along each side of the outline (up the ridge on one
    side, back down on the other): a concave outline (an L, a T, a U, a plus) whose far arm would fold under the
    ridge or meet it from behind."""
    steps = [b - a for a, b in zip(which, which[1:] + which[:1]) if b != a]
    turns = sum((a > 0) != (b > 0) for a, b in zip(steps, steps[1:] + steps[:1]))
    return turns > 2


def ridge_outside(spots, points, tile):
    """True when a ridge point lies outside the outline in plan (further than 0.01 tile): the bounding rectangle's
    middle line crosses a notch (an L, a T, a U), and the slopes to it would fold out over the notch."""
    poly = [p.to_2d() for p in points]
    n = len(poly)
    for s in spots:
        q = s.to_2d()
        inside, near = False, False
        for k in range(n):
            a, b = poly[k], poly[(k + 1) % n]
            if (a.y > q.y) != (b.y > q.y) and q.x < a.x + (q.y - a.y) * (b.x - a.x) / (b.y - a.y):
                inside = not inside
            ab = b - a
            f = max(0.0, min(1.0, (q - a).dot(ab) / ab.length_squared)) if ab.length_squared > 1e-18 else 0.0
            near = near or (a + ab * f - q).length < 0.01 * tile
        if not inside and not near:
            return True
    return False


def folds_under(points, ridge, hip, tile):
    """(a ridge with these ends folds on this outline, why): its columns turn back along it, or it runs outside."""
    which, spots = ridge_targets(points, ridge, hip, tile)
    if turns_back(which):
        return True, 'this outline turns back under'
    # every slope runs inward: each outline edge's two columns end on its inner side (a slope whose top lies behind
    # its own foot faces down)
    poly = [p.to_2d() for p in points]
    n = len(poly)
    sign = 1.0 if sum(poly[k - 1].x * poly[k].y - poly[k].x * poly[k - 1].y for k in range(n)) >= 0 else -1.0
    for k in range(n):
        a, b = poly[k], poly[(k + 1) % n]
        edge = b - a
        if edge.length < 1e-9:
            continue
        for w in (which[k], which[(k + 1) % n]):
            if edge.cross(spots[w].to_2d() - a) * sign < -0.01 * tile * edge.length:
                return True, 'this outline turns back under'
    if ridge_outside(spots, points, tile):
        return True, 'part of the ridge would lie outside this outline, under'
    return False, ''


def start_points(ob, ring, overhang, drop):
    """The rings' starting outline in world space: the outline, or the eave round it (rings_to_apex's own sums)."""
    M = ob.matrix_world
    P = [M @ v.co for v in ring]
    if overhang <= 0:
        return P
    centre = sum(P, Vector()) / len(P)
    right = E.mitre_normals(P, True)
    sign = 1 if sum(r.dot(E.flat(p - centre)) for r, p in zip(right, P)) >= 0 else -1
    return [p + right[i] * (sign * overhang) - UP * drop for i, p in enumerate(P)]


def walls_at_ends(ob, faces, ring, start, ridge, tile):
    """(low end, high end) of a gable's ridge: True where an upright face outside the selection rises above the
    outline at that end (a room's wall), on which a gable's straight end would stand."""
    M = ob.matrix_world
    nm = E.normal_matrix(M)
    centre, u, _l, _w = ridge_frame(start, ridge)
    xs = [((M @ v.co).to_2d() - centre).dot(u) for v in ring]
    lo, hi, tol = min(xs), max(xs), 0.05 * tile
    inside = set(faces)
    out = [False, False]
    n = len(ring)
    for i in range(n):
        j = (i + 1) % n
        for side, at_end in ((0, xs[i] < lo + tol and xs[j] < lo + tol), (1, xs[i] > hi - tol and xs[j] > hi - tol)):
            if not at_end or out[side]:
                continue
            e = E.edge_between(ring[i], ring[j])
            if e is None:
                continue
            z = max((M @ v.co).z for v in e.verts)
            out[side] = any(abs((nm @ f.normal).normalized().z) < 0.3 and (M @ f.calc_center_median()).z > z + 0.01 * tile
                            for f in e.link_faces if f not in inside)
    return tuple(out)


WARP = 0.01                # tiles: a ridge quad whose fourth corner is further than this off the plane is split


def _split_warped(quad, M, tile):
    """None for a quad flat enough to keep; else its two triangles, split along the diagonal that leaves the larger
    smallest angle (a gable or a hip on a triangle, a pentagon or a round plaza warps the quads to its ridge)."""
    if len(set(quad)) < 4:
        return None
    pts = [M @ v.co for v in quad]
    nrm = (pts[2] - pts[0]).cross(pts[1] - pts[0]) + (pts[3] - pts[0]).cross(pts[2] - pts[0])
    if nrm.length < 1e-12:
        return None
    nrm.normalize()
    if max(abs((q - pts[0]).dot(nrm)) for q in pts) * 2 <= WARP * tile:
        return None

    def least(tri):
        a = []
        for k in range(3):
            x, y = pts[tri[k - 1]] - pts[tri[k]], pts[tri[(k + 1) % 3]] - pts[tri[k]]
            a.append(x.angle(y, 0.0) if x.length > 1e-12 and y.length > 1e-12 else 0.0)
        return min(a)
    splits = (((0, 1, 2), (0, 2, 3)), ((0, 1, 3), (1, 2, 3)))
    return max(splits, key=lambda sp: min(least(t) for t in sp))


def _faces(paint, quad, role, light, uvs, band, M, split):
    """paint.face, or with `split` the two triangles of a warped quad. Returns the faces made."""
    tris = _split_warped(quad, M, paint.tile) if split else None
    if tris is None:
        f = paint.face(quad, role, None, light, uvs, band)
        return [f] if f is not None else []
    made = []
    for tri in tris:
        f = paint.face([quad[k] for k in tri], role, None, light, [uvs[k] for k in tri], band)
        if f is not None:
            made.append(f)
    return made


def rings_to_apex(paint, ob, ring, height, bands, profile, roles, overhang=0.0, drop=0.0, lights=None, ridge=None,
                  flat=0.0):
    """Rings from `ring` (kept) to the top. roles = (eave underside, slope, top fan). The top is one point over the
    middle, or with `ridge` = (LONG / SHORT / X / Y, hip) a gable's or a hip's ridge. `flat` (0 to 1): the last ring
    stays that share of the way out and the top is a flat fan inside it (0: pointed, as before).
    Returns {'faces', 'apex', 'tops', 'rings'}: `tops` is the top vertex each column ends at."""
    bm = paint.bm
    M = ob.matrix_world
    inv = M.inverted_safe()
    P = [M @ v.co for v in ring]
    n = len(P)
    centre = sum(P, Vector()) / n
    plan_c = Vector((centre.x, centre.y, 0.0))
    shape = PROFILES[profile]
    under_role, slope_role, top_role = roles
    light_under, light_slope = lights or (0.65, 1.0)
    made = []
    eaves = set()

    # Every face below is wound in the ring's order, so they agree with one another and with the faces
    # round the outline. Their facing is settled once at the end by the slope's overall tilt. (Turning
    # each face away from the plan centre on its own would turn slope faces on the inside corner of an
    # L-shaped or other concave outline inside out.)
    rows = [list(ring)]
    start = list(P)
    if overhang > 0:
        right = E.mitre_normals(P, True)
        sign = 1 if sum(r.dot(E.flat(p - centre)) for r, p in zip(right, P)) >= 0 else -1
        eave_pts = [p + right[i] * (sign * overhang) - UP * drop for i, p in enumerate(P)]
        eave = [bm.verts.new(inv @ q) for q in eave_pts]
        rows.append(eave)
        start = eave_pts
        for i in range(n):
            j = (i + 1) % n
            quad = [ring[i], ring[j], eave[j], eave[i]]
            pts = [M @ v.co for v in quad]
            f = paint.face(quad, under_role, None, light_under, paint.flat_uvs(pts), 'face')
            if f is not None:
                eaves.add(f)
                made.append(f)
    top_z = sum(q.z for q in start) / n + height
    # each column's end in plan: the middle, or its point on the ridge
    if ridge is None:
        which, spots = [0] * n, [plan_c]
    else:
        which, spots = ridge_targets(start, ridge[0], ridge[1], paint.tile)
    ends = [spots[w] for w in which]
    steps = [(k / (bands + 1), False) for k in range(1, bands + 1)]
    if flat > 0:
        steps.append((1.0, True))              # the flat top's ring, at the top's height
    for f_, last in steps:
        a, b = shape(f_)
        if flat > 0:
            a = 0.0 if last else a
            a = flat + (1.0 - flat) * a
            b = 1.0 if last else b
        pts = []
        for q, T in zip(start, ends):
            plan = T + (Vector((q.x, q.y, 0.0)) - T) * a
            pts.append(Vector((plan.x, plan.y, q.z + (top_z - q.z) * b)))
        rows.append([bm.verts.new(inv @ p) for p in pts])
    tops = [bm.verts.new(inv @ Vector((s.x, s.y, top_z))) for s in spots]
    apex = tops[0]
    apex_world = M @ apex.co if ridge is not None else Vector((centre.x, centre.y, top_z))
    first = 1 if overhang > 0 else 0
    slope_rows = rows[first:]
    tile = paint.tile
    # slant distance for v, ring arc for u (tiles), so tiles taper towards the top as on tower roofs
    slant = [0.0]
    for r0, r1 in zip(slope_rows, slope_rows[1:]):
        slant.append(slant[-1] + sum(((M @ a.co) - (M @ b.co)).length for a, b in zip(r0, r1)) / n)
    for r, (lo, hi) in enumerate(zip(slope_rows, slope_rows[1:])):
        arc_lo = E.cumulative([M @ v.co for v in lo + [lo[0]]])
        arc_hi = E.cumulative([M @ v.co for v in hi + [hi[0]]])
        for i in range(n):
            j = (i + 1) % n
            quad = [lo[i], lo[j], hi[j], hi[i]]
            uvs = [(arc_lo[i] / tile, slant[r] / tile), (arc_lo[i + 1] / tile, slant[r] / tile),
                   (arc_hi[i + 1] / tile, slant[r + 1] / tile), (arc_hi[i] / tile, slant[r + 1] / tile)]
            if ridge is not None:
                made += _faces(paint, quad, slope_role, light_slope, uvs, 'surface', M, True)
                continue
            f = paint.face(quad, slope_role, None, light_slope, uvs, 'surface')
            if f is not None:
                made.append(f)
    last = slope_rows[-1]
    arc = E.cumulative([M @ v.co for v in last + [last[0]]])
    if ridge is None:
        top_v = slant[-1] + sum(((M @ v.co) - apex_world).length for v in last) / n
    else:
        top_v = slant[-1] + sum(((M @ v.co) - (M @ tops[w].co)).length for v, w in zip(last, which)) / n
    for i in range(n):
        j = (i + 1) % n
        wi, wj = which[i], which[j]
        if wi == wj:
            uvs = [(arc[i] / tile, slant[-1] / tile), (arc[i + 1] / tile, slant[-1] / tile),
                   ((arc[i] + arc[i + 1]) / 2 / tile, top_v / tile)]
            f = paint.face([last[i], last[j], tops[wi]], top_role, None, light_slope, uvs, 'surface')
            if f is not None:
                made.append(f)
            continue
        # the edge's two columns end at different ridge points: a quad up to the ridge, and a triangle for each
        # ridge point it passes on the way (a ridge point from the far side of the roof)
        walk = list(range(wi, wj, 1 if wj > wi else -1)) + [wj]
        u_at = [(arc[i] + (arc[i + 1] - arc[i]) * m / (len(walk) - 1)) / tile for m in range(len(walk))]
        quad = [last[i], last[j], tops[walk[-1]], tops[walk[-2]]]
        uvs = [(arc[i] / tile, slant[-1] / tile), (arc[i + 1] / tile, slant[-1] / tile),
               (u_at[-1], top_v / tile), (u_at[-2], top_v / tile)]
        made += _faces(paint, quad, top_role, light_slope, uvs, 'surface', M, True)
        for m in range(len(walk) - 2):
            tri = [last[i], tops[walk[m + 1]], tops[walk[m]]]
            uvs = [(arc[i] / tile, slant[-1] / tile), (u_at[m + 1], top_v / tile), (u_at[m], top_v / tile)]
            f = paint.face(tri, top_role, None, light_slope, uvs, 'surface')
            if f is not None:
                made.append(f)
    nm = E.normal_matrix(M)
    tilt = 0.0
    for f in made:
        if f in eaves:
            continue
        f.normal_update()
        tilt += (nm @ f.normal).z * f.calc_area()
    if tilt < 0:
        for f in made:
            f.normal_flip()
    return {'faces': made, 'apex': apex, 'tops': [tops[w] for w in which], 'rings': rows}


RING_WAVE_SPACING = 2.0    # tiles round a ring between two of its seeded crests
RING_WAVE_SHARE = 0.5      # at Wave 1 a ring waves at most this share of the way to the ring beside it


def _reshape_rings(ob, res, first, wave, seed, share, tile):
    """Reshape Rings: wave each ring between the outline (or the eave) and the top point in and out across the plan,
    seeded, each staying at its own height, so a hill's or a roof's rings stop being its outline scaled down about the
    middle (Steps from Faces' Reshape Fronts is the model).
    `first` is the index in res['rings'] of the first ring that may
    move: the rows before it (the outline, an eave) and the top point stay, so the faces round the outline keep their
    shape. A ring vertex moves along its own column, toward or away from the middle, by up to `wave` x RING_WAVE_SHARE
    of the way to the ring beside it on that side, at most 0.4 of its shortest edge, and less or not at all where a
    face round it would fold or go thin in plan (E.nudge_unfolded). `share` scales every move (a held build halves
    it). No face is added or removed. Returns how many vertices moved."""
    M = ob.matrix_world
    inv = M.to_3x3().inverted_safe()
    rows = res['rings']
    apex = res['apex']
    if share <= 0 or wave <= 0 or first >= len(rows) or not apex.is_valid:
        return 0
    # each column's top: the one point, or its point on a gable's or a hip's ridge
    tops = res.get('tops') or [apex] * len(rows[0])
    moved = 0
    for r in range(first, len(rows)):
        ring = rows[r]
        if not all(v.is_valid for v in ring + rows[r - 1]):
            continue                                    # a ring the build has since taken a vertex from stays whole
        pts = [(M @ v.co).to_2d() for v in ring]
        arc = E.cumulative(pts + [pts[0]])
        if arc[-1] <= 1e-9:
            continue
        rng = Random(f'reshape rings {seed} {r}')
        crests = [rng.uniform(-1.0, 1.0) for _ in range(max(3, round(arc[-1] / (RING_WAVE_SPACING * tile))))]
        for i, v in enumerate(ring):
            p = (M @ v.co).to_2d()
            if not tops[i].is_valid:
                continue
            out = p - (M @ tops[i].co).to_2d()
            if out.length < 1e-6 * tile:
                continue
            out.normalize()
            # the wave round the ring, eased between its crests
            x = arc[i] / arc[-1] * len(crests)
            j, f = int(x) % len(crests), x - math.floor(x)
            f = (1.0 - math.cos(math.pi * f)) / 2.0
            w = crests[j] * (1.0 - f) + crests[(j + 1) % len(crests)] * f
            # how far it may go: a share of the way to the ring outside it (out) or inside it, or the top (in)
            beside = rows[r - 1][i] if w > 0 else (rows[r + 1][i] if r + 1 < len(rows) else tops[i])
            if not beside.is_valid:
                continue
            gap = abs((p - (M @ beside.co).to_2d()).dot(out))
            reach = 0.4 * min(((M @ e.verts[0].co) - (M @ e.verts[1].co)).length for e in v.link_edges)
            push = max(-reach, min(reach, w * wave * RING_WAVE_SHARE * gap)) * share
            if abs(push) < 1e-4 * tile:
                continue
            if E.nudge_unfolded(v, Vector((out.x * push, out.y * push, 0.0)), list(v.link_faces), M, inv):
                moved += 1
    return moved


RESHAPE_RINGS = BoolProperty(
    name='Reshape Rings', default=False,
    description='Wave each ring of faces between the outline and the top in and out (seeded), each at its own '
                'height, so the rings stop being the outline scaled down about the middle. Each vertex moves at most '
                '0.4 of an edge, less where a face would fold; the outline and the top point stay')
RING_WAVE = FloatProperty(
    name='Wave', subtype='FACTOR', default=0.5, min=0.0, max=1.0,
    description='Reshape Rings: how far each ring waves in and out, up to half the way to the ring beside it')
RING_SEED = IntProperty(name='Seed', default=0, min=0, max=2**31 - 1,
                        description='Reshape Rings: repeat the same waves with the same selection and settings')


def _draw_rings(op, layout):
    """The redo panel: the builder's own settings, then Reshape Rings with its Wave and Seed (greyed while off)."""
    for name in op.SETTINGS:
        layout.prop(op, name)
    layout.prop(op, 'reshape_rings')
    row = layout.row(align=True)
    row.enabled = op.reshape_rings
    row.prop(op, 'ring_wave')
    row.prop(op, 'seed')


def _bump_rings(ob, res, first, bumps, seed, share, tile, flat):
    """Wobble's Bumps: raise or lower each ring vertex (seeded, eased round the ring like the wave) by up to
    `bumps` x 0.4 of the height between its ring and the nearer of the rings above and below it in its column, so the
    rings stop being level and the slope is uneven, as rock is. Plan positions stay, so no face turns over in plan.
    The outline, an eave, a flat top's ring and the top stay. `share` scales every move (a held build halves it).
    Returns how many vertices moved."""
    M = ob.matrix_world
    inv = M.to_3x3().inverted_safe()
    rows = res['rings']
    tops = res.get('tops') or [res['apex']] * len(rows[0])
    stop = len(rows) - 1 if flat > 0 else len(rows)
    if share <= 0 or bumps <= 0:
        return 0
    moved = 0
    for r in range(first, stop):
        ring = rows[r]
        if not all(v.is_valid for v in ring + rows[r - 1]):
            continue
        pts = [(M @ v.co).to_2d() for v in ring]
        arc = E.cumulative(pts + [pts[0]])
        if arc[-1] <= 1e-9:
            continue
        rng = Random(f'bump rings {seed} {r}')
        crests = [rng.uniform(-1.0, 1.0) for _ in range(max(3, round(arc[-1] / (RING_WAVE_SPACING * tile))))]
        for i, v in enumerate(ring):
            above = rows[r + 1][i] if r + 1 < len(rows) else tops[i]
            below = rows[r - 1][i]
            if not (above.is_valid and below.is_valid):
                continue
            z = (M @ v.co).z
            gap = min(z - (M @ below.co).z, (M @ above.co).z - z)
            if gap <= 1e-4 * tile:
                continue
            x = arc[i] / arc[-1] * len(crests)
            j, f = int(x) % len(crests), x - math.floor(x)
            f = (1.0 - math.cos(math.pi * f)) / 2.0
            w = crests[j] * (1.0 - f) + crests[(j + 1) % len(crests)] * f
            dz = w * bumps * 0.4 * gap * share
            if abs(dz) < 1e-4 * tile:
                continue
            v.co += inv @ Vector((0.0, 0.0, dz))
            moved += 1
    return moved


# ---------------------------------------------------------------------------
# Roof / Hill / Peak: one builder for roofs, hills and peaks (Add Roof and Grow Hill / Peak in earlier builds)
# ---------------------------------------------------------------------------

SHAPES = [
    ('CONE', 'Cone', 'A roof: straight sides to a point (Town Square, huts)'),
    ('DOME', 'Dome', 'A roof: rounded to a point (Glimmer domes)'),
    ('GABLE', 'Gable', 'A roof: two slopes to a ridge along the outline, the ends standing straight up'),
    ('HIP', 'Hip', 'A roof: slopes on every side, to a ridge half the width short of each end (a square one is a '
                   'pyramid)'),
    ('HILL', 'Hill', 'Grass, gentle at the foot and the top'),
    ('PEAK', 'Peak', 'Rock, steepening to a point'),
]
ROOFS = {'CONE', 'DOME', 'GABLE', 'HIP'}
OWN_PROFILE = {'CONE': 'CONE', 'DOME': 'DOME', 'GABLE': 'CONE', 'HIP': 'CONE', 'HILL': 'HILL', 'PEAK': 'PEAK'}
PROFILE_ITEMS = [
    ('AUTO', 'From the Shape', "The Shape's own: straight for Cone, Gable and Hip, round for Dome, eased for Hill, "
                               "steepening for Peak"),
    ('CONE', 'Straight', 'An even slope from the foot to the top'),
    ('DOME', 'Round', 'Steep at the foot, rounding over to a level top'),
    ('HILL', 'Eased', 'Gentle at the foot and the top, steeper between'),
    ('PEAK', 'Steepening', 'Gentle at the foot, steepening toward the top'),
    ('FLARE', 'Flared', 'Gentle at the foot, steep at the top: a pagoda roof that flares out, a volcano'),
]
SURFACE_ITEMS = [
    ('AUTO', 'From the Shape', 'Roofs Exterior (the eave underside Rock), Hill Grass, Peak Rock'),
    ('GRASS', 'Grass', 'Grass all over'),
    ('ROCK', 'Rock', 'Rock all over'),
    ('EXTERIOR', 'Exterior', 'Exterior (a building) all over, the eave underside Rock'),
]


def _roles(shape, surface):
    if surface == 'AUTO':
        if shape == 'HILL':
            return ('grass',) * 3
        if shape == 'PEAK':
            return ('rock',) * 3
        return ('rock', 'exterior', 'exterior')
    role = surface.lower()
    return ('rock' if role == 'exterior' else role, role, role)


class _Plan:
    """What one build of Roof / Hill / Peak makes: the merged builder's settings, or an old id's (Add Roof, Grow Hill
    / Peak) read as the Shape and settings it stands for."""
    __slots__ = ('shape', 'height', 'rings', 'overhang', 'drop', 'profile', 'ridge', 'flat', 'surface', 'wobble',
                 'wave', 'bumps', 'seed', 'record', 'word')

    def __init__(self, shape, height, rings, overhang=0.0, drop=0.0, profile='AUTO', ridge='LONG', flat=0.0,
                 surface='AUTO', wobble=False, wave=0.5, bumps=0.0, seed=0, record='roof_hill', word='Wobble'):
        self.shape, self.height, self.rings, self.overhang, self.drop = shape, height, rings, overhang, drop
        self.profile, self.ridge, self.flat, self.surface = profile, ridge, flat, surface
        self.wobble, self.wave, self.bumps, self.seed = wobble, wave, bumps, seed
        self.record, self.word = record, word

    @property
    def roof(self):
        return self.shape in ROOFS


def _wobble_held(op, plan, moved):
    """What the report says of the wobble (Reshape Rings on the old ids): what it moved, or how it was held. ('',
    False) while it is off."""
    if not plan.wobble:
        return '', False
    share = op._reshape_used
    if not share:
        return f"; {plan.word} held off: moving the rings would leave a fault", True
    said = f"; {plan.word} moved {E.plural(moved, 'vertex', 'vertices')}"
    return (said + " (held to half the move: the full move would leave a fault)", True) if share < 1 else (said, False)


class _RoofHillBuild:
    """The build behind Roof / Hill / Peak and the two old ids. `_plan()` says what to build. A build that would
    leave a fault is held instead of refused: a wobble is halved, then left
    out; an eave halved, then left out; the rings halved; a pointed top made flat (the rings crowd at a point: state
    doc 4d), nearest first. Settings that build clean build as they always did."""
    check_generated_geometry = True

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def execute(self, context):
        """A ladder of holds, one more setting held at each step, so a build nothing near can make is refused after
        at most seven builds (a 36-build product took 6-8 s on a 32,000-face level): the Wobble halved then left out
        (the old ids' own first two tries), the eave halved then left out (not where ground beside the outline
        already drops it), half the rings, then the top made flat (or a flat top pointed). A Gable's top stays
        sharp, so its last hold is hip ends instead."""
        p = self._plan()
        level_beside = 0
        if p.roof and p.overhang > 0:
            ob = context.edit_object
            try:
                bm = bmesh.from_edit_mesh(ob.data)      # held here: its elements die with it (gotchas)
                faces, ring = one_outline(bm)
                level_beside = _level_beside(ob, faces, ring)
            except (E.Refuse, AttributeError, TypeError):
                pass
        flat = 0.0 if p.shape == 'GABLE' else p.flat
        held = {'_reshape_used': 1.0 if p.wobble else 0.0, '_eave_used': p.overhang, '_rings_used': p.rings,
                '_flat_used': flat, '_hip_ends': False}
        start = dict(held)
        tries = []

        def hold(**kw):
            held.update(kw)
            tries.append(dict(held))
        if p.wobble:
            hold(_reshape_used=0.5)
            hold(_reshape_used=0.0)
        if p.roof and p.overhang > 0 and not level_beside:
            hold(_eave_used=p.overhang / 2)
            hold(_eave_used=0.0)
        if max(1, p.rings // 2) < p.rings:
            hold(_rings_used=max(1, p.rings // 2))
        if p.shape != 'GABLE':
            hold(_flat_used=0.0 if flat > 0 else 0.25)
        else:
            hold(_hip_ends=True)            # last: a straight end that meets the outline at a point, say
        return E.held_retries(self, context, self._build, tries, **start)

    @E.guarded
    def _build(self, context):
        p = self._plan()
        ob, bm, paint, t = E.start(context)
        faces, ring = one_outline(bm)
        # An eave reaches out over the walls below. Where the outline borders ground at its own height instead
        # (a roof on a patch of floor), it would lie on that ground: face on face, its rim on the floor's edges.
        overhang = self._eave_used if p.roof else 0.0
        level_beside = _level_beside(ob, faces, ring) if p.roof else 0
        if overhang > 0 and level_beside:
            overhang = 0.0
        profile = OWN_PROFILE[p.shape] if p.profile == 'AUTO' else p.profile
        shape, ridge, shape_note = p.shape, None, ''
        drop = (p.drop if p.roof else 0.0) * t
        if shape in ('GABLE', 'HIP'):
            start = start_points(ob, ring, overhang * t, drop)
            hip = (shape == 'HIP',) * 2
            if shape == 'GABLE':
                # a straight end standing on a room's wall lies on it: that end slopes back as a hip's does
                hip = walls_at_ends(ob, faces, ring, start, p.ridge, t)
                if self._hip_ends and not all(hip):
                    hip = (True, True)
                    shape_note = '; Gable ends held to hips: straight ends would leave a fault'
                elif any(hip):
                    shape_note = ('; Gable end' + ('s' if all(hip) else '') + ' held to hip' +
                                  ('s' if all(hip) else '') + ': a straight end would stand on the wall beside it')
            folds, why = folds_under(start, p.ridge, hip, t)
            if folds:
                # a concave outline (an L, a T, a U, a plus) whose far arm runs back under the ridge, or whose
                # notch the ridge crosses: a Hip's shorter ridge may fit; else a Cone, as Add Roof built it
                hip = (True, True)
                fallback = 'Cone' if shape == 'HIP' or folds_under(start, p.ridge, hip, t)[0] else 'Hip'
                shape_note = f"; held to a {fallback}: {why} a {dict(SHAPES_LABEL)[p.shape]}'s ridge"
                shape = 'CONE' if fallback == 'Cone' else 'HIP'
            if shape != 'CONE':
                ridge = (p.ridge, hip)
        clear_region(bm, faces, ring)
        flat = 0.0 if shape == 'GABLE' else self._flat_used
        res = rings_to_apex(paint, ob, ring, p.height * t, self._rings_used, profile, _roles(p.shape, p.surface),
                            overhang * t, drop, ridge=ridge, flat=flat)
        # the rings above the eave (or the outline) wave; the eave keeps its even overhang all round
        first = 2 if overhang > 0 else 1
        moved = 0
        if self._reshape_used:
            moved = _reshape_rings(ob, res, first, p.wave, p.seed, self._reshape_used, t)
            moved += _bump_rings(ob, res, first, p.bumps, p.seed, self._reshape_used, t, flat)
        E.finish(ob, bm, select=res['faces'])
        E.record(ob, p.record, self)
        wobble, held = _wobble_held(self, p, moved)
        notes = []
        if self._rings_used < p.rings:
            notes.append(f"{E.plural(self._rings_used, 'ring')} from {p.rings} (they crowd at the top)")
        asked = 0.0 if p.shape == 'GABLE' else p.flat
        if flat != asked:
            notes.append('a pointed top (a flat one would fold over at an inside corner)' if not flat else
                         f"a flat top ({flat:g} of the way out)" if not asked else f"Flat Top {flat:g} from {asked:g}")
        if p.roof and self._eave_used < p.overhang and not level_beside:
            notes.append(f"Eave Overhang {self._eave_used:g} tiles from {p.overhang:g}" if self._eave_used
                         else f"no eave (from {p.overhang:g} tiles: it would run into the level)")
        rest = ''
        if notes:
            held = True
            rest = f"; held to {' and '.join(notes)}: as asked it would leave a fault"
        if shape_note:
            held = True
            rest = shape_note + rest
        n = E.plural(len(res['faces']), 'face')
        if p.roof and level_beside and p.overhang > 0:
            self._said = ({'WARNING'}, f"Roof of {n}, no eave: the outline borders ground at its own height on "
                                       f"{E.plural(level_beside, 'edge')}, where an eave would lie on it. The eave is "
                                       f"for the top of walls (Grow Tower first){rest}{wobble}")
            return {'FINISHED'}
        if p.roof:
            kind = '' if p.record == 'add_roof' else dict(SHAPES_LABEL)[p.shape] + ' roof'
            eave = f", eave {overhang:g} tiles out" if overhang > 0 else ''
            msg = (f"{kind or 'Roof'} of {n} on an outline of {E.plural(len(ring), 'corner')}{eave}")
        else:
            msg = f"{'Hill' if p.shape == 'HILL' else 'Peak'} of {n}"
        self._said = ({'WARNING'} if held else {'INFO'}, msg + rest + wobble)
        return {'FINISHED'}


SHAPES_LABEL = [(key, label) for key, label, _d in SHAPES]


class PS1_OT_roof_hill(_RoofHillBuild, bpy.types.Operator):
    """Build a roof, a hill or a peak on the selected faces: rings rising from their outline to a point or a ridge.
A roof (Cone, Dome, Gable, Hip) on a tower or hut top can have an eave that overhangs the walls; a Hill or a
Peak rises out of the ground. The selected faces are replaced and their outline is kept, so the shape is joined
to the mesh. Every shape starts clean; Wobble makes it uneven. Settings that would leave a fault are held"""
    bl_idname = 'ps1.roof_hill'
    bl_label = 'Roof / Hill / Peak'
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(name='Shape', items=SHAPES, default='CONE')
    height: FloatProperty(name='Height (tiles)', step=25, default=2.5, min=0.05, max=500.0,
                          description='From the eave (or the outline) up to the top')
    rings: IntProperty(name='Rings', default=3, min=0, max=32,
                       description='Rings of faces between the eave (or the outline) and the top (0: one fan)')
    overhang: FloatProperty(name='Eave Overhang (tiles)', step=25, default=0.4, min=0.0, max=10.0,
                            description='Roofs: how far the roof reaches out past the walls (0: no eave). Not on '
                                        'ground at the outline\'s own height, where it would lie on the ground')
    drop: FloatProperty(name='Eave Drop (tiles)', step=25, default=0.0, min=0.0, max=10.0,
                        description='Roofs: lower the eave edge below the top of the walls')
    # Slope and Surface start from the Shape at each new use (not carried from a Gable into a Hill)
    profile: EnumProperty(name='Slope', items=PROFILE_ITEMS, default='AUTO', options={'SKIP_SAVE'},
                          description='How the slope rises from the foot to the top')
    ridge: EnumProperty(name='Ridge', items=[
        ('LONG', 'Along', 'Along the long side of the outline'),
        ('SHORT', 'Across', 'Along the short side of the outline (a Hip then ends in a point)'),
        ('X', 'X', "Along the world's X axis"),
        ('Y', 'Y', "Along the world's Y axis")], default='LONG',
        description='Gable and Hip: which way the ridge runs')
    flat_top: FloatProperty(name='Flat Top', subtype='FACTOR', default=0.0, min=0.0, max=0.9,
                            description='0: pointed (or a sharp ridge). More: the slope stops this share of the way '
                                        'out and the top is flat (a plateau, a truncated cone, a flat-topped hip). '
                                        'Not on a Gable, whose ends stand straight up to its ridge')
    surface: EnumProperty(name='Surface', items=SURFACE_ITEMS, default='AUTO', options={'SKIP_SAVE'})
    reshape_rings: BoolProperty(
        name='Wobble', default=False,
        description='Make the shape uneven, as rock is: each ring of faces between the outline and the top waves in '
                    'and out (Wave) and up and down (Bumps), seeded. Each vertex moves at most 0.4 of an edge, less '
                    'where a face would fold; the outline, an eave and the top stay. Off: clean, even rings')
    ring_wave: FloatProperty(name='Wave', subtype='FACTOR', default=0.5, min=0.0, max=1.0,
                             description='Wobble: how far each ring waves in and out, up to half the way to the ring '
                                         'beside it')
    bumps: FloatProperty(name='Bumps', subtype='FACTOR', default=0.5, min=0.0, max=1.0,
                         description='Wobble: how far each ring vertex rises or drops, up to 0.4 of the height to the '
                                     'ring above or below it')
    seed: RING_SEED

    def _plan(self):
        return _Plan(self.shape, self.height, self.rings, self.overhang, self.drop, self.profile, self.ridge,
                     self.flat_top, self.surface, self.reshape_rings, self.ring_wave, self.bumps, self.seed)

    def draw(self, context):
        draw_roof_hill(self, self.layout)


def draw_roof_hill(op, lay):
    """The redo panel: the Shape, its size and slope, the ridge (Gable, Hip) and the eave (roofs) greyed where they do
    not apply, then the Wobble with its settings (greyed while off). A module function: the F9 stand-in in a test has
    no methods (gotchas)."""
    lay.prop(op, 'shape')
    lay.prop(op, 'height')
    lay.prop(op, 'rings')
    lay.prop(op, 'profile')
    row = lay.row()
    row.enabled = op.shape != 'GABLE'
    row.prop(op, 'flat_top')
    row = lay.row(align=True)
    row.enabled = op.shape in ('GABLE', 'HIP')
    row.prop(op, 'ridge', expand=True)
    col = lay.column(align=True)
    col.enabled = op.shape in ROOFS
    col.prop(op, 'overhang')
    col.prop(op, 'drop')
    lay.prop(op, 'surface')
    lay.prop(op, 'reshape_rings')
    row = lay.row(align=True)
    row.enabled = op.reshape_rings
    row.prop(op, 'ring_wave')
    row.prop(op, 'bumps')
    row.prop(op, 'seed')


class PS1_OT_add_roof(_RoofHillBuild, bpy.types.Operator):
    """Add Roof, kept for scripts and old buttons: Roof / Hill / Peak with Shape Cone or Dome. Put a roof on the
selected faces (a tower or hut top): rings rising to a point, with an optional eave that overhangs the walls.
The selected faces are replaced; their outline is kept, so the roof is joined to the walls"""
    bl_idname = 'ps1.add_roof'
    bl_label = 'Add Roof'
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(name='Shape', items=[('CONE', 'Cone', 'Straight sides to a point (Town Square, huts)'),
                                             ('DOME', 'Dome', 'Rounded (Glimmer domes)')], default='CONE')
    height: FloatProperty(name='Height (tiles)', step=25, default=2.5, min=0.05, max=200.0,
                          description='From the eave (or the outline) up to the point')
    rings: IntProperty(name='Rings', default=3, min=0, max=32,
                       description='Rings of faces between the eave and the point (0: one fan of triangles)')
    overhang: FloatProperty(name='Eave Overhang (tiles)', step=25, default=0.4, min=0.0, max=10.0,
                            description='How far the roof reaches out past the walls (0: no eave)')
    drop: FloatProperty(name='Eave Drop (tiles)', step=25, default=0.0, min=0.0, max=10.0,
                        description='Lower the eave edge below the top of the walls')
    # after the others, so the seeded sweep (tools/sweep_edit_builders) draws the same settings as before for them
    reshape_rings: RESHAPE_RINGS
    ring_wave: RING_WAVE
    seed: RING_SEED
    SETTINGS = ('shape', 'height', 'rings', 'overhang', 'drop')

    def _plan(self):
        return _Plan(self.shape, self.height, self.rings, self.overhang, self.drop, wobble=self.reshape_rings,
                     wave=self.ring_wave, seed=self.seed, record='add_roof', word='Reshape Rings')

    def draw(self, context):
        _draw_rings(self, self.layout)


class PS1_OT_grow_hill(_RoofHillBuild, bpy.types.Operator):
    """Grow Hill / Peak, kept for scripts and old buttons: Roof / Hill / Peak with Shape Hill or Peak. Grow a
rounded grass hill or a pointed rock peak out of the selected ground faces. The outline stays where it is, so
the hill rises out of the ground around it"""
    bl_idname = 'ps1.grow_hill'
    bl_label = 'Grow Hill / Peak'
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(name='Shape', items=[('HILL', 'Hill', 'Gentle at the foot and the top (grass)'),
                                             ('PEAK', 'Peak', 'Steepening to a point (rock)')], default='HILL')
    height: FloatProperty(name='Height (tiles)', step=25, default=2.0, min=0.05, max=500.0,
                          description='How far the top rises above the outline (its average height)')
    rings: IntProperty(name='Rings', default=3, min=1, max=32, description='Rings of faces from the outline to the top')
    # after the others, so the seeded sweep (tools/sweep_edit_builders) draws the same settings as before for them
    reshape_rings: RESHAPE_RINGS
    ring_wave: RING_WAVE
    seed: RING_SEED
    SETTINGS = ('shape', 'height', 'rings')

    def _plan(self):
        return _Plan(self.shape, self.height, self.rings, wobble=self.reshape_rings, wave=self.ring_wave,
                     seed=self.seed, record='grow_hill', word='Reshape Rings')

    def draw(self, context):
        _draw_rings(self, self.layout)


def _level_beside(ob, faces, ring):
    """How many outline edges have a level face outside the selection at the outline's height."""
    M = ob.matrix_world
    nmat = M.to_3x3().inverted_safe().transposed()
    inside = set(faces)
    t = E.tile_of(bpy.context, ob)
    count = 0
    for a, b in zip(ring, ring[1:] + ring[:1]):
        e = E.edge_between(a, b)
        if e is None:
            continue
        z = ((M @ a.co).z + (M @ b.co).z) / 2
        for f in e.link_faces:
            if f in inside:
                continue
            n = (nmat @ f.normal).normalized()
            if abs(n.z) > 0.7 and abs((M @ f.calc_center_median()).z - z) < 0.05 * t:
                count += 1
                break
    return count



# ---------------------------------------------------------------------------
# Mountain Face from Edges
# ---------------------------------------------------------------------------

MIN_TIER_TILES = 0.125      # the thinnest tier Mountain Face builds (Steps from Faces' least rise): a Tier Taper that
                            # would make thinner ones builds fewer tiers, and says so


class PS1_OT_mountain_face(bpy.types.Operator):
    """Grow a mountain face from the selected edges: tiers of leaning rock with a grass ledge between
them, rising (Up) or dropping (Down). Like Wall from Edges, repeated, and like a live Mountain (Make from Curve or
Selected Edges to Spline), but joined to the mesh you are editing. A Ledge or Lean too big for an inside corner or a
narrow gap is held smaller on the tiers that run out of room; an Edge Wobble that would not fit is halved, then left
out"""
    bl_idname = 'ps1.mountain_face'
    check_generated_geometry = True
    bl_label = 'Mountain Face from Edges'
    bl_options = {'REGISTER', 'UNDO'}

    direction: EnumProperty(name='Direction', items=[
        ('UP', 'Up', 'The edges are the foot of the mountain'),
        ('DOWN', 'Down', 'The edges are the top: tiers dropping away from the ledge they border')], default='UP')
    height: FloatProperty(name='Height (tiles)', step=25, default=6.0, min=0.1, max=500.0, description='All tiers together')
    tiers: IntProperty(name='Tiers', default=3, min=1, max=20, description="How many stepped tiers the mountain has")
    taper: FloatProperty(name='Tier Taper', default=0.8, min=0.2, max=2.0,
                         description='Each tier is this much as tall as the one before (1: all the same)')
    ledge: FloatProperty(name='Ledge Depth (tiles)', step=25, default=1.0, min=0.0, max=50.0,
                         description='Grass ledge between tiers (0: no ledge, the tiers just step back by their lean)')
    lean: FloatProperty(name='Lean', subtype='ANGLE', default=math.radians(10), min=0.0, max=math.radians(60),
                        description='Natural rock in Spyro 1 leans back about 7 to 12 degrees')
    panel: FloatProperty(name='Wall Panel Target (tiles)', step=25, default=2.0, min=0.0, max=50.0, description="Rows aim for this height: the wall gets the nearest whole number of rows (a 5-tile wall at 2 has 2 rows of 2.5), never thinner than the game's wall course. 0: the course")
    top: EnumProperty(name='Top', items=[('OPEN', 'Open', 'Leave the last edge open'),
                                         ('LEDGE', 'Grass Ledge', 'A ledge on the last tier too')], default='LEDGE')
    flip: EnumProperty(name='Facing', items=[('AUTO', 'Automatic', 'Face the ground the edges border'),
                                             ('FLIP', 'Flipped', 'Face the other way')], default='AUTO')
    # last, so the seeded settings sweeps (tools/sweep_edit_builders.py) draw the settings above as they did
    wobble: FloatProperty(name='Edge Wobble (tiles)', step=5, default=0.0, min=0.0, max=2.0,
                          description='Push each vertex along the top of each tier in or out by up to this much '
                                      '(seeded), the rows below it in proportion, so the rock leans a little '
                                      'differently along its length, for a hand-made, uneven face. Each tier\'s foot '
                                      'stays where it is, and the ledge above follows the top. 0: even')
    seed: IntProperty(name='Seed', default=0, min=0, max=2**31 - 1,
                      description='Repeat the same Edge Wobble with the same selection and settings')
    carry_on: BoolProperty(name='Carry On from the Wall', default=True, description=edit_edges.CARRY_ON)

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'direction', expand=True)
        for p in ('height', 'tiers', 'taper', 'ledge', 'lean'):
            lay.prop(self, p)
        row = lay.row(align=True)
        row.prop(self, 'wobble')
        sub = row.row(align=True)
        sub.enabled = self.wobble > 0
        sub.prop(self, 'seed')
        for p in ('panel', 'top', 'flip', 'carry_on'):
            lay.prop(self, p)

    def execute(self, context):
        """Build through held_retries, as Wall from Edges does: an Edge Wobble that would fold a tier, leave a ledge
        no room or run the rock into the level halves, then goes, and the report says so."""
        # Each tier holds its own Ledge and Lean to what fits it (in _build), so these whole-mountain
        # retries are the fallback for a fault the per-tier holds do not catch. Hold, least change first: a Ledge too
        # deep for an inside corner or a narrow gap (before the per-tier holds the commonest Mountain Face refusal, 28
        # of 150 at defaults), then the Lean (a shallower ledge leaves the next tier's lean less room), then
        # the Edge Wobble; no ledge at all is the last resort (where under a twentieth of a tile fits)
        L, A, W = self.ledge, self.lean, self.wobble
        ledges = [L, L / 2, L / 4, 0.0] if L > 0 else [L]
        leans = [A, A / 2, 0.0] if A > 0 else [A]
        wobbles = [W, W / 2, 0.0] if W else [W]
        combos = sorted(((i, j, k) for i in range(len(ledges)) for j in range(len(leans)) for k in range(len(wobbles))
                         if i or j or k), key=lambda c: (sum(c), c[2], c[1], c[0]))
        tries = [{'_ledge_used': ledges[i], '_lean_used': leans[j], '_wobble_used': wobbles[k]} for i, j, k in combos]
        return E.held_retries(self, context, self._build, tries, retry_refusals=True, _wobble_used=W, _ledge_used=L,
                              _lean_used=A)

    @E.guarded
    def _build(self, context):
        ob, bm, paint, t = E.start(context)
        try:
            chains = E.selected_chains(bm, ob.matrix_world)
        except ValueError as exc:
            raise E.Refuse(str(exc))
        spacing, course, _step, _rise = E.game_profile(context)
        up = self.direction == 'UP'
        # each tier the Tier Taper times as tall as the last; a taper that would leave the thinnest under the least
        # rise (0.0009 tiles at Tiers 8, Taper 0.3) builds fewer tiers, all of the Height between them
        for tiers in range(self.tiers, 0, -1):
            weights = [self.taper ** k for k in range(tiers)]
            heights = [self.height * w / sum(weights) for w in weights]
            if min(heights) >= MIN_TIER_TILES - 1e-9:
                break
        keep, carried = [], []
        rows_made = moved = walls = 0
        M = ob.matrix_world
        wobble = self._wobble_used
        # each tier's Lean and Ledge are held to what fits that tier (where an inside corner or a narrow gap
        # runs out of room, usually only the upper tiers), the tiers below keeping them; they were held for the whole
        # mountain, to no Ledge on 29 of 150 runs at the defaults. tier_lean / tier_ledge: what each tier built
        tier_lean, tier_ledge = [], {}
        for verts, cyclic, has_side in chains:
            if len(verts) < 2:
                continue
            verts, cyclic, has_side = edit_edges.past_wall(verts, cyclic, has_side, M, up, self.carry_on, carried)
            example = edit_edges._example_face(verts)
            front = edit_edges.chain_front(ob, verts, cyclic, has_side, up, self.flip == 'FLIP')
            base_right = E.mitre_normals([M @ v.co for v in verts], cyclic)
            sign = 1 if sum(r.dot(f) for r, f in zip(base_right, front)) >= 0 else -1
            row = list(verts)
            for k, h in enumerate(heights):
                if k:                                # later tiers follow the ledge they stand on
                    # an inside corner can leave a row with one vertex standing for several points
                    row, group, cyclic = E.compact_row(row, cyclic)
                    right = E.mitre_normals([M @ v.co for v in row], cyclic)
                    front = [r * sign for r in right]
                n_rows = E.row_count(h, course, self.panel)
                rows = edit_edges.build_wall(paint, ob, row, cyclic, front, h * t, n_rows, self._lean_used, False, up,
                                             held=tier_lean)
                if wobble:
                    # before the faces (their UVs follow the moved rows) and before the ledge, which is built out
                    # from this tier's top and so follows it, as does the next tier on it; each tier its own pattern
                    moved += edit_edges.wobble_rows(ob, rows, front, cyclic, wobble * t, self.seed + walls)
                walls += 1
                edit_edges.face_rows(paint, ob, rows, cyclic, front, 'rock', up, example)
                rows_made += n_rows
                row = rows[-1]
                last = k == len(heights) - 1
                if self._ledge_used > 0 and (not last or self.top == 'LEDGE'):
                    direction = [-f if up else f for f in front]
                    width = self._ledge_used
                    try:
                        _faces, row = edit_edges.build_strip(paint, ob, row, cyclic, direction, width * t,
                                                             spacing * t, 'grass', example, what='ledge')
                    except edit_edges.Fold as exc:
                        # the widest that fits, a twentieth of a tile under it (at the limit a corner's rows are all
                        # but on each other); none when under a twentieth fits, the next tier then standing on this
                        # one's top
                        width = E.floor_to(width * exc.scale, 0.05) - 0.05
                        if width >= 0.05 - 1e-9:
                            _faces, row = edit_edges.build_strip(paint, ob, row, cyclic, direction, width * t,
                                                                 spacing * t, 'grass', example, what='ledge')
                        else:
                            width = 0.0
                    tier_ledge[k] = min(tier_ledge.get(k, width), width)
            n = len(row)
            keep += [E.edge_between(row[i], row[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
        if not paint.faces:
            raise E.Refuse('Select at least one edge (Edge Select, 2)')
        E.finish(ob, bm, select=[e for e in keep if e is not None])
        E.record(ob, 'mountain_face', self)
        msg = (f"{E.plural(len(paint.faces), 'face')} in {E.plural(len(heights), 'tier')} "
               f"({E.plural(rows_made, 'row')} of rock); the last edge is selected")
        msg += edit_edges.carried_note(carried, up, t)
        kind = {'INFO'}
        def tiles(x):
            return E.plural(float(f'{x:.3g}'), 'tile')

        def degrees(a):
            return E.plural(float(f'{math.degrees(a):.3g}'), 'degree')
        held = []
        if self._ledge_used < self.ledge:
            held.append(f'Ledge {tiles(self._ledge_used)} from {self.ledge:.3g}' if self._ledge_used
                        else f'no Ledge (from {tiles(self.ledge)})')
        if self._lean_used < self.lean:
            held.append(f'Lean {degrees(self._lean_used)} from {math.degrees(self.lean):.3g}')
        # the tiers held on their own (a tier is built once per chain: the least it built on any chain)
        tiers = {}
        for k, lean in enumerate(tier_lean):
            tiers.setdefault(k % len(heights), []).append(lean)
        lean_low = {k: min(v) for k, v in tiers.items() if min(v) < self._lean_used - 1e-9}
        ledge_low = {k: w for k, w in tier_ledge.items() if w < self._ledge_used - 1e-9}
        def by_value(low, say):
            # tiers holding the same value said together: "to none on every tier", "to 0.5 tiles on tiers 2 and 3"
            same = {}
            for k, value in sorted(low.items()):
                same.setdefault(say(value), []).append(k + 1)
            out = []
            for said, ks in same.items():
                where = ('every tier' if len(ks) == len(heights) else f'tier {ks[0]}' if len(ks) == 1 else
                         'tiers ' + ', '.join(map(str, ks[:-1])) + f' and {ks[-1]}')
                out.append(f'{said} on {where}')
            return ', '.join(out)
        parts = []
        if ledge_low:
            parts.append('the Ledge ' + by_value(ledge_low, lambda w: f'to {tiles(w)}' if w else 'to none'))
        if lean_low:
            parts.append('the Lean ' + by_value(lean_low, lambda a: f'to {degrees(a)}' if a else 'to none'))
        # the whole mountain's holds and the tiers' own in one clause
        said = ([f"held to {' and '.join(held)}"] if held else []) + ([f"held {' and '.join(parts)}"] if parts else [])
        if said:
            kind = {'WARNING'}
            msg += f"; {', and '.join(said)}: more would fold at an inside corner or across a narrow gap"
        if self.wobble:
            msg += f"; Edge Wobble moved {E.plural(moved, 'vertex', 'vertices')} along the tiers' tops"
            if wobble < self.wobble:
                kind = {'WARNING'}
                msg += (f" (held to {wobble:.3g} tiles from {self.wobble:.3g}: more would not fit)"
                        if wobble else " (none: any would not fit here)")
        if len(heights) < self.tiers:
            kind = {'WARNING'}
            msg += (f"; {E.plural(len(heights), 'tier')} of {self.tiers}: at a Tier Taper of {self.taper:.3g}, more "
                    f"would leave the thinnest tier under {MIN_TIER_TILES:g} tiles tall (a Taper nearer 1 or a "
                    f"greater Height fits more)")
        self._said = (kind, msg)
        return {'FINISHED'}


CLASSES = (PS1_OT_roof_hill, PS1_OT_add_roof, PS1_OT_grow_hill, PS1_OT_mountain_face)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
