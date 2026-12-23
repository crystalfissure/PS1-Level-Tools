# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Cave from Opening: a cave chamber grown from an opening in the mesh you are editing, as a live piece.

The retired mesh Cave from Opening grew the chamber's rings straight into the mesh. This is the same start —
select a hole's edge loop, the vertices round it, or wall faces (they are opened first) — but the result is a
guide curve starting at the opening's floor centre and leading into the rock, with the cave as a node group on
it, like the Stair Flight or Battlement started from edges:

- the guide holds two splines: the SPINE (a Bezier the cave follows; Tab, then G moves points, E extends it,
  Alt+S swells or pinches the cave at a point, and a point's Tilt widens or narrows it there: the width is
  exp(tilt) times the height's scale, as the Cave from a Curve keeps it; the point's arrows in Edit Mode and
  Point Width / Height set both) and the MOUTH (a closed poly spline on the opening's own vertices, so ring 0 is
  the real opening and the chamber grows out of its shape);
- a throat keeps the opening's shape, then the chamber swells to its Width and Height with a flat floor, steep
  sides and a vaulted roof, and either closes in a rounded end or narrows back to the opening's size and is
  left open as an exit (Live Tunnel between Openings takes it from there);
- the floor follows the spine's height, so a cave can slope down into the rock; the rings stay plumb;
- one open shell of quads, with triangles only where the point count round changes: in the first ring where the
  opening's vertex count meets the chamber's, and as ring-step wedges. The points round a ring follow its size
  (about one per Ring Spacing, chosen for the widest ring, Alt+S included): a narrower ring halves them through one
  triangle wedge per removed point, so swelling a point adds faces instead of stretching them. A closed end is cap
  rings stepping in to a small fan round the pole; no n-gons, nothing hidden;
- Bake and Join welds ring 0 onto the hole's own vertices (no cut to the wall); an open exit becomes a
  `port_cave_n` vertex group as the mesh cave's did.

Branches: every further open spline of the guide is a side branch (Add Cave Branch makes one). The Cave group
runs the cave through the Cave Core group, then for each branch opens the wall where the spline meets it and runs the
core again from that hole's own vertices along the spline; see _build_branched.

Live Tunnel between Openings uses the same group built with a second mouth spline: the first opening's shape
blends into the second's along the spine, both ends are the openings' own vertices, and Width / Height swell the
middle. The rings carry the least common multiple of the two vertex counts so both ends meet ring for ring.

Sizes are provisional: cave cross-sections are not measured from the games yet (as edit_cave says).

The node group is built by script on demand, like the Stair Flight and Battlement, so a saved file keeps
working without the add-on; the live refresh carries files forward when the group's VERSION changes."""
import math

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty
from mathutils import Matrix, Vector

from . import contract
from . import edit_common as E
from . import node_cache
from .edit_cave import FLAT_GAIN
from .live_revolve import _NB
from .package import core

VERSION = 13         # 13: Chamber (the Chamber panel's switch) and Box Plan (Cave Core 9); the End panel; 11: Floor Role, Wall Role and Mouth Role (Roles panel) and Outside Role (Outer Skin panel): their
#                      defaults are the roles before, so nothing changes until they are set (Cave Core 8); 10: a branch's hole never pinched at a corner (the first ring folded there: a
#                      T-junction); 9: inside a tight bend the Outer Skin thins before the ring is squeezed (Cave Core 7); 8: Flat
#                      Ceiling and Wall Lean, the chamber held to 12 to 1, a weld that grows with the cave
#                      (Cave Core 6); 7: Outer Skin; 6: a guide point's Tilt widens the cave there (Cave Core 4); 5: the
#                      chamber profile lines up with the opening and the first ring stands parallel to it (Cave Core 3);
#                      4: points round a ring follow its size (Cave Core 2); 3: side branches (the Branches panel; the
#                      cave itself is the Cave Core group inside); 2: the inputs are grouped into panels (no input or
#                      value changed); 1: the first version
GROUP = 'PS1 Live · Cave'
CORE_GROUP = 'PS1 Live · Cave Core'
CORE_MARKER = 'ps1_live_cave_core'
CORE_VERSION = 9     # 9: Chamber (off: the opening's own shape the whole way, sized by each guide point's Alt+S and Tilt,
#                      and a flat end; on in saved files, which build as before) and Box Plan (the chamber at full size
#                      one ring past the throat and a flat end wall: a box room); 8: Floor Role, Wall Role and Mouth Role inputs (the Cave group feeds them); 7: inside a bend the ring and the Outer Skin share the room, the skin thinning first (each
#                      point's share of Skin Thickness stored for the skin, SKIN_ATTR); 6: Flat Ceiling and Wall Lean;
#                      the chamber held to MAX_ASPECT to 1; a Throat as long as the guide
#                      keeps the opening's shape all the way; the weld grows with the cave's reach (points far out met
#                      unwelded); up to MAX_ROUND points round a ring and MAX_CAP cap rings; 5: the reach rule leaves the
#                      Outer Skin room (Skin Room); 4: a guide point's Tilt widens or narrows the section there (width =
#                      exp(tilt) x the radius);
#                      3: the profile no longer starts one mouth edge round from the opening's first vertex (the
#                      throat twisted), the ring next to the opening stands parallel to it, a squeezed ring halves its
#                      points, and a warning for bends tighter than the cave; 2: points round a ring follow its size
#                      (ring-step halving), so Alt+S adds faces instead of stretching them; 1: the cave as version 2
#                      built it. Used inside the Cave group once for the cave and once per branch
MAX_BRANCHES = 4
MARKER = 'ps1_live_cave'
ASSET_ID = 'live_cave'
KIND = 'LIVE_CAVE'
UP = E.UP

# Width and Height go up to MAX_SIZE tiles (a chamber larger than that has faces many tiles across and slivers that
# touch at its far end); the group holds older files' larger values to it too
MAX_SIZE = 64.0
# The section's shape on top of Round Vault: squarer corners, and walls leaning in
FLAT_SOCKET = ('Flat Ceiling', 'NodeSocketFloat', 0.0, 0.0, 1.0, 'Square the section\'s corners: 1 gives upright walls '
                                                                  'and a flat ceiling (a hall or a mine chamber), 0 the '
                                                                  'vault Round Vault sets')
LEAN_SOCKET = ('Wall Lean', 'NodeSocketFloat', 0.0, 0.0, 0.5, 'Tip the walls in: the roof is this share narrower than '
                                                              'the floor (0.3: a trapezoid, as a canyon tunnel)')
# The surface role each kind of face gets (the roles before they were inputs), for the cave, its core and the tunnel
ROLE_SOCKETS = (
    ('Floor Role', 'NodeSocketInt', contract.ROLES.index('floor'), 0, len(contract.ROLES) - 1,
     'Surface role of the faces facing up: the floor'),
    ('Wall Role', 'NodeSocketInt', contract.ROLES.index('rock'), 0, len(contract.ROLES) - 1,
     'Surface role of the walls and the vault'),
    ('Mouth Role', 'NodeSocketInt', contract.ROLES.index('mouth'), 0, len(contract.ROLES) - 1,
     'Surface role of the rings next to an opening (the throat), floor and all'),
)
ROLE_PANEL = ('Roles', 'The surface role each kind of face gets: ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES)),
              True, tuple(row[0] for row in ROLE_SOCKETS))
SOCKETS = (
    # name, type, default, lo, hi, description
    ('Chamber', 'NodeSocketBool', True, None, None,
     'The cave opens out to Width x Height past the Throat. Off: a plain passage, the opening\'s own shape the whole '
     'way; Alt+S and Tilt at a guide point still size it there, and a closed end is a flat wall'),
    ('Width (tiles)', 'NodeSocketFloat', 6.0, 0.5, MAX_SIZE, 'Widest the chamber gets (never narrower than the opening)'),
    ('Height (tiles)', 'NodeSocketFloat', 4.0, 0.5, MAX_SIZE, 'Tallest the chamber gets, floor to vault (never lower than '
                                                           'the opening)'),
    ('Throat (tiles)', 'NodeSocketFloat', 1.0, 0.0, 100.0, "How far the opening's own shape carries in before the "
                                                           "chamber opens out"),
    ('Round Vault', 'NodeSocketFloat', 0.6, 0.0, 1.0, '0: steep sides and a flatter roof; 1: a round vault'),
    FLAT_SOCKET,
    LEAN_SOCKET,
    ('Box Plan', 'NodeSocketBool', False, None, None,
     'A box room: the chamber is at its full Width and Height one ring past the Throat and ends in a flat wall, '
     'instead of swelling and rounding off (with Flat Ceiling 1 and whole-tile sizes its corners are square)'),
    ('Closed End', 'NodeSocketBool', True, None, None, 'A rounded end: a chamber. Off: the cave narrows back to the '
                                                       "opening's size and is left open as an exit; Bake and Join "
                                                       'marks it as a port for Live Tunnel between Openings'),
    ('Floor Level with Opening', 'NodeSocketBool', True, None, None, 'The cave floor carries in from the bottom of '
                                                                     'the opening (and follows the guide\'s height). '
                                                                     'Off: the chamber is centred on the opening, '
                                                                     'so its floor dips below it'),
    ('Rock Roughness (tiles)', 'NodeSocketFloat', 0.15, 0.0, 2.0, 'Push the walls and vault in and out (the floor '
                                                                  'stays flat)'),
    ('Ring Spacing (tiles)', 'NodeSocketFloat', 1.0, 0.25, 10.0, 'Distance between rings, and roughly the size of '
                                                                 'each wall face'),
    ('Points per Mouth Edge', 'NodeSocketInt', 0, 0, 16, 'Ring vertices per edge of the opening. 0: enough for each '
                                                          "ring's size at the Ring Spacing (a narrower ring gets fewer, "
                                                          'so swelling a guide point adds faces). 1 or more: one count '
                                                          "all the way; 1 is the opening's own (a 4-sided opening gives "
                                                          'a square-section cave, all quads)'),
    ('Rock Variation', 'NodeSocketInt', 0, 0, 10000, 'Seed for the roughness'),
    ('Profile Start', 'NodeSocketFloat', 0.0, 0.0, 1.0, "Where round the cave profile the opening's first vertex sits, "
                                                        '0..1 from the middle of the floor (set when the cave is '
                                                        'started; turn it to twist the chamber against the mouth)'),
) + ROLE_SOCKETS + (
    ('Tint', 'NodeSocketColor', (0.5, 0.5, 0.5, 1.0), None, None, 'Base vertex colour (0.5 grey is neutral in PS1 '
                                                                   'encoding); the cave darkens with depth'),
    ('Tile Size', 'NodeSocketFloat', 2.048, 0.001, 2048.0, 'Scene units per tile'),
    ('Material', 'NodeSocketMaterial', None, None, None, ''),
)
# The modifier shows the inputs in these panels (title, hint, starts closed, inputs in the order shown).
PANELS = (
    ('Chamber', 'Whether the cave opens out into a chamber, and how big and what shape the chamber is', False,
     ('Chamber', 'Width (tiles)', 'Height (tiles)', 'Throat (tiles)', 'Round Vault', 'Flat Ceiling', 'Wall Lean',
      'Box Plan')),
    ('End', 'How the far end finishes, and where the floor sits', False, ('Closed End', 'Floor Level with Opening')),
    ('Rock', 'How rough the walls are', False,
     ('Rock Roughness (tiles)', 'Rock Variation')),
    ('Detail', 'How many rings and points make up the cave, and where the profile starts', True,
     ('Ring Spacing (tiles)', 'Points per Mouth Edge', 'Profile Start')),
    ROLE_PANEL,
    ('Surface', 'Vertex colour, tile size and material', True,
     ('Tint', 'Tile Size', 'Material')),
)
# Side branches: every open spline of the guide after the first (Add Cave Branch makes one) is a branch: it leaves the
# cave through a hole cut in the cave's wall where the spline meets it, and grows a chamber (or an open exit) of its own.
BRANCH_SOCKETS = (
    ('Branch Opening Width (tiles)', 'NodeSocketFloat', 2.0, 0.5, 50.0, "How wide the hole cut in the cave's wall for a "
                                                                        'branch is (whole wall faces are taken out)'),
    ('Branch Opening Height (tiles)', 'NodeSocketFloat', 2.5, 0.5, 50.0, 'How tall the hole is, up from where the '
                                                                         "branch's guide meets the wall less half this"),
    ('Branch Width (tiles)', 'NodeSocketFloat', 4.0, 0.5, MAX_SIZE, 'Widest a branch gets (never narrower than its '
                                                                 'opening)'),
    ('Branch Height (tiles)', 'NodeSocketFloat', 3.0, 0.5, MAX_SIZE, 'Tallest a branch gets, floor to vault'),
    ('Branch Throat (tiles)', 'NodeSocketFloat', 1.0, 0.0, 100.0, "How far a branch's opening shape carries in before it "
                                                                  'opens out'),
    ('Branch Closed End', 'NodeSocketBool', True, None, None, 'A rounded end on every branch. Off: each branch narrows '
                                                              'back and is left open as an exit (a port after Bake and '
                                                              'Join, for Live Tunnel between Openings)'),
)
BRANCH_PANEL = ('Branches', 'Side passages: Add Cave Branch puts one on the guide; Tab, G aims it', True,
                tuple(row[0] for row in BRANCH_SOCKETS))
TUNNEL_VERSION = 10          # 9: Floor Role, Wall Role, Mouth Role and Outside Role, as the Cave 11; 8: as Cave Core 7 (the skin thins inside a tight bend); 7: as Cave Core 6 (Flat
#                             Ceiling, Wall Lean, 12 to 1, the weld); 6: Outer Skin; 5: a guide point's Tilt widens
#                             the tunnel there; 4: as Cave Core 3 (the profile lined up, rings parallel to the openings, the warning); 3: points round a ring follow its size;
#                             2: the inputs are grouped into panels (no input or value changed); 1: the first version
TUNNEL_GROUP = 'PS1 Live · Tunnel'
TUNNEL_MARKER = 'ps1_live_tunnel'
TUNNEL_ASSET_ID = 'live_tunnel'
TUNNEL_KIND = 'LIVE_TUNNEL'
TUNNEL_SOCKETS = (
    ('Width (tiles)', 'NodeSocketFloat', 0.0, 0.0, MAX_SIZE, "Widest the middle of the tunnel gets. 0: the openings' own "
                                                          'width all the way, a plain passage'),
    ('Height (tiles)', 'NodeSocketFloat', 0.0, 0.0, MAX_SIZE, "Tallest the middle gets, floor to vault. 0: the openings' "
                                                           'own height all the way'),
    ('Throat (tiles)', 'NodeSocketFloat', 1.0, 0.0, 100.0, "How far each opening's shape carries in before the tunnel "
                                                           'swells (with Width or Height above 0)'),
    ('Round Vault', 'NodeSocketFloat', 0.6, 0.0, 1.0, 'The swell: 0 steep sides and a flatter roof; 1 a round vault'),
    FLAT_SOCKET,
    LEAN_SOCKET,
    ('Rock Roughness (tiles)', 'NodeSocketFloat', 0.15, 0.0, 2.0, 'Push the walls and vault in and out (the floor '
                                                                  'and the two openings stay as they are)'),
    ('Ring Spacing (tiles)', 'NodeSocketFloat', 1.0, 0.25, 10.0, 'Distance between rings, and roughly the size of '
                                                                 'each wall face'),
    ('Ring Detail', 'NodeSocketInt', 0, 0, 16, 'Points round a ring, as a multiple of the fewest that meet both '
                                               'openings vertex for vertex. 0: enough for each ring\'s size at the '
                                               'Ring Spacing (a narrower ring gets fewer). 1 or more: one count all '
                                               'the way; 1 the fewest (two 4-sided doorways give a square passage, '
                                               'all quads)'),
    ('Rock Variation', 'NodeSocketInt', 0, 0, 10000, 'Seed for the roughness'),
    ('Profile Start', 'NodeSocketFloat', 0.0, 0.0, 1.0, "Where round the swell's profile the first opening's first "
                                                        'vertex sits (set when the tunnel is started)'),
) + ROLE_SOCKETS + (
    ('Tint', 'NodeSocketColor', (0.5, 0.5, 0.5, 1.0), None, None, 'Base vertex colour (0.5 grey is neutral in PS1 '
                                                                   'encoding); the tunnel darkens towards its middle'),
    ('Tile Size', 'NodeSocketFloat', 2.048, 0.001, 2048.0, 'Scene units per tile'),
    ('Material', 'NodeSocketMaterial', None, None, None, ''),
)
TUNNEL_PANELS = (
    ('Passage', 'How wide and tall the middle of the tunnel is', False,
     ('Width (tiles)', 'Height (tiles)', 'Throat (tiles)', 'Round Vault', 'Flat Ceiling', 'Wall Lean')),
    ('Rock', 'How rough the walls are', False,
     ('Rock Roughness (tiles)', 'Rock Variation')),
    ('Detail', 'How many rings and points make up the tunnel, and where the profile starts', True,
     ('Ring Spacing (tiles)', 'Ring Detail', 'Profile Start')),
    ROLE_PANEL,
    ('Surface', 'Vertex colour, tile size and material', True,
     ('Tint', 'Tile Size', 'Material')),
)
# An outer rock skin, for a cave or tunnel seen from outside (a free-standing cave, one between two floors): the shell
# is copied, turned to face out, pushed out by Skin Thickness and joined to the inside along the openings (a lip), so
# the piece is one closed slab of rock but for its openings. Off for a cave cut into land, where the land is the skin.
SKIN_SOCKETS = (
    ('Outer Skin', 'NodeSocketBool', False, None, None, 'A rock shell round the outside, joined to the inside at the '
                                                        'openings: for a cave seen from outside. Off for a cave cut '
                                                        'into land'),
    ('Skin Thickness (tiles)', 'NodeSocketFloat', 0.5, 0.1, 0.75, 'How far the shell stands out from the inside. '
                                                                  'At most 0.75: a thicker shell, pushed out over '
                                                                  'the rough walls, folds into itself'),
    ('Outside Role', 'NodeSocketInt', contract.ROLES.index('exterior'), 0, len(contract.ROLES) - 1,
     'Surface role of the shell'),
)
# The Cave Core's own input (the Cave group feeds it): how much of each ring's reach inside a bend the Outer Skin takes
CORE_SKIN_ROOM = ('Skin Room (tiles)', 'NodeSocketFloat', 0.0, 0.0, 0.75,
                  'The Outer Skin\'s thickness (0 without one): the reach rule leaves it room on the inside of a bend')
# Inside a bend the ring and the skin share the reach rule's room: the skin gives way first, down to this share of it
SKIN_SHARE = 1.0 / 3.0
SKIN_ATTR = 'ps1_skin_share'     # each point's share of Skin Thickness (Cave Core to the skin; removed after it)
SKIN_PANEL = ('Outer Skin', 'A rock shell round the outside, for a cave seen from outside', True,
              tuple(row[0] for row in SKIN_SOCKETS))
MAX_RINGS = 400          # rings along the spine (the grid is rings × points round)
REACH_SAMPLES = 96       # spine points the reach rule measures each ring against
REACH_SHARE = 0.75       # each side of a ring reaches at most this share of the spine's reach there
MAX_CAP = 16             # cap rings at most at a closed end
MAX_ASPECT = 12.0        # a chamber is at most this many times wider than tall, or taller than wide
MAX_UNLIKE = 6.0         # ... and its width to height at most this many times its opening's, either way
MAX_REACH = 4.0          # a chamber is at most this many times the guide's length across or high
SQUEEZE_WARN = 0.1       # the modifier warns when a bend squeezes a ring's side to less than this share of it
MAX_ROUND = 128          # points round a ring
TUNNEL_MAX_ROUND = 256   # points round a tunnel ring meeting two openings vertex for vertex (their least common multiple)

# Starting points: the plain ones first (not measured: simple shapes to build from), then the ones measured from the
# original levels, named for their level (tiles):
# (label, description, the operator's own settings, the group's inputs). Every value stays a redo setting or a live
# input afterwards. An operator takes only the settings it has (Add Live Cave has no Throat setting, so its Throat goes
# to the group); a cave or tunnel started from openings keeps the openings' own shape and size.
CAVE_PRESETS = {
    'DEFAULT': ('Plain Passage', 'The usual start: an arched passage the size of its entrance the whole way, no '
                'chamber (the settings below)', {}, {}),
    'SQUARE_PASSAGE': (
        'Square Passage', 'A rock passage 2 wide and 2.5 high behind a square doorway, the same size the whole way',
        {'entrance': 'SQUARE', 'chamber': False, 'opening_width': 2.0, 'opening_height': 2.5, 'closed': True},
        {'Rock Roughness (tiles)': 0.1}),
    'ROUND_PASSAGE': (
        'Round Passage', 'A half-round tunnel 3 wide and 2.5 high, the same size the whole way',
        {'entrance': 'ROUND', 'chamber': False, 'opening_width': 3.0, 'opening_height': 2.5, 'closed': True},
        {'Rock Roughness (tiles)': 0.1}),
    'SIMPLE': (
        'Simple Cave', "Like 2.12's Spline Cave: one even arched section 2 wide and 2.5 high the whole way, smooth "
        'rock, no outer layer and open at the far end',
        {'entrance': 'ARCH', 'chamber': False, 'opening_width': 2.0, 'opening_height': 2.5, 'closed': False,
         'skin': False},
        {'Rock Roughness (tiles)': 0.0}),
    'GENTLE_CHAMBER': (
        'Gentle Chamber', 'An arched entrance 2 wide that eases out to a small chamber 3 wide and 3 high',
        {'entrance': 'ARCH', 'chamber': True, 'width': 3.0, 'height': 3.0, 'opening_width': 2.0,
         'opening_height': 2.5, 'throat': 1.0, 'closed': True},
        {'Round Vault': 0.6, 'Flat Ceiling': 0.0, 'Wall Lean': 0.0, 'Rock Roughness (tiles)': 0.1}),
    'ROUND_CHAMBER': (
        'Round Chamber', 'The fuller cave: an arched entrance 2 wide into a vaulted chamber 4 wide and 3.5 high',
        {'entrance': 'ARCH', 'chamber': True, 'width': 4.0, 'height': 3.5, 'opening_width': 2.0,
         'opening_height': 2.5, 'throat': 1.0, 'closed': True},
        {'Round Vault': 0.6, 'Flat Ceiling': 0.0, 'Wall Lean': 0.0, 'Rock Roughness (tiles)': 0.15}),
    'CLASSIC': (
        'Classic Chamber', 'The cave as 2.12 built it: an arched opening 2 wide into a chamber 6 wide and 4 high, one '
        'point count all the way round (all quads past the first ring), no outer layer',
        {'entrance': 'ARCH', 'chamber': True, 'width': 6.0, 'height': 4.0, 'length': 7.0, 'throat': 1.0,
         'opening_width': 2.0, 'opening_height': 2.5, 'closed': True, 'skin': False},
        {'Round Vault': 0.6, 'Flat Ceiling': 0.0, 'Wall Lean': 0.0, 'Rock Roughness (tiles)': 0.15,
         'Points per Mouth Edge': 2}),
    'CASTLE_CHAMBER': (
        'Block Chamber (Castle)', 'A square doorway 3 wide and 3 high into a box room 8 wide and 4 high: upright '
        'walls, a flat ceiling and a flat end wall, nothing rough, no outer layer',
        {'entrance': 'SQUARE', 'chamber': True, 'shape': 'STRAIGHT', 'width': 8.0, 'height': 4.0, 'length': 9.0,
         'throat': 1.0, 'opening_width': 3.0, 'opening_height': 3.0, 'closed': True, 'skin': False},
        {'Round Vault': 0.0, 'Flat Ceiling': 1.0, 'Wall Lean': 0.0, 'Box Plan': True, 'Rock Roughness (tiles)': 0.0}),
    'HIGH_CAVES': (
        'Low Chamber (High Caves)', 'Spyro 1 High Caves: a low, wide chamber about 11 x 11, walls of about 1.4 leaning '
        'into a low vault 2.7 high (clear 1.8 to 2.7), an opening 3 wide, no outer layer',
        {'chamber': True, 'width': 11.0, 'height': 2.7, 'length': 10.0, 'throat': 1.0, 'opening_width': 3.0,
         'opening_height': 1.8, 'closed': True, 'skin': False},
        {'Round Vault': 0.6, 'Flat Ceiling': 0.0, 'Wall Lean': 0.0, 'Rock Roughness (tiles)': 0.2}),
    'GLIMMER': (
        'Tall Hall (Glimmer)', 'Spyro 2 Glimmer: a tall cave hall about 8 x 11, upright walls 4.1 high and a flat '
        'ceiling, no outer layer',
        {'entrance': 'SQUARE', 'chamber': True, 'width': 8.0, 'height': 4.1, 'length': 10.0, 'throat': 1.0,
         'opening_width': 3.0, 'opening_height': 3.0, 'closed': True, 'skin': False},
        {'Round Vault': 0.0, 'Flat Ceiling': 1.0, 'Wall Lean': 0.0, 'Rock Roughness (tiles)': 0.1}),
    'BEAST_MAKERS': (
        'Dome Cave (Beast Makers)', 'Spyro 1 Beast Makers: a round dome cave about 3.9 in radius, walls 1.9 into a '
        "dome 3.0 high, a mouth 4.6 wide and 2.6 high, no outer layer (the shaft out of its top is Live Drop Cave's)",
        {'chamber': True, 'width': 7.8, 'height': 3.0, 'length': 7.0, 'throat': 0.5, 'opening_width': 4.6,
         'opening_height': 2.6, 'closed': True, 'skin': False},
        {'Round Vault': 0.5, 'Flat Ceiling': 0.0, 'Wall Lean': 0.0, 'Rock Roughness (tiles)': 0.1}),
    'SEASHELL': (
        'Grotto (Seashell Shore)', 'Spyro 3 Seashell Shore: a grotto about 16 across and 13 deep, walls about 5 into '
        'a tall dome 8 high, a mouth nearly as wide as the grotto, and an outer skin',
        {'chamber': True, 'width': 16.0, 'height': 8.0, 'length': 12.0, 'throat': 0.5, 'opening_width': 14.0,
         'opening_height': 5.0, 'closed': True, 'skin': True},
        {'Round Vault': 0.4, 'Flat Ceiling': 0.0, 'Wall Lean': 0.0, 'Rock Roughness (tiles)': 0.25}),
    'DINO_MINES': (
        'Mine Chamber (Dino Mines)', 'Spyro 3 Dino Mines: a mine chamber about 9 x 9, tall upright walls 4.5 high and '
        'a flat ceiling, no outer layer',
        {'entrance': 'SQUARE', 'chamber': True, 'width': 9.0, 'height': 4.5, 'length': 8.0, 'throat': 1.0,
         'opening_width': 3.0, 'opening_height': 3.5, 'closed': True, 'skin': False},
        {'Round Vault': 0.0, 'Flat Ceiling': 1.0, 'Wall Lean': 0.0, 'Rock Roughness (tiles)': 0.1}),
    'CASTLE_HALL': (
        'Box Hallway (Castle)', 'A bendable passage with a 4-tile-wide floor, 3-tile-high upright walls and a flat '
        'ceiling. The far end stays open for another connection; the guide can still curve',
        {'entrance': 'SQUARE', 'chamber': False, 'width': 4.0, 'height': 3.0, 'length': 10.0, 'throat': 1.0,
         'opening_width': 4.0, 'opening_height': 3.0, 'closed': False, 'skin': False},
        {'Round Vault': 0.0, 'Flat Ceiling': 1.0, 'Wall Lean': 0.0, 'Rock Roughness (tiles)': 0.0}),
    'PASSAGE': (
        "Passage (the opening's shape)", "The opening's own cross-section the whole way and an open exit at the far "
        'end: the live way to curve a cut-through opening (Throat at its most, 100, so a guide up to 100 tiles keeps '
        'the shape; Width and Height at their least; no roughness)',
        {'chamber': False, 'width': 0.5, 'height': 0.5, 'closed': False},
        {'Throat (tiles)': 100.0, 'Rock Roughness (tiles)': 0.0, 'Round Vault': 0.6, 'Flat Ceiling': 0.0,
         'Wall Lean': 0.0}),
    'ROCK_LINK': (
        'Rock Link', 'Two square openings with a low, faceted chamber between them. The standalone passage '
        'has two-tile openings and a level floor. Use a straight guide to line it up with a building.',
        {'entrance': 'SQUARE', 'shape': 'STRAIGHT', 'chamber': True, 'width': 4., 'height': 3.,
         'length': 9., 'throat': 1., 'opening_width': 2., 'opening_height': 2., 'closed': False, 'skin': False},
        {'Round Vault': .35, 'Flat Ceiling': .35, 'Wall Lean': .12, 'Rock Roughness (tiles)': .05,
         'Ring Spacing (tiles)': 1.5, 'Floor Level with Opening': True}),
    'FORK_CAVE': (
        'Fork Cave', 'A through passage with a left exit. Tab edits the branch tip. Along the Active Curve '
        'keeps existing splines, so use Add Cave Branch there.',
        {'entrance': 'SQUARE', 'shape': 'BRANCH', 'chamber': True, 'width': 5., 'height': 3.,
         'length': 14., 'throat': 1., 'opening_width': 3., 'opening_height': 3., 'closed': False, 'skin': False},
        {'Round Vault': .35, 'Flat Ceiling': .35, 'Wall Lean': .1, 'Rock Roughness (tiles)': 0.,
         'Ring Spacing (tiles)': 1., 'Floor Level with Opening': True, 'Branch Closed End': False}),
    'CRAG_HOLLOW': (
        'Crag Hollow', 'A level sill under uneven rock shoulders. From a wall, turn on Rock Shoulders for '
        'a clipped opening. The cliff supplies its own outside.',
        {'entrance': 'CRAG', 'shape': 'STRAIGHT', 'chamber': True, 'width': 6., 'height': 4.,
         'length': 9., 'throat': 1., 'opening_width': 4., 'opening_height': 3., 'closed': True, 'skin': False},
        {'Round Vault': .55, 'Flat Ceiling': .18, 'Wall Lean': .12, 'Rock Roughness (tiles)': .15,
         'Ring Spacing (tiles)': 1.25, 'Floor Level with Opening': True}),
}
for _key, _preset in CAVE_PRESETS.items():
    if _key != 'DEFAULT':
        _preset[3].setdefault('Box Plan', False)      # every template says which, so one never keeps another's
