# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Bridge: a kerbed bridge deck that follows a Bezier curve, evaluated by Geometry Nodes.

Draw or bend the curve and the bridge follows: move points to curve it, extrude (E) to make it longer,
raise points to climb. The look is the Flared Bridge setpiece's (Artisans start bridge): a deck in about
one-tile segments, kerbs, a skirt hanging down the sides, a flare where it leaves the land, plus an arch
or sag across the span and optional posts along the kerbs. Every setting stays changeable in the sidebar
until Bake and Edit Mesh makes an ordinary mesh with surface roles, Tint and tile UVs.

The node group computes every vertex from the curve (its position, the flat side direction, the distance
along it) and from a cross-section described per point as (multiple of half width, offset, height), so
the width can change along the bridge (the flare) without a separate profile per segment.
"""
import json
import math

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from mathutils import Matrix, Vector

from . import bake_history, contract
from . import node_cache
from .build_session import BuildSession, guarded_build
from .edit_common import edit_only
from .package import core

VERSION = 15         # 15: Quads Follow Flare (on while Deck Quads Across is 0): a flared row is cut into about one
#                      quad per tile of its own width, quads coming in pairs, one at each side, where the flare
#                      widens (the default bridge's 3.9-wide end was one quad); 13: Deck Role, Side Role and
#                      Underside Role (Roles panel: their defaults are the roles before, so nothing changes until
#                      they are set); 12: the landing pad is built onto the bridge (its rim is the kerb and skirt section swept
#                      round it, its top a fan of triangles to the end row), not a separate cylinder through the
#                      deck with n-gon caps; 11: a spaced post stands in the middle of its kerb segment, square to it (on a flare it
#                      stood askew, a corner on the kerb's edge); 10: Piles (the Jetty); 9: optional rows down the
#                      skirt; 8: inputs grouped into panels; 7: Transition; 6: Camber; 5: kerb end caps and End Posts.
VERSIONS = {2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, VERSION}
GROUP = 'PS1 Live Bridge'
MOD = 'PS1 Live Bridge'
END_POST_INPUTS = {'End Posts', 'End Post Length', 'End Post Height'}
PILE_INPUTS = {'Pile Spacing', 'Pile Size', 'Pile Height', 'Pile Depth'}
PILE_GAP = 0.05      # tiles between a pile and the side it stands beside: they never touch, so nothing ends on an edge
INPUTS = ('Pad Radius', 'Pad Sides', 'Width', 'Flare Width', 'Flare Start', 'Flare End', 'Arch', 'Kerb Height', 'Kerb Width', 'Skirt',
          'Spacing', 'Deck Quads', 'Underside', 'Post Spacing', 'Post Height', 'Post Size', 'Tile',
          'Tint Scale', 'Tint Name', 'Material', 'Split Underside', 'End Posts', 'End Post Length', 'End Post Height', 'Camber',
          'Skirt Rows', 'Pile Spacing', 'Pile Size', 'Pile Height', 'Pile Depth', 'Quads Follow Flare')
FIELDS = ('pad_radius','pad_sides','width', 'flare_width', 'flare_start', 'flare_end', 'arch', 'kerb_height', 'kerb_width', 'skirt',
          'segment_length', 'deck_quads', 'underside', 'post_spacing', 'post_height', 'post_size', 'tile',
          'quantum', 'colour_attr', 'encoding', 'split_underside', 'end_posts', 'end_post_length', 'end_post_height', 'camber',
          'skirt_rows', 'pile_spacing', 'pile_size', 'pile_height', 'pile_depth')
# Inputs a stored group of each older version does not have.
MISSING = {2: {'Pad Radius', 'Pad Sides', 'Split Underside', 'Camber'} | END_POST_INPUTS,
           3: {'Split Underside', 'Camber'} | END_POST_INPUTS, 4: set(END_POST_INPUTS) | {'Camber'}, 5: {'Camber'}, 6: set(),
           7: set(), 8: {'Skirt Rows'}, 9: set(), 11: set(), 12: set(), 13: set(), 14: set(), VERSION: set()}
for _old in range(2, 8):
    MISSING[_old].add('Skirt Rows')
for _old in range(2, 10):
    MISSING[_old] |= PILE_INPUTS
for _old in MISSING:
    if _old != VERSION:
        MISSING[_old].add('Quads Follow Flare')
# The modifier shows the inputs in these panels (title, hint, starts closed, inputs in the order shown).
PANELS = (
    ('Deck', 'The width of the deck, how it is cut into quads and how it arches or crowns', False,
     ('Width', 'Arch', 'Camber', 'Spacing', 'Deck Quads', 'Quads Follow Flare')),
    ('Ends', 'The flared ends where the bridge meets the land, and a flat landing pad', False,
     ('Flare Width', 'Flare Start', 'Flare End', 'Pad Radius', 'Pad Sides')),
    ('Sides', 'The kerbs, the skirt hanging below them and the underside', False,
     ('Kerb Height', 'Kerb Width', 'Skirt', 'Skirt Rows', 'Underside', 'Split Underside')),
    ('Posts', 'Posts along the kerbs and the blocks at the two ends', False,
     ('Post Spacing', 'Post Height', 'Post Size', 'End Posts', 'End Post Length', 'End Post Height')),
    ('Piles', 'Piles beside the deck, from below it (into the water) to just above it: a jetty', False,
     ('Pile Spacing', 'Pile Size', 'Pile Height', 'Pile Depth')),
    ('Roles', 'The surface role each part gets: ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES)), True,
     ('Deck Role', 'Side Role', 'Underside Role')),
    ('Surface', 'Vertex colour, tile size and material', True,
     ('Tile', 'Tint Scale', 'Tint Name', 'Material')),
)
# Surface roles by part, as the Flared Bridge setpiece gives them (kitpieces.PART_ROLE).
ROLE_DECK, ROLE_ROCK, ROLE_EXTERIOR = (contract.ROLES.index('paving'), contract.ROLES.index('rock'),
                                       contract.ROLES.index('exterior'))


def modifier(ob):
    if ob is None or ob.type != 'CURVE':
        return None
    return next((m for m in ob.modifiers if m.type == 'NODES' and m.node_group is not None
                 and m.node_group.get('ps1_live_bridge') in VERSIONS), None)


def is_bridge(ob):
    return ob is not None and ob.type == 'CURVE' and ob.ps1_live_bridge.enabled


# ---------------------------------------------------------------------------
# The node group
# ---------------------------------------------------------------------------

def _valid(ng):
    api = core()
    version=ng.get('ps1_live_bridge') if ng is not None else None
    missing=MISSING.get(version, set())
    return (ng is not None and version in VERSIONS and api.captures_wired(ng)
            and all(api._iface_identifier(ng,n) is not None for n in INPUTS if n not in missing))


def _valid_shown(ng):
    """_valid for the sidebar and the Repair poll, which ask on every redraw: kept until the scene changes or the
    group gains or loses a node, link or input (scene_index)."""
    if ng is None:
        return False
    from . import scene_index
    return scene_index.kept(('live_bridge valid', ng.get('ps1_live_bridge')) + scene_index.group_key(ng),
                            lambda: _valid(ng))


def make_group():
    for ng in bpy.data.node_groups:
        if _valid(ng) and ng.get('ps1_live_bridge')==VERSION and node_cache.reusable_output(ng):
            return ng
    return node_cache.built(GROUP, _build, 'bridge_%d' % VERSION, accept=_valid)


def _build(ng):
    api = core()
    ng['ps1_live_bridge'] = VERSION
    ng.is_modifier = True
    ng.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    ng.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    # The group's own defaults are at Spyro scale on purpose: one group serves every bridge in the file, whatever
    # tile each was built at, and sync() writes every input from the bridge's settings times its own tile. The
    # defaults only show on a group added by hand in the node editor.
    t = 2.048
    specs = {'Pad Radius': ('NodeSocketFloat', 0.0), 'Pad Sides': ('NodeSocketInt', 8),
             'Width': ('NodeSocketFloat', 1.2 * t), 'Flare Width': ('NodeSocketFloat', 3.9 * t),
             'Flare Start': ('NodeSocketFloat', 3 * t), 'Flare End': ('NodeSocketFloat', 0.0),
             'Arch': ('NodeSocketFloat', 0.0), 'Kerb Height': ('NodeSocketFloat', 0.2 * t),
             'Kerb Width': ('NodeSocketFloat', 0.15 * t), 'Skirt': ('NodeSocketFloat', 0.5 * t),
             'Skirt Rows': ('NodeSocketInt', 1),
             'Spacing': ('NodeSocketFloat', t), 'Deck Quads': ('NodeSocketInt', 1),
             'Quads Follow Flare': ('NodeSocketBool', False, None, None,
                                    'Where a flare widens or narrows the deck, add or drop quads across it in pairs, '
                                    'one at each side, for about one quad per tile of the width there (the count '
                                    'keeps Deck Quads\' odd or even). Off: Deck Quads all along'),
             'Underside': ('NodeSocketBool', False), 'Post Spacing': ('NodeSocketFloat', 0.0),
             'Post Height': ('NodeSocketFloat', t), 'Post Size': ('NodeSocketFloat', 0.25 * t),
             'Tile': ('NodeSocketFloat', t), 'Tint Scale': ('NodeSocketFloat', 0.5),
             'Tint Name': ('NodeSocketString', 'Tint'), 'Material': ('NodeSocketMaterial', None),
             'Split Underside': ('NodeSocketBool', False),
             'End Posts': ('NodeSocketBool', False), 'End Post Length': ('NodeSocketFloat', 0.3 * t),
             'End Post Height': ('NodeSocketFloat', 0.5 * t), 'Camber': ('NodeSocketFloat', 0.0),
             'Pile Spacing': ('NodeSocketFloat', 0.0), 'Pile Size': ('NodeSocketFloat', 0.2 * t),
             'Pile Height': ('NodeSocketFloat', 0.1 * t), 'Pile Depth': ('NodeSocketFloat', 0.6 * t),
             # the roles each part had before they were inputs (modifier only: the sidebar leaves them as they are)
             'Deck Role': ('NodeSocketInt', ROLE_DECK, 0, len(contract.ROLES) - 1,
                           'Surface role of the deck, the kerb tops, the landing pad and the pile tops'),
             'Side Role': ('NodeSocketInt', ROLE_ROCK, 0, len(contract.ROLES) - 1,
                           'Surface role of the kerbs\' and skirt\'s sides, the posts and the piles'),
             'Underside Role': ('NodeSocketInt', ROLE_EXTERIOR, 0, len(contract.ROLES) - 1,
                                'Surface role of the underside and under the landing pad')}
    named = [name for _title, _hint, _closed, names in PANELS for name in names]
    if sorted(named) != sorted(specs) or len(named) != len(set(named)):
        raise RuntimeError('PS1 Level Tools: the panels and the inputs of the bridge group do not match')
    for title, hint, closed, names in PANELS:
        panel = api._iface_panel(ng, title, hint, closed)
        for name in names:
            api._iface_input(ng, name, *specs[name], parent=panel)
    b = api._NB(ng)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode or
    # Scale socket in the middle of Resample Curve, Curve to Mesh, Transform Geometry and Merge by Distance). Where a
    # name is not enough, the identifier is the same in both: Dot Product's second vector is 'Vector_001', and Set
    # Shade Smooth and Set Spline Cyclic have a 'Geometry' socket (5.2 shows it as 'Mesh' and 'Curve').
    gi = b.node('NodeGroupInput', (-2600, 0))
    go = b.node('NodeGroupOutput', (3600, 0))
    I = gi.outputs

    def m(op, a, c=0.0):
        return b.math(op, a, c)

    def mul(a, c):
        return m('MULTIPLY', a, c)

    def add(a, c):
        return m('ADD', a, c)

    def sub(a, c):
        return m('SUBTRACT', a, c)

    def div(a, c):
        return m('DIVIDE', a, c)

    def gt(a, c):
        return m('GREATER_THAN', a, c)

    def lt(a, c):
        return m('LESS_THAN', a, c)

    def pick(cond, yes, no):          # cond is 0 or 1
        return add(mul(cond, yes), mul(sub(1.0, cond), no))

    def smooth(x):                    # smoothstep of x clamped to 0..1
        x = m('MINIMUM', m('MAXIMUM', x, 0.0), 1.0)
        return mul(mul(x, x), sub(3.0, mul(x, 2.0)))

    def scale(vec, factor):
        n = b.node('ShaderNodeVectorMath', (0, 0), operation='SCALE')
        b.feed(n.inputs['Vector'], vec)
        b.feed(n.inputs['Scale'], factor)
        return n.outputs['Vector']

    def capture(geometry, items, loc):
        n = b.node('GeometryNodeCaptureAttribute', loc, domain='POINT')
        for name, kind, _value in items:
            n.capture_items.new(kind, name)
        b.feed(api._named_socket(n.inputs, 'Geometry', n), geometry)
        for name, _kind, value in items:
            b.feed(api._named_socket(n.inputs, name, n), value)
        return (api._named_socket(n.outputs, 'Geometry', n),
                {name: api._named_socket(n.outputs, name, n) for name, _k, _v in items})

    # ---- the stored runs (Transition): a bent run of edges a bridge was started on is kept on the curve as a
    #      poly spline with every radius 0 (a radius-0 path would sweep to nothing, so no real path is one); tilt
    #      0 is the start's run, tilt 1 the end's. The path is everything else.
    def on_curves(field, loc):
        n = b.node('GeometryNodeFieldOnDomain', loc, data_type='FLOAT', domain='CURVE')
        b.feed(n.inputs['Value'], field)
        return n.outputs['Value']
    is_run = gt(on_curves(lt(b.node('GeometryNodeInputRadius', (-3000, 900)).outputs['Radius'], 1e-6), (-2900, 900)), 0.999)
    run_end = gt(on_curves(b.node('GeometryNodeInputCurveTilt', (-3000, 1050)).outputs['Tilt'], (-2900, 1050)), 0.5)

    def keep_curves(selection_to_drop, loc):
        n = b.node('GeometryNodeDeleteGeometry', loc, domain='CURVE')
        b.feed(n.inputs['Geometry'], I['Geometry'])
        b.feed(n.inputs['Selection'], selection_to_drop)
        return n.outputs['Geometry']
    path_in = keep_curves(is_run, (-2700, 900))
    start_run = keep_curves(sub(1.0, mul(is_run, sub(1.0, run_end))), (-2700, 1100))
    end_run = keep_curves(sub(1.0, mul(is_run, run_end)), (-2700, 1300))

    # ---- the path: resampled to the segment length, flat side direction, distance along -------------------
    res = b.node('GeometryNodeResampleCurve', (-2300, 300))
    api._set_menu_or_prop(res, 'Mode', 'Length', 'mode', 'LENGTH')
    b.feed(res.inputs['Curve'], path_in)
    b.feed(res.inputs['Length'], m('MAXIMUM', I['Spacing'], 0.01))
    # End Posts: each end gets a short post segment, then a second row at the post's back so the kerb can drop
    # from post height to kerb height in a vertical face. Rows: 0, p, p (again), evenly spaced to total - p,
    # total - p (again), total. The doubled rows coincide; Merge by Distance folds away the faces between them
    # that have no height, leaving only the post's back face.
    posts_on = I['End Posts']
    curve_len = b.node('GeometryNodeSplineLength', (-2600, 600)).outputs['Length']
    post_len_in = m('MAXIMUM', I['End Post Length'], mul(I['Tile'], 0.02))
    post_rows = add(m('MAXIMUM', m('ROUND', div(sub(curve_len, mul(m('MINIMUM', post_len_in, mul(curve_len, 0.3)), 2.0)),
                                               m('MAXIMUM', I['Spacing'], 0.01))), 1.0), 5.0)
    res_posts = b.node('GeometryNodeResampleCurve', (-2300, 550))
    api._set_menu_or_prop(res_posts, 'Mode', 'Count', 'mode', 'COUNT')
    b.feed(res_posts.inputs['Curve'], path_in)
    b.feed(res_posts.inputs['Count'], post_rows)
    rows_geo = b.node('GeometryNodeSwitch', (-2150, 450), input_type='GEOMETRY')
    b.feed(rows_geo.inputs['Switch'], posts_on)
    b.feed(rows_geo.inputs['False'], res.outputs['Curve'])
    b.feed(rows_geo.inputs['True'], res_posts.outputs['Curve'])
    sp = b.node('GeometryNodeSplineParameter', (-2300, -150))
    total_node = b.node('GeometryNodeSplineLength', (-2300, -300))
    total = total_node.outputs['Length']
    n_rows = total_node.outputs['Point Count']
    row = sp.outputs['Index']
    p_len = m('MINIMUM', post_len_in, mul(total, 0.3))
    middle = add(p_len, div(mul(sub(row, 2.0), sub(total, mul(p_len, 2.0))), m('MAXIMUM', sub(n_rows, 5.0), 1.0)))
    last = sub(n_rows, 1.0)
    along_posts = pick(lt(row, 0.5), 0.0, pick(lt(row, 1.5), p_len, pick(gt(row, sub(last, 0.5)), total,
                                                                         pick(gt(row, sub(last, 1.5)), sub(total, p_len),
                                                                              middle))))
    along = pick(posts_on, along_posts, sp.outputs['Length'])
    # A post needs a kerb (width and height) to rise from, and room: a bridge shorter than two posts and half a
    # tile has none (rows
    # stay doubled, but identical, so they fold away).
    has_kerb = mul(gt(I['Kerb Width'], 1e-6), gt(I['Kerb Height'], 1e-6))
    room = gt(total, add(mul(post_len_in, 2.0), mul(I['Tile'], 0.5)))
    # A landing pad (12) carries the kerbs on round it, so the far end has no post.
    pad_on = gt(I['Pad Radius'], 1e-4)
    is_post_row = mul(mul(mul(posts_on, has_kerb), room), m('MAXIMUM', lt(row, 1.5),
                                                            mul(gt(row, sub(last, 1.5)), sub(1.0, pad_on))))
    # Position and direction come from the original curve at each row's share of its length, not from the
    # resampled polyline: a polyline's end direction is its first chord, which turned the end rows of a
    # curving bridge away from the edge it starts on. The original Bezier ends along its handles.
    sample = b.node('GeometryNodeSampleCurve', (-2300, 100))
    api._set_menu_or_prop(sample, 'Mode', 'Factor', 'mode', 'FACTOR')
    sample.use_all_curves = False
    b.feed(sample.inputs['Curves'], path_in)
    b.feed(sample.inputs['Factor'], pick(posts_on, div(along, m('MAXIMUM', total, 1e-6)), sp.outputs['Factor']))
    of_point = b.node('GeometryNodeCurveOfPoint', (-2500, 100))
    b.feed(sample.inputs['Curve Index'], of_point.outputs['Curve Index'])
    pos = sample.outputs['Position']
    tangent = sample.outputs['Tangent']
    side = b.vmath('NORMALIZE', b.vmath('CROSS_PRODUCT', (0.0, 0.0, 1.0), tangent))      # to the left, level
    path, cv = capture(rows_geo.outputs['Output'], [('Base', 'VECTOR', pos), ('Side', 'VECTOR', side),
                                             ('Along', 'FLOAT', along), ('Total', 'FLOAT', total),
                                             ('Post', 'FLOAT', is_post_row), ('Row', 'FLOAT', row),
                                             ('Last', 'FLOAT', last)],
                       (-2000, 300))

    # ---- the cross-section: left skirt foot to right skirt foot, with optional intermediate skirt rows --------
    # Per side, from the skirt foot: 0 foot, 1 outer face at deck level, 2 outer face at kerb height, 3 kerb top
    # outer, 4 kerb top inner, 5 inner face at kerb height, then the deck edge (6) and deck. Points 2 and 5 only
    # part from 3 and 4 in a post row, where the kerb top rises to the post's height; elsewhere they coincide and
    # the zero-width strips between them are folded away by Merge by Distance. They give the post's faces a vertex
    # where the kerb's top meets them, so nothing ends on the middle of an edge.
    D0 = m('MAXIMUM', I['Deck Quads'], 1.0)
    # (15) Quads Follow Flare: a row has about one quad per tile of its own width, the count kept odd or even as
    # Deck Quads is so quads come and go in pairs, one at each side (columns(w)). The section is cut for the widest
    # row (D); in a narrower row the columns past its count lie on its deck edges, and Merge by Distance folds the
    # faces between them away: where the count changes, the outermost quad on each side is a triangle.
    follow = mul(I['Quads Follow Flare'], m('MAXIMUM', gt(I['Flare Start'], 1e-6), gt(I['Flare End'], 1e-6)))
    odd = m('FLOORED_MODULO', D0, 2.0)

    def columns(width):
        # the nearest count to the width in tiles, a tie (a whole Flare Width, as often as not) going to the fewer:
        # rounded up, a row a hair narrower than the end row could have two quads fewer
        n = add(D0, mul(m('CEIL', sub(div(sub(div(width, I['Tile']), D0), 2.0), 0.5001)), 2.0))
        return m('MAXIMUM', n, sub(2.0, odd))
    D = pick(follow, m('MAXIMUM', D0, columns(I['Flare Width'])), D0)
    skirt_steps = m('MAXIMUM', I['Skirt Rows'], 1.0)
    extra = sub(skirt_steps, 1.0)
    original_K = add(add(D, 13.0), mul(extra, 2.0))
    rim=gt(I['Kerb Width'],1e-6)
    under_columns=pick(mul(I['Underside'],I['Split Underside']),add(D,mul(rim,2)),1.)
    K = add(original_K,sub(under_columns,1.))
    mline = b.node('GeometryNodeMeshLine', (-2300, -700))
    b.feed(mline.inputs['Count'], K)
    i = b.node('GeometryNodeInputIndex', (-2300, -900)).outputs['Index']
    bottom=gt(i,sub(original_K,.5))
    e = m('MINIMUM', i, sub(sub(original_K, 1.0), i))
    old_e = m('MAXIMUM', sub(e, extra), 0.0)
    old_i = sub(i, extra)
    side_sign = m('SIGN', sub(i, div(sub(original_K, 1.0), 2.0)))
    deck = gt(old_e, 5.5)
    # Kerb Width 0 means no kerb: a kerb with height but no width would be a fin of doubled faces.
    kh, kw, skirt = mul(I['Kerb Height'], rim), I['Kerb Width'], I['Skirt']
    a_ = pick(deck, add(-1.0, div(mul(sub(old_i, 6.0), 2.0), D)), side_sign)     # times half width
    b_ = pick(deck, 0.0, mul(side_sign, mul(lt(old_e, 3.5), kw)))                # plus a fixed offset
    skirt_z = mul(skirt, sub(div(e, skirt_steps), 1.0))
    z_ = pick(deck, 0.0, pick(lt(e, add(extra, 1.5)), skirt_z, kh))             # height above the path
    is_top = mul(gt(old_e, 2.5), lt(old_e, 4.5))   # the kerb top's two corners: raised to the post in post rows
    # Unfolded distance from the deck edge along the section (for UVs), as C0 + CT x the row's kerb-top height.
    c0 = pick(lt(e, add(extra, 1.5)), sub(add(kw, skirt), mul(skirt, div(e, skirt_steps))),
              pick(lt(old_e, 2.5), sub(kw, kh), pick(lt(old_e, 3.5), kw,
                                                        pick(lt(old_e, 4.5), 0.0, kh))))
    ct = pick(lt(old_e, 2.5), 2.0, pick(lt(old_e, 4.5), 1.0, 0.0))
    c0_ = pick(deck, 0.0, mul(side_sign, c0))
    ct_ = pick(deck, 0.0, mul(side_sign, ct))
    part = pick(deck, 3.0, pick(lt(old_e, 2.5), 0.0, pick(lt(old_e, 3.5), 1.0, 2.0)))
    # Return along the bottom under the top's deck columns. Thin strips below the kerbs
    # sit outside that grid, so every clear-deck column has its counterpart underneath.
    under_a=sub(1.,div(mul(sub(sub(i,sub(original_K,1.)),rim),2.),D))
    # (15) the column number of a deck point (0 at the right edge, D at the left) and of the split underside's point
    # under it, for Quads Follow Flare; -1 elsewhere
    column = pick(bottom, sub(D, sub(sub(i, sub(original_K, 1.0)), rim)), pick(deck, sub(old_i, 6.0), -1.0))
    a_=pick(bottom,under_a,a_)
    b_=pick(bottom,0.,b_)
    z_=pick(bottom,mul(skirt,-1.),z_)
    is_top=pick(bottom,0.,is_top)
    c0_=pick(bottom,mul(under_a,add(add(mul(kh,2.),kw),skirt)),c0_)
    ct_=pick(bottom,0.,ct_)
    part=pick(bottom,0.,part)
    is_under=m('MAXIMUM',bottom,mul(lt(e,.5),sub(1.,bottom)))
    m2c = b.node('GeometryNodeMeshToCurve', (-2000, -700))
    b.feed(m2c.inputs['Mesh'], mline.outputs['Mesh'])
    prof, pv = capture(m2c.outputs['Curve'], [('A', 'FLOAT', a_), ('B', 'FLOAT', b_), ('Z', 'FLOAT', z_),
                                         ('C0', 'FLOAT', c0_), ('CT', 'FLOAT', ct_), ('Top', 'FLOAT', is_top),
                                         ('Part', 'FLOAT', part),
                                         ('SideSign', 'FLOAT', side_sign),('Under','FLOAT',is_under),
                                         ('Column', 'FLOAT', column)], (-1700, -700))
    cyc = b.node('GeometryNodeSetSplineCyclic', (-1400, -700))
    b.feed(cyc.inputs['Geometry'], prof)
    b.feed(cyc.inputs['Cyclic'], I['Underside'])

    sweep = b.node('GeometryNodeCurveToMesh', (-1100, 300))
    b.feed(sweep.inputs['Curve'], path)
    b.feed(sweep.inputs['Profile Curve'], cyc.outputs['Geometry'])
    sweep.inputs['Fill Caps'].default_value = False

    # ---- width along the bridge (flare at either end) and the arch -----------------------------------------
    def width_at(along, length):
        fs = I['Flare Start']
        fe = I['Flare End']
        f_start = mul(gt(fs, 1e-6), smooth(sub(1.0, div(along, m('MAXIMUM', fs, 1e-6)))))
        f_end = mul(gt(fe, 1e-6), smooth(sub(1.0, div(sub(length, along), m('MAXIMUM', fe, 1e-6)))))
        flare = m('MAXIMUM', f_start, f_end)
        return add(I['Width'], mul(sub(I['Flare Width'], I['Width']), flare))

    def arch_at(along, length):
        f = div(along, m('MAXIMUM', length, 1e-6))
        return mul(mul(I['Arch'], 4.0), mul(f, sub(1.0, f)))

    def column_a(c, n):
        """Where column point c of the D + 1 lies across a row of n quads (times half width): the n + 1 in the
        middle of them spread from edge to edge, those either side on the edges."""
        lo = div(sub(D, n), 2.0)
        return add(-1.0, div(mul(m('MINIMUM', m('MAXIMUM', sub(c, lo), 0.0), n), 2.0), n))

    row_width = width_at(cv['Along'], cv['Total'])
    half = mul(row_width, 0.5)
    row_n = m('MINIMUM', columns(row_width), D)
    on_column = mul(follow, gt(pv['Column'], -0.5))
    A_row = pick(on_column, column_a(pv['Column'], row_n), pv['A'])
    x = add(mul(A_row, half), pv['B'])
    rise = sub(m('MAXIMUM', I['End Post Height'], kh), kh)           # post top above the kerb top
    top_z = add(kh, mul(cv['Post'], rise))                            # this row's kerb-top height
    # Camber: the deck crowns across its width, the way the Summer Forest causeway does (0.38 tiles over about
    # 4), highest down the middle and level with the kerbs at the sides; the kerbs, skirt and underside stay.
    deck_point = mul(gt(pv['Part'], 2.5), sub(1.0, pv['Under']))          # deck points carry Part 3
    camber = mul(mul(I['Camber'], deck_point), sub(1.0, mul(A_row, A_row)))
    z_flat = add(pv['Z'], mul(mul(pv['Top'], cv['Post']), rise))
    z = add(add(z_flat, arch_at(cv['Along'], cv['Total'])), camber)
    straight = b.vmath('ADD', b.vmath('ADD', cv['Base'], scale(cv['Side'], x)), b.xyz(0.0, 0.0, z, (-700, -100)))

    # Transition: at an end with a stored run of one vertex per deck column, the end row is that run. A deck point
    # (column c of the D + 1) is the run's vertex c; an underside point between columns lies on the run between
    # them; a kerb or skirt point beyond the deck edge goes on along the run's end edge by as far as it stands
    # outside the deck. Same profile, so kerbs, skirt, underside and posts loft from the bent run to the straight
    # second row: the bridge's first span is the transition, and nothing ends on an edge.
    def run_row(run, loc, A_=None, B_=None, zf=None):
        A_ = pv['A'] if A_ is None else A_
        B_ = pv['B'] if B_ is None else B_
        zf = z_flat if zf is None else zf
        x0, y0 = loc
        n_run = b.node('GeometryNodeAttributeDomainSize', (x0, y0), component='CURVE')
        b.feed(n_run.inputs['Geometry'], run)
        valid = lt(m('ABSOLUTE', sub(n_run.outputs['Point Count'], add(D, 1.0))), 0.5)
        pos = b.node('GeometryNodeInputPosition', (x0, y0 - 150)).outputs['Position']

        def vertex(index, l):
            n = b.node('GeometryNodeSampleIndex', l, data_type='FLOAT_VECTOR', domain='POINT')
            b.feed(n.inputs['Geometry'], run)
            b.feed(n.inputs['Value'], pos)
            b.feed(n.inputs['Index'], index)
            return n.outputs['Value']

        def flat_dir(a, c, l):
            d = b.node('ShaderNodeSeparateXYZ', l)
            b.feed(d.inputs['Vector'], b.vmath('SUBTRACT', a, c))
            return b.vmath('NORMALIZE', b.xyz(d.outputs['X'], d.outputs['Y'], 0.0, (l[0] + 100, l[1])))
        a_clamped = m('MINIMUM', m('MAXIMUM', A_, -1.0), 1.0)
        col = mul(add(a_clamped, 1.0), mul(D, 0.5))
        c0 = m('MINIMUM', m('FLOOR', col), sub(D, 1.0))
        frac = sub(col, c0)
        p0, p1 = vertex(c0, (x0 + 200, y0)), vertex(add(c0, 1.0), (x0 + 200, y0 - 150))
        on_run = b.vmath('ADD', p0, scale(b.vmath('SUBTRACT', p1, p0), frac))
        e_right = flat_dir(vertex(0, (x0 + 200, y0 - 300)), vertex(1, (x0 + 200, y0 - 450)), (x0 + 400, y0 - 300))
        e_left = flat_dir(vertex(D, (x0 + 200, y0 - 600)), vertex(sub(D, 1.0), (x0 + 200, y0 - 750)), (x0 + 400, y0 - 600))
        beyond = add(B_, mul(sub(A_, a_clamped), half))                 # left of the deck edge (negative: right)
        sw = b.node('GeometryNodeSwitch', (x0 + 600, y0 - 450), input_type='VECTOR')
        b.feed(sw.inputs['Switch'], lt(A_, 0.0))
        b.feed(sw.inputs['True'], scale(e_right, -1.0))
        b.feed(sw.inputs['False'], e_left)
        row_pos = b.vmath('ADD', b.vmath('ADD', on_run, scale(sw.outputs['Output'], beyond)), b.xyz(0.0, 0.0, zf, (x0 + 600, y0 - 650)))
        return valid, row_pos

    def vswitch(cond, yes, no, loc):
        n = b.node('GeometryNodeSwitch', loc, input_type='VECTOR')
        b.feed(n.inputs['Switch'], cond)
        b.feed(n.inputs['True'], yes)
        b.feed(n.inputs['False'], no)
        return n.outputs['Output']
    start_ok, start_row = run_row(start_run, (-1400, 1600))
    end_ok, end_row = run_row(end_run, (-1400, 2600))
    first = mul(lt(cv['Row'], 0.5), start_ok)
    last_row = mul(gt(cv['Row'], sub(cv['Last'], 0.5)), end_ok)
    target = vswitch(first, start_row, vswitch(last_row, end_row, straight, (-600, 200)), (-500, 200))
    # The sweep winds the left-to-right section so the deck would face down; turn it to face up.
    turn = b.node('GeometryNodeFlipFaces', (-800, 300))
    b.feed(turn.inputs['Mesh'], sweep.outputs['Mesh'])
    setpos = b.node('GeometryNodeSetPosition', (-500, 300))
    b.feed(setpos.inputs['Geometry'], turn.outputs['Mesh'])
    b.feed(setpos.inputs['Position'], target)

    def on_faces(field, loc):
        n = b.node('GeometryNodeFieldOnDomain', loc, data_type='FLOAT', domain='FACE')
        b.feed(n.inputs['Value'], field)
        return n.outputs['Value']
    under = gt(on_faces(pv['Under'],(-200,-600)),.99)

    # ---- attributes: tile UVs, part roles, Tint ------------------------------------------------------------
    uv = b.node('GeometryNodeStoreNamedAttribute', (-200, 300), data_type='FLOAT2', domain='CORNER')
    b.feed(uv.inputs['Geometry'], setpos.outputs['Geometry'])
    uv.inputs['Name'].default_value = 'UVMap'
    unfold = add(add(mul(A_row, half), pv['C0']), mul(pv['CT'], top_z))
    unfold = pick(under,x,unfold)  # Bottom UVs use real width, including the thin strips under kerbs.
    b.feed(uv.inputs['Value'], b.xyz(div(cv['Along'], I['Tile']), div(unfold, I['Tile']), 0.0, (-400, -300)))

    face_part = on_faces(pv['Part'], (-200, -300))
    up_xyz = b.node('ShaderNodeSeparateXYZ', (-300, -500))
    b.feed(up_xyz.inputs['Vector'], b.node('GeometryNodeInputNormal', (-400, -500)).outputs['Normal'])
    face_up = gt(on_faces(up_xyz.outputs['Z'], (-200, -500)), 0.3)
    # Kerb tops and the deck; a post's back face shares the kerb top's corners but stands upright: Rock.
    is_paving = mul(m('MAXIMUM', mul(gt(face_part, 1.0), lt(face_part, 2.0)), gt(face_part, 2.75)), face_up)
    role = pick(under, I['Underside Role'], pick(is_paving, I['Deck Role'], I['Side Role']))
    rnode = b.node('GeometryNodeStoreNamedAttribute', (100, 300), data_type='INT', domain='FACE')
    b.feed(rnode.inputs['Geometry'], uv.outputs['Geometry'])
    rnode.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(rnode.inputs['Value'], m('ROUND', role))

    # ---- kerb end caps: close each kerb (and post) where the bridge ends, so it is never hollow from the land --
    # Two quads per kerb end, from deck level to kerb height and from there to the kerb top; the upper one only
    # has height on a post, and folds away elsewhere. They are the end faces of a second sweep along the same
    # rows, built from the same per-point recipe, so their corners land exactly on the bridge's and merge.
    # Cap profile, four closed quads of four points: 0 left lower, 1 left upper, 2 right lower, 3 right upper.
    cline = b.node('GeometryNodeMeshLine', (-2300, -2500))
    cline.inputs['Count'].default_value = 16
    ci = b.node('GeometryNodeInputIndex', (-2300, -2700)).outputs['Index']
    quad = m('FLOOR', div(ci, 4.0))
    k = m('FLOORED_MODULO', ci, 4.0)
    upper = m('FLOORED_MODULO', quad, 2.0)
    s_ = pick(lt(quad, 1.5), -1.0, 1.0)
    cb = mul(mul(s_, kw), lt(k, 1.5))                                  # points 0, 1 on the outer face
    cz = pick(upper, kh, pick(mul(gt(k, 0.5), lt(k, 2.5)), kh, 0.0))   # lower: 0, kh, kh, 0; upper: kh throughout
    ctop = mul(upper, mul(gt(k, 0.5), lt(k, 2.5)))                     # upper's middle two are the kerb top
    cmesh, cpv = capture(cline.outputs['Mesh'], [('A', 'FLOAT', s_), ('B', 'FLOAT', cb), ('Z', 'FLOAT', cz),
                                            ('Top', 'FLOAT', ctop)], (-2100, -2500))
    cut = b.node('GeometryNodeDeleteGeometry', (-1900, -2500), domain='EDGE')
    b.feed(cut.inputs['Geometry'], cmesh)
    b.feed(cut.inputs['Selection'], gt(m('FLOORED_MODULO', b.node('GeometryNodeInputIndex', (-2100, -2700)).outputs['Index'],
                                         4.0), 2.5))
    cm2c = b.node('GeometryNodeMeshToCurve', (-1700, -2500))
    b.feed(cm2c.inputs['Mesh'], cut.outputs['Geometry'])
    ccyc = b.node('GeometryNodeSetSplineCyclic', (-1500, -2500))
    b.feed(ccyc.inputs['Geometry'], cm2c.outputs['Curve'])
    ccyc.inputs['Cyclic'].default_value = True
    csweep = b.node('GeometryNodeCurveToMesh', (-1300, -2500))
    b.feed(csweep.inputs['Curve'], path)
    b.feed(csweep.inputs['Profile Curve'], ccyc.outputs['Geometry'])
    csweep.inputs['Fill Caps'].default_value = True
    cx = add(mul(cpv['A'], half), cpv['B'])
    cz_ = add(add(cpv['Z'], mul(mul(cpv['Top'], cv['Post']), rise)), arch_at(cv['Along'], cv['Total']))
    cstraight = b.vmath('ADD', b.vmath('ADD', cv['Base'], scale(cv['Side'], cx)), b.xyz(0.0, 0.0, cz_, (-1100, -2800)))
    # the caps at an end that follows a stored run go where that run puts the kerb's end (Transition)
    cz_flat = add(cpv['Z'], mul(mul(cpv['Top'], cv['Post']), rise))
    c_start_ok, c_start = run_row(start_run, (-1400, -3400), cpv['A'], cpv['B'], cz_flat)
    c_end_ok, c_end = run_row(end_run, (-1400, -4400), cpv['A'], cpv['B'], cz_flat)
    ctarget = vswitch(mul(lt(cv['Row'], 0.5), c_start_ok), c_start,
                      vswitch(mul(gt(cv['Row'], sub(cv['Last'], 0.5)), c_end_ok), c_end, cstraight, (-1000, -3000)),
                      (-900, -3000))
    cpos = b.node('GeometryNodeSetPosition', (-1100, -2500))
    b.feed(cpos.inputs['Geometry'], csweep.outputs['Mesh'])
    b.feed(cpos.inputs['Position'], ctarget)
    # Keep only the end faces: every corner on the first row, or every corner on the last.
    crow = on_faces(cv['Row'], (-1100, -2950))
    keep_cap = m('MAXIMUM', lt(crow, 0.25), mul(gt(crow, sub(on_faces(cv['Last'], (-1100, -3100)), 0.25)),
                                                sub(1.0, pad_on)))     # a pad's rim carries the kerbs on
    ckeep = b.node('GeometryNodeDeleteGeometry', (-900, -2500), domain='FACE')
    b.feed(ckeep.inputs['Geometry'], cpos.outputs['Geometry'])
    b.feed(ckeep.inputs['Selection'], sub(1.0, keep_cap))
    # Face out of the bridge: back along the path at the start, forward at the end.
    along_dir = b.vmath('CROSS_PRODUCT', cv['Side'], (0.0, 0.0, 1.0))
    outward = scale(along_dir, pick(lt(crow, 0.25), -1.0, 1.0))
    cflip = b.node('GeometryNodeFlipFaces', (-700, -2500))
    b.feed(cflip.inputs['Mesh'], ckeep.outputs['Geometry'])
    facing = b.node('ShaderNodeVectorMath', (-900, -2800), operation='DOT_PRODUCT')
    b.feed(facing.inputs['Vector'], b.node('GeometryNodeInputNormal', (-1000, -2900)).outputs['Normal'])
    b.feed(facing.inputs['Vector_001'], outward)
    b.feed(cflip.inputs['Selection'], lt(facing.outputs['Value'], 0.0))
    cuv_ = b.node('GeometryNodeStoreNamedAttribute', (-500, -2500), data_type='FLOAT2', domain='CORNER')
    b.feed(cuv_.inputs['Geometry'], cflip.outputs['Mesh'])
    cuv_.inputs['Name'].default_value = 'UVMap'
    b.feed(cuv_.inputs['Value'], b.xyz(div(cx, I['Tile']), div(cz_, I['Tile']), 0.0, (-700, -2900)))
    crole = b.node('GeometryNodeStoreNamedAttribute', (-300, -2500), data_type='INT', domain='FACE')
    b.feed(crole.inputs['Geometry'], cuv_.outputs['Geometry'])
    crole.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(crole.inputs['Value'], I['Side Role'])
    bridge = b.join([rnode.outputs['Geometry'], crole.outputs['Geometry']], (300, 300))

    # ---- posts along both kerbs ---------------------------------------------------------------------------
    # 11: each post stands in the middle of a kerb segment (between two deck rows), on the kerb as built and square
    # to it, every so many segments for about one per Post Spacing, the run of them centred on the bridge (with End
    # Posts, only the segments between the end posts). Placed on the curve's own line at Post Spacing, a post on a
    # flare (where the kerb runs slantwise, drawn straight between rows) stood askew on it with a corner on the
    # kerb's edge: a T-junction; and with no End Posts the first and last hung half off the bridge's ends. The kerb
    # top's corners are read from the swept bridge (vertex = row x profile points + profile point) before anything
    # is merged; the rows are evenly spaced (with End Posts, between the end posts' doubled rows).
    rows_n = b.node('GeometryNodeSplineLength', (-1300, -1950)).outputs
    rows_first = b.node('GeometryNodeAccumulateField', (-1300, -2100), data_type='FLOAT', domain='CURVE')
    b.feed(rows_first.inputs['Value'], rows_n['Point Count'])

    def of_rows(value, index, loc):
        n = b.node('GeometryNodeSampleIndex', loc, data_type='FLOAT', domain='CURVE', clamp=True)
        b.feed(n.inputs['Geometry'], rows_geo.outputs['Output'])
        b.feed(n.inputs['Value'], value)
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']

    def post_layout(index, loc):
        """For path spline `index`: its first row's index, the first post's segment, segments per step, posts."""
        x0, y0 = loc
        n = of_rows(rows_n['Point Count'], index, (x0, y0))
        total = of_rows(rows_n['Length'], index, (x0, y0 - 150))
        p_end = m('MINIMUM', post_len_in, mul(total, 0.3))
        n_seg = pick(posts_on, sub(n, 5.0), sub(n, 1.0))
        seg_len = pick(posts_on, div(sub(total, mul(p_end, 2.0)), m('MAXIMUM', sub(n, 5.0), 1.0)),
                       div(total, m('MAXIMUM', sub(n, 1.0), 1.0)))
        step = m('MAXIMUM', m('ROUND', div(I['Post Spacing'], m('MAXIMUM', seg_len, 1e-6))), 1.0)
        count = mul(gt(n_seg, 0.5), add(m('FLOOR', div(sub(n_seg, 1.0), step)), 1.0))
        offset = m('FLOOR', mul(sub(sub(n_seg, 1.0), mul(sub(count, 1.0), step)), 0.5))
        first = add(pick(posts_on, 2.0, 0.0), offset)
        return of_rows(rows_first.outputs['Trailing'], index, (x0, y0 - 300)), first, step, count

    _f, _j, _s, c_count = post_layout(b.node('GeometryNodeInputIndex', (-1500, -1300)).outputs['Index'], (-1300, -1300))
    pres = b.node('GeometryNodeResampleCurve', (-1100, -1300))
    api._set_menu_or_prop(pres, 'Mode', 'Count', 'mode', 'COUNT')
    b.feed(pres.inputs['Curve'], path_in)
    b.feed(pres.inputs['Count'], m('MAXIMUM', c_count, 1.0))
    ppts, pc = capture(pres.outputs['Curve'], [
        ('Index', 'FLOAT', b.node('GeometryNodeSplineParameter', (-1100, -1500)).outputs['Index']),
        ('Curve', 'INT', b.node('GeometryNodeCurveOfPoint', (-1100, -1650)).outputs['Curve Index'])], (-950, -1500))
    pts = b.node('GeometryNodeCurveToPoints', (-800, -1300))
    api._set_menu_or_prop(pts, 'Mode', 'Evaluated', 'mode', 'EVALUATED')
    b.feed(pts.inputs['Curve'], ppts)
    r_first, j_first, j_step, p_count = post_layout(pc['Curve'], (-900, -1950))
    spaced = b.node('GeometryNodeDeleteGeometry', (-650, -1300), domain='POINT')      # a spline with no room
    b.feed(spaced.inputs['Geometry'], pts.outputs['Points'])
    b.feed(spaced.inputs['Selection'], lt(p_count, 0.5))
    row0 = mul(add(r_first, add(j_first, mul(pc['Index'], j_step))), K)

    def swept(index, loc):
        n = b.node('GeometryNodeSampleIndex', loc, data_type='FLOAT_VECTOR', domain='POINT')
        b.feed(n.inputs['Geometry'], setpos.outputs['Geometry'])
        b.feed(n.inputs['Value'], b.node('GeometryNodeInputPosition', (loc[0] - 200, loc[1])).outputs['Position'])
        b.feed(n.inputs['Index'], index)
        return n.outputs['Value']

    def distance(a, c):
        n = b.node('ShaderNodeVectorMath', (-700, -2400), operation='DISTANCE')
        b.feed(n.inputs['Vector'], a)
        b.feed(api._socket_by_identifier(n.inputs, 'Vector_001'), c)
        return n.outputs['Value']

    def half_sum(a, c):
        return scale(b.vmath('ADD', a, c), 0.5)
    cube = b.node('GeometryNodeMeshCube', (-300, -1700))
    b.feed(cube.inputs['Size'], b.xyz(I['Post Size'], I['Post Size'], I['Post Height'], (-500, -1850)))
    cuv = b.node('GeometryNodeStoreNamedAttribute', (-100, -1700), data_type='FLOAT2', domain='CORNER')
    b.feed(cuv.inputs['Geometry'], cube.outputs['Mesh'])
    cuv.inputs['Name'].default_value = 'UVMap'
    b.feed(cuv.inputs['Value'], cube.outputs['UV Map'])
    posts = []
    for sign, loc in ((1.0, -1300), (-1.0, -1600)):
        # the kerb top's outer and inner corners on this side: profile points 3 and 4 from the side's skirt foot
        k_out = add(extra, 3.0) if sign < 0 else sub(sub(original_K, 1.0), add(extra, 3.0))
        k_in = add(extra, 4.0) if sign < 0 else sub(sub(original_K, 1.0), add(extra, 4.0))
        out0, in0 = swept(add(row0, k_out), (-800, loc - 300)), swept(add(row0, k_in), (-800, loc - 450))
        out1, in1 = swept(add(add(row0, K), k_out), (-800, loc - 600)), swept(add(add(row0, K), k_in), (-800, loc - 750))
        mid0, mid1 = half_sum(out0, in0), half_sum(out1, in1)
        # a kerb segment too short for the post (the inside of a tight bend with a wide flare) has none: the post
        # would reach over the row into the next segment, a corner on its edge
        short = m('MINIMUM', distance(out0, out1), distance(in0, in1))
        fits = b.node('GeometryNodeDeleteGeometry', (-600, loc), domain='POINT')
        b.feed(fits.inputs['Geometry'], spaced.outputs['Geometry'])
        b.feed(fits.inputs['Selection'], lt(short, add(I['Post Size'], mul(I['Tile'], 0.1))))
        centre = b.vmath('ADD', half_sum(mid0, mid1), b.xyz(0.0, 0.0, mul(I['Post Height'], 0.5), (-700, loc - 150)))
        sp_ = b.node('GeometryNodeSetPosition', (-500, loc))
        b.feed(sp_.inputs['Geometry'], fits.outputs['Geometry'])
        b.feed(sp_.inputs['Position'], centre)
        # two posts that fall in one kerb segment (Posts Every under the Segment Length) are one post
        one = b.node('GeometryNodeMergeByDistance', (-400, loc))
        b.feed(one.inputs['Geometry'], sp_.outputs['Geometry'])
        b.feed(one.inputs['Distance'], mul(I['Tile'], 1e-3))
        run = b.node('ShaderNodeSeparateXYZ', (-600, loc - 900))
        b.feed(run.inputs['Vector'], b.vmath('SUBTRACT', mid1, mid0))
        # Posts stand upright, square to the kerb segment they stand on: X along it, Z kept up.
        align = b.node('FunctionNodeAlignRotationToVector', (-300, loc - 150))
        align.axis = 'X'
        align.pivot_axis = 'Z'
        b.feed(align.inputs['Vector'], b.xyz(run.outputs['X'], run.outputs['Y'], 0.0, (-450, loc - 900)))
        inst = b.node('GeometryNodeInstanceOnPoints', (-100, loc))
        b.feed(inst.inputs['Points'], one.outputs['Geometry'])
        b.feed(inst.inputs['Instance'], cuv.outputs['Geometry'])
        b.feed(inst.inputs['Rotation'], align.outputs['Rotation'])
        posts.append(inst.outputs['Instances'])
    inst = b.join(posts, (100, -1400))
    real = b.node('GeometryNodeRealizeInstances', (300, -1400))
    b.feed(real.inputs['Geometry'], inst)
    prole = b.node('GeometryNodeStoreNamedAttribute', (500, -1400), data_type='INT', domain='FACE')
    b.feed(prole.inputs['Geometry'], real.outputs['Geometry'])
    prole.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(prole.inputs['Value'], I['Side Role'])
    switch = b.node('GeometryNodeSwitch', (700, -1400), input_type='GEOMETRY')
    b.feed(switch.inputs['Switch'], gt(I['Post Spacing'], 1e-4))
    b.feed(switch.inputs['True'], prole.outputs['Geometry'])

    # ---- piles (10): boxes standing just outside both sides, from Pile Depth below the deck top to Pile Height above
    #      it, the Jetty's posts. They stand PILE_GAP tiles clear of the side (kerb, spaced posts) and never touch the
    #      bridge, so nothing ends on an edge and nothing passes through. A pile at each end (its end flush with the
    #      bridge's) and the rest evenly between, about one per Pile Spacing but never closer than a pile and two gaps;
    #      a path shorter than that has one pile a side, in the middle. They are spaced in plan, not along the slope:
    #      on a steep ramp, piles spaced along it would stand inside each other.
    pile_on = gt(I['Pile Spacing'], 1e-4)
    pile_size = m('MAXIMUM', I['Pile Size'], mul(I['Tile'], 0.02))
    pile_gap = mul(I['Tile'], PILE_GAP)
    dense = b.node('GeometryNodeResampleCurve', (-1300, -3800))
    api._set_menu_or_prop(dense, 'Mode', 'Length', 'mode', 'LENGTH')
    b.feed(dense.inputs['Curve'], path_in)
    b.feed(dense.inputs['Length'], pick(pile_on, mul(I['Tile'], 0.1), mul(I['Tile'], 1000.0)))
    d_sp = b.node('GeometryNodeSplineParameter', (-1500, -4000))
    d_pos = b.node('ShaderNodeSeparateXYZ', (-1500, -4200))
    b.feed(d_pos.inputs['Vector'], b.node('GeometryNodeInputPosition', (-1700, -4200)).outputs['Position'])
    dense3, dk = capture(dense.outputs['Curve'],
                         [('Z', 'FLOAT', d_pos.outputs['Z']), ('Along', 'FLOAT', d_sp.outputs['Length']),
                          ('Total', 'FLOAT', b.node('GeometryNodeSplineLength', (-1500, -4350)).outputs['Length'])],
                         (-1300, -4000))
    plan = b.node('GeometryNodeSetPosition', (-1100, -3800))           # the path seen from above
    b.feed(plan.inputs['Geometry'], dense3)
    b.feed(plan.inputs['Position'], b.xyz(d_pos.outputs['X'], d_pos.outputs['Y'], 0.0, (-1300, -4400)))
    path_plan = plan.outputs['Geometry']
    pile_run = sub(b.node('GeometryNodeSplineLength', (-1100, -4000)).outputs['Length'], pile_size)
    pile_n = m('MAXIMUM', m('MINIMUM', m('ROUND', div(pile_run, m('MAXIMUM', I['Pile Spacing'], 0.01))),
                            m('FLOOR', div(pile_run, add(pile_size, mul(pile_gap, 2.0))))), 0.0)
    pile_res = b.node('GeometryNodeResampleCurve', (-900, -3800))
    api._set_menu_or_prop(pile_res, 'Mode', 'Count', 'mode', 'COUNT')
    b.feed(pile_res.inputs['Curve'], path_plan)
    b.feed(pile_res.inputs['Count'], pick(pile_on, add(pile_n, 1.0), 1.0))     # no piles: one point, dropped below
    pile_curve, pk = capture(pile_res.outputs['Curve'],
                             [('Index', 'FLOAT', b.node('GeometryNodeSplineParameter', (-900, -4000)).outputs['Index']),
                              ('Count', 'FLOAT', b.node('GeometryNodeSplineLength', (-900, -4150)).outputs['Point Count']),
                              ('Curve', 'INT', b.node('GeometryNodeCurveOfPoint', (-900, -4300)).outputs['Curve Index'])],
                             (-700, -3800))
    pile_pts = b.node('GeometryNodeCurveToPoints', (-500, -3800))
    api._set_menu_or_prop(pile_pts, 'Mode', 'Evaluated', 'mode', 'EVALUATED')
    b.feed(pile_pts.inputs['Curve'], pile_curve)

    def on_plan(factor, value, loc):
        n = b.node('GeometryNodeSampleCurve', loc)
        api._set_menu_or_prop(n, 'Mode', 'Factor', 'mode', 'FACTOR')
        n.use_all_curves = False
        n.data_type = 'FLOAT'
        b.feed(n.inputs['Curves'], path_plan)
        b.feed(n.inputs['Factor'], factor)
        b.feed(n.inputs['Curve Index'], pk['Curve'])
        b.feed(n.inputs['Value'], value)
        return n
    plan_total = on_plan(0.0, b.node('GeometryNodeSplineLength', (-500, -4200)).outputs['Length'], (-300, -4200)).outputs['Value']
    pile_step = div(sub(plan_total, pile_size), m('MAXIMUM', sub(pk['Count'], 1.0), 1.0))
    plan_along = pick(gt(pk['Count'], 1.5), add(mul(pile_size, 0.5), mul(pk['Index'], pile_step)), mul(plan_total, 0.5))
    plan_f = div(plan_along, m('MAXIMUM', plan_total, 1e-6))
    pile_at = on_plan(plan_f, dk['Along'], (-100, -4000))              # plan position and direction; distance along
    pile_along = pile_at.outputs['Value']
    pile_total = on_plan(plan_f, dk['Total'], (-100, -4300)).outputs['Value']
    pile_z = on_plan(plan_f, dk['Z'], (-100, -4600)).outputs['Value']
    pile_tan = pile_at.outputs['Tangent']
    # The widest the side gets over the pile's length and the deck rows either side of it (a flare is drawn straight
    # between rows), plus whatever stands out from the deck edge: the kerb, or a spaced post on it.
    reach = add(mul(pile_size, 0.5), m('MAXIMUM', I['Spacing'], 0.01))
    widest = width_at(pile_along, pile_total)
    for d in (mul(pile_size, -0.5), mul(pile_size, 0.5), mul(reach, -1.0), reach):
        widest = m('MAXIMUM', widest, width_at(add(pile_along, d), pile_total))
    beyond = m('MAXIMUM', mul(kw, rim), mul(gt(I['Post Spacing'], 1e-4), add(mul(kw, 0.5), mul(I['Post Size'], 0.5))))
    pile_out = add(add(add(mul(widest, 0.5), beyond), pile_gap), mul(pile_size, 0.5))
    pile_tall = m('MAXIMUM', add(I['Pile Height'], I['Pile Depth']), mul(I['Tile'], 0.02))
    pile_mid_z = add(add(pile_z, arch_at(pile_along, pile_total)), mul(sub(I['Pile Height'], I['Pile Depth']), 0.5))
    pile_side = b.vmath('NORMALIZE', b.vmath('CROSS_PRODUCT', (0.0, 0.0, 1.0), pile_tan))
    piles = []
    for sign, loc in ((1.0, -3800), (-1.0, -4100)):
        sp_ = b.node('GeometryNodeSetPosition', (300, loc))
        b.feed(sp_.inputs['Geometry'], pile_pts.outputs['Points'])
        b.feed(sp_.inputs['Position'], b.vmath('ADD', b.vmath('ADD', pile_at.outputs['Position'], scale(pile_side, mul(pile_out, sign))),
                                               b.xyz(0.0, 0.0, pile_mid_z, (100, loc - 150))))
        piles.append(sp_.outputs['Geometry'])
    pile_pts_all = b.join(piles, (500, -3900))
    # A pile with no point too near the landing pad, which stands on the end of the path.
    pad_at = b.node('GeometryNodeSampleCurve', (300, -4400))
    api._set_menu_or_prop(pad_at, 'Mode', 'Factor', 'mode', 'FACTOR')
    pad_at.use_all_curves = False
    b.feed(pad_at.inputs['Curves'], path_in)
    pad_at.inputs['Factor'].default_value = 1.0
    b.feed(pad_at.inputs['Curve Index'], pk['Curve'])
    to_pad = b.node('ShaderNodeSeparateXYZ', (500, -4400))
    b.feed(to_pad.inputs['Vector'], b.vmath('SUBTRACT', b.node('GeometryNodeInputPosition', (300, -4600)).outputs['Position'],
                                             pad_at.outputs['Position']))
    pad_len = b.node('ShaderNodeVectorMath', (900, -4400), operation='LENGTH')
    b.feed(pad_len.inputs['Vector'], b.xyz(to_pad.outputs['X'], to_pad.outputs['Y'], 0.0, (700, -4400)))
    flat_d = pad_len.outputs['Value']
    near_pad = mul(gt(I['Pad Radius'], 1e-4), lt(flat_d, add(add(I['Pad Radius'], pile_gap), mul(pile_size, 0.75))))
    # On a tight bend the inside of the deck can reach out to a pile: seen from above, a pile with any of nine points
    # of its square (corners, mid sides, centre) nearer the bridge than half the gap is left out.
    footprint_xyz = b.node('ShaderNodeSeparateXYZ', (300, -5300))
    b.feed(footprint_xyz.inputs['Vector'], b.node('GeometryNodeInputPosition', (100, -5300)).outputs['Position'])
    footprint = b.node('GeometryNodeSetPosition', (500, -5200))
    b.feed(footprint.inputs['Geometry'], b.join([bridge, switch.outputs['Output']], (300, -5200)))
    b.feed(footprint.inputs['Position'], b.xyz(footprint_xyz.outputs['X'], footprint_xyz.outputs['Y'], 0.0, (500, -5400)))
    here = b.node('ShaderNodeSeparateXYZ', (300, -5600))
    b.feed(here.inputs['Vector'], b.node('GeometryNodeInputPosition', (100, -5600)).outputs['Position'])
    here_flat = b.xyz(here.outputs['X'], here.outputs['Y'], 0.0, (500, -5600))
    pile_dir = b.vmath('NORMALIZE', b.vmath('CROSS_PRODUCT', pile_side, (0.0, 0.0, 1.0)))
    too_close = 0.0
    for u in (-1.0, 0.0, 1.0):
        for v in (-1.0, 0.0, 1.0):
            near = b.node('GeometryNodeProximity', (700 + 100 * u, -5600 + 100 * v), target_element='FACES')
            b.feed(near.inputs['Target' if 'Target' in near.inputs else 'Geometry'], footprint.outputs['Geometry'])
            at = b.vmath('ADD', here_flat, b.vmath('ADD', scale(pile_dir, mul(pile_size, 0.5 * u)),
                                                   scale(pile_side, mul(pile_size, 0.5 * v))))
            b.feed(near.inputs['Sample Position'], at)
            too_close = m('MAXIMUM', too_close, lt(near.outputs['Distance'], mul(pile_gap, 0.5)))
    # Inside a bend the piles of a side close up: one nearer the pile before it than a pile's diagonal and a gap is
    # left out too.
    before = b.node('GeometryNodeSampleIndex', (500, -5900), data_type='FLOAT_VECTOR', domain='POINT')
    b.feed(before.inputs['Geometry'], pile_pts_all)
    b.feed(before.inputs['Value'], here_flat)
    b.feed(before.inputs['Index'], m('MAXIMUM', sub(b.node('GeometryNodeInputIndex', (300, -5900)).outputs['Index'], 1.0), 0.0))
    gap_before = b.node('ShaderNodeVectorMath', (700, -5900), operation='DISTANCE')
    b.feed(gap_before.inputs['Vector'], here_flat)
    b.feed(gap_before.inputs['Vector_001'], before.outputs['Value'])
    crowded = mul(gt(pk['Index'], 0.5), lt(gap_before.outputs['Value'], add(mul(pile_size, 1.42), pile_gap)))
    too_close = m('MAXIMUM', too_close, crowded)
    clear_pad = b.node('GeometryNodeDeleteGeometry', (700, -3900), domain='POINT')
    b.feed(clear_pad.inputs['Geometry'], pile_pts_all)
    b.feed(clear_pad.inputs['Selection'], m('MAXIMUM', near_pad, too_close))
    pile_box = b.node('GeometryNodeMeshCube', (500, -4800))
    b.feed(pile_box.inputs['Size'], b.xyz(pile_size, pile_size, pile_tall, (300, -4900)))
    pile_uv = b.node('GeometryNodeStoreNamedAttribute', (700, -4800), data_type='FLOAT2', domain='CORNER')
    b.feed(pile_uv.inputs['Geometry'], pile_box.outputs['Mesh'])
    pile_uv.inputs['Name'].default_value = 'UVMap'
    b.feed(pile_uv.inputs['Value'], pile_box.outputs['UV Map'])
    box_nz = b.node('ShaderNodeSeparateXYZ', (700, -5000))
    b.feed(box_nz.inputs['Vector'], b.node('GeometryNodeInputNormal', (500, -5000)).outputs['Normal'])
    no_foot = b.node('GeometryNodeDeleteGeometry', (900, -4800), domain='FACE')       # the foot is under water
    b.feed(no_foot.inputs['Geometry'], pile_uv.outputs['Geometry'])
    b.feed(no_foot.inputs['Selection'], lt(box_nz.outputs['Z'], -0.5))
    pile_role = b.node('GeometryNodeStoreNamedAttribute', (1100, -4800), data_type='INT', domain='FACE')
    b.feed(pile_role.inputs['Geometry'], no_foot.outputs['Geometry'])
    pile_role.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(pile_role.inputs['Value'], m('ROUND', pick(gt(box_nz.outputs['Z'], 0.5), I['Deck Role'], I['Side Role'])))
    pile_inst = b.node('GeometryNodeInstanceOnPoints', (1100, -3900))
    b.feed(pile_inst.inputs['Points'], clear_pad.outputs['Geometry'])
    b.feed(pile_inst.inputs['Instance'], pile_role.outputs['Geometry'])
    pile_align = b.node('FunctionNodeAlignRotationToVector', (900, -4100))
    pile_align.axis = 'X'
    pile_align.pivot_axis = 'Z'
    b.feed(pile_align.inputs['Vector'], pile_tan)
    b.feed(pile_inst.inputs['Rotation'], pile_align.outputs['Rotation'])
    pile_real = b.node('GeometryNodeRealizeInstances', (1300, -3900))
    b.feed(pile_real.inputs['Geometry'], pile_inst.outputs['Instances'])
    pile_switch = b.node('GeometryNodeSwitch', (1500, -3900), input_type='GEOMETRY')
    b.feed(pile_switch.inputs['Switch'], gt(I['Pile Spacing'], 1e-4))
    b.feed(pile_switch.inputs['True'], pile_real.outputs['Geometry'])

    # ---- the landing pad (12) -----------------------------------------------------------------------------------
    # The Artisans start bridge's octagon pad at the far end, built onto the bridge rather than dropped over it (until
    # 12 a separate cylinder sat on the end of the path: n-gon caps, its back half through the deck). The pad is a
    # Pad Sides polygon of Pad Radius, its centre 0.75 of the radius past the end as the static Flared Bridge measured
    # it, cut square at the end row. Its rim is the bridge's own side section (kerb inner face, kerb top, outer face,
    # skirt rows) swept round the polygon from one deck edge to the other, so the kerbs run on round the pad and their
    # far-end caps go; its top (and, with Solid Underside, its bottom) is a fan of triangles from its centre to the rim
    # and the end row's own vertices, so everything welds and nothing ends on an edge. Polygon corners behind the end row, or
    # behind the centre and inside the deck's width, are left out, so the rim never folds back over the deck.
    endpoint = b.node('GeometryNodeSampleCurve', (450, -1900))
    api._set_menu_or_prop(endpoint, 'Mode', 'Factor', 'mode', 'FACTOR')
    b.feed(endpoint.inputs['Curves'], path_in)
    endpoint.inputs['Factor'].default_value = 1.0
    endpoint.use_all_curves = False
    E = endpoint.outputs['Position']
    S = b.vmath('NORMALIZE', b.vmath('CROSS_PRODUCT', (0.0, 0.0, 1.0), endpoint.outputs['Tangent']))
    F = b.vmath('CROSS_PRODUCT', S, (0.0, 0.0, 1.0))
    curve_total = b.node('GeometryNodeCurveLength', (450, -2100))
    b.feed(curve_total.inputs['Curve'], path_in)
    L_ = curve_total.outputs['Length']
    h_e = mul(width_at(L_, L_), 0.5)
    R_ = m('MAXIMUM', I['Pad Radius'], 1e-4)
    n_ = m('MAXIMUM', I['Pad Sides'], 3.0)
    c_ = mul(R_, 0.75)
    miter = div(1.0, m('COSINE', div(math.pi, n_)))
    pad_line = b.node('GeometryNodeMeshLine', (650, -1900))
    b.feed(pad_line.inputs['Count'], add(add(n_, 3.0), D))
    pidx = b.node('GeometryNodeInputIndex', (650, -2100)).outputs['Index']
    is_arc = lt(pidx, add(n_, 1.5))
    poly = mul(gt(pidx, 0.5), lt(pidx, add(n_, 0.5)))
    theta = sub(sub(math.pi, div(math.pi, n_)), div(mul(sub(pidx, 1.0), 2 * math.pi), n_))
    cos_t, sin_t = m('COSINE', theta), m('SINE', theta)
    jc = sub(pidx, add(n_, 2.0))                                     # chord point, 0 at -h_e to D at +h_e
    end_n = pick(follow, m('MINIMUM', columns(width_at(L_, L_)), D), D)
    end_lo = div(sub(D, end_n), 2.0)
    a_chord = pick(follow, column_a(jc, end_n), add(-1.0, div(mul(jc, 2.0), D)))
    corner = pick(lt(pidx, 0.5), 1.0, -1.0)
    fwd = mul(poly, add(c_, mul(R_, cos_t)))
    lat = pick(is_arc, pick(poly, mul(R_, sin_t), mul(corner, h_e)), mul(a_chord, h_e))
    o_f = mul(poly, mul(cos_t, miter))
    o_l = pick(poly, mul(sin_t, miter), mul(is_arc, corner))
    reach = add(h_e, kw)
    drop_poly = mul(poly, m('MAXIMUM', lt(fwd, mul(I['Tile'], 0.1)),
                            mul(lt(fwd, c_), lt(m('ABSOLUTE', lat), reach))))
    chord_end = m('MAXIMUM', lt(jc, add(end_lo, 0.5)), gt(jc, sub(add(end_lo, end_n), 0.5)))
    split_on = mul(I['Underside'], I['Split Underside'])
    drop_top = m('MAXIMUM', drop_poly, mul(sub(1.0, is_arc), chord_end))
    drop_bottom = m('MAXIMUM', drop_poly, mul(sub(1.0, is_arc), m('MAXIMUM', sub(1.0, split_on),
                                                                  mul(sub(1.0, rim), chord_end))))
    chord_camber = mul(mul(I['Camber'], sub(1.0, is_arc)), sub(1.0, mul(a_chord, a_chord)))

    def pad_point(out, zoff, loc):
        flat = b.vmath('ADD', scale(F, add(fwd, mul(o_f, out))), scale(S, add(lat, mul(o_l, out))))
        return b.vmath('ADD', b.vmath('ADD', E, flat), b.xyz(0.0, 0.0, zoff, loc))
    skirt_depth = mul(I['Skirt'], -1.0)
    pline, pc = capture(pad_line.outputs['Mesh'], [
        ('Top', 'VECTOR', pad_point(0.0, chord_camber, (850, -2300))),
        ('Bottom', 'VECTOR', pad_point(kw, skirt_depth, (850, -2450))),
        ('At', 'VECTOR', pad_point(0.0, 0.0, (850, -2600))),
        ('Out', 'VECTOR', b.vmath('ADD', scale(F, o_f), scale(S, o_l))),
        ('DropTop', 'FLOAT', drop_top), ('DropBottom', 'FLOAT', drop_bottom),
        ('DropArc', 'FLOAT', m('MAXIMUM', drop_poly, sub(1.0, is_arc)))], (1050, -1900))
    pcurve = b.node('GeometryNodeMeshToCurve', (1250, -1900))
    b.feed(pcurve.inputs['Mesh'], pline)

    def keep_points(drop, loc):
        n = b.node('GeometryNodeDeleteGeometry', loc, domain='POINT')
        b.feed(n.inputs['Geometry'], pcurve.outputs['Curve'])
        b.feed(n.inputs['Selection'], gt(drop, 0.5))
        return n.outputs['Geometry']

    def dot(a, c):
        n = b.node('ShaderNodeVectorMath', (0, 0), operation='DOT_PRODUCT')
        b.feed(n.inputs['Vector'], a)
        b.feed(api._socket_by_identifier(n.inputs, 'Vector_001'), c)
        return n.outputs['Value']
    fan_line = b.node('GeometryNodeMeshLine', (1250, -1500))
    fan_line.inputs['Count'].default_value = 2
    fan_prof = b.node('GeometryNodeMeshToCurve', (1450, -1500))
    b.feed(fan_prof.inputs['Mesh'], fan_line.outputs['Mesh'])
    fan_prof, fp = capture(fan_prof.outputs['Curve'], [('Hub', 'FLOAT', b.node('GeometryNodeInputIndex', (1250, -1650))
                                                         .outputs['Index'])], (1650, -1500))

    def pad_fill(drop, where, hub_z, up, role_value, loc):
        """A fan of triangles from the pad's centre to each edge of its outline (the rim's inner edge and the end
        row): a ribbon from the outline to its centre, whose inner edge the merge folds into one point. (Fill Curve
        cut a fine polygon into slivers with a corner on the far edge.)"""
        x0, y0 = loc
        outline = b.node('GeometryNodeSetSplineCyclic', (x0, y0))
        b.feed(outline.inputs['Geometry'], keep_points(drop, (x0 - 200, y0)))
        outline.inputs['Cyclic'].default_value = True
        ribbon = b.node('GeometryNodeCurveToMesh', (x0 + 200, y0))
        b.feed(ribbon.inputs['Curve'], outline.outputs['Geometry'])
        b.feed(ribbon.inputs['Profile Curve'], fan_prof)
        ribbon.inputs['Fill Caps'].default_value = False
        hub = b.vmath('ADD', b.vmath('ADD', E, scale(F, c_)), b.xyz(0.0, 0.0, hub_z, (x0 + 200, y0 - 400)))
        put = b.node('GeometryNodeSetPosition', (x0 + 400, y0))
        b.feed(put.inputs['Geometry'], ribbon.outputs['Mesh'])
        b.feed(put.inputs['Position'], vswitch(gt(fp['Hub'], 0.5), hub, where, (x0 + 300, y0 - 200)))
        nz = b.node('ShaderNodeSeparateXYZ', (x0 + 400, y0 - 200))
        b.feed(nz.inputs['Vector'], b.node('GeometryNodeInputNormal', (x0 + 300, y0 - 300)).outputs['Normal'])
        flip = b.node('GeometryNodeFlipFaces', (x0 + 600, y0))
        b.feed(flip.inputs['Mesh'], put.outputs['Geometry'])
        b.feed(flip.inputs['Selection'], (lt if up else gt)(on_faces(nz.outputs['Z'], (x0 + 500, y0 - 200)), 0.0))
        d = b.vmath('SUBTRACT', b.node('GeometryNodeInputPosition', (x0 + 400, y0 - 400)).outputs['Position'], E)
        u_ = add(L_, dot(d, F))
        v_ = dot(d, S)
        fuv = b.node('GeometryNodeStoreNamedAttribute', (x0 + 800, y0), data_type='FLOAT2', domain='CORNER')
        b.feed(fuv.inputs['Geometry'], flip.outputs['Mesh'])
        fuv.inputs['Name'].default_value = 'UVMap'
        b.feed(fuv.inputs['Value'], b.xyz(div(u_, I['Tile']), div(v_, I['Tile']), 0.0, (x0 + 600, y0 - 400)))
        frole = b.node('GeometryNodeStoreNamedAttribute', (x0 + 1000, y0), data_type='INT', domain='FACE')
        b.feed(frole.inputs['Geometry'], fuv.outputs['Geometry'])
        frole.inputs['Name'].default_value = 'ps1_surface_role'
        b.feed(frole.inputs['Value'], role_value)
        return frole.outputs['Geometry']
    pad_top = pad_fill(pc['DropTop'], pc['Top'], I['Camber'], True, I['Deck Role'], (1450, -1700))
    pad_bottom = pad_fill(pc['DropBottom'], pc['Bottom'], skirt_depth, False, I['Underside Role'], (1450, -2100))
    bottom_switch = b.node('GeometryNodeSwitch', (2700, -2100), input_type='GEOMETRY')
    b.feed(bottom_switch.inputs['Switch'], I['Underside'])
    b.feed(bottom_switch.inputs['True'], pad_bottom)
    # The rim: the side section (deck edge, kerb inner face, kerb top, outer face, skirt rows to the foot) swept round
    # the arc, each point placed at the arc point plus its offset outward (mitred at the polygon's corners) and up.
    arc, ac = capture(keep_points(pc['DropArc'], (1250, -2500)),
                      [('U', 'FLOAT', b.node('GeometryNodeSplineParameter', (1250, -2700)).outputs['Length'])],
                      (1450, -2500))
    rline = b.node('GeometryNodeMeshLine', (1250, -2900))
    b.feed(rline.inputs['Count'], add(skirt_steps, 4.0))
    rj = b.node('GeometryNodeInputIndex', (1250, -3100)).outputs['Index']
    r_out = pick(lt(rj, 1.5), 0.0, kw)
    r_z = pick(lt(rj, 0.5), 0.0, pick(lt(rj, 2.5), kh, mul(skirt_depth, div(m('MAXIMUM', sub(rj, 3.0), 0.0),
                                                                            skirt_steps))))
    r_unfold = pick(lt(rj, 1.5), mul(rj, kh), pick(lt(rj, 2.5), add(kh, kw), add(add(mul(kh, 2.0), kw), mul(r_z, -1.0))))
    rprof = b.node('GeometryNodeMeshToCurve', (1450, -2900))
    b.feed(rprof.inputs['Mesh'], rline.outputs['Mesh'])
    rprof, rc = capture(rprof.outputs['Curve'], [('O', 'FLOAT', r_out), ('Z', 'FLOAT', r_z), ('V', 'FLOAT', r_unfold)],
                        (1650, -2900))
    rsweep = b.node('GeometryNodeCurveToMesh', (1850, -2500))
    b.feed(rsweep.inputs['Curve'], arc)
    b.feed(rsweep.inputs['Profile Curve'], rprof)
    rsweep.inputs['Fill Caps'].default_value = False
    rpos = b.node('GeometryNodeSetPosition', (2050, -2500))
    b.feed(rpos.inputs['Geometry'], rsweep.outputs['Mesh'])
    b.feed(rpos.inputs['Position'], b.vmath('ADD', b.vmath('ADD', pc['At'], scale(pc['Out'], rc['O'])),
                                            b.xyz(0.0, 0.0, rc['Z'], (1850, -2800))))
    rflip = b.node('GeometryNodeFlipFaces', (2250, -2500))
    b.feed(rflip.inputs['Mesh'], rpos.outputs['Geometry'])
    ruv = b.node('GeometryNodeStoreNamedAttribute', (2450, -2500), data_type='FLOAT2', domain='CORNER')
    b.feed(ruv.inputs['Geometry'], rflip.outputs['Mesh'])
    ruv.inputs['Name'].default_value = 'UVMap'
    b.feed(ruv.inputs['Value'], b.xyz(div(add(L_, ac['U']), I['Tile']), div(rc['V'], I['Tile']), 0.0, (2250, -2800)))
    rnz = b.node('ShaderNodeSeparateXYZ', (2450, -2800))
    b.feed(rnz.inputs['Vector'], b.node('GeometryNodeInputNormal', (2350, -2900)).outputs['Normal'])
    rrole = b.node('GeometryNodeStoreNamedAttribute', (2650, -2500), data_type='INT', domain='FACE')
    b.feed(rrole.inputs['Geometry'], ruv.outputs['Geometry'])
    rrole.inputs['Name'].default_value = 'ps1_surface_role'
    b.feed(rrole.inputs['Value'], m('ROUND', pick(gt(on_faces(rnz.outputs['Z'], (2450, -3000)), 0.7), I['Deck Role'],
                                                  I['Side Role'])))
    pad_all = b.join([pad_top, bottom_switch.outputs['Output'], rrole.outputs['Geometry']], (2900, -1900))
    enabled = b.node('GeometryNodeSwitch', (3100, -1900), input_type='GEOMETRY')
    b.feed(enabled.inputs['Switch'], pad_on)
    b.feed(enabled.inputs['True'], pad_all)
    joined = b.join([bridge, switch.outputs['Output'], enabled.outputs['Output'], pile_switch.outputs['Output']], (900, 300))
    merge = b.node('GeometryNodeMergeByDistance', (1100, 300))
    b.feed(merge.inputs['Geometry'], joined)
    b.feed(merge.inputs['Distance'], mul(I['Tile'], 1e-4))
    # The merge removes faces left with two corners; one left with three in a line would have no area. None is
    # built that way, but never ship one.
    flat_faces = b.node('GeometryNodeDeleteGeometry', (1300, 300), domain='FACE')
    b.feed(flat_faces.inputs['Geometry'], merge.outputs['Geometry'])
    b.feed(flat_faces.inputs['Selection'],
           lt(b.node('GeometryNodeInputMeshFaceArea', (1100, 500)).outputs['Area'], mul(mul(I['Tile'], I['Tile']), 1e-7)))

    # Tint as the Flared Bridge lights it: 0.7 on the sides and underneath, up to 1.0 on level tops.
    normal = b.node('GeometryNodeInputNormal', (1100, -100)).outputs['Normal']
    nz = b.node('ShaderNodeSeparateXYZ', (1300, -100))
    b.feed(nz.inputs['Vector'], normal)
    light = mul(add(0.7, mul(0.3, m('MAXIMUM', on_faces(nz.outputs['Z'], (1500, -100)), 0.0))), I['Tint Scale'])
    tint = b.node('GeometryNodeStoreNamedAttribute', (1700, 300), data_type='FLOAT_COLOR', domain='CORNER')
    b.feed(tint.inputs['Geometry'], flat_faces.outputs['Geometry'])
    b.feed(tint.inputs['Name'], I['Tint Name'])
    comb = b.node('FunctionNodeCombineColor', (1500, -300))
    for channel in ('Red', 'Green', 'Blue'):
        b.feed(comb.inputs[channel], light)
    comb.inputs['Alpha'].default_value = 1.0
    b.feed(tint.inputs['Value'], comb.outputs['Color'])
    mat = b.node('GeometryNodeSetMaterial', (1900, 300))
    b.feed(mat.inputs['Geometry'], tint.outputs['Geometry'])
    b.feed(mat.inputs['Material'], I['Material'])
    flat = b.node('GeometryNodeSetShadeSmooth', (2100, 300))
    b.feed(flat.inputs['Geometry'], mat.outputs['Geometry'])
    flat.inputs['Shade Smooth'].default_value = False
    b.feed(go.inputs['Geometry'], flat.outputs['Geometry'])
    return ng


# ---------------------------------------------------------------------------
# Settings, kept on the curve object and pushed into the modifier
# ---------------------------------------------------------------------------

def deck_count(s):
    return s.deck_quads or max(1, round(s.width))


def material_for(context, s):
    st = context.scene.ps1_settings
    return st.atlas_material or core().ensure_preview_material(s.colour_attr, s.encoding)


def sync(ob, context=None):
    if not is_bridge(ob):
        return False
    mod = modifier(ob)
    if mod is None or not _valid(mod.node_group):
        return False
    context = context or bpy.context
    api = core()
    s = ob.ps1_live_bridge
    stored = mod.node_group.get('ps1_live_bridge')
    # A saved bridge keeps its stored group (and so its exact geometry) until it uses an option that group lacks.
    runs = any(sp.type == 'POLY' and len(sp.points) and all(p.radius < 1e-6 for p in sp.points)
               for sp in ob.data.splines) if ob.type == 'CURVE' else False
    if ((s.pad_radius>0 and stored==2) or (s.split_underside and stored<4) or (s.end_posts and stored<5)
            or (runs and stored < 7) or (s.skirt_rows > 1 and stored < 9) or (s.pile_spacing > 0 and stored < 10)):
        mod.node_group.use_fake_user=True
        mod.node_group=make_group()
    t = s.tile
    values = {'Pad Radius':s.pad_radius*t,'Pad Sides':s.pad_sides,'Width': s.width * t, 'Flare Width': max(s.flare_width, 0.0) * t,
              'Flare Start': s.flare_start * t, 'Flare End': s.flare_end * t, 'Arch': s.arch * t, 'Camber': s.camber * t,
              'Kerb Height': s.kerb_height * t, 'Kerb Width': s.kerb_width * t, 'Skirt': s.skirt * t,
              'Spacing': s.segment_length * t, 'Deck Quads': deck_count(s), 'Skirt Rows': s.skirt_rows,
              'Quads Follow Flare': not s.deck_quads,
              'Underside': s.underside,
              'Post Spacing': s.post_spacing * t, 'Post Height': s.post_height * t,
              'Post Size': s.post_size * t, 'Tile': t, 'Tint Scale': 0.5 if s.encoding == 'PS1' else 1.0,
              'Tint Name': s.colour_attr, 'Material': material_for(context, s),'Split Underside':s.split_underside,
              'End Posts': s.end_posts, 'End Post Length': s.end_post_length * t,
              'End Post Height': s.end_post_height * t, 'Pile Spacing': s.pile_spacing * t,
              'Pile Size': s.pile_size * t, 'Pile Height': s.pile_height * t, 'Pile Depth': s.pile_depth * t}
    ng = mod.node_group
    for name, value in values.items():
        ident=api._iface_identifier(ng,name)
        if ident is not None:api.gn_set(mod,ident,value)
    mod.show_viewport = s.preview
    mod.show_in_editmode = True
    mod.show_on_cage = False
    ob.update_tag()
    return True


def _update(self, context):
    if isinstance(self.id_data, bpy.types.Object):
        sync(self.id_data, context)


class PS1_LiveBridgeSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(default=False)
    pad_radius:FloatProperty(name='Landing Pad Radius (tiles)',default=0,min=0,max=50,update=_update,description='0: no end pad. A flat landing follows the end of the curve')
    pad_sides:IntProperty(name='Landing Sides',default=8,min=3,max=32,update=_update,
                          description='Sides of the round landing pad (Landing Pad Radius above 0)')
    width: FloatProperty(name='Width (tiles)', default=1.2, min=0.2, max=50.0, update=_update,
                         description='Deck width between the kerbs, away from the flared ends')
    flare_width: FloatProperty(name='Flare Width (tiles)', default=3.9, min=0.2, max=100.0, update=_update,
                               description='Deck width where a flared end meets the land')
    flare_start: FloatProperty(name='Flare at Start (tiles)', default=3.0, min=0.0, max=100.0, update=_update,
                               description='How far the flare runs in from the curve\'s first point. 0: no flare')
    flare_end: FloatProperty(name='Flare at End (tiles)', default=0.0, min=0.0, max=100.0, update=_update,
                             description='How far the flare runs in from the curve\'s last point. 0: no flare')
    arch: FloatProperty(name='Arch (tiles)', default=0.0, min=-10.0, max=10.0, update=_update,
                        description='Extra lift at the middle of the span; negative sags it like a rope bridge')
    camber: FloatProperty(name='Camber (tiles)', default=0.0, min=-2.0, max=2.0, update=_update,
                          description='Crown across the deck: the middle this much above the kerbs, as the Summer Forest '
                                      'causeway (0.38 over its width). Needs two or more Deck Quads Across to show')
    kerb_height: FloatProperty(name='Kerb Height (tiles)', default=0.2, min=0.0, max=10.0, update=_update,
                               description='How high the kerbs stand above the deck. 0: no kerbs')
    kerb_width: FloatProperty(name='Kerb Width (tiles)', default=0.15, min=0.0, max=10.0, update=_update,
                              description='Width of each kerb')
    skirt: FloatProperty(name='Skirt Depth (tiles)', default=0.5, min=0.0, max=50.0, update=_update,
                         description='How far the sides hang below the deck')
    skirt_rows: IntProperty(name='Skirt Rows', default=1, min=1, max=32, update=_update,
                            description='Faces down each side wall; add horizontal splits to tall skirts')
    underside: BoolProperty(name='Solid Underside', default=False, update=_update,
                            description='Close the bottom between the two skirts')
    split_underside: BoolProperty(name='Split Underside Like Deck',default=False,update=_update,
                                 description='Continue the top deck divisions onto the bottom, with matching rows and columns')
    segment_length: FloatProperty(name='Segment Length (tiles)', default=1.0, min=0.25, max=20.0, update=_update,
                                  description='Distance between deck rows along the curve (about one tile in Spyro)')
    deck_quads: IntProperty(name='Deck Quads Across', default=0, min=0, max=32, update=_update,
                            description='0: about one per tile of width, with more in pairs where a flare widens '
                                        'the deck (one at each side). A number: that many all along')
    post_spacing: FloatProperty(name='Posts Every (tiles)', default=0.0, min=0.0, max=100.0, update=_update,
                                description='Posts along both kerbs this far apart. 0: no posts')
    post_height: FloatProperty(name='Post Height (tiles)', default=1.0, min=0.05, max=20.0, update=_update,
                               description='How tall the posts along the kerbs stand')
    post_size: FloatProperty(name='Post Size (tiles)', default=0.25, min=0.02, max=5.0, update=_update,
                             description='Width of each square post')
    # Off by default so saved bridges keep their geometry; new bridges turn it on (see the add operators).
    end_posts: BoolProperty(name='End Posts', default=False, update=_update,
                            description='Raise each kerb into a post where the bridge meets the land, '
                                        'so the railing starts and ends on a solid block')
    end_post_length: FloatProperty(name='End Post Length (tiles)', default=0.3, min=0.05, max=5.0, update=_update,
                                   description='How far each end post runs along the kerb (at most 30% of the bridge)')
    end_post_height: FloatProperty(name='End Post Height (tiles)', default=0.5, min=0.0, max=10.0, update=_update,
                                   description='Height of the end posts above the deck. At or below the kerb height '
                                               'they are just the kerb')
    pile_spacing: FloatProperty(name='Piles Every (tiles)', default=0.0, min=0.0, max=100.0, update=_update,
                                description='Piles beside both sides about this far apart, standing in the water: a '
                                            'jetty (Add Jetty starts with them). 0: no piles')
    pile_size: FloatProperty(name='Pile Size (tiles)', default=0.2, min=0.02, max=5.0, update=_update,
                             description='Width of each square pile')
    pile_height: FloatProperty(name='Pile Above Deck (tiles)', default=0.1, min=0.0, max=10.0, update=_update,
                               description='How far each pile stands above the deck')
    pile_depth: FloatProperty(name='Pile Below Deck (tiles)', default=0.6, min=0.0, max=50.0, update=_update,
                              description='How far each pile reaches below the deck top: down to the water and into it')
    preview: BoolProperty(name='Live Surface', default=True, update=_update)
    attach_to: PointerProperty(name='Joins', type=bpy.types.Object,
                               description='The mesh this bridge was started from (Live Bridge from Edges). '
                                           'Bake can join the bridge into it and weld the ends')
    tile: FloatProperty(default=2.048, options={'HIDDEN'})
    quantum: FloatProperty(default=0.0, options={'HIDDEN'})
    colour_attr: StringProperty(default='Tint', options={'HIDDEN'})
    encoding: StringProperty(default='PS1', options={'HIDDEN'})


def enable(context, ob, tile=None):
    """Make a curve object a live bridge (its points are kept)."""
    api = core()
    s = ob.ps1_live_bridge
    s.enabled = False                 # no syncs while the settings are filled in
    st = context.scene.ps1_settings
    s.tile = api.tile_size(context) if tile is None else tile
    s.quantum = api.quantum(context) if st.snap else 0.0
    s.colour_attr = st.colour_attr
    s.encoding = st.encoding
    ob.data.dimensions = '3D'
    ob.data.twist_mode = 'Z_UP'
    mod = modifier(ob)
    if mod is None:
        mod = ob.modifiers.new(MOD, 'NODES')
        # at the top of the stack: added below the user's own modifiers (an Array, a Weld), by Repair Live
        # Bridge or on a selected curve, the bridge got no curve and showed nothing
        from . import live_curves
        live_curves.place_generators(ob, (mod,), 0)
    mod.node_group = make_group()
    from . import ps1_modifier_ui
    ps1_modifier_ui(mod)
    s.enabled = True
    ob['ps1_curve_kind'] = 'LIVE_BRIDGE'
    sync(ob, context)
    return ob


# ---------------------------------------------------------------------------
# Presets: starting settings (tiles) and a starting path; every value stays a live setting afterwards
# ---------------------------------------------------------------------------

# Settings each preset sets, by PS1_LiveBridgeSettings field; a field not named keeps its default.
_PLAIN = dict(flare_start=0.0, flare_end=0.0, arch=0.0, camber=0.0, post_spacing=0.0, pile_spacing=0.0,
              pad_radius=0.0, underside=False, split_underside=False, skirt_rows=1, segment_length=1.0)
PRESETS = {
    'DEFAULT': (
        "Default", "A kerbed deck 1.2 wide in one-tile segments, flaring to 3.9 over its first 3 tiles where it leaves "
        "the land, a skirt 0.5 deep and a post at each end of each kerb: the Live Bridge as it starts by default",
        dict(width=1.2, flare_width=3.9, flare_start=3.0, flare_end=0.0, kerb_height=0.2, kerb_width=0.15, skirt=0.5,
             segment_length=1.0, deck_quads=0, pad_radius=0.0, end_posts=True), ('STRAIGHT', 12.0)),
    'ARTISANS': (
        "Artisans Start Bridge (Spyro 1 Artisans)", "Spyro 1 Artisans start bridge, the static Flared Bridge's measured "
        "values: a deck 1.2 wide in one-tile segments flaring to 3.9 over its first 3 tiles, kerbs 0.2 high and 0.15 "
        "wide, a skirt 0.5 deep, no end posts, and an octagon landing pad of radius 0.9 at the far end with the kerbs "
        "carried round it. A new path is 12 tiles, rising 1.2 and bending 20 degrees",
        dict(_PLAIN, width=1.2, flare_width=3.9, flare_start=3.0, kerb_height=0.2, kerb_width=0.15, skirt=0.5,
             deck_quads=0, pad_radius=0.9, pad_sides=8, end_posts=False), ('BEND', 12.0, 20.0, 1.2)),
    'JETTY': (
        "Jetty", "A plank jetty as Add Jetty starts it: a deck 2 wide, one quad per tile, no kerbs, sides 0.2 deep with "
        "the underside closed, piles beside both sides every 3 tiles (0.2 thick, 0.1 above the deck, 0.4 below its "
        "underside) and a new path 5 tiles long ramping up 0.5 from the ground over its first tile",
        dict(_PLAIN, width=2.0, deck_quads=2, kerb_height=0.0, kerb_width=0.0, skirt=0.2, underside=True,
             split_underside=True, end_posts=False, pile_spacing=3.0, pile_size=0.2, pile_height=0.1, pile_depth=0.6),
        ('JETTY', 5.0, 0.5, 1.0)),
    'PLANK': (
        "Plank", "A narrow plain deck: 0.6 wide, one quad across, no kerbs, posts or flare, a thin 0.15 edge below it. "
        "A walk across a gap, or the boards of a rope bridge with Arch set below 0",
        dict(_PLAIN, width=0.6, deck_quads=1, kerb_height=0.0, kerb_width=0.0, skirt=0.15, end_posts=False),
        ('STRAIGHT', 8.0)),
}
PRESET_ITEMS = [(k, v[0], v[1]) for k, v in PRESETS.items()]


def apply_preset(ob, key, context=None):
    """Set a live bridge's settings to a preset's (its path is left alone)."""
    s = ob.ps1_live_bridge
    was = s.enabled
    s.enabled = False                       # fill in without a sync per value
    for name, value in PRESETS[key][2].items():
        setattr(s, name, value)
    s.enabled = was
    sync(ob, context)


def preset_path(key, length=0.0):
    """(points in tiles, corners) of a preset's starting path: along +X from the cursor, as Add Live Bridge draws
    it. `length` 0 keeps the preset's own. Corners: every point a corner (Vector handles), as a jetty's ramp is."""
    kind, own, *rest = PRESETS[key][3]
    n = length or own
    if kind == 'JETTY':
        from .kitpieces import jetty_path
        return [(y, -x, z) for x, y, z in jetty_path(n, *rest)], True
    if kind == 'BEND':
        bend, rise = math.radians(rest[0]), rest[1]
        R = n / bend
        return [(R * math.sin(bend * f), R * (1.0 - math.cos(bend * f)), rise * f)
                for f in (0.0, 1 / 3, 2 / 3, 1.0)], False
    return [(0.0, 0, 0), (n / 3, 0, 0), (2 * n / 3, 0, 0), (n, 0, 0)], False


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

def _other_live_piece(ob):
    """True when `ob`'s curve drives another kind of live piece (a room, cave, tunnel, stairs, fence...): Use Selected
    Curve must not turn it into a bridge path."""
    from .live_curves_ops import LIVE_MARKERS
    return any(m.type == 'NODES' and m.node_group is not None
               and any(m.node_group.get(key) is not None for key in LIVE_MARKERS) for m in ob.modifiers)


class PS1_OT_live_bridge_add(bpy.types.Operator):
    """Add a live bridge on a curve: move, extrude or raise the curve's points and the bridge follows.
