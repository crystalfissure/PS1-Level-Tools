# SPDX-License-Identifier: GPL-3.0-or-later
"""Geometry Nodes helpers: the node builder (_NB), group interface panels and inputs, reading and setting a modifier's
inputs, and drawing them in the sidebar."""
import bpy
from .package import core


def _set_menu_or_prop(node, socket_name, socket_value, prop_name, prop_value):
    """Set a node's mode through its Menu socket, or through the node property when the node has no such socket."""
    s = node.inputs.get(socket_name)
    if s is not None and s.bl_idname == 'NodeSocketMenu':
        s.default_value = socket_value
    elif prop_name and hasattr(node, prop_name):
        setattr(node, prop_name, prop_value)


def _named_socket(sockets, name, node):
    """A node's socket by name. Positions change between Blender versions (5.2 put a Selection socket in front
    of Capture Attribute's values), names do not; a missing name stops the build instead of wiring the wrong socket."""
    sock = sockets.get(name)
    if sock is None:
        raise RuntimeError(f"PS1 Level Tools cannot build this node group in Blender {bpy.app.version_string}: "
                           f"{node.bl_idname} has no '{name}' socket")
    return sock


def _socket_by_identifier(sockets, identifier):
    """A socket by identifier, whether or not its node uses it in its current mode. A key (sockets['Value_001'])
    does not find a socket the mode leaves out, such as the second operand of Round or Floor. The build sets that
    operand all the same, so a group comes out as it always did."""
    for sock in sockets:
        if sock.identifier == identifier:
            return sock
    raise KeyError(f"no socket with the identifier '{identifier}'")


def _capture(b, loc, geometry, fields, label=None):
    """A Capture Attribute node on points, wired by socket name. fields: [(name, value socket)].
    Returns (geometry output, {name: captured output})."""
    n = b.node('GeometryNodeCaptureAttribute', loc, label=label, domain='POINT')
    for name, _field in fields:
        n.capture_items.new('FLOAT', name)
    b.feed(_named_socket(n.inputs, 'Geometry', n), geometry)
    for name, field in fields:
        b.feed(_named_socket(n.inputs, name, n), field)
    return _named_socket(n.outputs, 'Geometry', n), {name: _named_socket(n.outputs, name, n) for name, _f in fields}


def captures_wired(ng):
    """False for a node group whose Capture Attribute nodes were wired by position in Blender 5.2 or newer by an
    earlier version of this add-on: there the first value landed on the new Selection socket. Such a group is
    built again rather than reused."""
    for node in ng.nodes:
        if node.bl_idname == 'GeometryNodeCaptureAttribute':
            selection = node.inputs.get('Selection')
            if selection is not None and selection.is_linked:
                return False
    return True


def _english_items(node):
    """Blender names a new Repeat zone's first item in the interface language (Translate > New Data, which is on by
    default outside English): 'Geometrie' in German. The builders look sockets up by name, so it is given its English
    one. The other nodes' sockets keep their English names in every language."""
    if node.bl_idname == 'GeometryNodeRepeatOutput' and node.repeat_items[0].name != 'Geometry':
        node.repeat_items[0].name = 'Geometry'


