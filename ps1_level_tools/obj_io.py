# SPDX-License-Identifier: GPL-3.0-or-later
"""Export Raw OBJ and Import Generator OBJ, in raw PS1 units (the format generate_level.py writes)."""
import os
import secrets
import stat
import bmesh
import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper
from .core_mesh import (_mesh_coords, _to_object_mode, ensure_preview_material, read_vertex_colours, select_uv_maps,
                        write_vertex_colours)
from .core_settings import (PORT_SCALE, game_tile_cm, port_scale, quantum, raw_scale, raw_tile_size, scale_note,
                            settings, tile_size)


# ---------------------------------------------------------------------------
# Generator OBJ I/O
# ---------------------------------------------------------------------------

class PS1_OT_export_obj(bpy.types.Operator, ExportHelper):
    """Export selected geometry in raw coordinates. Spyro 1 Source already converts 2.048 to 2048.
Keep native scale at 1.0 after conversion. A playable level requires separate packaging"""
    bl_idname = "ps1.export_obj"
    bl_label = "Export Raw OBJ"
    bl_options = {'REGISTER'}

    filename_ext = ".obj"
    # ExportHelper's own filepath, plus the flag that lets a "//" (relative to the .blend) path through without a warning;
    # execute() resolves it with bpy.path.abspath
    filepath: StringProperty(name="File Path", maxlen=1024, subtype='FILE_PATH',
                             options={'HIDDEN', 'PATH_SUPPORTS_BLEND_RELATIVE'})
    filter_glob: StringProperty(default="*.obj", options={'HIDDEN'})
    axis: EnumProperty(name="Axes", items=[
        ('Z_UP', "Z-up", "x y z as in Blender"),
        ('Y_UP', "Y-up (generate_level.py)", "x z -y, like generate_level.py's DCC-friendly output"),
    ], default='Z_UP')
    integers: BoolProperty(name="Integer Coordinates", default=True,
                           description="Round raw coordinates to whole numbers (they are, if the piece is on the lattice)")
    colours: BoolProperty(name="Tint as Vertex Colours", default=False, options={'HIDDEN'},
                          description="Write 'v x y z r g b' with the Tint values (0.5 = PS1 neutral: float Tint, ×2 material)")

    EXPORT_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT'}

    @classmethod
    def poll(cls, context):
        if any(o.type in cls.EXPORT_TYPES for o in context.selected_objects):
            return True
        cls.poll_message_set('Select the meshes or curves to export first')
        return False

    def execute(self, context):
        # Written to a temporary file beside the target and moved over it only when complete, so a failure part
        # way (a mesh that cannot be read, a full disk) leaves the previous export exactly as it was.
        path = bpy.path.abspath(self.filepath) if (self.filepath or '').strip() else ''
        if not path or os.path.isdir(path):
            self.report({'WARNING'}, "Choose a file path for the Raw OBJ")
            return {'CANCELLED'}
        name = os.path.basename(path)
        tile = raw_tile_size(context)
        mismatch = next((ob for ob in context.selected_objects
                         if ob.type in self.EXPORT_TYPES and scale_note(context, ob)), None)
        temporary = os.path.join(os.path.dirname(os.path.abspath(path)),
                                 f".{name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        made = False
        try:
            with open(temporary, "x", encoding="utf-8", newline="\n") as fh:      # "x": a new file only, never one already there
                made = True
                nv, nf = self._write(context, fh)
            if not nv:
                self.report({'WARNING'}, "No vertices to export. Select a mesh or a live piece with geometry")
                return {'CANCELLED'}
            self._keep_mode(temporary, path)
            os.replace(temporary, path)
            made = False
        except Exception as exc:
            # an OSError's own text names the temporary file, which means nothing to the person exporting
            reason = getattr(exc, 'strerror', None) or exc
            self.report({'ERROR'}, f"Export failed, {name} not written"
                                   f"{' (the previous file is unchanged)' if os.path.exists(path) else ''}: {reason}")
            return {'CANCELLED'}
        finally:
            if made:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
        if mismatch is not None:
            self.report({'WARNING'}, f"{mismatch.name} · {scale_note(context, mismatch)}")
        if tile != 2048.0:
            self.report({'WARNING'}, f"Custom tile exports as {tile:.7g} raw units. "
                        f"For 2048, set Raw per Unit to {2048 / tile_size(context):.7g}")
        self.report({'INFO'}, f"Wrote {nv} verts, {nf} faces to {name} · {tile:.7g} raw units/tile")
        return {'FINISHED'}

    @staticmethod
    def _keep_mode(temporary, path):
        """The new export keeps the permissions the previous file had."""
        try:
            os.chmod(temporary, stat.S_IMODE(os.stat(path).st_mode))
        except OSError:
            pass                                    # no previous file: the new one has the usual permissions

    def _write(self, context, fh):
        """Write the selected objects to the open file `fh`. Returns (vertices, faces) written."""
        st = settings(context)
        dg = context.evaluated_depsgraph_get()
        obs = [o for o in context.selected_objects if o.type in self.EXPORT_TYPES]
        base = 0
        nv = nf = 0
        fh.write("# PS1 Level Tools export - raw PS1 units\n")
        fh.write(f"# tile={raw_tile_size(context):.7g}  quantum={quantum(context) * raw_scale(context):g}  axes="
                 f"{'Z-up' if self.axis == 'Z_UP' else 'Y-up (x z -y)'}\n")
        if self.colours:
            fh.write("# vertex colours: Tint, 0-1 floats, 0.5 is PS1 neutral (float Tint, x2 material)\n")
        for ob in obs:
            ev = ob.evaluated_get(dg)
            # A selected supported object that cannot be evaluated must fail the whole export. Silently
            # skipping it would replace a previous, complete OBJ with a partial one.
            me = ev.to_mesh()
            try:                                    # the temporary mesh is freed whatever happens while writing
                if me is None:
                    raise RuntimeError(f"{ob.name}: Blender did not return an evaluated mesh")
                if not len(me.vertices):
                    continue
                M = np.array(ev.matrix_world, dtype=np.float64)
                W = (_mesh_coords(me) @ M[:3, :3].T + M[:3, 3]) * raw_scale(context)
                if not np.isfinite(W).all():
                    raise ValueError(f"{ob.name} has non-finite coordinates")
                cols = read_vertex_colours(me, st.colour_attr) if self.colours else None
                fh.write(f"o {' '.join(ob.name.split())}\n")          # one line, whatever the name holds
                for i, (x, y, z) in enumerate(W.tolist()):
                    if self.axis == 'Y_UP':
                        x, y, z = x, z, -y
                    if self.integers:
                        xyz = f"{int(round(x))} {int(round(y))} {int(round(z))}"
                    else:
                        xyz = f"{x:.4f} {y:.4f} {z:.4f}"
                    if cols is not None:
                        r, g, b = np.clip(cols[i], 0, 1)
                        fh.write(f"v {xyz} {r:.4f} {g:.4f} {b:.4f}\n")
                    else:
                        fh.write(f"v {xyz}\n")
                mirrored = np.linalg.det(M[:3, :3]) < 0     # negative scale flips winding
                for p in me.polygons:
                    ids = list(p.vertices)[::-1] if mirrored else p.vertices
                    fh.write("f " + " ".join(str(base + vi + 1) for vi in ids) + "\n")
                base += len(me.vertices)
                nv += len(me.vertices)
                nf += len(me.polygons)
            finally:
                if me is not None:
                    ev.to_mesh_clear()
        return nv, nf


class PS1_OT_import_generator_obj(bpy.types.Operator, ImportHelper):
    """Import a generate_level.py OBJ (raw units, Y-up) at the scene's Level Units, with its vertex
colours turned into a Tint attribute"""
    bl_idname = "ps1.import_generator_obj"
    bl_label = "Import Generator OBJ"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".obj"
    filter_glob: StringProperty(default="*.obj", options={'HIDDEN'})
    axis: EnumProperty(name="File Axes", items=[
        ('Y_UP', "Y-up (generate_level.py)", "Written as x z -y"),
        ('Z_UP', "Z-up (Export Raw OBJ)", "Written as x y z"),
    ], default='Y_UP')

    def execute(self, context):
        st = settings(context)
        before = set(bpy.data.objects)
        # Blender clamps global_scale at the RNA boundary without warning. For
        # custom grids outside that range, preserve positions with a second
        # factor on the new roots only. Keep the usual path for all presets.
        wanted = 1.0 / raw_scale(context)
        prop = bpy.ops.wm.obj_import.get_rna_type().properties['global_scale']
        factor = min(prop.hard_max, max(prop.hard_min, wanted))
        kw = dict(filepath=bpy.path.abspath(self.filepath), global_scale=factor)
        if self.axis == 'Y_UP':
            kw.update(forward_axis='NEGATIVE_Z', up_axis='Y')
        else:
            kw.update(forward_axis='Y', up_axis='Z')
        try:
            bpy.ops.wm.obj_import(**kw)
        except (RuntimeError, TypeError) as exc:
            self.report({'ERROR'}, f"OBJ import failed: {exc}")
            return {'CANCELLED'}
        added = set(bpy.data.objects) - before
        if not any(o.type != 'MESH' or o.data.edges for o in added):
            for data in {o.data for o in added if o.type == 'MESH'}:
                bpy.data.meshes.remove(data)                # its objects go with it
            self.report({'WARNING'}, f"Nothing imported: {os.path.basename(kw['filepath'])} has no geometry Blender can read. "
                                     "Check it is a mesh OBJ")
            return {'CANCELLED'}
        if factor != wanted:
            residual = wanted / factor
            for ob in added:
                if ob.parent not in added:
                    ob.scale *= residual
                    ob.location *= residual
            context.view_layer.update()
        new = [o for o in added if o.type == 'MESH']
        converted = 0
        for ob in new:
            me = ob.data
            src = next((a for a in me.color_attributes if a.name != st.colour_attr), None)
            if src is None or st.colour_attr in me.color_attributes:
                continue
            vals = read_vertex_colours(me, src.name, srgb=True)
            if vals is None:
                continue
            # the file's values are the stored Tint (0.5 = neutral: float Tint, ×2 material); write them back unchanged
            write_vertex_colours(me, vals, st.colour_attr, False, 'DIRECT')
            converted += 1
            if not me.materials:
                me.materials.append(ensure_preview_material(st.colour_attr, st.encoding))
        self.report({'INFO'}, f"Imported {len(new)} object(s); {converted} with Tint")
        return {'FINISHED'}


class PS1_OT_export_unreal_fbx(bpy.types.Operator, ExportHelper):
    """Export the selected meshes and live pieces as an Unreal-ready FBX: Apply Modifiers on, Face smoothing,
Forward -Z / Up Y, no leaf bones, and Vertex Colors matched automatically to this file's Tint kind (Linear for Float,
sRGB for Byte). Match Game Tile exports one Level Units tile at the selected Unreal Target. Import at scale 1"""
    bl_idname = "ps1.export_unreal_fbx"
    bl_label = "Export Unreal FBX"
    bl_options = {'REGISTER'}

    filename_ext = ".fbx"
    # ExportHelper's own filepath, plus the flag that lets a "//" (relative to the .blend) path through without a warning;
    # execute() resolves it with bpy.path.abspath
    filepath: StringProperty(name="File Path", maxlen=1024, subtype='FILE_PATH',
                             options={'HIDDEN', 'PATH_SUPPORTS_BLEND_RELATIVE'})
    filter_glob: StringProperty(default="*.fbx", options={'HIDDEN'})
    match_tiles: BoolProperty(name="Match Game Tile", default=True, options={'SKIP_SAVE'},
                              description="Use the Unreal Target from Level Units. Ignores Blender display unit "
                                          "scale. Import at 1. Turn off for manual FBX scaling")
    scale: FloatProperty(name="Scale", default=PORT_SCALE, min=0.001, max=1000.0, precision=6, options={'SKIP_SAVE'},
                         description="Manual multiplier including Blender's normal scene unit conversion. "
                                     "1.22 for Source at Unit Scale 1, 1 for Game Metres")
    check_mesh: BoolProperty(name="Check Level Mesh First", default=True,
                             description="Check selected meshes and evaluated live curves for geometry problems. "
                                         "The export still runs when the check reports a warning")
    ensure_active_tint: BoolProperty(name="Export Tint & UVMap Layers", default=True,
                                     description="While exporting, make the scene's Tint colour layer and the UV map "
                                                 "the viewport and renders use the active ones, so FBX writes the right "
                                                 "layers. Each mesh's own active choices are put back afterwards")

    EXPORT_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT'}

    @classmethod
    def poll(cls, context):
        if any(o.type in cls.EXPORT_TYPES for o in context.selected_objects):
            return True
        cls.poll_message_set('Select the meshes or live pieces to export to Unreal first')
        return False

    def _export_scale(self, context):
        # Existing scripts pass scale= explicitly. Keep that a manual operation.
        auto = self.match_tiles and (self.properties.is_property_set('match_tiles')
                                     or not self.properties.is_property_set('scale'))
        if auto:
            return port_scale(context), False, game_tile_cm(context)
        units = context.scene.unit_settings
        length = 1.0 if units.system == 'NONE' else units.scale_length
        return self.scale, True, tile_size(context) * self.scale * length * 100.0

    def draw(self, context):
        layout = self.layout
        layout.prop(self, 'match_tiles')
        factor, manual, cm = self._export_scale(context)
        if manual:
            layout.prop(self, 'scale')
        else:
            layout.label(text=f'Auto scale ×{factor:.6g}')
        line = layout.row()
        line.alert = abs(cm - game_tile_cm(context)) > 0.001
        line.label(text=f'1 tile → {cm:.3f} cm')
        layout.label(text='Import scale 1 in Unreal')
        layout.prop(self, 'check_mesh')
        layout.prop(self, 'ensure_active_tint')

    @staticmethod
    def _layer_choices(me):
        """The active and render colour attribute and the active and render UV map of a mesh, by name"""
        ca, uvs = me.color_attributes, me.uv_layers
        return {'colour_active': ca.active_color_name, 'colour_render': ca.default_color_name,
                'uv_active': uvs.active.name if uvs.active else None,
                'uv_render': next((layer.name for layer in uvs if layer.active_render), None)}

    @staticmethod
    def _restore_layer_choices(me, choices):
        # a name may be None or empty (a mesh with no UV map, or none marked active): `None in uvs` raises, so test
        # the name first (a mesh with no UV map ended the export with a Python error, the meshes after it
        # left with the export's layers)
        ca, uvs = me.color_attributes, me.uv_layers
        # An empty name is a valid choice on a newly built mesh. Export may have
        # temporarily activated Tint even when no colour layer was selected.
        if not choices['colour_active'] or choices['colour_active'] in ca:
            ca.active_color_name = choices['colour_active'] or ''
        if not choices['colour_render'] or choices['colour_render'] in ca:
            ca.default_color_name = choices['colour_render'] or ''
        if choices['uv_active'] and choices['uv_active'] in uvs:
            uvs.active = uvs[choices['uv_active']]
        elif choices['uv_active'] is None and uvs.active is not None:
            uvs.active = None
        if choices['uv_render'] and choices['uv_render'] in uvs:
            uvs[choices['uv_render']].active_render = True

    def execute(self, context):
        path = bpy.path.abspath(self.filepath) if (self.filepath or '').strip() else ''
        if not path or os.path.isdir(path):
            self.report({'WARNING'}, "Choose a file path for the Unreal FBX")
            return {'CANCELLED'}
        factor, apply_units, cm = self._export_scale(context)
        if not 0.001 <= factor <= 1000.0:
            self.report({'WARNING'}, "Tile outside FBX scale range. Check Level Units or turn off Match Game Tile")
            return {'CANCELLED'}
        from . import mesh_workshop, spyro_material, tint_kind
        _to_object_mode(context)
        st = settings(context)
        is_byte = tint_kind.is_byte(context.scene)
        colors_type = 'SRGB' if is_byte else 'LINEAR'
        want_type = 'BYTE_COLOR' if is_byte else 'FLOAT_COLOR'
        tint_attr = st.colour_attr or 'Tint'
        obs = [o for o in context.selected_objects if o.type in self.EXPORT_TYPES]
        wrong_tint, faulty = [], []
        saved = {}                       # mesh -> the layer choices it had before this export touched them
        try:
            for ob in obs:
                if self.check_mesh and (ob.type == 'CURVE' or
                                        (ob.type == 'MESH' and any(m.show_viewport for m in ob.modifiers))):
                    from . import edit_common as E
                    faults = mesh_workshop.piece_faults(context, ob)
                    if faults:
                        faulty.append(f"{ob.name} ({E.fault_words(faults)})")
                if ob.type != 'MESH' or ob.data is None:
                    continue
                me = ob.data
                if self.ensure_active_tint and me.is_editable:
                    if me not in saved:
                        saved[me] = self._layer_choices(me)
                    if tint_attr in me.color_attributes:
                        spyro_material.show_tint(me, tint_attr)
                    select_uv_maps(me, ob)
                attr = me.color_attributes.get(tint_attr)
                if attr is not None and attr.data_type != want_type:
                    wrong_tint.append(ob.name)
                # Linked duplicates can have different transforms and tile scales: the audit is in world space.
                if self.check_mesh and not any(m.show_viewport for m in ob.modifiers):
                    bm = bmesh.new()
                    try:
                        bm.from_mesh(me)
                        bm.normal_update()
                        found = mesh_workshop.level_audit(context, ob, bm, hidden=True)
                    finally:
                        bm.free()
                    keys = ('hidden', 'crossing', 'tees', 'over_shared_edges', 'inconsistent_edges', 'ngons', 'degenerate')
                    total = sum(int(found.get(k, 0) or 0) for k in keys)
                    if total:
                        faulty.append(f"{ob.name} ({total})")
            try:
                res = bpy.ops.export_scene.fbx(
                    filepath=path,
                    use_selection=True,
                    object_types={'MESH', 'OTHER'},
                    use_mesh_modifiers=True,
                    mesh_smooth_type='FACE',
                    colors_type=colors_type,
                    prioritize_active_color=True,
                    axis_forward='-Z',
                    axis_up='Y',
                    add_leaf_bones=False,
                    global_scale=factor,
                    apply_unit_scale=apply_units,
                    bake_anim=False,
                )
            except Exception as exc:
                self.report({'ERROR'}, f"FBX export failed: {exc}")
                return {'CANCELLED'}
        finally:
            for me, choices in saved.items():
                self._restore_layer_choices(me, choices)
        if 'FINISHED' not in res:
            self.report({'WARNING'}, "FBX export did not finish")
            return {'CANCELLED'}
        mismatches = [(o.name, note) for o in obs if (note := scale_note(context, o))]
        if mismatches:
            name, note = mismatches[0]
            self.report({'WARNING'}, f"{len(mismatches)} tile warnings. {name} · {note}")
        if abs(cm - game_tile_cm(context)) > 0.001:
            self.report({'WARNING'}, f"Manual FBX uses {cm:.3f} cm per tile. Match this in Play Test and Spyro Reach")
        if wrong_tint:
            mode_label = 'Byte (sRGB)' if is_byte else 'Float (Linear)'
            self.report({'WARNING'}, f"Tint differs from the scene on {', '.join(wrong_tint[:4])}. Exported as {mode_label}. "
                                     "Use Atlas & Tint > Set Tint Kind to match every mesh before final export")
        if faulty:
            self.report({'WARNING'}, f"Check Level Mesh found faults on {', '.join(faulty[:4])}; inspect before final "
                                     "import")
        kind_label = 'sRGB (Byte Tint)' if is_byte else 'Linear (Float Tint)'
        from .edit_common import plural
        self.report({'INFO'}, f"Exported {plural(len(obs), 'object')} to {os.path.basename(path)} "
                              f"(Scale {factor:g}, {cm:.3f} cm per tile, Vertex Colors {kind_label})")
        return {'FINISHED'}
