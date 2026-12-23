PROJECT QUALITY CLINICS — 12 October 2026

All checkpoints are Blender 5.2 files. Each contains START HERE.txt.
Open a checkpoint and Save As your own work; saved files do not carry F9 or undo.

CEILING FACING
05-ceiling-facing-wrong.blend: 77 ceiling faces deliberately reversed/selected.
06-ceiling-facing-correct.blend: those same faces flipped back into the room.

Recover the patch with Alt+A, the Inspect: Cave ceiling (77 faces) material
slot, and Select. Alt+N > Flip once repairs the incorrect checkpoint.
Select Cave Surface, Visible Faces, limit 45 degrees:
  incorrect: Floor 185, Walls 72, Ceiling 0;
  corrected: Floor 108, Walls 72, Ceiling 77.
Counts include the courtyard and bridge. Normals do not identify cave membership.
Both versions retain their Rock role and texture. Vertex positions stay fixed.
Rebake Tint after facing changes on a lit mesh; these starts use neutral Tint.

RENDERS
Browser images are WebP. The facing diagnostic computes blue/front and red/back
from actual camera-facing tests, with temporary edge curves for clarity.
The saved mesh keeps its textured materials. Viewport theme colours can differ.
UV views use matching cameras and neutral Tint. Only the mapping/repeats differ.

REGENERATION (optional)
Run build_review.py in background Blender 5.2 with --factory-startup. It writes
the six named .blend starts and PNG renders beside the script.
Pass -- --image-python "<Pillow-enabled Python executable>" to refresh WebP too,
or run the workshop's webp_assets.py afterward. The browser loads WebP, so that
conversion is needed after regenerating changed renders, and it removes each PNG
once its WebP is checked; the delivered WebP and .blend files are tracked.
The source checks geometry counts, UV isolation, role preservation and facing.
validation.json records the source version and measured results.

ADDITIONAL WALKTHROUGH
The Workshop lesson "Add grass shoulders, then banks outside them" uses the
supplied shoulders checkpoints under tutorials/edit-mode/shoulders/.
Its eight grass additions leave only the new faces selected; restore the full
16-face strip before adding sixteen bank faces.
