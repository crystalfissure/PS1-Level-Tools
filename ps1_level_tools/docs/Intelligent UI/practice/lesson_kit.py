"""Shared helpers for the practice builders of the lessons (mountains/, grow-area/, draw-level/).

Each builder runs the lesson's real operators on a prepared scene, saves the checkpoints a person opens (with
START HERE.txt, a usable view and no local paths), records what each checkpoint holds in validation.json, and
renders the stages with Workbench for the browser lab. Run a builder with the bpy 5.2 module (or background
Blender 5.2): the checkpoints must be saved by the oldest supported Blender.

Not shipped: only the files lesson-assets.json lists go into the add-on package.
"""
from pathlib import Path
import json
import os
import subprocess
import sys
import traceback

import bpy
import bmesh
from mathutils import Vector

WORKSHOP = Path(__file__).resolve().parents[1]          # docs/Intelligent UI
ADDON = WORKSHOP.parents[1]                              # ps1_level_tools
WEBP_CONVERTER = WORKSHOP / 'webp_assets.py'


def _stop(kind, value, tb):
    # After a Workbench render the bpy module can hang on exit; leave at once, failure or success
    traceback.print_exception(kind, value, tb)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1)


def start(out, description):
    """Factory settings, the add-on registered, the command line read. Returns (context, tile, options)."""
    import argparse
    sys.excepthook = _stop
    sys.path.insert(0, str(ADDON.parent))
    sys.path.insert(0, str(ADDON.parent / 'tools'))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import ps1_level_tools as ps1
    ps1.register()
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--image-python', help='Python executable with Pillow, used for the WebP step')
    parser.add_argument('--no-renders', action='store_true', help='checkpoints and validation only')
    options = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    if not options.no_renders and not options.image_python:
        parser.error('--image-python is needed for the renders (or pass --no-renders)')
    (out / 'renders').mkdir(exist_ok=True)
    return bpy.context, ps1.tile_size(bpy.context), options


def finish(out, tile, report, tag):
    (out / 'validation.json').write_text(json.dumps({'blender': bpy.app.version_string, 'tile_size': tile,
                                                     'checkpoints': report}, indent=2) + '\n', encoding='utf-8')
    print(tag, json.dumps(report))
    sys.stdout.flush()
    os._exit(0)


def mode(value):
    C = bpy.context
    if C.object and C.object.mode != value:
        bpy.ops.object.mode_set(mode=value)


def activate(ob, *others):
    """Object Mode, `ob` active and selected (with `others` selected too)."""
    C = bpy.context
    mode('OBJECT')
    for o in C.selected_objects:
        o.select_set(False)
    for o in (ob,) + others:
        o.hide_set(False)
        o.select_set(True)
    C.view_layer.objects.active = ob


def deselect_all(active=None):
    C = bpy.context
    mode('OBJECT')
    for o in C.selected_objects:
        o.select_set(False)
    C.view_layer.objects.active = active


def select(ob, kind, test, tile):
    """Mesh Edit Mode on `ob` with only what `test` accepts selected: edges by their two end points, faces by their
    centre (in tiles). Returns how many."""
    activate(ob)
    mode('EDIT')
    bm = bmesh.from_edit_mesh(ob.data)
    bpy.context.tool_settings.mesh_select_mode = (False, kind == 'EDGE', kind == 'FACE')
    bm.select_mode = {kind}
    for seq in (bm.verts, bm.edges, bm.faces):
        for e in seq:
            e.select_set(False)
    n = 0
    if kind == 'EDGE':
        for e in bm.edges:
            if test(*(v.co / tile for v in e.verts)):
                e.select_set(True)
                n += 1
    else:
        for f in bm.faces:
            if test(f.calc_center_median() / tile):
                f.select_set(True)
                n += 1
    bm.select_flush_mode()
    bmesh.update_edit_mesh(ob.data)
    return n


def selected_edges(ob, tile):
    bm = bmesh.from_edit_mesh(ob.data)
    return [tuple(tuple(round(c, 4) for c in v.co / tile) for v in e.verts) for e in bm.edges if e.select]


PROBLEMS = ('faces', 'quads', 'triangles', 'open_edges', 'distance')


def level_check(ob):
    """Check Level Mesh on `ob` (left active in Object Mode); asserts nothing is to fix, returns the counts."""
    activate(ob)
    assert bpy.ops.ps1.check_level_mesh() == {'FINISHED'}
    data = json.loads(ob.get('ps1_level_check', '{}'))
    problems = {k: v for k, v in data.items() if isinstance(v, (int, float)) and v and k not in PROBLEMS}
    assert not problems, problems
    return {k: data.get(k, 0) for k in ('faces', 'quads', 'triangles', 'open_edges')}


