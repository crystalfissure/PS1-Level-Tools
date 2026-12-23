"""Create UV-stretch and ceiling-facing clinics from the finished project.
Run in background Blender 5.2 with --factory-startup. Writes only beside this
script. PNG masters are converted separately with webp_assets.py.
"""
from pathlib import Path
import sys,json,math,tomllib
from collections import Counter
import bpy,bmesh
from mathutils import Vector

import argparse,subprocess
parser=argparse.ArgumentParser()
parser.add_argument('--image-python',help='Pillow-enabled Python executable for refreshing WebP delivery images')
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])

OUT=Path(__file__).resolve().parent
ADDON=OUT.parents[3]
sys.path.insert(0,str(ADDON.parent));sys.path.insert(0,str(ADDON.parent/'tools'))
import ps1_level_tools as P
from ps1_level_tools import contract
import local_paths
P.register()
ART=OUT/'renders';ART.mkdir(exist_ok=True)
T=2.048;reports=[]
source=OUT.parent/'finish/03-textures-neutral.blend'
version=tomllib.loads((ADDON/'blender_manifest.toml').read_text())['version']

def load():
    bpy.ops.wm.open_mainfile(filepath=str(source))
    ob=bpy.context.object
    if ob.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    assert (len(ob.data.vertices),len(ob.data.polygons))==(258,257)
    return ob

def mode(ob,value):
    bpy.context.view_layer.objects.active=ob
    if ob.mode!=value:bpy.ops.object.mode_set(mode=value)

def select(ob,indices):
    mode(ob,'EDIT');bm=bmesh.from_edit_mesh(ob.data);bm.faces.ensure_lookup_table()
    bpy.context.tool_settings.mesh_select_mode=(False,False,True);bm.select_mode={'FACE'}
    for seq in (bm.faces,bm.edges,bm.verts):
        for e in seq:e.select_set(False)
    for i in indices:bm.faces[i].select_set(True)
    bm.select_flush_mode();bmesh.update_edit_mesh(ob.data)
    return bm

def roles(ob):return Counter(contract.ROLES[v.value] for v in ob.data.attributes['ps1_surface_role'].data)
def uvs(ob):return [tuple(d.uv) for d in ob.data.uv_layers.active.data]

def save(ob,name,notes,indices=None):
    mode(ob,'OBJECT');assert (len(ob.data.vertices),len(ob.data.polygons))==(258,257)
    if indices is not None:select(ob,indices)
    text=bpy.data.texts.get('START HERE.txt') or bpy.data.texts.new('START HERE.txt');text.clear();text.write(notes)
    bpy.context.scene.render.filepath='/tmp/';bpy.context.preferences.filepaths.save_version=0
    file=OUT/name;bpy.ops.wm.save_as_mainfile(filepath=str(file),compress=True)
    clean,_=local_paths.clean_blend(file.read_bytes());assert not local_paths.scan(clean,file.name);file.write_bytes(clean)
    reports.append({'file':name,'mode':bpy.context.mode,'selected_faces':len(indices) if indices is not None else None})

