# SPDX-License-Identifier: GPL-3.0-or-later
"""Edit Mode routes: a path from edges, height grading, and the entrance marks a fitted Live Room opens doorways at.

The floor/route is authored by the artist. Builders reuse its vertices; grading
changes only world Z. They use the normal Edit Mode transaction and history.
(Cave from Floor, which walled and vaulted a selected floor here, is retired: Add Live Room / Hall fitted on the
floor faces, preset Cave Chamber (any floor), does it live, and Bake and Join welds it on.)
"""

import math

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

from . import edit_common as E, edit_faces as EF
from .geometry import cross2 as cross

ENTRANCE = 'ps1_cave_entrance'


# Kept as an internal alias for the route/refinement modules. All Edit Mode
# builders now share the same complete rollback, including helper objects.
guarded = E.guarded


def triangles_xy(points):
    pts = [E.flat(p) for p in points]
    # Blender's bundled mathutils can return index triples or vectors.
    return [[pts[v] if isinstance(v, int) else v for v in tri]
            for tri in tessellate_polygon([pts])]


def convex_overlap(a, b, eps):
    """Separating-axis test: shared edges/vertices are allowed, positive area is not."""
    for poly in (a, b):
        for p, q in zip(poly, poly[1:] + poly[:1]):
            dx, dy = q.x - p.x, q.y - p.y
            length = math.hypot(dx, dy)
            if length <= eps:
                continue
            # Project relative to this edge in double precision. Absolute float32 dot products
            # can put a shared edge inside its neighbour when the path is far from the origin.
            aa = [dx * (v.y - p.y) - dy * (v.x - p.x) for v in a]
            bb = [dx * (v.y - p.y) - dy * (v.x - p.x) for v in b]
            if min(max(aa), max(bb)) - max(min(aa), min(bb)) <= eps * length:
                return False
    return True


def no_overlaps(polygons, eps, message):
    boxes = sorted((min(p.x for p in poly), max(p.x for p in poly),
                    min(p.y for p in poly), max(p.y for p in poly), i)
                   for i, poly in enumerate(polygons))
    active = []
    for box in boxes:
        lo, hi, ylo, yhi, i = box
        active = [x for x in active if x[1] > lo + eps]
        for other in active:
            if min(yhi, other[3]) - max(ylo, other[2]) > eps:
                if convex_overlap(polygons[i], polygons[other[4]], eps):
                    raise E.Refuse(message)
        active.append(box)


def paint_start(context):
    """Initialize missing appearance layers without changing existing data (now done by E.start)."""
    return E.start(context)


def face_select(context, ob, bm, faces):
    context.tool_settings.mesh_select_mode = (False, False, True)
    bm.select_mode = {'FACE'}
    E.finish(ob, bm, select=faces)


class PS1_OT_cave_entrance(bpy.types.Operator):
    """Mark floor boundary edges as house doors or cave mouths. Fit a Live Room to the selected floor to use each
continuous marked run as an opening. Clear removes selected marks. Select finds marks on visible edges"""
    bl_idname = 'ps1.cave_entrance'
    bl_label = 'Mark Cave Entrance'
    bl_options = {'REGISTER', 'UNDO'}
    action: EnumProperty(name='Action', items=[('MARK', 'Mark', 'Mark selected edges as entrances'),
                         ('CLEAR', 'Clear', 'Clear marks on selected edges'),
                         ('SELECT', 'Select Marked', 'Select every visible marked edge')], default='MARK')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @guarded
    def execute(self, context):
        ob, bm = E.begin(context)
        layer = bm.edges.layers.int.get(ENTRANCE)
        if self.action == 'SELECT':
            edges = [e for e in bm.edges if not e.hide and layer and e[layer]]
            context.tool_settings.mesh_select_mode = (False, True, False)
            bm.select_mode = {'EDGE'}
            E.finish(ob, bm, select=edges)
        else:
            if not any(e.select and not e.hide for e in bm.edges):
                raise E.Refuse('Select the floor edges where a cave entrance should go (Edge Select, 2)')
            layer = layer or bm.edges.layers.int.new(ENTRANCE)
            edges = [e for e in bm.edges if e.select and not e.hide]
            for e in edges:
                e[layer] = int(self.action == 'MARK')
            E.finish(ob, bm)
            E.record(ob, 'cave_entrance', self)       # Select Marked changes only the selection: no edit to record
        done = {'MARK': 'marked', 'CLEAR': 'cleared', 'SELECT': 'selected'}.get(self.action, self.action.lower())
        self.report({'INFO'}, f"{E.plural(len(edges), 'entrance edge')} {done}")
        return {'FINISHED'}


