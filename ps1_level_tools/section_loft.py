# SPDX-License-Identifier: GPL-3.0-or-later
"""A live ledge from paired five-point sections along a floor boundary."""
import bmesh
import bpy
from bpy.props import FloatProperty
from mathutils import Vector, kdtree

from . import contract, edit_common as E, mesh_workshop, node_cache
from .build_session import BuildSession
from .live_from_edges import ATTACH, _edit_on_cancel
from .live_revolve import _NB
from .package import core

MARKER = 'ps1_section_loft'
VERSION = 1
NAME = 'PS1 Section Loft'
BANDS = (('Tread', 'grass'), ('Trim', 'paving'), ('Return', 'exterior'), ('Support', 'rock'))
COLUMNS = len(BANDS) + 1


def make_group():
    return node_cache.current(MARKER, VERSION, NAME, _build, f'section_loft_{VERSION}')


def _build(ng):
    """Index a regular grid by section and column, then move each corner onto its authored point."""
    ng[MARKER] = VERSION
    ng.is_modifier = True
    iface = ng.interface
    iface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    panel = core()._iface_panel(ng, 'Surface roles', 'Start each strip on its own atlas tile', False)
    for label, role in BANDS:
        socket = iface.new_socket(label + ' Role', in_out='INPUT', socket_type='NodeSocketInt', parent=panel)
        socket.min_value, socket.max_value = 0, len(contract.ROLES) - 1
        socket.default_value = contract.ROLES.index(role)
        socket.description = label + ' faces. ' + ', '.join(f'{i} {r}' for i, r in enumerate(contract.ROLES))
    panel = core()._iface_panel(ng, 'Appearance', 'Shared material and neutral vertex colour', True)
    iface.new_socket('Material', in_out='INPUT', socket_type='NodeSocketMaterial', parent=panel)
    tint = iface.new_socket('Tint', in_out='INPUT', socket_type='NodeSocketColor', parent=panel)
    tint.default_value = (.5, .5, .5, 1)

    b = _NB(ng)
    inputs = b.node('NodeGroupInput', (-1480, 400)).outputs
    output = b.node('NodeGroupOutput', (2090, 240))
    curve = inputs['Geometry']
    size = b.node('GeometryNodeAttributeDomainSize', (-1260, 260), component='CURVE')
    b.feed(size.inputs['Geometry'], curve)
    count = size.outputs['Spline Count']
    # Do not silently pair points from different sections after a deletion or extrusion.
    length = b.node('GeometryNodeSplineLength', (-1460, -650))
    wrong = b.math('SUBTRACT', length.outputs['Point Count'], COLUMNS, (-1240, -630))
    cyclic = b.node('GeometryNodeInputSplineCyclic', (-1240, -860))
    invalid = b.node('FunctionNodeBooleanMath', (-1010, -630), operation='OR')
    b.feed(invalid.inputs[0], wrong)
    b.feed(invalid.inputs[1], cyclic.outputs[0])
    bad = b.node('GeometryNodeSeparateGeometry', (-790, -630), domain='CURVE')
    b.feed(bad.inputs['Geometry'], curve)
    b.feed(bad.inputs['Selection'], invalid.outputs[0])
    bad_size = b.node('GeometryNodeAttributeDomainSize', (-570, -630), component='CURVE')
    b.feed(bad_size.inputs['Geometry'], bad.outputs['Selection'])
    hide = b.node('FunctionNodeBooleanMath', (-350, -630), operation='OR')
    b.feed(hide.inputs[0], bad_size.outputs['Spline Count'])
    b.feed(hide.inputs[1], b.math('LESS_THAN', count, 2, (-570, -900)))

    grid = b.node('GeometryNodeMeshGrid', (-1030, 300))
    grid.inputs['Size X'].default_value = COLUMNS - 1
    grid.inputs['Size Y'].default_value = 2
    grid.inputs['Vertices X'].default_value = COLUMNS
    b.feed(grid.inputs['Vertices Y'], count)
    position = b.node('GeometryNodeInputPosition', (-1250, -100)).outputs['Position']
    xyz = b.sep(position, (-1040, -100))
    column = b.math('ADD', xyz['X'], 2, (-825, -90))
    fraction = b.math('MULTIPLY', b.math('ADD', xyz['Y'], 1, (-825, -300)), .5, (-615, -290))
    last = b.math('SUBTRACT', count, 1, (-825, 110))
    row = b.math('ROUND', b.math('MULTIPLY', fraction, last, (-415, -240)), loc=(-210, -200))
    index = b.math('ADD', b.math('MULTIPLY', row, COLUMNS, (5, -200)), column, (215, -200))
    sample = b.node('GeometryNodeSampleIndex', (450, -220), data_type='FLOAT_VECTOR', domain='POINT')
    b.feed(sample.inputs['Geometry'], curve)
    b.feed(sample.inputs['Value'], position)
    b.feed(sample.inputs['Index'], index)

    # Evaluate on the undeformed grid. Each quad gets a full tile, with its U axis across the band.
    def store(geometry, name, kind, domain, value, x):
        node = b.node('GeometryNodeStoreNamedAttribute', (x, 340), data_type=kind, domain=domain)
        node.inputs['Name'].default_value = name
        b.feed(node.inputs['Geometry'], geometry)
        b.feed(node.inputs['Value'], value)
        return node.outputs['Geometry']

    role = inputs['Support Role']
    for i in (2, 1, 0):
        x = (2 - i) * 220 - 680
        switch = b.node('GeometryNodeSwitch', (x, 780), input_type='INT')
        b.feed(switch.inputs['Switch'], b.math('LESS_THAN', column, i + 1, (x, 1060)))
        b.feed(switch.inputs['True'], inputs[BANDS[i][0] + ' Role'])
        b.feed(switch.inputs['False'], role)
        role = switch.outputs[0]
    geo = store(grid.outputs['Mesh'], 'ps1_surface_role', 'INT', 'FACE', role, -65)
    geo = store(geo, 'UVMap', 'FLOAT2', 'CORNER', b.xyz(column, row, 0, (145, 20)), 335)
    geo = store(geo, 'Tint', 'FLOAT_COLOR', 'CORNER', inputs['Tint'], 575)
    place = b.node('GeometryNodeSetPosition', (815, 310))
    b.feed(place.inputs['Geometry'], geo)
    b.feed(place.inputs['Position'], sample.outputs['Value'])
    material = b.node('GeometryNodeSetMaterial', (1040, 300))
    b.feed(material.inputs['Geometry'], place.outputs['Geometry'])
    b.feed(material.inputs['Material'], inputs['Material'])
    gate = b.node('GeometryNodeSwitch', (1290, 300), input_type='GEOMETRY')
    b.feed(gate.inputs['Switch'], hide.outputs[0])
    b.feed(gate.inputs['False'], material.outputs['Geometry'])
    b.feed(output.inputs['Geometry'], gate.outputs[0])


