# SPDX-License-Identifier: GPL-3.0-or-later
"""Tiled walkable interiors and wall ledges. All surfaces use the actual shared boundary vertices."""

from collections import defaultdict
import json
import math
from random import Random
from statistics import median

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty

from . import contract, edit_common as E, kitpieces, mesh_workshop
from .build_session import BuildSession
from .package import core


def _strip(a, b, emit):
    """Join vertical columns from low to high, splitting a row only at a real height change."""
    i = j = 0
    while i + 1 < len(a) or j + 1 < len(b):
        step_a = (i + 1) / (len(a) - 1) if i + 1 < len(a) else math.inf
        step_b = (j + 1) / (len(b) - 1) if j + 1 < len(b) else math.inf
        go_a, go_b = step_a <= step_b, step_b <= step_a
        # Inward winding for an outline running counterclockwise.
        face = [a[i]]
        if go_a:
            i += 1
            face.append(a[i])
        if go_b:
            face.append(b[j + 1])
        face.append(b[j])
        j += go_b
        emit(face, 'wall')


def _inside_walk(faces, w, d, rise, foot, end, gap):
    """Keep the room shell and join a free-edged walk into its original floor.

    Leave the floor below the deck and every old wall edge exactly in place.
    At the ramp foot and backing cut only the two transition quads. This
    carries the narrow strip along the wall back into the untouched grid.
    """
    toe = max(.375, gap)

    def inset(p):
        i, j, z = p
        if i == 0 and (z > 0 or foot <= j <= end):
            i = toe + (gap - toe) * min(z / rise, 1.)
        elif i == w and z > 0:
            i -= gap
        if z > 0:
            if j == 0:
                j = gap
            elif j == d:
                j -= gap
        return i, j, z

    result = []
    for points, role in faces:
        shifted = tuple(map(inset, points))
        if role == 'floor' and shifted != points:
            # The shifted corner of each transition quad gains a short edge.
            k = next(i for i, p in enumerate(points) if shifted[i] != p)
            if points[k][1] == foot:
                extra = (points[k], points[(k + 1) % 4], shifted[k])
            else:
                extra = (points[k], shifted[k], points[k - 1])
            result.append((extra, role))
        result.append((shifted, role))
    for y in range(foot, end):
        result.append((((0, y, 0), (toe, y, 0), (toe, y + 1, 0), (0, y + 1, 0)), 'floor'))
    return result


def interior(width, length, walk, rise, mirror=False, ceiling=False, form='GALLERY', recesses=True, open_side=False, room_gap=None):
    """Air intervals per floor tile. Only the differences between neighbouring intervals
    need walls. The ground ends at the foot of the ramp and continues below the gallery."""
    w, d, b = width, length, walk
    inside = room_gap is not None
    if inside:
        # Wall and roof controls only apply when we construct the shell.
        ceiling = recesses = open_side = False
    tower = form == 'TOWER'
    minimum = _minimum(walk, rise, tower)
    if w < minimum[0] or d < minimum[1]:
        raise E.Refuse(_size_hint(w, d, *minimum, open_side))
    landing = rise * (2 if tower else 1)
    high = landing + 3
    finish = min(w - b, b + 3 * rise)
    foot = max(b, d - b - 3 * rise)
    sides = {}
    cuts = defaultdict(set)
    faces = []

    def emit(points, part):
        # Closed, deep-set windows keep the tower shell intact. The jambs
        # and sill take the four edges of one existing wall quad.
        if tower and recesses and part == 'wall' and len(points) == 4:
            lo = min(z for i, j, z in points)
            if open_side:
                along = min(i for i, j, z in points)
                window = all(j == 0 for i, j, z in points) and b <= along < w - b
            else:
                along = min(j for i, j, z in points)
                window = all(i == w for i, j, z in points) and b <= along < d - b
            if window and lo == high - 2 and (along - b) % 3 == 0:
                back = [(i, j - .5, z) if open_side else (i + .5, j, z) for i, j, z in points]
                for k, a in enumerate(points):
                    n = (k + 1) % 4
                    faces.append(((a, points[n], back[n], back[k]), 'wall'))
                faces.append((tuple(back), 'mouth'))
                return
        faces.append((tuple(points), part))

    for x in range(w):
        for y in range(d):
            xy = [(x, y), (x + 1, y), (x + 1, y + 1), (x, y + 1)]
            if tower and not inside:
                xy = [(i, j) for i, j in xy if not ((i == 0 or (i == w and not open_side)) and j in (0, d))]
            zero = [0.] * len(xy)
            roof = [high] * len(xy)
            if x < b and foot <= y < d - b:
                ramp = [round(rise * (j - foot) / (d - b - foot), 6) for i, j in xy]
                spaces = [(ramp, roof, 'paving')]
            elif y >= d - b or (x >= w - b and (y >= b or tower)) or (tower and y < b and x >= b):
                if tower and y >= d - b:
                    deck = [rise + round(rise * max(0., min(1., (i - b) / (finish - b))), 6)
                            for i, j in xy]
                else:
                    deck = [landing] * len(xy)
                spaces = [(zero, [z - .5 for z in deck], 'floor'), (deck, roof, 'paving')]
            else:
                spaces = [(zero, roof, 'floor')]
            for bottom, top, role in spaces:
                emit([(i, j, z) for (i, j), z in zip(xy, bottom)], role)
                if ceiling or top != roof:
                    emit(list(reversed([(i, j, z) for (i, j), z in zip(xy, top)])), 'exterior')
            for k, p in enumerate(xy):
                n = (k + 1) % len(xy)
                q = xy[n]
                # Each directed edge keeps the space to its left.
                lines = [((lo[k], lo[n]), (hi[k], hi[n])) for lo, hi, _ in spaces]
                sides[p, q] = lines
                for lo, hi in lines:
                    cuts[p].update((lo[0], hi[0]))

    # The entry is an opening from floor level. Mark its two jambs before dividing walls.
    panels = []
    for (p, q), spaces in sides.items():
        other = sides.get((q, p), ())
        if other and p > q:
            continue
        adjacent = [(lo[::-1], hi[::-1]) for lo, hi in other]
        door = p[1] == q[1] == 0 and abs(p[0] + q[0] - w) <= 2
        # Where a grid continues, keep the existing floor edge free of walls.
        # Only the thickness of the deck is exposed above that shared edge.
        if (inside and not other) or (open_side and p[0] == q[0] == w):
            adjacent = [((0., 0.), (high, high))]
        elif door and not open_side:
            adjacent = [((0., 0.), (2., 2.))]
        lines = sorted({line for span in spaces + adjacent for line in span}, key=sum)
        for lower, upper in zip(lines, lines[1:]):
            mid = (sum(lower) + sum(upper)) / 2
            here = any(sum(a) < mid < sum(c) for a, c in spaces)
            there = any(sum(a) < mid < sum(c) for a, c in adjacent)
            if here == there:
                continue
            cuts[p].update((lower[0], upper[0]))
            cuts[q].update((lower[1], upper[1]))
            panels.append((p, q, lower, upper, here))

    # Split all walls at a shared corner identically, even where a landing meets a slope.
    levels = {}
    for p, zs in cuts.items():
        row = []
        zs = sorted(zs)
        for lo, hi in zip(zs, zs[1:]):
            count = max(1, round(hi - lo))
            row.extend([lo] + [lo + (hi - lo) * i / count for i in range(1, count)])
        levels[p] = row + [zs[-1]]
    for p, q, low, up, here in panels:
        a = [(*p, z) for z in levels[p] if low[0] <= z <= up[0]]
        c = [(*q, z) for z in levels[q] if low[1] <= z <= up[1]]
        if here:
            _strip(a, c, emit)
        else:
            _strip(c, a, emit)
    if inside:
        faces = _inside_walk(faces, w, d, rise, foot, d - b, room_gap)
    if mirror and open_side:
        return [(tuple((i, d - j, z) for i, j, z in reversed(face)), part) for face, part in faces]
    if mirror:
        return [(tuple((w - i, j, z) for i, j, z in reversed(face)), part) for face, part in faces]
    return faces


