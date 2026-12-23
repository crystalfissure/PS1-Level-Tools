# SPDX-License-Identifier: GPL-3.0-or-later
"""Survey Level: split a reference level into parts, name the tool that rebuilds each, rebuild them live and
say how much of the level the rebuilds cover.

Select the level mesh (a corpus Near region, a rip, or any mesh) in Object Mode, or Tab in and select part of it, and
press Survey Level (Sidebar > PS1 Tools > Read a Reference Level). Its faces, welded as the other reference tools weld
them (a rip stores each face's corners apart), are split into parts:

- a piece standing apart that reads as a revolved shell (a tower, tree, hut or pillar): Revolve from Selection;
- a strip you walk along (a walkway, the top of a ledge or a wall, a river's bed with its banks): Path from Strip,
  which makes it a Path, Ledge or River Channel;
- a level floor: a Ground Region at its height round its outline (Build Ground);
- a stair flight, its treads joined by risers of one height, with its cheek walls: a live Stair Flight on a straight
  guide (Stairs);
- the rest, which no tool reads yet: walls, steep slopes, undersides, walkable slopes and small pieces, each with its
  size.

Then each part a tool reads is rebuilt live, by the same code as its button, into a collection of its own, and every
face of the level is measured against the rebuilds: a face is rebuilt when its corners, the middles of its edges and
its middle all lie within Near Enough (1/16 tile) of a rebuilt surface. The report says how much of the level's area
that is, part by part, and what nothing rebuilds yet; Select Part and Select Unmatched show them in the level. The
level is only read, never changed (Select changes which of its faces are selected, nothing else)."""
import math
import uuid

import bmesh
import bpy
from bpy.props import BoolProperty, FloatProperty, IntProperty, StringProperty
from mathutils.bvhtree import BVHTree

from . import reference as R

LONG = 3.0              # a strip is at least this many times as long as it is wide; a broader patch is a floor
LEVEL_FACE = 0.9998     # a face this near straight up (about 1 degree) is level: a Ground Region rebuilds it
TILTED = 0.3            # a face whose normal points this far up (or down) is a slope (or an underside), not a wall
BANK_RISE = 0.05        # tiles: a slope whose middle stands this far above a strip's is a bank of it (a river's)
MOST_FACES = 4000       # a piece with more faces is not tried as a shell or a strip (it never is one, and it is slow)
FLOOR_AREA = 4.0        # square tiles: a level patch smaller than this, in ground that is not all level, is part of
                        # the slope round it (a Ground Region round one or two faces cuts their corners)
RISE = (0.1, 1.0)       # tiles: a riser between two treads of a stair flight is at least and at most this high
TREAD = 2.0             # tiles: a stair's tread is at most this deep, foot to top
STRAIGHT = math.cos(math.radians(10))   # every riser of a flight faces within this of its first riser's way
PIECE = 'ps1_survey_piece'      # on the rebuilt surfaces while measuring: which rebuild a face belongs to
SURVEYS = {}            # level object name: its last survey (parts, unmatched faces, report), for Select and the panel

KIND_LABEL = {'SHELL': 'Revolve', 'FLOOR': 'Floor', 'STAIRS': 'Stair flight', 'GROUND': 'Walkable slope', 'WALLS': 'Walls',
              'SLOPES': 'Steep slope', 'UNDERSIDES': 'Underside', 'MIXED': 'Mixed faces', 'SMALL': 'Small pieces'}
STRIP_LABEL = {'PATH': 'Path', 'LEDGE': 'Ledge', 'RIVER': 'River Channel'}
TOOL = {'SHELL': 'Revolve from Selection', 'STRIP': 'Path from Strip', 'FLOOR': 'A Ground Region (Build Ground)',
        'STAIRS': 'Stairs (Make from Curve)'}
UNREAD = {'GROUND': 'walkable but not level, and a Ground Region is level',
          'WALLS': 'no tool reads walls on their own', 'SLOPES': 'no tool reads a steep slope on its own',
          'UNDERSIDES': 'no tool reads an underside on its own', 'MIXED': 'its faces face every way',
          'SMALL': 'each is smaller than Smallest Part'}


class Part:
    """Faces of the level one tool rebuilds, or that none does yet."""

    def __init__(self, kind, faces, tile, reading=None, why=''):
        self.kind = kind
        self.faces = faces
        self.reading = reading      # the Shell, the Strip, or a floor's height (world)
        self.why = why              # why it reads as it does, or why nothing reads it
        self.number = 0
        self.pieces = []            # the objects rebuilt from it
        self.matched = 0.0          # share of its area within Near Enough of a rebuilt surface
        self.on = set()             # its faces that lie on a rebuild
        self.by = ''                # the rebuilt piece that covers most of it
        self.count = 1              # pieces of the level in it (Small pieces gathers many)
        self.asked = 'AUTO'         # a strip's Make (Path from Strip): As Read, or Ledge for a raised walkway
        self.beside = []            # the numbers of the parts joined to its edges
        self.failed = ''            # why it was not rebuilt, when a tool reads it
        self.area = sum(f.calc_area() for f in faces) / (tile * tile)
        cos = [v.co for f in faces for v in f.verts]
        lo = [min(c[i] for c in cos) / tile for i in range(3)]
        hi = [max(c[i] for c in cos) / tile for i in range(3)]
        self.size = tuple(b - a for a, b in zip(lo, hi))
        self.low, self.high = lo[2], hi[2]

    @property
    def strip_kind(self):
        return R.strip_kind(self.reading, self.asked) if self.kind == 'STRIP' else ('', '')

    @property
    def label(self):
        if self.kind == 'STRIP':
            return STRIP_LABEL[self.strip_kind[0]]
        if self.kind == 'SHELL':
            return f'Revolve, {self.reading.sides} sides'
        return KIND_LABEL[self.kind]

    @property
    def tool(self):
        return TOOL.get(self.kind, '')

    def shape(self, tile):
        """Its size in words."""
        if self.kind == 'STRIP':
            s = self.reading
            text = f"{R._fmt(s.length, 2)} tiles long, {R._fmt(s.width)} wide"
            kind, _why = self.strip_kind
            height, _notes = R.strip_height(s, kind)
            if kind == 'LEDGE':
                text += f', walls {R._tiles(height)}'
            elif kind == 'RIVER':
                text += f', {R._tiles(height)} deep'
            return text
        if self.kind == 'SHELL':
            # as Revolve from Selection says it: twice the widest ring's radius (across its corners)
            widest = max(r for r, _z in self.reading.profile)
            return f"{R._tiles(self.size[2], 2)} tall, {R._fmt(2 * widest, 2)} across at its widest"
        if self.kind == 'FLOOR':
            return f"{R._fmt(self.area, 1)} square tiles at {R._tiles(self.reading / tile)} high"
        if self.kind == 'STAIRS':
            f = self.reading
            return (f"{R._count(f['steps'], 'step')} of {R._tiles(f['rise'])}, treads {R._fmt(f['tread'])} deep, "
                    f"{R._fmt(f['width'])} wide")
        x, y = self.size[0], self.size[1]
        text = (f"{R._fmt(max(x, y), 1)} tiles long" if min(x, y) < 0.05 else
                f"{R._fmt(x, 1)} x {R._fmt(y, 1)} tiles")
        if R._fmt(self.low) == R._fmt(self.high):
            return text + f' at {R._tiles(self.low)} high'
        return text + f', {R._fmt(self.low)} to {R._tiles(self.high)} high'


