# SPDX-License-Identifier: GPL-3.0-or-later
"""Check Before Baking: what would Bake and Join add to the level, found by baking a copy.

A live piece can look right as a preview and still bake badly: Bake and Join welds it into the level and seats it on
the walls and the floor, and a seat that goes wrong leaves T-junctions, an edge with three faces, a face nothing can see,
or a hole where floor was taken out. Nothing told you until after the bake. This runs the real thing on copies and
reports only what the piece ADDS, so a level that already has problems is not blamed for them.

How it works (`check`):
  * copies of the target mesh and of the live piece (curve data included; the node group is shared) go into a
    temporary scene no one sees, the piece attached to the copy of the target;
  * `live_from_edges.bake_and_join`, the function the Bake and Join button runs (a Live Bridge: its own Bake Bridge to
    Mesh operator), bakes the copy of the piece into the copy of the target;
  * Check Level Mesh's audit (`mesh_workshop.level_audit`: tees, hidden faces, faces through each other, edges with
    three faces, n-gons, inconsistent normals, degenerate faces) runs on the target as it was before that bake (with any earlier bake of
    this piece taken out, as Bake again does) and as it is after; an offender counts as added when nothing was
    offending within a tenth of a tile of it before;
  * the floor lost: up-facing faces of the target that are gone after the bake, outside the piece's own footprint
    (anywhere on a vertical line through some face of the piece). That is what Check Level Mesh cannot see, since open
    edges are no problem to it: a Battlement round a yard that took the yard's floor passed it;
  * the temporary scene and everything the bake made are deleted: every datablock that was not there before goes, so
    the file is as it was (the count of every kind of datablock, and the users of the shared ones). The selection,
    active object and visibility are not touched, and the function pushes no undo step (the button adds the one empty
    step every operator with an F9 panel does, like Check Level Mesh). With no target mesh the piece alone is audited.

A full check copies the target and piece, joins them and audits both the original and the result. It keeps the
temporary pre-join mesh for the floor check. Only an actual bake records a replacement fingerprint. Hidden faces,
crossings and floor coverage can still take several seconds on large maps. The timing in the operator report covers
the complete check, including cleanup.

It also says where the piece's guide crosses itself seen from above at about the same height (`guide_crossings`):
the piece then runs through itself there, which the audit counts as faces through another face without saying why.
A guide that passes over itself a tile or more higher (a climbing spiral) is fine and not reported.

When the bake would add faults, it also says where the guide turns back on itself within the piece's own width
(`tight_bends`: a near hairpin, more than TIGHT_TURN degrees within one Width along the guide). Pieces swept along a
guide narrow on the inside of a bend to stay clean (the reach rule), but past about that they cannot, and the faults
the bake adds are there. A clean bake never mentions it."""
import math
import time
from dataclasses import dataclass, field

import bmesh
import bpy
import numpy as np
from bpy.props import BoolProperty
from mathutils import Vector, kdtree
from mathutils.bvhtree import BVHTree

from . import bake_history, mesh_audit
from .package import core

SCENE = 'PS1 bake check (temporary)'
# Check Level Mesh's checks, in its order: key, one, many
PROBLEMS = (
    ('hidden', 'hidden face', 'hidden faces'),
    ('crossing', 'face through another', 'faces through another face'),
    ('tees', 'T-junction', 'T-junctions'),
    ('over_shared_edges', 'edge with 3 or more faces', 'edges with 3 or more faces'),
    ('inconsistent_edges', 'edge with neighbours facing opposite ways', 'edges with neighbours facing opposite ways'),
    ('ngons', 'n-gon', 'n-gons'),
    ('degenerate', 'degenerate face', 'degenerate faces'),
)
KEYS = tuple(key for key, _one, _many in PROBLEMS)
NEAR = 0.1              # tiles: an offender this close to one that was there before is not new
FLOOR_REPORTED = 0.05   # tiles squared of floor lost outside the piece before it is reported
CROSSING_RISE = 0.5     # tiles: a guide crossing itself seen from above closer than this in height runs through itself
BEZIER_STEPS = 12       # samples per Bezier segment when looking for crossings
TIGHT_TURN = 120.0      # degrees: a guide turning more than this within the piece's width folds the piece there
SAMPLE = 0.125          # tiles: spacing of the points that find the floor lost
HISTORY = (bake_history.BEFORE, bake_history.INTO, bake_history.AFTER, bake_history.OWNER, bake_history.DETAILS,
           bake_history.PORTABLE)


