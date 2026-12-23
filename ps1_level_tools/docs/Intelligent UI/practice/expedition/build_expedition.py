"""Generate the connected-scene lesson, repair examples and real Blender renders.
Run in background Blender 5.2 with a factory scene.
Pass -- --image-python <Pillow-enabled Python executable> for automatic WebP conversion.
Saves only beside this script.
"""
from pathlib import Path
import sys, json, argparse, subprocess
import bpy, bmesh
from mathutils import Vector

OUT=Path(__file__).resolve().parent
ADDON=OUT.parents[3]
sys.path.insert(0,str(ADDON.parent))
sys.path.insert(0,str(ADDON.parent/'tools'))
import ps1_level_tools as ps1
import local_paths
ps1.register()
T=ps1.tile_size(bpy.context)
ART=OUT/'renders'; ART.mkdir(exist_ok=True)
report=[]
parser=argparse.ArgumentParser(description='Generate checkpoint geometry and WebP tutorial images.')
parser.add_argument('--image-python', required=True, help='Python executable with Pillow, used for the WebP conversion step')
options=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
WEBP_CONVERTER=OUT.parents[1]/'webp_assets.py'

def mode(value):
    if bpy.context.object and bpy.context.object.mode!=value:bpy.ops.object.mode_set(mode=value)

def clear():
    mode('OBJECT')
    for ob in list(bpy.data.objects):bpy.data.objects.remove(ob,do_unlink=True)
    # Remove unused brush-linked IDs so starts have no installation-specific dependencies.
    for lib in list(bpy.data.libraries):bpy.data.libraries.remove(lib)
    for mat in list(bpy.data.materials):bpy.data.materials.remove(mat)
    for text in list(bpy.data.texts):bpy.data.texts.remove(text)

def make(name,faces,weld=True):
    verts=[]; polys=[]; lookup={}
    for face in faces:
        ids=[]
        for p in face:
            if not weld or p not in lookup:
                lookup[p]=len(verts);verts.append(tuple(x*T for x in p))
            ids.append(lookup[p])
        polys.append(ids)
    me=bpy.data.meshes.new(name);me.from_pydata(verts,[],polys);me.update()
    ob=bpy.data.objects.new(name,me);bpy.context.collection.objects.link(ob)
    bpy.context.view_layer.objects.active=ob;ob.select_set(True)
    mat=bpy.data.materials.new('Workshop grass');mat.diffuse_color=(.38,.53,.29,1)
    ob.data.materials.append(mat)
    bpy.ops.object.mode_set(mode='EDIT')
    return ob

def select(ob,kind,predicate):
    mode('EDIT');bm=bmesh.from_edit_mesh(ob.data)
    bpy.context.tool_settings.mesh_select_mode=(kind=='VERT',kind=='EDGE',kind=='FACE')
    bm.select_mode={kind}
    for seq in (bm.faces,bm.edges,bm.verts):
        for e in seq:e.select_set(False)
    seq={'VERT':bm.verts,'EDGE':bm.edges,'FACE':bm.faces}[kind]
    for e in seq:
        if predicate(e):e.select_set(True)
    bm.select_flush_mode();bmesh.update_edit_mesh(ob.data)
    return bm

def xy(v):return v.co/T
def at_y(e,y):return all(abs(xy(v).y-y)<1e-4 for v in e.verts)
def doorway(e):return all(abs(xy(v).x)<=1.0001 and abs(xy(v).z)<1e-4 for v in e.verts)

def stats(ob):
    bm=bmesh.from_edit_mesh(ob.data)
    remaining=set(bm.verts);components=0
    while remaining:
        stack=[remaining.pop()];components+=1
        while stack:
            v=stack.pop()
            for e in v.link_edges:
                q=e.other_vert(v)
                if q in remaining:remaining.remove(q);stack.append(q)
    return {'vertices':len(bm.verts),'faces':len(bm.faces),'components':components,
            'junctions_over_two_faces':sum(len(e.link_faces)>2 for e in bm.edges),
            'selected_edges':sum(e.select for e in bm.edges),'selected_faces':sum(f.select for f in bm.faces)}

