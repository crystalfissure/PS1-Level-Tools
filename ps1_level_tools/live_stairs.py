# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Stair Flight: a short flight of real stairs along a guide curve, built the way the original levels
build theirs (measured across every Spyro 1 level):

- one tread quad and one vertical riser quad per step per column across; a 5-step, 1-tile flight is 10 faces;
- rise 0.375 tiles (the common Spyro rise; 0.25, 0.33 and 0.5 also occur), treads on the half-tile grid;
- the flight fits the guide: Fit Rise to Guide takes the step count from the climb and lets the top riser
  absorb the remainder, exactly as Terrace Village does (0.34, 0.34, 0.58); Equal Risers shares the climb out
  instead, every riser the same height (Block Steps' rule), or with Fit Rise to Guide off makes exactly Step Count
  equal risers up the guide's climb;
- cheek walls on either open side: one quad per tread from a level ground line up to a diagonal, plus one
  triangle per riser that resolves the stepped outline without a T-junction (Terrace Village, Metalhead);
- no caps, no underside, no n-gons; the top tread is the landing itself;
- treads, risers and cheeks each take a surface role (Paving, Rock, Rock unless set: Block Steps' Risers choice);
- on a bent guide every riser stands square to it, and inside a bend tighter than the flight is wide that side
  narrows to SHARE of the guide's reach there (the reach rule, 2b: the largest circle tangent to the guide holding
  no other point of it, which is the bend's radius, half the gap between a hairpin's legs, or the crossing with the
  next riser's line) so no step folds through another; a tread turning more than FAN_TURN between its risers is
  fanned into wedges; a side with no room left folds onto the guide, its steps meeting in triangles there; a closed
  guide goes round once and stops a
  tread short of its start.

The node group is built by script on demand, like the Revolve Profile, so a saved file keeps working without
the add-on. Stairs from Edges and Make from Curve → Stairs use it; the Stepped Walk (broad landings between
chunky rises) remains its own kind."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector

from . import contract
from . import node_cache
from .live_revolve import _NB
from .package import core

VERSION = 11         # 11: a guide with no length seen from above builds nothing (it built its cheeks' ends there: triangles without area); 10: Landing at Corner (an L-shaped flight; off, as before); 9: stable half-step count at float32 boundaries; 7: Equal Risers and the Tread, Riser and Cheek Role inputs (no change at their defaults); 6: the reach rule (one empty-circle rule for bends, U-turns and hairpins, risers gated by height); 5: bend fit (inside a bend tighter than the flight is wide, that side narrows so no step folds through the next); 4: Side Skirt (tiles): a stringer band under an open side (0, the default, as before); 3: the inputs are grouped into panels (no input or value changed); 2: Transition (the end on a stored bent run follows it); 1: the flight
GROUP = 'PS1 Live · Stair Flight'
MARKER = 'ps1_live_stairs'
ASSET_ID = 'stair_flight'
KIND = 'STAIRS'

RISE = 0.375      # tiles; the rise most Spyro 1 flights use
TREAD = 0.5       # tiles; 0.5 for 0.375–0.5 rises, 1.0 for 0.33 (Terrace Village)
SHARE = 0.75      # a side reaches at most this share of the guide's reach on that side (the empty tangent circle's radius)
CLEAR = 0.04      # tiles: and stops at least this far from the other line (the T-junction distance is 0.02)
FAN_TURN = 1.3963 # radians (80°): a tread turning more than this between its risers is fanned into wedges of at most this (60° and 45° made more faults on near-reversals in the sweeps)
FAN_MAX = 5       # at most this many fan rings per tread
SAMPLES = 96      # guide samples the reach is measured against
NEAR = 1          # stations: ring lines this close along the guide are tested for crossing (further on, the circle rule; 2–4 made more faults in the sweeps, not fewer)
RESOLUTION = 48   # the plan's segments per Bezier span while the flight samples it

# Measured flights (STAIR_GRAMMAR_S1): rise, tread, steps, width, columns across, cheeks,
# cheek drop — all in tiles. The rise ladder is 0.25 · 0.33 · 0.375 · 0.5; treads pair with the rise.
PRESETS = {
    'COMMON': ('Common (0.375 / 0.5)', 'The rise and tread most Spyro 1–2 flights use: Misty Bog, Metalhead, '
                                       'Jacques, Idol Springs, Dragon Shores. 4 steps, 1 tile wide, cheeks',
               dict(rise=0.375, tread=0.5, steps=4, width=1.0, columns=1, cheeks=True, cheek_drop=0.5)),
    'TERRACE': ('Terrace Village (0.33 / 1.0)', 'Three gentle steps, 1 tile wide, a cheek each side dropping 0.34; '
                                                'the top riser took the remainder (0.34, 0.34, 0.58)',
                dict(rise=0.33, tread=1.0, steps=3, width=1.0, columns=1, cheeks=True, cheek_drop=0.34)),
    'JACQUES': ('Jacques (0.375 / 0.5, 6 steps)', 'The longest Spyro 1 flight: six steps, 2.2 tiles wide in three '
                                                   'columns, cut into the terrain so no cheeks',
                dict(rise=0.375, tread=0.5, steps=6, width=2.25, columns=3, cheeks=False, cheek_drop=0.5)),
    'DREAM': ('Dream Weavers (0.5 / 0.5)', 'Steep: four half-tile steps, 2 tiles wide in two columns, no cheeks',
              dict(rise=0.5, tread=0.5, steps=4, width=2.0, columns=2, cheeks=False, cheek_drop=0.5)),
    'CLIFF_TOWN': ('Cliff Town (0.25 / 1.25)', 'Shallow, the way Spyro 3 leans: four quarter-tile steps on '
                                               '1.25-tile treads, 2 tiles wide in two columns, no cheeks',
                   dict(rise=0.25, tread=1.25, steps=4, width=2.0, columns=2, cheeks=False, cheek_drop=0.5)),
}
RISES = ((0.25, '0.25 (Cliff Town, Spyro 3)'), (0.33, '0.33 (Terrace Village, Dark Passage)'),
         (0.375, '0.375 (most flights)'), (0.5, '0.5 (Dream Weavers)'))
SOCKETS = (
    # name, type, default, lo, hi, description
    ('Step Count', 'NodeSocketInt', 4, 1, 24, 'Steps when the guide is level or Fit Rise to Guide is off. '
                                              'Spyro flights are 3–6 steps; longer climbs use landings between'),
    ('Rise (tiles)', 'NodeSocketFloat', RISE, 0.1, 1.5, 'Height of each riser. The original levels use 0.375 most, '
                                                      'also 0.25, 0.33 and 0.5; nothing above 0.75'),
    ('Fit Rise to Guide', 'NodeSocketBool', True, None, None, "The guide's climb decides the step count at this "
                                                              'rise, and the top riser takes the remainder (as '
                                                              'Terrace Village does). Off: Step Count steps of '
                                                              'Rise from the guide start'),
    ('Equal Risers', 'NodeSocketBool', False, None, None, 'Every riser the same height. With Fit Rise to Guide: the '
                                                          "climb at this Rise rounded to whole steps, the climb shared "
                                                          'equally between them (Block Steps\' rule; off, the top riser '
                                                          'takes the remainder). Without it: exactly Step Count equal '
                                                          "risers up the guide's climb"),
    ('Width (tiles)', 'NodeSocketFloat', 1.0, 0.25, 24.0, 'Clear walking width. Spyro flights are 1–2 tiles'),
    ('Quads Across', 'NodeSocketInt', 1, 1, 12, 'Columns across the width; the originals use one per tile'),
    ('Landing at Corner', 'NodeSocketBool', False, None, None, "Where the guide turns at its second point (15 to 150 "
                                                               "degrees): a flat landing as wide as the flight at that "
                                                               "point's height, the run before it straight from the "
                                                               "guide's start and the run after it straight to its end, "
                                                               "each square to the landing (an L-shaped flight). Off, or "
                                                               "on a guide that does not turn there: the flight follows "
                                                               "the guide, fanning its treads round a bend"),
    ('Left Cheek', 'NodeSocketBool', True, None, None, 'A cheek wall on the left (walking up) down to the ground line'),
    ('Right Cheek', 'NodeSocketBool', True, None, None, 'A cheek wall on the right (walking up) down to the ground line'),
    ('Cheek Drop (tiles)', 'NodeSocketFloat', 0.5, 0.0, 10.0, 'How far the ground line sits below the bottom '
                                                               'tread. 0 lets the first cheek start at the bottom edge'),
    ('Side Skirt (tiles)', 'NodeSocketFloat', 0.0, 0.0, 10.0, 'On a side with no cheek: a skirt this deep under the '
                                                               'steps, parallel to the climb, with a triangle up to each '
                                                               'tread (built like a cheek). 0 leaves the side open, as the '
                                                               'flights cut into terrain have it (Jacques, Dream Weavers, '
                                                               'Cliff Town)'),
    ('Tread Role', 'NodeSocketInt', contract.ROLES.index('paving'), 0, len(contract.ROLES) - 1,
     'Surface role of the treads (the faces that point up): ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES))),
    ('Riser Role', 'NodeSocketInt', contract.ROLES.index('rock'), 0, len(contract.ROLES) - 1,
     'Surface role of the risers: Rock reads as blocks of stone, Paving as the treads carried down'),
    ('Cheek Role', 'NodeSocketInt', contract.ROLES.index('rock'), 0, len(contract.ROLES) - 1,
     'Surface role of the cheek walls and side skirts'),
    ('Tint', 'NodeSocketColor', (0.5, 0.5, 0.5, 1.0), None, None, 'Base vertex colour (0.5 grey is neutral in PS1 encoding)'),
    ('Shade Sides', 'NodeSocketFloat', 0.8, 0.0, 1.0, 'Tint multiplier for the risers and cheeks'),
    ('Tile Size', 'NodeSocketFloat', 2.048, 0.001, 2048.0, 'Scene units per tile'),
    ('Material', 'NodeSocketMaterial', None, None, None, ''),
)
# The modifier shows the inputs in these panels (title, hint, starts closed, inputs in the order shown).
PANELS = (
    ('Flight', 'How many steps, how high each one is and how wide the flight is', False,
     ('Rise (tiles)', 'Fit Rise to Guide', 'Equal Risers', 'Step Count', 'Width (tiles)', 'Quads Across',
      'Landing at Corner')),
    ('Cheeks', 'The side walls down to the ground on either side, or a skirt under an open side', False,
     ('Left Cheek', 'Right Cheek', 'Cheek Drop (tiles)', 'Side Skirt (tiles)')),
    ('Roles', 'The surface role each kind of face gets', True, ('Tread Role', 'Riser Role', 'Cheek Role')),
    ('Surface', 'Vertex colour, shading, tile size and material', True,
     ('Tint', 'Shade Sides', 'Tile Size', 'Material')),
)


def _flight_nodes(b, gi, tile, guide, extra):
    """Sections 0 to 4 on one guide: the flight's treads, risers and cheeks, merged. `extra` (scene units) lowers the
    cheeks' ground line further below the guide's lower end, so a run starting on a landing stands its cheeks on
    the same ground as the run below it."""
    m = b.math
    drop_tiles = m('ADD', gi['Cheek Drop (tiles)'], m('DIVIDE', extra, tile, (-2600, -700)), (-2450, -700))

    def sample(curve, factor, loc):
        n = b.node('GeometryNodeSampleCurve', loc, mode='FACTOR', data_type='FLOAT')
        b.feed(n.inputs['Curves'], curve)
        b.feed(n.inputs['Factor'], factor)
        return n.outputs

    # 0 · a stored run (Transition): Stairs from Edges keeps a bent run of edges on the guide as a poly spline with
    #     every radius 0 (a radius-0 path would make nothing, so no real guide is one). The guide is the rest.
    def on_curves(field, loc):
        n = b.node('GeometryNodeFieldOnDomain', loc, data_type='FLOAT', domain='CURVE')
        b.feed(n.inputs['Value'], field)
        return n.outputs['Value']
    is_run = m('GREATER_THAN', on_curves(m('LESS_THAN', b.node('GeometryNodeInputRadius', (-2700, 900)).outputs['Radius'], 1e-6,
                                         (-2600, 900)), (-2500, 900)), 0.999, (-2400, 900))

    def keep_curves(drop, loc):
        n = b.node('GeometryNodeDeleteGeometry', loc, domain='CURVE')
        b.feed(n.inputs['Geometry'], guide)
        b.feed(n.inputs['Selection'], drop)
        return n.outputs['Geometry']
    path_in = keep_curves(is_run, (-2300, 900))
    run = keep_curves(m('SUBTRACT', 1.0, is_run, (-2400, 1100)), (-2300, 1100))
    n_run = b.node('GeometryNodeAttributeDomainSize', (-2100, 1100), component='CURVE')
    b.feed(n_run.inputs['Geometry'], run)
    run_ok = m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', n_run.outputs['Point Count'],
                                            m('ADD', gi['Quads Across'], 1.0, (-2000, 1250)), (-1900, 1150)), None,
                              (-1800, 1150)), 0.5, (-1700, 1150))
    run_pos = b.node('GeometryNodeInputPosition', (-2100, 1300)).outputs['Position']

    def run_vertex(index, loc):
        n = b.node('GeometryNodeSampleIndex', loc, data_type='FLOAT_VECTOR', domain='POINT')
        b.feed(n.inputs['Geometry'], run)
        b.feed(n.inputs['Value'], run_pos)
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']

    # 1 · the guide: its plan (Z flattened), start and end heights, which way it climbs
    start_z = b.sep(sample(path_in, 0.0, (-2100, 500))['Position'], (-1900, 500))['Z']
    end_z = b.sep(sample(path_in, 1.0, (-2100, 300))['Position'], (-1900, 300))['Z']
    signed = m('SUBTRACT', end_z, start_z, (-1700, 400))
    reverse = m('LESS_THAN', signed, 0.0, (-1550, 400))
    climb = m('ABSOLUTE', signed, None, (-1550, 250))
    lower = b.node('ShaderNodeMix', (-1400, 500), data_type='FLOAT')
    b.feed(lower.inputs['Factor'], reverse)
    b.feed(lower.inputs['A'], start_z)
    b.feed(lower.inputs['B'], end_z)
    lower = lower.outputs['Result']
    plan = b.node('GeometryNodeTransform', (-2100, 100))
    b.feed(plan.inputs['Geometry'], path_in)
    b.feed(plan.inputs['Scale'], (1.0, 1.0, 0.0))
    # sampled finely (a Bezier's default 12 segments per span give station tangents that are the polyline's chords,
    # which the reach rule reads as kinks)
    fine = b.node('GeometryNodeSetSplineResolution', (-1950, 100))
    b.feed(fine.inputs['Geometry'], plan.outputs['Geometry'])
    b.feed(fine.inputs['Resolution'], RESOLUTION)
    plan = fine.outputs['Geometry']

    # 2 · steps: count, rise and the height of each riser top
    rise = m('MULTIPLY', gi['Rise (tiles)'], tile, (-1700, 50))
    # Match the F9 plan-length count, including exact half steps after float32 guide coordinates are evaluated.
    fitted = m('MAXIMUM', m('FLOOR', m('ADD', m('DIVIDE', climb, rise, (-1550, -50)), 0.500001),
                              None, (-1400, -50)), 1.0, (-1250, -50))
    usable = m('GREATER_THAN', climb, m('MULTIPLY', rise, 0.5, (-1550, -200)), (-1400, -200))
    fit = m('MULTIPLY', gi['Fit Rise to Guide'], usable, (-1250, -200))
    count = b.node('ShaderNodeMix', (-1100, -100), data_type='FLOAT')
    b.feed(count.inputs['Factor'], fit)
    b.feed(count.inputs['A'], gi['Step Count'])
    b.feed(count.inputs['B'], fitted)
    count = count.outputs['Result']
    # Equal Risers: every riser climb / count (a guide too level to climb keeps Rise, as Fit Rise to Guide does)
    equal = m('MULTIPLY', gi['Equal Risers'], usable, (-1250, -500))
    riser_h = b.node('ShaderNodeMix', (-1100, -500), data_type='FLOAT')
    b.feed(riser_h.inputs['Factor'], equal)
    b.feed(riser_h.inputs['A'], rise)
    b.feed(riser_h.inputs['B'], m('DIVIDE', climb, m('MAXIMUM', count, 1.0, (-1250, -650)), (-1100, -650)))
    riser_h = riser_h.outputs['Result']                              # the height of each riser below the top one
    top = b.node('ShaderNodeMix', (-1100, -300), data_type='FLOAT')
    b.feed(top.inputs['Factor'], fit)
    b.feed(top.inputs['A'], m('MULTIPLY', count, riser_h, (-1250, -350)))
    b.feed(top.inputs['B'], climb)
    top = top.outputs['Result']
    # A closed guide: the flight goes round once and stops a tread short of where it started, so its top never stands
    # on its own first riser (the last cheek would run down through the first step: T-junctions at the seam). The
    # stations then sit at `span` of the guide per unit of the climb; an open guide's span is exactly 1.
    closed = b.node('GeometryNodeSampleCurve', (-2100, 700), mode='FACTOR', data_type='FLOAT')
    b.feed(closed.inputs['Curves'], path_in)
    b.feed(closed.inputs['Value'], b.node('GeometryNodeInputSplineCyclic', (-2300, 700)).outputs['Cyclic'])
    span = m('SUBTRACT', 1.0, m('DIVIDE', closed.outputs['Value'], m('ADD', count, 1.0, (-1100, 700)), (-950, 700)),
             (-800, 700))

    def z_of(j, loc):
        """Height above the lower end of riser top j (0 = the bottom edge); the top tread takes the remainder."""
        below = m('MULTIPLY', j, riser_h, loc)
        last = m('GREATER_THAN', j, m('SUBTRACT', count, 0.5, (loc[0] - 150, loc[1] - 120)), (loc[0], loc[1] - 120))
        n = b.node('ShaderNodeMix', (loc[0] + 150, loc[1]), data_type='FLOAT')
        b.feed(n.inputs['Factor'], last)
        b.feed(n.inputs['A'], below)
        b.feed(n.inputs['B'], top)
        return n.outputs['Result']

    def at(fraction, lateral, z, loc):
        """World position: along the plan curve at `fraction` of the climb (from the lower end), `lateral`
        to the left (already fitted to the bend, see `at_station`), `z` above the lower end."""
        f = b.node('ShaderNodeMix', loc, data_type='FLOAT')
        on_guide = m('MULTIPLY', fraction, span, (loc[0] - 300, loc[1]))
        b.feed(f.inputs['Factor'], reverse)
        b.feed(f.inputs['A'], on_guide)
        b.feed(f.inputs['B'], m('SUBTRACT', 1.0, on_guide, (loc[0] - 150, loc[1] - 100)))
        s = sample(plan, f.outputs['Result'], (loc[0] + 150, loc[1]))
        sign = b.node('ShaderNodeMix', (loc[0] + 150, loc[1] - 200), data_type='FLOAT')
        b.feed(sign.inputs['Factor'], reverse)
        b.feed(sign.inputs['A'], 1.0)
        b.feed(sign.inputs['B'], -1.0)
        tangent = b.node('ShaderNodeVectorMath', (loc[0] + 300, loc[1] - 150), operation='SCALE')
        b.feed(tangent.inputs['Vector'], s['Tangent'])
        b.feed(tangent.inputs['Scale'], sign.outputs['Result'])
        side = b.node('ShaderNodeVectorMath', (loc[0] + 450, loc[1] - 150), operation='CROSS_PRODUCT')
        b.feed(side.inputs['Vector'], (0.0, 0.0, 1.0))
        b.feed(side.inputs['Vector_001'], tangent.outputs['Vector'])
        side_n = b.node('ShaderNodeVectorMath', (loc[0] + 600, loc[1] - 150), operation='NORMALIZE')
        b.feed(side_n.inputs['Vector'], side.outputs['Vector'])
        offset = b.node('ShaderNodeVectorMath', (loc[0] + 750, loc[1] - 150), operation='SCALE')
        b.feed(offset.inputs['Vector'], side_n.outputs['Vector'])
        b.feed(offset.inputs['Scale'], lateral)
        p = b.node('ShaderNodeVectorMath', (loc[0] + 900, loc[1]), operation='ADD')
        b.feed(p.inputs['Vector'], s['Position'])
        b.feed(p.inputs['Vector_001'], offset.outputs['Vector'])
        q = b.node('ShaderNodeVectorMath', (loc[0] + 1050, loc[1]), operation='ADD')
        b.feed(q.inputs['Vector'], p.outputs['Vector'])
        b.feed(q.inputs['Vector_001'], b.xyz(0.0, 0.0, m('ADD', lower, z, (loc[0] + 900, loc[1] - 250)), (loc[0] + 1050, loc[1] - 250)))
        # Transition: a point at the guide's start (where Stairs from Edges began) when a run is stored there goes
        # onto that run: column c of the Quads Across + 1 on the run's vertex c (sides on its ends), at its own
        # height above the run. The first tread (or, going down, the top one) is then the transition.
        x0, y0 = loc[0] + 1200, loc[1]
        col = m('MULTIPLY', m('DIVIDE', m('ADD', lateral, half, (x0, y0 - 100)), m('MAXIMUM', width, 1e-6, (x0, y0 - 200)),
                                (x0 + 100, y0 - 100)), gi['Quads Across'], (x0 + 200, y0 - 100))
        col = m('MINIMUM', m('MAXIMUM', col, 0.0, (x0 + 300, y0 - 100)), gi['Quads Across'], (x0 + 400, y0 - 100))
        c0 = m('MINIMUM', m('FLOOR', col, None, (x0 + 500, y0 - 100)),
               m('MAXIMUM', m('SUBTRACT', gi['Quads Across'], 1.0, (x0 + 500, y0 - 250)), 0.0, (x0 + 600, y0 - 250)),
               (x0 + 700, y0 - 100))
        frac = m('SUBTRACT', col, c0, (x0 + 800, y0 - 100))
        a_ = run_vertex(c0, (x0 + 900, y0))
        b_ = run_vertex(m('ADD', c0, 1.0, (x0 + 800, y0 - 300)), (x0 + 900, y0 - 200))
        on = b.node('ShaderNodeVectorMath', (x0 + 1100, y0 - 100), operation='SUBTRACT')
        b.feed(on.inputs['Vector'], b_)
        b.feed(on.inputs['Vector_001'], a_)
        step = b.node('ShaderNodeVectorMath', (x0 + 1250, y0 - 100), operation='SCALE')
        b.feed(step.inputs['Vector'], on.outputs['Vector'])
        b.feed(step.inputs['Scale'], frac)
        r = b.node('ShaderNodeVectorMath', (x0 + 1400, y0 - 100), operation='ADD')
        b.feed(r.inputs['Vector'], a_)
        b.feed(r.inputs['Vector_001'], step.outputs['Vector'])
        up = m('SUBTRACT', m('ADD', lower, z, (x0 + 1250, y0 - 300)), start_z, (x0 + 1400, y0 - 300))
        r2 = b.node('ShaderNodeVectorMath', (x0 + 1550, y0 - 100), operation='ADD')
        b.feed(r2.inputs['Vector'], r.outputs['Vector'])
        b.feed(r2.inputs['Vector_001'], b.xyz(0.0, 0.0, up, (x0 + 1400, y0 - 450)))
        at_start = m('MULTIPLY', m('LESS_THAN', f.outputs['Result'], 1e-6, (x0 + 1400, y0 + 150)), run_ok, (x0 + 1550, y0 + 150))
        sw = b.node('GeometryNodeSwitch', (x0 + 1700, y0), input_type='VECTOR')
        b.feed(sw.inputs['Switch'], at_start)
        b.feed(sw.inputs['True'], r2.outputs['Vector'])
        b.feed(sw.inputs['False'], q.outputs['Vector'])
        return sw.outputs['Output']

    def grid(nx, ny, loc):
        """A Mesh Grid and its (column, row) fields; points are numbered Y-fastest: index = column * ny + row."""
        n = b.node('GeometryNodeMeshGrid', loc)
        b.feed(n.inputs['Size X'], 1.0)
        b.feed(n.inputs['Size Y'], 1.0)
        b.feed(n.inputs['Vertices X'], nx)
        b.feed(n.inputs['Vertices Y'], ny)
        idx = b.node('GeometryNodeInputIndex', (loc[0], loc[1] - 150)).outputs['Index']
        row = m('MODULO', idx, ny, (loc[0] + 150, loc[1] - 150))
        col = m('FLOOR', m('DIVIDE', idx, ny, (loc[0] + 150, loc[1] - 300)), None, (loc[0] + 300, loc[1] - 300))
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

    width = m('MULTIPLY', gi['Width (tiles)'], tile, (-1700, -500))
    half = m('MULTIPLY', width, 0.5, (-1550, -500))
    across = gi['Quads Across']
    skirt_on = m('GREATER_THAN', gi['Side Skirt (tiles)'], 0.001, (-750, -800))

    # 2b · bend fit: the reach rule. A ring sweep (here a riser line every step, each square to the guide) stays
    #      free of folds exactly as far as the guide's *reach* on that side: the radius of the largest circle tangent
    #      to the guide at the riser that holds no other riser point (the distance to the guide's medial axis). One
    #      formula gives it for every pair of risers a and c: with q = c - a in plan and h = how far c lies to a's
    #      side, the circle through c tangent at a has radius |q|² / 2h. Against the next riser it is the bend's
    #      radius (the two risers' lines cross there, the local fold); against a riser on the far leg of a hairpin it
    #      is half the gap between the legs; against a riser further round a U-turn it catches a side that would run
    #      back through steps two or three along, which no pair of crossing lines reports. Each side reaches at most
    #      SHARE of its reach. Risers that cannot touch in height do not count against each other (an open flight's
    #      upper leg passing over its lower leg); each riser's height band runs from its tread down one rise, or down
    #      to its cheek's foot or its skirt. The factors are exactly 1 wherever the flight already fits, so a straight
    #      flight, the outside of a bend and gentle bends are unchanged. `edit_common.reach` is the same rule in Python.
    def frame(fraction, loc):
        """(position, unit vector to the left walking up) on the plan at `fraction` of the climb from the lower end."""
        f = b.node('ShaderNodeMix', loc, data_type='FLOAT')
        on_guide = m('MULTIPLY', fraction, span, (loc[0] - 300, loc[1]))
        b.feed(f.inputs['Factor'], reverse)
        b.feed(f.inputs['A'], on_guide)
        b.feed(f.inputs['B'], m('SUBTRACT', 1.0, on_guide, (loc[0] - 150, loc[1] - 100)))
        s = sample(plan, f.outputs['Result'], (loc[0] + 150, loc[1]))
        tangent = b.node('ShaderNodeVectorMath', (loc[0] + 300, loc[1] - 150), operation='SCALE')
        b.feed(tangent.inputs['Vector'], s['Tangent'])
        b.feed(tangent.inputs['Scale'], m('SUBTRACT', 1.0, m('MULTIPLY', reverse, 2.0, (loc[0] + 150, loc[1] - 300)),
                                          (loc[0] + 300, loc[1] - 300)))
        left = b.node('ShaderNodeVectorMath', (loc[0] + 450, loc[1] - 150), operation='CROSS_PRODUCT')
        b.feed(left.inputs['Vector'], (0.0, 0.0, 1.0))
        b.feed(left.inputs['Vector_001'], tangent.outputs['Vector'])
        unit = b.node('ShaderNodeVectorMath', (loc[0] + 600, loc[1] - 150), operation='NORMALIZE')
        b.feed(unit.inputs['Vector'], left.outputs['Vector'])
        return s['Position'], unit.outputs['Vector']

    def switch(condition, yes, no, loc):
        n = b.node('GeometryNodeSwitch', loc, input_type='FLOAT')
        b.feed(n.inputs['Switch'], condition)
        b.feed(n.inputs['True'], yes)
        b.feed(n.inputs['False'], no)
        return n.outputs['Output']

    def capture(geometry, items, loc):
        """Capture fields once on a geometry's points: (geometry, {name: field reading the stored values})."""
        n = b.node('GeometryNodeCaptureAttribute', loc, domain='POINT')
        for name, _value in items:
            n.capture_items.new('VECTOR', name)
        b.feed(n.inputs['Geometry'], geometry)
        for name, value in items:
            b.feed(n.inputs[name], value)
        return n.outputs['Geometry'], {name: n.outputs[name] for name, _value in items}

    def read(geometry, value, index, loc):
        n = b.node('GeometryNodeSampleIndex', loc, data_type='FLOAT_VECTOR', domain='POINT')
        b.feed(n.inputs['Geometry'], geometry)
        b.feed(n.inputs['Value'], value)
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']

    def dot(u, v, loc):
        n = b.node('ShaderNodeVectorMath', loc, operation='DOT_PRODUCT')
        b.feed(n.inputs['Vector'], u)
        b.feed(n.inputs['Vector_001'], v)
        return n.outputs['Value']

    # 2c · stations. A tread is one quad between two risers, so it turns as much as the guide turns between them; past
    #      FAN_TURN it would twist (its two riser lines point away from each other and its side edges cross), which no
    #      narrowing can mend. Such a tread is fanned instead: `sub` extra rings at the tread's height, spread evenly
    #      round the turn, so each wedge turns at most FAN_TURN (the Stepped Walk's fanning steps, and a spiral
    #      stair's). `sub` is the same for every tread (one grid); a tread that needs no fan puts its extra rings on
    #      its far riser, where Merge by Distance welds them away, so it stays the one quad it was. The stations are
    #      the risers and the fan rings in order: station s = riser k = s // (sub + 1), fan point t = s % (sub + 1).
    lines = m('ADD', count, 1.0, (-1850, -2700))                 # riser lines 0 .. count
    risers = b.node('GeometryNodePoints', (-1700, -2700))
    b.feed(risers.inputs['Count'], lines)
    k = b.node('GeometryNodeInputIndex', (-1850, -2850)).outputs['Index']
    _here, riser_left = frame(m('DIVIDE', k, count, (-1700, -2850)), (-1550, -2850))
    risers, RL = capture(risers.outputs['Points'], (('Left', riser_left),), (-800, -2700))
    next_left = read(risers, RL['Left'], m('MINIMUM', m('ADD', k, 1.0, (-700, -2850)), count, (-600, -2850)), (-500, -2850))
    cross = b.node('ShaderNodeVectorMath', (-500, -3000), operation='CROSS_PRODUCT')
    b.feed(cross.inputs['Vector'], RL['Left'])
    b.feed(cross.inputs['Vector_001'], next_left)
    turn = m('ABSOLUTE', m('ARCTAN2', b.sep(cross.outputs['Vector'], (-350, -3000))['Z'], dot(RL['Left'], next_left, (-350, -3100)),
                           (-200, -3000)), None, (-50, -3000))                     # radians, between riser k and k + 1
    fan = m('GREATER_THAN', turn, FAN_TURN, (100, -3000))
    risers, RF = capture(risers, (('Fan', b.xyz(fan, 0.0, 0.0, (100, -3150))),), (250, -2700))
    most = b.node('GeometryNodeAttributeStatistic', (400, -2700), data_type='FLOAT', domain='POINT')
    b.feed(most.inputs['Geometry'], risers)
    b.feed(most.inputs['Attribute'], turn)
    sub = m('MINIMUM', m('MAXIMUM', m('SUBTRACT', m('CEIL', m('DIVIDE', most.outputs['Max'], FAN_TURN, (550, -2700)), None, (700, -2700)),
                                      1.0, (850, -2700)), 0.0, (1000, -2700)), float(FAN_MAX), (1150, -2700))
    per = m('ADD', sub, 1.0, (1300, -2700))                        # stations per step
    stations_n = m('ADD', m('MULTIPLY', count, per, (-1850, -3300)), 1.0, (-1700, -3300))

    def station_fraction(station, loc):
        """Where station s stands on the guide, as a fraction of the climb: riser k, or fan point t of k's tread
        (its far riser when that tread is not fanned)."""
        kk = m('MINIMUM', m('FLOOR', m('DIVIDE', station, per, loc), None, (loc[0] + 150, loc[1])), count, (loc[0] + 300, loc[1]))
        t = m('SUBTRACT', station, m('MULTIPLY', kk, per, (loc[0] + 300, loc[1] - 150)), (loc[0] + 450, loc[1] - 150))
        fanned = b.sep(read(risers, RF['Fan'], kk, (loc[0] + 450, loc[1] - 300)), (loc[0] + 600, loc[1] - 300))['X']
        spread = switch(fanned, m('DIVIDE', t, per, (loc[0] + 600, loc[1] - 150)), m('GREATER_THAN', t, 0.5, (loc[0] + 600, loc[1] - 450)),
                        (loc[0] + 750, loc[1] - 150))
        return m('DIVIDE', m('ADD', kk, spread, (loc[0] + 900, loc[1])), count, (loc[0] + 1050, loc[1])), kk, t

    # one point per station, holding its plan point, its left, its fraction and its height band (tread height, depth
    # below): a cheek stands on the level ground line Cheek Drop below the lower end; a skirt hangs Side Skirt below
    # each tread
    stations = b.node('GeometryNodePoints', (-1700, -3450))
    b.feed(stations.inputs['Count'], stations_n)
    st = b.node('GeometryNodeInputIndex', (-1850, -3600)).outputs['Index']
    fraction, st_k, st_t = station_fraction(st, (-1700, -3600))
    here, here_left = frame(fraction, (-1550, -3750))
    z_k = z_of(m('ADD', st_k, m('GREATER_THAN', st_t, 0.5, (-1550, -3950)), (-1400, -3950)), (-1250, -3950))
    cheek_depth = m('ADD', z_k, m('MULTIPLY', drop_tiles, tile, (-1550, -4050)), (-1400, -4050))
    walled_depth = m('MAXIMUM', m('MULTIPLY', m('MAXIMUM', gi['Left Cheek'], gi['Right Cheek'], (-1550, -4150)), cheek_depth,
                                  (-1250, -4150)),
                     m('MULTIPLY', gi['Side Skirt (tiles)'], tile, (-1400, -4250)), (-1250, -4250))
    depth = m('MAXIMUM', walled_depth, riser_h, (-1100, -4150))
    band = b.xyz(z_k, depth, fraction, (-950, -4050))
    stations, R = capture(stations.outputs['Points'], (('Here', here), ('Left', here_left), ('Band', band)), (-800, -3450))

    # The guide, sampled densely (SAMPLES points along the plan): the reach is measured against the whole guide, not
    # only the stations, since the guide bends between stations too (a U-turn inside one tread). Each sample carries
    # the flight's height band there: the tread it is under and that tread's depth.
    samples = b.node('GeometryNodePoints', (-1700, -4200))
    b.feed(samples.inputs['Count'], SAMPLES)
    sj = b.node('GeometryNodeInputIndex', (-1850, -4350)).outputs['Index']
    s_fraction = m('DIVIDE', sj, float(SAMPLES - 1), (-1700, -4350))
    s_here, _s_left = frame(s_fraction, (-1550, -4350))
    s_step = m('MINIMUM', m('CEIL', m('SUBTRACT', m('MULTIPLY', s_fraction, count, (-1550, -4500)), 1e-4, (-1400, -4500)), None, (-1250, -4500)),
               count, (-1100, -4500))
    s_z = z_of(s_step, (-1250, -4650))
    s_cheek = m('ADD', s_z, m('MULTIPLY', drop_tiles, tile, (-1550, -4750)), (-1400, -4750))
    s_walled = m('MAXIMUM', m('MULTIPLY', m('MAXIMUM', gi['Left Cheek'], gi['Right Cheek'], (-1550, -4850)), s_cheek, (-1250, -4850)),
                 m('MULTIPLY', gi['Side Skirt (tiles)'], tile, (-1400, -4950)), (-1250, -4950))
    s_band = b.xyz(s_z, m('MAXIMUM', s_walled, riser_h, (-1100, -4850)), s_fraction, (-950, -4750))
    samples, SB = capture(samples.outputs['Points'], (('Here', s_here), ('Band', s_band)), (-800, -4200))

    # one point per (station a, guide sample c): a = index // SAMPLES, c = index % SAMPLES
    pairs = b.node('GeometryNodePoints', (-1700, -4500))
    b.feed(pairs.inputs['Count'], m('MULTIPLY', stations_n, float(SAMPLES), (-1850, -4500)))
    q = b.node('GeometryNodeInputIndex', (-1850, -4650)).outputs['Index']
    a = m('FLOOR', m('DIVIDE', q, float(SAMPLES), (-1700, -4650)), None, (-1550, -4650))
    c = m('SUBTRACT', q, m('MULTIPLY', a, float(SAMPLES), (-1550, -4800)), (-1400, -4800))
    pa, na = read(stations, R['Here'], a, (-1250, -4500)), read(stations, R['Left'], a, (-1250, -4650))
    pc = read(samples, SB['Here'], c, (-1250, -4800))
    band_a, band_c = b.sep(read(stations, R['Band'], a, (-1250, -4950)), (-1100, -4950)), b.sep(read(samples, SB['Band'], c, (-1250, -5100)), (-1100, -5100))
    apart = b.node('ShaderNodeVectorMath', (-1100, -4800), operation='SUBTRACT')
    b.feed(apart.inputs['Vector'], pc)
    b.feed(apart.inputs['Vector_001'], pa)
    squared = dot(apart.outputs['Vector'], apart.outputs['Vector'], (-950, -4800))
    toward = dot(apart.outputs['Vector'], na, (-950, -4650))                 # how far c lies to a's left (negative: right)
    tiny = m('MULTIPLY', tile, 1e-6, (-950, -5250))
    # the station's and the sample's height bands overlap (always near the station: the tread there folds)
    steps_apart = m('MULTIPLY', m('ABSOLUTE', m('SUBTRACT', band_a['Z'], band_c['Z'], (-950, -5400)), None, (-800, -5400)), count, (-650, -5400))
    overlap = m('MULTIPLY', m('LESS_THAN', m('SUBTRACT', band_c['X'], band_a['X'], (-950, -5550)), band_c['Y'], (-800, -5550)),
                m('LESS_THAN', m('SUBTRACT', band_a['X'], band_c['X'], (-950, -5700)), band_a['Y'], (-800, -5700)), (-650, -5600))
    # a sample within one station of a is left to the crossing test below (the guide there is sampled as the
    # polyline it is drawn with, and the circle through a sample just past a kink in it is small for no reason)
    far = m('GREATER_THAN', steps_apart, m('DIVIDE', 1.0, per, (-800, -5750)), (-650, -5750))
    counts = m('MULTIPLY', overlap, far, (-500, -5600))
    nearest = []
    for i, side in enumerate((1.0, -1.0)):
        y = -4500 - 300 * i
        h = m('MULTIPLY', toward, side, (-650, y))
        radius = m('DIVIDE', squared, m('MULTIPLY', h, 2.0, (-500, y - 100)), (-350, y))
        reach = switch(m('MULTIPLY', counts, m('GREATER_THAN', h, tiny, (-350, y - 150)), (-200, y - 150)),
                       m('MULTIPLY', radius, SHARE, (-200, y)), 1e9, (-50, y))
        least = b.node('GeometryNodeFieldMinAndMax', (850, y), data_type='FLOAT', domain='POINT')
        b.feed(least.inputs['Value'], reach)
        b.feed(least.inputs['Group ID'], a)
        nearest.append(least.outputs['Min'])
    pairs, P = capture(pairs.outputs['Points'], (('Nearest', b.xyz(nearest[0], nearest[1], 0.0, (1000, -4650))),),
                       (1150, -4500))
    # back on the stations: each side's factor, exactly 1 where the side fits, so the flight moves nothing there. A
    # side left too narrow for its columns to keep CLEAR apart folds onto the guide instead, exactly, so its columns weld
    # into triangles there rather than crowding into T-junctions (a sharp corner's inside).
    clear = m('MULTIPLY', tile, CLEAR, (-800, -5100))
    _room = b.sep(read(pairs, P['Nearest'], m('MULTIPLY', st, float(SAMPLES), (1150, -4800)), (1300, -4650)), (1450, -4650))
    room = {'X': _room['X'], 'Y': _room['Y']}
    # The local fold: the quad between station a and its neighbour twists when the two station lines cross within
    # reach (inside a bend, the lines lean together and meet near the bend's centre). Along a's line the crossing
    # with neighbour n lies at cross(n - a, n_left) / cross(a_left, n_left); a's side toward it reaches SHARE of the
    # way and stops CLEAR short of the other line (CLEAR / sin of the angle between them).
    def cross_z(u, v, loc):
        n = b.node('ShaderNodeVectorMath', loc, operation='CROSS_PRODUCT')
        b.feed(n.inputs['Vector'], u)
        b.feed(n.inputs['Vector_001'], v)
        return b.sep(n.outputs['Vector'], (loc[0] + 150, loc[1]))['Z']
    local = {'X': [], 'Y': []}
    for j, step in enumerate([float(d) for d in range(-NEAR, NEAR + 1) if d]):
        y = -5400 - 400 * j
        # the neighbour `step` stations along; when it stands on this station (a fan point on its riser, the two
        # rings are one), the one beyond it, so both rings read the same crossing and keep one width
        last = m('SUBTRACT', stations_n, 1.0, (-800, y - 100))
        nb = m('MINIMUM', m('MAXIMUM', m('ADD', st, step, (-800, y)), 0.0, (-650, y)), last, (-500, y))
        pn = read(stations, R['Here'], nb, (-350, y))
        same = b.node('ShaderNodeVectorMath', (-350, y + 150), operation='DISTANCE')
        b.feed(same.inputs['Vector'], pn)
        b.feed(same.inputs['Vector_001'], here)
        beyond = step + (1.0 if step > 0 else -1.0)
        nb = switch(m('LESS_THAN', same.outputs['Value'], tiny, (-200, y + 150)),
                    m('MINIMUM', m('MAXIMUM', m('ADD', st, beyond, (-800, y + 250)), 0.0, (-650, y + 250)), last, (-500, y + 250)), nb, (-200, y + 250))
        pn, nn = read(stations, R['Here'], nb, (-350, y)), read(stations, R['Left'], nb, (-350, y - 150))
        gap = b.node('ShaderNodeVectorMath', (-200, y), operation='SUBTRACT')
        b.feed(gap.inputs['Vector'], pn)
        b.feed(gap.inputs['Vector_001'], here)
        turn_z = cross_z(here_left, nn, (-50, y - 150))
        along = m('DIVIDE', cross_z(gap.outputs['Vector'], nn, (-50, y)), turn_z, (150, y))     # + to a's left
        shallow = m('DIVIDE', clear, m('MAXIMUM', m('ABSOLUTE', turn_z, None, (150, y - 150)), 1e-6, (300, y - 150)), (450, y - 150))
        far_ = m('ABSOLUTE', along, None, (300, y))
        room_n = m('MINIMUM', m('MULTIPLY', far_, SHARE, (450, y)), m('SUBTRACT', far_, shallow, (450, y - 300)), (600, y))
        real = m('MULTIPLY', m('GREATER_THAN', m('ABSOLUTE', turn_z, None, (600, y - 150)), 1e-6, (750, y - 150)),
                 m('GREATER_THAN', m('ABSOLUTE', m('SUBTRACT', nb, st, (600, y - 300)), None, (750, y - 300)), 0.5, (900, y - 300)), (900, y - 150))
        if abs(step) > 1:
            # a crossing with a ring further along counts only where it lies within reach of both lines (the rings
            # between them fold); the next ring's counts as soon as this side passes it
            along_n = m('DIVIDE', cross_z(gap.outputs['Vector'], here_left, (-50, y - 300)), turn_z, (150, y - 300))
            real = m('MULTIPLY', real, m('LESS_THAN', m('ABSOLUTE', along_n, None, (300, y - 300)), half, (450, y - 300)), (1050, y - 300))
        for axis, side in (('X', 1.0), ('Y', -1.0)):
            toward_n = m('GREATER_THAN', m('MULTIPLY', along, side, (1050, y)), 0.0, (1200, y))
            local[axis].append(switch(m('MULTIPLY', real, toward_n, (1350, y)), room_n, 1e9, (1500, y)))
    for i, axis in enumerate(('X', 'Y')):
        least = room[axis]
        for j, value in enumerate(local[axis]):
            least = m('MINIMUM', least, value, (1600 + 100 * j, -5400 - 200 * i))
        room[axis] = least
    crowded = m('MULTIPLY', clear, m('MULTIPLY', across, 0.5, (1450, -5100)), (1600, -5100))
    exact = []
    for i, axis in enumerate(('X', 'Y')):
        y = -4500 - 300 * i
        f = m('MINIMUM', m('DIVIDE', room[axis], m('MAXIMUM', half, m('MULTIPLY', tile, 1e-6, (1600, y - 150)), (1750, y - 150)),
                           (1750, y)), 1.0, (1900, y))
        f = switch(m('LESS_THAN', room[axis], crowded, (1900, y - 300)), 0.0, f, (2000, y - 150))
        exact.append(switch(m('GREATER_THAN', f, 0.99999, (1900, y - 150)), 1.0, f, (2050, y)))
    stations, F = capture(stations, (('Fit', b.xyz(exact[0], exact[1], 0.0, (2200, -4650))),), (2350, -4500))

    def fitted(station, lateral, loc):
        """`lateral` scaled by the bend fit of its side at `station`."""
        sides = b.sep(read(stations, F['Fit'], station, loc), (loc[0] + 150, loc[1]))
        pick = b.node('ShaderNodeMix', (loc[0] + 300, loc[1]), data_type='FLOAT')
        b.feed(pick.inputs['Factor'], m('GREATER_THAN', lateral, 0.0, (loc[0] + 150, loc[1] - 150)))
        b.feed(pick.inputs['A'], sides['Y'])
        b.feed(pick.inputs['B'], sides['X'])
        return m('MULTIPLY', lateral, pick.outputs['Result'], (loc[0] + 450, loc[1]))

    def at_station(station, lateral, z, loc):
        return at(b.sep(read(stations, R['Band'], station, (loc[0] - 300, loc[1] + 150)), (loc[0] - 150, loc[1] + 150))['Z'],
                  fitted(station, lateral, (loc[0] - 150, loc[1] + 350)), z, loc)

    # 3 · treads and risers: one strip; per step a row pair at its riser (bottom, top) then a row per fan point at the
    #     tread's height (on the far riser when the tread is not fanned); the last row is the top riser
    rows_per = m('ADD', per, 1.0, (-900, 50))                        # rows per step: riser bottom, riser top, fan points
    rows = m('ADD', m('MULTIPLY', count, rows_per, (-900, 100)), 1.0, (-750, 100))
    strip, col, row = grid(m('ADD', across, 1.0, (-900, 250)), rows, (-600, 200))
    i = m('MINIMUM', m('FLOOR', m('DIVIDE', row, rows_per, (-300, 200)), None, (-150, 200)), count, (0, 200))
    mrow = m('SUBTRACT', row, m('MULTIPLY', i, rows_per, (-300, 50)), (-150, 50))
    station = m('ADD', m('MULTIPLY', i, per, (0, 100)), m('MAXIMUM', m('SUBTRACT', mrow, 1.0, (-150, -50)), 0.0, (0, -50)), (150, 50))
    j = m('ADD', i, m('GREATER_THAN', mrow, 0.5, (0, -150)), (150, -150))
    lateral = m('SUBTRACT', m('MULTIPLY', m('DIVIDE', col, across, (-300, -100)), width, (-150, -100)), half, (0, -100))
    strip = setpos(strip, at_station(station, lateral, z_of(j, (150, 0)), (300, 200)), (1500, 200))
    strip = flip(strip, True, (1650, 200))

    # 4 · cheeks: per side a quad per station run from the ground line to the tread's corner height, and a triangle
    #     per riser (from its bottom corner up to the tread, out to the first station beyond it). A side with no
    #     cheek and a Side Skirt is built the same way, its bottom row Side Skirt below the top edge (a stringer
    #     parallel to the climb) instead of on the level ground line.
    ground = m('MULTIPLY', m('MULTIPLY', drop_tiles, tile, (-900, -700)), -1.0, (-750, -700))
    skirt = m('MULTIPLY', gi['Side Skirt (tiles)'], tile, (-900, -800))
    cheeks = []
    for sign, name in ((1.0, 'Left Cheek'), (-1.0, 'Right Cheek')):
        y0 = -900 if sign > 0 else -1700
        lat = m('MULTIPLY', half, sign, (-600, y0))
        # quads: a column per station, row 0 on the ground line (or the skirt line), row 1 at the corner height: a
        # riser's bottom corner (s_k, z_k), a fan point's tread (z_k+1)
        quads, qc, qr = grid(stations_n, 2, (-400, y0))
        corner = z_of(m('ADD', m('MINIMUM', m('FLOOR', m('DIVIDE', qc, per, (-250, y0 + 100)), None, (-100, y0 + 100)), count, (50, y0 + 100)),
                            m('GREATER_THAN', m('SUBTRACT', qc, m('MULTIPLY', m('FLOOR', m('DIVIDE', qc, per, (-250, y0 + 250)), None, (-100, y0 + 250)), per,
                                                                   (50, y0 + 250)), (200, y0 + 250)), 0.5, (350, y0 + 250)), (500, y0 + 100)), (0, y0))
        foot = b.node('ShaderNodeMix', (100, y0 + 150), data_type='FLOAT')
        b.feed(foot.inputs['Factor'], gi[name])
        b.feed(foot.inputs['A'], m('SUBTRACT', corner, skirt, (0, y0 + 150)))
        b.feed(foot.inputs['B'], ground)
        qz = b.node('ShaderNodeMix', (200, y0), data_type='FLOAT')
        b.feed(qz.inputs['Factor'], qr)
        b.feed(qz.inputs['A'], foot.outputs['Result'])
        b.feed(qz.inputs['B'], corner)
        quads = setpos(quads, at_station(qc, lat, qz.outputs['Result'], (400, y0)), (1500, y0))
        # triangles: 2 columns per step; row 0 runs (s_i, z_i) → (s_i', z_i+1) with s_i' the first station past riser
        # i, row 1 stays at (s_i, z_i+1), so each even face is a triangle after the weld and each odd face is dropped
        tris, tc, tr = grid(m('MULTIPLY', count, 2.0, (-600, y0 - 400)), 2, (-400, y0 - 300))
        ti = m('FLOOR', m('DIVIDE', tc, 2.0, (-200, y0 - 300)), None, (-50, y0 - 300))
        odd = m('MODULO', tc, 2.0, (-200, y0 - 450))
        bottom = m('LESS_THAN', tr, 0.5, (-50, y0 - 450))
        step = b.node('ShaderNodeMix', (100, y0 - 300), data_type='FLOAT')       # which riser corner this point is
        b.feed(step.inputs['Factor'], bottom)
        b.feed(step.inputs['A'], m('ADD', ti, 1.0, (-50, y0 - 600)))
        b.feed(step.inputs['B'], m('ADD', ti, odd, (-50, y0 - 750)))
        along = b.node('ShaderNodeMix', (100, y0 - 500), data_type='FLOAT')      # which station
        b.feed(along.inputs['Factor'], bottom)
        b.feed(along.inputs['A'], m('MULTIPLY', ti, per, (-50, y0 - 850)))
        b.feed(along.inputs['B'], m('ADD', m('MULTIPLY', ti, per, (-50, y0 - 900)), odd, (-50, y0 - 1000)))
        tris = setpos(tris, at_station(along.outputs['Result'], lat, z_of(step.outputs['Result'], (250, y0 - 300)), (450, y0 - 300)),
                      (1500, y0 - 300))
        face_index = b.node('GeometryNodeInputIndex', (1500, y0 - 500)).outputs['Index']
        drop = b.node('GeometryNodeDeleteGeometry', (1650, y0 - 300), domain='FACE', mode='ALL')
        b.feed(drop.inputs['Geometry'], tris)
        b.feed(drop.inputs['Selection'], m('GREATER_THAN', m('MODULO', face_index, 2.0, (1500, y0 - 650)), 0.5, (1500, y0 - 800)))
        side = b.node('GeometryNodeJoinGeometry', (1800, y0))
        b.feed(side.inputs['Geometry'], quads)
        b.feed(side.inputs['Geometry'], drop.outputs['Geometry'])
        side = flip(side.outputs['Geometry'], sign > 0, (1900, y0))
        mark = b.node('GeometryNodeStoreNamedAttribute', (1950, y0 - 150), data_type='BOOLEAN', domain='FACE')
        mark.inputs['Name'].default_value = '_ps1_cheek'
        b.feed(mark.inputs['Geometry'], side)
        b.feed(mark.inputs['Value'], True)
        side = mark.outputs['Geometry']
        keep = b.node('GeometryNodeSwitch', (2000, y0), input_type='GEOMETRY')
        b.feed(keep.inputs['Switch'], m('MAXIMUM', gi[name], skirt_on, (1900, y0 - 150)))
        b.feed(keep.inputs['True'], side)
        cheeks.append(keep.outputs['Output'])

    joined = b.node('GeometryNodeJoinGeometry', (1800, 200))
    for part in (strip, *cheeks):
        b.feed(joined.inputs['Geometry'], part)
    merge = b.node('GeometryNodeMergeByDistance', (1950, 200))
    b.feed(merge.inputs['Geometry'], joined.outputs['Geometry'])
    b.feed(merge.inputs['Distance'], m('MULTIPLY', tile, 1e-5, (1800, 50)))
    return merge.outputs['Geometry']


