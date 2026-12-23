# SPDX-License-Identifier: GPL-3.0-or-later
"""Individual native-node props. Geometry and controls survive without the add-on."""

import math

import bpy
from bpy.props import EnumProperty

from . import contract
from . import node_cache
from .package import core

VERSION = 14  # 3: triangle-fan caps instead of n-gons; 4: no cap inside or under another section;
              # 5: eave-ring UVs on the points, in the cone sections' 0-1 convention (no fixed tile size);
              # 6: Battlement: a crenellated top (walkway ring, inner fan, merlons on alternate sides) in place of the roof;
              # 7: the inputs are grouped into panels (no input or value changed);
              # 8: where a wider or narrower section meets another (pedestal base, cap and cap tiers, the tower's
              #    foot) a flat ring of quads joins their rims, so the prop is one welded shell with no T-junction,
              #    no fan hidden under the column and no hole under or between cap tiers; a Roof Top Radius roof keeps
              #    its flat top (it was open);
              # 9: Roof and Battlement are the check boxes in their panels' headers (Blender 5.2 panel toggles; no
              #    input or value changed);
              # 10: with more than 12 sides a pointed roof and a flat top step in through rings that halve their
              #     points (ring-step) to 12 or fewer round the tip, instead of one fan of long thin triangles; 12 sides
              #     or fewer are as before
              # 11: lengths in tiles with a Tile Size input (older pieces are converted on refresh: the same size);
              #     surface roles as inputs (Roles panel: their defaults are the roles before); Tower: Roof Rows (rows
              #     up a cone roof) and Eave Drop (the eave's edge lower than the body's top, the Add Tower presets);
              #     at Roof Rows 1 and Eave Drop 0 every tower builds as before
              # 12: nothing lies within the T-junction distance (0.02 tile) of what it does not join. The body's rim
              #     stays ROOF_CLEAR inside the roof and the roof's first ring as far off the eave: a dome's Eave Drop is
              #     measured against the faceted dome (its first band's chord stands lower over the rim than the curve),
              #     the eave drops no further than leaves those clear, nor half way to a wall narrowing up to the rim,
              #     and a roof too low to clear the rim with no drop lifts its edge above it (by at most ROOF_CLEAR). An
              #     overhang under OVERHANG_LEAST is none, no roof is lower than ROOF_LEAST and its rows no shorter than
              #     ROW_LEAST; rims within STEP_LEAST of each other are one (a foot, base or cap tier), a cap tier or
              #     battlement walkway is no thinner, and no rim narrower than its Sides can space STEP_LEAST apart (a
              #     Roof Top Radius under that is none; under a dome, the dome's top ring too); a top narrower than
              #     RING_LEAST keeps its fan. Every preset builds as before
              # 14: Tower: Faces per Side (each flat side split into faces, 0: about one tile wide each), Band Course
              #     (the body's top row its own height, as Add Tower's measured towers have it) and Band Role. Towers
              #     from an older group keep Faces per Side 1 when the file refreshes, so every tower builds as before
# Booleans shown as the check box in their panel's header (Blender 5.2): each switches its panel's part on and off
TOGGLES = {'live_tower': ('Roof', 'Battlement'), 'live_pedestal': ()}
KINDS = [('live_tower', 'Live Tower', 'Low-poly tower shell with a tapered roof'),
         ('live_pedestal', 'Live Pedestal', 'Column with independently sized base and cap')]

# The modifier shows the inputs in these panels per kind (title, hint, starts closed, inputs in the order shown).
PANELS = {
    'live_tower': (
        ('Body', 'The shaft of the tower: sides, radius, height and the rows up it', False,
         ('Sides', 'Faces per Side', 'Radius', 'Height', 'Rows', 'Band Course', 'Body Top Scale')),
        ('Foot', 'A wider base the tower stands on', False,
         ('Foot Radius', 'Foot Height')),
        ('Roof', 'The cone or dome on top. Off: a flat top', False,
         ('Roof', 'Roof Height', 'Roof Overhang', 'Eave Drop', 'Roof Rows', 'Roof Top Radius', 'Dome Roof')),
        ('Battlement', 'A crenellated top in place of the roof', False,
         ('Battlement', 'Merlon Height', 'Parapet Thickness')),
        ('Roles', 'The surface role each part gets: ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES)),
         True, ('Wall Role', 'Band Role', 'Foot Role', 'Roof Role', 'Top Role')),
        ('Surface', 'Vertex colour, tile size and material', True,
         ('Tint Scale', 'Tile Size', 'Material'))),
    'live_pedestal': (
        ('Column', 'The shaft: sides, radius, height and the rows up it', False,
         ('Sides', 'Radius', 'Height', 'Rows')),
        ('Base', 'The wider block the column stands on', False,
         ('Base Radius', 'Base Height')),
        ('Cap', 'The block on top of the column', False,
         ('Cap Radius', 'Cap Height', 'Cap Tiers')),
        ('Roles', 'The surface role each part gets: ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES)),
         True, ('Column Role', 'Base Role', 'Cap Role')),
        ('Surface', 'Vertex colour, tile size and material', True,
         ('Tint Scale', 'Tile Size', 'Material'))),
}
# Inputs that are lengths, in tiles since version 11 (scene units before): the group multiplies them by Tile Size.
LENGTHS = {'Radius', 'Height', 'Band Course', 'Foot Radius', 'Foot Height', 'Roof Height', 'Roof Overhang', 'Eave Drop',
           'Roof Top Radius', 'Merlon Height', 'Parapet Thickness', 'Base Radius', 'Base Height', 'Cap Radius',
           'Cap Height'}
# (input, default role) per kind: the roles each part had before they were inputs
ROLE_INPUTS = {'live_tower': (('Wall Role', 'rock'), ('Band Role', 'rock'), ('Foot Role', 'paving'),
                              ('Roof Role', 'exterior'), ('Top Role', 'paving')),
               'live_pedestal': (('Column Role', 'rock'), ('Base Role', 'paving'), ('Cap Role', 'paving'))}
TILE = 2.048            # the tile the older scene-unit defaults were written for
ROW_LEAST = 0.1         # tiles: a roof row is never shorter than this (Roof Rows gives way)
ROOF_CLEAR = 0.03       # tiles: the body's rim stays this far inside the roof (past the 0.02-tile T-junction distance)
OVERHANG_LEAST = 0.03   # tiles: a narrower Roof Overhang is none (the roof sits on the body's rim)
ROOF_LEAST = ROOF_CLEAR / math.sin(math.pi / 8)  # tiles (0.078): no lower roof (the dome's first band clears the eave)
STEP_LEAST = 0.03       # tiles: two rims closer than this are one (the foot, base or cap tiers); a cap tier or a
                        # battlement's walkway is no thinner, and a rim no narrower than its Sides can space this far apart
RING_LEAST = 0.25       # tiles: a top narrower than this keeps its fan with more than 12 sides (no ring-step)
STEP_ROW_LEAST = 0.025  # tiles: a pointed roof steps in through no more rings than leave each of their rows this tall
                        # (on the lowest roof, ROOF_LEAST, two halvings are still allowed: every tower up to 32 points
                        # round builds as before)
FACES_MOST = 8          # Faces per Side at most (0, automatic: about one tile wide each, at most this many)


def make_group(kind):
    if kind not in {item[0] for item in KINDS}:
        raise ValueError(kind)
    for group in bpy.data.node_groups:
        if group.get('ps1_live_prop') == VERSION and group.get('ps1_live_prop_kind') == kind and node_cache.reusable_output(group):
            return group
    return node_cache.built(dict((k, label) for k, label, _ in KINDS)[kind], lambda group: _build(group, kind),
                            'prop_%s_%d' % (kind, VERSION))


