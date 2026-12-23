# SPDX-License-Identifier: GPL-3.0-or-later
"""What a builder's edit added to Check Level Mesh, looking only where the edit could matter.

An Edit Mode builder that checks its own result (edit_common.guarded) audited the whole mesh twice, before and after,
and compared the counts: about 15 microseconds a face each time on open ground and several times that inside rooms
and caves, so on a 10,000-face level every such build waited a second or more however small it was.

A build changes a few faces. A fault it adds involves one of them:

* an n-gon, a face without area, an edge on three faces, neighbours facing opposite ways: on a changed face;
* a T-junction: a changed vertex on an edge, or a vertex on a changed edge, within the T-junction distance;
* faces through each other: one of the two is a changed face, so the other reaches into its bounds (a face counts
  once however many it passes through, so each face near the change is tested against every face that reaches into
  its own bounds, wherever that one lies);
* a hidden face: a changed face, or a face that looks out through where the change is (the test looks out along the
  normal, four ways tilted 57 degrees from it and a ring of eight 80 degrees from it, mesh_audit.sideways; a face
  none of whose sightlines pass the change sees what it saw).

So both meshes are cut down to the faces that reach into the changed box (with a margin), the usual audit
(mesh_audit.audit) counts those, and the hidden test (whose rays need every face to be there) runs on the whole mesh
but only for the changed faces and the faces whose view cone meets the box. Faces outside are the same before and
after, and count the same in both, so the difference is the whole mesh's. When the change spans most of the mesh
(Fill Gaps round a level) this would save nothing and the whole mesh is audited as before.

F9 builds again and again from one mesh, so what is worked
out for the start is kept (_Kept): its arrays, its ray tree, each face's answer and, for a face that can be seen, the
sightline that sees out. A face keeps its answer unless the edit put a face across that sightline or took away the
face it stops at, so only those faces are tested again; the new mesh is tested against the start's tree (passing the
faces taken away) and a small tree of the new faces, without copying it. An F9 build (Operator.options.is_repeat) or a
held retry takes the kept start after a spot check instead of reading the whole mesh again, and borrows the first
build's snapshot to put back on a refusal; a build that starts anything else (new_session) reads in full first.
"""
import hashlib
import math
import numpy as np

from . import mesh_audit

MARGIN = 0.08               # tiles: beyond the T-junction distance (0.02), the crossing inset and the ray offsets
CONE = math.radians(81.0)   # the hidden test's lowest rays (mesh_audit.RING) are 80 degrees off the normal
WORTH_IT = 0.5              # above this share of the faces, audit the whole mesh
ROUND = 1e-5                # tiles: positions closer than this are the same position

_MASK = np.uint64(0xFFFFFFFFFFFFFFFF)


def _mix(q):
    """One 64-bit number per row of integer positions (wraps on overflow, which is wanted)."""
    with np.errstate(over='ignore'):
        h = (q[:, 0].astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15)
             ^ q[:, 1].astype(np.uint64) * np.uint64(0xC2B2AE3D27D4EB4F)
             ^ q[:, 2].astype(np.uint64) * np.uint64(0x165667B19E3779F9))
        h ^= h >> np.uint64(29)
        h *= np.uint64(0xBF58476D1CE4E5B9)
        h ^= h >> np.uint64(32)
    return h


def _world(co, m):
    """World positions (n, 3) of local ones (a flat array or rows): a vertex gets the same numbers whichever array it
    is read in (tests/test_guard_region.py checks it), so they can be copied from another mesh's arrays."""
    return co.astype(np.float64).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]


def _position_keys(world, tile):
    return _mix(np.round(world / (ROUND * tile)).astype(np.int64)) if len(world) else np.zeros(0, np.uint64)


def _face_parts(co, vert_keys, lens, starts, idx, hide, out, faces=None, facing=1.0):
    """Work out the bounds, centre, normal, radius, flatness and key of each face in `faces` (indices; every face when
    None) into `out` (lo, hi, centre, normal, radius, flat, keys), each from its own corners: the same numbers for a
    face whichever faces are worked out with it. `facing` -1 turns the normals over: a mirrored object's world corners
    run the other way round from the way its faces show (mesh_audit.to_world).

    Faces with the same number of corners go together (a level is quads and triangles), corner by corner: each sum,
    bound and product runs over a whole group's k-th corners at once (one reduceat per array over every corner, or
    reductions along a short middle axis, took several times as long)."""
    lo_out, hi_out, centre_out, normal_out, radius_out, flat_out, keys_out = out
    nf = len(lens)
    if faces is None:
        some = None
        contiguous = nf == 0 or (starts[0] == 0 and (np.diff(starts) == lens[:-1]).all())
        sizes = np.unique(lens).tolist()
    else:
        some = lens[faces]
        contiguous = False
        sizes = np.unique(some).tolist()
    for size in sizes:
        if contiguous and nf and (lens == size).all():
            which = slice(None)
            ids = idx.reshape(nf, size).T
        else:
            which = np.flatnonzero(lens == size) if some is None else faces[some == size]
            ids = idx[starts[which][None, :] + np.arange(size)[:, None]]
        pts = [co[ids[k]] for k in range(size)]
        lo, hi, total = pts[0].copy(), pts[0].copy(), pts[0].copy()
        for p_ in pts[1:]:
            np.minimum(lo, p_, out=lo)
            np.maximum(hi, p_, out=hi)
            total += p_
        centre = total / size
        lo_out[which], hi_out[which], centre_out[which] = lo, hi, centre
        # Newell: the sum of each corner crossed with the next, twice the area vector
        cx = np.zeros(len(lo))
        cy, cz = cx.copy(), cx.copy()
        far = np.zeros(len(lo))
        for k in range(size):
            a_, b_ = pts[k], pts[(k + 1) % size]
            cx += a_[:, 1] * b_[:, 2] - a_[:, 2] * b_[:, 1]
            cy += a_[:, 2] * b_[:, 0] - a_[:, 0] * b_[:, 2]
            cz += a_[:, 0] * b_[:, 1] - a_[:, 1] * b_[:, 0]
            d_ = a_ - centre
            np.maximum(far, d_[:, 0] * d_[:, 0] + d_[:, 1] * d_[:, 1] + d_[:, 2] * d_[:, 2], out=far)
        length = np.sqrt(cx * cx + cy * cy + cz * cz)
        safe = np.maximum(length, 1e-30) * facing
        normal_out[which] = np.stack((cx / safe, cy / safe, cz / safe), axis=1)
        flat_out[which] = length < 1e-30
        radius_out[which] = np.sqrt(far)
        h = [vert_keys[ids[k]] for k in range(size)]
        key = np.zeros(len(lo), dtype=np.uint64)
        with np.errstate(over='ignore'):
            for k in range(size):
                # each corner with the next one, the pair's order kept: a face turned over has another key
                hn = h[(k + 1) % size]
                turned = (hn << np.uint64(23)) | (hn >> np.uint64(41))
                key += (h[k] ^ turned) * np.uint64(0x94D049BB133111EB) + h[k]
            keys_out[which] = (key ^ (np.uint64(size) * np.uint64(0xD6E8FEB86659FD93))) + hide[which].astype(np.uint64)


_LOOK = 4096                # rows looked ahead for where the rows of two meshes line up again
_STEPS = 256                # mismatches stepped past at most; the rows after are worked out in full