@dataclass
class BakeCheck:
    """What Bake and Join would do. `added`: per Check Level Mesh check, the offenders the bake would make that were not
    there before. `floor_lost`: tiles squared of floor taken out beyond the piece's footprint. `unwelded`: vertices
    Bake and Join would report as left unwelded. `refused`: why Bake and Join would not run (then nothing else is
    measured). `error`: the dry run itself failed (the real bake very likely would)."""
    piece: str = ''
    target: str = ''                 # '' when the piece was checked alone
    refused: str = ''
    error: str = ''
    added: dict = field(default_factory=lambda: {k: 0 for k in KEYS})
    before: dict = field(default_factory=dict)     # the audit counts of the target before / after (the piece alone: after)
    after: dict = field(default_factory=dict)
    floor_lost: float = 0.0
    unwelded: int = 0
    crossings: list = field(default_factory=list)   # world (x, y, z) where the guide crosses itself
    tight: list = field(default_factory=list)       # world (x, y, z) where the guide turns back within the width
    through: list = field(default_factory=list)     # world (x, y, z) of each fault the piece would add RUNNING INTO the
    #                                                 level (faces through others, hidden, three-face edges): quick checks
    round_seated: int = 0   # rings of a round base the floor was re-cut round
    round_why: str = ''     # a round base standing on the floor that the floor could not be re-cut round: why
    #                         (a key of edit_seat.ROUND_WHY)
    advice: str = ''
    landing: str = ''

    @property
    def clean(self):
        return not (self.refused or self.error or self.lines())

    @property
    def level(self):
        return 'INFO' if self.clean else 'WARNING'

    def lines(self):
        """Every problem, one short phrase each: what the bake adds, then where the guide crosses itself."""
        out = self.added_lines()
        if self.crossings:
            out.append(self.crossing_line())
        return out

    def tight_line(self):
        n = len(self.tight)
        x, y, _z = self.tight[0]
        where = f'at x {x:.1f}, y {y:.1f}' if n == 1 else f'in {n} places (the first at x {x:.1f}, y {y:.1f})'
        return (f'The guide turns back on itself within the piece\'s width {where}: too tight for the piece to narrow '
                f'round, so the faults are most likely there. Ease that bend (move a guide point out) or make the '
                f'piece narrower.')

    def added_lines(self):
        out = []
        for key, one, many in PROBLEMS:
            n = self.added.get(key, 0)
            if n:
                out.append(f'{n} {one if n == 1 else many}')
        if self.floor_lost >= FLOOR_REPORTED:
            out.append(f'about {self.floor_lost:.1f} tiles² of floor outside the piece taken out')
        if self.unwelded:
            out.append(f'{self.unwelded} {"vertex" if self.unwelded == 1 else "vertices"} left unwelded')
        return out

    def crossing_line(self):
        n = len(self.crossings)
        x, y, _z = self.crossings[0]
        where = f'at x {x:.1f}, y {y:.1f}' if n == 1 else f'in {n} places (the first at x {x:.1f}, y {y:.1f})'
        return f'the guide crosses itself {where}'

    @property
    def message(self):
        if self.error:
            return (f'{self.piece}: the check could not finish ({self.error}). Bake and Join may fail too; nothing '
                    f'was changed.')
        if self.refused:
            if not self.target:
                return f'{self.piece}: {self.refused}'
            return f'{self.piece}: Bake and Join would refuse. {self.refused}'
        if self.clean:
            suffix = f' Stair fit — {self.landing}.' if self.landing else ''
            return 'Bakes clean' + (f' into {self.target}' if self.target else ' (the piece on its own)') + '.' + suffix
        out = []
        added = self.added_lines()
        if added:
            help_text = self.advice or 'Adjust the guide or inspect a mesh copy with Check Level Mesh > Select to see where.'
            out.append(f'Would add: {", ".join(added)}. {help_text}')
        if self.crossings:
            line = self.crossing_line()
            out.append(f'{line[0].upper()}{line[1:]} seen from above, at about the same height: the piece runs '
                       f'through itself there. Move a guide point so the run does not cross, or lift one run clear '
                       f'of the other.')
        if self.tight and added:
            out.append(self.tight_line())
        if self.round_why and added:
            from .edit_seat import ROUND_WHY
            out.append(f'The floor would be cut along its base, not re-cut round it: '
                       f'{ROUND_WHY.get(self.round_why, self.round_why)}.')
        return ' '.join(out)

    def as_dict(self):
        return {'piece': self.piece, 'target': self.target, 'refused': self.refused, 'error': self.error,
                'landing': self.landing,
                'added': dict(self.added), 'floor_lost': round(self.floor_lost, 3), 'unwelded': self.unwelded,
                'crossings': [[round(c, 3) for c in p] for p in self.crossings],
                'tight': [[round(c, 3) for c in p] for p in self.tight], 'clean': self.clean}


# -- leaving the file as it was ---------------------------------------------------------------------------------

def _pools():
    for attr in dir(bpy.data):
        if attr.startswith('_') or attr in {'screens', 'window_managers', 'workspaces', 'libraries'}:
            continue
        pool = getattr(bpy.data, attr, None)
        if isinstance(pool, bpy.types.bpy_prop_collection) and hasattr(pool, 'remove'):
            yield attr, pool


def _snapshot():
    """The name of every datablock, by kind."""
    out = {}
    for attr, pool in _pools():
        try:
            out[attr] = {i.name_full for i in pool}
        except AttributeError:
            continue
    return out


def _restore(snapshot):
    """Delete every datablock made since `snapshot`: together in one bpy.data.batch_remove (each removal on its own
    is a pass over every datablock in the file to clear its users), or, if Blender refuses that, one at a time."""
    made = []
    for attr in ['scenes', 'collections', 'objects'] + [a for a in snapshot if a not in ('scenes', 'collections', 'objects')]:
        pool = getattr(bpy.data, attr, None)
        if pool is not None and attr in snapshot:
            made.extend(i for i in pool if i.name_full not in snapshot[attr])
    if not made:
        return
    try:
        bpy.data.batch_remove(made)
    except (RuntimeError, TypeError, ReferenceError):
        _restore_each(snapshot)


def _restore_each(snapshot):
    """Delete every datablock made since `snapshot` (scenes, collections and objects first, so nothing is in use)."""
    for attr in ['scenes', 'collections', 'objects'] + [a for a in snapshot if a not in ('scenes', 'collections', 'objects')]:
        pool = getattr(bpy.data, attr, None)
        if pool is None or attr not in snapshot:
            continue
        for name in [i.name_full for i in pool if i.name_full not in snapshot[attr]]:
            item = next((i for i in pool if i.name_full == name), None)
            try:
                if item is not None:
                    pool.remove(item)
            except (RuntimeError, TypeError, ReferenceError):
                pass


# -- the copies -------------------------------------------------------------------------------------------------

def _copy_props(src, dst):
    for prop in src.bl_rna.properties:
        if prop.identifier == 'rna_type' or prop.is_readonly:
            continue
        try:
            setattr(dst, prop.identifier, getattr(src, prop.identifier))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            pass


def _scene_like(scene):
    """A scene that measures like `scene`: the add-on's settings (the tile size) and the units."""
    tmp = bpy.data.scenes.new(SCENE)
    _copy_props(scene.ps1_settings, tmp.ps1_settings)
    for name in ('system', 'scale_length', 'length_unit'):
        try:
            setattr(tmp.unit_settings, name, getattr(scene.unit_settings, name))
        except (AttributeError, TypeError, ValueError):
            pass
    return tmp