class PS1_OT_path_from_edges(bpy.types.Operator):
    """Build a path along loose edges or on the free side of a floor boundary, one for each selected chain. A closed
loop makes a ring: Start Width at its lowest-numbered vertex, End Width at the vertex nearest halfway round, then back
to Start Width. Off the open top of a wall the path lies behind it (the top of the cliff), off its open foot in front.
Original edges stay joined. A path too wide for a corner or a narrow bend is held to what fits, in quarter tiles
(at least half a tile). Subdivide Edges by Tiles first for more cross-sections. Grade Path sets the climb on an
open strip; use Rim Cap along the edges for kerbs"""
    bl_idname = 'ps1.path_from_edges'
    bl_label = 'Path from Edge Chain'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True
    start_width: FloatProperty(name='Start Width (tiles)', step=25, default=2.0, min=0.1, max=100.0,
                               description="The path's width at the start of the chain or the lowest-numbered vertex of a loop")
    end_width: FloatProperty(name='End Width (tiles)', step=25, default=2.0, min=0.1, max=100.0,
                             description="The path's width at the end of the chain or halfway round a loop")
    surface: EnumProperty(name='Surface', items=[('paving', 'Paving', 'A paved path'),
                          ('grass', 'Grass', 'A grass route')], default='paving')
    flip: BoolProperty(name='Flip Direction', default=False,
                       description='Swap the two width anchors; boundary paths still grow on the free side')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def execute(self, context):
        self._built_scale = 1.0

        def narrower():
            # Only used if the result check found a fault outside the path layout checks.
            initial = self._built_scale
            least = 0.5 / min(self.start_width, self.end_width)
            wide = max(self.start_width, self.end_width)
            previous = initial
            for fraction in (0.75, 0.5, 0.25, 0.125, 0.0):
                scale = max(least, E.floor_to(initial * fraction * wide, 0.25) / wide)
                if scale < previous:
                    yield {'_scale': scale}
                    previous = scale

        return E.held_retries(self, context, self._build, narrower(), _scale=1.0)

    @guarded
    def _build(self, context):
        ob, bm, paint, t = paint_start(context)
        M, inv = ob.matrix_world, ob.matrix_world.inverted_safe()
        try:
            chains = E.selected_chains(bm, M, ignore_region_inside=False)
        except ValueError as exc:
            raise E.Refuse(str(exc))
        # One path per chain (two separate runs were refused). Each is planned against the paths planned before
        # it, so a later one is held narrower, or left out and named, rather than running into an earlier one.
        plans, skipped, taken = [], [], []
        for chain, cyclic, _side in chains:
            try:
                plan = self._plan(M, t, chain, cyclic, taken)
            except E.Refuse as exc:
                skipped.append(str(exc))
                continue
            plans.append(plan)
            taken.extend(plan['quads'])
        if not plans:
            if len(chains) == 1:
                raise E.Refuse(skipped[0])
            raise E.Refuse(f'None of the {len(chains)} selected chains takes a path. The first: {skipped[0]}')
        made = []
        for plan in plans:
            made += self._make(bm, M, inv, paint, plan)
        face_select(context, ob, bm, made)
        E.record(ob, 'path_from_edges', self)
        self._built_scale = min(p['scale'] for p in plans)
        self._said = self._message(plans, skipped, len(made))
        return {'FINISHED'}

    def _plan(self, M, t, chain, cyclic, taken):
        """One chain's path: its rows of corners, held narrower where the width would fold, overlap itself, its floor
        or a path planned before it (`taken`); E.Refuse when nothing fits."""
        if len(chain) < 2:
            raise E.Refuse('Select an edge chain of at least one edge (Edge Select, 2)')
        if cyclic:
            first = min(range(len(chain)), key=lambda i: chain[i].index)
            chain = chain[first:] + chain[:first]
        elif self.flip:
            chain = list(reversed(chain))
        segments = [(i, (i + 1) % len(chain)) for i in range(len(chain) if cyclic else len(chain) - 1)]
        edges = [E.edge_between(chain[i], chain[j]) for i, j in segments]
        counts = {len(e.link_faces) for e in edges}
        if counts not in ({0}, {1}):
            raise E.Refuse('Some selected edges sit between two faces, or the chain mixes loose and boundary edges. '
                           'Select a loose edge centreline, or the open edge of a floor, to build the path from')
        boundary = counts == {1}
        W = [M @ v.co for v in chain]
        lengths = E.cumulative([E.flat(p) for p in (W + W[:1] if cyclic else W)])
        eps = t * 1e-6
        if any(b - a <= eps for a, b in zip(lengths, lengths[1:])):
            raise E.Refuse('Seen from above, the chain has points on top of each other (a vertical edge, or doubled '
                           'vertices); select a chain that runs across the ground, or Merge by Distance first')
        start, end = self.start_width, self.end_width
        if cyclic:
            total = lengths[-1]
            halfway = min(range(1, len(chain)), key=lambda i: (abs(lengths[i] - total / 2), chain[i].index))
            far = lengths[halfway]
            blend = [s / far if s <= far else (total - s) / (total - far) for s in lengths[:-1]]
            if self.flip:
                start, end = end, start
            widths = [start + (end - start) * f for f in blend]
        else:
            widths = [start + (end - start) * s / lengths[-1] for s in lengths]
        normals = E.mitre_normals(W, cyclic)
        sign = 1
        triangles = []
        if boundary:
            signs = []
            areas = {}
            nmat = E.normal_matrix(M)
            for k, e in enumerate(edges):
                loop = e.link_loops[0]
                face = loop.face
                i, j = segments[k]
                if E.is_vertical(face, M):
                    # The open top or foot of a wall lies on neither side in plan. Off its top the path goes behind
                    # the wall (the top of the cliff), off its open foot in front of it (it was refused).
                    front = E.flat(nmat @ face.normal)
                    if front.length < 1e-9:
                        raise E.Refuse('A face beside the chain folds across it; select the open edge of a floor, '
                                       'or of a wall')
                    below = (M @ face.calc_center_median()).z < (W[i].z + W[j].z) / 2
                    away = -front if below else front
                    a2, b2 = E.flat(W[i]), E.flat(W[j])
                    right = Vector((b2.y - a2.y, a2.x - b2.x, 0.0))
                    side = away.normalized().dot(right)          # > 0: the path goes right, as off a floor on the left
                else:
                    if face not in areas:
                        poly = [M @ v.co for v in face.verts]
                        areas[face] = E.signed_area([p - poly[0] for p in poly])
                        triangles.extend(triangles_xy(poly))
                    # A concave floor's centre can lie outside it. The face winding gives the occupied
                    # side of each edge even there, including after a mirrored world transform.
                    side = areas[face] if loop.vert == chain[i] else -areas[face]
                if abs(side) <= eps * eps:
                    raise E.Refuse('A face beside the chain is upright or folds across it; select the open edge of a '
                                   'floor or of a wall')
                signs.append(1 if side > 0 else -1)
            if len(set(signs)) != 1:
                raise E.Refuse('The adjoining faces change sides along this chain; select one continuous outside boundary')
            sign = signs[0]

        def layout(scale):
            """The rows of path corners with both widths times `scale`, and their quads; refuses (E.Refuse) when
            a quad folds at a corner or the path overlaps itself, its floor or another chain's path."""
            positions = []
            for i, p in enumerate(W):
                width = widths[i] * t * scale
                if boundary:
                    positions.append([p, p + normals[i] * (sign * width)])
                else:
                    positions.append([p - normals[i] * width / 2, p, p + normals[i] * width / 2])
            quads = []
            for i, k in segments:
                a, b = positions[i], positions[k]
                for j in range(len(a) - 1):
                    poly = [a[j], a[j + 1], b[j + 1], b[j]]
                    turns = [cross(poly[m], poly[(m + 1) % 4], poly[(m + 2) % 4]) for m in range(4)]
                    if (poly[1] - poly[2]).length < 1e-3 * t or (poly[3] - poly[0]).length < 1e-3 * t:
                        raise E.Refuse('The path closes to a point at a corner. Reduce its width or soften the bend')
                    if not (all(x > eps * eps for x in turns) or all(x < -eps * eps for x in turns)):
                        raise E.Refuse('The path folds at a corner. Reduce its width or soften the bend')
                    quads.append(poly)
            no_overlaps(quads, eps, 'The path overlaps itself. Reduce its width or open out the bends')
            if triangles:
                no_overlaps(quads + triangles, eps, 'The path folds into its adjoining floor. Reduce the width or '
                                                    'soften the bend')
            if taken:
                no_overlaps(quads + taken, eps, "The path runs into another selected chain's path. Reduce the width, "
                                                'or select the chains further apart')
            return positions, quads

        def fits(scale):
            try:
                layout(scale)
            except E.Refuse:
                return False
            return True

        scale, held = self._scale, False
        try:
            positions, quads = layout(scale)
        except E.Refuse:
            # Too wide for a corner or a narrow bend: the widest path that fits, both widths held in proportion, but
            # never narrower than half a tile at the narrower end (a sliver round a hairpin is no path): then it is
            # refused, saying why, as before.
            narrow = min(self.start_width, self.end_width)
            low = min(1.0, 0.5 / narrow)
            if low < scale and fits(low):
                lo, hi = low, scale
                for _ in range(10):
                    mid = (lo + hi) / 2
                    if fits(mid):
                        lo = mid
                    else:
                        hi = mid
                # a tenth narrower than the widest that just fits (at the limit a corner quad is all but flat),
                # then down to a whole quarter tile: 0.9 of a tile left its edges a tenth off the floor's tile lines,
                # sliver faces at every inside corner
                wide = max(self.start_width, self.end_width)
                quarter = math.floor(0.9 * lo * wide / 0.25 + 1e-6) * 0.25 / wide
                safe = quarter if quarter >= low else max(low, 0.9 * lo)
                scale, held = (safe, True) if fits(safe) else (lo, True)
            if not held:
                raise
            positions, quads = layout(scale)
        return dict(chain=chain, cyclic=cyclic, segments=segments, edges=edges, boundary=boundary,
                    positions=positions, quads=quads, scale=scale)

    def _make(self, bm, M, inv, paint, plan):
        boundary = plan['boundary']
        rows = []
        for v, pp in zip(plan['chain'], plan['positions']):
            rows.append([v, bm.verts.new(inv @ pp[1])] if boundary else
                        [bm.verts.new(inv @ pp[0]), v, bm.verts.new(inv @ pp[2])])
        made = []
        for e, (i, k) in zip(plan['edges'], plan['segments']):
            a, b = rows[i], rows[k]
            example = e.link_faces[0] if boundary else None
            for j in range(len(a) - 1):
                q = [a[j], a[j + 1], b[j + 1], b[j]]
                f = paint.face(q, self.surface, example, 1.0,
                               paint.flat_uvs([M @ v.co for v in q]))
                if f:
                    EF._orient_world(f, M, E.UP)
                    made.append(f)
        return made

    def _message(self, plans, skipped, faces):
        """(kind, text) for the build that stands: one chain says what it always said."""
        def widths(scale):
            if self.start_width == self.end_width:
                return f'{self.start_width * scale:.2f}'
            return f'{self.start_width * scale:.2f} to {self.end_width * scale:.2f}'
        asked = f'{self.start_width:g}' if self.start_width == self.end_width else \
            f'{self.start_width:g} to {self.end_width:g}'
        why = 'fold at a corner or overlap. Soften the bend for the full width' if self._scale == 1.0 else \
            'add a mesh fault. Leave more room for the full width'
        held = [p for p in plans if p['scale'] < 1.0]
        if len(plans) == 1 and not skipped:
            plan = plans[0]
            if held:
                return {'WARNING'}, (f'{faces} path faces, the width held to {widths(plan["scale"])} tiles: {asked} '
                                     f'tiles would {why}')
            if plan['cyclic']:
                return {'INFO'}, f'{faces} path faces round the loop'
            return {'INFO'}, f'{faces} path faces; use Grade Path next, then Rim Cap for kerbs'
        notes = [f'{faces} path faces in {len(plans)} paths' if len(plans) > 1 else f'{faces} path faces']
        if held:
            notes.append(f'{len(held)} held narrower (down to {widths(min(p["scale"] for p in held))} tiles): '
                         f'{asked} tiles would {why}')
        if skipped:
            notes.append(f'{len(skipped)} chain(s) left without one: {skipped[0]}')
        return ({'WARNING'} if held or skipped else {'INFO'}), '; '.join(notes)


