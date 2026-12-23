# SPDX-License-Identifier: GPL-3.0-or-later
"""Spiral Walkway: a ledge path winding up round a tower, a pillar, any mesh or the 3D cursor.

The selected object's axis is the middle of its bounding box seen from above and its radius the widest it is over
the height the walkway climbs (or Radius). A helix guide curve is drawn round it (Turns, Rise per Turn in whole level
steps, Start Height, Start Angle, Direction, Gap from the wall) and made a Ledge with Make from Curve, exactly as the
sidebar does, so the curve stays the thing to edit: move a point and the walkway follows. A Ledge has a wall below
both its edges; the walkway closes it underneath (Underside), as its upper turns are always seen from below, and can
raise a low rail along its outer edge (Outer Rail): either way its cross-section is a Custom Profile on the path.

Turns closer than the walkway is thick (plus a tile of headroom) are refused, as the turn above would stand in the
one below; a walkway steeper than Spyro can walk on its inner edge is made with a warning.
"""
import json
import math

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector

from .package import core

HEADROOM = 1.0          # tiles: the least clear height between a turn's underside (or rail) and the floor below it
POINT_ARC = 2.0         # tiles: about this much of the centre line between guide points (at least 8 a turn)
LEAST_INNER = 0.25      # tiles: the walkway's inner edge stays at least this far from the axis
LEAST_ROW = 0.1        # tiles: rows along the inner edge no shorter (finer ones come within the T-junction distance)
CURSOR_RADIUS = 2.0     # tiles: the radius round the 3D cursor when Radius is 0
WALKABLE = 32.8         # degrees: the steepest slope Spyro walks up (spyro_motion.WALKABLE)


def _tiles(x, form='g'):
    """'1 tile', '2.5 tiles'."""
    text = format(x, form)
    return text + (' tile' if text == '1' else ' tiles')


def _edges_world(context, ob):
    """The evaluated object's edges in world space: [(a, b)]; its vertices alone when it has no edges."""
    graph = context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(graph)
    me = ev.to_mesh()
    try:
        M = ob.matrix_world
        verts = [M @ v.co for v in me.vertices]
        edges = [(verts[e.vertices[0]], verts[e.vertices[1]]) for e in me.edges]
        return edges or [(v, v) for v in verts]
    finally:
        ev.to_mesh_clear()


def measure(context, ob, lo=None, hi=None):
    """(axis x, y, base z, radius) of a mesh object in world space: the middle of its bounding box seen from above,
    its lowest point, and the widest it is from that axis between heights lo and hi (in scene units, relative to its
    base; its widest anywhere when nothing of it is in that band, or when they are None). None when it has no
    geometry."""
    edges = _edges_world(context, ob)
    if not edges:
        return None
    xs = [p.x for e in edges for p in e]
    ys = [p.y for e in edges for p in e]
    cx, cy, base = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), min(p.z for e in edges for p in e)
    radius = band_radius(edges, cx, cy, None if lo is None else base + lo, None if hi is None else base + hi)
    if radius is None:
        radius = band_radius(edges, cx, cy, None, None)
    return cx, cy, base, radius or 0.0


def band_radius(edges, cx, cy, lo, hi):
    """The widest the edges reach from the axis (cx, cy) between heights lo and hi, or None when none is in it. The
    distance from an axis along a straight edge is greatest at an end, so each edge clipped to the band is enough."""
    best = None
    for a, b in edges:
        za, zb = a.z, b.z
        if lo is not None and max(za, zb) < lo or hi is not None and min(za, zb) > hi:
            continue
        ends = []
        for p, q in ((a, b), (b, a)):
            if (lo is not None and p.z < lo) or (hi is not None and p.z > hi):
                limit = lo if lo is not None and p.z < lo else hi
                f = (limit - p.z) / (q.z - p.z) if abs(q.z - p.z) > 1e-12 else 0.0
                p = p.lerp(q, min(max(f, 0.0), 1.0))
            ends.append(p)
        for p in ends:
            d = math.hypot(p.x - cx, p.y - cy)
            best = d if best is None else max(best, d)
    return best