def _copy_object(ob, scene):
    """A copy of `ob` with its own data, in the place in the world `ob` is, linked to `scene` and visible."""
    world = ob.matrix_world.copy()
    new = ob.copy()
    new.data = ob.data.copy()
    if new.parent is not None:
        new.parent = None
        new.matrix_world = world
    new.hide_viewport = False
    new.hide_render = False
    scene.collection.objects.link(new)
    return new


# -- measuring --------------------------------------------------------------------------------------------------

def _read(mesh):
    """A BMesh of `mesh` with its tables, indices and face normals ready for _audit and _floor. Free it after."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    for seq in (bm.verts, bm.edges, bm.faces):
        seq.ensure_lookup_table()
        seq.index_update()
    bm.normal_update()
    return bm


def _audit(context, ob, mesh, hidden, contact_z=None):
    """(audit counts, {check: world position of each offender}, the floor) of `mesh` standing where `ob` stands."""
    from . import mesh_workshop
    bm = _read(mesh)
    try:
        result = mesh_workshop.level_audit(context, ob, bm, hidden=hidden, straight=contact_z is not None)
        M = ob.matrix_world
        if contact_z is not None:
            # Offset trials must not open the ground. A fence can have
            # deliberately open rail ends well above the floor.
            z, tolerance = contact_z
            result['foot_boundary'] = sum(e.is_boundary and all(
                abs((M @ v.co).z - z) <= tolerance for v in e.verts) for e in bm.edges)
            result['loose'] = sum(e.is_wire for e in bm.edges) + sum(not v.link_edges for v in bm.verts)
        off = result['offenders']
        mid = lambda e: M @ ((e.verts[0].co + e.verts[1].co) / 2)
        where = {
            'tees': [M @ bm.verts[i].co for i in off['tees']],
            'over_shared_edges': [mid(bm.edges[i]) for i in off['over_shared_edges']],
            'inconsistent_edges': [mid(bm.edges[i]) for i in off['inconsistent_edges']],
        }
        for key in ('hidden', 'crossing', 'ngons', 'degenerate'):
            where[key] = [M @ bm.faces[i].calc_center_median() for i in off[key]]
        floor = _floor(bm, M)
    finally:
        bm.free()
    return {k: v for k, v in result.items() if k != 'offenders'}, where, floor


# The last audit of a target as it was before a bake: [(what it depends on, (counts, offender positions))].
_HELD_BEFORE = []


def _audit_before(context, ob, mesh, hidden, contact_z=None):
    """`_audit` of the target as it was before the bake, its counts and offenders kept for the next check of the same
    target. A level is checked again unchanged far more often than it changes: Check Before Baking and then Bake and
    Join (whose own check is a full one), each Offset or Thickness trial of Fit Join Clearance, Bake Bridge to Mesh
    after its preview. On a 30,000-face level the audit is a quarter of a join. It is kept only for exactly the same
    mesh (every stored value, as a bake's record fingerprints it), standing where it stood, in the same tile, with the
    same role table (water is see-through) and judged the same way, so it is the audit a fresh read would give. The
    floor (_floor, a list as long as the level) is read again each time: kept, its tens of thousands of small objects
    slowed every later garbage collection by more than the read costs."""
    from . import contract
    key = (bake_history.mesh_print(mesh), tuple(tuple(row) for row in ob.matrix_world), repr(ob.get('ps1_piece_tile')),
           core().tile_size(context), contract.role_names(ob), bool(hidden), contact_z)
    if _HELD_BEFORE and _HELD_BEFORE[0][0] == key:
        counts, where = _HELD_BEFORE[0][1]
        bm = _read(mesh)
        try:
            floor = _floor(bm, ob.matrix_world)
        finally:
            bm.free()
    else:
        _HELD_BEFORE.clear()
        counts, where, floor = _audit(context, ob, mesh, hidden, contact_z)
        _HELD_BEFORE.append((key, (counts, where)))
    # copies: a caller keeps the counts (BakeCheck.before) and could change them
    return dict(counts), {k: list(v) for k, v in where.items()}, floor


def _floor(bm, M):
    """The up-facing faces of a mesh in the world: [(corner positions, key)]. The key names a face by its corners
    alone, so a face the bake left as it was has the same one before and after."""
    normals = M.to_3x3().inverted_safe().transposed()
    quantum = 1e-3
    out = []
    # Shared floor corners are usually visited four times. Reuse the exact
    # world-space value and rounded key for this audit only.
    cache = {}
    for f in bm.faces:
        normal = normals @ f.normal
        if normal.length < 1e-9 or normal.normalized().z <= 0.5:
            continue
        corners, keys = [], []
        for v in f.verts:
            pair = cache.get(v)
            if pair is None:
                c = M @ v.co
                pair = cache[v] = (c, (round(c.x / quantum), round(c.y / quantum), round(c.z / quantum)))
            corners.append(pair[0])
            keys.append(pair[1])
        out.append((corners, frozenset(keys)))
    return out


def _added(before, after, tile):
    """How many offenders in `after` have none of `before` within NEAR tiles."""
    if not before:
        return len(after)
    kd = kdtree.KDTree(len(before))
    for i, p in enumerate(before):
        kd.insert(p, i)
    kd.balance()
    return sum(1 for p in after if not kd.find_range(p, NEAR * tile))


def _tree(mesh, matrix):
    """A ray tree of `mesh` standing where `matrix` puts it. On a mirrored object the corners run the other way round
    in the world, so they are reversed here: the tree's normals then point the way the faces show (a mirrored level's
    floor read as facing down, and any bake into it as taking floor out)."""
    flip = mesh_audit.mirrors(matrix)
    return BVHTree.FromPolygons([matrix @ v.co for v in mesh.vertices],
                                [tuple(reversed(p.vertices[:])) if flip else p.vertices[:] for p in mesh.polygons],
                                epsilon=0.0)


def floor_lost(before, after, surface, covers, tile):
    """Tiles squared of floor that was there before the bake and is not after, outside the piece.
    `before` / `after`: the up-facing faces (`_floor`); `surface`: a BVHTree of the mesh after the bake; `covers(point)`:
    True where a vertical line through the point crosses a face of the piece. A face with the same corners before and
    after is still there; every other old face is sampled on a fine grid (equal-area cells), and a point counts as
    lost when a ray from just above it, straight down, finds no up-facing surface."""
    kept = {key for _corners, key in after}
    eps = 0.01 * tile
    down = Vector((0, 0, -1))
    lost = 0.0
    for corners, key in before:
        if key in kept:
            continue
        for k in range(1, len(corners) - 1):                # a fan of triangles
            a, b, c = corners[0], corners[k], corners[k + 1]
            area = (b - a).cross(c - a).length / 2
            if area < 1e-12:
                continue
            n = max(1, min(16, math.ceil(max((b - a).length, (c - a).length, (c - b).length) / (SAMPLE * tile))))
            cells = [((i + 1 / 3) / n, (j + 1 / 3) / n) for i in range(n) for j in range(n - i)] + \
                    [((i + 2 / 3) / n, (j + 2 / 3) / n) for i in range(n - 1) for j in range(n - 1 - i)]
            for u, v in cells:
                p = a + (b - a) * u + (c - a) * v
                hit = surface.ray_cast(p + Vector((0, 0, eps)), down, 3 * eps)
                if hit[0] is not None and hit[1].z > 0.5:
                    continue                                 # still floor here
                if covers(p):
                    continue                                 # under the piece itself
                lost += area / len(cells)
    return lost / (tile * tile)


def _piece_mesh(context, piece):
    graph = context.evaluated_depsgraph_get()
    return core().mesh_from_evaluated(piece, graph)           # the mesh the real bake joins


# -- the check --------------------------------------------------------------------------------------------------

def target_of(piece):
    """The mesh the piece would be baked into: what Bake and Join joins into (its attached mesh), or the starting mesh
    of a Live Bridge; None for a piece with none."""
    from .live_from_edges import attach_target
    from .live_bridge import is_bridge
    if is_bridge(piece):
        t = piece.ps1_live_bridge.attach_to
        return t if t is not None and t.type == 'MESH' else None
    return attach_target(piece)


def is_live_piece(ob):
    """A live piece the check understands: one with a target to bake into, or any of the add-on's live pieces."""
    from . import live_bend, live_node_assets, spline_shapes
    from .live_bridge import is_bridge
    if ob is None or ob.type not in {'CURVE', 'MESH'}:
        return False
    from .path_group import get_path_modifier
    return (target_of(ob) is not None or live_node_assets.asset_id(ob) is not None or is_bridge(ob)
            or spline_shapes.is_shape(ob) or get_path_modifier(ob) is not None or live_bend.bent_piece(ob) is not None)