def walk_rows(start, faces, cyclic=False):
    """Propagate opposite quad edges from a boundary cross-section or a closed rail."""
    todo = set(faces)
    rows = [start]
    seen = set(start)
    while todo:
        row, next_row, used = rows[-1], [], set()
        for a, b in zip(row, row[1:] + (row[:1] if cyclic else [])):
            e = E.edge_between(a, b)
            fs = [f for f in e.link_faces if f in todo] if e else []
            if len(fs) != 1:
                return None
            f = fs[0]
            if f in used:
                return None
            used.add(f)
            av = next((edge.other_vert(a) for edge in f.edges if a in edge.verts and b not in edge.verts), None)
            bv = next((edge.other_vert(b) for edge in f.edges if b in edge.verts and a not in edge.verts), None)
            if av is None or bv is None or (next_row and next_row[-1] is not av):
                return None
            if not next_row:
                next_row.append(av)
            next_row.append(bv)
        if cyclic:
            if next_row[-1] != next_row[0]:
                return None
            next_row.pop()
        if seen.intersection(next_row) or len(set(next_row)) != len(next_row):
            return None
        todo -= used
        seen.update(next_row)
        rows.append(next_row)
    return rows


def row_centres(rows, world):
    """Centres of the two rails, independent of uneven interior subdivision."""
    return [(world[row[0]] + world[row[-1]]) * .5 for row in rows]


