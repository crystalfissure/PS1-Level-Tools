# SPDX-License-Identifier: GPL-3.0-or-later
"""Fill Gaps.

The Level Planner's "Between Areas" fill without a plan. Select the floor faces you want to keep;
the gaps between them (and a ring round them) are filled the way Rooms & Walls fills the space
between plan areas: carved Rock, separate Peaks, Ground Below (plinths on a lawn) or a Drop
(floating floors on cliffs). Looks set those choices in one go; Custom opens every value.

* The selection is painted onto the same kind of LABEL MAP rooms.py paints: each connected patch
  of selected faces is one class, the space round them is ROCK, everything further out is the
  level's edge (a cliff down to a base height, or an open edge).
* The rock's rim follows the floors round it: at any point it is a weighted average of the
  heights of the nearest floor edges (weight 1 / (distance + 2 tiles)^3, as the planner does),
  plus Rock Above Floors, plus Rim Variation noise. Inside the rim it rises by Peaks; the Peaks
  fill splits it into separate lathed rocks (rooms._split_peaks).
* partition.build turns the map into one coursed wall per height change and quad-filled tops.
  While it runs, the boundary chains it traces round your floors are swapped for your floors'
  REAL outlines, so the foot (or top) of every wall IS your boundary: the new faces share your
  vertices and nothing is cut into the faces you selected.

The selected faces themselves are never moved, cut or deleted.
"""
import math
from types import SimpleNamespace

import bmesh
import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector, kdtree

from . import contract
from . import edit_common as E
from . import ground as G
from . import kits
from . import partition as PT
from . import planner as pl
from . import rooms


# ---------------------------------------------------------------------------
# The selection: floors to keep
# ---------------------------------------------------------------------------

def floor_patches(bm, matrix):
    """Connected patches of selected faces -> [dict(verts, xy (M,2), z (M,), area)], outer outlines only,
    counter-clockwise from above, in world space."""
    faces = E.selected_faces(bm)
    if not faces:
        raise E.Refuse('Select the floor faces to keep first (Face Select, 3)')
    m3 = E.normal_matrix(matrix)
    # walls in the selection are left out: a floor is anything that faces up (or down) more than sideways
    faces = [f for f in faces if abs((m3 @ f.normal).normalized().z) >= 0.3 or (m3 @ f.normal).length < 1e-12]
    if not faces:
        raise E.Refuse('The selection is all walls: select the floor faces to keep (their walls can stay selected)')
    region = set(faces)
    seen, comps = set(), []
    for f in faces:
        if f in seen:
            continue
        stack, comp = [f], []
        seen.add(f)
        while stack:
            g = stack.pop()
            comp.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h in region and h not in seen:
                        seen.add(h)
                        stack.append(h)
        comps.append(comp)
    out = []
    for comp in comps:
        loops = E.region_boundary_loops(comp)
        if not loops:
            continue
        best = None
        for verts, _edges in loops:
            co = [matrix @ v.co for v in verts]
            xy = np.asarray([(c.x, c.y) for c in co], float)
            a = G.signed_area([tuple(p) for p in xy])
            if best is None or abs(a) > abs(best[3]):
                best = (verts, xy, np.asarray([c.z for c in co], float), a)
        verts, xy, z, a = best
        if a < 0:                                    # counter-clockwise from above
            # region_boundary_loops starts at the lowest vertex index. Keep that start when
            # reversing a mirrored/down-facing outline: partition uses it for wall UVs and strata.
            verts = verts[:1] + verts[:0:-1]
            xy, z = np.roll(xy[::-1], 1, axis=0).copy(), np.roll(z[::-1], 1).copy()
        if G.self_crosses([tuple(p) for p in xy]):
            raise E.Refuse("A selected patch's outline crosses itself seen from above (an overhang or a "
                           "bridge over its own floor). Select patches that don't overlap in plan")
        out.append(dict(verts=list(verts), xy=xy, z=z, area=abs(a)))
    if not out:
        raise E.Refuse('The selection has no outline: select patches of faces, not a closed shell')
    for i in range(len(out)):
        for j in range(i + 1, len(out)):
            A = [tuple(p) for p in out[i]['xy']]
            B = [tuple(p) for p in out[j]['xy']]
            if G.loops_cross(A, B) or G.point_in_poly(B[0], A) or G.point_in_poly(A[0], B):
                raise E.Refuse('Two selected floors overlap seen from above (one over the other). Fill Gaps works '
                               'in plan: fill each level separately')
    return out


class _Bulk:
    """The mesh's vertices and faces as arrays, read once (bm.to_mesh into a scratch mesh and foreach_get: a Python loop
    over a 27,600-face level's faces was most of Fill Gaps' time, though only the few near the fill matter)."""

    def __init__(self, bm, matrix):
        from . import mesh_audit
        with E.scratch_mesh() as me:
            bm.to_mesh(me)
            nf = len(me.polygons)
            # through the attributes (mesh_audit.mesh_arrays): MeshLoop.vertex_index and the like are read an item
            # at a time, a hundred times slower
            co, loops, starts, counts, flags, hidden, vflags, vhidden = mesh_audit.mesh_arrays(
                me, 'co', 'corner_verts', 'starts', 'lens', 'face_select', 'face_hide', 'vert_select', 'vert_hide')
            m = np.array(matrix)
            self.co = co.astype(np.float64).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
            self.loops = loops.astype(np.int64)
            self.starts = starts.astype(np.int64)
            self.counts = counts.astype(np.int64)
            self.unselected = ~flags & ~hidden              # the faces a fill keeps clear of
            normal = np.empty(nf * 3)
            me.polygon_normals.foreach_get('vector', normal)
            self.normal = normal.reshape(-1, 3) @ np.array(E.normal_matrix(matrix)).T
            self.vert_free = ~vflags & ~vhidden
        self.corners = self.co[self.loops]


def unselected_mask(bm, matrix, lo, cell, nx, ny, clearance, keep, z_lo=-math.inf, z_hi=math.inf, footprint=False,
                    bulk=None):
    """(ny, nx) bool: grid cells under the mesh's unselected visible faces, grown by `clearance`; with `footprint`,
    (that, the cells under the faces themselves).
    Faces that only touch the edge of a selected floor (sharing its outline) still count: the fill must not
    bury a path that carries on from a floor."""
    mask = np.zeros((ny, nx), dtype=bool)
    b = bulk or _Bulk(bm, matrix)
    if len(b.starts):
        fmin = np.minimum.reduceat(b.corners, b.starts, axis=0)
        fmax = np.maximum.reduceat(b.corners, b.starts, axis=0)
        length = np.linalg.norm(b.normal, axis=1)
        wall = (length > 1e-12) & (np.abs(b.normal[:, 2]) < 0.3 * np.maximum(length, 1e-300))
        w = wall.astype(np.int64)
        # cells as the per-face loop had them: int() truncates towards zero
        j0 = np.maximum(0, np.trunc((fmin[:, 0] - lo[0]) / cell).astype(np.int64) - w)
        j1 = np.minimum(nx - 1, np.trunc((fmax[:, 0] - lo[0]) / cell).astype(np.int64) + 1)
        i0 = np.maximum(0, np.trunc((fmin[:, 1] - lo[1]) / cell).astype(np.int64) - w)
        i1 = np.minimum(ny - 1, np.trunc((fmax[:, 1] - lo[1]) / cell).astype(np.int64) + 1)
        near = (b.unselected & (fmax[:, 2] >= z_lo) & (fmin[:, 2] <= z_hi) & (j1 >= j0) & (i1 >= i0))
        for k in np.flatnonzero(near):
            outline = b.corners[b.starts[k]:b.starts[k] + b.counts[k], :2]
            J, I = np.meshgrid(np.arange(j0[k], j1[k] + 1), np.arange(i0[k], i1[k] + 1))
            P = np.stack([lo[0] + (J.ravel() + 0.5) * cell, lo[1] + (I.ravel() + 0.5) * cell], 1)
            ins = G.points_in_poly(P, [tuple(c) for c in outline.tolist()])
            if wall[k]:
                # A vertical wall projects to a line. Mark cells touching that line too,
                # otherwise a new cliff can share the occupied foot of a room wall.
                ins |= pl._seg_dist(P, outline, np.roll(outline, -1, axis=0)) <= cell * math.sqrt(0.5)
            mask[I.ravel()[ins], J.ravel()[ins]] = True
    under = mask.copy() if footprint else None
    if clearance > 0 and mask.any():
        mask = rooms._dilate(mask, max(1, int(round(clearance / cell))))
    return (mask, under) if footprint else mask


