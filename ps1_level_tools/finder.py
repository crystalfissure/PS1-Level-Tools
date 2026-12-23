# SPDX-License-Identifier: GPL-3.0-or-later
"""One visual entry point for shipped pieces, outlines and user-owned geometry."""
import json
from pathlib import Path
import bpy
import math
from bpy.props import BoolProperty,EnumProperty,FloatProperty,IntProperty,PointerProperty,StringProperty
from mathutils import Matrix,Vector
from . import finder_catalog as catalog,finder_library as library,finder_packs as packs,finder_preview,tint_kind
from .build_session import BuildSession
from .package import core

_cache_key=None
_entries=[]
_error=''
_previews=None
_enum_cache={}
_previous_enum_cache={}
_numbers={'NONE':0}


def paths(context):
    prefs=core().preferences(context)
    state=context.window_manager.ps1_finder
    personal=state.library_override or (getattr(prefs,'finder_library_dir','') if prefs else '')
    personal=personal or str(Path(bpy.utils.user_resource('DATAFILES'))/'PS1 My Pieces')
    corpus=state.corpus_override or (getattr(prefs,'finder_corpus_dir','') if prefs else '')
    return Path(bpy.path.abspath(personal)).resolve(),Path(bpy.path.abspath(corpus)).resolve() if corpus else None


def invalidate():
    global _cache_key
    _cache_key=None
    _index[0]=None


def _reset_gallery():
    """Refresh metadata and thumbnails together, retaining the outgoing enum strings."""
    global _previews,_enum_cache,_previous_enum_cache
    # Blender's dynamic enums borrow their strings. Keep one outgoing generation
    # alive while callbacks replace it, without accumulating every prior catalog.
    _previous_enum_cache=_enum_cache
    _enum_cache={}
    if _previews is not None:
        from bpy.utils import previews as preview_api
        preview_api.remove(_previews)
        _previews=None


def entries(context):
    global _cache_key,_entries,_error
    folder,corpus=paths(context);store=packs.folder(context)
    key=(str(folder),str(corpus),packs.signature(store))
    if key!=_cache_key:
        result=catalog.builtin_entries();errors=[]
        try:result.extend(library.saved_entries(folder))
        except (OSError,ValueError,KeyError,TypeError) as exc:errors.append('My pieces: '+str(exc))
        found,problems=packs.entries(store)
        result.extend(found);errors.extend('Setpieces: '+text for text in problems)
        if corpus:
            roster=(corpus/'kit/geometry_roster.json').is_file();static=(corpus/catalog.STATIC_MANIFEST).is_file()
            if roster:
                try:result.extend(catalog.corpus_entries(corpus,folder/'reference-previews'))
                except (OSError,ValueError,KeyError,TypeError) as exc:errors.append('Local references: '+str(exc))
            if static:
                try:result.extend(catalog.static_entries(corpus))
                except (OSError,ValueError,KeyError,TypeError) as exc:errors.append('Level pieces: '+str(exc))
            if not roster and not static:
                errors.append('Local corpus: no kit/geometry_roster.json or '+catalog.STATIC_MANIFEST+' in '+str(corpus))
        # IDs can be identical in different libraries while labels and pictures
        # differ. Refresh also reloads a thumbnail replaced at the same path.
        _reset_gallery()
        _entries=result;_error=' · '.join(errors);_cache_key=key
    return _entries


_index=[None,None]     # (index.json's path, modification time, size and inode), what it holds


def index(context):
    """The personal library's index.json (favorites, recent, saved pieces). The panel reads it on every redraw, so
    it is read from disk again only when the file changes (a write replaces it with a new file). Do not change
    what this returns."""
    try:
        folder=paths(context)[0];path=Path(folder)/'index.json'
        try:
            st=path.stat();key=(str(path),st.st_mtime_ns,st.st_size,st.st_ino)
        except OSError:key=(str(path),None)
        if _index[0]!=key:
            _index[1]=library.read_index(folder);_index[0]=key
        return _index[1]
    except (OSError,ValueError,TypeError):return {'favorites':[],'recent':[],'pieces':[]}


