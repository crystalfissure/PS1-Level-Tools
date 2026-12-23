# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Battlement: a crenellated wall along a guide curve, one open shell, the way the castle walls of Artisans,
Town Square, Dark Hollow, Lofty Castle and Haunted Towers are built.

- a front face, a back face, a walkway top between them, and above the walkway a run of merlons with crenels
  (gaps) between — merlon tops, crenel floors and the merlons' sides are all part of the one shell: rings at
  every merlon edge, nothing lying on anything, no T-junctions;
- the run starts and ends on a merlon; whole merlons and crenels in tiles, the remainder shared between the
  two end merlons (as a stair flight gives its remainder to the top riser), except an odd whole number of
  tiles, which the far end merlon takes whole so every merlon edge stays on a tile line;
- wall body one panel tall (Spyro walls are tall single panels about a tile wide; Courses splits it when
  a texture needs another repeat), one quad front to back across the top;
- no underside, no caps unless asked (Start Cap / End Cap): a wall standing on ground or against a tower
  is open there, and Bake and Join seats its foot on the floor;
- Offset moves the wall sideways off its guide: started from a ledge edge run it is set so the outer face
  stands flush with the ledge and the wall is on the land.
- corners (version 2): each corner of the guide is a ring of its own, the sides mitred so both legs keep their
  thickness, and a merlon or crenel edge that would fall inside the turn is moved out a quarter tile past it (the
  merlon or crenel round the corner grows). Version 1 read the sideways direction from the curve's tangent, which on
  a polyline guide turns all along each straight leg, so a wall round a corner twisted and cut across it.
- closed loops (version 5): laid out side by side, corner to corner, each side like an open run, so every corner and
  the seam get the same corner merlon; a loop with no corner has one merlon across its seam. Caps never close a loop.
- Corner Towers (version 5, off by default): a small square tower on each square corner (a turn within about 10
  degrees of a right angle) and on both ends of an open run, centred on the wall's own corner: four sides open at the
  foot, its roof Tower Rise above the wall's merlon tops, a merlon on each of its corners with crenels as wide as the
  wall between them. The wall ends on the tower's faces and welds round a hole in each, so wall and towers are one
  shell with nothing hidden. A tower on an open end stands half its width past the end of the guide.

Sizes are tile defaults (merlon 1, crenel 1, 0.5 high; wall 3 tall, 1 thick), not measurements: no merlon
has been measured on the level dump yet; when one is, these are the presets to update.

The node group is built by script on demand, like the Stair Flight, so a saved file keeps working without
the add-on; the live refresh carries files forward when the group's VERSION changes."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty
from mathutils import Vector

from . import contract
from . import node_cache
from .live_revolve import _NB
from .package import core

VERSION = 10      # 10: Merlons off keeps a station every tile (it made one segment a side, a quad the side's length); 9: a merlon or crenel edge moved out of one corner's reach into another's goes (a wall folded on a leg shorter than its corners' reaches, a 1-tile jog under a thick wall), and two corner towers nearer than a tower's width go (they stood in each other); 7: Top Role and Wall Role (Roles panel: their defaults are the roles before, so nothing changes until they are set); 6: Merlons and Corner Towers are the check boxes in their panels' headers (Blender 5.2 panel toggles; no input or value changed), and the settings under them grey out while they are off (no mesh changes); 5: a closed loop lays its merlons out side by side (a corner merlon at every corner, no wedges at the seam), caps never close a loop; Corner Towers (off: open runs unchanged); 4: the inputs are grouped into panels (no input or value changed); 3: an odd whole-tile remainder goes to the far end merlon; 2: corners are stations, mitred
GROUP = 'PS1 Live · Battlement'
MARKER = 'ps1_live_battlement'
ASSET_ID = 'battlement'
KIND = 'BATTLEMENT'

SOCKETS = (
    # name, type, default, lo, hi, description
    ('Wall Height (tiles)', 'NodeSocketFloat', 3.0, 0.0, 40.0, 'Ground to the walkway top. 0: no wall, the merlons '
                                                               'stand on the ground as posts (a palisade)'),
    ('Thickness (tiles)', 'NodeSocketFloat', 1.0, 0.1, 10.0, 'Front face to back face'),
    ('Merlon Length (tiles)', 'NodeSocketFloat', 1.0, 0.1, 20.0, 'Along the wall. The run starts and ends on a '
                                                                 'merlon; the remainder goes to the two end merlons '
                                                                 '(an odd whole tile to the far one)'),
    ('Crenel Length (tiles)', 'NodeSocketFloat', 1.0, 0.1, 20.0, 'The gap between merlons, along the wall. 0.1 and '
                                                                 'Merlons off give a plain wall'),
    ('Merlon Height (tiles)', 'NodeSocketFloat', 0.5, 0.05, 10.0, 'How far the merlons stand above the walkway'),
    ('Merlons', 'NodeSocketBool', True, None, None, 'Off: a plain wall with a flat top'),
    ('Courses', 'NodeSocketInt', 1, 1, 12, 'Rows up the wall body. The originals use one tall panel; more only '
                                           'when a texture needs another repeat'),
    ('Offset (tiles)', 'NodeSocketFloat', 0.0, -20.0, 20.0, "Move the wall sideways off its guide: positive is "
                                                            "left of the drawing direction. From a ledge edge run "
                                                            "it is half the thickness, so the outer face is flush "
                                                            "with the ledge"),
    ('Start Cap', 'NodeSocketBool', False, None, None, 'Close the start end. Off where the wall meets a tower or '
                                                       'runs into a cliff'),
    ('End Cap', 'NodeSocketBool', False, None, None, 'Close the far end'),
    ('Corner Towers', 'NodeSocketBool', False, None, None, 'A small square tower at each square corner of the wall and '
                                                           'at both ends of an open run, welded to the wall, a little '
                                                           'taller, with a merlon at each of its corners'),
    ('Tower Width (tiles)', 'NodeSocketFloat', 2.0, 0.5, 20.0, 'Side of the square tower. Its crenels are as wide as '
                                                               'the wall is thick, in line with the walkway'),
    ('Tower Rise (tiles)', 'NodeSocketFloat', 1.0, 0.25, 20.0, "How far the tower's roof stands above the wall's "
                                                               "merlon tops (its own merlons are as high as the wall's)"),
    ('Top Role', 'NodeSocketInt', contract.ROLES.index('paving'), 0, len(contract.ROLES) - 1,
     'Surface role of the faces facing up: the walkway and the merlon and tower tops'),
    ('Wall Role', 'NodeSocketInt', contract.ROLES.index('rock'), 0, len(contract.ROLES) - 1,
     'Surface role of the wall\'s faces, the merlons\' sides and the towers\' walls'),
    ('Tint', 'NodeSocketColor', (0.5, 0.5, 0.5, 1.0), None, None, 'Base vertex colour (0.5 grey is neutral in PS1 encoding)'),
    ('Shade Sides', 'NodeSocketFloat', 0.85, 0.0, 1.0, 'Tint multiplier for the faces that are not tops'),
    ('Tile Size', 'NodeSocketFloat', 2.048, 0.001, 2048.0, 'Scene units per tile'),
    ('Material', 'NodeSocketMaterial', None, None, None, ''),
)
# The modifier shows the inputs in these panels (title, hint, starts closed, inputs in the order shown).
PANELS = (
    ('Wall', 'The wall body: how tall and thick it is, how many rows up it, and where it stands on the guide', False,
     ('Wall Height (tiles)', 'Thickness (tiles)', 'Courses', 'Offset (tiles)')),
    ('Merlons', 'The raised blocks along the top and the gaps between them. Off: a plain wall with a flat top', False,
     ('Merlons', 'Merlon Length (tiles)', 'Crenel Length (tiles)', 'Merlon Height (tiles)')),
    ('Ends', 'Close the wall at its start and its far end', False,
     ('Start Cap', 'End Cap')),
    ('Roles', 'The surface role each kind of face gets: ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES)),
     True, ('Top Role', 'Wall Role')),
    ('Surface', 'Vertex colour, shading, tile size and material', True,
     ('Tint', 'Shade Sides', 'Tile Size', 'Material')),
    # added in version 5, last so that every older input keeps its identifier and the new ones take fresh ones (the
    # refresh carries values by name; a new input on an old input's identifier would inherit that input's value)
    ('Corner Towers', 'Square towers at the corners of the wall and the ends of a run', True,
     ('Corner Towers', 'Tower Width (tiles)', 'Tower Rise (tiles)')),
)
# Booleans shown as the check box in their panel's header (Blender 5.2): each switches its panel's part on and off
TOGGLES = ('Merlons', 'Corner Towers')


def make_group():
    """The current Battlement group, reused when the file already has it."""
    return node_cache.current(MARKER, VERSION, GROUP, _build, 'battlement_%d' % VERSION)


