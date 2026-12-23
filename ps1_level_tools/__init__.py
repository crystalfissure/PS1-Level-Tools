# SPDX-License-Identifier: GPL-3.0-or-later
"""
PS1 Level Tools 3.0.0
=====================

Builds low-poly levels the way Spyro 1-3 are built: one welded, tile-snapped quad surface with per-corner Tint
lighting and no lamps. Sidebar (N) > "PS1 Tools" in the 3D Viewport.

  Start Here          begin a level or a piece; Find & Create (library pieces and floor outlines); the selected
                      piece's controls.
  Edit Mode Workshop  builders that add faces to the mesh being edited, sharing its vertices; Smart Build
                      (Shift+Q); Check Level Mesh (the level rules: no hidden faces, T-junctions or flipped
                      neighbours).
  Live pieces         geometry-node pieces on guide curves or started from edges: bridges, stairs, walls,
                      battlements, fences, caves, tunnels, mountains, paths. Bake and Join welds one into the
                      level; Check Before Baking says what that would add.
  Finish              Cap, snap and clean meshes, Play Test Spyro, Spyro Reach. Exchange geometry with
                      Raw OBJ or use Blender's FBX exporter for Unreal. See Review & Export in the Tool Guide.

The history is CHANGELOG.md; the tool reference is the Tool Guide (docs/tools) and the lessons are the Workshop
(docs/Intelligent UI). Non-destructive throughout: every bake makes a new object and hides the source.
"""

bl_info = {
    "name": "PS1 Level Tools",
    "author": "PS1 Level Tools contributors",
    "version": (3, 0, 0),
    "blender": (5, 2, 0),
    "location": "View3D > Sidebar (N) > PS1 Tools",
    "description": "Level planner, curve-first caves and paths, footprint gallery, towers and kits, "
                   "Build Ground, Tint shading and raw-unit OBJ exchange for PS1-style levels",
    "category": "Mesh",
}

# The add-on's version, for records it writes (plan builds, correction bundles), taken from bl_info while the
# module loads. Code must not read bl_info later: Blender deletes it from an add-on installed as an extension
# (Get Extensions > Install from Disk) and only restores it when the Preferences add-on list is drawn, so
# earlier builds could fail building a Level Plan or exporting a correction bundle.
VERSION = tuple(bl_info["version"])

import bpy
from bpy.props import PointerProperty

from . import contract  # noqa: F401  (loaded first, as before the split)
from . import generator_schema  # noqa: F401  (external generators read ps1_level_tools.generator_schema)

# The helpers, operators and panels live in themed modules. Every name they define stays a name of the package,
# so core().tile_size, `from . import gn_set`, the tests and the tools work as before.
from .core_settings import (ADDON_ID as ADDON_ID, UNIT_PRESETS as UNIT_PRESETS, _atlas_update as _atlas_update,
    _units_update as _units_update, _custom_update as _custom_update, PS1_AtlasRoleTile as PS1_AtlasRoleTile,
    PS1_Settings as PS1_Settings, PS1_Preferences as PS1_Preferences, settings as settings,
    preferences as preferences, advanced_shown as advanced_shown, object_panels_shown as object_panels_shown,
    edit_tools_by_select_mode as edit_tools_by_select_mode, _clean as _clean, PS1_TILE_UNIT as PS1_TILE_UNIT,
    LEGACY_COLOUR_ATTRS as LEGACY_COLOUR_ATTRS, resolve_tile_size as resolve_tile_size,
    resolve_colour_attr_name as resolve_colour_attr_name, tile_size as tile_size, quantum as quantum,
    raw_scale as raw_scale, raw_tile_size as raw_tile_size, PORT_SCALE as PORT_SCALE, PORT_TILE_CM as PORT_TILE_CM,
    port_scale as port_scale, scale_note as scale_note, game_tile_cm as game_tile_cm)
from .quad_caps import (boundary_loops as boundary_loops, _loop_normal as _loop_normal,
    loops_for_capping as loops_for_capping, cap_boundary_loops as cap_boundary_loops, _drop_if_down as _drop_if_down,
    _orient_cap as _orient_cap)
from .core_mesh import (_link as _link, _activate as _activate, _to_object_mode as _to_object_mode,
    _shade_flat as _shade_flat, _tri_count as _tri_count, _cursor_matrix as _cursor_matrix,
    _mesh_coords as _mesh_coords, snap_mesh_to_lattice as snap_mesh_to_lattice, PREVIEW_MATERIAL as PREVIEW_MATERIAL,
    PREVIEW_VERSION as PREVIEW_VERSION, ensure_preview_material as ensure_preview_material,
    write_vertex_colours as write_vertex_colours, _write_corner_colours as _write_corner_colours,
    _activate_colour as _activate_colour, _write_colours as _write_colours, _stored_colours as _stored_colours,
    _store_light as _store_light, lattice_for_all as lattice_for_all,
    read_vertex_colours as read_vertex_colours, _copy_placement as _copy_placement, _scale_problem as _scale_problem,
    select_uv_maps as select_uv_maps, mesh_from_evaluated as mesh_from_evaluated,
    bake_object_to_mesh as bake_object_to_mesh, _mesh_from as _mesh_from, total_guess as total_guess)
