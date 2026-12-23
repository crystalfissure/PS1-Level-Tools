# SPDX-License-Identifier: GPL-3.0-or-later
"""A transition strip: close the gap a joined piece leaves between its open end and the level's open edge.

Bake and Join welds a piece where its vertices meet the level's. Where the piece stops short (a bridge end half a
tile from the bank, a walk's far end beside a bent plaza edge with other vertices) nothing meets, and the gap was
left for Stitch Edges by hand: the welds made between a bent plaza edge and a bridge end. This does that
stitch as part of the join.

After the weld, an open edge of the piece and an open edge of the level face each other across a gap when each
lies within reach of the other and looks at it (its outward side, in the plane of its face, points across the
gap; the side of a deck that runs away from the bank does not). The facing edges on each side are taken as runs,
paired, and joined with one strip of quads and triangles by Stitch Edges' own builder (edit_stitch.build), which
copes with runs of different lengths and vertex counts. The strip is built on a copy and kept only when it leaves
no Check Level Mesh fault the join did not have; otherwise the join is what it was.
"""
from mathutils import kdtree

from . import edit_common as E

REACH = 0.75        # tiles: a gap wider than this is left alone (a piece that far away was not meant to meet)
TOUCH = 0.02        # tiles: closer than this is a contact, which the weld has already dealt with
LOOKING = 0.9       # an edge faces the gap when its outward side points across it within about 25 degrees: the end
#                     of a deck does, its skirt and kerb ends below and beside it do not, nor the level's edges either
#                     side of where the piece arrives


def _outward(edge, M):
    """World direction away from the face an open edge belongs to, in the face's plane, across the edge."""
    face = edge.link_faces[0]
    a, b = M @ edge.verts[0].co, M @ edge.verts[1].co
    mid = (a + b) / 2
    away = mid - M @ face.calc_center_median()
    along = b - a
    if along.length > 1e-12:
        along.normalize()
        away -= along * away.dot(along)
    return away.normalized() if away.length > 1e-12 else None


class _Side:
    """The open edges of one side (the piece, or the level) and the nearest point on any of them."""

    def __init__(self, edges, M):
        self.edges, self.M = edges, M
        self.ends = [(M @ e.verts[0].co, M @ e.verts[1].co) for e in edges]
        self.tree = kdtree.KDTree(len(edges))
        for i, (a, b) in enumerate(self.ends):
            self.tree.insert((a + b) / 2, i)
        self.tree.balance()
        self.longest = max(((b - a).length for a, b in self.ends), default=0.0)

    def nearest(self, p, reach, only=None):
        """(point, distance, edge index) of the nearest open edge within reach, or None."""
        best = None
        for _co, i, _d in self.tree.find_range(p, reach + self.longest / 2):
            if only is not None and i not in only:
                continue
            a, b = self.ends[i]
            d = b - a
            f = min(max((p - a).dot(d) / max(d.length_squared, 1e-12), 0.0), 1.0)
            q = a + d * f
            dist = (q - p).length
            if dist <= reach and (best is None or dist < best[1]):
                best = (q, dist, i)
        return best


def _facing(side, other, reach, touch, only=None):
    """Indices of the side's edges that face the other side across a gap."""
    found = set()
    for i, e in enumerate(side.edges):
        a, b = side.ends[i]
        mid = (a + b) / 2
        hit = other.nearest(mid, reach, only)
        if hit is None or hit[1] <= touch:
            continue
        out = _outward(e, side.M)
        if out is None or out.dot((hit[0] - mid) / hit[1]) < LOOKING:
            continue
        if other.nearest(a, 1.5 * reach, only) is None or other.nearest(b, 1.5 * reach, only) is None:
            continue
        found.add(i)
    return found


def _runs(edges):
    """Open, branch-free runs of the edges as ordered vertex lists; a closed loop or a branch is left out."""
    links = {}
    for e in edges:
        for v in e.verts:
            links.setdefault(v, []).append(e)
    if any(len(es) > 2 for es in links.values()):
        return []
    runs, used = [], set()
    for start in sorted((v for v, es in links.items() if len(es) == 1), key=lambda v: v.index):
        if links[start][0] in used:
            continue
        run, v = [start], start
        while True:
            step = [e for e in links[v] if e not in used]
            if not step:
                break
            used.add(step[0])
            v = step[0].other_vert(v)
            run.append(v)
        if len(run) >= 2:
            runs.append(run)
    return runs


