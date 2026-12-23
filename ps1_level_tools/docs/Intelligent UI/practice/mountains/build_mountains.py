"""Generate the "Ring a level with mountains" lesson's checkpoints and Workbench renders.

The scene is a valley floor: one mesh of 1-tile grass quads, an L shape 16 x 12 tiles with an 8 x 6 bay cut from
one corner, at height 0, with the 3D cursor in the middle of its bounds. The lesson then:

    Add Mountain Range at the cursor             Ring, Inward, Radius 16 (the defaults), Mixed Range
    F9: Mountain Style Rock Peaks, Seed 4        another look and another set of peaks, same ring
    the Peak Height arrow                        drags the tallest peak up; Height scales
    Fit Range to Selection, Distance Out 2       the ring re-traced round the floor, style and seed kept
    Mountains around Selection on the floor      a range made straight from the floor (Rolling Hills)

and every range is clean in Check Level Mesh's audit. Run with the bpy 5.2 module (or background Blender 5.2)
from anywhere; a Pillow-enabled Python converts the renders to WebP:

    python build_mountains.py -- --image-python /path/to/python-with-pillow

Saves only beside this script: the checkpoints, renders/ and validation.json.
"""
from pathlib import Path
import sys

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT.parent))
import lesson_kit as K  # noqa: E402

C, T, options = K.start(OUT, 'Generate the mountain range lesson checkpoints and WebP renders.')
import bpy  # noqa: E402
from ps1_level_tools import live_handles  # noqa: E402

NAME = 'Valley floor'
CENTRE = (8, 6, 0)
cp = K.Checkpoints(OUT, 'Ring a level with mountains', T, ((8, 4, 2), 70, (-30, -42, 40)))
art = K.Renders(OUT, options, T, {'floor': (.41, .58, .32, 1), 'mountain': (.58, .50, .40, 1)},
                ((8, 6, 2), (-30, -42, 40), 70))
TOP = ((8, 6, 0), (-22, -34, 52), 54)         # closer and steeper: the floor inside a fitted range


def valley():
    verts, index, faces = [], {}, []

    def v(x, y):
        if (x, y) not in index:
            index[x, y] = len(verts)
            verts.append((x, y, 0))
        return index[x, y]
    for x in range(16):
        for y in range(12):
            if x >= 8 and y >= 6:          # the bay
                continue
            faces.append((v(x, y), v(x + 1, y), v(x + 1, y + 1), v(x, y + 1)))
    return K.mesh(NAME, verts, faces, 'grass', T)


def range_record(ob):
    audit = K.surface_audit(ob)
    s = ob.ps1_spline_shape
    return {'range': ob.name, 'guide_points': len(ob.data.splines[0].bezier_points),
            'closed': ob.data.splines[0].use_cyclic_u, 'style': s.style, 'seed': s.seed,
            'height': round(s.height, 4), 'side': s.side, 'faces': audit['faces'], 'quads': audit['quads'],
            'top': round(audit['top'] / T, 3)}


floor = valley()
art.label_new(floor, lambda me, poly: 'floor')
C.scene.cursor.location = [c * T for c in CENTRE]
start = K.level_check(floor)
K.deselect_all(active=floor)
cp.save(floor, '01-valley.blend',
        'STEP 2: Add Mountain Range. Nothing is selected; the 3D cursor is in the middle of the valley floor. '
        'Sidebar (N) > PS1 Tools > Start Here > Add Mountain Range (or Shift+A > Mesh > Add Setpiece > Mountain '
        'Range > Ring). F9: Shape Ring, Facing Inward, Radius 16.', check=start)
art.render('mountains-start', meshes=[floor])

# 2 · a ring at the cursor, then another style and seed in F9 (the same operator run again with them)
assert bpy.ops.ps1.mountain_range_add(shape='RING', facing='INWARD') == {'FINISHED'}
ring = C.active_object
mixed = range_record(ring)
art.render('mountains-ring', meshes=[floor], pieces=[(ring, 'mountain')])
bpy.data.objects.remove(ring)
assert bpy.ops.ps1.mountain_range_add(shape='RING', facing='INWARD', style='S1_ROCK', seed=4) == {'FINISHED'}
ring = C.active_object
assert ring.name == 'Mountain Range', ring.name
handles = [h.id for h in live_handles.handles_for(ring)]
assert handles == ['height', 'ledge', 'back', 'peak'], handles
cp.save(ring, '02-rock-ring.blend',
        'STEP 4: the live range, selected in Object Mode: a Ring of Rock Peaks (Spyro 1), Seed 4. Drag the Peak '
        'Height arrow on the tallest peak. G / S / R move it like any object; Tab edits its points.',
        mixed_range=mixed, **range_record(ring))
art.render('mountains-rock', meshes=[floor], pieces=[(ring, 'mountain')], arrows=[ring])

# 3 · Fit Range to Selection: the floor selected, the range active
K.activate(ring, floor)
cp.save(ring, '03-fit-selection.blend',
        'STEP 5: Fit Range to Selection. The valley floor is selected and the range is active (selected last). '
        'Edit Mode Workshop > Fit Range to Selection; F9: Distance Out 2.', **range_record(ring))
assert bpy.ops.ps1.mountain_range_fit(margin=2.0) == {'FINISHED'}
fitted = range_record(ring)
assert fitted['style'] == 'S1_ROCK' and fitted['seed'] == 4 and fitted['side'] == 'RIGHT', fitted
art.render('mountains-fitted', meshes=[floor], pieces=[(ring, 'mountain')], camera=TOP)
K.activate(ring)
cp.save(ring, '04-fitted.blend',
        'The range fitted round the valley floor, 2 tiles out, with its style and seed. Next: try Mountains around '
        'Selection on the floor itself (open 01-valley.blend, or delete this range).', **fitted)

# 4 · Mountains around Selection, straight from the floor
bpy.data.objects.remove(ring)
K.activate(floor)
assert bpy.ops.ps1.mountains_around(style='S3_HILLS') == {'FINISHED'}
around = C.active_object
record = range_record(around)
K.activate(floor)
assert bpy.ops.ps1.mountains_around(style='S3_HILLS', outline='HUG') == {'FINISHED'}
hug = range_record(C.active_object)
bpy.data.objects.remove(C.active_object)
K.activate(around)
art.render('mountains-around', meshes=[floor], pieces=[(around, 'mountain')], camera=((8, 6, 0), (-30, -42, 55), 80))
cp.save(around, '05-around-selection.blend',
        'FINISHED: Mountains around Selection made this range straight from the valley floor (Rolling Hills, Smooth Hull). '
        'Its front faces the floor; the bay of the L is left outside the hull. Every value stays live: Edit Mode '
        'Workshop, the drag arrows, Tab for the points.', follow_the_shape=hug, **record)
K.finish(OUT, T, cp.report, 'MOUNTAINS_OK')
