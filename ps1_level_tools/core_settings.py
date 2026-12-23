# SPDX-License-Identifier: GPL-3.0-or-later
"""Scene and add-on settings: the PS1 Settings and Preferences property groups, units and the tile size, Tint attribute
names, and which panels show."""
import math
import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty,
                       StringProperty)
from .package import core
from .tint_kind import KINDS as _TINT_KINDS


ADDON_ID = __package__ or __name__

# One authored tile has one target length in the game. The FBX exporter, Play
# Test and Reach all use this value, independently of Blender's display units.
PS1_TILE_UNIT = 2.048
PORT_SCALE = 1.22
PORT_TILE_CM = PS1_TILE_UNIT * 100.0 * PORT_SCALE

# tile, lattice quantum, raw PS1 units per scene unit
UNIT_PRESETS = {
    'SOURCE': (PS1_TILE_UNIT, 0.016, 1000.0),
    'RAW': (2048.0, 16.0, 1.0),
    'GAME': (PORT_TILE_CM / 100.0, 0.016 * PORT_SCALE, 1000.0 / PORT_SCALE),
    'MAKER': (4., 0.03125, 512.),
}



# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def _atlas_update(self, context):
    """Atlas Material, Default Tile, Role Tiles: every live piece's faces follow at once (atlas_tiles)."""
    from . import atlas_tiles
    atlas_tiles.settings_changed(self, context)


def _units_update(self, context):
    p = UNIT_PRESETS.get(self.units)
    if p:
        self["tile"], self["quantum"], self["raw_per_unit"] = p


def _custom_update(self, context):
    p = UNIT_PRESETS.get(self.units)
    # RNA stores single precision. Re-entering a preset value must keep the preset.
    if p and not all(math.isclose(a, b, rel_tol=1e-7) for a, b in zip(
            (self.tile, self.quantum, self.raw_per_unit), p)):
        self["units"] = 2  # CUSTOM, set without re-triggering the preset



class PS1_AtlasRoleTile(bpy.types.PropertyGroup):
    """The tile a surface role starts on (Atlas Material > Role Tiles)."""
    role: StringProperty(name="Role")
    row: IntProperty(name="Row", default=1, min=1, soft_max=128, update=_atlas_update,
                     description="Row in the Atlas Material's picture, counted from 1 at the top")
    col: IntProperty(name="Column", default=1, min=1, soft_max=64, update=_atlas_update,
                     description="Column in the Atlas Material's picture, counted from 1 at the left")


