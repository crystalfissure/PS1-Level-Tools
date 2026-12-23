# SPDX-License-Identifier: GPL-3.0-or-later
"""Selection and sidebar helpers for the shipped native assets; no geometry generation."""


# The two court presets deliberately share colossus_court. Identify by saved metadata,
# never by an object or node-group name: users can rename or duplicate either.
ASSET_TYPES = {
    'cliff_walk': 'CURVE', 'terraced_island': 'MESH', 'arch_arcade': 'CURVE',
    'stepping_stones': 'CURVE', 'waterfall': 'CURVE', 'cave_mouth': 'MESH',
    'live_tower': 'MESH', 'live_pedestal': 'MESH',
    'boundary_court': 'MESH', 'colossus_court': 'MESH', 'stepped_walk': 'CURVE',
    'revolve_profile': 'CURVE', 'stair_flight': 'CURVE', 'battlement': 'CURVE', 'live_cave': 'CURVE', 'live_tunnel': 'CURVE',
    'live_drop_cave': 'CURVE', 'live_room': 'CURVE',
    'fence': 'CURVE', 'section_loft': 'CURVE',
    # live_assets/PS1_Setpiece_Nodes.blend (tools/build_setpiece_node_assets.py): mesh hosts edited in Edit Mode
    'haunted_towers_room_islands': 'MESH', 'haunted_towers_floating_island': 'MESH', 'crystal_cluster': 'MESH',
    'radial_pavilion': 'MESH', 'molten_variable_cave': 'CURVE', 'crater_volcano': 'MESH',
}
# The node-group marker of each setpiece asset (the older assets are matched below).
SETPIECE_MARKERS = {'haunted_towers_room_islands': 'ps1_haunted_room_islands',
                    'haunted_towers_floating_island': 'ps1_haunted_floating_island',
                    'crystal_cluster': 'ps1_crystal_cluster',
                    'radial_pavilion': 'ps1_molten_pavilion', 'molten_variable_cave': 'ps1_molten_cave',
                    'crater_volcano': 'ps1_molten_volcano'}
SETPIECE_HINTS = {
    'radial_pavilion': ('Opening Count repeats the arch bays around the centre.',
                        'Shape the piers, arch rise and crown with the live controls.'),
    'molten_variable_cave': ('Tab edits the dry-floor guide; G moves its points.',
                            'Chamber width, height, shell and lava crossings are independent.'),
    'crater_volcano': ('Shape the crater, rim and spillway with the live controls.',
                       'Rock and Lava are independent outputs; Auto Density off keeps manual cuts.'),
    'haunted_towers_room_islands': ('Tab: edit the plan. Vertices are rooms, edges are paths;',
                                    'E grows a path and room. The "Dome" vertex group domes a room.'),
    'haunted_towers_floating_island': ('Tab: draw a closed edge loop for your own outline;',
                                       'with no edges the built-in lobed outline is used.'),
    'crystal_cluster': ('Tab to place one cluster per vertex.',
                        'Auto Spacing separates crowded shafts within a cluster.',
                        'Enable Crystal Gradient for Base Shade and Tip Glow.'),
}


def asset_id(ob):
    value = ob.get('ps1_live_asset') if ob is not None else None
    return value if isinstance(value, str) and value in ASSET_TYPES else None


def modifier(ob):
    """A genuine native asset modifier, including one currently disabled in the viewport."""
    kind = asset_id(ob)
    if not kind or ob.type != ASSET_TYPES[kind]:
        return None
    marker = (SETPIECE_MARKERS[kind] if kind in SETPIECE_MARKERS else
              'ps1_live_prop' if kind in {'live_tower', 'live_pedestal'} else
              'prototype_live_stepped_walk' if kind == 'stepped_walk' else
              'ps1_live_revolve' if kind == 'revolve_profile' else
              'ps1_section_loft' if kind == 'section_loft' else
              'ps1_live_stairs' if kind == 'stair_flight' else
              'ps1_live_battlement' if kind == 'battlement' else
              'ps1_live_cave' if kind == 'live_cave' else
              'ps1_live_tunnel' if kind == 'live_tunnel' else
              'ps1_live_drop_cave' if kind == 'live_drop_cave' else
              'ps1_live_room' if kind == 'live_room' else
              'ps1_live_fence' if kind == 'fence' else 'ps1_live_architecture')
    return next((m for m in ob.modifiers if m.type == 'NODES' and m.node_group is not None
                 and m.node_group.get(marker)), None)


def input_sockets(mod):
    """Use the modifier's actual interface and values, without a second set of settings."""
    return [socket for socket in mod.node_group.interface.items_tree
            if socket.item_type == 'SOCKET' and socket.in_out == 'INPUT'
            and socket.socket_type != 'NodeSocketGeometry'
            and not socket.hide_in_modifier]


