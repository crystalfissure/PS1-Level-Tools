# SPDX-License-Identifier: GPL-3.0-or-later
"""Edit Mode builders that start from selected edges.

* Extrude Edges by Tiles - the selected edges extruded flat (out) or vertically by whole tiles, in rows.
* Wall from Edges     - the selected edges become a wall's foot (Up) or top (Down).
* Rim Cap             - a paved ring or a low parapet along a wall's top edge.
* Block steps        - steps_between_runs (a top edge run down to a bottom one) and steps_from_run (down off, or up
                        from, one edge run; Step Size presets and Weld Foot): the Stairs tool's Block Steps
                        (live_from_edges). The Steps between Edges and Steps from Edge commands that ran them alone
                        are retired.
* Add Area off Edge   - a new area grown out from a floor's open edge run, raised or lowered by level steps and
                        joined by a wall, a bank or steps.
* Ramp between Edges  - a walkable slope between two edge runs (slope shape, flat landings, a grade
                        report, and Join to Ground).
* Bridge between Edges - a deck welded to two ledge edges, with optional thickness and kerbs (arch
                        shape and flat ends).

All of them add faces to the mesh being edited and reuse the selected vertices, so the new
surface is joined to what it grew from. Wall rows follow the wall-course rule unless overridden
by Wall Row Spacing; ramps and bridges have independent Length Spacing.
"""
import math
from random import Random

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector

from . import edit_common as E

UP = E.UP


def _example_face(verts):
    for v in verts:
        for f in v.link_faces:
            return f
    return None


_orient_world = E.orient_world      # one copy, in edit_common


# ---------------------------------------------------------------------------
# Wall from Edges
# ---------------------------------------------------------------------------

FOLD = ('{what} would fold over itself at an inside corner or across a narrow gap, so nothing was built. '
        '{fits}')


class Fold(E.Refuse):
    """A fold refusal that knows how much of the offset fits (`scale`, 0 to 1): a builder may build with that much
    instead (Wall from Edges holds its Lean)."""

    def __init__(self, message, scale):
        super().__init__(message)
        self.scale = scale


def plan_rows(paint, W, rows_at, cyclic, what, fits, allow_trim=True):
    """Where the offset rows of a chain go. W: the chain's world points (distinct vertices); rows_at(s): the raw
    rows, each a list of world points, with every offset scaled by s. The offset is trimmed where it turns round
    at an inside corner (the vertices it swallowed become one) and refused (E.Refuse, saying what fits) where it
    would still fold. Returns [(alias, xy points)] per row, or None to build the plain rows (the chain crosses itself, so
    there is nothing to judge them by)."""
    tol = 0.03 * paint.tile
    scale, plans = E.fit_offset_rows(W, lambda s: [[(p.x, p.y) for p in row] for row in rows_at(s)], cyclic, tol, tol,
                                     allow_trim)
    if plans is None and scale >= 1.0:
        return None
    if scale >= 1.0 - 1e-9:
        return plans
    raise Fold(FOLD.format(what=what, fits=fits(scale)), max(0.0, scale))


def offset_vertices(paint, inv, raw_rows, plans):
    """The new vertices of offset rows. Each result row is as long as its raw row; points a trim merged share one
    vertex, placed where the trimmed row puts it (at the mean height of the points it stands for)."""
    out = []
    for k, raw in enumerate(raw_rows):
        if plans is None:
            out.append([paint.bm.verts.new(inv @ p) for p in raw])
            continue
        alias, points = plans[k]
        heights = [[] for _ in points]
        for i, a in enumerate(alias):
            heights[a].append(raw[i].z)
        nodes = [paint.bm.verts.new(inv @ Vector((x, y, sum(z) / len(z)))) for (x, y), z in zip(points, heights)]
        out.append([nodes[a] for a in alias])
    return out


def _lean_fits(lean):
    def fits(scale):
        deg = E.floor_to(math.degrees(math.atan(scale * math.tan(lean))), 1.0)
        return f'A lean of up to {deg:g} degrees fits here.' if deg >= 1 else 'No lean fits here: use 0 for an upright wall.'
    return fits


def wobble_rows(ob, rows, front, cyclic, amount, seed):
    """Push each vertex of a new wall's far row across the wall (along its `front`) by up to `amount` (world units,
    seeded), and the rows between in proportion, so the wall leans its own way a little all along. The foot (rows[0])
    stays. A vertex moves at most 0.4 of the distance to its neighbours along the row. Returns how many moved."""
    M = ob.matrix_world
    inv = M.to_3x3().inverted_safe()
    rng = Random(seed)
    far = rows[-1]
    n = len(far)
    foot = set(rows[0])
    done, moved = set(), 0
    for i, v in enumerate(far):
        push = rng.uniform(-amount, amount)
        if v in done or v in foot:
            continue
        p = (M @ v.co).to_2d()
        gaps = [((M @ far[j % n].co).to_2d() - p).length for j in (i - 1, i + 1)
                if (cyclic or 0 <= j < n) and far[j % n] is not v]
        if not gaps or min(gaps) < 1e-9:
            continue
        push = max(-0.4 * min(gaps), min(0.4 * min(gaps), push))
        side = Vector((front[i].x, front[i].y, 0.0))
        if side.length < 1e-9:
            continue
        side.normalize()
        last = len(rows) - 1
        for k, row in enumerate(rows[1:], 1):
            w = row[i]
            if w in done or w in foot:
                continue
            w.co = w.co + inv @ (side * (push * k / last))
            done.add(w)
        moved += 1
    return moved


