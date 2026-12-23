# SPDX-License-Identifier: GPL-3.0-or-later
"""Small, inspectable mesh edits for PS1 environments; no external add-ons required."""
import json
import math
import random
import uuid

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty
from mathutils import Vector, noise

from . import contract, identity, mesh_audit
from .package import core


def mesh_poll(context, cls=None, object_mode=False):
    """True with an editable mesh active in Object or Edit Mode (only Object Mode with object_mode). Given the
    operator class (from its poll), a False also tells Blender why, for the greyed-out button's tooltip."""
    ob = context.active_object
    why = None
    if ob is None or ob.type != 'MESH':
        why = 'Select a mesh object'
    elif ob.data.library is not None:
        why = 'This mesh is linked from another file; make it local (Object > Relations > Make Local) to edit it'
    elif context.mode not in {'OBJECT', 'EDIT_MESH'}:
        why = 'Works in Object Mode or Edit Mode: switch with the mode menu at the top left of the viewport'
    elif object_mode and context.mode != 'OBJECT':
        why = 'Works in Object Mode: press Tab to leave Edit Mode first'
    if why is not None and cls is not None:
        cls.poll_message_set(why)
    return why is None


def edit_poll(context, cls=None):
    if not mesh_poll(context, cls):
        return False
    why = None
    if context.mode != 'EDIT_MESH':
        why = 'Works in Edit Mode: press Tab with the mesh selected, then select the patch to shape'
    elif len(context.objects_in_mode) != 1:
        why = 'Works on one mesh at a time: Tab out, select only this mesh, then Tab back into Edit Mode'
    if why is not None and cls is not None:
        cls.poll_message_set(why)
    return why is None


def editable_bmesh(context):
    if context.mode == 'EDIT_MESH' and len(context.objects_in_mode) != 1:
        raise ValueError('Works on one mesh at a time: Tab out, select only this mesh, then Tab back into Edit Mode')
    ob = context.active_object
    if context.mode == 'OBJECT':
        core()._activate(context, ob)
        bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(ob.data)
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    bm.normal_update()
    return ob, bm


def piece_tile(context, ob):
    return float(ob.get('ps1_piece_tile', core().tile_size(context)))


def face_ratio(face, matrix):
    lengths = [(matrix @ e.verts[0].co - matrix @ e.verts[1].co).length for e in face.edges]
    return max(lengths) / min(lengths) if lengths and min(lengths) > 1e-12 else math.inf


RECORD_KEY, MARKS_KEY, UNDONE_KEY = 'ps1_workshop_edits', 'ps1_workshop_marks', 'ps1_workshop_undone'


def mesh_counts(ob):
    """[vertices, edges, faces] of the object's mesh as it is now (its edit mesh in Edit Mode)."""
    if ob.mode == 'EDIT':
        bm = bmesh.from_edit_mesh(ob.data)
        return [len(bm.verts), len(bm.edges), len(bm.faces)]
    me = ob.data
    return [len(me.vertices), len(me.edges), len(me.polygons)]


def _json_list(ob, key):
    try:
        value = json.loads(ob.get(key, '[]'))
    except (ValueError, TypeError):
        value = []
    return value if isinstance(value, list) else []


def sync_record(ob, counts, redo=False):
    """Make the builder record follow the mesh. Each entry a build records keeps the mesh's counts before and after
    it (`ps1_workshop_marks`); entries whose after-counts are not the mesh's now were undone (Ctrl+Z, or F9 going
    back to build again) and move to `ps1_workshop_undone`, from where a redo that brings their result back puts
    them back. An Edit Mode undo step holds the mesh only, so the record needs this; the alternative, a full undo
    step with every build, made every undo and F9 change rebuild the file (edit_common.keep_undo_in_step).
    Returns whether anything moved."""
    if RECORD_KEY not in ob and UNDONE_KEY not in ob:
        return False
    history, marks = _json_list(ob, RECORD_KEY), _json_list(ob, MARKS_KEY)
    marks = (marks + [None] * len(history))[:len(history)]
    undone = _json_list(ob, UNDONE_KEY)
    moved = False
    if redo:
        while undone and isinstance(undone[-1], list) and len(undone[-1]) == 2 and undone[-1][1] \
                and undone[-1][1].get('to') == counts:
            entry, mark = undone.pop()
            history.append(entry)
            marks.append(mark)
            moved = True
    while history and isinstance(marks[-1], dict) and marks[-1].get('to') not in (None, counts):
        undone.append([history.pop(), marks.pop()])
        moved = True
    if moved:
        if history:
            ob[RECORD_KEY] = json.dumps(history[-128:], sort_keys=True)
            ob[MARKS_KEY] = json.dumps(marks[-128:])
        else:                               # back to before the first build: no record, as then
            for key in (RECORD_KEY, MARKS_KEY):
                if key in ob:
                    del ob[key]
        ob[UNDONE_KEY] = json.dumps(undone[-32:])
        if 'ps1_carry_on' in ob:
            del ob['ps1_carry_on']
    return moved


def record_edit(ob, operation, _marks=None, **settings):
    """Add a build to the object's builder record. `_marks`: {'from': counts, 'to': counts} of the mesh before and
    after it (Edit Mode builders, edit_common.record); entries undone since are dropped first (sync_record), and a
    new build forgets what could have been redone."""
    if _marks:
        sync_record(ob, _marks['from'])
        if UNDONE_KEY in ob:
            del ob[UNDONE_KEY]
    history = _json_list(ob, RECORD_KEY)
    marks = _json_list(ob, MARKS_KEY)
    marks = (marks + [None] * len(history))[:len(history)]
    history.append(dict(operation=operation, **settings))
    marks.append(_marks)
    ob[RECORD_KEY] = json.dumps(history[-128:], sort_keys=True)
    ob[MARKS_KEY] = json.dumps(marks[-128:])
    for stale in ('ps1_workshop_report', 'ps1_level_check', 'ps1_carry_on'):
        if stale in ob:
            del ob[stale]


def _sync_after_undo(redo):
    for ob in bpy.data.objects:
        if ob.type == 'MESH' and ob.mode == 'EDIT' and (MARKS_KEY in ob or UNDONE_KEY in ob):
            try:
                sync_record(ob, mesh_counts(ob), redo=redo)
            except (ReferenceError, RuntimeError, ValueError):
                pass


@bpy.app.handlers.persistent
def _on_undo(*_args):
    _sync_after_undo(False)


@bpy.app.handlers.persistent
def _on_redo(*_args):
    _sync_after_undo(True)


class PS1_OT_workshop_check(bpy.types.Operator):
    """Count the editable mesh, before modifiers; run again after making changes"""
    bl_idname = 'ps1.workshop_check'
    bl_label = 'Check Active Mesh'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return mesh_poll(context, cls)

    def execute(self, context):
        ob = context.active_object
        owned = ob.mode != 'EDIT'
        bm = bmesh.new() if owned else bmesh.from_edit_mesh(ob.data)
        if owned:
            bm.from_mesh(ob.data)
        try:
            faces = [f for f in bm.faces if not f.hide]
            result = dict(quads=sum(len(f.verts) == 4 for f in faces),
                          triangulated=sum(len(f.verts) - 2 for f in faces),
                          triangles=sum(len(f.verts) == 3 for f in faces),
                          ngons=sum(len(f.verts) > 4 for f in faces),
                          open_edges=sum(e.is_boundary for e in bm.edges if not e.hide),
                          shared_edges=sum(len(e.link_faces) > 2 for e in bm.edges if not e.hide),
                          long_faces=sum(face_ratio(f, ob.matrix_world) > 2.5 for f in faces))
            ob['ps1_workshop_report'] = json.dumps(result)
        finally:
            if owned:
                bm.free()
        self.report({'INFO'}, f"{result['quads']} quads, {result['triangles']} triangles, "
                    f"{result['ngons']} n-gons. {result['triangulated']} triangles after triangulation (visible base mesh)")
        return {'FINISHED'}


