# SPDX-License-Identifier: GPL-3.0-or-later
"""Edit Mode builders that start from selected faces or openings.

* Raise Terrace / Sink Pool - lift or drop a face region by whole level steps, with one clean
  band of wall round it (rows by the wall-course rule). Sink can add the water as its own object. Surface: Paving
  with a small height (Whole Level Steps off) is a kerbed path or a causeway (a carved path).
* Steps from Faces        - now in edit_steps; it raises its treads with raise_region and the wall hold here.
* Grow Tower              - build upward from ground faces with matched rings, optional taper and spire.
* Cut Opening             - wall faces become a doorway, arch or cave mouth with real depth.

The mesh Tunnel between Openings is retired (Live Tunnel between Openings replaced it); `_loop_dir`, which way a
tunnel leaves an opening, stays for the live one.
"""
import math
from random import Random

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Matrix, Vector

from . import edit_common as E

UP = E.UP


_orient_world = E.orient_world      # one copy, in edit_common


def _world_normal(face, M):
    n = E.normal_matrix(M) @ face.normal
    return n.normalized() if n.length > 1e-12 else n


def snap_height(h, step):
    if step <= 0:
        return h
    return max(step, round(h / step) * step) if h > 0 else min(-step, round(h / step) * step)


def _fan_ok(pts, c, sign):
    """True when every triangle (a, b, c) of a fan from c round the outline turns the way the outline does: c sees the
    whole outline, so the fan neither overlaps nor flips."""
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        cross = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)
        if cross * sign <= 1e-9:
            return False
    return True


def _spire_centre(pts):
    """Where a spire's apex goes in plan: the middle of the outline when the fan from it is clean, else the nearest
    point the whole outline can be seen from (an L's inside corner side, for instance), else None. The outline is
    taken anticlockwise (the region lies on its left)."""
    n = len(pts)
    area2 = sum(pts[i].x * pts[(i + 1) % n].y - pts[(i + 1) % n].x * pts[i].y for i in range(n))
    if abs(area2) < 1e-12:
        return None
    sign = 1.0 if area2 > 0 else -1.0
    mid = sum(pts, Vector()) / n
    if _fan_ok(pts, mid, sign):
        return mid
    # the area's own centroid, then a grid over the outline's box, nearest the vertex mean first
    cx = sum((pts[i].x + pts[(i + 1) % n].x) * (pts[i].x * pts[(i + 1) % n].y - pts[(i + 1) % n].x * pts[i].y)
             for i in range(n)) / (3 * area2)
    cy = sum((pts[i].y + pts[(i + 1) % n].y) * (pts[i].x * pts[(i + 1) % n].y - pts[(i + 1) % n].x * pts[i].y)
             for i in range(n)) / (3 * area2)
    z = mid.z
    first = Vector((cx, cy, z))
    if _fan_ok(pts, first, sign):
        return first
    lo_x, hi_x = min(p.x for p in pts), max(p.x for p in pts)
    lo_y, hi_y = min(p.y for p in pts), max(p.y for p in pts)
    best, best_d = None, math.inf
    steps = 24
    for i in range(steps + 1):
        for j in range(steps + 1):
            c = Vector((lo_x + (hi_x - lo_x) * i / steps, lo_y + (hi_y - lo_y) * j / steps, z))
            d = (c - first).length
            if d < best_d and _fan_ok(pts, c, sign):
                best, best_d = c, d
    return best


# ---------------------------------------------------------------------------
# Raise / sink a region (shared)
# ---------------------------------------------------------------------------

def raise_region(paint, ob, faces, dz, course, panel, lean, wall_role='rock', top_role=None,
                 taper=1.0, rows=None, keep_top_tint=False, slide=False, steady=True):
    """Move a face region by dz (world units) and build its wall band. Returns a dict:
    top (the moved faces), walls (new wall faces), loops (boundary loops of the moved region),
    original (world positions of every region vertex before the move).
    With keep_top_tint, wall lighting also leaves the copied top vertices' point Tint alone.
    With `slide` (raising, upright, one row), where the region's edge is the foot of a wall already there, the region
    climbs that wall instead of standing a new wall on it: the wall's upright edges are split at the new height, the
    wall is cut across between them and the part below goes (see _slide_up_walls). With `steady`, the loops start and
    loose parts go the same way every run (E.region_boundary_loops, E.remove_loose), so the mesh's edge order does
    too: every builder passes it (left out, the order followed memory addresses and a seeded chain picked other
    edges on the next step)."""
    bm = paint.bm
    M = ob.matrix_world
    inv = M.inverted_safe()
    t = paint.tile
    region = list(dict.fromkeys(f for f in faces if f.is_valid))
    if not region:
        return dict(top=[], walls=[], loops=[], original={})
    loops = [_region_on_left(vs, es, region, M) for vs, es in E.region_boundary_loops(region, steady=steady)]
    # in the region's own order, not set (memory) order: the centre a taper scales about is a sum over these, and a
    # sum in another order differs in its last bit, so a flared tower's corner moved one float step between two
    # builds with the same seed (test_edge_wobble_builders failed about one run in seven); the top copies are made in
    # this order too
    bverts = dict.fromkeys(v for vs, _es in loops for v in vs)
    rverts = dict.fromkeys(v for f in region for v in f.verts)
    interior = [v for v in rverts if v not in bverts]
    original = {v: M @ v.co for v in rverts}
    old_edges = {e for f in region for e in f.edges}
    centre = sum(original.values(), Vector()) / len(original)

    # inward plan direction at each boundary vertex (region lies on the left of each loop)
    inward = {}
    for vs, _es in loops:
        pts = [original[v] for v in vs]
        for v, r in zip(vs, E.mitre_normals(pts, True)):
            inward[v] = -r
    segs = _plan_segments(loops, original)
    tl = math.tan(lean) * _lean_share(loops, original, inward, interior, segs, math.tan(lean) * abs(dz)) if lean else 0.0
    # the region's own vertices make way for a leaning wall: they keep ahead of its far end (see _make_way)
    shift = _make_way(rverts, original, segs, tl * abs(dz), t) if tl else {}
    n_rows = rows or E.row_count(abs(dz) / t, course, panel)

    def place(p, frac, boundary_v=None):
        """World position of a point of the region `frac` of the way up."""
        q = p.copy()
        if taper != 1.0:
            s = 1.0 + (taper - 1.0) * frac
            q.x = centre.x + (q.x - centre.x) * s
            q.y = centre.y + (q.y - centre.y) * s
        if boundary_v is not None and tl:
            q += (inward[boundary_v] + shift.get(boundary_v, Vector()) / (tl * abs(dz))) * (tl * abs(dz) * frac)
        q.z += dz * frac
        return q

    chains, below, big_at_start = {}, [], set()
    if slide and dz > 0 and not tl and taper == 1.0 and n_rows == 1:
        # n-gons the mesh had where the climb can reach: a face the climb changes holds one of the region's edge
        # vertices (a climbed wall's edge rises from one); far n-gons are never looked at again (below)
        big_at_start = {f for v in bverts for f in v.link_faces if len(f.verts) > 4}
        chains, below = _slide_up_walls(M, region, loops, original, dz, t)
    # top copies of boundary vertices (or the cut a wall the region climbs was given), then the region rebuilt on them
    top = {v: chains[v][-1] if v in chains else bm.verts.new(inv @ place(original[v], 1.0, v), v) for v in bverts}
    if keep_top_tint and paint.vert_col is not None:
        paint.original_verts.update(top.values())
    new_region, replaced = [], []
    for f in region:
        if not any(v in top for v in f.verts):
            new_region.append(f)            # wholly inside the region: it just moves with its vertices
            if top_role:
                paint.set_role(f, top_role)
            continue
        vs = [top.get(v, v) for v in f.verts]
        nf = bm.faces.new(vs, f)
        for ln, lo in zip(nf.loops, f.loops):
            ln.copy_from(lo)
        if top_role:
            paint.set_role(nf, top_role)
        new_region.append(nf)
        replaced.append(f)
    E.kill_faces(bm, replaced)          # as delete(FACES_ONLY), without walking the whole level
    if below:
        # the walls' parts below the cut, where the region now stands against them
        gone_edges = {e for f in below for e in f.edges}
        gone_verts = {v for f in below for v in f.verts}
        E.kill_faces(bm, below)
        # a foot or a vertex up a climbed edge may still be a side wall's corner: those go at the end if unused
        E.remove_loose(bm, gone_edges | old_edges, gone_verts - set(bverts) - {v for c in chains.values() for v in c},
                       steady=steady)
    E.remove_loose(bm, old_edges, steady=steady)     # keeps its vertices: the old boundary is the wall's foot
    for v in interior:
        if v.is_valid:
            v.co = inv @ place(original[v] + shift.get(v, Vector()), 1.0)

    # columns and the wall band
    cols = {}
    for v in bverts:
        if v in chains:
            cols[v] = chains[v]             # up the old wall's own edges
            continue
        col = [v]
        for k in range(1, n_rows):
            col.append(bm.verts.new(inv @ place(original[v], k / n_rows, v)))
        col.append(top[v])
        cols[v] = col
    walls = []
    new_loops = []
    for vs, _es in loops:
        pts = [original[v] for v in vs]
        along = E.cumulative(pts + [pts[0]])
        n = len(vs)
        for i in range(n):
            a, b = vs[i], vs[(i + 1) % n]
            d = E.flat(original[b] - original[a])
            outward = Vector((d.y, -d.x, 0.0))
            want = outward if dz > 0 else -outward
            if a in chains and b in chains and not E.edge_between(a, b):
                continue                    # climbed the wall here: the wall below the cut went
            if a in chains and len(chains[a]) > 2 or b in chains and len(chains[b]) > 2:
                # one row whose side runs up an old wall's edge through that wall's own vertices
                ring = [a] + cols[b] + cols[a][:0:-1]
                wp = [M @ q.co for q in ring]
                ua = along[i] / t
                ub = along[i + 1] / t
                uvs = [(ua, wp[0].z / t)] + [(ub, q.z / t) for q in wp[1:len(cols[b]) + 1]] + \
                      [(ua, q.z / t) for q in wp[len(cols[b]) + 1:]]
                light = [0.7 + 0.35 * max(0.0, min(1.0, (q.z - wp[0].z) / dz)) for q in wp]
                f = paint.face(ring, wall_role, next((f for f in a.link_faces if f.is_valid), None), light, uvs, 'face')
                if f is not None:
                    _orient_world(f, M, want)
                    walls.append(f)
                continue
            for k in range(n_rows):
                quad = [cols[a][k], cols[b][k], cols[b][k + 1], cols[a][k + 1]]
                wp = [M @ q.co for q in quad]
                uvs = [(along[i] / t, wp[0].z / t), (along[i + 1] / t, wp[1].z / t),
                       (along[i + 1] / t, wp[2].z / t), (along[i] / t, wp[3].z / t)]
                lo_f, hi_f = (k / n_rows, (k + 1) / n_rows) if dz > 0 else (1 - k / n_rows, 1 - (k + 1) / n_rows)
                light = [0.7 + 0.35 * lo_f] * 2 + [0.7 + 0.35 * hi_f] * 2
                top_row = k == n_rows - 1 if dz > 0 else k == 0
                foot_row = k == 0 if dz > 0 else k == n_rows - 1
                band = 'face' if n_rows == 1 else 'crest' if top_row else 'foot' if foot_row else 'face'
                example = next((f for f in a.link_faces if f.is_valid), None)
                f = paint.face(quad, wall_role, example, light, uvs, band)
                if f is not None:
                    _orient_world(f, M, want)
                    walls.append(f)
        new_loops.append([top[v] for v in vs])
    # the level's n-gons before the merge come from the merge's own bulk read, and only the faces round what it
    # changed are looked at after: two Python passes over every face of a big level were a large share of a raise
    big_before, merge_touched = set(), []
    merged = merge_into_walls(bm, M, walls, t, ngons=big_before, touched_out=merge_touched) if not tl else 0
    if merged:
        # an old wall beside the region (a room's wall at the floor's edge) was cut at the new wall's rows where the
        # new wall replaced it, and the wall face next along took those cuts' corners on its side edge: a 5-gon or
        # more (raising a floor patch against a room's wall was refused for it). n-gons the mesh had are left.
        region_faces = set(new_region)
        E.quads_from_ngons(bm, [f for f in _faces_round(bm, merge_touched) if len(f.verts) > 4
                                and f not in big_before and f not in region_faces])
    if chains:
        E.remove_loose(bm, (), [v for c in chains.values() for v in c])     # feet left between two climbed walls
        # side walls up a climbed edge with the wall's own vertices on it, and the wall faces beside a cut that took
        # its corner on their side edge: back to quads and triangles. n-gons the mesh had are left
        keep = set(new_region) | big_at_start
        reach = [v for c in chains.values() for v in c] + list(bverts) + list(top.values())
        E.quads_from_ngons(bm, [f for f in _faces_round(bm, reach) if len(f.verts) > 4 and f not in keep])
    walls = [f for f in walls if f.is_valid]
    return dict(top=new_region, walls=walls, loops=new_loops, original=original, inward=inward,
                boundary=loops, merged=merged, lean_tan=tl, lean=math.atan(tl), shift=shift)


def _faces_round(bm, verts):
    """The faces using any of `verts` (the still-valid ones), each once, in mesh order (as a pass over bm.faces
    would give them: the triangulate and rejoin after depends on the order)."""
    return E.in_mesh_order(bm, list(dict.fromkeys(f for v in verts if v.is_valid for f in v.link_faces)))