def row_widths(rows, world, centres, tile, cyclic=False):
    """Plan clearance across each row, perpendicular to its neighbouring spans.

    A diagonal/mitered row can be much longer than the available path width.
    Use the narrower projection at a bend, rather than reporting that diagonal.
    """
    widths = []
    for i, row in enumerate(rows):
        across = E.flat(world[row[-1]] - world[row[0]])
        directions = []
        if cyclic or i:
            directions.append(E.flat(centres[i] - centres[i-1]))
        if cyclic or i+1 < len(rows):
            directions.append(E.flat(centres[(i+1) % len(rows)] - centres[i]))
        if not directions or any(d.length < tile*1e-6 for d in directions):
            raise E.Refuse('Seen from above, two rows across the path sit on top of each other; select only the path '
                           'surface, or try the other Route Axis')
        widths.append(min(abs(across.x*d.y-across.y*d.x)/d.length for d in directions)/tile)
    return widths


def _quad_boundaries(faces):
    if not faces:
        raise E.Refuse("Select the path's faces first (Face Select, 3)")
    if any(len(f.verts) != 4 for f in faces):
        raise E.Refuse('Select one regular strip of quad faces; exclude kerbs, triangles and side walls')
    return E.region_boundary_loops(faces)


def strip_axes(faces, M):
    return _open_axes(faces, M, _quad_boundaries(faces))


