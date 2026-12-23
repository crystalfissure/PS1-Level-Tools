# SPDX-License-Identifier: GPL-3.0-or-later
"""Editing hints for evaluated surfaces and the landings around an independent stair ramp."""
import math
from collections import defaultdict
from statistics import median

import bmesh
import bpy
from bpy.props import EnumProperty, FloatProperty
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import contract, edit_common as E, spyro_motion, uv_precision
from .core_settings import tile_size
from .play_test import port_tile_cm
from .stair_collision import SOURCE

UP = Vector((0, 0, 1))


def visual(mesh, matrix, tile, aspect=4., small=.25, ratio=2., pixels=None, visible_only=False):
    """Measure in world space. Compare UV areas within the same material and surface role."""
    pts = [matrix @ v.co / tile for v in mesh.vertices]
    layer = mesh.uv_layers.active or mesh.uv_layers.get('UVMap')
    uv = layer.data if layer else None
    roles = mesh.attributes.get('ps1_surface_role')
    if roles and (roles.domain != 'FACE' or roles.data_type != 'INT'):
        roles = None
    groups = defaultdict(list)
    result = {'LONG': set(), 'SMALL': set(), 'UV': set()}
    areas = defaultdict(float)
    tex = defaultdict(float)
    for tri in mesh.loop_triangles:
        i = tri.polygon_index
        a, b, c = (pts[j] for j in tri.vertices)
        areas[i] += (b-a).cross(c-a).length / 2
        if uv is not None:
            u, v, w = (uv[j].uv for j in tri.loops)
            tex[i] += abs((v-u).cross(w-u)) / 2
    for face in mesh.polygons:
        if visible_only and face.hide:
            continue
        i = face.index
        longest = max((pts[a]-pts[b]).length for a,b in face.edge_keys)
        if longest < small:
            result['SMALL'].add(i)
        # A rectangle scores long side / short side. A triangle scores base / altitude.
        if longest**2 > aspect * areas[i] * (2 if len(face.vertices)==3 else 1):
            result['LONG'].add(i)
        if uv is not None and areas[i] > 1e-12:
            value = math.sqrt(tex[i] / areas[i])
            if value < 1e-9 or not math.isfinite(value):
                result['UV'].add(i)
            else:
                groups[face.material_index, roles.data[i].value if roles else None].append((i, value))
    for group in groups.values():
        mid = median(v for _, v in group)
        result['UV'].update(i for i,v in group if v > ratio*mid or v < mid/ratio)
    if pixels is not None:
        risks = uv_precision.risk_faces(mesh, pixels)
        result['PRECISION'] = {i for i in risks if not visible_only or not mesh.polygons[i].hide}
    return result


def inspect_visual(context, ob, **options):
    if context.mode == 'EDIT_MESH':
        # Read the unsaved edit cage. Evaluated indices can differ from the
        # editable ones after modifiers. A temporary copy keeps the base intact.
        ob, bm = E.begin(context)
        copy = bm.copy()
        try:
            with E.scratch_mesh() as mesh:
                copy.to_mesh(mesh)
                flags = visual(mesh, ob.matrix_world, E.tile_of(context, ob), visible_only=True, **options)
                return flags, bool(mesh.uv_layers), sum(not f.hide for f in bm.faces)
        finally:
            copy.free()
    graph = context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(graph)
    try:
        mesh = ev.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
        if not mesh or not mesh.polygons:
            raise ValueError('No evaluated faces to inspect.')
        flags = visual(mesh, ev.matrix_world, tile_size(context), **options)
        return flags, bool(mesh.uv_layers.active or mesh.uv_layers.get('UVMap')), len(mesh.polygons)
    finally:
        ev.to_mesh_clear()


