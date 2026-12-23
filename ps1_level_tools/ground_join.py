# SPDX-License-Identifier: GPL-3.0-or-later
"""Join Into Ground: weld any mesh piece into the ground it stands on.

Bake and Join welds a live piece into the mesh it was started on; this does the same for any mesh: a hut, a
pillar, a rock, a piece Build Ground seated, a hand-made ledge. The piece is joined into the active mesh (the
ground) and welded where it meets it, with the same steps Bake and Join takes (live_bridge.join_into):

* feet within Set Feet on Ground of the floor below are moved onto it (kept only when that welds as cleanly);
* a round foot (a pillar, a tower, a rock's base ring) has the floor re-cut round it, as Sunken Pit's pads are;
* any other foot standing on the floor has the floor cut along it, the floor inside a closed foot taken out, and
  its vertices welded; a foot against a wall is seated on it, and vertices touching the ground's open edges weld.

Every join is checked: when the ground has a Check Level Mesh fault it did not have before, the ground is put back
as it was and the piece stays where it is, unless Join Anyway is on. The piece itself is kept, hidden, so it can be
moved and joined again (Undo works as well).
"""
import math

import bmesh
import bpy
from bpy.props import BoolProperty, FloatProperty

from .package import core

FAULT_KEYS = ('hidden', 'crossing', 'tees', 'over_shared_edges', 'inconsistent_edges', 'ngons', 'degenerate')
FAULT_WORDS = {'hidden': 'hidden face', 'crossing': 'face through another', 'tees': 'T-junction',
               'over_shared_edges': 'edge with three faces', 'inconsistent_edges': 'neighbours facing different ways',
               'ngons': 'n-gon', 'degenerate': 'face without area'}
ROUND_SHARE = 0.8       # a foot loop is round when its nearest point is at least this share of its furthest from its middle


def fault_counts(context, ob):
    """{fault key: count} of what Check Level Mesh finds on ob's mesh (water hides nothing)."""
    from . import mesh_workshop
    bm = bmesh.new()
    try:
        bm.from_mesh(ob.data)
        bm.normal_update()
        found = mesh_workshop.level_audit(context, ob, bm, hidden=True)
        return {key: int(found.get(key, 0) or 0) for key in FAULT_KEYS}
    finally:
        bm.free()


def new_faults(before, after):
    """The faults `after` has more of than `before`, in words ('2 T-junctions, 1 hidden face'), or ''."""
    parts = []
    for key in FAULT_KEYS:
        more = after.get(key, 0) - before.get(key, 0)
        if more > 0:
            word = FAULT_WORDS[key]
            plural = ('faces through others' if key == 'crossing' else
                      'neighbours facing different ways' if key == 'inconsistent_edges' else
                      word.replace('face ', 'faces ', 1) if word.startswith('face ') else
                      word.replace('edge ', 'edges ', 1) if word.startswith('edge ') else word + 's')
            parts.append(f"{more} {word if more == 1 else plural}")
    return ', '.join(parts)


def _foot_loops(me, matrix, tile):
    """The closed loops of open edges at the piece's lowest, as world (x, y) points."""
    W = [matrix @ v.co for v in me.vertices]
    if not W:
        return []
    low = min(w.z for w in W)
    tol = 0.02 * tile
    count = {}
    for p in me.polygons:
        vs = list(p.vertices)
        for a, b in zip(vs, vs[1:] + vs[:1]):
            key = (min(a, b), max(a, b))
            count[key] = count.get(key, 0) + 1
    adj = {}
    for (a, b), n in count.items():
        if n == 1 and W[a].z <= low + tol and W[b].z <= low + tol:
            adj.setdefault(a, []).append(b)
            adj.setdefault(b, []).append(a)
    loops, seen = [], set()
    for start in adj:
        if start in seen or len(adj[start]) != 2:
            continue
        loop, prev, cur = [start], None, start
        seen.add(start)
        while True:
            nxt = [x for x in adj[cur] if x != prev]
            if len(adj[cur]) != 2 or not nxt:
                loop = None
                break
            prev, cur = cur, nxt[0]
            if cur == start:
                break
            if cur in seen:
                loop = None
                break
            loop.append(cur)
            seen.add(cur)
        if loop and len(loop) >= 3:
            loops.append([(W[i].x, W[i].y) for i in loop])
    return loops


def is_round(loop):
    """Whether a foot loop is round (six points or more, all about as far from its middle)."""
    if len(loop) < 6:
        return False
    cx = sum(p[0] for p in loop) / len(loop)
    cy = sum(p[1] for p in loop) / len(loop)
    radii = [math.hypot(p[0] - cx, p[1] - cy) for p in loop]
    return max(radii) > 0 and min(radii) >= ROUND_SHARE * max(radii)


PIECE_ATTR = '_ps1_join_piece'
REFILL_WHY = []         # why the floor round a foot was not filled afresh, for the sweep
TRIES = []              # (piece, way, whether it applied, faults it added): what the last joins tried, for the sweep
OFF_EDGE = '\x00off'    # marks a refusal where a foot runs past the edge of the floor
METHOD_NOTES = {'REFILL': 'the floor round {feet} filled afresh', 'ROUND': 'the floor re-cut round {feet}',
                'CUT': '', 'RECUT': 'the floor re-cut round {feet}'}


def join_mesh(context, mesh, placed, name, ground, tile, methods, drape=1.0, join_anyway=False, lowest=True):
    """Join `mesh` (its faces marked PIECE_ATTR, placed by the matrix `placed`) into `ground`, trying each of `methods`
    on the ground as it was until one adds no Check Level Mesh fault (the mesh's own faults aside). Returns
    (score, method, welded, words): score 0 when that way is clean; the ground keeps the best try when it is clean or
    join_anyway, and is as it was otherwise (words then say what the best try would leave, and why)."""
    before = fault_counts(context, ground)
    # the piece's own faults (a cylinder's round cap is an n-gon) come with it, wherever it is joined
    alone = bpy.data.objects.new(name + ' Alone', mesh)
    alone.matrix_world = placed
    alone['ps1_piece_tile'] = tile
    own = fault_counts(context, alone)
    bpy.data.objects.remove(alone)
    before = {key: before[key] + own[key] for key in FAULT_KEYS}
    why_from = len(REFILL_WHY)
    kept = ground.data.copy()                   # the ground as it was, put back before each try and when refused
    overrides = [(i, slot.material) for i, slot in enumerate(ground.material_slots) if slot.link == 'OBJECT']
    best = None                                 # (number of faults added, method, mesh, welded, words)
    try:
        for method in methods:
            if best is not None:
                _put_back(ground, kept.copy(), overrides)
            copy = bpy.data.objects.new(name + ' Joined', mesh.copy())
            for coll in ground.users_collection or [context.scene.collection]:
                coll.objects.link(copy)
            copy.matrix_world = placed
            copy['ps1_piece_tile'] = tile
            welded, done = _join_by(context, copy, ground, method, drape, tile, lowest)
            after = fault_counts(context, ground)
            added = new_faults(before, after) if done else 'no clean way'
            TRIES.append((name, method, done, added))
            score = sum(max(0, after[k] - before[k]) for k in FAULT_KEYS) if done else 10 ** 9
            if best is None or score < best[0]:
                if best is not None:
                    bpy.data.meshes.remove(best[2])
                best = (score, method, ground.data.copy(), welded, added)
            if score == 0:
                break
    except Exception:
        _put_back(ground, kept, overrides)
        if best is not None:
            bpy.data.meshes.remove(best[2])
        raise
    score, method, result, welded, added = best
    if score and not join_anyway:
        _put_back(ground, kept, overrides)
        bpy.data.meshes.remove(result)
        off = any(w in ('foot outside patch', 'foot on outline', 'foot too near outline', 'not all floor',
                        'not all floor (closing)')
                  for w in REFILL_WHY[why_from:])
        return score, None, 0, added + (OFF_EDGE if off else '')
    _put_back(ground, result, overrides)
    bpy.data.meshes.remove(kept)
    _drop_mark(ground)
    return score, method, welded, added