def _open_axes(faces, M, loops):
    if len(loops) != 1:
        raise E.Refuse('Select one open quad strip without holes, branches or separate patches')
    region = set(faces)
    ring = loops[0][0]
    corners = [v for v in ring if sum(f in region for f in v.link_faces) == 1]
    if len(corners) != 4:
        raise E.Refuse('The strip needs four grid corners. Select a regular quad strip without branches')
    start = min(corners, key=lambda v: v.index)
    i = ring.index(start)
    ring = ring[i:] + ring[:i]
    cids = [i for i, v in enumerate(ring) if v in corners]
    candidates = []
    for start_row in (ring[:cids[1] + 1], [ring[0]] + ring[cids[-1]:][::-1]):
        rows = walk_rows(start_row, faces)
        if rows:
            centres = row_centres(rows, {v: M @ v.co for row in rows for v in row})
            length = E.cumulative([E.flat(p) for p in centres])[-1]
            candidates.append((length, rows))
    if len(candidates) != 2:
        raise E.Refuse('The selection is not a regular quad grid. Select only the path surface')
    return sorted(candidates, key=lambda item: item[0], reverse=True)


def route_rows(faces, M, axis='LONG'):
    """Ordered cross-sections and whether they form a circuit. Ring rows start on the outer rail."""
    loops = _quad_boundaries(faces)
    if len(loops) != 2:
        return _open_axes(faces, M, loops)[axis == 'OTHER'][1], False
    error = 'Select one continuous quad ring with the same number of rows on both rims; exclude side walls and branches'
    rims = [verts for verts, _edges in loops]
    if len(rims[0]) != len(rims[1]) or set(rims[0]).intersection(rims[1]):
        raise E.Refuse(error)
    linear = M.to_3x3()
    def area(rim):
        return abs(E.signed_area([linear @ (v.co - rim[0].co) for v in rim]))
    outer, inner = sorted(rims, key=area, reverse=True)
    # region_boundary_loops starts each rim on its lowest vertex index. Number in mesh order on
    # either winding, so mirroring the object keeps the same numbered anchors.
    if outer[-1].index < outer[1].index:
        outer = outer[:1] + outer[:0:-1]
    rails = walk_rows(outer, faces, cyclic=True)
    if not rails or set(rails[-1]) != set(inner):
        raise E.Refuse(error)
    return list(zip(*rails)), True