def _sections(context, op):
    ob = context.edit_object
    bm = bmesh.from_edit_mesh(ob.data)
    matrix = ob.matrix_world
    tile = E.tile_of(context, ob)
    chains = E.selected_chains(bm, matrix)
    if len(chains) != 1 or chains[0][1]:
        raise ValueError('Select one open run of edges along the floor. Leave a gap in a closed loop.')
    vertices, _, sided = chains[0]
    edges = [E.edge_between(a, b) for a, b in zip(vertices, vertices[1:])]
    if not sided or any(not e.is_boundary or E.is_vertical(e.link_faces[0], matrix) for e in edges):
        raise ValueError('Use the open border of a floor, with one floor face along each selected edge.')
    if any(E.upright(e, matrix) for e in edges):
        raise ValueError('Leave vertical edges out of the run. Start on the top surface of the deck.')
    if op.inset >= op.tread + op.trim:
        raise ValueError('Keep Foot Inset below the combined tread and trim width.')
    if op.drop <= op.lip:
        raise ValueError('Set Drop higher than Trim Height to leave room for the support.')
    path = [matrix @ v.co for v in vertices]
    directions = E.mitre_normals(path, False)
    sections = []
    width = op.tread + op.trim
    offsets = ((0, 0), (op.tread, 0), (width, 0), (width, op.lip), (width - op.inset, op.drop))
    for base, outward in zip(path, directions):
        sections.append([base + tile * (outward * x - Vector((0, 0, depth))) for x, depth in offsets])
    _validate(sections, tile)
    return sections, tile


def _validate(sections, tile):
    """Reject folded rows even when a twisted quad has nonzero area."""
    for i, row in enumerate(sections, 1):
        if row[3].z >= row[2].z - .001 * tile:
            raise ValueError(f'Section {i} needs a downward trim. Lower its fourth point below the third.')
        if row[4].z >= row[3].z - .001 * tile:
            raise ValueError(f'Section {i} folds up at the foot. Lower its fifth point below the fourth.')
    for i, (a, b) in enumerate(zip(sections, sections[1:]), 1):
        along = E.flat(b[0] - a[0]).normalized()
        for j, (p, q) in enumerate(zip(a, b)):
            if (q - p).dot(along) < .001 * tile:
                raise ValueError(f'Sections {i} and {i + 1} fold together. Narrow the ledge or open the bend.')
            if j == 0:
                continue
            if min((p - a[j - 1]).length, (q - b[j - 1]).length) < .001 * tile:
                raise ValueError(f'The {BANDS[j - 1][0].lower()} collapses between sections {i} and {i + 1}. '
                                 'Move the section points apart.')
            if j < 3 and any((row[j] - row[j - 1]).cross(along).z <= 0 for row in (a, b)):
                raise ValueError('The tread or trim folds back over the deck. Move the outer points away from it.')


