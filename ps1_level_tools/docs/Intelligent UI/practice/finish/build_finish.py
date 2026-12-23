"""Generate materials/Tint lessons from the courtyard–bridge–cave checkpoint.
Run in background Blender 5.2 with --factory-startup. Writes beside this script.
Uses lightweight base-colour × Tint teaching shaders; source geometry is unchanged.
"""
from pathlib import Path
import sys,json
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
T=2.048
bpy.ops.wm.open_mainfile(filepath=str(OUT.parent/'expedition/05-finished.blend'))
ob=bpy.context.object
if ob.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
me=ob.data
initial=[tuple(v.co) for v in me.vertices]
initial_faces=[tuple(f.vertices) for f in me.polygons]
scene=bpy.context.scene
scene.render.engine='CYCLES'
scene.view_settings.view_transform='Standard';scene.view_settings.look='None'
scene.view_settings.exposure=0;scene.view_settings.gamma=1
scene.cycles.samples=8;scene.cycles.use_denoising=False
scene.ps1_settings.colour_attr='Tint';scene.ps1_settings.encoding='PS1'
parts={'courtyard':[],'bridge':[],'floor':[],'rock':[]}
for f in me.polygons:
    if all(abs(me.vertices[i].co.z)<1e-5 for i in f.vertices):
        y=f.center.y/T
        parts['courtyard' if y<=0 else 'bridge' if y<8 else 'floor'].append(f.index)
    else:parts['rock'].append(f.index)
assert {k:len(v) for k,v in parts.items()}=={'courtyard':56,'bridge':16,'floor':36,'rock':149}
# Give every patch a distinct temporary slot so it can be selected through the roof.
me.materials.clear()
names={'courtyard':'Select: Courtyard (56 faces)','bridge':'Select: Bridge (16 faces)','floor':'Select: Cave floor (36 faces)','rock':'Select: Stone shell (149 faces)'}
for k,color in zip(parts,[(.4,.56,.3,1),(.6,.53,.4,1),(.48,.44,.34,1),(.53,.48,.44,1)]):
    mat=bpy.data.materials.new(names[k]);mat.diffuse_color=color;me.materials.append(mat)
    idx=len(me.materials)-1
    for i in parts[k]:me.polygons[i].material_index=idx
layer=me.attributes.get('ps1_surface_role')
assert layer is not None
P.write_vertex_colours(me,[(1,1,1)]*len(me.vertices),'Tint',False,'PS1')
materials={}


def build_workshop_tint_material(name, base_color=(.5,.5,.5,1), attr_name='Tint', encoding='PS1'):
    """A Tint teaching shader ready to connect a user's atlas through its UV scale."""
    mat=bpy.data.materials.new(name);mat.diffuse_color=base_color
    nt=mat.node_tree;nt.nodes.clear()
    out=nt.nodes.new('ShaderNodeOutputMaterial');out.location=(600,0)
    shader=nt.nodes.new('ShaderNodeBsdfPrincipled');shader.location=(350,0)
    shader.inputs['Roughness'].default_value=1
    uv=nt.nodes.new('ShaderNodeUVMap');uv.location=(-600,200)
    scale=nt.nodes.new('ShaderNodeVectorMath');scale.operation='SCALE';scale.location=(-400,200)
    scale.inputs['Scale'].default_value=1;scale.name=scale.label='Repeats per tile'
    tint=nt.nodes.new('ShaderNodeVertexColor');tint.layer_name=attr_name;tint.location=(-600,-100)
    mix=nt.nodes.new('ShaderNodeVectorMath');mix.operation='MULTIPLY';mix.location=(-100,0)
    gain=2 if encoding=='PS1' else 1
    mix.inputs[1].default_value=tuple(c*gain for c in base_color[:3])
    nt.links.new(uv.outputs['UV'],scale.inputs[0])
    nt.links.new(tint.outputs['Color'],mix.inputs[0])
    nt.links.new(mix.outputs['Vector'],shader.inputs['Base Color'])
    nt.links.new(shader.outputs['BSDF'],out.inputs['Surface'])
    return mat


for key,kind,name in [('courtyard','grass','Workshop Grass'),('bridge','floor','Workshop Paving'),('floor','floor','Workshop Cave Floor'),('rock','rock','Workshop Rock')]:
    mat=build_workshop_tint_material(name,(*contract.ROLE_RGB[kind],1))
    mapping=next(n for n in mat.node_tree.nodes if n.type=='VECT_MATH' and n.operation=='SCALE' and n.inputs['Scale'].default_value==1)
    mapping.name=mapping.label='Repeats per tile'
    mat['workshop_surface']=key
    # Keep the prebuilt materials available in the first checkpoint's selector.
    mat.use_fake_user=True
    materials[key]=mat
reports=[]

