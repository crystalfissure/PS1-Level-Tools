# SPDX-License-Identifier: GPL-3.0-or-later
"""Stitch Edges: fill the gap between two edge runs with one strip of faces, the PS1 way.

Select two open runs, two closed loops, or one run folded into a V. Different shapes and vertex counts are supported when a clean strip fits:

- quads where the two runs agree, triangles where one has more vertices than the other. **Follow Spacing** puts a
  triangle where one run's vertices bunch up (paired by distance along each run); **Spread Evenly** spaces them
  evenly by count along the strip. Never one big fan, never an n-gon;
- **Rows** adds rows between the runs; each extra row has as many vertices as the longer run, so every triangle that
  changes the count sits in the one row next to the run with fewer vertices;
- closed loops are turned to run the same way and started where they line up best (**Turn** shifts the start);
- the new faces face the same way as the faces already on the runs, take their surface role and Tint, and only
  edges with room for one more face are used, so nothing gets a third face and no vertex is left on an edge.

The welds made by hand between a bent plaza edge and a bridge end are this. Blender's Bridge Edge Loops wants
equal counts; Grid Fill wants one closed loop; this can join runs with different counts.

The complete strip is checked before keeping the edit. New crossings, T-junctions, hidden or degenerate faces
are refused without changing the mesh. This conservative check includes visible water/transparent faces in the
same mesh, unlike Check Level Mesh's water exemptions. Keep those surfaces separate when an intentional
water contact is needed."""
import math

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty
from mathutils import Vector

from . import edit_common as E


# ---------------------------------------------------------------------------
# Pairing (pure: points in, faces as (run, index) corners out)
# ---------------------------------------------------------------------------

def params(points, closed=False):
    """Distance along a run, 0 to 1, one per point (a closed run also gets its closing segment: n + 1 values)."""
    pts = list(points) + ([points[0]] if closed else [])
    acc = [0.0]
    for a, b in zip(pts, pts[1:]):
        acc.append(acc[-1] + (b - a).length)
    total = acc[-1] or 1.0
    return [x / total for x in acc]


def pair(pa, pb, spread='LENGTH'):
    """Faces between two runs from their parameters (each 0 .. 1, n + 1 and m + 1 values, start to end). Corners are
    ('a', i) / ('b', j); a face goes a_i, a_i+1, b_j+1, b_j (a triangle drops one). Quads where the runs agree;
    the count difference in triangles, where the spacing calls for them ('LENGTH') or evenly by count ('EVEN')."""
    n, m = len(pa) - 1, len(pb) - 1
    faces = []
    if spread == 'EVEN':
        long_a = n >= m
        big, small = (n, m) if long_a else (m, n)
        k_small = 0
        for k in range(big):
            step = (k + 1) * small // big > k * small // big if big else False
            if long_a:
                i, j = k, k_small
                faces.append((('a', i), ('a', i + 1), ('b', j + 1), ('b', j)) if step else
                             (('a', i), ('a', i + 1), ('b', j)))
            else:
                i, j = k_small, k
                faces.append((('a', i), ('a', i + 1), ('b', j + 1), ('b', j)) if step else
                             (('a', i), ('b', j + 1), ('b', j)))
            if step:
                k_small += 1
        return faces
    i = j = 0
    while i < n or j < m:
        if i < n and j < m:
            # advance both (a quad) unless advancing one alone keeps the two runs clearly closer in step
            quad = abs(pa[i + 1] - pb[j + 1])
            ta = abs(pa[i + 1] - pb[j])
            tb = abs(pa[i] - pb[j + 1])
            if quad <= min(ta, tb) * 1.5:
                faces.append((('a', i), ('a', i + 1), ('b', j + 1), ('b', j)))
                i, j = i + 1, j + 1
            elif ta < tb:
                faces.append((('a', i), ('a', i + 1), ('b', j)))
                i += 1
            else:
                faces.append((('a', i), ('b', j + 1), ('b', j)))
                j += 1
        elif i < n:
            faces.append((('a', i), ('a', i + 1), ('b', j)))
            i += 1
        else:
            faces.append((('a', i), ('b', j + 1), ('b', j)))
            j += 1
    return faces


