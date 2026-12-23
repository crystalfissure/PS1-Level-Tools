COURTYARD → BRIDGE → CAVE

Open a checkpoint and Save As your own file.
Each checkpoint contains START HERE.txt in Blender's Text Editor.

01-courtyard.blend    Before Wall from Edges: Height 1, Up, Lean 0, Far Edge Open.
02-bridge.blend       Before Bridge: Arch 0, Thickness 0, Kerb Height 0.
03-entrance.blend     Before Mark Cave Entrance: two shared edges selected.
04-cave-floor.blend   Before Live Room on the Faces > Cave Chamber, then Bake and Join:
                      floor selected, entrance marked (the cave's mouth).
05-finished.blend     Complete full shell, bridge and courtyard in one mesh.

The cave is the Cave Chamber preset: Wall Height 3, a Cave Vault rising 1,
Rock Roughness 0, welded on with Bake and Join (Cave from Floor, which built it
before, is retired). The exact fixture ends with 290 vertices, 282 faces,
one connected component and no edge incident to more than two faces.
Outer open borders are intentional. This is not a closed solid or a controller
test. The material colours in the renders help distinguish the constructions.

CLINICS
clinic-selection.blend: wrong bridge selection (one closed floor perimeter).
Compare with 02-bridge.blend (two open landing runs).
clinic-seam-before.blend: touching quads, 8 vertices, 2 connected components.
clinic-seam-after.blend: welded quads, 6 vertices, 1 component.
The seam renders highlight the faces linked to the left quad, based on the
actual mesh connectivity. Coincident coordinates alone do not establish a join.

RENDERS AND SOURCE
renders/ contains WebP images of Blender Workbench renders (PNG masters are not
kept), not UI screenshots. Edge overlays
come from the stored selection. The project cutaway removes the ceiling and
upper wall band on a temporary render copy; 05-finished.blend stays complete.
build_expedition.py generates and checks the files using background Blender
5.2 and the repository's existing local-path cleaner. Pass
-- --image-python "<Python executable with Pillow>" for automatic WebP
conversion after each render. See ../../WEBP.txt for the complete command.
It overwrites only the
named generated checkpoints beside the script. Do not use those names for
your own edits. The files open in Blender 5.2.
validation.json records the creation checks. No script runs on file opening.

F9 adjusts a freshly executed operation. These saved checkpoints do not carry
the previous Blender session's undo history or redo panel.