def _build(group, kind):
    api = core()
    group['ps1_live_prop'] = VERSION
    group['ps1_live_prop_kind'] = kind
    group.is_modifier = True
    group.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    # A mesh carrier supplies the transform, but its vertices are deliberately unused.
    lo, hi = 0.005, 500.0               # lengths in tiles (0.01 to 1000 scene units at Spyro scale)
    specs = [('Sides', 'NodeSocketInt', 8, 4, 32),
             ('Radius', 'NodeSocketFloat', 1.0, lo, hi),
             ('Height', 'NodeSocketFloat', 3.0, lo, hi),
             ('Rows', 'NodeSocketInt', 3, 1, 64)]
    if kind == 'live_tower':
        specs += [('Faces per Side', 'NodeSocketInt', 0, 0, FACES_MOST),
                  ('Band Course', 'NodeSocketFloat', 0.0, 0, hi),
                  ('Body Top Scale','NodeSocketFloat',1.0,.05,2),
                  ('Foot Radius','NodeSocketFloat',1.25,lo,hi),('Foot Height','NodeSocketFloat',0.0,0,hi),
                  ('Dome Roof','NodeSocketBool',False,None,None),('Roof', 'NodeSocketBool', True, None, None),
                  ('Roof Height', 'NodeSocketFloat', 1.0, lo, hi),
                  ('Roof Overhang', 'NodeSocketFloat', 0.125, 0, hi),
                  ('Eave Drop', 'NodeSocketFloat', 0.0, 0, hi),
                  ('Roof Rows', 'NodeSocketInt', 1, 1, 16),
                  ('Roof Top Radius', 'NodeSocketFloat', 0.0, 0, hi),
                  ('Battlement', 'NodeSocketBool', False, None, None),
                  ('Merlon Height', 'NodeSocketFloat', 0.5, lo, hi),
                  ('Parapet Thickness', 'NodeSocketFloat', 0.375, lo, hi)]
    else:
        specs += [('Base Radius', 'NodeSocketFloat', 1.25, lo, hi),
                  ('Base Height', 'NodeSocketFloat', 0.25, lo, hi),
                  ('Cap Radius', 'NodeSocketFloat', 1.25, lo, hi),
                  ('Cap Height', 'NodeSocketFloat', 0.25, lo, hi),
                  ('Cap Tiers','NodeSocketInt',1,1,6)]
    specs += [(name, 'NodeSocketInt', contract.ROLES.index(role), 0, len(contract.ROLES) - 1)
              for name, role in ROLE_INPUTS[kind]]
    specs += [('Tint Scale', 'NodeSocketFloat', 0.5, 0, 1),
              ('Tile Size', 'NodeSocketFloat', TILE, 0.001, 2048.0),
              ('Material', 'NodeSocketMaterial', None, None, None)]
    notes = {'Battlement': 'A crenellated top instead of the roof: a walkway ring round an inner floor, '
                           'merlons on alternate sides sharing the rim, one open shell (Lofty Castle, '
                           'Haunted Towers)',
             'Faces per Side': 'Faces across each flat side of the tower (and its foot, roof and top): 1 is one face '
                               'a side; 0 is automatic, about one tile wide each (at most 8), as Spyro builds a wide '
                               'square tower. A face on the atlas shows one whole tile, so a wide face stretches it',
             'Band Course': 'How tall the body\'s top row is (tiles), with the other Rows sharing the rest of the '
                            'Height: the shorter course under the eave of the measured towers. 0: every row as tall. '
                            'Needs 2 or more Rows; no row is left thinner than 0.03 tile',
             'Band Role': 'Surface role of the band course (and a flat top over it): its own atlas tile',
             'Merlon Height': 'How far the merlons stand above the walkway',
             'Parapet Thickness': 'Width of the walkway ring from the rim inwards; the merlons stand on it',
             'Eave Drop': 'How far the roof\'s edge hangs below the top of the body (tiles): the eave slopes down and '
                          'out to it, as the Spyro towers\' roofs do. Needs a Roof Overhang; at most half the Height, '
                          'and never so far that the roof comes within 0.03 tile of the body\'s rim',
             'Roof Overhang': 'How far the roof reaches out past the top of the body (tiles). Under 0.03 tile none: '
                              'the roof sits on the rim. A roof too low to clear the rim lifts its edge a little',
             'Roof Rows': 'Rows of faces up a cone roof, from the eave to the tip (a dome keeps its four)',
             'Tile Size': 'Scene units per tile: the lengths are in tiles',
             'Wall Role': 'Surface role of the body (and the merlons\' faces)', 'Foot Role': 'Surface role of the foot',
             'Roof Role': 'Surface role of the roof and the eave under it',
             'Top Role': 'Surface role of the battlement\'s walkway and floor',
             'Column Role': 'Surface role of the column', 'Base Role': 'Surface role of the base',
             'Cap Role': 'Surface role of the cap and its tiers'}
    rows = [(name, typ, default, lo, hi,
             notes.get(name, 'Length in tiles (times Tile Size)' if name in LENGTHS else name))
            for name, typ, default, lo, hi in specs]
    api._iface_table(group, rows, PANELS[kind], TOGGLES[kind])
    b = api._NB(group)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode
    # socket in the middle of Transform Geometry and Merge by Distance).
    raw = b.node('NodeGroupInput', (-1000, 0)).outputs
    if kind == 'live_tower':
        # Faces per Side: every part is built with Sides x that many points round (`points`, what inputs['Sides']
        # gives below), then the points move onto the Sides flat sides (`flatten`, at the end), so the rims weld as
        # before. 0: about one tile wide each, from the body's side length, 1 to FACES_MOST.
        side = b.math('MULTIPLY', b.math('MULTIPLY', raw['Radius'], 2.0, (-1400, 1100)),
                      b.math('SINE', b.math('DIVIDE', math.pi, raw['Sides'], (-1500, 1150)), 0.0, (-1400, 1150)), (-1300, 1100))
        auto = b.math('MINIMUM', b.math('MAXIMUM', b.math('ROUND', side, 0.0, (-1200, 1100)), 1.0, (-1100, 1100)),
                      float(FACES_MOST), (-1000, 1100))
        asked = b.math('GREATER_THAN', raw['Faces per Side'], 0.5, (-1200, 1200))
        per_side = b.math('ADD', b.math('MULTIPLY', asked, raw['Faces per Side'], (-1100, 1200)),
                          b.math('MULTIPLY', b.math('SUBTRACT', 1.0, asked, (-1100, 1250)), auto, (-1000, 1250)), (-900, 1200))
        points = b.math('MULTIPLY', raw['Sides'], per_side, (-800, 1150))
    else:
        per_side, points = None, raw['Sides']

    class Scaled:
        """The group's inputs, lengths in scene units: each length input times Tile Size, made once. Sides is the
        points round each ring (Sides x Faces per Side on a tower)."""
        made = {}

        def __getitem__(self, name):
            if name == 'Sides':
                return points
            if name not in LENGTHS:
                return raw[name]
            if name not in self.made:
                self.made[name] = b.math('MULTIPLY', raw[name], raw['Tile Size'], (-850, 400 - 60 * len(self.made)))
            return self.made[name]
    inputs = Scaled()
    out = b.node('NodeGroupOutput', (1400, 0))
    add = lambda a, c: b.math('ADD', a, c)
    least = b.math('MULTIPLY', STEP_LEAST, raw['Tile Size'], (-850, 500))

    def snap(value, to, loc):
        """`value`, or `to` where the two are closer than STEP_LEAST: the ring between rims so close was a sliver, its
        vertices within the T-junction distance of the other rim's edges. Equal, the rims weld."""
        sw = b.node('GeometryNodeSwitch', loc, input_type='FLOAT')
        b.feed(sw.inputs['Switch'], b.math('LESS_THAN', b.math('ABSOLUTE', b.math('SUBTRACT', value, to, (loc[0] - 300, loc[1])),
                                                              0.0, (loc[0] - 200, loc[1])), least, (loc[0] - 100, loc[1])))
        b.feed(sw.inputs['False'], value)
        b.feed(sw.inputs['True'], to)
        return sw.outputs['Output']

    def rid(role):
        """A role: a name from contract.ROLES, or a role input's socket."""
        return contract.ROLES.index(role) if isinstance(role, str) else role

    def store(geo, name, typ, domain, value, loc):
        node = b.node('GeometryNodeStoreNamedAttribute', loc, data_type=typ, domain=domain)
        b.feed(node.inputs['Geometry'], geo)
        node.inputs['Name'].default_value = name
        b.feed(node.inputs['Value'], value)
        return node.outputs['Geometry']

    def section(bottom, top, height, z, rows, role, y, keep_top=False):
        """One cone section. Sections stand on the ground or on each other, so the bottom fan is never built; the
        top fan only where `keep_top` (a bool or field) says nothing sits on it."""
        cone = b.node('GeometryNodeMeshCone', (-700, y))
        cone.fill_type = 'TRIANGLE_FAN'   # no n-gons: a poked cap, as Spyro builds flat tops
        for name, value in [('Vertices', inputs['Sides']), ('Side Segments', rows),
                            ('Radius Bottom', bottom), ('Radius Top', top), ('Depth', height)]:
            b.feed(cone.inputs[name], value)
        geo = store(cone.outputs['Mesh'], 'UVMap', 'FLOAT2', 'CORNER', cone.outputs['UV Map'], (-450, y))
        zc = b.node('ShaderNodeSeparateXYZ', (-600, y - 200))
        b.feed(zc.inputs['Vector'], b.node('GeometryNodeInputPosition', (-750, y - 200)).outputs['Position'])
        at_bottom = b.math('LESS_THAN', zc.outputs['Z'], b.math('MULTIPLY', height, .0005))
        at_top = b.math('GREATER_THAN', zc.outputs['Z'], b.math('MULTIPLY', height, .9995))
        hide_top = b.math('MULTIPLY', at_top, b.math('SUBTRACT', 1.0, keep_top))
        cut = b.node('GeometryNodeDeleteGeometry', (-350, y - 200), domain='FACE', mode='ALL')
        b.feed(cut.inputs['Geometry'], geo)
        b.feed(cut.inputs['Selection'], b.math('MAXIMUM', at_bottom, hide_top))
        geo = cut.outputs['Geometry']
        geo = store(geo, 'ps1_surface_role', 'INT', 'FACE', rid(role), (-250, y))
        move = b.node('GeometryNodeTransform', (0, y))
        b.feed(move.inputs['Geometry'], geo)
        b.feed(move.inputs['Translation'], b.xyz(0, 0, z, (-200, y - 150)))
        return move.outputs['Geometry']

    halving = {}

    def ring_cap(rim, z_rim, z_tip, role, y, min_rows=1, rise=None):
        """A roof or a flat top from a rim of radius `rim` at height z_rim in to the axis at z_tip, with more than 12
        sides: rings that halve the points round, one halving a ring, to 12 or fewer round the tip (ring-step, as the
        Revolve Profile and the Live Room step in), so a wide many-sided roof is not one fan of long thin triangles.
        The rim keeps every point, so it welds to the section below; UVs as the cone sections have them."""
        sides = inputs['Sides']
        if 'halve' not in halving:      # the same for every cap (it depends on the points round alone): made once
            hmax, ok = 0.0, 1.0
            for j in range(1, 4):           # halvings while the count still halves evenly and leaves 4 or more
                even = b.math('LESS_THAN', b.math('MODULO', sides, float(2 ** j), (-1100, y - 150 * j)), 0.5, (-1000, y - 150 * j))
                enough = b.math('GREATER_THAN', b.math('DIVIDE', sides, float(2 ** j), (-1100, y - 150 * j - 75)), 3.5,
                                (-1000, y - 150 * j - 75))
                fits = b.math('MULTIPLY', even, enough, (-900, y - 150 * j))
                if per_side is not None:
                    # with more than one face a side, only halvings that keep the corners (Faces per Side a multiple of
                    # 2 ** j): a ring stepping in across a corner bent the faces there
                    corner = b.math('MAXIMUM', b.math('LESS_THAN', per_side, 1.5, (-1100, y - 150 * j - 110)),
                                    b.math('LESS_THAN', b.math('MODULO', per_side, float(2 ** j), (-1100, y - 150 * j - 130)), 0.5,
                                           (-1000, y - 150 * j - 130)), (-950, y - 150 * j - 110))
                    fits = b.math('MULTIPLY', fits, corner, (-900, y - 150 * j - 110))
                ok = b.math('MULTIPLY', ok, fits, (-800, y - 150 * j))
                hmax = b.math('ADD', hmax, ok, (-700, y - 150 * j))
            halve = b.math('MINIMUM', b.math('MAXIMUM', b.math('CEIL', b.math('LOGARITHM', b.math('DIVIDE', sides, 12.0, (-1100, y)),
                                                                               2.0, (-1000, y)), 0.0, (-900, y)), 0.0, (-800, y)),
                           hmax, (-700, y))
            halving['halve'] = halve
        halve = halving['halve']
        if rise is not None:
            # a pointed roof `rise` high: no more halvings than leave each of their rows STEP_ROW_LEAST tall (with
            # Faces per Side, more than 48 points round take a third, and on the lowest roof its fourth row stood
            # within the T-junction distance of a flat eave)
            fit = b.math('SUBTRACT', b.math('FLOOR', b.math('DIVIDE', rise, b.math('MULTIPLY', STEP_ROW_LEAST, raw['Tile Size'],
                                                                                   (-1000, y + 450)), (-900, y + 450)),
                                            0.0, (-800, y + 450)), 1.0, (-700, y + 450))
            halve = b.math('MINIMUM', halve, b.math('MAXIMUM', fit, 0.0, (-650, y + 450)), (-600, y + 450))
        n = b.math('ADD', halve, 1.0, (-600, y))
        if min_rows != 1:               # more rows (Roof Rows): the halvings stay next to the tip
            n = b.math('MAXIMUM', n, min_rows, (-550, y))
        shift = b.math('SUBTRACT', b.math('SUBTRACT', n, 1.0, (-500, y + 300)), halve, (-400, y + 300))
        rows = b.math('ADD', n, 1.0, (-400, y - 150))
        grid = b.node('GeometryNodeMeshGrid', (-500, y))
        b.feed(grid.inputs['Vertices X'], b.math('ADD', sides, 1, (-600, y + 150)))
        b.feed(grid.inputs['Vertices Y'], rows)
        idx = b.node('GeometryNodeInputIndex', (-500, y - 150)).outputs['Index']
        row = b.math('MODULO', idx, rows, (-300, y - 150))
        col = b.math('FLOOR', b.math('DIVIDE', idx, rows, (-300, y - 300)), 0.0, (-200, y - 300))
        stride = b.math('POWER', 2.0, b.math('MINIMUM', b.math('MAXIMUM', b.math('SUBTRACT', row, shift, (-300, y - 450)),
                                                                0.0, (-250, y - 450)), halve, (-200, y - 450)),
                        (-100, y - 450))
        col = b.math('MULTIPLY', b.math('FLOOR', b.math('ADD', b.math('DIVIDE', col, stride, (0, y - 300)), 1e-4, (100, y - 300)),
                                        0.0, (200, y - 300)), stride, (300, y - 300))
        f = b.math('DIVIDE', row, n, (-100, y - 600))
        radius = b.math('MULTIPLY', rim, b.math('SUBTRACT', 1.0, f, (0, y - 600)), (100, y - 600))
        z = b.math('ADD', z_rim, b.math('MULTIPLY', b.math('SUBTRACT', z_tip, z_rim, (0, y - 750)), f, (100, y - 750)),
                   (200, y - 750))
        angle = b.math('MULTIPLY', b.math('DIVIDE', col, sides, (300, y - 450)), 2 * math.pi, (400, y - 450))
        pos = b.node('GeometryNodeSetPosition', (500, y))
        b.feed(pos.inputs['Geometry'], grid.outputs['Mesh'])
        b.feed(pos.inputs['Position'], b.xyz(b.math('MULTIPLY', radius, b.math('COSINE', angle, 0.0, (400, y - 600)), (500, y - 600)),
                                             b.math('MULTIPLY', radius, b.math('SINE', angle, 0.0, (400, y - 750)), (500, y - 750)), z,
                                             (600, y - 600)))
        on_points = b.node('GeometryNodeFieldOnDomain', (500, y - 900), data_type='FLOAT_VECTOR', domain='POINT')
        b.feed(on_points.inputs['Value'], b.xyz(b.math('DIVIDE', col, sides, (300, y - 900)), f, 0.0, (400, y - 900)))
        geo = store(pos.outputs['Geometry'], 'UVMap', 'FLOAT2', 'CORNER', on_points.outputs['Value'], (650, y))
        merge = b.node('GeometryNodeMergeByDistance', (800, y))
        merge.inputs['Distance'].default_value = 0.0005
        b.feed(merge.inputs['Geometry'], geo)
        return store(merge.outputs['Geometry'], 'ps1_surface_role', 'INT', 'FACE', rid(role), (950, y))

    many = b.math('GREATER_THAN', inputs['Sides'], 12.5, (-1100, -5000))

    def stepped(rim, loc):
        """Whether a top of radius `rim` steps in through rings: more than 12 sides, and a rim of RING_LEAST or more
        (on a narrower one the rings came within the T-junction distance of each other; its fan is short)."""
        return b.math('MULTIPLY', many, b.math('SUBTRACT', 1.0, b.math('LESS_THAN', rim, b.math(
            'MULTIPLY', RING_LEAST, raw['Tile Size'], (loc[0] - 300, loc[1])), (loc[0] - 200, loc[1])),
            (loc[0] - 100, loc[1])), loc)

    def when(condition, yes, no, loc):
        sw = b.node('GeometryNodeSwitch', loc, input_type='GEOMETRY')
        b.feed(sw.inputs['Switch'], condition)
        if yes is not None:
            b.feed(sw.inputs['True'], yes)
        if no is not None:
            b.feed(sw.inputs['False'], no)
        return sw.outputs['Output']

    def topped(bottom, top, height, z, rows, role, y, keep_top):
        """A section whose top fan (where `keep_top`) becomes a ring-step cap with more than 12 sides."""
        old = section(bottom, top, height, z, rows, role, y, keep_top=keep_top)
        if keep_top is False:
            return old
        cap = ring_cap(top, add(z, height), add(z, height), role, y - 5200)
        new = b.join([section(bottom, top, height, z, rows, role, y - 10400, keep_top=False),
                      when(keep_top, cap, None, (1100, y - 5200))], (1200, y - 5200))
        return when(stepped(top, (1100, y + 150)), new, old, (1300, y))

    def ring(inner, outer, z, y, role='exterior', z_outer=None):
        """A flat ring of quads facing down: the underside of an eave between radius `inner` and `outer` (its outer
        edge at z_outer when given: an eave sloping down and out)."""
        grid = b.node('GeometryNodeMeshGrid', (-700, y))
        b.feed(grid.inputs['Vertices X'], b.math('ADD', inputs['Sides'], 1, (-900, y)))
        grid.inputs['Vertices Y'].default_value = 2
        idx = b.node('GeometryNodeInputIndex', (-900, y - 150)).outputs['Index']
        row = b.math('MODULO', idx, 2, (-750, y - 150))
        col = b.math('FLOOR', b.math('DIVIDE', idx, 2, (-750, y - 300)), 0.0, (-600, y - 300))
        angle = b.math('MULTIPLY', b.math('DIVIDE', col, inputs['Sides'], (-450, y - 300)), 2 * math.pi, (-300, y - 300))
        radius = b.math('ADD', inner, b.math('MULTIPLY', row, b.math('SUBTRACT', outer, inner, (-600, y - 450)), (-450, y - 450)), (-300, y - 450))
        pos = b.node('GeometryNodeSetPosition', (-150, y))
        b.feed(pos.inputs['Geometry'], grid.outputs['Mesh'])
        if z_outer is not None:
            z = b.math('ADD', z, b.math('MULTIPLY', row, b.math('SUBTRACT', z_outer, z, (-600, y - 900)), (-450, y - 900)),
                       (-300, y - 900))
        b.feed(pos.inputs['Position'], b.xyz(b.math('MULTIPLY', radius, b.math('COSINE', angle, 0.0, (-150, y - 300)), (0, y - 300)),
                                             b.math('MULTIPLY', radius, b.math('SINE', angle, 0.0, (-150, y - 450)), (0, y - 450)), z, (100, y - 300)))
        # UVs as the cone sections have them (once round, 0 to 1 across), stored before the seam is welded and
        # evaluated on the points: on the corners, Index is the corner number and scrambles them.
        on_points = b.node('GeometryNodeFieldOnDomain', (-150, y - 600), data_type='FLOAT_VECTOR', domain='POINT')
        b.feed(on_points.inputs['Value'], b.xyz(b.math('DIVIDE', col, inputs['Sides'], (-300, y - 600)), row, 0.0, (-150, y - 750)))
        geo = store(pos.outputs['Geometry'], 'UVMap', 'FLOAT2', 'CORNER', on_points.outputs['Value'], (0, y))
        merge = b.node('GeometryNodeMergeByDistance', (150, y))
        merge.inputs['Distance'].default_value = 0.0005
        b.feed(merge.inputs['Geometry'], geo)
        return store(merge.outputs['Geometry'], 'ps1_surface_role', 'INT', 'FACE', rid(role), (450, y))

    def junction(lower, upper, z, role, y, enabled=True):
        """Where a section of radius `lower` (its top) carries one of radius `upper` (its bottom) at height z: the
        flat ring between the two rims, facing up where the lower one is wider (a ledge, as a base top) and down
        where the upper one is (an overhang, as under a cap). It shares both rims' vertices, so the weld makes one
        shell with no T-junction; with equal radii the rims weld straight together and no ring is built."""
        edge = ring(b.math('MINIMUM', lower, upper, (-900, y + 150)), b.math('MAXIMUM', lower, upper, (-900, y + 300)), z, y, role)
        up = b.node('GeometryNodeFlipFaces', (550, y))
        b.feed(up.inputs['Mesh'], edge)
        b.feed(up.inputs['Selection'], b.math('GREATER_THAN', lower, upper, (450, y - 150)))
        differ = b.math('GREATER_THAN', b.math('ABSOLUTE', b.math('SUBTRACT', lower, upper, (450, y - 300)), 0.0, (550, y - 300)), .0005, (650, y - 300))
        on = b.node('GeometryNodeSwitch', (700, y), input_type='GEOMETRY')
        b.feed(on.inputs['Switch'], differ if enabled is True else b.math('MULTIPLY', differ, enabled, (700, y - 300)))
        b.feed(on.inputs['True'], up.outputs['Mesh'])
        return on.outputs['Output']

    base_z = inputs['Base Height'] if kind == 'live_pedestal' else inputs['Foot Height']
    # Cone primitives run from z=0 to Depth, unlike the centred Cylinder primitive.
    # no rim narrower than its Sides allow: STEP_LEAST / sin(360° / Sides), so a fan's spokes and a ring's side edges
    # keep STEP_LEAST from the next point round (a narrower many-sided rim's points lay within the T-junction distance)
    rim_least = b.math('DIVIDE', least, b.math('SINE', b.math('DIVIDE', 2 * math.pi, inputs['Sides'], (-1100, 600)),
                                               0.0, (-1000, 600)), (-900, 600))
    if per_side is not None:
        # a tower's points on its flat sides lie closest to the next spoke at a corner: r sin(360° / Sides) / Faces per
        # Side from it, less than round a circle of Sides x that many points. One face a side, the same rim as before.
        rim_least = b.math('DIVIDE', b.math('MULTIPLY', least, per_side, (-1100, 650)), b.math(
            'SINE', b.math('DIVIDE', 2 * math.pi, raw['Sides'], (-1200, 700)), 0.0, (-1100, 700)), (-900, 650))
    rim = lambda value, loc: b.math('MAXIMUM', value, rim_least, loc)
    if kind == 'live_tower':
        # under a dome, a body wide enough that the dome's top ring (sin 22.5° of its radius) is such a rim too
        dome_on = b.math('MULTIPLY', b.math('MULTIPLY', raw['Dome Roof'], raw['Roof'], (-1100, 700)),
                         b.math('SUBTRACT', 1.0, raw['Battlement'], (-1100, 750)), (-1000, 700))
        body_least = b.math('MULTIPLY', rim_least, b.math('ADD', 1.0, b.math('MULTIPLY', dome_on, 1.0 / math.sin(math.pi / 8) - 1.0,
                                                                             (-900, 700)), (-800, 700)), (-700, 700))
        # and under a battlement, wide enough for its floor (such a rim) and a walkway STEP_LEAST wide round it
        body_least = b.math('MAXIMUM', body_least, b.math('MULTIPLY', raw['Battlement'], b.math('ADD', rim_least, least, (-800, 750)),
                                                          (-700, 750)), (-650, 700))
        radius_in = b.math('MAXIMUM', inputs['Radius'], body_least, (-800, 600))
        top_radius = b.math('MAXIMUM', b.math('MULTIPLY', radius_in, inputs['Body Top Scale'], (-750, 650)), body_least, (-700, 600))
    else:
        radius_in = rim(inputs['Radius'], (-800, 600))
        top_radius = radius_in
    if kind == 'live_tower':
        # the body's own top fan: only with no roof and no battlement (the battlement brings its own floor)
        keep_top = b.math('MULTIPLY', b.math('SUBTRACT', 1.0, inputs['Roof']), b.math('SUBTRACT', 1.0, inputs['Battlement']))
    else:
        keep_top = False
    wall_role = inputs['Wall Role'] if kind == 'live_tower' else inputs['Column Role']
    if kind == 'live_tower':
        # Band Course: the top row this tall, the other Rows - 1 sharing the rest of the Height (the measured towers'
        # whole-tile courses under a shorter band). Only with 2 or more Rows; the band is no taller than leaves each
        # row under it STEP_LEAST, and under STEP_LEAST it is none (rows evenly spaced, as before).
        below = b.math('SUBTRACT', inputs['Rows'], 1.0, (-1300, 20000))
        band_course = b.math('MINIMUM', inputs['Band Course'], b.math('SUBTRACT', inputs['Height'], b.math(
            'MULTIPLY', least, below, (-1300, 20100)), (-1200, 20100)), (-1100, 20000))
        band_on = b.math('MULTIPLY', b.math('GREATER_THAN', below, 0.5, (-1100, 20200)),
                         b.math('SUBTRACT', 1.0, b.math('LESS_THAN', band_course, least, (-1100, 20300)), (-1000, 20300)), (-900, 20200))
        lower = b.math('SUBTRACT', inputs['Height'], band_course, (-1000, 20000))
        # the band's foot on the body's straight taper
        mid = add(radius_in, b.math('MULTIPLY', b.math('SUBTRACT', top_radius, radius_in, (-900, 20400)),
                                    b.math('DIVIDE', lower, inputs['Height'], (-900, 20500)), (-800, 20400)))

        def pick(yes, no, loc):
            """`yes` with a band, else `no` (passed through as it is: with no band the body is built as before)."""
            sw = b.node('GeometryNodeSwitch', loc, input_type='FLOAT')
            b.feed(sw.inputs['Switch'], band_on)
            b.feed(sw.inputs['True'], yes)
            b.feed(sw.inputs['False'], no)
            return sw.outputs['Output']
        # one section carries the top: the band over the rows under it, or the whole body
        body = topped(pick(mid, radius_in, (-600, 20600)), top_radius, pick(band_course, inputs['Height'], (-600, 20700)),
                      pick(add(base_z, lower), base_z, (-600, 20800)), pick(1.0, inputs['Rows'], (-600, 20900)),
                      pick(inputs['Band Role'], wall_role, (-600, 21000)), 300, keep_top)
        rows_under = when(band_on, section(radius_in, mid, lower, base_z, below, wall_role, 20000), None, (1400, 20000))
        body = b.join([body, rows_under], (1500, 300))
    else:
        body = topped(radius_in, top_radius, inputs['Height'], base_z, inputs['Rows'], wall_role, 300, keep_top)
    parts = [body]
    if kind == 'live_tower':
        foot_radius = snap(rim(inputs['Foot Radius'], (-1300, -1000)), radius_in, (-1000, -1000))
        foot=section(foot_radius,foot_radius,b.math('MAXIMUM',inputs['Foot Height'],.0001),0,1,inputs['Foot Role'],-900)
        # the foot's top is the ring from its rim to the body's (a fan there ran under the body: T-junctions, or
        # a hidden face where the foot is narrower)
        foot_on=b.math('GREATER_THAN',inputs['Foot Height'],.0001)
        foot=b.join([foot,junction(foot_radius,radius_in,inputs['Foot Height'],inputs['Foot Role'],-3400,enabled=foot_on)],(-150,-900))
        fs=b.node('GeometryNodeSwitch',(-100,-900),input_type='GEOMETRY')
        b.feed(fs.inputs['Switch'],foot_on);b.feed(fs.inputs['True'],foot);parts.append(fs.outputs['Output'])
        roof_z=add(base_z,inputs['Height'])
        tile = raw['Tile Size']
        # an overhang narrower than OVERHANG_LEAST is none: the roof sits on the body's rim (so narrow an eave kept
        # the rim within the T-junction distance of the roof over it)
        has_over = b.math('SUBTRACT', 1.0, b.math('LESS_THAN', inputs['Roof Overhang'], b.math(
            'MULTIPLY', OVERHANG_LEAST, tile, (-1500, -2200)), (-1400, -2200)), (-1300, -2200))
        overhang = b.math('MULTIPLY', inputs['Roof Overhang'], has_over, (-1200, -2200))
        roof_radius=add(top_radius,overhang)
        roof_role = inputs['Roof Role']
        # no roof lower than ROOF_LEAST: the dome's first band then clears the eave by ROOF_CLEAR (a flatter roof lay on it)
        rh = b.math('MAXIMUM', inputs['Roof Height'], b.math('MULTIPLY', ROOF_LEAST, tile, (-1400, -2150)), (-1300, -2150))
        # a flat-topped roof (Roof Top Radius) keeps its top fan; a pointed one has none
        # (a Roof Top Radius narrower than a rim may be is none: so small a top had its points within the T-junction
        # distance of each other)
        roof_top = b.math('MULTIPLY', inputs['Roof Top Radius'], b.math('SUBTRACT', 1.0, b.math(
            'LESS_THAN', inputs['Roof Top Radius'], rim_least, (-1400, -2450)), (-1300, -2450)), (-1200, -2450))
        flat_roof = b.math('GREATER_THAN', roof_top, .0005)
        # the roof's edge: Eave Drop below the body's top (only with an overhang, at most half the body's height)
        # and never so far that the roof would come down through the body's top: at most half of how high the roof
        # stands over the body's rim (a cone's straight side, or the dome's curve, at the body's top radius; a flat
        # top over the rim stands Roof Height over it)
        run = b.math('MAXIMUM', b.math('SUBTRACT', roof_radius, roof_top, (-1200, -2500)), .0005,
                     (-1100, -2500))
        over = b.math('MINIMUM', b.math('MULTIPLY', rh, b.math('DIVIDE', overhang, run, (-1000, -2500)), (-900, -2500)),
                      rh, (-850, -2500))
        ratio = b.math('DIVIDE', top_radius, b.math('MAXIMUM', roof_radius, .0005, (-1200, -2600)), (-1100, -2600))
        # the dome as built: the sphere's upper half in four bands, so over the rim it stands at the faceted height
        # (the least of the four bands' chord lines there, the dome being convex), lower than the curve in the first band
        a = math.pi / 8
        lines = []
        for k in range(4):
            c0, c1, s0, s1 = math.cos(k * a), math.cos((k + 1) * a), math.sin(k * a), math.sin((k + 1) * a)
            lines.append(b.math('ADD', s0, b.math('MULTIPLY', (s1 - s0) / (c0 - c1),
                                                   b.math('SUBTRACT', c0, ratio, (-1000, -2700 - 60 * k)),
                                                   (-900, -2700 - 60 * k)), (-800, -2700 - 60 * k)))
        faceted = lines[0]
        for line in lines[1:]:
            faceted = b.math('MINIMUM', faceted, line, (-700, -2700))
        dome_over = b.math('MULTIPLY', rh, b.math('MAXIMUM', faceted, 0.0, (-650, -2700)),
                           (-600, -2700))
        room = b.math('MULTIPLY', b.math('ADD', b.math('MULTIPLY', inputs['Dome Roof'], dome_over, (-500, -2600)),
                                         b.math('MULTIPLY', b.math('SUBTRACT', 1.0, inputs['Dome Roof'], (-600, -2500)),
                                                over, (-500, -2500)), (-400, -2550)), 0.5, (-300, -2550))
        # ... nor so far that it comes down onto a body narrowing to its top (Body Top Scale under 1), whose wall
        # lies below the eave: at most half of how far that wall lies under the rim at the roof's edge
        taper = b.math('SUBTRACT', radius_in, top_radius, (-1500, -3000))
        widens = b.math('LESS_THAN', taper, .0005, (-1400, -3050))       # a straight or widening body: no limit
        slope = b.math('DIVIDE', inputs['Height'], b.math('MAXIMUM', taper, .0005, (-1400, -3000)), (-1300, -3000))
        wall_room = b.math('ADD', b.math('MULTIPLY', b.math('MULTIPLY', overhang, slope, (-1200, -3000)), 0.5, (-1100, -3000)),
                           b.math('MULTIPLY', widens, 1e6, (-1200, -3050)), (-1000, -3000))
        want = b.math('MINIMUM', b.math('MINIMUM', b.math('MINIMUM', inputs['Eave Drop'], b.math(
            'MULTIPLY', inputs['Height'], 0.5, (-1000, -2300)), (-900, -2300)), room, (-850, -2300)), wall_room, (-825, -2300))
        # ... and the body's rim stays at least ROOF_CLEAR inside the roof (the T-junction distance is 0.02 tile):
        # the most drop that keeps it so far from the roof's side (the cone's slope, or each of the dome's four
        # chords: the rim lies inside the convex roof, so its distance to the roof is the least of those) and from
        # a flat top. A roof too low to clear the rim even with no drop lifts its edge above the rim instead, by at
        # most ROOF_CLEAR (the overhang being at least OVERHANG_LEAST)
        clear = b.math('MULTIPLY', ROOF_CLEAR, tile, (-1500, -3300))
        slant = b.math('SQRT', b.math('ADD', b.math('MULTIPLY', run, run, (-1400, -3300)),
                                      b.math('MULTIPLY', rh, rh, (-1400, -3350)), (-1300, -3300)), 0.0, (-1200, -3300))
        side_clear = b.math('DIVIDE', b.math('SUBTRACT', b.math('MULTIPLY', overhang, rh, (-1100, -3250)),
                                             b.math('MULTIPLY', clear, slant, (-1100, -3300)), (-1000, -3300)),
                            run, (-900, -3300))
        top_clear = b.math('ADD', b.math('SUBTRACT', rh, clear, (-1100, -3400)),
                           b.math('MULTIPLY', b.math('SUBTRACT', 1.0, flat_roof, (-1100, -3450)), 1e6, (-1000, -3450)),
                           (-900, -3400))
        cone_clear = b.math('MINIMUM', side_clear, top_clear, (-800, -3350))
        dome_clear = None
        for k in range(4):
            c0, c1, s0, s1 = math.cos(k * a), math.cos((k + 1) * a), math.sin(k * a), math.sin((k + 1) * a)
            y = -3500 - 100 * k
            across = b.math('MULTIPLY', roof_radius, c0 - c1, (-1400, y))       # the chord's run in, and its rise
            rise = b.math('MULTIPLY', rh, s1 - s0, (-1400, y - 50))
            # the rim's distance inside the chord, rim at height `drop` over the eave: (reach - drop * across) / length
            reach = b.math('ADD', b.math('MULTIPLY', rise, b.math('SUBTRACT', b.math('MULTIPLY', roof_radius, c0, (-1300, y)),
                                                                  top_radius, (-1200, y)), (-1100, y)),
                           b.math('MULTIPLY', across, b.math('MULTIPLY', rh, s0, (-1200, y - 50)), (-1100, y - 50)), (-1000, y))
            length = b.math('SQRT', b.math('ADD', b.math('MULTIPLY', across, across, (-1200, y - 75)),
                                           b.math('MULTIPLY', rise, rise, (-1200, y - 90)), (-1100, y - 75)), 0.0, (-1000, y - 75))
            k_clear = b.math('DIVIDE', b.math('SUBTRACT', reach, b.math('MULTIPLY', clear, length, (-900, y - 75)), (-800, y)),
                             b.math('MAXIMUM', across, 1e-6, (-900, y - 50)), (-700, y))
            dome_clear = k_clear if dome_clear is None else b.math('MINIMUM', dome_clear, k_clear, (-600, y))
        clear_drop = b.math('ADD', b.math('MULTIPLY', inputs['Dome Roof'], dome_clear, (-500, -3400)),
                            b.math('MULTIPLY', b.math('SUBTRACT', 1.0, inputs['Dome Roof'], (-600, -3300)), cone_clear,
                                   (-500, -3300)), (-400, -3350))
        # and the roof's edge ROOF_CLEAR clear of that wall: (overhang * Height - clear * wall length) / taper
        wall = b.math('SQRT', b.math('ADD', b.math('MULTIPLY', taper, taper, (-1300, -3150)),
                                     b.math('MULTIPLY', inputs['Height'], inputs['Height'], (-1300, -3200)), (-1200, -3150)),
                      0.0, (-1100, -3150))
        wall_clear = b.math('ADD', b.math('DIVIDE', b.math('SUBTRACT', b.math('MULTIPLY', overhang, inputs['Height'], (-1100, -3100)),
                                                           b.math('MULTIPLY', clear, wall, (-1000, -3150)), (-900, -3100)),
                                          b.math('MAXIMUM', taper, .0005, (-900, -3150)), (-800, -3100)),
                            b.math('MULTIPLY', widens, 1e6, (-800, -3150)), (-700, -3100))
        clear_drop = b.math('MINIMUM', clear_drop, wall_clear, (-350, -3350))
        # Roof Rows, but no row shorter than ROW_LEAST (a very low roof keeps fewer, taller rows)
        most_rows = b.math('FLOOR', b.math('DIVIDE', b.math('MAXIMUM', raw['Roof Height'], ROOF_LEAST, (-1400, -2900)),
                                           ROW_LEAST, (-1300, -2900)), 0.0, (-1200, -2900))
        # and, pointed, no more rows than leave the ring next to the tip a rim's least radius (rings stepping in a
        # narrow roof's few hundredths of a tile at a time crowded its tip)
        radius_rows = b.math('ADD', b.math('FLOOR', b.math('DIVIDE', roof_radius, rim_least, (-1400, -2950)), 0.0, (-1300, -2950)),
                             b.math('MULTIPLY', flat_roof, 1e6, (-1300, -3000)), (-1200, -2950))
        most_rows = b.math('MINIMUM', most_rows, radius_rows, (-1150, -2900))
        roof_rows = b.math('MAXIMUM', b.math('MINIMUM', raw['Roof Rows'], most_rows, (-1100, -2900)), 1.0,
                           (-1000, -2900))
        # a pointed roof with more than 12 sides on a wide enough rim steps in through rings (up to 4 rows)
        steps = b.math('MULTIPLY', stepped(roof_radius, (-1100, -16300)), b.math('SUBTRACT', 1.0, flat_roof, (-1100, -16200)),
                       (-1000, -16200))
        # ... and the roof's first ring (a row up its side, or the dome's first facet) ROOF_CLEAR clear of the eave
        # under it: the eave turns down from the roof's edge no more steeply than leaves that ring so far off it (a
        # steep eave closed on a steep roof)
        first = b.math('MAXIMUM', roof_rows, b.math('MULTIPLY', steps, 4.0, (-1300, -3800)), (-1200, -3800))
        up = b.math('ADD', b.math('MULTIPLY', inputs['Dome Roof'], b.math('MULTIPLY', rh, math.sin(a), (-1300, -3850)), (-1200, -3850)),
                    b.math('MULTIPLY', b.math('SUBTRACT', 1.0, inputs['Dome Roof'], (-1300, -3900)),
                           b.math('DIVIDE', rh, first, (-1300, -3950)), (-1200, -3900)), (-1100, -3850))
        inward = b.math('ADD', b.math('MULTIPLY', inputs['Dome Roof'], b.math('MULTIPLY', roof_radius, 1.0 - math.cos(a), (-1300, -4000)),
                                      (-1200, -4000)),
                        b.math('MULTIPLY', b.math('SUBTRACT', 1.0, inputs['Dome Roof'], (-1300, -4050)),
                               b.math('DIVIDE', run, first, (-1300, -4100)), (-1200, -4050)), (-1100, -4000))
        band = b.math('SQRT', b.math('ADD', b.math('MULTIPLY', up, up, (-1000, -3850)), b.math('MULTIPLY', inward, inward, (-1000, -3900)),
                                     (-900, -3850)), 0.0, (-800, -3850))
        turn = b.math('MAXIMUM', b.math('SUBTRACT', b.math('ARCTAN2', up, inward, (-900, -3950)),
                                        b.math('ARCSINE', b.math('MINIMUM', b.math('DIVIDE', clear, b.math('MAXIMUM', band, 1e-6, (-800, -4000)),
                                                                                   (-700, -4000)), 1.0, (-600, -4000)), 0.0, (-500, -4000)),
                                        (-400, -3950)), 0.0, (-300, -3950))
        ring_drop = b.math('MULTIPLY', overhang, b.math('TANGENT', b.math('MINIMUM', turn, 1.5, (-200, -3950)), 0.0, (-100, -3950)),
                           (0, -3950))
        clear_drop = b.math('MINIMUM', clear_drop, ring_drop, (100, -3950))
        # ... and over a Band Course, ROOF_CLEAR above the band's ring: the whole eave stands that far over it (a
        # thin band's ring lay within the T-junction distance of an eave dropping past it)
        band_room = b.math('ADD', b.math('MAXIMUM', b.math('SUBTRACT', band_course, clear, (-100, -4100)), 0.0, (0, -4100)),
                           b.math('MULTIPLY', b.math('SUBTRACT', 1.0, band_on, (0, -4150)), 1e6, (100, -4150)), (200, -4100))
        clear_drop = b.math('MINIMUM', clear_drop, band_room, (300, -3950))
        drop = b.math('MULTIPLY', b.math('MINIMUM', want, clear_drop, (-800, -2350)), has_over, (-800, -2300))
        eave_z = b.math('SUBTRACT', roof_z, drop, (-700, -2300))
        roof = topped(roof_radius, roof_top, rh, eave_z, roof_rows, roof_role,
                      -100, flat_roof)
        # a pointed roof with more than 12 sides: rings stepping in to its tip
        pointed = ring_cap(roof_radius, eave_z, add(eave_z, rh), roof_role, -16000,
                           min_rows=roof_rows, rise=rh)
        roof = when(steps, pointed, roof, (1300, -16000))
        sphere=b.node('GeometryNodeMeshUVSphere',(-900,-1300));b.feed(sphere.inputs['Segments'],inputs['Sides']);sphere.inputs['Rings'].default_value=8;sphere.inputs['Radius'].default_value=1
        uv=store(sphere.outputs['Mesh'],'UVMap','FLOAT2','CORNER',sphere.outputs['UV Map'],(-700,-1300))
        pos=b.node('GeometryNodeInputPosition',(-900,-1550));xyz=b.node('ShaderNodeSeparateXYZ',(-700,-1550));b.feed(xyz.inputs['Vector'],pos.outputs['Position'])
        upper=b.node('GeometryNodeDeleteGeometry',(-500,-1300),domain='POINT',mode='ALL')
        b.feed(upper.inputs['Geometry'],uv);b.feed(upper.inputs['Selection'],b.math('LESS_THAN',xyz.outputs['Z'],-.00001))
        dome=store(upper.outputs['Geometry'],'ps1_surface_role','INT','FACE',roof_role,(-300,-1300))
        move=b.node('GeometryNodeTransform',(-100,-1300));b.feed(move.inputs['Geometry'],dome)
        b.feed(move.inputs['Scale'],b.xyz(roof_radius,roof_radius,rh,(-300,-1600)))
        b.feed(move.inputs['Translation'],b.xyz(0,0,eave_z,(-300,-1700)))
        # The eave: the roof's underside between the body and the roof edge, only where it overhangs.
        eave=ring(top_radius,roof_radius,roof_z,-2000,roof_role,z_outer=eave_z)
        eave_on=b.node('GeometryNodeSwitch',(300,-2000),input_type='GEOMETRY')
        b.feed(eave_on.inputs['Switch'],has_over);b.feed(eave_on.inputs['True'],eave)
        roof=b.join([roof,eave_on.outputs['Output']],(300,-100))
        choice=b.node('GeometryNodeSwitch',(100,-1100),input_type='GEOMETRY')
        b.feed(choice.inputs['Switch'],inputs['Dome Roof']);b.feed(choice.inputs['False'],roof);b.feed(choice.inputs['True'],b.join([move.outputs['Geometry'],eave_on.outputs['Output']],(300,-1300)))
        switch = b.node('GeometryNodeSwitch', (250, -100), input_type='GEOMETRY')
        b.feed(switch.inputs['Switch'], b.math('MULTIPLY', inputs['Roof'], b.math('SUBTRACT', 1.0, inputs['Battlement'])))
        b.feed(switch.inputs['True'], choice.outputs['Output'])
        parts.append(switch.outputs['Output'])
        battlement = _battlement(b, inputs, store, top_radius, roof_z, -2600, inputs['Top Role'], wall_role, rim_least)
        bat_on = b.node('GeometryNodeSwitch', (250, -2600), input_type='GEOMETRY')
        b.feed(bat_on.inputs['Switch'], inputs['Battlement'])
        b.feed(bat_on.inputs['True'], battlement)
        parts.append(bat_on.outputs['Output'])
    else:
        # The base, column and cap tiers stand on each other with no fans between them: where two rims differ a
        # junction ring joins them (the base's top, the underside of the cap, the ledge on each lower tier).
        # (a radius within STEP_LEAST of the one it meets is that one: the rims weld)
        base_radius = snap(rim(inputs['Base Radius'], (-1300, -200)), radius_in, (-1000, -200))
        parts.append(section(base_radius,base_radius,inputs['Base Height'],0,1,inputs['Base Role'],-100))
        parts.append(junction(base_radius,radius_in,inputs['Base Height'],inputs['Base Role'],-3400))
        # each tier at least STEP_LEAST tall (Cap Tiers gives way; a thinner tier's ledge lay within the T-junction
        # distance of the one under it) and wide
        cap_height = b.math('MAXIMUM', inputs['Cap Height'], least, (-1300, -450))
        tiers = b.math('MAXIMUM', b.math('MINIMUM', inputs['Cap Tiers'], b.math('FLOOR', b.math(
            'DIVIDE', cap_height, least, (-1300, -500)), 0.0, (-1200, -500)), (-1100, -500)), 1.0, (-1000, -500))
        tier_height=b.math('DIVIDE',cap_height,tiers)
        below=radius_in
        for i in range(6):
            radius=snap(rim(b.math('MULTIPLY',inputs['Cap Radius'],1-i*.12),(-1300,-600-i*250)),below,(-1000,-600-i*250))
            z=add(add(base_z,inputs['Height']),b.math('MULTIPLY',tier_height,i))
            tier=topped(radius,radius,tier_height,z,1,inputs['Cap Role'],-500-i*250,b.math('LESS_THAN',tiers,i+1.5))
            tier=b.join([tier,junction(below,radius,z,inputs['Cap Role'],-3800-i*400)],(150,-500-i*250))
            below=radius
            enabled=b.node('GeometryNodeSwitch',(200,-500-i*250),input_type='GEOMETRY')
            b.feed(enabled.inputs['Switch'],b.math('GREATER_THAN',tiers,i));b.feed(enabled.inputs['True'],tier);parts.append(enabled.outputs['Output'])
    geo = b.join(parts, (450, 300))
    # One shell: the sections, foot, roof or battlement share their ring vertices (positions already coincide)
    weld = b.node('GeometryNodeMergeByDistance', (550, 300))
    weld.inputs['Distance'].default_value = 0.0005
    b.feed(weld.inputs['Geometry'], geo)
    geo = weld.outputs['Geometry']
    if per_side is not None:
        geo = when(b.math('GREATER_THAN', per_side, 1.5, (600, 600)), flatten(b, geo, raw['Sides']), geo, (650, 300))
    color = b.node('FunctionNodeCombineColor', (450, 0))
    for channel in ('Red', 'Green', 'Blue'):
        b.feed(color.inputs[channel], inputs['Tint Scale'])
    color.inputs['Alpha'].default_value = 1.0
    geo = store(geo, 'Tint', 'FLOAT_COLOR', 'CORNER', color.outputs['Color'], (700, 300))
    mat = b.node('GeometryNodeSetMaterial', (950, 300))
    b.feed(mat.inputs['Geometry'], geo)
    b.feed(mat.inputs['Material'], inputs['Material'])
    b.feed(out.inputs['Geometry'], mat.outputs['Geometry'])


