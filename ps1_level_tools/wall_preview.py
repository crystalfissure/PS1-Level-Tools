# SPDX-License-Identifier: GPL-3.0-or-later
"""Disposable Wall Bays overlay. No preview objects, materials or changes to the deck."""
import bmesh
import bpy

from . import edit_common as E, wall_bays as walls

_active = None


class _PreviewPaint:
    def __init__(self, bm, matrix):
        self.bm = bm
        self.matrix = matrix
        self.faces = []

    def face(self, verts, role, example, light):
        face = self.bm.faces.new(verts)
        self.faces.append(face)
        return face

    def project_uvs(self, face):
        pass


def geometry(op, context):
    """Use the builder's cuts, corner mitres and arch sampling on an independent edit mesh."""
    ob = context.active_object
    source = walls._source(ob)
    tile = walls._tile(context, ob, source)
    bm = bmesh.new() if context.mode == 'OBJECT' else bmesh.from_edit_mesh(ob.data).copy()
    try:
        if context.mode == 'OBJECT':
            bm.from_mesh(source)
        E.refresh_bmesh(bm)
        sides, loop, matrix = walls._source_border(bm, ob.matrix_world, tile, source)
        distances = walls._measure(op, sides, matrix, tile)
        plans, codes = walls._fit(op)
        verts, kinds, sources, _ = walls._divide(op, sides, distances, plans, codes, tile)
        paint = _PreviewPaint(bm, matrix)
        op._compact = False  # compact changes topology only, not the silhouette
        walls._build(op, bm, paint, tile, verts, kinds, sources, loop)
        world = ob.matrix_world
        edges = {edge for face in paint.faces if face.is_valid for edge in face.edges}
        lines = [tuple(world @ v.co) for e in edges for v in e.verts]
        selected = []
        bays = [(a, b) for a, b, kind in walls._runs(kinds) if kind != 'P']
        if 1 <= op.bay_number <= len(bays):
            a, b = bays[op.bay_number - 1]
            left, right = (world @ verts[i].co for i in (a, b))
            top = tile * (op.height + op.rise + .12)
            high = [p.copy() for p in (left, right)]
            for p in high:
                p.z += top
            selected = [tuple(p) for p in (left, high[0], high[0], high[1], high[1], right, right, left)]
        return lines, selected
    finally:
        bm.free()


def _draw(state):
    if bpy.context.area != state['area'] or not state.get('lines'):
        return
    import gpu
    from gpu_extras.batch import batch_for_shader
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    blend = gpu.state.blend_get()
    depth = gpu.state.depth_test_get()
    try:
        gpu.state.blend_set('ALPHA')
        gpu.state.depth_test_set('NONE')
        for name, colour, width in [('lines', (.09, .78, .93, .52), 1.3), ('bay', (1., .49, .04, 1.), 3.)]:
            if not state[name]:
                continue
            shader.bind()
            shader.uniform_float('viewportSize', gpu.state.viewport_get()[2:])
            shader.uniform_float('lineWidth', width)
            shader.uniform_float('color', colour)
            batch_for_shader(shader, 'LINES', {'pos': state[name]}).draw(shader)
    finally:
        gpu.state.depth_test_set(depth)
        gpu.state.blend_set(blend)


def refresh(op, context):
    if not _active or _active['owner'] is not op:
        return
    _active['lines'], _active['bay'] = [], []
    op._preview_error = ''
    if op.preview:
        try:
            _active['lines'], _active['bay'] = geometry(op, context)
        except (E.Refuse, ValueError, RuntimeError, ReferenceError, KeyError) as exc:
            op._preview_error = str(exc)
    _active['area'].tag_redraw()


def begin(op, context):
    global _active
    if bpy.app.background or not context.area or context.area.type != 'VIEW_3D':
        return
    close()
    state = {'owner': op, 'area': context.area}
    state['handle'] = bpy.types.SpaceView3D.draw_handler_add(_draw, (state,), 'WINDOW', 'POST_VIEW')
    _active = state
    op._preview_active = True
    refresh(op, context)


def close(op=None):
    global _active
    if not _active or (op is not None and _active['owner'] is not op):
        return
    state, _active = _active, None
    if op is not None:
        op._preview_active = False
    try:
        bpy.types.SpaceView3D.draw_handler_remove(state['handle'], 'WINDOW')
        state['area'].tag_redraw()
    except (ReferenceError, ValueError):
        pass
