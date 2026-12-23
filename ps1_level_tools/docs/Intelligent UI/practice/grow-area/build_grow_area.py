"""Generate the "Grow and tidy an area" lesson's checkpoints and Workbench renders.

The scene is one mesh, Growing terrace: a 6 x 4 grass floor (1-tile quads, with a stray half-tile loop cut across it
at y 2.5) at height 0, and in front of it, 1 tile up, a 4 x 3 landing brought in from elsewhere: half-tile squares
cut into triangles. The lesson then:

    Add Area off Edge, Wall, up 2 level steps        from the floor's front edge; the far edge is left selected
    Smart Build carries on: Add Area off Edge, Steps  from that far edge, up 2 more
    ... and Bank, down 2                              the third terrace, back to the landing's height
    Triangles to Quads, then Tidy Quads               on the landing: 96 triangles, 48 half-tile quads, 12 tiles
    Stitch Edges                                      the last far edge (6 edges) to the landing (4 edges)
    Dissolve Loop Safely                              the stray loop on the first floor
    Check Level Mesh                                  nothing to fix

Run with the bpy 5.2 module (or background Blender 5.2) from anywhere; a Pillow-enabled Python converts the
renders to WebP:

    python build_grow_area.py -- --image-python /path/to/python-with-pillow

Saves only beside this script: the checkpoints, renders/ and validation.json.
"""
from pathlib import Path
import sys

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT.parent))
import lesson_kit as K  # noqa: E402

C, T, options = K.start(OUT, 'Generate the grow-and-tidy lesson checkpoints and WebP renders.')
import bpy  # noqa: E402
import bmesh  # noqa: E402
from ps1_level_tools import edit_smart  # noqa: E402

NAME = 'Growing terrace'
LOOP_Y = 2.5
cp = K.Checkpoints(OUT, 'Grow and tidy an area', T, ((3, -5, 1), 34, (16, 20, 22)))
art = K.Renders(OUT, options, T, {'floor': (.41, .58, .32, 1), 'wall': (.61, .53, .40, 1),
                                  'steps': (.72, .66, .55, 1), 'bank': (.70, .60, .38, 1),
                                  'landing': (.55, .67, .74, 1), 'stitch': (.86, .80, .45, 1)},
                ((3, -5, 1), (16, 20, 22), 25))


def near(a, b):
    return abs(a - b) < 1e-4


def build():
    verts, index, faces = [], {}, []

    def v(x, y, z):
        k = (round(x, 4), round(y, 4), round(z, 4))
        if k not in index:
            index[k] = len(verts)
            verts.append((x, y, z))
        return index[k]
    rows = [0, 1, 2, LOOP_Y, 3, 4]                    # the stray loop cut at y 2.5
    for x in range(6):
        for a, b in zip(rows, rows[1:]):
            faces.append((v(x, a, 0), v(x + 1, a, 0), v(x + 1, b, 0), v(x, b, 0)))
    for i in range(8):                                # the landing: 4 x 3 tiles of half-tile squares, 1 tile up
        for j in range(6):
            x, y = 1 + i * .5, -14 + j * .5
            faces.append((v(x, y, 1), v(x + .5, y, 1), v(x + .5, y + .5, 1), v(x, y + .5, 1)))
    ob = K.mesh(NAME, verts, faces, 'grass', T)
    bm = bmesh.new()                                  # ... cut into triangles, as an import often is
    bm.from_mesh(ob.data)
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if f.calc_center_median().z > .5 * T], quad_method='FIXED')
    bm.to_mesh(ob.data)
    bm.free()
    return ob


def by_normal(me, poly):
    n = poly.normal
    if abs(n.z) > .99:
        return 'landing' if poly.center.z > .5 * T and poly.center.y < -10.5 * T else 'floor'
    return 'wall'


def first_offer():
    return [o.idname for o in edit_smart.analyse(C)[1]][:1]


def front(a, b):
    return all(near(p.y, 0) and near(p.z, 0) for p in (a, b))


ob = build()
art.label_new(ob, by_normal)
start = K.level_check(ob)
assert K.select(ob, 'EDGE', front, T) == 6
cp.save(ob, '01-floor-edge.blend',
        'STEP 2: Add Area off Edge. The floor\'s front edge (6 edges) is selected in Edge Select. Right-click > PS1 '
        'Tools > Build from Edges > Add Area off Edge (or Shift+Q). F9: Depth 2, Height Change 2, Edge Treatment Wall.',
        check=start)
art.render('grow-start', meshes=[ob], selected='EDGE')

