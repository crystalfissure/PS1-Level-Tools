"""Spyro-style atlas material and mesh (`ps1_level_tools/spyro_material.py`).

Spyro Atlas Material builds the shader the original Spyro level blends use: one atlas image (Closest, Repeat)
multiplied by the "Tint" vertex colour and doubled (PS1 2x modulate, so 0.5 grey leaves the texture unchanged),
unlit. It is the one material new pieces use; its Image Texture node is the one Sprotile reads. Roles stay in the
`ps1_surface_role` face attribute, so no per-role materials are needed, and each face shows one tile of the atlas
(the Default Tile and Role Tiles below; live pieces through atlas_tiles). A material the user chose is never
rewired; an image-only atlas material from 2.17 or 2.18 stays unchanged. Running Spyro Atlas Material again
uses a separate Tint-aware material on the intended meshes. An existing Scene Atlas Material and its live tile
UVs stay unchanged unless Use As Scene Atlas is enabled; first setup fills an empty Scene Atlas automatically.

Make Spyro-Style Mesh turns any mesh into that set-up without choosing an atlas: every material
becomes its unlit version (its own picture, or its colour, x Tint x 2), the mesh gets a Tint per corner
(neutral grey, ready for Bake Tint Shading, which puts the lighting in), and n-gons, which the PS1 cannot draw,
are split. The original materials are kept in the file.

Tint is a float colour holding the PS1 value / 255 (0.5 = 128 = neutral; RULEBOOK rule 9), which is what the
shader reads. A byte Tint, as the level files store it (byte 128 = neutral), reads 0.216 through the shader, so
the conversion turns one into a float with the same values.
"""

import os

import bmesh
import bpy
import numpy as np
from bpy.props import StringProperty, BoolProperty, EnumProperty

from . import contract

TINT = "Tint"


def build_spyro_material(image, name=None, colour=None, attr=TINT, double=True, mat=None, atlas_only=False):
    """Return the Spyro-style material for `image` (or, with no image, for a flat `colour`): picture (or colour) x
    `attr` x 2 (x 1 when `double` is off), unlit. Builds into `mat` when given; otherwise rebuilds this file's own
    material of that name, or makes a new one (a material linked from a library is never rewritten)."""
    name = name or (f"Spyro Atlas: {image.name}" if image is not None else "Spyro Colour")
    if mat is None:
        mat = bpy.data.materials.get(name)
        if mat is None or mat.library is not None:
            mat = bpy.data.materials.new(name)
    contract.enable_nodes(mat)
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new('ShaderNodeOutputMaterial')
    out.location = (700, 0)

    if image is not None:
        tex = nt.nodes.new('ShaderNodeTexImage')
        tex.image = image
        tex.interpolation = 'Closest'
        tex.extension = 'REPEAT'
        tex.projection = 'FLAT'
    else:
        tex = nt.nodes.new('ShaderNodeRGB')
        tex.outputs[0].default_value = tuple(colour or (0.8, 0.8, 0.8, 1.0))
        tex.label = "Colour"
        mat.diffuse_color = tuple(colour or (0.8, 0.8, 0.8, 1.0))
    tex.location = (-500, 150)

    if atlas_only and image is not None:
        nt.links.new(tex.outputs[0], out.inputs['Surface'])
        mat.use_backface_culling = True
        mat.surface_render_method = 'DITHERED'
        mat['ps1_spyro_atlas'] = True
        return mat

    tint = nt.nodes.new('ShaderNodeVertexColor')
    tint.layer_name = attr
    tint.label = "Tint"
    tint.location = (-500, -150)

    def mix(blend, loc):
        n = nt.nodes.new('ShaderNodeMix')
        n.data_type = 'RGBA'
        n.blend_type = blend
        n.inputs[0].default_value = 1.0
        n.location = loc
        return n

    mul = mix('MULTIPLY', (-150, 0))      # texture x Tint
    dbl = mix('ADD', (250, 0))            # x + x = the PS1 2x modulate
    nt.links.new(tex.outputs[0], mul.inputs[6])
    nt.links.new(tint.outputs['Color'], mul.inputs[7])
    if double:
        nt.links.new(mul.outputs[2], dbl.inputs[6])
        nt.links.new(mul.outputs[2], dbl.inputs[7])
        nt.links.new(dbl.outputs[2], out.inputs['Surface'])
    else:
        nt.nodes.remove(dbl)
        nt.links.new(mul.outputs[2], out.inputs['Surface'])

    mat.use_backface_culling = True
    mat.surface_render_method = 'DITHERED'
    mat["ps1_spyro_atlas" if image is not None else "ps1_spyro_colour"] = True
    mat["ps1_tint_attr"] = attr
    mat["ps1_x2"] = bool(double)
    if image is None:
        mat["ps1_colour"] = list(colour or (0.8, 0.8, 0.8, 1.0))
    from . import tint_kind
    tint_kind.read_through(mat)     # a byte Tint shows by its stored value when the file's kind is Byte
    return mat


def prepare_mesh(me, mat, attr=TINT, neutral=0.5):
    """One atlas slot, a Tint colour attribute of the file's kind (tint_kind; neutral if new, an existing one converted
    by PS1 value) and a UV map. The Tint is active for export; roles are untouched."""
    from . import tint_kind
    me.materials.clear()
    me.materials.append(mat)
    if me.polygons:
        me.polygons.foreach_set("material_index", [0] * len(me.polygons))
    made = []
    if clear_clash(me, attr):
        made.append(f"'{attr}' renamed (not a corner colour)")
    if me.color_attributes.get(attr) is None:
        # the file's kind, written by PS1 value: 0.5 = the PS1's neutral 128 (the add-on's materials read either kind
        # by its stored value; Bake Tint Shading writes either)
        tint_kind.fill(tint_kind.new_tint(me, attr), neutral)
        made.append("Tint")
    else:
        done = tint_kind.conform(me, attr)
        if done:
            made.append(f"{done} Tint")
    if not me.uv_layers:
        me.uv_layers.new(name="UVMap")
        made.append("UV map")
    show_tint(me, attr)  # FBX's Prioritize Active Color must export the Tint this material reads.
    return made


# ---------------------------------------------------------------------------
# Default tile: one square of the atlas instead of the whole picture