def surface_audit(ob):
    """Check Level Mesh's audit of what a live piece (a curve with a generator) evaluates to."""
    from ps1_level_tools import mesh_workshop
    C = bpy.context
    C.view_layer.update()
    graph = C.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(graph), depsgraph=graph)
    bm = bmesh.new()
    bm.from_mesh(me)
    r = mesh_workshop.level_audit(C, ob, bm, hidden=True)
    bm.free()
    top = max((ob.matrix_world @ v.co).z for v in me.vertices)
    bpy.data.meshes.remove(me)
    bad = {k: r[k] for k in ('tees', 'hidden', 'over_shared_edges', 'ngons', 'inconsistent_edges', 'degenerate')
           if r[k]}
    assert not bad, bad
    return {'faces': r['faces'], 'quads': r['quads'], 'triangles': r['triangles'], 'top': top}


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


def tile_uvs(me, tile):
    """Tile UVs as the builders give them: world position in tiles along the face's main axis, so neighbouring faces
    of one surface share their UVs (a new UV map would put every face on its own square: a UV break on every edge)."""
    uv = me.uv_layers.active or me.uv_layers.new(name='UVMap')
    for p in me.polygons:
        n = p.normal
        for li in p.loop_indices:
            co = me.vertices[me.loops[li].vertex_index].co / tile
            if abs(n.z) >= max(abs(n.x), abs(n.y)):
                uv.data[li].uv = (co.x, co.y)
            elif abs(n.x) >= abs(n.y):
                uv.data[li].uv = (co.y, co.z)
            else:
                uv.data[li].uv = (co.x, co.z)


def mesh(name, verts, faces, roles, tile):
    """A level mesh as the add-on makes them: surface roles, a float Tint (0.5, neutral), tile UVs."""
    import ps1_level_tools as ps1
    from ps1_level_tools import contract
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(c * tile for c in v) for v in verts], [], faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    contract.set_roles(bpy.context, ob, roles if isinstance(roles, list) else [roles] * len(me.polygons))
    ps1.write_vertex_colours(me, [(1, 1, 1)] * len(me.vertices), 'Tint', False, 'PS1')
    tile_uvs(me, tile)
    activate(ob)
    return ob


class Checkpoints:
    """Saves the checkpoints of one lesson and records them for validation.json and the lesson test."""

    def __init__(self, out, title, tile, view):
        self.out, self.title, self.tile, self.view = out, title, tile, view
        self.report = []

    def save(self, active, name, notes, **extra):
        import local_paths
        C = bpy.context
        text = bpy.data.texts.get('START HERE.txt') or bpy.data.texts.new('START HERE.txt')
        text.clear()
        text.write(f'PS1 WORKSHOP · {self.title.upper()}\n\nSave As your own file.\n' + notes +
                   '\n\nOpen the current Workshop from PS1 Tools > Tutorial.\n')
        C.preferences.filepaths.save_version = 0
        C.scene.render.filepath = '/tmp/'
        location, distance, direction = self.view
        for screen in bpy.data.screens:
            for area in screen.areas:
                if area.type == 'VIEW_3D':
                    sp = area.spaces.active
                    sp.region_3d.view_location = Vector(location) * self.tile
                    sp.region_3d.view_distance = distance * self.tile
                    sp.region_3d.view_rotation = Vector(direction).to_track_quat('Z', 'Y')
                    sp.region_3d.view_perspective = 'PERSP'
                    sp.shading.type = 'SOLID'
                    sp.shading.color_type = 'MATERIAL'
                    sp.clip_end = max(sp.clip_end, 400 * self.tile)
        path = self.out / name
        bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)
        clean, _ = local_paths.clean_blend(path.read_bytes())
        path.write_bytes(clean)
        findings = local_paths.scan(clean, path.name)
        assert not findings, findings
        entry = {'checkpoint': name, 'mode': C.mode, 'active': active.name if active else None,
                 'selected': sorted(o.name for o in C.selected_objects)}
        if C.mode == 'EDIT_MESH':
            entry['select_mode'] = list(C.tool_settings.mesh_select_mode)
        if active is not None and active.type == 'MESH':
            me = active.data
            if C.mode == 'EDIT_MESH':
                bm = bmesh.from_edit_mesh(me)
                entry.update(vertices=len(bm.verts), faces=len(bm.faces), selected_edges=sum(e.select for e in bm.edges),
                             selected_faces=sum(f.select for f in bm.faces))
            else:
                entry.update(vertices=len(me.vertices), faces=len(me.polygons), components=components(me))
        entry.update(extra)
        self.report.append(entry)


