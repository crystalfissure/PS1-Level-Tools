# SPDX-License-Identifier: GPL-3.0-or-later
"""Steps from Faces: raise successive treads of one floor patch with welded risers and sides.

Split out of edit_faces, which keeps what it shares with Raise Terrace: raise_region, which raises each tread, and
the wall hold (_wall_hold, _at_their_foot) that keeps treads off the walls already there.
"""
import math
from random import Random

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector

from . import edit_common as E
from . import edit_seat
from .edit_faces import MIN_RISE_TILES, _at_their_foot, _refuse_corner_touch, _wall_hold, raise_region

MAX_FACE_RISES = 8
MIN_TREAD_TILES = 0.5


def _steps_axis(heading, angle, points):
    if heading == 'ANGLE':
        return Vector((math.cos(angle), math.sin(angle), 0.0))
    if heading in {'AUTO', 'AUTO_REVERSE'}:
        width = max(p.x for p in points) - min(p.x for p in points)
        length = max(p.y for p in points) - min(p.y for p in points)
        axis = Vector((1.0, 0.0, 0.0)) if width > length else Vector((0.0, 1.0, 0.0))
        return -axis if heading == 'AUTO_REVERSE' else axis
    sign = 1.0 if heading.endswith('+') else -1.0
    return Vector((sign, 0.0, 0.0)) if heading.startswith('X') else Vector((0.0, sign, 0.0))


NO_TREADS = 'The face edges do not make connected treads in this direction'
NO_ROOM = 'Select floor faces with room for two treads'
AXIS_NAMES = {'X+': '+X', 'X-': '−X', 'Y+': '+Y', 'Y-': '−Y'}


def _plan_any_direction(ob, faces, tile, heading, angle, height, rises, variation, seed):
    """Plan in the asked Direction; when the faces do not make treads that way (not connected, or no room for two),
    plan along the other world axes, across first, and return the first that works: (plan, the heading used or
    None when it was the one asked). Rings have no other way round."""
    try:
        return _plan_face_steps(ob, faces, tile, heading, angle, height, rises, variation, seed), None
    except E.Refuse as exc:
        if heading in CENTRE_HEADINGS or not str(exc).startswith((NO_TREADS, NO_ROOM)):
            raise
        first = exc
    origin = faces[0].verts[0].co
    linear = ob.matrix_world.to_3x3()
    asked = _steps_axis(heading, angle, [linear @ (v.co - origin) for f in faces for v in f.verts])
    others = sorted((h for h in AXIS_NAMES if _steps_axis(h, 0.0, []).dot(asked) < 0.99),
                    key=lambda h: (abs(_steps_axis(h, 0.0, []).dot(asked)) > 0.5, h))
    for other in others:
        try:
            return _plan_face_steps(ob, faces, tile, other, angle, height, rises, variation, seed), other
        except E.Refuse:
            continue
    raise first


def _step_fronts(low, high, rises, minimum, variation, seed, wrap=False):
    """Uphill positions of each front at the left, middle and right of the patch. Round a whole ring (`wrap`) the
    right lane is the left one, so the fronts meet where the angle starts again."""
    rng = Random(seed)
    depth = (high - low) / (rises + 1)
    jitter = max(0.0, depth - minimum) * variation
    lanes = []
    for _ in range(3):
        fronts, previous = [], low
        for index in range(1, rises + 1):
            preferred = low + index * depth + rng.uniform(-jitter, jitter)
            latest = high - (rises + 1 - index) * minimum
            previous = min(latest, max(previous + minimum, preferred))
            fronts.append(previous)
        lanes.append(fronts)
    if wrap:
        lanes[2] = lanes[0]
    return list(zip(*lanes))


RING_HEADINGS = {'RINGS_IN', 'RINGS_OUT'}
ROUND_HEADINGS = {'ROUND_CCW', 'ROUND_CW'}
CENTRE_HEADINGS = RING_HEADINGS | ROUND_HEADINGS


def _ring_centre(faces, positions):
    """The plan point the rings go round: a fan's centre in the selection (the vertex the most selected faces meet
    at, five or more), else the middle of the patch. (point, True when it was a fan's centre)."""
    count = {}
    for f in faces:
        for v in f.verts:
            count[v] = count.get(v, 0) + 1
    hub = max(count, key=lambda v: (count[v], -v.index))
    if count[hub] >= 5:
        return positions[hub], True
    weight = [(f.calc_area(), sum((positions[v] for v in f.verts), Vector()) / len(f.verts)) for f in faces]
    total = sum(w for w, _c in weight) or 1.0
    return sum((c * w for w, c in weight), Vector()) / total, False


def _round_centre(faces, positions):
    """The plan point a climb round the centre goes round: a fan's centre in the selection, else the circle that best
    fits the patch's outline (a ring's inner and outer edges, or an arc of them), else the middle of the patch."""
    centre, fan = _ring_centre(faces, positions)
    if fan:
        return centre, True
    selected = set(faces)
    rim = sorted({v for f in faces for e in f.edges for v in e.verts
                  if sum(g in selected for g in e.link_faces) == 1}, key=lambda v: v.index)
    pts = [positions[v].to_2d() for v in rim]
    if len(pts) >= 3:
        # the algebraic circle fit (x² + y² + Dx + Ey + F = 0, least squares), about the patch's middle for precision
        mid = sum(pts, Vector((0.0, 0.0))) / len(pts)
        sxx = sxy = syy = sx = sy = sxz = syz = sz = 0.0
        for p in pts:
            x, y = p.x - mid.x, p.y - mid.y
            z = x * x + y * y
            sxx += x * x
            sxy += x * y
            syy += y * y
            sx += x
            sy += y
            sxz += x * z
            syz += y * z
            sz += z
        n = len(pts)
        from mathutils import Matrix
        A = Matrix(((sxx, sxy, sx), (sxy, syy, sy), (sx, sy, n)))
        if abs(A.determinant()) > 1e-12 * max(1.0, sxx * syy):
            D, E_, _F = A.inverted() @ Vector((-sxz, -syz, -sz))
            fit = Vector((mid.x - D / 2, mid.y - E_ / 2))
            span = max((p - mid).length for p in pts)
            if (fit - mid).length < 4 * span:
                return Vector((fit.x, fit.y, centre.z)), False
    return centre, False


def _centre_inside(faces, positions, centre, tile):
    """True when the point the climb goes round lies on or in the selected patch, seen from above."""
    from mathutils.geometry import intersect_point_tri_2d
    c = centre.to_2d()
    for f in faces:
        pts = [positions[v].to_2d() for v in f.verts]
        if any((p - c).length < 0.05 * tile for p in pts):
            return True
        if any(intersect_point_tri_2d(c, pts[0], pts[i], pts[i + 1]) for i in range(1, len(pts) - 1)):
            return True
    return False


def _round_frame(faces, flat):
    """How a patch goes round the centre: (the angle its climb starts from, True when it goes all the way round).
    Each face covers the angles between its corners, seen from the centre; a part ring starts at the end of the widest
    angle no face covers (a ring with a slice left out starts beside the slice, though the slice's two edges are still
    there), a whole ring at 0."""
    spans = []
    for f in faces:
        c = sum((flat[v] for v in f.verts), Vector((0.0, 0.0))) / len(f.verts)
        base = math.atan2(c.y, c.x)
        offs = [(math.atan2(flat[v].y, flat[v].x) - base + math.pi) % math.tau - math.pi for v in f.verts]
        start = (base + min(offs)) % math.tau
        spans.append((start, start + max(offs) - min(offs)))
    spans.sort()
    spans += [(a + math.tau, b + math.tau) for a, b in spans]
    gap, origin = 0.0, 0.0
    reach = spans[0][1]
    for a, b in spans[1:]:
        if a > spans[0][0] + math.tau:
            break
        if a - reach > gap:
            gap, origin = a - reach, a % math.tau
        reach = max(reach, b)
    if spans[0][0] + math.tau - reach > gap:
        gap, origin = spans[0][0] + math.tau - reach, spans[0][0]
    return origin, gap < 1e-3


def _ring_frame(positions, centre, inward):
    """Distance from the centre (negated when the steps climb toward it) and the angle round it, measured from the
    widest gap in the patch's angles so a part ring has one unbroken span. Also whether the patch goes all the way
    round (its widest gap under 60 degrees)."""
    flat = {v: (p - centre).to_2d() for v, p in positions.items()}
    angles = sorted(math.atan2(d.y, d.x) for d in flat.values() if d.length > 1e-9)
    gaps = [((angles[(i + 1) % len(angles)] - a) % math.tau, a) for i, a in enumerate(angles)] if angles else []
    gap, start = max(gaps) if gaps else (math.tau, 0.0)
    wrap = gap < math.radians(60)
    origin = start + gap if not wrap else 0.0
    sign = -1.0 if inward else 1.0
    along = {v: sign * d.length for v, d in flat.items()}

    def angle_of(d):
        return (math.atan2(d.y, d.x) - origin) % math.tau if d.length > 1e-9 else None
    return along, angle_of, wrap