def _slide_up_walls(M, region, loops, original, dz, tile):
    """Where a raised region's edge is the foot of a wall already there (the one face across it, steeper than 60
    degrees, leaning or not, in one course or several), make the region climb that wall: each boundary vertex at its
    foot follows the wall's own upright edge (through its courses) to the new height, where the edge is split, and the
    wall face there is cut across between the two. Returns ({vertex: [it, the wall's vertices it passes, its new top]},
    the wall faces below the cuts to delete). Only edges whose two ends both climb, with a face to cut across between
    them, slide; the rest are built as usual (and merge_into_walls may still take them)."""
    tol = 1e-3 * tile
    inv = M.inverted_safe()
    nmat = E.normal_matrix(M)
    inside = set(region)

    def steep_up(a, b):
        pa, pb = M @ a.co, M @ b.co
        rise = pb.z - pa.z
        return rise > tol and rise > 2.5 * (pb - pa).to_2d().length       # within about 22 degrees of upright

    found = {}

    def climb(v, wall, foot):
        """[v, ...] up the wall's upright edge from v and the edge where the new height falls, or None."""
        start = [e for e in v.link_edges if e is not foot and wall in e.link_faces]
        if len(start) != 1:
            return None
        key = (v, start[0])
        if key in found:
            return found[key]
        target = original[v].z + dz
        path, cur, edge = [v], v, start[0]
        for _ in range(12):
            u = edge.other_vert(cur)
            if any(f in inside for f in edge.link_faces) or not steep_up(cur, u):
                break
            if (M @ u.co).z >= target - tol:
                if (M @ cur.co).z > target - 0.02 * tile:
                    break                   # the cut would fall a hair above a vertex already there
                found[key] = (path, edge, cur, target)
                return found[key]
            ahead = (M @ u.co - M @ cur.co).normalized()
            nxt = [e for e in u.link_edges if e is not edge and steep_up(u, e.other_vert(u))
                   and not any(f in inside for f in e.link_faces)]
            if not nxt:
                break
            path.append(u)
            edge = max(nxt, key=lambda e: (M @ e.other_vert(u).co - M @ u.co).normalized().dot(ahead))
            cur = u
        found[key] = None
        return None

    plans, chosen = [], {}
    for vs, _es in loops:
        n = len(vs)
        for i in range(n):
            a, b = vs[i], vs[(i + 1) % n]
            foot = E.edge_between(a, b)
            if foot is None:
                continue
            outside = [f for f in foot.link_faces if f not in inside]
            if len(outside) != 1 or abs((nmat @ outside[0].normal).normalized().z) >= 0.5:
                continue
            wall = outside[0]
            ca, cb = climb(a, wall, foot), climb(b, wall, foot)
            if not ca or not cb:
                continue
            # the face the cut runs across: holds both chains' last edges (or their ends, when they land on a vertex)
            ends_a = set(ca[1].link_faces) - inside
            ends_b = set(cb[1].link_faces) - inside
            common = ends_a & ends_b
            if len(common) != 1:
                continue
            if chosen.setdefault(a, ca) is not ca or chosen.setdefault(b, cb) is not cb:
                continue                    # a vertex climbing two different edges: not here
            plans.append((a, b, foot))
    # Two vertices whose climbs end at one place (the two sides of a sliver of wall meeting at its tip, or two
    # climbs up one edge) would get one top between them, and a region face holding both would be rebuilt with a
    # vertex twice ("found the same BMVert used multiple times"): those edges are built as usual instead.
    def end_of(v):
        _path, edge, cur, target = chosen[v]
        u = edge.other_vert(cur)
        return u if abs((M @ u.co).z - target) <= tol else edge
    while plans:
        ends = {}
        for v in dict.fromkeys(x for a, b, _foot in plans for x in (a, b)):
            ends.setdefault(end_of(v), []).append(v)
        shared = {v for vs in ends.values() if len(vs) > 1 for v in vs}
        if not shared:
            break
        plans = [p for p in plans if p[0] not in shared and p[1] not in shared]
    if not plans:
        return {}, []

    # split each climbing vertex's last edge at its new height, in the plans' order (a set of vertices goes in
    # memory order, which differs from run to run)
    tops = {}
    for v in dict.fromkeys(x for a, b, *_rest in plans for x in (a, b)):
        _path, edge, cur, target = chosen[v]
        u = edge.other_vert(cur)
        pc, pu = M @ cur.co, M @ u.co
        if abs(pu.z - target) <= tol:
            tops[v] = u
            continue
        fac = (target - pc.z) / (pu.z - pc.z)
        _e, nv = bmesh.utils.edge_split(edge, cur, fac)
        nv.co = inv @ (pc + (pu - pc) * fac)
        tops[v] = nv
    chains = {v: chosen[v][0] + [tops[v]] for v in tops}

    # cut each wall across between its two tops, and take what lies below the cut
    below = set()
    for a, b, foot in plans:
        ta, tb = tops[a], tops[b]
        cut = E.edge_between(ta, tb)
        if cut is None:
            shared = [f for f in ta.link_faces if f in tb.link_faces and f not in inside]
            if len(shared) != 1:
                continue
            try:
                _f, loop = bmesh.utils.face_split(shared[0], ta, tb)
            except (ValueError, RuntimeError):
                continue
            cut = loop.edge
        sides = {E.edge_between(p, q) for c in (chains[a], chains[b]) for p, q in zip(c, c[1:])}
        stop = sides | {cut, foot}
        # the cut may have kept the old face for its upper part: start from the face on the foot
        foot_faces = [f for f in foot.link_faces if f not in inside]
        if len(foot_faces) != 1:
            continue
        part, stack = set(foot_faces), list(foot_faces)
        while stack and len(part) <= 24:
            for e in stack.pop().edges:
                if e in stop:
                    continue
                for f in e.link_faces:
                    if f not in part and f not in inside:
                        part.add(f)
                        stack.append(f)
        top_z = max((M @ ta.co).z, (M @ tb.co).z) + tol
        if len(part) > 24 or any((M @ v.co).z > top_z for f in part for v in f.verts):
            continue                        # the cut did not close the part off: leave this wall alone
        below |= part
    if not below:
        return {}, []
    # vertices whose walls were all left alone keep a vertex on their edge but build as usual
    climbed = {v for f in below for v in f.verts}
    return {v: c for v, c in chains.items() if v in climbed}, list(below)


LEAN_SHARE = 0.4    # a leaning wall's foot or top comes in at most this share of the way across the region


def _plan_segments(loops, original):
    segs = []
    for vs, _es in loops:
        pts = [original[v] for v in vs]
        segs += [(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]
    return segs


def _ray(p, u, segs, skip=None):
    """Plan distance from p along the unit XY direction u to the nearest boundary segment ahead (inf: none)."""
    best = math.inf
    for a, b in segs:
        if skip is not None and ((a - skip).length < 1e-9 or (b - skip).length < 1e-9):
            continue
        e = Vector((b.x - a.x, b.y - a.y))
        den = u.x * e.y - u.y * e.x
        if abs(den) < 1e-12:
            continue
        w = Vector((a.x - p.x, a.y - p.y))
        s_ = (w.x * e.y - w.y * e.x) / den          # along the ray
        r_ = (w.x * u.y - w.y * u.x) / den          # along the segment
        if s_ > 1e-9 and -1e-9 <= r_ <= 1 + 1e-9:
            best = min(best, s_)
    return best


def _nearest_edge(p, segs):
    """(plan distance, unit XY direction from the nearest boundary point to p) for a point inside the region."""
    best, away = math.inf, None
    for a, b in segs:
        e = Vector((b.x - a.x, b.y - a.y))
        w = Vector((p.x - a.x, p.y - a.y))
        k = max(0.0, min(1.0, w.dot(e) / e.length_squared)) if e.length_squared > 1e-18 else 0.0
        d = w - e * k
        if d.length < best:
            best, away = d.length, d
    if away is None or best < 1e-9:
        return best, None
    return best, away / best


def _half_width(p, segs):
    """Distance d from an inner point to the nearest boundary, the unit direction away from it, and h: half the
    width of the region through p that way (the leaning walls from both sides meet at h)."""
    d, u = _nearest_edge(p, segs)
    if u is None:
        return d, None, 0.0
    far = _ray(p, u, segs)
    return d, u, (d + far) / 2 if far < math.inf else d


def _lean_share(loops, original, inward, interior, segs, offset):
    """How much of a Lean the region has room for (1: all of it). Every boundary vertex comes in along its mitre by
    `offset` at the far end of the wall; that stays within LEAN_SHARE of the way to the boundary straight across from
    it, and within twice that share of the half width through each of the region's inner vertices, so walls leaning
    in from both sides never meet or cross (a sunk pool a tile wide with a 0.5 Lean, 2 tiles deep, had its floor
    turned inside out)."""
    if offset <= 0:
        return 1.0
    share = 1.0
    for vs, _es in loops:
        for v in vs:
            d = inward[v]
            if d.length < 1e-9:
                continue
            p = original[v]
            room = _ray(p, Vector((d.x, d.y)).normalized(), segs, skip=p)
            if room < math.inf:
                share = min(share, LEAN_SHARE * room / (d.length * offset))
    for v in interior:
        _d, u, h = _half_width(original[v], segs)
        if u is not None:
            share = min(share, 2 * LEAN_SHARE * h / offset)
    return max(min(share, 1.0), 0.0)


def _make_way(verts, original, segs, offset, tile):
    """Plan shifts for the region's vertices when the boundary comes in by `offset` (a Lean): a vertex within
    reach of a leaning wall moves away from it (a boundary vertex along its own side, as it comes in), keeping its order across the region. Against each side, a vertex d
    from it goes to offset + d * (R - offset) / R, R being the reach (the offset plus a tile, at most the half width
    across from that side), so the first row of tiles keeps clear of the wall's far end and vertices beyond the reach
    stay where they are. Sides facing different ways each push (both, near a corner); sides facing the same way push
    once. Without this, a Lean coming in further than the first row (a tile, on a tile grid) folded the floor over the
    wall, and a corner coming in further than the next boundary vertex crossed it."""
    shift = {}
    if offset <= 0:
        return shift
    sides = []
    for a, b in segs:
        e = Vector((b.x - a.x, b.y - a.y))
        if e.length < 1e-9:
            continue
        sides.append((a, e, Vector((-e.y, e.x)) / e.length))     # the region lies on the left: this is inward
    for v in verts:
        p = original[v]
        pushes = {}
        for a, e, n in sides:
            w = Vector((p.x - a.x, p.y - a.y))
            d = w.dot(n)
            k = w.dot(e) / e.length
            if d <= 1e-6 * tile or k < -offset or k > e.length + offset:
                continue                            # behind this side, or past its ends by more than the Lean
            far = _ray(p, n, segs)
            h = (d + far) / 2 if far < math.inf else d
            reach = min(h, offset + max(offset, tile))
            if reach <= offset or d >= reach:
                continue
            push = offset + d * (reach - offset) / reach - d
            key = (round(n.x, 3), round(n.y, 3))
            pushes[key] = max(pushes.get(key, 0.0), push)
        if pushes:
            s_ = Vector((0.0, 0.0, 0.0))
            for (nx, ny), push in pushes.items():
                s_ += Vector((nx, ny, 0.0)) * push
            shift[v] = s_
    return shift


def merge_into_walls(bm, M, walls, tile, ngons=None, touched_out=None):
    """Where a new wall face lies on a wall that is already there (a terrace raised at the foot of a cliff, a pool
    sunk at a ledge's rim, a tower grown against a cliff), the two cover each other: both are taken out, the old
    wall cut at the new face's edges first if it reaches past them, and the edges left welded, so the new top (or
    the pool floor) meets the old wall on a shared edge, as in the levels, instead of standing a face on a face.
    Returns how many new wall faces went. Given a set as `ngons`, the level's n-gons before the merge are added to it
    (from the bulk read the merge makes anyway); given a list as `touched_out`, the vertices of every face the merge
    cut, removed or welded are added to it: a face whose corners the merge changed has one of them."""
    tol = 1e-3 * tile
    new = set(walls)
    up = Vector((0.0, 0.0, 1.0))
    nmat = M.to_3x3().inverted_safe().transposed()
    inv = M.inverted_safe()

    def frame(f):
        n = (nmat @ f.normal).normalized()
        pts = [M @ v.co for v in f.verts]
        return n, pts

    def bounds(f):
        pts = [M @ v.co for v in f.verts]
        return (Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))),
                Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))))

    # the faces a new wall could lie on are upright (under_w wants them in the new wall's plane, and a new wall
    # leans less than nz 0.05): their bounds once, not every face's for every new wall (#251: this scan was most of
    # Raise Terrace's, Steps from Faces' and Grow Tower's time on a 2,800-face level). Faces a cut makes or changes
    # are measured again. Only faces reaching into the new walls' joint bounds can be under one, and those are found
    # in one bulk read (E.faces_in_box): measuring every upright face of a 42,000-face level full of walls was still
    # most of a run, and every run again while a setting is dragged in F9
    if not walls:
        return 0
    ends = [bounds(w) for w in walls if w.is_valid]
    if not ends:
        return 0
    box_lo = Vector((min(b[0].x for b in ends), min(b[0].y for b in ends), min(b[0].z for b in ends)))
    box_hi = Vector((max(b[1].x for b in ends), max(b[1].y for b in ends), max(b[1].z for b in ends)))
    upright = {}
    for f in E.faces_in_box(bm, M, box_lo, box_hi, tol, ngons=ngons):
        if not f.hide and f not in new and abs((nmat @ f.normal).normalized().z) < 0.1:
            upright[f] = bounds(f)
    gone_new, touched = [], []
    made = {v for f in walls for v in f.verts}
    for w in list(walls):
        if not w.is_valid:
            continue
        n, pts = frame(w)
        if abs(n.z) > 0.05:
            continue
        along = n.cross(up).normalized()
        u = [p.dot(along) for p in pts]
        z = [p.z for p in pts]
        u0, u1, z0, z1 = min(u), max(u), min(z), max(z)
        d = pts[0].dot(n)
        lo, hi = Vector((min(p.x for p in pts), min(p.y for p in pts), z0)), \
            Vector((max(p.x for p in pts), max(p.y for p in pts), z1))

        mine = [Vector((u_, z_)) for u_, z_ in zip(u, z)]

        def under_w(f):
            if f in new or not f.is_valid or f.hide:
                return False
            fn, fp = frame(f)
            if abs(abs(fn.dot(n)) - 1.0) > 1e-4 or any(abs(q.dot(n) - d) > tol for q in fp):
                return False
            fu = [q.dot(along) for q in fp]
            fz = [q.z for q in fp]
            if not (min(fu) < u1 - tol and max(fu) > u0 + tol and min(fz) < z1 - tol and max(fz) > z0 + tol):
                return False
            # the faces themselves must overlap, not just their bounds: a wall stacked on a wall in the same plane
            # (the next tread's side above the last one's, on a sloping floor) shares a sloping edge with it, and
            # the bounds of the two overlap by that slope; cutting the lower one there split the shared column
            return _overlap_2d(mine, [Vector((a_, b_)) for a_, b_ in zip(fu, fz)], tol)

        hits = [f for f, (flo, fhi) in list(upright.items()) if f.is_valid and not f.hide and all(
            lo[i] - tol <= fhi[i] and flo[i] <= hi[i] + tol for i in range(3)) and under_w(f)]
        if not hits:
            continue
        # cut what reaches past the new face: horizontal planes at its top and foot, vertical ones at its ends
        cuts = [(inv @ Vector((0, 0, zc)), (nmat.inverted_safe().transposed() @ up)) for zc in (z0, z1)]
        for uc in (u0, u1):
            point = M @ w.verts[0].co
            point = point + along * (uc - point.dot(along))
            cuts.append((inv @ point, (M.to_3x3().transposed() @ along).normalized()))
        pieces = hits
        for co, no in cuts:
            if not E.bisect_would_cut(bm, pieces, co, no, tol * 0.5):
                # nothing reaches past this plane (the usual case: the old wall's rows end where the new face does):
                # the operator would walk the whole level to change nothing, and hand the faces back in mesh order
                pieces = E.in_mesh_order(bm, pieces)
                for f in pieces:
                    upright[f] = bounds(f)
                continue
            # in the pieces' own order (a set's order is memory order, and the operator's result follows it)
            geom = list(dict.fromkeys(e for f in pieces if f.is_valid for e in f.edges)) + \
                list(dict.fromkeys(v for f in pieces if f.is_valid for v in f.verts)) + [f for f in pieces if f.is_valid]
            out = bmesh.ops.bisect_plane(bm, geom=geom, plane_co=co, plane_no=no, dist=tol * 0.5)
            pieces = [g for g in out['geom'] if isinstance(g, bmesh.types.BMFace)] + [f for f in pieces if f.is_valid]
            pieces = list(dict.fromkeys(f for f in pieces if f.is_valid))
            for f in pieces:
                upright[f] = bounds(f)
        if touched_out is not None:
            touched_out.extend(v for f in pieces if f.is_valid for v in f.verts)
        inside = []
        for f in pieces:
            c = M @ f.calc_center_median()
            if under_w(f) and u0 - tol <= c.dot(along) <= u1 + tol and z0 - tol <= c.z <= z1 + tol:
                inside.append(f)
        if not inside:
            continue
        touched.extend(v for f in inside + [w] for v in f.verts)
        E.kill_faces(bm, inside + [w])
        gone_new.append(w)
    if not gone_new:
        return 0
    live = list(dict.fromkeys(v for v in touched if v.is_valid))
    bmesh.ops.remove_doubles(bm, verts=live, dist=tol)
    live = [v for v in live if v.is_valid]
    loose = list(dict.fromkeys(e for v in live for e in v.link_edges if not e.link_faces))
    if loose:
        bmesh.ops.delete(bm, geom=loose, context='EDGES')
    stray = [v for v in live if v.is_valid and not v.link_edges]
    if stray:
        bmesh.ops.delete(bm, geom=stray, context='VERTS')
    # the new walls' side edges now stand open against the old wall, which has its own rows there (a cliff's
    # courses up a tower's corner): an open edge that has another open vertex lying on it is split there and the
    # two welded, so nothing is left on an edge it is not part of
    E.weld_open_tees(bm, list(live) + [v for v in made if v.is_valid], M, tol)
    if touched_out is not None:
        touched_out.extend(live)
        touched_out.extend(v for v in made if v.is_valid)
    return len(gone_new)


