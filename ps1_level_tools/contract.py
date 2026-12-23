# SPDX-License-Identifier: GPL-3.0-or-later
"""The one contract every PS1 Level Tools generator follows.

1. A generator button makes a NEW object. Its source (curve, spine, markers) is hidden,
   never deleted. F9 tweaks the result immediately.
2. The output remembers which tool made it, from what, with which settings (its recipe).
   Select it later and press Rebuild from Recipe: the same tool runs again with those
   settings (F9 works again) and the old version - with any hand edits - is hidden, kept.
3. Every output carries face ROLES (grass, rock, paving, floor, mouth, exterior, water,
   shore) as materials and a 'ps1_surface_role' face attribute, PORTS (port_* vertex
   groups on open edges, for joining), and a BASELINE snapshot so a correction bundle
   can compare the generated draft with your edited version. Ground also carries a
   'ps1_band' face attribute (0 surface, 1 crest, 2 face, 3 foot course) for texture flow.
4. Tint is lighting only (0.5 = PS1 neutral). The role colour lives in the material, so
   swapping in an atlas material later never double-tints.
"""
import json
import re
import uuid

import bmesh
import bpy

from .guards import safe_foreach_material_index
from .package import core

def enable_nodes(mat):
    """A material's node tree. Blender 5 always has one (use_nodes is deprecated, removed in 6.0)."""
    return mat.node_tree


ROLES = ['grass', 'rock', 'paving', 'floor', 'mouth', 'exterior', 'water', 'shore']
ROLE_HELP = {
    'grass': "walkable ground and tops",
    'rock': "walls, cliff faces, cheek walls",
    'paving': "stairs, caps, built surfaces",
    'floor': "cave floors, basin beds",
    'mouth': "cave throat rings",
    'exterior': "outside skins and backdrops",
    'water': "water surfaces",
    'shore': "banks that run into water",
}
ROLE_RGB = {
    'grass': (0.47, 0.64, 0.32), 'rock': (0.64, 0.57, 0.49), 'paving': (0.80, 0.76, 0.68),
    'floor': (0.52, 0.46, 0.40), 'mouth': (0.60, 0.51, 0.43), 'exterior': (0.55, 0.52, 0.44),
    'water': (0.34, 0.56, 0.84), 'shore': (0.74, 0.66, 0.48),
}
OUTPUT_VERSION = '2.2.0'


# ---------------------------------------------------------------------------
# Recipes and rebuild
# ---------------------------------------------------------------------------

_SKIP = {'rna_type', 'filepath', 'filter_glob', 'directory', 'files', 'check_existing', 'rebuild', 'ps1_adjust'}

# Every generator carries this hidden flag. Only the Rebuild from Recipe button sets it, so a
# normal press never turns into a rebuild just because an earlier output happens to be active.
REBUILD_DOC = "Set by Rebuild from Recipe: re-run on the active output's recorded sources"


def rebuild_prop():
    from bpy.props import BoolProperty
    return BoolProperty(name="Rebuild", default=False, options={'HIDDEN', 'SKIP_SAVE'}, description=REBUILD_DOC)


def op_recipe(op):
    # Instance bl_rna can describe the generic Operator wrapper (it did in Blender 5.1).
    # The actual tool settings live on its OperatorProperties RNA container.
    props = getattr(op, 'properties', op)
    out = {}
    for p in props.bl_rna.properties:
        k = p.identifier
        if k in _SKIP or k.startswith('bl_') or p.is_readonly:
            continue
        if p.type in {'POINTER', 'COLLECTION'}:
            continue
        v = getattr(props, k)
        if hasattr(v, '__len__') and not isinstance(v, str):
            v = list(v)
        out[k] = v
    return out


def op_id(x):
    """'ps1.build_ground' whether given that, 'PS1_OT_build_ground', a class or an instance."""
    if not isinstance(x, str):
        x = getattr(type(x), 'bl_idname', None) or getattr(x, 'bl_idname', '')
    if '_OT_' in x:
        a, b = x.split('_OT_', 1)
        return a.lower() + '.' + b
    return x


def is_output_of(ob, op):
    return ob is not None and ob.get('ps1_op') == op_id(op)


def previous_output(context, op):
    """The active object when this run is a rebuild of it, else None. Given an operator
    instance, only a run started by Rebuild from Recipe (op.rebuild) counts."""
    ob = context.active_object
    if not is_output_of(ob, op):
        return None
    if not isinstance(op, str) and hasattr(op, 'rebuild') and not op.rebuild:
        return None
    return ob


