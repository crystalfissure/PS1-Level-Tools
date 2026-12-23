# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep live pieces current by themselves.

When a newer add-on improves a live node group (a fix, a new option), the pieces already in a file pick it up
when the file opens, and pieces appended later pick it up a moment after they arrive. There is no upgrade
button. Ordinary unanimated modifiers keep their own values by input name. Saved groups with nested users,
animation or driver dependencies stay untouched for manual migration on a copy. Non-simple Python drivers
also prevent automatic replacement because their hidden dependencies cannot be checked safely.

What counts as out of date:
- groups this add-on builds by script (Revolve Profile, Stair Flight, Live Tower / Pedestal, Path, Live Bridge,
  spline shapes) carry a version number; an older number is out of date;
- groups from the shipped live-node library (Cliff Walk, Waterfall, Arch Arcade, Stepped Walk, courts, ...)
  are compared node for node with the shipped copy; a difference is out of date.

Nothing is thrown away blindly. A group this add-on has seen unedited (it records a fingerprint when it builds
or checks one) is replaced outright. A group it cannot vouch for (made by an older add-on) is replaced too, but
kept in the file, unused, as '<name> (before update)', so a hand edit can be recovered. A group whose
fingerprint shows it was edited by hand since is left alone and reported. Linked groups are never touched.
"""
import hashlib
from pathlib import Path

import bpy
from bpy.app.handlers import persistent
from .package import core

KEPT_SUFFIX = ' (before update)'
KEPT = 'ps1_refresh_kept'              # a group set aside by a refresh: never refreshed or reused again
STAMP = 'ps1_fingerprint'              # the group's fingerprint when this add-on last built or checked it
STAMP_BLENDER = 'ps1_fingerprint_blender'
DECLINED = 'ps1_refresh_declined'     # a hand-edited group left alone (reported once)
CHECKED = 'ps1_library_checked'        # fingerprint of the shipped library a library group was last checked against
LIBRARY = Path(__file__).resolve().parent / 'live_assets' / 'PS1_Live_Nodes.blend'
LIBRARY_MARKERS = ('ps1_live_architecture', 'prototype_live_stepped_walk')
# The shipped library's group for each library asset (the two court presets share one group).
ASSET_GROUPS = {
    'arch_arcade': 'PS1 Live · Arch Arcade', 'boundary_court': 'PS1 Live · Boundary Court',
    'cave_mouth': 'PS1 Live · Cave Mouth', 'waterfall': 'PS1 Live · Channel Waterfall Pools',
    'cliff_walk': 'PS1 Live · Cliff Walk', 'colossus_court': 'PS1 Live · Faceted Starting Court',
    'stepped_walk': 'PS1 Live · Stepped Walk', 'stepping_stones': 'PS1 Live · Stepping Stones',
    'terraced_island': 'PS1 Live · Terraced Island',
}
MOLTEN_LIBRARY = LIBRARY.with_name('PS1_Molten_Crater_Nodes.blend')
MOLTEN_GROUPS = {'radial_pavilion': 'PS1 Live · Molten Pavilion',
                 'molten_variable_cave': 'PS1 Live · Variable Lava Cave',
                 'crater_volcano': 'PS1 Live · Crater Volcano'}
SETPIECE_LIBRARY = LIBRARY.with_name('PS1_Setpiece_Nodes.blend')
SETPIECE_GROUPS = {'crystal_cluster': 'PS1 Live · Crystal Cluster',
                   'haunted_towers_floating_island': 'PS1 Live · Haunted Towers · Floating Island',
                   'haunted_towers_room_islands': 'PS1 Live · Haunted Towers · Room Islands'}
last_report = []                       # what the most recent refresh did, for tests and the console


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------

_COSMETIC = {'rna_type', 'name', 'label', 'location', 'location_absolute', 'width', 'width_hidden', 'height',
             'dimensions', 'select', 'show_options', 'show_preview', 'show_texture', 'hide', 'parent',
             'use_custom_color', 'color', 'color_tag', 'warning_propagation', 'type', 'internal_links',
             'inputs', 'outputs', 'bl_idname', 'bl_label', 'bl_description', 'bl_icon', 'bl_static_type',
             'bl_width_default', 'bl_width_min', 'bl_width_max', 'bl_height_default', 'bl_height_min',
             'bl_height_max'}


def _plain(name):
    """A datablock name without the '.001' Blender adds when a second copy arrives."""
    return name[:-4] if len(name) > 4 and name[-4] == '.' and name[-3:].isdigit() else name


def _value(v):
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return round(v, 5)
    if isinstance(v, bpy.types.ID):
        return ('ID', type(v).__name__, _plain(v.name))
    if isinstance(v, (set, frozenset)):
        # an enum-flag setting (Handle Type Selection's Left / Right): a set lists in Python's hash order, which
        # changes from one Blender session to the next, so the same group read as changed half the time
        return tuple(sorted(_value(x) for x in v))
    try:
        return tuple(_value(x) for x in v)
    except TypeError:
        return type(v).__name__


def _node_state(node, types):
    # The RNA schema is shared by every instance of this node type. Cache the
    # property names within this pass only. Values and sockets are always live.
    kind = node.bl_idname
    state = [kind]
    if kind not in types:
        types[kind] = [(prop.identifier, prop.type) for prop in node.bl_rna.properties
                       if prop.identifier not in _COSMETIC and not prop.identifier.startswith('bl_')
                       and (not prop.is_readonly or prop.type in {'COLLECTION', 'POINTER'})]
    for key, prop_type in types[kind]:
        if prop_type == 'COLLECTION':
            state.append((key, tuple((getattr(i, 'name', None), getattr(i, 'data_type', None),
                                      getattr(i, 'socket_type', None)) for i in getattr(node, key))))
        elif prop_type == 'POINTER':
            v = getattr(node, key, None)
            if isinstance(v, bpy.types.ID):
                state.append((key, _plain(v.name)))
        else:
            state.append((key, _value(getattr(node, key, None))))
    for socket in node.inputs:
        entry = (socket.identifier, socket.enabled if hasattr(socket, 'enabled') else True)
        if not socket.is_linked and hasattr(socket, 'default_value'):
            entry += (_value(socket.default_value),)
        state.append(entry)
    state.append(tuple(s.identifier for s in node.outputs))
    return tuple(state)


def _digest(*parts):
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def fingerprint(ng, *, ordered=False):
    """What the group does, ignoring layout and node names: its interface, nodes, settings and links.

    Node names are left out on purpose: Blender may name the nodes it adds while bringing an older file up to
    date in a different order each time. Each node is known instead by its settings and, after a few rounds,
    by what it is wired to. The atlas tiles stage the add-on puts at the end of a piece's group (atlas_tiles) is
    looked through: a link into it and its link out read as one link past it, so adding it changes nothing here."""
    from . import atlas_tiles
    parts = []
    for item in ng.interface.items_tree:
        if item.item_type == 'SOCKET':
            parts.append(('socket', item.in_out, item.name, item.identifier, item.socket_type,
                          _value(getattr(item, 'default_value', None)), _value(getattr(item, 'min_value', None)),
                          _value(getattr(item, 'max_value', None)), getattr(item, 'hide_in_modifier', None)))
        else:
            parts.append(('panel', item.name))
    stages = {n.as_pointer() for n in ng.nodes if atlas_tiles.is_stage(n)}
    nodes = [n for n in ng.nodes if n.bl_idname != 'NodeFrame' and n.as_pointer() not in stages]
    types = {}
    states = {n.as_pointer(): _node_state(n, types) for n in nodes}
    # New placements compare a library tree in this Blender process with a local
    # copy. Node order can be significant here. A changed order simply prevents
    # reuse. Saved-file fingerprints below remain independent of that order.
    if ordered:
        order = {k: i for i, k in enumerate(states)}
        links = []
    else:
        incoming = {k: [] for k in states}
        outgoing = {k: [] for k in states}
    into_stage = {link.to_node.as_pointer(): link for link in ng.links if link.to_node.as_pointer() in stages}
    for link in ng.links:
        if link.to_node.as_pointer() in stages:
            continue
        source = into_stage.get(link.from_node.as_pointer()) if link.from_node.as_pointer() in stages else link
        if source is None:
            continue
        a, b = source.from_node.as_pointer(), link.to_node.as_pointer()
        if a in states and b in states:
            wire = (source.from_socket.identifier, link.to_socket.identifier, getattr(source, 'is_muted', False))
            if ordered:
                links.append((order[a], order[b], wire, getattr(link, 'multi_input_sort_id', 0)))
            else:
                incoming[b].append((a, wire))
                outgoing[a].append((b, wire))
    if ordered:
        return _digest(parts, list(states.values()), sorted(links))
    label = {k: _digest(state) for k, state in states.items()}
    for _round in range(3):
        label = {k: _digest(label[k], sorted((label[a], w) for a, w in incoming[k]),
                            sorted((label[b], w) for b, w in outgoing[k])) for k in label}
    return _digest(parts, sorted(label.values()))


def stamp(ng, known=None):
    """Record that this add-on built or checked the group as it is now. `known`: its fingerprint, when it was just
    taken of the group as it is now (a fingerprint of a large group takes a while)."""
    ng[STAMP] = fingerprint(ng) if known is None else known
    ng[STAMP_BLENDER] = list(bpy.app.version[:2])


def edited(ng):
    """True only when the group changed since this add-on stamped it, in this Blender version."""
    if ng.get(STAMP) is None or tuple(ng.get(STAMP_BLENDER, ())) != tuple(bpy.app.version[:2]):
        return False
    return fingerprint(ng) != ng[STAMP]


def vouched(ng):
    """The group is stamped and unchanged: replacing it loses nothing."""
    return ng.get(STAMP) is not None and tuple(ng.get(STAMP_BLENDER, ())) == tuple(bpy.app.version[:2]) \
        and fingerprint(ng) == ng[STAMP]


# ---------------------------------------------------------------------------
# Moving a modifier onto another group by input name
# ---------------------------------------------------------------------------

def _inputs(ng):
    return [s for s in ng.interface.items_tree if s.item_type == 'SOCKET' and s.in_out == 'INPUT'
            and s.socket_type != 'NodeSocketGeometry']


def _piece(mod):
    """'Object (Modifier)', the way a report names one live piece's modifier."""
    try:
        return f'{mod.id_data.name} ({mod.name})'
    except Exception:
        return getattr(mod, 'name', 'a modifier')