def _overlap_2d(a, b, eps):
    """Whether two flat polygons (2D points, the first convex) overlap with positive area: a separating-axis test,
    so polygons that only share an edge or a corner do not. The second is taken as its convex hull."""
    for poly in (a, b):
        for p, q in zip(poly, poly[1:] + poly[:1]):
            axis = Vector((p.y - q.y, q.x - p.x))
            if axis.length <= eps:
                continue
            axis.normalize()
            pa, pb = [s.dot(axis) for s in a], [s.dot(axis) for s in b]
            if min(max(pa), max(pb)) - max(min(pa), min(pb)) <= eps:
                return False
    return True


def _region_on_left(vs, es, region, M):
    """Order a boundary loop so the region lies on its left in world plan view (face winding alone
    says the opposite on a mirrored object, or when the faces point down)."""
    region = set(region)
    vote = 0.0
    n = len(vs)
    for i in range(n):
        a, b = vs[i], vs[(i + 1) % n]
        e = E.edge_between(a, b)
        if e is None:
            continue
        pa, pb = M @ a.co, M @ b.co
        for f in e.link_faces:
            if f in region:
                c = M @ f.calc_center_median()
                vote += (pb.x - pa.x) * (c.y - pa.y) - (pb.y - pa.y) * (c.x - pa.x)
    if vote < 0:
        vs = [vs[0]] + vs[1:][::-1]
        es = es[::-1]
    return vs, es


GUARD_KEYS = E.GEOMETRY_CHECKS          # what the guard checks after a build


def _flare_that_fits(context, ob, bm, faces, dz, course, panel, surface, taper, rows, tile, steps=7):
    """(Top Scale to build with, the scale asked for when it was held, else None). A flared tower (Top Scale above 1)
    whose wider top would run into the walls or faces beside it, so that Check Level Mesh would find a fault the mesh
    did not have, is held to the widest top that adds none: the tower is built on copies of the mesh, the scale
    halved towards 1 between a top that fits and one that does not. When even a straight tower (1) would add a fault,
    the flare is not the cause: the scale asked for is kept and the guard says what is wrong."""
    from . import mesh_workshop
    bm.faces.index_update()
    picks = [f.index for f in faces]

    def fits(scale):
        trial = bm.copy()
        try:
            trial.faces.ensure_lookup_table()
            raise_region(E.Paint(context, ob, trial, tile), ob, [trial.faces[i] for i in picks], dz, course, panel,
                         0.0, surface, taper=scale, rows=rows, steady=True)
            # counted where the tower is (guard_region): a flared tower on a big level tried up to nine tops, each
            # with an audit of the whole mesh
            before, after, _how = mesh_workshop.level_change(context, ob, bm, trial, GUARD_KEYS)
        finally:
            trial.free()
        return not any(after[k] > before[k] for k in GUARD_KEYS)

    if fits(taper) or not fits(1.0):
        return taper, None
    lo, hi = 1.0, taper
    for _ in range(steps):
        mid = (lo + hi) / 2
        if fits(mid):
            lo = mid
        else:
            hi = mid
    return (1.0 if lo < 1.01 else lo), taper           # a hundredth of flare is no flare: straight walls


def _region_or_warn(op, bm):
    faces = E.selected_faces(bm)
    if not faces:
        op.report({'WARNING'}, 'Select faces first (Face Select, 3)')
    return faces


# Raise Terrace / Sink Pool's Surface: (wall role, top role); a top role of None keeps the faces' own surface.
# Paving with a small height and Whole Level Steps off is a kerbed path (or a causeway raised): the retired Carve
# A path is this with one row; height 0 (only the surface) is Set Selected Surface.
SURFACES = [('KEEP', 'Keep (Rock Wall)', 'The faces keep their surface; the new wall is rock'),
            ('PAVING', 'Paving', 'The faces and the new wall become Paving: a path sunk by a kerb, or a causeway'),
            ('GRASS', 'Grass Top', 'The faces become grass; the new wall is rock'),
            ('ROCK', 'Rock', 'The faces and the new wall become rock')]
SURFACE_ROLES = {'KEEP': ('rock', None), 'PAVING': ('paving', 'paving'), 'GRASS': ('rock', 'grass'),
                 'ROCK': ('rock', 'rock')}


def _refuse_corner_touch(ob, faces, tile):
    """Refuse a selection whose faces meet at a corner only (wedges picked round a plaza's centre, or a patch that comes
    round to touch itself): raised or sunk, four wall faces would stand on one upright edge there. Said up front,
    where the check after the build could only say "an edge shared by three faces"."""
    touches = E.corner_touches(faces)
    if touches:
        p = ob.matrix_world @ touches[0].co
        where = f'x {p.x / tile:.1f}, y {p.y / tile:.1f}'
        more = f' and {len(touches) - 1} more' if len(touches) > 1 else ''
        raise E.Refuse(f'The selected faces meet at a corner only (at {where}{more}): raised or sunk, four walls would '
                       f'stand on one edge there. Add a face beside that corner to the selection, or leave one of the '
                       f'faces meeting there out')


class PS1_OT_raise_terrace(bpy.types.Operator):
    """Lift (Raise Terrace) or drop (Sink Pool) the selected faces by Height tiles (whole level steps unless Whole
Level Steps is off). The region keeps its faces and gains one clean band of wall round it, sharing the
surrounding ground's vertices. A terrace that
would run into the level is held: a smaller Lean, a lower Height, or the faces at a wall's foot left where they were"""
    bl_idname = 'ps1.raise_terrace'
    check_generated_geometry = True
    bl_label = 'Raise Terrace / Sink Pool'
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(name='Mode', items=[
        ('RAISE', 'Raise Terrace', 'Lift the faces; the new wall faces outwards'),
        ('SINK', 'Sink Pool', 'Drop the faces; the new wall faces inwards')], default='RAISE')
    height: FloatProperty(name='Height (tiles)', step=25, default=1.0, min=0.01, max=200.0,
                          description='How far the faces move up (Raise Terrace) or down (Sink Pool). With Whole '
                                      "Level Steps on, it is rounded to the game's level step")
    snap: BoolProperty(name='Whole Level Steps', default=True,
                       description="Round the height to the game's level step (Spyro 1: 0.5 tile)")
    lean: FloatProperty(name='Lean', subtype='ANGLE', default=0.0, min=0.0, max=math.radians(45),
                        description='Lean the new wall back: the moved faces come in by tan(Lean) x the height, the faces near the wall making way. On a region too narrow for it, the Lean is held to what fits')
    panel: FloatProperty(name='Wall Panel Target (tiles)', step=25, default=2.0, min=0.0, max=50.0, description="Rows aim for this height: the wall gets the nearest whole number of rows (a 5-tile wall at 2 has 2 rows of 2.5), never thinner than the game's wall course. 0: the course")
    row_spacing: FloatProperty(name='Wall Row Spacing (tiles)', step=25, default=0.0, min=0.0, max=50.0,
                               description='0 keeps the wall-course and panel rules. Positive values override '
                                           'them with a target row height; equal rows keep the full height')
    surface: EnumProperty(name='Surface', items=SURFACES, default='KEEP',
                          description='What the moved faces and the new wall become')
    wobble: FloatProperty(name='Edge Wobble (tiles)', step=5, default=0.0, min=0.0, max=2.0,
                          description='Push each corner of the top\'s outline in or out by up to this much (seeded), so '
                                      'the walls lean a little differently all round, for a hand-made, uneven edge. '
                                      'The floor round the terrace keeps its shape. 0: straight walls')
    seed: IntProperty(name='Seed', default=0, min=0, max=2**31 - 1,
                      description='Repeat the same Edge Wobble and Reshape Top wave with the same selection and '
                                  'settings')
    water: BoolProperty(name='Add Water', default=False,
                        description='Sink Pool: add the water surface as its own object (water stays separate)')
    water_below: FloatProperty(name='Water Below Rim (tiles)', step=25, default=0.25, min=0.0, max=100.0, description="How far the water surface lies below the pool's rim (tiles), never deeper than the pool itself. Used when Add Water is on")
    # after the others, so the seeded sweep (tools/sweep_edit_builders) draws the same settings as before for them
    reshape_top: BoolProperty(name='Reshape Top', default=False,
                              description="Move the vertices inside the top (a pool's floor) onto rings that follow "
                                          "its outline in, waving with the Seed, so its inner edges follow the "
                                          "terrace's shape (and Edge Wobble's) instead of the floor's square grid. "
                                          "Each moves at most 0.4 of an edge, less where a face would fold; the "
                                          "outline, the walls and the faces stay")
    top_inset: FloatProperty(name='Inset (tiles)', step=25, default=1.0, min=0.25, max=16.0,
                             description='Reshape Top: how far apart the rings lie, from the outline in, in tiles')
    top_wave: FloatProperty(name='Wave', subtype='FACTOR', default=0.5, min=0.0, max=1.0,
                            description='Reshape Top: how far each ring waves in and out along the outline (seeded), '
                                        'up to half the Inset either way. 0: rings that only follow the outline')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'mode', expand=True)
        lay.prop(self, 'height')
        lay.prop(self, 'snap')
        if self.snap:
            step = E.game_profile(context)[2]
            built = snap_height(self.height, step)
            if abs(built - self.height) > 1e-6:
                # say what the build will use, so the Height field is not a surprise
                lay.label(text=f'Builds {built:g} tiles: whole level steps of {step:g}', icon='INFO')
        for p in ('surface', 'lean'):
            lay.prop(self, p)
        row = lay.row(align=True)
        row.prop(self, 'wobble')
        sub = row.row(align=True)
        sub.enabled = self.wobble > 0 or self.reshape_top
        sub.prop(self, 'seed')
        lay.prop(self, 'reshape_top')
        row = lay.row(align=True)
        row.enabled = self.reshape_top
        row.prop(self, 'top_inset')
        row.prop(self, 'top_wave')
        lay.prop(self, 'row_spacing')
        row = lay.row()
        row.enabled = self.row_spacing == 0
        row.prop(self, 'panel')
        if self.mode == 'SINK':
            lay.prop(self, 'water')
            if self.water:
                lay.prop(self, 'water_below')

    def execute(self, context):
        """Build; when a leaning wall would run into the level (the faces beside a notch or a hole), build again
        with the Lean halved, down to upright, and say so, instead of only refusing."""
        # an Edge Wobble that folds a top face or runs a wall into the level halves, then goes
        holds = [{'_wobble_used': w} for w in ((self.wobble / 2, 0.0) if self.wobble else ())]
        holds += [{'_lean_used': lean} for lean in ((self.lean / 2, self.lean / 4, 0.0) if self.lean else ())]
        # then, raising: the faces kept off the walls already there (a plaza's rim), upright
        walls = [{'_lean_used': 0.0, '_off_walls': True}] if self.mode == 'RAISE' else []
        tries = holds + walls
        if self.reshape_top:
            # Reshape Top is held first, on its own: halved, then left out. When that does not help, the fault is not
            # its doing, so it is back for the other holds; and it goes again after each group, should the fault be
            # its and theirs both. Off, the tries are as they were
            tries = [{'_reshape_used': 0.5}, {'_reshape_used': 0.0}]
            for group in (holds, walls):
                if group:
                    tries += [dict(group[0], _reshape_used=1.0)] + group[1:] + [{'_reshape_used': 0.0}]
        return E.held_retries(self, context, self._build, tries, _lean_used=self.lean, _off_walls=False,
                              _wobble_used=self.wobble, _reshape_used=1.0 if self.reshape_top else 0.0)

    @E.guarded
    def _build(self, context):
        ob, bm, paint, t = E.start(context)
        faces = _region_or_warn(self, bm)
        if not faces:
            return {'CANCELLED'}
        _refuse_corner_touch(ob, faces, t)
        _sp, course, step, _r = E.game_profile(context)
        h = snap_height(self.height, step) if self.snap else self.height
        asked, kept_off = h, 0
        if self._off_walls:
            h, held = _wall_hold(ob, faces, t, {f: 1 for f in faces}, 1, h, step if self.snap else None)
            if not held and h == asked:
                raise E.Refuse('No wall in the way')
            faces = [f for f in faces if f not in held]
            kept_off = len(held)
            if not faces:
                raise E.Refuse('Every selected face is at the foot of a wall')
        dz = h * t * (1 if self.mode == 'RAISE' else -1)
        wall_role, top_role = SURFACE_ROLES[self.surface]
        lean = self._lean_used
        res = raise_region(paint, ob, faces, dz, course, self.panel, lean, wall_role=wall_role, top_role=top_role,
                           rows=E.spaced_rows(h, self.row_spacing) if self.row_spacing else None, slide=True,
                           steady=True)
        wobble = self._wobble_used
        moved = _wobble_rim(ob, res, wobble * t, self.seed) if wobble else 0
        # after the wobble, so the rings follow the outline where it left it; before the water, which is made from
        # where the floor's vertices ended up (its edge on the walls' corner edges, which the reshape never moves)
        reshape = self._reshape_used
        reshaped = _reshape_top(ob, res, self.top_inset * t, self.top_wave, self.seed, reshape, t) if reshape else 0
        water = None
        if self.mode == 'SINK' and self.water:
            water = make_water(context, ob, res, h * t, self.water_below * t, self.lean)
        E.finish(ob, bm, select=res['top'])
        E.record(ob, 'raise_terrace', self)
        msg = (f"{'Raised' if dz > 0 else 'Sank'} {E.plural(len(res['top']), 'face')} by {E.plural(h, 'tile')}; "
               f"{E.plural(len(res['walls']), 'wall face')}")
        kind = {'INFO'}
        if water is not None:
            msg += f"; water added as '{water.name}'"
        elif self.mode == 'SINK' and self.water:
            kind = {'WARNING'}
            msg += ("; no water: the pool is open where its wall met a wall already there (a ledge's rim), so water "
                    "would run out")
        if h < asked:
            kind = {'WARNING'}
            msg += (f"; Height held to {h:.3g} tiles from {asked:.3g}, so the terrace ends below the top of the upright "
                    f"wall beside it")
        if kept_off:
            kind = {'WARNING'}
            msg += (f"; kept off the walls already there: {_at_their_foot(kept_off)} where "
                    f"{'it was' if kept_off == 1 else 'they were'}")
        if self.wobble:
            msg += f"; Edge Wobble moved {E.plural(moved, 'corner')}"
            if wobble < self.wobble:
                kind = {'WARNING'}
                msg += (f" (held to {wobble:.3g} tiles from {self.wobble:.3g}: more would fold the top or run a wall "
                        f"into the level)" if wobble else " (none: any would fold the top or run a wall into the level)")
        if self.reshape_top:
            if reshape:
                msg += f"; Reshape Top moved {E.plural(reshaped, 'vertex', 'vertices')}"
            if reshape < 1:
                kind = {'WARNING'}
                msg += (" (held to half the move: the full move would leave a fault)" if reshape else
                        "; Reshape Top held off: moving the top's vertices would leave a fault")
        if lean < self.lean:
            kind = {'WARNING'}
            msg += (f"; Lean held to {math.degrees(lean):.0f}° from {math.degrees(self.lean):.0f}°: the walls leaning "
                    f"further would run into the faces beside them" if lean else
                    "; built upright: walls leaning at any angle would run into the faces beside them")
        elif self.lean and res.get('lean') is not None and res['lean'] < self.lean - math.radians(0.5):
            msg += (f"; Lean held to {math.degrees(res['lean']):.0f}°: the walls leaning in from both sides would meet "
                    "across so narrow a region")
        self._said = (kind, msg)
        return {'FINISHED'}