CELL_PX = 64                    # an atlas tile, in pixels (Sprotile's tile size too)
MIN_ATLAS_TILES = 16            # fewer tiles than this is a swatch sheet that faces repeat whole, not an atlas
SQUASHED = 0.1                  # a face whose UVs fill less than this share of their own box shows streaks, not its picture
PINCHED = 1e-5                  # an edge shorter than this share of the box is one point: the picture fans out of it
UNTILED_CELLS = 4               # a face whose UVs run wider than this many tiles (or half the picture), or off it, is not on a tile yet

# Where each surface role starts, (row, column) counted from 1 at the top left of the Giga Atlas (64 x 128 tiles). Read
# from the Giga Atlas notes: the Artisans block sits at (1, 1) and Stone Hill's at (6, 1), so Stone Hill's cell RxC is
# Giga (5 + R, C). Change them under the Atlas Material (Role Tiles); Reset Role Tiles brings these back.
ROLE_TILES = {
    'grass': (3, 8),            # Artisans 3x8, plain grass
    'rock': (4, 10),            # Artisans 4x10, cliff face
    'paving': (2, 2),           # Artisans 2x2, tan flagstone
    'floor': (6, 12),           # Stone Hill 1x12, brown dirt
    'mouth': (4, 11),           # Artisans 4x11, the darker cliff face
    'exterior': (4, 14),        # Artisans 4x14, cliff face
    'water': (8, 1),            # Stone Hill 3x1, still water
    'shore': (7, 15),           # Stone Hill 2x15, sand
}


def atlas_image(mat):
    """The picture a material shows: its first Image Texture node's image, or None."""
    nt = getattr(mat, 'node_tree', None)
    if nt is None:
        return None
    return next((n.image for n in nt.nodes if n.type == 'TEX_IMAGE' and n.image), None)