def _landing_flight(b, gi, tile, flight):
    """The flight on the guide, or, with Landing at Corner on a guide that turns at its second point, an L-shaped
    flight: the run before the landing straight from the guide's start, the landing, the run after
    it straight to the guide's end. The landing reaches out to the outer corner of the two runs' sides and in to the
    corner their inner sides make, so each run meets it square, at a riser; it is one quad per column across, an L of
    two quads round the corner and one at the inner corner, and its outer sides get a cheek (or skirt) like the runs'."""
    m = b.math
    X, Y = -2400, 6000

    def vec(op, a, c=None, loc=(0, 0), scale=None):
        n = b.node('ShaderNodeVectorMath', loc, operation=op)
        b.feed(n.inputs['Vector'], a)
        if c is not None:
            b.feed(n.inputs['Vector_001'], c)
        if scale is not None:
            b.feed(n.inputs['Scale'], scale)
        return n.outputs['Value' if op in ('DOT_PRODUCT', 'LENGTH', 'DISTANCE') else 'Vector']

    def mix_v(factor, a, c, loc):
        n = b.node('ShaderNodeMix', loc, data_type='VECTOR')
        b.feed(n.inputs['Factor'], factor)
        b.feed(n.inputs['A'], a)
        b.feed(n.inputs['B'], c)
        return n.outputs['Result']

    def switch(kind, condition, yes, no, loc):
        n = b.node('GeometryNodeSwitch', loc, input_type=kind)
        b.feed(n.inputs['Switch'], condition)
        if yes is not None:
            b.feed(n.inputs['True'], yes)
        if no is not None:
            b.feed(n.inputs['False'], no)
        return n.outputs['Output']

    def delete(geometry, domain, selection, loc):
        n = b.node('GeometryNodeDeleteGeometry', loc, domain=domain)
        b.feed(n.inputs['Geometry'], geometry)
        b.feed(n.inputs['Selection'], selection)
        return n.outputs['Geometry']

    def join(parts, loc):
        n = b.node('GeometryNodeJoinGeometry', loc)
        for part in parts:
            b.feed(n.inputs['Geometry'], part)
        return n.outputs['Geometry']

    # the guide without a stored run (radius 0, Stairs from Edges' Transition), its points and the run itself
    small = m('LESS_THAN', b.node('GeometryNodeInputRadius', (X, Y)).outputs['Radius'], 1e-6, (X + 150, Y))
    whole = b.node('GeometryNodeFieldOnDomain', (X + 300, Y), data_type='FLOAT', domain='CURVE')
    b.feed(whole.inputs['Value'], small)
    is_run = m('GREATER_THAN', whole.outputs['Value'], 0.999, (X + 450, Y))
    path = delete(gi['Geometry'], 'CURVE', is_run, (X + 600, Y))
    runs = delete(gi['Geometry'], 'CURVE', m('SUBTRACT', 1.0, is_run, (X + 600, Y - 150)), (X + 750, Y - 150))
    size = b.node('GeometryNodeAttributeDomainSize', (X + 750, Y), component='CURVE')
    b.feed(size.inputs['Geometry'], path)
    points = size.outputs['Point Count']
    position = b.node('GeometryNodeInputPosition', (X + 600, Y - 300)).outputs['Position']

    def point(index, loc):
        n = b.node('GeometryNodeSampleIndex', loc, data_type='FLOAT_VECTOR', domain='POINT')
        b.feed(n.inputs['Geometry'], path)
        b.feed(n.inputs['Value'], position)
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']
    p0 = point(0, (X + 900, Y))
    p1 = point(1, (X + 900, Y - 150))
    pl = point(m('SUBTRACT', points, 1.0, (X + 750, Y - 300)), (X + 900, Y - 300))
    flat = (1.0, 1.0, 0.0)
    leg1 = vec('MULTIPLY', vec('SUBTRACT', p1, p0, (X + 1050, Y)), flat, (X + 1200, Y))
    leg2 = vec('MULTIPLY', vec('SUBTRACT', pl, p1, (X + 1050, Y - 150)), flat, (X + 1200, Y - 150))
    len1, len2 = vec('LENGTH', leg1, loc=(X + 1350, Y + 150)), vec('LENGTH', leg2, loc=(X + 1350, Y - 300))
    d1, d2 = vec('NORMALIZE', leg1, loc=(X + 1350, Y)), vec('NORMALIZE', leg2, loc=(X + 1350, Y - 150))
    s1, s2 = b.sep(d1, (X + 1500, Y)), b.sep(d2, (X + 1500, Y - 150))
    cz = m('SUBTRACT', m('MULTIPLY', s1['X'], s2['Y'], (X + 1650, Y)), m('MULTIPLY', s1['Y'], s2['X'], (X + 1650, Y - 150)),
           (X + 1800, Y))
    theta = m('ARCTAN2', cz, vec('DOT_PRODUCT', d1, d2, (X + 1650, Y - 300)), (X + 1950, Y))
    turn = m('ABSOLUTE', theta, None, (X + 2100, Y))
    sign = m('SUBTRACT', m('MULTIPLY', m('GREATER_THAN', theta, 0.0, (X + 2100, Y - 150)), 2.0, (X + 2250, Y - 150)), 1.0,
             (X + 2400, Y - 150))                       # 1: turning left (the inner side is the left), -1: right
    width = m('MULTIPLY', gi['Width (tiles)'], tile, (X + 2100, Y - 300))
    hw = m('MULTIPLY', width, 0.5, (X + 2250, Y - 300))
    half_turn = m('MULTIPLY', turn, 0.5, (X + 2250, Y))
    reach = m('MULTIPLY', hw, m('TANGENT', half_turn, None, (X + 2400, Y)), (X + 2550, Y))     # landing half-length
    n1 = b.xyz(m('MULTIPLY', s1['Y'], -1.0, (X + 1650, Y - 450)), s1['X'], 0.0, (X + 1800, Y - 450))
    n2 = b.xyz(m('MULTIPLY', s2['Y'], -1.0, (X + 1650, Y - 600)), s2['X'], 0.0, (X + 1800, Y - 600))
    corner = vec('MULTIPLY', p1, flat, (X + 1050, Y - 450))
    zc = b.sep(p1, (X + 1050, Y - 600))['Z']
    a_mid = vec('SUBTRACT', corner, vec('SCALE', d1, scale=reach, loc=(X + 2700, Y)), (X + 2850, Y))
    b_mid = vec('ADD', corner, vec('SCALE', d2, scale=reach, loc=(X + 2700, Y - 150)), (X + 2850, Y - 150))
    in1 = vec('SCALE', n1, scale=sign, loc=(X + 2700, Y - 300))
    in2 = vec('SCALE', n2, scale=sign, loc=(X + 2700, Y - 450))
    inner = vec('ADD', a_mid, vec('SCALE', in1, scale=hw, loc=(X + 2850, Y - 300)), (X + 3000, Y - 300))
    a_out = vec('SUBTRACT', a_mid, vec('SCALE', in1, scale=hw, loc=(X + 2850, Y - 450)), (X + 3000, Y - 450))
    b_out = vec('SUBTRACT', b_mid, vec('SCALE', in2, scale=hw, loc=(X + 2850, Y - 600)), (X + 3000, Y - 600))
    bis = vec('NORMALIZE', vec('ADD', n1, n2, (X + 2700, Y - 750)), loc=(X + 2850, Y - 750))
    mitre = m('DIVIDE', m('MULTIPLY', hw, sign, (X + 2700, Y - 900)), m('COSINE', half_turn, None, (X + 2700, Y - 1050)),
              (X + 2850, Y - 900))
    outer = vec('SUBTRACT', corner, vec('SCALE', bis, scale=mitre, loc=(X + 3000, Y - 750)), (X + 3150, Y - 750))
    margin = m('MULTIPLY', tile, 0.25, (X + 2550, Y - 1200))
    room = m('ADD', reach, margin, (X + 2700, Y - 1200))
    use = gi['Landing at Corner']
    for k, test in enumerate((m('GREATER_THAN', points, 2.5, (X + 2850, Y - 1350)),
                              m('GREATER_THAN', turn, 0.26, (X + 2850, Y - 1500)),
                              m('LESS_THAN', turn, 2.62, (X + 2850, Y - 1650)),
                              m('GREATER_THAN', len1, room, (X + 2850, Y - 1800)),
                              m('GREATER_THAN', len2, room, (X + 2850, Y - 1950)))):
        use = m('MULTIPLY', use, test, (X + 3000 + 150 * k, Y - 1350))
    use = m('GREATER_THAN', use, 0.5, (X + 3800, Y - 1350))

    # the two runs: straight lines from the guide's start to the landing and from the landing to the guide's end, the
    # first carrying the stored run (it starts where the guide does); their cheeks stand on one ground line
    up_c = b.xyz(0.0, 0.0, zc, (X + 3150, Y - 600))
    line1 = b.node('GeometryNodeCurvePrimitiveLine', (X + 3300, Y))
    b.feed(line1.inputs['Start'], p0)
    b.feed(line1.inputs['End'], vec('ADD', a_mid, up_c, (X + 3150, Y)))
    line2 = b.node('GeometryNodeCurvePrimitiveLine', (X + 3300, Y - 300))
    b.feed(line2.inputs['Start'], vec('ADD', b_mid, up_c, (X + 3150, Y - 300)))
    b.feed(line2.inputs['End'], pl)
    # a line made here has no radius (it reads 0, a stored run's mark): give both runs the guide's radius, 1
    legs = []
    for k, line in enumerate((line1, line2)):
        radius = b.node('GeometryNodeSetCurveRadius', (X + 3450, Y - 150 - 300 * k))
        b.feed(radius.inputs['Curve'], line.outputs['Curve'])
        b.feed(radius.inputs['Radius'], 1.0)
        legs.append(radius.outputs['Curve'])
    guide_a = switch('GEOMETRY', use, join((legs[0], runs), (X + 3450, Y)), gi['Geometry'], (X + 3600, Y))
    z0, zl = b.sep(p0, (X + 1050, Y - 750))['Z'], b.sep(pl, (X + 1050, Y - 900))['Z']
    low = m('MINIMUM', m('MINIMUM', z0, zc, (X + 1200, Y - 750)), zl, (X + 1350, Y - 750))
    extra1 = m('SUBTRACT', m('MINIMUM', z0, zc, (X + 1200, Y - 900)), low, (X + 1350, Y - 900))
    extra2 = m('SUBTRACT', m('MINIMUM', zc, zl, (X + 1200, Y - 1050)), low, (X + 1350, Y - 1050))
    one = flight(b, guide_a, switch('FLOAT', use, extra1, 0.0, (X + 3600, Y - 900)))
    two = flight(b, legs[1], extra2)

    # the landing: a grid of three rows (the first run's top edge, the mitre from the inner corner out to the outer one,
    # the second run's foot) by Quads Across + 1 columns from the inner corner; column 0's two cells are one quad (the
    # mitre's inner point is moved onto the second run's next vertex and the cell beyond it dropped)
    across = gi['Quads Across']
    ny = m('ADD', across, 1.0, (X + 3300, Y - 2200))
    grid = b.node('GeometryNodeMeshGrid', (X + 3450, Y - 2200))
    b.feed(grid.inputs['Vertices X'], 3)
    b.feed(grid.inputs['Vertices Y'], ny)
    idx = b.node('GeometryNodeInputIndex', (X + 3300, Y - 2400)).outputs['Index']
    col = m('FLOOR', m('DIVIDE', idx, ny, (X + 3450, Y - 2400)), None, (X + 3600, Y - 2400))
    row = m('MODULO', idx, ny, (X + 3450, Y - 2550))

    def rim(column, loc):
        return mix_v(m('GREATER_THAN', column, 1.5, (loc[0], loc[1] - 150)),
                     mix_v(m('GREATER_THAN', column, 0.5, (loc[0], loc[1] - 300)), a_out, outer, (loc[0] + 150, loc[1] - 150)),
                     b_out, (loc[0] + 300, loc[1]))
    at = mix_v(m('DIVIDE', row, across, (X + 3750, Y - 2550)), inner, rim(col, (X + 3600, Y - 2700)), (X + 3900, Y - 2550))
    first = mix_v(m('DIVIDE', 1.0, across, (X + 3750, Y - 2850)), inner, b_out, (X + 3900, Y - 2850))
    is_m0 = m('MULTIPLY', m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', col, 1.0, (X + 3750, Y - 3000)), None, (X + 3900, Y - 3000)),
                            0.5, (X + 4050, Y - 3000)), m('LESS_THAN', row, 0.5, (X + 4050, Y - 3150)), (X + 4200, Y - 3000))
    at = switch('VECTOR', is_m0, first, at, (X + 4050, Y - 2550))
    place = b.node('GeometryNodeSetPosition', (X + 4350, Y - 2200))
    b.feed(place.inputs['Geometry'], grid.outputs['Mesh'])
    b.feed(place.inputs['Position'], vec('ADD', at, up_c, (X + 4200, Y - 2550)))
    fidx = b.node('GeometryNodeInputIndex', (X + 4350, Y - 2400)).outputs['Index']
    top = delete(place.outputs['Geometry'], 'FACE',
                 m('LESS_THAN', m('ABSOLUTE', m('SUBTRACT', fidx, across, (X + 4500, Y - 2400)), None, (X + 4650, Y - 2400)),
                   0.5, (X + 4800, Y - 2400)), (X + 4950, Y - 2200))
    normal = b.sep(b.node('GeometryNodeInputNormal', (X + 4950, Y - 2400)).outputs['Normal'], (X + 5100, Y - 2400))
    turned = b.node('GeometryNodeFlipFaces', (X + 5250, Y - 2200))
    b.feed(turned.inputs['Mesh'], top)
    b.feed(turned.inputs['Selection'], m('LESS_THAN', normal['Z'], 0.0, (X + 5250, Y - 2400)))
    top = turned.outputs['Mesh']

    # its outer sides: a cheek on the outer side's ground line (the runs' one), or its skirt, or nothing
    outer_cheek = m('GREATER_THAN', switch('FLOAT', m('GREATER_THAN', sign, 0.0, (X + 3300, Y - 3400)), gi['Right Cheek'],
                                           gi['Left Cheek'], (X + 3450, Y - 3400)), 0.5, (X + 3600, Y - 3400))
    skirt = m('MULTIPLY', gi['Side Skirt (tiles)'], tile, (X + 3300, Y - 3550))
    skirt_on = m('GREATER_THAN', gi['Side Skirt (tiles)'], 0.001, (X + 3450, Y - 3550))
    ground = m('SUBTRACT', low, m('MULTIPLY', gi['Cheek Drop (tiles)'], tile, (X + 3300, Y - 3700)), (X + 3450, Y - 3700))
    foot = switch('FLOAT', outer_cheek, ground, m('SUBTRACT', zc, skirt, (X + 3450, Y - 3850)), (X + 3600, Y - 3700))
    wall = b.node('GeometryNodeMeshGrid', (X + 3600, Y - 4000))
    b.feed(wall.inputs['Vertices X'], 3)
    b.feed(wall.inputs['Vertices Y'], 2)
    widx = b.node('GeometryNodeInputIndex', (X + 3450, Y - 4150)).outputs['Index']
    wcol = m('FLOOR', m('DIVIDE', widx, 2.0, (X + 3600, Y - 4150)), None, (X + 3750, Y - 4150))
    wz = switch('FLOAT', m('GREATER_THAN', m('MODULO', widx, 2.0, (X + 3600, Y - 4300)), 0.5, (X + 3750, Y - 4300)), zc, foot,
                (X + 3900, Y - 4300))
    wall_at = vec('ADD', rim(wcol, (X + 3750, Y - 4450)), b.xyz(0.0, 0.0, wz, (X + 4050, Y - 4300)), (X + 4200, Y - 4150))
    wplace = b.node('GeometryNodeSetPosition', (X + 4350, Y - 4000))
    b.feed(wplace.inputs['Geometry'], wall.outputs['Mesh'])
    b.feed(wplace.inputs['Position'], wall_at)
    middle = vec('SCALE', vec('ADD', inner, outer, (X + 4350, Y - 4300)), scale=0.5, loc=(X + 4500, Y - 4300))
    away = vec('DOT_PRODUCT', vec('MULTIPLY', b.node('GeometryNodeInputNormal', (X + 4500, Y - 4450)).outputs['Normal'], flat,
                                  (X + 4650, Y - 4450)),
               vec('SUBTRACT', vec('MULTIPLY', b.node('GeometryNodeInputPosition', (X + 4500, Y - 4600)).outputs['Position'], flat,
                                   (X + 4650, Y - 4600)), middle, (X + 4800, Y - 4600)), (X + 4950, Y - 4450))
    wturn = b.node('GeometryNodeFlipFaces', (X + 4950, Y - 4000))
    b.feed(wturn.inputs['Mesh'], wplace.outputs['Geometry'])
    b.feed(wturn.inputs['Selection'], m('LESS_THAN', away, 0.0, (X + 5100, Y - 4450)))
    mark = b.node('GeometryNodeStoreNamedAttribute', (X + 5100, Y - 4000), data_type='BOOLEAN', domain='FACE')
    mark.inputs['Name'].default_value = '_ps1_cheek'
    b.feed(mark.inputs['Geometry'], wturn.outputs['Mesh'])
    b.feed(mark.inputs['Value'], True)
    sides = switch('GEOMETRY', m('MAXIMUM', outer_cheek, skirt_on, (X + 5100, Y - 4150)), mark.outputs['Geometry'], None,
                   (X + 5250, Y - 4000))
    merged = b.node('GeometryNodeMergeByDistance', (X + 5550, Y))
    b.feed(merged.inputs['Geometry'], join((one, two, top, sides), (X + 5400, Y)))
    b.feed(merged.inputs['Distance'], m('MULTIPLY', tile, 1e-5, (X + 5400, Y - 150)))
    flight_out = switch('GEOMETRY', use, merged.outputs['Geometry'], one, (X + 5700, Y))
    # (11) A guide with no length seen from above (emptied, cut to one point or turned straight up) builds nothing: the
    # flight has no steps there, and its cheeks' ends stood on one spot, triangles without area. Bake and Join refuses
    # such a flight (the same 0.001 tile, live_from_edges); the stored run is not part of the guide.
    plan = b.node('GeometryNodeTransform', (X + 5550, Y + 300))
    b.feed(plan.inputs['Geometry'], path)
    b.feed(plan.inputs['Scale'], (1.0, 1.0, 0.0))
    plan_length = b.node('GeometryNodeCurveLength', (X + 5700, Y + 300))
    b.feed(plan_length.inputs['Curve'], plan.outputs['Geometry'])
    some = m('GREATER_THAN', plan_length.outputs['Length'], m('MULTIPLY', tile, 1e-3, (X + 5700, Y + 150)),
             (X + 5850, Y + 300))
    return switch('GEOMETRY', some, flight_out, None, (X + 5850, Y))


