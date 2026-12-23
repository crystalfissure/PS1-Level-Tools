# SPDX-License-Identifier: GPL-3.0-or-later
"""The supported creation surface: outlines, curves and selected mesh geometry."""
import bpy

from bpy.props import EnumProperty,FloatProperty
from .build_session import BuildSession
from .package import core

# These operators remain callable for saved recipes, but are not new-file tools.
INTERNAL_CREATORS={
    'ps1.platform_add',
    'ps1.shoulder_tower_add',
    'ps1.tower_add','ps1.pedestal_add',
}


# Make from Curve kind -> (object in the shipped live library, ps1_live_asset id)
NATIVE_PIECES={'STEPPED_WALK':('PS1 Stepped Walk','stepped_walk'),'STONES':('PS1 Stepping Stones','stepping_stones'),
               'CLIFF_WALK':('PS1 Cliff Walk','cliff_walk'),'ARCADE':('PS1 Arch Arcade','arch_arcade')}


def apply_native_curve(context,curve,kind,width=0):
    from . import live_curves,contract
    api=core()
    if kind!='STAIRS' and kind not in NATIVE_PIECES:raise ValueError(f'No live piece for {kind}')
    with BuildSession(context) as build:
        api._to_object_mode(context)
        splines=api.sample_curve_splines(curve)
        if not splines or api.total_guess(splines[0][0])<=api.tile_size(context)*1e-4:
            raise ValueError('The curve has no length to build along. Give it at least two points apart (E in Edit Mode), '
                             'then try again')
        if kind in {'STAIRS','STEPPED_WALK'} and splines[0][2]:raise ValueError('The curve is a closed loop, and stairs need two ends. Open it (Edit Mode: Alt+C toggles '
                                                                                    'Cyclic), then try again')
        if kind=='STAIRS':
            # The stair flight is built by script (live_stairs), not appended from the library.
            from . import live_stairs
            live_stairs.apply_to_curve(context,curve,width=width)
            build.commit()
            return curve
        from . import node_cache
        name, asset = NATIVE_PIECES[kind]
        group, defaults = _native_defaults(kind, name)
        mod = None
        try:
            mod=curve.modifiers.new(name,'NODES');mod.node_group=group
            from . import ps1_modifier_ui
            ps1_modifier_ui(mod)
            st=context.scene.ps1_settings
            for socket_name, ident, value in defaults:
                if socket_name=='Tile Size':value=api.tile_size(context)
                if width and socket_name=='Width (tiles)':value=width
                api.gn_set(mod, ident, value)
            # ps1_modifier_ui already bound the atlas stage. Always take materials
            # from this scene, never the library or the previously selected piece.
            node_cache.use_asset_atlas(mod,st.atlas_material or api.ensure_preview_material(st.colour_attr,st.encoding),
                                       bind=False)
        except Exception:
            if mod is not None:curve.modifiers.remove(mod)
            raise
        live_curves.clear_curve_kind(context,curve,keep_modifiers=(mod,))
        curve['ps1_live_asset']=asset
        curve['ps1_curve_kind']=kind
        mod.show_in_editmode=True
        contract.reveal([curve]);api._activate(context,curve)
        curve.data.update_tag();curve.update_tag(refresh={'DATA'})
        build.commit()
    return curve


# Immutable values only. No Blender datablock or modifier views survive Undo or file loads.
_NATIVE_DEFAULTS = {}


