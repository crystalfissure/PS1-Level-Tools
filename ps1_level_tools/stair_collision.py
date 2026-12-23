# SPDX-License-Identifier: GPL-3.0-or-later
"""Build an independent walk surface from a live stair's tread and riser pairs."""
import math

import bpy
import bmesh
from mathutils import Matrix
from bpy.props import FloatProperty

from . import live_node_assets, mesh_workshop, spyro_motion
from .core_settings import tile_size

SOURCE = 'ps1_ramp_source'
STAMP = 'ps1_ramp_stamp'


def _flight(obj):
    return obj is not None and obj.type == 'CURVE' and obj.get('ps1_live_asset') == 'stair_flight'


def _surface(context, guide):
    from .live_from_edges import _set

    mod = live_node_assets.modifier(guide)
    if not mod or not mod.show_viewport or len(guide.modifiers) != 1:
        raise ValueError('Use a Stair Flight with its generator enabled and no additional modifiers.')
    up = guide.matrix_world.to_3x3().col[2]
    if up.normalized().z < .99999 or guide.matrix_world.determinant() <= 0:
        raise ValueError('Keep the guide upright and apply mirrored scale before building collision.')
    copy = guide.copy()
    try:
        context.scene.collection.objects.link(copy)
        copy.hide_viewport = False
        copy.hide_set(False)
        mod = live_node_assets.modifier(copy)
        for key, setting in [('Left Cheek', False), ('Right Cheek', False), ('Side Skirt (tiles)', 0.)]:
            _set(mod, key, setting)
        copy.update_tag()
        context.view_layer.update()
        evaluated = copy.evaluated_get(context.evaluated_depsgraph_get())
        try:
            mesh = evaluated.to_mesh()
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                bm.transform(guide.matrix_world)
                bm.normal_update()
                return _flatten(bm, tile_size(context))
            finally:
                bm.free()
        finally:
            evaluated.to_mesh_clear()
    finally:
        bpy.data.objects.remove(copy, do_unlink=True)


def _flatten(bm, tile):
    # A riser has two vertical edges. Move only their upper ends down,
    # preserving the boundary at the far end of each tread and the landing.
    lower = {}
    for e in bm.edges:
        a, b = sorted(e.verts, key=lambda v: v.co.z)
        if (a.co.xy - b.co.xy).length < tile * 1e-5 and b.co.z - a.co.z > tile * 1e-5:
            if b in lower and lower[b] != a:
                raise ValueError('Ambiguous risers. Check for overlapping steps.')
            lower[b] = a
    if not lower:
        raise ValueError('No risers found. Check the guide length and rise.')
    verts, faces, indices = [], [], {}
    for f in bm.faces:
        if f.normal.z < .999:
            continue
        ring = []
        for v in f.verts:
            v = lower.get(v, v)
            if v not in indices:
                indices[v] = len(verts)
                verts.append(v.co.copy())
            ring.append(indices[v])
        faces.append(ring)
    if not faces:
        raise ValueError('No horizontal treads found.')
    return verts, faces


def _validate(context, ob, mesh, limit):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        report = mesh_workshop.level_audit(context, ob, bm, hidden=True, straight=True)
        issues = [label for key, label, _ in mesh_workshop.LEVEL_CHECKS if report[key]]
        if issues:
            raise ValueError('Check the stair bend. ' + ', '.join(issues))
        seen = set()
        stack = [next(iter(bm.faces))]
        while stack:
            face = stack.pop()
            if face not in seen:
                seen.add(face)
                stack.extend(n for edge in face.edges for n in edge.link_faces if n not in seen)
        if len(seen) != len(bm.faces):
            raise ValueError('The walk surface is disconnected. Check the landing and guide.')
        # A curved tread can twist. Test both triangles the engine receives.
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.normal_update()
        angle = max(math.degrees(math.acos(max(-1., min(1., f.normal.z)))) for f in bm.faces)
        if angle > limit + .001:
            raise ValueError(f'Steepest triangle is {angle:.1f}° (limit {limit:.1f}°). Lengthen the run, '
                             'ease the bend or use Equal Risers.')
        bm.to_mesh(mesh)
        mesh.update()
        return angle
    finally:
        bm.free()


class PS1_OT_stair_collision(bpy.types.Operator):
    """Build a separate editable walk surface from a live Stair Flight. Select the ramp to rebuild it from its
    guide. Hand-edited ramps are protected. Disable collision on the visible steps when using the ramp"""
    bl_idname = 'ps1.stair_collision'
    bl_label = 'Build Stair Collision Ramp'
    bl_options = {'REGISTER', 'UNDO'}

    max_slope: FloatProperty(name='Maximum Slope (degrees)', default=spyro_motion.WALKABLE, min=1, max=89,
                             description='Reject the ramp if any triangle exceeds the player slope limit')

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if context.mode == 'OBJECT' and (_flight(ob) or (ob and ob.type == 'MESH' and SOURCE in ob)):
            return True
        cls.poll_message_set('Select a live Stair Flight or its collision ramp in Object Mode')
        return False

    def execute(self, context):
        from .bake_history import mesh_print
        from .core_mesh import _activate

        obj = context.active_object
        old = None if _flight(obj) else obj
        guide = old.get(SOURCE) if old else obj
        if not isinstance(guide, bpy.types.Object) or not _flight(guide) or guide.name not in context.scene.objects:
            self.report({'WARNING'}, 'The original Stair Flight is missing. Keep this ramp or select another flight.')
            return {'CANCELLED'}
        if old and (not old.is_editable or old.data.users > 1 or old.modifiers or old.data.shape_keys or
                    old.get(STAMP) != mesh_print(old.data) or old.matrix_world != Matrix.Identity(4)):
            self.report({'WARNING'}, 'Keep this edited or shared ramp. Select the live guide to make another copy.')
            return {'CANCELLED'}
        mesh = temp = None
        try:
            points, faces = _surface(context, guide)
            mesh = bpy.data.meshes.new(guide.name + ' Collision')
            mesh.from_pydata(points, [], faces)
            mesh.update()
            temp = bpy.data.objects.new(guide.name + ' Collision', mesh)
            angle = _validate(context, temp, mesh, self.max_slope)
            stamp = mesh_print(mesh)
            if old:
                previous = old.data
                old.data = mesh
                ramp = old
                if previous.users == 0:
                    bpy.data.meshes.remove(previous)
            else:
                ramp = temp
                context.scene.collection.objects.link(ramp)
                temp = None
                ramp[SOURCE] = guide
                ramp.display_type = 'WIRE'
                ramp.hide_render = True
            mesh = None
            ramp[STAMP] = stamp
            _activate(context, ramp)
        except (ValueError, RuntimeError, ReferenceError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        finally:
            if temp is not None:
                bpy.data.objects.remove(temp, do_unlink=True)
            if mesh is not None and not mesh.users:
                bpy.data.meshes.remove(mesh)
        self.report({'INFO'}, f'{len(ramp.data.polygons)} triangles, maximum slope {angle:.1f}°. '
                    'Test the ramp with the original steps hidden.')
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((PS1_OT_stair_collision,))