class PS1_OT_visual_audit(bpy.types.Operator):
    """Check long faces, tiny cuts, UV density and UE 4.27 UV precision. In Edit Mode inspect visible base
    faces. In Object Mode check the evaluated result. Choose a category to locate faces without moving UVs"""
    bl_idname = 'ps1.visual_audit'
    bl_label = 'Review Face Proportions'
    bl_options = {'REGISTER','UNDO'}

    aspect: FloatProperty(name='Long Face Ratio', default=4, min=1.1, max=100,
        description='Flag a longest edge over this multiple of the effective face width')
    small: FloatProperty(name='Small Face (tiles)', default=.25, min=0, max=10,
        description='Flag faces whose longest edge is shorter than this size in tiles')
    ratio: FloatProperty(name='UV Density Factor', default=2, min=1.01, max=100,
        description='Flag collapsed UVs and density outside this factor of the median within a material and surface role')
    texture_side: uv_precision.texture_side()
    select: EnumProperty(name='Inspect Faces', items=[('NONE','Report Only','Keep the selection'),
        ('LONG','Long Faces','Select long narrow faces'),('SMALL','Small Faces','Select small cuts'),
        ('UV','UV Density','Select outliers in the active UV map'),
        ('PRECISION','UE UV Precision','Select faces with invalid UV0 or a possible shift of at least one pixel '
         'at the chosen texture size under UE 4.27 default static mesh precision')],default='NONE',options={'SKIP_SAVE'})

    @classmethod
    def poll(cls,context):
        ob = context.active_object
        if context.mode == 'EDIT_MESH':
            return E.edit_poll(context, cls)
        return context.mode == 'OBJECT' and ob is not None and ob.type in {'MESH','CURVE'} and ob.select_get()

    def invoke(self,context,event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self,context):
        ob = context.active_object
        try:
            flags,has_uv,count = inspect_visual(context, ob, aspect=self.aspect, small=self.small, ratio=self.ratio,
                                                pixels=self.texture_side)
        except (ValueError,RuntimeError,E.Refuse) as exc:
            self.report({'WARNING'},str(exc))
            return {'CANCELLED'}
        note = f"{len(flags['UV'])} UV outliers" if has_uv else 'no active UV map'
        msg = f"{ob.name} · {count} faces · {len(flags['LONG'])} long · {len(flags['SMALL'])} small · {note}"
        if has_uv:
            msg += f" · {len(flags['PRECISION'])} UV0 precision risks at {self.texture_side}px"
        if self.select != 'NONE' and flags[self.select]:
            if context.mode == 'EDIT_MESH':
                bm = bmesh.from_edit_mesh(ob.data)
                bm.faces.index_update()
                chosen = flags[self.select]
                context.tool_settings.mesh_select_mode = (False,False,True)
                bm.select_mode = {'FACE'}
                bm.select_history.clear()
                for f in bm.faces:
                    if not f.hide:
                        f.select_set(f.index in chosen)
                bm.select_flush_mode()
                bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
                self.report({'INFO'},msg)
                return {'FINISHED'}
            if (ob.type != 'MESH' or ob.modifiers or ob.data.shape_keys or not ob.data.is_editable
                    or len(context.selected_objects)!=1 or len(ob.data.polygons)!=count):
                self.report({'WARNING'},msg+'. Select one plain mesh copy to locate the faces.')
                return {'FINISHED'}
            if any(ob.data.polygons[i].hide for i in flags[self.select]):
                self.report({'WARNING'},msg+'. Unhide the faces or review visible faces in Edit Mode.')
                return {'FINISHED'}
            for seq in (ob.data.vertices, ob.data.edges, ob.data.polygons):
                for elem in seq:
                    elem.select = False
            for i in flags[self.select]:
                ob.data.polygons[i].select = True
            context.tool_settings.mesh_select_mode = (False,False,True)
            bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'},msg)
        return {'FINISHED'}


def _surfaces(context, objects):
    graph=context.evaluated_depsgraph_get()
    vertices, polygons = [], []
    for ob in objects:
        ev=ob.evaluated_get(graph)
        try:
            mesh=ev.to_mesh()
            if not mesh:
                continue
            offset=len(vertices)
            vertices.extend(ev.matrix_world @ v.co for v in mesh.vertices)
            # Blender preserves the visible side under a mirrored transform.
            mirrored = ev.matrix_world.to_3x3().determinant() < 0
            for tri in mesh.loop_triangles:
                ids = tuple(offset+i for i in tri.vertices)
                polygons.append(ids[::-1] if mirrored else ids)
        finally:
            ev.to_mesh_clear()
    if not polygons:
        raise ValueError('Select the landing meshes as well as the active ramp.')
    return BVHTree.FromPolygons(vertices, polygons)