def _closed_underneath(me, matrix, tile):
    """Whether a face at the piece's lowest faces down (a box's bottom). A piece stands in the floor on its feet, the
    open edges round its base; a face under it is one nobody sees, a hidden face wherever the piece is put."""
    W = [matrix @ v.co for v in me.vertices]
    if not W:
        return False
    low = min(w.z for w in W) + 0.02 * tile
    normals = matrix.to_3x3().inverted_safe().transposed()
    return any(all(W[i].z <= low for i in p.vertices) and (normals @ p.normal).normalized().z < -0.5
               for p in me.polygons)


def join_piece(context, piece, ground, drape=1.0, round_feet=True, join_anyway=False):
    """Join a copy of `piece` (as it evaluates) into `ground` and weld it there. Returns (status, message):
    'JOINED', 'FAULTS' (joined anyway, with the faults it added), 'REFUSED' (the ground is as it was).

    Each way of standing the piece in the floor is tried on the ground as it was, in turn, until one adds no Check
    Level Mesh fault: a round foot re-cut round (as Sunken Pit's pads are), the floor round each foot taken out and
    filled afresh between the floor's edge and the foot (refill_feet), the floor cut along the feet (Bake and Join's
    way), and a foot that is not round re-cut round as a round one is."""
    api = core()
    tile = float(ground.get('ps1_piece_tile', piece.get('ps1_piece_tile', api.tile_size(context))))
    graph = context.evaluated_depsgraph_get()
    mesh = bpy.data.meshes.new_from_object(piece.evaluated_get(graph), depsgraph=graph)
    if not len(mesh.polygons):
        bpy.data.meshes.remove(mesh)
        return 'REFUSED', f"'{piece.name}' has no faces to join"
    st = context.scene.ps1_settings
    tint = ground.get('ps1_spline_colour_attr', st.colour_attr)
    if tint and tint in ground.data.color_attributes and tint not in mesh.color_attributes:
        # a piece without the level's Tint (a plain Blender mesh) is lit at neutral, as Build Ground lights its
        # ground, rather than joining black
        api.write_vertex_colours(mesh, [(1.0, 1.0, 1.0)] * len(mesh.vertices), tint, False,
                                 ground.get('ps1_spline_encoding', st.encoding))
    attr = mesh.attributes.new(PIECE_ATTR, 'INT', 'FACE')
    attr.data.foreach_set('value', [1] * len(mesh.polygons))
    feet = _foot_loops(mesh, piece.matrix_world, tile)
    shut = not feet and _closed_underneath(mesh, piece.matrix_world, tile)
    placed = piece.matrix_world.copy()
    lowered = _settle_height(context, piece, ground, feet, drape * tile, tile) if drape > 0 else 0.0
    if lowered:
        placed.translation.z -= lowered
    if feet and round_feet and all(is_round(L) for L in feet):
        methods = ('ROUND', 'REFILL', 'CUT')
    elif feet:
        methods = ('REFILL', 'CUT') + (('RECUT',) if round_feet else ())
    else:
        methods = ('CUT',)
    try:
        score, method, welded, added = join_mesh(context, mesh, placed, piece.name, ground, tile, methods, drape,
                                                 join_anyway)
    finally:
        bpy.data.meshes.remove(mesh)
    if method is None:
        off = added.endswith(OFF_EDGE)
        added = added[:-len(OFF_EDGE)] if off else added
        if off:
            where = (" Its foot runs past the edge of the floor (off the ground, or onto a wall or step): move it onto "
                     "open floor, or turn on Join Anyway")
        elif shut:
            where = (" It is closed underneath, and a face under a piece is one nobody sees: delete its bottom faces "
                     "so it stands open on the floor, or turn on Join Anyway")
        else:
            where = " Move it so its feet sit on the ground or clear of it, or turn on Join Anyway"
        return 'REFUSED', f"'{piece.name}' was not joined: it would leave {added} in {ground.name}.{where}"
    unwelded = int(ground.get('ps1_join_unwelded', 0) or 0)
    stood, seated = int(ground.get('ps1_join_stood', 0) or 0), int(ground.get('ps1_join_seated', 0) or 0)
    draped = int(ground.get('ps1_join_draped', 0) or 0)
    parts = []
    if METHOD_NOTES.get(method) and feet:
        parts.append(METHOD_NOTES[method].format(feet='its foot' if len(feet) == 1 else f'{len(feet)} feet'))
    if stood and method == 'CUT':
        parts.append(f"{stood} foot {'edge' if stood == 1 else 'edges'} cut into the floor")
    if seated:
        parts.append(f"{seated} {'edge' if seated == 1 else 'edges'} seated on a wall")
    if welded:
        parts.append(f"{welded} {'vertex' if welded == 1 else 'vertices'} welded to its open edges")
    if lowered:
        parts.append(f"lowered {lowered / tile:.2f} tiles onto the ground")
    if draped:
        parts.append(f"{draped} foot {'vertex' if draped == 1 else 'vertices'} set on the ground")
    note = ', '.join(parts) or "it touches the ground nowhere, so it is joined as a separate part"
    if unwelded:
        note += f"; {unwelded} touching without joining (Find Unjoined Contacts shows them)"
    if score:
        return 'FAULTS', f"'{piece.name}' joined into {ground.name} ({note}), with {added}: Check Level Mesh shows them"
    return 'JOINED', f"'{piece.name}' joined into {ground.name}: {note}"


def _join_by(context, copy, ground, method, drape, tile, lowest=True):
    """Join `copy` into `ground` one way (see join_piece). Returns (vertices welded, whether that way applied)."""
    from . import live_bridge
    if method == 'REFILL':
        # no draping: the fill meets the foot where it stands, and a foot split where it crosses the floor's edges
        # (as draping does) would no longer be one loop of the piece's own
        welded = live_bridge.join_into(context, copy, ground, weld_only=True)
        return welded, refill_feet(context, ground, tile, lowest) > 0
    round_base = 'EACH' if method in ('ROUND', 'RECUT') else None
    welded = live_bridge.join_into(context, copy, ground, drape=drape, round_base=round_base)
    if round_base and not int(ground.get('ps1_join_round', 0) or 0):
        return welded, False            # no foot could be re-cut round: the plain cut is tried on its own
    return welded, True


def _drop_mark(ground):
    attr = ground.data.attributes.get(PIECE_ATTR)
    if attr is not None:
        ground.data.attributes.remove(attr)