def profile_points(width, thickness, underside, rail, rail_height, rail_width, outer, row):
    """The walkway's cross-section in tiles, (across, up), drawn left to right as a Ledge's is, the floor at 0: a wall
    down each edge, a rail on the `outer` side (+1 right, -1 left) when `rail`, closed underneath when `underside`
    (the closing span, back from the last point to the first, is the underside). Each side is cut into pieces no
    longer than `row`. Returns (points, closed)."""
    from .live_curves_core import _polyline
    w = 0.5 * width
    if rail:
        corners = [(-w, -thickness), (-w, 0.0), (w - rail_width, 0.0), (w - rail_width, rail_height),
                   (w, rail_height), (w, -thickness)]
    else:
        corners = [(-w, -thickness), (-w, 0.0), (w, 0.0), (w, -thickness)]
    if outer < 0:                              # mirrored: the rail on the left, still drawn left to right
        corners = [(-x, z) for x, z in reversed(corners)]
    return _polyline(corners, underside, max_len=row), underside


def helix_points(cx, cy, z0, radius, turns, rise, start_angle, sign, per_turn):
    """The guide's points, `per_turn` a turn (or a few more, so the turns divide evenly), winding `sign` (+1
    anticlockwise seen from above) from start_angle and rising `rise` a turn: ([(point, handle)], span angle), the
    handle being the right handle's offset (the left one is its opposite)."""
    count = max(2, int(round(turns * per_turn)) + 1)
    sweep = 2.0 * math.pi * turns
    step = sweep / (count - 1)
    # the cubic closest to a circular arc of `step`: handles 4/3 tan(step / 4) of the radius long across, climbing a
    # third of the span's rise
    across = 4.0 / 3.0 * math.tan(step / 4.0) * radius
    up = rise * step / (2.0 * math.pi) / 3.0
    out = []
    for k in range(count):
        f = k / (count - 1)
        a = start_angle + sign * sweep * f
        co = Vector((cx + radius * math.cos(a), cy + radius * math.sin(a), z0 + rise * turns * f))
        out.append((co, Vector((-sign * across * math.sin(a), sign * across * math.cos(a), up))))
    return out, step


def new_helix_curve(name, points):
    """A Bezier guide through the points with Aligned handles along the helix: smooth, and as near a true helix as a
    Bezier comes (automatic handles pull the spans in, by a hundredth of the radius between eight points a turn and
    four hundredths at the ends). Moving a point carries its handles with it."""
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    cu.twist_mode = 'Z_UP'
    cu.resolution_u = 12
    sp = cu.splines.new('BEZIER')
    sp.bezier_points.add(len(points) - 1)
    for bp, (co, handle) in zip(sp.bezier_points, points):
        bp.co = co
        bp.handle_left_type = bp.handle_right_type = 'ALIGNED'
        bp.handle_left = co - handle
        bp.handle_right = co + handle
    return cu


def centre_radius(inner, width, segment):
    """The radius of the guide (tiles) for a walkway `width` wide whose inner edge comes no nearer the axis than
    `inner`: the edge runs straight from row to row, a chord cutting inside the circle through the rows, so the rows
    stand out far enough for the middle of each chord to reach `inner` (a wall's corners stay clear of the walkway,
    and Join Into Ground can join it as a part of its own)."""
    edge = inner
    for _k in range(4):
        half = 0.5 * segment / (edge + 0.5 * width)      # half the angle between rows, the rows spaced on the guide
        edge = inner / math.cos(min(half, 1.0))
    return edge + 0.5 * width