class PS1_Settings(bpy.types.PropertyGroup):
    ground_live: BoolProperty(name="Rebuild While Editing", default=False,
        description="Ground & Water: when you move, reshape or change the settings of a region curve, stair marker "
                    "or seated object a Ground was built from, that Ground rebuilds in place a moment later. A Ground "
                    "you have edited since it was built (its mesh, UVs or colours) is left alone")
    ground_fill: EnumProperty(name="Fill", default='RINGS', items=[
        ('RINGS', "Rings", "A world grid in the middle of each area and a loop that follows every boundary"),
        ('LATTICE', "Lattice", "Spyro 1's ground: the world grid runs right up to every wall, its points slid onto "
                               "the curve (banks, leaning walls and walls with stairs keep the ring fill)")],
        description="How Build Ground fills each area: the Build Ground button names the fill it will use. F9 "
                    "changes it for the ground just built only")
    keep_earlier_builds: BoolProperty(name="Keep Earlier Builds", default=True,
        description="When Build Ground runs again, a footprint is reshaped or a cave is converted again, keep the "
                    "earlier result, hidden in the Outliner. Off: the earlier result is deleted, unless it was saved "
                    "from the Workshop or something else still uses it")
    atlas_material: PointerProperty(name="Atlas Material", type=bpy.types.Material, update=_atlas_update,
        description="The one material new pieces use: your Sprotile giga-atlas material, or one Spyro Atlas Material "
                    "makes. Each face shows one 64 px tile of it, live pieces included: its surface role's tile or "
                    "the Default Tile, until Sprotile picks the real one. Empty: pieces are greyboxed")
    atlas_tile_row: IntProperty(name="Row", default=3, min=1, soft_max=128, update=_atlas_update,
        description="Default Tile: its row in the Atlas Material's picture, counted from 1 at the top. The picture is "
                    "cut into 64 px tiles (the Giga Atlas is 64 columns by 128 rows). The default, row 3 column 8, is plain "
                    "grass in the Giga Atlas's Artisans block")
    atlas_tile_col: IntProperty(name="Column", default=8, min=1, soft_max=64, update=_atlas_update,
        description="Default Tile: its column in the Atlas Material's picture, counted from 1 at the left")
    atlas_role_tiling: BoolProperty(name="Tile by Surface Role", default=True, update=_atlas_update,
        description="Faces that have a surface role start on that role's tile (grass, rock, paving, floor, mouth, "
                    "exterior, water, shore) rather than all on the Default Tile. The defaults are Spyro tiles from "
                    "the Giga Atlas; change them under Role Tiles. Off: every face starts on the Default Tile (a grey "
                    "tile there gives a greybox look on the atlas)")
    atlas_role_tiles: CollectionProperty(type=PS1_AtlasRoleTile)
    atlas_start_tile: BoolProperty(name="Start Faces on the Default Tile", default=True, update=_atlas_update,
        description="Every face on the Atlas Material that still shows the whole atlas shows one tile instead: its "
                    "surface role's or the Default Tile. Live pieces show it as you build, and the faces an Edit Mode "
                    "builder adds get it as they are made; a mesh gets it when it is given the atlas (Spyro Atlas Material, Convert to One Atlas, a bake). Faces already mapped to a "
                    "tile are left alone. Sprotile picks the real tile afterwards")

    tint_kind: EnumProperty(name="Tint Kind", items=_TINT_KINDS, default='FLOAT',
        description="How this file stores Tint. Change it with Set Tint Kind, which converts the meshes too")

    units: EnumProperty(name="Units", description="Match the tile size already in the file. Existing geometry keeps its size", items=[
        ('SOURCE', "Spyro 1 Source", "Tile 2.048, lattice 0.016. Imported rips, and generator OBJs imported at 0.001"),
        ('RAW', "Generator Raw", "Tile 2048, lattice 16. generate_level.py coordinates exactly as written"),
        ('CUSTOM', "Custom", "Your own tile, lattice and raw-unit factor"),
        # Append so earlier files still read enum index 2 as Custom.
        ('GAME', "Game Metres", "One tile is already 2.49856 units. For levels built at game scale. "
                               "Changing Level Units does not resize geometry"),
        ('MAKER', "Spyro Maker", "Four units per tile for a native-size GLB. Use Blender Unit Scale 1. "
                                   "For existing Source geometry, scale a separate export copy by 1.953125 first"),
    ], default='SOURCE', update=_units_update)
    unreal_target: EnumProperty(name="Unreal Target", items=[
        ('PORT', "Current Port", "249.856 cm per tile. Matches the existing Artisans port. Keep for existing maps"),
        ('S1', "S1 Collision Match", "Match the original radius of 356 per 2048 units with the 48 cm Unreal capsule. "
                                    "Changes level size on export. Movement speeds and jump distances in cm stay fixed"),
        ('CUSTOM', "Custom", "Use your measured Unreal tile length in centimetres"),
    ], default='PORT', description="Sets tile length for Match Game Tile, Play Test, Spyro Reach and ramp checks. "
                                   "Existing geometry and native Maker exports keep their size")
    unreal_custom_cm: FloatProperty(name="Target Tile (cm)", default=PORT_TILE_CM, min=1., max=100000., precision=4,
                                    description="Centimetres per tile in Unreal. To match a known proportion, divide "
                                                "the character measurement in cm by the matching reference in tiles")

    tile: FloatProperty(name="Tile", default=PS1_TILE_UNIT, min=1e-4, precision=5, update=_custom_update,
                        description="One Spyro tile in scene units. Every size in these tools is in tiles")
    quantum: FloatProperty(name="Lattice", default=0.016, min=0.0, precision=5, update=_custom_update,
                           description="Grid quantum every coordinate snaps to (0 = no lattice)")
    raw_per_unit: FloatProperty(name="Raw per Unit", default=1000.0, min=1e-6, update=_custom_update,
                                description="Multiply scene units by this to get raw PS1 units (tile 2048)")
    snap: BoolProperty(name="Snap Bakes to Lattice", default=True,
                       description="Every coordinate a bake writes lands on the lattice, like the corpus")
    encoding: EnumProperty(name="Colour", items=[
        ('PS1', "PS1 x2 (0.5 = neutral)", "Tint is doubled in the shader: 0.5 leaves a texture unchanged, 1.0 is double-bright"),
        ('DIRECT', "Direct (1.0 = white)", "Plain vertex colour"),
    ], default='PS1')
    colour_attr: StringProperty(name="Attribute", default="Tint",
                                description="Corner colour attribute the shading tools write (Spyro pipeline: Tint)")