def flatten(b, geo, sides):
    """Each point onto the flat side of the `sides`-gon its ring stands on, as far along that side as it is round the
    side's arc: a point k/F of the way from one corner to the next (Faces per Side F) goes k/F of the way along the
    straight side. A ring's corners stay where they are, its points keep their height and their distance round, so the
    faces on a side lie flat and are as wide as each other. The rings start at +X, a corner (every part does)."""
    pos = b.node('GeometryNodeInputPosition', (700, 900)).outputs['Position']
    xyz = b.node('ShaderNodeSeparateXYZ', (800, 900))
    b.feed(xyz.inputs['Vector'], pos)
    x, y, z = xyz.outputs['X'], xyz.outputs['Y'], xyz.outputs['Z']
    turn = b.math('FLOORED_MODULO', b.math('ARCTAN2', y, x, (900, 950)), 2 * math.pi, (1000, 950))
    u = b.math('MULTIPLY', b.math('DIVIDE', turn, 2 * math.pi, (1100, 950)), sides, (1200, 950))
    j = b.math('FLOOR', u, 0.0, (1300, 950))
    t = b.math('SUBTRACT', u, j, (1400, 950))
    step = b.math('DIVIDE', 2 * math.pi, sides, (1300, 1000))
    a0 = b.math('MULTIPLY', j, step, (1400, 1000))
    a1 = b.math('ADD', a0, step, (1500, 1000))
    r = b.math('SQRT', b.math('ADD', b.math('MULTIPLY', x, x, (900, 1050)), b.math('MULTIPLY', y, y, (900, 1100)), (1000, 1050)),
               0.0, (1100, 1050))
    keep = b.math('SUBTRACT', 1.0, t, (1500, 1050))

    def along(fn, loc):
        return b.math('MULTIPLY', r, b.math('ADD', b.math('MULTIPLY', keep, b.math(fn, a0, 0.0, loc), (loc[0] + 100, loc[1])),
                                             b.math('MULTIPLY', t, b.math(fn, a1, 0.0, (loc[0], loc[1] - 50)),
                                                    (loc[0] + 100, loc[1] - 50)), (loc[0] + 200, loc[1])), (loc[0] + 300, loc[1]))
    move = b.node('GeometryNodeSetPosition', (2000, 900))
    b.feed(move.inputs['Geometry'], geo)
    b.feed(move.inputs['Position'], b.xyz(along('COSINE', (1600, 1150)), along('SINE', (1600, 1300)), z, (1950, 1100)))
    return move.outputs['Geometry']


