"""One-click PS1 Viewport & Grid Setup (`ps1_level_tools/viewport_preset.py`).

Configures Blender's 3D Viewport for Spyro / PS1 level editing with a single-material texture
atlas (Sprotile workflow) and Tint vertex shading:
- Solid shading with Flat lighting: Texture colour when an Atlas Material is chosen, otherwise
  vertex colour. Solid mode shows one or the other; texture x Tint needs Material Preview.
- Closest (nearest-neighbour) filtering on the Atlas Material's image nodes to prevent tile bleed.
- Floor grid and clipping scaled to one Level Units tile (2.048 for Spyro source units, 2048 raw).
"""

import bpy
from bpy.props import BoolProperty

PS1_TILE_UNIT = 2.048


def set_nearest_filtering_on_material(mat):
    """Set all Image Texture nodes in `mat` to 'Closest' interpolation to avoid atlas seam bleed."""
    # Go by the node tree: use_nodes is deprecated in Blender 5 (removed in 6.0).
    if mat is None or mat.node_tree is None:
        return 0
    updated = 0
    for node in mat.node_tree.nodes:
        if node.type == 'TEX_IMAGE' and getattr(node, "interpolation", None) != 'Closest':
            node.interpolation = 'Closest'
            updated += 1
    return updated


def apply_ps1_viewport_preset(context, snap_grid_to_tile=True, nearest_textures=True):
    """Configure all 3D Viewports in the current screen for crisp PS1 atlas + Tint editing."""
    scene = context.scene
    st = getattr(scene, "ps1_settings", None)
    atlas = getattr(st, "atlas_material", None) if st else None
    # Follow Level Units: the RAW preset is 2048 scene units per tile, so fixed metre
    # values would clip the whole level away and draw a grid 1000x too fine.
    tile = float(getattr(st, "tile", PS1_TILE_UNIT) or PS1_TILE_UNIT) if st else PS1_TILE_UNIT
    k = tile / PS1_TILE_UNIT

    tex_nodes_updated = 0
    if nearest_textures:
        if atlas is not None:
            tex_nodes_updated += set_nearest_filtering_on_material(atlas)
        for mat in bpy.data.materials:
            if mat != atlas and mat.name.startswith("PS1"):
                tex_nodes_updated += set_nearest_filtering_on_material(mat)

    viewports_updated = 0
    screen = context.screen
    if screen is not None:
        for area in screen.areas:
            if area.type != 'VIEW_3D':
                continue
            for space in area.spaces:
                if space.type != 'VIEW_3D':
                    continue
                shading = space.shading
                shading.type = 'SOLID'
                shading.light = 'FLAT'
                shading.color_type = 'TEXTURE' if atlas is not None else 'VERTEX'
                shading.show_backface_culling = True
                shading.show_shadows = False
                shading.show_cavity = False

                # Blender's "Adjust Last Operation" panel (the F9 settings, bottom-left of the view). Users who
                # switched it off in View never see a tool's settings appear after it runs.
                # Only switch it on when it is off, and never in background mode: assigning this flag without a
                # window (even to its current value) crashed Blender 4.4.
                if (not bpy.app.background and hasattr(space, "show_region_hud")
                        and not space.show_region_hud):
                    space.show_region_hud = True

                space.clip_start = 0.1 * k
                space.clip_end = max(space.clip_end, 1000.0 * k)

                if snap_grid_to_tile and hasattr(space, "overlay"):
                    space.overlay.grid_scale = tile
                    space.overlay.grid_subdivisions = 4
                viewports_updated += 1

    return viewports_updated, tex_nodes_updated


class PS1_OT_setup_viewport(bpy.types.Operator):
    """Set 3D Viewport to Flat shading, align the grid to one Level Units tile, show the Adjust Last Operation panel and set Closest filtering on the Atlas Material"""
    bl_idname = "ps1.setup_viewport"
    bl_label = "Setup PS1 Viewport"
    bl_options = {'REGISTER', 'UNDO'}

    snap_grid_to_tile: BoolProperty(
        name="Align Grid to Level Tile",
        default=True,
        description="Scale the 3D Viewport floor grid to one Level Units tile (2.048 for Spyro source units) with 4 subdivisions"
    )
    nearest_textures: BoolProperty(
        name="Crisp Atlas Filtering (Closest)",
        default=True,
        description="Set Image Texture nodes on the Atlas Material to Closest interpolation to prevent UV seam bleeding"
    )

    def execute(self, context):
        views, nodes = apply_ps1_viewport_preset(
            context,
            snap_grid_to_tile=self.snap_grid_to_tile,
            nearest_textures=self.nearest_textures,
        )
        self.report(
            {'INFO'},
            f"PS1 Viewport configured ({views} view(s) set to Flat shading, {nodes} texture node(s) set to Closest)"
        )
        return {'FINISHED'}


