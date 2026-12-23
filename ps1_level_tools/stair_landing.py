# SPDX-License-Identifier: GPL-3.0-or-later
"""Seat the baked end of a straight drawn stair against a measured ledge."""
import bpy
from mathutils import Vector

from . import live_node_assets
from .package import core

UP = Vector((0., 0., 1.))


def _straight_run(ob, tile):
    if len(ob.data.splines) != 1:
        return None
    sp = ob.data.splines[0]
    if sp.type != 'BEZIER' or sp.use_cyclic_u or len(sp.bezier_points) != 2:
        return None
    a, b = sp.bezier_points
    matrix = ob.matrix_world
    if (matrix.to_3x3() @ UP).normalized().dot(UP) < .99999:
        return None
    low, high = sorted((matrix @ a.co, matrix @ b.co), key=lambda p: p.z)
    axis = high - low
    axis.z = 0
    if axis.length < .5 * tile or high.z - low.z < .25 * tile:
        return None
    forward = axis.normalized()
    across = UP.cross(forward)
    for handle in (a.handle_right, b.handle_left):
        if abs((matrix @ handle - low).dot(across)) > .001 * tile:
            return None
    return low, high, forward, across, axis.length


def _support(tree, low, high, forward, across, length, half, tile):
    """A continuous upright bank, a floor below the run and a landing behind the lip."""
    eps = .01 * tile
    depth = min(.1 * tile, (high.z - low.z) * .25)
    reach = min(.45 * length, 2 * half + tile)

    def floor_at(p):
        hit, normal, _, _ = tree.ray_cast(p + UP * depth, -UP, 2 * depth)
        return hit is not None and abs(hit.z - p.z) < eps and abs(normal.z) > .99

    hits = []
    for frac in (0., -1., 1., -.5, .5):
        offset = across*(half*frac)
        q = high + offset
        wall, normal, _, _ = tree.ray_cast(q - UP*depth - forward*reach, forward, reach*2)
        if wall is None or abs(normal.z) > .001 or abs(normal.dot(forward)) < .5:
            return None
        shift = (wall-q).dot(forward)
        if not hits and abs(shift) > eps:
            return None
        hits.append(shift)
        end = q + forward*shift
        if not floor_at(end + forward * (.05*tile)):
            return None
        foot = low + offset
        # A horizontal ray can pass through a seam between cliff quads.
        # Verify the measured lower contact against the nearest surface.
        lower_hit, normal, _, _ = tree.find_nearest(Vector((end.x, end.y, foot.z + depth)), eps)
        if lower_hit is None or abs(normal.z) > .001 or abs((lower_hit-end).dot(forward)) > eps:
            return None
        for f in (0., .25, .5, .75, 1.):
            if not floor_at(foot + forward*((length+shift-.05*tile)*f)):
                return None
    # Do not bridge a notch or a bend between the two measured corners.
    slope = (hits[2]-hits[1]) / (2*half)
    if any(abs(h-slope*half*f)>eps for h, f in zip(hits, (0.,-1.,1.,-.5,.5))):
        return None
    return slope


def _lined_copy(context, ob):
    """Generate UVs, roles and Tint with the original stair generator. Never edit the user's modifier."""
    from .live_from_edges import _set
    trial = ob.copy()
    try:
        context.scene.collection.objects.link(trial)
        mod = live_node_assets.modifier(trial)
        _set(mod, 'Cheek Drop (tiles)', 0.)
        _set(mod, 'Left Cheek', True)
        _set(mod, 'Right Cheek', True)
        trial.update_tag()
        context.view_layer.update()
        return core().mesh_from_evaluated(trial, context.evaluated_depsgraph_get())
    finally:
        bpy.data.objects.remove(trial, do_unlink=True)


def fit(context, ob, mesh, target, against, tile):
    """Returns (mesh, report). A replacement is owned by the caller, just like the input mesh."""
    from .live_from_edges import _get, _target_tree
    mod = live_node_assets.modifier(ob)
    if not mod or not mod.show_viewport or len(ob.modifiers) != 1:
        return mesh, ''
    run = _straight_run(ob, tile)
    if not run or _get(mod, 'Side Skirt (tiles)', 0.) or not _get(mod, 'Fit Rise to Guide'):
        return mesh, ''
    low, high, forward, across, length = run
    world = ob.matrix_world.copy()
    if abs(world.determinant()) < 1e-10:
        return mesh, ''
    inv = world.inverted()
    missing = {sign for sign, name in ((1, 'Left Cheek'), (-1, 'Right Cheek')) if not _get(mod, name)}
    drop = _get(mod, 'Cheek Drop (tiles)', 0.)
    coords = [world @ v.co for v in mesh.vertices]
    eps = tile * .001
    half = max((abs((p-low).dot(across)) for p in coords), default=0.)
    if half < .1*tile or abs(max(p.z for p in coords)-high.z) > eps:
        return mesh, ''
    tree = _target_tree(target, context.evaluated_depsgraph_get(), against)
    slope = _support(tree, low, high, forward, across, length, half, tile)
    if slope is None:
        return mesh, ''
    notes = []
    if abs(slope)*half > eps:
        # Only the last row may move. Keep the order of the risers.
        room = min(((high-p).dot(forward) for p in coords if (high-p).dot(forward) > eps), default=0.)
        if abs(slope)*half > room - .05*tile:
            return mesh, ''
        notes.append('top tread fitted to the ledge')
    else:
        slope = 0.
    if drop and len(missing) < 2:
        notes.append('cheeks trimmed at the floor')
    if missing:
        notes.append('recessed backing under open sides')
    if not notes:
        return mesh, ''
    fitted = _lined_copy(context, ob) if drop or missing else mesh
    try:
        for v in fitted.vertices:
            p = world @ v.co
            along = (p-low).dot(forward)
            lateral = (p-low).dot(across)
            side = 1 if lateral > 0 else -1
            changed = False
            # Tuck the rock under the tread on a side whose cheek is off.
            # Keep the first riser fixed at the drawn starting edge.
            if side in missing and along > eps and abs(p.z-low.z) < eps and abs(abs(lateral)-half) < eps:
                inset = min(tile / 16, half / 8) * side
                p -= across*inset
                lateral -= inset
                changed = True
            if slope and abs(along-length) < eps:
                p += forward*(slope*lateral)
                changed = True
            if changed:
                v.co = inv @ p
        fitted.update()
    except Exception:
        if fitted != mesh:
            bpy.data.meshes.remove(fitted)
        raise
    if fitted != mesh:
        bpy.data.meshes.remove(mesh)
    return fitted, ', '.join(notes)