def save(ob,name,notes):
    assert stats(ob)['junctions_over_two_faces']==0
    txt=bpy.data.texts.get('START HERE.txt') or bpy.data.texts.new('START HERE.txt');txt.clear();txt.write(notes)
    bpy.context.preferences.filepaths.save_version=0
    bpy.context.scene.render.filepath='/tmp/'
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=='VIEW_3D':
                sp=area.spaces.active;sp.region_3d.view_location=Vector((0,4,1))*T
                sp.region_3d.view_distance=30*T;sp.region_3d.view_rotation=Vector((16,-23,25)).to_track_quat('Z','Y');sp.region_3d.view_perspective='ORTHO'
                sp.shading.type='SOLID';sp.shading.color_type='MATERIAL'
    file=OUT/name;bpy.ops.wm.save_as_mainfile(filepath=str(file),compress=True)
    clean,_=local_paths.clean_blend(file.read_bytes());file.write_bytes(clean)
    findings=local_paths.scan(clean,file.name);assert not findings,findings
    report.append({'checkpoint':name,**stats(ob)})

def render(ob,name,selected=False,cutaway=False,close=False,linked=False):
    bm=bmesh.from_edit_mesh(ob.data)
    edges=[(e.verts[0].co.copy(),e.verts[1].co.copy()) for e in bm.edges if e.select] if selected else []
    mode('OBJECT')
    scene=bpy.context.scene
    # Render a copy: the saved checkpoint always retains its entire mesh.
    copy=bpy.data.objects.new('Render geometry',ob.data.copy());scene.collection.objects.link(copy)
    ob.hide_render=True
    if cutaway:
        temp=bmesh.new();temp.from_mesh(copy.data)
        doomed=[f for f in temp.faces if max(v.co.z for v in f.verts)>2.9*T and f.calc_center_median().y>7.9*T]
        bmesh.ops.delete(temp,geom=doomed,context='FACES');temp.to_mesh(copy.data);temp.free()
    # Explicit colours distinguish the original floors, new bridge and shell.
    mats=[]
    for label,color in [('Floor',(.41,.58,.32,1)),('Stone',(.61,.53,.40,1)),('Bridge',(.51,.44,.64,1))]:
        m=bpy.data.materials.new('Render '+label);m.diffuse_color=color;mats.append(m)
    copy.data.materials.clear()
    for m in mats:copy.data.materials.append(m)
    for f in copy.data.polygons:
        cy=f.center.y/T;z=max(copy.data.vertices[i].co.z/T for i in f.vertices)
        f.material_index=1 if z>.1 else 2 if .01<cy<7.99 else 0
    if linked:
        linked_verts=set(copy.data.polygons[0].vertices);linked_faces={0}
        changed=True
        while changed:
            changed=False
            for f in copy.data.polygons:
                if f.index not in linked_faces and linked_verts.intersection(f.vertices):
                    linked_faces.add(f.index);linked_verts.update(f.vertices);changed=True
        m=bpy.data.materials.new('Linked face highlight');m.diffuse_color=(.79,.43,.12,1);copy.data.materials.append(m)
        for i in linked_faces:copy.data.polygons[i].material_index=3
    helpers=[]
    def lines(name,pairs,radius,color):
        curve=bpy.data.curves.new(name,'CURVE');curve.dimensions='3D';curve.bevel_depth=radius*T;curve.bevel_resolution=0
        for a,b in pairs:
            spl=curve.splines.new('POLY');spl.points.add(1)
            for q,p in zip(spl.points,(a,b)):q.co=(*p,1)
        obj=bpy.data.objects.new(name,curve);scene.collection.objects.link(obj);obj.color=color
        mat=bpy.data.materials.new(name);mat.diffuse_color=color;curve.materials.append(mat);helpers.append(obj)
    lines('Mesh edges',[(copy.data.vertices[e.vertices[0]].co,copy.data.vertices[e.vertices[1]].co) for e in copy.data.edges],.009,(.16,.19,.14,1))
    if selected:lines('Selected edges',edges,.042,(1,.35,.035,1))
    camdata=bpy.data.cameras.new('Preview camera');cam=bpy.data.objects.new('Preview camera',camdata);scene.collection.objects.link(cam)
    focus=Vector((0,0,0) if close else (0,3.5,.7))*T
    cam.location=focus+Vector((8,-12,16) if close else (21,-28,30))*T
    cam.rotation_euler=(focus-cam.location).to_track_quat('-Z','Y').to_euler();camdata.type='ORTHO';camdata.ortho_scale=(12 if close else 29)*T
    scene.camera=cam;scene.render.engine='BLENDER_WORKBENCH';scene.render.resolution_x=1100;scene.render.resolution_y=760;scene.render.resolution_percentage=100
    scene.display.shading.light='STUDIO';scene.display.shading.color_type='MATERIAL';scene.display.shading.show_shadows=True
    scene.display.shading.show_cavity=True;scene.display.shading.cavity_type='BOTH';scene.display.shading.show_object_outline=False
    scene.display.shading.background_type='WORLD';scene.world.color=(.84,.86,.80)
    scene.render.image_settings.file_format='PNG';scene.render.filepath=str(ART/(name+'.png'))
    bpy.ops.render.render(write_still=True)
    p=ART/(name+'.png');clean,_=local_paths.clean_png(p.read_bytes());p.write_bytes(clean)
    subprocess.run([options.image_python, str(WEBP_CONVERTER), str(p)], check=True)
    for obj in [copy,cam,*helpers]:bpy.data.objects.remove(obj,do_unlink=True)
    ob.hide_render=False;scene.render.filepath='/tmp/';bpy.context.view_layer.objects.active=ob;ob.select_set(True);mode('EDIT')

