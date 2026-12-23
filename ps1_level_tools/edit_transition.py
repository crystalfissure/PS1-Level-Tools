# SPDX-License-Identifier: GPL-3.0-or-later
"""Stitch instead: what a builder that grows out from an open edge does when the level is in its way.

Extrude Edges by Tiles (Out) and Add Area off Edge build a strip a set distance out from the selected open edge.
When another part of the level is nearer than that (the bank across a gap, the plaza a path was heading for), the
strip runs into it and the build is refused: it would leave faces crossing or lying on each other. What was wanted
there is the gap closed, which is Stitch Edges between the selected edge and the open edge that faces it, a tool
the refusal used to leave the user to find.

After such a refusal, the selected open edges and the level's other open edges are matched as Bake and Join's
transition strips match a piece with the level (live_transition: each lies within reach of the other and looks at
it across the gap). Where a pair is found, Stitch When Blocked (a setting of the builder, on by default) stitches
it with Stitch Edges itself, which refuses a strip that would leave a fault; off, or when nothing faces the
selection, the refusal stands and names Stitch Edges when there is an edge to stitch to.
"""
import bmesh
import bpy

from . import edit_common as E
from . import live_transition as LT


def facing_pairs(bm, M, tile, reach):
    """[(selected run, facing run, gap in tiles)] as vertex index lists: the selected open edges and the open edges
    of the rest of the mesh that face them within `reach` tiles."""
    for seq in (bm.verts, bm.edges, bm.faces):
        seq.ensure_lookup_table()
        seq.index_update()
    mine = [e for e in bm.edges if e.select and e.is_boundary and not e.hide]
    rest = [e for e in bm.edges if not e.select and e.is_boundary and not e.hide]
    if not mine or not rest:
        return []
    P = LT._Side(mine, M)
    r, touch = reach * tile, LT.TOUCH * tile
    # only what is out in front of the selection: the open edges either side of it on its own floor are nearer than
    # anything across the gap, and would be taken for what it faces
    out_of = [LT._outward(e, M) for e in mine]
    ahead = []
    for e in rest:
        mid = (M @ e.verts[0].co + M @ e.verts[1].co) / 2
        hit = P.nearest(mid, 2.0 * r)
        if hit is None or hit[1] <= touch or out_of[hit[2]] is None:
            continue
        if out_of[hit[2]].dot((mid - hit[0]) / hit[1]) >= 0.5:
            ahead.append(e)
    rest = ahead
    if not rest:
        return []
    L = LT._Side(rest, M)
    p_facing = LT._facing(P, L, r, touch)
    if not p_facing:
        return []
    l_facing = LT._facing(L, P, r, touch, only=p_facing)
    pairs = LT._pairs(LT._runs([mine[i] for i in sorted(p_facing)]), LT._runs([rest[i] for i in sorted(l_facing)]),
                      M, r)
    out = []
    for a, b in pairs:
        gaps = []
        for v in a:
            hit = L.nearest(M @ v.co, 2.0 * r)
            if hit is not None:
                gaps.append(hit[1])
        gap = (sum(gaps) / len(gaps) / tile) if gaps else reach
        out.append(([v.index for v in a], [v.index for v in b], gap))
    return out


def _select_runs(bm, runs):
    for seq in (bm.verts, bm.edges, bm.faces):
        for item in seq:
            item.select = False
    bm.verts.ensure_lookup_table()
    for run in runs:
        verts = [bm.verts[i] for i in run]
        for a, b in zip(verts, verts[1:]):
            e = bm.edges.get((a, b))
            if e is not None:
                e.select_set(True)
    bm.select_flush_mode()


def instead(op, context, ob, reach):
    """Called by the guard after it has refused `op` and put the mesh back. Returns (stitched pairs, facing pairs,
    nearest gap in tiles): the first is 0 when nothing was stitched (the mesh and the selection are then as the
    guard left them, unless Stitch Edges itself was tried: the caller puts them back)."""
    bm = bmesh.from_edit_mesh(ob.data)
    tile = E.tile_of(context, ob)
    pairs = facing_pairs(bm, ob.matrix_world, tile, reach)
    if not pairs:
        return 0, 0, None
    nearest = min(gap for _a, _b, gap in pairs)
    if not getattr(op, 'stitch_when_blocked', False):
        return 0, len(pairs), nearest
    done = 0
    for a_run, b_run, gap in pairs:
        bm = bmesh.from_edit_mesh(ob.data)
        _select_runs(bm, (a_run, b_run))
        bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
        rows = max(0, min(int(round(gap)) - 1, 8))           # faces about a tile deep across a wide gap
        try:
            result = bpy.ops.ps1.stitch_edges('EXEC_DEFAULT', rows=rows)
        except RuntimeError:
            result = {'CANCELLED'}
        if 'FINISHED' in result:
            done += 1
    return done, len(pairs), nearest
