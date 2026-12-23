# SPDX-License-Identifier: GPL-3.0-or-later
"""Drag handles on live pieces: arrows in the viewport on the active live piece that change its size as you
drag them, snapping to quarter tiles, instead of typing the number in the sidebar or F9.

- Up arrows: a Live Tower's or Pedestal's height, a Battlement's wall and merlon height, a Fence's height, a Live
  Bridge's arch, a Live Cave's or Tunnel's height, a spline Wall's, Cliff's or Mountain's base height.
- Side arrows: the width (or thickness) of a Battlement, Stair Flight, Live Bridge deck, Cliff Walk, Arch Arcade,
  Live Cave or Tunnel, a spline Wall's thickness, a Cliff's or Mountain's ledge and back slope depth, and a
  Tower's radius.
- Down arrows: a Cliff Walk's rock depth, an Arch Arcade's piers.
- End arrows: the far end of a piece's guide (a bridge, a cave, a cliff walk, stairs, a battlement, a fence), dragged
  along its own direction to make the piece longer or shorter. The start is left where it is: a piece started from
  edges stays on its ledge.
- Guide-point arrows on a Live Cave or Tunnel: a side arrow at the wall and an up arrow at the roof of each guide
  point but the first (it sits on the opening). In Object Mode every point has them and a drag changes that point; in
  Edit Mode the selected points have them and a drag scales all of them by the ratio dragged, as Alt+S scales their
  size. A point's radius is its size and its Tilt its width on top (live_cave), so the cave widens or rises round that
  point only, and a wider ring gets more faces, not bigger ones.

Each arrow sits where the edge it moves is: the tip of a height arrow is the top of the wall, the tip of a width arrow
is the side of the deck (`tests/test_drag_handles.py` checks every one against the evaluated geometry). Arrows are
drawn in Object Mode for the active, selected live piece (and a cave's or tunnel's guide-point arrows in Edit Mode on
its guide), while Show Drag Handles is on (Start Here, or the add-on's
preferences) and the viewport's gizmos are shown.

Dragging runs the Drag Handle operator: it snaps to the handle's step (a quarter tile) unless Ctrl is held, moves a
tenth as fast with Shift, shows the value in the header, Esc or right-click puts the value back, and each drag is one
undo step. Everything a handle reads or writes goes through the piece's own controls (its node group inputs or, for
the Live Bridge, its settings), so a dragged piece is no different from a typed one."""
import math

import numpy as np

import bpy
from bpy.props import StringProperty
from mathutils import Matrix, Vector
from mathutils.geometry import interpolate_bezier
from .package import core

UP = Vector((0.0, 0.0, 1.0))
STEP = 0.25                      # tiles: what a drag snaps to
COLOURS = {'up': (0.95, 0.75, 0.2), 'side': (0.3, 0.8, 0.95), 'down': (0.95, 0.5, 0.25), 'end': (0.9, 0.4, 0.85),
           # a Live Cave's or Tunnel's guide-point arrows, apart from its whole-cave Width and Height
           'point_side': (0.35, 0.95, 0.6), 'point_up': (0.75, 0.95, 0.35)}


# ---------------------------------------------------------------------------
# One reading per redraw
# ---------------------------------------------------------------------------
# The gizmo group's poll and draw_prepare run on every redraw, and each arrow's frame, value and scale read the
# piece again: the same node inputs, the same guide and, for a cave's guide-point arrows, the same evaluated mesh
# measured round the same point (about 9 ms a redraw on a default Live Cave). While they run (`_redraw`), what the
# arrows read is shared: node inputs and the guide within that one call, the evaluated mesh and its measurements
# for as long as the scene's generation (scene_index) stays the same. A drag reads afresh at every step.

_READING = [None]         # while poll or draw_prepare runs: what this one call has read


class _redraw:
    def __enter__(self):
        self._outer = _READING[0]
        if self._outer is None:
            _READING[0] = {}
        return self

    def __exit__(self, *_exc):
        _READING[0] = self._outer
        return False


def _shared(key, compute):
    """compute(), once per poll or draw_prepare for `key`; afresh outside them."""
    memo = _READING[0]
    if memo is None:
        return compute()
    try:
        return memo[key]
    except KeyError:
        value = memo[key] = compute()
        return value


def _kept(key, compute):
    """compute(), once per scene generation for `key` while drawing (plain values or copies only); afresh outside."""
    if _READING[0] is None:
        return compute()
    from . import scene_index
    try:
        layer = bpy.context.view_layer.as_pointer()
    except (AttributeError, ReferenceError):
        return compute()
    return scene_index.kept(('live_handles', layer) + key, compute)


def _changed():
    """A handle wrote the piece: a reading kept from before must not be used again."""
    from . import scene_index
    scene_index.bump()


# ---------------------------------------------------------------------------
# Reading the piece
# ---------------------------------------------------------------------------

def _sock(ob, mod, name, default=None):
    def read():
        api = core()
        ident = api._iface_identifier(mod.node_group, name)
        return default if ident is None else api.gn_get(mod, ident, default)
    if _READING[0] is None or mod is None:
        return read()
    try:
        return _shared(('sock', mod.as_pointer(), name, default), read)
    except TypeError:                 # an unhashable default
        return read()


def _set_sock(ob, mod, name, value):
    api = core()
    ident = api._iface_identifier(mod.node_group, name)
    if ident is not None:
        api.gn_set(mod, ident, value)
        ob.update_tag(refresh={'DATA'})
        if ob.type == 'CURVE':
            ob.data.update_tag()
        _changed()


def _sock_range(mod, name):
    """(least, most) the node-group input `name` takes (its field in the modifier stops there), or None."""
    ng = getattr(mod, 'node_group', None) if mod is not None else None
    if ng is None:
        return None
    for item in ng.interface.items_tree:
        if getattr(item, 'item_type', 'SOCKET') == 'SOCKET' and item.in_out == 'INPUT' and item.name == name:
            lo, hi = getattr(item, 'min_value', None), getattr(item, 'max_value', None)
            return None if lo is None or hi is None else (float(lo), float(hi))
    return None


def _modifier(ob):
    def find():
        from . import live_node_assets
        if ob.get('ps1_live_asset') in ('live_tower', 'live_pedestal') or ob.get('ps1_live_asset') in live_node_assets.ASSET_TYPES:
            return live_node_assets.modifier(ob)
        return None
    if _READING[0] is None:
        return find()
    return _shared(('modifier', ob.as_pointer()), find)


def _spline_points(spline, res=None):
    """(local points, radii) along a spline as Blender evaluates it: Bezier segments sampled at the spline's own
    resolution (`res` overrides it), a closed poly spline closed back to its first point. A NURBS spline is read
    from its control points, which only approximates it (the live guides are Bezier or poly)."""
    if res is None:
        res = max(int(getattr(spline, 'resolution_u', 12) or 12), 1)
    if spline.type == 'BEZIER':
        bp = spline.bezier_points
        n = len(bp)
        segs = n if spline.use_cyclic_u else n - 1
        pts, radii = [], []
        for i in range(max(segs, 0)):
            a, b = bp[i], bp[(i + 1) % n]
            seg = interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, res + 1)
            for k, p in enumerate(seg):
                if pts and k == 0:
                    continue
                pts.append(Vector(p))
                radii.append(a.radius + (b.radius - a.radius) * k / res)
        if not pts and n:
            pts, radii = [bp[0].co.copy()], [bp[0].radius]
        return pts, radii
    pts = [Vector(p.co[:3]) for p in spline.points]
    radii = [p.radius for p in spline.points]
    if spline.use_cyclic_u and len(pts) > 2:
        pts, radii = pts + [pts[0].copy()], radii + [radii[0]]
    return pts, radii


def _guide(ob):
    """The guide's main spline (the first open one, or the first) as local points and radii (shared by the arrows
    of one redraw: read them, do not change them)."""
    def read():
        splines = list(ob.data.splines)
        if not splines:
            return [], []
        sp = next((s for s in splines if not s.use_cyclic_u), splines[0])
        return _spline_points(sp)
    return _shared(('guide', ob.as_pointer()), read) if _READING[0] is not None else read()


def _length(points):
    return sum((b - a).length for a, b in zip(points, points[1:]))


def _at(points, distance):
    """(position, unit tangent) at `distance` along a polyline."""
    if len(points) < 2:
        return (points[0].copy() if points else Vector()), Vector((1.0, 0.0, 0.0))
    left = max(0.0, distance)
    for a, b in zip(points, points[1:]):
        seg = (b - a).length
        if seg <= 1e-12:
            continue
        if left <= seg:
            return a.lerp(b, left / seg), (b - a).normalized()
        left -= seg
    a, b = points[-2], points[-1]
    return b.copy(), (b - a).normalized() if (b - a).length > 1e-12 else Vector((1.0, 0.0, 0.0))


def _flat(v):
    f = Vector((v.x, v.y, 0.0))
    return f.normalized() if f.length > 1e-9 else Vector((1.0, 0.0, 0.0))


def _left(tangent):
    return UP.cross(_flat(tangent)).normalized()


def _world(ob, origin, axis):
    """World origin and unit axis, and how many world units one local unit along the axis is."""
    M = ob.matrix_world
    o = M @ origin
    a = M.to_3x3() @ axis
    s = a.length
    return o, (a / s if s > 1e-12 else axis), s


# ---------------------------------------------------------------------------
# Handles
# ---------------------------------------------------------------------------

class Handle:
    """One drag handle: where it stands (`frame` → world origin, unit axis, and the world offset of its tip along
    the axis), how a world offset maps to the piece's value, and how it writes the value back. `kind` 'end' handles
    move the guide's last point instead of a value."""

    def __init__(self, ident, label, kind, read, write, frame, scale, lo=0.0, hi=1e6, base=0.0, step=STEP, unit='tiles',
                 save=None, restore=None, moves_guide=False):
        self.id, self.label, self.kind = ident, label, kind
        self.moves_guide = moves_guide or kind == 'end'       # writes the curve's points, not a setting
        self.read, self.write, self.frame = read, write, frame
        self.scale, self.lo, self.hi, self.base, self.step, self.unit = scale, lo, hi, base, step, unit
        # the setting as stored, to put back on Esc: a cave's arrow reads the size it is built at, which is the
        # opening's when the setting is 0 ("as the opening"), and writing that back would change the cave
        self.save = save or read
        self.restore = restore or write

    def offset_of(self, ob, value):
        """World offset of the tip along the axis for `value`."""
        return self.base_of(ob) + value * self.scale(ob)

    def value_of(self, ob, offset):
        s = self.scale(ob)
        return (offset - self.base_of(ob)) / s if abs(s) > 1e-12 else self.read(ob)

    def base_of(self, ob):
        return self.base(ob) if callable(self.base) else self.base

    def step_of(self, ob):
        """What a drag snaps to, in the handle's own unit. A handle in scene units passes a callable: a quarter of
        the piece's tile, so the snap is the same quarter tile in metres, RAW units (tile 2048) or a custom tile."""
        return self.step(ob) if callable(self.step) else self.step

    def clamp(self, value, ob=None):
        lo = self.lo(ob) if callable(self.lo) else self.lo
        hi = self.hi(ob) if callable(self.hi) else self.hi
        return lo if hi < lo else min(max(value, lo), hi)


