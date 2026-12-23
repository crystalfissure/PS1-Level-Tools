# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Drop Cave: a hole in the ground that drops down a shaft into a cave below, as a live piece.

Measured from two Spyro 1 set pieces (tiles):

- the Beast Makers home hole (component S1 Beast Makers 01): an octagonal hole 0.7 to 0.9 tiles round with a
  raised lip 0.5 high, an 8-sided shaft dropping about 4 tiles in rings a tile apart, the radius wandering
  0.67 to 0.88, into a round chamber about 6.7 across with walls 1.9 high in two rows, a low dome roof and a
  floor; the shaft is off the chamber's centre;
- the Stone Hill secret well (S1 Stone Hill Secret Well): a 2 x 2 tile grass square triangulated in to a
  hexagonal well wall 0.5 high and 0.14 thick, a 6-sided shaft 2 tiles deep widening from 0.48 to 0.8 on the way
  down (rings 0.875 apart), into a 4 x 4 tile square room with walls 1.95 high in two rows and a hipped roof
  1 tile high; no floor (the room's floor is the level's).

Both are an inside skin only: every face looks into the hole (the walls toward the axis, the roof down, the
floor up), nothing outside is ever seen.

Select ground faces (or the loop round a hole already in the ground) in Edit Mode: the faces are opened and a
guide curve holding their outline is made, with the cave as live nodes on it. The node group builds, top down:

- TRANSITION: a strip of triangles from the outline to a regular polygon of Sides (5 to 8 is what the games
  use), the Stone Hill grass square's triangles; off, the hole is the outline itself;
- RIM: a ring standing on the hole's edge, Rim Height high and Rim Width thick, wider at its foot by Rim Lean (a
  Beast Makers lip; a Stone Hill well wall with no lean; Rim Height 0 leaves a plain edge);
- SHAFT: rings of the hole's polygon down to Depth, widening by Shaft Taper;
- CHAMBER: a plan from round to square (Squareness), Width by Length, the shaft anywhere over it (Offset); a
  roof from the shaft out to the walls, straight (hipped) to round (a dome), the walls in rows down to the
  floor, and a floor (a ring and a fan in the middle) or none.