With a curve selected, that curve becomes the bridge's path instead"""
    bl_idname = 'ps1.live_bridge_add'
    bl_label = 'Add Live Bridge'
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name='Start As', items=PRESET_ITEMS, default='DEFAULT',
                         description='The settings (and a new path\'s shape) the bridge starts with; every one stays '
                                     'a live setting in the sidebar')
    use_selected: BoolProperty(name='Use Selected Curve', default=True,
                               description='Turn the active curve into the bridge\'s path (its points are kept)')
    length: FloatProperty(name='Length (tiles)', default=0.0, min=0.0, max=500.0,
                          description='Length of a new bridge\'s path. 0: the preset\'s own (12 tiles; Jetty 5, '
                                      'Plank 8)')
    end_posts: BoolProperty(name='End Posts', default=True,
                            description='Default preset: start and end each kerb on a post instead of an open end')
    edit: BoolProperty(name='Start in Edit Mode', default=True,
                       description="Go into Edit Mode on the bridge's path straight away, to move or extend its points")

    @classmethod
    def poll(cls, context):
        if context.mode in {'OBJECT', 'EDIT_CURVE'}:
            return True
        cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
        return False

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, 'preset')
        layout.prop(self, 'use_selected')
        layout.prop(self, 'length')
        if self.preset == 'DEFAULT':
            layout.prop(self, 'end_posts')
        layout.prop(self, 'edit')

    def execute(self, context):
        from . import live_curves
        api = core()
        active = context.active_object
        reuse = (self.use_selected and active is not None and active.type == 'CURVE' and active.library is None
                 and active.data.library is None and not is_bridge(active))
        other = reuse and not active.ps1_spline_shape.enabled and _other_live_piece(active)
        if other:
            reuse = False                   # a Live Room's plan or a cave's guide is not a path to take over
        if reuse and active.ps1_spline_shape.enabled:
            self.report({'WARNING'}, 'The active curve is already a live wall, cliff or mountain. Untick Use Selected Curve to '
                                    'add a new bridge, or select a plain curve')
            return {'CANCELLED'}
        api._to_object_mode(context)
        with BuildSession(context) as session:
            t = api.tile_size(context)
            if reuse:
                ob = active
                live_curves.clear_curve_kind(context, ob)
            else:
                pts, corners = preset_path(self.preset, self.length)
                data = live_curves.new_bezier_curve('Bridge Path', [[p + (1,) for p in pts]], t)
                ob = bpy.data.objects.new('Jetty' if self.preset == 'JETTY' else 'Live Bridge', data)
                api._link(context, ob)
                ob.matrix_world = api._cursor_matrix(context)
                for sp in data.splines:
                    for k, p in enumerate(sp.bezier_points):
                        if corners:
                            p.handle_left_type = p.handle_right_type = 'VECTOR'
                        p.select_control_point = p.select_left_handle = p.select_right_handle = (
                            k == len(pts) - (1 if corners else 2))
            api._activate(context, ob)
            enable(context, ob)
            apply_preset(ob, self.preset, context)
            if self.preset == 'DEFAULT':
                ob.ps1_live_bridge.end_posts = self.end_posts
            if self.preset == 'JETTY':
                ob['ps1_jetty'] = True
            session.commit()
        if self.edit:
            bpy.ops.object.mode_set(mode='EDIT')
        if other:
            self.report({'INFO'}, f'{active.name} is a live piece, so its curve was left alone and a new bridge added')
        self.report({'INFO'}, f'{ob.name}: live bridge. G moves points (curve it), E extends it, '
                              'settings are in the sidebar')
        return {'FINISHED'}