def sample(points, ps, s):
    """The point at parameter s along a run whose parameters are `ps` (points already closed if need be)."""
    for k in range(len(points) - 1):
        if s <= ps[k + 1] or k == len(points) - 2:
            seg = ps[k + 1] - ps[k]
            f = 0.0 if seg <= 1e-12 else min(max((s - ps[k]) / seg, 0.0), 1.0)
            return points[k].lerp(points[k + 1], f)
    return points[-1].copy()


def sample_many(points, ps, ss):
    """`sample` at each of the non-decreasing parameters `ss`, in one walk along the run (the same points: each
    parameter finds the same segment `sample` would, starting from where the last one did)."""
    out = []
    k, last = 0, len(points) - 2
    for s in ss:
        while k < last and s > ps[k + 1]:
            k += 1
        seg = ps[k + 1] - ps[k]
        f = 0.0 if seg <= 1e-12 else min(max((s - ps[k]) / seg, 0.0), 1.0)
        out.append(points[k].lerp(points[k + 1], f))
    return out


def _newell(points):
    n = Vector()
    for a, b in zip(points, points[1:] + points[:1]):
        n.x += (a.y - b.y) * (a.z + b.z)
        n.y += (a.z - b.z) * (a.x + b.x)
        n.z += (a.x - b.x) * (a.y + b.y)
    return n


def align_loops(WA, WB, turn=0):
    """The order of B's indices that runs B the same way round as A and starts it where the two line up best
    (least summed distance between A's vertices and B at the same share of the way round), plus `turn`."""
    m = len(WB)
    order = list(range(m))
    axis = _newell(WA)
    if axis.length > 1e-12 and _newell(WB).dot(axis) < 0:
        order.reverse()
    pa = params(WA, closed=True)
    best = None
    for shift in range(m):
        cand = order[shift:] + order[:shift]
        pts = [WB[k] for k in cand]
        pb = params(pts, closed=True)
        closed_pts = pts + [pts[0]]
        cost = sum((a - b).length for a, b in zip(WA, sample_many(closed_pts, pb, pa[:len(WA)])))
        if best is None or cost < best[0] - 1e-9:
            best = (cost, cand)
    cand = best[1]
    turn %= m
    return cand[turn:] + cand[:turn]


def fold(W):
    """A single open run folded into a V: the index of its sharpest turn (None when it is nearly straight)."""
    best, at = 0.0, None
    for k in range(1, len(W) - 1):
        a, b = W[k] - W[k - 1], W[k + 1] - W[k]
        if a.length < 1e-12 or b.length < 1e-12:
            continue
        turn = a.angle(b)
        if turn > best:
            best, at = turn, k
    return at if best > math.radians(60.0) else None


# ---------------------------------------------------------------------------
# The operator
# ---------------------------------------------------------------------------

def _corner_data(bm, verts):
    """Each vertex's colour values from a face corner it already has (to carry Tint across the stitch)."""
    layers = list(bm.loops.layers.float_color.values()) + list(bm.loops.layers.color.values())
    out = {}
    for v in verts:
        loop = next(iter(v.link_loops), None)
        if loop is not None:
            out[v] = {layer: tuple(loop[layer]) for layer in layers}
    return out


