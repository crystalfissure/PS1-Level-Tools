# SPDX-License-Identifier: GPL-3.0-or-later
"""The kind of Tint a file stores: float (0.5 = neutral) or byte (128 = neutral).

Both hold the PS1 value; they differ in how it is stored and how it leaves Blender. The add-on's pieces have always
made a float Tint, exported with FBX Vertex Colors Linear. Ported levels and Sprotile's painted blends store
a byte Tint with a painted alpha, exported with Vertex Colors sRGB, which is what the production Unreal master reads.
One FBX export holds one kind: float under sRGB goes out lighter (0.5 as 0.735), byte under Linear darker (128 as
0.216). So a file picks one kind and everything the add-on makes follows it:

- new meshes, bakes, Spyro Atlas Material's Use On Selected Meshes and Convert to One Atlas give a mesh the file's
  kind, by PS1 value (a float 0.5 becomes byte 128 and back; alpha kept);
- live pieces store it in the scene's atlas tiles stage (atlas_tiles: 'Byte Tint'), which every live piece ends with
  and which is never cached, so the shipped node groups stay as they are. Geometry Nodes encodes a colour it stores
  as a byte (0.5 would become 188), so the stage decodes the PS1 value first and the byte comes out 128;
- the add-on's own materials read Tint through one shared shader group, 'PS1 Tint Value'. A Color Attribute node
  reads a byte colour decoded (128 as 0.216) and a float one as stored; with Byte on, the group encodes the value
  back, so a byte Tint shows by its stored value and a ported level looks as light in Blender as a new piece.

Set Tint Kind (the Atlas Material area of the sidebar) changes the kind for the whole file and converts every mesh
whose materials are all the add-on's, so nothing is left reading the wrong way. A mesh with a material of its own (a
port's material, an artist's graph) keeps its Tint as it is, and that material is never rewired.
"""

import bpy
from bpy.props import EnumProperty

TINT = "Tint"
KINDS = (
    ('FLOAT', "Float (FBX Linear)",
     "Tint is a float colour, 0.5 = neutral. Export FBX with Vertex Colors Linear. What the add-on has always made"),
    ('BYTE', "Byte (FBX sRGB)",
     "Tint is a byte colour, 128 = neutral, as ported levels and Sprotile's painted blends store it. Export FBX with "
     "Vertex Colors sRGB, which the production Unreal master reads"),
)
NEUTRAL_BYTE = 128 / 255
SHADER_GROUP = "PS1 Tint Value"
SHADER_MARKER = "ps1_tint_value"
SHADER_VERSION = 1
BYTE_NODE = "Byte"
OWN_MATERIAL_TAGS = ('ps1_spyro_atlas', 'ps1_spyro_colour', 'ps1_preview')


# ---------------------------------------------------------------------------
# The file's kind

def kind(scene=None):
    """'FLOAT' or 'BYTE': the kind the scene's settings name (the active scene's by default)."""
    scene = scene or getattr(bpy.context, 'scene', None)
    st = getattr(scene, 'ps1_settings', None) if scene is not None else None
    return getattr(st, 'tint_kind', 'FLOAT') or 'FLOAT'


def is_byte(scene=None):
    return kind(scene) == 'BYTE'


def data_type(scene=None):
    """The colour attribute type a new Tint gets."""
    return 'BYTE_COLOR' if is_byte(scene) else 'FLOAT_COLOR'


def field(attr):
    """The field that reads and writes an attribute's stored value: a float's colour, a byte's stored value / 255."""
    return 'color' if attr.data_type == 'FLOAT_COLOR' else 'color_srgb'


def new_tint(me, name=TINT, domain='CORNER', scene=None):
    """A new Tint layer of the file's kind (values left for the caller)."""
    return me.color_attributes.new(name, data_type(scene), domain)


def fill(attr, value, alpha=1.0):
    """Every element of a Tint at one PS1 value; a byte's neutral 0.5 is written as exactly 128."""
    n = len(attr.data)
    if not n:
        return
    if attr.data_type != 'FLOAT_COLOR' and abs(value - 0.5) < 1e-6:
        value = NEUTRAL_BYTE
    attr.data.foreach_set(field(attr), [value, value, value, alpha] * n)


def conform(me, name=TINT, scene=None):
    """Give a mesh's Tint the file's kind, by PS1 value. Returns 'byte', 'float' or None (nothing to change)."""
    from . import spyro_material as sm
    a = me.color_attributes.get(name)
    if a is None:
        return None
    if is_byte(scene):
        return 'byte' if a.data_type == 'FLOAT_COLOR' and sm.byte_tint(me, name) else None
    return 'float' if a.data_type == 'BYTE_COLOR' and sm.float_tint(me, name) else None