_UIDS = {'key': None, 'index': {}}


def _uid_index():
    """{source id: the objects carrying it, in file order}, rebuilt once the scene changes (scene_index) or an
    object is added or removed."""
    from . import scene_index
    key = (scene_index.generation(), len(bpy.data.objects))
    if _UIDS['key'] != key:
        index = {}
        for o in bpy.data.objects:
            value = o.get('ps1_uid')
            if value and isinstance(value, str):
                index.setdefault(value, []).append(o)
        _UIDS['index'], _UIDS['key'] = index, key
    return _UIDS['index']


def stamped(uid):
    """The objects whose source id is `uid`, in file order, for drawing and polls: from the index while the scene
    stays the same (each still checked to carry it); when it lists none, every object is checked, as operators do."""
    if isinstance(uid, str):
        try:
            found = [o for o in _uid_index().get(uid, ()) if o.get('ps1_uid') == uid]
        except ReferenceError:              # an object removed since: build it again next time
            _UIDS['key'] = None
            found = None
        if found:
            return found
    return [o for o in bpy.data.objects if o.get('ps1_uid') == uid]


def _resolve(name, uid, write=True):
    """Resolve a source by identity first, recovering only unambiguous missing stamps.

    Duplicating an object also copies its UID. Never pick an arbitrary duplicate
    when the recorded name no longer identifies the original.

    write=False (drawing, polls, which may not change the file): the same object, found through the source id
    index, without stamping a recovered source.
    """
    if not name and not uid:
        return None
    exact = bpy.data.objects.get(name) if name else None
    if uid:
        matches = [o for o in bpy.data.objects if o.get('ps1_uid') == uid] if write else stamped(uid)
        if exact is not None and exact in matches:
            return exact
        if len(matches) == 1:
            return matches[0]
        if matches:
            return None
    if exact is not None:
        if not uid or not exact.get('ps1_uid'):
            if uid and write:
                exact['ps1_uid'] = uid
                exact['ps1_uid_owner'] = exact.name
            return exact
        # A different stamped object took the name; its identity must be respected.
        return None
    if name:
        suffix = re.compile(re.escape(name) + r'\.\d{3,}$')
        matches = [o for o in bpy.data.objects if suffix.fullmatch(o.name)
                   and not o.get('ps1_uid')]
        if len(matches) == 1:
            recovered = matches[0]
            if uid and write:
                recovered['ps1_uid'] = uid
                recovered['ps1_uid_owner'] = recovered.name
            return recovered
    return None


def recorded_sources(ob, write=True):
    """The objects ob was built from. write=False for drawing and polls (see _resolve)."""
    if ob is None:
        return []
    names = json.loads(ob.get('ps1_sources', '[]'))
    uids = json.loads(ob.get('ps1_source_uids', '[]'))
    out = []
    for i, n in enumerate(names):
        o = _resolve(n, uids[i] if i < len(uids) else None, write)
        if o is not None:
            out.append(o)
    return out


def source_problem(context, ob, write=True):
    """Why ob's recorded sources can't be rebuilt from, or None. write=False for drawing and polls."""
    names = json.loads(ob.get('ps1_sources', '[]'))
    uids = json.loads(ob.get('ps1_source_uids', '[]'))
    for i, n in enumerate(names):
        o = _resolve(n, uids[i] if i < len(uids) else None, write)
        if o is None:
            return (f"'{n}', which this was built from, could not be resolved uniquely. "
                    "Check for a deleted source or duplicate source IDs, then build from the intended source")
        if o.name not in context.view_layer.objects:
            return (f"'{o.name}', which this was built from, is in a collection that's excluded from the "
                    "view layer. Tick its collection in the Outliner, then rebuild")
    return None


def in_view_layer(o):
    try:
        return o.name in bpy.context.view_layer.objects
    except (AttributeError, ReferenceError):
        return False


def reveal(obs):
    for o in obs:
        if in_view_layer(o):
            o.hide_set(False)
        o.hide_render = False


def rebuild_poll(context, idname):
    # let the button run whenever an output is active: execute() explains any missing source,
    # which a greyed-out button can't
    return is_output_of(context.active_object, idname)


