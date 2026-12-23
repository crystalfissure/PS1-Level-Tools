"""Smart Build: one Edit Mode command that reads the selection and offers only the PS1 builders
that fit it.

Smart Build never builds anything itself. It looks at what is selected (faces, edge chains, loops or
vertices; which way the faces point; how far apart and how high two runs are) and then runs one of the
existing builders, exactly as if you had clicked it in Edit Mode Workshop. So every builder keeps its own
settings, F9 adjusts the last build as usual, and Undo removes it in one step.

When one builder clearly fits it runs straight away. When several fit, a short menu lists only those,
best first, with a line saying what Smart Build saw. Nothing is changed while the selection is read.
The selection mode controls what is read. With several modes enabled, selected faces take priority,
then edges, then vertices.

The Smart Build pie (Shift+Q in mesh Edit Mode) puts the same choices round the mouse: the best match at
the top, the next ones at the sides and corners, and what Smart Build saw at the bottom. The selection is read
once, when the key is pressed, not on every redraw of the pie. The key is in the add-on's preferences.
"""
from collections import namedtuple
import math

import bmesh
import bpy
from mathutils import Vector

from . import edit_common as E
from .geometry import signed_area as _signed_area

Option = namedtuple('Option', 'idname label props why')

DEFAULT_TILE = 2.048
FLOOR_Z = 0.35          # world normal z: at least this faces up (floors and walkable slopes)
WALL_Z = 0.35           # below this (in size) the faces stand upright
MIXED = ' together'     # ends what Smart Build saw for faces of more than one kind ('4 floor faces and 8 wall faces')
MIX_FLOOR_Z = 0.5       # a mix needs faces clearly of two kinds: floors at least this far up, walls within MIX_WALL_Z
MIX_WALL_Z = 0.2        # of upright, undersides at least MIX_FLOOR_Z down (one slope steepening past 0.35 is no mix)


def _opt(idname, label, why, **props):
    return Option(idname, label, props, why)


def _tile(context, ob):
    try:
        return E.tile_of(context, ob)
    except E.Refuse:
        # An unusable stored tile size: suggest in the scene's Level Units, never a fixed 2.048 (wrong in RAW).
        try:
            return E.core().tile_size(context)
        except Exception:
            return DEFAULT_TILE


def _tiles(value, t):
    n = value / t
    return f"{n:.1f}".rstrip('0').rstrip('.') + (' tile' if abs(n - 1) < 0.05 else ' tiles')


# ---------------------------------------------------------------------------
# Faces


def _plan_aspect(points):
    """Long side / short side of the selection seen from above (along its main direction)."""
    if len(points) < 3:
        return 1.0
    cx = sum(p.x for p in points) / len(points)
    cy = sum(p.y for p in points) / len(points)
    sxx = sum((p.x - cx) ** 2 for p in points)
    syy = sum((p.y - cy) ** 2 for p in points)
    sxy = sum((p.x - cx) * (p.y - cy) for p in points)
    angle = 0.5 * math.atan2(2 * sxy, sxx - syy)
    u = Vector((math.cos(angle), math.sin(angle)))
    v = Vector((-u.y, u.x))
    a = [p.to_2d().dot(u) for p in points]
    b = [p.to_2d().dot(v) for p in points]
    long_side, short_side = max(a) - min(a), max(b) - min(b)
    return long_side / max(short_side, 1e-6)


def _on_wall_tops(faces, M):
    """True when most of the selection's outline has a wall going down outside it (a tower's or a wall's top),
    so a roof belongs there; ground at the same height round it says otherwise (a roof builds no eave there)."""
    nm = E.normal_matrix(M)
    inside = set(faces)
    down = edges = 0
    for f in faces:
        for e in f.edges:
            out = [g for g in e.link_faces if g not in inside]
            if len(e.link_faces) - len(out) != 1:
                continue
            edges += 1
            z = max((M @ v.co).z for v in e.verts)
            if any(abs((nm @ g.normal).normalized().z) < 0.3 and (M @ g.calc_center_median()).z < z for g in out):
                down += 1
    return edges > 0 and down * 2 > edges


