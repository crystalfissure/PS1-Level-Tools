# SPDX-License-Identifier: GPL-3.0-or-later
"""Read a reference level: measure a part of an imported level and rebuild it as live pieces.

Open a level mesh in Blender (a corpus Near region, a rip, or any mesh), Tab into Edit Mode and select the faces of
the part to study:

- Measure Selection: its size, the heights its floors stand at, its edge lengths and its kinds of face in tiles, how
  much of it lies on the lattice, and whether it reads as a revolved shell or a strip (and which tool rebuilds it).
- Revolve from Selection: a revolved shell (a tree, tower, hut or pillar) read ring by ring, foot to top, into a Live
  Revolve Profile standing where it stands: its sides, the turn of its corners, the radius and height of each ring,
  and its lean.
- Path from Strip: a strip of faces (a walkway, the top of a ledge, a river bed) read into a live Path, Ledge or
  River Channel on a guide along its middle: one guide point a row, its width at each, its rows and its faces across.
- Compare with Reference: how far a rebuild is from the reference faces, both ways, in tiles, and their face counts.

The reference is only read, never changed: each tool works on a copy of the selected faces in world space with the
corners welded (a rip stores each face's corners apart). The two rebuilders make a new object and leave Edit Mode, as
the other builders that start a live piece do; F9 adjusts them. Nothing is attached to the reference: Bake and Join
does not weld a rebuild into it."""
import math

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import contract, mesh_audit
from . import edit_common as E
from .package import core

WELD = 1e-4             # tiles: corners nearer than this are one vertex (a rip stores each face's corners apart)
LEVEL = 1.0 / 64.0      # tiles: floor heights nearer than this are one level
FLAT = 0.985            # a face whose normal is this near straight up (about 10 degrees) is a floor or a top
WALKABLE = 32.8         # degrees: the steepest slope Spyro walks up (spyro_motion.WALKABLE)
ON_AXIS = 0.08          # tiles: a lone point this near the axis is the shell's tip (a cone's point, a dome's top)
UNEVEN = 1.25           # a ring's widest gap between neighbouring points, in even steps, past which Measure does
                        # not call it a revolved ring (a rectangle's corners lie on a circle too, but two of its gaps
                        # are wide: 1.41 steps at 2 by 1); the rough rocks' rings reach 1.12

SOURCE_FACE = 'ps1_source_face'     # on a world_copy's faces: the face's index in the object it was copied from

# What each tool read last, for the sidebar (the panel draws these lines; nothing is measured while it draws)
LAST = {}


class Unreadable(Exception):
    """Why the selection cannot be read as the shape asked for (reported as a warning; nothing is made)."""


# ---------------------------------------------------------------------------
# A copy of the selected faces in world space
# ---------------------------------------------------------------------------

def _tile(context, ob=None):
    t = None
    if ob is not None:
        try:
            t = float(ob.get('ps1_piece_tile', 0.0)) or None
        except (TypeError, ValueError):
            t = None
    return t or core().tile_size(context)


def world_copy(context, ob, selected=True, evaluated=False):
    """(bmesh, face count of the source it was read from): `ob`'s faces in world space, corners welded, facing as the
    object shows them (a mirrored object's are turned back over). In Edit Mode the selected faces (all of them when
    `selected` is off); in Object Mode the faces selected when it was last edited, or every face when none is or
    `selected` is off. `evaluated`: the object as modifiers and live nodes leave it (a live piece). The caller frees
    the bmesh."""
    tile = _tile(context, ob)
    if ob.mode == 'EDIT' and ob.type == 'MESH' and not evaluated:
        bm = bmesh.from_edit_mesh(ob.data).copy()
    else:
        bm = bmesh.new()
        if evaluated:
            graph = context.evaluated_depsgraph_get()
            ev = ob.evaluated_get(graph)
            me = ev.to_mesh()
            try:
                if me is not None:
                    bm.from_mesh(me)
            finally:
                ev.to_mesh_clear()
        elif ob.type == 'MESH':
            bm.from_mesh(ob.data)
    total = len(bm.faces)
    source = bm.faces.layers.int.new(SOURCE_FACE)          # each face's index in the object, for Select Unmatched
    for f in bm.faces:
        f[source] = f.index
    if selected and not evaluated:
        chosen = [f for f in bm.faces if f.select and not f.hide]
        if chosen and len(chosen) < total:
            keep = set(chosen)
            bmesh.ops.delete(bm, geom=[f for f in bm.faces if f not in keep], context='FACES')
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context='VERTS')
    mesh_audit.to_world(bm, ob.matrix_world)
    _drop_downward_twins(bm, WELD * tile)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=WELD * tile)
    bm.normal_update()
    bm.verts.index_update()
    bm.faces.index_update()
    bm.edges.index_update()
    return bm, total


def _drop_downward_twins(bm, near):
    """A rip stores a two-sided face as two faces back to back, and welding keeps whichever was stored first:
    a floor stored back face first read as an underside. Each face that faces down, with a twin on the same corners
    that faces up, is dropped first (its corners stay, for the weld to join), so a two-sided floor reads as a floor.
    Two-sided walls keep the face stored first, as before."""
    from mathutils.kdtree import KDTree
    bm.normal_update()
    faces = [f for f in bm.faces if abs(f.normal.z) > 0.1]
    if not any(f.normal.z < 0.0 for f in faces) or not any(f.normal.z > 0.0 for f in faces):
        return
    middles = [f.calc_center_median() for f in faces]
    tree = KDTree(len(faces))
    for i, c in enumerate(middles):
        tree.insert(c, i)
    tree.balance()
    drop = []
    for i, f in enumerate(faces):
        if f.normal.z >= 0.0:
            continue
        for _co, j, _d in tree.find_range(middles[i], near):
            g = faces[j]
            if (g.normal.z > 0.0 and len(g.verts) == len(f.verts)
                    and all(any((v.co - w.co).length <= near for w in g.verts) for v in f.verts)):
                drop.append(f)
                break
    if drop:
        bmesh.ops.delete(bm, geom=drop, context='FACES_ONLY')


def _edit_source(context):
    """The one mesh in Edit Mode, or None."""
    ob = context.edit_object
    return ob if ob is not None and ob.type == 'MESH' else None


def _selected_count(ob):
    bm = bmesh.from_edit_mesh(ob.data)
    return sum(1 for f in bm.faces if f.select and not f.hide)


# ---------------------------------------------------------------------------
# Measure
# ---------------------------------------------------------------------------

def _clusters(values, weights, tol):
    """[(value, weight)] of 1-D values grouped where neighbours are within `tol`, heaviest first."""
    pairs = sorted(zip(values, weights))
    groups = []
    for v, w in pairs:
        if groups and v - groups[-1][2] <= tol:
            g = groups[-1]
            g[0] += v * w
            g[1] += w
            g[2] = v
        else:
            groups.append([v * w, w, v])
    out = [(g[0] / g[1] if g[1] else g[2], g[1]) for g in groups]
    return sorted(out, key=lambda vw: -vw[1])


def _fmt(x, places=3):
    """A length in tiles, short: 1, 0.5, 2.125, 0.333."""
    s = f"{x:.{places}f}".rstrip('0').rstrip('.')
    return '0' if s in ('', '-0') else s


def _tiles(x, places=3):
    """A length with its unit: 1 tile, 0.5 tiles, 2 tiles."""
    s = _fmt(x, places)
    return s + (' tile' if s == '1' else ' tiles')