def _tile(ob, mod):
    t = _sock(ob, mod, 'Tile Size', None) if mod is not None else None
    try:
        return float(t if t else ob.get('ps1_piece_tile', core().tile_size(bpy.context)))
    except (TypeError, ValueError):
        return 2.048


def _socket_handle(ident, label, kind, name, frame, factor=1.0, lo=0.0, hi=200.0, base=0.0, in_tiles=True, step=STEP):
    """A handle on a node-group input. `factor`: world offset per value per tile (0.5 for a half-width arrow);
    `base`: a callable giving the world offset the value starts from. `lo` and `hi` are held within the input's own
    range: an arrow wrote values the setting itself does not take (a Cliff Walk's Rock Depth to 40 of its 20)."""
    def lowest(ob):
        r = _sock_range(_modifier(ob), name)
        return lo if r is None else max(lo, r[0])

    def highest(ob):
        r = _sock_range(_modifier(ob), name)
        return hi if r is None else min(hi, r[1])

    def read(ob):
        return float(_sock(ob, _modifier(ob), name, 0.0))

    def write(ob, value):
        _set_sock(ob, _modifier(ob), name, value)

    def scale(ob):
        mod = _modifier(ob)
        unit = _tile(ob, mod) if in_tiles else 1.0
        framed = frame(ob)
        return unit * factor * (1.0 if framed is None else framed[2])

    def placed(ob):                    # (origin, axis), or None: the arrow has nowhere to stand (it is hidden)
        framed = frame(ob)
        return None if framed is None else framed[:2]

    return Handle(ident, label, kind, read, write, placed, scale, lowest, highest, base,
                  step if in_tiles else (lambda ob: STEP * _tile(ob, _modifier(ob))), 'tiles' if in_tiles else 'units')


def _end_tile(ob):
    """The piece's tile (scene units): its node group's, or a Live Bridge's own setting."""
    mod = _modifier(ob)
    if mod is not None:
        return _tile(ob, mod)
    return float(getattr(getattr(ob, 'ps1_live_bridge', None), 'tile', 2.048) or 2.048)


def _guide_end(ob):
    """(local end point, unit direction along the guide there, the guide point before it) of the guide's open
    spline, or None: a closed guide has no end, and one shrunk to a point no direction to drag it along."""
    sp = next((s for s in ob.data.splines if not s.use_cyclic_u), None)
    if sp is None:
        return None
    pts, _r = _guide(ob)              # the first open spline, as `sp`
    for a in reversed(pts[:-1]):
        d = pts[-1] - a
        if d.length > 1e-9:
            break
    else:
        return None
    ctrl = sp.bezier_points if sp.type == 'BEZIER' else sp.points
    prev = Vector(ctrl[-2].co[:3]) if len(ctrl) > 1 else pts[0]
    return pts[-1], d.normalized(), prev


def _end_handle():
    """The far end of the guide, dragged along its own direction, in the piece's tiles as it stands (the object's
    scale along the arrow counts). None on a closed guide. It stops a quarter tile past the guide point before the
    end: dragged further back, a guide folded back over itself, or shrank to a point and left the arrow nothing to
    drag along."""
    def frame(ob):
        e = _guide_end(ob)
        if e is None:
            return None
        o, a, _s = _world(ob, e[0], e[1])
        return o, a

    def unit(ob):
        """World units a tile of the piece is along the arrow."""
        e = _guide_end(ob)
        return _end_tile(ob) * (1.0 if e is None else _world(ob, e[0], e[1])[2])

    def lowest(ob):
        e = _guide_end(ob)
        u = unit(ob)
        if e is None or u <= 1e-12:
            return 0.0
        o, a, _s = _world(ob, e[0], e[1])
        reach = (o - ob.matrix_world @ e[2]).dot(a)       # from the point before the end, along the arrow
        return min(0.0, STEP - reach / u)

    return Handle('end', 'Guide End', 'end', None, None, frame, unit, lowest, 1e6, 0.0, STEP)


# --- the frames: (local origin, local axis, local-to-world scale along it) per piece

def _mid_frame(ob, along=0.5, flat_base=False, lateral=0.0, up=0.0, axis='up'):
    pts, _r = _guide(ob)
    if not pts:
        return Vector(), UP, 1.0
    if flat_base:
        base_z = pts[0].z
        plan = [Vector((p.x, p.y, 0.0)) for p in pts]
        p, tan = _at(plan, _length(plan) * along)
        p = Vector((p.x, p.y, base_z))
    else:
        p, tan = _at(pts, _length(pts) * along)
    left = _left(tan)
    origin = p + left * lateral + UP * up
    direction = {'up': UP, 'down': -UP, 'left': left}[axis]
    o, a, s = _world(ob, origin, direction)
    return o, a, s


def _battlement():
    def offset(ob):
        mod = _modifier(ob)
        return _sock(ob, mod, 'Offset (tiles)', 0.0) * _tile(ob, mod)

    def height_frame(ob):
        # over a crenel, where the walkway is the top (over a merlon the merlon stands above it)
        return _mid_frame(ob, along=_battlement_along(ob, want_crenel=True), flat_base=True, lateral=offset(ob), axis='up')

    def merlon_frame(ob):
        mod = _modifier(ob)
        if not _sock(ob, mod, 'Merlons', True):
            return None                   # no merlons: the arrow changed nothing the wall shows
        h = _sock(ob, mod, 'Wall Height (tiles)', 3.0) * _tile(ob, mod)
        return _mid_frame(ob, along=_battlement_along(ob), flat_base=True, lateral=offset(ob), up=h, axis='up')

    def thick_frame(ob):
        # at the walkway arrow's crenel: the guide's middle can be inside a corner tower
        mod = _modifier(ob)
        h = _sock(ob, mod, 'Wall Height (tiles)', 3.0) * _tile(ob, mod)
        return _mid_frame(ob, along=_battlement_along(ob, want_crenel=True), flat_base=True, lateral=offset(ob),
                          up=h * 0.5, axis='left')

    return [_socket_handle('height', 'Wall Height', 'up', 'Wall Height (tiles)', height_frame, lo=0.0, hi=40.0),
            _socket_handle('merlon', 'Merlon Height', 'up', 'Merlon Height (tiles)', merlon_frame, lo=0.05, hi=10.0),
            _socket_handle('thickness', 'Thickness', 'side', 'Thickness (tiles)', thick_frame, factor=0.5, lo=0.1, hi=10.0),
            _end_handle()]


def _along(points, q):
    """Distance along a polyline to its point nearest `q`."""
    best, acc = None, 0.0
    for a, b in zip(points, points[1:]):
        ab = b - a
        seg = ab.length
        f = 0.0 if seg < 1e-12 else max(0.0, min(1.0, (q - a).dot(ab) / (seg * seg)))
        gap = (a + ab * f - q).length
        if best is None or gap < best[0]:
            best = (gap, acc + f * seg)
        acc += seg
    return 0.0 if best is None else best[1]


def _top_faces(ob):
    """Centres (local) of the built piece's faces that face straight up, an N x 3 array, or None; while the arrows
    draw, one reading serves until the scene changes."""
    def read():
        try:
            geometry = ob.evaluated_get(bpy.context.view_layer.depsgraph).evaluated_geometry()
            mesh = geometry.mesh
            if mesh is None or not len(mesh.polygons):
                return None
            n = len(mesh.polygons)
            normals, centres = np.empty(n * 3, dtype=np.float32), np.empty(n * 3, dtype=np.float32)
            mesh.polygons.foreach_get('normal', normals)
            mesh.polygons.foreach_get('center', centres)
        except (AttributeError, ReferenceError, RuntimeError, TypeError):    # (TypeError: not evaluated yet)
            return None
        up = normals.reshape(-1, 3)[:, 2] > 0.99
        tops = centres.reshape(-1, 3)[up].astype(np.float64)
        tops.flags.writeable = False
        return tops
    return _kept(('tops', ob.as_pointer()), read) if _READING[0] is not None else read()


def _battlement_along(ob, want_crenel=False):
    """Where along the plan (0..1) the middle of a merlon (or, with `crenel`, a crenel: the walkway) is, nearest the
    guide's middle. Read from the wall as built: the top faces at the walkway's or the merlons' height. A closed loop
    and Corner Towers lay the wall out side by side, and with towers the middle of the guide can be inside one, which
    the layout below (an open run's) does not know."""
    mod = _modifier(ob)
    t = _tile(ob, mod)
    pts, _r = _guide(ob)
    plan = [Vector((p.x, p.y, 0.0)) for p in pts]
    L = max(_length(plan), 1e-6)
    merlons = bool(_sock(ob, mod, 'Merlons', True))
    tops = _top_faces(ob)
    if tops is not None and len(tops) and pts:
        z = pts[0].z + _sock(ob, mod, 'Wall Height (tiles)', 3.0) * t
        if not want_crenel and merlons:
            z += _sock(ob, mod, 'Merlon Height (tiles)', 0.5) * t
        found = tops[np.abs(tops[:, 2] - z) < 0.01 * t]
        if len(found):
            at = min((_along(plan, Vector((c[0], c[1], 0.0))) for c in found), key=lambda d: abs(d - 0.5 * L))
            return at / L
    if not merlons:
        return 0.5
    merlon = _sock(ob, mod, 'Merlon Length (tiles)', 1.0) * t
    crenel = _sock(ob, mod, 'Crenel Length (tiles)', 1.0) * t
    cycle = merlon + crenel
    k = max(math.floor((L - merlon) / cycle), 0) if cycle > 0 else 0
    remainder = L - (merlon + k * cycle)
    spare = remainder / t                             # group version 3: an odd whole spare tile goes to the far end
    whole = abs(spare - round(spare)) < 1e-3
    halves = abs(spare * 0.5 - round(spare * 0.5)) < 1e-3
    end_merlon = merlon + (0.0 if whole and not halves else remainder * 0.5)
    bounds = [0.0]
    for j in range(1, 2 * k + 1):                     # boundary j: as live_battlement.boundary_x
        pairs, odd = (j - 1) // 2, (j - 1) % 2
        bounds.append(end_merlon + pairs * cycle + odd * crenel)
    bounds.append(L)
    segments = [((a + b) * 0.5, i % 2 == 1) for i, (a, b) in enumerate(zip(bounds, bounds[1:]))]
    wanted = [c for c, is_crenel in segments if is_crenel == want_crenel]
    if not wanted:
        return 0.5
    return min(wanted, key=lambda c: abs(c - L * 0.5)) / L


def _fence():
    def offset(ob):
        mod = _modifier(ob)
        return _sock(ob, mod, 'Offset (tiles)', 0.0) * _tile(ob, mod)

    def height_frame(ob):
        return _mid_frame(ob, lateral=offset(ob), axis='up')

    return [_socket_handle('height', 'Height', 'up', 'Height (tiles)', height_frame, lo=0.1, hi=10.0), _end_handle()]