def _edge_anchor(chain, M, t):
    """(middle point, outward plan direction or None, length) of one selected edge chain, in world space.
    Outward is away from the faces the chain borders (off the ledge); None for loose edges. A run that turns a
    corner is refused (Stairs; Live Bridge from Edges uses _edge_run and can make a transition)."""
    run = _edge_run(chain, M, t)
    if run['bend'] is not None:
        raise run['bend']
    return run['mid'], run['outward'], run['width'], run['edges']


def _edge_run(chain, M, t):
    """One selected edge chain in world space: 'mid' (the middle of the straight line across its ends), 'outward'
    (level, away from the faces it borders; None for loose edges), 'width' (straight across), 'edges', 'points'
    (its vertices in order), 'bend' (None, or the Refuse to raise when it turns a corner) and 'sided' (True when
    its faces lie on one side of it in plan, so 'outward' is a real way off the land: an edge inside a floor, or
    the top of a free-standing wall, has none)."""
    from . import edit_common as E
    verts, cyclic, faces_left = chain
    if cyclic:
        raise E.Refuse('The selected edges form a closed loop. Select an open run of edges along one side of the ledge '
                       '(Edge Select, 2)')
    W = [M @ v.co for v in verts]
    along = E.cumulative(W)
    total = along[-1]
    if total < 0.05 * t:
        raise E.Refuse(f'The selected edges are too short to build from ({total / t:.2f} tiles). Select a longer run of '
                       f'edges along the ledge')
    run = E.flat(W[-1] - W[0])
    if run.length < 1e-6:
        raise E.Refuse('The selected edges come back to where they started, seen from above. Select a run along one side '
                       'of the ledge only')
    # A bridge or flight end is a straight line across the deck. A run that turns a corner (round a polygonal
    # ledge) cannot be its end: the deck came out as wide as the run's length, its end line ran through the
    # corner vertex, and nothing but that one vertex met the land. Refuse it rather than build that.
    across = run.normalized()
    bend = max(abs(E.flat(w - W[0]).dot(Vector((-across.y, across.x, 0.0)))) for w in W)
    refuse = None
    if bend > max(0.1 * t, 0.02 * run.length):
        refuse = E.Refuse(f'The selected edges turn a corner ({bend / t:.2f} tiles off a straight line). A stair or '
                          f'bridge end is straight: select the edges along one straight side only (Live Bridge from '
                          f'Edges can make a Transition instead)')
    # A run that doubles back across itself (three sides of a room, a U round a notch) can be no end at all, not even
    # through a Transition: the end row would fold over itself (the live sweep's "two runs on one loop", which the
    # selection joins into one such run). Refused whatever Transition says.
    fold = None
    span_at = [E.flat(w - W[0]).dot(across) for w in W]
    if refuse is not None and any(b < a - 0.05 * t for a, b in zip(span_at, span_at[1:])):
        fold = E.Refuse('The selected edges turn back on themselves (round two corners, like three sides of a room), so '
                        'no stair or bridge end can follow them. Select the edges along one straight side, or one run on each '
                        'side of the gap with unselected edges between them')
    right = Vector((run.y, -run.x, 0.0)).normalized()
    has_faces = any(f for v in verts for f in v.link_faces)
    outward = (right if faces_left else -right) if has_faces else None
    return {'mid': (W[0] + W[-1]) / 2, 'outward': outward, 'width': run.length, 'edges': len(W) - 1,
            'points': W, 'bend': refuse, 'fold': fold, 'sided': has_faces and E.faces_side(verts, False, M) != 0}