def refill_feet(context, ground, tile, lowest=True):
    """For each closed foot of the joined piece (faces marked PIECE_ATTR) standing on the floor: the floor faces round
    it, out to about one of the floor's own rows past it, are taken out and the ring between the floor's edge there and
    the foot is filled afresh (ground.fill_domain, as Build Ground fills round a seated object), at the floor's height,
    sharing the foot's vertices. A foot whose floor round it is not one plain patch (a wall, a step or the floor's
    edge within reach) is left. Returns the number of feet filled round."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from . import ground as G
    from .edit_seat import _closed_loops
    me = ground.data
    bm = bmesh.new()
    bm.from_mesh(me)
    done = 0
    try:
        lay = bm.faces.layers.int.get(PIECE_ATTR)
        if lay is None:
            return 0
        M = ground.matrix_world
        Mi = M.inverted()
        flip = M.to_3x3().determinant() < 0
        nmat = M.to_3x3().inverted_safe().transposed()
        tol = 0.02 * tile

        def W(v):
            return M @ v.co
        piece = {f for f in bm.faces if f[lay]}
        open_edges = [e for e in bm.edges if e.is_boundary and e.link_faces[0] in piece]
        rings = _closed_loops(open_edges)
        if not rings:
            return 0
        low = min(W(v).z for r in rings for v in r)
        # the feet: loops at the piece's lowest (not an open top; any loop with lowest off: a sunken step's rim), no
        # taller than half a tile
        feet = [r for r in rings if (not lowest or min(W(v).z for v in r) <= low + 0.5 * tile)
                and max(W(v).z for v in r) - min(W(v).z for v in r) <= 0.5 * tile]
        for ring in feet:
            if not all(v.is_valid for v in ring):
                continue
            got = _refill_one(bm, ring, piece, W, Mi, nmat, flip, tile, tol, G, Vector, BVHTree)
            if got is True:
                done += 1
            else:
                REFILL_WHY.append(got)
                piece = {f for f in bm.faces if f.is_valid and f[lay]}
        if done:
            bm.to_mesh(me)
            me.update()
        return done
    finally:
        bm.free()


def _refill_one(bm, ring, piece, W, Mi, nmat, flip, tile, tol, G, Vector, BVHTree):
    F = [W(v) for v in ring]
    F2 = [(p.x, p.y) for p in F]
    zf = sum(p.z for p in F) / len(F)
    lo_x, hi_x = min(p[0] for p in F2), max(p[0] for p in F2)
    lo_y, hi_y = min(p[1] for p in F2), max(p[1] for p in F2)
    segs = list(zip(F2, F2[1:] + F2[:1]))
    ring_set = set(ring)

    def floor(f):
        return (f.is_valid and f not in piece and not f.hide and (nmat @ f.normal).normalized().z > 0.5
                and all(abs(W(v).z - zf) < 0.75 * tile for v in f.verts))
    # the floor's own spacing round the foot sets how far out its faces are taken
    near = [f for f in bm.faces if f not in piece and not f.hide and any(
        lo_x - 2 * tile <= W(v).x <= hi_x + 2 * tile and lo_y - 2 * tile <= W(v).y <= hi_y + 2 * tile for v in f.verts)]
    lengths = sorted(e.calc_length() * 1.0 for f in near for e in f.edges)
    if not lengths:
        return 'no floor near'
    scale = (Mi.inverted().to_3x3() @ Vector((1.0, 0.0, 0.0))).length
    m = min(max(lengths[len(lengths) // 2] * scale, 0.25 * tile), 2.0 * tile)

    def touches(f):
        P = [(W(v).x, W(v).y) for v in f.verts]
        if max(p[0] for p in P) < lo_x - m or min(p[0] for p in P) > hi_x + m:
            return False
        if max(p[1] for p in P) < lo_y - m or min(p[1] for p in P) > hi_y + m:
            return False
        if any(G.point_in_poly(p, F2) or min(G.dist_point_seg(p, a, b) for a, b in segs) < m for p in P):
            return True
        return any(G.point_in_poly(q, P) for q in F2)
    # the floor near the foot; a wall or another piece's side near it stays, and the patch's edge runs along its foot
    region = {f for f in bm.faces if f not in piece and touches(f) and floor(f)}
    # only the floor joined to the foot, edge to edge: floor a level up or down (beyond another step's wall) within
    # reach is not part of it
    under = [f for f in region if any(v in ring_set or G.point_in_poly((W(v).x, W(v).y), F2) for v in f.verts)
             or any(G.point_in_poly(q, [(W(v).x, W(v).y) for v in f.verts]) for q in F2)]
    seeds = [f for f in under if any(abs(W(v).z - zf) <= 0.25 * tile for v in f.verts)]
    if under and not seeds:
        return 'foot not at floor height'       # floor under it, but the foot is sunk into it or stands above it
    joined, todo = set(seeds), list(seeds)
    while todo:
        f = todo.pop()
        for e in f.edges:
            for g in e.link_faces:
                if g in region and g not in joined:
                    joined.add(g)
                    todo.append(g)
    region = joined
    if not region:
        return 'not all floor'
    # close the patch into one disc with one edge round it: the floor round a vertex where its edge meets itself joins
    # it, and so do the faces inside its outer edge (a floor face it skipped, or a hole in it)
    for _round in range(12):
        loops, pinches = _outlines(region)
        if pinches:
            more = {f for v in pinches for f in v.link_faces if f not in region and f not in piece and floor(f)}
            if not more:
                return 'outline not one loop'
            region |= more
            continue
        if not loops:
            return 'outline not one loop'
        outer = max(loops, key=lambda L: abs(G.signed_area([(W(v).x, W(v).y) for v in L])))
        O2 = [(W(v).x, W(v).y) for v in outer]
        # an upright face (a wall's, leaning a hair where its rim was welded) covers next to no floor seen from above:
        # it stands along the patch's edge, not in it
        more = {f for f in bm.faces if f not in region and f not in piece and f.is_valid
                and abs((nmat @ f.normal).normalized().z) > 0.2
                and G.point_in_poly(_middle(f, W), O2)}
        if not more and len(loops) == 1:
            break
        if not all(floor(f) for f in more):
            return 'not all floor (closing)'
        if not more:
            return 'outline not one loop'
        region |= more
    else:
        return 'patch never closed'
    if ring_set & set(outer):
        return 'foot on outline'
    if not all(G.point_in_poly(p, O2) for p in F2):
        return 'foot outside patch'
    Osegs = list(zip(O2, O2[1:] + O2[:1]))
    if min(G.dist_point_seg(p, a, b) for p in F2 for a, b in Osegs) < 0.1 * m:
        return 'foot too near outline'
    # heights for the new points: the floor as it was
    verts = list({v for f in region for v in f.verts})
    index = {v: i for i, v in enumerate(verts)}
    tree = BVHTree.FromPolygons([W(v) for v in verts], [[index[v] for v in f.verts] for f in region])
    if G.signed_area(O2) < 0:
        outer, O2 = outer[::-1], O2[::-1]
    try:
        pts, faces, n_fixed = G.fill_domain(O2, [F2], spacing=m, ring=True, tile=tile)
    except G.GroundError:
        return 'fill refused'
    keep = set(outer) | ring_set
    look = _Look(bm, region, W, tile)            # the floor's materials, roles, UVs and Tint, for the new faces
    bmesh.ops.delete(bm, geom=list(region), context='FACES_ONLY')
    loose = [v for v in verts if v.is_valid and v not in keep and not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context='VERTS')
    for e in [e for e in bm.edges if e.is_valid and not e.link_faces and all(v in keep for v in e.verts)]:
        bm.edges.remove(e)
    fixed = list(outer) + list(ring)
    made_v = []
    for k in range(n_fixed, len(pts)):
        x, y = pts[k]
        hit = tree.ray_cast(Vector((x, y, zf + 4 * tile)), Vector((0.0, 0.0, -1.0)), 8 * tile)[0]
        z = hit.z if hit is not None else zf
        made_v.append(bm.verts.new(Mi @ Vector((x, y, z))))
    every = fixed + made_v
    for f in faces:
        vs = [every[i] for i in f]
        if flip:
            vs.reverse()
        try:
            face = bm.faces.new(vs)
        except ValueError:
            continue                    # already there (an edge of the foot's own): Check Level Mesh judges the rest
        look.dress(face)
    bm.normal_update()
    return True


class _Look:
    """The appearance of a patch of floor, read before it is taken out, put on the faces that replace it: each new
    face takes the material and face settings (surface role, band) of the old face nearest it; each corner the UVs
    and Tint of the old floor's nearest vertex, its UVs moved on by how far it lies from that vertex (one texture
    repeat per tile, top down, as Build Ground maps its floor)."""

    def __init__(self, bm, region, W, tile):
        from mathutils import kdtree
        self.W, self.tile = W, float(tile)
        self.uv = list(bm.loops.layers.uv.values())
        self.colour = list(bm.loops.layers.float_color.values()) + list(bm.loops.layers.color.values())
        self.ints = list(bm.faces.layers.int.values())
        self.faces = [(_middle(f, W), f.material_index, [f[layer] for layer in self.ints]) for f in region]
        corners = {}
        for f in region:
            for loop in f.loops:
                corners.setdefault(loop.vert, ([loop[layer].uv.copy() for layer in self.uv],
                                               [tuple(loop[layer]) for layer in self.colour]))
        self.corners = [(W(v), got) for v, got in corners.items()]
        self.tree = kdtree.KDTree(len(self.corners))
        for i, (p, _got) in enumerate(self.corners):
            self.tree.insert((p.x, p.y, 0.0), i)
        self.tree.balance()

    def dress(self, face):
        if not self.faces:
            return
        c = _middle(face, self.W)
        _c, material, ints = min(self.faces, key=lambda item: (item[0][0] - c[0]) ** 2 + (item[0][1] - c[1]) ** 2)
        face.material_index = material
        for layer, value in zip(self.ints, ints):
            face[layer] = value
        if not self.corners:
            return
        for loop in face.loops:
            p = self.W(loop.vert)
            _co, i, _d = self.tree.find((p.x, p.y, 0.0))
            q, (uvs, colours) = self.corners[i]
            for layer, uv in zip(self.uv, uvs):
                loop[layer].uv = (uv.x + (p.x - q.x) / self.tile, uv.y + (p.y - q.y) / self.tile)
            for layer, colour in zip(self.colour, colours):
                loop[layer] = colour


def _middle(f, W):
    P = [W(v) for v in f.verts]
    return (sum(p.x for p in P) / len(P), sum(p.y for p in P) / len(P))


def _outlines(faces):
    """(the loops of vertices round a patch of faces, in order; the vertices where its edge meets itself)."""
    edges = [e for f in faces for e in f.edges if sum(1 for g in e.link_faces if g in faces) == 1]
    link = {}
    for e in edges:
        a, b = e.verts
        link.setdefault(a, []).append(b)
        link.setdefault(b, []).append(a)
    pinches = [v for v, n in link.items() if len(n) != 2]
    if pinches:
        return [], pinches
    loops, seen = [], set()
    for start in link:
        if start in seen:
            continue
        ring, prev, cur = [start], None, start
        seen.add(start)
        while True:
            nxt = [v for v in link[cur] if v is not prev]
            prev, cur = cur, nxt[0]
            if cur is start:
                break
            ring.append(cur)
            seen.add(cur)
        loops.append(ring)
    return loops, []


def _settle_height(context, piece, ground, feet, reach, tile):
    """How far to lower a piece hovering above the ground so its lowest foot touches it: the least gap straight down
    from its feet (or, open nowhere, its lowest corners) to the ground, when every one of them has ground under it
    within `reach`. 0 when the piece already touches or reaches into the ground, or is out of reach."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    graph = context.evaluated_depsgraph_get()
    tree = BVHTree.FromObject(ground.evaluated_get(graph), graph)
    M = ground.matrix_world
    inverse = M.inverted()
    W = [piece.matrix_world @ v.co for v in piece.data.vertices]
    if not W:
        return 0.0
    low = min(w.z for w in W)
    points = [Vector((x, y, low)) for L in feet for x, y in L] or [w for w in W if w.z <= low + 0.02 * tile]
    gaps = []
    for p in points:
        # the ray runs a hair past `reach`, so ground exactly `reach` below is in reach: a hit at the ray's very
        # end counted or not by rounding, so a box a tile up (the default reach) was set on one ground and left
        # floating over another, there joined as a separate part
        start = inverse @ (p + Vector((0.0, 0.0, 0.02 * tile)))
        end = inverse @ (p - Vector((0.0, 0.0, reach + 0.01 * tile)))
        direction = end - start
        hit = tree.ray_cast(start, direction.normalized(), direction.length)[0]
        if hit is None or p.z - (M @ hit).z > reach + 1e-3 * tile:
            return 0.0                  # off the edge of the ground, or out of reach: leave it as drawn
        gaps.append(p.z - (M @ hit).z)
    gap = min(gaps)
    return gap if gap > 0.02 * tile else 0.0