def _battlement(b, inputs, store, rim, z, y, top_role, wall_role, floor_least):
    """A crenellated top on the body's rim at height z, one open shell sharing the rim's vertices: an inner
    triangle-fan floor, a walkway ring of quads out to the rim, and on alternate sides a merlon (outer face up
    from the rim edge, top, inner face down to the walkway, two radial ends). With an odd number of sides the
    last side stays a crenel, so no two merlons touch. The ring quad under each merlon is left out."""
    sides = inputs['Sides']
    # the walkway at least STEP_LEAST wide (a narrower one's inner ring lay within the T-junction distance of the rim),
    # the floor no narrower than a rim may be (`floor_least`: STEP_LEAST / sin(360° / Sides), more with Faces per Side)
    least = b.math('MULTIPLY', STEP_LEAST, inputs['Tile Size'])
    thickness = b.math('MAXIMUM', inputs['Parapet Thickness'], least)
    inner = b.math('MAXIMUM', b.math('MAXIMUM', b.math('SUBTRACT', rim, thickness), b.math('MULTIPLY', rim, 0.2)),
                   floor_least)
    inner = b.math('MINIMUM', inner, b.math('SUBTRACT', rim, least))      # the walkway first, on the narrowest tower
    mh = inputs['Merlon Height']
    two_pi = 2 * math.pi

    def grid(nx, ny, loc):
        n = b.node('GeometryNodeMeshGrid', loc)
        b.feed(n.inputs['Vertices X'], nx)
        b.feed(n.inputs['Vertices Y'], ny)
        idx = b.node('GeometryNodeInputIndex', (loc[0], loc[1] - 150)).outputs['Index']
        row = b.math('MODULO', idx, ny)
        col = b.math('FLOOR', b.math('DIVIDE', idx, ny))
        return n.outputs['Mesh'], col, row

    def place(geo, radius, angle, height, loc):
        n = b.node('GeometryNodeSetPosition', loc)
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Position'], b.xyz(b.math('MULTIPLY', radius, b.math('COSINE', angle)),
                                           b.math('MULTIPLY', radius, b.math('SINE', angle)), height, loc))
        return n.outputs['Geometry']

    def on_faces(field, loc):
        n = b.node('GeometryNodeFieldOnDomain', loc, data_type='FLOAT', domain='FACE')
        b.feed(n.inputs['Value'], field)
        return n.outputs['Value']

    def delete(geo, selection, loc):
        n = b.node('GeometryNodeDeleteGeometry', loc, domain='FACE', mode='ALL')
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Selection'], selection)
        return n.outputs['Geometry']

    def flip(geo, selection, loc):
        n = b.node('GeometryNodeFlipFaces', loc)
        b.feed(n.inputs['Mesh'], geo)
        b.feed(n.inputs['Selection'], selection)
        return n.outputs['Mesh']

    def capture(geo, fields, loc):
        n = b.node('GeometryNodeCaptureAttribute', loc, domain='POINT')
        for name, _f in fields:
            n.capture_items.new('FLOAT', name)
        b.feed(n.inputs['Geometry'], geo)
        for name, f in fields:
            b.feed(n.inputs[name], f)
        return n.outputs['Geometry'], {name: n.outputs[name] for name, _f in fields}

    def is_merlon(side_index):
        """Even sides carry merlons; with an odd count the last side does not."""
        even = b.math('SUBTRACT', 1.0, b.math('MODULO', side_index, 2.0))
        last_odd = b.math('MULTIPLY', b.math('MODULO', sides, 2.0), b.math('GREATER_THAN', side_index, b.math('SUBTRACT', sides, 1.5)))
        return b.math('MULTIPLY', even, b.math('SUBTRACT', 1.0, last_odd))

    columns = b.math('ADD', sides, 1.0)
    parts = []
    # the inner floor: a fan
    fan = b.node('GeometryNodeMeshCircle', (-700, y), fill_type='TRIANGLE_FAN')
    b.feed(fan.inputs['Vertices'], sides)
    b.feed(fan.inputs['Radius'], inner)
    floor = b.node('GeometryNodeTransform', (-500, y))
    b.feed(floor.inputs['Geometry'], fan.outputs['Mesh'])
    b.feed(floor.inputs['Translation'], b.xyz(0.0, 0.0, z, (-600, y - 200)))
    parts.append(store(floor.outputs['Geometry'], 'ps1_surface_role', 'INT', 'FACE', top_role, (-300, y)))
    # the walkway ring (row 0 inner, row 1 rim) and the merlon tops (same ring, raised): one quad per side
    for level, keep_merlon, yy in ((z, False, y - 400), (b.math('ADD', z, mh), True, y - 800)):
        ring, col, row = grid(columns, 2, (-700, yy))
        angle = b.math('MULTIPLY', b.math('DIVIDE', col, sides), two_pi)
        radius = b.math('ADD', inner, b.math('MULTIPLY', row, b.math('SUBTRACT', rim, inner)))
        geo = place(ring, radius, angle, level, (-450, yy))
        geo, f = capture(geo, [('Col', col)], (-300, yy))
        side = b.math('FLOOR', on_faces(f['Col'], (-150, yy - 150)))
        merlon = is_merlon(side)
        drop = merlon if not keep_merlon else b.math('SUBTRACT', 1.0, merlon)
        geo = delete(geo, b.math('GREATER_THAN', drop, 0.5), (0, yy))
        geo = flip(geo, True, (75, yy))          # columns anticlockwise, rows outward: the grid faces down; turn it up
        parts.append(store(geo, 'ps1_surface_role', 'INT', 'FACE', top_role, (150, yy)))
    # the merlons' outer and inner faces: a strip per radius (rim and inner), rows z and z + mh, on merlon sides
    for radius, outward, yy in ((rim, True, y - 1200), (inner, False, y - 1600)):
        strip, col, row = grid(columns, 2, (-700, yy))
        angle = b.math('MULTIPLY', b.math('DIVIDE', col, sides), two_pi)
        geo = place(strip, radius, angle, b.math('ADD', z, b.math('MULTIPLY', row, mh)), (-450, yy))
        geo, f = capture(geo, [('Col', col)], (-300, yy))
        side = b.math('FLOOR', on_faces(f['Col'], (-150, yy - 150)))
        geo = delete(geo, b.math('LESS_THAN', is_merlon(side), 0.5), (0, yy))
        # columns run anticlockwise, rows up: the normal points outward (radial): keep for the rim, turn for inner
        geo = flip(geo, not outward, (150, yy))
        parts.append(store(geo, 'ps1_surface_role', 'INT', 'FACE', wall_role, (300, yy)))
    # the merlons' ends: at every side boundary a radial quad (inner → rim, z → z + mh) facing the crenel; a
    # boundary between a merlon and a crenel has one, built from a strip of 2 columns per boundary
    yy = y - 2000
    strip, col, row = grid(b.math('MULTIPLY', columns, 2.0), 2, (-700, yy))
    j = b.math('FLOOR', b.math('DIVIDE', col, 2.0))                       # the boundary (side j starts here)
    outer_pt = b.math('MODULO', col, 2.0)                                  # column pair: inner then rim
    angle = b.math('MULTIPLY', b.math('DIVIDE', j, sides), two_pi)
    radius = b.math('ADD', inner, b.math('MULTIPLY', outer_pt, b.math('SUBTRACT', rim, inner)))
    geo = place(strip, radius, angle, b.math('ADD', z, b.math('MULTIPLY', row, mh)), (-450, yy))
    geo, f = capture(geo, [('Col', col)], (-300, yy))
    fcol = b.math('FLOOR', on_faces(f['Col'], (-150, yy - 150)))
    between = b.math('MODULO', fcol, 2.0)                                   # faces from an odd column cross boundaries
    jj = b.math('FLOOR', b.math('DIVIDE', fcol, 2.0))
    jj = b.math('MODULO', jj, sides)                                        # boundary `sides` is boundary 0 again
    before = b.math('MODULO', b.math('ADD', b.math('SUBTRACT', jj, 1.0), sides), sides)   # the side before boundary j
    m_after = is_merlon(jj)
    m_before = is_merlon(before)
    keep = b.math('MULTIPLY', b.math('SUBTRACT', 1.0, between), b.math('ABSOLUTE', b.math('SUBTRACT', m_after, m_before)))
    keep = b.math('MULTIPLY', keep, b.math('LESS_THAN', fcol, b.math('MULTIPLY', sides, 2.0)))   # not the closing pair
    geo = delete(geo, b.math('LESS_THAN', keep, 0.5), (0, yy))
    # columns run inner → rim, rows up: normal = radial × up = -tangential (clockwise). A merlon before the
    # boundary needs the end to face anticlockwise (towards the crenel after it): turn those.
    geo = flip(geo, b.math('GREATER_THAN', m_before, 0.5), (150, yy))
    parts.append(store(geo, 'ps1_surface_role', 'INT', 'FACE', wall_role, (300, yy)))
    joined = b.join(parts, (450, y))
    # tile-ish UVs for the new faces: once round and up, as the eave ring has them
    pos = b.node('ShaderNodeSeparateXYZ', (450, y - 300))
    b.feed(pos.inputs['Vector'], b.node('GeometryNodeInputPosition', (300, y - 300)).outputs['Position'])
    angle_uv = b.math('DIVIDE', b.math('ARCTAN2', pos.outputs['Y'], pos.outputs['X']), two_pi)
    on_points = b.node('GeometryNodeFieldOnDomain', (600, y - 300), data_type='FLOAT_VECTOR', domain='POINT')
    b.feed(on_points.inputs['Value'], b.xyz(b.math('MODULO', b.math('ADD', angle_uv, 1.0), 1.0),
                                            b.math('DIVIDE', b.math('SUBTRACT', pos.outputs['Z'], z), b.math('MAXIMUM', mh, 0.001)), 0.0, (600, y - 450)))
    geo = store(joined, 'UVMap', 'FLOAT2', 'CORNER', on_points.outputs['Value'], (750, y))
    merge = b.node('GeometryNodeMergeByDistance', (900, y))
    merge.inputs['Distance'].default_value = 0.0005
    b.feed(merge.inputs['Geometry'], geo)
    return merge.outputs['Geometry']


