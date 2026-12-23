# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw on the Level: click points on a level mesh in the 3D Viewport, snapped to the tile grid, and Enter starts a
live piece along them on that mesh: a Battlement, a Fence or a Stair Flight. The piece is the same live piece its own
button makes (Tab edits its guide, its drag arrows change it, Start Here shows its controls) and it is attached to the
mesh it was drawn on, so Bake and Join welds it in.

In the viewport:  click  add a point (on the mesh under the mouse; Ctrl: off the grid)
                  Backspace  take the last point back      C  close the loop (Battlement, Fence)
                  B / F / S  Battlement / Fence / Stair Flight
                  Enter or Space  make it                  Esc or right-click  cancel
Middle mouse and the wheel still move the view.

The points are saved on the operator, so Adjust Last Operation (F9) changes the kind, the side and the loop on the
same line.

Bake and Join weld test, a 12 x 12 level with a 2-tile ledge, an L drawn on tile lines: a Battlement
centred on the line and a Fence beside it come out clean in Check Level Mesh, and so does a Stair Flight drawn from
the ground to the ledge top. A Fence centred on a tile line is not: its posts straddle the line, Bake and Join cuts
their sides there into triangles and the rails' ends sit by those diagonals. So a drawn Fence stands beside the line,
its posts' faces flush with it, as Fence from Edges does. The spline Wall and Cliff are not offered: their foot faces
lie on the floor (Bake and Join refuses them) or overlap it.
"""
import json
import traceback

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from mathutils import Vector
from .package import core

KINDS = [
    ('BATTLEMENT', 'Battlement', 'A crenellated castle wall along the line, centred on it'),
    ('FENCE', 'Fence', 'Posts and rails along the line, standing on its left (the posts flush with it); draw a loop '
                       'counter-clockwise to keep the fence inside'),
    ('STAIRS', 'Stair Flight', 'A flight from the first point to the last, climbing between their heights (two points: '
                               'one on the lower ground, one on the higher)'),
]
KEYS = {'B': 'BATTLEMENT', 'F': 'FENCE', 'S': 'STAIRS'}
STYLES = [
    ('WALL', 'Castle Wall', 'A wall 3 tiles high with alternating merlons and gaps. Thickness starts at 1 tile, '
     'or half the short span on rectangular loops up to a tile wide'),
    ('PARAPET', 'Parapet', 'A low wall along a walkway or a ledge top: 1 tile high, half a tile thick'),
]
# (no Palisade: its quarter-tile posts at a drawn corner crowd the corner, and Bake and Join leaves T-junctions in
# the floor there; Battlement from Edges still offers it, and the Fence is the drawn row of posts)
LABEL = {k: label for k, label, _d in KINDS}
SNAPS = [
    ('TILE', 'Tile Corners', 'Every point lands on a tile corner: pieces start and turn on the mesh\'s own vertices'),
    ('HALF', 'Half Tiles', 'Points land on the half-tile grid'),
    ('OFF', 'Off', 'Points land where you click'),
]
NAVIGATE = {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM', 'MOUSEROTATE',
            'MOUSESMARTZOOM', 'NUMPAD_0', 'NUMPAD_1', 'NUMPAD_2', 'NUMPAD_3', 'NUMPAD_4', 'NUMPAD_5', 'NUMPAD_6',
            'NUMPAD_7', 'NUMPAD_8', 'NUMPAD_9', 'NUMPAD_PERIOD', 'NUMPAD_PLUS', 'NUMPAD_MINUS', 'HOME'}


def target_of(context):
    ob = context.edit_object or context.active_object
    return ob if ob is not None and ob.type == 'MESH' else None


def tile_of(context, ob):
    from . import edit_common as E
    return E.tile_of(context, ob)


def snap_xy(p, tile, snap, free=False):
    """p with its X and Y on the grid `snap` names (its height is set from the surface afterwards)."""
    step = {'TILE': tile, 'HALF': tile * 0.5}.get(snap)
    if free or not step:
        return p.copy()
    return Vector((round(p.x / step) * step, round(p.y / step) * step, p.z))


def _cast(target, graph, origin, direction):
    """World hit of a ray on the evaluated target, or None."""
    M = target.matrix_world
    Mi = M.inverted_safe()
    o = Mi @ origin
    d = (Mi.to_3x3() @ direction)
    if d.length < 1e-12:
        return None
    ok, loc, _normal, _index = target.evaluated_get(graph).ray_cast(o, d.normalized())
    return M @ loc if ok else None


def surface_point(target, graph, near, tile, snap, free=False):
    """The point on the target's surface for a click that hit `near`: X and Y snapped, the height of the surface
    straight below half a tile above `near` (so a click on a ledge top stays on it, and one on the ground at the
    foot of a cliff stays on the ground). Falls back to `near` itself where nothing is below."""
    p = snap_xy(near, tile, snap, free)
    # A snapped point often lies on an edge between two faces (the foot of a cliff, a ledge's rim): read the height
    # a hair towards the click, so it is the surface the click was on.
    toward = Vector((near.x - p.x, near.y - p.y, 0.0))
    probe = p + (toward.normalized() * min(toward.length, 1e-3 * tile) if toward.length > 1e-9 else Vector())
    above = Vector((probe.x, probe.y, near.z + 0.5 * tile))
    hit = _cast(target, graph, above, Vector((0.0, 0.0, -1.0)))
    if hit is None:
        return near.copy() if free or snap == 'OFF' else Vector((p.x, p.y, near.z))
    return Vector((p.x, p.y, hit.z))


def clean_points(points, tile):
    """Drop a point that repeats the one before it (a double click)."""
    out = []
    for p in points:
        if not out or (p - out[-1]).length > 1e-4 * tile:
            out.append(p)
    return out


def make_guide(context, target, name, points, closed):
    """A Bezier guide with vector handles through `points` (world), its origin at the first, linked beside the
    target and made active."""
    api = core()
    data = bpy.data.curves.new(name, 'CURVE')
    data.dimensions = '3D'
    spline = data.splines.new('BEZIER')
    spline.bezier_points.add(len(points) - 1)
    spline.use_cyclic_u = closed
    origin = points[0].copy()
    for pt, co in zip(spline.bezier_points, points):
        pt.co = co - origin
        pt.handle_left_type = pt.handle_right_type = 'VECTOR'
    ob = bpy.data.objects.new(name, data)
    for coll in target.users_collection:
        coll.objects.link(ob)
    if not ob.users_collection:
        api._link(context, ob)
    ob.location = origin
    for o in context.selected_objects:
        o.select_set(False)
    api._activate(context, ob)
    return ob


class PS1_OT_draw_on_level(bpy.types.Operator):
    """Click points on the selected level mesh in the 3D Viewport (snapped to the tile grid) and press Enter: a live