LEVEL_CHECKS = (
    # key, label shown in the report, what Find / Select selects for it
    ('hidden', 'Hidden & coincident faces', 'HIDDEN'),
    ('crossing', 'Faces through each other', 'CROSSING'),
    ('tees', 'T-junction vertices', 'TEES'),
    # its own kind: Find's raw Over-shared Edges also picks the zero-thickness ledges this check calls fine
    ('over_shared_edges', 'Edges shared by 3+ faces', 'OVER_SHARED'),
    ('inconsistent_edges', 'Neighbours facing opposite ways', 'FLIPPED'),
    ('ngons', 'N-gons', 'NGONS'),
    ('degenerate', 'Degenerate faces', 'DEGENERATE'),
    ('straight_corners', 'Quads with a straight corner', 'STRAIGHT'),
)


def _water_faces(ob, bm):
    """A test for faces the level draws see-through (surface role water): they do not hide what is under them."""
    layer = bm.faces.layers.int.get('ps1_surface_role')
    if layer is None:
        return None
    water = {i for i, r in enumerate(contract.role_names(ob)) if r == 'water'}
    return (lambda f: f[layer] in water) if water else None


def level_audit(context, ob, bm, hidden=True, distance=0.02, straight=False):
    """mesh_audit.audit for an object: world space, in its tile, water hiding nothing (see mesh_audit.audit)."""
    try:
        tile = float(ob.get('ps1_piece_tile', core().tile_size(context)))
    except (TypeError, ValueError, OverflowError):
        tile = core().tile_size(context)
    if not (math.isfinite(tile) and tile > 0):
        tile = core().tile_size(context)
    return mesh_audit.audit(bm, tile, matrix=ob.matrix_world, skip=_water_faces(ob, bm), hidden=hidden,
                            tee_distance=distance, straight=straight)


def piece_faults(context, ob):
    """The Check Level Mesh faults a live piece has as it evaluates now: [check keys], empty when it is clean (or
    cannot be read)."""
    import bmesh
    from . import edit_common as E
    # the evaluated object's own to_mesh(), outside bpy.data: a datablock made here would make the build that calls
    # this write a full undo step (edit_common.scratch_mesh)
    try:
        context.view_layer.update()
        depsgraph = context.evaluated_depsgraph_get()
        evaluated = ob.evaluated_get(depsgraph)
        me = evaluated.to_mesh()
    except (RuntimeError, ReferenceError):
        return []
    if me is None:
        # a piece with no geometry at all (a fence whose posts are spaced wider than its run): to_mesh()
        # gives nothing, and reading it raised a TypeError that left the piece behind after the tool failed
        return []
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.normal_update()
        bm.faces.ensure_lookup_table()
        found = level_audit(context, ob, bm, hidden=True)
        return [key for key in E.GEOMETRY_CHECKS if found[key]]
    finally:
        bm.free()
        try:
            evaluated.to_mesh_clear()
        except (RuntimeError, ReferenceError):
            pass


def piece_is_empty(context, ob):
    """True when a live piece evaluates to no faces at all with its settings as they are."""
    try:
        context.view_layer.update()
        evaluated = ob.evaluated_get(context.evaluated_depsgraph_get())
        me = evaluated.to_mesh()
    except (RuntimeError, ReferenceError):
        return False
    try:
        return me is None or len(me.polygons) == 0
    finally:
        try:
            evaluated.to_mesh_clear()
        except (RuntimeError, ReferenceError):
            pass


def piece_note(context, ob, what):
    """A sentence for the report of a tool that has just started a live piece on a selection, when the piece as it
    stands has a fault, or no faces at all; '' when it is clean."""
    from . import edit_common as E
    faults = piece_faults(context, ob)
    if not faults:
        if piece_is_empty(context, ob):
            return (f'As it stands the {what} has no faces: its settings leave nothing on a run this short (posts or '
                    f'merlons spaced wider than the run, say). Change its settings in Start Here, or select a longer '
                    f'run, before Bake and Join')
        return ''
    return (f'As it stands the {what} has {E.fault_words(faults)}: a run shorter than its parts, a sharp turn or a '
            f'step in the run does this. Change its settings in Start Here or move the guide\'s points (Tab); Check '
            f'Level Mesh shows where after Bake and Join')


def _guard_tile_roles(context, ob):
    tile = float(ob.get('ps1_piece_tile', core().tile_size(context)))
    if not (math.isfinite(tile) and tile > 0):
        tile = core().tile_size(context)
    water = frozenset(i for i, r in enumerate(contract.role_names(ob)) if r == 'water')
    return tile, ('ps1_surface_role', water)


def kept_start(context, ob, bm):
    """(lender, a copy of the edit mesh as it is now) kept by the result check from an earlier build that started from
    the same mesh (F9), for a builder to use as its snapshot instead of copying the level; (None, None) when there is
    none. Hand it back with guard_region.give_back(lender, copy)."""
    from . import guard_region
    tile, roles = _guard_tile_roles(context, ob)
    return guard_region.borrow(bm, ob.matrix_world, tile, roles)


def level_change(context, ob, before, after, keys, distance=0.02, same_start=False):
    """({check: count} before, after, how) for the checks named in `keys`, of two states of an object's mesh (a
    builder's snapshot and its result): counted only where the edit could have changed them when that is quicker
    (guard_region), which gives the same differences as auditing both whole meshes. `same_start`: `before` is the
    mesh the last check started from (F9, a held retry), so what was worked out for it is kept after a spot check."""
    from . import guard_region
    tile, roles = _guard_tile_roles(context, ob)
    return guard_region.counts(before, after, tile, ob.matrix_world, lambda bm: _water_faces(ob, bm), keys,
                               tee_distance=distance, roles=roles, same_start=same_start)


# Check Level Mesh's own audit while its Then Select picks the offenders: (mesh pointer, distance, result). The
# selection is the same as from a fresh audit of the same mesh, without auditing it a second time.
_HELD_AUDIT = []


def level_offenders(context, ob, bm, kind, distance=0.02):
    """The elements of the edit bmesh that Find / Select picks for a Check Level Mesh problem."""
    key = next(k for k, _label, find in LEVEL_CHECKS if find == kind)
    held = _HELD_AUDIT[0] if _HELD_AUDIT else None
    if held and held[0] == ob.data.as_pointer() and abs(held[1] - distance) < 1e-9 and held[2][key] is not None:
        result = held[2]                # (a check it left out, hidden or straight corners, is None)
    else:
        result = level_audit(context, ob, bm, hidden=(key == 'hidden'), distance=distance,
                             straight=(key == 'straight_corners'))
    seq = bm.verts if key == 'tees' else bm.edges if key.endswith('_edges') else bm.faces
    seq.ensure_lookup_table()
    return [seq[i] for i in result['offenders'][key]]


