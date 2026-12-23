# SPDX-License-Identifier: GPL-3.0-or-later
"""Bake again: a live curve that was baked and joined into a mesh can be baked once more after editing it.

Before a bake joins a piece into a mesh, the curve keeps a copy of that mesh as it was. Baking the same curve
again into the same mesh first puts that copy back, so the earlier bake (and anything seating it cut or removed)
is taken out exactly, then bakes the edited curve. This is only done when the mesh is exactly as the earlier bake
left it; if anything changed since (more editing, another piece joined), nothing is put back and the bake is
refused as before, with the reason."""
from contextlib import contextmanager
import hashlib
import json
from collections import namedtuple

import bmesh
import bpy

BEFORE = 'ps1_bake_before'        # on the curve: the mesh as it was before this curve's last bake
AFTER = 'ps1_bake_after'          # on the curve: fingerprint of the mesh right after that bake
INTO = 'ps1_bake_into'            # on the curve: the mesh it was joined into
OWNER = 'ps1_bake_owner'          # a duplicated curve must not replace the original curve's bake
DETAILS = 'ps1_bake_details'      # versioned category hashes; the full AFTER hash remains the safety gate
DETAIL_VERSION = 1
PORTABLE = 'ps1_bake_portable'    # the same record from stored data only (see mesh_record): what Bake again checks
CATEGORIES = ('geometry', 'UVs', 'Tint / colour attributes', 'materials', 'surface roles',
              'shading / other attributes', 'vertex weights')
BakeStatus = namedtuple('BakeStatus', 'state changes record')


def mesh_print(me):
    return mesh_record(me)[0]


def mesh_record(me, portable=False):
    """Fingerprint of mesh data that restoring the earlier bake would replace.

    UVs, colours, surface roles and material assignments matter just as much as
    positions: a rebake must not silently undo painting or texturing. Selection
    is deliberately ignored so selecting a face does not count as an edit.

    portable: leave out what Blender works out from the stored data rather than stores: a float colour's sRGB
    value, a byte colour's linear one. Those come from the colour management's conversion, which need not give the
    same last bit on another computer, so a record taken on one refused Bake again on the next for a mesh no one
    had touched ("changed since the last bake: Tint / colour attributes").
    The full record keeps them, byte-compatible with the records already saved in files.
    """
    return _records(me, portable=portable)[0]


def _records(me, portable=False, both=False):
    """Read the mesh once. Branch only at the first derived colour field.

    All other category digests are identical in the two saved formats.
    A single-format lookup still avoids reading any unneeded fields.
    """
    import numpy as np
    h = hashlib.sha256()
    parts = {name: hashlib.sha256() for name in CATEGORIES}
    portable_hash = portable_tint = None
    tint = 'Tint / colour attributes'

    def update(data, category, derived=False):
        nonlocal portable_hash, portable_tint
        if both and derived and portable_hash is None:
            portable_hash = h.copy()
            portable_tint = parts[tint].copy()
        h.update(data)
        parts[category].update(data)
        if portable_hash is not None and not derived:
            portable_hash.update(data)
            if category == tint:
                portable_tint.update(data)

    def values(collection, key, dtype, width=1, category='geometry', derived=False):
        update(repr((key, len(collection), width)).encode(), category, derived)
        block = np.empty(len(collection) * width, dtype=dtype)
        collection.foreach_get(key, block)
        update(memoryview(block).cast('B'), category, derived)

    values(me.vertices, 'co', np.float32, 3)
    values(me.edges, 'vertices', np.int32, 2)
    values(me.loops, 'vertex_index', np.int32)
    values(me.polygons, 'loop_total', np.int32)
    values(me.polygons, 'material_index', np.int32, category='materials')
    values(me.polygons, 'use_smooth', np.bool_, category='shading / other attributes')
    update(repr([(mat.name_full, mat.library.filepath if mat.library else None)
                 if mat else None for mat in me.materials]).encode(), 'materials')
    uv_names = set(me.uv_layers.keys())
    colour_names = set(me.color_attributes.keys())
    for attribute in sorted(me.attributes, key=lambda a: a.name):
        if attribute.name.startswith(('.select_', '.uv_select_')):
            continue
        name = attribute.name
        category = ('UVs' if name in uv_names else
                    'Tint / colour attributes' if name in colour_names else
                    'surface roles' if name == 'ps1_surface_role' else
                    'geometry' if name in {'position', '.edge_verts', '.corner_vert', '.corner_edge'} else
                    'materials' if name == 'material_index' else 'shading / other attributes')
        update(repr((name, attribute.domain, attribute.data_type, len(attribute.data))).encode(), category)
        if not attribute.data:
            continue
        # RNA describes both built-in and user attributes, including UV maps,
        # byte/float colours, booleans, integer pairs and vector attributes.
        derived = ({'FLOAT_COLOR': 'color_srgb', 'BYTE_COLOR': 'color'}.get(attribute.data_type)
                   if (both or portable) and name in colour_names else None)
        for prop in attribute.data[0].bl_rna.properties:
            if prop.identifier == 'rna_type' or (portable and prop.identifier == derived):
                continue
            dtype = {'FLOAT': np.float32, 'INT': np.int32, 'BOOLEAN': np.bool_}.get(prop.type)
            if dtype is not None:
                values(attribute.data, prop.identifier, dtype, prop.array_length if prop.is_array else 1,
                       category, prop.identifier == derived)
            elif prop.type in {'STRING', 'ENUM'}:
                update(repr((prop.identifier, [getattr(item, prop.identifier)
                                              for item in attribute.data])).encode(), category)
    # Deform weights are stored on vertices rather than in Mesh.attributes.
    update(weights_repr(me).encode(), 'vertex weights')
    record = h.hexdigest(), {name: part.hexdigest() for name, part in parts.items()}
    if portable_hash is None:
        return record, record
    return record, (portable_hash.hexdigest(), {**record[1], tint: portable_tint.hexdigest()})


