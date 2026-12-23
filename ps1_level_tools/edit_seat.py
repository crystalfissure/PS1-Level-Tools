# SPDX-License-Identifier: GPL-3.0-or-later
"""Seat a piece's open underside on the wall it stands against, the way the original levels do.

Artisans' bridge over the stream (Spyro 1, tile 27, 21): the bank face is cut along the bridge's two side planes
and along its soffit line, and the soffit edge is welded into that cut, so the underside meets the bank with
real shared edges — no T-junction, no sliver, nothing standing behind the deck. Summer Forest's long bridge lands
on sloped ground instead and ends in an abutment wedge; that is the Live Bridge's own business.

`seat(bm, matrix, edges, tile)` does the Artisans cut for every given open edge that lies on a face of the same
mesh: a vertical cut through each end of the edge run, a cut along the run between them, the panel of wall
enclosed between the run and the piece's top edge removed, and the run welded into the cut. It is what Bake and
Join runs after welding a from-edges piece whose far end stands against a cliff, and what Seat on Wall runs on
the selected edges in Edit Mode.

`stand_round` is the floor step for a round base (a Revolve Profile standing on floor faces), and `ring_region`,
`ring_plan` and `clear_region` are the ring cut it shares with Sunken Pit's round pads."""
import math

import bmesh
import bpy
from bpy.props import BoolProperty
from mathutils import Vector
from mathutils.geometry import intersect_point_tri_2d


def _face_corners(bm, matrix):
    """(corners, starts): every face corner's world position, a (corners, 3) float64 array face by face in mesh order,
    and each face's first corner in it, read in one go through a temporary mesh. None for a mesh without faces."""
    import numpy as np
    from . import edit_common, mesh_audit
    if not len(bm.faces):
        return None
    with edit_common.scratch_mesh() as me:
        bm.to_mesh(me)
        co, starts, idx = mesh_audit.mesh_arrays(me, 'co', 'starts', 'corner_verts')
    m = np.array(matrix, dtype=np.float64)
    w = co.astype(np.float64).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
    return w[idx], starts


def _face_bounds(bm, matrix, corners=None):
    """(lo, hi): each face's world bounds, (faces, 3) float64 arrays in mesh order, from `_face_corners` (given, or
    read now) (a Python pass over every face's corners was most of Bake and Join's time on a big level: 32,000
    faces, about half a second of a 1.3 s fence). None for a mesh without faces."""
    import numpy as np
    corners = corners if corners is not None else _face_corners(bm, matrix)
    if corners is None:
        return None
    corners, starts = corners
    return np.minimum.reduceat(corners, starts, axis=0), np.maximum.reduceat(corners, starts, axis=0)


def _slack(bounds, scale):
    """A hair of float rounding for bounds read in bulk: the per-corner sums Blender does in single floats may put a
    corner that far either way, so tests on these bounds take a superset of what a caller then tests exactly (in
    mesh order: a hair more changes nothing it finds)."""
    import numpy as np
    lo, hi = bounds
    return 1e-5 * scale + 1e-6 * (1.0 + max(float(np.abs(lo).max(initial=0.0)), float(np.abs(hi).max(initial=0.0))))


def _xy_cells(bm, matrix, cell, bounds=None):
    """Each face's XY cell range (four lists i0, i1, j0, j1, in mesh order) from its world bounds (`_face_bounds`),
    grown by the slack, so a face is in every cell a per-corner scan puts it in, and perhaps one more."""
    import numpy as np
    bounds = bounds if bounds is not None else _face_bounds(bm, matrix)
    if bounds is None:
        return [], [], [], []
    lo, hi = bounds
    slack = _slack(bounds, cell)
    return (np.floor((lo[:, 0] - slack) / cell).astype(np.int64).tolist(),
            np.floor((hi[:, 0] + slack) / cell).astype(np.int64).tolist(),
            np.floor((lo[:, 1] - slack) / cell).astype(np.int64).tolist(),
            np.floor((hi[:, 1] + slack) / cell).astype(np.int64).tolist())


class _FaceGrid:
    """The faces by the XY cells their world bounds touch, for a step that does not change the mesh. `near(a, b,
    pad)` gives the faces whose bounds come within `pad` of the segment's bounds, in mesh order, so a loop that takes
    the first face that fits picks the same face as a scan of every face. A face spanning very many cells (a huge
    ground quad) is kept apart and always returned."""

    def __init__(self, bm, matrix, cell, around=None, pad=0.0, bounds=None):
        """`around` (world points) and `pad`: every later `near` asks about segments between these points with at
        most this pad, so only the faces in the cells those questions reach are kept (and the big ones): what `near`
        returns for them is the same, without a dictionary of every face of a big level. `bounds`: the mesh's
        `_face_bounds`, when the caller has read them already."""
        import numpy as np
        self.cell = max(float(cell), 1e-9)
        self.cells = {}
        self.big = []
        cells = self.cells
        i0, i1, j0, j1 = (np.asarray(x, dtype=np.int64) for x in _xy_cells(bm, matrix, self.cell, bounds))
        if not len(i0):
            return
        big = (i1 - i0 + 1) * (j1 - j0 + 1) > 4096
        take = ~big
        if around:
            floor = math.floor
            xs, ys = [p.x for p in around], [p.y for p in around]
            q0, q1 = floor((min(xs) - pad) / self.cell), floor((max(xs) + pad) / self.cell)
            r0, r1 = floor((min(ys) - pad) / self.cell), floor((max(ys) + pad) / self.cell)
            take &= (i1 >= q0) & (i0 <= q1) & (j1 >= r0) & (j0 <= r1)
        bm.faces.ensure_lookup_table()
        faces = bm.faces
        self.big = [(k, faces[k]) for k in np.flatnonzero(big).tolist()]
        rows = np.flatnonzero(take)
        for order, a0, a1, b0, b1 in zip(rows.tolist(), i0[rows].tolist(), i1[rows].tolist(), j0[rows].tolist(),
                                         j1[rows].tolist()):
            item = (order, faces[order])
            for i in range(a0, a1 + 1):
                for j in range(b0, b1 + 1):
                    key = (i, j)
                    got = cells.get(key)
                    if got is None:
                        cells[key] = [item]
                    else:
                        got.append(item)

    def near(self, a, b, pad):
        import math
        floor = math.floor
        found = dict(self.big)
        for i in range(floor((min(a.x, b.x) - pad) / self.cell), floor((max(a.x, b.x) + pad) / self.cell) + 1):
            for j in range(floor((min(a.y, b.y) - pad) / self.cell), floor((max(a.y, b.y) + pad) / self.cell) + 1):
                found.update(self.cells.get((i, j), ()))
        return [found[k] for k in sorted(found)]


class _Floor:
    """The floor faces of one plane while `stand` cuts them, without scanning the mesh each time it asks. A face that
    was floor when this was made stays floor while it is valid (nothing in that step moves a vertex, and a split only
    adds vertices on its edges); a face split off one is tested by `test` whenever it is listed, as a scan would test
    it. Faces are kept by the XY cells of their world bounds (a split-off face by its parent's, which hold it) and
    listed in mesh order, so whatever takes the first that fits takes the face a scan of every face would."""

    def __init__(self, bm, matrix, cell, test, z=None, tol=0.0, box=None, closed=False):
        """`z` (with `tol`) or `box` ((x0, y0), (x1, y1)): what `test` asks of a face's corners, so only the faces
        whose bounds could pass are tested (all at height z within tol; reaching into the box): the same floor,
        without a Python test of every face of a big level."""
        import numpy as np
        self.bm, self.matrix, self.test = bm, matrix, test
        self.cell = max(float(cell), 1e-9)
        self.base = []
        self.added = []
        self.cells = {}
        self.big = []
        self.boxes = {}
        bounds = _face_bounds(bm, matrix)
        if bounds is not None:
            lo, hi = bounds
            slack = _slack(bounds, self.cell)
            maybe = np.ones(len(lo), dtype=bool)
            if z is not None:
                maybe &= (lo[:, 2] >= z - tol - slack) & (hi[:, 2] <= z + tol + slack)
            if box is not None:
                (x0, y0), (x1, y1) = box
                maybe &= (hi[:, 0] >= x0 - slack) & (lo[:, 0] <= x1 + slack) & (hi[:, 1] >= y0 - slack) & \
                    (lo[:, 1] <= y1 + slack)
            if closed:
                # Preserve stand's pre-existing sliver cleanup, including any
                # same-height sliver far outside a closed run's bounding box.
                # is_floor still checks visibility, ownership and exact height.
                for index, f in enumerate(bm.faces):
                    if not maybe[index] and f.calc_area() <= tol * tol:
                        maybe[index] = True
            rows = np.flatnonzero(maybe)
            i0, i1, j0, j1 = (np.asarray(x, dtype=np.int64)[rows].tolist()
                              for x in _xy_cells(bm, matrix, self.cell, bounds))
            bm.faces.ensure_lookup_table()
            faces = bm.faces
            for k, a0, a1, b0, b1 in zip(rows.tolist(), i0, i1, j0, j1):
                f = faces[k]
                if test(f):
                    self.base.append(f)
                    self._keep(f, (a0, a1, b0, b1))
        self.base_set = set(self.base)

    def _cells_of(self, f):
        import math
        pts = [self.matrix @ v.co for v in f.verts]
        i0, i1 = math.floor(min(p.x for p in pts) / self.cell), math.floor(max(p.x for p in pts) / self.cell)
        j0, j1 = math.floor(min(p.y for p in pts) / self.cell), math.floor(max(p.y for p in pts) / self.cell)
        return i0, i1, j0, j1

    def _keep(self, f, box):
        self.boxes[f] = box
        i0, i1, j0, j1 = box
        if (i1 - i0 + 1) * (j1 - j0 + 1) > 4096:
            self.big.append(f)
            return
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                self.cells.setdefault((i, j), []).append(f)

    def split_off(self, parent, child):
        """`child` was split off `parent` (it lies inside the parent's bounds)."""
        if child is None or not child.is_valid:
            return
        self.added.append(child)
        box = self.boxes.get(parent)
        self._keep(child, box if box is not None else self._cells_of(child))

    def _listed(self, faces):
        out = [f for f in faces if (f.is_valid if f in self.base_set else self.test(f))]
        self.bm.faces.index_update()                 # mesh order: what iterating bm.faces gives
        out.sort(key=lambda f: f.index)
        return out

    def all(self):
        return self._listed(self.base + self.added)

    def near(self, x0, x1, y0, y1):
        """The floor faces whose cells meet the box (world XY), a superset of those whose bounds overlap it."""
        import math
        found = set(self.big)
        for i in range(math.floor(x0 / self.cell), math.floor(x1 / self.cell) + 1):
            for j in range(math.floor(y0 / self.cell), math.floor(y1 / self.cell) + 1):
                found.update(self.cells.get((i, j), ()))
        return self._listed(found)


def _split_at_points(edge_list, points, matrix, tol, touched):
    """Give each edge of `edge_list` a vertex where one of `points` ((vertex, world position)) lies inside it, within
    `tol`, taking the first such point in list order; both halves of a split go back on the worklist until none holds
    a point, and new edges are added to `edge_list`. The points are found through a KD-tree, so a long list of edges
    and points costs what the few near each edge cost."""
    from mathutils import kdtree
    if not points or not edge_list:
        return
    tree = kdtree.KDTree(len(points))
    seen = set()
    for i, (v, p) in enumerate(points):
        if v not in seen:            # a vertex listed again (once per floor face) is the same point, found first here
            seen.add(v)
            tree.insert(p, i)
    tree.balance()
    work = list(edge_list)
    while work:
        e = work.pop()
        if not e.is_valid:
            continue
        a, b = matrix @ e.verts[0].co, matrix @ e.verts[1].co
        d = b - a
        if d.length < tol:
            continue
        for i in sorted(i for _co, i, _dist in tree.find_range((a + b) / 2, d.length / 2 + 2 * tol)):
            v, p = points[i]
            if v in e.verts:
                continue
            fac = (p - a).dot(d) / d.length_squared
            if tol / d.length < fac < 1 - tol / d.length and (a.lerp(b, fac) - p).length <= tol:
                _e, nv = bmesh.utils.edge_split(e, e.verts[0], fac)
                touched.add(nv)
                edge_list.append(_e)
                work.extend((e, _e))
                break