def _ring_arcs(rows, centres, start, end, tile):
    """The two start-to-end routes, excluding a duplicated pin within either route."""
    n = len(rows)
    if not 0 <= start <= n or not 0 <= end <= n or (start and start == end):
        raise E.Refuse(f'Choose two different rows from 1 to {n}, or use 0 for Auto')
    distances = E.cumulative([E.flat(p) for p in centres + centres[:1]])
    circumference = distances[-1]
    def pin(height, other):
        choices = [i for i in range(n) if i != other]
        wanted = height(centres[i].z for i in choices)
        tied = [i for i in choices if abs(centres[i].z - wanted) <= tile * 1e-6]
        if other is None:
            return tied[0]
        def distance(i):
            d = abs(distances[i] - distances[other])
            return min(d, circumference - d)
        far = max(distance(i) for i in tied)
        return next(i for i in tied if far - distance(i) <= tile * 1e-6)
    a = start - 1 if start else pin(min, end - 1 if end else None)
    b = end - 1 if end else pin(max, a)
    forward = rows[a:] + rows[:a]
    k = (b - a) % n
    return a, b, (forward[:k + 1], forward[:1] + forward[k:][::-1])


def _grade_arc(rows, W, inv, t, profile, a, b):
    centres = row_centres(rows, W)
    s = E.cumulative([E.flat(p) for p in centres])
    if any(y - x <= t * 1e-6 for x, y in zip(s, s[1:])):
        raise E.Refuse("Seen from above, the path's rows double back or sit on top of each other; select only the "
                       'path surface, or try the other Route Axis')
    climb = centres[-1].z - centres[0].z
    available = s[-1] - a - b
    if available <= t * 1e-6 and abs(climb) > t * 1e-6:
        raise E.Refuse('The landings leave no distance for the climb. Shorten Start Landing or End Landing')
    for i, row in enumerate(rows[1:-1], 1):
        u = max(0.0, min(1.0, (s[i] - a) / available)) if available > t * 1e-6 else 0.0
        if profile == 'EASE':
            u = u * u * (3 - 2 * u)
        delta = centres[0].z + climb * u - centres[i].z
        for v in row:
            p = W[v].copy()
            p.z += delta
            v.co = inv @ p
    return s[-1]


