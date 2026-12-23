# SPDX-License-Identifier: GPL-3.0-or-later
"""Bake to Mesh, and the curve and deform tools (sizes in tiles): Array along Curve, Bend Cuts, the deform modifiers and
Lattice Wrap."""
import math
import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Matrix, Vector
from . import contract
from .core_mesh import _activate, _to_object_mode, _tri_count, bake_object_to_mesh, mesh_from_evaluated
from .core_settings import settings, tile_size


class PS1_OT_bake_mesh(bpy.types.Operator):
    """Bake the selected objects (paths, arrays, screws, anything with modifiers) into new
mesh objects. The originals are kept, just hidden"""
    bl_idname = "ps1.bake_mesh"
    bl_label = "Convert to Mesh Copies"
    bl_options = {'REGISTER', 'UNDO'}

    hide_source: BoolProperty(name="Hide Originals", default=True, description="Hide the live piece and its guide once the editable mesh exists. They stay in the file")
    cap_flat_openings: BoolProperty(name="Cap Flat Tops", default=False,
                                    description="Fill upward-facing horizontal holes (the open tops of Screw shapes) "
                                                "with quad grids - no centre pole. Undersides stay open")
    snap: BoolProperty(name="Snap to Lattice", default=True,
                       description="Snap the baked copy to the scene lattice (Level Units)")
    rebuild: contract.rebuild_prop()

    def execute(self, context):
        _to_object_mode(context)
        made, skipped = [], []
        selected = list(context.selected_objects)
        active = context.view_layer.objects.active
        prev = contract.previous_output(context, self)
        if prev is not None:
            err = contract.source_problem(context, prev)
            if err:
                self.report({'ERROR'}, err)
                return {'CANCELLED'}
            todo = contract.recorded_sources(prev)
            contract.reveal(todo)
        else:
            # a finished PS1 piece, or a mesh made by hand, with no modifiers is a mesh already: a copy would only
            # duplicate it and hide the original (Select All, then Convert, did that to every hand-made mesh)
            todo, plain = [], []
            for o in _bend_guides_as_pieces(context, context.selected_objects):
                if o.modifiers or (o.get('ps1_op') is None and o.type != 'MESH'):
                    todo.append(o)
                elif o.get('ps1_op') is None:
                    plain.append(o.name)
            if plain:
                skipped.append(_names(plain) + (' is' if len(plain) == 1 else ' are') + ' already a mesh with no '
                               'modifiers')
            # A wall, cliff or mountain guide bakes through its own bake (roles, materials, Tint, Return to Guide):
            # Convert to Mesh Copies covers what the retired Bake Live Curve to Editable Mesh did for them
            from .spline_shapes import is_shape
            for guide in [o for o in todo if is_shape(o)]:
                todo.remove(guide)
                for o in context.selected_objects:
                    o.select_set(False)
                _activate(context, guide)
                try:
                    done = bpy.ops.ps1.spline_shape_bake('EXEC_DEFAULT', edit=False)
                except RuntimeError as exc:
                    # the guide's own bake refuses with an error (Live Surface off, no live generator, no surface):
                    # that guide is skipped and said why, as a Python error it stopped the whole conversion
                    done = None
                    why = str(exc).strip().splitlines()[0] if str(exc).strip() else 'its bake failed'
                    skipped.append(f"{guide.name}: {why.removeprefix('Error: ')}")
                if done == {'FINISHED'} and context.active_object is not guide:
                    made.append(context.active_object)
                    if self.hide_source:
                        guide.hide_set(True)
                        guide.hide_render = True
                    else:
                        guide.hide_set(False)
                        guide.hide_render = False
        kinds = {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT'}
        # every piece's mesh from one evaluation: linking one piece's copy and hiding its source made Blender rebuild
        # the whole file's relations before the next piece (0.15 s a piece at 1,700 objects)
        graph = context.evaluated_depsgraph_get()
        meshes = {ob: mesh_from_evaluated(ob, graph, preserve_all_data_layers=True) for ob in todo if ob.type in kinds}
        faceless, baked, inspect_copies = [], [], []
        from . import live_bake_check
        try:
            for ob in todo:
                if ob.type not in kinds:
                    continue
                was_hidden = (ob.hide_get(), ob.hide_render)
                new = bake_object_to_mesh(context, ob, "_mesh", self.hide_source,
                                          snap=self.snap and settings(context).snap, cap=self.cap_flat_openings,
                                          mesh=meshes.pop(ob, None))
                if len(new.data.polygons):
                    # a PS1 output keeps the roles it already carries; anything else is classed by the way its faces
                    # face in the world (by the mesh's own normals, a piece turned over got paving underneath)
                    keep = new.data.attributes.get('ps1_surface_role') is not None
                    roles = None if keep else contract.classify_by_slope(new.data, top='paving',
                                                                         matrix=ob.matrix_world)
                    contract.stamp(context, new, self, [ob], roles=roles, previous=prev)
                    made.append(new)
                    baked.append(ob)
                    if live_bake_check.is_live_piece(ob):
                        inspect_copies.append(new)
                else:
                    # no faces (a curve with no Extrude or Bevel makes only edges): nothing to export, so no copy,
                    # and it stays in sight
                    bpy.data.objects.remove(new)
                    ob.hide_set(was_hidden[0])
                    ob.hide_render = was_hidden[1]
                    faceless.append(ob.name)
        finally:
            for me in meshes.values():                   # an error stopped the conversion part way
                if me.users == 0:
                    bpy.data.meshes.remove(me)
        if self.hide_source:
            _hide_bend_guides(context, baked)
        if faceless:
            skipped.append(_names(faceless) + (' makes' if len(faceless) == 1 else ' make') + ' no faces')
        if not made:
            for o in context.selected_objects:            # a refusal leaves the selection as it was
                o.select_set(False)
            for o in selected:
                if o.name in context.view_layer.objects:
                    o.select_set(True)
            context.view_layer.objects.active = active
            if skipped:
                self.report({'WARNING'}, 'Nothing converted. ' + '; '.join(skipped))
            else:
                self.report({'WARNING'}, "Nothing to convert: no selected curve or mesh makes any geometry. Select the "
                                         "paths, arrays or shapes to convert (finished PS1 pieces without modifiers are "
                                         "already meshes)")
            return {'CANCELLED'}
        if skipped:
            self.report({'WARNING'}, 'Not converted: ' + '; '.join(skipped))
        if prev is not None and any(o.get('ps1_live_asset') in ('live_cave', 'live_tunnel') for o in todo):
            # cave bakes honour Keep Earlier Builds (off: a rebuild replaces the earlier bake), as the
            # retired curve-cave bake did
            contract.finish_replacement(context, prev)
        for o in context.selected_objects:
            o.select_set(False)
        for o in made:
            o.select_set(True)
        context.view_layer.objects.active = made[-1]
        tris = sum(_tri_count(o.data) for o in made)
        # Check the actual mesh after snapping and capping. The width estimate
        # on a curve cannot predict all crossings after a modifier is edited.
        from . import edit_common as E, mesh_workshop
        problems = {}
        for copy in inspect_copies:
            bm = bmesh.new()
            try:
                bm.from_mesh(copy.data)
                bm.normal_update()
                counts = mesh_workshop.level_audit(context, copy, bm)
                faults = [k for k in E.GEOMETRY_CHECKS if counts[k]]
                if faults:
                    problems[copy.name] = E.fault_words(faults)
            finally:
                bm.free()
        summary = f"Baked {len(made)} object(s), {tris} tris"
        if problems:
            first = next(iter(problems))
            self.report({'WARNING'}, f"{summary}. Inspect {_names(problems)} with Check Level Mesh. "
                                     f"{first} has {problems[first]}. The live originals are kept.")
        else:
            self.report({'INFO'}, summary)
        return {'FINISHED'}


def _names(names, most=4):
    """'A', 'A and B', 'A, B, C and 2 more'."""
    names = list(names)
    if len(names) > most:
        return ', '.join(names[:most - 1]) + f' and {len(names) - most + 1} more'
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]