def _tightest_bend(a, b, c, d, steps=48):
    """The smallest turning radius in plan of the cubic Bezier a, b, c, d (inf when straight)."""
    from . import edit_common as E
    pts = []
    for i in range(steps + 1):
        u = i / steps
        v = 1.0 - u
        pts.append(E.flat(a * v * v * v + b * 3 * v * v * u + c * 3 * v * u * u + d * u * u * u))
    least = float('inf')
    for p, q, r in zip(pts, pts[1:], pts[2:]):
        e1, e2 = q - p, r - q
        if e1.length < 1e-9 or e2.length < 1e-9:
            continue
        turn = e1.angle(e2, 0.0)
        if turn > 1e-6:
            least = min(least, (e1.length + e2.length) * 0.5 / turn)
    return least


def _facing(run, other, least=0.02):
    """True when `run` looks across the gap at `other`: its outward side points towards the other run's middle, in
    plan (by more than about a degree). A run with no outward side (loose edges, an edge inside a floor) passes."""
    from . import edit_common as E
    if run['outward'] is None or not run['sided']:
        return True
    to = E.flat(other['mid'] - run['mid'])
    return to.length < 1e-9 or run['outward'].dot(to.normalized()) > least


CROSS = 0.3     # the least an edge of a bridge's end crosses the deck, for its length (an edge along the way: 0)