def select(indices):
    if ob.mode!='EDIT':bpy.ops.object.mode_set(mode='EDIT')
    bm=bmesh.from_edit_mesh(me);bm.faces.ensure_lookup_table();bm.select_mode={'FACE'}
    bpy.context.tool_settings.mesh_select_mode=(False,False,True)
    for seq in (bm.faces,bm.edges,bm.verts):
        for e in seq:e.select_set(False)
    for i in indices:bm.faces[i].select_set(True)
    bm.select_flush_mode();bmesh.update_edit_mesh(me)

def object_mode():
    if ob.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    for other in bpy.context.selected_objects:other.select_set(False)
    ob.select_set(True);bpy.context.view_layer.objects.active=ob

def signature():
    object_mode()
    assert [tuple(v.co) for v in me.vertices]==initial
    assert [tuple(f.vertices) for f in me.polygons]==initial_faces
    return {'vertices':len(me.vertices),'faces':len(me.polygons),'roles':dict(Counter(contract.ROLES[a.value] if a.value>=0 else 'unassigned' for a in me.attributes['ps1_surface_role'].data))}

def save(name,notes,selection=None):
    info=signature()
    if selection is not None:select(selection)
    text=bpy.data.texts.get('START HERE.txt') or bpy.data.texts.new('START HERE.txt');text.clear();text.write(notes)
    scene.render.filepath='/tmp/';bpy.context.preferences.filepaths.save_version=0
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=='VIEW_3D':
                sp=area.spaces.active;sp.shading.type='MATERIAL';sp.region_3d.view_location=Vector((0,4,1))*T
                sp.region_3d.view_distance=30*T;sp.region_3d.view_rotation=Vector((16,-23,25)).to_track_quat('Z','Y');sp.region_3d.view_perspective='ORTHO'
    file=OUT/name;bpy.ops.wm.save_as_mainfile(filepath=str(file),compress=True)
    clean,_=local_paths.clean_blend(file.read_bytes());assert not local_paths.scan(clean,file.name);file.write_bytes(clean)
    reports.append({'checkpoint':name,'mode':bpy.context.mode,'prepared_faces':len(selection) if selection is not None else None,**info})

def render(name,inside=False):
    object_mode()
    previous_camera=scene.camera
    cd=bpy.data.cameras.new('Lesson preview camera');cam=bpy.data.objects.new('Lesson preview camera',cd);scene.collection.objects.link(cam);scene.camera=cam
    if inside:
        cam.location=Vector((.15,6.8,1.5))*T;focus=Vector((0,12,1.55))*T;cd.type='PERSP';cd.lens=24
    else:
        focus=Vector((0,3.5,.7))*T;cam.location=focus+Vector((21,-28,30))*T;cd.type='ORTHO';cd.ortho_scale=29*T
    cam.rotation_euler=(focus-cam.location).to_track_quat('-Z','Y').to_euler()
    scene.render.engine='CYCLES';scene.cycles.samples=8;scene.cycles.use_denoising=False
    scene.render.resolution_x=1100;scene.render.resolution_y=760;scene.render.resolution_percentage=100
    scene.view_settings.view_transform='Standard';scene.view_settings.look='None';scene.view_settings.exposure=0;scene.view_settings.gamma=1
    scene.world.node_tree.nodes.get('Background').inputs[0].default_value=(.035,.045,.055,1)
    scene.render.image_settings.file_format='PNG';scene.render.filepath=str(ART/(name+'.png'))
    bpy.ops.render.render(write_still=True)
    file=ART/(name+'.png');clean,_=local_paths.clean_png(file.read_bytes());file.write_bytes(clean)
    bpy.data.objects.remove(cam,do_unlink=True);scene.camera=previous_camera;scene.render.filepath='/tmp/'

save('01-surface-start.blend','SURFACES: Same 258-vertex/257-face project. Four temporary material slots select the patches. Courtyard 56 faces are selected. Set Selected Surface: Grass. Then use the remaining Select: slots for Bridge/Paving, Cave floor/Floor, Stone shell/Rock. Workshop base-colour × Tint materials are available but not assigned yet.',parts['courtyard'])
for key,role in [('courtyard','grass'),('bridge','paving'),('floor','floor'),('rock','rock')]:
    select(parts[key]);assert bpy.ops.ps1.selected_surface(role=role)=={'FINISHED'}
    object_mode()
save('02-roles-ready.blend','TEXTURES: Roles assigned: Grass 56, Paving 16, Floor 36, Rock 149. Start by replacing the PS1 Role: Grass slot with Workshop Grass in Material Properties. Map Paving to Workshop Paving, Floor to Workshop Cave Floor, Rock to Workshop Rock. Select all 257 faces, Cube Projection, Cube Size 2.048, Correct Aspect off, Clip to Bounds off, Scale to Bounds off.',list(range(len(me.polygons))))
object_mode()
for key in parts:
    if materials[key].name not in me.materials:me.materials.append(materials[key])
    idx=list(me.materials).index(materials[key])
    for i in parts[key]:me.polygons[i].material_index=idx
