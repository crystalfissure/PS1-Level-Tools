# SPDX-License-Identifier: GPL-3.0-or-later
"""Find a Tool: type what you want to do and pick the PS1 tool.

Blender's own F3 search finds menu items only, and most PS1 tools are sidebar buttons, so a tool like Selected Edges to
Spline could only be found by reading the whole panel. This lists every PS1 tool that can run here (its poll passes in
the current mode and selection) by its button name, the sidebar group and section it sits in, and a few plain words
people search for ("curve", "trace", "cliff"). A tool with a list on its button (Stairs' Style, Selected Edges to
Spline's shape, a Room preset...) is listed once per choice. Picking one runs it as its own button would, so F9 and
Undo apply to that tool, as Smart Build's choices do.
"""
import json
import zlib

import bpy
from bpy.props import EnumProperty

# tools that are not things to build or check (drawn by other tools, or switches with nothing to run)
SKIP = {'ps1.find_tool', 'ps1.drag_handle', 'ps1.smart_pie', 'ps1.open_tool_page', 'ps1.open_workshop_lesson',
        'ps1.beginner_open_tutorial', 'ps1.search_tutorials', 'ps1.live_cave_arrows', 'ps1.add_roof', 'ps1.grow_hill',
        'ps1.finder_reference_previews', 'ps1.finder_pack_atlas', 'ps1.load_spyro_model'}

# buttons with a list outside the builder groups: listed once per choice
EXPAND = {'ps1.upper_room': 'form', 'ps1.wall_balcony': 'profile',
          'ps1.spline_shape_add': 'kind', 'ps1.live_cave_add': 'shape', 'ps1.simple_cave_add': 'path',
          'ps1.path_add': 'kind',
          'ps1.live_room_add': 'preset', 'ps1.live_bridge_add': 'preset', 'ps1.curve_make': 'kind',
          'ps1.edges_to_spline': 'kind', 'ps1.stairs_from_edges': 'style', 'ps1.roof_hill': 'shape',
          'ps1.selected_surface': 'role', 'ps1.workshop_select': 'kind'}