def face_options(faces, M, t=DEFAULT_TILE):
    nm = E.normal_matrix(M)
    total, area = Vector(), 0.0
    floors = walls = 0
    clear = set()
    for f in faces:
        a = max(f.calc_area(), 1e-9)
        normal = (nm @ f.normal).normalized()
        total += normal * a
        area += a
        floors += normal.z >= FLOOR_Z
        walls += abs(normal.z) < WALL_Z
        if normal.z >= MIX_FLOOR_Z:
            clear.add('floor')
        elif abs(normal.z) < MIX_WALL_Z:
            clear.add('wall')
        elif normal.z <= -MIX_FLOOR_Z:
            clear.add('down')
    nz = (total / area).z if total.length > 1e-9 else 0.0
    ngons = sum(len(f.verts) > 4 for f in faces)
    patches = E.face_component_count(faces)
    n = len(faces)
    what = E.plural(n, 'face')
    opts = []
    if ngons:
        opts.append(_opt('ps1.quad_fill', 'Quad Fill', f"{E.plural(ngons, 'n-gon')} selected: fill with quads first"))
    downs = n - floors - walls
    if len(clear) > 1:
        # Floor faces with the cliff below them (say) are not a sloping floor: their facings averaged read as one, and
        # its builder refused them. No builder takes a mix (Workshop: mixed selections have no builder)
        kinds = [E.plural(floors, 'floor face')] * bool(floors) + [E.plural(walls, 'wall face')] * bool(walls) + \
                [E.plural(downs, 'face') + ' facing down'] * bool(downs)
        return ', '.join(kinds[:-1]) + ' and ' + kinds[-1] + MIXED, opts
    from .upper_levels import fits_selection
    if nz >= FLOOR_Z:
        kind = 'floor' if nz >= 0.7 else 'sloping floor'
        points = [M @ v.co for f in faces for v in f.verts]
        strip = patches == 1 and _plan_aspect(points) >= 3.0
        summary = f"{what} of {kind}" + (f" in {patches} patches" if patches > 1 else '') + \
                  (', long and narrow' if strip else '')
        if patches > 1:
            opts.append(_opt('ps1.fill_gaps_rock', 'Fill Gaps between Floors',
                             'Several separate floor patches: fill the space between them'))
        if patches == 2:
            opts.append(_opt('ps1.live_tunnel_between_floors', 'Live Tunnel between Floors',
                             'Two floor patches: a live tunnel from the side of one facing the other to the other'))
        # a paved path sunk by a kerb: Sink Pool with the Paving surface, 1/8 tile
        path = _opt('ps1.raise_terrace', 'Paved Path (kerbed)', 'Floor faces: make them a Paving path sunk by a '
                    'kerb (Sink Pool, Surface Paving)', mode='SINK', height=0.125, snap=False, surface='PAVING')
        if strip:
            opts.append(path._replace(why='A long, narrow strip of ground: make it a path sunk by a kerb (Sink Pool, '
                                          'Surface Paving)'))
        # Roof / Hill / Peak (Add Roof and Grow Hill / Peak in earlier builds): a roof on top of walls, a hill on the ground
        # each with the old tool's own height, its slope and surface from the Shape, so one shape's settings are not
        # carried into the other
        roof = _opt('ps1.roof_hill', 'Add Roof', 'Faces on top of walls: a roof on them (Roof / Hill / Peak)',
                    shape='CONE', height=2.5, profile='AUTO', surface='AUTO')
        if _on_wall_tops(faces, M):
            summary += ', on top of walls'
            opts.append(roof)
        if patches == 1 and fits_selection(faces, M, t):
            opts.append(_opt('ps1.upper_room', 'Upper Levels from Floor',
                             'Build a gallery or tower inside this floor, keeping any adjoining step faces'))
        opts += [_opt('ps1.raise_terrace', 'Raise Terrace', 'Floor faces: lift them by whole level steps', mode='RAISE'),
                 _opt('ps1.raise_terrace', 'Sink Pool', 'Floor faces: drop them into a pool', mode='SINK'),
                 _opt('ps1.grow_tower', 'Grow Tower / Pedestal', 'Floor faces: build upward from them'),
                 _opt('ps1.roof_hill', 'Grow Hill / Peak', 'Floor faces: a hill rises out of them (Roof / Hill / Peak)',
                      shape='HILL', height=2.0, profile='AUTO', surface='AUTO')]
        if roof not in opts:
            opts.append(roof)
        if not strip:
            opts.append(path)
        opts.append(_opt('ps1.vertex_heights', 'Slope in a Direction',
                         'Floor faces: tilt them into a slope that climbs toward a direction', mode='SLOPE'))
        if patches == 1:
            opts.append(_opt('ps1.live_room_add', 'Cave Chamber (Live Room)',
                             'One floor patch: a live cave fitted on it, rock walls and a vault (edges marked with '
                             'Mark Cave Entrance are its mouths); Bake and Join welds it on', preset='CAVE_CHAMBER'))
            opts.append(_opt('ps1.live_drop_cave', 'Live Drop Cave', 'One floor patch: open it into a hole that drops '
                                                                     'down a shaft into a cave below'))
        opts.append(_opt('ps1.mountains_around', 'Mountains around Selection',
                         'Floor faces: a live mountain range rising from their outer edge'))
        return summary, opts
    if abs(nz) < WALL_Z:
        summary = f"{what} of upright wall"
        if _is_chamfer(faces, M, t):
            summary = f"{what} of a chamfered wall corner"
            opts += [_opt('ps1.chamfer_width', 'Change Chamfer Width', 'A chamfered corner: make it wider or narrower',
                          mode='WIDTH'),
                     _opt('ps1.chamfer_width', 'Unchamfer', 'A chamfered corner: back to a sharp corner',
                          mode='SHARP')]
        opts += [_opt('ps1.cut_opening', 'Cut Doorway', 'Wall faces: the selection becomes an opening', shape='DOOR'),
                 _opt('ps1.cut_opening', 'Cut Arch', 'Wall faces: a round-topped opening inside them', shape='ARCH'),
                 _opt('ps1.cut_opening', 'Cut Cave Mouth', 'Wall faces: a rough cave mouth inside them', shape='CAVE'),
                 _opt('ps1.live_cave_from_opening', 'Live Cave from Opening', 'Wall faces: open them and start a live cave guide behind')]
        if patches == 1 and fits_selection(faces, M, t, wall=True):
            opts.append(_opt('ps1.wall_balcony', 'Balcony from Wall Faces', 'One horizontal wall row becomes a joined walk'))
        if patches == 2:
            opts.append(_opt('ps1.live_tunnel_between', 'Live Tunnel between Openings',
                             'Two patches of wall faces: open both and join them with a live tunnel'))
        return summary, opts
    if nz <= -0.7:
        if patches == 1 and fits_selection(faces, M, t):
            opts.append(_opt('ps1.upper_room', 'Upper Levels from Floor',
                             'Face a simple inside-out floor or open box inward before building the walk'))
        return f"{what} facing down (a ceiling or underside)", opts
    return f"{what} facing steeply down", opts