def _bend_guides_as_pieces(context, objects):
    """The objects with each Live Bend guide replaced by the piece it bends, each once. Live Bend leaves its guide
    selected and says Convert to Mesh Copies bakes it, but a guide alone makes no faces (nothing converted)."""
    from .live_bend import bent_piece
    out = []
    for o in objects:
        piece = bent_piece(o) if o.type == 'CURVE' else None
        out.append(piece if piece is not None and piece.name in context.view_layer.objects else o)
    return list(dict.fromkeys(out))


def _hide_bend_guides(context, pieces):
    """Hide Originals hides the Live Bend guides of the converted pieces too. A guide that a piece still in sight
    follows stays (a piece copied alone with Shift+D shares its guide)."""
    from .live_bend import guide_of
    guides = {g for g in map(guide_of, pieces) if g is not None}
    if not guides:
        return
    done = set(pieces)
    for o in context.view_layer.objects:
        if o not in done and not o.hide_get():
            guides.discard(guide_of(o))
    for g in guides:
        if g.name in context.view_layer.objects:
            g.select_set(False)
            g.hide_set(True)
        g.hide_render = True


# ---------------------------------------------------------------------------
# Curves & deforms  (sizes in tiles)
# ---------------------------------------------------------------------------

class PS1_OT_array_along_curve(bpy.types.Operator):
    """Select a segment mesh (any piece running along +X from its origin; Bend Cuts gives it rows to bend), then
shift-select a curve (active): repeats the segment along the curve with Array (Fit Curve) + Curve modifiers"""
    bl_idname = "ps1.array_along_curve"
    bl_label = "Array Along Curve"
    bl_options = {'REGISTER', 'UNDO'}

    merge: BoolProperty(name="Merge Seams", default=True,
                        description='Weld the touching ends of neighbouring copies into one mesh')
    snap_to_curve: BoolProperty(name="Move Segment to Curve", default=True,
                                description="Put the segment at the curve's origin, turned as the curve is, at its own "
                                            "size (required for the Curve modifier)")

    def execute(self, context):
        sel = context.selected_objects
        curves = [o for o in sel if o.type == 'CURVE']
        meshes = [o for o in sel if o.type == 'MESH']
        if not curves or not meshes:
            self.report({'ERROR'}, "Select the segment mesh, then Shift-click the curve (so both are selected), "
                                   "and run Array Along Curve again")
            return {'CANCELLED'}
        if len(meshes) > 1:
            # each would start at the curve's start, one over the other (so say so)
            self.report({'ERROR'}, f"Select one segment mesh and the curve ({len(meshes)} meshes are selected: "
                                   f"{_names(o.name for o in meshes)}). To repeat them together, join them into one "
                                   "segment first (Ctrl+J)")
            return {'CANCELLED'}
        act = context.active_object
        curve = act if act in curves else curves[0]
        seg = meshes[0]
        if not seg.is_editable:
            self.report({'WARNING'}, 'Make the segment object local before adding modifiers (Object > Relations > Make Local)')
            return {'CANCELLED'}
        if curve.data.twist_mode != 'Z_UP' and not curve.is_editable:
            self.report({'WARNING'}, 'Make the curve object local before setting its twist (Object > Relations > Make Local)')
            return {'CANCELLED'}
        # Fit Curve counts copies along the curve's length times one average scale, and the Curve modifier bends the
        # segment in the curve's own space: an uneven scale gives the wrong count and a stretched path
        sc = curve.matrix_world.to_scale()
        size = max(abs(c) for c in sc)
        if size < 1e-9 or size - min(abs(c) for c in sc) > 1e-4 * size:
            self.report({'WARNING'}, f'{curve.name} is scaled unevenly ({sc.x:.3g}, {sc.y:.3g}, {sc.z:.3g}); apply '
                                     'its scale first (Ctrl+A > Scale)')
            return {'CANCELLED'}
        segment_scale = tuple(seg.matrix_world.col[i].to_3d().length for i in range(3))
        if min(segment_scale) < 1e-8:
            self.report({'WARNING'}, 'Give the segment and its parents nonzero Scale on every axis before fitting the curve')
            return {'CANCELLED'}
        if self.snap_to_curve:
            placed = curve.matrix_world @ Matrix.Diagonal(tuple(c / size for c in segment_scale) + (1.0,))
            original = seg.matrix_basis.copy()
            seg.matrix_world = placed
            context.view_layer.update()
            if any((a - b).length > 1e-5 * max(1.0, b.length) for a, b in zip(seg.matrix_world.col, placed.col)):
                seg.matrix_basis = original
                self.report({'WARNING'}, 'Could not align the segment at its current size. Check its parent scale and '
                            'transform constraints, or turn off Move Segment to Curve')
                return {'CANCELLED'}
        # a second run (another curve, Merge Seams) updates the pair an earlier run made: a second pair stacked on it
        # arrayed and bent the path again
        arr, cm = _curve_pair(seg)
        if arr is None:
            arr = seg.modifiers.new("Array", 'ARRAY')
        arr.fit_type = 'FIT_CURVE'
        arr.curve = curve
        arr.use_relative_offset = True
        arr.relative_offset_displace = (1.0, 0.0, 0.0)
        arr.use_merge_vertices = self.merge
        arr.merge_threshold = 1e-3 * tile_size(context)
        if cm is None:
            cm = seg.modifiers.new("Curve", 'CURVE')
            seg.modifiers.move(len(seg.modifiers) - 1, list(seg.modifiers).index(arr) + 1)   # straight after its Array
        cm.object = curve
        cm.deform_axis = 'POS_X'
        _array_scale_modifiers(seg, arr, abs(segment_scale[0] - 1.0) > 1e-6)
        if curve.data.twist_mode != 'Z_UP':
            if curve.data.users > 1 or curve.data.library is not None:
                curve.data = curve.data.copy()
            curve.data.twist_mode = 'Z_UP'
        _activate(context, seg)
        note = _overhang_note(context, seg, cm, curve, size)
        self.report({'INFO'}, note + "Edit the curve to reshape the path. The segment must run along +X from its origin")
        return {'FINISHED'}