select(list(range(len(me.polygons))))
assert bpy.ops.uv.cube_project(cube_size=T,correct_aspect=False,clip_to_bounds=False,scale_to_bounds=False)=={'FINISHED'}
object_mode();bpy.ops.object.material_slot_remove_unused()
assert len(me.materials)==4
assert {m.name for m in me.materials}=={m.name for m in materials.values()}
assert all(me.materials[me.polygons[i].material_index]==materials[k] for k,indices in parts.items() for i in indices)
for i in parts['courtyard'][:1]:
    uv=[me.uv_layers.active.data[j].uv for j in me.polygons[i].loop_indices]
    assert abs(max(p.x for p in uv)-min(p.x for p in uv)-1)<1e-5
saved_cameras={}
for key,position,focus,ortho in [('exterior',(21,-24.5,30.7),(0,3.5,.7),True),('interior',(.15,6.8,1.5),(0,12,1.55),False)]:
    cd=bpy.data.cameras.new('Preview '+key);cam=bpy.data.objects.new('Preview '+key,cd);scene.collection.objects.link(cam)
    cam.location=Vector(position)*T;cam.rotation_euler=(Vector(focus)*T-cam.location).to_track_quat('-Z','Y').to_euler()
    cd.type='ORTHO' if ortho else 'PERSP';cd.ortho_scale=29*T;cd.lens=24;saved_cameras[key]=cam
scene.camera=saved_cameras['exterior']
save('03-textures-neutral.blend','LIGHTING START: Four lightweight teaching materials assigned, Cube Projection at 2.048 scene units. Connect your own atlas Image Texture through the Repeats per tile UV node to demonstrate texture repeats. Tint is neutral PS1 encoded 0.5; shaders multiply by 2. Select only the project object in Object Mode. Finish > Bake Tint Shading: Rays 32, Distance 2, AO Strength 0.45, Sky Light 0.2, Exposure 1.1, Tint white, Multiply Existing off, Occluders Selected, Preview Material off. Preview exterior is the active camera; Preview interior is also supplied.')
render('textures-neutral');render('interior-neutral',True)
for mat in materials.values():mat.node_tree.nodes['Repeats per tile'].inputs['Scale'].default_value=2
render('textures-two-repeats')
for mat in materials.values():mat.node_tree.nodes['Repeats per tile'].inputs['Scale'].default_value=1
def bake(strength,sky,exposure):
    object_mode();assert bpy.ops.ps1.vertex_shade(samples=32,distance=2,strength=strength,sky=sky,exposure=exposure,occluders='SELECTED',tint=(1,1,1),multiply=False,preview_material=False)=={'FINISHED'}
    values=[d.color[0] for d in me.color_attributes['Tint'].data]
    assert max(values)-min(values)>.02
    reports.append({'lighting':{'rays':32,'distance':2,'AO':strength,'sky':sky,'exposure':exposure,'multiply':False},'stored_tint_min':min(values),'stored_tint_max':max(values)})
bake(.45,.2,1.1)
save('04-tint-gentle.blend','GENTLE TINT FINISHED: Rays 32, Distance 2, AO 0.45, Sky 0.2, Exposure 1.1, white Tint, Multiply Existing off, Selected occluders. Materials read Tint with PS1 gain 2. Saved file does not restore F9. To compare, run Bake Tint Shading again with these full settings. Geometry and UVs stay unchanged.')
render('tint-gentle');render('interior-gentle',True)
bake(.85,.35,1)
save('05-tint-strong-comparison.blend','STRONG COMPARISON: AO 0.85, Sky 0.35, Exposure 1; other settings as the gentle pass. Multiply Existing remains off so this replaces lighting. Compare with 04-tint-gentle.blend and keep the version you prefer. This is not an additional geometry build.')
render('tint-strong');render('interior-strong',True)
bake(.45,.2,1.1)
save('06-finished-materials-lighting.blend','FINAL PROJECT: Four base-colour × Tint teaching materials, Cube UVs at 2.048, gentle AO/Sky Tint. 258 vertices/257 faces remain unchanged. Choose a shared atlas for a level, or connect your own image textures to the UV scale nodes. Inspect inside and outside in Material Preview; keep this mesh instead of regenerating its hand edits.')
(OUT/'validation.json').write_text(json.dumps({'blender':bpy.app.version_string,'parts':{k:len(v) for k,v in parts.items()},'checks':reports},indent=2),encoding='utf-8')
if args.image_python:
    subprocess.run([args.image_python,str(OUT.parents[1]/'webp_assets.py'),*[str(p) for p in sorted(ART.glob('*.png'))]],check=True)
else:
    print('PNG masters created. Run webp_assets.py with Pillow-enabled Python before publishing updated browser images.')
print('FINISH_PASS_OK',json.dumps(reports))