class _NB:
    """Tiny node-building helper. Sockets are addressed by name or identifier, never by position."""

    def __init__(self, ng):
        self.ng = ng

    def node(self, kind, loc, label=None, **props):
        n = self.ng.nodes.new(kind)
        _english_items(n)
        n.location = loc
        if label:
            n.label = label
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def feed(self, sock, val):
        if isinstance(val, bpy.types.NodeSocket):
            self.ng.links.new(val, sock)
        else:
            sock.default_value = val

    def math(self, op, a, b=0.0, loc=(0, 0)):
        n = self.node('ShaderNodeMath', loc, operation=op)
        self.feed(n.inputs['Value'], a)
        self.feed(_socket_by_identifier(n.inputs, 'Value_001'), b)     # the second operand, also where there is none
        return n.outputs['Value']

    def vmath(self, op, a, b=None, loc=(0, 0)):
        n = self.node('ShaderNodeVectorMath', loc, operation=op)
        self.feed(n.inputs['Vector'], a)
        if b is not None:
            self.feed(_socket_by_identifier(n.inputs, 'Vector_001'), b)     # both vectors are called 'Vector'
        return _socket_by_identifier(n.outputs, 'Vector')    # the first output, even where the result is in 'Value'

    def xyz(self, x, y, z, loc):
        n = self.node('ShaderNodeCombineXYZ', loc)
        self.feed(n.inputs['X'], x)
        self.feed(n.inputs['Y'], y)
        self.feed(n.inputs['Z'], z)
        return n.outputs['Vector']

    def line(self, start, end, loc):
        n = self.node('GeometryNodeCurvePrimitiveLine', loc)
        self.feed(n.inputs['Start'], start)
        self.feed(n.inputs['End'], end)
        return n.outputs['Curve']

    def resample_count(self, curve, count, loc):
        n = self.node('GeometryNodeResampleCurve', loc)
        self.feed(n.inputs['Curve'], curve)
        _set_menu_or_prop(n, 'Mode', 'Count', 'mode', 'COUNT')
        self.feed(n.inputs['Count'], count)
        return n.outputs['Curve']

    def join(self, sockets, loc):
        n = self.node('GeometryNodeJoinGeometry', loc)
        for s in reversed(sockets):
            self.ng.links.new(s, n.inputs['Geometry'])
        return n.outputs['Geometry']


def _iface_panel(ng, title, description="", closed=False):
    """A collapsible section of a node group's inputs, as the modifier shows it.

    The inputs made after it with parent=<the panel> go inside. Panel items are contiguous in the interface, so a
    group is built one panel at a time, in the order they are to appear."""
    return ng.interface.new_panel(title, description=description, default_closed=closed)


def _iface_table(ng, sockets, panels, toggles=()):
    """Make a script-built group's inputs, grouped into panels, from a table.

    sockets: rows of (name, socket type, default, min, max, description); a row with no min leaves the range alone.
    panels: rows of (title, description, starts closed, (input names, in the order they are to appear)).
    toggles: Boolean inputs that switch their panel's part on and off. Each must be the first input of a panel with its
    own name (Blender renames a toggle to its panel); it becomes the check box in the panel's header (Blender 5.2),
    and the panel's other inputs are the part's settings.
    Every input must be in exactly one panel, or the build stops: an input left out of the table would otherwise
    silently sit outside every panel. Inputs are addressed by name everywhere, never by identifier or position."""
    rows = {row[0]: row for row in sockets}
    named = [name for _title, _desc, _closed, names in panels for name in names]
    if len(named) != len(set(named)) or set(named) != set(rows) or len(rows) != len(sockets):
        raise RuntimeError('PS1 Level Tools: the panels and the inputs of a node group do not match: '
                           f'{sorted(set(rows) ^ set(named))}')
    for title, description, closed, names in panels:
        panel = _iface_panel(ng, title, description, closed)
        for name in names:
            _name, socket_type, default, lo, hi, desc = rows[name]
            s = ng.interface.new_socket(name, in_out='INPUT', socket_type=socket_type, parent=panel)
            if default is not None:
                s.default_value = default
            if lo is not None:
                s.min_value, s.max_value = lo, hi
            s.description = desc
            if name in toggles:
                # Blender names a toggle after its panel, and inputs are addressed by name: the panel carries the
                # toggle's name, so the input keeps its name and every saved value and lookup still finds it
                if names[0] != name or socket_type != 'NodeSocketBool' or title != name:
                    raise RuntimeError(f'PS1 Level Tools: {name} cannot switch panel {title}: a panel toggle is a '
                                       'Boolean, the first input of its panel, and the panel has its name')
                s.is_panel_toggle = True
    missing = set(toggles) - set(named)
    if missing:
        raise RuntimeError(f'PS1 Level Tools: panel toggles that are not inputs: {sorted(missing)}')


