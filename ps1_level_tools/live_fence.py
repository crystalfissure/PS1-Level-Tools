# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Fence: a small low-poly fence along a guide curve: square posts and plain rails.

Spyro's levels have almost no fences (their edges are walls and parapets; the posts that do appear, in Dry Canyon,
are 0.25 tiles square, four sides and a top, no bottom, each its own piece). This is the simple wooden fence of other
low-poly games: a few posts, two or three rails, perhaps a little crooked.

- a post at both ends of the guide and at every corner, and more between them, the run between two corners divided
  evenly at about Post Spacing (so a fence round a square has a post at each corner);
- each post a square box open at the foot: four sides and a flat top quad (Top Slant tilts it, Post Taper narrows the
  post towards the top), or four triangles to a point (stakes, pickets);
- rails between the posts are four-sided boxes open at both ends, their end rings on the post faces they run between;
  Nailed On puts them on the posts' land side instead, one continuous rail along each run (mitred at the corners),
  held just clear of the post faces, past the end posts by Overhang and capped there. Beside a messy grate's leaning
  bars, or on posts too thin for a rail end to sit inside their faces, every rail is held just clear.
  Either way nothing is buried, no face lies on another and no vertex sits on an edge it is not part of; posts and
  rails are separate pieces;
- Wobble bends each rail in three, the bends nudged up, down and sideways by up to Wobble (Seed picks another set);
  where a rail meets or is nailed to a post it stays put;
- everything stands at the guide's own height: posts on a slope step down it, rails slope between them, verticals
  stay vertical; each post faces the run that leaves it, so a fence round a rectangle has its corner posts square to
  both sides, and a rail between posts ends on whichever face of its post looks along it;
- Offset moves the posts sideways off the guide (positive is left of the drawing direction): from a ledge edge run it
  is half a post, so the posts stand on the land with their outer faces flush with the ledge. The open ends of a run
  are pulled in by half a post, so the posts span the guide exactly.
- Gate Gap (version 3, 0 by default) opens the fence at Gate At along its first spline: a post either side with its
  face on the opening's edge, no rail across (on a loop, the gate opens it). A corner post beside the gate stands in
  for the gate post there; other posts that would crowd it go. Rails Other Side puts nailed rails on the right.
- Grate Bars replaces the wider post layout with close uprights. Bar Spacing and Bar Width set their layout;
  Bar Messiness leans their tops a little with the same Seed used for rail Wobble. Pointed Tops and Nailed On make
  the pointed grate in the reference. With wobbly rails, grate overhang is limited to a bar width so a bend does not
  land on the end bar's edge.
- settings and guides that ask too much hold the fence back rather than fold it (version 14): Top Slant keeps a top's
  lowest corner above the foot with room for the rails, Post Taper keeps the top 0.03 tile across, only as many rails
  as fit 0.03 tile thick, nailed rails no deeper than their run's corners leave room for (none on a run where nothing
  fits; the modifier says what it held), Wobble no more than a rail can bend without folding or meeting the next rail.
  Posts that would stand in each other go, wherever they are along the guide (an outline that touches itself, a run
  along the top of a step beside one along its foot, a sharp corner, three or four runs meeting at a point); at a
  hairpin the corner post and the posts beside it go and the fence crosses between the runs, and a rail between posts
  that would run backwards there (inside out, or into its post) is left out; posts are spaced in plan on a slope, and
  a span too steep for its rails has none (a step in the run). Since version 15 a hairpin clears its two arms as far as
  the runs crowd each other, however many close uprights that is, and a sharp corner whose runs crowd the next post is
  a hairpin too.
- Fence on Faces leaves out strips of faces no wider than a post (the tops of a baked fence's rails or posts, a wall
  top): a fence there stood in the air.