def _pairs(piece_runs, level_runs, M, reach):
    """[(piece run, level run)] to stitch: each piece run with the level run whose ends are nearest its own, the
    level run turned to run the same way, each level run used once."""
    out, taken = [], set()
    for run in piece_runs:
        a0, a1 = M @ run[0].co, M @ run[-1].co
        best = None
        for k, other in enumerate(level_runs):
            if k in taken or set(other) & set(run):
                continue
            b0, b1 = M @ other[0].co, M @ other[-1].co
            direct = (a0 - b0).length + (a1 - b1).length
            turned = (a0 - b1).length + (a1 - b0).length
            cost, picked = (direct, other) if direct <= turned else (turned, other[::-1])
            if cost <= 4 * reach and (best is None or cost < best[0]):
                best = (cost, k, picked)
        if best is not None:
            taken.add(best[1])
            out.append((run, best[2]))
    return out


def close_gaps(context, ob, bm, M, tile, mark, reach=REACH):
    """Stitch the gaps between the joined piece (faces marked by the int layer `mark`) and the level in bm.
    Returns (bm to carry on with, {'strips': n, 'faces': n, 'tried': n}): a new bmesh when strips were kept (the old
    one is freed), else the same one untouched."""
    from . import edit_stitch, guard_region, mesh_workshop
    result = dict(strips=0, faces=0, tried=0)
    for seq in (bm.verts, bm.edges, bm.faces):
        seq.ensure_lookup_table()
        seq.index_update()
    piece = [e for e in bm.edges if e.is_boundary and e.link_faces[0][mark]]
    level = [e for e in bm.edges if e.is_boundary and not e.link_faces[0][mark]]
    if not piece or not level:
        return bm, result
    P, L = _Side(piece, M), _Side(level, M)
    r, touch = reach * tile, TOUCH * tile
    p_facing = _facing(P, L, r, touch)
    if not p_facing:
        return bm, result
    l_facing = _facing(L, P, r, touch, only=p_facing)
    pairs = _pairs(_runs([piece[i] for i in sorted(p_facing)]), _runs([level[i] for i in sorted(l_facing)]), M, r)
    # by index from here on: a kept strip replaces bm with its copy, which keeps every vertex's index (the strip adds
    # faces only, after the ones there)
    todo = [([v.index for v in a], [v.index for v in b]) for a, b in pairs]
    name = mark.name
    for a_run, b_run in todo:
        result['tried'] += 1
        trial = bm.copy()
        kept, faces = False, []
        try:
            for seq in (trial.verts, trial.edges, trial.faces):
                seq.ensure_lookup_table()
            A = [trial.verts[i] for i in a_run]
            B = [trial.verts[i] for i in b_run]
            layer = trial.faces.layers.int.get(name)
            paint = E.Paint(context, ob, trial, tile)
            # (adding the layers Paint needs can invalidate handles: take the runs again)
            trial.verts.ensure_lookup_table()
            A = [trial.verts[i] for i in a_run]
            B = [trial.verts[i] for i in b_run]
            layer = trial.faces.layers.int.get(name)
            made, _conflict = edit_stitch.build(paint, ob, trial, A, B)
            faces = [f for f in made if f is not None and f.is_valid]
            if faces:
                for f in faces:
                    f[layer] = 1
                trial.normal_update()
                for seq in (trial.verts, trial.edges, trial.faces):
                    seq.ensure_lookup_table()
                    seq.index_update()
                was, now, _how = guard_region.counts(bm, trial, tile, M, lambda b: mesh_workshop._water_faces(ob, b),
                                                     E.GEOMETRY_CHECKS)
                clean = not any(now[k] > was[k] for k in E.GEOMETRY_CHECKS)
                kept = clean
        except Exception:                  # a strip that cannot be built is a gap left as it was, never a failed join
            kept = False
        if kept:
            result['strips'] += 1
            result['faces'] += len(faces)
            bm.free()
            bm = trial
        else:
            trial.free()
    return bm, result