def _with_coincident(live, faces, matrix, tol):
    """`live` and the vertices of `faces` lying where one of `live` is, in mesh order (seat's weld_coincident).
    The weld joins only the vertices it is given, and a cut along one of the wall's rows makes no vertex of its own
    where the wall has one, so Seat on Wall left a soffit on a wall's row doubled beside it, an open seam ("0
    vertices welded").

    A vertex whose weld would give an edge three faces is left out, as edit_repair._hold_overshared leaves it (a
    piece open underneath on a cliff top's edge, which has the top and the wall already)."""
    from mathutils import kdtree
    tree = kdtree.KDTree(len(live))
    for i, v in enumerate(live):
        tree.insert(matrix @ v.co, i)
    tree.balance()
    have = set(live)
    added = {}                          # a vertex of `faces` -> the vertex of `live` it lies on
    for f in faces:
        for v in f.verts:
            if v not in have and v not in added and v.is_valid:
                _co, i, dist = tree.find(matrix @ v.co)
                if dist is not None and dist <= tol:
                    added[v] = live[i]
    if not added:
        return live
    # where the weld puts each vertex: `live` among themselves as remove_doubles groups them (the first in mesh order
    # within reach), an added one with the vertex it lies on
    first = {v: live[min(j for _co, j, _d in tree.find_range(matrix @ v.co, tol))] for v in live}
    for _pass in range(16):
        def rep(v):
            return first.get(added.get(v, v), v)
        groups = {}
        for e in {e for v in (*added, *live) for e in v.link_edges}:
            key = frozenset((rep(e.verts[0]), rep(e.verts[1])))
            if len(key) == 2:
                edges, faces_on = groups.setdefault(key, (set(), set()))
                edges.add(e)
                faces_on.update(e.link_faces)
        held = {v for edges, faces_on in groups.values() if len(edges) > 1 and len(faces_on) > 2
                for e in edges for v in e.verts if v in added}
        if not held:
            break
        for v in held:
            del added[v]
    return sorted((*live, *added), key=lambda v: v.index)


class _Ordered(dict):
    """A set that keeps the order things went in. The welds sort the vertices they touched by index, and a vertex a cut
    made has none yet (-1), so in a set those came out by memory address and the same bake could weld and split
    differently from one run to the next (and Check Before Baking's copy differently from the real bake)."""

    def add(self, item):
        self[item] = None

    def update(self, items):
        for item in items:
            self[item] = None


def _xy_overlaps(face, extents, matrix, x0, x1, y0, y1):
    """Whether the face's world XY bounds (cached in `extents`) overlap the box x0..x1, y0..y1."""
    box = extents.get(face)
    if box is None:
        pts = [matrix @ v.co for v in face.verts]
        box = extents[face] = (min(p.x for p in pts), max(p.x for p in pts), min(p.y for p in pts), max(p.y for p in pts))
    return box[0] <= x1 and box[1] >= x0 and box[2] <= y1 and box[3] >= y0


def _plane_distance(face, point, matrix, normal_matrix):
    n = (normal_matrix @ face.normal).normalized()
    return (point - matrix @ face.calc_center_median()).dot(n), n


def _inside(face, point, matrix):
    """Whether `point` (world, on the face's plane) lies inside the face polygon."""
    return _inside_any(face, (point,), matrix)


def _inside_any(face, points, matrix, frames=None):
    """Whether any of `points` (world, on the face's plane) lies inside the face polygon: _inside for each in turn,
    stopping at the first inside, with the face's plane frame worked out once. Bake and Join tests every floor face
    against a dozen or more samples along each foot edge, and building the frame for every sample was nearly all of
    its time on a big level (31 of 38 s for a closed wall round a 30 x 30 tile floor). `frames`: a dict keeping each
    face's frame between calls; whoever changes a face's vertices drops its entry."""
    if frames is not None and face in frames:
        frame = frames[face]
    else:
        frame = _frame(face, matrix)
        if frames is not None:
            frames[face] = frame
    if frame is None:
        return False
    o, u, w, flat, (x0, y0, x1, y1) = frame
    for point in points:
        q = Vector(((point - o).dot(u), (point - o).dot(w)))
        if q.x < x0 or q.x > x1 or q.y < y0 or q.y > y1:
            continue                     # outside the polygon's bounds: in none of its triangles
        for i in range(1, len(flat) - 1):
            if intersect_point_tri_2d(q, flat[0], flat[i], flat[i + 1]):
                return True
    return False


def _frame(face, matrix):
    """(origin, u, w, the corners in (u, w), their bounds widened a hair) for testing points against the face, or
    None for a face with no area."""
    pts = [matrix @ v.co for v in face.verts]
    # the polygon's normal from all its corners (Newell): a cut can leave three collinear corners in a row
    n = Vector()
    for i, p in enumerate(pts):
        q = pts[(i + 1) % len(pts)]
        n += Vector(((p.y - q.y) * (p.z + q.z), (p.z - q.z) * (p.x + q.x), (p.x - q.x) * (p.y + q.y)))
    if n.length < 1e-12:
        return None
    n.normalize()
    u = next(((q - pts[0]) for q in pts[1:] if (q - pts[0]).length > 1e-9), None)
    if u is None:
        return None
    u = (u - n * u.dot(n)).normalized()
    w = n.cross(u)
    flat = [Vector(((p - pts[0]).dot(u), (p - pts[0]).dot(w))) for p in pts]
    eps = 1e-6
    bounds = (min(f.x for f in flat) - eps, min(f.y for f in flat) - eps,
              max(f.x for f in flat) + eps, max(f.y for f in flat) + eps)
    return pts[0], u, w, flat, bounds


def _outline(run_edges, W, t_of, h_of, top, tol):
    """The closed outline (t, h) the run draws on the wall plane, closed along the piece's top."""
    edges = [e for e in run_edges if e.is_valid]
    if not edges:
        return None
    # chain the run's vertices in order
    link = {}
    for e in edges:
        a, b = e.verts
        link.setdefault(a, []).append(b)
        link.setdefault(b, []).append(a)
    ends = [v for v, nb in link.items() if len(nb) == 1]
    start = ends[0] if ends else next(iter(link))
    chain = [start]
    prev = None
    while True:
        nxt = [v for v in link[chain[-1]] if v is not prev and (len(chain) < 2 or v is not chain[-2])]
        nxt = [v for v in nxt if v not in chain]
        if not nxt:
            break
        prev = chain[-1]
        chain.append(nxt[0])
    pts = [(t_of(W[v]), h_of(W[v])) for v in chain]
    if len(pts) < 2:
        return None
    # close along the top: lift both ends to the top line if they are below it
    if top - pts[-1][1] > tol:
        pts.append((pts[-1][0], top))
    if top - pts[0][1] > tol:
        pts.insert(0, (pts[0][0], top))
    return pts


def _in_outline(outline, t, h):
    inside = False
    n = len(outline)
    for i in range(n):
        (t1, h1), (t2, h2) = outline[i], outline[(i + 1) % n]
        if (h1 > h) != (h2 > h):
            x = t1 + (h - h1) * (t2 - t1) / (h2 - h1)
            if x > t:
                inside = not inside
    return inside


def _outline_box(outline):
    """(lowest h, highest h, rightmost t + 1e-6) of an outline: _in_outline(outline, t, h) can be True only when
    lowest <= h < highest (no edge straddles h otherwise) and t < rightmost (an edge is crossed between its ends; 1e-6
    is many times the division's rounding). An outline with a coordinate that is not finite can hold any point; an
    empty one none."""
    if not outline:
        return (1.0, 0.0, 0.0)
    hs = [h for _t, h in outline]
    ts = [t for t, _h in outline]
    if not all(math.isfinite(v) for v in hs + ts):
        return (-math.inf, math.inf, math.inf)
    return (min(hs), max(hs), max(ts) + 1e-6)


def _along(p, q, a, b, tol):
    """Whether the segment a-b lies on the segment p-q."""
    d = q - p
    if d.length <= tol:
        return False
    for x in (a, b):
        f = (x - p).dot(d) / d.length_squared
        if f < -tol / d.length or f > 1 + tol / d.length or (p + d * f - x).length > tol:
            return False
    return True


def _on_outline(bm, matrix, nmat, e, a, b, piece, tol, planes, tops, ground=None, grid=None):
    """A flight's open edge inside no wall face may lie along a wall face's own edge: a cheek on the corner line
    where two faces of the cliff meet, or the flight's top along the ledge edge. A cheek joins the run of every wall
    plane it bounds; a top edge is kept apart (`tops`), to bound the panel on its plane. `grid`: a _FaceGrid of the
    mesh as it stands, to look only at the faces near the edge (in mesh order, as a scan of every face): a face
    whose edge runs along the open edge, or the other way round, comes within 2 * tol of it."""
    up = Vector((0.0, 0.0, 1.0))
    d = b - a
    if d.length <= tol:
        return
    seen = set()
    for f in (bm.faces if grid is None else grid.near(a, b, 2 * tol)):
        if f in piece or f.hide or any(v in e.verts for v in f.verts):
            continue
        da, n = _plane_distance(f, a, matrix, nmat)
        db, _n = _plane_distance(f, b, matrix, nmat)
        if abs(da) > tol or abs(db) > tol or n.cross(up).length < 1e-6 or (ground is not None and n.z > ground):
            continue
        c = matrix @ f.calc_center_median()
        key = (tuple(round(x, 3) for x in n), round(c.dot(n) / tol))
        # the open edge along the face's edge, or the face's edge along it: a cheek as tall as the cliff spans the
        # cliff's side edge row by row (a flight exactly as wide as the cliff)
        if key in seen or not any(_along(p, q, a, b, tol) or _along(a, b, p, q, tol)
                                  for p, q in ((matrix @ x.verts[0].co, matrix @ x.verts[1].co) for x in f.edges)):
            continue
        along = n.cross(up).normalized()
        rise = along.cross(n).normalized()
        if abs(d.dot(rise)) > abs(d.dot(along)):
            planes.setdefault(key, [n, c, []])[2].append(e)
        elif c.dot(rise) < min(a.dot(rise), b.dot(rise)) - tol:      # the wall hangs below it: its top line
            tops.setdefault(key, [n, c, []])[2].append(e)
        else:
            continue
        seen.add(key)


def _corner_panel(matrix, n, c, along, rise, run, top_edges, feet_z, tol):
    """The bottom line of the wall panel a flight encloses on a plane holding fewer than two of its cheeks: from the
    plane's cheek or corner to the other, at the depth every cheek reaches. None when the cheeks disagree."""
    if not feet_z or max(feet_z) - min(feet_z) > tol or abs(rise.z) < 1e-6:
        return None
    d = c.dot(n)
    h = (min(feet_z) - n.z * d) / rise.z
    ts = [(matrix @ v.co).dot(along) for e in list(run) + list(top_edges) for v in e.verts]
    lo, hi = min(ts), max(ts)
    if hi - lo <= tol:
        return None
    return ((n * d + along * lo + rise * h, n * d + along * hi + rise * h),)


def _on_surface_boundary(face, a, b, matrix, nmat, tol):
    """Whether the segment a-b runs along an edge of the face that is the edge of the whole wall surface (the
    ledge edge a deck stands on, with ground beyond it): such an edge is not an underside on the wall. An edge
    along a seam between two coplanar wall faces still counts as on the wall."""
    n = (nmat @ face.normal).normalized()
    for e in face.edges:
        p, q = matrix @ e.verts[0].co, matrix @ e.verts[1].co
        d = q - p
        if d.length < tol:
            continue
        if not all(((x - p) - d * ((x - p).dot(d) / d.length_squared)).length <= tol for x in (a, b)):
            continue
        coplanar = any(f is not face and abs((nmat @ f.normal).normalized().dot(n)) > 0.99
                       for f in e.link_faces)
        return not coplanar
    return False


