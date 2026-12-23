# SPDX-License-Identifier: GPL-3.0-or-later
"""Opening helpers for the live caves: find the opening a selection makes (a hole's edge loop, the vertices round
it, or wall faces whose outline becomes it), pick whole wall or ground faces round the 3D cursor when nothing is
selected, and the cave cross-section (flat floor, steep sides, vaulted roof). Live Cave from Opening, Live Tunnel
between Openings and Live Drop Cave use them. The mesh Cave from Opening that grew a chamber here is retired:
Live Cave from Opening replaced it.
"""
import math

import bmesh
import bpy
from mathutils import Vector

from . import edit_common as E
from . import edit_faces as EF

UP = E.UP


def _surface(front):
    """What a selection facing `front` is, in the user's words: ground, wall or ceiling (messages only)."""
    z = front.normalized().z if front.length > 1e-9 else 0.0
    return 'ground' if z > 0.5 else 'ceiling' if z < -0.5 else 'wall'


def find_opening(bm, M, t, where='wall', check_facing=None):
    """(loop verts, front) for the selection. front points out of the wall, toward the player.
    Selected faces are removed first (their outline is the opening). `where` ('wall' or 'ground') is the surface
    the calling tool opens; it only words the refusals (selected faces are named by the way they face).
    check_facing(front), when given, refuses selected faces facing the wrong way for the tool before the shape of
    the patch is checked, so the user hears first that they picked the wrong surface."""
    m3 = E.normal_matrix(M)
    faces = E.selected_faces(bm)
    if faces:
        front = Vector()
        for f in faces:
            front += (m3 @ f.normal) * f.calc_area()
        what = _surface(front)
        if check_facing is not None and front.length > 1e-9:
            check_facing(front.normalized())
        loops = E.region_boundary_loops(faces)
        if not loops:
            raise E.Refuse(f'The selected faces close up all round (like a whole box), so they have no outline to '
                           f'become an opening. Select one patch of {what} faces')
        if len(loops) != 1:
            raise E.Refuse(f'Select one patch of {what} faces without holes (its outline becomes the opening). This '
                           f'selection has {len(loops)} outlines: it is in separate patches, or has unselected faces '
                           'inside it')
        # A wall standing on nothing (a room kept apart from the ground outside, as Spyro's interiors are) may be
        # opened at its foot: the open foot is the floor line, and the cave's floor carries in from it. An open top
        # or side has no wall round it to open into.
        foot, top, other = E.open_outline(faces, M, t)
        if what != 'wall' or where != 'wall':
            other |= foot | top
            foot = set()
        elif top:
            other |= top
        if other:
            extend = ('Extrude Edges by Tiles, Out, on the open edge' if what == 'ground' else
                      'Extrude Edges by Tiles on the open edge')
            where_open = ('' if what != 'wall' else
                          ' at its top' if not (other - top) else ' at its side')
            raise E.Refuse(f"The selected faces reach the open edge of the mesh{where_open}, so the opening would not "
                           f"have {what} all round it. Select faces at least one face in from the edge, or extend "
                           f"the {what} past it first ({extend}). A wall's open foot is fine: the floor carries in "
                           f"from it")
        outline = set(loops[0][1])
        inner_verts = {v for f in faces for v in f.verts}
        inner_edges = {e for f in faces for e in f.edges} - outline
        bmesh.ops.delete(bm, geom=faces, context='FACES_ONLY')
        E.remove_loose(bm, inner_edges, inner_verts)
        loop = EF.walk_loop([e for e in outline if e.is_valid])
    else:
        edges = [e for e in bm.edges if e.select and not e.hide]
        if not edges:
            got = ('Only single vertices are selected, which do not make an opening.'
                   if any(v.select and not v.hide for v in bm.verts) else 'Nothing is selected.')
            raise E.Refuse(f"{got} Select the {where} "
                           f"faces to open (Face Select, 3), or the edge loop round a hole in the {where} (Edge "
                           "Select, 2; Alt+click the hole's edge)")
        loop = EF.walk_loop(edges)
        if loop is None:
            raise E.Refuse(f"The selected edges are not one closed loop (they branch, stop short, or make more than "
                           f"one loop). Select only the loop round the hole (Edge Select, 2; Alt+click the hole's "
                           f"edge), or the {where} faces to open")
        n = len(loop)
        ring_edges = [E.edge_between(loop[i], loop[(i + 1) % n]) for i in range(n)]
        if any(e is None or len(e.link_faces) != 1 for e in ring_edges):
            raise E.Refuse('Those edges have faces on both sides, so there is no hole there yet. Select the faces '
                           'inside the loop instead and they will be opened')
        front = Vector()
        for e in ring_edges:
            f = e.link_faces[0]
            front += (m3 @ f.normal) * f.calc_area()
    if loop is None or len(loop) < 3:
        raise E.Refuse('The outline of the selected faces touches itself at a corner (two faces meeting only at a '
                       'point), so it is not one clean loop. Select or deselect a face there so the patch joins '
                       'edge to edge')
    if front.length < 1e-9:
        raise E.Refuse(f'The faces at the opening point opposite ways, so there is no one side to open toward. '
                       f'Select an opening in one {where}, with all its faces on the same side')
    return loop, front.normalized()