def drawn_through_modifiers(ground, then):
    """Why faces put into `ground`'s mesh would not show as placed, or '': linked from another file, shared with
    another object (a linked duplicate), or drawn through a modifier. A live piece (a Live Tower, a Pedestal) gets its
    whole shape from its node modifier, which ignores the faces of its own mesh, so a piece joined into it vanishes; a
    deform would move what is joined. `then`: what to do after."""
    if ground.data is not None and not ground.data.is_editable:
        return (f"'{ground.name}' is linked from another file, so changes to it would not be saved. Make it local "
                f"(Object > Relations > Make Local), then {then} it")
    if ground.data is not None and ground.data.users > 1:
        return (f"'{ground.name}' shares its mesh with other objects; make it single-user "
                f"(Object > Relations > Make Single User > Object & Data), then {then} it")
    mod = next((m for m in ground.modifiers if m.show_viewport), None)
    if mod is None:
        return ''
    if mod.type == 'NODES':
        return (f"'{ground.name}' gets its shape from its {mod.name} modifier, which would not show faces put into "
                f"its mesh. Convert it first (Finish > Convert to Mesh Copies), then {then} the copy")
    return (f"'{ground.name}' is drawn through its {mod.name} modifier, which would move or change faces put into "
            f"its mesh. Apply or remove its modifiers first, then {then} it")


def _put_back(ground, kept, overrides=None):
    """Give the ground back the mesh it had before the join, preserving any per-object material overrides."""
    joined = ground.data
    name = joined.name
    if overrides is None:
        overrides = [(i, slot.material) for i, slot in enumerate(ground.material_slots) if slot.link == 'OBJECT']
    ground.data = kept
    for i, mat in overrides:
        if i < len(ground.material_slots):
            ground.material_slots[i].link = 'OBJECT'
            ground.material_slots[i].material = mat
    if joined.users == 0:
        bpy.data.meshes.remove(joined)
    kept.name = name