def _build(ng):
    ng[MARKER] = VERSION
    ng.is_modifier = True
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    core()._iface_table(ng, SOCKETS, PANELS, TOGGLES)

    b = _NB(ng)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode
    # socket in the middle of Transform Geometry and Merge by Distance). Three cases need a word: a Mix node keeps one
    # 'A', 'B', 'Factor' and 'Result' available for its data type, so those names are unambiguous; Vector Math names
    # its two vectors alike, so the second is 'Vector_001' (its identifier); and Set Shade Smooth's geometry socket is
    # called 'Mesh' in 5.2, but it keeps the identifier 'Geometry'.
    gi = b.node('NodeGroupInput', (-2600, 0)).outputs
    go = b.node('NodeGroupOutput', (2600, 0))
    m = b.math
    tile = gi['Tile Size']

    def pick(cond, yes, no, kind='FLOAT', loc=(0, 0)):
        n = b.node('GeometryNodeSwitch', loc, input_type=kind)
        b.feed(n.inputs['Switch'], cond)
        b.feed(n.inputs['True'], yes)
        b.feed(n.inputs['False'], no)
        return n.outputs['Output']

    # 1 · the plan of the guide (Z flattened) and its length
    plan = b.node('GeometryNodeTransform', (-2300, 400))
    b.feed(plan.inputs['Geometry'], gi['Geometry'])
    b.feed(plan.inputs['Scale'], (1.0, 1.0, 0.0))
    plan = plan.outputs['Geometry']
    length_node = b.node('GeometryNodeCurveLength', (-2300, 200))
    b.feed(length_node.inputs['Curve'], plan)
    L = m('MAXIMUM', length_node.outputs['Length'], m('MULTIPLY', tile, 0.01))
    # the base height: the guide's start height (the plan is flattened to z = 0, so the wall is level)
    start = b.node('GeometryNodeSampleCurve', (-2300, -200), mode='FACTOR', data_type='FLOAT')
    b.feed(start.inputs['Curves'], gi['Geometry'])
    b.feed(start.inputs['Factor'], 0.0)
    base_z = b.sep(start.outputs['Position'])['Z']

    # 2 · the segment layout: merlon, (crenel, merlon) × k, with the remainder shared by the end merlons
    # The settings under a panel toggle are read through a switch on it, so Blender sees them unused (greyed out)
    # while it is off, where they change nothing. Merlon Height also sizes the towers' merlons, so it is unused only
    # when Merlons and Corner Towers are both off.
    on = gi['Merlons']
    merlon = m('MULTIPLY', pick(on, gi['Merlon Length (tiles)'], 1.0), tile)
    crenel = m('MULTIPLY', pick(on, gi['Crenel Length (tiles)'], 1.0), tile)
    cycle = m('ADD', merlon, crenel)
    k = m('MAXIMUM', m('FLOOR', m('DIVIDE', m('SUBTRACT', L, merlon), cycle)), 0.0)
    # merlons off: the same 1-tile stations as 1-tile merlons and crenels (until 10, one segment the run's length:
    # a long wall of one quad a side, which the PS1 draws warped, and which Bake and Join cannot weld land to)
    S = m('ADD', m('MULTIPLY', k, 2.0), 1.0)                     # segments; S + 1 boundaries
    remainder = m('SUBTRACT', L, m('ADD', merlon, m('MULTIPLY', k, cycle)))
    # The remainder is shared by the two end merlons, unless it is a whole odd number of tiles: halved, it would put
    # every merlon edge on a half tile, between the land's vertices, and Bake and Join would cut the land under the
    # wall into triangles to weld them (eight tiles of 1-tile merlons and crenels). Then the far end merlon takes
    # all of it and every edge stays on a tile line.
    r_tiles = m('DIVIDE', remainder, tile)
    whole = m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', r_tiles, m('ROUND', r_tiles))), 1e-3)
    halves = m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', m('MULTIPLY', r_tiles, 0.5),
                                            m('ROUND', m('MULTIPLY', r_tiles, 0.5)))), 1e-3)
    one_end = m('MULTIPLY', whole, m('SUBTRACT', 1.0, halves))
    start_extra = pick(m('GREATER_THAN', one_end, 0.5), 0.0, m('MULTIPLY', remainder, 0.5))
    end_merlon = m('ADD', merlon, start_extra)                       # the first merlon (and the layout's offset)
    last_merlon = m('ADD', merlon, m('SUBTRACT', remainder, start_extra))

    def boundary_x(j):
        """Distance along the guide of boundary j (0..S): x_0 = 0, x_S = L."""
        jm = m('SUBTRACT', j, 1.0)
        pairs = m('FLOOR', m('DIVIDE', jm, 2.0))
        odd = m('MODULO', jm, 2.0)
        x = m('ADD', end_merlon, m('ADD', m('MULTIPLY', pairs, cycle), m('MULTIPLY', odd, crenel)))
        x = pick(m('LESS_THAN', j, 0.5), 0.0, x)
        return pick(m('GREATER_THAN', j, m('SUBTRACT', S, 0.5)), L, x)

    h = m('MULTIPLY', gi['Wall Height (tiles)'], tile)
    mh = m('MULTIPLY', pick(on, gi['Merlon Height (tiles)'], pick(gi['Corner Towers'], gi['Merlon Height (tiles)'], 0.5)),
           tile)
    half = m('MULTIPLY', m('MULTIPLY', gi['Thickness (tiles)'], tile), 0.5)
    offset = m('MULTIPLY', gi['Offset (tiles)'], tile)
    courses = m('MAXIMUM', gi['Courses'], 1.0)

    def vec(op, a, c=None, loc=(0, 0)):
        n = b.node('ShaderNodeVectorMath', loc, operation=op)
        b.feed(n.inputs['Vector'], a)
        if c is not None:
            b.feed(n.inputs['Scale'] if op == 'SCALE' else n.inputs['Vector_001'], c)
        return n.outputs['Value'] if op in ('DOT_PRODUCT', 'LENGTH', 'DISTANCE') else n.outputs['Vector']

    # Sides from the guide's own segments. A guide drawn as a polyline (vector handles) evaluates each straight
    # segment as one span, and Sample Curve's tangent then turns linearly along the whole span towards the corner,
    # so the wall twisted on every leg (version 1). Each station reads the way in and the way out from points a
    # hair either side of it instead: exact on a straight leg, and at a corner the side is mitred along the
    # bisector, the same distance from both legs. On a closed guide the hair wraps round the start.
    delta = m('MULTIPLY', tile, 1e-2)
    is_cyclic = b.node('GeometryNodeSampleIndex', (-2300, -500), data_type='BOOLEAN', domain='CURVE')
    b.feed(is_cyclic.inputs['Geometry'], plan)
    b.feed(is_cyclic.inputs['Value'], b.node('GeometryNodeInputSplineCyclic', (-2500, -500)).outputs['Cyclic'])
    b.feed(is_cyclic.inputs['Index'], 0)
    cyc = is_cyclic.outputs['Value']

    def point_at(x, loc):
        s = b.node('GeometryNodeSampleCurve', loc, mode='LENGTH', data_type='FLOAT')
        b.feed(s.inputs['Curves'], plan)
        b.feed(s.inputs['Length'], x)
        return s.outputs['Position']

    def wrap(x, loc):
        open_x = m('MINIMUM', m('MAXIMUM', x, 0.0), L, loc)
        return pick(cyc, m('MODULO', m('ADD', x, L, loc), L, loc), open_x, 'FLOAT', loc)

    def left_of(d, loc):
        return vec('NORMALIZE', vec('CROSS_PRODUCT', (0.0, 0.0, 1.0), d, loc=loc), loc=loc)

    def frame(x_along, loc):
        """Position on the plan at distance x_along, and the unit-from-both-legs sideways (left) vector there."""
        x = m('MINIMUM', m('MAXIMUM', x_along, 0.0), L, loc)
        p = point_at(x, loc)
        before = point_at(wrap(m('SUBTRACT', x, delta, loc), loc), loc)
        after = point_at(wrap(m('ADD', x, delta, loc), loc), loc)
        d_in, d_out = vec('SUBTRACT', p, before, loc=loc), vec('SUBTRACT', after, p, loc=loc)
        has_in = m('GREATER_THAN', vec('LENGTH', d_in, loc=loc), m('MULTIPLY', delta, 0.25, loc), loc)
        has_out = m('GREATER_THAN', vec('LENGTH', d_out, loc=loc), m('MULTIPLY', delta, 0.25, loc), loc)
        d_in, d_out = pick(has_in, d_in, d_out, 'VECTOR', loc), pick(has_out, d_out, d_in, 'VECTOR', loc)
        side_in, side_out = left_of(d_in, loc), left_of(d_out, loc)
        both = vec('ADD', side_in, side_out, loc=loc)
        bisector = pick(m('GREATER_THAN', vec('LENGTH', both, loc=loc), 0.5, loc), vec('NORMALIZE', both, loc=loc),
                        side_out, 'VECTOR', loc)
        mitre = m('DIVIDE', 1.0, m('MAXIMUM', vec('DOT_PRODUCT', bisector, side_out, loc=loc), 0.3, loc), loc)
        return p, vec('SCALE', bisector, mitre, loc=loc), d_in, d_out

    # 2b · the stations every part is built on: the merlon / crenel boundaries and, between them, each corner of the
    #      guide (a point where it turns), so a wall turns a corner on a ring of its own instead of cutting across
    #      it from the station before to the one after. Sorted along the guide; a corner on a boundary is one.
    length_field = b.node('GeometryNodeSplineParameter', (-2500, -1000)).outputs['Length']
    cap = b.node('GeometryNodeCaptureAttribute', (-2300, -1000), domain='POINT')
    cap.capture_items.new('FLOAT', 'Along')
    b.feed(cap.inputs['Geometry'], plan)
    b.feed(cap.inputs['Along'], length_field)
    poly = b.node('GeometryNodeCurveSplineType', (-2100, -1000), spline_type='POLY')
    b.feed(poly.inputs['Curve'], cap.outputs['Geometry'])
    cpts = b.node('GeometryNodeCurveToPoints', (-1900, -1000), mode='EVALUATED')
    b.feed(cpts.inputs['Curve'], poly.outputs['Curve'])
    along = cap.outputs['Along']
    _p, _side, c_in, c_out = frame(along, (-1900, -1200))
    turns = m('LESS_THAN', vec('DOT_PRODUCT', vec('NORMALIZE', c_in), vec('NORMALIZE', c_out)), 0.9999)
    inside = m('MULTIPLY', m('GREATER_THAN', along, m('MULTIPLY', delta, 2.0)),
               m('LESS_THAN', along, m('SUBTRACT', L, m('MULTIPLY', delta, 2.0))))
    drop = b.node('GeometryNodeDeleteGeometry', (-1700, -1000), domain='POINT', mode='ALL')
    b.feed(drop.inputs['Geometry'], cpts.outputs['Points'])
    b.feed(drop.inputs['Selection'], m('LESS_THAN', m('MULTIPLY', turns, inside), 0.5))
    corners = b.node('GeometryNodeSetPosition', (-1500, -1000))
    b.feed(corners.inputs['Geometry'], drop.outputs['Geometry'])
    b.feed(corners.inputs['Position'], b.xyz(along, 0.0, 0.0, (-1600, -1100)))
    # how far along the guide the inside of the turn reaches: half the wall (and the offset) times tan(turn / 2).
    # A boundary closer to the corner than that would put its inner point behind the corner's, folding the wall.
    cos_turn = m('MAXIMUM', vec('DOT_PRODUCT', vec('NORMALIZE', c_in), vec('NORMALIZE', c_out)), -0.8)
    reach = m('MULTIPLY', m('ADD', half, m('ABSOLUTE', offset)),
              m('SQRT', m('DIVIDE', m('SUBTRACT', 1.0, cos_turn), m('ADD', 1.0, cos_turn))))
    store = b.node('GeometryNodeStoreNamedAttribute', (-1400, -1000), data_type='FLOAT', domain='POINT')
    store.inputs['Name'].default_value = 'battlement_reach'
    b.feed(store.inputs['Geometry'], corners.outputs['Geometry'])
    b.feed(store.inputs['Value'], reach)
    corners = store
    # the merlon / crenel boundaries, an inner one that falls within a corner's reach (and a quarter tile) moved out
    # to there: the merlon or crenel round the corner grows, so its inner face keeps a quarter tile each side of the
    # corner, and a boundary on the corner itself stays on it
    index = b.node('GeometryNodeInputIndex', (-2500, -800)).outputs['Index']
    x_b = boundary_x(index)
    nearest = b.node('GeometryNodeSampleNearest', (-2300, -650), domain='POINT')
    b.feed(nearest.inputs['Geometry'], corners.outputs['Geometry'])
    b.feed(nearest.inputs['Sample Position'], b.xyz(x_b, 0.0, 0.0, (-2400, -650)))

    def corner_value(field, loc):
        n = b.node('GeometryNodeSampleIndex', loc, data_type='FLOAT', domain='POINT')
        b.feed(n.inputs['Geometry'], corners.outputs['Geometry'])
        b.feed(n.inputs['Value'], field)
        b.feed(n.inputs['Index'], nearest.outputs['Index'])
        return n.outputs['Value']
    c_x = corner_value(b.sep(b.node('GeometryNodeInputPosition', (-2400, -500)).outputs['Position'])['X'], (-2200, -500))
    reach_attr = b.node('GeometryNodeInputNamedAttribute', (-2400, -400), data_type='FLOAT')
    reach_attr.inputs['Name'].default_value = 'battlement_reach'
    c_reach = corner_value(reach_attr.outputs['Attribute'], (-2200, -400))
    inner_b = m('MULTIPLY', m('GREATER_THAN', index, 0.5), m('LESS_THAN', index, m('SUBTRACT', S, 0.5)))
    clear = m('ADD', c_reach, m('MULTIPLY', tile, 0.25))
    from_c = m('SUBTRACT', x_b, c_x)
    near_c = m('LESS_THAN', m('ABSOLUTE', from_c), clear)
    pushed = m('ADD', c_x, m('MULTIPLY', m('SIGN', from_c), clear))
    pts_a = b.node('GeometryNodePoints', (-2300, -800))
    b.feed(pts_a.inputs['Count'], m('ADD', S, 1.0))
    x_moved = pick(m('MULTIPLY', inner_b, near_c), pushed, x_b)
    b.feed(pts_a.inputs['Position'], b.xyz(x_moved, 0.0, 0.0, (-2100, -800)))
    # (version 9) where two corners are nearer than their reaches, a boundary moved out of one lands in the other's,
    # its inner point behind that corner's, and the wall folded on the short leg between them (a 1-tile jog under a
    # wall 1.25 thick). It goes: the spans either side keep their kinds (by where their middles fall in the layout),
    # so only the ring that folded goes.
    again = b.node('GeometryNodeSampleNearest', (-2300, -1300), domain='POINT')
    b.feed(again.inputs['Geometry'], corners.outputs['Geometry'])
    b.feed(again.inputs['Sample Position'], b.xyz(x_moved, 0.0, 0.0, (-2400, -1300)))

    def again_value(field, loc):
        n = b.node('GeometryNodeSampleIndex', loc, data_type='FLOAT', domain='POINT')
        b.feed(n.inputs['Geometry'], corners.outputs['Geometry'])
        b.feed(n.inputs['Value'], field)
        b.feed(n.inputs['Index'], again.outputs['Index'])
        return n.outputs['Value']
    a_x = again_value(b.sep(b.node('GeometryNodeInputPosition', (-2400, -1450)).outputs['Position'])['X'], (-2200, -1450))
    a_clear = m('ADD', again_value(reach_attr.outputs['Attribute'], (-2200, -1550)), m('MULTIPLY', tile, 0.25))
    caught = m('MULTIPLY', inner_b, m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', x_moved, a_x)),
                                     m('SUBTRACT', a_clear, m('MULTIPLY', tile, 1e-4))))
    kept_b = b.node('GeometryNodeDeleteGeometry', (-1900, -800), domain='POINT', mode='ALL')
    b.feed(kept_b.inputs['Geometry'], pts_a.outputs['Points'])
    b.feed(kept_b.inputs['Selection'], m('GREATER_THAN', caught, 0.5))
    both = b.node('GeometryNodeJoinGeometry', (-1300, -900))
    b.feed(both.inputs['Geometry'], kept_b.outputs['Geometry'])
    b.feed(both.inputs['Geometry'], corners.outputs['Geometry'])
    once = b.node('GeometryNodeMergeByDistance', (-1100, -900))
    b.feed(once.inputs['Geometry'], both.outputs['Geometry'])
    b.feed(once.inputs['Distance'], m('MULTIPLY', tile, 1e-4))
    order = b.node('GeometryNodeSortElements', (-900, -900), domain='POINT')
    b.feed(order.inputs['Geometry'], once.outputs['Geometry'])
    b.feed(order.inputs['Sort Weight'], b.sep(b.node('GeometryNodeInputPosition', (-1100, -1100)).outputs['Position'])['X'])
    run_stations = order.outputs['Geometry']          # an open run without towers: one layout from end to end (versions 3, 4)

    # 2c · version 5: a closed loop, or a wall with Corner Towers, is laid out side by side. The guide's nodes are its
    #      corners (and, on an open run, its two ends); each side between two nodes is laid out like an open run, so it
    #      starts and ends on a merlon and the two meet in one merlon round every corner, the same at every corner and
    #      at the seam. (Version 4 laid a loop out as one run from the seam, so its corners fell wherever the layout put
    #      them: merlon edges on the corner made wedge-shaped merlons and no two corners matched.) A loop with no corner
    #      at all (a round one) is one side whose two end merlons are one merlon across the seam. A tower node ends the
    #      sides at the tower's faces instead, and the stretch inside the tower is left out.
    towers_on = gi['Corner Towers']
    use_sides = m('MAXIMUM', cyc, towers_on)
    quarter = m('MULTIPLY', tile, 0.25)
    tower_w = m('MAXIMUM', m('MULTIPLY', pick(towers_on, gi['Tower Width (tiles)'], 2.0), tile), m('ADD', m('MULTIPLY', half, 2.0),
                                                                            m('MULTIPLY', tile, 0.25)))
    tower_half = m('MULTIPLY', tower_w, 0.5)

    def store(geo, name, value, kind='FLOAT', loc=(0, 0)):
        n = b.node('GeometryNodeStoreNamedAttribute', loc, data_type=kind, domain='POINT')
        n.inputs['Name'].default_value = name
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Value'], value)
        return n.outputs['Geometry']

    def named(name, kind='FLOAT', loc=(0, 0)):
        n = b.node('GeometryNodeInputNamedAttribute', loc, data_type=kind)
        n.inputs['Name'].default_value = name
        return n.outputs['Attribute']

    def sample_on(geo, field, index, kind='FLOAT', loc=(0, 0)):
        n = b.node('GeometryNodeSampleIndex', loc, data_type=kind, domain='POINT')
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Value'], field)
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']

    def count_of(geo, loc=(0, 0)):
        n = b.node('GeometryNodeAttributeDomainSize', loc, component='POINTCLOUD')
        b.feed(n.inputs['Geometry'], geo)
        return n.outputs['Point Count']

    sy = -3000                                # this block's rows in the editor
    n_in, n_out = vec('NORMALIZE', c_in, loc=(-1900, sy)), vec('NORMALIZE', c_out, loc=(-1900, sy - 100))
    square = m('MULTIPLY', turns, m('LESS_THAN', m('ABSOLUTE', vec('DOT_PRODUCT', n_in, n_out, loc=(-1800, sy))), 0.17))
    is_end = m('MULTIPLY', m('SUBTRACT', 1.0, inside), m('SUBTRACT', 1.0, cyc))
    node_keep = pick(cyc, turns, m('MAXIMUM', m('MULTIPLY', turns, inside), m('SUBTRACT', 1.0, inside)), 'FLOAT', (-1700, sy))
    has_tower = m('MULTIPLY', towers_on, m('MAXIMUM', square, is_end))
    # (version 9) two towers nearer than a tower's width and a gap (a jog shorter than a tower) stood in each other:
    # both go, and the wall turns those corners itself, as it does with no towers
    t_at = vec('ADD', _p, vec('SCALE', _side, offset, loc=(-1900, sy - 300)), loc=(-1800, sy - 300))
    t_near = b.node('GeometryNodeIndexOfNearest', (-1800, sy - 450))
    b.feed(t_near.inputs['Position'], t_at)
    b.feed(t_near.inputs['Group ID'], m('ROUND', has_tower, loc=(-1900, sy - 450)))
    t_other = b.node('GeometryNodeFieldAtIndex', (-1700, sy - 450), data_type='FLOAT_VECTOR', domain='POINT')
    b.feed(t_other.inputs['Index'], t_near.outputs['Index'])
    b.feed(t_other.inputs['Value'], t_at)
    t_d = vec('SUBTRACT', t_other.outputs['Value'], t_at, loc=(-1600, sy - 450))
    t_u = n_out                                                 # level: the plan's legs
    t_v = left_of(t_u, (-1400, sy - 600))
    t_far = m('MAXIMUM', m('ABSOLUTE', vec('DOT_PRODUCT', t_d, t_u, loc=(-1400, sy - 450)), loc=(-1300, sy - 450)),
              m('ABSOLUTE', vec('DOT_PRODUCT', t_d, t_v, loc=(-1400, sy - 500)), loc=(-1300, sy - 500)), loc=(-1200, sy - 450))
    t_clash = m('MULTIPLY', t_near.outputs['Has Neighbor'],
                m('LESS_THAN', t_far, m('ADD', tower_w, m('MULTIPLY', tile, 0.03)), loc=(-1100, sy - 450)), loc=(-1000, sy - 450))
    has_tower = m('MULTIPLY', has_tower, m('SUBTRACT', 1.0, t_clash), loc=(-900, sy - 450))
    nodes = cpts.outputs['Points']
    for name, value, kind in (('bt_a', along, 'FLOAT'), ('bt_tower', has_tower, 'FLOAT'),
                              ('bt_reach', m('MULTIPLY', reach, m('SUBTRACT', 1.0, has_tower)), 'FLOAT'),
                              ('bt_c', vec('ADD', _p, vec('SCALE', _side, offset)), 'FLOAT_VECTOR'),
                              ('bt_side', _side, 'FLOAT_VECTOR'), ('bt_din', n_in, 'FLOAT_VECTOR'),
                              ('bt_dout', n_out, 'FLOAT_VECTOR')):
        nodes = store(nodes, name, value, kind, (-1600, sy))
    keep_nodes = b.node('GeometryNodeDeleteGeometry', (-1500, sy), domain='POINT', mode='ALL')
    b.feed(keep_nodes.inputs['Geometry'], nodes)
    b.feed(keep_nodes.inputs['Selection'], m('LESS_THAN', node_keep, 0.5))
    real_nodes = keep_nodes.outputs['Geometry']
    n_real = count_of(real_nodes, (-1400, sy))
    seamless = m('LESS_THAN', n_real, 0.5)                      # a closed guide with no corner: one node at the seam
    lone = b.node('GeometryNodePoints', (-1400, sy - 200))
    b.feed(lone.inputs['Count'], 1)
    legs = b.node('GeometryNodeSwitch', (-1300, sy), input_type='GEOMETRY')
    b.feed(legs.inputs['Switch'], seamless)
    b.feed(legs.inputs['True'], lone.outputs['Points'])
    b.feed(legs.inputs['False'], real_nodes)
    legs = legs.outputs['Output']
    n_nodes = count_of(legs, (-1200, sy))
    node_i = b.node('GeometryNodeInputIndex', (-1200, sy - 200)).outputs['Index']
    a_node = named('bt_a', loc=(-1200, sy - 300))
    x0 = sample_on(legs, a_node, 0, loc=(-1100, sy - 300))      # a loop is laid out from its first corner
    next_i = m('MODULO', m('ADD', node_i, 1.0), n_nodes)
    final = m('GREATER_THAN', node_i, m('SUBTRACT', n_nodes, 1.5))
    u_node = m('SUBTRACT', a_node, x0)
    u_next = pick(final, L, m('SUBTRACT', sample_on(legs, a_node, next_i, loc=(-1000, sy - 300)), x0), 'FLOAT',
                  (-900, sy - 300))
    side_len = m('SUBTRACT', u_next, u_node)
    is_side = m('MAXIMUM', cyc, m('SUBTRACT', 1.0, final))       # an open run's last node starts no side
    tower_here = named('bt_tower', loc=(-1200, sy - 400))
    side_v, din_v, dout_v = (named(n, 'FLOAT_VECTOR', (-1200, sy - 500 - 50 * i))
                             for i, n in enumerate(('bt_side', 'bt_din', 'bt_dout')))
    # where the wall meets a tower face: half the tower from its centre, which the Offset moves along the side at a
    # corner (the tower stands on the wall's own corner, offset with it)
    trim_out = m('MULTIPLY', tower_here, m('ADD', tower_half, m('MULTIPLY', offset, vec('DOT_PRODUCT', side_v, dout_v))))
    trim_in = m('MULTIPLY', tower_here, m('SUBTRACT', tower_half, m('MULTIPLY', offset, vec('DOT_PRODUCT', side_v, din_v))))
    tower_next = sample_on(legs, tower_here, next_i, loc=(-1000, sy - 400))
    trim_e = sample_on(legs, trim_in, next_i, loc=(-1000, sy - 450))
    reach_node = named('bt_reach', loc=(-1200, sy - 700))

    def clear_of(r):
        return pick(m('GREATER_THAN', r, m('MULTIPLY', tile, 1e-4)), m('ADD', r, quarter), 0.0, 'FLOAT', (-900, sy - 700))
    clear_s = clear_of(reach_node)
    clear_e = clear_of(sample_on(legs, reach_node, next_i, loc=(-1000, sy - 700)))
    w0 = m('ADD', u_node, trim_out)
    wl = m('MAXIMUM', m('SUBTRACT', m('SUBTRACT', side_len, trim_out), trim_e), m('MULTIPLY', tile, 0.01))
    k_run = m('MAXIMUM', m('FLOOR', m('DIVIDE', m('SUBTRACT', wl, merlon), cycle)), 0.0)
    k_loop = m('MAXIMUM', m('FLOOR', m('DIVIDE', wl, cycle)), 0.0)
    k_side = pick(seamless, k_loop, k_run, 'FLOAT', (-800, sy))     # merlons off too: 1-tile stations (10)
    rem = m('SUBTRACT', wl, m('ADD', merlon, m('MULTIPLY', k_side, cycle)))
    rem_t = m('DIVIDE', rem, tile)
    whole_s = m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', rem_t, m('ROUND', rem_t))), 1e-3)
    halves_s = m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', m('MULTIPLY', rem_t, 0.5), m('ROUND', m('MULTIPLY', rem_t, 0.5)))), 1e-3)
    odd_s = m('MULTIPLY', m('MULTIPLY', whole_s, m('SUBTRACT', 1.0, halves_s)), m('SUBTRACT', 1.0, seamless))
    extra_s = pick(m('GREATER_THAN', odd_s, 0.5), 0.0, m('MULTIPLY', rem, 0.5), 'FLOAT', (-800, sy - 100))
    em_s = m('ADD', merlon, extra_s)
    lm_s = m('ADD', merlon, m('SUBTRACT', rem, extra_s))
    seg_count = m('ADD', m('MULTIPLY', k_side, 2.0), 1.0)
    # each side's stations from its start; its far end too when a tower takes the node there (the next side starts
    # on the tower's other face), otherwise the next side's start is that station
    amount = m('MULTIPLY', is_side, m('ADD', seg_count, tower_next))
    per_side = legs
    for name, value in (('bt_w0', w0), ('bt_wl', wl), ('bt_em', em_s), ('bt_lm', lm_s), ('bt_S', seg_count),
                        ('bt_cs', clear_s), ('bt_ce', clear_e), ('bt_hin', m('MAXIMUM', cyc, m('GREATER_THAN', node_i, 0.5))),
                        ('bt_hout', is_side)):
        per_side = store(per_side, name, value, 'FLOAT', (-700, sy))
    dup = b.node('GeometryNodeDuplicateElements', (-500, sy), domain='POINT')
    b.feed(dup.inputs['Geometry'], per_side)
    b.feed(dup.inputs['Amount'], m('ROUND', amount))
    j_d = dup.outputs['Duplicate Index']
    S_d, w0_d, wl_d, em_d = (named(n, loc=(-500, sy - 200 - 50 * i)) for i, n in enumerate(('bt_S', 'bt_w0', 'bt_wl', 'bt_em')))
    cs_d, ce_d = named('bt_cs', loc=(-500, sy - 400)), named('bt_ce', loc=(-500, sy - 450))
    jm_d = m('SUBTRACT', j_d, 1.0)
    bx = m('ADD', em_d, m('ADD', m('MULTIPLY', m('FLOOR', m('DIVIDE', jm_d, 2.0)), cycle),
                          m('MULTIPLY', m('MODULO', jm_d, 2.0), crenel)))
    at_far = m('GREATER_THAN', j_d, m('SUBTRACT', S_d, 0.5))
    bx = pick(m('LESS_THAN', j_d, 0.5), 0.0, pick(at_far, wl_d, bx, 'FLOAT', (-300, sy - 300)), 'FLOAT', (-200, sy - 300))
    # a merlon or crenel edge inside a (towerless) corner's reach moves out past it, as on an open run
    inner_d = m('MULTIPLY', m('GREATER_THAN', j_d, 0.5), m('SUBTRACT', 1.0, at_far))
    bx = pick(m('MULTIPLY', inner_d, m('LESS_THAN', bx, cs_d)), cs_d, bx, 'FLOAT', (-100, sy - 300))
    bx = pick(m('MULTIPLY', inner_d, m('LESS_THAN', m('SUBTRACT', wl_d, bx), ce_d)), m('SUBTRACT', wl_d, ce_d), bx,
              'FLOAT', (0, sy - 300))
    # (version 9) on a side shorter than its two corners' reaches, an edge moved out of one is in the other's: it goes
    # (the spans keep their kinds), as on an open run
    eps_d = m('MULTIPLY', tile, 1e-4)
    caught_d = m('MULTIPLY', inner_d, m('MAXIMUM', m('LESS_THAN', bx, m('SUBTRACT', cs_d, eps_d)),
                                         m('LESS_THAN', m('SUBTRACT', wl_d, bx), m('SUBTRACT', ce_d, eps_d))))
    kept_d = b.node('GeometryNodeDeleteGeometry', (0, sy + 200), domain='POINT', mode='ALL')
    b.feed(kept_d.inputs['Geometry'], dup.outputs['Geometry'])
    b.feed(kept_d.inputs['Selection'], m('GREATER_THAN', caught_d, 0.5))
    side_pts = b.node('GeometryNodeSetPosition', (100, sy))
    b.feed(side_pts.inputs['Geometry'], kept_d.outputs['Geometry'])
    b.feed(side_pts.inputs['Position'], b.xyz(m('ADD', w0_d, bx), 0.0, 0.0, (0, sy - 150)))
    side_pts = store(side_pts.outputs['Geometry'], 'bt_void', at_far, 'FLOAT', (200, sy))   # the span after it is in a tower
    # a loop closes on a station at its full length, unless a tower stands on its first node
    closing = b.node('GeometryNodePoints', (200, sy - 300))
    b.feed(closing.inputs['Count'], m('ROUND', m('MULTIPLY', cyc, m('SUBTRACT', 1.0, sample_on(legs, tower_here, 0, loc=(100, sy - 400))))))
    b.feed(closing.inputs['Position'], b.xyz(L, 0.0, 0.0, (100, sy - 300)))
    side_join = b.node('GeometryNodeJoinGeometry', (300, sy))
    b.feed(side_join.inputs['Geometry'], side_pts)
    b.feed(side_join.inputs['Geometry'], closing.outputs['Points'])
    side_once = b.node('GeometryNodeMergeByDistance', (400, sy))
    b.feed(side_once.inputs['Geometry'], side_join.outputs['Geometry'])
    b.feed(side_once.inputs['Distance'], m('MULTIPLY', tile, 1e-4))
    side_order = b.node('GeometryNodeSortElements', (500, sy), domain='POINT')
    b.feed(side_order.inputs['Geometry'], side_once.outputs['Geometry'])
    b.feed(side_order.inputs['Sort Weight'], b.sep(b.node('GeometryNodeInputPosition', (400, sy - 200)).outputs['Position'])['X'])
    choose = b.node('GeometryNodeSwitch', (600, sy), input_type='GEOMETRY')
    b.feed(choose.inputs['Switch'], use_sides)
    b.feed(choose.inputs['True'], side_order.outputs['Geometry'])
    b.feed(choose.inputs['False'], run_stations)
    stations = choose.outputs['Output']
    tower_nodes = b.node('GeometryNodeDeleteGeometry', (-500, sy - 800), domain='POINT', mode='ALL')
    b.feed(tower_nodes.inputs['Geometry'], per_side)
    b.feed(tower_nodes.inputs['Selection'], m('LESS_THAN', tower_here, 0.5))
    tower_nodes = tower_nodes.outputs['Geometry']

    count = b.node('GeometryNodeAttributeDomainSize', (-700, -900), component='POINTCLOUD')
    b.feed(count.inputs['Geometry'], stations)
    boundaries = count.outputs['Point Count']                     # stations, the columns of every part
    last = m('SUBTRACT', boundaries, 1.0)

    def station_x(j):
        n = b.node('GeometryNodeSampleIndex', (-700, -1100), data_type='FLOAT', domain='POINT')
        b.feed(n.inputs['Geometry'], stations)
        b.feed(n.inputs['Value'], b.sep(b.node('GeometryNodeInputPosition', (-900, -1200)).outputs['Position'])['X'])
        b.feed(n.inputs['Index'], j)
        return n.outputs['Value']

    def station_along(j):
        """Distance along the guide of station j: on a loop the stations count from its first corner."""
        u = station_x(j)
        return pick(cyc, m('MODULO', m('ADD', m('ADD', u, x0), L), L), u, 'FLOAT', (-600, -1100))

    def station_attr(name, j):
        return sample_on(stations, named(name), j, loc=(-600, -1200))

    def void_span(seg):
        """1 where the span from station seg to seg + 1 is inside a tower: no wall there."""
        return m('MULTIPLY', use_sides, station_attr('bt_void', seg))

    def crenel_span(seg):
        """1 where the span from station seg to seg + 1 is a crenel (a gap): by where its middle falls in the
        layout, so a corner splitting a merlon or a crenel leaves both halves what they were."""
        xm = m('MULTIPLY', m('ADD', station_x(seg), station_x(m('ADD', seg, 1.0))), 0.5)
        inner = m('MULTIPLY', m('GREATER_THAN', xm, end_merlon), m('LESS_THAN', xm, m('SUBTRACT', L, last_merlon)))
        in_gap = m('LESS_THAN', m('MODULO', m('SUBTRACT', xm, end_merlon), cycle), crenel)
        run = m('MULTIPLY', m('MULTIPLY', inner, in_gap), on)
        # side by side: the same rule within the side the span's first station belongs to
        v = m('SUBTRACT', xm, station_attr('bt_w0', seg))
        em_j, lm_j, wl_j = station_attr('bt_em', seg), station_attr('bt_lm', seg), station_attr('bt_wl', seg)
        inner_j = m('MULTIPLY', m('GREATER_THAN', v, em_j), m('LESS_THAN', v, m('SUBTRACT', wl_j, lm_j)))
        gap_j = m('LESS_THAN', m('MODULO', m('SUBTRACT', v, em_j), cycle), crenel)
        sides = m('MULTIPLY', m('MULTIPLY', m('MULTIPLY', inner_j, gap_j), on),
                  m('SUBTRACT', 1.0, station_attr('bt_void', seg)))
        return pick(use_sides, sides, run, 'FLOAT', (-400, -1200))

    def at(x_along, lateral, z, loc):
        """World position: along the plan at distance x_along, `lateral` to the left (plus the offset), z up."""
        position, side, _i, _o = frame(x_along, loc)
        s = b.node('NodeReroute', loc)         # keeps the old outputs['Position'] spelling below
        b.feed(s.inputs['Input'], position)
        shift = b.node('ShaderNodeVectorMath', (loc[0] + 500, loc[1] - 100), operation='SCALE')
        b.feed(shift.inputs['Vector'], side)
        b.feed(shift.inputs['Scale'], m('ADD', lateral, offset))
        p = b.node('ShaderNodeVectorMath', (loc[0] + 650, loc[1]), operation='ADD')
        b.feed(p.inputs['Vector'], s.outputs['Output'])
        b.feed(p.inputs['Vector_001'], shift.outputs['Vector'])
        q = b.node('ShaderNodeVectorMath', (loc[0] + 800, loc[1]), operation='ADD')
        b.feed(q.inputs['Vector'], p.outputs['Vector'])
        b.feed(q.inputs['Vector_001'], b.xyz(0.0, 0.0, m('ADD', base_z, z), (loc[0] + 650, loc[1] - 250)))
        return q.outputs['Vector']

    def grid(nx, ny, loc):
        """A Mesh Grid and its (column, row) fields; index = column * ny + row."""
        n = b.node('GeometryNodeMeshGrid', loc)
        b.feed(n.inputs['Size X'], 1.0)
        b.feed(n.inputs['Size Y'], 1.0)
        b.feed(n.inputs['Vertices X'], nx)
        b.feed(n.inputs['Vertices Y'], ny)
        idx = b.node('GeometryNodeInputIndex', (loc[0], loc[1] - 150)).outputs['Index']
        row = m('MODULO', idx, ny)
        col = m('FLOOR', m('DIVIDE', idx, ny))
        return n.outputs['Mesh'], col, row

    def setpos(geo, position, loc):
        n = b.node('GeometryNodeSetPosition', loc)
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Position'], position)
        return n.outputs['Geometry']

    def flip(geo, selection, loc):
        n = b.node('GeometryNodeFlipFaces', loc)
        b.feed(n.inputs['Mesh'], geo)
        b.feed(n.inputs['Selection'], selection)
        return n.outputs['Mesh']

    def capture_point(geo, fields, loc):
        n = b.node('GeometryNodeCaptureAttribute', loc, domain='POINT')
        for name, _field in fields:
            n.capture_items.new('FLOAT', name)
        b.feed(n.inputs['Geometry'], geo)
        for name, field in fields:
            b.feed(n.inputs[name], field)
        return n.outputs['Geometry'], {name: n.outputs[name] for name, _f in fields}

    def on_faces(field, loc):
        n = b.node('GeometryNodeFieldOnDomain', loc, data_type='FLOAT', domain='FACE')
        b.feed(n.inputs['Value'], field)
        return n.outputs['Value']

    def delete(geo, selection, loc):
        n = b.node('GeometryNodeDeleteGeometry', loc, domain='FACE', mode='ALL')
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Selection'], selection)
        return n.outputs['Geometry']

    has_wall = m('GREATER_THAN', h, m('MULTIPLY', tile, 1e-4))
    parts = []

    # 3 · front and back faces: columns at every boundary, rows: ground, the courses, the walkway, the merlon top
    rows = m('ADD', courses, 2.0)                    # row 0 ground … row `courses` walkway, row courses+1 merlon top
    for sign, name in ((-1.0, 'front'), (1.0, 'back')):
        y0 = 1200 if sign < 0 else 400
        face, col, row = grid(boundaries, rows, (-1800, y0))
        on_merlon_row = m('GREATER_THAN', row, m('ADD', courses, 0.5))
        z = pick(on_merlon_row, m('ADD', h, mh), m('MULTIPLY', h, m('DIVIDE', row, courses)))
        geo = setpos(face, at(station_along(col), m('MULTIPLY', half, sign), z, (-1500, y0)), (-200, y0))
        geo, fields = capture_point(geo, [('Col', col), ('Row', row)], (-100, y0))
        fcol = on_faces(fields['Col'], (0, y0 - 150))
        frow = on_faces(fields['Row'], (0, y0 - 300))
        seg = m('FLOOR', fcol)                                        # the span a face covers: col .. col + 1
        is_crenel_seg = crenel_span(seg)
        merlon_face = m('GREATER_THAN', frow, m('ADD', courses, 0.25))
        drop = m('MAXIMUM', m('MULTIPLY', merlon_face, is_crenel_seg),
                 m('MULTIPLY', merlon_face, m('SUBTRACT', 1.0, on)))
        drop = m('MAXIMUM', drop, void_span(seg))                    # nothing of the wall inside a tower
        geo = delete(geo, m('GREATER_THAN', drop, 0.5), (200, y0))
        # the front (right of the guide) faces right; the grid winds so that the back one needs turning
        geo = flip(geo, sign > 0, (400, y0))
        parts.append(geo)

    # 4 · the top: the walkway (crenel floors) at h and the merlon tops at h + mh, one quad front to back
    for level, keep_crenel, name in ((h, True, 'walkway'), (m('ADD', h, mh), False, 'merlon tops')):
        y0 = -400 if keep_crenel else -1000
        top, col, row = grid(boundaries, 2, (-1800, y0))
        lateral = m('MULTIPLY', half, m('SUBTRACT', m('MULTIPLY', row, 2.0), 1.0))     # row 0 front, row 1 back
        geo = setpos(top, at(station_along(col), lateral, level, (-1500, y0)), (-200, y0))
        geo, fields = capture_point(geo, [('Col', col)], (-100, y0))
        seg = m('FLOOR', on_faces(fields['Col'], (0, y0 - 150)))
        is_crenel_seg = crenel_span(seg)
        if keep_crenel:
            # walkway quads exist in crenels; with merlons off, everywhere; with no wall (posts on the ground), nowhere
            drop = m('MAXIMUM', m('MULTIPLY', m('SUBTRACT', 1.0, is_crenel_seg), on), m('SUBTRACT', 1.0, has_wall))
        else:
            drop = m('MAXIMUM', is_crenel_seg, m('SUBTRACT', 1.0, on))
        drop = m('MAXIMUM', drop, void_span(seg))
        geo = delete(geo, m('GREATER_THAN', drop, 0.5), (200, y0))   # columns along, rows front to back: faces up
        parts.append(geo)

    # 5 · merlon sides: at every inner boundary, a quad front to back from h to h + mh facing the crenel,
    #     and the end caps: at boundary 0 and S, the full height, facing out
    for which, name in (('sides', 'merlon sides'), ('caps', 'end caps')):
        y0 = -1600 if which == 'sides' else -2200
        ny = 2 if which == 'sides' else rows
        # one 2-column strip per boundary: columns are (front, back) of one boundary, rows up; built as a grid
        # of 2 * boundaries columns so each boundary's pair is columns 2j, 2j + 1, with the faces between
        # boundary pairs (columns 2j + 1 .. 2j + 2) deleted
        strip, col, row = grid(m('MULTIPLY', boundaries, 2.0), ny, (-1800, y0))
        j = m('FLOOR', m('DIVIDE', col, 2.0))
        side_sign = m('SUBTRACT', m('MULTIPLY', m('MODULO', col, 2.0), 2.0), 1.0)   # -1 front, +1 back
        if which == 'sides':
            z = m('ADD', h, m('MULTIPLY', row, mh))
        else:
            on_merlon_row = m('GREATER_THAN', row, m('ADD', courses, 0.5))
            z = pick(on_merlon_row, m('ADD', h, mh), m('MULTIPLY', h, m('DIVIDE', row, courses)))
        geo = setpos(strip, at(station_along(j), m('MULTIPLY', half, side_sign), z, (-1500, y0)), (-200, y0))
        geo, fields = capture_point(geo, [('Col', col), ('Row', row)], (-100, y0))
        fcol = on_faces(fields['Col'], (0, y0 - 150))
        frow = on_faces(fields['Row'], (0, y0 - 300))
        between = m('MODULO', m('FLOOR', fcol), 2.0)                   # faces from an odd column cross boundaries
        jj = m('FLOOR', m('DIVIDE', m('FLOOR', fcol), 2.0))             # which boundary a kept face stands at
        if which == 'sides':
            inner = m('MULTIPLY', m('GREATER_THAN', jj, 0.5), m('LESS_THAN', jj, m('SUBTRACT', last, 0.5)))
            ahead = crenel_span(jj)
            # a side only where a merlon meets a crenel (a corner inside either has none)
            change = m('GREATER_THAN', m('ABSOLUTE', m('SUBTRACT', ahead, crenel_span(m('SUBTRACT', jj, 1.0)))), 0.5)
            keep = m('MULTIPLY', m('MULTIPLY', m('MULTIPLY', m('SUBTRACT', 1.0, between), inner), change), on)
            # the side at station j faces the crenel: forward (+along) when the span ahead is the crenel
            faces_forward = ahead
        else:
            at_start = m('LESS_THAN', jj, 0.5)
            at_end = m('GREATER_THAN', jj, m('SUBTRACT', last, 0.5))
            # the merlon row of a cap only exists when merlons are on
            merlon_face = m('GREATER_THAN', frow, m('ADD', courses, 0.25))
            keep = m('MULTIPLY', m('SUBTRACT', 1.0, between),
                     m('MAXIMUM', m('MULTIPLY', at_start, gi['Start Cap']), m('MULTIPLY', at_end, gi['End Cap'])))
            keep = m('MULTIPLY', keep, m('SUBTRACT', 1.0, m('MULTIPLY', merlon_face, m('SUBTRACT', 1.0, on))))
            # a loop has no ends to close (a cap there would stand inside the wall), and a run's ends meet its towers
            keep = m('MULTIPLY', keep, m('SUBTRACT', 1.0, use_sides))
            faces_forward = at_end
        geo = delete(geo, m('LESS_THAN', keep, 0.5), (200, y0))
        # The strip's faces wind front→back then up: their normal is +along. Turn those that must face -along.
        geo = flip(geo, m('LESS_THAN', faces_forward, 0.5), (400, y0))
        parts.append(geo)

    # 5b · Corner Towers: per tower node, a square box open at the foot, Tower Rise above the wall's merlon tops, with a
    #      merlon on each of its four corners and a crenel between them as wide as the wall is thick, in line with the
    #      walkway. Its faces' columns are the tower's corners and the wall's front and back, so where a wall meets a
    #      face, the cells inside the wall's outline are left out and the wall's open end welds round the hole: one
    #      shell, nothing inside it. The rows are the wall's (ground, courses, walkway, merlon top) and the tower's.
    n_t = count_of(tower_nodes, (-1800, -4200))
    tower_top = m('ADD', m('ADD', h, mh), m('MULTIPLY', pick(towers_on, gi['Tower Rise (tiles)'], 1.0), tile))
    hole_top = m('ADD', h, m('MULTIPLY', mh, on))
    ty = -4400

    def tower_frame(t, loc):
        """Centre (at the base height), facing U (the side leaving it, or the run's direction at an end), left V."""
        c = sample_on(tower_nodes, named('bt_c', 'FLOAT_VECTOR'), t, 'FLOAT_VECTOR', loc)
        u = sample_on(tower_nodes, named('bt_dout', 'FLOAT_VECTOR'), t, 'FLOAT_VECTOR', (loc[0], loc[1] - 100))
        c = vec('ADD', c, b.xyz(0.0, 0.0, base_z, (loc[0], loc[1] - 200)), loc=(loc[0] + 150, loc[1]))
        return c, u, left_of(u, (loc[0] + 150, loc[1] - 100))

    def across(c):
        """The four columns of a tower side, -half the tower, the wall's back and front, +half the tower."""
        return pick(m('LESS_THAN', c, 0.5), m('MULTIPLY', tower_half, -1.0),
                    pick(m('LESS_THAN', c, 1.5), m('MULTIPLY', half, -1.0),
                         pick(m('LESS_THAN', c, 2.5), half, tower_half)))

    def one_of(f, values):
        out = values[3]
        for i in (2, 1, 0):
            out = pick(m('LESS_THAN', f, i + 0.5), values[i], out)
        return out

    def axes(f, U, V, loc):
        """Outward normal N and tangent T (N's left) of tower side f (0..3: +U, +V, -U, -V)."""
        cos_f, sin_f = one_of(f, (1.0, 0.0, -1.0, 0.0)), one_of(f, (0.0, 1.0, 0.0, -1.0))
        N = vec('ADD', vec('SCALE', U, cos_f, loc=loc), vec('SCALE', V, sin_f, loc=loc), loc=loc)
        T = vec('SUBTRACT', vec('SCALE', V, cos_f, loc=loc), vec('SCALE', U, sin_f, loc=loc), loc=loc)
        return N, T

    def tower_z(row):
        top_rows = m('SUBTRACT', row, courses)
        body = m('MULTIPLY', h, m('DIVIDE', m('MINIMUM', row, courses), courses))
        # rows 0 … courses: the wall's ground, courses and walkway; then the wall's top at its end, the roof, the merlons
        return pick(m('LESS_THAN', top_rows, 0.5), body,
                    pick(m('LESS_THAN', top_rows, 1.5), hole_top,
                         pick(m('LESS_THAN', top_rows, 2.5), tower_top, m('ADD', tower_top, mh))))

    def placed(c, U, V, du, dv, z, loc):
        return vec('ADD', vec('ADD', c, vec('SCALE', U, du, loc=loc), loc=loc),
                   vec('ADD', vec('SCALE', V, dv, loc=loc), b.xyz(0.0, 0.0, z, loc), loc=loc), loc=loc)

    # the four sides: per tower 4 sides × 4 columns, rows ground … merlon top
    t_rows = m('ADD', courses, 4.0)
    tsides, col, row = grid(m('MULTIPLY', n_t, 16.0), t_rows, (-1800, ty))
    t = m('FLOOR', m('DIVIDE', col, 16.0))
    f = m('FLOOR', m('DIVIDE', m('MODULO', col, 16.0), 4.0))
    cc = m('MODULO', col, 4.0)
    C, U, V = tower_frame(t, (-1600, ty))
    N, T = axes(f, U, V, (-1400, ty))
    pos = vec('ADD', vec('ADD', C, vec('SCALE', N, tower_half)), vec('ADD', vec('SCALE', T, across(cc)),
                                                                       b.xyz(0.0, 0.0, tower_z(row))))
    # a wall meets this side: the side leaving the node meets +U; the side arriving meets the face looking back along it
    hout = sample_on(tower_nodes, named('bt_hout'), t, loc=(-1400, ty - 300))
    hin = sample_on(tower_nodes, named('bt_hin'), t, loc=(-1400, ty - 350))
    din = sample_on(tower_nodes, named('bt_din', 'FLOAT_VECTOR'), t, 'FLOAT_VECTOR', (-1400, ty - 400))
    walled = m('MAXIMUM', m('MULTIPLY', hout, m('GREATER_THAN', vec('DOT_PRODUCT', N, U), 0.9)),
               m('MULTIPLY', hin, m('LESS_THAN', vec('DOT_PRODUCT', N, din), -0.9)))
    geo = setpos(tsides, pos, (-1000, ty))
    geo, fields = capture_point(geo, [('Col', col), ('Row', row), ('Walled', walled)], (-900, ty))
    fcol = m('FLOOR', on_faces(fields['Col'], (-800, ty - 150)))
    frow = m('FLOOR', on_faces(fields['Row'], (-800, ty - 300)))
    fwall = m('GREATER_THAN', on_faces(fields['Walled'], (-800, ty - 450)), 0.5)
    fc = m('MODULO', fcol, 4.0)
    mid = m('MULTIPLY', m('GREATER_THAN', fc, 0.5), m('LESS_THAN', fc, 1.5))
    t_drop = m('MAXIMUM', m('GREATER_THAN', fc, 2.5),                                   # between two sides
               m('MAXIMUM', m('MULTIPLY', mid, m('GREATER_THAN', frow, m('ADD', courses, 1.5))),   # the crenel
                          m('MULTIPLY', m('MULTIPLY', mid, fwall), m('LESS_THAN', frow, m('ADD', courses, 0.5)))))
    parts.append(delete(geo, m('GREATER_THAN', t_drop, 0.5), (-600, ty)))

    # the roof: a 3 × 3 of cells per tower: the middle and the four crenels at the roof, the corners raised as merlon
    # tops, and each merlon's two inner sides
    for raised, ry in ((False, ty - 800), (True, ty - 1200)):
        roof, col, row = grid(m('MULTIPLY', n_t, 4.0), 4, (-1800, ry))
        t = m('FLOOR', m('DIVIDE', col, 4.0))
        C, U, V = tower_frame(t, (-1600, ry))
        z = m('ADD', tower_top, mh) if raised else tower_top
        geo = setpos(roof, placed(C, U, V, across(m('MODULO', col, 4.0)), across(row), z, (-1400, ry)), (-1000, ry))
        geo, fields = capture_point(geo, [('Col', col), ('Row', row)], (-900, ry))
        fi = m('MODULO', m('FLOOR', on_faces(fields['Col'], (-800, ry - 150))), 4.0)
        fj = m('FLOOR', on_faces(fields['Row'], (-800, ry - 300)))
        corner = m('MULTIPLY', m('GREATER_THAN', m('ABSOLUTE', m('SUBTRACT', fi, 1.0)), 0.5),
                   m('GREATER_THAN', m('ABSOLUTE', m('SUBTRACT', fj, 1.0)), 0.5))
        keep = m('MULTIPLY', m('LESS_THAN', fi, 2.5), corner if raised else m('SUBTRACT', 1.0, corner))
        parts.append(delete(geo, m('LESS_THAN', keep, 0.5), (-600, ry)))
    ry = ty - 1600
    inner, col, row = grid(m('MULTIPLY', n_t, 16.0), 2, (-1800, ry))
    t = m('FLOOR', m('DIVIDE', col, 16.0))
    line = m('FLOOR', m('DIVIDE', m('MODULO', col, 16.0), 4.0))     # 0: +U line, 1: -U, 2: +V, 3: -V
    C, U, V = tower_frame(t, (-1600, ry))
    fixed = m('MULTIPLY', half, one_of(line, (1.0, -1.0, 1.0, -1.0)))
    run_c = across(m('MODULO', col, 4.0))
    on_u = m('LESS_THAN', line, 1.5)
    du = pick(on_u, fixed, run_c, 'FLOAT', (-1400, ry))
    dv = pick(on_u, run_c, fixed, 'FLOAT', (-1400, ry - 100))
    z = m('ADD', tower_top, m('MULTIPLY', row, mh))
    geo = setpos(inner, placed(C, U, V, du, dv, z, (-1300, ry)), (-1000, ry))
    geo, fields = capture_point(geo, [('Col', col)], (-900, ry))
    fcol = m('FLOOR', on_faces(fields['Col'], (-800, ry - 150)))
    fc = m('MODULO', fcol, 4.0)
    fline = m('FLOOR', m('DIVIDE', m('MODULO', fcol, 16.0), 4.0))
    geo = delete(geo, m('MAXIMUM', m('GREATER_THAN', fc, 2.5), m('MULTIPLY', m('GREATER_THAN', fc, 0.5),
                                                                       m('LESS_THAN', fc, 1.5))), (-600, ry))
    # each side faces the crenel it stands over: the +U and -V lines' grids face the other way
    parts.append(flip(geo, m('MAXIMUM', m('LESS_THAN', fline, 0.5), m('GREATER_THAN', fline, 2.5)), (-400, ry)))

    joined = b.node('GeometryNodeJoinGeometry', (700, 0))
    for part in parts:
        b.feed(joined.inputs['Geometry'], part)
    merge = b.node('GeometryNodeMergeByDistance', (900, 0))
    b.feed(merge.inputs['Geometry'], joined.outputs['Geometry'])
    b.feed(merge.inputs['Distance'], m('MULTIPLY', tile, 1e-5))
    # the wall's open end and a tower's hole come from two samplings of the guide: weld them a little more loosely
    weld = b.node('GeometryNodeMergeByDistance', (900, 200))
    b.feed(weld.inputs['Geometry'], joined.outputs['Geometry'])
    b.feed(weld.inputs['Distance'], m('MULTIPLY', tile, 1e-3))
    welded = b.node('GeometryNodeSwitch', (1000, 100), input_type='GEOMETRY')
    b.feed(welded.inputs['Switch'], towers_on)
    b.feed(welded.inputs['True'], weld.outputs['Geometry'])
    b.feed(welded.inputs['False'], merge.outputs['Geometry'])
    # With no wall the body rows collapse to zero height: drop what has no area (the posts remain)
    area = b.node('GeometryNodeInputMeshFaceArea', (900, -300)).outputs['Area']
    geometry = delete(welded.outputs['Output'], m('LESS_THAN', area, m('MULTIPLY', m('MULTIPLY', tile, tile), 1e-8)), (1000, 0))

    # 6 · roles, world-projected tile UVs, Tint, material
    normal = b.sep(b.node('GeometryNodeInputNormal', (1000, -400)).outputs['Normal'], (1100, -400))
    up = m('GREATER_THAN', normal['Z'], 0.7)
    role_value = pick(up, gi['Top Role'], gi['Wall Role'], 'INT', (1200, -500))
    role = b.node('GeometryNodeStoreNamedAttribute', (1400, 200), data_type='INT', domain='FACE')
    role.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(role.inputs['Geometry'], geometry)
    b.feed(role.inputs['Value'], role_value)
    pos = b.sep(b.node('GeometryNodeInputPosition', (1000, -700)).outputs['Position'], (1100, -700))
    yz = m('GREATER_THAN', m('ABSOLUTE', normal['X']), m('ABSOLUTE', normal['Y']))
    u_side = pick(yz, pos['Y'], pos['X'], 'FLOAT', (1200, -750))
    u = pick(up, pos['X'], u_side, 'FLOAT', (1300, -750))
    v = pick(up, pos['Y'], pos['Z'], 'FLOAT', (1300, -900))
    uv = b.node('GeometryNodeStoreNamedAttribute', (1600, 200), data_type='FLOAT2', domain='CORNER')
    uv.inputs['Name'].default_value = 'UVMap'
    b.feed(uv.inputs['Geometry'], role.outputs['Geometry'])
    b.feed(uv.inputs['Value'], b.xyz(m('DIVIDE', u, tile), m('DIVIDE', v, tile), 0.0, (1500, -900)))
    shade = pick(up, 1.0, gi['Shade Sides'], 'FLOAT', (1400, -1100))
    grey = b.node('FunctionNodeCombineColor', (1500, -1100))
    for channel in ('Red', 'Green', 'Blue'):
        b.feed(grey.inputs[channel], shade)
    grey.inputs['Alpha'].default_value = 1.0
    tint = b.node('ShaderNodeMix', (1600, -1100), data_type='RGBA', blend_type='MULTIPLY')
    tint.inputs['Factor'].default_value = 1.0
    b.feed(tint.inputs['A'], gi['Tint'])
    b.feed(tint.inputs['B'], grey.outputs['Color'])
    store = b.node('GeometryNodeStoreNamedAttribute', (1800, 0), data_type='FLOAT_COLOR', domain='CORNER')
    store.inputs['Name'].default_value = 'Tint'
    b.feed(store.inputs['Geometry'], uv.outputs['Geometry'])
    b.feed(store.inputs['Value'], tint.outputs['Result'])
    mat = b.node('GeometryNodeSetMaterial', (2000, -150))
    b.feed(mat.inputs['Geometry'], store.outputs['Geometry'])
    b.feed(mat.inputs['Material'], gi['Material'])
    flat = b.node('GeometryNodeSetShadeSmooth', (2200, -300))
    b.feed(flat.inputs['Geometry'], mat.outputs['Geometry'])
    b.feed(flat.inputs['Shade Smooth'], False)
    b.feed(go.inputs['Geometry'], flat.outputs['Geometry'])