def _object_mesh(context, op, layout, name):
    api = core()
    t = api.tile_size(context)
    g = kitpieces.G()
    indices = {}
    roles = []
    for face, role in layout:
        for p in face:
            if p not in indices:
                indices[p] = len(g.verts)
                g.verts.append((p[0] - op.width / 2, p[1] - op.length / 2, p[2]))
        g.face([indices[p] for p in face], role)
        roles.append('rock' if role == 'wall' else role)
    with BuildSession(context) as session:
        previous = contract.previous_output(context, op)
        me, names, _ = kitpieces.kits.part_mesh(name, g.scaled(t), g.faces, g.parts, preserve_winding=True)
        if len(me.polygons) != len(layout):
            raise E.Refuse('Two surfaces met. Increase the room size and try again')
        ob = api._new_generated_object(context, None, name, me, hide_source=False)
        ob['ps1_parts'] = json.dumps(names)
        if previous:
            ob.matrix_world = previous.matrix_world.copy()
        api._finish_generated(context, ob, [(1., 1., 1.)] * len(me.vertices))
        # Check the snapped mesh before retiring an earlier version.
        if mesh_workshop.piece_faults(context, ob):
            raise E.Refuse('The room did not pass the mesh check. Try a finer lattice in Level Units')
        contract.stamp(context, ob, op, roles=roles, previous=previous)
        session.commit()
    return ob


class Floor:
    """Logical cell coordinates are independent of the grid's scale and outline."""
    def __init__(self, w, d, verts, faces, frame, matrix, selected):
        self.w, self.d, self.verts, self.faces = w, d, verts, faces
        self.frame, self.selected = frame, selected
        self.points = {(i, j): matrix @ v.co for (i, j, z), v in verts.items()}
        # Use the median for uneven spacing. Moving a single corner must not
        # stretch an entire room or change its vertical scale.
        self.dx, self.dy = (median((self.points[i + u, j + v] - p).length
                                   for (i, j), p in self.points.items() if (i + u, j + v) in self.points)
                            for u, v in ((1, 0), (0, 1)))

    def position(self, i, j, z):
        # Recesses may extend beyond the last row. Extrapolate that row only.
        x = max(0, min(self.w - 1, math.floor(i)))
        y = max(0, min(self.d - 1, math.floor(j)))
        p = self.points
        a = p[x, y].lerp(p[x + 1, y], i - x)
        b = p[x, y + 1].lerp(p[x + 1, y + 1], i - x)
        return a.lerp(b, j - y) + z * min(self.dx, self.dy) * E.UP


def _inside_out(faces, m, normal):
    """Only reverse an isolated floor or an open box with its sides above it.

    Do not change a ceiling, a neighbouring floor, a complex wall assembly
    or an inconsistently wound patch on the user's behalf.
    """
    if not faces or not any((normal @ f.normal).normalized().z < -.99 for f in faces):
        return set()
    why = ('Select a floor that faces up. For an inside-out box, select the whole shell '
           'and use Alt+N → Flip first')
    if any((normal @ f.normal).normalized().z > -.99999 for f in faces):
        raise E.Refuse(why)
    shell = set(faces)
    queue = list(faces)
    base = min((m @ v.co).z for f in faces for v in f.verts)
    while queue:
        face = queue.pop()
        if face.hide:
            raise E.Refuse(why)
        for e in face.edges:
            if len(e.link_faces) > 1 and not e.is_contiguous:
                raise E.Refuse(why)
            for adj in e.link_faces:
                if adj in shell:
                    continue
                if (abs((normal @ adj.normal).normalized().z) > .0001 or
                        any((m @ v.co).z < base - .00001 for v in adj.verts)):
                    raise E.Refuse(why)
                shell.add(adj)
                queue.append(adj)
    return shell


def _grid(faces, m, inverted=False, *, gentle=False):
    """Walk across shared edges to number bent rows. Never round a vertex to a scene tile."""
    if not faces:
        raise E.Refuse('Select a connected patch of floor faces in Face Select mode')
    quads = {f for f in faces if len(f.verts) == 4}
    if not quads:
        raise E.Refuse('The route needs rows of quads. Select the floor grid or use Object Mode for a new room')
    world = {v: m @ v.co for f in faces for v in f.verts}
    normal = E.normal_matrix(m)
    if not gentle and any(abs((normal @ f.normal).normalized().z) < .99999 for f in faces):
        raise E.Refuse('Select only the level top. Leave the step sides and sloping faces unselected')
    if not inverted and any((normal @ f.normal).z <= 0 for f in faces):
        raise E.Refuse('Some floor faces point down. Flip them to face up')
    first = min(quads, key=lambda f: f.index)
    size = max((world[e.verts[1]] - world[e.verts[0]]).length for e in first.edges)
    if size < 1.e-6:
        raise E.Refuse('The grid has collapsed edges. Check the object scale')
    height = max(p.z for p in world.values()) - min(p.z for p in world.values())
    if not gentle and height > .0002 * size:
        raise E.Refuse(f'The floor varies in height by {height:.5g}. Flatten the selection in world Z')
    order = list(first.verts)
    if (m.to_3x3().determinant() < 0) != inverted:
        order.reverse()
    start = max(range(4), key=lambda i: (world[order[(i + 1) % 4]] - world[order[i]]).normalized().x)
    order = order[start:] + order[:start]
    unit = [(0, 0), (1, 0), (1, 1), (0, 1)]
    keys, coords, cells = {}, {}, {}
    pending = [(first, order, unit)]
    seen = {first}
    conflict = 'These rows cross or branch. Select a patch with continuous rows of quads'
    while pending:
        face, corners, ij = pending.pop()
        for v, key in zip(corners, ij):
            if keys.setdefault(v, key) != key or coords.setdefault(key, v) != v:
                raise E.Refuse(conflict)
        if min(ij) in cells:
            raise E.Refuse(conflict)
        cells[min(ij)] = face
        for i, a in enumerate(corners):
            b, c = corners[(i + 1) % 4], corners[(i + 2) % 4]
            if (world[b] - world[a]).cross(world[c] - world[b]).z <= 1.e-10:
                raise E.Refuse('A floor quad folds back or has a straight corner. Move the pinched point')
            edge = next(e for e in face.edges if a in e.verts and b in e.verts)
            if len(edge.link_faces) > 2 or (len(edge.link_faces) == 2 and not edge.is_contiguous):
                raise E.Refuse('A floor edge is over-shared or flipped. Run Check Level Mesh first')
            for other in edge.link_faces:
                if other not in quads or other in seen:
                    continue
                # The next face sees this edge in reverse. Its two remaining
                # corners are one cell out along the right normal of a -> b.
                x, y = ij[i]
                u, v = ij[(i + 1) % 4]
                dx, dy = v - y, x - u
                pair = [next(e.other_vert(pt) for e in other.edges if e != edge and pt in e.verts)
                        for pt in (a, b)]
                pending.append((other, [b, a, *pair], [(u, v), (x, y), (x + dx, y + dy), (u + dx, v + dy)]))
                seen.add(other)
    # The walk above already proved connectivity for an all-quad selection.
    if len(seen) != len(quads) or (len(quads) != len(faces) and E.face_component_count(faces) != 1):
        raise E.Refuse('The selection contains separate grids. Select a single connected floor')
    return cells, coords


def _rectangles(cells):
    """Keep the largest candidate for each usable size in one histogram walk.

    Widths and lengths above 18 all fit the largest layout (walk 4, rise 5).
    Rank by the full dimensions even when two candidates have the same capacity.
    """
    rows = defaultdict(list)
    for i, j in cells:
        rows[j].append(i)
    heights = {}
    best = {}
    for y in sorted(rows):
        xs = sorted(rows[y])
        heights = {x: heights.get(x, 0) + 1 for x in xs}
        stack = []
        def finish(stop, limit):
            start = stop
            while stack and stack[-1][1] > limit:
                start, h = stack.pop()
                w = stop - start
                key = min(18, w), min(18, h)
                rank = w * h, min(w, h), h
                if key not in best or rank > best[key][0]:
                    best[key] = rank, (start, y - h + 1, w, h)
            return start

        for i, x in enumerate(xs):
            if i and x > xs[i - 1] + 1:
                finish(xs[i - 1] + 1, 0)
            start = finish(x, heights[x])
            if not stack or stack[-1][1] < heights[x]:
                stack.append((start, heights[x]))
        finish(xs[-1] + 1, 0)
    return [r for _, r in sorted(best.values(), key=lambda item: item[0], reverse=True)]


