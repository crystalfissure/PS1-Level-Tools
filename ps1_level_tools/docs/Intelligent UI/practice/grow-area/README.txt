GROW AND TIDY AN AREA → ADD AREA OFF EDGE, STITCH EDGES, TRIANGLES TO QUADS, TIDY QUADS, DISSOLVE LOOP SAFELY

Open a checkpoint and Save As your own file.
Each checkpoint contains START HERE.txt in Blender's Text Editor.

01-floor-edge.blend     Before Add Area off Edge: the floor's six front edges selected (Wall, up 2 steps).
02-far-edge.blend       The wall terrace built, its far edge selected: Shift+Q carries on (Steps, then Bank).
03-landing-faces.blend  Three terraces built; the landing's 96 triangles selected: Triangles to Quads, Tidy Quads.
04-stitch-runs.blend    The landing is 12 quads; the two runs selected: Stitch Edges.
05-stray-loop.blend     The landing stitched on; the stray loop selected: Dissolve Loop Safely.
06-finished.blend       116 faces (114 quads, 2 triangles); Check Level Mesh finds nothing to fix.

Growing terrace is one mesh: a 6 x 4 grass floor with a stray half-tile loop across it, and 11 tiles in
front, 1 tile up, a 4 x 3 landing of half-tile squares cut into triangles.

RENDERS AND SOURCE
renders/ holds WebP images of Blender Workbench renders of the checkpoints (PNG masters are not kept).
build_grow_area.py makes every file here, with the bpy 5.2 module (or Blender 5.2):

    python build_grow_area.py -- --image-python <a Python with Pillow>

tests/test_grow_area_lesson.py replays the lesson from these files.