def _ground_foot(bm, matrix, z_lo, z_hi, below, bulk=None, spots=True, stacked=None):
    """(x, y) -> where a cliff into the area kept clear of unselected faces stops: `below` under the lowest unselected
    vertex at the three spots nearest in plan (a cliff dropping a fixed Rock Above + Drop went on far under the
    ground beside it). None when the mesh has no unselected vertex in the fill's height range. `spots` False: under
    the lowest of the three vertices nearest in plan, as before (beside a wall, three up its column: a held try,
    `_hold_faults`). `stacked` (a list) is told whether any two vertices stood on one spot."""
    b = bulk or _Bulk(bm, matrix)
    seen = np.zeros(len(b.co), dtype=bool)          # a vertex of some visible unselected face
    seen[b.loops[np.repeat(b.unselected, b.counts)]] = True
    z = b.co[:, 2]
    co = b.co[b.vert_free & seen & (z >= z_lo) & (z <= z_hi)]
    if not len(co):
        return None
    # one point for each spot in plan, the lowest: a wall's column of vertices stands on one spot, and the three
    # nearest could all be up the wall (the cliff into the gap behind a room's wall stopped part way down it, not under
    # the ground). Kept in mesh order, so a mesh with no two vertices on one spot gives the same tree as before
    xy = np.round(co[:, :2], 5)
    order = np.lexsort((co[:, 2], xy[:, 1], xy[:, 0]))
    first = np.ones(len(order), dtype=bool)
    first[1:] = np.any(xy[order][1:] != xy[order][:-1], axis=1)
    if stacked is not None:
        stacked.append(not first.all())
    pts = [Vector(c) for c in (co[np.sort(order[first])] if spots else co).tolist()]
    tree = kdtree.KDTree(len(pts))
    for i, co in enumerate(pts):
        tree.insert((co.x, co.y, 0.0), i)
    tree.balance()

    def foot(p):
        return min(pts[i].z for _co, i, _d in tree.find_n((float(p[0]), float(p[1]), 0.0), 3)) - below
    return foot


# ---------------------------------------------------------------------------
# Chains: the traced outline of a floor becomes the floor's real outline
# ---------------------------------------------------------------------------

def _route_ends(L, path, step, a, b):
    """The route's end vertices a chain from `a` to `b` along outline L must pass through: ([L[path[0]]] or [],
    [L[path[-1]]] or []). A chain's end that snapped to no vertex (a junction part way along an edge) has the nearest
    vertex behind it or ahead of it; one ahead, between the two ends, is a corner the wall turns at. Left out, the wall
    cut across the floor's corner (seed 2 case 95 of the builder sweep at defaults: an edge on three faces)."""
    M = len(L)

    def seg(q, u, v):
        return float(pl._seg_dist(np.asarray([q], float), np.asarray([u], float), np.asarray([v], float))[0])

    def off(q, v):
        return np.hypot(*(v - q)) > 1e-6
    if len(path) == 1:
        # both ends beside one vertex: through it when they lie on its two sides
        v, u, w = L[path[0]], L[(path[0] - 1) % M], L[(path[0] + 1) % M]
        if off(a, v) and off(b, v) and (seg(a, u, v) < seg(a, v, w)) != (seg(b, u, v) < seg(b, v, w)):
            return [v], []
        return [], []
    head = tail = []
    v, u, w = L[path[0]], L[(path[0] - step) % M], L[path[1]]
    if off(a, v) and seg(a, u, v) < seg(a, v, w):
        head = [v]
    v, u, w = L[path[-1]], L[path[-2]], L[(path[-1] + step) % M]
    if off(b, v) and seg(b, v, w) < seg(b, u, v):
        tail = [v]
    return head, tail


