"""Build isolated lesson starts and check the documented operations in background Blender.
Run with Blender 5.2 --background --factory-startup --python <this file>.
No installed add-on files or existing user scenes are modified.
"""
from pathlib import Path
import sys, json
import bpy, bmesh
from mathutils import Vector

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT.parent / 'tools'))
import ps1_level_tools as ps1
import local_paths
ps1.register()
T = ps1.tile_size(bpy.context)
results = []

def clear():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    for mat in list(bpy.data.materials):
        bpy.data.materials.remove(mat)
    bpy.context.scene.cursor.location = (0, 0, 0)

def mesh(name, faces, selected, kind='EDGE'):
    verts, polys, indices = [], [], {}
    for face in faces:
        ids = []
        for p in face:
            key = tuple(p)
            if key not in indices:
                indices[key] = len(verts)
                verts.append(tuple(v*T for v in p))
            ids.append(indices[key])
        polys.append(ids)
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], polys)
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    for seq in (me.vertices, me.edges, me.polygons):
        for e in seq: e.select = False
    bpy.context.tool_settings.mesh_select_mode = (kind == 'VERT', kind == 'EDGE', kind == 'FACE')
    if kind == 'FACE':
        for i in selected: me.polygons[i].select = True
    else:
        for e in me.edges:
            if selected([tuple(me.vertices[i].co/T) for i in e.vertices]):
                e.select = True
    bpy.ops.object.mode_set(mode='EDIT')
    return ob

def pair(name, high=3, low=0):
    clear()
    faces = [[(-2,-2,high),(2,-2,high),(2,0,high),(-2,0,high)],
             [(-2,8,low),(2,8,low),(2,10,low),(-2,10,low)]]
    return mesh(name, faces, lambda p: all(abs(q[1])<.001 for q in p) or all(abs(q[1]-8)<.001 for q in p))

def walls(name, two=False):
    clear()
    faces=[]
    for y in ([0,12] if two else [0]):
        xs=[-4,-1.5,1.5,4]; zs=[-1,0,3,5]
        for j in range(3):
            for i in range(3):
                if i==j==1: continue
                f=[(xs[i],y,zs[j]),(xs[i+1],y,zs[j]),(xs[i+1],y,zs[j+1]),(xs[i],y,zs[j+1])]
                faces.append(list(reversed(f)) if y else f)
        if two:
            # A short throat supplies an unambiguous outgoing direction at each end.
            end=y+(1 if y==0 else -1)
            loop=[(-1.5,0),(1.5,0),(1.5,3),(-1.5,3)]
            for i in range(4):
                a,b=loop[i],loop[(i+1)%4]
                faces.append([(a[0],y,a[1]),(b[0],y,b[1]),(b[0],end,b[1]),(a[0],end,a[1])])
    def selected(p):
        return all(abs(abs(q[0])-1.5)<.001 and (abs(q[2])<.001 or abs(q[2]-3)<.001) and (not two or abs(q[1]-1)<.001 or abs(q[1]-11)<.001) for q in p)
    return mesh(name, faces, selected)

def floors():
    clear(); faces=[]
    ys=[-2,-.75,.75,2]
    for x0,x1,z in [(-7,-2,0),(2,7,1)]:
        for y0,y1 in zip(ys,ys[1:]):
            faces.append([(x0,y0,z),(x1,y0,z),(x1,y1,z),(x0,y1,z)])
    faces.append([(-2,-.75,0),(2,-.75,1),(2,.75,1),(-2,.75,0)])
    return mesh('Two floors and an unselected connecting path', faces, list(range(6)), 'FACE')

def column():
    clear(); faces=[]
    ring=[(-1,-1),(1,-1),(1,1),(-1,1)]
    for z in range(6):
        for i in range(4):
            a,b=ring[i],ring[(i+1)%4]
            faces.append([(*a,z),(*b,z),(*b,z+1),(*a,z+1)])
    faces += [[(*p,0) for p in reversed(ring)], [(*p,6) for p in ring]]
    ob=mesh('Column with six height bands', faces, [], 'FACE')
    bpy.ops.object.mode_set(mode='OBJECT')
    return ob