class PS1_OT_check_level_mesh(bpy.types.Operator):
    """Report mesh faults such as hidden faces, T-junctions and inconsistent facing.
Open boundary edges and joined thin ledges have their own counts. In Object Mode a mesh with modifiers is checked
as evaluated. The report stays on the object until the next check"""
    bl_idname = 'ps1.check_level_mesh'
    bl_label = 'Check Level Mesh'
    bl_options = {'REGISTER', 'UNDO'}

    hidden: BoolProperty(name='Hidden & Coincident Faces', default=True,
                         description='Look for faces nothing can see (buried inside another part) and faces lying '
                                     'on another face that faces the same way, however little they overlap (both '
                                     'of the pair count: they flicker). The one slow check: a few seconds on a very '
                                     'large mesh')
    distance: FloatProperty(name='T-junction Distance (tiles)', default=0.02, min=0.0001, max=1.0,
                            description='Distance used to flag an unjoined vertex that sits along another edge. '
                                        'The check leaves the geometry where it is')
    straight: BoolProperty(name='Quads with a Straight Corner', default=False,
                           description='Also count quads with a corner on a straight line: the PS1 draws them as a '
                                       'sliver and a triangle whose side runs past that corner, a T-junction in the '
                                       'game. Off by default: the builders do not look for them, and welding a '
                                       'piece into a face leaves them')
    select: EnumProperty(name='Then Select', items=[
        ('WORST', 'First Problem Found', 'Select the offenders of the first check that found any, in the order '
                                         'of the report (hidden faces first); nothing when the mesh is clean'),
        ('NONE', 'Nothing', 'Leave the selection alone')], default='WORST',
        description='In Edit Mode, or on a mesh without modifiers, select the offenders so you can see them')

    @classmethod
    def poll(cls, context):
        return mesh_poll(context, cls)

    def execute(self, context):
        ob = context.active_object
        if context.mode == 'EDIT_MESH' and len(context.objects_in_mode) != 1:
            self.report({'ERROR'}, 'Works on one mesh at a time: Tab out, select only this mesh, then Tab back into Edit Mode')
            return {'CANCELLED'}
        editing = ob.mode == 'EDIT'
        evaluated = not editing and bool(ob.modifiers)
        if editing:
            bm = bmesh.from_edit_mesh(ob.data)
            bm.verts.ensure_lookup_table()
        else:
            bm = bmesh.new()
            if evaluated:
                eval_ob = ob.evaluated_get(context.evaluated_depsgraph_get())
                bm.from_mesh(eval_ob.data)
            else:
                bm.from_mesh(ob.data)
        try:
            result = level_audit(context, ob, bm, hidden=self.hidden, distance=self.distance,
                                 straight=self.straight)
        finally:
            if not editing:
                bm.free()
        report = {k: v for k, v in result.items() if k != 'offenders'}
        report['evaluated'] = evaluated
        report['distance'] = self.distance
        ob['ps1_level_check'] = json.dumps(report)
        problems = [(key, label, find, report[key]) for key, label, find in LEVEL_CHECKS if report[key]]
        from . import edit_common as E
        summary = E.plural(report['faces'], 'face') + ': ' + (
            E.fault_counts(report, [key for key, *_ in problems]) if problems else 'clean, the way the levels are built')
        if report['hidden'] is None:
            summary += ' (hidden faces not checked)'
        if problems and self.select == 'WORST' and not evaluated:
            kind = problems[0][2]
            _HELD_AUDIT[:] = [(ob.data.as_pointer(), self.distance, result)]
            try:
                bpy.ops.ps1.workshop_select(kind=kind, distance=self.distance)
            finally:
                _HELD_AUDIT.clear()
            summary += f"; selected {E.fault_counts(report, [problems[0][0]])}"
        elif problems and evaluated:
            summary += '; counted on the evaluated mesh (apply or convert the piece to select them)'
        self.report({'WARNING' if problems else 'INFO'}, summary)
        return {'FINISHED'}


class PS1_OT_workshop_select(bpy.types.Operator):
    """Replace the selection with matching visible faces or open edges on the active mesh"""
    bl_idname = 'ps1.workshop_select'
    bl_label = 'Find Mesh Features'
    bl_options = {'REGISTER', 'UNDO'}
    kind: EnumProperty(name='Find', items=[
        ('LONG', 'Long Faces', 'Faces with a high longest-edge to shortest-edge ratio; a review aid'),
        ('TRIS', 'Triangles', 'Faces with three sides'),
        ('NGONS', 'N-gons', 'Faces with more than four sides'),
        ('OPEN', 'Open Edges', 'Edges used by exactly one face; cave mouths and terrain borders may be intentional'),
        ('SHARED', 'Over-shared Edges', 'Edges used by more than two faces'),
        ('OVER_SHARED', 'Edges Shared by 3+ Faces', 'Edges used by more than two faces, leaving out the zero-thickness '
                                                    'ledges welded into a cliff, which are fine (Check Level Mesh)'),
        ('HIDDEN', 'Hidden & Coincident Faces', 'Faces nothing can see (inside another part), and faces lying flat '
                                                'on another face that faces the same way, however little they '
                                                'overlap: both of the pair (Check Level Mesh)'),
        ('CROSSING', 'Faces Through Each Other', 'Faces that pass through another face, such as a bent piece '
                                                 'folding through itself (Check Level Mesh)'),
        ('TEES', 'T-junction Vertices', 'Vertices sitting on an edge they are not part of: a crack in the game '
                                        '(Check Level Mesh; Find Unjoined Contacts welds the open ones)'),
        ('FLIPPED', 'Inconsistent Facing', 'Edges whose two faces face opposite ways (Match Facing turns them)'),
        ('DEGENERATE', 'Degenerate Faces', 'Faces with no area, or with two corners in one place'),
        ('STRAIGHT', 'Quads with a Straight Corner', 'Four-cornered faces with a corner on a straight line: the PS1 '
                                                     'draws them as a sliver and a triangle whose side runs past that '
                                                     'corner, a T-junction in the game (Check Level Mesh)')],
        default='LONG')
    ratio: FloatProperty(name='Edge Ratio Above', default=2.5, min=1.01, max=100,
                         description='Longest edge divided by shortest edge, measured in world space')
    distance: FloatProperty(name='T-junction Distance (tiles)', default=0.02, min=0.0001, max=1.0, description="How close a vertex must be to another surface's edge (tiles) to count as a T-junction. Check Level Mesh uses 0.02")

    @classmethod
    def poll(cls, context):
        return mesh_poll(context, cls)

    def draw(self, context):
        self.layout.prop(self, 'kind')
        if self.kind == 'LONG':
            self.layout.prop(self, 'ratio')
        elif self.kind == 'TEES':
            self.layout.prop(self, 'distance')

    def execute(self, context):
        try:
            ob, bm = editable_bmesh(context)
        except ValueError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        for seq in (bm.faces, bm.edges, bm.verts):
            for elem in seq:
                elem.select_set(False)
        bm.select_history.clear()
        bm.faces.active = None
        edges = self.kind in {'OPEN', 'SHARED', 'OVER_SHARED', 'FLIPPED'}
        verts = self.kind == 'TEES'
        bm.select_mode = {'VERT'} if verts else {'EDGE'} if edges else {'FACE'}
        context.tool_settings.mesh_select_mode = (verts, edges, not (verts or edges))
        if self.kind in {'HIDDEN', 'CROSSING', 'TEES', 'OVER_SHARED', 'FLIPPED', 'DEGENERATE', 'STRAIGHT'}:
            found = level_offenders(context, ob, bm, self.kind, self.distance)
        elif edges:
            found = [e for e in bm.edges if not e.hide and
                     (e.is_boundary if self.kind == 'OPEN' else len(e.link_faces) > 2)]
        else:
            found = [f for f in bm.faces if not f.hide and
                     ((self.kind == 'LONG' and face_ratio(f, ob.matrix_world) > self.ratio)
                      or (self.kind == 'TRIS' and len(f.verts) == 3)
                      or (self.kind == 'NGONS' and len(f.verts) > 4))]
        for elem in found:
            elem.select_set(True)
        if found and not (edges or verts):
            bm.faces.active = found[-1]
        bm.select_flush_mode()
        bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
        from .edit_common import plural
        what = plural(len(found), 'vertex', 'vertices') if verts else plural(len(found), 'edge' if edges else 'face')
        self.report({'INFO'}, f"Selected {what}")
        return {'FINISHED'}