RUN_GROUP = 'PS1 Live · Stair Flight Run'
RUN_MARKER = 'ps1_live_stairs_run'
RUN_VERSION = 1
RUN_INPUTS = ('Step Count', 'Rise (tiles)', 'Fit Rise to Guide', 'Equal Risers', 'Width (tiles)', 'Quads Across',
              'Left Cheek', 'Right Cheek', 'Cheek Drop (tiles)', 'Side Skirt (tiles)', 'Tile Size')
RUN_EXTRA = ('Ground Below (scene units)', 'NodeSocketFloat', 0.0, 0.0, 1e6,
             "How much further below the guide's lower end the cheeks' ground line sits than Cheek Drop puts it")


def make_run():
    """One run of a flight on its guide (treads, risers, cheeks), used once or twice inside the Stair Flight group."""
    for group in bpy.data.node_groups:
        if group.get(RUN_MARKER) == RUN_VERSION and node_cache.reusable_output(group):
            return group
    return node_cache.built(RUN_GROUP, _build_run, 'stair_run_%d' % RUN_VERSION)


def _build_run(ng):
    ng[RUN_MARKER] = RUN_VERSION
    ng.is_modifier = False
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    rows = tuple(row for row in SOCKETS if row[0] in RUN_INPUTS) + (RUN_EXTRA,)
    core()._iface_table(ng, rows, (('Run', 'One run of the flight', False, tuple(row[0] for row in rows)),))
    b = _NB(ng)
    gi = b.node('NodeGroupInput', (-2400, 0)).outputs
    go = b.node('NodeGroupOutput', (2400, 0))
    b.feed(go.inputs['Geometry'], _flight_nodes(b, gi, gi['Tile Size'], gi['Geometry'], gi[RUN_EXTRA[0]]))


