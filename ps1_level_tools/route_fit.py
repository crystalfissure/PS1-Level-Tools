# SPDX-License-Identifier: GPL-3.0-or-later
"""Test modest route corrections on a temporary copy before touching the live guide."""
import math

import bmesh
import bpy
from bpy.props import BoolProperty, FloatProperty

from . import edit_common, live_bake_check as checks, live_node_assets, mesh_workshop, path_group
from .package import core


def generator(ob):
    if ob is None or ob.type != 'CURVE' or ob.get('ps1_river_water'):
        return None
    if live_node_assets.asset_id(ob) in {'cliff_walk', 'stepped_walk', 'stair_flight'}:
        return live_node_assets.modifier(ob)
    return path_group.get_path_modifier(ob)


def _clean(context, ob):
    context.view_layer.update()
    evaluated = ob.evaluated_get(context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    bm = bmesh.new()
    try:
        if not mesh or not mesh.polygons or not all(math.isfinite(x) for v in mesh.vertices for x in v.co):
            return False
        bm.from_mesh(mesh)
        bm.normal_update()
        counts = mesh_workshop.level_audit(context, ob, bm, hidden=True)
        return (not any(counts[k] for k in edit_common.GEOMETRY_CHECKS)
                and not checks.guide_crossings(ob, core().tile_size(context)))
    finally:
        bm.free()
        evaluated.to_mesh_clear()


def _has_water(ob):
    return any(child.get('ps1_river_water') for child in ob.children)


def _points(ob):
    # Make Single User can separate the water's curve data from its channel.
    # Moving only the channel would strand the water along the previous bend.
    if _has_water(ob):
        return None
    if ob.data.users > 1 or ob.data.shape_keys or ob.data.animation_data or len(ob.data.splines) != 1:
        return None
    sp = ob.data.splines[0]
    if sp.type != 'BEZIER' or sp.use_cyclic_u or len(sp.bezier_points) < 3:
        return None
    if any(p.handle_left_type != 'AUTO' or p.handle_right_type != 'AUTO' for p in sp.bezier_points):
        return None
    return [p.co.copy() for p in sp.bezier_points]


def _parameters(ob, mod):
    """Only constant inputs. Preserve river width, since water has a separate generator."""
    api = core()
    path = path_group.get_path_modifier(ob)
    names = ['Segment Length', 'Width'] if path else ['Width (tiles)']
    if path and (ob.get('ps1_curve_kind') == 'RIVER' or _has_water(ob)):
        names.remove('Width')
    values = {}
    for name in names:
        ident = api._iface_identifier(mod.node_group, name)
        item = getattr(api.gn_inputs(mod), ident, None) if ident else None
        if item and isinstance(item.value, float) and math.isfinite(item.value) and item.value > 0:
            if mod.is_input_used(ident) and getattr(item, 'type', 'VALUE') == 'VALUE':
                values[name] = item.value
    return values


def _options(ob, values, points, narrow, ease):
    if 'Segment Length' in values:
        for factor in (1.25, 1.5, .75, 2., .5):
            yield 'Segment Length', values['Segment Length'] * factor, None
    for name in ('Width', 'Width (tiles)'):
        if name in values:
            for amount in sorted({min(narrow, a) for a in (.05, .1, .15, .25, .4, narrow)}):
                if amount > 0:
                    yield name, values[name] * (1 - amount), None
    if points and ease > 0:
        # Smooth in world XY so a rotated or non-uniformly scaled guide
        # retains the height at every point and both end anchors exactly.
        matrix = ob.matrix_world.to_3x3()
        inverse = matrix.inverted()
        world = [matrix @ p for p in points]
        for amount in sorted({min(ease, i / 10) for i in range(1, 10)}):
            for chord in (False, True):
                interior = []
                for i, p in enumerate(world[1:-1], 1):
                    target = (world[0].lerp(world[-1], i / (len(world) - 1)) if chord
                              else world[i - 1].lerp(world[i + 1], .5))
                    target.z = p.z
                    interior.append(inverse @ p.lerp(target, amount))
                yield 'Guide easing', amount, interior


def _apply(ob, mod, name, value, interior):
    if interior is not None:
        for p, co in zip(ob.data.splines[0].bezier_points[1:-1], interior):
            p.co = co
        ob.data.update_tag()
    else:
        core().gn_set(mod, core()._iface_identifier(mod.node_group, name), value)
    ob.update_tag()


def _find(context, ob, values, points, narrow, ease):
    # Each candidate changes just one thing. No edits to an attached level,
    # no temporary modifier on the real guide, no work on panel redraw.
    from . import atlas_tiles
    waiting = atlas_tiles.copied_scenes()
    if waiting:
        atlas_tiles.sync(waiting[0])
    state = checks._snapshot()
    try:
        scene = checks._scene_like(context.scene)
        copy = checks._copy_object(ob, scene)
        with checks._in_scene(context, scene, copy):
            mod = generator(copy)
            for name, value, interior in _options(ob, values, points, narrow, ease):
                _apply(copy, mod, name, value, interior)
                if _clean(bpy.context, copy):
                    return name, value, interior
                _apply(copy, mod, name, values.get(name), points[1:-1] if interior is not None else None)
    finally:
        checks._restore(state)
    return None


class PS1_OT_fit_route_bends(bpy.types.Operator):
    """Try spacing, then a narrower width, then optional guide easing on a copy.
    Apply only a clean preview. Both ends and point heights stay fixed. Check the join separately before baking"""
    bl_idname = 'ps1.fit_route_bends'
    bl_label = 'Fit Tight Bends'
    bl_options = {'REGISTER', 'UNDO'}

    report_only: BoolProperty(name='Report Only', default=False, options={'SKIP_SAVE'},
                              description='Test a copy and report the first clean adjustment. Leave the guide and '
                                          'its settings as they are. Run again with this off to apply the fit')
    narrow: FloatProperty(name='Max Width Reduction', subtype='FACTOR', min=0., max=.5, default=.25,
                          description='How much narrower the path may become. Zero keeps its width. River width stays fixed')
    ease: FloatProperty(name='Max Guide Easing', subtype='FACTOR', min=0., max=.9, default=0., options={'SKIP_SAVE'},
                        description='Allow interior points to move towards their neighbours or the chord between the ends. '
                                    'Zero keeps every point in place')

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if context.mode != 'OBJECT' or not generator(ob):
            cls.poll_message_set('Select a live path, ledge, river channel, stair flight or walk in Object Mode')
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=405)

    def draw(self, context):
        ob = context.active_object
        layout = self.layout
        values = _parameters(ob, generator(ob))
        if 'Segment Length' in values:
            layout.label(text='Try segment spacing first.')
        if any(key.startswith('Width') for key in values):
            layout.prop(self, 'narrow')
        if _points(ob):
            layout.prop(self, 'ease')
            layout.label(text='Zero keeps the guide points in place.')
        elif _has_water(ob):
            layout.label(text='River water keeps the width and guide fixed.')
        else:
            layout.label(text='Guide points locked for this curve.')
        layout.prop(self, 'report_only')
        layout.label(text='Checks the preview. Check the join before baking.')

    def execute(self, context):
        ob = context.active_object
        mod = generator(ob)
        if not mod or not mod.show_viewport or not ob.is_editable or not ob.data.is_editable or ob.animation_data:
            self.report({'WARNING'}, 'Use a local, unanimated guide with the live preview enabled')
            return {'CANCELLED'}
        try:
            # The channel and water can have independent settings or even
            # different splines. A channel fit cannot repair its companion.
            for child in ob.children:
                if child.get('ps1_river_water') and not _clean(context, child):
                    self.report({'WARNING'}, 'The water surface needs attention. Check the water and open the '
                                             'bend before fitting the channel. The guide is unchanged.')
                    return {'CANCELLED'}
            if _clean(context, ob):
                self.report({'INFO'}, 'The live surface already checks clean. No change needed.')
                return {'CANCELLED'}
            values = _parameters(ob, mod)
            points = _points(ob)
            fit = _find(context, ob, values, points, self.narrow, self.ease)
        except (RuntimeError, ValueError, KeyError) as exc:
            self.report({'WARNING'}, f'The guide was left unchanged. {exc}')
            return {'CANCELLED'}
        if not fit:
            hint = ('Allow some Guide Easing or spread the turn over more points.'
                    if points and not self.ease else 'Open the sharpest turn or split the route into shorter runs.')
            self.report({'WARNING'}, f'No clean fit within these limits. {hint} The guide is unchanged.')
            return {'CANCELLED'}
        name, value, interior = fit
        if self.report_only:
            detail = (f'guide easing of {value:.0%}' if interior is not None else
                      f'{name} from {values[name]:.4g} to {value:.4g}')
            self.report({'INFO'}, f'Clean preview on a copy with {detail}. Guide unchanged. '
                                  'Turn off Report Only to apply. Check the join separately.')
            return {'CANCELLED'}
        success = False
        try:
            _apply(ob, mod, name, value, interior)
            success = _clean(context, ob)
        except (RuntimeError, ValueError, KeyError):
            success = False
        finally:
            if not success:
                _apply(ob, mod, name, values.get(name), points[1:-1] if interior is not None else None)
                context.view_layer.update()
        if not success:
            self.report({'WARNING'}, 'The fitted preview differed in this scene. Original settings restored.')
            return {'CANCELLED'}
        detail = (f'Guide eased by {value:.0%}' if interior is not None
                  else f'{name} changed from {values[name]:.4g} to {value:.4g}')
        self.report({'INFO'}, f'{detail}. Preview checks clean. Check the join separately before baking.')
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((PS1_OT_fit_route_bends,))
