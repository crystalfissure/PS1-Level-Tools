# SPDX-License-Identifier: GPL-3.0-or-later
"""Find a single safe modifier adjustment for crystal clusters and floating islands."""
from math import isfinite

import bmesh
import bpy
from mathutils.geometry import intersect_line_line_2d
from mathutils.kdtree import KDTree

from . import live_bake_check as checks, live_node_assets as assets, mesh_workshop
from .package import core

CRYSTAL = 'crystal_cluster'
ISLAND = 'haunted_towers_floating_island'


def generator(ob):
    if assets.asset_id(ob) in {CRYSTAL, ISLAND}:
        return assets.modifier(ob)
    return None


def outline_problem(ob):
    """Check the actual mesh input, before Mesh to Curve can hide an incomplete drawing."""
    if assets.asset_id(ob) != ISLAND or ob.type != 'MESH' or not ob.data.edges:
        return ''
    mod = generator(ob)
    if not mod or ob.modifiers[0] != mod or not mod.show_viewport or ob.data.shape_keys:
        return ''  # An earlier modifier or a shape key may supply a different outline.
    links = {}
    segments = []
    verts = ob.data.vertices
    for edge in ob.data.edges:
        i, j = edge.vertices
        links.setdefault(i, []).append(j)
        links.setdefault(j, []).append(i)
        a, b = verts[i].co.xy, verts[j].co.xy
        if (b - a).length_squared < 1e-14:
            return 'Merge stacked outline points. Each island edge needs length when seen from above.'
        segments.append((min(a.x, b.x), max(a.x, b.x), i, j, a, b))
    if any(len(ns) > 2 for ns in links.values()):
        return 'Remove branches from the island outline. Use a single closed loop.'
    if any(len(ns) != 2 for ns in links.values()):
        if len(links) < 3:
            return 'Open island outline. Extend it to at least three corners and close the loop.'
        return 'Open island outline. In Edit Mode connect the free ends with F to make one loop.'
    for i, (j, k) in links.items():
        a = (verts[j].co - verts[i].co).xy.normalized()
        b = (verts[k].co - verts[i].co).xy.normalized()
        if a.dot(b) > 0 and abs(a.cross(b)) < 1e-6:
            return 'An island edge doubles back over the previous edge. Move the corner clear in top view.'
    remaining = set(links)
    pending = [next(iter(remaining))]
    while pending:
        i = pending.pop()
        if i in remaining:
            remaining.remove(i)
            pending.extend(links[i])
    if remaining:
        return 'Use one closed outline per island. Separate the other loops into their own objects.'
    active = []
    for left, right, i, j, a, b in sorted(segments):
        active = [entry for entry in active if entry[0] >= left]
        for _, k, m, c, d in active:
            if i not in (k, m) and j not in (k, m) and intersect_line_line_2d(a, b, c, d) is not None:
                return 'Island outline crosses itself. In top view move the crossing points apart.'
        active.append((right, i, j, a, b))
    return ''


def _closest_pair(ob):
    verts = ob.data.vertices
    tree = KDTree(len(verts))
    for v in verts:
        tree.insert(ob.matrix_world @ v.co, v.index)
    tree.balance()
    return min((dist, min(v.index, i), max(v.index, i)) for v in verts
               for _, i, dist in tree.find_n(ob.matrix_world @ v.co, 2) if i != v.index)


def hint(ob, offer=True):
    """Explain the next edit. Proximity is a clue, never evidence of a collision by itself."""
    mod = generator(ob)
    if not mod:
        return ''
    lead = 'Try Fit Piece Clearance. ' if offer else ''
    if assets.asset_id(ob) == CRYSTAL:
        if len(ob.data.vertices) > 1 and ob.modifiers[0] == mod and not ob.data.shape_keys:
            _, i, j = _closest_pair(ob)
            return (f'{lead}The closest centres are vertices {i} and {j}. '
                    'Move centres apart in Edit Mode if needed. Auto Spacing only works within each cluster.')
        return lead + 'Reduce Centre Lean or increase Spread.'
    if ob.data.edges:
        return 'Soften inward bends in the island outline. Leave room for the rings around its centre.'
    return lead + 'Ease Pinch or widen the island at its narrowest point.'