def _curve_pair(seg):
    """(the Array set to Fit Curve, the first Curve modifier after it) the segment has, or None for either."""
    mods = list(seg.modifiers)
    arr = next((m for m in mods if m.type == 'ARRAY' and m.fit_type == 'FIT_CURVE'), None)
    if arr is None:
        return None, None
    return arr, next((m for m in mods[mods.index(arr) + 1:] if m.type == 'CURVE'), None)


_ARRAY_FIT_SCALE = 'ps1_array_fit_scale'


def _array_scale_group():
    group = next((g for g in bpy.data.node_groups if g.get(_ARRAY_FIT_SCALE)), None)
    if group is not None:
        return group
    group = bpy.data.node_groups.new('PS1 Array Fit Scale', 'GeometryNodeTree')
    group.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    inverse = group.interface.new_socket(name='Inverse', in_out='INPUT', socket_type='NodeSocketBool')
    inverse.hide_in_modifier = True
    group.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    nodes, link = group.nodes, group.links.new
    inputs = nodes.new('NodeGroupInput')
    owner = nodes.new('GeometryNodeSelfObject')
    info = nodes.new('GeometryNodeObjectInfo')
    info.transform_space = 'ORIGINAL'
    separate = nodes.new('ShaderNodeSeparateXYZ')
    magnitude = nodes.new('ShaderNodeMath')
    magnitude.operation = 'ABSOLUTE'
    reciprocal = nodes.new('ShaderNodeMath')
    reciprocal.operation = 'DIVIDE'
    reciprocal.inputs[0].default_value = 1.0
    choose = nodes.new('GeometryNodeSwitch')
    choose.input_type = 'FLOAT'
    axes = nodes.new('ShaderNodeCombineXYZ')
    axes.inputs['Y'].default_value = axes.inputs['Z'].default_value = 1.0
    scale = nodes.new('GeometryNodeTransform')
    output = nodes.new('NodeGroupOutput')
    link(owner.outputs[0], info.inputs['Object'])
    link(info.outputs['Scale'], separate.inputs[0])
    link(separate.outputs['X'], magnitude.inputs[0])
    link(magnitude.outputs[0], reciprocal.inputs[1])
    link(inputs.outputs['Inverse'], choose.inputs['Switch'])
    link(magnitude.outputs[0], choose.inputs['False'])
    link(reciprocal.outputs[0], choose.inputs['True'])
    link(choose.outputs[0], axes.inputs['X'])
    link(axes.outputs[0], scale.inputs['Scale'])
    link(inputs.outputs['Geometry'], scale.inputs['Geometry'])
    link(scale.outputs['Geometry'], output.inputs['Geometry'])
    for index, node in enumerate((owner, info, separate, magnitude, reciprocal, choose, axes, scale, output)):
        node.location = (index * 215 - 1040, -255 if index < 7 else 80)
    inputs.location = (-1040, 125)
    group[_ARRAY_FIT_SCALE] = True
    return group


