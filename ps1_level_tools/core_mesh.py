# SPDX-License-Identifier: GPL-3.0-or-later
"""General mesh helpers shared by the builders: linking and activating objects, the lattice snap, the greybox preview
material, corner Tint, UV maps, meshes from evaluated pieces, and small mesh constructors."""
import bmesh
import bpy
import numpy as np
from mathutils import Matrix
from . import contract
from .core_settings import quantum, resolve_colour_attr_name
from .quad_caps import cap_boundary_loops, loops_for_capping


# ---------------------------------------------------------------------------
# General helpers
# ---------------------------------------------------------------------------

def _link(context, ob):
    coll = context.collection if context.collection else context.scene.collection
    coll.objects.link(ob)
    return ob


def _activate(context, ob):
    for o in context.selected_objects:
        o.select_set(False)
    ob.select_set(True)
    context.view_layer.objects.active = ob


def _to_object_mode(context):
    ob = context.active_object
    if ob is not None and ob.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


def _shade_flat(me):
    me.shade_flat()


def _tri_count(me):
    """Triangles the mesh's faces make: a face of k corners is k - 2 triangles, and every face corner (loop)
    belongs to exactly one face, so the sum over the faces is the loop count less twice the face count. Constant
    time: Object Details draws this on every redraw (it summed every face's size, 1.7 ms on a 50k-face mesh)."""
    n = len(me.polygons)
    if not n:
        return 0
    return len(me.loops) - 2 * n


def _cursor_matrix(context):
    return Matrix.Translation(context.scene.cursor.location)


def _mesh_coords(me):
    n = len(me.vertices)
    co = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    return co.reshape(n, 3).astype(np.float64)


def snap_mesh_to_lattice(me, matrix, q):
    """Snap every vertex so its WORLD position is a multiple of q. Returns the vertices whose stored position changed:
    one already on the lattice is not counted (a difference finer than the mesh's single precision counted, so
    a second snap reported the same moves again), and a mesh with none to move is not written."""
    n = len(me.vertices)
    if q <= 0 or n == 0:
        return 0
    M = np.array(matrix, dtype=np.float64)
    stored = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", stored)
    w = stored.reshape(n, 3).astype(np.float64) @ M[:3, :3].T + M[:3, 3]
    s = np.round(w / q) * q
    if abs(np.linalg.det(M[:3, :3])) < 1e-12:
        return 0            # zero scale on an axis: there is no way back to local space
    Mi = np.linalg.inv(M)
    back = (s @ Mi[:3, :3].T + Mi[:3, 3]).astype(np.float32).ravel()
    moved = int((back.reshape(n, 3) != stored.reshape(n, 3)).any(axis=1).sum())
    if moved:
        me.vertices.foreach_set("co", back)
        me.update()
    return moved


def lattice_for_all(me, matrices, q):
    """Whether one mesh can sit on the lattice under each of `matrices` (the objects sharing it): snapped under the
    first, as snap_mesh_to_lattice does, every vertex is within a fiftieth of a step of the lattice under the others
    too. Linked duplicates moved whole lattice steps apart, or turned square to each other, are; others are not."""
    n = len(me.vertices)
    M = np.array(matrices[0], dtype=np.float64)
    if q <= 0 or n == 0 or len(matrices) < 2 or abs(np.linalg.det(M[:3, :3])) < 1e-12:
        return True
    stored = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", stored)
    w = stored.reshape(n, 3).astype(np.float64) @ M[:3, :3].T + M[:3, 3]
    local = (np.round(w / q) * q - M[:3, 3]) @ np.linalg.inv(M[:3, :3]).T
    for matrix in matrices[1:]:
        N = np.array(matrix, dtype=np.float64)
        steps = (local @ N[:3, :3].T + N[:3, 3]) / q
        if np.abs(steps - np.round(steps)).max() > 0.02:
            return False
    return True


PREVIEW_MATERIAL = "PS1_Untextured_AtlasPreview"
PREVIEW_VERSION = 2       # 2: grey x Tint (x2 in PS1 encoding), as before, so vertex colours show; 1: flat grey