def build_wall(paint, ob, verts, cyclic, front, height, rows, lean, level, up=True, held=None):
    """Rows of new vertices above (or below) `verts`; returns the list of rows (first = verts). `verts` are distinct.
    A lean that would fold at an inside corner is trimmed there (the row's vertices that the lean swallowed share one
    vertex, so a row may hold the same vertex more than once) or refused (Fold) when it still folds. Given `held` (a
    list), the lean is held instead to the most that fits (none: an upright wall), and the lean built is appended to
    it."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    W = [M @ v.co for v in verts]
    dz = height if up else -height
    if level:
        target = (max(p.z for p in W) + height) if up else (min(p.z for p in W) - height)
        far = [target] * len(W)
    else:
        far = [p.z + dz for p in W]
    tl = math.tan(lean)

    def raw_rows(scale=1.0):
        raw = []
        for k in range(1, rows + 1):
            row = []
            for i, p in enumerate(W):
                z = p.z + (far[i] - p.z) * k / rows
                off = -front[i] * (tl * scale * (z - p.z))      # the higher part recedes from the face's front
                row.append(Vector((p.x + off.x, p.y + off.y, z)))
            raw.append(row)
        return raw
    what = f'A lean of {round(math.degrees(lean), 1):g} degrees'
    try:
        plans = plan_rows(paint, W, raw_rows, cyclic, what, _lean_fits(lean)) if lean > 1e-9 else None
    except Fold as exc:
        if held is None:
            raise
        # the most that fits, a whole degree under it (at the limit a corner's rows are all but on each other), or
        # upright when under a degree fits
        deg = E.floor_to(math.degrees(math.atan(exc.scale * tl)), 1.0) - 1.0
        lean = math.radians(deg) if deg >= 1.0 else 0.0
        tl = math.tan(lean)
        plans = None
        if lean > 1e-9:
            try:
                plans = plan_rows(paint, W, raw_rows, cyclic, what, _lean_fits(lean))
            except Fold:
                lean, tl = 0.0, 0.0
    if held is not None:
        held.append(lean)
    return [list(verts)] + offset_vertices(paint, inv, raw_rows(), plans)


def build_stepped_wall(paint, ob, verts, cyclic, front, h_start, h_end, step, role, up, example):
    """A wall (or cliff) on `verts` whose height changes along the run from h_start to h_end in whole steps of
    `step` (world units): one panel per edge, the height held over the edge and changing at the run's vertices,
    the way the terraced retaining walls of Stone Hill and Town Square step up beside a slope. Where two
    neighbouring panels differ in height, the taller one takes the shorter one's top corner as a vertex and is
    split there into a quad and a triangle (the stair-cheek construction), so nothing meets an edge at a T and
    no extra courses are added. Returns (faces, crest edges' vertex pairs)."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    W = [M @ v.co for v in verts]
    n = len(W)
    segs = n if cyclic else n - 1
    along = E.cumulative(W + ([W[0]] if cyclic else []))
    total = max(along[-1], 1e-9)
    sign = 1.0 if up else -1.0
    step = max(step, 1e-6)

    def height(k):
        u = (along[k] + along[k + 1]) / 2 / total
        h = h_start + (h_end - h_start) * u
        return max(step, round(h / step) * step)
    heights = [height(k) for k in range(segs)]
    # per column (run vertex): the heights it must carry — its two neighbouring panels' tops
    columns = []
    for i in range(n):
        hs = set()
        if cyclic or i > 0:
            hs.add(heights[(i - 1) % segs])
        if cyclic or i < n - 1:
            hs.add(heights[i % segs])
        pts = {}
        for h in sorted(hs):
            pts[h] = paint.bm.verts.new(inv @ (W[i] + Vector((0.0, 0.0, sign * h))))
        columns.append(pts)
    faces = []
    crest = []
    for k in range(segs):
        i, j = k, (k + 1) % n
        h = heights[k]
        ci, cj = columns[i], columns[j]
        li, lj = min(ci), min(cj)                    # the first corner above the ground on each column
        quad = [verts[i], verts[j], cj[lj], ci[li]]
        rest = []
        for v in (ci[li], cj[lj], cj[h], ci[h]):
            if v not in rest:
                rest.append(v)
        a0, a1 = along[k], along[k + 1]
        tz = paint.tile

        def uv(v):
            p = M @ v.co
            return ((a0 if v in (verts[i], ci[li], ci[h]) else a1) / tz, p.z / tz)

        def light(v):
            # foot darker, crest brighter, by height, so the quad and its triangle shade as one panel
            return 0.7 + 0.35 * min(abs((M @ v.co).z - W[i].z) / h, 1.0)
        made = [paint.face(quad, role, example, [light(v) for v in quad], [uv(v) for v in quad], 'face')]
        if len(rest) >= 3:
            made.append(paint.face(rest, role, example, [light(v) for v in rest], [uv(v) for v in rest], 'face'))
        for f in made:
            if f is not None:
                _orient_world(f, M, front[i] + front[j] if front[j].length else front[i])
                faces.append(f)
        crest.append((ci[h], cj[h]))
    return faces, crest


def face_rows(paint, ob, rows, cyclic, front_mid, role='rock', up=True, example=None):
    """Quads between consecutive rows; normals face front_mid (world). Returns faces."""
    M = ob.matrix_world
    n = len(rows[0])
    segs = range(n if cyclic else n - 1)
    base = [M @ v.co for v in rows[0]]
    along = E.cumulative(base + ([base[0]] if cyclic else []))
    made = []
    R = len(rows) - 1
    for k in range(R):
        lo, hi = rows[k], rows[k + 1]
        # light: foot darker, crest brighter (ground.py: 0.7 + 0.35 t)
        t0, t1 = (k / R, (k + 1) / R) if up else (1 - k / R, 1 - (k + 1) / R)
        top_row = (k == R - 1) if up else (k == 0)
        bottom_row = (k == 0) if up else (k == R - 1)
        band = 'face' if R == 1 else 'crest' if top_row else 'foot' if bottom_row else 'face'
        for i in segs:
            j = (i + 1) % n
            quad = [lo[i], lo[j], hi[j], hi[i]]
            pts = [M @ v.co for v in quad]
            a0, a1 = along[i], along[i + 1]
            uvs = [(a0 / paint.tile, pts[0].z / paint.tile), (a1 / paint.tile, pts[1].z / paint.tile),
                   (a1 / paint.tile, pts[2].z / paint.tile), (a0 / paint.tile, pts[3].z / paint.tile)]
            light = [0.7 + 0.35 * t0, 0.7 + 0.35 * t0, 0.7 + 0.35 * t1, 0.7 + 0.35 * t1]
            f = paint.face(quad, role, example, light, uvs, band)
            if f is not None:
                _orient_world(f, M, front_mid[i] + front_mid[j] if front_mid[j].length else front_mid[i])
                made.append(f)
    return made


def build_strip(paint, ob, edge_row, cyclic, direction, width, spacing, role, example=None, rise=0.0,
                what='strip'):
    """A flat strip `width` wide beside a row of vertices, heading along `direction` (per vertex,
    plan unit vectors). `rise` (world units) tilts it into a bank that climbs (or, negative, drops) that much
    by its outer row. At an inside corner the strip is trimmed where its rows turn round (its vertices there are
    shared) and refused (E.Refuse, saying what fits, `what` naming it) where it would still fold. The row may
    hold a vertex more than once, as a trimmed row does. Returns (faces, outer row)."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    distinct, group, cyc = E.compact_row(edge_row, cyclic)
    if len(distinct) != len(edge_row):
        direction = E.redirect([M @ v.co for v in distinct], direction, group, cyc)
    else:
        direction = list(direction)
    W = [M @ v.co for v in distinct]
    m = max(1, int(round(width / max(spacing, 1e-6))))

    def raw_rows(scale=1.0):
        return [[p + direction[i] * (width * scale * k / m) + Vector((0.0, 0.0, rise * scale * k / m))
                 for i, p in enumerate(W)] for k in range(1, m + 1)]

    def fits(scale):
        tiles = E.floor_to(width * scale / paint.tile, 0.05)
        return f'Up to {tiles:g} tiles fits here.' if tiles >= 0.05 else 'No width fits here.'
    plans = plan_rows(paint, W, raw_rows, cyc, f'A {width / paint.tile:.3g}-tile {what}', fits)
    rows = [list(edge_row)]
    for row in offset_vertices(paint, inv, raw_rows(), plans):
        rows.append([row[g] for g in group])
    n = len(edge_row)
    made = []
    for k in range(m):
        for i in range(n if cyclic else n - 1):
            j = (i + 1) % n
            quad = [rows[k][i], rows[k][j], rows[k + 1][j], rows[k + 1][i]]
            pts = [M @ v.co for v in quad]
            f = paint.face(quad, role, example, 1.0, paint.flat_uvs(pts), 'surface')
            if f is not None:
                _orient_world(f, M, UP)
                made.append(f)
    return made, rows[-1]


def wall_in_the_way(verts, cyclic, M, up):
    """True when a steep face already hangs from (or stands on) these edges on the side a new wall or flight would
    go: building there would lay new faces on it. A wall standing on the far side is no obstacle."""
    n = len(verts)
    for i in range(n if cyclic else n - 1):
        e = E.edge_between(verts[i], verts[(i + 1) % n])
        if e is None:
            continue
        z = (M @ ((e.verts[0].co + e.verts[1].co) / 2)).z
        for f in e.link_faces:
            if E.is_vertical(f, M):
                dz = (M @ f.calc_center_median()).z - z
                if (dz > 1e-6) if up else (dz < -1e-6):
                    return True
    return False


IN_THE_WAY = ('A wall already {goes} from these edges, so the new faces would lie on it. {instead}')
CARRY_ON = ('When a wall already rises from (Up) or drops from (Down) the selected edges, build on from that wall\'s '
            'top (or foot) instead, so the new faces carry on where it ends. Off: such edges are refused')
CARRY_OFF = 'Turn on Carry On from the Wall, or select its far edge to carry on from there'
CARRY_FAILED = ("its far edge is not one clean run of edges to carry on from (a column of the wall ends part way, or "
                "its far ends do not join up): select that edge yourself")


def wall_far_edge(verts, cyclic, M, up):
    """The far edge of the wall already rising from (`up`) or dropping from every edge of this chain, for a builder to
    carry on from, each vertex followed up (down) the wall's column edges, from face to face of the
    wall, to where its steep faces end. Returns (vertices in order, cyclic, mean height climbed or dropped in world
    units), or None when an edge has no such wall, a vertex has no column, or the far ends are not one run of edges."""
    n = len(verts)
    run = [E.edge_between(verts[i], verts[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
    sign = 1.0 if up else -1.0
    start = {}
    for i, e in enumerate(run):
        if e is None:
            return None
        z = (M @ ((e.verts[0].co + e.verts[1].co) / 2)).z
        wall = [f for f in e.link_faces
                if E.is_vertical(f, M) and sign * ((M @ f.calc_center_median()).z - z) > 1e-6]
        if not wall:
            return None
        for v in (verts[i], verts[(i + 1) % n]):
            start.setdefault(v, []).extend(wall)
    along = set(run)
    ends = []
    for v in verts:
        faces, cur = start.get(v, []), v
        for _ in range(4096):
            p = M @ cur.co
            best = None
            for e in cur.link_edges:
                if e in along or not any(f in faces for f in e.link_faces):
                    continue
                w = e.other_vert(cur)
                d = M @ w.co - p
                rise = sign * d.z
                if rise <= 1e-6 or rise < 0.5 * d.length:     # a column edge, not a row edge across the wall
                    continue
                key = (rise / d.length, -w.index)
                if best is None or key > best[0]:
                    best = (key, e, w)
            if best is None:
                break
            _key, e, cur = best
            faces = [f for f in e.link_faces if E.is_vertical(f, M)]
        if cur is v:
            return None
        ends.append(cur)
    row = [ends[0]]
    for w in ends[1:]:
        if w is not row[-1]:
            row.append(w)
    if cyclic and len(row) > 1 and row[-1] is row[0]:
        row.pop()
    if len(row) < 2 or len(set(row)) != len(row) or (cyclic and len(row) < 3):
        return None
    m = len(row)
    if any(E.edge_between(row[i], row[(i + 1) % m]) is None for i in range(m if cyclic else m - 1)):
        return None
    went = sum(abs((M @ a.co).z - (M @ b.co).z) for a, b in zip(verts, ends)) / n
    return row, cyclic and m >= 3, went


WALL_CAP = 0.5     # tiles: the top Add Area off Edge gives a wall before dropping behind it (Rim Cap's own width)


def past_wall(verts, cyclic, has_side, M, up, enabled, carried):
    """The chain a wall builder builds from: these edges, or, where a wall already rises (`up`) or drops from them, that
    wall's far edge when `enabled` (its height appended to `carried`). Raises Refuse when the wall is in the way and
    there is nothing to carry on from."""
    if not wall_in_the_way(verts, cyclic, M, up):
        return verts, cyclic, has_side
    goes = 'rises' if up else 'drops'
    if not enabled:
        raise E.Refuse(IN_THE_WAY.format(goes=goes, instead=CARRY_OFF))
    far = wall_far_edge(verts, cyclic, M, up)
    if far is None or wall_in_the_way(far[0], far[1], M, up):
        raise E.Refuse(f'A wall already {goes} from these edges, so the new faces would lie on it, and {CARRY_FAILED}')
    # Carry On redirects a boundary selection up or down a column. A cap can
    # already occupy its far edge. Extending there would add a third face.
    row, closed, _height = far
    if any(not E.edge_between(a, b).is_boundary for a, b in zip(row, row[1:] + (row[:1] if closed else []))):
        raise E.Refuse('The far edge of the wall already has two faces. Select an open edge to continue the wall')
    carried.append(far[2])
    return far[0], far[1], True


def carried_note(carried, up, t):
    """The report's words for chains built on from a wall's far edge, or ''."""
    if not carried:
        return ''
    far = 'top' if up else 'foot'
    goes = 'rises' if up else 'drops'
    many = len(carried) > 1
    return (f"; a wall already {goes} from the selected edges, so {'these' if many else 'it'} carried on from "
            f"{'their' if many else 'its'} {far}, {max(carried) / t:.3g} tiles {'up' if up else 'down'}")


def chain_out(ob, verts, cyclic, has_side, flip=False):
    """Per-vertex plan direction leading away from the faces a chain borders: the way a wall on these edges
    would face is towards the ground it stands on, so Out is the other way; at the foot or top of an existing
    wall, Out continues in front of it. A loose chain leads to its right."""
    front = chain_front(ob, verts, cyclic, has_side, True, flip)
    wall = E.wall_facing_sign(verts, cyclic, ob.matrix_world, front) is not None
    return front if wall else [-f for f in front]


def chain_front(ob, verts, cyclic, has_side, up, flip):
    """Per-vertex plan direction the new wall faces. An existing steep wall along the edges keeps
    facing its way; otherwise an Up wall faces the ground it stands on and a Down wall faces away
    from the ledge it drops from; a wire chain faces its right-hand side (outwards for a loop drawn
    anticlockwise)."""
    M = ob.matrix_world
    W = [M @ v.co for v in verts]
    right = E.mitre_normals(W, cyclic)
    sign = E.wall_facing_sign(verts, cyclic, M, right)     # edge by edge, so a closed loop of walls too
    if sign is None:
        sign = (-1 if up else 1) if has_side else 1
    if flip:
        sign = -sign
    return [r * sign for r in right]


STITCH_WHEN_BLOCKED = ('When the new faces would run into another part of the level across a gap (the bank on the '
                       'other side, the plaza a path was heading for), stitch the selected open edge to the open '
                       'edge that faces it instead, as Stitch Edges does. Off: the build is refused and the mesh '
                       'left as it was')


def _stepped(op):
    """Whether Wall from Edges builds a stepped wall: a Height at End other than its Height."""
    return op.height_end > 0 and abs(op.height_end - op.height) > 1e-6


class PS1_OT_wall_from_edges(bpy.types.Operator):
    """Grow a wall up or down from the selected edges inside this mesh. The edges become the wall's
foot (Up) or top (Down), so it shares their vertices; rows follow the wall-course rule. With a Height at End,
a stepped wall that climbs or drops along the run in whole steps"""
    bl_idname = 'ps1.wall_from_edges'
    bl_label = 'Wall from Edges'
    check_generated_geometry = E.WALL_CHECKS      # a wall may stand on an edge inside a floor, on purpose
    bl_options = {'REGISTER', 'UNDO'}

    direction: EnumProperty(name='Direction', items=[
        ('UP', 'Up', 'The edges are the foot: a wall or cliff rising from the ground they border'),
        ('DOWN', 'Down', 'The edges are the top: a cliff dropping from the ledge they border')], default='UP')
    height: FloatProperty(name='Height (tiles)', step=25, default=2.0, min=0.05, max=200.0,
                          description='How far the wall rises from the selected edges (Up) or drops from them (Down). '
                                      'A stepped wall starts at this height')
    lean: FloatProperty(name='Lean', subtype='ANGLE', default=0.0, min=0.0, max=math.radians(60),
                        description='Lean the wall back. Built walls are upright; natural rock in Spyro 1 leans back '
                                    'about 7 to 12 degrees. A lean that would fold at an inside corner or across a '
                                    'narrow gap is held to the most that fits, and the report says so')
    panel: FloatProperty(name='Wall Panel Target (tiles)', step=25, default=2.0, min=0.0, max=50.0,
                         description="Rows aim for this height: the wall gets the nearest whole number of rows (a 5-tile wall at 2 has 2 rows of 2.5), never thinner than the game's wall course. 0: the course")
    row_spacing: FloatProperty(name='Wall Row Spacing (tiles)', step=25, default=0.0, min=0.0, max=50.0,
                               description='0 keeps the wall-course and panel rules. Positive values override '
                                           'them with a target row height; equal rows keep the full height')
    level: BoolProperty(name='Level Far Edge', default=False,
                        description='Make the far edge flat (highest point + Height for Up, lowest - Height for Down) '
                                    'instead of following the selected edges')
    far: EnumProperty(name='Far Edge', items=[
        ('OPEN', 'Open', 'Leave the far edge open, ready for the next tool'),
        ('PAVED', 'Paved Ring', 'A flat Paving ring along the far edge (behind the top of an Up wall, in front of the '
                                'foot of a Down wall)'),
        ('LEDGE', 'Grass Ledge', 'A flat Grass ledge along the far edge')], default='OPEN')
    far_width: FloatProperty(name='Far Edge Width (tiles)', step=25, default=1.0, min=0.05, max=50.0, description="How wide the ring or ledge along the far edge is (tiles). Not used when Far Edge is Open")
    wobble: FloatProperty(name='Edge Wobble (tiles)', step=5, default=0.0, min=0.0, max=2.0,
                          description='Push each vertex along the wall\'s top in or out by up to this much (seeded), '
                                      'the rows below it in proportion, so the wall leans a little differently along '
                                      'its length, for a hand-made, uneven edge. Its foot stays where it is. 0: even')
    seed: IntProperty(name='Seed', default=0, min=0, max=2**31 - 1,
                      description='Repeat the same Edge Wobble with the same selection and settings')
    flip: BoolProperty(name='Flip Facing', default=False,
                       description='Make the wall face the other way (and lean the other way)')
    carry_on: BoolProperty(name='Carry On from the Wall', default=True, description=CARRY_ON)
    # from Extrude Edges by Tiles' Up and Down: declared last, so the seeded sweeps
    # keep their draws for the settings above
    height_end: FloatProperty(name='Height at End (tiles)', step=25, default=0.0, min=0.0, max=200.0,
                              description='0 keeps one height. Otherwise the wall climbs (or drops) along the run from '
                                          'Height at its start to this at its end, in whole steps of Step: a terraced '
                                          'retaining wall, one panel per edge, a quad and a triangle where the height '
                                          'changes. Lean, Edge Wobble, Level Far Edge and the far edge strip are not '
                                          'used on a stepped wall')
    step: FloatProperty(name='Step (tiles)', step=25, default=0.5, min=0.05, max=10.0,
                        description='Height of each step of a stepped wall. The levels terrace in halves and whole '
                                    'tiles; stairs rise 0.25 to 0.5')
    swap_ends: BoolProperty(name='Swap Ends', default=False,
                            description='Stepped wall: start from the other end of the run')
    rows: IntProperty(name='Rows', default=0, min=0, max=64,
                      description='0: the Row Spacing and Wall Panel Target rules (or, with Square Rows, as many rows '
                                  'as make square faces). Otherwise exactly this many equal rows')
    square_rows: BoolProperty(name='Square Rows', default=False,
                              description="Rows 0: make each row as tall as the run's own edges are long, so the new "
                                          "faces come out square")
    cut_run: FloatProperty(name='Cut the Run (tiles)', step=25, default=0.0, min=0.0, max=16.0,
                           description='Loop-cut each selected edge longer than this into equal parts about this '
                                       'long first, so the new faces are not long strips. The cuts carry on across '
                                       'the quads beside the run, as a loop cut does. 0: the edges as they are')
    surface: EnumProperty(name='Surface', items=[
        ('rock', 'Rock', ''), ('exterior', 'Exterior', ''), ('paving', 'Paving', ''), ('grass', 'Grass', ''),
        ('floor', 'Floor', '')], default='rock', description="The wall faces' surface role")

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'direction', expand=True)
        lay.prop(self, 'height')
        lay.prop(self, 'height_end')
        stepped = _stepped(self)
        if stepped:
            row = lay.row(align=True)
            row.prop(self, 'step')
            row.prop(self, 'swap_ends', toggle=True)
        col = lay.column()
        col.enabled = not stepped
        col.prop(self, 'lean')
        row = col.row(align=True)
        row.prop(self, 'wobble')
        sub = row.row(align=True)
        sub.enabled = self.wobble > 0
        sub.prop(self, 'seed')
        _draw_rows(self, col)
        rules = col.column()
        rules.enabled = self.rows == 0 and not self.square_rows
        rules.prop(self, 'row_spacing')
        row = rules.row()
        row.enabled = self.row_spacing == 0
        row.prop(self, 'panel')
        for p in ('level', 'far'):
            col.prop(self, p)
        if self.far != 'OPEN':
            col.prop(self, 'far_width')
        lay.prop(self, 'cut_run')
        lay.prop(self, 'surface')
        lay.prop(self, 'flip')
        lay.prop(self, 'carry_on')

    def execute(self, context):
        # an Edge Wobble that would run the wall into the level halves, then goes
        wobble = 0.0 if _stepped(self) else self.wobble
        tries = [{'_wobble_used': w} for w in ((wobble / 2, 0.0) if wobble else ())]
        return E.held_retries(self, context, self._build, tries, retry_refusals=True, _wobble_used=wobble)

    @E.guarded
    def _build(self, context):
        ob, bm, paint, t = E.start(context)
        cut = cut_long_edges(bm, ob.matrix_world, self.cut_run * t) if self.cut_run else 0
        standing = E.upright_edges(bm, ob.matrix_world)
        try:
            chains = E.selected_chains(bm, ob.matrix_world, leave_out=standing)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        spacing, course, _step, _rise = E.game_profile(context)
        up = self.direction == 'UP'
        stepped = _stepped(self)
        n_rows = self.rows or E.row_count(self.height, course, self.panel, self.row_spacing)
        keep, moved, leans, widths, carried = [], 0, [], [], []
        for verts, cyclic, has_side in chains:
            if len(verts) < 2:
                continue
            verts, cyclic, has_side = past_wall(verts, cyclic, has_side, ob.matrix_world, up, self.carry_on, carried)
            example = _example_face(verts)
            front = chain_front(ob, verts, cyclic, has_side, up, self.flip)
            if stepped:
                run, front_run = ((list(verts), list(front)) if not self.swap_ends else
                                  (list(reversed(verts)), list(reversed(front))))
                _faces, crest = build_stepped_wall(paint, ob, run, cyclic, front_run, self.height * t,
                                                   self.height_end * t, self.step * t, self.surface, up, example)
                keep += [E.edge_between(a, b) for a, b in crest]
                continue
            chain_rows = n_rows
            if not self.rows and self.square_rows:
                W = [ob.matrix_world @ v.co for v in verts]
                segs = [(W[(i + 1) % len(W)] - W[i]).length for i in range(len(W) if cyclic else len(W) - 1)]
                chain_rows = max(1, int(round(self.height * t / max(sum(segs) / len(segs), 1e-6))))
            rows = build_wall(paint, ob, verts, cyclic, front, self.height * t, chain_rows, self.lean, self.level, up,
                              held=leans)
            if self._wobble_used:
                moved += wobble_rows(ob, rows, front, cyclic, self._wobble_used * t, self.seed + len(keep))
            face_rows(paint, ob, rows, cyclic, front, self.surface, up, example)
            far_row = rows[-1]
            if self.far != 'OPEN':
                direction = [-f if up else f for f in front]
                role = 'paving' if self.far == 'PAVED' else 'grass'
                what = 'paved ring' if self.far == 'PAVED' else 'grass ledge'
                try:
                    _faces, far_row = build_strip(paint, ob, far_row, cyclic, direction, self.far_width * t,
                                                  spacing * t, role, example, what=what)
                except Fold as exc:
                    # the widest strip that fits, in whole quarter tiles, or none:
                    # the strip is planned before any of it is made, so the wall stands as built
                    width = math.floor(exc.scale * self.far_width / 0.25 + 1e-6) * 0.25
                    if width >= 0.25:
                        try:
                            _faces, far_row = build_strip(paint, ob, far_row, cyclic, direction, width * t,
                                                          spacing * t, role, example, what=what)
                        except Fold:
                            width = 0.0
                    widths.append(width)
            n = len(far_row)
            keep += [E.edge_between(far_row[i], far_row[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
        E.finish(ob, bm, select=[e for e in keep if e is not None])
        E.record(ob, 'wall_from_edges', self)
        E.remember_carry_on(ob, 'wall_from_edges', [e for e in keep if e is not None])
        if stepped:
            msg = (f"{E.plural(len(paint.faces), 'face')} added: a stepped wall from {self.height:g} to "
                   f"{self.height_end:g} tiles {self.direction.lower()} in steps of {self.step:g}; the crest is "
                   f"selected")
        else:
            msg = f"{E.plural(len(paint.faces), 'face')} added in {E.plural(n_rows, 'row')}; the far edge is selected"
        msg += (f"; {E.plural(cut, 'long edge')} cut first" if cut else '') + carried_note(carried, up, t)
        kind = {'INFO'}
        if self.wobble and not stepped:
            msg += f"; Edge Wobble moved {E.plural(moved, 'vertex', 'vertices')} along the top"
            if self._wobble_used < self.wobble:
                kind = {'WARNING'}
                msg += (f" (held to {self._wobble_used:.3g} tiles from {self.wobble:.3g}: more would not fit)"
                        if self._wobble_used else " (none: any would not fit here)")
        least = min(leans, default=self.lean)
        if least < self.lean - 1e-9:
            kind = {'WARNING'}
            msg += (f"; Lean held to {round(math.degrees(least)):g} degrees from {round(math.degrees(self.lean), 1):g}"
                    if least > 0 else "; built upright (no Lean)")
            msg += ': more would fold over itself at an inside corner or across a narrow gap here'
        if widths:
            kind = {'WARNING'}
            what = 'paved ring' if self.far == 'PAVED' else 'grass ledge'
            least = min(widths)
            msg += (f"; the {what} held to {least:g} tiles from {self.far_width:g}: more" if least > 0 else
                    f"; no {what}: any") + ' would fold at an inside corner or across a narrow gap here'
        if standing:
            kind = {'WARNING'}
            msg += (f". {E.plural(len(standing), 'upright edge')} left out (the side of a wall or of an opening): a "
                    f"wall grows from level or sloping edges")
        self._said = (kind, msg)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Rim Cap
# ---------------------------------------------------------------------------

def _top_faces(e, M):
    normals = E.normal_matrix(M)
    return [f for f in e.link_faces if not E.is_vertical(f, M) and (normals @ f.normal).z > 0]


def cut_ring(bm, chain, cyclic, M, width):
    """Split the top faces along a chain into a ring `width` (world units) wide. Returns
    (ring faces, clean): clean is False when some faces could not be cut and were used whole.

    Straight runs: each top face is cut parallel to the chain. A convex corner (one face turning
    the corner) becomes three quads round a new inner vertex, so the ring stays all quads."""
    n = len(chain)
    seg = n if cyclic else n - 1
    edges = [E.edge_between(chain[i], chain[(i + 1) % n]) for i in range(seg)]
    tops = []
    for e in edges:
        fs = _top_faces(e, M) if e is not None else []
        if len(fs) != 1:
            return [], False
        tops.append(fs[0])
    chain_set = set(edges)
    inv = M.inverted_safe()
    clean = True

    def before(i):
        return tops[i - 1] if (cyclic or i > 0) else None

    def after(i):
        return tops[i] if i < seg else None

    newv = {}
    corner = {}
    created = []
    for i, v in enumerate(chain):
        fb, fa = before(i), after(i)
        if fb is not None and fb is fa:
            corner[i] = fb
            continue
        faces = [f for f in (fb, fa) if f is not None]
        cands = [e for e in v.link_edges if e not in chain_set and all(e in f.edges for f in faces)]
        if len(cands) != 1:
            newv[v] = None
            clean = False
            continue
        e = cands[0]
        o = e.other_vert(v)
        L = (M @ o.co - M @ v.co).length
        if L <= width * 1.15:
            newv[v] = o                 # already about the ring's width: the face is used whole
            continue
        _ne, nv = bmesh.utils.edge_split(e, v, width / L)
        newv[v] = nv
        created.append(nv)
    ring = []
    done = set()
    for i, F in corner.items():
        a, v, b = chain[i - 1], chain[i], chain[(i + 1) % n]
        na, nb = newv.get(a), newv.get(b)
        others = [x for x in F.verts if x not in (a, v, b, na, nb)]
        if na is None or nb is None or len(others) != 1 or len(F.verts) != 6:
            ring.append(F)
            done.add(F)
            clean = False
            continue
        c = others[0]
        F.normal_update()
        normal = F.normal.copy()
        p_world = (M @ v.co) + (M @ na.co - M @ a.co) + (M @ nb.co - M @ b.co)
        p = bm.verts.new(inv @ p_world)
        made = []
        for quad in ((a, v, p, na), (v, b, nb, p), (na, p, nb, c)):
            try:
                g = bm.faces.new(quad, F)
            except ValueError:
                continue
            for loop in g.loops:            # carry UV and colour from the corner face's matching corner
                src = next((lo for lo in F.loops if lo.vert is loop.vert), None)
                if src is not None:
                    loop.copy_from(src)
            g.normal_update()
            if g.normal.dot(normal) < 0:
                g.normal_flip()
            made.append(g)
        if len(made) == 3:
            bm.faces.remove(F)
            ring += made[:2]
        else:
            for g in made:
                bm.faces.remove(g)
            bm.verts.remove(p)
            ring.append(F)
            clean = False
        done.add(F)
    for k, f in enumerate(tops):
        if f in done or not f.is_valid:
            continue
        a, b = chain[k], chain[(k + 1) % n]
        va, vb = newv.get(a), newv.get(b)
        if va is None or vb is None:
            ring.append(f)
            continue
        if va in f.verts and vb in f.verts and E.edge_between(va, vb) is None:
            try:
                f1, _l = bmesh.utils.face_split(f, va, vb)
            except ValueError:
                ring.append(f)
                continue
            ring.append(f if a in f.verts else f1)
        else:
            ring.append(f)
    ring = list(dict.fromkeys(g for g in ring if g.is_valid))
    if _close_pinches(ring, M):
        clean = False
    # A split edge at the end of the chain also belongs to a face beyond the ring (a hidden one, or ground
    # past the last selected edge): that face gained a corner and would stay a 5-gon. A face used whole can be
    # split the same way (its neighbour's strip cut one of its edges): every piece of it stays in the ring. A piece
    # is found by the edge the split made between it and the face it came from. (Not a bmesh layer: adding one
    # invalidates every face and vertex the caller still holds.)
    inside = set(ring)
    faces_before, edges_before = set(bm.faces), set(bm.edges)
    E.split_ngons_at([nv for nv in created if nv.is_valid])
    pieces = [g for g in bm.faces if g not in faces_before]
    grown = True
    while grown:
        grown = False
        for g in pieces:
            if g in inside:
                continue
            if any(e not in edges_before and any(h in inside for h in e.link_faces if h is not g) for e in g.edges):
                inside.add(g)
                ring.append(g)
                grown = True
    return [g for g in dict.fromkeys(ring) if g.is_valid], clean


def _close_pinches(ring, M):
    """Make the ring one region joined by its edges, never by a lone vertex. At an inside corner the faces either
    side of the corner were used whole, and they touch only at the corner, with the floor face between them left
    out: raised into a parapet, four walls would then stand on one vertical edge. The top faces that join two ring
    faces round such a vertex join the ring, whole. Returns True when it added any."""
    inside = set(ring)
    added = False
    for _round in range(4):
        counts = {}
        # in ring order, not set order (memory addresses): the faces that join are added to the ring, and so built
        # into the parapet, in the order their corners are counted here, the same every run
        for f in ring:
            for e in f.edges:
                if sum(1 for g in e.link_faces if g in inside) == 1:
                    for v in e.verts:
                        counts[v] = counts.get(v, 0) + 1
        joins = []
        for v, k in counts.items():
            if k <= 2:
                continue
            for f in v.link_faces:
                if f in inside or f in joins or not _top_face(f, M):
                    continue
                if sum(1 for e in f.edges if any(g in inside for g in e.link_faces if g is not f)) >= 2:
                    joins.append(f)
        if not joins:
            break
        for f in joins:
            inside.add(f)
            ring.append(f)
        added = True
    return added


def _top_face(f, M):
    return not E.is_vertical(f, M) and (E.normal_matrix(M) @ f.normal).z > 0


class PS1_OT_rim_cap(bpy.types.Operator):
    """Along a wall's selected top edges: cut a Paving ring into the ground behind it, or raise a low
parapet. With no ground behind the edges, a new flat ring is added. Both options join the mesh being edited"""
    bl_idname = 'ps1.rim_cap'
    check_generated_geometry = True
    bl_label = 'Rim Cap'
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name='Cap', items=[
        ('RING', 'Paved Ring', 'A flat Paving ring along the edges'),
        ('PARAPET', 'Parapet', 'A low wall raised from the ring')], default='RING')
    height: FloatProperty(name='Parapet Height (tiles)', step=25, default=0.75, min=0.05, max=10.0, description="How tall the parapet wall is (tiles). Used when Cap is Parapet")
    width: FloatProperty(name='Width (tiles)', step=25, default=0.5, min=0.05, max=20.0, description="How wide the paved ring or the parapet wall is (tiles)")

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        self.layout.prop(self, 'kind', expand=True)
        self.layout.prop(self, 'width')
        if self.kind == 'PARAPET':
            self.layout.prop(self, 'height')

    @E.guarded
    def execute(self, context):
        ob, bm, paint, t = E.start(context)
        M = ob.matrix_world
        try:
            chains = E.selected_chains(bm, M)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        ring_faces, notes = [], []
        for verts, cyclic, has_side in chains:
            if len(verts) < 2:
                continue
            has_top = all(_top_faces(e, M) for e in
                          (E.edge_between(verts[i], verts[(i + 1) % len(verts)])
                           for i in range(len(verts) if cyclic else len(verts) - 1)) if e is not None)
            if has_top:
                ring, ok = cut_ring(bm, verts, cyclic, M, self.width * t)
                if not ring:
                    notes.append('the edges have no single ground face behind them')
                if not ok:
                    notes.append('some ground behind the edge is not a simple row of faces, so its faces were '
                                 'used whole')
                for f in ring:
                    paint.set_role(f, 'paving')
                ring_faces += ring
            else:
                front = chain_front(ob, verts, cyclic, False, True, False)
                wall = E.wall_facing_sign(verts, cyclic, M, front) is not None
                back = [-f for f in front] if wall else front
                faces, _outer = build_strip(paint, ob, verts, cyclic, back, self.width * t, self.width * t,
                                            'paving', _example_face(verts), what='ring')
                ring_faces += faces
        if not ring_faces:
            raise E.Refuse('No ring faces were made: ' + (notes[0] if notes else
                           'select the open or top edge run of a ledge, terrace or wall'))
        bm.normal_update()
        selected = list(ring_faces)
        if self.kind == 'PARAPET':
            from . import edit_faces
            _spacing, course, _s, _r = E.game_profile(context)
            # Raise the complete ring region once: multiple selected runs remain supported.
            raised = edit_faces.raise_region(paint, ob, ring_faces, self.height * t, course, 2.0, 0.0,
                                             wall_role='rock', top_role='paving', steady=True)
            selected = raised['top']
        E.finish(ob, bm, select=selected)
        E.record(ob, 'rim_cap', self)
        msg = f"{len(ring_faces)} ring faces" + (" raised into a parapet" if self.kind == 'PARAPET' else " set to Paving")
        if notes:
            msg += '; ' + notes[0]
        self._said = ({'INFO'}, msg)          # said once the result check lets it stand (guarded)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Two edge runs: steps, ramps, bridges
# ---------------------------------------------------------------------------

def two_runs(bm, M):
    chains = E.selected_chains(bm, M)
    runs = [c for c in chains if not c[1] and len(c[0]) >= 2]
    if len(runs) != 2 or len(chains) != 2:
        loops = len(chains) - len([c for c in chains if not c[1]])
        raise ValueError(f"Select exactly two separate open edge runs, one at each end (Edge Select, 2); this "
                         f"selection has {E.plural(len(chains), 'run')}"
                         + (f", {E.plural(loops, 'closed loop')} among them" if loops else ''))
    A, B = list(runs[0][0]), list(runs[1][0])
    WA = [M @ v.co for v in A]
    WB = [M @ v.co for v in B]
    if (WA[0] - WB[0]).length + (WA[-1] - WB[-1]).length > (WA[0] - WB[-1]).length + (WA[-1] - WB[0]).length:
        B.reverse()
    return A, B


def _sample(points, params, s):
    """Point at normalized arc parameter s along a polyline with parameters `params`."""
    for i in range(len(points) - 1):
        if s <= params[i + 1] or i == len(points) - 2:
            seg = params[i + 1] - params[i]
            f = 0.0 if seg <= 1e-12 else min(max((s - params[i]) / seg, 0.0), 1.0)
            return points[i].lerp(points[i + 1], f)
    return points[-1].copy()


def _params(points):
    c = E.cumulative(points)
    total = c[-1] or 1.0
    return [x / total for x in c]


def delete_between(bm, M, A, B):
    """Delete faces lying between two runs in plan (and within their heights). Returns count."""
    from . import ground
    WA = [M @ v.co for v in A]
    WB = [M @ v.co for v in B]
    loop = [(p.x, p.y) for p in WA] + [(p.x, p.y) for p in reversed(WB)]
    zs = [p.z for p in WA + WB]
    zlo, zhi = min(zs), max(zs)
    keep = set(A) | set(B)
    span = max((WA[0] - WA[-1]).length, (WB[0] - WB[-1]).length, 1e-6)
    eps = 1e-3 * span

    def inside(p):
        if ground.point_in_poly((p.x, p.y), loop):
            return True
        return any(ground.dist_point_seg((p.x, p.y), loop[i], loop[(i + 1) % len(loop)]) <= eps
                   for i in range(len(loop)))

    doomed = []
    # every face between the runs lies inside their bounds: only those faces get the exact test (a pass over every
    # face of a big level, each against the whole outline, was most of an F9 change's time)
    lo = Vector((min(x for x, _y in loop), min(y for _x, y in loop), zlo))
    hi = Vector((max(x for x, _y in loop), max(y for _x, y in loop), zhi))
    for f in E.faces_in_box(bm, M, lo, hi, pad=eps):
        if f.hide:
            continue
        pts = [M @ v.co for v in f.verts]
        if not all(zlo - eps <= p.z <= zhi + eps for p in pts):
            continue
        if all(inside(p) for p in pts) and inside(M @ f.calc_center_median()):
            doomed.append(f)
    if doomed:
        their_edges = {e for f in doomed for e in f.edges}
        their_verts = {v for f in doomed for v in f.verts}
        bmesh.ops.delete(bm, geom=doomed, context='FACES_ONLY')
        # only what the deleted faces leave loose; the runs and anything else in the mesh stay
        E.remove_loose(bm, their_edges, their_verts, keep_edge=lambda e: e.verts[0] in keep and e.verts[1] in keep,
                       keep=keep)
    return len(doomed)


def stations_between(paint, ob, A, B, stations, role_fn, example=None, by_index=False):
    """Rows of vertices between run A (station 0) and run B (last station).
    stations: [(f, g)] with f the plan fraction from A to B and g the height fraction from A's
    height to B's. Intermediate rows have as many vertices as A; the last row joins B (zipped
    when B has a different count). `by_index`: B has A's vertex count and each vertex of A leads to the same
    vertex of B (a run offset point for point); otherwise B is resampled along its length at A's parameters.
    Returns (rows, faces) where rows[-1] is B."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    WA = [M @ v.co for v in A]
    WB = [M @ v.co for v in B]
    if by_index and len(A) == len(B):
        Bs = list(WB)
    else:
        pa, pb = _params(WA), _params(WB)
        Bs = [_sample(WB, pb, s) for s in pa]          # B resampled at A's parameters
    rows = [list(A)]
    for f, g in stations[1:-1]:
        row = []
        for p, q in zip(WA, Bs):
            xy = p.lerp(q, f)
            z = p.z + (q.z - p.z) * g
            row.append(paint.bm.verts.new(inv @ Vector((xy.x, xy.y, z))))
        rows.append(row)
    faces = []
    n = len(A)
    for k in range(len(rows) - 1):
        role = role_fn(k)
        for i in range(n - 1):
            quad = [rows[k][i], rows[k][i + 1], rows[k + 1][i + 1], rows[k + 1][i]]
            pts = [M @ v.co for v in quad]
            fc = paint.face(quad, role, example, 1.0, paint.flat_uvs(pts) if _flatish(pts) else
                            paint.wall_uvs(pts, [0, (pts[1] - pts[0]).length, (pts[2] - pts[3]).length, 0]))
            if fc is not None:
                faces.append(fc)
    last = rows[-1]
    role = role_fn(len(rows) - 1)
    if len(last) == len(B):
        for i in range(n - 1):
            quad = [last[i], last[i + 1], B[i + 1], B[i]]
            fc = paint.face(quad, role, example, 1.0, paint.flat_uvs([M @ v.co for v in quad]))
            if fc is not None:
                faces.append(fc)
    else:
        faces += E.zip_rows(paint, last, B, role, example, 1.0,
                            lambda vs: paint.flat_uvs([M @ v.co for v in vs]))
    rows.append(list(B))
    return rows, faces