def draw_handle_toggle(layout, ob, context):
    """The Show Drag Handles switch, for pieces that have handles."""
    from . import live_handles
    import sys
    prefs = sys.modules[__package__].preferences(context)
    if prefs is not None and live_handles.handles_for(ob):
        layout.prop(prefs, 'show_drag_handles', icon='EMPTY_SINGLE_ARROW')


def _draw_point_size(layout, ob):
    """A Live Cave's or Tunnel's guide in Edit Mode: the cave's size at the selected guide point and the buttons that
    set it (the points' arrows in the viewport drag it)."""
    from . import live_handles as LH
    box = layout.box()
    targets = LH.guide_point_targets(ob)
    if not targets:
        box.label(text='Select a guide point (not the first) to size the', icon='INFO')
        box.label(text='cave there; out of Edit Mode every point has arrows.')
        return
    m = LH.measure_point(ob, LH.evaluated_coords(ob), *targets[0])
    if m is not None:
        width, height = (m['left_ext'] + m['right_ext']) / m['tile'], (m['top'] - m['floor']) / m['tile']
        more = f' (+{len(targets) - 1} more)' if len(targets) > 1 else ''
        box.label(text=f'At the point: {width:.2f} x {height:.2f} tiles{more}', icon='ARROW_LEFTRIGHT')
    box.label(text='Drag arrows or use Alt+S to size both axes.')
    box.label(text='Ctrl+T Tilt changes width only; Reset clears it.')
    row = box.row(align=True)
    row.operator('ps1.live_cave_point_size', icon='FULLSCREEN_ENTER')
    row.operator('ps1.live_cave_point_size', text='Reset', icon='LOOP_BACK').reset = True