class PS1_OT_join_into_ground(bpy.types.Operator):
    """Join the selected mesh pieces into the active mesh (the ground) and weld them where they meet it. A piece
stands on its feet, the open edges round its base, so a closed piece needs its bottom faces deleted first. Feet on the
floor are cut into it (round feet get the floor re-cut round them), feet against a wall are seated on it, and
vertices touching its open edges weld. A join that would leave a Check Level Mesh fault leaves the ground as it was,
unless Join Anyway is on. Each piece is kept, hidden"""
    bl_idname = 'ps1.join_into_ground'
    bl_label = 'Join Into Ground'
    bl_options = {'REGISTER', 'UNDO'}

    drape: FloatProperty(name='Set Feet on Ground (tiles)', default=1.0, min=0.0, max=8.0, step=25,
                         description='Feet up to this far above an uneven floor are moved onto it, where that welds as '
                                     'cleanly as the piece as drawn. 0: the feet stay as drawn')
    round_feet: BoolProperty(name='Re-cut Floor Round Round Feet', default=True,
                             description='A piece whose feet are all round (a pillar, a tower, a rock\'s base ring) has '
                                         'the floor re-cut round each foot and stitched to it, as Sunken Pit cuts its '
                                         'pads. Off: the floor is cut along the feet as for any piece')
    join_anyway: BoolProperty(name='Join Anyway', default=False,
                              description='Join a piece even when the ground would then have a Check Level Mesh fault '
                                          'it did not have (Check Level Mesh shows it). Off: that piece is left out')

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode')
            return False
        ground = context.active_object
        if ground is None or ground.type != 'MESH':
            cls.poll_message_set('Make the ground (a mesh) the active object: select the pieces, then the ground last')
            return False
        if not any(o is not ground and o.type == 'MESH' for o in context.selected_objects):
            cls.poll_message_set('Select the pieces to join as well, then the ground last')
            return False
        why = drawn_through_modifiers(ground, 'join into')
        if why:
            cls.poll_message_set(why)
            return False
        return True

    def execute(self, context):
        ground = context.active_object
        why = drawn_through_modifiers(ground, 'join into')
        if why:
            self.report({'WARNING'}, why)
            return {'CANCELLED'}
        pieces = [o for o in context.selected_objects if o is not ground and o.type == 'MESH']
        joined, refused, notes = [], [], []
        for piece in pieces:
            status, message = join_piece(context, piece, ground, self.drape, self.round_feet, self.join_anyway)
            notes.append((status, message))
            if status == 'REFUSED':
                refused.append(piece)
            else:
                joined.append(piece)
                piece.hide_set(True)
                piece.select_set(False)
        for o in context.selected_objects:
            o.select_set(False)
        for o in refused:
            o.select_set(True)
        ground.select_set(True)
        context.view_layer.objects.active = ground
        for status, message in notes:
            self.report({'INFO'} if status == 'JOINED' else {'WARNING'}, message)
        if not joined:
            return {'CANCELLED'}
        if len(notes) > 1:
            self.report({'INFO'}, f"{len(joined)} of {len(notes)} pieces joined into {ground.name}"
                        + (f"; {len(refused)} left selected" if refused else "") + "; the pieces are kept, hidden")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Step from Outline: a closed curve drawn over a ground sinks or raises that shape by whole level steps
# ---------------------------------------------------------------------------

def _ground_tree(context, ground):
    """(BVH tree of the ground in world space, its face roles by tree index or None)."""
    from mathutils.bvhtree import BVHTree
    graph = context.evaluated_depsgraph_get()
    ev = ground.evaluated_get(graph)
    me = ev.to_mesh()
    try:
        M = ground.matrix_world
        verts = [M @ v.co for v in me.vertices]
        polys = [tuple(p.vertices) for p in me.polygons]
        attr = me.attributes.get('ps1_surface_role')
        roles = None
        if attr is not None and attr.domain == 'FACE':
            roles = [0] * len(polys)
            attr.data.foreach_get('value', roles)
        lengths = sorted((verts[a] - verts[b]).length for p in polys for a, b in zip(p, p[1:] + p[:1]))
        return BVHTree.FromPolygons(verts, polys), roles, verts, polys, lengths
    finally:
        ev.to_mesh_clear()