def _flatish(pts):
    zs = [p.z for p in pts]
    xy = max((a - b).to_2d().length for a in pts for b in pts)
    return (max(zs) - min(zs)) <= 0.5 * max(xy, 1e-9)


SHAPES = [
    ('STRAIGHT', 'Straight', 'An even slope from run to run'),
    ('CONCAVE', 'Gentle Start', 'Gentle at the lower run and steepening toward the top, like a flared foot'),
    ('CONVEX', 'Gentle Finish', 'Steep at the lower run and flattening onto the upper run, like a rounded shoulder'),
    ('S_CURVE', 'S-Curve', 'Gentle at both ends and steepest in the middle (the Grade Path ease)')]


def _ease(shape, u):
    if shape == 'CONCAVE':
        return u * u
    if shape == 'CONVEX':
        return 1.0 - (1.0 - u) ** 2
    if shape == 'S_CURVE':
        return u * u * (3.0 - 2.0 * u)
    return u


def plan_length(WA, WB):
    """Distance between the two runs on the ground plan (ends averaged), in world units."""
    return sum((E.flat(WA[0] - WB[0]).length, E.flat(WA[-1] - WB[-1]).length)) / 2


def landing_fractions(plan, first, last, least=0.0):
    """Plan fractions for two flat stretches (world units along the ground), never more than 80% together, and the
    names of those left out: a landing under `least` (a tenth of a tile) is left out, as its row can lie within a
    T-junction's distance of the next (Flat End 0.038 tiles left two; between a 1-edge and a 5-edge run, 0.06 one)."""
    fa, fb = max(0.0, first) / plan, max(0.0, last) / plan
    over = fa + fb
    if over > 0.8:
        fa, fb = fa * 0.8 / over, fb * 0.8 / over
    dropped = []
    if 0 < fa * plan < least:
        fa = 0.0
        dropped.append('start')
    if 0 < fb * plan < least:
        fb = 0.0
        dropped.append('end')
    return fa, fb, over > 0.8, dropped