def protected_vertices(ob, bm, selected, boundary, ports, surfaces):
    locked = {v for v in bm.verts if v.hide}
    if boundary:
        locked.update(v for v in selected if v.is_boundary or any(
            e.other_vert(v) not in selected for e in v.link_edges))
    deform = bm.verts.layers.deform.active
    if ports and deform is not None:
        ids = {g.index for g in ob.vertex_groups if g.name.startswith('port_')}
        locked.update(v for v in selected if any(v[deform].get(i, 0) > .001 for i in ids))
    role_layer = bm.faces.layers.int.get('ps1_surface_role')
    if surfaces and role_layer is not None:
        roles = contract.role_names(ob)
        keep = {'grass', 'paving', 'floor', 'mouth', 'water', 'shore'}
        for f in bm.faces:
            idx = f[role_layer]
            if 0 <= idx < len(roles) and roles[idx] in keep:
                locked.update(f.verts)
    return locked


def no_movable_message(ob, bm, selected, boundary, ports, surfaces):
    """Why no selected vertex can move: which protection holds them, so the warning says what to turn off
    (it only said to change "the protection options", and a floor patch is held by two of them at once)."""
    if not selected:
        return 'No vertices are selected. Select the patch to shape (Vertex or Face Select), then try again'
    held = []
    for name, on, flags in (('Protect Surface Roles', surfaces, (False, False, True)),
                            ('Pin Patch Borders', boundary, (True, False, False)),
                            ('Pin Connection Ports', ports, (False, True, False))):
        if on:
            n = len({v for v in selected if not v.hide} & protected_vertices(ob, bm, selected, *flags))
            if n:
                held.append((name, n))
    hidden = sum(1 for v in selected if v.hide)
    total = len(selected)
    if not held:
        return (f'No movable vertices: the {total} selected are hidden. Unhide them (Alt+H) first' if hidden else
                'No movable vertices. Select a larger patch, or change the protection options before confirming')
    words = {'Protect Surface Roles': 'on grass, paving, floor, mouth, water or shore faces',
             'Pin Patch Borders': 'on the patch border or an open edge', 'Pin Connection Ports': 'in a port_ group'}
    said = '; '.join(f'{n} {words[name]} ({name})' for name, n in held)
    count = dict(held)
    visible = total - hidden
    steps = []
    if count.get('Pin Patch Borders', 0) >= visible:
        steps.append('select a larger patch: this one has no vertex inside its border')
    if 'Protect Surface Roles' in count:
        steps.append('turn off Protect Surface Roles in the dialog to shape walkable ground')
    if 'Pin Connection Ports' in count and not steps:
        steps.append('turn off Pin Connection Ports in the dialog')
    return f"No movable vertices: of the {total} selected, {said}. To shape them, {', and '.join(steps)}"


class PS1_OT_workshop_shape(bpy.types.Operator):
    """Reshape selected vertices without adding faces; use F9 to adjust the last operation"""
    bl_idname = 'ps1.workshop_shape'
    bl_label = 'Shape Selected Patch'
    bl_options = {'REGISTER', 'UNDO'}
    kind: EnumProperty(name='Action', items=[('ROCK', 'Rock Selected Vertices',
                                             'Push the selected vertices in and out along their normals with broad noise '
                                             '(Amount and Shape Size in tiles); F9 adjusts it straight after'),
                                            ('RELAX', 'Relax Selected Vertices',
                                             'Move the selected vertices towards the average of their neighbours, '
                                             'smoothing bumps (Relax Strength, Passes); F9 adjusts it straight after')])
    amount: FloatProperty(name='Amount (tiles)', default=.12, min=0, max=2, description="How far a vertex can be pushed in or out along its normal (tiles). The strongest bumps reach about this far")
    size: FloatProperty(name='Shape Size (tiles)', default=2, min=.1, max=100, description="How wide each bump is (tiles). Small gives choppy, angular facets; large gives broad lumps")
    seed: IntProperty(name='Seed', default=7, description='Another random variation of the shape')
    factor: FloatProperty(name='Relax Strength', default=.25, min=0, max=1, description="How far each pass moves a vertex toward the average of its neighbours: 0 not at all, 1 all the way")
    iterations: IntProperty(name='Passes', default=3, min=1, max=50, description="How many times Relax is repeated. More passes smooth further")
    pin_boundary: BoolProperty(name='Pin Patch Borders', default=True,
                              description='Keep open mesh borders and selected vertices touching unselected vertices fixed')
    pin_ports: BoolProperty(name='Pin Connection Ports', default=True,
                           description='Keep vertices in port_ vertex groups fixed')
    pin_surfaces: BoolProperty(name='Protect Surface Roles', default=True,
                              description='Keep grass, paving, floor, mouth, water and shore vertices fixed when PS1 roles exist')

    @classmethod
    def poll(cls, context):
        return edit_poll(context, cls)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'kind')
        for prop in (('amount', 'size', 'seed') if self.kind == 'ROCK' else ('factor', 'iterations')):
            lay.prop(self, prop)
        for prop in ('pin_boundary', 'pin_ports', 'pin_surfaces'):
            lay.prop(self, prop)

    def execute(self, context):
        ob, bm = editable_bmesh(context)
        if ob.data.shape_keys is not None:
            self.report({'ERROR'}, 'This mesh has shape keys, which the patch tools can\'t shape. Remove them (Object Data '
                                   'properties > Shape Keys), or work on a copy without them')
            return {'CANCELLED'}
        matrix = ob.matrix_world.copy()
        if abs(matrix.determinant()) < 1e-12:
            self.report({'ERROR'}, 'The object\'s scale is 0 on an axis. Set it back above 0 (sidebar Item tab > Scale), '
                                   'then try again')
            return {'CANCELLED'}
        selected = {v for v in bm.verts if v.select and not v.hide}
        locked = protected_vertices(ob, bm, selected, self.pin_boundary, self.pin_ports, self.pin_surfaces)
        movable = selected - locked
        if not movable:
            self.report({'WARNING'}, no_movable_message(ob, bm, selected, self.pin_boundary, self.pin_ports,
                                                        self.pin_surfaces))
            return {'CANCELLED'}
        inverse = matrix.inverted()
        coords = {v: matrix @ v.co for v in bm.verts}
        tile = piece_tile(context, ob)
        if self.kind == 'RELAX':
            for _ in range(self.iterations):
                moved = {}
                for v in movable:
                    neighbours = [e.other_vert(v) for e in v.link_edges]
                    if neighbours:
                        average = sum((coords[n] for n in neighbours), Vector()) / len(neighbours)
                        moved[v] = coords[v].lerp(average, self.factor)
                coords.update(moved)
        else:
            rng = random.Random(self.seed)
            offset = Vector(tuple(rng.uniform(-100, 100) for _ in range(3)))
            normal_matrix = matrix.to_3x3().inverted().transposed()
            # Object-relative samples keep the same seeded shape when a piece is translated.
            origin = matrix.translation
            for v in movable:
                sample = (coords[v] - origin) / (tile * self.size) + offset
                displacement = noise.noise(sample, noise_basis='PERLIN_ORIGINAL')
                normal = (normal_matrix @ v.normal).normalized()
                coords[v] += normal * (displacement * tile * self.amount)
        for v in movable:
            v.co = inverse @ coords[v]
        bm.normal_update()
        bmesh.update_edit_mesh(ob.data, loop_triangles=True, destructive=False)
        record_edit(ob, self.kind.lower(), vertices=sorted(v.index for v in movable),
                    pinned=len(selected & locked), amount_tiles=self.amount, size_tiles=self.size,
                    seed=self.seed, strength=self.factor, passes=self.iterations,
                    pin_boundary=self.pin_boundary, pin_ports=self.pin_ports, pin_surfaces=self.pin_surfaces)
        self.report({'INFO'}, f"Changed {len(movable)} vertices; pinned {len(selected & locked)} selected vertices")
        return {'FINISHED'}