class PS1_Preferences(bpy.types.AddonPreferences):
    bl_idname = ADDON_ID

    finder_library_dir: StringProperty(name="My Pieces Folder", subtype='DIR_PATH',
        description="Personal saved variants and finder history. Blank uses Blender's user data folder")
    finder_packs_dir: StringProperty(name="Setpieces Folder", subtype='DIR_PATH',
        description="Where setpieces downloads are kept. Blank uses Blender's user data folder")
    finder_corpus_dir: StringProperty(name="Local Reference Corpus", subtype='DIR_PATH',
        description="Optional local folder containing kit/geometry_roster.json; source meshes stay here")

    show_advanced: BoolProperty(
        name="Show Advanced Panels", default=False,
        description="Show the specialist Shaping Modifiers panel. Off keeps the sidebar shorter; its tools and "
                    "anything made with them stay as they are, and the Tool Guide still has its page")

    show_object_panels_in_edit: BoolProperty(
        name="Show Object Mode Panels in Edit Mode", default=False,
        description="While you edit a mesh, also show the panels that add or rebuild whole pieces (Start Here, "
                    "Level Planner, Ground & Water, Setpieces, Ground Outlines, Curve Tools, "
                    "Shapes & Deforms, Selected Path Profile, Shaping Modifiers). Off keeps the Edit Mode sidebar to the tools that work "
                    "on the mesh you are editing; every panel comes back when you leave Edit Mode")

    edit_tools_by_select_mode: BoolProperty(
        name="Match Tools to Select Mode", default=False,
        description="In Edit Mode Workshop, list only the builders for the select mode you are in (vertex, edge "
                    "or face) and show the other groups as one button each that switches to their select mode. "
                    "Off lists every group at once. Some tools take more than one kind of selection (Rim Cap "
                    "works from faces too), so leave this off while following the guides. The right-click "
                    "PS1 Tools menu always has every tool")

    spyro_model_source: StringProperty(
        name="Spyro Model Export", subtype='FILE_PATH',
        description="The character_model.json Load Spyro Model last baked (written in Unreal by "
                    "tools/unreal/export_character_model.py). Play Test draws the baked model, kept in the add-on's "
                    "user folder; this only remembers where it came from")

    show_drag_handles: BoolProperty(
        name="Show Drag Handles", default=True,
        description="Arrows on the active live piece in Object Mode: drag them to change its height, width or "
                    "length, snapping to quarter tiles (Ctrl: free, Shift: fine, Esc: cancel). They follow the "
                    "viewport's Show Gizmo switch too")

    def draw(self, context):
        self.layout.prop(self, "show_advanced")
        self.layout.prop(self, "show_drag_handles")
        col = self.layout.column(align=True)
        col.label(text="While editing a mesh")
        col.prop(self, "show_object_panels_in_edit")
        col.prop(self, "edit_tools_by_select_mode")
        from . import edit_smart
        edit_smart.draw_key_preference(col, context)
        self.layout.prop(self, "finder_library_dir")
        self.layout.prop(self, "finder_packs_dir")
        self.layout.prop(self, "finder_corpus_dir")
        box = self.layout.box()
        box.label(text="Play Test")
        from . import play_test
        play_test.draw_model_status(box, context)
        box.prop(self, "spyro_model_source")