def read_values(mod, report=None):
    """{input name: (value, use attribute, attribute name)} of a modifier. An input that cannot be read is left
    out (it starts at its default where the values are written); with a `report` list, it is named there."""
    api = core()
    inputs = api.gn_inputs(mod)
    values = {}
    if inputs is None:
        return values
    for socket in _inputs(mod.node_group):
        try:
            item = getattr(inputs, socket.identifier, None)
            if item is None:
                continue
            value = item.value
            if hasattr(value, '__len__') and not isinstance(value, str):
                value = tuple(value)           # a colour or vector is a view of the modifier's memory, which is
                #                                freed when the modifier moves to another group: keep a copy
            values[socket.name] = (value, getattr(item, 'type', None), getattr(item, 'attribute_name', None))
        except Exception as error:
            if report is not None:
                report.append((_piece(mod), f'"{socket.name}" could not be read, so it starts at its default: {error}'))
    return values


def write_values(mod, values, report=None):
    """Put `values` (read_values) on the modifier by input name. A value the input cannot hold keeps the input's
    default; with a `report` list, the piece and input are named there, so a reset never goes unnoticed."""
    api = core()
    inputs = api.gn_inputs(mod)
    if inputs is None:
        return
    for socket in _inputs(mod.node_group):
        if socket.name not in values:
            continue
        value, use_attribute, attribute = values[socket.name]
        try:
            item = getattr(inputs, socket.identifier)
            item.value = value
            if use_attribute is not None and hasattr(item, 'type'):
                item.type = use_attribute if isinstance(use_attribute, str) else ('ATTRIBUTE' if use_attribute else 'VALUE')
            if attribute is not None and hasattr(item, 'attribute_name'):
                item.attribute_name = attribute
        except Exception as error:
            if report is not None:     # a value the new input cannot hold keeps the new default
                report.append((_piece(mod), f'"{socket.name}" reset to its default: the updated input cannot '
                                            f'take {value!r} ({error})'))