TUNNEL_PRESETS = {
    'DEFAULT': ('Default', "The usual starting values: the openings' own shape, a round-topped vault (the settings "
                'below)', {}, {}),
    'CANYON_SPEEDWAY': (
        'Trapezoid Tunnel (Canyon Speedway)', 'Spyro 2 Canyon Speedway: a trapezoid about 3.5 wide at the floor and '
        '3 high, the walls leaning in to a flat roof, a thin skin where it shows outside',
        {'width': 3.5, 'height': 3.0, 'opening_height': 3.0, 'floor_width': 3.5, 'skin': True, 'skin_thickness': 0.25},
        {'Round Vault': 0.0, 'Flat Ceiling': 1.0, 'Wall Lean': 0.3, 'Throat (tiles)': 1.0,
         'Rock Roughness (tiles)': 0.05}),
    'DESERT_RUINS': (
        'Box Corridor (Desert Ruins)', 'Spyro 3 Desert Ruins: a box corridor about 4 wide and 3 high, upright walls, a '
        'flat ceiling, no outer layer',
        {'width': 4.0, 'height': 3.0, 'opening_height': 3.0, 'floor_width': 4.0, 'skin': False},
        {'Round Vault': 0.0, 'Flat Ceiling': 1.0, 'Wall Lean': 0.0, 'Throat (tiles)': 1.0,
         'Rock Roughness (tiles)': 0.0}),
    'MUSHROOM_SPEEDWAY': (
        'Arch Tunnel (Mushroom Speedway)', 'Spyro 3 Mushroom Speedway: a round arch about 4 wide and 4.6 high inside a '
        'skinned mound',
        {'width': 4.0, 'height': 4.6, 'opening_height': 4.6, 'floor_width': 4.0, 'skin': True, 'skin_thickness': 0.75},
        {'Round Vault': 1.0, 'Flat Ceiling': 0.0, 'Wall Lean': 0.0, 'Throat (tiles)': 1.0,
         'Rock Roughness (tiles)': 0.1}),
}


# Presets whose starting S-bend is the level's own; the rest start with a gentle one
MEASURED_BENDS = {'HIGH_CAVES', 'GLIMMER', 'BEAST_MAKERS', 'SEASHELL', 'DINO_MINES', 'PASSAGE'}


def _preset_items(presets):
    return [(k, v[0], v[1]) for k, v in presets.items()]


def _preset_update(presets):
    """An update for an operator's Preset: the preset's own settings go into the redo panel (the ones it does not set
    go back to their defaults), where they can still be changed."""
    keys = sorted({k for p in presets.values() for k in p[2]})

    def update(self, context):
        props = getattr(self, 'properties', self)
        own = presets[props.preset][2]
        for k in keys:
            if k not in props.bl_rna.properties:
                continue
            if k in own:
                setattr(props, k, own[k])
            else:
                props.property_unset(k)
    return update


def preset_values(op, presets):
    """The operator's preset: its settings fill the ones the caller did not set (a script, or a button that sets only
    the Preset); returns its group inputs and the section's shape (inputs, round vault, flat ceiling, wall lean)."""
    props = op.properties
    _label, _desc, own, inputs = presets[op.preset]
    for k, v in own.items():
        if k in props.bl_rna.properties and not props.is_property_set(k):
            setattr(props, k, v)
    inputs = dict(inputs)
    return inputs, inputs.get('Round Vault', 0.6), inputs.get('Flat Ceiling', 0.0), inputs.get('Wall Lean', 0.0)


def make_group(tunnel=False):
    """The current Cave (or Tunnel) group, reused when the file already has it."""
    marker, version = (TUNNEL_MARKER, TUNNEL_VERSION) if tunnel else (MARKER, VERSION)
    for group in bpy.data.node_groups:
        if group.get(marker) == version and node_cache.reusable_output(group, None if tunnel else CORE_MARKER):
            return group
    if tunnel:
        return node_cache.built(TUNNEL_GROUP, lambda group: _build(group, tunnel=True), 'tunnel_%d' % TUNNEL_VERSION)
    # The Cave group holds the core group: it is cached with it, and the core it brings back is folded into the
    # file's own (node_cache, `inner`), so a file keeps one core.
    core_group = make_core()

    def build(group):
        _build_branched(group, core_group)
        node_cache.neutral_tint_output(group)

    return node_cache.built(GROUP, build, 'cave_%d' % VERSION, accept=lambda group: group.get(MARKER) == VERSION,
                            inner=core_group)


def make_core():
    """The cave itself (one mouth, one spine), used inside the Cave group."""
    for group in bpy.data.node_groups:
        if group.get(CORE_MARKER) == CORE_VERSION and node_cache.reusable_output(group):
            return group
    return node_cache.built(CORE_GROUP, lambda group: _build(group, core_only=True), 'cave_core_%d' % CORE_VERSION)