def _wobble_rim(ob, res, amount, seed):
    """Push each corner of a raised (or sunk) region's top outline across the wall by up to `amount` (world units,
    seeded): out of the region or into it, along the outline's own bisector, so each wall leans its own way a little.
    Only the corners the new top and new walls own move (a corner welded to a wall already there stays). A corner moves
    at most 0.4 of its shortest edge, and less (or not at all) where a top face round it would fold or go thin.
    Returns how many corners moved."""
    M = ob.matrix_world
    inv = M.to_3x3().inverted_safe()
    rng = Random(seed)
    own = set(res['top']) | set(res['walls'])
    top = set(res['top'])

    walls = set(res['walls'])

    def column(v, foot):
        """The wall's own vertices between a top corner and its foot (the rows between), top first."""
        out, cur, seen = [], v, {v}
        goal = M @ foot.co
        for _ in range(64):
            ahead = [e.other_vert(cur) for e in cur.link_edges if any(f in walls for f in e.link_faces)
                     and e.other_vert(cur) not in seen]
            ahead = [u for u in ahead if ((M @ u.co) - goal).length < ((M @ cur.co) - goal).length - 1e-9]
            if not ahead:
                return []
            cur = min(ahead, key=lambda u: ((M @ u.co) - goal).length)
            if cur is foot:
                return out
            seen.add(cur)
            out.append(cur)
        return []

    feet = {new: old for (vs, _es), loop in zip(res['boundary'], res['loops']) for old, new in zip(vs, loop)}
    moved = 0
    for loop in res['loops']:
        # a top corner the build has since taken is gone from the outline (merge_into_walls, welding the new wall into
        # a wall already there: a terrace at a cliff's foot, a pool at a ledge's rim): the corners left either side
        # are each other's neighbours. A gone corner must not be read
        loop = [v for v in loop if v.is_valid]
        n = len(loop)
        if n < 3:
            continue
        pts = [(M @ v.co).to_2d() for v in loop]
        for i, v in enumerate(loop):
            push = rng.uniform(-amount, amount)
            if any(f not in own for f in v.link_faces):
                continue
            foot = feet.get(v)
            if foot is not None and not foot.is_valid:
                continue                                # its wall's foot was welded away: the corner stays
            a, b = pts[i - 1], pts[(i + 1) % n]
            d1, d2 = (pts[i] - a), (b - pts[i])
            if d1.length < 1e-9 or d2.length < 1e-9:
                continue
            side = Vector((d1.y, -d1.x)).normalized() + Vector((d2.y, -d2.x)).normalized()
            if side.length < 1e-6:
                continue
            side.normalize()
            reach = 0.4 * min(d1.length, d2.length)
            push = max(-reach, min(reach, push))
            around = [f for f in v.link_faces if f in top]
            start = v.co.copy()
            share = E.nudge_unfolded(v, Vector((side.x * push, side.y * push, 0.0)), around, M, inv)
            if not share:
                continue
            moved += 1
            push *= share
            # the rows between move in proportion, so each wall corner stays one straight edge (a pool's water
            # meets the walls where make_water puts it, along that edge)
            if foot is not None:
                low, high = (M @ foot.co).z, (M @ start).z
                for u in column(v, foot):
                    frac = abs((M @ u.co).z - low) / max(abs(high - low), 1e-9)
                    u.co = u.co + inv @ Vector((side.x * push * frac, side.y * push * frac, 0.0))
    return moved


TOP_WAVE_SPACING = 2.0     # tiles of outline between two seeded crests of a Reshape Top ring
TOP_WAVE_SHARE = 0.5       # a ring waves at most this share of the Inset either way (at Wave 1)


def _reshape_top(ob, res, inset, wave, seed, share, tile):
    """Reshape Top: move the inside of a raised (or sunk) region's top onto rings that follow its outline in, the
    outline inset by `inset`, twice that, and so on (world units), each ring waving in and out along the outline by up
    to `wave` x TOP_WAVE_SHARE of the inset (seeded). The top's inner edges then follow the terrace's own shape, Edge
    Wobble's included, instead of the floor's square grid.
    Steps from Faces' _reshape_fronts is the model.

    Only a vertex whose faces are all in the top moves: the outline, and every vertex shared with a wall or the level,
    stay. Each moves across the plan, straight away from the outline's nearest point (along the bisector where two
    sides are as near), at most 0.4 of its shortest edge, and less or not at all where a face round it would fold or
    go thin (E.nudge_unfolded). The middle of the top is a line of its own: a ring that would lie past it (the far
    side's rings are nearer) is not used, and a vertex the sides pull apart (on a strip's middle line) stays, so the
    rings from two sides never cross. `share` scales every move (a held build halves it). No face is added or
    removed. Returns how many vertices moved."""
    M = ob.matrix_world
    inv = M.to_3x3().inverted_safe()
    top = {f for f in res['top'] if f.is_valid}
    if not top or inset <= 0 or share <= 0:
        return 0
    # the outline where it is now (after any Edge Wobble): each side with its loop and how far round the loop it starts
    segs, sides, perimeter, outline = [], [], {}, set()
    for li, loop in enumerate(res['loops']):
        ring = [v for v in loop if v.is_valid]
        if len(ring) < 3:
            continue
        outline.update(ring)
        pts = [(M @ v.co).to_2d() for v in ring]
        along = 0.0
        for i, a in enumerate(pts):
            e = pts[(i + 1) % len(pts)] - a
            if e.length > 1e-9:
                segs.append((a, a + e))
                sides.append((a, e, li, along))
                along += e.length
        perimeter[li] = along
    if not sides:
        return 0
    knots = {}

    def wave_at(li, k, s):
        """The k-th ring's wave (-1 to 1) at `s` round loop li: seeded crests TOP_WAVE_SPACING tiles apart, eased
        between. Seeded by the loop and ring, so a ring's wave does not depend on which vertices ask first."""
        if (li, k) not in knots:
            rng = Random(f'reshape top {seed} {li} {k}')
            knots[li, k] = [rng.uniform(-1.0, 1.0) for _ in range(max(3, round(perimeter[li] / (TOP_WAVE_SPACING
                                                                                                * tile))))]
        crests = knots[li, k]
        x = s / perimeter[li] * len(crests)
        j, f = int(x) % len(crests), x - math.floor(x)
        f = (1.0 - math.cos(math.pi * f)) / 2.0
        return crests[j] * (1.0 - f) + crests[(j + 1) % len(crests)] * f

    amplitude = wave * TOP_WAVE_SHARE * inset
    inner = [v for v in {v for f in top for v in f.verts}
             if v not in outline and not v.is_boundary and all(f in top for f in v.link_faces)]
    # in the order the region's vertices stood before the build: the same every run (a set's order is not)
    original = res['original']
    inner.sort(key=lambda v: (tuple(original[v]) if v in original else (math.inf,) * 3, v.index))
    moved = 0
    for v in inner:
        p = (M @ v.co).to_2d()
        near = []
        for a, e, li, s0 in sides:
            k = max(0.0, min(1.0, (p - a).dot(e) / e.length_squared))
            w = p - (a + e * k)
            near.append((w.length, li, s0 + k * e.length, w))
        d, li, s, _w = min(near, key=lambda n: n[0])
        if d < 1e-6 * tile:
            continue
        away = [w.normalized() for dn, _li, _s, w in near if dn < d + 1e-3 * tile]
        u = sum(away, Vector((0.0, 0.0)))
        if u.length < 1e-6:
            continue                                    # sides as near either way: the middle of a strip
        u.normalize()
        # how fast the distance to the nearest sides grows along u: 1 straight off one side, 0.71 on a square
        # corner's bisector; little or nothing where the nearest sides pull apart (a strip's middle line), left be
        slope = min(u.dot(w) for w in away)
        if slope < 0.35:
            continue
        far = _ray(p, u, segs)
        if far == math.inf:
            continue
        middle = (d + far) / 2.0
        first = math.floor(d / inset)
        options = [(middle, None)] + [(k * inset, k) for k in (first, first + 1) if k >= 1 and k * inset <= middle]
        target, k = min(options, key=lambda o: abs(o[0] - d))
        if k is not None and amplitude:
            target += amplitude * wave_at(li, k, s)
        target = min(middle, max(0.5 * inset, target))
        reach = 0.4 * min(((M @ e.verts[0].co) - (M @ e.verts[1].co)).length for e in v.link_edges)
        delta = max(-reach, min(reach, (target - d) / slope)) * share
        if abs(delta) < 1e-4 * tile:
            continue
        if E.nudge_unfolded(v, Vector((u.x * delta, u.y * delta, 0.0)), list(v.link_faces), M, inv):
            moved += 1
    return moved


MIN_RISE_TILES = 0.125     # the lowest rise a tread may have (Steps from Faces) or a hold may keep (_wall_hold)


def _at_their_foot(count):
    """How a hold message names the faces it kept off the walls: "1 face at their foot stays"."""
    return f"{E.plural(count, 'face')} at their foot {'stays' if count == 1 else 'stay'}"


def _upright_height(g, z, M, nmat, tol, limit=12):
    """How far above `z` the flat wall face g goes on, through the faces flush with it (a rim's courses)."""
    n = (nmat @ g.normal).normalized()
    d = n.dot(M @ g.verts[0].co)
    seen, stack, top = {g}, [g], z
    while stack and len(seen) <= limit:
        h = stack.pop()
        top = max(top, max((M @ u.co).z for u in h.verts))
        for e in h.edges:
            for k in e.link_faces:
                if k not in seen and not k.hide and (nmat @ k.normal).normalized().dot(n) > 1 - 1e-4 and all(
                        abs(n.dot(M @ u.co) - d) < tol for u in k.verts):
                    seen.add(k)
                    stack.append(k)
    return top - z


