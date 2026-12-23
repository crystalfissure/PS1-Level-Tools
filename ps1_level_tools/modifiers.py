# SPDX-License-Identifier: GPL-3.0-or-later
"""Reversible modifier presets with protected floors and attachment vertices."""
import uuid

import bpy
from bpy.props import EnumProperty
from . import contract, geometry, identity
from .package import core


def rock_mask(ob):
    me=ob.data
    attr=me.attributes.get('ps1_surface_role')
    roles=contract.role_names(ob)
    if attr is None or attr.domain!='FACE' or not roles:
        raise ValueError('Rock Detail and Relax Rock need a mesh with surface roles, one built or baked by PS1 Level Tools. '
                         'Bake the live piece first, or pick Shell Thickness, Planar Simplify or Triangulate Preview')
    rock,protected=set(),set()
    for f in me.polygons:
        idx=attr.data[f.index].value
        role=roles[idx] if 0<=idx<len(roles) else 'unknown'
        (rock if role in {'rock','exterior'} else protected).update(f.vertices)
    ports={vg.index for vg in ob.vertex_groups if vg.name.startswith('port_')}
    protected.update(v.index for v in me.vertices if any(g.group in ports and g.weight>.001 for g in v.groups))
    movable=sorted(rock-protected)
    if not movable:
        raise ValueError('No free rock vertices: add more segments or wall courses first')
    group=ob.vertex_groups.get('PS1 Rock Mask') or ob.vertex_groups.new(name='PS1 Rock Mask')
    group.remove(list(range(len(me.vertices))))
    group.add(movable,1.,'REPLACE')
    return group.name


MODES=[('ROCK','Rock Detail','Normal displacement restricted to rock; floors and port groups stay fixed'),
       ('RELAX','Relax Rock','Smooth rock vertices without moving floor or attachment vertices'),
       ('SHELL','Shell Thickness','Add inward thickness to an open surface'),
       ('PLANAR','Planar Simplify','Dissolve coplanar edges while respecting UV and material boundaries'),
       ('TRIANGLES','Triangulate Preview','See the final triangles while preserving the editable quad mesh')]


class PS1_OT_shape_modifier(bpy.types.Operator):
    """Add an adjustable shaping modifier (rock detail, relax, shell, planar simplify or a triangle preview), masked by surface role so floors and joins stay fixed"""
    bl_idname='ps1.shape_modifier'
    bl_label='Add Shaping Modifier'
    bl_options={'REGISTER','UNDO'}
    kind: EnumProperty(name='Modifier',items=MODES,default='ROCK')

    @classmethod
    def poll(cls,context):
        ob=context.object
        if ob is None or ob.type!='MESH':
            cls.poll_message_set('Select a mesh object')
            return False
        if ob.mode!='OBJECT':
            cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
            return False
        return True

    def execute(self,context):
        ob=context.object
        tile=ob.get('ps1_piece_tile',core().tile_size(context))
        name='PS1 '+dict((k,n) for k,n,_ in MODES)[self.kind]
        if ob.modifiers.get(name):
            self.report({'INFO'},'This preset already exists; adjust it below or in the Modifiers tab')
            return {'FINISHED'}
        try:
            if self.kind in {'ROCK','RELAX'}:
                group=rock_mask(ob)
                if self.kind=='ROCK':
                    tex=bpy.data.textures.new('PS1 Coarse Rock','CLOUDS')
                    tex.noise_scale=tile*.8;tex.noise_depth=1;tex.noise_type='SOFT_NOISE'
                    mod=ob.modifiers.new(name,'DISPLACE');mod.texture=tex
                    mod.texture_coords='LOCAL';mod.direction='NORMAL'
                    mod.strength=tile*.08;mod.mid_level=.5
                else:
                    mod=ob.modifiers.new(name,'SMOOTH');mod.factor=.25;mod.iterations=2
                mod.vertex_group=group
            elif self.kind=='SHELL':
                data=geometry.audit([tuple(v.co) for v in ob.data.vertices],[list(f.vertices) for f in ob.data.polygons])
                if not data['boundary_edges']:
                    raise ValueError('This mesh already has a closed shell; use Shell Thickness on an open surface')
                mod=ob.modifiers.new(name,'SOLIDIFY');mod.thickness=.15*tile
                mod.offset=-1;mod.use_even_offset=True
            elif self.kind=='PLANAR':
                mod=ob.modifiers.new(name,'DECIMATE');mod.decimate_type='DISSOLVE'
                mod.angle_limit=.0872665;mod.use_dissolve_boundaries=False
                mod.delimit={'MATERIAL','UV','SEAM','SHARP'}
            else:
                mod=ob.modifiers.new(name,'TRIANGULATE');mod.quad_method='FIXED';mod.ngon_method='BEAUTY'
        except ValueError as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        self.report({'INFO'},'Modifier added; original mesh and creation snapshot are preserved')
        return {'FINISHED'}