def _build(ng, tunnel=False, core_only=False):
    """The cave (one mouth, a chamber, a closed end or an open exit) or, with `tunnel`, the tunnel: two mouths, the
    first opening's shape blending into the second's, both ends on the openings' own vertices. `core_only`: the cave
    as the Cave Core group (not a modifier; the Cave group runs it for the cave and for each branch)."""
    if tunnel:
        ng[TUNNEL_MARKER] = TUNNEL_VERSION
    else:
        ng[CORE_MARKER] = CORE_VERSION
    ng.is_modifier = not core_only
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    if tunnel:
        core()._iface_table(ng, TUNNEL_SOCKETS + SKIN_SOCKETS, TUNNEL_PANELS + (SKIN_PANEL,), toggles=('Outer Skin',))
    else:
        core()._iface_table(ng, SOCKETS + (CORE_SKIN_ROOM,), PANELS + (('Skin', CORE_SKIN_ROOM[5], True,
                                                                           (CORE_SKIN_ROOM[0],)),))

    b = _NB(ng)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode
    # socket in the middle of Resample Curve and Merge by Distance). Three cases need a word: a Mix node keeps one 'A',
    # 'B', 'Factor' and 'Result' available for its data type, so those names are unambiguous; Vector Math names its
    # two vectors alike, so the second is 'Vector_001' (its identifier); and Set Shade Smooth's geometry socket is
    # called 'Mesh' in 5.2, so it is addressed by its identifier, 'Geometry'.
    gi = b.node('NodeGroupInput', (-4200, 0)).outputs
    go = b.node('NodeGroupOutput', (3400, 0))
    made = {}

    def _key(v):
        if isinstance(v, bpy.types.NodeSocket):
            return ('socket', v.node.name, v.identifier)
        if isinstance(v, (tuple, list)):
            return ('tuple',) + tuple(v)
        return ('value', v)

    def m(op, a, c=None):
        """Math, one node per operation and inputs: the same sub-expression is shared (a field is evaluated wherever
        it is used, so sharing the node changes nothing), which keeps the group's build time down."""
        key = (op, _key(a), _key(c))
        if key not in made:
            made[key] = b.math(op, a, c, loc())
        return made[key]
    tile = gi['Tile Size']
    UPV = (0.0, 0.0, 1.0)
    col_x = [-3600]           # a rough left-to-right layout: each helper takes the next column

    def loc(dy=0):
        col_x[0] += 60
        return (col_x[0], dy)

    def shared(kind, args, make):
        key = (kind,) + tuple(_key(a) for a in args)
        if key not in made:
            made[key] = make()
        return made[key]

    def vector_node(op, a, c, second='Vector_001'):
        def make():
            n = b.node('ShaderNodeVectorMath', loc(-600), operation=op)
            b.feed(n.inputs['Vector'], a)
            if c is not None:
                b.feed(n.inputs[second], c)
            return n
        return shared('vec', (op, a, c), make)

    def vec(op, a, c=None):
        return vector_node(op, a, c).outputs['Vector']

    def vscalar(op, a, c=None):
        return vector_node(op, a, c).outputs['Value']

    def scale(v, s):
        return vector_node('SCALE', v, s, 'Scale').outputs['Vector']

    def pick(cond, yes, no, kind='FLOAT'):
        def make():
            n = b.node('GeometryNodeSwitch', loc(300), input_type=kind)
            b.feed(n.inputs['Switch'], cond)
            b.feed(n.inputs['True'], yes)
            b.feed(n.inputs['False'], no)
            return n.outputs['Output']
        return shared('pick', (cond, yes, no, kind), make)

    def clamp(x, lo, hi):
        return m('MINIMUM', m('MAXIMUM', x, lo), hi)

    def ss(x):
        """smoothstep of x clamped to 0..1."""
        f = clamp(x, 0.0, 1.0)
        return m('MULTIPLY', m('MULTIPLY', f, f), m('SUBTRACT', 3.0, m('MULTIPLY', f, 2.0)))

    def lerp(a, c, f):
        return m('ADD', a, m('MULTIPLY', m('SUBTRACT', c, a), f))

    def sample_index(geo, value, index, kind='FLOAT'):
        def make():
            n = b.node('GeometryNodeSampleIndex', loc(600), data_type=kind, domain='POINT', clamp=True)
            b.feed(n.inputs['Geometry'], geo)
            b.feed(n.inputs['Value'], value)
            b.feed(n.inputs['Index'], index)
            return n.outputs['Value']
        return shared('sample', (geo, value, index, kind), make)

    def sample_curve(curve, mode, where, value=None):
        n = b.node('GeometryNodeSampleCurve', loc(900), mode=mode, data_type='FLOAT')
        b.feed(n.inputs['Curves'], curve)
        b.feed(n.inputs['Factor' if mode == 'FACTOR' else 'Length'], where)
        if value is not None:
            b.feed(n.inputs['Value'], value)
        return n

    def statistic(geo, attr):
        n = b.node('GeometryNodeAttributeStatistic', loc(1200), data_type='FLOAT', domain='POINT')
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Attribute'], attr)
        return n.outputs['Min'], n.outputs['Max']

    def curve_length(curve):
        n = b.node('GeometryNodeCurveLength', loc(1200))
        b.feed(n.inputs['Curve'], curve)
        return n.outputs['Length']

    # 1 · the two splines of the guide: the mouth (closed, on the opening's vertices) and the spine
    cyclic = b.node('GeometryNodeInputSplineCyclic', loc(1500)).outputs['Cyclic']
    sep = b.node('GeometryNodeSeparateGeometry', loc(1500), domain='CURVE')
    b.feed(sep.inputs['Geometry'], gi['Geometry'])
    b.feed(sep.inputs['Selection'], cyclic)
    mouth, spine = sep.outputs['Selection'], sep.outputs['Inverted']
    if tunnel:
        # the first closed spline is the opening the guide starts at (A), the second the one it ends at (B)
        spline_index = b.node('GeometryNodeInputIndex', loc(1500)).outputs['Index']
        sep_b = b.node('GeometryNodeSeparateGeometry', loc(1500), domain='CURVE')
        b.feed(sep_b.inputs['Geometry'], mouth)
        b.feed(sep_b.inputs['Selection'], m('LESS_THAN', spline_index, 0.5))
        mouth, mouth_b = sep_b.outputs['Selection'], sep_b.outputs['Inverted']

    # 2 · the spine: its length and the frame at its start (where the opening is)
    L = m('MAXIMUM', curve_length(spine), m('MULTIPLY', tile, 0.01))
    s0 = sample_curve(spine, 'FACTOR', 0.0)
    p0 = s0.outputs['Position']
    p0z = b.sep(p0)['Z']
    t0 = b.sep(s0.outputs['Tangent'])
    tan0 = vec('NORMALIZE', b.xyz(t0['X'], t0['Y'], 0.0))
    right0 = vec('NORMALIZE', vec('CROSS_PRODUCT', tan0, UPV))
    if tunnel:
        s1 = sample_curve(spine, 'FACTOR', 1.0)
        p1 = s1.outputs['Position']
        p1z = b.sep(p1)['Z']
        t1 = b.sep(s1.outputs['Tangent'])
        tan1 = vec('NORMALIZE', b.xyz(t1['X'], t1['Y'], 0.0))
        right1 = vec('NORMALIZE', vec('CROSS_PRODUCT', tan1, UPV))

    # 3 · the mouth in the frame of the opening: x along right0, y above the spine start; its size; the arc
    #     length round it at every vertex (so the chamber profile is matched to it point for point)
    position = b.node('GeometryNodeInputPosition', loc(1800)).outputs['Position']
    index = b.node('GeometryNodeInputIndex', loc(1800)).outputs['Index']
    size = b.node('GeometryNodeAttributeDomainSize', loc(1800), component='CURVE')
    b.feed(size.inputs['Geometry'], mouth)
    N = m('MAXIMUM', size.outputs['Point Count'], 3.0)
    x_local = vscalar('DOT_PRODUCT', vec('SUBTRACT', position, p0), right0)
    y_local = m('SUBTRACT', b.sep(position)['Z'], p0z)
    xmin, xmax = statistic(mouth, x_local)
    ymin, ymax = statistic(mouth, y_local)
    w0 = m('MAXIMUM', m('SUBTRACT', xmax, xmin), m('MULTIPLY', tile, 0.001))
    h0 = m('MAXIMUM', m('SUBTRACT', ymax, ymin), m('MULTIPLY', tile, 0.001))
    ybase = ymin
    next_index = m('MODULO', m('ADD', index, 1.0), N)
    next_pos = sample_index(mouth, position, next_index, 'FLOAT_VECTOR')
    seg = vscalar('LENGTH', vec('SUBTRACT', next_pos, position))
    acc = b.node('GeometryNodeAccumulateField', loc(2100), data_type='FLOAT', domain='POINT')
    b.feed(acc.inputs['Value'], seg)
    perimeter = m('MAXIMUM', sample_index(mouth, acc.outputs['Total'], 0), m('MULTIPLY', tile, 1e-4))
    if tunnel:
        size_b = b.node('GeometryNodeAttributeDomainSize', loc(1800), component='CURVE')
        b.feed(size_b.inputs['Geometry'], mouth_b)
        Nb = m('MAXIMUM', size_b.outputs['Point Count'], 3.0)
        xb_local = vscalar('DOT_PRODUCT', vec('SUBTRACT', position, p1), right1)
        yb_local = m('SUBTRACT', b.sep(position)['Z'], p1z)
        xbmin, xbmax = statistic(mouth_b, xb_local)
        ybmin, ybmax = statistic(mouth_b, yb_local)
        w0b = m('MAXIMUM', m('SUBTRACT', xbmax, xbmin), m('MULTIPLY', tile, 0.001))
        h0b = m('MAXIMUM', m('SUBTRACT', ybmax, ybmin), m('MULTIPLY', tile, 0.001))
        next_b = sample_index(mouth_b, position, m('MODULO', m('ADD', index, 1.0), Nb), 'FLOAT_VECTOR')
        acc_b = b.node('GeometryNodeAccumulateField', loc(2100), data_type='FLOAT', domain='POINT')
        b.feed(acc_b.inputs['Value'], vscalar('LENGTH', vec('SUBTRACT', next_b, position)))
        perimeter_b = m('MAXIMUM', sample_index(mouth_b, acc_b.outputs['Total'], 0), m('MULTIPLY', tile, 1e-4))

    # 4 · sizes: the chamber, the ring spacing and count, the points round a ring
    step = m('MULTIPLY', m('MAXIMUM', gi['Ring Spacing (tiles)'], 0.25), tile)
    K = clamp(m('ROUND', m('DIVIDE', L, step)), 2.0, float(MAX_RINGS))
    if tunnel:
        w_open, h_open = m('MAXIMUM', w0, w0b), m('MAXIMUM', h0, h0b)
        swell_on = m('GREATER_THAN', m('MAXIMUM', gi['Width (tiles)'], gi['Height (tiles)']), 1e-6)
    else:
        w_open, h_open = w0, h0
    w_set = m('MULTIPLY', m('MINIMUM', gi['Width (tiles)'], MAX_SIZE), tile)
    h_set = m('MULTIPLY', m('MINIMUM', gi['Height (tiles)'], MAX_SIZE), tile)
    # a chamber more than MAX_REACH times the guide's length across swells from the opening in a ring or two, in
    # faces many tiles long that fold over each other: it is held to that (never smaller than the opening), with a word
    most = m('MULTIPLY', L, MAX_REACH)
    short = m('GREATER_THAN', m('MAXIMUM', m('SUBTRACT', w_set, m('MAXIMUM', most, w_open)),
                                m('SUBTRACT', h_set, m('MAXIMUM', most, h_open))), m('MULTIPLY', tile, 1e-3))
    w_ask = m('MAXIMUM', m('MINIMUM', w_set, most), w_open)
    h_ask = m('MAXIMUM', m('MINIMUM', h_set, most), h_open)
    # a chamber far wider than it is tall (or taller than wide) brings its vault down onto its floor in slivers that
    # touch (T-junctions), and one shaped far unlike its opening crowds the points round the rings near the opening
    # (they are spread along the chamber's own profile): its width to height is held within MAX_ASPECT to 1 both ways,
    # and within MAX_UNLIKE times the opening's (never smaller than the opening), and the modifier says so
    a_open = m('DIVIDE', w_open, h_open)
    hi = m('MINIMUM', MAX_ASPECT, m('MULTIPLY', a_open, MAX_UNLIKE))
    lo = m('MINIMUM', m('MAXIMUM', 1.0 / MAX_ASPECT, m('DIVIDE', a_open, MAX_UNLIKE)), hi)
    Wd = m('MAXIMUM', m('MINIMUM', w_ask, m('MULTIPLY', h_ask, hi)), w_open)
    Hd = m('MAXIMUM', m('MINIMUM', h_ask, m('DIVIDE', w_ask, lo)), h_open)
    held = m('GREATER_THAN', m('ADD', m('SUBTRACT', w_ask, Wd), m('SUBTRACT', h_ask, Hd)), m('MULTIPLY', tile, 1e-3))
    if tunnel:
        held = m('MULTIPLY', held, swell_on)
        short = m('MULTIPLY', short, swell_on)
    throat = m('MULTIPLY', gi['Throat (tiles)'], tile)
    # (at least a Ring Spacing: at two, a guide shorter than the Throat and two rings never reached its closing, and the
    # full-size chamber ended in a flat cap that crowded against the vault)
    length = m('MAXIMUM', m('SUBTRACT', L, throat), step)

    # the cave profile at full size: a flat floor, steep sides curving into a vaulted roof (a superellipse),
    # counter-clockwise from the middle of the floor, as edit_cave.cave_profile draws it (28 points)
    line = b.node('GeometryNodeCurvePrimitiveLine', loc(2400))
    b.feed(line.inputs['Start'], (0.0, 0.0, 0.0))
    b.feed(line.inputs['End'], (1.0, 0.0, 0.0))
    res = b.node('GeometryNodeResampleCurve', loc(2400))
    res.inputs['Mode'].default_value = 'Count'      # a menu socket
    b.feed(res.inputs['Curve'], line.outputs['Curve'])
    b.feed(res.inputs['Count'], 28)
    pidx = b.node('GeometryNodeInputIndex', loc(2400)).outputs['Index']
    # Flat Ceiling raises the exponent (1: upright walls and a flat roof, the corners a short curve); Wall Lean tips the
    # walls in, the roof that share narrower than the floor (a trapezoid). edit_cave.cave_profile draws the same
    p_exp = m('MULTIPLY', m('ADD', 2.0, m('MULTIPLY', m('SUBTRACT', 1.0, gi['Round Vault']), 3.0)),
              m('ADD', 1.0, m('MULTIPLY', clamp(gi['Flat Ceiling'], 0.0, 1.0), FLAT_GAIN)))
    inv_p = m('DIVIDE', 2.0, p_exp)
    ang = m('MULTIPLY', m('SUBTRACT', pidx, 2.0), math.pi / 24.0)
    ca, sa = m('COSINE', ang), m('SINE', ang)
    arch_rise = m('POWER', m('ABSOLUTE', sa), inv_p)
    arch_x = m('MULTIPLY', m('MULTIPLY', Wd, 0.5), m('MULTIPLY', m('SIGN', ca), m('POWER', m('ABSOLUTE', ca), inv_p)))
    arch_x = m('MULTIPLY', arch_x, m('SUBTRACT', 1.0, m('MULTIPLY', clamp(gi['Wall Lean'], 0.0, 0.5), arch_rise)))
    arch_y = m('MULTIPLY', Hd, arch_rise)
    on_arch = m('MULTIPLY', m('GREATER_THAN', pidx, 1.5), m('LESS_THAN', pidx, 25.5))
    # floor points: 0 (0, 0) · 1 (W/4, 0) · 26 (-W/2, 0) · 27 (-W/4, 0)
    floor_x = pick(m('LESS_THAN', pidx, 0.5), 0.0,
                   pick(m('LESS_THAN', pidx, 1.5), m('MULTIPLY', Wd, 0.25),
                        pick(m('LESS_THAN', pidx, 26.5), m('MULTIPLY', Wd, -0.5), m('MULTIPLY', Wd, -0.25))))
    px = pick(m('GREATER_THAN', on_arch, 0.5), arch_x, floor_x)
    py = pick(m('GREATER_THAN', on_arch, 0.5), arch_y, 0.0)
    prof_set = b.node('GeometryNodeSetPosition', loc(2400))
    b.feed(prof_set.inputs['Geometry'], res.outputs['Curve'])
    b.feed(prof_set.inputs['Position'], b.xyz(px, py, 0.0))
    prof_cyc = b.node('GeometryNodeSetSplineCyclic', loc(2400))
    b.feed(prof_cyc.inputs['Geometry'], prof_set.outputs['Geometry'])
    b.feed(prof_cyc.inputs['Cyclic'], True)
    profile = prof_cyc.outputs['Geometry']
    per_full = curve_length(profile)

    def ring_sizes(row):
        """The sizes of ring `row` along the spine (row 0 the mouth, K the last ring; a cave's pole is K + 1): where it
        is (d), how far the opening's shape has given way to the chamber's (blend; mid in a tunnel), its width and
        height with Alt+S's radius in them, its floor offset, and about how far round it is (per)."""
        r_eff = m('MINIMUM', row, K)
        d = m('MULTIPLY', r_eff, m('DIVIDE', L, K))
        u = clamp(m('DIVIDE', m('SUBTRACT', d, throat), length), 0.0, 1.0)
        blend = ss(m('DIVIDE', m('SUBTRACT', d, step), m('MAXIMUM', throat, step)))
        if not tunnel:
            # a Throat as long as the guide (or longer) keeps the opening's own shape the whole way: a passage (it
            # comes back over one Ring Spacing as the guide grows past the Throat)
            blend = m('MULTIPLY', blend, m('SUBTRACT', 1.0, ss(m('ADD', m('DIVIDE', m('SUBTRACT', throat, L), step), 1.0))))
        grow = ss(m('DIVIDE', u, 0.45))
        if not tunnel:
            # Box Plan: full size one ring past the throat. Chamber off: no chamber at all, and the opening's own
            # shape is what a guide point's radius and Tilt size, from the ring after the opening on
            past = m('SUBTRACT', d, throat)
            grow = pick(gi['Box Plan'], clamp(m('DIVIDE', past, step), 0.0, 1.0), grow)
            grow = m('MULTIPLY', grow, gi['Chamber'])
            sized = pick(gi['Chamber'], blend, ss(m('DIVIDE', d, step)))
            blend = m('MULTIPLY', blend, gi['Chamber'])
        rad = sample_curve(spine, 'LENGTH', d,
                           b.node('GeometryNodeInputRadius', loc(3000)).outputs['Radius']).outputs['Value']
        # a guide point's radius (Alt+S) sizes the section; its Tilt widens or narrows it on top (the width is
        # exp(tilt) times the height's scale, as the Cave from a Curve keeps it; Ctrl+T or the point's width arrow)
        tilt = sample_curve(spine, 'LENGTH', d,
                            b.node('GeometryNodeInputCurveTilt', loc(3000)).outputs['Tilt']).outputs['Value']
        rad = m('MAXIMUM', rad, 0.05)
        rad_w = m('MAXIMUM', m('MULTIPLY', rad, m('EXPONENT', clamp(tilt, -3.0, 3.0))), 0.05)
        out = dict(d=d, u=u, blend=blend)
        if tunnel:
            # the first opening's shape blends into the second's along the whole length; with Width or Height the
            # middle swells into the cave profile, the throats keeping each opening's shape; Alt+S sizes it per point
            thr = m('MAXIMUM', throat, step)
            to_b = ss(m('DIVIDE', d, L))
            ends = m('MULTIPLY', ss(m('DIVIDE', m('SUBTRACT', d, step), thr)),
                     ss(m('DIVIDE', m('SUBTRACT', m('SUBTRACT', L, d), step), thr)))
            # like the cave's blend: the ring next to each opening keeps that opening's shape, the swell grows over the
            # throat after it
            mid = m('MULTIPLY', ends, swell_on)
            size_w, size_h = lerp(1.0, rad_w, ends), lerp(1.0, rad, ends)
            w = m('MULTIPLY', lerp(lerp(w0, w0b, to_b), Wd, mid), size_w)
            h = m('MULTIPLY', lerp(lerp(h0, h0b, to_b), Hd, mid), size_h)
            per = m('MULTIPLY', lerp(lerp(perimeter, perimeter_b, to_b), per_full, mid),
                    m('MULTIPLY', m('ADD', size_w, size_h), 0.5))
            out.update(to_b=to_b, mid=mid, size_w=size_w, size_h=size_h, w=w, h=h, yoff=0.0, per=per)
        else:
            w = m('MULTIPLY', lerp(w0, Wd, grow), lerp(1.0, rad_w, sized))
            h = m('MULTIPLY', lerp(h0, Hd, grow), lerp(1.0, rad, sized))
            plain = m('SUBTRACT', 1.0, gi['Chamber'])
            sw, sh = lerp(1.0, rad_w, m('MULTIPLY', sized, plain)), lerp(1.0, rad, m('MULTIPLY', sized, plain))
            rounded = m('MULTIPLY', gi['Chamber'], m('SUBTRACT', 1.0, gi['Box Plan']))     # a swelling chamber
            closing = m('MAXIMUM', 0.3, m('SQRT', m('MAXIMUM', 0.0, m('SUBTRACT', 1.0, m('POWER', m('DIVIDE', m('SUBTRACT', u, 0.6), 0.4), 2.0)))))
            closing = pick(m('GREATER_THAN', m('MULTIPLY', u, rounded), 0.6), closing, 1.0)
            w_closed = m('MULTIPLY', w, m('ADD', 0.35, m('MULTIPLY', 0.65, closing)))
            h_closed = m('MULTIPLY', h, m('ADD', 0.45, m('MULTIPLY', 0.55, closing)))
            back = ss(m('DIVIDE', m('SUBTRACT', u, 0.6), 0.4))
            # a box room narrows to its exit over its last ring; a plain passage has nothing to narrow back from
            back = pick(gi['Box Plan'], clamp(m('ADD', m('DIVIDE', m('SUBTRACT', d, L), step), 1.0), 0.0, 1.0), back)
            back = m('MULTIPLY', back, gi['Chamber'])
            w_open = lerp(w, w0, back)
            h_open = lerp(h, h0, back)
            w = pick(gi['Closed End'], w_closed, w_open)
            h = pick(gi['Closed End'], h_closed, h_open)
            yoff = pick(gi['Floor Level with Opening'], ybase, m('ADD', ybase, m('MULTIPLY', m('SUBTRACT', h0, h), 0.5)))
            # the chamber profile scaled to w x h is about per_full times the mean of the two scales
            scaled = m('MULTIPLY', per_full, m('MULTIPLY', m('ADD', m('DIVIDE', w, Wd), m('DIVIDE', h, Hd)), 0.5))
            per = lerp(m('MULTIPLY', perimeter, m('MULTIPLY', m('ADD', sw, sh), 0.5)), scaled, blend)
            out.update(w=w, h=h, yoff=yoff, per=per, sw=sw, sh=sh)
        return out

    # 4b · the rings, one table for all of them (point r is row r): how far round each ring is. The points round a
    #      ring are chosen for the widest (Alt+S included), about one per Ring Spacing; a ring narrower than that
    #      halves them (ring-step: one triangle wedge per removed point, between two quads), where its faces would
    #      come out narrower than 0.6 of the Ring Spacing, by one halving a ring at most, so swelling a point with
    #      Alt+S adds faces there instead of stretching them. An explicit Points per Mouth Edge (or Ring Detail)
    #      keeps one count all the way, as before
    def store(geo, name, value, kind='FLOAT'):
        n = b.node('GeometryNodeStoreNamedAttribute', loc(2400), data_type=kind, domain='POINT')
        n.inputs['Name'].default_value = name
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Value'], value)
        return n.outputs['Geometry']

    def named(name, kind='FLOAT'):
        key = ('named', name, kind)
        if key not in made:
            n = b.node('GeometryNodeInputNamedAttribute', loc(2400), data_type=kind)
            n.inputs['Name'].default_value = name
            made[key] = n.outputs['Attribute']
        return made[key]

    # every ring's sizes, worked out once here and read by row in the grid (a closed end has room for MAX_CAP cap
    # rows after the last ring; the rows it does not use are left out of the grid)
    trows = m('ADD', K, 1.0 if tunnel else 1.0 + MAX_CAP)
    table = b.node('GeometryNodePoints', loc(2400))
    b.feed(table.inputs['Count'], trows)
    tr = b.node('GeometryNodeInputIndex', loc(2400)).outputs['Index']
    tsize = ring_sizes(tr)
    tab = table.outputs['Points']
    for name in ('d', 'w', 'h', 'per') + (('to_b', 'mid', 'size_w', 'size_h') if tunnel else ('blend', 'yoff', 'sw', 'sh')):
        tab = store(tab, 'ring_' + name, tsize[name])
    if tunnel:
        rows = m('ADD', K, 1.0)
        is_ring = m('MULTIPLY', m('GREATER_THAN', tr, 0.5), m('LESS_THAN', tr, m('SUBTRACT', K, 0.5)))
        is_main = is_ring
    else:
        # a closed end: cap rings in the last ring's plane, stepping in from it to a small fan round the pole, about a
        # Ring Spacing apart (rows K + 1 .. K + C; row K + C is the pole), so a swollen end gets more of them instead
        # of one fan of long triangles
        half_w = m('MULTIPLY', sample_index(tab, named('ring_w'), K), 0.5)
        low = m('MULTIPLY', sample_index(tab, named('ring_h'), K), 0.45)    # the pole to a floor corner
        reach = m('SQRT', m('ADD', m('MULTIPLY', half_w, half_w), m('MULTIPLY', low, low)))
        C = clamp(m('ROUND', m('DIVIDE', reach, step)), 1.0, float(MAX_CAP))
        rows = m('ADD', m('ADD', K, 1.0), C)

        def cap_scale(row):
            return clamp(m('SUBTRACT', 1.0, m('DIVIDE', m('SUBTRACT', row, K), C)), 0.0, 1.0)
        # the rings along the spine (they choose the count) and, for halving, the cap rings too (not the pole)
        is_main = m('MULTIPLY', m('GREATER_THAN', tr, 0.5), m('LESS_THAN', tr, m('ADD', K, 0.5)))
        is_ring = m('MULTIPLY', m('GREATER_THAN', tr, 0.5), m('LESS_THAN', tr, m('SUBTRACT', m('ADD', K, C), 0.5)))
        tab = store(tab, 'ring_per', m('MULTIPLY', named('ring_per'), cap_scale(tr)))
    per_r = named('ring_per')
    per_stat = b.node('GeometryNodeAttributeStatistic', loc(2400), data_type='FLOAT', domain='POINT')
    b.feed(per_stat.inputs['Geometry'], tab)
    b.feed(per_stat.inputs['Attribute'], per_r)
    b.feed(per_stat.inputs['Selection'], m('GREATER_THAN', is_main, 0.5))
    floor_per = m('MULTIPLY', tile, 0.01)
    per_max = m('MAXIMUM', m('MAXIMUM', per_stat.outputs['Max'], per_full), floor_per)
    per_min = m('MINIMUM', m('MAXIMUM', per_stat.outputs['Min'], floor_per), per_max)

    def log2(x):
        return m('LOGARITHM', m('MAXIMUM', x, 1e-6), 2.0)

    def twos(n):
        """How many times n halves evenly (up to 3)."""
        ok, count = 1.0, 0.0
        for j in range(1, 4):
            ok = m('MULTIPLY', ok, m('LESS_THAN', m('MODULO', n, float(2 ** j)), 0.5))
            count = m('ADD', count, ok)
        return count

    target = clamp(m('ROUND', m('DIVIDE', per_max, m('MULTIPLY', step, 1.1))), 8.0, float(MAX_ROUND))
    # the halvings the narrowest ring will want at that density; the count is rounded up so it can halve that often
    want = clamp(m('CEIL', log2(m('MULTIPLY', m('DIVIDE', per_max, per_min), 0.6 / 1.1))), 0.0, 3.0)

    def rounded(count, unit):
        """count rounded up to a multiple that leaves unit x count halving `want` times."""
        f = m('POWER', 2.0, m('MAXIMUM', m('SUBTRACT', want, twos(unit)), 0.0))
        return m('MULTIPLY', m('CEIL', m('DIVIDE', count, f)), f)

    if tunnel:
        # the fewest points round a ring that meet both openings vertex for vertex: the least common multiple of
        # their vertex counts, found as N times the smallest c (1..Nb) with N * c a multiple of Nb
        line_c = b.node('GeometryNodeMeshLine', loc(2400))
        b.feed(line_c.inputs['Count'], Nb)
        c_index = m('ADD', b.node('GeometryNodeInputIndex', loc(2400)).outputs['Index'], 1.0)
        c_ok = m('LESS_THAN', m('MODULO', m('MULTIPLY', N, c_index), Nb), 0.5)
        c_stat = b.node('GeometryNodeAttributeStatistic', loc(2400), data_type='FLOAT', domain='POINT')
        b.feed(c_stat.inputs['Geometry'], line_c.outputs['Mesh'])
        b.feed(c_stat.inputs['Selection'], c_ok)
        b.feed(c_stat.inputs['Attribute'], c_index)
        lcm = m('MULTIPLY', N, m('MAXIMUM', c_stat.outputs['Min'], 1.0))
        j_most = m('MAXIMUM', m('FLOOR', m('DIVIDE', float(MAX_ROUND), lcm)), 1.0)
        j_auto = clamp(m('CEIL', m('DIVIDE', target, lcm)), 1.0, j_most)
        j_auto = m('MAXIMUM', m('MINIMUM', rounded(j_auto, lcm), j_most), 1.0)
        explicit = m('GREATER_THAN', gi['Ring Detail'], 0.5)
        j = pick(explicit, clamp(gi['Ring Detail'], 1.0, 16.0), j_auto)
        M = m('MULTIPLY', lcm, j)
        k = m('DIVIDE', M, N)
        kb = m('DIVIDE', M, Nb)
    else:
        k_auto = clamp(m('CEIL', m('DIVIDE', target, N)), 1.0, 16.0)
        k_most = m('MAXIMUM', m('FLOOR', m('DIVIDE', float(MAX_ROUND), N)), 1.0)
        k_auto = m('MAXIMUM', m('MINIMUM', rounded(m('MINIMUM', k_auto, k_most), N), k_most), 1.0)
        explicit = m('GREATER_THAN', gi['Points per Mouth Edge'], 0.5)
        k = pick(explicit, clamp(gi['Points per Mouth Edge'], 1.0, 16.0), k_auto)
        M = m('MULTIPLY', N, k)

    # 4c · the reach rule (as the Stair Flight, Cliff Walk and Lava Cave use it): the rings stand plumb across the
    #      spine, so inside a bend in plan they lean together and would cross. A ring stays clear exactly as far as
    #      the spine's reach on each side, the radius of the largest circle tangent to the spine at the ring holding
    #      no other point of it: |q|² / 2h for a spine point at q from the ring (h its distance to that side),
    #      measured against REACH_SAMPLES points along the spine (those within a ring of it are left to the crossing
    #      with the neighbouring rings' lines). Each side reaches at most REACH_SHARE of that, easing by at most half
    #      a tile per tile along the spine; a side that already fits is untouched (factor exactly 1)
    def flat(v):
        return b.xyz(b.sep(v)['X'], b.sep(v)['Y'], 0.0)

    def cross_z(u, v):
        su, sv = b.sep(u), b.sep(v)
        return m('SUBTRACT', m('MULTIPLY', su['X'], sv['Y']), m('MULTIPLY', su['Y'], sv['X']))

    st = sample_curve(spine, 'LENGTH', tsize['d'])
    t_flat = flat(st.outputs['Tangent'])
    t_dir = pick(m('GREATER_THAN', vscalar('LENGTH', t_flat), 1e-6), vec('NORMALIZE', t_flat), tan0, 'VECTOR')

    def turn_toward(u, v, f):
        """u turned toward v by f (0..1), in plan; u where they nearly cancel."""
        mixed = vec('ADD', u, scale(vec('SUBTRACT', v, u), f))
        return pick(m('GREATER_THAN', vscalar('LENGTH', mixed), 0.2), vec('NORMALIZE', mixed), u, 'VECTOR')
    # a ring next to an opening stands parallel to it (square across the spine where the spine leaves the opening)
    # and turns square across the spine over the throat, as its shape gives way to the chamber's: a spine that
    # leaves an opening at a slant, or turns soon after it, does not skew the first ring against the opening's face
    # (over a quarter of the guide at most: a Throat as long as the guide, a passage, still has its rings follow it)
    thr_d = m('MAXIMUM', m('MINIMUM', throat, m('MULTIPLY', L, 0.25)), step)

    def keep(gone):
        """1 up to a Ring Spacing from an opening, easing to 0 over the throat after it."""
        return m('SUBTRACT', 1.0, ss(m('DIVIDE', m('SUBTRACT', gone, step), thr_d)))
    t_dir = turn_toward(t_dir, tan0, keep(tsize['d']))
    if tunnel:
        t_dir = turn_toward(t_dir, tan1, keep(m('SUBTRACT', L, tsize['d'])))
    tab = store(tab, 'sp', flat(st.outputs['Position']), 'FLOAT_VECTOR')
    tab = store(tab, 'rt', vec('NORMALIZE', vec('CROSS_PRODUCT', t_dir, UPV)), 'FLOAT_VECTOR')
    # how far the ring stands out to each side (the chamber or the opening, the wider; roughness on top)
    half = m('ADD', m('MULTIPLY', m('MAXIMUM', tsize['w'], w0), 0.5), m('MULTIPLY', gi['Rock Roughness (tiles)'], tile))
    tab = store(tab, 'half', half)
    samples = b.node('GeometryNodePoints', loc(2400))
    b.feed(samples.inputs['Count'], REACH_SAMPLES)
    s_idx = b.node('GeometryNodeInputIndex', loc(2400)).outputs['Index']
    sampled = store(samples.outputs['Points'], 'sp',
                    flat(sample_curve(spine, 'FACTOR', m('DIVIDE', s_idx, float(REACH_SAMPLES - 1))).outputs['Position']),
                    'FLOAT_VECTOR')
    pairs = b.node('GeometryNodePoints', loc(2400))
    b.feed(pairs.inputs['Count'], m('MULTIPLY', trows, float(REACH_SAMPLES)))
    pq = b.node('GeometryNodeInputIndex', loc(2400)).outputs['Index']
    pa = m('FLOOR', m('DIVIDE', m('ADD', pq, 0.5), float(REACH_SAMPLES)))
    pc = m('SUBTRACT', pq, m('MULTIPLY', pa, float(REACH_SAMPLES)))
    sp_named, rt_named = named('sp', 'FLOAT_VECTOR'), named('rt', 'FLOAT_VECTOR')
    apart = vec('SUBTRACT', sample_index(sampled, sp_named, pc, 'FLOAT_VECTOR'), sample_index(tab, sp_named, pa, 'FLOAT_VECTOR'))
    squared = vscalar('DOT_PRODUCT', apart, apart)
    toward = vscalar('DOT_PRODUCT', apart, sample_index(tab, rt_named, pa, 'FLOAT_VECTOR'))     # + to the ring's right
    f_a = m('DIVIDE', m('MULTIPLY', m('MINIMUM', pa, K), m('DIVIDE', L, K)), L)
    far = m('GREATER_THAN', m('ABSOLUTE', m('SUBTRACT', f_a, m('DIVIDE', pc, float(REACH_SAMPLES - 1)))),
            m('DIVIDE', 1.0, K))
    tiny = m('MULTIPLY', tile, 1e-6)
    room = []
    for sign in (1.0, -1.0):                            # the right (+x) side, then the left
        hh = m('MULTIPLY', toward, sign)
        radius = m('DIVIDE', squared, m('MULTIPLY', m('MAXIMUM', hh, tiny), 2.0))
        value = pick(m('MULTIPLY', far, m('GREATER_THAN', hh, tiny)), m('MULTIPLY', radius, REACH_SHARE), 1e9)
        least = b.node('GeometryNodeFieldMinAndMax', loc(2400), data_type='FLOAT', domain='POINT')
        b.feed(least.inputs['Value'], value)
        b.feed(least.inputs['Group ID'], pa)
        cap_room = b.node('GeometryNodeCaptureAttribute', loc(2400), domain='POINT')
        cap_room.capture_items.new('FLOAT', 'Room')
        b.feed(cap_room.inputs['Geometry'], pairs.outputs['Points'])
        b.feed(cap_room.inputs['Room'], least.outputs['Min'])
        room.append(sample_index(cap_room.outputs['Geometry'], cap_room.outputs['Room'],
                                 m('MULTIPLY', tr, float(REACH_SAMPLES))))
    # the neighbouring rings' lines: ring a's line meets ring n's at t = cross(p_n - p_a, r_n) / cross(r_a, r_n) along
    # a's right; that side reaches REACH_SHARE of the way and stops a twentieth of a tile short of the other line
    last_row = m('SUBTRACT', trows, 1.0)
    for step_ in (-1.0, 1.0):
        nb = clamp(m('ADD', tr, step_), 0.0, last_row)
        rn = sample_index(tab, rt_named, nb, 'FLOAT_VECTOR')
        gap = vec('SUBTRACT', sample_index(tab, sp_named, nb, 'FLOAT_VECTOR'), sp_named)
        turn = cross_z(rt_named, rn)
        t_cross = m('DIVIDE', cross_z(gap, rn), pick(m('GREATER_THAN', m('ABSOLUTE', turn), 1e-6), turn, 1.0))
        real = m('MULTIPLY', m('GREATER_THAN', m('ABSOLUTE', turn), 1e-6),
                 m('GREATER_THAN', vscalar('LENGTH', gap), m('MULTIPLY', tile, 1e-3)))
        far_t = m('ABSOLUTE', t_cross)
        room_t = m('MINIMUM', m('MULTIPLY', far_t, REACH_SHARE),
                   m('SUBTRACT', far_t, m('DIVIDE', m('MULTIPLY', tile, 0.05), m('MAXIMUM', m('ABSOLUTE', turn), 1e-6))))
        for side, sign in ((0, 1.0), (1, -1.0)):
            toward_n = m('GREATER_THAN', m('MULTIPLY', t_cross, sign), 0.0)
            room[side] = m('MINIMUM', room[side], pick(m('MULTIPLY', real, toward_n), room_t, 1e9))
    tab = store(tab, 'room_r', room[0])
    tab = store(tab, 'room_l', room[1])
    # ease along the rings: a ring's room is at most its neighbour's plus half the distance between them (four rounds)
    for gname, step_ in (('gp', -1.0), ('gn', 1.0)):
        nb = clamp(m('ADD', tr, step_), 0.0, last_row)
        tab = store(tab, gname, vscalar('LENGTH', vec('SUBTRACT', sample_index(tab, sp_named, nb, 'FLOAT_VECTOR'), sp_named)))
    zone_in = b.node('GeometryNodeRepeatInput', loc(2400))
    zone_out = b.node('GeometryNodeRepeatOutput', loc(2400))
    zone_in.pair_with_output(zone_out)
    b.feed(zone_in.inputs['Iterations'], 4)
    b.feed(zone_in.inputs['Geometry'], tab)
    eased_geo = zone_in.outputs['Geometry']
    for name in ('room_r', 'room_l'):
        current = named(name)
        eased = current
        for gname, step_ in (('gp', -1.0), ('gn', 1.0)):
            nb = clamp(m('ADD', tr, step_), 0.0, last_row)
            eased = m('MINIMUM', eased, m('ADD', sample_index(eased_geo, current, nb), m('MULTIPLY', named(gname), 0.5)))
        eased_geo = store(eased_geo, name, eased)
    b.feed(zone_out.inputs['Geometry'], eased_geo)
    tab = zone_out.outputs['Geometry']
    half_named = named('half')
    # the Outer Skin stands out from the inside by its thickness, so inside a bend the ring and the skin share the
    # room: the ring keeps all it needs while the skin still fits beside it, and where the room is short the skin
    # gives way first, down to SKIN_SHARE of the room (the old rule took the whole thickness off the ring, and a bend
    # tighter than the skin is thick squeezed the ring to a sliver: its points crowded into T-junctions at a mouth).
    # The skin there is as thin as its share: each ring stores its thickness (a share of Skin Thickness, the less of
    # its two sides), which the skin reads per point
    if tunnel:
        skin_room = m('MULTIPLY', m('MULTIPLY', gi['Outer Skin'], gi['Skin Thickness (tiles)']), tile)
    else:
        skin_room = m('MULTIPLY', gi['Skin Room (tiles)'], tile)
    skin_side = []
    for name, fit_name in (('room_r', 'fit_r'), ('room_l', 'fit_l')):
        room_n = named(name)
        skin_n = m('MINIMUM', skin_room, m('MAXIMUM', m('SUBTRACT', room_n, half_named), m('MULTIPLY', room_n, SKIN_SHARE)))
        skin_n = m('MAXIMUM', skin_n, 0.0)
        skin_side.append(skin_n)
        left = m('MAXIMUM', m('SUBTRACT', room_n, skin_n), 0.0)
        tab = store(tab, fit_name, clamp(m('DIVIDE', left, m('MAXIMUM', half_named, tiny)), 0.05, 1.0))
    tab = store(tab, 'skin_share', pick(m('GREATER_THAN', skin_room, tiny),
                                        clamp(m('DIVIDE', m('MINIMUM', skin_side[0], skin_side[1]),
                                                m('MAXIMUM', skin_room, tiny)), 0.0, 1.0), 1.0))

    # halvings allowed: while the count halves evenly and keeps at least 8 points round (none when explicit)
    ok, hmax = 1.0, 0.0
    for jj in range(1, 4):
        ok = m('MULTIPLY', ok, m('MULTIPLY', m('LESS_THAN', m('MODULO', M, float(2 ** jj)), 0.5),
                                 m('GREATER_THAN', m('DIVIDE', M, float(2 ** jj)), 7.5)))
        hmax = m('ADD', hmax, ok)
    hmax = pick(explicit, 0.0, hmax)
    # a ring squeezed inside a bend (4c) counts as smaller, so its points do not crowd on the squeezed side (a cap
    # ring takes its last ring's fit, as in 6)
    tr_fit = m('MINIMUM', tr, K)
    squeeze = m('SQRT', m('MINIMUM', sample_index(tab, named('fit_r'), tr_fit), sample_index(tab, named('fit_l'), tr_fit)))
    need = clamp(m('CEIL', log2(m('DIVIDE', m('MULTIPLY', m('MULTIPLY', step, 0.6), M),
                                      m('MAXIMUM', m('MULTIPLY', per_r, squeeze), floor_per)))),
                 0.0, hmax)
    hstore = b.node('GeometryNodeStoreNamedAttribute', loc(2400), data_type='FLOAT', domain='POINT')
    hstore.inputs['Name'].default_value = 'hc'
    b.feed(hstore.inputs['Geometry'], tab)
    b.feed(hstore.inputs['Value'], pick(m('GREATER_THAN', is_ring, 0.5), need, hmax))   # the ends: no constraint
    tab = hstore.outputs['Geometry']
    hc_named = b.node('GeometryNodeInputNamedAttribute', loc(2400), data_type='FLOAT')
    hc_named.inputs['Name'].default_value = 'hc'
    # one halving a ring at most: the least over the rings near of their need plus how far away they are (the needs
    # never exceed 3, so three rings either side are enough)
    h_ring = hmax
    for off in range(-3, 4):
        near = sample_index(tab, hc_named.outputs['Attribute'], clamp(m('ADD', tr, float(off)), 0.0, m('SUBTRACT', trows, 1.0)))
        h_ring = m('MINIMUM', h_ring, m('ADD', near, float(abs(off))))
    hstore2 = b.node('GeometryNodeStoreNamedAttribute', loc(2400), data_type='FLOAT', domain='POINT')
    hstore2.inputs['Name'].default_value = 'h'
    b.feed(hstore2.inputs['Geometry'], tab)
    b.feed(hstore2.inputs['Value'], h_ring)
    tab = hstore2.outputs['Geometry']
    h_named = b.node('GeometryNodeInputNamedAttribute', loc(2400), data_type='FLOAT')
    h_named.inputs['Name'].default_value = 'h'

    # 5 · the grid: columns round the ring (the last column repeats the first; Merge by Distance closes the
    #     ring), rows along the spine: row 0 the mouth, rows 1..K the rings, rows K + 1 .. K + C a closed end's cap
    #     rings, the last of them the pole.
    #     On a ring with h halvings, column c stands on point c rounded down to a multiple of 2^h (the columns
    #     past it collapse onto it, which makes the wedges); the mouths keep every column
    cols = m('ADD', M, 1.0)
    grid = b.node('GeometryNodeMeshGrid', loc(2700))
    b.feed(grid.inputs['Size X'], 1.0)
    b.feed(grid.inputs['Size Y'], 1.0)
    b.feed(grid.inputs['Vertices X'], cols)
    b.feed(grid.inputs['Vertices Y'], rows)
    gidx = b.node('GeometryNodeInputIndex', loc(2700)).outputs['Index']
    row = m('MODULO', gidx, rows)                       # index = column * rows + row
    col = m('FLOOR', m('DIVIDE', gidx, rows))
    at_mouth_row = m('LESS_THAN', row, 0.5)
    if tunnel:
        at_mouth_row = m('MAXIMUM', at_mouth_row, m('GREATER_THAN', row, m('SUBTRACT', K, 0.5)))
    h_row = pick(m('GREATER_THAN', at_mouth_row, 0.5), 0.0, sample_index(tab, h_named.outputs['Attribute'], row))
    stride = m('POWER', 2.0, h_row)
    col = m('MULTIPLY', m('FLOOR', m('ADD', m('DIVIDE', col, stride), 1e-4)), stride)
    i = m('MODULO', col, M)
    e = m('FLOOR', m('DIVIDE', i, k))
    f = m('DIVIDE', m('SUBTRACT', i, m('MULTIPLY', e, k)), k)
    e1 = m('MODULO', m('ADD', e, 1.0), N)
    Pe = sample_index(mouth, position, e, 'FLOAT_VECTOR')
    Pe1 = sample_index(mouth, position, e1, 'FLOAT_VECTOR')
    xe = vscalar('DOT_PRODUCT', vec('SUBTRACT', Pe, p0), right0)
    xe1 = vscalar('DOT_PRODUCT', vec('SUBTRACT', Pe1, p0), right0)
    ye = m('SUBTRACT', b.sep(Pe)['Z'], p0z)
    ye1 = m('SUBTRACT', b.sep(Pe1)['Z'], p0z)
    xo, yo = lerp(xe, xe1, f), lerp(ye, ye1, f)       # the opening's own shape, in its frame
    cum_e = sample_index(mouth, acc.outputs['Trailing'], e)
    seg_e = sample_index(mouth, seg, e)
    t_round = m('DIVIDE', m('ADD', cum_e, m('MULTIPLY', f, seg_e)), perimeter)
    s_prof = m('FRACT', m('ADD', gi['Profile Start'], t_round))
    prof = sample_curve(profile, 'FACTOR', s_prof).outputs['Position']
    pxy = b.sep(prof)
    nx, ny = m('DIVIDE', pxy['X'], Wd), m('DIVIDE', pxy['Y'], Hd)   # the chamber profile, normalised
    if tunnel:
        eb = m('FLOOR', m('DIVIDE', i, kb))
        fb = m('DIVIDE', m('SUBTRACT', i, m('MULTIPLY', eb, kb)), kb)
        eb1 = m('MODULO', m('ADD', eb, 1.0), Nb)
        Pb = sample_index(mouth_b, position, eb, 'FLOAT_VECTOR')
        Pb1 = sample_index(mouth_b, position, eb1, 'FLOAT_VECTOR')
        xbe = vscalar('DOT_PRODUCT', vec('SUBTRACT', Pb, p1), right1)
        xbe1 = vscalar('DOT_PRODUCT', vec('SUBTRACT', Pb1, p1), right1)
        xob = lerp(xbe, xbe1, fb)                       # the second opening's own shape, in its frame
        yob = lerp(m('SUBTRACT', b.sep(Pb)['Z'], p1z), m('SUBTRACT', b.sep(Pb1)['Z'], p1z), fb)

    # 6 · along the spine: the station of each row, the blend from the opening's shape to the chamber's,
    #     the swell and the far end, the per-point size (Alt+S), and the frame at the station
    if not tunnel:
        is_cap = m('GREATER_THAN', row, m('ADD', K, 0.5))
    def at_row(name):
        return sample_index(tab, named('ring_' + name), row)
    d, w, h = at_row('d'), at_row('w'), at_row('h')
    if tunnel:
        yoff = 0.0
        to_b, mid, size_w, size_h = at_row('to_b'), at_row('mid'), at_row('size_w'), at_row('size_h')
        xs, ys = lerp(xo, xob, to_b), lerp(yo, yob, to_b)
        x = m('MULTIPLY', lerp(xs, m('MULTIPLY', nx, Wd), mid), size_w)
        y = m('MULTIPLY', lerp(ys, m('MULTIPLY', ny, Hd), mid), size_h)
    else:
        closed = gi['Closed End']
        blend, yoff = at_row('blend'), at_row('yoff')
        # the opening's own points, sized about the middle of its floor where the cave is a plain passage (sw and sh
        # are 1 wherever there is a chamber)
        x = lerp(m('MULTIPLY', xo, at_row('sw')), m('MULTIPLY', nx, w), blend)
        y = lerp(m('ADD', ybase, m('MULTIPLY', m('SUBTRACT', yo, ybase), at_row('sh'))),
                 m('ADD', m('MULTIPLY', ny, h), yoff), blend)
    # inside a bend, each side reaches no further than the reach rule allows there (a cap ring is its last ring's,
    # scaled, so it takes that ring's fit)
    fit_row = m('MINIMUM', row, K)
    fit_r = sample_index(tab, named('fit_r'), fit_row)
    fit_l = sample_index(tab, named('fit_l'), fit_row)
    x = m('MULTIPLY', x, pick(m('GREATER_THAN', x, 0.0), fit_r, fit_l))

    sd = sample_curve(spine, 'LENGTH', d)
    sp = sd.outputs['Position']
    right_d = sample_index(tab, named('rt', 'FLOAT_VECTOR'), fit_row, 'FLOAT_VECTOR')     # the ring's own right (4c)

    # 7 · roughness: push the walls and vault in and out, not the floor, not the mouth, not the pole
    base = vec('ADD', sp, vec('ADD', scale(right_d, x), scale(UPV, y)))
    seed = gi['Rock Variation']
    offset = b.xyz(m('MULTIPLY', seed, 37.17), m('MULTIPLY', seed, 91.31), m('MULTIPLY', seed, 13.7))
    noise = b.node('ShaderNodeTexNoise', loc(3300), noise_dimensions='3D')
    b.feed(noise.inputs['Vector'], vec('ADD', base, offset))
    b.feed(noise.inputs['Scale'], m('DIVIDE', 1.0, m('MULTIPLY', tile, 2.0)))
    b.feed(noise.inputs['Detail'], 1.0)
    b.feed(noise.inputs['Roughness'], 0.5)
    nz = m('MULTIPLY', m('SUBTRACT', noise.outputs['Fac'], 0.5), 2.0)
    ramp = ss(m('DIVIDE', d, m('MAXIMUM', throat, step)))
    if tunnel:
        ramp = m('MULTIPLY', ramp, ss(m('DIVIDE', m('SUBTRACT', L, d), m('MAXIMUM', throat, step))))
    amount = m('MULTIPLY', m('MINIMUM', m('MULTIPLY', gi['Rock Roughness (tiles)'], tile),
                             m('MULTIPLY', 0.1, m('MINIMUM', w, h))), ramp)
    cy = m('ADD', yoff, m('MULTIPLY', h, 0.45))
    mask = m('GREATER_THAN', y, m('ADD', yoff, m('MULTIPLY', h, 0.08)))
    rx, ry = x, m('SUBTRACT', y, cy)
    rlen = m('MAXIMUM', m('SQRT', m('ADD', m('MULTIPLY', rx, rx), m('MULTIPLY', ry, ry))), 1e-9)
    push = m('MULTIPLY', m('MULTIPLY', nz, amount), mask)
    x = m('ADD', x, m('MULTIPLY', m('DIVIDE', rx, rlen), push))
    y = m('ADD', y, m('MULTIPLY', m('DIVIDE', ry, rlen), push))

    ring_pos = vec('ADD', sp, vec('ADD', scale(right_d, x), scale(UPV, y)))
    pole_pos = vec('ADD', sp, scale(UPV, cy))
    if tunnel:
        pos = pick(m('LESS_THAN', row, 0.5), Pe, pick(m('GREATER_THAN', row, m('SUBTRACT', K, 0.5)), Pb, ring_pos, 'VECTOR'),
                   'VECTOR')
    else:
        # the cap: the last ring (its own points, roughness and all) scaled toward the pole in its plane
        cap_pos = vec('ADD', pole_pos, scale(vec('SUBTRACT', ring_pos, pole_pos), cap_scale(row)))
        pos = pick(m('LESS_THAN', row, 0.5), Pe, pick(is_cap, cap_pos, ring_pos, 'VECTOR'), 'VECTOR')

    cap = b.node('GeometryNodeCaptureAttribute', loc(3600), domain='POINT')
    for name in ('Row', 'Depth', 'Skin'):
        cap.capture_items.new('FLOAT', name)
    b.feed(cap.inputs['Geometry'], grid.outputs['Mesh'])
    b.feed(cap.inputs['Row'], row)
    b.feed(cap.inputs['Depth'], d)
    b.feed(cap.inputs['Skin'], sample_index(tab, named('skin_share'), fit_row))     # the Outer Skin's share here (4c)
    setpos = b.node('GeometryNodeSetPosition', loc(3600))
    b.feed(setpos.inputs['Geometry'], cap.outputs['Geometry'])
    b.feed(setpos.inputs['Position'], pos)
    merge = b.node('GeometryNodeMergeByDistance', loc(3600))
    b.feed(merge.inputs['Geometry'], setpos.outputs['Geometry'])
    # the points that should meet (a ring's last column on its first, a wedge's collapsed columns) are worked out the
    # same way but can come out a float step or two apart, which far from the guide's origin (a cave hundreds of tiles
    # long) is more than a fixed hair: the weld distance grows with how far out the cave reaches (a millionth of it)
    bound = b.node('GeometryNodeBoundBox', loc(3600))
    b.feed(bound.inputs['Geometry'], setpos.outputs['Geometry'])
    reach_out = vscalar('LENGTH', vec('MAXIMUM', vec('ABSOLUTE', bound.outputs['Min']), vec('ABSOLUTE', bound.outputs['Max'])))
    b.feed(merge.inputs['Distance'], m('MAXIMUM', m('MULTIPLY', tile, 1e-5), m('MULTIPLY', reach_out, 1e-6)))

    def on_faces(field):
        n = b.node('GeometryNodeFieldOnDomain', loc(3900), data_type='FLOAT', domain='FACE')
        b.feed(n.inputs['Value'], field)
        return n.outputs['Value']

    frow = on_faces(cap.outputs['Row'])
    fdepth = on_faces(cap.outputs['Depth'])
    # an open exit: no pole fan (the faces between row K and the pole row)
    if tunnel:
        pole_faces = 0.0
        geometry = merge.outputs['Geometry']
    else:
        pole_faces = m('GREATER_THAN', frow, m('ADD', K, 0.25))
        delete = b.node('GeometryNodeDeleteGeometry', loc(3900), domain='FACE', mode='ALL')
        b.feed(delete.inputs['Geometry'], merge.outputs['Geometry'])
        b.feed(delete.inputs['Selection'], m('GREATER_THAN', m('MULTIPLY', pole_faces, m('SUBTRACT', 1.0, closed)), 0.5))
        geometry = delete.outputs['Geometry']

    # 8 · roles, light by depth, world-projected tile UVs, Tint, material
    normal = b.sep(b.node('GeometryNodeInputNormal', loc(4200)).outputs['Normal'])
    up = m('GREATER_THAN', normal['Z'], 0.7)
    at_mouth = m('LESS_THAN', fdepth, m('ADD', throat, m('MULTIPLY', step, 0.5)))
    if tunnel:
        at_mouth = m('MAXIMUM', at_mouth, m('GREATER_THAN', fdepth, m('SUBTRACT', m('SUBTRACT', L, throat), m('MULTIPLY', step, 0.5))))
    role_value = pick(up, gi['Floor Role'], pick(at_mouth, gi['Mouth Role'], gi['Wall Role']))
    role = b.node('GeometryNodeStoreNamedAttribute', loc(4200), data_type='INT', domain='FACE')
    role.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(role.inputs['Geometry'], geometry)
    b.feed(role.inputs['Value'], m('ROUND', role_value))
    pos2 = b.sep(b.node('GeometryNodeInputPosition', loc(4200)).outputs['Position'])
    flat = m('GREATER_THAN', m('ABSOLUTE', normal['Z']), 0.7)
    u_tex = pick(flat, pos2['X'], cap.outputs['Depth'])
    v_tex = pick(flat, pos2['Y'], pos2['Z'])
    uv = b.node('GeometryNodeStoreNamedAttribute', loc(4200), data_type='FLOAT2', domain='CORNER')
    uv.inputs['Name'].default_value = 'UVMap'
    b.feed(uv.inputs['Geometry'], role.outputs['Geometry'])
    b.feed(uv.inputs['Value'], b.xyz(m('DIVIDE', u_tex, tile), m('DIVIDE', v_tex, tile), 0.0))
    dark = m('SUBTRACT', 0.9, m('MULTIPLY', 0.35, m('MINIMUM', m('DIVIDE', fdepth, L), 1.0)))
    if tunnel:
        middle = m('MINIMUM', fdepth, m('SUBTRACT', L, fdepth))
        shade = m('SUBTRACT', 0.9, m('MULTIPLY', 0.35, m('MINIMUM', m('DIVIDE', middle, m('MULTIPLY', L, 0.5)), 1.0)))
    else:
        shade = pick(pole_faces, 0.55, dark)
    grey = b.node('FunctionNodeCombineColor', loc(4200))
    for channel in ('Red', 'Green', 'Blue'):
        b.feed(grey.inputs[channel], shade)
    grey.inputs['Alpha'].default_value = 1.0
    tint = b.node('ShaderNodeMix', loc(4200), data_type='RGBA', blend_type='MULTIPLY')
    tint.inputs['Factor'].default_value = 1.0
    b.feed(tint.inputs['A'], gi['Tint'])
    b.feed(tint.inputs['B'], grey.outputs['Color'])
    store = b.node('GeometryNodeStoreNamedAttribute', loc(4200), data_type='FLOAT_COLOR', domain='CORNER')
    store.inputs['Name'].default_value = 'Tint'
    b.feed(store.inputs['Geometry'], uv.outputs['Geometry'])
    b.feed(store.inputs['Value'], tint.outputs['Result'])
    mat = b.node('GeometryNodeSetMaterial', loc(4200))
    b.feed(mat.inputs['Geometry'], store.outputs['Geometry'])
    b.feed(mat.inputs['Material'], gi['Material'])
    smooth = b.node('GeometryNodeSetShadeSmooth', loc(4200))
    b.feed(smooth.inputs['Geometry'], mat.outputs['Geometry'])
    b.feed(smooth.inputs['Shade Smooth'], False)
    # a guide bending much tighter than the piece is wide: the reach rule squeezes the inside of the bend to under a
    # tenth of its width (the faces there crowd); say so in the modifier rather than leave it to be found
    squeezed = b.node('GeometryNodeAttributeStatistic', loc(4500), data_type='FLOAT', domain='POINT')
    b.feed(squeezed.inputs['Geometry'], tab)
    b.feed(squeezed.inputs['Attribute'], m('MINIMUM', named('fit_r'), named('fit_l')))
    b.feed(squeezed.inputs['Selection'], m('GREATER_THAN', is_main, 0.5))
    warn = b.node('GeometryNodeWarning', loc(4500), warning_type='WARNING')
    b.feed(warn.inputs['Show'], m('LESS_THAN', squeezed.outputs['Min'], SQUEEZE_WARN))
    piece = 'tunnel' if tunnel else 'cave'
    warn.inputs['Message'].default_value = (
        f'The guide bends tighter than the {piece} is wide, so the inside of the bend is squeezed thin. Narrow the '
        f'{piece} there (Alt+S on that guide point, or Width), or ease the bend')
    # the chamber held to MAX_ASPECT to 1 (4), and a guide longer than MAX_RINGS rings at the Ring Spacing (the rings then
    # stand further apart than asked)
    flat_warn = b.node('GeometryNodeWarning', loc(4500), warning_type='WARNING')
    b.feed(flat_warn.inputs['Show'], held)
    flat_warn.inputs['Message'].default_value = (
        f'Width is more than {MAX_ASPECT:g} times Height (or Height more than {MAX_ASPECT:g} times Width), or the '
        f'{piece} is shaped more than {MAX_UNLIKE:g} times unlike its opening: its faces would crowd into slivers, so '
        'it is held to that. Raise the smaller of Width and Height, or lower the larger')
    short_warn = b.node('GeometryNodeWarning', loc(4500), warning_type='WARNING')
    b.feed(short_warn.inputs['Show'], short)
    short_warn.inputs['Message'].default_value = (
        f'The guide is short for the {piece}: Width or Height is more than {MAX_REACH:g} times its length, so the '
        f'{piece} is held to that. Lengthen the guide (Tab, E or G on its end), or lower Width and Height')
    long_warn = b.node('GeometryNodeWarning', loc(4500), warning_type='WARNING')
    b.feed(long_warn.inputs['Show'], m('GREATER_THAN', m('DIVIDE', L, step), MAX_RINGS + 0.5))
    long_warn.inputs['Message'].default_value = (
        f'The guide is longer than {MAX_RINGS} rings at this Ring Spacing, so the rings stand further apart than it '
        f'(the faces stretch along the {piece}). Raise Ring Spacing, or split the {piece} into two guides')
    # the switches only have the warnings checked: both ways give the same geometry
    out = smooth.outputs['Geometry']
    # each point's share of the Outer Skin's thickness, for the skin (the Cave group's, or the tunnel's own below)
    skin_attr = b.node('GeometryNodeStoreNamedAttribute', loc(4500), data_type='FLOAT', domain='POINT')
    skin_attr.inputs['Name'].default_value = SKIN_ATTR
    b.feed(skin_attr.inputs['Geometry'], out)
    b.feed(skin_attr.inputs['Value'], cap.outputs['Skin'])
    out = skin_attr.outputs['Geometry']
    if tunnel:
        out = _skin(b, gi, out, loc)
    for w_node in (warn, flat_warn, short_warn, long_warn):
        out = pick(w_node.outputs['Show'], out, out, 'GEOMETRY')
    b.feed(go.inputs['Geometry'], out)