def _stairs():
    def width_frame(ob):
        return _mid_frame(ob, axis='left')

    return [_socket_handle('width', 'Width', 'side', 'Width (tiles)', width_frame, factor=0.5, lo=0.25, hi=24.0),
            _end_handle()]


def _cliff_walk():
    def width_frame(ob):
        return _mid_frame(ob, axis='left')

    def depth_frame(ob):
        return _mid_frame(ob, axis='down')

    return [_socket_handle('width', 'Width', 'side', 'Width (tiles)', width_frame, factor=0.5, lo=0.5, hi=16.0),
            _socket_handle('rock', 'Rock Depth', 'down', 'Rock Depth (tiles)', depth_frame, lo=0.0, hi=40.0),
            _end_handle()]


def _arcade():
    def width_frame(ob):
        return _mid_frame(ob, axis='left')

    def pier_frame(ob):
        return _mid_frame(ob, along=_pier_along(ob), axis='down')

    def above(ob):
        mod = _modifier(ob)
        t = _tile(ob, mod)
        rise = sum(_sock(ob, mod, k, 0.0) for k in ('Arch Rise (tiles)', 'Crown Thickness (tiles)', 'Deck Thickness (tiles)'))
        return rise * t * pier_frame(ob)[2]

    return [_socket_handle('width', 'Width', 'side', 'Width (tiles)', width_frame, factor=0.5, lo=0.5, hi=10.0),
            _socket_handle('piers', 'Pier Height', 'down', 'Pier Height (tiles)', pier_frame, lo=0.25, hi=12.0, base=above),
            _end_handle()]


def _pier_along(ob):
    """The near face of the middle pier along the guide: the arcade's piers split it into Arch Count spans and each
    pier is Pier Fraction of a span thick. The piers are open underneath, so the arrow's tip is the foot of that face."""
    mod = _modifier(ob)
    n = max(int(round(_sock(ob, mod, 'Arch Count', 3) or 3)), 1)
    fraction = float(_sock(ob, mod, 'Pier Fraction', 0.18) or 0.18)
    return max(0.0, (0.0 if n < 2 else round(n / 2) / n) - fraction / (2 * n))


def _tower(kind):
    """Height up the body's edge (at its top radius, so the tip is the rim), radius out at mid-height (where the body
    is as wide as the mean of its foot and top). The lengths are in tiles (group version 11)."""
    def mod(ob):
        return _modifier(ob)

    def tile(ob):
        return _tile(ob, mod(ob))

    def base_z(ob):
        return float(_sock(ob, mod(ob), 'Base Height' if kind == 'live_pedestal' else 'Foot Height', 0.0) or 0.0) * tile(ob)

    def top_scale(ob):
        return 1.0 if kind == 'live_pedestal' else float(_sock(ob, mod(ob), 'Body Top Scale', 1.0) or 1.0)

    def radius(ob):
        return float(_sock(ob, mod(ob), 'Radius', 1.0)) * tile(ob)

    def height(ob):
        return float(_sock(ob, mod(ob), 'Height', 3.0)) * tile(ob)

    def height_frame(ob):
        return _world(ob, Vector((radius(ob) * top_scale(ob), 0.0, base_z(ob))), UP)

    def radius_frame(ob):
        return _world(ob, Vector((0.0, 0.0, base_z(ob) + height(ob) * 0.5)), Vector((1.0, 0.0, 0.0)))

    return [_socket_handle('height', 'Height', 'up', 'Height', height_frame, 1.0, 0.005, 1e6),
            _radius_handle(radius_frame, top_scale)]


def _radius_handle(frame, top_scale):
    """The tower's radius arrow: at mid-height the body is (1 + Body Top Scale) / 2 of its radius wide."""
    h = _socket_handle('radius', 'Radius', 'side', 'Radius', frame, 1.0, 0.005, 1e6)
    plain = h.scale
    h.scale = lambda ob: plain(ob) * (1.0 + top_scale(ob)) * 0.5
    return h


# --- the Live Cave and Tunnel: their sizes at the chamber, as live_cave's group computes them

def _mouths(ob):
    """Local point lists of the guide's closed splines (the openings), in order."""
    def read():
        return [_spline_points(s)[0] for s in ob.data.splines if s.use_cyclic_u]
    return _shared(('mouths', ob.as_pointer()), read) if _READING[0] is not None else read()


def _opening_size(ob, mouth, origin, travel):
    right = _flat(travel).cross(UP).normalized()
    xs = [(p - origin).dot(right) for p in mouth]
    zs = [p.z - origin.z for p in mouth]
    return (max(xs) - min(xs)) if xs else 0.0, (max(zs) - min(zs)) if zs else 0.0


def _cave_station(ob, tunnel):
    """(local position on the spine, tangent, radius factor, opening width, opening height, floor offset) where the
    chamber is fullest: the cave between its swell and its far end, the tunnel's middle."""
    mod = _modifier(ob)
    t = _tile(ob, mod)
    pts, radii = _guide(ob)
    L = max(_length(pts), 1e-6)
    mouths = _mouths(ob)
    _p0, tan0 = _at(pts, 0.0)
    w0, h0 = _opening_size(ob, mouths[0], pts[0], tan0) if mouths else (t, t)
    if tunnel:
        d = L * 0.5
        if len(mouths) > 1:
            _p1, tan1 = _at(pts, L)
            wb, hb = _opening_size(ob, mouths[1], pts[-1], tan1)
            w0, h0 = max(w0, wb), max(h0, hb)
    else:
        throat = _sock(ob, mod, 'Throat (tiles)', 1.0) * t
        step = max(_sock(ob, mod, 'Ring Spacing (tiles)', 1.0), 0.25) * t
        length = max(L - throat, 2 * step)
        d = min(throat + 0.52 * length, L)
    p, tan = _at(pts, d)
    # the spine's radius at d (Alt+S), by the same arc fraction the samples carry
    acc, rad = 0.0, 1.0
    for i, (a, b) in enumerate(zip(pts, pts[1:])):
        seg = (b - a).length
        if acc + seg >= d:
            f = 0.0 if seg <= 1e-12 else (d - acc) / seg
            rad = radii[i] + (radii[i + 1] - radii[i]) * f
            break
        acc += seg
    else:
        rad = radii[-1] if radii else 1.0
    yoff = 0.0
    return p, tan, max(rad, 0.05), w0, h0, yoff


def _chamber(w_set, h_set, w_open, h_open, length, t):
    """The chamber's width and height (scene units) as live_cave's group builds them from Width and Height: at most
    MAX_SIZE tiles and MAX_REACH times the guide's length, never smaller than the opening, and its width to height
    within MAX_ASPECT to 1 and within MAX_UNLIKE times the opening's."""
    from . import live_cave as LC
    w_set, h_set = min(w_set, LC.MAX_SIZE * t), min(h_set, LC.MAX_SIZE * t)
    most = length * LC.MAX_REACH
    w_ask, h_ask = max(min(w_set, most), w_open), max(min(h_set, most), h_open)
    a_open = w_open / h_open if h_open > 1e-12 else 1.0
    hi = min(LC.MAX_ASPECT, a_open * LC.MAX_UNLIKE)
    lo = min(max(1.0 / LC.MAX_ASPECT, a_open / LC.MAX_UNLIKE), hi)
    return max(min(w_ask, h_ask * hi), w_open), max(min(h_ask, w_ask / lo), h_open)


def _cave(tunnel=False):
    def sizes(ob):
        return _shared(('cave sizes', tunnel, ob.as_pointer()), lambda: _sizes(ob)) if _READING[0] is not None \
            else _sizes(ob)

    def _sizes(ob):
        mod = _modifier(ob)
        t = _tile(ob, mod)
        p, tan, rad, w0, h0, yoff = _cave_station(ob, tunnel)
        W, H = _sock(ob, mod, 'Width (tiles)', 0.0) * t, _sock(ob, mod, 'Height (tiles)', 0.0) * t
        if tunnel and max(W, H) <= 1e-9:
            Wd, Hd = w0, h0
        else:
            Wd, Hd = _chamber(W, H, w0, h0, max(_length(_guide(ob)[0]), 1e-6), t)
        if not tunnel and not _sock(ob, mod, 'Floor Level with Opening', True):
            yoff = (h0 - Hd) * 0.5
        return p, tan, rad, Wd, Hd, yoff, w0, h0

    def opening(ob, which):
        """The opening's width or height in tiles: the chamber is never smaller."""
        vals = sizes(ob)
        return (vals[6] if which == 'w' else vals[7]) / _tile(ob, _modifier(ob))

    def largest(ob, which):
        """The widest (or tallest) chamber the group builds, the other setting as it is, in tiles: an arrow dragged
        past it wrote a size the cave did not take (Width 100 built 24 tiles), and its tip left the wall."""
        mod = _modifier(ob)
        t = _tile(ob, mod)
        vals = sizes(ob)
        W, H = _sock(ob, mod, 'Width (tiles)', 0.0) * t, _sock(ob, mod, 'Height (tiles)', 0.0) * t
        Wd, Hd = _chamber(1e9 if which == 'w' else W, 1e9 if which == 'h' else H, vals[6], vals[7],
                          max(_length(_guide(ob)[0]), 1e-6), t)
        return (Wd if which == 'w' else Hd) / t

    def height_frame(ob):
        p, _tan, _rad, _W, _H, yoff, _w0, _h0 = sizes(ob)
        return _world(ob, p + UP * yoff, UP)

    def width_frame(ob):
        p, tan, rad, _W, Hd, yoff, _w0, _h0 = sizes(ob)
        return _world(ob, p + UP * (yoff + Hd * rad * 0.45), _left(tan))

    def make(ident, label, kind, name, frame, factor, which):
        def read(ob):
            mod = _modifier(ob)
            t = _tile(ob, mod)
            vals = sizes(ob)
            effective = vals[3] if which == 'w' else vals[4]
            return effective / t                        # what is built, not just what is typed

        def write(ob, value):
            # a tunnel dragged down to its opening takes 0, "as the openings": with the other at 0 too, its middle
            # keeps the openings' own shape again
            if tunnel and value <= opening(ob, which) + 1e-6:
                value = 0.0
            _set_sock(ob, _modifier(ob), name, value)

        def restore(ob, value):
            _set_sock(ob, _modifier(ob), name, value)

        def lowest(ob):                                 # the opening, and never under the setting's own least
            r = _sock_range(_modifier(ob), name)
            return opening(ob, which) if r is None else max(opening(ob, which), r[0])

        def highest(ob):
            r = _sock_range(_modifier(ob), name)
            return largest(ob, which) if r is None else min(largest(ob, which), r[1])

        def scale(ob):
            mod = _modifier(ob)
            f = factor
            if which == 'w' and _vaulted(ob):
                # the side of a vaulted section at the arrow's height (0.45 of the way up), on its superellipse:
                # Flat Ceiling raises its exponent and Wall Lean tips the side in, as live_cave's profile does
                from . import live_cave as LC
                p = (2.0 + (1.0 - float(_sock(ob, mod, 'Round Vault', 0.6))) * 3.0) * \
                    (1.0 + min(max(float(_sock(ob, mod, 'Flat Ceiling', 0.0)), 0.0), 1.0) * LC.FLAT_GAIN)
                lean = min(max(float(_sock(ob, mod, 'Wall Lean', 0.0)), 0.0), 0.5)
                f = factor * (1.0 - 0.45 ** p) ** (1.0 / p) * (1.0 - lean * 0.45)
            return _tile(ob, mod) * f * sizes(ob)[2] * frame(ob)[2]

        return Handle(ident, label, kind, read, write, lambda ob: frame(ob)[:2], scale, lowest, highest,
                      save=lambda ob: float(_sock(ob, _modifier(ob), name, 0.0)), restore=restore)

    def _vaulted(ob):
        """Whether the section at the arrow is the vaulted cave profile (a tunnel without a swell keeps its
        openings' straight sides)."""
        if not tunnel:
            return True
        mod = _modifier(ob)
        return max(_sock(ob, mod, 'Width (tiles)', 0.0), _sock(ob, mod, 'Height (tiles)', 0.0)) > 1e-9

    handles = [make('height', 'Height', 'up', 'Height (tiles)', height_frame, 1.0, 'h'),
               make('width', 'Width', 'side', 'Width (tiles)', width_frame, 0.5, 'w')]
    if not tunnel:
        handles.append(_end_handle())
    return handles