clear();faces=[]
for x0,x1,y0,y1 in [(-4,4,-7,0),(-3,3,8,14)]:
    for x in range(x0,x1):
        for y in range(y0,y1):faces.append(((x,y,0),(x+1,y,0),(x+1,y+1,0),(x,y+1,0)))
ob=make('Courtyard bridge cave',faces)
select(ob,'EDGE',lambda e:e.is_boundary and all(xy(v).y<=.001 for v in e.verts) and not(at_y(e,0) and doorway(e)))
save(ob,'01-courtyard.blend','PROJECT STEP 1: Wall from Edges. Direction Up, Height 1, Lean 0, Far Edge Open. The two-edge exit is intentionally unselected. Save As your own copy.')
render(ob,'project-start',True)
assert bpy.ops.ps1.wall_from_edges(direction='UP',height=1,lean=0,far='OPEN')=={'FINISHED'}
select(ob,'EDGE',lambda e:(at_y(e,0) or at_y(e,8)) and doorway(e))
save(ob,'02-bridge.blend','PROJECT STEP 2: Bridge between Edges. Arch 0, Thickness 0, Kerb Height 0, Replace Faces Between off. Two runs are selected.')
render(ob,'project-walls',True)
# The selection clinic compares identical geometry with different selected edges.
render(ob,'selection-correct',True)
select(ob,'EDGE',lambda e:at_y(e,8) or (e.is_boundary and all(abs(xy(v).z)<1e-4 and xy(v).y>=8 for v in e.verts)))
save(ob,'clinic-selection.blend','SELECTION CLINIC: The cave-floor perimeter is selected. Bridge needs two OPEN runs, not a closed outline. Use 02-bridge.blend for the correct selection.')
render(ob,'selection-wrong',True)
select(ob,'EDGE',lambda e:(at_y(e,0) or at_y(e,8)) and doorway(e))
assert bpy.ops.ps1.bridge_between_edges(hump=0,thickness=0,kerb=0,replace=False)=={'FINISHED'}
assert stats(ob)['components']==1
select(ob,'EDGE',lambda e:at_y(e,8) and doorway(e))
save(ob,'03-entrance.blend','PROJECT STEP 3: Mark Cave Entrance. The two shared edges where the bridge meets the cave floor are selected.')
render(ob,'project-bridge',True)
assert bpy.ops.ps1.cave_entrance(action='MARK')=={'FINISHED'}
select(ob,'FACE',lambda f:all(xy(v).y>=7.999 and abs(xy(v).z)<1e-4 for v in f.verts))
assert stats(ob)['selected_faces']==36
save(ob,'04-cave-floor.blend','PROJECT STEP 4: Face Builders > Live Room on the Faces > Cave Chamber (any floor): rock walls 3 high and a Cave Vault rising 1. The 36 floor quads are selected; the marked entrance becomes its mouth. Then Bake and Join welds the cave onto the floor.')
floor_positions={tuple(round(c,5) for c in v.co) for f in bmesh.from_edit_mesh(ob.data).faces if f.select for v in f.verts}
floor_faces=len(bmesh.from_edit_mesh(ob.data).faces)
# (Cave from Floor, which this step used, is retired: a fitted Live Room does it live, then Bake and Join welds it on)
assert bpy.ops.ps1.live_room_add(preset='CAVE_CHAMBER')=={'FINISHED'}
room=bpy.context.active_object
assert bpy.ops.ps1.live_bake_join()=={'FINISHED'}
room.hide_render=True      # kept hidden by Bake and Join, to edit and bake again
for o in bpy.context.selected_objects:o.select_set(False)
bpy.context.view_layer.objects.active=ob;ob.select_set(True);mode('EDIT')
after={tuple(round(c,5) for c in v.co) for v in bmesh.from_edit_mesh(ob.data).verts}
select(ob,'FACE',lambda f:f.index>=floor_faces)      # the new shell selected, as the step leaves it
assert floor_positions.issubset(after) and stats(ob)['components']==1
save(ob,'05-finished.blend','FINISHED PROJECT: One connected mesh. Courtyard walls, two-tile-wide bridge, and cave shell around the original floor. Outer edges remain intentionally open. Inspect from inside; this is not a game-controller clearance test.')
render(ob,'project-finished')
render(ob,'project-cutaway',cutaway=True)