# words people type for a tool that its name does not hold
KEYWORDS = {'ps1.finder_pack_add': 'download, zip, ready made pieces, towers, buildings, level pieces, library',
            'ps1.finder_pack_folder': 'download, zip, library',
            'ps1.edges_to_spline': 'trace edges into a live curve, spline from edges',
            'ps1.curve_make': 'turn a curve into a piece, convert curve',
            'ps1.spline_shape_add': 'live curve guide',
            'ps1.path_add': 'walkway, route, road, ledge, river, stream, canal, racetrack',
            'ps1.vertex_shade': 'ambient occlusion, bake light, vertex lighting, dark corners, shadows, ao',
            'ps1.shade_selected': 'ambient occlusion, bake light, vertex lighting, dark corners, shadows, ao',
            'ps1.mountain_face': 'rock tiers, terraced cliff',
            'ps1.join_guides': 'link, merge, connect two mountain walls round a corner',
            'ps1.mountains_around': 'ring of mountains, enclose, backdrop',
            'ps1.mountain_range_add': 'ring of mountains',
            'ps1.wall_from_edges': 'cliff, drop, raise a wall',
            'ps1.wall_balcony': 'balcony banded wall cliff shelf rock projecting ledge stacked rows top row',
            'ps1.play_test': 'wall clearance camera zoom frame player v home perspective clipping',
            'ps1.live_bridge_from_edges': 'tilted bank, uneven ground, sloping bank, cross slope, bridge transition',
            'ps1.upper_room': 'turn space, wide turn, ramp entrance, upper levels from floor stepped room L shaped floor long wing gallery tower interior slope deck landing raised terrace platform bent grid floor spacing keep existing walls ramp and deck only wall gap slab',
            'ps1.wall_bays': 'plain header, simple peak, short side, wall bays, recessed panels, pillars, posts, doorway, windows, arcade, colonnade, '
                             'wall preview, individual bays, gatehouse, cloister, '
                             'pointed arch, round arch, buttress, plinth, capital, broken panels, ruined wall, '
                             'panel columns, compact wall, keep wall source, new wall variation, fewer triangles',
            'ps1.extrude_edges_tiles': 'extend the floor, ledge, strip',
            'ps1.section_loft': 'live ledge, shelf, trim, lip, cliff foot, cross sections',
            'ps1.edit_wall_border': 'move wall corners, reshape deck, wall source, wall layout',
            'ps1.fit_route_bends': 'tight bend, hairpin, ease guide, route width, curved stair, cliff walk',
            'ps1.fit_piece_clearance': 'crystal cluster, spacing, overlap, floating island, pinch, clearance, T-junction',
            'ps1.add_area_from_edge': 'extend the floor, new area, terrace',
            'ps1.stairs_from_edges': 'steps, fit sloping ground, downhill stairs, cross slope, cliff landing',
            'ps1.live_from_edges': 'stepping stones, ledge gap, start reach, end reach, stone coverage',
            'ps1.ramp_between_edges': 'slope, connect two floors',
            'ps1.bridge_between_edges': 'connect two floors, span a gap',
            'ps1.prepare_room_floor': 'fit rectangle, notched patch, skin margin, level interior, room landing, sloping patch, prepare room floor',
            'ps1.stitch_edges': 'weld, join two edges, shared landing, matching borders, coincident edges, seam weld',
            'ps1.live_bake_check': 'large level, join timing, target faces, check before baking',
            'ps1.live_bake_join': 'weld, merge into the floor, large level, join time',
            'ps1.live_cave_from_opening': 'rock shoulders, natural cave entrance, cliff opening, crag hollow',
            'ps1.live_room_add': 'room doors, local lintels',
            'ps1.cave_entrance': 'mark doorway, room entrance, cave mouth, door edges',
            'ps1.stair_collision': 'stair ramp, collision, walk surface, step limit, slope, player',
            'ps1.check_route_clearance': 'route clearance, centre line, center line, triangle path, low gate, nearby objects, route width, low ceiling',
            'ps1.ramp_check': 'ramp connections, floor gap, headroom, step limit, player radius',
            'ps1.visual_audit': 'face proportions, visual audit, thin faces, small cuts, UV density, texture stretch, UE UV precision, shifted UVs',
            'ps1.arch_arcade_add': 'simple viaduct, flared piers, sparse bridge, compact deck, rows per arch',
            'ps1.check_export_selection': 'whole level, export selection, preflight, missing water, UV channels, Tint, triangles, full precision UVs, texture drift',
            'ps1.fit_join_clearance': 'narrow wall, one tile lane, cliff walk, underside, depth, stepping stones, overlap, fence offset, diagonal wall, parapet',
            'ps1.fit_ground_outlines': 'rings, tight outlines, T-junction, bank, water rim, point spacing',
            'ps1.cut_opening': 'doorway, hole, passage, arch',
            'ps1.raise_terrace': 'lift, lower, pool, terrace',
            'ps1.check_level_mesh': 'T-junctions, problems, errors, validate',
            'ps1.quad_fill': 'fill a hole, cap',
            'ps1.find_pieces': 'library, props, setpieces, search pieces',
            'ps1.draw_on_level': 'draw a path, click points',
            'ps1.smart_build': 'what fits the selection',
            'ps1.step_from_outline': 'step down, step up, sunken area, way through, ramp or stairs into a step',
            'ps1.join_into_ground': 'weld a piece into the ground, seat, stand on the floor',
            'ps1.spiral_walkway': 'spiral, helix, ledge round a tower',
            'ps1.ruined_pillar_add': 'ruins, broken column, fallen drums',
            'ps1.measure_selection': 'size in tiles, heights, edge lengths, ripped level, reference',
            'ps1.path_from_strip': 'rebuild a walkway, ledge or river from a ripped level, reference',
            'ps1.revolve_from_selection': 'rebuild a tower, tree or hut from a ripped level, rings, reference',
            'ps1.compare_with_reference': 'how near is the rebuild, what is missing, select unmatched',
            'ps1.survey_level': 'rebuild a whole ripped level, split into parts, coverage, what is missing, reference',
            'ps1.survey_select': 'select a survey part, select unmatched faces, reference',
            'ps1.export_unreal_fbx': 'fbx, unreal, export level, linear, srgb, vertex colors'}

ROOM_HINTS = {
    'COURTYARD': 'open centre, walkway width, covered walk',
    'SPLIT_ROUTE': 'loop, rejoin, island shift, walkway width',
    'WINDING_CHAMBERS': 'bend, zigzag, chamber offset, mirror plan',
    'HIDDEN_GROTTO': 'secret side room, mirror plan',
    'SUNKEN_HALL': 'basin depth, sloping floor, raised rim',
    'ROOM_NETWORK': 'wings, wing depth, passage width',
    'LINKED_HALLS': 'flared passage, passage width',
    'CAVE_CHAMBER': 'vault floor', 'GABLED_LODGE': 'house',
    'EAVES_HOUSE': 'roof overhang', 'PORCH_HOUSE': 'recessed doorway',
}