PRESET_LABELS = {
    'TOWN_SQUARE': ("Town Square tower", "10 sides, four courses and a band, terracotta cone roof (measured)"),
    'HUT': ("Round hut", "Short 10-sided hut with a wide cone roof (Terrace Village / Peace Keepers, measured)"),
    'DARK_HOLLOW': ("Dark Hollow spire", "Narrow, tall spire roof in four rows (measured)"),
    'GLIMMER_DOME': ("Glimmer dome", "8 sides with a faceted dome (measured)"),
    'SUNNY_BELL': ("Sunny Villa bell tower", "Square, three faces a side, four courses and a band, hip roof (measured)"),
    'SUNNY_HOUSE': ("Sunny Villa house", "Small square house, two faces a side, with a hip roof (measured)"),
}
PRESET_ITEMS = [('NONE', "Default", "The Live Tower's own defaults")] + [(k, *v) for k, v in PRESET_LABELS.items()]


def tower_values(sides, radius, courses, course, band, roof, roof_height, roof_bands, overhang):
    """Live Tower inputs (lengths in tiles) for an Add Tower recipe: the courses and the band course are the body's
    rows (each course Course Height tall, the band its own height on top), each side about one tile per face as Add
    Tower's were, the eave a quarter tile below the top as Add Tower's did, the roof rising Roof Height from it in
    Roof Bands + 1 rows; a Flat or None roof is the flat top."""
    return {'Sides': max(sides, 4), 'Faces per Side': 0, 'Radius': radius, 'Height': courses * course + band,
            'Rows': courses + (1 if band > 0 else 0), 'Band Course': band, 'Body Top Scale': 1.0, 'Foot Height': 0.0,
            'Roof': roof in ('CONE', 'DOME'), 'Dome Roof': roof == 'DOME', 'Roof Height': roof_height,
            'Roof Overhang': radius * (overhang - 1.0), 'Eave Drop': 0.25 if overhang > 1.0 else 0.0,
            'Roof Rows': roof_bands + 1, 'Roof Top Radius': 0.0, 'Battlement': False}