def render(ob,name,view='detail',diagnostic=False):
    mode(ob,'OBJECT');scene=bpy.context.scene;prior_camera=scene.camera
    originals=list(ob.data.materials);helpers=[]
    if diagnostic:
        mat=bpy.data.materials.new('Temporary facing diagnostic')
        nodes=mat.node_tree.nodes;links=mat.node_tree.links;nodes.clear()
        geom=nodes.new('ShaderNodeNewGeometry');mix=nodes.new('ShaderNodeMixRGB');mix.blend_type='MIX'
        mix.inputs[1].default_value=(.08,.35,.8,1);mix.inputs[2].default_value=(1,.04,.025,1)
        emission=nodes.new('ShaderNodeEmission');output=nodes.new('ShaderNodeOutputMaterial')
        links.new(geom.outputs['Backfacing'],mix.inputs[0]);links.new(mix.outputs[0],emission.inputs['Color']);links.new(emission.outputs[0],output.inputs['Surface'])
        for i in range(len(ob.data.materials)):ob.data.materials[i]=mat
        curves=bpy.data.curves.new('Temporary diagnostic edges','CURVE');curves.dimensions='3D';curves.bevel_depth=.008*T;curves.bevel_resolution=0
        for e in ob.data.edges:
            spl=curves.splines.new('POLY');spl.points.add(1)
            for q,i in zip(spl.points,e.vertices):q.co=(*ob.data.vertices[i].co,1)
        wire=bpy.data.objects.new('Temporary diagnostic edges',curves);scene.collection.objects.link(wire);helpers.append(wire)
        edge_mat=bpy.data.materials.new('Temporary edge ink')
        nodes=edge_mat.node_tree.nodes;nodes.clear();em=nodes.new('ShaderNodeEmission');em.inputs['Color'].default_value=(.015,.015,.02,1);output=nodes.new('ShaderNodeOutputMaterial');edge_mat.node_tree.links.new(em.outputs[0],output.inputs['Surface']);curves.materials.append(edge_mat)
    cd=bpy.data.cameras.new('Temporary clinic camera');cam=bpy.data.objects.new('Temporary clinic camera',cd);scene.collection.objects.link(cam)
    if view=='detail':
        cam.location=Vector((0,4,14))*T;focus=Vector((0,4,0))*T;cd.type='ORTHO';cd.ortho_scale=4.5*T
    elif view=='whole':
        focus=Vector((0,3.5,.7))*T;cam.location=focus+Vector((21,-28,30))*T;cd.type='ORTHO';cd.ortho_scale=29*T
    else:
        cam.location=Vector((.15,6.8,1.5))*T;focus=Vector((0,12,1.55))*T;cd.type='PERSP';cd.lens=24
    cam.rotation_euler=(focus-cam.location).to_track_quat('-Z','Y').to_euler();scene.camera=cam
    scene.render.engine='CYCLES';scene.cycles.samples=8;scene.cycles.use_denoising=False
    scene.render.resolution_x=1100;scene.render.resolution_y=760;scene.render.resolution_percentage=100
    scene.view_settings.view_transform='Standard';scene.view_settings.look='None';scene.view_settings.exposure=0;scene.view_settings.gamma=1
    scene.render.image_settings.file_format='PNG';scene.render.filepath=str(ART/(name+'.png'))
    bpy.ops.render.render(write_still=True)
    file=ART/(name+'.png');clean,_=local_paths.clean_png(file.read_bytes());file.write_bytes(clean)
    if diagnostic:
        for i,mat in enumerate(originals):ob.data.materials[i]=mat
    for helper in helpers:bpy.data.objects.remove(helper,do_unlink=True)
    bpy.data.objects.remove(cam,do_unlink=True);scene.camera=prior_camera;scene.render.filepath='/tmp/'

ob=load();me=ob.data
bridge=[f.index for f in me.polygons if me.materials[f.material_index].name=='Workshop Paving']
assert len(bridge)==16
initial_uvs=uvs(ob);initial_roles=roles(ob);initial_positions=[tuple(v.co) for v in me.vertices]
save(ob,'01-uv-before-width.blend','UV CLINIC START: All 16 bridge quads selected. Widen / Narrow Path: Set Width 3, Blend at Ends 2, Longer Direction. UV coordinates intentionally remain unchanged, so widening reveals horizontal texture stretch. Both bank-end rows stay fixed.',bridge)
assert bpy.ops.ps1.path_width(mode='VALUE',width=3,blend=2,axis='LONG')=={'FINISHED'}
mode(ob,'OBJECT');assert uvs(ob)==initial_uvs and roles(ob)==initial_roles
assert [tuple(v.co) for v in me.vertices]!=initial_positions
save(ob,'02-uv-stretched.blend','UV REPAIR START: Bridge is widened, but old UVs remain. The 16 bridge quads are selected. U > Cube Projection; F9 Cube Size 2.048, Correct Aspect off, Clip to Bounds off, Scale to Bounds off. Reprojection replaces only the selected faces UVs; inspect tile phase at the joins.',bridge)
render(ob,'uv-stretched');render(ob,'uv-stretched-whole','whole')
paving=bpy.data.materials['Workshop Paving'];paving.node_tree.nodes['Repeats per tile'].inputs['Scale'].default_value=1.5
render(ob,'uv-uniform-repeats')
render(ob,'uv-uniform-repeats-whole','whole')
paving.node_tree.nodes['Repeats per tile'].inputs['Scale'].default_value=1
select(ob,bridge);assert bpy.ops.uv.cube_project(cube_size=T,correct_aspect=False,clip_to_bounds=False,scale_to_bounds=False)=={'FINISHED'}
mode(ob,'OBJECT');new_uvs=uvs(ob)
bridge_loops={j for i in bridge for j in me.polygons[i].loop_indices}
assert any(new_uvs[j]!=initial_uvs[j] for j in bridge_loops)
assert all(new_uvs[j]==initial_uvs[j] for j in range(len(new_uvs)) if j not in bridge_loops)
assert roles(ob)==initial_roles
# One central half-width quad is 1.5 tiles in world X and now 1.5 UV units wide.
central=min((me.polygons[i] for i in bridge),key=lambda f:abs(f.center.y/T-4))
coords=[me.vertices[i].co for i in central.vertices];uv=[me.uv_layers.active.data[j].uv for j in central.loop_indices]
world_width=(max(p.x for p in coords)-min(p.x for p in coords))/T
uv_width=max(p.x for p in uv)-min(p.x for p in uv)
assert abs(world_width-1.5)<1e-5 and abs(uv_width-1.5)<1e-5
reports.append({'uv_fix':{'central_world_width_tiles':world_width,'central_uv_width':uv_width,'other_faces_uvs_preserved':True}})
save(ob,'03-uv-repaired.blend','UV REPAIRED: The widened bridge has fresh cube UVs at 2.048. A central quad is 1.5 tiles wide and spans 1.5 UV repeats. Other faces UVs and all roles are unchanged. Tint is neutral here; rebake whole-object Tint for the changed geometry when ready.',bridge)
render(ob,'uv-repaired');render(ob,'uv-repaired-whole','whole')
mode(ob,'OBJECT');ob.select_set(True)
assert bpy.ops.ps1.vertex_shade(samples=32,distance=2,strength=.45,sky=.2,exposure=1.1,occluders='SELECTED',tint=(1,1,1),multiply=False,preview_material=False)=={'FINISHED'}
save(ob,'04-uv-repaired-lit.blend','WIDENED FINISH: UV repaired, then gentle Tint rebaked for the changed geometry. Same gentle settings as lesson 44, Multiply Existing off. All 258 vertices/257 faces remain; positions deliberately changed only for width editing.')