def _count(n, word):
    """3 rows, 1 row."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def measure(bm, tile, quantum=0.0):
    """What a reader wants to know about the faces of `bm` (world space, welded): a dict, and its lines for the
    sidebar and the report. Lengths in tiles."""
    faces = list(bm.faces)
    if not faces:
        raise Unreadable('Nothing to measure: select some faces (Face Select, 3)')
    kinds = {3: 0, 4: 0}
    ngons = 0
    for f in faces:
        n = len(f.verts)
        if n in kinds:
            kinds[n] += 1
        else:
            ngons += 1
    xs = [v.co.x for v in bm.verts]
    ys = [v.co.y for v in bm.verts]
    zs = [v.co.z for v in bm.verts]
    size = ((max(xs) - min(xs)) / tile, (max(ys) - min(ys)) / tile, (max(zs) - min(zs)) / tile)
    base, top = min(zs) / tile, max(zs) / tile
    open_edges = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    shared = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    # floors and tops: their heights, by area
    floor_z, floor_w, steep, walk = [], [], 0, 0
    limit = math.cos(math.radians(WALKABLE))
    for f in faces:
        nz = f.normal.z
        if nz >= FLAT:
            floor_z.append(f.calc_center_median().z / tile)
            floor_w.append(f.calc_area())
        if nz > 0.05:
            if nz >= limit:
                walk += 1
            else:
                steep += 1
    levels = _clusters(floor_z, floor_w, LEVEL) if floor_z else []
    area = sum(floor_w) or 1.0
    levels = [(z, w / area) for z, w in levels]
    # edge lengths, to the nearest 1/16 tile
    lengths = [e.calc_length() / tile for e in bm.edges]
    lengths.sort()
    median = lengths[len(lengths) // 2] if lengths else 0.0
    counts = {}
    for x in lengths:
        k = round(x * 16) / 16
        counts[k] = counts.get(k, 0) + 1
    common = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    # the lattice: how many coordinates sit on it
    on = None
    if quantum and quantum > 0:
        hits = 0
        for v in bm.verts:
            for c in v.co:
                q = c / quantum
                hits += abs(q - round(q)) < 0.02
        on = hits / (3 * len(bm.verts)) if bm.verts else None
    info = dict(faces=len(faces), quads=kinds[4], tris=kinds[3], ngons=ngons, verts=len(bm.verts),
                edges=len(bm.edges), open_edges=open_edges, shared_edges=shared, size=size, base=base, top=top,
                levels=levels, median_edge=median, common_edges=common, on_lattice=on, walkable=walk, steep=steep)
    flat = _fmt(base) == _fmt(top)
    lines = [f"{len(faces)} faces: {kinds[4]} quads, {kinds[3]} triangles" + (f", {ngons} n-gons" if ngons else ''),
             f"Size {_fmt(size[0], 2)} x {_fmt(size[1], 2)} x {_fmt(size[2], 2)} tiles; "
             + (f"at {_tiles(base)} high" if flat else f"from {_fmt(base)} to {_tiles(top)} high")]
    if levels and not flat:                       # a flat selection's one floor is the height just given
        shown = sorted(levels[:6])
        steps = [b[0] - a[0] for a, b in zip(shown, shown[1:])]
        lines.append("Floors at " + (_tiles(shown[0][0]) if len(shown) == 1 else
                                     ", ".join(_fmt(z) for z, _w in shown) + " tiles")
                     + (f" (steps {', '.join(_fmt(s) for s in steps)})" if steps else ''))
    if common:
        lines.append(f"Edges: median {_tiles(median)}; most often "
                     + ", ".join(f"{_fmt(k)} ({100 * n / len(lengths):.0f}%)" for k, n in common))
    if walk or steep:
        lines.append(f"Upward faces: {walk} walkable, {steep} steeper than Spyro walks ({WALKABLE:g} degrees)")
    lines.append(f"{open_edges} open edges" + (f", {shared} edges on three or more faces" if shared else ''))
    if on is not None:
        lines.append(f"On the lattice ({_fmt(quantum, 4)}): {100 * on:.0f}% of coordinates")
    return info, lines


# ---------------------------------------------------------------------------
# A revolved shell, ring by ring
# ---------------------------------------------------------------------------

class _Union:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, i):
        p = self.parent
        while p[i] != i:
            p[i] = p[p[i]]
            i = p[i]
        return i

    def join(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _circle(points):
    """(cx, cy) of the circle through 2-D points, least squares (Kasa); None when they are in a line."""
    n = len(points)
    if n < 3:
        return None
    sx = sy = sxx = syy = sxy = sxz = syz = sz = 0.0
    for x, y in points:
        z = x * x + y * y
        sx += x
        sy += y
        sxx += x * x
        syy += y * y
        sxy += x * y
        sxz += x * z
        syz += y * z
        sz += z
    # [sxx sxy sx][D]   [-sxz]
    # [sxy syy sy][E] = [-syz]
    # [sx  sy  n ][F]   [-sz ]
    import numpy as np
    A = np.array([[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, n]], dtype=float)
    b = -np.array([sxz, syz, sz], dtype=float)
    try:
        D, E, _F = np.linalg.solve(A, b)
    except np.linalg.LinAlgError:
        return None
    if not (math.isfinite(D) and math.isfinite(E)):
        return None
    return -D / 2.0, -E / 2.0


def _ring_corners(co, ring, cx, cy):
    """The points of a ring (indices into `co`) that are its corners, round the axis at (cx, cy): a point lying on
    the straight line between its neighbours round the ring is on a side, not a corner. The ring keeps them all when
    its corners are no rounder than they are (a rough rock's ring has a point on that line by chance), when it has
    fewer than four, or when fewer than three would be left."""
    if len(ring) < 4:
        return ring

    def out_of_round(ids):
        d = [math.hypot(co[i][0] - cx, co[i][1] - cy) for i in ids]
        r = sum(d) / len(d)
        return max(abs(x - r) for x in d) / r if r > 1e-12 else 0.0
    order = sorted(ring, key=lambda i: math.atan2(co[i][1] - cy, co[i][0] - cx))
    n = len(order)
    keep = []
    for j, i in enumerate(order):
        a, p, b = co[order[j - 1]], co[i], co[order[(j + 1) % n]]
        chord = math.hypot(b[0] - a[0], b[1] - a[1])
        off = abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / chord if chord > 1e-12 else 1.0
        if off > 0.01 * chord + 1e-6:
            keep.append(i)
    if len(keep) < 3 or len(keep) == len(ring) or out_of_round(keep) >= 0.5 * out_of_round(ring):
        return ring
    return keep


def stands_round(points, tile):
    """Whether points (world) stand as a revolved shell round an upright axis can: at least a quarter tile tall, and
    not long and narrow seen from above (Measure Selection and Survey Level judge a shell by this first)."""
    points = list(points)
    if not points:
        return False
    xs, ys, zs = ([c[i] for c in points] for i in range(3))
    wide, deep = max(xs) - min(xs), max(ys) - min(ys)
    return max(zs) - min(zs) >= 0.25 * tile and min(wide, deep) >= 0.4 * max(wide, deep)


class Shell:
    """A revolved shell read from faces: the profile [(radius, height)] in tiles, drawn foot to top as Live Revolve
    Profile draws it (its direction decides which way each strip faces), and what goes with it."""

    def __init__(self):
        self.profile = []
        self.sides = 0
        self.rotation = 0.0         # degrees
        self.base = Vector()        # world: the axis at the profile's height 0
        self.lean = 0.0             # the Revolve group's Lean and Lean Direction (degrees)
        self.lean_direction = 0.0
        self.rings = []             # (point count, radius, height) as read, in profile order
        self.uneven = 1.0           # a ring's widest gap between neighbouring points, in even steps (1: even)
        self.notes = []
        self.coverage = 1.0         # share of the selection's area the profile accounts for
        self.out_of_round = 0.0     # the worst ring's points off its circle, as a share of its radius
        self.counts = {}            # side count: rings with that many points


def read_shell(bm, tile, sides=0, simplify=0.0):
    """Read the faces of `bm` (world space, welded) as one revolved shell round an upright axis. Raises Unreadable
    with what to select instead when they are not one."""
    import numpy as np
    verts = list(bm.verts)
    if len(verts) < 3 or not bm.faces:
        raise Unreadable('Select the faces of one revolved shape (a tree, tower, hut or pillar): at least a ring of '
                         'faces')
    co = np.array([v.co[:] for v in verts], dtype=float)
    index = {v: i for i, v in enumerate(verts)}
    cx, cy = co[:, 0].mean(), co[:, 1].mean()

    # Ring edges run round the axis, the others along the profile. Diagonals of split quads would join two rings,
    # so triangles are paired back into quads first (on this copy).
    tris = [f for f in bm.faces if len(f.verts) == 3]
    if tris:
        bmesh.ops.join_triangles(bm, faces=tris, angle_face_threshold=math.radians(40),
                                 angle_shape_threshold=math.radians(60))
        bm.normal_update()
    edges = [(index[e.verts[0]], index[e.verts[1]]) for e in bm.edges]
    near = ON_AXIS * tile
    z0 = float(co[:, 2].min())
    # the axis as first guessed: upright through the middle of every point (a regular ring's points centre on it)
    ax, ay, kx, ky = cx, cy, 0.0, 0.0
    for _pass in range(2):
        # A ring edge runs round the axis more than along the profile. On the second pass the axis is the one the
        # first fitted, so a leaning shell's upper rings are judged round their own middle.
        union = _Union(len(verts))
        along = []
        for a, b in edges:
            pa, pb = co[a], co[b]
            mz = 0.5 * (pa[2] + pb[2])
            mx = 0.5 * (pa[0] + pb[0]) - (ax + kx * (mz - z0))
            my = 0.5 * (pa[1] + pb[1]) - (ay + ky * (mz - z0))
            rl = math.hypot(mx, my)
            d = pb - pa
            length = float(np.linalg.norm(d))
            if length < 1e-12:
                continue
            if rl > near:
                tang = abs(d[0] * -my / rl + d[1] * mx / rl)
                merid = math.sqrt(max(length * length - tang * tang, 0.0))
                if tang > merid:
                    union.join(a, b)
                    continue
            along.append((a, b))
        labels = [union.find(i) for i in range(len(verts))]
        groups = {}
        for i, g in enumerate(labels):
            groups.setdefault(g, []).append(i)
        keys = sorted(groups)
        ring_of = {g: k for k, g in enumerate(keys)}
        members = [groups[g] for g in keys]
        nring = len(members)

        # each ring's centre: the circle through its points
        centres, heights, counts = [], [], []
        for m in members:
            pts = co[m]
            heights.append(float(pts[:, 2].mean()))
            counts.append(len(m))
            c = _circle([(p[0], p[1]) for p in pts]) if len(m) >= 3 else None
            centres.append(c)
        full = [k for k in range(nring) if centres[k] is not None]
        if not full:
            raise Unreadable('No ring of three or more points goes round an upright axis: select the faces of one '
                             'revolved shape (a tree, tower, hut or pillar), standing upright')
        # the axis: a line through the ring centres (it leans when they drift with height), weighted by ring size
        w = np.array([counts[k] for k in full], dtype=float)
        zc = np.array([heights[k] for k in full])
        xc = np.array([centres[k][0] for k in full])
        yc = np.array([centres[k][1] for k in full])
        z0 = float(min(heights))
        if len(full) >= 2 and float(zc.max() - zc.min()) > 0.25 * tile:
            A = np.stack([np.ones_like(zc), zc - z0], axis=1) * w[:, None]
            (ax, kx), *_ = np.linalg.lstsq(A, xc * w, rcond=None)
            (ay, ky), *_ = np.linalg.lstsq(A, yc * w, rcond=None)
            ax, ay, kx, ky = float(ax), float(ay), float(kx), float(ky)
        else:
            ax, ay = float((xc * w).sum() / w.sum()), float((yc * w).sum() / w.sum())
            kx = ky = 0.0
        if abs(kx) < 1e-9 and abs(ky) < 1e-9:
            break                   # upright: the first pass already judged every edge round this axis

    # A ring's points along a straight side between two of its corners (a square tower whose walls are split
    # into two or more quads) are not corners: the ring is read by its corners, with as many sides as it has corners,
    # at their radius. Every point counted, it was read as a round ring of 8 or 16 sides at their mean radius, and
    # its rebuild missed the walls. Only a ring of walls (most of its points on faces steeper than about 37 degrees):
    # the square rings of a grid of ground, nested round its middle, are no tower's
    steep = {index[v] for f in bm.faces if abs(f.normal.z) < 0.8 for v in f.verts}
    members = [_ring_corners(co, m, ax + kx * (heights[k] - z0), ay + ky * (heights[k] - z0))
               if 2 * sum(i in steep for i in m) >= len(m) else m for k, m in enumerate(members)]
    counts = [len(m) for m in members]

    def axis_at(z):
        return ax + kx * (z - z0), ay + ky * (z - z0)

    radii_all = []
    worst = 0.0
    uneven = 1.0                # the widest gap between a ring's neighbouring points, in even steps (1: even)
    spread = 0.0
    radii = []
    for k, m in enumerate(members):
        px, py = axis_at(heights[k])
        d = np.hypot(co[m, 0] - px, co[m, 1] - py)
        r = float(d.mean())
        radii.append(r)
        if counts[k] >= 3:
            radii_all.append(r)
            if r > near:
                worst = max(worst, float(np.abs(d - r).max()) / r)
                turns = np.sort(np.arctan2(co[m, 1] - py, co[m, 0] - px))
                gaps = np.diff(np.concatenate([turns, turns[:1] + 2.0 * math.pi]))
                uneven = max(uneven, float(gaps.max()) * counts[k] / (2.0 * math.pi))
            if centres[k] is not None:
                spread = max(spread, math.hypot(centres[k][0] - px, centres[k][1] - py))
    typical = float(np.median(radii_all)) if radii_all else 0.0
    if spread > max(0.25 * tile, 0.2 * typical):
        raise Unreadable(f'The rings are not round one axis (their centres are up to {spread / tile:.2g} tiles '
                         'apart): select the faces of one revolved shape only')

    # the rings in order along the profile: a mesh edge along the profile joins two rings
    links = {}
    for a, b in along:
        ra, rb = ring_of[labels[a]], ring_of[labels[b]]
        if ra != rb:
            key = (min(ra, rb), max(ra, rb))
            links[key] = links.get(key, 0) + 1
    nbr = {k: set() for k in range(nring)}
    for a, b in links:
        nbr[a].add(b)
        nbr[b].add(a)
    # A lone point is the shell's tip (a cone's point, the middle of a flat top) when it is near the axis: nearer
    # than half the ring beside it, as a rough rock's rings put their middle a little off the axis. Any other lone
    # point is not a ring (a stray corner, a seam of a fan) and the profile leaves it out.
    for k in range(nring):
        if counts[k] < 3:
            beside = [radii[n] for n in nbr[k] if counts[n] >= 3]
            if radii[k] <= max(near, 0.5 * min(beside)) if beside else radii[k] <= near:
                radii[k] = 0.0
    branched = [k for k in range(nring) if len(nbr[k]) > 2]
    if branched:
        k = branched[0]
        raise Unreadable(f'The ring at {heights[k] / tile:.3g} tiles meets {len(nbr[k])} others, so this is not one '
                         'shell turned round an axis: select one revolved shape (its trunk and canopy, or its walls '
                         'and roof)')

    # which faces lie between which rings, and the area each accounts for
    seg_faces = {}
    caps = {}
    total_area = 0.0
    loose_area = 0.0
    for f in bm.faces:
        a = f.calc_area()
        total_area += a
        rs = {ring_of[labels[index[v]]] for v in f.verts}
        if len(rs) == 1:
            caps.setdefault(next(iter(rs)), []).append(f)
        elif len(rs) == 2:
            p, q = sorted(rs)
            if (p, q) in links:
                seg_faces.setdefault((p, q), []).append(f)
            else:
                loose_area += a
        else:
            loose_area += a

    # chains of rings (one per separate shell), each a path through the ring graph
    seen, chains = set(), []
    for start in range(nring):
        if start in seen or len(nbr[start]) > 1:
            continue
        chain, prev, cur = [], None, start
        while cur is not None and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            nxt = [n for n in nbr[cur] if n != prev and n not in seen]
            prev, cur = cur, (nxt[0] if nxt else None)
        chains.append(chain)
    if len(seen) < nring:
        raise Unreadable('The rings close into a loop (a torus or a ring with no ends): select a shape that runs '
                         'from a foot to a top, such as a tower, tree or hut')
    # lone points that are not tips, and rings no face uses, are left out
    used = set()
    for p, q in seg_faces:
        used.update((p, q))
    used.update(caps)
    chains = [[k for k in c if k in used and (counts[k] >= 3 or radii[k] == 0.0)] for c in chains]
    chains = [c for c in chains if c]
    if not chains:
        raise Unreadable('No faces run between the rings: select the faces of one revolved shape')

    def facing(points, faces_between):
        """How well a profile drawn through `points` faces the way the reference faces do (area-weighted)."""
        score = 0.0
        for (r1, z1, k1), (r2, z2, k2) in zip(points, points[1:]):
            er, ez = (z2 - z1), -(r2 - r1)          # Live Revolve Profile: rising faces out, inward faces up
            el = math.hypot(er, ez)
            if el < 1e-12:
                continue
            er, ez = er / el, ez / el
            for f in faces_between(k1, k2):
                c = f.calc_center_median()
                px, py = axis_at(c.z)
                ux, uy = c.x - px, c.y - py
                ul = math.hypot(ux, uy)
                if ul < 1e-12:
                    continue
                n = f.normal
                score += f.calc_area() * ((n.x * ux + n.y * uy) / ul * er + n.z * ez)
        return score

    def between(k1, k2):
        if k1 == 'tip' or k2 == 'tip':
            k = k2 if k1 == 'tip' else k1
            return caps.get(k, ())
        return seg_faces.get((min(k1, k2), max(k1, k2)), ())

    pieces = []
    for chain in chains:
        best = None
        for order in (chain, chain[::-1]):
            pts = [(radii[k], heights[k], k) for k in order]
            # a ring closed by faces lying in it (a flat top or underside) runs in to the axis
            if order[-1] in caps and radii[order[-1]] > 0.0:
                pts.append((0.0, heights[order[-1]], 'tip'))
            if order[0] in caps and radii[order[0]] > 0.0 and len(order) > 1:
                pts.insert(0, (0.0, heights[order[0]], 'tip'))
            if len(order) == 1 and order[0] in caps and radii[order[0]] > 0.0:
                pts = [(radii[order[0]], heights[order[0]], order[0]), (0.0, heights[order[0]], 'tip')]
            score = facing(pts, between)
            if best is None or score > best[0] + 1e-9:
                best = (score, pts)
        pieces.append(best[1])
    pieces.sort(key=lambda pts: pts[0][1])
    points = [p for pts in pieces for p in pts]
    if len(pieces) > 1:
        shell_note = f'{len(pieces)} separate shells joined foot to top (a band of faces joins each to the next)'
    else:
        shell_note = ''

    shell = Shell()
    shell.counts = {}
    for k in range(nring):
        if counts[k] >= 3:
            shell.counts[counts[k]] = shell.counts.get(counts[k], 0) + 1
    measured_sides = max(shell.counts, key=lambda c: (shell.counts[c], c)) if shell.counts else 8
    shell.sides = sides or measured_sides
    # Rings on the last straight run in to the axis (a flat top's or a cone's, at either end) are the ones Revolve
    # Profile makes itself on a segment reaching the axis (ring-step, about a tile apart): left out, as its own
    # segment to the axis remakes them
    points, dropped = _runs_to_tips(points, 0.004 * tile)
    if simplify > 0.0:
        points = _simplify(points, simplify * tile)
    shell.profile = [(round(r / tile, 4), round((z - z0) / tile, 4)) for r, z, _k in points]
    shell.rings = [(counts[k] if k != 'tip' else 1, r / tile, (z - z0) / tile) for r, z, k in points]
    px, py = axis_at(z0)
    shell.base = Vector((px, py, z0))
    # the turn of the corners: the mean, over the rings with that many points, of each point's angle times sides
    sx = sy = 0.0
    ring_turns = []
    for k in range(nring):
        if counts[k] != measured_sides or radii[k] <= near:
            continue
        cxk, cyk = axis_at(heights[k])
        rsx = rsy = 0.0
        for i in members[k]:
            ang = math.atan2(co[i, 1] - cyk, co[i, 0] - cxk) * measured_sides
            rsx += math.cos(ang)
            rsy += math.sin(ang)
        sx += rsx
        sy += rsy
        ring_turns.append(math.atan2(rsy, rsx))
    step = 360.0 / measured_sides
    turn = math.degrees(math.atan2(sy, sx)) / measured_sides if (sx or sy) else 0.0
    turn = round(turn % step, 3)
    shell.rotation = 0.0 if turn >= step - 1e-3 else turn          # a whole step round is no turn at all
    if ring_turns:
        mean = math.atan2(sy, sx)
        twist = max(abs(math.degrees(math.atan2(math.sin(a - mean), math.cos(a - mean)))) / measured_sides
                    for a in ring_turns)
        if twist > 3.0:
            shell.notes.append(f'its rings are turned against each other by up to {twist:.0f} degrees; built with '
                               'their corners in line')
    # the lean: the axis drifts kx, ky a unit of height; Revolve's Lean is the top's drift over the widest radius
    height = max(z for _r, z in shell.profile) if shell.profile else 0.0
    widest = max(r for r, _z in shell.profile) if shell.profile else 0.0
    drift = math.hypot(kx, ky) * height            # tiles: z is in tiles, k in units per unit
    if drift > 0.05 and widest > 0.0:
        lean = drift / widest
        if drift > height:
            shell.notes.append('it leans more than 45 degrees; Lean can lean it 45 at most')
        shell.lean = round(min(lean, 0.9), 4)
        shell.lean_direction = round(math.degrees(math.atan2(ky, kx)), 2)
        if lean > 0.9:
            shell.notes.append(f'it leans {lean:.2g} of its widest radius; Lean stops at 0.9')
    shell.out_of_round = worst
    shell.uneven = uneven
    shell.coverage = 1.0 - loose_area / total_area if total_area > 0 else 0.0
    if worst > 0.05:
        shell.notes.append(f'its rings are up to {100 * worst:.0f}% out of round (Rock > Irregular roughens a shell)')
    if uneven > UNEVEN:
        shell.notes.append(f"its rings' points are not evenly round it (a gap {uneven:.1f} times the even step): "
                           'select all the way round one revolved shape')
    if len(shell.counts) > 1:
        shell.notes.append('its rings have ' + ', '.join(str(c) for c in sorted(shell.counts))
                           + f' points; built with {shell.sides} sides')
    elif sides and sides != measured_sides:
        shell.notes.append(f'built with {sides} sides (it has {measured_sides})')
    if dropped:
        shell.notes.append(f'{dropped} ring{"s" if dropped != 1 else ""} stepping in to the axis left to Revolve '
                           'Profile, which makes its own')
    if shell_note:
        shell.notes.append(shell_note)
    if shell.coverage < 0.97:
        shell.notes.append(f'{100 * (1 - shell.coverage):.0f}% of the selected area lies off the rings and is not '
                           'rebuilt')
    if len(shell.profile) < 2:
        raise Unreadable('Only one ring was found: select the faces round the shape, from its foot to its top')
    return shell


def _off_line(a, p, b):
    """Distance of profile point p from the segment a-b (radius, height)."""
    ax, az = a[0], a[1]
    bx, bz = b[0], b[1]
    dx, dz = bx - ax, bz - az
    ll = dx * dx + dz * dz
    if ll < 1e-18:
        return math.hypot(p[0] - ax, p[1] - az)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - az) * dz) / ll))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (az + t * dz))


def _runs_to_tips(points, tol):
    """(points, how many left out): at each end that is a tip on the axis (radius 0), the points between it and the
    corner the straight run to it starts from are left out."""
    def run(pts):
        if len(pts) < 3 or pts[-1][0] > 1e-9:
            return pts, 0
        tip = pts[-1]
        corner = len(pts) - 2
        j = len(pts) - 3
        while j >= 0 and all(_off_line(pts[j], pts[m], tip) < tol for m in range(j + 1, len(pts) - 1)):
            corner = j
            j -= 1
        return pts[:corner + 1] + [tip], len(pts) - 2 - corner
    pts, first = run(points)
    pts, second = run(pts[::-1])
    return pts[::-1], first + second


def _simplify(points, tol):
    """Douglas-Peucker on profile points (radius, height, key): the ends kept, and every point further than `tol`
    from the line its neighbours left would make."""
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        best, at = 0.0, None
        for k in range(i + 1, j):
            d = _off_line(points[i], points[k], points[j])
            if d > best:
                best, at = d, k
        if at is not None and best > tol:
            keep[at] = True
            stack += [(i, at), (at, j)]
    return [p for p, k in zip(points, keep) if k]


def shell_lines(shell):
    height = max(z for _r, z in shell.profile)
    widest = max(r for r, _z in shell.profile)
    return [f"Revolved shell: {shell.sides} sides, {len(shell.profile)} profile points, {_tiles(height, 2)} tall, "
            f"{_fmt(2 * widest, 2)} across at its widest"]


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

def _edit_poll(cls, context):
    return E.edit_poll(context, cls)


def _remember(key, ob_name, lines):
    LAST[key] = (ob_name, list(lines))


class PS1_OT_measure_selection(bpy.types.Operator):
    """Measure the selected faces of a reference mesh in tiles: size, floor heights, edge lengths, quads and
triangles, the lattice, and whether they read as a revolved shell or a strip (and which tool rebuilds them). The
mesh is not changed"""
    bl_idname = 'ps1.measure_selection'
    bl_label = 'Measure Selection'
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        if context.mode == 'EDIT_MESH' and _edit_source(context) is not None:
            return True
        cls.poll_message_set('Works in Edit Mode: select the faces to measure (Face Select, 3)')
        return False

    def execute(self, context):
        ob = _edit_source(context)
        if ob is None or not _selected_count(ob):
            self.report({'WARNING'}, 'Select the faces to measure (Face Select, 3)')
            return {'CANCELLED'}
        try:
            context.view_layer.update()
        except (RuntimeError, AttributeError):
            pass
        tile = _tile(context, ob)
        bm, _total = world_copy(context, ob)
        try:
            info, lines = measure(bm, tile, core().quantum(context))
            guesses = []
            try:
                if not stands_round([v.co for v in bm.verts], tile):
                    raise Unreadable('flat, or long and narrow')    # a floor is no shell 0 tiles tall
                shell_bm = bm.copy()
                try:
                    shell = read_shell(shell_bm, tile)
                finally:
                    shell_bm.free()
                if shell.coverage >= 0.9 and shell.out_of_round < 0.25 and shell.uneven <= UNEVEN:
                    guesses.append(shell_lines(shell)[0] + ' (Revolve from Selection)')
            except Unreadable:
                pass
            try:
                strip = read_strip(bm, tile)
                guesses.append(strip_lines(strip)[0] + ' (Path from Strip)')
            except Unreadable:
                pass
        finally:
            bm.free()
        said = lines[:2] + guesses[:1]            # what it is, its size and what rebuilds it
        lines = lines + guesses
        _remember('measure', ob.name, lines)
        for line in lines:
            print('PS1 Measure:', line)
        self.report({'INFO'}, '; '.join(said) + ('; the rest in Sidebar > Read a Reference Level'
                                                 if len(lines) > len(said) else ''))
        return {'FINISHED'}


ROLE_ITEMS = [(r, r.capitalize(), f'Surface role {r}') for r in contract.ROLES]


def shell_piece(context, ob, shell, top_role='paving', side_role='rock', use_lean=True, label=None):
    """The Live Revolve Profile a read shell asks for, standing where the shell stands (Object Mode), read from `ob`;
    it is left the one selected object. Revolve from Selection and Survey Level make their shells with this."""
    from . import live_revolve
    roles = contract.ROLES
    values = {'Sides': shell.sides, 'Rotation (degrees)': shell.rotation,
              'Top Role': roles.index(top_role), 'Side Role': roles.index(side_role)}
    if use_lean and shell.lean:
        values['Lean'] = shell.lean
        values['Lean Direction (degrees)'] = shell.lean_direction
    new = live_revolve.add_shell(context, label or f'{ob.name} Revolve', shell.profile, values,
                                 tile=_tile(context, ob), location=shell.base)
    new['ps1_revolve_preset'] = 'FROM_SELECTION'
    new['ps1_read_from'] = ob.name
    for o in list(context.selected_objects):
        if o is not new:
            o.select_set(False)
    new.select_set(True)
    return new


class PS1_OT_revolve_from_selection(bpy.types.Operator):
    """Read the selected faces of a reference mesh (a tree, tower, hut or pillar) ring by ring into a Live Revolve
Profile standing where they stand: its sides, the turn of its corners, each ring's radius and height, and its lean.
The reference is not changed; Tab on the new piece edits its profile"""
    bl_idname = 'ps1.revolve_from_selection'
    bl_label = 'Revolve from Selection'
    bl_options = {'REGISTER', 'UNDO'}

    sides: IntProperty(name='Sides', default=0, min=0, max=64,
                       description='0: as many as the rings have (the most common count when they differ)')
    simplify: FloatProperty(name='Simplify (tiles)', default=0.0, min=0.0, max=4.0, step=5, precision=3,
                            description='Leave out rings nearer than this to the line between the rings either side '
                                        'of them (0 keeps every ring, row for row as the reference)')
    top_role: EnumProperty(name='Top Role', items=ROLE_ITEMS, default='paving',
                           description='Surface role of the faces pointing up')
    side_role: EnumProperty(name='Side Role', items=ROLE_ITEMS, default='rock',
                            description='Surface role of the walls and slopes')
    use_lean: BoolProperty(name='Lean', default=True,
                           description='Lean the shell as the reference leans (its rings drifting off the axis with '
                                       'height); off stands it straight round its foot')

    @classmethod
    def poll(cls, context):
        return _edit_poll(cls, context)

    @E.edit_only(why='Works in Edit Mode: select the faces of the shape to read (Face Select, 3)')
    def execute(self, context):
        from .build_session import BuildSession
        ob = _edit_source(context)
        if ob is None or not _selected_count(ob):
            self.report({'WARNING'}, 'Select the faces of one revolved shape (Face Select, 3; L picks a whole part)')
            return {'CANCELLED'}
        try:
            context.view_layer.update()
        except (RuntimeError, AttributeError):
            pass
        tile = _tile(context, ob)
        bm, _total = world_copy(context, ob)
        try:
            shell = read_shell(bm, tile, self.sides, self.simplify)
        except Unreadable as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        finally:
            bm.free()
        with BuildSession(context) as session:
            bpy.ops.object.mode_set(mode='OBJECT')
            new = shell_piece(context, ob, shell, self.top_role, self.side_role, self.use_lean)
            session.commit()
        lines = shell_lines(shell) + [f'Ring {i}: {_count(n, "point")}, radius {_fmt(r)}, height {_fmt(z)}'
                                      for i, (n, r, z) in enumerate(shell.rings)]
        if shell.lean and self.use_lean:
            lines.append(f'Lean {_fmt(shell.lean)} toward {shell.lean_direction:g} degrees')
        lines += [n[0].upper() + n[1:] for n in shell.notes]
        _remember('revolve', new.name, lines)
        say = f"{new.name}: {shell_lines(shell)[0][0].lower()}{shell_lines(shell)[0][1:]}"
        if shell.notes:
            say += '; ' + '; '.join(shell.notes)
        say += '. Tab edits its profile (X radius, Z height)'
        self.report({'WARNING'} if shell.coverage < 0.9 else {'INFO'}, say)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# A strip, row by row
# ---------------------------------------------------------------------------

class Strip:
    """A strip of faces read along its middle: the guide (world points, a row apart until Simplify leaves some out)
    and the width, bank and bed at each point, and what goes with it. Lengths in tiles."""

    def __init__(self):
        self.points = []            # world Vectors along the middle (at the edges' height; a river's at its bed)
        self.widths = []            # tiles: the width at each point
        self.banks = []             # radians: how far each row leans sideways (positive: its left edge higher)
        self.beds = []              # world z of the strip's surface under each point (the bed of a river)
        self.closed = False         # the strip runs round in a loop (a ring walkway)
        self.width = 0.0            # tiles: the middle width (the path's Width; each point's radius scales from it)
        self.row = 0.0              # tiles: the middle row length (Segment Length)
        self.across = 1             # faces across a row (Width Segments)
        self.rows = 0
        self.read_points = 0        # guide points before Simplify (one a row, more round a fan of triangles)
        self.length = 0.0           # tiles along the middle
        self.dip = 0.0              # tiles: how far the middle lies below the edges (a river's bed), middle value
        self.drop = None            # tiles: how far the ground beside lies below the edges (a ledge); None: unknown
        self.end_walls = 0          # how many of its open ends a wall closes, down from the end's edge (a ledge's)
        self.notes = []


def _open_loops(bm):
    """The loops of open edges (edges on one face), each a list of vertices walked with the faces on its left. Face
    winding must agree across the faces (the caller makes it so)."""
    def is_open(e):
        return len(e.link_faces) == 1
    done = set()
    loops = []
    for e in bm.edges:
        if e in done or not is_open(e):
            continue
        loop = e.link_loops[0]
        verts = []
        for _guard in range(len(bm.edges) + 1):
            done.add(loop.edge)
            verts.append(loop.vert)
            nxt = loop.link_loop_next
            for _spin in range(256):
                if is_open(nxt.edge):
                    break
                nxt = nxt.link_loop_radial_next.link_loop_next
            else:
                raise Unreadable('The faces fold over each other at a corner: select a strip of faces lying side by '
                                 'side')
            loop = nxt
            if loop.edge in done:
                break
        loops.append(verts)
    return loops


def _loop_turns(verts):
    """Each vertex's turn (radians) as the loop runs through it, round the surface's normal there: positive turning
    left, the way the loop turns round the faces it runs round."""
    n = len(verts)
    out = []
    for i, v in enumerate(verts):
        d1 = v.co - verts[i - 1].co
        d2 = verts[(i + 1) % n].co - v.co
        out.append(math.atan2(v.normal.dot(d1.cross(d2)), d1.dot(d2)))
    return out


def _forward(n, a, b):
    """Indices a, a+1 ... b round a loop of n."""
    out = [a]
    while a != b:
        a = (a + 1) % n
        out.append(a)
    return out


def _ends_by_corners(verts, turns, arc):
    """The strip's two ends as (start, end) index pairs in loop order, from its corners (a vertex on one face only,
    where the loop turns): four for two square ends, three for a square end and a point, two for two points. None
    when the corners say nothing clear."""
    n = len(verts)
    corners = [i for i in range(n) if len(verts[i].link_faces) == 1 and turns[i] > math.radians(30)]
    total = arc[-1]

    def run(a, b):
        return (arc[b] - arc[a]) % total if b != a else 0.0
    if len(corners) == 4:
        c = corners
        r = [run(c[k], c[(k + 1) % 4]) for k in range(4)]
        if r[0] + r[2] <= r[1] + r[3]:
            return (c[0], c[1]), (c[2], c[3])
        return (c[1], c[2]), (c[3], c[0])
    if len(corners) == 3:
        tip = max(corners, key=lambda i: turns[i])
        if turns[tip] < math.radians(100):
            return None
        k = corners.index(tip)
        x, y = corners[(k + 1) % 3], corners[(k + 2) % 3]
        if run(x, y) > min(run(y, tip), run(tip, x)):
            return None
        return (x, y), (tip, tip)
    if len(corners) == 2 and min(turns[i] for i in corners) > math.radians(100):
        return (corners[0], corners[0]), (corners[1], corners[1])
    return None


def _ends_by_turning(verts, turns, arc, guess):
    """The strip's two ends as (start, end) index pairs in loop order: the two places, apart, where the loop turns
    nearly half round within a stretch about the strip's width (two square corners, a rounded end, or a point). The
    stretch starts a little over `guess` (the width as the area and perimeter give it) and grows until two such places
    are found. None when there are no two."""
    import numpy as np
    n = len(verts)
    total = arc[-1]
    s = np.array(arc[:-1], dtype=float)
    t = np.array(turns, dtype=float)
    s2 = np.concatenate([s, s + total])
    cum = np.concatenate([[0.0], np.cumsum(np.concatenate([t, t]))])
    starts = np.arange(n)
    for grow in (1.25, 1.6, 2.0, 2.5):
        span = min(grow * guess, 0.4 * total)
        stop = np.searchsorted(s2, s + span, 'right')       # the stretch from vertex i: i .. stop[i] - 1
        window = cum[stop] - cum[starts]
        first = int(np.argmax(window))
        apart = (s - s[first]) % total
        clear = (apart >= 1.25 * span) & (total - apart >= 1.25 * span)
        if not clear.any():
            continue
        second = int(np.argmax(np.where(clear, window, -np.inf)))
        if min(window[first], window[second]) < math.radians(135):
            continue

        def run_of(i):
            # the shortest run within the stretch that turns the loop at least 0.8 of half round
            idx = [k % n for k in range(i, int(stop[i]))]
            best = None
            for a in range(len(idx)):
                acc = 0.0
                for b in range(a, len(idx)):
                    acc += t[idx[b]]
                    if acc >= 0.8 * math.pi:
                        length = (arc[idx[b]] - arc[idx[a]]) % total
                        if best is None or length < best[0]:
                            best = (length, idx[a], idx[b])
                        break
            return (best[1], best[2]) if best else (idx[0], idx[-1])
        return run_of(first), run_of(second)
    return None


def _pair_rails(A, B):
    """[(i, j)]: the rails' points paired along the strip (dynamic time warping on the distance between them), each
    point of either rail in at least one pair, from (0, 0) to the two last."""
    import numpy as np
    m, n = len(A), len(B)
    C = np.linalg.norm(A[:, None, :] - B[None, :, :], axis=2)
    D = np.empty((m, n))
    D[0] = np.cumsum(C[0])
    for i in range(1, m):
        prev = D[i - 1]
        up = np.minimum(prev, np.concatenate(([np.inf], prev[:-1])))
        S = np.cumsum(C[i])
        # D[i, j] = C[i, j] + min(up[j], D[i, j-1]) unrolled: S[j] + min over k <= j of (up[k] - S[k] + C[i, k])
        D[i] = S + np.minimum.accumulate(up - S + C[i])
    pairs = [(m - 1, n - 1)]
    i, j = m - 1, n - 1
    while i or j:
        options = []
        if i and j:
            options.append((D[i - 1, j - 1] - 1e-12, i - 1, j - 1))      # a whole row on: the diagonal wins a tie
        if i:
            options.append((D[i - 1, j], i - 1, j))
        if j:
            options.append((D[i, j - 1], i, j - 1))
        _d, i, j = min(options)
        pairs.append((i, j))
    pairs.reverse()
    return pairs


def _keep(points, widths, tol, closed):
    """Indices of the guide points to keep (Douglas-Peucker): the ends (an open guide's) and every point further than
    `tol` from the line its neighbours left would make, or whose width is further than `tol` from theirs."""
    n = len(points)
    if n < 3:
        return list(range(n))

    def error(i, k, j):
        a, b, p = points[i], points[j], points[k]
        d = b - a
        ll = d.length_squared
        t = 0.0 if ll < 1e-18 else max(0.0, min(1.0, (p - a).dot(d) / ll))
        off = (p - (a + d * t)).length
        return max(off, abs(widths[k] - (widths[i] + (widths[j] - widths[i]) * t)))

    def split(i, j, keep):
        stack = [(i, j)]
        while stack:
            i, j = stack.pop()
            best, at = 0.0, None
            for k in range(i + 1, j):
                e = error(i, k, j)
                if e > best:
                    best, at = e, k
            if at is not None and best > tol:
                keep[at] = True
                stack += [(i, at), (at, j)]
    keep = [False] * n
    if closed:
        far = max(range(n), key=lambda k: (points[k] - points[0]).length_squared)
        keep[0] = keep[far] = True
        split(0, far, keep)
        # the other half runs from `far` round to the first point again
        ring = list(range(far, n)) + [0]
        sub_points = [points[k] for k in ring]
        sub_keep = _keep(sub_points, [widths[k] for k in ring], tol, False)
        for k in sub_keep:
            keep[ring[k]] = True
        # A closed loop needs at least 3 guide points (2 points fold back 180 degrees with zero width).
        if sum(keep) < 3 and n >= 3:
            a, b = points[0], points[far]
            span = b - a
            L = span.length
            best_k = max((k for k in range(n) if not keep[k]),
                         key=lambda k: ((points[k] - a).cross(span).length / L if L > 1e-12
                                        else (points[k] - a).length))
            keep[best_k] = True
    else:
        keep[0] = keep[-1] = True
        split(0, n - 1, keep)
    return [k for k in range(n) if keep[k]]


def _corner_widths(points, widths, row, closed, tile):
    """The widths (tiles) to give guide points so the path comes out as wide as the strip: the path widens the ring on
    a corner by 1 / cos(half the turn), keeping its sides parallel (a mitre), so at a point it takes for a corner
    (path_group: a turn of more than 30 degrees seen from above, or a gentler one whose mitre reaches a quarter of a
    row) the width read across the corner is narrowed by as much."""
    out = list(widths)
    n = len(points)
    if n < 3:
        return out
    for k in range(n):
        if not closed and k in (0, n - 1):
            continue
        span_in = points[k] - points[k - 1]
        span_out = points[(k + 1) % n] - points[k]
        span_in.z = span_out.z = 0.0
        if span_in.length < 1e-9 * tile or span_out.length < 1e-9 * tile:
            continue
        half = 0.5 * span_in.angle(span_out)
        w = widths[k]
        if half > math.radians(15) or (half >= math.radians(0.5) and 0.5 * w * math.tan(half) > 0.25 * row):
            out[k] = w * math.cos(half)
    return out


def read_strip(bm, tile, simplify=0.02, ground=None):
    """Read the faces of `bm` (world space, welded; not changed) as one strip along its middle: a walkway, the top of a
    ledge, or a river's bed and banks. `ground`: a BVH tree of the whole reference (world space), to find how far the
    ground beside the strip drops (a ledge). Raises Unreadable with what to select instead."""
    import numpy as np
    from collections import deque
    if not bm.faces:
        raise Unreadable('Select the faces of a strip (a walkway, the top of a ledge, a river\'s bed and banks)')
    bm = bm.copy()
    try:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.normal_update()
        up = sum(f.normal.z * f.calc_area() for f in bm.faces)
        if up < 0.0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
            bm.normal_update()
        area = sum(f.calc_area() for f in bm.faces)
        if abs(up) < 0.4 * area:
            raise Unreadable('These faces stand upright: Path from Strip reads a strip you walk along (a walkway, the '
                             'top of a ledge, a river\'s bed and banks)')
        # one piece: faces joined by their edges
        seen, stack = {bm.faces[0]}, [bm.faces[0]]
        while stack:
            f = stack.pop()
            for e in f.edges:
                for g in e.link_faces:
                    if g not in seen:
                        seen.add(g)
                        stack.append(g)
        if len(seen) < len(bm.faces):
            raise Unreadable('The selected faces are separate pieces: select one strip of faces joined edge to edge')
        loops = [lp for lp in _open_loops(bm) if len(lp) >= 2]
        if not loops:
            raise Unreadable('These faces close round on themselves (no open edge): select a strip with two sides')
        lengths = []
        for lp in loops:
            co = [v.co for v in lp]
            lengths.append(sum((co[i] - co[i - 1]).length for i in range(len(co))))
        order = sorted(range(len(loops)), key=lambda k: -lengths[k])
        notes = []
        closed = len(loops) >= 2 and lengths[order[1]] > 0.3 * lengths[order[0]]
        holes = len(loops) - (2 if closed else 1)
        if holes:
            notes.append(f'{holes} hole{"s" if holes != 1 else ""} in the selection left out')
        perimeter = lengths[order[0]] + (lengths[order[1]] if closed else 0.0)
        # a strip L long and w wide has L + w = P / 2 and L w = A: its width is the smaller root (2 A / P when the
        # perimeter is ragged enough that there is none)
        semi = 0.5 * perimeter
        disc = semi * semi - 4.0 * area
        guess = max(0.5 * (semi - math.sqrt(disc)) if disc >= 0.0 else 0.0, 2.0 * area / max(perimeter, 1e-12))

        if closed:
            A = list(loops[order[0]])
            B = list(reversed(loops[order[1]]))            # the inner loop runs the other way round
            a0 = A[0].co
            j0 = min(range(len(B)), key=lambda j: (B[j].co - a0).length_squared)
            B = B[j0:] + B[:j0]
            A.append(A[0])
            B.append(B[0])
        else:
            verts = loops[order[0]]
            turns = _loop_turns(verts)
            arc = [0.0]
            for i in range(1, len(verts) + 1):
                arc.append(arc[-1] + (verts[i % len(verts)].co - verts[i - 1].co).length)
            ends = _ends_by_corners(verts, turns, arc) or _ends_by_turning(verts, turns, arc, guess)
            if ends is None:
                raise Unreadable('No two ends found: select a strip of faces that runs from one end to the other, '
                                 'longer than it is wide (a walkway, the top of a ledge, a river)')
            (s1, e1), (s2, e2) = ends
            n = len(verts)
            A = [verts[i] for i in _forward(n, e1, s2)]
            B = [verts[i] for i in reversed(_forward(n, e2, s1))]
        Ac = np.array([v.co[:] for v in A], dtype=float)
        Bc = np.array([v.co[:] for v in B], dtype=float)
        stride_a = max(1, math.ceil(len(Ac) / 2000))
        stride_b = max(1, math.ceil(len(Bc) / 2000))
        if stride_a > 1 or stride_b > 1:
            keep_a = list(range(0, len(Ac), stride_a)) + ([len(Ac) - 1] if (len(Ac) - 1) % stride_a else [])
            keep_b = list(range(0, len(Bc), stride_b)) + ([len(Bc) - 1] if (len(Bc) - 1) % stride_b else [])
            A, Ac = [A[k] for k in keep_a], Ac[keep_a]
            B, Bc = [B[k] for k in keep_b], Bc[keep_b]
        pairs = _pair_rails(Ac, Bc)
        if closed:
            pairs = pairs[:-1]                              # the last pair is the first again

        # the middle, the width, the bank and the bed at each pair
        bvh = BVHTree.FromBMesh(bm)
        Z = Vector((0.0, 0.0, 1.0))
        mids = [Vector(((Ac[i] + Bc[j]) * 0.5).tolist()) for i, j in pairs]
        count = len(mids)
        widths, banks, beds, dips, drops = [], [], [], [], []
        for k, (i, j) in enumerate(pairs):
            a, b = Ac[i], Bc[j]
            if closed:
                before, after = mids[k - 1], mids[(k + 1) % count]
            else:
                before, after = mids[max(k - 1, 0)], mids[min(k + 1, count - 1)]
            along = after - before
            bank = 0.0
            rung = Vector((b - a).tolist())
            if along.length > 1e-9 * tile:
                along.normalize()
                rung -= along * rung.dot(along)                 # across the way it runs: its length is the width
                left = Z.cross(along)
                flat = left.length
                if flat > 1e-6:
                    left /= flat
                    across = rung.dot(left)
                    if abs(across) > 1e-9 * tile:
                        rise = rung.z if across > 0 else -rung.z   # the left edge's height over the right's
                        bank = math.atan2(rise, abs(across))
            widths.append(rung.length)
            banks.append(bank if abs(bank) > math.radians(1.5) else 0.0)
            # the surface under the middle, from above (a hair along the strip from the row's own edge, which the
            # ray could slip past at an end)
            top = max(a[2], b[2]) + tile
            inward = (mids[k + 1] if k + 1 < count else mids[k - 1]) - mids[k] if count > 1 else Vector()
            if inward.length > 1e-9 * tile:
                inward = inward.normalized() * (1e-3 * tile)
            hit = bvh.ray_cast(Vector((mids[k].x + inward.x, mids[k].y + inward.y, top)), -Z)
            bed = hit[0].z if hit[0] is not None else min(a[2], b[2])
            beds.append(bed)
            dips.append(0.5 * (a[2] + b[2]) - bed)
            if ground is not None:
                for p, q in ((a, b), (b, a)):
                    out = Vector((p[0] - q[0], p[1] - q[1], 0.0))
                    if out.length < 1e-9:
                        continue
                    out.normalize()
                    start = Vector(p.tolist()) + out * (0.25 * tile) - Z * (0.02 * tile)
                    hit = ground.ray_cast(start, -Z)
                    drops.append((p[2] - hit[0].z) if hit[0] is not None else None)

        strip = Strip()
        strip.closed = closed
        strip.notes = notes
        strip.read_points = count
        steps = [(mids[k] - mids[k - 1]).length for k in range(1, count)]
        if closed and count > 2:
            steps.append((mids[0] - mids[-1]).length)
        strip.length = sum(steps) / tile
        whole_rows = [(mids[k] - mids[k - 1]).length for k in range(1, count)
                      if pairs[k][0] != pairs[k - 1][0] and pairs[k][1] != pairs[k - 1][1]]
        rows = sorted(x for x in (whole_rows or steps) if x > 1e-6 * tile)
        strip.row = rows[len(rows) // 2] / tile if rows else 1.0
        strip.rows = max(1, round(strip.length / strip.row)) if strip.row > 0 else 1
        middle = sorted(widths)
        strip.width = middle[len(middle) // 2] / tile
        if strip.width < 0.05:
            raise Unreadable('The strip is narrower than a twentieth of a tile: select the faces across it as well as '
                             'along it')
        if strip.length < strip.width * (1.0 - 1e-4):          # a square patch is as long as it is wide
            raise Unreadable(f'This is wider than it is long ({_fmt(strip.width, 2)} by {_fmt(strip.length, 2)} tiles): '
                             'select the faces along a strip from one end to the other')
        dips.sort()
        strip.dip = dips[len(dips) // 2] / tile
        found = sorted(d for d in drops if d is not None)
        strip.drop = found[len(found) // 2] / tile if found else None
        if ground is not None and not closed and count > 1:
            strip.end_walls = _end_walls(ground, mids, strip.drop, tile)

        # faces across a row: the fewest edges from one rail to the other, the middle value
        rail_a = set(A[1:-1]) if not closed else set(A)
        rail_b = (set(B[1:-1]) if not closed else set(B)) - rail_a
        if rail_a and rail_b:
            hops = {v: 0 for v in rail_a}
            queue = deque(rail_a)
            while queue:
                v = queue.popleft()
                for e in v.link_edges:
                    o = e.other_vert(v)
                    if o not in hops:
                        hops[o] = hops[v] + 1
                        queue.append(o)
            counts = sorted(hops[v] for v in rail_b if v in hops)
            strip.across = max(1, counts[len(counts) // 2]) if counts else 1

        # one guide point a row, the ones Simplify leaves out dropped, starting at the lower end
        raw = [w / tile for w in widths]
        keep = _keep(mids, [w * tile for w in _corner_widths(mids, raw, strip.row, closed, tile)],
                     max(simplify, 1e-4) * tile, closed)
        strip.points = [mids[k] for k in keep]
        strip.widths = [raw[k] for k in keep]
        strip.banks = [banks[k] for k in keep]
        strip.beds = [beds[k] for k in keep]
        def low(p):
            return round(p.z / tile, 3), round(p.x / tile, 3), round(p.y / tile, 3)
        if not closed and low(strip.points[-1]) < low(strip.points[0]):
            strip.points.reverse()
            strip.widths.reverse()
            strip.banks = [-b for b in reversed(strip.banks)]  # its left is the other side now
            strip.beds.reverse()
        strip.widths = _corner_widths(strip.points, strip.widths, strip.row, closed, tile)
        lo, hi = min(strip.widths), max(strip.widths)
        if hi - lo > 0.1 * strip.width:
            strip.notes.append(f'its width runs from {_fmt(lo)} to {_fmt(hi)} tiles')
        if any(strip.banks):
            most = max(strip.banks, key=abs)
            strip.notes.append(f'its rows lean sideways up to {abs(math.degrees(most)):.0f} degrees')
        return strip
    finally:
        bm.free()


def _end_walls(ground, mids, drop, tile):
    """How many of an open strip's two ends a wall closes in the reference (`ground`, a BVH tree of it): a face square
    to the strip a hair beyond the end, halfway down to the ground beside it (a quarter tile down when that is not
    known), and none a quarter tile above the end, where a cliff or a wall the strip runs into would stand."""
    Z = Vector((0.0, 0.0, 1.0))
    depth = 0.5 * (drop if drop is not None and drop > 0.05 else 0.5) * tile
    found = 0
    for k, inner in ((0, 1), (len(mids) - 1, len(mids) - 2)):
        out = mids[k] - mids[inner]
        out.z = 0.0
        if out.length < 1e-9 * tile:
            continue
        out.normalize()

        def wall(height):
            hit = ground.ray_cast(mids[k] + out * (0.25 * tile) + Z * height, -out, 0.5 * tile)
            return hit[0] is not None and abs(hit[1].dot(out)) > 0.7
        if wall(-depth) and not wall(0.25 * tile):
            found += 1
    return found


def strip_lines(strip):
    ring = 'a loop ' if strip.closed else ''
    return [f"Strip: {ring}{_tiles(strip.length, 2)} long, {_fmt(strip.width)} wide, {_count(strip.rows, 'row')} of "
            f"about {_tiles(strip.row)}, {_count(strip.across, 'face')} across"]


STRIP_KINDS = [
    ('AUTO', 'As Read', 'A River Channel when the middle of the strip lies below its edges, a Ledge when the ground '
                        'beside it drops away, else a Path'),
    ('PATH', 'Path', 'A flat path along the middle of the strip'),
    ('LEDGE', 'Ledge', 'A raised ledge: the strip is its top, its walls drop to the ground beside it'),
    ('RIVER', 'River Channel', 'A river channel: the strip is its bed and banks, the guide runs along its bed'),
]
STRIP_LABEL = {'PATH': 'Path', 'LEDGE': 'Ledge', 'RIVER': 'River'}


def strip_kind(strip, asked):
    """(kind, why) for Make: As Read: a river when the middle lies a quarter tile or more below the edges, a ledge
    when the ground beside drops half a tile or more, else a path."""
    if asked != 'AUTO':
        return asked, ''
    if strip.dip >= 0.25:
        return 'RIVER', f'its middle lies {_tiles(strip.dip)} below its edges'
    if strip.drop is not None and strip.drop >= 0.5:
        return 'LEDGE', f'the ground beside it lies {_tiles(strip.drop)} below'
    return 'PATH', 'it lies flat with the ground beside it'


def strip_height(strip, kind):
    """(height in tiles, notes) for a strip made a `kind`: a ledge's walls drop to the ground read beside it (1 tile
    when none is found), a river's banks rise its dip over its bed, a path has none."""
    if kind == 'LEDGE':
        if strip.drop is not None and strip.drop > 0.05:
            return strip.drop, []
        return 1.0, ['no ground found below its edges, so its walls drop 1 tile']
    if kind == 'RIVER':
        return max(strip.dip, 0.05), []
    return 0.0, []