def _native_defaults(kind, name):
    """Reuse a verified local tree, with the shipped settings, on repeated conversions."""
    from . import live_refresh, node_cache
    path = live_refresh.LIBRARY
    current = path.stat()
    key = (str(path), current.st_mtime_ns, current.st_size)
    known = _NATIVE_DEFAULTS.get(kind)
    candidates = tuple(bpy.data.node_groups)
    if known and known[0] == key:
        _, marker, signature, digest, values = known
        group = _existing_native_group(candidates, marker, signature, digest)
        if group is not None:
            return group, values

    groups_before, materials_before = set(candidates), set(bpy.data.materials)
    appended_before = node_cache.snapshot()
    with bpy.data.libraries.load(str(path), link=False) as (available, wanted):
        if name not in available.objects:
            raise ValueError('The live geometry library is missing this piece. Reinstall the complete PS1 Level Tools ZIP')
        wanted.objects = [name]
    template_name = wanted.objects[0].name
    node_cache.unlink_appended(appended_before)
    template = bpy.data.objects[template_name]
    data = template.data
    try:
        source = next(m for m in template.modifiers if m.type == 'NODES')
        fresh = source.node_group
        signature = _group_signature(fresh)
        marker = next((k, fresh[k]) for k in live_refresh.LIBRARY_MARKERS if fresh.get(k))
        digest = live_refresh.fingerprint(fresh, ordered=True)
        defaults = []
        for socket in fresh.interface.items_tree:
            if socket.item_type != 'SOCKET' or socket.in_out != 'INPUT' or socket.socket_type == 'NodeSocketGeometry':
                continue
            if socket.name in {node_cache.NEUTRAL_INPUT, node_cache.ASSET_ATLAS_INPUT, node_cache.ASSET_ATLAS_SWITCH}:
                continue
            value = _plain_default(core().gn_get(source, socket.identifier, getattr(socket, 'default_value', None)))
            if value is not None:
                defaults.append((socket.name, socket.identifier, value))
        values = tuple(defaults)
        if known is None or known[0] != key:
            group = _existing_native_group(candidates, marker, signature, digest) or fresh
        else:
            group = fresh
        _NATIVE_DEFAULTS[kind] = key, marker, signature, digest, values
        # Preserve a fresh tree until the caller has installed the modifier.
        groups_before.add(group)
        return group, values
    finally:
        bpy.data.objects.remove(template, do_unlink=True)
        if data.users == 0:
            bpy.data.curves.remove(data)
        _drop_unused_appended(groups_before, materials_before)


def _plain_default(value):
    """A template input's value as something kept across files: numbers, switches, text and vectors.
    A datablock (an object, material, collection or image input) is never kept: it belongs to the file it came from."""
    if value is None or isinstance(value, bpy.types.ID):
        return None
    if isinstance(value, (bool, float, int, str)):
        return value
    try:
        return tuple(value)
    except TypeError:
        return None


def _group_signature(group):
    return tuple((item.name, item.identifier, item.socket_type) for item in group.interface.items_tree
                 if item.item_type == 'SOCKET' and item.in_out == 'INPUT')


def _existing_native_group(candidates, marker, signature, digest):
    """A renamed or repositioned node is fine. A different graph stays with its original piece."""
    from . import live_refresh, node_cache
    for group in candidates:
        if (group.get(marker[0]) == marker[1] and group.animation_data is None
                and _group_signature(group) == signature and node_cache.reusable_output(group)
                and live_refresh.fingerprint(group, ordered=True) == digest):
            return group
    return None


def _real_users(block):
    """Users other than a fake user (appended asset-marked groups carry one)."""
    return block.users-(1 if block.use_fake_user else 0)


def _drop_unused_appended(groups_before,materials_before):
    """Remove node groups and materials the append brought in that nothing uses."""
    for _ in range(3):              # a removed group can release the materials (and groups) it used
        removed=False
        for group in [g for g in bpy.data.node_groups if g not in groups_before and _real_users(g)==0]:
            bpy.data.node_groups.remove(group);removed=True
        for mat in [m for m in bpy.data.materials if m not in materials_before and _real_users(m)==0]:
            bpy.data.materials.remove(mat);removed=True
        if not removed:break


class PS1_OT_create_ground(bpy.types.Operator):
    """Place an editable closed outline. Move its points, then Build Ground"""
    bl_idname='ps1.create_ground';bl_label='Ground Outline';bl_options={'REGISTER','UNDO'}
    radius:FloatProperty(name='Radius (tiles)',default=8,min=.5,max=100,
                         description='How far the outline reaches from the 3D cursor, on average')
    def execute(self,context):
        first=not any(o.type in {'MESH','CURVE'} and o.visible_get() for o in context.scene.objects)
        result=bpy.ops.ps1.footprint_add(shape='blob',radius=self.radius,edge='WALL')
        if result=={'FINISHED'} and first and not bpy.app.background:
            context.view_layer.update()
            from .getting_started import frame_selected
            frame_selected(context)
        return result


def live_modifiers(ob):
    """The PS1 live-piece modifiers on an object."""
    from . import live_refresh
    return [m for m in ob.modifiers if m.type=='NODES' and live_refresh.is_ps1_group(m.node_group)]