class PS1_OT_workshop_copy(bpy.types.Operator):
    """Keep this standalone mesh hidden and edit a copy with independent mesh data"""
    bl_idname = 'ps1.workshop_copy'
    bl_label = 'Save & Edit Mesh Copy'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return mesh_poll(context, cls, object_mode=True)

    def execute(self, context):
        ob = context.active_object
        if ob.children:
            self.report({'ERROR'}, 'This object has child pieces. Select its hierarchy and use Shift+D to copy the assembly')
            return {'CANCELLED'}
        identity.fix_copies()
        if contract.shared_placement([ob]):
            self.report({'ERROR'}, f'{ob.name} also appears in another scene, a collection instance or an asset. '
                        'A copy in the same collection would appear there too. Make a single local placement first')
            return {'CANCELLED'}
        new = ob.copy()
        new.data = ob.data.copy()
        new.name = ob.name + ' edit'
        for collection in ob.users_collection:
            collection.objects.link(new)
        finish_version(context, ob, new)
        self.report({'INFO'}, 'Independent mesh copy ready; materials and modifier targets remain shared')
        return {'FINISHED'}


def finish_version(context, ob, new):
    """Link an independent copy only after its mesh has been built successfully."""
    if ob.get('ps1_piece_id'):
        new['ps1_previous_piece'] = ob['ps1_piece_id']
        new['ps1_piece_id'] = str(uuid.uuid4())
        identity.claim(new, 'ps1_piece_id')
    if ob.get('ps1_uid'):
        new['ps1_uid'] = uuid.uuid4().hex
        identity.claim(new, 'ps1_uid')
    ob['ps1_workshop_saved'] = True
    new['ps1_workshop_saved'] = True
    _version_id(ob)
    new['ps1_workshop_id'] = uuid.uuid4().hex
    _version_id(new)
    new.hide_render = False
    new.ps1_workshop_previous = ob
    new.ps1_workshop_next = None
    ob.ps1_workshop_next = new
    # Local hide, and render hide only when that cannot reach another scene or instance
    contract.retire(ob)
    new.hide_set(False)
    core()._activate(context, new)


def linked_version(ob, newer, copy=None):
    """The previous or newer saved version of ob, or None. A Shift+D copy of a saved version
    carries the original's version pointers; it is its own mesh, so it gets none. Pass copy (the
    result of identity.is_copy) when it is already known: the check scans every object."""
    if identity.is_copy(ob, 'ps1_workshop_id') if copy is None else copy:
        return None
    return ob.ps1_workshop_next if newer else ob.ps1_workshop_previous


def _version_id(ob):
    if not ob.get('ps1_workshop_id'):
        ob['ps1_workshop_id'] = uuid.uuid4().hex
    identity.claim(ob, 'ps1_workshop_id')


class PS1_OT_workshop_version(bpy.types.Operator):
    """Compare mesh versions in the viewport; render visibility is not changed"""
    bl_idname = 'ps1.workshop_version'
    bl_label = 'View Mesh Version'
    bl_options = {'REGISTER', 'UNDO'}
    next: BoolProperty(name='Newer', default=False)

    @classmethod
    def poll(cls, context):
        return mesh_poll(context, cls, object_mode=True)

    def execute(self, context):
        ob = context.active_object
        identity.fix_copies()
        target = linked_version(ob, self.next)
        if target is None or target.name not in context.view_layer.objects:
            self.report({'WARNING'}, f'There is no {"newer" if self.next else "earlier"} saved version of this mesh in this '
                                    f'view layer (it was deleted, or its collection is excluded)')
            return {'CANCELLED'}
        was_hidden = target.hide_get()
        target.hide_set(False)
        if not target.visible_get():
            from .getting_started import _why_unseen
            target.hide_set(was_hidden)
            self.report({'WARNING'}, _why_unseen(context, target))
            return {'CANCELLED'}
        ob.hide_set(True)
        core()._activate(context, target)
        return {'FINISHED'}


def draw_edit_tools(lay, context, compact=False):
    """The mesh Edit Mode toolset in task order: find, shape, surface, trace (atlas tiles are Sprotile's). Drawn by the
    Edit Mode Workshop panel (always open in mesh Edit Mode)."""
    draw_smart_build(lay)
    col = lay.column(align=True)
    col.label(text='Find', icon='VIEWZOOM')
    col.operator_menu_enum('ps1.workshop_select', 'kind', text='Find / Select...', icon='RESTRICT_SELECT_OFF')
    col.operator('ps1.workshop_check', icon='VIEWZOOM')
    col.operator('ps1.check_level_mesh', icon='CHECKMARK')
    col.operator('ps1.visual_audit', icon='FACESEL')
    draw_level_check(lay, context.active_object)
    col = lay.column(align=True)
    col.label(text='Shape selected vertices', icon='SCULPTMODE_HLT')
    row = col.row(align=True)
    row.operator('ps1.workshop_shape', text='Rock').kind = 'ROCK'
    row.operator('ps1.workshop_shape', text='Relax').kind = 'RELAX'
    col = lay.column(align=True)
    col.label(text='Surface role of selected faces', icon='MATERIAL')
    col.operator_menu_enum('ps1.selected_surface', 'role', text='Set Selected Surface')
    draw_build_tools(lay, context)
    col = _group(lay, 'PS1_edit_place', 'Place a piece on the selection', 'PACKAGE')
    if col is not None:
        col.menu('PS1_MT_add_at_selection', text='Add at Selection', icon='ADD')
    if not compact:
        prefs = core().preferences(context)
        if prefs is not None:
            lay.prop(prefs, 'edit_tools_by_select_mode')
    lay.label(text='Right-click menu: PS1 Tools.', icon='INFO')


def _group(lay, idname, label, icon):
    """A collapsible group (a layout panel: open by default, Blender remembers it)."""
    header, body = lay.panel(idname, default_closed=False)
    header.label(text=label, icon=icon)
    return body.column(align=True) if body is not None else None


# Select mode (vertex, edge, face) -> the group of builders that starts from that kind of selection.
SELECT_GROUPS = (('EDGE', 1, 'Edge Builders', 'EDGESEL'), ('FACE', 2, 'Face Builders', 'FACESEL'),
                 ('VERT', 0, 'Vertex Tools', 'VERTEXSEL'))


def shown_select_groups(context):
    """The builder groups to draw in full: all three, or (Match Tools to Select Mode) those of the select
    modes that are on. The tools themselves never check the select mode; this only shortens the panel."""
    if context is None or not core().edit_tools_by_select_mode(context):
        return {'VERT', 'EDGE', 'FACE'}
    modes = tuple(context.tool_settings.mesh_select_mode)
    return {kind for kind, index, _label, _icon in SELECT_GROUPS if modes[index]} or {'VERT', 'EDGE', 'FACE'}