def seat(bm, matrix, edges, tile, avoid=(), close_sides=False, ground=None, weld_coincident=False, arcade=False):
    """Cut the faces the given open edges lie on so those edges become shared edges, drop the wall panel the
    piece encloses, and weld. `avoid` are faces that may never be cut (the piece's own). `close_sides`: a run of
    only vertical edges (a flight going down from a cliff top touches the wall with its cheeks' end edges) is
    treated as enclosing the wall between their feet; leave it off for a piece open underneath (a bridge with no
    underside), or the wall behind it would be taken out and seen from below. Returns
    (edges seated, faces removed, vertices welded). `ground`: faces whose normal rises more steeply than this (its
    z) are ground to stand on, not wall (after `drape` has put feet on a slope).

    `weld_coincident` (Seat on Wall): also split the piece's sides at the wall's vertices and weld the wall's
    vertices lying on the piece's (a wall with rows and columns: a soffit on a row, a row ending on a side). Bake and
    Join leaves it off: its own join and T-junction split after the seating weld those, and say what they welded."""
    tol = 0.02 * float(tile)
    nmat = matrix.to_3x3().inverted_safe().transposed()
    up = Vector((0.0, 0.0, 1.0))
    edges = [e for e in edges if e.is_valid and e.is_boundary and not e.hide]
    if not edges:
        return 0, 0, 0
    piece = set(avoid) | {f for e in edges for v in e.verts for f in v.link_faces}
    # 1 · which wall plane each open edge lies on (the face under its middle names the plane)
    planes = {}                                   # (normal, offset) key -> [normal, point, [edges]]
    tops = {}                                     # key -> the piece's edges along that wall's top line
    frames = {}                                   # nothing in this step changes the mesh: one frame per face
    corners = _face_corners(bm, matrix)           # read once: the grid here, and each plane's wall faces below
    grid = _FaceGrid(bm, matrix, tile, [matrix @ v.co for e in edges for v in e.verts], 2 * tol,  # nor the faces
                     _face_bounds(bm, matrix, corners))                                   # near each edge
    for e in edges:
        a, b = matrix @ e.verts[0].co, matrix @ e.verts[1].co
        for f in grid.near(a, b, 2 * tol):
            if f in piece or f.hide or any(v in e.verts for v in f.verts):
                continue
            da, n = _plane_distance(f, a, matrix, nmat)
            db, _n = _plane_distance(f, b, matrix, nmat)
            if abs(da) <= tol and abs(db) <= tol and not _on_surface_boundary(f, a, b, matrix, nmat, tol) and _inside_any(
                    f, (a.lerp(b, k) for k in (0.5, 0.3, 0.7, 0.4, 0.6)), matrix, frames):
                if abs(n.cross(up).length) < 1e-6 or (ground is not None and n.z > ground):
                    break                                   # a floor: nothing to seat an underside on
                c = matrix @ f.calc_center_median()
                key = (tuple(round(x, 3) for x in n), round(c.dot(n) / tol))
                planes.setdefault(key, [n, c, []])[2].append(e)
                break
        else:
            if close_sides:
                _on_outline(bm, matrix, nmat, e, a, b, piece, tol, planes, tops, ground, grid)
    for key, (n, c, _top) in tops.items():
        planes.setdefault(key, [n, c, []])        # a plane the flight's top crosses with no cheek on it
    tops = {key: top for key, (_n, _c, top) in tops.items()}
    if not planes:
        return 0, 0, 0
    walls = {key: _plane_faces(bm, corners, n, c, tol) for key, (n, c, _run) in planes.items()}   # (still unchanged)
    made = []                     # faces a cut made, or with a corner a snap moved, since then: see _Column
    # A flight whose top run turns a corner of the cliff, or ends on one, encloses wall on more than one plane, and
    # a plane may hold only one of its cheeks, or none: there the flight's top on the ledge edge and the corner
    # lines bound the panel, down to the depth the cheeks reach.
    feet_z = [min((matrix @ v.co).z for v in e.verts) for _n, _c, run in planes.values() for e in run]
    seated = removed = welded = 0
    touched = _Ordered()
    panels = []
    panel_keys = []
    for key, (n, c, run) in planes.items():
        along = n.cross(up).normalized()
        rise = along.cross(n).normalized()            # "up" within the wall plane
        verts = list(dict.fromkeys(v for e in run for v in e.verts))      # in run order: see floor_edges below
        W = {v: matrix @ v.co for v in verts}
        t_of = lambda p, along=along: p.dot(along)
        h_of = lambda p, rise=rise: p.dot(rise)
        # An underside seats. A run of only vertical edges (a flight going down from the ledge touches the wall
        # with its cheeks' end edges; a Live Bridge whose soffit stops short) seats when two of them reach the
        # same depth: the span between their feet is the piece's bottom line on the wall. Otherwise welding the
        # side edges into the wall would give them three faces, so the run is left alone.
        horizontal = [e for e in run if abs(h_of(W[e.verts[0]]) - h_of(W[e.verts[1]]))
                      <= abs(t_of(W[e.verts[0]]) - t_of(W[e.verts[1]]))]
        synthetic = []
        corner = None
        if not horizontal:
            if not close_sides:
                continue
            feet = sorted((min((W[v] for v in e.verts), key=h_of) for e in run), key=t_of)
            if (len(feet) < 2 or t_of(feet[-1]) - t_of(feet[0]) <= tol) and tops.get(key):
                corner = _corner_panel(matrix, n, c, along, rise, run, tops[key], feet_z, tol)
                if corner is None:
                    continue
                verts += [v for v in dict.fromkeys(v for e in tops[key] for v in e.verts) if v not in W]
                W = {v: matrix @ v.co for v in verts}
                synthetic = [corner[0]]
            elif len(feet) < 2 or t_of(feet[-1]) - t_of(feet[0]) <= tol:
                continue
            if corner is None:
                # each side's lowest foot (a side may be several collinear edges, split where the parts meet)
                left = min((p for p in feet if t_of(p) - t_of(feet[0]) <= tol), key=h_of)
                right = min((p for p in feet if t_of(feet[-1]) - t_of(p) <= tol), key=h_of)
                if abs(h_of(left) - h_of(right)) > tol and ground is None:
                    continue                # (draped feet follow the ground: the bottom line slopes with it)
                synthetic = [(left, right)]
        on_plane = lambda p, c=c, n=n: abs((p - c).dot(n)) <= tol
        t_lo, t_hi = min(t_of(p) for p in W.values()), max(t_of(p) for p in W.values())
        h_lo = min(h_of(p) for p in W.values())
        if corner is not None:
            t_lo, t_hi = min(t_lo, t_of(corner[0][0])), max(t_hi, t_of(corner[0][1]))
            h_lo = min(h_lo, h_of(corner[0][0]))
        # The piece's top on this wall: its vertices on the plane within the run (the deck corners welded on
        # the ledge above), and the far ends of the piece's edges rising from the run.
        top = h_lo
        for f in piece:
            for v in f.verts:
                p = matrix @ v.co
                if on_plane(p) and t_lo - tol <= t_of(p) <= t_hi + tol:
                    top = max(top, h_of(p))
        for v in verts:
            for e in v.link_edges:
                p = matrix @ e.other_vert(v).co
                if on_plane(p) and t_lo - tol <= t_of(p) <= t_hi + tol:
                    top = max(top, h_of(p))

        # bound to this plane's values: the weld below calls them again after the loop has moved on
        column = _Column(bm, matrix, piece, tol, on_plane, t_of, h_of, t_lo, t_hi, h_lo, top, walls[key], made)
        _snap_to_lines(verts, W, column(), matrix, tol, 0.05 * float(tile), along, rise, t_of, h_of)
        made.extend(f for v in verts for f in v.link_faces)

        def cut_face(f, co, no):
            """Split face f along the line where the plane (co, no) crosses it, in place: edges the line
            crosses get a vertex (their other face gains a corner, re-split at the end), then the face is
            split between the two points on the line."""
            if not f.is_valid:
                return
            d = {v: (matrix @ v.co - co).dot(no) for v in f.verts}
            if all(x > -tol for x in d.values()) or all(x < tol for x in d.values()):
                return
            hits = []
            for loop in list(f.loops):
                v, w = loop.vert, loop.link_loop_next.vert
                if abs(d[v]) <= tol:
                    hits.append(v)
                elif abs(d[w]) > tol and d[v] * d[w] < 0:
                    fac = d[v] / (d[v] - d[w])
                    _e, nv = bmesh.utils.edge_split(loop.edge, v, fac)
                    touched.add(nv)
                    hits.append(nv)
            seen = []
            for v in hits:
                if v not in seen:
                    seen.append(v)
            if len(seen) < 2 or not f.is_valid:
                return
            a, b = seen[0], seen[-1]
            if any(e.other_vert(a) is b for e in a.link_edges):      # the line is already an edge of the face
                return
            try:
                made.append(bmesh.utils.face_split(f, a, b)[0])
            except ValueError:
                return

        def cut(co, no, faces):
            for f in [f for f in faces if f.is_valid]:
                cut_face(f, co, no)

        def crossed(a, b):
            """Column faces the segment a-b passes through (sampled inside the segment, not at its ends)."""
            out = []
            for f in column():
                if _inside_any(f, (a.lerp(b, k / 16) for k in range(1, 16)), matrix):
                    out.append(f)
            return out

        # 2 · vertical cuts through every vertex of the run (Artisans cuts its bank at the bridge's width,
        #     full height), then a cut along each edge of the run through the faces it crosses
        for t in sorted({round(t_of(p) / tol) * tol for p in W.values()}):
            co = next(p for p in W.values() if abs(t_of(p) - t) <= tol)
            cut(co, along, column())
        for a, b in [(W[e.verts[0]], W[e.verts[1]]) for e in run] + synthetic:
            if (b - a).length > tol:
                cut(a, (b - a).normalized().cross(n), crossed(a, b))

        # 3 · exact welds: a wall edge gets a vertex where a run vertex lies inside it, and a run edge gets one
        #     where a wall vertex lies inside it
        def split_at(edge_list, points):
            # an edge may hold several points (the floor's grid crossing a long foot edge): both halves of a
            # split go back on the worklist until none holds a point
            _split_at_points(edge_list, points, matrix, tol, touched)
        wall_edges = list(dict.fromkeys(e for f in column() for e in f.edges))     # face order, not a set's
        split_at(wall_edges, [(v, W[v]) for v in verts])
        wall_verts = [(v, matrix @ v.co) for f in column() for v in f.verts]
        run_edges = [e for e in run if e.is_valid]
        split_at(run_edges, wall_verts)
        if weld_coincident:
            # and the piece's other edges on this wall (its sides, rising from the run to its top): where the panel
            # comes out, a wall row ending on one was a T-junction. Its top is left alone (the ledge's own edge).
            run_set = set(run_edges)
            bm.edges.index_update()
            sides = sorted({e for f in piece if f.is_valid for e in f.edges if e.is_valid and e not in run_set and all(
                on_plane(matrix @ v.co) and t_lo - tol <= t_of(matrix @ v.co) <= t_hi + tol for v in e.verts)},
                key=lambda e: e.index)
            split_at(sides, [(v, p) for v, p in wall_verts if h_of(p) < top - tol])
        verts = list(dict.fromkeys(v for e in run_edges if e.is_valid for v in e.verts))
        # 4 · the panel the piece encloses: wall faces inside the outline the run draws on the wall, closed
        #     along the piece's top (vertical sides up to the top where the run has none)
        if synthetic:
            # the two side edges, foot to top (a tapered rock's sides lean in), closed along the piece's top
            (a, b), = synthetic
            def head(foot):
                # climb the side from its foot, edge by edge (a side may have been split by the cuts), to its top
                p = foot
                for _ in range(64):
                    up_edges = [e for e in run_edges if e.is_valid and any((matrix @ v.co - p).length <= tol for v in e.verts)]
                    higher = [max((matrix @ v.co for v in e.verts), key=h_of) for e in up_edges]
                    higher = [q for q in higher if h_of(q) > h_of(p) + tol]
                    if not higher:
                        return p
                    p = max(higher, key=h_of)
                return p
            ta, tb = head(a), head(b)
            outline = [(t_of(ta), top), (t_of(a), h_of(a)), (t_of(b), h_of(b)), (t_of(tb), top)]
        else:
            outline = _outline(run_edges, {v: matrix @ v.co for e in run_edges if e.is_valid for v in e.verts},
                               t_of, h_of, top, tol)

        drop_panel = _drop_fn(bm, matrix, column, tol, t_of, h_of, h_lo, top, outline)

        removed += drop_panel()
        # cuts through an existing vertex can leave a zero-area face on the line: drop it
        slivers = [f for f in column() if f.calc_area() <= tol * tol]
        if slivers:
            bmesh.ops.delete(bm, geom=slivers, context='FACES_ONLY')
        seated += len(run)
        touched.update(verts)
        panels.append((column, drop_panel))
        panel_keys.append(key)
    # 5 · weld, re-split any neighbour that gained a corner from the cuts, and take out anything the re-split
    #     left inside the outlines (the order of welds and splits is not fixed, so a remnant can appear here)
    before = len(bm.verts)
    live = sorted((v for v in touched if v.is_valid), key=lambda v: v.index)
    if live:
        if weld_coincident:
            live = _with_coincident(live, list(dict.fromkeys(f for column, _drop in panels for f in column())), matrix,
                                    tol)
        bmesh.ops.remove_doubles(bm, verts=live, dist=tol)
        welded = before - len(bm.verts)
        bm.verts.ensure_lookup_table()
        live = sorted((v for v in live if v.is_valid), key=lambda v: v.index)
        if arcade:
            # A tiled cliff can add several rows to one very narrow end
            # pier. A fan from its top cuts back across the intermediate
            # rows. Choose the short diagonals on both sides of this seam.
            big = list(dict.fromkeys(f for v in live for f in v.link_faces if len(f.verts) > 4))
            if big:
                bmesh.ops.triangulate(bm, faces=big, ngon_method='BEAUTY')
        else:
            _split_ngons(live, tol)
        if panels:                    # the weld remade faces and the splits made more: read the walls again
            corners = _face_corners(bm, matrix)
            for (n, c, _run), (column, _drop) in zip((planes[key] for key in panel_keys), panels):
                column.rebase(_plane_faces(bm, corners, n, c, tol))
            made.clear()
        for column, drop_panel in panels:
            removed += drop_panel()
            slivers = [f for f in column() if f.calc_area() <= tol * tol]
            if slivers:
                bmesh.ops.delete(bm, geom=slivers, context='FACES_ONLY')
    return seated, removed, welded