def _shared_placement(objects, scene):
    """Whether hiding/removing these objects would alter another placement or asset."""
    objects = set(objects)
    if any(o.library or o.asset_data or any(s != scene for s in o.users_scene)
           for o in objects):
        return True
    # A containing collection may be instanced, including through a parent collection.
    for collection in bpy.data.collections:
        if collection.asset_data and any(o in objects for o in collection.all_objects):
            return True
    for ob in bpy.data.objects:
        collection = ob.instance_collection
        if ob not in objects and collection is not None and any(o in objects for o in collection.all_objects):
            return True
    return False


def retire(previous):
    """Hide an older version; never delete it or hide shared placements from rendering."""
    if previous is not None:
        if in_view_layer(previous):
            previous.select_set(False)
            previous.hide_set(True)
        # hide_render is global: changing it also hides collection instances and other
        # scenes. Local viewport hiding is safe; leave those shared renders intact.
        if not _shared_placement([previous, *previous.children_recursive], bpy.context.scene):
            previous.hide_render = True


def shared_placement(objects, scene=None):
    """Public form of _shared_placement: whether these objects also appear in another scene,
    a collection instance, an asset or a linked library."""
    return _shared_placement(objects, scene or bpy.context.scene)


# ---- ground and its water surface ----------------------------------------------------------
# The pair records each other as object references (they follow renames) plus the names, which
# older files and the Object Details label use. A link only counts when it points both ways, so
# an unrelated object that later takes the old name is never treated as this ground's water.

def link_water(ground, water):
    ground['ps1_water'] = water.name
    water['ps1_water_of'] = ground.name
    ground['ps1_water_object'] = water
    water['ps1_water_owner'] = ground


def water_of(ground):
    """The water surface built with this ground, or None. Never matched on a name alone."""
    if ground is None:
        return None
    water = ground.get('ps1_water_object')
    if isinstance(water, bpy.types.Object):
        return water if water.get('ps1_water_owner') == ground else None
    # Files from before 2.9 store names only: accept the named object only when it names this
    # ground back and has not been linked to another ground since.
    name = ground.get('ps1_water', '')
    water = bpy.data.objects.get(name) if name else None
    if (water is not None and water is not ground and water.get('ps1_water_of') == ground.name
            and not isinstance(water.get('ps1_water_owner'), bpy.types.Object)):
        return water
    return None


def recipe_button(layout, ob, text="Rebuild from Recipe"):
    idname = ob.get('ps1_op')
    if not idname:
        return
    mod, name = idname.split('.')
    try:
        getattr(getattr(bpy.ops, mod), name).get_rna_type()
    except (AttributeError, KeyError):
        layout.label(text=f"Made by {idname} (not available)", icon='ERROR')
        return
    op = layout.operator(idname, text=text, icon='FILE_REFRESH')
    for k, v in json.loads(ob.get('ps1_recipe', '{}')).items():
        try:
            setattr(op, k, v)
        except (AttributeError, TypeError, ValueError):
            pass
    if hasattr(op, 'rebuild'):
        op.rebuild = True


# ---------------------------------------------------------------------------
# Roles, materials, ports, baseline
# ---------------------------------------------------------------------------


def classify_by_slope(me, top='grass', wall='rock', under='exterior', matrix=None):
    """A role per face by its slope: `top` where the normal's z is over 0.7, `under` below -0.7, else `wall`. matrix:
    the object's world matrix, to read the way each face faces in the world (a turned, upside-down or mirrored piece);
    without it, the mesh's own normals."""
    nm = None if matrix is None else matrix.to_3x3().inverted_safe().transposed()    # edit_common.normal_matrix
    out = []
    for p in me.polygons:
        z = p.normal.z if nm is None else (nm @ p.normal).normalized().z
        out.append(top if z > 0.7 else (under if z < -0.7 else wall))
    return out


def role_names(ob):
    """The role names an object's ps1_surface_role values index. Live pieces write ROLES indices from their node
    groups and only a bake records the table on the object (an applied or converted live piece never gets one), so
    a missing table reads as ROLES, as set_roles reads an existing attribute."""
    raw = ob.get('ps1_surface_roles')
    if raw is None:
        return list(ROLES)
    try:
        roles = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return roles if isinstance(roles, list) else []


CLICK_THROUGH = 'ps1_click_through'