def _neutral_grey():
    """The neutral Tint grey of this file's colour encoding: 0.5 in PS1 x2, 1.0 direct."""
    try:
        return 0.5 if bpy.context.scene.ps1_settings.encoding == 'PS1' else 1.0
    except Exception:
        return 0.5


def _new_inputs_at_default(mod, old_names):
    """An input the old group did not have starts at its default. The modifier keeps its stored values by
    identifier, and a new input put in a panel takes an identifier an older input had, so without this it would
    start with that input's value (a Stair Flight's new Side Skirt took its Tile Size). A new Tint takes the
    file's neutral grey instead of the socket's PS1 one."""
    api = core()
    for socket in _inputs(mod.node_group):
        if socket.name in old_names or socket.socket_type not in {
                'NodeSocketFloat', 'NodeSocketInt', 'NodeSocketBool', 'NodeSocketColor', 'NodeSocketVector'}:
            continue
        default = socket.default_value
        if hasattr(default, '__len__'):
            default = tuple(default)
        if socket.name in {'Tint', 'PS1 Neutral Tint'}:
            neutral = _neutral_grey()
            default = (neutral, neutral, neutral, 1.0)
        try:
            api.gn_set(mod, socket.identifier, default)
        except Exception:
            continue


def _users(ng):
    """(object, modifier) pairs using the group, in this file."""
    return [(ob, m) for ob in bpy.data.objects if ob.library is None
            for m in ob.modifiers if m.type == 'NODES' and m.node_group == ng]


def _real_users(block):
    return block.users - (1 if block.use_fake_user else 0)


def _action_curves(action):
    """Include inactive slots and legacy actions: stored animation must remain safe to reuse."""
    if action is None:
        return
    for layer in getattr(action, 'layers', ()):
        for strip in layer.strips:
            for bag in getattr(strip, 'channelbags', ()):
                yield from bag.fcurves
    yield from getattr(action, 'fcurves', ())


