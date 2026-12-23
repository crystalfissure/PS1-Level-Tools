# SPDX-License-Identifier: GPL-3.0-or-later
"""Small, scene-local navigation helpers for the first building session."""
import json
from pathlib import Path

import bpy
from bpy.props import EnumProperty, StringProperty

from . import planner, live_node_assets


def selection_state(ob):
    if ob is None:
        return 'NONE', "Nothing selected"
    if live_node_assets.modifier(ob) is not None:
        return 'LIVE_ASSET', "Live Nodes asset"
    if live_node_assets.asset_id(ob) and ob.type == 'MESH':
        return 'GENERATED', "Live Nodes mesh (not live)"
    if ob.get('ps1_plan_area') or ob.get('ps1_plan_route') or (ob.type == 'CURVE' and
            (ob.get('ps1_curve_kind') or ob.get('ps1_region'))):
        return 'GUIDE', "Editable guide"
    if ob.get('ps1_op') or ob.get('ps1_plan_snapshot') or ob.get('ps1_cave'):
        return 'GENERATED', "Generated mesh"
    if ob.type == 'CURVE':
        return 'CURVE', "Curve (can become a guide)"
    return 'OBJECT', "Blender object"


def _json_list(ob, key):
    try:
        value = json.loads(ob.get(key, '[]'))
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def _is_plan_output(context, ob):
    return bool(ob is not None and (ob.get('ps1_plan_snapshot') or any(
        ob.name in collection.all_objects for collection in planner.scene_builds(context))))


def _scene_object_with_uid(context, uid):
    """The first object of the active scene carrying source id `uid`, or None. Start Here draws this on every
    redraw: when only one object in the file carries the id (the usual case), the source id index finds it."""
    from . import contract
    stamped = contract.stamped(uid)
    if not stamped:
        return None                         # none in the file, so none in the scene
    if len(stamped) == 1 and context.scene.objects.get(stamped[0].name) == stamped[0]:
        return stamped[0]
    return next((x for x in context.scene.objects if x.get('ps1_uid') == uid), None)


def source_guides(context, ob):
    """Resolve saved source identities only among objects in the active scene."""
    if ob is None:
        return []
    names, uids = _json_list(ob, 'ps1_sources'), _json_list(ob, 'ps1_source_uids')
    result = []
    for index, name in enumerate(names):
        uid = uids[index] if index < len(uids) else None
        source = _scene_object_with_uid(context, uid) if uid else context.scene.objects.get(name)
        if source is not None and source not in result:
            result.append(source)
    # Stored names are only a fallback for outputs made before source ids: with ids, an unrelated
    # object that later took a renamed source's old name must not be offered as the source.
    keys = ('ps1_companion_of',) if uids else ('ps1_source', 'ps1_cave_source', 'ps1_companion_of')
    for key in keys:
        source = context.scene.objects.get(ob.get(key, ''))
        if source is not None and source not in result:
            result.append(source)
    # Planner snapshots predate source IDs. A scene's own guide objects are the
    # editable input, never an identically named object in another scene.
    if _is_plan_output(context, ob):
        result = []
        for source in context.scene.objects:
            if (source.get('ps1_plan_area') or source.get('ps1_plan_route')) and source not in result:
                result.append(source)
    return result


def _layers(layer):
    yield layer
    for child in layer.children:
        yield from _layers(child)


def _reveal_object(context, ob):
    """Unhide in this view layer; do not change global collection/render flags."""
    def reveal(layer):
        contains = ob.name in layer.collection.all_objects
        if contains:
            layer.hide_viewport = False
            layer.exclude = False
            for child in layer.children:
                reveal(child)
    reveal(context.view_layer.layer_collection)
    if ob.name in context.view_layer.objects:
        ob.hide_set(False)
        return ob.visible_get(view_layer=context.view_layer)
    return False


def _why_unseen(context, ob):
    """Why `ob` is still out of sight after _reveal_object: a switch that applies to every view layer, which it leaves
    as it is."""
    if ob.hide_viewport:
        return (f"'{ob.name}' is turned off in all viewports: click it in the Outliner, then tick Object Properties > "
                "Visibility > Show In > Viewports")
    off = next((c for c in bpy.data.collections if c.hide_viewport and ob.name in c.all_objects), None)
    if off is not None:
        return (f"'{ob.name}' is in the collection '{off.name}', which is turned off in all viewports: turn it on in "
                "the Outliner (Filter > Restriction Toggles shows its screen icon)")
    return f"'{ob.name}' is not in this view layer"


def _object_mode(context):
    if context.object is not None and context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


