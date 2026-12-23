# SPDX-License-Identifier: GPL-3.0-or-later
"""Mountains around Area: a closed live Mountain guide (spline_shapes) just outside what is selected.

Object Mode: the selected objects (meshes, curves). Mesh Edit Mode: the selected faces, by their outer edge.
The guide runs anticlockwise from above with Terrain Extends: Right, so its front face looks at the area and
the ridge rises away from it. Each point sits at the height of the nearest rim edge, so the foot meets the area.

Outline
  HULL  around the outer hull: convex, so the swept surface can never fold.
  HUG   follows the outline, but only into bays wider than the mountains are deep: the outline is closed by a
        disc as deep as the profile (dilate by depth, then erode by it), which is exactly what keeps the
        profile's rings from crossing behind a concave corner.
The Level Planner's backdrop (Plan Build's Backdrop and its Backdrop Hills button) is this operator with the
Backdrop Hills look 5 tiles out, so there is one live mountain system (Backdrop Ring retired).
"""
import math

import bmesh
import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector

from . import spline_shapes
from .build_session import BuildSession
from .package import core


STYLES = [item for item in spline_shapes.STYLE_ITEMS if item[0] != 'CUSTOM']
OUTLINES = [('HULL', 'Smooth Hull', 'Around the outer hull: never folds (best for most areas). Leaves the bays of '
                                     'an L or U shape outside the range'),
            ('HUG', 'Follow the Shape', 'Follows the outline into every bay wider than the mountains are deep; '
                                        'narrower bays are bridged. Round a very tight bend the range can still '
                                        'fold; Smooth Hull cannot')]


# ---------------------------------------------------------------------------
# What to surround
# ---------------------------------------------------------------------------

class Area:
    """The area in plan: rim segments (3D, for heights and distances), filled triangles and closed loops (for
    inside tests) and every point (for the hull)."""

    def __init__(self):
        self.segments = []      # [(Vector a, Vector b)] world
        self.triangles = []     # [((x, y), (x, y), (x, y))]
        self.loops = []         # [[(x, y), ...]] closed outlines (curves)
        self.points = []        # [(x, y)]

    def seg_arrays(self):
        S = np.asarray([(a.x, a.y, a.z, b.x, b.y, b.z) for a, b in self.segments], float).reshape(-1, 6)
        return S[:, 0:3], S[:, 3:6]

    def _triangle_arrays(self):
        """The triangles as one (n, 3, 2) array with their plan bounds, read again when triangles are added."""
        cached = getattr(self, '_tri_cache', None)
        if cached is None or cached[0] != len(self.triangles):
            T = np.asarray(self.triangles, float).reshape(-1, 3, 2)
            cached = self._tri_cache = (len(self.triangles), T, T.min(1), T.max(1))
        return cached[1:]

    def inside(self, P):
        P = np.asarray(P, float).reshape(-1, 2)
        out = np.zeros(len(P), bool)
        if self.triangles and len(P):
            # Each triangle tests only the points within its bounds: the points sorted by x once, each triangle's
            # x range is a slice of them (a mask over every point for every triangle took 5 s for one call on a
            # 60 x 60-quad floor, and Follow the Shape makes hundreds of calls)
            T, T_lo, T_hi = self._triangle_arrays()
            p_lo, p_hi = P.min(0), P.max(0)
            near = np.flatnonzero((T_hi[:, 0] >= p_lo[0] - 1e-9) & (T_lo[:, 0] <= p_hi[0] + 1e-9) &
                                  (T_hi[:, 1] >= p_lo[1] - 1e-9) & (T_lo[:, 1] <= p_hi[1] + 1e-9))
            order = np.argsort(P[:, 0], kind='stable')
            xs = P[order, 0]
        else:
            near = ()
        for t in near:
            a, b, c = T[t]
            lo, hi = T_lo[t], T_hi[t]
            cand = order[np.searchsorted(xs, lo[0] - 1e-9, 'left'):np.searchsorted(xs, hi[0] + 1e-9, 'right')]
            if not len(cand):
                continue
            idx = cand[(P[cand, 1] >= lo[1] - 1e-9) & (P[cand, 1] <= hi[1] + 1e-9) & ~out[cand]]
            if not len(idx):
                continue
            Q = P[idx]
            d1 = _cross(a, b, Q)
            d2 = _cross(b, c, Q)
            d3 = _cross(c, a, Q)
            neg = (d1 < -1e-12) | (d2 < -1e-12) | (d3 < -1e-12)
            pos = (d1 > 1e-12) | (d2 > 1e-12) | (d3 > 1e-12)
            out[idx[~(neg & pos)]] = True
        if self.loops:
            from . import ground as G
            for loop in self.loops:
                out |= G.points_in_poly(P, loop)
        return out


def _cross(a, b, Q):
    return (b[0] - a[0]) * (Q[:, 1] - a[1]) - (b[1] - a[1]) * (Q[:, 0] - a[0])