def build(paint, ob, bm, A, B, closed=False, shared_start=False, spread='LENGTH', rows=0, flip=False):
    """Stitch run A to run B (lists of BMVerts, already ordered to run the same way; closed loops already aligned).
    Returns the faces made."""
    M = ob.matrix_world
    inv = M.inverted_safe()
    WA, WB = [M @ v.co for v in A], [M @ v.co for v in B]
    a_long = len(A) >= len(B)
    old = set(f for v in A + B for f in v.link_faces)
    colours = _corner_data(bm, A + B)
    # rows of vertices from A to B; the extra rows have the longer run's count and are spaced along it
    L, Wl, S, Ws = (A, WA, B, WB) if a_long else (B, WB, A, WA)
    lp = params(Wl, closed)
    sp = params(Ws, closed)
    s_closed = Ws + ([Ws[0]] if closed else [])
    partner = [sample(s_closed, sp, lp[k]) for k in range(len(L))]
    extra = []
    for r in range(1, rows + 1):
        f = r / (rows + 1)                                       # 0 at the longer run, 1 at the shorter
        # a V's runs start on the same vertex: every row starts there too
        extra.append([L[0] if (shared_start and k == 0) else bm.verts.new(inv @ Wl[k].lerp(partner[k], f))
                      for k in range(len(L))])
    for row in extra:                                            # Tint carried from the longer run's vertices
        for v, src in zip(row, L):
            if src in colours:
                colours[v] = colours[src]
    chain = [L] + extra + [S]                                    # from the longer run to the shorter
    if not a_long:
        chain.reverse()                                          # from A to B
    made = []
    example = next((f for v in A for f in v.link_faces), None) or next((f for v in B for f in v.link_faces), None)
    role = paint.role_of(example) if example is not None else None
    for X, Y in zip(chain, chain[1:]):
        WX, WY = [M @ v.co for v in X], [M @ v.co for v in Y]
        px, py = params(WX, closed), params(WY, closed)
        if len(X) == len(Y):
            pattern = [(('a', i), ('a', i + 1), ('b', i + 1), ('b', i)) for i in range(len(px) - 1)]
        else:
            pattern = pair(px, py, spread)
        for corners in pattern:
            vs = [(X if run == 'a' else Y)[k % len(X if run == 'a' else Y)] for run, k in corners]
            face = paint.face(vs, role, example, 1.0)
            if face is None:
                continue
            # tiles by the way it faces: top-down for a floor, side-on for an upright face (between two wall panels,
            # a pit's sides), which a top-down map gave no area: one smeared row of texels
            face.normal_update()
            paint.project_uvs(face)
            for loop in face.loops:
                for layer, value in colours.get(loop.vert, {}).items():
                    loop[layer] = value
            made.append(face)
    # Face the way the faces already on the runs face: an edge shared with one of them must run the other way
    # round in the new face (Blender: the edge is contiguous). Votes over every such edge; with no neighbours,
    # face up (in world space, so a mirrored object is right too).
    run_edges = set()
    for X in (A, B):
        n = len(X)
        for k in range(n if closed else n - 1):
            e = bm.edges.get((X[k], X[(k + 1) % n]))
            if e is not None:
                run_edges.add(e)
    new = set(made)
    agree = disagree = 0
    for e in run_edges:
        if len(e.link_faces) == 2 and sum(f in new for f in e.link_faces) == 1 and any(f in old for f in e.link_faces):
            if e.is_contiguous:
                agree += 1
            else:
                disagree += 1
    votes = agree - disagree
    conflict = bool(agree and disagree)        # the faces on the two sides face opposite ways: follow the majority
    if votes < 0 or (votes == 0 and _faces_down(made, M)):
        for f in made:
            f.normal_flip()
    if flip:
        for f in made:
            f.normal_flip()
    return made, conflict


def _strip_faults(bm, matrix, tile):
    """World-space contact identities before/after adding a strip, without touching edit data.

    Stitch only appends geometry, so original element indices remain comparable. A fault
    elsewhere is not a reason to reject the edit; a new contact at an already faulty
    vertex is, which is why T-junction and crossing pairs are compared rather than counts.
    """
    from . import mesh_audit
    probe = bm.copy()
    try:
        mesh_audit.to_world(probe, matrix)      # facing as shown, for the hidden test
        for seq in (probe.verts, probe.edges, probe.faces):
            seq.ensure_lookup_table()
            seq.index_update()
        probe.normal_update()
        return {
            'crossing faces': set(mesh_audit.crossing_faces(probe, tile, pairs=True)),
            'T-junctions': set(mesh_audit.t_junctions(probe, tile)),
            'hidden faces': {i for i in mesh_audit.hidden_faces(probe, tile, lambda f: f.hide)
                             if not probe.faces[i].hide},
            'degenerate faces': {f.index for f in probe.faces if not f.hide
                                 and f.calc_area() < 1e-9 * tile * tile},
        }
    finally:
        probe.free()


def _faces_down(faces, M):
    nm = E.normal_matrix(M)
    total = Vector()
    for f in faces:
        total += (nm @ f.normal) * f.calc_area()
    return total.z < -1e-9