def draw_build_tools(lay, context=None):
    """The builders that add to the mesh being edited (edit_edges, edit_faces, edit_repair, edit_grow, edit_fill,
    edit_cave) and the selected-vertex tools (edit_points), in groups that fold away. With the optional Match Tools
    to Select Mode only the groups for the current select mode are listed; the others become one button each."""
    shown = shown_select_groups(context)
    if 'EDGE' in shown:
        _draw_edge_builders(lay)
    if 'FACE' in shown:
        _draw_face_builders(lay)
    if 'VERT' in shown:
        col = _group(lay, 'PS1_edit_vertices', 'Selected vertices', 'VERTEXSEL')
        if col is not None:
            from . import edit_points
            edit_points.draw_vertex_tools(col)
    if len(shown) < 3:
        col = lay.column(align=True)
        col.label(text='More builders (switches select mode)', icon='RESTRICT_SELECT_OFF')
        row = col.row(align=True)
        for kind, _index, label, icon in SELECT_GROUPS:
            if kind not in shown:
                row.operator('mesh.select_mode', text=label, icon=icon).type = kind
    col = _group(lay, 'PS1_edit_repair', 'Repair', 'TOOL_SETTINGS')
    if col is not None:
        draw_buttons(col, REPAIR_TOOLS, context=bpy.context)
    col = _group(lay, 'PS1_edit_inspect_routes', 'Select & check caves / paths', 'VIEWZOOM')
    if col is not None:
        row = col.row(align=True)
        row.operator('ps1.select_cave_surface', text='Floor').part = 'FLOOR'
        row.operator('ps1.select_cave_surface', text='Walls').part = 'WALL'
        row.operator('ps1.select_cave_surface', text='Ceiling').part = 'CEILING'
        col.operator('ps1.check_route_clearance')
        col.operator('ps1.spyro_reach', icon='FORCE_HARMONIC')
        col.operator('ps1.play_test', icon='PLAY')


class Button:
    """One builder button. The sidebar group and the right-click menu are both drawn from one list of these, so the
    two cannot drift apart: `text` is the sidebar's label (None: the operator's own), `menu` the menu's (with "..."
    where the tool opens its settings), `enum` names the property an operator_menu_enum lists, and `props` are set on
    the operator (Raise Terrace and Sink Pool are one tool with two modes)."""
    __slots__ = ('op', 'menu', 'text', 'icon', 'enum', 'props')

    def __init__(self, op, menu, text=None, icon='NONE', enum=None, **props):
        self.op, self.menu, self.text, self.icon, self.enum, self.props = op, menu, text, icon, enum, props


B = Button


class Section:
    """A heading inside a builder list: the sidebar draws it as a small label above its buttons, the right-click
    menu as a separator and a label, so a long group reads as a few short ones. `hint` (what to select) is kept for the
    docs (the Tool Guide lists it), not drawn.
    `needs` ('EDGE', 'FACE' or None) greys the section's buttons in the sidebar while nothing of that kind is selected,
    so the ones that fit the selection stand out (they still run, and say what they need). `all_buttons` skips it."""
    __slots__ = ('label', 'icon', 'hint', 'needs')

    def __init__(self, label, icon='NONE', hint='', needs=None):
        self.label, self.icon, self.hint, self.needs = label, icon, hint, needs


S = Section
# A tuple is a row of buttons side by side in the sidebar; the menu lists them one per line.
EDGE_BUILDERS = (
    S('Grow the floor', 'EDGESEL', "A floor's open edge run", 'EDGE'),
    B('ps1.extrude_edges_tiles', 'Extrude Edges by Tiles...', icon='EDGESEL'),
    B('ps1.section_loft', 'Section Loft from Edges...', icon='CURVE_BEZCURVE'),
    B('ps1.add_area_from_edge', 'Add Area off Edge...', icon='MOD_EDGESPLIT'),
    B('ps1.rim_cap', 'Rim Cap...'),
    B('ps1.path_from_edges', 'Path from Edge Chain...'),
    S('Walls, cliffs & mountains', 'RNDCURVE', 'An open edge run or a wall top', 'EDGE'),
    B('ps1.wall_from_edges', 'Wall from Edges...', icon='MOD_SOLIDIFY'),
    B('ps1.wall_bays', 'Wall Bays from Edges...', icon='MOD_BUILD'),
    B('ps1.mountain_face', 'Mountain Face from Edges...', icon='RNDCURVE'),
    # the live version beside it (it sat alone at the foot of the panel, under every builder group): a wall,
    # cliff, mountain or ridge guide traced on the edges, edited live, then Bake and Join welds its foot onto them
    B('ps1.edges_to_spline', 'Selected Edges to Spline', text='Selected Edges to Spline', icon='CURVE_BEZCURVE',
      enum='kind'),
    (B('ps1.battlement_from_edges', 'Battlement from Edges...', text='Battlement', icon='CURVE_BEZCURVE'),
     B('ps1.fence_from_edges', 'Fence from Edges...', text='Fence')),
    S('Stairs, ramps & bridges', 'SORT_ASC', 'One run, or two facing runs', 'EDGE'),
    # one Stairs entry: its Style (Stair Flight, Stepped Walk, Block Steps) is chosen from the button's list
    B('ps1.stairs_from_edges', 'Stairs', text='Stairs', icon='SORT_ASC', enum='style'),
    (B('ps1.ramp_between_edges', 'Ramp between Edges...', text='Ramp'),
     B('ps1.bridge_between_edges', 'Bridge between Edges...', text='Bridge')),
    B('ps1.live_bridge_from_edges', 'Live Bridge from Edges...', icon='CURVE_BEZCURVE'),
    B('ps1.stitch_edges', 'Stitch Edges...', icon='AUTOMERGE_ON'),
    S('Live pieces along the edges', 'CURVE_BEZCURVE', 'An edge run; a loop for a room', 'EDGE'),
    (B('ps1.live_from_edges', 'Cliff Walk from Edges...', text='Cliff Walk', kind='CLIFF_WALK'),
     B('ps1.live_from_edges', 'Arch Arcade from Edges...', text='Arcade', kind='ARCADE', simple_viaduct=False),
     B('ps1.live_from_edges', 'Stepping Stones from Edges...', text='Stones', kind='STONES')),
    B('ps1.live_from_edges', 'Simple Viaduct from Edges...', text='Simple Viaduct', kind='ARCADE', simple_viaduct=True),
    # a closed edge loop (marked edges are its doorways): Add Live Room / Hall fits its plan to the loop
    B('ps1.live_room_add', 'Live Room on the Edge Loop', text='Live Room on the Loop', icon='HOME', enum='preset'),
    S('Caves & tunnels', 'MOD_SCREW', 'Hole rims or wall faces. Live Drop Cave uses a hole rim, ground faces or the cursor.'),
    B('ps1.live_cave_from_opening', 'Live Cave from Opening...', icon='CURVE_BEZCURVE'),
    B('ps1.live_drop_cave', 'Live Drop Cave from Ground...', icon='CURVE_BEZCURVE'),
    B('ps1.live_tunnel_between', 'Live Tunnel between Openings...', icon='CURVE_BEZCURVE'),
    B('ps1.cave_entrance', 'Mark Cave Entrance', text='Mark Cave Entrance', action='MARK'),
    (B('ps1.cave_entrance', 'Clear Entrance Marks', text='Clear Entrance Marks', action='CLEAR'),
     B('ps1.cave_entrance', 'Select Marked Entrances', text='Select Marked Entrances', action='SELECT')),
    S('Place on the level', 'SNAP_FACE', 'Click on the mesh for Draw on the Level. For Seat on Wall, select an open edge lying on a wall face.'),
    B('ps1.draw_on_level', 'Draw on the Level...', icon='GREASEPENCIL'),     # no edges needed: click points on the mesh
    B('ps1.seat_on_wall', 'Seat on Wall', icon='SNAP_FACE'),
)
FACE_BUILDERS = (
    S('Raise, sink & shape the ground', 'TRIA_UP', 'A patch of floor faces', 'FACE'),
    (B('ps1.raise_terrace', 'Raise Terrace...', text='Raise Terrace', icon='TRIA_UP', mode='RAISE'),
     B('ps1.raise_terrace', 'Sink Pool...', text='Sink Pool', icon='TRIA_DOWN', mode='SINK')),
    B('ps1.sunken_pit', 'Sunken Pit...', text='Sunken Pit', icon='TRIA_DOWN_BAR'),
    B('ps1.inset_tiles', 'Inset by Tiles...', icon='FULLSCREEN_EXIT'),
    B('ps1.vertex_heights', 'Slope in a Direction...', text='Slope Faces', mode='SLOPE'),
    B('ps1.fill_gaps_rock', 'Fill Gaps...', icon='MESH_ICOSPHERE'),
    S('Build up from the faces', 'MESH_CUBE', 'Floor or wall-top faces', 'FACE'),
    B('ps1.prepare_room_floor', 'Prepare Room Floor', icon='MOD_SOLIDIFY'),
    B('ps1.upper_room', 'Upper Levels from Floor', text='Upper Levels from Floor', icon='HOME', enum='form'),
    B('ps1.wall_balcony', 'Balcony from Wall Faces', text='Balcony from Wall Faces', icon='FACESEL', enum='profile'),
    B('ps1.steps_from_faces', 'Steps from Faces...', text='Steps from Faces', icon='SORT_ASC'),
    B('ps1.grow_tower', 'Grow Tower / Pedestal...'),
    # one Roof / Hill / Peak entry (Add Roof and Grow Hill / Peak in earlier builds): its Shape is chosen from the list
    B('ps1.roof_hill', 'Roof / Hill / Peak', text='Roof / Hill / Peak', icon='TRIA_UP_BAR', enum='shape'),
    B('ps1.fence_around_faces', 'Fence on Faces...', icon='CURVE_BEZCURVE'),
    # floor faces (marked edges are its doorways): Add Live Room / Hall fits its plan to their outline; its Cave
    # Chamber preset is what Cave from Floor made
    B('ps1.live_room_add', 'Live Room on the Faces', text='Live Room on the Faces', icon='HOME', enum='preset'),
    S('Paths', 'CURVE_PATH', "A path's faces", 'FACE'),
    B('ps1.grade_path', 'Grade Path...'),
    B('ps1.path_width', 'Widen / Narrow Path...'),
    B('ps1.path_shoulders', 'Path Shoulders / Banks...'),
    S('Openings, caves & tunnels', 'MOD_SCREW', 'Wall or ground faces'),
    B('ps1.cut_opening', 'Cut Opening...'),
    B('ps1.live_cave_from_opening', 'Live Cave from Opening...', icon='CURVE_BEZCURVE'),
    B('ps1.live_drop_cave', 'Live Drop Cave from Ground...', icon='CURVE_BEZCURVE'),
    # two patches of floor faces (it sat with the edge builders, folded away in Face Select)
    B('ps1.live_tunnel_between_floors', 'Live Tunnel between Floors...', icon='CURVE_BEZCURVE'),
)
REPAIR_TOOLS = (
    S('Faces', 'MESH_GRID', 'Selected faces or, for Quad Fill, closed edge loops. Some tools also work on the whole mesh.'),
    B('ps1.quad_fill', 'Quad Fill...', icon='MESH_GRID'),
    B('ps1.triangles_to_quads', 'Triangles to Quads...', icon='MOD_TRIANGULATE'),
    B('ps1.tidy_quads', 'Tidy Quads...', icon='MESH_PLANE'),
    B('ps1.merge_wall_rows', 'Merge Wall Rows...'),
    B('ps1.match_facing', 'Match Facing', icon='NORMALS_FACE'),
    S('Edges & seams', 'EDGESEL', 'Selected edges or faces'),
    B('ps1.dissolve_loop_safe', 'Dissolve Loop Safely', icon='EDGESEL'),
    B('ps1.cut_at_tile_line', 'Cut at Tile Line...', icon='MOD_LATTICE'),
    B('ps1.subdivide_edges_tiles', 'Subdivide Edges by Tiles...', icon='SNAP_MIDPOINT'),
    B('ps1.find_unjoined', 'Find Unjoined Contacts...'),
)
del B, S


