# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservative fits for narrow drawn yards and ledge pieces with a floor below."""
import bpy
from mathutils import Vector

from . import live_node_assets as assets
from .package import core


DEPTH = {'cliff_walk': 'Rock Depth (tiles)', 'stepping_stones': 'Depth (tiles)'}
THICKNESS = 'Thickness (tiles)'
OFFSET = 'Offset (tiles)'


def lane_width(points, tile):
    """Only a flat rectangular loop has a simple, unambiguous inside width."""
    if len(points) != 4 or max(p.z for p in points) - min(p.z for p in points) > .001 * tile:
        return None
    sides = [(b - a).xy for a, b in zip(points, points[1:] + points[:1])]
    # World positions round to float32. Keep a quarter-tile lane
    # eligible even if one subtracted edge is a fraction shorter.
    width = round(min(s.length for s in sides) / tile, 6)
    if width < .25:
        return None
    if any(abs(a.normalized().dot(b.normalized())) > .001 for a, b in zip(sides, sides[1:] + sides[:1])):
        return None
    return width


def _lane(ob, tile):
    from .live_from_edges import _get
    if not ob.get('ps1_drawn_on_level') or len(ob.data.splines) != 1:
        return None
    sp = ob.data.splines[0]
    mod = assets.modifier(ob)
    if not sp.use_cyclic_u or not mod or _get(mod, 'Offset (tiles)', 0.) or _get(mod, 'Corner Towers', False):
        return None
    if sp.type != 'BEZIER' or any(p.handle_left_type != 'VECTOR' or p.handle_right_type != 'VECTOR'
                                 for p in sp.bezier_points):
        return None
    # Thickness is built in object space, so a scaled guide's world width is not comparable (as in depth_below).
    if any(abs(s - 1.) > .0001 for s in ob.matrix_world.to_scale()):
        return None
    return lane_width([ob.matrix_world @ p.co for p in sp.bezier_points], tile)


def lane_hint(ob, tile):
    from .live_from_edges import _get
    width = _lane(ob, tile)
    if width and _get(assets.modifier(ob), THICKNESS, 0.) >= width - .00001:
        return (f'Lane width in tiles is {width:.4g}. Reduce Thickness to {width/2:.4g} '
                'or widen the loop. Fit Join Clearance tests the change.')
    return ''


def depth_below(ob, mesh, target, graph, tile, against=None):
    """Compare horizontal bottom faces with the level. Never infer a drop from a guide endpoint alone."""
    from .live_from_edges import _get, _target_tree
    mod = assets.modifier(ob)
    name = DEPTH.get(ob.get('ps1_live_asset'))
    if not name or not mod or len(ob.modifiers) != 1 or not mod.show_viewport:
        return None
    depth = _get(mod, name, 0.)
    if not depth or ob.type != 'CURVE' or any(abs(s - 1.) > .0001 for s in ob.matrix_world.to_scale()):
        return None
    M = ob.matrix_world
    verts = [M @ v.co for v in mesh.vertices]
    if not verts:
        return None
    low = min(v.z for v in verts)
    eps = .001 * tile
    # A sloped or bent guide may have several different landing heights.
    guides = [p for sp in ob.data.splines for p in sp.bezier_points if p.radius > 0]
    if not guides or any(abs((M @ p.co).z - low - depth * tile) > eps for p in guides):
        return None
    tree = _target_tree(target, graph, against)
    down = Vector((0, 0, -1))
    measured = []
    for face in mesh.polygons:
        points = [verts[i] for i in face.vertices]
        if any(p.z > low + eps for p in points):
            continue
        centre = M @ face.center
        for p in [centre] + [v.lerp(centre, .02) for v in points]:
            origin = p - down * (depth - .01) * tile
            hit, normal, _, _ = tree.ray_cast(origin, down, (depth + .05) * tile)
            if hit is None or normal.z < .999:
                return None
            measured.append(depth + (low - hit.z) / tile)
    if not measured or max(measured) - min(measured) > .001:
        return None
    return min(measured)


def depth_hint(ob, drop):
    if drop is None:
        return ''
    if ob.get('ps1_live_asset') == 'cliff_walk':
        action = 'Turn off Underside at floor height or reduce Rock Depth.'
    else:
        action = 'Reduce Depth to leave air below the stones.'
    return f'Floor depth in tiles is {drop:.4g}. {action} Try Fit Join Clearance.'


def supported(ob):
    if ob is None or ob.type != 'CURVE' or not ob.get('ps1_attach_to'):
        return False
    kind = ob.get('ps1_live_asset')
    return kind in DEPTH or (kind in {'battlement', 'fence'} and ob.get('ps1_drawn_on_level')
                             and len(ob.data.splines) == 1)