def ensure_preview_material(attr_name, encoding):
    """A shared greybox material per attribute/encoding: 0.8 grey x Tint (x2 when PS1-encoded) into an Emission, so
    neutral Tint shows plain grey and baked or painted vertex colours show as they will in the game. The add-on's own
    preview made by 2.17 or 2.18 (flat grey) stays unchanged; new assignments use a separate current material."""
    attr_name = attr_name or "Tint"
    double = encoding == 'PS1'
    # Different scenes (or imported pieces) can use different Tint names and encodings. Never retarget the
    # material already used by another piece, and never claim an artist's material just because its name matches.
    def matches(mat):
        return (mat is not None and mat.library is None and mat.get('ps1_preview') == PREVIEW_VERSION
                and mat.get('ps1_tint_attr') == attr_name and bool(mat.get('ps1_x2')) == double)

    old = bpy.data.materials.get(PREVIEW_MATERIAL)
    if matches(old):
        return old  # the common case stays a single lookup, even in a file with many materials
    mat = next((m for m in bpy.data.materials if matches(m)), None)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(PREVIEW_MATERIAL)
    contract.enable_nodes(mat)
    nt = mat.node_tree
    if nt is not None:
        nt.nodes.clear()
        out = nt.nodes.new('ShaderNodeOutputMaterial')
        out.location = (400, 0)
        em = nt.nodes.new('ShaderNodeEmission')
        em.location = (200, 0)
        vc = nt.nodes.new('ShaderNodeVertexColor')
        vc.layer_name = attr_name or "Tint"
        vc.location = (-250, 0)
        sc = nt.nodes.new('ShaderNodeVectorMath')
        sc.operation = 'SCALE'
        sc.location = (0, 0)
        sc.inputs['Scale'].default_value = 0.8 * (2.0 if encoding == 'PS1' else 1.0)
        nt.links.new(vc.outputs['Color'], sc.inputs['Vector'])
        nt.links.new(sc.outputs['Vector'], em.inputs['Color'])
        nt.links.new(em.outputs['Emission'], out.inputs['Surface'])
    mat.diffuse_color = (0.8, 0.8, 0.8, 1.0)
    mat.use_backface_culling = False
    mat['ps1_preview'] = PREVIEW_VERSION
    mat['ps1_tint_attr'] = attr_name or "Tint"
    mat['ps1_x2'] = encoding == 'PS1'
    from . import tint_kind
    tint_kind.read_through(mat)     # a byte Tint shows by its stored value when the file's kind is Byte
    return mat


def write_vertex_colours(me, light_rgb, name="Tint", multiply=False, encoding='PS1', per_corner=False):
    """light_rgb: one (r, g, b) per vertex where 1.0 means 'lit at neutral' (per_corner=True: one per loop).

    PS1 encoding stores light * 0.5 (the x2 modulate: 0.5 = unchanged texture, the
    corpus's 127/128). multiply=True multiplies into the existing values instead.
    New attributes are FLOAT_COLOR on the CORNER domain, like the Spyro-Scope importer.
    Per-corner light written to a POINT layer is averaged over each vertex's corners.
    """
    if per_corner:
        light = np.asarray(light_rgb, dtype=np.float64).reshape(-1, 3)
        attr = me.color_attributes.get(name or resolve_colour_attr_name(me))
        if attr is not None and attr.domain == 'POINT':
            vi = np.empty(len(me.loops), dtype=np.int32)
            me.loops.foreach_get("vertex_index", vi)
            acc = np.zeros((len(me.vertices), 3))
            cnt = np.zeros(len(me.vertices))
            np.add.at(acc, vi, light)
            np.add.at(cnt, vi, 1)
            light_rgb = acc / np.maximum(cnt, 1)[:, None]
        else:
            return _write_corner_colours(me, light, name, multiply, encoding)
    return _write_colours(me, light_rgb, name, multiply, encoding)


def _write_corner_colours(me, light, name, multiply, encoding):
    """Per-loop light into a CORNER layer (made if missing)."""
    name = name or resolve_colour_attr_name(me)
    scale = 0.5 if encoding == 'PS1' else 1.0
    attr = me.color_attributes.get(name)
    if attr is not None and attr.domain != 'CORNER':
        me.color_attributes.remove(attr)
        attr = None
    old = None
    if attr is None:
        from . import tint_kind
        attr = tint_kind.new_tint(me, name)
    else:
        old = _stored_colours(attr, len(me.loops))
    _store_light(attr, old, light, multiply, scale)
    _activate_colour(me, attr)
    return attr


def _stored_colours(attr, count):
    """The (count, 4) colours a colour layer holds, as written (`color`, or `color_srgb` for a byte layer)."""
    old = np.empty(count * 4, dtype=np.float32)
    attr.data.foreach_get("color" if attr.data_type == 'FLOAT_COLOR' else "color_srgb", old)
    return old.reshape(count, 4)