def join_problem(guide, target, base, tile):
    """Only a complete, still anchored run can be welded. Check against the pre-bake mesh on a rebake."""
    splines = guide.data.splines
    if len(splines) < 2 or any(s.type != 'POLY' or s.use_cyclic_u or len(s.points) != COLUMNS for s in splines):
        return 'Section Loft needs at least two open sections with five points each. Restore the missing points.'
    sections = [[guide.matrix_world @ p.co.xyz for p in s.points] for s in splines]
    try:
        _validate(sections, tile)
    except ValueError as exc:
        return str(exc)
    tree = kdtree.KDTree(len(base.vertices))
    for v in base.vertices:
        tree.insert(target.matrix_world @ v.co, v.index)
    tree.balance()
    anchors = []
    for row in sections:
        matches = tree.find_range(row[0], tile * .0001)
        if len(matches) != 1:
            return 'Each section must start on one deck vertex. Restore the inner points or convert a separate copy.'
        anchors.append(matches[0][1])
    if len(set(anchors)) != len(anchors):
        return 'Two sections share a starting point. Keep one section per deck vertex.'
    edges = {tuple(sorted(pair)): 0 for pair in zip(anchors, anchors[1:])}
    for polygon in base.polygons:
        for edge in polygon.edge_keys:
            if edge in edges:
                edges[edge] += 1
    if any(n != 1 for n in edges.values()):
        return 'The starting border has changed. Trace a fresh Section Loft on the open deck edges.'
    return ''


class PS1_OT_section_loft(bpy.types.Operator):
    """Build a live ledge with a narrow trim from one open run of floor edges.
    Tab edits five points at each section. Keep the inner point on the deck and move the foot independently"""
    bl_idname = 'ps1.section_loft'
    bl_label = 'Section Loft from Edges'
    bl_options = {'REGISTER', 'UNDO'}

    tread: FloatProperty(name='Tread Width (tiles)', default=1, min=.05, max=50,
                         description='Walkable width from the selected border to the start of the trim')
    trim: FloatProperty(name='Trim Width (tiles)', default=.2, min=.03, max=5,
                        description='Width of the narrow strip outside the tread')
    lip: FloatProperty(name='Trim Height (tiles)', default=.25, min=.03, max=5,
                       description='Vertical return under the outer edge of the trim')
    drop: FloatProperty(name='Drop (tiles)', default=2, min=.06, max=100,
                        description='Total depth of the support below the tread, including the trim height')
    inset: FloatProperty(name='Foot Inset (tiles)', default=.25, min=0, max=50,
                         description='How far the bottom of the support steps back towards the deck')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.edit_only
    @_edit_on_cancel
    def execute(self, context):
        src = context.edit_object
        try:
            sections, tile = _sections(context, self)
        except (ValueError, E.Refuse) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        api = core()
        api._to_object_mode(context)
        with BuildSession(context) as session:
            curve = bpy.data.curves.new('Ledge sections', 'CURVE')
            curve.dimensions = '3D'
            origin = sections[0][0]
            for row in sections:
                spline = curve.splines.new('POLY')
                spline.points.add(COLUMNS - 1)
                for p, co in zip(spline.points, row):
                    p.co = (*(co - origin), 1)
                    p.select = False
            curve.splines[len(sections) // 2].points[-1].select = True
            ob = bpy.data.objects.new('Section Loft', curve)
            api._link(context, ob)
            ob.location = origin
            ob['ps1_live_asset'] = 'section_loft'
            ob[ATTACH] = src
            ob['ps1_piece_tile'] = tile
            mod = ob.modifiers.new(NAME, 'NODES')
            mod.node_group = make_group()
            from . import ps1_modifier_ui
            ps1_modifier_ui(mod)
            mod.show_in_editmode = True
            st = context.scene.ps1_settings
            material = st.atlas_material or api.ensure_preview_material('Tint', st.encoding)
            api.gn_set(mod, api._iface_identifier(mod.node_group, 'Material'), material)
            if st.encoding != 'PS1':
                api.gn_set(mod, api._iface_identifier(mod.node_group, 'Tint'), (1., 1., 1., 1.))
            api._activate(context, ob)
            ob.update_tag()
            faults = mesh_workshop.piece_faults(context, ob)
            if faults or mesh_workshop.piece_is_empty(context, ob):
                detail = E.fault_words(faults) if faults else 'no faces'
                self.report({'WARNING'}, f'Section Loft would create {detail}. Reduce the width or use a gentler bend.')
                return {'CANCELLED'}
            session.commit()
        self.report({'INFO'}, f'{len(sections)} sections. Tab edits the points. Bake and Join connects the ledge to {src.name}.')
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((PS1_OT_section_loft,))