# --- spline Walls, Cliffs and Mountains (spline_shapes) keep their settings on the object; a point's radius scales
# its height

def _samples(points, radii, distances):
    """(position, radius) at each of the ascending `distances` along a polyline whose points carry radii, in one
    walk along it."""
    out, k = [], 0
    walked = 0.0
    for i, (a, b) in enumerate(zip(points, points[1:])):
        seg = (b - a).length
        while k < len(distances) and distances[k] <= walked + seg + 1e-9:
            f = 0.0 if seg <= 1e-12 else min(max((distances[k] - walked) / seg, 0.0), 1.0)
            out.append((a.lerp(b, f), radii[i] + (radii[i + 1] - radii[i]) * f))
            k += 1
        walked += seg
    while k < len(distances):
        out.append((points[-1].copy(), radii[-1]))
        k += 1
    return out


_station_memo = {}
_SETTINGS = {}            # the settings' type → the names of all its properties (what a station is kept under)


def _settings_key(st):
    """Every setting of the shape, as a station is kept under: all of them, not a chosen few, so a setting the
    station reads (End Taper, End Width, ...) can never be left out of the key."""
    names = _SETTINGS.get(type(st))
    if names is None:
        names = _SETTINGS[type(st)] = tuple(p.identifier for p in st.bl_rna.properties if p.identifier != 'rna_type')
    return tuple(getattr(st, name) for name in names)


def _spline_key(sp):
    """The spline's points as stored (Bezier: position, both handles and radius; poly: position and radius), as
    bytes: read in one call each, not point by point."""
    import numpy as np
    if sp.type == 'BEZIER':
        points, fields = sp.bezier_points, (('co', 3), ('handle_left', 3), ('handle_right', 3), ('radius', 1))
    else:
        points, fields = sp.points, (('co', 4), ('radius', 1))
    n = len(points)
    out = []
    for name, size in fields:
        values = np.empty(n * size, dtype=np.float32)
        points.foreach_get(name, values)
        out.append(values.tobytes())
    return n, tuple(out)


def _shape_station(ob, tallest=False):
    """(local point, unit tangent, height factor, fit) at the ring nearest the middle of the guide's first spline that
    a tight bend narrows least (the fit: how much of the cross-section's depth is left there), as
    spline_shapes' group builds the rings: Resample Curve by Ring Spacing gives int(length / spacing) + 1 rings,
    evenly spaced (a closed guide spaces them over its whole loop), each as high as the guide's radius there times
    the peak factor at its distance along the rings (spline_shapes.peak_factor), and turned to the flattened ring line's own tangent (the
    bisector of the two chords that meet there). At a ring the tips are on the built surface exactly. Remembered for
    the guide and the settings as they stand (both stations share one walk along the guide and one bend_fits), and
    looked up once per redraw, so a redraw does not walk the guide once per arrow."""
    if _READING[0] is not None:
        entry = _shared(('station', ob.as_pointer()), lambda: _station_entry(ob))
    else:
        entry = _station_entry(ob)
    if entry is None:
        return None
    if tallest not in entry:
        rings = entry['rings']
        entry[tallest] = None if rings is None else \
            (_tallest_station if tallest else _station)(None, None, ob.ps1_spline_shape, rings)
    return entry[tallest]


def _station_entry(ob):
    """The memo entry for the shape's guide and settings as they stand ({'rings': _station_rings, False: station,
    True: tallest station}, filled as asked), or None without a spline."""
    st = ob.ps1_spline_shape
    splines = ob.data.splines
    if not len(splines):
        return None
    sp = splines[0]
    res = max(int(sp.resolution_u), 1)
    from . import spline_shapes
    key = (ob.as_pointer(), sp.type, sp.use_cyclic_u, res, _spline_key(sp), _settings_key(st),
           spline_shapes.all_sharp(ob.data))      # another spline's handles decide the rings too (spline shapes 17)
    entry = _station_memo.get(key)
    if entry is None:
        if len(_station_memo) > 8:
            _station_memo.clear()
        entry = _station_memo[key] = {'rings': _station_rings(sp, res, st)}
    return entry


def _guide_point_rings(sp, spacing):
    """(points, radii) of the rings Rings at Guide Points makes: every control point of the guide (its spline made
    poly), and each span between two, the closing one of a closed guide too, cut into round(span / spacing) equal
    rows, the radius going straight from one point's to the next. A closed guide's first point is not repeated."""
    if sp.type == 'BEZIER':
        ctrl = [(q.co.copy(), q.radius) for q in sp.bezier_points]
    else:
        ctrl = [(Vector(q.co[:3]), q.radius) for q in sp.points]
    n = len(ctrl)
    pts, radii = [], []
    for i in range(n if sp.use_cyclic_u else n - 1):
        (a, ra), (b, rb) = ctrl[i], ctrl[(i + 1) % n]
        # as the group works it out: in single precision, floor(span / Spacing + 0.5) (Python's round() halves to
        # even in doubles: a span of 1.5 Spacings made 1 part where the group makes 2, and the arrows sat off it)
        d = np.float32(np.linalg.norm(np.asarray(b - a, np.float32)))
        parts = max(int(np.floor(d / np.float32(spacing) + np.float32(0.5))), 1)
        for k in range(parts):
            pts.append(a.lerp(b, k / parts))
            radii.append(ra + (rb - ra) * k / parts)
    if n and not sp.use_cyclic_u:
        pts.append(ctrl[-1][0].copy())
        radii.append(ctrl[-1][1])
    return pts, radii


def _station_rings(sp, res, st):
    """(rings, cyclic, guide length, the guide's bend_fits at the rings, the rings a mitre moves) as spline_shapes'
    group places its rings (see _shape_station), or None for a guide shorter than two points. (spline shapes 17) A
    cliff's, mountain's or ridge's guide whose points are all sharp is mitred at its corners where they fit: a mitred
    corner is no bend, and the arrows keep off the rings the mitre moves."""
    cyclic = sp.use_cyclic_u
    spacing = max(st.segment_length * st.tile, 1e-4)
    from . import spline_shapes
    if spline_shapes.rings_on_points(st, sp.id_data):
        # Rings at Guide Points: as the group, the guide's own points made a poly line, each straight span cut into
        # round(span / Spacing) rows (it read the evaluated curve at even spacing: the arrows sat up to 1.7 tiles off
        # a ridge's surface)
        pts, radii = _guide_point_rings(sp, spacing)
        if len(pts) < 2:
            return None
        rings = list(zip(pts, radii))
        length = _length(pts + ([pts[0]] if cyclic else []))
    else:
        pts, radii = _spline_points(sp, res)
        if len(pts) < 2:
            return None
        length = _length(pts)
        # as the group counts its rings (spline shapes 14): floor(length / Spacing + RING_EPS) + 1, at least 2
        from .spline_shapes import RING_EPS
        n = max(int(length / spacing + RING_EPS) + 1, 2)
        step = length / (n if cyclic else n - 1)
        rings = _samples(pts, radii, [k * step for k in range(n)])
    from . import spline_shapes
    flat = [r[0] for r in rings]
    mitres = (spline_shapes.terrain_mitres(st, flat, cyclic)
              if st.kind != 'WALL' and spline_shapes.all_sharp(sp.id_data) else None)
    touched = (spline_shapes.terrain_mitre_touched(st, flat, cyclic, mitres) if mitres and any(mitres)
               else [False] * len(rings))
    return rings, cyclic, length, spline_shapes.bend_fits(st, flat, cyclic, mitres), touched


def _tallest_station(sp, res, st, found=None):
    """As _station, at the ring whose height factor (radius x peak factor) is the largest: the tallest peak. Ties
    (a regular range) take the first. `found`: _station_rings, if already worked out."""
    found = _station_rings(sp, res, st) if found is None else found
    if found is None:
        return None
    rings, cyclic, length, bends, touched = found
    n = len(rings)
    from . import spline_shapes
    best, best_hf, travelled, best_end = 0, -math.inf, 0.0, 1.0
    free = not all(touched)
    ring_length = _ring_length(rings, cyclic)
    saddles = _ridge_saddles(st, rings, cyclic, bends)
    for i, (p, radius) in enumerate(rings):
        if i:
            travelled += (p - rings[i - 1][0]).length
        # a Mountain Ridge comes down to the ground towards its open ends (End Taper): its tallest peak is the
        # tallest left standing
        end = spline_shapes.end_factor(st, travelled, ring_length, cyclic)
        hf = radius * spline_shapes.peak_factor(st, travelled, length, cyclic) * end * saddles[i]
        if free and touched[i]:
            continue                # (spline shapes 17) its crest may stand on a mitred corner's height
        if hf > best_hf + 1e-9:
            best, best_hf, best_end = i, hf, end
    p = rings[best][0]
    before = rings[best - 1][0] if best > 0 else (rings[-1][0] if cyclic else None)
    after = rings[best + 1][0] if best + 1 < n else (rings[0][0] if cyclic else None)
    flat = Vector((p.x, p.y, 0.0))
    chords = [d.normalized() for d in ((None if before is None else flat - Vector((before.x, before.y, 0.0))),
                                      (None if after is None else Vector((after.x, after.y, 0.0)) - flat))
              if d is not None and d.length > 1e-12]
    tangent = sum(chords, Vector())
    tangent = tangent.normalized() if tangent.length > 1e-12 else Vector((1.0, 0.0, 0.0))
    return p, tangent, best_hf, _fit(st, rings, best, cyclic, bends) * spline_shapes.end_fit(st, best_end)


def _bend_fits(st, rings, cyclic, bends=None):
    """spline_shapes.bend_fits at the rings, or `bends` when already worked out for them."""
    if bends is not None:
        return bends
    from . import spline_shapes
    return spline_shapes.bend_fits(st, [r[0] for r in rings], cyclic)