def _snap_to_lines(verts, W, faces, matrix, tol, snap, along, rise, t_of, h_of):
    """Slide each run vertex lying just beside a column or a row of the wall (further than the cuts' `tol`, which
    would cut through the wall's own vertex, and within `snap`) onto it, along the wall, and update W. Cut where it
    lies, it leaves a sliver that thin beside the wall's edge and a corner on the far side within a hair of it: a Cliff
    Walk whose side came 0.02 tile off the wall's tile line left a T-junction on it (chain 47 of the defaults bake
    sweep, seed 12). A vertex moves at most a quarter of its shortest edge."""
    pts = [matrix @ v.co for f in faces for v in f.verts]
    if not pts:
        return
    lines = (sorted({t_of(p) for p in pts}), sorted({h_of(p) for p in pts}))
    inv = matrix.inverted_safe()
    for v in verts:
        p = W[v]
        shift = Vector((0.0, 0.0, 0.0))
        for values, coord, axis in ((lines[0], t_of(p), along), (lines[1], h_of(p), rise)):
            near = min(values, key=lambda x: abs(x - coord))
            if tol < abs(near - coord) <= snap:
                shift += axis * (near - coord)
        if shift.length < 1e-9:
            continue
        shortest = min(((matrix @ e.other_vert(v).co) - p).length for e in v.link_edges) if v.link_edges else 0.0
        if shift.length > 0.25 * shortest:
            continue
        v.co = inv @ (p + shift)
        W[v] = p + shift


def _plane_faces(bm, corners, n, c, tol):
    """The faces (`_face_corners`, read before any change since) whose every corner lies within `tol` of the plane
    through c with normal n, and a hair more for float rounding: (faces in mesh order, their lowest and highest
    (t, h) along and up the plane as two (faces, 2) arrays, that hair)."""
    import numpy as np
    if corners is None:
        return [], np.zeros((0, 2)), np.zeros((0, 2)), 0.0
    corners, starts = corners
    along = n.cross(Vector((0.0, 0.0, 1.0))).normalized()
    rise = along.cross(n).normalized()
    slack = 1e-4 * (1.0 + float(np.abs(corners).max(initial=0.0)))
    d = corners @ np.array(tuple(n), dtype=np.float64) - float(c.dot(n))
    rows = np.flatnonzero(np.maximum.reduceat(np.abs(d), starts) <= tol + slack)
    th = corners @ np.array((tuple(along), tuple(rise)), dtype=np.float64).T
    bm.faces.ensure_lookup_table()
    faces = bm.faces
    return ([faces[k] for k in rows.tolist()], np.minimum.reduceat(th, starts, axis=0)[rows],
            np.maximum.reduceat(th, starts, axis=0)[rows], slack)


class _Column:
    """Every wall face on one plane that the piece's footprint touches, as the cuts leave them: calling it gives what
    a test of every face of the mesh gives, in mesh order (see _Ordered: the cuts and welds go in that order), but
    tests only the faces that could pass (a test of all of a 40,000-face level took 53 ms, and a plane asks
    twice for each edge of its run and seven times more; an 11-edge run took 1.3 s beside a big floor far off).
    Those are the faces `wall` (`_plane_faces`) gives that reach the footprint, and `made`, which the seat's planes
    share: each face a cut made since that read, and each face with a corner a snap moved. Nothing else moves a face
    meanwhile (a cut's new vertex lies on an edge, within its face's extents), and the weld at the end, which does,
    reads the walls again (`rebase`)."""

    def __init__(self, bm, matrix, piece, tol, on_plane, t_of, h_of, t_lo, t_hi, h_lo, top, wall, made):
        self.bm, self.matrix, self.piece, self.tol, self.on_plane, self.t_of, self.h_of = \
            bm, matrix, piece, tol, on_plane, t_of, h_of
        self.t_lo, self.t_hi, self.h_lo, self.top = t_lo, t_hi, h_lo, top
        self.made = made
        self.rebase(wall)

    def rebase(self, wall):
        import numpy as np
        faces, lo, hi, slack = wall
        pad = self.tol + slack
        keep = (hi[:, 0] >= self.t_lo - pad) & (lo[:, 0] <= self.t_hi + pad) & (hi[:, 1] >= self.h_lo - pad) & \
            (lo[:, 1] <= self.top + pad)
        self.base = [faces[k] for k in np.flatnonzero(keep).tolist()]

    def __call__(self):
        matrix, piece, tol, on_plane, t_of, h_of = self.matrix, self.piece, self.tol, self.on_plane, self.t_of, self.h_of
        t_lo, t_hi, h_lo, top = self.t_lo, self.t_hi, self.h_lo, self.top
        out = []
        for f in dict.fromkeys(f for f in self.base + self.made if f.is_valid):
            if f in piece or f.hide:
                continue
            pts = [matrix @ v.co for v in f.verts]
            if not all(on_plane(p) for p in pts):
                continue
            ts = [t_of(p) for p in pts]
            hs = [h_of(p) for p in pts]
            if max(ts) < t_lo - tol or min(ts) > t_hi + tol or max(hs) < h_lo - tol or min(hs) > top + tol:
                continue
            out.append(f)
        if out:
            self.bm.faces.index_update()                 # mesh order: what iterating bm.faces gives
            out.sort(key=lambda f: f.index)
        return out


def _drop_fn(bm, matrix, column, tol, t_of, h_of, h_lo, top, outline):
    def drop_panel():
        """Take out the wall faces inside the outline the piece draws on this plane."""
        if outline is None or top - h_lo <= tol:
            return 0
        panel = []
        for f in column():
            cc = matrix @ f.calc_center_median()
            if _in_outline(outline, t_of(cc), h_of(cc)) and f.calc_area() > tol * tol:
                panel.append(f)
        if panel:
            bmesh.ops.delete(bm, geom=panel, context='FACES')
        return len(panel)
    return drop_panel


def _open_wall_ends(edges, run, matrix, tol):
    """Pair the two feet of each uncapped wall end by following its actual exposed rim."""
    from types import SimpleNamespace
    used = set(run)
    feet = {v for chain in _open_chains(run) for v in (chain[0], chain[-1])}
    for chain in _open_chains([e for e in edges if e not in used]):
        a, b = chain[0], chain[-1]
        if len(chain) < 4 or a not in feet or b not in feet:
            continue
        x, y = matrix @ a.co, matrix @ b.co
        if (x - y).to_2d().length <= tol or abs(x.z - y.z) > tol:
            continue
        # Neither a cap nor an edge is inserted in the wall. Only close
        # the footprint for cutting the floor and choosing its inside.
        if all(min((matrix @ v.co - p).to_2d().length for p in (x, y)) <= tol for v in chain):
            yield SimpleNamespace(verts=(a, b))


def _closed_run(edges):
    degree = {}
    for edge in edges:
        for v in edge.verts:
            degree[v] = degree.get(v, 0) + 1
    return bool(degree) and all(n == 2 for n in degree.values())