def _world_area(face, M):
    pts = [M @ v.co for v in face.verts]
    return sum(((b - pts[0]).cross(c - pts[0]) for b, c in zip(pts[1:], pts[2:])), Vector()).length / 2


def topology_options(bm, faces, M, t=DEFAULT_TILE):
    """Tidying offered after the builders: Triangles to Quads when more than 40% of the faces are triangles,
    Tidy Quads for a flat patch of one surface whose quads are smaller than a tile."""
    tris = sum(len(f.verts) == 3 for f in faces)
    if faces and tris > 0.4 * len(faces):
        return [_opt('ps1.triangles_to_quads', 'Triangles to Quads',
                     f"{E.plural(tris, 'triangle')} selected: pair them back into quads")]
    if len(faces) < 2 or any(len(f.verts) != 4 for f in faces):
        return []
    layer = bm.faces.layers.int.get('ps1_surface_role')
    one_look = len({(f[layer] if layer is not None else 0, f.material_index) for f in faces}) == 1
    nm = E.normal_matrix(M)
    n0 = (nm @ faces[0].normal).normalized()
    flat = all((nm @ f.normal).normalized().dot(n0) > math.cos(math.radians(1.0)) for f in faces)
    small = sum(_world_area(f, M) for f in faces) / len(faces) < 0.99 * t * t
    if one_look and flat and small:
        return [_opt('ps1.tidy_quads', 'Tidy Quads', 'A flat patch of one surface in small quads: merge them into '
                                                     'bigger ones (whole tiles at most)')]
    return []


def _is_chamfer(faces, M, t):
    from .edit_looptools_ps1 import chamfer_rows
    try:
        return bool(chamfer_rows(None, faces, M, t))
    except E.Refuse:
        return False


# ---------------------------------------------------------------------------
# Edges