clear()
ob=make('Seam clinic',[[(-4,-2,0),(0,-2,0),(0,2,0),(-4,2,0)],[(0,-2,0),(4,-2,0),(4,2,0),(0,2,0)]],False)
select(ob,'VERT',lambda v:False)
save(ob,'clinic-seam-before.blend','SEAM CLINIC: Two faces meet visually but use duplicate vertices. Find Unjoined Contacts, Distance 0.02, Look At Open Edges, Weld off to inspect. Enable Weld to join. Before: 8 vertices, 2 connected components; after: 6 vertices, 1 component.')
select(ob,'EDGE',lambda e:all(abs(v.co.x)<1e-4 for v in e.verts))
render(ob,'seam-before',True,close=True,linked=True)
select(ob,'VERT',lambda v:False)
assert bpy.ops.ps1.find_unjoined(distance=.02,weld=False,scope='OPEN')=={'FINISHED'}
assert len(bmesh.from_edit_mesh(ob.data).verts)==8
assert bpy.ops.ps1.find_unjoined(distance=.02,weld=True,scope='OPEN')=={'FINISHED'}
assert len(bmesh.from_edit_mesh(ob.data).verts)==6 and stats(ob)['components']==1
save(ob,'clinic-seam-after.blend','SEAM CLINIC FINISHED: 6 vertices, 2 faces, 1 connected component. The shared seam has two incident faces. Outside boundary edges are intentional.')
select(ob,'EDGE',lambda e:all(abs(v.co.x)<1e-4 for v in e.verts))
render(ob,'seam-after',True,close=True,linked=True)
(OUT/'validation.json').write_text(json.dumps({'blender':bpy.app.version_string,'checks':report},indent=2),encoding='utf-8')
print('EXPEDITION_OK',json.dumps(report))