def stand(bm, matrix, edges, tile, avoid=(), footing=''):
    """The floor counterpart of `seat`: a piece standing on a floor (an arcade's piers, a tower's foot, a flight's
    cheeks) has open foot edges lying on floor faces. Each floor face is cut along those edges and welded to
    them, and where the foot edges close a loop (a pier's four sides) the floor inside the loop — inside the
    piece, never seen — is removed, so the piece stands on the floor sharing its vertices, as every wall, pier
    and step does in the original levels. Returns (edges stood, faces removed, vertices welded)."""
    tol = 0.02 * float(tile)
    # At a yard corner the two axes of a floor tile can each miss the
    # wall by one tolerance. Allow that diagonal for deciding which way
    # to cut the face. The actual weld and mesh audit keep their accuracy.
    cut_tol = math.sqrt(2) * tol if footing == 'yard' else tol
    nmat = matrix.to_3x3().inverted_safe().transposed()
    up = Vector((0.0, 0.0, 1.0))
    edges = [e for e in edges if e.is_valid and e.is_boundary and not e.hide]
    if not edges:
        return 0, 0, 0
    # the piece's own faces: those named, or (Seat on Wall's selection) the faces around the foot edges — once the
    # piece shares vertices with the floor, a floor face touching a foot vertex is still the floor
    piece = set(avoid) if avoid else {f for e in edges for v in e.verts for f in v.link_faces}
    # 1 · which floor plane each open edge lies on: the face under its middle, level, names the plane
    planes = {}
    frames = {}                                   # nothing in this step changes the mesh: one frame per face
    grid = _FaceGrid(bm, matrix, tile, [matrix @ v.co for e in edges for v in e.verts], 2 * tol)   # nor the faces
    for e in edges:                                                                       # near each edge
        a, b = matrix @ e.verts[0].co, matrix @ e.verts[1].co
        if (b - a).length <= tol or abs((b - a).z) > 0.6 * (b - a).length:
            continue
        near = grid.near(a, b, 2 * tol)
        for f in near if abs((b - a).z) <= tol else ():
            # a floor face may already share the edge's end vertex (a foot welded into the wall's foot); only a
            # face that holds the whole edge is not under it
            if f in piece or f.hide or all(v in f.verts for v in e.verts):
                continue
            n = (nmat @ f.normal).normalized()
            if abs(n.dot(up)) < 0.999:
                continue
            da, _n = _plane_distance(f, a, matrix, nmat)
            db, _n = _plane_distance(f, b, matrix, nmat)
            # inside the face, or along its outer edge (a corner post flush with the floor's open edge: its outer sides
            # close its foot loop, so the floor under the post goes)
            if abs(da) <= tol and abs(db) <= tol and (
                    _inside_any(f, (a.lerp(b, k) for k in (0.5, 0.3, 0.7)), matrix, frames) or
                    any(x.is_boundary and _along(matrix @ x.verts[0].co, matrix @ x.verts[1].co, a, b, tol)
                        for x in f.edges)):
                c = matrix @ f.calc_center_median()
                planes.setdefault(round(c.z / tol), [n, c, []])[2].append(e)
                break
        else:
            # a foot `drape` put on sloping ground: it lies on one ground face, whatever its slope
            for f in near:
                if f in piece or f.hide or all(v in f.verts for v in e.verts):
                    continue
                n = (nmat @ f.normal).normalized()
                if n.dot(up) <= 0.3 or n.dot(up) >= 0.999:
                    continue
                da, _n = _plane_distance(f, a, matrix, nmat)
                db, _n = _plane_distance(f, b, matrix, nmat)
                if abs(da) <= tol and abs(db) <= tol and (
                        _inside_any(f, (a.lerp(b, k) for k in (0.5, 0.3, 0.7)), matrix, frames) or
                        any(_along(matrix @ x.verts[0].co, matrix @ x.verts[1].co, a, b, tol) for x in f.edges)):
                    planes.setdefault('slope', [up, None, []])[2].append(e)
                    break
    if 'slope' in planes and len(planes) > 1:
        # uneven ground: a foot may cross a face that is level as near as makes no difference; keep its chain whole
        run = [e for key in list(planes) for e in planes.pop(key)[2]]
        planes['slope'] = [up, None, run]
    if not planes:
        return 0, 0, 0
    stood = removed = welded = 0
    touched = _Ordered()
    for key, (n, c, run) in planes.items():
        W = {v: matrix @ v.co for e in run for v in e.verts}
        z = c.z if c is not None else None
        lo = Vector((min(p.x for p in W.values()) - tol, min(p.y for p in W.values()) - tol))
        hi = Vector((max(p.x for p in W.values()) + tol, max(p.y for p in W.values()) + tol))

        def is_floor(f, z=z, lo=lo, hi=hi):
            if not f.is_valid or f in piece or f.hide:
                return False
            pts = [matrix @ v.co for v in f.verts]
            if z is not None:
                return all(abs(p.z - z) <= tol for p in pts)
            return (nmat @ f.normal).normalized().z > 0.3 and not (       # sloping ground under the feet' footprint
                max(p.x for p in pts) < lo.x or min(p.x for p in pts) > hi.x or
                max(p.y for p in pts) < lo.y or min(p.y for p in pts) > hi.y)

        # the floor faces, kept up to date as the cuts split them (a scan of the whole mesh for each foot edge was
        # most of Bake and Join's time on a big level)
        # Closed feet need only the floor under their bounds. All split points,
        # edge welds and enclosed panels are inside this box plus the weld
        # tolerance. An open chain can follow a distant boundary via _foot_path,
        # so it keeps the full plane, as does a branched or ambiguous outline.
        closed = z is not None and len(bm.faces) >= 2048 and _closed_run(run)
        box = (lo, hi) if z is None or closed else None
        floor = _Floor(bm, matrix, tile, is_floor, z=z, tol=tol, box=box, closed=closed)
        floor_faces = floor.all

        frames = {}                     # floor face -> its frame for _inside_any, dropped when the face changes
        extents = {}                    # floor face -> its world XY bounds (no face is freed in this step, and a
                                        # face being split is dropped first)

        def cut_face(f, co, no):
            if not f.is_valid:
                return
            d = {v: (matrix @ v.co - co).dot(no) for v in f.verts}
            if all(x > -cut_tol for x in d.values()) or all(x < cut_tol for x in d.values()):
                return
            hits = []
            for loop in list(f.loops):
                v, w = loop.vert, loop.link_loop_next.vert
                if abs(d[v]) <= cut_tol:
                    hits.append(v)
                elif abs(d[w]) > cut_tol and d[v] * d[w] < 0:
                    fac = d[v] / (d[v] - d[w])
                    for g in loop.edge.link_faces:      # the faces either side gain a corner
                        frames.pop(g, None)
                    _e, nv = bmesh.utils.edge_split(loop.edge, v, fac)
                    touched.add(nv)
                    hits.append(nv)
            seen = []
            for v in hits:
                if v not in seen:
                    seen.append(v)
            if len(seen) < 2 or not f.is_valid:
                return
            a, b = seen[0], seen[-1]
            if any(e.other_vert(a) is b for e in a.link_edges):
                return
            frames.pop(f, None)
            extents.pop(f, None)
            try:
                split = bmesh.utils.face_split(f, a, b)
            except ValueError:
                return
            floor.split_off(f, split[0] if split else None)

        # 2 · a cut along each foot edge, through the floor faces the edge passes over (the cut plane is vertical
        #     through the edge, so it goes no further than the faces the edge actually crosses)
        ends = list(_open_wall_ends(edges, run, matrix, tol)) if footing == 'wall' else []
        for e in run + ends:
            a, b = W[e.verts[0]], W[e.verts[1]]
            d = b - a
            no = d.normalized().cross(up)
            # sample at least every tenth of a tile: a long foot edge (a parapet's side) sampled at eighths of its
            # length missed the small corner of a floor face it crosses near its end, leaving that face uncut
            steps = max(8, int(d.length / (0.1 * float(tile))) + 1)
            x0, x1 = min(a.x, b.x) - tol, max(a.x, b.x) + tol
            y0, y1 = min(a.y, b.y) - tol, max(a.y, b.y) + tol
            near = [f for f in floor.near(x0, x1, y0, y1) if _xy_overlaps(f, extents, matrix, x0, x1, y0, y1)]
            samples = [k / steps for k in range(1, steps)]
            if footing:
                # A .1-tile wall may enter the last floor cell by only .05.
                margin = min(.25, tol * .5 / d.length)
                samples.extend((margin, 1 - margin))
            for f in [f for f in near if _inside_any(f, (a.lerp(b, k) for k in samples), matrix, frames)]:
                cut_face(f, a, no)
        # 3 · exact welds: a floor edge gets a vertex where a foot vertex lies inside it, and a foot edge one
        #     where a floor vertex lies inside it
        def split_at(edge_list, points):
            # an edge may hold several points (the floor's grid crossing a long foot edge): both halves of a
            # split go back on the worklist until none holds a point
            _split_at_points(edge_list, points, matrix, tol, touched)
        # in face order, not a set's: the order decides which edge takes a point near two, so a set's (by memory
        # address) made the same bake differ from run to run
        floor_edges = list(dict.fromkeys(e for f in floor_faces() for e in f.edges))
        split_at(floor_edges, [(v, p) for v, p in W.items()])
        floor_verts = [(v, matrix @ v.co) for f in floor_faces() for v in f.verts]
        run_edges = [e for e in run if e.is_valid]
        split_at(run_edges, floor_verts)
        # 4 · the floor inside a closed foot loop is inside the piece: take it out. A foot chain open at both ends
        #     (a pier whose end face was dropped against a cliff) closes along the mesh's own edge between its ends
        #     — the wall's foot — when there is one.
        live_edges = [e for e in run_edges if e.is_valid]
        if z is None:
            # on uneven ground a foot chain can hold edges too short or steep to be cut along (where it crosses a
            # ground vertex); they still close its loop
            # A vertical side edge has no footprint. Including it can link
            # the floor to the upper cliff rim and leave the floor uncut.
            live_edges += [e for e in edges if e not in live_edges and _is_foot(e, matrix, piece, tol)
                           and (matrix @ e.verts[0].co - matrix @ e.verts[1].co).to_2d().length > tol * .01]
        live_edges.extend(ends)
        loops = _closed_loops(live_edges)
        for chain in _open_chains(live_edges):
            if len(chain) < 4:
                continue
            a, b = matrix @ chain[0].co, matrix @ chain[-1].co
            d = b - a
            if d.length <= tol:
                continue
            along_edge = False
            for f in floor_faces():
                for e in f.edges:
                    p, q = matrix @ e.verts[0].co, matrix @ e.verts[1].co
                    if all(((x - a) - d * ((x - a).dot(d) / d.length_squared)).length <= tol for x in (p, q)) and \
                            -tol <= (p - a).dot(d) / d.length <= d.length + tol and -tol <= (q - a).dot(d) / d.length <= d.length + tol:
                        along_edge = True
                        break
                if along_edge:
                    break
            if along_edge:
                loops.append(chain)
                continue
            # a flight whose top turns a corner of the cliff: the wall's foot between its cheeks bends too. Once the
            # wall panel is gone that foot is the floor's open edge, so close the chain along it.
            path = _foot_path(bm, matrix, floor_faces(), piece, a, b, z, tol)
            if path:
                loops.append([matrix @ v.co for v in chain] + path[::-1][1:-1])
        # even-odd over all the loops: a ring (a closed wall round a yard) has an outer and an inner foot loop, and
        # only the floor between them is inside the piece; the yard inside the inner loop stays
        outlines = [[(p.x, p.y) for p in ((v if isinstance(v, Vector) else matrix @ v.co) for v in ring)]
                    for ring in loops]
        if outlines:
            panel = []
            boxes = [_outline_box(o) for o in outlines]      # the even-odd test only where it can be True: a
            for f in floor_faces():                         # level's every face against every outline was a
                q = matrix @ f.calc_center_median()         # quarter of the stand
                if f.calc_area() > tol * tol and sum(1 for o, (lo, hi, right) in zip(outlines, boxes)
                                                     if lo <= q.y < hi and q.x < right
                                                     and _in_outline(o, q.x, q.y)) % 2 == 1:
                    panel.append(f)
            if panel:
                bmesh.ops.delete(bm, geom=panel, context='FACES')
                removed += len(panel)
        slivers = [f for f in floor_faces() if f.calc_area() <= tol * tol]
        if slivers:
            bmesh.ops.delete(bm, geom=slivers, context='FACES_ONLY')
        stood += len(run)
        touched.update(v for e in run_edges if e.is_valid for v in e.verts)
    before = len(bm.verts)
    live = sorted((v for v in touched if v.is_valid), key=lambda v: v.index)
    if live:
        bmesh.ops.remove_doubles(bm, verts=live, dist=tol)
        welded = before - len(bm.verts)
        bm.verts.ensure_lookup_table()
        live = sorted((v for v in live if v.is_valid), key=lambda v: v.index)
        # any floor face that gained a corner from the cuts, whichever of its vertices survived the weld, and any n-gon
        # an earlier step of the join left (limited to the n-gons round `live`, a join on GitHub's runners left
        # three n-gons and the faults round them, test_stand_in_floor's Octagonal Court on uneven floor 2: every
        # n-gon is a Check Level Mesh fault, so all are split, as before)
        if footing:
            # A fan from an arbitrary corner can pass straight through
            # another foot. Prefer broad triangles in newly divided faces.
            from . import edit_common
            changed = list(dict.fromkeys(f for v in live for f in v.link_faces))
            big = [f for f in changed if len(f.verts) > 4]
            if big:
                bmesh.ops.triangulate(bm, faces=big, quad_method='BEAUTY', ngon_method='BEAUTY')
            edit_common.split_straight_corners(changed)
        else:
            _split_ngons(sorted(dict.fromkeys(live + [v for f in bm.faces if len(f.verts) > 4 for v in f.verts]),
                                key=lambda v: v.index), tol)
        # a weld can flatten a cut quad into a line: drop what is left with no area
        slivers = {f for v in live if v.is_valid for f in v.link_faces if f.calc_area() <= tol * tol}
        if slivers:
            bmesh.ops.delete(bm, geom=list(slivers), context='FACES_ONLY')
    return stood, removed, welded


def drape(bm, matrix, edges, tile, avoid=(), reach=4.0, follow_ground=False, fit_courses=False, post_run=False):
    """Feet over uneven ground (piers over a slope, a flight's cheeks at a sloping foot, fence posts on a bank): each
    chain of open foot edges whose every vertex has ground straight above or below it is moved onto that ground,
    vertex by vertex, and its edges get a vertex where they cross an edge of the ground, at the ground's height, so
    every foot edge lies on one ground face and `stand` can cut the ground along it and weld. A chain already on the
    ground, or with a vertex over nothing (off the edge of the level), is left as it is. Vertical faces stay flat:
    the vertices move straight up or down. A short wall can move its entire vertical columns with the feet instead:
    its top then follows the ground without collapsing into it. Returns the number of foot vertices moved."""
    from mathutils.bvhtree import BVHTree
    tol = 0.02 * float(tile)
    reach = reach * float(tile)
    up = Vector((0.0, 0.0, 1.0))
    nmat = matrix.to_3x3().inverted_safe().transposed()
    inverse = matrix.inverted()
    piece = set(avoid)
    W = lambda v: matrix @ v.co

    columns = {}
    if follow_ground:
        # Only the piece's vertices move. Sharing the same plan position keeps a short wall's height, merlons and
        # end caps intact when the ground rises farther than the wall's first row above its original foot.
        scale = 1.0 / (1e-5 * float(tile))
        def column_key(p):
            return round(p.x * scale), round(p.y * scale)
        for v in {v for f in piece if f.is_valid for v in f.verts}:
            columns.setdefault(column_key(W(v)), []).append(v)
    feet = [e for e in edges if _is_foot(e, matrix, piece, tol, flat=0.25)]
    if not feet:
        return 0
    ground = [f for f in bm.faces if f.is_valid and f not in piece and not f.hide
              and (nmat @ f.normal).normalized().z > 0.3]
    if not ground:
        return 0
    # Uneven ground is made of quads that are not flat. Under the feet, split those into the two triangles they are
    # drawn with, so each foot edge can lie on one flat face (triangles are fine where they hold the shape).
    pts = [W(v) for e in feet for v in e.verts]
    # Reach is vertical. A tall pier must not pick a new diagonal for a
    # sloping bank several tiles away. Only height()'s lateral probes need
    # a margin in plan.
    pad = Vector((tol, tol))
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts))) - pad
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts))) + pad

    def under(f):
        q = [W(v) for v in f.verts]
        return not (max(p.x for p in q) < lo.x or min(p.x for p in q) > hi.x or
                    max(p.y for p in q) < lo.y or min(p.y for p in q) > hi.y)

    def bent(f):
        if len(f.verts) < 4:
            return False
        n = (nmat @ f.normal).normalized()
        c = matrix @ f.calc_center_median()
        return any(abs((W(v) - c).dot(n)) > 0.25 * tol for v in f.verts)

    # the faces whose bounds may reach the feet's box, read in bulk; each is then tested exactly (testing every
    # up-facing face of a big level in Python was a sixth of Bake and Join's time)
    import numpy as np
    bounds = _face_bounds(bm, matrix)
    maybe = set()
    if bounds is not None:
        blo, bhi = bounds
        slack = _slack(bounds, float(tile))
        rows = np.flatnonzero((bhi[:, 0] >= lo.x - slack) & (blo[:, 0] <= hi.x + slack) &
                              (bhi[:, 1] >= lo.y - slack) & (blo[:, 1] <= hi.y + slack))
        bm.faces.ensure_lookup_table()
        faces = bm.faces
        maybe = {faces[k] for k in rows.tolist()}
    uneven = [f for f in ground if f in maybe and under(f) and bent(f)]
    if uneven:
        made = bmesh.ops.triangulate(bm, faces=uneven, quad_method='BEAUTY', ngon_method='BEAUTY')['faces']
        ground = [f for f in ground if f.is_valid] + list(made)
    bm.verts.ensure_lookup_table()
    index = {v: i for i, v in enumerate(bm.verts)}
    tree = BVHTree.FromPolygons([W(v) for v in bm.verts], [[index[v] for v in f.verts] for f in ground])

    def height(p, room):
        """The ground's height straight above (up to `room`) or below (up to `reach`) the point, or None."""
        # a foot on the ground's own border (the foot of a cliff) can slip between faces: try a hair either side
        for dx, dy in ((0.0, 0.0), (tol, 0.0), (-tol, 0.0), (0.0, tol), (0.0, -tol)):
            start = Vector((p.x + dx, p.y + dy, p.z + room))
            hit, _n, _i, _d = tree.ray_cast(start, -up, room + reach)
            if hit is not None:
                return hit.z
        return None

    courses = {}

    def side_course(v):
        """Interior vertices on a vertical rock side. Stop at the first tread or branch."""
        col = [v]
        while True:
            top = col[-1]
            p = W(top)
            above = [e.other_vert(top) for e in top.link_edges if any(f in piece for f in e.link_faces)
                     and W(e.other_vert(top)).z > p.z + tol and (W(e.other_vert(top)) - p).to_2d().length <= .01 * tol]
            if len(above) != 1:
                break
            col.append(above[0])
            # An open end at the ledge may continue up into a parapet.
            # Stop at the rim or the downward ray would hit the upper deck.
            if above[0].is_boundary or any(abs((nmat @ f.normal).normalized().z) > .01 for f in above[0].link_faces):
                break
        return col

    def room(v):
        """How far the ground may stand above the foot vertex: below the next vertex up on the piece, so no face
        turns over."""
        p = W(v)
        if fit_courses:
            if v not in courses:
                courses[v] = side_course(v)
            col = courses[v]
            return max(0., W(col[-1]).z - p.z - 2 * tol * (len(col) - 1))
        above = [W(e.other_vert(v)).z - p.z for e in v.link_edges
                 if any(f in piece for f in e.link_faces) and W(e.other_vert(v)).z > p.z + tol]
        return max(0.0, min(above, default=0.0) - 2 * tol)

    # Only a part of the piece that already stands on the ground somewhere (the pier against the cliff foot, a post on
    # its run), or whose feet pass through it (above it here, buried there), follows it: a rail, or a flight that
    # ends in the air, is left as drawn.
    chains = _open_chains(feet) + _closed_loops(feet)
    shell_of = {}
    for f in piece:
        if f in shell_of or not f.is_valid:
            continue
        shell_of[f] = f
        work = [f]
        while work:
            g = work.pop()
            for e in g.edges:
                for h in e.link_faces:
                    if h in piece and h not in shell_of:
                        shell_of[h] = f
                        work.append(h)
    shell = lambda chain: shell_of.get(next((x for v in chain for x in v.link_faces if x in piece), None))
    gaps = {}
    for chain in chains:
        for v in chain:
            g = height(W(v), reach if follow_ground else room(v))
            if g is not None:
                gaps.setdefault(shell(chain), []).append(W(v).z - g)
    grounded = {k for k, gs in gaps.items() if any(abs(x) <= tol for x in gs) or (min(gs) < -tol and max(gs) > tol)}
    moved = 0
    for chain in chains:
        verts = list(chain)
        # A zero-height battlement is one row of disconnected posts. Once
        # grounded, seat each post independently without changing its height.
        if shell(chain) not in grounded and not (post_run and grounded):
            continue
        target = {}
        for v in verts:
            g = height(W(v), reach if follow_ground else room(v))
            if g is None:
                target = None
                break
            target[v] = g
        if not target or all(abs(target[v] - W(v).z) <= tol for v in verts):
            continue
        for v, g in target.items():
            p = W(v)
            if abs(g - p.z) > tol:
                if follow_ground:
                    for col_v in columns[column_key(p)]:
                        q = W(col_v)
                        col_v.co = inverse @ Vector((q.x, q.y, q.z + g - p.z))
                else:
                    # A long descent can bury several courses on the high
                    # side. Redistribute only the interior rock rows.
                    col = courses.get(v)
                    if col and len(col) > 2 and g > p.z:
                        top = W(col[-1]).z
                        for i, mid in enumerate(col[1:-1], 1):
                            mid.co = inverse @ Vector((p.x, p.y, g + (top - g) * i / (len(col) - 1)))
                    v.co = inverse @ Vector((p.x, p.y, g))
                moved += 1
        # a vertex on each foot edge where it crosses an edge of the ground (in plan), at the ground's height there
        chain_edges = [e for e in feet if e.is_valid and e.verts[0] in target and e.verts[1] in target]
        ground_edges = list(dict.fromkeys(x for f in ground for x in f.edges))
        for e in chain_edges:
            work = [e]
            while work:
                fe = work.pop()
                a, b = W(fe.verts[0]), W(fe.verts[1])
                best = None
                for x in ground_edges:
                    if not x.is_valid:
                        continue
                    p, q = W(x.verts[0]), W(x.verts[1])
                    hit = _cross_2d(a, b, p, q)
                    if hit is None:
                        continue
                    s, u = hit
                    if s * (b - a).to_2d().length <= tol or (1 - s) * (b - a).to_2d().length <= tol:
                        continue
                    best = (s, p.z + (q.z - p.z) * u)
                    break
                if best is None:
                    continue
                s, z = best
                new_edge, nv = bmesh.utils.edge_split(fe, fe.verts[0], s)
                c = W(nv)
                nv.co = inverse @ Vector((c.x, c.y, z))
                work += [fe, new_edge]
    return moved