def _ridge_saddles(st, rings, cyclic, bends=None):
    """A Mountain Ridge's height at each ring inside a tight bend, as a share (the narrower side's fit: the group dips it
    into a saddle there, by Dip in Tight Bends of the way); 1 at every ring of any other shape."""
    if st.kind != 'RIDGE':
        return [1.0] * len(rings)
    return [1.0 - st.saddle * (1.0 - min(pair)) for pair in _bend_fits(st, rings, cyclic, bends)]


def _ring_length(rings, cyclic):
    """The length of the polyline through the rings, as the group measures its rings (closed: back to the first)."""
    total = sum((b[0] - a[0]).length for a, b in zip(rings, rings[1:]))
    return total + ((rings[0][0] - rings[-1][0]).length if cyclic and len(rings) > 1 else 0.0)


def _fit(st, rings, i, cyclic, bends=None):
    """How much of the cross-section's depth is left at ring i on the side it extends to (spline shapes 6 narrow
    it inside a tight bend)."""
    left, right = _bend_fits(st, rings, cyclic, bends)[i]
    # a Mountain Ridge reaches both ways; its arrows stand on the right of the drawing direction
    return right if st.side == 'RIGHT' or st.kind == 'RIDGE' else left


def _station(sp, res, st, found=None):
    """See _shape_station. `found`: _station_rings, if already worked out."""
    found = _station_rings(sp, res, st) if found is None else found
    if found is None:
        return None
    rings, cyclic, length, bends, touched = found
    n = len(rings)
    # The ring nearest the middle where the cross-section is narrowed least: inside a tight bend its reach is held
    # at BEND_MARGIN of the bend's radius (0.7 since spline shapes 13) whatever the depth, so a depth arrow there would not move (spline shapes 6).
    from . import spline_shapes
    fits = [right if st.side == 'RIGHT' or st.kind == 'RIDGE' else left for left, right in bends]
    # a wall is mitred at its corners (spline shapes 16): the arrows stand on a ring the mitre leaves alone, where
    # the wall is Width across its ring (a corner's ring is wider, and its neighbours' points slid onto the mitre);
    # so do a cliff's, mountain's or ridge's at its mitred corners (17)
    pick = ([0.0 if moved else 1.0 for moved in spline_shapes.mitre_touched(st, [r[0] for r in rings], cyclic)]
            if st.kind == 'WALL' else [0.0 if moved else fit for fit, moved in zip(fits, touched)])
    best = max(pick)
    middle = (n - 1) // 2
    i = min((k for k in range(n) if pick[k] >= best - 1e-6), key=lambda k: (abs(k - middle), k))
    travelled = sum((b[0] - a[0]).length for a, b in zip(rings[:i], rings[1:i + 1]))
    p, radius = rings[i]
    before = rings[i - 1][0] if i > 0 else (rings[-1][0] if cyclic else None)
    after = rings[i + 1][0] if i + 1 < n else (rings[0][0] if cyclic else None)
    flat = Vector((p.x, p.y, 0.0))
    chords = [d.normalized() for d in ((None if before is None else flat - Vector((before.x, before.y, 0.0))),
                                      (None if after is None else Vector((after.x, after.y, 0.0)) - flat))
              if d is not None and d.length > 1e-12]
    tangent = sum(chords, Vector())
    tangent = tangent.normalized() if tangent.length > 1e-12 else Vector((1.0, 0.0, 0.0))
    end = spline_shapes.end_factor(st, travelled, _ring_length(rings, cyclic), cyclic)
    saddle = _ridge_saddles(st, rings, cyclic, bends)[i]
    return (p, tangent, radius * spline_shapes.peak_factor(st, travelled, length, cyclic) * end * saddle,
            fits[i] * spline_shapes.end_fit(st, end))


def _spline_shape():
    """A Wall's height and thickness; a Cliff's or Mountain's height (at the ridge), ledge and back slope. The
    profile's corners are where spline_shapes puts them: a wall is centred on the guide, Width wide; terrain runs to
    the right of the drawing direction (Terrain Extends: Right) through the lean, the ledge at Ledge Height, the
    shoulder, the ridge and the back slope. Heights scale with the ring's height factor, depths do not."""
    def st(ob):
        return ob.ps1_spline_shape

    def corners(ob, tallest=False):
        """(station point, outward unit axis, height factor, {corner: (depth, height)} in scene units)."""
        found = _shape_station(ob, tallest)
        if found is None:
            return None
        p, tan, hf, fit = found
        s = st(ob)
        t, h = s.tile, s.height * s.tile
        out = _flat(tan).cross(UP).normalized() * (1.0 if s.side == 'RIGHT' else -1.0)
        if s.kind == 'WALL':
            return p, out, hf, {'top': (0.0, h), 'side': (0.0, h * 0.5)}
        if s.kind == 'RIDGE':
            # both sides of the guide alike: the arrows stand on the right of the drawing direction
            out = _flat(tan).cross(UP).normalized()
            crest = s.ridge * t * 0.5
            # each arrow starts where its value starts: Crest Width at the guide (half of it each side), Slope
            # Reach at the crest's edge on the ground, Height at the crest's edge
            return p, out, hf, {'top': (crest * fit, h), 'crest': (0.0, h), 'foot': (crest * fit, 0.0)}
        lean = math.tan(s.lean) * h
        ledge_in = lean * s.ledge_height
        shoulder = lean * 0.85 + s.ledge * t
        ridge = shoulder + s.ridge * t
        # inside a tight bend the group narrows the whole cross-section evenly: every depth by the same fit
        return p, out, hf, {'ledge': (ledge_in * fit, h * s.ledge_height), 'top': (ridge * fit, h),
                            'back': (ridge * fit, h * s.back_height)}

    def frame_at(ob, corner, axis, tallest=False):
        c = corners(ob, tallest)
        if c is None:
            return None
        p, out, hf, at = c
        depth, height = at[corner]
        base = Vector((p.x, p.y, p.z)) + out * depth
        if axis == 'up':
            return _world(ob, base, UP)
        return _world(ob, base + UP * (height * hf), out)

    def handle(ident, label, kind, prop, corner, axis, factor, lo, hi, by_height=False, tallest=False):
        def frame(ob):
            f = frame_at(ob, corner, axis, tallest)
            return None if f is None else f[:2]

        def scale(ob):
            f = frame_at(ob, corner, axis, tallest)
            if f is None:
                return 1.0
            hf = corners(ob, tallest)[2] if by_height else 1.0
            # a depth narrows with the cross-section inside a tight bend (spline shapes 6); a height does not
            fit = _shape_station(ob, tallest)[3] if axis == 'out' else 1.0
            return st(ob).tile * factor * hf * f[2] * fit

        return Handle(ident, label, kind, lambda ob: float(getattr(st(ob), prop)),
                      lambda ob, v: setattr(st(ob), prop, v), frame, scale, lo, hi)

    def build(ob):
        if st(ob).kind == 'WALL':
            return [handle('height', 'Base Height', 'up', 'height', 'top', 'up', 1.0, 0.1, 100.0, by_height=True),
                    handle('thickness', 'Wall Thickness', 'side', 'width', 'side', 'out', 0.5, 0.1, 30.0)]
        if st(ob).kind == 'RIDGE':
            s = st(ob)
            handles = [handle('height', 'Base Height', 'up', 'height', 'top', 'up', 1.0, 0.1, 100.0, by_height=True),
                       handle('crest', 'Crest Width', 'side', 'ridge', 'crest', 'out', 0.5, 0.1, 40.0),
                       handle('reach', 'Slope Reach', 'side', 'back', 'foot', 'out', 1.0, 0.1, 60.0)]
            if s.variation > 0 or s.irregularity > 0:
                handles.append(handle('peak', 'Peak Height', 'up', 'height', 'top', 'up', 1.0, 0.1, 100.0,
                                      by_height=True, tallest=True))
            return handles
        handles = [handle('height', 'Base Height', 'up', 'height', 'top', 'up', 1.0, 0.1, 100.0, by_height=True),
                   handle('ledge', 'Ledge Depth', 'side', 'ledge', 'ledge', 'out', 1.0, 0.05, 30.0),
                   handle('back', 'Back Slope Depth', 'side', 'back', 'back', 'out', 1.0, 0.1, 60.0)]
        s = st(ob)
        if s.kind == 'MOUNTAIN' and (s.variation > 0 or s.irregularity > 0):
            # one arrow on the tallest peak: dragging it scales Height, so every peak grows with it
            handles.append(handle('peak', 'Peak Height', 'up', 'height', 'top', 'up', 1.0, 0.1, 100.0,
                                  by_height=True, tallest=True))
        return handles
    return build


def _is_shape(ob):
    try:
        s = ob.ps1_spline_shape
    except AttributeError:
        return False
    if ob.type != 'CURVE' or not s.enabled or not s.preview:
        return False
    from . import spline_shapes
    mods = spline_shapes._shape_modifiers(ob)
    valid = spline_shapes._valid_generator_shown if _READING[0] is not None else spline_shapes._valid_generator
    return len(mods) == 1 and mods[0].show_viewport and valid(mods[0], s.kind)


# --- the Live Bridge keeps its settings on the object

def _bridge_flare(b, along, total):
    """How far the deck has flared at `along` (local units from the guide's start, of `total`): 0 at Width, 1 at
    Flare Width, as live_bridge's width_at builds each row."""
    def smooth(x):
        x = min(max(x, 0.0), 1.0)
        return x * x * (3.0 - 2.0 * x)
    fs, fe = b.flare_start * b.tile, b.flare_end * b.tile
    at_start = smooth(1.0 - along / fs) if fs > 1e-6 else 0.0
    at_end = smooth(1.0 - (total - along) / fe) if fe > 1e-6 else 0.0
    return max(at_start, at_end)


def _bridge_least_flared(ob):
    """(share of the guide's length, flare there) where the deck is least flared: the middle while no flare reaches
    it, else the middle of the stretch the flares leave alone, else where the two meet (a bridge shorter than its
    flares is flared all along; with one flare, at the far end). The Width arrow stands there: in the middle of a
    short bridge the default's 3-tile flare at the start had widened the deck past its tip."""
    b = ob.ps1_live_bridge
    pts, _r = _guide(ob)
    total = _length(pts)
    if total <= 1e-9 or _bridge_flare(b, total * 0.5, total) <= 0.0:
        return 0.5, 0.0
    fs, fe = (v * b.tile if v * b.tile > 1e-6 else 0.0 for v in (b.flare_start, b.flare_end))
    along = (fs + total - fe) * 0.5 if fs + fe < total else total * fs / (fs + fe)
    return along / total, _bridge_flare(b, along, total)