def _choose_rectangle(options, tower, walk, rise):
    # Try the requested width on *every* wing before offering a narrower
    # walk. A failed fit still previews the best available room dimensions.
    for width in range(walk, 1, -1):
        across, along = _minimum(width, rise, tower)
        for rect in options:
            w, d = rect[2:]
            if (w >= across and d >= along) or (w >= along and d >= across):
                return rect
    return next((r for r in options if min(r[2:]) >= (10 if tower else 7)
                 and max(r[2:]) >= 10), options[0])


def _read_grid(faces, m):
    faces = set(faces)
    normal = E.normal_matrix(m)
    reverse = _inside_out(faces, m, normal)
    cells, coords = _grid(faces, m, bool(reverse))
    return faces, normal, reverse, cells, coords


def _usable_grid(faces, m):
    """Recover a clear winner among level islands. Never flatten or discard a slope."""
    faces = set(faces)
    try:
        return _read_grid(faces, m), 0
    except E.Refuse as exc:
        reason = str(exc)
    normal = E.normal_matrix(m)
    up = {f: (normal @ f.normal).normalized().z for f in faces}
    if any(.001 < abs(z) < .99999 for z in up.values()):
        raise E.Refuse(reason)
    remaining = {f for f in faces if up[f] > .99999}
    if not remaining:
        raise E.Refuse(reason)
    underside = [f for f in faces if up[f] < -.99999]
    if underside:
        # A fully selected solid platform has a single upward top and a
        # downward bottom. Never guess between floors in a multi-storey shell.
        def heights(group):
            return [(m @ v.co).z for f in group for v in f.verts]
        top_z, bottom_z = heights(remaining), heights(underside)
        if (min(top_z) <= max(bottom_z) or max(top_z)-min(top_z) > .0001
                or max(bottom_z)-min(bottom_z) > .0001
                or E.face_component_count(faces) != 1
                or any(not edge.is_contiguous or not edge.is_manifold or
                       any(other not in faces for other in edge.link_faces)
                       for face in faces for edge in face.edges)):
            raise E.Refuse('Select just the upward floor. Include the bottom only on one complete closed slab')
    choices = []
    while remaining:
        start = remaining.pop()
        part, todo = {start}, [start]
        while todo:
            for edge in todo.pop().edges:
                for other in edge.link_faces:
                    if other in remaining:
                        part.add(other)
                        remaining.remove(other)
                        todo.append(other)
        if len(part) < 70:
            continue
        grid = _read_grid(part, m)
        fits = [w*d for _, _, w, d in _rectangles(grid[3]) if min(w,d)>=7 and max(w,d)>=10]
        if fits:
            choices.append((max(fits), grid))
    if not choices:
        raise E.Refuse(reason)
    choices.sort(key=lambda item: item[0], reverse=True)
    if len(choices)>1 and choices[0][0]==choices[1][0]:
        raise E.Refuse('Two floor grids fit equally well. Select the one to build on')
    grid = choices[0][1]
    return grid, len(faces)-len(grid[0])


class PS1_OT_prepare_room_floor(bpy.types.Operator):
    """Leave a border for Outer Skin. On a gentle slope, level the interior while keeping the outside boundary fixed"""
    bl_idname = 'ps1.prepare_room_floor'
    bl_label = 'Prepare Room Floor'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True
    fit_patch: BoolProperty(name='Fit Rectangle', default=True,
                            description='On a notched grid, use the largest rectangle that leaves the requested margin and at least two cells each way. Keep the remaining faces in place')
    margin: IntProperty(name='Skin Margin (rows)', default=1, min=1, max=8,
                        description='Leave this many level rows around the selected room for its Outer Skin')
    level: BoolProperty(name='Level Interior', default=False, options={'SKIP_SAVE'},
                        description='Flatten the inner vertices to their median world height. Keep one extra row for the slope')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, 'fit_patch')
        self.layout.prop(self, 'margin')
        self.layout.prop(self, 'level')
        self.layout.label(text='Keep the outer boundary fixed.' if self.level else 'Only the face selection changes.')
        size = 2*self.margin + 2
        self.layout.label(text=f'Minimum {size} × {size} flat · {size+2} × {size+2} sloping')

    @E.guarded
    def execute(self, context):
        ob, bm = E.begin(context)
        faces = set(E.selected_faces(bm))
        m = ob.matrix_world
        normal = E.normal_matrix(m)
        if not faces:
            raise E.Refuse('Select floor faces in Face Select mode (3)')
        if any(len(f.verts) != 4 for f in faces):
            raise E.Refuse('Select floor quads only. Leave triangular edges and trim outside the patch')
        if any((normal @ f.normal).normalized().z < .89 for f in faces):
            raise E.Refuse('Select the upward floor only. Leave out walls, steep banks and downward faces')
        if E.face_component_count(faces) != 1:
            raise E.Refuse('These floor patches are separate. Select one connected patch')
        cells, coords = _grid(faces, m, gentle=True)
        options = _rectangles(cells)
        size = 2*self.margin + 2
        tolerance = .0001 * E.tile_of(context, ob)
        original = len(faces)
        full = options[0][2] * options[0][3] == original
        if not self.fit_patch and not full:
            raise E.Refuse('The selection has a notch or a hole. Enable Fit Rectangle or select a whole rectangle')
        def fits(rect):
            x, y, w, d = rect
            if min(w, d) < size:
                return False
            if min(w, d) >= size + 2:
                return True
            zs = [(m @ coords[i, j].co).z for i in range(x,x+w+1) for j in range(y,y+d+1)]
            return max(zs)-min(zs) <= tolerance
        rect = next((r for r in options if fits(r)), None)
        if rect is None:
            w, d = options[0][2:]
            raise E.Refuse(f'Largest grid {w} × {d}. Margin {self.margin} needs {size} × {size} flat '
                           f'or {size+2} × {size+2} on a slope. Select more cells or reduce Skin Margin')
        x, y, width, depth = rect
        faces = {cells[i,j] for i in range(x,x+width) for j in range(y,y+depth)}
        verts = {v for f in faces for v in f.verts}
        if any(not v.is_manifold or any(e.is_wire for e in v.link_edges) for v in verts):
            raise E.Refuse('Remove loose edges and split contacts from the selected floor')
        heights = [(m @ v.co).z for v in verts]
        slope = max(heights)-min(heights) > tolerance
        if slope and not self.level:
            raise E.Refuse('The patch slopes. Enable Level Interior to keep the outer border and flatten the middle')
        inner = faces
        for row in range(self.margin + int(slope)):
            border = {v for f in inner for e in f.edges if any(other not in inner for other in e.link_faces)
                      or e.is_boundary for v in e.verts}
            if not border:
                raise E.Refuse('The margin uses the whole floor. Reduce Skin Margin or select more rows')
            if row == 0 and slope:
                if ob.data.users > 1 or ob.data.shape_keys:
                    raise E.Refuse('Use a single-user floor without shape keys before levelling')
                E.require_invertible(ob, 'levelling the floor')
                inv = m.inverted()
                height = median(heights)
                for v in verts - border:
                    point = m @ v.co
                    point.z = height
                    v.co = inv @ point
                bm.normal_update()
                if any((normal @ f.normal).normalized().z < .7 for f in faces):
                    raise E.Refuse('The transition would be too steep. Select a shorter or flatter patch')
            inner = {f for f in inner if not border.intersection(f.verts)}
        if len(inner) < 4 or E.face_component_count(inner) != 1:
            raise E.Refuse('Select a wider floor so the margin leaves one connected room')
        grid = _read_grid(inner, m)
        if len(inner) != max(w*d for _, _, w, d in _rectangles(grid[3])):
            raise E.Refuse('Choose a rectangular patch for the room and its margin')
        if slope:
            tolerance = 1.e-5 * E.tile_of(context, ob)
            twisted = []
            for f in faces - inner:
                a, b, c, d = (m @ v.co for v in f.verts)
                if abs((d-a).dot((b-a).cross(c-a).normalized())) > tolerance:
                    twisted.append(f)
            if twisted:
                _split_in_world(bm, twisted, m)
        E.finish(ob, bm, select=inner, preserve_uv=bm.faces)
        spare = f' · {original-len(faces)} faces outside' if original>len(faces) else ''
        self.report({'INFO'}, f'{width} × {depth} grid{spare} · {len(inner)} faces ready. Use Live Room on the Faces with Outer Skin')
        return {'FINISHED'}