def step_mesh(context, ground, loop, mode, height, course, spacing, tile, way=None):
    """The mesh of one step (world space): for SINK a rim on the floor along `loop` (x, y), a wall down `height` and
    a floor across the bottom; for RAISE a wall up from the floor and a top. With `way` (a dict as step_from_outline
    makes it: kind RAMP or STAIRS, pos, where, width, length) a ramp or stairs cut through the wall as well. Returns (mesh, words): mesh None when the outline is not wholly over one level
    of the ground, or the way does not fit (words say why)."""
    from mathutils import Vector
    from . import contract
    from . import ground as G
    across = 0
    if way is not None:
        loop, across, why = _notch_way(loop, way, spacing, tile, G)
        if loop is None:
            return None, why
    tree, roles, verts, polys, lengths = _ground_tree(context, ground)
    top = max((v.z for v in verts), default=0.0) + 10 * tile
    zs, faces_hit = [], []
    for x, y in loop:
        hit, _n, index, _d = tree.ray_cast(Vector((x, y, top)), Vector((0.0, 0.0, -1.0)), top + 1000 * tile)
        if hit is None:
            return None, "it runs off the ground"
        zs.append(hit.z)
        faces_hit.append(index)
    level = sorted(zs)[len(zs) // 2]
    if max(abs(z - level) for z in zs) > 0.75 * tile:
        return None, "it crosses a step or a wall (draw each step's outline on one level)"
    x0, x1 = min(p[0] for p in loop), max(p[0] for p in loop)
    y0, y1 = min(p[1] for p in loop), max(p[1] for p in loop)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    hit, _n, index, _d = tree.ray_cast(Vector((cx, cy, top)), Vector((0.0, 0.0, -1.0)), top + 1000 * tile)
    floor_role = 'grass'
    if roles is not None and index is not None and 0 <= roles[index] < len(contract.ROLES):
        floor_role = contract.ROLES[roles[index]]
    if floor_role in ('rock', 'mouth', 'exterior', 'water'):
        floor_role = 'grass'
    sink = mode == 'SINK'
    flat = level - height if sink else level + height
    rows = max(1, int(round(height / max(course, 1e-6))))
    if way is not None:
        return _way_step_mesh(loop, zs, flat, height, rows, across, way, spacing, tile,
                              contract.ROLES.index(floor_role), G)
    bm = bmesh.new()
    role = bm.faces.layers.int.new('ps1_surface_role')
    uv = bm.loops.layers.uv.new('UVMap')
    n = len(loop)
    rings = []
    for k in range(rows + 1):
        t = k / rows
        rings.append([bm.verts.new((x, y, z + (flat - z) * t)) for (x, y), z in zip(loop, zs)])
    along = [0.0]
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        along.append(along[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    for k in range(rows):
        upper, lower = (rings[k], rings[k + 1]) if sink else (rings[k + 1], rings[k])
        for i in range(n):
            j = (i + 1) % n
            quad = ([upper[i], upper[j], lower[j], lower[i]] if sink else [lower[i], lower[j], upper[j], upper[i]])
            f = bm.faces.new(quad)
            f[role] = contract.ROLES.index('rock')
            us = {upper[i]: along[i], lower[i]: along[i], upper[j]: along[i + 1], lower[j]: along[i + 1]}
            for corner in f.loops:
                corner[uv].uv = (us[corner.vert] / tile, corner.vert.co.z / tile)
    edge = rings[-1]                                # the step's bottom (SINK) or top (RAISE), flat
    try:
        pts, faces, n_fixed = G.fill_domain(loop, [], spacing=spacing, ring=True, tile=tile)
    except G.GroundError as err:
        bm.free()
        return None, str(err)
    every = list(edge) + [bm.verts.new((x, y, flat)) for x, y in pts[n_fixed:]]
    for f in faces:
        face = bm.faces.new([every[i] for i in f])
        face[role] = contract.ROLES.index(floor_role)
        for corner in face.loops:
            corner[uv].uv = (corner.vert.co.x / tile, corner.vert.co.y / tile)
    bm.normal_update()
    mesh = bpy.data.meshes.new('Step')
    bm.to_mesh(mesh)
    bm.free()
    return mesh, ''


# ---- a way through the step's wall: a ramp or stairs -------------------------------------------------------------
WAY_WORDS = {'RAMP': 'the ramp', 'STAIRS': 'the stairs'}
WAY_RISE = 0.375        # tiles: the most each stair riser through a step rises (the rise most Spyro flights use)
WAY_TREAD = 0.5         # tiles: the depth of each tread (live_stairs.TREAD, paired with that rise)
RAMP_RUN = 3.0          # Ramp Length 0: this many tiles of ramp per tile of height (about 18 degrees), to half tiles
RAMP_STEEPEST = 1.0     # a ramp shorter than its height times this (steeper than 45 degrees) is refused
WAY_ANGLE = 20.0        # degrees: the floor beside the way must open at least this wide where the way leaves the wall


def ramp_length(height_tiles, length_tiles=0.0):
    """The ramp's run in tiles: as set, or with 0 RAMP_RUN tiles per tile of height, rounded up to half tiles."""
    if length_tiles > 0:
        return length_tiles
    return max(0.5, math.ceil(RAMP_RUN * height_tiles * 2 - 1e-9) / 2)


def stair_count(height, tile):
    """How many risers stairs down (or up) `height` (scene units) take: each at most WAY_RISE tiles."""
    return max(1, int(math.ceil(height / (WAY_RISE * tile) - 1e-6)))


def way_position(loop, markers, cursor):
    """Where the way through an outline goes: (x, y, words). The selected stair marker nearest the outline, else the
    3D cursor (each taken to its nearest point on the outline when the notch is cut)."""
    from . import ground as G
    best = None
    for m in markers:
        p = (m.matrix_world.translation.x, m.matrix_world.translation.y)
        d = min(G.dist_point_seg(p, a, b) for a, b in G.loop_segments(loop))
        if best is None or d < best[0]:
            best = (d, p, f"the stair marker '{m.name}'")
    if best is not None:
        return best[1][0], best[1][1], best[2]
    return float(cursor[0]), float(cursor[1]), "the 3D cursor"


def _notch_way(loop, way, row, tile, G):
    """Straighten the outline where the way goes through its wall (as Build Ground notches a terrace wall for a
    flight): (the loop, starting with a straight chord of `across` segments, across, '') or (None, 0, why)."""
    what = WAY_WORDS[way['kind']]
    width = way['width']
    across = max(1, int(round(width / row)))
    try:
        notched, _start, _d = G.insert_notch(loop, way['pos'], width, across)
    except G.GroundError:
        return None, 0, (f"the outline is too small for {what} {width / tile:g} tiles wide: draw it larger, or make "
                         "Width smaller")
    if len(notched) < across + 3 or G.self_crosses(notched) or G.signed_area(notched) <= 0:
        return None, 0, (f"{what} at {way['where']} would sit on a bend too tight for it: move it to a straighter "
                         "stretch of the outline, or make Width smaller")
    return notched, across, ''


def _zip_columns(a, b):
    """The faces between two upright columns of a wall, `a` and `b` their rows (ascending fractions of the way from
    the ground to the step's floor or top, see _way_step_mesh): a quad where both have the next row, a triangle where
    only one does, so a column with more rows (beside stairs) meets a plain one without a T-junction. Each face is
    [(0 for a or 1 for b, fraction)]."""
    out = []
    ia = ib = 0
    while ia < len(a) - 1 or ib < len(b) - 1:
        can_a, can_b = ia < len(a) - 1, ib < len(b) - 1
        if can_a and can_b and a[ia + 1] == b[ib + 1]:
            out.append([(0, a[ia]), (1, b[ib]), (1, b[ib + 1]), (0, a[ia + 1])])
            ia += 1
            ib += 1
        elif can_a and (not can_b or a[ia + 1] < b[ib + 1]):
            out.append([(0, a[ia]), (1, b[ib]), (0, a[ia + 1])])
            ia += 1
        else:
            out.append([(0, a[ia]), (1, b[ib]), (1, b[ib + 1])])
            ib += 1
    return out


def _way_step_mesh(loop, zs, flat, height, rows, across, way, row, tile, floor_role, G):
    """The step's mesh with a way through its wall, all one welded piece. `loop` starts with the straight chord where
    the way meets the wall (its first `across` + 1 points, see _notch_way); `zs` are the ground's heights along it.

    Every height is a fraction of the way from the ground at a point of the outline (0) to the step's own floor or top
    (1), so one plan serves a step down and a step up alike. The way is a strip square to the chord, running in from
    the wall across the step's floor (or top): a ramp from 0 at the chord to 1 at its far end, or stairs (a riser at
    the wall, then a tread and a riser for each further WAY_RISE, so no tread lies level with the ground the step
    replaces). Its sides are upright cheeks between the way and the
    floor (or top); the step's floor is filled round it, sharing the vertices along its far end and the cheeks' feet;
    the wall's columns beside it carry the stairs' rows too, joined to the plain wall by triangles."""
    from fractions import Fraction
    from . import contract
    n = len(loop)
    kind = way['kind']
    what = WAY_WORDS[kind]
    A, B = loop[0], loop[across]
    chord = math.hypot(B[0] - A[0], B[1] - A[1])
    ax, ay = (B[0] - A[0]) / chord, (B[1] - A[1]) / chord
    lx, ly = -ay, ax                                    # into the outline (left of a CCW loop)
    plain = sorted({Fraction(k, rows) for k in range(rows + 1)})
    if kind == 'RAMP':
        length = way['length']
        if length < RAMP_STEEPEST * height - 1e-6 * tile:
            return None, (f"{what} would be steeper than 45 degrees ({length / tile:g} tiles long for "
                          f"{height / tile:g} tiles of height): make Ramp Length at least "
                          f"{RAMP_STEEPEST * height / tile:g} tiles, or 0 for a gentle ramp")
        # stations across the ramp from the wall (0) to its far end (last), each with the fraction it arrives at
        # from the wall's side and leaves at toward the far end (the same on a ramp; a riser between on stairs)
        last = max(1, int(round(length / row)))
        dist = [length * s / last for s in range(last + 1)]
        arrive = [Fraction(s, last) for s in range(last + 1)]
        leave = list(arrive)
        side = plain
        surface = floor_role
    else:
        count = stair_count(height, tile)
        last = count - 1
        length = last * WAY_TREAD * tile
        dist = [k * WAY_TREAD * tile for k in range(count)]
        arrive = [Fraction(k, count) for k in range(count)]
        leave = [Fraction(k + 1, count) for k in range(count)]
        side = sorted(set(plain) | {Fraction(k, count) for k in range(count + 1)})
        surface = contract.ROLES.index('paving')
    rock, paving = contract.ROLES.index('rock'), contract.ROLES.index('paving')

    def way_xy(s, c):
        p = loop[c]
        return (p[0] + lx * dist[s], p[1] + ly * dist[s])

    def key(s, c, t):
        return ('L', c, t) if s == 0 else ('W', s, c, t)

    def xy_of(k):
        return loop[k[1]] if k[0] == 'L' else way_xy(k[1], k[2])

    # ---- does it fit: inside the outline, clear of the step's own wall, and the floor beside it not a sliver
    where = way['where']
    mover = 'the marker' if where.startswith('the stair marker') else 'the 3D cursor'
    shorter = ' or shorter' if kind == 'RAMP' else ''
    fix = (f"move {mover} to a roomier, straighter stretch of the outline, draw the outline larger, or make "
           f"{what} narrower{shorter}")
    size = f"{way['width'] / tile:g} tiles wide, {length / tile:g} long"
    margin = 0.25 * max(row, tile)
    rest = list(loop[across:]) + [loop[0]]              # the outline from B round to A, without the chord
    far = list(zip(rest[1:-2], rest[2:-1]))              # its stretches not touching the way's corners
    inner = [way_xy(s, c) for s in range(1, last + 1) for c in range(across + 1)]
    if not all(G.point_in_poly(p, loop) for p in inner):
        return None, f"{what} ({size}) at {where} runs out through the far side of the step. To fix: {fix}"
    if last:                                            # (one riser alone is the wall's own line)
        near = min((G.dist_point_seg(p, a, b) for p in inner for a, b in far), default=margin)
        sides = [(A, way_xy(last, 0)), (way_xy(last, 0), way_xy(last, across)), (way_xy(last, across), B)]
        for k, p in enumerate(rest[1:-1]):
            # the outline's points next to the way's corners are judged by the angle there, below
            near = min([near] + [G.dist_point_seg(p, a, b) for m, (a, b) in enumerate(sides)
                                 if not (k == 0 and m == 2) and not (k == len(rest) - 3 and m == 0)])
        if near < margin:
            return None, (f"{what} ({size}) at {where} would come within {near / tile:.2g} tiles of the step's own "
                          f"wall. To fix: {fix}")

        def opening(prev, at, nxt):
            e1 = (at[0] - prev[0], at[1] - prev[1])
            e2 = (nxt[0] - at[0], nxt[1] - at[1])
            turn = math.atan2(e1[0] * e2[1] - e1[1] * e2[0], e1[0] * e2[0] + e1[1] * e2[1])
            return math.degrees(math.pi - turn)
        if min(opening(loop[-1], A, way_xy(1, 0)), opening(way_xy(1, across), B, loop[across + 1])) < WAY_ANGLE:
            return None, (f"{what} at {where} leaves the wall where the outline bends sharply, so the floor beside "
                          f"it would be a sliver. To fix: {fix}")
    # the step's floor (or top): the outline's foot round from B to A, then in along the way's side, across its far
    # end and back out along its other side
    floor_keys = ([('L', i, Fraction(1)) for i in range(across + 1, n)] + [('L', 0, Fraction(1))]
                  + [key(s, 0, Fraction(1)) for s in range(1, last + 1)]
                  + [key(last, c, Fraction(1)) for c in range(1, across)]
                  + [key(s, across, Fraction(1)) for s in range(last, 0, -1)] + [('L', across, Fraction(1))])
    floor_xy = [xy_of(k) for k in floor_keys]
    if G.self_crosses(floor_xy) or G.signed_area(floor_xy) <= 0:
        return None, f"{what} ({size}) at {where} does not fit inside the step. To fix: {fix}"
    try:
        pts, fill, n_fixed = G.fill_domain(floor_xy, [], spacing=row, ring=True, tile=tile)
    except G.GroundError as err:
        return None, str(err)

    # ---- the faces: (corner keys, role, u per corner for an upright face or None for one mapped from above)
    faces = []
    along = [0.0]
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        along.append(along[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    for i in range(across, n):                          # the wall, but for the chord where the way goes through
        j = (i + 1) % n
        for corners in _zip_columns(side if i in (0, across) else plain, side if j in (0, across) else plain):
            faces.append(([('L', i if w == 0 else j, t) for w, t in corners], rock,
                          [along[i] if w == 0 else along[i + 1] for w, _t in corners]))
    for s in range(last):                               # the ramp, or the treads
        for c in range(across):
            faces.append(([key(s, c, leave[s]), key(s, c + 1, leave[s]), key(s + 1, c + 1, arrive[s + 1]),
                           key(s + 1, c, arrive[s + 1])], surface, None))
    step_w = chord / across
    for s in range(last + 1):                           # the risers
        if arrive[s] == leave[s]:
            continue
        levels = [t for t in side if arrive[s] <= t <= leave[s]]
        for c in range(across):
            for t0, t1 in zip(levels, levels[1:]):
                faces.append(([key(s, c, t0), key(s, c + 1, t0), key(s, c + 1, t1), key(s, c, t1)], paving,
                              [c * step_w, (c + 1) * step_w, (c + 1) * step_w, c * step_w]))

    def column(s):
        return sorted({arrive[s], leave[s]} | {t for t in side if t > arrive[s]})
    for c in (0, across):                               # the cheeks either side
        for s in range(last):
            a = [t for t in column(s) if t >= leave[s]]
            for corners in _zip_columns(a, column(s + 1)):
                faces.append(([key(s + w, c, t) for w, t in corners], rock, [dist[s + w] for w, _t in corners]))

    bm = bmesh.new()
    role = bm.faces.layers.int.new('ps1_surface_role')
    uv = bm.loops.layers.uv.new('UVMap')
    made = {}

    def vert(k):
        v = made.get(k)
        if v is None:
            x, y = xy_of(k)
            base = zs[k[1]] if k[0] == 'L' else zs[k[2]]
            v = made[k] = bm.verts.new((x, y, base + (flat - base) * float(k[-1])))
        return v

    def add(vs, r, us):
        f = bm.faces.new(vs)
        f[role] = r
        for corner, u in zip(f.loops, us or [None] * len(vs)):
            co = corner.vert.co
            corner[uv].uv = (co.x / tile, co.y / tile) if u is None else (u / tile, co.z / tile)
        return f
    try:
        for keys, r, us in faces:
            add([vert(k) for k in keys], r, us)
        every = [vert(k) for k in floor_keys] + [bm.verts.new((x, y, flat)) for x, y in pts[n_fixed:]]
        floor_faces = [add([every[i] for i in f], floor_role, None) for f in fill]
    except ValueError:                                  # two faces on the same corners: the way is too cramped there
        bm.free()
        return None, f"{what} ({size}) at {where} is too cramped to build there. To fix: {fix}"
    # one facing all through, the floor (or top) facing up
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.normal_update()
    if sum(f.normal.z * f.calc_area() for f in floor_faces) < 0:
        bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        bm.normal_update()
    mesh = bpy.data.meshes.new('Step')
    bm.to_mesh(mesh)
    bm.free()
    return mesh, ''


def step_from_outline(context, curve, ground, mode='SINK', height=0.5, course=1.0, spacing=0.0, join_anyway=False,
                      way='NONE', way_width=2.0, ramp_run=0.0, markers=(), cursor=(0.0, 0.0)):
    """Sink (or raise) the shape of each closed spline of `curve` into `ground` by `height` tiles. With `way` RAMP or
    STAIRS, a way `way_width` tiles wide goes through each step's wall (ramp_run tiles long, 0: ramp_length's), at the
    stair marker of `markers` nearest the outline, else at the outline's nearest point to `cursor` (x, y). Returns
    (status, message) as join_piece does."""
    from mathutils import Matrix
    from . import ground as G
    from .ground_ops import curve_loops_world
    api = core()
    tile = float(ground.get('ps1_piece_tile', api.tile_size(context)))
    loops = curve_loops_world(curve)
    if not loops:
        return 'REFUSED', f"'{curve.name}' has no closed spline: close it (Alt+C) to step its shape"
    done, notes = 0, []
    for xy, _z, _spread in sorted(loops, key=lambda item: -abs(G.signed_area(item[0]))):
        if spacing > 0:
            row = spacing * tile
        else:
            # the ground's own spacing near the outline
            _tree, _roles, verts, polys, lengths = _ground_tree(context, ground)
            row = min(max(lengths[len(lengths) // 2] if lengths else tile, 0.25 * tile), 2.0 * tile)
        loop = G.make_ccw(G.resample_closed(xy, row))
        through = None
        if way in WAY_WORDS:
            x, y, where = way_position(loop, markers, cursor)
            through = dict(kind=way, pos=(x, y), where=where, width=way_width * tile,
                           length=ramp_length(height, ramp_run) * tile)
        mesh, why = step_mesh(context, ground, loop, mode, height * tile, course * tile, row, tile, through)
        if mesh is None:
            notes.append(f"'{curve.name}' was not stepped: {why}")
            continue
        st = context.scene.ps1_settings
        tint = ground.get('ps1_spline_colour_attr', st.colour_attr)
        if tint:
            api.write_vertex_colours(mesh, [(1.0, 1.0, 1.0)] * len(mesh.vertices), tint, False,
                                     ground.get('ps1_spline_encoding', st.encoding))
        attr = mesh.attributes.new(PIECE_ATTR, 'INT', 'FACE')
        attr.data.foreach_set('value', [1] * len(mesh.polygons))
        try:
            score, method, _welded, added = join_mesh(context, mesh, Matrix.Identity(4), curve.name, ground, tile,
                                                      ('REFILL', 'CUT'), drape=0.0, join_anyway=join_anyway,
                                                      lowest=mode == 'RAISE')
        finally:
            bpy.data.meshes.remove(mesh)
        if method is None:
            off = added.endswith(OFF_EDGE)
            added = added[:-len(OFF_EDGE)] if off else added
            notes.append(f"'{curve.name}' was not stepped: it would leave {added} in {ground.name}"
                         + (". It comes too near a wall, a step or the edge of the ground: draw it further in"
                            if off else ". Draw it on open floor, or turn on Join Anyway"))
            continue
        done += 1
        if score:
            notes.append(f"'{curve.name}' stepped with {added}: Check Level Mesh shows them")
    if not done:
        return 'REFUSED', '; '.join(notes)
    if any(o for o in notes):
        return 'FAULTS', '; '.join(notes)
    verb = 'sunk' if mode == 'SINK' else 'raised'
    with_way = ''
    if way == 'RAMP':
        with_way = f", with a ramp {way_width:g} tiles wide and {ramp_length(height, ramp_run):g} long through its wall"
    elif way == 'STAIRS':
        count = stair_count(height * tile, tile)
        with_way = (f", with stairs {way_width:g} tiles wide through its wall ({count} "
                    f"{'riser' if count == 1 else 'risers'} of {height / count:.3g} tiles)")
    return 'JOINED', (f"'{curve.name}' {verb} {height:g} {'tile' if height == 1 else 'tiles'} into {ground.name}"
                      + (f" ({done} outlines)" if done > 1 else "") + with_way)


class PS1_OT_step_from_outline(bpy.types.Operator):
    """Sink or raise the shape of each selected closed curve, drawn over the active ground mesh, by whole level
steps: a wall round the outline and a floor across it, the floor round it filled afresh to meet the wall, all in
one mesh with no T-junctions. Way Through cuts a ramp or stairs through the wall, at a selected stair marker or the
3D cursor. Draw another outline inside a step and run it again to go down (or up) another. Works on a hand-edited
ground as well as a built one. Each curve is kept, hidden"""
    bl_idname = 'ps1.step_from_outline'
    bl_label = 'Step from Outline'
    bl_options = {'REGISTER', 'UNDO'}

    mode: bpy.props.EnumProperty(name='Mode', items=[
        ('SINK', 'Step Down', 'Sink the shape: a wall down from the floor round it, and a lower floor'),
        ('RAISE', 'Step Up', 'Raise the shape: a wall up from the floor round it, and a top')], default='SINK')
    height: FloatProperty(name='Height (tiles)', default=0.5, min=0.05, max=100.0, step=25,
                          description='How far down (or up) the step goes')
    snap: BoolProperty(name='Whole Level Steps', default=True,
                       description="Round the height to the game's level step (Spyro 1: 0.5 tile)")
    course: FloatProperty(name='Wall Course (tiles)', default=1.0, min=0.125, max=20.0, step=25,
                          description='Rows of the wall aim for this height: the nearest whole number of rows')
    spacing: FloatProperty(name='Spacing (tiles)', default=0.0, min=0.0, max=8.0, step=25,
                           description="Face size of the step's floor (and its wall's columns). 0: the ground's own")
    join_anyway: BoolProperty(name='Join Anyway', default=False,
                              description='Make the step even when the ground would then have a Check Level Mesh '
                                          'fault it did not have. Off: that outline is left as it is')
    way: bpy.props.EnumProperty(name='Way Through', items=[
        ('NONE', 'None', 'Just the wall all round: nothing leads from one floor to the other'),
        ('RAMP', 'Ramp', 'A ramp cut through the wall, from the floor round the step to its own floor (or top), '
                         'with an upright cheek wall either side'),
        ('STAIRS', 'Stairs', f'Stairs cut through the wall: risers of at most {WAY_RISE:g} tile and treads '
                             f'{WAY_TREAD:g} tile deep, with an upright cheek wall either side')],
        default='NONE',
        description='A way through the step\'s wall at the selected stair marker nearest the outline, or else at the '
                    'outline\'s nearest point to the 3D cursor. It runs in from the wall across the step\'s floor '
                    '(or top); a way that does not fit is refused and the ground left as it was')
    way_width: FloatProperty(name='Width (tiles)', default=2.0, min=0.5, max=20.0, step=25,
                             description='How wide the ramp or stairs are, along the wall')
    ramp_run: FloatProperty(name='Ramp Length (tiles)', default=0.0, min=0.0, max=40.0, step=50,
                            description=f'How far the ramp runs in from the wall. 0: {RAMP_RUN:g} tiles for each '
                                        'tile of height (a gentle slope), to the half tile. A ramp steeper than 45 '
                                        'degrees is refused')

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        for name in ('mode', 'height', 'snap', 'course', 'spacing'):
            layout.prop(self, name)
        layout.prop(self, 'way')
        if self.way != 'NONE':
            col = layout.column(align=True)
            col.prop(self, 'way_width')
            if self.way == 'RAMP':
                col.prop(self, 'ramp_run')
        layout.prop(self, 'join_anyway')

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode')
            return False
        ground = context.active_object
        if ground is None or ground.type != 'MESH':
            cls.poll_message_set('Make the ground (a mesh) the active object: select the outlines, then the ground '
                                 'last')
            return False
        if not any(o.type == 'CURVE' for o in context.selected_objects):
            cls.poll_message_set('Select closed curves drawn over the ground as well, then the ground last')
            return False
        why = drawn_through_modifiers(ground, 'step')
        if why:
            cls.poll_message_set(why)
            return False
        return True

    def execute(self, context):
        ground = context.active_object
        why = drawn_through_modifiers(ground, 'step')
        if why:
            self.report({'WARNING'}, why)
            return {'CANCELLED'}
        height = self.height
        if self.snap:
            height = max(0.5, round(height / 0.5) * 0.5)
        curves = [o for o in context.selected_objects if o.type == 'CURVE']
        from .ground_ops import is_marker
        markers = [o for o in context.selected_objects if is_marker(o)]
        cursor = context.scene.cursor.location
        stepped = []
        for curve in curves:
            status, message = step_from_outline(context, curve, ground, self.mode, height, self.course,
                                                self.spacing, self.join_anyway, self.way, self.way_width,
                                                self.ramp_run, markers, (cursor.x, cursor.y))
            self.report({'INFO'} if status == 'JOINED' else {'WARNING'}, message)
            if status != 'REFUSED':
                stepped.append(curve)
                curve.hide_set(True)
                curve.select_set(False)
        context.view_layer.objects.active = ground
        ground.select_set(True)
        if not stepped:
            return {'CANCELLED'}
        try:
            from . import contract
            if ground.get('ps1_surface_roles'):
                contract.set_roles(context, ground, None)       # the step's wall takes the rock role's material
        except Exception:                                       # role materials are a convenience
            pass
        return {'FINISHED'}


CLASSES = (PS1_OT_join_into_ground, PS1_OT_step_from_outline)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
