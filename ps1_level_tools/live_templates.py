# SPDX-License-Identifier: GPL-3.0-or-later
"""Templates on a live piece that is already placed.

Each live piece has measured starting values (a Round hut, a Sunny Villa house, a Rustic fence, a Castle Wall, a
Dome Cave room, a Terrace Village flight...), but they could only be chosen while adding the piece: to see another
one you added the piece again and placed it again. The Template menu at the top of a live piece's controls puts a
template's values on the piece as it stands: its guide, its place, its material and Tint stay, and every value is
still a live control afterwards.

A template here is a set of the piece's own inputs by name, read from the tables the Add operators already use
(nothing is recorded twice), so a new preset there appears here too. Only what a template names changes: a Fence
style sets the posts and rails, not the surface roles; a Room template sets the walls, ceiling and doors (all that any
Room template sets, so the room is the same whichever came before), not the plan you drew or what a room fitted on
faces took from them; a Cave or Tunnel template sets the section (its chamber or none, size, vault, lean, throat,
roughness, end and rock shell), not the guide's length or an opening in the level. A free-standing cave's entrance is
its own, so a template that names an entrance shape (a square doorway, a round arch) puts it on, at the size the
entrance has.
"""
import bpy
from bpy.props import EnumProperty

from . import contract
from .package import core


FITTED = ('Floor', 'Columns Per Side', 'Column Width (tiles)')     # a room fitted on faces: what the fit set


def _room():
    """Templates from the room presets. Each also puts back the starting value of every input another room template
    names, so a template gives the same room whatever template came before. The surface roles stay as they are, as
    the material does (the two templates that name them name the starting ones). The Box Room's doorways are in the
    middle of its ends, as Add Live Room puts them."""
    from . import live_room
    out = []
    for key, (label, desc, plan, values) in live_room.PRESETS.items():
        values = dict(values)
        if key in {'BOX_ROOM', 'SUNKEN_HALL', *live_room.LODGES, *live_room.LOOP_ROOMS}:
            values.update(live_room.box_doors((plan[1], plan[2], plan[1], plan[2]), key == 'COURTYARD'))
        out.append((key, label, desc, values))
    start = [(row[0], live_room.MENU_DEFAULTS.get(row[0], row[2])) for row in live_room.SOCKETS
             if not row[0].endswith('Role') and any(row[0] in values for *_t, values in out)]
    return [(key, label, desc, {**dict(start), **values}) for key, label, desc, values in out]


def _box_sides(ob):
    """The lengths of the four sides of a room's plan in its tiles when it is four straight sides (a box), else None.
    Rounded, so a W x L box gives W and L themselves, and its doorways the very positions Add Live Room gave it."""
    from mathutils import Vector
    from . import live_node_assets
    sp = ob.data.splines[0] if ob.type == 'CURVE' and ob.data.splines else None
    if sp is None or sp.type != 'POLY' or len(sp.points) != 4:
        return None
    api = core()
    mod = live_node_assets.modifier(ob)
    tile = api.gn_get(mod, api._iface_identifier(mod.node_group, 'Tile Size')) or api.tile_size(bpy.context)
    pts = [Vector(p.co[:3]) for p in sp.points]
    sides = tuple(round((pts[(i + 1) % 4] - pts[i]).length / tile, 4) for i in range(4))
    return sides if sum(sides) > 0 else None


