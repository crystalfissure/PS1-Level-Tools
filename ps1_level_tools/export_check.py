# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only inspection of a multi-object Unreal export selection."""
import math

import bmesh
import bpy
from bpy.props import IntProperty

from . import bake_history, contract, mesh_workshop, tint_kind, uv_precision
from .core_settings import game_tile_cm, port_scale, scale_note, settings
from .obj_io import PS1_OT_export_unreal_fbx


def _inspect(context, ob, mesh, row):
    warnings = row['warnings']
    if mesh is None or not mesh.polygons:
        warnings.append('No surface to export')
        return
    row['triangles'] = len(mesh.loop_triangles)
    row['uv'] = mesh.uv_layers[0].name if mesh.uv_layers else ''
    if not row['uv']:
        warnings.append('Missing UV map')
    elif row['uv'] != 'UVMap' and mesh.uv_layers.get('UVMap') is not None:
        warnings.append('Check UV order. UVMap is not the first channel')
    if row['uv']:
        row['uv_shift'] = float(uv_precision.uv_shifts(mesh.uv_layers[0]).max(initial=0.))
        if not math.isfinite(row['uv_shift']):
            warnings.append('Invalid UV0 coordinates. Check for non-finite values')
    name = settings(context).colour_attr or 'Tint'
    tint = mesh.color_attributes.get(name)
    if tint is None:
        warnings.append(f'Missing {name}')
    else:
        row['tint'] = 'Byte' if tint.data_type == 'BYTE_COLOR' else 'Float'
        if tint.data_type != tint_kind.data_type(context.scene):
            warnings.append(f'{name} differs from scene. Use Set Tint Kind')
    attr = mesh.attributes.get('ps1_surface_role')
    if attr and attr.domain == 'FACE' and attr.data_type == 'INT':
        names = {item.value for item in attr.data}
        row['roles'] = [role for i, role in enumerate(contract.ROLES) if i in names]
        if len(row['roles']) != len(names):
            warnings.append('Unknown surface role')
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        report = mesh_workshop.level_audit(context, ob, bm, hidden=True, straight=True)
        row['open'] = report['open_edges']
        if any(e.is_wire for e in bm.edges):
            warnings.append('Loose edges')
        for key, label, _ in mesh_workshop.LEVEL_CHECKS:
            if report[key]:
                warnings.append(f'{label} ({report[key]})')
    finally:
        bm.free()


def inspect_selection(context):
    """Use evaluated data including modifiers. Release it even on a failed audit."""
    objects = {ob for ob in context.selected_objects if ob.type in PS1_OT_export_unreal_fbx.EXPORT_TYPES}
    graph = context.evaluated_depsgraph_get()
    rows = []
    for ob in sorted(objects, key=lambda item: item.name):
        row = dict(name=ob.name, triangles=0, open=0, roles=[], uv='', tint='', warnings=[])
        rows.append(row)
        note = scale_note(context, ob)
        if note:
            row['warnings'].append(note)
        if ob.get('ps1_ramp_source') and len(objects) > 1:
            row['warnings'].append('Collision ramp selected with other objects. Export collision separately.')
        water = contract.water_of(ob)
        if water and water not in objects:
            row['warnings'].append(f'Water omitted. Add {water.name} if needed')
        target = ob.get(bake_history.INTO)
        if isinstance(target, bpy.types.Object) and target in objects and bake_history.before_mesh(ob):
            row['warnings'].append(f'Guide and its baked target {target.name} both selected')
        evaluated = ob.evaluated_get(graph)
        try:
            mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
            _inspect(context, ob, mesh, row)
        except (RuntimeError, ValueError, ReferenceError) as exc:
            row['warnings'].append(f'Could not inspect surface. {exc}')
        finally:
            evaluated.to_mesh_clear()
    return sorted(rows, key=lambda row: not row['warnings'])