def _array_scale_modifiers(seg, arr, needed):
    """Fit Curve compares world curve length to local segment length. Feed it world X and restore local X afterward."""
    previous = [m for m in seg.modifiers if m.type == 'NODES' and m.node_group and m.node_group.get(_ARRAY_FIT_SCALE)]
    for mod in previous:
        seg.modifiers.remove(mod)
    if not needed:
        return
    group = _array_scale_group()
    from .package import core
    inverse = core()._iface_identifier(group, 'Inverse')
    for name, offset in (('Fit Curve Scale', 0), ('Restore Segment Scale', 1)):
        index = list(seg.modifiers).index(arr) + offset
        mod = seg.modifiers.new(name, 'NODES')
        mod.node_group = group
        mod.show_expanded = False
        core().gn_set(mod, inverse, bool(offset))
        seg.modifiers.move(len(seg.modifiers) - 1, index)


def _number(value):
    return f'{value:.2f}'.rstrip('0').rstrip('.')


def _overhang_note(context, seg, cm, curve, size):
    """What the report says about the curve's end. Fit Curve makes whole copies, enough to cover the curve's length
    and one more (int(length / segment) + 1), so the last runs past the end by up to a whole segment; on a curve a
    whole number of segments long, rounding in Blender decides whether it runs a whole segment past or none. So
    the Array's own result is measured: its length along the curve's X (as the Curve modifier reads it) with the Curve
    modifier off for a moment."""
    spline = curve.data.splines[0] if curve.data.splines else None      # the Curve modifier follows the first
    if spline is None:
        return ''
    t = tile_size(context)
    shown = cm.show_viewport
    cm.show_viewport = False
    try:
        box = seg.evaluated_get(context.evaluated_depsgraph_get()).bound_box
        # in the curve's space, where the Curve modifier reads it (a segment not moved to the curve keeps its own scale)
        to_curve = curve.matrix_world.inverted_safe() @ seg.matrix_world
        xs = [(to_curve @ Vector(c)).x for c in box]
        reach = (max(xs) - min(xs)) * size
    finally:
        cm.show_viewport = shown
    length = spline.calc_length() * size
    over = _number((reach - length) / t)
    if (reach - length) < 0.01 * t:
        return ''
    over += ' tile' if over == '1' else ' tiles'
    if spline.use_cyclic_u:
        return (f"Fit Curve covers the {_number(length / t)}-tile loop with whole segments, so the last overlaps the "
                f"first by {over}. ")
    return (f"Fit Curve covers the {_number(length / t)}-tile curve with whole segments, so the last runs {over} past "
            "its end. ")