def _is_foot(e, matrix, piece, tol, flat=None):
    """Whether e is an open edge of the piece with the piece's face standing above it (a pier's or a cheek's foot).
    `flat`: and no steeper than this (rise over length)."""
    if not e.is_valid or not e.is_boundary or e.hide or e.link_faces[0] not in piece:
        return False
    a, b = matrix @ e.verts[0].co, matrix @ e.verts[1].co
    if flat is not None and ((b - a).length <= tol or abs(a.z - b.z) > flat * (b - a).length):
        return False
    others = [(matrix @ v.co).z for v in e.link_faces[0].verts if v not in e.verts]
    return bool(others) and sum(others) / len(others) > (a.z + b.z) / 2 + tol


def _cross_2d(a, b, p, q):
    """Where the plan segments a-b and p-q cross: (factor on a-b, factor on p-q), or None."""
    r = (b - a).to_2d()
    d = (q - p).to_2d()
    den = r.x * d.y - r.y * d.x
    if abs(den) < 1e-12:
        return None
    w = (p - a).to_2d()
    s = (w.x * d.y - w.y * d.x) / den
    u = (w.x * r.y - w.y * r.x) / den
    if 0.0 < s < 1.0 and -1e-9 <= u <= 1.0 + 1e-9:
        return s, min(1.0, max(0.0, u))
    return None


def _foot_path(bm, matrix, floor, piece, a, b, z, tol, limit=64):
    """World points along the floor's open edges (at height z, on no piece face) from the vertex at a to the one at
    b, the fewest edges first; None when there is no such path."""
    floor = set(floor)
    near = lambda v, p: (matrix @ v.co - p).length <= tol
    verts = {v for f in floor for v in f.verts}
    starts = [v for v in verts if near(v, a)]
    if not starts:
        return None
    prev = {v: None for v in starts}
    frontier = list(starts)
    for _ in range(limit):
        nxt = []
        for v in frontier:
            if near(v, b):
                out = []
                while v is not None:
                    out.append(matrix @ v.co)
                    v = prev[v]
                return out[::-1]
            for e in v.link_edges:
                faces = [f for f in e.link_faces if f.is_valid]
                if len(faces) != 1 or faces[0] not in floor or faces[0] in piece:
                    continue
                w = e.other_vert(v)
                if w in prev or (z is not None and abs((matrix @ w.co).z - z) > tol):
                    continue
                prev[w] = v
                nxt.append(w)
        if not nxt:
            return None
        frontier = nxt
    return None


def _open_chains(edges):
    """Vertex chains of the open runs among `edges` (end vertices used by one of them), in order."""
    link = {}
    for e in edges:
        a, b = e.verts
        link.setdefault(a, []).append(b)
        link.setdefault(b, []).append(a)
    chains = []
    seen = set()
    for start in link:
        if start in seen or len(link[start]) != 1:
            continue
        chain = [start]
        prev, cur = None, start
        while True:
            nxt = [v for v in link[cur] if v is not prev]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            if cur in chain:
                break
            chain.append(cur)
            if len(link[cur]) == 1:
                break
        seen.update(chain)
        chains.append(chain)
    return chains


def _closed_loops(edges):
    """Vertex rings of the closed loops among `edges` (every vertex used by exactly two of them)."""
    link = {}
    for e in edges:
        a, b = e.verts
        link.setdefault(a, []).append(b)
        link.setdefault(b, []).append(a)
    loops = []
    seen = set()
    for start in link:
        if start in seen or len(link[start]) != 2:
            continue
        ring = [start]
        prev, cur = None, start
        closed = False
        while True:
            nxt = [v for v in link[cur] if v is not prev]
            if not nxt or len(link[cur]) != 2:
                break
            prev, cur = cur, nxt[0]
            if cur is start:
                closed = True
                break
            if cur in ring:
                break
            ring.append(cur)
        seen.update(ring)
        if closed and len(ring) >= 3:
            loops.append(ring)
    return loops


def _area(points):
    total = Vector()
    for i in range(len(points)):
        total += points[i].cross(points[(i + 1) % len(points)])
    return total.length / 2


def _split_ngons(verts, tol, limit=64):
    """Split faces with more than four corners from one of `verts` across, choosing a far corner that leaves
    two faces of real area (cuts put consecutive collinear corners on a face; a split between those would
    leave a zero-area sliver)."""
    for v in verts:
        for _ in range(limit):
            if not v.is_valid:
                break
            big = next((f for f in v.link_faces if len(f.verts) > 4), None)
            if big is None:
                break
            ring = list(big.verts)
            n = len(ring)
            j = ring.index(v)
            choice = None
            for k in list(range(2, n - 1)):
                opp = ring[(j + k) % n]
                one = [ring[(j + i) % n].co for i in range(k + 1)]
                two = [ring[(j + k + i) % n].co for i in range(n - k + 1)]
                if _area(one) > tol * tol and _area(two) > tol * tol:
                    choice = opp
                    break
            if choice is None:
                break
            try:
                bmesh.utils.face_split(big, v, choice)
            except ValueError:
                break


# ---------------------------------------------------------------------------
# A ring cut into the floor: Sunken Pit's round pads and a round piece's base (Bake and Join)
#
# Both stand a ring of corners in floor faces the way Dark Hollow's pads stand in its pit floor: the faces round the
# ring's centre are taken out, out to an outline far enough from the ring, and the floor between that outline and the
# ring is filled again with triangles stitched to both, then joined into quads. Nothing outside the outline changes and
# the ring's corners are the floor's own, so nothing is left on an edge it is not part of. The stitch is planned in
# plan view first: where a triangle would turn the wrong way or have no area, nothing changes.

def in_plan(p, poly):
    """True when plan point p lies inside the plan polygon `poly` (even-odd rule)."""
    hit = False
    for i in range(len(poly)):
        a, b = poly[i], poly[i - 1]
        if (a.y > p.y) != (b.y > p.y) and p.x < a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y):
            hit = not hit
    return hit


def ring_region(faces, M, P, reach, near=None, steps=12, why=None, star=True, across=None, home=None):
    """The faces round plan point P (one of `faces`) out to `reach`: grown until every vertex of its outline lies at
    least `reach` from P (given `near`, until near(q) is False for the plan point q of every outline vertex), so a ring
    inside it has floor round it. Returns (the faces, the outline's vertices running round P with the faces on their
    left, their angles round P), or None when it cannot; `why` (a list) then gets the reason: 'centre' (no face of
    `faces` under P), 'blocked' (it would take a face not in `faces`: a wall, a step, the piece), 'edge' (it reaches
    the floor's open edge), 'far' (not done in `steps` rounds), 'hole' (a hole inside) or 'shape' (its outline is not
    one loop that is a star seen from P; `star` False: one loop, whatever its shape, for a stitch that needs no more,
    as band_triangles). `across(a, b)`: also grow past an outline edge (plan points a, b) it says True for, though
    neither of its ends is near (a small ring crossing the side of a big face). `home`: the face to grow from (else
    the first of `faces` under P: with floors stacked in plan, the caller picks the one at the ring's height)."""
    from . import edit_common as E
    from .edit_faces import _region_on_left
    pool = set(faces)
    world = {}

    def at(v):
        if v not in world:
            world[v] = M @ v.co
        return world[v]

    def flat(v):
        return at(v).to_2d()

    def failed(reason):
        if why is not None:
            why.append(reason)
        return None
    if home is None:
        home = next((f for f in faces if in_plan(P, [flat(v) for v in f.verts])), None)
    if home is None:
        return failed('centre')
    region = {home}
    for _ in range(steps):
        edge_in = {}
        for f in region:
            for e in f.edges:
                edge_in[e] = edge_in.get(e, 0) + 1
        outline = {v for e, n in edge_in.items() if n == 1 for v in e.verts}
        close = [v for v in outline if (near(flat(v)) if near is not None else (flat(v) - P).length < reach)]
        if across is not None:
            close += [v for e in sorted((e for e, n in edge_in.items() if n == 1), key=lambda e: e.index)
                      if across(flat(e.verts[0]), flat(e.verts[1])) for v in e.verts if v not in close]
        if not close:
            break
        grow = {g for v in close for g in v.link_faces if g not in region}
        if not grow <= pool:
            return failed('blocked')        # the ring would reach a wall, the dais or the pit's rim
        if not grow:
            return failed('edge')           # a near vertex on the floor's open edge: growing would add nothing
        region |= grow
    else:
        return failed('far')
    loops = E.region_boundary_loops(region)
    if len(loops) != 1:
        return failed('hole' if loops else 'shape')
    verts = loops[0][0]
    interior = {v for f in region for v in f.verts} - set(verts)
    if any(g not in region for v in interior for g in v.link_faces):
        return failed('shape')
    if any(len([g for g in e.link_faces if g in region]) == 2 and len(e.link_faces) != 2
           for f in region for e in f.edges):
        return failed('shape')
    # the outline must wind once round P, each vertex further round than the last (a star seen from P), or the ring
    # stitched to it would fold
    verts, _es = _region_on_left(verts, loops[0][1], region, M)
    angles = [math.atan2(flat(v).y - P.y, flat(v).x - P.x) for v in verts]
    turns = [(angles[(i + 1) % len(angles)] - angles[i]) % math.tau for i in range(len(angles))]
    if star and (any(d <= 1e-6 or d >= math.pi for d in turns) or abs(sum(turns) - math.tau) > 1e-3):
        return failed('shape')
    # in the order `faces` came in (mesh order), not the set's memory order: the pad's new vertices are made in this
    # order, and their indices decide where a raised loop starts, so set order made Sunken Pit's wall UVs vary
    order = {f: i for i, f in enumerate(faces)}
    return sorted(region, key=lambda f: order.get(f, len(order))), list(verts), angles