def _runs(a, b):
    """Where the rows of `a` are rows of `b` in the same order: [(start in a, start in b, length)], `a` and `b`
    tuples of columns. Both are walked together, and a row of `b` that `a` has dropped (an element removed), a row
    that differs (an element changed in place, or a new one put where a removed one was) or a row `a` has gained (a
    new one in a place that was free) is stepped past, so the runs either side line up again: a build leaves most
    of a level as it was and in its order. Paired rows are equal, so a poor pairing costs time, never a count."""
    na, nb = len(a[0]), len(b[0])
    runs, i, j, steps = [], 0, 0, _STEPS

    def equal(j, i, m):
        eq = a[0][j:j + m] == b[0][i:i + m]
        for x, y in zip(a[1:], b[1:]):
            eq &= x[j:j + m] == y[i:i + m]
        return eq

    def ahead(x, at, y, past):
        # the least d >= 1 with row past + d of y equal to row `at` of x (0: none within _LOOK)
        stop = min(len(y[0]), past + 1 + _LOOK)
        if past + 1 >= stop:
            return 0
        seg = y[0][past + 1:stop] == x[0][at]
        for cx, cy in zip(x[1:], y[1:]):
            seg &= cy[past + 1:stop] == cx[at]
        first = int(np.argmax(seg))
        return first + 1 if seg[first] else 0

    while i < nb and j < na:
        n, step, run = min(na - j, nb - i), 64, 0
        while run < n:
            m = min(step, n - run)
            eq = equal(j + run, i + run, m)
            if eq.all():
                run, step = run + m, step * 2
            else:
                run += int(np.argmin(eq))
                break
        if run:
            runs.append((j, i, run))
            i, j = i + run, j + run
            continue
        if steps <= 0:
            break
        steps -= 1
        if i + 1 < nb and j + 1 < na and all(x[j + 1] == y[i + 1] for x, y in zip(a, b)):
            i, j = i + 1, j + 1             # changed in place
            continue
        drop, gain = ahead(a, j, b, i), ahead(b, i, a, j)
        if drop and (not gain or drop <= gain):
            i += drop
        elif gain:
            j += gain
        else:
            i, j = i + 1, j + 1
    return runs


class _Pairs:
    """Elements of one mesh paired with equal ones of another (_runs): `of` (for each element, the other mesh's
    element or -1) and `back` (the same the other way)."""

    def __init__(self, runs, n, n_other):
        self.runs = runs
        self.of = np.full(n, -1, dtype=np.int64)
        self.back = np.full(n_other, -1, dtype=np.int64)
        for j, i, k in runs:
            self.of[j:j + k] = np.arange(i, i + k)
            self.back[i:i + k] = np.arange(j, j + k)


def _corners(lens, starts, idx, through=None, width=4):
    """Each face's first `width` corners as columns of vertex indices (through `through` when given: -1 for a
    vertex it has none for), -3 past a face's last corner. Given `through`, a face with more corners gets -2 first,
    so it pairs with nothing (worked out in full)."""
    nf = len(lens)
    if nf and len(idx) == width * nf and (lens == width).all() and starts[0] == 0 and (
            np.diff(starts) == width).all():
        grid = idx.reshape(nf, width).astype(np.int64)
        if through is not None:
            grid = through[grid]
        return [grid[:, k] for k in range(width)]
    cols = []
    last = max(len(idx) - 1, 0)
    for k in range(width):
        col = idx[np.minimum(starts + k, last)].astype(np.int64) if len(idx) else np.zeros(nf, np.int64)
        if through is not None:
            col = through[col]
        col[lens <= k] = -3
        cols.append(col)
    if through is not None:
        cols[0][lens > width] = -2
    return cols


def _counts_of(counts):
    """0..k-1 for each k in `counts`, end to end."""
    total = int(counts.sum())
    return np.arange(total) - np.repeat(np.cumsum(counts) - counts, counts)


def _differ_paired(kb, ka, pairs, index_b):
    """_differ(kb, ka) for arrays whose entries `pairs` pairs one to one (paired entries have equal keys, so they
    count the same either side): only the unpaired entries are counted, and a paired entry is flagged when its key's
    count differs among them. `index_b()` gives (order, kb in that order)."""
    rb, ra = np.flatnonzero(pairs.back < 0), np.flatnonzero(pairs.of < 0)
    fb, fa = np.zeros(len(kb), dtype=bool), np.zeros(len(ka), dtype=bool)
    if not len(rb) and not len(ra):
        return fb, fa
    xb, xa = kb[rb], ka[ra]
    uniq, inverse = np.unique(np.concatenate((xb, xa)), return_inverse=True)
    inverse = np.asarray(inverse).ravel()
    size = len(uniq)
    differ = np.bincount(inverse[:len(xb)], minlength=size) != np.bincount(inverse[len(xb):], minlength=size)
    fb[rb] = differ[inverse[:len(xb)]]
    fa[ra] = differ[inverse[len(xb):]]
    keys = uniq[differ]
    if len(keys):
        order, ordered = index_b()
        left, right = np.searchsorted(ordered, keys, 'left'), np.searchsorted(ordered, keys, 'right')
        hit = order[np.repeat(left, right - left) + _counts_of(right - left)]
        hit = hit[pairs.back[hit] >= 0]
        fb[hit] = True
        fa[pairs.back[hit]] = True
    return fb, fa