def _chain_edges(verts, cyclic):
    n = len(verts)
    pairs = [(verts[i], verts[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
    return [e for e in (E.edge_between(a, b) for a, b in pairs) if e is not None]


def _kind(edges):
    counts = {len(e.link_faces) for e in edges}
    if counts == {0}:
        return 'loose'
    if counts <= {1}:
        return 'open'
    if counts == {2}:
        return 'inner'
    return 'mixed'


def _vertical(points):
    """Every segment of the chain runs straight up or down (a wall corner stack)."""
    segs = [b - a for a, b in zip(points, points[1:])]
    return bool(segs) and all(abs(s.z) > 1e-6 and s.to_2d().length <= 0.1 * abs(s.z) for s in segs)


def _wall_corner(edges, M):
    """Match the actual chamfer builder's vertical, manifold, right-angle walls."""
    nm = E.normal_matrix(M)
    for e in edges:
        delta = M @ e.verts[1].co - M @ e.verts[0].co
        if delta.length < 1e-8 or delta.to_2d().length > abs(delta.z) * 0.01:
            return False
        if len(e.link_faces) != 2 or any(f.hide or len(f.verts) != 4 for f in e.link_faces):
            return False
        normals = [(nm @ f.normal).normalized() for f in e.link_faces]
        if any(abs(n.z) > 0.05 for n in normals) or abs(normals[0].dot(normals[1])) > 0.17:
            return False
    return bool(edges)


def _beside(edges, M, points):
    """Which way the faces next to an open chain go: 'floor' (they lie flat), 'below' (an upright wall
    under the chain: the chain is its top) or 'above' (an upright wall over it: the chain is its foot)."""
    nm = E.normal_matrix(M)
    mid_z = sum(p.z for p in points) / len(points)
    up = below = above = 0
    for e in edges:
        for f in e.link_faces:
            n = (nm @ f.normal).normalized()
            if abs(n.z) >= 0.5:
                up += 1
            elif (M @ f.calc_center_median()).z < mid_z:
                below += 1
            else:
                above += 1
    best = max(up, below, above)
    if best == 0:
        return 'floor'
    return 'floor' if best == up else ('below' if best == below else 'above')


def _ledge(edges, M, points):
    """An inner run along the top of a drop: every edge borders one floor face and one upright face below the run
    (a ledge over a cliff, the top of a terrace), the place the original levels stand a battlement or fence."""
    nm = E.normal_matrix(M)
    mid_z = sum(p.z for p in points) / len(points)
    for e in edges:
        if len(e.link_faces) != 2:
            return False
        normals = [(nm @ f.normal).normalized() for f in e.link_faces]
        floors = [f for f, n in zip(e.link_faces, normals) if n.z >= 0.5]
        walls = [f for f, n in zip(e.link_faces, normals) if abs(n.z) < 0.5 and (M @ f.calc_center_median()).z < mid_z]
        if len(floors) != 1 or len(walls) != 1:
            return False
    return bool(edges)


def _drop_below_ledge(bm, M, edges, t):
    """How far (world units) a ledge run stands above what is below it: the ground straight down just in front of
    its middle edge, or else the foot of the wall under it. None when neither is found."""
    from mathutils.bvhtree import BVHTree
    nm = E.normal_matrix(M)
    e = edges[len(edges) // 2]
    floor = next((f for f in e.link_faces if (nm @ f.normal).normalized().z >= 0.5), None)
    a, b = M @ e.verts[0].co, M @ e.verts[1].co
    along = E.flat(b - a)
    if floor is None or along.length < 1e-9:
        return None
    mid = (a + b) / 2
    out = Vector((-along.y, along.x, 0.0)).normalized()
    if out.dot(E.flat(mid - M @ floor.calc_center_median())) < 0:
        out = -out
    Mi = M.inverted_safe()
    hit, _normal, _index, _dist = BVHTree.FromBMesh(bm).ray_cast(
        Mi @ (mid + out * (0.05 * t) - Vector((0.0, 0.0, 0.02 * t))), (Mi.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized())
    if hit is not None:
        drop = mid.z - (M @ hit).z
    else:
        # nothing below: the stairs go down as far as the wall under the run (its upright faces, joined to it)
        walls = {f for x in edges for f in x.link_faces if abs((nm @ f.normal).normalized().z) < 0.5}
        todo, seen = list(walls), set(walls)
        while todo and len(seen) < 2000:
            f = todo.pop()
            for x in f.edges:
                for g in x.link_faces:
                    if g not in seen and abs((nm @ g.normal).normalized().z) < 0.5:
                        seen.add(g)
                        todo.append(g)
        drop = mid.z - min(((M @ v.co).z for f in seen for v in f.verts), default=mid.z)
    return drop if drop > 0.25 * t else None


def _stairs_down(bm, M, edges, t, why):
    """Stairs (a live Stair Flight) leading down off a ledge run to what is below it, at the measured flights'
    slope (a 0.375 rise to a 0.5 tread); None when nothing is below."""
    drop = _drop_below_ledge(bm, M, edges, t)
    if drop is None:
        return None
    climb = round(drop / t, 3)
    return _opt('ps1.stairs_from_edges', 'Stairs', why, style='FLIGHT', rise=-climb, flip=False,
                length=max(1.0, round(climb / 0.75 * 2) / 2))


def _upright_loop(points):
    zs = [p.z for p in points]
    xs = [p.x for p in points]
    ys = [p.y for p in points]
    return (max(zs) - min(zs)) > 0.5 * max(max(xs) - min(xs), max(ys) - min(ys))


def _one_open(verts, edges, points, M, t, bm=None):
    kind = _kind(edges)
    length = sum((b - a).length for a, b in zip(points, points[1:]))
    what = f"one edge run, {_tiles(length, t)} long"
    bend = [_opt('ps1.edge_arc_bend', 'Bend Edge Arc', 'An edge run: bend it into an arc')] if len(verts) >= 3 else []
    even = [_opt('ps1.edge_space_even', 'Space Edges Evenly', 'An edge run: even out its vertices')] \
        if len(verts) >= 3 else []
    if _vertical(points):
        if kind == 'inner' and _wall_corner(edges, M):
            return f"{what}, upright (a wall corner)", [
                _opt('ps1.chamfer_corner', 'Chamfer Wall Corner', 'An upright run between two walls: a corner')] + even
        return f"{what}, upright", even
    if kind == 'loose':
        return f"{what}, loose edges", [
            _opt('ps1.path_from_edges', 'Path from Edge Chain', 'Loose edges: a path along them as its centre line'),
            _opt('ps1.vertex_drop_surface', 'Drop to Surface', 'Loose edges: settle them onto the ground below'),
            _opt('ps1.wall_from_edges', 'Wall from Edges', 'Loose edges: a wall standing on them', direction='UP')] + \
            bend + even
    if kind == 'open':
        side = _beside(edges, M, points)
        up = _opt('ps1.wall_from_edges', 'Wall Up from Edges', 'Open edges: a wall or cliff rising from them',
                  direction='UP')
        down = _opt('ps1.wall_from_edges', 'Wall Down from Edges', 'Open edges: a cliff dropping from them',
                    direction='DOWN')
        if side == 'below':
            return f"{what} along the top of a wall", [
                _opt('ps1.rim_cap', 'Rim Cap', 'The top edge of a wall: a paved ring along it'),
                _opt('ps1.battlement_from_edges', 'Battlement from Edges',
                     'The top edge of a wall: merlons and crenels along it'),
                _opt('ps1.battlement_from_edges', 'Plain Parapet', 'The top edge of a wall: a low flat-topped wall '
                     'along it (Battlement from Edges, Merlons off)', style='PLAIN'),
                _opt('ps1.wall_from_edges', 'Wall Up from Edges', 'The top edge of a wall: carry the wall on up',
                     direction='UP'),
                _opt('ps1.mountain_face', 'Mountain Face from Edges', 'Open edges: tiers of rock rising from them'),
                _opt('ps1.add_area_from_edge', 'Add Area off Edge', 'The top edge of a wall with nothing behind it: '
                     'the ground on top of the cliff', height_steps=0)] \
                + bend + even
        if side == 'above':
            return f"{what} along the foot of a wall", [
                _opt('ps1.wall_from_edges', 'Wall Down from Edges', 'The foot of a wall with nothing below: carry '
                     'it on down', direction='DOWN'),
                _opt('ps1.add_area_from_edge', 'Add Area off Edge', 'The foot of a wall with nothing in front: the '
                     'ground at its foot', height_steps=0)] + bend + even
        return f"{what} on the open edge of the ground", [
            up, down,
            *([_opt('ps1.wall_bays', 'Wall Bays from Edges', 'Repeat posts, panels and doorways along the floor')]
              if max(p.z for p in points) - min(p.z for p in points) <= t * .0001 else []),
            _opt('ps1.extrude_edges_tiles', 'Extrude Edges by Tiles', 'Open edges: more ground, whole tiles out'),
            _opt('ps1.fence_from_edges', 'Fence from Edges', 'Open edges: a fence of posts and rails along them'),
            _opt('ps1.battlement_from_edges', 'Battlement from Edges', 'Open edges: a castle wall along them'),
            _opt('ps1.mountain_face', 'Mountain Face from Edges', 'Open edges: tiers of rock rising from them'),
            _opt('ps1.edges_to_spline', 'Live Mountain on the Edges', 'Open edges: a live mountain traced on them '
                 '(Selected Edges to Spline), to shape in the sidebar; Bake and Join welds its foot on', kind='MOUNTAIN'),
            _opt('ps1.path_from_edges', 'Path from Edge Chain', 'Open edges: a path built outward from them'),
            _opt('ps1.add_area_from_edge', 'Add Area off Edge',
                 'Open edges of a floor: a new area out from them, raised or lowered by a wall, bank or steps')] + \
            bend + even
    if kind == 'inner' and _ledge(edges, M, points):
        stairs = _stairs_down(bm, M, edges, t, 'A ledge: a stair flight down to what is below it') \
            if bm is not None else None
        return f"{what} along the top of a drop (a ledge)", [
            _opt('ps1.battlement_from_edges', 'Battlement from Edges', 'A ledge: a castle wall along its top, '
                 'flush with the drop'),
            _opt('ps1.fence_from_edges', 'Fence from Edges', 'A ledge: a fence of posts and rails along its top'),
            _opt('ps1.live_from_edges', 'Cliff Walk from Edges', 'A ledge: a walk along the drop below it',
                 kind='CLIFF_WALK')] + ([stairs] if stairs else []) + [
            _opt('ps1.wall_from_edges', 'Wall Up from Edges', 'A ledge: a wall standing on its edge',
                 direction='UP')] + bend + even
    return f"{what} across the ground", [
        _opt('ps1.wall_from_edges', 'Wall from Edges', 'Edges across the ground: a wall standing on them',
             direction='UP')] + bend + even


def _one_loop(verts, edges, points, M, t):
    kind = _kind(edges)
    what = f"one closed loop of {E.plural(len(verts), 'vertex', 'vertices')}"
    poly = [_opt('ps1.loop_circle_polygon', 'Regular Polygon Loop', 'A closed loop: make it an even polygon')]
    path = [_opt('ps1.path_from_edges', 'Path from Edge Chain', 'A path following the selected loop')]
    if kind == 'loose':
        return f"{what}, loose edges", [
            _opt('ps1.quad_fill', 'Quad Fill', 'A loose loop: fill it with quads'),
            _opt('ps1.wall_from_edges', 'Wall from Edges', 'A loose loop: walls standing on it', direction='UP')] + poly + (
                [] if _upright_loop(points) else path)
    if kind == 'open':
        if _upright_loop(points):
            return f"{what}, an opening in a wall", [
                _opt('ps1.live_cave_from_opening', 'Live Cave from Opening', 'A hole in a wall: a live cave guide behind it'),
                _opt('ps1.quad_fill', 'Quad Fill', 'A hole in a wall: close it with quads')]
        if _beside(edges, M, points) != 'floor':
            path = []
        # selected_chains puts the faces on the left: anticlockwise from above means the faces are inside
        # the loop (it is the outer edge of a piece), clockwise means they are outside (it is a hole)
        if _signed_area(points) > 0:
            return f"{what} round the outer edge of the piece", [
                _opt('ps1.wall_from_edges', 'Wall Down from Edges', 'The outer edge of a piece: a cliff all round',
                     direction='DOWN'),
                _opt('ps1.wall_from_edges', 'Wall Up from Edges', 'The outer edge of a piece: a wall all round',
                     direction='UP'),
                *([_opt('ps1.wall_bays', 'Wall Bays from Edges', 'Wrap a level deck in posts and framed openings')]
                  if path and max(p.z for p in points) - min(p.z for p in points) <= t * .0001 else []),
                _opt('ps1.mountain_face', 'Mountain Face from Edges', 'The outer edge: tiers of rock round it'),
                _opt('ps1.edges_to_spline', 'Live Mountain round the Edge', 'The outer edge: a live mountain traced '
                     'round it (Selected Edges to Spline), to shape in the sidebar; Bake and Join welds its foot on',
                     kind='MOUNTAIN'),
                _opt('ps1.rim_cap', 'Rim Cap', 'The outer edge: a paved ring round it'),
                _opt('ps1.battlement_from_edges', 'Plain Parapet', 'The outer edge: a low flat-topped wall round it '
                     '(Battlement from Edges, Merlons off)', style='PLAIN')] + path
        return f"{what} round a hole in the ground", [
            _opt('ps1.quad_fill', 'Quad Fill', 'A hole: fill it with quads'),
            _opt('ps1.live_drop_cave', 'Live Drop Cave', 'A hole: a live shaft down from it into a cave below'),
            _opt('ps1.wall_from_edges', 'Wall Down from Edges', 'A hole: a shaft or pit down from it',
                 direction='DOWN')] + poly + path
    return f"{what} on the ground", [
        _opt('ps1.wall_from_edges', 'Wall from Edges', 'A loop across the ground: walls standing on it',
             direction='UP')] + poly


def _two_runs(chains, M, t):
    (A, _, _), (B, _, _) = chains
    WA, WB = [M @ v.co for v in A], [M @ v.co for v in B]
    if (WA[0] - WB[0]).length + (WA[-1] - WB[-1]).length > (WA[0] - WB[-1]).length + (WA[-1] - WB[0]).length:
        WB.reverse()
        B = list(reversed(B))
    za, zb = sum(p.z for p in WA) / len(WA), sum(p.z for p in WB) / len(WB)
    drop = abs(za - zb)
    gap = ((WA[0] - WB[0]).to_2d().length + (WA[-1] - WB[-1]).to_2d().length) / 2
    kinds = {_kind(_chain_edges(v, c)) for v, c, _ in chains}
    from .edit_stitch import SEAM_SAME, _seam_keys
    if kinds == {'open'} and gap <= t * SEAM_SAME:
        try:
            coincident = _seam_keys(A, B, M, t)
        except E.Refuse as exc:
            return str(exc), []
        if coincident:
            return 'two matching landing borders', [
                _opt('ps1.stitch_edges', 'Stitch Edges', 'Share one border and keep both sets of cuts',
                     rows=0, flip=False)]
    loftable = kinds <= {'open', 'loose'}
    what = f"two edge runs {_tiles(gap, t)} apart"
    loft = [_opt('ps1.loft_loops', 'Loft / Bridge Profiles', 'Two profiles: loft a surface between them'),
            _opt('ps1.stitch_edges', 'Stitch Edges', 'Two runs: one strip of faces, any shapes and counts')] \
        if loftable else []
    if all(_vertical([M @ v.co for v in c[0]]) for c in chains):
        if all(_wall_corner(_chain_edges(v, c), M) for v, c, _ in chains):
            return "two upright edge runs", [
                _opt('ps1.chamfer_corner', 'Chamfer Wall Corners', 'Upright runs between walls: chamfer both corners')]
        return "two upright edge runs", loft
    if gap < 0.25 * t:
        return "two edge runs stacked one above the other", loft
    if drop < 0.25 * t:
        return f"{what}, level", [
            _opt('ps1.bridge_between_edges', 'Bridge between Edges', 'Two runs at the same height: a deck across'),
            _opt('ps1.ramp_between_edges', 'Ramp between Edges', 'Two runs: a surface between them')] + loft
    steep = drop / gap > 0.6
    # One Stairs entry, in the style the drop suggests: block steps up a steep drop, broad landings up a gentle one
    steps = (_opt('ps1.stairs_from_edges', 'Stairs', 'A steep drop between two runs: block steps between them',
                  style='BLOCK') if steep else
             _opt('ps1.stairs_from_edges', 'Stairs', 'A gentle drop between two runs: a stepped walk of broad landings',
                  style='LANDINGS'))
    ramp = _opt('ps1.ramp_between_edges', 'Ramp between Edges', 'A gentle drop between two runs: a slope')
    return f"{what}, {_tiles(drop, t)} drop", ([steps, ramp] if steep else [ramp, steps]) + [
        _opt('ps1.bridge_between_edges', 'Bridge between Edges', 'Two runs: a sloping deck across the gap')] + loft


def edge_options(bm, M, t):
    try:
        chains = [c for c in E.selected_chains(bm, M) if len(c[0]) >= 2]
    except ValueError as exc:
        return str(exc), []
    if not chains:
        return 'no edge runs selected', []
    if len(chains) == 1:
        verts, cyclic, _side = chains[0]
        edges = _chain_edges(verts, cyclic)
        points = [M @ v.co for v in verts]
        return _one_loop(verts, edges, points, M, t) if cyclic else _one_open(verts, edges, points, M, t, bm)
    loops = [c for c in chains if c[1]]
    kinds = {_kind(_chain_edges(v, c)) for v, c, _ in chains}
    loftable = kinds <= {'open', 'loose'}
    loft = _opt('ps1.loft_loops', 'Loft / Bridge Profiles', 'Several profiles: loft a surface through them')
    if len(chains) == 2 and not loops:
        return _two_runs(chains, M, t)
    if len(chains) == 2 and len(loops) == 2:
        opts = []
        if kinds <= {'open'}:
            opts.append(_opt('ps1.live_tunnel_between', 'Live Tunnel between Openings', 'Two openings: a live tunnel joining them'))
        if loftable:
            opts.append(loft)
            opts.append(_opt('ps1.stitch_edges', 'Stitch Edges', 'Two loops: one ring of faces, any counts'))
        return 'two closed loops', opts
    if loops and len(loops) != len(chains):
        return f"{len(chains)} edge runs, some closed and some open", [
            _opt('ps1.wall_from_edges', 'Wall from Edges', 'Several runs: a wall on each', direction='UP')]
    if loops:
        opts = [loft] if loftable else []
        opts.append(_opt('ps1.loop_circle_polygon', 'Regular Polygon Loops', 'Closed loops: make each an even polygon'))
        if kinds <= {'open', 'loose'}:
            opts.append(_opt('ps1.quad_fill', 'Quad Fill', 'Closed loops: fill each with quads'))
        return f"{len(chains)} closed loops", opts
    opts = [loft] if loftable else []
    opts += [_opt('ps1.wall_from_edges', 'Wall from Edges', 'Several runs: a wall on each', direction='UP'),
             _opt('ps1.edge_space_even', 'Space Edges Evenly', 'Several runs: even out their vertices')]
    return f"{len(chains)} edge runs", opts


# ---------------------------------------------------------------------------
# Vertices and the whole selection


def vertex_options(verts):
    if len(verts) == 1:
        return 'one vertex', [
            _opt('ps1.vertex_snap_lattice', 'Snap to Lattice', 'One vertex: put it on the tile lattice'),
            _opt('ps1.vertex_heights', 'Snap Height to Steps', 'One vertex: round its height to a level step',
                 mode='STEPS'),
            _opt('ps1.vertex_drop_surface', 'Drop to Surface', 'One vertex: settle it onto the surface below')]
    return f"{len(verts)} vertices", [
        _opt('ps1.vertex_heights', 'Level Heights', 'Selected vertices: give them one height', mode='LEVEL'),
        _opt('ps1.vertex_heights', 'Ramp between Ends', 'Selected vertices: an even slope end to end', mode='RAMP'),
        _opt('ps1.vertex_heights', 'Slope in a Direction', 'Selected vertices: tilt them into a slope that climbs '
                                                          'toward a direction', mode='SLOPE'),
        _opt('ps1.vertex_heights', 'Snap Heights to Steps', 'Selected vertices: whole level steps', mode='STEPS'),
        _opt('ps1.vertex_drop_surface', 'Drop to Surface', 'Selected vertices: settle them onto the surface below'),
        _opt('ps1.vertex_snap_lattice', 'Snap to Lattice', 'Selected vertices: put them on the tile lattice')]


# a mesh last built on by the retired Steps from Edge carries on with Stairs (Block Steps), its button since #97
CARRY_ON = {'extrude_edges_tiles': 'Extrude Edges by Tiles', 'add_area_from_edge': 'Add Area off Edge',
            'stairs_from_edges': 'Stairs', 'wall_from_edges': 'Wall from Edges'}
CARRY_ON_ALIASES = {'steps_from_edge': 'stairs_from_edges'}
CARRY_ON_PROPS = {'stairs_from_edges': {'style': 'BLOCK'}}     # only Block Steps leaves a far edge in the mesh


def _carry_on_first(ob, bm, opts):
    """The far edge a builder just left is selected: offer that builder first, with its last settings."""
    last = E.carry_on(ob, bm)
    last = CARRY_ON_ALIASES.get(last, last)
    if last not in CARRY_ON:
        return opts
    idname = 'ps1.' + last
    carry = _opt(idname, CARRY_ON[last], 'The far edge it left: carry on with the same builder and settings',
                 **CARRY_ON_PROPS.get(last, {}))
    return [carry] + [o for o in opts if o.idname != idname]


def analyse(context):
    """(what Smart Build sees, [Option, best first]) for the mesh in Edit Mode. Reads only."""
    if not E.edit_poll(context):
        return 'Smart Build works on one mesh in Edit Mode', []
    ob = context.edit_object or context.active_object
    bm = bmesh.from_edit_mesh(ob.data)
    M = ob.matrix_world
    t = _tile(context, ob)
    vertex_mode, edge_mode, face_mode = context.tool_settings.mesh_select_mode
    faces = [f for f in bm.faces if f.select and not f.hide] if face_mode else []
    if faces:
        summary, opts = face_options(faces, M, t)
        return summary, opts + topology_options(bm, faces, M, t)
    if edge_mode and any(e.select and not e.hide for e in bm.edges):
        summary, opts = edge_options(bm, M, t)
        return summary, _carry_on_first(ob, bm, opts)
    verts = [v for v in bm.verts if v.select and not v.hide] if vertex_mode else []
    if verts:
        return vertex_options(verts)
    return 'nothing selected', []


UNDERSTANDS = ('Smart Build reads faces (Face Select, 3), one or two edge runs or closed loops such as an open edge or '
               "a hole's outline (Edge Select, 2), or vertices (Vertex Select, 1); Edit Mode Workshop lists every "
               'builder')
NOTHING_FITS = 'Smart Build found no builder for {}. ' + UNDERSTANDS


def nothing_fits(summary):
    """The warning when no builder fits: what Smart Build saw, and the selections it does read."""
    if summary == 'nothing selected':
        return 'Nothing is selected. ' + UNDERSTANDS
    if summary.endswith('(Edge Select, 2)'):              # the edges could not be read (a branching edge run)
        return f"Smart Build can't read that selection: {summary}"
    if summary.endswith(MIXED):
        return (f"Smart Build found no builder for {summary}. Select one kind at a time, the floor faces or the wall "
                "faces: each has its own builders")
    return NOTHING_FITS.format(summary)


def run_option(op, option):
    """Run one builder as if its own button were clicked, so F9 and Undo apply to that builder."""
    module, name = option.idname.split('.')
    fn = getattr(getattr(bpy.ops, module), name)
    try:
        result = fn('INVOKE_DEFAULT', True, **option.props)   # undo=True: its own undo step, and F9 adjusts it
    except RuntimeError as exc:
        op.report({'WARNING'}, f"{option.label}: {str(exc).replace('Error: ', '').strip()}")
        return {'CANCELLED'}
    return {'FINISHED'} if 'FINISHED' in result else {'CANCELLED'}


def draw_options(layout, summary, options):
    for i, option in enumerate(options):
        button = layout.operator(option.idname, text=option.label, icon='SOLO_ON' if i == 0 else 'NONE')
        for key, value in option.props.items():
            setattr(button, key, value)
    layout.separator()
    layout.label(text=options[0].why, icon='INFO')


class PS1_OT_smart_build(bpy.types.Operator):
    """Read the selection and run the PS1 builder that fits it: wall, stairs, ramp, bridge, terrace,
opening, fill, tunnel and more. When several fit, choose from a short list. The builder's own
settings, F9 and Undo work as usual. Uses the current selection mode;
mixed modes prefer faces, then edges, then vertices"""
    bl_idname = 'ps1.smart_build'
    bl_label = 'Smart Build'

    first: bpy.props.BoolProperty(name='Run Best Match', default=False, options={'SKIP_SAVE'},
                                  description='Run the best match straight away instead of listing the choices')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def _pick(self, context):
        summary, options = analyse(context)
        if not options:
            self.report({'WARNING'}, nothing_fits(summary))
        return summary, options

    def _run_best(self, summary, options):
        """Run the best match; say what Smart Build chose once it has built, never after the builder's refusal."""
        result = run_option(self, options[0])
        if result == {'FINISHED'}:
            self.report({'INFO'}, f"Smart Build: {summary} -> {options[0].label}")
        return result

    def invoke(self, context, event):
        summary, options = self._pick(context)
        if not options:
            return {'CANCELLED'}
        if len(options) == 1 or self.first:
            return self._run_best(summary, options)

        def draw(menu, _context):
            draw_options(menu.layout, summary, options)
        context.window_manager.popup_menu(draw, title='Smart Build: ' + summary[:1].upper() + summary[1:],
                                          icon='SHADERFX')
        return {'FINISHED'}

    def execute(self, context):
        summary, options = self._pick(context)
        if not options:
            return {'CANCELLED'}
        return self._run_best(summary, options)


# ---------------------------------------------------------------------------
# The pie: the same choices on one key


PIE_ORDER = ('W', 'E', 'S', 'N', 'NW', 'NE', 'SW', 'SE')     # the order Blender fills a pie's eight slots
PIE_PLACES = ('N', 'W', 'E', 'NW', 'NE', 'SW', 'SE')         # where the choices go, best first; S keeps the summary
PIE_KEY = {'type': 'Q', 'value': 'PRESS', 'shift': True}     # unused in mesh Edit Mode in Blender 5.2
_pie = {'summary': '', 'options': []}                        # read when the key is pressed, drawn from here


def pie_slots(options):
    """({slot: Option}, how many did not fit): the best match at the top, the next round it."""
    return dict(zip(PIE_PLACES, options)), max(len(options) - len(PIE_PLACES), 0)


def draw_pie(pie, summary, options):
    placed, extra = pie_slots(options)
    for slot in PIE_ORDER:
        if slot in placed:
            option = placed[slot]
            button = pie.operator(option.idname, text=option.label, icon='SOLO_ON' if slot == 'N' else 'NONE')
            for key, value in option.props.items():
                setattr(button, key, value)
        elif slot == 'S':
            col = pie.column(align=True)
            seen = summary[:1].upper() + summary[1:]
            if options:
                col.label(text=seen, icon='INFO')
                col.label(text=options[0].why)
            else:
                col.label(text='Nothing selected' if summary == 'nothing selected' else f"No builder fits {summary}",
                          icon='INFO')
                col.label(text="Select one kind of face at a time" if summary.endswith(MIXED) else
                          "Select faces (3), edge runs (2) or vertices (1)")
            if extra:
                col.operator('ps1.smart_build', text=f"All {len(options)} Choices...", icon='SHADERFX')
        else:
            pie.separator()


class PS1_MT_smart_pie(bpy.types.Menu):
    bl_idname = 'PS1_MT_smart_pie'
    bl_label = 'Smart Build'

    def draw(self, context):
        draw_pie(self.layout.menu_pie(), _pie['summary'], _pie['options'])


class PS1_OT_smart_pie(bpy.types.Operator):
    """Smart Build as a pie round the mouse (Shift+Q in mesh Edit Mode): the builders that fit the selection, the
best match at the top. The one you pick runs as if its own button were clicked, so F9 and Undo work as usual"""
    bl_idname = 'ps1.smart_pie'
    bl_label = 'Smart Build Pie'

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def invoke(self, context, event):
        if bpy.app.background or context.window is None:
            # A pie needs a window to open in; asking for one without it brings Blender down (background runs,
            # scripts). The key and F3 always have one.
            return self.execute(context)
        _pie['summary'], _pie['options'] = analyse(context)
        bpy.ops.wm.call_menu_pie(name=PS1_MT_smart_pie.bl_idname)
        return {'FINISHED'}

    def execute(self, context):
        """Run without a mouse (a script, or no window): there is nowhere to put a pie, so say how to open it."""
        self.report({'INFO'}, 'The Smart Build pie opens round the mouse in the 3D Viewport: press its key there '
                              '(Shift+Q), or use Smart Build')
        return {'CANCELLED'}


_keys = []


def register_keys():
    """The pie's key in the add-on key configuration (none in background mode). People change or turn it off in
    the add-on's preferences, or in Preferences > Keymap under Mesh."""
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None:
        return
    km = kc.keymaps.new(name='Mesh', space_type='EMPTY')
    kmi = km.keymap_items.new(PS1_OT_smart_pie.bl_idname, PIE_KEY['type'], PIE_KEY['value'], shift=PIE_KEY['shift'])
    _keys.append((km, kmi))


def unregister_keys():
    for km, kmi in _keys:
        try:
            km.keymap_items.remove(kmi)
        except (ReferenceError, RuntimeError):
            pass
    _keys.clear()


def pie_key(context):
    """The pie's key as the person has it (their key configuration), e.g. 'Shift Q', or '' when it is off."""
    kc = context.window_manager.keyconfigs.user
    km = kc.keymaps.get('Mesh') if kc is not None else None
    kmi = km.keymap_items.find_from_operator(PS1_OT_smart_pie.bl_idname) if km is not None else None
    return kmi.to_string() if kmi is not None and kmi.active else ''


def draw_key_preference(layout, context):
    """The pie's key, editable, in the add-on's preferences."""
    kc = context.window_manager.keyconfigs.user
    km = kc.keymaps.get('Mesh') if kc is not None else None
    if km is None:
        return
    for kmi in km.keymap_items:
        if kmi.idname == PS1_OT_smart_pie.bl_idname:
            import rna_keymap_ui
            layout.context_pointer_set('keymap', km)
            rna_keymap_ui.draw_kmi([], kc, km, kmi, layout, 0)
            return
    layout.label(text='Smart Build Pie: no key (restore it in Preferences > Keymap > Mesh)', icon='INFO')


CLASSES = (PS1_OT_smart_build, PS1_MT_smart_pie, PS1_OT_smart_pie)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    register_keys()


def unregister():
    unregister_keys()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