Sizes are tile defaults. The node group is built by script on demand, like the Battlement, so a saved file keeps
working without the add-on; the live refresh carries files forward when VERSION changes."""
import math

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector

from . import contract
from . import node_cache
from .live_revolve import _NB
from .package import core

VERSION = 16         # 16: rails squeezed under a steep Top Slant (less than 0.03 tile between them past the margins) lose their wobble, whose bends left T-junctions on the posts (Rustic and Grate from a slant of 1.4 tiles), and a slanted grate's bars lean by the share of the height under their tops' lowest corners; 15: a hairpin between posts clears every post within its reach (not only three each way), and a corner whose runs crowd the next post is one; 14: fences clean of their own faults: a slant or taper that folds a post is held, only as many rails as fit 0.03 thick, nailed rails as deep as their own run's corners allow (or none; an info note says so), posts that would stand in each other go wherever they are (three runs at a point too), wobble held to bends that cannot fold or meet the next rail, a rail between posts that would run backwards left out; 13: posts in an inside corner's nailed rails go, rails by a narrow face no thinner than 0.03, nailed rails wobble away from the posts, rails clear leaning bars; 12: rails between posts meet the post faces again; 11: all rails clear post faces; 9: nailed rails clear post faces; 8: optional grate bars; 7: Top Role and Side Role; 6: panel toggles; 5: post clearance; 4: corner rail faces; 3: gate and rail side; 2: input panels; 1: first version
GROUP = 'PS1 Live · Fence'
MARKER = 'ps1_live_fence'
ASSET_ID = 'fence'
KIND = 'FENCE'
MAX_RAILS = 4
RAIL_CLEARANCE = 0.021  # tiles a nailed rail (or one by a messy grate's leaning bars) stays off; clears the audit's 0.02
FACE_MARGIN = 0.03      # tiles a flush rail end keeps inside its post face's edges: past the audit's 0.02-tile T-junctions
LEAST = 0.03            # tiles: the least a part is across, a rail is thick or deep, or a rail's edge is long per bend
POST_CLEAR = 0.025      # tiles two posts keep apart in plan or in height (spacing and corners keep 0.03 or more)
BEND = 0.75             # the most a wobbly rail's bend leans sideways off its run (across over along)

SOCKETS = (
    # name, type, default, lo, hi, description
    ('Height (tiles)', 'NodeSocketFloat', 1.0, 0.1, 10.0, 'Ground to the top of a post (a point adds Point Height '
                                                          'above this)'),
    ('Post Spacing (tiles)', 'NodeSocketFloat', 2.0, 0.25, 20.0, 'About this far apart. Every corner of the guide gets '
                                                                  'a post and the run between two corners is divided '
                                                                  'evenly, never so finely that posts touch (a gap of '
                                                                  'a quarter post stays between them)'),
    ('Post Width (tiles)', 'NodeSocketFloat', 0.25, 0.05, 2.0, 'Square posts, measured at the foot'),
    ('Post Taper', 'NodeSocketFloat', 0.0, 0.0, 0.8, 'How much narrower a post is at its top: 0.2 is a fifth'),
    ('Top Slant (tiles)', 'NodeSocketFloat', 0.0, -2.0, 2.0, 'Cut the post tops at an angle: the far side of each top '
                                                            'is this much higher than the near side'),
    ('Pointed Tops', 'NodeSocketBool', False, None, None, 'Four triangles to a point instead of a flat top: stakes '
                                                          'and pickets'),
    ('Point Height (tiles)', 'NodeSocketFloat', 0.25, 0.01, 4.0, 'How far the point stands above Height'),
    ('Rails', 'NodeSocketInt', 2, 0, MAX_RAILS, 'Rails along the fence, spaced evenly up the posts with the top one '
                                                 'just under the top. 0: posts only'),
    ('Rail Thickness (tiles)', 'NodeSocketFloat', 0.125, 0.01, 2.0, 'Top to bottom of each rail (kept small enough '
                                                                      'that rails never touch)'),
    ('Rail Depth (tiles)', 'NodeSocketFloat', 0.125, 0.01, 2.0, 'Front to back of each rail. Between posts it is kept '
                                                                 'to three quarters of the post width'),
    ('Nailed On', 'NodeSocketBool', False, None, None, "Rails held beside the posts' land side (left of the drawing "
                                                       "direction), running past the end posts, instead of between "
                                                       "the posts"),
    ('Overhang (tiles)', 'NodeSocketFloat', 0.25, 0.05, 4.0, 'Nailed On: how far the rails run past the outer face '
                                                             'of the end posts'),
    ('Wobble (tiles)', 'NodeSocketFloat', 0.0, 0.0, 1.0, 'Bend each rail in three, the bends nudged by up to this '
                                                         'much: a hand-made fence. 0: straight rails'),
    ('Seed', 'NodeSocketInt', 0, 0, 100000, 'Another set of wobbles'),
    ('Offset (tiles)', 'NodeSocketFloat', 0.0, -20.0, 20.0, 'Move the posts sideways off the guide: positive is left of '
                                                            'the drawing direction. From a ledge it is half a post, so '
                                                            'the outer faces are flush with the ledge'),
    ('Gate Gap (tiles)', 'NodeSocketFloat', 0.0, 0.0, 40.0, 'An opening in the fence this wide between the faces of '
                                                             'the two posts either side of it, no rails across. 0: no '
                                                             'gate. On a closed fence the gate opens the loop'),
    ('Gate At', 'NodeSocketFloat', 0.5, 0.0, 1.0, 'Where the gate is along the guide (its first spline): 0 the start, '
                                                  '1 the end'),
    ('Rails Other Side', 'NodeSocketBool', False, None, None, 'Nailed On: the rails go on the other side of the posts '
                                                              '(right of the drawing direction: off a ledge, the outer '
                                                              'side)'),
    ('Top Role', 'NodeSocketInt', contract.ROLES.index('paving'), 0, len(contract.ROLES) - 1,
     'Surface role of the faces facing up: post tops and rail tops'),
    ('Side Role', 'NodeSocketInt', contract.ROLES.index('rock'), 0, len(contract.ROLES) - 1,
     'Surface role of the posts\' and rails\' sides'),
    ('Tint', 'NodeSocketColor', (0.5, 0.5, 0.5, 1.0), None, None, 'Base vertex colour (0.5 grey is neutral in PS1 encoding)'),
    ('Shade Sides', 'NodeSocketFloat', 0.85, 0.0, 1.0, 'Tint multiplier for the faces that are not tops'),
    ('Tile Size', 'NodeSocketFloat', 2.048, 0.001, 2048.0, 'Scene units per tile'),
    ('Material', 'NodeSocketMaterial', None, None, None, ''),
    # Keep new inputs after the old interface so saved modifiers retain their identifiers.
    ('Grate Bars', 'NodeSocketBool', False, None, None, 'Use closely spaced uprights in place of fence posts'),
    ('Bar Spacing (tiles)', 'NodeSocketFloat', 0.5, 0.15, 4.0, 'About this far between grate uprights; corners still get an upright'),
    ('Bar Width (tiles)', 'NodeSocketFloat', 0.125, 0.03, 1.0, 'Square width of each grate upright'),
    ('Bar Messiness (tiles)', 'NodeSocketFloat', 0.0, 0.0, 0.5, 'Seeded sideways lean at the top of each grate upright'),
)

# The modifier shows the inputs in these panels (title, hint, starts closed, inputs in the order shown).
PANELS = (
    ('Fence', 'How tall the fence is, how far apart the posts are, and where it stands on the guide', False,
     ('Height (tiles)', 'Post Spacing (tiles)', 'Offset (tiles)')),
    ('Posts', 'The shape of each post: width, taper and a flat or slanted top', False,
     ('Post Width (tiles)', 'Post Taper', 'Top Slant (tiles)')),
    ('Pointed Tops', 'A point on top of each post, like stakes or pickets', True,
     ('Pointed Tops', 'Point Height (tiles)')),
    ('Rail Layout', 'The rails between the posts: how many and how thick', False,
     ('Rails', 'Rail Thickness (tiles)', 'Rail Depth (tiles)')),
    ('Nailed On', 'Rails nailed on the land side of the posts, running past the end posts, instead of between them',
     True, ('Nailed On', 'Overhang (tiles)')),
    ('Hand-Made', 'Crooked rails, for a fence that was knocked together by hand', True,
     ('Wobble (tiles)', 'Seed')),
    ('Roles', 'The surface role each kind of face gets: ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES)),
     True, ('Top Role', 'Side Role')),
    ('Surface', 'Vertex colour, shading, tile size and material', True,
     ('Tint', 'Shade Sides', 'Tile Size', 'Material')),
    # added in version 3, last so that every older input keeps its identifier and the new ones take fresh ones (the
    # refresh carries values by name; a new input on an old input's identifier would inherit that input's value)
    ('Gate and Rail Side', 'An opening in the fence, and which side of the posts nailed rails go', True,
     ('Gate Gap (tiles)', 'Gate At', 'Rails Other Side')),
    ('Grate Bars', 'Closely spaced uprights with optional seeded lean; uses the same rails, points and surface', True,
     ('Grate Bars', 'Bar Spacing (tiles)', 'Bar Width (tiles)', 'Bar Messiness (tiles)')),
)
# Booleans shown as the check box in their panel's header (Blender 5.2): each switches its panel's part on and off
TOGGLES = ('Pointed Tops', 'Nailed On', 'Grate Bars')

# Tile values for the operators (tile defaults, not measurements: the levels have no fences to measure).
_PLAIN = dict(taper=0.0, slant=0.0, pointed=False, point=0.25, nailed=False, overhang=0.25,
              wobble=0.0, grate=False, bar_spacing=0.5, bar_width=0.125, messiness=0.0)
STYLES = {
    'POST_RAIL': dict(_PLAIN, height=1.0, spacing=2.0, post=0.25, rails=2, rail=0.125, depth=0.125),
    'RUSTIC': dict(_PLAIN, height=1.0, spacing=2.0, post=0.25, taper=0.2, slant=0.125, rails=3, rail=0.125,
                   depth=0.0625, nailed=True, overhang=0.25, wobble=0.06),
    'LOW_RAIL': dict(_PLAIN, height=0.5, spacing=2.0, post=0.25, rails=1, rail=0.125, depth=0.125),
    'STAKES': dict(_PLAIN, height=1.25, spacing=0.5, post=0.25, pointed=True, point=0.25, rails=0, rail=0.125,
                   depth=0.125),
    'PICKET': dict(_PLAIN, height=0.75, spacing=0.375, post=0.125, pointed=True, point=0.125, rails=2, rail=0.0625,
                   depth=0.0625, nailed=True, overhang=0.125),
    'GRATE': dict(_PLAIN, height=1.0, spacing=2.0, post=0.25, pointed=True, point=0.2, rails=2,
                  rail=0.125, depth=0.125, nailed=True, overhang=0.125, grate=True,
                  bar_spacing=0.5, bar_width=0.125, messiness=0.025, wobble=0.035),
}
STYLE_ITEMS = [
    ('POST_RAIL', 'Post and Rail', 'Square posts every two tiles with two straight rails between them, a tile high'),
    ('RUSTIC', 'Rustic', 'Tapered posts with slanted tops and three crooked rails nailed on, running past the ends'),
    ('LOW_RAIL', 'Low Rail', 'Half a tile high with one rail: a kerb along a path or a ledge'),
    ('STAKES', 'Stakes', 'Pointed stakes half a tile apart, no rails'),
    ('PICKET', 'Picket', 'Thin pointed pickets close together, nailed to two thin rails behind them'),
    ('GRATE', 'Grate', 'Closely spaced pointed uprights and two continuous rails, with a little seeded messiness'),
    ('CUSTOM', 'Custom', 'The values below as they are'),
]
SOCKET_OF = {'height': 'Height (tiles)', 'spacing': 'Post Spacing (tiles)', 'post': 'Post Width (tiles)',
             'taper': 'Post Taper', 'slant': 'Top Slant (tiles)', 'pointed': 'Pointed Tops',
             'point': 'Point Height (tiles)', 'rails': 'Rails', 'rail': 'Rail Thickness (tiles)',
             'depth': 'Rail Depth (tiles)', 'nailed': 'Nailed On', 'overhang': 'Overhang (tiles)',
             'wobble': 'Wobble (tiles)', 'grate': 'Grate Bars', 'bar_spacing': 'Bar Spacing (tiles)',
             'bar_width': 'Bar Width (tiles)', 'messiness': 'Bar Messiness (tiles)'}


def make_group():
    """The current Fence group, reused when the file already has it."""
    return node_cache.current(MARKER, VERSION, GROUP, _build, 'fence_%d' % VERSION)


def _build(ng):
    ng[MARKER] = VERSION
    ng.is_modifier = True
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    core()._iface_table(ng, SOCKETS, PANELS, TOGGLES)

    b = _NB(ng)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode
    # socket in the middle of Merge by Distance). Three cases need a word: a Mix node keeps one 'A', 'B', 'Factor' and
    # 'Result' available for its data type, and Random Value one 'Min' and one 'Max', so those names are unambiguous;
    # Vector Math names its two vectors alike, so the second is 'Vector_001' (its identifier); and Set Shade Smooth's
    # geometry socket is called 'Mesh' in 5.2, but it keeps the identifier 'Geometry'.
    gi = b.node('NodeGroupInput', (-3600, 0)).outputs
    go = b.node('NodeGroupOutput', (3400, 0))
    m = b.math
    tile = gi['Tile Size']
    Z = (0.0, 0.0, 1.0)

    def pick(cond, yes, no, kind='FLOAT', loc=(0, 0)):
        n = b.node('GeometryNodeSwitch', loc, input_type=kind)
        b.feed(n.inputs['Switch'], cond)
        b.feed(n.inputs['True'], yes)
        b.feed(n.inputs['False'], no)
        return n.outputs['Output']

    def vec(op, a, c=None, loc=(0, 0), scale=None, factor=None):
        n = b.node('ShaderNodeVectorMath', loc, operation=op)
        b.feed(n.inputs['Vector'], a)
        if c is not None:
            b.feed(n.inputs['Vector_001'], c)
        if scale is not None:
            b.feed(n.inputs['Scale'], scale)
        return n.outputs['Value'] if op in {'DOT_PRODUCT', 'LENGTH', 'DISTANCE'} else n.outputs['Vector']

    def scaled(v, s, loc):
        return vec('SCALE', v, loc=loc, scale=s)

    def add(*vs, loc=(0, 0)):
        out = vs[0]
        for n_, v in enumerate(vs[1:]):
            out = vec('ADD', out, v, loc=(loc[0] + 120 * n_, loc[1]))
        return out

    def lerp(a, c, f, loc):
        return vec('ADD', a, scaled(vec('SUBTRACT', c, a, loc=loc), f, (loc[0] + 120, loc[1])), loc=(loc[0] + 240, loc[1]))

    def flat_unit(v, loc):
        """v with z dropped, made unit length (zero stays zero)."""
        xyz = b.sep(v, loc)
        x, y = xyz['X'], xyz['Y']
        return vec('NORMALIZE', b.xyz(x, y, 0.0, (loc[0] + 150, loc[1])), loc=(loc[0] + 300, loc[1]))

    def left_of(v, loc):
        return vec('CROSS_PRODUCT', Z, v, loc=loc)

    def up(z, loc):
        return b.xyz(0.0, 0.0, z, loc)

    def offset_point(offset, loc):
        n = b.node('GeometryNodeOffsetPointInCurve', loc)
        b.feed(n.inputs['Offset'], offset)
        return n.outputs['Is Valid Offset'], n.outputs['Point Index']

    def at_index(field, index, kind, loc):
        n = b.node('GeometryNodeFieldAtIndex', loc, data_type=kind, domain='POINT')
        b.feed(n.inputs['Index'], index)
        b.feed(n.inputs['Value'], field)
        return n.outputs['Value']

    position = b.node('GeometryNodeInputPosition', (-3400, -600)).outputs['Position']
    grate = gi['Grate Bars']
    spacing = m('MULTIPLY', m('MAXIMUM', pick(grate, gi['Bar Spacing (tiles)'], gi['Post Spacing (tiles)']), 0.05), tile)
    w = m('MULTIPLY', m('MAXIMUM', pick(grate, gi['Bar Width (tiles)'], gi['Post Width (tiles)']), 0.01), tile)
    half_w = m('MULTIPLY', w, 0.5)
    H = m('MULTIPLY', m('MAXIMUM', gi['Height (tiles)'], 0.01), tile)
    rails_asked = m('MINIMUM', m('MAXIMUM', gi['Rails'], 0.0), float(MAX_RAILS))
    # each rail takes its share of the room under the post tops and is 0.8 of it thick: a share this big makes it LEAST
    share = m('MULTIPLY', tile, LEAST / 0.8)
    # (version 14) a slanted top's lowest corner stays above the foot, with a share of room for each rail under it:
    # more than twice the height put that corner under the foot and the post's sides crossed, and near it the rails
    # had almost no room (thinner than the T-junction distance). With no rails the lowest corner may reach the foot (a
    # wedge).
    least_low = pick(m('GREATER_THAN', rails_asked, 0.5), m('MULTIPLY', m('ADD', rails_asked, 0.5), share), 0.0,
                     'FLOAT', (-3500, -1500))
    slant_cap = m('MULTIPLY', m('MAXIMUM', m('SUBTRACT', H, least_low), 0.0), 2.0)
    slant = m('MAXIMUM', m('MINIMUM', m('MULTIPLY', gi['Top Slant (tiles)'], tile), slant_cap),
              m('MULTIPLY', slant_cap, -1.0))
    # and the top stays LEAST across at its highest corner: a taper that narrowed it to nothing there (a steep slant
    # on a tapered post) crossed the sides
    z_high = m('ADD', H, m('MULTIPLY', m('ABSOLUTE', slant), 0.5))
    taper_cap = m('MULTIPLY', m('SUBTRACT', 1.0, m('DIVIDE', m('MULTIPLY', tile, LEAST * 0.5), half_w)),
                  m('DIVIDE', H, z_high))
    taper = m('MINIMUM', m('MINIMUM', m('MAXIMUM', gi['Post Taper'], 0.0), 0.9), m('MAXIMUM', taper_cap, 0.0))
    pointed = gi['Pointed Tops']
    point = m('MULTIPLY', gi['Point Height (tiles)'], tile)
    # a post's highest point over its foot; Point Height read through a switch, so Blender greys it out while the
    # tops are flat
    top_reach = m('MAXIMUM', z_high, pick(pointed, m('ADD', H, point), 0.0, 'FLOAT', (-3500, -1650)))
    # posts this far apart in height stand clear of each other above and below, however near in plan
    over = m('ADD', top_reach, m('MULTIPLY', tile, LEAST))
    nailed = gi['Nailed On']
    mirrored = gi['Rails Other Side']
    other_side = m('SUBTRACT', 1.0, m('MULTIPLY', mirrored, 2.0))   # 1 on the land side (left), -1 on the other

    def half_at(z):
        """Half the post's width at height z above its foot (Post Taper narrows it linearly to the top)."""
        return m('MULTIPLY', half_w, m('SUBTRACT', 1.0, m('MULTIPLY', taper, m('DIVIDE', z, H))))

    # 1 · the posts' points: every guide point, and each segment cut evenly at about Post Spacing (the chord decides
    #     the count), then made a polyline through them, so every corner is a post and the posts are its points
    valid_next, next_index = offset_point(1, (-3400, 400))
    p_ahead = at_index(position, next_index, 'FLOAT_VECTOR', (-3200, 400))
    chord = vec('DISTANCE', position, p_ahead, loc=(-3000, 400))
    ahead = b.sep(vec('SUBTRACT', p_ahead, position, loc=(-3000, 250)), (-2900, 250))
    plan_chord = vec('LENGTH', b.xyz(ahead['X'], ahead['Y'], 0.0, (-2800, 250)), loc=(-2700, 250))
    # never closer than a post and a gap (a quarter post, at least 0.03 tile, beyond the 0.02-tile T-junction distance):
    # posts at or under a post width apart touched or overlapped (hidden faces, T-junctions). A post at an end of the
    # segment takes more room: at an open end it is pulled in by half a post so the fence spans the guide; at a corner
    # it faces the leaving run (wider seen along the arriving one) and Offset slides it along both runs, by Offset times
    # the tangent of half the turn. The segment keeps room for the larger of its two ends.
    valid_prev, prev_index = offset_point(-1, (-3400, 600))
    d_in = flat_unit(vec('SUBTRACT', position, at_index(position, prev_index, 'FLOAT_VECTOR', (-3200, 600)),
                         loc=(-3000, 600)), (-2900, 600))
    d_out = flat_unit(vec('SUBTRACT', at_index(position, next_index, 'FLOAT_VECTOR', (-3200, 800)), position,
                          loc=(-3000, 800)), (-2900, 800))
    turn_cos = m('MINIMUM', m('MAXIMUM', vec('DOT_PRODUCT', d_in, d_out, loc=(-2500, 700)), -1.0), 1.0)
    turn_sin = m('SQRT', m('MAXIMUM', m('SUBTRACT', 1.0, m('MULTIPLY', turn_cos, turn_cos)), 0.0))
    both = m('MULTIPLY', valid_prev, valid_next)
    corner = m('ADD', m('MULTIPLY', half_w, m('SUBTRACT', m('ADD', m('ABSOLUTE', turn_cos), turn_sin), 1.0)),
               m('MULTIPLY', m('ABSOLUTE', m('MULTIPLY', gi['Offset (tiles)'], tile)),
                 m('MINIMUM', m('DIVIDE', turn_sin, m('MAXIMUM', m('ADD', 1.0, turn_cos), 0.05)), 3.0)))
    room_here = m('ADD', m('MULTIPLY', half_w, m('SUBTRACT', 1.0, both)), m('MULTIPLY', both, corner))
    room = m('MAXIMUM', room_here, at_index(room_here, next_index, 'FLOAT', (-2300, 700)))
    closest = m('ADD', m('ADD', w, m('MAXIMUM', m('MULTIPLY', w, 0.25), m('MULTIPLY', tile, 0.03))), room)
    # (version 14) posts stand side by side in plan: on a slope their distance along it was more than their gap, and
    # tall posts stood in each other. The plan run counts, unless the rise lifts each post clear of the one below.
    fit = m('MAXIMUM', m('FLOOR', m('DIVIDE', plan_chord, closest)), m('FLOOR', m('DIVIDE', m('ABSOLUTE', ahead['Z']), over)))
    pieces = m('MINIMUM', m('ROUND', m('DIVIDE', chord, spacing)), fit)
    cuts = m('MAXIMUM', m('SUBTRACT', pieces, 1.0), 0.0)
    cuts = pick(valid_next, cuts, 0.0, 'FLOAT', (-2800, 400))
    subdivide = b.node('GeometryNodeSubdivideCurve', (-2600, 300))
    b.feed(subdivide.inputs['Curve'], gi['Geometry'])
    b.feed(subdivide.inputs['Cuts'], m('ROUND', cuts))
    poly = b.node('GeometryNodeCurveSplineType', (-2400, 300), spline_type='POLY')
    b.feed(poly.inputs['Curve'], subdivide.outputs['Curve'])
    posts = poly.outputs['Curve']

    # 1b · posts too close for two (version 12): two guide points nearer than a post, its gap and its corner room
    #      (`closest`) put two posts in each other, the rails between them buried. The later post of such a pair goes
    #      (at a run's last post, the one before it); a run too short for two posts keeps one, moved to the run's
    #      middle, facing along it, with no rails. Each post first stores the way its run leads, for a lone post.
    def thin_close(curve, py):
        s_valid_next, s_next = offset_point(1, (-2400, py))
        s_valid_prev, s_prev = offset_point(-1, (-2400, py - 150))
        s_pn = at_index(position, s_next, 'FLOAT_VECTOR', (-2250, py))
        s_pp = at_index(position, s_prev, 'FLOAT_VECTOR', (-2250, py - 150))
        kept_dir = b.node('GeometryNodeInputNamedAttribute', (-2250, py - 900), data_type='FLOAT_VECTOR')
        kept_dir.inputs['Name'].default_value = 'fence_run_dir'
        # a post with neither neighbour (a lone post from the pass before) keeps the way it stored
        s_dir = pick(s_valid_next, flat_unit(vec('SUBTRACT', s_pn, position, loc=(-2100, py)), (-2000, py)),
                     pick(s_valid_prev, flat_unit(vec('SUBTRACT', position, s_pp, loc=(-2100, py - 150)),
                                                  (-2000, py - 150)),
                          kept_dir.outputs['Attribute'], 'VECTOR', (-1900, py - 150)), 'VECTOR', (-1800, py))
        dir_store = b.node('GeometryNodeStoreNamedAttribute', (-1650, py), data_type='FLOAT_VECTOR', domain='POINT')
        dir_store.inputs['Name'].default_value = 'fence_run_dir'
        b.feed(dir_store.inputs['Geometry'], curve)
        b.feed(dir_store.inputs['Value'], s_dir)
        # both ends of the pair take their room (an open end its pull-in, a corner its turn)
        pair_needs = m('ADD', m('ADD', w, m('MAXIMUM', m('MULTIPLY', w, 0.25), m('MULTIPLY', tile, 0.03))),
                       m('ADD', room_here, at_index(room_here, s_next, 'FLOAT', (-2250, py - 450))))
        # side by side in plan, unless far enough apart in height (version 14: measured along a slope)
        s_ahead = b.sep(vec('SUBTRACT', s_pn, position, loc=(-2250, py - 1050)), (-2150, py - 1050))
        s_plan = vec('LENGTH', b.xyz(s_ahead['X'], s_ahead['Y'], 0.0, (-2050, py - 1050)), loc=(-1950, py - 1050))
        short_next = m('MULTIPLY', m('MULTIPLY', s_valid_next, m('LESS_THAN', s_plan, pair_needs)),
                       m('LESS_THAN', m('ABSOLUTE', s_ahead['Z']), over))
        short_prev = at_index(short_next, s_prev, 'FLOAT', (-1950, py - 300))
        short_prev = m('MULTIPLY', s_valid_prev, short_prev)
        next_has_next = at_index(s_valid_next, s_next, 'BOOLEAN', (-1950, py - 450))
        prev_has_prev = at_index(s_valid_prev, s_prev, 'BOOLEAN', (-1950, py - 600))
        interior = m('MULTIPLY', s_valid_prev, s_valid_next)
        drop_close = m('MAXIMUM', m('MAXIMUM',
                       m('MULTIPLY', interior, short_prev),                                   # the later of a pair
                       m('MULTIPLY', m('MULTIPLY', interior, short_next), m('SUBTRACT', 1.0, next_has_next))),  # by an end
                       m('MULTIPLY', m('MULTIPLY', m('SUBTRACT', 1.0, s_valid_next), short_prev),
                         m('SUBTRACT', 1.0, prev_has_prev)))                                   # a run too short: its last
        lone = m('MULTIPLY', m('MULTIPLY', m('SUBTRACT', 1.0, s_valid_prev), short_next),
                 m('SUBTRACT', 1.0, next_has_next))
        middle = b.node('GeometryNodeSetPosition', (-1500, py))
        b.feed(middle.inputs['Geometry'], dir_store.outputs['Geometry'])
        b.feed(middle.inputs['Selection'], m('GREATER_THAN', lone, 0.5))
        b.feed(middle.inputs['Position'], lerp(position, s_pn, 0.5, (-1700, py - 750)))
        thin = b.node('GeometryNodeDeleteGeometry', (-1350, py), domain='POINT', mode='ALL')
        b.feed(thin.inputs['Geometry'], middle.outputs['Geometry'])
        b.feed(thin.inputs['Selection'], m('GREATER_THAN', drop_close, 0.5))
        return thin.outputs['Geometry']

    def again_if_taken(before, after, rule, loc):
        """`rule` run once more on `after` when the first pass took a post from `before`; else `after` as it is (the
        same rule on the same posts takes nothing). The switch is lazy: the second pass costs nothing when unused."""
        counts = []
        for k_, geo in enumerate((before, after)):
            n = b.node('GeometryNodeAttributeDomainSize', (loc[0], loc[1] - 150 * k_), component='CURVE')
            b.feed(n.inputs['Geometry'], geo)
            counts.append(n.outputs['Point Count'])
        sw = b.node('GeometryNodeSwitch', (loc[0] + 150, loc[1]), input_type='GEOMETRY')
        b.feed(sw.inputs['Switch'], m('LESS_THAN', counts[1], counts[0]))
        b.feed(sw.inputs['True'], rule(after))
        b.feed(sw.inputs['False'], after)
        return sw.outputs['Output']

    thinned = thin_close(posts, 2600)
    # (version 14) once more: a post that went at a corner leaves its neighbours a pair of their own, nearer than the
    # rule allows round the new, sharper corner (a short run bent round a corner kept two posts in each other)
    posts = again_if_taken(posts, thinned, lambda geo: thin_close(geo, 5600), (-1200, 2600))

    # 1c · rails nailed on the inside of a corner (version 13): the two runs' rails meet on the corner's mitre, out in
    #      the wedge between the runs, by (how far the rail stands out, and a post) times the tangent of half the
    #      turn. A post of the other run nearer the corner than that stands in the rail (Grate and Picket's close
    #      uprights, from turns of about 120 degrees), so it goes; corners and ends stay. Rails between posts end on
    #      the post faces and never reach into the wedge.
    cy = 3400
    c_vn, c_next = offset_point(1, (-1200, cy))
    c_vp, c_prev = offset_point(-1, (-1200, cy - 150))
    c_in = flat_unit(vec('SUBTRACT', position, at_index(position, c_prev, 'FLOAT_VECTOR', (-1050, cy - 150)),
                         loc=(-950, cy - 150)), (-850, cy - 150))
    c_out = flat_unit(vec('SUBTRACT', at_index(position, c_next, 'FLOAT_VECTOR', (-1050, cy)), position,
                          loc=(-950, cy)), (-850, cy))
    c_cos = m('MINIMUM', m('MAXIMUM', vec('DOT_PRODUCT', c_in, c_out, loc=(-700, cy)), -1.0), 1.0)
    c_sin = m('SQRT', m('MAXIMUM', m('SUBTRACT', 1.0, m('MULTIPLY', c_cos, c_cos)), 0.0))
    c_left = vec('DOT_PRODUCT', vec('CROSS_PRODUCT', c_in, c_out, loc=(-700, cy - 300)), Z, loc=(-600, cy - 300))
    c_inside = m('GREATER_THAN', m('MULTIPLY', c_left, other_side), 0.0)
    c_turning = m('MULTIPLY', m('MULTIPLY', c_vp, c_vn), m('LESS_THAN', c_cos, 0.85))
    c_fixed = m('MAXIMUM', c_turning, m('MAXIMUM', m('SUBTRACT', 1.0, c_vn), m('SUBTRACT', 1.0, c_vp)))
    c_lean = m('MINIMUM', m('MULTIPLY', m('MAXIMUM', pick(grate, gi['Bar Messiness (tiles)'], 0.0), 0.0), tile),
               m('MULTIPLY', w, 0.25))
    c_front = m('ADD', m('ADD', m('MULTIPLY', half_w, 1.4143), c_lean),
                m('ADD', m('MULTIPLY', tile, RAIL_CLEARANCE + 0.03),
                  m('ADD', m('MULTIPLY', m('MAXIMUM', gi['Rail Depth (tiles)'], 0.0), tile),
                    m('MULTIPLY', m('MAXIMUM', gi['Wobble (tiles)'], 0.0), tile))))
    c_on = m('MULTIPLY', m('MULTIPLY', nailed, m('GREATER_THAN', gi['Rails'], 0)), m('MULTIPLY', c_turning, c_inside))
    c_reach = m('MULTIPLY', c_on, m('MULTIPLY', m('ADD', c_front, half_w),
                                    m('MINIMUM', m('DIVIDE', c_sin, m('MAXIMUM', m('ADD', 1.0, c_cos), 0.05)), 4.0)))
    # (version 14) a hairpin (1d, below): the posts of both runs go as far from its tip as the runs are nearer each
    # other than a post and its gap (with nailed rails inside the turn, than both rails), and the fence crosses there
    face_est = m('MULTIPLY', w, m('SUBTRACT', 1.0, taper))
    depth_est = m('MAXIMUM', m('MINIMUM', m('MINIMUM', m('MULTIPLY', gi['Rail Depth (tiles)'], tile),
                                               m('MULTIPLY', face_est, 0.75)),
                                 m('SUBTRACT', face_est, m('MULTIPLY', tile, 2.0 * FACE_MARGIN))),
                  m('MINIMUM', m('MULTIPLY', gi['Rail Depth (tiles)'], tile), m('MULTIPLY', tile, LEAST)))
    twisted = m('MULTIPLY', m('LESS_THAN', c_cos, 0.0),
                m('LESS_THAN', m('MULTIPLY', m('ABSOLUTE', c_left), depth_est), m('MULTIPLY', tile, LEAST)))
    mitre_lost = pick(c_inside, m('LESS_THAN', c_cos, -0.9397), m('LESS_THAN', c_cos, -0.8434), 'FLOAT', (-700, cy - 1700))
    pin_need = m('ADD', pick(m('MULTIPLY', nailed, c_inside),
                             m('ADD', m('MULTIPLY', c_front, 2.0), m('MULTIPLY', tile, LEAST)),
                             # (version 15) and as far apart as 2c keeps two posts side by side (their lean and
                             # POST_CLEAR counted): nearer, 2c took the other run's posts past the reach and the rail
                             # across ran back along the run past its own post
                             m('MAXIMUM', m('ADD', w, m('MAXIMUM', m('MULTIPLY', w, 0.25), m('MULTIPLY', tile, 0.03))),
                               m('ADD', m('MULTIPLY', m('ADD', half_w, c_lean), 2.15), m('MULTIPLY', tile, POST_CLEAR))),
                             'FLOAT', (-700, cy - 1850)),
                 m('MULTIPLY', m('ABSOLUTE', m('MULTIPLY', gi['Offset (tiles)'], tile)), 2.0))
    pin_span = m('DIVIDE', pin_need,
                 m('MAXIMUM', m('MULTIPLY', m('SQRT', m('MAXIMUM', m('MULTIPLY', m('ADD', c_cos, 1.0), 0.5), 0.0)), 2.0),
                   0.01))
    # (version 15) between posts a corner is a hairpin too where the runs are nearer each other than a post and its gap
    # as far out as the next post: the two runs' posts stood in each other there (one of each pair went in 2c) and the
    # rail left across the gap ran through the post that stayed (wide posts and deep rails at 172 degrees, which are
    # not `twisted`). Only past 150 degrees: an ordinary corner of close uprights (100 to 120 degrees) keeps its upright
    c_near = m('MINIMUM', vec('DISTANCE', position, at_index(position, c_prev, 'FLOAT_VECTOR', (-1050, cy - 2000)),
                              loc=(-950, cy - 2000)),
               vec('DISTANCE', position, at_index(position, c_next, 'FLOAT_VECTOR', (-1050, cy - 2150)),
                   loc=(-950, cy - 2150)))
    crowded_pin = m('MULTIPLY', m('LESS_THAN', c_cos, -0.866), m('GREATER_THAN', pin_span, c_near))
    between_pin = m('MAXIMUM', twisted, crowded_pin)
    hairpin = m('MULTIPLY', m('MULTIPLY', c_vp, c_vn),
                m('MULTIPLY', m('GREATER_THAN', rails_asked, 0.5), pick(nailed, mitre_lost, between_pin, 'FLOAT',
                                                                         (-600, cy - 1700))))
    pin_reach = m('MULTIPLY', hairpin, pin_span)
    hairpin_rule = hairpin
    # captured once: each of the six neighbours below reads it (a Field at Index evaluates its field anew); the
    # hairpin too, as it was before any post went (1d reads it after 1c)
    reach_cap = b.node('GeometryNodeCaptureAttribute', (-1100, cy - 450), domain='POINT')
    for name in ('Reach', 'Pin', 'Pin Reach'):
        reach_cap.capture_items.new('FLOAT', name)
    b.feed(reach_cap.inputs['Geometry'], posts)
    b.feed(reach_cap.inputs['Reach'], c_reach)
    b.feed(reach_cap.inputs['Pin'], hairpin)
    b.feed(reach_cap.inputs['Pin Reach'], pin_reach)
    posts = reach_cap.outputs['Geometry']
    c_reach = reach_cap.outputs['Reach']
    hairpin = reach_cap.outputs['Pin']
    pin_reach = reach_cap.outputs['Pin Reach']
    in_wedge = 0.0
    for k in (-3, -2, -1, 1, 2, 3):
        k_ok, k_at = offset_point(k, (-1200, cy - 600 - 150 * (k + 3)))
        k_reach = at_index(c_reach, k_at, 'FLOAT', (-1050, cy - 600 - 150 * (k + 3)))
        k_dist = vec('DISTANCE', position, at_index(position, k_at, 'FLOAT_VECTOR', (-1050, cy - 700 - 150 * (k + 3))),
                     loc=(-900, cy - 650 - 150 * (k + 3)))
        hit = m('MULTIPLY', k_ok, m('LESS_THAN', k_dist, k_reach))
        in_wedge = hit if k == -3 else m('MAXIMUM', in_wedge, hit)
    # (version 15) the posts by a hairpin go as far out as its reach along its two arms, however many posts that is
    # (version 14 looked three posts each way, and Grate's and Picket's close uprights left posts inside the reach, the
    # rail across the hairpin running back through them). An arm runs from the tip to the next corner or end: a post
    # looks for the nearest tip whose arm it is on (two lookups, the arm after a tip and the arm before it), so a run
    # elsewhere that passes near a tip keeps its posts. Only worked out on a fence with a hairpin (a lazy switch).
    hy = cy - 2600
    # whether any post is a hairpin (x) or reaches into a wedge (y): what follows runs only where one does
    any_pin = b.node('GeometryNodeAttributeStatistic', (-1100, hy), data_type='FLOAT_VECTOR', domain='POINT')
    b.feed(any_pin.inputs['Geometry'], posts)
    b.feed(any_pin.inputs['Attribute'], b.xyz(hairpin, c_reach, 0.0, (-1200, hy)))
    most = b.sep(any_pin.outputs['Max'], (-1000, hy))
    pin_any = m('GREATER_THAN', most['X'], 0.5)
    wedge_any = m('MAXIMUM', pin_any, m('GREATER_THAN', most['Y'], 0.0))
    spline_of = b.node('GeometryNodeCurveOfPoint', (-1200, hy - 300)).outputs['Curve Index']
    arms = b.node('GeometryNodeAccumulateField', (-1200, hy - 450), data_type='FLOAT', domain='POINT')
    b.feed(arms.inputs['Value'], c_fixed)
    b.feed(arms.inputs['Group ID'], spline_of)
    seg = arms.outputs['Leading']                     # a corner starts the arm after it
    looped = b.node('GeometryNodeInputSplineCyclic', (-1200, hy - 600)).outputs['Cyclic']
    # round a loop the arm after the last corner runs on into the arm before the first
    wraps = m('MULTIPLY', looped, m('GREATER_THAN', seg, m('SUBTRACT', arms.outputs['Total'], 0.5)))
    base = m('MULTIPLY', spline_of, 1e4)            # exact in float32 for 1600 splines of 10,000 arms
    arm_after = m('ADD', base, pick(m('GREATER_THAN', wraps, 0.5), 0.0, seg, 'FLOAT', (-1100, hy - 450)))
    arm_before = m('ADD', base, m('SUBTRACT', seg, 1.0))
    tips = b.node('GeometryNodeStoreNamedAttribute', (-1100, hy - 150), data_type='FLOAT', domain='POINT')
    tips.inputs['Name'].default_value = 'fence_pin_reach'
    b.feed(tips.inputs['Geometry'], posts)
    b.feed(tips.inputs['Value'], pick(m('GREATER_THAN', hairpin, 0.5), pin_reach, -1.0, 'FLOAT', (-1200, hy - 150)))
    geo = tips.outputs['Geometry']
    # each tip keeps its arms, the way each leaves it and how near the runs may come (its pin_need)
    for k_, (name, field, kind) in enumerate((('fence_pin_after', arm_after, 'INT'), ('fence_pin_before', arm_before, 'INT'),
                                              ('fence_pin_back', scaled(c_in, -1.0, (-1100, hy - 600)), 'FLOAT_VECTOR'),
                                              ('fence_pin_ahead', c_out, 'FLOAT_VECTOR'),
                                              ('fence_pin_need', pin_need, 'FLOAT'))):
        n = b.node('GeometryNodeStoreNamedAttribute', (-1000 + 50 * k_, hy - 150), data_type=kind, domain='POINT')
        n.inputs['Name'].default_value = name
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Value'], field)
        geo = n.outputs['Geometry']
    tip_pts = b.node('GeometryNodeCurveToPoints', (-900, hy - 150), mode='EVALUATED')
    b.feed(tip_pts.inputs['Curve'], geo)
    tip_reach = b.node('GeometryNodeInputNamedAttribute', (-900, hy - 300), data_type='FLOAT')
    tip_reach.inputs['Name'].default_value = 'fence_pin_reach'
    tip_reach = tip_reach.outputs['Attribute']
    only_tips = b.node('GeometryNodeDeleteGeometry', (-800, hy - 150), domain='POINT', mode='ALL')
    b.feed(only_tips.inputs['Geometry'], tip_pts.outputs['Points'])
    b.feed(only_tips.inputs['Selection'], m('LESS_THAN', tip_reach, 0.0))
    tip_cloud = only_tips.outputs['Geometry']
    in_pin = 0.0
    for k_, name in enumerate(('fence_pin_after', 'fence_pin_before')):
        ly = hy - 750 - 300 * k_
        arm = b.node('GeometryNodeInputNamedAttribute', (-800, ly), data_type='INT')
        arm.inputs['Name'].default_value = name
        nearest_tip = b.node('GeometryNodeProximity', (-700, ly), target_element='POINTS')
        b.feed(nearest_tip.inputs['Geometry'], tip_cloud)
        b.feed(nearest_tip.inputs['Group ID'], arm.outputs['Attribute'])
        b.feed(nearest_tip.inputs['Sample Group ID'], arm_after)
        tip_index = b.node('GeometryNodeSampleNearest', (-600, ly - 150), domain='POINT')
        b.feed(tip_index.inputs['Geometry'], tip_cloud)
        b.feed(tip_index.inputs['Sample Position'], nearest_tip.outputs['Position'])
        reach_there = b.node('GeometryNodeSampleIndex', (-500, ly - 150), data_type='FLOAT', domain='POINT')
        b.feed(reach_there.inputs['Geometry'], tip_cloud)
        b.feed(reach_there.inputs['Value'], tip_reach)
        b.feed(reach_there.inputs['Index'], tip_index.outputs['Index'])
        # and only while it is nearer the tip's other arm, taken as straight, than the runs may come: an arm that
        # bends away from the other (no corner, a gentle turn) keeps its posts past the bend
        there = {}
        other_, own_ = ('fence_pin_back', 'fence_pin_ahead') if k_ == 0 else ('fence_pin_ahead', 'fence_pin_back')
        for name_, kind_ in ((other_, 'FLOAT_VECTOR'), (own_, 'OWN'), ('fence_pin_need', 'FLOAT')):
            data_ = 'FLOAT_VECTOR' if kind_ == 'OWN' else kind_
            attr = b.node('GeometryNodeInputNamedAttribute', (-600, ly - 300), data_type=data_)
            attr.inputs['Name'].default_value = name_
            n = b.node('GeometryNodeSampleIndex', (-500, ly - 300), data_type=data_, domain='POINT')
            b.feed(n.inputs['Geometry'], tip_cloud)
            b.feed(n.inputs['Value'], attr.outputs['Attribute'])
            b.feed(n.inputs['Index'], tip_index.outputs['Index'])
            there[kind_] = n.outputs['Value']
        from_tip = b.sep(vec('SUBTRACT', position, nearest_tip.outputs['Position'], loc=(-400, ly)), (-350, ly))
        across = b.sep(vec('CROSS_PRODUCT', b.xyz(from_tip['X'], from_tip['Y'], 0.0, (-300, ly)),
                           there['FLOAT_VECTOR'], loc=(-250, ly)), (-200, ly))
        crowds = m('LESS_THAN', m('ABSOLUTE', across['Z']), there['FLOAT'])
        # and lying on its own arm rather than the other: a loop with one corner has one arm id for both arms, so both
        # lookups find its tip, and only the one whose other arm is really the other counts
        own_across = b.sep(vec('CROSS_PRODUCT', b.xyz(from_tip['X'], from_tip['Y'], 0.0, (-300, ly - 150)),
                               there['OWN'], loc=(-250, ly - 150)), (-200, ly - 150))
        on_own = m('GREATER_THAN', m('ADD', m('ABSOLUTE', across['Z']), m('MULTIPLY', tile, 1e-4)),
                   m('ABSOLUTE', own_across['Z']))
        crowds = m('MULTIPLY', crowds, on_own)
        hit = m('MULTIPLY', m('MULTIPLY', nearest_tip.outputs['Is Valid'], crowds),
                m('LESS_THAN', nearest_tip.outputs['Distance'], reach_there.outputs['Value']))
        in_pin = hit if k_ == 0 else m('MAXIMUM', in_pin, hit)
    in_wedge = m('MAXIMUM', in_wedge, pick(pin_any, in_pin, 0.0, 'FLOAT', (-500, hy)))
    wedge = b.node('GeometryNodeDeleteGeometry', (-500, cy), domain='POINT', mode='ALL')
    b.feed(wedge.inputs['Geometry'], posts)
    b.feed(wedge.inputs['Selection'], m('GREATER_THAN', m('MULTIPLY', in_wedge, m('SUBTRACT', 1.0, c_fixed)), 0.5))
    wedged = b.node('GeometryNodeSwitch', (-400, cy), input_type='GEOMETRY')     # lazy: no reach, nothing goes
    b.feed(wedged.inputs['Switch'], wedge_any)
    b.feed(wedged.inputs['True'], wedge.outputs['Geometry'])
    b.feed(wedged.inputs['False'], posts)
    posts = wedged.outputs['Output']

    # 1d · hairpins (version 14): where the guide turns back on itself, the corner post goes and the fence crosses from
    #      the post before it to the post after it, the posts nearer it gone in 1c. Between posts, the rail arriving at
    #      such a corner ends on a side of the post that runs almost along it, so it was only its depth times the sine
    #      of the turn across (under LEAST past about 165 degrees for the default rails); a nailed rail on the outside
    #      of the turn met a mitre the post's sideways step no longer reaches (its 3.33 cap, from 145 degrees) and
    #      folded past about 150 (it goes from 147.5), and on the inside it ran into the other run's rail (from 160).
    #      Posts without rails keep their corners.
    pins = b.node('GeometryNodeDeleteGeometry', (-400, cy - 1700), domain='POINT', mode='ALL')
    b.feed(pins.inputs['Geometry'], posts)
    b.feed(pins.inputs['Selection'], m('GREATER_THAN', hairpin, 0.5))
    # (version 15) the fence crossing a hairpin can turn back as sharply at the post it reaches (a rail between posts
    # arrived at its side face almost along it, a corner within the T-junction distance of that face's edge): that post
    # is a hairpin of its own and goes too. All of 1d only where there is a hairpin (a lazy switch).
    again = b.node('GeometryNodeDeleteGeometry', (-300, cy - 1850), domain='POINT', mode='ALL')
    b.feed(again.inputs['Geometry'], pins.outputs['Geometry'])
    b.feed(again.inputs['Selection'], m('GREATER_THAN', hairpin_rule, 0.5))
    pinned = b.node('GeometryNodeSwitch', (-200, cy - 1700), input_type='GEOMETRY')
    b.feed(pinned.inputs['Switch'], pin_any)
    b.feed(pinned.inputs['True'], again.outputs['Geometry'])
    b.feed(pinned.inputs['False'], posts)
    posts = pinned.outputs['Output']

    # 2 · each post's frame, as fields on that polyline: the run leaving it (or arriving, at a run's last post) is
    #     the way it faces; sideways is mitred along the corner's bisector so it is the same distance from both runs
    has_next, nxt = offset_point(1, (-3400, -200))
    has_prev, prv = offset_point(-1, (-3400, -400))
    p_next = at_index(position, nxt, 'FLOAT_VECTOR', (-3200, -200))
    p_prev = at_index(position, prv, 'FLOAT_VECTOR', (-3200, -400))
    out_dir = flat_unit(vec('SUBTRACT', p_next, position, loc=(-3000, -200)), (-2900, -200))
    in_dir = flat_unit(vec('SUBTRACT', position, p_prev, loc=(-3000, -400)), (-2900, -400))
    run_dir = b.node('GeometryNodeInputNamedAttribute', (-2700, -600), data_type='FLOAT_VECTOR')
    run_dir.inputs['Name'].default_value = 'fence_run_dir'
    alone = pick(has_prev, in_dir, run_dir.outputs['Attribute'], 'VECTOR', (-2600, -600))   # a lone post: its run's way
    along = pick(has_next, out_dir, alone, 'VECTOR', (-2500, -200))
    arriving = pick(has_prev, in_dir, pick(has_next, out_dir, alone, 'VECTOR', (-2600, -450)), 'VECTOR', (-2500, -400))
    side_out = left_of(along, (-2300, -200))
    side_in = left_of(arriving, (-2300, -400))
    bisector = vec('NORMALIZE', vec('ADD', side_out, side_in, loc=(-2150, -300)), loc=(-2000, -300))
    bisector = pick(m('GREATER_THAN', vec('LENGTH', bisector, loc=(-2000, -450)), 0.5), bisector, side_out, 'VECTOR',
                    (-1850, -300))
    miter = m('DIVIDE', 1.0, m('MAXIMUM', vec('DOT_PRODUCT', bisector, side_out, loc=(-1850, -500)), 0.3))
    sideways_field = scaled(bisector, miter, (-1700, -300))          # one unit sideways from both runs
    # a corner post faces the leaving run, so across either run it reaches half a post times |cos| + |sin| of the
    # turn (1.41 at a right angle): a nailed rail clears that, not the half post of a straight run (version 12)
    c_cos = m('ABSOLUTE', vec('DOT_PRODUCT', in_dir, out_dir, loc=(-2150, -650)))
    c_sin = m('SQRT', m('MAXIMUM', m('SUBTRACT', 1.0, m('MULTIPLY', c_cos, c_cos)), 0.0))
    reach_across = pick(m('MULTIPLY', has_prev, has_next), m('MINIMUM', m('ADD', c_cos, c_sin), 1.4143), 1.0, 'FLOAT',
                        (-2000, -650))
    # open ends: -1 at a run's first post, +1 at its last, 0 between (and on a closed guide)
    end_field = m('SUBTRACT', m('SUBTRACT', 1.0, has_next), m('SUBTRACT', 1.0, has_prev))
    # the posts pull in by half a post at the open ends, so they span the guide
    centre_field = add(position, scaled(sideways_field, m('MULTIPLY', gi['Offset (tiles)'], tile), (-1550, -300)),
                       scaled(along, m('MULTIPLY', m('MULTIPLY', end_field, -1.0), half_w), (-1550, -500)),
                       loc=(-1400, -300))

    # 2b · Gate Gap: an opening on the first spline of the posts' polyline at Gate At, a post either side whose face is
    #      on the opening's edge (the open-end pull-in puts it there). The posts inside it go, and so do the ones that
    #      would crowd a gate post (within two posts of it) unless they are corners or ends. The polyline is rebuilt from
    #      its points in order: an open run becomes two runs, a closed one an open run from the gate round to the gate;
    #      no rail leaves a run's last post, so none crosses the opening. 0: the polyline as it was.
    gy = -4000
    gate = m('MULTIPLY', m('MAXIMUM', gi['Gate Gap (tiles)'], 0.0), tile)
    gate_on = m('GREATER_THAN', gate, m('MULTIPLY', tile, 1e-4))
    # a corner of the guide (a turn of more than about 30 degrees), not the small turns of a curve's posts
    turning = m('LESS_THAN', vec('DOT_PRODUCT', in_dir, out_dir, loc=(-3200, gy)), 0.85)
    fixed = m('MAXIMUM', turning, m('MAXIMUM', m('SUBTRACT', 1.0, has_next), m('SUBTRACT', 1.0, has_prev)))
    pcap = b.node('GeometryNodeCaptureAttribute', (-3000, gy), domain='POINT')
    fields = (('Along', b.node('GeometryNodeSplineParameter', (-3200, gy - 200)).outputs['Length']),
              ('Spline', b.node('GeometryNodeCurveOfPoint', (-3200, gy - 300)).outputs['Curve Index']),
              ('Run', b.node('GeometryNodeSplineLength', (-3200, gy - 400)).outputs['Length']),
              ('Loop', b.node('GeometryNodeInputSplineCyclic', (-3200, gy - 500)).outputs['Cyclic']),
              ('Fixed', fixed))
    for name, _f in fields:
        pcap.capture_items.new('FLOAT', name)
    b.feed(pcap.inputs['Geometry'], posts)
    for name, field in fields:
        b.feed(pcap.inputs[name], field)
    g_along, g_spline, g_run, g_loop, g_fixed = (pcap.outputs[name] for name, _f in fields)
    pts = b.node('GeometryNodeCurveToPoints', (-2800, gy), mode='EVALUATED')
    b.feed(pts.inputs['Curve'], pcap.outputs['Geometry'])
    pts = pts.outputs['Points']

    def first(field, loc):
        n = b.node('GeometryNodeSampleIndex', loc, data_type='FLOAT', domain='POINT')
        b.feed(n.inputs['Geometry'], pts)
        b.feed(n.inputs['Value'], field)
        b.feed(n.inputs['Index'], 0)
        return n.outputs['Value']
    run0, loop0 = first(g_run, (-2600, gy - 100)), first(g_loop, (-2600, gy - 200))
    crowd = m('MULTIPLY', w, 2.0)
    eps = m('MULTIPLY', tile, 1e-3)
    half_gate = m('MULTIPLY', gate, 0.5)
    wanted = m('MULTIPLY', m('MINIMUM', m('MAXIMUM', gi['Gate At'], 0.0), 1.0), run0)
    kept_in = m('MAXIMUM', m('MINIMUM', wanted, m('SUBTRACT', m('SUBTRACT', run0, half_gate), crowd)), m('ADD', half_gate, crowd))
    centre = pick(loop0, wanted, kept_in, 'FLOAT', (-2400, gy - 100))      # an open run keeps its end posts clear
    g0, g1 = m('SUBTRACT', centre, half_gate), m('ADD', centre, half_gate)
    # on a loop each post is measured from the gate's far side round to its near side
    key = m('MODULO', m('ADD', m('SUBTRACT', g_along, g1), m('MULTIPLY', run0, 2.0)), run0)
    span = m('SUBTRACT', run0, gate)
    in_gap = pick(loop0, m('MAXIMUM', m('LESS_THAN', key, eps), m('GREATER_THAN', key, m('SUBTRACT', span, eps))),
                  m('MULTIPLY', m('GREATER_THAN', g_along, m('SUBTRACT', g0, eps)), m('LESS_THAN', g_along, m('ADD', g1, eps))),
                  'FLOAT', (-2400, gy - 300))
    near = pick(loop0, m('MAXIMUM', m('LESS_THAN', key, crowd), m('GREATER_THAN', key, m('SUBTRACT', span, crowd))),
                m('MULTIPLY', m('GREATER_THAN', g_along, m('SUBTRACT', g0, crowd)), m('LESS_THAN', g_along, m('ADD', g1, crowd))),
                'FLOAT', (-2400, gy - 400))
    on_first = m('LESS_THAN', g_spline, 0.5)
    gone = m('MULTIPLY', on_first, m('MAXIMUM', in_gap, m('MULTIPLY', near, m('SUBTRACT', 1.0, g_fixed))))
    left = b.node('GeometryNodeDeleteGeometry', (-2200, gy), domain='POINT', mode='ALL')
    b.feed(left.inputs['Geometry'], pts)
    b.feed(left.inputs['Selection'], m('GREATER_THAN', gone, 0.5))
    group = pick(on_first, pick(loop0, 0.0, m('GREATER_THAN', g_along, centre), 'FLOAT', (-2200, gy - 200)),
                 m('ADD', g_spline, 2.0), 'FLOAT', (-2100, gy - 200))
    order_by = pick(m('MULTIPLY', on_first, loop0), key, g_along, 'FLOAT', (-2100, gy - 300))

    def named(name, loc):
        n = b.node('GeometryNodeInputNamedAttribute', loc, data_type='FLOAT')
        n.inputs['Name'].default_value = name
        return n.outputs['Attribute']

    def tag(geo, name, value, loc):
        n = b.node('GeometryNodeStoreNamedAttribute', loc, data_type='FLOAT', domain='POINT')
        n.inputs['Name'].default_value = name
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Value'], value)
        return n.outputs['Geometry']
    kept = tag(left.outputs['Geometry'], 'fence_gate_group', group, (-2000, gy))
    kept = tag(kept, 'fence_gate_order', order_by, (-1900, gy))
    kept = tag(kept, 'fence_gate_loop', m('MULTIPLY', g_loop, m('SUBTRACT', 1.0, on_first)), (-1800, gy))
    # the two gate posts: the near side ends its run, the far side starts the next (on a loop: the same run)
    two = b.node('GeometryNodePoints', (-2200, gy - 600))
    b.feed(two.inputs['Count'], 2)
    far = b.node('GeometryNodeInputIndex', (-2400, gy - 700)).outputs['Index']
    g_at = pick(far, g1, g0, 'FLOAT', (-2300, gy - 700))
    g_at = pick(loop0, m('MODULO', m('ADD', g_at, run0), run0), g_at, 'FLOAT', (-2200, gy - 700))
    where = b.node('GeometryNodeSampleCurve', (-2100, gy - 700), mode='LENGTH', data_type='FLOAT')
    b.feed(where.inputs['Curves'], posts)
    b.feed(where.inputs['Length'], g_at)
    b.feed(where.inputs['Curve Index'], 0)
    b.feed(two.inputs['Position'], where.outputs['Position'])
    # a gate post that would crowd a corner (or end) post kept beside it is left out: that post is the gate post
    corner_posts = b.node('GeometryNodeDeleteGeometry', (-2100, gy - 1000), domain='POINT', mode='ALL')
    b.feed(corner_posts.inputs['Geometry'], left.outputs['Geometry'])
    b.feed(corner_posts.inputs['Selection'], m('LESS_THAN', m('MULTIPLY', on_first, g_fixed), 0.5))
    nearest = b.node('GeometryNodeProximity', (-2000, gy - 1000), target_element='POINTS')
    b.feed(nearest.inputs['Target' if 'Target' in nearest.inputs else 'Geometry'], corner_posts.outputs['Geometry'])
    crowded = b.node('GeometryNodeDeleteGeometry', (-1950, gy - 600), domain='POINT', mode='ALL')
    b.feed(crowded.inputs['Geometry'], tag(two.outputs['Points'], 'fence_gate_far', far, (-2000, gy - 500)))
    b.feed(crowded.inputs['Selection'], m('LESS_THAN', nearest.outputs['Distance'], crowd))
    is_far = m('GREATER_THAN', named('fence_gate_far', (-2100, gy - 800)), 0.5)
    gate_pts = tag(crowded.outputs['Geometry'], 'fence_gate_group', pick(loop0, 0.0, is_far, 'FLOAT', (-2000, gy - 800)),
                   (-1900, gy - 600))
    gate_pts = tag(gate_pts, 'fence_gate_order', pick(loop0, pick(is_far, 0.0, span), pick(is_far, g1, g0), 'FLOAT',
                                                      (-2000, gy - 900)), (-1800, gy - 600))
    every = b.node('GeometryNodeJoinGeometry', (-1700, gy))
    b.feed(every.inputs['Geometry'], kept)
    b.feed(every.inputs['Geometry'], gate_pts)

    runs = b.node('GeometryNodePointsToCurves', (-1600, gy))
    b.feed(runs.inputs['Points'], every.outputs['Geometry'])
    b.feed(runs.inputs['Curve Group ID'], m('ROUND', named('fence_gate_group', (-1700, gy - 200))))
    b.feed(runs.inputs['Weight'], named('fence_gate_order', (-1700, gy - 300)))
    loops = b.node('GeometryNodeSetSplineCyclic', (-1500, gy))
    b.feed(loops.inputs['Geometry'], runs.outputs['Curves'])
    b.feed(loops.inputs['Cyclic'], m('GREATER_THAN', named('fence_gate_loop', (-1600, gy - 200)), 0.5))
    gated = b.node('GeometryNodeSwitch', (-1400, gy), input_type='GEOMETRY')
    b.feed(gated.inputs['Switch'], gate_on)
    b.feed(gated.inputs['True'], loops.outputs['Geometry'])
    b.feed(gated.inputs['False'], posts)
    posts = gated.outputs['Output']

    # 2c · posts in each other wherever they are along the guide (version 14): the far side of a pinch, where an
    #      outline touches itself; the two runs just past a sharp corner; a run along the top of a step as tall as the
    #      fence beside one along its foot; a gate as wide as its run. Each post looks at its nearest other post (in
    #      plan, heights counting a quarter): where their squares come nearer than POST_CLEAR in plan and the higher
    #      one stands on or in the lower, the later of the two goes. The spacing and corner rules keep neighbours
    #      along a run farther apart than this.
    ny = -5600
    # a post left alone faces the way its run led (the gate's posts are new points, with no way stored)
    led = b.node('GeometryNodeStoreNamedAttribute', (-1300, ny + 300), data_type='FLOAT_VECTOR', domain='POINT')
    led.inputs['Name'].default_value = 'fence_run_dir'
    b.feed(led.inputs['Geometry'], posts)
    b.feed(led.inputs['Value'], along)
    posts = led.outputs['Geometry']

    def apart(geo, ny, centre_field, along):
        """Of each post and its nearest other post standing in each other, the one that goes is taken from `geo`."""
        c_xyz = b.sep(centre_field, (-1300, ny))
        nearest = b.node('GeometryNodeIndexOfNearest', (-1100, ny))
        b.feed(nearest.inputs['Position'], b.xyz(c_xyz['X'], c_xyz['Y'], m('MULTIPLY', c_xyz['Z'], 0.25), (-1200, ny)))
        other = nearest.outputs['Index']
        o_along = at_index(along, other, 'FLOAT_VECTOR', (-1000, ny - 300))
        to_other = vec('SUBTRACT', at_index(centre_field, other, 'FLOAT_VECTOR', (-1000, ny - 150)), centre_field,
                       loc=(-900, ny - 150))
        a_xyz = b.sep(to_other, (-800, ny - 150))
        flat_apart = b.xyz(a_xyz['X'], a_xyz['Y'], 0.0, (-700, ny - 150))
        o_left = left_of(o_along, (-900, ny - 300))
        # seen along any of the four sides' directions, the two squares reach their half widths times 1 + |cos| + |sin| of
        # the angle between their facings; they are apart when along one of those directions they are farther than that
        a_cos = m('ABSOLUTE', vec('DOT_PRODUCT', along, o_along, loc=(-800, ny - 300)))
        a_sin = m('ABSOLUTE', vec('DOT_PRODUCT', along, o_left, loc=(-800, ny - 450)))
        both = m('MULTIPLY', m('ADD', half_w, c_lean), m('ADD', 1.0, m('ADD', a_cos, a_sin)))
        widest = None
        for k_, axis in enumerate((along, left_of(along, (-900, ny - 600)), o_along, o_left)):
            seen = m('ABSOLUTE', vec('DOT_PRODUCT', flat_apart, axis, loc=(-700, ny - 300 - 150 * k_)))
            widest = seen if widest is None else m('MAXIMUM', widest, seen)
        plan_near = m('LESS_THAN', m('SUBTRACT', widest, both), m('MULTIPLY', tile, POST_CLEAR))
        height_near = m('LESS_THAN', m('SUBTRACT', m('ABSOLUTE', a_xyz['Z']), top_reach), m('MULTIPLY', tile, POST_CLEAR))
        # of the two, a post between neighbours goes before a run's end (when an end went, the post before it became the
        # end, pulled in by half a post onto its own neighbour), else the later one
        later = m('GREATER_THAN', b.node('GeometryNodeInputIndex', (-1000, ny - 750)).outputs['Index'], other)
        between = m('MULTIPLY', has_prev, has_next)
        other_between = at_index(between, other, 'FLOAT', (-900, ny - 900))
        goes = pick(m('GREATER_THAN', m('ABSOLUTE', m('SUBTRACT', between, other_between)), 0.5),
                    m('GREATER_THAN', between, other_between), later, 'FLOAT', (-800, ny - 900))
        clash = m('MULTIPLY', m('MULTIPLY', nearest.outputs['Has Neighbor'], goes), m('MULTIPLY', plan_near, height_near))
        apart_posts = b.node('GeometryNodeDeleteGeometry', (-500, ny), domain='POINT', mode='ALL')
        b.feed(apart_posts.inputs['Geometry'], geo)
        b.feed(apart_posts.inputs['Selection'], m('GREATER_THAN', clash, 0.5))
        return apart_posts.outputs['Geometry']

    # The frame of each post, once every post that goes has gone, is captured on it once and read back: every rail,
    # side and cap samples it, and each Sample Index evaluates its field anew (version 14 had grown it by half).
    def keep_all(geo, fields, loc):
        """`fields` [(name, field, kind)] captured on `geo` by one node (version 15: a Store Named Attribute each cost
        a geometry step every evaluation): (the geometry, their values as fields)."""
        n = b.node('GeometryNodeCaptureAttribute', loc, domain='POINT')
        kinds = {'FLOAT': 'FLOAT', 'FLOAT_VECTOR': 'VECTOR'}
        for name, _f, kind in fields:
            n.capture_items.new(kinds[kind], name)
        b.feed(n.inputs['Geometry'], geo)
        for name, field, _k in fields:
            b.feed(n.inputs[name], field)
        return n.outputs['Geometry'], tuple(n.outputs[name] for name, _f, _k in fields)

    frame_fields = (('fence_centre', centre_field, 'FLOAT_VECTOR'), ('fence_along', along, 'FLOAT_VECTOR'),
                    ('fence_side', sideways_field, 'FLOAT_VECTOR'), ('fence_end', end_field, 'FLOAT'),
                    ('fence_across', reach_across, 'FLOAT'), ('fence_out', out_dir, 'FLOAT_VECTOR'),
                    ('fence_in', in_dir, 'FLOAT_VECTOR'))
    # (version 15) the frame first, on the posts as they stand: 2c reads it there, and where 2c took no post it is the
    # frame of the posts that are left. Only where it took one is the second pass run and the frame worked out anew.
    framed, frame = keep_all(posts, frame_fields, (-1400, ny + 600))
    spaced = apart(framed, ny, frame[0], frame[1])
    counts = []
    for k_, geo in enumerate((framed, spaced)):
        n = b.node('GeometryNodeAttributeDomainSize', (-450, ny - 150 * k_), component='CURVE')
        b.feed(n.inputs['Geometry'], geo)
        counts.append(n.outputs['Point Count'])
    taken = m('LESS_THAN', counts[1], counts[0])
    # (version 14) once more, as with posts too close: where three runs meet at a point (a T, a cross), the post
    # nearest a post of two others was taken but the third kept its own clash
    refreshed, fresh = keep_all(apart(spaced, ny - 1500, centre_field, along), frame_fields, (-300, ny - 1500))
    sw = b.node('GeometryNodeSwitch', (-200, ny), input_type='GEOMETRY')
    b.feed(sw.inputs['Switch'], taken)
    b.feed(sw.inputs['True'], refreshed)
    b.feed(sw.inputs['False'], spaced)
    posts = sw.outputs['Output']
    kinds = {'FLOAT': 'FLOAT', 'FLOAT_VECTOR': 'VECTOR'}
    centre_field, along, sideways_field, end_field, reach_across, out_dir, in_dir = (
        pick(taken, new_, old_, kinds[kind], (-100, ny - 150 * k_))
        for k_, (new_, old_, (_n, _f, kind)) in enumerate(zip(fresh, frame, frame_fields)))

    def sample(field, index, kind, loc):
        n = b.node('GeometryNodeSampleIndex', loc, data_type=kind, domain='POINT')
        b.feed(n.inputs['Geometry'], posts)
        b.feed(n.inputs['Value'], field)
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']

    def frame(index, loc):
        """Centre (at the post's foot), facing (unit, level) and left of facing of post `index`."""
        c = sample(centre_field, index, 'FLOAT_VECTOR', loc)
        t = sample(along, index, 'FLOAT_VECTOR', (loc[0], loc[1] - 150))
        return c, t, left_of(t, (loc[0] + 200, loc[1] - 150))

    def bar_lean(index, tangent, side, loc):
        """One seeded horizontal shift per upright, shared by its sides, top and point."""
        random = b.node('FunctionNodeRandomValue', loc, data_type='FLOAT_VECTOR')
        random.inputs['Min'].default_value = (-1.0, -1.0, 0.0)
        random.inputs['Max'].default_value = (1.0, 1.0, 0.0)
        b.feed(random.inputs['ID'], index)
        b.feed(random.inputs['Seed'], gi['Seed'])
        xy = b.sep(random.outputs['Value'], (loc[0] + 150, loc[1]))
        amount = m('MINIMUM', m('MULTIPLY', m('MAXIMUM', pick(grate, gi['Bar Messiness (tiles)'], 0.0), 0.0), tile),
                   m('MULTIPLY', w, 0.25))
        # (version 16) every corner of a bar's top takes the whole lean; under a steep Top Slant the lowest corner is
        # a little above the foot, so the side below it sheared into a nailed rail (a Grate at a slant of 1.5 tiles):
        # the lean is scaled by the share of the height left under that corner
        amount = m('MULTIPLY', amount, m('DIVIDE', m('MAXIMUM', m('SUBTRACT', H, m('MULTIPLY', m('ABSOLUTE', slant), 0.5)),
                                                          0.0), H))
        return add(scaled(tangent, m('MULTIPLY', xy['X'], amount), (loc[0] + 300, loc[1])),
                   scaled(side, m('MULTIPLY', xy['Y'], amount), (loc[0] + 300, loc[1] - 150)),
                   loc=(loc[0] + 450, loc[1]))

    count = b.node('GeometryNodeAttributeDomainSize', (-2200, 600), component='CURVE')
    b.feed(count.inputs['Geometry'], posts)
    P = count.outputs['Point Count']

    def grid(nx, ny, loc):
        """A Mesh Grid and its (column, row) fields; index = column * ny + row. Its faces face
        d(position)/d(column) × d(position)/d(row)."""
        n = b.node('GeometryNodeMeshGrid', loc)
        b.feed(n.inputs['Size X'], 1.0)
        b.feed(n.inputs['Size Y'], 1.0)
        b.feed(n.inputs['Vertices X'], nx)
        b.feed(n.inputs['Vertices Y'], ny)
        idx = b.node('GeometryNodeInputIndex', (loc[0], loc[1] - 150)).outputs['Index']
        return n.outputs['Mesh'], m('FLOOR', m('DIVIDE', idx, ny)), m('MODULO', idx, ny)

    def setpos(geo, pos, loc):
        n = b.node('GeometryNodeSetPosition', loc)
        b.feed(n.inputs['Geometry'], geo)
        b.feed(n.inputs['Position'], pos)
        return n.outputs['Geometry']

    def face_column(geo, col, loc):
        """The column a face starts at (its corners' mean column, floored), with the geometry carrying it."""
        cap = b.node('GeometryNodeCaptureAttribute', loc, domain='POINT')
        cap.capture_items.new('FLOAT', 'Col')
        b.feed(cap.inputs['Geometry'], geo)
        b.feed(cap.inputs['Col'], col)
        mean = b.node('GeometryNodeFieldOnDomain', (loc[0] + 150, loc[1] - 150), data_type='FLOAT', domain='FACE')
        b.feed(mean.inputs['Value'], cap.outputs['Col'])
        return cap.outputs['Geometry'], m('FLOOR', mean.outputs['Value'])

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

    def corner_signs(c):
        """Corner c (0..3) of a square, anticlockwise: (+,-), (+,+), (-,+), (-,-)."""
        first = m('SUBTRACT', 1.0, m('MULTIPLY', m('FLOOR', m('DIVIDE', c, 2.0)), 2.0))
        second = m('SUBTRACT', m('MULTIPLY', m('FLOOR', m('DIVIDE', m('MODULO', m('ADD', c, 1.0), 4.0), 2.0)), 2.0), 1.0)
        return first, second

    parts = []

    # A rail between posts ends on the face it runs into (version 12; 10 and 11 held it 0.021 tile off, which showed
    # as a slit close up): its end ring lies inside that face, FACE_MARGIN from its edges, so it touches without
    # crossing or making a T-junction. A nailed rail runs across the posts' land faces, so touching would put its long
    # edges on the posts' corner edges (a crossing for Check Level Mesh): it stays RAIL_CLEARANCE off the widest part
    # of a post (its foot), as before. A messy grate's bars lean by up to Bar Messiness: beside them every rail keeps
    # the clearance and the lean.
    lean_room = m('MINIMUM', m('MULTIPLY', m('MAXIMUM', pick(grate, gi['Bar Messiness (tiles)'], 0.0), 0.0), tile),
                  m('MULTIPLY', w, 0.25))
    messy = m('GREATER_THAN', lean_room, m('MULTIPLY', tile, 1e-5))
    clear = m('MULTIPLY', tile, RAIL_CLEARANCE)
    rail_standoff = m('ADD', m('ADD', half_w, lean_room), clear)
    # read through a switch on Nailed On, so Blender sees Overhang unused (greyed out) while the rails are between
    # the posts, where it changes nothing
    # On close bars a long overhang can put a rail wobble ring exactly against the end bar's edge.
    # Keep that ring clear while the grate is wobbly; straight rails retain the requested overhang.
    # (version 16) rails squeezed under a steep slant: the room under a top's lowest corner, the rails it holds and
    # the gap between them, as the rails are laid out below. Rails that close (cramped, below) already take no wobble
    # up and down; their bends sideways still left T-junctions on the posts' faces (a Rustic or Grate fence from a
    # Top Slant of 1.4 tiles, 28 to 84 of them), so cramped rails do not wobble at all
    room_low = m('SUBTRACT', H, m('MULTIPLY', m('ABSOLUTE', slant), 0.5))
    rails_low = m('MINIMUM', rails_asked, m('MAXIMUM', m('FLOOR', m('SUBTRACT', m('DIVIDE', room_low, share), 0.5)),
                                                    0.0))
    gap_low = m('DIVIDE', room_low, m('ADD', rails_low, 0.5))
    squeezed = m('LESS_THAN', m('SUBTRACT', gap_low, m('MULTIPLY', tile, 2.0 * FACE_MARGIN)), m('MULTIPLY', tile, 0.03))
    wobble = pick(squeezed, 0.0, m('MULTIPLY', m('MAXIMUM', gi['Wobble (tiles)'], 0.0), tile), 'FLOAT', (-1500, -300))
    overhang_tiles = pick(m('MULTIPLY', grate, m('GREATER_THAN', wobble, m('MULTIPLY', tile, 1e-4))),
                          m('MINIMUM', gi['Overhang (tiles)'], gi['Bar Width (tiles)']),
                          gi['Overhang (tiles)'])
    overhang = m('ADD', half_w, m('MULTIPLY', m('MAXIMUM', pick(nailed, overhang_tiles, 0.25), 0.05), tile))
    segs = pick(m('GREATER_THAN', wobble, m('MULTIPLY', tile, 1e-4)), 3.0, 1.0, 'FLOAT', (-1400, -300))
    depth_in = m('MULTIPLY', gi['Rail Depth (tiles)'], tile)

    # 2d · room for nailed rails (version 14). A nailed rail turns a corner on its mitre: on the inside of the turn
    #      its ring there is pulled along both runs, the farther the deeper it stands out. Where a run between two such
    #      corners (or a corner and the next post) was shorter than the two pulls, the rail's front edges ran
    #      backwards and it folded (deep rails in a small loop). Each rail's edges along a run keep LEAST per bend: the
    #      nailed rails of a run all take the depth that fits everywhere along it, their wobble's lean away from the
    #      posts counted in (it took rails on both sides of a narrow loop into each other), and where not even LEAST
    #      fits (the posts and their stand-off fill the loop), the run has none. Each run on its own: one tight corner
    #      in one run held every run's rails (a long straight run beside a small U lost its rails).
    dy = -7000
    stand = m('ADD', rail_standoff, m('MULTIPLY', half_w, m('SUBTRACT', reach_across, 1.0)))
    back0 = add(centre_field, scaled(sideways_field, m('MULTIPLY', stand, other_side), (-1300, dy)),
                scaled(along, m('MULTIPLY', end_field, overhang), (-1300, dy - 150)), loc=(-1150, dy))
    per_depth = scaled(sideways_field, other_side, (-1300, dy - 300))
    back_len = vec('DOT_PRODUCT', vec('SUBTRACT', at_index(back0, nxt, 'FLOAT_VECTOR', (-1000, dy)), back0,
                                      loc=(-900, dy)), out_dir, loc=(-800, dy))
    turn_len = vec('DOT_PRODUCT', vec('SUBTRACT', at_index(per_depth, nxt, 'FLOAT_VECTOR', (-1000, dy - 300)),
                                      per_depth, loc=(-900, dy - 300)), out_dir, loc=(-800, dy - 300))
    # (version 15) captured on the posts before the rules below read them (each Field Min & Max and Field at Index
    # worked them out again), and only for nailed rails (a lazy switch): rails between posts never read them
    run_cap, (cap_back, cap_turn) = keep_all(posts, (('fence_back_len', back_len, 'FLOAT'),
                                                    ('fence_turn_len', turn_len, 'FLOAT')), (-700, dy + 300))
    nailed_posts = b.node('GeometryNodeSwitch', (-600, dy + 300), input_type='GEOMETRY')
    b.feed(nailed_posts.inputs['Switch'], nailed)
    b.feed(nailed_posts.inputs['True'], run_cap)
    b.feed(nailed_posts.inputs['False'], posts)
    posts = nailed_posts.outputs['Output']
    back_len = pick(nailed, cap_back, back_len, 'FLOAT', (-600, dy))
    turn_len = pick(nailed, cap_turn, turn_len, 'FLOAT', (-600, dy - 300))
    keep_len = m('MULTIPLY', m('MULTIPLY', tile, LEAST), segs)
    room_len = m('SUBTRACT', back_len, keep_len)
    shrinks = m('MULTIPLY', has_next, m('LESS_THAN', turn_len, -1e-6))
    fits = pick(m('GREATER_THAN', shrinks, 0.5), m('DIVIDE', room_len, m('MAXIMUM', m('MULTIPLY', turn_len, -1.0), 1e-6)),
                1e9, 'FLOAT', (-700, dy - 150))

    run_of = b.node('GeometryNodeCurveOfPoint', (-800, dy - 600)).outputs['Curve Index']

    def least_of(field, loc):
        """The least of `field` over the posts of each post's run."""
        n = b.node('GeometryNodeFieldMinAndMax', loc, data_type='FLOAT', domain='POINT')
        b.feed(n.inputs['Value'], field)
        b.feed(n.inputs['Group ID'], run_of)
        return n.outputs['Min']
    fit_depth = m('SUBTRACT', least_of(fits, (-600, dy)), m('MULTIPLY', wobble, 0.5))
    depth_nailed = m('MINIMUM', depth_in, fit_depth)
    no_room = m('MAXIMUM', m('LESS_THAN', fit_depth, m('MINIMUM', depth_in, m('MULTIPLY', tile, LEAST * 0.999))),
                m('LESS_THAN', least_of(pick(has_next, room_len, 1e9, 'FLOAT', (-700, dy - 450)), (-600, dy - 300)), 0.0))
    no_room = m('MULTIPLY', nailed, no_room)

    rail_room = m('SUBTRACT', H, m('MULTIPLY', m('ABSOLUTE', slant), 0.5))   # under the lowest corner of a top
    # (version 14) only as many rails as the room holds a share each (four rails on a fence a tenth of a tile high
    # were 0.02 thick); a run with no room for nailed rails has none (its faces go, below)
    rails = m('MINIMUM', rails_asked, m('MAXIMUM', m('FLOOR', m('SUBTRACT', m('DIVIDE', rail_room, share), 0.5)), 0.0))
    per_post = m('MAXIMUM', rails, 1.0)
    gap = m('DIVIDE', rail_room, m('ADD', rails, 0.5))                 # rail k (0-based) is centred at (k + 1) · gap
    margin = m('MULTIPLY', tile, FACE_MARGIN)
    # every rail keeps FACE_MARGIN under the lowest corner of a post top and above the foot (a flush rail end's
    # corners would otherwise land on those edges), when that leaves it thicker than the audit's 0.02 tile; rails too
    # close together for that keep their 0.8 of the gap and end just clear of the posts (`cramped`, below)
    gap_room = m('SUBTRACT', gap, m('MULTIPLY', margin, 2.0))
    gap_cramped = m('LESS_THAN', gap_room, m('MULTIPLY', tile, 0.03))
    thick = m('MINIMUM', m('MULTIPLY', gi['Rail Thickness (tiles)'], tile), m('MULTIPLY', gap, 0.8))
    thick = pick(gap_cramped, thick, m('MINIMUM', thick, gap_room), 'FLOAT', (-1300, -200))

    wy = -2100   # (where section 5's nodes sit)
    # a rail's end rings stand upright, so on a slope it is its thickness times the cosine of the slope across: a span
    # steeper than that leaves LEAST gets no rails (the run is split there, a step in it), and up and down a bend
    # leans only as much more as the rest allows
    span_d = vec('SUBTRACT', at_index(centre_field, nxt, 'FLOAT_VECTOR', (700, wy - 1050)), centre_field,
                 loc=(800, wy - 1050))
    span_xyz = b.sep(span_d, (900, wy - 1050))
    span_plan = vec('LENGTH', b.xyz(span_xyz['X'], span_xyz['Y'], 0.0, (1000, wy - 1050)), loc=(1100, wy - 1050))
    # between posts the rail runs from face to face; a nailed rail its shorter edge (a corner's mitre pulls it in)
    span_plan = pick(nailed, m('MAXIMUM', m('MINIMUM', back_len, m('ADD', back_len, m('MULTIPLY', turn_len, depth_nailed))),
                               0.0),
                     m('MAXIMUM', m('SUBTRACT', span_plan, w), 0.0), 'FLOAT', (1200, wy - 1050))
    span_rise = m('ABSOLUTE', span_xyz['Z'])
    least_across = m('MINIMUM', m('MULTIPLY', tile, LEAST), m('MULTIPLY', thick, 0.999))   # a thinner rail on the level
    too_steep = m('MULTIPLY', has_next, m('LESS_THAN', m('MULTIPLY', thick, span_plan),
                                          m('MULTIPLY', least_across, vec('LENGTH', b.xyz(span_plan, span_rise, 0.0, (1300, wy - 1200)),
                                                                          loc=(1400, wy - 1200)))))
    span_tan = m('DIVIDE', span_rise, m('MAXIMUM', span_plan, m('MULTIPLY', tile, 1e-6)))

    sharp = m('MULTIPLY', m('MULTIPLY', has_prev, has_next),
              m('LESS_THAN', vec('DOT_PRODUCT', in_dir, out_dir, loc=(700, wy - 600)), 0.7071))
    # which way the run turns at a post: 1 left, -1 right, 0 straight on (or at an end)
    turn_way = m('MULTIPLY', m('MULTIPLY', has_prev, has_next),
                 m('SIGN', vec('DOT_PRODUCT', vec('CROSS_PRODUCT', in_dir, out_dir, loc=(700, wy - 750)), Z,
                               loc=(800, wy - 750))))

    # each post's span to the next, and its corner, stored on it with the frame (read by the rails and the caps)
    # (version 15) each bend's share of the run a wobbly rail leaves its post by (section 5), here once per post rather
    # than at every corner of every rail: from post face to post face, a nailed rail its shorter edge along the run
    to_next = b.sep(vec('SUBTRACT', at_index(centre_field, nxt, 'FLOAT_VECTOR', (700, wy - 1350)), centre_field,
                        loc=(800, wy - 1350)), (900, wy - 1350))
    bend_run = pick(nailed, m('MINIMUM', back_len, m('ADD', back_len, m('MULTIPLY', turn_len, depth_nailed))),
                    m('SUBTRACT', vec('LENGTH', b.xyz(to_next['X'], to_next['Y'], 0.0, (1000, wy - 1350)),
                                      loc=(1100, wy - 1350)), w), 'FLOAT', (1200, wy - 1350))
    per_bend_field = m('DIVIDE', m('MAXIMUM', bend_run, 0.0), segs)
    span_fields = (('fence_back_len', back_len), ('fence_turn_len', turn_len), ('fence_too_steep', too_steep),
                   ('fence_span_tan', span_tan), ('fence_sharp', sharp), ('fence_nailed_depth', depth_nailed),
                   ('fence_no_room', no_room), ('fence_turn_way', turn_way), ('fence_per_bend', per_bend_field))
    nailed_only = ('fence_back_len', 'fence_turn_len', 'fence_nailed_depth', 'fence_no_room')
    span_fields = tuple((name, pick(nailed, field, 0.0, 'FLOAT', (-250 + 100 * k_, dy - 750)) if name in nailed_only
                         else field, 'FLOAT') for k_, (name, field) in enumerate(span_fields))
    posts, (back_len, turn_len, too_steep, span_tan, sharp, depth_nailed, no_room, turn_way, per_bend_p) = keep_all(
        posts, span_fields, (-200, dy - 600))

    # 3 · post sides: per post five columns round it (the fifth closes the ring onto the first) and four rows: the
    #     foot, a band just under the lowest rail, the top (Top Slant tilts it along the post's facing) and the point
    #     (with no point the fourth row lies on the third and its faces go). The band (version 12) keeps Bake and
    #     Join's cut at the foot, where the floor's lines meet the post, to the faces below the rails: a side face cut
    #     there is split corner to corner, and across a whole side that diagonal ran through the rail ends now on it
    #     (T-junctions). With no rails, or rails nailed on, the band lies on the foot and its faces go. Each corner is as
    #     far out as the taper puts it at its height, so a side stays flat.
    y0 = 1600
    sides, col, row = grid(m('MULTIPLY', P, 5.0), 4, (-1200, y0))
    i = m('FLOOR', m('DIVIDE', col, 5.0))
    st, sn = corner_signs(m('MODULO', m('MODULO', col, 5.0), 4.0))
    centre, t, n = frame(i, (-1000, y0 + 300))
    top_z = m('ADD', H, m('MULTIPLY', m('MULTIPLY', slant, st), 0.5))
    band_on = m('MULTIPLY', m('GREATER_THAN', rails, 0.5), m('SUBTRACT', 1.0, nailed))
    band_on = m('MULTIPLY', band_on, m('SUBTRACT', 1.0, gap_cramped))
    band_at = m('SUBTRACT', m('SUBTRACT', gap, m('MULTIPLY', thick, 0.5)), margin)
    # no band nearer the foot than the margin: its corners would sit on the foot's edges
    band_z = m('MULTIPLY', m('MULTIPLY', band_on, m('GREATER_THAN', band_at, margin)), band_at)
    apex = m('MULTIPLY', m('GREATER_THAN', row, 2.5), pointed)       # the point row of a pointed post
    z = pick(m('GREATER_THAN', row, 1.5), pick(apex, m('ADD', H, point), top_z, 'FLOAT', (-900, y0 - 450)),
             pick(m('GREATER_THAN', row, 0.5), band_z, 0.0, 'FLOAT', (-900, y0 - 550)), 'FLOAT', (-800, y0 - 300))
    reach = m('MULTIPLY', half_at(z), m('SUBTRACT', 1.0, apex))
    # a bar leans as one straight piece from its foot: the band takes its share of the lean
    lean_share = pick(m('GREATER_THAN', row, 1.5), 1.0, m('DIVIDE', z, H), 'FLOAT', (-600, y0 - 750))
    pos = add(centre, scaled(t, m('MULTIPLY', st, reach), (-600, y0)), scaled(n, m('MULTIPLY', sn, reach), (-600, y0 - 150)),
              up(z, (-600, y0 - 300)), scaled(bar_lean(i, t, n, (-850, y0 - 650)), lean_share, (-450, y0 - 650)),
              loc=(-400, y0))
    geo = setpos(sides, pos, (0, y0))
    geo, fcol = face_column(geo, col, (150, y0))
    parts.append(delete(geo, m('GREATER_THAN', m('MODULO', fcol, 5.0), 3.5), (450, y0)))

    # 4 · flat tops: one quad per post on the slanted top ring (none when pointed)
    y0 = 800
    tops, col, row = grid(m('MULTIPLY', P, 2.0), 2, (-1200, y0))
    i = m('FLOOR', m('DIVIDE', col, 2.0))
    centre, t, n = frame(i, (-1000, y0 + 300))
    st = m('SUBTRACT', m('MULTIPLY', m('MODULO', col, 2.0), 2.0), 1.0)
    sn = m('SUBTRACT', m('MULTIPLY', row, 2.0), 1.0)
    z = m('ADD', H, m('MULTIPLY', m('MULTIPLY', slant, st), 0.5))
    reach = half_at(z)
    pos = add(centre, scaled(t, m('MULTIPLY', st, reach), (-600, y0)), scaled(n, m('MULTIPLY', sn, reach), (-600, y0 - 150)),
              up(z, (-600, y0 - 300)), bar_lean(i, t, n, (-850, y0 - 650)), loc=(-400, y0))
    geo = setpos(tops, pos, (0, y0))
    geo, fcol = face_column(geo, col, (150, y0))
    parts.append(delete(geo, m('MAXIMUM', m('MODULO', fcol, 2.0), pointed), (450, y0)))

    # 5 · rails: per (post, rail) five columns round the rail's end ring and a row at each end, with two more
    #     between when the rails wobble.
    face_top = m('MULTIPLY', w, m('SUBTRACT', 1.0, taper))         # a post face's width at its narrowest (the top)
    # a face too narrow (or rails too close) to keep the margin: the rail ends just clear of it, as before
    cramped = m('MAXIMUM', m('LESS_THAN', m('SUBTRACT', face_top, m('MULTIPLY', margin, 2.0)), m('MULTIPLY', tile, 0.02)),
                gap_cramped)
    # a rail ending on a face fits inside it, its margin kept; one held clear of a narrow face need not, and stays
    # deeper than the T-junction distance (version 13: squeezed to 0.01 tile, its front and back edges met)
    depth_between = m('MINIMUM', m('MINIMUM', depth_in, m('MULTIPLY', face_top, 0.75)),
                      pick(cramped, depth_in, m('SUBTRACT', face_top, m('MULTIPLY', margin, 2.0))))
    depth_between = m('MAXIMUM', depth_between, m('MINIMUM', depth_in, m('MULTIPLY', tile, 0.03)))
    clearance = m('MULTIPLY', m('MAXIMUM', messy, cramped), clear)
    # beside leaning bars, a rail between them also keeps the lean (version 13: it kept only the clearance, and a bar
    # leaning its way came within the T-junction distance)
    clearance = m('ADD', clearance, m('MULTIPLY', messy, lean_room))

    def rail_z(k, tau):
        """Height above a post's foot of a rail corner: rail k, tau -1 under the rail, +1 over it."""
        return m('ADD', m('MULTIPLY', m('ADD', k, 1.0), gap), m('MULTIPLY', m('MULTIPLY', tau, thick), 0.5))

    def nailed_ring(p, k, sigma, tau, loc):
        """A corner of rail k's ring at post p when nailed on: on the post's land side, its back just clear of the
        post (sigma -1) and Depth in front (+1); past the post by Overhang at a run's open end. The ring is the
        same for the rail arriving and the rail leaving, so the run is one rail."""
        c = sample(centre_field, p, 'FLOAT_VECTOR', loc)
        a = sample(along, p, 'FLOAT_VECTOR', (loc[0], loc[1] - 150))
        s = sample(sideways_field, p, 'FLOAT_VECTOR', (loc[0], loc[1] - 300))
        e = sample(end_field, p, 'FLOAT', (loc[0], loc[1] - 450))
        across = sample(reach_across, p, 'FLOAT', (loc[0], loc[1] - 600))
        z = rail_z(k, tau)
        standoff = m('ADD', rail_standoff, m('MULTIPLY', half_w, m('SUBTRACT', across, 1.0)))
        depth = sample(depth_nailed, p, 'FLOAT', (loc[0], loc[1] - 750))
        out = m('ADD', standoff, m('MULTIPLY', depth, m('MULTIPLY', m('ADD', sigma, 1.0), 0.5)))
        out = m('MULTIPLY', out, other_side)                         # Rails Other Side: on the right of the posts
        return add(c, scaled(s, out, (loc[0] + 250, loc[1])), scaled(a, m('MULTIPLY', e, overhang), (loc[0] + 250, loc[1] - 150)),
                   up(z, (loc[0] + 250, loc[1] - 300)), loc=(loc[0] + 400, loc[1]))

    y0 = -600
    strip, col, row = grid(m('MULTIPLY', m('MULTIPLY', P, rails), 5.0), m('ADD', segs, 1.0), (-1200, y0))
    item = m('FLOOR', m('DIVIDE', col, 5.0))
    i = m('FLOOR', m('DIVIDE', item, per_post))
    k = m('MODULO', item, per_post)
    sg, sz = corner_signs(m('MODULO', m('MODULO', col, 5.0), 4.0))
    j = sample(nxt, i, 'INT', (-1000, y0 - 1200))
    z = rail_z(k, sz)
    # between the posts: each end ring clears the face of its post that looks most along the rail
    ci, ti, _ni = frame(i, (-1000, y0 + 300))
    cj, tj, _nj = frame(j, (-1000, y0 - 300))
    u = flat_unit(vec('SUBTRACT', cj, ci, loc=(-800, y0)), (-700, y0))
    u_xyz = b.sep(u, (-500, y0 - 200))
    ux, uy = u_xyz['X'], u_xyz['Y']

    def between_ring(cp, tp, outward, loc):
        t_xyz = b.sep(tp, loc)
        tx, ty = t_xyz['X'], t_xyz['Y']
        psi = m('ARCTAN2', ty, tx)
        quarter = math.pi / 2
        # which face, in quarter turns from the post's facing, wrapped to -2..2 (the same face as before wrapping)
        q = m('DIVIDE', m('SUBTRACT', m('ARCTAN2', uy, ux), psi), quarter)
        turns = m('ROUND', m('SUBTRACT', q, m('MULTIPLY', m('ROUND', m('DIVIDE', q, 4.0)), 4.0)))
        if outward < 0:
            # A rail arriving at a corner sharper than 45 degrees would end on the face the leaving rail starts on
            # (the post faces the run that leaves it): the two end rings lay on each other with opposite winding.
            # It takes the side face next to it instead (version 4).
            turns = m('MINIMUM', m('MAXIMUM', turns, -1.0), 1.0)
        angle = m('ADD', psi, m('MULTIPLY', turns, quarter))
        h = b.xyz(m('COSINE', angle), m('SINE', angle), 0.0, (loc[0] + 150, loc[1]))
        g = left_of(h, (loc[0] + 300, loc[1]))
        ring = add(cp, scaled(h, m('MULTIPLY', outward, m('ADD', half_at(z), clearance)),
                              (loc[0] + 450, loc[1])),
                   scaled(g, m('MULTIPLY', m('MULTIPLY', sg, depth_between), 0.5), (loc[0] + 450, loc[1] - 150)),
                   up(z, (loc[0] + 450, loc[1] - 300)), loc=(loc[0] + 600, loc[1]))
        return ring, h

    start_between, h_start = between_ring(ci, ti, 1.0, (-300, y0 + 300))
    end_between, h_end = between_ring(cj, tj, -1.0, (-300, y0 - 300))
    start = pick(nailed, nailed_ring(i, k, sg, sz, (-300, y0 + 900)), start_between, 'VECTOR', (500, y0 + 300))
    end = pick(nailed, nailed_ring(j, k, sg, sz, (-300, y0 - 900)), end_between, 'VECTOR', (500, y0 - 300))
    f = m('DIVIDE', row, segs)
    pos = lerp(start, end, f, (700, y0))
    # (version 14) a rail between posts leaves each end ring's face outwards, by LEAST per bend; one that did not ran
    # backwards, inside out, or into its post (across a hairpin's tip: between two bars as near as their stand-offs,
    # or arriving at a side of a post that Offset pushed along the crossing): it is left out, all of it (Field Min &
    # Max over the rail's columns). Nailed rails keep their room in 2d.
    rail_d = vec('SUBTRACT', end, start, loc=(600, y0 - 1200))
    ahead = m('MINIMUM', vec('DOT_PRODUCT', rail_d, h_start, loc=(700, y0 - 1200)),
              vec('DOT_PRODUCT', rail_d, h_end, loc=(700, y0 - 1350)))
    backwards = m('LESS_THAN', ahead, m('MULTIPLY', m('MULTIPLY', tile, LEAST), segs))
    whole_rail = b.node('GeometryNodeFieldMinAndMax', (900, y0 - 1200), data_type='FLOAT', domain='POINT')
    b.feed(whole_rail.inputs['Group ID'], item)
    on_points = b.node('GeometryNodeFieldOnDomain', (1050, y0 - 1200), data_type='FLOAT', domain='POINT')
    b.feed(on_points.inputs['Value'], whole_rail.outputs['Max'])
    rail_backwards = pick(nailed, 0.0, on_points.outputs['Value'], 'FLOAT', (1200, y0 - 1200))
    # wobble: the bends between the ends move as a whole ring, up / down and sideways
    inner = m('MULTIPLY', m('GREATER_THAN', row, 0.5), m('LESS_THAN', row, m('SUBTRACT', segs, 0.5)))
    rand = b.node('FunctionNodeRandomValue', (700, y0 - 300), data_type='FLOAT_VECTOR')
    rand.inputs['Min'].default_value = (-1.0, -1.0, -1.0)
    rand.inputs['Max'].default_value = (1.0, 1.0, 1.0)
    b.feed(rand.inputs['ID'], m('ADD', m('MULTIPLY', item, 8.0), row))
    b.feed(rand.inputs['Seed'], gi['Seed'])
    r_xyz = b.sep(rand.outputs['Value'], (850, y0 - 300))
    rx, ry = r_xyz['X'], r_xyz['Y']
    # up and down by at most half the gap between neighbouring rails (less the audit's margin), so they never cross
    wobble_up = m('MINIMUM', wobble, m('MAXIMUM', m('SUBTRACT', m('MULTIPLY', m('SUBTRACT', gap, thick), 0.5), margin), 0.0))
    # sideways either way between the posts; a nailed rail only away from them (version 13: a bend over a post, past
    # an open end's long overhang, moved into the post)
    side = pick(nailed, m('MULTIPLY', m('ABSOLUTE', ry), other_side), ry, 'FLOAT', (950, y0 - 600))
    # (version 14) a bend leans less on a thin rail: leaning, a rail is thinner across than its depth (or thickness) by
    # the cosine of the lean, and a thin rail with a big wobble on a short run came within the T-junction distance of
    # its own far edges. Beside an inside corner a nailed rail's bend (which leans away from the posts, into the
    # corner) also leans no more than BEND, so the two rails meeting on its mitre miss each other; elsewhere, and
    # leaning the other way, nothing meets it and BEND does not hold it. The run is the rail's, from post face to post
    # face (a nailed rail's shorter edge along it); each bend moves by up to half the lean times its share of the run.
    wy = y0 - 1500
    i_depth = sample(depth_nailed, i, 'FLOAT', (700, wy - 450))       # the nailed rails' depth on this run
    per_bend = sample(per_bend_p, i, 'FLOAT', (1100, wy))

    def lean_for(size, most=None, used=None):
        lean = m('SQRT', m('MAXIMUM', m('SUBTRACT', m('POWER', m('DIVIDE', size, m('MULTIPLY', tile, LEAST)), 2.0),
                                                1.0), 0.0))
        if used is not None:
            lean = m('MAXIMUM', m('SUBTRACT', lean, used), 0.0)
        return m('MULTIPLY', m('MULTIPLY', per_bend, lean if most is None else m('MINIMUM', lean, most)), 0.5)
    # the post a bend is beside (the first bend's is the rail's first post, the others' its last), and whether the
    # bend leans towards the inside of the turn there
    beside = pick(m('LESS_THAN', row, 1.5), sample(turn_way, i, 'FLOAT', (1000, wy - 900)),
                  sample(turn_way, j, 'FLOAT', (1000, wy - 1000)), 'FLOAT', (1100, wy - 900))
    inward = m('GREATER_THAN', m('MULTIPLY', side, beside), 1e-6)
    rail_depth = pick(nailed, i_depth, depth_between, 'FLOAT', (1100, wy - 150))
    side_amp = m('MINIMUM', m('MULTIPLY', wobble, 0.5),
                 pick(m('MULTIPLY', nailed, inward), lean_for(rail_depth, BEND), lean_for(rail_depth), 'FLOAT',
                      (1200, wy - 150)))
    up_amp = m('MINIMUM', wobble_up, lean_for(thick, used=sample(span_tan, i, 'FLOAT', (1200, wy - 1050))))
    # between posts, by a post where the run turns more than 45 degrees, the two rails end on neighbouring faces of
    # it, and a bend beside it leaning towards the other rail (into the turn) ran into that one: such a bend stays
    # within the post's width; one leaning out of the turn is not held. (Nailed rails meet on their mitre, above.)
    by_turn = pick(m('LESS_THAN', row, 1.5), sample(sharp, i, 'FLOAT', (1000, wy - 600)),
                   sample(sharp, j, 'FLOAT', (1000, wy - 750)), 'FLOAT', (1100, wy - 600))
    corner_amp = m('MAXIMUM', m('SUBTRACT', m('MULTIPLY', m('SUBTRACT', face_top, depth_between), 0.5), margin), 0.0)
    side_amp = pick(m('GREATER_THAN', m('MULTIPLY', m('MULTIPLY', by_turn, inward), m('SUBTRACT', 1.0, nailed)), 0.5),
                    m('MINIMUM', side_amp, corner_amp), side_amp, 'FLOAT', (1200, wy - 600))
    nudge = add(up(m('MULTIPLY', rx, up_amp), (950, y0 - 300)),
                scaled(left_of(u, (950, y0 - 450)), m('MULTIPLY', side, side_amp), (1050, y0 - 450)),
                loc=(1150, y0 - 300))
    pos = add(pos, scaled(nudge, inner, (1250, y0 - 300)), loc=(1350, y0))
    # (version 15) the position and whether the rail runs backwards captured together: both read the rail's end rings,
    # worked out once for the two (the test ran them all again inside its Field Min & Max)
    rail_cap = b.node('GeometryNodeCaptureAttribute', (1400, y0 + 150), domain='POINT')
    rail_cap.capture_items.new('VECTOR', 'Position')
    rail_cap.capture_items.new('FLOAT', 'Backwards')
    b.feed(rail_cap.inputs['Geometry'], strip)
    b.feed(rail_cap.inputs['Position'], pos)
    b.feed(rail_cap.inputs['Backwards'], pick(nailed, 0.0, backwards, 'FLOAT', (1300, y0 - 1350)))
    b.feed(whole_rail.inputs['Value'], rail_cap.outputs['Backwards'])
    geo = setpos(rail_cap.outputs['Geometry'], rail_cap.outputs['Position'], (1500, y0))
    geo, fcol = face_column(geo, col, (1650, y0))
    # a face belongs to the rail of the post its first column is in: no rail leaves a run's last post
    face_i = m('FLOOR', m('DIVIDE', m('FLOOR', m('DIVIDE', fcol, 5.0)), per_post))
    # (no rail leaves a run's last post, a span too steep for its rails, or a run with no room for nailed rails)
    span_off = m('MAXIMUM', m('MAXIMUM', m('SUBTRACT', 1.0, has_next), too_steep), no_room)
    face_on = m('SUBTRACT', 1.0, sample(span_off, face_i, 'FLOAT', (1800, y0 - 450)))
    drop = m('MAXIMUM', m('GREATER_THAN', m('MODULO', fcol, 5.0), 3.5), m('SUBTRACT', 1.0, face_on))
    drop = m('MAXIMUM', drop, m('GREATER_THAN', rail_backwards, 0.5))
    geo = delete(geo, drop, (1950, y0))
    # mirrored to the other side, a nailed rail's ring runs the other way round: turn its faces back out
    parts.append(flip(geo, m('MULTIPLY', nailed, mirrored), (2050, y0)))

    # 6 · nailed rails' end caps: a quad on the ring past each open end; the grid faces along the post's facing,
    #     so the cap at a run's first post is turned to face back
    y0 = -2400
    caps, col, row = grid(m('MULTIPLY', m('MULTIPLY', P, rails), 2.0), 2, (-1200, y0))
    item = m('FLOOR', m('DIVIDE', col, 2.0))
    p = m('FLOOR', m('DIVIDE', item, per_post))
    k = m('MODULO', item, per_post)
    sigma = m('SUBTRACT', m('MULTIPLY', m('MODULO', col, 2.0), 2.0), 1.0)
    tau = m('SUBTRACT', m('MULTIPLY', row, 2.0), 1.0)
    geo = setpos(caps, nailed_ring(p, k, sigma, tau, (-800, y0)), (0, y0))
    geo, fcol = face_column(geo, col, (150, y0))
    face_p = m('FLOOR', m('DIVIDE', m('FLOOR', m('DIVIDE', fcol, 2.0)), per_post))
    face_end = sample(end_field, face_p, 'FLOAT', (300, y0 - 300))
    keep = m('MULTIPLY', nailed, m('GREATER_THAN', m('ABSOLUTE', face_end), 0.5))
    # no cap on a rail that is not there: the end's span too steep for its rails (version 14)
    bare = pick(m('LESS_THAN', end_field, -0.5), too_steep, at_index(too_steep, prv, 'FLOAT', (150, y0 - 450)), 'FLOAT',
                (250, y0 - 450))
    keep = m('MULTIPLY', keep, m('SUBTRACT', 1.0, sample(m('MAXIMUM', bare, no_room), face_p, 'FLOAT', (350, y0 - 450))))
    drop = m('MAXIMUM', m('MODULO', fcol, 2.0), m('SUBTRACT', 1.0, keep))
    geo = delete(geo, drop, (450, y0))
    parts.append(flip(geo, m('GREATER_THAN', m('ABSOLUTE', m('SUBTRACT', m('LESS_THAN', face_end, -0.5), mirrored)), 0.5),
                      (600, y0)))

    joined = b.node('GeometryNodeJoinGeometry', (2100, 0))
    for part in parts:
        b.feed(joined.inputs['Geometry'], part)
    merge = b.node('GeometryNodeMergeByDistance', (2250, 0))
    b.feed(merge.inputs['Geometry'], joined.outputs['Geometry'])
    b.feed(merge.inputs['Distance'], m('MULTIPLY', tile, 1e-5))
    # the collapsed third row of a flat-topped post has no area: drop it
    area = b.node('GeometryNodeInputMeshFaceArea', (2250, -300)).outputs['Area']
    geometry = delete(merge.outputs['Geometry'], m('LESS_THAN', area, m('MULTIPLY', m('MULTIPLY', tile, tile), 1e-8)), (2400, 0))

    # 7 · roles, world-projected tile UVs, Tint, material (as the Battlement)
    normal = b.sep(b.node('GeometryNodeInputNormal', (2400, -400)).outputs['Normal'], (2500, -400))
    upward = m('GREATER_THAN', normal['Z'], 0.7)
    role_value = pick(upward, gi['Top Role'], gi['Side Role'], 'INT', (2600, -500))
    role = b.node('GeometryNodeStoreNamedAttribute', (2700, 200), data_type='INT', domain='FACE')
    role.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(role.inputs['Geometry'], geometry)
    b.feed(role.inputs['Value'], role_value)
    pos = b.sep(b.node('GeometryNodeInputPosition', (2400, -700)).outputs['Position'], (2500, -700))
    yz = m('GREATER_THAN', m('ABSOLUTE', normal['X']), m('ABSOLUTE', normal['Y']))
    u_side = pick(yz, pos['Y'], pos['X'], 'FLOAT', (2600, -750))
    u_tex = pick(upward, pos['X'], u_side, 'FLOAT', (2700, -750))
    v_tex = pick(upward, pos['Y'], pos['Z'], 'FLOAT', (2700, -900))
    uv = b.node('GeometryNodeStoreNamedAttribute', (2850, 200), data_type='FLOAT2', domain='CORNER')
    uv.inputs['Name'].default_value = 'UVMap'
    b.feed(uv.inputs['Geometry'], role.outputs['Geometry'])
    b.feed(uv.inputs['Value'], b.xyz(m('DIVIDE', u_tex, tile), m('DIVIDE', v_tex, tile), 0.0, (2800, -900)))
    shade = pick(upward, 1.0, gi['Shade Sides'], 'FLOAT', (2700, -1100))
    grey = b.node('FunctionNodeCombineColor', (2800, -1100))
    for channel in ('Red', 'Green', 'Blue'):
        b.feed(grey.inputs[channel], shade)
    grey.inputs['Alpha'].default_value = 1.0
    tint = b.node('ShaderNodeMix', (2900, -1100), data_type='RGBA', blend_type='MULTIPLY')
    tint.inputs['Factor'].default_value = 1.0
    b.feed(tint.inputs['A'], gi['Tint'])
    b.feed(tint.inputs['B'], grey.outputs['Color'])
    store = b.node('GeometryNodeStoreNamedAttribute', (3000, 0), data_type='FLOAT_COLOR', domain='CORNER')
    store.inputs['Name'].default_value = 'Tint'
    b.feed(store.inputs['Geometry'], uv.outputs['Geometry'])
    b.feed(store.inputs['Value'], tint.outputs['Result'])
    mat = b.node('GeometryNodeSetMaterial', (3100, -150))
    b.feed(mat.inputs['Geometry'], store.outputs['Geometry'])
    b.feed(mat.inputs['Material'], gi['Material'])
    flat = b.node('GeometryNodeSetShadeSmooth', (3250, -300))
    b.feed(flat.inputs['Geometry'], mat.outputs['Geometry'])
    b.feed(flat.inputs['Shade Smooth'], False)

    # (version 14) the modifier says when nailed rails were held: a run's corner too tight for Rail Depth (the
    # shallowest depth kept, in tiles), or for any rail at all
    def over_posts(field, out, loc):
        n = b.node('GeometryNodeAttributeStatistic', loc, data_type='FLOAT', domain='POINT')
        b.feed(n.inputs['Geometry'], posts)
        b.feed(n.inputs['Attribute'], field)
        return n.outputs[out]
    asked = m('MULTIPLY', nailed, m('GREATER_THAN', rails, 0.5))
    kept_depth = over_posts(pick(m('GREATER_THAN', no_room, 0.5), 1e9, depth_nailed, 'FLOAT', (3100, -1500)), 'Min',
                            (3200, -1500))
    held = pick(asked, m('MULTIPLY', m('LESS_THAN', kept_depth, m('MULTIPLY', depth_in, 0.9999)),
                         m('LESS_THAN', kept_depth, 1e8)), 0.0, 'FLOAT', (3350, -1500))
    held_text = b.node('FunctionNodeValueToString', (3200, -1650), data_type='FLOAT')
    b.feed(held_text.inputs['Value'], m('DIVIDE', kept_depth, tile))
    held_text.inputs['Decimals'].default_value = 2
    message = b.node('GeometryNodeStringJoin', (3350, -1650))
    message.inputs['Delimiter'].default_value = ''
    # (a multi-input socket lists its links last first)
    for k_, part in enumerate(reversed(('Nailed rails held to ', held_text.outputs['String'],
                                        ' tile deep on a run: a corner there is too tight for their Rail Depth'))):
        if isinstance(part, str):
            text = b.node('FunctionNodeInputString', (3200, -1800 - 100 * k_))
            text.string = part
            part = text.outputs['String']
        b.feed(message.inputs['Strings'], part)
    held_warn = b.node('GeometryNodeWarning', (3500, -1500), warning_type='INFO')
    b.feed(held_warn.inputs['Show'], held)
    b.feed(held_warn.inputs['Message'], message.outputs['String'])
    left_warn = b.node('GeometryNodeWarning', (3500, -1800), warning_type='INFO')
    b.feed(left_warn.inputs['Show'], pick(asked, m('GREATER_THAN', over_posts(no_room, 'Max', (3200, -2000)), 0.5), 0.0,
                                          'FLOAT', (3350, -2000)))
    left_warn.inputs['Message'].default_value = ('Nailed rails left out of a run: a corner there is too tight for any '
                                                 'rail (the posts and their stand-off fill it)')
    shown = flat.outputs['Geometry']
    for k_, warn in enumerate((held_warn, left_warn)):
        sw = b.node('GeometryNodeSwitch', (3650 + 150 * k_, -300), input_type='GEOMETRY')   # checked only if used
        b.feed(sw.inputs['Switch'], warn.outputs['Show'])
        b.feed(sw.inputs['True'], shown)
        b.feed(sw.inputs['False'], shown)
        shown = sw.outputs['Output']
    b.feed(go.inputs['Geometry'], shown)