def _filled_corner(prev, tip, nxt):
    """Both arms bound the same planar face at a convex corner."""
    arms = {prev, nxt}
    tolerance = max((prev.co - tip.co).length, (nxt.co - tip.co).length) * 1e-6
    for loop in tip.link_loops:
        if loop.is_convex and {loop.link_loop_prev.vert, loop.link_loop_next.vert} == arms:
            face = loop.face
            if all(abs((v.co - tip.co).dot(face.normal)) <= tolerance for v in face.verts):
                return True
    return False


def _runs(bm, M, turn):
    """(A, B, closed) from the selection, ordered to stitch; raises E.Refuse with the reason."""
    try:
        chains = E.selected_chains(bm, M)
    except ValueError as exc:
        raise E.Refuse(str(exc)) from exc
    chains = [c for c in chains if len(c[0]) >= 2]
    if len(chains) == 1 and not chains[0][1]:
        verts = list(chains[0][0])
        W = [M @ v.co for v in verts]
        k = fold(W)
        if k is None:
            raise E.Refuse('Select two edge runs (or two loops) to stitch together; one run is stitched only when '
                           'it folds back on itself in a V')
        if _filled_corner(verts[k - 1], verts[k], verts[k + 1]):
            raise E.Refuse('The inside of this V already has a face. Select the edges on either side of an open gap.')
        return list(reversed(verts[:k + 1])), verts[k:], False, True
    if len(chains) != 2:
        raise E.Refuse(f'Select two edge runs or two loops to stitch (Edge Select, 2); this selection has {len(chains)}')
    (A, ca, _fa), (B, cb, _fb) = chains
    A, B = list(A), list(B)
    if ca != cb:
        raise E.Refuse('Select two open runs or two closed loops, not one of each')
    if set(A) & set(B):
        raise E.Refuse('The two runs share a vertex: select them as one run folded into a V, or as two runs apart')
    WA, WB = [M @ v.co for v in A], [M @ v.co for v in B]
    if ca:
        order = align_loops(WA, WB, turn)
        return A, [B[k] for k in order], True, False
    if (WA[0] - WB[0]).length + (WA[-1] - WB[-1]).length > (WA[0] - WB[-1]).length + (WA[-1] - WB[0]).length:
        B.reverse()
    return A, B, False, False


SEAM_CUT = .02      # tiles: the T-junction distance; a cut on each side nearer than this is shared
# tiles: borders this near count as one (import and snapping noise). A strip between them would be a sliver that
# leaves every T-junction where it was, or be refused as hidden faces.
SEAM_SAME = .02