def _actions(ob):
    data = ob.animation_data
    if data is None:
        return
    if data.action is not None:
        yield data.action
    stored = getattr(data, 'action_tweak_storage', None)
    if stored is not None and stored != data.action:
        yield stored

    def strips(items):
        for strip in items:
            if strip.action is not None:
                yield strip.action
            yield from strips(getattr(strip, 'strips', ()))

    for track in data.nla_tracks:
        yield from strips(track.strips)


def _migration_blocker(old):
    """Preflight all users before replacing a group whose socket identifiers may have changed.

    Static modifier values migrate by name. Nested sockets, animation and driver paths need a richer
    migration; preserve the saved group rather than guessing at those dependencies.
    """
    if any(_actions(old)) or (old.animation_data is not None and old.animation_data.drivers):
        return 'the saved node group has animation or drivers; keep this setup or update a copy manually'
    users = _users(old)
    if _real_users(old) > len(users):
        return 'used inside another node tree or by another unsupported user; update this setup manually on a copy'
    paths = {}
    for ob, mod in users:
        inputs = core().gn_inputs(mod)
        prefixes = paths.setdefault(ob, [])
        for socket in _inputs(old):
            item = getattr(inputs, socket.identifier, None) if inputs is not None else None
            if item is None:
                return 'modifier inputs could not be read safely; keep the saved group'
            prefixes.append(item.path_from_id())

    def affected(ob, path):
        return any(path == prefix or path.startswith(prefix + '.') or path.startswith(prefix + '[')
                   for prefix in paths.get(ob, ()))

    def refers_to_input(root, path):
        if root == old or affected(root, path):
            return True
        # Resolve RNA boundaries, including indirect Scene.objects paths and escaped names.
        cuts = [len(path)] + [i for i, c in reversed(list(enumerate(path))) if c in '.[']
        for cut in cuts:
            try:
                parent = root.path_resolve(path[:cut])
                owner = parent.id_data
                canonical = parent.path_from_id()
            except (AttributeError, KeyError, TypeError, ValueError, RuntimeError):
                continue
            if owner == old or affected(owner, (canonical + path[cut:]).lstrip('.')):
                return True
        return False

    for ob in paths:
        if any(refers_to_input(ob, curve.data_path) for action in _actions(ob) for curve in _action_curves(action)):
            return 'modifier inputs have animation; keep this setup or update a copy manually'
    # Embedded shader/compositor trees are not necessarily keys in user_map().
    owners = set(bpy.data.user_map())
    owners.update(tree for owner in tuple(owners) if (tree := getattr(owner, 'node_tree', None)) is not None)
    for owner in owners:
        data = getattr(owner, 'animation_data', None)
        if data is None:
            continue
        for curve in data.drivers:
            if refers_to_input(owner, curve.data_path):
                return 'modifier inputs have drivers; keep this setup or update a copy manually'
            if curve.driver.type == 'SCRIPTED' and not curve.driver.is_simple_expression:
                return 'a Python driver has dependencies that cannot be checked safely; update a copy manually'
            for variable in curve.driver.variables:
                for target in variable.targets:
                    roots = [target.id] if target.id is not None else []
                    if variable.type == 'CONTEXT_PROP':
                        roots = (list(bpy.data.scenes) if target.context_property == 'ACTIVE_SCENE' else
                                 [layer for scene in bpy.data.scenes for layer in scene.view_layers])
                    if any(refers_to_input(root, target.data_path) for root in roots):
                        return 'a driver refers to modifier inputs; keep this setup or update a copy manually'
    return None


def _snapshot(old):
    """What updating `old` may change: each user's modifier with its values, and every group's name. A failed
    update is put back from it (_roll_back), so no piece is left half way between two groups."""
    return {'users': [(mod, old, read_values(mod)) for _ob, mod in _users(old)],
            'names': {g: g.name for g in bpy.data.node_groups},
            'groups': set(bpy.data.node_groups)}


def _roll_back(snapshot):
    """Put a failed update back: every modifier on the group it used, with the values it had; what the update
    made that nothing uses removed; every group under the name it had."""
    for mod, group, values in snapshot['users']:
        try:
            if mod.node_group != group:
                mod.node_group = group
            write_values(mod, values)
            mod.id_data.update_tag()
        except Exception:
            continue                   # a modifier that has gone (or a group that has) has nothing to restore
    for _ in range(3):
        extra = [g for g in bpy.data.node_groups if g not in snapshot['groups'] and _real_users(g) == 0]
        for g in extra:
            bpy.data.node_groups.remove(g)
        if not extra:
            break
    names = snapshot['names']
    wanted = set(names.values())
    movers = [(g, names.get(g, g.name)) for g in bpy.data.node_groups
              if g.library is None and (names.get(g, g.name) != g.name or (g not in names and g.name in wanted))]
    movers.sort(key=lambda pair: pair[0] not in names)       # the groups that were there take their names first
    for i, (g, _name) in enumerate(movers):
        g.name = f'PS1 refresh restore {i}'                  # out of the way, so no name is taken twice
    for g, name in movers:
        g.name = name


