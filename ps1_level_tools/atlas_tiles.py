# SPDX-License-Identifier: GPL-3.0-or-later
"""Live pieces show one atlas tile per face, the way a bake does.

Every face of a Spyro level shows one whole 64 px tile of its atlas. A bake already fits a live piece's faces onto
tiles (spyro_material.start_on_default_tile), but until it was baked a live piece given the Atlas Material showed the
whole atlas sheet on every face. A scene-owned node group, 'PS1 Atlas Tiles', now sits at the end of each live piece's
group and does that fitting live: a face that uses the scene's Atlas Material and still shows the whole picture (its
UV box wider than a few tiles, or off the picture) has its UV box fitted onto one tile, its surface role's (Role
Tiles) or the Default Tile, half a texel in from each edge. It is spyro_material.tile_uvs in nodes, so the preview,
the bake and the FBX agree. Faces already on a tile (a setpiece's own atlas UVs), faces with another material, and
every face while no atlas is chosen keep their UVs; with no atlas the stage is skipped entirely.

Each scene owns its settings group, so changing one scene never retargets another scene's UVs. The scene holds
that group, not the other way around: appending a piece does not bring its source scene. Generators shared by
objects in different scenes are copied before binding their stage. A single object linked to several scenes has
one modifier, so it keeps one stable owner scene. Hand-edited and linked generators are left alone.
The refresh fingerprint looks through the stage, so adding it does not invalidate a generator's stamp.
"""
import bpy

GROUP = 'PS1 Atlas Tiles'
MARKER = 'ps1_atlas_tiles'          # on the shared group: the version that built it
STAGE = 'ps1_atlas_tiles_stage'     # on a piece's group: the stage is in it
VERSION = 3                         # 2: Byte Tint (tint_kind). 3: diagonal, crossed and pinched UVs count as squashed too
SCENE_GROUP = 'ps1_atlas_tiles_group'  # Scene -> NodeTree; no dependency back to an asset's source scene
SCENE_OWNER = 'ps1_atlas_owner_scene'  # Scene -> ownership record -> Scene; never reachable from an asset
UV = 'UVMap'
ROLE_ATTR = 'ps1_surface_role'
TINT = 'Tint'


def _roles():
    from . import contract
    return list(contract.ROLES)


# ---------------------------------------------------------------------------
# The shared group