def weights_repr(me):
    """repr([[(g.group, g.weight) for g in v.groups] for v in me.vertices]), the text the vertex weights have always
    been hashed as (stored records depend on it), read from a BMesh copy instead of a Python call per vertex: a
    mesh with no deform weights at all (most levels) is that many empty lists, and one with weights lists each
    vertex's (group, weight) pairs in the same order."""
    bm = bmesh.new()
    try:
        bm.from_mesh(me, face_normals=False, vertex_normals=False)
        layer = bm.verts.layers.deform.active
        if layer is None:
            return repr([[]] * len(me.vertices))
        return repr([list(v[layer].items()) for v in bm.verts])
    finally:
        bm.free()


def _implicit_zero(mesh, saved, portable):
    """Edit Mode may drop the optional all-zero face material layer on exit.

    Reconstruct only that representation on a scratch copy. All material slots,
    actual face indices and every other attribute must match the full saved hash.
    """
    if mesh.attributes.get('material_index') is not None or mesh.is_editmode or mesh.shape_keys:
        return False
    copy = mesh.copy()
    try:
        copy.attributes.new('material_index', 'INT', 'FACE')
        return mesh_record(copy, portable=portable)[0] == saved
    finally:
        bpy.data.meshes.remove(copy)


def inspect(curve, target):
    """Scan once, on request. Category hashes explain a refusal; they never authorize a restore.

    Keep the full hash byte-compatible with the preceding safety update. Its
    unchanged bakes can still be replaced even without detailed category records.
    Earlier geometry-only records remain conservatively blocked.
    """
    before = curve.get(BEFORE) if curve is not None else None
    if (not isinstance(before, bpy.types.Mesh) or target is None or target.type != 'MESH'
            or curve.get(INTO) != target):
        return BakeStatus(None, (), 'none')
    # Preserve the copied-guide rule before either full or category checks.
    # A lone holder can keep its history after a rename; a copy starts afresh.
    if curve.get(OWNER) != curve.name and _shared(curve, before):
        return BakeStatus(None, (), 'none')
    # A record with the portable fingerprint is judged by it alone: stored data only, the same on any computer
    portable = _portable(curve)
    if portable is not None:
        fingerprint, parts = mesh_record(target.data, portable=True)
        if fingerprint == portable['fingerprint']:
            return BakeStatus('ready', (), 'matching')
        changes = tuple(name for name in CATEGORIES if parts[name] != portable['parts'][name])
        if changes == ('materials',) and _implicit_zero(target.data, portable['fingerprint'], True):
            return BakeStatus('ready', (), 'matching')
        return BakeStatus('changed', changes, 'detailed' if changes else 'unavailable')
    fingerprint, parts = mesh_record(target.data)
    saved = curve.get(AFTER)
    if fingerprint == saved:
        return BakeStatus('ready', (), 'matching')
    raw = curve.get(DETAILS)
    if raw is None:
        return BakeStatus('changed', (), 'older')
    if not isinstance(raw, str) or len(raw) > 8192:
        return BakeStatus('changed', (), 'unavailable')
    try:
        details = json.loads(raw)
        valid = (isinstance(details, dict) and type(details.get('version')) is int
                 and details['version'] == DETAIL_VERSION
                 and details.get('fingerprint') == saved and isinstance(details.get('parts'), dict)
                 and set(details['parts']) == set(CATEGORIES)
                 and all(isinstance(value, str) and len(value) == 64
                         and all(c in '0123456789abcdef' for c in value) for value in details['parts'].values()))
        if valid:
            changes = tuple(name for name in CATEGORIES if parts[name] != details['parts'][name])
            if changes == ('materials',) and _implicit_zero(target.data, saved, False):
                return BakeStatus('ready', (), 'matching')
            return BakeStatus('changed', changes, 'detailed' if changes else 'unavailable')
    except (TypeError, ValueError, RecursionError):
        pass
    return BakeStatus('changed', (), 'unavailable')


