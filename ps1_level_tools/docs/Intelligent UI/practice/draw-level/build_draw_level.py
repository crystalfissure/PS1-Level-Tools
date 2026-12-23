"""Generate the "Draw pieces on the level" lesson's checkpoints and Workbench renders.

The scene is one mesh, Cliff-top level: 12 x 6 tiles of grass at height 0, a 2-tile rock cliff along y 6 and a
12 x 6 ledge on top, all 1-tile quads. The lesson clicks points with Draw on the Level (here: the points those clicks
give, on tile corners, at the height of the surface clicked) and welds each piece in:

    a Battlement (Castle Wall), a closed loop round a 5 x 3 yard  four clicks, C, Enter; Bake and Join
    a Fence along the ledge, 3 tiles back from the rim             F, two clicks, Enter; Bake and Join
    a Stair Flight from the ground up to the rim                   S, two clicks (the second makes it); Bake and Join

and Check Level Mesh is clean after each. Run with the bpy 5.2 module (or background Blender 5.2) from anywhere; a
Pillow-enabled Python converts the renders to WebP:

    python build_draw_level.py -- --image-python /path/to/python-with-pillow

Saves only beside this script: the checkpoints, renders/ and validation.json.
"""
from pathlib import Path
import json
import sys

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT.parent))
import lesson_kit as K  # noqa: E402

C, T, options = K.start(OUT, 'Generate the Draw on the Level lesson checkpoints and WebP renders.')
import bpy  # noqa: E402
from ps1_level_tools import live_handles  # noqa: E402

NAME = 'Cliff-top level'
# The points the lesson's clicks give (tiles): corners of the yard, the fence line, the flight's two ends
YARD = [(1, 1, 0), (6, 1, 0), (6, 4, 0), (1, 4, 0)]
FENCE = [(1, 9, 2), (11, 9, 2)]
FLIGHT = [(10, 2, 0), (10, 6, 2)]
cp = K.Checkpoints(OUT, 'Draw pieces on the level', T, ((6, 5, 1), 30, (-12, -20, 16)))
art = K.Renders(OUT, options, T, {'floor': (.41, .58, .32, 1), 'cliff': (.61, .53, .40, 1),
                                  'battlement': (.82, .78, .69, 1), 'fence': (.55, .38, .22, 1),
                                  'stairs': (.80, .60, .38, 1)},
                ((6, 6, 1), (-14, -21, 15), 19))


def level():
    verts, index, faces, roles = [], {}, [], []

    def v(x, y, z):
        if (x, y, z) not in index:
            index[x, y, z] = len(verts)
            verts.append((x, y, z))
        return index[x, y, z]
    for x in range(12):
        for y in range(12):
            z = 0 if y < 6 else 2
            if y == 6:
                for zz in range(2):
                    faces.append((v(x, 6, zz), v(x + 1, 6, zz), v(x + 1, 6, zz + 1), v(x, 6, zz + 1)))
                    roles.append('rock')
            faces.append((v(x, y, z), v(x + 1, y, z), v(x + 1, y + 1, z), v(x, y + 1, z)))
            roles.append('grass')
    return K.mesh(NAME, verts, faces, roles, T)


def ground(me, poly, piece=None):
    """Floors and the cliff stay floor and cliff where a weld cut them; anything else is the new piece."""
    c = poly.center / T
    if abs(poly.normal.z) > .99 and (abs(c.z) < 1e-3 or abs(c.z - 2) < 1e-3):
        return 'floor'
    if abs(c.y - 6) < 1e-3 and abs(poly.normal.y) > .99 and -1e-3 < c.z < 2 + 1e-3:
        return 'cliff'
    return piece or 'cliff'


def draw(kind, pts, closed=False, **kw):
    """What Draw on the Level does after the clicks: the operator with the points they gave."""
    points = json.dumps([[c * T for c in p] for p in pts])
    assert bpy.ops.ps1.draw_on_level('EXEC_DEFAULT', kind=kind, closed=closed, points=points,
                                     target=NAME, **kw) == {'FINISHED'}
    return C.active_object


ob = level()
art.label_new(ob, ground)
start = K.level_check(ob)
cp.save(ob, '01-level.blend',
        'STEP 1: Draw on the Level. The level mesh is selected in Object Mode. Sidebar (N) > PS1 Tools > Start Here > '
        'Draw on the Level, then click the four corners of the yard on the ground (tiles 1,1 / 6,1 / 6,4 / 1,4), '
        'press C to close the loop and Enter.', check=start)
art.render('draw-start', meshes=[ob])

wall = draw('BATTLEMENT', YARD, closed=True)
handles = [h.label for h in live_handles.handles_for(wall)]
assert handles == ['Wall Height', 'Merlon Height', 'Thickness', 'Guide End'], handles
art.render('draw-battlement', meshes=[ob], pieces=[(wall, 'battlement')], arrows=[wall])
assert bpy.ops.ps1.live_bake_join() == {'FINISHED'}
art.label_new(ob, lambda me, poly: ground(me, poly, 'battlement'))
walled = K.level_check(ob)
cp.save(ob, '02-walled.blend',
        'STEP 4: the castle wall is baked and welded into the level. Draw on the Level again, press F for a Fence, click '
        'two points along the ledge 3 tiles back from the rim (tiles 1,9 and 11,9), Enter, then Bake and Join.',
        check=walled, battlement_arrows=handles)

fence = draw('FENCE', FENCE)
assert [h.label for h in live_handles.handles_for(fence)] == ['Height', 'Guide End']
assert bpy.ops.ps1.live_bake_join() == {'FINISHED'}
art.label_new(ob, lambda me, poly: ground(me, poly, 'fence'))
fenced = K.level_check(ob)
cp.save(ob, '03-fenced.blend',
        'STEP 5: the fence is welded in. Draw on the Level again, press S for a Stair Flight, click the ground in front '
        'of the cliff (tile 10,2), then the top of the cliff at its rim (tile 10,6): the second click makes the flight. '
        'Bake and Join.', check=fenced)
art.render('draw-fence', meshes=[ob], selected=None)

flight = draw('STAIRS', FLIGHT)
stair_handles = [h.label for h in live_handles.handles_for(flight)]
assert stair_handles == ['Width', 'Guide End'], stair_handles
art.render('draw-stairs', meshes=[ob], pieces=[(flight, 'stairs')], arrows=[flight])
assert bpy.ops.ps1.live_bake_join() == {'FINISHED'}
art.label_new(ob, lambda me, poly: ground(me, poly, 'stairs'))
finished = K.level_check(ob)
K.activate(ob)
guides = sorted(o.name for o in bpy.data.objects if o.type == 'CURVE' and o.hide_get())
cp.save(ob, '04-finished.blend',
        'FINISHED: a walled yard, a fence along the ledge and a stair flight up the cliff, all welded into one mesh. '
        'Check Level Mesh finds nothing to fix. The three live guides are kept, hidden (Outliner).',
        check=finished, guides=guides, stair_arrows=stair_handles)
art.render('draw-finished', meshes=[ob])
K.finish(OUT, T, cp.report, 'DRAW_OK')
