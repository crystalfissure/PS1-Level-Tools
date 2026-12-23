# SPDX-License-Identifier: GPL-3.0-or-later
"""Personal asset files and safe append operations for Find & Create."""
import json
import uuid
from pathlib import Path
import bpy
from mathutils import Matrix,Vector
from . import finder_catalog as catalog, finder_preview, contract, identity
from . import gn_get, gn_set


def read_index(folder):
    path=Path(folder)/'index.json'
    if not path.is_file():return {'schema':1,'pieces':[],'favorites':[],'recent':[]}
    data=json.loads(path.read_text(encoding='utf-8'))
    if data.get('schema')!=1 or not isinstance(data.get('pieces'),list):
        raise ValueError('Unsupported personal library index; choose another folder')
    return data


def write_index(folder,data):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    path=folder/'index.json';pending=folder/'index.json.tmp'
    pending.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    pending.replace(path)


def saved_entries(folder):
    result=[]
    for item in read_index(folder)['pieces']:
        path=catalog.inside(folder,item['file'])
        preview=catalog.inside(folder,item['preview'])
        result.append(dict(item,id='saved:'+item['key'],kind='SAVED',blend=str(path),preview=str(preview),
                           level='My pieces',purpose=item.get('purpose','landmark'),available=path.is_file(),
                           description=item.get('description','Saved independent variant'),lesson='finder',
                           workflow='Appends an independent copy, including its saved guides and assembly.'))
    return result


def node_object_dependencies(group,seen=None):
    seen=set() if seen is None else seen
    if group in seen:return False
    seen.add(group)
    for node in group.nodes:
        if any(isinstance(getattr(socket,'default_value',None),(bpy.types.Object,bpy.types.Collection)) for socket in node.inputs):
            return True
        nested=getattr(node,'node_tree',None)
        if nested and node_object_dependencies(nested,seen):return True
    return False


def _assembly_root(ob):
    """The root of a starter assembly from an older file (the starter pieces are retired), walking up the parents."""
    while ob is not None:
        if ob.get('ps1_starter_root'):
            return ob
        ob = ob.parent
    return None


def source_members(context):
    objects=set(context.selected_objects)
    for ob in list(objects):
        root=_assembly_root(ob)
        if root:objects.update([root,*root.children_recursive])
    pending=list(objects)
    while pending:
        ob=pending.pop()
        dependencies=set(ob.children)
        dependencies.update(x for x in contract.recorded_sources(ob) if x is not None)
        water=contract.water_of(ob)          # a ground's water surface: it was left out of the saved piece
        if water is not None:dependencies.add(water)
        for owner in [*ob.modifiers,*ob.constraints]:
            for prop in owner.bl_rna.properties:
                if prop.type=='POINTER':
                    value=getattr(owner,prop.identifier,None)
                    if isinstance(value,bpy.types.Object):dependencies.add(value)
            if isinstance(owner,bpy.types.NodesModifier):
                sockets=owner.node_group.interface.items_tree if owner.node_group else []
                for socket in sockets:
                    if socket.item_type!='SOCKET' or socket.in_out!='INPUT' or socket.socket_type not in {'NodeSocketObject','NodeSocketCollection'}:continue
                    value=gn_get(owner,socket.identifier)
                    if isinstance(value,bpy.types.Object):dependencies.add(value)
                    if isinstance(value,bpy.types.Collection):
                        raise ValueError('This modifier uses another collection. Convert a duplicate to Mesh before saving it.')
                if owner.node_group:
                    # Object Info defaults are shared by a node group. Refuse external links
                    # instead of saving a variant whose dependencies remain in another scene.
                    if node_object_dependencies(owner.node_group):
                        raise ValueError('This node group references an object or collection. Convert a duplicate to Mesh before saving it.')
        for dependency in dependencies-objects:
            if dependency.name not in context.view_layer.objects:
                raise ValueError('A required source is outside this view layer; include it before saving')
            objects.add(dependency);pending.append(dependency)
    return objects