def _beside_walls(ob, faces, tile):
    """The selected faces at the foot of a wall already there (an unselected face steeper than 60 degrees rising from
    one of the face's corners: a plaza's rim, a terrace's riser, a cliff). Returns (faces whose side wall would stand
    on it however low the tread, {face: how high the upright wall it runs along goes}). A face running along an
    upright wall it shares an edge with is fine up to that wall's height, as the new wall merges into the old one
    (merge_into_walls); a face that runs along a leaning wall, or only touches a wall at a corner (the tread's corner
    column would run up the wall's own corner edge), is not."""
    M = ob.matrix_world
    nmat = E.normal_matrix(M)
    selected = set(faces)
    climb = 0.02 * tile
    walls_at = {}

    def up_walls(v):
        if v not in walls_at:
            z = (M @ v.co).z
            found = []
            for g in v.link_faces:
                if g in selected or g.hide:
                    continue
                n = (nmat @ g.normal).normalized()
                if abs(n.z) < 0.5 and max((M @ u.co).z for u in g.verts) - z > climb:
                    found.append((g, abs(n.z)))
            walls_at[v] = found
        return walls_at[v]

    held, upright = [], {}
    for f in faces:
        for v in f.verts:
            walls = up_walls(v)
            if not walls:
                continue
            along = [(g, lean) for g, lean in walls
                     if any(g in e.link_faces for e in v.link_edges if f in e.link_faces)]
            if not along or any(lean > 0.05 for _g, lean in along):
                held.append(f)
                upright.pop(f, None)
                break
            z = (M @ v.co).z
            height = min(_upright_height(g, z, M, nmat, 1e-3 * tile) for g, _lean in along)
            upright[f] = min(upright.get(f, height), height)
    return held, upright


def _wall_hold(ob, faces, tile, level, count, height, snap_step=None):
    """Keep raised faces off the walls already there: (Total Rise to build with, in tiles, the faces to leave at floor
    height). A face raised past the top of the upright wall it runs along lowers the whole build to fit, when that
    keeps most of the rise (to a whole `snap_step` when given); a face whose side wall would stand on a wall (leaning,
    still too short, or met at a corner) stays down. `level` gives each face's tread (1 for one raise), `count` the
    treads above the floor."""
    held, upright = _beside_walls(ob, faces, tile)
    climb = 0.02 * tile
    caps = {f: upright[f] / level[f] for f in upright if level.get(f)}
    fits = min(caps.values(), default=math.inf) * count / tile
    if fits < height - 0.02 and fits >= max(0.6 * height, count * MIN_RISE_TILES):
        held_to = math.floor(fits * 100 + 1e-3) / 100       # mesh coordinates are single precision
        if snap_step:
            held_to = math.floor(fits / snap_step + 1e-3) * snap_step
        if held_to > 0:
            height = held_to
    step = height * tile / count
    held = set(held) | {f for f, top in upright.items() if level.get(f, 0) * step > top + climb}
    return height, {f for f in held if level.get(f)}


def make_water(context, ob, res, depth, below, lean):
    """A separate water object over a sunk region, at `below` under the rim (world units). None when the pool is open
    on a side (its wall welded away into a wall already there), where water would run out."""
    from . import contract
    orig = res['original']
    verts = list(orig)
    index = {v: i for i, v in enumerate(verts)}
    level_drop = min(below, depth)
    M = ob.matrix_world
    # each vertex of the region where it ended up: a boundary vertex's new floor corner (the wall's far end, wherever
    # Lean, a floor that made way or Edge Wobble put it), an inner one itself. The water's edge lies on each wall's
    # corner edge, that far down it (a straight edge: Edge Wobble moves the rows between in proportion)
    now = {v: v for v in verts}
    now.update({old: new for (vs, _es), loop in zip(res['boundary'], res['loops']) for old, new in zip(vs, loop)})
    if any(not new.is_valid for new in now.values()):
        # a floor corner went: the pool's wall lay on a wall already there, back to back (a pool at a ledge's rim, on
        # the cliff below it), and merge_into_walls took both out, so the pool is open on that side and its floor is
        # the cliff's top edge there. Water would run out (and has no wall to meet): None, the caller says so.
        return None
    pts = []
    for v in verts:
        end = M @ now[v].co if now[v].is_valid else orig[v] - Vector((0.0, 0.0, depth))
        p = orig[v].lerp(end, level_drop / depth) if depth > 0 else orig[v].copy()
        pts.append(p)
    faces = [[index[v] for v in f_verts] for f_verts in _region_vert_lists(res)]
    me = bpy.data.meshes.new(ob.name + ' Water')
    E.track_created(me)
    me.from_pydata([tuple(p) for p in pts], [], faces)
    me.update()
    w = bpy.data.objects.new(ob.name + ' Water', me)
    E.track_created(w)
    for coll in ob.users_collection:
        coll.objects.link(w)
    if not w.users_collection:
        context.scene.collection.objects.link(w)
    contract.set_roles(context, w, ['water'] * len(me.polygons))
    core = E.core()
    st = context.scene.ps1_settings
    core.write_vertex_colours(me, [(1.0, 1.0, 1.0)] * len(me.vertices), st.colour_attr, False, st.encoding)
    w['ps1_water_of_edit'] = ob.name
    for p in me.polygons:
        if p.normal.z < 0:
            p.flip()
    return w


def _region_vert_lists(res):
    """Faces of the original region as lists of their original vertices (before the move)."""
    top_to_orig = {}
    for (vs, _es), new in zip(res['boundary'], res['loops']):
        for a, b in zip(vs, new):
            top_to_orig[b] = a
    return [[top_to_orig.get(v, v) for v in f.verts] for f in res['top'] if f.is_valid]


def _tower_columns(ob, res, tile):
    """{top corner: [(wall vertex, how far up from the foot, 0..1)]}: the vertices of a tower's rows between each top
    corner and its foot. raise_region puts them on the straight line between the two (a taper or a flare scales each
    row about the middle in proportion), so each is found as the next one up that line, through the wall's own edges.
    A corner whose rows cannot be followed to its top has none listed."""
    M = ob.matrix_world
    walls = set(res['walls'])
    out = {}
    for (vs, _es), loop in zip(res['boundary'], res['loops']):
        for foot, top in zip(vs, loop):
            if not (foot.is_valid and top.is_valid):
                continue
            f0 = M @ foot.co
            seg = M @ top.co - f0
            if seg.length_squared < 1e-12:
                continue
            tol = 1e-3 * tile + 1e-6 * seg.length         # a row's next vertex along is a good part of a tile away
            col, cur, k, reached = [], foot, 0.0, False
            for _ in range(512):
                best = None
                for e in cur.link_edges:
                    if not any(f in walls for f in e.link_faces):
                        continue
                    u = e.other_vert(cur)
                    p = M @ u.co
                    ku = (p - f0).dot(seg) / seg.length_squared
                    if ku > k + 1e-6 and (f0 + seg * ku - p).length < tol and (best is None or ku < best[1]):
                        best = (u, ku)
                if best is None:
                    break
                if best[0] is top:
                    reached = True
                    break
                cur, k = best
                col.append(best)
            out[top] = col if reached else []
    return out


def _wobble_tower(ob, res, amount, seed, tile):
    """Grow Tower's Edge Wobble: _wobble_rim moves the top outline's corners (seeded, held where a top face would fold),
    and the rows between each corner and its foot move here, in proportion up the wall, so each corner edge of the
    tower stays straight. _wobble_rim finds those rows by walking down towards the foot, which on a flared tower (the
    rows reaching far out) can wander along a row instead; and a tower joined to a wall beside it can lose a top
    corner to the join, which _wobble_rim would read. Returns how many corners moved."""
    M = ob.matrix_world
    inv = M.to_3x3().inverted_safe()
    cols = _tower_columns(ob, res, tile)
    before = {top: M @ top.co for top in cols}
    rims = dict(res, loops=[[v for v in loop if v.is_valid] for loop in res['loops']],
                boundary=[((), es) for _vs, es in res['boundary']])       # no feet: the rows are moved below
    moved = _wobble_rim(ob, rims, amount, seed)
    for top, col in cols.items():
        d = M @ top.co - before[top]
        if d.length_squared > 0.0:
            for u, k in col:
                u.co = u.co + inv @ (d * k)
    return moved


class PS1_OT_grow_tower(bpy.types.Operator):
    """Build upward from the selected ground faces: matched rings of wall, an optional taper and an
optional spire (a small cap, so a fan is fine there). A flared top that would run into the faces beside the tower
is held to the widest that clears them, and an Edge Wobble that would fold the top or run a wall into the level is
halved, then left out"""
    bl_idname = 'ps1.grow_tower'
    bl_label = 'Grow Tower / Pedestal'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True

    height: FloatProperty(name='Height (tiles)', step=25, default=4.0, min=0.05, max=500.0,
                          description='How far the walls rise from the selected faces to the top (a Spire rises above '
                                      'that)')
    taper: FloatProperty(name='Top Scale', default=1.0, min=0.05, max=4.0,
                         description='Size of the top ring compared with the base (below 1 tapers in, above flares '
                                     'out). A flare that would run into the faces beside the tower is held to the '
                                     'widest that clears them')
    rings: IntProperty(name='Rings', default=0, min=0, max=200,
                       description='Rings of wall; 0 uses the wall-course rule with Wall Panel Target')
    panel: FloatProperty(name='Wall Panel Target (tiles)', step=25, default=2.0, min=0.0, max=50.0, description="Rows aim for this height: the wall gets the nearest whole number of rows (a 5-tile wall at 2 has 2 rows of 2.5), never thinner than the game's wall course. 0: the course")
    surface: EnumProperty(name='Surface', items=[('rock', 'Rock', 'Natural or rough stone'),
                                                 ('paving', 'Paving', 'Built stone')], default='rock')
    spire: FloatProperty(name='Spire (tiles)', step=25, default=0.0, min=0.0, max=200.0,
                         description='Replace the top with a point this far above it (0 keeps a flat top)')
    # last, so the seeded settings sweeps (tools/sweep_edit_builders.py) draw the settings above as they did
    wobble: FloatProperty(name='Edge Wobble (tiles)', step=5, default=0.0, min=0.0, max=2.0,
                          description='Push each corner of the top\'s outline in or out by up to this much (seeded), '
                                      'the rings below it in proportion, so each wall leans a little differently, for '
                                      'a hand-made, uneven tower. The foot keeps its shape; a spire stands on the '
                                      'wobbled top. 0: even walls')
    seed: IntProperty(name='Seed', default=0, min=0, max=2**31 - 1,
                      description='Repeat the same Edge Wobble with the same selection and settings')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        for p in ('height', 'taper'):
            lay.prop(self, p)
        row = lay.row(align=True)
        row.prop(self, 'wobble')
        sub = row.row(align=True)
        sub.enabled = self.wobble > 0
        sub.prop(self, 'seed')
        lay.prop(self, 'rings')
        row = lay.row()
        row.enabled = self.rings == 0           # a set number of Rings leaves the panel target unused
        row.prop(self, 'panel')
        for p in ('surface', 'spire'):
            lay.prop(self, p)

    def execute(self, context):
        """Build through held_retries, as Raise Terrace does, so what the build held or fell back to is said once,
        in one report, and only for the build that stands (a refused build says only why it was refused). An Edge
        Wobble that folds the top or runs a wall into the level halves, then goes;
        one that leaves a spire no point to stand on is held in the build (_build)."""
        tries = [{'_wobble_used': w} for w in ((self.wobble / 2, 0.0) if self.wobble else ())]
        return E.held_retries(self, context, self._build, tries, _flare=None, _wobble_used=self.wobble)

    @E.guarded
    def _build(self, context):
        ob, bm, paint, t = E.start(context)
        faces = _region_or_warn(self, bm)
        if not faces:
            return {'CANCELLED'}
        _sp, course, _st, _r = E.game_profile(context)
        if self._flare is None:
            # the flare hold builds on copies of the mesh; a retry starts from the same mesh (the guard put it back),
            # so the first build's answer stands for the rest
            taper, asked = self.taper, None
            if self.taper > 1.0 + 1e-6:
                taper, asked = _flare_that_fits(context, ob, bm, faces, self.height * t, course, self.panel,
                                                self.surface, self.taper, self.rings or None, t)
            self._flare = (taper, asked)
        taper, asked = self._flare
        res = raise_region(paint, ob, faces, self.height * t, course, self.panel, 0.0, self.surface,
                           taper=taper, rows=self.rings or None, steady=True)
        M = ob.matrix_world
        wobble, moved = self._wobble_used, 0
        if wobble:
            # A spire stands on the wobbled top. Where the top had a point the spire could stand on and the wobble
            # takes it away (an L's spire has only its inside corner), the wobble is halved, then goes, here: the
            # spire is what was asked for. Held here rather than refused and retried, so a tower the guard refuses
            # for something else says that, not this.
            ring = res['loops'][0] if self.spire > 0 and len(res['loops']) == 1 else ()
            stood = ring and all(v.is_valid for v in ring) and _spire_centre([M @ v.co for v in ring]) is not None
            start = {v: v.co.copy() for f in res['walls'] + res['top'] if f.is_valid for v in f.verts}
            for w in ((wobble, wobble / 2, 0.0) if stood else (wobble,)):
                for v, co in start.items():
                    v.co = co
                wobble, moved = w, _wobble_tower(ob, res, w * t, self.seed, t) if w else 0
                if not stood or _spire_centre([M @ v.co for v in ring]) is not None:
                    break
        said = []           # what was held or fell back, one sentence each, after what was built
        if asked is not None:
            held = '1, straight walls: any wider top' if taper <= 1.0 else f'{taper:.2f}: a top {asked:g} times the base'
            said.append(f'Top Scale held to {held} would run into the faces beside the tower. Select faces further '
                        f'from them for a wider top')
        select = res['top']
        if self.spire > 0:
            if len(res['loops']) != 1:
                said.append('A spire needs one outline (the faces have holes or several parts), so the top was kept '
                            'flat. For a spire, select one patch without holes')
            else:
                ring = res['loops'][0]
                # Wall merging can consume a top-ring vertex where this region
                # meets an existing wall. Keep the valid flat top in that case.
                intact = all(v.is_valid for v in ring)
                c = _spire_centre([M @ v.co for v in ring]) if intact else None
                if c is None:
                    said.append('The tower top meets another wall, so its spire outline was consumed while joining '
                                'them; the valid top was kept flat' if not intact else
                                'A spire needs an outline you can see all of from one point (an L or a zigzag has '
                                'none), so the top was kept flat. Select a rounder patch, or build the spire in pieces')
                else:
                    apex = bm.verts.new(M.inverted_safe() @ (c + UP * (self.spire * t)))
                    inner = {v for f in res['top'] for v in f.verts} - set(ring)
                    top_edges = {e for f in res['top'] for e in f.edges}
                    bmesh.ops.delete(bm, geom=res['top'], context='FACES_ONLY')
                    E.remove_loose(bm, top_edges, inner, steady=True)   # sets: by position, the same every run
                    select = []
                    for i in range(len(ring)):
                        a, b = ring[i], ring[(i + 1) % len(ring)]
                        f = paint.face([a, b, apex], self.surface, None, 1.0)
                        if f is not None:
                            paint.project_uvs(f)
                            _orient_world(f, M, E.flat((M @ a.co + M @ b.co) / 2 - c) + UP * 0.01)
                            select.append(f)
        E.finish(ob, bm, select=select)
        E.record(ob, 'grow_tower', self)
        built = f"Tower of {len(res['walls'])} wall faces"
        kind = {'WARNING'} if said else {'INFO'}
        if self.wobble:
            built += f"; Edge Wobble moved {E.plural(moved, 'corner')}"
            if wobble < self.wobble:
                kind = {'WARNING'}
                # held by the guard's retries (Raise Terrace's words), for the spire's sake (above), or both
                spire = wobble < self._wobble_used
                why = ('fold the top or run a wall into the level' if not spire else
                       'leave the spire no point to stand on that sees the whole top' if self._wobble_used == self.wobble
                       else 'fold the top, run a wall into the level or leave the spire no point to stand on')
                built += (f" (held to {wobble:.3g} tiles from {self.wobble:.3g}: more would {why})" if wobble else
                          f" (none: any would {why})")
        self._said = (kind, '. '.join([built] + said))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Openings