from .piece_sources import (_source_name as _source_name, _all_sources as _all_sources, _source_for as _source_for,
    PS1_OT_cave_edit_spine as PS1_OT_cave_edit_spine)
from .core_nodes import (_set_menu_or_prop as _set_menu_or_prop, _named_socket as _named_socket,
    _socket_by_identifier as _socket_by_identifier, _capture as _capture, captures_wired as captures_wired,
    _english_items as _english_items, _NB as _NB, _iface_panel as _iface_panel, _iface_table as _iface_table, _iface_input as _iface_input,
    _iface_identifier as _iface_identifier, gn_inputs as gn_inputs, _gn_item as _gn_item, gn_set as gn_set,
    gn_get as gn_get, gn_shown as gn_shown, ps1_modifier_ui as ps1_modifier_ui, gn_draw as gn_draw)
from .path_group import (PATH_GROUP as PATH_GROUP, PATH_GROUP_VERSION as PATH_GROUP_VERSION, PATH_ROLES as PATH_ROLES,
    build_path_group as build_path_group, _build_path as _build_path, SHARP_TURN_COS as SHARP_TURN_COS, CORNER_ROW_SHARE as CORNER_ROW_SHARE,
    TIGHT_BEND as TIGHT_BEND, CORNER_GAP as CORNER_GAP, CORNER_RING as CORNER_RING, MITRE_LIMIT as MITRE_LIMIT,
    MITRE_MARGIN as MITRE_MARGIN, _dot as _dot, _scaled as _scaled, _turn_fields as _turn_fields, _attr as _attr,
    _store as _store, _forget as _forget, _offset_point as _offset_point, _level as _level, _cross_z as _cross_z,
    _straighten_tight_bends as _straighten_tight_bends, _mitre_sharp_corners as _mitre_sharp_corners, LEDGE_PLACE as
    LEDGE_PLACE, _ledge_end_walls as _ledge_end_walls, ensure_path_group
    as ensure_path_group, path_menu_expanded as path_menu_expanded, path_profile_name as path_profile_name,
    get_path_modifier as get_path_modifier, add_path_modifier as add_path_modifier, keep_path_look as keep_path_look,
    add_path as add_path, _OVERLAP_CACHE as _OVERLAP_CACHE, GENTLE_CORNER as GENTLE_CORNER, _custom_points as
    _custom_points, _profile_rise as _profile_rise, _sharp_handles as _sharp_handles, _turn as _turn, _straighten as
    _straighten, _bends_only as _bends_only, _mitred_sides as _mitred_sides, _crossing as _crossing, path_overlap as
    path_overlap, path_overlap_note as path_overlap_note, PATH_PROFILES as PATH_PROFILES, BANK_SIDE as BANK_SIDE,
    _track_and_banking as _track_and_banking, _track_profile as _track_profile, LEAN as LEAN, FRAME as FRAME,
    BANK_REACH as BANK_REACH, _bank_into_bends as _bank_into_bends, GUIDE_CORNER as GUIDE_CORNER, MITRE_REACH as
    MITRE_REACH, _guide_corner as _guide_corner, _rings_on_sharp_corners as _rings_on_sharp_corners, set_path_input as
    set_path_input, set_path_roles as set_path_roles, PS1_OT_path_profile as PS1_OT_path_profile, _profile_reach as
    _profile_reach, _evaluated_splines as _evaluated_splines, _is_corner as _is_corner, _overlaps as _overlaps,
    ROW_NUDGE as ROW_NUDGE, COURSE_SLACK as COURSE_SLACK)
from .mesh_ops import (PS1_OT_bake_mesh as PS1_OT_bake_mesh, PS1_OT_array_along_curve as PS1_OT_array_along_curve,
    _bend_cuts as _bend_cuts, _AXES as _AXES, PS1_OT_bend_cuts as PS1_OT_bend_cuts,
    PS1_OT_deform_add as PS1_OT_deform_add, PS1_OT_lattice_wrap as PS1_OT_lattice_wrap, _names as _names,
    _bend_guides_as_pieces as _bend_guides_as_pieces, _hide_bend_guides as _hide_bend_guides,
    _ARRAY_FIT_SCALE as _ARRAY_FIT_SCALE, _array_scale_group as _array_scale_group,
    _array_scale_modifiers as _array_scale_modifiers,
    _curve_pair as _curve_pair, _number as _number, _overhang_note as _overhang_note)