def nothing_selected(bm):
    return not any(v.select and not v.hide for v in bm.verts)


def _cursor_seed(bm, M, cursor, t, reach=1.5):
    """(nearest face, its world normal, its world centre) to the 3D cursor, refusing when the cursor is more than
    `reach` tiles from the mesh."""
    from mathutils.bvhtree import BVHTree
    bm.verts.index_update()
    bm.faces.index_update()
    faces = [f for f in bm.faces if not f.hide]
    if not faces:
        raise E.Refuse('This mesh has no visible faces to open (Alt+H reveals hidden ones)')
    tree = BVHTree.FromPolygons([M @ v.co for v in bm.verts], [[v.index for v in f.verts] for f in faces])
    hit = tree.find_nearest(cursor)
    if hit[0] is None or hit[3] > reach * t:
        away = '' if hit[0] is None else f' ({hit[3] / t:.1f} tiles away)'
        raise E.Refuse(f'Nothing selected, and the 3D cursor is not on this mesh{away}. Put the cursor where the '
                       'opening goes (Shift+right-click on the surface), or select the faces to open')
    face = faces[hit[2]]
    m3 = E.normal_matrix(M)
    return face, (m3 @ face.normal).normalized(), M @ face.calc_center_median()


def _patch(seed, keep):
    """The faces edge-connected to seed through faces for which keep(face) holds (seed included if it holds)."""
    if not keep(seed):
        return set()
    out, stack = {seed}, [seed]
    while stack:
        f = stack.pop()
        for e in f.edges:
            for g in e.link_faces:
                if g not in out and not g.hide and keep(g):
                    out.add(g)
                    stack.append(g)
    return out


def select_wall_at_cursor(bm, M, cursor, t, width, height):
    """With nothing selected: select the wall faces round the 3D cursor for a cave mouth, width x height tiles (whole
    faces whose middles lie inside), standing on the floor edge below the cursor when there is one. When no whole face
    fits, the one wall face under the cursor is opened instead. Returns (the number of faces selected, None, or the
    (width, height) in world units of that one face when it stood in for a smaller opening)."""
    from mathutils.bvhtree import BVHTree
    seed, n, _c = _cursor_seed(bm, M, cursor, t)
    if n.z < -0.5:
        raise E.Refuse('The 3D cursor is on a ceiling or an underside, not a wall. Live Cave from Opening grows a cave '
                       'behind a wall; put the cursor on one (Shift+right-click on it), or select the faces to open')
    if n.z > 0.5:
        raise E.Refuse('The 3D cursor is on ground, not a wall. Live Cave from Opening grows a cave behind a wall; '
                       'Live Drop Cave makes a hole down into the ground')
    m3 = E.normal_matrix(M)
    flat_n = Vector((n.x, n.y, 0.0)).normalized()
    right = flat_n.cross(UP).normalized()
    cos30 = math.cos(math.radians(30.0))
    plane = cursor.dot(n)

    def facing(f):
        fn = (m3 @ f.normal).normalized()
        return fn.dot(n) > cos30 and abs((M @ f.calc_center_median()).dot(n) - plane) < t
    wall = _patch(seed, facing)
    # the floor below the cursor: the highest up-facing face under a point just in front of the wall
    bm.verts.index_update()
    bm.faces.ensure_lookup_table()
    tree = BVHTree.FromPolygons([M @ v.co for v in bm.verts], [[v.index for v in f.verts] for f in bm.faces])
    bottom = cursor.z - height * t * 0.5
    zs = [(M @ v.co).z for f in wall for v in f.verts]
    probe = cursor + n * (0.25 * t)
    hit = tree.ray_cast(probe, Vector((0.0, 0.0, -1.0)), 2.0 * height * t)
    if hit[0] is not None and (m3 @ bm.faces[hit[2]].normal).normalized().z > 0.7:
        bottom = hit[0].z
    elif zs and cursor.z - min(zs) < height * t:
        bottom = min(zs)
    eps = 1e-3 * t

    def inside(f):
        c = M @ f.calc_center_median()
        x = (c - cursor).dot(right)
        return abs(x) < width * t * 0.5 - eps and bottom + eps < c.z < bottom + height * t - eps
    chosen = {f for f in wall if inside(f)}
    bigger = None
    if not chosen:
        # no whole wall face fits the opening asked for (the wall's faces are bigger than it): open the one wall
        # face under the cursor instead, and say so (it refused). Bigger than asked, but where the cursor is
        if not facing(seed):
            raise E.Refuse(f'No whole wall faces fit a {width:g} x {height:g} tile opening at the 3D cursor. Make the '
                           'Opening bigger, move the cursor, or select the faces to open')
        chosen = {seed}
        xs = [(M @ v.co - cursor).dot(right) for v in seed.verts]
        zs = [(M @ v.co).z for v in seed.verts]
        bigger = (max(xs) - min(xs), max(zs) - min(zs))
    else:
        # one patch: the one nearest the cursor
        best = min(chosen, key=lambda f: ((M @ f.calc_center_median()) - cursor).length)
        chosen = _patch(best, lambda f: f in chosen)
    for f in bm.faces:
        f.select_set(False)
    for f in chosen:
        f.select_set(True)
    return len(chosen), bigger


