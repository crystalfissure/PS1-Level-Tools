RING A LEVEL WITH MOUNTAINS → ADD MOUNTAIN RANGE, FIT, MOUNTAINS AROUND SELECTION

Open a checkpoint and Save As your own file.
Each checkpoint contains START HERE.txt in Blender's Text Editor.

01-valley.blend            The valley floor, nothing selected, the 3D cursor in the middle: Add Mountain Range.
02-rock-ring.blend         The live ring (Rock Peaks, Seed 4), selected: try the Peak Height arrow.
03-fit-selection.blend     The floor selected, the range active: Fit Range to Selection, Distance Out 2.
04-fitted.blend            The range fitted round the floor, 2 tiles out, style and seed kept.
05-around-selection.blend  Mountains around Selection on the floor: Rolling Hills from the rim.

Valley floor is one mesh of 144 one-tile grass quads, an L 16 x 12 tiles with an 8 x 6 bay. Every range
is a live spline Mountain: Tab edits its guide, Edit Mode Workshop holds its values, Bake and Edit Mesh
makes it a mesh.

RENDERS AND SOURCE
renders/ holds WebP images of Blender Workbench renders of the checkpoints, not UI screenshots (the
builder writes PNG masters beside them; they are not kept in the repository). build_mountains.py makes
every file here, with the bpy 5.2 module (or Blender 5.2):

    python build_mountains.py -- --image-python <a Python with Pillow>

tests/test_mountain_lesson.py replays the lesson from these files.