def strip_piece(context, ob, strip, asked='AUTO', follow_width=True, use_bank=True, label=None):
    """The live Path, Ledge or River Channel a read strip asks for (Make: `asked`), on a guide along its middle linked
    beside `ob` (Object Mode); the guide is left active and the one selected object. Returns (guide, kind, why, height
    in tiles, row in scene units, notes). Raises Unreadable when Make from Curve cannot make it: the caller's
    BuildSession takes the guide away again. Path from Strip and Survey Level make their strips with this."""
    from . import draw_on_level, path_group
    tile = _tile(context, ob)
    kind, why = strip_kind(strip, asked)
    W = strip.width
    H, said = strip_height(strip, kind)
    notes = list(strip.notes) + said
    points = [p.copy() for p in strip.points]
    if kind == 'RIVER':
        for p, bed in zip(points, strip.beds):
            p.z = bed                               # the river's guide runs along its bed
    guide = draw_on_level.make_guide(context, ob, label or f'{ob.name} {STRIP_LABEL[kind]}', points, strip.closed)
    spline = guide.data.splines[0]
    for bp, w, bank in zip(spline.bezier_points, strip.widths, strip.banks):
        bp.radius = (w / W) if follow_width and W > 0 else 1.0
        bp.tilt = bank if use_bank else 0.0
    result = bpy.ops.ps1.curve_make('EXEC_DEFAULT', kind=kind, width=W, height=H)
    if result != {'FINISHED'}:
        raise Unreadable(f'Make from Curve could not make the guide a {STRIP_LABEL[kind]} (the Info editor says why)')
    mod = path_group.get_path_modifier(guide)
    row = strip.row * tile
    if mod is not None:
        # as many rows as the strip has: the guide's own length over them (the strip's rows can differ a little,
        # round a bend; the path spreads its rows evenly)
        length = sum(s.calc_length() for s in guide.data.splines)
        if strip.rows >= 1 and length > 1e-6 * tile:
            row = length / strip.rows
        path_group.set_path_input(mod, 'Segment Length', row)
        across = strip.across
        if kind == 'RIVER':
            # the faces across are the bed's and each bank's courses, counted as the path group counts them
            across -= 2 * max(1, math.ceil(H * tile / row - path_group.COURSE_SLACK))
        if across >= 1:
            path_group.set_path_input(mod, 'Width Segments', across)
        if kind == 'LEDGE' and strip.end_walls:
            # (path group 14) the ledge's ends closed as the reference's are
            path_group.set_path_input(mod, 'Fill Caps', True)
            notes.append('walls close both its ends, as in the reference (Fill Caps)' if strip.end_walls > 1 else
                         'a wall closes one of its ends in the reference, so both are closed (Fill Caps)')
    guide['ps1_read_from'] = ob.name
    guide.update_tag()                          # a modifier input set from Python does not re-evaluate it
    for o in list(context.selected_objects):
        if o is not guide:
            o.select_set(False)
    guide.select_set(True)
    context.view_layer.objects.active = guide
    return guide, kind, why, H, row, notes