def apply_to_curve(context, curve, tile=None, **values):
    """Put the Fence on an existing guide curve (the add and from-edges/faces operators)."""
    from . import live_curves
    mod = live_curves.attach_live_group(context, curve, make_group(), GROUP, ASSET_ID, KIND, tile, values)
    return live_curves.finish_live_curve(context, curve, mod)


def _fill_style(props):
    for key, value in STYLES.get(props.style, {}).items():
        setattr(props, key, value)


class _FenceValues:
    """The style and values the operators share."""
    style: EnumProperty(name='Style', items=STYLE_ITEMS, default='POST_RAIL',
                        update=lambda self, c: _fill_style(self))
    height: FloatProperty(name='Height (tiles)', default=1.0, min=0.1, max=10.0,
                          description='Ground to the top of a post (a point adds Point Height above this)')
    spacing: FloatProperty(name='Post Spacing (tiles)', default=2.0, min=0.25, max=20.0,
                           description='About this far apart; every corner gets a post and each run between corners '
                                       'is divided evenly, never so finely that posts touch')
    post: FloatProperty(name='Post Width (tiles)', default=0.25, min=0.05, max=2.0,
                        description='Square posts, measured at the foot')
    taper: FloatProperty(name='Post Taper', default=0.0, min=0.0, max=0.8,
                         description='How much narrower a post is at its top')
    slant: FloatProperty(name='Top Slant (tiles)', default=0.0, min=-2.0, max=2.0,
                         description='Cut the post tops at an angle')
    pointed: BoolProperty(name='Pointed Tops', default=False,
                          description='Four triangles to a point instead of a flat top: stakes and pickets')
    point: FloatProperty(name='Point Height (tiles)', default=0.25, min=0.01, max=4.0,
                         description='How far the point stands above Height')
    rails: IntProperty(name='Rails', default=2, min=0, max=MAX_RAILS,
                       description='Rails along the fence, spaced evenly up the posts with the top one just under the '
                                   'top. 0: posts only')
    rail: FloatProperty(name='Rail Thickness (tiles)', default=0.125, min=0.01, max=2.0,
                        description='Top to bottom of each rail (kept small enough that rails never touch)')
    depth: FloatProperty(name='Rail Depth (tiles)', default=0.125, min=0.01, max=2.0,
                         description='Front to back of each rail. Between posts it is kept to three quarters of the '
                                     'post width')
    nailed: BoolProperty(name='Nailed On', default=False,
                         description="Rails on the posts' land side, past the end posts, instead of between them")
    overhang: FloatProperty(name='Overhang (tiles)', default=0.25, min=0.05, max=4.0,
                            description='Nailed On: how far the rails run past the outer face of the end posts')
    wobble: FloatProperty(name='Wobble (tiles)', default=0.0, min=0.0, max=1.0,
                          description='Bend each rail in three by up to this much: a hand-made fence')
    grate: BoolProperty(name='Grate Bars', default=False,
                        description='Use closely spaced uprights in place of the fence posts')
    bar_spacing: FloatProperty(name='Bar Spacing (tiles)', default=0.5, min=0.15, max=4.0,
                               description='About this far between grate uprights; corners still get an upright')
    bar_width: FloatProperty(name='Bar Width (tiles)', default=0.125, min=0.03, max=1.0,
                             description='Square width of each grate upright')
    messiness: FloatProperty(name='Bar Messiness (tiles)', default=0.0, min=0.0, max=0.5,
                             description='Seeded sideways lean at the tops of the uprights')

    def _style_without_dialog(self):
        """A style chosen by a script or a menu button, with no value set, fills its values."""
        if self.style in STYLES and self.properties.is_property_set('style') and not any(
                self.properties.is_property_set(key) for key in STYLES[self.style]):
            _fill_style(self)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'style')
        col = lay.column(align=True)
        for name in ('height', 'spacing', 'post', 'grate', 'bar_spacing', 'bar_width', 'messiness',
                     'taper', 'slant', 'pointed', 'point', 'rails', 'rail', 'depth', 'nailed', 'overhang', 'wobble'):
            row = col.row(align=True)
            row.prop(self, name)
            if name in {'spacing', 'post'}:
                row.enabled = not self.grate
            elif name in {'bar_spacing', 'bar_width', 'messiness'}:
                row.enabled = self.grate
            elif name == 'point':
                row.enabled = self.pointed
            elif name in {'rail', 'depth', 'nailed', 'wobble'}:
                row.enabled = self.rails > 0
            elif name == 'overhang':
                row.enabled = self.rails > 0 and self.nailed

    def values(self):
        return {SOCKET_OF[key]: getattr(self, key) for key in SOCKET_OF}


