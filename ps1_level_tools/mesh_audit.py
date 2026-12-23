# SPDX-License-Identifier: GPL-3.0-or-later
"""Low-poly audit of a mesh, the way the original levels are built: quads and triangles only, every face visible
from outside (nothing buried inside another part, nothing lying flat against another face), no face passing
through another, no vertex sitting on an edge it is not part of (a T-junction: a crack the PS1 shows as a
flicker), no edge shared by three faces, every pair of neighbours facing the same way, nothing degenerate (and, when
asked, no quad with a corner on a straight line).

`hidden_faces` is also what the prototype and shipped-library tests use (`prototypes/live_architecture/audit.py`
imports it from here), so the add-on's Check Level Mesh and the tests agree about what hidden means."""
import math
from itertools import chain

import bmesh
from mathutils import kdtree
from mathutils.bvhtree import BVHTree


def mirrors(matrix):
    """True when `matrix` turns a mesh over (a mirrored object). Blender shows a face's facing as the inverse-transpose
    of the matrix applied to its normal, which keeps it; the corners moved into the world run the other way round, so
    a world copy's winding faces the other way from what is shown."""
    if matrix is None:
        return False
    from mathutils import Matrix
    return Matrix(matrix).to_3x3().determinant() < 0


def to_world(bm, matrix):
    """Move `bm` (a copy) into world space by `matrix`, its faces facing the way the object shows them: a mirrored
    object's are turned back over (`mirrors`), or the hidden test looked out of the wrong side of every face and
    missed what a cap or a floor hid on a mirrored object."""
    bm.transform(matrix)
    if mirrors(matrix):
        for f in bm.faces:
            f.normal_flip()


FLAGS = {'vert_hide': ('.hide_vert', 'vert'), 'edge_hide': ('.hide_edge', 'edge'), 'face_hide': ('.hide_poly', 'face'),
         'vert_select': ('.select_vert', 'vert'), 'face_select': ('.select_poly', 'face')}


def mesh_arrays(me, *what):
    """A Mesh's arrays read in one call each through its attributes, which hand over their storage: about a hundred
    times quicker than the same through MeshLoop.vertex_index or MeshEdge.vertices (8 ms for 170,000 corners, where
    the attribute takes 0.06 ms). `what` names any of: 'co' (float32, vertices x 3), 'starts' (int32, each face's
    first corner), 'lens' (int32, corners a face), 'corner_verts', 'corner_edges' (int32, a corner each),
    'edge_verts' (int32, edges x 2), 'vert_hide', 'edge_hide', 'face_hide', 'vert_select', 'face_select' (bool).
    Returns them in that order."""
    import numpy as np
    nv, ne, nf, nl = len(me.vertices), len(me.edges), len(me.polygons), len(me.loops)

    def attr(name, size, dtype, key='value', fallback=None):
        a = me.attributes.get(name)
        out = np.empty(size, dtype=dtype)
        if a is not None:
            a.data.foreach_get(key, out)
        elif fallback is not None:
            fallback(out)
        else:
            out[:] = 0
        return out
    out = []
    read = []                   # MeshPolygon.loop_start goes an item at a time (0.8 ms at 33,000 faces): read it once
    for name in what:
        if name == 'co':
            out.append(attr('position', nv * 3, np.float32, 'vector', lambda a: me.vertices.foreach_get('co', a)))
        elif name in ('starts', 'lens'):
            if not read:
                starts = np.empty(nf, dtype=np.int32)
                if nf:
                    me.polygons.foreach_get('loop_start', starts)
                read.append(starts)
            if name == 'starts':
                out.append(read[0])
            else:
                out.append(np.diff(np.append(read[0], np.int32(nl))).astype(np.int32))
        elif name == 'corner_verts':
            out.append(attr('.corner_vert', nl, np.int32, fallback=lambda a: me.loops.foreach_get('vertex_index', a)))
        elif name == 'corner_edges':
            out.append(attr('.corner_edge', nl, np.int32, fallback=lambda a: me.loops.foreach_get('edge_index', a)))
        elif name == 'edge_verts':
            out.append(attr('.edge_verts', ne * 2, np.int32, fallback=lambda a: me.edges.foreach_get('vertices', a)))
        elif name in FLAGS:
            # stored only when something is hidden (or selected): nothing is, otherwise
            layer, domain = FLAGS[name]
            out.append(attr(layer, {'vert': nv, 'edge': ne, 'face': nf}[domain], bool))
        else:
            raise KeyError(name)
    return out


TILT = (0.55, 0.835)            # cos, sin of 56.6 degrees: the four rays tilted from the normal
RING = (0.17364817766693033, 0.984807753012208)     # cos, sin of 80 degrees: the ring of eight low rays
ROOM = 0.2                      # tiles clear above a point (along the normal) for the ring to be cast from it
LOW = 8                         # sideways(n)[:LOW] is the ring


def sideways(n):
    """The hidden test's rays besides the normal `n` (unit), in the order they are cast: a ring of eight 80 degrees
    from it (along a, b = n x a and between them), then four tilted 56.6 degrees from it (along a and b). A face under
    an open overhang sees out under its edge along the ring (the tilted rays climb a tile for every 1.5 they go
    sideways, so a floor more than 1.5 times the clearance in from the edge saw only the overhang's back, and a
    one-sided bridge deck over a river bed made the bed hidden); a face inside another part sees nothing but backs
    either way. The ring is cast only from a point with ROOM clear above it: a sheet lying a hair above a face hides
    it, as one lying on it does, though a ray that low would find the slit. guard_region._ray_dirs makes the same
    directions in arrays."""
    a = n.orthogonal().normalized()
    b = n.cross(a)
    c, s = RING
    d = s * 0.7071067811865476
    return ([(n * c + t * s).normalized() for t in (a, -a, b, -b)]
            + [(n * c + a * (x * d) + b * (y * d)).normalized() for x, y in ((1, 1), (1, -1), (-1, 1), (-1, -1))]
            + [(n * TILT[0] + t * TILT[1]).normalized() for t in (a, -a, b, -b)])


STRAIGHT = math.radians(1.0)    # a quad's corner this close to a straight line is a straight corner (audit straight)
LIE = 0.002     # tiles: two faces overlapping in one plane, each within this of the other's plane, lie on each other