def fresh_identity(objects):
    """Remap the saved assembly as a group; no ID can resolve back to an earlier placement."""
    names={ob.get('ps1_finder_original_name',ob.name):ob.name for ob in objects}
    uids = {}
    for ob in objects:
        if uid := ob.get('ps1_uid'):
            original_name = ob.get('ps1_finder_original_name', ob.name)
            uids.setdefault(uid, {})[original_name] = uuid.uuid4().hex
    for ob in objects:
        if uid := ob.get('ps1_uid'):
            original_name = ob.get('ps1_finder_original_name', ob.name)
            ob['ps1_uid'] = uids[uid][original_name]
        for key in identity.KEYS:
            if ob.get(key):
                if key!='ps1_uid':ob[key]=uuid.uuid4().hex
                identity.claim(ob,key)
        source_names = json.loads(ob.get('ps1_sources') or '[]')
        if ob.get('ps1_sources'):
            ob['ps1_sources'] = json.dumps([names.get(name, name) for name in source_names])
        if ob.get('ps1_source_uids'):
            source_uids = json.loads(ob['ps1_source_uids'])
            for i, uid in enumerate(source_uids):
                matches = uids.get(uid, {})
                if len(matches) == 1:
                    source_uids[i] = next(iter(matches.values()))
                elif i < len(source_names):
                    # Shift+D can copy the source ID. The recorded name distinguishes the two saved guides.
                    source_uids[i] = matches.get(source_names[i], uid)
            ob['ps1_source_uids'] = json.dumps(source_uids)
        for key in ('ps1_previous','ps1_next','ps1_previous_piece','ps1_finder_original_name'):
            if key in ob:del ob[key]
        for key in ('ps1_workshop_previous','ps1_workshop_next'):
            if hasattr(ob,key):setattr(ob,key,None)