def swap(old, new, base_name=None, report=None):
    """Put every user of `old` onto `new`, keeping each modifier's values. Returns the objects moved.

    All or nothing: if any modifier cannot be moved, every one is put back on `old` with its values and the
    error is raised again. An input whose value the new group cannot take is named in `report` (a list)."""
    reason = _migration_blocker(old)
    if reason:
        raise ValueError('automatic update skipped: ' + reason)
    snapshot = _snapshot(old)
    moved = []
    old_names = {s.name for s in _inputs(old)}
    try:
        for mod, _group, values in snapshot['users']:
            ob = mod.id_data
            mod.node_group = new
            write_values(mod, values, report)
            _new_inputs_at_default(mod, old_names)
            ob.update_tag()
            moved.append(ob)
        if base_name and new.name != base_name:
            holder = bpy.data.node_groups.get(base_name)
            if holder is not None and holder not in (old, new):
                holder.name = base_name + '.001'
            if old.name == base_name:
                old.name = base_name + KEPT_SUFFIX
            new.name = base_name
    except Exception:
        _roll_back(snapshot)
        raise
    return moved


def _retire(old, base_name):
    """After a swap: drop the old group when this add-on can vouch for it, otherwise keep it aside."""
    if vouched(old):
        bpy.data.node_groups.remove(old)
        return 'replaced'
    old[KEPT] = True
    if old.asset_data is not None:
        old.asset_clear()
    # Clearing the asset mark also releases its fake user. Retain the copy
    # afterwards or an unused backup vanishes on the next save and reopen.
    old.use_fake_user = True
    if not old.name.endswith(KEPT_SUFFIX):
        old.name = base_name + KEPT_SUFFIX
    return 'replaced, previous kept as ' + old.name


def _decline(ng, report):
    """A hand-edited group stays as it is; say so once, not on every open."""
    now = fingerprint(ng)
    if ng.get(DECLINED) != now:
        ng[DECLINED] = now
        report.append((ng.name, 'left alone: edited by hand'))


# ---------------------------------------------------------------------------
# Script-built groups: version numbers
# ---------------------------------------------------------------------------

def _scripted_kinds():
    """(marker, current version, build current(group), after swap(objects, old version, exact modifier users))."""
    api = core()
    from . import live_revolve, live_stairs, live_battlement, live_cave, live_drop_cave, live_fence, live_props, live_bridge, \
        spline_shapes, live_room, live_bend, section_loft

    def tile():
        try:
            return api.tile_size(bpy.context)
        except Exception:
            return 2.048

    def bridge_after(objects, _old=None, _modifiers=()):
        for ob in objects:
            if live_bridge.is_bridge(ob):
                mod = live_bridge.modifier(ob)
                material = read_values(mod).get('Material') if mod else None
                live_bridge.sync(ob)
                if mod and material is not None:
                    write_values(mod, {'Material': material})

    def path_after(objects, old, _modifiers=()):
        # Path 7: Material and surface roles. An older path keeps the material it showed (Convert to One Atlas moves
        # it to the atlas) and gets its profile's roles. Path 8 (a ring on each sharp corner, mitred): the same inputs,
        # nothing to carry over.
        if isinstance(old, (int, float)) and old < 7:
            for ob in objects:
                mod = api.get_path_modifier(ob)
                if mod is not None:
                    api.keep_path_look(ob, mod)

    def shape_after(objects, _old=None, _modifiers=()):
        for ob in objects:
            if spline_shapes.is_shape(ob):
                mod = spline_shapes.modifier(ob)
                if mod is not None:
                    spline_shapes.keep_material(mod)     # version 9: the material input; the shape keeps its look
                spline_shapes.sync(ob)

    def prop_after(_objects, old, modifiers):
        # Convert only the exact migrated modifiers, once each, never another current modifier on the object.
        if isinstance(old, (int, float)) and old < 11:
            for ob, mod in modifiers:
                live_props.to_tiles(ob, mod, float(ob.get('ps1_piece_tile') or tile()))
        if isinstance(old, (int, float)) and old < 14:
            for _ob, mod in modifiers:
                if mod.node_group.get('ps1_live_prop_kind') == 'live_tower':
                    live_props.keep_faces_per_side(mod)

    def bend_after(_objects, old, modifiers):
        # Bend 3: Curl. A piece whose guide turns up or down gets it, the frame that does not fold where the guide
        # stands straight up; on such a guide it is the same piece wherever the old frame was sound
        if isinstance(old, (int, float)) and old < 3:
            for ob, mod in modifiers:
                live_bend.keep_curl(ob, mod)

    return [
        ('ps1_live_revolve', live_revolve.VERSION, lambda g: live_revolve.make_group(), None),
        (section_loft.MARKER, section_loft.VERSION, lambda g: section_loft.make_group(), None),
        ('ps1_live_stairs', live_stairs.VERSION, lambda g: live_stairs.make_group(), None),
        ('ps1_live_battlement', live_battlement.VERSION, lambda g: live_battlement.make_group(), None),
        ('ps1_live_cave', live_cave.VERSION, lambda g: live_cave.make_group(), None),
        ('ps1_live_tunnel', live_cave.TUNNEL_VERSION, lambda g: live_cave.make_group(True), None),
        ('ps1_live_drop_cave', live_drop_cave.VERSION, lambda g: live_drop_cave.make_group(), None),
        ('ps1_live_room', live_room.VERSION, lambda g: live_room.make_group(), None),
        ('ps1_live_bend', live_bend.VERSION, lambda g: live_bend.make_group(), bend_after),
        ('ps1_live_fence', live_fence.VERSION, lambda g: live_fence.make_group(), None),
        ('ps1_live_prop', live_props.VERSION, lambda g: live_props.make_group(g.get('ps1_live_prop_kind')), prop_after),
        ('ps1_version', api.PATH_GROUP_VERSION, lambda g: api.ensure_path_group(tile()), path_after),
        ('ps1_live_bridge', live_bridge.VERSION, lambda g: live_bridge.make_group(), bridge_after),
        ('ps1_spline_shape', spline_shapes.VERSION,
         lambda g: spline_shapes.make_group(g.get('ps1_shape_profile') == 'WALL', g.get('ps1_shape_profile') == 'RIDGE'),
         shape_after),
    ]