def _change(context, ob, target, mod):
    from .live_from_edges import _get
    tile = ob.get('ps1_piece_tile', core().tile_size(context))
    kind = ob.get('ps1_live_asset')
    if kind == 'battlement':
        width = _lane(ob, tile)
        if width and _get(mod, THICKNESS) >= width - .00001:
            return THICKNESS, round(width / 2, 6), f'Lane width in tiles is {width:.4g}.'
        return None
    if kind not in DEPTH:
        return None
    graph = context.evaluated_depsgraph_get()
    evaluated = ob.evaluated_get(graph)
    try:
        drop = depth_below(ob, evaluated.to_mesh(), target, graph, tile)
    finally:
        evaluated.to_mesh_clear()
    if drop is None or drop < .25:
        return None
    name = DEPTH[kind]
    old = _get(mod, name)
    if old < drop - .001:
        return None
    note = f'Floor depth in tiles is {drop:.4g}.'
    if kind == 'cliff_walk' and abs(old - drop) < .001 and _get(mod, 'Underside'):
        return 'Underside', False, note
    return name, round(drop - .125, 6), note


def _clean(context, ob, target):
    from . import live_bake_check as checks
    return checks.check(context, ob, alone=True).clean and checks.check(context, ob, target=target, crop=False).clean


def _foot_plane(context, ob):
    if not supported(ob) or ob.get('ps1_live_asset') not in {'fence', 'battlement'}:
        return None
    sp = ob.data.splines[0]
    if sp.type != 'BEZIER' or len(sp.bezier_points) < 2 or ob.constraints:
        return None
    if any(abs(v - 1.) > .0001 for v in ob.matrix_world.to_scale()):
        return None
    tile = float(ob.get('ps1_piece_tile', core().tile_size(context)))
    z = [(ob.matrix_world @ p.co).z for p in sp.bezier_points]
    low = min(z)
    if max(z) - low > .001 * tile or any(abs((ob.matrix_world @ h).z - low) > .001 * tile
                                         for pt in sp.bezier_points for h in (pt.handle_left, pt.handle_right)):
        return None
    return low, .02 * tile


def _safe_offset(context, ob, target, plane):
    from . import live_bake_check as checks
    if plane is None or not checks.check(context, ob, alone=True).clean:
        return False
    # Crop only as a cheap rejection. The accepted proposal must also
    # pass the full target audit with no new open edges at the foot.
    if len(target.data.polygons) > 4096 and not checks.check(context, ob, target=target, quick=True).clean:
        return False
    report = checks.check(context, ob, target=target, crop=False, contact_z=plane)
    return (report.clean and not report.floor_lost and
            all(report.after[k] <= report.before[k] for k in ('foot_boundary', 'loose', 'straight_corners')))


def _offset_change(context, ob, target, mod, offered=None):
    from .live_from_edges import _get, _set
    from . import live_bake_check as checks
    plane = _foot_plane(context, ob)
    if plane is None:
        raise ValueError('Select one level fence or wall drawn on the floor. Check slopes and bends manually.')
    current = checks.check(context, ob, target=target)
    if current.clean:
        raise ValueError('The join already checks clean. The guide is unchanged.')
    if current.crossings or current.refused or current.error or not checks.check(context, ob, alone=True).clean:
        raise ValueError('Check the guide and piece first. Offset cannot fix a crossing or an invalid source.')
    old = _get(mod, OFFSET)
    if old is None:
        raise ValueError('This guide has no editable Offset. Keep the original piece.')
    copy = ob.copy()
    try:
        setting = assets.modifier(copy)
        if offered is not None:
            # On confirmation recheck the one setting shown, without
            # repeating the whole search. A stale dialog never chooses a
            # different size or side on behalf of the user.
            previous_target, key, previous, value, _ = offered
            if previous_target == target and _get(mod, key) == previous:
                _set(setting, key, value)
                if _safe_offset(context, copy, target, plane):
                    return offered
            raise ValueError('The proposed fit changed. Run Fit Join Clearance again.')
        # Try small steps first. If the join still lands just beside a
        # seam, check a second series staggered by a quarter of a step.
        for phase in (0., .25):
            for step in range(1, 9):
                delta = (step - phase) / 64
                for value in (old + delta, old - delta):
                    if not -20 <= value <= 20:
                        continue
                    _set(setting, OFFSET, value)
                    if _safe_offset(context, copy, target, plane):
                        return target, OFFSET, old, value, f'Shift sideways by {delta:.5g} tile. Guide stays put.'
        # A tight wall can require a width change instead. Test this
        # separately so the proposal always changes exactly one control.
        if ob.get('ps1_live_asset') == 'battlement':
            _set(setting, OFFSET, old)
            width = _get(mod, THICKNESS)
            if width is not None:
                for delta in (1/32, 1/16, 3/32, 1/8):
                    for value in (width - delta, width + delta):
                        if value < .1:
                            continue
                        _set(setting, THICKNESS, value)
                        if _get(setting, THICKNESS) == value and _safe_offset(context, copy, target, plane):
                            return target, THICKNESS, width, value, 'Keep the guide and offset. Adjust wall thickness.'
    finally:
        bpy.data.objects.remove(copy, do_unlink=True)
    raise ValueError('No clean fit found within 1/8 tile. Move the guide clear of seams or adjust its width or spacing.')