def _add_mesh(area, M, verts, faces, edges):
    """faces: [[vert index]], edges: [(i, j)] rim edges (already chosen)."""
    W = [M @ v for v in verts]
    for f in faces:
        for k in range(1, len(f) - 1):
            area.triangles.append(tuple(np.array((W[i].x, W[i].y)) for i in (f[0], f[k], f[k + 1])))
    for i, j in edges:
        area.segments.append((W[i].copy(), W[j].copy()))
    used = {i for f in faces for i in f} | {i for e in edges for i in e}
    area.points += [(W[i].x, W[i].y) for i in used]


def area_from_faces(context):
    """The selected faces of the meshes in Edit Mode; their rim is every edge with one selected face."""
    area = Area()
    for ob in context.objects_in_mode_unique_data:
        if ob.type != 'MESH':
            continue
        bm = bmesh.from_edit_mesh(ob.data)
        bm.verts.index_update()
        faces = [f for f in bm.faces if f.select and not f.hide]
        if not faces:
            continue
        chosen = set(faces)
        rim = [(e.verts[0].index, e.verts[1].index) for e in {e for f in faces for e in f.edges}
               if sum(g in chosen for g in e.link_faces) == 1]
        _add_mesh(area, ob.matrix_world, [v.co.copy() for v in bm.verts],
                  [[v.index for v in f.verts] for f in faces], rim)
    return area


def area_from_objects(context, objects):
    """Meshes (evaluated) by their open edges, or every edge for a closed mesh; curves by their splines."""
    from .planner import _curve_world_loops
    area = Area()
    dg = context.evaluated_depsgraph_get()
    for ob in objects:
        if ob.type == 'MESH':
            ev = ob.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                count = {}
                for p in me.polygons:
                    for key in p.edge_keys:
                        count[key] = count.get(key, 0) + 1
                rim = [tuple(e.vertices) for e in me.edges if count.get(tuple(sorted(e.vertices)), 0) <= 1]
                if not rim:
                    rim = [tuple(e.vertices) for e in me.edges]
                _add_mesh(area, ob.matrix_world, [v.co.copy() for v in me.vertices],
                          [list(p.vertices) for p in me.polygons], rim)
            finally:
                ev.to_mesh_clear()
        elif ob.type == 'CURVE':
            for xy, zs, cyc in _curve_world_loops(ob):
                pts = [Vector((x, y, z)) for (x, y), z in zip(xy, zs)]
                pairs = list(zip(pts, pts[1:])) + ([(pts[-1], pts[0])] if cyc and len(pts) > 2 else [])
                area.segments += [(a, b) for a, b in pairs if (a - b).length > 1e-9]
                area.points += list(xy)
                if cyc and len(xy) > 2:
                    area.loops.append(list(xy))
    return area


# ---------------------------------------------------------------------------
# Outlines
# ---------------------------------------------------------------------------

def _subdivide(loop, spacing):
    """Keep every corner; split each side into pieces no longer than spacing."""
    out = []
    n = len(loop)
    for i in range(n):
        a = np.asarray(loop[i], float)
        b = np.asarray(loop[(i + 1) % n], float)
        k = max(int(math.ceil(np.linalg.norm(b - a) / max(spacing, 1e-9) - 1e-6)), 1)
        out += [tuple(a + (b - a) * (j / k)) for j in range(k)]
    return out


def _ccw(loop):
    from . import ground as G
    return list(loop) if G.signed_area(loop) > 0 else list(reversed(loop))


def hull_outline(area, margin, spacing, even=False):
    """The convex hull, pushed out by margin with round corners (sharp corners when margin is 0). `even`
    (Mountains around Area, Fit Range to Selection): pushed out, the outline is smooth, so its points are spread evenly
    about `spacing` apart; a hull of many close points (a rounded ground) would otherwise give two guide points at
    every one."""
    from . import kits
    H = _ccw([tuple(map(float, p)) for p in kits._hull([tuple(p) for p in area.points])])
    if len(H) < 3:
        return None
    if margin <= 1e-9:
        return _subdivide(H, spacing)
    out = []
    n = len(H)
    for i in range(n):
        p0, c, p1 = (np.asarray(H[(i + k) % n], float) for k in (-1, 0, 1))
        a0 = math.atan2(c[1] - p0[1], c[0] - p0[0]) - math.pi / 2     # right of the way in: outward
        a1 = math.atan2(p1[1] - c[1], p1[0] - c[0]) - math.pi / 2
        turn = (a1 - a0) % math.tau
        steps = max(int(math.ceil(turn * margin / (0.125 * spacing if even else spacing))), 1)
        out += [(c[0] + margin * math.cos(a0 + turn * s / steps), c[1] + margin * math.sin(a0 + turn * s / steps))
                for s in range(steps + 1)]
    return _even(out, spacing) if even else _subdivide(out, spacing)


def _even(loop, spacing):
    """A closed outline as points spread evenly along it, about `spacing` apart (at least 8)."""
    P = np.asarray(loop, float)
    Q = np.vstack([P, P[:1]])
    cum = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(Q, axis=0), axis=1))])
    n = max(int(math.ceil(cum[-1] / max(spacing, 1e-9) - 1e-6)), 8)
    at = np.arange(n) * cum[-1] / n
    return [(float(np.interp(d, cum, Q[:, 0])), float(np.interp(d, cum, Q[:, 1]))) for d in at]