class PS1_OT_path_from_strip(bpy.types.Operator):
    """Read the selected strip of faces of a reference mesh (a walkway, the top of a ledge, a river's bed and banks)
along its middle into a live Path, Ledge or River Channel: guide points where it turns, the width at each, the rows'
length and the faces across. The reference is not changed; Tab on the new guide edits it"""
    bl_idname = 'ps1.path_from_strip'
    bl_label = 'Path from Strip'
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name='Make', items=STRIP_KINDS, default='AUTO')
    simplify: FloatProperty(name='Simplify (tiles)', default=0.02, min=0.0, max=4.0, step=5, precision=3,
                            description='Leave out a guide point nearer than this to the line between its neighbours '
                                        '(its width too). Small: a point where the strip turns or changes width; '
                                        'larger smooths a ragged strip')
    follow_width: BoolProperty(name='Width at Each Point', default=True,
                               description="Each guide point's radius makes the path as wide as the strip is there "
                                           "(a ledge's walls and a river's banks grow with it); off keeps one width")
    use_bank: BoolProperty(name='Bank', default=True,
                           description="Tilt each guide point as the strip's rows lean sideways")

    @classmethod
    def poll(cls, context):
        return _edit_poll(cls, context)

    @E.edit_only(why='Works in Edit Mode: select the faces of the strip to read (Face Select, 3)')
    def execute(self, context):
        from .build_session import BuildSession
        ob = _edit_source(context)
        if ob is None or not _selected_count(ob):
            self.report({'WARNING'}, 'Select the faces of a strip: a walkway, the top of a ledge, or a river\'s bed '
                                     'and banks (Face Select, 3)')
            return {'CANCELLED'}
        try:
            context.view_layer.update()
        except (RuntimeError, AttributeError):
            pass
        tile = _tile(context, ob)
        ground = None
        if self.kind in ('AUTO', 'LEDGE'):
            whole, _total = world_copy(context, ob, selected=False)
            try:
                ground = BVHTree.FromBMesh(whole)
            finally:
                whole.free()
        bm, _total = world_copy(context, ob)
        try:
            strip = read_strip(bm, tile, self.simplify, ground)
        except Unreadable as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        finally:
            bm.free()
        with BuildSession(context) as session:
            bpy.ops.object.mode_set(mode='OBJECT')
            try:
                guide, kind, why, H, row, notes = strip_piece(context, ob, strip, self.kind, self.follow_width,
                                                              self.use_bank)
            except Unreadable as exc:
                self.report({'ERROR'}, str(exc))
                return {'CANCELLED'}
            session.commit()
        W = strip.width
        lines = strip_lines(strip)
        lines.append(f'{STRIP_LABEL[kind]} ({why})' if why else STRIP_LABEL[kind])
        lines.append(f"{_count(strip.rows, 'row')} of {_tiles(row / tile)} along its guide (Segment Length)")
        lines.append(f'{len(strip.points)} guide points from {strip.read_points} read'
                     + (f' (Simplify {_tiles(self.simplify)})' if len(strip.points) < strip.read_points else ''))
        if kind == 'LEDGE':
            lines.append(f'Walls drop {_tiles(H)}')
        elif kind == 'RIVER':
            lines.append(f'Banks rise {_tiles(H)} over its bed')
        lines += [n[0].upper() + n[1:] for n in notes]
        _remember('strip', guide.name, lines)
        say = (f"{guide.name}: a {STRIP_LABEL[kind].lower()} {_tiles(W)} wide along {_tiles(strip.length, 2)}, "
               f"{_count(strip.rows, 'row')} of {_tiles(row / tile)}, {_count(strip.across, 'face')} across")
        if why:
            say += f' ({why})'
        if notes:
            say += '; ' + '; '.join(notes)
        say += '. Tab edits its guide'
        self.report({'INFO'}, say)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Compare a rebuild with its reference