def _skin(b, gi, geometry, loc):
    """The Outer Skin on `geometry` (the finished cave or tunnel, faces looking in): a copy turned to face out, extruded
    outward by Skin Thickness as one region, so its side faces run round every opening as a lip; joined to the inside
    and welded where the lip's foot meets the opening. The shell takes the exterior role and the plain Tint. Each point
    stands out by its share of Skin Thickness (SKIN_ATTR, from the Cave Core: thinner inside a tight bend, where the
    ring and the skin share the room); the attribute is removed from the output."""
    tile = gi['Tile Size']
    flip = b.node('GeometryNodeFlipFaces', loc())
    b.feed(flip.inputs['Mesh'], geometry)
    ext = b.node('GeometryNodeExtrudeMesh', loc(), mode='FACES')
    b.feed(ext.inputs['Mesh'], flip.outputs['Mesh'])
    share = b.node('GeometryNodeInputNamedAttribute', loc(), data_type='FLOAT')
    share.inputs['Name'].default_value = SKIN_ATTR
    pick = b.node('GeometryNodeSwitch', loc(), input_type='FLOAT')
    b.feed(pick.inputs['Switch'], share.outputs['Exists'])
    b.feed(pick.inputs['True'], share.outputs['Attribute'])
    pick.inputs['False'].default_value = 1.0
    thickness = b.math('MULTIPLY', gi['Skin Thickness (tiles)'], tile, loc())
    b.feed(ext.inputs['Offset Scale'], b.math('MULTIPLY', thickness, pick.outputs['Output'], loc()))
    ext.inputs['Individual'].default_value = False
    shell = b.math('MAXIMUM', ext.outputs['Top'], ext.outputs['Side'], loc())
    role = b.node('GeometryNodeStoreNamedAttribute', loc(), data_type='INT', domain='FACE')
    role.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(role.inputs['Geometry'], ext.outputs['Mesh'])
    b.feed(role.inputs['Selection'], shell)
    b.feed(role.inputs['Value'], gi['Outside Role'])
    tint = b.node('GeometryNodeStoreNamedAttribute', loc(), data_type='FLOAT_COLOR', domain='CORNER')
    tint.inputs['Name'].default_value = 'Tint'
    b.feed(tint.inputs['Geometry'], role.outputs['Geometry'])
    b.feed(tint.inputs['Selection'], shell)
    b.feed(tint.inputs['Value'], gi['Tint'])
    join = b.node('GeometryNodeJoinGeometry', loc())
    b.feed(join.inputs['Geometry'], geometry)
    b.feed(join.inputs['Geometry'], tint.outputs['Geometry'])
    weld = b.node('GeometryNodeMergeByDistance', loc())
    b.feed(weld.inputs['Geometry'], join.outputs['Geometry'])
    b.feed(weld.inputs['Distance'], b.math('MULTIPLY', tile, 1e-4, loc()))
    switch = b.node('GeometryNodeSwitch', loc(), input_type='GEOMETRY')
    b.feed(switch.inputs['Switch'], gi['Outer Skin'])
    b.feed(switch.inputs['True'], weld.outputs['Geometry'])
    b.feed(switch.inputs['False'], geometry)
    clean = b.node('GeometryNodeRemoveAttribute', loc())
    b.feed(clean.inputs['Geometry'], switch.outputs['Output'])
    clean.inputs['Name'].default_value = SKIN_ATTR
    return clean.outputs['Geometry']