def _store_light(attr, old, light, multiply, scale):
    """Light into the layer: times its `old` colours with `multiply`, else as `light * scale`. The alpha it had stays:
    a port's or Sprotile's byte Tint holds a painted alpha, which a bake has no light for (a new layer's is 1)."""
    count = len(light)
    rgb = old[:, :3] * light if multiply and old is not None else light * scale
    out = np.ones((count, 4), dtype=np.float32)
    out[:, :3] = np.clip(rgb, 0.0, 1.0)
    if old is not None:
        out[:, 3] = old[:, 3]
    attr.data.foreach_set("color" if attr.data_type == 'FLOAT_COLOR' else "color_srgb", out.ravel())


def _activate_colour(me, attr):
    ca = me.color_attributes
    ca.active_color_name = attr.name
    ca.default_color_name = attr.name
    ca.active_color = attr


def _write_colours(me, light_rgb, name="Tint", multiply=False, encoding='PS1'):
    """Per-vertex light (see write_vertex_colours)."""
    name = name or resolve_colour_attr_name(me)
    scale = 0.5 if encoding == 'PS1' else 1.0
    attr = me.color_attributes.get(name)
    if attr is not None and attr.domain not in {'CORNER', 'POINT'}:
        me.color_attributes.remove(attr)
        attr = None
    made = attr is None
    if made:
        from . import tint_kind
        attr = tint_kind.new_tint(me, name)

    if attr.domain == 'POINT':
        index_of = np.arange(len(me.vertices))
    else:
        index_of = np.empty(len(me.loops), dtype=np.int32)
        me.loops.foreach_get("vertex_index", index_of)
    light = np.asarray(light_rgb, dtype=np.float64).reshape(-1, 3)[index_of]
    _store_light(attr, None if made else _stored_colours(attr, len(index_of)), light, multiply, scale)
    _activate_colour(me, attr)
    return attr


def read_vertex_colours(me, name, srgb=False):
    """Per-vertex colour as stored (0-1), averaged over corners. None if missing.

    srgb=True reads float attributes through Blender's sRGB conversion - needed for colours the
    OBJ importer linearised on the way in."""
    attr = me.color_attributes.get(name)
    if attr is None or not len(me.vertices):
        return None
    field = "color" if attr.data_type == 'FLOAT_COLOR' and not srgb else "color_srgb"
    vals = np.empty(len(attr.data) * 4, dtype=np.float32)
    attr.data.foreach_get(field, vals)
    vals = vals.reshape(-1, 4)[:, :3].astype(np.float64)
    if attr.domain == 'POINT':
        return vals
    vi = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", vi)
    acc = np.zeros((len(me.vertices), 3))
    cnt = np.zeros(len(me.vertices))
    np.add.at(acc, vi, vals)
    np.add.at(cnt, vi, 1)
    cnt[cnt == 0] = 1
    return acc / cnt[:, None]


def _copy_placement(src, dst):
    """Place dst exactly where src is, keeping src's parent so shear from a non-uniformly
    scaled parent survives (setting matrix_world alone would drop it). dst.matrix_world reads src's world matrix at
    once, parented or not."""
    if src.parent is not None:
        dst.parent = src.parent
        dst.parent_type = src.parent_type
        if src.parent_type == 'BONE':
            dst.parent_bone = src.parent_bone
        dst.matrix_parent_inverse = src.matrix_parent_inverse.copy()
        # matrix_world first, then the exact basis (which leaves matrix_world as set): a new object's world matrix is
        # otherwise the identity until the depsgraph next runs, and the bake's cap, snap and roles read it before then
        # (a parented piece's copy was snapped and capped in its parent's space)
        dst.matrix_world = src.matrix_world.copy()
        dst.matrix_basis = src.matrix_basis.copy()
    else:
        dst.matrix_world = src.matrix_world.copy()


def _scale_problem(ob):
    """(error, warning) about a source's world scale. Generators measure tiles in the source's
    own space, so a scaled source (or one under a scaled parent) scales every tile size."""
    M = ob.matrix_world
    if abs(M.to_3x3().determinant()) < 1e-12:
        return (f"'{ob.name}' has zero scale on an axis. Reset or apply its scale (Ctrl+A) first", None)
    sc = M.to_scale()
    if any(abs(abs(c) - 1.0) > 1e-3 for c in sc):
        return (None, f"'{ob.name}' is scaled ({sc.x:.3g}, {sc.y:.3g}, {sc.z:.3g}) by itself or its parent, so "
                      "tile sizes are scaled too. Apply Scale (Ctrl+A), or unparent, for exact tile sizes")
    return (None, None)