def select_ground_at_cursor(bm, M, cursor, t, size):
    """With nothing selected: select the ground faces round the 3D cursor for a hole, a size x size tile square
    (whole faces whose middles lie inside), centred on the nearest face's middle for an odd size and on its nearest
    corner for an even one, so whole tiles are taken. Returns the number of faces selected."""
    seed, n, c = _cursor_seed(bm, M, cursor, t)
    if n.z < 0.7:
        what = ('a ceiling or an underside' if n.z < -0.5 else 'a wall' if abs(n.z) <= 0.5 else
                'a slope too steep to open as ground')
        raise E.Refuse(f'The 3D cursor is on {what}, not level ground. Live Drop Cave makes a hole in the ground; '
                       'Live Cave from Opening grows a cave behind a wall')
    m3 = E.normal_matrix(M)
    size = max(1, int(size))
    if size % 2:
        centre = c
    else:
        centre = min((M @ v.co for v in seed.verts), key=lambda p: (p - cursor).length)
    half = size * t * 0.5 - 1e-3 * t

    def keep(f):
        p = M @ f.calc_center_median()
        return ((m3 @ f.normal).normalized().z > 0.7 and abs(p.x - centre.x) < half and abs(p.y - centre.y) < half
                and abs(p.z - centre.z) < t)
    chosen = _patch(seed, keep)
    if not chosen:
        # the face under the cursor sits outside the square (an even size centred on a corner): start from a face in it
        for v in seed.verts:
            for f in v.link_faces:
                if keep(f):
                    chosen = _patch(f, keep)
                    break
            if chosen:
                break
    if not chosen:
        raise E.Refuse('No whole ground faces round the 3D cursor; move it, or select the faces to open')
    for f in bm.faces:
        f.select_set(False)
    for f in chosen:
        f.select_set(True)
    return len(chosen)


# ---------------------------------------------------------------------------
# Cross-sections
# ---------------------------------------------------------------------------

FLAT_GAIN = 5.0      # Flat Ceiling 1 multiplies the superellipse exponent by 1 + FLAT_GAIN


def cave_profile(w, h, round_top, floor_pts=4, arch_pts=24, flat=0.0, lean=0.0):
    """A cave cross-section, counter-clockwise from the middle of the floor: a flat floor w wide, then steep
    sides that curve into a vaulted roof h high. round_top 0..1: 0 squarer (a hall), 1 a round vault. flat 0..1 squares
    the corners on top of that (1: upright walls and a flat ceiling); lean 0..0.5 tips the walls in, the roof that share
    narrower than the floor (a trapezoid). The live Cave and Tunnel groups draw the same section (live_cave.py)."""
    p = (2.0 + (1.0 - round_top) * 3.0) * (1.0 + FLAT_GAIN * flat)     # superellipse exponent
    pts = [Vector((-w / 2 + w * k / floor_pts, 0.0)) for k in range(floor_pts)]
    for k in range(arch_pts + 1):
        a = math.pi * k / arch_pts
        c, s = math.cos(a), math.sin(a)
        y = h * abs(s) ** (2 / p)
        x = w / 2 * math.copysign(abs(c) ** (2 / p), c) * (1.0 - lean * y / h)
        pts.append(Vector((x, y)))
    # floor_pts ran left->right from (-w/2, 0); the arch runs right->left over the top
    pts = pts[floor_pts // 2:floor_pts] + pts[floor_pts:-1] + pts[:floor_pts // 2]
    return pts


def _start_param(pts, q):
    """Where (0..1 of the way round) a closed polyline passes nearest to point q."""
    P = [Vector((p[0], p[1])) for p in pts]
    n = len(P)
    cum = [0.0]
    for i in range(n):
        cum.append(cum[-1] + (P[(i + 1) % n] - P[i]).length)
    best = None
    for i in range(n):
        a, b = P[i], P[(i + 1) % n]
        ab = b - a
        L2 = ab.length_squared
        f = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, (q - a).dot(ab) / L2))
        d = (a + ab * f - q).length
        if best is None or d < best[0]:
            best = (d, cum[i] + f * (cum[i + 1] - cum[i]))
    return best[1] / (cum[-1] or 1.0)


CLASSES = ()


register, unregister = bpy.utils.register_classes_factory(CLASSES)
