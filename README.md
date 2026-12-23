# PS1 Level Tools

A Blender extension for making low-poly 3D platformer levels. Draw a cliff edge, cut a tunnel through a hillside or build a gallery above an existing floor. You can still move the path, change the rise of the stairs and widen the doorway while you work out how the level plays.

| Ground and level plans | Caves and tunnels | Paths and routes |
|:---:|:---:|:---:|
| [![Terraced courtyards on a lawn surrounded by water](ps1_level_tools/docs/images/planner-built-courtyards.webp)](docs/BUILDING_GUIDE.md#lay-out-the-ground-and-plan-a-level) | [![A live cave widens in the middle](ps1_level_tools/docs/images/live-cave-wide.webp)](docs/BUILDING_GUIDE.md#shape-live-caves-paths-and-mountains) | [![A path climbs from a canal to an upper court](ps1_level_tools/docs/images/harbour-court-route.webp)](docs/BUILDING_GUIDE.md#fit-routes-to-bends-banks-and-ledges) |
| **Rooms and houses** | **Walls and arches** | **Landmarks and scenery** |
| [![Four rooms linked to a central hub](ps1_level_tools/docs/images/room-network-hub.webp)](docs/BUILDING_GUIDE.md#plan-rooms-houses-and-caves) | [![An arched wall follows a corner](ps1_level_tools/docs/images/wall-layout-corner.webp)](docs/BUILDING_GUIDE.md#build-and-revise-walls-on-a-floor-border) | [![A walled court with corner towers](ps1_level_tools/docs/images/live-landmarks-court.webp)](docs/BUILDING_GUIDE.md#tune-live-scenery-before-converting-it) |

[Install](#install) · [Find a tool](#find-a-tool) · [Try a first build](#fit-stairs-to-a-sloping-bank) · [Choose the scale](#choose-the-scale) · [Illustrated guide](docs/BUILDING_GUIDE.md)

## Install

1. Use **Blender 5.2 or newer** (tested in 5.2 and 5.3). If you already have a project, save a backup first.
2. Download the numbered `ps1_level_tools` ZIP from [the latest release](../../releases/latest) and leave it zipped. In **Edit → Preferences → Get Extensions**, open the menu at the top right, choose **Install from Disk** and select the ZIP. Restart Blender.
3. In the 3D Viewport, press **N** and open **PS1 Tools → Start Here**. Leave **Atlas Material** blank to build in grey while you work on the layout.

GitHub’s **Download ZIP** button gives you the source files, not the installer.

## Find a tool

**Find & Create** lets you browse 162 built-in pieces and footprint outlines. Try searching for `arch`, `cave` or `tower`. Select a live piece to see its controls, then save a variation in **My pieces** if you want to reuse it.

Finished setpieces, such as towers, bridges and rock formations, are a separate download: **[616 Spyro setpieces on MEGA](https://mega.nz/file/P4MmwTpA#vKoW_wKgSt63tC4vQRnPOzzo6GBbHAybBuorLSg0Msg)** (72 MB). Leave the ZIP zipped, choose **Setpieces → Add Setpieces** in Find & Create and pick it. The gallery opens on the new pieces.

**Object Mode** is a good starting point for a new piece. In **Edit Mode**, select the edges or faces you want to build from and press **Shift+Q** for **Smart Build**. Blender’s **F3** search also finds the commands by name.

| What you want to do | Where to start | What you can change |
|---|---|---|
| Lay out hills, pools and terraces | **Ground Outline**, then **Build Ground** | Move the outlines, nest a pool inside a courtyard or raise a terrace. |
| Lay a path, ledge or river | **Path** in **Start Here** | Bend the guide, widen it at a point or bank the corners like a racetrack. |
| Build from a selection | **Smart Build** (**Shift+Q** in Edit Mode) | Raise a terrace, grow a roofed tower, cut an opening or join two edges with stairs. [See the builders](docs/BUILDING_GUIDE.md#grow-shapes-from-edges-and-faces). |
| Plan a whole level | **Level Planner** | Move the areas, swap an outline and preview the routes before you build. |
| Ring a level with mountains | **Add Mountain Range** or **Mountains around Selection** | Choose a style, drag the peaks and ledges, or follow the shape of the floor. |
| Connect two areas | **Live Bridge from Edges** or **Live Tunnel between Floors** | Reshape the crossing, widen the approach or adjust the landing. |
| Build a house, room or cave | **Room / Hall**, **Room Network** or **Cave** | Move a wall, change the roof or branch a passage. [See a room layout](docs/BUILDING_GUIDE.md#give-the-player-a-choice-of-routes). |
| Add a second storey | **Upper Levels from Floor** or **Balcony from Wall Faces** | Fit the walk to a selected floor or use a row of wall faces to set the balcony height. |
| Build along a border | **Wall Bays from Edges**, **Fence** or **Section Loft from Edges** | Place an arch, change one bay or give a ledge a shaped underside. |
| Place scenery | **Find & Create** | Search for a shape, adjust its proportions and save a variant in **My pieces**. |
| Texture and light the mesh | **Atlas & Tint** | Assign tiles to grass, walls and paths, then use **Bake Tint Shading** to store light and shade as vertex colours. |
| Tidy or repair a mesh | **PS1 LoopTools**, **Rock** or **PS1 Cleanup** | Space edges evenly, chamfer a corner, roughen a cliff or weld a seam. |
| Inspect the route | **Check Level Mesh**, **Spyro Reach** or **Play Test** | Locate bad seams, estimate a jump or check a narrow passage. |

## Fit stairs to a sloping bank

This exercise starts with four edges selected on a cliff. The lower floor slopes across the width of the stairs. The aim is to keep the treads flat while the foot of the stairs meets the bank.

| Start with the cliff edge | Inspect the joined flight |
|:---:|:---:|
| ![Four selected rim edges above a sloping floor](ps1_level_tools/docs/images/cliff-landings-01-bank.webp) | ![Flat treads meet the sloped bank at the bottom](ps1_level_tools/docs/images/cliff-landings-03-joined.webp) |

1. Press **F3 → Search PS1 Tutorials** and search for **cliff landing**. Open [01-bank.blend](ps1_level_tools/docs/Intelligent%20UI/practice/cliff-landings/01-bank.blend) from the lesson and use **Save As** to make a working copy.
2. With the four edges selected, press **F3 → Stairs**. Press **F9**, choose **Stair Flight** and enable **Custom Step Size**.
3. Set **Rise** to **−2** and **Length** to **4**. Keep **Fit Sloping Ground** on. Orbit the view to check both sides of the landing.
4. Run **Check Before Baking**. If the join is clear, choose **Bake and Join**, then run **Check Level Mesh** on the bank. If the tool flags a problem, adjust the guide and check again.

### When to bake

A **live** piece follows a guide. Select the piece to see its controls in **Start Here**. Press **Tab** to edit its guide points. Keep the piece live while the route is changing.

Use **Convert to Mesh Copies** when you want a separate mesh for hand edits. Use **Bake and Join** when the piece should share a border with the level. Finish the join before painting that area, since rebuilding the join can replace edited faces.

## Choose the scale

Measure an edge that represents one tile before choosing **Level Units**. Changing the preset leaves existing objects in place.

| Workflow | One tile | Four tiles |
|---|---:|---:|
| Original level rips in Blender · **Spyro 1 Source** | 2.048 | 8.192 |
| Native coordinates · **Export Raw OBJ** | 2,048 | 8,192 |
| Native-size GLB · **Spyro Maker** | 4 | 16 |

**Source → native geometry.** Keep the level at object scale 1. **Export Raw OBJ** converts Source coordinates to native units. Leave the next step at **1.0×** if it expects native coordinates. The OBJ carries geometry. Spyro 1 and OpenPete still need game-specific level packaging.

**Source → Spyro Maker.** For a new layout, start on the four-unit grid. For an existing Source level, scale a separate baked copy of the entire layout by **1.953125** once about the world origin. Export GLB with Scene Unit Scale 1 and import at native size.

**Unreal.** Choose **Unreal Target** separately. Leave **Match Game Tile** on for FBX and import at scale 1. The 1.22 multiplier belongs to the Source-to-Current-Port FBX workflow. [Compare player proportions](docs/BUILDING_GUIDE.md#check-the-scale-before-building).

## Learn as you build

The offline Workshop includes 125 lessons. Press **/** in the Workshop to search, or use **Help → Search PS1 Tutorials** in Blender. Try **outdoor area** for a connected level, **gatehouse** for a wall with openings or **seam** for repair exercises.

The optional learning kit contains the same practice scenes and guides. Extract it and open `docs/Intelligent UI/index.html` in a browser. Use `read.html` in the same folder for the reading edition.

- [Illustrated building guide](docs/BUILDING_GUIDE.md) · Follow a build from its starting selection to the finished mesh.
- [Tool Guide](ps1_level_tools/docs/TOOL_GUIDE.html) · Look up any button by the panel it is in. Open it from the Workshop or a downloaded copy.
- [Data notes](ps1_level_tools/DATA_NOTES.txt) · See which outlines are measured and which assets you supply yourself.
- [Contributing](CONTRIBUTING.md) · Report a problem or suggest a change.

## Report a problem

[Open a bug report](../../issues/new?template=bug_report.yml). The form asks for the tool, what you had selected and any warning you saw. A small example scene helps most.

## Licence and credits

PS1 Level Tools is licensed under [GPL-3.0-or-later](LICENSE). It is an independent fan project with no connection to the publishers of the games it takes its measurements from. The extension contains no game files, and names belong to their owners. The separate setpieces download holds shapes and pictures from the original levels, which this licence does not cover. The [data notes](ps1_level_tools/DATA_NOTES.txt) give the details.