def _crossing_part(chain, M, direction):
    """(chain, edges left out) for a bridge end leaving along `direction` (level, unit): the stretch of the run whose
    edges all cross the deck the same way, each by at least CROSS of its length, the widest such stretch. An edge
    running along the bridge's way (the legs of a U round a notch) or up a wall gave the end row a column with no
    width, and the end folded over (chains 3 and 54 of the live chain sweep, seed 13). The whole chain when every
    edge crosses, or when none does (the run is refused or built as before)."""
    from . import edit_common as E
    verts, cyclic, faces_left = chain
    if cyclic or len(verts) < 3:
        return chain, 0
    right = Vector((direction.y, -direction.x, 0.0))
    W = [M @ v.co for v in verts]
    best, widest = None, 0.0
    for sign in (1.0, -1.0):
        i = 0
        while i < len(W) - 1:
            j, width = i, 0.0
            while j < len(W) - 1:
                e = W[j + 1] - W[j]
                across = E.flat(e).dot(right) * sign
                if e.length < 1e-9 or across < CROSS * e.length:
                    break
                width += across
                j += 1
            if j > i and width > widest + 1e-9:
                best, widest = (i, j), width
            i = max(j, i + 1)
    if best is None or best == (0, len(W) - 1):
        return chain, 0
    i, j = best
    return (verts[i:j + 1], cyclic, faces_left), (len(W) - 1) - (j - i)


def _straight_part(chain, M, t):
    """(chain, edges left out) for a run that turns a corner where no end can follow it (a Stair Flight with
    Transition off, a Stepped Walk): its longest straight stretch, by width across, held to _edge_run's own
    test (no vertex off the line across its ends by more than a tenth of a tile or 2% of that line); of two as wide
    (the sides of a U round a square floor), the one nearer the middle of the run. None when no stretch a tile wide
    is straight."""
    from . import edit_common as E
    verts, cyclic, faces_left = chain
    if cyclic or len(verts) < 3:
        return None
    W = [M @ v.co for v in verts]
    centre = (len(W) - 1) / 2
    best, widest = None, 0.0
    for i in range(len(W) - 1):
        for j in range(len(W) - 1, i, -1):
            run = E.flat(W[j] - W[i])
            width = run.length
            if width < widest - 1e-6 * t:
                continue
            across = run.normalized()
            side = Vector((-across.y, across.x, 0.0))
            if max(abs(E.flat(w - W[i]).dot(side)) for w in W[i:j + 1]) <= max(0.1 * t, 0.02 * width):
                if (best is None or width > widest + 1e-6 * t
                        or abs((i + j) / 2 - centre) < abs(sum(best) / 2 - centre)):
                    best, widest = (i, j), max(width, widest)
                break
    if best is None or widest < t:
        return None
    i, j = best
    return (verts[i:j + 1], cyclic, faces_left), (len(W) - 1) - (j - i)