def proposal(context, ob, offered=None):
    from .live_from_edges import _get, _set, attach_target
    from . import bake_history
    if ob is None or not supported(ob):
        raise ValueError('Select an attached fence, wall, Cliff Walk or Stepping Stones.')
    mod = assets.modifier(ob)
    target = attach_target(ob)
    if (not mod or not mod.show_viewport or len(ob.modifiers) != 1 or not target or not ob.is_editable
            or ob.animation_data or ob.data.animation_data or ob.data.shape_keys):
        raise ValueError('Select an attached, editable guide with only its live modifier enabled.')
    if bake_history.inspect(ob, target).state in {'ready', 'changed'}:
        raise ValueError('This piece has a previous bake. Inspect its original landing before changing it.')
    change = _change(context, ob, target, mod)
    if not change and ob.get('ps1_live_asset') in {'fence', 'battlement'}:
        return _offset_change(context, ob, target, mod, offered)
    if not change:
        raise ValueError('No simple clearance change found. Check the guide width, the floor and the landing.')
    key, value, note = change
    old = _get(mod, key)
    # Check Before Baking evaluates its own fully linked copies. The proposal
    # needs only a separate modifier and must never appear in the artist’s scene.
    copy = ob.copy()
    try:
        _set(assets.modifier(copy), key, value)
        if not _clean(context, copy, target):
            raise ValueError('The trial still has a seam. Leave the guide editable and adjust the landing.')
    finally:
        bpy.data.objects.remove(copy, do_unlink=True)
    return target, key, old, value, note


class PS1_OT_fit_join_clearance(bpy.types.Operator):
    """Try a small offset for a drawn fence or wall, or a change to wall thickness. Also fits Cliff Walk and Stepping Stones.
    Review the change before applying it. The guide stays editable and the level is untouched"""
    bl_idname = 'ps1.fit_join_clearance'
    bl_label = 'Fit Join Clearance'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT' or not supported(context.active_object):
            cls.poll_message_set('Select a drawn fence or wall, Cliff Walk or Stepping Stones attached to a level')
            return False
        return True

    def _prepare(self, context):
        from .piece_fit import _display
        ob = context.active_object
        self._proposal = (ob, *proposal(context, ob))
        _, _, key, old, value, self._note = self._proposal
        self._detail = f'{key}   {_display(old)} → {_display(value)}'

    def invoke(self, context, event):
        try:
            self._prepare(context)
        except (ValueError, RuntimeError, KeyError, ReferenceError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self, width=405, confirm_text='Apply Fit')

    def draw(self, context):
        self.layout.label(text=self._note)
        self.layout.label(text=self._detail, icon='MODIFIER')
        self.layout.label(text='The trial joined cleanly. Only this setting will change.')

    def execute(self, context):
        from .live_from_edges import _set
        try:
            if not hasattr(self, '_proposal'):
                self._prepare(context)
            elif (self._proposal[0] != context.active_object or
                  self._proposal[1:] != proposal(context, context.active_object, self._proposal[1:])):
                raise ValueError('The proposed fit changed. Run Fit Join Clearance again.')
            ob, target, key, old, value, _ = self._proposal
            contact_fit = key == OFFSET or (key == THICKNESS and not lane_hint(ob, core().tile_size(context)))
            success = False
            try:
                _set(assets.modifier(ob), key, value)
                ob.update_tag()
                context.view_layer.update()
                valid = (_safe_offset(context, ob, target, _foot_plane(context, ob))
                         if contact_fit else _clean(context, ob, target))
                if not valid:
                    raise ValueError('The join changed during the check. Restored the original setting.')
                success = True
            finally:
                if not success:
                    _set(assets.modifier(ob), key, old)
                    ob.update_tag()
                    context.view_layer.update()
        except (ValueError, RuntimeError, KeyError, ReferenceError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, self._detail + '. The guide is ready to check and join.')
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((PS1_OT_fit_join_clearance,))