# ---------------------------------------------------------------------------

def _samples(bm):
    """Points spread over the faces of `bm`: every corner, the middle of every edge and of every face."""
    pts = [v.co.copy() for v in bm.verts]
    pts += [(e.verts[0].co + e.verts[1].co) * 0.5 for e in bm.edges]
    pts += [f.calc_center_median() for f in bm.faces]
    return pts


def _distances(points, tree):
    out = []
    for p in points:
        hit = tree.find_nearest(p)
        out.append(hit[3] if hit[0] is not None else math.inf)
    return out


def _kinds(bm):
    quads = sum(1 for f in bm.faces if len(f.verts) == 4)
    tris = sum(1 for f in bm.faces if len(f.verts) == 3)
    return len(bm.faces), quads, tris, len(bm.faces) - quads - tris


def compare(ref, new, tile, tolerance=0.0625, level=None):
    """How near two sets of faces (bmeshes in world space) are, both ways, in tiles: (info dict, lines, the indices
    of `ref`'s faces whose middle lies further than `tolerance` tiles from `new`). `level`: the whole reference mesh,
    when `ref` is part of it, to measure the rebuild against (a ledge's walls against the level's walls, though only
    its top was read); else `ref`."""
    if not ref.faces or not new.faces:
        raise Unreadable('Nothing to compare: the reference or the rebuild has no faces')
    ref_tree = BVHTree.FromBMesh(level if level is not None and level.faces else ref)
    new_tree = BVHTree.FromBMesh(new)
    there = [d / tile for d in _distances(_samples(ref), new_tree)]
    back = [d / tile for d in _distances(_samples(new), ref_tree)]
    source = ref.faces.layers.int.get(SOURCE_FACE)
    far = [(f[source] if source is not None else f.index) for f in ref.faces
           if (new_tree.find_nearest(f.calc_center_median())[3] or 0.0) / tile > tolerance]

    def stats(ds):
        ds = sorted(ds)
        return dict(mean=sum(ds) / len(ds), worst=ds[-1], near=sum(1 for d in ds if d <= tolerance) / len(ds))
    a, b = stats(there), stats(back)
    rf, rq, rt, rn = _kinds(ref)
    nf, nq, nt, nn = _kinds(new)
    info = dict(ref_to_new=a, new_to_ref=b, ref_faces=(rf, rq, rt, rn), new_faces=(nf, nq, nt, nn), unmatched=len(far),
                tolerance=tolerance)

    def kinds(f, q, t, n):
        return f"{f} faces ({q} quads, {t} triangles" + (f", {n} n-gons)" if n else ")")
    lines = [f"The reference lies {_tiles(a['mean'])} from the rebuild on average (worst {_fmt(a['worst'])}); "
             f"{100 * a['near']:.0f}% within {_fmt(tolerance, 4)}",
             f"The rebuild lies {_tiles(b['mean'])} from the reference level on average (worst {_fmt(b['worst'])}); "
             f"{100 * b['near']:.0f}% within {_fmt(tolerance, 4)}",
             f"Reference: {kinds(rf, rq, rt, rn)}; rebuild: {kinds(nf, nq, nt, nn)}"]
    if far:
        lines.append(f"{_count(len(far), 'reference face')} further than {_tiles(tolerance, 4)} "
                     "from the rebuild")
    return info, lines, far