def _floor_patch(faces, m, tower=False, walk=3, rise=3):
    grid = _read_grid(faces, m)
    rect = _choose_rectangle(_rectangles(grid[3]), tower, walk, rise)
    return _from_grid(grid, m, rect, tower)


def _from_grid(grid, m, rect, tower):
    faces, normal, reverse, cells, coords = grid
    x0, y0, w, d = rect
    used = faces if len(faces) == w*d else {cells[x0 + i, y0 + j] for i in range(w) for j in range(d)}
    verts = {(i, j, 0.): coords[x0 + i, y0 + j] for i in range(w + 1) for j in range(d + 1)}
    if any(not e.link_faces for v in verts.values() for e in v.link_edges):
        raise E.Refuse('A loose edge touches the floor. Remove that edge or select a smaller patch')
    outside = {v for v in verts.values() if any(f not in used for f in v.link_faces)}
    if any(not v.is_manifold for v in outside):
        raise E.Refuse('The floor touches another surface at a vertex only. Separate that contact first')
    shared = {e: other for f in used for e in f.edges for other in e.link_faces if other not in used}
    frame = 'RIM' if shared else 'FREE'
    floor_z = (m @ verts[0, 0, 0].co).z
    tolerance = (m.to_3x3() @ (verts[1, 0, 0].co - verts[0, 0, 0].co)).length * .0002
    if any((m @ v.co).z > floor_z + tolerance for f in shared.values() for v in f.verts):
        # A platform drops away. A room already has walls going upwards.
        # Adding a second perimeter here would overlap the existing faces.
        frame = 'ROOM'
    elif shared and all((normal @ f.normal).normalized().z > .99999 for f in shared.values()):
        # A single full level connection becomes a wide open arcade.
        for _ in range(4):
            if len(shared) == d and outside == {verts[w, j, 0] for j in range(d + 1)}:
                frame = 'SIDE'
                break
            verts = {(j, w - i, z): v for (i, j, z), v in verts.items()}
            w, d = d, w
    if frame == 'SIDE' and (d < 10 or w < 7):
        frame = 'RIM'
    # Prefer a full three-cell walkway to narrowing one across a short run.
    if frame != 'SIDE' and (d < 10 <= w or (not tower and 9 <= d < 12 <= w)):
        verts = {(j, w - i, z): v for (i, j, z), v in verts.items()}
        w, d = d, w
    patch = Floor(w, d, verts, used, frame, m, len(faces))
    patch.reverse = reverse
    return patch