def filtered(context,state=None):
    state=state or context.window_manager.ps1_finder
    data=index(context) if state.favorites_only or state.recent_only else {}
    result=[e for e in entries(context) if catalog.matches(e,state.query,state.kind,state.purpose,state.size,state.level,
                                                          tags=state.tags)
            and (not state.favorites_only or e['id'] in data.get('favorites',[]))
            and (not state.recent_only or e['id'] in data.get('recent',[]))]
    if state.recent_only:
        result.sort(key=lambda e:data['recent'].index(e['id']))
    return result


def icon(entry):
    global _previews
    path=Path(entry.get('preview',''))
    from bpy.utils import previews as preview_api
    if _previews is None:_previews=preview_api.new()
    key=str(path)
    if key not in _previews:
        if not path.is_file():return 0
        try:_previews.load(key,key,'IMAGE')
        except (OSError,RuntimeError):return 0
    return _previews[key].icon_id


def enum_items(self,context):
    context=context or bpy.context
    rows=filtered(context,self)
    key=tuple(e['id'] for e in rows)
    if key not in _enum_cache:
        values=[]
        for entry in rows:
            ident=entry['id']
            if ident not in _numbers:_numbers[ident]=len(_numbers)
            values.append((ident,entry['label'],entry['description'],icon(entry),_numbers[ident]))
        _enum_cache[key]=values or [('NONE','No matching pieces','Clear a filter or try another word',0,0)]
    return _enum_cache[key]


def level_names(self,context,text):
    """The levels the pieces in the gallery come from, for the Source level field."""
    names={e.get('level','') for e in entries(context or bpy.context)}-{''}
    return [name for name in names if text.casefold() in name.casefold()]


def update_filter(self,context):
    rows=filtered(context,self)
    self.choice=rows[0]['id'] if rows else 'NONE'


def current(context,rows=None):
    state=context.window_manager.ps1_finder
    rows=filtered(context,state) if rows is None else rows
    if not rows:return None
    choice=state.choice  # resolving the dynamic enum can run the catalogue filter
    return next((e for e in rows if e['id']==choice),rows[0])


class PS1_FinderSettings(bpy.types.PropertyGroup):
    query:StringProperty(name='Search',description='Search names, tags, shapes, uses and source levels',update=update_filter,options={'SKIP_SAVE'})
    kind:EnumProperty(name='Collection',items=catalog.KINDS,update=update_filter)
    purpose:EnumProperty(name='Purpose',items=catalog.PURPOSES,update=update_filter)
    size:EnumProperty(name='Footprint size',items=[('ALL','Any size',''),('SMALL','Small: up to 4 tiles',''),
                       ('MEDIUM','Medium: 4–12 tiles',''),('LARGE','Large: over 12 tiles','')],update=update_filter)
    level:StringProperty(name='Source level',description='Filter by source level or My pieces. Click to pick a level that has pieces',
                         update=update_filter,search=level_names,search_options={'SORT','SUGGESTION'})
    tags:StringProperty(name='Tags',description='Match every word against the piece tags',update=update_filter,options={'SKIP_SAVE'})
    choice:EnumProperty(name='Piece',items=enum_items,default=1)
    favorites_only:BoolProperty(name='Favourites',update=update_filter)
    recent_only:BoolProperty(name='Recent',update=update_filter)
    show_filters:BoolProperty(name='More filters',default=False)
    show_library:BoolProperty(name='My library & references',default=False)
    neutral_tint:BoolProperty(name='Neutral Tint',default=False,
                              description='Add level pieces lit evenly, without the shading baked into the level: '
                                          'their Tint is set to the level files\' unshaded value')
    texture:EnumProperty(name='Legacy Texture',default='GIGA',options={'HIDDEN'},items=[
        ('GIGA','Giga Atlas','The same pictures in the shared Spyro Giga Texture Atlas: one material for every piece'),
        ('LEVEL','Level Atlas','The level\'s own atlas, as in the level file'),
        ('NONE','Untextured','No texture: grey shaded by the piece\'s Tint')],
        description='Texture for level pieces you add')
    shared_texture:EnumProperty(name='Material',default='GIGA',items=[
        ('GIGA','Scene Atlas','Use the scene Atlas Material. With none chosen, a setpiece uses the atlas it came with, or neutral grey'),
        ('NONE','Greybox','Use the shared neutral grey material')],
        description='Material for added level pieces')
    # Test/session overrides do not change saved preferences.
    library_override:StringProperty(subtype='DIR_PATH',options={'HIDDEN','SKIP_SAVE'})
    corpus_override:StringProperty(subtype='DIR_PATH',options={'HIDDEN','SKIP_SAVE'})
    packs_override:StringProperty(subtype='DIR_PATH',options={'HIDDEN','SKIP_SAVE'})