One shell; quads, with triangles only where two rings of different counts meet (the transition, the shaft's
foot); no n-gons, nothing hidden. The first ring is the outline's own vertices, so Bake and Join welds it into
the ground. Every input is live: the ring counts follow Ring Spacing, the chamber's points round follow its
size (or Points per Side). The group is built by script on demand, so a saved file keeps working without the
add-on; live refresh carries files forward when VERSION changes."""
import math

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Matrix, Vector

from . import contract
from . import node_cache
from . import edit_common as E
from .live_revolve import _NB
from .package import core
from .geometry import signed_area as _signed_area_xy

VERSION = 6          # 6: a rim squeezed into a narrow patch keeps no flat ring under 0.12 tile across (a thin
#                      top folds onto the rim's inside edge; a flat rim's thin rings join a neighbour or the
#                      hole); 5: Hole Offset X / Y move the hole inside the outline (0: at the middle of its vertices, as
#                      before; Live Drop Cave from Ground sets them for an L or a U of tiles, where that
#                      middle is in the notch); 4: the transition has no triangle without area or face down where the outline turns inward
#                      (an outline edge waits for a corner of the hole in front of it); 2: Ground Role, Rim Role,
#                      Floor Role and Wall Role (Roles panel: their defaults are the roles before, so nothing
#                      changes until they are set); 1: the first version
GROUP = 'PS1 Live · Drop Cave'
MARKER = 'ps1_live_drop_cave'
ASSET_ID = 'live_drop_cave'
KIND = 'LIVE_DROP_CAVE'
MAX_ROUND = 128      # points round the chamber
MAX_SHAFT = 64       # shaft rings
MAX_ROOF = 8         # roof rings
MAX_WALL = 32        # wall rows

SOCKETS = (
    # name, type, default, lo, hi, description
    ('Sides', 'NodeSocketInt', 8, 3, 32, "Sides of the hole and the shaft. Spyro's holes have 5 to 8 (the Beast "
                                         "Makers hole 8, the Stone Hill well 6). With Transition off the hole is "
                                         "the outline's own shape and this is not used"),
    ('Hole Radius (tiles)', 'NodeSocketFloat', 0.75, 0.1, 50.0, 'Centre to corner of the hole. The hole and its rim '
                                                                'shrink to stay inside the outline'),
    ('Hole Rotation', 'NodeSocketFloat', 0.0, 0.0, 1.0, 'Turn the hole by a share of one side'),
    ('Hole Offset X (tiles)', 'NodeSocketFloat', 0.0, -100.0, 100.0, 'Move the hole along X from the middle of the '
                                                                      'outline. Keep it inside the outline, where it '
                                                                      'can see every side'),
    ('Hole Offset Y (tiles)', 'NodeSocketFloat', 0.0, -100.0, 100.0, 'Move the hole along Y from the middle of the '
                                                                      'outline'),
    ('Transition', 'NodeSocketBool', True, None, None, 'A strip of faces from the outline of the faces you started on '
                                                       'to a regular hole (the Stone Hill grass square). Off: the '
                                                       'hole is that outline itself'),
    ('Rim Height (tiles)', 'NodeSocketFloat', 0.45, 0.0, 10.0, 'How high the rim stands above the ground. 0: a plain '
                                                               'edge'),
    ('Rim Width (tiles)', 'NodeSocketFloat', 0.4, 0.0, 10.0, 'How thick the rim is across its top. Squeezed into a narrow '
                                                          'patch, a top under 0.12 tile folds away and the rim '
                                                          'comes to an edge'),
    ('Rim Lean (tiles)', 'NodeSocketFloat', 0.3, -5.0, 10.0, 'How much wider the rim is at its foot than at its top: '
                                                            'a Beast Makers lip leans, a well wall (0) stands '
                                                            'straight'),
    ('Depth (tiles)', 'NodeSocketFloat', 4.0, 0.25, 200.0, 'Ground to the top of the chamber roof, where the shaft '
                                                           'comes in'),
    ('Shaft Taper', 'NodeSocketFloat', 1.15, 0.2, 5.0, 'Radius at the foot of the shaft over the radius at the top. '
                                                       'Above 1 it widens on the way down (the Stone Hill well 1.67)'),
    ('Chamber Width (tiles)', 'NodeSocketFloat', 6.5, 0.5, 200.0, 'Across the chamber along X (never narrower than '
                                                                  'the foot of the shaft)'),
    ('Chamber Length (tiles)', 'NodeSocketFloat', 6.5, 0.5, 200.0, 'Across the chamber along Y'),
    ('Wall Height (tiles)', 'NodeSocketFloat', 1.9, 0.25, 100.0, 'Floor to the top of the chamber walls'),
    ('Roof Height (tiles)', 'NodeSocketFloat', 1.0, 0.0, 100.0, 'Top of the walls to the top of the roof, where the '
                                                                'shaft comes in. 0: a flat ceiling'),
    ('Round Roof', 'NodeSocketFloat', 0.8, 0.0, 1.0, '0: a straight, hipped roof (Stone Hill); 1: a round dome'),
    ('Squareness', 'NodeSocketFloat', 0.0, 0.0, 1.0, '0: a round chamber (Beast Makers); 1: a square or oblong room '
                                                     '(Stone Hill)'),
    ('Chamber Offset X (tiles)', 'NodeSocketFloat', 0.0, -100.0, 100.0, 'Move the chamber along X under the hole '
                                                                         '(the shaft stays inside it)'),
    ('Chamber Offset Y (tiles)', 'NodeSocketFloat', 0.0, -100.0, 100.0, 'Move the chamber along Y under the hole'),
    ('Floor', 'NodeSocketBool', True, None, None, 'A floor across the bottom of the chamber. Off: open, for a room '
                                                  'whose floor is the level below'),
    ('Rock Roughness (tiles)', 'NodeSocketFloat', 0.1, 0.0, 2.0, 'Push the shaft and the chamber walls in and out '
                                                                 '(the rim, the floor and the hole stay as they are)'),
    ('Rock Variation', 'NodeSocketInt', 0, 0, 10000, 'Seed for the roughness'),
    ('Ring Spacing (tiles)', 'NodeSocketFloat', 1.0, 0.25, 10.0, 'Distance between rings down the shaft and rows up '
                                                                 'the walls, and roughly the size of each face'),
    ('Points per Side', 'NodeSocketInt', 0, 0, 16, "Chamber points for each side of the hole. 0: enough for the "
                                                   "chamber's size at the Ring Spacing (a square room gets a "
                                                   "multiple of 4, so its corners are corners)"),
    ('Ground Role', 'NodeSocketInt', contract.ROLES.index('grass'), 0, len(contract.ROLES) - 1,
     'Surface role of the faces lying on the ground round the hole (the transition)'),
    ('Rim Role', 'NodeSocketInt', contract.ROLES.index('paving'), 0, len(contract.ROLES) - 1,
     'Surface role of the lip or well wall round the hole'),
    ('Floor Role', 'NodeSocketInt', contract.ROLES.index('floor'), 0, len(contract.ROLES) - 1,
     'Surface role of the chamber\'s floor'),
    ('Wall Role', 'NodeSocketInt', contract.ROLES.index('rock'), 0, len(contract.ROLES) - 1,
     'Surface role of the shaft and the chamber\'s walls and roof'),
    ('Tint', 'NodeSocketColor', (0.5, 0.5, 0.5, 1.0), None, None, 'Base vertex colour (0.5 grey is neutral in PS1 '
                                                                   'encoding); the cave darkens with depth'),
    ('Tile Size', 'NodeSocketFloat', 2.048, 0.001, 2048.0, 'Scene units per tile'),
    ('Material', 'NodeSocketMaterial', None, None, None, ''),
)
PANELS = (
    ('Hole', 'The hole in the ground and the faces round it', False,
     ('Sides', 'Hole Radius (tiles)', 'Hole Rotation', 'Hole Offset X (tiles)', 'Hole Offset Y (tiles)',
      'Transition')),
    ('Rim', 'A lip or a well wall round the hole', False,
     ('Rim Height (tiles)', 'Rim Width (tiles)', 'Rim Lean (tiles)')),
    ('Shaft', 'How far down the cave is and how the shaft widens', False,
     ('Depth (tiles)', 'Shaft Taper')),
    ('Chamber', 'The cave at the bottom', False,
     ('Chamber Width (tiles)', 'Chamber Length (tiles)', 'Wall Height (tiles)', 'Roof Height (tiles)', 'Round Roof',
      'Squareness', 'Chamber Offset X (tiles)', 'Chamber Offset Y (tiles)', 'Floor')),
    ('Rock', 'How rough the shaft and the walls are', True,
     ('Rock Roughness (tiles)', 'Rock Variation')),
    ('Detail', 'How many rings and points make up the cave', True,
     ('Ring Spacing (tiles)', 'Points per Side')),
    ('Roles', 'The surface role each kind of face gets: ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES)),
     True, ('Ground Role', 'Rim Role', 'Floor Role', 'Wall Role')),
    ('Surface', 'Vertex colour, tile size and material', True,
     ('Tint', 'Tile Size', 'Material')),
)

# Starting points measured from the games (tiles); every value stays a live input afterwards.
PRESETS = {
    'BEAST': ('Beast Makers Hole', 'An octagonal hole with a leaning lip, a long shaft and a round domed chamber with '
              'a floor', {
                  'Sides': 8, 'Hole Radius (tiles)': 0.75, 'Rim Height (tiles)': 0.45, 'Rim Width (tiles)': 0.4,
                  'Rim Lean (tiles)': 0.3, 'Depth (tiles)': 4.0, 'Shaft Taper': 1.15, 'Chamber Width (tiles)': 6.5,
                  'Chamber Length (tiles)': 6.5, 'Wall Height (tiles)': 1.9, 'Roof Height (tiles)': 1.0,
                  'Round Roof': 0.8, 'Squareness': 0.0, 'Floor': True, 'Rock Roughness (tiles)': 0.1,
                  'Ring Spacing (tiles)': 1.0}),
    'STONE': ('Stone Hill Well', 'A hexagonal well wall, a short shaft widening on the way down and a square room '
              'with a hipped roof', {
                  'Sides': 6, 'Hole Radius (tiles)': 0.48, 'Rim Height (tiles)': 0.5, 'Rim Width (tiles)': 0.14,
                  'Rim Lean (tiles)': 0.0, 'Depth (tiles)': 2.0, 'Shaft Taper': 1.67, 'Chamber Width (tiles)': 4.0,
                  'Chamber Length (tiles)': 4.0, 'Wall Height (tiles)': 1.95, 'Roof Height (tiles)': 1.0,
                  'Round Roof': 0.0, 'Squareness': 1.0, 'Floor': True, 'Rock Roughness (tiles)': 0.0,
                  'Ring Spacing (tiles)': 0.9}),
    'PIT': ('Plain Pit', 'A plain hexagonal hole with no rim straight down into a round cave', {
                  'Sides': 6, 'Hole Radius (tiles)': 0.9, 'Rim Height (tiles)': 0.0, 'Rim Width (tiles)': 0.0,
                  'Rim Lean (tiles)': 0.0, 'Depth (tiles)': 3.0, 'Shaft Taper': 1.0, 'Chamber Width (tiles)': 5.0,
                  'Chamber Length (tiles)': 5.0, 'Wall Height (tiles)': 2.0, 'Roof Height (tiles)': 0.75,
                  'Round Roof': 0.6, 'Squareness': 0.0, 'Floor': True, 'Rock Roughness (tiles)': 0.12,
                  'Ring Spacing (tiles)': 1.0}),
}


# With nothing selected, the square of ground (tiles a side) opened at the 3D cursor for each preset.
PRESET_AREA = {'BEAST': 3, 'STONE': 2, 'PIT': 3}


def make_group():
    """The current Drop Cave group, reused when the file already has it."""
    return node_cache.current(MARKER, VERSION, GROUP, _build, 'drop_cave_%d' % VERSION)


def _build(ng):
    ng[MARKER] = VERSION
    ng.is_modifier = True
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    core()._iface_table(ng, SOCKETS, PANELS)

    b = _NB(ng)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode
    # socket in the middle of Merge by Distance). Three cases need a word: a Mix node keeps one 'A', 'B', 'Factor' and
    # 'Result' available for its data type, so those names are unambiguous; Vector Math names its two vectors alike,
    # so the second is 'Vector_001' (its identifier); and Set Shade Smooth's geometry socket is called 'Mesh' in 5.2,
    # so it is addressed by its identifier, 'Geometry'.
    gi = b.node('NodeGroupInput', (-4200, 0)).outputs
    go = b.node('NodeGroupOutput', (4600, 0))
    m = b.math
    tile = gi['Tile Size']
    TAU = 2.0 * math.pi
    col_x = [-3900]

    def loc(dy=0):
        col_x[0] += 40
        return (col_x[0], dy)

    def vec(op, a, c=None):
        n = b.node('ShaderNodeVectorMath', loc(-600), operation=op)
        b.feed(n.inputs['Vector'], a)
        if c is not None:
            b.feed(n.inputs['Vector_001'], c)
        return n.outputs['Vector']

    def vscalar(op, a, c=None):
        n = b.node('ShaderNodeVectorMath', loc(-600), operation=op)
        b.feed(n.inputs['Vector'], a)
        if c is not None:
            b.feed(n.inputs['Vector_001'], c)
        return n.outputs['Value']

    def pick(cond, yes, no, kind='FLOAT'):
        n = b.node('GeometryNodeSwitch', loc(300), input_type=kind)
        b.feed(n.inputs['Switch'], cond)
        b.feed(n.inputs['True'], yes)
        b.feed(n.inputs['False'], no)
        return n.outputs['Output']

    def clamp(x, lo, hi):
        return m('MINIMUM', m('MAXIMUM', x, lo), hi)

    def lerp(a, c, f):
        return m('ADD', a, m('MULTIPLY', m('SUBTRACT', c, a), f))

    def tiles(name):
        return m('MULTIPLY', gi[name], tile)

    def sample(geo, value, index, kind='FLOAT'):
        n = b.node('GeometryNodeSampleIndex', loc(600), data_type=kind, domain='POINT', clamp=True)
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Value'], value)
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']

    def stat(geo, attr, kind='FLOAT', selection=None):
        n = b.node('GeometryNodeAttributeStatistic', loc(1200), data_type=kind, domain='POINT')
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Attribute'], attr)
        if selection is not None:
            b.feed(n.inputs['Selection'], selection)
        want = 'VECTOR' if kind == 'FLOAT_VECTOR' else 'VALUE'
        return {o.name: o for o in reversed(n.outputs) if o.type == want}


    def fract(x):
        return m('FRACT', x)

    # 1 · the outline (the guide's closed spline, its points counter-clockwise seen from above): its centre, ground
    #     height, angle of each point round the centre, mean radius, and room inside it (the nearest edge)
    cyclic = b.node('GeometryNodeInputSplineCyclic', loc()).outputs['Cyclic']
    sep = b.node('GeometryNodeSeparateGeometry', loc(), domain='CURVE')
    b.feed(sep.inputs['Geometry'], gi['Geometry'])
    b.feed(sep.inputs['Selection'], cyclic)
    mouth = sep.outputs['Selection']
    position = b.node('GeometryNodeInputPosition', loc()).outputs['Position']
    index = b.node('GeometryNodeInputIndex', loc()).outputs['Index']
    size = b.node('GeometryNodeAttributeDomainSize', loc(), component='CURVE')
    b.feed(size.inputs['Geometry'], mouth)
    Na = m('MAXIMUM', size.outputs['Point Count'], 3.0)
    centre = stat(mouth, position, 'FLOAT_VECTOR')['Mean']
    centre_xyz = b.sep(centre)
    zA = centre_xyz['Z']
    cx = m('ADD', centre_xyz['X'], tiles('Hole Offset X (tiles)'))
    cy = m('ADD', centre_xyz['Y'], tiles('Hole Offset Y (tiles)'))
    pxyz = b.sep(position)
    dx, dy = m('SUBTRACT', pxyz['X'], cx), m('SUBTRACT', pxyz['Y'], cy)
    theta = m('ARCTAN2', dy, dx)
    radius = m('SQRT', m('ADD', m('MULTIPLY', dx, dx), m('MULTIPLY', dy, dy)))
    RA = m('MAXIMUM', stat(mouth, radius)['Mean'], m('MULTIPLY', tile, 1e-3))
    nxt = sample(mouth, position, m('MODULO', m('ADD', index, 1.0), Na), 'FLOAT_VECTOR')
    nsep = b.sep(nxt)
    ex, ey = m('SUBTRACT', nsep['X'], pxyz['X']), m('SUBTRACT', nsep['Y'], pxyz['Y'])
    ee = m('MAXIMUM', m('ADD', m('MULTIPLY', ex, ex), m('MULTIPLY', ey, ey)), 1e-12)
    tt = clamp(m('DIVIDE', m('MULTIPLY', -1.0, m('ADD', m('MULTIPLY', dx, ex), m('MULTIPLY', dy, ey))), ee), 0.0, 1.0)
    qx, qy = m('ADD', dx, m('MULTIPLY', ex, tt)), m('ADD', dy, m('MULTIPLY', ey, tt))
    edge_d = m('SQRT', m('ADD', m('MULTIPLY', qx, qx), m('MULTIPLY', qy, qy)))
    room = stat(mouth, edge_d)['Min']
    # a quarter tile clear of the outline (Bake and Join welds what comes within 0.05 tile of the ground's edge)
    Rmax = m('MAXIMUM', m('SUBTRACT', room, m('MULTIPLY', tile, 0.25)), m('MULTIPLY', room, 0.5))

    # 2 · the hole: sides, and where its angles are measured from. Transition on: a regular polygon whose
    #     first corner is at 45 degrees (turned by Hole Rotation), so a square room's corners land on points.
    #     Off: the outline's own vertices, measured from its first.
    tr = gi['Transition']
    Nb = pick(tr, clamp(gi['Sides'], 3.0, 32.0), Na)
    theta0 = sample(mouth, theta, 0)
    ref = pick(tr, m('ADD', math.pi / 4.0, m('DIVIDE', m('MULTIPLY', gi['Hole Rotation'], TAU), Nb)), theta0)
    keyA = fract(m('DIVIDE', m('SUBTRACT', theta, ref), TAU))         # 0..1 round from ref, per outline point
    kmin = stat(mouth, keyA)['Min']
    i0 = pick(tr, stat(mouth, index, selection=m('LESS_THAN', keyA, m('ADD', kmin, 1e-6)))['Min'], 0.0)
    i0 = m('ROUND', i0)

    def key_phi(j):
        """0..1 round of the hole's corner j (0..Nb; Nb is corner 0 again, one turn on)."""
        on = m('DIVIDE', j, Nb)
        off = pick(m('GREATER_THAN', j, m('SUBTRACT', Na, 0.5)), 1.0, sample(mouth, keyA, j))
        return pick(tr, on, off)

    # 3 · radii of the rim and the shaft, the chamber plan and how many rings everything takes
    rim_h = m('MAXIMUM', tiles('Rim Height (tiles)'), 0.0)
    # a standing rim has some thickness: at none its outside and inside would be the same faces, and under 0.05 tile
    # from the ground's edge Bake and Join would weld its inside to the ground too
    min_w = m('MULTIPLY', m('MULTIPLY', tile, 0.12), m('GREATER_THAN', rim_h, 0.0))
    r_h, r_l = tiles('Hole Radius (tiles)'), tiles('Rim Lean (tiles)')
    r_w = m('MAXIMUM', tiles('Rim Width (tiles)'), min_w)
    total = m('MAXIMUM', m('ADD', r_h, m('ADD', r_w, m('MAXIMUM', r_l, 0.0))), m('MULTIPLY', tile, 1e-3))
    shrink = m('MINIMUM', 1.0, m('DIVIDE', Rmax, total))
    on_in = m('MULTIPLY', r_h, shrink)
    on_top = m('MULTIPLY', m('ADD', r_h, r_w), shrink)
    on_out = m('MULTIPLY', m('ADD', r_h, m('ADD', r_w, r_l)), shrink)
    # (6) Squeezed into a narrow patch, the rim keeps no flat ring under 0.12 tile across: shrunk with the hole, a
    # Beast Makers lip on a one-tile patch had a top 0.07 across round a hole 0.26 across, and a Stone Hill wall a
    # top 0.06 across, the faces on them slivers. A thin top goes into the hole where the rim leans out from it (the
    # lip comes to an edge over a wider hole), and otherwise folds onto the inside edge (a wall standing straight
    # comes to an edge and keeps its foot); one with no foot left either way stays. A rim lying flat (Rim Height 0)
    # puts a thin top ring into the hole, a thin lean ring into its top ring, and a collar too thin for two rings
    # into the hole.
    band = m('MULTIPLY', tile, 0.12)
    edge = m('MULTIPLY', tile, 0.02)
    squeezed = m('LESS_THAN', shrink, 0.999)
    flat_rim = m('LESS_THAN', rim_h, 1e-6)

    def thin(outer, inner, width):
        return m('MULTIPLY', squeezed, m('LESS_THAN', m('SUBTRACT', outer, inner), width))
    thin_top = thin(on_top, on_in, band)
    leans = m('GREATER_THAN', m('SUBTRACT', on_out, on_top), edge)
    top_in = m('MULTIPLY', thin_top, m('MAXIMUM', flat_rim, leans))
    top_down = m('MULTIPLY', m('MULTIPLY', thin_top, m('SUBTRACT', 1.0, m('MAXIMUM', flat_rim, leans))),
                 m('GREATER_THAN', m('SUBTRACT', on_out, on_in), edge))
    lean_into_top = m('MULTIPLY', flat_rim, thin(on_out, on_top, band))
    no_collar = m('MULTIPLY', flat_rim, thin(on_out, on_in, m('MULTIPLY', band, 2.0)))
    on_in, on_top = (pick(no_collar, on_out, pick(top_in, on_top, on_in)),
                     pick(no_collar, on_out, pick(top_down, on_in, pick(lean_into_top, on_out, on_top))))
    off_top = m('MAXIMUM', m('SUBTRACT', RA, r_l), m('MULTIPLY', RA, 0.3))
    off_in = m('MAXIMUM', m('SUBTRACT', off_top, r_w), m('MULTIPLY', RA, 0.2))
    r_out = pick(tr, m('MAXIMUM', on_out, on_in), RA)
    r_top = pick(tr, m('MAXIMUM', on_top, on_in), off_top)
    r_in = pick(tr, on_in, m('MINIMUM', off_in, off_top))
    taper = clamp(gi['Shaft Taper'], 0.2, 5.0)
    # the shaft's foot, as a share of the hole's radius (off: the outline's shape scaled about its centre)
    depth = m('MAXIMUM', tiles('Depth (tiles)'), m('MULTIPLY', tile, 0.25))
    spacing = m('MULTIPLY', m('MAXIMUM', gi['Ring Spacing (tiles)'], 0.25), tile)
    S = clamp(m('ROUND', m('DIVIDE', depth, spacing)), 1.0, float(MAX_SHAFT))
    r_foot = m('MULTIPLY', r_in, taper)
    foot_max = m('MULTIPLY', r_foot, pick(tr, 1.0, m('DIVIDE', stat(mouth, radius)['Max'], RA)))
    half_w = m('MAXIMUM', m('MULTIPLY', tiles('Chamber Width (tiles)'), 0.5), m('ADD', foot_max, m('MULTIPLY', tile, 0.5)))
    half_l = m('MAXIMUM', m('MULTIPLY', tiles('Chamber Length (tiles)'), 0.5), m('ADD', foot_max, m('MULTIPLY', tile, 0.5)))
    room_x = m('MAXIMUM', m('SUBTRACT', m('SUBTRACT', half_w, foot_max), m('MULTIPLY', tile, 0.25)), 0.0)
    room_y = m('MAXIMUM', m('SUBTRACT', m('SUBTRACT', half_l, foot_max), m('MULTIPLY', tile, 0.25)), 0.0)
    off_x = clamp(tiles('Chamber Offset X (tiles)'), m('MULTIPLY', room_x, -1.0), room_x)
    off_y = clamp(tiles('Chamber Offset Y (tiles)'), m('MULTIPLY', room_y, -1.0), room_y)
    roof_h = m('MAXIMUM', tiles('Roof Height (tiles)'), 0.0)
    wall_h = m('MAXIMUM', tiles('Wall Height (tiles)'), m('MULTIPLY', tile, 0.25))
    reach = m('SUBTRACT', m('MULTIPLY', m('ADD', half_w, half_l), 0.5), r_foot)
    roof_len = m('SQRT', m('ADD', m('MULTIPLY', roof_h, roof_h), m('MULTIPLY', reach, reach)))
    Rr = clamp(m('ROUND', m('DIVIDE', roof_len, m('MULTIPLY', spacing, 1.25))), 1.0, float(MAX_ROOF))
    Wr = clamp(m('ROUND', m('DIVIDE', wall_h, spacing)), 1.0, float(MAX_WALL))
    sq = clamp(gi['Squareness'], 0.0, 1.0)
    # points round the chamber: Nb x k; automatic k aims at faces about Ring Spacing wide, and a square room gets a
    # multiple of 4 points so a point lands on every corner
    perimeter = lerp(m('MULTIPLY', m('ADD', half_w, half_l), math.pi), m('MULTIPLY', m('ADD', half_w, half_l), 4.0), sq)
    k_auto = clamp(m('CEIL', m('DIVIDE', m('DIVIDE', perimeter, m('MULTIPLY', spacing, 1.1)), Nb)), 1.0, 16.0)
    g4 = pick(m('LESS_THAN', m('MODULO', Nb, 4.0), 0.5), 1.0, pick(m('LESS_THAN', m('MODULO', Nb, 2.0), 0.5), 2.0, 4.0))
    k_sq = m('MULTIPLY', m('CEIL', m('DIVIDE', k_auto, g4)), g4)
    k_auto = pick(m('GREATER_THAN', sq, 0.5), k_sq, k_auto)
    k = pick(m('GREATER_THAN', gi['Points per Side'], 0.5), clamp(gi['Points per Side'], 1.0, 16.0), k_auto)
    k = m('MAXIMUM', m('MINIMUM', k, m('FLOOR', m('DIVIDE', float(MAX_ROUND), Nb))), 1.0)
    M2 = m('MULTIPLY', Nb, k)

    def key_b(bc):
        """0..1 round of chamber point bc (0..M2): between hole corners j and j + 1, q / k of the way."""
        j = m('FLOOR', m('DIVIDE', m('ADD', bc, 1e-3), k))
        q = m('SUBTRACT', bc, m('MULTIPLY', j, k))
        kj = key_phi(j)
        kj1 = key_phi(m('MINIMUM', m('ADD', j, 1.0), Nb))
        return lerp(kj, kj1, m('DIVIDE', q, k)), j

    # 4 · the zipper between the outline (Na points) and the hole's ring (M2 points at the chamber's count): every
    #     point of each is an event at its place round the turn; in order, each event advances one of the two rings.
    #     Column c of the grid is the state after c events: (outline point, chamber point)
    E_count = m('ADD', Na, M2)
    cloud = b.node('GeometryNodePoints', loc())
    b.feed(cloud.inputs['Count'], E_count)
    e_idx = b.node('GeometryNodeInputIndex', loc()).outputs['Index']
    is_a = m('LESS_THAN', e_idx, m('SUBTRACT', Na, 0.5))
    n_a = m('ADD', e_idx, 1.0)
    a_key = m('ADD', sample(mouth, keyA, m('MODULO', m('ADD', i0, n_a), Na)),
              m('GREATER_THAN', n_a, m('SUBTRACT', Na, 0.5)))
    b_key, _j = key_b(m('ADD', m('SUBTRACT', e_idx, Na), 1.0))
    # An outline event makes the triangle (the outline edge it walks, the hole's corner reached so far). Going by
    # angle alone, that corner can be on the line of the edge or behind it: where the outline turns inward (the
    # arms of a T), the centre sees an edge nearly end on and the ring reaches over its line. The triangle then
    # has no area or lies face down on its neighbours. So an outline event waits for the first corner that is
    # properly in front of its edge (0.03 tile clear; Check Level Mesh calls 0.02 a T-junction), when the edge's
    # first point is outside every side of the ring passed meanwhile (those become its triangles). An event
    # never overtakes one that waits (the running highest, below). An outline point level with a corner goes
    # either side of it, as before, unless that corner is not in front of its edge: then the point goes first.
    # With Transition off the hole is the outline and nothing waits.
    clear = m('MULTIPLY', tile, 0.03)
    e_from = b.sep(sample(mouth, position, m('MODULO', m('ADD', i0, e_idx), Na), 'FLOAT_VECTOR'))
    e_to = b.sep(sample(mouth, position, m('MODULO', m('ADD', i0, n_a), Na), 'FLOAT_VECTOR'))
    sx, sy = m('SUBTRACT', e_to['X'], e_from['X']), m('SUBTRACT', e_to['Y'], e_from['Y'])
    s_len = m('MAXIMUM', m('SQRT', m('ADD', m('MULTIPLY', sx, sx), m('MULTIPLY', sy, sy))), 1e-9)
    left_x, left_y = m('DIVIDE', m('MULTIPLY', sy, -1.0), s_len), m('DIVIDE', sx, s_len)
    from_x, from_y = m('SUBTRACT', e_from['X'], cx), m('SUBTRACT', e_from['Y'], cy)
    # the centre is this far in front of the edge's line; a corner at angle a is in front by that + r cos(a - left)
    centre_front = m('MULTIPLY', -1.0, m('ADD', m('MULTIPLY', left_x, from_x), m('MULTIPLY', left_y, from_y)))
    ring_r = m('MAXIMUM', r_out, m('MULTIPLY', tile, 1e-6))
    half_arc = m('ARCCOSINE', clamp(m('DIVIDE', m('SUBTRACT', clear, centre_front), ring_r), -1.0, 1.0))
    per_turn = m('DIVIDE', Nb, TAU)
    # the corners in front, counted in corners: from arc_from on, arc_len of them (none: 0; all: Nb)
    arc_from = m('MULTIPLY', m('SUBTRACT', m('SUBTRACT', m('ARCTAN2', left_y, left_x), half_arc), ref), per_turn)
    arc_len = m('MULTIPLY', m('MULTIPLY', half_arc, 2.0), per_turn)
    level_with = m('FLOORED_MODULO', m('SUBTRACT', m('ROUND', m('MULTIPLY', a_key, Nb)), arc_from), Nb)
    a_first = pick(m('LESS_THAN', level_with, arc_len), a_key, m('SUBTRACT', a_key, 2e-6))
    j_was = m('MAXIMUM', m('SUBTRACT', m('CEIL', m('MULTIPLY', m('SUBTRACT', a_key, 2e-6), Nb)), 1.0), 0.0)
    behind = m('GREATER_THAN', m('FLOORED_MODULO', m('SUBTRACT', j_was, arc_from), Nb), arc_len)
    j_wait = m('ADD', j_was, m('CEIL', m('ADD', m('FLOORED_MODULO', m('SUBTRACT', arc_from, j_was), Nb), 1e-4)))
    in_front = m('LESS_THAN', m('FLOORED_MODULO', m('SUBTRACT', j_wait, arc_from), Nb), arc_len)
    this_turn = m('LESS_THAN', j_wait, m('ADD', Nb, 0.5))
    half_side = m('DIVIDE', math.pi, Nb)
    side_far = m('ADD', m('MULTIPLY', ring_r, m('COSINE', half_side)), clear)

    def outside_side(angle):
        """The edge's first point is outside the ring's side whose middle is at this angle."""
        return m('GREATER_THAN', m('ADD', m('MULTIPLY', from_x, m('COSINE', angle)),
                                   m('MULTIPLY', from_y, m('SINE', angle))), side_far)

    side_first = m('ADD', m('ADD', ref, m('DIVIDE', m('MULTIPLY', j_was, TAU), Nb)), half_side)
    side_last = m('SUBTRACT', m('ADD', ref, m('DIVIDE', m('MULTIPLY', j_wait, TAU), Nb)), half_side)
    waits = m('MULTIPLY', m('MULTIPLY', m('MULTIPLY', is_a, behind), m('MULTIPLY', in_front, this_turn)),
              m('MULTIPLY', outside_side(side_first), outside_side(side_last)))
    wait_key = pick(waits, m('ADD', m('DIVIDE', j_wait, Nb), 1e-5), -1.0)
    cap_ev = b.node('GeometryNodeCaptureAttribute', loc(), domain='POINT')
    cap_ev.capture_items.new('FLOAT', 'IsA')
    cap_ev.capture_items.new('FLOAT', 'Wait')
    b.feed(cap_ev.inputs['Geometry'], cloud.outputs['Points'])
    b.feed(cap_ev.inputs['IsA'], is_a)
    b.feed(cap_ev.inputs['Wait'], wait_key)
    # the running highest Wait over the events before (the outline's come first, in order): each pass takes in
    # the event `reach` back, so 8 passes cover an outline of 256 points
    waited, wait_key = cap_ev, cap_ev.outputs['Wait']
    for reach in (1, 2, 4, 8, 16, 32, 64, 128):
        back = b.node('GeometryNodeFieldAtIndex', loc(900), data_type='FLOAT', domain='POINT')
        b.feed(back.inputs['Index'], m('SUBTRACT', e_idx, float(reach)))
        b.feed(back.inputs['Value'], wait_key)
        step = b.node('GeometryNodeCaptureAttribute', loc(), domain='POINT')
        step.capture_items.new('FLOAT', 'Wait')
        b.feed(step.inputs['Geometry'], waited.outputs['Geometry'])
        b.feed(step.inputs['Wait'], m('MAXIMUM', wait_key, pick(m('GREATER_THAN', e_idx, reach - 0.5),
                                                               back.outputs['Value'], -1.0)))
        waited, wait_key = step, step.outputs['Wait']
    ev_key = pick(is_a, pick(tr, m('MAXIMUM', a_first, wait_key), a_key), b_key)
    sort = b.node('GeometryNodeSortElements', loc(), domain='POINT')
    b.feed(sort.inputs['Geometry'], waited.outputs['Geometry'])
    b.feed(sort.inputs['Sort Weight'], ev_key)
    acc = b.node('GeometryNodeAccumulateField', loc(), data_type='FLOAT', domain='POINT')
    b.feed(acc.inputs['Value'], cap_ev.outputs['IsA'])
    events = sort.outputs['Geometry']

    # 5 · the grid: columns round (the last repeats the first; Merge by Distance closes the ring), rows down:
    #     0 outline · 1 rim foot · 2 rim top outside · 3 rim top inside · 4 the hole at the ground · 5..4+S shaft
    #     rings · then Rr roof rings (the last the top of the walls) · Wr wall rows (the last the floor's edge) ·
    #     a floor ring · the floor's centre
    row_shaft0 = 4.0
    row_roof0 = m('ADD', row_shaft0, S)                   # the shaft's foot
    row_wall0 = m('ADD', row_roof0, Rr)                   # the top of the walls
    row_floor = m('ADD', row_wall0, Wr)                   # the floor's edge
    rows = m('ADD', row_floor, 3.0)
    cols = m('ADD', E_count, 1.0)
    grid = b.node('GeometryNodeMeshGrid', loc())
    b.feed(grid.inputs['Size X'], 1.0)
    b.feed(grid.inputs['Size Y'], 1.0)
    b.feed(grid.inputs['Vertices X'], cols)
    b.feed(grid.inputs['Vertices Y'], rows)
    gidx = b.node('GeometryNodeInputIndex', loc()).outputs['Index']
    row = m('MODULO', gidx, rows)                         # index = column * rows + row
    col = m('FLOOR', m('DIVIDE', m('ADD', gidx, 0.5), rows))
    a_done = sample(events, acc.outputs['Leading'], m('SUBTRACT', col, 1.0))
    a_cnt = pick(m('LESS_THAN', col, 0.5), 0.0, m('ROUND', a_done))
    bc = m('SUBTRACT', col, a_cnt)
    a_i = m('MODULO', m('ADD', i0, a_cnt), Na)
    P_a = sample(mouth, position, a_i, 'FLOAT_VECTOR')

    key_c, j = key_b(bc)
    jm = m('MODULO', j, Nb)
    # the hole's corner j: its direction (on: the regular polygon; off: the outline's point scaled by its radius)
    phi = m('ADD', ref, m('MULTIPLY', key_phi(j), TAU))
    P_j = sample(mouth, position, jm, 'FLOAT_VECTOR')
    pj = b.sep(P_j)
    dir_x = pick(tr, m('COSINE', phi), m('DIVIDE', m('SUBTRACT', pj['X'], cx), RA))
    dir_y = pick(tr, m('SINE', phi), m('DIVIDE', m('SUBTRACT', pj['Y'], cy), RA))

    def ring(r, z):
        return b.xyz(m('ADD', cx, m('MULTIPLY', dir_x, r)), m('ADD', cy, m('MULTIPLY', dir_y, r)), z)

    # the chamber's plan point for this column: round (a circle) to square (the ray to a square), stretched to
    # Width by Length, about the chamber's centre
    psi = m('ADD', ref, m('MULTIPLY', key_c, TAU))
    cpsi, spsi = m('COSINE', psi), m('SINE', psi)
    big = m('MAXIMUM', m('MAXIMUM', m('ABSOLUTE', cpsi), m('ABSOLUTE', spsi)), 1e-6)
    ux = lerp(cpsi, m('DIVIDE', cpsi, big), sq)
    uy = lerp(spsi, m('DIVIDE', spsi, big), sq)
    ccx, ccy = m('ADD', cx, off_x), m('ADD', cy, off_y)
    plan_x = m('ADD', ccx, m('MULTIPLY', ux, half_w))
    plan_y = m('ADD', ccy, m('MULTIPLY', uy, half_l))

    z_foot = m('SUBTRACT', zA, depth)
    z_wall = m('SUBTRACT', z_foot, roof_h)
    z_floor = m('SUBTRACT', z_wall, wall_h)
    # the shaft: ring i of S, 0 at the ground
    si = clamp(m('SUBTRACT', row, row_shaft0), 0.0, S)
    s_f = m('DIVIDE', si, S)
    shaft_pos = ring(m('MULTIPLY', r_in, lerp(1.0, taper, s_f)), m('SUBTRACT', zA, m('MULTIPLY', depth, s_f)))
    foot = b.sep(ring(r_foot, z_foot))
    # the roof: from the shaft's foot out to the top of the walls; Round Roof bends it from straight into a dome
    u = m('DIVIDE', clamp(m('SUBTRACT', row, row_roof0), 0.0, Rr), Rr)
    rnd = clamp(gi['Round Roof'], 0.0, 1.0)
    f_out = lerp(u, m('SINE', m('MULTIPLY', u, math.pi / 2)), rnd)
    f_down = lerp(u, m('SUBTRACT', 1.0, m('COSINE', m('MULTIPLY', u, math.pi / 2))), rnd)
    roof_pos = b.xyz(lerp(foot['X'], plan_x, f_out), lerp(foot['Y'], plan_y, f_out),
                     m('SUBTRACT', z_foot, m('MULTIPLY', roof_h, f_down)))
    w = m('DIVIDE', clamp(m('SUBTRACT', row, row_wall0), 0.0, Wr), Wr)
    wall_pos = b.xyz(plan_x, plan_y, m('SUBTRACT', z_wall, m('MULTIPLY', wall_h, w)))
    floor_ring = b.xyz(lerp(plan_x, ccx, 0.5), lerp(plan_y, ccy, 0.5), z_floor)
    floor_mid = b.xyz(ccx, ccy, z_floor)

    lt = lambda x: m('LESS_THAN', row, x)
    rim_foot = pick(tr, ring(r_out, zA), P_j, 'VECTOR')
    pos = pick(lt(0.5), P_a,
          pick(lt(1.5), rim_foot,
          pick(lt(2.5), ring(r_top, m('ADD', zA, rim_h)),
          pick(lt(3.5), ring(r_in, m('ADD', zA, rim_h)),
          pick(lt(m('ADD', row_roof0, 0.5)), shaft_pos,
          pick(lt(m('ADD', row_wall0, 0.5)), roof_pos,
          pick(lt(m('ADD', row_floor, 0.5)), wall_pos,
          pick(lt(m('ADD', row_floor, 1.5)), floor_ring, floor_mid, 'VECTOR'), 'VECTOR'), 'VECTOR'), 'VECTOR'),
               'VECTOR'), 'VECTOR'), 'VECTOR'), 'VECTOR')

    # 6 · roughness: push the shaft (not its top ring) and the chamber's roof and walls (not the floor's edge) out
    #     from their axis, with a little up and down on the shaft's inner rings
    rough = m('MULTIPLY', m('MULTIPLY', gi['Rock Roughness (tiles)'], tile),
              m('MULTIPLY', m('GREATER_THAN', row, 4.5), m('LESS_THAN', row, m('SUBTRACT', row_floor, 0.5))))
    in_shaft = m('LESS_THAN', row, m('ADD', row_roof0, 0.5))
    axis_x = pick(in_shaft, cx, ccx)
    axis_y = pick(in_shaft, cy, ccy)
    psep = b.sep(pos)
    rx, ry = m('SUBTRACT', psep['X'], axis_x), m('SUBTRACT', psep['Y'], axis_y)
    rl = m('MAXIMUM', m('SQRT', m('ADD', m('MULTIPLY', rx, rx), m('MULTIPLY', ry, ry))), 1e-9)
    seed = gi['Rock Variation']
    noise = b.node('ShaderNodeTexNoise', loc(), noise_dimensions='3D')
    b.feed(noise.inputs['Vector'], vec('ADD', pos, b.xyz(m('MULTIPLY', seed, 37.17), m('MULTIPLY', seed, 91.31),
                                                         m('MULTIPLY', seed, 13.7))))
    b.feed(noise.inputs['Scale'], m('DIVIDE', 1.0, m('MULTIPLY', tile, 1.5)))
    b.feed(noise.inputs['Detail'], 1.0)
    ncol = b.node('FunctionNodeSeparateColor', loc())
    b.feed(ncol.inputs['Color'], noise.outputs['Color'])
    push = m('MULTIPLY', m('MULTIPLY', m('SUBTRACT', noise.outputs['Fac'], 0.5), 2.0),
             m('MINIMUM', rough, m('MULTIPLY', rl, 0.3)))
    lift = m('MULTIPLY', m('MULTIPLY', m('SUBTRACT', ncol.outputs['Green'], 0.5), 1.0),
             m('MULTIPLY', rough, m('MULTIPLY', in_shaft, m('LESS_THAN', row, m('SUBTRACT', row_roof0, 0.5)))))
    pos = b.xyz(m('ADD', psep['X'], m('MULTIPLY', m('DIVIDE', rx, rl), push)),
                m('ADD', psep['Y'], m('MULTIPLY', m('DIVIDE', ry, rl), push)),
                m('ADD', psep['Z'], lift))

    cap = b.node('GeometryNodeCaptureAttribute', loc(), domain='POINT')
    cap.capture_items.new('FLOAT', 'Row')
    b.feed(cap.inputs['Geometry'], grid.outputs['Mesh'])
    b.feed(cap.inputs['Row'], row)
    setpos = b.node('GeometryNodeSetPosition', loc())
    b.feed(setpos.inputs['Geometry'], cap.outputs['Geometry'])
    b.feed(setpos.inputs['Position'], pos)
    # the floor: faces below its edge go when Floor is off
    frow_n = b.node('GeometryNodeFieldOnDomain', loc(), data_type='FLOAT', domain='FACE')
    b.feed(frow_n.inputs['Value'], cap.outputs['Row'])
    frow = frow_n.outputs['Value']
    drop_floor = b.node('GeometryNodeDeleteGeometry', loc(), domain='FACE', mode='ONLY_FACE')
    b.feed(drop_floor.inputs['Geometry'], setpos.outputs['Geometry'])
    b.feed(drop_floor.inputs['Selection'], m('MULTIPLY', m('GREATER_THAN', frow, m('ADD', row_floor, 0.25)),
                                             m('SUBTRACT', 1.0, gi['Floor'])))
    merge = b.node('GeometryNodeMergeByDistance', loc())
    b.feed(merge.inputs['Geometry'], drop_floor.outputs['Geometry'])
    b.feed(merge.inputs['Distance'], m('MULTIPLY', tile, 1e-5))
    loose = b.node('GeometryNodeDeleteGeometry', loc(), domain='POINT', mode='ALL')
    b.feed(loose.inputs['Geometry'], merge.outputs['Geometry'])
    corner_count = b.node('GeometryNodeInputMeshVertexNeighbors', loc()).outputs['Face Count']
    b.feed(loose.inputs['Selection'], m('LESS_THAN', corner_count, 0.5))
    # the grid winds the faces looking into the hole (the inside skin): rows run down, columns counter-clockwise
    geometry = loose.outputs['Geometry']

    # 7 · roles, light by depth, world-projected tile UVs, Tint, material
    normal = b.sep(b.node('GeometryNodeInputNormal', loc()).outputs['Normal'])
    up = m('GREATER_THAN', normal['Z'], 0.7)
    # grass: the transition, and with no standing rim the flat ring round the hole too (rows 1 to 4 lie on the ground)
    on_ground = m('MAXIMUM', m('LESS_THAN', frow, 0.75),
                  m('MULTIPLY', m('MULTIPLY', up, m('LESS_THAN', frow, 4.5)), m('LESS_THAN', rim_h, 1e-6)))
    role_value = pick(on_ground, gi['Ground Role'],
                 pick(m('LESS_THAN', frow, 3.75), gi['Rim Role'],
                 pick(m('MULTIPLY', up, m('GREATER_THAN', frow, m('SUBTRACT', row_floor, 0.25))),
                      gi['Floor Role'], gi['Wall Role'])))
    role = b.node('GeometryNodeStoreNamedAttribute', loc(), data_type='INT', domain='FACE')
    role.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(role.inputs['Geometry'], geometry)
    b.feed(role.inputs['Value'], m('ROUND', role_value))
    pos2 = b.sep(b.node('GeometryNodeInputPosition', loc()).outputs['Position'])
    flat = m('GREATER_THAN', m('ABSOLUTE', normal['Z']), 0.7)
    along_y = m('GREATER_THAN', m('ABSOLUTE', normal['X']), m('ABSOLUTE', normal['Y']))
    u_tex = pick(flat, pos2['X'], pick(along_y, pos2['Y'], pos2['X']))
    v_tex = pick(flat, pos2['Y'], pos2['Z'])
    uv = b.node('GeometryNodeStoreNamedAttribute', loc(), data_type='FLOAT2', domain='CORNER')
    uv.inputs['Name'].default_value = 'UVMap'
    b.feed(uv.inputs['Geometry'], role.outputs['Geometry'])
    b.feed(uv.inputs['Value'], b.xyz(m('DIVIDE', u_tex, tile), m('DIVIDE', v_tex, tile), 0.0))
    below = clamp(m('DIVIDE', m('SUBTRACT', zA, pos2['Z']), m('MAXIMUM', m('SUBTRACT', zA, z_floor), 1e-6)), 0.0, 1.0)
    shade = m('SUBTRACT', 1.0, m('MULTIPLY', 0.45, below))
    grey = b.node('FunctionNodeCombineColor', loc())
    for channel in ('Red', 'Green', 'Blue'):
        b.feed(grey.inputs[channel], shade)
    grey.inputs['Alpha'].default_value = 1.0
    tint = b.node('ShaderNodeMix', loc(), data_type='RGBA', blend_type='MULTIPLY')
    tint.inputs['Factor'].default_value = 1.0
    b.feed(tint.inputs['A'], gi['Tint'])
    b.feed(tint.inputs['B'], grey.outputs['Color'])
    store = b.node('GeometryNodeStoreNamedAttribute', loc(), data_type='FLOAT_COLOR', domain='CORNER')
    store.inputs['Name'].default_value = 'Tint'
    b.feed(store.inputs['Geometry'], uv.outputs['Geometry'])
    b.feed(store.inputs['Value'], tint.outputs['Result'])
    mat = b.node('GeometryNodeSetMaterial', loc())
    b.feed(mat.inputs['Geometry'], store.outputs['Geometry'])
    b.feed(mat.inputs['Material'], gi['Material'])
    smooth = b.node('GeometryNodeSetShadeSmooth', loc())
    b.feed(smooth.inputs['Geometry'], mat.outputs['Geometry'])
    b.feed(smooth.inputs['Shade Smooth'], False)
    b.feed(go.inputs['Geometry'], smooth.outputs['Geometry'])