def _plan_face_steps(ob, faces, tile, heading, angle, height, rises, variation, seed):
    """Which faces each tread takes. Returns a plan: bands (lowest first), the Variation used, the fronts at three
    lanes, and how to find a vertex's place (`along`, `lateral`) and which way it moves uphill in world plan
    (`uphill`), for Reshape Fronts."""
    if E.face_component_count(faces) != 1:
        raise E.Refuse('Select one connected patch of floor faces')
    matrix = ob.matrix_world
    linear, normal = matrix.to_3x3(), E.normal_matrix(matrix)
    origin = faces[0].verts[0].co
    positions = {v: linear @ (v.co - origin) for f in faces for v in f.verts}
    points = list(positions.values())
    # a floor, not a wall: faces facing up at least half way (no steeper than 60 degrees). The patch need not be level:
    # a ported level's floor is rarely flat to a hundredth of a tile (a plaza falling away from its centre), and each
    # band is raised by its step, so the treads keep the floor's own shape
    steep = sum((normal @ f.normal).normalized().z < 0.5 for f in faces)
    if steep:
        raise E.Refuse(f'{E.plural(steep, "selected face")} {"is a wall or steeper" if steep == 1 else "are walls or steeper"} '
                       f'than 60 degrees: Steps from Faces raises floor faces. Leave the walls out of the selection')

    wrap, hub, round_ = False, None, heading in ROUND_HEADINGS
    face_along = None
    if round_:
        # Round the Centre: the climb goes round the centre, tread after tread, each a slice of
        # the ring; along is arc length at the ring's middle radius, across is the distance from the centre
        centre, hub = _round_centre(faces, positions)
        if _centre_inside(faces, positions, centre, tile):
            raise E.Refuse('Round the Centre climbs round a ring: the point it goes round lies inside the selection. '
                           'Select a ring of faces round a middle left out (a plaza\'s rim, the floor round a tower), '
                           'or part of one')
        flat = {v: (p - centre).to_2d() for v, p in positions.items()}
        origin, wrap = _round_frame(faces, flat)

        def angle_of(d):
            return (math.atan2(d.y, d.x) - origin) % math.tau if d.length > 1e-9 else None
        radii = sorted(d.length for d in flat.values())
        middle = radii[len(radii) // 2]
        turn = 1.0 if heading == 'ROUND_CCW' else -1.0
        along = {v: turn * angle_of(d) * middle for v, d in flat.items()}

        def face_along(face):
            # a face across the angle's start is measured from its own middle, not split across the two ends
            c = sum((flat[v] for v in face.verts), Vector((0.0, 0.0))) / len(face.verts)
            a = angle_of(c)
            if a is None:
                return [along[v] for v in face.verts]
            base = math.atan2(c.y, c.x)
            out = []
            for v in face.verts:
                d = flat[v]
                off = (math.atan2(d.y, d.x) - base + math.pi) % math.tau - math.pi
                out.append(turn * (a + off) * middle)
            return out

        def side_of(p):
            return (p - centre).to_2d().length

        def uphill(p):
            d = (p - centre).to_2d()
            if d.length < 1e-9:
                return None
            d = d.normalized() * turn
            return Vector((-d.y, d.x, 0.0))
    elif heading in RING_HEADINGS:
        centre, hub = _ring_centre(faces, positions)
        along, angle_of, wrap = _ring_frame(positions, centre, heading == 'RINGS_IN')

        def side_of(p):
            return angle_of((p - centre).to_2d())

        def uphill(p):
            d = (p - centre).to_2d()
            if d.length < 1e-9:
                return None
            d = d.normalized()
            d = -d if heading == 'RINGS_IN' else d
            return Vector((d.x, d.y, 0.0))
    else:
        axis = _steps_axis(heading, angle, points)
        across = Vector((-axis.y, axis.x, 0.0))
        along = {v: p.dot(axis) for v, p in positions.items()}

        def side_of(p):
            return p.dot(across)

        def uphill(_p):
            return axis
    sides = [side_of(p) for p in points]
    sides = [x for x in sides if x is not None]
    left, right = (0.0, math.tau) if wrap and not round_ else (min(sides), max(sides))
    if round_ and wrap:
        low, high = (0.0, math.tau * middle) if turn > 0 else (-math.tau * middle, 0.0)
    else:
        low, high = min(along.values()), max(along.values())
    minimum = MIN_TREAD_TILES * tile
    max_rises = min(rises, len(faces) - 1, int((high - low + tile * 1e-6) / minimum) - 1,
                    int(height / MIN_RISE_TILES))
    if max_rises < 1:
        raise E.Refuse('Select floor faces with room for two treads at least half a tile deep along the rise')

    def lateral(p):
        """(lane, fraction) across the patch at a plan point."""
        side = side_of(p)
        if side is None:
            return 0, 0.5
        x = min(2.0, max(0.0, 2.0 * (side - left) / max(right - left, 1e-9 * tile)))
        lane = 0 if x < 1.0 else 1
        return lane, x - lane

    samples = {}
    for face in faces:
        projected = face_along(face) if face_along else [along[v] for v in face.verts]
        position = sum(projected) / len(projected)
        lane, fraction = lateral(sum((positions[v] for v in face.verts), Vector()) / len(face.verts))
        samples[face] = (position, lane, fraction, min(projected), max(projected))

    selected = set(faces)
    neighbors = [tuple(f for f in edge.link_faces if f in selected)
                 for edge in {edge for face in faces for edge in face.edges}]
    contacts = [pair for pair in neighbors if len(pair) == 2]
    amounts = (variation, variation / 2, 0.0) if variation else (0.0,)
    for count in range(max_rises, 0, -1):
        for amount in amounts:
            fronts = _step_fronts(low, high, count, minimum, amount, seed, wrap and not round_)
            bands = [[] for _ in range(count + 1)]
            level = {}
            for face, (position, lane, fraction, _lo, _hi) in samples.items():
                band = sum(position >= front[lane] + (front[lane + 1] - front[lane]) * fraction for front in fronts)
                bands[band].append(face)
                level[face] = band
            # round a whole ring the last tread meets the first: one riser the flight's whole height there
            if any(abs(level[a] - level[b]) > 1 and not (round_ and wrap and {level[a], level[b]} == {0, count})
                   for a, b in contacts):
                continue
            # every tread one piece, deep enough; the lowest stays where it is, so it may be in pieces (the floor
            # left either side of a dais)
            if all(band and (index == 0 or E.face_component_count(band) == 1)
                   and max(samples[f][4] for f in band) - min(samples[f][3] for f in band) >= minimum - 1e-6 * tile
                   for index, band in enumerate(bands)):
                return dict(bands=bands, amount=amount, fronts=fronts, along=along, level=level,
                            place=lambda v: positions[v], lateral=lateral, uphill=uphill, hub=hub, wrap=wrap,
                            round=round_)
    raise E.Refuse('The face edges do not make connected treads in this direction. Change Direction or subdivide the patch')


def _reshape_fronts(ob, faces, plan, tile):
    """Move each vertex inside the patch that lies between two treads onto the planned front there, along the climb:
    the treads keep the faces they have, but the fronts no longer follow the old edges (a stepped plaza's fronts wave
    with the Variation instead of keeping the floor's rings). A vertex moves at most 0.4 of its shortest edge, and
    less (or not at all) where a face round it would fold or go thin (E.nudge_unfolded). Returns how many vertices
    moved."""
    level, fronts, along = plan['level'], plan['fronts'], plan['along']
    selected = set(faces)
    inv = ob.matrix_world.to_3x3().inverted_safe()
    M = ob.matrix_world
    moved = 0
    verts = sorted({v for f in faces for v in f.verts}, key=lambda v: v.index)
    for v in verts:
        around = v.link_faces
        if any(f not in selected for f in around) or v.is_boundary:
            continue                                    # on the patch's outline: the faces outside keep their shape
        bands = sorted({level[f] for f in around})
        if len(bands) != 2 or bands[1] != bands[0] + 1:
            continue
        p = plan['place'](v)
        direction = plan['uphill'](p)
        if direction is None:
            continue
        lane, fraction = plan['lateral'](p)
        front = fronts[bands[0]]
        target = front[lane] + (front[lane + 1] - front[lane]) * fraction
        delta = target - along[v]
        reach = 0.4 * min(((M @ e.verts[0].co) - (M @ e.verts[1].co)).length for e in v.link_edges)
        delta = max(-reach, min(reach, delta))
        if abs(delta) < 1e-4 * tile:
            continue
        if E.nudge_unfolded(v, direction * delta, around, M, inv):
            moved += 1
    return moved


def _no_corner_touch(bands):
    """Treads with faces held down (the wall hold) can leave a raised set whose faces meet at a corner only: a held
    face and a raised one on each diagonal round a vertex, and four wall faces would stand on the one upright edge
    there (a plaza with a lobe). Hold the lowest raised face at such a corner too, until
    no pass raises faces that meet at a corner only. Returns the bands, the held faces added to the first."""
    level = {f: k for k, band in enumerate(bands) for f in band}
    order = {f: i for i, f in enumerate(f for band in bands for f in band)}
    for _ in range(sum(len(band) for band in bands[1:])):
        touch = None
        for k in range(1, len(bands)):
            raised = [f for band in bands[k:] for f in band if level[f]]
            touches = E.corner_touches(raised)
            if touches:
                touch = touches[0], raised
                break
        if touch is None:
            break
        v, raised = touch
        drop = min((f for f in raised if v in f.verts), key=lambda f: (level[f], order[f]))
        level[drop] = 0
    return [[f for band in bands for f in band if level[f] == k] for k in range(len(bands))]


def _cheeks(bm, M, walls, tile):
    """One face down each tread's side, not a row for every rise below it. The treads are raised one band at a time,
    so the side wall under the k-th tread was built as k rows; the rows of each side panel are joined into one face,
    the points left between two upright edges are dropped, and a panel that keeps the corner of the riser beside it
    becomes a quad and a triangle (Spyro's cheeks: one quad per tread down to the ground, a triangle per riser, so the
    stepped outline has no T-junction). Risers stay one
    face per column. Returns how many row edges went."""
    nmat = M.to_3x3().inverted_safe().transposed()
    side = {f for f in walls if f.is_valid}
    tol = 1e-3 * tile

    def plane(f):
        n = (nmat @ f.normal).normalized()
        return n, n.dot(M @ f.verts[0].co)

    rows = []
    bm.edges.index_update()
    for e in sorted({e for f in side for e in f.edges}, key=lambda e: e.index):   # mesh order: the same every run
        if len(e.link_faces) != 2 or not all(g in side for g in e.link_faces):
            continue
        a, b = M @ e.verts[0].co, M @ e.verts[1].co
        if abs(a.z - b.z) > tol:
            continue                                    # an upright edge: a column's side
        (n1, d1), (n2, d2) = (plane(g) for g in e.link_faces)
        if n1.dot(n2) > 1 - 1e-6 and abs(d1 - d2) < tol:
            rows.append(e)                              # between two rows of one flat side panel
    if not rows:
        return 0
    near = {v for e in rows for v in e.verts} | {v for f in side for v in f.verts}
    bmesh.ops.dissolve_edges(bm, edges=rows, use_verts=True)
    bm.faces.index_update()
    big = sorted({f for v in near if v.is_valid for f in v.link_faces if len(f.verts) > 4}, key=lambda f: f.index)
    rest = []
    for f in big:
        if not _split_cheek(f, M, tol):
            rest.append(f)
    E.quads_from_ngons(bm, rest)
    return len(rows)


def _split_cheek(face, M, tol):
    """A side panel with one corner partway up a side (the riser's corner): cut from that corner to the top corner
    across, so the panel is a quad down to the floor and a triangle on top (E.split_pentagon). False when the face is
    not that shape."""
    return E.split_pentagon(face, M, tol)


class PS1_OT_steps_from_faces(bpy.types.Operator):
    """Turn a connected patch of floor into treads along its existing face edges, with welded risers and side walls.
A floor that is not level keeps its slope on each tread. Treads that would run into a wall already there are kept off
it: the faces at its foot stay at floor height"""
    bl_idname = 'ps1.steps_from_faces'
    bl_label = 'Steps from Faces'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True
    geometry_fault_hint = 'Try a smaller Total Rise, change Direction, or select a patch clear of the surrounding walls'

    heading: EnumProperty(name='Direction', items=(
        ('AUTO', 'Along Patch', 'Climb along the longer world X or Y span of the selection'),
        ('AUTO_REVERSE', 'Along Patch, Reversed', 'Climb toward the opposite end of the longer span'),
        ('X+', '+X', 'Climb toward world +X'),
        ('X-', '−X', 'Climb toward world −X'),
        ('Y+', '+Y', 'Climb toward world +Y'),
        ('Y-', '−Y', 'Climb toward world −Y'),
        ('ANGLE', 'Angle', 'Climb along a compass angle on the ground plan'),
        ('RINGS_IN', 'Rings, Up to the Centre', 'Ring after ring climbing toward a fan centre in the selection (or the '
                                                'middle of the patch): a stepped dais round a plaza'),
        ('RINGS_OUT', 'Rings, Away from the Centre', 'Ring after ring climbing away from a fan centre in the selection '
                                                     '(or the middle of the patch): a sunken, stepped plaza'),
        ('ROUND_CCW', 'Round the Centre, Anticlockwise', 'Tread after tread climbing anticlockwise round the centre '
                                                        'of a ring of faces (a plaza\'s rim, the floor round a tower), '
                                                        'seen from above. Round a whole ring the last tread meets the '
                                                        'first with one tall riser, where a spiral ends'),
        ('ROUND_CW', 'Round the Centre, Clockwise', 'Tread after tread climbing clockwise round the centre of a ring '
                                                    'of faces, seen from above')),
        default='AUTO')
    angle: FloatProperty(name='Angle', subtype='ANGLE', default=math.pi / 2, min=-math.tau, max=math.tau,
                         description='Direction of the climb: 0° is world +X and 90° is world +Y')
    height: FloatProperty(name='Total Rise (tiles)', step=25, default=1.5, min=MIN_RISE_TILES, max=64.0,
                          description='Height of the last tread above the first, in tiles')
    rises: IntProperty(name='Rises', default=3, min=1, max=MAX_FACE_RISES,
                       description='Number of vertical rises between treads. A short patch may fit fewer')
    rise_by: EnumProperty(name='Rise By', items=(
        ('TOTAL', 'Total', 'Total Rise is the height of the last tread above the floor, shared between the rises'),
        ('EACH', 'Each Step', 'Total Rise is the height of each step: the flight climbs that much per tread')),
        default='TOTAL')
    lift_first: BoolProperty(name='Raise First Tread', default=False,
                             description='Raise the first tread a step too, so the whole selection climbs off the '
                                         'floor around it (a flight up onto a block) instead of starting at floor '
                                         'height')
    variation: FloatProperty(name='Variation', subtype='FACTOR', default=0.6, min=0.0, max=1.0,
                             description='Vary tread depth and the fronts along the available face edges')
    reshape: BoolProperty(name='Reshape Fronts', default=False,
                          description='Move the floor vertices between two treads onto the planned fronts (up to 0.4 '
                                      'of an edge), so the fronts wave with the Variation instead of following the '
                                      'old face edges. The patch keeps its outline and its faces')
    seed: IntProperty(name='Seed', default=0, min=0, max=2**31 - 1,
                      description='Repeat the same variation with the same selection and settings')
    surface: EnumProperty(name='Wall Surface', items=(
        ('rock', 'Rock', 'Use the rock role on risers and side walls'),
        ('paving', 'Paving', 'Use the paving role on risers and side walls')),
        default='rock')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def invoke(self, context, _event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, 'heading')
        if self.heading == 'ANGLE':
            layout.prop(self, 'angle')
        row = layout.row(align=True)
        row.prop(self, 'height', text='Step Height (tiles)' if self.rise_by == 'EACH' else None)
        row.prop(self, 'rise_by', text='')
        for setting in ('rises', 'lift_first', 'variation', 'reshape', 'seed', 'surface'):
            layout.prop(self, setting)

    def execute(self, context):
        """Build; when the treads would leave a fault, which on a real level is nearly always a side wall standing
        on a wall already there (a plaza's rim, an old riser), build again with the faces at the foot of those walls
        left at floor height and say so, instead of only refusing."""
        return E.held_retries(self, context, self._build, [{'_off_walls': True}], _off_walls=False)

    @E.guarded
    def _build(self, context):
        ob, bm, paint, tile = E.start(context)
        faces = E.selected_faces(bm)
        if not faces:
            raise E.Refuse('Select floor faces first (Face Select, 3)')
        _refuse_corner_touch(ob, faces, tile)
        each = self.rise_by == 'EACH'
        try:
            plan, turned = _plan_any_direction(ob, faces, tile, self.heading, self.angle,
                                               self.height * self.rises if each else self.height,
                                               self.rises, self.variation, self.seed)
        except E.Refuse as exc:
            if not str(exc).startswith(NO_ROOM) or self._off_walls:
                raise
            return self._one_step(ob, bm, paint, tile, faces)
        bands, variation = plan['bands'], plan['amount']
        # the total rise asked for: Total Rise itself, or a step's height for each rise the faces made room for
        asked = self.height * (len(bands) - 1) if each else self.height
        kept_off, height, kept_down = 0, asked, []
        if self._off_walls:
            # the same treads, kept off the walls already there: a tread that would rise past the top of the upright
            # wall it runs along lowers the whole flight to fit, when that keeps most of the rise; a face that would
            # stand its side wall on a wall (leaning, short, or met at a corner) stays at floor height with the lowest
            # tread. A tread they emptied goes, and the treads past it rise that much more at once
            count = len(bands) - 1
            height, held = _wall_hold(ob, faces, tile, {f: k for k, band in enumerate(bands) for f in band}, count,
                                      height)
            if not held and height == asked:
                raise E.Refuse('No wall in the way')
            # a lowest raised tread with a third or more of it at a wall (a dais's outer ring against a plaza's rim)
            # stays down whole, so the flight starts a tread later instead of leaving pieces of that tread
            while len(bands) > 2 and 3 * sum(f in held for f in bands[1]) >= len(bands[1]):
                bands = [bands[0] + bands[1]] + bands[2:]
            down = [f for band in bands[1:] for f in band if f in held]
            bands = [bands[0] + down] + [[f for f in band if f not in held] for band in bands[1:]]
            bands = _no_corner_touch(bands)
            bands = [bands[0]] + [band for band in bands[1:] if band]
            for f in bands[0]:
                plan['level'][f] = 0
            first = set(plan['bands'][0])
            kept_down = [f for f in bands[0] if f not in first]
            kept_off = len(kept_down)
            if len(bands) < 2:
                raise E.Refuse('Every tread is at the foot of a wall')
        moved = _reshape_fronts(ob, faces, plan, tile) if self.reshape else 0
        planned = len(bands) - 1
        if self.lift_first:
            # the first tread climbs too: an empty floor band in front of it, one more rise (a step's worth more
            # when each step has its height; the same top when the total is fixed)
            if each:
                height += height / planned
                asked += asked / planned
            down = set(kept_down)
            bands = [kept_down, [f for f in bands[0] if f not in down]] + bands[1:]
            bands = [bands[0]] + [band for band in bands[1:] if band]
        zs = [(ob.matrix_world @ v.co).z for f in faces for v in f.verts]
        uneven = max(zs) - min(zs) > 0.005 * tile
        count = len(bands) - 1
        dz = height * tile / count
        tops = [face for band in bands for face in band]
        start = 0
        walls = []
        for band in bands[:-1]:
            start += len(band)
            # Raise the remaining treads together. At the next height their
            # welded boundary becomes the foot of the next riser and side walls.
            result = raise_region(paint, ob, tops[start:], dz, 0.0, 0.0, 0.0, wall_role=self.surface, rows=1,
                                  keep_top_tint=True, slide=True, steady=True)
            tops[start:] = result['top']
            walls += result['walls']
        _cheeks(bm, ob.matrix_world, walls, tile)
        E.finish(ob, bm, select=tops, preserve_uv=tops)
        E.record(ob, 'steps_from_faces', self)
        notes = [f'{E.plural(count, "rise")} across {len(bands)} treads, {E.plural(height, "tile")} total rise']
        if self.heading in RING_HEADINGS:
            notes[0] += ' round ' + ('the fan centre' if plan['hub'] else 'the middle of the patch')
        elif self.heading in ROUND_HEADINGS:
            notes[0] += ' climbing round ' + ('the fan centre' if plan['hub'] else "the ring's centre")
        if turned:
            notes.append(f'Built climbing {AXIS_NAMES[turned]}: the faces do not make treads in the Direction asked')
        if planned < self.rises:
            notes.append(f'{self.rises} requested. Reduced to fit the face layout and rise')
        if variation < self.variation:
            notes.append('Reduced Variation to fit the face layout')
        if height < asked - 1e-6:
            notes.append(f'Total Rise held to {height:.3g} tiles from {asked:.3g}, so the treads end below the '
                         f'top of the upright wall beside them')
        if kept_off:
            notes.append(f'Kept the treads off the walls already there: {_at_their_foot(kept_off)} at floor height')
        held = len(notes) > 1
        if plan.get('round') and plan['wrap']:
            notes.append(f'Round the whole ring the last tread meets the first with a riser {height:.3g} tiles tall, '
                         f'where a spiral ends (leave a slice out of the selection to stop the climb short of it)')
        if uneven:
            notes.append('The floor was not level, so the treads keep its slope')
        if self.reshape:
            notes.append(f'Reshape Fronts moved {E.plural(moved, "vertex", "vertices")}')
        # each note a sentence of its own, from a capital ("... at the far end. The dais flat: ...")
        self._said = ({'WARNING'} if held else {'INFO'}, '. '.join(n[:1].upper() + n[1:] for n in notes))
        return {'FINISHED'}

    def _one_step(self, ob, bm, paint, tile, faces):
        """The patch has no room for two treads half a tile deep along the climb, in any direction (a single face, a
        strip one tile deep: 41 of 300 sweep cases were refused for it): raise the whole of it one step instead, a
        step of the height the settings give each rise, and say so."""
        step = self.height if self.rise_by == 'EACH' else self.height / max(1, self.rises)
        step = max(step, MIN_RISE_TILES)
        result = raise_region(paint, ob, faces, step * tile, 0.0, 0.0, 0.0, wall_role=self.surface, rows=1,
                              keep_top_tint=True, slide=True, steady=True)
        tops = result['top']
        E.finish(ob, bm, select=tops, preserve_uv=tops)
        E.record(ob, 'steps_from_faces', self)
        self._said = ({'WARNING'}, f'One step of {step:.3g} tiles: the selection has no room for two treads half a '
                                   f'tile deep along the climb in any direction, so it was raised whole (a longer '
                                   f'patch makes a flight; Raise Terrace makes a block of any height)')
        return {'FINISHED'}


PIT_HEADINGS = (
    ('AUTO', 'Along Patch', 'Climb out along the longer world X or Y span of the selection'),
    ('AUTO_REVERSE', 'Along Patch, Reversed', 'Climb out toward the opposite end of the longer span'),
    ('X+', '+X', 'The dais toward world +X'),
    ('X-', '−X', 'The dais toward world −X'),
    ('Y+', '+Y', 'The dais toward world +Y'),
    ('Y-', '−Y', 'The dais toward world −Y'),
    ('ANGLE', 'Angle', 'The dais along a compass angle on the ground plan'))


def _wall_top(wall, M):
    """The height of the top of a wall face and of the wall faces stacked on it (a pit sunk twice is two rows)."""
    top, seen = max((M @ v.co).z for v in wall.verts), {wall}
    for _ in range(64):
        upper = [e for e in wall.edges if all(abs((M @ v.co).z - top) < 1e-6 + 1e-6 * abs(top) for v in e.verts)]
        above = [g for e in upper for g in e.link_faces if g not in seen and E.is_vertical(g, M)]
        if not above:
            return top
        wall = above[0]
        seen.add(wall)
        top = max(top, max((M @ v.co).z for v in wall.verts))
    return top


def _touches_walls(face, M, below=None):
    """True when a floor face has an edge on an upright face (the pit's own wall, or a riser); with `below` (world
    height), only one whose top is lower than that: a pad raised past the top of a wall beside it would leave a vertex
    on that wall's top edge."""
    return any(E.is_vertical(g, M) and (below is None or _wall_top(g, M) < below)
               for e in face.edges for g in e.link_faces if g is not face)


PAD_SIDES = 12                      # Dark Hollow's pads: twelve-sided, five quads across
PAD_SHAPES = (
    ('ROUND', 'Round', "Twelve-sided pads cut into the pit floor, as Dark Hollow's: the floor round each is re-cut to "
                       "meet it"),
    ('FACES', 'Faces', 'Pads made of single faces of the patch, edge to edge'))


def _round_pad(paint, ob, stand, P, radius, axis, notes=None):
    """Cut a twelve-sided pad of `radius` (world) into the floor faces `stand` round plan point P, Dark Hollow's way:
    the pad's top five quads across, chords square to `axis`; the floor between the pad and the faces round it
    re-cut as a ring stitched to their outline (edit_seat's ring cut: its vertices stay, so nothing round it changes).
    Returns the pad's top faces, or None without changing the mesh when no ring fits there."""
    bm = paint.bm
    M = ob.matrix_world
    inv = M.inverted_safe()
    # the faces round P until every outline vertex is 1.3 pad radii away, so the pad has a ring of floor round it
    found = edit_seat.ring_region(stand, M, P, radius * 1.3)
    if found is None:
        return None
    region, outline, out_angles = found
    world = [M @ v.co for v in outline]
    # the floor's own plane through the outline (it may slope): z = a x + b y + c, least squares
    n = len(world)
    sx = sum(p.x for p in world) / n
    sy = sum(p.y for p in world) / n
    sz = sum(p.z for p in world) / n
    xx = sum((p.x - sx) ** 2 for p in world)
    yy = sum((p.y - sy) ** 2 for p in world)
    xy = sum((p.x - sx) * (p.y - sy) for p in world)
    xz = sum((p.x - sx) * (p.z - sz) for p in world)
    yz = sum((p.y - sy) * (p.z - sz) for p in world)
    det = xx * yy - xy * xy
    a, b = ((xz * yy - yz * xy) / det, (yz * xx - xz * xy) / det) if abs(det) > 1e-12 else (0.0, 0.0)

    def on_floor(q):
        return Vector((q.x, q.y, sz + a * (q.x - sx) + b * (q.y - sy)))
    example = max(region, key=lambda f: (f.calc_area(), -f.index))
    role = paint.role_of(example)
    shade = None
    if paint.loop_col is not None:
        cols = [tuple(lp[paint.loop_col]) for f in region for lp in f.loops]
        shade = tuple(sum(c[i] for c in cols) / len(cols) for i in range(4))
        corner = {}
        for f in region:
            for lp in f.loops:
                corner.setdefault(lp.vert, tuple(lp[paint.loop_col]))
    # the pad's corners: half a step off the climb axis, so a pair of them is a chord square to it
    base = math.atan2(axis.y, axis.x) + math.pi / PAD_SIDES
    ring_angles = [base + math.tau * i / PAD_SIDES for i in range(PAD_SIDES)]
    ring_world = [on_floor(P + radius * Vector((math.cos(x), math.sin(x)))) for x in ring_angles]
    # the ring, planned in plan view before anything changes: walk the outline and the pad's corners together by
    # angle round P, a triangle at each step; every triangle must turn the right way with some area, or no pad here
    plan = edit_seat.ring_plan([p.to_2d() for p in world], out_angles, [p.to_2d() for p in ring_world], ring_angles,
                               0.01 * paint.tile * paint.tile)
    if plan is None:
        return None
    edit_seat.clear_region(bm, region, outline)
    ring = [bm.verts.new(inv @ p) for p in ring_world]
    made = []

    def face(vs, ps):
        f = paint.face(vs, role, None, None, paint.flat_uvs(ps))
        if f is None:
            return None
        f.normal_update()
        if (E.normal_matrix(M) @ f.normal).z < 0:
            f.normal_flip()
        made.append(f)
        return f

    def vert_of(key):
        return outline[key[1]] if key[0] == 'o' else ring[key[1]]
    tris = []
    for tri in plan:
        vs = [vert_of(k) for k in tri]
        f = face(vs, [M @ v.co for v in vs])
        if f is None:
            raise E.Refuse('A round pad could not be stitched into the floor here')
        tris.append(f)
    ring_faces, _left = E.join_tris(bm, tris, **E.JOIN_LIMITS['fill'])
    # the pad's top: chords between corners mirrored across the climb axis, five quads across
    top = []
    half = PAD_SIDES // 2
    for k in range(half - 1):
        vs = [ring[k], ring[k + 1], ring[PAD_SIDES - 2 - k], ring[PAD_SIDES - 1 - k]]
        f = face(vs, [M @ v.co for v in vs])
        if f is None:
            raise E.Refuse('A round pad could not be built here')
        top.append(f)
    for f in made:
        if not f.is_valid:
            continue
        if shade is not None:
            for lp in f.loops:
                lp[paint.loop_col] = corner.get(lp.vert, shade)
        elif paint.vert_col is not None:
            for v in f.verts:
                if v in ring:
                    v[paint.vert_col] = outline[0][paint.vert_col]
    if notes is not None:
        notes.append(len([f for f in ring_faces if f.is_valid]))
    return top


# Dark Hollow's dais (measured on the welded level): a twelve-sided low dome 4.2 tiles across. Its rim
# (radius 2.1 tiles) stands 0.906 tiles above the pit floor; a ring at radius 1.56 is 0.219 tiles above the rim and a
# ring at radius 0.75 is 0.234 above the rim, the cap: five quads across, as the pads. Twelve quads a ring between.
DAIS_SHAPES = (
    ('DOME', 'Dome', "A low dome on the dais, as Dark Hollow's: twelve-sided rings stepping up to a small cap of five "
                     "quads, cut inside the dais's outline"),
    ('FLAT', 'Flat', 'The dais left as the floor faces it was'))
DOME_FIRST = 0.74           # the first ring's radius, of the room round the dais's centre (Dark Hollow: 1.56 of 2.1)
DOME_CAP = 0.48             # the cap ring's radius, of the first ring's (Dark Hollow: 0.75 of 1.56)
DOME_LEAST_CAP = 0.375      # tiles: the smallest cap ring's radius (a cap three quarters of a tile across)
DOME_RING_GAP = 0.2         # tiles: rings no nearer than this to one another


def _dome_profile(rings, height):
    """(size, height) of each ring of a dome, out to in, its size a share of the first ring's: evenly from the first
    ring's to the cap's (DOME_CAP), the heights rising fast and then levelling, 1 - (1 - k / rings)^4 of the dome's
    (Dark Hollow, two rings: 0.94 and 1)."""
    if rings == 1:
        return [(1.0, height)]
    return [(1.0 + (DOME_CAP - 1.0) * k / (rings - 1), height * (1.0 - (1.0 - (k + 1) / rings) ** 4))
            for k in range(rings)]


def _reach(poly, p, d):
    """How far from plan point p (inside the plan polygon `poly`) along the plan direction d its outline is."""
    from mathutils.geometry import intersect_line_line_2d
    far = p + d * 1e6
    hits = [intersect_line_line_2d(p, far, poly[i - 1], poly[i]) for i in range(len(poly))]
    return min(((h - p).length for h in hits if h is not None), default=0.0)


def _room_inside(poly, rounds=7, grid=12):
    """The plan point inside the plan polygon `poly` furthest from its sides, and that distance: a grid over its bounds,
    then finer grids round the best point so far (the same points every run; NumPy, a grid at a time)."""
    import numpy as np
    a = np.array([(p.x, p.y) for p in poly])
    b = np.roll(a, -1, axis=0)
    d = b - a
    dd = np.maximum((d * d).sum(1), 1e-30)
    lo, hi = a.min(0), a.max(0)
    centre, half = (lo + hi) / 2, (hi - lo) / 2
    steps = np.linspace(-1.0, 1.0, grid + 1)
    best, where = -1.0, centre.copy()
    for _ in range(rounds):
        gx, gy = np.meshgrid(centre[0] + half[0] * steps, centre[1] + half[1] * steps, indexing='ij')
        pts = np.stack([gx.ravel(), gy.ravel()], 1)                         # (k, 2), x-major as the loops were
        rel = pts[:, None, :] - a[None, :, :]                               # (k, n, 2)
        f = np.clip((rel * d[None]).sum(2) / dd[None], 0.0, 1.0)
        gap = rel - f[..., None] * d[None]
        dist = np.sqrt((gap * gap).sum(2)).min(1)
        # inside by the even-odd rule, as edit_seat.in_plan
        ya, yb = a[:, 1][None], b[:, 1][None]
        py = pts[:, 1][:, None]
        cross = (ya > py) != (yb > py)
        with np.errstate(divide='ignore', invalid='ignore'):
            xs = a[:, 0][None] + (py - ya) * (b[:, 0] - a[:, 0])[None] / (yb - ya)
        inside = ((cross & (pts[:, 0][:, None] < xs)).sum(1) % 2) == 1
        dist = np.where(inside, dist, -1.0)
        k = int(np.argmax(dist))                                            # the first of the best, as before
        if dist[k] > best + 1e-9:
            best, where = float(dist[k]), pts[k].copy()
        centre, half = where, half * (2.0 / grid)
    return Vector((float(where[0]), float(where[1]))), best


def _domes(paint, ob, dais, axis, rings, height, t):
    """A low dome on each piece of the dais faces `dais`, Dark Hollow's: twelve-sided rings round the point with the
    most room, rising to a cap of five quads across (chords square to `axis`), the floor between the dais's outline
    and the first ring re-cut as a band stitched to the outline (edit_seat.band_triangles), so the outline's vertices
    stay and nothing round it changes. Each ring takes the dais's role, Tint and material. A piece held with fewer
    rings than asked or left flat says why. Returns (the dome's faces, the faces left flat, the rings each dome has,
    why pieces were held)."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    nm = E.normal_matrix(M)
    pool = [f for f in dais if f.is_valid]
    left = set(pool)
    pieces = []
    for f in pool:                      # the pieces in mesh order, each in mesh order
        if f not in left:
            continue
        piece, stack = {f}, [f]
        while stack:
            for e in stack.pop().edges:
                for g in e.link_faces:
                    if g in left and g not in piece:
                        piece.add(g)
                        stack.append(g)
        left -= piece
        pieces.append([g for g in pool if g in piece])
    made_all, flat, counts, why = [], [], [], []
    for region in pieces:
        built = _dome(paint, M, inv, nm, region, axis, rings, height, t, why)
        if built is None:
            flat += region
            continue
        made, used = built
        made_all += made
        counts.append(used)
    return made_all, flat, counts, why


def _dome(paint, M, inv, nm, region, axis, rings, height, t, why):
    """One dome on one piece of the dais (see _domes): (its faces, its rings), or None with the mesh unchanged and the
    reason added to `why`."""
    from .edit_faces import _region_on_left
    bm = paint.bm
    loops = E.region_boundary_loops(region, steady=True)
    if len(loops) != 1:
        why.append('hole')
        return None
    outline, _es = _region_on_left(loops[0][0], loops[0][1], region, M)
    inside = set(region)
    interior = {v for f in region for v in f.verts} - set(outline)
    if any(g not in inside for v in interior for g in v.link_faces) or any(
            len(e.link_faces) > 2 for f in region for e in f.edges):
        why.append('shape')
        return None
    world = [M @ v.co for v in outline]
    flat = [p.to_2d() for p in world]
    # the floor's own plane through the outline (it may slope): z = a x + b y + c, least squares
    n = len(world)
    sx, sy, sz = (sum(p[i] for p in world) / n for i in range(3))
    xx = sum((p.x - sx) ** 2 for p in world)
    yy = sum((p.y - sy) ** 2 for p in world)
    xy = sum((p.x - sx) * (p.y - sy) for p in world)
    xz = sum((p.x - sx) * (p.z - sz) for p in world)
    yz = sum((p.y - sy) * (p.z - sz) for p in world)
    det = xx * yy - xy * xy
    a, b = ((xz * yy - yz * xy) / det, (yz * xx - xz * xy) / det) if abs(det) > 1e-12 else (0.0, 0.0)

    def on_floor(q, h):
        return Vector((q.x, q.y, sz + a * (q.x - sx) + b * (q.y - sy) + h))
    if max(abs(p.z - on_floor(p, 0.0).z) for p in world) > 0.25 * t:
        why.append('uneven')            # the dais is no plane: a dome on it would cut through it
        return None
    # where the dome goes: round, at the point with the most room (Dark Hollow's dais is round in a round pit); on a
    # dais longer one way than the other (the far end of a long patch), stretched to fill it, centred on the dais
    # both ways through that point. Its first ring a share of the room (DOME_FIRST), smaller where the band between it
    # and the outline would crowd the outline; its corners half a step off the long way, so the cap's chords run
    # across it, five quads along it
    P, room = _room_inside(flat)
    shapes = []
    across2 = Vector((-axis.y, axis.x))
    for along in (axis.to_2d().normalized(), across2):
        side = Vector((-along.y, along.x))
        fore, back = _reach(flat, P, along), _reach(flat, P, -along)
        right, left = _reach(flat, P, side), _reach(flat, P, -side)
        if min(fore, back, right, left) <= 0:
            continue
        long_, short = 0.5 * (fore + back), 0.5 * (right + left)
        if long_ > short * 1.25:
            middle = P + along * 0.5 * (fore - back) + side * 0.5 * (right - left)
            shapes.append((middle, along, min(long_, 3.0 * short), short))
    shapes.append((P, axis.to_2d().normalized(), room, room))
    angles = [math.pi / PAD_SIDES + math.tau * i / PAD_SIDES for i in range(PAD_SIDES)]
    plan = None
    for middle, ua, a_room, b_room in shapes:
        ub = Vector((-ua.y, ua.x))
        for scale in (1.0, 0.85, 0.7):
            A, B = (DOME_FIRST * scale * x for x in (a_room, b_room))
            if B < DOME_LEAST_CAP * t:
                break
            ring_flat = [middle + ua * (A * math.cos(x)) + ub * (B * math.sin(x)) for x in angles]
            plan = edit_seat.band_triangles(flat, ring_flat, 1e-6 * t * t, edit_seat.ROUND_CLEAR * t, 1e-6 * t)
            if plan is not None:
                break
        if plan is not None:
            break
    if plan is None:
        why.append('small' if room * DOME_FIRST < DOME_LEAST_CAP * t / 0.7 else 'tight')
        return None
    # as many rings as asked that keep DOME_RING_GAP apart, with a cap no smaller than DOME_LEAST_CAP across its
    # short way
    used = rings
    while used > 1 and ((B - DOME_CAP * B) / (used - 1) < DOME_RING_GAP * t or DOME_CAP * B < DOME_LEAST_CAP * t):
        used -= 1
    if used < rings:
        why.append('rings')
    profile = _dome_profile(used, height * t)
    example = max(region, key=lambda f: (f.calc_area(), -f.index))
    role = paint.role_of(example)
    shade, corner = None, {}
    if paint.loop_col is not None:
        cols = [tuple(lp[paint.loop_col]) for f in region for lp in f.loops]
        shade = tuple(sum(c[i] for c in cols) / len(cols) for i in range(4))
        for f in region:
            for lp in f.loops:
                corner.setdefault(lp.vert, tuple(lp[paint.loop_col]))
    point = outline[0][paint.vert_col] if paint.vert_col is not None else None
    ring_verts = [[bm.verts.new(inv @ on_floor(middle + ua * (k * A * math.cos(x)) + ub * (k * B * math.sin(x)), h))
                   for x in angles] for k, h in profile]
    made = []

    def face(vs):
        # made while the dais is still there, each copying its face data (material and the rest)
        f = paint.face(vs, role, example, None, paint.flat_uvs([M @ v.co for v in vs]))
        if f is None:
            return None
        f.normal_update()
        if (nm @ f.normal).z < 0:
            f.normal_flip()
        made.append(f)
        return f
    ring = ring_verts[0]
    tris = [face([outline[k[1]] if k[0] == 'o' else ring[k[1]] for k in tri]) for tri in plan]
    quads = [face([outer[i], outer[(i + 1) % PAD_SIDES], inner[(i + 1) % PAD_SIDES], inner[i]])
             for outer, inner in zip(ring_verts, ring_verts[1:]) for i in range(PAD_SIDES)]
    top = ring_verts[-1]
    half = PAD_SIDES // 2
    cap = [face([top[k], top[k + 1], top[PAD_SIDES - 2 - k], top[PAD_SIDES - 1 - k]]) for k in range(half - 1)]
    if any(f is None for f in tris + quads + cap):
        # a face on these corners already (a triangle of the dais the band would make again): nothing is changed
        edges = list(dict.fromkeys(e for f in made for e in f.edges))
        for f in made:
            bm.faces.remove(f)
        E.remove_loose(bm, edges, [v for r in ring_verts for v in r])
        why.append('tight')
        return None
    for f in made:
        if shade is not None:
            for lp in f.loops:
                lp[paint.loop_col] = corner.get(lp.vert, shade)
    if shade is None and point is not None:
        for v in (v for r in ring_verts for v in r):
            v[paint.vert_col] = point
    edit_seat.clear_region(bm, region, outline, stitched=True)
    joined = _join_band(tris, M, nm)
    out = [f for f in dict.fromkeys(made + joined) if f.is_valid]
    return out, used


def _join_band(tris, M, nm, face_angle=math.radians(40), shape_angle=math.radians(70)):
    """Pair the band's triangles into quads, judged in world space and the best shaped first, ties going by where the
    shared edge is: a dome is symmetric, so pairs tie, and Blender's join (judging in the mesh's own space and breaking
    ties by mesh order) paired a mirrored object's band the other way. The band's triangles are one surface (one
    role, Tint shared at their corners, tile UVs), so only shape decides: a quad's corners within `shape_angle` of
    square, none straight, its two halves within `face_angle` of one plane. Returns the quads made."""
    pool = set(tris)
    at = {v: M @ v.co for f in tris for v in f.verts}

    def up(a, b, c):
        n = (at[b] - at[a]).cross(at[c] - at[a])
        return -n if n.z < 0 else n
    pairs = []
    for e in dict.fromkeys(e for f in tris for e in f.edges):
        two = list(e.link_faces)
        if len(two) != 2 or not all(g in pool for g in two):
            continue
        first, second = two
        apex = next(lp for lp in first.loops if lp.vert not in e.verts)
        other = next(v for v in second.verts if v not in e.verts)
        quad = [apex.vert, apex.link_loop_next.vert, other, apex.link_loop_prev.vert]
        pts = [at[v] for v in quad]
        corners = []
        for i in range(4):
            a, b = pts[i - 1] - pts[i], pts[(i + 1) % 4] - pts[i]
            corners.append(a.angle(b, 0.0) if a.length > 1e-9 and b.length > 1e-9 else 0.0)
        # convex in plan: each corner turns the same way
        turns = [(pts[i] - pts[i - 1]).to_2d().cross((pts[(i + 1) % 4] - pts[i]).to_2d()) for i in range(4)]
        if not (all(x > 1e-9 for x in turns) or all(x < -1e-9 for x in turns)):
            continue
        worst = max(abs(c - math.pi / 2) for c in corners)
        if worst > shape_angle or any(abs(c - math.pi) < math.radians(1) for c in corners):
            continue
        n1, n2 = up(quad[0], quad[1], quad[3]), up(quad[2], quad[3], quad[1])
        if n1.length < 1e-12 or n2.length < 1e-12 or n1.angle(n2) > face_angle:
            continue
        middle = (at[e.verts[0]] + at[e.verts[1]]) / 2
        pairs.append((worst, (round(middle.x, 3), round(middle.y, 3), round(middle.z, 3)), first, second))
    # best shaped first; shapes within 1e-4 radians tie (a transform's float noise is about 1e-6), and ties go by place
    pairs.sort(key=lambda p: p[0])
    ordered, i = [], 0
    while i < len(pairs):
        j = i
        while j < len(pairs) and pairs[j][0] - pairs[i][0] < 1e-4:
            j += 1
        ordered += sorted(pairs[i:j], key=lambda p: p[1])
        i = j
    taken, out = set(), []
    for _worst, _place, first, second in ordered:
        if first in taken or second in taken:
            continue
        taken |= {first, second}
        f = bmesh.utils.face_join([first, second])
        if f is None:
            continue
        f.normal_update()
        if (nm @ f.normal).z < 0:
            f.normal_flip()
        out.append(f)
    return out


class PS1_OT_sunken_pit(bpy.types.Operator):
    """Sink a patch of floor into a pit with a way back up, as at the end of Dark Hollow: the patch drops, its far half