def _middle_part(chain, most):
    """(chain, edges left out): the `most` edges in the middle of a run with more (a Stair Flight's end follows a
    bent run vertex for vertex, one column per edge, and has at most 12 columns)."""
    verts, cyclic, faces_left = chain
    edges = len(verts) - 1
    if cyclic or edges <= most:
        return chain, 0
    start = (edges - most) // 2
    return (verts[start:start + most + 1], cyclic, faces_left), edges - most


def _facing_parts(chains, M, direction, t):
    """The stretches of two straight runs that lie across from each other, seen along `direction` (the way
    the bridge crosses): ([chain, chain], [(edges kept, edges), ...]), or None when they overlap by less than half a
    tile, a run's kept stretch is not one piece, or the whole runs already lie across from each other. Two ledges
    facing each other off-centre (3 edges across from 5, or two runs staggered by a tile) made a bridge aimed middle
    to middle, square to both, an S-bend too tight for its width over a short gap; across the overlap it goes
    straight, and its ends still weld edge for edge."""
    right = Vector((direction.y, -direction.x, 0.0))
    if right.length < 1e-9:
        return None
    right.normalize()
    across = [[(M @ v.co).dot(right) for v in chain[0]] for chain in chains]
    lo, hi = max(min(a) for a in across), min(max(a) for a in across)
    if hi - lo < 0.5 * t:
        return None
    eps = 1e-3 * t
    parts, kept = [], []
    for (verts, cyclic, faces_left), a in zip(chains, across):
        keep = [i for i, x in enumerate(a) if lo - eps <= x <= hi + eps]
        if len(keep) < 2 or keep != list(range(keep[0], keep[-1] + 1)):
            return None
        parts.append((verts[keep[0]:keep[-1] + 1], cyclic, faces_left))
        kept.append((keep[-1] - keep[0], len(verts) - 1))
    if all(k == n for k, n in kept):
        return None
    return parts, kept


def _front(run, direction):
    """The bridge end for a run, travelling `direction` (level, unit) away from it: on the straight line across
    the run's ends, moved out to its furthest vertex so the deck never lies over the land; and the run's vertices
    ordered right to left looking along `direction`, as the deck's columns go."""
    mid, W = run['mid'], run['points']
    ahead = max(0.0, max((w - mid).dot(direction) for w in W))
    right = Vector((direction.y, -direction.x, 0.0))
    order = W if (W[0] - W[-1]).dot(right) >= 0 else list(reversed(W))
    return mid + direction * ahead, order


def _landing_columns(order, columns):
    """Match the denser end without skipping a break in height on the shorter run."""
    points = list(order)
    while len(points) <= columns:
        i = max(range(1, len(points)), key=lambda j: (points[j] - points[j - 1]).length_squared)
        points.insert(i, points[i - 1].lerp(points[i], .5))
    return points


class PS1_OT_live_bridge_from_edges(bpy.types.Operator):
    """Start a live bridge on the selected ledge edges, as wide as they are and leading off the land.
Transition follows height changes across a bank with Match Edge Width on.
Select one run of edges: the bridge leads straight out, its far end ready to move (G). Select two runs, one
on each side: it spans from one to the other, leaving and arriving square to both. Bake can weld it into this mesh"""
    bl_idname = 'ps1.live_bridge_from_edges'
    bl_label = 'Live Bridge from Edges'
    bl_options = {'REGISTER', 'UNDO'}

    length: FloatProperty(name='Length (tiles)', default=8.0, min=1.0, max=500.0,
                          description='With one run of edges: how far the bridge leads out')
    underside: BoolProperty(name='Solid Underside', default=True,
                            description='Close the bottom between the skirts, as the original bridges are built; '
                                        'a bridge arriving at a cliff then seats its soffit in the cliff face')
    split_underside: BoolProperty(name='Split Underside Like Deck', default=True,
                                  description='Carry the deck columns onto the underside, as Artisans\' bridge does '
                                              '(one soffit quad per deck quad); the soffit then seats edge for edge')
    end_posts: BoolProperty(name='End Posts', default=True,
                            description='Start and end each kerb on a post where it meets the land, instead of '
                                        'an open, paper-thin end')
    match_width: BoolProperty(name='Match Edge Width', default=True,
                              description='Make the deck exactly as wide as the selected edges, with one deck '
                                          'quad per edge, so its ends weld to them cleanly')
    flip: BoolProperty(name='Lead the Other Way', default=False,
                       description='With one run of edges: lead onto the land instead of off it')
    transition: BoolProperty(name='Transition', default=True,
                             description='Follow corners and, with Match Edge Width on, changes in height across '
                                         'the bank. On sloping banks a new bridge can lengthen its end posts for a gentler entry. Off uses a straight, level end')
    edit: BoolProperty(name='Edit the Curve', default=True,
                       description='Go into the bridge curve\'s Edit Mode with the far end selected (one run of edges)')

    @classmethod
    def poll(cls, context):
        from . import edit_common as E
        return E.edit_poll(context, cls)

    @edit_only
    def execute(self, context):
        return self._build(context)

    def _build(self, context, straight=None, facing=None, too_tight=None):
        """The bridge from the selected runs. `straight`: the second try, when a bent run's Transition end would
        fold over itself, off the run's longest straight side, with what the first try would have made. `facing`:
        the try across where two runs face each other, (chains, kept, how tight the bend was), when aimed
        middle to middle the bridge would bend too tight for its width. `too_tight`: what the bridge, built,
        left on the inside of a bend close to its width with the kerbs (T-junctions where their edges bunched): the
        bend is then treated as too tight."""
        from . import edit_common as E
        api = core()
        src = context.edit_object or context.active_object
        bm = bmesh.from_edit_mesh(src.data)
        M = src.matrix_world
        def check(runs):
            for r in runs:
                if r['fold'] is not None:
                    raise r['fold']
                if r['bend'] is not None and not self.transition:
                    raise r['bend']
            if len(runs) == 2 and runs[1]['bend'] is not None and runs[1]['edges'] != runs[0]['edges']:
                raise E.Refuse(f'The far run turns a corner and has {runs[1]["edges"]} edges to the near run\'s '
                               f'{runs[0]["edges"]}: a transition needs the same number at both ends (or a straight '
                               f'far run)')

        try:
            t = E.tile_of(context, src)
            chains = E.selected_chains(bm, M) if facing is None else list(facing[0])
            if len(chains) > 2:
                raise E.Refuse(f'Select one or two runs of edges (this selection has {len(chains)})')
            runs = [_edge_run(c, M, t) for c in chains]
            straightened = []
            count_held = False
            # a run that turns a corner with Transition off, or turns back on itself (a U round a notch, which
            # no end can follow): built off its longest straight side, a tile wide or more, as Stairs from Edges
            # does; refused only when it has none
            for i, (c, r) in enumerate(zip(chains, runs)):
                if r['bend'] is not None and (not self.transition or r['fold'] is not None or straight):
                    found = _straight_part(c, M, t)
                    if found is not None:
                        held = _edge_run(found[0], M, t)
                        if held['bend'] is None and held['fold'] is None:
                            chains[i], runs[i] = found[0], held
                            straightened.append((f'{held["edges"]} of {r["edges"]}', r['fold'] is not None))
                    if straight and runs[i]['bend'] is not None:
                        raise E.Refuse(f'This edge run would make a bridge with {straight}, and it has no straight '
                                       f'side a tile wide to build off instead. Select a shorter or straighter run; '
                                       f'the level was left unchanged')
            # (refused) a far run that turns a corner with another number of edges than the near run, which no
            # transition can loft to: its longest straight side, as with Transition off
            if len(runs) == 2 and runs[1]['bend'] is not None and runs[1]['edges'] != runs[0]['edges']:
                found = _straight_part(chains[1], M, t)
                if found is not None:
                    held = _edge_run(found[0], M, t)
                    if held['bend'] is None and held['fold'] is None:
                        straightened.append((f'{held["edges"]} of {runs[1]["edges"]}', False))
                        chains[1], runs[1] = found[0], held
                        count_held = True
            check(runs)
        except (E.Refuse, ValueError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}

        def lay_out(runs):
            """(anchors, p0, out0, w0, n0, p3, w3, d0, d3, span) for the runs, or None after saying why not."""
            anchors = [(r['mid'], r['outward'], r['width'], r['edges']) for r in runs]
            (p0, out0, w0, n0) = anchors[0]
            p3 = None
            if len(anchors) == 2:
                (p3, out3, w3, n3) = anchors[1]
                span = (p3 - p0).length
                if E.flat(p3 - p0).length < 0.5 * t:
                    self.report({'WARNING'}, 'The two runs are on top of each other, seen from above. Select one run on each side of '
                                        'the gap the bridge should cross')
                    return None
                if not (_facing(runs[0], runs[1]) and _facing(runs[1], runs[0])):
                    # the bridge would turn back over the land it leaves, or arrive through the land it lands on
                    self.report({'WARNING'}, 'The two runs do not face each other across a gap, so the bridge would pass '
                                        'through the level or lie on it. Select one run on each side of the gap the '
                                        'bridge should cross, each on the edge that looks across it at the other')
                    return None
                to3 = E.flat(p3 - p0).normalized()
                d0 = out0 if out0 is not None and out0.dot(to3) > 0 else to3
                d3 = out3 if out3 is not None and out3.dot(-to3) > 0 else -to3
            else:
                d0 = out0 if out0 is not None else Vector((1.0, 0.0, 0.0))
                if self.flip:
                    d0 = -d0
                span = self.length * t
                d3 = -d0
                w3 = w0
            return anchors, p0, out0, w0, n0, p3, w3, d0, d3, span

        laid = lay_out(runs)
        if laid is None:
            return {'CANCELLED'}
        # the end follows only the edges that cross the deck: an edge along the bridge's way (a U round a notch)
        # or up a wall is left out, and the end laid out again from what is left
        parts = [_crossing_part(c, M, d) for c, d in zip(chains, (laid[7], laid[8]))]
        left_out = sum(n for _part, n in parts)
        if left_out:
            chains = [part for part, _n in parts]
            try:
                runs = [_edge_run(c, M, t) for c in chains]
                check(runs)
            except (E.Refuse, ValueError) as exc:
                self.report({'WARNING'}, str(exc))
                return {'CANCELLED'}
            laid = lay_out(runs)
            if laid is None:
                return {'CANCELLED'}
        anchors, p0, out0, w0, n0, p3, w3, d0, d3, span = laid
        bent = [r['bend'] is not None for r in runs]
        # A run that is straight in plan can still tilt or crest across the deck.
        # Use a stored end row just as for a corner. The guide and the landing
        # stay separate until Bake, including when one end needs extra columns.
        graded = [self.match_width and self.transition and
                  max(p.z for p in r['points']) - min(p.z for p in r['points']) > .0002 * t
                  for r in runs]
        # The lower skirt seats against a solid cliff in a separate step.
        # Only open banks need to bypass lattice rounding at the deck edge.
        open_ends = sum(1 << i for i, (verts, _, _) in enumerate(chains)
                        if all(bm.edges.get((v, w)).is_boundary for v, w in zip(verts, verts[1:])))
        if any(graded):
            n0 = max(r['edges'] for r in runs)
            if n0 > 32:
                self.report({'WARNING'}, 'A sloping landing can follow up to 32 edges. Select a shorter run.')
                return {'CANCELLED'}
        stored = []
        if bent[0] or graded[0]:
            p0, order = _front(runs[0], d0)
            stored.append((order, 0.0))
        if len(anchors) == 2:
            if bent[1] or graded[1]:
                p3, order = _front(runs[1], d3)
                stored.append((list(reversed(order)), 1.0))     # right to left looking along the bridge's travel
            span = (p3 - p0).length
        else:
            p3 = p0 + d0 * span
        if any(graded):
            stored = [(_landing_columns(order, n0), which) for order, which in stored]
        hand = span / 3
        near = False
        if len(anchors) == 2:
            # the path's tightest bend in plan must leave room for half the deck on its inside, or the inner kerb and
            # skirt fold over themselves (two runs facing each other round a corner, close together)
            tight = _tightest_bend(p0, p0 + d0 * hand, p3 + d3 * hand, p3)       # as the curve below has it
            half = max(w0, w3) * 0.5
            # a steep climb over a short gap: handles a third of the slanted span reach past each other in
            # plan, so the path ran on past the far run and came back to it (a fold the check read as a bend no
            # wider than a hair); held to a third of the gap across, the path goes over without turning back
            across = E.flat(p3 - p0).dot(d0)
            if tight < half * 1.05 and across > 1e-6 and 2 * hand > across:
                held = across / 3
                if _tightest_bend(p0, p0 + d0 * held, p3 + d3 * held, p3) >= half * 1.05:
                    hand, tight = held, _tightest_bend(p0, p0 + d0 * held, p3 + d3 * held, p3)
            # the kerbs stand a Kerb Width beyond the deck's edge: on the inside of a bend that only just
            # clears the kerbs their outer edges bunch to a hair apart and can leave T-junctions (2 of 150 two-floor
            # bridges, seed 2). How near is too near depends on where the rings fall, so a bend this close is built,
            # checked, and treated as too tight only when it leaves a fault
            kerb = PS1_LiveBridgeSettings.bl_rna.properties['kerb_width'].default * t
            near = tight < (half + kerb) * 1.3
            if tight < half * 1.05 or too_tight:
                # two straight runs facing each other off-centre: straight across where they overlap
                if facing is None and not any(bent):
                    found = _facing_parts(chains, M, d0, t)
                    if found is not None:
                        return self._build(context, straight=straight, facing=(found[0], found[1], tight))
                right = Vector((d0.y, -d0.x, 0.0))
                aside = abs((p3 - p0).dot(right.normalized())) if right.length > 1e-9 else 0.0
                gap = abs(E.flat(p3 - p0).dot(d0))
                self.report({'WARNING'}, f'The bridge would bend round a corner {tight / t:.2f} tiles tight, but it is '
                                         + (f'{2 * (half + kerb) / t:.2f} tiles wide with its kerbs, so they would '
                                            f'bunch on the inside of the bend, leaving {too_tight}' if too_tight else
                                            f'{2 * half / t:.2f} tiles wide, so its inside would fold over itself')
                                         + (f' (the runs\' middles are {aside / t:.2f} tiles apart sideways across a '
                                            f'{gap / t:.2f}-tile gap, and they hardly face each other)'
                                            if aside > 0.25 * t else '')
                                         + '. Select runs that face each other across the gap, further apart, or '
                                           'narrower runs')
                return {'CANCELLED'}
        bpy.ops.object.mode_set(mode='OBJECT')
        with BuildSession(context) as session:
            data = bpy.data.curves.new('Bridge Path', 'CURVE')
            data.dimensions = '3D'
            sp = data.splines.new('BEZIER')
            sp.bezier_points.add(1)
            a, b_ = sp.bezier_points
            for pt, co, d in ((a, p0, d0), (b_, p3, -d3)):
                pt.handle_left_type = pt.handle_right_type = 'ALIGNED'
                pt.co = co - p0
                pt.handle_left = co - p0 - d * hand
                pt.handle_right = co - p0 + d * hand
            for order, which in stored:
                rail = data.splines.new('POLY')
                rail.points.add(len(order) - 1)
                for pt, co in zip(rail.points, order):
                    local = co - p0
                    pt.co = (local.x, local.y, local.z, 1.0)
                    pt.radius = 0.0                      # marks a stored run: no real bridge path has radius 0
                    pt.tilt = which                      # 0 the start's run, 1 the end's
            ob = bpy.data.objects.new(src.name + ' Bridge', data)
            for coll in src.users_collection:
                coll.objects.link(ob)
            if not ob.users_collection:
                api._link(context, ob)
            ob.matrix_world = Matrix.Translation(p0)
            for o in context.selected_objects:
                o.select_set(False)
            api._activate(context, ob)
            s = ob.ps1_live_bridge
            enable(context, ob, tile=t)
            s.enabled = False                       # fill in without a sync per value
            s.flare_start = 0.0
            s.flare_end = 0.0
            if self.match_width:
                s.width = max(w0 / t, 0.2)
                s.deck_quads = max(1, min(32, n0))
                if abs(w3 - w0) > 0.1 * t:
                    s.flare_width = max(w3 / t, 0.2)
                    s.flare_end = min(3.0, span / t / 3)
            s.underside = self.underside
            s.split_underside = self.underside and self.split_underside
            s.end_posts = self.end_posts
            if self.end_posts and any(graded) and span >= 3*t:
                # A short post row also sets the length of the transition
                # from the tilted bank. Give it two tiles per tile of drop.
                drop = max(abs(p.z-run['mid'].z) for run in runs for p in run['points'])
                s.end_post_length = max(s.end_post_length, min(1., 2*drop/t, .25*span/t))
            s.attach_to = src
            s.enabled = True
            sync(ob, context)
            ob['ps1_bridge_ends'] = len(anchors)
            if open_ends and self.match_width:
                ob['ps1_open_bank_ends'] = open_ends
            faults = None
            if stored or near:
                # an end following a bent run can fold over itself (a corner too tight for the deck, a run
                # round a small raised block): check the evaluated bridge while the session can still take it away,
                # and build off the run's longest straight side instead
                from . import mesh_audit
                graph = context.evaluated_depsgraph_get()
                preview = bpy.data.meshes.new_from_object(ob.evaluated_get(graph), depsgraph=graph)
                probe = bmesh.new()
                try:
                    probe.from_mesh(preview)
                    found = mesh_audit.audit(probe, t, matrix=ob.matrix_world, hidden=True)
                finally:
                    probe.free()
                    bpy.data.meshes.remove(preview)
                from . import edit_common
                faults = edit_common.fault_counts(found) or None
            if faults is None:
                session.commit()
        if faults is not None:
            context.view_layer.objects.active = src
            bpy.ops.object.mode_set(mode='EDIT')
            if any(graded):
                self.report({'WARNING'}, 'The deck folds at this bank. Shorten the selected run or smooth its height changes.')
                return {'CANCELLED'}
            if not stored:
                # a bend close to the width with the kerbs left a fault: too tight after all
                return self._build(context, straight=straight, facing=facing, too_tight=faults)
            return self._build(context, straight=faults, facing=facing)
        if self.edit and len(anchors) == 1:
            for p, sel in zip(sp.bezier_points, (False, True)):
                p.select_control_point = p.select_left_handle = p.select_right_handle = sel
            bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'}, f'{ob.name}: {s.width:.2f} tiles wide, {span / t:.1f} tiles long'
                    + (f'; bank transition {s.end_post_length:.2f} tile' if any(graded) and s.end_posts else
                       '; follows the bank heights (Transition)' if any(graded) else
                       '; its end follows the bent edges (Transition)' if stored else '')
                    + ('; G moves the far end' if len(anchors) == 1 and self.edit else '')
                    + '. Bake welds it into ' + src.name)
        if facing is not None:
            kept = ' and '.join(f'{k} of {n}' for k, n in facing[1] if k != n)
            self.report({'WARNING'}, f'Built straight across where the runs face each other ({kept} edges): aimed '
                                     f'middle to middle, the bridge would bend round a corner {facing[2] / t:.2f} '
                                     'tiles tight, too tight for its width. Its ends weld to those edges')
        if left_out:
            self.report({'WARNING'}, f'{E.plural(left_out, "edge")} left out of the bridge\'s end: they run along the '
                                     f'bridge\'s way or up a wall, so the end cannot follow them (it follows the '
                                     f'stretch that crosses the deck)')
        if straightened:
            folds = any(fold for _n, fold in straightened)
            self.report({'WARNING'}, 'Built off the longest straight side of the run that turns '
                                     + ('back on itself' if folds else 'a corner')
                                     + f' ({" and ".join(n for n, _fold in straightened)} edges)'
                                     + (': no end can follow a run round two corners' if folds else
                                        ': a Transition follows a far run round a corner only with as many edges as '
                                        'the near run' if count_held else
                                        f': followed round it, its end would fold over itself ({straight})'
                                        if straight else ', with Transition off. Transition on follows the whole run'))
        return {'FINISHED'}


def _bank_contacts(source, mesh, settings):
    """Keep the exact contact rows through world lattice rounding on a join.

    A snapped deck third can be a few thousandths of a tile from the original
    vertex. Projecting it onto the neighbouring edge then leaves two vertices.
    Local coordinates are shared by the evaluated mesh and the source curve.
    """
    from mathutils.kdtree import KDTree
    contacts = []
    count = deck_count(settings)
    mask = source.get('ps1_open_bank_ends', 0)
    if not mask:
        return []
    ends = source.get('ps1_bridge_ends', 0)
    if ends:
        # Straight banks have no stored spline. Protect only points on
        # the actual deck row, leaving posts, skirts and other rows snapped.
        path = source.data.splines[0]
        if path.type == 'BEZIER' and len(path.bezier_points) >= 2:
            for end in range(min(2, ends)):
                if not mask & (1 << end):
                    continue
                point = path.bezier_points[-1 if end else 0]
                direction = (point.handle_left if end else point.handle_right) - point.co
                across = Vector((direction.y, -direction.x, 0.)).normalized()
                flare = settings.flare_end if end else settings.flare_start
                width = (settings.flare_width if flare else settings.width) * settings.tile
                contacts.extend(point.co + across * ((i / count - .5) * width) for i in range(count + 1))
    for spline in source.data.splines:
        if (spline.type != 'POLY' or len(spline.points) != deck_count(settings) + 1
                or any(p.radius >= 1.e-6 for p in spline.points)):
            continue
        if mask & (2 if spline.points[0].tilt > .5 else 1):
            contacts.extend(p.co.xyz for p in spline.points)
    if not contacts:
        return []
    tree = KDTree(len(contacts))
    for i, co in enumerate(contacts):
        tree.insert(co, i)
    tree.balance()
    return [(v.index, v.co.copy()) for v in mesh.vertices if tree.find(v.co)[2] < .0001 * settings.tile]