def guide_polylines(ob):
    """The guide of a live piece on a curve as world-space polylines: [(points (n x 3), cyclic)]. Bezier segments are
    sampled BEZIER_STEPS times; poly and NURBS splines use their points. A stored run is left out."""
    from mathutils.geometry import interpolate_bezier
    if ob is None or ob.type != 'CURVE':
        return []
    out = []
    M = ob.matrix_world
    profiles = ob.get('ps1_live_asset') in {'live_cave', 'live_tunnel'}
    for spline in ob.data.splines:
        # A cave stores each mouth as a closed cross-section. Its sill deliberately meets
        # the path. Only the open spine and its branch runs describe travel.
        if profiles and spline.use_cyclic_u:
            continue
        points = spline.bezier_points if spline.type == 'BEZIER' else spline.points
        if len(points) and all(p.radius < 1e-6 for p in points):
            # a stored run (Transition: the run of edges Stairs or Bridge from Edges started on, every radius 0) is
            # data the piece reads, not a part of its guide: the guide's start lies on it
            continue
        if spline.type == 'BEZIER':
            bp = spline.bezier_points
            n = len(bp)
            pairs = [(bp[i], bp[(i + 1) % n]) for i in range(n if spline.use_cyclic_u else n - 1)]
            pts = []
            for a, b in pairs:
                seg = interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, BEZIER_STEPS + 1)
                pts.extend(seg if not pts else seg[1:])
            if spline.use_cyclic_u and len(pts) > 1:
                pts = pts[:-1]                  # the last sample is the first point again
        else:
            pts = [Vector(p.co[:3]) for p in spline.points]
        if len(pts) >= 2:
            out.append((np.array([tuple(M @ Vector(p)) for p in pts]), spline.use_cyclic_u))
    return out


def guide_plan_length(ob):
    """How long the guide of `ob` is seen from above (world units), its stored runs left out."""
    return sum(float(np.linalg.norm(np.diff(pts[:, :2], axis=0), axis=1).sum()) for pts, _cyclic in guide_polylines(ob))


def _guide_segments(ob):
    """The guide's straight segments: starts (n x 3), ends (n x 3), the spline of each, its index along the spline and
    how many segments its spline has when the spline is closed (0 when open)."""
    starts, ends, spline, along, ring = [], [], [], [], []
    for s, (pts, cyclic) in enumerate(guide_polylines(ob)):
        closed = cyclic and len(pts) > 2
        count = len(pts) if closed else len(pts) - 1
        for k in range(count):
            starts.append(pts[k])
            ends.append(pts[(k + 1) % len(pts)])
            spline.append(s)
            along.append(k)
            ring.append(count if closed else 0)
    return (np.array(starts).reshape(-1, 3), np.array(ends).reshape(-1, 3), np.array(spline, int),
            np.array(along, int), np.array(ring, int))