class _G:
    """A few helpers for laying the group out."""

    def __init__(self, ng):
        self.ng, self.x = ng, 0

    def node(self, kind, name=None, **props):
        n = self.ng.nodes.new(kind)
        if name:
            n.name = n.label = name
        for key, value in props.items():
            setattr(n, key, value)
        self.x += 40
        n.location = (self.x, 0)
        return n

    def link(self, a, b):
        self.ng.links.new(a, b)

    def feed(self, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.link(value, socket)
        else:
            socket.default_value = value

    def math(self, op, a, b=None, c=None):
        n = self.node('ShaderNodeMath', operation=op)
        for i, v in enumerate((a, b, c)):
            if v is not None:
                self.feed(n.inputs[i], v)
        return n.outputs[0]

    def vec(self, op, a, b=None):
        n = self.node('ShaderNodeVectorMath', operation=op)
        self.feed(n.inputs[0], a)
        if b is not None:
            self.feed(n.inputs[1], b)
        return n.outputs[0]

    def xyz(self, v):
        n = self.node('ShaderNodeSeparateXYZ')
        self.feed(n.inputs[0], v)
        return n.outputs

    def combine(self, x, y, z=0.0):
        n = self.node('ShaderNodeCombineXYZ')
        for i, v in enumerate((x, y, z)):
            self.feed(n.inputs[i], v)
        return n.outputs[0]

    def compare(self, op, a, b):
        n = self.node('FunctionNodeCompare', data_type='FLOAT', operation=op)
        self.feed(n.inputs['A'], a)
        self.feed(n.inputs['B'], b)
        return n.outputs[0]

    def boolean(self, op, a, b=None):
        n = self.node('FunctionNodeBooleanMath', operation=op)
        self.feed(n.inputs[0], a)
        if b is not None:
            self.feed(n.inputs[1], b)
        return n.outputs[0]

    def switch(self, kind, test, no, yes):
        n = self.node('GeometryNodeSwitch', input_type=kind)
        self.feed(n.inputs['Switch'], test)
        self.feed(n.inputs['False'], no)
        self.feed(n.inputs['True'], yes)
        return n.outputs[0]

    def box(self, value, face):
        """(min, max) of a corner vector field over each face's corners."""
        n = self.node('GeometryNodeFieldMinAndMax', data_type='FLOAT_VECTOR', domain='CORNER')
        self.feed(n.inputs['Value'], value)
        self.feed(n.inputs['Group ID'], face)
        return n.outputs['Min'], n.outputs['Max']


def _build(ng):
    """The stage: spyro_material.tile_uvs(only_untiled=True) for the faces that use the Atlas Material."""
    from .spyro_material import PINCHED, SQUASHED
    if not ng.interface.items_tree:
        ng.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
        ng.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    g = _G(ng)
    gi = g.node('NodeGroupInput')
    go = g.node('NodeGroupOutput')
    geo = gi.outputs[0]

    # The scene's settings, written by apply_settings.
    atlas = g.node('GeometryNodeInputMaterial', 'Atlas')
    on = g.node('FunctionNodeInputBool', 'On')
    grid = g.node('FunctionNodeInputVector', 'Grid')            # columns, rows
    inset = g.node('FunctionNodeInputVector', 'Inset')          # half a texel, in UV
    default = g.node('FunctionNodeInputVector', 'Default Tile')  # row, column
    by_role = g.node('FunctionNodeInputBool', 'By Role')
    role_nodes = [g.node('FunctionNodeInputVector', f'Role {name}') for name in _roles()]
    grid.vector = (64.0, 128.0, 0.0)
    default.vector = (3.0, 8.0, 0.0)

    cols, rows, _ = g.xyz(grid.outputs[0])
    iu, iv, _ = g.xyz(inset.outputs[0])
    face = g.node('GeometryNodeFaceOfCorner')
    g.link(g.node('GeometryNodeInputIndex').outputs[0], face.inputs['Corner Index'])
    face = face.outputs['Face Index']

    uv_read = g.node('GeometryNodeInputNamedAttribute', data_type='FLOAT_VECTOR')
    uv_read.inputs['Name'].default_value = UV
    uv = uv_read.outputs['Attribute']

    # Which faces still show the whole picture: a UV box wider than 4 tiles (or half the picture), or off it.
    lo1, hi1 = g.box(uv, face)
    sx, sy, _ = g.xyz(g.vec('SUBTRACT', hi1, lo1))
    lx, ly, _ = g.xyz(lo1)
    hx, hy, _ = g.xyz(hi1)
    wide = g.boolean('OR',
                     g.compare('GREATER_THAN', sx, g.math('MINIMUM', g.math('DIVIDE', 4.0, cols), 0.5)),
                     g.compare('GREATER_THAN', sy, g.math('MINIMUM', g.math('DIVIDE', 4.0, rows), 0.5)))
    off = g.boolean('OR', g.compare('LESS_THAN', g.math('MINIMUM', lx, ly), -1e-4),
                    g.compare('GREATER_THAN', g.math('MAXIMUM', hx, hy), 1.0 + 1e-4))
    untiled = g.boolean('OR', wide, off)

    # A face whose UVs enclose next to no area, or that has an edge pinched to a point, is laid flat on its own plane
    # first (spyro_material.squashed, as tile_uvs does).
    at0 = g.vec('SUBTRACT', uv, lo1)
    after = g.node('GeometryNodeOffsetCornerInFace')
    after.inputs['Offset'].default_value = 1
    following = g.node('GeometryNodeFieldAtIndex', data_type='FLOAT_VECTOR', domain='CORNER')
    g.link(after.outputs[0], following.inputs['Index'])
    g.link(at0, following.inputs['Value'])
    _, _, cross = g.xyz(g.vec('CROSS_PRODUCT', at0, following.outputs[0]))
    twice = g.node('GeometryNodeAccumulateField', data_type='FLOAT', domain='CORNER')
    g.link(cross, twice.inputs['Value'])
    g.link(face, twice.inputs['Group ID'])
    step_u, step_v, _ = g.xyz(g.vec('ABSOLUTE', g.vec('SUBTRACT', following.outputs[0], at0)))
    shortest = g.node('GeometryNodeFieldMinAndMax', data_type='FLOAT', domain='CORNER')
    g.link(g.math('MAXIMUM', step_u, step_v), shortest.inputs['Value'])
    g.link(face, shortest.inputs['Group ID'])
    collapsed = g.boolean('OR', g.compare('LESS_EQUAL', g.math('ABSOLUTE', twice.outputs['Total']),
                                          g.math('MULTIPLY', g.math('MULTIPLY', sx, sy), 2 * SQUASHED)),
                          g.compare('LESS_EQUAL', shortest.outputs['Min'],
                                    g.math('MULTIPLY', g.math('MAXIMUM', sx, sy), PINCHED)))
    normal = g.node('GeometryNodeFieldOnDomain', data_type='FLOAT_VECTOR', domain='FACE')
    g.link(g.node('GeometryNodeInputNormal').outputs[0], normal.inputs[0])
    ax, ay, az = g.xyz(g.vec('ABSOLUTE', normal.outputs[0]))
    px, py, pz = g.xyz(g.node('GeometryNodeInputPosition').outputs[0])
    along_x = g.boolean('AND', g.compare('GREATER_EQUAL', ax, ay), g.compare('GREATER_EQUAL', ax, az))
    along_y = g.boolean('AND', g.boolean('NOT', along_x), g.compare('GREATER_EQUAL', ay, az))
    flat_u = g.switch('FLOAT', along_x, px, py)
    flat_v = g.switch('FLOAT', g.boolean('OR', along_x, along_y), py, pz)
    chosen = g.switch('VECTOR', collapsed, uv, g.combine(flat_u, flat_v))

    # The face's own UV box becomes the whole tile, its directions kept; no width or height shows the tile's middle.
    lo, hi = g.box(chosen, face)
    cx, cy, _ = g.xyz(chosen)
    wx, wy, _ = g.xyz(g.vec('SUBTRACT', hi, lo))
    ox, oy, _ = g.xyz(lo)
    local_u = g.switch('FLOAT', g.compare('LESS_THAN', wx, 1e-9),
                       g.math('DIVIDE', g.math('SUBTRACT', cx, ox), wx), 0.5)
    local_v = g.switch('FLOAT', g.compare('LESS_THAN', wy, 1e-9),
                       g.math('DIVIDE', g.math('SUBTRACT', cy, oy), wy), 0.5)

    # The tile: the face's surface role's when Role Tiles are on and it has one, else the Default Tile.
    role_read = g.node('GeometryNodeInputNamedAttribute', data_type='INT')
    role_read.inputs['Name'].default_value = ROLE_ATTR
    role = role_read.outputs['Attribute']
    pick = g.node('GeometryNodeIndexSwitch', data_type='VECTOR')
    while len(pick.index_switch_items) < len(role_nodes):
        pick.index_switch_items.new()
    g.link(role, pick.inputs['Index'])
    for k, n in enumerate(role_nodes):
        g.link(n.outputs[0], pick.inputs[f'Item_{k}'])
    has_role = g.boolean('AND', g.boolean('AND', role_read.outputs['Exists'], by_role.outputs[0]),
                         g.boolean('AND', g.compare('GREATER_EQUAL', role, 0.0),
                                   g.compare('LESS_THAN', role, float(len(role_nodes)))))
    tile_row, tile_col, _ = g.xyz(g.switch('VECTOR', has_role, default.outputs[0], pick.outputs[0]))
    clamp_row = g.node('ShaderNodeClamp')
    g.feed(clamp_row.inputs['Value'], tile_row)
    g.feed(clamp_row.inputs['Min'], 1.0)
    g.feed(clamp_row.inputs['Max'], rows)
    clamp_col = g.node('ShaderNodeClamp')
    g.feed(clamp_col.inputs['Value'], tile_col)
    g.feed(clamp_col.inputs['Min'], 1.0)
    g.feed(clamp_col.inputs['Max'], cols)
    row, col = clamp_row.outputs[0], clamp_col.outputs[0]

    # spyro_material.tile_rects: tiles counted from 1 at the top left, inset half a texel on every edge.
    u0 = g.math('ADD', g.math('DIVIDE', g.math('SUBTRACT', col, 1.0), cols), iu)
    v0 = g.math('ADD', g.math('SUBTRACT', 1.0, g.math('DIVIDE', row, rows)), iv)
    du = g.math('SUBTRACT', g.math('DIVIDE', 1.0, cols), g.math('MULTIPLY', iu, 2.0))
    dv = g.math('SUBTRACT', g.math('DIVIDE', 1.0, rows), g.math('MULTIPLY', iv, 2.0))
    fitted = g.combine(g.math('MULTIPLY_ADD', local_u, du, u0), g.math('MULTIPLY_ADD', local_v, dv, v0))

    uses_atlas = g.node('GeometryNodeMaterialSelection')
    g.link(atlas.outputs[0], uses_atlas.inputs['Material'])
    selection = g.boolean('AND', g.boolean('AND', uses_atlas.outputs[0], untiled), uv_read.outputs['Exists'])
    geo = _byte_tint(g, geo)
    store = g.node('GeometryNodeStoreNamedAttribute', data_type='FLOAT2', domain='CORNER')
    store.inputs['Name'].default_value = UV
    g.feed(store.inputs['Geometry'], geo)
    g.feed(store.inputs['Selection'], selection)
    g.feed(store.inputs['Value'], fitted)
    # Off (no atlas chosen): the Switch never evaluates the stage, so the piece costs nothing extra.
    g.feed(go.inputs[0], g.switch('GEOMETRY', on.outputs[0], geo, store.outputs['Geometry']))
    ng[MARKER] = VERSION


def _byte_tint(g, geo):
    """With the file's Tint kind Byte (tint_kind), the piece's Tint stored as a byte colour holding the same PS1 value,
    alpha kept. Store Named Attribute encodes a colour into a byte (0.5 would be stored as 188), so the PS1 value,
    rounded to a whole byte, is decoded first: 0.5 is stored as 128. Off, the switch never evaluates it."""
    byte = g.node('FunctionNodeInputBool', 'Byte Tint')
    read = g.node('GeometryNodeInputNamedAttribute', data_type='FLOAT_COLOR')
    read.inputs['Name'].default_value = TINT
    split = g.node('FunctionNodeSeparateColor')
    g.feed(split.inputs[0], read.outputs['Attribute'])
    rgb = g.combine(split.outputs[0], split.outputs[1], split.outputs[2])
    q = g.vec('DIVIDE', g.vec('ROUND', g.vec('MULTIPLY', rgb, (255.0, 255.0, 255.0))), (255.0, 255.0, 255.0))
    # sRGB -> linear, per channel: v / 12.92 at or under 0.04045, else ((v + 0.055) / 1.055) ^ 2.4.
    low = g.vec('DIVIDE', q, (12.92, 12.92, 12.92))
    high = g.vec('POWER', g.vec('DIVIDE', g.vec('ADD', q, (0.055, 0.055, 0.055)), (1.055, 1.055, 1.055)),
                 (2.4, 2.4, 2.4))
    step = g.vec('MULTIPLY', g.vec('ADD', g.vec('SIGN', g.vec('SUBTRACT', q, (0.04045, 0.04045, 0.04045))),
                                   (1.0, 1.0, 1.0)), (0.5, 0.5, 0.5))
    lin = g.vec('ADD', low, g.vec('MULTIPLY', step, g.vec('SUBTRACT', high, low)))
    lx, ly, lz = g.xyz(lin)
    join = g.node('FunctionNodeCombineColor')
    for k, v in enumerate((lx, ly, lz)):
        g.feed(join.inputs[k], v)
    g.feed(join.inputs[3], split.outputs[3])
    neutral = g.node('FunctionNodeInputColor')
    neutral.value = (0.21586, 0.21586, 0.21586, 1.0)   # 128 / 255 decoded: a piece with no Tint gets neutral
    value = g.switch('RGBA', read.outputs['Exists'], neutral.outputs[0], join.outputs[0])
    store = g.node('GeometryNodeStoreNamedAttribute', data_type='BYTE_COLOR', domain='CORNER')
    store.inputs['Name'].default_value = TINT
    g.feed(store.inputs['Geometry'], geo)
    g.feed(store.inputs['Value'], value)
    return g.switch('GEOMETRY', byte.outputs[0], geo, store.outputs['Geometry'])


def groups():
    """The file's own copies of the shared group."""
    return [ng for ng in bpy.data.node_groups
            if ng.get(MARKER) is not None and ng.library is None and ng.bl_idname == 'GeometryNodeTree']


def _scene_owner(scene):
    record = scene.get(SCENE_OWNER)
    return record.get('scene') if isinstance(record, bpy.types.Text) else None


def copied_scenes():
    """The file's own scenes copied from another (Scene > New Scene > Full Copy, Scene.copy) that still share their
    original's atlas settings: the next sync gives each its own settings group and generators."""
    return [s for s in bpy.data.scenes if s.library is None and _scene_owner(s) not in (None, s)]


def ensure_group(scene=None):
    """This scene's settings group. Never remap a file-wide or appended group in place."""
    scene = scene or bpy.context.scene
    group = scene.get(SCENE_GROUP)
    owner = _scene_owner(scene)
    if owner is None and group is not None:
        # Files made before the ownership marker: choose a stable owner once, never by callback order.
        peers = sorted((s for s in bpy.data.scenes if s.get(SCENE_GROUP) == group), key=lambda s: s.name)
        owner = next((s for s in peers if _scene_owner(s) == s), peers[0])
    if (not isinstance(group, bpy.types.GeometryNodeTree) or group.library is not None
            or group.get(MARKER) != VERSION
            or owner != scene):
        group = bpy.data.node_groups.new(GROUP, 'GeometryNodeTree')
        _build(group)
        scene[SCENE_GROUP] = group
    if _scene_owner(scene) != scene:
        # A direct self-pointer is remapped by Scene.copy(). A separate record stays shared with its original
        # owner until the copy gets its own record. Neither a generator nor its atlas stage points back here.
        record = bpy.data.texts.new('PS1 Atlas Scene Ownership')
        record['scene'] = scene
        scene[SCENE_OWNER] = record
    apply_settings(scene, group=group)
    return group


# ---------------------------------------------------------------------------
# Settings: from the scene into the shared group

def settings_values(scene):
    """What the shared group should hold for this scene's atlas settings."""
    from . import spyro_material as sm
    st = scene.ps1_settings
    mat = st.atlas_material
    image = sm.atlas_image(mat)
    cols, rows = sm.atlas_grid(image)
    sized = image is not None and image.size[0] and image.size[1]
    width, height = (image.size[0], image.size[1]) if sized else (cols * sm.CELL_PX, rows * sm.CELL_PX)
    on = bool(mat is not None and st.atlas_start_tile and image is not None and sm.is_atlas(image))
    roles = {}
    for name in _roles():
        tile = sm.role_tile(st, name)
        roles[name] = (float(tile[0]), float(tile[1]), 0.0) if tile else (float(st.atlas_tile_row),
                                                                          float(st.atlas_tile_col), 0.0)
    return {'Atlas': mat, 'On': on, 'Grid': (float(cols), float(rows), 0.0),
            'Inset': (0.5 / width, 0.5 / height, 0.0),
            'Default Tile': (float(st.atlas_tile_row), float(st.atlas_tile_col), 0.0),
            'By Role': bool(st.atlas_role_tiling), 'Byte Tint': getattr(st, 'tint_kind', 'FLOAT') == 'BYTE',
            **{f'Role {k}': v for k, v in roles.items()}}


def _write(group, values):
    for name, value in values.items():
        node = group.nodes.get(name)
        if node is None:
            continue
        if node.bl_idname == 'GeometryNodeInputMaterial':
            if node.material != value:
                node.material = value
        elif node.bl_idname == 'FunctionNodeInputBool':
            if node.boolean != value:
                node.boolean = value
        elif tuple(round(c, 9) for c in node.vector) != tuple(round(c, 9) for c in value):
            node.vector = value


def apply_settings(scene=None, group=None):
    """Write only this scene's owned group. Legacy/appended stages remain untouched until safely bound."""
    scene = scene or bpy.context.scene
    owned = scene.get(SCENE_GROUP)
    if group is not None and group != owned:
        return
    if owned is None:
        return
    if _scene_owner(scene) != scene:
        ensure_group(scene)
        return
    try:
        values = settings_values(scene)
    except (AttributeError, ReferenceError):
        return
    _write(owned, values)


def settings_changed(self, context):
    """A settings property can belong to a scene other than the one currently displayed.

    Dragging a Row or Column slider changes the setting many times a second, and each change synced every live
    piece in the file (about 50 ms with 40 pieces). The first change of a run still syncs at once, as a single change
    always did; a change within DELAY of the one before only writes this scene's own settings group (which every
    bound piece reads, so they all follow the drag) and leaves the full sync for when the changes stop (flush)."""
    scene = getattr(self, 'id_data', None)
    if not isinstance(scene, bpy.types.Scene):
        scene = getattr(context, 'scene', None)
    if scene is None:
        return
    import time
    now = time.monotonic()
    running = bpy.app.timers.is_registered(_settle) or now - _last_change[0] < DELAY
    _last_change[0] = now
    if (not running or not _interactive() or scene.library is not None
            or any(_scene_owner(s) not in (None, s) for s in bpy.data.scenes)):    # a copied scene to repair first
        sync(scene)
        return
    apply_settings(scene)
    _pending[scene.name] = True
    if bpy.app.timers.is_registered(_settle):
        bpy.app.timers.unregister(_settle)
    bpy.app.timers.register(_settle, first_interval=DELAY)


DELAY = 0.25                   # seconds: a setting changed again within this is one drag
_pending = {}                  # scene name -> True: scenes whose full sync waits for the drag to stop
_last_change = [-1e9]


def _interactive():
    """Whether a timer will run later. In a background run (scripts, tests) every change syncs at once."""
    return not bpy.app.background


def _settle():
    flush()
    return None


def flush():
    """Run the full sync a drag left waiting, now (for anything that needs the pieces bound before going on)."""
    if bpy.app.timers.is_registered(_settle):
        bpy.app.timers.unregister(_settle)
    names = list(_pending)
    _pending.clear()
    for name in names:
        scene = bpy.data.scenes.get(name)
        if scene is not None:
            sync(scene)


def unregister():
    if bpy.app.timers.is_registered(_settle):
        bpy.app.timers.unregister(_settle)
    _pending.clear()


# ---------------------------------------------------------------------------
# Pieces: the stage at the end of each live piece's group

def is_stage(node):
    return (node.bl_idname == 'GeometryNodeGroup' and node.node_tree is not None
            and node.node_tree.get(MARKER) is not None)


def has_stage(group):
    return any(is_stage(n) for n in group.nodes)


def _protected(group):
    from . import live_refresh
    return (group is None or group.library is not None or group.bl_idname != 'GeometryNodeTree'
            or group.get(MARKER) is not None or group.get(live_refresh.KEPT)
            or live_refresh.edited(group))


def attach(group, scene=None, lookups=None):
    """Put the stage between a piece's group and its output, once. Returns True when it added it."""
    lookups = lookups or _Lookups()
    if lookups.protected(group):
        return False
    scene = scene or bpy.context.scene
    if scene.library is not None:
        return False
    stages = [n for n in group.nodes if is_stage(n)]
    if stages:
        shared = lookups.settings(scene)
        changed = False
        for stage in stages:
            if stage.node_tree != shared:
                stage.node_tree = shared
                changed = True
        if changed:
            lookups.changed()
        return changed
    targets = []
    for out in (n for n in group.nodes if n.bl_idname == 'NodeGroupOutput'):
        socket = next((s for s in out.inputs if s.type == 'GEOMETRY'), None)
        if socket is not None and socket.is_linked:
            targets.append(socket)
    if not targets:
        return False
    shared = lookups.settings(scene)
    for socket in targets:
        link = socket.links[0]
        source = link.from_socket
        group.links.remove(link)
        stage = group.nodes.new('GeometryNodeGroup')
        stage.node_tree = shared
        stage.name = stage.label = GROUP
        stage.location = (socket.node.location.x - 200, socket.node.location.y)
        group.links.new(source, stage.inputs[0])
        group.links.new(stage.outputs[0], socket)
    group[STAGE] = VERSION
    lookups.changed()
    return True


class _Lookups:
    """What binding works out once instead of once per modifier: whether each group may be changed, the settings
    groups its stages nest, each object's owner scene, which objects use each group, and each scene's settings group.
    Before, every modifier read every object's owner (each a walk through its group's nodes) and fingerprinted its
    group twice, so a Default Tile change in a scene of 120 live pieces took about 5 seconds and grew with the
    square of the pieces. A stage rebound or a group copied clears what it can change (changed)."""

    def __init__(self):
        self._protected, self._settings = {}, {}
        self._scenes_of = None
        self.changed()

    def changed(self):
        self._trees, self._owners, self._users, self._outside = {}, {}, None, {}

    def scenes(self, ob):
        """The scenes holding `ob` (Object.users_scene, which Blender builds by listing every object of every scene
        each time it is read: asked for each object, a sync took the square of the objects, 5 s after a 200-tree
        grove in a 1,700-object file). Read for every object at once and kept, as binding moves no object between
        scenes."""
        if self._scenes_of is None:
            found = {}
            for scene in bpy.data.scenes:
                for o in scene.objects:
                    found.setdefault(o, []).append(scene)
            self._scenes_of = found
        return self._scenes_of.get(ob, ())

    def outside(self, group, scene):
        """The objects using `group` owned by a scene other than `scene` (asked once a modifier, it was a pass over
        the group's users each time: a grove's 200 trees made 40,000 owner lookups)."""
        key = (group, scene)
        if key not in self._outside:
            self._outside[key] = [o for o in self.users(group) if self.owner(o) != scene]
        return self._outside[key]

    def protected(self, group):
        if group is None:
            return True
        if group not in self._protected:
            self._protected[group] = _protected(group)
        return self._protected[group]

    def trees(self, group):
        """The settings groups the stages in `group` nest."""
        if group not in self._trees:
            self._trees[group] = [n.node_tree for n in group.nodes if is_stage(n)]
        return self._trees[group]

    def owner(self, ob):
        if ob not in self._owners:
            self._owners[ob] = owner_scene(ob, self)
        return self._owners[ob]

    def users(self, group):
        """The objects with a modifier using `group`."""
        if self._users is None:
            self._users = {}
            for ob in bpy.data.objects:
                for mod in ob.modifiers:
                    if mod.type == 'NODES' and mod.node_group is not None:
                        users = self._users.setdefault(mod.node_group, [])
                        if not users or users[-1] != ob:
                            users.append(ob)
        return self._users.get(group, ())

    def settings(self, scene):
        """The scene's own settings group (ensure_group), made or split once."""
        if scene not in self._settings:
            self._settings[scene] = ensure_group(scene)
        return self._settings[scene]


def _owned_settings(scene):
    """The scene's settings group when ensure_group would keep it as it is: current, local and owned by the scene."""
    group = scene.get(SCENE_GROUP)
    if (isinstance(group, bpy.types.GeometryNodeTree) and group.library is None and group.get(MARKER) == VERSION
            and _scene_owner(scene) == scene):
        return group
    return None


def owner_scene(ob, lookups=None):
    """A linked object has only one modifier: keep its existing owner, or choose a stable first scene."""
    scenes = sorted(lookups.scenes(ob) if lookups is not None else ob.users_scene, key=lambda s: s.name)
    if not scenes:
        return None
    if len(scenes) == 1:
        return scenes[0]
    lookups = lookups or _Lookups()
    for mod in ob.modifiers:
        group = getattr(mod, 'node_group', None) if mod.type == 'NODES' else None
        if group is not None:
            for tree in lookups.trees(group):
                owners = [s for s in scenes if s.get(SCENE_GROUP) == tree and _scene_owner(s) in (None, s)]
                if len(owners) == 1:
                    return owners[0]
    return scenes[0]


def bind(mod, scene=None, lookups=None, touched=None):
    """Bind a modifier without changing generators used by objects owned by a different scene. `touched` (a dict,
    with `lookups`): a pass over many pieces that writes each scene's settings once at its end (live_refresh.tidy_ui)
    collects there the scenes of pieces already bound."""
    from . import live_refresh
    alone = lookups is None             # one piece (made, converted), not a sync pass over the scene
    lookups = lookups or _Lookups()
    group = mod.node_group
    ob = mod.id_data
    if group is None or ob.library is not None:
        return False
    scene = lookups.owner(ob) or scene or bpy.context.scene
    if scene.library is not None:
        return False
    shared_elsewhere = any(other != ob for other in lookups.outside(group, scene))
    if not shared_elsewhere:
        # Already bound to this scene's settings: nothing to change, so no need to fingerprint the group either
        # (a settings change or a file opening passes through here for every piece).
        trees = lookups.trees(group)
        owned = _owned_settings(scene)
        if trees and owned is not None and all(tree == owned for tree in trees):
            if alone:
                apply_settings(scene)   # as ensure_group would; a sync writes the settings once at its end
            elif touched is not None:
                touched[scene] = True
            return False
    if lookups.protected(group):
        return False
    if shared_elsewhere:
        original = group
        group = original.copy()
        for other in list(lookups.users(original)):
            if other.library is not None or (other != ob and lookups.owner(other) != scene):
                continue
            for target in other.modifiers:
                if target.type == 'NODES' and target.node_group == original:
                    values = live_refresh.read_values(target)
                    target.node_group = group
                    live_refresh.write_values(target, values)
        lookups.changed()
    return attach(group, scene, lookups)


def sync(scene=None):
    """Bind safe generators to their owner scene, then update each scene's own atlas constants."""
    from . import live_refresh
    scenes = [scene] if scene is not None else list(bpy.data.scenes)
    # Repair copied scenes before a setting write can affect their inherited stages. Shared objects retain
    # the original owner; independent copied objects get their own generator before this callback returns.
    scenes += [s for s in bpy.data.scenes if s not in scenes and _scene_owner(s) not in (None, s)]
    lookups = _Lookups()
    for current in scenes:
        if current.library is not None:
            continue
        owned = current.get(SCENE_GROUP)
        if owned is not None:
            lookups.settings(current)  # a duplicated scene must split its settings before looking up object owners
        lookups.changed()
        for ob in list(current.objects):
            if ob.library is not None or lookups.owner(ob) != current:
                continue
            for mod in ob.modifiers:
                group = getattr(mod, 'node_group', None) if mod.type == 'NODES' else None
                if group is not None and live_refresh.is_ps1_group(group):
                    bind(mod, current, lookups)
        apply_settings(current)
