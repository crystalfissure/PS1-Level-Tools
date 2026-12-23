"""Generate the ledge lesson's checkpoints and Workbench renders: one mesh, four live pieces welded into it.

The scene is a ledge over a courtyard: a 12 x 6 courtyard at ground level, a 5-tile cliff along its back
edge and a 12 x 10 ledge on top with rock sides, all one mesh of 1-tile quads (grass floors, rock cliff).
The lesson then adds, in order:

    a Battlement (Parapet) along 9 tiles of the ledge's   live piece, drag arrows, Bake and Join; an odd run
      front edge                                          puts every merlon on a tile line, so it welds clean
    a stepped wall up the courtyard's right side          Wall from Edges, Height at End
    a fence along the courtyard's front                   live piece, Bake and Join
    a Live Cave in the cliff                              live piece, drag arrows, Bake and Join

and Check Level Mesh is clean after every stage. Run with the bpy 5.2 module (or background Blender 5.2)
from anywhere; a Pillow-enabled Python converts the renders to WebP:

    python build_ledge.py -- --image-python /path/to/python-with-pillow

Saves only beside this script: the checkpoints, renders/ and validation.json.
"""
from pathlib import Path
import argparse
import json
import os
import subprocess
import sys
import traceback

import bpy
import bmesh
from mathutils import Vector

OUT = Path(__file__).resolve().parent
ADDON = OUT.parents[3]
sys.path.insert(0, str(ADDON.parent))
sys.path.insert(0, str(ADDON.parent / 'tools'))
bpy.ops.wm.read_factory_settings(use_empty=True)
import ps1_level_tools as ps1  # noqa: E402
import local_paths  # noqa: E402
from ps1_level_tools import contract, live_handles  # noqa: E402

ps1.register()
C = bpy.context
T = ps1.tile_size(C)
ART = OUT / 'renders'
ART.mkdir(exist_ok=True)
parser = argparse.ArgumentParser(description='Generate the ledge lesson checkpoints and WebP renders.')
parser.add_argument('--image-python', required=True, help='Python executable with Pillow, used for the WebP step')
parser.add_argument('--no-renders', action='store_true', help='checkpoints and validation only')
options = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
WEBP_CONVERTER = OUT.parents[1] / 'webp_assets.py'


def _stop(kind, value, tb):
    # After a Workbench render the bpy module can hang on exit; leave at once, failure or success
    traceback.print_exception(kind, value, tb)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1)


sys.excepthook = _stop

NAME = 'Ledge over a courtyard'
CLIFF = 5            # tiles from the courtyard to the ledge top
LEDGE_Y = 6          # the cliff's foot line: courtyard y 0..6, ledge y 6..16
report = []


def mode(value):
    if C.object and C.object.mode != value:
        bpy.ops.object.mode_set(mode=value)


def activate(ob):
    mode('OBJECT')
    for o in C.selected_objects:
        o.select_set(False)
    ob.hide_set(False)
    ob.select_set(True)
    C.view_layer.objects.active = ob


def ledge():
    verts, index, faces, roles = [], {}, [], []

    def v(x, y, z):
        if (x, y, z) not in index:
            index[x, y, z] = len(verts)
            verts.append((x * T, y * T, z * T))
        return index[x, y, z]

    for x in range(12):
        for y in range(LEDGE_Y):
            faces.append((v(x, y, 0), v(x + 1, y, 0), v(x + 1, y + 1, 0), v(x, y + 1, 0)))
            roles.append('grass')
        for z in range(CLIFF):           # the cliff faces the courtyard (-Y)
            faces.append((v(x, LEDGE_Y, z), v(x + 1, LEDGE_Y, z), v(x + 1, LEDGE_Y, z + 1), v(x, LEDGE_Y, z + 1)))
            roles.append('rock')
        for y in range(LEDGE_Y, 16):
            faces.append((v(x, y, CLIFF), v(x + 1, y, CLIFF), v(x + 1, y + 1, CLIFF), v(x, y + 1, CLIFF)))
            roles.append('grass')
    for y in range(LEDGE_Y, 16):         # the ledge's rock sides: -X at x 0, +X at x 12
        for z in range(CLIFF):
            faces.append((v(0, y, z), v(0, y, z + 1), v(0, y + 1, z + 1), v(0, y + 1, z)))
            faces.append((v(12, y, z), v(12, y + 1, z), v(12, y + 1, z + 1), v(12, y, z + 1)))
            roles += ['rock', 'rock']
    me = bpy.data.meshes.new(NAME)
    me.from_pydata(verts, [], faces)
    me.update()
    ob = bpy.data.objects.new(NAME, me)
    C.scene.collection.objects.link(ob)
    contract.set_roles(C, ob, roles)
    ps1.write_vertex_colours(me, [(1, 1, 1)] * len(me.vertices), 'Tint', False, 'PS1')
    me.uv_layers.new(name='UVMap')
    activate(ob)
    return ob