def guide_crossings(ob, tile=2.048, rise=CROSSING_RISE):
    """Where the guide of `ob` crosses itself seen from above with its two runs less than `rise` tiles apart in height
    (one spline crossing itself, or two of its splines crossing): [world (x, y, z)], one per place (crossings within a
    quarter tile of one already found are the same place). A guide passing over itself higher than that is not a
    crossing. Segments that follow on from each other never count."""
    a, b, spline, along, ring = _guide_segments(ob)
    n = len(a)
    found = []
    if n < 2:
        return found
    d = b - a
    lo2, hi2 = np.minimum(a[:, :2], b[:, :2]), np.maximum(a[:, :2], b[:, :2])
    # Filter in XY before gathering segment data. A long guide has millions
    # of pairs but usually only a few nearby runs. Keep the old row-major
    # order so the same point wins when neighbouring hits are coalesced.
    rows = 256
    indices = np.arange(n)
    xmin, ymin = np.ascontiguousarray(lo2.T)
    xmax, ymax = np.ascontiguousarray(hi2.T + 1e-9)
    for first in range(0, n, rows):
        block = slice(first, first + rows)
        rest = slice(first + 1, n)
        nearby = indices[block, None] < indices[rest]
        nearby &= xmin[block, None] <= xmax[rest]
        nearby &= xmax[block, None] >= xmin[rest]
        nearby &= ymin[block, None] <= ymax[rest]
        nearby &= ymax[block, None] >= ymin[rest]
        i, j = np.nonzero(nearby)
        i += first
        j += first + 1
        gap = np.abs(along[i] - along[j])
        same = spline[i] == spline[j]
        keep = ~(same & ((gap == 1) | ((ring[i] > 0) & (gap == ring[i] - 1))))      # next to each other
        i, j = i[keep], j[keep]
        if not len(i):
            continue
        r, sv, qp = d[i, :2], d[j, :2], a[j, :2] - a[i, :2]
        rr, ss = np.einsum('ij,ij->i', r, r), np.einsum('ij,ij->i', sv, sv)
        denom = r[:, 0] * sv[:, 1] - r[:, 1] * sv[:, 0]
        ok = np.abs(denom) > 1e-9 * np.sqrt(rr * ss) + 1e-15
        safe = np.where(ok, denom, 1.0)
        t = (qp[:, 0] * sv[:, 1] - qp[:, 1] * sv[:, 0]) / safe
        u = (qp[:, 0] * r[:, 1] - qp[:, 1] * r[:, 0]) / safe
        # each segment owns its start and not its end, so a crossing exactly on a guide point counts once
        hit = ok & (t >= 0) & (t < 1) & (u >= 0) & (u < 1)
        # a run doubling back along itself: parallel segments on one line that overlap, met at the overlap's middle
        line = ~ok & (rr > 1e-12) & (ss > 1e-12)
        line &= np.abs(qp[:, 0] * r[:, 1] - qp[:, 1] * r[:, 0]) < 1e-5 * tile * np.sqrt(np.where(line, rr, 1.0))
        if line.any():
            span = np.where(line, rr, 1.0)
            t0 = np.einsum('ij,ij->i', qp, r) / span
            t1 = t0 + np.einsum('ij,ij->i', sv, r) / span
            low, high = np.maximum(np.minimum(t0, t1), 0.0), np.minimum(np.maximum(t0, t1), 1.0)
            line &= high - low > 1e-6
            mid = 0.5 * (low + high)
            t = np.where(line, mid, t)
            u = np.where(line, (mid - t0) / np.where(t1 != t0, t1 - t0, 1.0), u)
            hit |= line
        hit &= np.abs((a[i, 2] + t * d[i, 2]) - (a[j, 2] + u * d[j, 2])) < rise * tile
        for idx in np.flatnonzero(hit):
            point = a[i[idx]] + t[idx] * d[i[idx]]
            if all(math.dist(point[:2], f[:2]) > 0.25 * tile for f in found):
                found.append(point)
    return [tuple(float(c) for c in f) for f in found]


def piece_width(ob):
    """The piece's Width input in tiles (a stair flight, a walk, a cliff walk, a cave), or None."""
    mod = next((m for m in getattr(ob, 'modifiers', ()) if m.type == 'NODES' and m.node_group), None)
    if mod is None:
        return None
    api = core()
    ident = api._iface_identifier(mod.node_group, 'Width (tiles)')
    if ident is None:
        return None
    try:
        return float(api.gn_get(mod, ident))
    except (KeyError, TypeError, ValueError):
        return None


def tight_bends(ob, width, tile=2.048, turn=TIGHT_TURN):
    """Where the guide of `ob` turns by more than `turn` degrees in plan within `width` tiles along it: [world (x, y,
    z)], one per place (a tile apart at least). A piece swept along the guide that wide cannot
    narrow round such a bend."""
    found = []
    if not width or width <= 0:
        return found
    reach = width * tile
    for pts, cyclic in guide_polylines(ob):
        P = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in pts]
        if cyclic:
            P = P + P[:1]
        steps, along = [], [0.0]
        for a, b in zip(P, P[1:]):
            d = Vector((b.x - a.x, b.y - a.y))
            steps.append(d)
            along.append(along[-1] + d.length)
        for i, d0 in enumerate(steps):
            if d0.length < 1e-9:
                continue
            for j in range(i + 1, len(steps)):
                if along[j] - along[i + 1] > reach:
                    break
                d1 = steps[j]
                if d1.length < 1e-9:
                    continue
                if math.degrees(d0.angle(d1)) > turn:
                    mid = P[j]
                    if all(math.dist(mid[:2], f[:2]) > tile for f in found):
                        found.append(tuple(mid))
                    break
    return found


