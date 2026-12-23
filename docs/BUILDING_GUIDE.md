# Building a low-poly level

Lay out the ground, grow shapes from edges and faces, then add routes, rooms and scenery. Each example shows what to select, which controls to adjust and what to check before joining the mesh. In Blender 5.2 or newer, press **N** in the 3D Viewport and open **PS1 Tools**. Press **F3** to find a command or run **Search PS1 Tutorials** for a guided exercise. The [offline Workshop](../ps1_level_tools/docs/Intelligent%20UI/index.html) includes the practice files.

## Lay out the ground and plan a level

### Draw an outline and fill it

In Object Mode choose **Start Here → Ground Outline** for a closed curve, then **Ground & Water → Build Ground**. Press `F9` and try **Spacing** at `2`, `0.5` and `1` tile to choose the face size. The curve stays in the file. Show it in the Outliner, move a point, select the ground on its own and run **Build Ground** again. [Fill an outline with ground](../ps1_level_tools/docs/Intelligent%20UI/index.html#footprints).

![A closed outline on the left becomes a grid of quads on the right.](../ps1_level_tools/docs/images/footprint-fill.webp)

### Nest a terrace, a hole or a pool

Place one closed outline inside another and select both. **Ground & Water** shows the job and height of each outline. An inner Land outline above the outer one becomes a terrace with a wall. A Hole stays open. A Water outline below the land becomes a pool. **Mark Terrain Stair Connection** adds a marker that cuts a flight into the wall between two levels. [Terraces, holes and water](../ps1_level_tools/docs/Intelligent%20UI/index.html#nested-regions) · [Stairs between ground levels](../ps1_level_tools/docs/Intelligent%20UI/index.html#ground-stairs).

![The same inner outline built as a raised terrace, an open hole and a pool.](../ps1_level_tools/docs/images/ground-nested-kinds.webp)

### Preview several places before building

The **Level Planner** starts with area and route curves. Choose **Start Level Plan → Three areas**, move the areas, raise one and use **Choose Area Shape** to swap its outline. Pick a **Recipe**, check **Preview**, then **Build New Version**. **Last Build: Connections & Notes** explains any climb that became a ramp. You can also trace a plan from floors you already have. [Plan four places](../ps1_level_tools/docs/Intelligent%20UI/index.html#plan-short-level) · [Trace a plan](../ps1_level_tools/docs/Intelligent%20UI/index.html#trace-plan-from-level).

![Terraced courtyards built from four planned areas on a lawn surrounded by water.](../ps1_level_tools/docs/images/planner-built-courtyards.webp)

## Grow shapes from edges and faces

### Let the selection suggest a tool

In Mesh Edit Mode, select some edges or faces and press **Shift+Q** for **Smart Build**. It lists the builders that can start from that selection. Two facing edges offer stairs, a ramp or a bridge. Floor faces offer a terrace, a pit or a hill. The new faces join the mesh you are editing. Press `F9` straight away to change the settings. [Smart Build](../ps1_level_tools/docs/Intelligent%20UI/index.html#smart-build).

![Two facing edges are joined by a flight of block steps.](../ps1_level_tools/docs/images/smart-build-steps.webp)

### Raise a terrace, a hill or a roofed tower

Select a connected patch of floor faces. **Raise Terrace** lifts it on walls, and **Grow Tower / Pedestal** makes a taller body with its top still selected. **Roof / Hill / Peak** turns the selected faces into a cone, dome, gable or hip roof, a grass hill or a rock peak. Compare **Rings** from the side and use only as many as the outline needs. [Raise a terrace](../ps1_level_tools/docs/Intelligent%20UI/index.html#terrace) · [Add a roof](../ps1_level_tools/docs/Intelligent%20UI/index.html#roof) · [Raise a hill](../ps1_level_tools/docs/Intelligent%20UI/index.html#hill).

![Four floor faces grow into a tower and then receive a cone roof with an eave.](../ps1_level_tools/docs/images/tower-roof.webp)

### Cross a gap

Select one edge run on each bank and choose **Stairs**, **Ramp** or **Bridge** under **Build from selected edges**. A bridge starts with a flat deck. Set **Arch** to `1` for a rise in the middle, change **Arch Shape**, then add **Kerb Height** if the crossing needs an edge. [Stairs](../ps1_level_tools/docs/Intelligent%20UI/index.html#stairs) · [Ramp](../ps1_level_tools/docs/Intelligent%20UI/index.html#ramp) · [Bridge](../ps1_level_tools/docs/Intelligent%20UI/index.html#bridge).

![Two bank edges are joined by an arched deck.](../ps1_level_tools/docs/images/bridge-before-after.webp)

## Shape live caves, paths and mountains

### Widen one part of a cave

Choose **Start Here → Cave** and press `Tab` to edit its guide. Select a point on the centre line and use **Point Width / Height** to make a wider room without lifting the rest of the roof. **Chamber** opens the space behind the entrance. To begin from a wall, cut an opening and use **Live Cave from Opening**. To join two openings, use **Live Tunnel between Openings**. [Shape a cave](../ps1_level_tools/docs/Intelligent%20UI/index.html#cave) · [Grow a cave from an opening](../ps1_level_tools/docs/Intelligent%20UI/index.html#cave-opening) · [Join two openings](../ps1_level_tools/docs/Intelligent%20UI/index.html#tunnel).

![A live cave widens in the middle while its entrance keeps the same size.](../ps1_level_tools/docs/images/live-cave-wide.webp)

### Give a route a cross-section

**Start Here → Path** adds a path, raised ledge, river or banked track on its own guide curve. Select the path and open **Selected Path Profile** to compare **Flat**, **Ledge**, **Trough** and **Tube**. Move the guide points to bend the route. **Banked Track** leans it into the turns. This panel uses scene distances, so a three-tile path at the default scale reads `6.144`. [Compare path profiles](../ps1_level_tools/docs/Intelligent%20UI/index.html#path-profiles) · [Draw a route in mesh edges](../ps1_level_tools/docs/Intelligent%20UI/index.html#edge-path).

![Flat, ledge, trough and tube cross-sections at the same three-tile width.](../ps1_level_tools/docs/images/path-profiles-cross-sections.webp)

### Put mountains round the level

**Add Mountain Range** places a live ring at the 3D cursor. **Mountains around Selection** fits one round a selected floor. **Smooth Hull** cuts straight across inside corners and **Follow the Shape** bends into them. Choose a **Style**, then drag the arrows to set the ledge, back slope and tallest peak. To build a cliff directly from an open edge, use **Mountain Face**. [Ring a level](../ps1_level_tools/docs/Intelligent%20UI/index.html#mountain-range) · [Build from an edge](../ps1_level_tools/docs/Intelligent%20UI/index.html#mountain-edges).

![A smooth outline crosses the inside corner of an L-shaped floor while the second outline follows it.](../ps1_level_tools/docs/images/mountains-around-outline.webp)

## Extend a deck with a shaped ledge

In Mesh Edit Mode, select an open, unbranched run of deck boundary edges with one face on each edge. Use **Edit Mode Workshop → Build from selected edges → Grow the floor → Section Loft from Edges**. Press `F9` for the starting dimensions. The tool creates a live curve with a five-point section at each rim vertex. The first point anchors to the deck, the second ends the tread, the third ends the trim, the fourth sets the short return, and the fifth shapes the support foot.

![A broad tan tread and narrow blue trim wrap around a corner where the purple support drops lower.](../ps1_level_tools/docs/images/section-loft-foot.webp)

Try **Tread Width** `1`, **Trim Width** `0.2`, **Trim Height** `0.25`, **Drop** `2` and **Foot Inset** `0.25`, all in tiles. In Curve Edit Mode, move only the corner’s fifth point down half a tile to deepen the support while keeping the tread level. Keep all five points in each open section and leave the first point on its own rim vertex. In Object Mode run **Start Here → Check Before Baking**, then **Bake and Join** to weld the shelf to the deck. The foot and ends remain open. The check names the section when a return or foot folds up, and the join refuses sections that share a starting vertex. Reduce the widths at a tight inside corner or restore the folded point and check again. [Section Loft lesson and four checkpoints](../ps1_level_tools/docs/Intelligent%20UI/index.html#section-loft).

## Build and revise walls on a floor border

### Adjust a guide without changing its outline

In curve Edit Mode select the guide points. Use **Snap Points to Lattice → F9 → Axes → Height Only**. Each selected height snaps to its nearest lattice step in world Z. The view from above stays the same. Use **Snap Selected to Lattice** for mesh vertices. If a curve snap would collapse an edge, choose a finer step in Level Units. [Practise on a curve](../ps1_level_tools/docs/Intelligent%20UI/index.html#curve-points) or [try a mesh](../ps1_level_tools/docs/Intelligent%20UI/index.html#heights).

For a pinched turn, open [Fit Tight Bends](../ps1_level_tools/docs/Intelligent%20UI/index.html#fit-bends) in Object Mode. Enable **Report Only** to try the adjustment on a copy. Read the result, then run it again with the same limits and Report Only off to apply. Check Before Baking still checks the join.

### Lay out posts, doors and windows

In Mesh Edit Mode, select a continuous, level run or loop of floor edges. In the 3D Viewport press `F3` for **Wall Bays from Edges**, or find it under **Edit Mode Workshop → Build from selected edges → Walls, cliffs & mountains**. The tool cuts the existing border and shares its vertices with the wall. Start with **Flat Panels**, **Recessed Panels**, **One Doorway**, **Windows** or **Arcade**. For a door framed by windows, set **Bays per Side** to `3` on one straight run, choose **Custom** and enter `W D W`. The pattern repeats around turns. Use `F` for flat panels, `R` for recesses, `D` for doors, `W` for windows and `B` for broken panels. Check the narrowest gap, opening height and the landing beyond the doorway’s threshold. The underside stays open. `F9` adjusts the last build. [Wall Bays lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#wall-bays).

### Shape openings, supports and ruins

**Opening Shape** can be **Square**, **Round Arch** or **Pointed Arch**. **Arch Rise** lowers the arch at the posts while its peak stays fixed, and **Segments per Half** sets the target facet count. With **Wall Height** `4`, **Frame Height** `0.5` and **Arch Rise** `1.25`, the centre of the opening is `3.5` tiles high and the sides are `2.25` tiles high. Leave room above a window sill. **Pillar Profile** adds **Plinth and Capital** or **Double Bands**. **Projection** determines their exterior depth, and **Buttress** adds a tapered support to any profile. Check the extra reach at corners. The builder follows the same arch facets across extra deck vertices, snaps near-coincident cuts to the border and refuses tight corners that would fold a support.

Choose **Ruined Wall** to break every panel, or use `B D B` to keep a doorway between broken panels. **Damage** changes the depth of the break, and **Damage Seed** changes its silhouette. [Arches and exterior supports lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#wall-details).

![Jagged wall panels flank an intact doorway between stone posts.](../ps1_level_tools/docs/images/wall-details-broken.webp)

### Preview a gatehouse and edit one bay at a time

The dialog shows a cyan wall preview and frames the selected **Bay** in orange. Confirm to build or press `Esc` to cancel. Choose **Start As** first because a preset clears individual edits. Try **Gatehouse**, **Cloister**, **Garden Wall** or **Ruined Gate**. **Style From** borrows settings and individual bay edits from a saved wall in the scene and keeps your spacing and counts.

Try **Gatehouse** with three bays. Set **Bay** to `2` and **Fill** to **Round Door** to round the centre while the two windows keep their peaks. **Use Layout** clears an individual override. On a border with a short return followed by a longer front, enter `1 3` in **Side Counts**. Enter one count per straight side in border order, using `0` for **Target Spacing**. Bay numbers run across the whole border. Overrides stay with their numbers when the border changes, so check the orange frame before confirming. [Gatehouse lesson and three checkpoints](../ps1_level_tools/docs/Intelligent%20UI/index.html#wall-layout).

![One window on a short return leads around the corner to a rounded doorway and two pointed windows.](../ps1_level_tools/docs/images/wall-layout-corner.webp)

### Rebuild from the original deck and compare triangle counts

**Keep Wall Source** saves the starting deck mesh and selected border. It is on by default and costs extra file space. In Object Mode, select the latest wall and use **Mesh Workshop → New Wall Variation** to reopen its settings on an independent copy. Later mesh edits and paint stay with their earlier version. **View Previous** and **View Newer** switch viewport visibility. The latest version remains visible to the renderer. Use **Edit Wall Border** to copy the starting deck, move a corner or change the edge selection, then run **Wall Bays from Edges** again. New saved sources remember their direction and tile size, so a mirrored variation can retain the intended doorway and later unit changes preserve wall height. Walls without a saved source still support normal mesh editing.

Turn on **Compact Wall** to remove redundant divisions in flat courses. Wider faces can stretch an atlas tile, so inspect the textured copy. Compact Wall may remove cuts shown in the preview. The builder reports a fallback to the original cuts if simplification would introduce a fault. Moving the deck preserves the compact cuts when rebuilt with the same settings. The build report counts added triangles. **Mesh Workshop → Check Active Mesh** gives the triangulated total for visible base faces, excluding modifiers and hidden faces. The practice deck drops from `736` to `538` total triangles with the same openings. [Compact Wall and saved variations lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#wall-variations).

![A compact wall keeps its pointed openings while using wider faces beneath the window sills.](../ps1_level_tools/docs/images/wall-variations-compact.webp)

### Split a long wall and simplify a bridge

Open [Court panels and the Simple Viaduct](../ps1_level_tools/docs/Intelligent%20UI/index.html#panel-density). On the Octagonal Court Variant, **Wall Panels** changes how much of the court is enclosed. **Panel Columns** changes the cuts on each side. Zero sizes the columns automatically. Try 1, then 2. Look for the matching cut across the cap and at the foot.

![Two columns halve the width of each long wall face. The guide keeps the same octagonal footprint.](../ps1_level_tools/docs/images/panel-density-01-court.webp)

On Arch Arcade, **Compact Deck** keeps the walking surface broad. Change **Rows per Arch** to follow a curve. **Arch Segments** still shapes the openings. Very thin decks with fine arches can require more rows to keep side triangles clear. Turn Compact Deck off for the full grid.

![The stock four-arch example uses eight top quads with Compact Deck on. The original grid uses 128.](../ps1_level_tools/docs/images/panel-density-02-arcade.webp)

Search **Find & Create** for **Simple Viaduct**. The guide marks the top of the deck. **Pier Count** controls the number of supports. **Pier Fraction** changes their width. The shaft has two stone courses and a shoulder that spreads into the beam. Start on a ledge with **Simple Viaduct from Edges** to match an existing edge run.

![Three broad piers carry a shallow beam. Two complete openings sit between them.](../ps1_level_tools/docs/images/panel-density-03-viaduct.webp)

### Follow the foot of a wall

Try the [wall and post feet lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#wall-footings). The three guides start on a floor. Run **Check Before Baking** before each join, then inspect the diagonal of the triangular yard, the floor between closely spaced posts and the uphill end of the palisade. The ground inside the yard stays in place. On an uncapped wall, the join can close the footprint for the floor cut while keeping the wall ends open.

### Time a fence join on a large level

[Try a live fence on 4,096 faces](../ps1_level_tools/docs/Intelligent%20UI/index.html#large-levels). Run **Check Before Baking**, then **Bake and Join**. Read the starting face count and time in seconds in the report. The example ends with 4,606 faces. The search for cuts around closed feet uses nearby floor panels. The full join still checks the level and protects changes to the target during later replacements.

## Plan rooms, houses and caves

### Bring two paths back together

Choose **N → PS1 Tools → Start Here → Rooms & bridges → Room** in Object Mode. If a selected piece shows its own controls, use **Find & Create Pieces → Rooms**. Choose **Add at Cursor**. Open [Courtyard and Split Route](../ps1_level_tools/docs/Intelligent%20UI/index.html#loop-rooms) for the two practice files.

![Courtyard. Four L-shaped partitions leave a covered walk outside the open central court.](../ps1_level_tools/docs/images/loop-rooms-court.webp)

In **Courtyard** walk the perimeter, then cut across the centre. Look up to check the sky opening. The white spaces in the cutaways are inside the walls. Use **Routes → Walkway Width** to set the number of cells around them.

![Split Route. The gold and green passages wrap around the island and meet at the exit.](../ps1_level_tools/docs/images/loop-rooms-split.webp)

In **Split Route**, change **Island Shift** from zero to one. Each side keeps at least two cells. Walk both ways to check clearance. These rooms need a level four-sided grid, Floor on, a Flat ceiling and Outer Skin off. A small or uneven plan pauses the centre. Use 10 cells each way for Courtyard or 8 for Split Route.

### Try a bend, a secret and a change in height

In Object Mode press **F3 → Find & Create Pieces** and choose **Rooms**. Pick a layout, choose **Add at Cursor** and press **F9**. Open [Three room layouts](../ps1_level_tools/docs/Intelligent%20UI/index.html#room-layouts) for the practice files. The cutaways hide the ceiling and some wall faces. In Blender use **Z → Wireframe** to see through the mesh.

![Winding Chambers. Gold marks the passages between three rooms at Chamber Offset 3.](../ps1_level_tools/docs/images/room-layouts-winding.webp)

**Winding Chambers** keeps the two ends aligned. Set **Chamber Offset** between two and four tiles to move the middle room sideways. Walk both ways. To edit one bend, press **Tab** and move the two sides together.

![Hidden Grotto. Walk past the spur, turn right and come back into the gold pocket.](../ps1_level_tools/docs/images/room-layouts-grotto.webp)

**Mirror Plan** reverses the approach to the hidden room. Check the sightline from the entrance. The rock wall should hide the back of the pocket until you turn.

![Sunken Hall. The outside course stays level while two sloping rows lead down to the blue centre.](../ps1_level_tools/docs/images/room-layouts-basin.webp)

In **Sunken Hall**, open **Plan** in the Geometry Nodes modifier and try **Basin Depth** at zero and 0.75 tiles. The slopes use the existing floor grid. Eight diagonals keep the corners flat without adding triangles to the exported mesh.

For the basin, use a level convex outline with four straight sides and at least eight grid cells each way. Small cells limit the drop. **At Selection** uses the floor faces you supply. A template keeps the existing guide. Use **Add at Cursor** to get a new plan with its own floor.

### Move a wall and keep the floor grid

In **Hidden Grotto**, select two neighbouring points on the yellow room outline. Use **G → Shift Z** for a sideways move or **G → Z** to change their height. Choose **Plan → Floor Fill → Grid** for a tiled floor. With a **Cave Vault** ceiling, **Vault Floor** can also supply the grid.

![An edge moved 0.43 tiles sideways and 0.03 tiles up. Square faces cover the floor and triangles close the uneven edges.](../ps1_level_tools/docs/images/room-layouts-edit.webp)

The new floor keeps the wall heights. Pairs of nearly coplanar triangles become quads when the four corners are close to square. Along a sharp bend, the remaining diagonals help keep the outline welded. On a fitted floor, the existing faces belong to the level. Edit that mesh to change them.

### Give the player a choice of routes

Open [Room networks and cliff entrances](../ps1_level_tools/docs/Intelligent%20UI/index.html#room-network). In Object Mode press **F3 → Add Live Room / Hall**, then **F9**. Choose **Room Network**. The central hall and every wing share one outline. Try **Wings** at three and four, **Passage Width** at two and three tiles, and **Wing Depth** at four. Press **Tab** to reshape an individual room.

![The four-way hub has a continuous floor. The ceiling is hidden to show the doorways.](../ps1_level_tools/docs/images/room-network-hub.webp)

**Find & Create → At Selection** uses the selected outline. On part of a larger floor, the room gets an **Outer Skin** so **Bake and Join** can remove the floor under the walls. Use Object Mode to start with the original wings.

### Cut a rock arch into a wall

![Crag Hollow has an uneven stone arch over a flat sill.](../ps1_level_tools/docs/images/room-network-crag.webp)

For a standalone cave use **Find & Create → Crag Hollow**. Change **Entrance Shape** on its guide. For a cliff, open file 03 with twelve wall faces selected. Press **F3 → Live Cave from Opening**, then **F9**. Choose **Crag Hollow** and turn on **Rock Shoulders**. Each upper corner keeps one triangle of the original wall.

![The two gold corners show how the cave joins the original cliff.](../ps1_level_tools/docs/images/room-network-opening.webp)

Select at least three quads across and two high, with a level top and wall above and beside the patch. To shape the chamber move the far end of the open spline. Leave the closed rim on the wall. In file 04 use **Check Before Baking**, then **Bake and Join**. Twelve rim vertices weld, including the floor edge.

### Change the silhouette without moving the entrance

![Eaves House extends the roof beyond the walls. Look up under the rim to see the shaded underside.](../ps1_level_tools/docs/images/room-network-eaves.webp)

In file 05 open **Outer Skin** in the Geometry Nodes modifier. Compare **Roof Overhang** at zero and half a tile. Use a closed grid roof on a convex plan with four straight sides. A Cave Vault keeps its own rim.

![Angled walls frame the recessed front entrance to Porch House.](../ps1_level_tools/docs/images/room-network-porch.webp)

To recess the front entrance, use **Add Live Room / Hall → F9 → Porch House**. Adjust **Porch Depth**. In file 06 use **Tab** to edit the angled walls around the door.

### Connect two rooms or branch a cave

In Object Mode use **F3 → Find & Create Pieces**. Search by name or use **Find a Tool**. For the illustrated exercises open [Lodge and cave crossing](../ps1_level_tools/docs/Intelligent%20UI/index.html#interior-route) and choose files 10–13. The cutaways hide upper walls and ceilings.

![Linked Halls shares a continuous floor. Four short diagonal walls flare the passage into both rooms.](../ps1_level_tools/docs/images/interior-route-halls.webp)

Use **Add Live Room / Hall** in Object Mode, press **F9**, then choose **Linked Halls**. Compare **Passage Width** at two and three tiles. Turn off **Flared Passage** to square the corners. In Edit Mode move opposite shoulders together to keep the route centred. Fitting a selection uses its outline.

![Fork Cave opens a side exit from the main route.](../ps1_level_tools/docs/images/interior-route-fork.webp)

Open **Fork Cave**. Press **Tab** and move the branch tip with **G**. To close the side chamber switch on **Branch Closed End**. For an existing cave select its guide and run **Add Cave Branch**. Applying a template leaves your guide intact.

![Hipped Lodge has level eaves and a short ridge.](../ps1_level_tools/docs/images/interior-route-hip.webp)

![Barrel Lodge carries a faceted vault over both doors.](../ps1_level_tools/docs/images/interior-route-barrel.webp)

Compare **Hip** and **Vault** under **Ceiling** on a rectangular plan. Set **Skin Roof** to **Follow** and vary **Roof Height**. The end doors remain aligned.

To split a broad wall panel, select connected floor edges in mesh Edit Mode and use **Wall Bays from Edges → F9**. Choose a flat or recessed panel, switch off **Compact Wall** and set **Panel Columns** to two.

### Build a through-house and connect it to a cave

Open [Lodge and cave crossing](../ps1_level_tools/docs/Intelligent%20UI/index.html#interior-route). In 01, try **Roof Height** on Gabled Lodge. The outer roof follows the pitched ceiling. To resize a new rectangular building, use **Building Width** and **Building Length** in Adjust Last Operation. Zero keeps the preset dimension. A fitted building follows your selected floor instead.

![The new lodge has two aligned doorways. The floor passes straight through the building.](../ps1_level_tools/docs/images/interior-route-lodge.webp)

In 02 switch **Vault Floor** off and on. The grid follows the wall heights and preserves the perimeter. This clears two long triangle warnings in the example.

![The middle of the cave floor is tiled with quads. Triangles follow its edge.](../ps1_level_tools/docs/images/interior-route-vault.webp)

In 03, compare **Local Lintels** on and off. The door keeps its width and height. The narrow cut above the door ends nearby, leaving the lower stone courses level. The Arena goes from 4,321 to 4,209 triangles.

![The gold area shows where the opening meets the upper course.](../ps1_level_tools/docs/images/interior-route-lintel.webp)

For a passage with an open exit try **Rock Link** in Find & Create. This nine-tile guide has two square mouths. Change **Throat** to control how far the narrow entry continues before it opens out.

In 05, start **Wall Bays from Edges** on the long side. Choose Flat, set the count to three and leave Compact Wall off. Apply **Panel Columns** only where you want extra cuts on flat or recessed panels. Start with two and check the face proportions.

![An extra cut through each panel helps shorten the longest wall faces.](../ps1_level_tools/docs/images/interior-route-panels.webp)

In 06, select the lower floor and fit Gabled Lodge. Use Check Before Baking, then Bake and Join. Fit Cave Chamber to the upper floor in the same way. Both outlines have their doorway edges marked with **Mark Cave Entrance**. In 07, run **Ramp between Edges** on the selected runs. The connecting surface starts at the outer edge of the threshold.

![The cutaway shows the ramp between the lodge and the raised cave. The finished mesh has 1,138 triangles.](../ps1_level_tools/docs/images/interior-route-crossing.webp)

Open 08 to try the route with Play Test. Open 09 to inspect the packed atlas and Tint. These are separate stages so the unpainted mesh remains available.

![The view from inside the cave shows both doorways lined up across the ramp.](../ps1_level_tools/docs/images/interior-route-inside.webp)

### Give the outside wall room

[Open the hillside exercise](../ps1_level_tools/docs/Intelligent%20UI/index.html#room-margin). Select a rectangular patch of quads in Edit Mode and run **Prepare Room Floor**. Skin Margin leaves level rows under the outside wall. On a gentle slope, enable **Level Interior** to flatten the middle and keep the outer boundary fixed. The extra transition row takes up the change in height.

![A fitted house on a hillside with a level strip under the walls](../ps1_level_tools/docs/images/room-margin-house.webp)

Use **Live Room on the Faces → Eaves House** with Fit the Selection on. Check the live guide before baking. Increase Skin Margin for a thicker outside wall. Very narrow projecting eaves can sit flush when the roof rim nearly touches the adjacent wall points.

## Build galleries, balconies and tower interiors

### Use the floor inside a room

In mesh Edit Mode select the floor faces only. Use **F3 → Upper Levels from Floor → Upper Gallery**. If the surrounding walls go up, the dialog says **Keep existing walls**. The ramp joins the floor and **Wall Gap** leaves clearance beside the existing panels. For separate wall objects use **Ramp and Deck Only**. [Try the room and slab examples](../ps1_level_tools/docs/Intelligent%20UI/index.html#floor-fit).

![The new gallery sits inside the original walls. The ramp meets the lower floor on the left.](../ps1_level_tools/docs/images/floor-fit-inside.webp)

If the sides go down from a solid slab, choose **Tower Interior** and leave **Ramp and Deck Only** off to build walls on the rim. After an update, save and restart Blender. The running version appears in PS1 Tools and in the dialog.

![Tower Interior built from the 144 top faces of the original solid slab.](../ps1_level_tools/docs/images/floor-fit-slabwalk.webp)

### Build on a raised floor

Use **Face Select** in mesh Edit Mode. In **PS1 Tools → Build from selected faces → Build up from the faces**, choose **Upper Levels from Floor** immediately above **Steps from Faces**. Or press **F3** and search for the button by name. [Try a raised top, an open side and bent rows](../ps1_level_tools/docs/Intelligent%20UI/index.html#floor-fit).

![Tower Interior keeps the original blue step and joins the walls inside the old rim.](../ps1_level_tools/docs/images/floor-fit-raised.webp)

Keep the top level. The dialog measures the grid in world space. Try twelve by twelve faces with a cell width of 2.000 in a level using 2.048. For uneven spacing one unit of rise uses the shorter of the two median cell sizes. **Fit Walkway to Floor** can narrow a walk to two cells.

![The ramp follows bent rows. The short wing of the L remains outside the upper walk.](../ps1_level_tools/docs/images/floor-fit-fitted.webp)

If a complete side meets level ground, that side opens beneath the gallery. A raised platform or a patch surrounded by other floor faces gets an outer wall. Leave the vertical sides out of the selection. For a clipped outline, check how many faces will remain outside the room.

### Climb a tower and make a cliff shelf

Open **PS1 Tools → Start Here → Rooms & bridges → Upper Levels → Tower Interior**. Try [the playable tower](../ps1_level_tools/docs/Intelligent%20UI/index.html#tower-interior) with the cursor inside the entrance. Head left. Turn right at each landing and look down from the balcony above the door. Each ramp gains the full **Rise**. Keep the walk three tiles wide for comfortable turns. The optional window recesses extend half a tile behind the wall.

![Two ramps climb to a balcony over the door. The front and left walls are cut away in this view.](../ps1_level_tools/docs/images/tower-interior-tower.webp)

In Edit Mode try **Balcony from Wall Faces → Cliff Shelf** on a single horizontal row of upright quads. Adjust **Rock Variation** and **Rock Seed**. Compare it with **Banded Balcony** at the same depth. Both leave the tread level. Change **Rows Across** for the deck divisions.

![The green walking surface follows a broken rock edge. Switch to the banded balcony to compare the stone lip.](../ps1_level_tools/docs/images/tower-interior-shelf.webp)

### Walk above and below a gallery

Choose **F3 → Upper Levels from Floor → Upper Gallery** in Object Mode or start with the selected 12 by 12 floor in [Upper galleries and balconies](../ps1_level_tools/docs/Intelligent%20UI/index.html#upper-levels). In mesh Edit Mode use **Build from selected faces → Upper Levels from Floor → Upper Gallery**. Keep three tiles of width for comfortable turns. Try the climb and return trip with Play Test.

![The gold route climbs on the left. The front and right walls are hidden to show the green lower floor.](../ps1_level_tools/docs/images/upper-levels-gallery.webp)

On an existing wall select one horizontal row of upright quads. Choose **Balcony from Wall Faces**. Its top edge sets the walking height. Use **F9 → Depth** to project the ledge and **Front Thickness** to slope its underside. Keep open ends clear of other walls.

![The balcony replaces the selected row. The underside returns to the original lower edge.](../ps1_level_tools/docs/images/upper-levels-balcony.webp)

### Wide Turns

[Compare gallery turns and arch cuts](../ps1_level_tools/docs/Intelligent%20UI/index.html#wide-turns). On a selected floor choose **Upper Gallery**. Try **Turn Space** at 0.25 cell. The ramp starts farther back and moves out at the inside corner. The original outside boundary stays fixed.

![Room for the turn at the foot of the ramp](../ps1_level_tools/docs/images/wide-turns-after.webp)

For two pointed arches, **Plain Header** removes the decorative course while keeping the arch outline. Set **Segments per Half** to 1 for a simple peak. On the six-tile example the extra triangle count falls from 254 to 186 with just the header change, then to 142 with the simpler profile. Keep the cuts at existing deck corners.

![Two arches with a plain header and simple peaks](../ps1_level_tools/docs/images/wide-turns-peak.webp)

**Prepare Room Floor** can fit a rectangle inside a notched selection. Check the remaining margin before fitting a house. **Balcony from Wall Faces** uses the upper row of a complete stack. If the rows do not line up, select one horizontal row.

### Walk High Pass

From an empty scene choose **Start Here → Rooms & bridges → High Pass · Practice Level** or [open the two playable checkpoints](../ps1_level_tools/docs/Intelligent%20UI/index.html#high-pass). Start Play Test at the cursor. Head out of the cave and turn left. Follow the gold deck to the balcony and turn left inside the tower. The three climbs gain nine tiles in total.

![The cutaway shows the route from the cave to the lantern court, then across the balcony and up the tower.](../ps1_level_tools/docs/images/high-pass-pass.webp)

Walk back down and check the turn above the entrance. For a quick export check select the mesh, run **Check Level Mesh**, then **Export Unreal FBX**. The original has 4,838 triangles. Check the UVMap and Tint layers after importing the file.

![The stone lip meets both walls below the doorway floor.](../ps1_level_tools/docs/images/high-pass-bridge.webp)

## Fit routes to bends, banks and ledges

### Open a tight turn

In Object Mode, select a live path, ledge, river channel, Stair Flight, Stepped Walk or Cliff Walk and run **Fit Tight Bends** with `F3`. It also appears in **Selected Path Profile** for paths and **Start Here** for supported walks and stairs. The tool tries applicable changes on a copy and applies the first preview that passes. It can adjust row spacing on paths and reduce width within **Max Width Reduction**. **Max Guide Easing** starts at zero. On one open Bézier spline with automatic handles and independent curve data, easing moves eligible interior points sideways while preserving both ends and all point heights. A river with companion water keeps its width and guide fixed during the fit.

On the intentionally folded stair, start with both limits at zero. Then keep the width limit at zero and allow `40%` guide easing. Inspect the inside treads, nearby scenery and headroom, then run **Check Before Baking** for an attached landing. If no adjustment passes, open the turn manually or split the route. [Fit Tight Bends lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#fit-bends).

![Distinct stair treads fan around the eased inside of a tight turn.](../ps1_level_tools/docs/images/fit-bends-fit.webp)

### Descend onto a sloping bank

**Fit Sloping Ground** samples the ground at creation and can change the lower guide height and step count. In Mesh Edit Mode select one straight rim, run **Stairs** and press `F9`. Use a negative **Rise** that reaches the cliff foot and lead straight off the rim. For **Stair Flight**, use **Custom Step Size** and enable **Cheek Walls**. **Stepped Walk** also supports the fit. Turn off **Fit Sloping Ground** to keep the requested drop.

Try **Rise** `-2`, **Length** `4` and **Step Rise** `0.375` tiles on the practice bank. **Check Before Baking**, then **Bake and Join** when the check passes. The treads stay level while the foot follows the bank. A fitted Stepped Walk adjusts its lower rock faces against the ground. A gap, very steep bank or sudden slope change can prevent a fit. If the join is refused, keep the guide live and move its end to a clear landing. Recheck after moving the guide or changing terrain. [Cliff landings lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#cliff-landings).

![Level stair treads meet a tilted bank with a lowest riser that deepens toward the low side.](../ps1_level_tools/docs/images/cliff-landings-03-joined.webp)

### Fit an angled approach or a row of arches

Open [Stair and arcade joins](../ps1_level_tools/docs/Intelligent%20UI/index.html#landing-seams). Select the drawn flight and run **Check Before Baking** with **Fit Stair Landing** off, then on. On a straight two-point flight up to a vertical ledge, the last tread can follow the rim. The lower treads keep their direction. Read the proposed fit before joining. The live curve keeps both control points.

![The top step follows the purple cliff. The rest of the flight runs diagonally across the floor.](../ps1_level_tools/docs/images/landing-seams-01-angle.webp)

Look from below. A long cheek stops at the floor. An open side can gain a recessed support. Turn off the fit and recheck if you want the original silhouette. The last two files show a half-tile-wide arcade and sixteen arches along an eight-tile run. Compare the floor between the piers and the first pier against the cliff.

### Follow a tight bank through a rebuild

Open [Ground Rings banks](../ps1_level_tools/docs/Intelligent%20UI/index.html#rings-banks) and choose the second checkpoint. Select Ground and choose **Selected Piece → Rebuild as Recorded** to keep the original rolling and wall courses. Inspect the edges with **Check Level Mesh**. Each gold patch replaces a thin triangle and its neighbouring quad with three triangles. This bank keeps all 549 triangles and its water outline.

![Gold marks the three repaired patches beside the small green centre. Compare the diagonals against the previous bank.](../ps1_level_tools/docs/images/rings-banks-02-bank.webp)

### Make space for a wall or a ledge piece

Open [Fit Join Clearance](../ps1_level_tools/docs/Intelligent%20UI/index.html#join-clearance). The three starting files deliberately overlap. Check the selected live guide, then use **Start Here → Fit Join Clearance**. Review the proposal before choosing **Apply Fit**. The level stays unchanged. Run **Check Before Baking** again and then **Bake and Join**.

![A half-tile wall leaves room between the two sides of a one-tile lane. The four guide points stayed in place.](../ps1_level_tools/docs/images/join-clearance-01-lane.webp)

New rectangular Castle Walls on one-tile lanes already start at half thickness. On the four-tile cliff in the second exercise, the walk can keep its full depth when **Underside** is off. In the third, the stones keep their bottom faces. **Depth** changes from 4 to 3.875 so there is an eighth of a tile of air below them.

### Separate close outlines

Open [Fit Ground Outlines](../ps1_level_tools/docs/Intelligent%20UI/index.html#outline-clearance). Use **Check Level Mesh** on Ground and go to **Ground & Water → Fit Ground Outlines**. The dialog identifies a source point and the neighbouring outline. Cancel to leave the file unchanged. **Move Point and Rebuild** edits the guide and rebuilds the ground and water with the recorded settings.

![The arrow shows Land 1 point 3 moving away from Land 2 by 1/32 tile. The dot marks the point in plan view.](../ps1_level_tools/docs/images/outline-clearance-02-land.webp)

The earlier Ground Rings bank examples keep their source curves exactly as drawn. In these two exercises the outlines themselves nearly touch, so inspect the revised shoreline or terrace after moving the point.

### Leave space for the first jump

Select one or two ledge runs in Mesh Edit Mode and choose **Edit Mode Workshop → Build from selected edges → Live pieces along the edges → Stones**. New routes from edges limit the first stone’s half-length with **Start Reach**, and a route between two rims limits the last with **End Reach**. Adjust the limits in tiles in **Start Here**. On an open guide `0` follows **Coverage**. Existing routes keep their previous spacing until you set a positive limit. Closed guides ignore both limits. The stones stay separate, and the limits use the original ledge measurements, so inspect your jump distances after moving the guide, changing coverage or changing the number of stones.

In the five-stone checkpoint, **Coverage** `0.95` puts the unrestricted first stone into the cliff. **Start Reach** `0.45` leaves `0.05` tiles of clearance along the route when the first centre is half a tile from the rim. [Stepping Stones checkpoint](../ps1_level_tools/docs/Intelligent%20UI/index.html#cliff-landings).

![Five stepping stones lead away from a cliff, with a shorter first stone beside the rim.](../ps1_level_tools/docs/images/cliff-landings-05-stones.webp)

### Ridge Landing

[Build the crossing in five steps](../ps1_level_tools/docs/Intelligent%20UI/index.html#ridge-landing). In **01**, two separate floor patches touch along the same line. Use **Stitch Edges** with **Rows** at 0 and **Flip Faces** off. Eight edges meet sixteen. The coarser side gains the missing cuts and the two patches share the border.

![The shared border between the landing and the court](../ps1_level_tools/docs/images/ridge-landing-seam.webp)

In **02**, select **Upper Levels from Floor** and choose **Upper Gallery**. Use **Turn Space** 0.25 and keep **Walkway Width** and **Rise** at 3. The 12 by 12 room fits. The longer 20 by 8 strip is too narrow. The 64 cells outside the room become a lookout.

In **03**, keep **Transition** and **Match Edge Width** on in **Live Bridge from Edges**. The bank slopes across the path. The first row of the bridge follows it. In **04** run **Check Before Baking**, then **Bake Bridge to Mesh** with **Join Into Starting Mesh** on. Keep this copy to edit the guide.

![The finished gallery, bridge and lookout in Ridge Landing](../ps1_level_tools/docs/images/ridge-landing-court.webp)

Start **Play Test** from the saved cursor in **05**. Climb the gallery and return to the bridge. Take the side path through the lookout and check the camera again on the way back.

### Arcade Approach and diagonal joins

[Walk Arcade Approach](../ps1_level_tools/docs/Intelligent%20UI/index.html#join-trials) in **Play Test**. Follow the sand path through the doorway and turn left. Try the gallery separately in **04**. On the selected 14 by 12 floor, set **Walkway Width** to 3 and **Rise** to 4. The climb uses the longer side. A fixed connection can still determine the direction.

![The approach, court, doorway and upper walk](../ps1_level_tools/docs/images/join-trials-court.webp)

Open **02** and run **Check Before Baking**. If a flat diagonal fence or wall cannot join, use **F3 → Fit Join Clearance**. Review the offset or wall thickness, then choose **Apply Fit**. The points stay put. Check again before **Bake and Join**. Compare the feet in **03**. For a different kind of landing, start a live bridge on the selected edges in **05** and compare the kerbs with **06**.

![Seven diagonal fence posts meeting the floor](../ps1_level_tools/docs/images/join-trials-seam.webp)

## Tune live scenery before converting it

### Give crystals and islands room

In Object Mode select a live **Crystal Cluster** or **Floating Island** and use **Start Here → Fit Piece Clearance** or `F3`. It tests one control at a time on a copy. Choose **Apply Fit** for the first passing proposal or press `Esc` to keep the current shape. It preserves guide vertices, seeds and crystal count. If every trial fails, the settings stay as they were. Inspect nearby objects and run a separate join check before attaching it to a floor.

- **Crystal Cluster.** **Auto Spacing** checks individual shard positions after variation. It separates shards within each cluster and can widen crowded footprints. Turn it off for free placement. If nearby clusters still intersect, spread their centre vertices in Edit Mode or try a fit, which can reduce radius by up to half. Enable **Crystal Gradient** to use **Base Shade** and **Tip Glow** for vertex-colour brightness. The gradient emits no light.
- **Floating Island.** The keel follows the rock rings. **Check Before Baking** flags open, branched or crossing source outlines. Use a single closed loop of at least three vertices, or remove the guide edges to use the built-in outline. Fit Piece Clearance can ease **Pinch** to give built-in island tips room. It can also try Roughness, Bend or Jaggedness on the built-in shape. On a drawn outline it tests Jaggedness and keeps the shape you drew.

![Orange-red highlights on two purple crystal clusters mark the shards that cross.](../ps1_level_tools/docs/images/piece-clearance-01-clusters.webp)

Try the crystal checkpoint with two centres three tiles apart. Compare radius `1` with the proposed `0.5`, then decide whether to keep thinner shards or spread the centres yourself. Save a copy before updating or refreshing an existing level. Refreshed live pieces can change shape, including crowded crystal footprints. [Piece Clearance lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#piece-clearance) and [Crystal Gradient reference](../ps1_level_tools/docs/TOOL_GUIDE.html#crystal-gradient).

### Inspect refreshed courts, craters and arches

![Corner towers and wall courses share one perimeter around an open court.](../ps1_level_tools/docs/images/live-landmarks-court.webp)

Open the [live landmarks lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#live-landmarks) to compare five editable examples. The default Boundary Court uses 224 triangles. A ring of paving carries the tower detail, leaving four broad quads at the centre. **Centre Inlay** adds a flat accent with the floor role. Adjust **Inlay Size** or switch the inlay off for 208 triangles. **Simple Towers** uses six sides. Turn it off for ten sides and 328 triangles. New towers start at a radius of half a tile.

- **Boundary Court.** Older courts can have towers crossing their walls. Turn off **Corner Towers** to inspect the plain shell. The library asset welds the towers, wall courses and platform at a shared perimeter, uses faceted tower tops and can space towers farther apart on small courts. Use **Floor** and **Underside** for a closed platform.
- **Crater Volcano and Coarse Crater.** The rock apron meets the shell at every **Profile Subdivisions** setting. Lava stays independent for hiding or separate export.
- **Arch Arcade and Molten Pavilion.** Quads with a straight corner split into triangles before UV projection. Fine arcade arches spread their first facets away from the piers and retain the requested segment count.
- **Fences and rooms.** A fence built from selected edges or faces can retry with a smaller detail setting if that change clears a preview fault. Read the reported value and refine it in **Start Here**. A fitted room can reuse a matching wire outline when its anchors and edges match.

The three shipped native libraries store neutral **PS1 Tint** even when you append an object with the add-on disabled. Inspect geometry and texture placement after refreshing an existing scene, especially across tight turns and crowded parts. [Live setpiece lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#live-setpiece-tour) · [Live geometry controls](../ps1_level_tools/docs/TOOL_GUIDE.html#live-nodes) · [Fence, wall cap and room outline checks](../ps1_level_tools/docs/TOOL_GUIDE.html#edge-repairs).

## Refine, texture and repair the mesh

### Even out edges and soften a corner

**PS1 LoopTools** works on the edges you already have. **Space Edges Evenly** spreads the points along a chain, **Bend Edge Arc** curves a ledge and **Regular Polygon Loop** prepares flat sides for corridors. **Chamfer Wall Corner** cuts a narrow face through every row of a stacked corner. Use **Change Chamfer Width** or **Unchamfer** later. [Shape edge chains](../ps1_level_tools/docs/Intelligent%20UI/index.html#lesson-52-looptools-shaping) · [Chamfer a wall corner](../ps1_level_tools/docs/Intelligent%20UI/index.html#lesson-53-corner-chamfer).

![A stacked wall corner is selected, chamfered and then widened.](../ps1_level_tools/docs/images/chamfer-corner.webp)

### Adjust heights and roughen rock

Select vertices and choose **Level**, **Ramp**, **Slope** or **Steps** to set their heights. **Rock** adds uneven shape, and **Relax** eases it again. Leave the three pin options on while borders and connections still need to meet. Start **Rock** at **Amount** `0.12` and press `F9` to try another seed. [Set heights](../ps1_level_tools/docs/Intelligent%20UI/index.html#heights) · [Shape rock](../ps1_level_tools/docs/Intelligent%20UI/index.html#rock).

### Use one atlas and paint light

Open **Atlas & Tint** and choose **Spyro Atlas Material** to load your atlas image. **Convert to One Atlas** puts the same material on the other selected meshes. Assign a tile to selected faces, or set **Default Tile** and **Role Tiles** for live pieces. **Tint** stores light in vertex colours, and `0.5` leaves the picture unchanged. When the shape is final, **Bake Tint Shading** fills it with dark corners and bright tops, or a coloured sun and shade. [Map one shared atlas](../ps1_level_tools/docs/Intelligent%20UI/index.html#materials) · [Put faces on a tile](../ps1_level_tools/docs/Intelligent%20UI/index.html#set-faces-default-tile).

### Find and close bad seams

Run **Mesh Workshop → Check Level Mesh**. It selects the worst fault it finds so you can see where it is. **Weld as You Edit** joins points as you move them onto a neighbour. In Object Mode, **Finish → PS1 Cleanup** merges coincident points and removes loose bits. [Repair a T-junction](../ps1_level_tools/docs/Intelligent%20UI/index.html#mesh-report-repair) · [Weld and clean a seam](../ps1_level_tools/docs/Intelligent%20UI/index.html#seam-cleanup).

## Check joins, headroom and movement

### Keep the guide editable through a trial join

For a live path in Object Mode, use **Selected Path Profile → Check Before Baking**. The width notice estimates clearance. The full check examines the generated surface. **Make from Curve** also checks the generated path when the width estimate gives no warning. **Check Before Baking** works from the Live Bend guide or its bent mesh. Use `F9` to match **Transition Strips** and **Re-cut Floor Round Base** to the planned bake wherever those options appear.

The default **Bake and Join** and attached bridge bake try the seam on a temporary copy. New mesh faults, unwelded contacts, significant floor loss or an incomplete check stop the join. Large levels can take longer to check. A stair starting on an edge with two faces may need an open landing edge. Adjust the guide or landing and run the check again. **Join Anyway** overrides the check where available. To keep an independent mesh, use **Finish → Convert to Mesh Copies**, which reports faults on live copies, or disable **Join Into Starting Mesh** when baking a bridge. Inspect the result with **Check Level Mesh**.

Joining also stops when another object shares the target mesh. Make the target single-user or keep a separate piece. **Stitch Edges** preserves the original border if its strip would face the wrong way along one side. Check the selected runs and face normals. **Carry On from the Wall** requires an open far edge, so a cap sharing that edge prevents an extra face. [Clean live joins](../ps1_level_tools/docs/TOOL_GUIDE.html#clean-live-joins) and [linked duplicates and Make Single User](../ps1_level_tools/docs/TOOL_GUIDE.html#linked-duplicates).

### Inspect a triangle path

[Try Low Gate](../ps1_level_tools/docs/Intelligent%20UI/index.html#low-gate). In Edit Mode select a centre line of floor edges. Use **Check Route Clearance** with **Include Nearby Objects** to test a separate arch. At a width and headroom of two tiles, the low opening flags two edges. The higher opening keeps all ten input edges selected. Use **F9** to compare settings on the same input.

![Two edges under a low arch need more headroom](../ps1_level_tools/docs/images/low-gate-low.webp)

### Keep a corner in view

[Try the camera diagram](../ps1_level_tools/docs/Intelligent%20UI/index.html#camera-clearance) or start **Play Test** in the cave. In a following perspective view, turn beside the wall with the middle mouse button and press **V** to compare wall clearance. **Home** frames the player at 2.5 tiles. Scroll to change the distance. **Esc** finishes the test. Your game still controls its own camera.

### Rehearse a full route at Harbour Court

Open [Harbour Court](../ps1_level_tools/docs/Intelligent%20UI/index.html#harbour-court) and save your own copy of 01. Walk the route in the viewport from the lower approach to the octagonal court. Turn right at the top of the stairs and follow the paving onto the arcade.

![The stair climbs beside the canal. The upper path connects the court and the three arches.](../ps1_level_tools/docs/images/harbour-court-route.webp)

Reveal **Harbour Battlement** in the Outliner. Select only that guide. In Edit Mode select its endpoint closest to the cliff. Press `G`, `Y`, type `4.096` and press Enter to move it two tiles towards the back corner. Return to Object Mode. Run **Check Before Baking**, then **Bake and Join into Harbour**. Compare your result with 02.

![The right-hand wall ends two tiles sooner. The land drops from 1,956 to 1,936 triangles with all 106 outside edges intact.](../ps1_level_tools/docs/images/harbour-court-short.webp)

In **Review & Export**, run **Check Export Selection** on Harbour alone. Add Canal in the Outliner and check again. The two surfaces total 1,940 triangles. UV 0 shows the first UV layer. Tint shows the storage kind. Surface roles describe the Blender mesh. The report checks each selected object separately, so inspect the joins between objects yourself.

Open 03 to inspect the atlas and Tint in Material Preview. This painting happened after the last join. Use 01 for the wall edit so the replacement does not erase later work. Export both surfaces with **Match Game Tile** enabled. Import at scale 1 with vertex colours set to **Replace** in Unreal. The sample uses separate land and water meshes. Collision and movement need a separate in-game test.

### Walk the Harbour Court route

The visible stairs rise by up to 0.375 tile per step. The Play Test walking limit is about 0.074 tile. Open Harbour Court checkpoint 04 to try an independent collision surface with a ramp and a gentle court entrance. Start Play Test at the saved cursor. Walk up the slope and turn right at the court. Press Esc to stop. The 03 export keeps its visible stairs.

![A smooth ramp follows the stair run on the separate collision surface.](../ps1_level_tools/docs/images/harbour-court-walk.webp)

### Build a collision ramp for your own stairs

Open [Stair collision](../ps1_level_tools/docs/Intelligent%20UI/index.html#stair-collision). In Object Mode select a live Stair Flight and choose **Review & Export → Build Stair Collision Ramp**. The tool uses the tread edges and keeps the landing flat. Check the maximum slope against your controller. The sample rises one tile over four on each leg.

![A continuous collision surface follows the two flights around the flat turn.](../ps1_level_tools/docs/images/stair-collision-ramp.webp)

After changing the flight, select its ramp to rebuild. A hand-edited ramp is protected. Select the guide to start a new copy. Hide the original steps during Play Test and export the collision surface separately. Check floor contact at both ends in the engine.

### Inspect landings and room proportions

Open [Landing gaps and visual audit](../ps1_level_tools/docs/Intelligent%20UI/index.html#level-review). Select the floors, walls and ceiling, then select the collision ramp last. Run **Review & Export → Check Ramp Connections**. Adjust the player height, radius, step limit and maximum slope for your game. Check the route with actual movement after sampling.

![Raising the orange ceiling half a tile clears the turn for the sample player.](../ps1_level_tools/docs/images/level-review-high.webp)

Open 02 and choose **Review Face Proportions**. Compare **Long Faces** and **UV Density**. The first highlights the five-tile panel. The second selects a square at the opposite end. Its texture covers less UV space than neighbouring panels of the same material and role.

![Compare the long orange panel with the five square panels beside it.](../ps1_level_tools/docs/images/level-review-wall.webp)

## Choose a scale and export the mesh

### Check the scale before building

For a Source level, check a four-tile span. It should measure **8.192** in Blender. **Export Raw OBJ** writes the same span as **8192** in native coordinates. Keep the next step at **1.0×** when it expects native coordinates. Raw OBJ carries the mesh. A playable level still requires game-specific packaging.

Measure a known tile in world space. In **PS1 Tools → Level Units**, keep **Spyro 1 Source** for a 2.048-unit tile. With **Unreal Target → Current Port**, the FBX step multiplies it by 1.22. Choose **Game Metres** for geometry already at 2.49856 units per tile. Its FBX multiplier is 1. **Generator Raw** uses 2048 units and a multiplier of 0.00122. All three land at 249.856 cm per tile with **Match Game Tile** enabled. Measure four tiles after import and expect 9.99424 metres.

The preset sets the scale for new work. Existing objects, modifiers and their stored tiles stay as they were. **Check Export Selection** flags a stored tile that differs from the scene. For an untagged import, measure the mesh before adding new pieces. A tile already enlarged by 1.22 grows to about 304.824 cm if you apply that multiplier again.

### Compare player proportions

Keep **Current Port** when adding to an existing Unreal map. In a separate test map, **S1 Collision Match** makes the radius of a 48 cm capsule occupy the same fraction of a tile as 356 of 2048 native units. With **Match Game Tile** on, the FBX tile becomes 276.135 cm. Distances in tiles change. Recheck the last step, the longest jump and each narrow gate.

For a visual comparison, use **Load Spyro Model** and then **Level Units → Unreal Target → Custom**. Read the idle height and the suggested tile length. Enter that value only if matching the reference height is the priority. The S1 comparison uses a median height of 702 native units. Shape and animation vary between models.

For **Spyro Maker**, start new geometry with its four-unit preset. To reuse a 2.048-unit Source level, work on a separate baked copy. Scale the entire layout about the world origin by 1.953125 once, including translations. Export a native GLB with Scene Unit Scale 1. Four tiles should span 16 Maker units. The Unreal multiplier has no role in this export.

### Check a texture before changing your UVs

[Compare UV precision](../ps1_level_tools/docs/Intelligent%20UI/index.html#uv-precision). In **Check Export Selection** set **Texture Side** in pixels. The estimate uses the first UV channel and the default UE 4.27 static mesh settings. **Review Face Proportions → Inspect Faces → UE UV Precision** selects affected faces. In Edit Mode it reads visible base faces, including edits still in progress. No UVs move.

When updating an old level, open a copy first. If a live group needs replacing and its old nodes might be unique, the add-on can retain a group ending in **(before update)**. Look in the Geometry Nodes group selector. The backup stays in the file if you remove its Asset Browser mark. A group already missing from a saved file needs an earlier copy.

### Practice the whole route and inspect the export

![A connected starting court, two half-tile rises and upper landing form the stepped lookout.](../ps1_level_tools/docs/images/lookout-04-lookout.webp)

- **Build a lookout.** Extend the four-by-four starting court by six rows, then three more. Select the nine new rows and use **Steps from Faces** for two half-tile rises. Check the connected mesh and reserve room for the player to turn at the upper landing. [Stepped lookout project](../ps1_level_tools/docs/Intelligent%20UI/index.html#lookout-project).
- **Repair a floor seam.** Run **Check Level Mesh** and select the first problem. Use **Find Unjoined Contacts** in Edit Mode with **Weld** off to locate the duplicate pair and the vertex that rests on the other face’s edge. Turn on **Weld** once you have inspected the contacts, then run the check again. Seven open outside edges belong on the repaired sample. [T-junction repair lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#mesh-report-repair).
- **Read a cliff corner.** Compare the same right-angle guide with Sharp Handles, a deeper **Back Slope Depth** and a smooth middle point. A deep slope can pinch where it has too little room to make a mitre. Shorten the reach or spread the guide points and inspect the surface. [Cliff corners and mitres lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#cliff-mitres).
- **Export the textured lookout.** Inspect the packed atlas in the sample, `UVMap` in UV Maps and `Tint` in Color Attributes. In **Atlas & Tint**, compare Float (FBX Linear), with neutral `0.5`, and Byte (FBX sRGB), with neutral byte `128`. Use **Review & Export → Export Unreal FBX** with **Check Level Mesh First** and **Export Tint & UVMap Layers** enabled for the exercise. The optional check evaluates curves and meshes with visible modifiers. Read its warnings and reimport the FBX in an empty Blender file. For the Unreal 4.27 exercise, import as a Static Mesh and choose **Replace** under **Vertex Color Import Option**. Inspect the UVs, vertex colours, material and collision, then test the climb and descent with the player. The exporter restores source colour-attribute choices even when the active or render choice began empty. [Unreal FBX lesson](../ps1_level_tools/docs/Intelligent%20UI/index.html#export-unreal-fbx) and [export layer reference](../ps1_level_tools/docs/TOOL_GUIDE.html#unreal-layers).

Workshop search finds quick references by name, tags and explanatory text. Try `make single user`, `survey accuracy`, `UVMap` or `mitre`. [Survey Level accuracy](../ps1_level_tools/docs/TOOL_GUIDE.html#survey-accuracy) and [reading a mesh check](../ps1_level_tools/docs/TOOL_GUIDE.html#read-mesh-check).