def save(context,folder,label,tags,tile):
    folder=Path(folder).resolve()
    # Never mix personal data into an installed extension or its shipped libraries.
    if folder==catalog.ROOT or catalog.ROOT in folder.parents:
        raise ValueError('Choose a personal folder outside the installed add-on')
    index=read_index(folder)
    originals=source_members(context)
    if not originals:raise ValueError('Nothing to save: select the mesh or curve objects that make up the piece')
    lo,hi=finder_preview.bounds(context,originals)
    active=context.active_object
    root=_assembly_root(active) or active
    if root not in originals:root=None      # an active object left out of the piece placed it far off
    origin=root.matrix_world.translation.copy() if root else (lo+hi)/2
    if root and root.get('ps1_finder_anchor') is not None:
        origin=root.matrix_world @ Vector(root['ps1_finder_anchor'])
    key=uuid.uuid4().hex
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/(key+'.blend');preview=folder/(key+'.png')
    collection=bpy.data.collections.new(label)
    copies={};data=[]
    try:
        for ob in originals:
            copied=ob.copy();copies[ob]=copied
            if ob.data is not None:
                copied.data=ob.data.copy();data.append(copied.data)
            copied['ps1_finder_original_name']=ob.name
            copied['ps1_finder_hidden']=ob.hide_get()
            collection.objects.link(copied)
        for ob,copied in copies.items():
            copied.parent=copies.get(ob.parent)
            copied.matrix_world=ob.matrix_world.copy()
            # an object kept in a custom property (a ground's water, the water's ground) is the saved copy, or
            # nothing: the original it named was written into the library too, and came back with the piece as an
            # object in no scene
            for prop in list(copied.keys()):
                value=copied.get(prop)
                if isinstance(value,bpy.types.Object):
                    if value in copies:copied[prop]=copies[value]
                    else:del copied[prop]
            for owner in [*copied.modifiers,*copied.constraints]:
                for prop in owner.bl_rna.properties:
                    if prop.type=='POINTER' and not prop.is_readonly:
                        value=getattr(owner,prop.identifier,None)
                        if isinstance(value,bpy.types.Object) and value in copies:setattr(owner,prop.identifier,copies[value])
                if isinstance(owner,bpy.types.NodesModifier):
                    sockets=owner.node_group.interface.items_tree if owner.node_group else []
                    for socket in sockets:
                        if socket.item_type!='SOCKET' or socket.in_out!='INPUT' or socket.socket_type not in {'NodeSocketObject','NodeSocketCollection'}:continue
                        value=gn_get(owner,socket.identifier)
                        if isinstance(value,bpy.types.Object) and value in copies:gn_set(owner,socket.identifier,copies[value])
            # Pointer properties on PS1 settings (e.g. joined-bridge source) must
            # refer only to the saved group, never pull in a whole external level.
            for prop in copied.bl_rna.properties:
                if prop.identifier.startswith('ps1_') and prop.type=='POINTER':
                    group=getattr(copied,prop.identifier,None)
                    if isinstance(group,bpy.types.PropertyGroup):
                        for field in group.bl_rna.properties:
                            if field.type=='POINTER' and not field.is_readonly:
                                value=getattr(group,field.identifier,None)
                                if isinstance(value,bpy.types.Object):setattr(group,field.identifier,copies.get(value))
        collection.asset_mark()
        collection.asset_data.description='Saved PS1 variant. Append with Find & Create for independent geometry.'
        for tag in ('PS1','My pieces',*tags.split(',')):
            if tag.strip():collection.asset_data.tags.new(tag.strip())
        collection.instance_offset=origin
        collection['ps1_finder_active']=root.name if root in copies else next(iter(copies)).name
        finder_preview.render(context,list(originals),preview)
        with context.temp_override(id=collection):
            bpy.ops.ed.lib_id_load_custom_preview(filepath=str(preview))
        bpy.data.libraries.write(str(path),{collection},path_remap='ABSOLUTE',fake_user=True,compress=True)
        item=dict(key=key,label=label,tags=tags,file=path.name,preview=preview.name,collection=collection.name,
                  origin=list(origin),tile=tile,dimensions=[float(v/tile) for v in hi-lo],purpose='landmark')
        index['pieces'].append(item)
        write_index(folder,index)
        return item
    except Exception:
        # These UUID paths were created by this operation and never overwrite a user file.
        for p in (path,preview):
            if p.exists():p.unlink()
        raise
    finally:
        bpy.data.collections.remove(collection)
        for copied in copies.values():bpy.data.objects.remove(copied,do_unlink=True)
        bpy.data.batch_remove(ids=[block for block in data if block.users==0])



def untextured_material():
    """The same neutral grey used by newly generated pieces."""
    from . import ensure_preview_material
    mat=ensure_preview_material('Tint','PS1')
    mat['ps1_untextured']=True
    return mat


def giga_material(entry):
    """The shared Giga Atlas material: reused when already in the file, otherwise appended from the piece's library."""
    name=entry.get('giga_material','Spyro Giga Atlas')
    for mat in bpy.data.materials:
        if mat.get('ps1_giga_atlas') and (mat.name==name or mat.name.startswith(name+'.')):return mat
    from . import node_cache
    before=node_cache.snapshot()
    with bpy.data.libraries.load(entry['blend'],link=False) as (source,target):
        if name not in source.materials:return None
        target.materials=[name]
    mat=target.materials[0]
    if mat is not None:
        found=mat.name
        node_cache.unlink_appended(before)
        mat=bpy.data.materials[found]
    if mat is not None:mat.use_fake_user=False      # the library keeps it with a fake user; here the pieces use it
    return mat


def pack_material(context,entry):
    """The atlas a setpieces pack came with, as one Spyro Atlas Material every piece of the pack shares; None when the
    pack has no atlas."""
    path=entry.get('atlas')
    if not path or not Path(path).is_file():return None
    from . import spyro_material
    st=context.scene.ps1_settings
    image=bpy.data.images.load(path,check_existing=True)
    return spyro_material.atlas_material_for(image,attr=st.colour_attr,double=st.encoding=='PS1')