def check(context, piece, target=None, hidden=True, alone=False, quick=False, crop=True, round_seat=True, close_gaps=True, contact_z=None):
    """Bake a copy of `piece` into a copy of `target` (default: the mesh it is attached to; the piece alone when there is
    none, or when `alone`) and say what that adds. Returns a BakeCheck. The file, the selection and the undo history are
    not changed (but a copied scene still sharing its original's atlas settings is given its own first, as the next
    settings change would). The optional internal `quick` mode counts the faults where the bake
    changed the mesh only (as a builder's guard does), leave the floor lost out, and find where the THROUGH faults are
    only when there are some; the count is the change in each check's total, not offenders new by position. A quick
    check bakes into a copy of the level cut down to the piece's surroundings unless `crop` is False. `round_seat`: as
    Bake and Join's Re-cut Floor Round Base. `close_gaps` mirrors Transition Strips on the actual bake."""
    from . import live_bend
    piece = live_bend.bent_piece(piece) or piece
    if alone:
        target = None
    elif target is None:
        target = target_of(piece)
    from . import atlas_tiles, piece_fit
    waiting = atlas_tiles.copied_scenes()
    if waiting:
        # repair a copied scene first: the settings written onto the temporary scene below sync it (atlas_tiles.sync
        # repairs every copied scene), and the clean-up then deleted the repair with the rest, its settings group,
        # owner record and split generators, so the copy's live pieces were left with no generator
        atlas_tiles.sync(waiting[0])
    snapshot = _snapshot()
    result = BakeCheck(piece=piece.name, target=target.name if target is not None else '')
    try:
        mod = piece_fit.generator(piece)
        if mod and not mod.show_viewport:
            result.refused = 'Enable the live preview before checking the generated surface.'
        elif problem := piece_fit.outline_problem(piece):
            result.refused = problem
        elif target is None:
            _alone(context, piece, result, hidden)
            if any(result.added.values()):
                result.advice = piece_fit.hint(piece)
        else:
            _baked(context, piece, target, result, hidden, quick, crop, round_seat, close_gaps, contact_z)
    except Exception as exc:                    # a bake that fails here would fail for real: say so, do not crash
        result.error = (str(exc) if isinstance(exc, _Failed) else f'{type(exc).__name__}: {exc}')[:240]
    finally:
        _restore(snapshot)
    profile = piece.get('ps1_live_asset') in {'revolve_profile', 'section_loft'}
    try:
        result.crossings = [] if profile else guide_crossings(piece, core().tile_size(context))
    except Exception:                           # a guide the check cannot read is no reason to fail the check
        result.crossings = []
    try:
        if any(result.added.values()) and not profile:
            result.tight = tight_bends(piece, piece_width(piece), core().tile_size(context))
            if piece.get('ps1_live_asset') == 'battlement':
                from .guide_clearance import lane_hint
                result.advice = lane_hint(piece, piece.get('ps1_piece_tile', core().tile_size(context))) or result.advice
    except Exception:
        result.tight = []
    if target is not None and piece.get('ps1_live_asset') == 'live_room' and result.added_lines():
        # a room fitted on faces has no guide to adjust: say when its Outer Skin is what cannot join (Bake and Join's
        # hold reads this advice, whatever the join would leave: faults, unwelded vertices or floor taken out)
        try:
            from .live_from_edges import ROOM_SKIN_PAST_EDGE, _room_skin_past_floor
            if _room_skin_past_floor(context, piece, target):
                result.advice = ROOM_SKIN_PAST_EDGE
        except Exception:                       # advice only: a test that cannot run says nothing
            pass
    return result


def _in_scene(context, scene, live):
    """The caller's context with `scene` as the scene, `live` as the only selected and the active object."""
    # Blender's selected_objects / active_object come from the open scene whatever scene is overridden: say them too,
    # so the bake sees the copies and never the caller's selection
    layer = scene.view_layers[0]
    layer.objects.active = live
    return context.temp_override(scene=scene, view_layer=layer, active_object=live, object=live,
                                 selected_objects=[live], selected_editable_objects=[live])


def _alone(context, piece, result, hidden):
    scene = _scene_like(context.scene)
    live = _copy_object(piece, scene)
    with _in_scene(context, scene, live):
        mesh = _piece_mesh(bpy.context, live)
        try:
            if not len(mesh.polygons):
                result.refused = 'This piece has no geometry to bake.'
                return
            found, where, _floor_unused = _audit(bpy.context, live, mesh, hidden)
        finally:
            bpy.data.meshes.remove(mesh)
    result.after = found
    result.added = {k: len(where.get(k, [])) for k in KEYS}


_BRIDGE_PROBES = set()


def checking_bridge(ob):
    """Only the temporary bridge on the scratch scene may skip the nested dry run."""
    return ob.as_pointer() in _BRIDGE_PROBES


def _bake_bridge(context, live, base, close_gaps):
    """Bake Bridge to Mesh with Join Into Starting Mesh, as a BakeOutcome."""
    from .live_from_edges import BakeOutcome
    pointer = live.as_pointer()
    _BRIDGE_PROBES.add(pointer)
    try:
        done = bpy.ops.ps1.live_bridge_bake('EXEC_DEFAULT', join=True, close_gaps=close_gaps)
    except RuntimeError as exc:
        return BakeOutcome('CANCELLED', 'ERROR', str(exc).strip(), {})
    finally:
        _BRIDGE_PROBES.discard(pointer)
    if 'FINISHED' not in done:
        return BakeOutcome('CANCELLED', 'WARNING', 'Bake Bridge to Mesh would not run.', {})
    return BakeOutcome('FINISHED', 'INFO', '', {'unwelded': int(base.get('ps1_join_unwelded', 0) or 0)})


class _Failed(Exception):
    """The dry run failed; the message already names the caller's objects, not the copies."""


def _named(text, names):
    """`text` with the names of the copies replaced by the names of what they copy (longest first: Level.001 before Level)."""
    for copy in sorted(names, key=len, reverse=True):
        text = text.replace(copy, names[copy])
    return text