class PS1_OT_live_fence_add(_FenceValues, bpy.types.Operator):
    """Add a live fence: square posts and rails along a guide, standing at the guide's height. Tab edits the
guide (G moves points, E extends it); every corner gets a post. In Edit Mode it starts on the selected faces"""
    bl_idname = 'ps1.live_fence_add'
    bl_label = 'Add Live Fence'
    bl_options = {'REGISTER', 'UNDO'}

    length: FloatProperty(name='Length (tiles)', default=8.0, min=0.5, max=200.0,
                          description='Length of the straight guide it starts with, along +X from the 3D cursor (or '
                                      'the selected faces); E extends it')

    def draw(self, context):
        self.layout.prop(self, 'length')
        _FenceValues.draw(self, context)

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
        self._style_without_dialog()
        location, tile = _anchor(context)
        if location is None:
            self.report({'WARNING'}, 'No faces are selected. Select the faces to start on (Face Select, 3), or Tab to '
                                    'Object Mode to add it at the 3D cursor')
            return {'CANCELLED'}
        if context.mode == 'EDIT_MESH':
            bpy.ops.object.mode_set(mode='OBJECT')
        t = tile or api.tile_size(context)
        cu = bpy.data.curves.new('Fence Guide', 'CURVE')
        cu.dimensions = '3D'
        sp = cu.splines.new('BEZIER')
        sp.bezier_points.add(1)
        span = self.length * t
        for pt, co in zip(sp.bezier_points, (Vector((0.0, 0.0, 0.0)), Vector((span, 0.0, 0.0)))):
            pt.handle_left_type = pt.handle_right_type = 'VECTOR'
            pt.co = co
            pt.handle_left = co - Vector((span / 3, 0.0, 0.0))
            pt.handle_right = co + Vector((span / 3, 0.0, 0.0))
        ob = bpy.data.objects.new('Fence', cu)
        api._link(context, ob)
        ob.location = location
        apply_to_curve(context, ob, tile=t, **self.values())
        upright = 'bar' if self.grate else 'post'
        apart = self.bar_spacing if self.grate else self.spacing
        self.report({'INFO'}, f'Fence: {self.length:g} tiles, {self.height:g} high, a {upright} about every '
                              f'{apart:g}. Tab edits the guide; E extends it')
        return {'FINISHED'}