def shares_layout(mat):
    """Whether a material's picture has the tiles a setpiece is mapped to: the Giga Atlas's 64 x 128. A material with
    no picture has nothing to clash with."""
    from . import spyro_material
    image=spyro_material.atlas_image(mat)
    return image is None or not image.size[0] or spyro_material.atlas_grid(image)==(64,128)


def drop_unused(known):
    """Remove the materials, node groups and images this add brought in that nothing uses any more (the level atlas
    of a piece added on the Giga Atlas or untextured). Data that was in the file before is never touched."""
    for collection in (bpy.data.materials,bpy.data.node_groups,bpy.data.images):
        unused=[block for block in collection if block not in known and block.users==0]
        if unused:bpy.data.batch_remove(ids=unused)


def share_level_material(mesh):
    """Pieces from one level share its atlas material: the corpus marks each level material with 'ps1_level_atlas',
    and a slot whose mark an earlier piece already brought in uses that material instead of a second copy."""
    for i,mat in enumerate(mesh.materials):
        key=mat.get('ps1_level_atlas') if mat else None
        first=next((m for m in bpy.data.materials if m!=mat and m.get('ps1_level_atlas')==key),None) if key else None
        if first is not None:mesh.materials[i]=first


def apply_texture(ob,entry,mode):
    """Texture an added level piece: 'GIGA' (shared Giga Atlas, GigaUV), 'LEVEL' (its level atlas, shared with
    earlier pieces from that level) or 'NONE'. A piece without a complete Giga Atlas copy keeps its level atlas.
    Returns the mode used."""
    mesh=ob.data;colours=mesh.color_attributes
    if 'Tint' in colours:            # level materials read the default colour attribute: without one they render black
        if not colours.default_color_name:colours.default_color_name='Tint'
        if not colours.active_color_name:colours.active_color_name='Tint'
    mat=None
    uv=mesh.uv_layers.get(entry.get('giga_uv','GigaUV'))
    if mode!='LEVEL' and entry.get('giga') and uv is not None:     # in grey too: an atlas chosen later then fits
        uv.active=True;uv.active_render=True
    if mode=='GIGA':
        from . import ensure_preview_material
        st=bpy.context.scene.ps1_settings
        mat=st.atlas_material
        if mat is None or not shares_layout(mat):
            own=pack_material(bpy.context,entry)
            if own is not None and mat is not None:
                NOTES.append(f'It uses the atlas it came with: {mat.name} has a different layout')
            mat=own or mat or ensure_preview_material(st.colour_attr,st.encoding)
    elif mode=='NONE':mat=untextured_material()
    if mat is None:
        share_level_material(mesh);return 'LEVEL'
    mesh.materials.clear();mesh.materials.append(mat)
    if mesh.polygons:mesh.polygons.foreach_set('material_index',[0]*len(mesh.polygons))
    mesh.update()
    return mode


def neutral_tint(ob):
    """Set an appended level piece's Tint to neutral, the level files' unshaded value: byte 128, or 0.5 in a file that
    keeps a float Tint."""
    from . import tint_kind
    mesh=ob.data
    attribute=mesh.color_attributes.get('Tint') if ob.type=='MESH' else None
    if attribute is not None:tint_kind.fill(attribute,.5);mesh.update()


NOTES=[]          # what the last append changed on its own, for the Finder's report