def select(ob, kind, test):
    """Select only what `test` accepts: edges by their two end points, faces by their centre (in tiles)."""
    activate(ob)
    mode('EDIT')
    bm = bmesh.from_edit_mesh(ob.data)
    C.tool_settings.mesh_select_mode = (False, kind == 'EDGE', kind == 'FACE')
    bm.select_mode = {kind}
    for seq in (bm.verts, bm.edges, bm.faces):
        for e in seq:
            e.select_set(False)
    n = 0
    if kind == 'EDGE':
        for e in bm.edges:
            if test(*(v.co / T for v in e.verts)):
                e.select_set(True)
                n += 1
    else:
        for f in bm.faces:
            if test(f.calc_center_median() / T):
                f.select_set(True)
                n += 1
    bm.select_flush_mode()
    bmesh.update_edit_mesh(ob.data)
    return n


def near(a, b):
    return abs(a - b) < 1e-4


def battlement_edges(a, b):      # 9 tiles of the ledge's front edge, x 2..11
    return all(near(p.y, LEDGE_Y) and near(p.z, CLIFF) and 2 - 1e-4 < p.x < 11 + 1e-4 for p in (a, b))


def side_edges(a, b):            # the courtyard's right side, y 0..5, at the foot
    return all(near(p.x, 12) and near(p.z, 0) and p.y < 5 + 1e-4 for p in (a, b))


def front_edges(a, b):           # the courtyard's front, x 0..11 (the corner by the stepped wall stays clear)
    return all(near(p.y, 0) and near(p.z, 0) and p.x < 11 + 1e-4 for p in (a, b))


def cave_faces(c):               # 2 x 2 cliff faces, x 5..7, z 0..2
    return near(c.y, LEDGE_Y) and 5 < c.x < 7 and c.z < 2


def level_check(ob):
    activate(ob)
    assert bpy.ops.ps1.check_level_mesh() == {'FINISHED'}
    data = json.loads(ob.get('ps1_level_check', '{}'))
    problems = {k: v for k, v in data.items() if isinstance(v, (int, float)) and v
                and k not in ('faces', 'quads', 'triangles', 'open_edges', 'distance')}
    assert not problems, problems
    return {k: data.get(k, 0) for k in ('faces', 'quads', 'triangles', 'open_edges')}