def apply_to_curve(context, curve, tile=None, **values):
    """Put the Battlement on an existing guide curve (Make from Curve → Battlement, Battlement from Edges)."""
    from . import live_curves
    mod = live_curves.attach_live_group(context, curve, make_group(), GROUP, ASSET_ID, KIND, tile, values)
    if 'ps1_battlement_style' in curve:
        del curve['ps1_battlement_style']
    return live_curves.finish_live_curve(context, curve, mod)


class PS1_OT_live_battlement_add(bpy.types.Operator):
    """Add a live battlement: a crenellated wall along a guide, one open shell with rings at every merlon
edge. Tab edits the guide (G moves points, E extends it); the controls are in Start Here. In Edit Mode it
starts on the selected faces"""
    bl_idname = 'ps1.live_battlement_add'
    bl_label = 'Add Live Battlement'
    bl_options = {'REGISTER', 'UNDO'}

    length: FloatProperty(name='Length (tiles)', default=8.0, min=0.5, max=200.0,
                          description='Length of the straight guide it starts with, along +X from the 3D cursor (or '
                                      'the selected faces); E extends it')
    height: FloatProperty(name='Wall Height (tiles)', default=3.0, min=0.25, max=40.0,
                          description='Ground to the walkway top (Battlement from Edges takes 0: no wall, the '
                                      'merlons standing on the ground as posts, a palisade)')
    thickness: FloatProperty(name='Thickness (tiles)', default=1.0, min=0.1, max=10.0,
                             description='Front face to back face')
    merlon: FloatProperty(name='Merlon Length (tiles)', default=1.0, min=0.1, max=20.0,
                          description='Along the wall. The run starts and ends on a merlon; the remainder goes to the '
                                      'two end merlons (an odd whole tile to the far one)')
    crenel: FloatProperty(name='Crenel Length (tiles)', default=1.0, min=0.1, max=20.0,
                          description='The gap between merlons, along the wall. 0.1 and Merlons off give a plain wall')
    merlon_height: FloatProperty(name='Merlon Height (tiles)', default=0.5, min=0.05, max=10.0,
                                 description='How far the merlons stand above the walkway')
    caps: BoolProperty(name='End Caps', default=True, description='Close both ends (off when the wall meets towers)')

    @classmethod
    def poll(cls, context):
        if context.mode in {'OBJECT', 'EDIT_MESH'}:
            return True
        cls.poll_message_set('Works in Object Mode (adds at the 3D cursor) or mesh Edit Mode (starts on the selected '
                             'faces)')
        return False

    def execute(self, context):
        from .live_stairs import _anchor
        api = core()
        location, tile = _anchor(context)
        if location is None:
            self.report({'WARNING'}, 'No faces are selected. Select the faces to start on (Face Select, 3), or Tab to '
                                    'Object Mode to add it at the 3D cursor')
            return {'CANCELLED'}
        if context.mode == 'EDIT_MESH':
            bpy.ops.object.mode_set(mode='OBJECT')
        t = tile or api.tile_size(context)
        cu = bpy.data.curves.new('Battlement Guide', 'CURVE')
        cu.dimensions = '3D'
        sp = cu.splines.new('BEZIER')
        sp.bezier_points.add(1)
        span = self.length * t
        for pt, co in zip(sp.bezier_points, (Vector((0.0, 0.0, 0.0)), Vector((span, 0.0, 0.0)))):
            pt.handle_left_type = pt.handle_right_type = 'VECTOR'
            pt.co = co
            pt.handle_left = co - Vector((span / 3, 0.0, 0.0))
            pt.handle_right = co + Vector((span / 3, 0.0, 0.0))
        ob = bpy.data.objects.new('Battlement', cu)
        api._link(context, ob)
        ob.location = location
        apply_to_curve(context, ob, tile=t, **{
            'Wall Height (tiles)': self.height, 'Thickness (tiles)': self.thickness,
            'Merlon Length (tiles)': self.merlon, 'Crenel Length (tiles)': self.crenel,
            'Merlon Height (tiles)': self.merlon_height, 'Start Cap': self.caps, 'End Cap': self.caps})
        self.report({'INFO'}, f'Battlement: {self.length:g} tiles, {self.height:g} tall, merlons {self.merlon:g} / '
                              f'{self.crenel:g}. Tab edits the guide; E extends it')
        return {'FINISHED'}