def append(context,item,point,tile):
    NOTES.clear()
    path=Path(item['blend'])
    if not path.is_absolute():path=catalog.ROOT/path
    if not path.is_file():raise ValueError('The library file is missing. Restore it or refresh the finder.')
    if item['kind']=='SAVED':
        with bpy.data.libraries.load(str(path),link=False) as (source,target):
            if item['collection'] not in source.collections:raise ValueError('The saved collection is missing')
            target.collections=[item['collection']]
        collection=target.collections[0];context.scene.collection.children.link(collection)
        context.view_layer.update()
        objects=list(collection.all_objects)
        # The stored active name can acquire a suffix when appended into the same scene.
        active=next((ob for ob in objects if ob.get('ps1_finder_original_name')==collection.get('ps1_finder_active')),None)
        roots=[ob for ob in objects if ob.parent not in objects]
        ratio=tile/item['tile'];shift=Vector(point)-Vector(item['origin'])*ratio
        for ob in roots:
            ob.matrix_world=Matrix.Translation(shift)@Matrix.Scale(ratio,4)@ob.matrix_world
        fresh_identity(objects)
        # a scene with a Level Plan of its own keeps it: the piece's areas and route joined it, and Build Plan
        # walked from the scene's last area into the piece's. Into a scene with none, they are its plan
        own=[ob for ob in context.scene.objects if ob not in objects and (ob.get('ps1_plan_area') or ob.get('ps1_plan_route'))]
        guides=[ob for ob in objects if ob.get('ps1_plan_area') or ob.get('ps1_plan_route')]
        if own and guides:
            for ob in guides:
                for key in ('ps1_plan_area','ps1_plan_route'):
                    if key in ob:del ob[key]
            NOTES.append(f"Its {len(guides)} plan guide{'s' if len(guides)!=1 else ''} stay plain curves: this scene "
                         "has a Level Plan of its own")
        active=active or next((ob for ob in objects if ob.get('ps1_starter_root')),None) or roots[0]
        collection.asset_clear()
    else:
        from . import node_cache
        before=node_cache.snapshot()
        with bpy.data.libraries.load(str(path),link=False) as (source,target):
            if item['asset'] not in source.objects:raise ValueError('The requested object is missing from its library')
            target.objects=[item['asset']]
        name=target.objects[0].name
        # no link to the add-on's file, or a setpieces pack's, is saved with the level
        node_cache.unlink_appended(before,also=[path] if item.get('pack') else ())
        active=bpy.data.objects[name];context.collection.objects.link(active);objects=[active]
        if item['kind'] == 'LIVE':
            from . import node_cache, ensure_preview_material
            st = context.scene.ps1_settings
            for mod in active.modifiers:
                if mod.type == 'NODES':
                    node_cache.use_asset_atlas(mod, st.atlas_material or ensure_preview_material(st.colour_attr, st.encoding))
        context.view_layer.update()
        if active.parent is not None:   # each write of parent or hide_viewport, even of the value it has, makes
            world=active.matrix_world.copy()   # Blender rebuild the whole file's relations (about 0.14 s at 1,700 objects)
            active.parent=None
            active.matrix_world=world
        ratio=tile/item.get('source_units',2.048)
        active.matrix_world=Matrix.Scale(ratio,4)@active.matrix_world
        if item.get('id') == 'room:high_pass':
            active['ps1_piece_tile'] = tile
        if item['kind'] in {'REFERENCE','STATIC'}:
            lo,hi=finder_preview.bounds(context,objects)
            active.matrix_world.translation+=Vector(point)-Vector(((lo.x+hi.x)/2,(lo.y+hi.y)/2,lo.z))
            active['ps1_finder_anchor']=list(active.matrix_world.inverted() @ Vector(point))
        else:active.matrix_world.translation=point
        active.asset_clear()
    for ob in objects:
        if ob.hide_viewport:ob.hide_viewport=False
        hidden=bool(ob.get('ps1_finder_hidden',False)) and ob!=active
        ob.hide_set(hidden);ob.select_set(not hidden)
        if 'ps1_finder_hidden' in ob:del ob['ps1_finder_hidden']
        if ob.data:ob.data.update_tag()
        ob.update_tag(refresh={'DATA'})
    from .live_refresh import tidy_ui
    tidy_ui()                                       # no Manage panel on the pieces' modifiers, water click-through
    context.view_layer.objects.active=active
    context.view_layer.update()
    return active