from .finish_ops import (PS1_OT_cap_openings as PS1_OT_cap_openings, PS1_OT_snap_lattice as PS1_OT_snap_lattice,
    _hemisphere_dirs as _hemisphere_dirs, scene_occluders as scene_occluders,
    SPYRO_LIGHT_PRESETS as SPYRO_LIGHT_PRESETS, corner_normals as corner_normals, _ShadeProps as _ShadeProps,
    PS1_OT_vertex_shade as PS1_OT_vertex_shade, _recalc_outside as _recalc_outside, PS1_OT_cleanup as PS1_OT_cleanup,
    CapCheck as CapCheck, _Cap as _Cap, _fill_loop as _fill_loop, _keys_of as _keys_of,
    _skipped_words as _skipped_words, _grid_remake as _grid_remake, _light_function as _light_function,
    linked_from_another_file as linked_from_another_file, _rim_face as _rim_face, _paint_caps as _paint_caps)
from .obj_io import (PS1_OT_export_obj as PS1_OT_export_obj,
                     PS1_OT_import_generator_obj as PS1_OT_import_generator_obj,
                     PS1_OT_export_unreal_fbx as PS1_OT_export_unreal_fbx)
from .curve_sampling import (sample_curve_splines as sample_curve_splines, stations_along as stations_along,
    _new_generated_object as _new_generated_object, _finish_generated as _finish_generated,
    _nurbs_points as _nurbs_points, _nurbs_knots as _nurbs_knots, _nurbs_basis as _nurbs_basis)
from .ui_panels import (PS1_PT_main as PS1_PT_main, PS1_PT_atlas as PS1_PT_atlas,
    PS1_PT_object_details as PS1_PT_object_details,
    split_row as split_row, _purpose as _purpose, _Sub as _Sub, PS1_PT_units as PS1_PT_units, PS1_PT_paths as PS1_PT_paths,
    PS1_PT_curves as PS1_PT_curves, PS1_PT_finish as PS1_PT_finish, PS1_PT_corpus as PS1_PT_corpus,
    _curve_tris as _curve_tris)


classes = (
    PS1_AtlasRoleTile, PS1_Settings, PS1_Preferences,
    PS1_OT_cave_edit_spine,
    PS1_OT_path_profile, PS1_OT_bake_mesh,
    PS1_OT_array_along_curve,
    PS1_OT_bend_cuts, PS1_OT_deform_add, PS1_OT_lattice_wrap,
    PS1_OT_cap_openings, PS1_OT_snap_lattice, PS1_OT_vertex_shade, PS1_OT_cleanup,
    PS1_OT_export_obj, PS1_OT_import_generator_obj, PS1_OT_export_unreal_fbx,
    PS1_PT_main, PS1_PT_atlas, PS1_PT_object_details, PS1_PT_units, PS1_PT_paths, PS1_PT_curves,
    PS1_PT_finish, PS1_PT_corpus,
)


# The modules with their own register(), in the order they register; unregister runs in reverse. `ux` comes
# last (it wraps what the others registered) and its prepare() first, before any class.
MODULES = ('scene_index', 'live_curves', 'spline_shapes', 'mountain_range', 'live_bridge', 'live_props',
           'live_revolve', 'live_stairs', 'live_battlement', 'live_cave', 'live_drop_cave', 'live_room',
           'live_bend', 'live_handles', 'live_fence', 'live_templates', 'live_from_edges', 'live_bake_check', 'route_fit',
           'piece_fit', 'draw_on_level', 'guide_clearance', 'ground_clearance', 'export_check', 'stair_collision', 'level_review',
           'edit_place', 'edit_seat', 'kits', 'kitpieces', 'planner', 'builder', 'ground_ops', 'ground_join', 'spiral_walkway', 'grove', 'modifiers',
           'getting_started', 'mesh_workshop', 'edit_edges', 'edit_faces', 'edit_steps', 'edit_repair', 'edit_grow',
           'edit_points', 'edit_fill', 'edit_cave', 'edit_routes', 'edit_refine', 'reference', 'survey', 'spyro_reach',
           'play_test', 'spyro_material', 'tint_kind', 'viewport_preset', 'ux_workshop_links', 'edit_looptools_ps1',
           'edit_stitch', 'edit_smart', 'finder', 'authoring', 'live_refresh', 'tool_search', 'section_loft', 'wall_bays', 'upper_levels')


def _modules():
    from importlib import import_module
    return [import_module(f'.{name}', __package__) for name in MODULES]


def register():
    from . import ux
    ux.prepare()        # before any class is registered: Adjust Settings and panel help buttons
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.ps1_settings = PointerProperty(type=PS1_Settings)
    for module in _modules():
        module.register()
    ux.register()


def unregister():
    from . import atlas_tiles, guard_region, ux
    from .guards import safe_del_rna_prop
    ux.unregister()
    for module in reversed(_modules()):
        module.unregister()
    atlas_tiles.unregister()            # its timers (a slider drag's pending sync)
    guard_region.clear()                # the copy of a level the builder guard keeps between F9 builds
    safe_del_rna_prop(bpy.types.Scene, 'ps1_settings')
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