def ring_plan(outline, out_angles, ring, ring_angles, least, clear=0.0):
    """The triangles that stitch a ring inside an outline, planned in plan view. `outline` and `ring` are plan
    points running round their centre the way their angles do; they are walked together by angle from the outline's
    first point, a triangle at each step: (('o', i), ('o', i + 1), ('r', j)) takes the outline's next point,
    (('o', i), ('r', j + 1), ('r', j)) the ring's. None when a triangle would turn the wrong way or have a cross product
    (twice its area) under `least`, or, given `clear`, a corner nearer than that to the side across from it."""
    n, m = len(outline), len(ring)
    rel = [(x - out_angles[0]) % math.tau for x in out_angles]
    rrel = [(x - out_angles[0]) % math.tau for x in ring_angles]
    k0 = min(range(m), key=lambda k: rrel[k])
    order = [(k0 + k) % m for k in range(m)]
    plan = []
    i = j = 0
    while i < n or j < m:
        next_o = rel[i + 1] if i + 1 < n else math.tau
        next_r = rrel[order[j + 1]] if j + 1 < m else math.tau + rrel[order[0]]
        if j >= m or (i < n and next_o <= next_r):
            plan.append((('o', i % n), ('o', (i + 1) % n), ('r', order[j % m])))
            i += 1
        else:
            plan.append((('o', i % n), ('r', order[(j + 1) % m]), ('r', order[j % m])))
            j += 1

    def at(key):
        return outline[key[1]] if key[0] == 'o' else ring[key[1]]
    for tri in plan:
        p0, p1, p2 = (at(k) for k in tri)
        cross = (p1 - p0).cross(p2 - p0)
        if cross < least:
            return None
        # the smallest height of a triangle is the one across from its longest side
        if clear and cross < clear * max((p1 - p0).length, (p2 - p1).length, (p0 - p2).length):
            return None
    return plan