def slope_stations(n, shape, fa, fb, mirror=False, na=1, nb=1):
    """[(f, g)] from run A (0, 0) to run B (1, 1): a flat landing fa of the plan, n rows eased by `shape`, a
    flat landing fb. `mirror` builds it from the other end, for when run A is the upper run. The landings have na and
    nb equal rows: one long face beside a tile grid met its vertices along an edge (T-junctions)."""
    st = [(0.0, 0.0)]
    if fa > 0:
        st += [(fa * k / na, 0.0) for k in range(1, na + 1)]
    for k in range(1, n + 1):
        u = k / n
        st.append((1.0 - fb if k == n else fa + (1.0 - fa - fb) * u, _ease(shape, u)))
    if fb > 0:
        st += [(1.0 - fb + fb * k / nb, 1.0) for k in range(1, nb)] + [(1.0, 1.0)]
    if mirror:
        st = [(1.0 - f, 1.0 - g) for f, g in reversed(st)]
        st[0], st[-1] = (0.0, 0.0), (1.0, 1.0)
    return st


def _arch(shape, u, hump, span):
    """Arch height at fraction u of its span as a share of the crown (1 at the middle, 0 at the ends)."""
    if shape == 'CIRCLE':
        h = abs(hump)
        if h < 1e-9 or span < 1e-9:
            return 0.0
        if h >= span / 2.0:                      # taller than a semicircle cannot be a circle over the gap:
            return math.sqrt(max(0.0, 1.0 - (2.0 * u - 1.0) ** 2))      # use the half-ellipse with the same crown
        radius = (span * span / 4.0 + h * h) / (2.0 * h)
        x = (u - 0.5) * span
        return max(0.0, math.sqrt(max(radius * radius - x * x, 0.0)) - (radius - h)) / h
    if shape == 'PEAK':
        return 1.0 - abs(2.0 * u - 1.0)
    if shape == 'PLATEAU':
        w = min(1.0, min(u, 1.0 - u) / 0.3)
        return w * w * (3.0 - 2.0 * w)
    return 4.0 * u * (1.0 - u)


def steepest(rows, M):
    """Steepest grade between consecutive rows, in degrees (0 for a level surface)."""
    best = 0.0
    for r0, r1 in zip(rows, rows[1:]):
        for a, b in zip(r0, r1):
            pa, pb = M @ a.co, M @ b.co
            run = E.flat(pb - pa).length
            rise = abs(pb.z - pa.z)
            if run > 1e-9 or rise > 1e-9:
                best = max(best, math.degrees(math.atan2(rise, run)))
    return best


def grade_text(angle):
    if angle < 0.05:
        return 'level'
    return f"steepest {angle:.0f} degrees (1 in {1 / math.tan(math.radians(angle)):.1f})" if angle < 89.9 else \
        'steepest: vertical'


STEEP_NOTE = ('steeper than 45 degrees: Spyro 1 walkable banks are 37 degrees at the median, and Stairs (Style '
              'Block Steps) suits a drop this steep')
STEEP_DECK = ('steeper than 45 degrees: Spyro 1 walkable banks are 37 degrees at the median. A lower Arch or '
              'longer Flat Ends would ease it')


class _Ground:
    """Height of the surface already there, under a point, for walls that should end on it."""

    def __init__(self, context, ob, bm, M, t, runs):
        from . import edit_points
        pts = [M @ v.co for run in runs for v in run]
        lo = (min(p.x for p in pts) - t, min(p.y for p in pts) - t)
        hi = (max(p.x for p in pts) + t, max(p.y for p in pts) + t)
        self.trees = edit_points._surface_trees(context, ob, bm, M, set(), True, (lo, hi))
        self.cast = edit_points._cast
        self.t = t

    def height(self, P, out, z):
        """The ground height just outside the point P (world), judged from height z: the surface below z, or,
        from inside a hillside, the surface above it. None when nothing is found."""
        if not self.trees:
            return None
        t = self.t
        o = P + out * (0.05 * t)
        hit = self.cast(self.trees, Vector((o.x, o.y, z + 0.05 * t)), -UP)
        if hit is not None:
            return hit[0].z
        up = self.cast(self.trees, Vector((o.x, o.y, z - 0.02 * t)), UP)
        if up is not None and up[3] <= 3.0 * t and up[1] is not None and up[1].z > 0.3:
            return up[0].z         # inside a hillside: the terrain is above the point
        return None

    def floor(self, P, out, ztop, zb):
        """Where a wall under the point P (world) should end: on the ground just outside it, never above
        `ztop`. Falls back to `zb`, the bottom run's height, when the ground cannot be found."""
        g = self.height(P, out, ztop)
        if g is None or g < zb - self.t:
            return zb
        return min(g, ztop)            # ground above the step: no wall is needed there, so the foot is the top

    def buried(self, pts, out):
        """True when every point is at or below the ground beside it: a wall there would sit inside the hill."""
        for p in pts:
            g = self.height(p, out, p.z)
            if g is None or p.z > g + 0.02 * self.t:
                return False
        return True


def orient_up(faces, M, center=None, toward=None, riser=0.3):
    """Treads face up. A riser faces the bottom run, where you climb from: towards `center` (the middle of that run,
    which suits a straight one), or along `toward(face)`, a plan direction, where the run bends round (a centre
    is then on the wrong side of some risers). A face counts as a riser when its normal is flatter than `riser`
    (its z, as a fraction of its length); a slope has no risers, however steep, so a ramp passes 0 and every face of
    it faces up (at 0.3 a face steeper than 73 degrees was left as the builder wound it and disagreed with the next)."""
    for f in faces:
        f.normal_update()
        n = E.normal_matrix(M) @ f.normal
        if abs(n.normalized().z) > riser:
            if n.z < 0:
                f.normal_flip()
        elif toward is not None:
            aim = toward(f)
            if aim is not None and n.dot(aim) < 0:
                f.normal_flip()
        elif center is not None:
            c = M @ f.calc_center_median()
            if n.dot(E.flat(center - c)) < 0:
                f.normal_flip()


SLIVER = 0.03          # tiles: a side wall is never thinner than this (Check Level Mesh's T-junction distance is 0.02)


def cheeks(paint, ob, rows, stations, B_world_z, example=None, steps=False, ground=None):
    """Side walls under the two ends of a flight or ramp, down to the bottom run's height or, with `ground`,
    to the surface that is actually there."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    made = []
    centre = sum((M @ v.co for r in rows for v in r), Vector()) / sum(len(r) for r in rows)
    for side in (0, -1):
        tops = [r[side] for r in rows]                 # one end vertex per station
        P = [M @ v.co for v in tops]
        zb = B_world_z[side]
        # the side wall faces away from the flight: along the run, beyond its end (the middle of a flight that bends
        # round is on the wrong side of an end)
        out = Vector()
        for r in rows:
            if len(r) > 1:
                a, b = (r[0], r[1]) if side == 0 else (r[-1], r[-2])
                out = E.flat(M @ a.co - M @ b.co)
                if out.length > 1e-9:
                    break
        if out.length <= 1e-9:
            out = E.flat(P[0] - centre)
        out = out.normalized() if out.length > 1e-9 else Vector((1, 0, 0))
        along = E.flat(P[-1] - P[0])                    # straight out from the side of the flight, for the ground
        sideways = Vector((-along.y, along.x, 0.0))     # probe: `out` can point along the flight as well
        if sideways.length > 1e-9:
            sideways.normalize()
            if sideways.dot(out) < 0:
                sideways = -sideways
        else:
            sideways = out
        feet = {}

        def foot_z(k):
            key = round(stations[k][0], 9)
            if ground is None:
                return zb
            if key not in feet:
                ztop = min(P[j].z for j, (f, _g) in enumerate(stations) if round(f, 9) == key)
                feet[key] = ground.floor(P[k], sideways, ztop, zb)
            return feet[key]

        bottoms = {}
        # A wall shorter than this would put its foot within Check Level Mesh's T-junction distance of the top
        # (0.02 tile) and make a sliver; the wall starts where the slope has risen this far, and until then the
        # foot is the top vertex itself.
        sliver = SLIVER * paint.tile

        def bot(k):
            zf = foot_z(k)
            if abs(P[k].z - zf) < sliver:
                return tops[k]
            key = round(stations[k][0], 9)          # a riser and the tread after it share one foot
            for j, (f, _g) in enumerate(stations):
                if round(f, 9) == key and abs(P[j].z - zf) < sliver:
                    return tops[j]
            if key not in bottoms:
                bottoms[key] = paint.bm.verts.new(inv @ Vector((P[k].x, P[k].y, zf)))
            return bottoms[key]

        for k in range(len(stations) - 1):
            f0, f1 = stations[k][0], stations[k + 1][0]
            if abs(f1 - f0) < 1e-9:
                continue                                   # a riser edge: no area on the side
            # this tread (or ramp segment) and, for stairs, the riser that follows it
            nxt = k + 2 if steps and k + 2 < len(stations) and abs(stations[k + 2][0] - f1) < 1e-9 else None
            if nxt is not None and bot(nxt) is not tops[nxt]:
                quad = [bot(k), bot(k + 1), tops[nxt], tops[k]]
                tri = [tops[k], tops[nxt], tops[k + 1]]
                polys = [quad, tri]
            else:
                polys = [[bot(k), bot(k + 1), tops[k + 1], tops[k]]]
            for poly in polys:
                pts = [M @ v.co for v in poly]
                if ground is not None and ground.buried(pts, sideways):
                    continue                                   # inside the hill beside the flight: no wall
                along = [(p - P[0]).to_2d().length for p in pts]
                fc = paint.face(poly, 'rock', example, 0.85, paint.wall_uvs(pts, along), 'face')
                if fc is not None:
                    _orient_world(fc, M, out)            # each side wall faces away from the flight
                    made.append(fc)
    return made


def join_ground(bm, M, t, before):
    """Join the builder's new open vertices to open geometry that was already there. Returns vertices removed."""
    from . import edit_repair
    fresh = {v for v in bm.verts if v not in before}
    return edit_repair.join_to_existing(bm, M, fresh, 0.05 * t)