# 1 · a wall terrace, the far edge selected for the next one
assert bpy.ops.ps1.add_area_from_edge(depth=2.0, height_steps=2, edge='WALL') == {'FINISHED'}
far = K.selected_edges(ob, T)
assert len(far) == 6 and all(near(p[1], -2) and near(p[2], 1) for e in far for p in e), far
assert first_offer() == ['ps1.add_area_from_edge'], first_offer()
art.label_new(ob, by_normal)
K.mode('OBJECT')
wall = K.level_check(ob)
assert K.select(ob, 'EDGE', lambda a, b: all(near(p.y, -2) and near(p.z, 1) for p in (a, b)), T) == 6
assert first_offer() == ['ps1.add_area_from_edge'], first_offer()        # remembered on the mesh, saved with it
cp.save(ob, '02-far-edge.blend',
        'STEP 3: carry on. The wall terrace is built and its far edge is selected. Shift+Q: Add Area off Edge is offered '
        'first (the mesh remembers the far edge it left). F9: Edge Treatment Steps.', check=wall)
art.render('grow-wall', meshes=[ob], selected='EDGE')

# 2 · steps up, then a bank down to the landing's height
assert bpy.ops.ps1.add_area_from_edge(depth=2.0, height_steps=2, edge='STEPS') == {'FINISHED'}
art.label_new(ob, lambda me, poly: 'floor' if abs(poly.normal.z) > .99 and near(poly.center.z / T, 2)
              and poly.center.y < -3.9 * T else 'steps')
far = K.selected_edges(ob, T)
assert len(far) == 6 and all(near(p[1], -6) and near(p[2], 2) for e in far for p in e), far
assert first_offer() == ['ps1.add_area_from_edge'], first_offer()
assert bpy.ops.ps1.add_area_from_edge(depth=2.0, height_steps=-2, edge='BANK') == {'FINISHED'}
art.label_new(ob, lambda me, poly: 'floor' if abs(poly.normal.z) > .99 else 'bank')
far = K.selected_edges(ob, T)
FAR_Y = far[0][0][1]
assert len(far) == 6 and all(near(p[1], FAR_Y) and near(p[2], 1) for e in far for p in e), far
K.mode('OBJECT')
areas = K.level_check(ob)
assert K.select(ob, 'FACE', lambda c: c.y < -10.5 and c.z > .5, T) == 96
cp.save(ob, '03-landing-faces.blend',
        'STEP 5: Triangles to Quads, then Tidy Quads. Three terraces are built (wall, steps, bank). The landing\'s 96 '
        'triangles are selected in Face Select: right-click > PS1 Tools > Repair > Triangles to Quads, then (with the '
        'landing still selected) Tidy Quads, Keep Tile Lines on.', check=areas, far_edge_y=FAR_Y)
art.render('grow-areas', meshes=[ob], selected='FACE')

# 3 · tidy the landing
assert bpy.ops.ps1.triangles_to_quads() == {'FINISHED'}
K.mode('OBJECT')
quads = K.level_check(ob)
assert K.select(ob, 'FACE', lambda c: c.y < -10.5 and c.z > .5, T) == 48
assert bpy.ops.ps1.tidy_quads() == {'FINISHED'}
art.label_new(ob, lambda me, poly: 'landing')
K.mode('OBJECT')
tidy = K.level_check(ob)


def runs(a, b):
    return (all(near(p.y, FAR_Y) and near(p.z, 1) for p in (a, b)) or
            all(near(p.y, -11) and near(p.z, 1) for p in (a, b)))


assert K.select(ob, 'EDGE', runs, T) == 10
cp.save(ob, '04-stitch-runs.blend',
        'STEP 7: Stitch Edges. The landing is 12 one-tile quads now. The bank\'s far edge (6 edges) and the landing\'s '
        'back edge (4 edges) are selected: right-click > PS1 Tools > Build from Edges > Stitch Edges.',
        check=tidy, triangles_to_quads=quads)
art.render('grow-tidied', meshes=[ob], selected='EDGE')

# 4 · stitch, then dissolve the stray loop
assert bpy.ops.ps1.stitch_edges() == {'FINISHED'}
art.label_new(ob, lambda me, poly: 'stitch')
K.mode('OBJECT')
stitched = K.level_check(ob)
assert K.select(ob, 'EDGE', lambda a, b: near(a.y, LOOP_Y) and near(b.y, LOOP_Y), T) == 6
cp.save(ob, '05-stray-loop.blend',
        'STEP 8: Dissolve Loop Safely. The landing is stitched on. The stray loop across the first floor (6 edges at '
        'y 2.5) is selected: right-click > PS1 Tools > Repair > Dissolve Loop Safely.', check=stitched)
art.render('grow-stitched', meshes=[ob], selected='EDGE')

assert bpy.ops.ps1.dissolve_loop_safe() == {'FINISHED'}
art.label_new(ob, lambda me, poly: 'floor')
finished = K.level_check(ob)
K.activate(ob)
cp.save(ob, '06-finished.blend',
        'FINISHED: three terraces off the first floor, the landing tidied and stitched on, the stray loop gone. Check '
        'Level Mesh finds nothing to fix.', check=finished)
art.render('grow-finished', meshes=[ob])
K.finish(OUT, T, cp.report, 'GROW_OK')