def remember(context,ident):
    folder,_=paths(context);data=library.read_index(folder)
    data['recent']=[ident]+[x for x in data.get('recent',[]) if x!=ident][:23]
    library.write_index(folder,data)


# Constructors that fit what is selected in Edit Mode themselves (Add Live Room / Hall: Fit the Selection takes the
# selected faces or edge loop as the room's plan). At Selection runs them in Edit Mode, on the selection, instead of
# at a point worked out from it; the others only take a point there, which the Finder works out (and turns) itself.
# Plant Grove plants over the selected faces itself (and attaches every copy); round the selection's middle it would
# stand trees off the faces and attach only one
FITS_SELECTION={'ps1.live_room_add','ps1.grove_add'}


# Find & Create pieces that stand on a floor and can be welded into it by Bake and Join when placed on its faces
# (Bake and Join lets the floor stand in for what of them lies on or under it: live_from_edges._stand_in). Not: rooms
# (Live Room on the Faces fits and welds one), pieces that hang or float (islands, waterfalls, a cave's guide), pieces
# led along edges (bridges, stairs, cliff walks, stepping stones, the stepped walk: their from-edges tools attach
# them), and the Boundary Court, a free-standing platform with its own perimeter and floor.
# Arch Arcade stays for its Doorway; an arcade on level ground is refused as all floor.
STANDING={'arch_arcade','cave_mouth','colossus_court','crystal_cluster','radial_pavilion','crater_volcano','live_tower',
          'live_pedestal','battlement','fence'}


def stands_on_floor(entry,ob):
    """Whether Bake and Join should weld this newly placed piece into the floor it was placed on."""
    return ob is not None and ob.get('ps1_live_asset') in STANDING


def fits_selection(context,entry):
    """Whether At Selection hands this entry the Edit Mode selection to fit (rather than a point and a turn)."""
    if context.mode!='EDIT_MESH' or entry.get('blend') or entry.get('op') not in FITS_SELECTION:return False
    if entry.get('op')=='ps1.grove_add':
        # the grove plants over selected faces; with only edges or vertices selected it goes round their middle
        import bmesh
        return any(f.select for f in bmesh.from_edit_mesh(context.edit_object.data).faces)
    return True


def patch_inside_floor(context):
    """Whether the selected faces of the mesh in Edit Mode are a patch of a bigger floor: an edge round them has an
    unselected face on its other side."""
    import bmesh
    ob=context.edit_object
    if ob is None or ob.type!='MESH':return False
    bm=bmesh.from_edit_mesh(ob.data)
    return any(f.select and any(not g.select for e in f.edges for g in e.link_faces) for f in bm.faces)


def place(context,entry,point,fit=False):
    """Append or call the existing constructor; never consume the current selection. `fit`: call it in Edit Mode on
    the selection (see FITS_SELECTION), leaving the mode, the selection and the cursor to it."""
    if fit:
        module,name=entry['op'].split('.')
        result=getattr(getattr(bpy.ops,module),name)('EXEC_DEFAULT',**entry.get('kwargs',{}))
        if result!={'FINISHED'}:raise ValueError('This piece could not be fitted to the selection; the message from its own '
                                                 'tool (in the Info editor) says why')
        return context.active_object
    if context.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    for ob in list(context.selected_objects):ob.select_set(False)
    context.view_layer.objects.active=None
    context.scene.cursor.location=point
    if entry.get('blend'):
        known={*bpy.data.materials,*bpy.data.node_groups,*bpy.data.images}
        ob=library.append(context,entry,point,core().tile_size(context))
        if entry['kind']=='STATIC':
            state=context.window_manager.ps1_finder
            # level pieces store a byte Tint; a file that keeps a float one would show it at half its brightness
            tint_kind.conform(ob.data,scene=context.scene)
            library.apply_texture(ob,entry,state.shared_texture);library.drop_unused(known)
            if state.neutral_tint:library.neutral_tint(ob)
        return ob
    module,name=entry['op'].split('.')
    result=getattr(getattr(bpy.ops,module),name)('EXEC_DEFAULT',**entry.get('kwargs',{}))
    if result!={'FINISHED'}:raise ValueError('This piece could not be created here; the message from its own tool (in the '
                                             'Info editor) says why')
    return context.active_object