def _compare_pair(context):
    """(rebuild, reference) for Compare with Reference, or (None, why)."""
    new = context.active_object
    if new is None or context.mode != 'OBJECT':
        return None, 'Works in Object Mode: select the rebuild (a piece Revolve from Selection or Path from Strip made)'
    others = [o for o in context.selected_objects if o is not new]
    if len(others) == 1:
        # the rebuild, then the reference Shift-clicked (so active), as the tooltip says; either way round
        # when one was read from the other, or only one is a mesh (a Path from Strip guide is a curve)
        other = others[0]

        def read_from(a, b):
            return a.get('ps1_read_from') == b.name
        if other.type == 'MESH' and new.type in ('MESH', 'CURVE') and (
                new.type != 'MESH' or (read_from(new, other) and not read_from(other, new))):
            return new, other
        if new.type == 'MESH' and other.type in ('MESH', 'CURVE'):
            return other, new
    name = new.get('ps1_read_from')
    ref = bpy.data.objects.get(name) if isinstance(name, str) else None
    if ref is None or ref.type != 'MESH':
        return None, ('Select the rebuild (a piece Revolve from Selection or Path from Strip made), or the rebuild '
                      'and then, Shift-clicked, the reference mesh')
    return new, ref


class PS1_OT_compare_with_reference(bpy.types.Operator):
    """How far a rebuild lies from the reference faces it was read from, both ways, in tiles, and their faces: how
many quads and triangles each has. The reference faces are the ones selected in it (all its faces when none is); the
rebuild is measured against the whole reference level. Select the rebuild, or another piece and then the reference
mesh"""
    bl_idname = 'ps1.compare_with_reference'
    bl_label = 'Compare with Reference'
    bl_options = {'REGISTER', 'UNDO'}

    tolerance: FloatProperty(name='Near Enough (tiles)', default=0.0625, min=0.001, max=4.0, step=1, precision=4,
                             description='A point this near the other surface counts as matching (1/16 tile)')
    select_far: BoolProperty(name='Select Unmatched', default=False,
                             description="Select the reference's faces further than Near Enough from the rebuild (in "
                                         "the reference's Edit Mode selection), to see what the rebuild leaves out")

    @classmethod
    def poll(cls, context):
        new, why = _compare_pair(context)
        if new is None:
            cls.poll_message_set(why)
            return False
        return True

    def execute(self, context):
        new, ref = _compare_pair(context)
        if new is None:
            self.report({'WARNING'}, ref)
            return {'CANCELLED'}
        try:
            context.view_layer.update()
        except (RuntimeError, AttributeError):
            pass
        tile = _tile(context, ref)
        ref_bm, total = world_copy(context, ref, selected=True)
        level_bm = world_copy(context, ref, selected=False)[0] if len(ref_bm.faces) < total else None
        new_bm, _total = world_copy(context, new, selected=False, evaluated=True)
        try:
            info, lines, far = compare(ref_bm, new_bm, tile, self.tolerance, level_bm)
        except Unreadable as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        finally:
            ref_bm.free()
            new_bm.free()
            if level_bm is not None:
                level_bm.free()
        if self.select_far:
            if not ref.data.is_editable:
                lines.append(f"{ref.name} is linked from another file, so unmatched faces could not be selected")
            else:
                far_set = set(far)
                me = ref.data
                corners, sides = set(), set()
                for poly in me.polygons:
                    poly.select = poly.index in far_set
                    if poly.select:
                        corners.update(poly.vertices)
                        sides.update(poly.edge_keys)
                for v in me.vertices:
                    v.select = v.index in corners
                for e in me.edges:
                    e.select = e.key in sides
                me.update()
                lines.append(f"{len(far_set)} selected in {ref.name}: Tab to see them")
        _remember('compare', f'{new.name} / {ref.name}', lines)
        for line in lines:
            print('PS1 Compare:', line)
        self.report({'INFO'}, f"{new.name} against {ref.name}: " + '; '.join(lines[:3]))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