def preset_values(key):
    """(inputs, turn in degrees) for one of Add Tower's six measured presets (kits.TOWER_PRESETS)."""
    from . import kits
    p = kits.TOWER_PRESETS[key]
    return tower_values(p['sides'], p['radius'], p['courses'], p['course'], p['band'], p['roof'], p['roof_height'],
                        p['roof_bands'], p['overhang']), p.get('rotation', 0.0)


def add_prop(context, kind, values=None, turn=0.0, matrix=None):
    """A Live Tower or Live Pedestal object at the cursor (or with matrix), its inputs at their defaults (in tiles, at
    the scene's Tile Size) and then `values` by name; `turn` turns it about its axis (degrees). Made active."""
    api = core()
    group = make_group(kind)
    name = dict((k, label) for k, label, _ in KINDS)[kind]
    ob = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    api._link(context, ob)
    if matrix is not None:
        ob.matrix_world = matrix
    else:
        ob.location = context.scene.cursor.location
    if turn:
        ob.rotation_euler.z += math.radians(turn)
    ob['ps1_live_asset'] = kind
    t = api.tile_size(context)
    ob['ps1_piece_tile'] = t
    ob.ps1_seat_base = True                 # a roof's overhang cuts no ground
    mod = ob.modifiers.new(name, 'NODES')
    mod.node_group = group
    from . import ps1_modifier_ui
    ps1_modifier_ui(mod)
    mod.show_in_editmode = True
    st = context.scene.ps1_settings
    full = {'Tile Size': t, 'Tint Scale': 0.5 if st.encoding == 'PS1' else 1.0,
            'Material': st.atlas_material or api.ensure_preview_material('Tint', st.encoding)}
    full.update(values or {})
    for key, value in full.items():
        api.gn_set(mod, api._iface_identifier(group, key), value)
    ob.update_tag()
    api._activate(context, ob)
    return ob