class PS1_OT_finder_add(bpy.types.Operator):
    """Add an independent piece at the cursor, or at the active origin / selected mesh elements. At Selection in
Edit Mode turns the piece to the selection: square to the selected faces, or leading out from the faces a
selected edge run borders (off a ledge, out from a wall)"""
    bl_idname='ps1.finder_add';bl_label='Add Piece';bl_options={'REGISTER','UNDO'}
    entry_id:StringProperty(options={'HIDDEN'})
    walkway_width:IntProperty(name='Walkway Width (cells)', default=3, min=2, max=4, options={'SKIP_SAVE'},
                              description='Width around the centre, limited by the plan')
    island_shift:IntProperty(name='Island Shift (cells)', default=0, min=-1, max=1, options={'SKIP_SAVE'},
                             description='Shift by a cell while retaining a two-cell route on each side')
    chamber_offset:IntProperty(name='Chamber Offset (tiles)', default=3, min=2, max=4, options={'SKIP_SAVE'},
                               description='Move the middle chamber sideways between the end rooms')
    mirror_plan:BoolProperty(name='Mirror Plan', default=False, options={'SKIP_SAVE'},
                             description='Switch the bend or secret chamber to the left')
    basin_depth:FloatProperty(name='Basin Depth (tiles)', default=.75, min=0., max=.8, options={'SKIP_SAVE'},
                              description='Lower the centre of the room. Zero gives a flat floor')
    placement_note:StringProperty(options={'HIDDEN','SKIP_SAVE'})
    at_selection:BoolProperty(name='At Selection',default=False,options={'SKIP_SAVE'}, description="Place the piece on the selected faces or edges instead of at the 3D cursor")
    align:BoolProperty(name='Turn to the Selection',default=True,
                       description='Turn the piece to line up with the selected faces, or to lead out from the '
                                   'selected edges (its front, +Y, away from the faces they border). Off: square to the world')
    turn:FloatProperty(name='Extra Turn',subtype='ANGLE',default=0.0,min=-2*math.pi,max=2*math.pi,
                       description='Turn the piece further about the point it was added at (90 degree steps keep it on the grid)')
    lift:FloatProperty(name='Lift (tiles)',default=0.0,min=-50.0,max=50.0,
                       description='Raise (or sink) the piece from the selection')

    @classmethod
    def poll(cls,context):
        if context.mode in {'OBJECT','EDIT_MESH'}:return True
        cls.poll_message_set('Works in Object Mode or mesh Edit Mode: switch with the mode menu at the top left of the viewport')
        return False

    def draw(self,context):
        lay=self.layout
        if not self.placement_note and self.entry_id.startswith('room:'):
            from .live_room import LAYOUT_FIELDS
            for field in LAYOUT_FIELDS.get(self.entry_id[5:].upper(), ()):
                lay.prop(self,field)
        if self.at_selection and self.placement_note:
            from .planner import _wrapped_labels
            _wrapped_labels(lay,self.placement_note)
        elif self.at_selection:
            lay.prop(self,'align');lay.prop(self,'turn');lay.prop(self,'lift')

    def execute(self,context):
        entry=next((e for e in entries(context) if e['id']==self.entry_id),None) if self.entry_id else current(context)
        if not entry:
            self.report({'WARNING'},'No piece is chosen. Click a piece in the Find & Create gallery first');return {'CANCELLED'}
        point=context.scene.cursor.location.copy()
        angle=0.0;used=None;joins=''
        if self.at_selection:
            if context.mode=='EDIT_MESH':
                import bmesh
                from .edit_place import placement
                ob=context.edit_object
                result=placement(bmesh.from_edit_mesh(ob.data),ob.matrix_world)
                if not result:
                    self.report({'WARNING'},'Nothing is selected on the mesh. Select the faces, edges or vertices to add the piece at, '
                                             'or untick At Selection')
                    return {'CANCELLED'}
                point,heading,used=result
                if used=='edges':heading-=math.pi/2     # pieces lead along their +Y (bridges, walks, the jetty)
                angle=heading if self.align else 0.0
            elif context.active_object:point=context.active_object.matrix_world.translation.copy()
            else:
                self.report({'WARNING'},'Nothing is selected to add the piece at. Select an object, or untick At Selection to add '
                                         'it at the 3D cursor')
                return {'CANCELLED'}
            angle=math.atan2(math.sin(angle+self.turn),math.cos(angle+self.turn))     # -180..180: no needless full turns
            tile=core().tile_size(context)
            if context.mode=='EDIT_MESH':
                from .edit_common import tile_of
                tile=tile_of(context,context.edit_object)          # Lift is in this mesh's tiles
            point=point+Vector((0.0,0.0,self.lift*tile))
        editing=context.edit_object if context.mode=='EDIT_MESH' else None
        self.placement_note=''
        fit=self.at_selection and fits_selection(context,entry)
        if entry.get('op')=='ps1.live_room_add' and not fit:
            from .live_room import LAYOUT_FIELDS
            options=entry.get('kwargs',{})
            fields=LAYOUT_FIELDS.get(options.get('preset'),())
            if fields:
                # Never mutate the shared catalogue or the next click will inherit this layout.
                entry=dict(entry,kwargs={**options,**{key:getattr(self,key) for key in fields}})
        if fit:angle=0.0                    # fitted on the selection as it lies: no turn, no lift
        cursor=context.scene.cursor.location.copy()
        # a room fitted on a patch of a bigger floor: the floor carries on past its walls, which then need an outside
        # face (Outer Skin) for Bake and Join to stand the room in the floor (live_room.join_problem)
        inside=fit and entry.get('op')=='ps1.live_room_add' and patch_inside_floor(context)
        try:
            with BuildSession(context) as build:
                try:ob=place(context,entry,point,fit)
                finally:
                    if self.at_selection:context.scene.cursor.location=cursor     # placing on the selection leaves the cursor alone
                if ob is None:raise ValueError('The constructor produced no active piece')
                if abs(angle)>1e-9:
                    # about the point it was added at, whatever its rotation mode; parented parts follow
                    ob.matrix_world=(Matrix.Translation(point)@Matrix.Rotation(angle,4,'Z')
                                     @Matrix.Translation(-point)@ob.matrix_world)
                ob['ps1_finder_entry']=entry['id']
                from .live_from_edges import ATTACH, STAND_IN
                if fit:
                    self.placement_note='Fitted to selection. Use Add at Cursor for the original layout'
                    if entry.get('op')=='ps1.live_room_add' and ob.get(ATTACH) != editing:
                        self.placement_note='Centred on selection. Select connected floor faces to fit the walls'
                        inside=False
                        fit=False
                        joins+=' '+self.placement_note+'.'
                if inside and ob.get('ps1_live_asset')=='live_room':
                    from . import live_room
                    if not live_room.has_skin(ob) and live_room.set_skin(ob,True):
                        joins+=(' Outer Skin is on: the floor carries on past its walls, so they need an outside face'
                                ' for Bake and Join to stand the room in it.')
                if editing is not None and used=='faces' and not fit and ob.get(ATTACH) is None and (
                        ob.get('ps1_live_asset')=='revolve_profile' or stands_on_floor(entry,ob)):
                    # standing on that mesh's faces: Bake and Join welds it in, the floor re-cut round a revolve's base;
                    # any other piece stands on the floor, which stands in for its own faces lying flat on it
                    ob[ATTACH]=editing;joins=f' Bake and Join welds it into {editing.name}.'
                    if ob.get('ps1_live_asset')!='revolve_profile':ob[STAND_IN]=True
                build.commit()
        except (ValueError,RuntimeError,OSError,KeyError) as exc:
            if editing is not None and context.mode!='EDIT_MESH':
                core()._activate(context,editing);bpy.ops.object.mode_set(mode='EDIT')     # back where the user was
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        try:remember(context,entry['id'])
        except (OSError,ValueError):self.report({'WARNING'},'Piece added; recent history could not be saved in My Library')
        where=(f' fitted to the selected {used}' if fit else f' on the selected {used}' if used else '')+(
            f', turned {math.degrees(angle):.0f} degrees' if abs(angle)>1e-6 else '')
        notes=''.join(f' {n}.' for n in library.NOTES)
        self.report({'INFO'},entry['label']+' added'+where+'. '+entry['workflow']+joins+notes)
        return {'FINISHED'}