def components(me):
    parent = list(range(len(me.vertices)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for e in me.edges:
        a, b = find(e.vertices[0]), find(e.vertices[1])
        parent[a] = b
    return len({find(i) for i in range(len(me.vertices))})


def save(active, name, notes, **extra):
    """Save a checkpoint: the scene as it stands, START HERE.txt, a usable view, no local paths."""
    text = bpy.data.texts.get('START HERE.txt') or bpy.data.texts.new('START HERE.txt')
    text.clear()
    text.write('PS1 WORKSHOP · DRESS A LEDGE\n\nSave As your own file.\n' + notes +
               '\n\nOpen the current Workshop from PS1 Tools > Tutorial.\n')
    C.preferences.filepaths.save_version = 0
    C.scene.render.filepath = '/tmp/'
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                sp = area.spaces.active
                sp.region_3d.view_location = Vector((6, 7, 2)) * T
                sp.region_3d.view_distance = 34 * T
                sp.region_3d.view_rotation = Vector((-14, -20, 15)).to_track_quat('Z', 'Y')
                sp.region_3d.view_perspective = 'PERSP'
                sp.shading.type = 'SOLID'
                sp.shading.color_type = 'MATERIAL'
    path = OUT / name
    bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)
    clean, _ = local_paths.clean_blend(path.read_bytes())
    path.write_bytes(clean)
    findings = local_paths.scan(clean, path.name)
    assert not findings, findings
    entry = {'checkpoint': name, 'mode': C.mode, 'active': active.name}
    if C.mode == 'EDIT_MESH':
        entry['select_mode'] = list(C.tool_settings.mesh_select_mode)
    if active.type == 'MESH':
        me = active.data
        if C.mode == 'EDIT_MESH':
            bm = bmesh.from_edit_mesh(me)
            entry.update(vertices=len(bm.verts), faces=len(bm.faces),
                         selected_edges=sum(e.select for e in bm.edges), selected_faces=sum(f.select for f in bm.faces))
        else:
            entry.update(vertices=len(me.vertices), faces=len(me.polygons), components=components(me))
    entry.update(extra)
    report.append(entry)


# --- renders -------------------------------------------------------------------------------------------------

COLOURS = {'floor': (.41, .58, .32, 1), 'cliff': (.61, .53, .40, 1), 'battlement': (.82, .78, .69, 1),
           'stepped': (.70, .48, .36, 1), 'fence': (.55, .38, .22, 1), 'cave': (.40, .37, .44, 1),
           'selected': (.95, .55, .20, 1)}
labels = {}                        # face key -> what built it, kept from stage to stage


def key(me, poly):
    return tuple(round(c / T, 3) for c in poly.center)


def ground(me, poly):
    c, n = poly.center / T, poly.normal
    if n.z > 0.99 and ((near(c.z, 0) and c.y < LEDGE_Y) or (near(c.z, CLIFF) and c.y > LEDGE_Y)):
        return 'floor'
    zs = [me.vertices[i].co.z / T for i in poly.vertices]
    if near(c.y, LEDGE_Y) and n.y < -0.99 and max(zs) <= CLIFF + 1e-4 and min(zs) >= -1e-4:
        return 'cliff'
    return None


def label_new(ob, stage):
    """Name the faces this stage added; floors and cliff cut by a weld stay floor and cliff."""
    me = ob.data
    for poly in me.polygons:
        k = key(me, poly)
        if k not in labels:
            labels[k] = ground(me, poly) or stage


def render(name, ob, pieces=(), arrows=(), selected=None):
    """A Workbench render of a copy of the mesh (and of each live piece as it evaluates), with its edges drawn
    thin, the next step's selection in orange and the drag arrows of `arrows` as blue arrows."""
    if options.no_renders:
        return
    was_active, was_mode = C.active_object, C.mode
    sel_edges, sel_faces = [], set()
    activate(ob)
    if selected == 'EDGE':
        mode('EDIT')
        bm = bmesh.from_edit_mesh(ob.data)
        sel_edges = [(e.verts[0].co.copy(), e.verts[1].co.copy()) for e in bm.edges if e.select]
        mode('OBJECT')
    elif selected == 'FACE':
        mode('EDIT')
        bm = bmesh.from_edit_mesh(ob.data)
        faces = [f for f in bm.faces if f.select]
        sel_faces = {tuple(round(c / T, 3) for c in f.calc_center_median()) for f in faces}
        sel_edges = [(e.verts[0].co.copy(), e.verts[1].co.copy()) for f in faces for e in f.edges
                     if sum(g.select for g in e.link_faces) == 1]
        mode('OBJECT')
    scene = C.scene
    made = []
    mats = {}
    for label, colour in COLOURS.items():
        m = bpy.data.materials.new('Render ' + label)
        m.diffuse_color = colour
        mats[label] = m
    order = list(COLOURS)

    def copy_of(source, label_of):
        me = source.data.copy() if source.type == 'MESH' else bpy.data.meshes.new_from_object(
            source.evaluated_get(C.evaluated_depsgraph_get()))
        me.materials.clear()
        for label in order:
            me.materials.append(mats[label])
        for poly in me.polygons:
            poly.material_index = order.index(label_of(me, poly))
        obj = bpy.data.objects.new('Render ' + source.name, me)
        obj.matrix_world = source.matrix_world
        scene.collection.objects.link(obj)
        made.append(obj)
        return obj

    def mesh_label(me, poly):
        k = key(me, poly)
        return 'selected' if k in sel_faces else labels.get(k) or ground(me, poly) or 'cliff'
    copies = [copy_of(ob, mesh_label)]
    for piece, label in pieces:
        copies.append(copy_of(piece, lambda me, poly, label=label: label))
    for o in scene.objects:
        if o not in made:
            o.hide_render = True

    def lines(label, pairs, radius, colour):
        curve = bpy.data.curves.new(label, 'CURVE')
        curve.dimensions = '3D'
        curve.bevel_depth = radius * T
        curve.bevel_resolution = 0
        for a, b in pairs:
            spl = curve.splines.new('POLY')
            spl.points.add(1)
            for q, p in zip(spl.points, (a, b)):
                q.co = (*p, 1)
        mat = bpy.data.materials.new(label)
        mat.diffuse_color = colour
        curve.materials.append(mat)
        obj = bpy.data.objects.new(label, curve)
        scene.collection.objects.link(obj)
        made.append(obj)
    for obj in copies:
        M = obj.matrix_world
        lines('Mesh edges', [(M @ obj.data.vertices[e.vertices[0]].co, M @ obj.data.vertices[e.vertices[1]].co)
                             for e in obj.data.edges], .008, (.16, .19, .14, 1))
    if sel_edges:
        M = ob.matrix_world
        lines('Selected edges', [(M @ a, M @ b) for a, b in sel_edges], .045, (1, .35, .035, 1))
    for piece in arrows:
        for handle in live_handles.handles_for(piece):
            framed = handle.frame(piece)
            if framed is None:
                continue
            tip = live_handles.tip(piece, handle)
            axis = framed[1].normalized()
            lines('Arrow ' + handle.id, [(tip, tip + axis * 1.1 * T)], .05, (.16, .45, .95, 1))
            cone = bpy.data.meshes.new('Arrow head')
            bm = bmesh.new()
            bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=.22 * T, radius2=0, depth=.5 * T)
            bm.to_mesh(cone)
            bm.free()
            cone.materials.append(bpy.data.materials.get('Arrow ' + handle.id))
            head = bpy.data.objects.new('Arrow head', cone)
            head.location = tip + axis * 1.35 * T
            head.rotation_euler = axis.to_track_quat('Z', 'Y').to_euler()
            scene.collection.objects.link(head)
            made.append(head)
    camdata = bpy.data.cameras.new('Preview camera')
    cam = bpy.data.objects.new('Preview camera', camdata)
    scene.collection.objects.link(cam)
    made.append(cam)
    focus = Vector((5.6, 7.2, 2.2)) * T
    cam.location = focus + Vector((-15, -21, 14)) * T
    cam.rotation_euler = (focus - cam.location).to_track_quat('-Z', 'Y').to_euler()
    camdata.type = 'ORTHO'
    camdata.ortho_scale = 21.5 * T
    scene.camera = cam
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 1100, 760, 100
    shading = scene.display.shading
    shading.light = 'STUDIO'
    shading.color_type = 'MATERIAL'
    shading.show_shadows = True
    shading.show_cavity = True
    shading.cavity_type = 'BOTH'
    shading.show_object_outline = False
    shading.background_type = 'WORLD'
    scene.world = scene.world or bpy.data.worlds.new('World')
    scene.world.color = (.84, .86, .80)
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(ART / (name + '.png'))
    bpy.ops.render.render(write_still=True)
    png = ART / (name + '.png')
    clean, _ = local_paths.clean_png(png.read_bytes())
    png.write_bytes(clean)
    subprocess.run([options.image_python, str(WEBP_CONVERTER), str(png)], check=True)
    for obj in made:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and data.users == 0:
            if isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)
            elif isinstance(data, bpy.types.Camera):
                bpy.data.cameras.remove(data)
            else:
                bpy.data.curves.remove(data)
    for m in list(bpy.data.materials):
        if m.users == 0 and (m.name.startswith(('Render ', 'Mesh edges', 'Selected edges', 'Arrow '))):
            bpy.data.materials.remove(m)
    for o in scene.objects:
        o.hide_render = False
    scene.render.filepath = '/tmp/'
    scene.camera = None
    activate(was_active)             # back as the step left it: the next builder needs its Edit Mode selection
    if was_mode == 'EDIT_MESH':
        mode('EDIT')


