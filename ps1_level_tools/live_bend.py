# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Bend: bend any mesh along a guide curve, its start end pinned where it is.

A walk, a ledge, a bridge deck, a wall run or a rock shelf is built straight; Live Bend gives it a guide that starts
at the middle of its base at the start end, heading along it, and a Geometry Nodes modifier that carries every vertex
along the guide: how far along the piece a vertex is becomes how far along the guide it goes, and its offsets across
and up are kept square to the guide (the guide's up stays the piece's up, so a bend in plan keeps floors level; a
guide that turns up or down keeps the piece's sides level instead: Curl). The
start end stays exactly where it was, past the guide's end the piece runs straight on, and moving the guide's points
reshapes the piece live.

A mesh only bends where it has rows. Live Bend adds rows (cuts square to the piece, the shape unchanged) wherever
the guide turns more than 15 degrees within a row, and Fit Rows to Bend adds more after the guide is reshaped; a
straight stretch gets none. An initial bend that exceeds the reach rule is refused. If a later guide edit makes a
turn too tight, the modifier warns while it is edited; ease that turn because extra rows cannot prevent the fold.
The inside of a bend should reach at most 0.75 of the guide's turning radius.

Convert to Mesh Copies bakes it; Remove Bend puts the piece back straight.

Which bending tool (the Tool Guide's Shapes & Deforms page says the same):
- Live Bend: a piece that should follow a path you draw, start pinned, any shape of turn, rows only where needed;
- Simple Deform: an even curl about one axis (an arch, a curled shelf), a twist, a taper or a stretch;
- Array Along Curve: a short segment repeated along a curve (a modular path or fence of identical pieces);
- Bend Cuts: even rows for Lattice Wrap or a modifier of your own.
"""
import math

import bmesh
import bpy
from bpy.props import EnumProperty, FloatProperty
from mathutils import Vector
from mathutils.geometry import interpolate_bezier

from . import node_cache
from .live_revolve import _NB
from .package import core

VERSION = 3          # 3: Curl, the frame for a guide that turns up or down; 2: a Warning when a turn of the guide
                     # is too tight for the piece (the reach rule)
GROUP = 'PS1 Live · Bend'
MARKER = 'ps1_live_bend'
REACH = 0.75                       # the inside of a bend reaches at most this share of the turning radius
ROW_TURN = math.radians(15.0)      # the most a row may turn
SLACK = 0.25                       # ... give or take this share of it (the guide is sampled, not exact)
MAX_CUTS = 512
UP = Vector((0.0, 0.0, 1.0))


# ---------------------------------------------------------------------------------------------------------------
# the node group

def make_group():
    return node_cache.current(MARKER, VERSION, GROUP, _build, 'bend_%d' % VERSION)


def _build(ng):
    ng[MARKER] = VERSION
    ng.is_modifier = True
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    s = iface.new_socket('Guide', in_out='INPUT', socket_type='NodeSocketObject')
    s.description = 'The guide curve: the piece follows it from its first point'
    panel = core()._iface_panel(ng, 'Piece Axes', 'Set by Live Bend: where the piece starts and which way it runs '
                                'and stands (in the piece\'s own coordinates)', True)
    for name, default, desc in (('Start', (0.0, 0.0, 0.0), 'The middle of the base at the start end: the guide '
                                 'starts here'),
                                ('Forward', (0.0, 1.0, 0.0), 'The way the piece runs'),
                                ('Up', (0.0, 0.0, 1.0), 'The way the piece stands: kept square to the guide')):
        s = iface.new_socket(name, in_out='INPUT', socket_type='NodeSocketVector', parent=panel)
        s.default_value = default
        s.description = desc
    s = iface.new_socket('Curl', in_out='INPUT', socket_type='NodeSocketBool', parent=panel)
    s.default_value = False
    s.description = ('The guide turns up or down, not left or right (set by Live Bend): the piece\'s sides stay level '
                     'and its top turns with the guide')

    b = _NB(ng)
    gi = b.node('NodeGroupInput', (-1400, 0)).outputs
    go = b.node('NodeGroupOutput', (1000, 0))

    def vmath(op, a, c=None, loc=(0, 0), out='Vector'):
        n = b.node('ShaderNodeVectorMath', loc, operation=op)
        b.feed(n.inputs[0], a)
        if c is not None:
            b.feed(n.inputs[1], c)
        return n.outputs[out]

    def scale(v, f, loc=(0, 0)):
        n = b.node('ShaderNodeVectorMath', loc, operation='SCALE')
        b.feed(n.inputs[0], v)
        b.feed(n.inputs['Scale'], f)
        return n.outputs['Vector']

    info = b.node('GeometryNodeObjectInfo', (-1200, -400), transform_space='RELATIVE')
    b.feed(info.inputs['Object'], gi['Guide'])
    guide = info.outputs['Geometry']
    length = b.node('GeometryNodeCurveLength', (-1000, -500))
    b.feed(length.inputs['Curve'], guide)
    L = length.outputs['Length']

    fwd = vmath('NORMALIZE', gi['Forward'], loc=(-1200, 200))
    up = vmath('NORMALIZE', gi['Up'], loc=(-1200, 100))
    right = vmath('NORMALIZE', vmath('CROSS_PRODUCT', fwd, up, loc=(-1050, 150)), loc=(-950, 150))
    pos = b.node('GeometryNodeInputPosition', (-1200, 400)).outputs['Position']
    d = vmath('SUBTRACT', pos, gi['Start'], loc=(-1050, 350))
    along = vmath('DOT_PRODUCT', d, fwd, loc=(-900, 400), out='Value')
    across = vmath('DOT_PRODUCT', d, right, loc=(-900, 300), out='Value')
    height = vmath('DOT_PRODUCT', d, up, loc=(-900, 200), out='Value')
    clamp = b.node('ShaderNodeClamp', (-750, 400))
    b.feed(clamp.inputs['Value'], along)
    b.feed(clamp.inputs['Min'], 0.0)
    b.feed(clamp.inputs['Max'], L)
    on = clamp.outputs['Result']

    sample = b.node('GeometryNodeSampleCurve', (-550, 0), mode='LENGTH', use_all_curves=False)
    b.feed(sample.inputs['Curves'], guide)
    b.feed(sample.inputs['Length'], on)
    tan = vmath('NORMALIZE', sample.outputs['Tangent'], loc=(-350, 100))
    level = vmath('NORMALIZE', vmath('CROSS_PRODUCT', tan, up, loc=(-250, 50)), loc=(-150, 50))
    # a guide that curls up or down keeps the sides square to the piece's own right: squared to Up they had no
    # direction where the guide stood straight up, and turned over past it (the piece folded at 90 degrees)
    toward = vmath('DOT_PRODUCT', right, tan, loc=(-250, -100), out='Value')
    square = vmath('NORMALIZE', vmath('SUBTRACT', right, scale(tan, toward, (-150, -150)), loc=(-50, -150)),
                   loc=(50, -150))
    curl = b.node('GeometryNodeSwitch', (150, -100), input_type='VECTOR')
    b.feed(curl.inputs['Switch'], gi['Curl'])
    b.feed(curl.inputs['False'], level)
    b.feed(curl.inputs['True'], square)
    side = curl.outputs['Output']
    rise = vmath('CROSS_PRODUCT', side, tan, loc=(-50, 0))
    beyond = b.math('SUBTRACT', along, on, loc=(-550, 300))          # before the start or past the end: straight on
    new = vmath('ADD', sample.outputs['Position'], scale(tan, beyond, (50, 200)), loc=(200, 150))
    new = vmath('ADD', new, scale(side, across, (50, 100)), loc=(300, 100))
    new = vmath('ADD', new, scale(rise, height, (50, 0)), loc=(400, 50))
    # with no guide (or an empty one) the piece stays as it is
    has = b.math('GREATER_THAN', L, 1e-6, loc=(-750, -200))
    pick = b.node('GeometryNodeSwitch', (550, 100), input_type='VECTOR')
    b.feed(pick.inputs['Switch'], has)
    b.feed(pick.inputs['False'], pos)
    b.feed(pick.inputs['True'], new)
    setp = b.node('GeometryNodeSetPosition', (700, 0))
    b.feed(setp.inputs['Geometry'], gi['Geometry'])
    b.feed(setp.inputs['Position'], pick.outputs['Output'])

    # The reach rule, live: the guide's turn at each vertex (the change in its tangent a short way either side) against
    # how far the vertex sits toward the inside of that turn. Past REACH of the turning radius the piece folds there.
    step = b.math('MAXIMUM', b.math('MULTIPLY', L, 0.005, loc=(-750, -700)), 1e-4, loc=(-650, -700))

    def tangent_at(offset, y):
        at = b.node('ShaderNodeClamp', (-450, y))
        b.feed(at.inputs['Value'], b.math('ADD', on, offset, loc=(-550, y)))
        b.feed(at.inputs['Min'], 0.0)
        b.feed(at.inputs['Max'], L)
        smp = b.node('GeometryNodeSampleCurve', (-300, y), mode='LENGTH', use_all_curves=False)
        b.feed(smp.inputs['Curves'], guide)
        b.feed(smp.inputs['Length'], at.outputs['Result'])
        return vmath('NORMALIZE', smp.outputs['Tangent'], loc=(-150, y)), at.outputs['Result']
    t_ahead, s_ahead = tangent_at(step, -800)
    t_back, s_back = tangent_at(b.math('MULTIPLY', step, -1.0, loc=(-650, -900)), -950)
    span = b.math('MAXIMUM', b.math('SUBTRACT', s_ahead, s_back, loc=(0, -900)), 1e-6, loc=(100, -900))
    bend = scale(vmath('SUBTRACT', t_ahead, t_back, loc=(0, -850)), b.math('DIVIDE', 1.0, span, loc=(200, -900)),
                 (300, -850))                                     # curvature: toward the inside, 1 / radius long
    offset = vmath('ADD', scale(side, across, (0, -1050)), scale(rise, height, (0, -1100)), loc=(150, -1050))
    reach = vmath('DOT_PRODUCT', offset, bend, loc=(400, -950), out='Value')
    stat = b.node('GeometryNodeAttributeStatistic', (550, -900), data_type='FLOAT', domain='POINT')
    b.feed(stat.inputs['Geometry'], gi['Geometry'])
    b.feed(stat.inputs['Attribute'], reach)
    warn = b.node('GeometryNodeWarning', (700, -900), warning_type='WARNING')
    b.feed(warn.inputs['Show'], b.math('GREATER_THAN', stat.outputs['Max'], REACH, loc=(650, -1000)))
    warn.inputs['Message'].default_value = ('A turn of the guide is too tight for this piece: its inside reaches past '
                                            '0.75 of the turning radius and folds there. Ease the guide at that turn '
                                            '(Fit Rows to Bend cannot fix it)')
    shown = b.node('GeometryNodeSwitch', (850, 0), input_type='GEOMETRY')     # the warning is checked only if used
    b.feed(shown.inputs['Switch'], warn.outputs['Show'])
    b.feed(shown.inputs['False'], setp.outputs['Geometry'])
    b.feed(shown.inputs['True'], setp.outputs['Geometry'])
    b.feed(go.inputs['Geometry'], shown.outputs['Output'])


# ---------------------------------------------------------------------------------------------------------------
# the piece and its guide

def bend_modifier(ob):
    if ob is None or ob.type != 'MESH':
        return None
    return next((m for m in ob.modifiers if m.type == 'NODES' and m.node_group is not None
                 and m.node_group.get(MARKER) is not None), None)


def guide_of(piece):
    """The curve a bent piece follows (its Live Bend's Guide input), or None."""
    mod = bend_modifier(piece)
    if mod is None:
        return None
    api = core()
    return api.gn_get(mod, api._iface_identifier(mod.node_group, 'Guide'))


def bent_piece(ob):
    """The bent mesh for a selected bent mesh or its guide. A guide's piece is the mesh whose Live Bend follows it,
    not the one the guide's stored name gives: Shift+D copies that name onto the copy's guide, and a rename leaves it
    behind."""
    if ob is None:
        return None
    if bend_modifier(ob) is not None:
        return ob
    if ob.type != 'CURVE' or 'ps1_live_bend_of' not in ob:
        return None
    # the guide's parent and the piece it was made for are the likely ones; any mesh may follow it
    for piece in (ob.parent, bpy.data.objects.get(ob['ps1_live_bend_of'])):
        if guide_of(piece) == ob:
            return piece
    return next((piece for piece in bpy.data.objects if guide_of(piece) == ob), None)


def _axes(ob, axis):
    """(forward, up, right) unit vectors in the mesh's own coordinates."""
    vs = [v.co for v in ob.data.vertices]
    if axis == 'AUTO':
        ext = [max(v[i] for v in vs) - min(v[i] for v in vs) for i in (0, 1)]
        axis = 'X' if ext[0] > ext[1] else 'Y'
    fwd = {'X': Vector((1, 0, 0)), 'Y': Vector((0, 1, 0)), '-X': Vector((-1, 0, 0)), '-Y': Vector((0, -1, 0))}[axis]
    return fwd, UP.copy(), fwd.cross(UP).normalized()


def _dots(me, axis):
    """Every vertex position's dot product with `axis`, as Vector.dot works it out (the float products summed in
    double precision, z first), so each value is the very one a loop over the vertices gives; or None when a
    position is not a number (min and max would then differ from a loop's)."""
    import numpy as np
    co = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get('co', co)
    p = co.reshape(-1, 3) * np.array(axis[:], dtype=np.float32)
    d = (p[:, 2].astype(np.float64) + p[:, 1]) + p[:, 0]
    return None if np.isnan(d).any() else d


def _frame(ob, fwd, up, right):
    """The start point (the middle of the base at the start end), the piece's length and its extents across
    (right, left) and up (above, below the start) in its own coordinates."""
    dots = [_dots(ob.data, axis) for axis in (fwd, right, up)] if len(ob.data.vertices) else [None]
    if any(d is None for d in dots):
        vs = [v.co for v in ob.data.vertices]
        a = [v.dot(fwd) for v in vs]
        r = [v.dot(right) for v in vs]
        u = [v.dot(up) for v in vs]
    else:
        a, r, u = ([float(d.min()), float(d.max())] for d in dots)     # min() and max() are all it needs
    rc = (min(r) + max(r)) / 2
    start = fwd * min(a) + right * rc + up * min(u)
    return start, max(a) - min(a), (max(r) - rc, rc - min(r), max(u) - min(u), 0.0)


def _grown_by(context, ob, slack):
    """The names of ob's modifiers when what they build reaches more than `slack` (its own units) past its mesh (an
    Array, a Mirror, a Solidify): the bend is measured on the mesh and goes after them, so it would end where the
    mesh does. [] when what they build stays within the mesh's bounds."""
    import numpy as np
    names = [m.name for m in ob.modifiers if m.show_viewport]
    if not names:
        return []
    ev = ob.evaluated_get(context.evaluated_depsgraph_get())
    me = ev.to_mesh()
    try:
        built = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get('co', built)
    finally:
        ev.to_mesh_clear()
    bare = np.empty(len(ob.data.vertices) * 3, dtype=np.float32)
    ob.data.vertices.foreach_get('co', bare)
    if not len(built) or not len(bare):
        return []
    built, bare = built.reshape(-1, 3), bare.reshape(-1, 3)
    past = max(float((bare.min(0) - built.min(0)).max()), float((built.max(0) - bare.max(0)).max()))
    return names if past > slack else []


def guide_polyline(piece, guide, per_segment=24):
    """The guide's first spline as points in the piece's own coordinates."""
    if guide is None or guide.type != 'CURVE' or not guide.data.splines:
        return []
    to_piece = piece.matrix_world.inverted_safe() @ guide.matrix_world
    sp = guide.data.splines[0]
    pts = []
    if sp.type == 'BEZIER':
        bps = list(sp.bezier_points)
        pairs = list(zip(bps, bps[1:] + (bps[:1] if sp.use_cyclic_u else [])))
        for a, c in pairs:
            seg = interpolate_bezier(a.co, a.handle_right, c.handle_left, c.co, per_segment + 1)
            pts.extend(seg if not pts else seg[1:])
        if not pairs:
            pts = [bps[0].co.copy()]
    else:
        pts = [Vector(p.co[:3]) for p in sp.points]
        if sp.use_cyclic_u and pts:
            pts.append(pts[0])
    out = []
    for p in pts:
        q = to_piece @ Vector(p)
        if not out or (q - out[-1]).length > 1e-9:
            out.append(q)
    return out


def curls(poly, start, right, up, tol):
    """Whether a guide (its points in the piece's coordinates) stays in the upright plane the piece runs in and leaves
    the level of its start: it turns up or down, and the piece's sides keep square to its right (Curl). On such a guide
    that frame is the one squared to Up wherever that one has a direction, so setting it changes no sound piece."""
    return (len(poly) > 1 and all(abs((p - start).dot(right)) <= tol for p in poly)
            and any(abs((p - start).dot(up)) > tol for p in poly))


def curled(mod):
    """The Live Bend modifier's Curl (False on a group from before it)."""
    api = core()
    ident = api._iface_identifier(mod.node_group, 'Curl')
    return bool(api.gn_get(mod, ident)) if ident is not None else False


def keep_curl(piece, mod):
    """Set Curl on a bent piece whose guide turns up or down (a piece bent before Curl, whose frame folded where its
    guide stood straight up). Returns whether it was set."""
    api = core()
    ident = api._iface_identifier(mod.node_group, 'Curl')
    if ident is None:
        return False
    guide = api.gn_get(mod, api._iface_identifier(mod.node_group, 'Guide'))
    fwd, up = (Vector(api.gn_get(mod, api._iface_identifier(mod.node_group, n))).normalized()
               for n in ('Forward', 'Up'))
    start = Vector(api.gn_get(mod, api._iface_identifier(mod.node_group, 'Start')))
    tile = (piece.get('ps1_piece_tile') or api.tile_size(bpy.context)) / max(piece.matrix_world.to_scale().x, 1e-9)
    if not curls(guide_polyline(piece, guide), start, fwd.cross(up).normalized(), up, 1e-4 * tile):
        return False
    api.gn_set(mod, ident, True)
    piece.update_tag()
    return True


def _turns(poly):
    """Arc length at each point and the turn (radians) at each inner point."""
    acc = [0.0]
    for a, c in zip(poly, poly[1:]):
        acc.append(acc[-1] + (c - a).length)
    turn = [0.0] * len(poly)
    for i in range(1, len(poly) - 1):
        u, w = poly[i] - poly[i - 1], poly[i + 1] - poly[i]
        if u.length > 1e-12 and w.length > 1e-12:
            turn[i] = u.angle(w, 0.0)
    return acc, turn


def plain_curve(guide):
    """A guide with a bevel or extrusion evaluates to a mesh, and the piece cannot follow a mesh."""
    d = guide.data
    return not (d.bevel_depth > 0 or d.extrude > 0 or (d.bevel_mode == 'OBJECT' and d.bevel_object is not None))


def check(piece):
    """What the selected bend asks of the piece: (tightest radius, the radius the piece needs there, the most a row
    turns, rows to add) in the piece's tiles, or None without a guide."""
    import numpy as np
    mod = bend_modifier(piece)
    if mod is None:
        return None
    api = core()
    guide = api.gn_get(mod, api._iface_identifier(mod.node_group, 'Guide'))
    poly = guide_polyline(piece, guide)
    if len(poly) < 2:
        return None
    if not plain_curve(guide):
        return dict(tight=None, most_turn=0.0, cuts=0, bevelled=True)
    fwd, up = (Vector(api.gn_get(mod, api._iface_identifier(mod.node_group, n))).normalized()
               for n in ('Forward', 'Up'))
    right = fwd.cross(up).normalized()
    start = Vector(api.gn_get(mod, api._iface_identifier(mod.node_group, 'Start')))
    curl = curled(mod)
    ext = piece.get('ps1_live_bend_extent') or _frame(piece, fwd, up, right)[2]
    acc, turn = _turns(poly)
    worst = None                                  # (excess, radius, need)
    for i in range(1, len(poly) - 1):
        if turn[i] < 1e-6:
            continue
        span = (acc[i + 1] - acc[i - 1]) / 2
        radius = span / turn[i]
        t = (poly[i + 1] - poly[i - 1]).normalized()
        side = right - right.dot(t) * t if curl else t.cross(up)       # as the group frames it (Curl)
        if side.length < 1e-6:
            continue
        side.normalize()
        rise = side.cross(t)
        k = ((poly[i + 1] - poly[i]).normalized() - (poly[i] - poly[i - 1]).normalized())
        a, c = k.dot(side), k.dot(rise)         # the way the guide turns, across and up
        n = math.hypot(a, c) or 1.0
        a, c = a / n, c / n
        # how far the piece reaches toward the inside of the turn: its bounding corners
        reach = max(r * a + h * c for r in (ext[0], -ext[1]) for h in (ext[3], ext[2]))
        need = reach / REACH
        if need > radius and (worst is None or need - radius > worst[0]):
            worst = (need - radius, radius, need)
    dots = _dots(piece.data, fwd)
    at = start.dot(fwd)
    rows = sorted({round(v.co.dot(fwd) - at, 6) for v in piece.data.vertices} if dots is None else
                  {round(x - at, 6) for x in np.unique(dots).tolist()})        # the same values, read at once
    most, cuts = 0.0, 0
    for a, c in zip(rows, rows[1:]):
        bent = sum(turn[i] for i in range(1, len(poly) - 1) if a < acc[i] <= c)
        most = max(most, bent)
        cuts += _row_cuts(a, c, bent, piece)
    t = (piece.get('ps1_piece_tile') or api.tile_size(bpy.context)) / piece.matrix_world.to_scale().x
    return dict(tight=None if worst is None else (worst[1] / t, worst[2] / t), most_turn=math.degrees(most),
                cuts=cuts, bevelled=False)


def _row_cuts(a, c, bent, piece):
    """How many cuts the row from a to c needs to turn ROW_TURN or less each, none where a row would get shorter than
    a twentieth of a tile (a kink in the guide: rows cannot smooth it; the reach check reports it)."""
    if bent <= ROW_TURN * (1.0 + SLACK):
        return 0
    n = math.ceil(bent / ROW_TURN - SLACK) - 1
    sx = abs(piece.matrix_world.to_scale().x)
    if sx <= 1e-9:
        return 0
    t = (piece.get('ps1_piece_tile') or core().tile_size(bpy.context)) / sx
    return max(0, min(n, int((c - a) / (0.05 * t)) - 1))


def fit_rows(piece):
    """Cut the piece square to its axis wherever a row would turn more than ROW_TURN along the guide. Returns the
    number of cuts."""
    mod = bend_modifier(piece)
    api = core()
    guide = api.gn_get(mod, api._iface_identifier(mod.node_group, 'Guide'))
    poly = guide_polyline(piece, guide)
    if len(poly) < 2:
        return 0
    fwd = Vector(api.gn_get(mod, api._iface_identifier(mod.node_group, 'Forward'))).normalized()
    start = Vector(api.gn_get(mod, api._iface_identifier(mod.node_group, 'Start'))).dot(fwd)
    acc, turn = _turns(poly)
    me = piece.data
    rows = sorted({round(v.co.dot(fwd) - start, 6) for v in me.vertices})
    cuts = []
    for a, c in zip(rows, rows[1:]):
        bent = sum(turn[i] for i in range(1, len(poly) - 1) if a < acc[i] <= c)
        n = _row_cuts(a, c, bent, piece)
        cuts.extend(a + (c - a) * k / (n + 1) for k in range(1, n + 1))
    if not cuts:
        return 0
    if len(cuts) > MAX_CUTS:
        raise ValueError(f'The bend would need {len(cuts)} more rows (at most {MAX_CUTS}); '
                         'make the guide gentler or the piece shorter')
    bm = bmesh.new()
    bm.from_mesh(me)
    for s in cuts:
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-6 * max(1.0, abs(s)),
                               plane_co=fwd * (start + s), plane_no=fwd)
    bm.to_mesh(me)
    bm.free()
    me.update()
    return len(cuts)


def arc_guide(start, fwd, side, length, angle, name):
    """A guide curve (in the piece's own coordinates) from `start` along `fwd`, turning by `angle` toward `side`
    over `length`: a circular arc in Bezier segments of 90 degrees or less."""
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    cu.twist_mode = 'Z_UP'
    cu.resolution_u = 24
    sp = cu.splines.new('BEZIER')
    if angle < 1e-6:
        sp.bezier_points.add(1)
        ends = [(start, fwd), (start + fwd * length, fwd)]
        h = length / 3
    else:
        rho = length / angle
        n = max(1, math.ceil(angle / (math.pi / 2) - 1e-9))
        sp.bezier_points.add(n)
        step = angle / n
        h = 4.0 / 3.0 * math.tan(step / 4) * rho
        ends = []
        for k in range(n + 1):
            phi = step * k
            ends.append((start + fwd * (rho * math.sin(phi)) + side * (rho * (1 - math.cos(phi))),
                         fwd * math.cos(phi) + side * math.sin(phi)))
    for bp, (co, tan) in zip(sp.bezier_points, ends):
        bp.handle_left_type = bp.handle_right_type = 'ALIGNED'
        bp.co = co
        bp.handle_left = co - tan * h
        bp.handle_right = co + tan * h
    return cu


DIRECTIONS = [('LEFT', 'Left', 'Turn to the left, seen from above (the piece stays level)'),
              ('RIGHT', 'Right', 'Turn to the right, seen from above'),
              ('UP', 'Up', 'Curl upward (a ramp that lifts, a curling shelf)'),
              ('DOWN', 'Down', 'Curl downward (an overhang, a drooping ledge)')]
AXES = [('AUTO', 'Longest', 'Along the piece\'s longer side seen from above'), ('X', '+X', ''), ('-X', '-X', ''),
        ('Y', '+Y', ''), ('-Y', '-Y', '')]


class PS1_OT_live_bend_add(bpy.types.Operator):
    """Bend the selected mesh along a guide, its start end pinned where it is: the guide starts at the middle of the
piece's base at its start end. Tab on the guide and move its points to reshape the piece live (Fit Rows to Bend adds
rows a new turn needs). An initial turn that is too tight is refused; if later edits make one too tight, the
modifier warns while you edit the guide. Ease that turn: Fit Rows cannot fix the fold. Shift-select a curve too to
use it as the guide; it must start at that point, heading along the piece"""
    bl_idname = 'ps1.live_bend_add'
    bl_label = 'Live Bend'
    bl_options = {'REGISTER', 'UNDO'}

    axis: EnumProperty(name='Along', items=AXES, default='AUTO', description='Which way the piece runs')
    flip: bpy.props.BoolProperty(name='Start at the Other End', default=False,
                                 description='Pin the other end and bend from there')
    direction: EnumProperty(name='Turn', items=DIRECTIONS, default='LEFT')
    angle: FloatProperty(name='Angle', subtype='ANGLE', default=math.radians(90.0), min=0.0, max=math.radians(720.0),
                         description='How far the drawn guide turns over the piece\'s length (a circular arc, less '
                                     'than a full turn). Ignored with a guide curve of your own')

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if context.mode == 'OBJECT' and ob is not None and ob.type == 'MESH' and bend_modifier(ob) is None:
            return True
        cls.poll_message_set('Select a mesh (Object Mode) that has no Live Bend yet; Shift-select a curve too to use '
                             'it as the guide')
        return False

    def execute(self, context):
        api = core()
        ob = context.active_object
        if ob.library or not ob.data.is_editable:
            # nothing can be added to a linked object: the guide was made and the build then failed half done
            self.report({'WARNING'}, f'{ob.name} is linked from another file; make it local first')
            return {'CANCELLED'}
        if not ob.data.vertices:
            self.report({'WARNING'}, f'{ob.name} has no vertices to bend')
            return {'CANCELLED'}
        if ob.data.users > 1:
            self.report({'WARNING'}, f'{ob.name} shares its mesh with other objects; make it single-user first '
                                     '(Object > Relations > Make Single User > Object & Data)')
            return {'CANCELLED'}
        # a mirrored object's world scale reads (-1, -1, -1) for a Scale of (-1, 1, 1): its handedness says it
        sc = ob.matrix_world.to_scale()
        if min(abs(c) for c in sc) <= 1e-9:
            self.report({'WARNING'}, f'{ob.name} has zero scale on an axis; give it a non-zero Scale first')
            return {'CANCELLED'}
        if ob.matrix_world.to_3x3().determinant() < 0:
            self.report({'WARNING'}, f'{ob.name} is mirrored (a negative scale); apply its scale first (Ctrl+A > '
                                     'Scale)')
            return {'CANCELLED'}
        if max(sc) - min(sc) > 1e-4 * max(sc):
            self.report({'WARNING'}, f'{ob.name} is scaled unevenly ({sc.x:.3g}, {sc.y:.3g}, {sc.z:.3g}); apply its '
                                     'scale first (Ctrl+A > Scale)')
            return {'CANCELLED'}
        t = api.tile_size(context)
        grown = _grown_by(context, ob, 0.01 * t / sc.x)
        if grown:
            self.report({'WARNING'}, f'{ob.name}\'s modifiers ({", ".join(grown)}) make it bigger than its mesh, and '
                                     'Live Bend measures the mesh alone, so only part of it would bend. Apply them '
                                     'first (Ctrl+A > Visual Geometry to Mesh)')
            return {'CANCELLED'}
        fwd, up, right = _axes(ob, self.axis)
        if self.flip:
            fwd, right = -fwd, -right
        start, length, ext = _frame(ob, fwd, up, right)
        if length < 1e-6:
            self.report({'WARNING'}, f'{ob.name} has no length along {self.axis}; choose another Along')
            return {'CANCELLED'}
        own = [o for o in context.selected_objects if o.type == 'CURVE' and o is not ob]
        tile_scale = sc.x
        if own:
            guide = own[0]
            poly = guide_polyline(ob, guide)
            if len(poly) < 2:
                self.report({'WARNING'}, f'{guide.name} has no points to follow')
                return {'CANCELLED'}
            if not plain_curve(guide):
                self.report({'WARNING'}, f'{guide.name} has a bevel or extrusion (Object Data › Geometry); the piece '
                                         'follows a plain curve only: set Depth and Extrude to 0')
                return {'CANCELLED'}
            if (poly[0] - start).length * tile_scale > 0.1 * t or (poly[1] - poly[0]).normalized().dot(fwd) < 0.996:
                self.report({'WARNING'}, f'{guide.name} must start at the middle of the base at the piece\'s start end, '
                                         'heading along the piece (snap its first point there and turn its first '
                                         'handle along the piece); or run Live Bend with only the mesh selected and '
                                         'it draws a guide that does')
                return {'CANCELLED'}
        else:
            side = {'LEFT': -right, 'RIGHT': right, 'UP': up, 'DOWN': -up}[self.direction]
            # the drawn arc is flat: a full turn brings the piece's far end round onto its start, and more runs it
            # through itself
            if self.angle >= math.tau - 1e-6:
                self.report({'WARNING'}, f'A turn of {math.degrees(self.angle):.0f} degrees brings the piece round '
                                         'onto itself: turn it less than 360 degrees')
                return {'CANCELLED'}
            # the reach rule: the inside of the arc reaches at most REACH of its radius
            inside = {'LEFT': ext[1], 'RIGHT': ext[0], 'UP': ext[2], 'DOWN': ext[3]}[self.direction]
            if self.angle > 1e-6 and inside > REACH * length / self.angle + 1e-9:
                most = REACH * length / inside
                self.report({'WARNING'}, f'A turn of {math.degrees(self.angle):.0f} degrees over {length * tile_scale / t:.1f} '
                                         f'tiles is too tight for a piece reaching {inside * tile_scale / t:.2f} tiles '
                                         f'to the inside: at most {math.degrees(most):.0f} degrees (or a longer piece)')
                return {'CANCELLED'}
            guide = bpy.data.objects.new(ob.name + ' Bend Guide',
                                         arc_guide(start, fwd, side, length, self.angle, ob.name + ' Bend Guide'))
            api._link(context, guide)
            guide.parent = ob                   # moving the piece moves its guide
            guide.matrix_world = ob.matrix_world.copy()
        had_bend_of = 'ps1_live_bend_of' in guide
        prev_bend_of = guide.get('ps1_live_bend_of')
        had_extent = 'ps1_live_bend_extent' in ob
        prev_extent = ob.get('ps1_live_bend_extent')
        guide['ps1_live_bend_of'] = ob.name
        mod = ob.modifiers.new('PS1 Live Bend', 'NODES')
        mod.node_group = make_group()
        for name, value in (('Guide', guide), ('Start', start), ('Forward', fwd), ('Up', up)):
            api.gn_set(mod, api._iface_identifier(mod.node_group, name), value)
        mod.show_in_editmode = True
        ob['ps1_live_bend_extent'] = list(ext)
        ob['ps1_piece_tile'] = ob.get('ps1_piece_tile') or t
        keep_curl(ob, mod)                  # a guide that turns up or down: the sides stay level
        try:
            added = fit_rows(ob)
        except ValueError as exc:
            ob.modifiers.remove(mod)
            if had_extent:
                ob['ps1_live_bend_extent'] = prev_extent
            elif 'ps1_live_bend_extent' in ob:
                del ob['ps1_live_bend_extent']
            if not own:
                cu = guide.data
                bpy.data.objects.remove(guide)
                if cu is not None and cu.users == 0:
                    bpy.data.curves.remove(cu)
            elif had_bend_of:
                guide['ps1_live_bend_of'] = prev_bend_of
            elif 'ps1_live_bend_of' in guide:
                del guide['ps1_live_bend_of']
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        ob.update_tag()
        result = check(ob)
        for o in context.selected_objects:
            o.select_set(False)
        guide.select_set(True)
        ob.select_set(True)
        api._activate(context, guide if not own else ob)
        msg = f'{ob.name} follows {guide.name}' + (f'; {added} rows added where it turns' if added else '')
        if result and result['tight']:
            msg += (f'. A turn is too tight for the piece: radius {result["tight"][0]:.2f} tiles, it needs '
                    f'{result["tight"][1]:.2f} (reach rule); ease the guide there')
            self.report({'WARNING'}, msg)
        else:
            self.report({'INFO'}, msg + '. Tab on the guide to reshape it; Convert to Mesh Copies bakes it')
        return {'FINISHED'}


class PS1_OT_live_bend_rows(bpy.types.Operator):
    """Add rows to the bent piece wherever the guide now turns more than 15 degrees within a row (cuts square to the
piece; its shape is unchanged)"""
    bl_idname = 'ps1.live_bend_rows'
    bl_label = 'Fit Rows to Bend'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode == 'OBJECT' and bent_piece(context.active_object) is not None:
            return True
        cls.poll_message_set('Select a piece with a Live Bend, or its guide (Object Mode)')
        return False

    def execute(self, context):
        piece = bent_piece(context.active_object)
        if not piece.data.is_editable:
            self.report({'WARNING'}, f'{piece.name} is linked from another file; make it local first')
            return {'CANCELLED'}
        if piece.data.users > 1:
            self.report({'WARNING'}, f'{piece.name} shares its mesh with other objects; make it single-user first '
                                     '(Object > Relations > Make Single User > Object & Data)')
            return {'CANCELLED'}
        try:
            added = fit_rows(piece)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        piece.update_tag()
        self.report({'INFO'}, f'{added} rows added' if added else 'Every row already turns 15 degrees or less')
        return {'FINISHED'}


class PS1_OT_live_bend_remove(bpy.types.Operator):
    """Take the Live Bend off: the piece is straight again (rows added for the bend stay) and its guide is deleted"""
    bl_idname = 'ps1.live_bend_remove'
    bl_label = 'Remove Bend'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode == 'OBJECT' and bent_piece(context.active_object) is not None:
            return True
        cls.poll_message_set('Select a piece with a Live Bend, or its guide (Object Mode)')
        return False

    def execute(self, context):
        api = core()
        piece = bent_piece(context.active_object)
        guide = guide_of(piece)
        piece.modifiers.remove(bend_modifier(piece))
        # The guide Live Bend drew or took goes with the bend, unless another piece's bend still follows it (a piece
        # copied alone with Shift+D shares its guide). Its stored name is no test: a copy or a rename changes it.
        if guide is not None and 'ps1_live_bend_of' in guide and \
                not any(guide_of(o) == guide for o in bpy.data.objects):
            bpy.data.objects.remove(guide)
        for key in ('ps1_live_bend_extent',):
            if key in piece:
                del piece[key]
        api._activate(context, piece)
        return {'FINISHED'}


def draw_status(layout, context):
    """The selected bend: its guide, the tightest turn against what the piece needs, rows."""
    piece = bent_piece(context.active_object)
    if piece is None:
        return
    box = layout.box()
    box.label(text=f'Live Bend: {piece.name}', icon='MOD_CURVE')
    r = check(piece)
    if r is None:
        box.label(text='No guide: the piece is straight', icon='ERROR')
    else:
        if r['bevelled']:
            row = box.row()
            row.alert = True
            row.label(text='The guide has a bevel: the piece is straight', icon='ERROR')
        if r['tight']:
            row = box.row()
            row.alert = True
            row.label(text=f'Too tight: radius {r["tight"][0]:.2f}, needs {r["tight"][1]:.2f} tiles', icon='ERROR')
        if r['cuts']:
            row = box.row()
            row.alert = True
            row.label(text=f'A row turns {r["most_turn"]:.0f}°: Fit Rows adds {r["cuts"]}', icon='ERROR')
    row = box.row(align=True)
    row.operator('ps1.live_bend_rows', icon='MOD_MULTIRES')
    row.operator('ps1.live_bend_remove', icon='X')
    box.operator('ps1.live_bake_check', icon='CHECKMARK')


CLASSES = (PS1_OT_live_bend_add, PS1_OT_live_bend_rows, PS1_OT_live_bend_remove)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