class PS1_OT_finder_favorite(bpy.types.Operator):
    """Keep this piece in the Favourites filter across Blender sessions"""
    bl_idname='ps1.finder_favorite';bl_label='Toggle Favourite'
    def execute(self,context):
        entry=current(context)
        if not entry:return {'CANCELLED'}
        try:
            folder,_=paths(context);data=library.read_index(folder)
            favorites=data.setdefault('favorites',[])
            if entry['id'] in favorites:favorites.remove(entry['id'])
            else:favorites.append(entry['id'])
            library.write_index(folder,data)
            update_filter(context.window_manager.ps1_finder,context)
        except (OSError,ValueError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


class PS1_OT_finder_refresh(bpy.types.Operator):
    """Look for new setpieces, saved pieces and reference files, and reload the gallery"""
    bl_idname='ps1.finder_refresh';bl_label='Refresh Finder'
    def execute(self,context):
        try:new,notes=packs.arrive(context)
        except (OSError,ValueError) as exc:new,notes=[],[str(exc)]
        if not new:invalidate();update_filter(context.window_manager.ps1_finder,context)
        entries(context)
        if notes or _error:self.report({'WARNING'},' · '.join([*notes,*([_error] if _error else [])]))
        elif new:self.report({'INFO'},'Added '+', '.join(packs.summary(p) for p in new))
        return {'FINISHED'}


class PS1_OT_finder_reset(bpy.types.Operator):
    """Clear every discovery filter without changing the scene"""
    bl_idname='ps1.finder_reset';bl_label='Clear Filters'
    def execute(self,context):
        state=context.window_manager.ps1_finder
        state.query=state.level=state.tags='';state.kind=state.purpose=state.size='ALL'
        state.favorites_only=state.recent_only=False
        return {'FINISHED'}


def register_personal(context):
    folder,_=paths(context)
    if not folder.is_dir():return
    libs=context.preferences.filepaths.asset_libraries
    if not any(Path(bpy.path.abspath(lib.path)).resolve()==folder for lib in libs):
        lib=libs.new(name='PS1 My Pieces',directory=str(folder));lib.import_method='APPEND'


class PS1_OT_finder_save(bpy.types.Operator):
    """Save the selected geometry and recorded guides as a reusable independent variant"""
    bl_idname='ps1.finder_save';bl_label='Save Selected to My Pieces'
    label:StringProperty(name='Name',default='My piece',maxlen=100,
                         description="What the piece is called in My Pieces (starts as the active object's name)")
    tags:StringProperty(name='Tags',description='Comma-separated search words: bridge, curved, courtyard')
    @classmethod
    def poll(cls,context):
        if context.mode!='OBJECT':
            cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
            return False
        if not context.selected_objects:
            cls.poll_message_set('Select the objects to save as a piece first')
            return False
        return True
    def invoke(self,context,event):
        self.label=context.active_object.name if context.active_object else 'My piece'
        return context.window_manager.invoke_props_dialog(self,width=430)
    def draw(self,context):
        self.layout.prop(self,'label');self.layout.prop(self,'tags')
        from .planner import _wrapped_labels
        _wrapped_labels(self.layout,'Save folder: '+str(paths(context)[0]))
        _wrapped_labels(self.layout,'Saves a new asset file. Keep external texture images at their current paths.')
    def execute(self,context):
        if not self.label.strip():self.report({'ERROR'},'Give the piece a name');return {'CANCELLED'}
        try:
            item=library.save(context,paths(context)[0],self.label.strip(),self.tags,core().tile_size(context))
            register_personal(context);invalidate()
            state=context.window_manager.ps1_finder
            state.query=state.level=state.tags='';state.favorites_only=state.recent_only=False
            state.purpose=state.size='ALL';state.kind='SAVED';state.choice='saved:'+item['key']
        except (OSError,ValueError,RuntimeError,KeyError) as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        self.report({'INFO'},'Saved '+item['label']+' to My pieces');return {'FINISHED'}


class PS1_OT_finder_reference_previews(bpy.types.Operator):
    """Render missing previews from the configured local reference meshes without changing the source files"""
    bl_idname='ps1.finder_reference_previews';bl_label='Build Missing Reference Previews'
    @classmethod
    def poll(cls,context):
        if context.mode!='OBJECT':
            cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
            return False
        if paths(context)[1] is None:
            cls.poll_message_set('Set the Local Reference Corpus folder first (My library & references, or the add-on Preferences)')
            return False
        return True
    def execute(self,context):
        rows=[e for e in entries(context) if e['kind']=='REFERENCE' and e.get('available')
              and (not Path(e['preview']).is_file() or e.get('measurement')!='measured')]
        measurements_path=paths(context)[0]/'reference-previews/dimensions.json'
        try:measurements=json.loads(measurements_path.read_text(encoding='utf-8'))
        except (OSError,ValueError):measurements={}
        wm=context.window_manager;wm.progress_begin(0,max(1,len(rows)));failures=[]
        try:
            for i,entry in enumerate(rows):
                try:
                    with BuildSession(context):
                        ob=place(context,entry,Vector((0,0,0)))
                        path=Path(entry['preview']);path.parent.mkdir(parents=True,exist_ok=True)
                        dimensions=finder_preview.render(context,[ob],path)
                        measurements[entry['id']]={'dimensions':[x/core().tile_size(context) for x in dimensions]}
                except (RuntimeError,ValueError,OSError) as exc:failures.append(entry['label']+': '+str(exc))
                wm.progress_update(i+1)
        finally:wm.progress_end()
        if rows:
            measurements_path.parent.mkdir(parents=True,exist_ok=True)
            measurements_path.write_text(json.dumps(measurements,indent=2),encoding='utf-8')
        invalidate()
        self.report({'WARNING'} if failures else {'INFO'},f'{len(rows)-len(failures)} reference previews built'+('; '+failures[0] if failures else ''))
        return {'FINISHED'}


def draw(layout,context):
    from .planner import _wrapped_labels
    state=context.window_manager.ps1_finder
    row=layout.row(align=True);row.prop(state,'query',text='',icon='VIEWZOOM');row.operator('ps1.finder_reset',text='',icon='X')
    layout.prop(state,'kind',text='')
    row=layout.row(align=True);row.prop(state,'favorites_only',toggle=True,icon='SOLO_ON');row.prop(state,'recent_only',toggle=True,icon='TIME')
    layout.prop(state,'show_filters',icon='TRIA_DOWN' if state.show_filters else 'TRIA_RIGHT',emboss=False)
    if state.show_filters:
        layout.prop(state,'purpose',text='');layout.prop(state,'size',text='');layout.prop(state,'level')
    if state.show_filters or state.tags:
        layout.prop(state,'tags')
    rows=filtered(context,state)
    layout.label(text=f'{len(rows)} pieces · click preview to browse')
    if rows:
        layout.template_icon_view(state,'choice',show_labels=True,scale=7,scale_popup=5)
        entry=current(context,rows)
        if entry:
            row=layout.row(align=True);row.label(text=entry['label'])
            row.operator('ps1.finder_favorite',text='',icon='SOLO_ON' if entry['id'] in index(context).get('favorites',[]) else 'SOLO_OFF')
            _wrapped_labels(layout,entry['description'])
            dims=entry.get('dimensions')
            if dims:
                suffix='catalog' if entry.get('measurement')=='catalog' else 'saved' if entry['kind']=='SAVED' else 'measured' if entry['kind'] in {'REFERENCE','STATIC'} else 'default'
                layout.label(text=' × '.join(f'{v:.1f}' for v in dims)+f' tiles ({suffix})')
            layout.label(text=entry.get('level',''))
            if state.show_filters or state.tags or entry['kind']=='SAVED':
                tags=str(entry.get('tags') or '').strip()
                if tags:
                    _wrapped_labels(layout,'Tags: '+tags)
            _wrapped_labels(layout,entry['workflow'])
            if entry['kind']=='STATIC':
                layout.row(align=True).prop(state,'shared_texture',expand=True)
                layout.prop(state,'neutral_tint')
                if state.shared_texture=='GIGA' and not entry.get('giga'):
                    _wrapped_labels(layout,'This piece has no complete Giga UV mapping; adjust its UVs for your atlas.')
                if state.shared_texture=='GIGA' and entry.get('atlas') and not context.scene.ps1_settings.atlas_material:
                    layout.operator('ps1.finder_pack_atlas',icon='TEXTURE')
            row=layout.row(align=True);row.enabled=entry.get('available',True)
            op=row.operator('ps1.finder_add',text='Add at Cursor',icon='ADD');op.entry_id=entry['id'];op.at_selection=False
            op=row.operator('ps1.finder_add',text='At Selection',icon='RESTRICT_SELECT_OFF');op.entry_id=entry['id'];op.at_selection=True
            layout.operator('ps1.beginner_open_tutorial',text='How to use this piece',icon='HELP').lesson=entry['lesson']
    elif state.kind!='STATIC' or any(e['kind']=='STATIC' for e in entries(context)):
        _wrapped_labels(layout,'No matches. Clear filters or try bridge, cave, courtyard, stairs or a level name.')
    store=packs.folder(context);ready=[p.name for p in packs.waiting(store)] or [p['name'] for p in packs.unseen(context)]
    if ready:
        box=layout.box();_wrapped_labels(box,ready[0]+' is in the setpieces folder.')
        box.operator('ps1.finder_refresh',text='Show the New Setpieces',icon='IMPORT')
    elif not packs.installed(store)[0]:
        if state.kind=='STATIC':packs.draw_invitation(layout)
        else:packs.draw_buttons(layout)
    row=layout.row(align=True);row.operator('ps1.finder_save',icon='ASSET_MANAGER');row.operator('ps1.finder_refresh',text='',icon='FILE_REFRESH')
    layout.prop(state,'show_library',icon='TRIA_DOWN' if state.show_library else 'TRIA_RIGHT',emboss=False)
    if state.show_library:
        prefs=core().preferences(context)
        have=packs.installed(store)[0]
        if have:
            for pack in have:_wrapped_labels(layout,packs.summary(pack))
            packs.draw_buttons(layout)
        if prefs:
            layout.prop(prefs,'finder_library_dir');layout.prop(prefs,'finder_packs_dir');layout.prop(prefs,'finder_corpus_dir')
        else:
            layout.prop(state,'library_override',text='My Library');layout.prop(state,'corpus_override',text='Local Corpus')
        _wrapped_labels(layout,'Optional corpus: choose the folder containing kit/geometry_roster.json or kit/component-library/finder.json, then Refresh.')
        layout.operator('ps1.finder_reference_previews',icon='RENDER_STILL')
    if _error:_wrapped_labels(layout,_error)


class PS1_OT_find_pieces(bpy.types.Operator):
    """Browse visual previews, search by shape or use, and add or save reusable pieces"""
    bl_idname='ps1.find_pieces';bl_label='Find & Create Pieces'
    def invoke(self,context,event):
        try:_new,notes=packs.arrive(context)        # a setpieces ZIP or folder put there since last time
        except (OSError,ValueError) as exc:notes=[str(exc)]
        if notes:self.report({'WARNING'},' · '.join(notes))
        return context.window_manager.invoke_popup(self,width=440)
    def draw(self,context):draw(self.layout,context)
    def execute(self,context):return {'FINISHED'}


class PS1_PT_finder(bpy.types.Panel):
    bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='PS1 Tools'
    bl_parent_id='PS1_PT_main';bl_label='Find & Create';bl_order=0
    bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):draw(self.layout,context)


classes=(PS1_FinderSettings,*packs.classes,PS1_OT_finder_add,PS1_OT_finder_favorite,PS1_OT_finder_refresh,
         PS1_OT_finder_reset,PS1_OT_finder_save,PS1_OT_finder_reference_previews,PS1_OT_find_pieces,PS1_PT_finder)


def register():
    for cls in classes:bpy.utils.register_class(cls)
    bpy.types.WindowManager.ps1_finder=PointerProperty(type=PS1_FinderSettings)
    invalidate();register_personal(bpy.context);packs.register_library(bpy.context)


def unregister():
    global _previews
    if _previews is not None:
        from bpy.utils import previews as preview_api
        preview_api.remove(_previews);_previews=None
    _enum_cache.clear();_previous_enum_cache.clear();invalidate()
    del bpy.types.WindowManager.ps1_finder
    for cls in reversed(classes):bpy.utils.unregister_class(cls)