def _baked(context, piece, target, result, hidden, quick=False, crop=True, round_seat=True, close_gaps=True, contact_z=None):
    from .live_from_edges import ATTACH, bake_and_join, join_target_problem
    from .live_bridge import is_bridge
    # Copying a linked duplicate makes it single-user and can mask a real refusal.
    problem = join_target_problem(target)
    if problem:
        result.refused = problem
        return
    bridge = is_bridge(piece)
    # how the real bake will find this piece's history with the target (an earlier bake, a copy of a baked piece, ...)
    state = bake_history.inspect(piece, target).state
    scene = _scene_like(context.scene)
    base = _copy_object(target, scene)
    live = _copy_object(piece, scene)
    names = {base.name: target.name, live.name: piece.name}
    if bridge:
        live.ps1_live_bridge.attach_to = base
    else:
        live[ATTACH] = base
    for key in HISTORY:
        if key in live and state is None:
            del live[key]                                   # no earlier bake into this mesh to take out
    if state is not None:
        live[bake_history.INTO] = base
        live[bake_history.OWNER] = live.name
    try:
        with _in_scene(context, scene, live), bake_history.preview_pair(live, base):
            ctx = bpy.context
            tile = float(base.get('ps1_piece_tile', live.get('ps1_piece_tile', core().tile_size(ctx))))
            footprint_mesh = _piece_mesh(ctx, live)
            # Measure the geometry that actually meets the cliff. Projecting an
            # angled top tread can extend one corner and shorten the other.
            footprint = None

            def measure(mesh):
                nonlocal footprint
                footprint = _tree(mesh, live.matrix_world)

            if not quick:
                top = max([(live.matrix_world @ v.co).z for v in footprint_mesh.vertices] or [0.0]) + 1.0
                covers = lambda p: footprint.ray_cast(Vector((p.x, p.y, top)), Vector((0, 0, -1)))[0] is not None
            if quick and crop and state is None:
                _crop(base, footprint_mesh, live.matrix_world, tile, _round_reach(live, footprint_mesh, tile))
            outcome = (_bake_bridge(ctx, live, base, close_gaps) if bridge else
                       bake_and_join(ctx, live, base, round_seat=round_seat, close_gaps=close_gaps,
                                     measure_landing=None if quick else measure))
            if outcome.status != 'FINISHED':
                result.refused = _named(outcome.message, names)
                return
            result.unwelded = int(outcome.details.get('unwelded', 0) or 0)
            result.landing = outcome.details.get('landing', '')
            result.round_why = str(outcome.details.get('round_why', '') or '')
            result.round_seated = int(outcome.details.get('round', 0) or 0)
            was = bake_history.before_mesh(live)            # the target as it was, this piece's earlier bake out
            if quick:
                _quick(ctx, base, was, result, tile)
                return
            before, where_before, floor_before = _audit_before(ctx, base, was, hidden, contact_z)
            after, where_after, floor_after = _audit(ctx, base, base.data, hidden, contact_z)
            if footprint is None:
                measure(footprint_mesh)
            result.floor_lost = floor_lost(floor_before, floor_after, _tree(base.data, base.matrix_world), covers, tile)
    except Exception as exc:
        raise _Failed(_named(f'{type(exc).__name__}: {exc}', names)) from None
    result.before, result.after = before, after
    # Two new problems beside an existing one can both be within NEAR. A
    # positive net increase must not vanish in the positional comparison.
    result.added = {k: max(_added(where_before.get(k, []), where_after.get(k, []), tile),
                           (after.get(k) or 0) - (before.get(k) or 0)) for k in KEYS}
    for key in THROUGH:
        if result.added[key]:
            result.through.extend(tuple(p) for p in _new_points(where_before.get(key, []), where_after.get(key, []), tile))


def join_issue(checked):
    """Failures and real changes to the target. A guide crossing in plan alone is advisory."""
    if checked.error or checked.refused:
        return checked.error or checked.refused
    return ', '.join(checked.added_lines())


THROUGH = ('crossing', 'hidden', 'over_shared_edges')     # a piece running into the level, not a seam to tidy
CROP_SIDE, CROP_BELOW, CROP_ABOVE = 3.0, 4.5, 1.0         # tiles round the piece a quick check keeps of the level


def _round_reach(piece, piece_mesh, tile):
    """Tiles round a Revolve Profile the quick check keeps of the level: enough for the floor re-cut round its base
    (out to 1.3 times its radius, edit_seat.stand_round) with a face to spare; CROP_SIDE for any other piece."""
    if piece.get('ps1_live_asset') != 'revolve_profile' or not len(piece_mesh.vertices):
        return CROP_SIDE
    from .edit_seat import ROUND_GAP, ROUND_SCALE
    pts = [piece.matrix_world @ v.co for v in piece_mesh.vertices]
    radius = 0.5 * max(max(p.x for p in pts) - min(p.x for p in pts), max(p.y for p in pts) - min(p.y for p in pts))
    return max(CROP_SIDE, (ROUND_SCALE - 1.0) * radius / tile + ROUND_GAP + 2.0)


def _crop(base, piece_mesh, piece_matrix, tile, side=CROP_SIDE):
    """Cut the copy of the level down to the faces within reach of the piece before Bake and Join's quick check bakes
    into it, so the check costs what the piece costs, not what the level does (a fence round a 30-tile yard on a
    10,000-face level: about 1 s a bake). Everything a join does stays well inside: the weld, the seat and stand
    (under and against the piece), Transition Strips (0.75 tile), the drape (feet up to 4 tiles above ground). Only a
    first bake: a re-bake restores the whole mesh from the earlier bake's history first. `side`: tiles kept beside the
    piece (more round a wide Revolve Profile, whose base the floor is re-cut round)."""
    n = len(piece_mesh.vertices)
    me = base.data
    if not n or not me.polygons:
        return
    from . import mesh_audit

    def world(mesh, matrix):
        co, = mesh_audit.mesh_arrays(mesh, 'co')
        m = np.array(matrix)
        return co.astype(np.float64).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
    pc = world(piece_mesh, piece_matrix)
    lo = pc.min(axis=0) - np.array((side, side, CROP_BELOW)) * tile
    hi = pc.max(axis=0) + np.array((side, side, CROP_ABOVE)) * tile
    loops, starts = mesh_audit.mesh_arrays(me, 'corner_verts', 'starts')      # in one call each (not per corner)
    corners = world(me, base.matrix_world)[loops]
    keep = (np.all(np.maximum.reduceat(corners, starts, axis=0) >= lo, axis=1)
            & np.all(np.minimum.reduceat(corners, starts, axis=0) <= hi, axis=1))
    if keep.all():
        return
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in np.flatnonzero(~keep)], context='FACES')
        bm.to_mesh(me)
    finally:
        bm.free()
    me.update()
    base.update_tag()
    bpy.context.view_layer.update()     # the bake reads the level through the depsgraph too (the lying-on test)