# ---------------------------------------------------------------------------

def walk_loop(edges):
    """One closed loop from a set of edges, as an ordered vertex list; None if not one simple loop."""
    edges = [e for e in edges if e.is_valid]
    at = {}
    for e in edges:
        for v in e.verts:
            at.setdefault(v, []).append(e)
    if not at or any(len(x) != 2 for x in at.values()):
        return None
    start = min(at, key=lambda v: (v.index, tuple(v.co)))
    loop, cur, prev = [start], start, None
    while True:
        e = min((e for e in at[cur] if e is not prev), key=lambda e: (e.other_vert(cur).index, tuple(e.other_vert(cur).co)))
        prev = e
        cur = e.other_vert(cur)
        if cur is start:
            break
        loop.append(cur)
        if len(loop) > len(at):
            return None
    return loop if len(loop) == len(at) else None


def plane_basis(front):
    u = UP.cross(front)
    if u.length < 1e-6:
        u = Vector((1, 0, 0))
    u.normalize()
    v = front.cross(u).normalized()
    return u, v


def extrude_back(paint, ob, loop, direction, depth, rows, back_role='mouth', open_back=True, place=None, skip=()):
    """Tunnel walls from an opening loop, `depth` along `direction` (world). Returns (faces, last ring).
    place(p, u), when given, is where the opening's world point p lands at fraction u (0..1) of the depth (a slope, a
    far end of another size or a bend); by default p + direction * depth * u. `skip` holds the indices i whose quad
    between loop[i] and loop[i + 1] is left out (an opening cut from the top of a wall has no roof)."""
    bm = paint.bm
    M = ob.matrix_world
    inv = M.inverted_safe()
    t = paint.tile
    W = [M @ v.co for v in loop]
    n = len(loop)
    if place is None:
        def place(p, u):
            return p + direction * (depth * u)
    rings = [list(loop)]
    for k in range(1, rows + 1):
        rings.append([bm.verts.new(inv @ place(p, k / rows)) for p in W])
    per = E.cumulative(W + [W[0]])
    made = []
    # Every quad is made in the same ring order, so neighbours always agree, and the whole tunnel is turned to face
    # its axis together, by an area-weighted vote. Turning each face towards the axis on its own went wrong where the
    # outline is concave: the chamfered floor corners of a framed opening with Floor Level with Ground came out
    # facing the wrong way (12 edges with inconsistent facing on a 2 x 3 tile doorway). The axis point a face is
    # judged against is the middle of the two rings it joins, which follows a bend or a slope.
    vote = 0.0
    nmat = E.normal_matrix(M)
    skip = set(skip)
    centres = [sum((M @ v.co for v in ring), Vector()) / n for ring in rings]
    for k in range(rows):
        centre = (centres[k] + centres[k + 1]) / 2
        for i in range(n):
            if i in skip:
                continue
            j = (i + 1) % n
            quad = [rings[k][i], rings[k][j], rings[k + 1][j], rings[k + 1][i]]
            uvs = [(per[i] / t, depth * k / rows / t), (per[i + 1] / t, depth * k / rows / t),
                   (per[i + 1] / t, depth * (k + 1) / rows / t), (per[i] / t, depth * (k + 1) / rows / t)]
            f = paint.face(quad, 'rock', None, 0.8 - 0.2 * (k + 1) / rows, uvs)
            if f is None:
                continue
            f.normal_update()
            c = M @ f.calc_center_median()
            want = centre - c
            if want.length > 1e-12:
                vote += (nmat @ f.normal).dot(want.normalized()) * f.calc_area()
            made.append((f, k))
    if vote < 0:
        for f, _k in made:
            f.normal_flip()
    for f, k in made:
        wn = _world_normal(f, M)
        role = 'floor' if wn.z > 0.7 else 'rock'
        if open_back and k == rows - 1:
            role = back_role
        paint.set_role(f, role)
    return [f for f, _k in made], rings[-1]


def add_port(ob, bm, verts, name):
    group = ob.vertex_groups.new(name=name)
    deform = bm.verts.layers.deform.verify()
    for v in verts:
        v[deform][group.index] = 1.0
    return group


SHALLOW = 40.0      # Cut Opening: the far end may move at most this many times its depth across the wall's face