def _rim(layout, w, d, high, tower, ceiling):
    """Keep the original floor border on the outside of a half-cell wall.

    Only the outer wall (or the doorway sill) touches the neighbouring mesh.
    The room's inner floor, ramps and deck join a distinct line of vertices.
    """
    def inset(p):
        i, j, z = p
        # Window backs stay inside the half-cell wall without a paper-thin reveal.
        x = .5 + i * .7 if i <= 0 else w - .5 + (i - w) * .7 if i >= w else i
        y = .5 if j == 0 else d - .5 if j == d else j
        return (x, y, z)

    result = [(tuple(map(inset, pts)), role) for pts, role in layout]
    edge = ([(x, 0) for x in range(w)] + [(w, y) for y in range(d)]
            + [(w - x, d) for x in range(w)] + [(0, d - y) for y in range(d)])
    top = high + .5 if ceiling else high
    levels = [0, 1, 2] + list(range(4, high, 2)) + [top]
    for k, a in enumerate(edge):
        b = edge[(k + 1) % len(edge)]
        door = a[1] == b[1] == 0 and abs(a[0] + b[0] - w) <= 2
        for lo, hi in zip(levels, levels[1:]):
            if not door or lo >= 2:
                result.append((((*a, lo), (*b, lo), (*b, hi), (*a, hi)), 'wall'))
        if door:
            x = a[0]
            result.append((((x, 0, 0), (x+1, 0, 0), (x+1, .5, 0), (x, .5, 0)), 'floor'))
            result.append((((x, 0, 2), (x, .5, 2), (x+1, .5, 2), (x+1, 0, 2)), 'exterior'))
        if ceiling:
            continue
        outer_a, outer_b = (*a, top), (*b, top)
        inner_a, inner_b = inset(outer_a), inset(outer_b)
        if tower and a[0] in (0, w) and a[1] in (0, d):
            prev = inset((*edge[k - 1], top))
            result.append(((outer_a, inner_b, prev), 'paving'))
            result.append(((outer_a, outer_b, inner_b), 'paving'))
        elif tower and b[0] in (0, w) and b[1] in (0, d):
            result.append(((outer_a, outer_b, inner_a), 'paving'))
        else:
            result.append(((outer_a, outer_b, inner_b, inner_a), 'paving'))
    for x in ((w - 2) // 2, (w + 3) // 2):
        for z in (0, 1):
            jamb = ((x, 0, z), (x, .5, z), (x, .5, z+1), (x, 0, z+1))
            result.append((jamb if x < w / 2 else jamb[::-1], 'wall'))
    if ceiling:
        for x in range(w):
            for y in range(d):
                result.append((((x, y, top), (x+1, y, top), (x+1, y+1, top), (x, y+1, top)), 'exterior'))
    return result


def _existing_floor(verts, keys, role):
    if role == 'floor' and all(p in verts for p in keys):
        return frozenset(verts[p] for p in keys)
    return None


def _minimum(walk, rise, tower):
    gap = 2 * rise if tower else 3
    return 2 * walk + gap, 2 * (walk + rise)


def _size_hint(w, d, width, length, attached, outside=0):
    axes = 'cells across and along the shared edge' if attached else 'cells'
    # A notch or a hole leaves only part of the selected faces in one grid of whole cells
    have = f'The selection holds a {w} × {d} grid of whole cells at most' if outside else f'Selection {w} × {d}'
    missing = []
    if w < width:
        missing.append(f'{width-w} more across')
    if d < length:
        missing.append(f'{length-d} more along the climb')
    return f'{have}. Need {width} × {length} {axes}. Select ' + ' and '.join(missing)


def _fit(op, w, d):
    walk = op.walk
    if op.fit_walk:
        while walk > 2:
            x, y = _minimum(walk, op.rise, op.form == 'TOWER')
            if w >= x and d >= y:
                break
            walk -= 1
    return walk


def _turn_for_climb(op, w, d, frame):
    """Only turn the plan if it makes a requested gallery width possible.

    A single connected side fixes the ascent direction. Tower climbs
    need the same room along both axes.
    """
    if op.form != 'GALLERY' or frame == 'SIDE':
        return False
    for walk in range(op.walk, 1 if op.fit_walk else op.walk - 1, -1):
        width, length = _minimum(walk, op.rise, False)
        if w >= width and d >= length:
            return False
        if d >= width and w >= length:
            return True
    return False


def _turn_position(i, j, w, d, walk, rise, amount, mirror, side):
    """Reuse the ramp rows to widen the inside corner and delay the first rise.

    Keep both ends of the landing fixed. Spread the shorter run across the
    climb so the clearance never comes out of a single short first panel.
    """
    if not amount or not (0 < i < w and 0 < j < d):
        return i, j
    x = w-i if mirror and not side else i
    y = d-j if mirror and side else j
    end = d-walk
    foot = max(walk, end-3*rise)
    if foot <= y < end and x <= walk+1:
        j += (-1 if mirror and side else 1) * amount * (end-y)/(end-foot)
    if x == walk and foot-1 <= y < end:
        i += -amount if mirror and not side else amount
    return i, j


def _plan(op, w, d, attached=False, walk=None):
    return interior(w, d, walk or op.walk, op.rise, op.mirror, op.ceiling, op.form, op.recesses, attached)


def _split_in_world(bm, quads, matrix):
    """Triangulate twisted quads in one operator call, each on the diagonal its world shape gives.

    Blender judges the split in the mesh's own space: on a stretched or mirrored object it cut
    the same world quad the other way. The corners are put in world space for the call only.
    """
    local = {v: v.co.copy() for f in quads for v in f.verts}
    for v in local:
        v.co = matrix @ v.co
    try:
        return bmesh.ops.triangulate(bm, faces=quads, quad_method='BEAUTY')
    finally:
        for v, co in local.items():
            v.co = co


def _build_on_floor(self, context):
    ob, bm, paint, tile = E.start(context)
    if ob.data.users > 1:
        raise E.Refuse('Make the floor single-user before building the upper levels')
    tower = self.form == 'TOWER'
    grid, skipped = _usable_grid(E.selected_faces(bm), ob.matrix_world)
    rect = _choose_rectangle(_rectangles(grid[3]), tower, self.walk, self.rise)
    patch = _from_grid(grid, ob.matrix_world, rect, tower)
    patch.selected += skipped
    w, d, verts, faces = patch.w, patch.d, patch.verts, patch.faces
    frame = 'ROOM' if self.walk_only else patch.frame
    turned = _turn_for_climb(self, w, d, frame)
    if turned:
        # Only the logical indices turn. Keep the original positions and
        # the links to the grid, including moved corners and the outer rim.
        verts = {(j, w - i, z): v for (i, j, z), v in verts.items()}
        patch.points = {(j, w - i): p for (i, j), p in patch.points.items()}
        w, d = d, w
        patch.w, patch.d = w, d
        patch.dx, patch.dy = patch.dy, patch.dx
    walk = _fit(self, w, d)
    need = _minimum(walk, self.rise, tower)
    if w < need[0] or d < need[1]:
        raise E.Refuse(_size_hint(w, d, *need, frame == 'SIDE', patch.selected - w * d))
    if frame == 'ROOM':
        # On a small scaled grid allow enough space for the level's seam tolerance.
        gap = max(self.setback, .03 * tile / min(patch.dx, patch.dy))
        if gap > .5:
            raise E.Refuse('The floor cells are tiny compared with Level Units. Increase the cell size or reduce Tile Size')
        layout = interior(w, d, walk, self.rise, self.mirror, form=self.form, room_gap=gap)
    else:
        layout = _plan(self, w, d, frame == 'SIDE', walk)
    if frame == 'RIM':
        layout = _rim(layout, w, d, self.rise * (2 if tower else 1) + 3, tower, self.ceiling)
    amount = self.turn_space if not tower else 0.
    if amount:
        # Map from the original grid once. Reuse existing floor vertices
        # by key so no duplicate edges are left under the ramp.
        def shifted(i, j, z):
            x, y = _turn_position(i, j, w, d, walk, self.rise, amount, self.mirror, frame == 'SIDE')
            return patch.position(x, y, z)
        inv = ob.matrix_world.inverted()
        for (i, j, z), vertex in verts.items():
            if _turn_position(i, j, w, d, walk, self.rise, amount, self.mirror, frame == 'SIDE') != (i, j):
                vertex.co = inv @ shifted(i, j, z)
        bm.normal_update()
    else:
        shifted = patch.position
    if patch.reverse:
        if not self.face_inward:
            raise E.Refuse('The floor points down. Enable Face Room Inward to turn the shell together')
        bmesh.ops.reverse_faces(bm, faces=list(patch.reverse), flip_multires=True)
    ground = {_existing_floor(verts, keys, role) for keys, role in layout}
    kept = {frozenset(f.verts) for f in faces} & ground
    old = [f for f in faces if frozenset(f.verts) not in kept]
    wires = {e for f in old for e in f.edges}
    if old:
        bmesh.ops.delete(bm, geom=old, context='FACES_ONLY')
    m = ob.matrix_world
    inv = m.inverted()
    mirrored = m.to_3x3().determinant() < 0
    flat = 1.e-4 * min(patch.dx, patch.dy)
    landing = self.rise * (2 if tower else 1)
    selected, twisted, walkway = [], [], set()
    for keys, role in layout:
        if _existing_floor(verts, keys, role) in kept:
            continue
        for k in keys:
            if k not in verts:
                verts[k] = bm.verts.new(inv @ shifted(*k))
        points = [verts[k] for k in keys]
        if mirrored:
            points.reverse()
        face = paint.face(points, 'rock' if role == 'wall' else role, light=1.)
        if face is None:
            raise E.Refuse('The new room overlaps an existing face')
        face.normal_update()
        paint.project_uvs(face)
        # Moved corners can twist a ramp or a sloping soffit. Preserve planar quads.
        if len(points) == 4:
            a, b, c, e = (m @ v.co for v in points)
            if abs((b - a).cross(c - a).normalized().dot(e - a)) > flat:
                # Split below in one operator call: each call costs the whole mesh on a large level
                twisted.append(face)
                if role == 'paving':
                    walkway.add(face)
                continue
        if role == 'paving' and max(p[2] for p in keys) <= landing:
            selected.append(face)
    if twisted:
        split = _split_in_world(bm, twisted, m)
        # Every triangle maps to the quad it came from, the quad's own face included
        selected.extend(tri for tri, quad in split['face_map'].items() if quad in walkway)
    loose = [e for e in wires if e.is_valid and not e.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context='EDGES')
    E.finish(ob, bm, select=selected)
    E.record(ob, 'upper_room', self)
    extra = patch.selected - w * d
    note = f' · {extra} faces left outside' if extra else ''
    if turned:
        note += ' · Climb turned 90° to fit'
    if amount:
        note += f' · Turn Space {amount:.2f} cells'
    camera = ' · Check camera at turns' if walk == 2 else ''
    label = 'Ramp and deck only' if self.walk_only and patch.frame != 'ROOM' else _FRAME[frame]
    self._result_note = f'{label} · {w} × {d} · Walkway {walk} cells{note}{camera}'
    return {'FINISHED'}


_FRAME = {'ROOM': 'Keep existing walls', 'FREE': 'Separate floor', 'SIDE': 'Open along the shared side', 'RIM': 'Walls inside the rim'}


class PS1_OT_upper_room(bpy.types.Operator):
    """Build an Upper Gallery or Tower Interior with walkable ramps. Start at the cursor or select connected floor quads. Inside existing walls this builds just the walk. A raised top keeps its step faces. The room fits inside uneven outlines"""
    bl_idname = 'ps1.upper_room'
    bl_label = 'Upper Levels from Floor / Upper Gallery / Tower Interior'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True
    geometry_fault_hint = ('Leave room above the floor and around the ramp. Try Ramp and Deck Only '
                           'or increase Wall Gap for existing walls')

    form: EnumProperty(name='Layout', items=[
        ('GALLERY', 'Upper Gallery', 'One climb to a U-shaped walk'),
        ('TOWER', 'Tower Interior', 'Two climbs around a faceted shaft and an upper balcony above the entrance')],
        default='GALLERY', options={'SKIP_SAVE'})
    recesses: BoolProperty(name='Window Recesses', default=True,
                           description='Set back separate panels along the upper tower wall. Keeps the wall closed')
    width: IntProperty(name='Width (tiles)', default=12, min=8, max=32, description='Size across the entrance')
    length: IntProperty(name='Length (tiles)', default=12, min=10, max=32, description='Size along the approach ramp')
    face_inward: BoolProperty(name='Face Room Inward', default=True, options={'SKIP_SAVE'},
                              description='Reverse the downward floor and its connected upright box walls together. '
                                          'Positions stay fixed')
    walk_only: BoolProperty(name='Ramp and Deck Only', default=False, options={'SKIP_SAVE'},
                            description='Leave the surrounding space open. Use for separate walls or a floor inside a larger room')
    setback: FloatProperty(name='Wall Gap (cells)', default=.125, min=.05, max=.5, precision=3,
                           description='Clearance from the edge of the selected floor. The ramp joins the floor directly')
    fit_walk: BoolProperty(name='Fit Walkway to Floor', default=True,
                           description='Try each wing of a stepped floor at full width first. Allow narrowing to two cells if needed')
    walk: IntProperty(name='Walkway Width (tiles)', default=3, min=2, max=4,
                      description='Width of the ramp and upper landing. Three tiles give the camera room to turn')
    rise: IntProperty(name='Rise (tiles)', default=3, min=3, max=5,
                      description='Height per climb. A tower climbs twice. On a selected floor one unit of rise uses the shorter cell edge')
    turn_space: FloatProperty(name='Turn Space (cells)', default=0., min=0., max=.4, step=5,
                              description='Upper Gallery in Edit Mode. Slide interior floor points to widen the ramp entrance and leave more space before the climb. Zero keeps the original grid')
    mirror: BoolProperty(name='Climb on Right', default=False, description='Start the climb to the right of the entrance')
    ceiling: BoolProperty(name='Ceiling', default=False, description='Close the top with a flat, tiled ceiling')
    rebuild: contract.rebuild_prop()

    @classmethod
    def poll(cls, context):
        if context.mode == 'EDIT_MESH':
            return E.edit_poll(context, cls)
        return context.mode == 'OBJECT'

    def invoke(self, context, event):
        if context.mode == 'EDIT_MESH':
            ob = context.edit_object
            try:
                # The Edit Mode wrapper owns the BMFace references during both previews.
                bm = bmesh.from_edit_mesh(ob.data)
                faces = E.selected_faces(bm)
                tile = E.tile_of(context, ob)
                # Keep numbers only. The layout menu can switch between two
                # differently sized usable areas in an irregular selection.
                m = ob.matrix_world
                grid, skipped = _usable_grid(faces, m)
                options = _rectangles(grid[3])
                previews, measured = {}, {}
                for form in ('GALLERY', 'TOWER'):
                    tower = form == 'TOWER'
                    for walk in range(2, 5):
                        for rise in range(3, 6):
                            rect = _choose_rectangle(options, tower, walk, rise)
                            w, d = rect[2:]
                            # Only short galleries prefer a different entrance.
                            key = rect, not tower and 9 <= d < 12 <= w
                            if key not in measured:
                                try:
                                    patch = _from_grid(grid, m, rect, tower)
                                except E.Refuse as exc:
                                    measured[key] = str(exc)
                                else:
                                    measured[key] = (patch.w, patch.d, patch.frame,
                                                     patch.selected + skipped - len(patch.faces),
                                                     patch.dx, patch.dy, tile, len(patch.reverse))
                            previews[form, walk, rise] = measured[key]
                if all(isinstance(p, str) for p in previews.values()):
                    raise E.Refuse(next(iter(previews.values())))
            except E.Refuse as exc:
                self.report({'WARNING'}, str(exc))
                return {'CANCELLED'}
            self._previews = previews
        if context.mode == 'EDIT_MESH' or not self.properties.is_property_set('form'):
            return context.window_manager.invoke_props_dialog(self, width=370)
        return self.execute(context)

    def draw(self, context):
        self.layout.label(text='PS1 Tools ' + '.'.join(map(str, core().VERSION)))
        self.layout.prop(self, 'form')
        patch = None
        if context.mode == 'EDIT_MESH':
            patch = getattr(self, '_previews', {}).get((self.form, self.walk, self.rise))
            if isinstance(patch, str):
                self.layout.label(text=patch, icon='ERROR')
                patch = None
        inside = context.mode == 'EDIT_MESH' and ((patch and patch[2] == 'ROOM') or getattr(self, 'walk_only', False))
        if context.mode == 'EDIT_MESH':
            if patch:
                w, d, frame, outside, dx, dy, tile, reversed_count = patch
                if _turn_for_climb(self, w, d, 'ROOM' if inside else frame):
                    w, d, dx, dy = d, w, dy, dx
                    patch = (w, d, frame)
                    self.layout.label(text='Climb turns 90° to fit this floor', icon='INFO')
                label = 'Ramp and deck only' if inside and frame != 'ROOM' else _FRAME[frame]
                self.layout.label(text=f'{label} · {w} × {d} faces')
                if reversed_count:
                    self.layout.label(text=f'Floor faces down · Flip {reversed_count} faces together', icon='INFO')
                    self.layout.prop(self, 'face_inward')
                if outside:
                    self.layout.label(text=f'{outside} faces outside the room stay in place', icon='INFO')
                self.layout.label(text=f'Cell {dx:.4g} × {dy:.4g}   ·   Level tile {tile:.4g}')
                self.layout.label(text=f'Height per climb {min(dx, dy) * self.rise:.4g} Blender units')
                if frame == 'ROOM':
                    self.layout.label(text='Adds the ramp and deck inside your walls.')
            if not patch or patch[2] != 'ROOM':
                self.layout.prop(self, 'walk_only')
            if inside or not patch:
                self.layout.prop(self, 'setback')
            self.layout.prop(self, 'fit_walk')
        if context.mode == 'OBJECT':
            self.layout.prop(self, 'width')
            self.layout.prop(self, 'length')
        units = 'cells' if context.mode == 'EDIT_MESH' else 'tiles'
        self.layout.prop(self, 'walk', text=f'Walkway Width ({units})')
        self.layout.prop(self, 'rise', text=f'Rise ({units})')
        self.layout.prop(self, 'mirror')
        if context.mode == 'EDIT_MESH' and self.form == 'GALLERY':
            self.layout.prop(self, 'turn_space')
            self.layout.label(text='For a tight entry, try 0.25. The outside edge stays fixed.')
        if not inside:
            self.layout.prop(self, 'ceiling')
        tower = self.form == 'TOWER'
        if tower and not inside:
            self.layout.prop(self, 'recesses')
        walk = _fit(self, *patch[:2]) if patch else self.walk
        w, d = _minimum(walk, self.rise, tower)
        if patch and (patch[0] < w or patch[1] < d):
            self.layout.label(text=f'Needs at least {w} × {d} {units}', icon='ERROR')
            self.layout.label(text=f'Add {max(0,w-patch[0])} across and {max(0,d-patch[1])} along the climb')
        elif walk == 2:
            self.layout.label(text=f'Walkway 2 {units} · Check camera at turns', icon='INFO')
        elif patch or context.mode == 'OBJECT':
            self.layout.label(text=f'Minimum grid {w} × {d} {units}')

    @E.guarded
    def _edit(self, context):
        return _build_on_floor(self, context)

    def execute(self, context):
        if context.mode == 'EDIT_MESH':
            result = self._edit(context)
            if result == {'FINISHED'}:
                self.report({'INFO'}, self._result_note)
            return result
        try:
            layout = _plan(self, self.width, self.length)
            label = 'Tower Interior' if self.form == 'TOWER' else 'Upper Gallery'
            ob = _object_mesh(context, self, layout, label)
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f'{ob.name} · Tab edits the mesh. F9 changes the layout')
        return {'FINISHED'}