class PS1_OT_beginner_edit_source(bpy.types.Operator):
    """Reveal and select the source guides. Move them in Object Mode, or press Tab to reshape them"""
    bl_idname = 'ps1.beginner_edit_source'
    bl_label = 'Select Source Guides'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None:
            cls.poll_message_set('Select a built piece to find the guides it was made from')
            return False
        if not _json_list(ob, 'ps1_sources'):
            cls.poll_message_set(f"'{ob.name}' records no guides it was built from: select a piece built from "
                                 "guides, such as a ground")
            return False
        return True

    def execute(self, context):
        from . import identity
        identity.fix_copies()
        ob = context.active_object
        sources = source_guides(context, ob)
        if not sources:
            self.report({'WARNING'}, f"The guides '{ob.name}' was built from are not in this scene (deleted, or in "
                                     "another scene). Change it with its settings and Rebuild from Recipe (Object "
                                     "Details & Recipes)")
            return {'CANCELLED'}
        _object_mode(context)
        for ob in context.selected_objects:
            ob.select_set(False)
        visible = []
        for ob in sources:
            if _reveal_object(context, ob):
                ob.select_set(True)
                visible.append(ob)
        if not visible:
            self.report({'WARNING'}, _why_unseen(context, sources[0]))
            return {'CANCELLED'}
        context.view_layer.objects.active = visible[0]
        self.report({'INFO'}, 'Guides selected. Move with G; press Tab to reshape curve points. Build again when ready')
        return {'FINISHED'}


def frame_selected(context):
    """Fit the selected objects into a 3D Viewport (View > Frame Selected), as Ground Outline does for the first
    outline in an empty scene. False when there is no usable viewport (a background test, a Text Editor context).
    The Start Here button that ran this is retired: Blender's View > Frame Selected (numpad .) is the same."""
    if not context.selected_objects:
        return False
    windows = [context.window] if context.window is not None else []
    windows += [w for w in context.window_manager.windows if w not in windows]
    for window in windows:
        if window.scene != context.scene:
            continue
        for area in window.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if region is None:
                continue
            with context.temp_override(window=window, area=area, region=region):
                if bpy.ops.view3d.view_selected.poll():
                    return bpy.ops.view3d.view_selected(use_all_regions=False) == {'FINISHED'}
    return False


class PS1_OT_beginner_show_build(bpy.types.Operator):
    """Switch which planner build is visible in this view layer. Keeps all meshes and render settings"""
    bl_idname = 'ps1.beginner_show_build'
    bl_label = 'View Plan Version'
    bl_options = {'REGISTER', 'UNDO'}
    which: EnumProperty(name='Build', items=[('LATEST', 'Latest', 'View the latest plan build'),
                               ('PREVIOUS', 'Previous', 'View the build before the latest')], default='LATEST')

    def execute(self, context):
        builds = planner.scene_builds(context)
        index = -1 if self.which == 'LATEST' else -2
        if len(builds) < abs(index):
            self.report({'INFO'}, 'No earlier build in this scene' if index == -2 else 'Build a plan first')
            return {'CANCELLED'}
        target = builds[index]
        layers = list(_layers(context.view_layer.layer_collection))
        target_layers = [layer for layer in layers if layer.collection == target]
        if not target_layers:
            self.report({'WARNING'}, 'That build\'s collection is excluded from this view layer. Tick it in the Outliner, then '
                                    'try again')
            return {'CANCELLED'}
        _object_mode(context)
        for layer in layers:
            if layer.collection in builds:
                layer.hide_viewport = layer.collection != target
        for ob in context.selected_objects:
            ob.select_set(False)
        meshes = [ob for ob in target.all_objects if ob.type == 'MESH']
        # not an earlier version a rebuild replaced (Rebuild from Recipe on the build's Ground, Keep Earlier
        # Builds on), nor its water: it was shown on top of the version that replaced it
        replaced = {ob.get('ps1_previous_piece') for ob in meshes if ob.get('ps1_previous_piece')}

        def superseded(ob):
            owner = ob.get('ps1_water_owner')
            return bool(replaced & {ob.get('ps1_piece_id'), getattr(owner, 'get', lambda _k: None)('ps1_piece_id')}
                        - {None, ''})
        visible_meshes = [ob for ob in meshes if not superseded(ob)]
        for ob in meshes:
            if ob not in visible_meshes and ob.name in context.view_layer.objects:
                ob.hide_set(True)
        for ob in visible_meshes:
            if _reveal_object(context, ob):
                ob.select_set(True)
        selected = [ob for ob in visible_meshes if ob.name in context.view_layer.objects and ob.select_get()]
        if selected:
            context.view_layer.objects.active = max(selected, key=lambda ob: len(ob.data.polygons))
        self.report({'INFO'}, f"Viewing {target.name}. Render visibility is unchanged")
        return {'FINISHED'}


def tutorial_path():
    return Path(__file__).resolve().parent / 'docs' / 'Intelligent UI' / 'index.html'