def use_atlas_on_piece(mod,mat,*,bind=True):
    """Show `mat` on a live piece: a library piece's shared-atlas switch, else a scripted piece's Material input.
    Returns True when the piece now uses it."""
    from . import node_cache
    api=core()
    if node_cache.use_asset_atlas(mod,mat,bind=bind):return True
    ident=api._iface_identifier(mod.node_group,'Material')
    if ident is None:return False
    api.gn_set(mod,ident,mat);return True


class PS1_OT_apply_selected_atlas(bpy.types.Operator):
    """Give the selected meshes and live pieces the Atlas Material, from greybox or from their old materials. Each face shows one tile of it: faces still showing the whole atlas start on their surface role's tile or the Default Tile, and existing tile UVs and Tint are kept"""
    bl_idname='ps1.apply_selected_atlas';bl_label='Convert to One Atlas';bl_options={'REGISTER','UNDO'}
    @classmethod
    def poll(cls,context):
        if context.mode!='OBJECT':
            cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
            return False
        if not any(ob.type=='MESH' or live_modifiers(ob) for ob in context.selected_objects):
            cls.poll_message_set('Select the meshes or live pieces to give the atlas')
            return False
        return True
    def execute(self,context):
        from .guards import safe_foreach_material_index
        from . import atlas_tiles,spyro_material
        mat=context.scene.ps1_settings.atlas_material
        if mat is None:self.report({'WARNING'},'No Atlas Material is chosen. Pick one in the Atlas Material field above (Spyro Atlas '
                                                  'Material makes one)');return {'CANCELLED'}
        meshes=pieces=0
        sheet=spyro_material.atlas_image(mat)
        tiled=sheet is not None and spyro_material.is_atlas(sheet) and context.scene.ps1_settings.atlas_start_tile
        # Linked duplicates: the selected users of a mesh keep sharing it. A mesh that unselected objects use too is
        # copied once, for its selected users to share (not a copy for every selected user)
        picked={}
        lookups, touched = atlas_tiles._Lookups(), {}
        skipped = []
        for ob in context.selected_objects:
            if not ob.is_editable:
                continue
            live = live_modifiers(ob)
            if live:
                reason = spyro_material.live_assignment_blocker(ob, live, lookups=lookups)
                if reason:
                    skipped.append(f'{ob.name}: {reason}')
                    continue
                for mod in live:
                    if use_atlas_on_piece(mod, mat, bind=False):
                        atlas_tiles.bind(mod, context.scene, lookups, touched)
                        pieces += 1
                ob.update_tag()
            if ob.type == 'MESH' and ob.data is not None and ob.data.is_editable:
                picked.setdefault(ob.data, []).append(ob)
        for me, users in picked.items():
            meshes += len(users)
            # Attach every selected user before clearing slots. Restoring an object
            # override on a later user would mask the atlas on the shared copy.
            if me.users > len(users):
                me = me.copy()
                for ob in users:
                    ob.data = me
            me.materials.clear()
            me.materials.append(mat)
            safe_foreach_material_index(me)
            spyro_material.start_on_default_tile(me, context, users[0])
            from . import tint_kind
            tint_kind.conform(me, context.scene.ps1_settings.colour_attr or 'Tint', context.scene)
        touched[context.scene] = True
        for scene in touched:
            atlas_tiles.apply_settings(scene)
        if skipped:
            self.report({'WARNING'}, f'Skipped {len(skipped)} protected object(s). {skipped[0]}')
        parts=[f'{meshes} mesh{"es" if meshes!=1 else ""}']*bool(meshes)+[f'{pieces} live piece{"s" if pieces!=1 else ""}']*bool(pieces)
        # A picture of under 16 tiles is a swatch sheet: faces keep their UVs (start_on_default_tile, atlas_tiles)
        how=', one tile per face' if tiled else ('; its picture has under 16 tiles, so the faces keep their UVs'
                                                if sheet is not None and not spyro_material.is_atlas(sheet) else '')
        if not parts:
            self.report({'WARNING'}, 'Select an editable mesh or a live piece with a material input.')
            return {'CANCELLED'}
        verb = 'uses' if meshes + pieces == 1 else 'use'
        self.report({'INFO'}, f"{' and '.join(parts)} now {verb} '{mat.name}'{how}")
        return {'FINISHED'}