class _Lying:
    """What the lying-on test (_lie_on) needs of each of `faces` (in world space), worked out from that face's own
    corners alone, so a face gets the same numbers whichever faces it is worked out with (the guard tests a few faces
    against the faces kept from the mesh a build started from): its unit normal and centre, its corners pulled in as
    crossing_faces pulls them (neighbours that only share an edge or a corner never overlap) as triangles, fanned
    from a quad's inner corner when it is bent in, the bounds of those corners grown by half LIE, how far they reach
    from the centre and how far they stand off the face's own plane. A face of no area (audit's 1e-9 square tiles)
    has no triangles and lies on nothing."""

    def __init__(self, faces, tile):
        import numpy as np
        n = len(faces)
        lens = np.fromiter((len(f.verts) for f in faces), np.int64, n)
        co = np.fromiter(chain.from_iterable(v.co for f in faces for v in f.verts), np.float64,
                         3 * int(lens.sum())).reshape(-1, 3)
        starts = np.cumsum(lens) - lens
        self.normal, self.centre = np.zeros((n, 3)), np.zeros((n, 3))
        self.lo, self.hi = np.zeros((n, 3)), np.zeros((n, 3))
        self.reach, self.off = np.zeros(n), np.zeros(n)
        self.first, self.count = np.zeros(n, np.int64), np.zeros(n, np.int64)
        inset, grow, floor = 0.002 * tile, 0.5 * LIE * tile, 2e-9 * tile * tile
        tris, made = [], 0
        # faces with the same number of corners together, corner by corner: no sum runs over more than one face
        for size in np.unique(lens).tolist():
            which = np.flatnonzero(lens == size)
            pts = [co[starts[which] + k] for k in range(size)]
            centre = pts[0].copy()
            for p in pts[1:]:
                centre += p
            centre /= size
            twice = np.zeros((len(which), 3))           # Newell: twice the area along the normal
            for k in range(size):
                twice += np.cross(pts[k], pts[(k + 1) % size])
            length = np.sqrt(twice[:, 0] * twice[:, 0] + twice[:, 1] * twice[:, 1] + twice[:, 2] * twice[:, 2])
            ok = (length > floor) & np.isfinite(length) & np.isfinite(centre).all(1)
            normal = twice / np.where(ok, length, 1.0)[:, None]
            pulled = []
            reach, off = np.zeros(len(which)), np.zeros(len(which))
            for p in pts:
                d = centre - p
                far = np.sqrt(d[:, 0] * d[:, 0] + d[:, 1] * d[:, 1] + d[:, 2] * d[:, 2])
                q = p + d * np.where(far > 1e-12, np.minimum(0.01, inset / np.maximum(far, 1e-300)), 0.0)[:, None]
                pulled.append(q)
                d = q - centre
                np.maximum(reach, np.sqrt(d[:, 0] * d[:, 0] + d[:, 1] * d[:, 1] + d[:, 2] * d[:, 2]), out=reach)
                np.maximum(off, np.abs(d[:, 0] * normal[:, 0] + d[:, 1] * normal[:, 1] + d[:, 2] * normal[:, 2]),
                           out=off)
            lo, hi = pulled[0].copy(), pulled[0].copy()
            for p in pulled[1:]:
                np.minimum(lo, p, out=lo)
                np.maximum(hi, p, out=hi)
            corner = np.stack(pulled, axis=1)
            start = np.zeros(len(which), np.int64)
            concave = None
            if size == 4:
                # a quad bent in is two triangles from its inner corner (the other diagonal runs outside it)
                turn = [np.cross(pts[k] - pts[k - 1], pts[(k + 1) % 4] - pts[k]) * twice for k in range(4)]
                bent = np.stack([t[:, 0] + t[:, 1] + t[:, 2] < 0 for t in turn], axis=1)
                concave = bent.any(1)
                start = np.where(concave, bent.argmax(1), 0)
            fan = np.array([(0, k, k + 1) for k in range(1, size - 1)], np.int64)
            ids = (start[:, None, None] + fan[None]) % size
            got = np.take_along_axis(corner[:, None, :, :], ids[..., None], axis=2)    # (faces, size - 2, 3, 3)
            if concave is not None and concave.any():
                # A concave quad's raw centroid can lie outside the face, pulling its reflex corner into an
                # adjacent face; pull each fanned triangle's corners toward that triangle's own centroid instead.
                ci = np.flatnonzero(concave)
                raw = np.stack([p[ci] for p in pts], axis=1)
                tri_raw = np.take_along_axis(raw[:, None, :, :], ids[ci][..., None], axis=2)
                tc = tri_raw.mean(axis=2, keepdims=True)
                td = tc - tri_raw
                tfar = np.sqrt((td * td).sum(axis=-1, keepdims=True))
                ctri = tri_raw + td * np.where(tfar > 1e-12, np.minimum(0.01, inset / np.maximum(tfar, 1e-300)), 0.0)
                got[ci] = ctri
                flat_c = ctri.reshape(len(ci), -1, 3)
                lo[ci] = flat_c.min(axis=1)
                hi[ci] = flat_c.max(axis=1)
                dc = flat_c - centre[ci, None, :]
                reach[ci] = np.sqrt((dc * dc).sum(axis=-1)).max(axis=1)
                off[ci] = np.abs((dc * normal[ci, None, :]).sum(axis=-1)).max(axis=1)
            self.normal[which], self.centre[which] = normal, centre
            self.lo[which], self.hi[which] = lo - grow, hi + grow
            self.reach[which], self.off[which] = reach, off
            keep = np.flatnonzero(ok)
            tris.append(got[keep].reshape(-1, 3, 3))
            self.first[which[keep]] = made + np.arange(len(keep)) * (size - 2)
            self.count[which[keep]] = size - 2
            made += len(keep) * (size - 2)
        self.tris = np.concatenate(tris) if tris else np.zeros((0, 3, 3))
        self.ok = self.count > 0
        self._grid = None

    @property
    def grid(self):
        """The bounds filed in a grid (_BoxGrid), made when first asked."""
        if self._grid is None:
            self._grid = _BoxGrid(self.lo, self.hi)
        return self._grid

    def search(self, k, tile):
        """How far from face k's centre every face lying on it comes within (lies_on looks that far in a ray tree):
        where the two overlap seen along an axis, the other face is within LIE of this one's plane, and that axis is
        at most 56 degrees off the plane's normal (the axis nearest both normals), so it lies within 1.8 times that,
        and this face's own corners standing off its plane, of a point of this face."""
        return float(self.reach[k] + 1.8 * (LIE * tile + self.off[k]) + 1e-4 * tile)