def _seg_dist_near(P, A, B, cap):
    """planner._seg_dist (the distance from each of points P to the nearest of segments A->B) where it is under
    `cap`, and `cap` where it is not: each segment is measured only to the points within `cap` of its bounds (the points
    sorted by x once, each segment's x range a slice of them), with _seg_dist's arithmetic, so every distance under
    `cap` is the same number. Follow the Shape traces contours closer than `cap` and reads only the sign beyond: a
    distance to every segment from all of a 400 x 400 grid was most of its time (1.5 of 1.9 s on a 60 x 60 floor)."""
    P = np.asarray(P, float).reshape(-1, 2)
    out = np.full(len(P), float(cap))
    if not len(P) or not len(A):
        return out
    order = np.argsort(P[:, 0], kind='stable')
    xs = P[order, 0]
    lo = np.minimum(A, B) - cap
    hi = np.maximum(A, B) + cap
    for k in range(len(A)):
        idx = order[np.searchsorted(xs, lo[k, 0], 'left'):np.searchsorted(xs, hi[k, 0], 'right')]
        if not len(idx):
            continue
        idx = idx[(P[idx, 1] >= lo[k, 1]) & (P[idx, 1] <= hi[k, 1])]
        if not len(idx):
            continue
        a = A[k:k + 1][None, :, :]
        ab = B[k:k + 1][None, :, :] - a
        L2 = np.maximum((ab ** 2).sum(-1), 1e-18)
        Q = P[idx]
        tt = np.clip(((Q[:, None, :] - a) * ab).sum(-1) / L2, 0.0, 1.0)
        d = np.sqrt(((Q[:, None, :] - (a + ab * tt[..., None])) ** 2).sum(-1))[:, 0]
        out[idx] = np.minimum(out[idx], d)
    return out


def hug_outline(area, margin, depth, spacing, t):
    """The outline closed by a disc `depth` across, then pushed out by margin: follows bays wider than the
    mountains, bridges narrower ones, so the swept profile cannot cross itself."""
    from .planner import marching_squares, dp_simplify
    from . import ground as G
    if not area.segments:
        return None
    A3, B3 = area.seg_arrays()
    A, B = A3[:, :2], B3[:, :2]
    reach = depth + margin
    pts = np.asarray(area.points, float)
    lo, hi = pts.min(0), pts.max(0)
    cell = max(0.5 * t, float(max(hi - lo).max() + 2 * reach) / 400.0)
    lo = lo - reach - 3 * cell
    hi = hi + reach + 3 * cell
    nx = int((hi[0] - lo[0]) / cell) + 2
    ny = int((hi[1] - lo[1]) / cell) + 2
    gx, gy = np.meshgrid(lo[0] + np.arange(nx) * cell, lo[1] + np.arange(ny) * cell)
    P = np.stack([gx.ravel(), gy.ravel()], 1)
    # distances past reach + 3 cells only need their sign (the contour is at reach): capped there
    d = _seg_dist_near(P, A, B, reach + 3 * cell)
    F1 = np.where(area.inside(P), -d, d) - reach
    big = float(np.abs(F1).max() + 1)
    grid = F1.reshape(ny, nx).copy()
    grid[0, :] = grid[-1, :] = grid[:, 0] = grid[:, -1] = big
    grown = marching_squares(grid, lo[0], lo[1], cell)
    if not grown:
        return None
    sa = np.concatenate([np.asarray(lp, float) for lp in grown])
    sb = np.concatenate([np.roll(np.asarray(lp, float), -1, axis=0) for lp in grown])
    inner = grid.ravel() < 0
    F2 = np.full(len(P), 0.0)
    if depth > 1e-9:
        F2[inner] = depth - _seg_dist_near(P[inner], sa, sb, depth + 3 * cell)
        F2[~inner] = depth + grid.ravel()[~inner]
    else:
        F2 = grid.ravel().copy()
    F2 = F2.reshape(ny, nx)
    F2[0, :] = F2[-1, :] = F2[:, 0] = F2[:, -1] = big
    loops = marching_squares(F2, lo[0], lo[1], cell)
    if not loops:
        return None
    loop = max(loops, key=lambda lp: abs(G.signed_area(lp)))
    loop = _ccw(dp_simplify(loop, 0.2 * t))
    loop = _subdivide(loop, spacing)
    # The grid can round a convex corner a hair inside: such a point moves onto the rim.
    L = np.asarray(loop, float)
    bad = area.inside(L)
    if bad.any():
        for i in np.nonzero(bad)[0]:
            loop[i] = tuple(_nearest_on_rim(L[i], A3, B3)[:2])
    return loop


def _nearest_on_rim(p, A3, B3):
    """The point on the rim segments nearest p in plan (with its height)."""
    ab = B3[:, :2] - A3[:, :2]
    L2 = np.maximum((ab ** 2).sum(1), 1e-18)
    tt = np.clip(((p[:2] - A3[:, :2]) * ab).sum(1) / L2, 0.0, 1.0)
    Q = A3 + (B3 - A3) * tt[:, None]
    d = ((Q[:, :2] - p[:2]) ** 2).sum(1)
    near = d <= d.min() + 1e-10
    i = int(np.argmax(np.where(near, Q[:, 2], -np.inf)))     # ties (a closed mesh's top and bottom): the top
    return Q[i]