def settings(context):
    return context.scene.ps1_settings


def preferences(context=None):
    """This add-on's preferences, or None (e.g. while it is being registered)."""
    try:
        return (context or bpy.context).preferences.addons[ADDON_ID].preferences
    except (KeyError, AttributeError):
        return None


def advanced_shown(context=None):
    prefs = core().preferences(context)
    return True if prefs is None else bool(getattr(prefs, 'show_advanced', False))


def object_panels_shown(context=None):
    """False only while a mesh is being edited and the preference to keep every panel there is off."""
    context = context or bpy.context
    if getattr(context, 'mode', 'OBJECT') != 'EDIT_MESH':
        return True
    prefs = core().preferences(context)
    return True if prefs is None else bool(getattr(prefs, 'show_object_panels_in_edit', False))


def edit_tools_by_select_mode(context=None):
    prefs = core().preferences(context)
    return False if prefs is None else bool(getattr(prefs, 'edit_tools_by_select_mode', False))


def _clean(x):
    """FloatProperty is float32 (0.016 reads back as 0.0160000008); trim to 7 significant digits."""
    return float(f"{x:.7g}")


LEGACY_COLOUR_ATTRS = ("Tint", "Col", "Color")


def resolve_tile_size(scene=None, explicit_grid_size: float | None = None) -> float:
    """Return the scene's tile size, or the PS1 default of 2.048 when no scene setting is available."""
    if explicit_grid_size is not None and math.isfinite(explicit_grid_size) and explicit_grid_size > 0.0:
        return max(0.128, float(explicit_grid_size))
    if scene is not None:
        st = getattr(scene, "ps1_settings", None)
        tile_sz = getattr(st, "tile", getattr(st, 'tile_size', None)) if st else None
        if tile_sz is not None and math.isfinite(tile_sz) and tile_sz > 0.0:
            return float(tile_sz)
    return PS1_TILE_UNIT


def resolve_colour_attr_name(mesh=None, scene=None) -> str:
    """Return the vertex colour layer to write: the scene setting, else an existing Tint/Col/Color, else Tint."""
    if scene is not None:
        st = getattr(scene, "ps1_settings", None)
        configured = getattr(st, "colour_attr", None) if st else None
        if configured:
            return str(configured)
    if mesh is not None:
        for candidate in LEGACY_COLOUR_ATTRS:
            if mesh.color_attributes.get(candidate) is not None:
                return candidate
    return "Tint"


def tile_size(context):
    return _clean(resolve_tile_size(context.scene))


def game_tile_cm(context):
    """Target in engine centimetres, independent of the authoring grid and Blender display units."""
    st = settings(context)
    profile = getattr(st, 'unreal_target', 'PORT')
    if profile == 'S1':
        from .spyro_motion import RADIUS
        return RADIUS * 2048.0 / 356.0
    if profile == 'CUSTOM':
        return float(st.unreal_custom_cm)
    return PORT_TILE_CM


def port_scale(context):
    """FBX multiplier with display unit conversion off (one Blender unit = one metre)."""
    return game_tile_cm(context) / (100.0 * tile_size(context))


def scale_note(context, ob):
    """Flag tagged pieces from another unit system. Never rescale pieces separately."""
    value = ob.get('ps1_piece_tile')
    if value is None:
        return ''
    try:
        stored = float(value)
    except (TypeError, ValueError, OverflowError):
        stored = 0.
    if not math.isfinite(stored) or stored <= 0:
        return 'Invalid stored tile. Check ps1_piece_tile in Custom Properties'
    current = tile_size(context)
    if not math.isclose(stored, current, rel_tol=1e-5):
        return f'Stored tile {stored:g}, scene {current:g}. Check Level Units before export'
    return ''


def quantum(context):
    return _clean(settings(context).quantum)


def raw_tile_size(context):
    """Actual length of one authored tile in the OBJ. Preserve independent custom settings."""
    length = tile_size(context) * raw_scale(context)
    return 2048.0 if math.isclose(length, 2048.0, rel_tol=1e-7) else length


def raw_scale(context):
    return _clean(settings(context).raw_per_unit)