LAST_TITLES = (('measure', 'Measured'), ('revolve', 'Revolve from Selection'), ('strip', 'Path from Strip'),
               ('compare', 'Compared'))


def _wrapped(text, width=44):
    import textwrap
    return textwrap.wrap(text, width) or ['']


class PS1_PT_reference(bpy.types.Panel):
    bl_label = 'Read a Reference Level'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'PS1 Tools'
    bl_parent_id = 'PS1_PT_main'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        from . import survey
        lay = self.layout
        lay.label(text='Measure a level; rebuild it live', icon='INFO')
        lay.label(text='Every part of it at once:')
        lay.operator('ps1.survey_level', icon='VIEWZOOM')
        survey.draw(lay, context)
        lay.label(text='One part: Tab into the level, select faces:' if context.mode != 'EDIT_MESH'
                  else 'One part, from the faces selected:')
        col = lay.column(align=True)
        col.operator('ps1.measure_selection', icon='DRIVER_DISTANCE')
        col.operator('ps1.revolve_from_selection', icon='MESH_CONE')
        col.operator('ps1.path_from_strip', icon='CURVE_PATH')
        lay.operator('ps1.compare_with_reference', icon='ARROW_LEFTRIGHT')
        for key, title in LAST_TITLES:
            got = LAST.get(key)
            if not got:
                continue
            name, lines = got
            box = lay.box()
            box.label(text=f'{title}: {name}')
            for line in lines[:14]:
                for part in _wrapped(line):
                    box.label(text=part)


CLASSES = (PS1_OT_measure_selection, PS1_OT_revolve_from_selection, PS1_OT_path_from_strip,
           PS1_OT_compare_with_reference, PS1_PT_reference)


@bpy.app.handlers.persistent
def forget_last(*_args):
    """Another file's reference readings do not belong to this file."""
    LAST.clear()


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    if forget_last not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(forget_last)


def unregister():
    if forget_last in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(forget_last)
    LAST.clear()
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