def _band(faces, m, tile):
    """Order a single row of upright wall quads along the direction of its front."""
    normals = E.normal_matrix(m)
    why = 'Select one connected horizontal row of upright wall quads, one face high'
    if not faces:
        raise E.Refuse('Select a horizontal wall row in Face Select mode (3)')
    if any(len(f.verts) != 4 for f in faces):
        raise E.Refuse('Select a row of wall quads. Leave out triangles and caps')
    world = {v: m @ v.co for f in faces for v in f.verts}
    base = min(p.z for p in world.values())
    top = max(p.z for p in world.values())
    if top - base < tile * .1:
        raise E.Refuse('Select upright wall faces at least 0.1 tile high. The top edge sets the balcony height')
    # Follow the top course only if each column can be traced down to
    # the same base through a complete stack of selected upright quads.
    if any(base + tile*.0001 < p.z < top - tile*.0001 for p in world.values()):
        selected = set(faces)
        row = set()
        remaining = set(selected)
        for f in selected:
            if abs((normals @ f.normal).normalized().z) > .001:
                raise E.Refuse('Leave floor and slanted faces out. Select the upright wall row only')
            if sum(abs(world[v].z-top)<tile*.0001 for v in f.verts)==2:
                row.add(f)
        for first in row:
            f = first
            while f in remaining:
                remaining.remove(f)
                bottom_z = min(world[v].z for v in f.verts)
                if abs(bottom_z-base)<tile*.0001:
                    break
                lower = [other for edge in f.edges if all(abs(world[v].z-bottom_z)<tile*.0001 for v in edge.verts)
                         for other in edge.link_faces if other in remaining]
                if len(lower)!=1:
                    raise E.Refuse('The selected wall rows are uneven. Select just the top row across the whole run')
                f = lower[0]
        if not row or remaining:
            raise E.Refuse('The wall rows end at different heights. Select one complete row')
        faces = [f for f in faces if f in row]
        base = min(world[v].z for f in faces for v in f.verts)
    follow, previous, bottom = {}, {}, {}
    for f in faces:
        normal = (normals @ f.normal).normalized()
        if abs(normal.z) > .001 or normal.length < .99:
            raise E.Refuse('Select upright wall faces. Keep floor, ceiling and slanted faces outside the row')
        lo = [v for v in f.verts if abs(world[v].z - base) < tile * .0001]
        hi = [v for v in f.verts if abs(world[v].z - top) < tile * .0001]
        if len(lo) != 2 or len(hi) != 2:
            raise E.Refuse(why)
        for v in hi:
            below = next((b for b in lo if (world[b].xy - world[v].xy).length < tile * .0001), None)
            if below is None or bottom.setdefault(v, below) != below:
                raise E.Refuse(why)
        a, b = hi
        if (world[b] - world[a]).cross(E.UP).dot(normal) < 0:
            a, b = b, a
        if a in follow or b in previous or (world[b] - world[a]).length < .05 * tile:
            raise E.Refuse(why)
        follow[a], previous[b] = b, a
    starts = [v for v in follow if v not in previous]
    loop = not starts
    start = starts[0] if starts else min(follow, key=lambda v: v.index)
    run = [start]
    while run[-1] in follow and len(run) <= len(faces):
        run.append(follow[run[-1]])
        if run[-1] == start:
            break
    if len(run) != len(faces) + 1 or (loop and run[-1] != start):
        raise E.Refuse('The wall row has a gap or extra section. Select one continuous run or a complete loop')
    if loop:
        run.pop()
    return faces, run, [bottom[v] for v in run], loop, top - base