# (radius, height) in tiles, bottom to top; radius 0 closes onto the axis

def _bend_cuts(me, axis_index, cuts):
    """Slice a mesh into `cuts`+1 even slabs along one local axis (shape unchanged)."""
    if cuts <= 0 or not me.vertices:
        return
    bm = bmesh.new()
    bm.from_mesh(me)
    lo = min(v.co[axis_index] for v in bm.verts)
    hi = max(v.co[axis_index] for v in bm.verts)
    if hi - lo < 1e-9:
        bm.free()
        return
    no = Vector((0, 0, 0))
    no[axis_index] = 1.0
    for k in range(1, cuts + 1):
        co = Vector((0, 0, 0))
        co[axis_index] = lo + (hi - lo) * k / (cuts + 1)
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        bmesh.ops.bisect_plane(bm, geom=geom, dist=(hi - lo) * 1e-6, plane_co=co, plane_no=no)
    bm.to_mesh(me)
    bm.free()
    me.update()


_AXES = [('X', "X", ""), ('Y', "Y", ""), ('Z', "Z", "")]


class PS1_OT_bend_cuts(bpy.types.Operator):
    """Add evenly spaced cuts along an axis so deforms (Bend, Twist, Curve, Lattice) have
something to bend. Shape doesn't change"""
    bl_idname = "ps1.bend_cuts"
    bl_label = "Add Bend Cuts"
    bl_options = {'REGISTER', 'UNDO'}

    axis: EnumProperty(name="Along", items=_AXES, default='X',
                       description="The object's own axis the cuts are spaced along, evenly from one end of the mesh "
                                   "to the other")
    cuts: IntProperty(name="Cuts", default=8, min=1, max=256,
                      description='How many cuts across the mesh along the axis')

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None or ob.type != 'MESH':
            cls.poll_message_set('Select a mesh object (click it so it is active)')
            return False
        return True

    def execute(self, context):
        _to_object_mode(context)
        ob = context.active_object
        if ob.data.users > 1:
            self.report({'ERROR'}, "This mesh is shared by several objects. Make it single-user first "
                                   "(Object > Relations > Make Single User > Object & Data)")
            return {'CANCELLED'}
        before = len(ob.data.polygons)
        if not before:
            self.report({'WARNING'}, f"{ob.name} has no faces of its own to cut"
                                     + (". Use Convert to Mesh Copies on a live piece first" if ob.modifiers else ''))
            return {'CANCELLED'}
        _bend_cuts(ob.data, "XYZ".index(self.axis), self.cuts)
        added = len(ob.data.polygons) - before
        self.report({'INFO'} if added else {'WARNING'},
                    f"{ob.name}: {self.cuts} cuts along {self.axis}, {added} more faces" if added else
                    f"{ob.name}: no cuts added: along {self.axis} it is flat or already cut there. Try another axis")
        return {'FINISHED'} if added else {'CANCELLED'}