STYLES = {
    'PARAPET': dict(height=1.0, thickness=0.5, merlon=1.0, crenel=1.0, merlon_height=0.5, merlons=True),
    # a low plain wall with a flat top along a ledge
    'PLAIN': dict(height=0.75, thickness=0.5, merlon=1.0, crenel=1.0, merlon_height=0.5, merlons=False),
    'WALL': dict(height=3.0, thickness=1.0, merlon=1.0, crenel=1.0, merlon_height=0.5, merlons=True),
    'PALISADE': dict(height=0.0, thickness=0.25, merlon=0.25, crenel=0.25, merlon_height=1.5, merlons=True),
}


def _style(self):
    for key, value in STYLES.get(self.style, {}).items():
        setattr(self, key, value)


def _closest_on(p, a, b):
    ab = b - a
    k = 0.0 if ab.length_squared < 1e-12 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
    return a + ab * k


def land_between(points, cyclic):
    """The narrowest strip of land the run walls in from both sides, in plan: over every two segments that are not
    neighbours, where the land (left of the drawing direction) lies between them, the distance between them; inf
    when there is none. A wall on each side of a tab or a jog narrower than twice its thickness meets the other."""
    P = [Vector((q.x, q.y)) for q in points]
    n = len(P)
    segs = [(P[i], P[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
    least = float('inf')
    for i, (a, b) in enumerate(segs):
        da = b - a
        if da.length < 1e-9:
            continue
        left_i = Vector((-da.y, da.x)).normalized()
        for j in range(i + 2, len(segs)):
            if cyclic and i == 0 and j == len(segs) - 1:
                continue                                   # neighbours across the loop's seam
            c, d = segs[j]
            dc = d - c
            if dc.length < 1e-9:
                continue
            left_j = Vector((-dc.y, dc.x)).normalized()
            pairs = [(x, _closest_on(x, c, d)) for x in (a, b)] + [(_closest_on(y, a, b), y) for y in (c, d)]
            p, q = min(pairs, key=lambda pq: (pq[1] - pq[0]).length)
            gap = q - p
            if gap.length < 1e-9:
                return 0.0
            if gap.dot(left_i) > 0.0 and gap.dot(left_j) < 0.0:
                least = min(least, gap.length)
    return least


def wall_tops(ob, points, cyclic):
    """Which side of the run the wall tops in it face: (edges, vote). A wall top is a selected edge every face of
    which is a wall (steeper than 60 degrees) hanging below it, as a room's wall tops are (the rim loop of a room with
    a terrace raised to its walls' height runs over both). `vote` is the walls' facing in plan against the run's left
    (the land side `points` keeps on the left), weighted by length: positive when they face the land."""
    import bmesh
    M = ob.matrix_world
    nmat = M.to_3x3().inverted_safe().transposed()
    bm = bmesh.from_edit_mesh(ob.data)
    at = {}
    for i, p in enumerate(points):
        at.setdefault((round(p.x, 4), round(p.y, 4), round(p.z, 4)), i)
    n = len(points)
    count, vote = 0, 0.0
    for e in bm.edges:
        if not e.select or e.hide or not e.link_faces:
            continue
        a, b = M @ e.verts[0].co, M @ e.verts[1].co
        if (b - a).xy.length < 0.2 * (b - a).length:
            continue                                        # upright: left out of the run
        mid_z = (a.z + b.z) / 2
        walls = [f for f in e.link_faces if abs((nmat @ f.normal).normalized().z) < 0.5
                 and (M @ f.calc_center_median()).z < mid_z - 1e-6]
        if len(walls) != len(e.link_faces):
            continue
        ia = at.get((round(a.x, 4), round(a.y, 4), round(a.z, 4)))
        ib = at.get((round(b.x, 4), round(b.y, 4), round(b.z, 4)))
        if ia is None or ib is None:
            continue
        if (ia + 1) % n == ib and (cyclic or ib > ia):
            d = b - a
        elif (ib + 1) % n == ia and (cyclic or ia > ib):
            d = a - b
        else:
            continue
        left = Vector((-d.y, d.x))
        count += 1
        vote += sum((nmat @ f.normal).xy.dot(left) for f in walls)
    return count, vote


def fitted_thickness(strip, requested):
    """Fit two walls and their 0.06-tile gap, or refuse below the socket minimum."""
    fits = (strip - 0.06) * 0.5
    if fits < 0.1 - 1e-6:
        return None
    return min(requested, max(0.1, fits))


class PS1_OT_battlement_from_edges(bpy.types.Operator):
    """Start a live battlement along the selected ledge edges: the wall stands on the land with its outer face
flush with the ledge, one merlon and crenel per tile. Bake and Join seats its foot on the floor"""
    bl_idname = 'ps1.battlement_from_edges'
    bl_label = 'Battlement from Edges'
    bl_options = {'REGISTER', 'UNDO'}

    style: EnumProperty(name='Style', items=[
        ('PARAPET', 'Parapet', 'A low crenellated wall along the ledge, about a tile high'),
        ('PLAIN', 'Plain Parapet', 'A low wall with a flat top along the ledge, 0.75 tile high (Merlons off)'),
        ('WALL', 'Castle Wall', 'Three tiles of wall with merlons above the walkway'),
        ('PALISADE', 'Palisade', 'No wall: square posts a quarter tile apart standing on the ground, as the stake '
                                 'fences of Misty Bog and Terrace Village'),
        ('CUSTOM', 'Custom', 'The values below as they are')], default='PARAPET', update=lambda self, c: _style(self))
    height: FloatProperty(name='Wall Height (tiles)', default=1.0, min=0.0, max=40.0,
                          description='A parapet along a ledge is about a tile; a castle wall three or more; 0 leaves '
                                      'only the merlons, standing on the ground as posts')
    thickness: FloatProperty(name='Thickness (tiles)', default=0.5, min=0.1, max=10.0,
                             description='Front face to back face')
    merlon: FloatProperty(name='Merlon Length (tiles)', default=1.0, min=0.1, max=20.0,
                          description='Along the wall. The run starts and ends on a merlon; the remainder goes to the '
                                      'two end merlons (an odd whole tile to the far one)')
    crenel: FloatProperty(name='Crenel Length (tiles)', default=1.0, min=0.1, max=20.0,
                          description='The gap between merlons, along the wall. 0.1 and Merlons off give a plain wall')
    merlon_height: FloatProperty(name='Merlon Height (tiles)', default=0.5, min=0.05, max=10.0,
                                 description='How far the merlons stand above the walkway')
    merlons: BoolProperty(name='Merlons', default=True, description='Off: a plain wall with a flat top')

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'style')
        col = lay.column(align=True)
        col.prop(self, 'height')
        col.prop(self, 'thickness')
        col.prop(self, 'merlons')
        sub = col.column(align=True)
        sub.active = self.merlons
        for name in ('merlon', 'crenel', 'merlon_height'):
            sub.prop(self, name)

    @classmethod
    def poll(cls, context):
        if context.mode == 'EDIT_MESH':
            return True
        cls.poll_message_set('Works in Edit Mode: select the level mesh, press Tab, then select one run of edges (Edge Select, 2)')
        return False

    def execute(self, context):
        from .spline_shapes import selected_edge_chains
        from .build_session import BuildSession
        from .live_from_edges import ATTACH
        from . import edit_common as E
        api = core()
        src = context.edit_object
        try:
            standing = []
            chains = selected_edge_chains(context, leave_upright=True, left_out=standing)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if len(chains) != 1:
            self.report({'WARNING'}, f'Battlement from Edges builds along one run of edges, and this selection has '
                                    f'{len(chains)}. Select one connected run (Edge Select, 2)')
            return {'CANCELLED'}
        points, cyclic = chains[0]
        if len(points) < 2:
            self.report({'WARNING'}, 'No edges are selected. Select one run of edges to build along (Edge Select, 2)')
            return {'CANCELLED'}
        t = E.tile_of(context, src)
        if self.style in STYLES and self.properties.is_property_set('style') and not any(
                self.properties.is_property_set(k) for k in STYLES[self.style]):
            _style(self)
        # A run over wall tops (a room's rim, which a terrace raised to the walls' height joins) stands on top of the
        # walls: behind them, its face on their side flush with theirs, so the walls carry on up
        # into it. Stood on the land in front of them it would hang over the room, its back face welded to the wall
        # tops facing against them (chain 46 of the defaults bake sweep, seed 12: three-face edges at the corners).
        on_walls, vote = wall_tops(src, points, cyclic)
        side = -1.0 if on_walls and vote > 0 else 1.0
        strip = land_between(points if side > 0 else list(reversed(points)), cyclic) / t
        thickness = fitted_thickness(strip, self.thickness)
        if thickness is None:
            self.report({'WARNING'}, 'The selected run walls in land too narrow for two walls and a gap '
                                    '(at least 0.26 tiles required). Select a wider run')
            return {'CANCELLED'}
        held = self.thickness if thickness < self.thickness else None
        self.thickness = thickness
        bpy.ops.object.mode_set(mode='OBJECT')
        with BuildSession(context) as session:
            data = bpy.data.curves.new(src.name + ' Battlement Guide', 'CURVE')
            data.dimensions = '3D'
            spline = data.splines.new('BEZIER')
            spline.bezier_points.add(len(points) - 1)
            spline.use_cyclic_u = cyclic
            origin = points[0].copy()
            for pt, co in zip(spline.bezier_points, points):
                pt.co = co - origin
                pt.handle_left_type = pt.handle_right_type = 'VECTOR'
            ob = bpy.data.objects.new(src.name + ' Battlement', data)
            for coll in src.users_collection:
                coll.objects.link(ob)
            if not ob.users_collection:
                api._link(context, ob)
            ob.location = origin
            for o in context.selected_objects:
                o.select_set(False)
            api._activate(context, ob)
            # selected_edge_chains orders the run with the land on the LEFT of the drawing direction: the wall
            # stands on the land with its outer face flush with the ledge (move the guide to put it elsewhere), or,
            # over wall tops, behind the walls (side -1 when they face the land)
            offset = self.thickness * 0.5 * side
            apply_to_curve(context, ob, tile=t, **{
                'Wall Height (tiles)': self.height, 'Thickness (tiles)': self.thickness,
                'Merlon Length (tiles)': self.merlon, 'Crenel Length (tiles)': self.crenel,
                'Merlon Height (tiles)': self.merlon_height, 'Merlons': self.merlons, 'Offset (tiles)': offset,
                'Start Cap': not cyclic, 'End Cap': not cyclic})
            ob['ps1_battlement_style'] = self.style
            if on_walls:
                ob['ps1_battlement_on_walls'] = True    # Bake and Join leaves its back hanging over the walls' backs
            ob[ATTACH] = src
            ob['ps1_piece_tile'] = t
            ob.update_tag(refresh={'DATA'})
            session.commit()
        self.report({'INFO'}, f'{ob.name}: {len(points) - (0 if cyclic else 1)} edges, {self.height:g} tiles tall. Tab edits the guide; '
                              f'Bake and Join seats it on {src.name}')
        if on_walls:
            self.report({'INFO'}, f'{E.plural(on_walls, "edge")} of the run {"is a wall top" if on_walls == 1 else "are wall tops"}: '
                                  f'it stands on top of the walls, its face flush with theirs (Offset {offset:+g}; '
                                  f'{-offset:+g} stands it in front of them instead)')
        if standing:
            self.report({'WARNING'}, f'{sum(standing)} upright edges left out (the side of a wall or of an opening): a battlement runs along level or sloping edges')
        if held is not None:
            self.report({'WARNING'}, f'Thickness held to {self.thickness:g} tiles (from {held:g}): the run walls in a '
                                     f'strip of land {strip:.2f} tiles across, and two walls of {held:g} would meet')
        from . import mesh_workshop
        note = mesh_workshop.piece_note(context, ob, 'battlement')
        if note:
            self.report({'WARNING'}, note)
        return {'FINISHED'}


CLASSES = (PS1_OT_live_battlement_add, PS1_OT_battlement_from_edges)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