def select_uv_maps(me, source=None):
    """Give a mesh made from evaluated geometry an active and a render UV map, the source's choice where it has one
    (its own data's maps), else UVMap, else the first. Blender 5.2 flags the UV map of geometry made by nodes for
    rendering only, not as the active map, and the OBJ exporter and the UV editor read only the active one: a bake
    without this lost its UVs on export. A choice already made is kept."""
    layers = me.uv_layers
    if not layers:
        return
    source_layers = getattr(getattr(source, 'data', None), 'uv_layers', ())
    if layers.active is None:
        source_active = getattr(source_layers, 'active', None)
        chosen = layers.get(source_active.name) if source_active else None
        layers.active = chosen or layers.get('UVMap') or layers[0]
    if not any(layer.active_render for layer in layers):
        source_render = next((layer for layer in source_layers if layer.active_render), None)
        chosen = layers.get(source_render.name) if source_render else None
        (chosen or layers.active).active_render = True


def mesh_from_evaluated(ob, depsgraph, preserve_all_data_layers=False):
    """A new mesh of an object's evaluated geometry (modifiers, geometry nodes, a curve's fill), its UV maps selected
    (select_uv_maps), and, when the scene's Atlas Material is a picture of many tiles, its faces that would show the
    whole picture put on the Default Tile. Every bake makes its mesh with this."""
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(depsgraph), preserve_all_data_layers=preserve_all_data_layers,
                                         depsgraph=depsgraph)
    select_uv_maps(me, ob)
    # Set Material can leave unused slots on Geometry Nodes output. On a PS1
    # live piece's copy, collapse them only when every face already uses the same
    # material; mixed user materials and the source object remain untouched.
    from . import live_refresh
    if me.polygons and any(mod.type == 'NODES' and mod.show_viewport and live_refresh.is_ps1_group(mod.node_group)
                           for mod in ob.modifiers):
        used = {me.materials[p.material_index] if p.material_index < len(me.materials) else None
                for p in me.polygons}
        if len(used) == 1 and None not in used:
            chosen = next(iter(used))
            me.materials.clear()
            me.materials.append(chosen)
            from .guards import safe_foreach_material_index
            safe_foreach_material_index(me)
    from . import spyro_material, tint_kind
    spyro_material.start_on_default_tile(me, ob=ob)
    if tint_kind.is_byte():
        tint_kind.conform(me, resolve_colour_attr_name(me))     # a piece the stage could not reach (hand-edited)
    return me


def bake_object_to_mesh(context, ob, suffix="_mesh", hide_source=True, snap=False, cap=False, mesh=None):
    """Evaluate an object (modifiers, geometry nodes, curve) into a NEW mesh object. `mesh`: its evaluated mesh, made
    already (mesh_from_evaluated, preserve_all_data_layers=True)."""
    if mesh is None:
        mesh = mesh_from_evaluated(ob, context.evaluated_depsgraph_get(), preserve_all_data_layers=True)
    me = mesh
    me.name = ob.name + suffix
    new_ob = bpy.data.objects.new(ob.name + suffix, me)
    _copy_placement(ob, new_ob)
    for coll in (ob.users_collection or (context.scene.collection,)):
        coll.objects.link(new_ob)
    if cap:
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            made = []
            cap_boundary_loops(bm, loops_for_capping(bm, None, new_ob.matrix_world, 64), new_ob.matrix_world, made=made)
            if made:
                from . import finish_ops
                caps = [finish_ops._Cap(loop, faces, 'grid', new_ob.matrix_world, None) for loop, faces in made]
                finish_ops._paint_caps(context, new_ob, bm, caps)
            bm.to_mesh(me)
        finally:
            bm.free()
    if snap:
        snap_mesh_to_lattice(me, new_ob.matrix_world, quantum(context))
    if hide_source:
        ob.select_set(False)
        ob.hide_set(True)
        ob.hide_render = True
    return new_ob


# ---------------------------------------------------------------------------
# Shared mesh helpers (rooms, planner, authoring)
# ---------------------------------------------------------------------------


def _mesh_from(verts, faces, name, roles=None):
    bm = bmesh.new()
    bvs = [bm.verts.new(v) for v in verts]
    rl = bm.faces.layers.int.new('ps1_surface_role') if roles else None
    for k, f in enumerate(faces):
        try:
            nf = bm.faces.new([bvs[i] for i in f])
            if rl is not None:
                nf[rl] = contract.ROLES.index(roles[k])
        except ValueError:
            pass
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


def total_guess(pts):
    return max(sum((b - a).length for a, b in zip(pts, pts[1:])), 1e-9)