def click_through(ob, on):
    """Blender 5.2: water lets clicks, snapping and depth picks pass to the ground under it (hide_surface_pick), so
    selecting or snapping to the bank or the bed works through it. Only this add-on's own setting is undone: an
    object the user made click-through stays so."""
    if on:
        if not ob.hide_surface_pick:
            ob.hide_surface_pick = True
            ob[CLICK_THROUGH] = True
    elif ob.get(CLICK_THROUGH):
        ob.hide_surface_pick = False
        del ob[CLICK_THROUGH]


def is_water_object(ob):
    """A separate water surface this add-on made: Build Ground or the Planner's water, Sink Pool's, a river's."""
    if ob.get('ps1_water_owner') is not None or ob.get('ps1_water_of') or ob.get('ps1_water_of_edit') \
            or ob.get('ps1_river_water'):
        return True
    return bool(ob.get('ps1_companion_of')) and ob.name.endswith('_water')


def set_roles(context, ob, roles):
    """roles: one role name per face (or None to keep an existing ps1_surface_role attribute)."""
    me = ob.data
    st = context.scene.ps1_settings
    if roles is None:
        attr = me.attributes.get('ps1_surface_role')
        if attr is None:
            roles = classify_by_slope(me)
        else:
            vals = [0] * len(me.polygons)
            attr.data.foreach_get('value', vals)
            roles = [ROLES[v] if 0 <= v < len(ROLES) else 'rock' for v in vals]
    attr = me.attributes.get('ps1_surface_role')
    if attr is not None and (attr.domain != 'FACE' or attr.data_type != 'INT'):
        me.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = me.attributes.new('ps1_surface_role', 'INT', 'FACE')
    attr.data.foreach_set('value', [ROLES.index(r) for r in roles])
    ob['ps1_surface_roles'] = json.dumps(ROLES)
    click_through(ob, bool(roles) and all(r == 'water' for r in roles))
    # Role materials only replace the plain previews (and the one built into Spline Shapes before their version 9);
    # a user's own materials stay.
    own = [m for m in me.materials if m is not None
           and not m.name.startswith(('PS1_Untextured', 'PS1 Role:', 'PS1 Spline Preview '))]
    if own or (st.atlas_material is not None and st.atlas_material in list(me.materials)):
        return roles
    me.materials.clear()
    if st.atlas_material is not None:
        me.materials.append(st.atlas_material)
        safe_foreach_material_index(me)
        return roles
    # A fresh file without an atlas gets one neutral preview, not a colour per role.
    # Keep the role attribute for assigning atlas tiles when an image is chosen.
    me.materials.append(core().ensure_preview_material(st.colour_attr, st.encoding))
    safe_foreach_material_index(me)
    return roles