def apply_to_curve(context, curve, tile=None, **values):
    """Put the Drop Cave on a guide curve that holds the outline as a closed spline."""
    from . import live_curves
    mod = live_curves.attach_live_group(context, curve, make_group(), GROUP, ASSET_ID, KIND, tile, values)
    return live_curves.finish_live_curve(context, curve, mod)


BENT = ('No place in that patch of ground sees every side of it (it bends round a notch, like a U or a C, or its '
        'arms are too thin), so one hole cannot be joined to all of its outline. Select a more compact patch where '
        'the hole goes: a square or an oblong of tiles, an L with a wide corner')
SEES = -1e-4         # tiles: the hole's middle is behind no outline edge (on an edge's line is fine: the strip
#                      gives such an edge a corner of the hole in front of it)
SAME = 0.6           # the middle of the outline's vertices is kept when it has this share of the best place's room
NARROW = 0.3         # tiles: with less room than this round the best place, there is no hole worth making
TRIES = 8            # places tried for a moved hole, best first; the first that builds clean is kept
APART = 0.2          # tiles between the places tried


def _room(points, p):
    """(distance from p to the nearest edge of the closed outline, negative outside it; the least distance p is in
    front of any edge's line: positive when p sees every edge from its inner side). points counter-clockwise."""
    near, front, inside = float('inf'), float('inf'), False
    x, y = p
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        ex, ey = bx - ax, by - ay
        ee = ex * ex + ey * ey
        if ee < 1e-18:
            continue
        f = min(max(((x - ax) * ex + (y - ay) * ey) / ee, 0.0), 1.0)
        near = min(near, math.hypot(x - ax - ex * f, y - ay - ey * f))
        front = min(front, (ex * (y - ay) - ey * (x - ax)) / math.sqrt(ee))
        if (ay > y) != (by > y) and x < ax + (y - ay) * ex / ey:
            inside = not inside
    return (near if inside else -near), front