def to_tiles(ob, mod, tile):
    """An older Live Tower or Pedestal (group version 10 or before) kept its lengths in scene units: now they are in
    tiles, at Tile Size `tile`, so the piece keeps its size."""
    api = core()
    group = mod.node_group
    for socket in group.interface.items_tree:
        if socket.item_type == 'SOCKET' and socket.in_out == 'INPUT' and socket.name in LENGTHS:
            value = api.gn_get(mod, socket.identifier)
            if value is not None:
                api.gn_set(mod, socket.identifier, float(value) / tile)
    api.gn_set(mod, api._iface_identifier(group, 'Tile Size'), tile)
    ob.update_tag()


def keep_faces_per_side(mod):
    """A Live Tower from a group before version 14 had one face a side: it keeps that (Faces per Side 1) rather than
    the automatic 0 a new tower starts at, so a tower whose sides are wider than a tile and a half builds as before."""
    api = core()
    identifier = api._iface_identifier(mod.node_group, 'Faces per Side')
    if identifier is not None:
        api.gn_set(mod, identifier, 1)
        mod.id_data.update_tag()


class PS1_OT_live_prop_add(bpy.types.Operator):
    """Add an individual live prop (a Live Tower, or a Live Pedestal); select it and change its controls in Start
Here. A Live Tower can start from one of Add Tower's measured towers (Preset)"""
    bl_idname = 'ps1.live_prop_add'
    bl_label = 'Add Live Prop'
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name='Prop', items=KINDS, default='live_tower')
    preset: EnumProperty(name='Preset', items=PRESET_ITEMS, default='NONE',
                         description="A Live Tower set up as one of Add Tower's measured towers")

    @classmethod
    def poll(cls, context):
        if context.mode == 'OBJECT':
            return True
        cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
        return False

    def draw(self, context):
        self.layout.prop(self, 'kind')
        if self.kind == 'live_tower':
            self.layout.prop(self, 'preset')

    def execute(self, context):
        values, turn = (preset_values(self.preset) if self.kind == 'live_tower' and self.preset != 'NONE'
                        else ({}, 0.0))
        ob = add_prop(context, self.kind, values, turn)
        if self.kind == 'live_tower' and self.preset != 'NONE':
            ob.name = PRESET_LABELS[self.preset][0].capitalize()
            ob['ps1_tower_preset'] = self.preset
        return {'FINISHED'}


def register():
    bpy.utils.register_class(PS1_OT_live_prop_add)


def unregister():
    bpy.utils.unregister_class(PS1_OT_live_prop_add)