# Step Size presets: the measured pairings of rise and tread (STAIR_GRAMMAR), and bigger block steps.
STEP_SIZES = (
    ('FLIGHT', 'Spyro flight (0.375 / 0.5)', 0.375, 0.5, 'The measured flight rise with half-tile treads'),
    ('HALF', 'Half-tile (0.5 / 0.5)', 0.5, 0.5, 'The Spyro 1 riser median with half-tile treads'),
    ('GENTLE', 'Gentle (0.25 / 1.25)', 0.25, 1.25, 'Low rises and long treads (Cliff Town)'),
    ('BLOCK', 'Block steps (0.75 / 1.0)', 0.75, 1.0, 'Big block steps'),
    ('BIG', 'Big blocks (1.0 / 1.5)', 1.0, 1.5, 'A whole tile per step'))
STEP_SIZE = {key: (rise, tread) for key, _label, rise, tread, _desc in STEP_SIZES}


def _step_size_items(tread):
    return [('CUSTOM', 'Custom', 'Keep the Step Height' + (' and Tread' if tread else '') + ' below as set')] + \
           [(key, label, f"{desc}: Step Height {rise:g}" + (f", Tread {tr:g}" if tread else ''))
            for key, label, rise, tr, desc in STEP_SIZES]


def step_size_hooks(height='rise', tread='tread'):
    """The update callbacks of a `step_size` preset menu whose Step Height and Tread properties are named `height`
    and `tread`: (choosing a Step Size fills in Step Height, and Tread where the tool has one; typing a Step Height,
    typing a Tread), the last two turning Step Size back to Custom when the value is not the preset's."""
    def apply(self, context):
        size = STEP_SIZE.get(self.step_size)
        if size is None:
            return
        if abs(getattr(self, height) - size[0]) > 1e-9:
            setattr(self, height, size[0])
        if tread in self.bl_rna.properties and abs(getattr(self, tread) - size[1]) > 1e-9:
            setattr(self, tread, size[1])

    def height_edited(self, context):
        size = STEP_SIZE.get(self.step_size)
        if size is not None and abs(getattr(self, height) - size[0]) > 1e-6:
            self.step_size = 'CUSTOM'

    def tread_edited(self, context):
        size = STEP_SIZE.get(self.step_size)
        if size is not None and abs(getattr(self, tread) - size[1]) > 1e-6:
            self.step_size = 'CUSTOM'
    return apply, height_edited, tread_edited


def weld_coincident(bm, matrix, fresh, distance):
    """Weld the open vertices among `fresh` onto open vertices of the mesh that were already there and sit at the
    same place (within `distance`, world units). Nothing moves further than that and no edge is split; a weld that
    would give an edge three faces is held back. Returns (vertices welded, vertices held back)."""
    from . import edit_repair
    from mathutils import kdtree
    fresh_set = set(fresh)
    movers = [v for v in dict.fromkeys(fresh) if v.is_valid and v.is_boundary]
    anchors = [v for v in bm.verts if v.is_boundary and not v.hide and v not in fresh_set]
    if not movers or not anchors:
        return 0, 0
    kd = kdtree.KDTree(len(anchors))
    for i, v in enumerate(anchors):
        kd.insert(matrix @ v.co, i)
    kd.balance()
    targetmap, taken = {}, set()
    for v in movers:
        co, j, dist = kd.find(matrix @ v.co)
        if co is None or dist > distance:
            continue
        anchor = anchors[j]
        if anchor in taken or any(e.other_vert(v) is anchor for e in v.link_edges):
            continue
        targetmap[v] = anchor
        taken.add(anchor)
    held = edit_repair._hold_overshared(targetmap)
    if targetmap:
        bmesh.ops.weld_verts(bm, targetmap=targetmap)
    return len(targetmap), len([v for v in held if v in fresh_set])


class Flight:
    """A mesh flight of block steps just built into the edit mesh (Steps between Edges, Steps from Edge, and the
    Stairs tool's Block Steps): its new faces, and what its report says."""

    def __init__(self, faces, steps, tall, removed=0, joined=0, far_edges=(), welded=0, held=0):
        self.faces, self.steps, self.tall = faces, steps, tall
        self.removed, self.joined = removed, joined
        self.far_edges, self.welded, self.held = list(far_edges), welded, held

    def report(self, bm, join=False, leading=None):
        """The operator's report, after E.finish. `leading` ('up' or 'down', a flight from one run) or None (between
        two runs, with `join`: Join to Ground was on)."""
        open_edges = E.report_open(bm, self.faces)
        if leading is None:
            return (f"{self.steps} steps of {self.tall:.2f} tiles, {len(self.faces)} faces; {self.removed} faces replaced"
                    + (f"; {E.plural(self.joined, 'vertex', 'vertices')} joined to the ground" if join else '')
                    + (f"; {open_edges} open edges where the flight meets other faces (Find Unjoined Contacts can "
                       f"weld them)" if open_edges else ''))
        return (f"{self.steps} steps of {self.tall:g} tiles, {len(self.faces)} faces, leading {leading}"
                + (f"; {E.plural(self.welded, 'vertex', 'vertices')} of its far end welded to the mesh"
                   if self.welded else '')
                + (f"; {E.plural(self.held, 'vertex', 'vertices')} left unwelded (an edge would get three faces)"
                   if self.held else '')
                + (f"; {open_edges} open edges where the flight meets other faces" if open_edges else ''))


def steps_between_runs(context, ob, paint, t, A, B, rise, count, rock_risers, side_walls, join, replace):
    """Block steps from the higher of two edge runs down to the lower, sharing both runs' vertices (A and B in
    either order, aligned end to end as two_runs leaves them). `rise` is the target step height in tiles; `count`
    makes exactly that many equal steps (0: as many as `rise` suggests). Refuses (E.Refuse) level runs and runs
    on top of each other. Returns a Flight."""
    bm = paint.bm
    M = ob.matrix_world
    za = sum((M @ v.co).z for v in A) / len(A)
    zb = sum((M @ v.co).z for v in B) / len(B)
    if za < zb:
        A, B = B, A             # two_runs already aligned them end to end, which still holds
        za, zb = zb, za
    drop = za - zb
    if drop < 0.05 * t:
        raise E.Refuse('The two runs are at the same height, so there is nothing to step down. Use Ramp between '
                       'Edges or Bridge between Edges')
    WA, WB = [M @ v.co for v in A], [M @ v.co for v in B]
    gap = sum(((WA[0] - WB[0]).to_2d().length, (WA[-1] - WB[-1]).to_2d().length)) / 2
    if gap < 0.25 * t:
        raise E.Refuse('The runs are on top of each other seen from above. Select a bottom run out in front of the '
                       'top one, where the flight should land')
    n = count if count else max(1, int(round(drop / (rise * t))))
    was_open = {e for e in bm.edges if e.is_boundary}
    removed = delete_between(bm, M, A, B) if replace else 0
    # the rim of the hole Replace Faces Between cut (a cliff between the runs, cut where the flight stands in it)
    rim = {v for e in bm.edges if e.is_boundary and e not in was_open for v in e.verts} if removed else set()
    ground = _Ground(context, ob, bm, M, t, (A, B)) if join and side_walls else None
    before = set(bm.verts)
    example = _example_face(A) or _example_face(B)
    st = [(0.0, 0.0)]
    for i in range(n):
        st.append((i / n, (i + 1) / n))
        st.append(((i + 1) / n, (i + 1) / n))
    rows, faces = stations_between(paint, ob, A, B, st,
                                   lambda k: 'rock' if rock_risers and k % 2 == 0 else 'paving', example)
    centre = sum(WB, Vector()) / len(WB)
    orient_up(faces, M, centre)
    if side_walls and len(A) >= 2:
        zbs = [WB[0].z, WB[-1].z]
        faces += cheeks(paint, ob, rows, st, zbs, example, steps=True, ground=ground)
    joined = join_ground(bm, M, t, before) if join else 0
    if not join and rim:
        stitch_cut(bm, M, t, before, rim, faces)
    return Flight([f for f in faces if f.is_valid], n, drop / n / t, removed=removed, joined=joined)


def stitch_cut(bm, M, t, before, rim, faces):
    """Join coincident contacts along a replacement cut in both directions and return the number joined.

    A vertex on either side can lie inside an edge on the other side. Split that edge to meet it and hold back
    welds that would give an edge three faces.
    """
    from . import edit_repair
    hair = 1e-3 * t
    fresh = [v for v in bm.verts if v not in before and v.is_boundary]
    joined = edit_repair.join_to_existing(bm, M, fresh, hair, only=rim)
    # the other way: a rim vertex on one of the new faces' open edges splits
    # that edge, every such vertex on it at once, and is welded to the new corner
    new_verts = {v for f in faces if f.is_valid for v in f.verts}
    rim = [v for v in rim if v.is_valid and v.is_boundary and v not in new_verts]
    if not rim:
        return joined
    W = {v: M @ v.co for v in rim}
    targetmap, made = {}, []
    for e in [e for e in bm.edges if e.is_boundary and all(v in new_verts for v in e.verts)]:
        a, b = M @ e.verts[0].co, M @ e.verts[1].co
        length = (b - a).length
        if length < 1e-9:
            continue
        on = []
        for v in rim:
            if v in targetmap:
                continue
            f = (W[v] - a).dot(b - a) / (length * length)
            if 1e-4 < f < 1 - 1e-4 and (a.lerp(b, f) - W[v]).length <= hair:
                on.append((f, v))
        start, far, done = e.verts[0], e.verts[1], 0.0
        for f, v in sorted(on, key=lambda fv: fv[0]):
            # cut what is left of the edge (from `start` to the far end) at its own fraction
            _ne, nv = bmesh.utils.edge_split(e, start, (f - done) / (1.0 - done))
            targetmap[v] = nv
            made.append(nv)
            start, done = nv, f
            e = E.edge_between(nv, far)
    _split_ngons_off_line(made)
    edit_repair._hold_overshared(targetmap)
    if targetmap:
        bmesh.ops.weld_verts(bm, targetmap=targetmap)
    return joined + len(targetmap)


def _split_ngons_off_line(verts):
    """Cut every face using one of `verts` that has more than four corners into a fan of triangles from the corner
    that leaves none of them flat. E.split_ngons_at cuts from the vertex to the corner two along, which on an edge
    split at several points in a row is the next point on the same line: a flat sliver."""
    def area(a, b, c):
        return (b.co - a.co).cross(c.co - a.co).length
    for f in {f for v in verts if v.is_valid for f in v.link_faces if len(f.verts) > 4}:
        ring = list(f.verts)
        n = len(ring)
        c = ring[max(range(n), key=lambda i: min(area(ring[i], ring[(i + k) % n], ring[(i + k + 1) % n])
                                                  for k in range(1, n - 1)))]
        current = f
        while current.is_valid and len(current.verts) > 3:
            ring = list(current.verts)
            j = ring.index(c)
            try:
                new, _loop = bmesh.utils.face_split(current, c, ring[(j + 2) % len(ring)])
            except ValueError:
                break
            current = new if len(new.verts) > 3 else current


# for the plain ramp, whose open sides may meet the ground beside it part-way along an edge (see its check)
PLAIN_RAMP_CHECKS = tuple(k for k in E.GEOMETRY_CHECKS if k != 'tees')


class _TwoRuns:
    replace: BoolProperty(name='Replace Faces Between', default=True,
                          description='Delete the faces that lie between the two runs (in plan and between their '
                                      'heights) before building, so the new surface replaces them')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def _runs(self, context):
        ob, bm, paint, t = E.start(context)
        try:
            A, B = two_runs(bm, ob.matrix_world)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return None
        return ob, bm, A, B, paint, t


class PS1_OT_ramp_between_edges(_TwoRuns, bpy.types.Operator):
    """A walkable slope (or bank) between two selected edge runs, sharing both runs' vertices"""
    bl_idname = 'ps1.ramp_between_edges'

    def check_generated_geometry(self):
        # Every variant is checked. The joined, shaped and resampled ramps against every check; the plain, unjoined
        # ramp against all but T-junctions: laid in a bank (its runs inside a surface) its sides are left open
        # beside the ground for later joining, and its rows meet the ground's edges there. Between runs that do
        # not face each other it folds through the level, which the other checks catch.
        if self.join_ground or self.shape != 'STRAIGHT' or self.length_spacing > 0:
            return True
        return PLAIN_RAMP_CHECKS
    geometry_fault_hint = ('A ramp spans the gap between two runs that face each other: select the lower run and '
                           'the upper run on the two sides of the gap (Replace Faces Between clears ground lying '
                           'between them)')
    bl_label = 'Ramp between Edges'
    bl_options = {'REGISTER', 'UNDO'}

    surface: EnumProperty(name='Surface', items=[
        ('grass', 'Grass Bank', 'A walkable grass slope'),
        ('paving', 'Paved Ramp', 'A built ramp')], default='grass')
    length_spacing: FloatProperty(name='Length Spacing (tiles)', step=25, default=0.0, min=0.0, max=50.0,
                                  description='0 uses the game spacing. Positive values target the distance '
                                              'between rows along the slope; equal rows keep both ends joined')
    shape: EnumProperty(name='Slope Shape', items=SHAPES, default='STRAIGHT',
                        description='How the height is spread along the ramp. The eased shapes need several rows '
                                    'to read, so use Length Spacing for a finer ramp')
    flat_start: FloatProperty(name='Flat Start (tiles)', step=25, default=0.0, min=0.0, max=50.0,
                              description='Target length of the level stretch at the lower run. After fitting the span, '
                                          'a landing shorter than 0.1 tiles is left out')
    flat_end: FloatProperty(name='Flat End (tiles)', step=25, default=0.0, min=0.0, max=50.0,
                            description='Target length of the level stretch at the upper run. After fitting the span, '
                                        'a landing shorter than 0.1 tiles is left out')
    side_walls: BoolProperty(name='Side Walls', default=False,
                             description='Close the two sides of the slope down to the lower run')
    join_ground: BoolProperty(name='Join to Ground', default=False,
                              description='End the side walls on the ground that is actually there instead of at '
                                          'the lower run\'s height, and join new vertices that land on open vertices '
                                          'or edges of the existing mesh, so the ramp overlaps less')

    @E.guarded
    def execute(self, context):
        got = self._runs(context)
        if got is None:
            return {'CANCELLED'}
        ob, bm, A, B, paint, t = got
        M = ob.matrix_world
        spacing, _c, _s, _r = E.game_profile(context)
        WA, WB = [M @ v.co for v in A], [M @ v.co for v in B]
        length = sum(((WA[0] - WB[0]).length, (WA[-1] - WB[-1]).length)) / 2
        if length < 0.05 * t:
            self.report({'WARNING'}, 'The two runs touch, so there is nothing to span. Select two runs with a gap between them')
            return {'CANCELLED'}
        eased = self.shape != 'STRAIGHT' or self.flat_start > 0 or self.flat_end > 0
        if eased:
            plan = plan_length(WA, WB)
            fa, fb, squeezed, dropped = landing_fractions(max(plan, 1e-9), self.flat_start * t, self.flat_end * t,
                                                          0.1 * t)
            dz = abs(sum(p.z for p in WA) / len(WA) - sum(p.z for p in WB) / len(WB))
            span = math.hypot(plan * (1.0 - fa - fb), dz)          # the slanted part, along the slope
            rows_n = (E.spaced_rows(span, self.length_spacing * t) if self.length_spacing
                      else max(1, int(round(span / (spacing * t)))))
            lower_is_a = sum(p.z for p in WA) / len(WA) <= sum(p.z for p in WB) / len(WB)
            na, nb = (max(1, round(f * plan / ((self.length_spacing or spacing) * t))) for f in (fa, fb))
            st = slope_stations(rows_n, self.shape, fa, fb, mirror=not lower_is_a, na=na, nb=nb)
        else:
            squeezed, dropped = False, []
            rows_n = (E.spaced_rows(length, self.length_spacing * t) if self.length_spacing
                      else max(1, int(round(length / (spacing * t)))))
            st = [(k / rows_n, k / rows_n) for k in range(rows_n + 1)]
        was_open = {e for e in bm.edges if e.is_boundary} if self.join_ground and self.replace else set()
        removed = delete_between(bm, M, A, B) if self.replace else 0
        rim = ({v for e in bm.edges if e.is_boundary and e not in was_open for v in e.verts}
               if removed and self.join_ground else set())
        ground = _Ground(context, ob, bm, M, t, (A, B)) if self.join_ground and self.side_walls else None
        before = set(bm.verts)
        example = _example_face(A) or _example_face(B)
        rows, faces = stations_between(paint, ob, A, B, st, lambda k: self.surface, example)
        orient_up(faces, M, riser=0.0)
        if self.side_walls:
            lo = [min(WA[0].z, WB[0].z), min(WA[-1].z, WB[-1].z)]
            faces += cheeks(paint, ob, rows, st, lo, example, ground=ground)
        angle = steepest(rows, M)
        joined = stitch_cut(bm, M, t, before, rim, faces) if rim else 0
        if self.join_ground:
            joined += join_ground(bm, M, t, before)
        faces = [f for f in faces if f.is_valid]
        E.finish(ob, bm, select=faces)
        E.record(ob, 'ramp_between_edges', self)
        msg = (f"{len(faces)} faces in {len(st) - 1} rows, {grade_text(angle)}; {removed} faces replaced"
               + (f"; {E.plural(joined, 'vertex', 'vertices')} joined to the ground" if self.join_ground else '')
               + ('; the landings were shortened to leave room for a slope' if squeezed else '')
               + (f"; Flat {' and '.join(d.title() for d in dropped)} left out: under a tenth of a tile"
                  if dropped else ''))
        if angle > 45.0:
            self.report({'WARNING'}, f"{msg}. That is {STEEP_NOTE}")
        else:
            self.report({'WARNING'} if dropped else {'INFO'}, msg)
        return {'FINISHED'}