def _seam_keys(A, B, matrix, tile):
    """Two complete, coincident open runs, including all height changes.

    Compare at the union of both sets of breakpoints. Matching endpoints
    alone would also describe an opening between two bowed borders.

    Rows are (parameter, A vertex or None, B vertex or None), in order along A. A cut on one side less than
    SEAM_CUT from a cut on the other side, with no third cut that near either of them, is shared rather than
    refused, as near vertices are merged elsewhere. Its row is (where the shared vertex stays, A vertex, B vertex,
    A's parameter, B's parameter, 1 or 2: the side whose vertex stays). The vertex that stays is the one that leaves
    the shared border's edges beside it longest (a vertex too near the next cut cannot stay); the other slides along
    the straight border onto it when the two are welded. That depends on where the cuts are, never on which border
    was selected first (an exact tie goes to the vertex first in world X, then Y, then Z). Whatever is still less
    than SEAM_CUT apart is refused: cuts that near on one side, three cuts that near, a cut that near a shared
    vertex with no cut on the other side to share instead.
    """
    eps = .001 * tile
    # Separate the distance between borders from the tolerance along a run.
    # A wider parameter tolerance would remove independent cuts.
    reach = SEAM_SAME * tile
    if any((matrix @ A[k].co - matrix @ B[k].co).length > reach for k in (0, -1)):
        return None
    wa, wb = ([matrix @ v.co for v in run] for run in (A, B))
    total = sum((q - p).length for p, q in zip(wa, wa[1:]))
    if total < eps:
        return None
    pa, pb = params(wa), params(wb)
    keys = []
    i = j = 0
    while i < len(pa) or j < len(pb):
        a = pa[i] if i < len(pa) else math.inf
        b = pb[j] if j < len(pb) else math.inf
        if abs(a - b) * total <= eps:
            # The same physical side wins even if Blender reversed selection order.
            keep = 1 if tuple(wa[i]) <= tuple(wb[j]) else 2
            keys.append((min(a, b), A[i], B[j], a, b, keep) if wa[i] != wb[j] else (a, A[i], B[j]))
            i += 1
            j += 1
        elif a < b:
            keys.append((a, A[i], None))
            i += 1
        else:
            keys.append((b, None, B[j]))
            j += 1
    ss = [k[0] for k in keys]
    if any((a - b).length > reach for a, b in zip(sample_many(wa, pa, ss), sample_many(wb, pb, ss))):
        return None
    too_near = 'Two border cuts are less than 0.02 tile apart. Align their vertices before stitching'

    def pairable(u, v):
        # one cut on each side, nearer than SEAM_CUT
        return ((v[0] - u[0]) * total < SEAM_CUT * tile and (u[1] is None) != (u[2] is None)
                and (v[1] is None) != (v[2] is None) and (u[1] is None) != (v[1] is None))
    starts = [i for i in range(len(keys) - 1) if pairable(keys[i], keys[i + 1])]
    if any(j == i + 1 for i, j in zip(starts, starts[1:])):
        raise E.Refuse(too_near)          # three alternating cuts: which two to share depends on the reading order
    entries, i = [], 0
    while i < len(keys):
        n = 2 if i in starts else 1
        entries.append(keys[i:i + n])
        i += n

    def room(k, s):
        # the shortest shared-border edge beside a vertex at parameter s in entry k (a neighbouring pair at its nearer cut)
        gaps = [min(abs(r[0] - s) for r in entries[k + d]) for d in (-1, 1) if 0 <= k + d < len(entries)]
        return min(gaps) * total if gaps else math.inf
    shared = []
    for k, entry in enumerate(entries):
        if len(entry) == 1:
            shared.append(entry[0])
            continue
        a_row, b_row = entry if entry[0][1] is not None else entry[::-1]
        options = [(room(k, a_row[0]), 1, a_row), (room(k, b_row[0]), 2, b_row)]
        if abs(options[0][0] - options[1][0]) <= 1.e-6 * tile:
            stays = min(options, key=lambda o: tuple(matrix @ o[2][o[1]].co))
        else:
            stays = max(options, key=lambda o: o[0])
        shared.append((stays[2][0], a_row[1], b_row[2], a_row[0], b_row[0], stays[1]))
    ss = [k[0] for k in shared]
    if any((v - u) * total < SEAM_CUT * tile for u, v in zip(ss, ss[1:])):
        raise E.Refuse(too_near)
    return shared


def _seam_side(bm, keys, side):
    """Insert only the missing corners, keeping the original face data."""
    def at(row):
        # where this side's vertex of the row lies: in a pair of near cuts, each still lies at its own cut
        return row[2 + side] if len(row) > 3 else row[0]
    result = []
    end = 0
    for i, row in enumerate(keys):
        point = row[side]
        if point is None:
            if end <= i:
                end = next(j for j in range(i + 1, len(keys)) if keys[j][side] is not None)
            start = result[-1]
            edge = bm.edges.get((start, keys[end][side]))
            fraction = (row[0] - at(keys[i - 1])) / (at(keys[end]) - at(keys[i - 1]))
            _, point = bmesh.utils.edge_split(edge, start, fraction)
        result.append(point)
    return result