def _run(b, gi, run, guide, extra):
    """A Stair Flight Run node on `guide`, its ground `extra` lower, its settings the flight's."""
    n = b.node('GeometryNodeGroup', (-1800, 3000))
    n.node_tree = run
    b.feed(n.inputs['Geometry'], guide)
    b.feed(n.inputs[RUN_EXTRA[0]], extra)
    for name in RUN_INPUTS:
        b.feed(n.inputs[name], gi[name])
    return n.outputs['Geometry']


def make_group():
    """The current Stair Flight group, reused when the file already has it. It holds the Run group (node_cache,
    `inner`), so a file keeps one."""
    for group in bpy.data.node_groups:
        if group.get(MARKER) == VERSION and node_cache.reusable_output(group, RUN_MARKER):
            return group
    run = make_run()
    return node_cache.built(GROUP, lambda group: _build(group, run), 'stairs_%d' % VERSION,
                            accept=lambda group: group.get(MARKER) == VERSION, inner=run)


def _build(ng, run):
    ng[MARKER] = VERSION
    ng.is_modifier = True
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    core()._iface_table(ng, SOCKETS, PANELS)

    b = _NB(ng)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode
    # socket in the middle of Transform Geometry and Merge by Distance). Three cases need a word: a Mix node keeps one
    # 'A', 'B', 'Factor' and 'Result' available for its data type, so those names are unambiguous; Vector Math names
    # its two vectors alike, so the second is 'Vector_001' (its identifier); and Set Shade Smooth's geometry socket is
    # called 'Mesh' in 5.2, so it is addressed by its identifier, 'Geometry'.
    gi = b.node('NodeGroupInput', (-2400, 0)).outputs
    go = b.node('NodeGroupOutput', (2400, 0))
    m = b.math
    tile = gi['Tile Size']


    geometry = _landing_flight(b, gi, tile, lambda builder, guide, extra: _run(builder, gi, run, guide, extra))

    # 5 · roles, world-projected tile UVs, Tint and the material
    normal = b.sep(b.node('GeometryNodeInputNormal', (1800, -200)).outputs['Normal'], (1950, -200))
    up = m('GREATER_THAN', normal['Z'], 0.7, (2100, -200))
    cheek = b.node('GeometryNodeInputNamedAttribute', (1950, -350), data_type='BOOLEAN')
    cheek.inputs['Name'].default_value = '_ps1_cheek'
    side_role = b.node('GeometryNodeSwitch', (2000, -350), input_type='INT')
    b.feed(side_role.inputs['Switch'], cheek.outputs['Attribute'])
    b.feed(side_role.inputs['False'], gi['Riser Role'])
    b.feed(side_role.inputs['True'], gi['Cheek Role'])
    role_value = b.node('GeometryNodeSwitch', (2100, -350), input_type='INT')
    b.feed(role_value.inputs['Switch'], up)
    b.feed(role_value.inputs['False'], side_role.outputs['Output'])
    b.feed(role_value.inputs['True'], gi['Tread Role'])
    role = b.node('GeometryNodeStoreNamedAttribute', (2200, 200), data_type='INT', domain='FACE')
    role.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(role.inputs['Geometry'], geometry)
    b.feed(role.inputs['Value'], role_value.outputs['Output'])
    pos = b.sep(b.node('GeometryNodeInputPosition', (1800, -500)).outputs['Position'], (1950, -500))
    yz = m('GREATER_THAN', m('ABSOLUTE', normal['X'], None, (2000, -650)), m('ABSOLUTE', normal['Y'], None, (2000, -750)), (2100, -700))
    u_side = b.node('ShaderNodeMix', (2100, -550), data_type='FLOAT')
    b.feed(u_side.inputs['Factor'], yz)
    b.feed(u_side.inputs['A'], pos['X'])
    b.feed(u_side.inputs['B'], pos['Y'])
    u = b.node('ShaderNodeMix', (2200, -550), data_type='FLOAT')
    b.feed(u.inputs['Factor'], up)
    b.feed(u.inputs['A'], u_side.outputs['Result'])
    b.feed(u.inputs['B'], pos['X'])
    v = b.node('ShaderNodeMix', (2200, -700), data_type='FLOAT')
    b.feed(v.inputs['Factor'], up)
    b.feed(v.inputs['A'], pos['Z'])
    b.feed(v.inputs['B'], pos['Y'])
    uv = b.node('GeometryNodeStoreNamedAttribute', (2300, 200), data_type='FLOAT2', domain='CORNER')
    uv.inputs['Name'].default_value = 'UVMap'
    b.feed(uv.inputs['Geometry'], role.outputs['Geometry'])
    b.feed(uv.inputs['Value'], b.xyz(m('DIVIDE', u.outputs['Result'], tile, (2250, -850)),
                                     m('DIVIDE', v.outputs['Result'], tile, (2250, -950)), 0.0, (2300, -900)))
    shade = b.node('ShaderNodeMix', (2100, -1100), data_type='FLOAT')
    b.feed(shade.inputs['Factor'], up)
    b.feed(shade.inputs['A'], gi['Shade Sides'])
    b.feed(shade.inputs['B'], 1.0)
    grey = b.node('FunctionNodeCombineColor', (2200, -1100))
    for channel in ('Red', 'Green', 'Blue'):
        b.feed(grey.inputs[channel], shade.outputs['Result'])
    grey.inputs['Alpha'].default_value = 1.0
    tint = b.node('ShaderNodeMix', (2300, -1100), data_type='RGBA', blend_type='MULTIPLY')
    tint.inputs['Factor'].default_value = 1.0
    b.feed(tint.inputs['A'], gi['Tint'])
    b.feed(tint.inputs['B'], grey.outputs['Color'])
    store = b.node('GeometryNodeStoreNamedAttribute', (2350, 0), data_type='FLOAT_COLOR', domain='CORNER')
    store.inputs['Name'].default_value = 'Tint'
    b.feed(store.inputs['Geometry'], uv.outputs['Geometry'])
    b.feed(store.inputs['Value'], tint.outputs['Result'])
    mat = b.node('GeometryNodeSetMaterial', (2400, -150))
    b.feed(mat.inputs['Geometry'], store.outputs['Geometry'])
    b.feed(mat.inputs['Material'], gi['Material'])
    flat = b.node('GeometryNodeSetShadeSmooth', (2400, -300))
    b.feed(flat.inputs['Geometry'], mat.outputs['Geometry'])
    b.feed(flat.inputs['Shade Smooth'], False)
    tidy = b.node('GeometryNodeRemoveAttribute', (2500, -300))
    b.feed(tidy.inputs['Geometry'], flat.outputs['Geometry'])
    tidy.inputs['Name'].default_value = '_ps1_cheek'
    b.feed(go.inputs['Geometry'], tidy.outputs['Geometry'])