# where the main Object Mode tools are (the sidebar's Start Here, and the panels that step aside in Edit Mode)
OBJECT_WHERE = {'ps1.spline_shape_add': 'Start Here', 'ps1.live_cave_add': 'Start Here', 'ps1.simple_cave_add': 'Start Here',
                'ps1.castle_corridor_add': 'Start Here', 'ps1.live_room_add': 'Start Here', 'ps1.upper_room': 'Start Here',
                'ps1.live_bridge_add': 'Start Here', 'ps1.live_tunnel_between_floors': 'Start Here',
                'ps1.mountain_range_add': 'Start Here', 'ps1.mountains_around': 'Start Here',
                'ps1.path_add': 'Start Here', 'ps1.create_ground': 'Start Here', 'ps1.find_pieces': 'Start Here', 'ps1.draw_on_level': 'Start Here',
                'ps1.curve_make': 'Start Here with a curve selected, or right-click it',
                'ps1.setup_viewport': 'Start Here'}

# a Start Here button whose text is not the tool's own name
LABELS = {'ps1.spline_shape_add': 'Wall, Cliff or Mountain', 'ps1.curve_make': 'Make from Curve',
          'ps1.mountains_around': 'Mountains around Selection'}

_items = []          # kept alive while Blender shows them (an EnumProperty's items must outlive the callback)
_entries = {}        # item identifier: (operator id, settings)


def _sections():
    """{(operator id, settings): 'Group › Section'} for the builder buttons, from the sidebar's own lists."""
    from . import edit_points, mesh_workshop as MW
    groups = (('Build from selected edges', MW.EDGE_BUILDERS), ('Build from selected faces', MW.FACE_BUILDERS),
              ('Repair', MW.REPAIR_TOOLS), ('Selected vertices', edit_points.VERTEX_TOOLS))
    out = []
    for group, buttons in groups:
        section = ''
        for item in buttons:
            if isinstance(item, MW.Section):
                section = item.label
                continue
            for button in (item if isinstance(item, tuple) else (item,)):
                out.append((button, group + (f' › {section}' if section else '')))
    return out


def _operators():
    """Every registered PS1 operator class, by id."""
    def subs(c):
        for s in c.__subclasses__():
            yield s
            yield from subs(s)
    found = {}
    for c in subs(bpy.types.Operator):
        idname = getattr(c, 'bl_idname', '')
        if idname.startswith('ps1.') and idname not in SKIP and 'INTERNAL' not in getattr(c, 'bl_options', set()):
            found.setdefault(idname, c)
    return found


def _op(idname):
    module, name = idname.split('.')
    return getattr(getattr(bpy.ops, module), name)


def _first_sentence(text):
    text = ' '.join((text or '').split())
    end = text.find('. ')
    return text if end < 0 else text[:end + 1]


def _choices(idname, prop):
    """(identifier, name, description) of an operator's enum setting."""
    try:
        rna = _op(idname).get_rna_type().properties[prop]
    except (KeyError, AttributeError, RuntimeError):
        return []
    return [(e.identifier, e.name, e.description) for e in rna.enum_items]


def build(context):
    """The tools that can run here: [(label, where, description, operator id, settings)], in sidebar order first."""
    classes = _operators()
    rows, seen = [], set()

    def can_run(idname):
        try:
            return _op(idname).poll()
        except (AttributeError, RuntimeError):
            return False

    def add(label, where, doc, idname, props):
        prop = EXPAND.get(idname)
        if idname == 'ps1.live_cave_add' and not props:
            for value, name, desc in _choices(idname, 'preset'):
                if value in {'FORK_CAVE', 'ROCK_LINK', 'CRAG_HOLLOW'}:
                    rows.append((f'{label.rstrip(".")} › {name}', where, desc, idname,
                                 {'preset': value, 'use_curve': False}))
        if prop and prop not in props:
            for value, name, desc in _choices(idname, prop):
                rows.append((f'{label.rstrip(".")} › {name}', where, desc or doc, idname, dict(props, **{prop: value})))
        else:
            rows.append((label.rstrip('.'), where, doc, idname, props))
        seen.add(idname)

    # the builder groups are Edit Mode's; in Object Mode a tool they share (a Room) is Start Here's
    for button, where in (_sections() if context.mode == 'EDIT_MESH' else ()):
        if button.op in classes and can_run(button.op):
            add(button.menu or button.text or classes[button.op].bl_label, where,
                _first_sentence(classes[button.op].__doc__), button.op, dict(button.props))
    # then the rest: Start Here's first, then by name
    for idname, cls in sorted(classes.items(), key=lambda kv: (kv[0] not in OBJECT_WHERE, kv[1].bl_label.casefold())):
        if idname not in seen and can_run(idname):
            add(LABELS.get(idname, cls.bl_label), OBJECT_WHERE.get(idname, ''), _first_sentence(cls.__doc__), idname, {})
    # last, every other tool, once, marked: typing its name finds it even before the selection it needs, and
    # picking it says what to select (its own poll message) instead of the list hiding it
    for idname, cls in sorted(classes.items(), key=lambda kv: kv[1].bl_label.casefold()):
        if idname not in seen:
            rows.append((LABELS.get(idname, cls.bl_label).rstrip('.') + NOT_READY, OBJECT_WHERE.get(idname, ''),
                         _first_sentence(cls.__doc__), idname, {}))
            seen.add(idname)
    return rows