WELD_KEY = "ps1_weld_as_you_edit"     # on the scene: the snapping and Auto Merge settings to put back
WELD_TILES = 0.02                     # the distance Find Unjoined Contacts and Check Level Mesh use


def _weld_state(ts):
    return {
        "use_mesh_automerge": ts.use_mesh_automerge,
        "use_mesh_automerge_and_split": ts.use_mesh_automerge_and_split,
        "double_threshold": ts.double_threshold,
        "snap_elements": sorted(ts.snap_elements),
        "use_snap_grid_absolute": ts.use_snap_grid_absolute,
    }


def core_tile(scene):
    st = getattr(scene, "ps1_settings", None)
    return float(getattr(st, "tile", PS1_TILE_UNIT) or PS1_TILE_UNIT) if st else PS1_TILE_UNIT


def weld_as_you_edit_on(scene):
    return WELD_KEY in scene


def set_weld_as_you_edit(scene, on):
    """Switch Blender's own Auto Merge (with Split Edges & Faces) and vertex / edge snapping on at one Level
    Units tolerance, remembering what was there; off puts those settings back exactly. Returns the distance."""
    import json
    ts = scene.tool_settings
    tile = core_tile(scene)
    if on:
        if WELD_KEY not in scene:
            scene[WELD_KEY] = json.dumps(_weld_state(ts))
        ts.use_mesh_automerge = True
        ts.use_mesh_automerge_and_split = True
        # Blender stops Auto Merge's distance at 1 unit: in RAW Level Units (2048 a tile) that is far under 0.02 tile,
        # so there only moves snapped onto a vertex or edge (Ctrl) weld, which they do exactly
        cap = ts.bl_rna.properties["double_threshold"].hard_max
        ts.double_threshold = min(WELD_TILES * tile, cap)
        # Ctrl while moving snaps onto vertices and edges, where Auto Merge then welds; Increment snaps to the tile grid
        ts.snap_elements = set(ts.snap_elements) | {"VERTEX", "EDGE"}
        ts.use_snap_grid_absolute = True
        return ts.double_threshold
    saved = scene.get(WELD_KEY)
    if saved is not None:
        old = json.loads(saved)
        ts.use_mesh_automerge = old["use_mesh_automerge"]
        ts.use_mesh_automerge_and_split = old["use_mesh_automerge_and_split"]
        ts.double_threshold = old["double_threshold"]
        ts.snap_elements = set(old["snap_elements"]) or {"INCREMENT"}
        ts.use_snap_grid_absolute = old["use_snap_grid_absolute"]
        del scene[WELD_KEY]
    return 0.0


class PS1_OT_weld_as_you_edit(bpy.types.Operator):
    """Weld as you edit: Blender's Auto Merge with Split Edges & Faces at 0.02 tile (the Find Unjoined Contacts
distance), so a vertex you move onto another vertex, edge or face joins it there. Hold Ctrl while moving to snap
onto vertices and edges; Increment snapping follows the tile grid. Run again to put your own settings back"""
    bl_idname = "ps1.weld_as_you_edit"
    bl_label = "Weld as You Edit"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        if weld_as_you_edit_on(scene):
            set_weld_as_you_edit(scene, False)
            self.report({'INFO'}, "Weld as You Edit off: your Auto Merge and snapping settings are back")
        else:
            d = set_weld_as_you_edit(scene, True)
            tile = core_tile(scene)
            if d < WELD_TILES * tile - 1e-9:
                self.report({'INFO'}, f"Weld as You Edit on. Blender's Auto Merge distance stops at {d:g} unit "
                                      f"({d / tile:.2g} tile here), so hold Ctrl while moving to snap onto a vertex or "
                                      "edge: snapped moves weld exactly")
            else:
                self.report({'INFO'}, f"Weld as You Edit on: vertices moved within {WELD_TILES:g} tile ({d:.4g} units) "
                                      "of a vertex, edge or face join it. Hold Ctrl while moving to snap onto them")
        return {'FINISHED'}


def draw_weld_toggle(layout, context):
    on = weld_as_you_edit_on(context.scene)
    layout.operator("ps1.weld_as_you_edit", icon='AUTOMERGE_ON' if on else 'AUTOMERGE_OFF', depress=on,
                    text="Weld as You Edit" + (": On" if on else ""))


CLASSES = (PS1_OT_setup_viewport, PS1_OT_weld_as_you_edit)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