def _room_piece(ob, found):
    """The room templates as they suit this room: a Box Room's doorways in the middle of this plan's ends; a room
    fitted on a mesh's faces keeps what the fit set from them (its floor is those faces, its columns their edges)."""
    from . import live_room
    from .live_from_edges import ATTACH
    sides = _box_sides(ob)
    keep = set()
    if ATTACH in ob:
        from . import live_node_assets
        from .live_from_edges import _get
        mod = live_node_assets.modifier(ob)
        keep.update(FITTED)
        if live_room.has_skin(ob):
            keep.add('Outer Skin')
        # Mark Cave Entrance stores a width for each measured run. A template must not
        # separate these widths from their positions or silently change the run count.
        if any(_get(mod, f'Door {i} Width (tiles)', 0.) > 0 for i in range(1, live_room.DOORS + 1)):
            keep.update({'Doorways', 'Door Width (tiles)'})
            for i in range(1, live_room.DOORS + 1):
                keep.update({f'Door {i} Position', f'Door {i} Width (tiles)'})
    out = []
    for key, label, desc, values in found:
        values = dict(values)
        if key in {'BOX_ROOM', 'SUNKEN_HALL', *live_room.LODGES, *live_room.LOOP_ROOMS} and sides is not None:
            values.update(live_room.box_doors(sides, key == 'COURTYARD'))
        for name in keep:
            values.pop(name, None)
        out.append((key, label, desc, values))
    return out


def _fence():
    from . import live_fence
    return [(key, label, desc, {live_fence.SOCKET_OF[k]: v for k, v in live_fence.STYLES[key].items()
                                if k in live_fence.SOCKET_OF})
            for key, label, desc in live_fence.STYLE_ITEMS if key in live_fence.STYLES]


BATTLEMENT_INPUTS = {'height': 'Wall Height (tiles)', 'thickness': 'Thickness (tiles)',
                     'merlon': 'Merlon Length (tiles)', 'crenel': 'Crenel Length (tiles)',
                     'merlon_height': 'Merlon Height (tiles)', 'merlons': 'Merlons'}


BATTLEMENT_LABELS = {
    'PARAPET': ('Parapet', 'A tile-high wall with merlons and crenels a tile long'),
    'PLAIN': ('Plain Parapet', 'A low plain wall with a flat top, along a ledge'),
    'WALL': ('Castle Wall', 'Three tiles high and a tile thick, with merlons'),
    'PALISADE': ('Palisade', 'A row of thin stakes a tile and a half tall, no wall under them'),
}


def _battlement():
    from . import live_battlement
    labels = BATTLEMENT_LABELS
    return [(key, *labels.get(key, (key.replace('_', ' ').title(), '')),
             {BATTLEMENT_INPUTS[k]: v for k, v in style.items() if k in BATTLEMENT_INPUTS})
            for key, style in live_battlement.STYLES.items()]


def _tower():
    from . import live_props
    return [(key, label, desc, live_props.preset_values(key)[0]) for key, (label, desc) in live_props.PRESET_LABELS.items()]


def _drop_cave():
    from . import live_drop_cave
    return [(key, label, desc, dict(values)) for key, (label, desc, values, *_rest) in live_drop_cave.PRESETS.items()]


def _stairs():
    from . import live_stairs
    out = []
    for key, (label, desc, own) in live_stairs.PRESETS.items():
        out.append((key, label, desc, {'Step Count': own['steps'], 'Rise (tiles)': own['rise'],
                                       'Width (tiles)': own['width'], 'Quads Across': own['columns'],
                                       'Left Cheek': own['cheeks'], 'Right Cheek': own['cheeks'],
                                       'Cheek Drop (tiles)': own['cheek_drop']}))
    return out


# A cave or tunnel preset does two things: its inputs are the group's by name, and its own settings size the piece
# when it is started. Of those, these are group inputs too, so a placed piece can take them: the section's size, the
# end, the throat, the rock shell. The rest shape the guide and stay as drawn: `length` (the spine), `opening_width`,
# `opening_height` and `floor_width` (the closed spline round each opening).
CAVE_INPUTS = {'chamber': 'Chamber', 'width': 'Width (tiles)', 'height': 'Height (tiles)', 'throat': 'Throat (tiles)',
               'closed': 'Closed End', 'skin': 'Outer Skin', 'skin_thickness': 'Skin Thickness (tiles)'}
SKIN_INPUTS = ('Outer Skin', 'Skin Thickness (tiles)')