def connections(context, ramp, surroundings, height, step, radius, slope):
    """Sample the two end borders and the surface of a generated, triangulated ramp."""
    tree=_surfaces(context,surroundings)
    tile=tile_size(context)
    eps=tile*.001
    points=[ramp.matrix_world @ v.co for v in ramp.data.vertices]
    if not points or not ramp.data.polygons:
        raise ValueError('Empty ramp.')
    lo,hi=min(v.z for v in points),max(v.z for v in points)
    ends={'Lower':0, 'Upper':0}
    bad=set()
    count=0
    border={}
    walkable=math.cos(math.radians(slope))
    directions = tuple(Vector((x,y,0)) for x,y in ((1,0),(-1,0),(0,1),(0,-1)))

    def head(p):
        nonlocal count
        count+=1
        if count>200000:
            raise ValueError('This surface is too large for a ramp check. Select a single flight.')
        hit,_,_,_=tree.ray_cast(p+UP*eps,UP,height-eps)
        if hit is not None:
            bad.add('low headroom')
        if 'side obstruction' not in bad:
            middle=p+UP*(height*.5)
            for direction in directions:
                wall,normal,_,_=tree.ray_cast(middle,direction,radius)
                if wall is not None and abs(normal.z)<.5:
                    bad.add('side obstruction')
                    break

    mirrored = ramp.matrix_world.to_3x3().determinant() < 0
    for tri in ramp.data.loop_triangles:
        ids = tuple(tri.vertices)
        if mirrored:
            ids = ids[::-1]
        a,b,c=(points[j] for j in ids)
        if (b-a).cross(c-a).normalized().z < walkable-1e-6:
            bad.add('steep or reversed surface')
        n=max(1,math.ceil(max((b-a).length,(c-a).length,(c-b).length)/radius))
        for i in range(n+1):
            for j in range(n+1-i):
                head(a+(b-a)*(i/n)+(c-a)*(j/n))
        for i,j in zip(ids, (*ids[1:],ids[0])):
            key=tuple(sorted((i,j)))
            border[key]=None if key in border else (i,j)
    for edge in border.values():
        if not edge:
            continue
        a,b=(points[i] for i in edge)
        side=next((label for label,z in [('Lower',lo),('Upper',hi)]
                   if abs(a.z-z)<eps and abs(b.z-z)<eps),None)
        if not side:
            continue
        outward=(b-a).cross(UP).normalized()
        ends[side]+=(b-a).length
        n=max(3,math.ceil((b-a).length/radius))
        for i in range(n):
            p=a.lerp(b,(i+.5)/n)
            for distance in (eps*2,radius,2*radius):
                sample=p+outward*distance
                hit,normal,_,_=tree.ray_cast(sample+UP*(step+eps),-UP,2*(step+eps))
                if hit is None or normal.z < walkable:
                    bad.add(side+' landing missing or outside step limit')
                else:
                    head(hit)
    for label,width in ends.items():
        if width < 2*radius:
            bad.add(label+' end too narrow or missing')
    return sorted(bad),count


class PS1_OT_ramp_check(bpy.types.Operator):
    """Sample both landings, slope and headroom against the selected surroundings. Select the collision ramp last.
    Exclude the visible stairs. This sample check cannot replace testing player movement"""
    bl_idname='ps1.ramp_check'
    bl_label='Check Ramp Connections'
    bl_options={'REGISTER'}

    height: FloatProperty(name='Player Height (cm)',default=2*spyro_motion.HALF_HEIGHT,min=5,max=1000,
                          description='Vertical space required above the ramp and its landings')
    radius: FloatProperty(name='Player Radius (cm)',default=spyro_motion.RADIUS,min=5,max=500,
                          description='Sampling interval, landing reach and minimum half-width at the ends')
    step: FloatProperty(name='Step Limit (cm)',default=spyro_motion.STEP,min=0,max=200,
                        description='Maximum height difference at either landing')
    slope: FloatProperty(name='Maximum Slope (degrees)',default=spyro_motion.WALKABLE,min=1,max=89,
                         description='Maximum walkable slope on ramp and landings')

    @classmethod
    def poll(cls,context):
        ob=context.active_object
        if context.mode=='OBJECT' and ob and ob.type=='MESH' and SOURCE in ob and ob.select_get():
            return True
        cls.poll_message_set('Select the landing meshes and select a stair collision ramp last')
        return False

    def invoke(self,context,event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self,context):
        ramp=context.active_object
        others=[o for o in context.selected_objects if o!=ramp and o!=ramp.get(SOURCE) and
                o.type in {'MESH','CURVE'} and not contract.is_water_object(o)]
        scale=tile_size(context)/port_tile_cm(context)
        try:
            if ramp.modifiers or ramp.data.shape_keys:
                raise ValueError('Use an unmodified collision mesh or apply changes to a copy first.')
            problems,count=connections(context,ramp,others,self.height*scale,self.step*scale,self.radius*scale,self.slope)
        except (ValueError,RuntimeError) as exc:
            self.report({'WARNING'},str(exc))
            return {'CANCELLED'}
        self.report({'WARNING'} if problems else {'INFO'},', '.join(problems) if problems else
                    f'Both landings within step limit. {count} headroom probes clear.')
        return {'FINISHED'}


register, unregister=bpy.utils.register_classes_factory((PS1_OT_visual_audit,PS1_OT_ramp_check))