class PS1_OT_bake_shape_copy(bpy.types.Operator):
    """Freeze the evaluated shape into a new mesh; keep the source and original review baseline"""
    bl_idname='ps1.bake_shape_copy'
    bl_label='Freeze Modifiers in Copy'
    bl_options={'REGISTER','UNDO'}
    @classmethod
    def poll(cls,context):
        if not PS1_OT_shape_modifier.poll(context):return False
        if context.object.modifiers:return True
        cls.poll_message_set('This mesh has no modifiers to freeze. Add one with Add Shaping Modifier first')
        return False
    def execute(self,context):
        ob=context.object
        if contract.shared_placement([ob]):
            self.report({'ERROR'},f'{ob.name} also appears in another scene, a collection instance or an asset. '
                        'A copy in the same collection would appear there too. Make a single local placement first')
            return {'CANCELLED'}
        dg=context.evaluated_depsgraph_get()
        me=core().mesh_from_evaluated(ob,dg,preserve_all_data_layers=True)
        if not me.polygons:
            bpy.data.meshes.remove(me);self.report({'ERROR'},'With its modifiers applied this mesh has no faces, so there is nothing to freeze. '
                                                     'Check the modifier settings (wrench tab)');return {'CANCELLED'}
        new=ob.copy();new.data=me;new.name=ob.name+' baked'
        new.modifiers.clear()
        for coll in ob.users_collection:coll.objects.link(new)
        if ob.get('ps1_piece_id'):
            new['ps1_previous_piece']=ob['ps1_piece_id'];new['ps1_piece_id']=str(uuid.uuid4())
            identity.claim(new,'ps1_piece_id')
        # Local hide, and render hide only when that cannot reach another scene or instance
        contract.retire(ob)
        core()._activate(context,new)
        self.report({'INFO'},'Baked copy created; source retained. Use Snap to Lattice separately if needed')
        return {'FINISHED'}


class PS1_PT_shape_modifiers(bpy.types.Panel):
    bl_label='Shaping Modifiers'
    bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='PS1 Tools'
    bl_parent_id='PS1_PT_main'
    bl_options={'DEFAULT_CLOSED'}
    bl_order=9
    def draw(self,context):
        layout=self.layout;ob=context.object
        if not ob or ob.type!='MESH':
            layout.label(text='Select a mesh to shape.',icon='INFO');return
        layout.label(text='Object Mode: adjustable modifiers.', icon='INFO')
        layout.label(text='Rock tools use the surface-role mask.')
        layout.label(text='Adjust later in the modifier stack.')
        col=layout.column();col.enabled=ob.mode=='OBJECT'
        col.operator_menu_enum('ps1.shape_modifier','kind',text='Add Shaping Modifier',icon='MODIFIER')
        for mod in ob.modifiers:
            if not mod.name.startswith('PS1 '):continue
            box=col.box();row=box.row();row.label(text=mod.name);row.prop(mod,'show_viewport',text='')
            if mod.type=='DISPLACE':
                box.prop(mod,'strength');box.prop(mod.texture,'noise_scale',text='Detail Size')
            elif mod.type=='SMOOTH':
                box.prop(mod,'factor');box.prop(mod,'iterations')
            elif mod.type=='SOLIDIFY':box.prop(mod,'thickness')
            elif mod.type=='DECIMATE':box.prop(mod,'angle_limit')
            elif mod.type=='TRIANGULATE':box.prop(mod,'quad_method')
        col.operator('ps1.bake_shape_copy',icon='DUPLICATE')
        layout.label(text='Freezes modifiers on the active mesh.')
        layout.label(text='Modifier distances use scene units.')
        layout.label(text='Rebuild Recipe starts without modifiers.')


CLASSES=(PS1_OT_shape_modifier,PS1_OT_bake_shape_copy,PS1_PT_shape_modifiers)
register, unregister = bpy.utils.register_classes_factory(CLASSES)