def _build_branched(ng, core_group):
    """The Cave group: the cave (the guide's closed spline and its first open spline, run through the Cave Core group)
    and up to MAX_BRANCHES side branches, one per further open spline. For each branch, in order: a ray from the
    spline's start along its start direction finds the cave's wall (or an earlier branch's); the wall faces whose
    middles lie within the Branch Opening round the hit (and look back at the ray) are taken out; the edge loop left
    round the hole becomes the branch's mouth, run counter-clockwise looking along the branch; and the Cave Core grows
    the branch from it along the spline (trimmed to start at the wall), with the Branch sizes. Merge by Distance welds
    the branch's first ring (the hole's own vertices) back on. With no branch splines the group's output is the
    cave's, unchanged."""
    ng[MARKER] = VERSION
    ng.is_modifier = True
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    core()._iface_table(ng, SOCKETS + BRANCH_SOCKETS + SKIN_SOCKETS, PANELS + (BRANCH_PANEL, SKIN_PANEL),
                        toggles=('Outer Skin', 'Chamber'))
    b = _NB(ng)
    # Sockets by name, as in _build. Here too a Vector Math node's second vector is its identifier, 'Vector_001', and
    # Trim Curve (in Factor mode) has one 'Start' and one 'End' available: the pair for Length shares the names but is
    # unavailable, so each name is unambiguous.
    gi = b.node('NodeGroupInput', (-2400, 0)).outputs
    go = b.node('NodeGroupOutput', (3000 + 1600 * MAX_BRANCHES, 0))
    m = b.math
    tile = gi['Tile Size']
    UPV = (0.0, 0.0, 1.0)
    xs = [-2200]

    def loc(dy=0):
        xs[0] += 30
        return (xs[0], dy)

    def vec(op, a, c=None, out='Vector'):
        n = b.node('ShaderNodeVectorMath', loc(-500), operation=op)
        b.feed(n.inputs['Vector'], a)
        if c is not None:
            b.feed(n.inputs['Vector_001'], c)
        return n.outputs[out]

    def scale(v, f):
        n = b.node('ShaderNodeVectorMath', loc(-500), operation='SCALE')
        b.feed(n.inputs['Vector'], v)
        b.feed(n.inputs['Scale'], f)
        return n.outputs['Vector']

    def pick(cond, yes, no, kind='GEOMETRY'):
        n = b.node('GeometryNodeSwitch', loc(300), input_type=kind)
        b.feed(n.inputs['Switch'], cond)
        b.feed(n.inputs['True'], yes)
        b.feed(n.inputs['False'], no)
        return n.outputs['Output']

    def separate(geo, sel, domain='CURVE'):
        n = b.node('GeometryNodeSeparateGeometry', loc(), domain=domain)
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Selection'], sel)
        return n.outputs['Selection']

    def run_core(guide, sizes=None, profile_start=None):
        n = b.node('GeometryNodeGroup', loc(200))
        n.node_tree = core_group
        b.feed(n.inputs['Geometry'], guide)
        for row in SOCKETS:
            name = row[0]
            if sizes and name in sizes:
                b.feed(n.inputs[name], sizes[name])
            elif name == 'Profile Start' and profile_start is not None:
                b.feed(n.inputs[name], profile_start)
            else:
                b.feed(n.inputs[name], gi[name])
        b.feed(n.inputs[CORE_SKIN_ROOM[0]], m('MULTIPLY', gi['Outer Skin'], gi['Skin Thickness (tiles)'], loc()))
        return n.outputs['Geometry']

    def sample(geo, value, index, kind='FLOAT', domain='POINT'):
        n = b.node('GeometryNodeSampleIndex', loc(600), data_type=kind, domain=domain, clamp=True)
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Value'], value)
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']

    def stat(geo, attr, domain='POINT', selection=None):
        n = b.node('GeometryNodeAttributeStatistic', loc(800), data_type='FLOAT', domain=domain)
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Attribute'], attr)
        if selection is not None:
            b.feed(n.inputs['Selection'], selection)
        return n.outputs

    def size_of(geo, component, what):
        n = b.node('GeometryNodeAttributeDomainSize', loc(), component=component)
        b.feed(n.inputs['Geometry'], geo)
        return n.outputs[what]

    # the guide's splines: the closed one is the mouth; the open ones in order, the first the cave's spine
    cyclic = b.node('GeometryNodeInputSplineCyclic', loc()).outputs['Cyclic']
    open_spline = m('SUBTRACT', 1.0, cyclic)
    rank_acc = b.node('GeometryNodeAccumulateField', loc(), data_type='FLOAT', domain='CURVE')
    b.feed(rank_acc.inputs['Value'], open_spline)
    rank = m('MULTIPLY', rank_acc.outputs['Leading'], open_spline)          # 1, 2, ... for open splines; 0 closed
    main_guide = separate(gi['Geometry'], m('MAXIMUM', cyclic, m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', rank, 1.0)), 0.5)))
    current = run_core(main_guide)

    position = b.node('GeometryNodeInputPosition', loc()).outputs['Position']
    index = b.node('GeometryNodeInputIndex', loc()).outputs['Index']
    normal = b.node('GeometryNodeInputNormal', loc()).outputs['Normal']
    ow = m('MULTIPLY', gi['Branch Opening Width (tiles)'], tile)
    oh = m('MULTIPLY', gi['Branch Opening Height (tiles)'], tile)
    reach = m('MAXIMUM', ow, oh)
    sizes = {'Width (tiles)': gi['Branch Width (tiles)'], 'Height (tiles)': gi['Branch Height (tiles)'],
             'Throat (tiles)': gi['Branch Throat (tiles)'], 'Closed End': gi['Branch Closed End']}
    for k in range(MAX_BRANCHES):
        xs[0] = 1400 + 1600 * k
        spine = separate(gi['Geometry'], m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', rank, float(k + 2))), 0.5))
        points = size_of(spine, 'CURVE', 'Point Count')
        start = b.node('GeometryNodeSampleCurve', loc(900), mode='FACTOR', data_type='FLOAT')
        b.feed(start.inputs['Curves'], spine)
        b.feed(start.inputs['Factor'], 0.0)
        s0 = start.outputs['Position']
        tan = b.sep(start.outputs['Tangent'])
        flat = b.xyz(tan['X'], tan['Y'], 0.0)
        flat_len = vec('LENGTH', flat, out='Value')
        ax = vec('NORMALIZE', flat)
        right = vec('NORMALIZE', vec('CROSS_PRODUCT', ax, UPV))
        # the wall: a ray from the spline's start, evaluated once on a one-point cloud
        dot = b.node('GeometryNodePoints', loc())
        b.feed(dot.inputs['Count'], 1)
        ray = b.node('GeometryNodeRaycast', loc(), data_type='FLOAT')
        b.feed(ray.inputs['Target Geometry'], current)
        b.feed(ray.inputs['Source Position'], s0)
        b.feed(ray.inputs['Ray Direction'], ax)
        b.feed(ray.inputs['Ray Length'], m('MULTIPLY', tile, 1000.0))
        hit = sample(dot.outputs['Points'], ray.outputs['Is Hit'], 0)
        hit_at = sample(dot.outputs['Points'], ray.outputs['Hit Position'], 0, 'FLOAT_VECTOR')
        hit_d = sample(dot.outputs['Points'], ray.outputs['Hit Distance'], 0)
        # the wall faces in the opening: middles within the opening round the hit, looking back along the ray
        q = vec('SUBTRACT', position, hit_at)
        qx = vec('DOT_PRODUCT', q, right, out='Value')
        qa = vec('DOT_PRODUCT', q, ax, out='Value')
        qz = b.sep(q)['Z']
        facing = vec('DOT_PRODUCT', normal, ax, out='Value')
        inside = m('MULTIPLY', m('MULTIPLY', m('LESS_THAN', m('ABSOLUTE', qx), m('MULTIPLY', ow, 0.5)),
                                 m('LESS_THAN', m('ABSOLUTE', qz), m('MULTIPLY', oh, 0.5))),
                   m('MULTIPLY', m('LESS_THAN', m('ABSOLUTE', qa), reach), m('LESS_THAN', facing, -0.3)))
        taken = stat(current, inside, 'FACE')['Sum']
        # mark the corners of the faces taken out, so the loop left round the hole (open edges with both ends marked)
        # is told apart from the cave's own mouth and exit rings
        corner = b.node('GeometryNodeFieldOnDomain', loc(), data_type='FLOAT', domain='FACE')      # read on faces
        b.feed(corner.inputs['Value'], inside)
        mark = b.node('GeometryNodeCaptureAttribute', loc(), domain='POINT')
        mark.capture_items.new('FLOAT', 'Window')
        b.feed(mark.inputs['Geometry'], current)
        b.feed(mark.inputs['Window'], m('GREATER_THAN', corner.outputs['Value'], 1e-6))
        cut = b.node('GeometryNodeDeleteGeometry', loc(), domain='FACE', mode='ALL')
        b.feed(cut.inputs['Geometry'], mark.outputs['Geometry'])
        b.feed(cut.inputs['Selection'], inside)
        holed, window = cut.outputs['Geometry'], mark.outputs['Window']
        # a face taken out that touches the rest of the hole only at a corner (a wedge triangle whose middle leans into
        # the opening, on a short cave where the branch meets the end's ring steps) pinches the hole's edge loop: it
        # passes that corner twice, the branch's first ring folds over there and leaves two points a hair apart (a
        # T-junction). Every face round such a corner (a hole vertex with more edges than faces + 1) goes too, twice
        # over (taking them can, rarely, pinch a neighbour)
        for _ in range(2):
            nb = b.node('GeometryNodeInputMeshVertexNeighbors', loc()).outputs
            pinch = m('MULTIPLY', m('GREATER_THAN', window, 0.99),
                      m('GREATER_THAN', m('SUBTRACT', nb['Vertex Count'], nb['Face Count']), 1.5))
            near = b.node('GeometryNodeFieldOnDomain', loc(), data_type='FLOAT', domain='POINT')    # read on points
            b.feed(near.inputs['Value'], pinch)
            near = m('GREATER_THAN', near.outputs['Value'], 1e-6)        # on faces: a face with a pinched corner
            touch = b.node('GeometryNodeFieldOnDomain', loc(), data_type='FLOAT', domain='FACE')    # read on faces
            b.feed(touch.inputs['Value'], near)
            remark = b.node('GeometryNodeCaptureAttribute', loc(), domain='POINT')
            remark.capture_items.new('FLOAT', 'Window')
            b.feed(remark.inputs['Geometry'], holed)
            b.feed(remark.inputs['Window'], m('MAXIMUM', window, m('GREATER_THAN', touch.outputs['Value'], 1e-6)))
            recut = b.node('GeometryNodeDeleteGeometry', loc(), domain='FACE', mode='ALL')
            b.feed(recut.inputs['Geometry'], remark.outputs['Geometry'])
            b.feed(recut.inputs['Selection'], near)
            holed, window = recut.outputs['Geometry'], remark.outputs['Window']
        open_edge = m('LESS_THAN', b.node('GeometryNodeInputMeshEdgeNeighbors', loc()).outputs['Face Count'], 1.5)
        edge_mark = b.node('GeometryNodeFieldOnDomain', loc(), data_type='FLOAT', domain='POINT')  # read on points
        b.feed(edge_mark.inputs['Value'], window)
        loop = b.node('GeometryNodeMeshToCurve', loc())
        b.feed(loop.inputs['Mesh'], holed)
        b.feed(loop.inputs['Selection'], m('MULTIPLY', open_edge, m('GREATER_THAN', edge_mark.outputs['Value'], 0.99)))
        mouth = b.node('GeometryNodeSetSplineCyclic', loc())
        b.feed(mouth.inputs['Geometry'], loop.outputs['Curve'])
        b.feed(mouth.inputs['Cyclic'], True)
        mouth = mouth.outputs['Geometry']
        n_mouth = size_of(mouth, 'CURVE', 'Point Count')
        # counter-clockwise looking along the branch (x along right, y up), as Live Cave from Opening starts a cave
        nxt = sample(mouth, position, m('MODULO', m('ADD', index, 1.0), m('MAXIMUM', n_mouth, 1.0)), 'FLOAT_VECTOR')
        x0 = vec('DOT_PRODUCT', vec('SUBTRACT', position, hit_at), right, out='Value')
        y0 = b.sep(vec('SUBTRACT', position, hit_at))['Z']
        x1 = vec('DOT_PRODUCT', vec('SUBTRACT', nxt, hit_at), right, out='Value')
        y1 = b.sep(vec('SUBTRACT', nxt, hit_at))['Z']
        area = stat(mouth, m('SUBTRACT', m('MULTIPLY', x0, y1), m('MULTIPLY', x1, y0)))['Sum']
        rev = b.node('GeometryNodeReverseCurve', loc())
        b.feed(rev.inputs['Curve'], mouth)
        mouth = pick(m('LESS_THAN', area, 0.0), rev.outputs['Curve'], mouth)
        # where round the cave profile the mouth's first point sits: from the middle of the floor, counter-clockwise
        xlo, xhi = stat(mouth, x0)['Min'], stat(mouth, x0)['Max']
        ylo, yhi = stat(mouth, y0)['Min'], stat(mouth, y0)['Max']
        px = m('SUBTRACT', sample(mouth, x0, 0), m('MULTIPLY', m('ADD', xlo, xhi), 0.5))
        py = m('SUBTRACT', sample(mouth, y0, 0), m('MULTIPLY', m('ADD', ylo, yhi), 0.5))
        s_prof = m('FRACT', m('DIVIDE', m('ADD', m('ARCTAN2', py, px), math.pi / 2.0), 2.0 * math.pi))
        # the spline from the wall on
        length = b.node('GeometryNodeCurveLength', loc())
        b.feed(length.inputs['Curve'], spine)
        trim = b.node('GeometryNodeTrimCurve', loc(), mode='FACTOR')
        b.feed(trim.inputs['Curve'], spine)
        b.feed(trim.inputs['Start'],
               m('MINIMUM', m('DIVIDE', hit_d, m('MAXIMUM', length.outputs['Length'], 1e-6)), 0.8))
        b.feed(trim.inputs['End'], 1.0)
        join_guide = b.node('GeometryNodeJoinGeometry', loc())
        b.feed(join_guide.inputs['Geometry'], trim.outputs['Curve'])
        b.feed(join_guide.inputs['Geometry'], mouth)
        branch = run_core(join_guide.outputs['Geometry'], sizes, s_prof)
        joined = b.node('GeometryNodeJoinGeometry', loc())
        b.feed(joined.inputs['Geometry'], holed)
        b.feed(joined.inputs['Geometry'], branch)
        weld = b.node('GeometryNodeMergeByDistance', loc())
        b.feed(weld.inputs['Geometry'], joined.outputs['Geometry'])
        b.feed(weld.inputs['Distance'], m('MULTIPLY', tile, 1e-5))
        ok = m('MULTIPLY', m('MULTIPLY', m('GREATER_THAN', points, 1.5), hit),
               m('MULTIPLY', m('MULTIPLY', m('GREATER_THAN', taken, 0.5), m('GREATER_THAN', n_mouth, 2.5)),
                 m('GREATER_THAN', flat_len, 1e-4)))
        current = pick(m('GREATER_THAN', ok, 0.5), weld.outputs['Geometry'], current)
    b.feed(go.inputs['Geometry'], _skin(b, gi, current, loc))


def apply_to_curve(context, curve, tile=None, tunnel=False, **values):
    """Put the Cave on a guide curve that holds a spine and a closed mouth spline (the Tunnel: two mouth splines)."""
    from . import live_curves
    mod = live_curves.attach_live_group(context, curve, make_group(tunnel), TUNNEL_GROUP if tunnel else GROUP,
                                        TUNNEL_ASSET_ID if tunnel else ASSET_ID, TUNNEL_KIND if tunnel else KIND,
                                        tile, values)
    return live_curves.finish_live_curve(context, curve, mod)


def mouth_spline(curve):
    """The closed spline of a cave guide (the opening), or None."""
    return next((s for s in curve.data.splines if s.use_cyclic_u), None)


def mouth_points(ob):
    """World positions of the opening the guide was started on."""
    sp = mouth_spline(ob)
    if sp is None:
        return []
    M = ob.matrix_world
    if sp.type == 'BEZIER':
        return [M @ p.co for p in sp.bezier_points]
    return [M @ Vector(p.co[:3]) for p in sp.points]


def before_join(ob, mesh):
    """World positions of the piece's open exit ring (its boundary vertices away from the mouth), or []
    for a closed chamber. Called by Bake and Join before the piece is joined."""
    tol = 0.05 * float(ob.get('ps1_piece_tile', 2.048))
    mouth = mouth_points(ob)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    M = ob.matrix_world
    out = []
    for v in bm.verts:
        if not v.is_boundary:
            continue
        p = M @ v.co
        if any((p - q).length <= tol for q in mouth):
            continue
        out.append(p)
    bm.free()
    return out


def after_join(context, target, exit_points, tile):
    """Mark the welded cave's open exits (the cave's and its branches') as ports, port_cave_n each, and leave them
    selected for Live Tunnel between Openings. Returns the group names joined by commas, or None when none was found."""
    from . import edit_faces as EF
    if not exit_points:
        return None
    from mathutils import kdtree
    me = target.data
    M = target.matrix_world
    tol = 0.05 * float(tile)
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.layers.deform.verify()            # before holding vertices: adding the layer invalidates them
    tree = kdtree.KDTree(len(bm.verts))
    bm.verts.ensure_lookup_table()
    for v in bm.verts:
        tree.insert(M @ v.co, v.index)
    tree.balance()
    found = set()
    for p in exit_points:
        co, i, dist = tree.find(p)
        if co is not None and dist <= tol:
            found.add(i)
    # one port per exit loop (a cave with open branches has several): the found vertices joined by open edges
    left = set(found)
    loops = []
    while left:
        seed = min(left)
        left.discard(seed)
        comp, stack = [seed], [seed]
        while stack:
            v = bm.verts[stack.pop()]
            for e in v.link_edges:
                if not e.is_boundary:
                    continue
                w = e.other_vert(v).index
                if w in left:
                    left.discard(w)
                    comp.append(w)
                    stack.append(w)
        if len(comp) >= 3:
            loops.append(sorted(comp))
    if not loops:
        bm.free()
        return None
    names = []
    k = 1 + sum(1 for g in target.vertex_groups if g.name.startswith('port_cave_'))
    for comp in loops:
        names.append(f'port_cave_{k}')
        EF.add_port(target, bm, [bm.verts[i] for i in comp], names[-1])
        k += 1
    verts = [bm.verts[i] for comp in loops for i in comp]
    name = ', '.join(names)
    for v in bm.verts:
        v.select = False
    for e in bm.edges:
        e.select = False
    for fc in bm.faces:
        fc.select = False
    for v in verts:
        v.select = True
    for e in bm.edges:
        if e.verts[0].select and e.verts[1].select and e.is_boundary:
            e.select = True
    bm.to_mesh(me)
    bm.free()
    me.update()
    return name


# ---------------------------------------------------------------------------
# The operator
# ---------------------------------------------------------------------------

def _fit_in_rock(bm, M, p0, ax, right, t, w0, h0, throat, width, height, length, margin=0.5):
    """(width, height, length, notes): the cave's sizes shrunk, where needed, to stay `margin` tiles inside the
    land the opening is cut in, measured with rays from the guide's line through the mesh: up to the ground above,
    out to each side at mid-height, and along the guide to the land's far side. Never below the opening's own size;
    a mesh with nothing there (an open-backed wall) sets no limit."""
    from mathutils.bvhtree import BVHTree
    bm.verts.index_update()
    tree = BVHTree.FromPolygons([M @ v.co for v in bm.verts], [[v.index for v in f.verts] for f in bm.faces])
    notes = []

    def room(origin, direction, reach):
        hit = tree.ray_cast(origin, direction, reach)
        return (hit[3] / t) if hit[0] is not None else None

    far = (throat + length + 2.0) * t
    ahead = room(p0 + UP * (0.25 * t), ax, far)
    if ahead is not None and ahead - margin < throat + length:
        fit_len = max(1.0, ahead - margin - throat)
        if fit_len < length - 1e-6:
            notes.append(f'Length {fit_len:.2f} (the far side is {ahead:.2f} tiles in)')
            length = fit_len
    stations = [throat + length * k / 6 for k in range(7)]
    up_room = side_room = None
    for s in stations:
        q = p0 + ax * (s * t)
        u = room(q + UP * (0.05 * t), UP, 200.0 * t)
        if u is not None:
            u += 0.05                                   # from the floor, not from the ray's start
            up_room = u if up_room is None else min(up_room, u)
        mid = q + UP * (min(height, u or height) * 0.5 * t)
        for sign in (1.0, -1.0):
            d = room(mid, right * sign, 200.0 * t)
            if d is not None:
                side_room = d if side_room is None else min(side_room, d)
    if up_room is not None and height > up_room - margin:
        fit_h = max(h0 / t, up_room - margin)
        if fit_h < height - 1e-6:
            notes.append(f'Height {fit_h:.2f} (the ground above is {up_room:.2f} tiles up)')
            height = fit_h
    if side_room is not None and width / 2 > side_room - margin:
        fit_w = max(w0 / t, 2 * (side_room - margin))
        if fit_w < width - 1e-6:
            notes.append(f'Width {fit_w:.2f} (the land\'s side is {side_room:.2f} tiles out)')
            width = fit_w
    return width, height, length, notes


# Even a quarter-tile post can wrap the opening back through the first ring.
# Skip the evaluated audit only for effectively planar outlines.
FLAT_OPENING = 1.e-4


def outline_depth(points, front):
    """How far (world units) an opening's outline (world `points`) stands off the plane it spans (Newell's normal;
    `front` if it spans none). A wall's opening, leaning or gently curved, is near 0; faces round a corner, or wall
    faces with the floor or the wall's top, are not."""
    c = sum(points, Vector()) / len(points)
    # the plane of the outline itself, not the faces' facing: a hole's loop at a wall's foot borders floor faces too
    plane = Vector()
    for a, b in zip(points, points[1:] + points[:1]):
        plane += (a - c).cross(b - c)
    plane = plane.normalized() if plane.length > 1e-9 else front
    off = [(p - c).dot(plane) for p in points]
    return max(off) - min(off)


def uneven_mouth_note(context, guide, deep, t):
    """The refusal when an opening out of one plane leaves the cave with faults: its flat rings, from the mouth in,
    cross an outline round a corner or over a wall's top. '' when the opening is flat enough or the cave is clean
    (a cave on a round shaft, or round some corners, can be), so it is built."""
    if deep / t <= FLAT_OPENING:
        return ''
    from . import edit_common as EC, mesh_workshop
    faults = mesh_workshop.piece_faults(context, guide)
    if not faults:
        return ''
    return (f'The opening bends {deep/t:.3g} tiles out of plane and would leave {EC.fault_words(faults)}. '
            'Select one side of the wall. Leave out the top, floor and faces around the corner. '
            'The original mesh and selection are restored.')


def _refuse_unless_wall(front):
    if Vector((front.x, front.y, 0.0)).length < 0.3:
        raise E.Refuse('That opening faces up or down (a pit or a skylight). Live Cave from Opening grows '
                       'sideways from openings in walls; Live Drop Cave from Ground makes a hole down into a cave')


def _rock_shoulders(bm, matrix, tile):
    """Keep a triangle of the cliff in each upper corner. Reuse its UV and colour loops."""
    faces = E.selected_faces(bm)
    nope = ('Rock Shoulders needs a rectangular patch of wall quads at least three across and two high. '
            'Select wall faces with a level top or turn Rock Shoulders off to use the existing rim')
    loops = E.region_boundary_loops(faces) if faces else []
    if len(loops) != 1 or any(len(f.verts) != 4 for f in faces):
        raise E.Refuse(nope)
    rim = loops[0][0]
    z = {v: (matrix @ v.co).z for v in rim}
    eps = tile * .001
    top, bottom = max(z.values()), min(z.values())
    high = {v for v in rim if z[v] >= top - eps}
    if len(high) < 4:
        raise E.Refuse(nope)
    cuts = []
    for i, v in enumerate(rim):
        if v not in high:
            continue
        a, b = rim[i - 1], rim[(i + 1) % len(rim)]
        if a in high and b in high:
            continue
        side, across = (a, b) if b in high else (b, a)
        shared = [f for f in v.link_faces if f in faces and side in f.verts and across in f.verts]
        if (side in high or across not in high or z[side] <= bottom + eps or len(shared) != 1
                or bm.edges.get((a, b)) is not None):
            raise E.Refuse(nope)
        cuts.append((shared[0], a, b, v))
    if len(cuts) != 2 or cuts[0][0] == cuts[1][0]:
        raise E.Refuse(nope)
    for face, a, b, corner in cuts:
        try:
            other, _edge = bmesh.utils.face_split(face, a, b)
        except (ValueError, RuntimeError) as exc:
            raise E.Refuse(nope) from exc
        if other is None:
            raise E.Refuse(nope)
        for triangle in (face, other):
            triangle.select = corner not in triangle.verts
    E.refresh_bmesh(bm)


class PS1_OT_live_cave_from_opening(bpy.types.Operator):
    """Grow a live cave from a hole rim, selected wall faces or the 3D cursor on a wall.
With no selection, Opening Width and Height pick whole wall faces by their centres. When no face centre fits,
the face at the cursor is opened. Tab edits the guide, and Bake and Join welds it onto the opening"""
    bl_idname = 'ps1.live_cave_from_opening'
    bl_label = 'Live Cave from Opening'
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name='Preset', items=_preset_items(CAVE_PRESETS), default='DEFAULT',
                         update=_preset_update(CAVE_PRESETS),
                         description='Starting values measured from the original levels (sizes in tiles; the cave '
                                     "keeps the opening's own shape); every one stays a setting below or a live input")

    width: FloatProperty(name='Width (tiles)', default=6.0, min=0.5, max=MAX_SIZE,
                         description='Widest the chamber gets (never narrower than the opening)')
    height: FloatProperty(name='Height (tiles)', default=4.0, min=0.5, max=MAX_SIZE,
                          description='Tallest the chamber gets, floor to vault (never lower than the opening)')
    length: FloatProperty(name='Length (tiles)', default=7.0, min=1.0, max=float(MAX_RINGS - 100),
                          description='How far the guide leads in from the opening to start with (G moves its end). '
                                      f'At most {MAX_RINGS - 100}: with the Throat, the cave has up to {MAX_RINGS} '
                                      'rings')
    throat: FloatProperty(name='Throat (tiles)', default=1.0, min=0.0, max=100.0,
                          description="How far the opening's own shape carries in before the chamber opens out")
    closed: BoolProperty(name='Closed End', default=True,
                         description='A rounded end: a chamber. Off: an open exit for Live Tunnel between Openings')
    rock_shoulders: BoolProperty(name='Rock Shoulders', default=False, options={'SKIP_SAVE'},
                                 description='Keep an angled stone corner on each side of the lintel. Select '
                                             'a patch of wall quads at least three wide and two high')
    flip: BoolProperty(name='Grow the Other Way', default=False,
                       description="The cave grows away from the wall's front; flip it if it comes out the wrong side")
    fit: BoolProperty(name='Fit Inside the Rock', default=True,
                      description='Keep the chamber, and how far the guide leads in, half a tile inside the land around '
                                  'it (the ground above, the sides, the far side), so the cave does not come out '
                                  'through it. Off: the sizes as set')
    opening_width: FloatProperty(name='Opening Width (tiles)', default=2.0, min=0.5, max=50.0,
                                 description='With nothing selected: how wide an opening to cut in the wall at the 3D '
                                             'cursor (whole wall faces whose middles lie inside; when none does, '
                                             'the wall face under the cursor is opened, and the report says so)')
    opening_height: FloatProperty(name='Opening Height (tiles)', default=2.5, min=0.5, max=50.0,
                                  description='With no selection, the height of the window used to pick whole wall faces. '
                                              'The window starts at a nearby floor when the tool finds one')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.edit_only
    def execute(self, context):
        from .build_session import BuildSession
        from .edit_cave import _start_param, cave_profile, find_opening, nothing_selected, select_wall_at_cursor
        from .geometry import signed_area as _area2
        from .live_from_edges import ATTACH, _start_guide
        api = core()
        inputs, round_top, flat, lean = preset_values(self, CAVE_PRESETS)
        src = context.edit_object
        ob, bm = E.begin(context)
        snap = bm.copy()
        try:
            t = E.tile_of(context, ob)
            M = ob.matrix_world
            at_cursor = nothing_selected(bm)
            bigger = None
            if at_cursor:
                _n, bigger = select_wall_at_cursor(bm, M, context.scene.cursor.location.copy(), t,
                                                   self.opening_width, self.opening_height)
            if self.rock_shoulders:
                _rock_shoulders(bm, M, t)
            loop, front = find_opening(bm, M, t, check_facing=_refuse_unless_wall)
            ax = Vector((-front.x, -front.y, 0.0))
            _refuse_unless_wall(front)
            ax.normalize()
            if self.flip:
                ax = -ax
            W0 = [M @ v.co for v in loop]
            deep = outline_depth(W0, front)
            c = sum(W0, Vector()) / len(W0)
            right = ax.cross(UP).normalized()
            zfloor = min(p.z for p in W0)
            X = [(p - c).dot(right) for p in W0]
            Y = [p.z - zfloor for p in W0]
            xc = (max(X) + min(X)) / 2
            w0 = max(1e-3, max(X) - min(X))
            h0 = max(1e-3, max(Y) - min(Y))
            L2 = [Vector((x - xc, y)) for x, y in zip(X, Y)]
            if _area2(L2) < 0:                                # rings run counter-clockwise looking in
                W0 = list(reversed(W0))
                L2 = list(reversed(L2))
            p0 = Vector((c.x, c.y, zfloor)) + right * xc
            width, height, length = self.width, self.height, self.length
            fitted = []
            if self.fit:
                width, height, length, fitted = _fit_in_rock(bm, M, p0, ax, right, t, w0, h0, self.throat,
                                                             width, height, length)
            Wd, Hd = max(width * t, w0), max(height * t, h0)
            q0 = Vector((L2[0].x / w0, L2[0].y / h0))
            norm_prof = [Vector((p.x / Wd, p.y / Hd)) for p in cave_profile(Wd, Hd, round_top, flat=flat, lean=lean)]
            s_prof = _start_param(norm_prof, q0)
            E.finish(ob, bm, select=[])                       # the opening is cut; nothing is left selected
        except E.Refuse as exc:
            E.restore(ob, snap)
            snap.free()
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        bpy.ops.object.mode_set(mode='OBJECT')
        try:
            with BuildSession(context) as session:
                total = (self.throat + length) * t
                guide = _start_guide(context, src, src.name + ' Cave', p0, p0 + ax * total, ax)
                mouth = guide.data.splines.new('POLY')
                mouth.points.add(len(W0) - 1)
                mouth.use_cyclic_u = True
                for pt, co in zip(mouth.points, W0):
                    q = co - p0
                    pt.co = (q.x, q.y, q.z, 1.0)
                # a preset's own Throat (the Passage's) is the group's; the setting is how far the guide leads in
                apply_to_curve(context, guide, tile=t, **{
                    'Throat (tiles)': self.throat, **inputs,
                    'Width (tiles)': width, 'Height (tiles)': height,
                    'Closed End': self.closed, 'Profile Start': float(s_prof)})
                guide['ps1_cave_preset'] = self.preset
                guide[ATTACH] = src
                guide['ps1_piece_tile'] = t
                guide.update_tag(refresh={'DATA'})            # the settings reach the next evaluation, scripted or not
                note = uneven_mouth_note(context, guide, deep, t)
                if note:
                    raise E.Refuse(note)
                session.commit()
        except (E.Refuse, ValueError, RuntimeError, OSError) as exc:
            # the objects are gone; put the opening's faces back and return to editing
            api._activate(context, src)
            bpy.ops.object.mode_set(mode='EDIT')
            E.restore(src, snap)
            snap.free()
            self.report({'WARNING' if isinstance(exc, E.Refuse) else 'ERROR'}, str(exc))
            return {'CANCELLED'}
        snap.free()
        try:
            E.record(src, 'live_cave_from_opening', self)     # once it is built: a refusal leaves no record
        except Exception:                                     # the edit history is a convenience only
            pass
        fit_note = (' Fitted inside the rock: ' + ', '.join(fitted) + '.') if fitted else ''
        if bigger is not None:
            # no whole wall face fitted the asked opening: the one under the cursor was opened instead
            fit_note += (f' No whole wall face fits a {self.opening_width:g} x {self.opening_height:g} tile opening '
                         f'here, so the wall face under the cursor was opened ({bigger[0] / t:.2g} x '
                         f'{bigger[1] / t:.2g} tiles); select smaller faces, or cut the wall first, for a smaller one.')
        self.report({'WARNING'} if bigger is not None else {'INFO'},
                    f'{guide.name}: {len(W0)} vertices round the opening, {w0 / t:.2f} by {h0 / t:.2f} tiles.'
                              f'{fit_note} Tab edits the guide (E extends it, Alt+S sizes the cave at a point); Bake and '
                              f'Join welds it into {src.name}')
        return {'FINISHED'}


class PS1_OT_live_cave_point_size(bpy.types.Operator):
    """Set the cave's width and height at the selected guide points, in tiles, as it is built there. A guide point's
size is its radius (Alt+S) and its width on top its Tilt (Ctrl+T widens or narrows it), so a cave can be wide and
low in one place and narrow and tall in another; the points' arrows in Edit Mode drag the same sizes"""
    bl_idname = 'ps1.live_cave_point_size'
    bl_label = 'Point Width / Height'
    bl_options = {'REGISTER', 'UNDO'}

    width: FloatProperty(name='Width (tiles)', default=6.0, min=0.25, max=200.0,
                         description='The width of the cave at the selected points')
    height: FloatProperty(name='Height (tiles)', default=4.0, min=0.25, max=200.0,
                          description='The height of the cave at the selected points')
    reset: BoolProperty(name='Reset', default=False, options={'SKIP_SAVE'},
                        description="Give the selected points the cave's own size again (radius 1, no Tilt)")

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None or ob.type != 'CURVE' or ob.get('ps1_live_asset') not in (ASSET_ID, TUNNEL_ASSET_ID):
            cls.poll_message_set('Select a Live Cave or Live Tunnel guide, press Tab, then select the guide points to size')
            return False
        if ob.mode != 'EDIT':
            cls.poll_message_set('Works in Edit Mode: press Tab on the guide, then select the guide points to size')
            return False
        return True

    def _measured(self, context, ob):
        from . import live_handles as LH
        coords = LH.evaluated_coords(ob, context.evaluated_depsgraph_get())
        out = {}
        for si, pi in LH.guide_point_targets(ob):
            m = LH.measure_point(ob, coords, si, pi)
            if m is not None and m['left_ext'] + m['right_ext'] > 1e-6 and m['top'] - m['floor'] > 1e-6:
                out[(si, pi)] = ((m['left_ext'] + m['right_ext']) / m['tile'], (m['top'] - m['floor']) / m['tile'])
        return out

    def invoke(self, context, event):
        from . import live_handles as LH
        ob = context.active_object
        if self.reset:
            return self.execute(context)
        if not LH.guide_point_targets(ob):
            return self.execute(context)                  # it says what to select
        sizes = self._measured(context, ob)
        if sizes:
            self.width, self.height = (round(v * 4.0) / 4.0 for v in next(iter(sizes.values())))
        return context.window_manager.invoke_props_dialog(self, width=320)

    def execute(self, context):
        from . import live_handles as LH
        ob = context.active_object
        targets = LH.guide_point_targets(ob)
        if not targets:
            self.report({'WARNING'}, "No guide point is selected. Select the points to size (not the first: it sits on "
                                     "the opening; nor the closed spline round it)")
            return {'CANCELLED'}
        if self.reset:
            for si, pi in targets:
                bp = ob.data.splines[si].bezier_points[pi]
                bp.radius, bp.tilt = 1.0, 0.0
            ob.data.update_tag()
            ob.update_tag(refresh={'DATA'})
            self.report({'INFO'}, f"{len(targets)} guide point(s) back to the cave's own size")
            return {'FINISHED'}
        done = 0
        for _round in range(6):
            # the cave at a point is read between the rings either side of it, whose sizes the point's own only partly
            # sets (they also lean toward the neighbouring points'), so a few rounds settle it
            measured = self._measured(context, ob)
            done = max(done, len(measured))
            if all(abs(w / self.width - 1.0) < 0.005 and abs(h / self.height - 1.0) < 0.005 for w, h in measured.values()):
                break
            for key, (w, h) in measured.items():
                LH.scale_points(ob, LH.point_sizes(ob, [key]), 'height', self.height / h)
                LH.scale_points(ob, LH.point_sizes(ob, [key]), 'width', self.width / w)
        if not done:
            self.report({'WARNING'}, 'The cave could not be measured at the selected points (is its preview off while '
                                     'editing?). Turn on While Editing in its controls and try again')
            return {'CANCELLED'}
        self.report({'INFO'}, f'{done} guide point(s): {self.width:g} wide, {self.height:g} high')
        return {'FINISHED'}


class PS1_OT_live_cave_branch(bpy.types.Operator):
    """Add a side branch to the active Live Cave: a new open spline on its guide that leaves the cave sideways at a
point along it. The cave's wall is opened where the spline meets it and the branch grows from that hole, live: Tab
and G aim or bend it (E extends it), the Branches panel sizes every branch, and Bake and Join welds it all in"""
    bl_idname = 'ps1.live_cave_branch'
    bl_label = 'Add Cave Branch'
    bl_options = {'REGISTER', 'UNDO'}

    at: FloatProperty(name='Along the Cave', default=0.6, min=0.0, max=1.0, subtype='FACTOR',
                      description='Where along the cave the branch leaves it (0 the opening, 1 the far end)')
    side: EnumProperty(name='Side', items=[('LEFT', 'Left', 'Leave the cave to the left, looking in'),
                                           ('RIGHT', 'Right', 'Leave the cave to the right, looking in')],
                       default='LEFT')
    length: FloatProperty(name='Length (tiles)', default=6.0, min=1.0, max=500.0,
                          description="How far the branch's guide reaches past the cave's wall to start with")
    turn: FloatProperty(name='Angle (degrees)', default=0.0, min=-80.0, max=80.0,
                        description='0: straight out of the side. Turn it forward (+) or back (-) along the cave')

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode (Tab out of Edit Mode) on a Live Cave guide')
            return False
        if ob is None or ob.type != 'CURVE' or ob.get('ps1_live_asset') != ASSET_ID:
            cls.poll_message_set('Select a Live Cave guide (the curve Live Cave from Opening made)')
            return False
        return True

    def execute(self, context):
        from . import live_handles as LH
        ob = context.active_object
        mod = next((md for md in ob.modifiers if md.type == 'NODES' and md.node_group is not None
                    and md.node_group.get(MARKER)), None)
        if mod is None:
            self.report({'WARNING'}, 'This guide has lost its Live Cave modifier, so there is no cave to branch. Undo (Ctrl+Z) to '
                                     'bring it back, or start a new cave with Live Cave from Opening')
            return {'CANCELLED'}
        api = core()

        def value(name, default):
            ident = api._iface_identifier(mod.node_group, name)
            return default if ident is None else api.gn_get(mod, ident, default)
        if api._iface_identifier(mod.node_group, 'Branch Opening Height (tiles)') is None:
            self.report({'WARNING'}, 'This cave was made before branches: open the file again with this add-on so it '
                                     'refreshes, then add the branch')
            return {'CANCELLED'}
        branches = sum(1 for sp in ob.data.splines if not sp.use_cyclic_u) - 1
        if branches >= MAX_BRANCHES:
            self.report({'WARNING'}, f'A cave takes {MAX_BRANCHES} branches; start another cave from a branch\'s open '
                                     'exit instead (Branch Closed End off, Bake and Join, then Live Cave from Opening)')
            return {'CANCELLED'}
        t = float(ob.get('ps1_piece_tile', api.tile_size(context)))
        pts, _radii = LH._guide(ob)
        if len(pts) < 2:
            self.report({'WARNING'}, 'The cave guide has fewer than two points, so there is no length to branch from. Tab, then E '
                                     'extends the guide')
            return {'CANCELLED'}
        L = LH._length(pts)
        p, tan = LH._at(pts, self.at * L)
        tan = Vector((tan.x, tan.y, 0.0))
        if tan.length < 1e-6:
            self.report({'WARNING'}, 'The cave runs straight up or down there; set Along the Cave to another point')
            return {'CANCELLED'}
        tan.normalize()
        right = tan.cross(UP).normalized()
        out = -right if self.side == 'LEFT' else right
        a = math.radians(self.turn)
        out = (out * math.cos(a) + tan * math.sin(a)).normalized()
        mouth = mouth_spline(ob)
        floor = 0.0
        if mouth is not None:
            zs = [pt.co[2] for pt in (mouth.bezier_points if mouth.type == 'BEZIER' else mouth.points)]
            floor = min(zs) - pts[0].z if zs else 0.0
        oh = value('Branch Opening Height (tiles)', 2.5) * t
        start = p + UP * (floor + oh * 0.5)
        half = 0.5 * max(value('Width (tiles)', 6.0) * t, t)
        end = start + out * (half + self.length * t)
        sp = ob.data.splines.new('BEZIER')
        sp.bezier_points.add(1)
        hand = (end - start).length / 3.0
        for bp, co in zip(sp.bezier_points, (start, end)):
            bp.handle_left_type = bp.handle_right_type = 'ALIGNED'
            bp.co = co
            bp.handle_left = co - out * hand
            bp.handle_right = co + out * hand
        sp.resolution_u = 12
        ob.data.update_tag()
        ob.update_tag(refresh={'DATA'})
        self.report({'INFO'}, f'Branch {branches + 1} of {MAX_BRANCHES} on {ob.name}. Tab, then G on its far point aims '
                              'it (E extends it); the Branches panel sizes every branch')
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Live Tunnel between Openings
# ---------------------------------------------------------------------------

def _face_components(faces):
    """The edge-connected patches among `faces`."""
    left = set(faces)
    out = []
    while left:
        seed = left.pop()
        comp, stack = {seed}, [seed]
        while stack:
            f = stack.pop()
            for e in f.edges:
                for g in e.link_faces:
                    if g in left:
                        left.discard(g)
                        comp.add(g)
                        stack.append(g)
        out.append(comp)
    return out


def _into_rock(loop, M, other_centre):
    """Which way the tunnel leaves this opening: behind the wall round a hole (the wall's faces mostly face one
    way), or on away from the faces at a tube's open end (a cave's exit ring)."""
    from . import edit_faces as EF
    m3 = E.normal_matrix(M)
    n = len(loop)
    normal, area = Vector(), 0.0
    for i in range(n):
        e = E.edge_between(loop[i], loop[(i + 1) % n])
        if e is None or len(e.link_faces) != 1:
            raise E.Refuse('Those edges have faces on both sides, so there is no opening there yet. Select the faces '
                           'inside each outline instead and they will be opened')
        f = e.link_faces[0]
        # World area vectors share a determinant factor. It cancels in this
        # comparison when both the vote and its total use the transformed areas.
        vote = (m3 @ f.normal) * f.calc_area()
        normal += vote
        area += vote.length
    if area > 0 and normal.length > 0.5 * area:
        return -normal.normalized()
    return EF._loop_dir(loop, M, other_centre)


def _two_openings(bm, M, t):
    """[(loop verts, direction into the rock)] for the two selected openings. Selected wall faces are opened
    first, one patch per opening."""
    faces = E.selected_faces(bm)
    if faces:
        from .edit_cave import find_opening
        patches = _face_components(faces)
        if len(patches) != 2:
            raise E.Refuse(f'Select two patches of wall faces, one at each opening (this selection has '
                           f'{len(patches)}), or the edge loops round two holes')
        out = []
        for patch in patches:
            for f in bm.faces:
                f.select_set(False)
            for f in patch:
                if f.is_valid:
                    f.select_set(True)
            loop, front = find_opening(bm, M, t)
            out.append((loop, -front))
        return out
    try:
        chains = E.selected_chains(bm, M, ignore_region_inside=False)
    except ValueError as exc:
        raise E.Refuse(str(exc))
    loops = [c[0] for c in chains if c[1]]
    if len(loops) != 2 or len(chains) != 2:
        raise E.Refuse('Select two closed edge loops round openings (holes, or a cave\'s open exit), or two '
                       'patches of wall faces to open')
    if set(loops[0]) & set(loops[1]):
        raise E.Refuse('The two openings share a vertex; select two separate openings')
    centres = [sum((M @ v.co for v in lp), Vector()) / len(lp) for lp in loops]
    return [(loops[0], _into_rock(loops[0], M, centres[1])), (loops[1], _into_rock(loops[1], M, centres[0]))]


def _opening_frame(loop, M, travel):
    """(world points counter-clockwise looking along `travel`, their 2D shape (x across from the middle, y up
    from the floor), width, height, floor centre) of an opening the tunnel passes through going `travel`."""
    from .geometry import signed_area as _area2
    W = [M @ v.co for v in loop]
    c = sum(W, Vector()) / len(W)
    right = travel.cross(UP).normalized()
    zfloor = min(p.z for p in W)
    X = [(p - c).dot(right) for p in W]
    xc = (max(X) + min(X)) / 2
    shape = [Vector((x - xc, p.z - zfloor)) for x, p in zip(X, W)]
    if _area2(shape) < 0:
        W.reverse()
        shape.reverse()
    w0 = max(1e-3, max(q.x for q in shape) - min(q.x for q in shape))
    h0 = max(1e-3, max(q.y for q in shape) - min(q.y for q in shape))
    return W, shape, w0, h0, Vector((c.x, c.y, zfloor)) + right * xc


def _arc_sample(points, fraction):
    n = len(points)
    cum = [0.0]
    for i in range(n):
        cum.append(cum[-1] + (points[(i + 1) % n] - points[i]).length)
    total = cum[-1] or 1.0
    s = (fraction % 1.0) * total
    for i in range(n):
        if cum[i + 1] >= s:
            seg = cum[i + 1] - cum[i]
            f = 0.0 if seg <= 1e-12 else (s - cum[i]) / seg
            return points[i].lerp(points[(i + 1) % n], f)
    return points[0]


def _align(shape_a, wa, ha, shape_b, wb, hb):
    """The vertex of B to start from so it runs round with A (both normalised to their own size)."""
    qa = [Vector((q.x / wa, q.y / ha)) for q in shape_a]
    qb = [Vector((q.x / wb, q.y / hb)) for q in shape_b]
    samples = [_arc_sample(qa, k / 32) for k in range(32)]
    best = None
    for r in range(len(qb)):
        rot = qb[r:] + qb[:r]
        cost = sum((a - _arc_sample(rot, k / 32)).length for k, a in enumerate(samples))
        if best is None or cost < best[0]:
            best = (cost, r)
    return best[1]


class PS1_OT_live_tunnel_between(bpy.types.Operator):
    """Join two openings with a live tunnel: select the edge loops round two holes (or a cave's open exit and a
hole), or two patches of wall faces (they are opened first). A guide runs from one opening's floor to the other's,
leaving each straight into the rock, and the first opening's shape blends into the second's. Tab edits the guide
(G, E, Alt+S sizes it at a point); Width and Height swell the middle into a chamber. Bake and Join welds both ends
onto the openings' own vertices"""
    bl_idname = 'ps1.live_tunnel_between'
    bl_label = 'Live Tunnel between Openings'
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name='Preset', items=_preset_items(TUNNEL_PRESETS), default='DEFAULT',
                         update=_preset_update(TUNNEL_PRESETS),
                         description='A section measured from the original levels for the middle (sizes in tiles; '
                                     "the ends keep the openings' own shapes); every value stays a setting below or a "
                                     'live input')

    bend: FloatProperty(name='Straight On', default=1.0, min=0.0, max=3.0,
                        description='How far the tunnel carries straight on from each opening before it turns, as a '
                                    'share of the distance between them')
    width: FloatProperty(name='Width (tiles)', default=0.0, min=0.0, max=MAX_SIZE,
                         description="Widest the middle gets. 0: the openings' own width, a plain passage")
    height: FloatProperty(name='Height (tiles)', default=0.0, min=0.0, max=MAX_SIZE,
                          description="Tallest the middle gets. 0: the openings' own height")

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.edit_only
    def execute(self, context):
        from .build_session import BuildSession
        from .edit_cave import _start_param, cave_profile
        from .live_from_edges import ATTACH
        api = core()
        inputs, round_top, flat, lean = preset_values(self, TUNNEL_PRESETS)
        src = context.edit_object
        ob, bm = E.begin(context)
        snap = bm.copy()
        try:
            t = E.tile_of(context, ob)
            M = ob.matrix_world
            (loop_a, into_a), (loop_b, into_b) = _two_openings(bm, M, t)
            travel_a = Vector((into_a.x, into_a.y, 0.0))
            travel_b = Vector((-into_b.x, -into_b.y, 0.0))
            if travel_a.length < 0.3 or travel_b.length < 0.3:
                raise E.Refuse('An opening faces up or down (a pit or a skylight). Live Tunnel between Openings '
                               'joins openings in walls')
            travel_a.normalize()
            travel_b.normalize()
            Wa, shape_a, wa, ha, p0 = _opening_frame(loop_a, M, travel_a)
            Wb, shape_b, wb, hb, p3 = _opening_frame(loop_b, M, travel_b)
            if (p3 - p0).length < 0.5 * t:
                raise E.Refuse('The two openings are on top of each other; select openings apart')
            na, nb = len(Wa), len(Wb)
            lcm = na * nb // math.gcd(na, nb)
            if lcm > TUNNEL_MAX_ROUND:
                raise E.Refuse(f'The openings have {na} and {nb} vertices: rings meeting both vertex for vertex would '
                               f'need {lcm} points. Give one opening a vertex more or less (Cut at Tile Line or '
                               f'Subdivide on its edge) so the counts share a factor (8 and 12, 10 and 10)')
            r = _align(shape_a, wa, ha, shape_b, wb, hb)
            Wb = Wb[r:] + Wb[:r]
            Wd, Hd = max(self.width * t, wa, wb), max(self.height * t, ha, hb)
            q0 = Vector((shape_a[0].x / wa, shape_a[0].y / ha))
            norm_prof = [Vector((q.x / Wd, q.y / Hd)) for q in cave_profile(Wd, Hd, round_top, flat=flat, lean=lean)]
            s_prof = _start_param(norm_prof, q0)
            E.finish(ob, bm, select=[])
        except E.Refuse as exc:
            E.restore(ob, snap)
            snap.free()
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        try:
            E.record(ob, 'live_tunnel_between', self)
        except Exception:                                     # the edit history is a convenience only
            pass
        bpy.ops.object.mode_set(mode='OBJECT')
        try:
            with BuildSession(context) as session:
                data = bpy.data.curves.new(src.name + ' Tunnel', 'CURVE')
                data.dimensions = '3D'
                spine = data.splines.new('BEZIER')
                spine.bezier_points.add(1)
                hand = max((p3 - p0).length, 1e-3 * t) * self.bend / 3.0
                a, c = spine.bezier_points
                for pt in (a, c):
                    pt.handle_left_type = pt.handle_right_type = 'ALIGNED'
                a.co, c.co = Vector(), p3 - p0
                a.handle_right, a.handle_left = travel_a * hand, -travel_a * hand
                c.handle_left, c.handle_right = c.co - travel_b * hand, c.co + travel_b * hand
                for W in (Wa, Wb):
                    mouth = data.splines.new('POLY')
                    mouth.points.add(len(W) - 1)
                    mouth.use_cyclic_u = True
                    for pt, co in zip(mouth.points, W):
                        q = co - p0
                        pt.co = (q.x, q.y, q.z, 1.0)
                guide = bpy.data.objects.new(src.name + ' Tunnel', data)
                for coll in src.users_collection:
                    coll.objects.link(guide)
                if not guide.users_collection:
                    api._link(context, guide)
                guide.matrix_world = Matrix.Translation(p0)
                for o in context.selected_objects:
                    o.select_set(False)
                api._activate(context, guide)
                apply_to_curve(context, guide, tile=t, tunnel=True, **{
                    **inputs, 'Width (tiles)': self.width, 'Height (tiles)': self.height, 'Profile Start': float(s_prof)})
                guide['ps1_cave_preset'] = self.preset
                guide[ATTACH] = src
                guide['ps1_piece_tile'] = t
                guide.update_tag(refresh={'DATA'})
                session.commit()
        except (ValueError, RuntimeError, OSError) as exc:
            api._activate(context, src)
            bpy.ops.object.mode_set(mode='EDIT')
            E.restore(src, snap)
            snap.free()
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        snap.free()
        self.report({'INFO'}, f'{guide.name}: {(p3 - p0).length / t:.1f} tiles between openings of {na} and {nb} '
                              f'vertices. Tab edits the guide (Alt+S sizes it at a point); Bake and Join welds both '
                              f'ends into {src.name}')
        return {'FINISHED'}


def mouth_outline(w, h, t, round_top=0.6, flat=0.0, lean=0.0):
    """A free-standing cave's opening, (x across, y up) in world units from the middle of its floor, counter-clockwise
    looking in: a flat floor and a vaulted roof (edit_cave.cave_profile), about one point per tile round it so the
    rings start at the size the cave grows from. A squared (flat) or leaning section has its vault points spaced
    evenly along it (spaced by angle, a flat roof would be one long edge between points crowded into the corners)."""
    from .edit_cave import cave_profile
    floor_pts = max(2, 2 * int(round(w / t / 2.0)))
    if flat <= 0.0 and lean <= 0.0:
        arch_len = math.pi * 0.5 * (w + 2.0 * h) / t * 0.75           # roughly the vault's length, in tiles
        arch_pts = max(4, 2 * int(round(arch_len / 2.0)))
        return [Vector((p.x, p.y)) for p in cave_profile(w, h, round_top, floor_pts=floor_pts, arch_pts=arch_pts)]
    dense = cave_profile(w, h, round_top, floor_pts=2, arch_pts=240, flat=flat, lean=lean)
    # cave_profile runs from the middle of the floor: [(0, 0), the right corner, the vault..., the left corner]
    arch = dense[1:]
    cum = [0.0]
    for a, b in zip(arch, arch[1:]):
        cum.append(cum[-1] + (b - a).length)
    arch_pts = max(4, 2 * int(round(cum[-1] / t / 2.0)))
    even, j = [], 0
    for k in range(arch_pts + 1):
        target = cum[-1] * k / arch_pts
        while j < len(cum) - 2 and cum[j + 1] < target:
            j += 1
        span = cum[j + 1] - cum[j]
        f = 0.0 if span <= 0 else (target - cum[j]) / span
        even.append(arch[j].lerp(arch[j + 1], min(1.0, max(0.0, f))))
    floor = [Vector((-w / 2 + w * k / floor_pts, 0.0)) for k in range(floor_pts)]
    pts = floor[floor_pts // 2:] + even[:-1] + floor[:floor_pts // 2]
    return [Vector((p.x, p.y)) for p in pts]


SHAPES = [('STRAIGHT', 'Straight', 'A direct passage'),
          ('CURVED', 'Curved', 'A passage with an S-bend'),
          ('CLIMBING', 'Climbing', 'A passage rising as it goes in'),
          ('CHAMBER', 'Chamber', 'A passage opening into a wide chamber at its end'),
          ('BRANCH', 'Branch', 'A passage with a side branch')]


def _spine_points(shape, length, swing=1.0):
    """Guide points (x across, y along, z up) in tiles, with each point's size (radius) for the CHAMBER swell."""
    L = length
    if shape == 'CURVED':
        # A sharp starter S squeezes its inside width while leaving the height alone. Default and Castle Hall
        # start gently; measured level presets keep their authored starting bends.
        s = min(1.5, 0.15 * L) * swing
        return [((0, 0, 0), 1.0), ((s, L / 3, 0), 1.0), ((-s, 2 * L / 3, 0), 1.0), ((0, L, 0), 1.0)]
    if shape == 'CLIMBING':
        return [((0, 0, 0), 1.0), ((0, L / 2, L * 0.12), 1.0), ((0, L, L * 0.3), 1.0)]
    if shape == 'CHAMBER':
        return [((0, 0, 0), 0.6), ((0, L * 0.55, 0), 0.8), ((0, L, 0), 1.6)]
    return [((0, 0, 0), 1.0), ((0, L, 0), 1.0)]


def _cursor_heading(cursor):
    """The way a free-standing cave leads from the 3D cursor: a turn about the vertical only. The cursor's own
    rotation is the view's when it is set by a click (Orientation: View) or the surface's (Orientation: Surface), and
    a guide laid in that tilted frame climbed out of the ground while its mouth stayed upright: a sheared cave. The
    guide is laid level instead, leading away from the viewer (into the wall or slope the cursor was set on); a cursor
    set from above, or never turned, leads along its own Y."""
    R = cursor.matrix.to_3x3()
    z, y = R.col[2], R.col[1]
    d = Vector((-z.x, -z.y, 0.0)) if abs(z.z) < 0.9 else Vector((y.x, y.y, 0.0))
    if d.length < 1e-4:
        return Matrix.Identity(3)
    d.normalize()
    return Matrix.Rotation(math.atan2(-d.x, d.y), 3, 'Z')


def box_outline(w, h, t, split=True, lean=0.0):
    """A square doorway (or, with lean, a trapezoid: the roof that share narrower than the floor), (x across, y up)
    from the middle of its floor, counter-clockwise looking in from the bottom right corner, its corners exactly on
    the corners. split: a point every tile along each side (whole tiles, at least one), so every face is about a
    tile; off: the four corners alone."""
    nx = max(1, int(round(w / t))) if split else 1
    ny = max(1, int(round(h / t))) if split else 1

    def half(y):
        return w / 2 * (1.0 - lean * y / h)
    pts = [Vector((half(h * k / ny), h * k / ny)) for k in range(ny)]
    pts += [Vector((half(h) - 2 * half(h) * k / nx, h)) for k in range(nx)]
    pts += [Vector((-half(h - h * k / ny), h - h * k / ny)) for k in range(ny)]
    pts += [Vector((-w / 2 + w * k / nx, 0.0)) for k in range(nx)]
    return pts


# The shape of a free-standing cave's entrance: the closed spline of its guide, which is the cave's first ring. Add
# Live Cave starts with one, Entrance Shape (the piece's controls) puts another on a placed cave at the size it has,
# and the spline is still plain points afterwards (Tab, then G: any shape by hand).
ENTRANCES = (('ARCH', 'Arch', 'A flat floor, steep sides and a vaulted top'),
             ('ROUND', 'Round Arch', 'Upright at the floor and half-round over the top'),
             ('SQUARE', 'Square', 'A doorway with square corners'),
             ('TRAPEZOID', 'Trapezoid', 'Square corners, the walls leaning in to a roof narrower than the floor'),
             ('CRAG', 'Crag', 'A broad flat sill and uneven sloping shoulders under a short ridge'))
STRAIGHT_ENTRANCES = {'SQUARE', 'TRAPEZOID'}       # their points stand exactly on straight sides
TRAPEZOID_LEAN = 0.3


def entrance_outline(shape, w, h, t, split=True, round_top=0.6, flat=0.0, lean=0.0):
    """The entrance `shape` w x h, as mouth_outline gives an arch. An Arch takes the section's own vault (a preset's
    Round Vault, Flat Ceiling and Wall Lean), so a measured cave keeps the mouth it had."""
    if shape == 'CRAG':
        # A few firm changes of direction, even on a small entrance. Long edges alone need extra points.
        outline = [Vector((x * w, y * h)) for x, y in
                   ((.5, 0.), (.46, .62), (.21, .94), (-.13, 1.), (-.45, .70), (-.5, 0.))]
        pts = []
        for a, b in zip(outline, outline[1:] + outline[:1]):
            steps = max(1, round((b - a).length / t))
            pts.extend(a.lerp(b, i / steps) for i in range(steps))
        return pts
    if shape == 'SQUARE':
        return box_outline(w, h, t, split)
    if shape == 'TRAPEZOID':
        return box_outline(w, h, t, split, TRAPEZOID_LEAN)
    if shape == 'ROUND':
        return mouth_outline(w, h, t, 1.0)
    return mouth_outline(w, h, t, round_top, flat, lean)


def along_curve_problem(curve):
    """Why a Live Cave cannot be led along `curve`, or None: it follows one open spline, of a curve made here, that
    leads in sideways at its first point (_mouth_frame). Asked before anything changes: Make from Curve > Cave took
    the curve's generator off and hid its results, then refused."""
    opens = [s for s in curve.data.splines if not s.use_cyclic_u]
    if len(curve.data.splines) != 1 or not opens:
        return (f'The cave follows one open spline; {curve.name} has {len(curve.data.splines)} spline(s)'
                f'{"" if opens else ", none open"}. Separate the others (Edit Mode: L on a spline, then P > Selection) '
                'or open it (Alt+C)')
    if curve.library is not None:
        return 'This curve is linked from another file; make it local first'
    try:
        _mouth_frame(curve)
    except ValueError as exc:
        return str(exc)
    return None


def _mouth_frame(guide):
    """(p0, right, lead) in world space for a guide's entrance: the spine's first point, the way across the mouth and
    the spine's direction there. Raises ValueError as Add Live Cave does for a guide that starts straight up."""
    sp = next((x for x in guide.data.splines if not x.use_cyclic_u), None)
    if sp is None:
        raise ValueError('The guide has no open spline for the cave to follow')
    M = guide.matrix_world
    if sp.type == 'BEZIER':
        pts = [M @ q.co for q in sp.bezier_points]
        lead = (M @ sp.bezier_points[0].handle_right) - pts[0] if pts else Vector()
    else:
        pts = [M @ Vector(q.co[:3]) for q in sp.points]
        lead = Vector()
    if len(pts) < 2:
        raise ValueError('The curve has one point; extrude it (E in Edit Mode) so the cave has somewhere to go')
    if lead.length < 1e-6:
        lead = pts[1] - pts[0]
    ax = Vector((lead.x, lead.y, 0.0))
    # measured against the lead's own length, not a fixed 1e-6: a mirrored or rotated upright guide has rounding
    # noise far above that, and a guide all but upright folded the cave through itself
    if lead.length < 1e-6:
        raise ValueError("The guide's first two points are in the same place; move one, or delete it "
                         '(Edit Mode: select it, X)')
    if ax.length < 0.1 * lead.length:
        raise ValueError('The guide starts straight up or down (or all but); a cave mouth needs a guide '
                         'that leads in sideways at its first point, rising at most 10 for every 1 along. '
                         'Move its second point (or the first point\'s handle) out to the side')
    ax.normalize()
    return pts[0], ax.cross(UP).normalized(), lead


def _spline_rows(curve):
    """Every spline of a curve as plain data, to lay them out again in the same order (a spline's points can be
    added to but not taken away, and the Cave group tells the spine and the branches apart by their order)."""
    rows = []
    for sp in curve.splines:
        if sp.type == 'BEZIER':
            pts = [(q.co.copy(), q.handle_left.copy(), q.handle_right.copy(), q.handle_left_type,
                    q.handle_right_type, q.tilt, q.radius) for q in sp.bezier_points]
        elif sp.type == 'POLY':
            pts = [(tuple(q.co), q.tilt, q.radius) for q in sp.points]
        else:
            raise ValueError('The guide has a NURBS spline; an entrance shape needs Bezier and Poly splines only')
        rows.append((sp.type, sp.use_cyclic_u, pts))
    return rows


def _lay_splines(curve, rows):
    curve.splines.clear()
    for kind, cyclic, pts in rows:
        sp = curve.splines.new(kind)
        if kind == 'BEZIER':
            sp.bezier_points.add(len(pts) - 1)
            for q, (co, hl, hr, lt, rt, tilt, radius) in zip(sp.bezier_points, pts):
                q.co, q.handle_left_type, q.handle_right_type = co, 'FREE', 'FREE'
                q.handle_left, q.handle_right = hl, hr
                q.handle_left_type, q.handle_right_type = lt, rt
                q.tilt, q.radius = tilt, radius
        else:
            sp.points.add(len(pts) - 1)
            for q, (co, tilt, radius) in zip(sp.points, pts):
                q.co, q.tilt, q.radius = co, tilt, radius
        sp.use_cyclic_u = cyclic


def entrance_size(guide):
    """(width, height, middle across, floor height) of a free-standing cave's entrance as it stands, in world units,
    measured across and up from the guide's first point."""
    p0, right, _lead = _mouth_frame(guide)
    pts = mouth_points(guide)
    if len(pts) < 3:
        raise ValueError('The guide has no entrance (a closed spline of three points or more)')
    xs = [(q - p0).dot(right) for q in pts]
    zs = [q.z - p0.z for q in pts]
    return max(xs) - min(xs), max(zs) - min(zs), (max(xs) + min(xs)) / 2, min(zs)


def set_entrance(context, guide, shape, width=None, height=None, split=True):
    """Put an entrance shape on a free-standing cave: its closed spline is laid again as `shape`, at the size and
    place it has (or width x height, in tiles), upright across the guide's start. The spine and the branches are as
    they were, and Profile Start is set again so the chamber lines up with the new first vertex."""
    from .edit_cave import _start_param, cave_profile
    from . import live_node_assets
    api = core()
    if not guide.get('ps1_live_cave_free'):
        raise ValueError("This cave's entrance is an opening in the level's mesh, which is the mesh's to shape. "
                         'Entrance Shape is for a free-standing cave (Add Live Cave, Castle Corridor)')
    mod = live_node_assets.modifier(guide)
    if mod is None:
        raise ValueError('This is not a live cave')
    t = float(guide.get('ps1_piece_tile', 0.0)) or api.tile_size(context)

    def value(name, default):
        ident = api._iface_identifier(mod.node_group, name)
        return default if ident is None else api.gn_get(mod, ident)
    p0, right, _lead = _mouth_frame(guide)
    w0, h0, mid, floor = entrance_size(guide)
    if width is not None:
        w0 = width * t
    if height is not None:
        h0 = height * t
    if w0 < 1e-4 * t or h0 < 1e-4 * t:
        raise ValueError('The entrance has no width or no height as it stands (its points are in a line); give '
                         'Entrance Shape a Width and a Height')
    round_top, flat, lean = value('Round Vault', 0.6), value('Flat Ceiling', 0.0), value('Wall Lean', 0.0)
    L2 = entrance_outline(shape, w0, h0, t, split, round_top, flat, lean)
    origin = p0 + right * mid + UP * floor
    inv = guide.matrix_world.inverted_safe()
    rows = _spline_rows(guide.data)
    k = next(i for i, row in enumerate(rows) if row[1])
    rows[k] = ('POLY', True, [(tuple(inv @ (origin + right * q.x + UP * q.y)) + (1.0,), 0.0, 1.0) for q in L2])
    _lay_splines(guide.data, rows)
    Wd, Hd = max(value('Width (tiles)', 0.0) * t, w0), max(value('Height (tiles)', 0.0) * t, h0)
    norm = [Vector((q.x / Wd, q.y / Hd)) for q in cave_profile(Wd, Hd, round_top, flat=flat, lean=lean)]
    ident = api._iface_identifier(mod.node_group, 'Profile Start')
    if ident is not None:
        api.gn_set(mod, ident, float(_start_param(norm, Vector((L2[0].x / w0, L2[0].y / h0)))))
    guide['ps1_cave_entrance'] = shape
    guide.update_tag(refresh={'DATA'})
    return len(L2), w0 / t, h0 / t


class PS1_OT_live_cave_entrance(bpy.types.Operator):
    """Give a free-standing live cave another entrance shape: an arch, a round arch, a square doorway or a
trapezoid, at the size the entrance has now (or a Width and Height you set). The guide, the chamber and every other
setting stay. The entrance is still plain points afterwards: Tab, then G moves them into any shape by hand"""
    bl_idname = 'ps1.live_cave_entrance'
    bl_label = 'Entrance Shape'
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(name='Shape', items=ENTRANCES, default='SQUARE', description='The shape of the entrance')
    resize: BoolProperty(name='Set Size', default=False,
                         description='Give the entrance the Width and Height below. Off: the size it has now')
    width: FloatProperty(name='Width (tiles)', default=2.0, min=0.5, max=50.0, description='How wide the entrance is')
    height: FloatProperty(name='Height (tiles)', default=2.5, min=0.5, max=50.0,
                          description='How tall the entrance is, floor to top')
    split: BoolProperty(name='Tile-Sized Faces', default=True,
                        description='Square and Trapezoid: a point every tile along each side. Off: the four '
                                    'corners alone')

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if context.mode != 'OBJECT' or ob is None or ob.type != 'CURVE' or not ob.get('ps1_live_cave_free'):
            cls.poll_message_set('Select a free-standing live cave in Object Mode (Add Live Cave or Castle Corridor)')
            return False
        if not ob.is_editable:
            cls.poll_message_set('This cave is linked from another file; make it local to change it')
            return False
        return True

    def execute(self, context):
        ob = context.active_object
        try:
            count, w, h = set_entrance(context, ob, self.shape, self.width if self.resize else None,
                                       self.height if self.resize else None, self.split)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        label = next(row[1] for row in ENTRANCES if row[0] == self.shape)
        self.report({'INFO'}, f'{ob.name}: {label} entrance, {w:.3g} x {h:.3g} tiles, {count} points. Tab, then G '
                              'still moves its points by hand')
        return {'FINISHED'}


def draw_entrance(layout, ob):
    """The Entrance Shape menu on a free-standing cave's controls, under its Template menu."""
    if ob is None or ob.type != 'CURVE' or not ob.get('ps1_live_cave_free') or mouth_spline(ob) is None:
        return
    current = next((row[1] for row in ENTRANCES if row[0] == ob.get('ps1_cave_entrance')), None)
    row = layout.row(align=True)
    row.enabled = ob.is_editable
    row.operator_menu_enum('ps1.live_cave_entrance', 'shape', icon='MESH_CIRCLE',
                           text=f'Entrance: {current}' if current else 'Entrance Shape')


class PS1_OT_live_cave_add(bpy.types.Operator):
    """Add a free-standing live cave: at the 3D cursor in one of the starting shapes, or along the active curve
(Make from Curve > Cave). Its entrance is a cave mouth Opening Width x Height at the start of the guide; the
plain passage it starts as, or the chamber it opens into (Chamber, or a preset that has one), a closed end or an
open exit, branches, roughness and the size at each guide point are live controls (Tab edits the guide; Alt+S sizes it
at a point). Outer Skin gives it a rock shell, for a cave that is seen from outside"""
    bl_idname = 'ps1.live_cave_add'
    bl_label = 'Add Live Cave'
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name='Preset', items=_preset_items(CAVE_PRESETS), default='DEFAULT',
                         update=_preset_update(CAVE_PRESETS),
                         description='Starting values: plain passages and chambers, then caves measured from the '
                                     'original levels (sizes in tiles); every one stays a setting below or a live '
                                     'input')
    shape: EnumProperty(name='Starting Shape', items=SHAPES, default='CURVED',
                        description='The guide it starts with at the 3D cursor (not used along a curve)')
    use_curve: BoolProperty(name='Along the Active Curve', default=False,
                            description='Turn the active curve into the cave\'s guide: the cave starts at its first '
                                        'point and follows it')
    entrance: EnumProperty(name='Entrance Shape', items=ENTRANCES, default='ARCH',
                           description='The shape of the entrance (Entrance Shape on the placed cave changes it '
                                       'later, and its points can be moved by hand)')
    chamber: BoolProperty(name='Chamber', default=False,
                          description='The cave opens out past its entrance to the Width and Height below. Off: a '
                                      'plain passage, the entrance\'s shape and size the whole way')
    opening_width: FloatProperty(name='Opening Width (tiles)', default=2.0, min=0.5, max=50.0,
                                 description='How wide the entrance is')
    opening_height: FloatProperty(name='Opening Height (tiles)', default=2.5, min=0.5, max=50.0,
                                  description='How tall the entrance is, floor to vault')
    width: FloatProperty(name='Width (tiles)', default=4.0, min=0.5, max=MAX_SIZE,
                         description='With Chamber: widest the cave gets (never narrower than the opening)')
    height: FloatProperty(name='Height (tiles)', default=3.5, min=0.5, max=MAX_SIZE,
                          description='With Chamber: tallest the cave gets, floor to vault (never lower than the '
                                      'opening)')
    length: FloatProperty(name='Length (tiles)', default=10.0, min=1.0, max=float(MAX_RINGS),
                          description='How far the guide leads in (at the 3D cursor; along a curve, the curve decides). '
                                      f'At most {MAX_RINGS}: the cave has up to {MAX_RINGS} rings')
    closed: BoolProperty(name='Closed End', default=True,
                         description='A rounded end: a chamber. Off: an open exit')
    skin: BoolProperty(name='Outer Skin', default=True,
                       description='A rock shell round the outside, for a cave seen from outside (a live setting: '
                                   'Start Here can turn it off later)')
    skin_thickness: FloatProperty(name='Skin Thickness (tiles)', default=0.5, min=0.1, max=0.75,
                                  description='How far the shell stands out from the inside (at most 0.75)')
    tile_faces: BoolProperty(name='Tile-Sized Faces', default=True, options={'HIDDEN', 'SKIP_SAVE'},
                             description='A Square or Trapezoid entrance has a point every tile along each side. '
                                         'Off: its four corners alone (Castle Corridor sets this)')

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
            return False
        return True

    def execute(self, context):
        from .edit_cave import _start_param, cave_profile
        from .build_session import BuildSession
        api = core()
        t = api.tile_size(context)
        inputs, round_top, flat, lean = preset_values(self, CAVE_PRESETS)
        inputs.setdefault('Throat (tiles)', CAVE_PRESETS[self.preset][2].get('throat', 1.0))
        src = context.active_object if self.use_curve else None
        if self.use_curve:
            if src is None or src.type != 'CURVE':
                self.report({'WARNING'}, 'Select a curve to lead the cave along, or turn off Along the Active Curve')
                return {'CANCELLED'}
            problem = along_curve_problem(src)
            if problem:
                self.report({'WARNING'}, problem)
                return {'CANCELLED'}
        try:
            with BuildSession(context) as session:
                if src is not None:
                    guide = src
                    M = guide.matrix_world
                else:
                    cursor = context.scene.cursor
                    R = _cursor_heading(cursor)
                    p0 = cursor.location.copy()
                    data = bpy.data.curves.new('Live Cave', 'CURVE')
                    data.dimensions = '3D'
                    sp = data.splines.new('BEZIER')
                    rows = _spine_points(self.shape, self.length, 1.0 if self.preset in MEASURED_BENDS else 0.25)
                    sp.bezier_points.add(len(rows) - 1)
                    for bp, (co, radius) in zip(sp.bezier_points, rows):
                        bp.co = R @ (Vector(co) * t)
                        bp.handle_left_type = bp.handle_right_type = 'AUTO'
                        bp.radius = radius
                    guide = bpy.data.objects.new('Live Cave', data)
                    api._link(context, guide)
                    guide.matrix_world = Matrix.Translation(p0)
                    context.view_layer.update()
                    M = guide.matrix_world
                p0, right, _lead = _mouth_frame(guide)
                w0, h0 = self.opening_width * t, self.opening_height * t
                L2 = entrance_outline(self.entrance, w0, h0, t, self.tile_faces, round_top, flat, lean)
                if self.entrance in STRAIGHT_ENTRANCES and not self.chamber:
                    # the doorway itself is every ring: one ring point per mouth point, so its corners stay corners
                    inputs['Points per Mouth Edge'] = 1
                W0 = [p0 + right * p.x + UP * p.y for p in L2]
                inv = M.inverted_safe()
                mouth = guide.data.splines.new('POLY')
                mouth.points.add(len(W0) - 1)
                mouth.use_cyclic_u = True
                for pt, co in zip(mouth.points, W0):
                    q = inv @ co
                    pt.co = (q.x, q.y, q.z, 1.0)
                Wd, Hd = max(self.width * t, w0), max(self.height * t, h0)
                q0 = Vector((L2[0].x / w0, L2[0].y / h0))
                norm_prof = [Vector((p.x / Wd, p.y / Hd)) for p in cave_profile(Wd, Hd, round_top, flat=flat,
                                                                                lean=lean)]
                s_prof = _start_param(norm_prof, q0)
                apply_to_curve(context, guide, tile=t, **{
                    **inputs, 'Width (tiles)': self.width, 'Height (tiles)': self.height,
                    'Closed End': self.closed, 'Chamber': self.chamber, 'Profile Start': float(s_prof),
                    'Outer Skin': self.skin,
                    'Skin Thickness (tiles)': self.skin_thickness})
                guide['ps1_piece_tile'] = t
                guide['ps1_live_cave_free'] = True
                guide['ps1_cave_preset'] = self.preset
                guide['ps1_cave_entrance'] = self.entrance
                guide.update_tag(refresh={'DATA'})
                session.commit()
        except (ValueError, RuntimeError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if self.shape == 'BRANCH' and src is None:
            bpy.ops.ps1.live_cave_branch(side='LEFT', at=0.6, length=6., turn=0.)
        self.report({'INFO'}, f'{guide.name}: a live cave with a {self.opening_width:g} x {self.opening_height:g} '
                              'tile entrance. Tab edits the guide (E extends it, Alt+S sizes the cave at a point); '
                              'Convert to Mesh Copies (Finish) bakes it')
        return {'FINISHED'}


# Add Simple Cave's paths: the Spline Cave's presets, (along, across, up, size) in tiles, the size a point's
# radius (a section that swells there, as Alt+S makes one). Loop Back passed over its own start: left out.
SIMPLE_PATHS = {
    'STRAIGHT': [(0, 0, 0, 1), (6, 0, 0, 1), (12, 0, 0, 1)],
    'TUNNEL': [(0, 0, 0, 1), (6, 2, 0, 1), (12, 0, 0, 1), (18, 3, 0, 1)],
    'S_BEND': [(0, 0, 0, 1), (6, 3, 0, 1), (4, 9, 0.5, 1), (10, 13, 1.0, 1)],
    'CLIMB': [(0, 0, 0, 1), (6, 0, 0.5, 1), (9, 4, 1.5, 1), (6, 8, 2.5, 1), (1, 6, 3.0, 1)],
    'FORK': [(0, 0, 0, 1), (6, 0, 0, 1), (12, 2, 0, 1)],
    'CHAMBER': [(0, 0, 0, 1), (6, 1, 0, 1), (11, 0, 0, 2.0)],
}
SIMPLE_PATH_ITEMS = [
    ('STRAIGHT', 'Straight', 'A direct passage'),
    ('TUNNEL', 'Tunnel', 'A gently bending passage'),
    ('S_BEND', 'S-Bend', 'An S-shaped passage that climbs a little'),
    ('CLIMB', 'Climbing Turn', 'Curls round and climbs 3 tiles'),
    ('FORK', 'Fork (split path)', 'A passage with a branch off to the right'),
    ('CHAMBER', 'Tunnel to Chamber', 'A passage that swells to twice its size at the far end'),
]
SIMPLE_ENTRANCES = tuple(row for row in ENTRANCES if row[0] in ('ARCH', 'ROUND', 'SQUARE'))


class PS1_OT_simple_cave_add(bpy.types.Operator):
    """Add a simple cave: one even section carried along a curve from the 3D cursor, with
no chamber, no outer layer, smooth rock and no arrows to drag. Bend and extend it like any curve (Tab, then G and E);
Alt+S on a guide point swells or pinches it there. It is a Live Cave underneath: Show Arrows, Template, Entrance and
every cave control are there when wanted"""
    bl_idname = 'ps1.simple_cave_add'
    bl_label = 'Add Simple Cave'
    bl_options = {'REGISTER', 'UNDO'}

    path: EnumProperty(name='Path', items=SIMPLE_PATH_ITEMS, default='TUNNEL',
                       description="The guide it starts with")
    entrance: EnumProperty(name='Section', items=SIMPLE_ENTRANCES, default='ARCH',
                           description='The shape carried the whole way, entrance included')
    width: FloatProperty(name='Width (tiles)', default=2.0, min=0.5, max=50.0, description='How wide it is')
    height: FloatProperty(name='Height (tiles)', default=2.5, min=0.5, max=50.0,
                          description='How tall it is, floor to vault')
    size: FloatProperty(name='Path Scale', default=1.0, min=0.25, max=10.0,
                        description='Scale the path: longer bends at the same section size')
    closed: BoolProperty(name='Closed End', default=False,
                         description='Close the far end. Off: an open exit, as the Spline Cave had')
    skin: BoolProperty(name='Outer Skin', default=False,
                       description='A rock shell round the outside, for a cave seen from outside')

    @classmethod
    def poll(cls, context):
        return PS1_OT_live_cave_add.poll(context)

    def execute(self, context):
        api = core()
        t = api.tile_size(context)
        cursor = context.scene.cursor
        R = _cursor_heading(cursor)
        data = bpy.data.curves.new('Simple Cave', 'CURVE')
        data.dimensions = '3D'
        sp = data.splines.new('BEZIER')
        rows = SIMPLE_PATHS[self.path]
        sp.bezier_points.add(len(rows) - 1)
        for bp, (along, across, up, radius) in zip(sp.bezier_points, rows):
            bp.co = R @ (Vector((across * self.size, along * self.size, up * self.size)) * t)
            bp.handle_left_type = bp.handle_right_type = 'AUTO'
            bp.radius = radius
        guide = bpy.data.objects.new('Simple Cave', data)
        api._link(context, guide)
        guide.matrix_world = Matrix.Translation(cursor.location)
        for ob in context.selected_objects:
            ob.select_set(False)
        guide.select_set(True)
        context.view_layer.objects.active = guide
        context.view_layer.update()
        done = bpy.ops.ps1.live_cave_add('EXEC_DEFAULT', preset='SIMPLE', use_curve=True, entrance=self.entrance,
                                         chamber=False, opening_width=self.width, opening_height=self.height,
                                         width=self.width, height=self.height, closed=self.closed, skin=self.skin)
        if 'FINISHED' not in done:
            if guide.name in bpy.data.objects and not guide.modifiers:
                bpy.data.objects.remove(guide)
            return {'CANCELLED'}
        guide['ps1_simple_cave'] = True
        guide[HIDE_ARROWS] = True
        # a branch (Fork, or Add Cave Branch later) is the same even passage as the cave, open at its end as the
        # Spline Cave's were; the Branches panel's own defaults would open it out to a 4 x 3 chamber with a closed end
        mod = next(m for m in guide.modifiers if m.type == 'NODES')
        for name, value in (('Branch Opening Width (tiles)', self.width), ('Branch Opening Height (tiles)', self.height),
                            ('Branch Width (tiles)', self.width), ('Branch Height (tiles)', self.height),
                            ('Branch Closed End', self.closed),
                            # the vault a branch takes, in the section's own family
                            ('Round Vault', {'ROUND': 1.0, 'SQUARE': 0.0}.get(self.entrance, 0.6)),
                            ('Flat Ceiling', 1.0 if self.entrance == 'SQUARE' else 0.0)):
            api.gn_set(mod, api._iface_identifier(mod.node_group, name), value)
        guide.update_tag(refresh={'DATA'})
        if self.path == 'FORK':
            bpy.ops.ps1.live_cave_branch('EXEC_DEFAULT', side='RIGHT', at=0.5)
        self.report({'INFO'}, f'{guide.name}: a simple cave {self.width:g} x {self.height:g} tiles. Tab, then G and E '
                              'bend and extend it; Alt+S on a point swells or pinches it there')
        return {'FINISHED'}


HIDE_ARROWS = 'ps1_hide_arrows'


class PS1_OT_live_cave_arrows(bpy.types.Operator):
    """Show or hide the cave's drag arrows (its Width, Height and end, and each guide point's size). Hidden, the cave
is changed through its guide (Tab, G, E, Alt+S) and its controls only"""
    bl_idname = 'ps1.live_cave_arrows'
    bl_label = 'Show Arrows'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        return ob is not None and ob.get('ps1_live_asset') in ('live_cave', 'live_tunnel') and ob.is_editable

    def execute(self, context):
        ob = context.active_object
        if ob.get(HIDE_ARROWS):
            del ob[HIDE_ARROWS]
        else:
            ob[HIDE_ARROWS] = True
        for area in context.screen.areas if context.screen else ():
            if area.type == 'VIEW_3D':
                area.tag_redraw()
        return {'FINISHED'}


def draw_arrows(layout, ob):
    """The Show Arrows switch on a cave's or tunnel's controls."""
    if ob is None or ob.get('ps1_live_asset') not in ('live_cave', 'live_tunnel'):
        return
    hidden = bool(ob.get(HIDE_ARROWS))
    row = layout.row(align=True)
    row.enabled = ob.is_editable
    row.operator('ps1.live_cave_arrows', text='Show Arrows', icon='CHECKBOX_DEHLT' if hidden else 'CHECKBOX_HLT',
                 depress=not hidden)


class PS1_OT_castle_corridor_add(bpy.types.Operator):
    """Add a plain box corridor: a rectangle Width x Height carried along a guide that can bend, climb and be
extended (Tab, then G and E), with square corners and nothing else: no arch, throat, chamber or roughness. It is a
Live Cave underneath, so Alt+S and Point Width / Height size it at a point, branches, Bake and Join and Convert to
Mesh Copies work as they do on a cave"""
    bl_idname = 'ps1.castle_corridor_add'
    bl_label = 'Add Castle Corridor'
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(name='Starting Shape', items=SHAPES, default='CURVED',
                        description='The guide it starts with at the 3D cursor (not used along a curve)')
    use_curve: BoolProperty(name='Along the Active Curve', default=False,
                            description='Follow the active curve instead of a straight guide from the 3D cursor')
    width: FloatProperty(name='Width (tiles)', default=4.0, min=0.5, max=50.0,
                         description='How wide the corridor is, wall to wall')
    height: FloatProperty(name='Height (tiles)', default=3.0, min=0.5, max=50.0,
                          description='How tall the corridor is, floor to ceiling')
    length: FloatProperty(name='Length (tiles)', default=10.0, min=1.0, max=100.0,
                          description='How far the guide leads (at the 3D cursor; along a curve, the curve decides)')
    split: BoolProperty(name='Tile-Sized Faces', default=True,
                        description='A point every tile along the floor, walls and ceiling, so each face is about one '
                                    'tile. Off: four corners only, one face per side between rings')
    closed: BoolProperty(name='Closed End', default=False,
                         description='Close the far end. Off: an open exit for another connection')

    @classmethod
    def poll(cls, context):
        return PS1_OT_live_cave_add.poll(context)

    def execute(self, context):
        return bpy.ops.ps1.live_cave_add('EXEC_DEFAULT', preset='CASTLE_HALL', shape=self.shape,
                                        use_curve=self.use_curve, entrance='SQUARE', chamber=False,
                                        tile_faces=self.split, opening_width=self.width, opening_height=self.height, width=self.width,
                                        height=self.height, length=self.length, closed=self.closed, skin=False)


LEVEL = 0.15         # tiles: how far a mouth's floor line may rise or fall and still count as level


def _plan(v):
    return Vector((v.x, v.y, 0.0))


def _lined_up_bend(na, nb, right, delta):
    """The Bend (scene units) that puts Live Tunnel between Floors' two middle points on the lines each mouth looks
    straight along (from a along na, from b along nb, b = a + delta): the run turns in its middle, not next to the
    mouths."""
    def cross(u, v):
        return u.x * v.y - u.y * v.x
    # the first middle point, a + delta / 3 + side, is on a's line; the second, a + 2 delta / 3 - side, on b's: for
    # either, side = -cross(delta / 3, way) / cross(right, way)
    sides = []
    for way in (na, nb):
        across = cross(right, way)
        if abs(across) > 1e-6:
            sides.append(-cross(delta / 3, way) / across)
    return sum(sides) / len(sides) if sides else 0.0


def _piece_problems(context, guide, tile, skin):
    """How many faults Check Level Mesh's quick checks find in the evaluated piece (T-junctions, edges on three
    faces, neighbours facing apart, n-gons; open edges too with the Outer Skin), and 1 more while the modifier warns
    that a bend squeezes it."""
    from . import mesh_audit
    context.view_layer.update()
    dg = context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(guide.evaluated_get(dg), depsgraph=dg)
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.transform(guide.matrix_world)
        faults = len({v for v, _e in mesh_audit.t_junctions(bm, tile)})
        faults += sum(1 for e in bm.edges if len(e.link_faces) > 2 or (len(e.link_faces) == 2 and not e.is_contiguous)
                      or (skin and e.is_boundary))
        faults += sum(1 for f in bm.faces if len(f.verts) > 4)
    finally:
        bm.free()
        bpy.data.meshes.remove(me)
    mod = next((m for m in guide.modifiers if m.type == 'NODES'), None)
    warnings = [w.message for w in getattr(mod, 'node_warnings', ())] if mod is not None else []
    return faults + int(any('squeezed thin' in w for w in warnings))


def level_site(polys, tile, clearance, label):
    """Where a mouth of half-width `clearance` can stand on a floor: polys are world-space faces (lists of Vectors)
    sharing vertices by position. The floor is split into its up-facing parts (a step's riser or a wall separates
    them); the biggest part is tried first, at its middle, then at its faces' middles nearest that, until one has level
    ground under the whole mouth (within LEVEL tiles). Floors at several heights work: the mouth goes on one level."""
    from mathutils.bvhtree import BVHTree
    up = []
    for i, p in enumerate(polys):
        n = Vector()
        for k in range(1, len(p) - 1):
            n += (p[k] - p[0]).cross(p[k + 1] - p[0])
        if n.length > 0 and n.z > 0.7 * n.length:
            up.append((i, n.length / 2))
    if not up:
        raise ValueError(f'{label} has no faces facing up to stand a mouth on')
    key = lambda v: tuple(round(c / (tile * 1e-4)) for c in v)
    owner = {}
    for i, _a in up:
        p = polys[i]
        for k in range(len(p)):
            owner.setdefault(tuple(sorted((key(p[k]), key(p[k - 1])))), []).append(i)
    area = dict(up)
    seen, parts = set(), []
    for i, _a in up:
        if i in seen:
            continue
        part, stack = [], [i]
        seen.add(i)
        while stack:
            j = stack.pop()
            part.append(j)
            p = polys[j]
            for k in range(len(p)):
                for o in owner[tuple(sorted((key(p[k]), key(p[k - 1]))))]:
                    if o not in seen:
                        seen.add(o)
                        stack.append(o)
        parts.append(part)
    parts.sort(key=lambda part: -sum(area[j] for j in part))
    ring = [Vector()] + [Vector((math.cos(i * math.tau / 12), math.sin(i * math.tau / 12), 0)) * clearance
                         for i in range(12)]
    for part in parts:
        verts, faces = [], []
        for j in part:
            faces.append(tuple(range(len(verts), len(verts) + len(polys[j]))))
            verts.extend(polys[j])
        tree = BVHTree.FromPolygons(verts, faces)
        middles = [sum(polys[j], Vector()) / len(polys[j]) for j in part]
        total = sum(area[j] for j in part)
        centre = sum((m * area[j] for m, j in zip(middles, part)), Vector()) / total
        top = max(v.z for v in verts) + tile * 4
        depth = top - min(v.z for v in verts) + tile
        down = Vector((0, 0, -1))
        for c in [centre] + sorted(middles, key=lambda m: (_plan(m - centre)).length)[:200]:
            hits = [tree.ray_cast(Vector((c.x + d.x, c.y + d.y, top)), down, depth)[0]
                    for d in ring]
            if all(h is not None for h in hits) and max(h.z for h in hits) - min(h.z for h in hits) <= LEVEL * tile:
                return Vector((c.x, c.y, hits[0].z))
    raise ValueError(f'No level part of {label} is broad enough for the mouth: it needs about '
                     f'{2 * clearance / tile:.1f} tiles across, level within {LEVEL} tile. Use a smaller Opening Width, '
                     'or select two patches of floor faces in Edit Mode to start the tunnel at their edges')


def object_polys(context, ob):
    from .mesh_audit import mirrors
    ev = ob.evaluated_get(context.evaluated_depsgraph_get())
    mesh = ev.to_mesh()
    try:
        vs = [ev.matrix_world @ v.co for v in mesh.vertices]
        if not all(math.isfinite(c) for v in vs for c in v):
            raise ValueError(f'{ob.name} has positions that are not numbers')
        polys = [[vs[i] for i in p.vertices] for p in mesh.polygons]
        if mirrors(ev.matrix_world):
            for face in polys:
                face.reverse()
        return polys
    finally:
        ev.to_mesh_clear()


def selected_floor_patches(context):
    """Centre and outer outline of each connected patch of selected floor faces, in world space."""
    patches = []
    for ob in context.objects_in_mode_unique_data:
        if ob.type != 'MESH':
            continue
        bm = bmesh.from_edit_mesh(ob.data)
        M = ob.matrix_world
        normals = E.normal_matrix(M)
        chosen = {f for f in bm.faces if f.select and not f.hide}
        if any((normals @ f.normal).normalized().z <= 0.7 for f in chosen):
            raise ValueError('Select floor faces that face up for both patches. For wall openings, use Live Tunnel '
                             'between Openings')
        seen = set()
        for f in sorted(chosen, key=lambda f: f.index):
            if f in seen:
                continue
            part, stack = [], [f]
            seen.add(f)
            while stack:
                g = stack.pop()
                part.append(g)
                for e in g.edges:
                    for h in e.link_faces:
                        if h in chosen and h not in seen:
                            seen.add(h)
                            stack.append(h)
            loops = [[M @ v.co for v in vs] for vs, _es in E.region_boundary_loops(part)]
            if not loops:
                raise ValueError('A selected patch has no outline. Select a patch of floor faces')
            outer = max(loops, key=lambda loop: abs(E.signed_area(loop)))
            if E.signed_area(outer) < 0:  # mirrored object: keep the ground on the left
                outer.reverse()
            centre = sum((M @ g.calc_center_median() for g in part), Vector()) / len(part)
            patches.append((centre, outer))
    return patches


def _patch_sides(outline, tile):
    """Split the outer rim at corners in plan, retaining every original height along each straight side."""
    import numpy as np
    from .partition import _dp

    # Start at an extremity. A one-tick jog on a short edge may have a steep angle but still sits on
    # the same straight mouth. Fit the whole run to its chord within a hundredth of a tile.
    start = max(range(len(outline)), key=lambda i: _plan(outline[i] - outline[0]).length_squared)
    loop = outline[start:] + outline[:start + 1]
    xy = np.array([(v.x, v.y) for v in loop])
    corners = _dp(xy, 0.01 * tile)
    if len(corners) > 3:
        # The starting point can itself be a small jog. Join the two sides of the seam when the whole
        # run fits one forward-going chord, whichever vertex happened to come first in the mesh.
        last, first = corners[-2], corners[1]
        seam = np.concatenate((xy[last:-1], xy[:first + 1]))
        chord = seam[-1] - seam[0]
        length = np.linalg.norm(chord)
        offset = seam - seam[0]
        if length and (np.abs(chord[0] * offset[:, 1] - chord[1] * offset[:, 0]).max() <= 0.01 * tile * length
                       and (np.diff(seam, axis=0) @ chord >= 0.0).all()):
            yield loop[last:-1] + loop[:first + 1]
            corners = corners[1:-1]
    for a, b in zip(corners, corners[1:]):
        chord = xy[b] - xy[a]
        # Close to a straight line does not mean one continuous side if part of the outline doubles back.
        cuts = {a, b}
        for i in np.flatnonzero(np.diff(xy[a:b + 1], axis=0) @ chord < 0.0):
            cuts.update((a + i, a + i + 1))
        cuts = sorted(cuts)
        for lo, hi in zip(cuts, cuts[1:]):
            yield loop[lo:hi + 1]


def patch_edge(outline, toward, tile, label, width):
    """Choose a level outside run that faces the other patch and fits the requested mouth."""
    candidates = []
    widest = None
    for run in _patch_sides(outline, tile):
        along = _plan(run[-1] - run[0])
        side = along.length
        if side < tile * 1e-3:
            continue
        out = Vector((along.y, -along.x, 0.0)) / side
        facing = out.dot(toward)
        if facing < 0.5:
            continue
        if max(v.z for v in run) - min(v.z for v in run) > LEVEL * tile:
            continue
        widest = max(side, widest or 0.0)
        if width > side + tile * 1e-3:
            continue
        middle = (run[0] + run[-1]) / 2
        # Equal directions occur on stepped outlines. Prefer the side farthest out toward the other patch.
        score = (round(facing, 5), middle.dot(toward), side, middle.x, middle.y)
        candidates.append((score, middle, out, side))
    if candidates:
        _score, middle, out, side = max(candidates, key=lambda item: item[0])
        return middle, out, side
    if widest is not None:
        raise ValueError(f'Opening Width {width / tile:.1f} is wider than the facing sides of {label}. Set it to '
                         f'{widest / tile:.1f} tiles or less, or 0 to fit')
    raise ValueError(f'{label} needs a straight, level outside edge facing the other patch '
                     f'(level within {LEVEL} tile). Select faces along a facing side')


class PS1_OT_live_tunnel_between_floors(bpy.types.Operator):
    """Join two floors with a live tunnel. Object Mode: select two separate floor objects; a cave mouth stands on the
biggest level part of each. Edit Mode: select two separate patches of floor faces (a 2 x 2 here, a 2 x 2 there, at any
heights); the tunnel starts at the side of each patch facing the other, as wide as that side, so it carries straight
on from the floor. Its floor rises with the guide (at most 1 in 2); Outer Skin gives it a rock shell. The floors are not
changed until Bake and Join welds it in (from face patches), its mouths opened onto the patches. Tab edits the guide (Alt+S sizes it at a point); Width and Height swell its middle into a chamber"""
    bl_idname = 'ps1.live_tunnel_between_floors'
    bl_label = 'Live Tunnel between Floors'
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name='Preset', items=_preset_items(TUNNEL_PRESETS), default='DEFAULT',
                         update=_preset_update(TUNNEL_PRESETS),
                         description='A section measured from the original levels (sizes in tiles): the mouths take '
                                     'its shape and it runs the whole way; every value stays a setting below or a '
                                     'live input')

    opening_width: FloatProperty(name='Opening Width (tiles)', default=0.0, min=0.0, max=50.0,
                                 description='How wide each mouth is. 0: 2.5 tiles between floor objects; between '
                                             'face patches, the width of each patch\'s facing side')
    opening_height: FloatProperty(name='Opening Height (tiles)', default=3.0, min=0.5, max=50.0,
                                  description='How tall each mouth is, floor to vault')
    width: FloatProperty(name='Width (tiles)', default=0.0, min=0.0, max=MAX_SIZE,
                         description="Widest the middle gets. 0: the mouths' own width all the way")
    height: FloatProperty(name='Height (tiles)', default=0.0, min=0.0, max=MAX_SIZE,
                          description="Tallest the middle gets. 0: the mouths' own height all the way")
    bend: FloatProperty(name='Bend (tiles)', default=2.0, min=-20.0, max=20.0,
                        description='How far the middle swings to one side (the guide\'s two middle points). A Bend '
                                    'that turns the tunnel tighter than it is wide next to a mouth is eased, and the '
                                    'report says so')
    skin: BoolProperty(name='Outer Skin', default=True,
                       description='A rock shell round the outside (a live setting: Start Here can turn it off)')
    skin_thickness: FloatProperty(name='Skin Thickness (tiles)', default=0.5, min=0.1, max=0.75,
                                  description='How far the shell stands out from the inside. At most 0.75: a thicker '
                                              'shell, pushed out over the rough walls, folds into itself')

    @classmethod
    def poll(cls, context):
        if context.mode == 'EDIT_MESH':
            return True
        if context.mode == 'OBJECT' and E._just_ran(context, cls):
            return True                 # Adjust Last (F9) after a run that started in Edit Mode
        sel = context.selected_objects
        if context.mode == 'OBJECT' and len(sel) == 2 and all(o.type == 'MESH' for o in sel):
            return True
        cls.poll_message_set('Select two separate floor mesh objects (Object Mode), or two patches of floor faces '
                             '(Edit Mode)')
        return False

    def _ends(self, context, t, between_objects=2.5):
        """Each end: (floor point under the mouth's middle, the way the tunnel leaves it, the mouth's width).
        between_objects: the mouth's width (tiles) between floor objects with Opening Width 0 (the preset's)."""
        if context.mode == 'EDIT_MESH':
            patches = selected_floor_patches(context)
            if len(patches) != 2:
                raise ValueError(f'Select two separate patches of floor faces ({len(patches)} selected: patches '
                                 'that share an edge count as one)')
            toward = _plan(patches[1][0] - patches[0][0])
            if toward.length < t * 1e-3:
                raise ValueError('The two patches are one above the other; move one aside')
            toward.normalize()
            ends = []
            requested = self.opening_width * t
            for (_centre, outline), d, label in ((patches[0], toward, 'the first patch'),
                                                 (patches[1], -toward, 'the second patch')):
                middle, out, side = patch_edge(outline, d, t, label, requested)
                ends.append((middle, out, requested or side))
            return ends
        floors = list(context.selected_objects)
        w = (self.opening_width or between_objects) * t
        clearance = 0.6 * max(w, t)
        sites = [level_site(object_polys(context, o), t, clearance, o.name) for o in floors]
        run = _plan(sites[1] - sites[0])
        if run.length < t * 1e-3:
            raise ValueError('The two floors are one above the other; move one aside')
        run.normalize()
        return [(sites[0], run, w), (sites[1], -run, w)]

    def execute(self, context):
        from .build_session import BuildSession
        from .edit_cave import _start_param, cave_profile
        api = core()
        inputs, round_top, flat, lean = preset_values(self, TUNNEL_PRESETS)
        started_in_edit = context.mode == 'EDIT_MESH'
        floor = context.edit_object if started_in_edit else None
        t = E.tile_of(context, context.edit_object) if started_in_edit else api.tile_size(context)
        try:
            context.view_layer.update()
            ends = self._ends(context, t, TUNNEL_PRESETS[self.preset][2].get('floor_width', 2.5))
            (a, na, wa), (b, nb, wb) = sorted(ends, key=lambda e: (e[0].z, e[0].x, e[0].y))
            delta = b - a
            length = _plan(delta).length
            if started_in_edit and length < max(2.0 * t, (wa + wb) / 2):
                raise ValueError("The two patches are too close to join (at least 2 tiles, and the mouths' width, "
                                 'between their facing sides)')
            if not started_in_edit and length < max(4.0 * t, 2.0 * wa):
                raise ValueError('Move the two floors farther apart before joining them (at least twice the Opening '
                                 'Width between their middles)')
            if abs(delta.z) / length > 0.5:
                raise ValueError('The climb is too steep (more than 1 in 2); move the floors farther apart or lower '
                                 'the upper floor')
            h0 = self.opening_height * t
            travel = _plan(delta).normalized()
            right = travel.cross(UP).normalized()
            hand = length / 6

            def lay_spine(spine, bend):
                """The spine through the two middle points, swung `bend` tiles to the side (at most a fifth of the
                run), its end handles level and square to each mouth: each mouth's floor carries straight on."""
                side = right * (math.copysign(min(abs(bend) * t, length * 0.2), bend))
                pts = [a, a + delta / 3 + side, a + delta * 2 / 3 - side, b]
                for bp, co in zip(spine.bezier_points, pts):
                    bp.co = co - a
                    bp.handle_left_type = bp.handle_right_type = 'AUTO'
                for bp, way in ((spine.bezier_points[0], na), (spine.bezier_points[-1], -nb)):
                    bp.handle_left_type = bp.handle_right_type = 'FREE'
                    bp.handle_left, bp.handle_right = bp.co - way * hand, bp.co + way * hand
            Wd, Hd = max(self.width * t, wa, wb), max(self.height * t, h0)
            shape_a = mouth_outline(wa, h0, t, round_top, flat, lean)
            q0 = Vector((shape_a[0].x / wa, shape_a[0].y / h0))
            s_prof = _start_param([Vector((q.x / Wd, q.y / Hd))
                                   for q in cave_profile(Wd, Hd, round_top, flat=flat, lean=lean)], q0)
            if started_in_edit:
                bpy.ops.object.mode_set(mode='OBJECT')
            with BuildSession(context) as session:
                data = bpy.data.curves.new('Tunnel between Floors', 'CURVE')
                data.dimensions = '3D'
                spine = data.splines.new('BEZIER')
                spine.bezier_points.add(3)
                lay_spine(spine, self.bend)
                for base, way, w in ((a, na, wa), (b, -nb, wb)):
                    across = way.cross(UP).normalized()
                    mouth = data.splines.new('POLY')
                    shape = mouth_outline(w, h0, t, round_top, flat, lean)
                    mouth.points.add(len(shape) - 1)
                    mouth.use_cyclic_u = True
                    for pt, q in zip(mouth.points, shape):
                        co = base + across * q.x + UP * q.y - a
                        pt.co = (co.x, co.y, co.z, 1.0)
                guide = bpy.data.objects.new('Tunnel between Floors', data)
                api._link(context, guide)
                guide.matrix_world = Matrix.Translation(a)
                for o in context.selected_objects:
                    o.select_set(False)
                api._activate(context, guide)
                apply_to_curve(context, guide, tile=t, tunnel=True, **{
                    **inputs, 'Width (tiles)': self.width, 'Height (tiles)': self.height,
                    'Profile Start': float(s_prof), 'Outer Skin': self.skin,
                    'Skin Thickness (tiles)': self.skin_thickness})
                guide['ps1_piece_tile'] = t
                guide['ps1_cave_preset'] = self.preset
                if floor is not None:
                    # built on two patches of one floor: Bake and Join welds it in there, its mouths opened onto the
                    # patches (live_from_edges._open_mouths)
                    from .live_from_edges import ATTACH, PATCH_TUNNEL
                    guide[ATTACH] = floor
                    guide[PATCH_TUNNEL] = True
                guide.update_tag(refresh={'DATA'})
                # a Bend that swings the spine tighter than the tunnel is wide right after a mouth (patches of
                # different widths, or set aside from each other) squeezes the rings there and their points crowd
                # into T-junctions, the Outer Skin folding through the wall: the Bend is eased toward straight until
                # the tunnel comes out clean, and the report says so. Patches set far aside can crowd even straight:
                # then the middle points swing toward each mouth's straight-on line instead (the turn moves to the
                # middle of the run, away from the mouths)
                asked = eased = self.bend
                lined = _lined_up_bend(na, nb, right, delta) / t
                tries = [asked * f for f in (1.0, 0.75, 0.5, 0.25, 0.0)] + [lined * f for f in (0.25, 0.5, 0.75, 1.0)]
                tried = []
                for bend in tries:
                    bend = round(bend, 2) + 0.0
                    if tried:
                        lay_spine(spine, bend)
                        guide.update_tag(refresh={'DATA'})
                    tried.append((_piece_problems(context, guide, t, self.skin), bend))
                    if tried[-1][0] == 0:
                        break
                problems, eased = min(tried, key=lambda row: row[0])
                if eased != tried[-1][1]:
                    lay_spine(spine, eased)
                    guide.update_tag(refresh={'DATA'})
                self.bend = eased
                session.commit()
        except (ValueError, RuntimeError) as exc:
            if started_in_edit and context.mode != 'EDIT_MESH':
                bpy.ops.object.mode_set(mode='EDIT')    # a build that fails after leaving Edit Mode goes back to it
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if problems:
            self.report({'WARNING'}, f'{guide.name}: at any Bend the tunnel turns tighter than it is wide next to a '
                                     'mouth, and Check Level Mesh finds faults there. Line the patches up, move them '
                                     'farther apart, or narrow the mouths')
        elif abs(eased - asked) > 1e-3:
            self.report({'WARNING'}, f'Bend {eased:g} tiles, not {asked:g}: at {asked:g} the guide turns tighter than the '
                                     'tunnel is wide next to a mouth, and the walls crowd there. Line the patches up, '
                                     'or narrow the mouths, for more bend')
        else:
            self.report({'INFO'}, f'{guide.name}: {length / t:.1f} tiles between the floors, climbing {delta.z / t:.1f}. '
                                  'Tab edits the guide (Alt+S sizes it at a point); Convert to Mesh Copies bakes it')
        return {'FINISHED'}


CLASSES = (PS1_OT_live_cave_from_opening, PS1_OT_live_cave_add, PS1_OT_live_cave_entrance, PS1_OT_simple_cave_add, PS1_OT_live_cave_arrows, PS1_OT_castle_corridor_add, PS1_OT_live_tunnel_between_floors, PS1_OT_live_cave_branch, PS1_OT_live_cave_point_size,
           PS1_OT_live_tunnel_between)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