def walkway_note(settings, tile_step):
    """Why these settings cannot make a walkway, or ''. Lengths in tiles; tile_step is the level step in tiles."""
    s = settings
    rise = s['rise_steps'] * tile_step
    height = s['thickness'] + (s['rail_height'] if s['rail'] else 0.0)
    inner = s['wall_radius'] + s['gap']
    round_once = 2.0 * math.pi * (inner + 0.5 * s['width'])
    if s['turns'] * round_once + s['width'] > round_once:       # its end comes round over its start
        need = height + HEADROOM
        if rise < need - 1e-6:
            steps = math.ceil(need / tile_step - 1e-6)
            return (f"the turns are {_tiles(rise)} apart, but the walkway is {_tiles(height)} deep "
                    f"(Thickness{' and Outer Rail' if s['rail'] else ''}) and needs a tile of headroom over the floor "
                    f"below: raise Rise per Turn to {steps} level steps, or make it thinner")
    if inner < LEAST_INNER - 1e-6:
        return (f"the walkway's inner edge would be {inner:.2g} tiles from the axis: raise Radius or Gap from Wall "
                f"so it is at least {LEAST_INNER:g} tiles out")
    row = s['segment'] * inner / (inner + 0.5 * s['width'])
    if row < LEAST_ROW - 1e-9:
        return (f"the walkway is too wide for so tight a turn: the rows along its inner edge would be {row:.2g} tiles "
                f"long (at least {LEAST_ROW:g}); raise Radius, Gap from Wall or Segment Length, or narrow it")
    if s['rail'] and s['rail_width'] >= s['width'] - 0.25:
        return "the Outer Rail is as wide as the walkway: make it narrower than the Width less a quarter tile"
    return ''