def _iface_input(ng, name, socket_type, default=None, mn=None, mx=None, desc="", parent=None):
    s = ng.interface.new_socket(name, in_out='INPUT', socket_type=socket_type, **({'parent': parent} if parent is not None else {}))
    if desc:
        s.description = desc
    if default is not None and hasattr(s, "default_value"):
        s.default_value = default
    if mn is not None and hasattr(s, "min_value"):
        s.min_value = mn
    if mx is not None and hasattr(s, "max_value"):
        s.max_value = mx
    return s


def _iface_identifier(ng, name):
    for item in ng.interface.items_tree:
        if getattr(item, "item_type", 'SOCKET') == 'SOCKET' and item.in_out == 'INPUT' and item.name == name:
            return item.identifier
    return None


def gn_inputs(mod):
    """The inputs of a Geometry Nodes modifier: real properties, one per node-group input
    (mod.properties.inputs.<identifier>.value). None for a modifier that is not a Geometry Nodes one."""
    return getattr(getattr(mod, 'properties', None), 'inputs', None)


def _gn_item(mod, ident):
    """The modifier's input `ident`; a modifier without that input is an error."""
    inputs = gn_inputs(mod)
    item = None if inputs is None else getattr(inputs, ident, None)
    if item is None:
        group = mod.node_group.name if getattr(mod, 'node_group', None) is not None else mod.name
        raise KeyError(f"'{group}' has no input {ident!r} (Blender {bpy.app.version_string})")
    return item


def gn_set(mod, ident, value):
    """Set one node-group input of a modifier."""
    _gn_item(mod, ident).value = value


def gn_get(mod, ident, default=None):
    """One node-group input of a modifier. A missing input raises KeyError (`default` is kept for older callers)."""
    return _gn_item(mod, ident).value


def gn_shown(mod, ident):
    """Whether the modifier holds input `ident` and Blender shows it. Blender hides an input that the current
    settings leave out entirely, such as one only a different menu item uses."""
    inputs = gn_inputs(mod)
    group = mod.node_group
    socket = next((s for s in group.interface.items_tree if s.item_type == 'SOCKET' and
                   s.in_out == 'INPUT' and s.identifier == ident), None) if group else None
    return (socket is not None and not socket.hide_in_modifier and inputs is not None and
            getattr(inputs, ident, None) is not None and mod.is_input_visible(ident))


def ps1_modifier_ui(mod, lookups=None, touched=None):
    """Blender 5.2: a PS1 piece's modifier shows no Manage panel (bake, named-attribute and output plumbing these
    pieces never use), and its group says so for modifiers added to it by hand. The group also gets the atlas tiles
    stage (atlas_tiles), so faces on the Atlas Material show one tile each. Returns the modifier. `lookups` and
    `touched`: a pass over many pieces (atlas_tiles.bind)."""
    mod.show_manage_panel = False
    if mod.node_group is not None:
        # An identical write also tags every modifier using the shared tree for evaluation.
        if mod.node_group.show_modifier_manage_panel:
            mod.node_group.show_modifier_manage_panel = False
        from . import atlas_tiles, node_cache
        atlas_tiles.bind(mod, lookups=lookups, touched=touched)    # one atlas tile per face, as a bake gives
        ident = _iface_identifier(mod.node_group, node_cache.NEUTRAL_INPUT)
        if ident is not None:
            neutral = 0.5 if bpy.context.scene.ps1_settings.encoding == 'PS1' else 1.0
            core().gn_set(mod, ident, (neutral, neutral, neutral, 1.0))
    return mod


def gn_draw(layout, mod, ident, text):
    """Draw one node-group input of a modifier, the way Blender's modifier panel does: nothing when the modifier
    does not hold it or Blender hides it, greyed out when the current settings leave it unused (a size for a part that
    is switched off, say). It can still be set while greyed out."""
    if not gn_shown(mod, ident):
        return
    row = layout.row(align=True)
    row.active = mod.is_input_used(ident)
    value = getattr(gn_inputs(mod), ident)
    if value.bl_rna.properties['value'].type == 'ENUM':
        row.use_property_split = True       # a menu's name gets two fifths of the row, not a clipped quarter
        row.use_property_decorate = False
    row.prop(value, 'value', text=text)