Battlement, Fence or Stair Flight starts along them on the mesh. It stays live (Tab, drag arrows); Bake and Join
welds it in. Backspace takes a point back, C closes the loop, B / F / S changes the piece, Esc cancels"""
    bl_idname = 'ps1.draw_on_level'
    bl_label = 'Draw on the Level'
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name='Piece', items=KINDS, default='BATTLEMENT')
    closed: BoolProperty(name='Closed Loop', default=False,
                         description='Join the last point back to the first (Battlement, Fence)')
    style: EnumProperty(name='Battlement', items=STYLES, default='WALL',
                        description='The Battlement\'s sizes (its Start Here controls and arrows change them after)')
    snap: EnumProperty(name='Snap', items=SNAPS, default='TILE',
                       description='Where clicked points land (hold Ctrl while clicking for a point off the grid)')
    points: StringProperty(name='Points', options={'HIDDEN'},
                           description='The drawn points, world coordinates, as JSON')
    target: StringProperty(name='Level Mesh', options={'HIDDEN'},
                           description='The mesh the points were drawn on (the active mesh when empty)')

    @classmethod
    def poll(cls, context):
        # like the Edit Mode builders (edit_common.edit_poll): not on a mesh linked from a library or a library
        # override's (the piece is joined into it), and in Edit Mode only with one mesh in it
        ob = target_of(context)
        if context.mode not in {'OBJECT', 'EDIT_MESH'}:
            cls.poll_message_set('Works in Object Mode or mesh Edit Mode: switch with the mode menu at the top left of '
                                 'the viewport')
            return False
        if ob is None:
            cls.poll_message_set('Select the level mesh to draw on')
            return False
        if ob.data.library is not None or getattr(ob.data, 'override_library', None) is not None:
            cls.poll_message_set('This mesh is linked from another file; make it local (Object > Relations > Make Local) '
                                 'to draw on it')
            return False
        if context.mode == 'OBJECT' or len(context.objects_in_mode) == 1:
            return True
        cls.poll_message_set('Works on one mesh at a time: Tab out, select only the level mesh, then try again')
        return False

    def draw(self, context):
        # Adjust Last Operation: the drawn line stays; the piece, its style and the loop can change
        lay = self.layout
        lay.prop(self, 'kind')
        if self.kind == 'BATTLEMENT':
            lay.prop(self, 'style')
        if self.kind != 'STAIRS':
            lay.prop(self, 'closed')

    # -- build -----------------------------------------------------------------------------------------------

    def execute(self, context):
        from .build_session import BuildSession
        from .live_from_edges import ATTACH
        from . import edit_common as E
        target = bpy.data.objects.get(self.target) if self.target else target_of(context)
        if target is None or target.type != 'MESH':
            self.report({'WARNING'}, 'Select the level mesh to draw on')
            return {'CANCELLED'}
        try:
            tile = tile_of(context, target)
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        try:
            points = [Vector(p) for p in json.loads(self.points or '[]')]
        except (ValueError, TypeError):
            points = []
        points = clean_points(points, tile)
        if len(points) < 2:
            self.report({'WARNING'}, 'Draw at least two points: in the 3D Viewport, click on the mesh, then Enter')
            return {'CANCELLED'}
        closed = self.closed and self.kind != 'STAIRS' and len(points) >= 3
        if self.kind == 'STAIRS':
            points = [points[0], points[-1]]
            if abs(points[1].z - points[0].z) < 0.25 * tile:
                self.report({'WARNING'}, 'A Stair Flight needs a climb: put the first point on the lower ground and '
                                         'the last on the higher (or draw a Battlement or Fence here)')
                return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        name = f'{target.name} {LABEL[self.kind]}'
        fit_note = ''
        try:
            with BuildSession(context) as session:
                ob = make_guide(context, target, name, points, closed)
                if self.kind == 'BATTLEMENT':
                    from . import live_battlement
                    size = live_battlement.STYLES[self.style]
                    thickness = size['thickness']
                    if closed and self.style == 'WALL':
                        from .guide_clearance import lane_width
                        width = lane_width(points, tile)
                        if width and width <= thickness + .00001:
                            thickness = round(width / 2, 6)
                            fit_note = f'Thickness starts at {thickness:g} tiles to keep the lane open. '
                    live_battlement.apply_to_curve(context, ob, tile=tile, **{
                        'Wall Height (tiles)': size['height'], 'Thickness (tiles)': thickness,
                        'Merlon Length (tiles)': size['merlon'], 'Crenel Length (tiles)': size['crenel'],
                        'Merlon Height (tiles)': size['merlon_height'],
                        'Offset (tiles)': 0.0, 'Start Cap': not closed, 'End Cap': not closed})
                    ob['ps1_battlement_style'] = self.style
                elif self.kind == 'FENCE':
                    from . import live_fence
                    mod = live_fence.apply_to_curve(context, ob, tile=tile)
                    post = _socket(mod, 'Post Width (tiles)', 0.25)
                    _set_socket(mod, 'Offset (tiles)', post * 0.5)
                else:
                    from . import live_stairs
                    live_stairs.apply_to_curve(context, ob, tile=tile, **{'Fit Rise to Guide': True,
                                                                          'Cheek Drop (tiles)': 0.0})
                ob[ATTACH] = target
                ob['ps1_piece_tile'] = tile
                ob['ps1_drawn_on_level'] = True
                ob.update_tag(refresh={'DATA'})
                session.commit()
        except (ValueError, RuntimeError, OSError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        length = sum((b - a).length for a, b in zip(points, points[1:] + (points[:1] if closed else []))) / tile
        shape = 'a loop' if closed else f'{len(points)} points'
        self.report({'INFO'}, f'{ob.name}: {shape}, {length:.1f} tiles. {fit_note}Drag its arrows or Tab to edit the guide; '
                              f'Start Here > Bake and Join welds it into {target.name}')
        return {'FINISHED'}

    # -- drawing in the viewport -----------------------------------------------------------------------------

    def invoke(self, context, event):
        target = target_of(context)
        area = getattr(context, 'area', None)
        if target is None:
            self.report({'WARNING'}, 'Select the level mesh to draw on')
            return {'CANCELLED'}
        if area is None or area.type != 'VIEW_3D':
            area = next((a for w in context.window_manager.windows for a in w.screen.areas
                         if a.type == 'VIEW_3D'), None) if context.window_manager else None
        region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
        if bpy.app.background or region is None or context.window is None:
            # A script, or no 3D Viewport: build from the points given, if any
            return self.execute(context)
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        self.target = target.name
        try:
            self._tile = tile_of(context, target)
        except Exception as exc:      # an invalid stored tile size: say so rather than draw on a wrong grid
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self._area, self._region = area, region
        self._points, self._hover = [], None
        self._draw = bpy.types.SpaceView3D.draw_handler_add(_draw_callback, (self,), 'WINDOW', 'POST_VIEW')
        context.window_manager.modal_handler_add(self)
        self._header(context)
        area.tag_redraw()
        return {'RUNNING_MODAL'}

    def _header(self, context):
        n = len(self._points)
        loop = ' · loop closed' if self.closed and self.kind != 'STAIRS' else ''
        text = (f'Draw on the Level: {LABEL[self.kind]} · {n} point{"s" if n != 1 else ""}{loop}    '
                f'Click: add · Ctrl+click: off the grid · Backspace: undo point · C: loop · B / F / S: piece · '
                f'Enter: make it · Esc: cancel')
        try:
            self._area.header_text_set(text)
        except (ReferenceError, AttributeError):
            pass

    def _mouse_point(self, context, event):
        """The snapped surface point under the mouse, or None outside the viewport or off the mesh."""
        from bpy_extras.view3d_utils import region_2d_to_origin_3d, region_2d_to_vector_3d
        region = self._region
        x, y = event.mouse_x - region.x, event.mouse_y - region.y
        if not (0 <= x < region.width and 0 <= y < region.height):
            return None
        rv3d = self._area.spaces.active.region_3d
        target = bpy.data.objects.get(self.target)
        if target is None:
            return None
        graph = context.evaluated_depsgraph_get()
        origin = region_2d_to_origin_3d(region, rv3d, (x, y))
        direction = region_2d_to_vector_3d(region, rv3d, (x, y))
        hit = _cast(target, graph, origin, direction)
        if hit is None:
            return None
        return surface_point(target, graph, hit, self._tile, self.snap, free=event.ctrl)

    def modal(self, context, event):
        try:
            return self._modal(context, event)
        except Exception:
            self._end(context, {'CANCELLED'})     # an error leaves no drawing and no header text behind
            raise

    def cancel(self, context):
        # Blender ends the modal without an event (a file loaded, the window closed)
        self._end(context, {'CANCELLED'})

    def _modal(self, context, event):
        try:
            self._area.tag_redraw()
        except ReferenceError:
            return self._end(context, {'CANCELLED'})
        if event.type in NAVIGATE or event.type.startswith('NDOF') or event.type.startswith('TIMER'):
            return {'PASS_THROUGH'}
        if event.type == 'MOUSEMOVE':
            self._hover = self._mouse_point(context, event)
            return {'RUNNING_MODAL'}
        if event.value != 'PRESS':
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE':
            p = self._mouse_point(context, event)
            if p is None:
                return {'RUNNING_MODAL'}
            if not self._points or (p - self._points[-1]).length > 1e-4 * self._tile:
                self._points.append(p)
            if self.kind == 'STAIRS' and len(self._points) == 2:
                return self._make(context)          # a flight has two ends: the second click makes it
        elif event.type in {'BACK_SPACE', 'DEL'} or (event.type == 'Z' and event.ctrl):
            if self._points:
                self._points.pop()
        elif event.type == 'C':
            self.closed = not self.closed
        elif event.type in KEYS:
            self.kind = KEYS[event.type]
        elif event.type in {'RET', 'NUMPAD_ENTER', 'SPACE'}:
            return self._make(context)
        elif event.type in {'ESC', 'RIGHTMOUSE'}:
            return self._end(context, {'CANCELLED'})
        self._header(context)
        return {'RUNNING_MODAL'}

    def _make(self, context):
        if len(self._points) < 2:
            self.report({'WARNING'}, 'Click at least two points on the mesh first')
            self._header(context)
            return {'RUNNING_MODAL'}
        self.points = json.dumps([[round(c, 6) for c in p] for p in self._points])
        result = self.execute(context)
        if 'FINISHED' not in result:
            self._header(context)
            return {'RUNNING_MODAL'}        # say why and keep drawing (a flight with no climb: move a point)
        return self._end(context, result)

    def _end(self, context, result):
        if getattr(self, '_draw', None) is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._draw, 'WINDOW')
            self._draw = None
        try:
            self._area.header_text_set(None)
            self._area.tag_redraw()
        except (ReferenceError, AttributeError):
            pass
        return result


def _socket(mod, name, default):
    api = core()
    try:
        return float(api.gn_get(mod, api._iface_identifier(mod.node_group, name), default))
    except (TypeError, ValueError):
        return default


def _set_socket(mod, name, value):
    api = core()
    api.gn_set(mod, api._iface_identifier(mod.node_group, name), value)


_SHADERS = {}


def _shader(name):
    import gpu
    if name not in _SHADERS:
        _SHADERS[name] = gpu.shader.from_builtin(name)
    return _SHADERS[name]


LINE_COLOUR = (1.0, 0.55, 0.1, 0.95)       # the line drawn so far
POINT_COLOUR = (1.0, 0.85, 0.2, 1.0)       # its points
HOVER_COLOUR = (0.2, 0.75, 1.0, 1.0)       # the point the next click adds


def _draw(op, viewport):
    """Draw the line drawn so far, its points, and the point the next click adds, in the current view.
    `viewport`: the region's (width, height) in pixels, which the line's width needs (no line without it)."""
    import gpu
    from gpu_extras.batch import batch_for_shader
    points = list(getattr(op, '_points', []))
    hover = getattr(op, '_hover', None)
    line = points + ([hover] if hover is not None else [])
    if op.closed and op.kind != 'STAIRS' and len(points) >= 2:
        line = line + [points[0]]
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')
    try:
        if len(line) >= 2 and viewport is not None:
            shader = _shader('POLYLINE_UNIFORM_COLOR')
            batch = batch_for_shader(shader, 'LINE_STRIP', {'pos': [tuple(p) for p in line]})
            shader.bind()
            shader.uniform_float('viewportSize', viewport)
            shader.uniform_float('lineWidth', 3.0)
            shader.uniform_float('color', LINE_COLOUR)
            batch.draw(shader)
        if points or hover is not None:
            shader = _shader('POINT_UNIFORM_COLOR')
            gpu.state.point_size_set(9.0)
            if points:
                batch = batch_for_shader(shader, 'POINTS', {'pos': [tuple(p) for p in points]})
                shader.bind()
                shader.uniform_float('color', POINT_COLOUR)
                batch.draw(shader)
            if hover is not None:
                batch = batch_for_shader(shader, 'POINTS', {'pos': [tuple(hover)]})
                shader.bind()
                shader.uniform_float('color', HOVER_COLOUR)
                batch.draw(shader)
    finally:
        gpu.state.point_size_set(1.0)
        gpu.state.depth_test_set('NONE')
        gpu.state.blend_set('NONE')


def _draw_callback(op):
    """The 3D view's draw handler. Drawing must never break the viewport (the header still says what to do), so a
    failure is printed once to the console; tests/test_viewport_drawing.py draws with _draw on a real GPU context."""
    try:
        region = bpy.context.region
        _draw(op, (region.width, region.height) if region is not None else None)
    except Exception:
        if not getattr(_draw_callback, 'told', False):      # once, not on every redraw
            _draw_callback.told = True
            traceback.print_exc()


CLASSES = (PS1_OT_draw_on_level,)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
