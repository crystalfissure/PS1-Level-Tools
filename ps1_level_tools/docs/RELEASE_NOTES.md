# PS1 Level Tools 3.0.0

Build a small low-poly level in Blender, reshape the route and keep the guides editable until the joins are ready. The extension includes an offline Workshop with 125 lessons, example scenes and a searchable Tool Guide.

## Install

- Use **Blender 5.2 or newer** (tested in 5.2 and 5.3). Back up existing projects first.
- Download `ps1_level_tools-3.0.0.zip`. In Blender, open **Edit → Preferences → Get Extensions**, use the top-right menu and choose **Install from Disk**. Select the ZIP without extracting it. Restart Blender.
- Press **N** in the 3D Viewport and open **PS1 Tools → Start Here**. Press **F3** and search for **Search PS1 Tutorials**. Try “outdoor area” for a first build.
- The optional `PS1_Starter_Learning_Kit-3.0.0.zip` is for offline browsing and practice. Extract it, then open `docs/Intelligent UI/index.html`.
- Setpieces are a separate, optional download: [616 Spyro setpieces on MEGA](https://mega.nz/file/P4MmwTpA#vKoW_wKgSt63tC4vQRnPOzzo6GBbHAybBuorLSg0Msg). Leave the ZIP zipped and choose **Find & Create → Setpieces → Add Setpieces**.

## What to try

- **Lay a route.** Path in Start Here adds a path, raised ledge, river or banked track with a guide to bend.
- **Build up from a floor.** Start an upper gallery or tower interior on a suitable grid. Prepare Room Floor helps fit a room on a hillside. Balcony from Wall Faces starts from the wall you select.
- **Connect spaces.** Lay out linked rooms, branching caves, split routes, ramp landings and bridges. Adjust the guide before committing geometry. Check Before Baking explains when a join needs another edit.
- **Find trouble spots.** Check Level Mesh locates topology faults. Check Export Selection reviews UVs, Tint and scale. The level and scale checklist includes low gates, furnished routes and mixed land and water.
- **Light the mesh.** Bake Tint Shading stores dark corners, bright tops or a coloured sun in the vertex colours.
- **Keep scale consistent.** Custom OBJ imports keep their size even outside Blender’s built-in scale range. An empty raw export leaves the existing file alone.

## Scale and limits

For existing Source levels, keep one tile at 2.048 Blender units. Export Raw OBJ converts it to 2048 native coordinates. A later step that expects native coordinates uses **1.0×**. Raw OBJ exchanges geometry. A playable level still needs game-specific packaging.

For a new Spyro Maker layout, select the four-unit grid and use a native-size GLB workflow. Dedicated Spyro Maker and OpenPete exporters are outside this release. Unreal FBX has a separate target under Level Units.

Character models, retail levels and external texture libraries are not in the extension or the learning kit. The setpieces ZIP holds shapes and pictures from the original levels, which belong to their owners and are not covered by the software licence. The extension includes measured footprint outlines. See the data notes in the package. Play Test and reach estimates help you plan routes. The example levels are checked for geometry, scale and clearance. How a route feels with a controller, and whether the camera clears every turn, is something to try in the intended game. **Level and scale checks** has a checklist.

## Report a problem

Open an issue on GitHub and choose the bug report form. It asks for the tool, what you had selected and any warning you saw.
