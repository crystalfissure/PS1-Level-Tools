# SPDX-License-Identifier: GPL-3.0-or-later
"""The add-on's own sidebar panels: Main, Object Details, Units, Paths, Curves, Finish and the Corpus tools."""
import bpy
from . import contract, scene_index
from .core_mesh import _tri_count
from .core_nodes import _iface_identifier
from .core_settings import game_tile_cm, port_scale, quantum, raw_tile_size, scale_note, settings, tile_size
from .path_group import PATH_PROFILES, get_path_modifier, path_profile_name
from .piece_sources import _all_sources
from .package import core, build_versions


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def split_row(layout):
    """A row whose property name gets two fifths of the width: beside a menu it was cut off at the sidebar's usual width."""
    row = layout.row()
    row.use_property_split = True
    row.use_property_decorate = False
    return row


class PS1_PT_main(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_label = "PS1 Level Tools"

    def draw(self, context):
        running, installed = build_versions()
        if installed and installed != running:
            box = self.layout.box()
            box.alert = True
            box.label(text=f'Running {running} · Installed {installed}', icon='INFO')
            box.label(text='Save and restart Blender to update.')
        else:
            self.layout.label(text=f'Running {running}')
        st = context.scene.ps1_settings
        prefs = core().preferences(context)
        if context.mode == 'EDIT_MESH' and prefs is not None:
            # The panels that add whole pieces step aside here (ux.OBJECT_MODE_PANELS); say so, and offer them.
            if prefs.show_object_panels_in_edit:
                self.layout.label(text="Editing a mesh. All panels shown.")
            else:
                self.layout.label(text="Editing a mesh: mesh tools only.")
            self.layout.prop(prefs, "show_object_panels_in_edit", text="Show Object Mode Panels")
        else:
            self.layout.label(text="Place pieces freely, join them later.")
        self.layout.prop(st, "keep_earlier_builds")
        mat = st.atlas_material
        kind = "Byte" if st.tint_kind == 'BYTE' else "Float"
        status = f"Atlas: {mat.name} · Tint: {kind}" if mat is not None else f"Greybox (no atlas) · Tint: {kind}"
        self.layout.label(text=status, icon='MATERIAL')


class PS1_PT_atlas(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_parent_id = "PS1_PT_main"
    bl_label = "Atlas & Tint"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 14

    def draw(self, context):
        st = context.scene.ps1_settings
        split_row(self.layout).prop(st, "atlas_material")
        self.layout.operator("ps1.apply_selected_atlas", icon='MATERIAL')
        self.layout.operator("ps1.spyro_atlas_material", icon='NODE_MATERIAL')
        from . import tint_kind
        tint_kind.draw(self.layout, st)
        # light stored in Tint: the whole mesh in Object Mode, the selected faces in Edit Mode
        shade = 'ps1.shade_selected' if context.mode == 'EDIT_MESH' else 'ps1.vertex_shade'
        self.layout.operator_menu_enum(shade, 'light_model', icon='SHADING_RENDERED')
        tile = self.layout.column(align=True)
        tile.prop(st, "atlas_start_tile")
        pair = tile.row(align=True)
        pair.prop(st, "atlas_tile_row")
        pair.prop(st, "atlas_tile_col")
        tile.prop(st, "atlas_role_tiling")
        if st.atlas_role_tiling:
            roles = self.layout.column(align=True)
            if st.atlas_role_tiles:
                for entry in st.atlas_role_tiles:
                    line = roles.row(align=True)
                    line.label(text=entry.role.capitalize())
                    line.prop(entry, "row", text="Row")
                    line.prop(entry, "col", text="Col")
                roles.operator("ps1.atlas_role_tiles", icon='LOOP_BACK')
            else:
                roles.operator("ps1.atlas_role_tiles", text="Edit Role Tiles", icon='PREFERENCES').reset = False
        buttons = self.layout.column(align=True)
        buttons.operator("ps1.atlas_default_tile", icon='UV')
        buttons.operator("ps1.atlas_default_tile", text="Set Faces to Role Tiles", icon='UV').by_role = True


def _curve_tris(ob_eval):
    """Triangles of a curve as evaluated (its live surface): a copy of the mesh, so Object Details keeps the count
    until the scene changes (scene_index) rather than copying it on every redraw."""
    try:
        m = ob_eval.to_mesh()
        return _tri_count(m) if m else 0
    finally:
        ob_eval.to_mesh_clear()


class PS1_PT_object_details(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_parent_id = "PS1_PT_main"
    bl_label = "Object Details & Recipes"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 85

    def draw(self, context):
        layout = self.layout
        layout.label(text=f"Tile {tile_size(context):g}  |  lattice {quantum(context):g}", icon='GRID')
        ob = context.active_object
        if ob is None:
            return
        if ob.type == 'MESH':
            box = layout.box()
            box.label(text="Object Mode Edges")
            row = box.row(align=True)
            row.prop(ob, "show_wire", text="Wireframe")
            row.prop(ob, "show_all_edges", text="All Edges")
            if not context.space_data.overlay.show_overlays:
                box.prop(context.space_data.overlay, "show_overlays", text="Enable Viewport Overlays")
        tris = None
        try:
            if ob.type == 'MESH' and ob.mode == 'OBJECT':
                tris = _tri_count(ob.evaluated_get(context.evaluated_depsgraph_get()).data)
            elif ob.type == 'MESH':
                tris = _tri_count(ob.data)
            elif ob.type == 'CURVE' and ob.mode == 'OBJECT':
                ob_eval = ob.evaluated_get(context.evaluated_depsgraph_get())
                tris = scene_index.kept(('object details tris', ob.as_pointer()), lambda: _curve_tris(ob_eval))
        except (RuntimeError, AttributeError, ReferenceError):
            tris = None
        row = layout.row()
        row.label(text=ob.name, icon='OBJECT_DATA')
        if tris is not None:
            row.label(text=f"{tris} tris")
        idname = ob.get('ps1_op')
        if idname:
            box = layout.box()
            try:
                mod, name = idname.split('.')
                label = getattr(getattr(bpy.ops, mod), name).get_rna_type().name
            except (AttributeError, KeyError, ValueError):
                label = idname
            box.label(text=f"Made by: {label}", icon='TOOL_SETTINGS')
            counts = contract.summary(ob)
            if counts:
                box.label(text="  ".join(f"{r} {n}" for r, n in counts.items()), icon='MATERIAL')
            row = box.column(align=True)
            contract.recipe_button(row, ob)
            if _all_sources(ob, write=False):
                row.operator("ps1.cave_edit_spine", text="Edit Source", icon='LOOP_BACK')
        elif ob.get('ps1_water_of'):
            layout.label(text=f"Water surface of {ob['ps1_water_of']}", icon='MOD_OCEAN')


def _purpose(layout, text):
    layout.label(text=text, icon='INFO')


class _Sub:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_parent_id = "PS1_PT_main"


class PS1_PT_units(_Sub, bpy.types.Panel):
    bl_label = "Level Units"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 1

    def draw(self, context):
        st = settings(context)
        col = self.layout.column(align=True)
        col.prop(st, "units", text="")
        col.prop(st, "tile")
        col.prop(st, "quantum")
        col.prop(st, "raw_per_unit")
        col.label(text="Existing geometry keeps its size.")
        raw = raw_tile_size(context)
        if raw == 2048.0:
            col.label(text="Raw OBJ · 2048 per tile · 1× native")
        else:
            row = col.row()
            row.alert = True
            row.label(text=f'Raw OBJ · {raw:.7g} per tile')
            col.label(text=f'For 2048 · Raw per Unit {2048 / tile_size(context):.7g}')
        col.label(text=f'Maker GLB · ×{4.0 / tile_size(context):.7g} to 4 units/tile')
        col = self.layout.column(align=True)
        split_row(col).prop(st, "unreal_target")
        if st.unreal_target == 'CUSTOM':
            col.prop(st, "unreal_custom_cm")
            from .play_test import load_model
            model = load_model()
            if model is not None:
                try:
                    height = model.idle_height_cm()
                except (IndexError, ValueError, TypeError, ArithmeticError):
                    height = None
                if height:
                    col.label(text=f'Idle · {height:.2f} cm · {height / game_tile_cm(context):.3f} tile')
                    col.label(text=f'S1 height match · {height * 2048 / 702:.3f} cm/tile')
                else:
                    col.label(text='No measurable idle clip')
            else:
                col.label(text='Load Spyro Model for idle size')
        if st.unreal_target == 'S1':
            col.label(text="48 cm radius · test jumps again", icon='INFO')
        col.label(text=f'FBX ×{port_scale(context):.7g} → {game_tile_cm(context):.3f} cm/tile')
        col.label(text="Match Game Tile · import at 1")
        if context.active_object and scale_note(context, context.active_object):
            col.label(text="Check active piece tile", icon='ERROR')
        col = self.layout.column(align=True)
        col.prop(st, "snap")


class PS1_PT_paths(_Sub, bpy.types.Panel):
    bl_label = "Selected Path Profile"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 5

    @classmethod
    def poll(cls, context):
        return get_path_modifier(context.active_object) is not None

    def draw(self, context):
        layout = self.layout
        _purpose(layout, "Walkways, raised ledges, troughs along a curve")
        ob = context.active_object
        mod = get_path_modifier(ob)
        if mod is not None:
            box = layout.box()
            box.label(text="Profile")
            grid = box.grid_flow(columns=3, align=True)
            current = path_profile_name(mod)
            for p in PATH_PROFILES:
                grid.operator("ps1.path_profile", text=p, depress=(current == p)).profile = p
            sub = box.column(align=True)
            for name in ("Width", "Height", "Lip Height", "Width Segments", "Segment Length", "Wall Courses",
                         "Tube Sides", "Custom Profile", "Ground", "Ground Offset", "Fill Caps", "UV Tile Size",
                         "Bank Into Bends", "Banking", "Max Bank", "Bank Ease"):
                ident = _iface_identifier(mod.node_group, name)
                if ident is not None:
                    core().gn_draw(sub, mod, ident, name)
            # a path wider than its curve allows runs over itself: said here, as no build can weld it
            from .path_group import path_overlap_note
            lines = path_overlap_note(ob, mod, short=True)
            if lines:
                col = box.column(align=True)
                col.alert = True
                col.label(text=lines[0], icon='ERROR')
                for line in lines[1:]:
                    col.label(text=line)
            box.label(text="Alt+S on points = width, Ctrl+T = bank", icon='INFO')
            layout.operator("ps1.live_bake_check", icon='CHECKMARK')
            if not ob.get('ps1_river_water'):
                layout.operator("ps1.fit_route_bends", icon='CURVE_BEZCURVE')
        layout.operator("ps1.bake_mesh", icon='MESH_DATA')
        layout.label(text="Converts selected objects and modifiers.")


class PS1_PT_curves(_Sub, bpy.types.Panel):
    bl_label = "Shapes & Deforms"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 6

    def draw(self, context):
        layout = self.layout
        _purpose(layout, "Bend and repeat along a guide")
        box = layout.box()
        box.label(text="Modular path", icon='MOD_ARRAY')
        box.operator("ps1.array_along_curve")
        box = layout.box()
        box.label(text="Arches", icon='MOD_SCREW')
        box.operator_menu_enum("ps1.arch_arcade_add", "preset", text="Arch Arcade (live)")
        box = layout.box()
        box.label(text="Bend along a guide", icon='MOD_CURVE')
        box.operator_menu_enum("ps1.live_bend_add", "direction", text="Live Bend")
        from . import live_bend
        live_bend.draw_status(box, context)
        box = layout.box()
        box.label(text="Deform", icon='MOD_SIMPLEDEFORM')
        box.operator_menu_enum("ps1.deform_add", "method", text="Add Simple Deform")
        box.operator("ps1.bend_cuts")
        box.operator("ps1.lattice_wrap", icon='MOD_LATTICE')


class PS1_PT_finish(_Sub, bpy.types.Panel):
    bl_label = "Finish"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 8

    def draw(self, context):
        layout = self.layout
        _purpose(layout, "Cap, snap, clean and convert meshes")
        layout.operator("ps1.cap_openings", icon='MESH_GRID')
        layout.operator("ps1.snap_lattice", icon='SNAP_GRID')
        layout.operator("ps1.cleanup", icon='BRUSH_DATA')
        row = layout.row()
        row.enabled = bool(context.selected_objects)
        row.operator("ps1.bake_mesh", icon='MESH_DATA')
        layout.label(text="Converts selected objects and modifiers.")


class PS1_PT_corpus(_Sub, bpy.types.Panel):
    bl_label = "Review & Export"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 10

    def draw(self, context):
        layout = self.layout
        ob = context.active_object
        if ob is not None and ob.get('ps1_baseline'):
            box = layout.box()
            box.label(text="Correction bundle (teach the generator)", icon='TEXT')
            box.prop(ob.ps1_piece, 'category')
            box.prop(ob.ps1_piece, 'note')
            box.operator('ps1.piece_review', icon='EXPORT')
        col = layout.column(align=True)
        col.operator("ps1.stair_collision", icon='MOD_PHYSICS')
        col.operator("ps1.ramp_check", icon='CHECKMARK')
        col.operator("ps1.visual_audit", icon='FACESEL')
        col.operator("ps1.check_export_selection", icon='CHECKMARK')
        col.operator("ps1.export_unreal_fbx", icon='EXPORT')
        col.operator("ps1.import_generator_obj", icon='IMPORT')
        col.operator("ps1.export_obj", icon='EXPORT')