def selected_kinds(context):
    """{'EDGE', 'FACE'}: what is selected in the meshes being edited (Blender's own counts, nothing walked)."""
    kinds = set()
    for ob in getattr(context, 'objects_in_mode_unique_data', None) or ():
        me = getattr(ob, 'data', None)
        if getattr(ob, 'type', '') != 'MESH' or me is None:
            continue
        if me.total_edge_sel:
            kinds.add('EDGE')
        if me.total_face_sel:
            kinds.add('FACE')
    return kinds


def draw_buttons(lay, buttons, menu=False, context=None):
    """Draw a list of `Button`s: as the sidebar group (rows side by side, short labels) or, with `menu`, as a
    right-click menu (one per line, the menu labels). In the sidebar a Section's hint goes under its heading and, given
    `context`, a section whose `needs` is not selected is drawn greyed (its buttons still run)."""
    first = True
    target = lay
    kinds = selected_kinds(context) if context is not None and not menu else None
    for item in buttons:
        if isinstance(item, Section):
            if not first:
                lay.separator()
            lay.label(text=item.label, icon=item.icon)
            target = lay
            if not menu:
                target = lay.column(align=True)
                # (the hint, what to select, is the section's tooltip-free reference: the Tool Guide and lessons say it;
                # the sidebar keeps to headings)
                if kinds is not None and item.needs and item.needs not in kinds:
                    target.active = False
            first = False
            continue
        first = False
        if isinstance(item, tuple):
            row = target if menu else target.row(align=True)
            for button in item:
                _draw_button(row, button, menu)
        else:
            _draw_button(target, item, menu)


def _draw_button(lay, button, menu):
    label = button.menu if menu else button.text
    kwargs = {'icon': button.icon}
    if label is not None:
        kwargs['text'] = label
    if button.enum:
        lay.operator_menu_enum(button.op, button.enum, **kwargs)
        return
    op = lay.operator(button.op, **kwargs)
    for key, value in button.props.items():
        setattr(op, key, value)


def all_buttons(buttons):
    """Every `Button` in a list, rows unpacked."""
    for item in buttons:
        if not isinstance(item, Section):
            yield from (item if isinstance(item, tuple) else (item,))


def _draw_edge_builders(lay):
    col = _group(lay, 'PS1_edit_from_edges', 'Build from selected edges', 'EDGESEL')
    if col is not None:
        draw_buttons(col, EDGE_BUILDERS, context=bpy.context)


def _draw_face_builders(lay):
    col = _group(lay, 'PS1_edit_from_faces', 'Build from selected faces', 'FACESEL')
    if col is not None:
        draw_buttons(col, FACE_BUILDERS, context=bpy.context)


def draw_smart_build(lay):
    """Smart Build heads the Edit Mode toolset: it reads the selection and runs the builder below
    that fits it, so the groups that follow are still there for choosing a builder yourself."""
    col = lay.column(align=True)
    row = col.row(align=True)
    row.scale_y = 1.3
    row.operator('ps1.smart_build', icon='SHADERFX')
    # type what you want to do: every tool that runs here, by name, section and plain words
    col.operator('ps1.find_tool', text='Find a Tool...', icon='VIEWZOOM')
    # Blender's Adjust Last Operation: the same settings F9 shows, from a button that is always in the same place
    col.operator('screen.redo_last', text='Adjust Last (F9)', icon='PREFERENCES')
    from . import edit_smart
    key = edit_smart.pie_key(bpy.context)
    col.label(text='Builds what fits the selection.')
    if key:
        col.label(text=f'{key}: the same choices as a pie.')