# ---------------------------------------------------------------------------
# Splitting the level into parts
# ---------------------------------------------------------------------------

def _groups(faces, allowed=None):
    """`faces` joined edge to edge, through faces in `allowed` only (a set; `faces` itself when None)."""
    pool = set(faces) if allowed is None else allowed
    seen, out = set(), []
    for f in faces:
        if f in seen:
            continue
        seen.add(f)
        stack, group = [f], []
        while stack:
            g = stack.pop()
            group.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h not in seen and h in pool:
                        seen.add(h)
                        stack.append(h)
        out.append(group)
    return out


def subset(bm, faces):
    """A new bmesh of `faces` (of `bm`, world space), corners shared as in `bm`, each keeping its source index."""
    out = bmesh.new()
    src = bm.faces.layers.int.get(R.SOURCE_FACE)
    dst = out.faces.layers.int.new(R.SOURCE_FACE)
    made = {}
    for f in faces:
        corners = []
        for v in f.verts:
            nv = made.get(v)
            if nv is None:
                nv = made[v] = out.verts.new(v.co)
            corners.append(nv)
        try:
            g = out.faces.new(corners)
        except ValueError:              # the same corners twice (a rip's doubled face): one is enough to read
            continue
        if src is not None:
            g[dst] = f[src]
    out.normal_update()
    out.verts.index_update()
    out.edges.index_update()
    out.faces.index_update()
    return out


def _area(faces, tile):
    return sum(f.calc_area() for f in faces) / (tile * tile)


def _mean_z(faces):
    w = [f.calc_area() for f in faces]
    total = sum(w) or 1.0
    return sum(f.calc_center_median().z * a for f, a in zip(faces, w)) / total


def side_kind(faces):
    """WALLS, SLOPES, UNDERSIDES or MIXED for faces you do not walk on, by which way most of their area faces."""
    up = down = total = 0.0
    for f in faces:
        a = f.calc_area()
        total += a
        if f.normal.z > TILTED:
            up += a
        elif f.normal.z < -TILTED:
            down += a
    total = total or 1.0
    if up >= 0.6 * total:
        return 'SLOPES'
    if down >= 0.6 * total:
        return 'UNDERSIDES'
    if total - up - down >= 0.6 * total:
        return 'WALLS'
    return 'MIXED'


def read_shell_part(bm, faces, tile):
    """The faces read as a revolved shell, when they are one as Measure Selection judges it; else None."""
    if not 3 <= len(faces) <= MOST_FACES:
        return None
    if not R.stands_round((v.co for f in faces for v in f.verts), tile):
        return None                     # flat, or long and narrow: not round an upright axis
    sub = subset(bm, faces)
    try:
        shell = R.read_shell(sub, tile)
    except R.Unreadable:
        return None
    finally:
        sub.free()
    if shell.coverage >= 0.9 and shell.out_of_round < 0.25 and shell.uneven <= R.UNEVEN:
        return shell
    return None


def read_strip_part(bm, faces, tile, ground):
    """(strip, why not): the faces read as a strip at least LONG times as long as it is wide."""
    if len(faces) > MOST_FACES:
        return None, f'more than {MOST_FACES} faces'
    sub = subset(bm, faces)
    try:
        strip = R.read_strip(sub, tile, 0.02, ground)
    except R.Unreadable as exc:
        return None, str(exc)
    finally:
        sub.free()
    if strip.length < LONG * strip.width:
        return None, f'{R._fmt(strip.width, 2)} tiles wide and {R._fmt(strip.length, 2)} long'
    return strip, ''


def level_floors(faces, tile, smallest):
    """([(height, faces)], the rest) of walkable faces: the level ones grouped by height and edge to edge, each patch
    at least `smallest` square tiles."""
    level = [f for f in faces if f.normal.z >= LEVEL_FACE]
    if not level:
        return [], list(faces)
    heights = {f: f.calc_center_median().z / tile for f in level}
    floors, used = [], set()
    for z, _w in R._clusters(list(heights.values()), [f.calc_area() for f in heights], R.LEVEL):
        at = [f for f in level if f not in used and abs(heights[f] - z) <= R.LEVEL]
        for patch in _groups(at):
            if _area(patch, tile) >= smallest:
                floors.append((z * tile, patch))
                used.update(patch)
    return floors, [f for f in faces if f not in used]


def _is_level(faces, tile):
    """Whether the faces are one level floor (all but a twentieth of their area level, at one height)."""
    floors, left = level_floors(faces, tile, 0.0)
    return len(floors) == 1 and _area(left, tile) <= 0.05 * _area(faces, tile)


def strip_part(faces, strip, tile, own):
    """The part a strip of walkable faces makes, `own` the kinds of the parts of the level joined to its edges that
    belong to no other part. As Path from Strip reads it (As Read), except: a strip read as a path whose own walls
    drop from its edges to the ground beside it (a raised walkway's curbs) is a Ledge that high, which rebuilds the
    walls too; and one that is level with no sides of its own (a strip of ground) is a floor (None)."""
    kind, why = R.strip_kind(strip, 'AUTO')
    part = Part('STRIP', faces, tile, strip, why)
    if kind == 'PATH':
        if strip.drop is not None and strip.drop >= 0.05 and walled_below(faces) >= 0.8:
            part.asked = 'LEDGE'
            part.why = f'walls drop {R._tiles(strip.drop)} from its edges to the ground beside it, so a Ledge'
        elif not own and _is_level(faces, tile):
            return None
    return part


def walled_below(faces):
    """The share of the edges round `faces` (by length) from which an upright face of the level drops: 1 for a
    raised walkway or a ledge top, about a half for a stair's tread (its back edge has the next riser going up)."""
    inside = set(faces)
    total = down = 0.0
    for f in faces:
        for e in f.edges:
            others = [g for g in e.link_faces if g not in inside]
            if len(e.link_faces) - len(others) != 1:
                continue                    # inside the strip
            length = e.calc_length()
            total += length
            mid_z = 0.5 * (e.verts[0].co.z + e.verts[1].co.z)
            if any(abs(g.normal.z) <= TILTED and g.calc_center_median().z < mid_z for g in others):
                down += length
    return down / total if total > 0 else 0.0