def fits_selection(faces, matrix, tile, wall=False):
    # Smart Build reuses the non-mutating checks. Only inspect a floor large
    # enough for the narrowest gallery, without constructing the room here.
    try:
        if wall:
            _band(faces, matrix, tile)
            return True
        if len(faces) >= 70:
            grid, _ = _usable_grid(faces, matrix)
            rect = _choose_rectangle(_rectangles(grid[3]), False, 3, 3)
            patch = _from_grid(grid, matrix, rect, False)
            return patch.w >= 7 and patch.d >= 10
    except E.Refuse:
        pass
    return False


def _offsets(points, loop):
    """Spread the mitre along the entire straight run, avoiding pinched end panels."""
    n = len(points)
    dirs = [(points[(i + 1) % n] - points[i]).cross(E.UP).normalized() for i in range(n if loop else n - 1)]
    turns = {}
    for i in range(n):
        if not loop and i in (0, n - 1):
            turns[i] = dirs[0 if i == 0 else -1]
            continue
        a, b = dirs[i - 1], dirs[i]
        cos = a.dot(b)
        if cos < -.85:
            raise E.Refuse('That turn doubles back. Open the bend or select a shorter wall run')
        if cos < .99999:
            turns[i] = (a + b) / (1. + cos)
    if len(turns) < 2:
        raise E.Refuse('Choose a wall with separate endpoints or a complete room outline')
    ends = sorted(turns)
    if loop:
        ends.append(ends[0] + n)
    for i, j in zip(ends, ends[1:]):
        a, b = points[i % n], points[j % n]
        if (a - b).length < 1e-8:
            raise E.Refuse('Two corners coincide. Separate them before building the balcony')
        for k in range(i + 1, j):
            progress = (points[k % n] - a).length / (b - a).length
            turns[k % n] = turns[i % n].lerp(turns[j % n], progress)
    return [turns[i] for i in range(n)]


def _short_of_corners(faces, high, low, matrix, tile):
    """(faces, high, low, ends held) for an open run, held one panel short of an inside corner at either end.

    A run along one wall of a room, corner to corner, ended against the next wall: its end cap lay
    on that wall (or ran into a sharper corner's) and the result check refused the balcony. An end
    is against the next wall when an unselected face on the end's upright edge runs in front of
    the run and turns beyond the end cap's plane by less than about a degree: a right angle or
    sharper. Its direction decides, not how far its centre stands beyond the plane, so the same
    angle is held whatever the face's width. A gentle inward bend stays in the run.
    """
    normals = E.normal_matrix(matrix)
    faces = list(faces)
    chosen = set(faces)
    held = 0
    for end in (0, -1):
        if len(high) < 3:
            break
        k, other = (0, 1) if end == 0 else (len(high) - 1, len(high) - 2)
        p = matrix @ high[k].co
        outward = (p - matrix @ high[other].co).normalized()
        panel = next(f for f in faces if high[k] in f.verts and high[other] in f.verts)
        front = (normals @ panel.normal).normalized()
        edge = E.edge_between(high[k], low[k])
        for f in (edge.link_faces if edge is not None else ()):
            if f in chosen:
                continue
            way = matrix @ f.calc_center_median() - p
            way.z = 0.
            if way.length < 1e-6 * tile:
                continue
            way.normalize()
            # in front of the run, and beyond the end cap's plane by less than 1.15 degrees (sin 0.02: what a
            # one-tile face's centre 0.01 tile beyond it measured before)
            if way.dot(front) > .1 and way.dot(outward) < .02:
                faces.remove(panel)
                chosen.discard(panel)
                high, low = (high[1:], low[1:]) if end == 0 else (high[:-1], low[:-1])
                held += 1
                break
    return faces, high, low, held


def _unfolded_depth(points, vectors, factors, indices, tile):
    """The deepest Depth (tiles) that keeps every front panel at least 0.12 tile long along the wall (inf if none folds).

    Each front corner moves out along its mitre by Depth x tile x its rock factor, so each panel's
    length along the wall changes linearly with Depth. 0 when a selected face is itself narrower
    than 0.12 tile: no Depth keeps its front whole.
    """
    n = len(points)
    if any((points[(i + 1) % n] - points[i]).length < .12 * tile for i in indices):
        return 0.
    deepest = math.inf
    for i in indices:
        j = (i + 1) % n
        along = (points[j] - points[i]).normalized()
        shrink = (vectors[i] * factors[i] - vectors[j] * factors[j]).dot(along) * tile
        if shrink > 0:
            deepest = min(deepest, ((points[j] - points[i]).dot(along) - .12 * tile) / shrink)
    return deepest


def _floor_at_foot(faces, low, loop, matrix):
    """True when a floor (a face facing up) meets the foot of the run on its open side: a level underside lies on it."""
    normals = E.normal_matrix(matrix)
    chosen = set(faces)
    n = len(low)
    for i in range(n if loop else n - 1):
        a, b = low[i], low[(i + 1) % n]
        edge = E.edge_between(a, b)
        front = (matrix @ b.co - matrix @ a.co).cross(E.UP)
        for f in (edge.link_faces if edge is not None else ()):
            if (f not in chosen and (normals @ f.normal).normalized().z > .99
                    and (matrix @ f.calc_center_median() - matrix @ a.co).dot(front) > 0):
                return True
    return False