class PS1_OT_cut_opening(bpy.types.Operator):
    """Turn the selected wall faces into a doorway, arch or cave mouth with real depth. The outline of the
selection is the opening (Door), or an outline cut inside it after a frame (Arch, Cave). The passage can slope up or
down, end bigger or smaller than the opening, and bend left or right; a wall standing on nothing opens at its foot,
and a doorway reaching a wall's open top is a cut from above, with no roof"""
    bl_idname = 'ps1.cut_opening'
    check_generated_geometry = True
    bl_label = 'Cut Opening'
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(name='Shape', items=[
        ('DOOR', 'Doorway', 'The selection outline is the opening'),
        ('ARCH', 'Arch', 'A round top cut inside a frame'),
        ('CAVE', 'Cave Mouth', 'A rounded, slightly rough mouth cut inside a frame')], default='DOOR')
    frame: FloatProperty(name='Frame (tiles)', step=25, default=0.0, min=0.0, max=10.0,
                         description='Inset the opening inside the selection by this much (Arch and Cave use at '
                                     'least 0.25). The frame is cut from every side: one as wide as half the '
                                     'selection is held to the widest that leaves an opening')
    depth: FloatProperty(name='Depth (tiles)', step=25, default=2.0, min=0.05, max=200.0, description="How far the opening goes into the wall (tiles). Where the passage would run into the level behind the wall it is held shorter, Slope and Bend with it")
    depth_spacing: FloatProperty(name='Depth Spacing (tiles)', step=25, default=0.0, min=0.0, max=50.0,
                                 description='0 uses the game spacing. Positive values target the distance '
                                             'between depth rows; equal rows keep the full depth. Match the '
                                             'opening edge lengths for more square faces')
    keep_floor: BoolProperty(name='Floor Level with Ground', default=True,
                             description='Keep the bottom of the opening at the bottom of the selection, so the '
                                         'floor carries straight in')
    back: EnumProperty(name='Back', items=[
        ('OPEN', 'Open', 'Leave the far end open, marked as a port for joining (Live Tunnel between Openings)'),
        ('CLOSED', 'Closed', 'Close the far end: an alcove')], default='OPEN')
    slope: FloatProperty(name='Slope (tiles)', step=25, default=0.0, min=-50.0, max=50.0,
                         description='How far the far end rises (or, below 0, drops) over the depth: a passage '
                                     'climbing to another level. The rings stay upright. Walls only (left out on a '
                                     'floor opening)')
    far_size: FloatProperty(name='Far End Size', default=1.0, min=0.25, max=4.0,
                            description='The far end\'s size against the opening\'s: above 1 the passage widens into '
                                        'a room (a bell), below 1 it narrows (a funnel). It grows from the floor, so the '
                                        'floor stays level')
    bend: FloatProperty(name='Bend (degrees)', default=0.0, min=-180.0, max=180.0,
                        description='Turn the passage left (above 0) or right over its depth, rings square across it. '
                                    'A bend too tight or too far round for this Depth is held to the most that builds '
                                    '(0: straight), and the report says so. Walls only (left out on a floor opening)')
    seed: IntProperty(name='Rock Variation', default=3, min=0, max=9999, description="Changes the roughness of a Cave Mouth. A Doorway or Arch ignores it")

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def execute(self, context):
        # a passage that would run into the level behind the wall (a ported level's thin cliff with ground
        # behind it) is held shorter: half, a quarter, an eighth of Depth, a quarter tile at least, each in
        # twentieths of a tile
        tries = []
        for part in (0.5, 0.25, 0.125):
            depth = E.floor_to(self.depth * part, 0.05)
            if depth >= 0.25 - 1e-9 and (not tries or depth < tries[-1]['_depth_used'] - 1e-9):
                tries.append({'_depth_used': depth})
        return E.held_retries(self, context, self._build, tries, _depth_used=self.depth)

    @E.guarded
    def _build(self, context):
        ob, bm, paint, t = E.start(context, deform=True)
        # what the build holds rather than refuses: the shape, Slope and Bend it actually uses
        self._shape, self._slope, self._bend = self.shape, self.slope, self.bend
        held = []
        if self._depth_used < self.depth - 1e-9:
            held.append(f'Depth held to {self._depth_used:g} tiles from {self.depth:g}, the first part of the same '
                        f'passage (its Slope and Bend with it): deeper, it would run into the level behind the wall')
        faces = _region_or_warn(self, bm)
        if not faces:
            return {'CANCELLED'}
        M = ob.matrix_world
        inv = M.inverted_safe()
        spacing, _c, _s, _r = E.game_profile(context)
        outlines = len(E.region_boundary_loops(faces))
        if outlines != 1:
            self.report({'WARNING'}, f'Select one connected patch of wall faces without holes (its outline becomes the '
                                     f'opening). This selection has {outlines} outlines: it is in separate patches, '
                                     f'has unselected faces inside it, or closes up all round')
            return {'CANCELLED'}
        front = Vector()
        for f in faces:
            front += _world_normal(f, M) * f.calc_area()
        if front.length < 1e-9:
            self.report({'WARNING'}, 'The selected faces point opposite ways, so there is no one side to cut into. '
                                     'Select faces on one side of one wall')
            return {'CANCELLED'}
        front.normalize()
        # A connected patch can wrap around a room corner while still having one outline and a non-zero average
        # normal. Extruding that outline along the average cuts the new passage through both walls. Keep the
        # opening on one wall plane; a gently uneven rock surface can vary by up to about 25 degrees.
        if any(_world_normal(f, M).normalized().dot(front) < 0.9 for f in faces):
            # round a corner: cut on the side with the most wall, the connected faces that face
            # its way, when they are one patch with one outline; the rest are left as they are
            # judged in the world (an object's scale changes local areas, its rotation only float noise), the tie
            # between two sides as big broken by where their faces are, so a moved, turned or mirrored copy of the
            # same wall cuts the same side
            facing = {f: _world_normal(f, M).normalized() for f in faces}
            def world_area(f):
                W = [M @ v.co for v in f.verts]
                return sum(((W[i] - W[0]).cross(W[i + 1] - W[0])).length for i in range(1, len(W) - 1)) / 2
            area = {f: world_area(f) for f in faces}
            unit = 1e-4 * t * t

            def where(g):
                c = M @ g.calc_center_median()
                return tuple(round(-x / (0.01 * t)) for x in (c.x, c.y, c.z))
            best = max(faces, key=lambda g: (round(sum(area[f] for f in faces if facing[f].dot(facing[g]) >= 0.95) / unit),
                                             round(area[g] / unit), where(g)))
            way = facing[best]
            near = {f for f in faces if facing[f].dot(way) >= 0.9}
            side, todo = {best}, [best]
            while todo:
                f = todo.pop()
                for e in f.edges:
                    for g in e.link_faces:
                        if g in near and g not in side:
                            side.add(g)
                            todo.append(g)
            if len(side) == len(faces) or len(E.region_boundary_loops(list(side))) != 1:
                raise E.Refuse('The selected faces turn around a corner. Cut one opening on one wall side at a time: '
                               'select a patch whose faces point in nearly the same direction')
            held.append(f'cut on one side of the corner, the {E.plural(len(side), "face")} of the '
                        f'{len(faces)} selected that face the same way (an opening is cut on one wall side at a time)')
            for f in faces:
                if f not in side:
                    f.select_set(False)
            faces = [f for f in faces if f in side]
            front = Vector()
            for f in faces:
                front += _world_normal(f, M) * f.calc_area()
            front.normalize()
        is_wall = abs(front.z) <= 0.5
        # Where the selection reaches the mesh's open edge: a wall's open foot is its floor line (a room kept apart
        # from the ground outside, as Spyro's interiors are) and the floor carries in from it; a doorway reaching the
        # wall's open top is a cut from above, a gap or a pass with no roof. An open side has no wall to cut into.
        foot, top, other = E.open_outline(faces, M, t) if is_wall else (set(), set(), set())
        if not is_wall and any(len(e.link_faces) == 1 for f in faces for e in f.edges):
            other = {e for f in faces for e in f.edges if len(e.link_faces) == 1}
        if other and not is_wall:
            # a floor patch at the floor's rim: the message spoke of a wall there
            self.report({'WARNING'}, "The selected floor faces reach the floor's open edge, so the hole would only be "
                        "a notch in its rim. Select faces at least one face in from the edge for a hole, or grow the "
                        "floor past it first (Extrude Edges by Tiles on the open edge)")
            return {'CANCELLED'}
        if other:
            self.report({'WARNING'}, "The selected faces reach the open edge of the mesh at their side, so there is no "
                        "wall there to cut into. Select faces at least one face in from that edge, or build the wall "
                        "past it first (Extrude Edges by Tiles on the open edge). A wall's open foot or top is fine")
            return {'CANCELLED'}
        if top and self.shape != 'DOOR':
            # cut from above there is no top to round off: cut it as a Doorway, and say how to
            # get the round top
            self._shape = 'DOOR'
            held.append(f"cut as a Doorway: the selection reaches the wall's open top, so there is no top to round "
                        f"off (for an {'Arch' if self.shape == 'ARCH' else 'Cave Mouth'}, select faces below the top "
                        f"row)")
        if not is_wall and (abs(self.slope) > 1e-6 or abs(self.bend) > 1e-6):
            # a pit or a hole in a ceiling has no Slope or Bend: cut it without them
            self._slope = self._bend = 0.0
            held.append('Slope and Bend left out: they are for openings in walls, and these faces face up or down '
                        '(Far End Size widens or narrows a pit)')
        keep_floor = self.keep_floor or bool(foot)
        u_ax, v_ax = plane_basis(front)
        outer_pts = [M @ v.co for f in faces for v in f.verts]
        zmin = min(p.z for p in outer_pts)
        frame = self.frame if self._shape == 'DOOR' else max(self.frame, 0.25)
        too_wide = (f"A {frame:g}-tile frame leaves no opening inside this selection: the frame is cut from every "
                    f"side, so it must be less than half the selection's width and height. Make Frame smaller"
                    f"{' (Arch and Cave use at least 0.25)' if self._shape != 'DOOR' else ''} or select more wall faces")
        if frame > 0:
            spans = [max(p.dot(axis) for p in outer_pts) - min(p.dot(axis) for p in outer_pts) for axis in (u_ax, v_ax)]
            if 2.0 * frame * t >= min(spans) - 1e-4 * t:
                # hold the frame to the widest that leaves an opening, in twentieths of a tile;
                # an Arch or Cave Mouth needs a quarter tile of frame, a Doorway none
                fit = E.floor_to(min(spans) / (2.0 * t) - 0.05, 0.05)
                least = 0.25 if self._shape != 'DOOR' else 0.0
                if fit < least - 1e-9:
                    raise E.Refuse(too_wide)
                held.append(f'Frame held to {fit:g} tiles from {frame:g}: wider would leave no opening inside the '
                            f'selection' if fit > 0 else f'no Frame (a {frame:g}-tile one would leave no opening '
                            f'inside the selection)')
                frame = fit
        inner = list(faces)
        frame_faces = []
        if frame > 0:
            # Inset at true world size, so the frame is the same width on the sides and the top of a
            # non-uniformly scaled wall: work in rotation x |scale| (lengths as in the world; a mirror
            # only reverses winding, which would turn the inset outward), then map back.
            _loc, rot, sca = M.decompose()
            L = (rot.to_matrix() @ Matrix.Diagonal(Vector([abs(c) or 1.0 for c in sca]))).to_4x4()
            region = list({v for f in inner for v in f.verts})
            before = {f: _world_normal(f, M) for f in inner}
            bmesh.ops.transform(bm, matrix=L, verts=region)
            # an open foot or top gets no frame: the floor (or the open top) runs straight through
            res = bmesh.ops.inset_region(bm, faces=inner, thickness=frame * t, depth=0.0,
                                         use_even_offset=True, use_boundary=not (foot or top))
            frame_faces = res['faces']
            moved = {v for f in inner + frame_faces for v in f.verts}
            bmesh.ops.transform(bm, matrix=L.inverted(), verts=list(moved))
            # A frame as wide as half the selection folds the inset over itself: the inside turns round or shrinks to
            # nothing, and the opening built from it had hidden faces, T-junctions and flipped neighbours (a 0.5-tile
            # frame on a 1-tile-high selection). The span test above catches it on a plain patch; this catches a
            # narrow part of an irregular one. Nothing is left to open, so say so; the runner puts the mesh back.
            for f in inner:
                f.normal_update()
            if any(not f.is_valid or f.calc_area() <= 1e-6 * t * t or _world_normal(f, M).dot(before[f]) <= 0.0
                   for f in inner):
                raise E.Refuse(too_wide)
            for f in frame_faces:
                paint.set_role(f, paint.role_of(f) or 'rock')
        # the outline edges on the open foot and top, as they are after any frame (the inner faces' open edges)
        foot_edges, top_edges = set(), set()
        if foot or top:
            foot_edges, top_edges, _other = E.open_outline(inner, M, t)
            if bool(foot_edges) != bool(foot) or bool(top_edges) != bool(top) or _other:
                raise E.Refuse('The frame leaves the opening off the open edge of the mesh. Make Frame 0 for an '
                               'opening at a wall\'s open foot or top')
        hole_edges = {e for f in inner for e in f.edges}
        dropped = []
        if frame > 0 and keep_floor and not foot:
            lim = zmin + frame * t * 1.01
            dropped = [f for f in frame_faces if all((M @ v.co).z <= lim for v in f.verts)]
            hole_edges |= {e for f in dropped for e in f.edges}
        inner_verts = {v for f in inner for v in f.verts}
        bmesh.ops.delete(bm, geom=inner + dropped, context='FACES_ONLY')
        keep = foot_edges | top_edges
        hole = [e for e in hole_edges if e.is_valid and (len(e.link_faces) == 1 or e in keep)]
        E.remove_loose(bm, hole_edges, inner_verts, keep_edge=lambda e: e in keep)
        loop = walk_loop(hole)
        if loop is None:
            self.report({'WARNING'}, 'The outline of the opening touches itself at a corner (two faces meeting only '
                                     'at a point), so it is not one clean loop. Select or deselect a face there so '
                                     'the patch joins edge to edge')
            return {'CANCELLED'}
        # a cut from above: the open top's middle vertices go, and its two ends are left unjoined (no roof)
        skip = ()
        if top_edges:
            n = len(loop)
            on_top = [E.edge_between(loop[i], loop[(i + 1) % n]) in top_edges for i in range(n)]
            first = next(i for i in range(n) if on_top[i] and not on_top[i - 1])
            loop = loop[first:] + loop[:first]                  # the open top starts the loop
            run = 0
            while run < n and on_top[(first + run) % n]:
                run += 1
            # by position, not set order (memory addresses): the freed slots are reused in this order, so the
            # passage's edges are stored the same way every run
            for e in sorted((e for e in top_edges if e.is_valid), key=lambda e: sorted(tuple(v.co) for v in e.verts)):
                bm.edges.remove(e)
            middle = loop[1:run]
            loop = [loop[0]] + loop[run:]                       # the run's two ends, then on round the opening
            for v in middle:
                if v.is_valid and not v.link_edges:
                    bm.verts.remove(v)
            skip = (0,)                                         # no quad between the run's two ends
        # shape the outline inside the frame
        if self._shape in {'ARCH', 'CAVE'}:
            pts = {v: M @ v.co for v in loop}
            c = sum(pts.values(), Vector()) / len(pts)
            # The width comes from the points that are shaped. With Floor Level with Ground the floor points stay put,
            # and they are the selection's own corners (the frame below the opening is taken out), so measuring them
            # too made the arch as wide as the whole selection: at the springing line it ran out onto the frame's outer
            # edge and left T-junctions there.
            shaped = [p for p in pts.values() if not (keep_floor and p.z <= zmin + 1e-4 * t)] or list(pts.values())
            xs = [(p - c).dot(u_ax) for p in shaped]
            ys = [(p - c).dot(v_ax) for p in pts.values()]
            hw = max(1e-6, (max(xs) - min(xs)) / 2)
            xc = (max(xs) + min(xs)) / 2
            ymin, ymax = min(ys), max(ys)
            import random
            rng = random.Random(self.seed)
            for v, p in pts.items():
                if keep_floor and (p.z <= zmin + 1e-4 * t):
                    continue
                x = (p - c).dot(u_ax) - xc
                y = (p - c).dot(v_ax)
                if self._shape == 'ARCH':
                    # above the springing line, project from the arch centre onto a half ellipse,
                    # so neighbouring outline points keep their order and never meet
                    spring = max(ymin + 0.25 * (ymax - ymin), ymax - hw)
                    if y > spring:
                        ry = max(1e-6, ymax - spring)
                        ang = math.atan2((y - spring) / ry, x / hw)
                        x = hw * math.cos(ang)
                        y = spring + ry * math.sin(ang)
                else:
                    yc = (ymax + ymin) / 2
                    hh = max(1e-6, (ymax - ymin) / 2)
                    ang = math.atan2((y - yc) / hh, x / hw)
                    rough = 1.0 + rng.uniform(-0.08, 0.04)
                    x = hw * math.cos(ang) * rough
                    y = yc + hh * math.sin(ang) * rough
                    if keep_floor and y < ymin + 0.15 * hh:
                        y = max(y, ymin)
                q = c + u_ax * (x + xc) + v_ax * y + front * (p - c).dot(front)
                v.co = inv @ q
        n_rows = (E.spaced_rows(self._depth_used, self.depth_spacing) if self.depth_spacing
                  else max(1, int(round(self._depth_used / spacing))))
        self._held_bend = None
        place, n_rows, notes = self._passage(loop, M, front, t, n_rows)
        if self._held_bend:
            held.append(self._held_bend)
        made, last = extrude_back(paint, ob, loop, -front, self._depth_used * t, n_rows,
                                  open_back=self.back == 'OPEN', place=place, skip=skip)
        open_back = self.back == 'OPEN'
        if not open_back:
            from . import edit_repair
            # the closed end faces back down the passage: after a Bend that is the opening's front turned with it
            # (the unturned front capped a 90 degree bend's end sideways-on and a 180 degree one inside out)
            turn = self._bend * self._depth_used / max(self.depth, 1e-9)       # a held Depth's share of the Bend
            far_front = Matrix.Rotation(math.radians(turn), 3, 'Z') @ front if is_wall else front
            try:
                capped = edit_repair.fill_loop(paint, ob, last, 'AUTO', 'TRIANGLE', 1.0, far_front)
                made += capped
            except ValueError:
                # the far end's outline will not lie flat as one sheet (an Arch's round top
                # far down a deep passage): leave it open, a port, and say so
                open_back = True
                held.append('the far end left open, a port: closed, its outline would fold over itself')
        if open_back:
            k = 1 + sum(1 for g in ob.vertex_groups if g.name.startswith('port_opening_'))
            add_port(ob, bm, last, f'port_opening_{k}')
        E.finish(ob, bm, select=[e for f in made for e in f.edges if e.is_boundary] or made)
        E.record(ob, 'cut_opening', self)
        if foot:
            notes.append('the open foot is the floor line')
        if top_edges:
            notes.append('cut from the open top, so no roof')
        self._said = ({'WARNING'} if held else {'INFO'},
                      f"Opening cut {E.plural(self._depth_used, 'tile')} deep in {E.plural(n_rows, 'row')}"
                      + ('; the open end is the port group' if open_back else '')
                      + ''.join('; ' + note for note in notes + held))
        return {'FINISHED'}

    def _passage(self, loop, M, front, t, n_rows):
        """(place, rows, notes): where the opening's points land along the passage (extrude_back's `place`), with
        Slope, Far End Size and Bend, and the rows it needs. None for a plain straight passage."""
        # a held Depth builds the first part of the same passage: Slope and Bend go with it, so its climb and its
        # turn per tile stay as asked
        part = getattr(self, '_depth_used', self.depth) / max(self.depth, 1e-9)
        slope, size = getattr(self, '_slope', self.slope) * part, self.far_size
        bend = math.radians(getattr(self, '_bend', self.bend) * part)
        notes = []
        if abs(slope) < 1e-6 and abs(size - 1.0) < 1e-6 and abs(bend) < 1e-6:
            return None, n_rows, notes
        W = [M @ v.co for v in loop]
        depth = getattr(self, '_depth_used', self.depth) * t
        u_ax, v_ax = plane_basis(front)
        # the anchor: the middle of the opening's floor line, where the passage's centre line starts
        xs = [p.dot(u_ax) for p in W]
        ys = [p.dot(v_ax) for p in W]
        mid_w = sum(W, Vector()) / len(W)
        anchor = mid_w + u_ax * ((max(xs) + min(xs)) / 2 - mid_w.dot(u_ax)) + v_ax * (min(ys) - mid_w.dot(v_ax))
        ahead = -front

        def grown(p, u):
            if abs(size - 1.0) < 1e-6:
                return p
            q = p - anchor
            along = front * q.dot(front)
            return anchor + along + (q - along) * (1.0 + (size - 1.0) * u)
        flat_ahead = Vector((ahead.x, ahead.y, 0.0)).normalized()

        def passage(bend):
            """(place, rows the bend needs, how far behind the wall the far end stays (least), how far across it
            moves), or None when the bend is tighter than the passage is wide (its inside wall would fold)."""
            if abs(bend) < 1e-6:
                def place(p, u):
                    return grown(p, u) + ahead * (depth * u) + E.UP * (slope * t * u)
                need = 0
            else:
                right = flat_ahead.cross(E.UP).normalized()
                radius = depth / abs(bend)
                inside = -right if bend > 0 else right        # a left turn (above 0) turns about a point on the left
                reach = max([(p - anchor).dot(inside) for p in W] + [0.0]) * max(1.0, size)
                if reach > 0.75 * radius:
                    return None
                pivot = anchor + inside * radius
                sign = 1.0 if bend > 0 else -1.0
                need = int(math.ceil(abs(math.degrees(bend)) / 15.0 - 1e-9))     # at most 15° a row: a curve

                def place(p, u, pivot=pivot, sign=sign, bend=bend):
                    q = grown(p, u) + E.UP * (slope * t * u)
                    return pivot + Matrix.Rotation(sign * abs(bend) * u, 3, 'Z') @ (q - pivot)
            # The far end must stay in the rock: a bend near 180 degrees brings it back to the wall face (the
            # passage came out through the wall), and a Slope or Far End Size moving the rings far across a shallow
            # Depth ran the passage all but flush behind the face, its edges passing within a T-junction's distance
            # of the wall's vertices (Depth 0.05 with Slope 3, or Far End Size 4)
            back, across = None, 0.0
            for p in W:
                move = place(p, 1.0) - p
                d = move.dot(flat_ahead if abs(bend) > 1e-6 else ahead)
                back = d if back is None else min(back, d)
                across = max(across, (move - (flat_ahead if abs(bend) > 1e-6 else ahead) * d).length)
            return place, need, back, across

        def why_not(found, bend):
            """Why a bent passage does not build here (None when it does): its inside wall folds, its far end
            comes back to the wall face, or it runs all but flush behind the face."""
            if found is None:
                return 'tighter, the passage\'s inside wall would fold over itself at this Depth'
            if abs(bend) < 1e-6:
                return None
            if found[2] < min(0.1 * t, 0.5 * depth):
                return 'further, its far end would come back to the wall face'
            if found[3] > SHALLOW * max(found[2], 1e-9 * t):
                return 'further, its far end would run all but flush behind the wall face'
            return None

        def keeps_in(found, bend):
            return why_not(found, bend) is None

        found = passage(bend)
        if not keeps_in(found, bend):
            # hold the Bend to the most that builds here, in whole degrees: the inside wall folds past a
            # turn of 0.75 x Depth / the passage's reach, and near 180 degrees the far end comes back to the wall
            # face; the turn per tile of a held Depth stays as asked, so the held Bend is the whole passage's
            asked = abs(math.degrees(bend))
            sign = 1.0 if bend > 0 else -1.0
            why = why_not(found, bend)
            right = flat_ahead.cross(E.UP).normalized()
            inside = -right if bend > 0 else right
            reach = max([(p - anchor).dot(inside) for p in W] + [0.0])
            most = math.degrees(0.75 * depth / (reach * max(1.0, size))) if reach > 1e-9 else asked
            fit = None
            # down to 0: a straight passage that builds is held to that, and one too shallow for its Slope or Far
            # End Size even straight goes on to the refusal below that names them
            for whole in range(min(int(asked), int(most)), -1, -1):
                trial = math.radians(whole) * sign
                got = passage(trial)
                if keeps_in(got, trial):
                    fit, found = whole, got
                    break
            if fit is None:
                raise E.Refuse(f'A {abs(self.bend):g}° bend over {depth / t:g} tiles leaves no passage here: bent '
                               f'any {why}. Make Depth longer or Bend smaller')
            bend = math.radians(fit) * sign
            whole_bend = fit / max(part, 1e-9)
            self._bend = sign * whole_bend
            self._held_bend = (f'Bend held to {whole_bend:g}°{" (a straight passage)" if fit == 0 else ""} from '
                               f'{abs(self.bend):g}°: bent any {why}')
        place, need, back, across = found
        if need > n_rows:
            notes.append(f'{need} rows for the bend')
            n_rows = need
        if across > SHALLOW * max(back, 1e-9 * t):
            causes = ' and '.join(c for c, on in (('Slope', abs(slope) > 1e-6), ('Far End Size', abs(size - 1.0) > 1e-6),
                                                  ('Bend', abs(bend) > 1e-6)) if on) or 'Bend'
            raise E.Refuse(f'The passage is too shallow for its {causes}: its far end moves '
                           f'{across / t:.1f} tiles across over {back / t:.2f} tiles of depth, so it runs all but '
                           f'flush behind the wall face. Make Depth at least {across / SHALLOW / t:.2f} tiles, or '
                           f'{causes} smaller')
        return place, n_rows, notes