class Renders:
    """Workbench renders of the lesson stages: a copy of each mesh (live pieces as they evaluate) coloured by what
    built each face, thin edges, the next step's selection in orange and drag arrows in blue."""

    EDGE = (.16, .19, .14, 1)

    def __init__(self, out, options, tile, colours, camera):
        self.out, self.options, self.tile = out, options, tile
        self.colours = dict(colours, selected=(.95, .55, .20, 1))
        self.camera = camera            # (focus, offset from the focus, ortho scale), in tiles
        self.labels = {}

    def key(self, poly):
        return tuple(round(c / self.tile, 3) for c in poly.center)

    def label_new(self, ob, label_of):
        """Name the faces of `ob` not named yet: label_of(mesh, polygon) -> a colour name."""
        if ob.mode == 'EDIT':
            ob.update_from_editmode()
        me = ob.data
        for poly in me.polygons:
            k = self.key(poly)
            if k not in self.labels:
                self.labels[k] = label_of(me, poly)

    def render(self, name, meshes=(), pieces=(), arrows=(), selected=None, edges=True, camera=None, edge_scale=1.0):
        """meshes: level meshes, faces coloured by their labels; pieces: (object, colour name), evaluated;
        selected: 'EDGE' or 'FACE' to draw the Edit Mode selection of the first mesh; arrows: live pieces."""
        if self.options.no_renders:
            return
        C = bpy.context
        camera = camera or self.camera
        T = self.tile
        was_active, was_mode = C.active_object, C.mode
        was_selected = list(C.selected_objects)
        sel_edges, sel_faces = [], set()
        if selected and meshes:
            ob = meshes[0]
            activate(ob)
            mode('EDIT')
            bm = bmesh.from_edit_mesh(ob.data)
            if selected == 'EDGE':
                sel_edges = [(e.verts[0].co.copy(), e.verts[1].co.copy()) for e in bm.edges if e.select]
            else:
                faces = [f for f in bm.faces if f.select]
                sel_faces = {tuple(round(c / T, 3) for c in f.calc_center_median()) for f in faces}
                sel_edges = [(e.verts[0].co.copy(), e.verts[1].co.copy()) for f in faces for e in f.edges
                             if sum(g.select for g in e.link_faces) == 1]
            mode('OBJECT')
        scene = C.scene
        made, mats = [], {}
        order = list(self.colours)
        for label, colour in self.colours.items():
            m = bpy.data.materials.new('Render ' + label)
            m.diffuse_color = colour
            mats[label] = m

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
            k = self.key(poly)
            return 'selected' if k in sel_faces else self.labels.get(k, order[0])
        copies = [copy_of(ob, mesh_label) for ob in meshes]
        copies += [copy_of(piece, lambda me, poly, label=label: label) for piece, label in pieces]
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
        radius = .008 * max(1.0, camera[2] / 22) * edge_scale
        if edges:
            for obj in copies:
                M = obj.matrix_world
                lines('Mesh edges', [(M @ obj.data.vertices[e.vertices[0]].co, M @ obj.data.vertices[e.vertices[1]].co)
                                     for e in obj.data.edges], radius, self.EDGE)
        if sel_edges:
            M = meshes[0].matrix_world
            lines('Selected edges', [(M @ a, M @ b) for a, b in sel_edges], .045 * max(1.0, camera[2] / 30),
                  (1, .35, .035, 1))
        from ps1_level_tools import live_handles
        size = max(1.0, camera[2] / 30)
        for piece in arrows:
            for handle in live_handles.handles_for(piece):
                framed = handle.frame(piece)
                if framed is None:
                    continue
                tip = live_handles.tip(piece, handle)
                axis = framed[1].normalized()
                lines('Arrow ' + handle.id, [(tip, tip + axis * 1.1 * size * T)], .05 * size, (.16, .45, .95, 1))
                cone = bpy.data.meshes.new('Arrow head')
                bm = bmesh.new()
                bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=.22 * size * T, radius2=0,
                                      depth=.5 * size * T)
                bm.to_mesh(cone)
                bm.free()
                cone.materials.append(bpy.data.materials.get('Arrow ' + handle.id))
                head = bpy.data.objects.new('Arrow head', cone)
                head.location = tip + axis * 1.35 * size * T
                head.rotation_euler = axis.to_track_quat('Z', 'Y').to_euler()
                scene.collection.objects.link(head)
                made.append(head)
        camdata = bpy.data.cameras.new('Preview camera')
        cam = bpy.data.objects.new('Preview camera', camdata)
        scene.collection.objects.link(cam)
        made.append(cam)
        focus, offset, scale = camera
        focus = Vector(focus) * T
        cam.location = focus + Vector(offset) * T
        cam.rotation_euler = (focus - cam.location).to_track_quat('-Z', 'Y').to_euler()
        camdata.type = 'ORTHO'
        camdata.ortho_scale = scale * T
        camdata.clip_end = 1000 * T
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
        png = self.out / 'renders' / (name + '.png')
        scene.render.filepath = str(png)
        bpy.ops.render.render(write_still=True)
        import local_paths
        clean, _ = local_paths.clean_png(png.read_bytes())
        png.write_bytes(clean)
        subprocess.run([self.options.image_python, str(WEBP_CONVERTER), str(png)], check=True)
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
            if m.users == 0 and m.name.startswith(('Render ', 'Mesh edges', 'Selected edges', 'Arrow ')):
                bpy.data.materials.remove(m)
        for o in scene.objects:
            o.hide_render = False
        scene.render.filepath = '/tmp/'
        scene.camera = None
        # back as the step left it: the next builder needs its selection and mode
        mode('OBJECT')
        for o in C.selected_objects:
            o.select_set(False)
        for o in was_selected:
            o.select_set(True)
        C.view_layer.objects.active = was_active
        if was_mode == 'EDIT_MESH' and was_active is not None:
            mode('EDIT')