# --- the lesson ----------------------------------------------------------------------------------------------

ob = ledge()
label_new(ob, 'cliff')
start = level_check(ob)
assert select(ob, 'EDGE', battlement_edges) == 9
save(ob, '01-battlement-edges.blend',
     'STEP 1: Battlement from Edges. Nine edges of the ledge\'s front edge (where the ledge meets the top of the cliff) '
     'is selected in Edge Select. Right-click > PS1 Tools > Build from Edges > Battlement from Edges, Style Parapet.',
     check=start)
render('ledge-start', ob, selected='EDGE')

assert bpy.ops.ps1.battlement_from_edges('EXEC_DEFAULT', style='PARAPET') == {'FINISHED'}
battlement = C.active_object
assert battlement.type == 'CURVE' and [h.id for h in live_handles.handles_for(battlement)] == \
    ['height', 'merlon', 'thickness', 'end'], [h.id for h in live_handles.handles_for(battlement)]
save(battlement, '02-live-battlement.blend',
     'STEP 2: the live battlement is selected in Object Mode. Drag its blue arrows (wall height, merlon height, '
     'thickness, the far end), or press Tab to edit its guide. Then Sidebar (N) > PS1 Tools > Start Here > '
     'Bake and Join into ' + NAME + '.', arrows=[h.id for h in live_handles.handles_for(battlement)])