class PS1_OT_live_bridge_bake(bpy.types.Operator):
    """Keep the bridge's curve and make a mesh copy with surface roles, Tint and tile UVs, ready to edit
or join to the level (Find Unjoined Contacts welds its ends to the land)"""
    bl_idname = 'ps1.live_bridge_bake'
    bl_label = 'Bake Bridge to Mesh'
    bl_options = {'REGISTER', 'UNDO'}

    edit: BoolProperty(name='Enter Mesh Edit Mode', default=False,
                       description='Go into Edit Mode on the new mesh straight away. Not when the bridge is joined '
                                   'into its starting mesh')
    join: BoolProperty(name='Join Into Starting Mesh', default=True,
                       description='For a bridge started from edges: add it to that mesh and weld its ends to the '
                                   'open edges it meets, instead of making a separate object')
    close_gaps: BoolProperty(name='Transition Strips', default=True,
                             description='When joining: where an end stops short of the mesh (up to three quarters of '
                                         'a tile from an open edge that faces it), close the gap with a strip of '
                                         'faces, as Stitch Edges would. A strip that would leave a Check Level Mesh '
                                         'fault is not built')
    rebuild: contract.rebuild_prop()

    @classmethod
    def poll(cls, context):
        if is_bridge(context.active_object) or contract.rebuild_poll(context, cls.bl_idname):
            return True
        cls.poll_message_set('Select a live bridge curve (Add Live Bridge or Live Bridge from Edges), '
                             'or a bridge baked from one to rebuild it')
        return False

    def draw(self, context):
        ob = context.active_object
        target = ob.ps1_live_bridge.attach_to if is_bridge(ob) else None
        if target is not None:
            self.layout.prop(self, 'join', text=f'Join Into {target.name}')
            row = self.layout.row()
            row.enabled = self.join
            row.prop(self, 'close_gaps')
        if not (self.join and target is not None):
            self.layout.prop(self, 'edit')

    @guarded_build
    def execute(self, context):
        api = core()
        api._to_object_mode(context)
        source, _previous, error = api._source_for(self, context)
        if error or not is_bridge(source):
            self.report({'ERROR'}, error or 'Select a live bridge curve (Add Live Bridge makes one), then bake again')
            return {'CANCELLED'}
        mod = modifier(source)
        if mod is None or not mod.show_viewport:
            self.report({'ERROR'}, 'The bridge\'s live generator is missing. Click Repair Live Bridge in the sidebar, '
                                   'then bake again' if mod is None else
                                   'Live Surface is off on this bridge, so there is nothing to bake. Tick Live Surface '
                                   'in the sidebar, then bake again')
            return {'CANCELLED'}
        s = source.ps1_live_bridge
        target = s.attach_to
        keyed = target is not None and target.type == 'MESH' and target.data.shape_keys is not None
        can_join = (self.join and not keyed and target is not None and target.type == 'MESH'
                    and target.name in context.view_layer.objects
                    and target.library is None and target.data.library is None)
        status = bake_history.inspect(source, target) if can_join else None
        history = status.state if status else None
        if history == 'changed':
            self.report({'WARNING'}, bake_history.refusal(status, target.name,
                        'To keep these edits, turn off Join Into Starting Mesh and bake separately.'))
            return {'CANCELLED'}
        if can_join:
            from . import live_bake_check
            if not live_bake_check.checking_bridge(source):
                from .live_from_edges import join_target_problem
                problem = join_target_problem(target)
                if problem:
                    self.report({'WARNING'}, problem)
                    return {'CANCELLED'}
                checked = live_bake_check.check(context, source, target=target, close_gaps=self.close_gaps)
                issue = live_bake_check.join_issue(checked)
                if issue:
                    self.report({'WARNING'}, f'Bridge left {target.name} unchanged. {issue}. Align both guide ends '
                                             'with open floor edges or turn off Join Into Starting Mesh.')
                    return {'CANCELLED'}
        sync(source, context)              # picks up an Atlas Material chosen since the bridge was made
        with BuildSession(context) as session:
            dg = context.evaluated_depsgraph_get()
            me = api.mesh_from_evaluated(source, dg, preserve_all_data_layers=True)
            if not me.polygons:
                self.report({'ERROR'}, 'The bridge made no surface: its curve needs at least two points apart from each other. '
                                       'In Edit Mode, extrude (E) a second point, then bake again')
                return {'CANCELLED'}
            ob = api._new_generated_object(context, source, source.name + ' Mesh', me, True)
            attr = me.attributes.get('ps1_surface_role')
            roles = None
            if attr is not None and attr.domain == 'FACE':
                values = [d.value for d in attr.data]
                roles = [contract.ROLES[v] if 0 <= v < len(contract.ROLES) else 'rock' for v in values]
            if s.quantum > 0:
                contacts = _bank_contacts(source, me, s) if can_join else ()
                api.snap_mesh_to_lattice(me, ob.matrix_world, s.quantum)
                if contacts:
                    for index, co in contacts:
                        me.vertices[index].co = co
                    me.update()
            mats = list(me.materials)
            contract.stamp(context, ob, self, [source], roles=roles)
            if mats and not me.materials:
                for mat in mats:
                    me.materials.append(mat)
            ob['ps1_piece_tile'] = s.tile
            ob['ps1_spline_colour_attr'] = s.colour_attr
            ob['ps1_spline_encoding'] = s.encoding
            ob['ps1_live_bridge_settings'] = json.dumps({k: getattr(s, k) for k in FIELDS}, sort_keys=True)
            if self.join and keyed:
                self.report({'WARNING'}, f'{target.name} has shape keys, so the bridge stays a separate object '
                                         '(apply or remove the keys to join it)')
            if can_join:
                faces = len(me.polygons)
                # Baked into this mesh before and the mesh is just as that bake left it: take that bake out first.
                if history == 'ready':
                    bake_history.restore(source, target)
                    before = bake_history.before_mesh(source)
                else:
                    before = bake_history.snapshot(target)
                welded = join_into(context, ob, target, close_gaps=self.close_gaps, bridge_rim=True)
                bake_history.remember(source, target, before)
                session.commit()
                note = '; the earlier bake was taken out first' if history == 'ready' else ''
                strips = int(target.get('ps1_join_strips', 0) or 0)
                if strips:
                    note = (f'; {strips} gap{"s" if strips != 1 else ""} to {target.name} closed with a transition '
                            f'strip ({int(target.get("ps1_join_strip_faces", 0) or 0)} faces)') + note
                self.report({'INFO'},
                            f'Joined {faces} bridge faces into {target.name}; '
                            f"{welded} end {'vertex' if welded == 1 else 'vertices'} welded to its edges; the curve is kept, hidden" + note)
                return {'FINISHED'}
            for old in list(context.scene.objects):
                if old != ob and contract.is_output_of(old, self.bl_idname) and source in contract.recorded_sources(old):
                    contract.retire(old)
            session.commit()
        if self.edit:
            bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'}, f'{ob.name}: {len(me.polygons)} faces; the curve is kept, hidden')
        return {'FINISHED'}


def _close_foot_triangles(bm, matrix, mark, tile, original, face_count):
    """Seal a tiny triangular opening cut at an upright wall, never a pre-existing hole.

    A diagonal crossing a tile very close to a corner can lose the triangle
    between its foot and two cut ground edges. Require a three-edge boundary
    and original floor underneath. Only build the reference tree if needed.
    """
    from mathutils.bvhtree import BVHTree
    from . import edit_common as E
    edges = dict.fromkeys(e for f in bm.faces if f[mark] for e in f.edges if e.is_boundary)
    normal = E.normal_matrix(matrix)
    tree = None
    for edge in edges:
        if not edge.is_boundary or abs((normal @ edge.link_faces[0].normal).normalized().z) > .1:
            continue
        a, b = edge.verts
        left = [e for e in a.link_edges if e != edge and e.is_boundary]
        right = [e for e in b.link_edges if e != edge and e.is_boundary]
        if len(left) != 1 or len(right) != 1:
            continue
        c = left[0].other_vert(a)
        if c != right[0].other_vert(b) or sum(e.is_boundary for e in c.link_edges) != 2:
            continue
        first, second = left[0].link_faces[0], right[0].link_faces[0]
        if (first == second or any(f[mark] or f.hide or (normal @ f.normal).normalized().z < .99999
                                   for f in (first, second))):
            continue
        verts = [a, b, c]
        coords = [matrix @ v.co for v in verts]
        if max(p.z for p in coords) - min(p.z for p in coords) > .001 * tile:
            continue
        if max((p - coords[i-1]).length for i, p in enumerate(coords)) > .25 * tile:
            continue
        cross = (b.co - a.co).cross(c.co - a.co)
        if cross.length < 1.e-10 or bm.faces.get(verts):
            continue
        if cross.dot(first.normal) < 0:
            verts.reverse()
        if tree is None:
            tree = BVHTree.FromPolygons([matrix @ v.co for v in original.vertices],
                                        [original.polygons[i].vertices[:] for i in range(face_count)])
        centre = sum(coords, Vector()) / 3
        up = Vector((0, 0, .002 * tile))
        # Restrict this repair to a single original convex floor panel.
        # A hole, an original boundary or a change of plane stays as drawn.
        hit, _, index, _ = tree.ray_cast(centre + up, -up.normalized(), .004 * tile)
        if hit is None:
            continue
        cell = [matrix @ original.vertices[i].co for i in original.polygons[index].vertices]
        if len(cell) not in (3, 4) or any(abs(v.z - centre.z) > .001 * tile for v in cell):
            continue
        # Each edge must leave the cell and the entire patch on the
        # same side. This also handles mirrored objects.
        epsilon = 1.e-6 * tile * tile
        supported = True
        for i, p in enumerate(cell):
            sides = [(p - cell[i-1]).cross(q - p).z for q in cell + coords]
            if min(sides) < -epsilon and max(sides) > epsilon:
                supported = False
                break
        if not supported:
            continue
        # Keep the ground material and the UV and colour values already
        # stored at each of the three matching ground corners.
        corners = {loop.vert: loop for f in (second, first) for loop in f.loops}
        made = bm.faces.new(verts, first)
        for loop in made.loops:
            loop.copy_from(corners[loop.vert])
        made.normal_update()


def join_into(context, piece, target, close_sides=False, drape=0.0, follow_ground=False, weld_only=False,
              close_gaps=False, round_base=None, fit_courses=False, footing='', bridge_rim=False):
    """Join the baked bridge object into target and weld its fresh vertices to target's open edges.
    weld_only: no seating on walls or standing on floors, only the weld (a fitted Live Room, whose walls stand on the
    floor's own outline: standing would take the floor inside its foot loop out). round_base: the plan point (world)
    of a round piece's axis (a Revolve Profile): a base ring of it standing on the floor has the floor re-cut round
    it (edit_seat.stand_round) before the piece is seated on walls and the floor cut along any other feet; what that
    did is left on target (ps1_join_round...). Returns the number of bridge vertices welded."""
    api = core()
    t = target.get('ps1_piece_tile', piece.get('ps1_piece_tile', api.tile_size(context)))
    faces_before = len(target.data.polygons)
    # The level keeps its Tint as it is (byte in a ported or Sprotile level); the piece's takes that kind first.
    from . import spyro_material
    for name in dict.fromkeys((target.get('ps1_spline_colour_attr'), piece.get('ps1_spline_colour_attr'),
                               getattr(getattr(context.scene, 'ps1_settings', None), 'colour_attr', None), 'Tint')):
        if name:
            spyro_material.match_tint(piece.data, target.data, name)
    spyro_material.match_uv_map(piece.data, target.data)
    for o in context.selected_objects:
        o.select_set(False)
    piece.select_set(True)
    target.select_set(True)
    hidden = target.hide_get()
    target.hide_set(False)
    context.view_layer.objects.active = target
    # Join the two we selected, whatever the context's own selection says: Check Before Baking runs this on copies
    # in a temporary scene, where Blender's selected_objects / active_object still read the open scene's.
    with context.temp_override(active_object=target, object=target, selected_objects=[piece, target],
                               selected_editable_objects=[piece, target]):
        bpy.ops.object.join()
    target.hide_set(hidden)
    me = target.data
    bm = bmesh.new()
    bm.from_mesh(me)
    # Mark the bridge's faces by data, not by index: welding splits ledge faces (no n-gons), and those
    # new faces are appended after the bridge's. Make the layer first: adding one invalidates handles.
    mark = bm.faces.layers.int.new('_ps1_bridge_join')
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    for i in range(faces_before, len(bm.faces)):
        bm.faces[i][mark] = 1
    if target.matrix_world.to_3x3().determinant() < 0:
        # Joining into a mirrored object stores the bridge's winding reversed, which turns it over as
        # Blender shows it; reverse the bridge's faces back.
        bmesh.ops.reverse_faces(bm, faces=[bm.faces[i] for i in range(faces_before, len(bm.faces))])
    M = target.matrix_world
    # drape (tiles): feet over uneven ground (piers over a slope, a flight's cheeks, fence posts on a bank) are moved
    # onto it before they are seated and stood. It is tried on a copy and kept only when it leaves no more edges with
    # three faces and no more vertices unwelded than the piece as drawn: the plain join is what it was before.
    result = None
    if drape:
        trial = bm.copy()
        tried = _settle(trial, M, t, trial.faces.layers.int.get('_ps1_bridge_join'), close_sides, drape, follow_ground,
                        round_base=round_base, fit_courses=fit_courses, footing=footing)
        if tried['moved']:
            plain = bm.copy()
            result = _settle(plain, M, t, plain.faces.layers.int.get('_ps1_bridge_join'), close_sides, 0.0,
                             round_base=round_base, footing=footing)
            if tried['over'] + tried['unwelded'] <= result['over'] + result['unwelded']:
                bm.free()
                plain.free()
                bm, result = trial, tried
            else:
                trial.free()
                bm.free()
                bm = plain
                result['drape_refused'] = tried['moved']
        else:
            bm.free()                       # nothing to drape: the trial is the plain join
            bm, result = trial, tried
    if result is None:
        result = _settle(bm, M, t, mark, close_sides, 0.0, weld_only=weld_only, round_base=round_base, footing=footing)
    mark = bm.faces.layers.int.get('_ps1_bridge_join')
    seated, stood, welded, unwelded = result['seated'], result['stood'], result['welded'], result['unwelded']
    rounded = result.get('round') or {}
    made = [f for f in rounded.get('made', ()) if f.is_valid]
    if made:
        # the re-cut floor round a round base starts on its role's tile on an atlas, as a builder's new faces do
        from . import edit_common as E
        E.tile_faces_on_atlas(context, target, bm, made, only_untiled=True)
    strips = dict(strips=0, faces=0, tried=0)
    if close_gaps:
        # a transition strip across each gap between the piece's open end and the level's open edge (live_transition)
        from . import live_transition
        bm, strips = live_transition.close_gaps(context, target, bm, M, float(t), mark)
        mark = bm.faces.layers.int.get('_ps1_bridge_join')
    if footing in {'fence', 'posts', 'wall', 'yard'}:
        _close_foot_triangles(bm, M, mark, float(t), me, faces_before)
    if bridge_rim:
        # A kerb end just beyond the selected run can split a ground
        # triangle's edge, leaving a fourth collinear corner. Split it only
        # at vertices shared with the bridge, never across the whole floor.
        from . import edit_common as E
        for v in dict.fromkeys(v for f in bm.faces if f[mark] for v in f.verts):
            if any(not f[mark] for f in v.link_faces):
                E.split_straight_corners(v.link_faces, at=v)
    turned = _face_with_level(bm, mark)
    bm.faces.layers.int.remove(mark)
    bm.to_mesh(me)
    bm.free()
    me.update()
    try:
        from . import mesh_workshop
        mesh_workshop.record_edit(target, 'live_bridge_join', welded=welded, seated=seated, stood=stood, unwelded=unwelded)
    except Exception:                       # the edit history is a convenience, never a reason to fail
        pass
    api._activate(context, target)
    target['ps1_join_unwelded'] = unwelded
    target['ps1_join_stood'] = int(stood or 0)        # foot edges cut into the floor (Join Into Ground says)
    target['ps1_join_seated'] = int(seated or 0)      # and edges seated on a wall
    target['ps1_join_turned'] = turned      # faces turned to face with the level they were welded to
    target['ps1_join_strips'] = int(strips['strips'])
    target['ps1_join_strip_faces'] = int(strips['faces'])
    # feet moved onto uneven ground (and, when that came out worse than the piece as drawn, how many were not)
    target['ps1_join_draped'] = int(result.get('moved', 0) or 0)
    target['ps1_join_drape_refused'] = int(result.get('drape_refused', 0) or 0)
    if round_base is not None:
        # a round base: rings stood in the floor re-cut round them, its faces, corners set on a sloping floor, underside
        # faces left out, and why the floor was not re-cut round a ring standing on it
        target['ps1_join_round'] = int(rounded.get('seated', 0) or 0)
        target['ps1_join_round_faces'] = len(made)
        target['ps1_join_round_moved'] = int(rounded.get('moved', 0) or 0)
        target['ps1_join_round_dropped'] = int(rounded.get('dropped', 0) or 0)
        target['ps1_join_round_why'] = str(rounded.get('why', '') or '')
    return welded


def _face_with_level(bm, mark):
    """Turn each joined part that faces against the level it was welded to: a fence or a battlement stood on the
    top of a room's wall (which faces into the room) faced out of it, so the welded edge had neighbours facing
    opposite ways and the part showed its back to the room. A part is the joined faces connected through their own
    edges; it is turned only when every edge it shares with the level disagrees, so a closed post or pier, which
    agrees on one side of whatever it stands on, is left alone. Returns the number of faces turned."""
    joined = {f for f in bm.faces if f.is_valid and f[mark]}
    seen, turned = set(), 0
    for seed in joined:
        if seed in seen:
            continue
        part, todo = [], [seed]
        seen.add(seed)
        while todo:
            f = todo.pop()
            part.append(f)
            for e in f.edges:
                for g in e.link_faces:
                    if g in joined and g not in seen:
                        seen.add(g)
                        todo.append(g)
        agree = disagree = 0
        for f in part:
            for loop in f.loops:
                e = loop.edge
                if len(e.link_faces) != 2:
                    continue
                other = e.link_faces[0] if e.link_faces[1] is f else e.link_faces[1]
                if other in joined:
                    continue
                across = next(x for x in other.loops if x.edge is e)
                if across.vert is loop.vert:        # consistent winding walks a shared edge in opposite directions
                    disagree += 1
                else:
                    agree += 1
        if disagree and not agree:
            for f in part:
                f.normal_flip()
            turned += len(part)
    if turned:
        bm.normal_update()
    return turned


def _split_tees(bm, M, mark, t):
    return split_tees(bm, M, t, lambda f: f[mark])


def _edges_near(bm, M, lo, hi):
    """The edges of `bm` whose world bounds may reach into the box `lo`..`hi`, in mesh order: a superset (a hair of
    slack for float rounding) read in one go, for a caller that tests each exactly (testing every edge of a
    32,000-face level in Python was a tenth of Bake and Join's time)."""
    import numpy as np
    from . import edit_common, mesh_audit
    if not len(bm.edges):
        return []
    with edit_common.scratch_mesh() as me:
        bm.to_mesh(me)
        co, ev = mesh_audit.mesh_arrays(me, 'co', 'edge_verts')
    m = np.array(M, dtype=np.float64)
    w = co.astype(np.float64).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
    ev = ev.reshape(-1, 2)
    a, b = w[ev[:, 0]], w[ev[:, 1]]
    slack = 1e-5 * (1.0 + float(np.abs(w).max(initial=0.0)))
    low = np.array(tuple(lo), dtype=np.float64) - slack
    high = np.array(tuple(hi), dtype=np.float64) + slack
    keep = ((np.minimum(a, b) <= high) & (np.maximum(a, b) >= low)).all(axis=1)
    bm.edges.ensure_lookup_table()
    edges = bm.edges
    return [edges[i] for i in np.flatnonzero(keep).tolist()]