def _section(presets, sockets, starter):
    """Templates from a cave or tunnel preset table: each preset's group inputs, and its own settings that are group
    inputs. Default (which names nothing) puts back the starting value of every input another template names: the
    starting operator's own default where it has the setting (`starter`, by name), the input's default otherwise."""
    have = {row[0]: row[2] for row in sockets}
    start = getattr(bpy.ops.ps1, starter).get_rna_type().properties
    out, named = [], {}
    for key, (label, desc, own, inputs) in presets.items():
        values = {CAVE_INPUTS[k]: v for k, v in own.items() if CAVE_INPUTS.get(k) in have}
        values.update(inputs)                     # a preset's own Throat (the Passage's) is the group's
        out.append([key, label, desc, values])
        named.update(values)
    setting = {name: k for k, name in CAVE_INPUTS.items()}
    for item in out:
        if not item[3]:
            item[3] = {name: start[setting[name]].default if setting.get(name, '') in start else have[name]
                       for name in named if name in have}
    return [tuple(item) for item in out]


def _cave(starter='live_cave_add'):
    from . import live_cave
    return _section(live_cave.CAVE_PRESETS, live_cave.SOCKETS + live_cave.SKIN_SOCKETS, starter)


def _tunnel(starter='live_tunnel_between_floors'):
    from . import live_cave
    return _section(live_cave.TUNNEL_PRESETS, live_cave.TUNNEL_SOCKETS + live_cave.SKIN_SOCKETS, starter)


def _in_land(ob):
    """True for a cave or tunnel started on openings in a level (it is attached to that level's mesh)."""
    from . import live_from_edges
    return live_from_edges.ATTACH in ob and not ob.get('ps1_live_cave_free')


def _land(found):
    """A piece cut into land has the land round it for a skin (the operators that start one have no Outer Skin
    setting): its templates leave the skin as it is."""
    return [(key, label, desc, {name: v for name, v in values.items() if name not in SKIN_INPUTS})
            for key, label, desc, values in found]


def _cave_piece(ob, found):
    """The cave templates as they suit this cave: all of them free-standing; from an opening, that operator's
    starting values for Default, and no skin."""
    if _in_land(ob):
        return _land(_cave('live_cave_from_opening'))
    from . import live_cave
    out = []
    for key, label, desc, values in found:
        own = live_cave.CAVE_PRESETS[key][2]
        # a straight-sided doorway carried the whole way keeps its corners: one ring point per entrance point
        plain = own.get('entrance') in live_cave.STRAIGHT_ENTRANCES and not own.get('chamber', False)
        out.append((key, label, desc, {'Points per Mouth Edge': 1 if plain else 0, **values}))
    return out


def _tunnel_piece(ob, found):
    return _land(_tunnel('live_tunnel_between')) if _in_land(ob) else found


# live asset id -> (what the menu calls them, the templates[, the templates as they suit a piece: f(ob, templates)])
KINDS = {'live_room': ('Room', _room, _room_piece), 'fence': ('Fence style', _fence),
         'battlement': ('Battlement style', _battlement),
         'live_tower': ('Tower', _tower), 'live_drop_cave': ('Drop cave', _drop_cave),
         'stair_flight': ('Flight', _stairs), 'live_cave': ('Cave', _cave, _cave_piece),
         'live_tunnel': ('Tunnel', _tunnel, _tunnel_piece)}


def _is_bridge(ob):
    from . import live_bridge
    return live_bridge.is_bridge(ob)


def kind_label(ob):
    from . import live_node_assets
    return 'Bridge' if _is_bridge(ob) else KINDS[live_node_assets.asset_id(ob)][0]


def templates(ob):
    """[(key, label, description, {name: value})] for a live piece, or [] when it has none. A Live Bridge keeps its
    settings on the object, not in modifier inputs: its values are those settings by field."""
    from . import live_node_assets
    if _is_bridge(ob):
        from . import live_bridge
        return [(key, label, desc, dict(own)) for key, (label, desc, own, _path) in live_bridge.PRESETS.items()]
    kind = live_node_assets.asset_id(ob) if ob is not None else None
    if kind not in KINDS or live_node_assets.modifier(ob) is None:
        return []
    try:
        found = KINDS[kind][1]()
        return KINDS[kind][2](ob, found) if len(KINDS[kind]) > 2 else found
    except Exception:                       # a table that changed shape must never break the piece's panel
        return []