a step lower again, a row of round pads steps up toward the far end, and the far end of the patch stays at floor height
as the dais they lead to (Spyro drops in, then climbs out), a low dome of rings on it as Dark Hollow's. The floor is
re-cut round each pad and inside the dais's outline for the dome; walls and risers are welded into the floor"""
    bl_idname = 'ps1.sunken_pit'
    bl_label = 'Sunken Pit'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True
    geometry_fault_hint = 'Try fewer Pads, a smaller Dais, or select a patch clear of the surrounding walls'

    heading: EnumProperty(name='Direction', items=PIT_HEADINGS, default='AUTO',
                          description='Which way the climb out goes: the pit drops at the near end and its dais is the '
                                      'far end of the patch. A patch under two tiles long that way climbs across '
                                      'it instead')
    angle: FloatProperty(name='Angle', subtype='ANGLE', default=math.pi / 2, min=-math.tau, max=math.tau,
                         description='Direction of the climb out: 0° is world +X and 90° is world +Y')
    depth: FloatProperty(name='Drop (tiles)', step=25, default=0.875, min=0.25, max=20.0,
                         description='How far the pit drops below the floor round it. Dark Hollow\'s: 0.875 tiles, '
                                     'from its walkway into the pit')
    lower: FloatProperty(name='Lower Half (tiles)', step=5, default=0.25, min=0.0, max=5.0,
                         description='The far half of the pit floor (toward the dais) a step lower again: Dark Hollow\'s '
                                     'is a quarter tile. 0: one level')
    dais: FloatProperty(name='Dais', subtype='FACTOR', default=0.3, min=0.0, max=0.6,
                        description="The share of the patch's length at the far end left at floor height: the dais the "
                                    "pads lead up to, a low dome on it with Dais Shape: Dome. 0: the pit takes the "
                                    "whole patch")
    pads: IntProperty(name='Pads', default=3, min=0, max=8,
                      description='Pads in a row up the middle of the pit toward the dais, each a step higher than the '
                                  'last, to climb back out on (Dark Hollow has three). No more than fit under the dais')
    pad_rise: FloatProperty(name='Pad Step (tiles)', step=5, default=0.25, min=0.05, max=2.0,
                            description='How much higher each pad stands than the one before it, the first that much '
                                        'above the pit floor. Dark Hollow\'s: about a quarter tile')
    surface: EnumProperty(name='Wall Surface', items=(
        ('rock', 'Rock', 'Use the rock role on the pit walls, risers and pad sides'),
        ('paving', 'Paving', 'Use the paving role on them')), default='rock')
    # declared last, so the builder sweep's seeded draws of the settings above stay as they were
    pad_shape: EnumProperty(name='Pad Shape', items=PAD_SHAPES, default='ROUND',
                            description="Round pads cut into the floor (Dark Hollow's), or single faces of the patch")
    pad_size: FloatProperty(name='Pad Width (tiles)', step=25, default=1.5, min=0.5, max=6.0,
                            description="Across a round pad, corner to corner. Dark Hollow's: about a tile and a half")
    # declared last too
    dais_shape: EnumProperty(name='Dais Shape', items=DAIS_SHAPES, default='DOME',
                             description="A low dome of rings on the dais (Dark Hollow's), or the dais left flat")
    dome_height: FloatProperty(name='Dome Height (tiles)', step=5, default=0.25, min=0.05, max=2.0,
                               description="How far the dome's cap stands above the dais's edge. Dark Hollow's: about "
                                           "a quarter tile")
    dome_rings: IntProperty(name='Rings', default=2, min=1, max=4,
                            description="Twelve-sided rings from the dais's edge up to the cap, the last the cap's own "
                                        "edge (Dark Hollow has two). Fewer where the dais is too small for more")

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'heading')
        if self.heading == 'ANGLE':
            lay.prop(self, 'angle')
        for name in ('depth', 'lower', 'dais', 'pads'):
            lay.prop(self, name)
        col = lay.column()
        col.active = self.pads > 0
        col.prop(self, 'pad_rise')
        col.prop(self, 'pad_shape')
        row = col.row()
        row.active = self.pads > 0 and self.pad_shape == 'ROUND'
        row.prop(self, 'pad_size')
        lay.prop(self, 'surface')
        col = lay.column()
        col.active = self.dais > 0
        col.prop(self, 'dais_shape')
        sub = col.column()
        sub.active = self.dais > 0 and self.dais_shape == 'DOME'
        sub.prop(self, 'dome_height')
        sub.prop(self, 'dome_rings')

    def execute(self, context):
        """Build; pads that would leave a fault (a pad's side on a wall already there) are held, one fewer at a time
        (round pads first, then pads of single faces), then the lower half, and the report says so (hold, warn or
        offer). A dome that would not fit is held in the build itself (fewer rings, then flat); one the result check
        refuses is held first on its own (the dais flat, everything else as asked), then the pads are held with the
        dome, and last with the dais flat, only if some build made a dome: the pads (the way out) come before the
        dome (the look)."""
        tries = []
        if self.pad_shape == 'ROUND':
            tries += [{'_pads_used': n} for n in range(self.pads - 1, 0, -1)]
            tries += [{'_pads_used': n, '_shape_used': 'FACES'} for n in range(self.pads, 0, -1)]
        else:
            tries += [{'_pads_used': n} for n in range(self.pads - 1, 0, -1)]
        tries.append({'_pads_used': 0})
        if self.lower > 0:
            tries.append({'_pads_used': 0, '_lower_used': 0.0})
        dome = self.dais_shape == 'DOME' and self.dais > 0
        start = {'_pads_used': self.pads, '_lower_used': self.lower, '_shape_used': self.pad_shape}

        def held():
            # read between builds: _build leaves _dome_made, whether that build made a dome
            made = self._dome_made
            if made:
                yield {'_dome_used': False}                 # the dome alone held, everything else as asked
                if tries:
                    yield {**tries[0], '_dome_used': True}
            for i, step in enumerate(tries):
                if made and i == 0:
                    continue
                yield step
                made = made or self._dome_made
            if made:
                yield {**start, '_dome_used': False, '_shape_used': self.pad_shape}
                yield from tries
        return E.held_retries(self, context, self._build, held() if dome else tries, _dome_used=dome, **start)

    def _round_pads(self, paint, ob, stand, axis, across, origin, want, t, low_set=frozenset()):
        """Round pads in a row up the middle of the pit floor `stand` toward the dais, each cut into the floor
        (_round_pad) where it has room: from the far end back, a spot slid nearer a quarter tile at a time until a pad
        fits, the next at least a pad's width and most of a tile further on (Dark Hollow: 1.5 tiles across, 2.3 to 2.6
        apart). Returns (top faces, on the lower level) for each pad, nearest (lowest) first."""
        M = ob.matrix_world
        radius = 0.5 * self.pad_size * t
        reach = radius * 1.3
        pts = {v: M @ v.co for f in stand for v in f.verts}
        spots = {v: (p - origin).dot(axis) for v, p in pts.items()}
        low, high = min(spots.values()), max(spots.values())
        spacing = 2.0 * radius + 0.75 * t
        pads = []
        pool = list(stand)
        s = high - reach
        while len(pads) < want and s - reach >= low - 1e-6:
            band = [(p - origin).dot(across) for v, p in pts.items() if abs(spots[v] - s) < reach]
            mid = (min(band) + max(band)) / 2 if band else 0.0
            P = (origin + axis * s + across * mid).to_2d()
            live = [f for f in pool if f.is_valid]
            home = next((f for f in live if edit_seat.in_plan(P, [(M @ v.co).to_2d() for v in f.verts])), None)
            top = _round_pad(paint, ob, live, P, radius, axis) if home is not None else None
            if top is None:
                s -= 0.25 * t
                continue
            pads.append((top, home in low_set))
            pool = [f for f in pool if f.is_valid]      # the next pad keeps off this one's ring
            s -= spacing
        pads.reverse()
        return pads

    @E.guarded
    def _build(self, context):
        self._dome_made = False
        ob, bm, paint, t = E.start(context)
        faces = E.selected_faces(bm)
        if not faces:
            raise E.Refuse('Select floor faces first (Face Select, 3)')
        if E.face_component_count(faces) != 1:
            raise E.Refuse('Select one connected patch of floor faces')
        M = ob.matrix_world
        nm = E.normal_matrix(M)
        steep = sum((nm @ f.normal).normalized().z < 0.5 for f in faces)
        if steep:
            raise E.Refuse(f'{E.plural(steep, "selected face")} {"is" if steep == 1 else "are"} steeper than 60 degrees: '
                           f'Sunken Pit sinks floor faces. Leave the walls out of the selection')
        _refuse_corner_touch(ob, faces, t)
        _spacing, course, _step, _rise = E.game_profile(context)
        points = [M @ v.co for f in faces for v in f.verts]
        origin = points[0]
        axis = _steps_axis(self.heading, self.angle, [p - origin for p in points])
        across = Vector((-axis.y, axis.x, 0.0))

        def along(f):
            return (M @ f.calc_center_median() - origin).dot(axis)
        ends = [(p - origin).dot(axis) for p in points]
        low, high = min(ends), max(ends)
        turned = None
        # two tiles less a hair: a mesh keeps its vertices in single precision, so an exactly 2-tile patch
        # measured 1.9999999 tiles at some places on the grid and was refused (or turned off its Direction)
        need = (2.0 - 1e-4) * t
        if high - low < need:
            # too short along the climb: climb across the patch instead when it is long enough
            # that way, turned a quarter to the left, and say so
            side = [(p - origin).dot(across) for p in points]
            if max(side) - min(side) >= need:
                turned = (high - low) / t
                axis, across = across, -axis
                ends = side
                low, high = min(ends), max(ends)
            else:
                raise E.Refuse(f'The patch is {(high - low) / t:.2g} tiles long along the climb (and '
                               f'{(max(side) - min(side)) / t:.2g} across): a pit with a way out needs two tiles or '
                               f'more. Select a longer patch')
        cut = high - self.dais * (high - low)
        dais = [f for f in faces if self.dais > 0 and along(f) > cut]
        pit = [f for f in faces if f not in set(dais)]
        if not pit or E.face_component_count(pit) != 1:
            raise E.Refuse('The Dais leaves no single pit: lower Dais, or select a patch that is one piece along the '
                           'climb')
        sunk = raise_region(paint, ob, pit, -self.depth * t, course, 2.0, 0.0, wall_role=self.surface,
                            keep_top_tint=True, steady=True)
        floor = [f for f in sunk['top'] if f.is_valid]
        walls = list(sunk['walls'])
        # the far half a step lower: Dark Hollow's crescent round its dais
        lowered = []
        if self._lower_used > 0:
            spots = {f: along(f) for f in floor}
            mid = (min(spots.values()) + max(spots.values())) / 2
            # a face centred on the middle stays in the near half: by float noise alone it went either way, so a
            # moved, turned or mirrored copy of the same patch split its pit differently
            far = [f for f in floor if spots[f] > mid + 1e-4 * t]
            if far and len(far) < len(floor):
                result = raise_region(paint, ob, far, -self._lower_used * t, course, 2.0, 0.0, wall_role=self.surface,
                                      rows=1, keep_top_tint=True, steady=True)
                lowered = [f for f in result['top'] if f.is_valid]
                walls += result['walls']
                floor = [f for f in floor if f.is_valid and f not in set(far)] + lowered
        # the pads: a run of single faces up the middle of the pit's far half to the dais, each a step higher than the
        # one before (Dark Hollow's climb out), raised as Steps from Faces raises its treads so their risers weld
        pads = []
        stand = lowered or [f for f in floor if f.is_valid]
        under = self._lower_used if lowered else 0.0
        want = 0
        while want < self._pads_used and under + (want + 1) * self.pad_rise < self.depth + under - 0.05:
            want += 1
        round_pads = self._shape_used == 'ROUND'
        if round_pads and want and stand:
            # round pads stand anywhere on the pit floor, as Dark Hollow's do (on its upper level, the lower one a
            # crescent beside them); each the pad step above the last, the first one step above the upper level
            low_set = set(lowered)
            placed = self._round_pads(paint, ob, [f for f in floor if f.is_valid], axis, across, origin, want, t,
                                      low_set)
            pads = [top for top, _low in placed]
            for i, (top, low) in enumerate(placed):
                below = self._lower_used if low else 0.0
                result = raise_region(paint, ob, top, (below + (i + 1) * self.pad_rise) * t, course, 2.0, 0.0,
                                      wall_role=self.surface, rows=1, keep_top_tint=True, steady=True)
                walls += result['walls']
            floor = [f for f in floor if f.is_valid]
        elif self._pads_used and stand:
            spots = {f: along(f) for f in stand}
            side = {f: (M @ f.calc_center_median()).dot(across) for f in stand}
            centre = sum(side.values()) / len(side)
            quads = [f for f in stand if len(f.verts) == 4]
            if quads and want:
                # from the face nearest the dais on the pit's middle line back toward the step down, edge to edge
                run = [min(quads, key=lambda f: (round(-spots[f] / (0.25 * t)), abs(side[f] - centre), f.index))]
                pool = set(quads)
                while len(run) < want:
                    here = run[-1]
                    back = [g for e in here.edges for g in e.link_faces
                            if g in pool and g not in run and spots[g] < spots[here] - 0.25 * t]
                    if not back:
                        break
                    run.append(min(back, key=lambda g: (abs(side[g] - side[here]), -spots[g], g.index)))
                run.reverse()                           # near to far: the first is the lowest
                # a pad never stands beside a wall lower than it will be (the step down into the far half): the run
                # starts past any such
                while run:
                    tops_at = [(M @ f.calc_center_median()).z + (under + (i + 1) * self.pad_rise - 1e-4) * t
                               for i, f in enumerate(run)]
                    if not any(_touches_walls(f, M, z) for f, z in zip(run, tops_at)):
                        break
                    run.pop(0)
                pads = run
            rest, dz = list(pads), under + self.pad_rise
            while rest:
                result = raise_region(paint, ob, rest, dz * t, course, 2.0, 0.0, wall_role=self.surface, rows=1,
                                      keep_top_tint=True, slide=True, steady=True)
                walls += result['walls']
                rest, dz = [f for f in result['top'][1:] if f.is_valid], self.pad_rise
        # the dais a low dome (Dark Hollow's), where it fits
        domes, dome_why = [], []
        if self._dome_used and dais:
            made, _flat, domes, dome_why = _domes(paint, ob, dais, axis, self.dome_rings, self.dome_height, t)
            dais = [f for f in dais if f.is_valid] + made
            self._dome_made = bool(domes)
        tops = [f for f in floor if f.is_valid] + [f for f in dais if f.is_valid]
        E.finish(ob, bm, select=tops, preserve_uv=tops)
        E.record(ob, 'sunken_pit', self)
        notes = [f'Sunken Pit: dropped {self.depth:.3g} tiles']
        if lowered:
            notes[0] += f', its far half {self._lower_used:.3g} lower'
        if pads:
            notes[0] += ((f'; {E.plural(len(pads), "round pad" if round_pads else "pad")} stepping up '
                          f'{self.pad_rise:.3g} tiles each' if len(pads) > 1 else
                          f'; 1 {"round pad" if round_pads else "pad"} {self.pad_rise:.3g} tiles up')
                         + (' to the dais' if dais else ''))
        elif dais and not domes:
            notes[0] += '; the dais at floor height at the far end'
        if domes:
            notes[0] += ('; the dais' + (' at the far end' if not pads else '')
                         + (f' a dome of {E.plural(max(domes), "ring")} rising {self.dome_height:.3g} tiles'
                            if len(domes) == 1 else f' {len(domes)} domes'))
        held = False
        if self.dais_shape == 'DOME' and self.dais > 0 and dais:
            if not self._dome_used:
                held = True
                notes.append('the dais flat: a dome would leave a fault here')
            elif not domes or any(w != 'rings' for w in dome_why):
                # too narrow follows from the patch's size (no fault held off): a note, as the pads' Pad Width one
                held = held or any(w not in ('small', 'rings') for w in dome_why)
                worst = next((w for w in ('small', 'tight', 'uneven', 'hole', 'shape') if w in dome_why), 'tight')
                notes.append(('the dais flat: ' if not domes else 'part of the dais flat: ') + {
                    'small': 'it is too narrow for a dome (a larger Dais or a wider patch fits one)',
                    'tight': "the dome's edge would crowd the dais's outline here",
                    'uneven': 'it is not level enough for a dome',
                    'hole': 'it has a hole',
                    'shape': 'its faces do not make one plain patch'}[worst])
            if domes and 'rings' in dome_why:
                notes.append(f'{E.plural(min(domes), "ring")} of {self.dome_rings}: the dais is too small for more')
        if len(pads) < self.pads:
            held = True
            if len(pads) >= want and want < self._pads_used:
                # the Drop held them, not the room: each pad a step above the last, the top one under the floor
                notes.append(f'{E.plural(len(pads), "pad")} of {self.pads}: each stands a Pad Step '
                             f'({self.pad_rise:.3g} tiles) above the last and under the floor round the pit, and a '
                             f'{self.depth:.3g}-tile Drop has room for {len(pads) or "none"}. A deeper Drop or a '
                             f'smaller Pad Step fits more')
            else:
                notes.append(f'{E.plural(len(pads), "pad")} of {self.pads}: '
                             + ('more would not fit clear of the walls and each other here' if len(pads) else
                                'the pit has no room for pads clear of its walls here'))
        if self.pad_shape == 'ROUND' and not round_pads and pads:
            held = True
            notes.append('pads of single faces: round ones would leave a fault here (a smaller Pad Width may fit)')
        elif round_pads and len(pads) < want and self._pads_used == self.pads:
            notes.append('A smaller Pad Width or a longer pit fits more round pads')
        if self.lower > 0 and not lowered:
            held = True
            notes.append('one level: the lower half would leave a fault here' if self._lower_used == 0 else
                         'one level: the pit is too short to split')
        if turned is not None:
            held = True
            notes.append(f'it climbs across the patch, Direction turned a quarter: along it the patch is only '
                         f'{turned:.2g} tiles long, and a pit with a way out needs two')
        # each note a sentence of its own, from a capital ("... at the far end. The dais flat: ...")
        self._said = ({'WARNING'} if held else {'INFO'}, '. '.join(n[:1].upper() + n[1:] for n in notes))
        return {'FINISHED'}


CLASSES = (PS1_OT_steps_from_faces, PS1_OT_sunken_pit)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
