COURTYARD–BRIDGE–CAVE: MATERIALS AND TINT

Open a checkpoint and Save As your own file.
All stages retain the construction project's 258 vertices and 257 faces.

01-surface-start.blend
  Opens in mesh Edit Mode, 56 courtyard faces selected. Four temporary Select:
  material slots let you select Courtyard 56, Bridge 16, Cave floor 36 and Stone
  shell 149. Use Alt+A before each slot's Select button. Assign Grass, Paving,
  Floor and Rock respectively with Set Selected Surface. The original bridge
  and shell already have roles; the 92 original floor faces need them.

02-roles-ready.blend
  Opens in mesh Edit Mode with all 257 faces selected. Replace the material
  pointers of PS1 Role: grass/paving/floor/rock with Workshop Grass/Paving/
  Cave Floor/Rock. Do not assign all selected faces to one slot.
  Cube Projection: Cube Size 2.048 scene units; Correct Aspect off,
  Clip to Bounds off, Scale to Bounds off. This replaces the old UV coordinates.

03-textures-neutral.blend
  Opens in Object Mode, project mesh selected. Four materials use three packed
  original Mossy Ruins teaching tiles. Repeats per tile node Scale = 1.
  Stored Tint = 0.5, shader gain = 2 (PS1 neutral brightness).
  Preview exterior is the active camera; Preview interior is also available.

04-tint-gentle.blend
  Gentle bake: Rays 32, Distance 2 tiles, AO Strength 0.45, Sky Light 0.2,
  Exposure 1.1, Tint white, Multiply Existing off, Occluders Selected,
  Preview Material off. Stored Tint ranges approximately 0.364–0.55.

05-tint-strong-comparison.blend
  Alternative bake: AO Strength 0.85, Sky Light 0.35, Exposure 1.0.
  Other settings unchanged. Stored Tint ranges approximately 0.214–0.5.

06-finished-materials-lighting.blend
  Gentle pass retained. Four assigned materials, three packed images,
  Cube UVs and both preview cameras. Select the mesh and use Material Preview.

REMINDERS
All checkpoints/comparisons use Standard colour management, Exposure 0, Gamma 1.
Bake Tint Exposure 1.1 is a separate operator setting; do not change both when
comparing the stored lighting.
This is an ordinary edited mesh. Set roles before final materials; role
assignment changes the selected faces' preview material. Texture assignment
and UV mapping are separate operations. The original construction floors had
collapsed UVs.
Box projection is a teaching starting point, not a guarantee of ideal seams
on the vaulted roof or a replacement for detailed atlas painting.

Bake Tint Shading changes entire selected mesh objects. It uses geometry AO
and a sky-facing term, not Blender lamps. The supplied emission shaders display
texture multiplied by Tint. Match PS1 encoding (0.5 neutral) with shader gain 2.
Multiply Existing off replaces a bake; on deliberately compounds its values.
All Visible occluders can include other visible meshes. Selected keeps this
isolated project self-contained. Scene lights require a different shader setup
if you want to combine them with stored lighting.

Every file includes START HERE.txt. Saved files do not preserve F9 or undo
history. The builder does not run when a file is opened.

VERIFICATION AND SOURCE
build_finish.py generates these named checkpoints beside itself, using Blender
5.2, the source's role and Tint operators, lightweight Tint shaders, and its
existing local-path cleaner. Preserve your own edits under different names.
validation.json records role counts, unchanged geometry and lighting ranges.
All six files open in Blender 5.2. Native material-slot selection,
slot-pointer replacement, Cube Projection and repeatable Tint were checked.
The PNGs in renders/ are actual Blender renders. No screenshot overlays or
additional artistic edits are used for their texture/lighting comparisons.

BUILDER NOTE
The shipped checkpoint files/renders above retain their historical packed teaching
textures. The updated builder no longer creates procedural pixel artwork; it
constructs Tint × base-colour shaders. Supply your own atlas Image Texture and
connect the UV scale node to it when rebuilding texture-density comparisons.
For new single-material work follow the Workshop lessons "One-click PS1 viewport
and a shared atlas" and "Separate the atlas, its mapping and its lighting".
