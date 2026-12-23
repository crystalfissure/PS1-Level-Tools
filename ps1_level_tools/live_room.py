# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Room / Hall: an enclosed room built on a plan curve, the way Spyro 1 to 3 build their houses, halls
and cave chambers.

The plan is a closed curve and its points are the handles: drag a point and the wall goes with it. Whatever the
plan's size, the faces stay about a tile across (the levels' faces grow with the room's area, never their size):

- WALLS: a column per Column Width round the plan (every plan point is a column edge, so corners stay corners) and
  rows of about Row Height, with a row line at Door Height;
- FLOOR: a 1-tile grid between the plan's four corners when the plan is a four-sided box (Stone Hill's house, the
  Twilight Harbor sheds), or rings a tile apart that halve their faces going in, through one triangle wedge per
  removed face, down to a small fan of 12 or fewer in the middle (Sunrise Spring's round house: 24 outside, 12
  inside). This "ring-step fill" replaces the fan of long thin triangles a poke or a cap would make;
- CEILING: open, flat (the floor's fill turned over), or a dome of rings from the top of the wall up to an apex fan
  or an opening (Round Roof 0 is a hipped roof, 1 a round dome);
- DOORWAYS: whole wall columns taken out below Door Height, up to eight, placed round the plan by length, each Door
  Width wide or its own width;
- OUTER SKIN (off by default, the way caves are built: their outside is never seen): walls Skin Thickness further
  out, a roof that follows the ceiling or a flat walkable one, and reveals joining the two at every doorway (jambs,
  a soffit and a threshold). The foot stays open where the room meets the ground (RULEBOOK 46a). Where the plan's
  outside is too tight for the thickness, the skin thins rather than folds: in a gentle dent, across a notch (the
  reach rule against the plan facing back), and at a sharp inside corner, whose fold is held short of the next
  corner (a staircase of one-tile steps fitted from grid faces).

Fitted on a mesh in Edit Mode (Fit the Selection), the plan is the selection's outline and keeps its heights: each
wall column stands on the outline's own vertices, its foot at the floor's height there (the ceiling a Wall Height
above the highest floor), each run of edges marked with Mark Cave Entrance is a doorway, and Bake and Join welds the
room into that mesh.

One shell inside (every face looks into the room) and one outside; quads, with triangles only where a ring halves
or at the apex; no n-gons, nothing hidden. The group is built by script on demand, so a saved file keeps working
without the add-on; live refresh carries files forward when VERSION changes."""
import math
from collections import namedtuple

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty

from . import contract
from . import node_cache
from .live_revolve import _NB
from .package import core

VERSION = 18         # 18: measure clearance at each eave
                     # 17: grid courtyard and split route
                     # 16: regular floor through height edits and clean quad pairs along the wall
                     # 15: shallow sunken floor on level grid plans
                     # 14: optional eaves on grid roofs
                     # 13: local lintels and an optional cave floor matched to the vault grid
                     # 1: the first version; 2: Columns Per Side; 3: up to eight doorways; 4: Gable and Vault; 5: Rock Roughness; 6: Hip
                     # 7: each doorway's own width; the wall's foot follows the plan's heights (a sloping floor)
                     # 8: Cave Vault, a vault for any plan
                     # 9: an Outer Skin thins where its outside would reach across a notch (the reach rule)
                     # 10: a wide column's corner-snap margin stays within the local corner spacing
                     # 11: the inside-corner warning distinguishes Cave Vault from the other ceilings
GROUP = 'PS1 Live · Room'
MARKER = 'ps1_live_room'
ASSET_ID = 'live_room'
CENTRE = 12          # a ring halves only while it has more faces than this: dome tops end in fans of 8 to 12
SHARP = 0.35         # radians: a turn at a plan point sharper than this is a corner, gentler a curve
SKIN_SHARE = 0.75    # an Outer Skin's outside point reaches at most this share of the plan's outside reach there
SHORTEST = 0.6       # ... and only when its faces would be narrower than this share of the Column Width
MAX_HALVINGS = 6
FILLS = ('Auto', 'Grid', 'Rings')
CEILINGS = ('Open', 'Flat', 'Dome', 'Gable', 'Vault', 'Hip', 'Cave Vault')
CAVE_MARGIN = 0.45   # Cave Vault: its grid keeps a cell only when every part of it is this share of a column clear of the plan
CAVE_PASSES = 6      # ... and drops cells that touch another only at a corner, this many times over
SKIN_ROOFS = ('Follow', 'Flat')
DOORS = 8

SOCKETS = (
    # name, type, default, lo, hi, description
    ('Floor Fill', 'NodeSocketMenu', None, None, None,
     "Auto fits a grid to four straight convex sides. Grid also fills irregular outlines with square cells "
     "and a fitted border. Rings suits round rooms. For a Cave Vault, Vault Floor can supply the grid."),
    ('Column Width (tiles)', 'NodeSocketFloat', 1.0, 0.25, 10.0,
     "About how wide each wall column and each floor face is. Spyro's rooms keep their faces about a tile across "
     "whatever the room's size: a bigger plan gets more faces, never bigger ones"),
    ('Columns Per Side', 'NodeSocketInt', 0, 0, 32,
     "0: each side of the plan gets as many columns as fit at Column Width. 1 or more: exactly that many columns on "
     "every side, whatever its length, and the floor's rings follow suit (a small room with the fewest faces: a "
     "5-sided plan at 1 is 5 wall columns round a 5-triangle floor)"),
    ('Floor', 'NodeSocketBool', True, None, None, "A floor inside the room. Off: open, for a room whose floor is the "
                                                  "level's own ground"),
    ('Vault Floor', 'NodeSocketBool', False, None, None,
     "Fill a Cave Vault floor with grid cells that follow the wall heights. Keep clear corners as quads. "
     "Switch off and use Auto or Rings for the usual fill. Existing floor faces keep their own geometry."),
    ('Local Lintels', 'NodeSocketBool', True, None, None,
     "End a thin upper wall course beside its doorway. The jambs and the height of the opening stay fixed. "
     "Switch off to run the door cut around the whole wall."),
    ('Wall Height (tiles)', 'NodeSocketFloat', 2.0, 0.25, 100.0,
     "Floor to the top of the straight wall, where a dome springs from. Spyro: box buildings 1.6 to 2.8, round halls "
     "2.3 to 4.6, cave chambers 1.4 to 3.8"),
    ('Row Height (tiles)', 'NodeSocketFloat', 1.0, 0.25, 10.0, "About how tall each wall row is, and how far apart "
                                                               "the rings of a dome are"),
    ('Rock Roughness (tiles)', 'NodeSocketFloat', 0.0, 0.0, 2.0,
     "Push the walls and ceiling in and out, the way Spyro's cave chambers are rough rock rather than built walls. "
     "The foot of the wall stays on the plan, and the push is kept under half a column and a third of the "
     "Skin Thickness, so nothing folds"),
    ('Rock Variation', 'NodeSocketInt', 0, 0, 10000, 'A different pattern of Rock Roughness'),
    ('Door Height (tiles)', 'NodeSocketFloat', 2.0, 0.25, 100.0,
     "How tall the doorways are. The walls get a row line at this height. At the Wall Height or above, a doorway "
     "goes up to the top of the wall"),
    ('Doorways', 'NodeSocketInt', 1, 0, DOORS, "How many doorways (whole wall columns taken out below Door Height)"),
    ('Door Width (tiles)', 'NodeSocketFloat', 2.0, 0.25, 50.0,
     "How wide every doorway is, rounded to whole wall columns. Spyro: about 2 to 2.5; Crush's Dungeon 1.43"),
    ('Door 1 Position', 'NodeSocketFloat', 0.125, 0.0, 1.0,
     "Where doorway 1 is round the plan, by length: 0 is the plan's first point, 0.5 half way round"),
    ('Door 2 Position', 'NodeSocketFloat', 0.625, 0.0, 1.0, "Where doorway 2 is round the plan"),
    ('Door 3 Position', 'NodeSocketFloat', 0.375, 0.0, 1.0, "Where doorway 3 is round the plan"),
    ('Door 4 Position', 'NodeSocketFloat', 0.875, 0.0, 1.0, "Where doorway 4 is round the plan"),
    ('Door 5 Position', 'NodeSocketFloat', 0.0625, 0.0, 1.0, "Where doorway 5 is round the plan"),
    ('Door 6 Position', 'NodeSocketFloat', 0.5625, 0.0, 1.0, "Where doorway 6 is round the plan"),
    ('Door 7 Position', 'NodeSocketFloat', 0.3125, 0.0, 1.0, "Where doorway 7 is round the plan"),
    ('Door 8 Position', 'NodeSocketFloat', 0.8125, 0.0, 1.0, "Where doorway 8 is round the plan"),
) + tuple(
    (f'Door {d + 1} Width (tiles)', 'NodeSocketFloat', 0.0, 0.0, 50.0,
     f"How wide doorway {d + 1} is, rounded to whole wall columns. 0: the Door Width. Fit the Selection sets it to "
     "the length of the run of edges marked with Mark Cave Entrance that made the doorway") for d in range(DOORS)
) + (
    ('Ceiling', 'NodeSocketMenu', None, None, None,
     "Open: no ceiling (a court, a ruin, or a room under the level's own roof). Flat: the floor's fill turned over at "
     "the top of the wall. Dome: rings from the top of the wall up to an apex (a small fan) or an opening. Gable "
     "(a pitched roof) and Vault (a barrel roof) run along a box plan's longer sides, and its end walls rise to "
     "meet them. Hip: a roof that rises from all four walls to a ridge along the longer sides, the walls level. On "
     "a plan that is not a box these three make a Dome. Cave Vault: any plan (an L, a T, a U, a cave's outline): a "
     "grid about a column a face, rising from the top of the wall toward the centre, up to Roof Height according "
     "to the distance from the walls"),
    ('Roof Height (tiles)', 'NodeSocketFloat', 1.5, 0.0, 100.0,
     "Dome: top of the wall to the apex. Gable and Vault: top of the long walls to the ridge. Cave Vault: top of the "
     "wall to the vault's highest point, the furthest from the walls"),
    ('Round Roof', 'NodeSocketFloat', 1.0, 0.0, 1.0, "Dome: 0 a straight, hipped roof; 1 a round dome"),
    ('Roof Opening (tiles)', 'NodeSocketFloat', 0.0, 0.0, 100.0,
     "Radius of an opening at the top of a dome or of a ring-filled ceiling (Sunrise Spring's oculus). 0: a small fan "
     "of triangles at the apex. Not with a Flat Skin Roof"),
    ('Outer Skin', 'NodeSocketBool', False, None, None,
     "An outside layer: walls round the room and a roof over it, joined to the inside at the doorways. Spyro's "
     "buildings mostly have one; its caves mostly do not (their outside is never seen)"),
    ('Skin Thickness (tiles)', 'NodeSocketFloat', 1.0, 0.1, 20.0,
     "How far out the outside walls stand, and how far above the ceiling the roof is. Spyro: 0.25 to 2"),
    ('Skin Roof', 'NodeSocketMenu', None, None, None,
     "Follow: the roof follows the ceiling, Skin Thickness above it (Sunrise Spring's walkable dome). Flat: a flat "
     "walkable roof Skin Thickness above the highest point inside (Stone Hill's house)"),
    ('Floor Role', 'NodeSocketInt', contract.ROLES.index('floor'), 0, len(contract.ROLES) - 1,
     'Surface role of the faces inside that point up: ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES))),
    ('Wall Role', 'NodeSocketInt', contract.ROLES.index('rock'), 0, len(contract.ROLES) - 1,
     'Surface role of the walls and the ceiling inside'),
    ('Outside Role', 'NodeSocketInt', contract.ROLES.index('exterior'), 0, len(contract.ROLES) - 1,
     'Surface role of the outside walls'),
    ('Roof Role', 'NodeSocketInt', contract.ROLES.index('paving'), 0, len(contract.ROLES) - 1,
     'Surface role of the outside faces that point up (the roof)'),
    ('Tint', 'NodeSocketColor', (0.5, 0.5, 0.5, 1.0), None, None, 'Base vertex colour (0.5 grey is neutral in PS1 '
                                                                   'encoding)'),
    ('Shade Underside', 'NodeSocketFloat', 0.65, 0.0, 1.0, 'Tint multiplier for faces that point down (the ceiling); '
                                                           'faces between level and down are blended'),
    ('Tile Size', 'NodeSocketFloat', 2.048, 0.001, 2048.0, 'Scene units per tile'),
    ('Material', 'NodeSocketMaterial', None, None, None, ''),
    ('Roof Overhang (tiles)', 'NodeSocketFloat', 0., 0., 0.75,
     'Project a rim beyond straight, convex four-sided walls with a grid roof. Zero keeps the roof flush. '
     'Requires Outer Skin and a closed roof without an opening. Cave Vault keeps its own outline.'),
    ('Basin Depth (tiles)', 'NodeSocketFloat', 0., 0., .8,
     'Lower the middle of a level grid floor. Needs four straight convex sides and at least 8 cells each way. '
     'Two sloping rows connect it to the level rim. Short cells limit depth. Fitted floor faces keep their heights.'),
    ('Room Centre', 'NodeSocketMenu', None, None, None,
     'A covered walk around an open court or a solid island. Use a level four-sided grid and a flat ceiling, '
     'with Floor on and Outer Skin off. Requires at least 10 cells each way for Courtyard or 8 for Split Route.'),
    ('Walkway Width (cells)', 'NodeSocketInt', 3, 2, 4,
     'Number of grid cells around the centre. Small plans limit the width to leave space for the middle.'),
    ('Island Shift (cells)', 'NodeSocketInt', 0, -1, 1,
     'Split Route only. Move the island one cell left or right while leaving two cells on the narrower side.'),
)
PANELS = (
    ('Plan', 'How the plan curve is filled', False, ('Floor Fill', 'Column Width (tiles)', 'Columns Per Side', 'Floor', 'Vault Floor',
                                                     'Basin Depth (tiles)')),
    ('Routes', 'Walk around a court or an island', False,
     ('Room Centre', 'Walkway Width (cells)', 'Island Shift (cells)')),
    ('Walls', 'How tall the walls are and their rows', False,
     ('Wall Height (tiles)', 'Row Height (tiles)', 'Door Height (tiles)', 'Local Lintels', 'Rock Roughness (tiles)', 'Rock Variation')),
    ('Doorways', 'Openings in the wall, round the plan by length', False,
     ('Doorways', 'Door Width (tiles)') + tuple(f'Door {d + 1} Position' for d in range(DOORS))),
    ('Door Widths', "Each doorway's own width (0: the Door Width)", True,
     tuple(f'Door {d + 1} Width (tiles)' for d in range(DOORS))),
    ('Ceiling','Over the room', False, ('Ceiling', 'Roof Height (tiles)', 'Round Roof', 'Roof Opening (tiles)')),
    ('Outer Skin', 'An outside layer round the room', True, ('Outer Skin', 'Skin Thickness (tiles)', 'Skin Roof',
                                                           'Roof Overhang (tiles)')),
    ('Roles', 'The surface role each kind of face gets', True, ('Floor Role', 'Wall Role', 'Outside Role', 'Roof Role')),
    ('Surface', 'Vertex colour, shading, tile size and material', True,
     ('Tint', 'Shade Underside', 'Tile Size', 'Material')),
)
MENUS = {'Floor Fill': FILLS, 'Ceiling': CEILINGS, 'Skin Roof': SKIN_ROOFS,
         'Room Centre': ('Clear', 'Courtyard', 'Split Route')}
MENU_DEFAULTS = {'Floor Fill': 'Auto', 'Ceiling': 'Flat', 'Skin Roof': 'Follow', 'Room Centre': 'Clear'}

# Starting points measured from the games (tiles; the rooms study's templates). Plan: ('BOX', width, length),
# ('ROUND', radius) or ('BLOB', [(x, y), ...] counter-clockwise). Every value stays a live input afterwards.
def linked_plan(width=2., flare=True):
    """Two six-tile halls on one outline. Mirror one side to centre the end doors by perimeter distance."""
    flare = float(flare)
    h = width / 2
    side = [(3., -7.), (3., -2.), (h + flare, -2.), (h, -2. + flare),
            (h, 2. - flare), (h + flare, 2.), (3., 2.), (3., 7.)]
    if not flare:
        side = [side[i] for i in (0, 1, 3, 4, 6, 7)]
    points = [(-3., -7.), *side, *((-x, y) for x, y in reversed(side[1:]))]
    perimeter = sum(math.dist(a, b) for a, b in zip(points, points[1:] + points[:1]))
    return ('POINTS', points), {'Door 1 Position': 3. / perimeter, 'Door 2 Position': .5 + 3. / perimeter}


def room_network(wings=4, depth=4, width=2.):
    """Walk the outside of each arm in order. The common hall has no internal walls or overlapping floors."""
    half = width / 2
    tip = 6 + depth
    arm = [(-3, -3), (-half, -3), (-half, -6), (-3, -6), (-3, -tip),
           (3, -tip), (3, -6), (half, -6), (half, -3)]
    points = []
    exits = []
    for side in range(4):
        if side < wings:
            exits.append(len(points) + 4)
            points.extend(arm)
        else:
            points.append(arm[0])
        arm = [(-y, x) for x, y in arm]
    return entrance_plan(points, exits)


def _handed_plan(points, exits, mirror):
    """Keep the winding and door order when mirroring a standalone outline."""
    if mirror:
        points = [(-x, y) for x, y in reversed(points)]
        exits = [(len(points) - 2 - i) % len(points) for i in exits]
    return entrance_plan(points, exits)


def winding_plan(offset=3, mirror=False):
    """Three chambers with two oblique links. Keep the entrance and exit on the same axis."""
    x, y = -offset / 2, offset / 2
    right = [(x + 3, -10), (x + 3, -6), (x + 1.75, -6), (y + 1.75, -2),
             (y + 3, -2), (y + 3, 2), (y + 1.75, 2), (x + 1.75, 6), (x + 3, 6), (x + 3, 10)]
    left = [(x - 3, 10), (x - 3, 6), (x - 1.75, 6), (y - 1.75, 2),
            (y - 3, 2), (y - 3, -2), (y - 1.75, -2), (x - 1.75, -6), (x - 3, -6), (x - 3, -10)]
    return _handed_plan(right + left, [19, 9], mirror)


def grotto_plan(mirror=False):
    """A rock spur screens the side room from the southern door. Enter round the north end."""
    points = [(-5, -6), (1, -6), (1, 1), (4, 1), (4, -3), (5, -4), (8, -4),
              (9, -3), (9, 2), (7, 4), (1, 4), (1, 6), (-5, 6), (-6, 4), (-6, -4)]
    return _handed_plan([(x - 1.5, y) for x, y in points], [0, 11], mirror)


def entrance_plan(points, exits):
    """Locate doors by distance around the final plan, not by control-point index."""
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:] + points[:1])]
    doors = {'Doorways': len(exits)}
    for i, edge in enumerate(exits, 1):
        doors[f'Door {i} Position'] = (sum(lengths[:edge]) + lengths[edge] / 2) / sum(lengths)
    return ('POINTS', points), doors


def porch_plan(depth=1):
    """A sheltered entrance with diagonal cheeks and a flat landing between them."""
    return entrance_plan([(-4, -4), (-2.5, -4), (-1.5, -4 + depth), (1.5, -4 + depth),
                          (2.5, -4), (4, -4), (4, 3), (3, 4), (-3, 4), (-4, 3)], [2, 7])


PRESETS = {
    'SMALL_ROOM': (
        "Small Room (any sides)", "A small room on a plan of 3 to 12 straight sides (set Sides and Size), one column "
        "per side and one row: the fewest faces a closed room can have. Raise Columns Per Side or set it to 0 for more",
        ('POLYGON', 5, 2.5), {
            'Columns Per Side': 1, 'Wall Height (tiles)': 1.75, 'Row Height (tiles)': 1.75,
            'Door Height (tiles)': 1.75, 'Doorways': 1,
            'Door Width (tiles)': 2.0, 'Door 1 Position': 0.1, 'Ceiling': 'Flat', 'Outer Skin': False}),
    'BOX_ROOM': (
        "Box Room (any size)", "A plain box room, Width by Length (set them below), walls 3, a barrel vault rising 1 "
        "over the shorter span and a doorway in the middle of each end: a room to cut and edit as you like",
        ('BOX', 8.0, 10.0), {
            'Wall Height (tiles)': 3.0, 'Door Height (tiles)': 2.5, 'Doorways': 2, 'Door Width (tiles)': 2.0,
            'Ceiling': 'Vault', 'Roof Height (tiles)': 1.0, 'Outer Skin': False}),
    'STONE_HILL_HOUSE': (
        "Box House (Stone Hill)", "Spyro 1 Stone Hill house: a 9 x 7 box, walls 1.7, a flat ceiling, a doorway on "
        "each long side and an outer skin 1.2 out with a flat walkable roof", ('BOX', 9.0, 7.0), {
            'Wall Height (tiles)': 1.7, 'Door Height (tiles)': 1.7, 'Doorways': 2, 'Door Width (tiles)': 2.0,
            'Door 1 Position': 0.125, 'Door 2 Position': 0.625, 'Ceiling': 'Flat', 'Outer Skin': True,
            'Skin Thickness (tiles)': 1.2, 'Skin Roof': 'Flat'}),
    'HARBOR_SHED': (
        "Harbor Shed (Twilight Harbor)", "Spyro 1 Twilight Harbor shed: a 10 x 6 box, walls 1.75, a flat ceiling and "
        "a thin skin (0.5) with a flat roof", ('BOX', 10.0, 6.0), {
            'Wall Height (tiles)': 1.75, 'Door Height (tiles)': 1.5, 'Doorways': 1, 'Door Width (tiles)': 2.5,
            'Door 1 Position': 0.15, 'Ceiling': 'Flat', 'Outer Skin': True, 'Skin Thickness (tiles)': 0.5,
            'Skin Roof': 'Flat'}),
    'DESERT_TEMPLE': (
        "Temple Hall (Desert Ruins)", "Spyro 3 Desert Ruins temple: a 10.5 x 5.4 box, walls 5.25, a flat ceiling and "
        "a thick skin (2) with a flat roof", ('BOX', 10.5, 5.4), {
            'Wall Height (tiles)': 5.25, 'Door Height (tiles)': 3.0, 'Doorways': 1, 'Door Width (tiles)': 3.0,
            'Door 1 Position': 0.125, 'Ceiling': 'Flat', 'Outer Skin': True, 'Skin Thickness (tiles)': 2.0,
            'Skin Roof': 'Flat'}),
    'ROUND_HOUSE': (
        "Round House (Sunrise Spring)", "Spyro 3 Sunrise Spring round house: about 3.8 round (24 columns), walls 1.5, "
        "a dome to 3.7 with an oculus, two 2 x 2.1 doorways and a walkable dome roof 1.6 above", ('ROUND', 3.8), {
            'Wall Height (tiles)': 1.5, 'Door Height (tiles)': 2.1, 'Doorways': 2, 'Door Width (tiles)': 2.0,
            'Door 1 Position': 0.0, 'Door 2 Position': 0.5, 'Ceiling': 'Dome', 'Roof Height (tiles)': 2.2,
            'Round Roof': 1.0, 'Roof Opening (tiles)': 0.75, 'Outer Skin': True, 'Skin Thickness (tiles)': 1.6,
            'Skin Roof': 'Follow'}),
    'POT_HALL': (
        "Pot Hall (Icy Speedway)", "Spyro 2 Icy Speedway pot hall: about 6 round, walls 2.8, a tall dome to 6.8 and a "
        "skin 1.5 out", ('ROUND', 6.0), {
            'Wall Height (tiles)': 2.8, 'Door Height (tiles)': 2.8, 'Doorways': 1, 'Door Width (tiles)': 3.2,
            'Door 1 Position': 0.0, 'Ceiling': 'Dome', 'Roof Height (tiles)': 4.0, 'Round Roof': 1.0,
            'Outer Skin': True, 'Skin Thickness (tiles)': 1.5, 'Skin Roof': 'Follow'}),
    'ARENA': (
        "Arena (Crush's Dungeon)", "Spyro 2 Crush's Dungeon: about 14.6 round, walls 3.5, a low dome to an opening "
        "for the central column, eight narrow doorways 3.3 high and no outside", ('ROUND', 14.6), {
            'Wall Height (tiles)': 3.5, 'Door Height (tiles)': 3.3, 'Doorways': 8, 'Door Width (tiles)': 1.43,
            'Door 1 Position': 0.0, 'Door 2 Position': 0.25, 'Door 3 Position': 0.5, 'Door 4 Position': 0.75,
            'Door 5 Position': 0.125, 'Door 6 Position': 0.375, 'Door 7 Position': 0.625, 'Door 8 Position': 0.875,
            'Ceiling': 'Dome', 'Roof Height (tiles)': 2.5, 'Round Roof': 0.6, 'Roof Opening (tiles)': 2.0,
            'Outer Skin': False}),
    'TOWER_ROOM': (
        "Tower Room (Lofty Castle)", "Spyro 1 Lofty Castle tower room: about 5 round, tall walls 7, a flat ceiling "
        "and a skin 1.2 out", ('ROUND', 5.0), {
            'Wall Height (tiles)': 7.0, 'Door Height (tiles)': 3.3, 'Doorways': 2, 'Door Width (tiles)': 3.3,
            'Door 1 Position': 0.0, 'Door 2 Position': 0.5, 'Ceiling': 'Flat', 'Outer Skin': True,
            'Skin Thickness (tiles)': 1.2, 'Skin Roof': 'Flat'}),
    'DOME_CAVE': (
        "Dome Cave (Beast Makers)", "Spyro 1 Beast Makers dome cave: about 3.9 round, walls 1.9, a dome to 3.0, a wide "
        "low mouth and no outside", ('ROUND', 3.9), {
            'Wall Height (tiles)': 1.9, 'Door Height (tiles)': 1.9, 'Doorways': 1, 'Door Width (tiles)': 4.5,
            'Door 1 Position': 0.0, 'Ceiling': 'Dome', 'Roof Height (tiles)': 1.1, 'Round Roof': 0.8,
            'Outer Skin': False, 'Floor Role': 'floor', 'Wall Role': 'rock'}),
    'LOW_CAVE': (
        "Low Cave Chamber (High Caves)", "Spyro 1 High Caves chamber: an organic plan about 11 across, short walls "
        "1.4 into a low vault to 2.3, two mouths and no outside",
        ('BLOB', [(5.5, 0.0), (4.6, 3.6), (1.2, 5.6), (-2.8, 5.0), (-5.6, 1.4), (-5.0, -2.6), (-1.8, -5.4),
                  (2.6, -4.9)]), {
            'Wall Height (tiles)': 1.4, 'Door Height (tiles)': 1.4, 'Doorways': 2, 'Door Width (tiles)': 2.5,
            'Door 1 Position': 0.05, 'Door 2 Position': 0.55, 'Ceiling': 'Dome', 'Roof Height (tiles)': 0.9,
            'Round Roof': 0.4, 'Outer Skin': False}),
    'TALL_CAVE': (
        "Tall Cave Hall (Glimmer)", "Spyro 2 Glimmer cave hall: an organic plan about 8 x 11, vertical walls 4.1 to "
        "a flat ceiling and no outside",
        ('BLOB', [(4.0, -1.0), (3.6, 3.4), (1.0, 5.6), (-2.6, 4.8), (-4.0, 1.0), (-3.4, -3.6), (-0.6, -5.4),
                  (2.8, -4.4)]), {
            'Wall Height (tiles)': 4.1, 'Door Height (tiles)': 2.5, 'Doorways': 1, 'Door Width (tiles)': 2.0,
            'Door 1 Position': 0.1, 'Ceiling': 'Flat', 'Outer Skin': False}),
    'CAVE_CHAMBER': (
        "Cave Chamber (any floor)", "A cave over a floor of any shape (an L, a T, a U, a winding outline): rock walls 3 "
        "high, a Cave Vault rising 1 more the further from the walls, no outside. Fitted on floor faces, each run of "
        "edges marked with Mark Cave Entrance is a mouth",
        ('BLOB', [(5.0, 0.0), (3.6, 3.0), (0.0, 2.3), (-3.6, 3.3), (-5.2, 0.3), (-3.6, -3.0), (0.0, -2.4),
                  (3.6, -3.2)]), {
            'Wall Height (tiles)': 3.0, 'Door Height (tiles)': 2.5, 'Doorways': 1, 'Door Width (tiles)': 2.0,
            'Door 1 Position': 0.15, 'Ceiling': 'Cave Vault', 'Roof Height (tiles)': 1.0, 'Outer Skin': False,
            'Floor Role': 'floor', 'Wall Role': 'rock', 'Vault Floor': True}),
    'ROUND_HUT': (
        "Round Hut (Terrace Village)", "Spyro 1 Terrace Village's medium hut: about 4.44 tiles from centre to "
        "outer wall and 5.02 to the peak of its conical roof. A doorway opens onto the level floor; Roof Height "
        "sets the pitch", ('ROUND', 4.06), {
            'Floor': False, 'Column Width (tiles)': 1.6, 'Wall Height (tiles)': 1.875, 'Door Height (tiles)': 1.875,
            'Doorways': 1, 'Door Width (tiles)': 3.2, 'Door 1 Position': 0.875, 'Ceiling': 'Dome', 'Round Roof': 0.0,
            'Roof Height (tiles)': 2.77, 'Outer Skin': True, 'Skin Thickness (tiles)': 0.375}),
    'GABLED_LODGE': (
        "Gabled Lodge", "A compact through-house with two aligned doors, a pitched ceiling and an exterior roof "
        "that follows the ridge", ('BOX', 6.0, 8.0), {
            'Wall Height (tiles)': 2.5, 'Door Height (tiles)': 2., 'Doorways': 2, 'Door Width (tiles)': 2.,
            'Door 1 Position': 3 / 28, 'Door 2 Position': 17 / 28, 'Ceiling': 'Gable', 'Roof Height (tiles)': 1.5,
            'Outer Skin': True, 'Skin Thickness (tiles)': .5, 'Skin Roof': 'Follow'}),
    'LINKED_HALLS': (
        "Linked Halls", "Two vaulted rooms sharing one floor plan, with a flared passage between them",
        linked_plan()[0], {
            'Wall Height (tiles)': 2.5, 'Door Height (tiles)': 2., 'Doorways': 2, 'Door Width (tiles)': 2.,
            **linked_plan()[1], 'Ceiling': 'Cave Vault', 'Vault Floor': True, 'Roof Height (tiles)': 1.,
            'Outer Skin': False}),
}

LODGE_ROOFS = {'HIP_LODGE': ('Hipped Lodge', 'Hip', 'Four sloping faces meet at a short ridge'),
               'VAULT_LODGE': ('Barrel Lodge', 'Vault', 'A faceted barrel roof covers the through-route')}
for _key, (_name, _shape, _description) in LODGE_ROOFS.items():
    PRESETS[_key] = (_name, _description, ('BOX', 6., 8.),
                     {**PRESETS['GABLED_LODGE'][3], 'Ceiling': _shape})
LODGES = {'GABLED_LODGE', *LODGE_ROOFS, 'EAVES_HOUSE'}
PRESETS['EAVES_HOUSE'] = (
    'Eaves House', 'A hipped through-house with a projecting roof and a shaded underside', ('BOX', 6., 8.),
    {**PRESETS['HIP_LODGE'][3], 'Roof Overhang (tiles)': .5})
PRESETS['ROOM_NETWORK'] = (
    'Room Network', 'A central hall linked to three or four wings on a single editable plan', room_network()[0],
    {**PRESETS['LINKED_HALLS'][3], **room_network()[1]})
PRESETS['PORCH_HOUSE'] = (
    'Porch House', 'A recessed front door, angled cheeks and a clipped rear wall under a shallow vault',
    porch_plan()[0], {**PRESETS['LINKED_HALLS'][3], **porch_plan()[1], 'Outer Skin': True,
                      'Door Width (tiles)': 2.5, 'Skin Thickness (tiles)': .75, 'Column Width (tiles)': 1.5,
                      'Skin Roof': 'Follow',
                      'Roof Height (tiles)': .5})



LAYOUT_FIELDS = {
    'WINDING_CHAMBERS': ('chamber_offset', 'mirror_plan'),
    'HIDDEN_GROTTO': ('mirror_plan',),
    'SUNKEN_HALL': ('basin_depth',),
    'COURTYARD': ('walkway_width',),
    'SPLIT_ROUTE': ('walkway_width', 'island_shift'),
}
PRESETS['WINDING_CHAMBERS'] = (
    'Winding Chambers', 'Three rooms with diagonal passages. Move the middle room sideways with Chamber Offset',
    winding_plan()[0], {**PRESETS['LINKED_HALLS'][3], **winding_plan()[1],
                       'Column Width (tiles)': 1.2, 'Door Width (tiles)': 2.6})
PRESETS['HIDDEN_GROTTO'] = (
    'Hidden Grotto', 'Follow the main path, then double back behind the rock spur to find a side room',
    grotto_plan()[0], {**PRESETS['LINKED_HALLS'][3], **grotto_plan()[1], 'Wall Role': 'rock',
                      'Column Width (tiles)': 1.42, 'Door Width (tiles)': 2.6, 'Roof Height (tiles)': 1.5})
PRESETS['SUNKEN_HALL'] = (
    'Sunken Hall', 'A low central floor surrounded by a level rim and four sloping approaches',
    ('BOX', 10., 12.), {'Wall Height (tiles)': 3., 'Door Height (tiles)': 2., 'Doorways': 2,
                        'Door Width (tiles)': 2., 'Door 1 Position': 5 / 44, 'Door 2 Position': 27 / 44,
                        'Ceiling': 'Flat', 'Outer Skin': False, 'Basin Depth (tiles)': .75})


LOOP_ROOMS = {'COURTYARD', 'SPLIT_ROUTE'}
PRESETS['COURTYARD'] = (
    'Courtyard', 'A covered walk joins four corner bays around a court open to the sky', ('BOX', 14., 14.),
    {'Wall Height (tiles)': 3., 'Door Height (tiles)': 2., 'Doorways': 4, 'Door Width (tiles)': 2.,
     'Door 1 Position': .125, 'Door 2 Position': .625, 'Door 3 Position': .375, 'Door 4 Position': .875,
     'Ceiling': 'Flat', 'Room Centre': 'Courtyard', 'Walkway Width (cells)': 3, 'Outer Skin': False})
PRESETS['SPLIT_ROUTE'] = (
    'Split Route', 'Two routes around a solid island meet before the exit', ('BOX', 10., 14.),
    {'Wall Height (tiles)': 3.25, 'Door Height (tiles)': 2., 'Doorways': 2, 'Door Width (tiles)': 2.,
     'Door 1 Position': 5 / 48, 'Door 2 Position': 29 / 48, 'Ceiling': 'Flat', 'Room Centre': 'Split Route',
     'Walkway Width (cells)': 3, 'Island Shift (cells)': 0, 'Outer Skin': False})


def make_group():
    """The current Room group, reused when the file already has it."""
    return node_cache.current(MARKER, VERSION, GROUP, _build, 'room_%d' % VERSION)


class _Graph(_NB):
    """Node shorthand for the room: math by operation name, switches, samples and statistics. New nodes are laid out
    left to right so the tree can be read when opened."""

    def __init__(self, ng):
        super().__init__(ng)
        self.x = -6000
        self.made = {}
        self.places = {}

    def node(self, idname, loc=(0, 0), **kw):
        """A new node, left at the origin until place() lays the whole tree out at once: Blender updates the whole
        tree after each location a script sets, a quarter of the build's time."""
        n = super().node(idname, (0, 0), **kw)
        self.places[n.as_pointer()] = loc
        return n

    def place(self):
        """Every node where node() was asked to put it, in one call (a collection's foreach_set updates once)."""
        nodes = self.ng.nodes
        nodes.foreach_set('location', [c for n in nodes for c in self.places.get(n.as_pointer(), n.location)])

    @staticmethod
    def _key(value):
        if isinstance(value, bpy.types.NodeSocket):
            return ('socket', value.node.name, value.identifier)
        if isinstance(value, (tuple, list)):
            return ('tuple',) + tuple(value)
        return ('value', value)

    def once(self, kind, args, make):
        """The same field node with the same inputs is made once and reused (a field is evaluated wherever it is used,
        so sharing the node changes nothing): the group builds in half the nodes."""
        key = (kind,) + tuple(self._key(a) for a in args)
        if key not in self.made:
            self.made[key] = make()
        return self.made[key]

    def at(self, dy=0):
        self.x += 30
        return (self.x, dy)

    def feed(self, sock, value):
        if not isinstance(value, bpy.types.NodeSocket) and sock.bl_idname == 'NodeSocketInt':
            value = int(round(value))
        super().feed(sock, value)

    def m(self, op, a, b=None, c=None):
        def make():
            n = self.node('ShaderNodeMath', self.at(), operation=op)
            self.feed(n.inputs['Value'], a)
            if b is not None:
                self.feed(core()._socket_by_identifier(n.inputs, 'Value_001'), b)
            if c is not None:
                self.feed(core()._socket_by_identifier(n.inputs, 'Value_002'), c)
            return n.outputs['Value']
        return self.once('math', (op, a, b, c), make)

    def xyz(self, x, y, z, loc=None):
        return self.once('xyz', (x, y, z), lambda: _NB.xyz(self, x, y, z, self.at()))

    def sep(self, v, loc=None):
        return self.once('sep', (v,), lambda: _NB.sep(self, v, self.at()))

    def add(self, a, b):
        return self.m('ADD', a, b)

    def sub(self, a, b):
        return self.m('SUBTRACT', a, b)

    def mul(self, a, b):
        return self.m('MULTIPLY', a, b)

    def div(self, a, b):
        return self.m('DIVIDE', a, b)

    def lo(self, a, b):
        return self.m('MINIMUM', a, b)

    def hi(self, a, b):
        return self.m('MAXIMUM', a, b)

    def lt(self, a, b):
        return self.m('LESS_THAN', a, b)

    def gt(self, a, b):
        return self.m('GREATER_THAN', a, b)

    def clamp(self, x, a, b):
        return self.lo(self.hi(x, a), b)

    def lerp(self, a, b, f):
        return self.add(a, self.mul(self.sub(b, a), f))

    def both(self, a, b):
        return self.mul(a, b)

    def either(self, a, b):
        return self.hi(a, b)

    def no(self, a):
        return self.sub(1.0, a)

    def eq(self, a, b):
        return self.m('COMPARE', a, b, 0.01)

    def pick(self, cond, yes, no, kind='FLOAT'):
        def make():
            n = self.node('GeometryNodeSwitch', self.at(300), input_type=kind)
            self.feed(n.inputs['Switch'], cond)
            for name, value in (('True', yes), ('False', no)):
                if value is not None:                 # None: an empty geometry
                    self.feed(n.inputs[name], value)
            return n.outputs['Output']
        return self.once('pick', (cond, yes, no, kind), make)

    def vec(self, op, a, b=None, out='Vector'):
        def make():
            n = self.node('ShaderNodeVectorMath', self.at(-600), operation=op)
            self.feed(n.inputs['Vector'], a)
            if b is not None:
                if op == 'SCALE':
                    self.feed(n.inputs['Scale'], b)
                else:
                    self.feed(n.inputs['Vector_001'], b)
            return n
        return self.once('vec', (op, a, b), make).outputs[out]

    def sample(self, geo, value, index, kind='FLOAT', domain='POINT'):
        def make():
            n = self.node('GeometryNodeSampleIndex', self.at(600), data_type=kind, domain=domain, clamp=True)
            self.feed(n.inputs['Geometry'], geo)
            self.feed(n.inputs['Value'], value)
            self.feed(n.inputs['Index'], index)
            return n.outputs['Value']
        return self.once('sample', (geo, value, index, kind, domain), make)

    def stat(self, geo, attr, kind='FLOAT', selection=None, domain='POINT'):
        n = self.node('GeometryNodeAttributeStatistic', self.at(1200), data_type=kind, domain=domain)
        self.feed(n.inputs['Geometry'], geo)
        self.feed(n.inputs['Attribute'], attr)
        if selection is not None:
            self.feed(n.inputs['Selection'], selection)
        want = 'VECTOR' if kind == 'FLOAT_VECTOR' else 'VALUE'
        return {o.name: o for o in reversed(n.outputs) if o.type == want}

    def store(self, geo, name, value, kind='FLOAT', domain='POINT'):
        n = self.node('GeometryNodeStoreNamedAttribute', self.at(), data_type=kind, domain=domain)
        n.inputs['Name'].default_value = name
        self.feed(n.inputs['Geometry'], geo)
        self.feed(n.inputs['Value'], value)
        return n.outputs['Geometry']

    def named(self, name, kind='FLOAT'):
        def make():
            n = self.node('GeometryNodeInputNamedAttribute', self.at(), data_type=kind)
            n.inputs['Name'].default_value = name
            return n.outputs['Attribute']
        return self.once('named', (name, kind), make)

    def on(self, value, domain='POINT', kind='FLOAT'):
        def make():
            n = self.node('GeometryNodeFieldOnDomain', self.at(), data_type=kind, domain=domain)
            self.feed(n.inputs['Value'], value)
            return n.outputs['Value']
        return self.once('on', (value, domain, kind), make)

    def index(self):
        return self.once('index', (), lambda: self.node('GeometryNodeInputIndex', self.at()).outputs['Index'])

    def position(self):
        return self.once('position', (), lambda: self.node('GeometryNodeInputPosition', self.at()).outputs['Position'])

    def normal(self):
        return self.once('normal', (), lambda: self.node('GeometryNodeInputNormal', self.at()).outputs['Normal'])

    def count(self, geo, component, what='Point Count'):
        n = self.node('GeometryNodeAttributeDomainSize', self.at(), component=component)
        self.feed(n.inputs['Geometry'], geo)
        return n.outputs[what]

    def grid(self, columns, rows):
        """A Mesh Grid of columns x rows vertices, with each vertex's column and row (Y-fastest numbering)."""
        n = self.node('GeometryNodeMeshGrid', self.at())
        self.feed(n.inputs['Size X'], 1.0)
        self.feed(n.inputs['Size Y'], 1.0)
        self.feed(n.inputs['Vertices X'], columns)
        self.feed(n.inputs['Vertices Y'], rows)
        i = self.index()
        row = self.m('MODULO', i, rows)
        col = self.m('FLOOR', self.div(self.add(i, 0.5), rows))
        return n.outputs['Mesh'], col, row

    def set_position(self, geo, pos):
        n = self.node('GeometryNodeSetPosition', self.at())
        self.feed(n.inputs['Geometry'], geo)
        self.feed(n.inputs['Position'], pos)
        return n.outputs['Geometry']

    def flip(self, geo, selection=True):
        n = self.node('GeometryNodeFlipFaces', self.at())
        self.feed(n.inputs['Mesh'], geo)
        self.feed(n.inputs['Selection'], selection)
        return n.outputs['Mesh']

    def delete_faces(self, geo, selection):
        n = self.node('GeometryNodeDeleteGeometry', self.at(), domain='FACE', mode='ONLY_FACE')
        self.feed(n.inputs['Geometry'], geo)
        self.feed(n.inputs['Selection'], selection)
        return n.outputs['Geometry']

    def when(self, cond, geo):
        """geo where cond holds, nothing otherwise (a Switch: the branch not taken is never evaluated)."""
        return self.pick(cond, geo, None, 'GEOMETRY')


TAU = 2.0 * math.pi

# What each stage of the build hands on to the later ones (see _RoomBuild).
# 1 · the plan: the plan curve (counter-clockwise), the room's level, the plan's point count and length, the column
#     width the room is sized by, and Columns Per Side (rounded) and whether it is set
_Plan = namedtuple('_Plan', 'plan z0 n_cp P col_w per_side fixed')
# 2 · the plan's points ('Ls', 'Lg', 'n' per segment) and their 'Lg' field; whether the floor is the box grid, its
#     two counts, and whether a Gable or Vault spans the v way
_Columns = namedtuple('_Columns', 'pts Lg grid nu nv across_v')
# 6b · the plan's outline as a closed curve and as a wire, the Cave Vault facing up and the Cave Vault ceiling
_Vault = namedtuple('_Vault', 'inner_loop inner_wire vault_up cave_ceiling floor')


class _Boundary(namedtuple('_Boundary', 'g T bnd N P z0 nu nv C cx cy R')):
    """Stage 3's result: the boundary (bnd, N points round the plan, P long, at the room's level z0; the box grid's
    counts nu and nv), the rings' centre C (cx, cy) and their mean radius R, and what samples the boundary and draws
    shapes from it for the later stages."""
    __slots__ = ()

    def B(self, j):
        return self.g.sample(self.bnd, self.g.position(), j, 'FLOAT_VECTOR')

    def B_out(self, j):
        return self.g.sample(self.bnd, self.g.named('po2', 'FLOAT_VECTOR'), j, 'FLOAT_VECTOR')

    def length_at(self, j):
        """Length along the plan at boundary point j (0..N; N is the whole way round)."""
        g, N = self.g, self.N
        return g.pick(g.gt(j, g.sub(N, 0.5)), self.P, g.sample(self.bnd, g.named('len'), j))

    def door_at(self, fc):
        """1 where face column fc (between boundary points fc and fc + 1, taken round) is in a doorway."""
        return self.g.sample(self.bnd, self.g.named('door'), self.g.m('MODULO', fc, self.N))

    def ring_point(self, base, s, z):
        """A point of a ring: the boundary point base scaled toward the centre by s, at height z above the floor."""
        g, add, mul = self.g, self.g.add, self.g.mul
        d = g.sep(g.vec('SUBTRACT', base, self.C))
        return g.xyz(add(self.cx, mul(d['X'], s)), add(self.cy, mul(d['Y'], s)), add(self.z0, z))

    def foot(self, j):
        return self.g.sample(self.bnd, self.g.named('fz'), self.g.m('MODULO', j, self.N))

    def src(self, j):
        """The point whose outside point boundary point j's is (wrapped round)."""
        return self.g.sample(self.bnd, self.g.named('psrc'), self.g.m('MODULO', j, self.N))

    def coons(self, boundary, lift=None, feet=False):
        """A grid between the four corners of a box plan: nu x nv faces, its sides the boundary's own points, the
        inside blended from the four sides (a Coons patch), at the floor (feet: at the feet's heights, blended the
        same way)."""
        g, N, z0, nu, nv, foot = self.g, self.N, self.z0, self.nu, self.nv, self.foot
        m, add, sub, mul, div, no = g.m, g.add, g.sub, g.mul, g.div, g.no
        mesh, ca, cb = g.grid(add(nu, 1.0), add(nv, 1.0))
        u_ = div(ca, nu)
        v_ = div(cb, nv)
        bot = boundary(ca)
        right = boundary(add(nu, cb))
        top = boundary(add(add(nu, nv), sub(nu, ca)))
        left = boundary(m('MODULO', add(add(mul(nu, 2.0), nv), sub(nv, cb)), N))
        k0, k1 = boundary(0), boundary(nu)
        k2, k3 = boundary(add(nu, nv)), boundary(add(mul(nu, 2.0), nv))
        sc = lambda vv, f: g.vec('SCALE', vv, f)
        sides = g.vec('ADD', g.vec('ADD', sc(bot, no(v_)), sc(top, v_)), g.vec('ADD', sc(left, no(u_)), sc(right, u_)))
        corners = g.vec('ADD', g.vec('ADD', sc(k0, mul(no(u_), no(v_))), sc(k1, mul(u_, no(v_)))),
                        g.vec('ADD', sc(k2, mul(u_, v_)), sc(k3, mul(no(u_), v_))))
        flat = g.sep(g.vec('SUBTRACT', sides, corners))
        mesh = g.store(mesh, '_lu', 0.0)
        if feet:
            j_bot, j_right = ca, add(nu, cb)
            j_top, j_left = add(add(nu, nv), sub(nu, ca)), m('MODULO', add(add(mul(nu, 2.0), nv), sub(nv, cb)), N)
            f_sides = add(add(mul(foot(j_bot), no(v_)), mul(foot(j_top), v_)),
                          add(mul(foot(j_left), no(u_)), mul(foot(j_right), u_)))
            f_corners = add(add(mul(foot(0), mul(no(u_), no(v_))), mul(foot(nu), mul(u_, no(v_)))),
                            add(mul(foot(add(nu, nv)), mul(u_, v_)), mul(foot(add(mul(nu, 2.0), nv)), mul(no(u_), v_))))
            return g.set_position(mesh, g.xyz(flat['X'], flat['Y'], add(z0, sub(f_sides, f_corners))))
        return g.set_position(mesh, g.xyz(flat['X'], flat['Y'], add(z0, lift(u_, v_)) if lift else z0))

    def outline_fill(self, name, z, up, feet=False):
        """The boundary (its own points, or its outside points) triangulated as it is, at height z, facing up or
        down. Points the outside snapped together are merged first."""
        g, T, bnd, z0 = self.g, self.T, self.bnd, self.z0
        add, mul, lt, gt = g.add, g.mul, g.lt, g.gt
        ring = g.store(bnd, 'bi', g.named('psrc') if name == 'po2' else g.index())
        ring = g.set_position(ring, g.named(name, 'FLOAT_VECTOR'))
        merged = g.node('GeometryNodeMergeByDistance', g.at())
        g.feed(merged.inputs['Geometry'], ring)
        g.feed(merged.inputs['Distance'], mul(T, 1e-4))
        line = g.node('GeometryNodePointsToCurves', g.at())
        g.feed(line.inputs['Points'], merged.outputs['Geometry'])
        g.feed(line.inputs['Weight'], g.named('bi'))
        loop = g.node('GeometryNodeSetSplineCyclic', g.at())
        g.feed(loop.inputs['Geometry'], line.outputs['Curves'])
        g.feed(loop.inputs['Cyclic'], True)
        fill = g.node('GeometryNodeFillCurve', g.at())
        g.feed(fill.inputs['Curve'], loop.outputs['Geometry'])
        mesh = g.store(fill.outputs['Mesh'], '_lu', 0.0)
        flat = g.sep(g.position())
        if feet:                    # each point at its foot's height: the boundary point it is (no point is added)
            near = g.node('GeometryNodeSampleNearest', g.at(), domain='POINT')
            g.feed(near.inputs['Geometry'], ring)
            g.feed(near.inputs['Sample Position'], g.xyz(flat['X'], flat['Y'], z0))
            z = add(z, g.sample(ring, g.named('fz'), near.outputs['Index']))
        mesh = g.set_position(mesh, g.xyz(flat['X'], flat['Y'], add(z0, z)))
        nz_ = g.sep(g.normal())['Z']
        return g.flip(mesh, lt(nz_, 0.0) if up else gt(nz_, 0.0))

    def loop_of(self, name, merge=False):
        """The boundary (its own points, or its outside points) as one closed curve, at the room's level."""
        g, T, bnd = self.g, self.T, self.bnd
        mul = g.mul
        ring = g.store(bnd, 'bi', g.named('psrc') if name == 'po2' else g.index())
        ring = g.set_position(ring, g.named(name, 'FLOAT_VECTOR'))
        if merge:
            merged = g.node('GeometryNodeMergeByDistance', g.at())
            g.feed(merged.inputs['Geometry'], ring)
            g.feed(merged.inputs['Distance'], mul(T, 1e-4))
            ring = merged.outputs['Geometry']
        line = g.node('GeometryNodePointsToCurves', g.at())
        g.feed(line.inputs['Points'], ring)
        g.feed(line.inputs['Weight'], g.named('bi'))
        loop = g.node('GeometryNodeSetSplineCyclic', g.at())
        g.feed(loop.inputs['Geometry'], line.outputs['Curves'])
        g.feed(loop.inputs['Cyclic'], True)
        return loop.outputs['Geometry']

    def fill_of(self, *curves):
        """Curves filled with triangles (one inside another is a hole), at height 0."""
        g = self.g
        joined = g.node('GeometryNodeJoinGeometry', g.at())
        for curve in curves:
            g.feed(joined.inputs['Geometry'], curve)
        fill = g.node('GeometryNodeFillCurve', g.at())
        g.feed(fill.inputs['Curve'], joined.outputs['Geometry'])
        return fill.outputs['Mesh']

    def wire_of(self, curve):
        g = self.g
        n = g.node('GeometryNodeCurveToMesh', g.at())
        g.feed(n.inputs['Curve'], curve)
        return n.outputs['Mesh']

    def plan_distance(self, inner_wire):
        """Distance from the plan's outline (inner_wire: the outline as a wire), seen from above, of the point being
        evaluated."""
        g = self.g
        p_ = g.sep(g.position())
        n = g.node('GeometryNodeProximity', g.at(), target_element='EDGES')
        g.feed(n.inputs['Geometry'], inner_wire)
        g.feed(n.inputs['Sample Position'], g.xyz(p_['X'], p_['Y'], self.z0))
        return n.outputs['Distance']


class _Heights(namedtuple('_Heights', 'g bd across_v row_h wall_h door_h R1 R2 W uneven vault hip rise_p tri '
                                      'has_ceiling skin_flat rise rnd cave_on rise_c se coons_ceiling tri_ceiling '
                                      'ring_ceiling Kc F top_o roof_coons Kf_o Ko')):
    """Stage 4's result: the wall's heights and rows (R1 to the door line, R2 above it, W in all), which ceiling,
    floor and roof the room has, their rises and ring counts (Kc the ceiling's, F the floor's, Ko the roof's), and
    the heights at a boundary point or a grid place for the later stages."""
    __slots__ = ()

    def line_of(self, j):
        """The door line at boundary point j (wrapped round), on a plan whose heights vary."""
        g = self.g
        add, sub, mul, lt, gt, pick, both = g.add, g.sub, g.mul, g.lt, g.gt, g.pick, g.both
        wall_h, door_h, row_h, uneven, R2 = self.wall_h, self.door_h, self.row_h, self.uneven, self.R2
        foot, pitch_of = self.bd.foot, self.pitch_of
        base, top = foot(j), add(wall_h, pitch_of(j))
        raw = add(base, door_h)
        snapped = pick(both(uneven, lt(sub(top, raw), mul(row_h, 0.25))), top, raw)
        return pick(gt(R2, 0.5), snapped, pick(uneven, top, raw))

    def wall_z(self, w, top, rows_above, base=None, line=None):
        """Height of wall row w: R1 rows to the door line, then rows_above rows up to top; base: the foot's height
        and line the door line's, at this column."""
        g = self.g
        add, sub, mul, div, hi, gt, pick = g.add, g.sub, g.mul, g.div, g.hi, g.gt, g.pick
        door_h, R1 = self.door_h, self.R1
        if base is None:
            low = mul(door_h, div(w, R1))
            high = add(door_h, mul(sub(top, door_h), div(sub(w, R1), hi(rows_above, 1.0))))
            return pick(gt(w, add(R1, 0.5)), high, low)
        low = add(base, mul(sub(line, base), div(w, R1)))
        high = add(line, mul(sub(top, line), div(sub(w, R1), hi(rows_above, 1.0))))
        return pick(gt(w, add(R1, 0.5)), high, low)

    def pitch_at(self, t):
        """Height of a Gable or Vault ceiling above the top of the long walls, t across the span (0 to 1)."""
        g = self.g
        m, sub, mul, lerp = g.m, g.sub, g.mul, g.lerp
        rise_p, vault = self.rise_p, self.vault
        gable = sub(1.0, m('ABSOLUTE', sub(mul(t, 2.0), 1.0)))
        return mul(rise_p, lerp(gable, m('SINE', mul(t, math.pi)), vault))

    def pitch_of(self, j):
        """The same at boundary point j (wrapped round): its place across the span on the box's four sides."""
        g = self.g
        m, add, sub, mul, div, lt, pick, no = g.m, g.add, g.sub, g.mul, g.div, g.lt, g.pick, g.no
        N, nu, nv, across_v, hip, pitch_at = self.bd.N, self.bd.nu, self.bd.nv, self.across_v, self.hip, self.pitch_at
        j = m('MODULO', j, N)
        s1, s2, s3 = nu, add(nu, nv), add(mul(nu, 2.0), nv)
        u_j = pick(lt(j, add(s1, 1e-4)), div(j, nu), pick(lt(j, add(s2, 1e-4)), 1.0,
                   pick(lt(j, add(s3, 1e-4)), div(sub(s3, j), nu), 0.0)))
        v_j = pick(lt(j, add(s1, 1e-4)), 0.0, pick(lt(j, add(s2, 1e-4)), div(sub(j, s1), nv),
                   pick(lt(j, add(s3, 1e-4)), 1.0, div(sub(N, j), nv))))
        return mul(pitch_at(pick(across_v, v_j, u_j)), no(hip))     # a Hip leaves every wall level

    def lift(self, uu, vv):
        """Height of a Gable, Vault or Hip ceiling above the walls at grid place (uu, vv). A Hip rises at the same
        slope from all four sides: the distance to the nearest side over half the shorter span."""
        g = self.g
        sub, mul, div, lo, clamp, pick = g.sub, g.mul, g.div, g.lo, g.clamp, g.pick
        nu, nv, across_v, hip, pitch_at = self.bd.nu, self.bd.nv, self.across_v, self.hip, self.pitch_at
        rise_p = self.rise_p
        near = lo(mul(lo(uu, sub(1.0, uu)), nu), mul(lo(vv, sub(1.0, vv)), nv))
        hipped = mul(rise_p, clamp(div(near, mul(lo(nu, nv), 0.5)), 0.0, 1.0))
        return pick(hip, hipped, pitch_at(pick(across_v, vv, uu)))


class _Rings(namedtuple('_Rings', 'g rings')):
    """Stage 5's result: the rings' table (point k is ring k: 'sf', 'sc', 'zc', 'so' and the halvings 'hf', 'hc',
    'ho')."""
    __slots__ = ()

    def ring(self, name, kk):
        return self.g.sample(self.rings, self.g.named(name), kk)

    def mapped(self, c, h):
        """Grid column c on a ring with h halvings: the boundary point it stands on (the columns past it collapse
        onto it, making the ring's triangle wedges)."""
        m, add, mul, div = self.g.m, self.g.add, self.g.mul, self.g.div
        step = m('POWER', 2.0, h)
        return mul(m('FLOOR', add(div(c, step), 1e-4)), step)


class _RoomBuild:
    """The Room group's build, one method per stage, which _build calls in order. Node names come from the order the
    nodes are made in (and _Graph.once keys on them), so the stages run, and each makes its nodes, in exactly this
    order. It holds what every stage reads: the tree and its node shorthand, the group's input and output, the Tile
    Size and the settings read before the plan; each stage takes the earlier stages' results it uses and returns
    what the later ones use."""

    def __init__(self, ng):
        self.ng = ng
        ng[MARKER] = VERSION
        ng.is_modifier = True
        iface = ng.interface
        iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
        iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
        core()._iface_table(ng, SOCKETS, PANELS, toggles=('Outer Skin',))

        self.g = g = _Graph(ng)
        lt, pick = g.lt, g.pick
        self.gi = gi = g.node('NodeGroupInput', (-6300, 0)).outputs
        self.go = g.node('NodeGroupOutput', (9000, 0))
        self.T = gi['Tile Size']
        tiles, menu = self.tiles, self.menu

        # the Column Width setting (with Columns Per Side, stage 1 sizes the room by the plan's mean column instead)
        self.column_width = tiles('Column Width (tiles)', 0.25)
        self.row_h = tiles('Row Height (tiles)', 0.25)
        self.fill = menu('Floor Fill')
        self.ceiling = ceiling = menu('Ceiling')
        self.cave = g.eq(ceiling, 6.0)          # Cave Vault: its own fill (6b), none of the box or ring ceilings
        self.not_cave = lt(ceiling, 5.5)
        self.skin_roof = menu('Skin Roof')
        self.centre = menu('Room Centre')
        self.skin = skin = gi['Outer Skin']
        self.floor_on = gi['Floor']
        # the skin's settings through switches, so Blender greys them out while Outer Skin is off
        self.th = pick(skin, tiles('Skin Thickness (tiles)', 0.1), 0.0)

    def tiles(self, name, least=0.0):
        return self.g.mul(self.g.hi(self.gi[name], least), self.T)

    def menu(self, name):
        g = self.g
        sw = g.node('GeometryNodeMenuSwitch', g.at(-300), data_type='INT')
        sw.enum_items.clear()
        for item in MENUS[name]:
            sw.enum_items.new(item)
        for k, item in enumerate(MENUS[name]):
            sw.inputs[item].default_value = k
        g.feed(sw.inputs['Menu'], self.gi[name])
        return sw.outputs['Output']

    def face_cell(self):
        g = self.g
        fc = g.m('FLOOR', g.on(g.named('_c'), 'FACE'))
        fr = g.m('FLOOR', g.on(g.named('_r'), 'FACE'))
        return fc, fr

    def keyed(self, mesh, c, r, lu):
        g = self.g
        mesh = g.store(mesh, '_c', c)
        mesh = g.store(mesh, '_r', r)
        return g.store(mesh, '_lu', g.on(g.div(lu, self.T)))

    def the_plan(self):
        # 1 · the plan: the first spline, closed, drawn counter-clockwise seen from above (turned round when it is not).
        #     The walls' foot follows the plan's own heights; the room's level (z0, the floor of a flat plan) is its
        #     highest point, so the ceiling stays a Wall Height clear of the highest floor
        g, gi, T = self.g, self.gi, self.T
        m, add, sub, mul, div, hi, lt, gt, pick = g.m, g.add, g.sub, g.mul, g.div, g.hi, g.lt, g.gt, g.pick
        col_w = self.column_width
        spline = g.node('GeometryNodeSeparateGeometry', g.at(), domain='CURVE')
        g.feed(spline.inputs['Geometry'], gi['Geometry'])
        g.feed(spline.inputs['Selection'], lt(g.index(), 0.5))
        closed = g.node('GeometryNodeSetSplineCyclic', g.at())
        g.feed(closed.inputs['Geometry'], spline.outputs['Selection'])
        g.feed(closed.inputs['Cyclic'], True)
        evaluated = g.node('GeometryNodeCurveToPoints', g.at(), mode='EVALUATED')
        g.feed(evaluated.inputs['Curve'], closed.outputs['Geometry'])
        ev = evaluated.outputs['Points']
        n_ev = hi(g.count(ev, 'POINTCLOUD'), 1.0)
        p = g.sep(g.position())
        q = g.sep(g.sample(ev, g.position(), m('MODULO', add(g.index(), 1.0), n_ev), 'FLOAT_VECTOR'))
        twice_area = g.stat(ev, sub(mul(p['X'], q['Y']), mul(q['X'], p['Y'])))['Sum']
        turn = g.node('GeometryNodeReverseCurve', g.at())
        g.feed(turn.inputs['Curve'], closed.outputs['Geometry'])
        g.feed(turn.inputs['Selection'], lt(twice_area, 0.0))
        plan = turn.outputs['Curve']
        z0 = g.stat(plan, g.sep(g.position())['Z'])['Max']
        n_cp = g.count(plan, 'CURVE')
        total = g.node('GeometryNodeCurveLength', g.at())
        g.feed(total.inputs['Curve'], plan)
        P = hi(total.outputs['Length'], mul(T, 1e-3))
        # Columns Per Side: a fixed count on every side; the column width the rest of the room is sized by (rings, dome
        # rows, halvings) is then the plan's mean column
        per_side = hi(m('ROUND', gi['Columns Per Side']), 0.0)
        fixed = gt(per_side, 0.5)
        col_w = pick(fixed, div(P, hi(mul(n_cp, per_side), 1.0)), col_w)
        return _Plan(plan, z0, n_cp, P, col_w, per_side, fixed)

    def columns(self, pl):
        # 2 · the plan's points: where each segment starts along the plan, how long it is, and how many columns it gets.
        #     Grid: the two opposite sides of the box share a count, the longer one's. Rings: one per Column Width, and a
        #     round of more than CENTRE brought to a multiple of 4 (on the longest segment) so its rings can halve
        g, T, fill, ceiling, not_cave = self.g, self.T, self.fill, self.ceiling, self.not_cave
        m, add, sub, mul, div, hi, lt, gt, pick = g.m, g.add, g.sub, g.mul, g.div, g.hi, g.lt, g.gt, g.pick
        both, no = g.both, g.no
        plan, n_cp, P, col_w, per_side, fixed = pl.plan, pl.n_cp, pl.P, pl.col_w, pl.per_side, pl.fixed
        cp = g.node('GeometryNodePoints', g.at())
        g.feed(cp.inputs['Count'], n_cp)
        i = g.index()
        arc = g.node('GeometryNodeSplineParameter', g.at()).outputs['Length']
        nxt = m('MODULO', add(i, 1.0), hi(n_cp, 1.0))
        l_start = g.sample(plan, arc, i)
        l_next = pick(lt(add(i, 1.0), sub(n_cp, 0.5)), g.sample(plan, arc, nxt), P)
        chord = g.vec('DISTANCE', g.sample(plan, g.position(), i, 'FLOAT_VECTOR'),
                      g.sample(plan, g.position(), nxt, 'FLOAT_VECTOR'), 'Value')
        pts = g.store(cp.outputs['Points'], 'Ls', l_start)
        pts = g.store(pts, 'Lg', hi(sub(l_next, l_start), mul(T, 1e-4)))
        pts = g.store(pts, 'ch', hi(chord, mul(T, 1e-4)))
        here = g.sep(g.sample(plan, g.position(), i, 'FLOAT_VECTOR'))
        ahead = g.sep(g.sample(plan, g.position(), nxt, 'FLOAT_VECTOR'))
        back = g.sep(g.sample(plan, g.position(), m('MODULO', add(i, sub(n_cp, 1.0)), hi(n_cp, 1.0)), 'FLOAT_VECTOR'))
        turn = sub(mul(sub(here['X'], back['X']), sub(ahead['Y'], here['Y'])),
                   mul(sub(here['Y'], back['Y']), sub(ahead['X'], here['X'])))
        pts = g.store(pts, 'turn', turn)
        Lg = g.named('Lg')
        # Auto takes the grid for a box: four straight sides turning the same way (a point dragged in past its
        # neighbours makes a dart, which rings fill better)
        straight = lt(g.stat(pts, div(Lg, g.named('ch')))['Max'], 1.02)
        convex = gt(g.stat(pts, g.named('turn'))['Min'], 0.0)
        four = g.eq(n_cp, 4.0)
        grid = both(both(four, both(straight, convex)), lt(fill, 1.5))
        self.eaves_plan = both(grid, both(straight, convex))
        side = [g.sample(pts, Lg, k) for k in range(4)]
        nu = hi(m('ROUND', div(hi(side[0], side[2]), col_w)), 1.0)
        nv = hi(m('ROUND', div(hi(side[1], side[3]), col_w)), 1.0)
        # a Gable or Vault spans the shorter way; an even count across it puts the ridge on a grid line
        across_v = lt(nv, add(nu, 0.5))
        ridge = both(both(both(gt(ceiling, 2.5), not_cave), grid), no(fixed))
        nv = add(nv, mul(both(ridge, across_v), m('MODULO', nv, 2.0)))
        nu = add(nu, mul(both(ridge, no(across_v)), m('MODULO', nu, 2.0)))
        i = g.index()
        n_grid = pick(fixed, per_side, pick(lt(m('MODULO', i, 2.0), 0.5), nu, nv))
        n_ring = pick(fixed, per_side, hi(m('ROUND', div(Lg, col_w)), 1.0))
        n0 = g.stat(pts, n_ring)['Sum']
        bump = mul(mul(m('MODULO', sub(4.0, m('MODULO', n0, 4.0)), 4.0), gt(n0, float(CENTRE))), no(fixed))
        longest = g.stat(pts, Lg)['Max']
        first_long = g.stat(pts, i, selection=gt(Lg, sub(longest, mul(T, 1e-5))))['Min']
        n_ring = add(n_ring, mul(bump, g.eq(i, first_long)))
        pts = g.store(pts, 'n', pick(grid, n_grid, n_ring))
        nu = g.sample(pts, g.named('n'), 0)
        nv = g.sample(pts, g.named('n'), 1)
        return _Columns(pts, Lg, grid, nu, nv, across_v)

    def boundary(self, pl, co):
        # 3 · the boundary: the plan cut into columns, point i of N at its length along the plan, flattened to the floor.
        #     Every other part samples it by index, so a wall, a floor and a roof that meet share their points exactly.
        #     Each point also keeps its length along the plan, its outside point (Skin Thickness out, mitred), the way
        #     round and whether the column after it is in a doorway
        bnd, N, e1, e2, mitre, bend, nb, pb = self._boundary_points(pl, co)
        bnd = self._skin_reach(pl, bnd, N, e1, e2, mitre, bend)
        bnd = self._corner_snap(co, bnd, N, bend, nb, pb)
        bnd = self._doorways(pl, bnd, N)
        C, cx, cy, R = self._centre(pl, bnd, N)
        return _Boundary(self.g, self.T, bnd, N, pl.P, pl.z0, co.nu, co.nv, C, cx, cy, R)

    def _boundary_points(self, pl, co):
        """3 · the boundary's points, each with its length along the plan, its foot's height and the plan's bend
        there."""
        g = self.g
        m, add, sub, mul, div, lo, hi = g.m, g.add, g.sub, g.mul, g.div, g.lo, g.hi
        plan, z0, pts, Lg = pl.plan, pl.z0, co.pts, co.Lg
        dup = g.node('GeometryNodeDuplicateElements', g.at(), domain='POINT')
        g.feed(dup.inputs['Geometry'], pts)
        g.feed(dup.inputs['Amount'], g.named('n'))
        t_len = add(g.named('Ls'), mul(Lg, div(dup.outputs['Duplicate Index'], hi(g.named('n'), 1.0))))
        at = g.node('GeometryNodeSampleCurve', g.at(), mode='LENGTH')
        g.feed(at.inputs['Curves'], plan)
        g.feed(at.inputs['Length'], t_len)
        on_plan = g.sep(at.outputs['Position'])
        bnd = g.store(dup.outputs['Geometry'], 'len', t_len)
        bnd = g.store(bnd, 'q', dup.outputs['Duplicate Index'])
        # the foot's height at each point, below the room's level (0 on a flat plan)
        bnd = g.store(bnd, 'fz', lo(sub(on_plan['Z'], z0), 0.0))
        bnd = g.set_position(bnd, g.xyz(on_plan['X'], on_plan['Y'], z0))
        N = hi(g.count(bnd, 'POINTCLOUD'), 1.0)
        i = g.index()
        pos = g.position()
        nb = g.sample(bnd, pos, m('MODULO', add(i, 1.0), N), 'FLOAT_VECTOR')
        pb = g.sample(bnd, pos, m('MODULO', add(i, sub(N, 1.0)), N), 'FLOAT_VECTOR')
        e1 = g.sep(g.vec('SUBTRACT', pos, pb))
        e2 = g.sep(g.vec('SUBTRACT', nb, pos))
        n1 = g.vec('NORMALIZE', g.xyz(e1['Y'], mul(e1['X'], -1.0), 0.0))
        n2 = g.vec('NORMALIZE', g.xyz(e2['Y'], mul(e2['X'], -1.0), 0.0))
        mitre = g.vec('SCALE', g.vec('ADD', n1, n2), div(1.0, hi(add(1.0, g.vec('DOT_PRODUCT', n1, n2, 'Value')), 0.3)))
        bend = m('ARCTAN2', sub(mul(e1['X'], e2['Y']), mul(e1['Y'], e2['X'])),
                 add(mul(e1['X'], e2['X']), mul(e1['Y'], e2['Y'])))
        bnd = g.store(bnd, 'bend', bend)
        return bnd, N, e1, e2, mitre, bend, nb, pb

    def _skin_reach(self, pl, bnd, N, e1, e2, mitre, bend):
        """3 · how thick the Outer Skin can be at each point: 'po', its outside point, and 'thk'."""
        g, T, th, skin = self.g, self.T, self.th, self.skin
        m, add, sub, mul, div, lo, hi, lt, gt = g.m, g.add, g.sub, g.mul, g.div, g.lo, g.hi, g.lt, g.gt
        clamp, pick, both = g.clamp, g.pick, g.both
        P, col_w = pl.P, pl.col_w
        # Where the plan curves gently inward (a dent in a cave's outline), the outside stays within 0.8 of the curve's
        # radius, so a dent tighter than the Skin Thickness thins the skin there instead of folding it (the least of each
        # point's and its neighbours' limits, so the thickness eases in)
        smooth_in = both(lt(bend, 0.0), gt(bend, -SHARP))
        curve_r = div(mul(add(g.vec('LENGTH', g.xyz(e1['X'], e1['Y'], 0.0), out='Value'),
                              g.vec('LENGTH', g.xyz(e2['X'], e2['Y'], 0.0), out='Value')), 0.5),
                      hi(m('ABSOLUTE', bend), 1e-6))
        lim0 = pick(smooth_in, lo(mul(curve_r, 0.8), th), th)
        # ... and nowhere does the outside reach across a notch (version 9): each point's outside point stays within
        # SKIN_SHARE of the plan's outside reach there, the radius of the largest circle touching the plan at the point on
        # its outside that holds no point of the plan facing back at it (|q|^2 / 2h against every such point q lying h
        # out from it; the reach rule of the sweeps, 2b in live_stairs). Across a slot w wide that is w / 2 from each side,
        # so the two outsides keep a quarter of the slot between them instead of crossing; anywhere a skin already
        # fitted, nothing moves.
        bnd = g.store(bnd, 'mtr', mitre, 'FLOAT_VECTOR')
        pairs = g.node('GeometryNodePoints', g.at())
        g.feed(pairs.inputs['Count'], pick(skin, mul(N, N), 0.0))      # no skin, no pairs: nothing to measure
        k = g.index()
        pa = g.m('FLOOR', div(add(k, 0.5), N))
        pc = sub(k, mul(pa, N))
        here = g.sample(bnd, g.position(), pa, 'FLOAT_VECTOR')
        out_dir = g.sample(bnd, g.named('mtr', 'FLOAT_VECTOR'), pa, 'FLOAT_VECTOR')
        q = g.vec('SUBTRACT', g.sample(bnd, g.position(), pc, 'FLOAT_VECTOR'), here)
        h = g.vec('DOT_PRODUCT', q, g.vec('NORMALIZE', out_dir), out='Value')
        # only the plan turned at least square to this point's outside counts (its outside direction more than about 85
        # degrees from this point's): the points along one gently curving wall are the dent rule's business (above), and
        # a sharp inside corner's own two walls run out from it at 45 degrees to its outside direction (its fold, below)
        turned = g.vec('DOT_PRODUCT', g.vec('NORMALIZE', out_dir),
                       g.vec('NORMALIZE', g.sample(bnd, g.named('mtr', 'FLOAT_VECTOR'), pc, 'FLOAT_VECTOR')), out='Value')
        far = mul(T, 1e6)
        radius = div(g.vec('DOT_PRODUCT', q, q, out='Value'), mul(h, 2.0))
        ahead_out = gt(h, mul(T, 1e-4))
        circle = pick(both(ahead_out, lt(turned, 0.1)), radius, far)
        least = g.node('GeometryNodeFieldMinAndMax', g.at(), data_type='FLOAT', domain='POINT')
        g.feed(least.inputs['Value'], circle)
        g.feed(least.inputs['Group ID'], pa)
        # the same against only the plan facing back (turned more than about 95 degrees): what a point passes on to its
        # neighbours (the walls square to it beside an inside corner limit only the points there, which its fold takes)
        facing_circle = pick(both(ahead_out, lt(turned, -0.1)), radius, far)
        least_facing = g.node('GeometryNodeFieldMinAndMax', g.at(), data_type='FLOAT', domain='POINT')
        g.feed(least_facing.inputs['Value'], facing_circle)
        g.feed(least_facing.inputs['Group ID'], pa)
        # ... and an inside corner's fold (below: the points within the skin's thickness x tan(half the turn), and a
        # quarter column, of a sharp inside corner take its outside point) never reaches the next corner along the plan.
        # On a staircase of one-tile steps a thick skin's fold at each inside corner swallowed the outside corner beside
        # it, and the outline doubled back (31 of 59 random fitted blobs). So each point also finds how far along the
        # plan the nearest other corner is, and a sharp inside corner's thickness is held so its fold stays within 0.8 of
        # that way.
        at_len = g.sample(bnd, g.named('len'), pa)
        to_len = g.sample(bnd, g.named('len'), pc)
        apart = lo(m('MODULO', add(sub(to_len, at_len), P), P), m('MODULO', add(sub(at_len, to_len), P), P))
        a_corner = gt(m('ABSOLUTE', g.sample(bnd, g.named('bend'), pc)), SHARP)
        gap = pick(both(a_corner, gt(apart, mul(T, 1e-4))), apart, far)
        nearest = g.node('GeometryNodeFieldMinAndMax', g.at(), data_type='FLOAT', domain='POINT')
        g.feed(nearest.inputs['Value'], gap)
        g.feed(nearest.inputs['Group ID'], pa)
        pairs = g.store(pairs.outputs['Points'], 'oreach', least.outputs['Min'])
        pairs = g.store(pairs, 'freach', least_facing.outputs['Min'])
        pairs = g.store(pairs, 'cgap', nearest.outputs['Min'])
        i = g.index()
        oreach = g.sample(pairs, g.named('oreach'), mul(i, N))
        freach = g.sample(pairs, g.named('freach'), mul(i, N))
        cgap = g.sample(pairs, g.named('cgap'), mul(i, N))
        mitre_len = hi(g.vec('LENGTH', g.named('mtr', 'FLOAT_VECTOR'), out='Value'), 1e-6)
        turn = clamp(mul(g.named('bend'), -1.0), 0.0, 2.6)
        # The quarter-column snap margin is a local distance too. A wide Column Width on a short fitted side must
        # not let the margin alone jump to the next corner, even after the skin's thickness has been limited.
        snap_margin = lo(mul(col_w, 0.25), mul(cgap, 0.4))
        bnd = g.store(bnd, 'snap_margin', snap_margin)
        fold_fit = div(sub(mul(cgap, 0.8), snap_margin), hi(m('TANGENT', mul(turn, 0.5)), 1e-3))
        fold_lim = pick(lt(g.named('bend'), -SHARP), hi(fold_fit, mul(T, 1e-4)), far)
        bnd = g.store(bnd, 'lim', lo(lo(lim0, div(mul(oreach, SKIN_SHARE), mitre_len)), fold_lim))
        bnd = g.store(bnd, 'lim_n', lo(lo(lim0, div(mul(freach, SKIN_SHARE), mitre_len)), fold_lim))
        lim = g.named('lim')
        lim_n = g.named('lim_n')
        i = g.index()
        # (a sharp inside corner keeps its own: the points beside it within its fold take its outside point anyway)
        thick = pick(lt(g.named('bend'), -SHARP), lim,
                     lo(lo(lim, g.sample(bnd, lim_n, m('MODULO', add(i, 1.0), N))),
                        g.sample(bnd, lim_n, m('MODULO', add(i, sub(N, 1.0)), N))))
        bnd = g.store(bnd, 'po', g.vec('ADD', g.position(), g.vec('SCALE', mitre, thick)), 'FLOAT_VECTOR')
        bnd = g.store(bnd, 'thk', thick)
        return bnd

    def _corner_snap(self, co, bnd, N, bend, nb, pb):
        """3 · the outside points at a sharp inside corner ('po2', 'psrc') and the plan's direction ('tan')."""
        g = self.g
        m, add, sub, mul, lt, gt = g.m, g.add, g.sub, g.mul, g.lt, g.gt
        clamp, pick, both, either, no = g.clamp, g.pick, g.both, g.either, g.no
        Lg = co.Lg
        # A sharp inside corner (the plan turning clockwise at a point): along its two sides, the skin's thickness there x
        # tan(half the turn), the outside wall's offset would run back over itself. The outside points there stop at the
        # corner's own (mitred) outside point instead; the weld then folds the columns that meet there into one
        bnd = g.store(bnd, 'reach', mul(mul(g.named('thk'), m('TANGENT', mul(clamp(mul(bend, -1.0), 0.0, 2.6), 0.5))),
                                        lt(bend, -SHARP)))
        i = g.index()
        start = sub(i, g.named('q'))
        after = m('MODULO', add(start, g.named('n')), N)
        from_start = sub(g.named('len'), g.named('Ls'))
        to_end = sub(add(g.named('Ls'), Lg), g.named('len'))
        # (and a quarter column further: a point landing just clear of the corner's would leave a sliver)
        r_start = g.sample(bnd, g.named('reach'), start)
        r_after = g.sample(bnd, g.named('reach'), after)
        near_start = lt(from_start, add(r_start, mul(gt(r_start, 0.0),
                                                    g.sample(bnd, g.named('snap_margin'), start))))
        near_end = lt(to_end, add(r_after, mul(gt(r_after, 0.0),
                                              g.sample(bnd, g.named('snap_margin'), after))))
        at_start = both(near_start, either(no(near_end), lt(from_start, add(to_end, 1e-6))))   # both: the nearer
        at_end = both(near_end, no(at_start))
        po = g.named('po', 'FLOAT_VECTOR')
        snapped = pick(at_start, g.sample(bnd, po, start, 'FLOAT_VECTOR'),
                       pick(at_end, g.sample(bnd, po, after, 'FLOAT_VECTOR'), po,
                            'VECTOR'), 'VECTOR')
        bnd = g.store(bnd, 'po2', snapped, 'FLOAT_VECTOR')
        # ... and which point's outside point each one is (its own, or the corner's it stopped at): the outside wall there
        # stands on that point's foot, so the columns folded together match on a sloping plan, and the outline of the
        # outside points runs in that order (a corner at the plan's first point folds points from both ends together)
        bnd = g.store(bnd, 'psrc', pick(at_start, start, pick(at_end, after, i)))
        bnd = g.store(bnd, 'tan', g.vec('NORMALIZE', g.vec('SUBTRACT', nb, pb)), 'FLOAT_VECTOR')
        return bnd

    def _doorways(self, pl, bnd, N):
        """3 · which columns are in a doorway ('door')."""
        g, gi, skin, tiles = self.g, self.gi, self.skin, self.tiles
        m, add, sub, mul, lo, lt, gt = g.m, g.add, g.sub, g.mul, g.lo, g.lt, g.gt
        pick, both, either, no = g.pick, g.both, g.either, g.no
        P, col_w = pl.P, pl.col_w
        i = g.index()
        # the doorways: whole columns, those whose middle is within half a Door Width of a doorway's place round the
        # plan, and always the column the place is in
        a0 = g.named('len')
        a1 = pick(gt(i, sub(N, 1.5)), P, g.sample(bnd, g.named('len'), add(i, 1.0)))
        mid = mul(add(a0, a1), 0.5)
        every = tiles('Door Width (tiles)', 0.25)
        hit = 0.0
        for d in range(DOORS):
            own = gi[f'Door {d + 1} Width (tiles)']
            half = mul(pick(gt(own, 1e-4), tiles(f'Door {d + 1} Width (tiles)', 0.25), every), 0.5)
            centre = mul(m('FRACT', gi[f'Door {d + 1} Position']), P)
            dist = m('ABSOLUTE', sub(mid, centre))
            dist = lo(dist, sub(P, dist))
            inside = either(lt(dist, half), both(lt(a0, add(centre, 1e-6)), lt(centre, a1)))
            hit = either(hit, pick(gt(gi['Doorways'], d + 0.5), inside, 0.0))     # a switch: unused doors grey out
        # with an outer skin, not a column whose outside closes up at an inside corner (its two outside points snapped
        # together): a doorway there would have no width outside, and its two reveals would meet
        po2 = g.named('po2', 'FLOAT_VECTOR')
        outside_w = g.vec('DISTANCE', po2, g.sample(bnd, po2, m('MODULO', add(i, 1.0), N), 'FLOAT_VECTOR'), out='Value')
        hit = both(hit, either(no(skin), gt(outside_w, mul(col_w, 0.25))))
        bnd = g.store(bnd, 'door', hit)
        return bnd

    def _centre(self, pl, bnd, N):
        """3 · the rings' centre C (cx, cy) and their mean radius R."""
        g, T = self.g, self.T
        m, add, sub, mul, div, lo, hi, lt, gt = g.m, g.add, g.sub, g.mul, g.div, g.lo, g.hi, g.lt, g.gt
        pick, both = g.pick, g.both
        z0, col_w = pl.z0, pl.col_w
        # the rings' centre: a point the whole plan can be seen from (in its kernel), so rings scaled toward it never
        #     cross (an L-shaped plan's area centroid can lie outside its kernel), and as deep in it as can be found, so
        #     the rings do not graze an inside corner's sides. Candidates: the area centroid and the points a quarter, half
        #     and three quarters of the way from it to each boundary point. The one furthest from the nearest edge's line
        #     wins (a soft minimum, so the centre of a symmetrical plan wins outright; the centroid on a tie)
        a = g.sep(g.position())
        b = g.sep(g.sample(bnd, g.position(), m('MODULO', add(g.index(), 1.0), N), 'FLOAT_VECTOR'))
        cross = sub(mul(a['X'], b['Y']), mul(b['X'], a['Y']))
        a2 = g.stat(bnd, cross)['Sum']
        mean = g.sep(g.stat(bnd, g.position(), 'FLOAT_VECTOR')['Mean'])
        good = gt(a2, mul(mul(T, T), 1e-4))
        ax = pick(good, div(g.stat(bnd, mul(add(a['X'], b['X']), cross))['Sum'], mul(a2, 3.0)), mean['X'])
        ay = pick(good, div(g.stat(bnd, mul(add(a['Y'], b['Y']), cross))['Sum'], mul(a2, 3.0)), mean['Y'])
        centroid = g.xyz(ax, ay, z0)
        cands = g.node('GeometryNodePoints', g.at())
        g.feed(cands.inputs['Count'], add(mul(N, 3.0), 1.0))
        qi = g.index()
        towards = g.sample(bnd, g.position(), m('MODULO', sub(qi, 1.0), N), 'FLOAT_VECTOR')
        share = mul(add(m('FLOOR', div(sub(qi, 1.0), N)), 1.0), 0.25)
        share = pick(lt(qi, 0.5), 0.0, share)
        cand = g.set_position(cands.outputs['Points'], g.vec('ADD', centroid, g.vec('SCALE', g.vec('SUBTRACT', towards, centroid), share)))
        cand = g.store(cand, 'cq', qi)
        pairs = g.node('GeometryNodeDuplicateElements', g.at(), domain='POINT')
        g.feed(pairs.inputs['Geometry'], cand)
        g.feed(pairs.inputs['Amount'], N)
        e = pairs.outputs['Duplicate Index']
        ea = g.sample(bnd, g.position(), e, 'FLOAT_VECTOR')
        eb = g.sample(bnd, g.position(), m('MODULO', add(e, 1.0), N), 'FLOAT_VECTOR')
        ed = g.sep(g.vec('SUBTRACT', eb, ea))
        to_c = g.sep(g.vec('SUBTRACT', g.position(), ea))
        e_len = hi(m('SQRT', add(mul(ed['X'], ed['X']), mul(ed['Y'], ed['Y']))), mul(T, 1e-6))
        inside = div(sub(mul(ed['X'], to_c['Y']), mul(ed['Y'], to_c['X'])), e_len)
        # a soft minimum of the distances: sum of exp(-distance / a quarter column), each edge weighted by its length
        near = m('EXPONENT', lo(div(mul(inside, -1.0), mul(col_w, 0.25)), 80.0))
        acc = g.node('GeometryNodeAccumulateField', g.at(), data_type='FLOAT', domain='POINT')
        g.feed(acc.inputs['Value'], mul(div(e_len, col_w), near))
        g.feed(acc.inputs['Group ID'], g.named('cq'))
        scored = g.store(pairs.outputs['Geometry'], 'pen', acc.outputs['Total'])
        first = lt(e, 0.5)
        least = g.stat(scored, g.named('pen'), selection=first)['Min']
        best = g.stat(scored, g.named('cq'), selection=both(first, lt(g.named('pen'), mul(least, 1.0001))))['Min']
        C = g.sample(cand, g.position(), best, 'FLOAT_VECTOR')
        csep = g.sep(C)
        cx, cy = csep['X'], csep['Y']
        R = hi(g.stat(bnd, g.vec('DISTANCE', g.position(), C, out='Value'))['Mean'], mul(T, 0.05))
        return C, cx, cy, R

    def heights(self, pl, co, bd):
        # 4 · heights and counts
        g, gi, T, tiles, row_h = self.g, self.gi, self.T, self.tiles, self.row_h
        ceiling, not_cave, cave, floor_on = self.ceiling, self.not_cave, self.cave, self.floor_on
        skin, skin_roof, th = self.skin, self.skin_roof, self.th
        m, add, sub, mul, div, lo, hi, lt, gt = g.m, g.add, g.sub, g.mul, g.div, g.lo, g.hi, g.lt, g.gt
        clamp, lerp, pick, both, either, no = g.clamp, g.lerp, g.pick, g.both, g.either, g.no
        col_w, grid, bnd, R = pl.col_w, co.grid, bd.bnd, bd.R
        wall_h = tiles('Wall Height (tiles)', 0.25)
        door_h = lo(tiles('Door Height (tiles)', 0.25), wall_h)
        R1 = hi(m('ROUND', div(door_h, row_h)), 1.0)
        above = sub(wall_h, door_h)
        R2 = pick(gt(above, mul(T, 0.05)), hi(m('ROUND', div(above, row_h)), 1.0), 0.0)
        door_h = pick(gt(R2, 0.5), door_h, wall_h)          # no row above the doorways: they go to the top
        # Gable and Vault (box plans only): the ceiling rises across the shorter span to a ridge along the longer, and
        # the end walls' columns rise with it, so they need a row above the door line (where the long walls' tops do
        # not rise, that row has no height and the weld takes it out)
        pitched = both(both(gt(ceiling, 2.5), not_cave), grid)
        vault = both(gt(ceiling, 3.5), lt(ceiling, 4.5))
        hip = gt(ceiling, 4.5)
        R2 = pick(both(pitched, no(hip)), hi(R2, 1.0), R2)
        # A plan whose heights vary (fitted on a sloping floor): each column's foot is at the plan's height there and its
        # rows keep the room's count: up to the door line, Door Height above the foot (the top of the wall when the
        # doorways go to the top), then up to the top. Where the rows above would come out thinner than a quarter row,
        # the door line goes to the top and that row has no height (the weld takes it out, as on a Gable's long walls)
        uneven = lt(g.stat(bnd, g.named('fz'))['Min'], mul(T, -1e-3))
        W = add(R1, R2)

        # A plan with a sharp inside corner (an L, or a box with a point dragged in) cannot be filled with rings
        # toward one point without slivers that crack: its floor, ceiling and roof are the plan's outline triangulated
        # instead (no point added, so nothing can crack), a Dome stays flat, and the modifier says so
        sharp_in = lt(g.stat(bnd, g.named('bend'))['Min'], -0.5)
        tri = both(sharp_in, no(grid))
        has_ceiling = gt(ceiling, 0.5)
        dome = both(both(both(gt(ceiling, 1.5), no(tri)), no(pitched)), not_cave)
        skin_flat = pick(skin, gt(skin_roof, 0.5), 0.0)
        rise = pick(dome, tiles('Roof Height (tiles)'), 0.0)
        rnd = pick(dome, clamp(gi['Round Roof'], 0.0, 1.0), 0.0)
        rise_p = pick(pitched, tiles('Roof Height (tiles)'), 0.0)
        cave_on = both(has_ceiling, cave)
        rise_c = pick(cave_on, tiles('Roof Height (tiles)'), 0.0)
        # an opening up to 0.9 of the way out, and never within a quarter column of the wall
        se = mul(mul(mul(clamp(div(tiles('Roof Opening (tiles)'), R), 0.0, hi(lo(0.9, sub(1.0, div(mul(col_w, 0.25), R))), 0.0)),
                     no(skin_flat)), no(tri)), no(pitched))
        coons_ceiling = both(both(both(has_ceiling, no(dome)), both(grid, lt(se, 1e-4))), not_cave)
        tri_ceiling = both(both(has_ceiling, tri), not_cave)
        ring_ceiling = both(both(both(has_ceiling, no(coons_ceiling)), no(tri)), not_cave)
        span = mul(R, sub(1.0, se))
        arc_hip = m('SQRT', add(mul(span, span), mul(rise, rise)))
        arc_dome = mul(math.pi / 2.0, m('SQRT', mul(add(mul(span, span), mul(rise, rise)), 0.5)))
        ring_step = pick(gt(rise, mul(T, 0.01)), row_h, col_w)
        Kc = pick(ring_ceiling, hi(m('ROUND', div(lerp(arc_hip, arc_dome, rnd), ring_step)), 1.0), 0.0)
        # A height edit must not switch an entire concave floor back to an outline fan.
        # A convex box has a true four-sided grid already and needs no triangular margin.
        self.vault_floor = both(both(floor_on, no(grid)),
                                either(g.eq(self.fill, 1.), both(cave_on, gi['Vault Floor'])))
        F = pick(both(both(floor_on, no(grid)), both(no(tri), no(self.vault_floor))),
                 hi(m('ROUND', div(R, col_w)), 1.0), 0.0)
        top_o = pick(has_ceiling, add(pick(skin_flat, add(wall_h, hi(hi(rise, rise_p), rise_c)), wall_h), th), wall_h)
        roof_coons = both(both(has_ceiling, grid), both(either(skin_flat, no(dome)), lt(se, 1e-4)))
        roof_rings = both(both(has_ceiling, no(roof_coons)), no(tri))
        Kf_o = hi(m('ROUND', div(add(R, th), col_w)), 1.0)
        Ko = pick(roof_rings, pick(skin_flat, Kf_o, Kc), 0.0)
        return _Heights(g, bd, co.across_v, row_h, wall_h, door_h, R1, R2, W, uneven, vault, hip, rise_p, tri,
                        has_ceiling, skin_flat, rise, rnd, cave_on, rise_c, se, coons_ceiling, tri_ceiling,
                        ring_ceiling, Kc, F, top_o, roof_coons, Kf_o, Ko)

    def ring_table(self, pl, bd, ht):
        # 5 · the rings, one table for all of them (point k is ring k, 0 at the plan): how far each ring is scaled toward
        #     the centre, how high a ceiling ring is, and how many times each has halved its faces (ring-step): a ring
        #     halves when its faces would come out narrower than SHORTEST of the Column Width, while it has more than
        #     CENTRE and an even count, by one halving a ring at most and never on the plan itself
        g, th = self.g, self.th
        m, add, sub, mul, div, lo, hi, lt, gt = g.m, g.add, g.sub, g.mul, g.div, g.lo, g.hi, g.lt, g.gt
        clamp, lerp, both = g.clamp, g.lerp, g.both
        P, col_w, N = pl.P, pl.col_w, bd.N
        F, Kc, Ko, se, rnd, rise, Kf_o = ht.F, ht.Kc, ht.Ko, ht.se, ht.rnd, ht.rise, ht.Kf_o
        halve_ok = 1.0
        hmax = 0.0
        for j in range(1, MAX_HALVINGS + 1):
            whole = lt(m('MODULO', N, float(2 ** j)), 0.5)
            many = gt(div(N, float(2 ** (j - 1))), float(CENTRE))
            halve_ok = both(halve_ok, both(whole, many))
            hmax = add(hmax, halve_ok)
        table = g.node('GeometryNodePoints', g.at())
        g.feed(table.inputs['Count'], add(hi(hi(F, Kc), Ko), 2.0))
        k = g.index()
        end = m('ARCCOSINE', se)
        u = div(k, hi(Kc, 1.0))
        ang = mul(u, end)
        s_ceiling = lerp(sub(1.0, mul(sub(1.0, se), u)), m('COSINE', ang), rnd)
        z_ceiling = lerp(mul(rise, u), div(mul(rise, m('SINE', ang)), hi(m('SINE', end), 1e-6)), rnd)
        rings = g.store(table.outputs['Points'], 'sf', sub(1.0, div(k, hi(F, 1.0))))
        rings = g.store(rings, 'sc', s_ceiling)
        rings = g.store(rings, 'zc', z_ceiling)
        rings = g.store(rings, 'so', sub(1.0, div(k, Kf_o)))
        shortest = mul(col_w, SHORTEST)
        k = g.index()

        def halvings(scale_name, perimeter):
            """Ring k's halvings. One ring's own need is ceil(log2(shortest N / (perimeter s))); the rings keep to one
            halving more than the ring before (the scale at most halves from one ring to the next, but at the centre),
            and the first ring keeps every point of the plan (halving there could cut across an inside corner)."""
            def need(s):
                ratio = div(mul(shortest, N), mul(perimeter, hi(s, 1e-4)))
                return clamp(m('CEIL', m('LOGARITHM', ratio, 2.0)), 0.0, hmax)
            here = need(g.named(scale_name))
            before = need(g.sample(rings, g.named(scale_name), sub(k, 1.0)))
            return hi(lo(lo(here, add(before, 1.0)), sub(k, 1.0)), 0.0)

        rings = g.store(rings, 'hf', halvings('sf', P))
        rings = g.store(rings, 'hc', halvings('sc', P))
        rings = g.store(rings, 'ho', halvings('so', add(P, mul(TAU, th))))
        return _Rings(g, rings)

    def lintel_line(self, bd, ht, col, top, rows, row):
        """Keep the original line at both jambs and across the reveal.

        One transition column beyond the jamb has a half-height upper
        course. Farther away the upper edge welds into the wall top.
        """
        g = self.g
        line = ht.line_of(col)
        left = g.add(col, bd.N)
        door = g.either(bd.door_at(col), bd.door_at(g.sub(left, 1.0)))
        near = g.either(bd.door_at(g.add(col, 1.0)), bd.door_at(g.sub(left, 2.0)))
        gap = g.sub(top, line)
        limit = g.mul(g.lo(ht.row_h, self.column_width), .42)
        thin = g.both(g.gt(gap, g.mul(self.T, .05)), g.lt(gap, limit))
        enabled = g.both(self.gi['Local Lintels'], g.both(g.no(ht.uneven), g.eq(rows, 1.0)))
        # Keep the lower courses horizontal. Moving the whole column's
        # reference height would put a V in every brick row below a jamb.
        use = g.both(enabled, g.both(g.eq(row, ht.R1), g.both(thin, g.no(door))))
        previous = g.sub(line, g.div(line, ht.R1))
        transition = g.mul(g.add(previous, top), .5)
        return g.pick(use, g.pick(near, transition, top), line)

    def inside(self, bd, ht, rg):
        # 6 · the inside: one grid, columns round the plan (column N is column 0 again; the weld closes it), rows from
        #     the middle of the floor out to the wall, up the wall and in across the ceiling to its apex or opening
        g, keyed, face_cell = self.g, self.keyed, self.face_cell
        m, add, sub, mul, lt, gt = g.m, g.add, g.sub, g.mul, g.lt, g.gt
        clamp, pick, both = g.clamp, g.pick, g.both
        N, bnd, B, door_at, length_at = bd.N, bd.bnd, bd.B, bd.door_at, bd.length_at
        ring_point, foot = bd.ring_point, bd.foot
        F, W, Kc, R1, R2, wall_h = ht.F, ht.W, ht.Kc, ht.R1, ht.R2, ht.wall_h
        wall_z, pitch_of = ht.wall_z, ht.pitch_of
        ring, mapped = rg.ring, rg.mapped
        rows = add(add(add(F, W), Kc), 1.0)
        inner, c, r = g.grid(add(N, 1.0), rows)
        in_floor = lt(r, sub(F, 0.5))
        in_ceiling = gt(r, add(add(F, W), 0.5))
        kf = sub(F, r)
        kc = sub(r, add(F, W))
        h = pick(in_floor, ring('hf', kf), pick(in_ceiling, ring('hc', kc), 0.0))
        mc = mapped(c, h)
        s = pick(in_floor, ring('sf', kf), pick(in_ceiling, ring('sc', kc), 1.0))
        # a floor ring on an uneven plan: between the feet and their mean, as the ring is between the plan and the centre
        z_mid = g.stat(bnd, g.named('fz'))['Mean']
        z_floor = add(z_mid, mul(sub(foot(mc), z_mid), s))
        top = add(wall_h, pitch_of(mc))
        z = pick(in_floor, z_floor, pick(in_ceiling, add(wall_h, ring('zc', kc)),
                                         wall_z(clamp(sub(r, F), 0.0, W), top, R2, foot(mc),
                                                self.lintel_line(bd, ht, mc, top, R2, sub(r, F)))))
        inner = keyed(inner, c, r, length_at(mc))
        inner = g.set_position(inner, ring_point(B(m('MODULO', mc, N)), s, z))
        fc, fr = face_cell()
        in_door_rows = both(gt(fr, sub(F, 0.5)), lt(fr, sub(add(F, R1), 0.5)))
        inner = g.delete_faces(inner, both(in_door_rows, door_at(fc)))
        inner = g.flip(inner)                     # the grid winds outward; the inside looks in
        return inner

    def _quad_band(self, band):
        """Replace only near-rectangular pairs in the floor's triangulated margin.

        A candidate must be the unique longest side of both triangles. A triangle
        can therefore belong to at most one pair, without sorting or a repeat zone.
        Do this before UVs and the existing final weld. Never dissolve a wall edge.
        """
        g = self.g
        m, both, gt, lt = g.m, g.both, g.gt, g.lt

        def opposite(side):
            edge = g.node('GeometryNodeCornersOfEdge', g.at())
            g.feed(edge.inputs['Edge Index'], g.index())
            edge.inputs['Sort Index'].default_value = side
            prev = g.node('GeometryNodeOffsetCornerInFace', g.at())
            g.feed(prev.inputs['Corner Index'], edge.outputs['Corner Index'])
            prev.inputs['Offset'].default_value = -1
            vertex = g.node('GeometryNodeVertexOfCorner', g.at())
            g.feed(vertex.inputs['Corner Index'], prev.outputs['Corner Index'])
            return g.sample(band, g.position(), vertex.outputs['Vertex Index'], 'FLOAT_VECTOR')

        endpoints = g.node('GeometryNodeInputMeshEdgeVertices', g.at()).outputs
        a, b = endpoints['Position 1'], endpoints['Position 2']
        c, d = opposite(0), opposite(1)
        between = lambda p, q: g.vec('SUBTRACT', p, q)
        dot = lambda p, q: g.vec('DOT_PRODUCT', p, q, 'Value')
        unit = lambda v: g.vec('NORMALIZE', v)
        diagonal = between(b, a)
        ac, ad, bc, bd = between(c, a), between(d, a), between(c, b), between(d, b)
        lengths = [dot(v, v) for v in (ac, ad, bc, bd)]
        shortest = g.lo(g.lo(*lengths[:2]), g.lo(*lengths[2:]))
        longest = g.hi(g.hi(*lengths[:2]), g.hi(*lengths[2:]))
        faces = g.node('GeometryNodeInputMeshEdgeNeighbors', g.at()).outputs['Face Count']
        ok = both(g.eq(faces, 2.), gt(dot(diagonal, diagonal), g.mul(longest, 1.01)))
        ok = both(ok, gt(shortest, g.mul(longest, .25)))
        # Keep all four angles within 30 degrees of square and preserve ridges.
        for u, v in ((ac, ad), (bc, bd), (ac, bc), (ad, bd)):
            ok = both(ok, lt(m('ABSOLUTE', dot(unit(u), unit(v))), .5))
        n1 = unit(g.vec('CROSS_PRODUCT', diagonal, ac))
        n2 = unit(g.vec('CROSS_PRODUCT', ad, diagonal))
        ok = both(ok, gt(dot(n1, n2), .99995))
        # Carry the old positions on the chosen edges before removing either face.
        marked = g.store(band, '_pair', ok, 'FLOAT', 'EDGE')
        for name, point in (('_pa', a), ('_pb', b), ('_pc', c), ('_pd', d)):
            marked = g.store(marked, name, point, 'FLOAT_VECTOR', 'EDGE')
        select = g.node('GeometryNodeSeparateGeometry', g.at(), domain='EDGE')
        g.feed(select.inputs['Geometry'], marked)
        g.feed(select.inputs['Selection'], gt(g.named('_pair'), .5))
        pairs = select.outputs['Selection']
        count = g.count(pairs, 'MESH', 'Edge Count')
        cell, _, _ = g.grid(2, 2)
        cell = g.store(cell, '_slot', g.index())
        copy = g.node('GeometryNodeDuplicateElements', g.at(), domain='FACE')
        g.feed(copy.inputs['Geometry'], cell)
        g.feed(copy.inputs['Amount'], count)
        slot = g.named('_slot')
        def point(name):
            return g.sample(pairs, g.named(name, 'FLOAT_VECTOR'), copy.outputs['Duplicate Index'], 'FLOAT_VECTOR', 'EDGE')
        # A and B are opposite on a two-by-two grid, as are C and D.
        ab = g.pick(lt(slot, .5), point('_pa'), point('_pb'), 'VECTOR')
        cd = g.pick(lt(slot, 1.5), point('_pc'), point('_pd'), 'VECTOR')
        pos = g.pick(both(gt(slot, .5), lt(slot, 2.5)), cd, ab, 'VECTOR')
        quads = g.set_position(copy.outputs['Geometry'], pos)
        keep = g.node('GeometryNodeDeleteGeometry', g.at(), domain='FACE', mode='ALL')
        g.feed(keep.inputs['Geometry'], marked)
        g.feed(keep.inputs['Selection'], gt(g.named('_pair'), .01))
        result = g.node('GeometryNodeJoinGeometry', g.at())
        g.feed(result.inputs['Geometry'], keep.outputs['Geometry'])
        g.feed(result.inputs['Geometry'], quads)
        return g.pick(gt(count, .5), result.outputs['Geometry'], band, 'GEOMETRY')

    def _grid_floor(self, bd, outline, cells, band):
        """Sample the old height field on the grid, with the wall's exact heights at the rim."""
        g = self.g
        pos = g.sep(g.position())
        at_level = g.xyz(pos['X'], pos['Y'], bd.z0)
        near = g.node('GeometryNodeSampleNearest', g.at(), domain='POINT')
        g.feed(near.inputs['Geometry'], bd.bnd)
        g.feed(near.inputs['Sample Position'], at_level)
        foot = g.sample(bd.bnd, g.named('fz'), near.outputs['Index'])
        ground = g.node('GeometryNodeSampleNearestSurface', g.at(), data_type='FLOAT')
        g.feed(ground.inputs['Mesh'], g.set_position(outline, at_level))
        g.feed(ground.inputs['Value'], foot)
        g.feed(ground.inputs['Sample Position'], at_level)
        # Wall row snapping tolerates a larger discrepancy than the final weld. Even
        # a sub-millimetre edit must retain its true height at the wall.
        raised = g.lt(g.stat(bd.bnd, g.named('fz'))['Min'], g.mul(self.T, -1e-6))
        height = g.pick(raised, g.add(bd.z0, ground.outputs['Value']), bd.z0)
        target = g.xyz(pos['X'], pos['Y'], height)
        floor = g.node('GeometryNodeJoinGeometry', g.at())
        g.feed(floor.inputs['Geometry'], self._quad_band(g.set_position(band, target)))
        g.feed(floor.inputs['Geometry'], g.set_position(cells, target))
        mesh = g.flip(floor.outputs['Geometry'], g.lt(g.sep(g.normal())['Z'], 0.))
        return g.store(mesh, '_top', 1., 'FLOAT', 'FACE')

    def cave_vault(self, pl, bd, ht):
        # 6b · Cave Vault: any plan (an L, a T, a U, a cave's outline) vaulted the way Cave from Floor vaulted a floor. A
        #      grid of cells about a column across, lined up with the plan's first side, keeps the cells wholly inside the
        #      plan and CAVE_MARGIN of a column clear of it (tested at their corners, edge middles and centres, half a
        #      cell apart, so no part of the plan reaches into a kept cell), less any that meet another only at a corner;
        #      the band between the kept cells and the plan is the plan's own points and the cells' outline triangulated
        #      (no point added on the plan, so the top of the wall welds to it). Each point is lifted by Roof Height times
        #      sin(distance from the plan / the furthest distance x 90 degrees): the top of the wall at the plan, the
        #      highest point the furthest from it
        g, T = self.g, self.T
        m, add, sub, mul, div, hi, lt, gt = g.m, g.add, g.sub, g.mul, g.div, g.hi, g.lt, g.gt
        clamp, pick, both, no = g.clamp, g.pick, g.both, g.no
        col_w, z0 = pl.col_w, pl.z0
        bnd, B, plan_distance = bd.bnd, bd.B, bd.plan_distance
        loop_of, wire_of, fill_of = bd.loop_of, bd.wire_of, bd.fill_of
        cave_on, wall_h, rise_c = ht.cave_on, ht.wall_h, ht.rise_c
        need_grid = g.either(cave_on, self.vault_floor)
        inner_loop = loop_of('position')
        inner_wire = wire_of(inner_loop)
        inner_fill = fill_of(inner_loop)

        def in_plan(jitter):
            """1 where the point being evaluated is inside the plan, seen from above (a ray down onto the plan's fill)."""
            p_ = g.sep(g.position())
            n = g.node('GeometryNodeRaycast', g.at())
            g.feed(n.inputs['Target Geometry'], inner_fill)
            g.feed(n.inputs['Source Position'], g.xyz(add(p_['X'], mul(jitter, 0.00137)), add(p_['Y'], mul(jitter, 0.00291)),
                                                      mul(T, 1000.0)))
            g.feed(n.inputs['Ray Direction'], (0.0, 0.0, -1.0))
            g.feed(n.inputs['Ray Length'], mul(T, 4000.0))
            return n.outputs['Is Hit']

        # On a tile-aligned guide prefer the room's local grid. A drag on the first
        # segment must not turn the entire floor while the other walls stay put.
        bp = g.sep(g.position())

        def on_grid(value):
            x = div(value, col_w)
            return lt(m('ABSOLUTE', sub(x, m('ROUND', x))), .001)

        snapped = both(on_grid(bp['X']), on_grid(bp['Y']))
        aligned = gt(g.stat(bnd, snapped)['Mean'], .749)
        origin = g.sep(B(0))
        ox, oy = pick(aligned, 0., origin['X']), pick(aligned, 0., origin['Y'])
        d01 = g.sep(g.vec('SUBTRACT', B(1), B(0)))
        u_len = hi(m('SQRT', add(mul(d01['X'], d01['X']), mul(d01['Y'], d01['Y']))), mul(T, 1e-6))
        ux = pick(aligned, 1., div(d01['X'], u_len))
        uy = pick(aligned, 0., div(d01['Y'], u_len))
        rel_x, rel_y = sub(bp['X'], ox), sub(bp['Y'], oy)
        along_u = g.stat(bnd, add(mul(rel_x, ux), mul(rel_y, uy)))
        along_v = g.stat(bnd, sub(mul(rel_y, ux), mul(rel_x, uy)))
        reach = hi(sub(along_u['Max'], along_u['Min']), sub(along_v['Max'], along_v['Min']))
        cell = hi(col_w, div(reach, 400.0))            # at most 400 cells across
        clear = both(in_plan(cell), gt(plan_distance(inner_wire), mul(cell, CAVE_MARGIN)))

        def drop_faces(geo, selection):
            n = g.node('GeometryNodeDeleteGeometry', g.at(), domain='FACE', mode='ALL')
            g.feed(n.inputs['Geometry'], geo)
            g.feed(n.inputs['Selection'], selection)
            return n.outputs['Geometry']

        around = g.node('GeometryNodeInputMeshVertexNeighbors', g.at()).outputs
        pinch = both(g.eq(around['Vertex Count'], 4.0), g.eq(around['Face Count'], 2.0))

        def kept_cells(off_u, off_v):
            """The kept cells of the grid lined up with the plan's first point, or shifted off_u, off_v of a cell."""
            i0 = sub(m('FLOOR', sub(div(along_u['Min'], cell), off_u)), 1.0)
            j0 = sub(m('FLOOR', sub(div(along_v['Min'], cell), off_v)), 1.0)
            ni = add(sub(m('CEIL', div(along_u['Max'], cell)), i0), 2.0)
            nj = add(sub(m('CEIL', div(along_v['Max'], cell)), j0), 2.0)
            mesh, ci, cj = g.grid(pick(need_grid, ni, 2.0), pick(need_grid, nj, 2.0))
            gu, gv = mul(add(add(i0, ci), off_u), cell), mul(add(add(j0, cj), off_v), cell)
            mesh = g.set_position(mesh, g.xyz(add(ox, sub(mul(gu, ux), mul(gv, uy))),
                                              add(oy, add(mul(gu, uy), mul(gv, ux))), z0))
            mesh = g.store(mesh, '_gp', clear)
            mesh = g.store(mesh, '_ge', clear, 'FLOAT', 'EDGE')
            mesh = g.store(mesh, '_gf', clear, 'FLOAT', 'FACE')
            mesh = drop_faces(mesh, no(both(both(gt(g.named('_gp'), 0.999), gt(g.named('_ge'), 0.999)),
                                            gt(g.named('_gf'), 0.5))))
            for _ in range(CAVE_PASSES):
                mesh = g.store(mesh, '_pin', pinch)
                mesh = drop_faces(mesh, gt(g.named('_pin'), 0.01))
            return mesh

        # the grid on the plan's first point, or shifted half a cell either way or both, whichever keeps the most cells
        # (a corridor two cells wide keeps none on the plan's own lines, a row shifted half a cell)
        primary = cells = kept_cells(0.0, 0.0)
        for off in ((0.5, 0.5), (0.5, 0.0), (0.0, 0.5)):
            other = kept_cells(*off)
            more = gt(g.count(other, 'MESH', 'Face Count'), add(g.count(cells, 'MESH', 'Face Count'), 0.5))
            cells = g.pick(more, other, cells, 'GEOMETRY')

        def margin(grid):
            rim = g.node('GeometryNodeMeshToCurve', g.at())
            g.feed(rim.inputs['Mesh'], grid)
            g.feed(rim.inputs['Selection'],
                   g.eq(g.node('GeometryNodeInputMeshEdgeNeighbors', g.at()).outputs['Face Count'], 1.0))
            return fill_of(inner_loop, rim.outputs['Curve'])

        # The half-tile offset that packs the most ceiling cells can leave a sawtooth
        # of triangles at the foot. Keep full courses there when wall columns line up.
        band = margin(cells)
        use_primary = both(aligned, gt(g.count(primary, 'MESH', 'Face Count'), .5))
        floor = self._grid_floor(bd, inner_fill, pick(use_primary, primary, cells, 'GEOMETRY'),
                                 pick(use_primary, margin(primary), band, 'GEOMETRY'))
        vault_raw = g.node('GeometryNodeJoinGeometry', g.at())
        for part in (band, cells):
            g.feed(vault_raw.inputs['Geometry'], part)
        vault_raw = vault_raw.outputs['Geometry']
        dist = plan_distance(inner_wire)
        dist = pick(gt(dist, mul(T, 1e-5)), dist, 0.0)
        far = hi(g.stat(vault_raw, dist)['Max'], mul(T, 1e-6))
        vp = g.sep(g.position())
        vault_raw = g.store(vault_raw, '_cv', gt(dist, 0.0))
        vault_raw = g.store(vault_raw, '_lu', 0.0)
        vault_raw = g.store(vault_raw, '_top', 1.0, 'FLOAT', 'FACE')
        vault_raw = g.set_position(vault_raw, g.xyz(vp['X'], vp['Y'], add(z0, add(
            wall_h, mul(rise_c, m('SINE', mul(clamp(div(dist, far), 0.0, 1.0), math.pi / 2.0)))))))
        vault_up = g.flip(vault_raw, lt(g.sep(g.normal())['Z'], 0.0))
        cave_ceiling = g.flip(vault_up)
        return _Vault(inner_loop, inner_wire, vault_up, cave_ceiling, floor)

    def loop_rooms(self, co, ht, floor, ceiling, fx, fy, dx, dy):
        """Carve a route in the existing floor and ceiling grids. Every inside wall
        starts on the exact corners of a removed cell, including on skewed plans."""
        g = self.g
        add, sub, mul, lo, hi, pick = g.add, g.sub, g.mul, g.lo, g.hi, g.pick
        both, gt, eq, no = g.both, g.gt, g.eq, g.no
        centre = self.centre
        court = eq(centre, 1.)
        size = lo(co.nu, co.nv)
        flat = both(eq(self.ceiling, 1.), ht.coons_ceiling)
        level = both(self.eaves_plan, both(no(ht.uneven), no(self.skin)))
        fits = both(gt(size, pick(court, 9.5, 7.5)), both(self.floor_on, both(level, flat)))
        active = both(gt(centre, .5), fits)
        self.centre_warning = both(gt(centre, .5), no(fits))

        # Keep at least a six-cell centre for a court, or a two-cell block for
        # a split. Limit a side shift so both passages stay at least two cells wide.
        spare = g.m('FLOOR', mul(sub(size, pick(court, 6., 2.)), .5))
        width = lo(hi(self.gi['Walkway Width (cells)'], 2.), spare)
        room = hi(sub(width, 2.), 0.)
        shift = g.clamp(self.gi['Island Shift (cells)'], mul(room, -1.), room)
        shifted = sub(fx, shift)
        clearance = lo(shifted, sub(sub(co.nu, 1.), shifted))
        island = gt(lo(clearance, dy), sub(width, .5))

        # L-shaped partitions leave openings in the middle of all four sides.
        # On odd grids a gate gets one extra cell, keeping it centred.
        def outside_gate(cell, count):
            gap = g.m('ABSOLUTE', sub(add(cell, .5), mul(count, .5)))
            return gt(gap, 1.1)

        ring = lo(dx, dy)
        piers = both(eq(ring, width), both(outside_gate(fx, co.nu), outside_gate(fy, co.nv)))
        blocks = pick(court, piers, island)
        sky = both(court, gt(ring, add(width, 1.5)))

        def remove(mesh, selection):
            cut = g.node('GeometryNodeDeleteGeometry', g.at(), domain='FACE', mode='ALL')
            g.feed(cut.inputs['Geometry'], mesh)
            g.feed(cut.inputs['Selection'], selection)
            return cut.outputs['Geometry']

        roof = remove(ceiling, g.either(blocks, sky))
        # Extrude each whole region, never individual cells. Remove the temporary
        # tops so each wall shares one edge with the ceiling and one with the floor.
        raised, top = floor, blocks
        for _ in range(3):
            n = g.node('GeometryNodeExtrudeMesh', g.at(), mode='FACES')
            g.feed(n.inputs['Mesh'], raised)
            g.feed(n.inputs['Selection'], top)
            g.feed(n.inputs['Offset'], g.xyz(0., 0., g.div(ht.wall_h, 3.)))
            n.inputs['Individual'].default_value = False
            raised, top = n.outputs['Mesh'], n.outputs['Top']
        shell = remove(raised, top)
        shell = g.store(shell, '_partition', 1., 'FLOAT', 'FACE')
        return pick(active, shell, floor, 'GEOMETRY'), pick(active, roof, ceiling, 'GEOMETRY')

    def floor_and_ceiling(self, co, bd, ht, vt):
        """6 (continued) · the floor and the ceiling: a box's grids, a sharp-cornered plan's outline triangulated, or
        the Cave Vault (the rings' are the inside's own rows, 6)."""
        g, floor_on, add, both = self.g, self.floor_on, self.g.add, self.g.both
        grid, coons, outline_fill, B = co.grid, bd.coons, bd.outline_fill, bd.B
        tri, wall_h, lift, coons_ceiling, tri_ceiling, cave_on = (ht.tri, ht.wall_h, ht.lift, ht.coons_ceiling,
                                                                  ht.tri_ceiling, ht.cave_on)
        cave_ceiling = vt.cave_ceiling
        box = coons(B, feet=True)
        # Use the existing grid. The outermost course stays at the doors, then two
        # courses descend. A diagonal through each change of slope keeps the corners planar.
        depth = self.tiles('Basin Depth (tiles)')
        wide = g.gt(g.lo(co.nu, co.nv), 7.5)
        enabled = both(both(self.eaves_plan, wide), both(g.no(ht.uneven), g.gt(depth, g.mul(self.T, .001))))
        # Minimum corner altitude bounds the available run even on a skewed box.
        across = g.pick(g.lt(g.m('MODULO', g.index(), 2.), .5), co.nv, co.nu)
        span = g.stat(co.pts, g.mul(across, co.Lg))['Max']
        step = g.div(g.stat(co.pts, g.named('turn'))['Min'], g.hi(span, .0001))
        depth = g.lo(depth, g.mul(step, .8))
        rows = add(co.nv, 1.)
        x = g.m('FLOOR', g.div(add(g.index(), .5), rows))
        y = g.m('MODULO', g.index(), rows)
        inset = g.lo(g.lo(x, g.sub(co.nu, x)), g.lo(y, g.sub(co.nv, y)))
        fraction = g.clamp(g.mul(g.sub(inset, 1.), .5), 0., 1.)
        lowered = g.set_position(box, g.vec('SUBTRACT', g.position(), g.xyz(0., 0., g.mul(depth, fraction))))
        # Grid faces and vertices are both numbered Y first, with one fewer face per row.
        fx = g.m('FLOOR', g.div(add(g.index(), .5), co.nv))
        fy = g.m('MODULO', g.index(), co.nv)
        dx = g.lo(fx, g.sub(g.sub(co.nu, 1.), fx))
        dy = g.lo(fy, g.sub(g.sub(co.nv, 1.), fy))
        cut = g.node('GeometryNodeTriangulate', g.at())
        g.feed(cut.inputs['Mesh'], lowered)
        g.feed(cut.inputs['Selection'], both(g.eq(dx, dy), both(g.gt(dx, .5), g.lt(dx, 2.5))))
        cut.inputs['Quad Method'].default_value = 'Longest Diagonal'
        enabled = both(enabled, g.eq(self.centre, 0.))
        box = g.pick(enabled, cut.outputs['Mesh'], box, 'GEOMETRY')
        floor_grid = g.pick(both(floor_on, grid), box,
                            g.when(both(floor_on, tri), outline_fill('position', 0.0, True, feet=True)), 'GEOMETRY')
        floor_grid = g.pick(self.vault_floor, vt.floor, floor_grid, 'GEOMETRY')
        vaulted = g.flip(coons(B, lambda uu, vv: add(wall_h, lift(uu, vv))))
        ceiling_grid = g.pick(coons_ceiling, vaulted, g.when(tri_ceiling, outline_fill('position', wall_h, False)),
                              'GEOMETRY')
        ceiling_grid = g.pick(cave_on, cave_ceiling, ceiling_grid, 'GEOMETRY')
        return self.loop_rooms(co, ht, floor_grid, ceiling_grid, fx, fy, dx, dy)

    def outer_skin(self, bd, ht, rg, vt):
        # 7 · the outer skin: one grid, walls up from the floor Skin Thickness further out, then the roof's rings (a Follow
        #     roof copies the ceiling's rings, so an opening's rim meets ring for ring; a Flat roof has its own)
        g, T, row_h, th, keyed, face_cell = self.g, self.T, self.row_h, self.th, self.keyed, self.face_cell
        m, add, sub, mul, div, hi, lt, gt = g.m, g.add, g.sub, g.mul, g.div, g.hi, g.lt, g.gt
        clamp, pick, both, no = g.clamp, g.pick, g.both, g.no
        N, z0, B_out, door_at, length_at, ring_point, foot, src = (bd.N, bd.z0, bd.B_out, bd.door_at, bd.length_at,
                                                                   bd.ring_point, bd.foot, bd.src)
        coons, outline_fill, loop_of, fill_of, plan_distance = (bd.coons, bd.outline_fill, bd.loop_of, bd.fill_of,
                                                                bd.plan_distance)
        top_o, door_h, R1, Ko, skin_flat, wall_h = ht.top_o, ht.door_h, ht.R1, ht.Ko, ht.skin_flat, ht.wall_h
        roof_coons, has_ceiling, tri, cave_on = ht.roof_coons, ht.has_ceiling, ht.tri, ht.cave_on
        wall_z, pitch_of, lift = ht.wall_z, ht.pitch_of, ht.lift
        ring, mapped = rg.ring, rg.mapped
        vault_up, inner_loop, inner_wire = vt.vault_up, vt.inner_loop, vt.inner_wire
        above_o = sub(top_o, door_h)
        R2o = pick(gt(above_o, mul(T, 0.05)), hi(m('ROUND', div(above_o, row_h)), 1.0), 0.0)
        Wo = add(R1, R2o)
        # A grid roof has no contracting rings. Add a soffit and a short fascia to the same
        # wall strip. Both share the roof's boundary samples, including the two gable ends.
        reach = g.lo(self.tiles('Roof Overhang (tiles)'), mul(T, .75))
        eaves = both(both(self.skin, self.eaves_plan), both(roof_coons, no(cave_on)))
        eaves = both(eaves, gt(reach, mul(T, .001)))
        # Keep a visible lip above the mesh check distance. Spacing at the
        # corners also depends on the column count and the skin mitres.
        extent = div(hi(reach, mul(T, .021)), hi(th, mul(T, .1)))

        # Spread the extra width along each side. Just pushing the corners out would leave
        # the end faces twice as wide as the rest, and introduce kinks across a pitched roof.
        def corner(j):
            outside = B_out(j)
            offset = g.vec('SUBTRACT', outside, bd.B(j))
            return g.vec('ADD', outside, g.vec('SCALE', offset, extent))

        q, count = g.named('q'), g.named('n')
        first = sub(g.index(), q)
        start, end = corner(first), corner(m('MODULO', add(first, count), N))
        spaced = g.vec('ADD', start, g.vec('SCALE', g.vec('SUBTRACT', end, start), div(q, hi(count, 1.))))
        border = g.store(bd.bnd, '_eave', spaced, 'FLOAT_VECTOR')

        # At a corner the next wall point can nearly land on a soffit
        # diagonal. Measure both neighbours in the actual sampled outline.
        i = g.index()
        outer_point = B_out(i)
        along = g.vec('SUBTRACT', g.named('_eave', 'FLOAT_VECTOR'), outer_point)
        dot = lambda a, b: g.vec('DOT_PRODUCT', a, b, 'Value')
        def clearance(j):
            delta = g.vec('SUBTRACT', B_out(j), outer_point)
            t = clamp(div(dot(delta, along), hi(dot(along, along), 1.e-12)), 0., 1.)
            return g.vec('DISTANCE', delta, g.vec('SCALE', along, t), 'Value')
        left = clearance(m('MODULO', sub(add(i, N), 1.), N))
        right = clearance(m('MODULO', add(i, 1.), N))
        safe = g.stat(border, g.lo(left, right))['Min']
        eaves = both(eaves, gt(safe, mul(T, .02001)))
        fascia = pick(eaves, mul(T, .4), 0.)

        def rim(j):
            point = g.sample(border, g.named('_eave', 'FLOAT_VECTOR'), j, 'FLOAT_VECTOR')
            return pick(eaves, point, B_out(j), 'VECTOR')

        rows_o = add(add(Wo, Ko), pick(eaves, 3., 1.))
        outer, co, ro = g.grid(add(N, 1.0), rows_o)
        above_wall = gt(ro, add(Wo, .5))
        in_roof = both(above_wall, no(eaves))
        ko = sub(ro, Wo)
        h_o = pick(in_roof, pick(skin_flat, ring('ho', ko), ring('hc', ko)), 0.0)
        mo = mapped(co, h_o)
        s_o = pick(in_roof, pick(skin_flat, ring('so', ko), ring('sc', ko)), 1.0)
        outer_top = add(top_o, pick(skin_flat, 0.0, pitch_of(mo)))
        z_o = pick(in_roof, pick(skin_flat, top_o, add(add(wall_h, th), ring('zc', ko))),
                   wall_z(clamp(ro, 0.0, Wo), outer_top, R2o, foot(src(mo)),
                          self.lintel_line(bd, ht, src(mo), outer_top, R2o, ro)))
        outer = keyed(outer, co, ro, length_at(mo))
        edge = m('MODULO', mo, N)
        lip = both(eaves, above_wall)
        base = pick(lip, rim(edge), B_out(edge), 'VECTOR')
        z_lip = add(outer_top, pick(gt(ro, add(Wo, 1.5)), fascia, 0.))
        outer = g.set_position(outer, ring_point(base, s_o, pick(lip, z_lip, z_o)))
        fco, fro = face_cell()
        outer = g.delete_faces(outer, both(lt(fro, sub(R1, 0.5)), door_at(fco)))
        roof_grid = g.pick(roof_coons, coons(rim, lambda uu, vv: add(add(top_o, fascia), pick(skin_flat, 0.0, lift(uu, vv)))),
                           g.when(both(has_ceiling, tri), outline_fill('po2', top_o, True)), 'GEOMETRY')
        # a Cave Vault's Follow roof: the vault itself Skin Thickness higher (the same points, so it never comes nearer),
        # and a flat band from the top of the inside wall out to the outside one. Its points keep their place in the
        # Rock Roughness noise ('_nz'), so the roof moves exactly as the vault under it does
        lifted = g.set_position(vault_up, g.vec('ADD', g.position(), g.xyz(0.0, 0.0, th)))
        lifted = g.store(lifted, '_nz', th)
        band = fill_of(loop_of('po2', merge=True), inner_loop)
        bp_ = g.sep(g.position())
        band = g.set_position(band, g.xyz(bp_['X'], bp_['Y'], add(z0, add(wall_h, th))))
        band = g.store(band, '_nz', pick(lt(plan_distance(inner_wire), mul(T, 1e-5)), th, 0.0))
        band = g.store(band, '_lu', 0.0)
        band = g.flip(band, lt(g.sep(g.normal())['Z'], 0.0))
        cave_roof = g.node('GeometryNodeJoinGeometry', g.at())
        for part in (lifted, band):
            g.feed(cave_roof.inputs['Geometry'], part)
        roof_grid = g.pick(both(cave_on, no(skin_flat)), cave_roof.outputs['Geometry'], roof_grid, 'GEOMETRY')
        return outer, roof_grid

    def meeting(self, bd, ht, rg):
        # 8 · where the two shells meet: bridges from a run of inside points to the matching outside ones, a grid two
        #     rows deep, one face per column. Faces not wanted are taken out, and each face is turned to look the way it
        #     should (desired(face centre))
        g, gi, th, keyed, face_cell = self.g, self.gi, self.th, self.keyed, self.face_cell
        m, add, sub, mul, div, lt, gt = g.m, g.add, g.sub, g.mul, g.div, g.lt, g.gt
        pick, both, either, no = g.pick, g.both, g.either, g.no
        N, bnd, cx, cy = bd.N, bd.bnd, bd.cx, bd.cy
        B, B_out, door_at, length_at, ring_point, foot, src = (bd.B, bd.B_out, bd.door_at, bd.length_at,
                                                               bd.ring_point, bd.foot, bd.src)
        has_ceiling, wall_h, R1, R2, Kc, se, ring_ceiling = (ht.has_ceiling, ht.wall_h, ht.R1, ht.R2, ht.Kc, ht.se,
                                                             ht.ring_ceiling)
        wall_z, line_of = ht.wall_z, ht.line_of
        ring, mapped = rg.ring, rg.mapped
        def bridge(inside, outside, keep, desired):
            mesh, bc, side = g.grid(add(N, 1.0), 2.0)
            mesh = keyed(mesh, bc, side, length_at(bc))
            mesh = g.set_position(mesh, pick(gt(side, 0.5), outside(bc), inside(bc), 'VECTOR'))
            bfc, _bfr = face_cell()
            mesh = g.delete_faces(mesh, no(keep(bfc)))
            normal = g.normal()
            centre = g.on(g.position(), 'FACE', 'FLOAT_VECTOR')
            return g.flip(mesh, lt(g.vec('DOT_PRODUCT', normal, desired(centre), out='Value'), 0.0))

        up = lambda centre: (0.0, 0.0, 1.0)
        down = lambda centre: (0.0, 0.0, -1.0)
        at_height = lambda zz: (lambda bc: ring_point(B(m('MODULO', bc, N)), 1.0, zz))
        out_height = lambda zz: (lambda bc: ring_point(B_out(m('MODULO', bc, N)), 1.0, zz))
        open_top = g.when(no(has_ceiling), bridge(at_height(wall_h), out_height(wall_h),
                                                   lambda fcol: no(both(door_at(fcol), lt(R2, 0.5))), up))
        at_foot = lambda bc: ring_point(B(m('MODULO', bc, N)), 1.0, foot(bc))
        out_foot = lambda bc: ring_point(B_out(m('MODULO', bc, N)), 1.0, foot(src(bc)))
        at_line = lambda bc: ring_point(B(m('MODULO', bc, N)), 1.0, line_of(bc))
        out_line = lambda bc: ring_point(B_out(m('MODULO', bc, N)), 1.0, line_of(src(bc)))
        threshold = bridge(at_foot, out_foot, door_at, up)
        soffit = bridge(at_line, out_line,
                        lambda fcol: both(door_at(fcol), either(gt(R2, 0.5), has_ceiling)), down)
        # the oculus rim: the ceiling's last ring to the roof's (a Follow roof only)
        h_last, s_last, z_last = ring('hc', Kc), ring('sc', Kc), ring('zc', Kc)
        rim_in = lambda bc: ring_point(B(m('MODULO', mapped(bc, h_last), N)), s_last, add(wall_h, z_last))
        rim_out = lambda bc: ring_point(B_out(m('MODULO', mapped(bc, h_last), N)), s_last, add(add(wall_h, th), z_last))
        def toward_axis(centre):
            d = g.sep(centre)
            return g.xyz(sub(cx, d['X']), sub(cy, d['Y']), 0.0)

        oculus = g.when(both(ring_ceiling, gt(se, 1e-4)),
                        bridge(rim_in, rim_out, lambda fcol: 1.0, toward_axis))
        # jambs: at each doorway's two edges, a strip of R1 faces from the inside wall to the outside one. Grid columns
        # 2c and 2c + 1 are the inside and outside of boundary point c; the faces between pairs are taken out
        jmesh, jx, jr = g.grid(mul(add(N, 1.0), 2.0), add(R1, 1.0))
        jc = m('FLOOR', div(add(jx, 0.25), 2.0))
        jside = m('MODULO', jx, 2.0)
        jj = m('MODULO', jc, N)
        jz = wall_z(jr, wall_h, R2, foot(jj), line_of(jj))
        jz_out = wall_z(jr, wall_h, R2, foot(src(jj)), line_of(src(jj)))
        jmesh = keyed(jmesh, jx, jr, add(length_at(jc), mul(jside, th)))
        jmesh = g.set_position(jmesh, pick(gt(jside, 0.5), ring_point(B_out(jj), 1.0, jz_out), ring_point(B(jj), 1.0, jz),
                                           'VECTOR'))
        jfx, _jfr = face_cell()
        jcol = div(jfx, 2.0)                                     # the face's boundary point (whole for kept faces)
        pair = lt(m('MODULO', jfx, 2.0), 0.5)
        right = door_at(jcol)
        left = door_at(add(jcol, sub(N, 1.0)))
        edge = gt(m('ABSOLUTE', sub(right, left)), 0.5)
        jmesh = g.delete_faces(jmesh, no(both(both(pair, edge), lt(jcol, sub(N, 0.5)))))
        jn = g.normal()
        jt = g.sample(bnd, g.named('tan', 'FLOAT_VECTOR'), m('MODULO', jcol, N), 'FLOAT_VECTOR')
        jwant = g.vec('SCALE', jt, sub(mul(right, 2.0), 1.0))
        jambs = g.flip(jmesh, lt(g.vec('DOT_PRODUCT', jn, jwant, out='Value'), 0.0))
        reveals = g.node('GeometryNodeJoinGeometry', g.at())
        for part in (threshold, soffit, jambs):
            g.feed(reveals.inputs['Geometry'], part)
        reveals = g.when(gt(gi['Doorways'], 0.5), reveals.outputs['Geometry'])
        return open_top, oculus, reveals

    def welded(self, inner, floor_grid, ceiling_grid, outer, roof_grid, open_top, oculus, reveals):
        """8 (continued) · every part joined (the outer skin's only with Outer Skin on), each face tagged inside or
        outside, UVs laid, then welded."""
        g, T, skin = self.g, self.T, self.skin
        m, mul, div, lt, gt, pick, either = g.m, g.mul, g.div, g.lt, g.gt, g.pick, g.either
        def tagged(geo, outside):
            return g.store(geo, '_out', outside, 'FLOAT', 'FACE')

        skin_parts = g.node('GeometryNodeJoinGeometry', g.at())
        for part in (tagged(outer, 1.0), tagged(roof_grid, 1.0), tagged(open_top, 1.0), tagged(oculus, 1.0),
                     tagged(reveals, 0.0)):
            g.feed(skin_parts.inputs['Geometry'], part)
        everything = g.node('GeometryNodeJoinGeometry', g.at())
        for part in (tagged(inner, 0.0), tagged(floor_grid, 0.0), tagged(ceiling_grid, 0.0),
                     g.when(skin, skin_parts.outputs['Geometry'])):
            g.feed(everything.inputs['Geometry'], part)
        # UVs before the weld, while each part still has its own points: walls run along the plan, flat faces are
        # projected from above (both in tiles)
        pos3 = g.sep(g.position())
        nz = g.sep(g.normal())['Z']
        flat = either(gt(m('ABSOLUTE', nz), 0.7), g.named('_top'))      # (a Cave Vault's faces: all from above)
        # Inside walls share corner vertices. Project per face along its horizontal tangent.
        normal = g.on(g.normal(), 'FACE', 'FLOAT_VECTOR')
        tangent = g.vec('CROSS_PRODUCT', (0., 0., 1.), normal)
        along = div(g.vec('DOT_PRODUCT', tangent, g.position(), 'Value'), T)
        u = pick(g.named('_partition'), along, g.on(g.named('_lu')))
        uv = g.xyz(pick(flat, div(pos3['X'], T), u), div(pick(flat, pos3['Y'], pos3['Z']), T), 0.0)
        geo = g.store(everything.outputs['Geometry'], 'UVMap', uv, 'FLOAT2', 'CORNER')
        merge = g.node('GeometryNodeMergeByDistance', g.at())
        g.feed(merge.inputs['Geometry'], geo)
        g.feed(merge.inputs['Distance'], mul(T, 1e-4))
        loose = g.node('GeometryNodeDeleteGeometry', g.at(), domain='EDGE', mode='ALL')
        g.feed(loose.inputs['Geometry'], merge.outputs['Geometry'])
        g.feed(loose.inputs['Selection'],
               lt(g.node('GeometryNodeInputMeshEdgeNeighbors', g.at()).outputs['Face Count'], 0.5))
        geo = loose.outputs['Geometry']
        return geo

    def rock_roughness(self, pl, bd, ht, geo):
        # Rock Roughness: every welded vertex pushed out from or in toward the room's axis by a smooth noise of where it
        # is (shared vertices move together, so nothing opens), nothing at the foot and full from a tile up
        g, gi, T, skin, th, tiles = self.g, self.gi, self.T, self.skin, self.th, self.tiles
        sub, mul, div, lo, clamp, pick, no = g.sub, g.mul, g.div, g.lo, g.clamp, g.pick, g.no
        col_w, z0, cx, cy, wall_h = pl.col_w, pl.z0, bd.cx, bd.cy, ht.wall_h
        pos = g.position()
        ps_ = g.sep(pos)
        seed = gi['Rock Variation']
        noise = g.node('ShaderNodeTexNoise', g.at(), noise_dimensions='3D')
        # (a Cave Vault's roof samples the noise where the vault under it is, '_nz' lower, and moves with it)
        g.feed(noise.inputs['Vector'], g.vec('ADD', g.vec('SUBTRACT', pos, g.xyz(0.0, 0.0, g.named('_nz'))),
                                             g.xyz(mul(seed, 37.17), mul(seed, 91.31), mul(seed, 13.7))))
        g.feed(noise.inputs['Scale'], div(1.0, mul(T, 1.5)))
        g.feed(noise.inputs['Detail'], 1.0)
        g.feed(noise.inputs['Roughness'], 0.5)
        nz_ = mul(sub(noise.outputs['Fac'], 0.5), 2.0)
        limit = lo(mul(col_w, 0.45), pick(skin, mul(th, 0.33), mul(col_w, 0.45)))
        amount = mul(lo(tiles('Rock Roughness (tiles)'), limit),
                     clamp(div(sub(ps_['Z'], z0), lo(mul(T, 0.5), mul(wall_h, 0.4))), 0.0, 1.0))
        radial = g.vec('NORMALIZE', g.xyz(sub(ps_['X'], cx), sub(ps_['Y'], cy), 0.0))
        rough = g.node('GeometryNodeSetPosition', g.at())
        g.feed(rough.inputs['Geometry'], geo)
        # a Cave Vault's points inside the top of the wall ('_cv') move up and down instead (a height field stays one)
        cv = g.named('_cv')
        g.feed(rough.inputs['Offset'], g.vec('ADD', g.vec('SCALE', radial, mul(mul(nz_, amount), no(cv))),
                                             g.xyz(0.0, 0.0, mul(mul(nz_, amount), cv))))
        geo = rough.outputs['Geometry']
        return geo

    def roles(self, pl, ht, geo):
        # 9 · roles, Tint, material
        g, gi, go, floor_on, not_cave = self.g, self.gi, self.go, self.floor_on, self.not_cave
        gt, pick, both, either = g.gt, g.pick, g.both, g.either
        n_cp, tri, has_ceiling = pl.n_cp, ht.tri, ht.has_ceiling
        nz = g.sep(g.normal())['Z']
        facing_up = gt(nz, 0.7)
        outside = gt(g.named('_out'), 0.5)
        role = pick(outside, pick(facing_up, gi['Roof Role'], gi['Outside Role'], 'INT'),
                    pick(facing_up, gi['Floor Role'], gi['Wall Role'], 'INT'), 'INT')
        geo = g.store(geo, 'ps1_surface_role', role, 'INT', 'FACE')
        shade = g.node('ShaderNodeMapRange', g.at())
        g.feed(shade.inputs['Value'], nz)
        shade.inputs['From Min'].default_value = -1.0
        shade.inputs['From Max'].default_value = 0.0
        g.feed(shade.inputs['To Min'], gi['Shade Underside'])
        shade.inputs['To Max'].default_value = 1.0
        grey = g.node('FunctionNodeCombineColor', g.at())
        for channel in ('Red', 'Green', 'Blue'):
            g.feed(grey.inputs[channel], shade.outputs['Result'])
        grey.inputs['Alpha'].default_value = 1.0
        tint = g.node('ShaderNodeMix', g.at(), data_type='RGBA', blend_type='MULTIPLY')
        tint.inputs['Factor'].default_value = 1.0
        g.feed(tint.inputs['A'], gi['Tint'])
        g.feed(tint.inputs['B'], grey.outputs['Color'])
        geo = g.store(geo, 'Tint', tint.outputs['Result'], 'FLOAT_COLOR', 'CORNER')
        drop = g.node('GeometryNodeRemoveAttribute', g.at())
        g.feed(drop.inputs['Geometry'], geo)
        drop.inputs['Pattern Mode'].default_value = 'Wildcard'
        drop.inputs['Name'].default_value = '_*'
        mat = g.node('GeometryNodeSetMaterial', g.at())
        g.feed(mat.inputs['Geometry'], drop.outputs['Geometry'])
        g.feed(mat.inputs['Material'], gi['Material'])
        smooth = g.node('GeometryNodeSetShadeSmooth', g.at())
        g.feed(smooth.inputs['Geometry'], mat.outputs['Geometry'])
        g.feed(smooth.inputs['Shade Smooth'], False)
        warn = g.node('GeometryNodeWarning', g.at(), warning_type='WARNING')
        g.feed(warn.inputs['Show'], both(tri, either(both(floor_on, g.no(self.vault_floor)), both(has_ceiling, not_cave))))
        warn.inputs['Message'].default_value = ('Sharp inside corner. Choose Grid for a tiled floor or Cave Vault '
                                                'for a raised ceiling. Other fills can span the outline with triangles.')
        # nothing for a plan of fewer than three points (the warning's switch is only there to have it checked)
        shown = g.pick(warn.outputs['Show'], smooth.outputs['Geometry'], smooth.outputs['Geometry'], 'GEOMETRY')
        centre = g.node('GeometryNodeWarning', g.at(), warning_type='WARNING')
        g.feed(centre.inputs['Show'], self.centre_warning)
        centre.inputs['Message'].default_value = ('Centre paused. Use a level four-sided grid with its own floor, '
                                                   'Flat ceiling, Outer Skin off. Courtyard needs 10 cells each way, '
                                                   'Split Route needs 8. Reduce Column Width or enlarge the plan.')
        shown = g.pick(centre.outputs['Show'], shown, shown, 'GEOMETRY')
        g.feed(go.inputs['Geometry'], g.when(gt(n_cp, 2.5), shown))

    def menu_defaults(self):
        for item in self.ng.interface.items_tree:
            if item.item_type == 'SOCKET' and item.in_out == 'INPUT' and item.name in MENUS:
                item.default_value = MENU_DEFAULTS[item.name]
                item.menu_expanded = True


def _build(ng):
    """Build the Room group into ng, one stage after another (see _RoomBuild: the order is the nodes' order)."""
    b = _RoomBuild(ng)                                   # the interface, the group's input and the settings
    pl = b.the_plan()                                    # 1 · the plan
    co = b.columns(pl)                                   # 2 · the plan's points and their columns
    bd = b.boundary(pl, co)                              # 3 · the boundary, and the rings' centre
    ht = b.heights(pl, co, bd)                           # 4 · heights and counts
    rg = b.ring_table(pl, bd, ht)                        # 5 · the rings
    inner = b.inside(bd, ht, rg)                         # 6 · the inside
    vt = b.cave_vault(pl, bd, ht)                        # 6b · Cave Vault
    floor_grid, ceiling_grid = b.floor_and_ceiling(co, bd, ht, vt)
    outer, roof_grid = b.outer_skin(bd, ht, rg, vt)      # 7 · the outer skin
    open_top, oculus, reveals = b.meeting(bd, ht, rg)    # 8 · where the two shells meet
    geo = b.welded(inner, floor_grid, ceiling_grid, outer, roof_grid, open_top, oculus, reveals)
    geo = b.rock_roughness(pl, bd, ht, geo)
    b.roles(pl, ht, geo)                                 # 9 · roles, Tint, material
    b.menu_defaults()
    b.g.place()                                          # the layout, in one go


def plan_points(plan):
    """(spline type, [(x, y) in tiles], cyclic) for a preset plan."""
    kind = plan[0]
    if kind == 'BOX':
        w, l = plan[1] / 2.0, plan[2] / 2.0
        return 'POLY', [(-w, -l), (w, -l), (w, l), (-w, l)]
    if kind == 'POLYGON':
        n, r = int(plan[1]), plan[2]
        # a flat side at the bottom (toward -Y), so a doorway at the start of the plan faces the viewer
        a0 = -math.pi / 2.0 - math.pi / n
        return 'POLY', [(r * math.cos(a0 + 2.0 * math.pi * k / n), r * math.sin(a0 + 2.0 * math.pi * k / n))
                        for k in range(n)]
    if kind == 'POINTS':
        return 'POLY', list(plan[1])
    if kind == 'ROUND':
        r = plan[1]
        return 'ROUND', [(r, 0.0), (0.0, r), (-r, 0.0), (0.0, -r)]
    return 'BLOB', list(plan[1])


def box_doors(sides, courtyard=False):
    """The Box Room's doorways, one in the middle of each end, round a plan of four sides of these lengths: a box plan
    runs from its (-x, -y) corner along X first, so the ends are the first and third sides. Summed in this order, a
    W x L box gives exactly the positions the Box Room has always had."""
    a, b, c, d = sides
    total = (a + b) + (c + d)
    result = {'Door 1 Position': (a / 2) / total, 'Door 2 Position': ((c / 2 + a) + b) / total}
    if courtyard:
        result.update({'Door 3 Position': (a + b / 2) / total, 'Door 4 Position': 1. - d / (2 * total)})
    return result


def make_plan_curve(name, plan, tile):
    """A plan curve for a preset: a four-point box (straight sides), a circle (four Bezier points) or an organic
    outline (Bezier, smooth handles), counter-clockwise, its points the handles."""
    kind, points = plan_points(plan)
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    if kind == 'POLY':
        sp = cu.splines.new('POLY')
        sp.points.add(len(points) - 1)
        for pt, (x, y, *z) in zip(sp.points, points):        # a fitted plan's points keep their heights
            pt.co = (x * tile, y * tile, (z[0] if z else 0.0) * tile, 1.0)
    else:
        sp = cu.splines.new('BEZIER')
        sp.bezier_points.add(len(points) - 1)
        for bp, (x, y) in zip(sp.bezier_points, points):
            bp.co = (x * tile, y * tile, 0.0)
            if kind == 'ROUND':
                bp.handle_left_type = bp.handle_right_type = 'ALIGNED'
                k = 0.5523 * math.hypot(x, y) * tile
                tx, ty = -y / math.hypot(x, y), x / math.hypot(x, y)      # counter-clockwise tangent
                bp.handle_left = (x * tile - tx * k, y * tile - ty * k, 0.0)
                bp.handle_right = (x * tile + tx * k, y * tile + ty * k, 0.0)
            else:
                bp.handle_left_type = bp.handle_right_type = 'AUTO'
    sp.use_cyclic_u = True
    return cu


TURN = 0.17         # radians: an outline turning less than this at a vertex runs straight on through it


def selection_outline(context):
    """The outline of the selection in mesh Edit Mode, as world points in order round it: the boundary of the
    selected faces when they are two or more and have one boundary loop, or a closed loop of selected edges.
    Returns (points, edge lengths, whether the loop is free: edges only, no faces on them) or (None, None, False)."""
    found = _outline_loop(context)
    if found is None:
        return None, None, False
    pts, _edges, free = found
    lengths = [(pts[i] - pts[i - 1]).length for i in range(len(pts))]
    return pts, lengths, free


def _outline_loop(context):
    """(world points in order round the outline, whether the edge from each point to the next is marked with Mark Cave
    Entrance, free), or None."""
    ob = context.edit_object
    if ob is None or ob.type != 'MESH':
        return None
    import bmesh
    bm = bmesh.from_edit_mesh(ob.data)
    faces = [f for f in bm.faces if f.select]
    if len(faces) >= 2:
        edges = [e for e in bm.edges if sum(f.select for f in e.link_faces) == 1]
    elif not faces:
        edges = [e for e in bm.edges if e.select]
    else:
        return None
    if len(edges) < 3:
        return None
    nbrs = {}
    for e in edges:
        a, b = e.verts
        nbrs.setdefault(a, []).append(b)
        nbrs.setdefault(b, []).append(a)
    if any(len(n) != 2 for n in nbrs.values()):
        return None                             # not one simple loop (a hole, two regions, a branch)
    start = min(nbrs, key=lambda v: v.index)
    loop, prev, here = [start], None, start
    while True:
        nxt = nbrs[here][0] if nbrs[here][0] is not prev else nbrs[here][1]
        if nxt is start:
            break
        loop.append(nxt)
        prev, here = here, nxt
        if len(loop) > len(nbrs):
            return None
    if len(loop) != len(nbrs):
        return None                             # more than one loop
    mw = ob.matrix_world
    pts = [mw @ v.co for v in loop]
    from .edit_routes import ENTRANCE
    layer = bm.edges.layers.int.get(ENTRANCE)
    chosen = set(edges)
    ring = [next(e for e in loop[i].link_edges if e in chosen and e.other_vert(loop[i]) is loop[(i + 1) % len(loop)])
            for i in range(len(loop))]
    marked = [bool(layer is not None and e[layer]) for e in ring]
    return pts, marked, not faces and not any(e.link_faces for e in edges)


def _corner_indices(points):
    """Indices of the points where the outline turns by more than TURN (seen from above); every point if it never
    does (outline_corners, by index)."""
    keep = []
    n = len(points)
    for i in range(n):
        a, b, c = points[i - 1], points[i], points[(i + 1) % n]
        u = (b - a).to_2d()
        w = (c - b).to_2d()
        if u.length < 1e-9 or w.length < 1e-9:
            continue
        if abs(u.angle_signed(w, 0.0)) > TURN:
            keep.append(i)
    return keep if len(keep) >= 3 else list(range(n))


def _columns_like_the_generator(corners, col_w, ceiling):
    """How many wall columns the Room puts on each side of a plan of these corners (tile units, counter-clockwise),
    with Columns Per Side 0, Column Width col_w and the Auto Floor Fill: section 2 of _build, in Python."""
    n = len(corners)
    side = [(corners[(i + 1) % n] - corners[i]).length for i in range(n)]

    def rnd(x):
        return max(math.floor(x + 0.5), 1)
    flat = [c.to_2d() for c in corners]
    convex = all((flat[i] - flat[i - 1]).cross(flat[(i + 1) % n] - flat[i]) > 0.0 for i in range(n))
    if n == 4 and convex:
        nu, nv = rnd(max(side[0], side[2]) / col_w), rnd(max(side[1], side[3]) / col_w)
        if ceiling in ('Gable', 'Vault', 'Hip'):
            if nv < nu + 0.5:
                nv += nv % 2
            else:
                nu += nu % 2
        return [nu, nv, nu, nv]
    counts = [rnd(s / col_w) for s in side]
    total = sum(counts)
    if total > CENTRE:
        longest = max(side)
        first = min(i for i in range(n) if side[i] > longest - 1e-5)
        counts[first] += (4 - total % 4) % 4
    return counts


def fit_plan(points, tile, ceiling):
    """The plan for a room fitted on an outline (world points, counter-clockwise): its
    points (world), and whether they are the outline's corners (each side cut into columns at Column Width) or every
    point of it (one column per edge). Corners only when the Room's own columns land exactly on the outline's points,
    as a tile grid's do, so the walls stand on the floor's own vertices either way. Returns (start index,
    plan point indices, Column Width in tiles or None for every point)."""
    n = len(points)
    corners = _corner_indices(points)
    lengths = sorted((points[(i + 1) % n] - points[i]).length / tile for i in range(n))
    col_w = max(0.25, lengths[len(lengths) // 2])
    if len(corners) < n:
        local = [points[i] / tile for i in corners]
        counts = _columns_like_the_generator(local, col_w, ceiling)
        ok = True
        for k, a in enumerate(corners):
            b = corners[(k + 1) % len(corners)]
            run = (b - a) % n or n
            if counts[k] != run:
                ok = False
                break
            for j in range(1, run):
                want = points[a].lerp(points[b], j / run)
                if (points[(a + j) % n] - want).length > 1e-3 * tile:
                    ok = False
                    break
            if not ok:
                break
        if ok:
            return corners[0], corners, col_w
    return 0, list(range(n)), None


def door_runs(points, marked):
    """Each run of marked outline edges (marked[i]: the edge from point i to the next) as (middle, length) along the
    outline from point 0 (world units), in order round it."""
    n = len(points)
    if not any(marked):
        return []
    along = [0.0]
    for i in range(n):
        along.append(along[-1] + (points[(i + 1) % n] - points[i]).length)
    if all(marked):
        return [(along[-1] / 2.0, along[-1])]
    start = next(i for i in range(n) if marked[i] and not marked[i - 1])
    runs = []
    i = start
    for _step in range(n):
        if marked[i] and not marked[i - 1]:
            j = i
            length = 0.0
            while marked[j % n]:
                length += along[j % n + 1] - along[j % n]
                j += 1
            runs.append(((along[i] + length / 2.0) % along[-1], length))
        i = (i + 1) % n
    return runs


def outline_problem(points):
    """Why an outline (world points in order round it) cannot be a room's plan, or None. The plan is the outline seen
    from above: a loop standing upright (round a doorway in a wall) closes next to no floor there, and one that crosses
    itself seen from above (a figure of eight) has no inside; the room built on either folded through itself."""

    def crosses(a, b, c, d):
        def side(p, q, r):
            return (q - p).cross(r - p)
        return (side(a, b, c) * side(a, b, d) < 0.0) and (side(c, d, a) * side(c, d, b) < 0.0)
    flat = [p.to_2d() for p in outline_corners(points)]         # the corners only: a long outline stays quick
    n = len(flat)
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue                                    # neighbours through the closing edge
            if crosses(flat[i], flat[(i + 1) % n], flat[j], flat[(j + 1) % n]):
                return 'The selected outline crosses itself seen from above'
    n = len(points)
    flat = [p.to_2d() for p in points]
    plan = 0.5 * abs(sum(flat[i - 1].cross(flat[i]) for i in range(n)))
    true = 0.5 * sum((points[i - 1].cross(points[i]) for i in range(n)), points[0] * 0).length
    if true <= 0.0 or plan < 0.3 * true:
        return 'The selected outline stands upright (or nearly): seen from above it closes next to no floor'
    return None


def outline_corners(points):
    """The points where the outline turns by more than TURN (seen from above); every point if it never does."""
    keep = []
    n = len(points)
    for i in range(n):
        a, b, c = points[i - 1], points[i], points[(i + 1) % n]
        u = (b - a).to_2d()
        w = (c - b).to_2d()
        if u.length < 1e-9 or w.length < 1e-9:
            continue
        if abs(u.angle_signed(w, 0.0)) > TURN:
            keep.append(b)
    return keep if len(keep) >= 3 else list(points)


class PS1_OT_live_room_add(bpy.types.Operator):
    """Add a live room or hall on a plan curve: walls, floor, ceiling, doorways and an optional outer skin, rebuilt at
about a tile a face whatever its size. Tab edits the plan: drag a point and the wall goes with it (the room gets more
faces, not bigger ones). In Edit Mode it is fitted to the selected faces or edge loop: marked edges (Mark Cave
Entrance) are its doorways, its walls follow a sloping floor, and Bake and Join welds it into the mesh"""
    bl_idname = 'ps1.live_room_add'
    bl_label = 'Add Live Room / Hall'
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name='Start As', items=[(k, v[0], v[1]) for k, v in PRESETS.items()],
                         default='STONE_HILL_HOUSE')
    sides: IntProperty(name='Sides', default=5, min=3, max=12,
                       description='Small Room: how many straight sides the plan has (3 a triangle, 4 a box, 6 a hexagon)')
    size: FloatProperty(name='Size (tiles)', default=2.5, min=0.5, max=50.0,
                        description='Small Room: centre to corner, in tiles')
    width: FloatProperty(name='Width (tiles)', default=8.0, min=1.0, max=200.0,
                         description='Box Room: across, along X')
    length: FloatProperty(name='Length (tiles)', default=10.0, min=1.0, max=200.0,
                          description='Box Room: along Y; a doorway sits in the middle of each end')
    house_width: FloatProperty(name='Building Width (tiles)', default=0., min=0., max=200.,
                               description='Size across X. Zero keeps the preset width. Positive sizes start at one tile')
    house_length: FloatProperty(name='Building Length (tiles)', default=0., min=0., max=200.,
                                description='Size along Y. Zero keeps the preset length. The roof follows the new plan')
    walkway_width: IntProperty(name='Walkway Width (cells)', default=3, min=2, max=4,
                               description='Width around the centre in grid cells, limited by the plan')
    island_shift: IntProperty(name='Island Shift (cells)', default=0, min=-1, max=1,
                              description='Move the island one cell across if both paths have room')
    chamber_offset: IntProperty(name='Chamber Offset (tiles)', default=3, min=2, max=4,
                                description='How far the middle room sits to one side of the two end rooms')
    mirror_plan: BoolProperty(name='Mirror Plan', default=False, description='Put the bend or the side room on the left')
    basin_depth: FloatProperty(name='Basin Depth (tiles)', default=.75, min=0., max=.8,
                               description='Lower the centre while keeping the doorways level. Zero flattens the floor')
    started_on_mesh: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})
    wings: IntProperty(name='Wings', default=4, min=3, max=4,
                       description='Three arms leave the west side closed. Four open a route in each direction')
    wing_depth: IntProperty(name='Wing Depth (tiles)', default=4, min=3, max=6,
                            description='Length of each end room beyond its three-tile passage')
    porch_depth: FloatProperty(name='Porch Depth (tiles)', default=1., min=.5, max=2.,
                               description='Recess the front door between angled side walls')
    passage_width: FloatProperty(name='Passage Width (tiles)', default=2., min=2., max=3.,
                                 description='Width between the halls, independent of the two outside doors')
    flare: BoolProperty(name='Flared Passage', default=True,
                        description='Clip both inside corners at each end of the link. Off keeps square turns')
    edit_plan: BoolProperty(name='Edit Plan', default=False, description='Enter Edit Mode on the plan straight away')
    fit_selection: BoolProperty(
        name='Fit the Selection', default=True,
        description='In mesh Edit Mode with two or more faces, or a closed loop of edges, selected: the plan is the '
                    "selection's outline (a corner wherever it turns), its columns are the outline's edges, its walls' "
                    'feet follow the outline\'s heights, each run of edges marked with Mark Cave Entrance is a doorway, '
                    'and the room has no floor of its own (the selected faces are its floor; a loop of bare edges gets '
                    'a floor). Bake and Join welds it into the mesh. Off: the preset\'s own plan, centred on the '
                    'selection')
    fitted: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        if context.mode in {'OBJECT', 'EDIT_MESH'}:
            return True
        cls.poll_message_set('Works in Object Mode (adds at the 3D cursor) or mesh Edit Mode (starts on the selected '
                             'faces)')
        return False

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, 'preset')
        fitted = self.fitted
        if context.mode == 'EDIT_MESH' or fitted or getattr(self, 'started_on_mesh', False):
            layout.prop(self, 'fit_selection')
        if self.preset == 'SMALL_ROOM' and not fitted:
            layout.prop(self, 'sides')
            layout.prop(self, 'size')
        if self.preset == 'BOX_ROOM' and not fitted:
            layout.prop(self, 'width')
            layout.prop(self, 'length')
        elif PRESETS[self.preset][2][0] == 'BOX' and not fitted:
            layout.prop(self, 'house_width')
            layout.prop(self, 'house_length')
            if self.preset in {'SUNKEN_HALL', *LOOP_ROOMS}:
                limit = 10 if self.preset == 'COURTYARD' else 8
                layout.label(text=f'Minimum {limit} tiles per side. Zero uses the preset size.')
        if not fitted:
            for field in LAYOUT_FIELDS.get(self.preset, ()):
                layout.prop(self, field)
        elif self.preset in LAYOUT_FIELDS:
            layout.label(text='Use Object Mode for the preset outline and floor', icon='INFO')
        if self.preset == 'ROOM_NETWORK' and not fitted:
            layout.prop(self, 'wings')
            layout.prop(self, 'wing_depth')
            layout.prop(self, 'passage_width')
        if self.preset == 'PORCH_HOUSE' and not fitted:
            layout.prop(self, 'porch_depth')
        if self.preset == 'LINKED_HALLS' and not fitted:
            layout.prop(self, 'passage_width')
            layout.prop(self, 'flare')
        layout.prop(self, 'edit_plan')

    def execute(self, context):
        api = core()
        from .live_revolve import _selection_anchor
        label, _desc, plan, values = PRESETS[self.preset]
        self.started_on_mesh = context.mode == 'EDIT_MESH'
        if self.preset in LOOP_ROOMS:
            values = {**values, 'Walkway Width (cells)': self.walkway_width, 'Island Shift (cells)': self.island_shift}
        elif self.preset in {'WINDING_CHAMBERS', 'HIDDEN_GROTTO'}:
            plan, doors = (winding_plan(self.chamber_offset, self.mirror_plan)
                           if self.preset == 'WINDING_CHAMBERS' else grotto_plan(self.mirror_plan))
            values = {**values, **doors}
        elif self.preset == 'SUNKEN_HALL':
            values = {**values, 'Basin Depth (tiles)': self.basin_depth}
        elif self.preset == 'ROOM_NETWORK':
            plan, doors = room_network(self.wings, self.wing_depth, self.passage_width)
            values = {**values, **doors}
        elif self.preset == 'PORCH_HOUSE':
            plan, doors = porch_plan(self.porch_depth)
            values = {**values, **doors}
        elif self.preset == 'LINKED_HALLS':
            plan, doors = linked_plan(self.passage_width, self.flare)
            values = {**values, **doors}
        if plan[0] == 'POLYGON':
            plan = ('POLYGON', self.sides, self.size)
            label = f'Small Room ({self.sides} sides)'
        if self.preset == 'BOX_ROOM':
            W, L = self.width, self.length
            plan = ('BOX', W, L)
            label = f'Box Room ({W:g} x {L:g})'
            values = dict(values, **box_doors((W, L, W, L)))
        elif plan[0] == 'BOX' and (self.house_width or self.house_length or self.preset in LODGES or self.preset in {'SUNKEN_HALL', *LOOP_ROOMS}):
            # Fit the Selection still takes precedence over standalone size controls.
            minimum = {'SUNKEN_HALL': 8., 'SPLIT_ROUTE': 8., 'COURTYARD': 10.}.get(self.preset, 1.)
            W = max(minimum, self.house_width or plan[1])
            L = max(minimum, self.house_length or plan[2])
            plan = ('BOX', W, L)
            values = dict(values, **box_doors((W, L, W, L), self.preset == 'COURTYARD'))
        location, tile = (None, None)
        found, source = None, None
        self.fitted = False
        if context.mode == 'EDIT_MESH' and self.fit_selection:
            found = _outline_loop(context)
        if found is not None:
            from . import edit_common as E
            source = context.edit_object
            tile = E.tile_of(context, source)
            outline, marked, free_loop = found
            why = outline_problem(outline)
            if why:
                self.report({'WARNING'}, why + '. Select faces, or a closed loop of edges, lying on the floor; or turn '
                                         'off Fit the Selection to put the preset\'s own plan on it')
                return {'CANCELLED'}
            n = len(outline)
            if sum(p.to_2d()[0] * q.to_2d()[1] - q.to_2d()[0] * p.to_2d()[1]
                   for p, q in zip(outline, outline[1:] + outline[:1])) < 0.0:
                # counter-clockwise seen from above, as the Room draws its plan (marks follow their edges)
                outline = outline[::-1]
                marked = [marked[(n - 2 - i) % n] for i in range(n)]
            rise = (max(p.z for p in outline) - min(p.z for p in outline)) / tile
            wall = values.get('Wall Height (tiles)', 2.0)
            if rise > wall + 1e-4:
                self.report({'WARNING'}, f'The selected outline rises {rise:.2f} tiles, more than this preset\'s Wall '
                                         f'Height ({wall:g}): the ceiling would come down to the floor. Choose a '
                                         'taller preset, or select a flatter part of the floor')
                return {'CANCELLED'}
            if all(marked):
                self.report({'WARNING'}, 'Every edge of the outline is marked as a doorway (Mark Cave Entrance): the '
                                         'room would have no walls. Clear some marks with Mark Cave Entrance (Clear)')
                return {'CANCELLED'}
            ceiling = values.get('Ceiling', MENU_DEFAULTS['Ceiling'])
            start, keep, col_w = fit_plan(outline, tile, ceiling)
            outline = outline[start:] + outline[:start]
            marked = marked[start:] + marked[:start]
            keep = [(i - start) % n for i in keep]
            runs = door_runs(outline, marked)
            if len(runs) > DOORS:
                self.report({'WARNING'}, f'{len(runs)} separate runs of edges are marked as doorways (Mark Cave '
                                         f'Entrance); a room has at most {DOORS}. Clear the marks on some, or join '
                                         'neighbouring runs')
                return {'CANCELLED'}
            corners = [outline[i] for i in keep]
            location = sum(corners, corners[0] * 0) / len(corners)
            location.z = sum(p.z for p in outline) / len(outline)
            plan = ('POINTS', [((p.x - location.x) / tile, (p.y - location.y) / tile, (p.z - location.z) / tile)
                               for p in corners])
            # selected faces (or a loop round faces) are the room's floor; a loop of bare edges gets one of its own.
            # Corners: each side cut at Column Width (a grid's edges); every point: one column per edge
            values = dict(values, **{'Floor': free_loop})
            if col_w is None:
                values.update({'Columns Per Side': 1})
            else:
                values.update({'Columns Per Side': 0, 'Column Width (tiles)': col_w})
            if runs:
                # each run of marked edges is a doorway as wide as the run, at its middle round the plan
                total = sum((outline[(i + 1) % n] - outline[i]).length for i in range(n))
                values['Doorways'] = len(runs)
                for d, (middle, length) in enumerate(runs):
                    values[f'Door {d + 1} Position'] = middle / total
                    values[f'Door {d + 1} Width (tiles)'] = length / tile
            label = label.split(' (')[0] if self.preset != 'SMALL_ROOM' else 'Room'
            label += ' (fitted)'
            self.fitted = True
            bpy.ops.object.mode_set(mode='OBJECT')
        elif context.mode == 'EDIT_MESH':
            location, tile = _selection_anchor(context)
            if location is None:
                self.report({'WARNING'}, 'No faces are selected. Select the faces to place it on (Face Select, 3), or '
                                        'Tab to Object Mode to add it at the 3D cursor')
                return {'CANCELLED'}
            bpy.ops.object.mode_set(mode='OBJECT')
        t = tile or api.tile_size(context)
        ob = bpy.data.objects.new(label, make_plan_curve(label + ' Plan', plan, t))
        api._link(context, ob)
        ob.location = location if location is not None else context.scene.cursor.location
        apply_to_curve(context, ob, t, preset=self.preset, **values)
        if source is not None:
            # fitted on a mesh: Bake and Join welds it into that mesh, its walls on the outline's own vertices
            from .live_from_edges import ATTACH
            ob[ATTACH] = source
        if self.edit_plan:
            bpy.ops.object.mode_set(mode='EDIT')
        if source is not None and self.preset in LOOP_ROOMS:
            self.report({'INFO'}, 'Fitted to the existing outline. Use Add at Cursor for the full loop layout')
        elif source is not None and self.preset in LAYOUT_FIELDS:
            self.report({'INFO'}, 'Fitted to the existing floor. Add in Object Mode for the preset layout and floor')
        else:
            self.report({'INFO'}, f'{label}: Tab to edit the plan; drag a point and the wall goes with it')
        return {'FINISHED'}