NOT_READY = '  (not ready here: pick it to see what to select)'


def why_not(idname):
    """What a tool needs before it runs: its own poll message, or a plain line when it gives none."""
    if _op(idname).poll():
        return ''                       # it runs here: nothing to say (and it must not be run to find out)
    try:
        _op(idname)('INVOKE_DEFAULT', False)
    except RuntimeError as exc:
        text = str(exc).replace('Error: ', '').strip()
        if '.poll()' in text:
            text = text.split('.poll()', 1)[1].strip()
        if not text or text.startswith('failed, context is incorrect'):
            return ('It does not run with this selection or in this mode. Hover its button in the sidebar, or open '
                    'its Tool Guide card (the ? on its panel), for what it needs')
        return text
    return ''


def _key(idname, props):
    """An item's identifier and number, from its tool and settings: the same entry keeps them when the list is
    rebuilt (Blender stores an enum's number and reads the list again on execute, so a position could name another
    tool if a poll answered differently in between)."""
    text = idname + json.dumps(props, sort_keys=True, default=str)
    return 'T' + format(zlib.crc32(text.encode()), '08x'), zlib.crc32(text.encode()) & 0x7fffffff


def _enum_items(self, context):
    global _items, _entries
    rows = build(context or bpy.context)       # Blender may ask with no context (introspection)
    _entries, _items, numbers = {}, [], set()
    for label, where, doc, idname, props in rows:
        ident, number = _key(idname, props)
        while number in numbers:               # two keys sharing a checksum: the later one moves on
            number = (number + 1) & 0x7fffffff
        numbers.add(number)
        if ident in _entries:
            continue
        _entries[ident] = (idname, props)
        words = KEYWORDS.get(idname, '')
        if idname == 'ps1.live_room_add':
            words += ' ' + ROOM_HINTS.get(props.get('preset'), '')
        name = label + (f'   ({where})' if where else '') + (f'   {words}' if words else '')
        _items.append((ident, name, doc or label, 'NONE', number))
    return _items or [('NONE', 'No PS1 tool runs here', '', 'NONE', 0)]


class PS1_OT_find_tool(bpy.types.Operator):
    """Find and run a PS1 tool by name, sidebar section or task.
The list follows the current mode and each tool's availability checks. Builders check the exact geometry when run.
The chosen tool runs as its own button would, including F9 and Undo where supported"""
    bl_idname = 'ps1.find_tool'
    bl_label = 'Find a Tool'
    bl_property = 'tool'

    tool: EnumProperty(name='Tool', items=_enum_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'FINISHED'}

    def execute(self, context):
        if self.tool not in _entries:
            self.report({'WARNING'}, 'That tool no longer runs on the selection: open Find a Tool again')
            return {'CANCELLED'}
        idname, props = _entries[self.tool]
        if not _op(idname).poll():
            # a tool listed before its selection is made: say what it needs, run nothing
            self.report({'WARNING'}, f"{_op(idname).get_rna_type().name}: {why_not(idname)}")
            return {'CANCELLED'}
        try:
            # undo=True: a tool run from another operator pushes its own undo step and is the one F9 adjusts
            result = _op(idname)('INVOKE_DEFAULT', True, **props)
        except RuntimeError as exc:
            self.report({'WARNING'}, str(exc).replace('Error: ', '').strip())
            return {'CANCELLED'}
        return {'FINISHED'} if 'FINISHED' in result or 'RUNNING_MODAL' in result else {'CANCELLED'}


CLASSES = (PS1_OT_find_tool,)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