def corners(points, cyclic, limit=0.9999):
    """The points of a traced edge chain where it turns (in plan or in height); the straight-through points of a
    mesh outline (one per tile) are left out, so Post Spacing, not the mesh's edges, decides where posts go between
    corners. Every point of a guide drawn by hand stays a post."""
    n = len(points)
    if n < 3:
        return list(points)
    keep = []
    for i, p in enumerate(points):
        if not cyclic and i in (0, n - 1):
            keep.append(p)
            continue
        a, c = points[i - 1], points[(i + 1) % n]
        d_in, d_out = p - a, c - p
        if d_in.length < 1e-9 or d_out.length < 1e-9:
            continue
        if d_in.normalized().dot(d_out.normalized()) < limit:
            keep.append(p)
    return keep if len(keep) >= (3 if cyclic else 2) else list(points)


def plan_width(points):
    """Minimum width of the XY convex hull, independent of outline rotation."""
    xy = sorted(set((float(p.x), float(p.y)) for p in points))
    if len(xy) < 3:
        return 0.0

    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def half(seq):
        hull = []
        for p in seq:
            while len(hull) >= 2 and cross(hull[-2], hull[-1], p) <= 0.0:
                hull.pop()
            hull.append(p)
        return hull

    hull = half(xy)[:-1] + half(reversed(xy))[:-1]
    if len(hull) < 3:
        return 0.0
    widths = []
    for a, b in zip(hull, hull[1:] + hull[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        projections = [(-dy * (p[0] - a[0]) + dx * (p[1] - a[1])) / length for p in hull]
        widths.append(max(projections) - min(projections))
    return min(widths)


def too_small(chains, tile, values):
    """Split `chains` [(world points, cyclic)] into the ones a fence fits and the closed outlines too small for one:
    narrower in plan than two posts and a gap (a fence round a scrap of a face, or a hole that small, would put its
    posts in each other and in the next outline's)."""
    post = values.get('Bar Width (tiles)' if values.get('Grate Bars') else 'Post Width (tiles)', 0.25) * tile
    least = post * 2.0 + max(post * 0.25, tile * 0.03)
    kept, small = [], 0
    for points, cyclic in chains:
        if cyclic and len(points) >= 3:
            narrowest = plan_width(points)
            if narrowest < least:
                small += 1
                continue
        kept.append((points, cyclic))
    return kept, small


def straighten_jogs(points, cyclic, jog, straight=None):
    """`points` with the small jogs taken out. Where a segment is shorter than `jog` (a post and a gap), its two
    points go when both lie within `jog` of the line from the point before to the point after them (a notch's back
    wall) and the walls either side are short too; failing that, one point between two short segments goes when it lies
    within `jog` of the line between its neighbours, or any point lying on that line already. The removal that leaves the least turning at the ends of its new segment goes first (a notch's back
    wall rather than its side, which would cut the corner beside it), until none is left. A notch a quarter tile deep in a floor's outline, or a scrap of a
    step, put a post at each of its corners, in each other; the fence now runs straight past it. The ends of an open
    run stay; an outline keeps three points."""
    pts = list(points)
    least = 3 if cyclic else 2
    straight = jog * 0.05 if straight is None else straight

    def off_line(a, c, ps):
        d = c - a
        worst = 0.0
        for p in ps:
            if d.length < 1e-9:
                dev = (p - a).length
            else:
                k = max(0.0, min(1.0, (p - a).dot(d) / d.length_squared))
                dev = (a + d * k - p).length
            worst = max(worst, dev)
        return worst

    def turn(u, v):
        if u.length < 1e-9 or v.length < 1e-9:
            return 0.0
        return math.acos(max(-1.0, min(1.0, u.normalized().dot(v.normalized()))))

    def turning(a, c, n, before, after):
        # the turns the new segment a-c leaves at a (from the segment before it) and at c (into the one after it)
        t = 0.0
        if before is not None:
            t += turn(a - pts[before], c - a)
        if after is not None:
            t += turn(c - a, pts[after] - c)
        return t

    while len(pts) > least:
        n = len(pts)
        fixed = set() if cyclic else {0, n - 1}
        pairs, singles = [], []

        def side(m):
            return m % n if cyclic or 0 <= m < n else None

        def short(m):                      # the segment from point m to the next is a jog's
            return (pts[(m + 1) % n] - pts[m % n]).length < jog

        for i in range(n if cyclic else n - 1):
            k = (i + 1) % n
            if not short(i):
                continue
            # a notch's back wall: its two points go when the walls either side are short too (a long side with one
            # short segment at its end is a corner, not a jog: taking it off turned the side into a diagonal)
            if n - 2 >= least and i not in fixed and k not in fixed and short(i - 1) and short(k):
                a, c = pts[i - 1], pts[(k + 1) % n]
                dev = off_line(a, c, (pts[i], pts[k]))
                if dev < jog:
                    pairs.append((turning(a, c, n, side(i - 2), side(k + 2)) + dev, (i, k)))
            for m in (i, k):
                if m not in fixed:
                    a, c = pts[m - 1], pts[(m + 1) % n]
                    dev = off_line(a, c, (pts[m],))
                    # one point goes between two short segments, or anywhere it lies on the line already
                    if (dev < jog and short(m - 1) and short(m)) or dev < straight:
                        singles.append((turning(a, c, n, side(m - 2), side(m + 2)) + dev, (m,)))
        pick = min(pairs) if pairs else min(singles) if singles else None
        if pick is None:
            break
        for m in sorted(pick[1], reverse=True):
            del pts[m]
    return corners(pts, cyclic) if len(pts) < len(points) else pts   # a straightened notch leaves points in a line


def tidy_chains(chains, tile, values):
    """(chains to fence, outlines too small, runs too short, chains with jogs straightened): open runs shorter than a
    post and a gap are left out (a scrap of an edge between two upright edges, an eighth of a tile long, stood two
    posts in each other), small jogs are straightened (straighten_jogs), then too_small leaves out the outlines too
    narrow for a fence."""
    post = values.get('Bar Width (tiles)' if values.get('Grate Bars') else 'Post Width (tiles)', 0.25) * tile
    jog = post + max(post * 0.25, tile * 0.03)
    out, short, straightened = [], 0, 0
    for points, cyclic in chains:
        if not cyclic:
            length = sum((b - a).length for a, b in zip(points, points[1:]))
            if length < jog:
                short += 1
                continue
        turns = corners(points, cyclic)            # the outline's own corners: a mesh edge's in-between points
        tidy = straighten_jogs(turns, cyclic, jog)  # would make short segments next to every real corner
        if len(tidy) < len(turns):
            straightened += 1
        out.append((tidy, cyclic))
    kept, small = too_small(out, tile, values)
    return kept, small, short, straightened


def _say_tidied(op, small, short, straightened, outlines_hint=''):
    if small:
        op.report({'WARNING'}, f'{small} outline{"s" if small != 1 else ""} too small for a fence left out{outlines_hint}')
    if short:
        op.report({'WARNING'}, f'{short} run{"s" if short != 1 else ""} shorter than a post left out')
    if straightened:
        op.report({'INFO'}, f'Small jogs (under a post wide) straightened in {straightened} '
                            f'run{"s" if straightened != 1 else ""}')


def build_on_chains(context, src, chains, tile, values, name, inset=True):
    """One live fence on `chains` [(world points, cyclic)] of `src`, posts inset by half a post to the left of each
    chain (the land), or centred on it when not `inset`, attached to `src` for Bake and Join. Object Mode on return;
    the fence is active."""
    from .build_session import BuildSession
    from .live_from_edges import ATTACH
    api = core()
    chains = [(corners(points, cyclic), cyclic) for points, cyclic in chains]
    with BuildSession(context) as session:
        data = bpy.data.curves.new(src.name + ' ' + name + ' Guide', 'CURVE')
        data.dimensions = '3D'
        origin = chains[0][0][0].copy()
        for points, cyclic in chains:
            spline = data.splines.new('BEZIER')
            spline.bezier_points.add(len(points) - 1)
            spline.use_cyclic_u = cyclic
            for pt, co in zip(spline.bezier_points, points):
                pt.co = co - origin
                pt.handle_left_type = pt.handle_right_type = 'VECTOR'
        ob = bpy.data.objects.new(src.name + ' ' + name, data)
        for coll in src.users_collection:
            coll.objects.link(ob)
        if not ob.users_collection:
            api._link(context, ob)
        ob.location = origin
        for o in context.selected_objects:
            o.select_set(False)
        api._activate(context, ob)
        values = dict(values)
        # half an upright in, so its outer face is flush with the edge: a grate's bars are Bar Width wide (half a Post
        # Width put them inland, and a wide Post Width far inland, where the corners crowded and nailed rails folded)
        width = values.get('Bar Width (tiles)', 0.125) if values.get('Grate Bars') else values['Post Width (tiles)']
        values['Offset (tiles)'] = width * 0.5 if inset else 0.0
        apply_to_curve(context, ob, tile=tile, **values)
        ob[ATTACH] = src
        ob['ps1_piece_tile'] = tile
        ob.update_tag(refresh={'DATA'})
        session.commit()
    return ob


class PS1_OT_fence_from_edges(_FenceValues, bpy.types.Operator):
    """Start a live fence along the selected edges: posts stand on the land with their outer faces flush with the
edge, a post at every corner and both ends. Several runs make one fence. Bake and Join stands the posts on a
level floor"""
    bl_idname = 'ps1.fence_from_edges'
    bl_label = 'Fence from Edges'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode == 'EDIT_MESH':
            return True
        cls.poll_message_set('Works in Edit Mode: select the level mesh, press Tab, then select the edges to run along (Edge Select, 2)')
        return False

    def execute(self, context):
        from .spline_shapes import selected_edge_chains
        from . import edit_common as E
        self._style_without_dialog()
        src = context.edit_object
        try:
            standing = []
            chains = selected_edge_chains(context, leave_upright=True, left_out=standing)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        chains = [(points, cyclic) for points, cyclic in chains if len(points) >= 2]
        if not chains:
            self.report({'WARNING'}, 'No edges are selected. Select the edges to run along (Edge Select, 2)')
            return {'CANCELLED'}
        t = E.tile_of(context, src)
        chains, small, short, straightened = tidy_chains(chains, t, self.values())
        if not chains:
            self.report({'WARNING'}, 'The selected edges only make runs or outlines too small for a fence (shorter '
                                    'than a post, or narrower than two posts and a gap). Select longer runs, or make '
                                    'the posts thinner')
            return {'CANCELLED'}
        bpy.ops.object.mode_set(mode='OBJECT')
        ob = build_on_chains(context, src, chains, t, self.values(), 'Fence')
        _say_tidied(self, small, short, straightened)
        runs = f'{len(chains)} runs' if len(chains) > 1 else '1 run'
        self.report({'INFO'}, f'{ob.name}: {runs}, {self.height:g} tiles high. Tab edits the guide; Bake and Join '
                              f'stands it on {src.name}')
        if standing:
            self.report({'WARNING'}, f'{sum(standing)} upright edges left out (the side of a wall or of an opening): a fence runs along level or sloping edges')
        _say_faults(self, context, ob)
        return {'FINISHED'}


def _say_faults(op, context, ob):
    """Try one smaller detail on the newly created fence. Keep it only if the entire preview passes."""
    from . import live_node_assets, mesh_workshop
    from .live_from_edges import _get, _set
    note = mesh_workshop.piece_note(context, ob, 'fence')
    if not note:
        return
    mod = live_node_assets.modifier(ob)
    if mod is not None and not mesh_workshop.piece_is_empty(context, ob):
        candidates = ['slant', 'taper']
        if op.rails:
            candidates.extend(('wobble', 'depth'))
        if op.grate:
            candidates.append('bar_width')
        for key in candidates:
            name = SOCKET_OF[key]
            original = _get(mod, name)
            limit = .125 if key in {'depth', 'bar_width'} else 0.0
            if original is None or abs(original) <= limit:
                continue
            # A grate started at a rim stays flush as its bars narrow. A centreline
            # start has no offset and should stay centred.
            offset = _get(mod, 'Offset (tiles)') if key == 'bar_width' else 0
            for value in dict.fromkeys((max(abs(original) / 2, limit), limit)):
                value = math.copysign(value, original)
                keep = False
                try:
                    _set(mod, name, value)
                    if offset:
                        _set(mod, 'Offset (tiles)', .5 * value)
                    ob.update_tag()
                    keep = not mesh_workshop.piece_note(context, ob, 'fence')
                finally:
                    if not keep:
                        _set(mod, name, original)
                        if offset:
                            _set(mod, 'Offset (tiles)', offset)
                        ob.update_tag()
                if keep:
                    op.report({'WARNING'}, f'{name} reduced from {original:.3g} to {value:.3g} to keep the fence '
                                           'free of mesh faults. Adjust the live value in Start Here.')
                    return
    op.report({'WARNING'}, note)


RUN_ITEMS = [
    ('AUTO', 'Automatic', 'Along the middle when the faces make a row one face wide (it may bend), round the outline '
                          'otherwise'),
    ('AROUND', 'Around the Outline', 'A closed fence just inside each outline of the selection: fences an area in'),
    ('MIDDLE', 'Along the Middle', 'One open fence down the middle of each row, from end to end'),
    ('NEAR', 'Along the Near Side', 'One open fence along the side of each row nearer you in the view, posts just '
                                    'inside it'),
    ('FAR', 'Along the Far Side', 'One open fence along the side of each row farther from you in the view, posts just '
                                  'inside it'),
]


def face_rows(faces):
    """The selection as rows one face wide: [[face, ...]] in order from one end to the other, one per connected
    group, or None when a group is not a row (a face meets three others, or the faces close a ring or a block).
    Faces that only share a corner are separate rows."""
    region = set(faces)
    links = {f: [next(x for x in e.link_faces if x is not f)
                 for e in f.edges if len(e.link_faces) == 2 and all(x in region for x in e.link_faces)]
             for f in region}
    rows = []
    seen = set()
    for seed in sorted(region, key=lambda f: f.index):
        if seed in seen:
            continue
        group = {seed}
        todo = [seed]
        while todo:
            for g in links[todo.pop()]:
                if g not in group:
                    group.add(g)
                    todo.append(g)
        seen |= group
        if any(len(links[f]) > 2 for f in group) or sum(len(links[f]) for f in group) != 2 * (len(group) - 1):
            return None
        ends = sorted((f for f in group if len(links[f]) < 2), key=lambda f: f.index)
        row = [ends[0]]
        while len(row) < len(group):
            row.append(next(g for g in links[row[-1]] if g not in row))
        rows.append(row)
    return rows


def thin_groups(faces, M, least):
    """`faces` without the connected groups of them narrower than `least` (world units), and how many groups went. A
    group's width is the short side of the rectangle with its area and outline length (a strip's width, a square's
    side), or for a ring twice its area over its outlines. The top of a rail, a post or a wall is such a strip: a fence on it stood in the air, its posts wider than
    what they stood on and their ends in the posts the rail ran between."""
    region = set(faces)
    kept, thin, seen = [], 0, set()
    for seed in faces:
        if seed in seen:
            continue
        group, todo = [seed], [seed]
        seen.add(seed)
        while todo:
            for e in todo.pop().edges:
                for g in e.link_faces:
                    if g in region and g not in seen:
                        seen.add(g)
                        group.append(g)
                        todo.append(g)
        area = sum(_world_area(f, M) for f in group)
        rim = {e for f in group for e in f.edges if sum(1 for g in e.link_faces if g in region) == 1}
        outline = sum((M @ e.verts[0].co - M @ e.verts[1].co).length for e in rim)
        quarter = outline * 0.25
        width = quarter - math.sqrt(max(quarter * quarter - area, 0.0))
        if _loops(rim) > 1:
            # a ring (a Grate's continuous rail tops round a yard): twice its area over both outlines is its width;
            # the rectangle read it a little wide
            width = 2.0 * area / outline
        if outline > 0.0 and width < least:
            thin += 1
            continue
        kept.extend(group)
    order = {f: k for k, f in enumerate(faces)}
    return sorted(kept, key=order.get), thin


def _loops(edges):
    """How many separate loops the outline `edges` make (edges joined by shared vertices)."""
    left, loops = set(edges), 0
    while left:
        loops += 1
        todo = [left.pop()]
        while todo:
            for v in todo.pop().verts:
                for e in v.link_edges:
                    if e in left:
                        left.remove(e)
                        todo.append(e)
    return loops


def _world_area(face, M):
    co = [M @ v.co for v in face.verts]
    total = Vector()
    for k in range(1, len(co) - 1):
        total += (co[k] - co[0]).cross(co[k + 1] - co[0])
    return total.length * 0.5


def _shared_edge(a, b):
    return next(e for e in a.edges if b in e.link_faces)


def _end_edge(face, inner):
    """The edge closing a row's end face: of its open edges, the one farthest from the edge it shares with the row
    (`inner`), or for a row of one face, the shorter of its pairs of opposite edges."""
    def mid(e):
        return (e.verts[0].co + e.verts[1].co) * 0.5
    if inner is None:
        edges = list(face.edges)
        if len(edges) == 4:
            pairs = sorted(((edges[0], edges[2]), (edges[1], edges[3])),
                           key=lambda p: p[0].calc_length() + p[1].calc_length())
            return pairs[0]
        far = sorted(edges, key=lambda e: -(mid(e) - face.calc_center_median()).length)
        return far[0], max(edges, key=lambda e: (mid(e) - mid(far[0])).length)
    return max((e for e in face.edges if e is not inner), key=lambda e: (mid(e) - mid(inner)).length)


def row_chains(row, M, run, right, forward):
    """The open chain one fence runs along for a row of faces (`run` MIDDLE, NEAR or FAR), in world space, ordered
    so the row reads from left to right along `right`. Side chains run with the row on their left (the posts go
    just inside), so they are returned in that direction."""
    def mid(e):
        return M @ ((e.verts[0].co + e.verts[1].co) * 0.5)
    if len(row) == 1:
        first, last = _end_edge(row[0], None)
        inner = []
    else:
        inner = [_shared_edge(a, b) for a, b in zip(row, row[1:])]
        first, last = _end_edge(row[0], inner[0]), _end_edge(row[-1], inner[-1])
    if run == 'MIDDLE':
        # through the shared edges' middles, and through the centre of a face where the row turns (its two shared
        # edges meet at a corner), so the fence keeps to the middle round a bend instead of cutting across it
        points = [mid(first)]
        for k, e in enumerate(inner):
            if k and set(inner[k - 1].verts) & set(e.verts):
                points.append(M @ row[k].calc_center_median())
            points.append(mid(e))
        points.append(mid(last))
        if (points[-1] - points[0]).dot(right) < 0:
            points.reverse()
        return points
    from . import edit_common as E
    loops = E.region_boundary_loops(row)
    verts, edges = loops[0]
    if M.to_3x3().determinant() < 0:
        verts, edges = verts[::-1], edges[::-1]
    # cut the outline at the two end edges: what is left is the two sides, each with the row on its left
    n = len(edges)
    cut = [i for i, e in enumerate(edges) if e is first or e is last]
    if len(cut) != 2:
        return None
    sides = []
    for a, b in ((cut[0], cut[1]), (cut[1], cut[0] + n)):
        idx = [(k % n) for k in range(a + 1, b + 1)]
        sides.append([M @ verts[k].co for k in idx])
    sides = [p for p in sides if len(p) >= 2]
    if len(sides) != 2:
        return None
    def depth(points):
        return sum((p for p in points), Vector()).dot(forward) / len(points)
    sides.sort(key=depth)
    return sides[0] if run == 'NEAR' else sides[1]


def view_axes(context):
    """(right, forward) of the 3D view in the plan, for left to right and near / far; +X and +Y with no view."""
    rv3d = getattr(context, 'region_data', None)
    right, forward = Vector((1.0, 0.0, 0.0)), Vector((0.0, 1.0, 0.0))
    if rv3d is not None and getattr(rv3d, 'view_rotation', None) is not None:
        q = rv3d.view_rotation
        r, f = q @ Vector((1.0, 0.0, 0.0)), q @ Vector((0.0, 0.0, -1.0))
        r.z = 0.0
        if r.length > 1e-6:
            right = r.normalized()
            flat = Vector((f.x, f.y, 0.0))
            # looking straight down, "far" is up the screen
            forward = flat.normalized() if flat.length > 1e-3 else (q @ Vector((0.0, 1.0, 0.0))).to_2d().to_3d()
            if forward.length > 1e-6:
                forward.normalize()
            else:
                forward = Vector((0.0, 1.0, 0.0))
    return right, forward


class PS1_OT_fence_around_faces(_FenceValues, bpy.types.Operator):
    """Start a live fence on the selected faces. A row of faces one face wide (it may bend) gets one open fence along
it, end to end, down the middle or along its near or far side; any other selection gets a closed fence just inside
each outline, posts at every corner (select a floor area to fence it in). Bake and Join stands the posts on a level
floor"""
    bl_idname = 'ps1.fence_around_faces'
    bl_label = 'Fence on Faces'
    bl_options = {'REGISTER', 'UNDO'}

    run: EnumProperty(name='Run', items=RUN_ITEMS, default='AUTO',
                      description='Where the fence goes on the selected faces')

    def draw(self, context):
        self.layout.prop(self, 'run')
        _FenceValues.draw(self, context)

    @classmethod
    def poll(cls, context):
        if context.mode == 'EDIT_MESH':
            return True
        cls.poll_message_set('Works in Edit Mode: select the level mesh, press Tab, then select the floor faces to fence (Face Select, 3)')
        return False

    def execute(self, context):
        import bmesh
        from . import edit_common as E
        self._style_without_dialog()
        src = context.edit_object
        if src is None or src.type != 'MESH':
            return {'CANCELLED'}
        bm = bmesh.from_edit_mesh(src.data)
        faces = [f for f in bm.faces if f.select and not f.hide]
        if not faces:
            self.report({'WARNING'}, 'No faces are selected. Select the floor faces to fence (Face Select, 3)')
            return {'CANCELLED'}
        M = src.matrix_world
        # a fence stands on floor: wall faces in the selection (a wall's rows a quarter tile apart in height) each got
        # a fence of their own, stacked in each other
        nmat = M.to_3x3().inverted_safe().transposed()
        floor = [f for f in faces if (nmat @ f.normal).normalized().z > 0.3]
        upright = len(faces) - len(floor)
        if not floor:
            self.report({'WARNING'}, 'The selected faces are walls or undersides: a fence stands on floor faces. Select '
                                    'the floor to fence (Face Select, 3), or the edges to run along and use Fence from '
                                    'Edges')
            return {'CANCELLED'}
        t = E.tile_of(context, src)
        values = self.values()
        post = values['Bar Width (tiles)'] if values['Grate Bars'] else values['Post Width (tiles)']
        floor, thin = thin_groups(floor, M, post * t * 1.001)
        if not floor:
            self.report({'WARNING'}, 'The selected faces are strips no wider than a post (the top of a rail, a post '
                                    'or a wall): a fence stands on floor wider than a post. Select the floor to fence, or the '
                                    'edges to run along and use Fence from Edges')
            return {'CANCELLED'}
        faces = floor
        run = self.run
        rows = face_rows(faces) if run != 'AROUND' else None
        if run == 'AUTO':
            run = 'MIDDLE' if rows else 'AROUND'
        if run != 'AROUND' and not rows:
            self.report({'WARNING'}, 'Along a row works on faces in a row one face wide (it may bend). This selection '
                                    'is wider or branches: set Run to Around the Outline, or select the edges to run '
                                    'along and use Fence from Edges')
            return {'CANCELLED'}
        if run == 'AROUND':
            # each boundary loop runs with the selection on its left, seen from the side the faces point to:
            # for a floor, round the outside anticlockwise and round a hole in it clockwise, the fence inside
            chains = []
            for verts, _edges in E.region_boundary_loops(faces):
                points = [M @ v.co for v in verts]
                if M.to_3x3().determinant() < 0:
                    points.reverse()
                chains.append((points, True))
            if not chains:
                self.report({'WARNING'}, 'The selected faces have no outer edge to fence: they close all round, like a whole box. '
                                        'Select just the floor faces to fence in')
                return {'CANCELLED'}
        else:
            right, forward = view_axes(context)
            chains = []
            for row in rows:
                points = row_chains(row, M, run, right, forward)
                if not points:
                    self.report({'WARNING'}, 'Could not find the two ends of a row. Set Run to Along the Middle or '
                                            'Around the Outline')
                    return {'CANCELLED'}
                chains.append((points, False))
        chains, small, short, straightened = tidy_chains(chains, t, self.values())
        if not chains:
            self.report({'WARNING'}, 'Every outline of the selected faces is too small for a fence (narrower than two '
                                    'posts and a gap): select a bigger area, or make the posts thinner')
            return {'CANCELLED'}
        bpy.ops.object.mode_set(mode='OBJECT')
        ob = build_on_chains(context, src, chains, t, self.values(), 'Fence', inset=(run != 'MIDDLE'))
        _say_tidied(self, small, short, straightened, ' (a small hole or a scrap of a face in the selection)')
        if thin:
            self.report({'WARNING'}, f'{thin} strip{"s" if thin != 1 else ""} of faces no wider than a post left out '
                                    '(the top of a rail, a post or a wall)')
        if upright:
            self.report({'WARNING'}, f'{upright} wall face{"s" if upright != 1 else ""} left out: a fence stands on '
                                    'floor faces')
        if run == 'AROUND':
            where = f'round {len(chains)} outlines' if len(chains) > 1 else 'round the outline'
        else:
            label = {'MIDDLE': 'down the middle', 'NEAR': 'along the near side', 'FAR': 'along the far side'}[run]
            where = f'{label} of {len(chains)} rows' if len(chains) > 1 else f'{label} of the row'
        self.report({'INFO'}, f'{ob.name}: {where} of {len(faces)} faces. Tab edits the guide; Bake and '
                              f'Join stands it on {src.name}')
        _say_faults(self, context, ob)
        return {'FINISHED'}


CLASSES = (PS1_OT_live_fence_add, PS1_OT_fence_from_edges, PS1_OT_fence_around_faces)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