class _Shape:
    """A bmesh's faces as arrays, in world space: bounds, centre, normal and radius of each, and a key that is the
    same for two faces with the same corners in the same order round (from any starting corner).

    Given `like` (the shape of the mesh a build started from, in the same matrix and tile), the vertices and faces
    this mesh has as they were there, in the same order (_runs), take that shape's numbers instead of working them out
    again (`pairs`): a build changes a few faces of a level, and working out the rest again was most of reading it."""

    def __init__(self, bm, matrix, tile, roles=None, derive=True, digest=True, like=None):
        # Through a scratch mesh outside bpy.data (edit_common.scratch_mesh): its arrays are read in one call each, where a loop over the bmesh's 20,000 faces
        # in Python took longer than the audit this replaces. Vertices and faces keep their order.
        from . import edit_common
        self.transparent = None
        with edit_common.scratch_mesh() as me:
            bm.to_mesh(me)
            nf = len(me.polygons)
            co, lens, starts, idx, hide, edges, eidx, ehide, vhide = mesh_audit.mesh_arrays(
                me, 'co', 'lens', 'starts', 'corner_verts', 'face_hide', 'edge_verts', 'corner_edges', 'edge_hide',
                'vert_hide')
            layers = {}
            for attr in me.attributes:
                if attr.domain == 'FACE' and attr.data_type == 'INT' and not attr.name.startswith('.') and nf:
                    values = np.empty(nf, dtype=np.int32)
                    attr.data.foreach_get('value', values)
                    layers[attr.name] = values
            if roles is not None:
                # (face int layer, the values that make a face see-through): water, read in one go
                name, see_through = roles
                values = np.full(nf, -1, dtype=np.int32)
                attr = me.attributes.get(name)
                if attr is not None and attr.domain == 'FACE' and attr.data_type == 'INT' and nf:
                    attr.data.foreach_get('value', values)
                self.transparent = np.isin(values, np.array(sorted(see_through), dtype=np.int32))
        self.hide = hide
        m = np.array(matrix, dtype=np.float64)
        self.m, self.tile = m, tile
        self.digest = None
        if digest:
            # what this mesh is, for keeping work done on it (counts: F9 builds again and again from the same mesh)
            digest = hashlib.blake2b(digest_size=16)
            for part in (co, lens, starts, idx, hide, m, np.array([tile], dtype=np.float64),
                         self.transparent if self.transparent is not None else np.zeros(0, bool),
                         edges, eidx, ehide, vhide, *[x for name in sorted(layers) for x in (np.frombuffer(
                             name.encode(), dtype=np.uint8), layers[name])]):
                digest.update(np.ascontiguousarray(part).tobytes())
                digest.update(b'|')
            self.digest = digest.digest()
        # the mesh as it was read, for cut (in the object's own space)
        self.mesh = dict(co=co, starts=starts, lens=lens, idx=idx, eidx=eidx, edges=edges.reshape(-1, 2),
                         ehide=ehide, vhide=vhide, fhide=hide, layers=layers)
        self._raw = (co, lens, starts, idx, hide, m, tile)
        self.pairs = None           # (vertices, faces): _Pairs with `like`, when this shape was worked out from it
        self._key_index = self._vert_key_index = self._corner_cols = self._loose = None
        if derive:
            self.derive(like)

    def derive(self, like=None):
        """The arrays the counts use (bounds, centres, normals, keys), worked out from what was read, or taken from
        `like` (a derived shape in the same matrix and tile) for what is as it was there."""
        if self._raw is None:
            return self
        co, lens, starts, idx, hide, m, tile = self._raw
        self._raw = None
        nv, nf = len(co) // 3, len(lens)
        self.count = nf
        if like is not None and (like._raw is not None or not like.count or not nf or like.tile != tile
                                 or not np.array_equal(like.m, m)):
            like = None
        if like is None:
            self.co = _world(co, m)
            self.vert_keys = _position_keys(self.co, tile)
        else:
            # vertices: the same position bits in the same order (as integers, so -0.0 and 0.0 differ)
            mine, theirs = co.view(np.int32).reshape(-1, 3), like.mesh['co'].view(np.int32).reshape(-1, 3)
            verts = _Pairs(_runs((mine[:, 0], mine[:, 1], mine[:, 2]), (theirs[:, 0], theirs[:, 1], theirs[:, 2])),
                           nv, len(theirs))
            self.co, self.vert_keys = np.empty((nv, 3)), np.empty(nv, dtype=np.uint64)
            for j, i, k in verts.runs:
                self.co[j:j + k], self.vert_keys[j:j + k] = like.co[i:i + k], like.vert_keys[i:i + k]
            rest = np.flatnonzero(verts.of < 0)
            if len(rest):
                self.co[rest] = _world(co.reshape(-1, 3)[rest], m)
                self.vert_keys[rest] = _position_keys(self.co[rest], tile)
        if not nf:
            return self
        lens, starts, idx = lens.astype(np.int64), starts.astype(np.int64), idx.astype(np.int64)
        self._lens, self._starts, self._idx = lens, starts, idx
        self.lo, self.hi = np.empty((nf, 3)), np.empty((nf, 3))
        self.centre, self.normal = np.empty((nf, 3)), np.empty((nf, 3))
        self.radius, self.flat = np.empty(nf), np.empty(nf, dtype=bool)
        self.keys = np.empty(nf, dtype=np.uint64)
        out = (self.lo, self.hi, self.centre, self.normal, self.radius, self.flat, self.keys)
        facing = -1.0 if np.linalg.det(m[:3, :3]) < 0 else 1.0
        if like is None:
            _face_parts(self.co, self.vert_keys, lens, starts, idx, hide, out, facing=facing)
            return self
        # faces: the same number of corners, the same hide, and the same vertices (paired above) in the same order
        # from the same first corner, so every number worked out for them there is theirs here
        mine = [self.mesh['lens'], hide] + _corners(lens, starts, idx, through=verts.of)
        theirs = [like.mesh['lens'], like.mesh['fhide']] + like.corner_columns()
        faces = _Pairs(_runs(mine, theirs), nf, like.count)
        for j, i, k in faces.runs:
            for here, there in zip(out, (like.lo, like.hi, like.centre, like.normal, like.radius, like.flat,
                                         like.keys)):
                here[j:j + k] = there[i:i + k]
        rest = np.flatnonzero(faces.of < 0)
        if len(rest):
            _face_parts(self.co, self.vert_keys, lens, starts, idx, hide, out, rest, facing=facing)
        self.pairs = (like, verts, faces)
        return self

    def corner_columns(self):
        """_corners of this mesh's own faces (kept: the start of every F9 build is paired with them)."""
        if self._corner_cols is None:
            a = self.mesh
            self._corner_cols = _corners(a['lens'].astype(np.int64), a['starts'].astype(np.int64),
                                         a['idx'].astype(np.int64))
        return self._corner_cols

    def loose_parts(self):
        """(the edges no face uses, a flag per vertex: on an edge), for _cut: the same for every cut of a kept start."""
        if self._loose is None:
            a = self.mesh
            used = np.zeros(len(a['edges']), dtype=bool)
            if len(a['eidx']):
                used[a['eidx']] = True
            on_edge = np.zeros(len(a['co']) // 3, dtype=bool)
            on_edge[a['edges'].ravel()] = True
            self._loose = (np.flatnonzero(~used), on_edge)
        return self._loose

    def key_index(self):
        """(order, keys in that order) of the faces' keys, for looking keys up."""
        if self._key_index is None:
            order = np.argsort(self.keys, kind='stable')
            self._key_index = (order, self.keys[order])
        return self._key_index

    def vert_key_index(self):
        if self._vert_key_index is None:
            order = np.argsort(self.vert_keys, kind='stable')
            self._vert_key_index = (order, self.vert_keys[order])
        return self._vert_key_index


def _differ(kb, ka):
    """(flags for `kb`, flags for `ka`): the entries whose key the other array holds a different number of times."""
    if not len(kb) and not len(ka):
        return np.zeros(0, bool), np.zeros(0, bool)
    _uniq, inverse = np.unique(np.concatenate((kb, ka)), return_inverse=True)
    size = int(inverse.max()) + 1
    differ = np.bincount(inverse[:len(kb)], minlength=size) != np.bincount(inverse[len(kb):], minlength=size)
    return differ[inverse[:len(kb)]], differ[inverse[len(kb):]]


def _changed(before, after):
    """(faces of `before` not in `after` the same number of times, the same for `after`, changed positions). When
    `after` was worked out from `before` (_Shape's `like`), only what it did not take from there is compared."""
    pairs = after.pairs
    if pairs is not None and pairs[0] is before and before.count and after.count:
        _like, verts, faces = pairs
        fb, fa = _differ_paired(before.keys, after.keys, faces, before.key_index)
        pb, pa = _differ_paired(before.vert_keys, after.vert_keys, verts, before.vert_key_index)
        return fb, fa, pb, pa
    empty = np.zeros(0, np.uint64)
    fb, fa = _differ(before.keys if before.count else empty, after.keys if after.count else empty)
    pb, pa = _differ(before.vert_keys, after.vert_keys)
    return fb, fa, pb, pa


def _overlaps(lo_rows, hi_rows, lo, hi):
    """Rows whose bounds meet the box `lo`..`hi`, axis by axis (a reduction along the short axis of (n, 3) arrays
    took several times as long)."""
    return ((lo_rows[:, 0] <= hi[0]) & (lo_rows[:, 1] <= hi[1]) & (lo_rows[:, 2] <= hi[2])
            & (hi_rows[:, 0] >= lo[0]) & (hi_rows[:, 1] >= lo[1]) & (hi_rows[:, 2] >= lo[2]))


def _box(parts):
    lows = [p.min(axis=0) for p in parts if len(p)]
    highs = [p.max(axis=0) for p in parts if len(p)]
    if not lows:
        return None
    return np.min(lows, axis=0), np.max(highs, axis=0)


def _sees(shape, lo, hi):
    """Faces whose hidden-test rays can pass through the box: the box's bounding sphere, grown by the face's own
    size, lies within the cone the rays stay in (or the face is inside the sphere)."""
    centre = (lo + hi) / 2
    radius = float(np.linalg.norm(hi - lo)) / 2
    c, n = shape.centre, shape.normal
    # column by column, the same additions in the same order as the row sums (a reduction along the short axis is
    # slow)
    to = [centre[k] - c[:, k] for k in range(3)]
    dist = _length(*to)
    reach = radius + shape.radius
    inside = dist <= reach
    safe = np.maximum(dist, 1e-30)
    angle = np.arccos(np.clip((to[0] * n[:, 0] + to[1] * n[:, 1] + to[2] * n[:, 2]) / safe, -1.0, 1.0))
    spread = np.arcsin(np.clip(reach / safe, 0.0, 1.0))
    return inside | (angle <= CONE + spread) | shape.flat


def _rays_meet(shape, faces, lo, hi, tile):
    """Of `faces` (indices), the ones one of whose hidden-test rays can pass through the box `lo`..`hi`: the test
    casts from points within the face's radius of its centre, along the normal and the sideways rays
    (mesh_audit.sideways), so a ray line from the centre through the box grown by that radius (and a
    margin for the probe's single-precision normals) is tested per direction. A face none of whose rays pass the box
    hits the same faces before and after an edit inside it, so its answer cannot change. Where Vector.orthogonal()
    could pick another axis than this copy of it (two components of the normal nearly equal), the face is kept."""
    if not len(faces):
        return np.zeros(0, dtype=bool)
    n, c, r = shape.normal[faces], shape.centre[faces], shape.radius[faces]
    dirs, tie = _ray_dirs(n)
    cs = (c[:, 0], c[:, 1], c[:, 2])
    span = float(np.linalg.norm(hi - lo)) + 1.0
    mid = (lo + hi) / 2
    dist = _length(cs[0] - mid[0], cs[1] - mid[1], cs[2] - mid[2])
    grow = r + 0.01 * tile + 1e-3 * (dist + span)       # the face's own size; the probe's offsets and float32 normals
    blo, bhi = [lo[k] - grow for k in range(3)], [hi[k] + grow for k in range(3)]
    inside = [(cs[k] >= blo[k]) & (cs[k] <= bhi[k]) for k in range(3)]
    meet = tie.copy()
    for d in dirs:
        near = far = None
        for k in range(3):
            with np.errstate(divide='ignore', invalid='ignore'):
                inv = 1.0 / d[k]
                t1, t2 = (blo[k] - cs[k]) * inv, (bhi[k] - cs[k]) * inv
            par = np.abs(d[k]) < 1e-12                   # along a box face's plane: inside the slab or never
            tmin = np.where(par, np.where(inside[k], -np.inf, np.inf), np.minimum(t1, t2))
            tmax = np.where(par, np.where(inside[k], np.inf, -np.inf), np.maximum(t1, t2))
            near = tmin if near is None else np.maximum(near, tmin)
            far = tmax if far is None else np.minimum(far, tmax)
        meet |= (near <= far) & (far >= 0.0)
    return meet


def _length(x, y, z):
    """np.linalg.norm of rows (x, y, z), from columns: the same additions in the same order, so the same bits."""
    return np.sqrt(x * x + y * y + z * z)


def _ray_dirs(n):
    """The hidden test's thirteen ray directions for the normals `n` (rows) as unit (x, y, z) columns (the normal and
    mesh_audit.sideways' twelve), and where Vector.orthogonal() could pick another axis than this copy of it (two
    components of the normal nearly equal): (dirs, tie). Column by column: reductions along the short axis of (n, 3)
    arrays took most of _rays_meet's time, and these are the same operations in the same order
    (tests/test_guard_region.py checks the bits)."""
    x, y, z = n[:, 0], n[:, 1], n[:, 2]
    ax_, ay_, az_ = np.abs(x), np.abs(y), np.abs(z)
    # Vector.orthogonal(): from the normal's largest component (BLI ortho_v3_v3)
    axis = np.where(ax_ >= ay_, np.where(ax_ >= az_, 0, 2), np.where(ay_ >= az_, 1, 2))
    top = np.maximum(np.maximum(ax_, ay_), az_)
    middle = np.maximum(np.minimum(ax_, ay_), np.minimum(np.maximum(ax_, ay_), az_))
    tie = (top - middle) < 1e-3
    first, second = axis == 0, axis == 1
    o = [np.where(first, -y - z, np.where(second, y, z)), np.where(first, x, np.where(second, -x - z, z)),
         np.where(first, x, np.where(second, y, -x - y))]
    size = np.maximum(_length(*o), 1e-30)
    o = [v / size for v in o]
    b = [y * o[2] - z * o[1], z * o[0] - x * o[2], x * o[1] - y * o[0]]
    turns = (o, [-v for v in o], b, [-v for v in b])
    (tc, ts), (rc, rs) = mesh_audit.TILT, mesh_audit.RING
    rd = rs * 0.7071067811865476
    dirs = ([[x, y, z]] + [[nk * tc + tk * ts for nk, tk in zip((x, y, z), t)] for t in turns]
            + [[nk * rc + tk * rs for nk, tk in zip((x, y, z), t)] for t in turns]
            + [[nk * rc + ok * (sa * rd) + bk * (sb * rd) for nk, ok, bk in zip((x, y, z), o, b)]
               for sa, sb in ((1, 1), (1, -1), (-1, 1), (-1, -1))])
    out = []
    for d in dirs:
        size = np.maximum(_length(*d), 1e-30)
        out.append([v / size for v in d])
    return out, tie


def _boxes(lo, hi, limit=48):
    """At most `limit` boxes covering the boxes `lo`..`hi` (rows): the boxes themselves, or the bounds of those whose
    centres share a cell of a grid coarsened until few enough cells are used."""
    if len(lo) <= limit:
        return lo, hi
    centre = (lo + hi) / 2
    base = centre.min(axis=0)
    cell = max(float((centre.max(axis=0) - base).max()) / 8.0, 1e-9)
    while True:
        cells = np.floor((centre - base) / cell).astype(np.int64)
        _uniq, inverse = np.unique(cells, axis=0, return_inverse=True)
        inverse = np.asarray(inverse).ravel()
        k = int(inverse.max()) + 1
        if k <= limit:
            break
        cell *= 2.0
    blo, bhi = np.full((k, 3), np.inf), np.full((k, 3), -np.inf)
    np.minimum.at(blo, inverse, lo)
    np.maximum.at(bhi, inverse, hi)
    return blo, bhi


def _rays_meet_boxes(shape, faces, blo, bhi, tile):
    """Of `faces` (indices), the ones one of whose hidden-test rays can pass through one of the boxes (rows of `blo`,
    `bhi`): _rays_meet against each box, so a long thin change (a wall run round a bend) is not taken for its whole
    bounding box. The same thirteen ray lines, grown the same way (the face's radius, the probe's offsets)."""
    if not len(faces):
        return np.zeros(0, dtype=bool)
    n, c, r = shape.normal[faces], shape.centre[faces], shape.radius[faces]
    a = np.abs(n)
    ax = np.where(a[:, 0] >= a[:, 1], np.where(a[:, 0] >= a[:, 2], 0, 2), np.where(a[:, 1] >= a[:, 2], 1, 2))
    srt = np.sort(a, axis=1)
    meet = (srt[:, 2] - srt[:, 1]) < 1e-3
    x, y, z = n[:, 0], n[:, 1], n[:, 2]
    o = np.where((ax == 0)[:, None], np.stack((-y - z, x, x), 1),
                 np.where((ax == 1)[:, None], np.stack((y, -x - z, y), 1), np.stack((z, z, -x - y), 1)))
    o /= np.maximum(np.linalg.norm(o, axis=1), 1e-30)[:, None]
    b = np.cross(n, o)
    (tc, ts), (rc, rs) = mesh_audit.TILT, mesh_audit.RING
    rd = rs * 0.7071067811865476
    dirs = ([n] + [n * tc + t * ts for t in (o, -o, b, -b)] + [n * rc + t * rs for t in (o, -o, b, -b)]
            + [n * rc + o * (sa * rd) + b * (sb * rd) for sa, sb in ((1, 1), (1, -1), (-1, 1), (-1, -1))])
    dirs = [d / np.maximum(np.linalg.norm(d, axis=1), 1e-30)[:, None] for d in dirs]
    centre_k = (blo + bhi) / 2
    span_k = np.linalg.norm(bhi - blo, axis=1) + 1.0
    for first in range(0, len(blo), 16):
        part = slice(first, first + 16)
        dist = np.linalg.norm(c[:, None, :] - centre_k[None, part, :], axis=2)
        grow = r[:, None] + 0.01 * tile + 1e-3 * (dist + span_k[None, part])
        lo3, hi3 = blo[None, part, :] - grow[:, :, None], bhi[None, part, :] + grow[:, :, None]
        cc = c[:, None, :]
        inside = (cc >= lo3) & (cc <= hi3)
        for d in dirs:
            dd = d[:, None, :]
            with np.errstate(divide='ignore', invalid='ignore'):
                inv = 1.0 / dd
                t1, t2 = (lo3 - cc) * inv, (hi3 - cc) * inv
            par = np.abs(dd) < 1e-12
            tmin = np.where(par, np.where(inside, -np.inf, np.inf), np.minimum(t1, t2))
            tmax = np.where(par, np.where(inside, np.inf, -np.inf), np.maximum(t1, t2))
            near, far = tmin.max(axis=2), tmax.min(axis=2)
            meet |= ((near <= far) & (far >= 0.0)).any(axis=1)
    return meet


def _reach(shape, near):
    """Faces whose bounds overlap the bounds of a face flagged in `near`: every face one of those could pass through."""
    out = near.copy()
    index = np.nonzero(near)[0]
    if not len(index):
        return out
    # only faces inside the near faces' joint bounds can overlap one of them
    lo, hi = shape.lo[index].min(axis=0), shape.hi[index].max(axis=0)
    pool = np.nonzero(_overlaps(shape.lo, shape.hi, lo, hi) & ~near)[0]
    if not len(pool):
        return out
    plo, phi = shape.lo[pool], shape.hi[pool]
    hit = np.zeros(len(pool), dtype=bool)
    for start in range(0, len(index), 64):
        part = index[start:start + 64]
        hit |= ((plo[None, :, :] <= shape.hi[part][:, None, :]).all(axis=2)
                & (phi[None, :, :] >= shape.lo[part][:, None, :]).all(axis=2)).any(axis=0)
    out[pool[hit]] = True
    return out


def _cut(shape, keep):
    """A bmesh of the mesh `shape` was read from, with only the faces flagged in `keep` (and every loose edge and
    vertex), in the same order: what a copy with the other faces deleted (context FACES) holds, made from the arrays
    already read instead (copying a 40,000-face level to delete nearly all of it was a good part of the guard's
    time). A face's edges and corners stay when a kept face or a loose edge uses them, as the delete leaves them."""
    import bmesh
    a = shape.mesh
    nv, ne = len(a['co']) // 3, len(a['edges'])
    faces = np.flatnonzero(keep)
    lens, starts = a['lens'][faces].astype(np.int64), a['starts'][faces].astype(np.int64)
    total = int(lens.sum())
    first = np.cumsum(lens) - lens
    corners = np.repeat(starts - first, lens) + np.arange(total)
    loose_e, on_edge = shape.loose_parts()
    keep_e = np.zeros(ne, dtype=bool)
    keep_e[a['eidx'][corners]] = True
    keep_e[loose_e] = True
    keep_v = ~on_edge
    keep_v[a['edges'][keep_e].ravel()] = True
    verts, edges = np.flatnonzero(keep_v), np.flatnonzero(keep_e)
    vmap = np.full(nv, -1, dtype=np.int64)
    vmap[verts] = np.arange(len(verts))
    emap = np.full(ne, -1, dtype=np.int64)
    emap[edges] = np.arange(len(edges))
    from . import edit_common
    sub = bmesh.new()
    with edit_common.scratch_mesh() as me:
        me.clear_geometry()
        for attr in [a.name for a in me.attributes if not a.name.startswith('.') and a.name not in ('position',)]:
            try:
                me.attributes.remove(me.attributes[attr])
            except (KeyError, RuntimeError):
                pass
        me.vertices.add(len(verts))
        me.vertices.foreach_set('co', a['co'].reshape(-1, 3)[verts].ravel())
        me.vertices.foreach_set('hide', a['vhide'][verts])
        me.edges.add(len(edges))
        me.edges.foreach_set('vertices', vmap[a['edges'][edges]].ravel().astype(np.int32))
        me.edges.foreach_set('hide', a['ehide'][edges])
        me.loops.add(total)
        me.loops.foreach_set('vertex_index', vmap[a['idx'][corners]].astype(np.int32))
        me.loops.foreach_set('edge_index', emap[a['eidx'][corners]].astype(np.int32))
        me.polygons.add(len(faces))
        me.polygons.foreach_set('loop_start', first.astype(np.int32))
        me.polygons.foreach_set('hide', a['fhide'][faces])
        for name, values in a['layers'].items():
            me.attributes.new(name, 'INT', 'FACE').data.foreach_set('value', values[faces])
        me.update()
        sub.from_mesh(me)
    return sub


def counts(before_bm, after_bm, tile, matrix, skip_of, keys, tee_distance=0.02, whole=None, roles=None,
           same_start=False):
    """({check: count} before, the same after) for the checks in `keys`, counted where the edit could have changed
    them (see the module's note), or over the whole of both meshes when that is as quick. `skip_of(bm)` gives a
    mesh's skip(face) test (water), as mesh_audit.audit takes, or None: a test reads a face layer, which belongs to
    one bmesh, so each mesh and each cut-down copy gets its own. `whole(bm, skip)` audits a whole mesh
    (mesh_audit.audit by default). Returns (before, after, 'region' | 'whole' | 'same').

    With `roles`, (the face int layer, the values that `skip_of`'s test leaves out), the see-through faces are read
    in one go and what is worked out for `before_bm` is kept (`_Kept`) for the next call with the same mesh: while
    a setting is dragged in F9 every build starts from the same mesh, and so does a held retry. The hidden test of
    the mesh after the edit then casts against that kept work too (_Kept.hidden_after): no copy of the new mesh.

    `same_start`: the caller knows `before_bm` is the mesh the last call started from (an F9 build, or a held retry
    from the restored mesh), so what was kept for it is taken after a spot check (_Kept.matches) instead of reading
    the whole mesh again to compare."""
    if whole is None:
        def whole(bm, skip):
            return mesh_audit.audit(bm, tile, matrix=matrix, skip=skip, hidden='hidden' in keys,
                                    tee_distance=tee_distance)
    memo = None
    if roles is not None and same_start and _trusted() and (
            _KEPT[0].lent is before_bm or _KEPT[0].matches(before_bm, matrix, tile, roles)):
        # (the copy borrow lent is the mesh the kept work was read from: no spot check needed)
        memo = _KEPT[0]
        before = memo.shape.derive()
    else:
        before = _Shape(before_bm, matrix, tile, roles, derive=roles is None)
        if roles is not None:
            memo = _kept_for(before)        # the same mesh as last time: its arrays are worked out already
            before = memo.shape.derive()
            # this build's snapshot, to keep for the F9 builds after it (adopt): a copy kept from an earlier build
            # of the same shape may hold another selection, UVs or colours
            memo.source = before_bm
            memo.session = _SESSION[0]
    # what the build left as it was takes the start's numbers (most of a level: reading it all again was most of
    # the check's time while a setting is dragged)
    after = _Shape(after_bm, matrix, tile, roles, digest=False, like=before)
    if not before.count or not after.count:
        b, a = whole(before_bm, skip_of(before_bm)), whole(after_bm, skip_of(after_bm))
        return {k: b[k] or 0 for k in keys}, {k: a[k] or 0 for k in keys}, 'whole'
    fb, fa, pb, pa = _changed(before, after)
    box = _box([before.lo[fb], before.hi[fb], after.lo[fa], after.hi[fa], before.co[pb], after.co[pa]])
    if box is None:
        zero = {k: 0 for k in keys}
        return zero, dict(zero), 'same'
    lo, hi = box[0] - MARGIN * tile, box[1] + MARGIN * tile
    near_b, near_a = _overlaps(before.lo, before.hi, lo, hi), _overlaps(after.lo, after.hi, lo, hi)
    keep_b, keep_a = _reach(before, near_b), _reach(after, near_a)
    view_b = view_a = None
    if 'hidden' in keys:
        # A face keeps its answer unless one of its rays meets a face the edit took away or made (or it is one): the
        # changed faces' own bounds, with the margin, are what the rays must miss (a long wall run round a bend has a
        # bounding box most of the level looks through).
        hlo = np.concatenate((before.lo[fb], after.lo[fa])) - MARGIN * tile
        hhi = np.concatenate((before.hi[fb], after.hi[fa])) + MARGIN * tile
        view_b, view_a = fb.copy(), fa.copy()
        if len(hlo):
            blo, bhi = _boxes(hlo, hhi)
            done = False
            if memo is not None:
                # The faces the edit left alone are the same faces either side: work them out once, from the new
                # mesh. A face that saw out at the start keeps seeing out along the same sightline unless the edit
                # put a face across it or took away the face it stopped at (_Kept.affected): only those are tested.
                maybe = np.flatnonzero(_sees(after, lo, hi) & ~fa & ~after.flat)
                maybe = maybe[_rays_meet(after, maybe, lo, hi, tile)]
                start = memo.start_index(after.keys[maybe])
                if not (start < 0).any() and len(np.unique(start)) == len(start):
                    memo.answer(before_bm, tile, matrix, start.tolist())
                    wlo, whi = _boxes(np.concatenate((before.lo[fb], after.lo[fa])) - 0.01 * tile,
                                      np.concatenate((before.hi[fb], after.hi[fa])) + 0.01 * tile)
                    hit = memo.affected(start, wlo, whi, fb)
                    view_a[maybe[hit]] = True
                    view_b[start[hit]] = True
                    done = True
            if not done:
                for shape, view, sure in ((before, view_b, fb), (after, view_a, fa)):
                    maybe = np.flatnonzero(_sees(shape, lo, hi) & ~sure & ~shape.flat)
                    # the cone is wide; only the ray lines matter: first against the whole change, then each face
                    maybe = maybe[_rays_meet(shape, maybe, lo, hi, tile)]
                    view[maybe[_rays_meet_boxes(shape, maybe, blo, bhi, tile)]] = True
        # a face lying on another (mesh_audit.HiddenProbe.lying) has it within its own bounds: one the edit could put
        # on it or take off it reaches into the changed box
        view_b |= near_b
        view_a |= near_a
    busiest = max(keep_b.mean(), keep_a.mean(), view_b.mean() if view_b is not None else 0.0,
                  view_a.mean() if view_a is not None else 0.0)
    if busiest > WORTH_IT:
        b, a = whole(before_bm, skip_of(before_bm)), whole(after_bm, skip_of(after_bm))
        return {k: b[k] or 0 for k in keys}, {k: a[k] or 0 for k in keys}, 'whole'
    out = []
    for bm, shape, near, keep, view in ((before_bm, before, near_b, keep_b, view_b),
                                        (after_bm, after, near_a, keep_a, view_a)):
        sub = _cut(shape, keep)
        try:
            result = mesh_audit.audit(sub, tile, matrix=matrix, skip=skip_of(sub), hidden=False,
                                      tee_distance=tee_distance)
        finally:
            sub.free()
        got = {k: result[k] or 0 for k in keys if k != 'hidden'}
        if 'crossing' in got:
            # the faces kept only as something for a near face to pass through have partners that were cut away:
            # count the near ones, whose partners are all here
            kept = np.nonzero(keep)[0]
            got['crossing'] = int(near[kept[result['offenders']['crossing']]].sum()) if len(kept) else 0
        if 'hidden' in keys:
            if memo is not None and bm is before_bm:
                got['hidden'] = memo.hidden(before_bm, tile, matrix, view)
            else:
                got['hidden'] = None
                if memo is not None and memo.can_follow(after, fa):
                    try:
                        got['hidden'] = memo.hidden_after(before_bm, tile, matrix, after, view, fb, fa)
                    except _Tie:
                        pass
                if got['hidden'] is None:
                    got['hidden'] = _hidden(bm, tile, matrix, skip_of(bm), view, shape.transparent, shape.hide)
        out.append(got)
    return out[0], out[1], 'region'


def _world_copy(bm, matrix):
    """`bm` in world space for the hidden test: a copy moved by `matrix`, or `bm` itself when there is no move (the
    copy was a good part of the test on a big level)."""
    from mathutils import Matrix
    if matrix is None or Matrix(matrix) == Matrix.Identity(4):
        work = bm
    else:
        work = bm.copy()
        mesh_audit.to_world(work, matrix)
    work.faces.ensure_lookup_table()
    work.faces.index_update()
    work.normal_update()
    return work


def _see_through(bm, skip, transparent):
    """The test for faces the hidden test leaves out: hidden ones, and the see-through ones (by index)."""
    if transparent is not None:
        flags = transparent.tolist()

        def skipping(f):
            return f.hide or flags[f.index]
        return skipping
    gone = {i for i, f in enumerate(bm.faces) if skip(f)} if skip is not None else set()

    def skipping(f):
        return f.hide or f.index in gone
    return skipping


def _hidden(bm, tile, matrix, skip, view, transparent=None, hide=None):
    """How many of the faces flagged in `view` the hidden test finds, in the whole mesh in world space. With the
    faces' `hide` flags and `transparent` flags both given (arrays by index), the probe takes them as they are."""
    work = _world_copy(bm, matrix)
    try:
        mask = None
        if transparent is not None and hide is not None and len(hide) == len(work.faces):
            mask = np.asarray(hide, dtype=bool) | transparent
        probe = mesh_audit.HiddenProbe(work, tile, _see_through(bm, skip, transparent), whole=False, skip_mask=mask)
        try:
            faces = [work.faces[i] for i in np.nonzero(view)[0].tolist()]
            lying = probe.lying(faces)
            return sum(1 for f in faces if not f.hide and (f.index in lying or probe.hidden(f)))
        finally:
            probe.free()
    finally:
        if work is not bm:
            work.free()


def _segments_meet(o, d, t, lo, hi):
    """For rays (rows of origins `o`, unit directions `d`, lengths `t`): whether each passes through one of the boxes
    `lo`..`hi` (rows) before its length runs out."""
    oo, dd = o[:, None, :], d[:, None, :]
    with np.errstate(divide='ignore', invalid='ignore'):
        inv = 1.0 / dd
        t1, t2 = (lo[None] - oo) * inv, (hi[None] - oo) * inv
    par = np.abs(dd) < 1e-12
    inside = (oo >= lo[None]) & (oo <= hi[None])
    tmin = np.where(par, np.where(inside, -np.inf, np.inf), np.minimum(t1, t2))
    tmax = np.where(par, np.where(inside, np.inf, -np.inf), np.maximum(t1, t2))
    near, far = tmin.max(axis=2), tmax.min(axis=2)
    return ((near <= far) & (far >= 0.0) & (near <= t[:, None])).any(axis=1)


class _Tie(Exception):
    """A ray of hidden_after met two faces at one spot that a single tree of the whole new mesh would have ordered
    its own way (faces lying on each other): the whole new mesh is tested instead."""


def _sample(n, count=64):
    """Up to `count` indices spread over range(n), the first and last included."""
    if n <= count:
        return range(n)
    step = (n - 1) / (count - 1)
    return sorted({int(round(i * step)) for i in range(count)})


class _Kept:
    """What counts works out for the mesh a build started from, kept while builds keep starting from it: its shape,
    a world-space copy of it with the hidden test's ray tree, and the hidden test's answer for each face asked
    about so far (the same face of the same mesh gets the same answer). The mesh after each build is tested against
    the same tree (hidden_after): the faces the build took away are passed through, the faces it made are a small
    tree of their own."""

    def __init__(self, shape):
        self.shape = shape
        self.work = None
        self.probe = None
        self.answers = {}
        self.witness = {}
        self.sight = None           # the witnesses in arrays by start face (answer)
        self.room = None            # for a ring ray witness, the ray along the normal that gave it room (answer)
        self.solid_index = None
        self.session = None         # the run of builds (new_session) that last read its mesh in full
        self.source = None          # the builder's snapshot the shape was read from, while that build runs
        self.pristine = None        # that snapshot, kept for the next build from the same mesh (F9) to put back
        self.lent = None            # the pristine copy while a build has borrowed it

    def matches(self, bm, matrix, tile, roles):
        """Whether `bm` (a mesh the caller says is the one this was kept for) has its counts, matrix, tile and a spot
        check of its vertices, faces and roles: a slip in the caller's reasoning shows here, and costs a full read."""
        a, shape = self.shape.mesh, self.shape
        co = a['co'].reshape(-1, 3)
        nv, nf, ne = len(co), len(a['lens']), len(a['edges'])
        if (len(bm.verts), len(bm.edges), len(bm.faces)) != (nv, ne, nf) or tile != shape.tile:
            return False
        if not np.array_equal(np.array(matrix, dtype=np.float64), shape.m):
            return False
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        verts, faces = bm.verts, bm.faces
        for i in _sample(nv):
            v, want = verts[i].co, co[i]
            if v.x != want[0] or v.y != want[1] or v.z != want[2] or verts[i].hide != a['vhide'][i]:
                return False
        lens, starts, idx, hide = a['lens'], a['starts'], a['idx'], a['fhide']
        layer = bm.faces.layers.int.get(roles[0]) if roles else None
        values = a['layers'].get(roles[0]) if roles else None
        if (layer is None) != (values is None):
            return False
        for i in _sample(nf):
            f, n, start = faces[i], int(lens[i]), int(starts[i])
            if len(f.verts) != n or f.hide != bool(hide[i]):
                return False
            if [v.index for v in f.verts] != idx[start:start + n].tolist():
                return False
            if layer is not None and f[layer] != values[i]:
                return False
        return True

    def _ready(self, bm, tile, matrix):
        if self.probe is None:
            # a copy of its own: `bm` is the builder's snapshot, freed when the build ends
            self.work = bm.copy()
            if matrix is not None:
                mesh_audit.to_world(self.work, matrix)
            self.work.faces.ensure_lookup_table()
            self.work.faces.index_update()
            self.work.normal_update()
            self.probe = mesh_audit.HiddenProbe(self.work, tile, _see_through(bm, None, self.shape.transparent),
                                                whole=False)
            self.solid_index = [f.index for f in self.probe.solid]

    def answer(self, bm, tile, matrix, faces):
        """Work out (once) the hidden test's answer for each start face in `faces`, and for one it finds can be seen,
        the sightline that sees out (where it starts, its direction, how far it runs, the face it stops at or -1)."""
        self._ready(bm, tile, matrix)
        work, answers, witness, probe = self.work.faces, self.answers, self.witness, self.probe
        if self.sight is None:
            # the same in arrays by start face, for affected: (origin, direction, reach, stop face: -1 none, -2 no
            # sightline yet, hidden)
            n = self.shape.count
            self.sight = (np.zeros((n, 3)), np.zeros((n, 3)), np.zeros(n), np.full(n, -2, dtype=np.int64),
                          np.zeros(n, dtype=bool))
            # a ring ray sees out only from a point with room above it: the ray along the normal there, up to where
            # it stopped (origin, direction, reach; reach -1 where there is none)
            self.room = (np.zeros((n, 3)), np.zeros((n, 3)), np.full(n, -1.0))
        origins, dirs, reach, stops, hidden = self.sight
        todo = [i for i in dict.fromkeys(faces) if i not in answers]
        lying = probe.lying([work[i] for i in todo]) if todo else set()
        for i in todo:
            f = work[i]
            if i in lying and not f.hide:
                answers[i] = hidden[i] = True           # lying on another face: no sightline to keep
                continue
            seen = []
            answers[i] = hidden[i] = (not f.hide) and probe.hidden(f, seen)
            if seen and seen[0] is not None:
                origin, d, hit, face = seen[0]
                w = witness[i] = (tuple(origin), tuple(d), math.inf if hit is None else (hit - origin).dot(d),
                                  -1 if face is None else face.index)
                origins[i], dirs[i], reach[i], stops[i] = w
                if len(seen) > 1:
                    origin, d, hit, _face = seen[1]
                    self.room[0][i], self.room[1][i], self.room[2][i] = origin, d, (hit - origin).dot(d)

    def hidden(self, bm, tile, matrix, view):
        faces = np.nonzero(view)[0].tolist()
        self.answer(bm, tile, matrix, faces)
        answers = self.answers
        return sum(1 for i in faces if answers[i])

    def affected(self, faces, lo, hi, gone):
        """For start faces `faces` (answered): True where the answer may differ after an edit that changed what lies
        in the boxes `lo`..`hi` and took away the faces flagged in `gone`: a hidden face, or a face whose sightline
        out stopped at a face taken away or passes through one of the boxes before it stops. A ring ray sees out only
        with room above its point (mesh_audit.ROOM): a face put across the ray along the normal there, below where
        it stopped, may take that room away (a face taken away from there only gives more)."""
        out = np.ones(len(faces), dtype=bool)
        if self.sight is None or not len(faces):
            return out
        origins, dirs, reach, stops, hidden = self.sight
        stop = stops[faces]
        # faces seen to see out (a sightline kept, not hidden) whose sightline did not stop at a face taken away
        rows = np.flatnonzero((stop >= -1) & ~hidden[faces] & ~((stop >= 0) & gone[np.maximum(stop, 0)]))
        if not len(rows):
            return out
        at = faces[rows]
        meets = _segments_meet(origins[at], dirs[at], reach[at], lo, hi)
        ring = np.flatnonzero(self.room[2][at] >= 0.0)
        if len(ring):
            o, d, t = (part[at[ring]] for part in self.room)
            meets[ring] |= _segments_meet(o, d, t, lo, hi)
        out[rows] = meets
        return out

    def start_index(self, keys):
        """The kept mesh's face for each key (a face the edit left as it was), -1 where it has none."""
        order, ordered = self.shape.key_index()
        if not len(ordered):
            return np.full(len(keys), -1, dtype=np.int64)
        pos = np.minimum(np.searchsorted(ordered, keys), len(ordered) - 1)
        return np.where(ordered[pos] == keys, order[pos], -1)

    def can_follow(self, after, fa):
        """Whether hidden_after can test `after` from this mesh's tree: the faces the edit did not change must be
        see-through (water) or not as they were, since the tree holds the solid faces of the start."""
        if self.shape.transparent is None or after.transparent is None:
            return False
        if not self.shape.transparent.any() and not after.transparent.any():
            return True
        same = np.flatnonzero(~fa)
        start = self.start_index(after.keys[same])
        if (start < 0).any():
            return False
        return bool(np.array_equal(self.shape.transparent[start], after.transparent[same]))

    def hidden_after(self, bm, tile, matrix, after, view, gone, made):
        """How many faces flagged in `view` (of the mesh after the edit, `after`) the hidden test finds there, as
        _hidden would on the whole new mesh: rays are cast in the start mesh's tree, past the faces flagged in `gone`
        (start faces the edit took away or changed), and in a small tree of the faces flagged in `made` (the faces it
        made or changed, copied from the new mesh's own vertices and moved into world space the way the whole copy
        was), the nearer hit standing. A face the edit left alone is its copy in the start mesh (the same vertices),
        and skips itself there."""
        import bmesh
        self._ready(bm, tile, matrix)
        tree, solid = self.probe.tree, self.solid_index
        gone_set = set(np.flatnonzero(gone).tolist())
        local = after.mesh['co'].reshape(-1, 3)
        starts, lens, idx = after._starts, after._lens, after._idx
        hide = np.asarray(after.hide, dtype=bool)
        new_of = np.flatnonzero(made).tolist()
        small = new_probe = None
        new_solid = []
        if new_of:
            small = bmesh.new()
            for i in new_of:
                s, n = int(starts[i]), int(lens[i])
                small.faces.new([small.verts.new(local[j].tolist()) for j in idx[s:s + n].tolist()])
            if matrix is not None:
                mesh_audit.to_world(small, matrix)
            small.faces.ensure_lookup_table()
            small.faces.index_update()
            small.normal_update()
            mask = hide[new_of] | after.transparent[new_of]
            if not mask.all():
                new_probe = mesh_audit.HiddenProbe(small, tile, whole=False, skip_mask=mask)
                new_solid = [f.index for f in new_probe.solid]
        new_tree = new_probe.tree if new_probe is not None else None
        eps = 0.003 * tile
        step = 1e-5 * tile
        tie = step                  # hits closer than this are one spot to a tree (float32 noise)
        reach = 0.25 * eps
        room = mesh_audit.ROOM * tile
        faces = np.flatnonzero(view & ~hide).tolist()
        unchanged = [i for i in faces if not made[i]]
        own_start = dict(zip(unchanged, self.start_index(after.keys[unchanged]).tolist())) if unchanged else {}
        position = {i: k for k, i in enumerate(new_of)}

        def next_start(p, d, own):
            """(hit, normal, is self) nearest beyond p in the start tree, passing the faces the edit took away."""
            if tree is None:
                return None
            start = p
            for _ in range(64):
                hit, nor, index, _dist = tree.ray_cast(start, d, 1e6)
                if hit is None:
                    return None
                face = solid[index]
                if face not in gone_set:
                    # another face lying flat on this one right here: which of the two a tree gives first depends
                    # on the order the faces are in, which the start mesh and the new one do not share. It matters
                    # when one of them is the face itself, or they face opposite ways (the ray stops either way)
                    for _c, nn, k, _d in tree.find_nearest_range(hit, step):
                        other = solid[k]
                        if other != face and other not in gone_set and abs(nn.dot(nor)) > 0.99 and (
                                face == own or other == own or nn.dot(nor) < 0):
                            raise _Tie
                    return hit, nor, face == own
                # a face the edit took away: pass it, unless a face still there lies on it right there (which one
                # a tree would have hit first is not known unless they all lie flat on it, the same way round)
                there = [(c, nn, solid[k]) for c, nn, k, _d in tree.find_nearest_range(hit, step)
                         if solid[k] not in gone_set]
                if there:
                    first = there[0][1]
                    if any(abs(nn.dot(nor)) <= 0.99 or nn.dot(first) < 0 or other == own for _c, nn, other in there):
                        raise _Tie
                    return there[0][0], there[0][1], False
                start = hit + d * step
            return None

        def next_new(p, d, own_new):
            if new_tree is None:
                return None
            hit, nor, index, _dist = new_tree.ray_cast(p, d, 1e6)
            if hit is None:
                return None
            face = new_solid[index]
            for _c, nn, k, _d in new_tree.find_nearest_range(hit, step):
                other = new_solid[k]
                if other != face and abs(nn.dot(nor)) > 0.99 and (
                        face == own_new or other == own_new or nn.dot(nor) < 0):
                    raise _Tie
            return hit, nor, face == own_new

        def first_hit(origin, d, own, own_new):
            """(hit, normal) where the ray from origin stops in the new mesh, as HiddenProbe's loop finds it in one
            tree: the nearest hit, passed (a step on) while it is the face itself, at most four times. Two faces hit
            at the same spot whose order would change the answer (one of them the face itself, or facing opposite
            ways) raise _Tie: the caller tests the whole new mesh instead."""
            p, selfs = origin, 0
            while True:
                one, two = next_start(p, d, own), next_new(p, d, own_new)
                if one is None and two is None:
                    return None
                if one is None or two is None:
                    best = one or two
                else:
                    t1, t2 = (one[0] - origin).dot(d), (two[0] - origin).dot(d)
                    if abs(t1 - t2) <= tie and (one[2] or two[2] or one[1].dot(two[1]) < 0.99):
                        raise _Tie          # which face one tree of the whole new mesh would give is not known
                    best = one if t1 <= t2 else two
                if not best[2]:
                    return best[0], best[1]
                selfs += 1
                if selfs >= 4:                      # as HiddenProbe: the fourth hit on itself stands
                    return best[0], best[1]
                p = best[0] + d * step

        def lying_on(point, n, own, own_new):
            if tree is not None:
                for _co, normal, index, _dist in tree.find_nearest_range(point, reach):
                    face = solid[index]
                    if face != own and face not in gone_set and abs(normal.dot(n)) > 0.99:
                        return True
            if new_tree is not None:
                for _co, normal, index, _dist in new_tree.find_nearest_range(point, reach):
                    if new_solid[index] != own_new and abs(normal.dot(n)) > 0.99:
                        return True
            return False

        def covered(point, n, own, own_new):
            # as HiddenProbe.hidden: lying on another face, or every ray out blocked (the low ring only with room
            # above the point)
            if lying_on(point, n, own, own_new):
                return True

            def blocked(d):
                hit = first_hit(point - n * eps, d, own, own_new)
                if hit is None:
                    return False
                return (hit[0] - point).dot(n) < 2 * eps or hit[1].dot(d) > 0.001
            hit = first_hit(point - n * eps, n, own, own_new)
            if hit is None:
                return False
            up = (hit[0] - point).dot(n)
            if not (up < 2 * eps or hit[1].dot(n) > 0.001):
                return False
            rays = mesh_audit.sideways(n)
            return all(blocked(d) for d in (rays if up >= room else rays[mesh_audit.LOW:]))

        count = 0
        work = self.work.faces
        try:
            mine = {}
            for i in faces:
                own, own_new = own_start.get(i, -1), position.get(i, -1)
                if own_new >= 0:
                    mine[i] = (small.faces[own_new], own, own_new)
                elif own >= 0:
                    mine[i] = (work[own], own, own_new)
                else:                       # cannot happen: a face not made is one the start mesh has
                    raise RuntimeError('guard: a face of the new mesh is neither kept nor made')
            # lying on another face of the new mesh: the start's faces the edit left (not its own copy), or a new one
            ask = [i for i in faces if (new_probe is not None and new_probe.is_solid(mine[i][0]) if mine[i][2] >= 0
                                        else self.probe.is_solid(mine[i][0]))]
            lying = mesh_audit.lies_on(
                [mine[i][0] for i in ask],
                [(self.probe, lambda k, g: g.index in gone_set or g.index == mine[ask[k]][1]),
                 (new_probe, lambda k, g: g.index == mine[ask[k]][2])], tile)
            lying = {i for i, on in zip(ask, lying.tolist()) if on}
            for i in faces:
                f, own, own_new = mine[i]
                if i in lying:
                    count += 1
                    continue
                n = f.normal
                if n.length < 0.5:
                    continue
                centre = f.calc_center_median()
                if covered(centre, n, own, own_new) and all(covered(centre.lerp(v.co, 0.7), n, own, own_new)
                                                            for v in f.verts):
                    count += 1
        finally:
            if new_probe is not None:
                new_probe.free()
            if small is not None:
                small.free()
        return count

    def free(self):
        if self.probe is not None:
            self.probe.free()
        if self.work is not None:
            self.work.free()
        if self.pristine is not None:
            self.pristine.free()
        self.probe = self.work = self.pristine = self.source = self.lent = None


_KEPT = []                  # at most one: the mesh the last guarded build started from


def _kept_for(shape):
    """The kept work for the mesh `shape` was read from: what was kept for it before, or a fresh start."""
    if _KEPT and _KEPT[0].shape.digest == shape.digest:
        return _KEPT[0]
    clear()
    _KEPT.append(_Kept(shape))
    return _KEPT[0]


_SESSION = [0]


def new_session():
    """A build that does not start from the mesh the last one started from (not F9, not a held retry): what is kept
    is taken on a spot check again only after a build of this run has read its mesh in full and matched it."""
    _SESSION[0] += 1


def _trusted():
    return _KEPT and _KEPT[0].session == _SESSION[0]


def borrow(bm, matrix, tile, roles):
    """(the kept work, a copy of `bm` as it is now) kept from an earlier build that started from this same mesh (an F9
    build starts from the mesh Blender's undo put back): the caller's snapshot to put back on a refusal, without
    copying the level again; (None, None) when nothing is kept for it (a spot check, _Kept.matches, decides). The
    copy is the caller's until give_back, so nothing done meanwhile (another build's check) can free it."""
    if _trusted() and _KEPT[0].pristine is not None and _KEPT[0].matches(bm, matrix, tile, roles):
        memo = _KEPT[0]
        snap, memo.pristine = memo.pristine, None
        memo.lent = snap
        return memo, snap
    return None, None


def give_back(memo, snap):
    """Return a copy borrowed from `memo` (borrow): kept again while that work is kept, else freed."""
    if memo.lent is snap:
        memo.lent = None
    if _KEPT and _KEPT[0] is memo and memo.pristine is None:
        memo.pristine = snap
    else:
        snap.free()


def adopt(snap):
    """Keep the builder's snapshot `snap` (which it would free) when the kept work was read from it, in place of any
    copy kept before: the next build from the same mesh (F9, a held retry) borrows it as its own snapshot. True when
    kept."""
    if _KEPT and _KEPT[0].source is snap:
        memo = _KEPT[0]
        if memo.pristine is not None:
            memo.pristine.free()
        memo.pristine, memo.source = snap, None
        return True
    return False


def clear():
    """Let go of what was kept (a copy of a level can be tens of megabytes)."""
    while _KEPT:
        _KEPT.pop().free()