class PS1_OT_wall_balcony(bpy.types.Operator):
    """Build a balcony or cliff shelf from a row of wall faces. Select a horizontal row of upright quads. Complete stacked rows use the top row"""
    bl_idname = 'ps1.wall_balcony'
    bl_label = 'Balcony from Wall Faces'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True
    geometry_fault_hint = ('If an end of the run stands against another wall, stop the run short of the corner or '
                           'select the row round it; if the balcony runs into something below or in front of it, '
                           'reduce Depth or Front Thickness')

    profile: EnumProperty(name='Profile', items=[
        ('PLAIN', 'Balcony', 'A level walk with an adjustable sloping underside'),
        ('TRIM', 'Banded Balcony', 'A stone lip above a recessed lower course'),
        ('ROCK', 'Cliff Shelf', 'Vary the front edge at existing columns and keep the tread flat')],
        default='PLAIN', options={'SKIP_SAVE'})
    variation: FloatProperty(name='Rock Variation', subtype='FACTOR', default=.18, min=0., max=.35,
                             description='Vary the reach of each column without moving the original wall edge')
    seed: IntProperty(name='Rock Seed', min=0, max=10000, default=1,
                      description='A repeatable silhouette for this shelf')
    depth: FloatProperty(name='Depth (tiles)', default=1.5, min=.25, max=8.,
                         description='Projection from the wall along its visible side')
    lip: FloatProperty(name='Front Thickness', subtype='FACTOR', default=.5, min=.2, max=1.,
                       description='Fraction of the original wall band visible at the front. One gives a level underside')
    rows: IntProperty(name='Rows Across', default=0, min=0, max=8,
                      description='Zero fits about one tile per face. Rows are limited to keep each division at least 0.08 tile deep')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def invoke(self, context, event):
        if not self.properties.is_property_set('profile'):
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def draw(self, context):
        self.layout.prop(self, 'profile')
        self.layout.prop(self, 'depth')
        if self.profile == 'ROCK':
            self.layout.prop(self, 'variation')
            self.layout.prop(self, 'seed')
        if self.profile != 'TRIM':
            self.layout.prop(self, 'lip')
        self.layout.prop(self, 'rows')

    def execute(self, context):
        # Hold, don't refuse: a Depth whose front edge would fold at a corner
        # (a run that ends a panel or two past an inside corner, a small room: the commonest refusal in the builder
        # sweep) is held to the deepest that keeps every front panel 0.12 tile long, then to fractions of what was
        # asked while the result check still finds a fault. The report says so
        self._fit_depth, self._folds = None, False

        def tries():
            fit = self._fit_depth
            held = [fit] if fit is not None and .25 <= fit < self.depth else []
            held += [self.depth * f for f in (.75, .5, .25, .125)
                     if .25 <= self.depth * f < (fit if fit is not None else self.depth)]
            for depth in held:
                if not (self._folds or self._guard_faults):
                    return              # refused for something a smaller Depth does not change
                yield {'_depth': depth}

        self._ends_held = 0
        result = E.held_retries(self, context, self._build, tries(), retry_refusals=True, _depth=self.depth)
        if 'FINISHED' in result and self._ends_held:
            self.report({'WARNING'}, f"Held one panel short of the corner at {'both ends' if self._ends_held == 2 else 'one end'}: "
                                     f"an end there would stand against the next wall. Select the whole row round "
                                     f"the room for a balcony that turns its corners")
        if 'FINISHED' in result and self._depth < self.depth:
            self.report({'WARNING'}, f"Depth held to {E.plural(self._depth, 'tile')} from {self.depth:g}: deeper, "
                                     f"its front would fold at a corner or it would run into the level here")
        return result

    @E.guarded
    def _build(self, context):
        self._folds = False
        depth = self._depth
        ob, bm, paint, t = E.start(context)
        if ob.data.users > 1:
            raise E.Refuse('Make the wall single-user before building a balcony')
        chosen = E.selected_faces(bm)
        faces, high, low, loop, thickness = _band(chosen, ob.matrix_world, t)
        stacked = len(chosen) > len(faces)
        m = ob.matrix_world
        self._ends_held = 0
        if not loop:
            faces, high, low, self._ends_held = _short_of_corners(faces, high, low, m, t)
        inv = m.inverted()
        points = [m @ v.co for v in high]
        vectors = _offsets(points, loop)
        n = len(high)
        count = self.rows or max(1, round(depth))
        indices = range(n if loop else n - 1)
        trim = self.profile == 'TRIM'
        rock = self.profile == 'ROCK'
        lip = .85 if trim else self.lip
        requested = count
        count = min(count, max(1, math.floor(depth/.08 + 1.e-6)))
        if thickness * lip < (.2 if trim else .06) * t:
            raise E.Refuse('This wall row is too low for a Banded Balcony. Select a taller row or use Balcony' if trim
                           else 'The front edge would be too thin. Increase Front Thickness or select a taller row')
        if lip >= 1. and _floor_at_foot(faces, low, loop, m):
            # at any Depth: refused before building, with nothing to hold
            raise E.Refuse('With Front Thickness 1 the level underside would lie on the floor at the foot of this row. '
                           'Lower Front Thickness, or select a higher row')
        rng = Random(self.seed)
        factors = [1 + rng.uniform(-self.variation, self.variation) if rock else 1. for _ in points]
        reaches = [depth * t * f for f in factors]
        edge = [p + v * reach for p, v, reach in zip(points, vectors, reaches)]
        for i in indices:
            j = (i + 1) % n
            if (edge[j] - edge[i]).dot((points[j] - points[i]).normalized()) < t * .12:
                fit = _unfolded_depth(points, vectors, factors, indices, t)
                if fit <= 0:
                    # a face narrower than a front panel may be: no Depth helps, so nothing is retried
                    narrow = min((points[(k + 1) % n] - points[k]).length for k in indices) / t
                    raise E.Refuse(f'A selected face is only {narrow:.2g} tiles wide: a balcony needs faces at least '
                                   f'0.12 tile wide. Select a row without it, or dissolve it into the face beside it')
                self._folds = True
                # to a hundredth below the limit: at the limit the panel is 0.12 tile, which rounding can fold
                self._fit_depth = math.floor((fit - 1e-6) * 100) / 100 if fit < depth else None
                most = (f' (its front stays whole up to {self._fit_depth:g} tiles)'
                        if self._fit_depth and self._fit_depth >= .25 else '')
                raise E.Refuse(f'The balcony front folds at a corner at this depth{most}. Reduce Depth, or select '
                               f'more of the wall past each corner')
        original = {e for f in faces for e in f.edges}
        bmesh.ops.delete(bm, geom=faces, context='FACES_ONLY')
        deck, twisted = [], []

        def panel(verts, normal, role='rock', light=.83):
            f = paint.face(verts, role, light=light)
            if not f:
                raise E.Refuse('The balcony would overlap the wall. Try a different row')
            E.orient_world(f, m, normal)
            paint.project_uvs(f)
            return f

        for step in range(1, count + 1):
            s = step / count
            above = [a.lerp(b, s) for a, b in zip(points, edge)]
            inset = min(.15 * t, .25 * depth * t / count) if trim else 0.
            below = [p - E.UP * (thickness * (1. - s * (1. - lip))) - v * (s * inset)
                     for p, v in zip(above, vectors)]
            rim = [bm.verts.new(inv @ (p - E.UP * thickness * .4)) for p in above] if trim and step == count else []
            hi = [bm.verts.new(inv @ p) for p in above]
            lo = [bm.verts.new(inv @ p) for p in below]
            for i in indices:
                j = (i + 1) % n
                deck.append(panel([high[i], hi[i], hi[j], high[j]], E.UP, 'grass' if rock else 'paving', 1.))
                underside = panel([low[i], low[j], lo[j], lo[i]], -E.UP, 'exterior', .68)
                if rock and lip < 1. and abs(reaches[i] - reaches[j]) > .01 * t:
                    # Only the underside twists when the two rock columns extend different distances.
                    twisted.append(underside)
                if step == count:
                    front = (points[j] - points[i]).cross(E.UP)
                    if rim:
                        panel([lo[i], lo[j], rim[j], rim[i]], front, 'rock', .68)
                        panel([rim[i], rim[j], hi[j], hi[i]], front, 'rock', .94)
                    else:
                        panel([lo[i], lo[j], hi[j], hi[i]], front)
            if not loop:
                for k, other in ((0, 1), (-1, -2)):
                    direction = points[k] - points[other]
                    if rim:
                        panel([low[k], lo[k], rim[k]], direction)
                        panel([low[k], rim[k], hi[k], high[k]], direction)
                    else:
                        panel([low[k], lo[k], hi[k], high[k]], direction)
            high, low = hi, lo
        if twisted:
            _split_in_world(bm, twisted, m)
        loose = [e for e in original if e.is_valid and not e.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context='EDGES')
        E.finish(ob, bm, select=deck)
        E.record(ob, 'wall_balcony', self)
        # said once the result check lets the build stand (held_retries reports it)
        detail = ' Used the top wall row.' if stacked else ''
        if requested != count:
            detail += f' Rows Across held to {count} from {requested} to avoid strips under 0.08 tile.'
        self._said = ({'INFO'}, f'Joined to the wall. {len(deck)} top faces selected.{detail}')
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((PS1_OT_prepare_room_floor, PS1_OT_upper_room, PS1_OT_wall_balcony))