# ---------------------------------------------------------------------------
# The shader side: one shared group the add-on's materials read Tint through

def _build_shader_group(ng):
    ng.nodes.clear()
    for item in list(ng.interface.items_tree):
        ng.interface.remove(item)
    ng.interface.new_socket('Tint', in_out='INPUT', socket_type='NodeSocketColor')
    ng.interface.new_socket('Tint', in_out='OUTPUT', socket_type='NodeSocketColor')
    nodes, links = ng.nodes, ng.links
    gi = nodes.new('NodeGroupInput')
    gi.location = (-900, 0)
    go = nodes.new('NodeGroupOutput')
    go.location = (500, 0)
    byte = nodes.new('ShaderNodeValue')
    byte.name = byte.label = BYTE_NODE
    byte.outputs[0].default_value = 0.0
    byte.location = (100, 200)

    x = [-700]

    def vec(op, a, b=None, c=None):
        n = nodes.new('ShaderNodeVectorMath')
        n.operation = op
        n.location = (x[0], -150)
        x[0] += 150
        for i, v in enumerate((a, b, c)):
            if v is None:
                continue
            if isinstance(v, bpy.types.NodeSocket):
                links.new(v, n.inputs[i])
            else:
                n.inputs[i].default_value = (v, v, v)
        return n.outputs[0]

    # linear -> sRGB, per channel: 12.92 v at or under 0.0031308, else 1.055 v^(1/2.4) - 0.055. A Color Attribute node
    # decodes a byte colour (stored / 255 -> linear); this gives the stored value back.
    v = vec('MAXIMUM', gi.outputs[0], 0.0)
    low = vec('SCALE', v)
    low.node.inputs['Scale'].default_value = 12.92
    high = vec('MULTIPLY_ADD', vec('POWER', v, 1.0 / 2.4), 1.055, -0.055)
    step = vec('MULTIPLY', vec('ADD', vec('SIGN', vec('SUBTRACT', v, 0.0031308)), 1.0), 0.5)
    encoded = vec('MULTIPLY_ADD', step, vec('SUBTRACT', high, low), low)

    mix = nodes.new('ShaderNodeMix')
    mix.data_type = 'RGBA'
    mix.blend_type = 'MIX'
    mix.location = (300, 0)
    links.new(byte.outputs[0], mix.inputs[0])
    links.new(gi.outputs[0], mix.inputs[6])
    links.new(encoded, mix.inputs[7])
    links.new(mix.outputs[2], go.inputs[0])
    ng[SHADER_MARKER] = SHADER_VERSION


def shader_group(scene=None):
    """The file's 'PS1 Tint Value' group (made if missing), its Byte switch set to the file's kind."""
    ng = next((g for g in bpy.data.node_groups if g.get(SHADER_MARKER) == SHADER_VERSION and g.library is None
               and g.bl_idname == 'ShaderNodeTree'), None)
    if ng is None:
        ng = bpy.data.node_groups.new(SHADER_GROUP, 'ShaderNodeTree')
        _build_shader_group(ng)
    set_shader_byte(ng, is_byte(scene))
    return ng


def set_shader_byte(ng, on):
    node = ng.nodes.get(BYTE_NODE)
    if node is not None and node.outputs[0].default_value != float(on):
        node.outputs[0].default_value = float(on)


def own_material(mat):
    """One of the add-on's own vertex-lit materials (atlas, flat colour, greybox preview): never an artist's."""
    return (mat is not None and mat.library is None and mat.node_tree is not None
            and any(mat.get(tag) for tag in OWN_MATERIAL_TAGS))


def read_through(mat, scene=None):
    """Route the material's Tint reader through the shared group, once. Returns True when it changed the material."""
    if not own_material(mat):
        return False
    nt = mat.node_tree
    attr = mat.get('ps1_tint_attr', TINT)
    readers = [n for n in nt.nodes if n.type == 'VERTEX_COLOR' and (n.layer_name or TINT) == attr]
    changed = False
    group = None
    for reader in readers:
        out = reader.outputs['Color']
        targets = [link.to_socket for link in out.links]
        if not targets or all(s.node.type == 'GROUP' and s.node.node_tree is not None
                              and s.node.node_tree.get(SHADER_MARKER) for s in targets):
            continue
        group = group or shader_group(scene)
        node = nt.nodes.new('ShaderNodeGroup')
        node.node_tree = group
        node.name = node.label = SHADER_GROUP
        node.location = (reader.location.x + 180, reader.location.y - 120)
        for socket in targets:
            for link in [lk for lk in out.links if lk.to_socket == socket]:
                nt.links.remove(link)
            nt.links.new(node.outputs[0], socket)
        nt.links.new(out, node.inputs[0])
        changed = True
    return changed


