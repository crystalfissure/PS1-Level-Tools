# SPDX-License-Identifier: GPL-3.0-or-later
"""Start curve-based live pieces on the selected edges of a mesh, and bake them back into it.

The Live Bridge has done this. Stairs (Stairs from Edges in earlier builds; ps1.stairs_from_edges) gives the
Stair Flight or the Stepped Walk the same start: one selected edge run and the flight starts on its middle,
as wide as the run, one quad across per edge, leading off the faces; two runs and it climbs from one to the other at
their heights. Its third style, Block Steps, builds mesh steps straight into the mesh in Edit Mode instead (Steps
between Edges' and Steps from Edge's builders, edit_edges), so Stairs is the one stairs tool. Cliff Walk, Arch Arcade
and Stepping Stones start the same way: the shelf or deck leaves the ledge with one quad per edge and
no cap against the cliff; the stones lead off it with a gap. Bake and Join (any live curve piece started this
way) converts the result and welds it into the mesh with the bridge's two-pass weld, so the level stays one mesh."""
from collections import namedtuple
import math

import bpy
import bmesh
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Matrix, Vector

from . import bake_history
from . import edit_common as E
from . import edit_edges as EE
from .build_session import BuildSession
from .package import core

ATTACH = 'ps1_attach_to'


def _edit_on_cancel(execute):
    """Decorate a from-edges `execute` (under `E.edit_only`, so it starts in Edit Mode on the source mesh): a run that
    is cancelled after the build left Edit Mode (an audit refusal, a failed build: the build session puts the source
    back as it was, in Object Mode) returns to editing the source, as the cave builders do, so the selection can be
    changed and the tool run again."""
    import functools

    @functools.wraps(execute)
    def run(self, context):
        src = context.edit_object or context.active_object
        result = execute(self, context)
        try:
            left = src is not None and src.mode == 'OBJECT'
        except ReferenceError:                  # the source itself was removed
            left = False
        if 'CANCELLED' in result and left and context.mode == 'OBJECT':
            core()._activate(context, src)
            bpy.ops.object.mode_set(mode='EDIT')
        return result
    return run

# Make from Curve kind, label, what the from-edges start sets up.
PIECES = {
    'CLIFF_WALK': ('Cliff Walk', 'A grassy shelf on rock leading off the ledge; optional back wall'),
    'ARCADE': ('Arch Arcade', 'A deck on arches leading off the ledge'),
    'STONES': ('Stepping Stones', 'Stones along a route leading off the ledge, the first a gap out'),
}


def _set(mod, name, value):
    api = core()
    ident = api._iface_identifier(mod.node_group, name)
    if ident is not None:
        api.gn_set(mod, ident, value)


def _get(mod, name, default=None):
    api = core()
    ident = api._iface_identifier(mod.node_group, name)
    return api.gn_get(mod, ident, default) if ident is not None else default


def _across(edges):
    """The report's quads across for a run of `edges` edges: the pieces take 12 at most (Quads Across)."""
    across = max(1, min(12, edges))
    return f'{across} quads across' + (f' (at most 12: the run has {edges} edges)' if across < edges else '')


def _runs(self, context, src, bend_ok=False, most=None, bend_hint='', refusal=None):
    """(tile, anchors, runs) for the one or two selected edge runs, or None after reporting why not (`refusal`, when
    given, in place of the reason). A run that turns a corner is followed when `bend_ok` (one run only: the piece's
    end follows it, a Transition, judged by the stair's own check), by its middle `most` edges when it has more;
    otherwise the piece is built off its longest straight stretch, a tile wide or more. Either way the run's
    'held' says what was left out (`bend_hint` ends that note); a run with no such stretch is refused as before."""
    from .live_bridge import _edge_run, _middle_part, _straight_part
    bm = bmesh.from_edit_mesh(src.data)
    M = src.matrix_world
    try:
        t = E.tile_of(context, src)
        chains = E.selected_chains(bm, M)
        if not chains or len(chains) > 2:
            raise E.Refuse(f'Select one run of edges to lead off, or two runs to span between (Edge Select, 2); this '
                           f'selection has {len(chains)}')
        runs = []
        for chain in chains:
            r = _edge_run(chain, M, t)
            if r['bend'] is not None and bend_ok and len(chains) == 1:
                if most is not None and r['edges'] > most:
                    part, left = _middle_part(chain, most)
                    held = _edge_run(part, M, t)
                    held['held'] = (f'the middle {most} of the {r["edges"]} selected edges, as a stair\'s end '
                                    f'follows at most {most} (select fewer edges for another part)')
                    r = held
            elif r['bend'] is not None:
                found = _straight_part(chain, M, t)
                if found is not None:
                    held = _edge_run(found[0], M, t)
                    if held['bend'] is None:
                        held['held'] = (f'built off the run\'s longest straight side, {held["edges"]} of its '
                                        f'{r["edges"]} edges ({held["width"] / t:.2f} tiles): the run turns a corner'
                                        + bend_hint)
                        r = held
            runs.append(r)
        for r in runs:
            if r['bend'] is not None and not (bend_ok and len(runs) == 1):
                raise r['fold'] or r['bend']
    except (E.Refuse, ValueError) as exc:
        self.report({'WARNING'}, refusal or str(exc))
        return None
    return t, [(r['mid'], r['outward'], r['width'], r['edges']) for r in runs], runs


def _anchors(self, context, src):
    """World-space anchors of the one or two selected edge runs, or None after reporting why not. A run that turns a
    corner is taken by its longest straight side, a tile wide or more (it was refused), as Stairs from Edges
    does: the piece's end is straight. `self._held` lists what was left out, for the report."""
    from .live_bridge import _edge_anchor, _edge_run, _straight_part
    bm = bmesh.from_edit_mesh(src.data)
    M = src.matrix_world
    self._held = []
    try:
        t = E.tile_of(context, src)
        chains = E.selected_chains(bm, M)
        if not chains or len(chains) > 2:
            raise E.Refuse(f'Select one run of edges to lead off, or two runs to span between (Edge Select, 2); this '
                           f'selection has {len(chains)}')
        for i, chain in enumerate(chains):
            if chain[1]:
                continue                                   # a closed loop: _edge_anchor says so
            r = _edge_run(chain, M, t)
            found = _straight_part(chain, M, t) if r['bend'] is not None else None
            if found is not None:
                held = _edge_run(found[0], M, t)
                if held['bend'] is None and held['fold'] is None:
                    chains[i] = found[0]
                    self._held.append((held['edges'], r['edges']))
        anchors = [_edge_anchor(c, M, t) for c in chains]
    except (E.Refuse, ValueError) as exc:
        self.report({'WARNING'}, str(exc))
        return None
    return t, anchors


def _ends(self, anchors, t, length, rise, flip):
    """(start, end, direction, width, quads across) of the guide, from one run (leading out) or two (spanning)."""
    p0, out0, w0, n0 = anchors[0]
    if len(anchors) == 2:
        p3 = anchors[1][0]
        if p3.z < p0.z:                         # always start at the lower run
            p0, out0, w0, n0 = anchors[1]
            p3 = anchors[0][0]
        if E.flat(p3 - p0).length < 0.5 * t:
            self.report({'WARNING'}, 'The two runs are on top of each other seen from above, so there is no gap to span. Select '
                                     'edges on opposite sides of a gap')
            return None
        d0 = E.flat(p3 - p0).normalized()
    else:
        d0 = out0 if out0 is not None else Vector((1.0, 0.0, 0.0))
        if flip:
            d0 = -d0
        p3 = p0 + d0 * length * t + Vector((0.0, 0.0, rise * t))
    return p0, p3, d0, w0, n0


