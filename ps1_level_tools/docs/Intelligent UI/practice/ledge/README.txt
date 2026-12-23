DRESS A LEDGE → BATTLEMENT, STEPPED WALL, FENCE, CAVE

Open a checkpoint and Save As your own file.
Each checkpoint contains START HERE.txt in Blender's Text Editor.

01-battlement-edges.blend   Before Battlement from Edges: nine ledge-front edges selected. Style Parapet.
02-live-battlement.blend    The live battlement, selected in Object Mode: try its arrows, then Bake and Join.
03-stepped-wall-edges.blend Before Wall from Edges: Up, Height 1, Height at End 3, Step 0.5.
04-fence-edges.blend        Before Fence from Edges (defaults), then Bake and Join.
05-cave-faces.blend         Before Live Cave from Opening (defaults): four cliff faces selected.
06-finished.blend           All four pieces welded into the ledge; Check Level Mesh finds nothing to fix.

Ledge over a courtyard is one mesh of 1-tile quads: a 12 x 6 grass courtyard, a 5-tile rock cliff and a
12 x 10 ledge with rock sides. The finished mesh has 726 vertices and 671 faces (55 triangles). It is
one shell except for the fence rails, which are separate bars resting against their posts. The three
live guides are kept, hidden: the last one baked bakes again; an earlier one refuses once later steps
have changed the mesh.

RENDERS AND SOURCE
renders/ holds WebP images of Blender Workbench renders of the checkpoint meshes, not UI
screenshots (build_ledge.py writes PNG masters beside them; they are not kept in the repository). Orange is the selection the next step uses; blue arrows stand where the
live piece's drag arrows are. build_ledge.py makes every file here:

    python build_ledge.py -- --image-python <a Python with Pillow>

tests/test_ledge_lesson.py replays the lesson from these files.