class _RealOutlines:
    """Stands in for partition._shape_chain while partition.build runs."""

    def __init__(self, patches, cell, original):
        self.loops = [p['xy'] for p in patches]
        self.allv = np.concatenate(self.loops)
        self.tol = 1.75 * cell
        self.orig = original
        self.replaced = 0
        self.snapped_ends = 0

    def _near_loop(self, P):
        for k, L in enumerate(self.loops):
            if len(P) and pl._seg_dist(P, L, np.roll(L, -1, axis=0)).max() <= self.tol:
                return k
        return None

    def _snap(self, q):
        d = np.hypot(self.allv[:, 0] - q[0], self.allv[:, 1] - q[1])
        i = int(np.argmin(d))
        if d[i] <= self.tol:
            self.snapped_ends += 1
            return self.allv[i].copy()
        return np.asarray(q, float)

    def __call__(self, P, closed, spacing, tol, smooth=True):
        P = np.asarray(P, float)
        if closed:
            k = self._near_loop(P)
            if k is None:
                return self.orig(P, closed, spacing, tol, smooth)
            L = self.loops[k]
            same = (G.signed_area([tuple(p) for p in P]) > 0) == (G.signed_area([tuple(p) for p in L]) > 0)
            self.replaced += 1
            return [(float(x), float(y)) for x, y in (L if same else L[::-1])]
        # an open chain runs junction to junction: its ends move onto real vertices (the same way for
        # every chain that shares the junction, so neighbouring walls still meet)
        Q = P.copy()
        Q[0], Q[-1] = self._snap(P[0]), self._snap(P[-1])
        if np.hypot(*(Q[0] - Q[-1])) < 1e-9:
            return self.orig(P, closed, spacing, tol, smooth)
        k = self._near_loop(Q)
        if k is None:
            return self.orig(Q, closed, spacing, tol, smooth)
        L = self.loops[k]
        M = len(L)

        def nearest(q):
            return int(np.argmin(np.hypot(L[:, 0] - q[0], L[:, 1] - q[1])))
        i0, i1 = nearest(Q[0]), nearest(Q[-1])
        fwd = [(i0 + s) % M for s in range((i1 - i0) % M + 1)]
        back = [(i0 - s) % M for s in range((i0 - i1) % M + 1)]
        # Both routes contain the end vertices. On a single exposed edge the trace's
        # midpoint can be nearest an end, so test which route its segments follow.
        mid = (P[(len(P) - 1) // 2] + P[len(P) // 2]) * 0.5
        im = nearest(mid)
        if im in (i0, i1) and i0 != i1:
            def trace_error(route):
                points = L[route]
                samples = (P[:-1] + P[1:]) * 0.5
                return pl._seg_dist(samples, points[:-1], points[1:]).mean()
            path = min((fwd, back), key=trace_error)
        else:
            path = fwd if im in fwd else back
        head, tail = _route_ends(L, path, 1 if path is fwd else -1, Q[0], Q[-1])
        inner = head + [L[i] for i in path[1:-1]] + tail
        out = [Q[0]] + [p for p in inner if min(np.hypot(*(p - Q[0])), np.hypot(*(p - Q[-1]))) > 1e-6] + [Q[-1]]
        self.replaced += 1
        return [(float(x), float(y)) for x, y in out]


# ---------------------------------------------------------------------------
# The fill
# ---------------------------------------------------------------------------

def _box_cut(bm, matrix, box):
    """The faces reaching into `box` ((x0, y0), (x1, y1), world) as (keep, cut). keep: a bool a face, or None when
    every face reaches in. cut: (work, vertex map, edge map, face map), a new bmesh built from the mesh's arrays with
    what bmesh.ops.delete(context='FACES') of every other face keeps (the box's faces, and every edge and vertex not
    only on deleted faces, loose ones included) in the same order, each map a list of the mesh's own indices; None
    when keep is None, when anything is hidden (the audit reads hide flags) or when a face cannot be rebuilt, and the
    caller cuts a copy instead (bm.copy, an index layer and that delete took 0.2 s of each 0.25 s audit at 105,000
    faces; this takes a quarter of the time)."""
    from . import mesh_audit as A
    with E.scratch_mesh() as me:
        bm.to_mesh(me)
        co, cv, ce, ev, starts, lens, vh, eh, fh = A.mesh_arrays(
            me, 'co', 'corner_verts', 'corner_edges', 'edge_verts', 'starts', 'lens', 'vert_hide', 'edge_hide',
            'face_hide')
    if not len(starts):
        return None, None
    m = np.array(matrix)
    st = starts.astype(np.int64)
    corners = (co.astype(np.float64).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3])[cv.astype(np.int64)]     # as _Bulk
    lo, hi = np.asarray(box[0]), np.asarray(box[1])
    fmin = np.minimum.reduceat(corners[:, :2], st, axis=0)
    fmax = np.maximum.reduceat(corners[:, :2], st, axis=0)
    keep = np.all(fmax >= lo, axis=1) & np.all(fmin <= hi, axis=1)
    if keep.all():
        return None, None
    if vh.any() or eh.any() or fh.any():
        return keep, None
    nv, nf = len(co) // 3, len(st)
    gone = ~keep[np.repeat(np.arange(nf), lens)]            # each corner: on a face the cut leaves out
    vgone = np.zeros(nv, bool)
    egone = np.zeros(len(ev) // 2, bool)
    vgone[cv[gone]] = True                                  # as the delete: what those faces use goes...
    egone[ce[gone]] = True
    vgone[cv[~gone]] = False                                # ...unless a kept face uses it too
    egone[ce[~gone]] = False
    ev = ev.reshape(-1, 2)
    vgone[ev[~egone].ravel()] = False                       # or a kept edge
    vmap, emap, fmap = np.flatnonzero(~vgone), np.flatnonzero(~egone), np.flatnonzero(keep)
    new_v = np.full(nv, -1, np.int64)
    new_v[vmap] = np.arange(len(vmap))
    work = bmesh.new()
    try:
        wv = [work.verts.new(p) for p in co.reshape(-1, 3)[vmap].tolist()]
        for a, b in new_v[ev[emap]].tolist():
            work.edges.new((wv[a], wv[b]))
        cvn = new_v[cv].tolist()
        for f, s, n in zip(fmap.tolist(), st[fmap].tolist(), lens[fmap].tolist()):
            work.faces.new([wv[i] for i in cvn[s:s + n]])
    except ValueError:
        work.free()
        return keep, None
    return keep, (work, vmap.tolist(), emap.tolist(), fmap.tolist())


def _fill_faults(bm, matrix, tile, water=(), box=None):
    """Keep offender identities, not counts: old defects cannot hide a new one. `box` ((x0, y0), (x1, y1), world):
    audit only the faces reaching into it (a cut-down copy; Fill Gaps passes the fill grid grown by a margin, which
    every face it adds or changes lies inside, before and after: the whole of a 27,600-face level took 0.7 s a time)."""
    from . import mesh_audit as A
    water = set(water)
    keep, cut = _box_cut(bm, matrix, box) if box is not None else (None, None)
    work = bm.copy() if cut is None else cut[0]
    try:
        index = None
        if cut is None and keep is not None:
            # the copy keeps the mesh's order: carry each element's index in it through the cut
            index = [seq.layers.int.new('~ps1 index') for seq in (work.verts, work.edges, work.faces)]
            for seq, layer in zip((work.verts, work.edges, work.faces), index):
                for i, el in enumerate(seq):
                    el[layer] = i
            work.faces.ensure_lookup_table()
            bmesh.ops.delete(work, geom=[work.faces[i] for i in np.flatnonzero(~keep)], context='FACES')
        # facing as Blender shows it, mirrored objects included
        A.to_world(work, matrix)
        work.normal_update()
        for seq in (work.verts, work.edges, work.faces):
            seq.ensure_lookup_table()
            seq.index_update()
        fs = list(bm.faces)
        vs, es = list(bm.verts), list(bm.edges)
        seqs = {key: vs if key == 'tees' else es if key.endswith('_edges') else fs for key in A.PROBLEM_KEYS}
        if cut is not None:
            vo, eo, fo = (m.__getitem__ for m in cut[1:])
        elif index is None:
            vo = eo = fo = lambda i: i
        else:
            vo = lambda i: work.verts[i][index[0]]
            eo = lambda i: work.edges[i][index[1]]
            fo = lambda i: work.faces[i][index[2]]
        transparent = {i for i, f in enumerate(fs) if f in water}
        r = A.audit(work, tile, skip=lambda f: fo(f.index) in transparent, contacts=True)
        orig = {'tees': vo}
        faults = {key: {seqs[key][orig.get(key, eo if key.endswith('_edges') else fo)(i)] for i in r['offenders'][key]}
                  for key in A.PROBLEM_KEYS}
        faults['tees'] = {(vs[vo(v)], es[eo(e)]) for v, e in r['contacts']['tees']}
        faults['crossing'] = {frozenset((fs[fo(a)], fs[fo(b)])) for a, b in
                              r['contacts']['crossing']}
    finally:
        work.free()
    return faults


def _crossed_result(res, tile):
    """Check the planner output before adding it to the user's mesh."""
    from . import mesh_audit as A
    probe = bmesh.new()
    try:
        vs = [probe.verts.new(co) for co in res.verts]
        for ids in res.faces:
            try:
                probe.faces.new([vs[i] for i in ids])
            except ValueError:
                continue
        probe.normal_update()
        return bool(A.crossing_faces(probe, tile))
    finally:
        probe.free()


def _seam_vertices(bm, land, matrix, tile):
    """Include existing boundary endpoints only where a new open vertex meets their edge.
    Otherwise welding the whole mesh would repair unrelated, pre-existing defects too. In a set order that follows
    the mesh (`land`'s order, then the mesh's edges): the weld's order decides which of two corners a hair apart
    stays, and a set of BMVerts is in memory order, which changes from run to run.
    """
    result = dict.fromkeys(land)
    new = [v for v in land if v.is_valid and v.is_boundary]
    if not new:
        return land
    kd = kdtree.KDTree(len(new))
    for i, v in enumerate(new):
        kd.insert(matrix @ v.co, i)
    kd.balance()
    tol = TEE_WELD * tile
    for e in bm.edges:
        if not e.is_boundary or all(v in result for v in e.verts):
            continue
        a, b = (matrix @ v.co for v in e.verts)
        d = b - a
        if d.length <= 2 * tol:
            continue
        for p, i, _distance in kd.find_range((a + b) / 2, d.length / 2 + tol):
            if new[i] in e.verts:
                continue
            fac = (p - a).dot(d) / d.length_squared
            if tol / d.length < fac < 1 - tol / d.length and (a + fac * d - p).length <= tol:
                result.update(dict.fromkeys(e.verts))
                break
    return list(result)


TEE_WELD = 0.0201     # tiles: a vertex this close to an open edge is welded onto it (Check Level Mesh's 0.02)
TOP_Z = 0.7          # a face whose world normal points up more than this is a top (Top Role), else a side
CLEAR_WARN = 0.25    # Keep Clear of Unselected taking this share of Reach's cells back is worth a warning
HELD_RESOLUTION = 0.25   # tiles: the trace a coarser fill that would leave faults is held to (the default)
MIN_RESOLUTION = 0.1     # tiles: Resolution's least (a held finer trace goes no finer)
KEPT_CLEAR = ("Keep Clear of Unselected turned on (with it off the fill ran into the level's other faces), "
              "and ")
FAULT_WORDS = dict(hidden="buried faces", crossing="crossing faces", tees="T-junctions",
                   over_shared_edges="edges with more than two faces", inconsistent_edges="inconsistent face winding",
                   ngons="n-gons", degenerate="zero-area faces")


def _tell(o, **found):
    """Leave what a fill found on the operator for its held tries (any object with the settings will do)."""
    for name, value in found.items():
        try:
            setattr(o, name, value)
        except AttributeError:
            pass


def fill_gaps(ob, bm, paint, t, profile, o):
    """Build rock round the selected floors into bm. o: the operator (or any object with its settings).
    Returns dict(faces, warnings, stats)."""
    spacing, course, _step, _rise = profile
    wall_course = max(course, o.panel)
    M = ob.matrix_world
    patches = floor_patches(bm, M)
    from .mesh_workshop import _water_faces
    is_water = _water_faces(ob, bm)
    old_water = {f for f in bm.faces if is_water(f)} if is_water else set()
    # every face the fill adds or changes lies in its grid: the floors' outline grown by Reach and the grid's pad
    allxy0 = np.concatenate([p['xy'] for p in patches])
    margin = (o.reach + 3.0 + max(getattr(o, 'clearance', 0.0), 0.0) + 2.0) * t
    box = (allxy0.min(axis=0) - margin, allxy0.max(axis=0) + margin)
    before_faults = _fill_faults(bm, M, t, old_water, box)
    L0 = min(float(p['z'].min()) for p in patches)
    zmean = float(np.mean([p['z'].mean() for p in patches]))

    # --- heights: the floors' own edges
    allxy = np.concatenate([p['xy'] for p in patches])
    allz = np.concatenate([p['z'] for p in patches])
    kd = kdtree.KDTree(len(allxy))
    for i, (x, y) in enumerate(allxy):
        kd.insert((x, y, 0.0), i)
    kd.balance()

    edge_a = allxy
    edge_b = np.concatenate([np.roll(p['xy'], -1, axis=0) for p in patches])
    edge_za, edge_zb = allz, np.concatenate([np.roll(p['z'], -1) for p in patches])
    edge_ab = edge_b - edge_a
    edge_l2 = np.maximum((edge_ab ** 2).sum(1), 1e-18)

    def floor_z(p):
        _co, i, d = kd.find((p[0], p[1], 0.0))
        if d <= 1e-6 * t:
            return float(allz[i])
        # part way along an edge (a wall's end at a junction between two of the floor's vertices): the edge's own
        # height there, not the nearest corner's (on a sloping floor that wall's foot went through the floor)
        q = np.asarray(p[:2], float)
        f = np.clip(((q - edge_a) * edge_ab).sum(1) / edge_l2, 0.0, 1.0)
        gap = np.hypot(*(edge_a + edge_ab * f[:, None] - q).T)
        k = int(np.argmin(gap))
        if gap[k] >= d - 1e-9 * t:
            return float(allz[i])
        return float(edge_za[k] + (edge_zb[k] - edge_za[k]) * f[k])

    above = o.rock_above * t

    def rim_z(p):
        ws = hs = 0.0
        for q in patches:
            d = np.hypot(q['xy'][:, 0] - p[0], q['xy'][:, 1] - p[1])
            i = int(np.argmin(d))
            w = 1.0 / (d[i] + 2.0 * t) ** 3
            ws += w
            hs += w * q['z'][i]
        return hs / ws + above

    # --- the map
    pad = (o.reach + 3.0) * t
    lo = allxy.min(0) - pad
    hi = allxy.max(0) + pad
    cell = o.resolution * t
    nx = int((hi[0] - lo[0]) / cell) + 1
    ny = int((hi[1] - lo[1]) / cell) + 1
    warnings = []
    if nx * ny > 900_000:
        cell = math.sqrt((hi[0] - lo[0]) * (hi[1] - lo[1]) / 800_000)
        nx = int((hi[0] - lo[0]) / cell) + 1
        ny = int((hi[1] - lo[1]) / cell) + 1
        warnings.append(f"Big selection: traced at {cell / t:.2f} tiles")
    _tell(o, _fill_cell=cell / t)
    xs = lo[0] + (np.arange(nx) + 0.5) * cell
    ys = lo[1] + (np.arange(ny) + 0.5) * cell
    GX, GY = np.meshgrid(xs, ys)
    Pt = np.stack([GX.ravel(), GY.ravel()], 1)
    N = len(Pt)

    classes = []

    def add_class(**kw):
        classes.append(PT.HClass(**kw))
        return len(classes) - 1
    fill = o.fill
    if o.outer == 'CLIFF' and fill != 'DROP':
        # the outer cliff's foot: no surface, so nothing hangs from it (where it meets the area kept clear of
        # unselected faces, at the map's edge, a wall hung from it under the level)
        c_out = add_class(name="Base", kind='FLAT', z=L0 - o.drop * t, surface=False, owner=('edge',), hang=False)
    elif fill == 'DROP':
        c_out = add_class(name="Drop", kind='VOID', drop=o.drop * t if o.outer == 'CLIFF' else 0.0, owner=('edge',))
    else:
        c_out = add_class(name="Edge", kind='VOID', drop=0.0, owner=('edge',))
    if fill in ('ROCK', 'PEAKS'):
        c_fill = add_class(name="Rock", kind='ROCK', z=zmean + above, peaks=o.peaks * t, role='exterior',
                           strata=0.18 * t, rim_var=o.rim_variation * t, rim_scale=7.0 * t, zfn=rim_z,
                           owner=('rock',), light=1.05, coarse=2.0)
    elif fill == 'FLOOR':
        c_fill = add_class(name="Ground", kind='FLAT', z=L0 - o.ground_below * t, role='grass', owner=('ground',),
                           light=0.95, coarse=1.5)
    elif fill in ('TERRACE', 'RISE'):
        # bands of level ground, each a step lower (or higher) than the one inside it
        # Down from the lowest floor, or up from the highest, so no ring is ever level with a floor (a wall
        # of no height between them would fold).
        sign = -1.0 if fill == 'TERRACE' else 1.0
        base = L0 if fill == 'TERRACE' else float(allz.max())
        bands = [add_class(name=f"Terrace {k + 1}", kind='FLAT', z=base + sign * (k + 1) * o.terrace_step * t,
                           role='grass', owner=('terrace', k), light=0.95 + 0.03 * sign * k, coarse=1.5)
                 for k in range(o.terrace_count)]
        c_fill = bands[0]
    elif fill == 'WATER':
        # the floors stand in water: a basin round them with its surface Water Below the lowest floor
        c_fill = add_class(name="Water", kind='WATER', z=L0 - o.water_below * t, depth=o.water_depth * t,
                           role='floor', owner=('water',), light=0.9, coarse=1.5)
    else:
        c_fill = c_out
    c_rock = c_fill
    keep = []
    for k, p in enumerate(patches):
        # a floor is a class with no surface (its faces are yours) whose height is your edge's height
        keep.append(add_class(name=f"Floor {k + 1}", kind='ROCK', z=float(p['z'].mean()), zfn=floor_z,
                              surface=False, owner=('floor', k)))

    up = rooms._Upsampler(lo, cell, nx, ny, 2)
    dist = np.full(N, np.inf)
    lab = np.full(N, c_out, dtype=np.int32)
    inside = []
    for p in patches:
        dist = np.minimum(dist, np.maximum(up(pl.sd_polygon(up.coarse, p['xy'])), 0.0))
        inside.append(G.points_in_poly(Pt, [tuple(q) for q in p['xy']]))
    reach_d = dist
    if o.wobble > 0:
        # a ragged outer outline instead of a smooth offset (the planner's Natural Wobble, bigger)
        reach_d = dist + up(pl.smooth_noise(up.coarse, 3.0 * t, o.seed * 31 + 7)) * o.wobble * t
    fillm = reach_d <= o.reach * t
    if o.extent == 'HULL' and len(patches) > 1:
        hull = kits._hull([tuple(q) for q in allxy.tolist()])
        if len(hull) >= 3:
            fillm |= G.points_in_poly(Pt, hull)
    lab[fillm] = c_fill
    if fill in ('TERRACE', 'RISE') and o.terrace_count > 1:
        width = o.reach * t / o.terrace_count
        for k in range(1, o.terrace_count):
            lab[fillm & (dist > k * width)] = bands[k]
    keep_any = np.zeros(N, dtype=bool)
    for k, m in enumerate(inside):
        lab[m] = keep[k]
        keep_any |= m
    lab = lab.reshape(ny, nx)
    cleared = 0
    if o.avoid:
        # unselected faces: the fill stops short of them. Next to a floor the edge is left open (no wall
        # hangs under a path that carries on from the floor); elsewhere the fill ends in a cliff.
        below = {'FLOOR': o.ground_below, 'TERRACE': o.terrace_step * o.terrace_count,
                 'WATER': o.water_below + o.water_depth}.get(fill, 0.0)
        z_base = L0 - (o.drop if fill in ('DROP',) or o.outer == 'CLIFF' else below) * t
        z_top = float(allz.max()) + (max(o.rock_above, 0.0) + o.peaks + o.rim_variation + 1.0) * t
        bulk = _Bulk(bm, M)
        clear, under = unselected_mask(bm, M, lo, cell, nx, ny, o.clearance * t, keep_any.reshape(ny, nx),
                                       z_base - 0.25 * t, z_top, footprint=True, bulk=bulk)
        clear &= ~keep_any.reshape(ny, nx)
        cleared = int(clear.sum())
        _tell(o, _fill_cleared=cleared, _fill_stacked=False)
        stacked = []
        if cleared:
            near = rooms._dilate(keep_any.reshape(ny, nx), max(2, int(round(0.75 * t / cell))))
            c_open = add_class(name="Clear (open)", kind='VOID', drop=0.0, owner=('clear',))
            foot = _ground_foot(bm, M, z_base - 0.25 * t, z_top, max(o.clearance, 0.25) * t, bulk,
                                spots=not getattr(o, '_old_foot', False), stacked=stacked)
            _tell(o, _fill_stacked=any(stacked))
            c_cliff = add_class(name="Clear", kind='VOID', drop=(o.rock_above + o.drop) * t if fill != 'DROP'
                                else o.drop * t, owner=('clear',), foot=foot)
            lab[clear & near] = c_open
            lab[clear & ~near] = c_cliff
    if fill == 'PEAKS':
        ns = SimpleNamespace(seed=o.seed, peak_spacing=o.peak_spacing, peaks=o.peaks)
        first_peak = len(classes)
        rooms._split_peaks(lab, classes, add_class, c_rock, rim_z, lo, cell, t, ns, nx, ny)
        # a skirt of plain rock round each floor, so a floor's outline meets one rock, not many peaks
        skirt = (dist.reshape(ny, nx) > 0) & (dist.reshape(ny, nx) <= o.skirt * t) & (lab >= first_peak)
        lab[skirt] = c_rock
        # the skirt is a ledge a tile under every peak's rim (peaks sit -0.5 to +1.5 tiles off the rim):
        # if the two rims crossed, the wall between them would pinch to nothing and turn inside out
        sk = classes[c_rock]
        sk.rim_var = 0.0
        sk.peaks = 0.0
        sk.zfn = lambda p: rim_z(p) - 1.0 * t
    lab[0, :] = lab[-1, :] = lab[:, 0] = lab[:, -1] = c_out
    if cleared and fill != 'DROP' and not getattr(o, '_clearance_held', False):
        # Keep Clear of Unselected can take much of Reach back: say so.
        # Not when the Clearance
        # was held higher because the asked one would leave faults: lowering it is no way to reach further then
        ring = fillm.reshape(ny, nx) & ~keep_any.reshape(ny, nx) & ~under
        taken = int((ring & clear).sum()) / max(1, int(ring.sum()))
        if taken >= CLEAR_WARN:
            warnings.append(f"Keep Clear of Unselected took back {taken:.0%} of what Reach {o.reach:.3g} covers: the "
                            f"fill stays {o.clearance:.3g} tiles from every unselected face. Lower Clearance, or turn "
                            "Keep Clear off, to reach further")

    # --- build, with the floors' real outlines in place of their traced ones
    shaper = _RealOutlines(patches, cell, PT._shape_chain)
    PT._shape_chain = shaper
    try:
        res = PT.build(lab, lo[0], lo[1], cell, classes, spacing * t, t, wall_course * t, seed=o.seed)
        if any(cl.strata for cl in classes) and _crossed_result(res, t):
            # Lateral strata can fold the short walls beside a cleared corner over each other.
            # Keep the outline, height and colour variation; retry only the crossed output
            # with straight wall columns rather than changing every rock preset's appearance.
            for cl in classes:
                cl.strata = 0.0
            res = PT.build(lab, lo[0], lo[1], cell, classes, spacing * t, t, wall_course * t, seed=o.seed)
            warnings.append("Straightened rock wall rows to avoid crossing faces")
    except G.GroundError as exc:
        raise E.Refuse(str(exc))
    finally:
        PT._shape_chain = shaper.orig
    warnings += list(res.warnings)
    # vertices a hair apart (a row end just off a corner, a corner next to your outline's): one vertex, no sliver
    # (under half the trace grid: at its spacing whole rows would fold into slivers)
    asked = getattr(o, 'merge_close', 0.0)
    near = min(asked, 0.5 * cell / t)
    if asked > near + 1e-9:
        warnings.append(f"Merge Close held at {near:.3g} tiles, half the trace grid: further would fold the rows")
    merged = PT.merge_close(res, near * t, fixed=[M @ v.co for p in patches for v in p['verts']])

    # --- into the mesh: vertices on your outline are your vertices
    inv = M.inverted_safe()
    real = [v for p in patches for v in p['verts']]
    kd3 = kdtree.KDTree(len(real))
    for i, v in enumerate(real):
        kd3.insert(M @ v.co, i)
    kd3.balance()
    eps = 1e-3 * t
    vmap, reused = [], 0
    for x, y, z in res.verts:
        co = Vector((x, y, z))
        _c, i, d = kd3.find(co)
        if i is not None and d <= eps:
            vmap.append(real[i])
            reused += 1
        else:
            vmap.append(bm.verts.new(inv @ co))
    bm.verts.index_update()
    for k, f in enumerate(res.faces):
        verts = [vmap[i] for i in f]
        uvs = res.uvs[k] if k < len(res.uvs) and res.uvs[k] else [(res.verts[i][0] / t, res.verts[i][1] / t)
                                                                   for i in f]
        band = E.BANDS[res.bands[k]] if k < len(res.bands) else None
        paint.face(verts, res.roles[k], None, [res.light[i] for i in f], uvs, band)
    water = []
    if res.water_verts and res.water_faces:
        wv = [bm.verts.new(inv @ Vector(p)) for p in res.water_verts]
        for f in res.water_faces:
            verts = [wv[i] for i in f]
            face = paint.face(verts, 'water', None, 1.0, [(res.water_verts[i][0] / t, res.water_verts[i][1] / t)
                                                           for i in f])
            if face is not None:
                water.append(face)
    made = [f for f in paint.faces if f.is_valid]
    floor_vs = set(real)
    mended = _mend_tears(bm, paint, [f for f in made if f not in water], floor_vs, M, t,
                         L0 - o.drop * t if o.outer == 'CLIFF' else None)
    # two walls with their own rows meeting on one corner line (the fill kept clear of unselected faces): weld
    land = [v for v in dict.fromkeys(v for f in paint.faces if f.is_valid and f not in water for v in f.verts)]
    near_before = {f for v in land for f in v.link_faces}
    # and your floor's outline corners that a new wall's open side edge passes through (it runs from the rock below
    # the floor to the rock above, with no vertex at the floor): the commonest T-junction refusal. As far
    # as Check Level Mesh looks for them (0.02 tile)
    seam = _seam_vertices(bm, land, M, t) + [v for v in real if v.is_valid]
    tees = E.weld_open_tees(bm, list(dict.fromkeys(seam)), M, TEE_WELD * t)
    made = list(dict.fromkeys(f for f in paint.faces if f.is_valid))
    if tees:
        made += [f for f in dict.fromkeys(f for v in land if v.is_valid for f in v.link_faces)
                 if f not in near_before and f not in made]
    contoured = 0
    if getattr(o, '_contour_used', False):
        rows = contour_rows(bm, [f for f in made if f.is_valid and f not in water], M, t, L0, course * t, near * t)
        contoured = len(rows)
        made = [f for f in dict.fromkeys(made + rows) if f.is_valid]
    _orient(bm, [f for f in made if f not in water], M)
    if water:
        _orient(bm, [f for f in water if f.is_valid], M)           # its own surface: faces up
    land_faces = [f for f in made if f.is_valid and f not in water]
    top_role, side_role = getattr(o, 'top_role', 'AUTO'), getattr(o, 'side_role', 'AUTO')
    if top_role != 'AUTO' or side_role != 'AUTO':
        m3 = E.normal_matrix(M)
        for f in land_faces:
            role = top_role if (m3 @ f.normal).normalized().z > TOP_Z else side_role
            if role != 'AUTO':
                paint.set_role(f, role)
    tiled = E.tile_faces_on_atlas(bpy.context, ob, bm, [f for f in made if f.is_valid])
    after_faults = _fill_faults(bm, M, t, old_water | set(water), box)
    introduced = [key for key in after_faults if after_faults[key] - before_faults[key]]
    if introduced:
        if not getattr(o, 'avoid', True):
            _tell(o, _ran_into_level=True)
        _tell(o, _fill_faulted=tuple(introduced))
        raise E.Refuse("Fill would leave " + ", ".join(FAULT_WORDS[key] for key in introduced) +
                       ". Try a smaller floor selection, more clearance, or a lower Rock Above; the mesh was left as it was")
    bm.verts.ensure_lookup_table()
    on_outline = {v for f in made for v in f.verts if v in floor_vs}
    stats = dict(floors=len(patches), faces=len(made), welded=len(on_outline), outline=len(real),
                 replaced=shaper.replaced, snapped_ends=shaper.snapped_ends, reused=reused, mended=mended, tees=tees, cleared=cleared,
                 nonmanifold=len({e for f in made for e in f.edges if len(e.link_faces) > 2}), tiled=tiled,
                 merged=merged, contoured=contoured,
                 cells=int(nx * ny))
    return dict(faces=made, warnings=warnings, stats=stats)


def contour_rows(bm, faces, matrix, t, base, step, near=0.0):
    """Contour Rows:
    cut the fill's sloping faces along level lines every `step` (world units) up from `base`, so a slope
    from a floor's edge up to the crest is a stack of rows, its seams level all the way round, instead of one strip of
    faces each running the whole height. Walls (steeper than the riser rule) and level tops are left as they are, and so
    is every edge they share: a contour meeting one ends at that edge's nearer vertex instead. A contour passes through a
    vertex already within a little of its height rather than cutting a sliver beside it, and leaves out a cut point that
    would be within `near` (world units, Merge Close) of a vertex of the faces it lies on. Faces left with a corner too
    many are made quads again, judged in world space so a moved, stretched or mirrored level gets the same rows.
    Returns the faces added."""
    nm = E.normal_matrix(matrix)
    tol = min(0.25 * step, 0.15 * t)

    def z_of(v):
        return (matrix @ v.co).z

    def slope(f):
        f.normal_update()                           # a face just made has no normal yet
        n = nm @ f.normal
        if n.length < 1e-12:
            return False
        zs = [z_of(v) for v in f.verts]
        return 0.3 <= abs(n.normalized().z) < 0.999 and max(zs) - min(zs) > 2 * tol
    cut = [f for f in faces if f.is_valid and slope(f)]
    if not cut or step <= 0:
        return []
    inside = set(cut)
    zs = [z_of(v) for f in cut for v in f.verts]
    first = math.floor((min(zs) - base) / step) + 1
    last = math.ceil((max(zs) - base) / step) - 1
    added, lines = [], []
    for k in range(first, last + 1):
        h = base + k * step
        bm.edges.index_update()
        for e in sorted({e for f in cut if f.is_valid for e in f.edges}, key=lambda e: e.index):
            if not all(g in inside for g in e.link_faces):
                continue                            # shared with a wall, a top or a floor: never split
            a, b = e.verts
            za, zb = z_of(a), z_of(b)
            if min(za, zb) < h - tol and max(za, zb) > h + tol:
                fac = (h - za) / (zb - za)
                if near > 0:
                    p = (matrix @ a.co).lerp(matrix @ b.co, fac)
                    if any((matrix @ v.co - p).length < near for g in e.link_faces for v in g.verts
                           if v is not a and v is not b):
                        continue                    # a vertex a hair from another: no sliver (Merge Close)
                bmesh.utils.edge_split(e, a, fac)
        for f in list(cut):
            if not f.is_valid:
                continue
            ring = list(f.verts)
            on = [i for i, v in enumerate(ring) if abs(z_of(v) - h) <= tol]
            if len(on) != 2 or (on[1] - on[0]) % len(ring) in (1, len(ring) - 1):
                continue
            made = bmesh.utils.face_split(f, ring[on[0]], ring[on[1]])
            if made and made[0] is not None:
                cut.append(made[0])
                inside.add(made[0])
                added.append(made[0])
                lines.append(made[1].edge)
    given = set(faces)
    ngons = [f for f in cut if f.is_valid and len(f.verts) > 4]
    corners = list(dict.fromkeys(v for f in ngons for v in f.verts))
    # Blender's triangulation and joining judge shapes in the mesh's own space: do them in world space, so a moved,
    # stretched or mirrored level gets the same rows (only the vertices of the cut faces move, there and back)
    moved = list(dict.fromkeys(v for f in cut if f.is_valid for v in f.verts))
    bmesh.ops.transform(bm, matrix=matrix, verts=moved)
    marked = []
    try:
        E.quads_from_ngons(bm, ngons)
        around = [g for v in corners if v.is_valid for g in v.link_faces]
        # triangles beside each other within one row (a contour's end at a corner, a strip's narrowing) become quads
        # again where they read as one surface; never across a contour, which stays a seam of the rows
        marked = [e for e in dict.fromkeys(lines) if e.is_valid and not e.seam]
        for e in marked:
            e.seam = True
        rows = [f for f in dict.fromkeys(cut + around) if f.is_valid]
        E.join_tris(bm, [f for f in rows if len(f.verts) == 3], **E.JOIN_LIMITS['rows'])
    finally:
        for e in marked:
            if e.is_valid:
                e.seam = False
        back = [v for v in moved if v.is_valid]
        bmesh.ops.transform(bm, matrix=matrix.inverted_safe(), verts=back)
        for f in dict.fromkeys(f for v in back for f in v.link_faces):
            f.normal_update()
    around = [g for f in rows if f.is_valid for v in f.verts for g in v.link_faces]
    return [f for f in dict.fromkeys(added + around) if f.is_valid and f not in given]


def _mend_tears(bm, paint, faces, floor_vs, matrix, t, base_z, max_perimeter=10.0, max_edges=40):
    """Close small holes the quad fill can leave in the rock top where the rock is a narrow strip.
    Only closed loops of open edges on the NEW faces, away from your floors' outlines and not at the cliff's
    open foot, are filled (triangulated). Returns how many holes were closed."""
    region = set(faces)
    open_edges = [e for f in faces for e in f.edges
                  if len(e.link_faces) == 1 and e.link_faces[0] in region
                  and not (e.verts[0] in floor_vs or e.verts[1] in floor_vs)]
    adj = {}
    for e in set(open_edges):
        a, b = e.verts
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    seen, mended = set(), 0
    for v0 in list(adj):
        if v0 in seen:
            continue
        comp, stack = [], [v0]
        seen.add(v0)
        while stack:
            v = stack.pop()
            comp.append(v)
            for w in adj[v]:
                if w not in seen:
                    seen.add(w)
                    stack.append(w)
        if len(comp) < 3 or len(comp) > max_edges or any(len(adj[v]) != 2 for v in comp):
            continue
        order = [comp[0]]
        prev = None
        while True:
            nxt = [w for w in adj[order[-1]] if w is not prev]
            prev = order[-1]
            if not nxt or nxt[0] is order[0]:
                break
            order.append(nxt[0])
        if len(order) != len(comp):
            continue
        m3 = E.normal_matrix(matrix)
        tops = all(abs((m3 @ e.link_faces[0].normal).normalized().z) > 0.5
                   for v in order for e in v.link_edges if e.is_boundary and e.link_faces[0] in region)
        if not tops:
            continue                                   # the open foot of a wall, not a tear in a top
        co = [matrix @ v.co for v in order]
        if base_z is not None and all(abs(c.z - base_z) < 0.05 * t for c in co):
            continue                                   # the cliff's open foot
        perim = sum((co[i] - co[i - 1]).length for i in range(len(co)))
        if perim > max_perimeter * t:
            continue
        f = paint.face(order, 'exterior', None, 1.05, [(c.x / t, c.y / t) for c in co], 'surface')
        if f is None:
            continue
        if len(f.verts) > 4:
            res = bmesh.ops.triangulate(bm, faces=[f], quad_method='BEAUTY', ngon_method='BEAUTY')
            paint.faces.extend(res['faces'])
        mended += 1
    return mended


def _orient(bm, faces, matrix, keep=False):
    """Make the faces' winding consistent, agreeing with the faces they meet. A patch meeting none that is not a
    closed shell faces up when it lies flat or slopes; one standing upright (a free-standing wall), which has no up,
    keeps the way it faced: with `keep` (Match Facing, on faces the mesh had) the way most of its area faced before,
    and new faces (Fill Gaps, Loft) the way Blender's recalculation turns them (a tube outward). With `keep`, a patch
    standing more upright than flat (a steep bank) keeps the way it faced too."""
    region = set(faces)
    seen = set()
    m3 = E.normal_matrix(matrix)
    for f in faces:
        if f in seen:
            continue
        stack, isl = [f], []
        seen.add(f)
        while stack:
            g = stack.pop()
            isl.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h in region and h not in seen:
                        seen.add(h)
                        stack.append(h)
        if keep:
            for g in isl:
                g.normal_update()
            before = {g: g.normal.copy() for g in isl}
        bmesh.ops.recalc_face_normals(bm, faces=isl)
        agree = disagree = 0
        for g in isl:
            for lp in g.loops:
                e = lp.edge
                for h in e.link_faces:
                    if h in region:
                        continue
                    other = next((x for x in h.loops if x.edge is e), None)
                    if other is None:
                        continue
                    # consistent winding walks a shared edge in opposite directions
                    if other.vert is lp.vert:
                        disagree += 1
                    else:
                        agree += 1
        if agree or disagree:
            flip = disagree > agree
        elif all(len(e.link_faces) == 2 for g in isl for e in g.edges):
            # A closed shell (a block, a tower): Blender's outward is right.
            flip = False
        else:
            area = sum(g.calc_area() for g in isl)
            up = sum((m3 @ g.normal).normalized().z * g.calc_area() for g in isl if g.normal.length > 0.5)
            if keep and abs(up) <= 0.5 * area:
                # mostly upright: the way most of it faced (an upright wall's up is a rounding error, which turned
                # free-standing walls round, 18 of 48 faces in eight walls)
                flip = sum(g.calc_area() for g in isl if g.normal.dot(before[g]) < 0) > 0.5 * area
            elif abs(up) <= 1e-6 * area:
                flip = False
            else:
                flip = up < 0
        if flip:
            bmesh.ops.reverse_faces(bm, faces=isl)


# ---------------------------------------------------------------------------
# The operator
# ---------------------------------------------------------------------------

LOOKS = {
    # name: (label, what it gives, settings) - interpretations of the planner's recipes, not game measurements
    'CANYON': ("Canyon", "Mountain walls you walk between, a ragged skyline",
               dict(fill='ROCK', rock_above=3.0, peaks=4.0, rim_variation=3.0, panel=2.0, outer='CLIFF', drop=4.0)),
    'CARVED': ("Carved Rock", "Lower rock with fine, about 1-tile wall panels (Glimmer-like)",
               dict(fill='ROCK', rock_above=2.0, peaks=2.0, rim_variation=1.5, panel=1.0, outer='CLIFF', drop=4.0)),
    'MESA': ("Low Mesa", "Rock just above the floors, nearly flat on top",
             dict(fill='ROCK', rock_above=1.0, peaks=0.5, rim_variation=0.5, panel=1.0, outer='CLIFF', drop=3.0)),
    'PEAKS': ("Snowy Peaks", "Separate rocks each rising to a point (Colossus-like)",
              dict(fill='PEAKS', rock_above=2.0, peaks=3.0, peak_spacing=7.0, panel=2.4, outer='CLIFF', drop=6.0)),
    'LAWN': ("Courtyards on a Lawn", "Open ground half a tile below the lowest floor; floors stand as plinths",
             dict(fill='FLOOR', ground_below=0.5, panel=1.0, outer='CLIFF', drop=2.0)),
    'TERRACES': ("Stepped Terraces", "Level ground stepping down from the floors in rings, a coursed wall at each step",
                 dict(fill='TERRACE', terrace_step=1.0, terrace_count=2, panel=1.0, outer='CLIFF', drop=2.0)),
    'HILLSIDE': ("Rising Terraces", "Level ground stepping up away from the floors, like a valley side",
                 dict(fill='RISE', terrace_step=1.0, terrace_count=3, panel=1.0, outer='OPEN', drop=2.0)),
    'MOAT': ("Water Round", "The floors stand in water a little below them, with a basin wall at the outside",
             dict(fill='WATER', water_below=0.5, water_depth=1.0, panel=1.0, outer='CLIFF', drop=2.0)),
    'FLOATING': ("Floating Islands", "Nothing between the floors: each hangs over a drop on its own cliff",
                 dict(fill='DROP', panel=2.4, outer='CLIFF', drop=6.0)),
}


def _nothing_said(o, cleared):
    """Why a fill found nothing to build, and what would build one. `cleared`: the grid cells Keep Clear of Unselected
    took."""
    if o.fill == 'DROP' and (o.outer != 'CLIFF' or o.drop <= 0):
        why = 'Outer Edge is Open' if o.outer != 'CLIFF' else 'Drop is 0'
        return (f"Nothing to fill: a Drop fill is a cliff down from the floors' edges, and {why}. Set Outer Edge to "
                "Cliff and Drop above 0")
    if o.fill == 'DROP' and o.avoid and cleared:
        # Keep Clear leaves a floor's edge open where other faces are beside it (a path carrying on from the floor, a
        # room's wall standing on it), and a Drop fill has nothing else to build
        return ("Nothing to fill: other faces are beside every edge of the selected floors, and a Drop fill leaves an "
                "edge open where they are (Keep Clear of Unselected). Select floors with open edges")
    if o.avoid and o.clearance > 0 and cleared:
        return (f'Nothing to fill: Keep Clear of Unselected keeps {o.clearance:.3g} tiles from the other faces, and '
                'that took all of Reach. Lower Clearance, raise Reach, or select floors with gaps between them')
    return 'Nothing to fill: raise Reach, or select floors with gaps between them'


ROLE_ITEMS = [('AUTO', 'As the Look', 'The role the look gives these faces')] + [
    (role, role.title(), contract.ROLE_HELP.get(role, role)) for role in contract.ROLES if role != 'water']


class PS1_OT_fill_gaps_rock(bpy.types.Operator):
    """Fill the gaps between the selected floor faces the way the Level Planner fills the space between its
areas: carved rock, separate peaks, open ground below, or a drop. One coursed wall wherever the height
changes, sharing your floors' edge vertices; the selected faces are not changed"""
    bl_idname = 'ps1.fill_gaps_rock'
    bl_label = 'Fill Gaps'
    bl_options = {'REGISTER', 'UNDO'}

    look: EnumProperty(name='Look', items=[(k, v[0], v[1]) for k, v in LOOKS.items()] +
                       [('CUSTOM', 'Custom', 'Set every value yourself (starts from the last look)')], default='CANYON')
    fill: EnumProperty(name='Fill', items=[
        ('ROCK', 'Rock', 'One carved mountain round the floors (the planner\'s Rock fill)'),
        ('PEAKS', 'Peaks', 'Separate rocks, each a skirt and a cone (the planner\'s Peaks fill)'),
        ('FLOOR', 'Ground Below', 'Open ground below the floors; they stand up as plinths (the planner\'s Floor fill)'),
        ('DROP', 'Drop', 'Nothing: every floor edge becomes a cliff down (the planner\'s Drop fill)'),
        ('TERRACE', 'Stepped Terraces', 'Rings of level ground, each a step below the one inside it'),
        ('RISE', 'Rising Terraces', 'Rings of level ground, each a step above the one inside it, starting a step above the highest floor'),
        ('WATER', 'Water', 'A water basin round the floors: a bed and a separate water surface')], default='ROCK')
    terrace_step: FloatProperty(name='Step Height (tiles)', step=25, default=1.0, min=0.1, max=20.0,
                                description='Terraces: how far each ring is below (or above) the one inside it')
    terrace_count: IntProperty(name='Terraces', default=2, min=1, max=8,
                               description='Terraces: how many rings, sharing Reach between them')
    water_below: FloatProperty(name='Water Below (tiles)', step=25, default=0.5, min=0.0, max=20.0,
                               description='Water: how far the water surface is below the lowest floor')
    water_depth: FloatProperty(name='Water Depth (tiles)', step=25, default=1.0, min=0.1, max=20.0,
                               description='Water: how far the bed is below the surface')
    extent: EnumProperty(name='Fill Where', items=[
        ('HULL', 'Between and Round', 'Everything between the floors, plus Reach round them'),
        ('RING', 'Round Each Floor', 'Only a ring Reach wide round each floor')], default='HULL')
    reach: FloatProperty(name='Reach (tiles)', step=25, default=4.0, min=0.5, max=200.0,
                         description='How far the fill reaches past the floors')
    wobble: FloatProperty(name='Outline Wobble (tiles)', step=25, default=1.0, min=0.0, max=10.0,
                          description='Push the fill\'s outer outline in and out, so it isn\'t a smooth offset of the floors')
    avoid: BoolProperty(name='Keep Clear of Unselected', default=True,
                        description='Don\'t cover the mesh\'s unselected faces: the fill stops short of them '
                                    '(open next to a floor, so a path carrying on from it isn\'t walled off). Off, a fill '
                                    'that would run into them is built keeping clear anyway, and says so')
    clearance: FloatProperty(name='Clearance (tiles)', step=25, default=0.5, min=0.0, max=20.0,
                             description='Gap left round unselected faces')
    rock_above: FloatProperty(name='Rock Above Floors (tiles)', step=25, default=2.0, min=-20.0, max=200.0,
                              description='How far the rock rim sits above the floors next to it')
    peaks: FloatProperty(name='Peaks (tiles)', step=25, default=3.0, min=0.0, max=200.0,
                         description='How far the rock rises inside its rim')
    rim_variation: FloatProperty(name='Rim Variation (tiles)', step=25, default=2.0, min=0.0, max=50.0,
                                 description='The rim rises and falls by up to this much over about 7 tiles')
    peak_spacing: FloatProperty(name='Peak Spacing (tiles)', step=25, default=7.0, min=2.0, max=100.0, description="Roughly how far apart the peaks stand (tiles). Used by the Peaks fill and the Snowy Peaks look")
    skirt: FloatProperty(name='Skirt (tiles)', step=25, default=1.5, min=0.25, max=20.0,
                         description='Peaks: a band of plain rock round each floor before the peaks begin')
    ground_below: FloatProperty(name='Ground Below (tiles)', step=25, default=0.5, min=0.0, max=50.0,
                                description='Ground Below: how far the ground sits under the lowest floor')
    outer: EnumProperty(name='Outer Edge', items=[
        ('CLIFF', 'Cliff', 'The outside drops as a cliff to Drop tiles below the lowest floor'),
        ('OPEN', 'Open', 'The fill just ends (no outer wall)')], default='CLIFF')
    drop: FloatProperty(name='Drop (tiles)', step=25, default=4.0, min=0.0, max=200.0, description="How far the outer cliff drops below the lowest floor (tiles). Used when Outer Edge is Cliff")
    panel: FloatProperty(name='Wall Panel Target (tiles)', step=25, default=2.0, min=0.0, max=50.0,
                         description="Rows aim for this height: the wall gets the nearest whole number of rows (a 5-tile wall at 2 has 2 rows of 2.5), never thinner than the game's wall course. 0: the course")
    resolution: FloatProperty(name='Resolution (tiles)', step=25, default=0.25, min=0.1, max=1.0,
                              description='Grid the gaps are traced on; 0.5 is faster while you experiment')
    top_role: EnumProperty(name='Top Role', items=ROLE_ITEMS, default='AUTO',
                           description="The surface role of the fill's tops (faces pointing up): on the Atlas Material "
                                       "each face shows that role's tile (Role Tiles). As the Look: the look's own "
                                       "(rock tops, grass, terraces)")
    side_role: EnumProperty(name='Side Role', items=ROLE_ITEMS, default='AUTO',
                            description="The surface role of the fill's walls and cliffs: on the Atlas Material each "
                                        "face shows that role's tile (Role Tiles). As the Look: the look's own")
    merge_close: FloatProperty(name='Merge Close (tiles)', step=25, default=PT.MERGE_CLOSE, min=0.0, max=0.25,
                               description="New vertices closer than this become one before the fill is made, so a "
                                           "corner a hair from its neighbour or from your floor's outline leaves no "
                                           "sliver or short step (your floor's vertices never move). 0.11 tiles is "
                                           "0.23 m at the game's tile; held under half the Resolution; 0 keeps every vertex")
    seed: IntProperty(name='Seed', default=0, min=0,
                      description="Another number gives another arrangement of the random parts: the outline's "
                                  "wobble, the rock's bumps and where the peaks stand")
    contour: BoolProperty(name='Contour Rows', default=True,
                          description='Cut the slopes into rows at level heights, the game\'s wall course apart (a tile in Spyro 1), so each slope '
                                      'climbs in rows whose seams run level round the mountain (textures layered up '
                                      'it line up, as on Spyro\'s mountains). Off: each slope is one strip of faces '
                                      'from the floor to the crest. A fill the rows would break is built without them, '
                                      'and the report says so')
    show_more: BoolProperty(name='More Settings', default=False, options={'SKIP_SAVE'}, description="Show or hide the rest of the settings. A Look sets them for you")

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.use_property_split = True
        lay.use_property_decorate = False
        lay.prop(self, 'look')
        if self.look != 'CUSTOM':
            box = lay.box()
            box.label(text=LOOKS[self.look][1], icon='INFO')
            box.label(text='Choose Custom to change the heights and walls yourself')
        else:
            col = lay.column()
            col.prop(self, 'fill')
            if self.fill in ('ROCK', 'PEAKS'):
                col.prop(self, 'rock_above')
                col.prop(self, 'peaks')
                if self.fill == 'ROCK':
                    col.prop(self, 'rim_variation')
                else:
                    col.prop(self, 'peak_spacing')
                    col.prop(self, 'skirt')
            elif self.fill == 'FLOOR':
                col.prop(self, 'ground_below')
            elif self.fill in ('TERRACE', 'RISE'):
                col.prop(self, 'terrace_step')
                col.prop(self, 'terrace_count')
            elif self.fill == 'WATER':
                col.prop(self, 'water_below')
                col.prop(self, 'water_depth')
            col.prop(self, 'outer')
            if self.outer == 'CLIFF' or self.fill == 'DROP':
                col.prop(self, 'drop')
            col.prop(self, 'panel')
        col = lay.column()
        col.prop(self, 'extent')
        col.prop(self, 'reach')
        col.prop(self, 'avoid')
        row = col.row()
        row.active = self.avoid
        row.prop(self, 'clearance')
        col.prop(self, 'top_role')
        col.prop(self, 'side_role')
        col.prop(self, 'contour')
        col.prop(self, 'seed')
        lay.prop(self, 'show_more', icon='TRIA_DOWN' if self.show_more else 'TRIA_RIGHT', emboss=False)
        if self.show_more:
            col = lay.column()
            col.prop(self, 'wobble')
            col.prop(self, 'resolution')
            col.prop(self, 'merge_close')

    def execute(self, context):
        """Fill as asked. A fill that would leave faults is built the nearest clean way instead, and says what it held
        (hold, warn or offer): without Contour Rows where they broke it, else with a held Resolution or Clearance
        (`_hold_faults`). A fill that is refused always says why."""
        self._contour_used, self._kept_clear = self.contour, False
        result = self._attempt(context)
        said, faults = self._guard_said, getattr(self, '_fill_faulted', ())
        if 'CANCELLED' in result and self._contour_used and faults:
            self._contour_used = False
            plain = self._attempt(context)
            if 'FINISHED' in plain:
                left = ('Contour Rows left out: cut into rows, this fill would leave faults ('
                        f'{said or "refused"}); it is built without them')
                self.report({'WARNING'}, KEPT_CLEAR + left if self._kept_clear else left)
                return plain
            self._contour_used = True
        if 'CANCELLED' in result and faults and not self._lowered:
            result, said = self._hold_faults(context, said, faults)
        if 'CANCELLED' in result and said:
            # every refusal says why: with Contour Rows on, a fill that found nothing to fill said nothing in earlier builds
            # (Floating Islands round a room's walled floor: 3 of 150 random fills in the builder sweep)
            if self._kept_clear:
                said = "With Keep Clear of Unselected off the fill ran into the level's other faces. " + said
            self.report({'WARNING'}, said)
        return result

    def _attempt(self, context):
        """Fill; when Keep Clear of Unselected is off and the fill would run into the level's other faces (a buried,
        crossing or shared face), fill again keeping clear of them and say so, instead of only refusing (a fill built
        into the level is never what was wanted). A refusal
        is left in `_guard_said` for `execute` to say."""
        self._ran_into_level = self._nothing = self._lowered = False
        self._fill_faulted, self._fill_cleared, self._fill_cell = (), 0, 0.0
        # every try is quiet (the guard keeps its refusal in `_guard_said`): only the fill that stands, or the reason
        # none could, is reported
        self._quiet_guard, self._guard_said, self._guard_faults = True, None, None
        try:
            result = self._fill(context)
            if 'CANCELLED' in result and self._ran_into_level and not self.avoid:
                self.avoid = self._kept_clear = True
                result = self._fill(context)
                if 'FINISHED' in result:
                    self.report({'WARNING'}, "With Keep Clear of Unselected off the fill ran into the level's other "
                                          f"faces; it was built keeping {self.clearance:.3g} tiles clear of them instead")
            if 'CANCELLED' in result and self._nothing and self.avoid and self._fill_cleared:
                result = self._hold_clearance(context, result)
        finally:
            self._quiet_guard = False
        return result

    def _hold_clearance(self, context, result):
        """Nothing was left to fill once Keep Clear of Unselected kept its Clearance round the level's other faces (a
        small level, a Clearance of three or four tiles: 9 of 150 random fills in the sweep): fill again with half,
        then a quarter of the Clearance, then the default half tile, and say what was used.
        The setting itself stays as asked, so dragging it in F9 is not fought."""
        asked, said = self.clearance, self._guard_said
        tries = [c for c in (asked / 2, asked / 4, 0.5) if 0.25 <= c < asked]
        tries = sorted(set(round(c, 4) for c in tries), reverse=True)
        try:
            for clearance in tries:
                self.clearance = clearance
                self._nothing, self._guard_said = False, None
                result = self._fill(context)
                if 'FINISHED' in result:
                    self.report({'WARNING'}, f"Clearance held to {E.plural(float(f'{clearance:.3g}'), 'tile')} from {asked:.3g}: at "
                                             f"{asked:.3g} Keep Clear of Unselected left nothing of Reach "
                                             f"{self.reach:.3g} to fill")
                    return result
                if not self._nothing:
                    # a smaller clearance found something to fill, but that fill would fault: say both (the faults
                    # are the smaller clearance's: no Clearance held higher than asked helps, `_hold_faults`)
                    self._guard_said = f"{said} (at {clearance:.3g} tiles: {self._guard_said})" if self._guard_said \
                        else said
                    self._lowered = True
                    return result
            self._guard_said = said
        finally:
            self.clearance = asked
        return result

    def _hold_faults(self, context, said, faults):
        """The fill would leave faults: build it again with one setting held, nearest first, and say what was held.
        Each puts right a cause found in the builder sweep's refusals: traced on a coarse grid, the
        fill's cliffs cut into the faces Keep Clear of Unselected keeps clear of (Resolution held to the default); the
        cliff into the gap behind a tall wall, taken down to the ground, has a row too deep in the slot to be seen (the
        cliffs stop where they did in earlier builds, part way down the wall); a Clearance of about a grid cell lets them,
        or leaves that slot too narrow to see into (Clearance raised by half a tile or a cell, then twice that); last,
        a finer trace. The settings themselves stay as asked, so dragging them in F9 is not fought. Returns (result,
        the refusal to say: None when a held try failed and the guard said why itself)."""
        asked = dict(resolution=self.resolution, clearance=self.clearance, _old_foot=False)
        words = ', '.join(FAULT_WORDS.get(key, key) for key in faults)
        tries = []
        # (a big selection traced on a coarser grid than asked is traced on it at any finer Resolution too)
        traced = asked['resolution'] >= getattr(self, '_fill_cell', 0.0) - 1e-6
        if traced and asked['resolution'] > HELD_RESOLUTION + 1e-6:
            tries.append(('resolution', HELD_RESOLUTION))
        if self.avoid and self._fill_cleared and getattr(self, '_fill_stacked', False):
            tries.append(('_old_foot', True))
        if self.avoid and self._fill_cleared:
            step = max(0.5, asked['resolution'])
            tries += [('clearance', asked['clearance'] + k * step) for k in (1, 2)]
        # last, as it is the slowest (four times the cells): a finer trace, where peaks meet or a rock strip between a
        # floor and the cliff is a cell or two wide (Snowy Peaks round separate floors: 2 of 180 refused until then)
        finer = max(MIN_RESOLUTION, round(min(asked['resolution'], HELD_RESOLUTION) / 2, 4))
        if traced and finer < min(asked['resolution'], HELD_RESOLUTION) - 1e-6:
            tries.append(('resolution', finer))
        tried, done = {}, []
        self._quiet_guard = True
        try:
            for name, value in tries:
                setattr(self, name, value)
                value = getattr(self, name)         # as the setting took it (Clearance stops at its 20-tile most)
                if (name, round(value, 4)) in done or (name != '_old_foot' and abs(value - asked[name]) < 1e-6):
                    setattr(self, name, asked[name])
                    continue
                done.append((name, round(value, 4)))
                self._clearance_held = name == 'clearance'
                self._nothing, self._guard_said, self._guard_faults = False, None, None
                self._fill_faulted, self._fill_cleared = (), 0
                result = self._fill(context)
                setattr(self, name, asked[name])
                if 'FINISHED' in result:
                    if name == '_old_foot':
                        held = ("Cliffs into the gap held to stop part way down the walls beside them: taken down to the "
                                f"ground beside the walls, the fill would leave {words}")
                    else:
                        what = 'Resolution' if name == 'resolution' else 'Clearance'
                        at = 'traced at' if name == 'resolution' else 'at'
                        held = (f"{what} held to {E.plural(float(f'{value:.3g}'), 'tile')} from {asked[name]:.3g}: {at} {asked[name]:.3g} the "
                                f"fill would leave {words}")
                    if self._kept_clear:
                        held = KEPT_CLEAR + held
                    self.report({'WARNING'}, held)
                    return result, None
                if not self._fill_faulted:
                    if self._guard_said is None and not self._nothing:
                        return {'CANCELLED'}, None  # the try failed and the guard reported it: one message
                    break               # refused for another reason (nothing left to fill): no nearer fill this way
                tried.setdefault(name, []).append(f'{value:.3g}')
        finally:
            self._quiet_guard = self._clearance_held = self._old_foot = False
            self.resolution, self.clearance = asked['resolution'], asked['clearance']
        if tried:
            held = ' or '.join('the cliffs stopping part way down the walls' if name == '_old_foot' else
                               f"{'Resolution' if name == 'resolution' else 'Clearance'} {' or '.join(values)} tiles"
                               for name, values in tried.items())
            said = (f"Fill would leave {words}, and still would held to {held}. Try a smaller floor selection or a "
                    "lower Rock Above; the mesh was left as it was")
        return {'CANCELLED'}, said

    @E.guarded
    def _fill(self, context):
        if self.look != 'CUSTOM':
            for k, v in LOOKS[self.look][2].items():
                setattr(self, k, v)
        self._fill_faulted, self._fill_cleared = (), 0
        ob, bm, paint, t = E.start(context)
        out = fill_gaps(ob, bm, paint, t, E.game_profile(context), self)
        if not out['faces']:
            self._nothing = True
            raise E.Refuse(_nothing_said(self, out['stats'].get('cleared', 0)))
        E.finish(ob, bm, select=out['faces'])
        E.record(ob, 'fill_gaps_rock', self)
        s = out['stats']
        for w in out['warnings'][:8]:
            self.report({'WARNING'}, w)
        what = {'ROCK': 'Rock', 'PEAKS': 'Peaks', 'FLOOR': 'Ground', 'DROP': 'Cliffs', 'TERRACE': 'Terraces',
                'RISE': 'Terraces', 'WATER': 'Water'}[self.fill]
        msg = (f"{what}: {E.plural(s['faces'], 'face')} round {E.plural(s['floors'], 'floor')}; "
               f"{s['welded']} of {s['outline']} outline vertices shared")
        if s.get('cleared'):
            msg += '; kept clear of unselected faces'
        if s.get('tiled'):
            msg += f"; {E.plural(s['tiled'], 'face')} on one atlas tile each"
        if s.get('merged'):
            msg += f"; {E.plural(s['merged'], 'close vertex', 'close vertices')} merged"
        if s.get('contoured'):
            msg += f"; slopes cut into rows ({E.plural(s['contoured'], 'face')} added)"
        if s['nonmanifold']:
            msg += f"; {E.plural(s['nonmanifold'], 'edge')} now meet 3+ faces (an old wall was already there)"
        self.report({'INFO'}, msg)
        return {'FINISHED'}


CLASSES = (PS1_OT_fill_gaps_rock,)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