def _hull(points):
    """The convex hull of plan points, anticlockwise (the monotone chain algorithm)."""
    pts = sorted(set((p.x, p.y) for p in points))
    if len(pts) < 3:
        return [Vector(p) for p in pts]

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and turn(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and turn(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return [Vector(p) for p in lower[:-1] + upper[:-1]]


def band_triangles(outline, ring, least, clear=0.0, epsilon=1e-6):
    """The triangles filling the band between an outline and a ring inside it, with no corner but theirs: a
    constrained Delaunay triangulation (mathutils.geometry.delaunay_2d_cdt), so the band has the best shaped triangles
    there are, whatever the two counts (a round piece's eight corners in a grid's outline of forty; ring_plan's walk
    by angle folds there). `outline` and `ring`: plan points, each running anticlockwise; with no ring, the outline is
    filled. Returns [(key, key, key)], each anticlockwise, keys ('o', i) and ('r', j) as ring_plan's; None when the two
    meet or cross, or a triangle has a cross product (twice its area) under `least` or, given `clear`, a corner nearer
    than that to the side across."""
    from mathutils.geometry import delaunay_2d_cdt
    n, m = len(outline), len(ring)
    try:
        verts, _edges, faces, orig_verts, _orig_edges, orig_faces = delaunay_2d_cdt(
            list(outline) + list(ring), [], [list(range(n))] + ([list(range(n, n + m))] if m else []), 1, epsilon,
            True)
    except (ValueError, TypeError, RuntimeError):
        return None
    if len(verts) != n + m or any(len(o) != 1 for o in orig_verts):
        return None                     # corners merged or added: the ring touches or crosses the outline
    keys = [('o', o[0]) if o[0] < n else ('r', o[0] - n) for o in orig_verts]

    def at(key):
        return outline[key[1]] if key[0] == 'o' else ring[key[1]]
    out = []
    for face, owners in zip(faces, orig_faces):
        if 1 in owners:
            continue                    # inside the ring
        if len(face) != 3:
            return None
        a, b, c = (keys[i] for i in face)
        p0, p1, p2 = at(a), at(b), at(c)
        cross = (p1 - p0).cross(p2 - p0)
        if cross < 0:
            b, c, cross = c, b, -cross
        if cross < least or (clear and cross < clear * max((p1 - p0).length, (p2 - p1).length, (p0 - p2).length)):
            return None
        out.append((a, b, c))
    # a band between n and m corners is n + m triangles; a polygon of n corners, filled, n - 2
    return out if len(out) == (n + m if m else n - 2) else None


def _meets(a, b, poly):
    """Whether the plan segment a-b crosses an edge of the plan polygon `poly`."""
    from mathutils.geometry import intersect_line_line_2d
    return any(intersect_line_line_2d(a, b, poly[i - 1], poly[i]) is not None for i in range(len(poly)))


def clear_region(bm, region, outline, stitched=False):
    """Take out the faces of `region` (in that order) and what only they used: the vertices inside its outline and
    the edges across it between two outline vertices. The outline's own vertices and edges stay, for the stitch.
    `outline`: the vertices of every outline the region has (a ring of faces has two). `stitched`: the new faces are
    made already, and one may run along such an edge (a Delaunay band joins outline corners across a notch): only what
    is left with no face goes."""
    from . import edit_common as E
    keep = set(outline)
    inner = [v for v in dict.fromkeys(v for f in region for v in f.verts) if v not in keep]
    if stitched:
        edges = list(dict.fromkeys(e for f in region for e in f.edges))
        E.kill_faces(bm, region)
        E.remove_loose(bm, edges, inner)
        return
    chords = [e for e in dict.fromkeys(e for f in region for e in f.edges)
              if all(v in keep for v in e.verts) and sum(g in region for g in e.link_faces) == 2]
    E.kill_faces(bm, region)
    for e in chords:
        bm.edges.remove(e)
    for v in inner:
        bm.verts.remove(v)


ROUND_SCALE = 1.3       # the floor round a round base is re-cut out to 1.3 times its radius, as a round pad's
ROUND_GAP = 0.25        # tiles: and at least this far beyond its ring
ROUND_CLEAR = 0.03      # tiles: no corner of the re-cut floor nearer than this to a side across from it (Check
                        # Level Mesh's T-junction distance is 0.02)
ROUND_STEPS = 64        # rounds of growing the floor round a base at most (a wide base on a fine floor)
ROUND_FLOOR = 0.5       # a face is floor to re-cut when its normal rises at least this steeply (30 degrees from up)
# Why the floor was not re-cut round a round base, for Bake and Join's report
ROUND_WHY = {
    'off': 'its base reaches past the edge of the floor',
    'shape': 'the floor round it does not wind round its centre in one piece',
    'hole': 'the floor round it has a hole',
    'centre': 'its centre is not over the floor it stands on',
    'blocked': 'a wall, a step or another piece is too near its base',
    'edge': "the floor's edge is too near its base",
    'far': 'its base is too wide for the floor faces round it',
    'tight': "the floor's corners crowd its base",
    'slope': 'the floor under it rises higher than its lowest row',
}


def stand_round(bm, matrix, edges, tile, avoid=(), underside=True, centre=None, hull=False):
    """The floor step for a round base (a Revolve Profile placed on floor faces): the piece's ring of open foot edges
    standing on the floor is stitched into it much as Sunken Pit's round pads are (ring_region, then band_triangles in
    place of the pad's walk by angle), so the ring's corners are the floor's, nothing is left on an edge it is not part
    of, and the floor inside the ring, never seen inside the piece, is gone. A ring round a yard (a ring wall: two
    rings on the floor) has the floor between its rings taken out and the yard inside kept, cut to the inner ring and
    stitched to it the same way (filled again inside it where the yard is too small to keep a face), as `stand`'s
    even-odd keeps a walled yard. On a sloping floor each corner is set on the floor first, straight up or down, never
    up past the piece's next ring. A base the floor cannot be re-cut round is left as it is for `stand`, which cuts
    the floor along its edges, and `why` says what stopped it. `edges`: the piece's open edges; `avoid`: its faces.
    `underside`: the piece's own faces lying flat on the floor and facing down (a profile drawn out from the axis
    along the ground) go first, so the base is open, as a ground-standing piece's is (RULEBOOK 46a); its faces lying
    on the floor facing up (an apron, a pad) stay, in place of the floor under them. `centre`: the plan point (world)
    of the piece's axis, which its rings run round (else their middle). Returns a dict: seated (rings), removed (floor
    faces taken out), made (the re-cut floor's faces), moved (corners set on a sloping floor), dropped (underside
    faces left out), why ('' or a key of ROUND_WHY)."""
    from mathutils.bvhtree import BVHTree
    from . import edit_common as E
    t = float(tile)
    tol = 0.02 * t
    out = dict(seated=0, removed=0, made=[], moved=0, dropped=0, why='')
    piece = {f for f in avoid if f.is_valid}
    if not piece:
        return out
    nmat = matrix.to_3x3().inverted_safe().transposed()
    world = {}

    def at(v):
        if v not in world:
            world[v] = matrix @ v.co
        return world[v]
    corners = list(dict.fromkeys(v for f in E.in_mesh_order(bm, piece) for v in f.verts))
    lo = Vector((min(at(v).x for v in corners), min(at(v).y for v in corners), -1e9))
    hi = Vector((max(at(v).x for v in corners), max(at(v).y for v in corners), 1e9))
    widest = 0.5 * max(hi.x - lo.x, hi.y - lo.y)
    reach_z = max(2.0 * t, 2.0 * widest)            # how far up or down a corner looks for the floor

    def is_floor(f):
        if f in piece or f.hide:
            return False
        f.normal_update()
        n = nmat @ f.normal
        return n.length > 1e-12 and n.normalized().z >= ROUND_FLOOR

    # the floor near the piece, in mesh order (the faces the stitch may take, and more)
    floor = [f for f in E.faces_in_box(bm, matrix, lo, hi, (ROUND_SCALE - 1.0) * widest + ROUND_GAP * t + 2 * t)
             if is_floor(f)]
    if not floor:
        return out

    def tree_of(faces):
        index, points, polys = {}, [], []
        for f in faces:
            row = []
            for v in f.verts:
                if v not in index:
                    index[v] = len(points)
                    points.append(matrix @ v.co)
                row.append(index[v])
            polys.append(row)
        return BVHTree.FromPolygons(points, polys, epsilon=0.0)

    def heights(tree, verts):
        """The floor's height above or below each vertex (the nearer of the two), or None where there is none."""
        found = []
        for v in verts:
            p = at(v)
            best = None
            for start, direction in ((p + Vector((0.0, 0.0, tol)), Vector((0.0, 0.0, -1.0))),
                                     (p - Vector((0.0, 0.0, tol)), Vector((0.0, 0.0, 1.0)))):
                hit = tree.ray_cast(start, direction, reach_z + tol)[0]
                if hit is not None and (best is None or abs(hit.z - p.z) < abs(best - p.z)):
                    best = hit.z
            found.append(None if best is None else best - p.z)
        return found
    tree = tree_of(floor)
    # 0 · an underside lying on the floor goes: never seen, and the floor it lies on is the piece's to take
    if underside:
        down = []
        for f in E.in_mesh_order(bm, piece):
            f.normal_update()
            n = nmat @ f.normal
            if n.length > 1e-12 and n.normalized().z < -0.999:
                dz = heights(tree, f.verts)
                if all(d is not None and abs(d) <= tol for d in dz):
                    down.append(f)
        if down:
            edges_of = list(dict.fromkeys(e for f in down for e in f.edges))
            verts_of = list(dict.fromkeys(v for f in down for v in f.verts))
            E.kill_faces(bm, down)
            E.remove_loose(bm, edges_of, verts_of)
            piece = {f for f in piece if f.is_valid}
            out['dropped'] = len(down)
            edges = [e for e in bm.edges if e.is_boundary and e.link_faces[0] in piece]
    rings = _closed_loops([e for e in edges if e.is_valid and e.is_boundary and not e.hide])
    if not rings:
        return out
    # 1 · the rings that stand on the floor: the floor touches them or passes through them (an open top above the
    #     floor, or a ring buried in it, is no base). A ring round a yard has two: the floor between them goes, the
    #     yard inside the inner one stays (the even-odd of `stand`)
    based = []
    for ring in rings:
        dz = heights(tree, ring)
        have = [d for d in dz if d is not None]
        if have and min(have) <= tol and max(have) >= -tol:
            based.append((ring, dz))
    if not based:
        # no ring on the floor: none at all (a piece above it, or off the level), or the lowest reaching past the
        # floor's edge, the floor it has above or below it
        lowest = min(rings, key=lambda r: min(at(v).z for v in r))
        have = [d is not None for d in heights(tree, lowest)]
        middle = sum((at(v) for v in lowest), Vector()) / len(lowest)
        under = tree.ray_cast(middle + Vector((0.0, 0.0, reach_z)), Vector((0.0, 0.0, -1.0)), 2.0 * reach_z)[0]
        if not all(have) and (any(have) or under is not None):
            out['why'] = 'off'
        return out
    if len(based) > 2:
        out['why'] = 'shape'
        return out
    if any(d is None for _ring, dz in based for d in dz):
        out['why'] = 'off'
        return out
    # 2 · each ring anticlockwise in plan, the wider outside; both stars seen from the outer one's centre
    loops = []
    for ring, _dz in based:
        flat = [at(v).to_2d() for v in ring]
        area = sum(flat[i - 1].x * flat[i].y - flat[i].x * flat[i - 1].y for i in range(len(flat)))
        if area < 0:
            ring, flat, area = ring[::-1], flat[::-1], -area
        loops.append((area, ring, flat))
    loops.sort(key=lambda item: -item[0])
    _area, ring, flat = loops[0]
    inner, inner_flat = (loops[1][1], loops[1][2]) if len(loops) > 1 else ([], [])

    def star(points):
        """The points' distances from P, or None unless they run once round P, each further round than the last."""
        angles = [math.atan2(q.y - P.y, q.x - P.x) for q in points]
        turns = [(angles[(i + 1) % len(angles)] - angles[i]) % math.tau for i in range(len(angles))]
        radii = [(q - P).length for q in points]
        if min(radii) < tol or any(d <= 1e-6 or d >= math.pi for d in turns) or abs(sum(turns) - math.tau) > 1e-3:
            return None
        return radii
    # round the piece's axis when it is given and both rings run round it (Irregular moves their middle off it)
    # `hull` (a standing piece's foot, live_bridge._stand_each_round): an outer ring that does not run once round its
    # middle (a court's ring notched by its entrances) has the floor grown round its convex hull instead; the stitch
    # between the floor's outline and the ring (band_triangles) takes any simple ring, the notches' floor in the band
    hulled = _hull(flat) if hull else None
    middles = ([Vector(centre[:2])] if centre is not None else []) + [sum(flat, Vector((0.0, 0.0))) / len(flat)]
    if hulled:
        middles.append(sum(hulled, Vector((0.0, 0.0))) / len(hulled))
    for P in middles:
        around = flat
        radii = star(flat)
        if radii is None and hulled:
            around = hulled
            radii = star(hulled)
        inner_radii = star(inner_flat) if inner else [1.0]
        if radii is not None and inner_radii is not None:
            break
    if radii is None or inner_radii is None or not all(in_plan(q, flat) for q in inner_flat):
        out['why'] = 'shape'
        return out
    # 3 · the floor faces round it, out to 1.3 times its radius (at least ROUND_GAP beyond it), or nearer where a wall
    #     or the floor's edge allows no more; inside an inner ring, the yard's faces at least ROUND_GAP inside it stay.
    #     The stitch is planned before anything changes
    # the floor face under the centre at the base's height: another floor may lie under this one in plan (a cellar's
    #     floor below the ground, first in the mesh)
    base_z = sum(at(v).z for v in ring) / len(ring)

    def height_at(f):
        n = nmat @ f.normal
        c = matrix @ f.calc_center_median()
        return c.z - (n.x * (P.x - c.x) + n.y * (P.y - c.y)) / n.z if abs(n.z) > 1e-9 else c.z
    homes = [f for f in floor if in_plan(P, [at(v).to_2d() for v in f.verts])]
    home = min(homes, key=lambda f: abs(height_at(f) - base_z)) if homes else None
    gap = ROUND_GAP * t
    tries = []
    for k, k_in in ((max(ROUND_SCALE, 1.0 + gap / min(radii)), min(1.0 / ROUND_SCALE, 1.0 - gap / max(inner_radii))),
                    (1.0 + gap / min(radii), 1.0 - gap / max(inner_radii)),
                    (1.0 + 0.4 * gap / min(radii), 1.0 - 0.4 * gap / max(inner_radii))):
        if not tries or k < tries[-1][0] - 1e-9:
            tries.append((k, k_in))
    plan = None
    for k, k_in in tries:
        grown = [P + (q - P) * k for q in around]
        why = []
        found = ring_region(floor, matrix, P, 0.0, near=lambda q, grown=grown: in_plan(q, grown), steps=ROUND_STEPS,
                            why=why, star=False, across=lambda a, b, grown=grown: _meets(a, b, grown), home=home)
        if found is None:
            out['why'] = why[-1] if why else 'shape'
            continue
        region, outline, _angles = found
        kept, inner_outline = [], []
        if inner and k_in > 0:
            shrunk = [P + (q - P) * k_in for q in inner_flat]
            kept = [f for f in region if all(in_plan(at(v).to_2d(), shrunk) for v in f.verts)]
            if kept:
                from .edit_faces import _region_on_left
                found_in = E.region_boundary_loops(kept)
                if len(found_in) != 1:
                    out['why'] = 'shape'
                    continue
                inner_outline, _es = _region_on_left(found_in[0][0], found_in[0][1], kept, matrix)
                held = set(kept)
                region = [f for f in region if f not in held]
        # no corner nearer than ROUND_CLEAR to a side across from it (the T-junction distance is 0.02 tile); small
        # triangles are fine round a small base
        plan = band_triangles([at(v).to_2d() for v in outline], flat, 1e-6 * t * t, ROUND_CLEAR * t, 1e-6 * t)
        plan_in = band_triangles(inner_flat, [at(v).to_2d() for v in inner_outline], 1e-6 * t * t, ROUND_CLEAR * t,
                                 1e-6 * t) if inner else []
        if plan is not None and plan_in is not None:
            break
        plan = None
        out['why'] = 'tight'
    if plan is None:
        return out
    # the faces to make, by their corners: the band round the base, and the yard's inside an inner ring
    bands = ([[outline[key[1]] if key[0] == 'o' else ring[key[1]] for key in tri] for tri in plan] +
             [[inner[key[1]] if key[0] == 'o' else inner_outline[key[1]] for key in tri] for tri in plan_in])
    # 4 · on a sloping floor, each corner onto it (its height read on the faces the stitch replaces); up no further
    #     than leaves the piece's next ring above it
    bm.faces.index_update()
    region = sorted(region, key=lambda f: f.index)
    corners = list(ring) + list(inner)
    dz = heights(tree_of(region), corners)
    if any(d is None for d in dz):
        out['why'] = 'off'
        return out
    moves = {}
    ring_set = set(corners)
    if any(abs(d) > tol for d in dz):
        for v, d in zip(corners, dz):
            if abs(d) <= tol:
                continue
            if d > 0:
                above = [at(e.other_vert(v)).z - at(v).z for e in v.link_edges
                         if e.other_vert(v) not in ring_set and any(f in piece for f in e.link_faces)]
                above = [h for h in above if h > tol]
                if d > min(above, default=0.0) - 2 * tol:
                    out['why'] = 'slope'
                    return out
            moves[v] = d
    # 5 · the stitch: the floor's look (each triangle the material, role and other face data of the floor face it
    #     lies over; the floor's Tint at the outlines' corners, its mean Tint at the rings'), and tile UVs as a builder
    #     lays them
    largest = max(region, key=lambda f: (f.calc_area(), -f.index))
    plans = [(f, [at(v).to_2d() for v in f.verts]) for f in region]

    def under(vs):
        middle = sum((at(v).to_2d() for v in vs), Vector((0.0, 0.0))) / len(vs)
        return next((f for f, poly in plans if in_plan(middle, poly)), largest)
    colours = list(bm.loops.layers.float_color.values()) + list(bm.loops.layers.color.values())
    uvs = list(bm.loops.layers.uv.values())
    corner, mean = [], []
    for layer in colours:
        seen, total, count = {}, [0.0, 0.0, 0.0, 0.0], 0
        for f in region:
            for lp in f.loops:
                c = tuple(lp[layer])
                seen.setdefault(lp.vert, c)
                total = [a + b for a, b in zip(total, c)]
                count += 1
        corner.append(seen)
        mean.append(tuple(x / max(count, 1) for x in total))
    nm = E.normal_matrix(matrix)
    # the UVs the floor has at each corner it keeps, per UV map: a band face takes the UVs of the floor face under it
    # where they run on unbroken across the outline (one mapping laid over the floor), else tile UVs (role tiles)
    had = [{} for _layer in uvs]
    for f in region:
        for lp in f.loops:
            for i, layer in enumerate(uvs):
                had[i].setdefault(lp.vert, []).append(lp[layer].uv.copy())
    poly_of = dict(plans)
    tris = []
    kept_uv = []
    for vs in bands:
        source = under(vs)
        try:
            f = bm.faces.new(vs, source)        # made while the floor is still there, so each copies its face data
        except ValueError:                      # a face on these corners already: nothing is changed
            made_edges = list(dict.fromkeys(e for g in tris for e in g.edges))
            for g in tris:
                bm.faces.remove(g)
            E.remove_loose(bm, made_edges)      # the new edges across the band (the floor's and the ring's keep a face)
            out['why'] = 'tight'
            return out
        f.normal_update()
        if (nm @ f.normal).z < 0:           # up as the world shows it (a mirrored mesh's corners run the other way)
            f.normal_flip()
        f.smooth = False
        # kept where the corners the floor keeps get the UVs they had, and the others (the ring's) lie on the face the
        # UVs come from, so nothing is stretched past it: the face under the triangle, else one under a ring corner
        keep = [False] * len(uvs)
        if uvs:
            loose = [lp.vert for lp in f.loops if lp.vert not in had[0]]
            tries = [source] + [g for v in loose for g, poly in plans if g is not source and in_plan(at(v).to_2d(), poly)]
            for g in dict.fromkeys(tries):
                if not all(in_plan(at(v).to_2d(), poly_of[g]) for v in loose):
                    continue
                for lp in f.loops:
                    lp.copy_from_face_interp(g, False, False)       # (face, vert, multires): the corners only
                keep = [any(lp.vert in had[i] for lp in f.loops) and
                        all(any((lp[layer].uv - uv).length <= 1e-4 for uv in had[i][lp.vert])
                            for lp in f.loops if lp.vert in had[i]) for i, layer in enumerate(uvs)]
                if all(keep):
                    break
        kept_uv.append(keep)
        tris.append(f)
    inverse = matrix.inverted_safe()
    for v, d in moves.items():
        p = at(v)
        v.co = inverse @ Vector((p.x, p.y, p.z + d))
    out['moved'] = len(moves)
    for f, keep in zip(tris, kept_uv):
        for lp in f.loops:
            p = matrix @ lp.vert.co
            for layer, kept in zip(uvs, keep):
                if not kept:
                    lp[layer].uv = (p.x / t, p.y / t)
            for layer, seen, avg in zip(colours, corner, mean):
                lp[layer] = avg if lp.vert in ring_set else seen.get(lp.vert, avg)
    out['removed'] = len(region)
    clear_region(bm, region, list(outline) + list(inner_outline), stitched=True)
    quads, left = E.join_tris(bm, tris, **E.JOIN_LIMITS['fill'])
    out['made'] = [f for f in dict.fromkeys(quads + left) if f.is_valid]
    out['seated'] = len(loops)
    out['why'] = ''
    return out


class PS1_OT_seat_on_wall(bpy.types.Operator):
    """Seat the selected open edges on the wall face they lie against: the wall is cut along them (and through
their ends), the panel behind the piece is removed and the edges are welded in, as Artisans' bridge meets its
bank. Select the underside edges of a piece that stands against a cliff or wall"""
    bl_idname = 'ps1.seat_on_wall'
    bl_label = 'Seat on Wall'
    bl_options = {'REGISTER', 'UNDO'}
    check_generated_geometry = True     # a seat left with a T-junction or a fold is put back, not reported as done
    geometry_fault_hint = 'Select only the open edges lying on the wall face, with the piece clear of the wall behind'

    close_sides: BoolProperty(name='Side Edges Enclose the Wall', default=False,
                              description='Selected vertical edges reaching the same depth stand either side of '
                                          'a closed piece (stair cheeks down to the ground): take the wall between '
                                          'their feet out too. Off for a piece open underneath')

    @classmethod
    def poll(cls, context):
        from . import edit_common as E
        return E.edit_poll(context, cls)

    def execute(self, context):
        from . import edit_common as E
        return E.guarded(_seat_selected)(self, context)


def _seat_selected(self, context):
    from . import edit_common as E
    ob, bm = E.begin(context)
    edges = [e for e in bm.edges if e.select and e.is_boundary]
    if not edges:
        raise E.Refuse('None of the selected edges is open (a face on one side only). Select the open underside edges '
                       'of the piece where it meets the wall (Edge Select, 2)')
    seated, removed, welded = seat(bm, ob.matrix_world, edges, E.tile_of(context, ob), close_sides=self.close_sides,
                                   weld_coincident=True)
    if not seated:
        raise E.Refuse('None of the selected open edges lies against a face of this mesh; move the piece so they touch '
                       'the wall, or join the piece and the wall into one mesh first (Ctrl+J)')
    E.finish(ob, bm)
    E.record(ob, 'seat_on_wall', self)
    self.report({'INFO'}, f'{seated} edges seated on the wall; {removed} enclosed faces removed, '
                          f'{welded} vertices welded')
    return {'FINISHED'}


def register():
    bpy.utils.register_class(PS1_OT_seat_on_wall)


def unregister():
    bpy.utils.unregister_class(PS1_OT_seat_on_wall)