def atlas_grid(image):
    """(columns, rows) of 64 px tiles in an atlas picture; (1, 1) for a picture of one tile or none."""
    width, height = (image.size[0], image.size[1]) if image is not None else (0, 0)
    return max(1, width // CELL_PX), max(1, height // CELL_PX)


def is_atlas(image):
    """A picture of at least 16 tiles (a level's atlas is 16 x 8, the Giga Atlas 64 x 128). A smaller one is a swatch
    sheet that a face repeats whole, as the Workshop's colour tiles do, and is left as it is."""
    cols, rows = atlas_grid(image)
    return cols * rows >= MIN_ATLAS_TILES


def tile_rects(image, row, col):
    """(u0, v0, du, dv) of tile (row, col), counted from 1 at the top left (the Giga Atlas notes' addressing), inset
    half a texel on every edge so a neighbouring tile never bleeds in. Row and column may be numbers or arrays (one
    tile per face); they are held to the picture's grid."""
    cols, rows = atlas_grid(image)
    col, row = np.clip(col, 1, cols), np.clip(row, 1, rows)
    sized = image is not None and image.size[0] and image.size[1]
    width, height = (image.size[0], image.size[1]) if sized else (cols * CELL_PX, rows * CELL_PX)
    iu, iv = 0.5 / width, 0.5 / height
    return (col - 1) / cols + iu, 1.0 - row / rows + iv, 1.0 / cols - 2 * iu, 1.0 / rows - 2 * iv


def tile_rect(image, row, col):
    """tile_rects for one tile, as four numbers."""
    return tuple(float(v) for v in tile_rects(image, row, col))


def role_tile(st, role):
    """(row, column) a surface role starts on: the one set under Role Tiles, else the built-in table, else None."""
    for entry in st.atlas_role_tiles:
        if entry.role == role:
            return entry.row, entry.col
    return ROLE_TILES.get(role)


def face_tiles(me, st, names=None, by_role=True):
    """(row, column) of the tile each face starts on, an (n, 2) array: the face's surface role's tile when roles are on
    and the mesh has them (`names` are the role names its values index; ROLES when not given), else the Default Tile."""
    tiles = np.tile(np.array([st.atlas_tile_row, st.atlas_tile_col], dtype=np.int32), (len(me.polygons), 1))
    attr = me.attributes.get('ps1_surface_role')
    if not by_role or not st.atlas_role_tiling or attr is None or attr.domain != 'FACE' or attr.data_type != 'INT':
        return tiles
    values = np.empty(len(me.polygons), dtype=np.int32)
    attr.data.foreach_get('value', values)
    names = contract.ROLES if names is None else names
    for index, name in enumerate(names):
        tile = role_tile(st, name)
        if tile is not None:
            tiles[values == index] = tile
    return tiles


def ensure_role_tiles(st, reset=False):
    """The Role Tiles list filled with the built-in table (every role; `reset` also puts changed ones back)."""
    have = {entry.role: entry for entry in st.atlas_role_tiles}
    for role in contract.ROLES:
        entry = have.get(role) or st.atlas_role_tiles.add()
        if role not in have or reset:
            entry.role = role
            entry.row, entry.col = ROLE_TILES[role]


def squashed(points):
    """True when a face's UV corners enclose next to no area: squeezed to a line in any direction (an underside or the
    inside of an arch, seen edge on by a projection from the side), or crossed over like a bow tie. Or one of its
    edges is a single point, where the picture fans out. It would show streaks or a twist, so the tile fitting lays
    such a face flat on its own plane first (tile_uvs and atlas_tiles too)."""
    us, vs = [p[0] for p in points], [p[1] for p in points]
    lo_u, lo_v = min(us), min(vs)
    twice = sum((us[i - 1] - lo_u) * (vs[i] - lo_v) - (us[i] - lo_u) * (vs[i - 1] - lo_v) for i in range(len(us)))
    width, height = max(us) - lo_u, max(vs) - lo_v
    pinched = min(max(abs(us[i] - us[i - 1]), abs(vs[i] - vs[i - 1])) for i in range(len(us)))
    return abs(twice) <= 2 * SQUASHED * width * height or pinched <= PINCHED * max(width, height)


def tile_uvs(me, image, tiles, faces=None, only_untiled=False):
    """Fit each face's UVs onto one tile of the atlas: the face's own UV box becomes the whole tile, its directions kept
    (Spyro's rule: one face, one whole tile; a face whose UVs enclose next to no area is laid flat on its own plane
    first, see squashed). `tiles` is (row, column) for every face, or an (n, 2) array with one tile per face. `faces`
    is a boolean array per polygon (all when None); `only_untiled` leaves faces already on a tile alone (UVs inside the
    picture and no wider than a few tiles), so a layout made by hand or with Sprotile is never redone. Returns the
    number of faces set."""
    count = len(me.polygons)
    if not count or not len(me.loops):
        return 0
    pick = np.ones(count, dtype=bool) if faces is None else np.asarray(faces, dtype=bool)
    if not pick.any():
        return 0
    layer = me.uv_layers.active or me.uv_layers.get('UVMap')
    new_layer = layer is None
    if new_layer:
        layer = me.uv_layers.new(name='UVMap')
    uv = np.empty(len(me.loops) * 2, dtype=np.float32)
    layer.data.foreach_get('uv', uv)
    uv = uv.reshape(-1, 2)
    starts = np.empty(count, dtype=np.int32)
    me.polygons.foreach_get('loop_start', starts)
    totals = np.empty(count, dtype=np.int32)
    me.polygons.foreach_get('loop_total', totals)
    owner = np.repeat(np.arange(count), totals)
    low, high = np.minimum.reduceat(uv, starts, axis=0), np.maximum.reduceat(uv, starts, axis=0)
    span = high - low
    if only_untiled and not new_layer:
        cols, rows = atlas_grid(image)
        wide = (span[:, 0] > min(UNTILED_CELLS / cols, 0.5)) | (span[:, 1] > min(UNTILED_CELLS / rows, 0.5))
        off = (low.min(axis=1) < -1e-4) | (high.max(axis=1) > 1.0 + 1e-4)
        pick = pick & (wide | off)
    if not pick.any():
        return 0
    # a face whose UVs enclose next to no area, or that has an edge pinched to a point (squashed), is laid flat on its
    # own plane instead, so it still shows a whole tile
    after = np.arange(1, len(me.loops) + 1)
    after[starts + totals - 1] = starts
    at0 = (uv - low[owner]).astype(np.float64)
    twice = np.add.reduceat(at0[:, 0] * at0[after, 1] - at0[after, 0] * at0[:, 1], starts)
    pinched = np.minimum.reduceat(np.abs(at0[after] - at0).max(axis=1), starts)
    collapsed = pick & ((np.abs(twice) <= 2 * SQUASHED * span[:, 0].astype(np.float64) * span[:, 1])
                        | (pinched <= PINCHED * span.max(axis=1)))
    if collapsed.any():
        coords = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get('co', coords)
        corner = np.empty(len(me.loops), dtype=np.int32)
        me.loops.foreach_get('vertex_index', corner)
        normals = np.empty(count * 3, dtype=np.float32)
        me.polygons.foreach_get('normal', normals)
        axes = np.array([(1, 2), (0, 2), (0, 1)])[np.abs(normals.reshape(-1, 3)).argmax(axis=1)]
        at = coords.reshape(-1, 3)[corner]
        flat_uv = np.stack([at[np.arange(len(corner)), axes[owner, 0]], at[np.arange(len(corner)), axes[owner, 1]]], axis=1)
        mask = collapsed[owner]
        uv[mask] = flat_uv[mask]
        low, high = np.minimum.reduceat(uv, starts, axis=0), np.maximum.reduceat(uv, starts, axis=0)
        span = high - low
    tiles = np.broadcast_to(np.asarray(tiles, dtype=np.int32), (count, 2))
    u0, v0, du, dv = tile_rects(image, tiles[:, 0], tiles[:, 1])
    flat = span[owner] < 1e-9                       # a face with no width or height shows the middle of the tile
    local = np.where(flat, 0.5, (uv - low[owner]) / np.where(flat, 1.0, span[owner]))
    origin = np.stack([u0, v0], axis=1).astype(np.float32)
    fitted = origin[owner] + local * np.array([du, dv], dtype=np.float32)
    chosen = pick[owner]
    uv[chosen] = fitted[chosen]
    layer.data.foreach_set('uv', uv.ravel())
    me.update()
    return int(pick.sum())


def tile_edit_faces(me, image, st, by_role=False, names=None, only_untiled=False):
    """tile_uvs for the faces selected in an open Edit Mode mesh, `only_untiled` as there. Returns the number of faces
    set."""
    from .edit_common import untiled
    bm = bmesh.from_edit_mesh(me)
    faces = [face for face in bm.faces if face.select]
    if not faces:
        return 0
    new_layer = bm.loops.layers.uv.active is None
    layer = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    role_layer = bm.faces.layers.int.get('ps1_surface_role') if by_role and st.atlas_role_tiling else None
    names = contract.ROLES if names is None else names
    done = 0
    for face in faces:
        if only_untiled and not new_layer and not untiled(face, layer, image):
            continue
        row, col = st.atlas_tile_row, st.atlas_tile_col
        if role_layer is not None and 0 <= face[role_layer] < len(names):
            row, col = role_tile(st, names[face[role_layer]]) or (row, col)
        u0, v0, du, dv = tile_rect(image, row, col)
        uvs = [loop[layer].uv for loop in face.loops]
        lo_u, hi_u = min(p.x for p in uvs), max(p.x for p in uvs)
        lo_v, hi_v = min(p.y for p in uvs), max(p.y for p in uvs)
        if squashed(uvs):               # laid flat on its own plane (as tile_uvs does)
            axis = max(range(3), key=lambda i: abs(face.normal[i]))
            a, b = ((1, 2), (0, 2), (0, 1))[axis]
            for p, loop in zip(uvs, face.loops):
                p.x, p.y = loop.vert.co[a], loop.vert.co[b]
            lo_u, hi_u = min(p.x for p in uvs), max(p.x for p in uvs)
            lo_v, hi_v = min(p.y for p in uvs), max(p.y for p in uvs)
        for p in uvs:
            p.x = u0 + (0.5 if hi_u - lo_u < 1e-9 else (p.x - lo_u) / (hi_u - lo_u)) * du
            p.y = v0 + (0.5 if hi_v - lo_v < 1e-9 else (p.y - lo_v) / (hi_v - lo_v)) * dv
        done += 1
    bmesh.update_edit_mesh(me, loop_triangles=False, destructive=False)
    return done


def _replace_mesh(ob, mesh):
    """Move an object to a copy of its mesh, keeping its object-linked material slots."""
    overrides = [(i, slot.material) for i, slot in enumerate(ob.material_slots) if slot.link == 'OBJECT']
    ob.data = mesh
    for i, mat in overrides:
        ob.material_slots[i].link = 'OBJECT'
        ob.material_slots[i].material = mat


def start_on_default_tile(me, context=None, ob=None, mat=None):
    """A mesh that uses the scene's Atlas Material (a picture of more than one tile) starts with every face on it that
    still shows the whole picture on a tile instead: its surface role's, or the Default Tile's. Faces with another
    material keep their UVs (they belong to that material's picture), as the live preview does (atlas_tiles). Does
    nothing when the setting is off, the mesh does not use the Atlas Material, or the picture is under 16 tiles (a
    swatch sheet). `ob` names the roles its ps1_surface_role values index. `mat` optionally targets an assigned
    material instead of the scene atlas, without changing scene settings. Returns the number of faces set."""
    context = context or bpy.context
    st = context.scene.ps1_settings
    mat = mat if mat is not None else st.atlas_material
    slots = [i for i, m in enumerate(me.materials) if m == mat] if mat is not None else []
    if not st.atlas_start_tile or not slots:
        return 0
    image = atlas_image(mat)
    if image is None or not is_atlas(image):
        return 0
    faces = None
    if len(slots) != len(me.materials) and len(me.polygons):
        index = np.empty(len(me.polygons), dtype=np.int32)
        me.polygons.foreach_get('material_index', index)
        faces = np.isin(index, slots)
    names = contract.role_names(ob) if ob is not None else None
    return tile_uvs(me, image, face_tiles(me, st, names), faces=faces, only_untiled=True)


class PS1_OT_atlas_role_tiles(bpy.types.Operator):
    """Open the per-role atlas tile table to edit it, or restore the scene's built-in defaults.
The live atlas preview can follow the new settings. Existing mesh UVs keep their stored coordinates"""
    bl_idname = "ps1.atlas_role_tiles"
    bl_label = "Reset Role Tiles"
    bl_options = {'REGISTER', 'UNDO'}

    reset: BoolProperty(name="Reset", default=True, options={'HIDDEN'})

    @classmethod
    def description(cls, context, properties):
        if properties.reset:
            return ('Restore the scene defaults for Role Tiles. Matching live previews update. '
                    'Existing mesh UVs keep their stored coordinates')
        return 'Initialise the Role Tiles list for this scene so you can edit the atlas tile assigned to each role'

    def execute(self, context):
        ensure_role_tiles(context.scene.ps1_settings, reset=self.reset)
        from . import atlas_tiles
        atlas_tiles.apply_settings(context.scene)
        return {'FINISHED'}


class PS1_OT_atlas_default_tile(bpy.types.Operator):
    """Put the faces on the Default Tile, or with Role Tiles on each face's surface role's tile: the whole of each
    face's UV box becomes one square of the atlas, the Atlas Material's picture cut into 64 px tiles. Edit Mode: the
    selected faces. Object Mode: every face of the selected meshes. Sprotile can pick a different tile afterwards"""
    bl_idname = "ps1.atlas_default_tile"
    bl_label = "Set Faces to Default Tile"
    bl_options = {'REGISTER', 'UNDO'}

    by_role: BoolProperty(
        name="By Surface Role",
        description="Give each face the tile of its surface role (grass, rock, paving, floor, water...), the Default "
                    "Tile where it has none, instead of the Default Tile for every face",
        default=False)
    only_untiled: BoolProperty(
        name="Only Faces Showing the Whole Atlas",
        description="Leave faces that are already on a tile alone, so a layout made by hand or with Sprotile is not "
                    "redone",
        default=False)

    @classmethod
    def description(cls, context, properties):
        if properties.by_role:
            return ("Put each face on the tile of its surface role (Role Tiles, under the Atlas Material), the Default "
                    "Tile where it has no role. Edit Mode: the selected faces. Object Mode: the selected meshes")
        return cls.__doc__.split("\n")[0] + " " + " ".join(cls.__doc__.split("\n")[1:]).strip()

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if context.mode not in {'OBJECT', 'EDIT_MESH'}:
            cls.poll_message_set('Works in Object Mode or mesh Edit Mode: switch with the mode menu at the top left of '
                                 'the viewport')
            return False
        if ob is None or ob.type != 'MESH':
            cls.poll_message_set('Select a mesh object (in Edit Mode, the faces to set)')
            return False
        return True

    def execute(self, context):
        st = context.scene.ps1_settings
        image = atlas_image(st.atlas_material)
        if image is None:
            self.report({'WARNING'}, "Choose an Atlas Material with a picture first (Spyro Atlas Material makes one)")
            return {'CANCELLED'}
        cols, rows = atlas_grid(image)
        if (cols, rows) == (1, 1):
            self.report({'INFO'}, "The Atlas Material's picture is a single tile already")
            return {'CANCELLED'}
        if context.mode == 'EDIT_MESH':
            ob = context.edit_object
            done = tile_edit_faces(ob.data, image, st, self.by_role, contract.role_names(ob), self.only_untiled)
        else:
            picked = {}
            for ob in context.selected_objects:
                if ob.type == 'MESH' and ob.data is not None and ob.data.is_editable and ob.is_editable:
                    picked.setdefault(ob.data, []).append(ob)
            done = 0
            for me, objects in picked.items():
                if not me.polygons:
                    continue
                target = me.copy() if me.users > len(objects) else me
                tiles = face_tiles(target, st, contract.role_names(objects[0]), self.by_role)
                count = tile_uvs(target, image, tiles, only_untiled=self.only_untiled)
                if target != me:
                    if count:
                        for ob in objects:
                            _replace_mesh(ob, target)
                    else:
                        bpy.data.meshes.remove(target)
                done += count
        if not done:
            hint = ""
            if context.mode == 'EDIT_MESH':
                hint = (": the selected faces are on a tile already" if context.edit_object.data.total_face_sel
                        else " (select some faces first)")
            self.report({'INFO'}, "No faces to set" + hint)
            return {'CANCELLED'}
        where = "their surface roles' tiles" if self.by_role and st.atlas_role_tiling else (
            f"tile row {st.atlas_tile_row}, column {st.atlas_tile_col}")
        self.report({'INFO'}, f"{done} face(s) on {where} of {cols} x {rows}.")
        return {'FINISHED'}


def own_atlas_material(mat, image):
    """True for a material this add-on made for `image` (Spyro Atlas Material, or 2.17's image-only version)."""
    return (mat is not None and mat.library is None and bool(mat.get('ps1_atlas_only') or mat.get('ps1_spyro_atlas'))
            and atlas_image(mat) == image)


def atlas_material_for(image, attr=TINT, double=True, current=None):
    """A compatible current atlas material, reused unchanged, or a separate new one.

    Different Tint settings and legacy image-only shaders keep their own materials. Even a recognizable legacy
    graph can be shared with unselected meshes or copied by an artist, so assignment never rebuilds it in place.
    """
    def compatible(mat):
        return (own_atlas_material(mat, image) and not mat.get('ps1_atlas_only')
                and mat.get('ps1_tint_attr') == attr
                and bool(mat.get('ps1_x2', True)) == bool(double))

    if compatible(current):
        return current
    mat = next((m for m in bpy.data.materials if compatible(m)), None)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(f"Spyro Atlas: {image.name}")
    return build_spyro_material(image, attr=attr, double=double, mat=mat)


def live_assignment_blocker(ob, modifiers, attr=TINT, double=True, *, lookups=None):
    """Do not overwrite animation or modify a live generator we cannot safely assign."""
    from . import live_refresh, node_cache, _iface_identifier, gn_inputs
    if attr != TINT or not double:
        return "live pieces require Tint with PS1 encoding; custom attributes and Direct encoding need an editable mesh"
    if len(lookups.scenes(ob) if lookups is not None else ob.users_scene) > 1:
        return "live object is shared by multiple scenes"
    def animated(block):
        ad = getattr(block, 'animation_data', None)
        return ad is not None and bool(ad.action or ad.drivers or ad.nla_tracks
                                       or getattr(ad, 'action_tweak_storage', None))
    if animated(ob):
        return "animated or driven live inputs"
    for mod in modifiers:
        group = mod.node_group
        if (group.library or not group.is_editable or animated(group) or group.get(live_refresh.KEPT)
                or (lookups.protected(group) if lookups is not None else live_refresh.edited(group))):
            return "protected or animated live generator"
        if group.get('ps1_asset_atlas_output'):
            expected = ((node_cache.ASSET_ATLAS_INPUT, 'NodeSocketMaterial'),
                        (node_cache.ASSET_ATLAS_SWITCH, 'NodeSocketBool'))
        else:
            expected = (('Material', 'NodeSocketMaterial'),)
        sockets = {item.identifier: item for item in group.interface.items_tree
                   if item.item_type == 'SOCKET' and item.in_out == 'INPUT'}
        if any(getattr(sockets.get(_iface_identifier(group, name)), 'socket_type', None) != kind
               for name, kind in expected):
            return "live generator has no supported material input"
        inputs = gn_inputs(mod)
        for name, _kind in expected:
            item = getattr(inputs, _iface_identifier(group, name), None) if inputs is not None else None
            if item is None or getattr(item, 'type', 'VALUE') != 'VALUE':
                return "live material input is missing or uses an attribute/layer instead of a fixed value"
    return None


def target_meshes(context):
    sel = [o for o in context.selected_objects if o.type == 'MESH']
    if sel:
        return sel
    return [o for o in context.scene.objects if o.type == 'MESH' and o.data.attributes.get('ps1_surface_role')]


class PS1_OT_spyro_atlas_material(bpy.types.Operator):
    """Make a Spyro-style atlas material (texture x Tint x 2, unlit) and optionally assign it to selected meshes.
Keep an existing Scene Atlas Material and live tile UVs unless Use As Scene Atlas is enabled; first setup fills
an empty Scene Atlas automatically. Untiled mesh faces start on their role tile or the Default Tile"""
    bl_idname = "ps1.spyro_atlas_material"
    bl_label = "Spyro Atlas Material"
    bl_options = {'REGISTER', 'UNDO'}

    filepath: StringProperty(name='File Path', subtype='FILE_PATH', options={'SKIP_SAVE'})
    filter_image: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    assign: BoolProperty(
        name="Use On Selected Meshes",
        description="Give the selected meshes (or every mesh with surface roles, if none are selected) this one material. "
                    "Face roles are kept in the ps1_surface_role attribute",
        default=True)

    use_as_scene_atlas: BoolProperty(
        name="Use As Scene Atlas",
        description="Replace the Scene Atlas Material and set Sprotile's tile size to 64 px. This can change tile UVs "
                    "on existing live pieces, including unselected ones. An empty Scene Atlas is filled automatically",
        default=False, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        if context.mode == 'OBJECT':
            return True
        cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
        return False

    def invoke(self, context, event):
        st = context.scene.ps1_settings
        if st.atlas_material is None or not any(
                n.type == 'TEX_IMAGE' and n.image for n in (st.atlas_material.node_tree.nodes if st.atlas_material.node_tree else [])):
            context.window_manager.fileselect_add(self)
            return {'RUNNING_MODAL'}
        return self.execute(context)

    def execute(self, context):
        st = context.scene.ps1_settings
        image = None
        new_image = False
        if self.filepath:
            path = bpy.path.abspath(self.filepath)
            if not os.path.isfile(path):
                self.report({'ERROR'}, f"Image not found: {path}. Check the file is still there, then pick it again")
                return {'CANCELLED'}
            existing_images = set(bpy.data.images)
            image = bpy.data.images.load(path, check_existing=True)
            new_image = image not in existing_images
            if not image.size[0]:                           # Blender makes an image of any file, one it cannot read too
                if new_image:
                    bpy.data.images.remove(image)
                self.report({'ERROR'}, f"{os.path.basename(path)} is not an image Blender can read. Pick a PNG, TGA or "
                                       "other image file")
                return {'CANCELLED'}
        elif st.atlas_material and st.atlas_material.node_tree:
            for n in st.atlas_material.node_tree.nodes:
                if n.type == 'TEX_IMAGE' and n.image:
                    image = n.image
                    break
        if image is None:
            self.report({'WARNING'}, "No atlas image is chosen, and the Atlas Material has none. Run Spyro Atlas Material from "
                                     "the sidebar and pick the image in the file browser")
            return {'CANCELLED'}
        # Existing images may be shared with unselected objects or intentionally use another colour/alpha
        # interpretation. Only initialize an image this invocation loaded for the first time.
        if new_image:
            image.colorspace_settings.name = 'sRGB'
            image.alpha_mode = 'STRAIGHT'

        attr = st.colour_attr or TINT
        double = st.encoding == 'PS1'
        mat = atlas_material_for(image, attr, double, st.atlas_material)
        use_scene_atlas = self.use_as_scene_atlas or st.atlas_material is None
        if use_scene_atlas:
            st.atlas_material = mat
        done, made, skipped = 0, set(), []
        from . import authoring, atlas_tiles
        if self.assign:
            shared = {}
            lookups, touched = atlas_tiles._Lookups(), {}
            for ob in target_meshes(context):
                if ob.library is not None or ob.data.library is not None or not ob.is_editable:
                    continue
                live = authoring.live_modifiers(ob)
                if live:
                    reason = live_assignment_blocker(ob, live, attr, double, lookups=lookups)
                    if reason is None and mat != st.atlas_material:
                        reason = "enable Use As Scene Atlas to assign a different atlas to live pieces"
                    if reason:
                        skipped.append(f"{ob.name}: {reason}")
                        continue
                    for mod in live:
                        authoring.use_atlas_on_piece(mod, mat, bind=False)
                        atlas_tiles.bind(mod, context.scene, lookups, touched)
                    ob.update_tag(refresh={'DATA'})
                shared.setdefault(ob.data, []).append(ob)
            for scene in touched:
                atlas_tiles.apply_settings(scene)
            for me, obs in shared.items():
                if me.users > len(obs):
                    # Alt+D copies outside the targets keep their materials, UVs and Tint; the targets sharing the
                    # mesh share the one copy, so they stay linked
                    me = me.copy()
                    for ob in obs:
                        ob.data = me
                made.update(prepare_mesh(me, mat, attr, 0.5 if double else 1.0))
                if start_on_default_tile(me, context, obs[0], mat=mat):
                    made.add("default tile")
                done += len(obs)
        tile = getattr(context.scene, "sprotile_tile_size", None)
        if use_scene_atlas and tile is not None and tile != 64:
            context.scene.sprotile_tile_size = 64
        extra = f" Added: {', '.join(sorted(made))}." if made else ""
        scene_info = (f" Scene Atlas Material: '{mat.name}'." if use_scene_atlas else
                      f" Scene Atlas Material and Sprotile size unchanged ('{st.atlas_material.name}').")
        if skipped:
            self.report({'WARNING'}, "Skipped live assignment: " + "; ".join(skipped))
        self.report({'INFO'}, f"'{mat.name}' ready; assigned to {done} mesh(es).{scene_info}{extra}")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Make Spyro-Style Mesh

VERTEX_LIT_TAGS = ('ps1_spyro_atlas', 'ps1_spyro_colour', 'ps1_giga_atlas', 'ps1_level_atlas', 'ps1_untextured')


def _upstream(socket, seen=None):
    """Every node feeding `socket`, through reroutes and groups' outer links."""
    seen = set() if seen is None else seen
    for link in getattr(socket, 'links', ()):
        node = link.from_node
        if node.name in seen:
            continue
        seen.add(node.name)
        yield node
        for inp in node.inputs:
            yield from _upstream(inp, seen)


def _surface(mat):
    nt = mat.node_tree if mat is not None else None
    if nt is None:
        return None
    outs = [n for n in nt.nodes if n.type == 'OUTPUT_MATERIAL']
    out = next((n for n in outs if n.is_active_output), outs[0] if outs else None)
    return out.inputs.get('Surface') if out is not None else None


def is_vertex_lit(mat):
    """Already unlit and shaded by a vertex colour: one of the add-on's or the levels' materials, or any graph that
    reaches the output through a colour attribute with no BSDF (lamps) on the way."""
    if mat is None:
        return False
    if any(mat.get(tag) for tag in VERTEX_LIT_TAGS) or mat.name.startswith(('PS1 Role: ', 'PS1_Untextured_')):
        return True
    surface = _surface(mat)
    if surface is None:
        return False
    nodes = list(_upstream(surface))
    lit = any('Bsdf' in n.bl_idname or n.bl_idname in {'ShaderNodeSubsurfaceScattering', 'ShaderNodeEeveeSpecular'}
              for n in nodes)
    return not lit and any(n.type in {'VERTEX_COLOR', 'ATTRIBUTE'} for n in nodes)


def picture_and_colour(mat):
    """(image, colour) a material shows: the picture feeding its base colour (else any picture in it), and its base
    colour for a material without one."""
    colour = tuple(mat.diffuse_color) if mat is not None else (0.8, 0.8, 0.8, 1.0)
    nt = mat.node_tree if mat is not None else None
    if nt is None:
        return None, colour
    bsdf = next((n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    base = bsdf.inputs.get('Base Color') if bsdf is not None else None
    if base is not None:
        colour = tuple(base.default_value)
        for node in _upstream(base):
            if node.type == 'TEX_IMAGE' and node.image is not None:
                return node.image, colour
    for node in nt.nodes:
        if node.type == 'TEX_IMAGE' and node.image is not None:
            return node.image, colour
    return None, colour


def _matching(tag, attr, double, test):
    """A local converted material with this tag that reads `attr` with this doubling and passes `test`."""
    for m in bpy.data.materials:
        if (m.library is None and m.get(tag) and m.get('ps1_tint_attr', TINT) == attr
                and bool(m.get('ps1_x2', True)) == bool(double) and test(m)):
            return m
    return None


def spyro_version(mat, attr, double, made):
    """The unlit Spyro version of `mat` (`made` remembers each one, so shared materials convert once). One made by
    an earlier conversion with the same settings is reused as it is; otherwise a new material is made, so a
    material other meshes use is never rebuilt under them."""
    key = mat.name if mat is not None else None
    if key in made:
        return made[key]
    if mat is not None and is_vertex_lit(mat):
        made[key] = mat
        return mat
    image, colour = picture_and_colour(mat)
    if image is not None:
        new = _matching('ps1_spyro_atlas', attr, double,
                        lambda m: any(n.type == 'TEX_IMAGE' and n.image == image for n in m.node_tree.nodes)
                        if m.node_tree else False)
        if new is None:
            new = build_spyro_material(image, attr=attr, double=double,
                                       mat=bpy.data.materials.new(f"Spyro Atlas: {image.name}"))
    else:
        name = f"Spyro Colour: {mat.name}" if mat is not None else "Spyro Colour"
        want = [round(c, 4) for c in colour]
        new = _matching('ps1_spyro_colour', attr, double,
                        lambda m: [round(c, 4) for c in m.get('ps1_colour', [])] == want
                        and m.get('ps1_converted_from') == (mat.name if mat is not None else None))
        if new is None:
            new = build_spyro_material(None, name=name, colour=colour, attr=attr, double=double,
                                       mat=bpy.data.materials.new(name))
    if mat is not None:
        mat.use_fake_user = True            # nothing is lost: the original stays in the file
        new['ps1_converted_from'] = new.get('ps1_converted_from') or mat.name
    made[key] = new
    return new


def clear_clash(me, name):
    """An attribute called `name` that is not a corner or point colour (a face colour, a plain float) would make the
    new Tint 'Tint.001', which nothing reads: rename it out of the way. Returns True when it did."""
    clash = me.attributes.get(name)
    if clash is None:
        return False
    if clash.data_type in {'FLOAT_COLOR', 'BYTE_COLOR'} and clash.domain in {'CORNER', 'POINT'}:
        return False
    base = f"{name} (old {clash.domain.lower()})"
    new, k = base, 1
    while me.attributes.get(new) is not None:
        k += 1
        new = f"{base} {k}"
    clash.name = new
    return True


def float_tint(me, name):
    """Make the Tint a float colour with the same PS1 values (a byte 128 stays 128, now read as 0.5)."""
    return _convert_tint(me, name, 'FLOAT_COLOR')


def byte_tint(me, name):
    """Make the Tint a byte colour with the same PS1 values (a float 0.5 becomes byte 128), alpha kept: the reverse
    of float_tint. The ported levels and Sprotile's painted blends store Tint this way."""
    return _convert_tint(me, name, 'BYTE_COLOR')


def _convert_tint(me, name, data_type):
    from . import tint_kind
    ca = me.color_attributes
    a = ca.get(name)
    if a is None or a.data_type == data_type:
        return False
    active, default = ca.active_color_name, ca.default_color_name
    domain = a.domain if a.domain in {'CORNER', 'POINT'} else 'CORNER'
    vals = [0.0] * (len(a.data) * 4)
    a.data.foreach_get(tint_kind.field(a), vals)
    ca.remove(a)
    b = ca.new(name, data_type, domain)
    if len(b.data) * 4 == len(vals):
        if data_type == 'BYTE_COLOR':
            vals = [min(max(v, 0.0), 1.0) for v in vals]
        b.data.foreach_set(tint_kind.field(b), vals)
    ca.active_color_name = active
    ca.default_color_name = default
    return True


def match_tint(piece, level, name):
    """Before a baked piece is joined into a level mesh: give the piece's Tint the level's kind, by PS1 value.

    Blender's join makes one colour attribute of the two and converts the byte one as a colour (byte 128 becomes
    0.216), so a float piece joined into a ported or Sprotile level (byte Tint, 128 neutral) turned the whole level's
    Tint float, with the old corners read one way and the new ones another: no FBX Vertex Colors setting then
    exports both right, and the new faces showed 2.3 times as bright. The level keeps its kind and every value it
    had (painted alpha too); the new faces arrive at the same PS1 value they had as a live piece. Returns 'byte',
    'float' or None (nothing to change)."""
    a, b = piece.color_attributes.get(name), level.color_attributes.get(name)
    if a is None or b is None or a.data_type == b.data_type:
        return None
    if b.data_type == 'BYTE_COLOR':
        return 'byte' if byte_tint(piece, name) else None
    if b.data_type == 'FLOAT_COLOR':
        return 'float' if float_tint(piece, name) else None
    return None


def match_uv_map(piece, level):
    """Before a baked piece is joined into a level mesh: put the piece's UVs in the map the level is shown with.

    Blender's join pairs UV maps by name. A level whose map is not called UVMap (an imported one, or any mesh made in
    a Blender that is not in English: 'UV-Map' in German) got a second map holding the piece's UVs, and in its own map
    every new face was squashed to one point, so the piece showed one flat colour. Returns the names filled."""
    maps = level.uv_layers
    shown = [layer.name for layer in (maps.active, *(m for m in maps if m.active_render)) if layer is not None]
    source = piece.uv_layers.active or next(iter(piece.uv_layers), None)
    missing = [name for name in dict.fromkeys(shown) if piece.uv_layers.get(name) is None]
    if source is None or not missing:
        return []
    own = source.name
    values = np.empty(len(piece.loops) * 2, np.float32)
    source.uv.foreach_get('vector', values)
    if maps.get(own) is None:           # it would only add a map that is empty on the rest of the level
        piece.uv_layers.remove(source)
    for name in missing:
        layer = piece.uv_layers.new(name=name, do_init=False)
        layer.uv.foreach_set('vector', values)
    return missing


def start_tint(me, name, start, neutral):
    """Give the mesh its Tint. Returns what was done: 'kept', 'neutral', 'colours' or 'float' (a byte Tint turned
    into a float one)."""
    clear_clash(me, name)
    ca = me.color_attributes
    has_tint = ca.get(name) is not None
    source, vals, domain = None, None, None
    if start == 'COLOURS':
        active = ca.active_color.name if ca.active_color is not None else None
        names = [active] + [c.name for c in ca]
        source = next((n for n in names if n and n != name and ca.get(n) is not None
                       and ca.get(n).domain in {'CORNER', 'POINT'}), None)
        if source is not None:
            src = ca.get(source)
            domain = src.domain
            vals = [0.0] * (len(src.data) * 4)
            src.data.foreach_get('color', vals)       # copied now: adding or removing a layer can free `src` (it did in 4.4)
    from . import tint_kind
    if has_tint and (start == 'KEEP' or (start == 'COLOURS' and source is None)):
        return tint_kind.conform(me, name) or 'kept'
    if has_tint:
        ca.remove(ca.get(name))
    a = tint_kind.new_tint(me, name)
    n = len(a.data)
    if vals is not None and n:
        if domain == 'POINT':
            index = [0] * len(me.loops)
            me.loops.foreach_get('vertex_index', index)
            vals = [c for i in index for c in vals[i * 4:i * 4 + 4]]
        # neutral is the PS1 value of "lit as the texture": the colours as they looked, halved for the x2
        a.data.foreach_set(tint_kind.field(a), [1.0 if k % 4 == 3 else min(v * neutral, 1.0)
                                                for k, v in enumerate(vals)])
        return 'colours'
    tint_kind.fill(a, neutral)
    return 'neutral'


def show_tint(me, name):
    ca = me.color_attributes
    ca.active_color_name = name
    ca.default_color_name = name


class PS1_OT_make_spyro_mesh(bpy.types.Operator):
    """Turn the selected meshes into Spyro-style meshes: unlit materials that show their picture (or colour) x Tint
x 2, so lamps no longer light them, and a Tint colour on every corner, neutral grey until Bake Tint Shading puts
the lighting in. N-gons are split; the original materials stay in the file"""
    bl_idname = "ps1.make_spyro_mesh"
    bl_label = "Make Spyro-Style Mesh"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}  # legacy conversion; the new path is Convert to One Atlas

    start: EnumProperty(name="Tint", default='KEEP', items=[
        ('KEEP', "Keep or Neutral", "Keep a Tint the mesh already has (a byte Tint becomes a float one with the same "
                                    "values); otherwise start neutral grey, ready for Bake Tint Shading"),
        ('NEUTRAL', "Neutral", "Start every corner neutral grey (no lighting yet), replacing an existing Tint"),
        ('COLOURS', "From Vertex Colours", "Start from the mesh's own vertex colours (another colour attribute), "
                                           "halved for the PS1 x2 so they look as they did")])
    materials: BoolProperty(name="Unlit Materials", default=True,
                            description="Give every material slot its unlit Spyro version: its picture, or its colour "
                                        "when it has none, x Tint x 2. Faces keep their slots; Sprotile reads the picture")
    split_ngons: BoolProperty(name="Split N-gons", default=True,
                              description="Split faces with more than four corners into triangles: the PS1 draws "
                                          "only triangles and quads")

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
            return False
        if not any(o.type == 'MESH' for o in context.selected_objects):
            cls.poll_message_set('Select the mesh objects to make Spyro-style')
            return False
        return True

    def execute(self, context):
        import bmesh
        st = context.scene.ps1_settings
        attr = st.colour_attr or TINT
        double = st.encoding == 'PS1'
        neutral = 0.5 if double else 1.0
        made, meshes, notes = {}, [], []
        tints, ngons, slots, skipped = {}, 0, 0, []
        picked = {}
        for ob in context.selected_objects:
            if ob.type != 'MESH':
                continue
            if ob.data is None or not ob.data.is_editable or not ob.is_editable:
                skipped.append(ob.name)
                continue
            picked.setdefault(ob.data, []).append(ob)
        for me, objects in picked.items():
            if me.users > len(objects):
                copy = me.copy()
                for ob in objects:
                    _replace_mesh(ob, copy)
        for ob in (ob for objects in picked.values() for ob in objects):
            if any(m.show_viewport for m in ob.modifiers):
                notes.append(f"{ob.name} has modifiers: Bake Tint Shading needs them applied")
            if self.materials:
                # slots linked to the object show their own material, not the mesh's: convert those per object
                for slot in ob.material_slots:
                    if slot.link == 'OBJECT' and slot.material is not None:
                        new = spyro_version(slot.material, attr, double, made)
                        if new is not slot.material:
                            slot.material = new
                            slots += 1
            me = ob.data
            if me in meshes:
                continue
            meshes.append(me)
            if self.split_ngons and any(p.loop_total > 4 for p in me.polygons):
                bm = bmesh.new()
                bm.from_mesh(me)
                big = [f for f in bm.faces if len(f.verts) > 4]
                ngons += len(big)
                bmesh.ops.triangulate(bm, faces=big, quad_method='BEAUTY', ngon_method='BEAUTY')
                bm.to_mesh(me)
                bm.free()
            done = start_tint(me, attr, self.start, neutral)
            tints[done] = tints.get(done, 0) + 1
            show_tint(me, attr)
            if not me.uv_layers:
                me.uv_layers.new(name="UVMap")
            if self.materials:
                if not me.materials and not any(sl.link == 'OBJECT' and sl.material for sl in ob.material_slots):
                    me.materials.append(spyro_version(None, attr, double, made))
                    slots += 1
                for i, mat in enumerate(me.materials):
                    new = spyro_version(mat, attr, double, made)
                    if new is not mat:
                        me.materials[i] = new
                        slots += 1
            me.update()
        if not meshes:
            self.report({'WARNING'}, "Select meshes you can edit (linked ones are left alone)")
            return {'CANCELLED'}
        said = {'neutral': "neutral Tint", 'colours': "Tint from their vertex colours", 'kept': "their Tint kept",
                'float': "byte Tint made float", 'byte': "float Tint made byte"}
        parts = [f"{len(meshes)} mesh(es)", f"{slots} material slot(s) made unlit"]
        parts += [f"{n} with {said[k]}" for k, n in sorted(tints.items())]
        if ngons:
            parts.append(f"{ngons} n-gon(s) split")
        shared = {}
        for old, new in made.items():
            if old is not None and new is not None and new.name != old:
                shared.setdefault(new.name, []).append(old)
        merged = {k: v for k, v in shared.items() if len(v) > 1}
        if merged:
            name, olds = next(iter(merged.items()))
            parts.append(f"{sum(len(v) for v in merged.values())} materials showing one picture now share one "
                         f"(e.g. {', '.join(olds[:3])} -> {name})")
        lamps = sum(1 for o in context.scene.objects if o.type == 'LIGHT')
        tail = " Lamps no longer light them." if lamps else ""
        self.report({'INFO'}, ", ".join(parts) + "." + tail + " Next: Bake Tint Shading puts the lighting in."
                    + (" " + "; ".join(notes[:3]) if notes else "")
                    + (f" Left alone (linked): {', '.join(skipped[:3])}" if skipped else ""))
        return {'FINISHED'}


classes = (PS1_OT_spyro_atlas_material, PS1_OT_atlas_default_tile, PS1_OT_atlas_role_tiles, PS1_OT_make_spyro_mesh)


register, unregister = bpy.utils.register_classes_factory(classes)