def _rim_groups(A3, B3):
    """Rim segment indices grouped by connected rim (segments sharing an end): one group per floor."""
    key = lambda p: (round(float(p[0]), 4), round(float(p[1]), 4), round(float(p[2]), 4))
    parent = list(range(len(A3)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    first = {}
    for i in range(len(A3)):
        for p in (A3[i], B3[i]):
            k = key(p)
            if k in first:
                parent[find(i)] = find(first[k])
            else:
                first[k] = i
    groups = {}
    for i in range(len(A3)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def rim_heights(area, loop, t=1.0):
    """Each guide point's height. On a rim, that rim's height, so the foot meets the area; off it (Distance Out, or
    across a bay between floors) the floors' heights blended by 1 / (distance + half a tile)^3 over each floor's
    nearest point, as Fill Gaps blends its rim. The nearest rim alone jumped where the nearest floor changed (4 tiles
    up between two guide points between floors at different heights) and the range folded through itself there."""
    A3, B3 = area.seg_arrays()
    if not len(A3):
        return [0.0] * len(loop)
    groups = _rim_groups(A3, B3)
    out = []
    for p in loop:
        p = np.asarray(p, float)
        near = []
        for g in groups:
            q = _nearest_on_rim(p, A3[g], B3[g])
            near.append((float(np.hypot(q[0] - p[0], q[1] - p[1])), float(q[2])))
        d0, z0 = min(near)
        if d0 < 0.05 * t:
            out.append(z0)
            continue
        w = [1.0 / (d + 0.5 * t) ** 3 for d, _z in near]
        out.append(sum(wi * z for wi, (_d, z) in zip(w, near)) / sum(w))
    return out


def keep_corners(area, loop, t):
    """Where a side of the traced outline cuts across a corner of the area (Follow the Shape rounds convex corners on
    its half-tile grid), the rim vertex it cut off goes into the outline. The range's foot runs along the sides, so a
    cut corner had the mountain standing on the floor. A side only counts as cutting where it passes 0.02 tile inside
    the area, so a side running along the rim is left alone. An end of the side within half a tile of the corner
    moves onto it instead."""
    if not area.segments:
        return loop
    A3, B3 = area.seg_arrays()
    rim = np.unique(np.round(np.vstack([A3[:, :2], B3[:, :2]]), 6), axis=0)
    loop = [tuple(map(float, p)) for p in loop]
    kept = set()
    for _ in range(2 * len(loop) + 16):
        added = False
        n = len(loop)
        for i in range(n):
            a, b = np.asarray(loop[i]), np.asarray(loop[(i + 1) % n])
            ab = b - a
            L = float(np.hypot(*ab))
            if L < 0.1 * t:
                continue
            out = np.array((ab[1], -ab[0])) / L                   # right of the way round: outward
            samples = a + ab * np.linspace(0.05, 0.95, max(int(L / (0.25 * t)), 3))[:, None] + out * 0.02 * t
            if not area.inside(samples).any():
                continue
            # the rim vertices the side cut off lie outside it (right of it: the outline runs anticlockwise round
            # the area), between its ends; the one furthest out goes in
            rel = rim - a
            along = (rel @ ab) / (L * L)
            right = (ab[1] * rel[:, 0] - ab[0] * rel[:, 1]) / L
            pick = np.nonzero((along > 1e-3) & (along < 1 - 1e-3) & (right > 0.01 * t))[0]
            if not len(pick):
                continue
            k = pick[int(np.argmax(right[pick]))]
            c = (float(rim[k][0]), float(rim[k][1]))
            # an end of the side within half a tile of the corner moves onto it (no guide points a hair apart);
            # one already put on a corner stays
            ends = [j for j in (i, (i + 1) % n) if loop[j] not in kept
                    and math.hypot(loop[j][0] - c[0], loop[j][1] - c[1]) < 0.5 * t]
            if ends:
                j = min(ends, key=lambda j: math.hypot(loop[j][0] - c[0], loop[j][1] - c[1]))
                loop[j] = c
            else:
                loop.insert(i + 1, c)
            kept.add(c)
            added = True
            break
        if not added:
            break
    return loop


def profile_depth(values, t):
    """How far a look's profile reaches out from the guide (scene units): lean, ledge, ridge and back slope."""
    h = values['height'] * t
    lean = math.tan(values['lean']) * h
    return lean * 0.85 + (values['ledge'] + values['ridge'] + values['back']) * t


def look_values(look, height=0.0):
    values = dict(height=6.0, lean=math.radians(7), ledge=1.0, ridge=1.0, back=6.0)
    values.update(spline_shapes.LOOKS.get(look, {}))
    if height:
        values['height'] = height
    return values


# ---------------------------------------------------------------------------
# The guide
# ---------------------------------------------------------------------------

def make_guide(context, name, points, look, height=0.0, seed=0, smooth=False, cyclic=True, origin=None, level_rows=True):
    """A live Mountain guide through world `points` [(x, y, z)]. A closed guide is turned anticlockwise so it
    faces inward; an open one (Add Mountain Range: Open Arc, Line) keeps the order it is given. Sharp (vector)
    handles keep the guide on the outline between points; smooth ones round it (the round shapes of Add Mountain Range). `origin`: where the object's origin goes
    (default: the middle of the points, at the lowest point)."""
    from . import ground as G
    api = core()
    pts = [Vector(p) for p in points]
    if cyclic and G.signed_area([(p.x, p.y) for p in pts]) < 0:
        pts.reverse()
    if origin is None:
        centre = sum(pts, Vector()) / len(pts)
        origin = Vector((centre.x, centre.y, min(p.z for p in pts)))
    origin = Vector(origin)
    data = bpy.data.curves.new(name, 'CURVE')
    data.dimensions = '3D'
    spline = data.splines.new('BEZIER')
    spline.bezier_points.add(len(pts) - 1)
    spline.use_cyclic_u = cyclic
    _fill_spline(spline, [co - origin for co in pts], smooth)
    ob = bpy.data.objects.new(name, data)
    ob.location = origin
    api._link(context, ob)
    api._activate(context, ob)
    spline_shapes.enable(context, ob, 'MOUNTAIN', height=height, look=look)
    s = ob.ps1_spline_shape
    s.side = 'RIGHT'
    s.seed = seed
    # Level Rows: the lower rows run level round the range, over its peaks
    s.level_rows = level_rows
    spline_shapes.sync(ob)
    return ob


def hold_level_rows(context, ob):
    """Level Rows bring a range's lower rows to one height all round, so where its cross-sections nearly touch in plan
    (round a sharp corner of a followed outline) they can meet as a T-junction that rows at different heights kept
    apart. Built that way, the range is checked, and Level Rows are kept only where the range comes out clean: else
    they are turned off (the range exactly as before them) and the returned note says why; '' when they are kept or
    were off."""
    s = ob.ps1_spline_shape
    if not s.level_rows:
        return ''
    from . import mesh_audit
    t = s.tile

    def faults():
        context.view_layer.update()
        graph = context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(ob.evaluated_get(graph), depsgraph=graph)
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            bm.transform(ob.matrix_world)
            found = mesh_audit.audit(bm, t, hidden=True)
        finally:
            bm.free()
            bpy.data.meshes.remove(me)
        from .edit_common import fault_words
        keys = [k for k in mesh_audit.PROBLEM_KEYS if found[k]]
        return fault_words(keys) if keys else ''
    with_rows = faults()
    if not with_rows:
        return ''
    s.level_rows = False
    without = faults()
    if without:
        return (f'; Level Rows left off: round a sharp corner of its outline the range has {without} without them, '
                f'and {with_rows} with them. Smooth Hull avoids both')
    return (f'; Level Rows left off: round a sharp corner of the outline the level rows would meet ({with_rows}). '
            f'Smooth Hull keeps them, or turn them on in the guide\'s settings to see')


def _fill_spline(spline, local, smooth):
    """Put the points first and the handle types after, so smooth (auto) handles see every neighbour."""
    for point, co in zip(spline.bezier_points, local):
        point.co = co
        point.radius = 1.0
        point.select_control_point = point.select_left_handle = point.select_right_handle = False
    for point in spline.bezier_points:
        point.handle_left_type = point.handle_right_type = 'AUTO' if smooth else 'VECTOR'


class PS1_OT_mountains_around(bpy.types.Operator):
    """Surround the selection with a live mountain range: selected objects in Object Mode, or the selected faces
in mesh Edit Mode. Its front faces the area and the peaks rise away from it; every value stays editable"""
    bl_idname = 'ps1.mountains_around'
    bl_label = 'Mountains around Selection'
    bl_options = {'REGISTER', 'UNDO'}

    style: EnumProperty(name='Style', items=STYLES, default='MIXED',
                        description='A starting look for the range; all its values stay editable on the guide')
    outline: EnumProperty(name='Outline', items=OUTLINES, default='HULL')
    margin: FloatProperty(name='Distance Out (tiles)', default=0.0, min=0.0, max=200.0,
                          description='0: the mountains rise from the rim. More leaves flat ground between (Backdrop Hills round a '
                                      'level: about 5)')
    height: FloatProperty(name='Height (tiles)', default=0.0, min=0.0, max=200.0,
                          description="0: the style's own height")
    seed: IntProperty(name='Seed', default=0, min=0, max=1000000,
                      description='Another set of peaks; the same seed always gives the same range')
    point_spacing: FloatProperty(name='Point Spacing (tiles)', default=3.0, min=0.5, max=50.0,
                                 description='Distance between guide points (the surface has its own rings)')
    level_rows: BoolProperty(name='Level Rows', default=True,
                             description='The lower half of the rows runs level all the way round, over the peaks too, '
                                         'so textures layered up the slopes line up (Level Below on the guide sets how '
                                         'much); the rows above rise into the peaks. Off: every row rises and falls '
                                         'with the peaks')

    @classmethod
    def poll(cls, context):
        if context.mode == 'EDIT_MESH':
            return True
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode (select the floor, ground or curves) or mesh Edit Mode (select faces)')
            return False
        if not context.selected_objects:
            cls.poll_message_set('Select the floor, ground or curves to surround with mountains')
            return False
        return True

    def execute(self, context):
        api = core()
        t = api.tile_size(context)
        if context.mode == 'EDIT_MESH':
            area = area_from_faces(context)
            what = 'the selected faces'
            if not area.triangles:
                self.report({'WARNING'}, 'No faces are selected. In Face Select (3), select the floor faces to surround')
                return {'CANCELLED'}
        else:
            obs = [o for o in context.selected_objects if o.type in {'MESH', 'CURVE'} and not spline_shapes.is_shape(o)]
            if not obs:
                self.report({'WARNING'}, 'None of the selected objects is a mesh or plain curve to surround (wall, cliff and mountain '
                                         'guides are skipped). Select the floor, ground or curves')
                return {'CANCELLED'}
            area = area_from_objects(context, obs)
            what = obs[0].name if len(obs) == 1 else f'{len(obs)} objects'
        if len(area.points) < 3 or not area.segments:
            self.report({'WARNING'}, 'The selection has no outline to surround: it needs faces, edges or a curve with at least '
                                     'three points')
            return {'CANCELLED'}
        values = look_values(self.style, self.height)
        spacing = self.point_spacing * t
        if self.outline == 'HULL':
            loop = hull_outline(area, self.margin * t, spacing, even=True)
        else:
            # a little deeper than the profile: rings that only just meet behind a bay would touch
            loop = hug_outline(area, self.margin * t, 1.2 * profile_depth(values, t) + t, spacing, t)
        if not loop or len(loop) < 3:
            self.report({'WARNING'}, "Couldn't trace an outline round the selection. Try the other Outline setting, "
                                     "or change Distance Out")
            return {'CANCELLED'}
        if self.outline == 'HUG':
            loop = keep_corners(area, loop, t)
        zs = rim_heights(area, loop, t)
        api._to_object_mode(context)
        with BuildSession(context) as session:
            ob = make_guide(context, 'Mountain Range', [(x, y, z) for (x, y), z in zip(loop, zs)], self.style,
                            self.height, self.seed, level_rows=self.level_rows)
            held = hold_level_rows(context, ob)
            session.commit()
        name = dict((k, n) for k, n, _ in STYLES)[self.style]
        self.report({'WARNING'} if held else {'INFO'},
                    f'{name} round {what}: {len(loop)} guide points. Tab edits the points; Mountain Style, heights and '
                    f'peaks are in Edit Mode Workshop{held}')
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Add Mountain Range: a range from nothing, at the cursor, like adding a primitive
# ---------------------------------------------------------------------------

SHAPES = [('RING', 'Ring', 'A full circle round the cursor'),
          ('OVAL', 'Oval', 'An ellipse, Width by Depth, round the cursor'),
          ('ARC', 'Open Arc', 'Part of a ring, centred behind the cursor (+Y): a range along one side'),
          ('LINE', 'Line', 'A straight range through the cursor, along X')]
FACINGS = [('INWARD', 'Inward', 'The steep front faces the centre and the slopes run away from it: mountains '
                                'round a level. A Line faces -Y (the Front view)'),
           ('OUTWARD', 'Outward', 'The steep front faces out and the slopes run in towards the middle: a '
                                  'mountain island. A Line faces +Y')]


def shape_outline(shape, radius, width, depth, arc, spacing, count=0):
    """([(x, y)] guide points about the centre, closed). Ring and Oval are spaced evenly by length (a closed
    guide gets a whole number of peaks from the generator, so the loop has no seam); an Open Arc runs
    anticlockwise round the centre, centred on +Y; a Line runs from +X to -X, so Terrain Extends: Right puts
    its slopes on +Y and its front faces -Y."""
    spacing = max(spacing, 1e-6)
    if shape in ('RING', 'OVAL'):
        a, b = (radius, radius) if shape == 'RING' else (0.5 * width, 0.5 * depth)
        th = np.linspace(0.0, math.tau, 2881)
        P = np.stack([a * np.cos(th), b * np.sin(th)], 1)
        cum = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))])
        # a closed guide needs three points: on one it built nothing, on two a range folded flat on itself
        n = max(count, 3) if count else max(int(math.ceil(cum[-1] / spacing - 1e-6)), 8)
        at = np.interp(np.arange(n) * cum[-1] / n, cum, th)
        return [(a * math.cos(t), b * math.sin(t)) for t in at], True
    if shape == 'ARC':
        n = count or max(int(math.ceil(radius * arc / spacing - 1e-6)) + 1, 3)
        n = max(n, 2)
        return [(radius * math.cos(math.pi / 2 - arc / 2 + arc * k / (n - 1)),
                 radius * math.sin(math.pi / 2 - arc / 2 + arc * k / (n - 1))) for k in range(n)], False
    n = max(count or int(math.ceil(width / spacing - 1e-6)) + 1, 2)
    return [(0.5 * width - width * k / (n - 1), 0.0) for k in range(n)], False