class PS1_OT_bridge_between_edges(_TwoRuns, bpy.types.Operator):
    """A deck between two selected ledge edges, welded to both, with optional thickness and kerbs"""
    bl_idname = 'ps1.bridge_between_edges'
    check_generated_geometry = True
    bl_label = 'Bridge between Edges'
    bl_options = {'REGISTER', 'UNDO'}

    replace: BoolProperty(name='Replace Faces Between', default=False,
                          description='Delete faces lying between the two runs first (usually nothing: a bridge '
                                      'spans a gap)')
    hump: FloatProperty(name='Arch (tiles)', step=25, default=0.0, min=-10.0, max=10.0,
                        description='Raise (or sag) the middle of the deck by this much')
    length_spacing: FloatProperty(name='Length Spacing (tiles)', step=25, default=0.0, min=0.0, max=50.0,
                                  description='0 uses the game spacing. Positive values target the distance '
                                              'between deck rows; equal rows keep both ends joined. An arch '
                                              'needs at least two rows')
    arch_shape: EnumProperty(name='Arch Shape', items=[
        ('PARABOLA', 'Parabola', 'The classic even arch'),
        ('CIRCLE', 'Round', 'A true circular arc through both ends and the crown'),
        ('PEAK', 'Pitched', 'Two straight slopes that meet at a ridge'),
        ('PLATEAU', 'Hump-back', 'A flat crown with rounded shoulders')], default='PARABOLA',
        description='The profile of Arch (tiles). Round, Pitched and Hump-back need at least four rows, so the '
                    'deck is given more rows when it has fewer')
    flat_ends: FloatProperty(name='Flat Ends (tiles)', step=25, default=0.0, min=0.0, max=50.0,
                             description='Target length of level deck at each bank. The arch spans the middle. '
                                         'After fitting the span, a landing shorter than 0.1 tiles is left out')
    thickness: FloatProperty(name='Thickness (tiles)', step=25, default=0.5, min=0.0, max=10.0,
                             description='Deck sides and underside; 0 leaves a single surface')
    split_underside: BoolProperty(name='Split Underside Like Deck',default=False,
                                  description='Use the actual deck columns underneath, including unequal edge spacing; thickness must be positive')
    kerb: FloatProperty(name='Kerb Height (tiles)', step=25, default=0.0, min=0.0, max=5.0,
                        description='Raised kerbs along both sides of the deck (0 = none)')
    kerb_width: FloatProperty(name='Kerb Width (tiles)', step=25, default=0.5, min=0.05, max=5.0,
                              description='Width of the kerb along each side of the deck')

    @E.guarded
    def execute(self, context):
        got = self._runs(context)
        if got is None:
            return {'CANCELLED'}
        ob, bm, A, B, paint, t = got
        M = ob.matrix_world
        inv = M.inverted_safe()
        spacing, _c, _s, _r = E.game_profile(context)
        WA, WB = [M @ v.co for v in A], [M @ v.co for v in B]
        length = sum(((WA[0] - WB[0]).length, (WA[-1] - WB[-1]).length)) / 2
        if length < 0.05 * t:
            self.report({'WARNING'}, 'The two runs touch, so there is nothing to span. Select two runs with a gap between them')
            return {'CANCELLED'}
        hump = self.hump * t
        fa = fb = 0.0
        dropped = []
        plan = plan_length(WA, WB)
        if self.flat_ends > 0:
            fa, fb, _squeezed, dropped = landing_fractions(max(plan, 1e-9), self.flat_ends * t, self.flat_ends * t,
                                                            0.1 * t)
        span = plan * (1.0 - fa - fb)                           # the arch spans this much of the ground plan
        slant = length if fa == 0 and fb == 0 else math.hypot(
            span, abs(sum(p.z for p in WA) / len(WA) - sum(p.z for p in WB) / len(WB)))
        rows_n = (E.spaced_rows(slant, self.length_spacing * t) if self.length_spacing
                  else max(1, int(round(slant / (spacing * t)))))
        raised = False
        if hump and self.arch_shape != 'PARABOLA':
            need = max(4, rows_n + (rows_n % 2 if self.arch_shape == 'PEAK' else 0))
            raised, rows_n = need != rows_n, need
        removed = delete_between(bm, M, A, B) if self.replace else 0
        example = _example_face(A) or _example_face(B)
        st = (slope_stations(rows_n, 'STRAIGHT', fa, fb) if fa > 0 or fb > 0
              else [(k / rows_n, k / rows_n) for k in range(rows_n + 1)])
        rows, faces = stations_between(paint, ob, A, B, st, lambda k: 'paving', example)
        if hump:
            for k, r in enumerate(rows[1:-1], 1):
                u = min(max((st[k][0] - fa) / (1.0 - fa - fb), 0.0), 1.0)
                lift = hump * _arch(self.arch_shape, u, hump, span)
                for v in r:
                    p = M @ v.co
                    p.z += lift
                    v.co = inv @ p
        orient_up(faces, M, riser=0.0)
        thk, kerb, kw = self.thickness * t, self.kerb * t, self.kerb_width * t
        sides = []
        if thk > 0 or kerb > 0:
            centre_rows = []
            for r in rows:
                pts = [M @ v.co for v in r]
                centre_rows.append(sum(pts, Vector()) / len(pts))
            down = Vector((0, 0, -thk))
            profiles = {0: [], -1: []}
            for side in (0, -1):
                for k, r in enumerate(rows):
                    P = M @ r[side].co
                    o = E.flat(P - centre_rows[k])
                    o = o.normalized() if o.length > 1e-9 else Vector((1, 0, 0))
                    prof = [r[side]]
                    if kerb > 0:
                        prof.append(bm.verts.new(inv @ (P + UP * kerb)))
                        prof.append(bm.verts.new(inv @ (P + UP * kerb + o * kw)))
                        prof.append(bm.verts.new(inv @ (P + o * kw + down)))
                    elif thk > 0:
                        prof.append(bm.verts.new(inv @ (P + down)))
                    profiles[side].append(prof)
            for side in (0, -1):
                prof = profiles[side]
                for k in range(len(prof) - 1):
                    for j in range(len(prof[k]) - 1):
                        quad = [prof[k][j], prof[k + 1][j], prof[k + 1][j + 1], prof[k][j + 1]]
                        pts = [M @ v.co for v in quad]
                        role = 'paving' if (kerb > 0 and j == 1) else 'rock'
                        fc = paint.face(quad, role, example, 0.9,
                                        paint.flat_uvs(pts) if _flatish(pts) else
                                        paint.wall_uvs(pts, [0, (pts[1] - pts[0]).length,
                                                             (pts[2] - pts[3]).length, 0]))
                        if fc is not None:
                            c = M @ fc.calc_center_median()
                            mid = centre_rows[min(k, len(centre_rows) - 1)]
                            outward = E.flat(c - mid)
                            if kerb > 0 and j == 0:
                                outward = -outward         # the kerb's inner face looks at the deck
                            _orient_world(fc, M, UP if role == 'paving' else outward)
                            sides.append(fc)
                # close the kerb ends above the deck
                if kerb > 0:
                    for k in (0, len(prof) - 1):
                        P = M @ prof[k][0].co
                        quad = [prof[k][0], prof[k][1], prof[k][2], prof[k][3]]
                        fc = paint.face(quad, 'rock', example, 0.9)
                        if fc is not None:
                            other = rows[1 if k == 0 else -2][0]
                            _orient_world(fc, M, E.flat(P - M @ other.co))
                            sides.append(fc)
            if thk > 0:
                left, right = profiles[0], profiles[-1]
                cols = max(1, int(round((M @ left[0][-1].co - M @ right[0][-1].co).length / (spacing * t))))
                under = []
                for k in range(len(left)):
                    a, b = M @ left[k][-1].co, M @ right[k][-1].co
                    if self.split_underside:
                        deck=rows[k] if kerb>0 and kw>1e-8 else rows[k][1:-1]
                        row=[left[k][-1]]+[bm.verts.new(inv @ (M @ v.co+down)) for v in deck]+[right[k][-1]]
                    else:
                        row = [left[k][-1]] + [bm.verts.new(inv @ a.lerp(b, c / cols)) for c in range(1, cols)] + [right[k][-1]]
                    under.append(row)
                for k in range(len(under) - 1):
                    if len(under[k]) != len(under[k + 1]):
                        # the deck's last row joins a run with another vertex count: join the underside the same way
                        for fc in E.zip_rows(paint, under[k], under[k + 1], 'exterior', example, 0.6,
                                             lambda vs: paint.flat_uvs([M @ v.co for v in vs])):
                            _orient_world(fc, M, -UP)
                            sides.append(fc)
                        continue
                    for c in range(len(under[k])-1):
                        quad = [under[k][c], under[k][c + 1], under[k + 1][c + 1], under[k + 1][c]]
                        fc = paint.face(quad, 'exterior', example, 0.6, paint.flat_uvs([M @ v.co for v in quad]))
                        if fc is not None:
                            _orient_world(fc, M, -UP)
                            sides.append(fc)
        angle = steepest(rows, M)
        E.finish(ob, bm, select=faces)
        E.record(ob, 'bridge_between_edges', self)
        msg = (f"Deck of {len(faces)} faces in {len(st) - 1} rows, {grade_text(angle)}, {len(sides)} side/underside "
               f"faces" + (f"; {removed} faces replaced" if removed else '')
               + ('; the deck was given more rows so the arch reads' if raised else '')
               + (f"; Flat Ends left out at the {' and '.join(dropped)}: under a tenth of a tile" if dropped else ''))
        # said once the result check lets it stand (guarded)
        if angle > 45.0:
            self._said = ({'WARNING'}, f"{msg}. That is {STEEP_DECK}")
        else:
            self._said = ({'WARNING'} if dropped else {'INFO'}, msg)
        return {'FINISHED'}