def _extent(faces, direction):
    """How far the corners of `faces` spread along a horizontal direction (a unit vector's x and y)."""
    dx, dy = direction
    along = [v.co.x * dx + v.co.y * dy for f in faces for v in f.verts]
    return max(along) - min(along)


def stair_flights(ups, upright, tile):
    """Stair flights among the walkable groups `ups`: [(their indices, foot to top; the riser and cheek faces; the
    flight's steps, rise, tread and width in tiles)]. A riser is a band of upright faces of one height (RISE) along
    the front edge of the walkable group on its top edge, the longest such band that group has (a cheek wall meets a
    tread along its short side); a flight is two or more risers of about one height, facing about one way, joined by
    treads: level groups at most TREAD deep with a riser below and another above. The level group on the last riser
    is the top tread when it is no deeper than a tread (else it is the landing or floor the flight climbs to)."""
    group_of = {f: k for k, up in enumerate(ups) for f in up}
    eps = 1e-3 * tile
    span = {}
    for f in upright:
        if abs(f.normal.z) <= TILTED:
            zs = [v.co.z for v in f.verts]
            span[f] = (min(zs), max(zs))
    bands, seen = [], set()
    for f in span:
        if f in seen:
            continue
        lo, hi = span[f]
        seen.add(f)
        stack, band = [f], []
        while stack:
            g = stack.pop()
            band.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h in span and h not in seen and abs(span[h][0] - lo) < eps and abs(span[h][1] - hi) < eps:
                        seen.add(h)
                        stack.append(h)
        rise = (hi - lo) / tile
        nx = sum(g.normal.x * g.calc_area() for g in band)
        ny = sum(g.normal.y * g.calc_area() for g in band)
        size = math.hypot(nx, ny)
        if not RISE[0] <= rise <= RISE[1] or size < 1e-9:
            continue
        # the band faces the way its faces that face about its way do: a cheek beside a riser does not turn
        # it. A band whose faces all face away from their average turns a corner (an L-shaped riser): it is no riser
        # of a straight flight, and was read as one facing between its two sides
        ahead = [g for g in band if (g.normal.x * nx + g.normal.y * ny) / size > 0.8]
        if not ahead:
            continue
        nx = sum(g.normal.x * g.calc_area() for g in ahead)
        ny = sum(g.normal.y * g.calc_area() for g in ahead)
        size = math.hypot(nx, ny)
        if size < 1e-9:
            continue
        top, foot = {}, {}              # group: how long an edge of the band it meets along the band's top, foot
        for g in band:
            for e in g.edges:
                z0, z1 = e.verts[0].co.z, e.verts[1].co.z
                at = (top if abs(z0 - hi) < eps and abs(z1 - hi) < eps else
                      foot if abs(z0 - lo) < eps and abs(z1 - lo) < eps else None)
                if at is None:
                    continue
                for h in e.link_faces:
                    k = group_of.get(h)
                    if k is not None:
                        at[k] = at.get(k, 0.0) + e.calc_length()
        bands.append(dict(faces=band, rise=rise, top=top, foot=foot, facing=(nx / size, ny / size)))

    def longest(k, side):
        """The band group k meets along that band's `side` (top: the riser below it; foot: the riser above it),
        when one meets it along much more than any other does."""
        meets = sorted(((b[side][k], i) for i, b in enumerate(bands) if k in b[side]), reverse=True)
        if not meets or (len(meets) > 1 and meets[1][0] * 1.5 > meets[0][0]):
            return None
        return meets[0][1]
    below = {k: longest(k, 'top') for k in range(len(ups))}
    above = {k: longest(k, 'foot') for k in range(len(ups))}

    def tread(k):
        a, b = below.get(k), above.get(k)
        if a is None or b is None or not _is_level(ups[k], tile):
            return False
        fa, fb = bands[a]['facing'], bands[b]['facing']
        return fa[0] * fb[0] + fa[1] * fb[1] >= 0.8 and _extent(ups[k], fa) <= TREAD * tile

    def in_line(i, j):
        """Whether risers i and j face about one way (a flight turning a little at each step drifts from its first
        riser's way: it is not one straight flight)."""
        fi, fj = bands[i]['facing'], bands[j]['facing']
        return fi[0] * fj[0] + fi[1] * fj[1] >= STRAIGHT

    def next_up(i):
        """The group on top of band i, when it is the only one."""
        return next(iter(bands[i]['top'])) if len(bands[i]['top']) == 1 else None

    def foot_of(i):
        return next(iter(bands[i]['foot'])) if len(bands[i]['foot']) == 1 else None
    flights, used = [], set()
    for k in range(len(ups)):
        if k in used or not tread(k):
            continue
        start = foot_of(below[k])
        if start is not None and tread(start) and above.get(start) == below[k]:
            continue                    # not the foot of its flight
        chain, risers = [], [below[k]]
        while (k is not None and k not in used and tread(k) and below[k] == risers[-1]
               and in_line(risers[0], above[k])):
            chain.append(k)
            used.add(k)
            risers.append(above[k])
            k = next_up(above[k])
        rises = sorted(bands[i]['rise'] for i in risers)
        middle = rises[len(rises) // 2]
        if len(risers) < 2 or any(abs(r - middle) > 0.25 * middle for r in rises):
            for j in chain:
                used.discard(j)
            continue
        facing = bands[risers[0]]['facing']
        if (k is not None and k not in used and below.get(k) == risers[-1] and _is_level(ups[k], tile)
                and _extent(ups[k], facing) <= TREAD * tile):
            chain.append(k)             # the top tread
            used.add(k)
        flight = _flight(ups, chain, [bands[i] for i in risers], middle, facing, tile)
        faces = list(dict.fromkeys([f for i in risers for f in bands[i]['faces']] + flight.pop('cheeks')))
        flights.append((chain, faces, flight))
    return flights


def _flight(ups, chain, risers, rise, facing, tile):
    """What a flight's Stair Flight needs: its steps, rise, tread, width and faces across (tiles), where its first
    riser stands (world), which way it climbs, and whether a cheek wall runs up each side, down to how far below
    its first tread."""
    from mathutils import Vector
    climb = Vector((-facing[0], -facing[1], 0.0))      # a riser faces down the flight
    left = Vector((-climb.y, climb.x, 0.0))             # walking up
    treads = sorted(_extent(ups[j], facing) / tile for j in chain)
    widths = sorted(_extent(ups[j], (left.x, left.y)) / tile for j in chain)
    across = sorted(len(ups[j]) for j in chain)
    first = ([g for g in risers[0]['faces'] if g.normal.x * facing[0] + g.normal.y * facing[1] > 0.8]
             or risers[0]['faces'])
    lo = min(v.co.z for g in first for v in g.verts)
    feet = [v.co for g in first for v in g.verts if abs(v.co.z - lo) < 1e-3 * tile]
    foot = sum(feet, Vector()) / len(feet) if feet else Vector()
    # cheek walls: upright faces along the treads' sides, below them (including stacked/diagonally-split cheek panels)
    inside = {f for j in chain for f in ups[j]}
    along_vals = [v.co.dot(climb) for f in inside for v in f.verts]
    along_lo, along_hi = min(along_vals) - 0.05 * tile, max(along_vals) + 0.05 * tile
    sides, lowest, cheeks, seen_cheeks = {1: 0, -1: 0}, {1: lo, -1: lo}, [], set()
    for j in chain:
        middle = sum((f.calc_center_median() for f in ups[j]), Vector()) / len(ups[j])
        for f in ups[j]:
            for e in f.edges:
                run = e.verts[1].co - e.verts[0].co
                if abs(run.dot(climb)) < 0.7 * run.length:
                    continue                            # not along the climb: a riser's edge
                for g in e.link_faces:
                    if (g in inside or g in seen_cheeks or abs(g.normal.z) > TILTED
                            or abs(g.normal.dot(left)) < 0.7 or g.calc_center_median().z >= e.verts[0].co.z):
                        continue
                    side = 1 if (g.calc_center_median() - middle).dot(left) > 0 else -1
                    sides[side] += 1
                    stack = [g]
                    seen_cheeks.add(g)
                    gn = g.normal
                    while stack:
                        cur = stack.pop()
                        cheeks.append(cur)
                        lowest[side] = min([lowest[side]] + [v.co.z for v in cur.verts])
                        cz = cur.calc_center_median().z
                        for ce in cur.edges:
                            crun = ce.verts[1].co - ce.verts[0].co
                            if crun.length < 1e-6 or abs(crun.z) > 0.95 * crun.length:
                                continue                # follow horizontal or sloped cheek seams downward, not vertical ends
                            for nxt in ce.link_faces:
                                nc = nxt.calc_center_median()
                                if (nxt in inside or nxt in seen_cheeks or abs(nxt.normal.z) > TILTED
                                        or nc.z >= cz or nxt.normal.dot(gn) < 0.9
                                        or not (along_lo <= nc.dot(climb) <= along_hi)):
                                    continue
                                seen_cheeks.add(nxt)
                                stack.append(nxt)
    half = max(1, len(chain) // 2)
    drop = (lo - min(lowest.values())) / tile           # how far below the stair foot (lo) the cheeks drop
    return dict(steps=len(risers), rise=rise, tread=treads[len(treads) // 2], width=widths[len(widths) // 2],
                across=across[len(across) // 2], foot=foot, climb=climb, left_cheek=sides[1] >= half,
                right_cheek=sides[-1] >= half, cheek_drop=max(0.0, drop), cheeks=cheeks)


def stairs_piece(context, ob, flight, label):
    """A live Stair Flight on a straight guide from the foot of a read flight's first riser to the top of its last
    tread, as wide as the flight, with its rise and cheeks (Object Mode); the guide is left active."""
    from mathutils import Vector
    from . import draw_on_level, live_stairs
    tile = R._tile(context, ob)
    run = flight['steps'] * flight['tread'] * tile
    top = flight['foot'] + flight['climb'] * run + Vector((0.0, 0.0, flight['steps'] * flight['rise'] * tile))
    guide = draw_on_level.make_guide(context, ob, label, [flight['foot'].copy(), top], False)
    live_stairs.apply_to_curve(context, guide, width=flight['width'], quads_across=flight['across'],
                               **{'Rise (tiles)': flight['rise'], 'Left Cheek': flight['left_cheek'],
                                  'Right Cheek': flight['right_cheek'], 'Cheek Drop (tiles)': flight['cheek_drop']})
    guide['ps1_read_from'] = ob.name
    return guide


def split(bm, tile, ground=None, smallest=1.0):
    """The parts of the level in `bm` (world space, welded, as world_copy makes it), largest first. `ground`: a BVH
    tree of the whole level, to read how far the ground drops beside a strip (a ledge)."""
    limit = math.cos(math.radians(R.WALKABLE))
    parts, small = [], []
    tiny = 1e-8 * tile * tile
    faces = [f for f in bm.faces if f.calc_area() > tiny]
    walk = {f for f in faces if f.normal.z >= limit}
    for piece in _groups(faces):
        if _area(piece, tile) < smallest:
            small.append(piece)
            continue
        shell = read_shell_part(bm, piece, tile)
        if shell is not None:
            parts.append(Part('SHELL', piece, tile, shell, 'it stands apart, round an upright axis'))
            continue
        if all(f.normal.z > TILTED for f in piece):
            # one sheet facing up, nothing upright or underneath: a strip that banks or twists, as one strip
            strip, _why = read_strip_part(bm, piece, tile, ground)
            part = strip_part(piece, strip, tile, []) if strip is not None else None
            if part is not None:
                parts.append(part)
                continue
        ups = sorted(_groups([f for f in piece if f in walk]), key=lambda g: -_area(g, tile))
        # stair flights first: their treads are level strips, and each would read as a little floor or path
        risers = set()
        stepped = set()
        for chain, faces_up, flight in stair_flights(ups, [f for f in piece if f not in walk], tile):
            parts.append(Part('STAIRS', [f for k in chain for f in ups[k]] + faces_up, tile, flight,
                              'treads joined by risers of one height'))
            stepped.update(chain)
            risers.update(faces_up)
        ups = [up for k, up in enumerate(ups) if k not in stepped]
        sides = _groups([f for f in piece if f not in walk and f not in risers])
        side_of = {f: k for k, group in enumerate(sides) for f in group}
        kinds = [side_kind(group) for group in sides]
        banked = set()

        def touching(group):
            return sorted({side_of[h] for f in group for e in f.edges for h in e.link_faces if h in side_of})

        # rivers next, so a slope between a river's bed and the ground beside it is the river's bank: a bed with
        # the slopes that rise from it, read as one strip whose middle lies below its edges
        left_ups = []
        for up in ups:
            rise = _mean_z(up) + BANK_RISE * tile
            banks = [k for k in touching(up) if k not in banked and kinds[k] == 'SLOPES' and _mean_z(sides[k]) > rise]
            strip = None
            if banks:
                both = up + [f for k in banks for f in sides[k]]
                strip, _why = read_strip_part(bm, both, tile, ground)
            if strip is not None and R.strip_kind(strip, 'AUTO')[0] == 'RIVER':
                parts.append(Part('STRIP', both, tile, strip, R.strip_kind(strip, 'AUTO')[1]))
                banked.update(banks)
            else:
                left_ups.append(up)
        for up in left_ups:
            strip, why = read_strip_part(bm, up, tile, ground)
            if strip is not None:
                part = strip_part(up, strip, tile, [kinds[k] for k in touching(up) if k not in banked])
                if part is not None:
                    parts.append(part)
                    continue
                why = 'a level strip with no sides of its own'
            # level all over: one floor however small; else its level patches FLOOR_AREA or more, the rest slopes
            floors, rest = level_floors(up, tile, smallest if _is_level(up, tile) else max(smallest, FLOOR_AREA))
            for z, patch in floors:
                parts.append(Part('FLOOR', patch, tile, z, why))
            for group in _groups(rest):
                if _area(group, tile) < smallest:
                    small.append(group)
                    continue
                strip, _why = read_strip_part(bm, group, tile, ground)
                part = None
                if strip is not None:              # a ramp between floors
                    part = strip_part(group, strip, tile, [kinds[k] for k in touching(group) if k not in banked])
                parts.append(part or Part('GROUND', group, tile, why=UNREAD['GROUND']))
        for k, group in enumerate(sides):
            if k in banked:
                continue
            if _area(group, tile) < smallest:
                small.append(group)
                continue
            if kinds[k] == 'SLOPES':               # a channel with no floor to its bed (two banks meeting)
                strip, _why = read_strip_part(bm, group, tile, ground)
                if strip is not None and R.strip_kind(strip, 'AUTO')[0] == 'RIVER':
                    parts.append(Part('STRIP', group, tile, strip, R.strip_kind(strip, 'AUTO')[1]))
                    continue
            parts.append(Part(kinds[k], group, tile, why=UNREAD[kinds[k]]))
    if small:
        part = Part('SMALL', [f for group in small for f in group], tile, why=UNREAD['SMALL'])
        part.count = len(small)
        parts.append(part)
    parts.sort(key=lambda p: (p.kind == 'SMALL', -p.area))
    owner = {}
    for n, part in enumerate(parts, 1):
        part.number = n
        for f in part.faces:
            owner[f] = n
    for part in parts:
        if part.kind != 'SMALL':
            part.beside = sorted({owner[h] for f in part.faces for e in f.edges for h in e.link_faces
                                  if owner.get(h, part.number) != part.number})
    return parts


# ---------------------------------------------------------------------------
# Rebuilding the parts a tool reads
# ---------------------------------------------------------------------------

def _outlines(faces, tile):
    """The outer outlines of faces seen from above: [(x, y) loop] in world space."""
    from . import ground as G
    index, points, polys = {}, [], []
    for f in faces:
        ids = []
        for v in f.verts:
            k = index.get(v)
            if k is None:
                k = index[v] = len(points)
                points.append((v.co.x, v.co.y))
            ids.append(k)
        polys.append(ids)
    loops = G.footprint_loops(points, polys, tile)
    return [G.make_ccw([tuple(p) for p in loop]) for loop in loops
            if abs(G.signed_area(loop)) >= 0.25 * tile * tile]


def floor_piece(context, part, label, tile):
    """Build Ground on a Ground Region round each outline of a level floor, at its height: the new Ground."""
    from . import kits
    loops = _outlines(part.faces, tile)
    if not loops:
        raise R.Unreadable('its outline could not be traced')
    regions = []
    for k, loop in enumerate(loops):
        cx = sum(x for x, _y in loop) / len(loop)
        cy = sum(y for _x, y in loop) / len(loop)
        name = f'{label} Outline' + (f' {k + 1}' if len(loops) > 1 else '')
        regions.append(kits.add_region(context, name, [(x - cx, y - cy) for x, y in loop], 0.0, kind='LAND',
                                       edge='WALL', sharp=True, location=(cx, cy, part.reading)))
    for o in list(context.selected_objects):
        o.select_set(False)
    for o in regions:
        o.select_set(True)
    context.view_layer.objects.active = regions[0]
    before = set(bpy.data.objects)
    result = bpy.ops.ps1.build_ground('EXEC_DEFAULT', spacing=1.0, course=1.0, height_step=0.0, rolling=0.0,
                                      fill='LATTICE', hide_sources=True)
    made = [o for o in bpy.data.objects if o not in before and o.get('ps1_op') == 'ps1.build_ground']
    if result != {'FINISHED'} or not made:
        raise R.Unreadable('Build Ground made nothing from its outline')
    made[0].name = label
    return made[0]


def survey_collection(context, ob):
    """A new collection for this survey's rebuilds, in the scene; an earlier survey of the level is hidden (Keep
    Earlier Builds) or removed with what it rebuilt."""
    keep = getattr(getattr(context.scene, 'ps1_settings', None), 'keep_earlier_builds', True)
    for coll in [c for c in bpy.data.collections if c.get('ps1_survey_of') == ob.name]:
        if keep:
            layer = _layer_of(context.view_layer.layer_collection, coll)
            if layer is not None:
                layer.hide_viewport = True
        else:
            for o in list(coll.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            bpy.data.collections.remove(coll)
    coll = bpy.data.collections.new(f'Survey of {ob.name}')
    coll['ps1_survey_of'] = ob.name
    coll['ps1_survey'] = uuid.uuid4().hex     # this survey's own: an undone survey's collection has another
    context.scene.collection.children.link(coll)
    return coll


def _layer_of(layer, coll):
    if layer.collection == coll:
        return layer
    for child in layer.children:
        found = _layer_of(child, coll)
        if found is not None:
            return found
    return None


def _move(objects, coll):
    for o in objects:
        for c in list(o.users_collection):
            c.objects.unlink(o)
        coll.objects.link(o)


def rebuild(context, ob, parts, tile, most, coll):
    """Rebuild every part a tool reads, the largest first and at most `most`, into `coll`: [(part, objects)]."""
    from .build_session import BuildSession
    out = []
    readable = sorted((p for p in parts if p.kind in TOOL), key=lambda p: -p.area)
    for n, part in enumerate(readable):
        if n >= most:
            part.failed = f'not rebuilt, as Most Pieces is {most}'
            continue
        label = f'{ob.name} {part.number} {part.label.split(",")[0]}'
        before = set(bpy.data.objects)
        try:
            with BuildSession(context) as session:
                if part.kind == 'SHELL':
                    R.shell_piece(context, ob, part.reading, label=label)
                elif part.kind == 'STRIP':
                    R.strip_piece(context, ob, part.reading, part.asked, label=label)
                elif part.kind == 'STAIRS':
                    stairs_piece(context, ob, part.reading, label)
                else:
                    floor_piece(context, part, label, tile)
                session.commit()
        except (R.Unreadable, RuntimeError) as exc:
            part.failed = f'could not rebuild it: {str(exc).strip()}'
            continue
        made = [o for o in bpy.data.objects if o not in before]
        for o in made:
            o['ps1_survey_part'] = part.number
            o['ps1_read_from'] = ob.name
        _move(made, coll)
        part.pieces = [o.name for o in made]
        out.append((part, made))
    return out


# ---------------------------------------------------------------------------
# Measuring the rebuilds against the level
# ---------------------------------------------------------------------------

def rebuilt_surfaces(context, objects, level_tree, tile, tolerance):
    """(one bmesh of every rebuilt surface in world space, each face knowing its object's index in `objects`; for each
    object, how its surface lies from the level: (mean, worst, share within `tolerance`) in tiles, or None)."""
    out = bmesh.new()
    layer = out.faces.layers.int.new(PIECE)
    back = []
    # one mesh for every copy: making and removing one per object had Blender rebuild and re-evaluate the whole scene
    # each time (4 of the 14 seconds of a survey that rebuilt 200 parts)
    me = bpy.data.meshes.new('_ps1_survey')
    try:
        _collect_rebuilt(context, objects, level_tree, tile, tolerance, out, layer, back, me)
    finally:
        bpy.data.meshes.remove(me)
    out.faces.index_update()
    return out, back


def _collect_rebuilt(context, objects, level_tree, tile, tolerance, out, layer, back, me):
    for k, o in enumerate(objects):
        bm, _total = R.world_copy(context, o, selected=False, evaluated=True)
        try:
            if not bm.faces:
                back.append(None)
                continue
            ds = sorted(d / tile for d in R._distances(R._samples(bm), level_tree))
            back.append((sum(ds) / len(ds), ds[-1], sum(1 for d in ds if d <= tolerance) / len(ds)))
            bm.to_mesh(me)
            start = len(out.faces)
            out.from_mesh(me)
        finally:
            bm.free()
        out.faces.ensure_lookup_table()
        for i in range(start, len(out.faces)):
            out.faces[i][layer] = k


def match_faces(bm, rebuilt, tile, tolerance):
    """{face of `bm`: the index of the rebuilt object it lies on, or None}: a face lies on a rebuild when its corners,
    the middles of its edges and its middle are all within `tolerance` tiles of a rebuilt surface (the object nearest
    its middle is the one it lies on)."""
    if not rebuilt.faces:
        return {f: None for f in bm.faces}
    tree = BVHTree.FromBMesh(rebuilt)
    rebuilt.faces.ensure_lookup_table()
    layer = rebuilt.faces.layers.int[PIECE]
    owner = [f[layer] for f in rebuilt.faces]
    reach = tolerance * tile
    out = {}
    for f in bm.faces:
        hit = tree.find_nearest(f.calc_center_median(), reach)
        if hit[0] is None:
            out[f] = None
            continue
        on = all(tree.find_nearest(v.co, reach)[0] is not None for v in f.verts) and all(
            tree.find_nearest((e.verts[0].co + e.verts[1].co) * 0.5, reach)[0] is not None for e in f.edges)
        out[f] = owner[hit[2]] if on else None
    return out


def score(parts, matched, objects, tile):
    """Each part's share of its area that lies on a rebuild, and the rebuild most of it lies on."""
    for part in parts:
        total = on = 0.0
        by = {}
        for f in part.faces:
            a = f.calc_area()
            total += a
            k = matched.get(f)
            if k is not None:
                on += a
                by[k] = by.get(k, 0.0) + a
        part.matched = on / total if total > 0 else 0.0
        part.on = {f for f in part.faces if matched.get(f) is not None}
        if by:
            part.by = objects[max(by, key=by.get)].name


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------

def _percent(x):
    """A share as a whole percentage, never rounded up to all or down to none: 99.6% is 99%, 0.4% under 1%."""
    if 0 < x < 0.01:
        return 'under 1%'
    return f'{math.floor(100 * x) if x < 1 else 100}%'


def report(ob, parts, total_faces, tile, tolerance, rebuilt, coll, back, asked=False):
    """The survey's lines: (the summary, [(part number, its line, its line in short)], notes on rebuilds that stray
    from the level)."""
    faces = sum(len(p.faces) for p in parts)
    area = sum(p.area for p in parts) or 1.0
    near = R._fmt(tolerance, 4)
    head = [f"{ob.name}: {faces} faces, {R._fmt(area, 1)} square tiles, in {R._count(len(parts), 'part')}"]
    readable = [p for p in parts if p.kind in TOOL]
    if rebuilt is not None:
        covered = sum(p.area * p.matched for p in parts) / area
        missing = sum(len(p.faces) - len(p.on) for p in parts)
        missing_area = sum(p.area * (1 - p.matched) for p in parts)
        done = f"Rebuilt {R._count(len(rebuilt), 'part')} in '{coll.name}': "
        if missing:
            head.append(done + f"{_percent(covered)} of the level's area lies on a rebuild (within {near} tiles)")
            head.append(f"Not rebuilt: {R._count(missing, 'face')}, {_percent(missing_area / area)} of its area "
                        "(Select Unmatched shows them)")
        else:
            head.append(done + f"every face of the level lies on a rebuild (within {near} tiles)")
    elif asked:     # Rebuild Parts on, and no part is one a tool reads
        head.append("No part is one a tool reads, so nothing was rebuilt")
    else:
        head.append(f"{R._count(len(readable), 'part')} a tool reads, {_percent(sum(p.area for p in readable) / area)}"
                    " of its area (Rebuild Parts off: nothing was rebuilt)")
    rows = []
    for p in parts:
        count = f'{p.count} pieces, ' if p.count > 1 else ''
        line = f"{p.number}. {p.label}: {count}{R._count(len(p.faces), 'face')}, {p.shape(tile)}"
        if p.beside and not p.tool:
            line += ', beside ' + _and([f'{n} ({parts[n - 1].label.split(",")[0]})' for n in p.beside[:3]]
                                       + ([f'{len(p.beside) - 3} more'] if len(p.beside) > 3 else []))
        it = 'them' if p.count > 1 else 'it'
        if p.tool:
            line += f'. {p.tool}' + (f' ({p.why})' if p.kind == 'STRIP' and p.why else '')
        if rebuilt is None:
            if not p.tool:
                line += f': {p.why}'
        elif p.failed:
            line += f': {p.failed}'
        elif p.matched > 0:
            on = 'its rebuild' if p.by in p.pieces else p.by
            lie = 'lie' if p.count > 1 else 'lies'
            line += f": {'all' if p.matched >= 1 else _percent(p.matched)} of {it} {lie} on {on}"
            if p.matched < 1 and not p.tool:
                line += '; nothing rebuilds the rest yet'
        elif p.tool:
            line += ': none of it lies on its rebuild'
        else:
            line += f': nothing rebuilds {it} yet ({p.why})'
        rows.append((p.number, line, f"{p.number}. {p.label}, {R._count(len(p.faces), 'face')}: {_short(p, rebuilt)}"))
    notes = []
    if rebuilt is not None:
        for (part, made), stats in zip(rebuilt, back):
            if stats is None:
                continue
            mean, worst, share = stats
            if share < 0.9:
                notes.append(f"Part {part.number}'s rebuild lies {R._tiles(mean)} from the level on average (worst "
                             f"{R._fmt(worst)}): {_percent(share)} of it within {near}")
    return head, rows, notes


def _short(p, rebuilt):
    """A part's verdict in a few words, for its row in the sidebar."""
    if rebuilt is None:
        return p.tool.split(' (')[0] if p.tool else 'no tool reads it'
    if p.failed:
        return 'not rebuilt'
    if p.matched >= 1:
        return 'all rebuilt'
    if p.matched > 0:
        return f'{_percent(p.matched)} rebuilt'
    return 'its rebuild misses it' if p.tool else 'nothing rebuilds it'


def _and(items):
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


def _write_text(name, lines):
    text = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    text.clear()
    text.write('\n'.join(lines) + '\n')
    return text


# ---------------------------------------------------------------------------
# Operators and the sidebar
# ---------------------------------------------------------------------------

def _level(context):
    """The level mesh a survey reads: the mesh in Edit Mode, else the active mesh."""
    ob = context.edit_object or context.active_object
    return ob if ob is not None and ob.type == 'MESH' else None


class PS1_OT_survey_level(bpy.types.Operator):
    """Split the active level mesh (or the faces selected in it) into parts and name the tool that rebuilds each:
Revolve from Selection, Path from Strip, a Ground Region or Stairs. Then rebuild those parts live, in a collection of
their own, and measure how much of the level lies on them; what nothing rebuilds yet is listed with its size. The
level is not changed"""
    bl_idname = 'ps1.survey_level'
    bl_label = 'Survey Level'
    bl_options = {'REGISTER', 'UNDO'}

    # not `rebuild`: ux gives a tool with a `rebuild` setting the Adjust and Rebuild buttons of a built piece
    rebuild_parts: BoolProperty(name='Rebuild Parts', default=True,
                          description='Rebuild every part a tool reads, live, in a collection of its own, and measure '
                                      'how much of the level lies on them. Off: only split the level and name the '
                                      'parts')
    tolerance: FloatProperty(name='Near Enough (tiles)', default=0.0625, min=0.001, max=4.0, step=1, precision=4,
                             description='A face whose corners, edge middles and middle all lie this near a rebuilt '
                                         'surface counts as rebuilt (1/16 tile)')
    smallest: FloatProperty(name='Smallest Part (sq tiles)', default=1.0, min=0.0, max=1000.0, step=10,
                            description='Pieces of the level smaller than this are listed together as small pieces')
    most: IntProperty(name='Most Pieces', default=200, min=1, max=1000,
                      description='Rebuild at most this many parts, the largest first')

    @classmethod
    def poll(cls, context):
        if _level(context) is None:
            cls.poll_message_set('Select the level mesh (or Tab into it and select the faces to survey)')
            return False
        return True

    def execute(self, context):
        ob = _level(context)
        if ob is None:
            self.report({'WARNING'}, 'Select the level mesh to survey')
            return {'CANCELLED'}
        editing = context.mode == 'EDIT_MESH'
        if editing and not R._selected_count(ob):
            self.report({'WARNING'}, 'Select the faces to survey, or Tab out to survey the whole level')
            return {'CANCELLED'}
        if editing:
            ob.update_from_editmode()       # the face count and numbers stored are Edit Mode's, not the last saved
        try:
            context.view_layer.update()
        except (RuntimeError, AttributeError):
            pass
        tile = R._tile(context, ob)
        bm, _total = R.world_copy(context, ob, selected=editing)
        whole = R.world_copy(context, ob, selected=False)[0] if editing else None
        coll = None
        rebuilt = back = None
        try:
            level_tree = BVHTree.FromBMesh(whole if whole is not None else bm)
            parts = split(bm, tile, level_tree, self.smallest)
            if self.rebuild_parts and any(p.kind in TOOL for p in parts):
                if editing:
                    bpy.ops.object.mode_set(mode='OBJECT')
                coll = survey_collection(context, ob)
                rebuilt = rebuild(context, ob, parts, tile, self.most, coll)
                objects = [o for _p, made in rebuilt for o in made
                           if o.type in ('MESH', 'CURVE') and not o.hide_get() and not o.get('ps1_river_water')]
                surfaces, back_all = rebuilt_surfaces(context, objects, level_tree, tile, self.tolerance)
                try:
                    matched = match_faces(bm, surfaces, tile, self.tolerance)
                finally:
                    surfaces.free()
                score(parts, matched, objects, tile)
                stats = {o: s for o, s in zip(objects, back_all)}
                back = [_worst_of([stats.get(o) for o in made]) for _p, made in rebuilt]
            head, rows, notes = report(ob, parts, len(ob.data.polygons), tile, self.tolerance, rebuilt, coll, back,
                                       asked=self.rebuild_parts)
            lines = head + [line for _n, line, _short in rows] + notes
            source = bm.faces.layers.int.get(R.SOURCE_FACE)
            SURVEYS[ob.name] = dict(
                faces=len(ob.data.polygons), shape=_shape(ob), lines=lines, head=head,
                rows=[(n, short) for n, _line, short in rows],
                collection=coll.name if coll else '', token=coll.get('ps1_survey', '') if coll else '',
                parts=[(p.label, [f[source] for f in p.faces]) for p in parts],
                unmatched=sorted(f[source] for p in parts for f in p.faces if f not in p.on)
                if rebuilt is not None else [])
        finally:
            bm.free()
            if whole is not None:
                whole.free()
        # the level active and selected again, in the mode it was in
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for o in list(context.selected_objects):
            o.select_set(False)
        ob.select_set(True)
        context.view_layer.objects.active = ob
        if editing:
            bpy.ops.object.mode_set(mode='EDIT')
        _write_text(f'Survey of {ob.name}', lines)
        for line in lines:
            print('PS1 Survey:', line)
        self.report({'INFO'}, '; '.join(head)
                    + f"; the parts in Sidebar > Read a Reference Level and the text 'Survey of {ob.name}'")
        return {'FINISHED'}


def _shape(ob):
    """The level mesh's counts of faces, corners, edges and face corners: a survey's face numbers hold while they
    do."""
    me = ob.data
    return (len(me.polygons), len(me.vertices), len(me.edges), len(me.loops))


def rebuilds_there(data):
    """Whether the collection a survey rebuilt into is still the one it made (not deleted, nor brought back by Undo
    as an earlier survey's of the same name)."""
    coll = bpy.data.collections.get(data['collection']) if data['collection'] else None
    return coll is not None and coll.get('ps1_survey') == data.get('token')


def out_of_reach(context, ob):
    """Why the faces of the level `ob` cannot be selected in its Edit Mode here, or ''."""
    if context.view_layer.objects.get(ob.name) != ob:
        return (f'{ob.name} is not in this view layer (it is in another scene, or in a collection unticked in the '
                'Outliner)')
    if ob.hide_viewport:
        return f'{ob.name} is disabled in viewports (the screen icon in the Outliner): turn it on to see its faces'
    if not ob.is_editable or not ob.data.is_editable:
        return f'{ob.name} is linked from another file, so its faces cannot be selected here'
    return ''


def _worst_of(stats):
    stats = [s for s in stats if s is not None]
    if not stats:
        return None
    return min(stats, key=lambda s: s[2])


class PS1_OT_survey_select(bpy.types.Operator):
    """Select the faces of one part of the level's last survey (0: every face no rebuild covers), in the level's Edit
Mode, to see them"""
    bl_idname = 'ps1.survey_select'
    bl_label = 'Select Survey Part'
    bl_options = {'REGISTER', 'UNDO'}

    part: IntProperty(name='Part', default=0, min=0, max=100000,
                      description="The part's number in the survey; 0: every face that lies on no rebuild")
    level: StringProperty(name='Level', default='', options={'HIDDEN'},
                          description='The surveyed level (the active object, or the level it was read from, when '
                                      'empty)')

    @classmethod
    def poll(cls, context):
        if surveyed(context) is None:
            cls.poll_message_set('Survey the level first (Survey Level)')
            return False
        return True

    def execute(self, context):
        ob = bpy.data.objects.get(self.level) if self.level else surveyed(context)
        data = SURVEYS.get(ob.name) if ob is not None else None
        if data is None:
            self.report({'WARNING'}, 'Survey the level first (Survey Level)')
            return {'CANCELLED'}
        why = out_of_reach(context, ob) if ob.type == 'MESH' else ''
        if why:
            self.report({'WARNING'}, why)
            return {'CANCELLED'}
        if ob.mode == 'EDIT':
            ob.update_from_editmode()       # Edit Mode's faces: a face deleted there changes the numbers
        if ob.type != 'MESH' or _shape(ob) != data.get('shape', _shape(ob)) or len(ob.data.polygons) != data['faces']:
            self.report({'WARNING'}, f'{ob.name} has changed since it was surveyed: survey it again')
            return {'CANCELLED'}
        if self.part > len(data['parts']):
            self.report({'WARNING'}, f"The survey has {len(data['parts'])} parts")
            return {'CANCELLED'}
        if self.part == 0 and data['collection'] and not rebuilds_there(data):
            self.report({'WARNING'}, 'The rebuilds this survey measured are gone (undone or deleted): survey again')
            return {'CANCELLED'}
        chosen = set(data['unmatched'] if self.part == 0 else data['parts'][self.part - 1][1])
        if not chosen and self.part == 0:
            self.report({'INFO'}, f'Every face of {ob.name} lies on a rebuild: nothing to select')
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for o in list(context.selected_objects):
            o.select_set(False)
        if ob.hide_get():
            ob.hide_set(False)
        ob.select_set(True)
        context.view_layer.objects.active = ob
        me = ob.data
        corners, sides = set(), set()
        for poly in me.polygons:
            poly.select = poly.index in chosen
            if poly.select:
                corners.update(poly.vertices)
                sides.update(poly.edge_keys)
        for v in me.vertices:
            v.select = v.index in corners
        for e in me.edges:
            e.select = e.key in sides
        me.update()
        try:
            bpy.ops.object.mode_set(mode='EDIT')
        except RuntimeError as exc:         # hidden by its collection, say: said, not a traceback
            self.report({'WARNING'}, f"{ob.name}'s faces are selected, but it cannot be edited here: "
                        f"{str(exc).strip().splitlines()[-1]}")
            return {'FINISHED'}
        context.tool_settings.mesh_select_mode = (False, False, True)
        what = 'faces on no rebuild' if self.part == 0 else data['parts'][self.part - 1][0]
        self.report({'INFO'}, f"{R._count(len(chosen), 'face')} selected in {ob.name}: {what}")
        return {'FINISHED'}


def surveyed(context):
    """The surveyed level the sidebar shows: the active object, or the level a rebuild was read from."""
    ob = context.edit_object or context.active_object
    if ob is None:
        return None
    if ob.name in SURVEYS:
        return ob
    name = ob.get('ps1_read_from')
    if isinstance(name, str) and name in SURVEYS:
        return context.view_layer.objects.get(name)     # a level in this view layer, not one of that name
    return None                                          # in another scene


def draw(layout, context, rows=12):
    """The last survey of the level in view, in the Read a Reference Level panel: its summary, Select Unmatched, and
    a row for each of its largest parts, whose button selects the part's faces."""
    ob = surveyed(context)
    if ob is None:
        return
    data = SURVEYS[ob.name]
    box = layout.box()
    box.label(text=f'Survey of {ob.name}', icon='VIEWZOOM')
    for line in data['head']:
        for part in R._wrapped(line):
            box.label(text=part)
    gone = data['collection'] and not rebuilds_there(data)
    if gone:
        box.label(text='Its rebuilds are gone (undone or deleted): survey again', icon='ERROR')
    if data['unmatched'] and not gone:
        op = box.operator('ps1.survey_select', text='Select Unmatched', icon='RESTRICT_SELECT_OFF')
        op.part = 0
        op.level = ob.name
    col = box.column(align=True)
    for number, short in data['rows'][:rows]:
        row = col.row(align=True)
        op = row.operator('ps1.survey_select', text='', icon='RESTRICT_SELECT_OFF')
        op.part = number
        op.level = ob.name
        row.label(text=short)
    if len(data['rows']) > rows:
        col.label(text=f"and {R._count(len(data['rows']) - rows, 'smaller part')}")
    box.label(text=f"The whole report: Text Editor, 'Survey of {ob.name}'")


CLASSES = (PS1_OT_survey_level, PS1_OT_survey_select)


@bpy.app.handlers.persistent
def forget_surveys(*_args):
    """Another file's surveys are not this one's, though its level may have the same name."""
    SURVEYS.clear()


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    if forget_surveys not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(forget_surveys)


def unregister():
    if forget_surveys in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(forget_surveys)
    SURVEYS.clear()
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
