# SPDX-License-Identifier: GPL-3.0-or-later
"""Placing a piece on the Edit Mode selection, facing out from it (Add Piece's At Selection, and the Add at Selection
menu that runs it for the four setpieces most often placed that way).

Setpieces normally appear at the 3D cursor, square to the world, and then need moving and turning into
place. From mesh Edit Mode this puts the piece on the selection instead:

* faces: the middle of the selected faces, on their surface, turned to line up with their longest edge;
* edges: the middle of the selected run, turned so the piece's front (+Y, the way the Jetty and the Flared
  Bridge lead) points away from the faces the edges border (off a ledge, out from a wall);
* vertices: their average position, square to the world.

The piece is an ordinary setpiece afterwards: Selected Piece > Adjust Settings rebuilds it in place.
"""
import math

import bpy
from mathutils import Vector

from . import edit_common as E

PIECES = [            # Finder entry, label, icon
    ('tool:stone_cluster', 'Stone Cluster', 'MESH_ICOSPHERE'),
    ('tool:ruined_pillar', 'Ruined Pillar', 'MESH_CYLINDER'),
    ('tool:jetty', 'Jetty', 'MOD_FLUIDSIM'),
    ('tool:peak', 'Peak', 'RNDCURVE'),
    ('tool:fountain', 'Fountain', 'MOD_FLUIDSIM'),
]


def placement(bm, M):
    """(world point, heading in radians, what was used) for the current selection."""
    faces = E.selected_faces(bm)
    if faces:
        total = 0.0
        acc = Vector()
        longest, best = None, -1.0
        for f in faces:
            a = f.calc_area()
            total += a
            acc += (M @ f.calc_center_median()) * a
            for e in f.edges:
                d = E.flat(M @ e.verts[1].co - M @ e.verts[0].co)
                if d.length > best:
                    best, longest = d.length, d
        point = acc / total if total > 1e-12 else M @ faces[0].calc_center_median()
        heading = math.atan2(longest.y, longest.x) if longest is not None and longest.length > 1e-9 else 0.0
        # Fold to -45..45 degrees: a square patch should not spin a piece by a quarter turn.
        heading = (heading + math.pi / 4) % (math.pi / 2) - math.pi / 4
        return point, heading, 'faces'
    try:
        chains = E.selected_chains(bm, M)
    except ValueError:
        chains = []
    if chains:
        verts, cyclic, faces_left = max(chains, key=lambda c: len(c[0]))
        W = [M @ v.co for v in verts]
        if cyclic:
            return sum(W, Vector()) / len(W), 0.0, 'loop'
        along = E.cumulative(W)
        half = along[-1] / 2
        k = next((i for i in range(1, len(W)) if along[i] >= half - 1e-9), len(W) - 1)
        f = (half - along[k - 1]) / max(along[k] - along[k - 1], 1e-12)
        point = W[k - 1].lerp(W[k], f)
        run = E.flat(W[-1] - W[0])
        if run.length < 1e-9:
            return point, 0.0, 'edges'
        right = Vector((run.y, -run.x, 0.0)).normalized()
        has_faces = any(f for v in verts for f in v.link_faces)
        out = (right if faces_left else -right) if has_faces else right
        return point, math.atan2(out.y, out.x), 'edges'
    verts = [v for v in bm.verts if v.select and not v.hide]
    if verts:
        return sum((M @ v.co for v in verts), Vector()) / len(verts), 0.0, 'vertices'
    return None


class PS1_MT_add_at_selection(bpy.types.Menu):
    bl_idname = 'PS1_MT_add_at_selection'
    bl_label = 'Add at Selection'

    def draw(self, context):
        for entry, label, icon in PIECES:
            op = self.layout.operator('ps1.finder_add', text=label, icon=icon)
            op.entry_id = entry
            op.at_selection = True


CLASSES = (PS1_MT_add_at_selection,)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