def _weld_seam(ob, bm, matrix, tile, A, B, keys):
    from . import mesh_audit
    why = 'Select two matching open borders with one visible face on each side'
    if any(not v.is_manifold or v.hide or any(f.hide for f in v.link_faces) for v in A + B):
        raise E.Refuse(why)
    borders = _run_edges(bm, A, False) + _run_edges(bm, B, False)
    if any(not e.is_boundary or e.hide for e in borders):
        raise E.Refuse(why)
    other = set(B)
    if any(other.intersection(f.verts) for v in A for f in v.link_faces):
        raise E.Refuse('The borders already share a face. Select the two sides of a separate seam')
    left = _seam_side(bm, keys, 1)
    right = _seam_side(bm, keys, 2)
    # Keep original vertices in preference to newly interpolated ones (of a pair of near cuts, the one chosen).
    keep = [(a if key[5] == 1 else b) if len(key) > 3 else a if key[1] is not None else b
            for key, a, b in zip(keys, left, right)]
    weld = {b if v == a else a: v for a, b, v in zip(left, right, keep)}
    old_faces = len(bm.faces)
    bmesh.ops.weld_verts(bm, targetmap=weld)
    edges = _run_edges(bm, keep, False)
    if (len(bm.faces) != old_faces or len(edges) != len(keys) - 1
            or any(not e.is_manifold or not e.is_contiguous for e in edges)
            or any(not v.is_manifold for v in keep)):
        raise E.Refuse('The shared border would overlap or flip a face. Check both sides and their normals')
    bm.normal_update()
    E.quads_from_ngons(bm, [f for v in keep for f in v.link_faces if len(f.verts) > 4])
    for v in keep:
        E.split_straight_corners(v.link_faces, at=v)
    bm.normal_update()
    # Welding changes indices. Check actual contacts around this border
    # instead of comparing stale indices or vetoing an unrelated old fault.
    report = mesh_audit.audit(bm, tile, matrix=matrix, hidden=True, contacts=True, straight=True)
    for seq in (bm.verts, bm.edges, bm.faces):
        seq.index_update()
    affected = {f for v in keep for f in v.link_faces}
    faces = {f.index for f in affected}
    verts = {v.index for v in keep}
    nearby = {e.index for f in affected for e in f.edges}
    bad = report['offenders']
    kinds = [k for k in ('hidden', 'crossing', 'ngons', 'degenerate', 'straight_corners') if faces.intersection(bad[k])]
    kinds += [k for k in ('over_shared_edges', 'inconsistent_edges') if nearby.intersection(bad[k])]
    tees = [(v, e) for v, e in report['contacts']['tees'] if v in verts or e in nearby]
    if tees:
        kinds.append('tees')
    if kinds:
        # Name what is left, and say how to fix it only where that is known
        words = E.fault_words(kinds).replace('straight_corners', 'a quad with a corner on a straight line')
        hint = 'Check for overlapping faces or a third edge at the landing'
        if kinds == ['tees']:
            bm.edges.ensure_lookup_table()
            # The borders go on past an end of the weld (an open edge carrying the seam on): the rest of the shared
            # border was left out of the selection, and its vertices still lie on the other side's edges
            past = set()
            for end, inner in ((keep[0], keep[1]), (keep[-1], keep[-2])):
                way = (matrix @ end.co - matrix @ inner.co).normalized()
                for e in end.link_edges:
                    out = matrix @ e.other_vert(end).co - matrix @ end.co
                    if e.is_boundary and out.length > 1e-9 and out.normalized().dot(way) > .5:
                        past.add(e)
            past_edges = {e.index for e in past}
            past_verts = {w.index for e in past for w in e.verts} - {keep[0].index, keep[-1].index}
            if any(e in past_edges or v in past_verts for v, e in tees):
                hint = 'Select both borders along the whole length they share, then stitch again'
            elif not any(v in verts or verts.intersection(w.index for w in bm.edges[e].verts) for v, e in tees):
                # neither the vertex nor the edge touches the seam, so the weld did not move them: it was there
                hint = ('A T-junction is already there beside the landing (Check Level Mesh selects it). Fix it, '
                        'then stitch again')
        raise E.Refuse(f'This seam would leave {words}. {hint}')
    E.finish(ob, bm, select=edges, preserve_uv=affected)