class PS1_OT_extrude_edges_tiles(bpy.types.Operator):
    """Extrude the selected open edge chains flat by Distance tiles, away from the faces they border
(a ledge, a path, a shelf), in rows. The far edge is left selected, so the next extrusion continues from it.
A wall or cliff up or down from edges is Wall from Edges"""
    bl_idname = 'ps1.extrude_edges_tiles'
    check_generated_geometry = True     # the flat strip must meet cleanly: every check (walls stand on purpose)
    bl_label = 'Extrude Edges by Tiles'
    bl_options = {'REGISTER', 'UNDO'}

    distance: FloatProperty(name='Distance (tiles)', step=25, default=1.0, min=0.05, max=200.0,
                            description='How far the new strip reaches out from the edges. Where that would fold or '
                                        'run into the level it is held shorter, and the report says so')
    rows: IntProperty(name='Rows', default=0, min=0, max=64,
                      description='0: about one row per tile (or, with Square Rows, as many as make square faces)')
    square_rows: BoolProperty(name='Square Rows', default=False,
                              description="Rows 0: make each row as deep as the run's own edges are long, so the new "
                                          "faces come out square")
    cut_run: FloatProperty(name='Cut the Run (tiles)', step=25, default=0.0, min=0.0, max=16.0,
                           description='Loop-cut each selected edge longer than this into equal parts about this '
                                       'long first, so the new faces are not long strips. The cuts carry on across '
                                       'the quads beside the run, as a loop cut does. 0: the edges as they are')
    role: EnumProperty(name='Surface', items=[
        ('AUTO', 'Automatic', 'Grass'),
        ('grass', 'Grass', ''), ('paving', 'Paving', ''), ('rock', 'Rock', ''), ('floor', 'Floor', ''),
        ('exterior', 'Exterior', '')], default='AUTO', description="The new strip's surface role. Automatic: Grass")
    flip: BoolProperty(name='Lead the Other Way', default=False,
                       description='Towards the faces instead of away from them')
    stitch_when_blocked: BoolProperty(name='Stitch When Blocked', default=True, description=STITCH_WHEN_BLOCKED)

    def blocked_reach(self):
        return getattr(self, '_distance', self.distance) + 0.5

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'distance')
        _draw_rows(self, lay)
        lay.prop(self, 'cut_run')
        lay.prop(self, 'role')
        lay.prop(self, 'flip')
        lay.prop(self, 'stitch_when_blocked')

    def execute(self, context):
        # Hold, don't refuse: a Distance that would fold at an inside corner or across a narrow gap
        # is held to three quarters, half, a quarter, an eighth of what was asked, and the report says so (the
        # commonest Extrude Edges by Tiles refusal in the builder sweep: 35 of 150 at defaults)
        tries = [{'_distance': self.distance * f} for f in (0.75, 0.5, 0.25, 0.125) if self.distance * f >= 0.05]
        self._notes = []
        result = E.held_retries(self, context, self._build, tries, retry_refusals=True, _distance=self.distance)
        # only the build that stood speaks (a try the guard rolled back said what it had added); a refusal the build
        # gave itself (nothing selected) is in its notes
        if 'FINISHED' in result or not self._guard_said:
            for kind, msg in self._notes:
                self.report(kind, msg)
        if 'FINISHED' in result and self._distance < self.distance:
            self.report({'WARNING'}, f"Distance held to {E.plural(self._distance, 'tile')} from {self.distance:g}: more would "
                                     f'fold, or run into the level, here')
        return result

    def _note(self, kind, msg):
        self._notes.append((kind, msg))

    @E.guarded
    def _build(self, context):
        self._notes = []
        ob, bm, paint, t = E.start(context)
        cut = cut_long_edges(bm, ob.matrix_world, self.cut_run * t) if self.cut_run else 0
        # An upright edge (a wall's side, an opening's jamb) is left out: it has no direction in plan to lead along
        # (it was refused as a fold).
        from_faces = E.faces_to_open_run(bm, ob.matrix_world)
        if from_faces:
            self._note({'INFO'}, f"Extruded off the open edge of the selected faces ({E.plural(from_faces, 'edge')}): "
                                 'Extrude Edges by Tiles grows from edges (Edge Select, 2)')
        standing = E.upright_edges(bm, ob.matrix_world, 'Extrude Edges by Tiles')
        try:
            chains = E.selected_chains(bm, ob.matrix_world, leave_out=standing)
        except ValueError as exc:
            self._note({'WARNING'}, str(exc))
            return {'CANCELLED'}
        role = self.role if self.role != 'AUTO' else 'grass'
        keep = []
        inside = 0
        for verts, cyclic, has_side in chains:
            if len(verts) < 2:
                continue
            # A flat strip from an edge with faces on both sides would lie on top of the ground beyond it.
            n = len(verts)
            run = [E.edge_between(verts[i], verts[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
            if any(e is not None and len(e.link_faces) >= 2 for e in run):
                inside += 1
                continue
            rows = self.rows or max(1, int(round(self._distance)))
            if not self.rows and self.square_rows:
                W = [ob.matrix_world @ v.co for v in verts]
                segs = [(W[(i + 1) % len(W)] - W[i]).length for i in range(len(W) if cyclic else len(W) - 1)]
                rows = max(1, int(round(self._distance * t / max(sum(segs) / len(segs), 1e-6))))
            example = _example_face(verts)
            # A room's open wall top borders inward-facing wall faces. A flat strip built from it may need
            # to face down (an interior ceiling); forcing every strip up reverses the shared edge winding.
            # Remember the existing face's edge direction before the new strip is added, then orient the
            # entire connected strip to agree with it. A floor rim already agrees and stays up-facing.
            source_starts = {}
            for a, b in zip(verts, verts[1:] + ([verts[0]] if cyclic else [])):
                edge = E.edge_between(a, b)
                if edge is not None and len(edge.link_faces) == 1:
                    source_starts[edge] = next(loop.vert for loop in edge.link_faces[0].loops if loop.edge is edge)
            _faces, far_row = build_strip(paint, ob, verts, cyclic, chain_out(ob, verts, cyclic, has_side, self.flip),
                                          self._distance * t, self._distance * t / rows, role, example,
                                          what='extrusion')
            same = opposite = 0
            made = set(_faces)
            for edge, source_start in source_starts.items():
                for face in edge.link_faces:
                    if face in made:
                        start = next(loop.vert for loop in face.loops if loop.edge is edge)
                        same += start is source_start
                        opposite += start is not source_start
            if same > opposite:
                for face in _faces:
                    face.normal_flip()
            n = len(far_row)
            keep += [E.edge_between(far_row[i], far_row[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
        if not paint.faces:
            self._note({'WARNING'}, 'Extrude needs open edges (a ledge or the border of the mesh): these edges have '
                                     'faces on both sides, so a flat strip would lie on the ground beyond them. Use '
                                     'Wall from Edges for a wall standing on them' if inside else
                                     'Select an edge chain with two or more vertices')
            return {'CANCELLED'}
        E.finish(ob, bm, select=[e for e in keep if e is not None])
        E.record(ob, 'extrude_edges_tiles', self)
        E.remember_carry_on(ob, 'extrude_edges_tiles', [e for e in keep if e is not None])
        if inside:
            self._note({'WARNING'}, f"{E.plural(inside, 'chain')} with faces on both sides skipped (Out would lie on "
                                     f"the ground there); {E.plural(len(paint.faces), 'face')} added on the others")
            return {'FINISHED'}
        self._note({'INFO'}, f"{E.plural(len(paint.faces), 'face')} added in {E.plural(rows, 'row')} "
                              f"({self._distance:g} tiles out); the far edge is selected"
                              + (f"; {E.plural(cut, 'long edge')} cut first" if cut else ''))
        if standing:
            self._note({'WARNING'}, f"{E.plural(len(standing), 'upright edge')} left out (the side of a wall or of "
                                     f"an opening): the extrusion builds from level or sloping edges")
        return {'FINISHED'}


def _draw_rows(op, lay):
    row = lay.row(align=True)
    row.prop(op, 'rows')
    sub = row.row(align=True)
    sub.enabled = op.rows == 0
    sub.prop(op, 'square_rows')


def cut_long_edges(bm, M, length):
    """Cut each selected edge longer than 1.25 x `length` (world) into equal parts about that long, with a loop cut:
    the cuts carry on across the quads beside the run, ring by ring, to the far side of the floor (or to a face that
    is not a quad, which is split into quads and triangles), so the level stays quads with no T-junction. The run
    stays selected (its old and new edges). Returns how many run edges were cut."""
    picked = [e for e in bm.edges if e.select]
    lines = [((M @ e.verts[0].co), (M @ e.verts[1].co)) for e in picked]
    big_before = {f for f in bm.faces if len(f.verts) > 4}
    ring_of = {}                                       # edge -> parts, over every ring
    done = 0
    for e, (p, q) in zip(picked, lines):
        parts = int(round((q - p).length / length))
        if parts < 2 or (q - p).length <= 1.25 * length or e in ring_of:
            continue
        ring, in_ring = [e], {e}                       # in_ring: the same edges, to test against in one step
        for start in e.link_faces:
            cur_e, cur_f = e, start
            for _ in range(4096):
                if len(cur_f.verts) != 4 or cur_f.select:
                    break
                ends = set(cur_e.verts)
                across = [x for x in cur_f.edges if not ends & set(x.verts)]
                if len(across) != 1 or across[0] in ring_of or across[0] in in_ring:
                    break
                ring.append(across[0])
                in_ring.add(across[0])
                nxt = [g for g in across[0].link_faces if g is not cur_f]
                if len(nxt) != 1:
                    break
                cur_e, cur_f = across[0], nxt[0]
        if any(ring_of.get(x, parts) != parts for x in ring):
            continue
        for x in ring:
            ring_of[x] = parts
        done += 1
    if not done:
        return 0
    by_parts = {}
    for x, parts in ring_of.items():
        by_parts.setdefault(parts, []).append(x)
    for parts, edges in sorted(by_parts.items()):
        bmesh.ops.subdivide_edges(bm, edges=edges, cuts=parts - 1, use_grid_fill=True)
    E.quads_from_ngons(bm, [f for f in bm.faces if len(f.verts) > 4 and f not in big_before])
    tol = 1e-4 * max(length, 1e-6)

    def on_line(v, p, q):
        c = M @ v.co
        d = q - p
        k = max(0.0, min(1.0, (c - p).dot(d) / max(d.length_squared, 1e-12)))
        return (p + d * k - c).length < tol

    # the run is the edges lying along the old selected edges: an edge with both ends on one of them. Only a vertex
    # near a line can lie on it, so a KD-tree over the mesh gives each line the few vertices to test (testing every
    # edge against every line took about 4 s for a 120-edge run on a 120 x 120 tile floor); the radius is padded well
    # past the tolerance, so no vertex on a line is missed
    from mathutils import kdtree
    verts = list(bm.verts)
    kd = kdtree.KDTree(len(verts))
    for i, v in enumerate(verts):
        kd.insert(M @ v.co, i)
    kd.balance()
    lines_of = {}                                      # vertex -> the lines (their indices) it lies on
    for k, (p, q) in enumerate(lines):
        pad = 2.0 * tol + 1e-5 * (1.0 + max(abs(c) for c in (*p, *q)))
        for _co, i, _dist in kd.find_range((p + q) / 2, (q - p).length / 2 + pad):
            if on_line(verts[i], p, q):
                lines_of.setdefault(verts[i], set()).add(k)
    run = set()
    for v, on in lines_of.items():
        for e in v.link_edges:
            if not on.isdisjoint(lines_of.get(e.other_vert(v), ())):
                run.add(e)
    for f in bm.faces:
        f.select_set(False)
    for e in bm.edges:
        e.select_set(e in run)
    for v in bm.verts:
        v.select_set(any(e.select for e in v.link_edges))
    return done


def build_steps_from_edge(paint, ob, verts, out, n, rise, tread, down, rock_risers=True, side_walls=True,
                          example=None):
    """A flight of n steps from one open run: `rise` and `tread` in world units, leading along `out` (per vertex,
    plan) down off the run or up from it. The run is the flight's top (down) or foot (up); the far run is new.
    Returns (faces, far run)."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    bm = paint.bm
    dz = -n * rise if down else n * rise
    W = [M @ v.co for v in verts]
    # The flight's rows are straight offsets of the run, so an inside corner that would turn them round is refused
    # (a wall or a bank trims it; a flight of steps cannot).
    plan_rows(paint, W, lambda s: [[p + out[i] * (n * tread * s * k / n) for i, p in enumerate(W)]
                                   for k in range(1, n + 1)], False, f'A flight of {n} steps',
              lambda s: (f'A flight of up to {int(s * n)} steps fits here; or use a Wall or Bank.' if int(s * n) >= 1
                         else 'No flight fits here: use a Wall or Bank.'), allow_trim=False)
    far = [bm.verts.new(inv @ (p + out[i] * (n * tread) + Vector((0.0, 0.0, dz)))) for i, p in enumerate(W)]
    top, bottom = (list(verts), far) if down else (far, list(verts))
    st = [(0.0, 0.0)]
    for i in range(n):
        st.append((i / n, (i + 1) / n))
        st.append(((i + 1) / n, (i + 1) / n))
    rows, faces = stations_between(paint, ob, top, bottom, st,
                                   lambda k: 'rock' if rock_risers and k % 2 == 0 else 'paving', example, by_index=True)
    WB = [M @ v.co for v in bottom]
    # A riser faces down the flight (along `out` off a run it drops from, back along it for one it climbs from).
    column = {v: i for row in rows for i, v in enumerate(row)}
    sign = 1.0 if down else -1.0

    def down_the_flight(face):
        aim = Vector()
        for v in face.verts:
            i = column.get(v)
            if i is not None:
                aim += out[i]
        return aim * sign if aim.length > 1e-9 else None
    orient_up(faces, M, sum(WB, Vector()) / len(WB), toward=down_the_flight)
    if side_walls:
        faces += cheeks(paint, ob, rows, st, [WB[0].z, WB[-1].z], example, steps=True)
    return [f for f in faces if f.is_valid], far


STEPS_IN_THE_WAY = ('The first riser would stand on it: use Stairs with Style Stair Flight (it starts with a landing), '
                    'or Block Steps between this run and a run out in front')


def _wall_top(verts, M):
    """True when every edge of the run tops a wall: each of its faces is steep and hangs below it (a room's or a
    free-standing wall's top), as live_battlement.wall_tops reads them."""
    nmat = M.to_3x3().inverted_safe().transposed()
    edges = [E.edge_between(a, b) for a, b in zip(verts, verts[1:])]
    if not edges or any(e is None or not e.link_faces for e in edges):
        return False
    for e in edges:
        mid_z = sum((M @ v.co).z for v in e.verts) / 2
        for f in e.link_faces:
            if abs((nmat @ f.normal).normalized().z) >= 0.5 or (M @ f.calc_center_median()).z >= mid_z - 1e-6:
                return False
    return True


def steps_from_run(ob, paint, t, verts, has_side, n, rise, tread, down, rock_risers, side_walls, flip, weld):
    """Block steps from one open edge run (Steps from Edge, and the Stairs tool's Block Steps from one run): n steps
    of `rise` by `tread` (tiles), leading away from the faces the run borders (towards them with `flip`), down off it
    or up from it. `weld`: join the foot's open vertices that land exactly on open vertices of the mesh. Refuses
    (E.Refuse) when a wall already drops (or rises) from the run on that side. Returns a Flight whose far_edges are
    its far run's edges."""
    bm = paint.bm
    M = ob.matrix_world
    if wall_in_the_way(verts, False, M, not down):
        raise E.Refuse(IN_THE_WAY.format(goes='drops' if down else 'rises', instead=STEPS_IN_THE_WAY))
    out = chain_out(ob, verts, False, has_side, flip)
    if not down and _wall_top(verts, M):
        # Out continues in front of a wall, but a foot tread in front of the walls it tops would face against
        # them (a room's wall top): steps up from a wall top start behind it
        out = [-o for o in out]
    before = set(bm.verts)
    faces, far = build_steps_from_edge(paint, ob, verts, out, n, rise * t, tread * t, down, rock_risers, side_walls,
                                       _example_face(verts))
    welded = held = 0
    if weld:
        far_z = sum((M @ v.co).z for v in far) / len(far)
        tol = 1e-3 * t
        end = [v for v in bm.verts if v not in before and abs((M @ v.co).z - far_z) <= tol]
        welded, held = weld_coincident(bm, M, end, tol)
        faces = [f for f in faces if f.is_valid]
    far_edges = [e for e in (E.edge_between(a, b) for a, b in zip(far, far[1:]) if a.is_valid and b.is_valid)
                 if e is not None]
    return Flight(faces, n, rise, far_edges=far_edges, welded=welded, held=held)


# ---------------------------------------------------------------------------
# Add Area off Edge
# ---------------------------------------------------------------------------

EDGE_TREATMENTS = [
    ('WALL', 'Wall', 'An upright wall (or cliff) between the two areas, in rows of the wall course'),
    ('BANK', 'Bank', 'A walkable slope between the two areas (Bank Slope; Spyro 1 banks are about 37 degrees)'),
    ('STEPS', 'Steps', 'A flight of steps between the two areas (the Stairs tool\'s Block Steps, 0.5-tile rises)')]


class PS1_OT_add_area_from_edge(bpy.types.Operator):
    """Grow a new walkable area out from the selected open edge of a floor: Depth tiles deep, raised or lowered
by whole level steps, joined to the floor by a wall, a bank or steps. Off the open top of a wall it grows behind
it (the top of the cliff), off its open foot in front of it. It shares the edge's vertices, is all quads, and leaves
its far edge selected so the next area carries on from it"""
    bl_idname = 'ps1.add_area_from_edge'
    check_generated_geometry = True
    bl_label = 'Add Area off Edge'
    bl_options = {'REGISTER', 'UNDO'}

    depth: FloatProperty(name='Depth (tiles)', step=25, default=2.0, min=0.25, max=200.0,
                         description='How far the new area reaches out beyond the wall, bank or steps')
    height_steps: IntProperty(name='Height Change (level steps)', default=2, min=-64, max=64,
                              description="+ raises the new area, - lowers it, 0 keeps it level. One step is the "
                                          "game's level step (Level Planner › Game Scale; Spyro 1: 0.5 tiles)")
    level_step: FloatProperty(name='Level Step (tiles)', step=25, default=0.0, min=0.0, max=10.0,
                              description="0: the game's level step. Otherwise the height of one level step")
    edge: EnumProperty(name='Edge Treatment', items=EDGE_TREATMENTS, default='WALL',
                       description='What joins the old area to the new one when their heights differ')
    bank_angle: FloatProperty(name='Bank Slope', subtype='ANGLE', default=math.radians(37.0),
                              min=math.radians(10.0), max=math.radians(60.0),
                              description='Steepness of the bank (Spyro 1 walkable banks: 37 degrees at the median)')
    step_rise: FloatProperty(name='Step Rise (tiles)', step=5, default=0.0, min=0.0, max=4.0,
                             description="Steps: the height of each step. 0: the game's stair rise (Spyro 1: 0.5 "
                                         "tiles). The flight takes as many steps as fit the Height Change")
    tread: FloatProperty(name='Tread Depth (tiles)', step=25, default=1.0, min=0.1, max=8.0,
                         description='Steps: how deep each step is, front to back. Match the edge\'s own spacing '
                                     '(or Step Rise) for square treads (or risers)')
    face_size: EnumProperty(name='Faces', items=(
        ('GAME', 'Game Spacing', "Rows across the new area (and a bank) at the game's ground spacing"),
        ('SQUARE', 'Square', "Rows as deep as the edge's own segments are long, so the new faces come out square")),
        default='GAME')
    stitch_when_blocked: BoolProperty(name='Stitch When Blocked', default=True, description=STITCH_WHEN_BLOCKED)
    carry_on: BoolProperty(name='Carry On from the Wall', default=True,
                           description=CARRY_ON + ' (Edge Treatment Wall)')

    def blocked_reach(self):
        return getattr(self, '_depth', self.depth) + 0.5 if self.height_steps == 0 else None

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'depth')
        lay.prop(self, 'height_steps')
        lay.prop(self, 'level_step')
        row = lay.row()
        row.enabled = self.height_steps != 0
        row.prop(self, 'edge', expand=True)
        if self.edge == 'WALL' and self.height_steps:
            lay.prop(self, 'carry_on')
        if self.edge == 'BANK' and self.height_steps:
            lay.prop(self, 'bank_angle')
        if self.edge == 'STEPS' and self.height_steps:
            row = lay.row(align=True)
            row.prop(self, 'step_rise')
            row.prop(self, 'tread')
        lay.prop(self, 'face_size', expand=True)
        if self.height_steps == 0:
            lay.prop(self, 'stitch_when_blocked')

    def execute(self, context):
        # Hold, don't refuse: a Depth that would fold at an inside corner or across a narrow gap
        # is held to three quarters, half, a quarter, an eighth of what was asked, and the report says so (the
        # commonest Add Area off Edge refusal in the builder sweep: 29 of 150 at defaults)
        self._fit_depth = None
        depths = [self.depth * f for f in (0.75, 0.5, 0.25, 0.125) if self.depth * f >= 0.25]
        self._measure_at = depths[-1] if depths else self.depth

        def tries():
            for depth in depths:
                yield {'_depth': depth}
            # Even an eighth can be too much at a narrow gap. The area planner found the depth that
            # fits; retry the whole selection at that depth, still subject to the normal result check.
            if self._fit_depth is not None and 0.25 <= self._fit_depth < self.depth and self._fit_depth not in depths:
                yield {'_depth': self._fit_depth}

        self._notes = []
        result = E.held_retries(self, context, self._build, tries(), retry_refusals=True, _depth=self.depth)
        # only the build that stood speaks (a try the guard rolled back said what it had added); a refusal the build
        # gave itself (nothing selected) is in its notes
        if 'FINISHED' in result or not self._guard_said:
            for kind, msg in self._notes:
                self.report(kind, msg)
        if 'FINISHED' in result and self._depth < self.depth:
            self.report({'WARNING'}, f"Depth held to {E.plural(self._depth, 'tile')} from {self.depth:g}: more would "
                                     f'fold, or run into the level, here')
        return result

    def _note(self, kind, msg):
        self._notes.append((kind, msg))

    @E.guarded
    def _build(self, context):
        self._notes = []
        ob, bm, paint, t = E.start(context)
        M = ob.matrix_world
        from_faces = E.faces_to_open_run(bm, M)
        if from_faces:
            self._note({'INFO'}, f"Grown off the open edge of the selected faces ({E.plural(from_faces, 'edge')}): Add "
                                 'Area off Edge grows from edges (Edge Select, 2)')
        try:
            chains = E.selected_chains(bm, M)
        except ValueError as exc:
            self._note({'WARNING'}, str(exc))
            return {'CANCELLED'}
        spacing, course, game_step, rise = E.game_profile(context)
        step = (self.level_step or game_step) * t
        dz = self.height_steps * step
        treatment = self.edge if abs(dz) > 1e-9 else 'LEVEL'
        keep = []
        carried = []
        caps = []
        banks = []
        treads = []
        first_bank = first_flight = None
        first_fold = None
        for verts, cyclic, has_side in chains:
            if len(verts) < 2:
                continue
            n = len(verts)
            run = [E.edge_between(verts[i], verts[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
            if treatment == 'WALL' and wall_in_the_way(verts, cyclic, M, dz > 0) and any(
                    e is not None and len(e.link_faces) == 2 for e in run):
                # a wall already drops (or rises) from the selected floor edge: the area carries on from that
                # wall's foot (or top), as Wall from Edges does, the new wall going on down (or up) from there; the
                # new area takes the floor's surface
                floor = next((f for e in run if e is not None for f in e.link_faces if not E.is_vertical(f, M)), None)
                held_role = (paint.role_of(floor) if floor is not None else None) or 'grass'
                # away from the floor, in plan: the way the area grows, whichever way the wall faces
                away = Vector()
                for e in run:
                    for f in (e.link_faces if e is not None else ()):
                        if not E.is_vertical(f, M):
                            away += E.flat(M @ ((e.verts[0].co + e.verts[1].co) / 2) - M @ f.calc_center_median())
                verts, cyclic, has_side = past_wall(verts, cyclic, has_side, M, dz > 0, self.carry_on, carried)
                n = len(verts)
                run = [E.edge_between(verts[i], verts[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
                if any(e is None or len(e.link_faces) != 1 for e in run):
                    far = 'top' if dz > 0 else 'foot'
                    raise E.Refuse(f'A wall already {"rises" if dz > 0 else "drops"} from these edges, and the level '
                                   f'carries on from its {far} (it is not an open edge), so there is no room for a '
                                   f'new area there. Add Area off Edge grows from an open edge')
            else:
                held_role, away = None, None
            if any(e is None or len(e.link_faces) != 1 for e in run):
                raise E.Refuse('Add Area off Edge grows from an open edge: select a run of edges with a floor (or a '
                               'wall) on one side and nothing on the other (Edge Select, 2)')
            upright = [E.is_vertical(e.link_faces[0], M) for e in run]
            if any(upright) and not all(upright):
                raise E.Refuse('The run mixes the open edge of a floor and of a wall: select the part along the '
                               'floor, or the part along the wall, and add an area off each')
            # The open top of a wall (a cliff with no top yet) grows the area behind it; its open foot, in front
            # (such runs were refused). Out from a floor's edge is away from the floor, as before.
            top = all(upright) and sum((M @ e.link_faces[0].calc_center_median()).z <
                                       (M @ ((e.verts[0].co + e.verts[1].co) / 2)).z for e in run) * 2 > len(run)
            if treatment == 'STEPS' and cyclic:
                raise E.Refuse('Steps need an open run of edges, not a closed loop: set Edge Treatment to Wall or Bank')
            # Down behind the open top of a wall by a Wall or Steps: a drop from the top edge itself would lie
            # on the wall's back, so the wall is given a top first, a cap as wide as Rim Cap's, and the drop goes
            # from the cap's far edge (as a Spyro wall you can stand behind is thick). A Bank leaves the edge sloping
            # away and needs none.
            capped = (top and dz < 0 and treatment in ('WALL', 'STEPS')
                      and wall_in_the_way(verts, cyclic, M, False))
            if treatment == 'WALL' and not capped and wall_in_the_way(verts, cyclic, M, dz > 0):
                raise E.Refuse(IN_THE_WAY.format(goes='rises' if dz > 0 else 'drops',
                                                 instead='Select its far edge to carry on from there'))
            example = _example_face(verts)
            role = held_role or (paint.role_of(example) if not upright[0] else None) or 'grass'
            out = chain_out(ob, verts, cyclic, has_side)
            if away is not None:
                if sum((E.flat(o).dot(away) for o in out), 0.0) < 0.0:
                    out = [-o for o in out]
            elif top:
                out = [-o for o in out]
            edge_row = list(verts)
            row_depth = spacing * t
            if self.face_size == 'SQUARE':
                # as deep as the edge's own segments are long (their mean), so the new faces are square
                W = [M @ v.co for v in verts]
                segs = [(W[(i + 1) % n] - W[i]).to_2d().length for i in range(n if cyclic else n - 1)]
                row_depth = max(0.05 * t, sum(segs) / len(segs))
            if capped:
                along = sum(out, Vector())
                try:
                    _faces, cap_row = build_strip(paint, ob, verts, cyclic, out, WALL_CAP * t, WALL_CAP * t,
                                                  paint.role_of(run[0].link_faces[0]) or 'rock', example,
                                                  what='wall top')
                except Fold as exc:
                    raise E.Refuse(f'These edges are the open top of a wall: the area grows behind it, and its drop '
                                   f'needs a {WALL_CAP:g}-tile top along the wall first, but {exc}') from None
                verts, has_side = cap_row, True
                n = len(verts)
                out = chain_out(ob, verts, cyclic, True)
                if sum((E.flat(o).dot(along) for o in out), 0.0) < 0.0:
                    out = [-o for o in out]
                edge_row = list(verts)
                caps.append(WALL_CAP)
            if treatment == 'WALL':
                up = dz > 0
                front = chain_front(ob, verts, cyclic, has_side, up, False)
                if capped:
                    front = [Vector(o) for o in out]          # the drop faces the area it leads down to
                rows = build_wall(paint, ob, verts, cyclic, front, abs(dz), E.row_count(abs(dz) / t, course, 2.0),
                                  0.0, False, up)
                face_rows(paint, ob, rows, cyclic, front, 'rock', up, example)
                edge_row = rows[-1]
            elif treatment == 'BANK':
                width = abs(dz) / math.tan(self.bank_angle)
                # hold, don't refuse: a bank that would fold is built as wide as fits, in twentieths of a
                # tile, so steeper, up to the Bank Slope's own limit (60 degrees). The strip is planned before any
                # of it is made, so a try that folds leaves nothing behind; a fit can fold in its turn (the planner
                # trims differently at another width), so it is tried down a few times
                for attempt in range(5):
                    try:
                        _faces, edge_row = build_strip(paint, ob, verts, cyclic, out, width, row_depth, role,
                                                       example, rise=dz, what='bank')
                        break
                    except Fold as exc:
                        first_bank = first_bank or exc
                        fit = min(E.floor_to(width * exc.scale / t, 0.05), width / t - 0.05) * t
                        if attempt == 4 or fit < 0.05 * t or math.atan2(abs(dz), fit) > math.radians(60.0) + 1e-9:
                            raise first_bank from None
                        width = fit
                if width < abs(dz) / math.tan(self.bank_angle) - 1e-9:
                    banks.append(math.atan2(abs(dz), width))
            elif treatment == 'STEPS':
                count = max(1, int(round(abs(dz) / ((self.step_rise or rise) * t))))
                if count > 200:
                    self._note({'WARNING'}, f'That height change makes {count} steps (200 at most). Increase '
                                            'Step Rise or reduce Height Change')
                    return {'CANCELLED'}
                # hold, don't refuse: a flight that would fold gets shallower treads, in twentieths of a
                # tile, down to a quarter tile (its height stays: as many steps of the same rise)
                tread = self.tread * t
                for attempt in range(5):
                    try:
                        _faces, edge_row = build_steps_from_edge(paint, ob, verts, out, count, abs(dz) / count,
                                                                 tread, dz < 0, True, True, example)
                        break
                    except Fold as exc:
                        first_flight = first_flight or exc
                        fit = min(E.floor_to(tread * exc.scale / t, 0.05), tread / t - 0.05) * t
                        if attempt == 4 or fit < 0.25 * t - 1e-9:
                            raise first_flight from None
                        tread = fit
                if tread < self.tread * t - 1e-9:
                    treads.append(tread / t)
            try:
                _faces, far_row = build_strip(paint, ob, edge_row, cyclic, out, self._depth * t, row_depth, role,
                                              example, what='area')
            except Fold as exc:
                fits = E.floor_to(self._depth * exc.scale, 0.05)
                self._fit_depth = fits if self._fit_depth is None else min(self._fit_depth, fits)
                # A fit for just this run is no promise about the others, which can be narrower.
                reason = ('The new area would fold along the selected runs. Widen the narrowest gap or select '
                          'fewer runs' if len(chains) > 1 else str(exc))
                if self._depth != self._measure_at or self._fit_depth < 0.25:
                    raise E.Refuse(reason) from None
                # On the last fixed try, measure the remaining runs too. The guard rolls this try back;
                # a single final build can then use the narrowest fit, independent of selection order.
                if first_fold is None:
                    first_fold = reason
                continue
            m = len(far_row)
            keep += [E.edge_between(far_row[i], far_row[(i + 1) % m]) for i in range(m if cyclic else m - 1)]
        if first_fold is not None:
            raise E.Refuse(first_fold)
        if not paint.faces:
            self._note({'WARNING'}, 'Select an open edge run of a floor, with two or more vertices')
            return {'CANCELLED'}
        E.finish(ob, bm, select=[e for e in keep if e is not None])
        E.record(ob, 'add_area_from_edge', self)
        E.remember_carry_on(ob, 'add_area_from_edge', [e for e in keep if e is not None])
        how = ('level' if treatment == 'LEVEL' else
               f"{'up' if dz > 0 else 'down'} {E.plural(abs(self.height_steps), 'level step')} "
               f"({abs(dz) / t:g} tiles) by a {treatment.lower() if treatment != 'STEPS' else 'flight of steps'}")
        held = (f"; Bank Slope held to {math.degrees(max(banks)):.0f} degrees from "
                f"{math.degrees(self.bank_angle):.0f}: a gentler bank would fold over itself at an inside corner or "
                f"across a narrow gap here" if banks else '')
        if treads:
            held += (f"; Tread Depth held to {min(treads):g} tiles from {self.tread:g}: deeper treads would fold "
                     f"over themselves at an inside corner or across a narrow gap here")
        if caps:
            held += (f"; the wall was given a {WALL_CAP:g}-tile top first and the drop goes from its far edge: from "
                     f"the open top itself it would lie on the wall's back")
        self._note({'WARNING'} if banks or caps or treads else {'INFO'},
                   f"A {self._depth:g}-tile area added {how}: {E.plural(len(paint.faces), 'face')}; the far edge is "
                   f"selected" + carried_note(carried, dz > 0, t) + held)
        return {'FINISHED'}


CLASSES = (PS1_OT_wall_from_edges, PS1_OT_rim_cap, PS1_OT_ramp_between_edges,
           PS1_OT_bridge_between_edges, PS1_OT_extrude_edges_tiles, PS1_OT_add_area_from_edge)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