class _BoxGrid:
    """Boxes (rows `lo`..`hi`) filed under the cells of a grid they reach, to find the boxes meeting a box without
    comparing it with every one. A box reaching more than CELLS cells is compared with every one instead."""
    CELLS = 64

    def __init__(self, lo, hi):
        import numpy as np
        self.lo, self.hi = lo, hi
        self.n = n = len(lo)
        self.keys = self.owner = self.big = np.zeros(0, np.int64)
        self.wide = np.ones(n, dtype=bool)
        if not n:
            return
        low, high = lo.min(0), hi.max(0)
        span = float((high - low).max())
        if not np.isfinite(span):
            self.big = np.arange(n)
            return
        # cells twice a box across: most boxes reach one to eight of them, each holding a handful
        self.h = max(2 * float(np.median((hi - lo).max(1))), span / 2 ** 20, 1e-12)
        self.o = low - self.h / 2
        self.dims = np.floor((high - self.o) / self.h).astype(np.int64) + 1
        self.a, b = self._cells(lo, hi)
        self.wide = (b - self.a + 1).prod(1) > self.CELLS
        self.big = np.flatnonzero(self.wide)
        small = np.flatnonzero(~self.wide)
        keys, owner, _cell = self._expand(self.a[small], b[small], small)
        order = np.argsort(keys, kind='stable')
        self.keys, self.owner = keys[order], owner[order]

    def _cells(self, lo, hi):
        import numpy as np
        top = self.dims - 1
        with np.errstate(invalid='ignore'):
            a = np.clip(np.nan_to_num(np.floor((lo - self.o) / self.h)), 0, top).astype(np.int64)
            b = np.clip(np.nan_to_num(np.floor((hi - self.o) / self.h)), 0, top).astype(np.int64)
        return a, b

    def _expand(self, a, b, ids):
        """(cell key, id, cell) for every cell of each box a..b (cell rows)."""
        import numpy as np
        size = b - a + 1
        count = size[:, 0] * size[:, 1] * size[:, 2]
        rep = np.repeat(np.arange(len(a)), count)
        local = np.arange(int(count.sum())) - np.repeat(np.cumsum(count) - count, count)
        sy, sz = size[rep, 1], size[rep, 2]
        cell = np.stack((a[rep, 0] + local // (sy * sz), a[rep, 1] + (local // sz) % sy, a[rep, 2] + local % sz), 1)
        return (cell[:, 0] * self.dims[1] + cell[:, 1]) * self.dims[2] + cell[:, 2], ids[rep], cell

    def meeting(self, lo, hi, among=False):
        """(query rows, box rows) for every query box (rows `lo`..`hi`) and filed box that meet, each pair once.
        `among`: the queries are the filed boxes themselves; each pair is given once, lower row first, and a box
        does not meet itself."""
        import numpy as np
        qs, bs = [], []
        nq, n = len(lo), self.n
        if nq and n:
            wide = np.ones(nq, dtype=bool)
            if len(self.keys):
                a, b = self._cells(lo, hi)
                wide = (b - a + 1).prod(1) > self.CELLS
                small = np.flatnonzero(~wide)
                keys, q, cell = self._expand(a[small], b[small], small)
                left, right = np.searchsorted(self.keys, keys, 'left'), np.searchsorted(self.keys, keys, 'right')
                span = right - left
                rep = np.repeat(np.arange(len(keys)), span)
                box = self.owner[np.arange(int(span.sum())) - np.repeat(np.cumsum(span) - span, span) + left[rep]]
                q, cell = q[rep], cell[rep]
                if among:                               # two small boxes find each other from both ends
                    lower = q < box
                    q, box, cell = q[lower], box[lower], cell[lower]
                # two boxes share a run of cells: the pair is taken in the first of them only
                first = np.maximum(a[q], self.a[box])
                once = (cell[:, 0] == first[:, 0]) & (cell[:, 1] == first[:, 1]) & (cell[:, 2] == first[:, 2])
                qs.append(q[once])
                bs.append(box[once])
            for k in np.flatnonzero(wide).tolist():     # a query too big for the grid: against every box
                hit = np.flatnonzero((lo[k, 0] <= self.hi[:, 0]) & (lo[k, 1] <= self.hi[:, 1])
                                     & (lo[k, 2] <= self.hi[:, 2]) & (self.lo[:, 0] <= hi[k, 0])
                                     & (self.lo[:, 1] <= hi[k, 1]) & (self.lo[:, 2] <= hi[k, 2]))
                if among:                               # (a pair of big boxes is found from the first of them)
                    hit = hit[~self.wide[hit] | (hit > k)]
                qs.append(np.full(len(hit), k))
                bs.append(hit)
            if len(self.big) and not among:             # (among the filed boxes, a big one finds its own pairs)
                ask = np.flatnonzero(~wide)
                for part in range(0, len(ask), 4096):
                    q = np.repeat(ask[part:part + 4096], len(self.big))
                    qs.append(q)
                    bs.append(np.tile(self.big, len(q) // len(self.big)))
        if not qs:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        q, box = np.concatenate(qs), np.concatenate(bs)
        meet = ((lo[q, 0] <= self.hi[box, 0]) & (lo[q, 1] <= self.hi[box, 1]) & (lo[q, 2] <= self.hi[box, 2])
                & (self.lo[box, 0] <= hi[q, 0]) & (self.lo[box, 1] <= hi[q, 1]) & (self.lo[box, 2] <= hi[q, 2]))
        if among:
            meet &= q != box
        q, box = q[meet], box[meet]
        if among:
            q, box = np.minimum(q, box), np.maximum(q, box)
        return q, box


def _lie_on(a, i, b, j, tile):
    """For each pair of face i[k] of `a` and face j[k] of `b` (_Lying rows): whether the two lie on each other. Both
    have area, their grown bounds meet, they face the same way within 2.6 degrees (crossing_faces' flat pairs; two
    faces facing each other, a post's foot on a kerb top, touch without flickering, and one wholly on the other is
    still found by hidden's rays), every pulled-in corner of each is within LIE of the other's plane, and seen along
    the axis nearest their normals a pulled-in triangle of one overlaps one of the other (no line between them). The
    same answer either way round, and for a pair whichever other pairs are asked about with it."""
    import numpy as np
    out = np.zeros(len(i), dtype=bool)
    meet = a.ok[i] & b.ok[j]
    for k in range(3):
        meet &= (a.lo[i, k] <= b.hi[j, k]) & (b.lo[j, k] <= a.hi[i, k])
    at = np.flatnonzero(meet)
    if not len(at):
        return out
    i, j = i[at], j[at]
    na, nb = a.normal[i], b.normal[j]
    dot = na[:, 0] * nb[:, 0] + na[:, 1] * nb[:, 1] + na[:, 2] * nb[:, 2]
    d = b.centre[j] - a.centre[i]
    near = LIE * tile
    # (each centre is among its pulled-in corners' weights: a quick look before the corners themselves)
    flat = ((dot > 0.999) & (np.abs(d[:, 0] * na[:, 0] + d[:, 1] * na[:, 1] + d[:, 2] * na[:, 2]) < near)
            & (np.abs(d[:, 0] * nb[:, 0] + d[:, 1] * nb[:, 1] + d[:, 2] * nb[:, 2]) < near))
    at, i, j, na, nb, dot = at[flat], i[flat], j[flat], na[flat], nb[flat], dot[flat]
    if not len(at):
        return out
    axis = np.abs(na + nb).argmax(1)
    # every triangle of the one against every triangle of the other
    ca, cb = a.count[i], b.count[j]
    per = ca * cb
    rep = np.repeat(np.arange(len(i)), per)
    w = np.arange(int(per.sum())) - np.repeat(np.cumsum(per) - per, per)
    TA = a.tris[a.first[i][rep] + w // cb[rep]]
    TB = b.tris[b.first[j][rep] + w % cb[rep]]

    def standing(T, centre, normal):
        # how far a triangle's corners stand off the other face's plane, the furthest
        d = [np.abs((T[:, c, 0] - centre[:, 0]) * normal[:, 0] + (T[:, c, 1] - centre[:, 1]) * normal[:, 1]
                    + (T[:, c, 2] - centre[:, 2]) * normal[:, 2]) for c in range(3)]
        return np.maximum(np.maximum(d[0], d[1]), d[2])
    off = np.maximum(standing(TB, a.centre[i][rep], na[rep]), standing(TA, b.centre[j][rep], nb[rep]))
    rows = np.arange(len(rep))
    u, v = ((axis + 1) % 3)[rep], ((axis + 2) % 3)[rep]
    A = (TA[rows, :, u], TA[rows, :, v])                # each corner seen along the axis, rows of three
    B = (TB[rows, :, u], TB[rows, :, v])

    def ends(P, nx, ny):
        p = [nx * P[0][:, c] + ny * P[1][:, c] for c in range(3)]
        return np.minimum(np.minimum(p[0], p[1]), p[2]), np.maximum(np.maximum(p[0], p[1]), p[2])
    apart = np.zeros(len(rep), dtype=bool)
    for P in (A, B):
        for c in range(3):
            # across each edge of each triangle: a line between them
            nx, ny = P[1][:, c] - P[1][:, (c + 1) % 3], P[0][:, (c + 1) % 3] - P[0][:, c]
            (alo, ahi), (blo, bhi) = ends(A, nx, ny), ends(B, nx, ny)
            apart |= (ahi < blo) | (bhi < alo)
    first = np.cumsum(per) - per
    over = np.bincount(rep, weights=~apart, minlength=len(i)) > 0
    out[at[over & (np.maximum.reduceat(off, first) < near)]] = True
    return out


def lies_on(faces, sources, tile):
    """For each of `faces` (in world space, of any mesh): whether it lies on a face of one of `sources`, (probe,
    passes) pairs: a HiddenProbe, and passes(k, g) telling whether its face g does not count for faces[k] (the face
    itself, a face an edit took away). The faces that could lie on each are found in the probe's ray tree within
    _Lying.search of it, so this finds what HiddenProbe.lying finds over a whole mesh."""
    import numpy as np
    out = np.zeros(len(faces), dtype=bool)
    if not faces:
        return out
    ask = _Lying(faces, tile)
    for probe, passes in sources:
        if probe is None or probe.tree is None:
            continue
        nearest, solid = probe.tree.find_nearest_range, probe.solid
        found, row = [], {}
        for k in np.flatnonzero(ask.ok).tolist():
            reach = ask.search(k, tile)
            for _co, _normal, index, _dist in nearest(ask.centre[k].tolist(), reach):
                g = solid[index]
                if not passes(k, g):
                    found.append((k, row.setdefault(g, len(row))))
        if not found:
            continue
        pairs = np.unique(np.array(found, np.int64), axis=0)
        them = _Lying(list(row), tile)
        on = _lie_on(ask, pairs[:, 0], them, pairs[:, 1], tile)
        out[pairs[on, 0]] = True
    return out


def hidden_faces(bm, tile, skip=None, only=None):
    """Indices of faces that cannot be seen: looking out along the face normal from just in front of it, the first
    thing in view is the back of another face (this face is inside that shell) or a face right against it
    (coincident), or the face lies on another face where the two overlap in one plane (HiddenProbe.lying), however
    little of it is covered. `skip(face)` leaves transparent parts, such as water, out of the view test. `only`
    (face indices) tests those faces alone, against the whole mesh (guard_region)."""
    probe = HiddenProbe(bm, tile, skip, whole=only is None)
    try:
        faces = bm.faces if only is None else [bm.faces[i] for i in sorted(set(only))]
        return probe.hidden_indices(faces)
    finally:
        probe.free()


class HiddenProbe:
    """What hidden_faces casts its rays against, made once: the mesh's solid faces in a ray tree. `hidden(face)`
    answers for one face of `bm`. With `whole`, the solid faces are copied apart (the full audit); otherwise `bm`
    itself is the probe, or a copy with the skipped faces deleted, so the faces keep their order without a Python
    call a face. A face is cut into the same triangles whether or not it shares its vertices, so the rays hit what
    they hit either way. guard_region keeps one for the mesh a builder started from, while F9 builds it again and
    again from the same mesh."""

    def __init__(self, bm, tile, skip=None, whole=True, skip_mask=None):
        bm.faces.ensure_lookup_table()
        self.bm = bm
        self.skip, self.mask = skip, None
        if skip_mask is not None:
            # the skipped faces as flags by index (guard_region has them as arrays): no Python call a face
            import numpy as np
            self.mask = np.asarray(skip_mask, dtype=bool)
            keep = np.flatnonzero(~self.mask)
            faces = bm.faces
            solid = list(faces) if len(keep) == len(faces) else [faces[i] for i in keep.tolist()]
            self.solid = solid
        else:
            self.solid = solid = [f for f in bm.faces if not (skip and skip(f))]
        self.probe = None
        self.tree = None
        self.lie = None                 # _Lying of the solid faces, made when first asked (lying)
        self.eps = 0.003 * tile
        self.tile = tile
        if not solid:
            return
        if whole:
            probe = bmesh.new()             # the solid faces only, in order, so probe face i is solid[i]
            for f in solid:
                probe.faces.new([probe.verts.new(v.co) for v in f.verts])
        else:
            probe = bm
            if len(solid) != len(bm.faces):
                probe = bm.copy()
                probe.faces.ensure_lookup_table()
                keep = {f.index for f in solid}
                bmesh.ops.delete(probe, geom=[g for g in probe.faces if g.index not in keep], context='FACES_ONLY')
                probe.faces.ensure_lookup_table()
                probe.faces.index_update()
        probe.normal_update()
        self.probe = probe
        self.tree = BVHTree.FromBMesh(probe, epsilon=0.0)

    def free(self):
        if self.probe is not None and self.probe is not self.bm:
            self.probe.free()
        self.probe = self.tree = self.lie = None

    def lying(self, faces):
        """The indices of those of `faces` (faces of the mesh the probe was made from) that lie on another solid face:
        the two face the same way and overlap in one plane (_lie_on), however little of either is covered. The rays of
        `hidden` find a face only when every point they start from is covered: two floors laid half over each other,
        or a strip of one under the edge of the other, flicker in the game all the same. A face left out of the probe
        (see-through or hidden) lies on nothing. Most of the mesh is worked out in one go (every pair of faces whose
        bounds meet); a few faces each look in the ray tree (lies_on), which finds the same."""
        import numpy as np
        if self.tree is None:
            return set()
        ask = [f for f in faces if self.is_solid(f)]
        if not ask:
            return set()
        if 4 * len(ask) < len(self.solid):
            on = lies_on(ask, [(self, lambda k, g: g is ask[k])], self.tile)
            return {ask[k].index for k in np.flatnonzero(on).tolist()}
        if self.lie is None:
            self.lie = _Lying(self.solid, self.tile)
        lie = self.lie
        i, j = lie.grid.meeting(lie.lo, lie.hi, among=True)
        on = _lie_on(lie, i, lie, j, self.tile)
        solid = self.solid
        found = {solid[k].index for k in np.union1d(i[on], j[on]).tolist()}
        return found & {f.index for f in ask} if len(ask) < len(solid) else found

    def is_solid(self, f):
        """Whether `f` (a face of the mesh the probe was made from) is one of the faces the rays stop at."""
        if self.mask is not None:
            return not self.mask[f.index]
        return not (self.skip and self.skip(f))

    def hidden(self, f, witness=None):
        """Whether `f` (a face of the mesh the probe was made from) cannot be seen. With a list as `witness`, a face
        that can be seen adds the sightline that sees out: (where it starts, its direction, where it stops or None,
        the face it stops at or None); when that is a ring ray, the ray along the normal that gave it room follows
        in the same form."""
        tree, solid, eps, tile = self.tree, self.solid, self.eps, self.tile
        if tree is None or f.normal.length < 0.5:
            return False
        last = [None]
        room = [None]                   # the ray along the normal, when a ring ray is the one that saw out

        def blocked(point, direction):
            # Start just behind the face so a face lying right on it is still in view; the face itself is skipped.
            n = f.normal
            start = origin = point - n * eps
            for _ in range(4):
                hit, hit_normal, index, dist = tree.ray_cast(start, direction, 1e6)
                if hit is None or solid[index] is not f:
                    break
                start = hit + direction * (1e-5 * tile)     # in tiles: a fixed 1e-5 cannot step past a face in RAW units
            last[0] = (origin, direction, hit, None if hit is None else solid[index])
            if hit is None:
                return False
            return (hit - point).dot(n) < 2 * eps or hit_normal.dot(direction) > 0.001

        def lying_on(point):
            # A face exactly on another (same plane, either way round): a ray from just behind passes both planes
            # in one step, so look for it directly.
            for _co, normal, index, _dist in tree.find_nearest_range(point, 0.25 * eps):
                if solid[index] is not f and abs(normal.dot(f.normal)) > 0.99:
                    return True
            return False

        def covered(point):
            # Out along the normal, four ways tilted from it and a low ring (sideways): a face under an open overhang
            # still sees out sideways; a face inside another part, or lying flat against one, sees nothing but backs
            # and the face.
            room[0] = None
            if lying_on(point):
                return True
            n = f.normal
            if not blocked(point, n):
                return False
            up = last[0]
            rays = sideways(n)
            for k in range(0 if (up[2] - point).dot(n) >= ROOM * tile else LOW, len(rays)):
                if not blocked(point, rays[k]):
                    room[0] = up if k < LOW else None
                    return False
            return True

        # A face counts as hidden only when its centre and the points most of the way to each corner are all
        # covered: a wall end that shows above a lower neighbour is visible, a face inside another part is not.
        centre = f.calc_center_median()
        if covered(centre) and all(covered(centre.lerp(v.co, 0.7)) for v in f.verts):
            return True
        if witness is not None:
            witness.append(last[0])          # the ray that saw out (covered stops at the first one)
            if room[0] is not None:
                witness.append(room[0])
        return False

    def hidden_indices(self, faces):
        """[f.index for f in faces if f.index in self.lying(faces) or self.hidden(f)], quicker: the same rays and
        nearest-face looks in the same order, made without hidden()'s per-face helpers. Most faces see out along the
        normal from their centre, the first thing hidden() looks at, so that look is made inline; a face whose centre
        is covered goes on from there (the sideways rays, then the points towards the corners) without looking
        again."""
        tree, solid, eps = self.tree, self.solid, self.eps
        if tree is None:
            return []
        faces = list(faces)
        lying = self.lying(faces)
        ray_cast, nearest = tree.ray_cast, tree.find_nearest_range
        step, reach, front = 1e-5 * self.tile, 0.25 * eps, 2 * eps
        room = ROOM * self.tile

        def blocked(f, n, point, direction):
            start = point - n * eps
            for _ in range(4):
                hit, hit_normal, index, _dist = ray_cast(start, direction, 1e6)
                if hit is None or solid[index] is not f:
                    break
                start = hit + direction * step
            if hit is None:
                return False
            return (hit - point).dot(n) < front or hit_normal.dot(direction) > 0.001

        def stopped_up(f, n, point):
            # blocked(f, n, point, n) as how far above `point` the ray stops; None when it sees out
            start = point - n * eps
            for _ in range(4):
                hit, hit_normal, index, _dist = ray_cast(start, n, 1e6)
                if hit is None or solid[index] is not f:
                    break
                start = hit + n * step
            if hit is None:
                return None
            up = (hit - point).dot(n)
            return up if up < front or hit_normal.dot(n) > 0.001 else None

        def lying_on(f, n, point):
            for _co, normal, index, _dist in nearest(point, reach):
                if solid[index] is not f and abs(normal.dot(n)) > 0.99:
                    return True
            return False

        def covered(f, n, point, rays):
            if lying_on(f, n, point):
                return True
            up = stopped_up(f, n, point)
            if up is None:
                return False
            if not rays:
                rays += sideways(n)
            return all(blocked(f, n, point, d) for d in (rays if up >= room else rays[LOW:]))

        out = []
        for f in faces:
            if f.index in lying:
                out.append(f.index)
                continue
            n = f.normal
            if n.length < 0.5:
                continue
            centre = f.calc_center_median()
            rays = []
            for _co, normal, index, _dist in nearest(centre, reach):      # lying_on(centre)
                if solid[index] is not f and abs(normal.dot(n)) > 0.99:
                    break
            else:
                start = centre - n * eps                                    # blocked(centre, n)
                for _ in range(4):
                    hit, hit_normal, index, _dist = ray_cast(start, n, 1e6)
                    if hit is None or solid[index] is not f:
                        break
                    start = hit + n * step
                if hit is None:
                    continue                                                # the centre sees out: visible
                up = (hit - centre).dot(n)
                if not (up < front or hit_normal.dot(n) > 0.001):
                    continue
                rays += sideways(n)
                if not all(blocked(f, n, centre, d) for d in (rays if up >= room else rays[LOW:])):
                    continue
            if all(covered(f, n, centre.lerp(v.co, 0.7), rays) for v in f.verts):
                out.append(f.index)
        return out


def crossing_faces(bm, tile, skip=None, *, pairs=False, _solid=None):
    """Indices of faces that pass through another face: the two cut each other somewhere inside, not only where
    they meet along a shared or touching edge. Each face is shrunk a hair towards its centre (0.002 tiles) before
    the test, so welded neighbours, a T-junction and a wall standing on a floor do not count; two faces lying flat
    on each other are left to the hidden test. Hidden faces and `skip(face)` (water, which may cut into a bank by
    design) are left out. A bent flight folding through itself, or a rock pushed into a wall, shows up here.
    With pairs=True return every intersecting face-index pair, for before/after deformation checks. Comparing
    pairs rather than offender counts also detects a new crossing between faces already involved elsewhere."""
    bm.faces.ensure_lookup_table()
    if _solid is not None:
        solid = _solid                  # audit's own pass over the faces made the same choice
    else:
        floor = 1e-9 * tile * tile
        solid = [f for f in bm.faces
                 if not f.hide and not (skip and skip(f)) and f.normal.length > 0.5 and f.calc_area() > floor]
    if len(solid) < 2:
        return []
    inset = 0.002 * tile
    co, polys = [], []
    for f in solid:
        c = f.calc_center_median()
        start = len(co)
        for v in f.verts:
            d = c - v.co
            L = d.length
            co.append(v.co + d * (min(0.01, inset / L) if L > 1e-12 else 0.0))
        polys.append(list(range(start, len(co))))
    tree = BVHTree.FromPolygons(co, polys, all_triangles=False, epsilon=0.0)
    found = set()
    contacts = set()
    for i, j in tree.overlap(tree):
        if i >= j or (not pairs and i in found and j in found):
            continue
        a, b = solid[i], solid[j]
        if abs(a.normal.dot(b.normal)) > 0.999 and abs((b.verts[0].co - a.verts[0].co).dot(a.normal)) < inset:
            continue                    # lying flat on each other: the hidden test's coincident faces
        found.update((i, j))
        if pairs:
            contacts.add(tuple(sorted((a.index, b.index))))
    return sorted(contacts) if pairs else sorted(solid[i].index for i in found)


def t_junctions(bm, tile, distance=0.02, *, _arrays=None):
    """(vertex index, edge index) pairs where a vertex lies on an edge it is not part of, within `distance`
    tiles of the edge and away from its ends. Hidden elements are left out. On an open seam this is the
    unjoined contact Find Unjoined Contacts welds; inside a closed surface it is a crack the game would show.
    The edges a vertex could be on are found first in bulk (_tee_edges); only those are looked at one by one, as
    before. `_arrays` is audit's own read of the mesh (_tee_arrays)."""
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    d = distance * tile
    arrays = _arrays if _arrays is not None else _tee_arrays(bm)
    todo = None if arrays is None else _tee_edges(*arrays, d, tile)
    if todo is not None and not len(todo):
        return []
    verts = [v for v in bm.verts if not v.hide]
    if not verts:
        return []
    kd = kdtree.KDTree(len(verts))
    for i, v in enumerate(verts):
        kd.insert(v.co, i)
    kd.balance()
    found = []
    for e in (bm.edges if todo is None else [bm.edges[i] for i in todo.tolist()]):
        if e.hide:
            continue
        a, b = e.verts[0].co, e.verts[1].co
        ab = b - a
        L = ab.length
        if L < 1e-12:
            continue
        mid = (a + b) / 2
        for _co, j, _dist in kd.find_range(mid, L / 2 + d):
            v = verts[j]
            if v in e.verts:
                continue
            f = (v.co - a).dot(ab) / (L * L)
            if 1e-4 < f < 1 - 1e-4 and (a + ab * f - v.co).length <= d:
                found.append((v.index, e.index))
    return found


def _tee_arrays(bm):
    """(corners, hidden vertices, edge ends, hidden edges) of `bm` as arrays by position, for _tee_edges; None when
    the vertex indices are not their positions (the edge ends are read by index)."""
    import numpy as np
    nv, ne = len(bm.verts), len(bm.edges)
    if not np.array_equal(np.fromiter((v.index for v in bm.verts), np.int64, nv), np.arange(nv)):
        return None
    co = np.fromiter(chain.from_iterable(v.co for v in bm.verts), np.float32, 3 * nv).reshape(-1, 3)
    vhide = np.fromiter((v.hide for v in bm.verts), bool, nv)
    ends = np.array([v.index for e in bm.edges for v in e.verts], np.int64).reshape(-1, 2)
    ehide = np.fromiter((e.hide for e in bm.edges), bool, ne)
    return co, vhide, ends, ehide


def _tee_edges(co, vhide, ends, ehide, d, tile):
    """Positions (sorted) of every edge t_junctions could find a vertex on, and maybe a few more; None when that
    cannot be told (then every edge is looked at). A vertex counts on an edge when it lies within `d` of it, between
    1e-4 and 1 - 1e-4 of the way along; that is worked out here again in doubles with room to spare for the singles
    t_junctions works in (0.01 of the way at either end, 1 % of `d` and 2e-5 of the largest coordinate across),
    for the vertices in a grid of cells around each edge. An edge too short for that room to hold, crossing more
    than 64 cells or among more than 256 vertices, is always looked at."""
    import numpy as np
    if not d >= 0:
        return np.empty(0, np.int64)            # no vertex is ever within a negative (or NaN) distance
    P = np.asarray(co, np.float64).reshape(-1, 3)
    live = np.flatnonzero(~np.asarray(ehide, bool))
    vis = np.flatnonzero(~np.asarray(vhide, bool))
    if not len(live) or not len(vis):
        return np.empty(0, np.int64)
    if not np.isfinite(P).all():
        return None
    ends = np.asarray(ends, np.int64).reshape(-1, 2)[live]
    A, B = P[ends[:, 0]], P[ends[:, 1]]
    AB = B - A
    L2 = np.einsum('ij,ij->i', AB, AB)
    L = np.sqrt(L2)
    M = max(float(np.abs(P).max()), tile, d)
    r = 1.01 * d + 2e-5 * M
    short = L < max(1e-4 * M, (1e-4 * M * d) ** 0.5, 1e-6)
    Pv = P[vis]
    low, high = Pv.min(0), Pv.max(0)
    longer = L[~short]
    h = max(float(np.median(longer)) if len(longer) else 0.0, 2 * r, float((high - low).max()) / 2 ** 20)
    if not h > 0:
        return None
    o = low - h / 2                # level pieces sit on the tile grid: keep their vertices off the cell walls
    dims = np.floor((high - o) / h).astype(np.int64) + 1
    cell = np.floor((Pv - o) / h).astype(np.int64)
    key = (cell[:, 0] * dims[1] + cell[:, 1]) * dims[2] + cell[:, 2]
    order = np.argsort(key, kind='stable')
    cells_in_all = int(dims.prod())
    if cells_in_all <= 4 * len(vis) + 1024:
        held = np.bincount(key, minlength=cells_in_all)       # a table of every cell: no search
        start = np.cumsum(held) - held
    else:
        key = key[order]
        held = start = None
    grow = (r + 0.01 * L)[:, None]
    lo = np.maximum(np.floor((np.minimum(A, B) - grow - o) / h), 0)
    hi = np.minimum(np.floor((np.maximum(A, B) + grow - o) / h), dims - 1)
    size = np.maximum(hi - lo + 1, 0).astype(np.int64)
    lo = lo.astype(np.int64)
    count = size.prod(axis=1)
    always = short | (count > 64)
    take = np.where(always, 0, count)
    total = int(take.sum())
    found = np.flatnonzero(always)
    if total:
        edge = np.repeat(np.arange(len(live)), take)
        k = np.arange(total) - np.repeat(np.cumsum(take) - take, take)
        sz = size[edge]
        z = k % sz[:, 2]
        k //= sz[:, 2]
        y = k % sz[:, 1]
        x = k // sz[:, 1]
        cells = ((lo[edge, 0] + x) * dims[1] + lo[edge, 1] + y) * dims[2] + lo[edge, 2] + z
        if held is not None:
            first, many = start[cells], held[cells]
        else:
            first = np.searchsorted(key, cells, 'left')
            many = np.searchsorted(key, cells, 'right') - first
        # an edge among more than 256 vertices (a crowded patch of a sparse mesh) is looked at one by one as well
        crowded = np.bincount(edge, weights=many, minlength=len(live)) > 256
        if crowded.any():
            found = np.union1d(found, np.flatnonzero(crowded))
            keep = ~crowded[edge]
            edge, first, many = edge[keep], first[keep], many[keep]
        total = int(many.sum())
        if total:
            pe = np.repeat(edge, many)
            pv = order[np.repeat(first, many) + np.arange(total) - np.repeat(np.cumsum(many) - many, many)]
            other = (vis[pv] != ends[pe, 0]) & (vis[pv] != ends[pe, 1])    # an edge's own ends are not on it
            pe, pv = pe[other], pv[other]
            V = Pv[pv]
            a, ab = A[pe], AB[pe]
            w = V - a
            t = np.einsum('ij,ij->i', w, ab) / L2[pe]
            off = w - ab * t[:, None]
            near = (t > -0.01) & (t < 1.01) & (np.einsum('ij,ij->i', off, off) <= r * r)
            # a vertex exactly on an end (the end itself, or one lying on it) is 0 or 1 of the way along
            near &= ~((V == a).all(axis=1) | (V == B[pe]).all(axis=1))
            found = np.union1d(found, pe[near])
    return live[found]


def _water_meets_solid(v, e, transparent):
    """True when a T-junction is only see-through surface lying against solid: every face at the vertex is water and
    none at the edge, or the other way round. Water ships as its own mesh (rulebook 7), drawn see-through over the
    bank behind it, so its rim lying on a bank edge (or a bank vertex on its open rim) is no crack in the level. A
    vertex or edge shared by water and solid faces is welded across them and still counts."""
    if not transparent:
        return False
    def kind(faces):
        flags = {f.index in transparent for f in faces}
        return flags.pop() if len(flags) == 1 else None
    a, b = kind(v.link_faces), kind(e.link_faces)
    return a is not None and b is not None and a != b


def is_ledge(e):
    """A zero-thickness ledge (rulebook 46e): a floor sheet welded into a wall that runs straight on below it. The
    edge has three faces, one facing up (a floor) and two upright, nearly in one plane, one above the edge and one
    below, with the floor out in front of them. The levels weld most ledges into their cliffs this way, so it is not
    counted with the other edges on three faces."""
    if len(e.link_faces) != 3:
        return False
    floors = [f for f in e.link_faces if f.normal.z > 0.7]
    walls = [f for f in e.link_faces if abs(f.normal.z) < 0.26]
    if len(floors) != 1 or len(walls) != 2:
        return False
    a, b = walls
    if a.normal.dot(b.normal) < 0.9:
        return False
    mid = (e.verts[0].co + e.verts[1].co) * 0.5
    above = a.calc_center_median().z - mid.z
    below = b.calc_center_median().z - mid.z
    if above * below >= 0:
        return False
    facing = (a.normal + b.normal).normalized()
    return (floors[0].calc_center_median() - mid).dot(facing) > 0


def audit(bm, tile, matrix=None, skip=None, hidden=True, tee_distance=0.02, *, contacts=False, straight=False):
    """Counts and offenders for a bmesh. `matrix` puts the mesh in world space first (a copy is audited, the
    caller's bmesh and its indices are untouched). `skip(face)` marks see-through faces (water): they hide nothing
    (the hidden test looks through them, though a water face buried in solid is itself still reported hidden), they
    are left out of the crossing test, and a T-junction between them and solid faces does not count. `hidden=False` skips the hidden
    test. With `contacts=True`, also return `contacts` containing filtered (vertex, edge)
    `tees` and (face, face) `crossing` index pairs from the same audit pass.

    Returns a dict of counts (`faces`, `quads`, `triangles`, `ngons`, `degenerate`, `straight_corners`,
    `over_shared_edges`, `ledges`, `open_edges`, `inconsistent_edges`, `hidden`, `tees`, `crossing`) and `offenders`:
    index lists for `ngons`, `degenerate`, `straight_corners`, `hidden`, `crossing` (faces), `tees` (vertices),
    `over_shared_edges`, `ledges`, `inconsistent_edges` (edges). A zero-thickness ledge (`is_ledge`) counts as a ledge,
    not as an edge on three faces. `straight=True` counts `straight_corners`, quads with a corner within STRAIGHT of a
    straight line (None when not asked, as `hidden`): the PS1 draws a quad as two triangles, and cut along the
    diagonal that misses that corner one is a sliver with no area and the other's side runs past the corner, a
    T-junction with whatever meets it there. It is not in PROBLEM_KEYS: the builders' checks leave it out, as
    welding a piece into a face (Bake and Join, Seat on Wall, a stair into a cliff) leaves such quads."""
    transparent = {i for i, f in enumerate(bm.faces) if skip(f)} if skip is not None else set()
    work = bm.copy()                    # same element order, so index i is the same face in both
    if matrix is not None:
        to_world(work, matrix)
    for seq in (work.verts, work.edges, work.faces):
        seq.ensure_lookup_table()
        seq.index_update()
    work.normal_update()
    try:
        import numpy as np
        floor = 1e-9 * tile * tile
        # one pass over the faces for the counts and crossing_faces' faces (the same tests as before, each made once)
        count = quads = triangles = 0
        ngons, degenerate, bent, solid = [], [], [], []
        for i, f in enumerate(work.faces):
            if f.hide:
                continue
            count += 1
            k = len(f.verts)
            if k == 4:
                quads += 1
            elif k == 3:
                triangles += 1
            elif k > 4:
                ngons.append(i)
            area = f.calc_area()
            if area < floor:
                degenerate.append(i)
                continue
            if straight and k == 4 and any(abs(loop.calc_angle() - math.pi) < STRAIGHT for loop in f.loops):
                bent.append(i)
            if area > floor and i not in transparent and f.normal.length > 0.5:
                solid.append(f)
        # and one over the edges
        open_edges = 0
        over, ledges, inconsistent = [], [], []
        # a face with two corners in one place has an edge of no length, whatever its area
        collapsed, pinched = (1e-5 * tile) ** 2, set()
        for i, e in enumerate(work.edges):
            if e.hide:
                continue
            k = len(e.link_faces)
            if k == 2:
                if not e.is_contiguous:
                    inconsistent.append(i)
            elif k == 1:
                open_edges += 1
            elif k > 2:
                (ledges if is_ledge(e) else over).append(i)
            if (e.verts[0].co - e.verts[1].co).length_squared < collapsed:
                pinched.update(f.index for f in e.link_faces if not f.hide)
        degenerate = sorted(pinched.union(degenerate))
        nv, ne = len(work.verts), len(work.edges)
        co = np.fromiter(chain.from_iterable(v.co for v in work.verts), np.float32, 3 * nv).reshape(-1, 3)
        arrays = (co, np.fromiter((v.hide for v in work.verts), bool, nv),
                  np.array([v.index for e in work.edges for v in e.verts], np.int64).reshape(-1, 2),
                  np.fromiter((e.hide for e in work.edges), bool, ne))
        tees = [(v, e) for v, e in t_junctions(work, tile, tee_distance, _arrays=arrays)
                if not _water_meets_solid(work.verts[v], work.edges[e], transparent)]
        crossing = crossing_faces(work, tile,
                                  (lambda f: f.index in transparent) if transparent else None,
                                  pairs=contacts, _solid=solid)
        off = {
            'ngons': ngons,
            'degenerate': degenerate,
            'straight_corners': bent,
            'over_shared_edges': over,
            'ledges': ledges,
            'inconsistent_edges': inconsistent,
            'tees': sorted({v for v, e in tees}),
            'crossing': sorted({i for pair in crossing for i in pair}) if contacts else crossing,
        }
        if hidden:
            # the probe is the audited copy itself (HiddenProbe whole=False: the same triangles in the same order as
            # a copy of the solid faces, so the same hits), with hidden and see-through faces left out of it
            mask = np.fromiter((f.hide for f in work.faces), bool, len(work.faces))
            if transparent:
                mask[np.fromiter(transparent, np.int64, len(transparent))] = True
            probe = HiddenProbe(work, tile, whole=False, skip_mask=mask)
            try:
                off['hidden'] = probe.hidden_indices([f for f in work.faces if not f.hide])
            finally:
                probe.free()
        else:
            off['hidden'] = []
        result = {
            'faces': count,
            'quads': quads, 'triangles': triangles,
            'ngons': len(off['ngons']),
            'degenerate': len(off['degenerate']),
            'straight_corners': len(off['straight_corners']) if straight else None,
            'over_shared_edges': len(off['over_shared_edges']),
            'ledges': len(off['ledges']),
            'open_edges': open_edges,
            'inconsistent_edges': len(off['inconsistent_edges']),
            'hidden': len(off['hidden']) if hidden else None,
            'tees': len(off['tees']),
            'crossing': len(off['crossing']),
            'offenders': off,
        }
        if contacts:
            result['contacts'] = {'tees': tees, 'crossing': crossing}
    finally:
        work.free()
    return result


PROBLEM_KEYS = ('ngons', 'degenerate', 'hidden', 'crossing', 'tees', 'over_shared_edges', 'inconsistent_edges')


def clean(result):
    """True when the mesh passes every check the original levels pass (open edges are allowed: a level
    piece split from its surroundings has them by design)."""
    return result['faces'] > 0 and all(not result[k] for k in PROBLEM_KEYS)