def split_tees(bm, M, t, is_piece, weld=True):
    """Split every edge of the level that a vertex of the piece (faces marked by `mark`) lies inside, and every edge
    of the piece that a vertex of the level lies inside, then split the n-gons that leaves. The weld above holds back
    a merge that would give an edge a third face, and welds only onto open edges, so a piece corner can be left on an
    edge the level already closes: a fence's corner post against a terrace's corner column, a merlon's end against a
    tower's corner (chains 76 and 90 of the defaults bake sweep, seed 12). The two stay touching without sharing the
    edge, as Bake and Join reports, but no longer as a T-junction. Only edges near the piece are looked at. `is_piece`
    tells the piece's faces (Bake and Join: its mark; Block Steps: the faces the build made); `weld` False leaves
    the pairs the splits make touching, unwelded."""
    from . import edit_seat
    tol = 0.02 * float(t)
    piece = {f for f in bm.faces if f.is_valid and is_piece(f)}
    if not piece:
        return 0
    pverts = list(dict.fromkeys(v for f in bm.faces if f in piece for v in f.verts))
    pts = [M @ v.co for v in pverts]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))) - Vector((tol, tol, tol))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))) + Vector((tol, tol, tol))

    def near(e):
        a, b = M @ e.verts[0].co, M @ e.verts[1].co
        return all(min(a[k], b[k]) <= hi[k] and max(a[k], b[k]) >= lo[k] for k in range(3))

    level_edges, piece_edges, lverts = [], [], {}
    for e in _edges_near(bm, M, lo, hi):
        if not e.link_faces or not near(e):
            continue
        if any(f in piece for f in e.link_faces):
            piece_edges.append(e)
        else:
            level_edges.append(e)
            for v in e.verts:
                if not any(f in piece for f in v.link_faces):
                    lverts[v] = M @ v.co
    touched = edit_seat._Ordered()
    edit_seat._split_at_points(level_edges, list(zip(pverts, pts)), M, tol, touched)
    edit_seat._split_at_points(piece_edges, list(lverts.items()), M, tol, touched)
    made = [v for v in touched if v.is_valid]
    if not made:
        return 0
    edit_seat._split_ngons(made, tol)
    if not weld:
        return len(made)
    # Weld each pair a split left on one spot (a piece's foot on a ground edge it was half buried in), unless that
    # gives an edge a third face (the post against the terrace's corner: held, as the weld above holds it)
    from mathutils import kdtree
    from . import edit_repair
    on_piece = lambda v: any(f in piece or is_piece(f) for f in v.link_faces)
    sides = {True: [v for v in pverts if v.is_valid], False: [v for v in lverts if v.is_valid and not on_piece(v)]}
    trees = {}
    for key, vs in sides.items():
        tree = kdtree.KDTree(len(vs))
        for i, v in enumerate(vs):
            tree.insert(M @ v.co, i)
        tree.balance()
        trees[key] = tree
    targetmap = {}
    for nv in made:
        if not nv.is_valid:
            continue
        mine = on_piece(nv)
        other = sides[not mine]
        if not other:
            continue
        _co, i, dist = trees[not mine].find(M @ nv.co)
        if i is None or dist > tol or not other[i].is_valid or any(e.other_vert(nv) is other[i] for e in nv.link_edges):
            continue
        mover, anchor = (nv, other[i]) if mine else (other[i], nv)
        if mover not in targetmap and anchor not in targetmap:
            targetmap[mover] = anchor
    edit_repair._hold_overshared(targetmap)
    if targetmap:
        bmesh.ops.weld_verts(bm, targetmap=targetmap)
    return len(made)


def _stand_each_round(bm, M, edges, t, mark):
    """round_base 'EACH' (a standing piece with several feet: a pavilion's pillars, a crystal cluster's crystals):
    each closed foot loop, with any loop inside it (a ring round a yard), is stood in the floor round its own middle
    as a Revolve Profile's base is (edit_seat.stand_round), biggest first; a foot the floor cannot be re-cut round is
    left for `stand`, which cuts the floor along it. Returns stand_round's dict summed over the feet ('why' of the
    first foot left, when none was seated)."""
    from mathutils.geometry import intersect_point_tri_2d
    from . import edit_seat
    out = dict(seated=0, removed=0, made=[], moved=0, dropped=0, why='')
    # the feet are the open edges at the piece's lowest: a crater's lava channel or a court's wall tops are open too,
    # and an edge of theirs meeting a foot would keep the foot from closing
    edges = [e for e in edges if e.is_valid and e.is_boundary]
    if not edges:
        return out
    low = min((M @ v.co).z for e in edges for v in e.verts)
    tol = 0.02 * float(t)
    loops = edit_seat._closed_loops([e for e in edges if all((M @ v.co).z <= low + tol for v in e.verts)])
    plans = []
    for ring in loops:
        flat = [(M @ v.co).to_2d() for v in ring]
        area = abs(sum(flat[i - 1].x * flat[i].y - flat[i].x * flat[i - 1].y for i in range(len(flat)))) / 2
        plans.append((area, ring, flat, sum(flat, Vector((0.0, 0.0))) / len(flat)))
    plans.sort(key=lambda item: -item[0])

    def inside(p, flat, mid):
        return any(intersect_point_tri_2d(p, mid, flat[i - 1], flat[i]) for i in range(len(flat)))
    # the feet: each closed loop with the loops inside it (a ring round a yard)
    feet, used = [], set()
    for k, (_area, ring, flat, mid) in enumerate(plans):
        if k in used:
            continue
        group = [ring]
        for j in range(k + 1, len(plans)):
            if j not in used and inside(plans[j][3], flat, mid):
                group.append(plans[j][1])
                used.add(j)
        feet.append((group, flat, mid, max((q - mid).length for q in flat)))
    # Feet nearer each other than the floor a re-cut takes round them (crystals in a cluster): neither is re-cut, so
    # `stand` cuts along both in the floor as it was, not through the long faces of a neighbour's re-cut.
    reach = [r + max((edit_seat.ROUND_SCALE - 1.0) * r, edit_seat.ROUND_GAP * float(t)) for _g, _f, _m, r in feet]
    crowded = set()
    for i, (_g, flat_i, mid_i, _r) in enumerate(feet):
        for j, (_h, flat_j, mid_j, _s) in enumerate(feet):
            if i < j and (any((q - mid_i).length < reach[i] for q in flat_j) or
                          any((q - mid_j).length < reach[j] for q in flat_i)):
                crowded.update((i, j))
    # the piece's faces, kept up to date as each foot is stood (an underside on the floor goes with it)
    piece = [f for f in bm.faces if f.is_valid and f[mark]]
    for k, (group, _flat, mid, _r) in enumerate(feet):
        if k in crowded:
            if not out['why']:
                out['why'] = 'blocked'
            continue
        ring_set = {v for r in group for v in r if v.is_valid}
        piece = [f for f in piece if f.is_valid]
        foot = list(dict.fromkeys(e for f in piece for e in f.edges
                                  if e.is_boundary and e.verts[0] in ring_set and e.verts[1] in ring_set))
        if not foot:
            continue
        got = edit_seat.stand_round(bm, M, foot, t, avoid=set(piece), centre=mid, hull=True)
        for key in ('seated', 'removed', 'moved', 'dropped'):
            out[key] += got.get(key, 0) or 0
        out['made'] += list(got.get('made', ()))
        if got.get('why') and not out['why']:
            out['why'] = got['why']
    if out['seated']:
        out['why'] = ''
    return out


def _yard_splits(bm, matrix, mark, tile):
    """Remove a redundant cut between two nearly coincident splits of the same straight wall foot."""
    near = {v for f in bm.faces if f[mark] for v in f.verts}
    used, weld = set(), {}
    def seam(e):
        return e.is_manifold and sum(bool(f[mark]) for f in e.link_faces) == 1

    for v in sorted(near, key=lambda p: p.index):
        if v in used:
            continue
        edges = [e for e in v.link_edges if seam(e)]
        if len(edges) != 2:
            continue
        p = matrix @ v.co
        if any(abs((matrix @ e.other_vert(v).co).z - p.z) > .02 * tile for e in v.link_edges):
            continue  # Keep every structural upright and every change in height.
        a, b = [e.other_vert(v) for e in edges]
        da, db = matrix @ a.co - p, matrix @ b.co - p
        if da.dot(db) >= 0 or da.normalized().dot(db.normalized()) > -.99999:
            continue
        target = a if da.length < db.length else b
        if target not in used and min(da.length, db.length) < math.sqrt(2) * .02 * tile:
            weld[v] = target
            used.update((v, target))
    if weld:
        bmesh.ops.weld_verts(bm, targetmap=weld)


def _settle(bm, M, t, mark, close_sides, drape, follow_ground=False, weld_only=False, round_base=None, fit_courses=False,
            footing=''):
    """Seat, stand and weld the piece (faces marked by `mark`) into the land in bm; see join_into."""
    from . import edit_repair
    # Dense arcades can have end courses only .045 tiles long. A broad
    # second weld would pull those corners into a neighbouring tile line.
    tol = (.02 if footing == 'arcade' else .05) * float(t)
    # A far end standing against a cliff (Cliff Walk leading onto a ledge, a bridge soffit at a bank): cut the
    # wall along the piece's open edges and weld them in, as Artisans' bridge meets its bank, instead of
    # leaving the underside to die on the wall face. First, so the wall panel behind the piece is gone before
    # the deck takes the ledge edge (the edge is then shared by ground and deck, never by three faces).
    from . import edit_seat
    bridge_faces = {f for f in bm.faces if f.is_valid and f[mark]}
    open_edges = [e for e in bm.edges if e.is_boundary and e.link_faces[0] in bridge_faces]
    # drape (tiles): feet over uneven ground (piers over a slope, a flight's cheeks, fence posts on a bank) within
    # this far above it are moved onto it first, so the wall seating takes the wall out down to where they now end
    # and the floor stand below welds them; only pieces that stand on the ground ask for it (a bridge's skirt over
    # a ravine must not reach down to the bed)
    moved = edit_seat.drape(bm, M, open_edges, t, avoid=bridge_faces, reach=drape,
                            follow_ground=follow_ground, fit_courses=fit_courses,
                            post_run=footing == 'posts') if drape and open_edges else 0
    if weld_only:
        open_edges = []
    # A round base (a Revolve Profile on the floor) first, before a sloping floor can pass for a wall to seat it on:
    # the floor round its ring is re-cut and stitched to it, as Sunken Pit's round pads are; seat and stand below take
    # any other edges, and the ring where the floor cannot be re-cut round it.
    rounded = {}
    if round_base is not None and not weld_only:
        if isinstance(round_base, str):
            rounded = _stand_each_round(bm, M, open_edges, t, mark)
        else:
            rounded = edit_seat.stand_round(bm, M, open_edges, t, avoid=bridge_faces, centre=round_base)
        bridge_faces = {f for f in bm.faces if f.is_valid and f[mark]}
        open_edges = [e for e in bm.edges if e.is_boundary and e.link_faces[0] in bridge_faces]
    # close_sides: only a stair flight's cheeks enclose the wall between them (down to the ground); a piece touching
    # the wall with side edges alone is open underneath, and the wall behind it must stay.
    seated = edit_seat.seat(bm, M, open_edges, t, avoid=bridge_faces, close_sides=close_sides,
                            ground=0.3 if moved else None, arcade=footing == 'arcade')[0] if open_edges else 0
    # Feet standing on a floor (an arcade's piers, a tower's foot): cut the floor along them, weld, and take out
    # the floor inside a closed foot loop, so the piece stands sharing the floor's vertices.
    bridge_faces = {f for f in bm.faces if f.is_valid and f[mark]}
    open_edges = [e for e in bm.edges if e.is_boundary and e.link_faces[0] in bridge_faces]
    # Walks and ordinary flights keep the regular floor cut. Split any
    # collinear corners on the sides and adjoining tiles after welding.
    stood = edit_seat.stand(bm, M, open_edges, t, avoid=bridge_faces,
                            footing='' if footing in {'walk', 'flight'} else footing)[0] if open_edges and not weld_only else 0
    # The piece's vertices as the seating left them (its edges may have been split by the cuts, and a cut
    # vertex on the wall may now be the survivor of a weld): every vertex of a piece face moves, everything
    # else on an open edge anchors.
    bridge_faces = {f for f in bm.faces if f.is_valid and f[mark]}
    on_piece = {v for f in bridge_faces for v in f.verts}       # (a set, not each vertex's faces, on a big level)
    fresh = [v for v in bm.verts if v in on_piece]
    if weld_only:
        # A piece that only welds (its foot is the floor's own outline: a fitted Live Room, a cliff or mountain traced
        # from the floor's edges) welds by its open edges alone: a row just above the foot, drawn in close to the floor
        # at a sharp corner, must not be pulled onto the floor's edge with it.
        fresh = [v for v in fresh if v.is_boundary]
    # A merge that would give an edge three faces is held back (the piece's corner on the end of a wall it runs on
    # from: a battlement run starting where a wall stops, a fence's corner post at a terrace's side wall). The two
    # stay touching without sharing vertices, as Bake and Join reports, rather than making a non-manifold fin.
    welded = edit_repair.join_to_existing(bm, M, fresh, tol, hold=True)
    # And the other way: a ledge vertex that lands on an open edge of the bridge (a far ledge with more
    # edges than the deck has quads) splits that edge, so the join has no T-junction gaps.
    bridge_faces = {f for f in bm.faces if f[mark]}
    on_piece = {v for f in bridge_faces for v in f.verts}
    bridge_edges = [e for e in bm.edges if e.is_boundary and e.link_faces[0] in bridge_faces]
    if bridge_edges:
        from mathutils import kdtree
        mids = kdtree.KDTree(len(bridge_edges))
        for i, e in enumerate(bridge_edges):
            mids.insert(M @ ((e.verts[0].co + e.verts[1].co) / 2), i)
        mids.balance()
        reach = max(((M @ e.verts[0].co) - (M @ e.verts[1].co)).length for e in bridge_edges) / 2 + tol
        ledge = []
        for v in bm.verts:
            if v in on_piece or not v.is_boundary:
                continue
            p = M @ v.co
            for _co, i, _d in mids.find_range(p, reach):
                e = bridge_edges[i]
                a, c = M @ e.verts[0].co, M @ e.verts[1].co
                d = c - a
                f = (p - a).dot(d) / max(d.length_squared, 1e-12)
                if 1e-4 < f < 1 - 1e-4 and (a.lerp(c, f) - p).length <= tol:
                    ledge.append(v)
                    break
        if ledge:
            welded += edit_repair.join_to_existing(bm, M, ledge, tol, hold=True)
    if footing == 'yard':
        _yard_splits(bm, M, mark, t)
    _split_tees(bm, M, mark, t)
    if footing:
        from . import edit_common
        around = dict.fromkeys(v for f in bm.faces if f[mark] for v in f.verts)
        edit_common.split_straight_corners(f for v in around for f in v.link_faces)
    # What could not be welded: a piece vertex left on top of a vertex of the land (an open edge the land
    # could not take: a flight climbing off a ledge would give the ledge edge three faces).
    from mathutils import kdtree as _kd
    bridge_faces = {f for f in bm.faces if f.is_valid and f[mark]}
    on_piece = {v for f in bridge_faces for v in f.verts}
    piece_verts = [v for v in bm.verts if v in on_piece]
    others = [v for v in bm.verts if v not in on_piece]
    unwelded = 0
    if piece_verts and others:
        tree = _kd.KDTree(len(others))
        for i, v in enumerate(others):
            tree.insert(M @ v.co, i)
        tree.balance()
        contacts = {v: matches for v in piece_verts if (matches := tree.find_range(M @ v.co, 1e-4 * float(t)))}
        unwelded = len(contacts)
        # A fitted room can start on a wire outline. It generates its own
        # floor, so the wall foot is no longer a boundary and the open-edge
        # weld cannot see it. Reuse the original outline vertices only when
        # the complete wire matches existing piece edges one-to-one.
        if weld_only and contacts and all(len(hits) == 1 for hits in contacts.values()):
            anchors = {v: others[hits[0][1]] for v, hits in contacts.items()}
            inverse = {old: v for v, old in anchors.items()}
            if (len(inverse) == len(anchors)
                    and all(not v.link_faces and len(v.link_edges) == 2 for v in inverse)
                    and all((w := e.other_vert(v)) in inverse and bm.edges.get((p, inverse[w])) is not None
                            for v, p in inverse.items() for e in v.link_edges)):
                bmesh.ops.weld_verts(bm, targetmap=anchors)
                welded += len(anchors)
                unwelded = 0
    over = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    return dict(seated=seated, stood=stood, welded=welded, unwelded=unwelded, moved=moved, over=over, round=rounded)


class PS1_OT_live_bridge_return(bpy.types.Operator):
    """Hide this baked bridge and go back to its curve, to reshape it and bake again"""
    bl_idname = 'ps1.live_bridge_return'
    bl_label = 'Edit Bridge Curve'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if contract.is_output_of(context.active_object, 'ps1.live_bridge_bake'):
            return True
        cls.poll_message_set('Select a bridge mesh made by Bake Bridge to Mesh')
        return False

    def execute(self, context):
        ob = context.active_object
        sources = [s for s in contract.recorded_sources(ob) if s.name in context.view_layer.objects and is_bridge(s)]
        if not sources:
            self.report({'ERROR'}, 'The bridge curve this was baked from is missing, or its collection is excluded from this '
                                   'view layer. Tick that collection in the Outliner, then try again')
            return {'CANCELLED'}
        core()._to_object_mode(context)
        contract.retire(ob)
        contract.reveal(sources)
        core()._activate(context, sources[0])
        bpy.ops.object.mode_set(mode='EDIT')
        return {'FINISHED'}


class PS1_OT_live_bridge_repair(bpy.types.Operator):
    """Put this bridge's live generator back from its saved settings (curve points are kept)"""
    bl_idname = 'ps1.live_bridge_repair'
    bl_label = 'Repair Live Bridge'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if not is_bridge(ob):
            cls.poll_message_set('Select a live bridge curve')
            return False
        if modifier(ob) is None or not _valid_shown(modifier(ob).node_group):
            return True
        cls.poll_message_set('This bridge\'s live generator is working; there is nothing to repair')
        return False

    def execute(self, context):
        enable(context, context.active_object)
        return {'FINISHED'}


def draw_controls(layout, context, ob):
    s = ob.ps1_live_bridge
    mod = modifier(ob)
    if mod is None or not _valid_shown(mod.node_group):
        layout.operator('ps1.live_bridge_repair', icon='FILE_REFRESH')
        return
    from .live_node_assets import draw_handle_toggle
    draw_handle_toggle(layout, ob, context)
    from . import live_templates
    live_templates.draw(layout, ob)
    col = layout.column(align=True)
    col.prop(s, 'width')
    col.prop(s, 'arch')
    col.prop(s, 'camber')
    box = layout.box()
    box.label(text='Flared ends', icon='MOD_SIMPLEDEFORM')
    box.prop(s, 'flare_width')
    row = box.row(align=True)
    row.prop(s, 'flare_start', text='Start')
    row.prop(s, 'flare_end', text='End')
    box = layout.box()
    box.label(text='Sides', icon='MOD_SOLIDIFY')
    row = box.row(align=True)
    row.prop(s, 'kerb_height', text='Kerb H')
    row.prop(s, 'kerb_width', text='Kerb W')
    box.prop(s, 'skirt')
    box.prop(s, 'skirt_rows')
    box.prop(s, 'underside')
    if s.underside:box.prop(s,'split_underside')
    box.prop(s,'pad_radius')
    if s.pad_radius:box.prop(s,'pad_sides')
    box = layout.box()
    box.label(text='Posts', icon='MOD_ARRAY')
    box.prop(s, 'end_posts')
    if s.end_posts:
        row = box.row(align=True)
        row.prop(s, 'end_post_length', text='Length')
        row.prop(s, 'end_post_height', text='Height')
    box.prop(s, 'post_spacing')
    if s.post_spacing:
        row = box.row(align=True)
        row.prop(s, 'post_height', text='Height')
        row.prop(s, 'post_size', text='Size')
    box.prop(s, 'pile_spacing')
    if s.pile_spacing:
        row = box.row(align=True)
        row.prop(s, 'pile_height', text='Above')
        row.prop(s, 'pile_depth', text='Below')
        box.prop(s, 'pile_size')
    if s.attach_to is not None:
        layout.label(text=f'Started from {s.attach_to.name}: Bake joins it', icon='LINKED')
    col = layout.column(align=True)
    col.prop(s, 'segment_length')
    col.prop(s, 'deck_quads')
    col.prop(s, 'preview')
    if context.mode == 'EDIT_CURVE':
        box = layout.box()
        box.label(text='G: curve it. E: make it longer.', icon='INFO')
        box.label(text='G, Z on a point: climb or dip.')
        row = box.row(align=True)
        row.operator('curve.handle_type_set', text='Smooth').type = 'AUTOMATIC'
        row.operator('curve.handle_type_set', text='Sharp').type = 'VECTOR'
        from . import edit_points
        edit_points.draw_curve_point_tools(box)
    else:
        layout.operator('object.editmode_toggle', text='Edit Bridge Curve', icon='EDITMODE_HLT')
    layout.operator('ps1.live_bridge_bake', icon='MESH_DATA')
    layout.operator('ps1.live_bake_check', icon='CHECKMARK')


class PS1_PT_live_bridge(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'PS1 Tools'
    bl_parent_id = 'PS1_PT_main'
    bl_label = 'Live Bridge'
    bl_order = -1

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        return is_bridge(ob) or contract.is_output_of(ob, 'ps1.live_bridge_bake')

    def draw(self, context):
        ob = context.active_object
        if is_bridge(ob):
            draw_controls(self.layout, context, ob)
        else:
            self.layout.label(text='Baked bridge: editing this copy.', icon='MESH_DATA')
            self.layout.operator('ps1.live_bridge_return', icon='CURVE_BEZCURVE')


CLASSES = (PS1_LiveBridgeSettings, PS1_OT_live_bridge_add, PS1_OT_live_bridge_from_edges, PS1_OT_live_bridge_bake, PS1_OT_live_bridge_return,
           PS1_OT_live_bridge_repair, PS1_PT_live_bridge)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Object.ps1_live_bridge = PointerProperty(type=PS1_LiveBridgeSettings)


def unregister():
    del bpy.types.Object.ps1_live_bridge
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