def drop_below(src, p0, d0, t):
    """How far (world units) the ground below a ledge is, measured a hair outside the ledge edge at `p0`
    looking straight down at `src`; None when nothing is below (open air, or the run is not a ledge)."""
    M = src.matrix_world
    Mi = M.inverted_safe()
    origin = Mi @ (p0 + d0 * (0.05 * t) - Vector((0.0, 0.0, 0.02 * t)))
    direction = (Mi.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
    hit, where, _normal, _index = src.ray_cast(origin, direction)
    if not hit:
        return None
    drop = p0.z - (M @ where).z
    return drop if drop > 0.25 * t else None


def open_below(src, p0, d0, t):
    """True when nothing stands within a quarter tile below the ground just outside a ledge edge at `p0` (leading
    along `d0`): open air or a drop, so a piece leading out from it there floats."""
    M = src.matrix_world
    Mi = M.inverted_safe()
    origin = Mi @ (p0 + d0 * (0.05 * t) - Vector((0.0, 0.0, 0.02 * t)))
    hit, where, _normal, _index = src.ray_cast(origin, (Mi.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized())
    return not hit or p0.z - (M @ where).z > 0.25 * t


def ground_at(src, p, d0, width, t):
    """True when the surface of `src` is right at `p` (world), within 0.05 tile, facing up, across `width` (sideways of
    `d0`, at its middle and both sides): a piece ending there would lie on that ground."""
    M = src.matrix_world
    Mi = M.inverted_safe()
    down = (Mi.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
    normals = Mi.to_3x3().transposed()
    side = Vector((0.0, 0.0, 1.0)).cross(d0).normalized()
    for f in (0.0, -0.45, 0.45):
        q = p + side * (f * width)
        hit, where, normal, _index = src.ray_cast(Mi @ (q + Vector((0.0, 0.0, 0.25 * t))), down)
        if not hit or abs((M @ where).z - p.z) > 0.05 * t or (normals @ normal).normalized().z < 0.7:
            return False
    return True


def _landing_slope(src, start, end, direction, width, tile):
    """Return the floor centre and half its crossfall at the far end, in world units.

    Only infer a landing when the requested drop reaches the foot of the cliff.
    Sample the footprint, rejecting gaps, steps, overhead decks and steep banks.
    """
    M = src.matrix_world
    inverse = M.inverted_safe()
    down = (inverse.to_3x3() @ Vector((0., 0., -1.))).normalized()
    normals = inverse.to_3x3().transposed()
    side = Vector((0., 0., 1.)).cross(direction).normalized()
    length = E.flat(end - start).length
    if length < .5 * tile:
        return None
    # Stay just outside the cliff and just inside the two sides. Check the
    # whole way down, not only the landing at the far end.
    half = width * .499
    rows = max(2, int(length / tile + .999))
    across = max(1, int(width / (2 * tile) + .999))
    origin = forward = lateral = None
    for row in range(rows + 1):
        along = max(.05 * tile, length * row / rows)
        for i in range(-across, across + 1):
            offset = (i / across) * half
            q = start + direction * along + side * offset
            q.z -= .02 * tile
            hit, point, normal, _ = src.ray_cast(inverse @ q, down)
            if not hit:
                return None
            normal = (normals @ normal).normalized()
            z = (M @ point).z
            if normal.z < .8 or abs(z - end.z) > 3.5 * tile:
                return None
            if origin is None:
                forward = -normal.dot(direction) / normal.z
                lateral = -normal.dot(side) / normal.z
                origin = z - forward * along - lateral * offset
                if abs(origin - end.z) > .05 * tile:
                    return None
            if abs(z - (origin + forward * along + lateral * offset)) > .01 * tile:
                return None
    centre = origin + forward * length
    high = abs(lateral) * width / 2
    if (max(abs(centre - end.z), high) < .05 * tile or start.z - centre < tile
            or start.z - centre - high < .75 * tile):
        return None
    return centre, high


def shallowest_drop_below(src, p0, d0, width, tile):
    """The least room below a ledge run: the high side of cross-sloping ground limits an Arcade's arch."""
    side = Vector((0.0, 0.0, 1.0)).cross(d0).normalized()
    steps = max(2, int(width / (0.5 * tile)))
    drops = [drop_below(src, p0 + side * ((i / steps - 0.5) * width * 0.99), d0, tile)
             for i in range(steps + 1)]
    return min((d for d in drops if d is not None), default=None)


def _turn_points(p0, p3, d0, width, steps, before, left):
    """The three points of a guide that turns on a landing (Stairs, Turn): the flight's plan length and climb shared
    out by steps, `before` of them up to the landing, the rest leading off its side. The corner is the landing's
    middle, half the width past the first run's top riser; the first run keeps the share of the length it had."""
    run = E.flat(p3 - p0).length
    side = Vector((-d0.y, d0.x, 0.0)) * (1.0 if left else -1.0)
    share = before / steps
    corner = p0 + d0 * (run * share + width / 2) + Vector((0.0, 0.0, (p3.z - p0.z) * share))
    end = corner + side * (run * (1.0 - share) + width / 2) + Vector((0.0, 0.0, (p3.z - p0.z) * (1.0 - share)))
    return [p0, corner, end]


def _start_turn_guide(context, src, name, points):
    """A Bezier guide through `points` (world) with vector handles, a corner at each, its origin at the first."""
    api = core()
    a = points[0]
    data = bpy.data.curves.new(name, 'CURVE')
    data.dimensions = '3D'
    sp = data.splines.new('BEZIER')
    sp.bezier_points.add(len(points) - 1)
    for pt, co in zip(sp.bezier_points, points):
        pt.handle_left_type = pt.handle_right_type = 'VECTOR'
        pt.co = co - a
    ob = bpy.data.objects.new(name, data)
    for coll in src.users_collection:
        coll.objects.link(ob)
    if not ob.users_collection:
        api._link(context, ob)
    ob.matrix_world = Matrix.Translation(a)
    for o in context.selected_objects:
        o.select_set(False)
    api._activate(context, ob)
    return ob


def _start_guide(context, src, name, p0, p3, d0, inset=(0.0, 0.0)):
    """A two-point Bezier guide from p0 to p3 (world), its origin at p0, linked beside src and made active."""
    api = core()
    a = p0 + d0 * inset[0]
    c = p3 - d0 * inset[1]
    data = bpy.data.curves.new(name, 'CURVE')
    data.dimensions = '3D'
    sp = data.splines.new('BEZIER')
    sp.bezier_points.add(1)
    hand = E.flat(c - a).length / 3
    for pt, co in zip(sp.bezier_points, (a, c)):
        pt.handle_left_type = pt.handle_right_type = 'ALIGNED'
        pt.co = co - a
        pt.handle_left = co - a - d0 * hand
        pt.handle_right = co - a + d0 * hand
    ob = bpy.data.objects.new(name, data)
    for coll in src.users_collection:
        coll.objects.link(ob)
    if not ob.users_collection:
        api._link(context, ob)
    ob.matrix_world = Matrix.Translation(a)
    for o in context.selected_objects:
        o.select_set(False)
    api._activate(context, ob)
    return ob


STYLES = [
    ('FLIGHT', 'Stair Flight', 'A live flight: real treads, vertical risers and cheek walls at the Spyro rise; the climb '
                               'decides the step count, as the original levels build stairs. Bake and Join welds it in'),
    ('LANDINGS', 'Stepped Walk', 'A live walk: broad flat landings between chunky rises, with optional parapets. Bake '
                                 'and Join welds it in'),
    ('BLOCK', 'Block Steps', 'Mesh steps built straight into this mesh in Edit Mode, sharing the selected vertices: '
                             'Step Size picks a measured rise (or bigger blocks)')]

SELECT_RUNS = ('select one run of edges to climb up or down from (a ledge, or the edge of a floor), or two runs to '
               'build between (the edges of a lower and a higher landing), in Edge Select (2)')

# Block Steps' Step Size presets fill in its Step Height and Tread (edit_edges keeps the presets)
_size_chosen, _height_typed, _tread_typed = EE.step_size_hooks('step_height', 'tread')


def _flight_size_items():
    return [('CUSTOM', 'Custom', 'Keep the Step Rise (and, from one run, the Length) as set')] + \
           [(key, label, f'{desc}: Step Rise {rise:g}; from one run the flight leads out a {tread:g}-tile tread per step')
            for key, label, rise, tread, desc in EE.STEP_SIZES]


def _flight_size_chosen(self, context):
    size = EE.STEP_SIZE.get(self.flight_size)
    if size is not None and abs(self.step_rise - size[0]) > 1e-9:
        self.step_rise = size[0]


def _flight_rise_typed(self, context):
    size = EE.STEP_SIZE.get(self.flight_size)
    if size is not None and abs(self.step_rise - size[0]) > 1e-6:
        self.flight_size = 'CUSTOM'


def flight_steps(climb, rise, count):
    """How many steps a Stair Flight makes up `climb` (tiles): exactly `count` when it is set, else the climb at
    `rise` rounded to whole steps (the live group's Fit Rise to Guide). A small tolerance at half steps keeps
    Blender's float32 guide coordinates and the F9 plan length on the same side of the boundary."""
    return count if count > 0 else max(1, math.floor(abs(climb) / rise + 0.500001))


def stair_runs(bm, M):
    """The one or two open edge runs Stairs builds from, as selected_chains gives them, or E.Refuse saying what to
    select instead."""
    try:
        chains = E.selected_chains(bm, M)
    except ValueError as exc:
        if not any(e.select and not e.hide for e in bm.edges):
            raise E.Refuse('Nothing is selected: ' + SELECT_RUNS)
        raise E.Refuse(str(exc))
    if any(cyclic for _verts, cyclic, _side in chains):
        raise E.Refuse('The selected edges form a closed loop. Stairs needs open runs: ' + SELECT_RUNS + '. For '
                       'steps all round a closed outline, select the faces inside it and use Steps from Faces with '
                       'Rings (or Sunken Pit for steps down into it)')
    if len(chains) > 2:
        raise E.Refuse(f'This selection has {len(chains)} runs of edges. Stairs needs one or two: ' + SELECT_RUNS)
    return chains


def _no_tees(ob, bm, t, weld):
    """Block Steps leaves no T-junction with the level: a vertex of the mesh inside an edge of the steps (the floor's
    rim along their foot) or the other way round splits that edge, welded when the steps join the ground (on a
    notched floor's rim or a room's wall top)."""
    from . import live_bridge
    new = E.new_faces(ob, bm)
    if new:
        live_bridge.split_tees(bm, ob.matrix_world, t, lambda f: f in new, weld=weld)


class PS1_OT_stairs_from_edges(bpy.types.Operator):
    """Stairs on the selected edges, in one of three styles. One run of edges (a ledge, or the edge of a floor):
the stairs climb up from it, or lead down off it with a negative Rise. Two runs (a lower and a higher landing):
they climb from one to the other. Stair Flight and Stepped Walk are live pieces as wide as the run (Bake and Join
welds them into this mesh); Block Steps builds mesh steps straight into it"""
    bl_idname = 'ps1.stairs_from_edges'

    def check_generated_geometry(self):
        # Applied by the guarded Block Steps path: every fault (a flight whose top
        # tread started in front of a wall hanging from the upper run faced against it). Open contacts are not
        # faults, and _no_tees splits the T-junctions along the foot first.
        return self.style == 'BLOCK'
    bl_label = 'Stairs'
    bl_options = {'REGISTER', 'UNDO'}

    style: EnumProperty(name='Style', items=STYLES, default='FLIGHT')
    step_rise: FloatProperty(name='Step Rise (tiles)', default=0.375, min=0.1, max=1.5, update=_flight_rise_typed,
                             description='Stair Flight: height of each riser (0.375 is the common Spyro rise)')
    flight_size: EnumProperty(name='Step Size', items=_flight_size_items(), default='CUSTOM', update=_flight_size_chosen,
                              description='Stair Flight: a measured pairing of rise and tread (or bigger block steps) '
                                          'fills in Step Rise; from one run of edges the flight then leads out that '
                                          'tread per step instead of Length. Between two runs the treads fit the gap. '
                                          'Editing Step Rise turns it to Custom')
    equal_risers: BoolProperty(name='Equal Risers', default=False,
                               description='Stair Flight: every riser the same height, the climb shared out between '
                                           'the steps (as Block Steps builds them). Off: the top riser takes the '
                                           'remainder, as Terrace Village does')
    cheeks: BoolProperty(name='Cheek Walls', default=True,
                         description='Stair Flight and Block Steps: side walls from the treads down to the foot of '
                                     'the flight (the ledge it leaves, or the lower run)')
    length: FloatProperty(name='Length (tiles)', default=6.0, min=1.0, max=200.0,
                          description='Stair Flight and Stepped Walk from one run of edges: how far the stairs lead '
                                      'out in plan')
    rise: FloatProperty(name='Rise (tiles)', default=2.0, min=-50.0, max=50.0,
                        description='With one run of edges: how far the stairs climb (negative leads down)')
    fit_slope: BoolProperty(name='Fit Sloping Ground', default=True,
                           description='When Rise reaches the cliff foot, fit a straight descent to the slope at the '
                                       'far end. This may change the drop and step count. Off keeps the requested rise')
    flip: BoolProperty(name='Lead the Other Way', default=False,
                       description='With one run of edges: lead onto the faces instead of off them')
    walls: BoolProperty(name='Side Walls', default=False,
                        description='Stepped Walk: parapets along both sides. Off one run of edges they stand inside '
                                    'it (the walk narrower by them), so Bake and Join closes the cliff round them; '
                                    'between two runs they stand outside the walking width')
    transition: BoolProperty(name='Transition', default=True,
                             description='Stair Flight or Stepped Walk from one run of edges that turns a corner: '
                                         'the end on the run follows it vertex for vertex (the first or top tread, '
                                         'or landing, is the transition). Off: the piece is built off the run\'s '
                                         'longest straight side')
    step_size: EnumProperty(name='Step Size', items=EE._step_size_items(True), default='HALF', update=_size_chosen,
                            description='Block Steps: a measured pairing of rise and tread (or bigger block steps) '
                                        'fills in Step Height and Tread. Between two runs the tread is fitted to the '
                                        'gap. Editing either turns it to Custom')
    step_height: FloatProperty(name='Step Height (tiles)', default=0.5, min=0.05, max=10.0, update=_height_typed,
                               description='Block Steps: the target riser. 0.5 is the Spyro 1 riser median and on the '
                                           'measured ladder (0.25, 0.33, 0.375, 0.5); raise it for bigger block '
                                           'steps. The count is rounded so every step is the same height')
    tread: FloatProperty(name='Tread (tiles)', default=0.5, min=0.1, max=20.0, update=_tread_typed,
                         description='Block Steps from one run: depth of each step in plan. The levels pair a 0.375 '
                                     'or 0.5 rise with a half-tile tread, 0.33 with 1, 0.25 with 1.25')
    count: IntProperty(name='Number of Steps', default=0, min=0, max=200,
                       description='Stair Flight and Block Steps: 0 works the count out from the step height (Step '
                                   'Rise, or Step Height). A number makes exactly that many equal steps (authored '
                                   'Spyro flights are two to four big steps; a Stair Flight makes at most 24)')
    riser_surface: EnumProperty(name='Risers', items=[
        ('PAVING', 'Paving', 'The same surface as the treads'),
        ('ROCK', 'Rock', 'Each riser reads as a block of stone')], default='ROCK',
        description='Stair Flight and Block Steps: the surface of the upright face of each step')
    join_ground: BoolProperty(name='Join to Ground', default=False,
                              description='Block Steps between two runs: end the cheek walls on the ground that is '
                                          'actually there instead of at the lower run\'s height (no wall is made '
                                          'where the terrain already stands higher), and join new vertices that land '
                                          'on open vertices or edges of the existing mesh, so the flight overlaps less')
    replace: BoolProperty(name='Replace Faces Between', default=True,
                          description='Block Steps between two runs: delete the faces that lie between the runs (in '
                                      'plan and between their heights) before building, so the steps replace them')
    weld_foot: BoolProperty(name='Weld Foot', default=True,
                            description='Block Steps from one run: where the far end of the flight lands on this '
                                        'mesh, such as a lower landing\'s edge, join it: vertices at the same place, '
                                        'and the landing\'s edge split where a foot vertex lies on it, never a weld '
                                        'that would give an edge three faces. Off, the foot stays separate (an edge '
                                        'it lies on is still split, so there is no T-junction)')
    runs: IntProperty(name='Runs', default=0, min=0, max=2, options={'HIDDEN', 'SKIP_SAVE'},
                      description='How many edge runs the last build read (the settings shown follow it)')
    turn: EnumProperty(name='Turn', items=[
        ('NONE', 'Straight', 'The flight leads straight out'),
        ('LEFT', 'Left at a Landing', 'Part way up, a flat landing as wide as the flight, then the rest of the flight '
                                      'leads off its left side (an L-shaped flight)'),
        ('RIGHT', 'Right at a Landing', 'Part way up, a flat landing, then the rest of the flight leads off its right '
                                        'side')], default='NONE',
        description='Stair Flight from one run of edges: straight, or turning on a landing (the guide gets a corner '
                    'with Landing at Corner on; move the corner point to move the landing)')
    turn_after: IntProperty(name='Steps Before the Turn', default=0, min=0, max=23,
                            description='Stair Flight turning on a landing: how many steps climb to the landing. 0: '
                                        'half of them')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.use_property_split = True
        lay.use_property_decorate = False
        lay.row().prop(self, 'style', expand=True)
        one = self.runs != 2
        treads = EE.STEP_SIZE.get(self.flight_size) if self.style == 'FLIGHT' else None
        if one:
            lay.prop(self, 'rise')
            if self.style != 'BLOCK':
                row = lay.row()
                row.active = treads is None             # a Step Size leads the flight out by its treads instead
                row.prop(self, 'length')
                if self.rise < 0 and not self.flip and (self.style == 'LANDINGS' or
                        (self.turn == 'NONE' and treads is None and self.cheeks)):
                    lay.prop(self, 'fit_slope')
            lay.prop(self, 'flip')
        if self.style == 'FLIGHT':
            lay.prop(self, 'flight_size')
            lay.prop(self, 'step_rise')
            if one and treads is not None:
                steps = flight_steps(self.rise, self.step_rise, min(self.count, 24))
                lay.label(text=f'Leads out {steps} x {treads[1]:g} = {steps * treads[1]:g} tiles', icon='INFO')
            lay.prop(self, 'count')
            row = lay.row()
            row.active = self.count == 0                # a set Number of Steps always shares the climb out
            row.prop(self, 'equal_risers')
            lay.prop(self, 'riser_surface')
            lay.prop(self, 'cheeks')
            if one:
                lay.prop(self, 'transition')
                lay.prop(self, 'turn')
                row = lay.row()
                row.active = self.turn != 'NONE'
                row.prop(self, 'turn_after')
        elif self.style == 'LANDINGS':
            lay.prop(self, 'walls')
            if one:
                lay.prop(self, 'transition')
        else:
            lay.prop(self, 'step_size')
            lay.prop(self, 'step_height')
            if one:
                lay.prop(self, 'tread')
            lay.prop(self, 'count')
            lay.prop(self, 'riser_surface')
            lay.prop(self, 'cheeks', text='Side Walls')     # Block Steps' (and the stairs lesson's) name for them
            if one:
                lay.prop(self, 'weld_foot')
            else:
                row = lay.row()
                row.active = self.cheeks
                row.prop(self, 'join_ground')
                lay.prop(self, 'replace')

    @E.edit_only
    @_edit_on_cancel
    def execute(self, context):
        src = context.edit_object or context.active_object
        try:
            self.runs = len(stair_runs(bmesh.from_edit_mesh(src.data), src.matrix_world))
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        return self._block(context) if self.style == 'BLOCK' else self._live(context, src)

    @E.guarded
    def _block(self, context):
        """Block Steps: mesh steps built into the mesh in Edit Mode (Steps between Edges' and Steps from Edge's
        builders), welded to the selected runs."""
        ob, bm, paint, t = E.start(context)
        M = ob.matrix_world
        chains = stair_runs(bm, M)
        rock = self.riser_surface == 'ROCK'
        if len(chains) == 2:
            A, B = EE.two_runs(bm, M)
            built = EE.steps_between_runs(context, ob, paint, t, A, B, self.step_height, self.count, rock,
                                          self.cheeks, self.join_ground, self.replace)
            _no_tees(ob, bm, t, self.join_ground)
            E.finish(ob, bm, select=built.faces)
            E.record(ob, 'stairs_from_edges', self)
            self._said = ({'INFO'}, 'Block Steps: ' + built.report(bm, self.join_ground))   # once it stands (guarded)
            return {'FINISHED'}
        verts, _cyclic, has_side = chains[0]
        climb = abs(self.rise)
        if climb < 0.05:
            raise E.Refuse('Stairs need a climb: set Rise (tiles) above 0 to climb from the edges, or below 0 to lead '
                           'down off them')
        n = self.count or max(1, int(round(climb / self.step_height)))
        if n > 200:
            raise E.Refuse(f'That climb makes {n} steps (200 at most): set a bigger Step Height or a smaller Rise')
        built = EE.steps_from_run(ob, paint, t, verts, has_side, n, round(climb / n, 6), self.tread, self.rise < 0,
                                  rock, self.cheeks, self.flip, self.weld_foot)
        _no_tees(ob, bm, t, self.weld_foot)
        E.finish(ob, bm, select=built.faces)
        E.record(ob, 'stairs_from_edges', self)
        E.remember_carry_on(ob, 'stairs_from_edges', built.far_edges)
        self._said = ({'INFO'}, f'Block Steps on {self.tread:g}-tile treads: '          # once it stands (guarded)
                                + built.report(bm, leading='down' if self.rise < 0 else 'up'))
        return {'FINISHED'}

    def _live(self, context, src, straight=None):
        """Stair Flight and Stepped Walk: a live piece on a guide from the runs, attached to this mesh. `straight`:
        the second try for a bent run whose Transition end would fold over itself, off its longest straight side,
        with what the first try would have made (refused with that when the run has no straight side)."""
        from .authoring import apply_native_curve
        if straight:
            hint = ' (followed round it, its end folds over itself)'
        else:
            hint = ' (Transition on follows it)'
        # a Stepped Walk's end follows a bent run too, as the Stair Flight's does
        found = _runs(self, context, src, bend_ok=self.transition and not straight,
                      most=12, bend_hint=hint,
                      refusal=straight and (f'This edge run would make a stair with {straight}, and it has no straight '
                                            f'side a tile wide to build off instead. Select a shorter or straighter run, '
                                            f'or change its width; the level was left unchanged'))
        if found is None:
            return {'CANCELLED'}
        t, anchors, runs = found
        size = EE.STEP_SIZE.get(self.flight_size) if self.style == 'FLIGHT' else None
        rise_step = size[0] if size is not None else self.step_rise
        count = min(self.count, 24) if self.style == 'FLIGHT' else 0
        length = self.length
        if size is not None and len(anchors) == 1:
            # a measured pairing: the flight leads out its tread per step (between two runs the treads fit the gap)
            length = flight_steps(self.rise, rise_step, count) * size[1]
        ends = _ends(self, anchors, t, length, self.rise, self.flip)
        if ends is None:
            return {'CANCELLED'}
        p0, p3, d0, w0, n0 = ends
        stored = None
        # A Stepped Walk's parapets stand outside its
        # walking width. Led off one run of edges they stood beyond the run, over the cliff past its ends, where Bake
        # and Join cannot close the cliff round them (the top was left unwelded, or the bake held). They stand inside
        # the run instead: the walk is narrower by them, and a stored run (Transition) is the run with a parapet's
        # thickness taken off each end, along its end edges, so the parapets' outer faces end on the run's ends.
        inside = None
        if self.style == 'LANDINGS' and self.walls and len(anchors) == 1:
            ends_of = runs[0]['points']
            room = min((ends_of[1] - ends_of[0]).length, (ends_of[-1] - ends_of[-2]).length) / t
            inside = min(WALK_WALL, E.floor_to(0.45 * room, 0.05))
            if inside < 0.1 or w0 / t - 2 * inside < 0.5:
                inside = None                       # no room inside: as before, beyond the run
        # a straight run is stored too when the parapets stand inside it, so the walk's end keeps the run's vertices
        if runs[0]['bend'] is not None or (inside is not None and n0 <= 12):
            from .live_bridge import _front
            if n0 > 12:
                piece = 'Stair Flight' if self.style == 'FLIGHT' else 'Stepped Walk'
                self.report({'WARNING'}, f'The run turns a corner and has {n0} edges: a {piece}\'s end can follow '
                                         f'at most 12. Select fewer edges or one straight side')
                return {'CANCELLED'}
            front, order = _front(runs[0], d0)
            if inside is not None:
                order = list(order)
                order[0] = order[0] + (order[1] - order[0]).normalized() * inside * t
                order[-1] = order[-1] + (order[-2] - order[-1]).normalized() * inside * t
            p3 = p3 + (front - p0)
            p0 = front
            # the flight's columns run right to left looking up the climb: off a ledge going down, that is back
            # toward the run, so its order turns round
            stored = order if p3.z >= p0.z else list(reversed(order))
        if abs(p3.z - p0.z) < 0.25 * t:
            # A level guide makes the Stepped Walk climb its default Total Rise instead: refuse rather than
            # build a flight that overshoots the far ledge.
            self.report({'WARNING'}, 'The two ends are level: stairs need a climb. Set Rise, or use Live Bridge '
                                     'from Edges for a level crossing' if len(anchors) == 1 else
                                     'The two runs are at the same height: use Live Bridge from Edges to span them')
            return {'CANCELLED'}
        climb = abs(p3.z - p0.z) / t
        landings = max(2, min(24, round(climb / 0.75) + 1))
        # A Stepped Walk leading down onto ground would end with its lowest landing lying on that ground, and Bake and
        # Join refuses faces lying on faces. The ground is its last landing instead: the walk keeps its rises, its
        # lowest landing stands one rise above the ground and its rock body reaches down to it, so Bake and Join
        # stands the body on the ground (as it does a Stair Flight's foot or a Cliff Walk's rock).
        bpy.ops.object.mode_set(mode='OBJECT')          # ray casts read the mesh as Object Mode keeps it
        onto_ground = None
        descending = len(anchors) == 1 and p3.z < p0.z - 0.25 * t
        slope = None
        if (descending and self.fit_slope and not self.flip and runs[0]['bend'] is None
                and (self.style == 'LANDINGS' or (self.turn == 'NONE' and size is None and self.cheeks))):
            slope = _landing_slope(src, p0, p3, d0, w0, t)
        if slope:
            floor, high = slope
            climb = (p0.z - floor) / t
            if self.style == 'LANDINGS':
                landings = max(2, min(24, round(climb / .75)))
                # Keep the bottom landing above the high side of the bank.
                onto_ground = max(climb * t / landings, high + .25 * t)
                p3.z = floor + onto_ground
            else:
                # Leave at least a third of the first riser on the high side.
                first = climb / flight_steps(climb, rise_step, count) if count or self.equal_risers else rise_step
                p3.z = floor + max(0., high - (2 / 3) * first * t)
                climb = (p0.z - p3.z) / t
        elif self.style == 'LANDINGS' and descending and ground_at(src, p3, d0, w0, t):
            landings = max(2, landings - 1)
            onto_ground = (p0.z - p3.z) / landings
            p3 = p3 + Vector((0.0, 0.0, onto_ground))
        floating = False
        note = None
        turned = None
        if self.style == 'FLIGHT' and self.turn != 'NONE':
            steps = flight_steps(climb, rise_step, count)
            if len(anchors) != 1:
                note = 'Turn needs one run of edges: between two runs the flight leads straight across'
            elif steps < 2:
                note = 'Turn needs two steps or more: this flight is one step, so it leads straight out'
            else:
                before = min(self.turn_after or max(1, steps // 2), steps - 1)
                turned = (before, steps - before)
        try:
            with BuildSession(context) as session:
                if turned is None:
                    ob = _start_guide(context, src, src.name + ' Stairs', p0, p3, d0)
                else:
                    ob = _start_turn_guide(context, src, src.name + ' Stairs',
                                           _turn_points(p0, p3, d0, max(w0, 0.5 * t), sum(turned), turned[0],
                                                        self.turn == 'LEFT'))
                if stored is not None:
                    rail = ob.data.splines.new('POLY')
                    rail.points.add(len(stored) - 1)
                    for pt, co in zip(rail.points, stored):
                        local = co - p0
                        pt.co = (local.x, local.y, local.z, 1.0)
                        pt.radius = 0.0                  # marks the stored run (live_stairs reads it)
                if self.style == 'FLIGHT':
                    from . import live_stairs
                    # The cheeks' ground line is the ledge itself (Cheek Drop 0): anything lower would stand
                    # inside the land the flight starts on.
                    from . import contract
                    values = {'Rise (tiles)': rise_step, 'Fit Rise to Guide': not count,
                              'Equal Risers': self.equal_risers or bool(count),
                              'Riser Role': contract.ROLES.index('rock' if self.riser_surface == 'ROCK' else 'paving'),
                              'Left Cheek': self.cheeks, 'Right Cheek': self.cheeks, 'Cheek Drop (tiles)': 0.0}
                    if count:
                        values['Step Count'] = count
                    if turned is not None:
                        values['Landing at Corner'] = True
                        if count:
                            # a set Number of Steps: each run counts its own steps from its climb, so each gets its
                            # share at the one riser height that makes that many
                            values['Fit Rise to Guide'] = True
                            values['Rise (tiles)'] = climb / count
                    mod = live_stairs.apply_to_curve(context, ob, width=max(w0 / t, 0.5), quads_across=max(1, min(12, n0)),
                                                     tile=t, **values)
                    steps = flight_steps(climb, rise_step, count)
                    if turned is None:
                        note = note or live_stairs.guide_turn_note(ob, steps)
                else:
                    apply_native_curve(context, ob, 'STEPPED_WALK', width=max(w0 / t, 0.5))
                    mod = next(m for m in ob.modifiers if m.type == 'NODES')
                    if inside is not None:
                        # the parapets stand inside the selected edges (see above): the walk is narrower by them
                        _set(mod, 'Wall Width (tiles)', inside)
                        _set(mod, 'Width (tiles)', max(w0 / t - 2 * inside, 0.5))
                    _set(mod, 'Tile Size', t)
                    _set(mod, 'Quads Across', max(1, min(12, n0)))
                    _set(mod, 'Auto Across', False)
                    _set(mod, 'Right Wall', self.walls)
                    _set(mod, 'Left Wall', self.walls)
                    # No rock face against the ledge the flight starts on (or arrives on): it would stand under
                    # the welded edge as a third face there. The Stepped Walk names its caps by height: Start Cap is
                    # the lower end, End Cap the upper, whichever way the guide runs.
                    ledge_low = p3.z > p0.z
                    _set(mod, 'Start Cap', len(anchors) == 1 and not ledge_low)
                    _set(mod, 'End Cap', len(anchors) == 1 and ledge_low)
                    _set(mod, 'Landing Count', landings)
                    if onto_ground is not None:
                        _set(mod, 'Body Depth (tiles)', round(onto_ground / t, 4))
                    # Climbing out from a ledge over a drop, nothing stands under the walk: it is closed underneath
                    # (a floating piece, RULEBOOK 46a), so Bake and Join seats its closed body on the cliff below the
                    # ledge instead of leaving the inside of the body open to view from below.
                    floating = len(anchors) == 1 and ledge_low and open_below(src, p0, d0, t)
                    if floating:
                        _set(mod, 'Underside', True)
                ob[ATTACH] = src
                ob['ps1_piece_tile'] = t
                if slope:
                    ob['ps1_slope_landing'] = True
                ob.update_tag(refresh={'DATA'})     # the settings above reach the next evaluation, scripted or not
                # A sharply turning or cramped edge run can make a live stair whose own faces touch or cross
                # before it is baked. Check the evaluated piece while the BuildSession can still remove it and
                # return to the selected source edges unchanged. The user can reduce the run or its turn.
                from . import mesh_audit
                preview = bpy.data.meshes.new_from_object(ob.evaluated_get(context.evaluated_depsgraph_get()),
                                                          depsgraph=context.evaluated_depsgraph_get())
                probe = bmesh.new()
                try:
                    probe.from_mesh(preview)
                    found = mesh_audit.audit(probe, t, matrix=ob.matrix_world, hidden=True)
                finally:
                    probe.free()
                    bpy.data.meshes.remove(preview)
                faults = {key: found[key] for key in mesh_audit.PROBLEM_KEYS if found[key]}
                details = E.fault_counts(faults)
                retry = bool(faults) and stored is not None and not straight
                if faults and not retry:
                    self.report({'WARNING'}, f'This edge run would make a stair with {details}. Select a shorter or '
                                             'straighter run, or change its width; the level was left unchanged')
                    return {'CANCELLED'}
                if not retry:
                    session.commit()
        except (ValueError, RuntimeError, OSError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if retry:
            # The end following the bent run crosses itself (a corner too tight for the columns): the nearest build
            # is the run's longest straight side. The session put the source back as it was, in Object Mode.
            context.view_layer.objects.active = src
            bpy.ops.object.mode_set(mode='EDIT')
            return self._live(context, src, straight=details)
        detail = ((f'{steps} equal steps of {climb / steps:.3g} tiles' if count or self.equal_risers else
                   f'{steps} steps of {rise_step:g} tiles') if self.style == 'FLIGHT' else
                  f'{_get(mod, "Landing Count", 0)} landings'
                  + (', closed underneath (it leaves the ledge over a drop)' if floating else '')
                  + (', the last rise coming down onto the ground' if onto_ground is not None else ''))
        held = '; '.join(r['held'] for r in runs if r.get('held'))
        self.report({'WARNING'} if held else {'INFO'},
                    f'{ob.name}: {w0 / t:.2f} tiles wide, {_across(n0)}, {detail}'
                    + (f'. Fitted to sloping ground. Guide drop {(p0.z - p3.z) / t:.3g} tiles' if slope else '')
                    # a straight run is stored too, when the parapets stand inside it: only a bent one is followed
                    + ('; its end follows the bent edges (Transition)' if runs[0]['bend'] is not None else '')
                    + (f'; {held}' if held else '')
                    + (f'; it turns {self.turn.lower()} on a landing after {turned[0]} of them (the '
                       f"guide's corner point is the landing: G moves it)" if turned is not None else '')
                    + f'. Tab edits the guide; Bake and Join welds it into {src.name}')
        if note:
            self.report({'WARNING'}, note)
        return {'FINISHED'}


STONE_COVERAGE = 0.72      # the Stepping Stones group's default Coverage (tests/test_blender_52_ui.py checks it)
STONE_MARGIN = 0.05        # tiles between the ledge and the back of the first stone, at least
WALK_WALL = 0.35           # tiles: the Stepped Walk's parapet thickness (its group's Wall Width) off one run
ARCADE_SHORT = 1.5         # tiles: a Live Piece Arch Arcade shorter than this has T-junctions in its arches
ARCADE_STEEP = 2.25        # tiles: the shortest Arch Arcade that builds clean at any rise (a rise of half its length
#                            or more is steep)


class PS1_OT_live_from_edges(bpy.types.Operator):
    """Start a live Cliff Walk, Arch Arcade or Stepping Stones on the selected ledge edges, as wide as they are.
One run of edges: the piece leads away from the faces (G moves its far end). Two runs: it spans from one to the
other. The shelf or deck has one quad across per edge and no cap against the ledge, so Bake and Join welds it
into this mesh; the stones lead off the ledge with a gap"""
    bl_idname = 'ps1.live_from_edges'
    bl_label = 'Live Piece from Edges'
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name='Piece', items=[(k, label, desc) for k, (label, desc) in PIECES.items()], default='CLIFF_WALK')
    simple_viaduct: BoolProperty(name='Simple Viaduct', default=False, options={'SKIP_SAVE'},
                                description='For Arch Arcade, start with three flared piers and a broad deck. '
                                            'Keep the ledge width and its edge count across the deck')
    length: FloatProperty(name='Length (tiles)', default=8.0, min=1.0, max=200.0,
                          description='With one run of edges: how far the piece leads out in plan (an Arch Arcade '
                                      'at least 2.25 tiles when it is short or steep)')
    rise: FloatProperty(name='Rise (tiles)', default=0.0, min=-50.0, max=50.0,
                        description='With one run of edges: how far the far end climbs (negative goes down)')
    flip: BoolProperty(name='Lead the Other Way', default=False,
                       description='With one run of edges: lead onto the faces instead of off them')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.edit_only
    @_edit_on_cancel
    def execute(self, context):
        from .authoring import apply_native_curve
        src = context.edit_object or context.active_object
        found = _anchors(self, context, src)
        if found is None:
            return {'CANCELLED'}
        t, anchors = found
        length = self.length
        if self.kind == 'ARCADE' and len(anchors) == 1 and (
                length < ARCADE_SHORT or (abs(self.rise) >= 0.5 * length and length < ARCADE_STEEP)):
            # a short Arch Arcade, or a short steep one, leaves T-junctions in its own arches (a 1.75-tile
            # arcade dropping 3.5 tiles had 8; under 1.5 tiles every one has some): its length is held to the
            # shortest that builds clean at any rise, the rise kept
            length = ARCADE_STEEP
            self._held.append(('length', self.length))
        ends = _ends(self, anchors, t, length, self.rise, self.flip)
        if ends is None:
            return {'CANCELLED'}
        p0, p3, d0, w0, n0 = ends
        viaduct = self.kind == 'ARCADE' and self.simple_viaduct
        label = 'Simple Viaduct' if viaduct else PIECES[self.kind][0]
        bpy.ops.object.mode_set(mode='OBJECT')
        try:
            with BuildSession(context) as session:
                inset = (0.0, 0.0)
                if self.kind == 'STONES':
                    # The first stone is centred on the guide start: keep it one gap out from the ledge (and
                    # from the far ledge when spanning), so the stones lead off the edge instead of overlapping it.
                    # On a short run the stones are long for the gap (2 stones over 2 tiles are 1.2 tiles long,
                    # 0.33 out): the start moves out until half the first stone, at the default Coverage, still
                    # ends STONE_MARGIN short of the ledge. Longer runs keep their gap (they already clear it).
                    plan = (p3 - p0).length
                    gap = min(0.5 * t, plan / 6)
                    ends = 2 if len(anchors) == 2 else 1
                    steps = max(2, min(32, round(plan / t))) - 1
                    half = STONE_COVERAGE / (2.0 * steps)          # half a stone per unit of guide length
                    gap = max(gap, (STONE_MARGIN * t + half * plan) / (1.0 + half * ends))
                    inset = (gap, gap if ends == 2 else 0.0)
                ob = _start_guide(context, src, f'{src.name} {label}', p0, p3, d0, inset)
                # Each group clamps its width; say so rather than report a width the piece cannot be.
                limit = {'CLIFF_WALK': 16.0, 'ARCADE': 10.0, 'STONES': 8.0}[self.kind]
                width = min(max(w0 / t, 0.5), limit)
                apply_native_curve(context, ob, self.kind, width=width)
                mod = next(m for m in ob.modifiers if m.type == 'NODES')
                if viaduct:
                    _set(mod, 'Simple Viaduct', True)
                    _set(mod, 'Pier Count', 3)
                    _set(mod, 'Pier Fraction', .36)
                _set(mod, 'Tile Size', t)
                # Size the piece to the cliff it leaves: a rock or piers reaching below the cliff foot could not
                # be seated against the wall by Bake and Join (their open edges would leave the wall face).
                drop = drop_below(src, p0, d0, t) if not self.flip else None
                fitted = []           # the settings sized to the cliff, for the report
                if self.kind != 'STONES':
                    _set(mod, 'Quads Across', max(1, min(12, n0)))
                    _set(mod, 'Auto Across', False)
                    _set(mod, 'Start Cap', False)
                    _set(mod, 'End Cap', len(anchors) == 1)
                    # The Cliff Walk's back wall stands outside the shelf: at a ledge it would overhang the selected
                    # run onto the closed ledge edge beside it, open-ended towards the land. Start it half a tile out.
                    _set(mod, 'Wall Ledge Inset (tiles)', 0.5)
                    if drop is not None and self.kind == 'CLIFF_WALK':
                        depth = _get(mod, 'Rock Depth (tiles)', 2.5)
                        if depth >= drop / t - 1e-6:
                            # the rock reaches the ground: it stands on it, open underneath, and Bake and Join
                            # seats its foot there
                            _set(mod, 'Rock Depth (tiles)', round(drop / t, 3))
                            _set(mod, 'Underside', False)
                            fitted.append(f'Rock Depth {drop / t:.2f} tiles, down to the ground, with Underside off')
                    elif drop is not None and self.kind == 'ARCADE':
                        # Piers standing on the ground below, the deck at the ledge: pier height is what is left of
                        # the drop after the arch rise, crown and deck. On ground sloping across the run, the high
                        # side has less room for the arch even though the guide's middle is farther above ground.
                        rise, crown, deck = (_get(mod, k, 0.0) for k in
                                             ('Arch Rise (tiles)', 'Crown Thickness (tiles)', 'Deck Thickness (tiles)'))
                        shallow = shallowest_drop_below(src, p0, d0, width * t, t)
                        fit_drop = min(drop, shallow) if shallow is not None else drop
                        if fit_drop / t - (rise + crown + deck) < 0.25:
                            # a cliff lower than the arch, crown, deck and shortest pier (2.7 tiles): lower the arch,
                            # or the piers would stand 0.7 tiles into the ground and Bake and Join could not seat them
                            was = rise
                            rise = max(0.3, round(fit_drop / t - 0.25 - crown - deck, 3))
                            _set(mod, 'Arch Rise (tiles)', rise)
                            fitted.append(f'Arch Rise lowered from {was:g} to {rise:g} tiles to fit the '
                                          f'{fit_drop / t:.2f}-tile drop')
                        piers = max(0.25, min(12.0, round(drop / t - (rise + crown + deck), 3)))
                        _set(mod, 'Pier Height (tiles)', piers)
                        fitted.append(f'piers {piers:g} tiles high, on the ground below')
                else:
                    count = max(2, min(32, round((p3 - p0).length / t)))
                    _set(mod, 'Stone Count', count)
                    # Keep the selected ledge clear after Count or Coverage changes.
                    for name, distance in zip(('Start Reach (tiles)', 'End Reach (tiles)'), inset):
                        _set(mod, name, max(.05, distance / t - STONE_MARGIN) if distance else 0.)
                ob[ATTACH] = src
                ob['ps1_piece_tile'] = t
                ob.update_tag(refresh={'DATA'})     # the settings above reach the next evaluation, scripted or not
                session.commit()
        except (ValueError, RuntimeError, OSError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if self.flip and len(anchors) == 1 and abs(self.rise) < 0.25:
            self.report({'WARNING'}, f'{ob.name} leads onto the faces of {src.name} and lies on them: move its far '
                                     f'end off the land before Bake and Join')
            return {'FINISHED'}
        detail = _across(n0) if self.kind != 'STONES' else f'{_get(mod, "Stone Count", 0)} stones'
        held = getattr(self, '_held', [])
        sides = [(a, b) for a, b in held if a != 'length']
        longer = [b for a, b in held if a == 'length']
        self.report({'WARNING'} if held else {'INFO'}, f'{ob.name}: {width:.2f} tiles wide'
                    + (f' (the {label} is at most {limit:g})' if width < w0 / t - 1e-6 else '')
                    + f', {detail}'
                    + (f'; built off the longest straight side of the run that turns a corner '
                       f'({" and ".join(f"{a} of its {b} edges" for a, b in sides)}): its end is straight'
                       if sides else '')
                    + (f'; Length held to {ARCADE_STEEP:g} tiles from {longer[0]:g}: a shorter Arch Arcade '
                       f'{"this steep " if abs(self.rise) >= 0.5 * longer[0] else ""}leaves T-junctions in its arches'
                       if longer else '')
                    + (f'; sized to the cliff: {", ".join(fitted)}' if fitted else '')
                    + f'. Tab edits the guide; Bake and Join welds it into {src.name}')
        return {'FINISHED'}


def _faces_on(mesh, matrix, target, graph, tile, against=None, skip=(), which=False):
    """How many of the piece's faces lie flat on a face of `target` (centre within a hair of it, facing the same
    way or the opposite way). A piece leading off a ledge touches it only along an edge, so this is 0.
    `against`: test this mesh (in target's space) instead of the target as it is now. `skip`: the indices of faces
    not to count (a round base's own faces on the floor, which the join takes the floor out from under). `which`:
    return the indices of those faces, in mesh order, instead of how many."""
    tree = _target_tree(target, graph, against)
    nmat = matrix.to_3x3().inverted_safe().transposed()
    tol = 0.01 * float(tile)
    found = []
    for p in mesh.polygons:
        if p.index in skip:
            continue
        c = matrix @ p.center
        hit, normal, _i, dist = tree.find_nearest(c, tol)
        if hit is not None and abs((nmat @ p.normal).normalized().dot(normal)) > 0.98:
            found.append(p.index)
    return found if which else len(found)


# Set by Find & Create on a piece it places on a mesh's selected faces (with ATTACH): the piece stands on that floor,
# so Bake and Join leaves out its own faces lying flat on the floor and lets the floor stand in for them.
STAND_IN = 'ps1_stand_on_floor'
# standing pieces whose feet are round (a tower, a pavilion's pillars, a crater's rim, a court's ring round its yard):
# Bake and Join re-cuts the floor round each closed foot, as round a Revolve Profile's base (live_bridge._stand_each_round)
ROUND_STANDING = {'colossus_court', 'radial_pavilion', 'crater_volcano', 'crystal_cluster', 'live_tower', 'live_pedestal'}


def _target_tree(target, graph, against=None, with_mesh=False):
    """A BVH tree of `target`'s faces in world space (as evaluated, or `against`, a mesh in target's space). With
    `with_mesh`: (tree, world vertex positions, polygons as vertex index tuples), the tree's face indices into them."""
    from mathutils.bvhtree import BVHTree
    TW = target.matrix_world

    def build(me):
        verts = [TW @ v.co for v in me.vertices]
        polys = [p.vertices[:] for p in me.polygons]
        tree = BVHTree.FromPolygons(verts, polys)
        return (tree, verts, polys) if with_mesh else tree
    if against is not None:
        return build(against)
    t_eval = target.evaluated_get(graph)
    tm = t_eval.to_mesh()
    try:
        return build(tm)
    finally:
        t_eval.to_mesh_clear()


def _stand_in(mesh, matrix, floor, tile, flat, origin=None):
    """Let the floor stand in for the part of a piece that is the floor or under it (STAND_IN). `flat`: the indices of
    the piece's faces lying flat on the floor. The floor's height: where those lie level, theirs; with none lying
    there, that of level floor straight below `origin` (world: where Find & Create put the piece), if any. The piece
    is cut at that height over the floor (a stone's sides, a court's skirt, a crystal's or a crater's foot, an arcade's
    piers reaching down past it), and everything over the floor at or below it goes: the faces lying on it and those
    buried under it; coincident vertices along its open edges are merged and the open ends the cut leaves are capped
    (_cap_ends). Its foot is drawn onto the floor's vertices and edges a hair away (_snap_feet), so the floor is not
    cut into slivers beside it (a Cave Mouth's leg 0.06 tile off a tile line). Off the floor's edge (an arcade's piers
    past a ledge) nothing is cut. With no level floor only the lying faces go. n-gons the cut leaves are split into
    triangles. `floor`: _target_tree's (tree, vertices, polygons), or the tree alone (no snapping). Changes `mesh`;
    returns (how many of its faces went: all of them when nothing of the piece stands above the floor, whether the
    mesh changed)."""
    tree, fverts, fpolys = floor if isinstance(floor, tuple) else (floor, None, None)
    tol = 0.01 * float(tile)
    up, down = Vector((0.0, 0.0, 1.0)), Vector((0.0, 0.0, -1.0))
    nmat = matrix.to_3x3().inverted_safe().transposed()
    polys = mesh.polygons
    level = all(abs((nmat @ polys[i].normal).normalized().z) > 0.98 for i in flat)
    zs = [(matrix @ polys[i].center).z for i in flat]
    z0 = sum(zs) / len(zs) if zs else 0.0
    level = level and bool(zs) and max(zs) - min(zs) <= 2 * tol
    if not flat and origin is not None:
        hit, normal, _i, _d = tree.ray_cast(origin + up * float(tile), down, 2 * float(tile))
        if hit is not None and abs(normal.z) > 0.98:
            z0, level = hit.z, True
    total = len(polys)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        if not level:
            if not flat:
                return 0, False
            bmesh.ops.delete(bm, geom=[bm.faces[i] for i in flat], context='FACES')
            removed = len(flat)
        else:
            bm.transform(matrix)

            def over(p):
                """Whether the floor is under plan point `p` at the lying faces' height."""
                return tree.ray_cast(Vector((p.x, p.y, z0 + tol)), down, 2 * tol)[0] is not None

            # 1 · cut the faces over the floor that reach below it, at its height
            cross = [f for f in bm.faces if min(v.co.z for v in f.verts) < z0 - tol
                     and max(v.co.z for v in f.verts) > z0 + tol and over(f.calc_center_median())]
            if cross:
                geom = _in_order(bm, (x for f in cross for x in (*f.verts, *f.edges))) + cross
                bmesh.ops.bisect_plane(bm, geom=geom, dist=tol, plane_co=Vector((0.0, 0.0, z0)), plane_no=up)
            # 2 · over the floor, at or below it: the floor stands in for it
            gone = [f for f in bm.faces if max(v.co.z for v in f.verts) <= z0 + tol and over(f.calc_center_median())]
            removed = len(gone)
            if gone:
                bmesh.ops.delete(bm, geom=gone, context='FACES')
            elif cross:
                return 0, False     # a cut alone takes nothing away: leave the piece as it is
            ngons = [f for f in bm.faces if len(f.verts) > 4]
            if ngons:
                bmesh.ops.triangulate(bm, faces=ngons)
            # 3 · a piece built of separate runs (a court's wall runs, open at the ends where they meet) has a vertex
            #     of each at every corner they share: merged, the runs are one wall and its foot closes into loops,
            #     so the floor inside a pier or wall is taken out
            #     (only where something was cut away: a fence's posts and rails stay separate shells)
            edge = _in_order(bm, (v for e in bm.edges if e.is_boundary for v in e.verts)) if gone else []
            if edge:
                bmesh.ops.remove_doubles(bm, verts=edge, dist=tol)
            moved = _snap_feet(bm, z0, tree, fverts, fpolys, tol, 0.08 * float(tile)) if fverts is not None else 0
            if not gone and not moved:
                return 0, False     # nothing on or under the floor, nothing merged or moved: as it is
            # and a foot edge too short for the floor to be cut along it (edit_seat.stand's tolerance; the cut leaves
            # one where it passes a corner of a slanting face) is collapsed, or a T-junction is left at it
            foot = _in_order(bm, (v for e in bm.edges if e.is_boundary for v in e.verts if abs(v.co.z - z0) <= tol))
            if foot:
                bmesh.ops.remove_doubles(bm, verts=foot, dist=2 * tol)
            # 4 · an open end the cut leaves (a wall run whose end face was never there, now it stands on the floor
            #     not past it) is capped where it lies flat in one upright plane, so its foot closes too
            _cap_ends(bm, z0, tol, float(tile))
            bm.transform(matrix.inverted_safe())
        left = len(bm.faces)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return (removed if left else total), True


# A Live Tunnel between Floors built on two patches of a floor's faces (Edit Mode) is attached to that floor; it
# carries this mark, so Bake and Join opens its mouths onto the patches (_open_mouths)
PATCH_TUNNEL = 'ps1_tunnel_on_patches'


def patch_mouths(guide, tile):
    """A floor-patch tunnel's two mouths, from its guide (world): (floor point under the mouth's middle, the way into the
    tunnel (level), the way across, half the mouth's width, its height), the outlines' reach read from the mouth
    splines. [] when the guide is not such a tunnel's."""
    data = guide.data if guide.type == 'CURVE' else None
    if data is None or not data.splines or data.splines[0].type != 'BEZIER' or len(data.splines) < 3:
        return []
    M = guide.matrix_world
    spine = data.splines[0].bezier_points
    ends = ((spine[0], M @ spine[0].handle_right), (spine[-1], M @ spine[-1].handle_left))
    outlines = [[M @ Vector(p.co[:3]) for p in sp.points] for sp in data.splines[1:3]]
    mouths = []
    for (bp, handle), outline in zip(ends, outlines):
        mid = M @ bp.co
        inward = handle - mid
        inward.z = 0.0
        if inward.length < 1e-6 * tile:
            return []
        inward.normalize()
        across = inward.cross(Vector((0.0, 0.0, 1.0))).normalized()
        half = max(abs((p - mid).dot(across)) for p in outline)
        height = max(p.z - mid.z for p in outline)
        mouths.append((mid, inward, across, half, height))
    return mouths


def _open_mouths(mesh, matrix, mouths, tile, skin):
    """A floor-patch tunnel's mouths onto its patches (PATCH_TUNNEL), before Bake and Join: what of the piece stands
    behind a mouth's plane (its Outer Skin's rim leaning back over the patch) is brought onto the plane, and what of the
    rim lies in the plane below the floor (the skin's lip round the tunnel's floor, which would hang under the patch's
    edge and give that edge a third face) is cut away at the floor's height, so the tunnel's floor and the lip's
    sides above the floor meet the floor's edge alone, to be welded there; below the floor the skin is left open at
    the mouth, as a piece standing on the floor is at its base (the floor, or the cliff under its edge, stands in).
    `mouths`: patch_mouths; `skin`: the Outer Skin's thickness (world; 0 without). Changes `mesh`; returns how many
    faces went."""
    tol = 0.01 * tile
    gone = 0
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.transform(matrix)
        for mid, inward, across, half, height in mouths:
            reach = half + skin + tile
            top = height + skin + tile

            def at(p):
                """Whether `p` is in this mouth's neighbourhood (beside it within its width and skin, up to its top
                and down as far as the skin reaches below its floor, the tunnel's floor sloping away from it)."""
                q = p - mid
                return abs(q.dot(across)) <= reach and -top <= q.z <= top and q.dot(inward) <= skin + tile
            # 1 · onto the plane: nothing of the tunnel stands behind its mouth
            for v in bm.verts:
                d = (v.co - mid).dot(inward)
                if d < 0.0 and at(v.co):
                    v.co -= inward * d
            # 2 · the rim below the floor goes: cut the faces in the plane at the floor's height, then take out those
            #     below it
            # (in the plane within 0.03 tile: the skin's lip leans a little as it leaves the mouth)
            flat = 3 * tol
            plane = [f for f in bm.faces if all(abs((v.co - mid).dot(inward)) <= flat and at(v.co) for v in f.verts)]
            cross = [f for f in plane if min(v.co.z for v in f.verts) < mid.z - tol < mid.z + tol <
                     max(v.co.z for v in f.verts)]
            if cross:
                geom = _in_order(bm, (x for f in cross for x in (*f.verts, *f.edges))) + cross
                bmesh.ops.bisect_plane(bm, geom=geom, dist=tol, plane_co=mid, plane_no=Vector((0.0, 0.0, 1.0)))
            below = [f for f in bm.faces if all(abs((v.co - mid).dot(inward)) <= flat and at(v.co) for v in f.verts)
                     and max(v.co.z for v in f.verts) <= mid.z + tol]
            if below:
                gone += len(below)
                bmesh.ops.delete(bm, geom=below, context='FACES')
        ngons = [f for f in bm.faces if len(f.verts) > 4]
        if ngons:
            bmesh.ops.triangulate(bm, faces=ngons)
        bm.transform(matrix.inverted_safe())
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return gone


def _snap_feet(bm, z0, tree, fverts, fpolys, tol, snap):
    """Move each foot vertex of the piece (on an open edge at height `z0`, world) within `snap` of a vertex of the
    floor at that height onto it, else within `snap` of one of the floor's edges onto the edge, in plan: the floor
    is then cut along the foot without slivers or a T-junction beside a corner. A vertex moves at most a quarter of its
    shortest foot edge. Returns how many moved."""
    feet = [v for v in {v for e in bm.edges if e.is_boundary for v in e.verts} if abs(v.co.z - z0) <= tol]
    moved = 0
    for v in sorted(feet, key=lambda v: v.index):
        p = v.co.xy
        # no further than a quarter of its shortest foot edge: a thin post's foot snapped whole onto the floor's
        # lines would no longer enclose any floor (a grate fence's bars)
        reach = min([snap] + [e.calc_length() / 4 for e in v.link_edges
                              if e.is_boundary and abs(e.other_vert(v).co.z - z0) <= tol])
        vs, es = set(), set()
        for _loc, _n, i, _d in tree.find_nearest_range(Vector((p.x, p.y, z0)), reach):
            poly = fpolys[i]
            for k, a in enumerate(poly):
                b = poly[(k + 1) % len(poly)]
                vs.add(a)
                es.add((min(a, b), max(a, b)))
        best = None
        for i in vs:
            q = fverts[i]
            d = (q.xy - p).length
            if abs(q.z - z0) <= tol and d <= reach and (best is None or d < best[0]):
                best = (d, q.xy)
        if best is None:
            for a, b in es:
                A, B = fverts[a], fverts[b]
                if abs(A.z - z0) > tol or abs(B.z - z0) > tol:
                    continue
                d = B.xy - A.xy
                if d.length_squared < 1e-12:
                    continue
                t = (p - A.xy).dot(d) / d.length_squared
                if 0.0 < t < 1.0:
                    q = A.xy + d * t
                    dist = (q - p).length
                    if dist <= reach and (best is None or dist < best[0]):
                        best = (dist, q)
        if best is not None and best[0] > 1e-6:
            v.co.x, v.co.y = best[1]
            moved += 1
    return moved


def _in_order(bm, elems):
    """The vertices, then the edges, of `elems` by index (indices brought up to date first): a set of BMesh elements
    iterates by memory address, which differs run to run, and a bmesh.ops call given them in that order can weld,
    cut or keep differently (an Octagonal Court on a floor of big triangles joined four ways in four runs)."""
    bm.verts.index_update()
    bm.edges.index_update()
    elems = set(elems)
    return (sorted((x for x in elems if isinstance(x, bmesh.types.BMVert)), key=lambda x: x.index)
            + sorted((x for x in elems if isinstance(x, bmesh.types.BMEdge)), key=lambda x: x.index))


# How often _collapse_hairs makes the same repair (by its key) before leaving it: a second time can be needed (an
# Octagonal Court on uneven floor 2 needs it), a third is a cycle
REPEATS = 2


def _collapse_hairs(target, box, tile):
    """After a standing piece's join (STAND_IN): tidy what the floor's cuts round its feet left a hair apart (under
    0.02 tile) within the piece's box (world, a tile round it), each a T-junction or a sliver otherwise:
    - an edge that short is collapsed (a floor vertex left that far from a foot corner, joined to it: live_bridge.
      split_tees splits a floor edge passing the corner and holds the weld, the two being joined);
    - two vertices that close, not joined, are welded;
    - a vertex that close to the inside of an edge it is not on (a cut grazing a corner, a sloped apron's edge passing
      a floor vertex) is welded into the edge, split there; a face left with five corners is split across. Where the
      vertex already makes a sliver with the edge (a triangle of no area along it, a cut ending by a long floor edge
      of a ported level) the edge is taken out instead, the sliver going into the face across it; where it is already
      joined to the edge's end, under 0.05 tile from it, it is welded into that end. The edges looked at are those
      with an end in the box, however far the other end lies, once nothing inside the box is left (and kept only where
      the level is left with fewer T-junctions);
    - a triangle with no area (a needle of corners on one line) has its longest edge taken out, folding it into the
      face across, where that leaves no more T-junctions.
    A vertex on a wall of the piece stays put. Each change is tried on a copy and kept only where no edge round it
    ends with three faces or a face with more than four corners (edit_repair._hold_overshared would count the
    sliver's face too). Returns how many were made."""
    from . import edit_seat
    lo, hi = box[0] - Vector((tile, tile, tile)), box[1] + Vector((tile, tile, tile))
    M = target.matrix_world
    Mi = M.inverted_safe()
    hair = 0.02 * tile
    inside = lambda p: all(lo[k] <= p[k] <= hi[k] for k in range(3))
    upright = lambda v: any(abs(f.normal.z) < 0.9 for f in v.link_faces)

    def order(a, b):
        """(mover, anchor): the vertex on a wall of the piece stays."""
        if upright(b) and not upright(a):
            return a, b
        if upright(a) and not upright(b):
            return b, a
        return (a, b) if a.index > b.index else (b, a)

    corners = [Mi @ Vector((x, y, z)) for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]
    llo = [min(c[k] for c in corners) for k in range(3)]
    lhi = [max(c[k] for c in corners) for k in range(3)]

    inbox = {}      # find's vertices in the box, for the repair to tell a long floor edge running out of it

    def find(bm, refused, far=False):
        vs = [v for v in bm.verts if llo[0] <= v.co.x <= lhi[0] and llo[1] <= v.co.y <= lhi[1]
              and llo[2] <= v.co.z <= lhi[2]]
        world = {v: M @ v.co for v in vs}
        vs = [v for v in vs if inside(world[v])]
        world = {v: world[v] for v in vs}
        inbox.clear()
        inbox.update(world)
        at = lambda v: tuple(round(c / hair, 1) for c in world[v])   # a key that outlives index changes
        for e in bm.edges:                                            # 1 · short edges
            a, b = e.verts
            if a in world and b in world and (world[a] - world[b]).length < hair:
                key = ('e', frozenset((at(a), at(b))))
                if key not in refused:
                    return key, order(a, b), None
        from mathutils import kdtree
        tree = kdtree.KDTree(len(vs))
        for i, v in enumerate(vs):
            tree.insert(world[v], i)
        tree.balance()
        for v in vs:                                                  # 2 · close vertices, not joined
            for _co, i, _d in tree.find_range(world[v], hair):
                w = vs[i]
                if w is v or any(e.other_vert(v) is w for e in v.link_edges):
                    continue
                key = ('v', frozenset((at(v), at(w))))
                if key not in refused:
                    return key, order(v, w), None
        # edges in the box; then (far) edges with an end in it: on a floor of big faces (a ported level) the edge a
        # cut ended by can run many tiles past it. The far edges are looked at only once nothing in the box is left,
        # so a repair the box alone makes is made as before
        ends = dict(world)
        edges = []
        for e in bm.edges:
            a, b = e.verts
            if (a in world or b in world) if far else (a in world and b in world):
                for x in (a, b):
                    if x not in ends:
                        ends[x] = M @ x.co
                edges.append(e)
        if not edges:
            return None, None, None
        mids = kdtree.KDTree(len(edges))
        for i, e in enumerate(edges):
            mids.insert((ends[e.verts[0]] + ends[e.verts[1]]) / 2, i)
        mids.balance()
        reach = max((ends[e.verts[0]] - ends[e.verts[1]]).length for e in edges) / 2 + hair
        for v in vs:                                                  # 3 · a vertex by an edge's inside
            p = world[v]
            for _co, i, _d in sorted(mids.find_range(p, reach), key=lambda r: r[1]):
                e = edges[i]
                if v in e.verts:
                    continue
                A, B = ends[e.verts[0]], ends[e.verts[1]]
                d = B - A
                if d.length_squared < hair * hair:
                    continue
                t = (p - A).dot(d) / d.length_squared
                if not (hair / d.length < t < 1 - hair / d.length) or (A + d * t - p).length >= hair:
                    continue
                near_end = [x for x in e.verts if any(g.other_vert(v) is x for g in v.link_edges)
                            and (ends[x] - p).length < 2.5 * hair]
                if near_end and far:
                    # joined to the edge's end already, a little over a hair from it: splitting the edge beside it
                    # would double the edge between them; weld it into the end instead
                    key = ('s', frozenset((at(v), tuple(round(c / hair, 1) for c in ends[near_end[0]]))))
                    if key not in refused:
                        return key, order(v, near_end[0]), None
                    continue
                key = ('t', at(v), frozenset(tuple(round(c / hair, 1) for c in ends[x]) for x in e.verts))
                if key not in refused:
                    return key, (v, e), t
        return None, None, None

    def needle(bm, refused):
        """A triangle in the box with no area (its corners on one line, under a tenth of a hair off it), and its
        longest edge, which taking out folds it into the face across."""
        for f in bm.faces:
            if len(f.verts) != 3:
                continue
            ps = [M @ v.co for v in f.verts]
            if not all(inside(p) for p in ps):
                continue
            longest = max(f.edges, key=lambda e: e.calc_length())
            span = (M @ longest.verts[0].co - M @ longest.verts[1].co).length
            if span < hair:
                continue
            area = (ps[1] - ps[0]).cross(ps[2] - ps[0]).length / 2
            if area > 0.05 * hair * span:
                continue
            key = ('n', frozenset(tuple(round(c / hair, 1) for c in p) for p in ps))
            if key not in refused:
                v = next(x for x in f.verts if x not in longest.verts)
                return key, (v, longest), None
        return None, None, None

    def folds(bm):
        """How many edges of the level have three faces or more, and faces no area (world: a hair squared over 100)."""
        least = hair * hair * 0.01
        scale = abs(M.to_3x3().determinant()) ** (2.0 / 3.0) or 1.0
        return (sum(len(e.link_faces) > 2 for e in bm.edges) +
                sum(f.calc_area() * scale < least for f in bm.faces))

    def tees(bm):
        """The level's T-junctions as Check Level Mesh counts them (mesh_audit.t_junctions, world space)."""
        from . import mesh_audit
        copy = bm.copy()
        try:
            copy.transform(M)
            return len({v for v, _e in mesh_audit.t_junctions(copy, tile)})
        finally:
            copy.free()

    def zip_slits(bm):
        """The vertices in the box a hair apart and not joined, welded all at once (each pair's anchor as `order` picks
        it), the faces of no area round them taken out and n-gons split: a copy of `bm`, kept (returned) only where it
        leaves no edge with three faces or face with more than four corners round them, and the level no more folds or
        T-junctions than before and fewer of one; else None."""
        from mathutils import kdtree
        vs = [v for v in bm.verts if llo[0] <= v.co.x <= lhi[0] and llo[1] <= v.co.y <= lhi[1]
              and llo[2] <= v.co.z <= lhi[2]]
        world = {v: M @ v.co for v in vs}
        vs = sorted((v for v in vs if inside(world[v])), key=lambda v: v.index)
        if len(vs) < 2:
            return None
        tree = kdtree.KDTree(len(vs))
        for i, v in enumerate(vs):
            tree.insert(world[v], i)
        tree.balance()
        pairs = []
        for v in vs:
            for _co, i, _d in sorted(tree.find_range(world[v], hair), key=lambda r: r[1]):
                w = vs[i]
                if w.index > v.index and not any(e.other_vert(v) is w for e in v.link_edges):
                    pairs.append(order(v, w))
        if not pairs:
            return None
        trial = bm.copy()
        trial.verts.ensure_lookup_table()
        parent = {}

        def root(i):
            while parent.get(i, i) != i:
                i = parent[i]
            return i
        for m, a in pairs:
            rm, ra = root(m.index), root(a.index)
            if rm != ra:
                parent[rm] = ra
        members = sorted({x.index for p in pairs for x in p})
        targetmap = {trial.verts[i]: trial.verts[root(i)] for i in members if root(i) != i}
        kept = [trial.verts[i] for i in members if root(i) == i]
        bmesh.ops.weld_verts(trial, targetmap=targetmap)
        near = {w for x in kept if x.is_valid for f in x.link_faces for w in f.verts}
        around = _in_order(trial, (e for x in near for e in x.link_edges))
        if around:
            bmesh.ops.dissolve_degenerate(trial, dist=0.25 * hair, edges=around)
        edit_seat._split_ngons([x for x in kept if x.is_valid], hair)
        near = {w for w in near if w.is_valid}
        sound = all(len(e.link_faces) <= 2 for x in near for e in x.link_edges) and \
            all(len(f.verts) <= 4 for x in near for f in x.link_faces)
        if sound:
            was_folds, now_folds = folds(bm), folds(trial)
            was_tees, now_tees = tees(bm), tees(trial)
            if now_folds <= was_folds and now_tees <= was_tees and (now_folds < was_folds or now_tees < was_tees):
                return trial
        trial.free()
        return None

    bm = bmesh.new()
    done, refused = 0, set()
    # how often each repair was made, by the same keys: none is made more than REPEATS times. Near three vertices
    # almost in line, each a hair from the edge between the other two, every weld into an edge was kept and made the
    # next, round and round, until the 64 tries ran out with a triangle of no area never folded (a Molten Pavilion's
    # foot on a floor of big triangles: Bake and Join refused, or with Join Anyway a hidden face)
    applied = {}
    # the whole-level counts for `bm` as it stands (each a pass over every edge, the T-junctions a copy of the level
    # too): `bm` changes only when a try is kept, so each is counted once for it, not again for every refused try,
    # and a kept try's counts become the next try's "before"
    bm_folds = bm_tees = None
    try:
        bm.from_mesh(target.data)
        for _round in range(3):
            for _try in range(64):
                skip = refused | {k for k, n in applied.items() if n >= REPEATS}
                key, pair, t = find(bm, skip)
                if key is None:
                    key, pair, t = needle(bm, skip)
                far = key is None
                if far:
                    key, pair, t = find(bm, skip, far=True)
                if key is None:
                    break
                trial = bm.copy()
                trial.verts.ensure_lookup_table()
                trial.edges.ensure_lookup_table()
                if key[0] == 'n' or key[0] == 't' and \
                        any(len(f.verts) == 3 and pair[0] in f.verts for f in pair[1].link_faces) and \
                        not all(x in inbox for x in pair[1].verts):
                    # the vertex already makes a sliver with the edge (a triangle of no area along it): take the edge
                    # out, so the sliver goes into the face across it and the vertex is that face's corner
                    v, e = trial.verts[pair[0].index], trial.edges[pair[1].index]
                    near = {w for f in e.link_faces for w in f.verts}
                    if len(e.link_faces) == 2:
                        bmesh.ops.dissolve_edges(trial, edges=[e], use_verts=False)
                    else:
                        bmesh.ops.delete(trial, geom=[f for f in e.link_faces if v in f.verts], context='FACES_ONLY')
                        if e.is_valid and not e.link_faces:
                            bmesh.ops.delete(trial, geom=[e], context='EDGES')
                    if v.is_valid:
                        edit_seat._split_ngons([v], hair)
                elif key[0] == 't':
                    v, e = trial.verts[pair[0].index], trial.edges[pair[1].index]
                    _ne, s_v = bmesh.utils.edge_split(e, e.verts[0], t)
                    s_v.co = Mi @ (M @ v.co)
                    near = {w for x in (v, s_v) for f in x.link_faces for w in f.verts} - {s_v}
                    bmesh.ops.weld_verts(trial, targetmap={s_v: v})
                    if v.is_valid:
                        edit_seat._split_ngons([v], hair)
                else:
                    m, a = trial.verts[pair[0].index], trial.verts[pair[1].index]
                    near = {w for x in (m, a) for f in x.link_faces for w in f.verts} - {m}
                    bmesh.ops.weld_verts(trial, targetmap={m: a})
                def sound():
                    return all(len(e.link_faces) <= 2 for x in near if x.is_valid for e in x.link_edges) and \
                        all(len(f.verts) <= 4 for x in near if x.is_valid for f in x.link_faces)
                ok = sound()
                rescued = False
                if not ok:
                    # the weld folded faces of no area onto each other (a needle of slivers a few thousandths of a tile
                    # wide): take those out, and keep it if that leaves the level sound and no worse
                    around = _in_order(trial, (e for x in near if x.is_valid for e in x.link_edges))
                    if around:
                        bmesh.ops.dissolve_degenerate(trial, dist=0.25 * hair, edges=around)
                        near = {w for w in near if w.is_valid}
                        ok = rescued = sound() and all(f.calc_area() > 1e-12 for x in near for f in x.link_faces)
                trial_folds = trial_tees = None
                if ok and rescued:
                    # what the clean-up took out can leave a fold beyond the faces round it: kept only where the level as a
                    # whole has no more edges with three faces or faces of no area than before
                    if bm_folds is None:
                        bm_folds = folds(bm)
                    trial_folds = folds(trial)
                    ok = trial_folds <= bm_folds
                if ok and (far or rescued or key[0] == 'n'):
                    # past the box's own repairs, rescued, or a needle folded: kept only where the level is left with fewer
                    # T-junctions (no more, rescued or a needle) (a long floor edge's other end lies out of the box, where
                    # a repair's new edges can pass other vertices)
                    if bm_tees is None:
                        bm_tees = tees(bm)
                    trial_tees = tees(trial)
                    before, after = bm_tees, trial_tees
                    ok = after < before if far and not rescued and key[0] != 'n' else after <= before
                    if not ok and key[0] == 'n' and after <= before + 2:
                        # a needle folded at the cost of a T-junction or two: a triangle of no area is a face
                        # hidden in the level, which Bake and Join refuses, a T-junction one it warns of, so the fold
                        # is kept where the level is left with fewer folds or faces of no area
                        if bm_folds is None:
                            bm_folds = folds(bm)
                        trial_folds = folds(trial)
                        ok = trial_folds < bm_folds
                if ok:
                    bm.free()
                    bm = trial
                    bm_folds, bm_tees = trial_folds, trial_tees
                    done += 1
                    applied[key] = applied.get(key, 0) + 1
                else:
                    trial.free()
                    refused.add(key)
            # what no single weld could take: a slit the floor's cuts left open along a line, its two sides'
            # vertices a hair apart and not joined, each weld alone folding the faces between (an Octagonal Court on a
            # floor of big triangles, on some processors: 4 hidden faces, 3 n-gons of no area): all welded at once
            zipped = zip_slits(bm)
            if zipped is None:
                break
            bm.free()
            bm = zipped
            bm_folds = bm_tees = None
            done += 1
            refused = set()
        if done:
            bm.to_mesh(target.data)
    finally:
        bm.free()
    if done:
        target.data.update()
    return done


def _boundary_cycles(bm):
    """The mesh's open edges as cycles of vertices, in order round each hole (vertices where two holes meet end a
    walk; such a walk is left out)."""
    cycles, seen = [], set()
    for e0 in bm.edges:
        if not e0.is_boundary or e0 in seen:
            continue
        start, v, e, cyc = e0.verts[0], e0.verts[1], e0, [e0.verts[0]]
        seen.add(e0)
        while v is not start:
            cyc.append(v)
            nxt = [g for g in v.link_edges if g.is_boundary and g is not e]
            if len(nxt) != 1 or nxt[0] in seen and nxt[0].other_vert(v) is not start:
                cyc = None
                break
            e = nxt[0]
            seen.add(e)
            v = e.other_vert(v)
        if cyc and len(cyc) >= 3:
            cycles.append(cyc)
    return cycles


def _cap_ends(bm, z0, tol, tile):
    """Cap each run of an open edge loop that leaves height `z0` and comes back to it within a tile (an uncapped wall
    end standing on the floor) with a face, where the run lies in one upright plane; split into triangles past four
    corners, facing the way the faces beside it do. Returns how many caps were made."""
    made = 0
    for cyc in _boundary_cycles(bm):
        n = len(cyc)
        at = [abs(v.co.z - z0) <= tol for v in cyc]
        if all(at) or not any(at):
            continue
        first = at.index(True)
        order = cyc[first:] + cyc[:first]
        on = at[first:] + at[:first]
        i = 0
        while i < n:
            j = i + 1
            while j < n and not on[j]:
                j += 1
            if j == i + 1 or j >= n and not on[0]:
                i = j
                continue
            run = order[i:j + 1] if j < n else order[i:] + order[:1]
            i = j
            a, b = run[0].co, run[-1].co
            if not (tol < (b - a).length <= tile) or len(run) < 3:
                continue
            ref = (run[1].co - a).cross(b - a)
            if ref.length <= tol * tol:
                ref = max(((v.co - a).cross(b - a) for v in run[1:-1]), key=lambda c: c.length)
            if ref.length <= tol * tol:
                continue
            ref.normalize()
            if abs(ref.z) > 0.2 or any(abs((v.co - a).dot(ref)) > tol for v in run):
                continue
            try:
                face = bm.faces.new(run)
            except ValueError:
                continue
            # face the way the face across its first edge does: the two walk a shared edge in opposite directions
            e = face.loops[0].edge
            other = next((g for g in e.link_faces if g is not face), None)
            if other is not None:
                lo = next(l for l in other.loops if l.edge is e)
                if lo.vert is face.loops[0].vert:
                    face.normal_flip()
            if len(run) > 4:
                bmesh.ops.triangulate(bm, faces=[face])
            made += 1
    return made


def join_target_problem(target):
    """Check the actual target before a dry run can give it private mesh data."""
    data = target.data
    if not target.is_editable or not data.is_editable:
        return f'{target.name} is linked. Make the object and its mesh local before joining.'
    if data.shape_keys is not None:
        return f'{target.name} has shape keys. Convert the live piece to a separate mesh copy instead.'
    if data.users > 1 and any(ob != target and ob.type == 'MESH' and ob.data == data for ob in bpy.data.objects):
        return (f'{target.name} shares its mesh with another object. Select {target.name} and choose '
                'Object > Relations > Make Single User > Object & Data before joining.')
    return ''


def open_arcade_end(ob):
    """An open-ended arcade seats against a cliff. A capped doorway stands on the floor."""
    from . import live_node_assets
    mod = live_node_assets.modifier(ob)
    return bool(mod and mod.node_group and not (_get(mod, 'Start Cap', True) and _get(mod, 'End Cap', True)))


def attach_target(ob):
    target = ob.get(ATTACH) if ob is not None else None
    if isinstance(target, bpy.types.Object) and target.type == 'MESH' and target.name in bpy.data.objects:
        return target
    return None


# How far (tiles) above uneven ground Bake and Join moves the feet of a piece that stands on it down onto it (and up
# out of it, short of the piece's next row): piers, a flight's cheeks, a standing rock, fence posts.
DRAPE = {'arch_arcade': 4.0, 'stair_flight': 4.0, 'cliff_walk': 4.0, 'fence': 4.0, 'battlement': 4.0}


def _ground_following_battlement(ob):
    """Keep a wall's body above ground when its guide rises as far as its original flat top."""
    if ob.get('ps1_live_asset') != 'battlement':
        return False
    style = ob.get('ps1_battlement_style')
    if style in ('PARAPET', 'PLAIN'):     # low walls (Plain Parapet: Merlons off)
        return True
    mod = next((m for m in ob.modifiers if m.type == 'NODES' and m.node_group is not None and
                m.node_group.get('ps1_live_battlement')), None)
    if mod is None:
        return False
    api = core()
    height = api.gn_get(mod, api._iface_identifier(mod.node_group, 'Wall Height (tiles)'), 3.0)
    thickness = api.gn_get(mod, api._iface_identifier(mod.node_group, 'Thickness (tiles)'), 1.0)
    if height is None or height <= 0:
        return False
    if not style and thickness is not None and height <= 1.0 and thickness <= 0.5:
        return True  # a default Parapet saved before the style was recorded
    if not ob.data.splines:
        return False
    spline = ob.data.splines[0]
    points = spline.bezier_points if spline.type == 'BEZIER' else spline.points
    if len(points) < 2:
        return False
    z = [(ob.matrix_world @ Vector(p.co[:3])).z for p in points]
    tile = float(api.gn_get(mod, api._iface_identifier(mod.node_group, 'Tile Size'), 2.048) or 2.048)
    tile_z = abs((ob.matrix_world.to_3x3() @ Vector((0.0, 0.0, tile))).z)
    if tile_z < 1e-6:
        return False
    rise = max(z) - z[0]
    return rise > 0.02 * tile_z and rise >= (height - 0.04) * tile_z


def base_faces(mesh, matrix, tile):
    """The indices of a round piece's faces lying flat at the height of its base (within the T-junction distance):
    an apron or pad on the floor, facing up, or an underside, facing down. Standing on the floor, the join takes the
    floor out from under them (edit_seat.stand_round), so they never lie on it."""
    if not len(mesh.vertices):
        return set()
    tol = 0.02 * float(tile)
    nmat = matrix.to_3x3().inverted_safe().transposed()
    heights = [(matrix @ v.co).z for v in mesh.vertices]
    low = min(heights)
    return {p.index for p in mesh.polygons
            if abs((nmat @ p.normal).normalized().z) > 0.999 and all(heights[i] - low <= tol for i in p.vertices)}


def _round_note(target, welded):
    """What Bake and Join did with a round base on the floor, for its report: '' when it had none standing there."""
    from . import edit_seat
    faces = int(target.get('ps1_join_round_faces', 0) or 0)
    moved = int(target.get('ps1_join_round_moved', 0) or 0)
    dropped = int(target.get('ps1_join_round_dropped', 0) or 0)
    why = edit_seat.ROUND_WHY.get(target.get('ps1_join_round_why') or '', '')
    parts = []
    feet = int(target.get('ps1_join_round', 0) or 0)
    if feet > 1:
        parts.append(f'{feet} of its feet stand in the floor, re-cut round them ({faces} faces)')
    elif feet:
        parts.append(f'its base stands in the floor, re-cut round it ({faces} {"face" if faces == 1 else "faces"})')
        if moved:
            parts.append(f'{moved} base {"corner" if moved == 1 else "corners"} set on the sloping floor')
    elif why:
        parts.append(f'the floor was cut along its base, not re-cut round it ({why})')
    if dropped:
        parts.append(f'its underside on the floor left out ({dropped} {"face" if dropped == 1 else "faces"}: '
                     f'a piece standing on the floor is open at its base)')
    if welded:
        parts.append(f'{welded} end {"vertex" if welded == 1 else "vertices"} welded')
    return ', '.join(parts)


# True while bake_and_join tries a round base on copies (live_bake_check) before judging the faces at its base
_ROUND_TRIAL = [False]


# What a Bake and Join came to: status is the operator's return ('FINISHED' or 'CANCELLED'), level its report level,
# message the report, details what the check before baking also reads (history, welded, unwelded, draped, ...).
BakeOutcome = namedtuple('BakeOutcome', 'status level message details')


def bake_and_join(context, ob, target, close_gaps=True, round_seat=True, measure_landing=None):
    """All of Bake and Join: convert the live piece `ob` (evaluated) to a mesh and weld it into `target`, seating its
    underside on the walls and its feet on the floor, replacing this piece's earlier bake into `target` when the mesh
    is just as that left it. `round_seat`: a Revolve Profile standing on the floor has the floor re-cut round its base
    ring (edit_seat.stand_round); off, the floor is cut along the ring's edges as for any foot (the join in earlier builds).
    The operator reports what this returns; Check Before Baking (live_bake_check) runs it on copies. Returns a
    BakeOutcome; the target is untouched unless the status is 'FINISHED'."""
    from .live_bridge import join_into
    from . import live_cave
    problem = join_target_problem(target)
    if problem:
        return BakeOutcome('CANCELLED', 'WARNING', problem, {'refused': 'target'})
    status = bake_history.inspect(ob, target)
    history = status.state
    if history == 'changed':
        return BakeOutcome('CANCELLED', 'WARNING', bake_history.refusal(status, target.name,
                           'To keep these edits, duplicate the live piece and convert that copy to Mesh separately.'),
                           {'history': history, 'refused': 'changed'})
    graph = context.evaluated_depsgraph_get()
    mesh = core().mesh_from_evaluated(ob, graph)
    if not len(mesh.polygons):
        bpy.data.meshes.remove(mesh)
        if ob.get('ps1_live_asset') == 'section_loft':
            return BakeOutcome('CANCELLED', 'WARNING', 'Check the preview and keep five points in each open '
                               'Section Loft profile.', {'refused': 'empty'})
        return BakeOutcome('CANCELLED', 'WARNING', 'This piece has no geometry to join', {'refused': 'empty'})
    # Baked into this mesh before, and the mesh is just as that bake left it: test against the mesh as it was
    # before, and take the earlier bake out before joining this one (Bake again).
    against = bake_history.before_mesh(ob) if history == 'ready' else None
    kind = ob.get('ps1_live_asset')
    if kind == 'section_loft':
        from . import section_loft
        why = section_loft.join_problem(ob, target, against or target.data, E.tile_of(context, ob))
        if why:
            bpy.data.meshes.remove(mesh)
            return BakeOutcome('CANCELLED', 'WARNING', why, {'refused': 'section'})
    # a Revolve Profile's base stands in the floor round its axis (the object's origin, in plan)
    round_base = ob.matrix_world.translation.to_2d() if round_seat and kind == 'revolve_profile' else None
    tile = ob.get('ps1_piece_tile', core().tile_size(context))
    landing_note = ''
    if kind == 'stair_flight' and ob.get('ps1_drawn_on_level') and ob.ps1_fit_stair_landing:
        from . import stair_landing
        try:
            mesh, landing_note = stair_landing.fit(context, ob, mesh, target, against, tile)
            if landing_note and measure_landing is not None:
                measure_landing(mesh)
            graph = context.evaluated_depsgraph_get()
        except (ValueError, RuntimeError, KeyError, ReferenceError) as exc:
            bpy.data.meshes.remove(mesh)
            return BakeOutcome('CANCELLED', 'WARNING', f'Could not fit the stair landing. {exc}', {})
    skip = base_faces(mesh, ob.matrix_world, tile) if round_base is not None else set()
    lying = _faces_on(mesh, ob.matrix_world, target, graph, tile, against, skip=skip)
    depth_note = ''
    if kind in {'cliff_walk', 'stepping_stones'} and not ob.get(STAND_IN):
        from . import guide_clearance as clearance, live_node_assets
        drop = clearance.depth_below(ob, mesh, target, graph, tile, against)
        if drop is not None:
            depth_note = clearance.depth_hint(ob, drop)
            if _get(live_node_assets.modifier(ob), clearance.DEPTH[kind]) > drop + .001:
                bpy.data.meshes.remove(mesh)
                return BakeOutcome('CANCELLED', 'WARNING', 'The piece extends through the floor. ' + depth_note,
                                   {'refused': 'depth'})
    stood_in = 0
    # A room fitted on a patch inside a bigger floor, with its Outer Skin: its walls have an outside face, so it stands
    # in the floor as a standing piece does (its own floor lying on the floor left out, the floor between its walls'
    # inner and outer feet taken out) rather than welding by its foot alone, which would give the patch's outline
    # edges three faces (live_room.join_problem)
    room_stands = False
    if kind == 'live_room' and round_base is None:
        from . import live_room
        room_stands = live_room.has_skin(ob) and bool(live_room.join_problem(mesh, ob.matrix_world, target, against,
                                                                             tile))
    if round_base is None and ((ob.get(STAND_IN) and kind != 'live_room') or room_stands):
        # A piece placed on the floor's faces (Find & Create, At Selection): its own faces lying flat on the floor (a
        # court's paving, a stone's underside) are left out, and on level floor what is buried under it too (a
        # court's skirt, the stone's sides below the floor), so the floor stands in for them (_stand_in); the piece
        # then stands on the floor along the edges left open there (edit_seat.stand), the floor inside a closed foot
        # taken out. When that is the whole piece (an arcade on level ground) there is nothing to join. Check Before
        # Baking and the cut-down check before the join hold a join this would leave with a fault.
        flat = _faces_on(mesh, ob.matrix_world, target, graph, tile, against, which=True) if lying else []
        work = mesh.copy()
        gone, changed = _stand_in(work, ob.matrix_world, _target_tree(target, graph, against, with_mesh=True), tile,
                                  flat, origin=ob.matrix_world.translation.copy())
        if not changed:
            bpy.data.meshes.remove(work)
        else:
            if len(work.polygons):
                bpy.data.meshes.remove(mesh)
                mesh, stood_in, lying = work, gone, 0
            else:
                bpy.data.meshes.remove(work)
                bpy.data.meshes.remove(mesh)
                return BakeOutcome('CANCELLED', 'WARNING',
                                   f'All of {ob.name} lies on or under the faces of {target.name}, so there is '
                                   f'nothing to join (an Arch Arcade on level ground: its walk is the floor, its '
                                   f'piers below it; to lead one off a ledge, select the ledge\'s edges and use Live '
                                   f'Piece from Edges). Move it, or convert a copy to Mesh instead.',
                                   {'refused': 'lying'})
    opened = 0
    if ob.get(PATCH_TUNNEL) and ob.type == 'CURVE':
        # a tunnel between two patches of this floor: its mouths open onto the patches (_open_mouths); no Transition
        # Strips: the skin left open under a mouth is not a gap to close (a strip there lies against the cliff)
        mouths = patch_mouths(ob, float(tile))
        if mouths:
            mod = next((m for m in ob.modifiers if m.type == 'NODES'), None)
            skin = 0.0
            if mod is not None and _get(mod, 'Outer Skin', False):
                skin = float(_get(mod, 'Skin Thickness (tiles)', 0.0) or 0.0) * float(tile)
            opened = _open_mouths(mesh, ob.matrix_world, mouths, float(tile), skin)
            if opened:
                lying = _faces_on(mesh, ob.matrix_world, target, graph, tile, against)
    if round_base is None and round_seat and ob.get(STAND_IN) and kind in ROUND_STANDING:
        # each closed foot loop re-cut round its own middle (a pavilion's pillars, a court's ring round its yard)
        round_base = 'EACH'
    round_why = ''
    if not lying and skip and not _ROUND_TRIAL[0]:
        # Faces lying flat at its base (an apron, a pad, an underside) are fine only where the floor is re-cut round it,
        # which takes the floor out under them: where that would not seat it (the floor is cut along its base instead),
        # they are judged as any piece's are. Tried on copies first, only when they do lie on the floor.
        every = _faces_on(mesh, ob.matrix_world, target, graph, tile, against)
        if every:
            from . import live_bake_check
            _ROUND_TRIAL[0] = True
            try:
                trial = live_bake_check.check(context, ob, target=target, quick=True, crop=False, close_gaps=close_gaps)
            finally:
                _ROUND_TRIAL[0] = False
            if trial.error or trial.refused or not trial.round_seated:
                lying, round_why = every, trial.round_why
    if lying:
        bpy.data.meshes.remove(mesh)
        if depth_note:
            return BakeOutcome('CANCELLED', 'WARNING', f'{lying} overlapping faces. ' + depth_note,
                               {'refused': 'lying'})
        from .edit_seat import ROUND_WHY
        why = (f' The floor could not be re-cut round its base ({ROUND_WHY[round_why]}), so those at its base would lie '
               f'on the floor too.' if round_why in ROUND_WHY else '')
        return BakeOutcome('CANCELLED', 'WARNING',
                           f'{lying} faces of this piece lie on the faces of {target.name}, so joining would '
                           f'weld overlapping faces.{why} Move it off them (Tab, G on the guide; Lead the Other '
                           f'Way leads onto the land), or convert a copy to Mesh instead.', {'refused': 'lying'})
    if kind == 'live_room' and not room_stands:
        from . import live_room
        why = live_room.join_problem(mesh, ob.matrix_world, target, against,
                                     ob.get('ps1_piece_tile', core().tile_size(context)))
        if why:
            bpy.data.meshes.remove(mesh)
            return BakeOutcome('CANCELLED', 'WARNING', why, {'refused': 'shared'})
    if history == 'ready':
        bake_history.restore(ob, target)
        before = bake_history.before_mesh(ob)
    else:
        before = bake_history.snapshot(target)
    W = ob.matrix_world
    footprint = [W @ v.co for v in mesh.vertices]
    footprint = (Vector((min(p.x for p in footprint), min(p.y for p in footprint), min(p.z for p in footprint))),
                 Vector((max(p.x for p in footprint), max(p.y for p in footprint), max(p.z for p in footprint))))
    piece = bpy.data.objects.new(ob.name + ' Mesh', mesh)
    for coll in ob.users_collection:
        coll.objects.link(piece)
    piece.matrix_world = ob.matrix_world.copy()
    piece['ps1_piece_tile'] = ob.get('ps1_piece_tile', core().tile_size(context))
    # Pieces solid against the wall they leave (a flight's cheeks, a Stepped Walk's rock body, an arcade's first pier, a
    # rock shelf standing on the ground) enclose the wall between their side edges: Bake and Join takes that panel out.
    exit_points = []
    if ob.get('ps1_live_asset') == 'live_cave':
        exit_points = live_cave.before_join(ob, mesh)
    # Weld only (no seating on walls, no standing on floors) where the piece's foot is the floor's own outline: a fitted
    # Live Room's walls, and a cliff or mountain traced from a floor's edges (Selected Edges to Spline). Standing would
    # take the floor inside a closed foot loop out, and round a traced floor that is the floor itself.
    from . import spline_shapes
    weld_only = (kind in {'live_room', 'section_loft'} and not room_stands) or spline_shapes.is_shape(ob)
    landing = kind == 'stepped_walk' and bool(ob.get('ps1_slope_landing'))
    drape = 4.0 if landing else DRAPE.get(kind, 0.0)
    # A skin standing in a floor cuts new corners into the surrounding faces. Use the
    # footing pass to split straight quad corners before export, just as for a wall.
    footing = 'room' if room_stands else ''
    if kind == 'fence':
        footing = 'fence'
    elif kind == 'arch_arcade' and open_arcade_end(ob):
        footing = 'arcade'
    elif kind == 'cliff_walk':
        footing = 'walk'
    elif landing_note:
        footing = 'stair'
    elif kind == 'stair_flight':
        footing = 'flight'
    elif kind == 'battlement' and not ob.get('ps1_battlement_on_walls'):
        from . import live_node_assets
        mod = live_node_assets.modifier(ob)
        if mod and _get(mod, 'Wall Height (tiles)', 1.) <= 0:
            footing = 'posts'
        elif ob.data.splines and ob.data.splines[0].use_cyclic_u:
            footing = 'yard'
        else:
            footing = 'wall'
    welded = join_into(context, piece, target, close_sides=kind in {'stair_flight', 'stepped_walk', 'arch_arcade', 'cliff_walk',
                                                                       'battlement'},
                       # a battlement on top of a room's walls hangs its back over the walls' backs: no ground to find
                       drape=0.0 if ob.get('ps1_battlement_on_walls') else drape,
                       fit_courses=landing,
                       footing=footing, follow_ground=footing == 'posts' or _ground_following_battlement(ob),
                       weld_only=weld_only, close_gaps=close_gaps and not ob.get(PATCH_TUNNEL) and kind != 'section_loft',
                       round_base=round_base)
    if (ob.get(STAND_IN) and kind != 'live_room') or room_stands:
        _collapse_hairs(target, footprint, float(tile))
    port = live_cave.after_join(context, target, exit_points, ob.get('ps1_piece_tile', core().tile_size(context))) if exit_points else None
    bake_history.remember(ob, target, before)
    # A viewport-only hide leaves the generated faces on top of the baked
    # mesh in a render. Retire the local guide, respecting shared placements.
    from . import contract
    contract.retire(ob)
    again = ' (the earlier bake was taken out first)' if history == 'ready' else ''
    unwelded = int(target.get('ps1_join_unwelded', 0) or 0)
    draped = int(target.get('ps1_join_draped', 0) or 0)
    refused = int(target.get('ps1_join_drape_refused', 0) or 0)
    strips = int(target.get('ps1_join_strips', 0) or 0)
    details = {'history': history, 'welded': welded, 'unwelded': unwelded, 'draped': draped, 'drape_refused': refused,
               'strips': strips, 'stood_in': stood_in, 'landing': landing_note}
    # a piece clear of the edges (Stepping Stones) said "0 end vertices welded", as if a weld had failed
    weld_note = (f'{welded} end {"vertex" if welded == 1 else "vertices"} welded' if welded else
                 'no end vertex welded: it stands clear of the open edges')
    if kind == 'section_loft':
        weld_note = E.plural(welded, 'border vertex', 'border vertices') + ' welded'
    if landing_note:
        weld_note += '. Stair fit — ' + landing_note
    if round_base is not None:
        details['round'] = int(target.get('ps1_join_round', 0) or 0)
        details['round_why'] = target.get('ps1_join_round_why', '')
        weld_note = _round_note(target, welded) or weld_note
    if stood_in:
        weld_note += (f'; {stood_in} of its faces lay on or under the floor, so the floor stands in for '
                      f'{"it" if stood_in == 1 else "them"}')
    if strips:
        weld_note += (f', {strips} gap{"s" if strips != 1 else ""} to the level closed with a transition strip '
                      f'({int(target.get("ps1_join_strip_faces", 0) or 0)} faces)')
    if unwelded:
        # Say so rather than leave doubled vertices quietly: Check Level Mesh and Find Unjoined Contacts show them.
        return BakeOutcome('FINISHED', 'WARNING',
                           f'Joined into {target.name}{again}; {weld_note}, but {unwelded} piece '
                           f'{"vertex sits" if unwelded == 1 else "vertices sit"} on vertices of {target.name} without joining '
                           f'(the land\'s edge there already has two faces; a flight climbing away from a '
                           f'ledge does this). Find Unjoined Contacts shows them; Check Level Mesh reports the rest', details)
    exit_note = (f'; its exit is selected ({port}): add another opening to the selection, then Live Tunnel between '
                 f'Openings' if port else '')
    ground_note = (f'; {draped} foot {"vertex" if draped == 1 else "vertices"} set on the uneven ground' if draped else
                   '; its feet were left as drawn (on this ground, setting them on it would not weld cleanly)' if refused else '')
    return BakeOutcome('FINISHED', 'INFO',
                       f'Joined into {target.name}{again}; {weld_note}{ground_note}{exit_note}. The live '
                       f'{"piece" if ob.type == "MESH" else "curve"} is kept, hidden: edit it and Bake and Join again '
                       f'to replace this bake', details)


class PS1_OT_live_bake_join(bpy.types.Operator):
    """Convert this live piece to mesh and weld it into the mesh it was started on. Every piece is checked on copies
first: a join that would run the piece into the level (faces through each other, hidden faces, edges with three
faces) leaves the level unchanged and says where along the guide, and Join Anyway joins it as it is; a Stair Flight
is also kept from adding any other fault. Where the piece stops short of an open edge that faces it, Transition Strips
closes the gap with a strip of faces. A piece Find & Create placed on a mesh's faces (a court, a pavilion, a crater)
stands in that floor: what of it lies on the floor or is buried under level floor is left out, and the floor stands
in for it. A successful bake keeps the live curve, hidden, so you can make another version"""
    bl_idname = 'ps1.live_bake_join'
    bl_label = 'Bake and Join'
    bl_options = {'REGISTER', 'UNDO'}

    close_gaps: BoolProperty(name='Transition Strips', default=True,
                             description='Where the piece stops short of the level (an end up to three quarters of a '
                                         'tile from an open edge that faces it), close the gap with a strip of faces, '
                                         'as Stitch Edges would. A strip that would leave a Check Level Mesh fault '
                                         'is not built. Off: the piece is welded only where it touches')
    check_stairs: BoolProperty(name='Check Stair Flight Before Joining', default=True, options={'HIDDEN'},
                               description='Keep a stair flight from changing the level when its join would add mesh faults')
    join_anyway: BoolProperty(name='Join Anyway', default=False, options={'SKIP_SAVE'},
                              description='Override the automatic seam and intersection check for this join. '
                                          'The dedicated Stair Flight and Section Loft checks still apply')
    # declared last: a new setting keeps the ones above as they were
    round_floor: BoolProperty(name='Re-cut Floor Round Base', default=True,
                              description='A Revolve Profile standing on the floor, or a round piece Find & Create '
                                          'placed on its faces (a tower, a pavilion\'s pillars, a crater): re-cut the '
                                          'floor round its base or each foot and stitch it to their corners, as Sunken '
                                          'Pit cuts its round pads, so nothing is left on an edge it is not part of '
                                          'and nothing under the piece. '
                                          'Where the floor round it cannot be re-cut (a wall or the floor\'s edge too '
                                          'near) the floor is cut along the base, and the report says why. Off: the '
                                          'floor is cut along the base\'s edges, as for any piece\'s feet')

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode: Tab out of Edit Mode with the live piece selected')
            return False
        # a guide curve, or a live mesh piece Find & Create placed on a mesh's faces (a court, a tower)
        if ob is None or not (ob.type == 'CURVE' or (ob.type == 'MESH' and ob.get('ps1_live_asset'))) or \
                attach_target(ob) is None:
            cls.poll_message_set('Select a live piece started on a mesh (its guide curve), with that mesh still in '
                                 'the file')
            return False
        return True

    def execute(self, context):
        import time
        started = time.perf_counter()
        ob = context.active_object
        target = attach_target(ob)
        problem = join_target_problem(target)
        if problem:
            self.report({'WARNING'}, problem)
            return {'CANCELLED'}
        if ob.get('ps1_live_asset') == 'section_loft':
            from . import live_bake_check
            checked = live_bake_check.check(context, ob, target=target, close_gaps=self.close_gaps)
            if not checked.clean:
                self.report({'WARNING'}, checked.message)
                return {'CANCELLED'}
        if self.check_stairs and ob.get('ps1_live_asset') == 'stair_flight':
            from . import live_bake_check
            checked = live_bake_check.check(context, ob, target=target, close_gaps=self.close_gaps)
            unsafe = live_bake_check.join_issue(checked)
            if unsafe:
                tile = float(ob.get('ps1_piece_tile', core().tile_size(context)))
                if live_bake_check.guide_plan_length(ob) < 1e-3 * tile:
                    # emptied, cut to one point or turned straight up: the flight has no steps, only its cheeks'
                    # ends on one spot, and the faults listed would not say why
                    self.report({'WARNING'}, f'Bake and Join left {target.name} unchanged: the guide of {ob.name} has '
                                             'no length seen from above, so the flight has no steps. Tab and draw '
                                             'the guide out again, or delete the piece')
                    return {'CANCELLED'}
                hint = ('Move the stair ends onto open landing edges or bake a separate mesh copy.'
                        if checked.unwelded else 'Adjust the stair landing or the ground, then use Check Before Baking.')
                self.report({'WARNING'}, f'Bake and Join left {target.name} unchanged: {unsafe.rstrip(".")}. {hint}')
                return {'CANCELLED'}
        round_seat, plain_note = self.round_floor, ''
        if not self.join_anyway and round_seat and ob.get(STAND_IN) and ob.get('ps1_live_asset') in ROUND_STANDING:
            round_seat, _ = _choose_cut(context, ob, target, close_gaps=self.close_gaps)
            if not round_seat:
                # the floor re-cut round its feet would leave faults the cut along them does not (feet close
                # together, a floor of big faces): cut the floor along them instead, as with Re-cut Floor Round
                # Base off
                plain_note = (' The floor was cut along its feet, not re-cut round them: re-cut, the join would have '
                              'left faults')
        if not self.join_anyway and ob.get('ps1_live_asset') not in {'stair_flight', 'section_loft'}:
            held = _runs_into(context, ob, target, round_seat=round_seat, close_gaps=self.close_gaps)
            if held:
                self.report({'WARNING'}, held)
                return {'CANCELLED'}
        from . import mesh_workshop
        before = bmesh.new()
        before.from_mesh(target.data)
        try:
            outcome = bake_and_join(context, ob, target, close_gaps=self.close_gaps, round_seat=round_seat)
            if outcome.status != 'FINISHED':
                self.report({outcome.level}, outcome.message)
            else:
                # Say what the join left in the level, counted where it joined (so a big level costs no more).
                # The join stays: Ctrl+Z takes it back, and Check Before Baking shows the same before joining.
                after = bmesh.new()
                try:
                    after.from_mesh(target.data)
                    was, now, _how = mesh_workshop.level_change(context, target, before, after, E.GEOMETRY_CHECKS)
                    added = [key for key in E.GEOMETRY_CHECKS if now[key] > was[key]]
                finally:
                    after.free()
                elapsed = time.perf_counter() - started
                timing = (f' · {len(before.faces):,} target faces · {elapsed:.2f} s'
                          if outcome.level == 'INFO' and not added else '')
                self.report({outcome.level}, outcome.message + plain_note + timing)
                if added:
                    self.report({'WARNING'}, f"The join left {E.fault_words(added)} in {target.name}: Check Level "
                                             f"Mesh selects them, and Ctrl+Z takes the join back")
        finally:
            before.free()
        return {outcome.status}


def _past_floor_edge(context, ob, target, tile, z0=None):
    """Whether a standing piece's foot or skirt (its vertices at or below its origin's height, where Find & Create
    stood it on the floor; `z0`, when given, instead) reaches past the floor: a point of it in plan with no face of
    `target` there."""
    graph = context.evaluated_depsgraph_get()
    tree = _target_tree(target, graph)
    M = ob.matrix_world
    z0 = M.translation.z if z0 is None else z0
    tol = 0.05 * tile
    me = ob.evaluated_get(graph).to_mesh()
    try:
        # its corners and its faces' middles: the floor's edge can pass between two corners that both have floor
        feet = [M @ v.co for v in me.vertices] + [M @ f.center for f in me.polygons]
    finally:
        ob.evaluated_get(graph).to_mesh_clear()
    feet = [p for p in feet if p.z <= z0 + tol]
    down = Vector((0.0, 0.0, -1.0))
    return any(tree.ray_cast(Vector((p.x, p.y, z0 + tol)), down, 2 * tol)[0] is None for p in feet)


ROOM_SKIN_PAST_EDGE = ('Its Outer Skin reaches past the edge of the floor. Try Prepare Room Floor on a wider selection. '
                       'Fit the room on faces the floor carries on round, or on a floor that ends at all its walls '
                       'with Outer Skin off.')


def _room_skin_past_floor(context, ob, target):
    """Whether a live room standing in `target` with its Outer Skin (fitted on faces at the floor's edge: Find & Create
    turns the skin on where the floor carries on past a wall) puts the skin's foot past the floor's edge, where the
    join can neither stand it in the floor nor weld it by the walls' foot alone. Only on a level plan: the floor is
    looked for at the plan's height, and on a slope the skin's feet follow the plan's heights, not the floor's further
    out, so the low side's would pass for feet past the edge (False there: Bake and Join's usual hint stands)."""
    if ob.get('ps1_live_asset') != 'live_room' or ob.get(ATTACH) is None or ob.type != 'CURVE' or not ob.data.splines:
        return False
    from . import live_room
    if not live_room.has_skin(ob):
        return False
    tile = float(ob.get('ps1_piece_tile', core().tile_size(context)))
    spline = ob.data.splines[0]
    heights = [(ob.matrix_world @ Vector(p.co[:3])).z
               for p in (spline.bezier_points if spline.type == 'BEZIER' else spline.points)]
    if not heights or max(heights) - min(heights) > 0.02 * tile:
        return False
    return _past_floor_edge(context, ob, target, tile, z0=sum(heights) / len(heights))


def _choose_cut(context, ob, target, close_gaps=True):
    """A round standing piece (ROUND_STANDING): (re-cut round its feet?, whether that join runs into the level), judged
    on copies of each join into a copy of the whole level (live_bake_check, quick, uncropped: a cut-down copy can
    disagree on a floor of long edges, whose far ends it cuts off). The floor is cut along the feet instead when that
    joins with fewer faults; faults through the level weigh before seams. (True, None) when the checks cannot say."""
    from . import live_bake_check

    def faults(round_seat):
        checked = live_bake_check.check(context, ob, target=target, quick=True, crop=False,
                                        round_seat=round_seat, close_gaps=close_gaps)
        if checked.error or checked.refused:
            return None
        added = checked.added
        return (sum(added.get(k, 0) for k in live_bake_check.THROUGH), sum(v for v in added.values() if v > 0))
    recut = faults(True)
    if recut is None:
        return True, None
    if recut == (0, 0):
        return True, False
    plain = faults(False)
    if plain is not None and plain < recut:
        return False, plain[0] > 0
    return True, recut[0] > 0


def _runs_into(context, ob, target, round_seat=True, close_gaps=True):
    """Check the final choice of floor cut and transition strips on a full copy.
    A nearby crop can miss seam faults or report a different amount of lost floor."""
    from . import live_bake_check
    checked = live_bake_check.check(context, ob, target=target, round_seat=round_seat, close_gaps=close_gaps)
    if checked.error or checked.refused:
        return f'Bake and Join left {target.name} unchanged. {checked.message}'
    if checked.advice and ob.get('ps1_live_asset') == 'battlement':
        return f'Bake and Join left {target.name} unchanged. {checked.advice}'
    through = [k for k in live_bake_check.THROUGH if checked.added.get(k)]
    if not through:
        issue = live_bake_check.join_issue(checked)
        if not issue:
            return ''
        hint = {
            'fence': 'Increase Post Spacing or move the guide slightly away from floor seams.',
            'battlement': 'Increase Thickness or shift the guide so the wall foot clears nearby floor vertices.',
            'arch_arcade': 'Reduce Arch Count or widen the bay so the piers meet separate floor edges.',
            'stepped_walk': 'Move the end of the guide to the landing and match Rise to the floor height.',
            'stepping_stones': 'Reduce Coverage or move the first stone clear of the ledge.',
        }.get(ob.get('ps1_live_asset'), 'Align the base with open floor edges or move it clear of nearby seams.')
        if ob.get('ps1_drawn_on_level') and ob.get('ps1_live_asset') in {'fence', 'battlement'}:
            hint = 'Try Fit Join Clearance on a level guide or move the guide clear of seams.'
        if checked.advice == ROOM_SKIN_PAST_EDGE:          # (the check worked it out: live_bake_check.check)
            hint = ROOM_SKIN_PAST_EDGE
        if ob.get(PATCH_TUNNEL):
            hint = 'Move the tunnel mouths to open floor edges. Try Bend 0 or turn Outer Skin off and recheck.'
        elif ob.get(STAND_IN):
            hint = 'Place the entire footprint on a level patch away from floor edges, or convert a separate mesh copy.'
        return f'Bake and Join left {target.name} unchanged. {issue}. {hint} Run Check Before Baking again.'
    if ob.get('ps1_live_asset') == 'revolve_profile':
        # its curve is a profile, not a guide: say why its base could not stand in the floor, where that is so
        from .edit_seat import ROUND_WHY
        why = ROUND_WHY.get(checked.round_why, '')
        offer = ''
        if round_seat and checked.round_seated:
            # the floor re-cut round its base may be what runs into the level: try the cut along its base instead
            plain = live_bake_check.check(context, ob, target=target, quick=True, crop=False,
                                          round_seat=False, close_gaps=close_gaps)
            if not (plain.error or plain.refused) and not any(plain.added.get(k) for k in live_bake_check.THROUGH):
                offer = ('; with Re-cut Floor Round Base off (F9) the floor is cut along its base instead, and it '
                         'joins without running into it')
        return (f'Bake and Join left {target.name} unchanged: {ob.name} would run into it, leaving '
                f'{E.fault_words(through)}' + (f' ({why})' if why else '') + '. Move it clear (G) or change its '
                'profile (Tab: the first point is its base); Join Anyway (F9) joins it as it is' + offer)
    tile = float(ob.get('ps1_piece_tile', core().tile_size(context)))
    if ob.get(STAND_IN):
        # placed on the floor's faces (Find & Create): it has no guide to move
        past = ' (it reaches past the edge of the floor)' if _past_floor_edge(context, ob, target, tile) else ''
        return (f'Bake and Join left {target.name} unchanged: {ob.name} would run into it{past}, leaving '
                f'{E.fault_words(through)}. Move it (G) to stand on level floor all round, clear of walls and edges; '
                f'Join Anyway (F9) joins it as it is')
    if checked.advice == ROOM_SKIN_PAST_EDGE:
        # a room fitted on faces: its plan is their outline, so there is no guide to move or shorten
        return (f'Bake and Join left {target.name} unchanged: {ob.name} would leave {E.fault_words(through)}. '
                f'{ROOM_SKIN_PAST_EDGE} Join Anyway (F9) joins it as it is')
    span = live_bake_check.along_guide(ob, checked.through, tile)
    hint = ''
    if ob.get('ps1_drawn_on_level') and ob.get('ps1_live_asset') in {'fence', 'battlement'}:
        hint = ' or try Fit Join Clearance on a level guide'
    if ob.get(PATCH_TUNNEL):
        # a tunnel between two patches: over a cliff, its Outer Skin bent across the cliff's face below a mouth runs
        # into it (the cliff is already its outside there)
        hint = ' (try Bend 0 or Outer Skin off, then recheck the mouth against the cliff)'
    where = ''
    if span is not None:
        first, last, length = span
        where = (f' about {first:.1f} tiles along its guide (of {length:.1f})' if last - first < 0.5 else
                 f' from {first:.1f} to {last:.1f} tiles along its guide (of {length:.1f})')
    return (f'Bake and Join left {target.name} unchanged: {ob.name} would run into it{where}, leaving '
            f'{E.fault_words(through)}. Move the guide clear there (Tab, G) or shorten it{hint}; Join Anyway (F9) '
            f'joins it as it is')


def draw_join(layout, ob):
    target = attach_target(ob)
    if target is not None:
        from .guide_clearance import supported
        if supported(ob):
            layout.operator('ps1.fit_join_clearance', icon='MODIFIER')
        if ob.get('ps1_live_asset') == 'stair_flight' and ob.get('ps1_drawn_on_level'):
            layout.prop(ob, 'ps1_fit_stair_landing')
            if ob.ps1_fit_stair_landing:
                layout.label(text='The join can fit the lip and back open sides.', icon='INFO')
                layout.label(text='Check Before Baking reports the fit.')
        layout.operator('ps1.live_bake_join', icon='AUTOMERGE_ON', text=f'Bake and Join into {target.name}')
    layout.operator('ps1.live_bake_check', icon='CHECKMARK')


CLASSES = (PS1_OT_stairs_from_edges, PS1_OT_live_from_edges, PS1_OT_live_bake_join)


_register, _unregister = bpy.utils.register_classes_factory(CLASSES)


def register():
    _register()
    bpy.types.Object.ps1_fit_stair_landing = BoolProperty(
        name='Fit Stair Landing', default=True,
        description='Fit a straight drawn stair to a vertical ledge at bake time. Align the top tread, trim buried '
                    'cheeks and add recessed backing under open sides. Check Before Baking tests the same setting')


def unregister():
    del bpy.types.Object.ps1_fit_stair_landing
    _unregister()