# Arch Arcade starting points (tiles): (label, description, guide points along +X from the cursor, live inputs). The
# guide is the arcade's top (its deck, or with Deck off the top of the piers), so it stands on the cursor's ground.
# Every value stays a live input afterwards.
ARCADE_PRESETS={
    'DOORWAY':("Doorway (Terrace Village)",
               "Spyro 1 Terrace Village's stair arch, as Add Arch's Doorway preset measured it: one gate with a 5-tile "
               "opening, 4 tiles tall inside (legs 1.5 and a round arch rising 2.5), 1 tile deep, legs 0.75 wide and a "
               "crown 0.75 thick, no deck. Its guide is 6.5 tiles long, centred on the cursor, across the way through",
               [(-3.25,0.,4.75),(3.25,0.,4.75)],
               {'Arch Count':1,'Deck':False,'Width (tiles)':1.,'Pier Height (tiles)':1.5,'Arch Rise (tiles)':2.5,
                'Pier Fraction':.75*2/6.5,'Crown Thickness (tiles)':.75,'Arch Segments':10}),
    'ARCADE':("Arcade (4 arches)",
              "Four arches carrying a deck along a gently curving 15-tile guide: piers 2.5 tall, arches rising 1.8, "
              "a deck 2 wide and 0.25 thick on top (the library piece's own settings)",
              [(0.,0.,4.95),(5.,0.,4.95),(10.,1.,4.95),(15.,3.,4.95)],{}),
    'VIADUCT':("Simple Viaduct",
               "Three straight stone piers flare into a shallow deck. Two clear openings, short end overhangs "
               "and eight broad walking panels. Tab edits the guide. Pier Count changes the supports",
               [(0.,0.,6.),(14.,0.,6.)],
               {'Simple Viaduct':True,'Deck':True,'Pier Count':3,'Width (tiles)':2.5,'Pier Fraction':.36,
                'Pier Height (tiles)':3.75,'Arch Rise (tiles)':1.5,'Crown Thickness (tiles)':.45,
                'Deck Thickness (tiles)':.30}),
}


class PS1_OT_arch_arcade_add(bpy.types.Operator):
    """Add a live Arch Arcade at the 3D cursor. Choose a Doorway, rounded Arcade or Simple Viaduct with flared piers. Tab
edits the guide (its points are the top of the arcade); Arch Count, Rise, Pier Height, Horseshoe (the arch carried on
below its springing line) and the deck are live inputs on its modifier"""
    bl_idname='ps1.arch_arcade_add';bl_label='Add Arch Arcade';bl_options={'REGISTER','UNDO'}
    preset:EnumProperty(name='Start As',items=[(k,v[0],v[1]) for k,v in ARCADE_PRESETS.items()],default='DOORWAY')

    def execute(self,context):
        from . import live_curves
        api=core()
        api._to_object_mode(context)
        label,_desc,points,values=ARCADE_PRESETS[self.preset]
        t=api.tile_size(context)
        data=live_curves.new_bezier_curve('Arch Guide',[[p+(1.,) for p in points]],t)
        for sp in data.splines:
            for p in sp.bezier_points:
                if len(points)==2:p.handle_left_type=p.handle_right_type='VECTOR'
        name={'DOORWAY':'Arch Doorway','VIADUCT':'Simple Viaduct'}.get(self.preset,'Arch Arcade')
        ob=bpy.data.objects.new(name,data)
        api._link(context,ob)
        ob.matrix_world=api._cursor_matrix(context)
        for o in context.selected_objects:o.select_set(False)
        api._activate(context,ob)
        try:
            apply_native_curve(context,ob,'ARCADE')
        except ValueError as exc:
            bpy.data.objects.remove(ob,do_unlink=True)
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        mod=next(m for m in ob.modifiers if m.type=='NODES')
        for key,value in values.items():
            ident=api._iface_identifier(mod.node_group,key)
            if ident is not None:api.gn_set(mod,ident,value)
        ob.data.update_tag();ob.update_tag()
        self.report({'INFO'},f'{ob.name}: live Arch Arcade ({label}). Tab edits its guide; its settings are on the modifier')
        return {'FINISHED'}


CLASSES=(PS1_OT_create_ground,PS1_OT_apply_selected_atlas,PS1_OT_arch_arcade_add)
register, unregister = bpy.utils.register_classes_factory(CLASSES)
