DRAW PIECES STRAIGHT ONTO THE LEVEL → DRAW ON THE LEVEL: BATTLEMENT, FENCE, STAIR FLIGHT

Open a checkpoint and Save As your own file.
Each checkpoint contains START HERE.txt in Blender's Text Editor.

01-level.blend     The level selected in Object Mode: Draw on the Level, four clicks round the yard, C, Enter.
02-walled.blend    The castle wall welded in: F for a Fence, two clicks along the ledge.
03-fenced.blend    The fence welded in: S for a Stair Flight, a click on the ground, a click on the rim.
04-finished.blend  All three welded in; Check Level Mesh finds nothing to fix. The live guides are kept, hidden.

Cliff-top level is one mesh of one-tile quads: 12 x 6 tiles of grass, a 2-tile rock cliff and a 12 x 6
ledge on top. The fence rails are separate bars resting against their posts.

RENDERS AND SOURCE
renders/ holds WebP images of Blender Workbench renders of the checkpoints (PNG masters are not kept).
build_draw_level.py makes every file here with the points the lesson's clicks give, using the bpy 5.2
module (or Blender 5.2):

    python build_draw_level.py -- --image-python <a Python with Pillow>

tests/test_draw_level_lesson.py replays the lesson from these files.