def _base_name(ng):
    name = ng.name
    if name.endswith(KEPT_SUFFIX):
        name = name[:-len(KEPT_SUFFIX)]
    if len(name) > 4 and name[-4] == '.' and name[-3:].isdigit():
        name = name[:-4]
    return name


def _stamp_matching_current(marker, build, groups):
    """Vouch for an unstamped same-version group only when it matches one this add-on makes now.

    Older files may hold groups from before stamps were introduced, including ones a user edited by hand. Merely
    having the current version marker does not prove the saved nodes are canonical. Builders normally reuse a
    same-version group, so hide that marker briefly while making a comparison group, then remove the unused copy.
    A group that cannot be compared stays unstamped: a later update keeps it as a recoverable old copy.
    """
    unstamped = [g for g in groups if g.get(STAMP) is None]
    if not unstamped:
        return
    before = set(bpy.data.node_groups)
    expected, saved_markers = {}, {}
    restored = True
    try:
        for group in groups:
            saved_markers[group] = group[marker]
            group[marker] = -1
        for group in unstamped:
            try:
                variant = (group.get('ps1_live_prop_kind'), group.get('ps1_shape_profile'))
                if variant not in expected:
                    made = build(group)
                    if made is not None and made not in before and made.library is None:
                        expected[variant] = fingerprint(made)
            except Exception:
                continue                 # a damaged variant never authorizes dropping its saved group
    except Exception:
        expected.clear()                 # a failed marker change invalidates the whole comparison
    finally:
        for group, saved in saved_markers.items():
            try:
                group[marker] = saved
            except Exception:
                restored = False
        for _ in range(3):
            try:
                extra = [g for g in bpy.data.node_groups if g not in before and _real_users(g) == 0]
            except Exception:
                break
            for group in extra:
                try:
                    bpy.data.node_groups.remove(group)
                except Exception:
                    continue
            if not extra:
                break
    if not restored:
        return
    for group in unstamped:
        try:
            variant = (group.get('ps1_live_prop_kind'), group.get('ps1_shape_profile'))
            now = fingerprint(group) if variant in expected else None
            if now is not None and expected[variant] == now:
                stamp(group, now)
        except Exception:
            continue                     # an unreadable saved group stays unvouched and recoverable