def _portable(curve):
    """The curve's portable record ({'fingerprint', 'parts'}), or None when it has none or it does not read."""
    raw = curve.get(PORTABLE)
    if not isinstance(raw, str) or len(raw) > 8192:
        return None
    try:
        record = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return None
    ok = (isinstance(record, dict) and isinstance(record.get('fingerprint'), str)
          and isinstance(record.get('parts'), dict) and set(record['parts']) == set(CATEGORIES))
    return record if ok else None


def refusal(status, target_name, separate):
    """Explain a blocked replacement and give a route that preserves the current target."""
    if status.changes:
        reason = f'{target_name}: changed since the last bake: {", ".join(status.changes)}.'
        recovery = 'To replace the earlier bake, reopen a matching backup or undo the later mesh edits.'
    elif status.record == 'older':
        reason = (f'{target_name}: this older bake record cannot identify the changes. '
                  'The mesh was edited, or the record predates full mesh checks.')
        recovery = 'Older geometry-only records need a pre-bake backup to replace the earlier bake.'
    else:
        reason = f'{target_name}: the mesh no longer matches its bake record; change details are unavailable.'
        recovery = 'Use a pre-bake backup if you need to replace the earlier bake.'
    return (reason + ' Bake and Join cancelled; the target mesh is untouched. '
            + separate + ' ' + recovery)


def state(curve, target):
    """None: no earlier bake of this curve into `target`. 'ready': there is one and the mesh is exactly as it left
    it, so it can be taken out. 'changed': there is one, but the mesh changed since."""
    return inspect(curve, target).state


def before_mesh(curve):
    return curve.get(BEFORE)


def _shared(curve, before):
    """Another object holds the same record: one of them is a Shift+D copy of the other."""
    return any(ob is not curve and ob.get(BEFORE) == before for ob in bpy.data.objects)


def restore(curve, target):
    """Put `target` back as it was before `curve`'s last bake (call only when state() is 'ready')."""
    before = curve[BEFORE]
    me = target.data
    bm = bmesh.new()
    try:
        bm.from_mesh(before)
        bm.to_mesh(me)
    finally:
        bm.free()
    me.materials.clear()
    for mat in before.materials:
        me.materials.append(mat)
    me.update()


def snapshot(target):
    """A copy of the mesh before a bake; hand it to remember() once the bake has joined."""
    copy = target.data.copy()
    copy.name = target.data.name + ' · before bake'
    return copy


_probes = set()


@contextmanager
def preview_pair(curve, target):
    """Only the private guide and level copies passed by Check Before Baking.

    The check reads the pre-join snapshot to measure changes. Neither copy
    survives the check, so no later operation can replace this scratch bake.
    """
    key = (curve.as_pointer(), target.as_pointer())
    nested = key in _probes
    _probes.add(key)
    try:
        yield
    finally:
        if not nested:
            _probes.discard(key)


def remember(curve, target, before):
    old = curve.get(BEFORE)
    curve[BEFORE] = before
    curve[INTO] = target
    if _probes and (curve.as_pointer(), target.as_pointer()) in _probes:
        return
    (fingerprint, parts), stored = _records(target.data, both=True)
    curve[AFTER] = fingerprint
    curve[OWNER] = curve.name
    curve[DETAILS] = json.dumps({'version': DETAIL_VERSION, 'fingerprint': fingerprint, 'parts': parts},
                               sort_keys=True, separators=(',', ':'))
    fingerprint, parts = stored
    curve[PORTABLE] = json.dumps({'fingerprint': fingerprint, 'parts': parts}, sort_keys=True, separators=(',', ':'))
    if isinstance(old, bpy.types.Mesh) and old != before and old.users == 0:
        bpy.data.meshes.remove(old)


def discard(before):
    """Drop a snapshot that was not used (the bake did not happen)."""
    if isinstance(before, bpy.types.Mesh) and before.users == 0:
        bpy.data.meshes.remove(before)