class PS1_OT_grade_path(bpy.types.Operator):
    """Grade a selected quad path between its ends, or a complete ring between two pinned rows.
On a ring both arcs climb from Start Row to End Row. Auto pins a low and a high cross-section.
Each row keeps its sideways banking. Shared neighbouring faces follow their vertices"""
    bl_idname = 'ps1.grade_path'
    bl_label = 'Grade Path'
    bl_options = {'REGISTER', 'UNDO'}
    profile: EnumProperty(name='Profile', items=[('LINEAR', 'Even Climb', 'Constant climb along the route'),
                          ('EASE', 'Ease at Ends', 'Ease smoothly from and into a level longitudinal slope')], default='LINEAR')
    start_landing: FloatProperty(name='Start Landing (tiles)', step=25, default=0, min=0, max=10000,
                                 description='Keep this much of the path level at its start')
    end_landing: FloatProperty(name='End Landing (tiles)', step=25, default=0, min=0, max=10000,
                               description='Keep this much of the path level at its end')
    axis: EnumProperty(name='Route Axis', items=[('LONG', 'Longer Direction', 'Follow the longer grid direction'),
                       ('OTHER', 'Other Direction', 'Use the other grid direction for a short, wide path')], default='LONG')
    flip: BoolProperty(name='Flip Direction', default=False, description='Swap the start and end used for landing lengths')
    ring_start: IntProperty(name='Start Row', default=0, min=0, max=100000, options={'SKIP_SAVE'}, description='Pinned start on a closed path, '
                            'numbered from 1 around the outer rim. 0 chooses a lowest available row')
    ring_end: IntProperty(name='End Row', default=0, min=0, max=100000, options={'SKIP_SAVE'}, description='Pinned end on a closed path. '
                          '0 chooses a highest available row; tied heights prefer a row farther from the other pin')
    ring_info: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'profile')
        lay.prop(self, 'start_landing')
        lay.prop(self, 'end_landing')
        if self.ring_info:
            lay.prop(self, 'ring_start')
            lay.prop(self, 'ring_end')
            lay.label(text=self.ring_info)
        else:
            lay.prop(self, 'axis')
        lay.prop(self, 'flip')

    def execute(self, context):
        self._level = context.edit_object
        self.ring_info = ''
        try:
            result = self._grade(context)
        except E.Refuse as exc:
            # The result-check callback reads the selection before the guard snapshots the mesh.
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        finally:
            self._level = self._rows = self._faces = None
        if 'FINISHED' in result:
            self.report({'INFO'}, self._summary)
        return result

    def check_generated_geometry(self):
        # The guard has just refreshed the mesh and its world transform. Read the grid once here so
        # adding a ring check does not add a whole-level normals update to every open-path F9 drag.
        bm = bmesh.from_edit_mesh(self._level.data)
        self._faces = E.selected_faces(bm)
        self._rows, cyclic = route_rows(self._faces, self._level.matrix_world, self.axis)
        if cyclic:
            self.ring_info = (f'{len(self._rows)} rows: row 1 at outer vertex {self._rows[0][0].index}, '
                              f'then toward vertex {self._rows[1][0].index}')
        return cyclic

    @guarded
    def _grade(self, context):
        ob, bm = E.begin(context)
        if ob.data.shape_keys:
            raise E.Refuse('Apply or remove shape keys before grading the mesh')
        E.require_invertible(ob, 'grading')
        M, inv = ob.matrix_world, ob.matrix_world.inverted_safe()
        t = E.tile_of(context, ob)
        faces, rows = self._faces, self._rows
        if len(rows) < 3:
            raise E.Refuse('The route needs an interior cross-section to grade. Subdivide Edges by Tiles along its length first')
        W = {v: M @ v.co for row in rows for v in row}
        for f in faces:
            pp = [W[v] for v in f.verts]
            turns = [cross(pp[k], pp[(k + 1) % 4], pp[(k + 2) % 4]) for k in range(4)]
            if not (all(x > t*t*1e-10 for x in turns) or all(x < -t*t*1e-10 for x in turns)):
                raise E.Refuse('A selected face is upright or folded over; select only the path surface, leaving out '
                               'kerbs and walls')
        no_overlaps([[W[v] for v in f.verts] for f in faces], t * 1e-6,
                    'Seen from above, the selected path overlaps itself; select and grade one level at a time')
        a, b = self.start_landing * t, self.end_landing * t
        if self.ring_info:
            start, end, arcs = _ring_arcs(rows, row_centres(rows, W), self.ring_start, self.ring_end, t)
            if self.flip:
                a, b = b, a
            for arc in arcs:
                _grade_arc(arc, W, inv, t, self.profile, a, b)
            self._summary = f'Graded both arcs, pinned rows {start+1} and {end+1}. {self.ring_info}'
        else:
            length = _grade_arc(rows[::-1] if self.flip else rows, W, inv, t, self.profile, a, b)
            self._summary = f'Graded {len(rows)} cross-sections over {length / t:g} tiles; ends and sideways banking kept'
        E.finish(ob, bm)
        E.record(ob, 'grade_path', self)
        return {'FINISHED'}


CLASSES = (PS1_OT_cave_entrance, PS1_OT_path_from_edges, PS1_OT_grade_path)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