def hole_place(points, tile):
    """Where the hole goes in an outline (XY points, counter-clockwise): ('middle', [the middle]) or ('moved',
    [places to try, best first]) or ('narrow' | 'bent', []).

    The group puts the hole at the middle of the outline's vertices, which is right for a patch that is about as
    wide as it is long. For an L of tiles that middle is in the notch: outside the faces, or against their edge,
    where the hole is tiny and the strip to it folds. The strip is a fan from the hole, so the hole belongs where it
    sees every side from in front with the most room: as far as it can be from every side's line. The middle is
    kept when it sees every side and has nearly that much room, so a square, a round patch, a T or an S is as it
    always was. A U or a C has no place that sees every side ('bent'); a patch under 0.6 tile across has no room
    ('narrow')."""
    n = len(points)
    mid = (sum(p[0] for p in points) / n, sum(p[1] for p in points) / n)
    lo_x, hi_x = min(p[0] for p in points), max(p[0] for p in points)
    lo_y, hi_y = min(p[1] for p in points), max(p[1] for p in points)
    span = max(hi_x - lo_x, hi_y - lo_y)
    step = span / 48.0
    found = []                                      # (merit, room, point): merit is the least of room and front
    widest = 0.0
    for i in range(49):
        for j in range(49):
            p = (lo_x + i * step, lo_y + j * step)
            room, front = _room(points, p)
            widest = max(widest, room)
            if min(room, front) > 0.0:
                found.append((min(room, front), room, p))
    found.sort(reverse=True)
    mid_room, mid_front = _room(points, mid)
    best_room = found[0][1] if found else 0.0
    if mid_front >= SEES * tile and mid_room >= NARROW * tile and mid_room >= SAME * best_room:
        return 'middle', [mid]
    if widest < NARROW * tile:
        return 'narrow', []
    places = []
    for merit, _room_here, p in found:
        if merit < NARROW * tile or len(places) >= TRIES:
            break
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) >= APART * tile for q in places):
            places.append(p)
    if not places:
        return ('middle', [mid]) if mid_front >= SEES * tile and mid_room >= NARROW * tile else ('bent', [])
    return 'moved', places