def tightest_bend(shape, radius, width, depth):
    """The smallest radius of curvature of the outline (inf for a Line): how far in a profile can reach."""
    if shape in ('RING', 'ARC'):
        return radius
    if shape == 'OVAL':
        a, b = 0.5 * width, 0.5 * depth
        return min(a, b) ** 2 / max(a, b, 1e-9)
    return math.inf


class PS1_OT_mountain_range_add(bpy.types.Operator):
    """Add a live mountain range at the 3D cursor: a ring, oval, open arc or line of irregular peaks, no selection
needed. G, S and R move it like any object; Tab edits its points; every value stays editable"""
    bl_idname = 'ps1.mountain_range_add'
    bl_label = 'Add Mountain Range'
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(name='Shape', items=SHAPES, default='RING')
    radius: FloatProperty(name='Radius (tiles)', default=16.0, min=2.0, max=1000.0,
                          description='From the centre to the foot of the mountains (Ring and Open Arc)')
    width: FloatProperty(name='Width (tiles)', default=40.0, min=2.0, max=2000.0,
                         description='Across X at the foot (Oval); the length of a Line')
    depth: FloatProperty(name='Depth (tiles)', default=28.0, min=2.0, max=2000.0,
                         description='Across Y at the foot (Oval)')
    arc: FloatProperty(name='Arc Angle', subtype='ANGLE', default=math.pi, min=math.radians(20),
                       max=math.radians(330), description='How much of a ring the Open Arc covers')
    rotation: FloatProperty(name='Turn', subtype='ANGLE', default=0.0, min=-math.tau, max=math.tau,
                            description='Turn the outline about the centre (the object itself stays square)')
    facing: EnumProperty(name='Facing', items=FACINGS, default='INWARD')
    style: EnumProperty(name='Mountain Style', items=STYLES, default='MIXED',
                        description='A starting look for the range; all its values stay editable on the guide')
    height: FloatProperty(name='Height (tiles)', default=0.0, min=0.0, max=200.0,
                          description="0: the style's own height")
    seed: IntProperty(name='Seed', default=0, min=0, max=1000000,
                      description='Another set of peaks; the same seed always gives the same range')
    point_count: IntProperty(name='Points', default=0, min=0, max=500,
                             description='Guide points to edit with Tab. 0: from Point Spacing')
    point_spacing: FloatProperty(name='Point Spacing (tiles)', default=4.0, min=0.5, max=100.0,
                                 description='Distance between guide points when Points is 0 (the surface has '
                                             'its own rings)')

    @classmethod
    def poll(cls, context):
        if context.mode in {'OBJECT', 'EDIT_MESH', 'EDIT_CURVE'}:
            return True
        cls.poll_message_set('Works in Object Mode or Edit Mode: switch with the mode menu at the top left of the viewport')
        return False

    def draw(self, context):
        lay = self.layout
        lay.use_property_split = True
        lay.prop(self, 'shape')
        if self.shape in ('RING', 'ARC'):
            lay.prop(self, 'radius')
        if self.shape == 'OVAL':
            lay.prop(self, 'width')
            lay.prop(self, 'depth')
        if self.shape == 'LINE':
            lay.prop(self, 'width', text='Length (tiles)')
        if self.shape == 'ARC':
            lay.prop(self, 'arc')
        if self.shape != 'RING':
            lay.prop(self, 'rotation')
        lay.prop(self, 'facing')
        lay.prop(self, 'style')
        lay.prop(self, 'height')
        lay.prop(self, 'seed')
        lay.prop(self, 'point_count')
        sub = lay.row()
        sub.active = self.point_count == 0
        sub.prop(self, 'point_spacing')

    def execute(self, context):
        api = core()
        t = api.tile_size(context)
        cur = context.scene.cursor.location
        # the centre on the tile lattice, so a ring round a tile-aligned level sits evenly
        centre = Vector((round(cur.x / t) * t, round(cur.y / t) * t, cur.z))
        values = look_values(self.style, self.height)
        radius, width, depth = self.radius * t, self.width * t, self.depth * t
        back = None
        if self.facing == 'OUTWARD' and self.shape != 'LINE':
            # An island's slopes run inwards. A closed island's back slope reaches in towards the middle; an Open
            # Arc's only shortens when it would cross. Both stop where the rings, which close in as they go, are
            # still at least 0.3 tiles apart (closer, they make slivers and T-junctions), and 1.5 tiles short of
            # the tightest bend at least, so they never cross. The middle stays open, like any back slope.
            bend = tightest_bend(self.shape, radius, width, depth)
            reach = bend - max(1.5 * t, 0.3 * bend / max(values.get('segment_length', 1.0), 0.25))
            lean = math.tan(values['lean']) * values['height'] * t
            front = lean * 0.85 + (values['ledge'] + values['ridge']) * t
            if self.shape != 'ARC' or profile_depth(values, t) > reach:
                back = (reach - front) / t
                if back < 0.5:
                    need = (front + 2.0 * t) / t
                    self.report({'WARNING'}, f'Too small for an island in this style: give it a radius (or the '
                                             f'narrow side half-width) of at least {math.ceil(need)} tiles')
                    return {'CANCELLED'}
        loop, closed = shape_outline(self.shape, radius, width, depth, self.arc, self.point_spacing * t,
                                     self.point_count)
        c, s_ = math.cos(self.rotation), math.sin(self.rotation)
        pts = [(centre.x + x * c - y * s_, centre.y + x * s_ + y * c, centre.z) for x, y in loop]
        api._to_object_mode(context)
        with BuildSession(context) as session:
            ob = make_guide(context, 'Mountain Range', pts, self.style, self.height, self.seed,
                            smooth=self.shape != 'LINE', cyclic=closed, origin=centre)
            st = ob.ps1_spline_shape
            if self.facing == 'OUTWARD':
                st.side = 'LEFT'
            if back is not None:
                st.back = max(back, 0.5)
            spline_shapes.sync(ob)
            held = hold_level_rows(context, ob)
            session.commit()
        name = dict((k, n) for k, n, _ in STYLES)[self.style]
        shape = dict((k, n) for k, n, _ in SHAPES)[self.shape]
        extra = (f' Back Slope {max(back, 0.5):.1f} tiles, in towards the middle (it stays open there: fill it '
                 'with ground or a peak if it is seen from above).' if back is not None else '')
        self.report({'WARNING'} if held else {'INFO'},
                    f'{name}: {shape.lower()}, {len(loop)} guide points. G/S/R move it; Tab edits the '
                    f'points; F9 changes the shape now.{extra}{held}')
        return {'FINISHED'}