def _bridge():
    def s(ob):
        return ob.ps1_live_bridge

    def arch_frame(ob):
        return _mid_frame(ob, axis='up')

    def width_frame(ob):
        f, _flare = _bridge_least_flared(ob)
        arch = 4.0 * s(ob).arch * s(ob).tile * f * (1.0 - f)      # the arch's lift there (its full Arch mid-span)
        return _mid_frame(ob, along=f, up=arch, axis='left')

    def width_scale(ob):
        # half the deck per tile of Width, of which a flare there takes its share
        return s(ob).tile * 0.5 * (1.0 - _bridge_least_flared(ob)[1]) * width_frame(ob)[2]

    def width_base(ob):
        # the flare's share of the half deck there: the deck is Width + (Flare Width - Width) x flare across
        flare = _bridge_least_flared(ob)[1]
        return s(ob).tile * 0.5 * flare * max(s(ob).flare_width, 0.0) * width_frame(ob)[2]

    def prop_handle(ident, label, kind, prop, frame, factor, lo, hi):
        return Handle(ident, label, kind, lambda ob: float(getattr(s(ob), prop)),
                      lambda ob, v: setattr(s(ob), prop, v), lambda ob: frame(ob)[:2],
                      lambda ob: s(ob).tile * factor * frame(ob)[2], lo, hi)

    width = Handle('width', 'Width', 'side', lambda ob: float(s(ob).width), lambda ob, v: setattr(s(ob), 'width', v),
                   lambda ob: width_frame(ob)[:2], width_scale, 0.2, 50.0, base=width_base)
    return [width, prop_handle('arch', 'Arch', 'up', 'arch', arch_frame, 1.0, -10.0, 10.0), _end_handle()]


# --- a Live Cave's or Tunnel's guide points in Edit Mode: the cave as built round each selected point, measured from
# the evaluated mesh (so the arrows sit on the walls whatever the throat, the closed end, a bend's narrowing or the
# roughness do there)

POINT_KINDS = ('live_cave', 'live_tunnel')
MAX_POINT_HANDLES = 8
ARROW_HEIGHT = 0.45          # a width arrow stands this share of the way up the section, as the whole cave's does


def guide_point_targets(ob, selected=True):
    """(spline index, point index) of the guide points that size the cave (the selected ones, or all): each open
    spline's points but its first, which sits on an opening (a branch's on the cave's wall); on a tunnel the spine's
    last too (the second opening). A guide in Edit Mode reads its edit data."""
    tunnel = ob.get('ps1_live_asset') == 'live_tunnel'
    out = []
    open_splines = [(si, sp) for si, sp in enumerate(ob.data.splines) if not sp.use_cyclic_u and sp.type == 'BEZIER']
    for k, (si, sp) in enumerate(open_splines):
        pts = sp.bezier_points
        end = len(pts) - 1 if (tunnel and k == 0) else len(pts)
        out.extend((si, pi) for pi in range(1, end) if not selected or pts[pi].select_control_point)
    return out


def _point_frame(ob, si, pi):
    """Local position, flat unit tangent and left of a guide point."""
    bp = ob.data.splines[si].bezier_points
    p = bp[pi]
    t = p.handle_right - p.handle_left
    if Vector((t.x, t.y)).length < 1e-9:
        t = bp[min(pi + 1, len(bp) - 1)].co - bp[max(pi - 1, 0)].co
    t = _flat(t)
    return p.co.copy(), t, _left(t)


def evaluated_coords(ob, depsgraph=None):
    """The live piece's evaluated mesh as local coordinates (an N x 3 array), or None. Without a depsgraph it reads
    the view layer's as it stands (safe while drawing; it does not evaluate anything). It is a copy, so it never
    outlives the mesh it came from; while the arrows draw (`_redraw`) one copy, read-only, serves until the scene
    changes (scene_index), otherwise it is read afresh each time."""
    if depsgraph is None and _READING[0] is not None:
        def read():
            co = _evaluated_coords(ob, None)
            if co is not None:
                co.flags.writeable = False
            return co
        return _kept(('coords', ob.as_pointer()), read)
    return _evaluated_coords(ob, depsgraph)


def _evaluated_coords(ob, depsgraph):
    import numpy as np
    try:
        dg = depsgraph or bpy.context.view_layer.depsgraph
        geometry = ob.evaluated_get(dg).evaluated_geometry()      # the mesh lives only as long as this does
        mesh = geometry.mesh
        if mesh is None or not len(mesh.vertices):
            return None
        co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get('co', co)
        co = co.reshape(-1, 3).astype(np.float64)
        # a cave's or tunnel's Outer Skin is not the cave: the arrows measure the inside, so its shell's vertices
        # (every face round them exterior) are left out
        roles = mesh.attributes.get('ps1_surface_role')
        if ob.get('ps1_live_asset') in ('live_cave', 'live_tunnel') and roles is not None and roles.domain == 'FACE':
            from . import contract
            exterior = contract.ROLES.index('exterior')
            values = np.empty(len(mesh.polygons), dtype=np.int32)
            roles.data.foreach_get('value', values)
            # A corridor without Outer Skin has no exterior faces. Skip the corner-to-vertex
            # mask in that common viewport path; selected guide-point handles read this often.
            if not np.any(values == exterior):
                return co
            totals = np.empty(len(mesh.polygons), dtype=np.int32)
            mesh.polygons.foreach_get('loop_total', totals)
            corners = np.empty(len(mesh.loops), dtype=np.int32)
            mesh.loops.foreach_get('vertex_index', corners)          # loops run polygon by polygon
            keep = np.zeros(len(mesh.vertices), dtype=bool)
            keep[corners[np.repeat(values != exterior, totals)]] = True
            if keep.any():
                co = co[keep]
    except (AttributeError, ReferenceError, RuntimeError):
        return None
    return co


def measure_point(ob, coords, si, pi):
    """The cave as built at guide point (si, pi), in local units: its extent to the left and right of the guide, its
    floor and its top, read between the two rings either side of the point (a ring holds the vertices at one
    distance along the guide; of those, the part round the guide, not another leg passing by) as the faces between
    them stand there; or None."""
    import numpy as np
    if coords is None:
        return None
    mod = _modifier(ob)
    tile = _tile(ob, mod)
    step = max(float(_sock(ob, mod, 'Ring Spacing (tiles)', 1.0)), 0.25) * tile
    p, t, left = _point_frame(ob, si, pi)
    rel = coords - np.array(p[:])
    along = rel @ np.array(t[:])
    lateral = rel @ np.array(left[:])
    gap = 2.0 * step + 0.5 * tile

    def wall_at(lat, z, height):
        """How far out the left side (lat > 0) of a ring stands at `height`: between its outermost vertex at or below
        that height and its outermost at or above it (a cave's section is convex)."""
        side = lat > 1e-9
        if not side.any():
            return 0.0
        ls, zs = lat[side], z[side]

        def outermost(mask, pick):
            if not mask.any():
                return None
            zz = pick(zs[mask])
            row = mask & (np.abs(zs - zz) < 1e-6)
            return float(zz), float(ls[row].max())
        below = outermost(zs <= height, np.max)
        above = outermost(zs >= height, np.min)
        if below is None or above is None:
            return float((below or above)[1])
        if above[0] - below[0] < 1e-9:
            return max(below[1], above[1])
        f = (height - below[0]) / (above[0] - below[0])
        return below[1] + (above[1] - below[1]) * f

    def ring(at):
        """(left, right, floor, top, left wall at the arrow's height) of the ring whose vertices lie `at` along the
        guide from the point, or None."""
        on = np.abs(along - at) < 0.35 * step
        if on.sum() < 3:
            return None
        lat, z = lateral[on], coords[on, 2]
        order = np.argsort(lat)
        ls = lat[order]
        lo = hi = int(np.argmin(np.abs(ls)))
        while lo > 0 and ls[lo] - ls[lo - 1] < gap:
            lo -= 1
        while hi < len(ls) - 1 and ls[hi + 1] - ls[hi] < gap:
            hi += 1
        keep = order[lo:hi + 1]
        floor, top = float(z[keep].min()), float(z[keep].max())
        return (max(float(lat[keep].max()), 0.0), max(float(-lat[keep].min()), 0.0), floor, top,
                wall_at(lat[keep], z[keep], floor + ARROW_HEIGHT * (top - floor)))

    window = np.abs(along) < 1.2 * step
    behind, ahead = along[window & (along <= 0.0)], along[window & (along >= 0.0)]
    a = ring(float(behind.max())) if len(behind) else None
    b = ring(float(ahead.min())) if len(ahead) else None
    if a is None and b is None:
        return None
    if a is None or b is None:
        size = a or b
    else:
        da, db = float(behind.max()), float(ahead.min())
        f = 0.0 if db - da < 1e-9 else -da / (db - da)
        size = tuple(x + (y - x) * f for x, y in zip(a, b))
    return dict(p=p, t=t, left=left, left_ext=size[0], right_ext=size[1], floor=size[2], top=size[3], wall=size[4],
                tile=tile)


def scale_points(ob, sizes, which, ratio):
    """Scale guide points' width or height by `ratio` from `sizes` ({(si, pi): (tilt, radius)}, as they were): a
    point's width is its radius times exp(tilt), its height its radius, so the width changes only its Tilt and the
    height its radius (and its Tilt back the other way, keeping the width)."""
    ratio = max(ratio, 1e-3)
    for (si, pi), (tilt, radius) in sizes.items():
        bp = ob.data.splines[si].bezier_points[pi]
        if which == 'width':
            bp.tilt = tilt + math.log(ratio)
        else:
            bp.radius = max(radius * ratio, 1e-3)
            bp.tilt = tilt - math.log(ratio)
    ob.data.update_tag()
    ob.update_tag(refresh={'DATA'})
    _changed()


def _measured(ob, si, pi, coords=None):
    """measure_point at guide point (si, pi) of the cave as it stands (`coords`: its evaluated mesh, if already
    read); while the arrows draw, once per scene generation."""
    def measure():
        return measure_point(ob, evaluated_coords(ob) if coords is None else coords, si, pi)
    return _kept(('point', ob.as_pointer(), si, pi), measure)


def point_sizes(ob, targets):
    """{(si, pi): (tilt, radius)} of guide points as they are now."""
    return {(si, pi): (ob.data.splines[si].bezier_points[pi].tilt, ob.data.splines[si].bezier_points[pi].radius)
            for si, pi in targets}