def _clean(context, guide):
    """True when the piece as it evaluates now has no Check Level Mesh fault."""
    from . import mesh_workshop
    return not mesh_workshop.piece_faults(context, guide)


def find_ground_opening(bm, M, t):
    """(loop verts, up) for the selection: ground faces (opened first; their outline is the hole) or the loop
    round a hole already in the ground. Refuses openings in walls (Live Cave from Opening takes those)."""
    from .edit_cave import find_opening
    loop, front = find_opening(bm, M, t, where='ground', check_facing=_refuse_unless_ground)
    _refuse_unless_ground(front)
    return loop, front


def _refuse_unless_ground(front):
    if front.z < -0.5:
        raise E.Refuse('That opening faces down (a ceiling or an underside), not up like ground. Live Drop Cave from '
                       'Ground starts on ground faces; if this is ground with its faces upside down, Match Facing '
                       'turns them up first')
    if front.z < 0.5:
        raise E.Refuse('That opening is in a wall or a steep slope, not the ground. Live Drop Cave from Ground starts '
                       'on ground faces (or the loop round a hole in the ground); Live Cave from Opening grows a '
                       'cave behind a wall')


class PS1_OT_live_drop_cave(bpy.types.Operator):
    """Start a live hole that drops into a cave below: select ground faces (they are opened) or the loop round a
hole in the ground; with nothing selected, a square of ground at the 3D cursor is opened. A transition strip runs from their outline to a regular hole (5 to 8 sides), with a lip or a
well wall round it, a shaft down and a round or square chamber at the bottom; everything is a live control in
Start Here, the inside skin only. Bake and Join welds it into the ground"""
    bl_idname = 'ps1.live_drop_cave'
    bl_label = 'Live Drop Cave from Ground'
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name='Start As', items=[(k, v[0], v[1]) for k, v in PRESETS.items()], default='BEAST',
                         description='Starting values measured from the games; every one stays a live control')
    sides: IntProperty(name='Sides', default=0, min=0, max=32,
                       description="Sides of the hole. 0: the preset's (8 for Beast Makers, 6 for Stone Hill)")
    depth: FloatProperty(name='Depth (tiles)', default=0.0, min=0.0, max=200.0,
                         description="Ground to the top of the chamber roof. 0: the preset's")
    transition: BoolProperty(name='Transition', default=True,
                             description='A strip of faces from the outline to a regular hole. Off: the hole is the '
                                         'outline itself')
    area: IntProperty(name='Ground Opened (tiles)', default=0, min=0, max=20,
                      description="With nothing selected: the square of ground opened at the 3D cursor, in tiles a "
                                  "side. 0: the preset's (3 for Beast Makers, 2 for Stone Hill)")

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.edit_only
    def execute(self, context):
        from .build_session import BuildSession
        from .live_from_edges import ATTACH
        api = core()
        src = context.edit_object
        ob, bm = E.begin(context)
        snap = bm.copy()
        try:
            t = E.tile_of(context, ob)
            M = ob.matrix_world
            from .edit_cave import nothing_selected, select_ground_at_cursor
            if nothing_selected(bm):
                size = self.area or PRESET_AREA.get(self.preset, 3)
                select_ground_at_cursor(bm, M, context.scene.cursor.location.copy(), t, size)
            loop, _up = find_ground_opening(bm, M, t)
            W = [M @ v.co for v in loop]
            if _signed_area_xy(W) < 0:                         # counter-clockwise seen from above
                W.reverse()
            c = sum(W, Vector()) / len(W)
            flat = [(p.x, p.y) for p in W]
            placed, places = hole_place(flat, t)
            if placed == 'narrow':
                raise E.Refuse('That patch of ground is too narrow for a hole: there is under 0.3 tile from its middle '
                               'to its edge anywhere. Select a patch at least a tile across where the hole goes '
                               '(Spyro\'s holes sit in 2 x 2 tiles or more)')
            if placed == 'bent':
                raise E.Refuse(BENT)
            span = max(max(p.x for p in W) - min(p.x for p in W), max(p.y for p in W) - min(p.y for p in W)) / t
            E.finish(ob, bm, select=[])                       # the hole is cut; nothing is left selected
        except E.Refuse as exc:
            E.restore(ob, snap)
            snap.free()
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        try:
            E.record(ob, 'live_drop_cave', self)
        except Exception:                                     # the edit history is a convenience only
            pass
        bpy.ops.object.mode_set(mode='OBJECT')
        values = dict(PRESETS[self.preset][2])
        if self.sides:
            values['Sides'] = self.sides
        if self.depth:
            values['Depth (tiles)'] = self.depth
        values['Transition'] = self.transition
        try:
            with BuildSession(context) as session:
                data = bpy.data.curves.new(src.name + ' Drop Cave', 'CURVE')
                data.dimensions = '3D'
                outline = data.splines.new('POLY')
                outline.points.add(len(W) - 1)
                outline.use_cyclic_u = True
                for pt, co in zip(outline.points, W):
                    q = co - c
                    pt.co = (q.x, q.y, q.z, 1.0)
                guide = bpy.data.objects.new(src.name + ' Drop Cave', data)
                for coll in src.users_collection:
                    coll.objects.link(guide)
                if not guide.users_collection:
                    api._link(context, guide)
                guide.matrix_world = Matrix.Translation(c)
                for o in context.selected_objects:
                    o.select_set(False)
                api._activate(context, guide)
                apply_to_curve(context, guide, tile=t, **values)
                guide[ATTACH] = src
                guide['ps1_piece_tile'] = t
                guide.update_tag(refresh={'DATA'})
                # Start clean: the first place and turn of the hole that builds with no Check Level Mesh fault. A hole
                # half as wide as its patch (one tile opened) has a corner all but on the line from the patch's
                # corner to the next corner of the hole, a triangle with next to no height; half a side's turn
                # clears it. A moved hole that is clean nowhere is refused; a hole at the middle is left as it was.
                mod = next(md for md in guide.modifiers if md.type == 'NODES')
                inputs = {name: api._iface_identifier(mod.node_group, name)
                          for name in ('Hole Offset X (tiles)', 'Hole Offset Y (tiles)', 'Hole Rotation')}
                # half a side first, then a quarter either way: a corner of the hole all but on a strip edge clears
                tries = [(place, turn) for place in places for turn in (0.0, 0.5, 0.25, 0.75)]

                def first_clean():
                    for place, turn in tries:
                        if placed == 'moved':
                            api.gn_set(mod, inputs['Hole Offset X (tiles)'], (place[0] - c.x) / t)
                            api.gn_set(mod, inputs['Hole Offset Y (tiles)'], (place[1] - c.y) / t)
                        api.gn_set(mod, inputs['Hole Rotation'], turn)
                        guide.update_tag(refresh={'DATA'})
                        if _clean(context, guide):
                            return turn
                    return None
                turned = first_clean()
                # Transition off makes the hole the outline itself, and the rim's rings the outline drawn in
                # towards its middle: where the outline turns inward such a ring passes beside the outline's own
                # edge (T-junctions; chain 22 of the live chain sweep, seed 13). Nothing clean so: the transition
                # strip is turned on and the hole tried again
                strip = False
                if turned is None and not self.transition:
                    flag = api._iface_identifier(mod.node_group, 'Transition')
                    api.gn_set(mod, flag, True)
                    turned = first_clean()
                    strip = turned is not None
                    if not strip:
                        api.gn_set(mod, flag, False)
                if turned is None:
                    if placed == 'moved':
                        raise ValueError(BENT)
                    api.gn_set(mod, inputs['Hole Rotation'], 0.0)
                    guide.update_tag(refresh={'DATA'})
                session.commit()
        except (ValueError, RuntimeError, OSError) as exc:
            api._activate(context, src)
            bpy.ops.object.mode_set(mode='EDIT')
            E.restore(src, snap)
            snap.free()
            self.report({'WARNING' if str(exc) == BENT else 'ERROR'}, str(exc))
            return {'CANCELLED'}
        snap.free()
        moved = (' (the hole is where the patch has the most room, not at its middle: Hole Offset X and Y move it)'
                 if placed == 'moved' else '')
        if strip:
            moved += (' (Transition is on: with the outline itself as the hole, its rim passed beside the outline where '
                      'it turns inward)')
        if turned:
            moved += f' (the hole is turned {"half" if turned == 0.5 else "a quarter of"} a side to clear the outline: Hole Rotation)'
        elif turned is None:
            moved += ('. As it stands the piece has a Check Level Mesh fault (a face too thin, or one over another): '
                      'try Sides, Hole Radius or Hole Rotation')
        self.report({'WARNING' if turned is None else 'INFO'},
                    f'{guide.name}: {PRESETS[self.preset][0]} in an outline of {len(W)} vertices, '
                    f'{span:.1f} tiles across{moved}. Shape it in Start Here (Sides, Rim, Depth, Chamber); Bake '
                    f'and Join welds it into {src.name}')
        return {'FINISHED'}


CLASSES = (PS1_OT_live_drop_cave,)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
