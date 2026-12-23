# SPDX-License-Identifier: GPL-3.0-or-later
"""Pole-free quad caps for open boundary loops (a Coons-patch grid fill)."""
from collections import defaultdict
import bmesh
from mathutils import Vector


# ---------------------------------------------------------------------------
# Pole-free quad caps (Coons-patch grid fill)
# ---------------------------------------------------------------------------

def boundary_loops(bm, only_edges=None):
    """Closed loops of boundary edges, as ordered vertex lists."""
    bedges = [e for e in bm.edges if e.is_boundary and (only_edges is None or e in only_edges)]
    at = defaultdict(list)
    for e in bedges:
        for v in e.verts:
            at[v].append(e)
    used, loops = set(), []
    for e0 in bedges:
        if e0 in used:
            continue
        start, cur, e = e0.verts[0], e0.verts[1], e0
        loop, ok = [start], True
        used.add(e0)
        while cur is not start:
            loop.append(cur)
            nxt = [x for x in at[cur] if x not in used]
            if len(nxt) != 1:   # dead end, or a vertex where two holes touch
                ok = False
                break
            e = nxt[0]
            used.add(e)
            cur = e.other_vert(cur)
        if ok and cur is start and len(loop) >= 3:
            loops.append(loop)
    return loops


def _loop_normal(loop):
    n = Vector()
    for i, v in enumerate(loop):
        a, b = v.co, loop[(i + 1) % len(loop)].co
        n.x += (a.y - b.y) * (a.z + b.z)
        n.y += (a.z - b.z) * (a.x + b.x)
        n.z += (a.x - b.x) * (a.y + b.y)
    return n.normalized() if n.length > 1e-12 else n


def loops_for_capping(bm, only_edges, matrix, max_verts, horizontal_only=True):
    out = []
    rot = matrix.to_3x3()
    for loop in boundary_loops(bm, only_edges):
        if len(loop) > max_verts:
            continue
        if horizontal_only and only_edges is None:
            n = rot @ _loop_normal(loop)
            if n.length < 1e-9 or abs(n.normalized().z) < 0.95:
                continue
        out.append(loop)
    return out


def cap_boundary_loops(bm, loops, up_only_matrix=None, made=None):
    """Fill each loop with a quad grid (no centre pole). Even loops only; returns (capped, skipped).

    up_only_matrix: when given, caps that would face down in world space (the hidden underside of
    something standing on the ground) are removed again - hidden faces are a QA failure.
    made: a list to append (loop, faces) to for each cap kept, so a caller can check them."""
    capped = skipped = 0
    for L in loops:
        N = len(L)
        if N == 3:
            try:
                f = bm.faces.new(L)
                _orient_cap(bm, [f], L)
                if _drop_if_down(bm, [f], up_only_matrix):
                    continue
                capped += 1
                if made is not None:
                    made.append((L, [f]))
            except ValueError:
                skipped += 1
            continue
        if N % 2 or N < 4:
            skipped += 1
            continue
        a = max(1, int(round(N / 4.0)))
        b = N // 2 - a
        if b < 1:
            a, b = N // 2 - 1, 1
        # put the grid corners on the sharpest turns
        turn = []
        for i in range(N):
            p, c, nx = L[i - 1].co, L[i].co, L[(i + 1) % N].co
            d1, d2 = c - p, nx - c
            turn.append(d1.angle(d2, 0.0) if d1.length > 1e-9 and d2.length > 1e-9 else 0.0)
        k = max(range(N), key=lambda s: turn[s] + turn[(s + a) % N] + turn[(s + a + b) % N]
                + turn[(s + 2 * a + b) % N])
        G = [[None] * (b + 1) for _ in range(a + 1)]
        for i in range(a + 1):
            G[i][0] = L[(k + i) % N]
            G[i][b] = L[(k + 2 * a + b - i) % N]
        for j in range(b + 1):
            G[a][j] = L[(k + a + j) % N]
            G[0][j] = L[(k + N - j) % N]
        c00, ca0, c0b, cab = G[0][0].co, G[a][0].co, G[0][b].co, G[a][b].co
        for i in range(1, a):
            for j in range(1, b):
                u, v = i / a, j / b
                p = ((1 - v) * G[i][0].co + v * G[i][b].co + (1 - u) * G[0][j].co + u * G[a][j].co
                     - ((1 - u) * (1 - v) * c00 + u * (1 - v) * ca0 + (1 - u) * v * c0b + u * v * cab))
                G[i][j] = bm.verts.new(p)
        new = []
        for i in range(a):
            for j in range(b):
                try:
                    new.append(bm.faces.new((G[i][j], G[i + 1][j], G[i + 1][j + 1], G[i][j + 1])))
                except ValueError:
                    pass
        if new:
            _orient_cap(bm, new, L)
            if _drop_if_down(bm, new, up_only_matrix):
                continue
            capped += 1
            if made is not None:
                made.append((L, new))
        else:
            skipped += 1
    return capped, skipped


def _drop_if_down(bm, faces, matrix):
    if matrix is None:
        return False
    n = Vector()
    for f in faces:
        f.normal_update()
        n += f.normal * f.calc_area()
    if (matrix.to_3x3() @ n).z < 0.0:
        bmesh.ops.delete(bm, geom=list(faces), context='FACES')
        return True
    return False


def _orient_cap(bm, new_faces, loop):
    """Match the cap's winding to the faces around the hole."""
    v0, v1 = loop[0], loop[1]
    edge = next((e for e in v0.link_edges if e.other_vert(v0) is v1), None)
    if edge is None:
        return
    newset = set(new_faces)
    old = next((f for f in edge.link_faces if f not in newset), None)
    cap = next((f for f in edge.link_faces if f in newset), None)
    if old is None or cap is None:
        return

    def direction(face):
        for l in face.loops:
            if l.edge is edge:
                return l.vert is v0
        return None
    if direction(old) == direction(cap):
        bmesh.ops.reverse_faces(bm, faces=list(new_faces))