def guide_turn_note(curve, count):
    """A sentence for the report when the guide turns more than a flight of `count` steps can honestly follow: a
    tread turning more than FAN_TURN between its risers is fanned, past 150° it is a reversal no width mends.
    None when the guide is fine. Measured on the guide in plan at the stations the risers will stand on."""
    import math
    api = core()
    splines = api.sample_curve_splines(curve, resolution=24)
    if not splines or count < 1:
        return None
    pts = [Vector((p[0], p[1], 0.0)) for p in splines[0][0]]
    seg = [(pts[i + 1] - pts[i]).length for i in range(len(pts) - 1)]
    total = sum(seg)
    if total <= 1e-9:
        return None
    cum = [0.0]
    for d in seg:
        cum.append(cum[-1] + d)

    def tangent(f):
        s = f * total
        for i, d in enumerate(seg):
            if cum[i] <= s <= cum[i + 1] and d > 1e-9:
                return (pts[i + 1] - pts[i]) / d
        return (pts[-1] - pts[-2]).normalized()
    tans = [tangent(k / count) for k in range(count + 1)]
    worst = max((abs(math.degrees(math.atan2(a.cross(b).z, a.dot(b)))), k) for k, (a, b) in enumerate(zip(tans, tans[1:])))
    turn, k = worst
    if turn > 150.0:
        return (f'The guide turns back on itself ({turn:.0f}°) within step {k + 1}; no flight can follow that cleanly. '
                f'Give the turn a landing, or move the guide point so the bend spreads over several steps')
    if turn > math.degrees(FAN_TURN):
        return (f'The guide turns {turn:.0f}° within step {k + 1}, so that tread is fanned into wedges (a spiral stair\'s). '
                f'For plain treads, spread the bend over more steps or give it a landing')
    return None