class PS1_OT_stitch_edges(bpy.types.Operator):
    """Fill the gap between two selected edge runs (or two loops, or one run folded into a V) with one strip of
faces: quads where they line up, triangles where one has more vertices, facing and coloured like the faces beside
them. Two matching open borders at the same position weld directly, even with different edge counts.
Different counts are supported; unsafe strips are refused, including contacts with visible water in the same mesh"""
    bl_idname = 'ps1.stitch_edges'
    bl_label = 'Stitch Edges'
    bl_options = {'REGISTER', 'UNDO'}

    spread: EnumProperty(name='Triangles', items=[
        ('LENGTH', 'Follow Spacing', 'Put a triangle where one run has vertices bunched closer than the other '
                                     '(pairs vertices by how far along each run they are)'),
        ('EVEN', 'Spread Evenly', 'Space the triangles evenly along the strip by vertex count')], default='LENGTH')
    rows: IntProperty(name='Rows', default=0, min=0, max=64,
                      description='Extra rows between the runs, as many vertices as the longer run; the triangles '
                                  'that change the count all sit in the row next to the shorter run')
    turn: IntProperty(name='Turn', default=0, min=-512, max=512,
                      description='Two closed loops: start the second one this many vertices further round')
    flip: BoolProperty(name='Flip Faces', default=False,
                       description='Turn the new faces over (normally they face the way the faces beside them do)')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'spread')
        lay.prop(self, 'rows')
        lay.prop(self, 'turn')
        lay.prop(self, 'flip')

    @E.guarded
    def execute(self, context):
        ob, bm, paint, tile = E.start(context)
        M = ob.matrix_world
        A, B, closed, folded = _runs(bm, M, self.turn)
        full = [e for X in (A, B) for e in _run_edges(bm, X, closed) if len(e.link_faces) >= 2]
        if full:
            raise E.Refuse(f'{E.plural(len(full), "selected edge already has", "selected edges already have")} two '
                           f'faces; a stitch would give {"it" if len(full) == 1 else "them"} a third. Select open '
                           f'(boundary) edges')
        if not closed and not folded:
            keys = _seam_keys(A, B, M, tile)
            if keys:
                if self.rows or self.flip:
                    raise E.Refuse('These borders coincide. Set Rows to 0 and turn off Flip Faces to weld them directly')
                moved = [(M @ k[2].co - M @ k[1].co).length / tile for k in keys if len(k) > 3]
                _weld_seam(ob, bm, M, tile, A, B, keys)
                E.record(ob, 'stitch_edges', self)
                self.report({'INFO'}, f'Welded {len(keys)} shared vertices. The landing needs no extra strip.'
                            + (f' {E.plural(len(moved), "cut")} moved up to {max(moved):.3f} tile along the border '
                               f'to meet a cut on the other side.' if moved else ''))
                return {'FINISHED'}
        before = _strip_faults(bm, M, tile)
        faces, conflict = build(paint, ob, bm, A, B, closed, folded, self.spread, self.rows, self.flip)
        if not faces:
            raise E.Refuse('Nothing to stitch: the runs lie on top of each other. To join them, use Merge (M) > By Distance')
        if conflict:
            raise E.Refuse('The strip cannot face the right way on both sides. Select two borders that face each '
                           'other across the gap and check the surrounding face normals')
        after = _strip_faults(bm, M, tile)
        faults = [kind for kind in before if after[kind] - before[kind]]
        if faults:
            raise E.Refuse('This stitch would create ' + ', '.join(faults)
                           + '. Select shorter runs or different endpoints. Visible water/transparent faces in this mesh '
                           'also count; the mesh was left unchanged.')
        E.finish(ob, bm, select=faces)
        E.record(ob, 'stitch_edges', self)
        quads = sum(1 for f in faces if len(f.verts) == 4)
        tris = len(faces) - quads
        what = 'two loops' if closed else 'the V' if folded else 'two runs'
        msg = (f'Stitched {what}: {E.plural(quads, "quad")}, {E.plural(tris, "triangle")}'
               + (f' in {self.rows + 1} rows' if self.rows else ''))
        self.report({'INFO'}, msg)
        return {'FINISHED'}


def _run_edges(bm, X, closed):
    n = len(X)
    out = []
    for k in range(n if closed else n - 1):
        e = bm.edges.get((X[k], X[(k + 1) % n]))
        if e is not None:
            out.append(e)
    return out


CLASSES = (PS1_OT_stitch_edges,)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