def boundary_loops_idx(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    loops = core().boundary_loops(bm)
    out = [[v.index for v in L] for L in loops]
    bm.free()
    return out


def set_ports(ob, ports=None):
    for vg in [g for g in ob.vertex_groups if g.name.startswith('port_')]:
        ob.vertex_groups.remove(vg)
    ports = dict(ports or {})
    covered = set(i for v in ports.values() for i in v)
    k = 1
    for L in sorted(boundary_loops_idx(ob.data), key=len, reverse=True):
        if set(L) <= covered:
            continue
        ports[f'open_{k}'] = L
        k += 1
    for name, idx in ports.items():
        if idx:
            ob.vertex_groups.new(name='port_' + name).add(list(idx), 1.0, 'REPLACE')
    return ports


def stamp(context, ob, op, sources=(), roles=None, ports=None, previous=None):
    """Make ob a PS1 output: roles, ports, recipe and review baseline."""
    api = core()
    me = ob.data
    roles = set_roles(context, ob, roles)
    from . import spyro_material
    spyro_material.start_on_default_tile(me, context, ob)
    ports = set_ports(ob, ports)
    ob['ps1_op'] = op_id(op)
    ob['ps1_recipe'] = json.dumps(op_recipe(op) if hasattr(op, 'bl_rna') else {}, sort_keys=True)
    sources = [s for s in sources if s is not None]
    from . import identity
    for s in sources:
        if not s.get('ps1_uid'):
            s['ps1_uid'] = uuid.uuid4().hex
            identity.claim(s, 'ps1_uid')
    ob['ps1_sources'] = json.dumps([s.name for s in sources])
    ob['ps1_source_uids'] = json.dumps([s['ps1_uid'] for s in sources])
    ob['ps1_output_version'] = OUTPUT_VERSION
    # review baseline - the same keys the correction-bundle exporter reads
    ob['ps1_piece_id'] = str(uuid.uuid4())
    identity.claim(ob, 'ps1_piece_id')
    ob['ps1_piece_tile'] = api.tile_size(context)
    ob['ps1_piece_raw_per_unit'] = api.raw_scale(context)
    ob['ps1_route'] = '[]'
    ob['ps1_ports'] = json.dumps({k: list(v) for k, v in ports.items()})
    snap = {'vertices': [list(v.co) for v in me.vertices], 'faces': [list(p.vertices) for p in me.polygons]}
    ob['ps1_baseline'] = json.dumps(snap, separators=(',', ':'))
    try:
        from . import geometry
        ob['ps1_review_metrics'] = json.dumps(geometry.audit(snap['vertices'], snap['faces']), sort_keys=True)
    except Exception:  # metrics are informative only
        pass
    if previous is not None:
        ob['ps1_previous_piece'] = previous.get('ps1_piece_id', '')
        retire(previous)
    return ob


def finish_replacement(context, previous, companions=(), force=False):
    """Discard only explicitly superseded outputs, after a successful build.

    retire() must remain hide-only: it is also used for guides and comparisons.
    Protect whole assemblies if any member was explicitly saved or is linked.
    """
    if previous is None or (context.scene.ps1_settings.keep_earlier_builds and not force):
        return False
    roots = list(dict.fromkeys([previous, *companions]))
    children = list(dict.fromkeys(o for root in roots for o in root.children_recursive))
    if any(not o.get('ps1_starter_part') for o in children):
        return False  # Check water companions too: user decorations must keep their parent.
    objects = list(dict.fromkeys([*roots, *children]))
    protected = set(objects)
    if any(o.get('ps1_workshop_saved') for o in objects) or _shared_placement(objects, context.scene):
        return False
    # Recipes store source references as JSON, so Blender's ID user counts cannot
    # detect them. A generated output can itself be the source of a later bake.
    for ob in bpy.data.objects:
        if ob not in protected and ob.get('ps1_sources'):
            if any(source in protected for source in recorded_sources(ob)):
                return False
    # Preserve actual ID references as well: modifiers/constraints use Object
    # users, while Geometry Nodes Object Info and shader coordinates use NodeTree
    # users. Only ordinary scene/collection membership and references inside this
    # assembly are disposable; a node reference must not silently become None.
    users = bpy.data.user_map(subset=protected)
    if any(not isinstance(user, (bpy.types.Scene, bpy.types.Collection)) and user not in protected
           for ob in objects for user in users.get(ob, ())):
        return False
    collections = set(c for o in objects for c in o.users_collection)
    for ob in reversed(objects):
        data = ob.data
        bpy.data.objects.remove(ob, do_unlink=True)
        if isinstance(data, bpy.types.Mesh) and data.users == 0 and not data.use_fake_user:
            bpy.data.meshes.remove(data)
    for collection in collections:
        if collection.get('ps1_starter_library') and not collection.objects and not collection.children:
            bpy.data.collections.remove(collection)
    return True


def summary(ob):
    """(tool label, [role counts]) for the header panel."""
    me = ob.data if ob.type == 'MESH' else None
    counts = {}
    if me is not None:
        attr = me.attributes.get('ps1_surface_role')
        # len(attr.data), not len(me.polygons): in mesh Edit Mode the attribute data is empty
        # until Edit Mode ends, while the polygon count still shows the last Object Mode state.
        if attr is not None and attr.domain == 'FACE' and len(attr.data) == len(me.polygons) and len(attr.data):
            # Counted in numpy, not a Python loop: Object Details draws this on every redraw (3.6 ms on a
            # 50k-face piece before). Roles are listed in the order they first appear, as before.
            import numpy as np
            vals = np.empty(len(attr.data), dtype=np.int32)
            attr.data.foreach_get('value', vals)
            known = (vals >= 0) & (vals < len(ROLES))
            number = np.bincount(vals[known], minlength=len(ROLES))
            seen = [(int(np.argmax(vals == v)), ROLES[v], int(number[v])) for v in np.flatnonzero(number)]
            unknown = len(vals) - int(number.sum())
            if unknown:
                seen.append((int(np.argmax(~known)), '?', unknown))
            for _first, role, n in sorted(seen):
                counts[role] = n
    return counts