def apply_to_curve(context, curve, width=0.0, quads_across=0, tile=None, **values):
    """Put the Stair Flight on an existing guide curve (Make from Curve → Stairs, Stairs from Edges)."""
    from . import live_curves
    settings = {}
    if width:
        settings['Width (tiles)'] = width
        settings['Quads Across'] = quads_across or max(1, min(12, round(width)))
    elif quads_across:
        settings['Quads Across'] = quads_across
    settings.update(values)
    mod = live_curves.attach_live_group(context, curve, make_group(), GROUP, ASSET_ID, KIND, tile, settings)
    return live_curves.finish_live_curve(context, curve, mod)


def _anchor(context):
    """Where a cursor-added flight starts: the selected faces in Edit Mode (at their lowest point), else the cursor."""
    from .live_revolve import _selection_anchor
    if context.mode == 'EDIT_MESH':
        return _selection_anchor(context)
    return context.scene.cursor.location.copy(), None


def _apply_preset(self, context):
    if self.preset in PRESETS:
        for key, value in PRESETS[self.preset][2].items():
            setattr(self, key, value)


def _snap_rise(self, context):
    """Rise Ladder picks a measured rise; the tread follows the pairing the levels use."""
    if self.rise_step == 'FREE':
        return
    rise = float(self.rise_step)
    self.rise = rise
    self.tread = 1.25 if rise <= 0.25 else 1.0 if rise <= 0.33 else 0.5
    self.preset = 'CUSTOM'