# ---------------------------------------------------------------------------
# Which way a tunnel leaves an opening (Live Tunnel between Openings)
# ---------------------------------------------------------------------------

def _loop_dir(loop, M, other_centre):
    """Which way a tunnel leaves an opening loop: away from the faces already on it."""
    W = [M @ v.co for v in loop]
    c = sum(W, Vector()) / len(W)
    faces = {f for v in loop for f in v.link_faces}
    if faces:
        fc = sum((M @ f.calc_center_median() for f in faces), Vector()) / len(faces)
        d = c - fc
        if d.length > 1e-9:
            d.normalize()
            # the loop normal is the cleaner direction; keep its sign from the faces
            nrm = Vector()
            for i in range(len(W)):
                nrm += W[i].cross(W[(i + 1) % len(W)])
            if nrm.length > 1e-9:
                nrm.normalize()
                return nrm if nrm.dot(d) >= 0 else -nrm
            return d
    d = other_centre - c
    return d.normalized() if d.length > 1e-9 else Vector((1, 0, 0))


class PS1_OT_inset_tiles(bpy.types.Operator):
    """Inset the selected faces by a width in tiles, measured in the world (a scaled or mirrored object gets
the width you typed). The new rim is quads round the inner faces, which stay selected; Depth raises or sinks
them, for a kerb, a plinth or a shallow pool"""
    bl_idname = 'ps1.inset_tiles'
    check_generated_geometry = True
    bl_label = 'Inset by Tiles'
    bl_options = {'REGISTER', 'UNDO'}

    width: FloatProperty(name='Width (tiles)', step=25, default=0.5, min=0.01, max=100.0, description="How far in from each face's edge the inset starts (tiles)")
    depth: FloatProperty(name='Depth (tiles)', step=25, default=0.0, min=-100.0, max=100.0,
                         description='Move the inner faces along their normal: positive raises, negative sinks')
    individual: BoolProperty(name='Each Face', default=False,
                             description='Inset every selected face on its own instead of the region as a whole')
    rim_role: EnumProperty(name='Rim Surface', items=[
        ('KEEP', 'Keep', 'The rim keeps the surface, and the atlas tile, of the faces it was cut from'),
        ('paving', 'Paving', ''), ('rock', 'Rock', ''), ('grass', 'Grass', ''), ('floor', 'Floor', '')],
        default='KEEP', description='The surface role the new rim faces get')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def execute(self, context):
        # Hold, don't refuse: a Width the faces can't take is halved until it fits, down to a
        # twentieth of a tile (the default 0.5 on 1-tile floor faces met in the middle and was refused 46 times in
        # 60 in the builder sweep)
        tries, w = [], self.width
        while w / 2 >= 0.05:
            w /= 2
            tries.append({'_width': w})
        return E.held_retries(self, context, self._build, tries, retry_refusals=True, _width=self.width)

    @E.guarded
    def _build(self, context):
        ob, bm, paint, t = E.start(context)
        faces = [f for f in bm.faces if f.select]
        if not faces:
            self.report({'WARNING'}, 'Select the faces to inset (Face Select, 3)')
            return {'CANCELLED'}
        width = self._width
        M = ob.matrix_world.copy()
        mirrored = M.to_3x3().determinant() < 0
        facing = {f: _world_normal(f, M) for f in faces}
        shown = {f: paint.shown_tile(f) for f in faces}     # the atlas tile each face is on, painted by hand or Sprotile
        # Work in world coordinates so the width is in world tiles whatever the object's scale. The inset reads only
        # the selected faces, so only their vertices go to the world and back (the inset's new ones come back with
        # them); the rest of the level is not touched, so the guard need not check it. A mirrored object's faces
        # wind the other way there, so the whole mesh is turned round for the inset and back after, and the
        # vertices the inset can't move are put back exactly after the trip.
        res = None
        if mirrored:
            inset = {v for f in faces for v in f.verts}
            keep = [(v, v.co.copy()) for v in bm.verts if v not in inset]
            bmesh.ops.transform(bm, matrix=M, verts=list(bm.verts))
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        else:
            moved = list({v: None for f in faces for v in f.verts})
            bmesh.ops.transform(bm, matrix=M, verts=moved)
        try:
            if self.individual:
                res = bmesh.ops.inset_individual(bm, faces=faces, thickness=width * t, depth=self.depth * t,
                                                 use_even_offset=True, use_relative_offset=False)
            else:
                res = bmesh.ops.inset_region(bm, faces=faces, thickness=width * t, depth=self.depth * t,
                                             use_boundary=True, use_even_offset=True, use_relative_offset=False,
                                             use_edge_rail=False, use_outset=False)
        finally:
            if mirrored:
                bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
                bmesh.ops.transform(bm, matrix=M.inverted_safe(), verts=list(bm.verts))
                for v, co in keep:
                    v.co = co
            else:
                seen = set(moved)
                new = [] if res is None else list({v: None for f in res['faces'] if f.is_valid for v in f.verts
                                                   if v not in seen})
                bmesh.ops.transform(bm, matrix=M.inverted_safe(), verts=[v for v in moved if v.is_valid] + new)
        rim = [f for f in res['faces'] if f.is_valid]
        # Wider than the faces allow, the inset passes through itself: the inner faces collapse or turn over,
        # and the rim turns upside down. Refuse (the mesh is put back) rather than keep that.
        bm.normal_update()
        tiny = (0.01 * t) ** 2
        for f, before in facing.items():
            if not f.is_valid:
                continue
            area = sum(((M @ f.verts[i].co) - (M @ f.verts[0].co)).cross((M @ f.verts[i + 1].co) - (M @ f.verts[0].co)).length
                       for i in range(1, len(f.verts) - 1)) / 2
            if area < tiny or _world_normal(f, M).dot(before) < 0.5:
                raise E.Refuse(f'{self.width:g} tiles is wider than the selected faces allow: the inset would pass '
                               f'through itself. Use a smaller Width, or Each Face off for a region')
        up = sum(facing.values(), Vector()).normalized() if facing else Vector((0, 0, 1))

        def crossed(f):
            # A rim quad whose inner edge has passed its outer one is a bow-tie: its corner triangles face opposite
            # ways (a proper quad's four corner triangles all face the same way).
            P = [M @ v.co for v in f.verts]
            if len(P) != 4:
                return False
            n = [(P[(i + 1) % 4] - P[i]).cross(P[(i + 3) % 4] - P[i]) for i in range(4)]
            n = [x for x in n if x.length > 1e-12]
            return any(a.dot(b) < 0 for a in n for b in n)
        if any(_world_normal(f, M).dot(up) < -0.5 or crossed(f) for f in rim):
            raise E.Refuse(f'{self.width:g} tiles is wider than the selected faces allow: the rim would turn over. '
                           f'Use a smaller Width')
        for f in rim:
            paint.project_uvs(f)
            if self.rim_role != 'KEEP':
                paint.set_role(f, self.rim_role)
                continue
            source = next((g for e in f.edges for g in e.link_faces if shown.get(g)), None)
            if source is not None:
                paint.tiles[f] = shown[source]
        inner = [f for f in faces if f.is_valid]
        if self.depth:
            for f in inner:
                if not shown.get(f):
                    paint.project_uvs(f)
        E.finish(ob, bm, select=inner)
        E.record(ob, 'inset_tiles', self)
        held = width < self.width
        self._said = ({'WARNING'} if held else {'INFO'},
                      f"{E.plural(len(rim), 'rim face')} round {E.plural(len(inner), 'face')}, {width:g} tiles wide"
                      + (f', {self.depth:+g} tiles' if self.depth else '')
                      + (f' (Width held: {self.width:g} tiles would pass through the selected faces)' if held else ''))
        return {'FINISHED'}


class PS1_OT_shade_selected(bpy.types.Operator, E.core()._ShadeProps):
    """Store light and shade in Tint on the selected faces only: dark corners and bright tops, or a coloured sun and
shade like the Spyro levels. The rest of the mesh keeps its Tint; everything visible can shade the selection"""
    bl_idname = 'ps1.shade_selected'
    bl_label = 'Shade Selected Faces'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.edit_only
    def execute(self, context):
        api = E.core()
        ob = context.edit_object
        if not any(f.select and not f.hide for f in bmesh.from_edit_mesh(ob.data).faces):
            self.report({'WARNING'}, 'Select the faces to shade (Face Select, 3)')
            return {'CANCELLED'}
        bvh, dirs = None, ()
        if self.strength:
            pool = list(context.visible_objects)
            if ob not in pool:
                pool.append(ob)
            bvh = api.scene_occluders(context, pool)
            if bvh is None:
                self.report({'WARNING'}, 'Nothing to shade against')
                return {'CANCELLED'}
            dirs = api._hemisphere_dirs(self.samples)
        # Only now create missing appearance layers, which invalidate held faces.
        try:
            ob, bm, paint, t = E.start(context)
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        faces = [f for f in bm.faces if f.select and not f.hide]
        M = ob.matrix_world
        nmat = E.normal_matrix(M)
        bias = 1e-3 * t
        dist = self.distance * t
        bm.normal_update()
        light_at = self.prepare_light(context, t)
        light, corner = {}, {}
        crease = self.crease
        if crease >= 180.0 or paint.loop_col is None:
            for f in faces:
                for v in f.verts:
                    if v not in light:
                        light[v] = light_at(bvh, dirs, M @ v.co, (nmat @ v.normal).normalized(), dist, bias)
        else:
            # each corner averages the faces round its vertex within Crease Angle of its own face
            cos_lim = math.cos(math.radians(crease))
            for f in faces:
                for lp in f.loops:
                    acc = Vector((0.0, 0.0, 0.0))
                    for g in lp.vert.link_faces:
                        if g.normal.dot(f.normal) >= cos_lim - 1e-9:
                            acc += g.normal * g.calc_area()
                    n = acc.normalized() if acc.length > 1e-12 else f.normal.copy()
                    key = (lp.vert.index, round(n.x, 4), round(n.y, 4), round(n.z, 4))
                    if key not in corner:
                        corner[key] = light_at(bvh, dirs, M @ lp.vert.co, (nmat @ n).normalized(), dist, bias)
                    corner[lp] = corner[key]
        scale = paint.scale
        multiply = self.multiply

        def shade(element, colour):
            if element in corner:
                r, g, b = corner[element]
            else:
                r, g, b = light[element if isinstance(element, bmesh.types.BMVert) else element.vert]
            # Lighting has no alpha component. Match Bake Tint Shading on imported levels.
            old = element[colour]
            if multiply:
                element[colour] = (min(1.0, old[0] * r), min(1.0, old[1] * g), min(1.0, old[2] * b), old[3])
            else:
                element[colour] = (min(1.0, r * scale), min(1.0, g * scale), min(1.0, b * scale), old[3])

        if paint.loop_col is not None:
            for f in faces:
                for loop in f.loops:
                    shade(loop, paint.loop_col)
            where = 'faces'
        else:
            # A point-colour layer (an imported level): the vertices of the selected faces, which also shade
            # the neighbouring faces that share them.
            for v in light:
                shade(v, paint.vert_col)
            where = 'faces (point colours: their vertices)'
        bmesh.update_edit_mesh(ob.data)
        E.record(ob, 'shade_selected', self)
        self.report({'INFO'}, f"Shaded {len(faces)} {where} into '{paint.attr}'. Material Preview shows the x2 result")
        return {'FINISHED'}


CLASSES = (PS1_OT_raise_terrace, PS1_OT_grow_tower, PS1_OT_cut_opening, PS1_OT_shade_selected, PS1_OT_inset_tiles)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