ob=load();me=ob.data
ceil=[f.index for f in me.polygons if f.normal.z<=-math.cos(math.radians(45))]
assert len(ceil)==77
base_roles=roles(ob);base_positions=[tuple(v.co) for v in me.vertices]
inspect=me.materials[next(f.material_index for f in me.polygons if f.index in ceil)].copy();inspect.name='Inspect: Cave ceiling (77 faces)';me.materials.append(inspect)
for i in ceil:me.polygons[i].material_index=len(me.materials)-1
select(ob,ceil);assert bpy.ops.mesh.flip_normals()=={'FINISHED'};mode(ob,'OBJECT')
assert sum(f.normal.z<=-math.cos(math.radians(45)) for f in me.polygons)==0
save(ob,'05-ceiling-facing-wrong.blend','FACING CLINIC: The 77 ceiling faces are deliberately reversed and selected. Face Orientation shows their backs from inside. Use Alt+A, Material Properties > Inspect: Cave ceiling (77 faces) > Select to recover this patch. Alt+N > Flip once. Do not recalculate the entire interior shell to an outside-facing convention.',ceil)
render(ob,'normals-wrong','inside',True)
select(ob,ceil);assert bpy.ops.mesh.flip_normals()=={'FINISHED'};mode(ob,'OBJECT')
assert [tuple(v.co) for v in me.vertices]==base_positions and roles(ob)==base_roles
assert sum(f.normal.z<=-math.cos(math.radians(45)) for f in me.polygons)==77
save(ob,'06-ceiling-facing-correct.blend','FACING CORRECT: 77 ceiling faces point into the cave. Use Floor/Ceiling Limit 45 and Visible Faces for direction selection. Full visible mesh counts: Floor 108, Walls 72, Ceiling 77. Those counts include the courtyard/bridge and do not identify cave membership.',ceil)
render(ob,'normals-correct','inside',True)
reports.append({'normal_fix':{'ceiling_faces':77,'positions_preserved':True,'roles_preserved':True,'diagnostic_blue':'camera sees front side','diagnostic_red':'camera sees back side'}})
(OUT/'validation.json').write_text(json.dumps({'source_version':version,'blender':bpy.app.version_string,'checks':reports},indent=2),encoding='utf-8')
if args.image_python:
    subprocess.run([args.image_python,str(OUT.parents[1]/'webp_assets.py'),*[str(p) for p in sorted(ART.glob('*.png'))]],check=True)
else:
    print('PNG masters created. Run webp_assets.py with Pillow-enabled Python before publishing updated browser images.')
print('REVIEW_CLINICS_OK',json.dumps(reports))