def has_skin(ob):
    """Whether this live room is built with its Outer Skin (an outside face for its walls)."""
    for mod in getattr(ob, 'modifiers', ()):
        if mod.type == 'NODES' and mod.node_group is not None and mod.node_group.name.startswith(GROUP):
            api = core()
            ident = api._iface_identifier(mod.node_group, 'Outer Skin')
            return bool(ident is not None and api.gn_get(mod, ident, False))
    return False


def set_skin(ob, on=True):
    """Turn this live room's Outer Skin on (or off). Returns whether the room has the input."""
    for mod in getattr(ob, 'modifiers', ()):
        if mod.type == 'NODES' and mod.node_group is not None and mod.node_group.name.startswith(GROUP):
            api = core()
            ident = api._iface_identifier(mod.node_group, 'Outer Skin')
            if ident is None:
                return False
            api.gn_set(mod, ident, bool(on))
            ob.update_tag(refresh={'DATA'})
            if ob.type == 'CURVE':
                ob.data.update_tag()
            return True
    return False


def join_problem(mesh, matrix, target, against=None, tile=2.048):
    """Why Bake and Join cannot weld this room (its evaluated mesh, world matrix) into target, or None. A wall foot
    edge on an edge of the floor that already has faces on both sides (the room fitted on a patch inside a bigger
    floor) would join three faces. against: the target's mesh as it was before this room's earlier bake."""
    from mathutils import kdtree
    floor = against if against is not None else target.data
    if floor is None or not len(floor.vertices):
        return None
    tw = target.matrix_world
    tree = kdtree.KDTree(len(floor.vertices))
    for v in floor.vertices:
        tree.insert(tw @ v.co, v.index)
    tree.balance()
    faces_of = {}
    for p in floor.polygons:
        for key in p.edge_keys:
            faces_of[key] = faces_of.get(key, 0) + 1
    edge_faces = {}
    for p in mesh.polygons:
        for key in p.edge_keys:
            edge_faces[key] = edge_faces.get(key, 0) + 1
    tol = 1e-4 * float(tile)
    shared = 0
    for (a, b), count in edge_faces.items():
        if count != 1:
            continue
        ends = []
        for i in (a, b):
            hit = tree.find(matrix @ mesh.vertices[i].co)
            ends.append(hit[1] if hit[0] is not None and hit[2] <= tol else None)
        if None in ends:
            continue
        if faces_of.get(tuple(sorted(ends)), 0) >= 2:
            shared += 1
    if shared:
        return (f'{shared} of this room\'s wall foot {"edge stands" if shared == 1 else "edges stand"} on edges of '
                f'{target.name} that already join faces on both sides (the room is fitted on part of a bigger floor): '
                'a wall edge already joins other faces, and joining would give it three. Turn on Outer Skin '
                '(the walls then have an outside face, and the room stands in the floor), fit the room on a floor '
                'that ends at its walls, mark those edges as doorways with Mark Cave Entrance and fit it again, or '
                'convert a copy to Mesh instead')
    return None


def apply_to_curve(context, curve, tile=None, preset=None, **values):
    """Put the Room on a curve whose first spline is the plan. values: input name -> value (a role by name)."""
    from . import live_curves
    values = {name: contract.ROLES.index(value) if name.endswith('Role') and isinstance(value, str) else value
              for name, value in values.items()}
    mod = live_curves.attach_live_group(context, curve, make_group(), GROUP, ASSET_ID, None, tile, values)
    if preset:
        curve['ps1_room_preset'] = preset
    return live_curves.finish_live_curve(context, curve, mod)


def register():
    bpy.utils.register_class(PS1_OT_live_room_add)


def unregister():
    bpy.utils.unregister_class(PS1_OT_live_room_add)