def _point_handle(ob, si, pi, m, which, targets):
    """A guide point's width (side) or height (up) arrow: its value is the cave's width or height there in tiles, and
    dragging it scales the `targets` points' by the same ratio (in Edit Mode every selected sizing point, in Object
    Mode the point itself). It reads the cave as it stands each time (`m` is the reading it was made from, kept for
    when the cave cannot be read)."""
    state = {}

    def now(ob_):
        return _measured(ob_, si, pi) or m

    def frame(ob_):
        r = now(ob_)
        if which == 'width':
            origin = Vector((r['p'].x, r['p'].y, r['floor'] + ARROW_HEIGHT * (r['top'] - r['floor'])))
            o, a, s = _world(ob_, origin, r['left'])
        else:
            o, a, s = _world(ob_, Vector((r['p'].x, r['p'].y, r['floor'])), UP)
        state['s'] = s
        return o, a

    def scale(ob_):
        if 's' not in state:
            frame(ob_)
        r = now(ob_)
        width = r['left_ext'] + r['right_ext']
        # the value is the whole width (the floor's, its widest); the tip is the left wall at the arrow's height
        share = (r['wall'] / width) if (which == 'width' and width > 1e-9) else 1.0
        return r['tile'] * share * state['s']

    def read(ob_):
        r = now(ob_)
        return ((r['left_ext'] + r['right_ext']) if which == 'width' else (r['top'] - r['floor'])) / r['tile']

    def save(ob_):
        state['sizes'] = point_sizes(ob_, targets)
        state['start'] = read(ob_)
        return state['sizes']

    def write(ob_, value):
        if 'sizes' not in state:
            save(ob_)
        scale_points(ob_, state['sizes'], which, value / max(state['start'], 1e-6))

    def restore(ob_, sizes):
        for (si_, pi_), (tilt, radius) in sizes.items():
            bp = ob_.data.splines[si_].bezier_points[pi_]
            bp.tilt, bp.radius = tilt, radius
        ob_.data.update_tag()
        ob_.update_tag(refresh={'DATA'})
        _changed()

    label = 'Width here' if which == 'width' else 'Height here'
    return Handle(f'point:{si}:{pi}:{which}', label, 'point_side' if which == 'width' else 'point_up', read, write,
                  frame, scale, 0.25, 200.0, save=save, restore=restore, moves_guide=True)


def _point_handles(ob, selected=True):
    """The guide-point arrows: in Edit Mode on the selected sizing points, a drag scaling all of them; in Object Mode
    on every sizing point (up to MAX_POINT_HANDLES), a drag scaling that point alone."""
    targets = guide_point_targets(ob, selected)
    if not targets:
        return []
    coords = evaluated_coords(ob)
    out = []
    for si, pi in targets[:MAX_POINT_HANDLES]:
        m = _measured(ob, si, pi, coords)
        if m is None or m['left_ext'] + m['right_ext'] <= 1e-6 or m['top'] - m['floor'] <= 1e-6:
            continue
        scaled = targets if selected else [(si, pi)]
        out += [_point_handle(ob, si, pi, m, 'width', scaled), _point_handle(ob, si, pi, m, 'height', scaled)]
    return out


def _room():
    """Live Room: Wall Height up a wall, Roof Height up from the middle of the ceiling (with a Dome, Gable or Vault),
    and Skin Thickness out from a wall (with Outer Skin on)."""
    def tile(ob):
        return _tile(ob, _modifier(ob))

    def plan(ob):
        pts, _r = _guide(ob)
        return [Vector((p.x, p.y, 0.0)) for p in pts], (pts[0].z if pts else 0.0)

    def outward(pts):
        area = sum(a.x * b.y - b.x * a.y for a, b in zip(pts, pts[1:]))
        return -1.0 if area >= 0.0 else 1.0               # the group turns a clockwise plan round: left is inside

    def wall_point(ob, which, up):
        """A plan control point (every one is a column edge, so the walls pass through it exactly), its outward
        mitre direction, and how far along that direction one unit of skin thickness is."""
        sp = ob.data.splines[0] if len(ob.data.splines) else None
        if sp is None:
            return None
        cps = [p.co.copy() for p in sp.bezier_points] if sp.type == 'BEZIER' else [Vector(p.co[:3]) for p in sp.points]
        if len(cps) < 3:
            return None
        flat = [Vector((c.x, c.y, 0.0)) for c in cps]
        sign = outward(flat + [flat[0]])
        i = min(int(which * len(cps)), len(cps) - 1)
        a, b, c = flat[i - 1], flat[i], flat[(i + 1) % len(flat)]
        if sp.type == 'BEZIER':                  # a smooth curve: its own tangent at the point, both sides alike
            bp = sp.bezier_points[i]
            a, c = b - (bp.co - bp.handle_left), b + (bp.handle_right - bp.co)
        n1, n2 = _left(b - a) * sign, _left(c - b) * sign
        mitre = n1 + n2
        mitre = mitre.normalized() if mitre.length > 1e-9 else n1
        z = sum(p.z for p in cps) / len(cps)
        return Vector((b.x, b.y, z + up)), mitre, 1.0 / max(mitre.dot(n1), 0.3)

    def handle(ident, label, kind, name, frame, lo, hi, factor=1.0):
        def framed(ob):
            got = frame(ob)
            return None if got is None else got[:2]

        def scale(ob):
            got = frame(ob)
            return tile(ob) * factor * (got[2] if got is not None else 1.0)

        return Handle(ident, label, kind, lambda ob: float(_sock(ob, _modifier(ob), name, 0.0)),
                      lambda ob, v: _set_sock(ob, _modifier(ob), name, v), framed, scale, lo, hi, 0.0, STEP)

    def height_frame(ob):
        got = wall_point(ob, 0.3, 0.0)
        return None if got is None else _world(ob, got[0], UP)

    def roof_frame(ob):
        mod = _modifier(ob)
        if str(_sock(ob, mod, 'Ceiling', 'Flat')) not in ('Dome', 'Gable', 'Vault', 'Hip'):
            return None
        pts, z = plan(ob)
        if len(pts) < 3:
            return None
        middle = sum(pts[:-1], Vector()) / (len(pts) - 1)
        wall = _sock(ob, mod, 'Wall Height (tiles)', 2.0) * tile(ob)
        o, a, sc = _world(ob, Vector((middle.x, middle.y, z + wall)), UP)
        return o, a, sc

    def skin_frame(ob):
        mod = _modifier(ob)
        if not _sock(ob, mod, 'Outer Skin', False):
            return None
        wall = _sock(ob, mod, 'Wall Height (tiles)', 2.0) * tile(ob)
        got = wall_point(ob, 0.8, wall * 0.5)
        if got is None:
            return None
        o, a, sc = _world(ob, got[0], got[1])
        return o, a, sc * got[2]

    return [handle('height', 'Wall Height', 'up', 'Wall Height (tiles)', height_frame, 0.25, 100.0),
            handle('roof', 'Roof Height', 'up', 'Roof Height (tiles)', roof_frame, 0.0, 100.0),
            handle('skin', 'Skin Thickness', 'side', 'Skin Thickness (tiles)', skin_frame, 0.1, 20.0)]


SPECS = {
    'live_room': _room,
    'battlement': _battlement, 'fence': _fence, 'stair_flight': _stairs, 'cliff_walk': _cliff_walk,
    'arch_arcade': _arcade, 'live_tower': lambda: _tower('live_tower'), 'live_pedestal': lambda: _tower('live_pedestal'),
    'live_cave': _cave, 'live_tunnel': lambda: _cave(tunnel=True),
}


def handles_for(ob):
    """The drag handles of a live piece, or [] (not a live piece, or one without handles)."""
    if ob is None or ob.library is not None or ob.get('ps1_hide_arrows'):
        return []           # a Simple Cave, or a cave whose Show Arrows is off (live_cave.draw_arrows)
    if ob.type == 'CURVE' and len(ob.data.splines) and ob.data.splines[0].type == 'NURBS':
        return []           # NURBS is not evaluated here: arrows in the wrong place would be worse than none
    return _editable(ob, _handles(ob))


def _handles(ob):
    try:
        if ob.type == 'CURVE' and getattr(ob, 'ps1_live_bridge', None) is not None and ob.ps1_live_bridge.enabled:
            return _bridge()
    except AttributeError:
        pass
    kind = ob.get('ps1_live_asset')
    if ob.mode == 'EDIT':
        # Edit Mode: only a Live Cave's or Tunnel's guide points have arrows (they write the points being edited)
        return _point_handles(ob) if kind in POINT_KINDS and _modifier(ob) is not None else []
    if _is_shape(ob):
        return _spline_shape()(ob)
    if kind not in SPECS or _modifier(ob) is None:
        return []
    if kind == 'live_room':                      # the roof and skin arrows only while those parts are on
        return [h for h in SPECS[kind]() if h.frame(ob) is not None]
    if kind in POINT_KINDS:
        # the whole cave's Width, Height (and end), then every guide point's own width and height
        return SPECS[kind]() + _point_handles(ob, selected=False)
    return SPECS[kind]()


def _editable(ob, handles):
    """The guide's end moves the curve's own points: not on curve data linked from a library (the move would be
    lost on save). The other handles write the object's settings, which stay editable."""
    data = getattr(ob, 'data', None)
    linked = data is not None and (data.library is not None or not getattr(data, 'is_editable', True))
    return [h for h in handles if not (linked and h.moves_guide)]


def tip(ob, handle):
    """World position of a handle's tip as the piece stands (an end handle's tip is the guide's end)."""
    framed = handle.frame(ob)
    if framed is None:
        return None
    origin, axis = framed
    if handle.kind == 'end':
        return origin
    return origin + axis * handle.offset_of(ob, handle.read(ob))


# ---------------------------------------------------------------------------
# Moving the guide's end
# ---------------------------------------------------------------------------

def end_state(ob):
    """The guide's last point (and its handles) as it is now, to move from and to put back."""
    sp = next((s for s in ob.data.splines if not s.use_cyclic_u), None)
    if sp is None:
        return None
    if sp.type == 'BEZIER':
        p = sp.bezier_points[-1]
        return ('BEZIER', p.co.copy(), p.handle_left.copy(), p.handle_right.copy())
    p = sp.points[-1]
    return ('POLY', Vector(p.co[:3]), None, None)


def move_end(ob, state, world_axis, distance):
    """Put the guide's last point `distance` (world units) along `world_axis` from where `state` had it."""
    sp = next((s for s in ob.data.splines if not s.use_cyclic_u), None)
    if sp is None or state is None:
        return
    local = ob.matrix_world.inverted_safe().to_3x3() @ (world_axis * distance)
    kind, co, hl, hr = state
    if kind == 'BEZIER':
        p = sp.bezier_points[-1]
        p.co, p.handle_left, p.handle_right = co + local, hl + local, hr + local
    else:
        p = sp.points[-1]
        w = p.co[3]
        q = co + local
        p.co = (q.x, q.y, q.z, w)
    ob.data.update_tag()
    ob.update_tag(refresh={'DATA'})
    _changed()


def drag_value(start, moved, step, snap=True, precise=False):
    """The value after dragging `moved` value units from `start`: a tenth of the movement with `precise`, moving in
    whole `step`s from `start` unless `snap` is off. Steps count from the start, not from zero: a piece sized to the
    mesh (a bridge as wide as its edges, 4.592 tiles) must not jump to the grid when a click wobbles the mouse; a
    value already on the grid stays on it."""
    moved = moved * (0.1 if precise else 1.0)
    if snap and step > 0:
        moved = round(moved / step) * step
    return start + moved


# ---------------------------------------------------------------------------
# The drag
# ---------------------------------------------------------------------------

def _screen_axis(context, origin, axis):
    """(unit 2D direction of the axis on screen, pixels per world unit), or None when it cannot be projected."""
    region, rv3d = getattr(context, 'region', None), getattr(context, 'region_data', None)
    if region is None or rv3d is None:
        return None
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    a = location_3d_to_region_2d(region, rv3d, origin)
    b = location_3d_to_region_2d(region, rv3d, origin + axis)
    if a is None or b is None or (b - a).length < 1e-3:
        return None
    return (b - a).normalized(), (b - a).length