def refresh_scripted(report):
    for marker, version, build, after in _scripted_kinds():
        current = []
        for ng in list(bpy.data.node_groups):
            if ng.library is not None or ng.get(KEPT) or ng.get(marker) is None or ng.bl_idname != 'GeometryNodeTree':
                continue
            if marker == 'ps1_version' and not ng.name.startswith(core().PATH_GROUP):
                continue
            saved_version = ng.get(marker)
            if saved_version == version:
                current.append(ng)
                continue
            if isinstance(saved_version, (int, float)) and saved_version > version:
                # A file from a newer add-on may have inputs or behaviour this
                # version cannot preserve. Automatic refresh must never downgrade it.
                if _real_users(ng) > 0:
                    report.append((ng.name, f'left alone: needs a newer add-on (group version {saved_version}, '
                                           f'supported {version})'))
                continue
            if _real_users(ng) == 0:
                continue                         # unused: nothing to keep current
            if edited(ng):
                _decline(ng, report)
                continue
            reason = _migration_blocker(ng)
            if reason:
                report.append((ng.name, 'left alone: ' + reason))
                continue
            # All or nothing: if the build, any modifier's move or the after-swap step fails, every piece goes back
            # on this group with its values and the half-made new group goes, so the next open tries again cleanly.
            name = ng.name
            notes = []
            snapshot = None
            try:
                snapshot = _snapshot(ng)
                new = build(ng)
                if new is None or new == ng:
                    continue
                base = _base_name(new)
                modifiers = _users(ng)
                moved = swap(ng, new, base, notes)
                if after is not None:
                    after(moved, saved_version, modifiers)
                if new.get(STAMP) is None:
                    stamp(new)
            except Exception as error:      # a file must always open, whatever one group holds
                try:
                    if snapshot is not None:
                        _roll_back(snapshot)
                except Exception as again:
                    error = f'{error}; putting it back also failed: {again}'
                report.append((name, f'not updated: {error}'))
                continue
            report.extend(notes)
            try:
                report.append((base, _retire(ng, base) + f' ({len(moved)} object{"s" if len(moved) != 1 else ""})'))
            except Exception as error:      # the pieces are updated; only setting the old group aside failed
                report.append((base, f'updated, but the previous group was not set aside: {error}'))
        _stamp_matching_current(marker, build, current)


# ---------------------------------------------------------------------------
# Library groups: compared with the shipped copy
# ---------------------------------------------------------------------------

_library_print = None
_other_library_prints = {}


def library_print(library=None):
    """Fingerprint of the shipped library file, so groups are checked again only when it changes."""
    global _library_print
    if library is not None and library != LIBRARY:
        if library not in _other_library_prints and library.is_file():
            _other_library_prints[library] = hashlib.sha256(library.read_bytes()).hexdigest()[:16]
        return _other_library_prints.get(library)
    if _library_print is None and LIBRARY.is_file():
        _library_print = hashlib.sha256(LIBRARY.read_bytes()).hexdigest()[:16]
    return _library_print


def _library_name(ng, asset_groups=None):
    asset_groups = ASSET_GROUPS if asset_groups is None else asset_groups
    for ob, _mod in _users(ng):
        name = asset_groups.get(ob.get('ps1_live_asset'))
        if name:
            return name
    base = _base_name(ng)
    return base if base in asset_groups.values() else None


def refresh_library(report, library=None, asset_groups=None):
    library = LIBRARY if library is None else library
    shipped = library_print(library)
    if shipped is None:
        return
    due = {}
    for ng in list(bpy.data.node_groups):
        if (ng.library is not None or ng.get(KEPT) or ng.bl_idname != 'GeometryNodeTree'
                or not any(ng.get(key) for key in LIBRARY_MARKERS) or ng.get(CHECKED) == shipped
                or _real_users(ng) == 0):
            continue
        name = _library_name(ng, asset_groups)
        if name is not None:
            due.setdefault(name, []).append(ng)
    if not due:
        return
    groups_before, materials_before = set(bpy.data.node_groups), set(bpy.data.materials)
    try:
        from . import node_cache
        appended_before = node_cache.snapshot()
        with bpy.data.libraries.load(str(library), link=False) as (source, target):
            target.node_groups = [name for name in due if name in source.node_groups]
        loaded = [g.name for g in target.node_groups if g is not None]
        node_cache.unlink_appended(appended_before)     # no link to the add-on's file is saved with the level
        fresh = {_base_name(bpy.data.node_groups[n]): bpy.data.node_groups[n] for n in loaded}
        for name, olds in due.items():
            new = fresh.get(name)
            if new is None:
                continue
            new_print = fingerprint(new)
            used = False
            for old in olds:
                if fingerprint(old) == new_print:
                    old[CHECKED] = shipped
                    stamp(old, new_print)
                    continue
                if edited(old):
                    old[CHECKED] = shipped
                    _decline(old, report)
                    continue
                reason = _migration_blocker(old)
                if reason:
                    report.append((old.name, 'left alone: ' + reason))
                    continue
                notes = []
                try:
                    moved = swap(old, new, name, notes)     # all or nothing: a failure puts every piece back
                except Exception as error:
                    report.append((old.name, f'not updated: {error}'))
                    continue
                used = True
                report.extend(notes)
                report.append((name, _retire(old, name) + f' ({len(moved)} object{"s" if len(moved) != 1 else ""})'))
            if used:
                new[CHECKED] = shipped
                stamp(new)
    finally:
        for _ in range(3):              # whatever the append brought that nothing uses goes again
            removed = False
            for g in [g for g in bpy.data.node_groups if g not in groups_before and _real_users(g) == 0]:
                bpy.data.node_groups.remove(g)
                removed = True
            for m in [m for m in bpy.data.materials if m not in materials_before and _real_users(m) == 0]:
                bpy.data.materials.remove(m)
                removed = True
            if not removed:
                break