def _range_guide(ob):
    return (ob is not None and ob.type == 'CURVE' and spline_shapes.is_shape(ob)
            and ob.ps1_spline_shape.kind == 'MOUNTAIN' and len(ob.data.splines) > 0)


class PS1_OT_mountain_range_fit(bpy.types.Operator):
    """Re-fit the active mountain range round the other selected objects (a floor, ground, curves), keeping its
style, heights and seed. Its front turns to face them"""
    bl_idname = 'ps1.mountain_range_fit'
    bl_label = 'Fit Range to Selection'
    bl_options = {'REGISTER', 'UNDO'}

    outline: EnumProperty(name='Outline', items=OUTLINES, default='HULL')
    margin: FloatProperty(name='Distance Out (tiles)', default=0.0, min=0.0, max=200.0,
                          description='0: the mountains rise from the rim. More leaves flat ground between')
    point_spacing: FloatProperty(name='Point Spacing (tiles)', default=3.0, min=0.5, max=50.0,
                                 description='Distance between guide points (the surface has its own rings)')

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
            return False
        if not _range_guide(ob):
            cls.poll_message_set('Select the floor or ground to fit to, then Shift-click the mountain range so it is '
                                 'active (last)')
            return False
        if not any(o is not ob and o.type in {'MESH', 'CURVE'} for o in context.selected_objects):
            cls.poll_message_set('Also select the floor or ground to fit the range to (Shift-click it, then the range '
                                 'again so the range stays active)')
            return False
        return True

    def execute(self, context):
        api = core()
        t = api.tile_size(context)
        ob = context.active_object
        obs = [o for o in context.selected_objects if o is not ob and o.type in {'MESH', 'CURVE'}
               and not spline_shapes.is_shape(o)]
        if not obs:
            self.report({'WARNING'}, 'Nothing to fit to: wall, cliff and mountain guides are skipped. Select the floor or ground '
                                     'to fit to, then the range last (active)')
            return {'CANCELLED'}
        area = area_from_objects(context, obs)
        if len(area.points) < 3 or not area.segments:
            self.report({'WARNING'}, 'The selection has no outline to fit to: it needs faces, edges or a curve with at least '
                                     'three points')
            return {'CANCELLED'}
        st = ob.ps1_spline_shape
        values = dict(height=st.height, lean=st.lean, ledge=st.ledge, ridge=st.ridge, back=st.back)
        spacing = self.point_spacing * t
        if self.outline == 'HULL':
            loop = hull_outline(area, self.margin * t, spacing, even=True)
        else:
            loop = hug_outline(area, self.margin * t, 1.2 * profile_depth(values, t) + t, spacing, t)
        if not loop or len(loop) < 3:
            self.report({'WARNING'}, "Couldn't trace an outline round the selection. Try the other Outline setting, "
                                     "or change Distance Out")
            return {'CANCELLED'}
        loop = _ccw(loop)
        if self.outline == 'HUG':
            loop = keep_corners(area, loop, t)
        zs = rim_heights(area, loop, t)
        with BuildSession(context) as session:
            if ob.data.users > 1:
                ob.data = ob.data.copy()          # a linked duplicate keeps its own outline
            data = ob.data
            data.splines.clear()
            spline = data.splines.new('BEZIER')
            spline.bezier_points.add(len(loop) - 1)
            spline.use_cyclic_u = True
            inv = ob.matrix_world.inverted()
            _fill_spline(spline, [inv @ Vector((x, y, z)) for (x, y), z in zip(loop, zs)], False)
            st.side = 'RIGHT'
            spline_shapes.sync(ob)
            session.commit()
        what = obs[0].name if len(obs) == 1 else f'{len(obs)} objects'
        self.report({'INFO'}, f'{ob.name} fitted round {what}: {len(loop)} guide points, style and seed kept')
        return {'FINISHED'}


CLASSES = (PS1_OT_mountains_around, PS1_OT_mountain_range_add, PS1_OT_mountain_range_fit)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