def _audit(context, ob):
    context.view_layer.update()
    evaluated = ob.evaluated_get(context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    bm = bmesh.new()
    try:
        if not mesh or not mesh.polygons or not all(isfinite(x) for v in mesh.vertices for x in v.co):
            raise ValueError('The preview has no usable surface.')
        bm.from_mesh(mesh)
        bm.normal_update()
        counts = mesh_workshop.level_audit(context, ob, bm, hidden=True, straight=True)
        return [(label, counts[key]) for key, label, _ in mesh_workshop.LEVEL_CHECKS if counts[key]]
    finally:
        bm.free()
        evaluated.to_mesh_clear()


def _options(ob, values):
    """Try one control at a time. Keep seeds, counts, centre positions and outline points intact."""
    if assets.asset_id(ob) == CRYSTAL:
        if values.get('Auto Spacing') is False:
            yield 'Auto Spacing', True
        fields = ['Centre Lean (degrees)', 'Lean (degrees)', 'Variation', 'Radius (tiles)']
    else:
        fields = ['Jaggedness']
        if not ob.data.edges:
            fields = ['Pinch', 'Roughness', 'Bend (tiles)', *fields]
    for factor in (.9, .75, .5, .25, 0.):
        for name in fields:
            old = values.get(name)
            if not old or (name == 'Radius (tiles)' and (factor < .5 or old * factor < .05)):
                continue
            yield name, old * factor


def _values(mod):
    return {s.name: core().gn_get(mod, s.identifier) for s in assets.input_sockets(mod)
            if s.socket_type in {'NodeSocketInt', 'NodeSocketBool', 'NodeSocketFloat'}}


def _set(ob, name, value):
    mod = generator(ob)
    key = core()._iface_identifier(mod.node_group, name)
    core().gn_set(mod, key, value)
    ob.update_tag()


def _trial(context, ob, values):
    from . import atlas_tiles
    waiting = atlas_tiles.copied_scenes()
    if waiting:
        atlas_tiles.sync(waiting[0])
    snapshot = checks._snapshot()
    try:
        scene = checks._scene_like(context.scene)
        copy = checks._copy_object(ob, scene)
        with checks._in_scene(context, scene, copy):
            for name, value in _options(ob, values):
                _set(copy, name, value)
                if not _audit(bpy.context, copy):
                    return name, value
                _set(copy, name, values[name])
    finally:
        checks._restore(snapshot)
    return None


def _ready(ob):
    mod = generator(ob)
    if not mod or not mod.show_viewport or not ob.is_editable or ob.animation_data:
        raise ValueError('Use an editable, unanimated piece with its live preview enabled.')
    if ob.modifiers[0] != mod or ob.data.shape_keys:
        raise ValueError('Use the original guide without shape keys or modifiers ahead of the generator.')
    problem = outline_problem(ob)
    if problem:
        raise ValueError(problem)
    return mod


def _display(value):
    if isinstance(value, bool):
        return 'On' if value else 'Off'
    return f'{value:.4g}'


class PS1_OT_fit_piece_clearance(bpy.types.Operator):
    """Test one setting at a time on a copy of a Crystal Cluster or Floating Island.
    Review the proposed change before applying it. Guide vertices stay fixed. Check any floor join separately"""
    bl_idname = 'ps1.fit_piece_clearance'
    bl_label = 'Fit Piece Clearance'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT' or not generator(context.active_object):
            cls.poll_message_set('Select a live Crystal Cluster or Floating Island in Object Mode')
            return False
        return True

    def _prepare(self, context):
        ob = context.active_object
        mod = _ready(ob)
        faults = _audit(context, ob)
        if not faults:
            self.report({'INFO'}, 'The live piece already checks clean. Check any join separately.')
            return False
        self._ob = ob
        self._original = _values(mod)
        change = _trial(context, ob, self._original)
        if not change:
            self.report({'WARNING'}, 'No clean fit with one setting. ' + hint(ob, offer=False))
            return False
        self._faults = faults
        self._name, self._value = change
        self._detail = f'{self._name}   {_display(self._original[self._name])} → {_display(self._value)}'
        return True

    def invoke(self, context, event):
        try:
            if not self._prepare(context):
                return {'CANCELLED'}
        except (RuntimeError, ValueError, KeyError, ReferenceError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self, width=400, confirm_text='Apply Fit')

    def draw(self, context):
        ui = self.layout
        for label, count in self._faults:
            ui.label(text=f'{label}   {count}', icon='ERROR')
        ui.label(text=self._detail, icon='MODIFIER')
        ui.label(text='This change passed on a copy. Guide points stay put.')
        ui.label(text='Check the join separately before baking.')

    def execute(self, context):
        try:
            if not hasattr(self, '_original') and not self._prepare(context):
                return {'CANCELLED'}
            ob = context.active_object
            if ob != self._ob or _values(_ready(ob)) != self._original:
                raise ValueError('The piece changed. Run Fit Piece Clearance again.')
            success = False
            try:
                _set(ob, self._name, self._value)
                if _audit(context, ob):
                    raise ValueError('This scene produced a different result. Original settings restored.')
                success = True
            finally:
                if not success:
                    _set(ob, self._name, self._original[self._name])
                    context.view_layer.update()
        except (RuntimeError, ValueError, KeyError, ReferenceError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, self._detail + '. Preview checks clean. Check any join separately.')
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((PS1_OT_fit_piece_clearance,))