def save_start(filename, focus=(0,3,1.5), distance=29):
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=='VIEW_3D':
                space=area.spaces.active
                space.region_3d.view_location=Vector(focus)*T
                space.region_3d.view_distance=distance*T
                space.region_3d.view_rotation=Vector((12,-18,14)).to_track_quat('Z','Y')
                space.region_3d.view_perspective='ORTHO'
                space.shading.type='SOLID'
                space.overlay.show_floor=True
    bpy.context.preferences.filepaths.save_version=0
    bpy.context.scene.render.filepath='/tmp/'
    path=OUT/filename
    bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)
    clean,_=local_paths.clean_blend(path.read_bytes())
    assert not local_paths.scan(clean,path.name)
    path.write_bytes(clean)

def checked(label, result, before=None):
    assert result == {'FINISHED'}, (label,result)
    ob=bpy.context.object
    info={'lesson':label, 'result':sorted(result)}
    if ob.type=='MESH':
        if ob.mode=='EDIT':
            bm=bmesh.from_edit_mesh(ob.data)
            info.update(vertices=len(bm.verts),faces=len(bm.faces),nonmanifold_junctions=sum(len(e.link_faces)>2 for e in bm.edges))
            assert info['nonmanifold_junctions']==0, info
            if before:
                remaining={tuple(round(v,5) for v in q.co) for q in bm.verts}
                assert set(before).issubset(remaining), label+' moved original vertices'
        else:
            info.update(vertices=len(ob.data.vertices), modifiers=[m.type for m in ob.modifiers])
    results.append(info)

ob=floors(); save_start('25-fill-gaps.blend', (0,0,1), 27)
before=[tuple(round(v,5) for v in q.co) for q in bmesh.from_edit_mesh(ob.data).verts]
checked('Fill Gaps / Low Mesa', bpy.ops.ps1.fill_gaps_rock(look='MESA',reach=2,resolution=.5,wobble=0),before)
ob=walls('Cave opening'); save_start('26-cave-opening.blend', (0,3,2), 22)
checked('Live Cave / Closed',bpy.ops.ps1.live_cave_from_opening(width=6,height=4,length=7,throat=1,fit=False))
assert bpy.context.object.get('ps1_live_asset')=='live_cave'
checked('Live Cave / Branch',bpy.ops.ps1.live_cave_branch(side='LEFT',at=0.6))
ob=walls('Cave opening')
checked('Live Cave / Open Exit',bpy.ops.ps1.live_cave_from_opening(width=6,height=4,length=7,throat=1,closed=False,fit=False))
ob=pair('Stair landing edges');save_start('27-stairs.blend')
checked('Steps / six risers',bpy.ops.ps1.stairs_from_edges(style='BLOCK',step_height=.5,cheeks=True,replace=True))
ob=pair('Ramp landing edges');save_start('28-ramp.blend')
checked('Ramp / grass with sides',bpy.ops.ps1.ramp_between_edges(surface='grass',side_walls=True,replace=True))
ob=pair('Bridge banks',2,2);save_start('29-bridge.blend')
checked('Bridge / arch and kerbs',bpy.ops.ps1.bridge_between_edges(hump=1,thickness=.5,kerb=.5,kerb_width=.5))
ob=walls('Two facing tunnel openings',True);save_start('30-tunnel.blend',(0,6,2),26)
checked('Live Tunnel / connected loops',bpy.ops.ps1.live_tunnel_between(bend=1))
clear();save_start('31-arch.blend',(0,0,2),12)
checked('Arch / Doorway',bpy.ops.ps1.arch_arcade_add(preset='DOORWAY'))
column();save_start('32-lattice.blend',(0,0,3),12)
checked('Lattice / cage',bpy.ops.ps1.lattice_wrap(points_u=3,points_v=3,points_w=2,linear=True))
cage=bpy.context.object
assert cage.type=='LATTICE' and len(cage.data.points)==18
target=next(o for o in bpy.data.objects if o.type=='MESH')
dg=bpy.context.evaluated_depsgraph_get()
ev=target.evaluated_get(dg); original=[v.co.copy() for v in ev.data.vertices]
for p in cage.data.points:
    if p.co_deform.z>0: p.co_deform.x+=.35
bpy.context.view_layer.update()
changed=target.evaluated_get(dg).data.vertices
assert any((a-b.co).length>1e-5 for a,b in zip(original,changed))
results[-1]['cage_points']=18
results[-1]['deformation_verified']=True
(OUT/'validation.json').write_text(json.dumps({'blender':bpy.app.version_string,'tile_size':T,'checks':results},indent=2),encoding='utf-8')
print('WORKSHOP_PRACTICE_OK',json.dumps(results))