class PS1_OT_live_stairs_add(bpy.types.Operator):
    """Add a live stair flight: real treads and vertical risers with cheek walls, as the original levels build
them (rise 0.375 tiles, 1–2 tiles wide, 3–6 steps). Pick a measured flight from Preset, or a rise from the
ladder the levels use. Tab edits the guide; G on its far end sets the climb and the flight refits its steps.
In Edit Mode it starts on the selected faces"""
    bl_idname = 'ps1.live_stairs_add'
    bl_label = 'Add Live Stair Flight'
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name='Preset', items=[('CUSTOM', 'Custom', 'The values below as they are')] +
                         [(key, label, desc) for key, (label, desc, _v) in PRESETS.items()],
                         default='CUSTOM', update=_apply_preset,
                         description='A flight measured in the original levels; it fills in the values below')
    rise_step: EnumProperty(name='Rise Ladder', items=[('FREE', 'As set', 'Keep the Rise below')] +
                            [(f'{r:g}', label, f'Rise {r:g} tiles') for r, label in RISES],
                            default='FREE', update=_snap_rise,
                            description='The four rises the original flights use; the tread follows (0.5 for 0.375 '
                                        'and 0.5, 1.0 for 0.33, 1.25 for 0.25)')
    steps: IntProperty(name='Steps', default=4, min=1, max=24,
                       description='How many steps. Spyro flights are 3 to 6; longer climbs use landings')
    rise: FloatProperty(name='Rise (tiles)', default=RISE, min=0.1, max=1.5,
                        description='Height of each riser. The original levels use 0.375 most, also 0.25, 0.33 and '
                                    '0.5; nothing above 0.75')
    tread: FloatProperty(name='Tread (tiles)', default=TREAD, min=0.25, max=4.0,
                         description='Depth of each step: 0.5 for a 0.375 rise, 1.0 for a 0.33 rise')
    width: FloatProperty(name='Width (tiles)', default=1.0, min=0.25, max=24.0,
                         description='Clear walking width. Spyro flights are 1–2 tiles')
    columns: IntProperty(name='Columns Across', default=0, min=0, max=12,
                         description='Quads across the width; 0 makes one per tile, as the originals do')
    cheeks: BoolProperty(name='Cheek Walls', default=True,
                         description='A cheek wall down each side of the flight to the ground line')
    cheek_drop: FloatProperty(name='Cheek Drop (tiles)', default=0.5, min=0.0, max=10.0,
                              description='How far the ground line sits below the bottom tread. 0 lets the first '
                                          'cheek start at the bottom edge')
    side_skirt: FloatProperty(name='Side Skirt (tiles)', default=0.0, min=0.0, max=10.0,
                              description='With no cheek walls: a skirt this deep under each side, parallel to the '
                                          'climb. 0 leaves the sides open, as the cut-in flights have them')

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'preset')
        lay.prop(self, 'rise_step')
        col = lay.column(align=True)
        for name in ('steps', 'rise', 'tread', 'width', 'columns', 'cheeks', 'cheek_drop', 'side_skirt'):
            col.prop(self, name)

    @classmethod
    def poll(cls, context):
        if context.mode in {'OBJECT', 'EDIT_MESH'}:
            return True
        cls.poll_message_set('Works in Object Mode (adds at the 3D cursor) or mesh Edit Mode (starts on the selected '
                             'faces)')
        return False

    def execute(self, context):
        api = core()
        location, tile = _anchor(context)
        if location is None:
            self.report({'WARNING'}, 'No faces are selected. Select the faces to start on (Face Select, 3), or Tab to '
                                    'Object Mode to add it at the 3D cursor')
            return {'CANCELLED'}
        if context.mode == 'EDIT_MESH':
            bpy.ops.object.mode_set(mode='OBJECT')
        t = tile or api.tile_size(context)
        length = self.steps * self.tread * t
        climb = self.steps * self.rise * t
        cu = bpy.data.curves.new('Stair Flight Guide', 'CURVE')
        cu.dimensions = '3D'
        sp = cu.splines.new('BEZIER')
        sp.bezier_points.add(1)
        for pt, co in zip(sp.bezier_points, (Vector((0.0, 0.0, 0.0)), Vector((length, 0.0, climb)))):
            pt.handle_left_type = pt.handle_right_type = 'ALIGNED'
            pt.co = co
            pt.handle_left = co - Vector((length / 3, 0.0, 0.0))
            pt.handle_right = co + Vector((length / 3, 0.0, 0.0))
        ob = bpy.data.objects.new('Stair Flight', cu)
        api._link(context, ob)
        ob.location = location
        apply_to_curve(context, ob, width=self.width, quads_across=self.columns, tile=t, **{
            'Step Count': self.steps, 'Rise (tiles)': self.rise, 'Left Cheek': self.cheeks,
            'Right Cheek': self.cheeks, 'Cheek Drop (tiles)': self.cheek_drop, 'Side Skirt (tiles)': self.side_skirt})
        if self.preset in PRESETS:
            ob.name = f'Stair Flight ({PRESETS[self.preset][0].split(" (")[0]})'
        self.report({'INFO'}, f'Stair Flight: {self.steps} steps of {self.rise:g} tiles on {self.tread:g}-tile '
                              f'treads. Tab edits the guide; G on its far end changes the climb and the steps refit')
        return {'FINISHED'}


def register():
    bpy.utils.register_class(PS1_OT_live_stairs_add)


def unregister():
    bpy.utils.unregister_class(PS1_OT_live_stairs_add)
