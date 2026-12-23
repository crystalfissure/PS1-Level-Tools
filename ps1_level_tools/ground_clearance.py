# SPDX-License-Identifier: GPL-3.0-or-later
"""Locate neighbouring Rings outlines and test a small, explicit guide edit."""
import json

import bpy
from mathutils import Vector

from . import contract, ground_ops as ground, live_bake_check as checks
from .ground import GroundError
from .package import core


def _nearby(curves, sites, tile):
    """Point-to-segment distance in plan, restricted to the reported seams.
    A long straight side can run close to a corner without either endpoint
    being near it. Limit the search to the neighbourhood of a flagged point.
    """
    from mathutils.geometry import intersect_point_line
    from mathutils.kdtree import KDTree
    tree = KDTree(len(sites))
    for i, v in enumerate(sites):
        tree.insert((v.x, v.y, 0), i)
    tree.balance()
    segments, corners = [], []
    for ob in curves:
        if len(ob.data.splines) != 1:
            continue
        sp = ob.data.splines[0]
        if sp.type != 'POLY' or not sp.use_cyclic_u:
            continue
        pts = [(ob.matrix_world @ Vector(p.co[:3])).xy for p in sp.points]
        for i, p in enumerate(pts):
            if tree.find((p.x, p.y, 0))[2] < .25 * tile:
                corners.append((ob, i, p))
            if (p - pts[i-1]).length > .00001 * tile:
                segments.append((ob, pts[i-1], p))
    candidates = []
    for ob, i, p in corners:
        for other, a, b in segments:
            if other == ob:
                continue
            closest, f = intersect_point_line(p, a, b)
            away = p - (a if f <= 0 else b if f >= 1 else closest)
            if .00001 * tile < away.length < .05 * tile:
                candidates.append((away.length, ob, i, other, away.normalized()))
    return sorted(candidates, key=lambda c: (c[0], c[1].name, c[2], c[3].name))


def _clean(context, ob):
    counts, _, _ = checks._audit(context, ob, ob.data, True)
    return bool(ob.data.polygons) and not any(counts[k] for k in checks.KEYS)


def _test(context, sources, recipe, ob, index, position):
    """Use the real builder, snapping and mesh checks in a disposable scene."""
    snapshot = checks._snapshot()
    try:
        scene = checks._scene_like(context.scene)
        copy = checks._copy_object(ob, scene)
        copy.data.splines[0].points[index].co = position
        with checks._in_scene(context, scene, copy):
            ctx = bpy.context
            ctx.view_layer.update()
            curves = [copy if s == ob else s for s in sources if ground.is_region_curve(s)]
            markers = [s for s in sources if ground.is_marker(s)]
            settings = ground._Settings(recipe)
            res = ground.compute(ctx, settings, curves, markers, [], lambda *_: None)
            make = ground.PS1_OT_build_ground._make_object
            mesh = make(settings, ctx, 'Test Ground', res.verts, res.faces, res.light, res.roles, res.bands, res.uvs)
            if not _clean(ctx, mesh):
                return False
            if res.water_faces:
                water = make(settings, ctx, 'Test Water', res.water_verts, res.water_faces,
                             [1.] * len(res.water_verts), ['water'] * len(res.water_faces))
                if not _clean(ctx, water):
                    return False
            return True
    except GroundError:
        return False
    finally:
        checks._restore(snapshot)


def proposal(context, level):
    if ground.ground_fill_of(level) != 'RINGS':
        raise ValueError('Select a Ground built with Rings.')
    if not level.is_editable or level.get(ground.FP_KEY) != ground.mesh_fingerprint(level.data):
        raise ValueError('Ground has edits or no saved mesh record. Keep it and inspect the outlines manually.')
    problem = contract.source_problem(context, level, write=False)
    if problem:
        raise ValueError(problem)
    sources = contract.recorded_sources(level, write=False)
    curves = [s for s in sources if ground.is_region_curve(s)]
    if any(s not in curves and not ground.is_marker(s) for s in sources):
        raise ValueError('This Ground contains seated objects. Inspect the outline spacing manually.')
    _, where, _ = checks._audit(context, level, level.data, False)
    if not where['tees']:
        raise ValueError('No T-junctions on this Ground. The outlines are unchanged.')
    tile = core().tile_size(context)
    recipe = json.loads(level['ps1_recipe'])
    for gap, ob, index, other, away in _nearby(curves, where['tees'], tile)[:8]:
        if (not ob.is_editable or not ob.data.is_editable or ob.data.users != 1 or ob.data.shape_keys or
                ob.animation_data or ob.data.animation_data or ob.modifiers or ob.constraints or
                abs(ob.matrix_world.determinant()) < 1e-10):
            continue
        if any(g != level and ob in contract.recorded_sources(g, write=False)
               for g in ground._grounds(context.scene, context.view_layer)):
            continue
        point = ob.data.splines[0].points[index]
        before = tuple(point.co)
        delta = ob.matrix_world.inverted().to_3x3() @ Vector((away.x, away.y, 0)) * (tile / 32)
        after = (*tuple(Vector(before[:3]) + delta), before[3])
        if _test(context, sources, recipe, ob, index, after):
            return level, ob, index, other, gap / tile, before, after, recipe
    raise ValueError('No clean one-point fit found. Check for shared or curved guides and widen the nearest gap manually.')


class PS1_OT_fit_ground_outlines(bpy.types.Operator):
    """Find a tight gap at a Ground Rings T-junction. Preview moving one polygon outline point by 1/32 tile.
    Apply to edit the guide and rebuild Ground and its water from the recorded settings"""
    bl_idname = 'ps1.fit_ground_outlines'
    bl_label = 'Fit Ground Outlines'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT' or ground.ground_fill_of(context.active_object) != 'RINGS':
            cls.poll_message_set('Select a Ground built with Rings in Object Mode')
            return False
        return True

    def invoke(self, context, event):
        try:
            self._fit = proposal(context, context.active_object)
        except (ValueError, KeyError, ReferenceError, RuntimeError, TypeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self, width=430, confirm_text='Move Point and Rebuild')

    def draw(self, context):
        level, ob, index, other, gap, before, after, _ = self._fit
        self.layout.label(text=f'{ob.name} · point {index + 1} is {gap:.4g} tiles from {other.name}.')
        self.layout.label(text=f'Move this guide point 1/32 tile away from {other.name}.', icon='CURVE_DATA')
        self.layout.label(text='The trial passed. This edits the saved guide.')
        self.layout.label(text='Rebuild Ground and its water with the recorded settings.')

    def execute(self, context):
        try:
            fit = proposal(context, context.active_object)
            if getattr(self, '_fit', fit) != fit:
                raise ValueError('The outlines changed. Run Fit Ground Outlines again.')
            level, ob, index, other, gap, before, after, recipe = fit
            point = ob.data.splines[0].points[index]
            done = False
            try:
                point.co = after
                ob.data.update_tag()
                if bpy.ops.ps1.build_ground('EXEC_DEFAULT', rebuild=True, **recipe) != {'FINISHED'}:
                    raise ValueError('The rebuild failed. The guide point was restored.')
                done = True
            finally:
                if not done:
                    point.co = before
                    ob.data.update_tag()
        except (ValueError, KeyError, ReferenceError, RuntimeError, TypeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f'Moved {ob.name} point {index+1} by 1/32 tile away from {other.name}. Rebuilt Ground.')
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((PS1_OT_fit_ground_outlines,))