class PS1_OT_drag_handle(bpy.types.Operator):
    """Drag this handle to change the piece: it snaps to quarter tiles (hold Ctrl to move freely, Shift for fine
steps); Esc or right-click puts it back"""
    bl_idname = 'ps1.drag_handle'
    bl_label = 'Drag Handle'
    bl_options = {'REGISTER', 'UNDO', 'BLOCKING', 'GRAB_CURSOR'}

    piece: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    handle: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def _find(self, context):
        ob = bpy.data.objects.get(self.piece) if self.piece else context.active_object
        spec = next((h for h in handles_for(ob) if h.id == self.handle), None)
        return ob, spec

    def invoke(self, context, event):
        ob, spec = self._find(context)
        if ob is None or spec is None:
            return {'CANCELLED'}
        framed = spec.frame(ob)
        if framed is None:
            return {'CANCELLED'}
        self._ob, self._spec = ob, spec
        self._area = getattr(context, 'area', None)
        self._origin, self._axis = framed
        projected = _screen_axis(context, self._origin, self._axis)
        self._dir2d, self._px = projected if projected else (Vector((0.0, 1.0)), 40.0)
        self._mouse = Vector((event.mouse_region_x, event.mouse_region_y))
        if spec.kind == 'end':
            self._state = end_state(ob)
            self._start = 0.0
            self._unit = spec.scale(ob)                  # world units a tile, and how far back it goes, from where
            self._lowest = spec.lo(ob)                   # the end was: the drag moves it from there
        else:
            self._start = spec.read(ob)
            self._saved = spec.save(ob)
        self._value = self._start
        context.window_manager.modal_handler_add(self)
        self._header(context)
        return {'RUNNING_MODAL'}

    def _header(self, context):
        area = getattr(context, 'area', None)
        if area is None:
            return
        spec = self._spec
        if spec.kind == 'end':
            pts, _r = _guide(self._ob)
            text = f'Guide End: {self._value:+g} tiles, guide {_length(pts) / _end_tile(self._ob):.2f} tiles long'
        else:
            text = f'{spec.label}: {self._value:g} {spec.unit}'
        area.header_text_set(text + '    Ctrl: free · Shift: fine · Esc: cancel')

    def _apply(self, value):
        ob, spec = self._ob, self._spec
        if spec.kind == 'end':
            move_end(ob, self._state, self._axis, value * self._unit)
        elif abs(value - self._start) < 1e-5:
            spec.restore(ob, self._saved)      # back where it began: the setting as it was, not the value read
        else:
            spec.write(ob, value)
        self._value = value

    def modal(self, context, event):
        try:
            if event.type == 'MOUSEMOVE':
                mouse = Vector((event.mouse_region_x, event.mouse_region_y))
                world = (mouse - self._mouse).dot(self._dir2d) / max(self._px, 1e-6)
                spec = self._spec
                if spec.kind == 'end':
                    moved = world / self._unit if self._unit > 1e-12 else 0.0
                else:
                    s = spec.scale(self._ob)
                    moved = world / s if abs(s) > 1e-12 else 0.0
                value = drag_value(self._start, moved, spec.step_of(self._ob), snap=not event.ctrl, precise=event.shift)
                if spec.kind == 'end':
                    value = max(value, self._lowest)
                else:
                    value = spec.clamp(value, self._ob)
                if abs(value - self._value) > 1e-9:
                    self._apply(value)
                    self._header(context)
                return {'RUNNING_MODAL'}
            if event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value in {'RELEASE', 'PRESS'}:
                if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                    return {'RUNNING_MODAL'}
                self._finish(context)
                return {'FINISHED'}
            if event.type in {'RIGHTMOUSE', 'ESC'} and event.value == 'PRESS':
                self._apply(self._start)
                self._finish(context)
                return {'CANCELLED'}
            return {'RUNNING_MODAL'}
        except Exception:
            try:
                if getattr(self, '_ob', None) is not None and getattr(self, '_spec', None) is not None:
                    self._apply(self._start)
            except (ReferenceError, AttributeError, RuntimeError):
                pass
            self._finish(context)
            raise

    def cancel(self, context):
        try:
            if getattr(self, '_ob', None) is not None and getattr(self, '_spec', None) is not None:
                self._apply(self._start)
        except (ReferenceError, AttributeError, RuntimeError):
            pass
        self._finish(context)

    def _finish(self, context):
        for area in (getattr(self, '_area', None), getattr(context, 'area', None)):
            if area is not None:
                try:
                    area.header_text_set(None)
                except (ReferenceError, AttributeError):
                    pass
        self._area = None


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _cone(sides=8):
    """A unit cone pointing +Z from z = -1 to 0 (its tip at the origin), as triangles."""
    tris = []
    for i in range(sides):
        a, b = 2 * math.pi * i / sides, 2 * math.pi * (i + 1) / sides
        p, q = (0.35 * math.cos(a), 0.35 * math.sin(a), -1.0), (0.35 * math.cos(b), 0.35 * math.sin(b), -1.0)
        tris += [p, q, (0.0, 0.0, 0.0), q, p, (0.0, 0.0, -1.0)]
    return tris


def _ball():
    """A small octahedron round the origin."""
    v = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    faces = [(0, 2, 4), (2, 1, 4), (1, 3, 4), (3, 0, 4), (2, 0, 5), (1, 2, 5), (3, 1, 5), (0, 3, 5)]
    return [tuple(c * 0.5 for c in v[i]) for f in faces for i in f]


def _basis(axis):
    """A rotation whose Z is `axis`."""
    z = axis.normalized()
    x = Vector((1.0, 0.0, 0.0)) if abs(z.x) < 0.9 else Vector((0.0, 1.0, 0.0))
    x = (x - z * x.dot(z)).normalized()
    y = z.cross(x)
    return Matrix((x, y, z)).transposed().to_4x4()


class PS1_GT_handle(bpy.types.Gizmo):
    bl_idname = 'PS1_GT_handle'
    __slots__ = ('ps1_shaft', 'ps1_head', 'ps1_ball', 'ps1_origin', 'ps1_axis', 'ps1_offset', 'ps1_size', 'ps1_kind')

    def setup(self):
        if not hasattr(self, 'ps1_head'):
            self.ps1_shaft = self.new_custom_shape('LINES', [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0)])
            self.ps1_head = self.new_custom_shape('TRIS', _cone())
            self.ps1_ball = self.new_custom_shape('TRIS', _ball())
        self.ps1_origin, self.ps1_axis, self.ps1_offset, self.ps1_size, self.ps1_kind = Vector(), UP.copy(), 1.0, 0.1, 'up'

    def _matrices(self):
        rot = _basis(self.ps1_axis)
        o = Matrix.Translation(self.ps1_origin)
        length = self.ps1_offset if self.ps1_kind != 'end' else self.ps1_size * 6.0
        shaft = o @ rot @ Matrix.Diagonal((1.0, 1.0, length if abs(length) > 1e-6 else 1e-6, 1.0))
        tip = self.ps1_origin + self.ps1_axis * length
        point = rot if length >= 0 else _basis(-self.ps1_axis)
        head = Matrix.Translation(tip) @ point @ Matrix.Scale(self.ps1_size, 4)
        ball = o @ Matrix.Scale(self.ps1_size * 0.8, 4)
        return shaft, head, ball

    def draw(self, context):
        shaft, head, ball = self._matrices()
        self.draw_custom_shape(self.ps1_shaft, matrix=shaft)
        self.draw_custom_shape(self.ps1_head, matrix=head)
        if self.ps1_kind == 'end':
            self.draw_custom_shape(self.ps1_ball, matrix=ball)

    def draw_select(self, context, select_id):
        _shaft, head, _ball = self._matrices()
        self.draw_custom_shape(self.ps1_head, matrix=head, select_id=select_id)


def handles_shown(context):
    try:
        prefs = core().preferences(context)
        return bool(getattr(prefs, 'show_drag_handles', True)) if prefs is not None else True
    except Exception:
        return True


class PS1_GGT_live_handles(bpy.types.GizmoGroup):
    bl_idname = 'PS1_GGT_live_handles'
    bl_label = 'PS1 Live Piece Handles'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'3D', 'PERSISTENT'}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if context.mode not in {'OBJECT', 'EDIT_CURVE'} or ob is None or not ob.visible_get():
            return False
        if context.mode == 'EDIT_CURVE' and ob.get('ps1_live_asset') not in POINT_KINDS:
            return False
        if not ((context.mode == 'EDIT_CURVE' or ob.select_get()) and handles_shown(context)):
            return False
        with _redraw():            # a cave's measurements are kept for draw_prepare, until the scene changes
            return bool(handles_for(ob))

    def setup(self, context):
        self.ps1_key = None
        self._rebuild(context)

    def _rebuild(self, context, specs=None):
        ob = context.active_object
        specs = handles_for(ob) if specs is None else specs
        key = (ob.name if ob else None, tuple(h.id for h in specs))
        if getattr(self, 'ps1_key', None) == key:
            return
        self.ps1_key = key
        self.gizmos.clear()
        for spec in specs:
            gz = self.gizmos.new(PS1_GT_handle.bl_idname)
            op = gz.target_set_operator(PS1_OT_drag_handle.bl_idname)
            op.piece, op.handle = ob.name, spec.id
            gz.color = COLOURS.get(spec.kind, (1.0, 1.0, 1.0))
            gz.alpha = 0.8
            gz.color_highlight = (1.0, 1.0, 1.0)
            gz.alpha_highlight = 1.0
            gz.line_width = 2.0
            gz.use_draw_modal = True

    def refresh(self, context):
        with _redraw():
            self._rebuild(context)

    def draw_prepare(self, context):
        with _redraw():            # every arrow reads the piece once (see _READING)
            self._prepare(context)

    def _prepare(self, context):
        ob = context.active_object
        specs = handles_for(ob)
        self._rebuild(context, specs)          # a guide point selected or deselected in Edit Mode changes the arrows
        region, rv3d = context.region, context.region_data
        for gz, spec in zip(self.gizmos, specs):
            framed = spec.frame(ob)
            if framed is None:
                gz.hide = True
                continue
            gz.hide = False
            origin, axis = framed
            gz.ps1_origin, gz.ps1_axis, gz.ps1_kind = origin, axis, spec.kind
            gz.ps1_offset = 0.0 if spec.kind == 'end' else spec.offset_of(ob, spec.read(ob))
            tip_point = origin + axis * gz.ps1_offset
            gz.ps1_size = _pixel_size(region, rv3d, tip_point) * 14.0


def _pixel_size(region, rv3d, point):
    """World size of one pixel at `point` in this view."""
    try:
        from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_location_3d
        p = location_3d_to_region_2d(region, rv3d, point)
        if p is not None:
            q = region_2d_to_location_3d(region, rv3d, p + Vector((1.0, 0.0)), point)
            size = (q - point).length
            if size > 0:
                return size
    except Exception:
        pass
    return max(getattr(rv3d, 'view_distance', 10.0), 0.1) * 0.002


CLASSES = (PS1_OT_drag_handle, PS1_GT_handle, PS1_GGT_live_handles)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