class PS1_OT_beginner_open_tutorial(bpy.types.Operator):
    """Open the offline Workshop at the lesson for what you are doing now: the button names it. It follows the mode, selection type and selected piece; works without internet access"""
    bl_idname = 'ps1.beginner_open_tutorial'
    bl_label = 'Open Tutorial'
    lesson: StringProperty(default='', options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        from .ux_workshop_links import lesson_for_context, open_lesson
        return open_lesson(self, self.lesson or lesson_for_context(context)[0])


class PS1_PT_start_here(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'PS1 Tools'
    bl_parent_id = 'PS1_PT_main'
    bl_label = 'Start Here'
    bl_order = 0

    def draw(self, context):
        lay = self.layout
        from .ux_workshop_links import lesson_for_context
        lesson, label = lesson_for_context(context)
        # One tutorial button that follows what you are doing, and the operator reference.
        # Long names get a full row: a half row cuts them off at the sidebar's usual width.
        col = lay.column(align=True)
        col.operator('ps1.beginner_open_tutorial', text='Tutorial: ' + label, icon='HELP').lesson = lesson
        row = col.row(align=True)
        row.operator('ps1.open_tool_page', text='Which Tool?', icon='QUESTION').page = ''
        # type what you want to do and pick the tool
        row.operator('ps1.find_tool', text='Find a Tool...', icon='VIEWZOOM')
        col = lay.column(align=True)
        col.operator('ps1.find_pieces', text='Find & Create Pieces', icon='ASSET_MANAGER')
        col.operator('ps1.draw_on_level', icon='GREASEPENCIL')
        col = lay.column(align=True)
        col.operator('ps1.setup_viewport', icon='SHADING_SOLID')
        # Blender's own Adjust Last Operation (F9): greyed out when the last action has nothing to adjust
        col.operator('screen.redo_last', text='Adjust Last (F9)', icon='PREFERENCES')
        if context.mode == 'EDIT_MESH':
            from .viewport_preset import draw_weld_toggle
            draw_weld_toggle(lay, context)
        ob = context.active_object
        state, label = selection_state(ob)
        # Keep the selected live controls close to the tutorial button. The same Add
        # tools remain in their panels and return here for other selections.
        # a selected curve can be made into a cave, path, ledge, wall, cliff, mountain, ridge... here, or a made
        # one (a live cave or stairs too) converted: Make from Curve lived only in the closed Curve Tools panel. The
        # selected curve itself, not the source a built piece records (read with care below: a file can hold unreadable
        # source data)
        cu = ob if ob is not None and ob.type == 'CURVE' else None
        if cu is not None:
            made = bool(cu.get('ps1_curve_kind'))
            row = lay.row(align=True)
            row.scale_y = 1.2
            row.menu('PS1_MT_make_from_curve', icon='CURVE_DATA',
                     text=f'Convert {cu.name} to...' if made else f'Make {cu.name} into...')
        if state != 'LIVE_ASSET':
            lay.label(text='Start with an outline, curve or floor.')
            # in sections, as Edit Mode Workshop's builders: each a heading and its buttons
            col=lay.column(align=True)
            col.label(text='Ground & floors',icon='MESH_GRID')
            col.operator('ps1.create_ground',text='Ground Outline',icon='CURVE_DATA')
            col.operator_menu_enum('ps1.plan_start','template',text='Start Level Plan',icon='OUTLINER_OB_CURVE')
            col.operator_menu_enum('ps1.path_add','kind',text='Path',icon='CURVE_PATH')
            col.separator()
            col.label(text='Walls, cliffs & mountains',icon='RNDCURVE')
            col.operator_menu_enum('ps1.spline_shape_add','kind',text='Wall, Cliff or Mountain',icon='CURVE_BEZCURVE')
            col.operator('ps1.mountain_range_add',text='Add Mountain Range',icon='WORLD')
            col.operator('ps1.mountains_around',text='Mountains around Selection',icon='WORLD')
            col.separator()
            col.label(text='Caves & tunnels',icon='MOD_SCREW')
            row=col.row(align=True)
            row.operator_menu_enum('ps1.live_cave_add','shape',text='Cave',icon='CURVE_BEZCURVE')
            row.operator_menu_enum('ps1.simple_cave_add','path',text='Simple Cave',icon='CURVE_BEZCURVE')
            col.operator('ps1.castle_corridor_add',text='Castle Corridor',icon='CURVE_PATH')
            col.operator('ps1.live_tunnel_between_floors',icon='CURVE_BEZCURVE')
            col.separator()
            col.label(text='Rooms & bridges',icon='HOME')
            row=col.row(align=True)
            row.operator_menu_enum('ps1.live_room_add','preset',text='Room',icon='HOME')
            row.operator_menu_enum('ps1.live_bridge_add','preset',text='Bridge',icon='CURVE_BEZCURVE')
            col.operator_menu_enum('ps1.upper_room', 'form', text='Upper Levels', icon='HOME')
            col.separator()
            col.label(text='Stairs, fences & towers',icon='PACKAGE')
            row=col.row(align=True)
            row.operator('ps1.live_stairs_add',text='Stair Flight',icon='CURVE_PATH')
            row.operator_menu_enum('ps1.live_fence_add','style',text='Fence',icon='CURVE_BEZCURVE')
            col.operator_menu_enum('ps1.live_prop_add','kind',text='Tower / Pedestal',icon='MESH_CYLINDER')
        box = lay.box()
        box.label(text=label, icon='INFO')
        if ob is None:
            box.label(text='Select a piece to see its controls.')
        else:
            box.label(text=ob.name)
            if state == 'LIVE_ASSET':
                live_node_assets.draw_controls(box, ob, context)
            elif state == 'GENERATED' and live_node_assets.asset_id(ob):
                # a live piece whose modifier was applied (Ctrl+A) or removed: the mesh is all there is now
                name = live_node_assets.asset_id(ob).replace('_', ' ').title()
                name = name if name.startswith('Live ') else 'live ' + name.lower()
                planner._wrapped_labels(box, 'Its live modifier was applied or removed, so it is a plain mesh now: '
                                        'edit it by hand. Ctrl+Z brings the modifier back if you have just applied '
                                        'it. For live changes, use the live piece you copied it from, if you kept '
                                        f'one, or add a new {name}.')
            elif state == 'GENERATED':
                if ob.get('ps1_op')=='ps1.live_bridge_bake':
                    box.operator('ps1.live_bridge_return',icon='CURVE_BEZCURVE')
                if ob.get('ps1_op')=='ps1.spline_shape_bake':
                    box.operator('ps1.spline_return',icon='CURVE_BEZCURVE')
                from . import contract
                sources = source_guides(context, ob)
                source_problem = None
                source_data_invalid = False
                if not _is_plan_output(context, ob):
                    try:
                        source_problem = contract.source_problem(context, ob, write=False)
                    except (TypeError, ValueError, KeyError):
                        source_data_invalid = True
                if sources:
                    box.operator('ps1.beginner_edit_source', icon='CURVE_DATA')
                if source_data_invalid:
                    box.label(text='Recorded source data is unreadable; rebuild is blocked.', icon='ERROR')
                    planner._wrapped_labels(box, 'Reopen a clean copy or rebuild from the original guide.')
                elif source_problem:
                    box.label(text='Recorded source unavailable; rebuild is blocked.', icon='ERROR')
                    planner._wrapped_labels(box, source_problem)
                elif sources:
                    box.label(text='Guides control the next build.')
                else:
                    box.label(text='Use its recorded settings to rebuild.')
                # what a rebuild does with this one: a ground's and a cave bake's follow Keep Earlier Builds (other
                # rebuilds always keep the earlier one, hidden)
                if ob.get('ps1_op') == 'ps1.build_ground' or (ob.get('ps1_op') == 'ps1.bake_mesh' and any(
                        o.get('ps1_live_asset') in ('live_cave', 'live_tunnel') for o in sources)):
                    box.prop(context.scene.ps1_settings, 'keep_earlier_builds')
            elif state in ('GUIDE', 'CURVE'):
                if ob.type=='CURVE' and ob.ps1_live_bridge.enabled:
                    box.label(text='Live bridge: Live Bridge panel')
                    box.label(text='Tab, then G: curve it. E: extend.')
                elif ob.type=='CURVE' and ob.ps1_spline_shape.enabled:
                    box.label(text='Live shape: Edit Mode Workshop')
                    box.label(text='G: reshape. Alt+S: point height.')
                elif ob.get('ps1_footprint_key'):
                    box.label(text='Closed ground outline: ready to fill')
                    from .ground_ops import draw_build_ground
                    draw_build_ground(box,context)
                    box.label(text='Tab: reshape points. G: move outline.')
                else:
                    box.label(text='G: move. Tab: edit curve points.')
                    box.label(text='Build after changing a guide.')
        builds = planner.scene_builds(context)
        if builds:
            row = lay.row(align=True)
            row.operator('ps1.beginner_show_build', text='View Latest').which = 'LATEST'
            previous = row.row(align=True)
            previous.enabled = len(builds) > 1
            previous.operator('ps1.beginner_show_build', text='View Previous').which = 'PREVIOUS'
            lay.label(text='Plan versions: viewport display only.')


classes = (PS1_OT_beginner_edit_source, PS1_OT_beginner_show_build,
           PS1_OT_beginner_open_tutorial, PS1_PT_start_here)


register, unregister = bpy.utils.register_classes_factory(classes)