def _quick(context, base, was, result, tile):
    """`check(quick=True)`'s count: Check Level Mesh's checks where the bake changed the copy of the target (guard_region,
    as every builder's guard counts), and, only when the piece would add faults running into the level, where they are."""
    from . import mesh_workshop
    keys = tuple(KEYS)
    before, after = bmesh.new(), bmesh.new()
    try:
        before.from_mesh(was)
        after.from_mesh(base.data)
        b, a, _how = mesh_workshop.level_change(context, base, before, after, keys)
    finally:
        before.free()
        after.free()
    result.before, result.after = b, a
    result.added = {k: max(0, (a.get(k) or 0) - (b.get(k) or 0)) for k in KEYS}
    if any(result.added[k] for k in THROUGH):
        _c, where_before, _f = _audit(context, base, was, True)
        _c, where_after, _f = _audit(context, base, base.data, True)
        for k in THROUGH:
            result.through += [tuple(p) for p in _new_points(where_before.get(k, []), where_after.get(k, []), tile)]


def _new_points(before, after, tile):
    """The offenders in `after` with none of `before` within NEAR tiles."""
    if not before:
        return list(after)
    kd = kdtree.KDTree(len(before))
    for i, p in enumerate(before):
        kd.insert(p, i)
    kd.balance()
    return [p for p in after if not kd.find_range(p, NEAR * tile)]


def along_guide(ob, points, tile):
    """(first, last, length): how far along the guide of `ob` (tiles from its first point, along its first spline that
    any point is nearest) the `points` lie, and that spline's length; None when there is no guide."""
    lines = guide_polylines(ob)
    if not lines or not points:
        return None
    best = []
    for p in points:
        q = np.array(tuple(p))
        found = None
        for s, (pts, cyclic) in enumerate(lines):
            a = pts
            b = np.roll(pts, -1, axis=0) if cyclic else pts[1:]
            a = a if cyclic else pts[:-1]
            d = b - a
            seg = np.linalg.norm(d, axis=1)
            fac = np.clip(np.einsum('ij,ij->i', q - a, d) / np.maximum(seg ** 2, 1e-12), 0.0, 1.0)
            dist = np.linalg.norm(a + d * fac[:, None] - q, axis=1)
            k = int(np.argmin(dist))
            start = float(np.sum(seg[:k]))
            if found is None or dist[k] < found[0]:
                found = (float(dist[k]), s, start + float(fac[k] * seg[k]), float(np.sum(seg)))
        best.append(found)
    spline = min(best)[1]
    on = [b for b in best if b[1] == spline]
    return min(b[2] for b in on) / tile, max(b[2] for b in on) / tile, on[0][3] / tile


# -- the button -------------------------------------------------------------------------------------------------

class PS1_OT_live_bake_check(bpy.types.Operator):
    """Check the generated faces of a live piece or path on a temporary copy.
For an attached piece, test the join on a copy of its target and report new faults and lost floor area.
Nothing in your file changes"""
    bl_idname = 'ps1.live_bake_check'
    bl_label = 'Check Before Baking'
    bl_options = {'REGISTER', 'UNDO'}   # F9 offers Hidden & Coincident Faces; it changes nothing, so the step is empty

    hidden: BoolProperty(name='Hidden & Coincident Faces', default=True,
                         description='Check for buried and coincident faces across the level. Large targets can '
                                     'take longer. Leave on for a complete check')
    close_gaps: BoolProperty(name='Transition Strips', default=True,
                             description='Test the same short gap closures as the Transition Strips option on the bake')
    round_floor: BoolProperty(name='Re-cut Floor Round Base', default=True,
                              description='Test cutting the floor around each foot instead of along its edges')

    def draw(self, context):
        self.layout.prop(self, 'hidden')
        ob = context.active_object
        if ob is None or target_of(ob) is None:
            return
        from .live_from_edges import PATCH_TUNNEL, STAND_IN, ROUND_STANDING
        kind = ob.get('ps1_live_asset')
        if not ob.get(PATCH_TUNNEL) and kind != 'section_loft':
            self.layout.prop(self, 'close_gaps')
        if kind == 'revolve_profile' or (ob.get(STAND_IN) and kind in ROUND_STANDING):
            self.layout.prop(self, 'round_floor')

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
            return False
        if not is_live_piece(context.active_object):
            cls.poll_message_set('Select a live piece (a fence, battlement, stairs, bridge or other piece still on its '
                                 'guide) to check before baking')
            return False
        return True

    def execute(self, context):
        ob = context.active_object
        started = time.perf_counter()
        outcome = check(context, ob, hidden=self.hidden, close_gaps=self.close_gaps, round_seat=self.round_floor)
        message = outcome.message
        if (not outcome.clean and ob.get('ps1_drawn_on_level') and not outcome.error and not outcome.refused
                and not outcome.crossings and ob.get('ps1_live_asset') in {'fence', 'battlement'}
                and 'Fit Join Clearance' not in message):
            message += ' On a flat guide try Fit Join Clearance.'
        if outcome.clean:
            from .live_bend import bent_piece
            target = target_of(bent_piece(ob) or ob)
            if target is not None and target.type == 'MESH':
                message += f' · {len(target.data.polygons):,} target faces · {time.perf_counter() - started:.2f} s'
            if not self.hidden:
                message += ' · Hidden faces unchecked'
        self.report({outcome.level}, message)
        return {'FINISHED'}


CLASSES = (PS1_OT_live_bake_check,)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