def with_precision(rows, pixels):
    """Changing the reference texture size only re-scores the cached report."""
    scored = []
    for row in rows:
        delta = row.get('uv_shift', 0.) * pixels
        if math.isfinite(delta) and delta >= 1.:
            note = f'UE 4.27 UV0 shift up to {delta:.2f} px · Use Full Precision UVs'
            row = dict(row, warnings=[*row['warnings'], note])
        scored.append(row)
    return sorted(scored, key=lambda row: not row['warnings'])


def summary(rows):
    triangles = sum(r['triangles'] for r in rows)
    count = sum(bool(r['warnings']) for r in rows)
    return f'{len(rows)} selected · {triangles:,} triangles · {count} to review'


class PS1_OT_check_export_selection(bpy.types.Operator):
    """Review selected meshes and evaluated live pieces before exporting. See triangles, open edges, the first UV
    channel, UE 4.27 UV precision, Tint, surface roles and missing linked water. Checks each object separately without changing it"""
    bl_idname = 'ps1.check_export_selection'
    bl_label = 'Check Export Selection'
    PAGE_SIZE = 5
    texture_side: uv_precision.texture_side()

    def _limit_page(self, context):
        # Blender may pass the operator's properties here rather than the operator, so _rows can be missing.
        # Leave the page alone then: draw() already clamps it to the last page.
        rows = getattr(self, '_rows', None)
        if rows is None:
            return
        pages = max(1, math.ceil(len(rows) / PS1_OT_check_export_selection.PAGE_SIZE))
        if self.page > pages:
            self.page = pages

    page: IntProperty(name='Page', default=1, min=1, max=1_000_000, options={'SKIP_SAVE'},
                      description='Show five more selected objects. Objects with warnings appear first',
                      update=_limit_page)

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT' or not PS1_OT_export_unreal_fbx.poll(context):
            cls.poll_message_set('Select the meshes or live pieces for export in Object Mode')
            return False
        return True

    def invoke(self, context, event):
        self._rows = inspect_selection(context)
        return context.window_manager.invoke_props_dialog(self, width=520, confirm_text='Close')

    def draw(self, context):
        ui = self.layout
        rows = with_precision(self._rows, self.texture_side)
        ui.label(text=f'Match Game Tile · FBX ×{port_scale(context):.6g} · {game_tile_cm(context):.3f} cm per tile')
        ui.prop(self, 'texture_side')
        ui.label(text=summary(rows), icon='MESH_DATA')
        pages = max(1, math.ceil(len(rows) / self.PAGE_SIZE))
        if pages > 1:
            ui.prop(self, 'page', text=f'Page (1 to {pages})')
        first = (min(self.page, pages) - 1) * self.PAGE_SIZE
        for item in rows[first:first + self.PAGE_SIZE]:
            box = ui.box()
            box.label(text=f"{item['name']} · {item['triangles']:,} triangles · {item['open']} open edges",
                      icon='ERROR' if item['warnings'] else 'CHECKMARK')
            colour = settings(context).colour_attr or 'Tint'
            box.label(text=f"UV 0   {item['uv'] or '—'}     {colour}   {item['tint'] or '—'}"
                      f"     Roles   {', '.join(item['roles']) or '—'}")
            for warning in item['warnings']:
                box.label(text=warning)
        if any(math.isfinite(r.get('uv_shift', 0.)) and r.get('uv_shift', 0.) * self.texture_side >= 1 for r in rows):
            ui.label(text='Locate affected faces in Review Face Proportions → UE UV Precision.')
        ui.label(text='Each object is checked separately. Outer borders can be open.')
        ui.label(text='Use Check Level Mesh to locate individual faults.')

    def execute(self, context):
        rows = self._rows if hasattr(self, '_rows') else inspect_selection(context)
        rows = with_precision(rows, self.texture_side)
        flag = next((r for r in rows if r['warnings']), None)
        note = f". {flag['name']} · {flag['warnings'][0]}" if flag else ''
        self.report({'WARNING'} if flag else {'INFO'}, summary(rows) + note)
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((PS1_OT_check_export_selection,))