class PS1_OT_deform_add(bpy.types.Operator):
    """Add a Simple Deform (Bend/Twist/Taper/Stretch), optionally adding the cuts it needs"""
    bl_idname = "ps1.deform_add"
    bl_label = "Add Simple Deform"
    bl_options = {'REGISTER', 'UNDO'}

    method: EnumProperty(name="Method", items=[
        ('BEND', "Bend", "Curl the mesh (arches, curled rock shelves)"),
        ('TWIST', "Twist", "Twist around the axis (spiral pillars, horns)"),
        ('TAPER', "Taper", "Shrink one end (spires, tree trunks)"),
        ('STRETCH', "Stretch", "Squash and stretch"),
    ], default='BEND')
    axis: EnumProperty(name="Axis", items=_AXES, default='Z',
                       description="Bend: the axis it curls around (Z curls a mesh that runs along X; "
                                   "X or Y curls a mesh that runs along Z). Others: the axis it acts along")
    angle: FloatProperty(name="Angle", subtype='ANGLE', default=math.radians(90), min=math.radians(-720), max=math.radians(720),
                         description='Bend and Twist: how far the mesh turns over its length')
    factor: FloatProperty(name="Factor", default=0.5, min=-100.0, max=100.0,
                          description='Taper and Stretch: how strongly')
    cuts: IntProperty(name="Auto Cuts", default=8, min=0, max=256,
                      description="Cuts added along the deform direction first (0 = none)")

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None or ob.type != 'MESH':
            cls.poll_message_set('Select a mesh object (click it so it is active)')
            return False
        return True

    def execute(self, context):
        _to_object_mode(context)
        ob = context.active_object
        if self.method == 'BEND':
            cut_axis = {'X': 2, 'Y': 2, 'Z': 0}[self.axis]
        else:
            cut_axis = "XYZ".index(self.axis)
        if self.cuts and ob.data.users > 1:
            # Add Bend Cuts' rule: cutting a shared mesh cuts every object using it (and without the
            # cuts the deform has no rows to bend)
            self.report({'ERROR'}, "This mesh is shared by several objects, and Auto Cuts would cut them all. Make it "
                                   "single-user first (Object > Relations > Make Single User > Object & Data)")
            return {'CANCELLED'}
        if self.cuts:
            _bend_cuts(ob.data, cut_axis, self.cuts)
        m = ob.modifiers.new(self.method.title(), 'SIMPLE_DEFORM')
        m.deform_method = self.method
        m.deform_axis = self.axis
        if self.method in {'BEND', 'TWIST'}:
            m.angle = self.angle
        else:
            m.factor = self.factor
        return {'FINISHED'}


