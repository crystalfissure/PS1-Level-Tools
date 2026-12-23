# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Revolve Profile: a curve drawn in the X/Z plane (X = radius, Z = height) revolved into one open,
low-poly shell, the way Spyro builds towers, plinths, ring walls and basins.

Topology follows the original levels: one strip of quads per profile segment, no caps, no undersides, nothing
inside anything, no n-gons. Where a segment reaches the axis (a floor, a flat top, a dome or a cone's tip) it is cut
into rings about a tile apart across that halve their points going in (ring-step, as the Live Room's floors), down
to a small triangle fan; a segment reaching less than a tile and a half across keeps its one fan. The direction the
profile is drawn decides which way each strip faces: rising at a radius faces out, falling faces in,
moving inward at one height faces up. The node group is built by script on demand, so a file made with
this add-on carries the group and keeps working without it."""
import math

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty

from . import contract
from . import node_cache
from .core_nodes import _english_items
from .package import core

VERSION = 9   # 2: a point dragged past the axis mirrors instead of collapsing the shell; 3: Centre Role;
              # 4: UVs evaluated on the points (they were scrambled on the corners);
              # 5: the inputs are grouped into panels (no input or value changed);
              # 6: a segment reaching the axis steps in through rings about a tile apart (ring-step) instead of one
              #    fan of long spokes;
              # 7: Pool Role (the floor at the foot of an inner wall: a basin's water) and the Rock panel (Irregular,
              #    Seed, Lean, Lean Direction, Stretch), for Add Fountain and Add Peak; at their defaults nothing changes.
              #    A segment reaching the axis gets its rings about a tile apart across (in radius), not along its
              #    length: a tall thin tip no longer crowds into rings too small for their points (every preset as before)
              # 9: Upper Role and Upper From: every face whose middle is above a height takes a role of its own (a
              #    tree's canopy over its trunk, a hut's roof over its walls, snow above a snow line). Upper Role -1, the
              #    default, changes nothing
MAX_FAN_RINGS = 16   # rings at most on a segment reaching the axis
GROUP = 'PS1 Live · Revolve Profile'
MARKER = 'ps1_live_revolve'
ASSET_ID = 'revolve_profile'

# (label, description, sides, rotation, profile [(radius, height) in tiles, drawn bottom to top],
#  top role, side role). Profiles marked "measured" were read from the original level geometry.
PRESETS = {
    'SPIRE': ("Spire Tower", "Spyro 1 Artisans free-standing spire (measured: 8 sides, 40 quads + 8 triangles)",
              8, 0.0, [(1.95, 0.0), (1.44, 0.9), (1.28, 1.9), (1.25, 2.88), (1.25, 3.9), (0.58, 4.65), (0.0, 5.67)],
              'rock', 'rock'),
    'RING_COURT': ("Ring Wall Court", "Spyro 1 Artisans round court: outer batter, wall top, inner face and "
                   "raised floor (measured radii and heights, simplified crenels)",
                   16, 0.0, [(4.0, 0.0), (3.5, 1.1), (2.75, 1.25), (2.5, 1.1), (2.25, 0.25), (0.0, 0.25)],
                   'paving', 'rock'),
    'PLINTH': ("Stepped Plinth", "Four 0.25-tile tiers on an 8-sided base",
               8, 22.5, [(2.5, 0.0), (2.5, 0.25), (2.0, 0.25), (2.0, 0.5), (1.5, 0.5), (1.5, 0.75),
                         (1.0, 0.75), (1.0, 1.0), (0.0, 1.0)], 'paving', 'rock'),
    'BASIN': ("Pool Basin", "A raised rim with a sunken floor, 12 sides; the inside faces inward",
              12, 0.0, [(3.0, 0.0), (3.0, 0.4), (2.6, 0.4), (2.6, -0.75), (0.0, -0.75)], 'paving', 'rock'),
    'PILLAR': ("Pillar", "Base, shaft and capital on 8 sides with a flat top",
               8, 22.5, [(0.85, 0.0), (0.85, 0.3), (0.6, 0.45), (0.55, 3.0), (0.8, 3.25), (0.8, 3.5), (0.0, 3.5)],
               'paving', 'rock'),
    'MOUND': ("Grass Mound", "A low 8-sided hill with a flat top",
              8, 0.0, [(4.0, 0.0), (3.0, 0.75), (1.75, 1.25), (0.0, 1.25)], 'grass', 'grass'),
    'FOUNTAIN_BASIN': ("Fountain Basin (Sunny Villa)", "Spyro 3 Sunny Villa fountain (measured: 6 sides, 0.25 tiles "
                       "tall; outer batter, rim, inner lip and a water surface across the middle)",
                       6, 0.0, [(1.08, 0.0), (1.0, 0.25), (0.81, 0.25), (0.81, 0.1875), (0.0, 0.1875)],
                       'paving', 'rock'),
    'SQUARE_PILLAR': ("Square Pillar (Sunny Villa)", "Spyro 3 Sunny Villa pillar (measured: 4 sides, 3 tiles; base "
                      "block, slim shaft, flared capital, flat top)",
                      4, 45.0, [(0.75, 0.0), (0.75, 0.5), (0.265, 0.5), (0.265, 1.375), (0.265, 2.5), (0.375, 2.75),
                                (0.71, 3.0), (0.0, 3.0)], 'paving', 'rock'),
    # The Artisans setpieces Add Shoulder Tower, Add Pedestal and Add Platform once built as fixed
    # meshes: their measured profiles (kitpieces.shoulder_tower_profile, kits.pedestal_profile, platform_profile).
    'ARTISANS_POST': ("Artisans Post", "Spyro 1 Artisans courtyard post (measured: 6 sides, 3 tiles; flared foot, "
                      "tapered shaft in two courses, shoulder band, inset flat cap)",
                      6, 30.0, [(1.235, 0.0), (0.95, 0.6), (0.9025, 1.29), (0.855, 1.98), (1.0089, 2.48), (0.703, 2.85),
                                (0.0, 2.85)], 'paving', 'rock'),
    'ARTISANS_SPIRE': ("Artisans Spire Post", "Spyro 1 Artisans hedge-garden spire (measured: a thin 6-sided post "
                       "with a shoulder and a 1.6-tile pointed top)",
                       6, 30.0, [(0.75, 0.0), (0.6, 0.4), (0.57, 1.025), (0.54, 1.65), (0.621, 1.95), (0.48, 2.2),
                                 (0.0, 3.8)], 'paving', 'rock'),
    'LOW_BOLLARD': ("Low Bollard", "A knee-high 8-sided post for edges and gateways (the Artisans post, 1 tile)",
                    8, 22.5, [(0.48, 0.0), (0.4, 0.25), (0.38, 0.65), (0.456, 0.85), (0.28, 1.0), (0.0, 1.0)],
                    'paving', 'rock'),
    'GLIMMER_PEDESTAL': ("Glimmer Pedestal", "Spyro 1 Glimmer statue pedestal (measured: 8 sides; a foot and a trim "
                         "course, then two 3/16-tile tiers stepping in to the centre)",
                         8, 22.5, [(2.1, 0.0), (2.1, 0.75), (2.1, 1.5), (1.302, 1.5), (1.302, 1.6875), (0.504, 1.6875),
                                   (0.504, 1.875), (0.0, 1.875)], 'paving', 'rock'),
    'ARTISANS_OCTAGON': ("Artisans Octagon Platform", "Spyro 1 Artisans octagon platform (measured: 2 by 2 tiles, "
                         "3/8 tile high, sloped sides; Tab and add points for tiers)",
                         8, 22.5, [(1.0, 0.0), (0.75, 0.38), (0.0, 0.38)], 'paving', 'rock'),
    'MUSHROOM_PAD': ("Mushroom Pad Pillar", "A flat grass pad on a narrow stem, with a flared underside and a "
                     "bevel round the cap; edit its profile to widen the pad or raise the stem",
                     12, 15.0, [(0.75, 0.0), (0.55, 0.5), (0.5, 1.5), (0.6, 2.0), (1.6, 2.375),
                                (1.6, 2.625), (1.4, 2.75), (0.0, 2.75)], 'grass', 'rock'),
    'STEPPED_PYRAMID': ("Stepped Pyramid", "Four square stone tiers with paved treads and a flat summit; "
                        "each pair of profile points sets one tread and riser",
                        4, 45.0, [(2.9, 0.0), (2.8, 0.25), (2.8, 0.625), (2.1, 0.625), (2.1, 1.25),
                                  (1.4, 1.25), (1.4, 1.875), (0.7, 1.875), (0.7, 2.5), (0.0, 2.5)],
                        'paving', 'rock'),
    # Read from the original levels' Near meshes: each shell's rings, followed edge to edge from its
    # foot to its top, radius and height in tiles. Where the source shell differs from a revolved one it says so.
    'PAGODA_TOWER': ("Pagoda Tower (Bamboo Terrace)", "Spyro 3 Bamboo Terrace pagoda (measured: 8 sides, 4 tiles; two "
                     "storeys, each roof flaring out over a soffit to its eave)",
                     8, 22.5, [(1.175, 0.0), (1.175, 1.5), (1.293, 1.625), (0.949, 1.875), (0.949, 3.0), (1.07, 3.125),
                               (0.0, 4.0)], 'exterior', 'paving'),
    'PAGODA_HALL': ("Pagoda Hall (Cloud Temples)", "Spyro 2 Cloud Temples hall (measured: 8 sides, 5.9 tiles; a "
                    "flared upper storey under a broad eave and a pointed roof; the source's walls also have an inner "
                    "face)",
                    8, 22.5, [(2.63, 0.0), (2.63, 2.0), (2.95, 2.5), (2.95, 3.12), (3.72, 3.38), (2.33, 4.0),
                              (0.0, 5.88)], 'exterior', 'paving'),
    'ONION_MINARET': ("Onion Minaret (Scorch)", "Spyro 2 Scorch minaret (measured: 8 sides, 6.3 tiles; a tapering "
                      "shaft and an onion dome, Upper Role from its neck; the shaft's thin bands are left out)",
                      8, 22.5, [(0.99, 0.0), (0.99, 1.0), (0.94, 2.5), (0.85, 3.75), (0.74, 5.25), (0.87, 5.39),
                                (0.91, 5.66), (0.65, 5.92), (0.21, 6.06), (0.0, 6.34)], 'paving', 'paving'),
    'HOURGLASS_ROCK': ("Hourglass Rock (Charmed Ridge)", "Spyro 3 Charmed Ridge rock pillar (measured: 12 sides, 5.9 "
                       "tiles; pinched at the waist, overhanging under a flat grass top; Irregular as the source's "
                       "uneven rings)",
                       12, 0.0, [(2.31, 0.0), (1.69, 2.48), (1.57, 4.45), (1.86, 5.88), (0.0, 5.88)], 'grass', 'rock'),
    'SANDSTONE_SPIRE': ("Sandstone Spire (Doctor Shemp)", "Spyro 1 Doctor Shemp and Cliff Town spire (measured: 4 "
                        "sides, 4.75 tiles; a flared foot, then courses about three quarters of a tile tall to a point)",
                        4, 45.0, [(0.71, 0.0), (0.51, 0.72), (0.47, 1.45), (0.43, 2.18), (0.39, 2.91), (0.36, 3.63),
                                  (0.32, 4.35), (0.0, 4.75)], 'rock', 'rock'),
    'POND_ISLAND': ("Floating Pond Island (Lofty Castle)", "Spyro 1 Lofty Castle pond island (measured: 12 sides; a "
                    "rock keel to a point, a grass rim and a dish with water in the middle; it floats a tile above "
                    "where it is put)",
                    12, 0.0, [(0.0, 1.0), (0.635, 2.547), (0.974, 2.781), (1.044, 3.047), (0.78, 3.047),
                              (0.303, 2.914), (0.0, 2.914)], 'grass', 'rock'),
    'CONE_HUT': ("Cone-Roof Hut (Tree Tops)", "Spyro 1 Tree Tops hut (measured: 6 sides, 2.9 tiles; a flared foot, "
                 "a wall flaring to its eave and a pointed roof, Upper Role from the eave)",
                 6, 0.0, [(1.192, 0.0), (1.048, 0.07), (1.119, 0.781), (1.319, 1.0), (0.874, 1.445), (0.515, 1.914),
                          (0.0, 2.922)], 'paving', 'rock'),
    'THATCHED_HUT': ("Thatched Hut (Beast Makers)", "Spyro 1 Beast Makers hut (measured: 12 sides, 4.1 tiles; the "
                     "Cone-Roof Hut's shape, wider, with a taller roof)",
                     12, 0.0, [(1.67, 0.0), (1.47, 0.1), (1.57, 1.09), (1.85, 1.41), (1.22, 2.03), (0.72, 2.68),
                               (0.0, 4.1)], 'paving', 'rock'),
    'LANTERN_POST': ("Lantern Post (Tree Tops)", "Spyro 1 Tree Tops post (measured: 4 sides, 2.6 tiles; a tapering "
                     "shaft under a wide, low pyramid cap)",
                     4, 45.0, [(0.594, 0.0), (0.489, 0.781), (0.386, 1.563), (0.297, 2.234), (0.272, 2.375),
                               (0.522, 2.375), (0.0, 2.578)], 'exterior', 'rock'),
    'ROUND_TREE': ("Round Tree (Summer Forest)", "Spyro 2 Summer Forest tree (measured: 5.9 tiles; a trunk flaring "
                   "at its foot under a broad round canopy, Upper Role grass from the canopy; 8 sides here, the source "
                   "trunk has 6 and its canopy 12)",
                   8, 0.0, [(0.81, 0.0), (0.49, 0.47), (0.38, 1.0), (0.5, 1.51), (1.25, 1.78), (1.88, 2.12),
                            (2.42, 2.69), (2.45, 4.19), (1.88, 4.86), (0.0, 5.89)], 'grass', 'rock'),
    'PINE_TREE': ("Pine Tree (Bentley's Outpost)", "Spyro 3 Bentley's Outpost pine (measured: 3.6 tiles; a thin trunk, "
                  "a drooping lower skirt and two tiers kicking out above it, Upper Role grass from the skirt; 6 sides "
                  "here, the source has 3: set Sides 3 for that look)",
                  6, 0.0, [(0.27, 0.0), (0.23, 0.75), (1.33, 0.62), (0.93, 1.72), (0.77, 1.75), (0.83, 2.0),
                           (0.6, 2.36), (0.44, 2.39), (0.59, 2.52), (0.4, 2.86), (0.0, 3.64)], 'grass', 'rock'),
    'HOLLOW_STUMP': ("Hollow Stump", "A wide, gnarled tree stump you can drop into: a flared foot, a rim and a floor "
                     "half a tile up inside (after the Spyro 1 Tree Tops trunks; Irregular makes it uneven)",
                     10, 0.0, [(3.0, 0.0), (2.5, 0.6), (2.3, 2.0), (2.35, 3.5), (1.75, 3.5), (1.75, 0.5),
                               (0.0, 0.5)], 'grass', 'rock'),
}
# Revolve Profile presets that stand as landmarks in Find & Create (the rest are ground pieces).
LANDMARKS = {'SPIRE', 'PILLAR', 'ARTISANS_POST', 'ARTISANS_SPIRE', 'LOW_BOLLARD', 'GLIMMER_PEDESTAL',
             'MUSHROOM_PAD', 'STEPPED_PYRAMID', 'PAGODA_TOWER', 'PAGODA_HALL', 'ONION_MINARET', 'HOURGLASS_ROCK',
             'SANDSTONE_SPIRE', 'CONE_HUT', 'THATCHED_HUT', 'LANTERN_POST', 'ROUND_TREE', 'PINE_TREE'}
# Presets whose centre (the faces meeting the axis) has a role of its own, such as a fountain's water.
CENTRE_ROLE = {'FOUNTAIN_BASIN': 'water'}
# Other inputs a preset sets (roles by name): a canopy or roof above its trunk or walls, a pool's water, uneven rock.
EXTRA = {
    'ONION_MINARET': {'Upper Role': 'exterior', 'Upper From': 5.2},
    'HOURGLASS_ROCK': {'Irregular': 0.08, 'Seed': 7},
    'POND_ISLAND': {'Pool Role': 'water'},
    'CONE_HUT': {'Upper Role': 'exterior', 'Upper From': 0.95},
    'THATCHED_HUT': {'Upper Role': 'exterior', 'Upper From': 1.3},
    'ROUND_TREE': {'Upper Role': 'grass', 'Upper From': 1.6},
    'PINE_TREE': {'Upper Role': 'grass', 'Upper From': 0.6},
    'HOLLOW_STUMP': {'Irregular': 0.1, 'Seed': 3},
}
# Words Find & Create matches on, beyond the shared revolve ones.
TAGS = {'PAGODA_TOWER': 'pagoda temple roof eaves storey bamboo terrace asian tower',
        'PAGODA_HALL': 'pagoda temple hall roof eaves cloud temples building',
        'ONION_MINARET': 'minaret onion dome tower scorch desert palace',
        'HOURGLASS_ROCK': 'hoodoo rock pillar platform hourglass waist overhang charmed ridge',
        'SANDSTONE_SPIRE': 'sandstone spire hoodoo strata canyon desert rock needle doctor shemp cliff town',
        'POND_ISLAND': 'floating island pond pool water keel sky lofty castle platform',
        'CONE_HUT': 'hut house cone roof thatch village tree tops',
        'THATCHED_HUT': 'hut house cone roof thatch swamp village beast makers',
        'LANTERN_POST': 'lantern post lamp marker pyramid cap tree tops',
        'ROUND_TREE': 'tree round broadleaf canopy forest bush summer forest',
        'PINE_TREE': 'tree pine fir conifer christmas tiers snow forest bentley',
        'HOLLOW_STUMP': 'stump trunk hollow tree tops giant log wood'}


def _same(current, value):
    try:
        return tuple(current) == tuple(value)
    except TypeError:
        return current == value


class _NB:
    """Node-building shorthand. Blender updates the whole tree after every setting a script changes, so a value
    that is already in place (a node at the origin, a default operation, an input already at its value) is not set
    again: the large groups build in about three quarters of the time. Sockets are addressed by name or identifier,
    never by position."""
    def __init__(self, ng):
        self.ng = ng

    def node(self, idname, loc=(0, 0), **kw):
        n = self.ng.nodes.new(idname)
        _english_items(n)
        if not _same(n.location, loc):
            n.location = loc
        for k, v in kw.items():
            if not _same(getattr(n, k), v):
                setattr(n, k, v)
        return n

    def feed(self, sock, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.ng.links.new(value, sock)
        elif not _same(sock.default_value, value):
            sock.default_value = value

    def math(self, op, a, b=None, loc=(0, 0)):
        n = self.node('ShaderNodeMath', loc, operation=op)
        self.feed(n.inputs['Value'], a)
        if b is not None:
            self.feed(core()._socket_by_identifier(n.inputs, 'Value_001'), b)     # the second operand, also where there is none
        return n.outputs['Value']

    def xyz(self, x, y, z, loc=(0, 0)):
        n = self.node('ShaderNodeCombineXYZ', loc)
        for axis, v in zip(('X', 'Y', 'Z'), (x, y, z)):
            self.feed(n.inputs[axis], v)
        return n.outputs['Vector']

    def sep(self, v, loc=(0, 0)):
        n = self.node('ShaderNodeSeparateXYZ', loc)
        self.feed(n.inputs['Vector'], v)
        return n.outputs


def make_group():
    """The current Revolve Profile group, reused when the file already has it."""
    return node_cache.current(MARKER, VERSION, GROUP, _build, 'revolve_%d' % VERSION)


def _build(ng):
    ng[MARKER] = VERSION
    ng.is_modifier = True
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')

    def inp(name, typ, default=None, lo=None, hi=None, desc=''):
        s = iface.new_socket(name, in_out='INPUT', socket_type=typ, parent=panel)
        if default is not None:
            s.default_value = default
        if lo is not None:
            s.min_value, s.max_value = lo, hi
        s.description = desc
        return s
    roles = contract.ROLES
    panel = core()._iface_panel(ng, 'Shape', 'The polygon the profile is turned into', False)
    inp('Sides', 'NodeSocketInt', 8, 3, 64, 'Polygon sides. Spyro towers use 8; basins 12; large courts 16')
    inp('Rotation (degrees)', 'NodeSocketFloat', 0.0, -360.0, 360.0, 'Turn the polygon so a corner or a flat side faces +X')
    inp('Flip Faces', 'NodeSocketBool', False, desc='Turn every face over. Normally not needed: the drawing '
        'direction of the profile already decides which side each strip faces')
    panel = core()._iface_panel(ng, 'Roles', 'The surface role each kind of face gets', False)
    inp('Top Role', 'NodeSocketInt', roles.index('paving'), 0, len(roles) - 1,
        'Surface role of faces pointing up: ' + ', '.join(f'{i} {r}' for i, r in enumerate(roles)))
    inp('Side Role', 'NodeSocketInt', roles.index('rock'), 0, len(roles) - 1, 'Surface role of walls and slopes')
    inp('Centre Role', 'NodeSocketInt', -1, -1, len(roles) - 1,
        'Surface role of the faces meeting the axis (a fountain\'s water, a dais centre). -1: the same as Top or Side')
    inp('Pool Role', 'NodeSocketInt', -1, -1, len(roles) - 1,
        'Surface role of a floor at the foot of an inner wall (the profile comes down, then runs inward level): a '
        'basin\'s water round a fountain\'s pillar. -1: the same as Top')
    inp('Upper Role', 'NodeSocketInt', -1, -1, len(roles) - 1,
        'Surface role of every face whose middle is above Upper From: a tree\'s canopy over its trunk, a hut\'s roof '
        'over its walls, snow above a snow line. Pool Role and Centre Role still come first. -1: none')
    inp('Upper From', 'NodeSocketFloat', 0.0, -1000.0, 1000.0,
        'Height in tiles, from the profile\'s 0, above which a face takes Upper Role (judged at the middle of the face)')
    panel = core()._iface_panel(ng, 'Rock', 'Uneven, leaning rock (a peak): every value 0 keeps the shape exactly '
                                'revolved', True)
    inp('Irregular', 'NodeSocketFloat', 0.0, 0.0, 0.6, 'How far each column of points round the shape moves in or out '
        '(a fraction of its radius), the same all the way up, so the shell can never fold')
    inp('Seed', 'NodeSocketInt', 0, 0, 1000000, 'Another arrangement of the Irregular columns')
    inp('Lean', 'NodeSocketFloat', 0.0, 0.0, 0.9, 'How far the top drifts off centre, as a fraction of the widest '
        'radius (never more than the shape is tall); each ring moves in proportion to its height')
    inp('Lean Direction (degrees)', 'NodeSocketFloat', 0.0, -720.0, 720.0, 'Which way the top drifts (0: +X)')
    inp('Stretch', 'NodeSocketFloat', 1.0, 0.3, 4.0, 'Plan shape: above 1 longer along X (and narrower along Y), '
        'below 1 the other way')
    panel = core()._iface_panel(ng, 'Surface', 'Vertex colour, shading, tile size and material', True)
    inp('Tint', 'NodeSocketColor', (0.5, 0.5, 0.5, 1.0), desc='Base vertex colour (0.5 grey is neutral in PS1 encoding)')
    inp('Shade Underside', 'NodeSocketFloat', 0.65, 0.0, 1.0, 'Tint multiplier for faces that point downward; '
        'faces between level and down are blended')
    inp('Tile Size', 'NodeSocketFloat', 2.048, 0.001, 2048.0, 'Scene units per tile, for the UVs')
    inp('Material', 'NodeSocketMaterial')

    b = _NB(ng)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode
    # socket in the middle of Merge by Distance). Compare keeps one 'A' and one 'B' available for its data type, so
    # those names are unambiguous.
    gi = b.node('NodeGroupInput', (-1600, 0)).outputs
    go = b.node('NodeGroupOutput', (1900, 0))
    curve = gi['Geometry']

    def named(name, kind='FLOAT', loc=(0, 0)):
        n = b.node('GeometryNodeInputNamedAttribute', loc, data_type=kind)
        n.inputs['Name'].default_value = name
        return n.outputs['Attribute']

    def store(geo, name, value, kind='FLOAT', loc=(0, 0)):
        n = b.node('GeometryNodeStoreNamedAttribute', loc, data_type=kind, domain='POINT')
        n.inputs['Name'].default_value = name
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Value'], value)
        return n.outputs['Geometry']

    def sample(geo, value, index, kind='FLOAT', loc=(0, 0)):
        n = b.node('GeometryNodeSampleIndex', loc, data_type=kind, domain='POINT')
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Value'], value)
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']

    def clamp(x, lo, hi, loc=(0, 0)):
        return b.math('MINIMUM', b.math('MAXIMUM', x, lo, loc), hi, loc)

    count = b.node('GeometryNodeAttributeDomainSize', (-1300, 300), component='CURVE')
    b.feed(count.inputs['Geometry'], curve)
    P = count.outputs['Point Count']
    tile = b.math('MAXIMUM', gi['Tile Size'], 1e-6, (-1300, 500))
    sides = b.math('MAXIMUM', gi['Sides'], 3.0, (-1300, 650))
    eps = b.math('MULTIPLY', tile, 0.001, (-1300, 800))
    pos = b.node('GeometryNodeInputPosition', (-850, 350)).outputs['Position']
    length = b.node('GeometryNodeSplineParameter', (-850, 550))

    # halvings a ring may take: while the points round still halve evenly and leave 4 or more (three at most)
    hmax = 0.0
    ok = 1.0
    for j in range(1, 4):
        ok = b.math('MULTIPLY', ok, b.math('MULTIPLY', b.math('LESS_THAN', b.math('MODULO', sides, float(2 ** j), (3200, 1800 + 150 * j)),
                                                              0.5, (3350, 1800 + 150 * j)),
                                           b.math('GREATER_THAN', b.math('DIVIDE', sides, float(2 ** j), (3200, 1900 + 150 * j)),
                                                  3.5, (3350, 1900 + 150 * j)), (3500, 1800 + 150 * j)), (3650, 1800 + 150 * j))
        hmax = b.math('ADD', hmax, ok, (3800, 1800 + 150 * j))
    # Rings: one per profile point, as the levels build a revolved piece, except on a segment reaching the axis
    # (the fan a radius-0 ring collapses into): that segment is cut into rings about a tile apart across, and a ring
    # narrower than the points round it want halves them (ring-step: one triangle wedge per removed point), so a
    # wide floor, dome or roof steps in to a small fan instead of one fan of long spokes. A segment reaching less than
    # a tile and a half across keeps its one fan (a tall thin tip too: rings up it would be too small for their
    # points). The rings are a table of points, one per grid row: profile point i is
    # duplicated once per ring its segment holds (Duplicate Elements keeps them in order), the copy k of c standing
    # k / c of the way to point i + 1.
    table = b.node('GeometryNodePoints', (-1300, 1000))
    b.feed(table.inputs['Count'], P)
    ti = b.node('GeometryNodeInputIndex', (-1300, 1150)).outputs['Index']
    tj = b.math('MINIMUM', b.math('ADD', ti, 1.0, (-1150, 1150)), b.math('SUBTRACT', P, 1.0, (-1150, 1300)), (-1000, 1150))
    pa = b.sep(sample(curve, pos, ti, 'FLOAT_VECTOR', (-1000, 1000)), (-850, 1000))
    pb = b.sep(sample(curve, pos, tj, 'FLOAT_VECTOR', (-1000, 850)), (-850, 850))
    ra, rb = b.math('ABSOLUTE', pa['X'], None, (-700, 1000)), b.math('ABSOLUTE', pb['X'], None, (-700, 850))
    dr, dz = b.math('SUBTRACT', rb, ra, (-550, 1000)), b.math('SUBTRACT', pb['Z'], pa['Z'], (-550, 850))
    # how far the segment reaches across (its rings' radii span this); a steep tip is short across however tall
    across = b.math('ABSOLUTE', dr, None, (-100, 950))
    last = b.math('GREATER_THAN', ti, b.math('SUBTRACT', P, 1.5, (-550, 1300)), (-400, 1300))
    to_axis = b.math('MAXIMUM', b.math('LESS_THAN', ra, eps, (-400, 1150)), b.math('LESS_THAN', rb, eps, (-400, 1200)),
                     (-250, 1150))
    fan = b.math('MULTIPLY', to_axis, b.math('SUBTRACT', 1.0, last, (-250, 1300)), (-100, 1150))
    # a fan of more than 12 points also gets rings enough to halve to 12 or fewer (a 32-sided spire's tip: 32, 16, 8
    # round, however short the tip); a fan of 12 or fewer keeps its one fan when the segment is short (the measured
    # 8-sided spire)
    to_twelve = clamp(b.math('CEIL', b.math('LOGARITHM', b.math('DIVIDE', sides, 12.0, (50, 1150)), 2.0, (200, 1150)), None,
                             (350, 1150)), 0.0, hmax, (500, 1150))
    rings_in = b.math('MAXIMUM', b.math('ROUND', b.math('DIVIDE', across, tile, (50, 1000)), None, (200, 1000)),
                      b.math('ADD', to_twelve, b.math('GREATER_THAN', to_twelve, 0.5, (350, 1300)), (500, 1300)), (350, 1000))
    rings_in = clamp(rings_in, 1.0, float(MAX_FAN_RINGS), (420, 1000))
    c = b.node('GeometryNodeSwitch', (500, 1000), input_type='FLOAT')
    b.feed(c.inputs['Switch'], b.math('GREATER_THAN', fan, 0.5, (350, 1150)))
    b.feed(c.inputs['False'], 1.0)
    b.feed(c.inputs['True'], rings_in)
    tab = store(table.outputs['Points'], 'rv_c', c.outputs['Output'], loc=(650, 1000))
    tab = store(tab, 'rv_i', ti, loc=(800, 1000))
    tab = store(tab, 'rv_fan', fan, loc=(950, 1000))
    prev_fan = sample(tab, named('rv_fan', loc=(950, 1150)), b.math('MAXIMUM', b.math('SUBTRACT', ti, 1.0, (950, 1300)), 0.0,
                                                                  (1050, 1300)), loc=(1100, 1150))
    prev_fan = b.math('MULTIPLY', prev_fan, b.math('GREATER_THAN', ti, 0.5, (1100, 1300)), (1250, 1150))
    tab = store(tab, 'rv_prev_fan', prev_fan, loc=(1250, 1000))
    # Pool: a segment running inward level, right after one coming down (an inner wall): a basin's floor or water.
    # Its rings, and the first ring of the segment after (its inner edge), carry it, as a fan's do.
    tprev = b.math('MAXIMUM', b.math('SUBTRACT', ti, 1.0, (-1150, 1450)), 0.0, (-1000, 1450))
    pp = b.sep(sample(curve, pos, tprev, 'FLOAT_VECTOR', (-1000, 1600)), (-850, 1600))
    falls = b.math('MULTIPLY', b.math('LESS_THAN', b.math('SUBTRACT', pa['Z'], pp['Z'], (-700, 1600)),
                                      b.math('MULTIPLY', eps, -1.0, (-700, 1750)), (-550, 1600)),
                   b.math('GREATER_THAN', ti, 0.5, (-550, 1750)), (-400, 1600))
    level_in = b.math('MULTIPLY', b.math('LESS_THAN', b.math('ABSOLUTE', dz, None, (-400, 1750)), eps, (-250, 1750)),
                      b.math('LESS_THAN', dr, b.math('MULTIPLY', eps, -1.0, (-400, 1900)), (-250, 1900)), (-100, 1750))
    pool = b.math('MULTIPLY', b.math('MULTIPLY', falls, level_in, (50, 1750)), b.math('SUBTRACT', 1.0, last, (50, 1900)),
                  (200, 1750))
    tab = store(tab, 'rv_pool', pool, loc=(1250, 850))
    prev_pool = sample(tab, named('rv_pool', loc=(950, 1450)), b.math('MAXIMUM', b.math('SUBTRACT', ti, 1.0, (950, 1600)),
                                                                     0.0, (1050, 1600)), loc=(1100, 1450))
    prev_pool = b.math('MULTIPLY', prev_pool, b.math('GREATER_THAN', ti, 0.5, (1100, 1600)), (1250, 1450))
    tab = store(tab, 'rv_prev_pool', prev_pool, loc=(1250, 700))
    dup = b.node('GeometryNodeDuplicateElements', (1400, 1000), domain='POINT')
    b.feed(dup.inputs['Geometry'], tab)
    b.feed(dup.inputs['Amount'], named('rv_c', loc=(1300, 1150)))
    rows_tab = store(dup.outputs['Geometry'], 'rv_k', dup.outputs['Duplicate Index'], loc=(1550, 1000))
    rows_count = b.node('GeometryNodeAttributeDomainSize', (1700, 1000), component='POINTCLOUD')
    b.feed(rows_count.inputs['Geometry'], rows_tab)
    rings = rows_count.outputs['Point Count']

    # each row's ring: its place between its two profile points, its radius and arc length, how many times its points
    # halve, and whether it belongs to a fan (the Centre Role's faces)
    ri = b.node('GeometryNodeInputIndex', (1700, 1300)).outputs['Index']
    r_i, r_k, r_c = named('rv_i', loc=(1850, 1300)), named('rv_k', loc=(1850, 1450)), named('rv_c', loc=(1850, 1600))
    r_j = b.math('MINIMUM', b.math('ADD', r_i, 1.0, (2000, 1300)), b.math('SUBTRACT', P, 1.0, (2000, 1450)), (2150, 1300))
    r_f = b.math('DIVIDE', r_k, b.math('MAXIMUM', r_c, 1.0, (2000, 1600)), (2150, 1600))
    qa = sample(curve, pos, r_i, 'FLOAT_VECTOR', (2300, 1300))
    qb = sample(curve, pos, r_j, 'FLOAT_VECTOR', (2300, 1450))
    mixed = b.node('ShaderNodeMix', (2450, 1350), data_type='VECTOR')
    b.feed(mixed.inputs['Factor'], r_f)
    b.feed(mixed.inputs['A'], qa)
    b.feed(mixed.inputs['B'], qb)
    arc_a = sample(curve, length.outputs['Length'], r_i, loc=(2300, 1600))
    arc_b = sample(curve, length.outputs['Length'], r_j, loc=(2300, 1750))
    r_arc = b.math('ADD', arc_a, b.math('MULTIPLY', b.math('SUBTRACT', arc_b, arc_a, (2450, 1700)), r_f, (2600, 1700)),
                   (2750, 1700))
    rows_tab = store(rows_tab, 'rv_pos', mixed.outputs['Result'], 'FLOAT_VECTOR', (2600, 1000))
    rows_tab = store(rows_tab, 'rv_arc', r_arc, loc=(2750, 1000))
    row_r = b.math('ABSOLUTE', b.sep(mixed.outputs['Result'], (2600, 1350))['X'], None, (2750, 1350))
    on_axis_row = b.math('LESS_THAN', row_r, eps, (2900, 1350))
    in_fan = b.math('MAXIMUM', named('rv_fan', loc=(2750, 1500)),
                    b.math('MULTIPLY', named('rv_prev_fan', loc=(2750, 1650)), b.math('LESS_THAN', r_k, 0.5, (2900, 1650)),
                           (3050, 1650)), (3050, 1500))
    rows_tab = store(rows_tab, 'rv_in_fan', b.math('MAXIMUM', in_fan, on_axis_row, (3200, 1500)), loc=(2900, 1000))
    in_pool = b.math('MAXIMUM', named('rv_pool', loc=(2750, 1800)),
                     b.math('MULTIPLY', named('rv_prev_pool', loc=(2750, 1950)), b.math('LESS_THAN', r_k, 0.5, (2900, 1950)),
                            (3050, 1950)), (3050, 1800))
    rows_tab = store(rows_tab, 'rv_in_pool', in_pool, loc=(2900, 850))
    # a fan ring narrower than its points want (an edge under 0.6 tile) halves, by one a ring at most from the rings
    # either side
    edge = b.math('MULTIPLY', b.math('MULTIPLY', row_r, 2.0, (3200, 2500)),
                  b.math('SINE', b.math('DIVIDE', math.pi, sides, (3200, 2650)), None, (3350, 2650)), (3500, 2500))
    need = b.math('CEIL', b.math('LOGARITHM', b.math('MAXIMUM', b.math('DIVIDE', b.math('MULTIPLY', tile, 0.6, (3500, 2650)),
                                                                        b.math('MAXIMUM', edge, 1e-9, (3650, 2500)), (3800, 2500)),
                                                         1e-6, (3950, 2500)), 2.0, (4100, 2500)), None, (4250, 2500))
    need = b.math('MULTIPLY', clamp(need, 0.0, hmax, (4400, 2500)), named('rv_fan', loc=(4400, 2650)), (4550, 2500))
    # the ring at a fan's first point (k = 0, the rim the strip below shares) keeps every point
    rim = b.math('MULTIPLY', b.math('LESS_THAN', r_k, 0.5, (4550, 2650)),
                 b.math('GREATER_THAN', row_r, eps, (4550, 2800)), (4700, 2650))
    need = b.math('MULTIPLY', need, b.math('SUBTRACT', 1.0, rim, (4700, 2800)), (4850, 2500))
    # a row on the axis is one point whatever its count: it must not hold the rings beside it back from halving
    # (the tip of a 32-sided spire would otherwise stop at 16 round, or go back up to 32 just under it)
    need = b.math('MAXIMUM', need, b.math('MULTIPLY', on_axis_row, hmax, (4850, 2650)), (5000, 2650))
    rows_tab = store(rows_tab, 'rv_need', need, loc=(3050, 1000))
    h_ring = hmax
    last_row = b.math('SUBTRACT', rings, 1.0, (5000, 2900))
    for off in range(-3, 4):
        near = sample(rows_tab, named('rv_need', loc=(5000, 2500 + 100 * off)),
                      clamp(b.math('ADD', ri, float(off), (5150, 2500 + 100 * off)), 0.0, last_row, (5300, 2500 + 100 * off)),
                      loc=(5450, 2500 + 100 * off))
        h_ring = b.math('MINIMUM', h_ring, b.math('ADD', near, float(abs(off)), (5600, 2500 + 100 * off)), (5750, 2500 + 100 * off))
    rows_tab = store(rows_tab, 'rv_h', h_ring, loc=(3200, 1000))

    grid = b.node('GeometryNodeMeshGrid', (-1000, 0))
    b.feed(grid.inputs['Vertices X'], b.math('ADD', gi['Sides'], 1, (-1200, -100)))
    b.feed(grid.inputs['Vertices Y'], rings)

    # Mesh Grid numbers its points Y-fastest: index = column * rings + ring
    idx = b.node('GeometryNodeInputIndex', (-1000, -300)).outputs['Index']
    row = b.math('MODULO', idx, rings, (-800, -300))
    col = b.math('FLOOR', b.math('DIVIDE', idx, rings, (-800, -450)), None, (-650, -450))
    # a ring that halves h times stands its columns on every 2^h-th point: the columns between collapse onto it, and
    # Merge by Distance closes them into wedges
    stride = b.math('POWER', 2.0, sample(rows_tab, named('rv_h', loc=(-800, -600)), row, loc=(-650, -600)), (-500, -600))
    col = b.math('MULTIPLY', b.math('FLOOR', b.math('ADD', b.math('DIVIDE', col, stride, (-500, -450)), 1e-4, (-350, -450)),
                                    None, (-200, -450)), stride, (-50, -450))

    at_xyz = b.sep(sample(rows_tab, named('rv_pos', 'FLOAT_VECTOR', (-800, 150)), row, 'FLOAT_VECTOR', (-650, 300)), (-450, 300))
    px, pz = at_xyz['X'], at_xyz['Z']
    radius = b.math('ABSOLUTE', px, None, (-300, 300))
    row_arc = sample(rows_tab, named('rv_arc', loc=(-800, 550)), row, loc=(-650, 550))
    row_in_fan = sample(rows_tab, named('rv_in_fan', loc=(-800, 700)), row, loc=(-650, 700))

    frac = b.math('DIVIDE', col, gi['Sides'], (-450, -300))
    angle = b.math('ADD', b.math('MULTIPLY', frac, 2 * math.pi, (-300, -300)),
                   b.math('RADIANS', gi['Rotation (degrees)'], None, (-300, -450)), (-150, -300))
    # Rock: each column round the shape (the seam column is column 0 again) moves in or out by its own fraction, the
    # same on every ring, then the whole shell is sheared (Lean) and scaled in plan (Stretch). All three keep the
    # shell from folding: the columns only scale each wedge between them, and a shear or a scale is linear. Where
    # rings may halve their points (ring-step), only every 2^hmax-th column draws its own fraction and the columns
    # between take theirs in proportion, so a halved ring's long edge and the finer ring beside it move together.
    knot = b.math('POWER', 2.0, hmax, (-600, -1150))
    colw = b.math('FLOORED_MODULO', col, gi['Sides'], (-450, -1300))
    k0 = b.math('MULTIPLY', b.math('FLOOR', b.math('ADD', b.math('DIVIDE', colw, knot, (-450, -1150)), 1e-4, (-300, -1150)),
                                   None, (-150, -1150)), knot, (0, -1150))
    k1 = b.math('FLOORED_MODULO', b.math('ADD', k0, knot, (150, -1150)), gi['Sides'], (300, -1150))
    along = b.math('DIVIDE', b.math('SUBTRACT', colw, k0, (450, -1150)), knot, (600, -1150))

    def hashed(k, y):
        return b.math('FRACT', b.math('MULTIPLY', b.math('SINE', b.math('ADD', b.math('MULTIPLY', k, 12.9898, (-300, y)),
                                                                        b.math('MULTIPLY', gi['Seed'], 78.233, (-300, y - 150)),
                                                                        (-150, y)), None, (0, y)),
                                       43758.5453, (150, y)), None, (300, y))
    h0, h1 = hashed(k0, -1300), hashed(k1, -1450)
    mixed_h = b.math('ADD', h0, b.math('MULTIPLY', b.math('SUBTRACT', h1, h0, (450, -1450)), along, (600, -1450)), (750, -1450))
    jitter = b.math('ADD', 1.0, b.math('MULTIPLY', gi['Irregular'], b.math('SUBTRACT', b.math('MULTIPLY', mixed_h, 2.0, (900, -1450)),
                                                                           1.0, (1050, -1450)), (750, -1300)), (900, -1300))
    rough_r = b.math('MULTIPLY', radius, jitter, (1050, -1300))
    def stat(value, loc):
        n = b.node('GeometryNodeAttributeStatistic', loc, data_type='FLOAT', domain='POINT')
        b.feed(n.inputs['Geometry'], curve)
        b.feed(n.inputs['Attribute'], value)
        return n.outputs['Max']
    cp = b.sep(pos, (-450, -1600))
    r_max = stat(b.math('ABSOLUTE', cp['X'], None, (-300, -1600)), (-150, -1600))
    z_max = b.math('MAXIMUM', stat(cp['Z'], (-150, -1750)), eps, (0, -1750))
    # the top drifts Lean x the widest radius, but never further than the shape is tall (at most a 45-degree lean)
    drift = b.math('DIVIDE', b.math('MULTIPLY', b.math('MINIMUM', b.math('MULTIPLY', gi['Lean'], r_max, (150, -1600)), z_max,
                                                       (225, -1600)), pz, (300, -1600)),
                   z_max, (450, -1600))
    lean_dir = b.math('RADIANS', gi['Lean Direction (degrees)'], None, (450, -1750))
    stretch = b.math('MAXIMUM', gi['Stretch'], 0.01, (600, -1900))
    px_out = b.math('MULTIPLY', b.math('ADD', b.math('MULTIPLY', rough_r, b.math('COSINE', angle, None, (0, -200)), (150, -150)),
                                       b.math('MULTIPLY', drift, b.math('COSINE', lean_dir, None, (600, -1600)), (750, -1600)),
                                       (900, -1600)), stretch, (1050, -1600))
    py_out = b.math('DIVIDE', b.math('ADD', b.math('MULTIPLY', rough_r, b.math('SINE', angle, None, (0, -350)), (150, -300)),
                                     b.math('MULTIPLY', drift, b.math('SINE', lean_dir, None, (600, -1750)), (750, -1750)),
                                     (900, -1750)), b.math('SQRT', stretch, None, (750, -1900)), (1050, -1750))
    position = b.xyz(px_out, py_out, pz, (350, -250))
    marked = b.node('GeometryNodeStoreNamedAttribute', (400, 0), data_type='FLOAT', domain='POINT')
    marked.inputs['Name'].default_value = 'rv_fan_point'
    b.feed(marked.inputs['Geometry'], grid.outputs['Mesh'])
    b.feed(marked.inputs['Value'], row_in_fan)
    pooled = b.node('GeometryNodeStoreNamedAttribute', (475, 0), data_type='FLOAT', domain='POINT')
    pooled.inputs['Name'].default_value = 'rv_pool_point'
    b.feed(pooled.inputs['Geometry'], marked.outputs['Geometry'])
    b.feed(pooled.inputs['Value'], sample(rows_tab, named('rv_in_pool', loc=(-800, 850)), row, loc=(-650, 850)))
    setpos = b.node('GeometryNodeSetPosition', (550, 0))
    b.feed(setpos.inputs['Geometry'], pooled.outputs['Geometry'])
    b.feed(setpos.inputs['Position'], position)

    # UVs before welding: U = distance round this ring, V = distance along the profile, both in tiles
    u = b.math('DIVIDE', b.math('MULTIPLY', frac, b.math('MULTIPLY', radius, 2 * math.pi, (150, 150)), (300, 150)),
               gi['Tile Size'], (450, 150))
    v = b.math('DIVIDE', row_arc, gi['Tile Size'], (450, 300))
    uv = b.node('GeometryNodeStoreNamedAttribute', (750, 0), data_type='FLOAT2', domain='CORNER')
    uv.inputs['Name'].default_value = 'UVMap'
    b.feed(uv.inputs['Geometry'], setpos.outputs['Geometry'])
    # The row and column come from the point index: evaluate them on the points, then hand each corner its
    # point's value (on the corner domain, Index would be the corner number and scramble the UVs).
    on_points = b.node('GeometryNodeFieldOnDomain', (600, 350), data_type='FLOAT_VECTOR', domain='POINT')
    b.feed(on_points.inputs['Value'], b.xyz(u, v, 0.0, (600, 200)))
    b.feed(uv.inputs['Value'], on_points.outputs['Value'])

    # weld the seam column and collapse radius-0 rings into a triangle fan
    merge = b.node('GeometryNodeMergeByDistance', (950, 0))
    merge.inputs['Distance'].default_value = 0.0005
    b.feed(merge.inputs['Geometry'], uv.outputs['Geometry'])
    flip = b.node('GeometryNodeFlipFaces', (1100, 0))
    b.feed(flip.inputs['Mesh'], merge.outputs['Geometry'])
    b.feed(flip.inputs['Selection'], gi['Flip Faces'])

    nz = b.sep(b.node('GeometryNodeInputNormal', (1000, -400)).outputs['Normal'], (1150, -400))['Z']
    top = b.node('FunctionNodeCompare', (1300, -400), data_type='FLOAT', operation='GREATER_THAN')
    b.feed(top.inputs['A'], nz)
    top.inputs['B'].default_value = 0.7
    role_value = b.node('GeometryNodeSwitch', (1450, -400), input_type='INT')
    b.feed(role_value.inputs['Switch'], top.outputs['Result'])
    b.feed(role_value.inputs['False'], gi['Side Role'])
    b.feed(role_value.inputs['True'], gi['Top Role'])
    # Upper Role: a face whose middle (Position read on the face domain, the mean of its corners) is above Upper From
    # takes it in place of Top or Side; Pool Role and Centre Role are applied after it, so they still win
    zf = b.sep(b.node('GeometryNodeInputPosition', (1000, -1500)).outputs['Position'], (1150, -1500))['Z']
    above = b.math('GREATER_THAN', zf, b.math('MULTIPLY', gi['Upper From'], tile, (1150, -1650)), (1300, -1500))
    use_upper = b.math('MULTIPLY', above, b.math('GREATER_THAN', gi['Upper Role'], -0.5, (1300, -1650)), (1400, -1500))
    upper_value = b.node('GeometryNodeSwitch', (1500, -400), input_type='INT')
    b.feed(upper_value.inputs['Switch'], use_upper)
    b.feed(upper_value.inputs['False'], role_value.outputs['Output'])
    b.feed(upper_value.inputs['True'], gi['Upper Role'])
    # The faces of a segment reaching the axis (its fan, and the rings that now step in to it) take Centre Role when
    # it is set: every corner of the face is on such a segment's rings. Evaluated per point, then averaged onto each
    # face by the face-domain store.
    centre = b.node('GeometryNodeFieldOnDomain', (1450, -1000), data_type='FLOAT', domain='POINT')
    b.feed(centre.inputs['Value'], named('rv_fan_point', loc=(1300, -1000)))
    use_centre = b.math('MULTIPLY', b.math('GREATER_THAN', centre.outputs['Value'], 0.999, (1550, -1000)),
                        b.math('GREATER_THAN', gi['Centre Role'], -0.5, (1550, -1150)), (1650, -1000))
    # Pool Role, the same way: every corner on a pool segment's rings (Centre Role, when set, comes first)
    pool_pt = b.node('GeometryNodeFieldOnDomain', (1450, -1200), data_type='FLOAT', domain='POINT')
    b.feed(pool_pt.inputs['Value'], named('rv_pool_point', loc=(1300, -1200)))
    use_pool = b.math('MULTIPLY', b.math('GREATER_THAN', pool_pt.outputs['Value'], 0.999, (1550, -1200)),
                      b.math('GREATER_THAN', gi['Pool Role'], -0.5, (1550, -1350)), (1650, -1200))
    pool_value = b.node('GeometryNodeSwitch', (1550, -550), input_type='INT')
    b.feed(pool_value.inputs['Switch'], use_pool)
    b.feed(pool_value.inputs['False'], upper_value.outputs['Output'])
    b.feed(pool_value.inputs['True'], gi['Pool Role'])
    centre_value = b.node('GeometryNodeSwitch', (1650, -400), input_type='INT')
    b.feed(centre_value.inputs['Switch'], use_centre)
    b.feed(centre_value.inputs['False'], pool_value.outputs['Output'])
    b.feed(centre_value.inputs['True'], gi['Centre Role'])
    role = b.node('GeometryNodeStoreNamedAttribute', (1300, 0), data_type='INT', domain='FACE')
    role.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(role.inputs['Geometry'], flip.outputs['Mesh'])
    b.feed(role.inputs['Value'], centre_value.outputs['Output'])

    shade = b.node('ShaderNodeMapRange', (1300, -700))
    b.feed(shade.inputs['Value'], nz)
    shade.inputs['From Min'].default_value = -1.0
    shade.inputs['From Max'].default_value = 0.0
    b.feed(shade.inputs['To Min'], gi['Shade Underside'])
    shade.inputs['To Max'].default_value = 1.0
    grey = b.node('FunctionNodeCombineColor', (1450, -850))
    for channel in ('Red', 'Green', 'Blue'):
        b.feed(grey.inputs[channel], shade.outputs['Result'])
    grey.inputs['Alpha'].default_value = 1.0
    tint = b.node('ShaderNodeMix', (1550, -700), data_type='RGBA', blend_type='MULTIPLY')
    tint.inputs['Factor'].default_value = 1.0
    b.feed(tint.inputs['A'], gi['Tint'])
    b.feed(tint.inputs['B'], grey.outputs['Color'])
    store = b.node('GeometryNodeStoreNamedAttribute', (1550, 0), data_type='FLOAT_COLOR', domain='CORNER')
    store.inputs['Name'].default_value = 'Tint'
    b.feed(store.inputs['Geometry'], role.outputs['Geometry'])
    b.feed(store.inputs['Value'], tint.outputs['Result'])
    mat = b.node('GeometryNodeSetMaterial', (1750, 0))
    b.feed(mat.inputs['Geometry'], store.outputs['Geometry'])
    b.feed(mat.inputs['Material'], gi['Material'])
    tidy = b.node('GeometryNodeRemoveAttribute', (1850, 0))
    tidy.inputs['Name'].default_value = 'rv_fan_point'
    b.feed(tidy.inputs['Geometry'], mat.outputs['Geometry'])
    tidy2 = b.node('GeometryNodeRemoveAttribute', (1850, -150))
    tidy2.inputs['Name'].default_value = 'rv_pool_point'
    b.feed(tidy2.inputs['Geometry'], tidy.outputs['Geometry'])
    b.feed(go.inputs['Geometry'], tidy2.outputs['Geometry'])


def _selection_anchor(context):
    """World centre of the selected faces (or vertices) of the mesh in Edit Mode, and that mesh's tile."""
    ob = context.edit_object
    if ob is None or ob.type != 'MESH':
        return None, None
    import bmesh
    from . import edit_common as E
    bm = bmesh.from_edit_mesh(ob.data)
    faces = [f for f in bm.faces if f.select]
    pts = [ob.matrix_world @ f.calc_center_median() for f in faces] if faces else \
          [ob.matrix_world @ v.co for v in bm.verts if v.select]
    if not pts:
        return None, None
    centre = sum(pts, pts[0] * 0) / len(pts)
    if faces:                                # sit on the selected surface, not between its corners
        centre.z = min(p.z for p in pts)
    return centre, E.tile_of(context, ob)


def add_shell(context, label, profile, values, tile=None, location=None, matrix=None):
    """A Live Revolve Profile object: profile [(radius, height)] in tiles, drawn bottom to top, revolved by the
    group with these input values (by name; Tint, Tile Size and Material are filled in). Placed at location, or with
    matrix (a whole transform), and made active."""
    api = core()
    t = tile or api.tile_size(context)
    group = make_group()
    cu = bpy.data.curves.new(label + ' Profile', 'CURVE')
    cu.dimensions = '3D'
    spline = cu.splines.new('POLY')
    spline.points.add(len(profile) - 1)
    for point, (r, z) in zip(spline.points, profile):
        point.co = (r * t, 0.0, z * t, 1.0)
    ob = bpy.data.objects.new(label, cu)
    api._link(context, ob)
    if matrix is not None:
        ob.matrix_world = matrix
    else:
        ob.location = location if location is not None else context.scene.cursor.location
    ob['ps1_live_asset'] = ASSET_ID
    ob['ps1_piece_tile'] = t
    mod = ob.modifiers.new(GROUP, 'NODES')
    mod.node_group = group
    from . import ps1_modifier_ui
    ps1_modifier_ui(mod)
    mod.show_in_editmode = True
    st = context.scene.ps1_settings
    neutral = 0.5 if st.encoding == 'PS1' else 1.0
    full = {'Tint': (neutral, neutral, neutral, 1.0), 'Tile Size': t,
            'Material': st.atlas_material or api.ensure_preview_material('Tint', st.encoding)}
    full.update(values)
    for name, value in full.items():
        api.gn_set(mod, api._iface_identifier(group, name), value)
    ob.update_tag()
    api._activate(context, ob)
    return ob


def preset_values(key, sides=0):
    """(label, profile, the group's input values by name) for a preset; `sides` 0 keeps the preset's own, and 1 or 2
    give 3: fewer sides build no shell, and the group's own minimum of 3 does not hold a value set from Python."""
    label, _desc, own_sides, rotation, profile, top_role, side_role = PRESETS[key]
    centre_role = CENTRE_ROLE.get(key)
    values = {'Sides': max(3, sides) if sides else own_sides, 'Rotation (degrees)': rotation,
              'Top Role': contract.ROLES.index(top_role), 'Side Role': contract.ROLES.index(side_role),
              'Centre Role': contract.ROLES.index(centre_role) if centre_role else -1}
    for name, value in EXTRA.get(key, {}).items():
        values[name] = contract.ROLES.index(value) if name.endswith('Role') else value
    return label, profile, values


class PS1_OT_live_revolve_add(bpy.types.Operator):
    """Add a live revolved shell (tower, plinth, ring wall, basin, pillar or mound). Tab edits its profile:
move a point sideways to change that ring's radius, up or down to change its height, E to add a ring.
In Edit Mode it is placed on the selected faces, and Bake and Join welds it into that mesh with the floor re-cut
round its base"""
    bl_idname = 'ps1.live_revolve_add'
    bl_label = 'Add Live Revolve Profile'
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name='Shape', items=[(k, v[0], v[1]) for k, v in PRESETS.items()], default='SPIRE')
    sides: IntProperty(name='Sides', default=0, min=0, max=64, description="0: the shape's usual sides (3 at the least)")
    edit_profile: BoolProperty(name='Edit Profile', default=False,
                               description='Enter Edit Mode on the profile straight away')

    @classmethod
    def poll(cls, context):
        if context.mode in {'OBJECT', 'EDIT_MESH'}:
            return True
        cls.poll_message_set('Works in Object Mode (adds at the 3D cursor) or mesh Edit Mode (starts on the selected '
                             'faces)')
        return False

    def execute(self, context):
        label, profile, values = preset_values(self.preset, self.sides)
        location, tile = (None, None)
        source = None
        if context.mode == 'EDIT_MESH':
            location, tile = _selection_anchor(context)
            if location is None:
                self.report({'WARNING'}, 'No faces are selected. Select the faces to place it on (Face Select, 3), or '
                                        'Tab to Object Mode to add it at the 3D cursor')
                return {'CANCELLED'}
            source = context.edit_object
            bpy.ops.object.mode_set(mode='OBJECT')
        ob = add_shell(context, label, profile, values, tile=tile,
                       location=location if location is not None else context.scene.cursor.location)
        ob['ps1_revolve_preset'] = self.preset
        joins = ''
        if source is not None:
            # started on the faces of a mesh: Bake and Join welds it into that mesh, the floor re-cut round its base
            from .live_from_edges import ATTACH
            ob[ATTACH] = source
            joins = f'; Bake and Join welds it into {source.name}'
        if self.edit_profile:
            bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'}, f'{label}: Tab to edit the profile (X = radius, Z = height){joins}')
        return {'FINISHED'}


def register():
    bpy.utils.register_class(PS1_OT_live_revolve_add)


def unregister():
    bpy.utils.unregister_class(PS1_OT_live_revolve_add)