def apply(ob, key):
    """Put a template's values on the piece. Returns (label, inputs set, inputs the piece does not have)."""
    from . import live_node_assets
    api = core()
    found = next((t for t in templates(ob) if t[0] == key), None)
    if _is_bridge(ob) and found is not None:
        from . import live_bridge
        live_bridge.apply_preset(ob, key, bpy.context)      # its settings, then one sync; the path is left alone
        ob['ps1_live_template'] = key
        return found[1], list(found[3]), []
    mod = live_node_assets.modifier(ob)
    if mod is None or found is None:
        raise ValueError('This piece has no such template')
    _key, label, _desc, values = found
    done, missing = [], []
    for name, value in values.items():
        ident = api._iface_identifier(mod.node_group, name)
        if ident is None:
            missing.append(name)
            continue
        if name.endswith('Role') and isinstance(value, str):      # a surface role by name, as the tables give it
            value = contract.ROLES.index(value)
        api.gn_set(mod, ident, value)
        done.append(name)
    if live_node_assets.asset_id(ob) == 'live_cave' and ob.get('ps1_live_cave_free'):
        from . import live_cave
        shape = live_cave.CAVE_PRESETS.get(key, (0, 0, {}))[2].get('entrance')
        if shape:
            try:
                live_cave.set_entrance(bpy.context, ob, shape)
                done.append('Entrance Shape')
            except ValueError:
                missing.append('Entrance Shape')
    ob['ps1_live_template'] = key
    ob.update_tag(refresh={'DATA'})
    return label, done, missing


_ITEMS = []        # kept alive: Blender reads a dynamic enum's strings after the callback returns


def _items(_self, context):
    ob = getattr(context, 'active_object', None)
    _ITEMS[:] = [(key, label, desc) for key, label, desc, _values in templates(ob)] or [('NONE', 'None', '')]
    return _ITEMS


class PS1_OT_live_template(bpy.types.Operator):
    """Put a template's measured values on this live piece: its guide, place, material and Tint stay, and every
value is still a live control afterwards. Ctrl+Z puts the values back"""
    bl_idname = 'ps1.live_template'
    bl_label = 'Template'
    bl_options = {'REGISTER', 'UNDO'}

    template: EnumProperty(name='Template', items=_items,
                           description="The piece's own measured starting values, by name")

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None or not templates(ob):
            cls.poll_message_set('Select a live piece that has templates (a Room, Fence, Battlement, Tower, Drop '
                                 'Cave, Cave, Tunnel, Stair Flight or Bridge)')
            return False
        if not ob.is_editable:
            cls.poll_message_set('This piece is linked from another file; make it local to change it')
            return False
        return True

    def execute(self, context):
        ob = context.active_object
        try:
            label, done, missing = apply(ob, self.template)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        note = f' ({len(missing)} values this piece does not have were left out)' if missing else ''
        self.report({'INFO'}, f'{ob.name}: {label}, {len(done)} values set{note}. The guide and the place are as '
                              f'they were')
        return {'FINISHED'}


def draw(layout, ob):
    """The Template menu, at the top of a live piece's controls (live_node_assets.draw_controls)."""
    found = templates(ob)
    if not found:
        return
    kind = kind_label(ob)
    current = next((label for key, label, _d, _v in found if key == ob.get('ps1_live_template')), None)
    row = layout.row(align=True)
    row.enabled = ob.is_editable
    row.operator_menu_enum('ps1.live_template', 'template', text=current or f'{kind} Template', icon='PRESET')


CLASSES = (PS1_OT_live_template,)
register, unregister = bpy.utils.register_classes_factory(CLASSES)