class PS1_OT_lattice_wrap(bpy.types.Operator):
    """Wrap the active object in a coarse lattice for squashing and warping it"""
    bl_idname = "ps1.lattice_wrap"
    bl_label = "Lattice Wrap"
    bl_options = {'REGISTER', 'UNDO'}

    points_u: IntProperty(name="U", default=3, min=2, max=16, description='Lattice points along X')
    points_v: IntProperty(name="V", default=3, min=2, max=16, description='Lattice points along Y')
    points_w: IntProperty(name="W", default=2, min=2, max=16, description='Lattice points along Z')
    linear: BoolProperty(name="Linear", default=False,
                         description="Linear interpolation: blockier, more predictable warps")

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None or ob.type not in {'MESH', 'CURVE'}:
            cls.poll_message_set('Select a mesh or curve object to wrap')
            return False
        return True

    def execute(self, context):
        _to_object_mode(context)
        ob = context.active_object
        bb = [Vector(c) for c in ob.bound_box]
        lo = Vector((min(c.x for c in bb), min(c.y for c in bb), min(c.z for c in bb)))
        hi = Vector((max(c.x for c in bb), max(c.y for c in bb), max(c.z for c in bb)))
        size = hi - lo
        eps = 1e-3 * tile_size(context)
        size = Vector((max(size.x, eps), max(size.y, eps), max(size.z, eps))) * 1.02
        lt = bpy.data.lattices.new(ob.name + "_lattice")
        lt.points_u, lt.points_v, lt.points_w = self.points_u, self.points_v, self.points_w
        if self.linear:
            lt.interpolation_type_u = lt.interpolation_type_v = lt.interpolation_type_w = 'KEY_LINEAR'
        lob = bpy.data.objects.new(ob.name + "_lattice", lt)
        lob.matrix_world = ob.matrix_world @ Matrix.LocRotScale((lo + hi) / 2, None, size)
        for coll in ob.users_collection:
            coll.objects.link(lob)
        m = ob.modifiers.new("Lattice", 'LATTICE')
        m.object = lob
        _activate(context, lob)
        return {'FINISHED'}