# ---------------------------------------------------------------------------
# When it runs
# ---------------------------------------------------------------------------

def is_ps1_group(ng):
    """A node group this add-on or its libraries made (each carries a ps1_ or prototype_ marker)."""
    return ng is not None and (ng.name.startswith('PS1') or any(k.startswith(('ps1_', 'prototype_')) for k in ng.keys()))


UI_52 = 'ps1_ui_52'      # the object has had tidy_ui once: what the user changes after that stays


def tidy_ui(report=None):
    """Blender 5.2 interface settings on pieces made before them, or appended from a library: no Manage panel on a
    PS1 modifier, water click-through. Each object is tidied once, so a setting the user changes afterwards stays."""
    from . import atlas_tiles, contract, ps1_modifier_ui
    # one look-up of owners and users for every piece (a fresh one a piece made this the square of the objects), and
    # each scene's settings written once at the end, as each piece's own bind did
    lookups, touched = atlas_tiles._Lookups(), {}
    for ob in bpy.data.objects:
        if ob.library is not None or ob.get(UI_52):
            continue
        mods = [m for m in ob.modifiers if m.type == 'NODES' and is_ps1_group(m.node_group)]
        water = ob.type in {'MESH', 'CURVE'} and contract.is_water_object(ob)
        if not (mods or water):
            continue
        for mod in mods:
            ps1_modifier_ui(mod, lookups, touched)
            if mod.node_group.name.startswith(core().PATH_GROUP):
                core().path_menu_expanded(mod.node_group)
        if water:
            contract.click_through(ob, True)
        ob[UI_52] = True
    for scene in touched:
        atlas_tiles.apply_settings(scene)


def _sync_atlas_tiles(_report):
    from . import atlas_tiles
    atlas_tiles.sync()


def _stages(library=True):
    """(name, step(report)) for each part of a refresh, in order. Each runs on its own (refresh)."""
    stages = [('script-built groups', refresh_scripted)]
    if library:
        stages += [('live-node library', lambda report: refresh_library(report)),
                   ('molten crater library', lambda report: refresh_library(report, MOLTEN_LIBRARY, MOLTEN_GROUPS)),
                   ('setpiece library', lambda report: refresh_library(report, SETPIECE_LIBRARY, SETPIECE_GROUPS))]
    stages += [('interface settings', tidy_ui), ('atlas tiles', _sync_atlas_tiles)]
    return stages


def refresh(library=True):
    """Bring every live piece in the open file up to date. Returns [(group, what happened)].

    Each stage has its own guard: one that fails is reported and the rest still run."""
    report = []
    for name, step in _stages(library):
        try:
            step(report)
        except Exception as error:      # never stop a file from opening, nor skip the other stages
            report.append(('refresh', f'{name} stopped: {error}'))
    last_report[:] = report
    if report:
        print('PS1 Level Tools · live pieces brought up to date:')
        for name, what in report:
            print(f'  {name}: {what}')
    return report


_seen_groups = [0]


@persistent
def _on_file_load(*_args):
    refresh()
    _seen_groups[0] = len(bpy.data.node_groups)


def _refresh_open_file():
    refresh()
    _seen_groups[0] = len(bpy.data.node_groups)
    return None


def _refresh_later():
    refresh()
    _seen_groups[0] = len(bpy.data.node_groups)
    return None


@persistent
def _on_depsgraph(*_args):
    # Something appended (an asset dragged in, a saved Finder piece): check it once things settle.
    # Data must not change while the depsgraph is evaluating, so the work happens in a timer.
    try:
        count = len(bpy.data.node_groups)
    except Exception:
        return
    if count != _seen_groups[0]:
        _seen_groups[0] = count
        if not bpy.app.timers.is_registered(_refresh_later):
            bpy.app.timers.register(_refresh_later, first_interval=0.2)


def register():
    if _on_file_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_file_load)
    if _on_depsgraph not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph)
    if not bpy.app.timers.is_registered(_refresh_open_file):
        bpy.app.timers.register(_refresh_open_file, first_interval=0.5)


def unregister():
    if _on_file_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_file_load)
    if _on_depsgraph in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph)
    for timer in (_refresh_open_file, _refresh_later):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