def draw_edit_menu(lay, context):
    """Right-click > PS1 Tools in mesh Edit Mode."""
    lay.operator('ps1.smart_build', text='Smart Build...', icon='SHADERFX')
    lay.operator('ps1.find_tool', text='Find a Tool...', icon='VIEWZOOM')
    lay.separator()
    lay.operator('ps1.workshop_shape', text='Rock Selected Vertices...', icon='SCULPTMODE_HLT').kind = 'ROCK'
    lay.operator('ps1.workshop_shape', text='Relax Selected Vertices...').kind = 'RELAX'
    lay.separator()
    lay.operator_menu_enum('ps1.selected_surface', 'role', text='Set Selected Surface', icon='MATERIAL')
    lay.operator_menu_enum('ps1.workshop_select', 'kind', text='Find / Select', icon='RESTRICT_SELECT_OFF')
    lay.operator('ps1.workshop_check', icon='VIEWZOOM')
    lay.operator('ps1.check_level_mesh', text='Check Level Mesh...', icon='CHECKMARK')
    lay.operator('ps1.visual_audit', text='Review Face Proportions...', icon='FACESEL')
    lay.operator_menu_enum('ps1.select_cave_surface', 'part', text='Select Cave Surface')
    lay.operator('ps1.check_route_clearance')
    lay.operator('ps1.spyro_reach', text='Spyro Reach...', icon='FORCE_HARMONIC')
    lay.operator('ps1.play_test', text='Play Test Spyro', icon='PLAY')
    lay.separator()
    lay.menu('PS1_MT_edit_build_edges', icon='EDGESEL')
    lay.menu('PS1_MT_edit_build_faces', icon='FACESEL')
    lay.menu('PS1_MT_edit_vertices', icon='VERTEXSEL')
    lay.menu('PS1_MT_edit_repair', icon='MESH_GRID')
    lay.menu('PS1_MT_add_at_selection', icon='PACKAGE')


def draw_level_check(lay, ob):
    """The last Check Level Mesh report on this object, with a Select button for each problem found."""
    if ob is None or not ob.get('ps1_level_check'):
        return
    try:
        data = json.loads(ob['ps1_level_check'])
    except (ValueError, TypeError):
        return
    if not isinstance(data, dict):
        return
    try:
        distance = float(data.get('distance', 0.02))
    except (TypeError, ValueError, OverflowError):
        distance = 0.02
    if not math.isfinite(distance) or not 0.0001 <= distance <= 1:
        distance = 0.02
    box = lay.box()
    where = 'evaluated mesh (with modifiers)' if data.get('evaluated') else 'base mesh'
    box.label(text=f"Level check: {data.get('faces', 0)} faces, {where}", icon='CHECKMARK')
    problems = [(key, label, find, data.get(key)) for key, label, find in LEVEL_CHECKS if data.get(key)]
    if not problems:
        note = ' (hidden faces not checked)' if data.get('hidden') is None else ''
        box.label(text='Clean, the way the levels are built' + note, icon='CHECKMARK')
    for key, label, find, count in problems:
        row = box.row(align=True)
        row.label(text=f'{label}: {count}', icon='ERROR')
        if not data.get('evaluated'):
            op = row.operator('ps1.workshop_select', text='', icon='RESTRICT_SELECT_OFF')
            op.kind = find
            op.distance = distance
    if problems and data.get('evaluated'):
        box.label(text='Apply or convert the piece to select them.', icon='INFO')
    if data.get('open_edges'):
        box.label(text=f"Open edges: {data['open_edges']} (check the boundary)")
    if data.get('ledges'):
        box.label(text=f"Zero-thickness ledges: {data['ledges']} (fine: how the levels weld a ledge into a cliff)")


class PS1_PT_mesh_workshop(bpy.types.Panel):
    bl_label = 'Mesh Workshop'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'PS1 Tools'
    bl_parent_id = 'PS1_PT_main'
    bl_order = 2
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        lay = self.layout
        ob = context.active_object
        if not mesh_poll(context):
            lay.label(text='Select a mesh to inspect or edit.')
            return
        if context.mode == 'EDIT_MESH' and len(context.objects_in_mode) != 1:
            lay.label(text='Edit one mesh at a time here.', icon='INFO')
            return
        if context.mode == 'OBJECT':
            lay.operator('ps1.workshop_copy', icon='DUPLICATE')
            from . import wall_bays
            if wall_bays.has_source(ob):
                lay.operator('ps1.wall_bays', text='New Wall Variation...', icon='MOD_BUILD')
                lay.operator('ps1.edit_wall_border', icon='EDITMODE_HLT')
            copy = identity.is_copy(ob, 'ps1_workshop_id')     # once per redraw: it scans every object
            if copy:
                lay.label(text='Duplicate: its own mesh, no saved versions', icon='DUPLICATE')
            row = lay.row(align=True)
            left = row.row(align=True)
            left.enabled = linked_version(ob, False, copy) is not None
            left.operator('ps1.workshop_version', text='View Previous').next = False
            right = row.row(align=True)
            right.enabled = linked_version(ob, True, copy) is not None
            right.operator('ps1.workshop_version', text='View Newer').next = True
            lay.operator('object.editmode_toggle', text='Edit Mesh', icon='EDITMODE_HLT')
            lay.operator('ps1.workshop_check', icon='VIEWZOOM')
            lay.operator('ps1.check_level_mesh', icon='CHECKMARK')
            lay.operator('ps1.play_test', icon='PLAY')
            from . import play_test
            play_test.draw_model_status(lay.box(), context)
            lay.operator_menu_enum('ps1.workshop_select', 'kind', text='Find / Select...', icon='RESTRICT_SELECT_OFF')
            draw_level_check(lay, ob)
        try:
            data = json.loads(ob.get('ps1_workshop_report', '{}'))
        except (ValueError, TypeError):
            data = {}
        if isinstance(data, dict) and {'quads', 'triangles', 'ngons', 'long_faces', 'open_edges', 'shared_edges'} <= data.keys():
            box = lay.box()
            box.label(text='Last check: base mesh, visible elements')
            box.label(text=f"Quads {data['quads']} | Tris {data['triangles']} | N-gons {data['ngons']}")
            if 'triangulated' in data:
                box.label(text=f"After triangulation: {data['triangulated']} triangles")
            box.label(text=f"Long faces {data['long_faces']} | Open edges {data['open_edges']}")
            box.label(text=f"Edges shared by 3+ faces: {data['shared_edges']}")
            box.label(text='Run again after edits or hiding faces.')
        if context.mode == 'EDIT_MESH':
            # the Edit Mode Workshop panel (open, above) and right-click > PS1 Tools hold the tools;
            # showing them here too put the same buttons on screen twice
            lay.label(text='Edit tools: Edit Mode Workshop panel,', icon='INFO')
            lay.label(text='or right-click > PS1 Tools.')
        else:
            lay.label(text='Tab: edit vertices, edges and faces.')


CLASSES = (PS1_OT_workshop_check, PS1_OT_check_level_mesh, PS1_OT_workshop_select, PS1_OT_workshop_shape,
           PS1_OT_workshop_copy, PS1_OT_workshop_version,
           PS1_PT_mesh_workshop)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Object.ps1_workshop_previous = PointerProperty(type=bpy.types.Object)
    bpy.types.Object.ps1_workshop_next = PointerProperty(type=bpy.types.Object)
    for handlers, fn in ((bpy.app.handlers.undo_post, _on_undo), (bpy.app.handlers.redo_post, _on_redo)):
        if fn not in handlers:
            handlers.append(fn)


def unregister():
    for handlers, fn in ((bpy.app.handlers.undo_post, _on_undo), (bpy.app.handlers.redo_post, _on_redo)):
        if fn in handlers:
            handlers.remove(fn)
    for prop in ('ps1_workshop_next', 'ps1_workshop_previous'):
        if hasattr(bpy.types.Object, prop):
            delattr(bpy.types.Object, prop)
    for cls in reversed(CLASSES):
        if 'bl_rna' in cls.__dict__:
            bpy.utils.unregister_class(cls)