class PS1_OT_spiral_walkway(bpy.types.Operator):
    """A ledge path winding up round the selected tower, pillar or other mesh (or round the 3D cursor): the wall on
its inner side, an optional low rail on its outer side. It is made on a helix guide curve, which stays live: move a
point and the walkway follows"""
    bl_idname = 'ps1.spiral_walkway'
    bl_label = 'Spiral Walkway'
    bl_options = {'REGISTER', 'UNDO'}

    use_selected: BoolProperty(name='Round the Selected Object', default=True,
                               description='Wind round the selected mesh (a tower, pillar or Live Tower), its axis and '
                                           'radius measured. Off, or nothing selected: round the 3D cursor')
    add_tower: BoolProperty(name='Add a Live Tower', default=False,
                            description='Winding round the 3D cursor, stand a Live Tower there first (Radius wide, '
                                        'a tile taller than the walkway climbs) and wind round that')
    radius: FloatProperty(name='Radius (tiles)', default=0.0, min=0.0, max=200.0, step=25,
                          description='The wall\'s radius: the walkway\'s inner edge stands this far from the axis '
                                      '(plus Gap from Wall). 0: measured from the selected object, the widest it is '
                                      f'over the height the walkway climbs ({CURSOR_RADIUS:g} tiles round the cursor)')
    gap: FloatProperty(name='Gap from Wall (tiles)', default=0.0, min=0.0, max=50.0, step=25,
                       description='Space between the wall and the walkway\'s inner edge. At 0 the inner edge just '
                                   'clears the wall\'s widest points (a faceted wall\'s corners)')
    turns: FloatProperty(name='Turns', default=1.0, min=0.25, max=20.0, step=25,
                         description='How many times the walkway goes round')
    rise_steps: IntProperty(name='Rise per Turn (level steps)', default=6, min=1, max=400,
                            description="How far the walkway climbs in one turn, in the game's level steps (Level "
                                        "Planner › Game; Spyro 1: 0.5 tiles). Turns that pass over each other must be "
                                        "the walkway's depth and a tile of headroom apart")
    start_steps: IntProperty(name='Start Height (level steps)', default=0, min=-400, max=400,
                             description='Where the walkway starts, in level steps above the foot of the object '
                                         '(or the cursor)')
    start_angle: FloatProperty(name='Start Angle', subtype='ANGLE', default=0.0, min=-2 * math.pi, max=2 * math.pi,
                               description='Where round the axis the walkway starts: 0 on +X, 90 degrees on +Y')
    direction: EnumProperty(name='Direction', items=(
        ('ANTICLOCKWISE', 'Anticlockwise', 'Climbs anticlockwise, seen from above'),
        ('CLOCKWISE', 'Clockwise', 'Climbs clockwise, seen from above')), default='ANTICLOCKWISE')
    width: FloatProperty(name='Width (tiles)', default=2.0, min=0.5, max=16.0, step=25,
                         description='How wide the walkway is, wall to outer edge')
    thickness: FloatProperty(name='Thickness (tiles)', default=1.0, min=0.25, max=8.0, step=25,
                             description='How deep the walkway is under its floor (the Ledge\'s Height)')
    segment: FloatProperty(name='Segment Length (tiles)', default=1.0, min=0.25, max=8.0, step=25,
                           description='Rows along the walkway about this long, and its cross-section cut as finely')
    underside: BoolProperty(name='Underside', default=True,
                            description='Close the walkway underneath, so its upper turns are solid seen from below. '
                                        'Off: a plain Ledge, open underneath, whose Width and Height stay sliders on '
                                        'its path; Check Level Mesh may then call a floor under a wide upper turn '
                                        'hidden, as it sees only that turn\'s open underside')
    rail: BoolProperty(name='Outer Rail', default=False,
                       description='A low wall along the outer edge of the walkway')
    rail_height: FloatProperty(name='Rail Height (tiles)', default=0.5, min=0.125, max=4.0, step=25,
                               description="Outer Rail: how far the rail stands above the walkway's floor. Turns that "
                                           'pass over each other need room for it too')
    rail_width: FloatProperty(name='Rail Width (tiles)', default=0.25, min=0.125, max=2.0, step=5,
                              description='Outer Rail: how thick the rail is, across the walkway; it must be narrower '
                                          'than the Width less a quarter tile')

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
            return False
        return True

    def draw(self, context):
        lay = self.layout
        lay.use_property_split = True
        lay.prop(self, 'use_selected')
        lay.prop(self, 'add_tower')
        for name in ('radius', 'gap', 'turns', 'rise_steps', 'start_steps', 'start_angle', 'direction', 'width',
                     'thickness', 'segment', 'underside', 'rail'):
            lay.prop(self, name)
        if self.rail:
            lay.prop(self, 'rail_height')
            lay.prop(self, 'rail_width')

    def _target(self, context):
        """The mesh to wind round, None for the cursor, or a str saying why the selection cannot be used."""
        if not self.use_selected:
            return None
        ob = context.active_object
        if ob is not None and not ob.select_get():
            ob = None
        chosen = ob if ob is not None else next(iter(context.selected_objects), None)
        if chosen is None:
            return None
        if chosen.type != 'MESH':
            return (f"{chosen.name} is not a mesh: select a tower, pillar or other mesh (a Live Tower is one) to "
                    "wind round, or nothing to wind round the 3D cursor")
        return chosen

    def execute(self, context):
        from . import contract, path_group
        from .build_session import BuildSession
        from .edit_common import game_profile
        from .live_curves_ops import _profile_object
        from .live_from_edges import ATTACH
        api = core()
        api._to_object_mode(context)
        t = api.tile_size(context)
        step = game_profile(context)[2]
        target = self._target(context)
        if isinstance(target, str):
            self.report({'ERROR'}, target)
            return {'CANCELLED'}
        rise = self.rise_steps * step
        start = self.start_steps * step
        deep = self.thickness + (self.rail_height if self.rail else 0.0)
        top = rise * self.turns + (self.rail_height if self.rail else 0.0)
        with BuildSession(context) as session:
            if target is None and self.add_tower:
                from . import live_props
                c = context.scene.cursor.location.copy()
                target = live_props.add_prop(context, 'live_tower', {
                    'Radius': self.radius or CURSOR_RADIUS, 'Height': max(start + top + HEADROOM, 1.0)})
                target.location = c
                context.view_layer.update()
            if target is not None:
                # the widest the object is over the height the walkway climbs, its walls below and rail above included
                found = measure(context, target, (start - self.thickness) * t, (start + top) * t)
                if found is None:
                    self.report({'ERROR'}, f"{target.name} has no geometry to wind round")
                    return {'CANCELLED'}
                cx, cy, base, measured = found
                z0 = base + start * t
                wall = self.radius or measured / t
                where = target.name
            else:
                c = context.scene.cursor.location
                cx, cy, z0 = c.x, c.y, c.z + start * t
                wall = self.radius or CURSOR_RADIUS
                where = 'the 3D cursor'
            settings = dict(wall_radius=wall, gap=self.gap, turns=self.turns, rise_steps=self.rise_steps,
                            width=self.width, thickness=self.thickness, underside=self.underside, rail=self.rail,
                            rail_height=self.rail_height, rail_width=self.rail_width, segment=self.segment)
            why = walkway_note(settings, step)
            if why:
                self.report({'ERROR'}, f"No walkway: {why}")
                return {'CANCELLED'}
            centre = centre_radius(wall + self.gap, self.width, self.segment)
            sign = 1 if self.direction == 'ANTICLOCKWISE' else -1
            per_turn = max(8, 4 * math.ceil(2.0 * math.pi * centre / POINT_ARC / 4.0))
            points, _span = helix_points(0.0, 0.0, 0.0, centre * t, self.turns, rise * t, self.start_angle, sign,
                                         per_turn)
            name = f"{target.name} Walkway" if target is not None else 'Spiral Walkway'
            ob = bpy.data.objects.new(name, new_helix_curve(name, points))
            ob.location = (cx, cy, z0)
            colls = target.users_collection if target is not None else ()
            if colls:
                colls[0].objects.link(ob)
            else:
                api._link(context, ob)
            api._activate(context, ob)
            result = bpy.ops.ps1.curve_make(kind='LEDGE', width=self.width, height=self.thickness)
            if result != {'FINISHED'}:
                self.report({'ERROR'}, 'Make from Curve could not make the walkway a Ledge (the Info editor says why)')
                return {'CANCELLED'}
            mod = path_group.get_path_modifier(ob)
            path_group.set_path_input(mod, 'Segment Length', self.segment * t)
            if self.underside or self.rail:
                pts, closed = profile_points(self.width, self.thickness, self.underside, self.rail, self.rail_height,
                                             self.rail_width, sign, self.segment)
                key = (f"Walkway {self.width:g}x{self.thickness:g}" + (" rail" if self.rail else "")
                       + (" closed" if closed else "") + (" L" if sign < 0 else ""))
                path_group.set_path_input(mod, 'Profile', 'Custom')
                path_group.set_path_input(mod, 'Custom Profile', _profile_object(context, key, pts, closed, t))
            if target is not None and not target.get('ps1_live_asset') and \
                    not any(m.type == 'NODES' for m in target.modifiers):
                ob[ATTACH] = target            # Bake and Join puts it in the tower's mesh (a part of its own)
            ob['ps1_spiral_walkway'] = json.dumps(dict(settings, round=where, radius_measured=not self.radius,
                                                       start_steps=self.start_steps, direction=self.direction,
                                                       start_angle=round(math.degrees(self.start_angle), 3)))
            ob.update_tag()
            contract.reveal([ob])
            api._activate(context, ob)
            session.commit()
        wide = path_group.path_overlap_note(ob)
        slope = math.degrees(math.atan2(rise, 2.0 * math.pi * max(wall + self.gap, LEAST_INNER)))
        note = (f"{ob.name}: a walkway {self.turns:g} turn{'s' if self.turns != 1 else ''} round {where} "
                f"({'radius' if self.radius or target is None else 'measured radius'} {_tiles(wall, '.3g')}), "
                f"climbing {_tiles(rise)} a turn, {_tiles(deep)} deep. Edit its guide curve (Tab) and the walkway "
                "follows")
        if wide:
            self.report({'WARNING'}, f"{note}; {wide}")
        elif slope > WALKABLE:
            self.report({'WARNING'}, f"{note}; its inner edge climbs at {slope:.0f} degrees, steeper than Spyro walks "
                                     f"({WALKABLE:g}): lower Rise per Turn, or raise Radius or Gap from Wall")
        else:
            self.report({'INFO'}, note)
        return {'FINISHED'}


def register():
    bpy.utils.register_class(PS1_OT_spiral_walkway)


def unregister():
    bpy.utils.unregister_class(PS1_OT_spiral_walkway)