# ---------------------------------------------------------------------------
# Changing the kind

def _meshes_to_convert(name):
    """Local meshes with a Tint whose material slots (including per-object overrides) are all the add-on's (or empty)."""
    custom_override = {ob.data for ob in bpy.data.objects if ob.type == 'MESH' and ob.data is not None
                       and any(slot.link == 'OBJECT' and slot.material is not None and not own_material(slot.material)
                               for slot in ob.material_slots)}
    for me in bpy.data.meshes:
        if me.library is not None or me in custom_override or me.color_attributes.get(name) is None:
            continue
        if all(m is None or own_material(m) for m in me.materials):
            yield me


def apply_kind(new_kind, context=None):
    """Make `new_kind` the file's Tint kind. Returns (meshes converted, meshes skipped while edited, materials)."""
    context = context or bpy.context
    from . import atlas_tiles
    for scene in bpy.data.scenes:
        st = getattr(scene, 'ps1_settings', None)
        if st is not None and scene.library is None and st.tint_kind != new_kind:
            st.tint_kind = new_kind
    group = shader_group(context.scene)
    set_shader_byte(group, new_kind == 'BYTE')
    materials = sum(read_through(m, context.scene) for m in bpy.data.materials)
    editing = {ob.data for ob in bpy.data.objects if ob.type == 'MESH' and ob.mode == 'EDIT'}
    names = {getattr(s.ps1_settings, 'colour_attr', TINT) or TINT for s in bpy.data.scenes
             if getattr(s, 'ps1_settings', None) is not None}
    converted, skipped = 0, 0
    target_type = 'BYTE_COLOR' if new_kind == 'BYTE' else 'FLOAT_COLOR'
    for name in names:
        for me in list(_meshes_to_convert(name)):
            if me in editing:
                a = me.color_attributes.get(name)
                if a is not None and a.data_type != target_type:
                    skipped += 1
                continue
            if conform(me, name, context.scene):
                converted += 1
    for scene in bpy.data.scenes:
        if scene.library is None:
            atlas_tiles.sync(scene)
    for ob in bpy.data.objects:
        if any(m.type == 'NODES' for m in ob.modifiers):
            ob.update_tag()
    return converted, skipped, materials


class PS1_OT_set_tint_kind(bpy.types.Operator):
    """Choose how this file stores Tint, for every scene: Float (0.5 = neutral, export FBX with Vertex Colors Linear)
or Byte (128 = neutral, as ported levels and Sprotile's painted blends store it; export with Vertex Colors sRGB).
Meshes on the add-on's materials are converted by PS1 value, alpha kept; live pieces follow at once"""
    bl_idname = "ps1.set_tint_kind"
    bl_label = "Set Tint Kind"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name="Tint Kind", items=KINDS, default='FLOAT')

    def execute(self, context):
        converted, skipped, materials = apply_kind(self.kind, context)
        how = "Vertex Colors sRGB" if self.kind == 'BYTE' else "Vertex Colors Linear"
        label = dict((k, n) for k, n, _ in KINDS)[self.kind]
        parts = [f"Tint is {label.split(' (')[0].lower()}: export FBX with {how}"]
        if converted:
            parts.append(f"{converted} mesh{'es' if converted != 1 else ''} converted")
        if materials:
            parts.append(f"{materials} material{'s' if materials != 1 else ''} updated")
        if skipped:
            parts.append(f"{skipped} mesh{'es' if skipped != 1 else ''} in Edit Mode left as "
                         f"{'they were' if skipped != 1 else 'it was'}: leave Edit Mode and set it again")
        self.report({'WARNING'} if skipped else {'INFO'}, "; ".join(parts))
        return {'FINISHED'}


def draw(layout, st):
    """The Tint kind line under the Atlas Material."""
    label = dict((k, n) for k, n, _ in KINDS).get(st.tint_kind, KINDS[0][1])
    layout.operator_menu_enum("ps1.set_tint_kind", "kind", text=f"Tint: {label}", icon='COLOR')


classes = (PS1_OT_set_tint_kind,)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