render('ledge-battlement', ob, pieces=[(battlement, 'battlement')], arrows=[battlement])

assert bpy.ops.ps1.live_bake_join() == {'FINISHED'}
assert C.active_object == ob and battlement.hide_get()
label_new(ob, 'battlement')
joined = level_check(ob)
assert select(ob, 'EDGE', side_edges) == 5
save(ob, '03-stepped-wall-edges.blend',
     'STEP 3: Wall from Edges. The battlement is baked and welded into the ledge. The courtyard\'s right side '
     '(5 edges at the foot) is selected: Direction Up, Height 1, Height at End 3, Step 0.5.', check=joined)
render('ledge-joined', ob, selected='EDGE')

assert bpy.ops.ps1.wall_from_edges('EXEC_DEFAULT', direction='UP', height=1.0, height_end=3.0,
                                       step=0.5) == {'FINISHED'}
mode('OBJECT')
label_new(ob, 'stepped')
stepped = level_check(ob)
assert select(ob, 'EDGE', front_edges) == 11
save(ob, '04-fence-edges.blend',
     'STEP 4: Fence from Edges. The stepped wall is built. The courtyard\'s front edge (11 edges) is selected: '
     'Right-click > PS1 Tools > Build from Edges > Fence from Edges, then Bake and Join.', check=stepped)
render('ledge-stepped', ob, selected='EDGE')

assert bpy.ops.ps1.fence_from_edges('EXEC_DEFAULT') == {'FINISHED'}
fence = C.active_object
assert fence.type == 'CURVE' and [h.id for h in live_handles.handles_for(fence)] == ['height', 'end']
assert bpy.ops.ps1.live_bake_join() == {'FINISHED'}
label_new(ob, 'fence')
fenced = level_check(ob)
assert select(ob, 'FACE', cave_faces) == 4
save(ob, '05-cave-faces.blend',
     'STEP 5: Live Cave from Opening. The fence is baked and welded. Four cliff faces (2 x 2, at the foot of the '
     'cliff) are selected in Face Select: Right-click > PS1 Tools > Build from Edges > Live Cave from Opening.',
     check=fenced)
render('ledge-fence', ob, selected='FACE')

assert bpy.ops.ps1.live_cave_from_opening('EXEC_DEFAULT') == {'FINISHED'}
cave = C.active_object
assert cave.type == 'CURVE' and [h.id for h in live_handles.handles_for(cave)][:3] == ['height', 'width', 'end']
label_new(ob, 'cave')        # the cliff round the opening, cut to the mouth
render('ledge-cave', ob, pieces=[(cave, 'cave')], arrows=[cave])
assert bpy.ops.ps1.live_bake_join() == {'FINISHED'}
label_new(ob, 'cave')
finished = level_check(ob)
activate(ob)
# One mesh: everything welds into the ledge except the fence rails, separate bars resting against the posts
# (8 vertices each, two per span)
parts = components(ob.data)
assert parts == 11, parts
save(ob, '06-finished.blend',
     'FINISHED: one mesh. Battlement, stepped wall, fence and cave are welded into the ledge; Check Level Mesh finds '
     'nothing to fix. The fence rails are separate bars resting against their posts. The live guides are kept, hidden '
     '(Outliner): edit one and Bake and Join again to replace its bake.', check=finished)
render('ledge-finished', ob)

(OUT / 'validation.json').write_text(json.dumps({'blender': bpy.app.version_string, 'tile_size': T,
                                                 'checkpoints': report}, indent=2) + '\n', encoding='utf-8')
print('LEDGE_OK', json.dumps(report))
sys.stdout.flush()
os._exit(0)