def draw_controls(layout, ob, context):
    from . import gn_draw
    from .planner import _wrapped_labels
    mod = modifier(ob)
    if mod is None:
        return
    editing = context.mode in {'EDIT_CURVE', 'EDIT_MESH'}
    visible = mod.show_viewport and (not editing or mod.show_in_editmode)
    layout.label(text='Live: changes update immediately' if visible else 'Live preview is disabled',
                 icon='CHECKMARK' if visible else 'HIDE_ON')
    visibility = layout.row(align=True)
    visibility.prop(mod, 'show_viewport', text='Preview')
    visibility.prop(mod, 'show_in_editmode', text='While Editing')
    draw_handle_toggle(layout, ob, context)
    if asset_id(ob) == 'revolve_profile':
        layout.label(text='Tab: edit the profile. X = radius, Z = height.')
        layout.label(text='Draw it bottom to top; E adds a ring.')
    elif asset_id(ob) == 'colossus_court' and any(s.name == 'Panel Columns' for s in input_sockets(mod)):
        layout.label(text='Wall Panels sets the length of the enclosure.')
        layout.label(text='Panel Columns 0 fits the width automatically.')
        layout.label(text='Try 2 to split each side in half.')
    elif asset_id(ob) == 'arch_arcade' and any(s.name == 'Compact Deck' for s in input_sockets(mod)):
        from .live_from_edges import _get
        if _get(mod, 'Simple Viaduct', False) and _get(mod, 'Deck', False):
            layout.label(text='Pier Count sets the number of supports.')
            layout.label(text='Pier Fraction controls their width.')
            layout.label(text='Arch Rise shapes the flared shoulders.')
        else:
            layout.label(text='Arch Segments shapes each opening.')
            layout.label(text='Compact Deck uses fewer rows above the arches.')
        if _get(mod, 'Auto Across', False):
            layout.label(text='Turn off Auto Across for manual Quads Across.')
        layout.label(text='Check the outside edge after bending the guide.')
    elif asset_id(ob) == 'stepping_stones':
        layout.label(text='Tab edits the route. Coverage changes stone length.')
        if any(s.name == 'Start Reach (tiles)' for s in input_sockets(mod)):
            layout.label(text='Start and End Reach limit the end stones.')
            layout.label(text='Zero follows Coverage. Recheck after moving the guide.')
    elif ob.get('ps1_slope_landing') and asset_id(ob) in {'stair_flight', 'stepped_walk'}:
        layout.label(text='Fitted to the original slope.', icon='INFO')
        layout.label(text='Bake and Join seats the foot on the ground.')
        layout.label(text='Recheck after editing the guide or floor.')
    elif asset_id(ob) == 'stair_flight':
        layout.label(text='Tab: edit guide. G on its far end sets the climb;')
        layout.label(text='the steps refit at the Rise (top riser takes the rest).')
    elif asset_id(ob) == 'battlement':
        layout.label(text='Tab: edit guide; E extends it. Whole merlons and')
        layout.label(text='crenels in tiles; the ends take the remainder.')
    elif asset_id(ob) == 'live_cave':
        layout.label(text='Tab: edit guide; E extends it, Alt+S sizes the cave')
        layout.label(text='at a point. The closed spline is the opening: leave it.')
        if context.mode == 'EDIT_CURVE':
            _draw_point_size(layout, ob)
        else:
            layout.operator('ps1.live_cave_branch', icon='CURVE_PATH')
    elif asset_id(ob) == 'live_drop_cave':
        layout.label(text='The closed spline is the hole\'s outline: leave it.')
        layout.label(text='Sides, Rim, Depth and Chamber shape the cave.')
    elif asset_id(ob) == 'live_room':
        layout.label(text='Tab: edit plan. G: move a corner.')
        if (ob.get('ps1_live_template') or ob.get('ps1_room_preset')) in {'COURTYARD', 'SPLIT_ROUTE'}:
            layout.label(text='Routes needs a level grid and Flat ceiling.')
            layout.label(text='Use Floor on and Outer Skin off.')
        elif any(s.name == 'Local Lintels' for s in input_sockets(mod)):
            layout.label(text='Local Lintels shortens thin doorway cuts.')
            layout.label(text='Grid follows bends and wall heights.')
    elif asset_id(ob) == 'section_loft':
        layout.label(text='Tab to edit each five-point section.')
        layout.label(text='Keep the first point on the deck edge.')
        layout.label(text='Move the last point to shape the foot.')
    elif asset_id(ob) == 'fence':
        layout.label(text='Tab: edit guide; E extends it. Every corner')
        layout.label(text='gets a post; posts follow the guide height.')
    elif asset_id(ob) == 'live_tunnel':
        layout.label(text='Tab: edit guide; Alt+S sizes it at a point. Keep')
        layout.label(text='its ends: the closed splines are the openings.')
        if context.mode == 'EDIT_CURVE':
            _draw_point_size(layout, ob)
    elif asset_id(ob) == 'boundary_court':
        from . import gn_get
        tower = next((s for s in input_sockets(mod) if s.name == 'Corner Towers'), None)
        if mod.node_group.get('ps1_welded_court'):
            layout.label(text='Towers share the wall and platform edges.')
            layout.label(text='Small courts space the towers farther apart.')
            if mod.node_group.get('ps1_court_inlay'):
                layout.label(text='Simple Towers uses six sides instead of ten.')
                layout.label(text='Floor → Centre Inlay adds a flat centrepiece.')
        elif tower and gn_get(mod, tower.identifier):
            layout.label(text='Corner towers can cross the walls.', icon='INFO')
            layout.label(text='Turn off Corner Towers and recheck.')
        else:
            layout.label(text='Wall Panels sets the opening size.')
    elif asset_id(ob) in SETPIECE_HINTS:
        for line in SETPIECE_HINTS[asset_id(ob)]:
            layout.label(text=line)
    elif ob.type == 'CURVE':
        layout.label(text='Tab: edit guide. G: move points.')
    else:
        layout.label(text='Use these controls to shape the asset.')
    from .live_from_edges import draw_join
    draw_join(layout, ob)
    if asset_id(ob) in {'stair_flight', 'cliff_walk', 'stepped_walk'}:
        layout.operator('ps1.fit_route_bends', icon='CURVE_BEZCURVE')
    if asset_id(ob) in {'crystal_cluster', 'haunted_towers_floating_island'} and not editing:
        layout.operator('ps1.fit_piece_clearance', icon='MODIFIER')
    from . import live_templates
    live_templates.draw(layout, ob)
    from . import live_cave
    live_cave.draw_entrance(layout, ob)
    live_cave.draw_arrows(layout, ob)
    from . import gn_shown
    controls = layout.column(align=True)
    controls.enabled = ob.is_editable
    section = ''
    for socket in input_sockets(mod):
        # The modifier groups a script-built group's inputs into panels; the same sections head the list here. An
        # input Blender hides draws nothing and starts no section; gn_draw greys out one the settings leave unused.
        # A panel's toggle (Blender 5.2) is its section's heading: a check box with the panel's name, as the
        # modifier's panel header shows it; the settings under it grey out while it is off.
        if gn_shown(mod, socket.identifier):
            title = socket.parent.name if socket.parent is not None else ''
            if title and title != section:
                if section:
                    controls.separator()
                if not getattr(socket, 'is_panel_toggle', False):
                    controls.label(text=title)
            section = title
        gn_draw(controls, mod, socket.identifier, section if getattr(socket, 'is_panel_toggle', False) else socket.name)
    _wrapped_labels(layout, 'Shift+D: copy the guide and controls. UV / Tint are generated by the nodes. For hand edits, convert a duplicate to Mesh. See the Tutorial for copying and finishing.')
