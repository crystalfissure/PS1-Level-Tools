INTELLIGENT UI — LESSON STARTS 25–32

Open through Blender's File > Open and Save As to keep your working copy.
These are small, independent starts made for this workshop. No external
textures or linked .blend libraries are needed for their lesson geometry.
The first six open in mesh Edit Mode with the needed selection prepared.

25-fill-gaps.blend     Two selected floors and one unselected connecting path.
26-cave-opening.blend  A selected 3 x 3 tile opening in a wall.
27-stairs.blend        Two selected landing edges; rise 3, run 8 tiles.
28-ramp.blend          The same landing arrangement for a continuous slope.
29-bridge.blend        Two selected bank edges; equal height, 8-tile gap.
30-tunnel.blend        Two selected throat ends; 4 vertices each, 10-tile gap.
32-lattice.blend       Selected column mesh with six height bands.

The starts use the default tile size: 2.048 Blender units per tile.
The cave and tunnel starts (26, 30) are checked with Live Cave from
Opening, Add Cave Branch and Live Tunnel between Openings.

validation.json records the operator checks made when the starts were built. The source
build_practice.py creates the starts in a factory scene, saves each before
running its exercise, and checks the resulting geometry or live modifier.
The starts are Blender 5.2 files; use Blender 5.2 for regeneration.
The builder does not run automatically when a .blend is opened. Regeneration overwrites
these starts, so keep your own work under another filename.

The checks confirm that the operations run on these examples. They do not
certify arbitrary geometry, a watertight solid, or game-controller clearance.

See expedition/ for the linked project, actual mesh renders and repair clinics.
See ledge/ for the live pieces (battlement, stepped wall, fence, live cave) welded into one ledge.
See mountains/, grow-area/ and draw-level/ for more lessons: a mountain range round a level, terraces grown
off an edge and tidied, and pieces drawn onto the level by clicking. lesson_kit.py holds their builders' shared code.
