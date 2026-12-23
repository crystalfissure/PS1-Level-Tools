# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared helpers for the mesh Edit Mode builders (edit_edges, edit_faces, edit_repair).

These tools add to the mesh being edited instead of making new objects. Everything they create
shares vertices with what was selected, takes the PS1 surface role, Tint and tile UVs of the
surface it extends, and is recorded in the object's Mesh Workshop edit history.

Measurements are made in world space (tiles), so a rotated or scaled object still gets walls and
rows in the sizes shown on the buttons.
"""
import json
import math

import bmesh
import bpy
from mathutils import Vector

from . import contract
from .package import core
from .geometry import signed_area, cross2 as _cross2

UP = Vector((0.0, 0.0, 1.0))
BANDS = ['surface', 'crest', 'face', 'foot']        # same order as ground.py's ps1_band values
_transactions = []


def track_created(data):
    """Register a helper datablock owned by the running edit for failure cleanup."""
    if _transactions:
        _transactions[-1].append(data)
    return data


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------

def _just_ran(context, cls):
    """True when `cls` is the last operator Blender registered: the one Adjust Last (F9) would redo."""
    done = context.window_manager.operators
    category, _dot, name = getattr(cls, 'bl_idname', '').partition('.')
    return bool(len(done) and name and done[-1].bl_idname == f'{category.upper()}_OT_{name}')


def edit_poll(context, cls=None):
    """True with one editable mesh in Edit Mode. Given the operator class (from its poll), a False also tells Blender
    why, so the greyed-out button's tooltip says what to do.

    A builder that starts a live piece leaves Edit Mode for Object Mode. Blender checks the poll again, in the state
    the build left, before it undoes the build and runs it with the new Adjust Last (F9) settings, and refuses silently
    when the poll fails: so such a builder passes here too while it is the operator that just ran. Only one whose
    `execute` is wrapped in `edit_only` (which refuses a run that does not start in Edit Mode): a builder that stays in
    Edit Mode never needs to, and passed after a script had left Edit Mode, then failed with a Python error."""
    if (cls is not None and context.mode == 'OBJECT' and getattr(getattr(cls, 'execute', None), 'ps1_edit_only', False)
            and _just_ran(context, cls)):
        return True
    ob = context.active_object
    why = None
    if ob is None or ob.type != 'MESH':
        why = 'Select a mesh object and press Tab for Edit Mode'
    elif ob.data.library is not None:
        why = 'This mesh is linked from another file; make it local (Object > Relations > Make Local) to edit it'
    elif context.mode != 'EDIT_MESH':
        why = 'Works in Edit Mode: press Tab with the mesh selected'
    elif len(context.objects_in_mode) != 1:
        why = 'Works on one mesh at a time: Tab out, select only this mesh, then Tab back into Edit Mode'
    if why is not None and hasattr(cls, 'poll_message_set'):     # operators have it; panels and menus do not
        cls.poll_message_set(why)
    return why is None


def edit_only(execute=None, *, why='Works in Edit Mode: press Tab with the mesh selected'):
    """Decorate the `execute` of a builder that leaves Edit Mode (its poll is `edit_poll`): a run that does not start
    in Edit Mode is refused with `why`. The poll also passes once, right after such a build, so Adjust Last can redo
    it. `@edit_only` or `@edit_only(why='...')`."""
    import functools

    def wrap(execute):
        @functools.wraps(execute)
        def run(self, context):
            if context.mode != 'EDIT_MESH':
                self.report({'WARNING'}, why)
                return {'CANCELLED'}
            return execute(self, context)
        run.ps1_edit_only = True
        return run
    return wrap if execute is None else wrap(execute)


def begin(context):
    """(object, bmesh) for the one mesh in Edit Mode.

    The view layer is brought up to date first. When F9 (Adjust Last Operation) runs a builder again, Blender has just
    undone its last run and has not evaluated the scene since, so `matrix_world` still reads as if the object had no
    parent: on a ported level (its mesh parented to an empty scaled 0.016, 0.016, 0.008) a new Height of 3 tiles was
    built 0.024 high, and every builder working in world units (tiles) went wrong the same way."""
    ob = context.edit_object or context.active_object
    key = ob.data.as_pointer() if ob is not None and ob.data is not None else None
    if key in _FRESH:
        # a guarded build's own start (guarded did all this a moment ago, and nothing has changed the mesh since)
        _FRESH.discard(key)
        return ob, bmesh.from_edit_mesh(ob.data)
    try:
        context.view_layer.update()
    except (RuntimeError, AttributeError):                   # no view layer to update (a bare test context)
        pass
    bm = bmesh.from_edit_mesh(ob.data)
    refresh_bmesh(bm)
    return ob, bm


# meshes a guarded build has just brought up to date (begin), for the builder's own start to take as they are
_FRESH = set()
# meshes whose build has written them back (finish): normals and indices are up to date for the result check
_FINISHED = set()


def refresh_bmesh(bm, index_update=True, normal_update=True):
    """Synchronize tables, indices and normals after intermediate topology edits."""
    for seq in (bm.verts, bm.edges, bm.faces):
        seq.ensure_lookup_table()
        if index_update:
            seq.index_update()
    if normal_update:
        bm.normal_update()
    return bm


# For the sweeps (tools/sweep_edit_builders.py, sweep_edit_chains.py with PS1_GUARD_VERIFY=1): audit the whole mesh
# as well and record any build whose region count differs from it.
VERIFY_GUARD = False
# For tests and sweeps that build again from a mesh put back as it was, as F9 does: treat every build as one
ASSUME_SAME_START = False
GUARD_MISMATCHES = []
GUARD_HOW = {}

GEOMETRY_CHECKS = ('hidden', 'crossing', 'tees', 'over_shared_edges', 'inconsistent_edges', 'ngons', 'degenerate')
FAULT_WORDS = {'hidden': 'faces hidden inside or lying on others', 'crossing': 'faces passing through others',
               'tees': 'a vertex on an edge it is not part of (a T-junction)',
               'over_shared_edges': 'an edge shared by three faces',
               'inconsistent_edges': 'neighbours facing opposite ways', 'ngons': 'faces with more than four corners',
               'degenerate': 'faces with no area'}


# Check Level Mesh's faults counted in plain words (one, many), for reports: '2 T-junctions, 1 edge shared by three faces'
FAULT_COUNT_WORDS = {'tees': ('T-junction', 'T-junctions'), 'hidden': ('hidden face', 'hidden faces'),
                     'crossing': ('face through another', 'faces through others'),
                     'over_shared_edges': ('edge shared by three faces', 'edges shared by three faces'),
                     'inconsistent_edges': ('neighbour facing the other way', 'neighbours facing opposite ways'),
                     'ngons': ('face with more than four corners', 'faces with more than four corners'),
                     'degenerate': ('face of no area', 'faces of no area'),
                     'straight_corners': ('quad with a straight corner', 'quads with a straight corner')}


def fault_counts(found, keys=None):
    """The faults in an audit result `found` (counts by key), counted in words: 'a, b and c', '' when none."""
    from . import mesh_audit
    said = []
    for k in (keys or mesh_audit.PROBLEM_KEYS):
        n = found.get(k, 0) if hasattr(found, 'get') else 0
        if n:
            one, many = FAULT_COUNT_WORDS.get(k, (k.replace('_', ' '), k.replace('_', ' ')))
            said.append(f'{n} {one if n == 1 else many}')
    return said[0] if len(said) == 1 else ', '.join(said[:-1]) + ' and ' + said[-1] if said else ''


def fault_words(keys):
    """Check Level Mesh's faults in plain words, for a builder's refusal: 'a, b and c'."""
    words = [FAULT_WORDS.get(k, k) for k in keys]
    return words[0] if len(words) == 1 else ', '.join(words[:-1]) + ' and ' + words[-1]


# for builders that may stand a wall on an edge with faces on both sides already
WALL_CHECKS = tuple(k for k in GEOMETRY_CHECKS if k != 'over_shared_edges')


def upright(edge, matrix, limit=0.2):
    """True when an edge stands upright in the world: its length in plan is under `limit` of its length (within
    about 11 degrees of vertical). A wall's side, an opening's jamb."""
    d = matrix @ edge.verts[1].co - matrix @ edge.verts[0].co
    return d.length > 1e-9 and d.xy.length < limit * d.length


def upright_edges(bm, matrix, what='A wall'):
    """The selected edges that stand upright, for a builder to leave out of its chains (selected_chains'
    `leave_out`): such an edge has no width to grow a wall from (it made a face with no area lying along the
    edge) and no direction in plan to lead a flat strip out along. Selecting a rim loop round a doorway or the open side of a wall picks them up.
    Refuses when no other edge is selected."""
    chosen = selected(bm, 'edges')
    standing = {e for e in chosen if upright(e, matrix)}
    if standing and len(standing) == len(chosen):
        raise Refuse(f'The selected edges stand upright (the side of a wall, or the side of an opening). {what} '
                     'builds from level or sloping edges: select the top or the foot instead')
    return standing


class Refuse(Exception):
    """A reason a builder cannot run on this mesh, reported as a warning (the mesh is left alone)."""


def remove_loose(bm, edges, verts=(), keep_edge=None, keep=(), steady=True):
    """Remove what a face deletion left with nothing attached: first the edges (of `edges`) with no
    face, then the vertices (of `verts`) with no edge. `keep_edge(edge)` protects an edge and `keep`
    protects vertices; anything already removed is skipped. `steady` (the default): remove them in order of position,
    the same every run. Callers often pass sets, whose order follows memory addresses: removed in that order, the freed
    slots were reused differently each run, so the same selection built the same shape with its edges stored in
    another order (Add Roof, Grow Hill, Cut Opening; a seeded chain then picked other edges on the next step)."""
    gone = [e for e in edges if e.is_valid and not e.link_faces and not (keep_edge and keep_edge(e))]
    if steady:
        # by position, not in the order given (often a set: memory order): what is freed first is reused last, so
        # the order decides where the next new elements go, their indices, and where a boundary loop starts
        gone.sort(key=lambda e: sorted(tuple(v.co) for v in e.verts))
    for e in gone:
        bm.edges.remove(e)
    gone = [v for v in verts if v.is_valid and not v.link_edges and v not in keep]
    if steady:
        gone.sort(key=lambda v: tuple(v.co))
    for v in gone:
        bm.verts.remove(v)


def is_singular(matrix):
    """True when a transform has no inverse: the object is scaled to zero on some axis."""
    return abs(matrix.to_3x3().determinant()) < 1e-12


def singular_message(before):
    return ('The object has a zero scale axis. Give it a non-zero Scale (Object Mode, N panel > Item) '
            'before ' + before)


def require_invertible(ob, before='using this tool'):
    """Refuse when the object's scale is zero on an axis (there is no way back to local space)."""
    if is_singular(ob.matrix_world):
        raise Refuse(singular_message(before))


UNDO_TEXT = '.ps1 undo'


def keep_undo_in_step():
    """Kept as a no-op for scripts that call it. Builds used to add and remove a text block here so Blender would
    write a full ("memfile") undo step with every build, taking the builder record back on Ctrl+Z; but a full step
    makes every undo, and every F9 change, rebuild the whole file and re-evaluate every live piece in it (100 ms a
    change with three pieces, far more in a real level). The record now follows the mesh by itself
    (mesh_workshop.sync_records, on undo and redo)."""


# ---------------------------------------------------------------------------
# A scratch mesh outside bpy.data for bulk reads
#
# bm.to_mesh() and foreach_get read a mesh in a few calls, but a mesh made with bpy.data.meshes.new() is a datablock:
# adding or removing one makes Blender write a full undo step for the edit, and undoing that step (which every F9
# change does) rebuilds the whole file and re-evaluates every live piece. Object.to_mesh() gives a mesh outside
# bpy.data instead; one is made per build and reused for every read in it.

_SCRATCH = {'depth': 0, 'owner': None, 'mesh': None}


def _scratch_owner():
    """The object whose to_mesh() lends the scratch mesh: the mesh object with the fewest faces (its data is copied
    once when the scratch is made), not one in Edit Mode if another will do."""
    best = None
    for o in bpy.data.objects:
        if o.type != 'MESH' or o.data is None:
            continue
        key = (o.mode == 'EDIT', len(o.data.polygons))
        if best is None or key < best[0]:
            best = (key, o)
    return best[1] if best else None


class scratch_mesh:
    """`with scratch_mesh() as me:` a Mesh outside bpy.data to bm.to_mesh() into and read in bulk. Nested uses share
    one mesh: read what you need from it before calling anything else that may use it."""

    def __enter__(self):
        S = _SCRATCH
        if S['depth'] and S['mesh'] is not None:
            S['depth'] += 1
            return S['mesh']
        owner, me = _scratch_owner(), None
        if owner is not None:
            try:
                me = owner.to_mesh()
            except RuntimeError:
                me = None
        self._own = me is None
        if me is None:                       # nothing to borrow from: a datablock as before (a full undo step)
            me = bpy.data.meshes.new('~ps1 scratch')
        S.update(depth=1, owner=None if self._own else owner, mesh=me, own=self._own)
        return me

    def __exit__(self, *exc):
        S = _SCRATCH
        S['depth'] -= 1
        if S['depth'] <= 0:
            me, owner, own = S['mesh'], S['owner'], S.get('own')
            S.update(depth=0, owner=None, mesh=None)
            try:
                if own:
                    bpy.data.meshes.remove(me)
                elif owner is not None:
                    owner.to_mesh_clear()
            except (ReferenceError, RuntimeError):
                pass
        return False


def guarded(execute):
    """Run an Edit Mode builder so it never leaves a half-made edit behind: the mesh is copied
    first and put back if the tool cancels or fails (an operator's Cancel does not undo bmesh
    changes already made)."""
    import functools
    import traceback

    @functools.wraps(execute)
    def _run(self, context):
        ob, bm = begin(context)
        # where the build starts from: F9 builds again from it, and the record replaces its entry (record_edit)
        self._ps1_from = (len(bm.verts), len(bm.edges), len(bm.faces))
        # F9 (Adjust Last Operation) builds from the mesh Blender's undo put back, the same every time; so does a
        # held retry (held_retries) from the mesh the refused try put back: the result check need not read it again
        options = getattr(self, 'options', None)
        same_start = bool(getattr(self, '_ps1_same_start', False) or getattr(options, 'is_repeat', False)
                          or ASSUME_SAME_START)
        # Builders with complex generated outlines can meet untouched terrain away from
        # the selected patch. Check the finished mesh before committing those edits.
        check_geometry = getattr(self, 'check_generated_geometry', False)
        if callable(check_geometry):
            check_geometry = check_geometry()
        from . import guard_region, mesh_workshop
        if not same_start:
            guard_region.new_session()      # what the result check keeps is spot-checked only within one run of builds
        # the snapshot to put back: on F9 the copy the result check kept from the first build (copying a big level
        # was a good part of each F9 change), else a copy made now
        lender, snap = mesh_workshop.kept_start(context, ob, bm) if same_start and check_geometry else (None, None)
        own_snap = snap is None
        if own_snap:
            snap = bm.copy()
        self._ps1_snap = snap               # the mesh as the build found it, for a builder's own check (Cap Openings)
        mesh_key = ob.data.as_pointer()
        _FRESH.add(mesh_key)
        _FINISHED.discard(mesh_key)
        # the faces the mesh has now, so finish can put the builder's new ones on a tile (outermost builder only)
        key = ob.data.as_pointer()
        own_record = key not in _BEFORE
        if own_record:
            _BEFORE[key] = (set(bm.faces), [])
        if check_geometry:
            # True checks everything; a builder may name the checks instead (a wall grown from an edge inside a
            # floor shares that edge with the floor either side, on purpose: it leaves 'over_shared_edges' out)
            checks = tuple(check_geometry) if isinstance(check_geometry, (tuple, list, set, frozenset)) else GEOMETRY_CHECKS
        mesh = ob.data
        materials_snapshot = list(mesh.materials)
        mesh_users = (ob,) if mesh.users == 1 else (
            obj for obj in bpy.data.objects if obj.type == 'MESH' and obj.data == mesh)
        object_materials = [(obj, index, slot.material) for obj in mesh_users
                            for index, slot in enumerate(obj.material_slots) if slot.link == 'OBJECT']
        group_count = len(ob.vertex_groups)
        group_active = ob.vertex_groups.active_index
        materials_before = set(bpy.data.materials)
        keys = ('ps1_surface_roles', 'ps1_workshop_edits', 'ps1_workshop_report', 'ps1_carry_on', 'ps1_workshop_marks',
                'ps1_workshop_undone')
        props = {key: ob[key] for key in keys if key in ob}
        select_mode = tuple(context.tool_settings.mesh_select_mode)
        bm_mode = set(bm.select_mode)
        history = [(type(e).__name__, e.index) for e in bm.select_history]
        active_face = bm.faces.active.index if bm.faces.active else None
        created = []
        _transactions.append(created)
        succeeded = False

        def say(message, faults=None):
            # a builder that tries again with a held setting (held_retries: Steps from Faces kept off the walls) asks
            # for the refusal quietly, as `_guard_said`, and reports the one that stands itself
            if getattr(self, '_quiet_guard', False):
                self._guard_said, self._guard_faults = message, faults
            else:
                self.report({'WARNING'}, message)

        def rollback():
            for data in reversed(created):
                try:
                    if isinstance(data, bpy.types.Object):
                        bpy.data.objects.remove(data, do_unlink=True)
                    elif isinstance(data, bpy.types.Mesh) and data.users == 0:
                        bpy.data.meshes.remove(data)
                except ReferenceError:
                    pass
            while len(ob.vertex_groups) > group_count:
                ob.vertex_groups.remove(ob.vertex_groups[-1])
            ob.vertex_groups.active_index = group_active
            if list(mesh.materials) != materials_snapshot:
                mesh.materials.clear()
                for mat in materials_snapshot:
                    mesh.materials.append(mat)
            # Replacing a mesh's slots also clears the overrides on every linked object.
            for obj, index, material in object_materials:
                slot = obj.material_slots[index]
                if slot.link != 'OBJECT' or slot.material != material:
                    slot.link = 'OBJECT'
                    slot.material = material
            for key in keys:
                if key in props:
                    ob[key] = props[key]
                elif key in ob:
                    del ob[key]
            restore(ob, snap)
            current = bmesh.from_edit_mesh(ob.data)
            current.select_mode = bm_mode
            context.tool_settings.mesh_select_mode = select_mode
            seqs = {'BMVert': current.verts, 'BMEdge': current.edges, 'BMFace': current.faces}
            for seq in seqs.values():
                seq.ensure_lookup_table()
            current.select_history.clear()
            for kind, index in history:
                if kind in seqs and 0 <= index < len(seqs[kind]):
                    current.select_history.add(seqs[kind][index])
            if active_face is not None and active_face < len(current.faces):
                current.faces.active = current.faces[active_face]
            for mat in list(bpy.data.materials):
                if mat not in materials_before and mat.users == 0 and (
                        mat.get('ps1_role_material') is not None or mat.name == 'PS1 Unassigned'):
                    bpy.data.materials.remove(mat)
        try:
            try:
                result = execute(self, context)
            except Refuse as exc:
                rollback()
                say(str(exc))
                return {'CANCELLED'}
            except Exception as exc:          # report, restore, and keep Blender's undo history clean
                traceback.print_exc()
                rollback()
                self.report({'ERROR'}, f"{self.bl_label} failed and the mesh was left as it was: {exc}")
                return {'CANCELLED'}
            if 'CANCELLED' in result:
                rollback()
            else:
                if check_geometry:
                    # finish wrote the result back with its normals; a builder that did not needs them worked out
                    refresh_bmesh(bm, normal_update=mesh_key not in _FINISHED or VERIFY_GUARD)
                    before_geometry, after_geometry, how = mesh_workshop.level_change(context, ob, snap, bm, checks,
                                                                                      same_start=same_start)
                    added = [key for key in checks if after_geometry[key] > before_geometry[key]]
                    if VERIFY_GUARD and how == 'region':
                        b = mesh_workshop.level_audit(context, ob, snap, hidden=True)
                        a = mesh_workshop.level_audit(context, ob, bm, hidden=True)
                        whole = {key: (a[key] or 0) - (b[key] or 0) for key in checks}
                        region = {key: after_geometry[key] - before_geometry[key] for key in checks}
                        if whole != region:
                            GUARD_MISMATCHES.append((getattr(self, 'bl_idname', '?'), whole, region))
                            print('GUARD MISMATCH', getattr(self, 'bl_idname', '?'), 'whole', whole, 'region', region)
                    GUARD_HOW[how] = GUARD_HOW.get(how, 0) + 1
                    if added:
                        rollback()
                        hint = getattr(self, 'geometry_fault_hint', None) or (
                            'Change the selection or the settings and try again')
                        # a builder growing out from an open edge into the level across a gap: stitch the two
                        # edges instead (edit_transition), or say that Stitch Edges would
                        reach = getattr(self, 'blocked_reach', None)
                        reach = reach() if callable(reach) else reach
                        if reach and own_record:
                            from . import edit_transition
                            # the mesh was put back: the faces it has now are the ones a stitch must not retile
                            _BEFORE[key] = (set(bmesh.from_edit_mesh(ob.data).faces), [])
                            try:
                                done, found, gap = edit_transition.instead(self, context, ob, reach)
                            except Exception:          # the offer is a convenience: the refusal stands without it
                                traceback.print_exc()
                                done, found, gap = 0, -1, None
                            if done:
                                succeeded = True
                                self.report({'WARNING'}, f"{self.bl_label} would have run into the level "
                                                      f"{gap:.2g} {'tile' if gap <= 1 else 'tiles'} away, so the "
                                                      f"{'two open edges were' if done == 1 else f'open edges were ({done} pairs)'} "
                                                      f"stitched together instead (Stitch When Blocked, F9; Ctrl+Z "
                                                      f"takes it back)")
                                return {'FINISHED'}
                            if found:
                                rollback()             # Stitch Edges was tried or failed: the selection as it was
                            if found > 0 and not getattr(self, 'stitch_when_blocked', False):
                                hint = (f"An open edge {gap:.2g} {'tile' if gap <= 1 else 'tiles'} away faces the "
                                        f"selected one: Stitch Edges joins the two (or turn on Stitch When Blocked)")
                            elif found > 0:
                                hint = (f"An open edge {gap:.2g} {'tile' if gap <= 1 else 'tiles'} away faces the "
                                        f"selected one, but a stitch between them would leave a fault too. "
                                        f"Shorten the distance, or select shorter runs and use Stitch Edges")
                        say(f"Not built: it would leave {fault_words(added)}. {hint} (the mesh is as it was)", added)
                        return {'CANCELLED'}
                succeeded = True
                # what the build says it made, said only now that it stands: a builder reporting it from inside
                # the build left a success in the Info log above the refusal when the result check put the mesh back.
                # held_retries says it for the build that stood (its tries are quiet)
                said = getattr(self, '_said', None)
                if said and not getattr(self, '_quiet_guard', False):
                    self._said = None
                    self.report(*said)
            return result
        finally:
            self._ps1_snap = None
            _transactions.pop()
            if succeeded and _transactions:
                _transactions[-1].extend(created)
            if not own_snap:
                guard_region.give_back(lender, snap)
            elif not guard_region.adopt(snap):
                snap.free()
            _FRESH.discard(mesh_key)
            _FINISHED.discard(mesh_key)
            if own_record:
                _BEFORE.pop(key, None)
    @functools.wraps(execute)
    def run(self, context):
        # one scratch mesh for every bulk read in the build: a datablock would make a full undo step (scratch_mesh)
        with scratch_mesh():
            return _run(self, context)

    return run


def held_retries(op, context, build, tries, retry_refusals=False, **start):
    """Run a `guarded` build, and while it is refused for a fault it would leave, build again with the next held
    setting: `tries` is a list of {attribute: value} set on `op` before each retry, `start` the attributes for the
    first build. The guard's refusals are kept quiet (`_quiet_guard`) and the one that stands is reported here: the
    first build's reason when no retry built (a held setting that did not help says nothing of its own), or nothing
    when a build stood. The build that stood says what it built by leaving (kind, message) in `op._said`; only that
    one is reported. A retry stops at a refusal that is not a fault (a held setting with nothing to hold), unless
    `retry_refusals`: then any refusal tries the next held setting (an Edge Wobble that leaves a ledge no room)."""
    op._quiet_guard, op._guard_said, op._guard_faults, op._said = True, None, None, None
    op._ps1_same_start = False
    for name, value in start.items():
        setattr(op, name, value)
    try:
        result = build(context)
        first, retried = op._guard_said, False
        for held in tries:
            if 'CANCELLED' not in result or not (op._guard_faults or retry_refusals and op._guard_said):
                break
            for name, value in held.items():
                setattr(op, name, value)
            op._guard_said, op._guard_faults, retried = None, None, True
            op._ps1_same_start = True       # the refused build put the mesh back as it found it
            result = build(context)
        if retried and 'CANCELLED' in result:
            # the first reason stands; when the held tries were refused for something else (a smaller extrusion
            # that would leave a T-junction), say so, or "up to ... fits here" reads as a promise
            last = op._guard_said
            if first and last and last != first and last.startswith('Not built: it would '):
                why = last[len('Not built: it would '):].split('. ')[0]
                first = f"{first.rstrip().rstrip('.')}. Held smaller, it would still {why}"
            op._guard_said = first
    finally:
        op._quiet_guard = False
        op._ps1_same_start = False
    if 'CANCELLED' in result and op._guard_said:
        op.report({'WARNING'}, op._guard_said)
    elif 'FINISHED' in result and op._said:
        op.report(*op._said)
    return result


def restore(ob, snap):
    bm = bmesh.from_edit_mesh(ob.data)
    if ob.data.shape_keys is not None and (len(bm.verts), len(bm.edges), len(bm.faces)) == (
            len(snap.verts), len(snap.edges), len(snap.faces)):
        # Going through a temporary Mesh drops BMesh shape-key layer identities.
        # Keyed builders refuse topology edits; restore their data in place so a
        # refusal cannot overwrite Basis or another key with the active pose.
        shape_layers = [(bm.verts.layers.shape.get(name), snap.verts.layers.shape.get(name))
                        for name in snap.verts.layers.shape.keys()]
        for dest, source in zip(bm.verts, snap.verts):
            dest.co = source.co
            dest.select, dest.hide = source.select, source.hide
            for dl, sl in shape_layers:
                if dl is not None:
                    dest[dl] = source[sl]
        for dest, source in zip(bm.edges, snap.edges):
            dest.select, dest.hide = source.select, source.hide
            dest.seam, dest.smooth = source.seam, source.smooth
        for dest, source in zip(bm.faces, snap.faces):
            dest.select, dest.hide = source.select, source.hide
            dest.material_index, dest.smooth = source.material_index, source.smooth
        bm.normal_update()
        bmesh.update_edit_mesh(ob.data, loop_triangles=True, destructive=False)
        return
    with scratch_mesh() as tmp:
        snap.to_mesh(tmp)
        bm.clear()
        bm.from_mesh(tmp)
    bmesh.update_edit_mesh(ob.data, loop_triangles=True, destructive=True)


def start(context, deform=False):
    """(object, bmesh, Paint, tile) with every layer the builders write already present.
    Call this before holding any element: adding layers invalidates held faces (or vertices)."""
    ob, bm = begin(context)
    require_invertible(ob, 'building on it')
    if ob.data.shape_keys is not None:
        raise Refuse('This mesh has shape keys: new vertices would sit at the origin in every other key. '
                     'Apply or remove the shape keys first (Object Data > Shape Keys)')
    if deform:
        bm.verts.layers.deform.verify()
    ensure_appearance_layers(context, ob, bm)
    t = tile_of(context, ob)
    paint = Paint(context, ob, bm, t)
    record = _BEFORE.get(ob.data.as_pointer())
    if record is not None:
        record[1].append(paint)
    return ob, bm, paint, t


# per mesh, while a guarded builder runs: (the faces it had before, the Paints that made faces), so finish can tell
# the new faces (see finish)
_BEFORE = {}


def new_faces(ob, bm):
    """The faces a guarded builder has made on `ob` since it started (as finish tells them), or None outside one."""
    before = _BEFORE.get(ob.data.as_pointer())
    if before is None:
        return None
    old, paints = before
    new = [f for f in bm.faces if f not in old]
    new += [f for p in paints for f in p.faces if f.is_valid]
    return set(new)


def in_mesh_order(bm, elements, seq=None):
    """`elements` (faces, edges or vertices of `bm`, valid ones only, each once) in the mesh's own order, the order
    a BMesh operator walks them in."""
    items = list(dict.fromkeys(e for e in elements if e.is_valid))
    if items:
        (seq if seq is not None else bm.faces).index_update()
        items.sort(key=lambda e: e.index)
    return items


def kill_faces(bm, faces):
    """Remove `faces` and nothing else, as bmesh.ops.delete(context='FACES_ONLY') does: that operator kills each one
    in mesh order (BM_face_kill), but walks every face, edge and vertex of the mesh to do it, so on a 40,000-face
    level each call cost about 8 ms however few faces went. Same order, so the same memory is freed in the same
    order and what is built next lands where it did."""
    for f in in_mesh_order(bm, faces):
        bm.faces.remove(f)


def bisect_would_cut(bm, faces, plane_co, plane_no, dist):
    """False when bmesh.ops.bisect_plane on these faces (their edges and vertices as `geom`) certainly changes
    nothing: no vertex of theirs lies beyond `dist` on one side of the plane while another lies beyond it on the
    other (Blender splits an edge only between the two sides, and a face only when it has corners on both sides).
    Measured with a margin for float rounding, so a borderline case still cuts."""
    no = Vector(plane_no)       # as Blender takes it: not normalised, so `dist` is in its units
    w = -no.dot(Vector(plane_co))
    size = no.length
    above = below = False
    for f in faces:
        if not f.is_valid:
            continue
        for v in f.verts:
            d = no.dot(v.co) + w
            # Blender measures in single precision: a few units in the last place of the terms (2.4e-7 of them,
            # doubled), so a corner lying on the plane still counts as on it far from the origin
            slack = 5e-7 * (size * (1.0 + abs(v.co.x) + abs(v.co.y) + abs(v.co.z)) + abs(w))
            above = above or d > dist - slack
            below = below or d < -dist + slack
            if above and below:
                return True
    return False


def faces_in_box(bm, matrix, lo, hi, pad=0.0, ngons=None):
    """The faces of `bm` whose world bounds reach into the box `lo`..`hi` grown by `pad` (and a hair more, for float
    rounding: a superset, so a caller still runs its own exact test), in mesh order. Read in one go, through a
    temporary mesh and foreach_get: a builder editing one corner of a big level compares its new faces with the few
    level faces there, and a Python pass over every face's corners was most of its time (merge_into_walls: Steps
    from Faces on a 42,000-face level full of walls took 1.1 s a run, so dragging a setting in F9 lagged).
    Given a set as `ngons`, the level's faces of more than four corners are added to it from the same read."""
    import numpy as np
    from . import mesh_audit
    if not len(bm.faces):
        return []
    with scratch_mesh() as me:
        bm.to_mesh(me)
        co, starts, idx = mesh_audit.mesh_arrays(me, 'co', 'starts', 'corner_verts')
    m = np.array(matrix, dtype=np.float64)
    co = co.astype(np.float64).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
    slack = pad + 1e-4 * (1.0 + float(np.abs(co).max(initial=0.0)))
    lo = np.array(tuple(lo), dtype=np.float64) - slack
    hi = np.array(tuple(hi), dtype=np.float64) + slack
    # A face's bounds reach into the box on an axis when one of its corners is at or below the box's top there and
    # one at or above its foot: a bit for each of the six per vertex, OR-ed over each face's corners. The same faces
    # as comparing each face's bounds, which took a reduceat of every corner's position, several times as long.
    bits = np.zeros(len(co), dtype=np.uint8)
    for k in range(3):
        bits |= (co[:, k] <= hi[k]).astype(np.uint8) << np.uint8(k)
        bits |= (co[:, k] >= lo[k]).astype(np.uint8) << np.uint8(k + 3)
    near = np.flatnonzero(np.bitwise_or.reduceat(bits[idx], starts) == 63)
    bm.faces.ensure_lookup_table()
    if ngons is not None:
        sizes = np.diff(np.append(starts, len(idx)))
        ngons.update(bm.faces[i] for i in np.flatnonzero(sizes > 4).tolist())
    return [bm.faces[i] for i in near.tolist()]


def ensure_appearance_layers(context, ob, bm):
    """Add a UV map and a neutral Tint layer when the mesh has none, so new faces get tile UVs and
    colour (role and atlas materials multiply by Tint). Existing layers and values are left alone."""
    bm.loops.layers.uv.verify()
    st = context.scene.ps1_settings
    attr = ob.get('ps1_spline_colour_attr', st.colour_attr)
    encoding = ob.get('ps1_spline_encoding', st.encoding)
    if not (bm.loops.layers.float_color.get(attr) or bm.loops.layers.color.get(attr)
            or bm.verts.layers.float_color.get(attr) or bm.verts.layers.color.get(attr)):
        layer = bm.loops.layers.float_color.new(attr)
        neutral = 0.5 if encoding == 'PS1' else 1.0
        for f in bm.faces:
            for loop in f.loops:
                loop[layer] = (neutral, neutral, neutral, 1.0)


def weld_open_tees(bm, verts, matrix, tol):
    """Weld T-junctions among open edges: an open edge at one of `verts` that has another of their open vertices
    lying on it (two walls with their own rows meeting on one corner line, a tower's side against a cliff's courses)
    is split there and the two welded; faces that took corners are then made quads and triangles again
    (quads_from_ngons). Returns how many splits were made."""
    near = [v for v in dict.fromkeys(verts) if v.is_valid and v.is_boundary]
    pts = [(v, matrix @ v.co) for v in near]
    work = list(dict.fromkeys(e for v in near for e in v.link_edges if e.is_boundary))
    split = []
    while work:
        e = work.pop()
        if not e.is_valid:
            continue
        a, b = matrix @ e.verts[0].co, matrix @ e.verts[1].co
        d = b - a
        if d.length < tol:
            continue
        for v, p in pts:
            if v in e.verts or not v.is_valid:
                continue
            fac = (p - a).dot(d) / d.length_squared
            if tol / d.length < fac < 1 - tol / d.length and (a.lerp(b, fac) - p).length <= tol:
                ne, nv = bmesh.utils.edge_split(e, e.verts[0], fac)
                split.append(nv)
                work.extend((e, ne))
                break
    if split:
        bmesh.ops.remove_doubles(bm, verts=[v for v in dict.fromkeys(split + near) if v.is_valid], dist=tol)
        quads_from_ngons(bm, [f for v in split + near if v.is_valid for f in v.link_faces if len(f.verts) > 4])
    return len(split)


def split_pentagon(face, matrix=None, tol=1e-6):
    """A five-cornered face with one corner partway along a side (a weld's or a riser's corner): cut it from that
    corner to one of the two corners across, the one whose triangle is the better shaped (its smallest angle the
    larger, as Blender's Beauty triangulation judges), and on a tie (a rectangular panel) the higher (by world height,
    then x, then y), so a wall panel is a quad down to the floor and a triangle on top. Always the same way:
    triangulating it leaves a tie to Blender, which breaks it in memory order, so it changed from run to run. False
    when the face is not that shape."""
    if not face.is_valid or len(face.verts) != 5:
        return False
    ring = list(face.verts)
    pts = [matrix @ v.co if matrix is not None else v.co.copy() for v in ring]
    straight = []
    for i in range(5):
        a, p, c = pts[i - 1], pts[i], pts[(i + 1) % 5]
        u, w = p - a, c - p
        if u.length > tol and w.length > tol and u.normalized().dot(w.normalized()) > 1 - 1e-6:
            straight.append(i)
    if len(straight) != 1:
        return False
    # flat only: a bent panel's triangles stay apart (quads_from_ngons rejoins flat pairs only), as they always did
    normal = Vector()
    for i in range(5):
        a, c = pts[i], pts[(i + 1) % 5]
        normal += Vector(((a.y - c.y) * (a.z + c.z), (a.z - c.z) * (a.x + c.x), (a.x - c.x) * (a.y + c.y)))
    if normal.length < 1e-12:
        return False
    normal.normalize()
    centre = sum(pts, Vector()) / 5
    size = max((pts[i] - pts[i - 1]).length for i in range(5))
    if max(abs(normal.dot(p - centre)) for p in pts) > 1e-4 * size:
        return False
    j = straight[0]

    def smallest_angle(k):
        tri = [pts[j], pts[(j + 1) % 5], pts[k]] if k == (j + 2) % 5 else [pts[k], pts[(j - 1) % 5], pts[j]]
        angles = []
        for i in range(3):
            u, w = tri[i - 1] - tri[i], tri[(i + 1) % 3] - tri[i]
            angles.append(u.angle(w, 0.0) if u.length > tol and w.length > tol else 0.0)
        return round(min(angles), 4)

    k = max(((j + 2) % 5, (j - 2) % 5),
            key=lambda i: (smallest_angle(i), round(pts[i].z, 6), round(pts[i].x, 6), round(pts[i].y, 6)))
    try:
        bmesh.utils.face_split(face, ring[j], ring[k])
    except ValueError:
        return False
    return True


def quads_from_ngons(bm, ngons):
    """Cut faces that took corners from a weld into triangles and pair those back into quads; a quad left with a
    straight corner (three of its corners on one line, which the PS1 draws as a triangle and a sliver with no area)
    goes back to its two triangles. split_ngons_at is the cheaper cut for a lone extra corner."""
    ngons = [f for f in dict.fromkeys(ngons) if f.is_valid and len(f.verts) > 4 and not split_pentagon(f)]
    if not ngons:
        return
    tris = bmesh.ops.triangulate(bm, faces=ngons, quad_method='BEAUTY', ngon_method='BEAUTY')['faces']
    # Strict on flatness (the cut faces were one flat face), loose on shape: any pair that was one face rejoins.
    join_tris(bm, tris, **JOIN_LIMITS['weld'])


# ---------------------------------------------------------------------------
# Triangles back into quads: the one shared join
# ---------------------------------------------------------------------------

TINT_TOLERANCE = 0.5 / 255          # half a byte step: corners closer than this are the same Tint

# Each caller's flatness / shape limits (degrees). They differ on purpose:
#   weld   - faces cut out of one flat face by a weld (quads_from_ngons): rejoin only flat pairs, any shape
#   fill   - Quad Fill's band and re-split faces: gentle folds allowed, no slivers
#   rows   - Merge Wall Rows' split panels: a little stricter on flatness, looser on shape, and exact Tint
#            (its row lines are kept on any Tint difference, so its panels rejoin the same way)
#   clean  - Clean Mesh's Triangles to Quads (whole objects): Blender's own 40 / 40 defaults
#   user   - the Triangles to Quads action's defaults
JOIN_LIMITS = {
    'weld': {'face_angle': math.radians(1), 'shape_angle': math.radians(179)},
    'fill': {'face_angle': math.radians(40), 'shape_angle': math.radians(70)},
    'rows': {'face_angle': math.radians(30), 'shape_angle': math.radians(80), 'tint_tol': 1e-6},
    'clean': {'face_angle': math.radians(40), 'shape_angle': math.radians(40)},
    'user': {'face_angle': math.radians(30), 'shape_angle': math.radians(80)},
}


class Appearance:
    """What a face looks like beyond its shape: material, surface role and band, per-corner UVs and Tint.
    boundary(edge) says why two faces sharing an edge must stay apart (None when they read as one surface)."""

    def __init__(self, bm, tint_tol=TINT_TOLERANCE, uv_tol=1e-6):
        self.uv = list(bm.loops.layers.uv.values())
        # Point-domain colours belong to both faces at once, so only corner colours can differ across an edge.
        self.colour = list(bm.loops.layers.float_color.values()) + list(bm.loops.layers.color.values())
        self.roles = [layer for name in ('ps1_surface_role', 'ps1_band')
                      if (layer := bm.faces.layers.int.get(name)) is not None]
        self.tint_tol, self.uv_tol = tint_tol, uv_tol

    def same_corner(self, la, lb):
        """'' when two corners (loops) have the same UVs and Tint, else 'uv' or 'tint'."""
        if any((la[layer].uv - lb[layer].uv).length > self.uv_tol for layer in self.uv):
            return 'uv'
        if any(any(abs(x - y) > self.tint_tol for x, y in zip(la[layer], lb[layer])) for layer in self.colour):
            return 'tint'
        return ''

    def boundary(self, edge):
        """None, or why the edge separates two looks: 'open', 'seam', 'sharp', 'material', 'role', 'uv', 'tint'."""
        if len(edge.link_faces) != 2:
            return 'open'
        if edge.seam:
            return 'seam'
        if not edge.smooth:
            return 'sharp'
        a, b = edge.link_faces
        if a.material_index != b.material_index:
            return 'material'
        if any(a[layer] != b[layer] for layer in self.roles):
            return 'role'
        for v in edge.verts:
            la = next(loop for loop in a.loops if loop.vert is v)
            lb = next(loop for loop in b.loops if loop.vert is v)
            why = self.same_corner(la, lb)
            if why:
                return why
        return None


def _straight_corner(face, limit=math.radians(1)):
    return any(abs(loop.calc_angle() - math.pi) < limit for loop in face.loops)


def _stretched(matrix):
    """Whether `matrix` changes angles: scaled more along one axis than another, or sheared (a turn, a mirror and a
    scale alike in every direction keep every angle)."""
    m = matrix.to_3x3()
    g = m.transposed() @ m
    s = (g[0][0] + g[1][1] + g[2][2]) / 3.0
    return any(abs(g[i][j] - (s if i == j else 0.0)) > 1e-6 * s for i in range(3) for j in range(3))


def join_tris(bm, faces, face_angle=math.radians(30), shape_angle=math.radians(80), tint_tol=TINT_TOLERANCE,
              matrix=None):
    """Pair triangles among `faces` into quads, the one way every PS1 tool does it.

    Two triangles join only across an edge both share where they read as one surface: the same material,
    surface role and band, the same UVs and Tint at both shared corners (Tint within `tint_tol`), no seam or
    sharp mark, and within the flatness (`face_angle`) and shape (`shape_angle`) limits. Joining never makes an
    n-gon, never touches an open edge, and never moves a vertex; a quad that would have a straight corner (three
    corners on one line: degenerate, a T-junction in the game) goes back to two triangles.

    Blender's join knows nothing of PS1 roles (and in 4.4 compared float Tint unreliably), so the boundaries are
    marked as temporary seams for the join and the user's own seams are left as they were.

    `matrix`, the object's: flatness and shape are judged as the triangles stand in the world. Blender reads them in
    the mesh's own space, which on a stretched object (a ported level scaled 0.016, 0.016, 0.008) bends and squashes
    them: a 20-degree fold read as 36. The vertices are put back exactly as they were.
    Returns (quads made, triangles left)."""
    tris = [f for f in dict.fromkeys(faces) if f.is_valid and len(f.verts) == 3]
    if not tris:
        return [], []
    if matrix is not None and _stretched(matrix):
        moved = list(dict.fromkeys(v for f in tris for v in f.verts))
        saved = [v.co.copy() for v in moved]
        m3 = matrix.to_3x3()            # angles need no move: far from the origin, a float would lose precision
        for v in moved:
            v.co = m3 @ v.co
        try:
            return join_tris(bm, tris, face_angle, shape_angle, tint_tol)
        finally:
            for v, co in zip(moved, saved):
                v.co = co
            for f in dict.fromkeys(f for v in moved for f in v.link_faces):
                f.normal_update()
    for f in tris:
        f.normal_update()           # join_triangles skips faces whose normal is not set yet
    look = Appearance(bm, tint_tol)
    region = set(tris)
    barriers = [e for e in {e for f in tris for e in f.edges}
                if not e.seam and len(e.link_faces) == 2 and look.boundary(e) is not None]
    for e in barriers:
        e.seam = True
    try:
        out = bmesh.ops.join_triangles(bm, faces=tris, angle_face_threshold=face_angle,
                                       angle_shape_threshold=shape_angle, cmp_seam=True, cmp_sharp=True, cmp_uvs=False,
                                       cmp_vcols=False, cmp_materials=True)
    finally:
        for e in barriers:
            if e.is_valid:
                e.seam = False
    # the quads the join made, as it reports them: a set of the faces from before the join compared a new quad made at
    # a freed triangle's address equal to an old face, so a straight-cornered quad was turned back into triangles in
    # some runs and not others (Steps from Faces' seeded repeat test)
    made = list(dict.fromkeys(f for f in out.get('faces', ()) if f.is_valid and len(f.verts) == 4))
    bent = [f for f in made if _straight_corner(f)]
    if bent:
        back = bmesh.ops.triangulate(bm, faces=bent, quad_method='BEAUTY')['faces']
        region |= set(back)
        made = [f for f in made if f.is_valid]
    left = [f for f in region if f.is_valid and len(f.verts) == 3]
    return made, left


def _render_layers(elements):
    """Comparable BMesh custom data, apart from selection and visibility flags."""
    layers = elements.layers
    return {name: (kind, layer) for kind in ('bool', 'int', 'float', 'string', 'float_vector',
                                             'color', 'float_color', 'uv')
            for name, layer in getattr(layers, kind, {}).items() if not name.startswith(('.select_', '.hide_'))}


def _render_values(element, layers):
    for kind, layer in layers.values():
        value = element[layer]
        if kind == 'uv':
            yield tuple(value.uv)
        elif kind in ('float_vector', 'color', 'float_color'):
            yield tuple(value)
        else:
            yield value


def _oriented_triangle(indices):
    indices = tuple(indices)
    first = indices.index(min(indices))
    return indices[first:] + indices[:first]


def join_tris_preserving_diagonal(ob, bm, faces, face_angle, shape_angle):
    """Pair nearly coplanar triangles with the original shared edge at quad corners 0 and 2.

    Refresh Blender's tessellation on a scratch mesh before accepting the edit. Matching UVs and colours along
    the shared edge is insufficient if Blender later interpolates them across a different diagonal.
    """
    pool = set(faces)
    look = Appearance(bm, tint_tol=0.0, uv_tol=0.0)
    corner_layers, face_layers, edge_layers = map(_render_layers, (bm.loops, bm.faces, bm.edges))
    readable = {'CORNER': set(corner_layers) | {'.corner_vert', '.corner_edge', '.uv_select_vert', '.uv_select_edge'},
                'FACE': set(face_layers) | {'material_index', 'sharp_face', '.select_poly', '.hide_poly', '.uv_select_face'},
                'EDGE': set(edge_layers) | {'.edge_verts', 'sharp_edge', 'uv_seam', '.select_edge', '.hide_edge'}}
    for attr in ob.data.attributes:
        if attr.domain in readable and attr.name not in readable[attr.domain]:
            raise Refuse(f'Keep Render Diagonal cannot compare the {attr.name!r} attribute')

    # A quad has one face normal. Keep shallow folds so changing the polygon layout has little effect on it.
    fold_limit = min(face_angle, math.radians(0.25))
    allowed_corner = min(shape_angle, math.radians(89.0))
    # Every object using this data shares its face order, including objects with their own material slots.
    users = (ob,) if ob.data.users == 1 else (
        obj for obj in bpy.data.objects if obj.type == 'MESH' and obj.data == ob.data
    )
    blended = {i for obj in users for i, slot in enumerate(obj.material_slots)
               if slot.material and slot.material.surface_render_method == 'BLENDED'}
    candidates = []
    for edge in {edge for face in faces for edge in face.edges}:
        if not edge.is_contiguous:
            continue
        first, second = edge.link_loops
        a, b = first.face, second.face
        if (a not in pool or b not in pool or a.smooth != b.smooth or a.material_index in blended
                or look.boundary(edge) is not None
                or tuple(_render_values(a, face_layers)) != tuple(_render_values(b, face_layers))
                or any(any(value) if isinstance(value, tuple) else value for value in _render_values(edge, edge_layers))
                or a.normal.angle(b.normal, math.pi) > fold_limit):
            continue
        ends = ((first, second.link_loop_next), (second, first.link_loop_next))
        if any(tuple(_render_values(x, corner_layers)) != tuple(_render_values(y, corner_layers)) for x, y in ends):
            continue
        # Two steps round this perimeter get back to the other end of the original diagonal.
        loops = (second.link_loop_next, second.link_loop_prev, first.link_loop_next, first.link_loop_prev)
        vertices = tuple(loop.vert for loop in loops)
        if len(set(vertices)) != 4 or any(len(e.link_faces) > 2 for f in (a, b) for e in f.edges):
            continue
        sides = [vertices[(i + 1) % 4].co - v.co for i, v in enumerate(vertices)]
        corners = [sides[i - 1].cross(side).dot(a.normal) for i, side in enumerate(sides)]
        if min(corners) <= 0.0:
            continue
        quality = max(abs(sides[i - 1].angle(side) - math.pi / 2) for i, side in enumerate(sides))
        if quality <= allowed_corner and bm.faces.get(vertices) is None:
            candidates.append((quality, edge.index, edge, a, b, loops))

    # Allocate replacements first so BMesh cannot reuse any input triangle's address for a new quad.
    taken, replacements = set(), []
    for _, _, edge, a, b, loops in sorted(candidates, key=lambda pair: pair[:2]):
        if a in taken or b in taken:
            continue
        vertices = tuple(loop.vert for loop in loops)
        if bm.faces.get(vertices) is not None:
            continue
        out = bm.faces.new(vertices, a)
        out.material_index, out.smooth = a.material_index, a.smooth
        by_vertex = {loop.vert: loop for loop in loops}
        for loop in out.loops:
            loop.copy_from(by_vertex[loop.vert])
        replacements.append((out, edge, a, b))
        taken.update((a, b))
    if not replacements:
        return [], faces

    expected = {out: sorted(_oriented_triangle(v.index for v in f.verts) for f in (a, b))
                for out, _, a, b in replacements}
    for _, edge, a, b in replacements:
        bm.faces.remove(a)
        bm.faces.remove(b)
        bm.edges.remove(edge)
    bm.faces.index_update()
    for_mesh = {face.index: triangles for face, triangles in expected.items()}
    actual = {index: [] for index in for_mesh}
    with scratch_mesh() as me:
        bm.to_mesh(me)
        me.calc_loop_triangles()
        for triangle in me.loop_triangles:
            if triangle.polygon_index in actual:
                actual[triangle.polygon_index].append(_oriented_triangle(triangle.vertices))
    if any(sorted(actual[index]) != triangles for index, triangles in for_mesh.items()):
        raise Refuse('Blender chose a different render diagonal. Try a smaller selection or a flatter patch')
    return list(expected), [face for face in faces if face not in taken]


def why_triangles_stay(bm, tris, tint_tol=TINT_TOLERANCE):
    """{reason: count} for triangles a join left: 'role', 'tint', 'uv', 'material', 'seam' (seams and sharp marks)
    when every triangle beside them differs in that way; 'shape' when a neighbour matches but the pair is too bent,
    too thin, or the odd one out; 'alone' when no triangle shares an edge with it."""
    look = Appearance(bm, tint_tol)
    pool = {f for f in tris if f.is_valid and len(f.verts) == 3}
    out = {}
    order = ('role', 'tint', 'uv', 'material', 'seam')
    for f in pool:
        reasons = []
        for e in f.edges:
            if any(g is not f and g in pool for g in e.link_faces) and len(e.link_faces) == 2:
                why = look.boundary(e)
                reasons.append('seam' if why == 'sharp' else why)
        if not reasons:
            key = 'alone'
        elif None in reasons:
            key = 'shape'
        else:
            key = min(reasons, key=order.index)
        out[key] = out.get(key, 0) + 1
    return out


def _in_line(points):
    """True when the points (the corners a split would cut off, in order) all lie on the line through the first
    and the last: that piece would be a face with no area."""
    a, c = points[0], points[-1]
    d = c - a
    span = d.length
    if span < 1e-9:
        return True
    return all((p - a).cross(d).length <= 1e-5 * span * span for p in points[1:-1])


def split_straight_corners(faces, at=None, limit=math.radians(1)):
    """Four-cornered faces among `faces` with a corner on a straight line (a triangle whose side took a corner from
    a split edge, a cut or a weld; with `at`, that corner at the vertex `at`), each split into two triangles from that
    corner. The PS1 draws a quad as two triangles; cut along the diagonal that misses that corner, one is a sliver
    with no area and the other's side runs straight past the corner, the T-join the corner was put there to close.
    Returns how many were split."""
    made = 0
    for f in list(dict.fromkeys(faces)):
        if not f.is_valid or len(f.verts) != 4:
            continue
        loop = next((lp for lp in f.loops if (at is None or lp.vert is at)
                     and abs(lp.calc_angle() - math.pi) < limit), None)
        if loop is None:
            continue
        try:
            bmesh.utils.face_split(f, loop.vert, loop.link_loop_next.link_loop_next.vert)
        except ValueError:
            continue
        made += 1
    return made


def split_ngons_at(verts, limit=64):
    """Split every face using one of `verts` that has more than four corners, from that vertex across,
    until only quads and triangles remain. Used after bmesh.utils.edge_split has added a corner to a
    neighbouring face (a T-join weld), which otherwise leaves a 5-gon in the existing mesh. The split goes to the
    corner two along, as it always has, unless that would cut off corners lying in one line (several welds along
    one edge of the face): then to the first corner beyond that leaves no face without area. A triangle the vertex
    was added to is left a quad with a straight corner there: split_straight_corners cuts it in two."""
    made = 0
    for v in verts:
        for _ in range(limit):
            if not v.is_valid:
                break
            big = next((f for f in v.link_faces if len(f.verts) > 4), None)
            if big is None:
                break
            ring = list(big.verts)
            n = len(ring)
            j = ring.index(v)
            opp = None
            for k in range(2, n - 1):
                cut = [ring[(j + i) % n].co for i in range(k + 1)]
                rest = [ring[(j + i) % n].co for i in range(k, n + 1)]
                if not _in_line(cut) and not _in_line(rest):
                    opp = ring[(j + k) % n]
                    break
            if opp is None:
                break
            try:
                bmesh.utils.face_split(big, v, opp)
            except ValueError:
                break
            made += 1
    return made


def finish(ob, bm, select=None, recalc_normals=False, *, preserve_uv=()):
    """Write the bmesh back. select: elements to leave selected (everything else is deselected).

    Every face the builder made (since start) that uses an atlas material and still shows the whole picture goes onto
    one tile first: the one its builder kept for it (Paint.tiles), its surface role's (grass, rock...) or the Default
    Tile. Faces the mesh already had, new faces already on a tile, and faces in
    preserve_uv keep their UVs."""
    before = _BEFORE.get(ob.data.as_pointer())
    if before is not None:
        old, paints = before
        new = [f for f in bm.faces if f not in old]
        new += [f for p in paints for f in p.faces if f.is_valid]   # a face made on a freed one's memory is new too
        if new:
            keep = set(preserve_uv)
            tile_faces_on_atlas(bpy.context, ob, bm, [f for f in dict.fromkeys(new) if f not in keep], only_untiled=True,
                                tiles={f: tile for p in paints for f, tile in p.tiles.items()})
    if select is not None:
        deselect_all(ob, bm)
        for e in select:
            if e.is_valid:
                e.select_set(True)
        bm.select_flush_mode()
    refresh_bmesh(bm)
    _FINISHED.add(ob.data.as_pointer())
    if recalc_normals and len(bm.faces):
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        refresh_bmesh(bm)
    bmesh.update_edit_mesh(ob.data, loop_triangles=True, destructive=True)


def deselect_all(ob, bm):
    """Deselect everything in the edit mesh: Blender's own Select None (a loop over a big level's elements in Python
    took several milliseconds), or the loop where the operator cannot run."""
    try:
        context = bpy.context
        if (context.edit_object is not None and context.edit_object.data == ob.data
                and len(context.objects_in_mode) == 1):     # Select None works on every mesh in Edit Mode
            bpy.ops.mesh.select_all(action='DESELECT')
            return
    except (RuntimeError, AttributeError, TypeError):
        pass
    for seq in (bm.faces, bm.edges, bm.verts):
        for e in seq:
            if e.select:                    # reading is quicker than setting: the same mesh deselected at the end
                e.select_set(False)


def tile_of(context, ob):
    try:
        tile = float(ob.get('ps1_piece_tile', core().tile_size(context)))
    except (TypeError, ValueError):
        raise Refuse('Invalid stored tile size: correct ps1_piece_tile in the mesh object\'s Custom Properties, '
                     'or remove it to use Level Units')
    if not math.isfinite(tile) or tile <= 0:
        raise Refuse('Invalid stored tile size: correct ps1_piece_tile in the mesh object\'s Custom Properties, '
                     'or remove it to use Level Units')
    return tile


def game_profile(context):
    """(spacing, wall course, level step, stair rise) in tiles for the scene's game (Level Planner > Game)."""
    from . import planner
    ps = getattr(context.scene, 'ps1_plan', None)
    game = getattr(ps, 'game', 'S1') if ps is not None else 'S1'
    return planner.GAMES.get(game, planner.GAMES['S1'])


def spaced_rows(distance, spacing):
    """Equal rows near a target spacing, keeping the full distance and at least one row."""
    if not math.isfinite(spacing) or spacing <= 0:
        raise Refuse('Spacing must be a positive number, or 0 for the default')
    count = max(1, int(round(abs(distance) / spacing)))
    if count > 1000:
        raise Refuse('Spacing would create more than 1,000 rows; increase the spacing')
    return count


def row_count(height, course, panel, spacing=0.0):
    """Rows for a wall: custom target spacing, or the wall-course/panel rule (31/32) at 0."""
    if spacing:
        return spaced_rows(height, spacing)
    size = max(course, panel, 1e-6)
    return max(1, int(round(abs(height) / size)))


def record(ob, operation, op):
    """Add the build to the object's builder record, with the mesh's counts before and after it so the record can
    follow undo and F9 (mesh_workshop.sync_record)."""
    from . import mesh_workshop
    settings = contract.op_recipe(op)
    start = getattr(op, '_ps1_from', None)
    marks = {'from': list(start), 'to': mesh_workshop.mesh_counts(ob)} if start else None
    mesh_workshop.record_edit(ob, operation, _marks=marks, **settings)


CARRY_ON_KEY = 'ps1_carry_on'


def edge_keys(edges):
    return sorted(sorted((e.verts[0].index, e.verts[1].index)) for e in edges if e.is_valid)


def remember_carry_on(ob, operation, edges):
    """After a builder that leaves a far edge to carry on from (Extrude Edges by Tiles, Add Area off Edge, Steps
    from Edge): remember which edges those are, so Smart Build offers the same builder first when exactly they are
    selected next. Call after finish() and record() (any later record forgets it)."""
    keys = edge_keys(edges)
    if keys:
        import json
        ob[CARRY_ON_KEY] = json.dumps({'operation': operation, 'edges': keys})
    elif CARRY_ON_KEY in ob:
        del ob[CARRY_ON_KEY]


def carry_on(ob, bm):
    """The builder to carry on with when the selected edges are exactly the far edge it left, else None."""
    import json
    try:
        saved = json.loads(ob.get(CARRY_ON_KEY, ''))
    except (ValueError, TypeError):
        return None
    if not isinstance(saved, dict):
        return None
    bm.verts.index_update()
    selected = edge_keys(e for e in bm.edges if e.select and not e.hide)
    return saved.get('operation') if selected and selected == saved.get('edges') else None


# ---------------------------------------------------------------------------
# Paint: roles, Tint, tile UVs and bands on new faces
# ---------------------------------------------------------------------------


# Material names the add-on makes as stand-ins; a scene atlas may replace these, never the user's own.
PLACEHOLDER_MATERIALS = ('PS1 Role:', 'PS1_Untextured', 'PS1 Unassigned')


class Paint:
    """Gives faces made by an Edit Mode builder the same data as the rest of the mesh."""

    def __init__(self, context, ob, bm, tile):
        st = context.scene.ps1_settings
        self.ob, self.bm, self.tile = ob, bm, tile
        self.matrix = ob.matrix_world.copy()
        self.attr = ob.get('ps1_spline_colour_attr', st.colour_attr)
        self.encoding = ob.get('ps1_spline_encoding', st.encoding)
        self.scale = 0.5 if self.encoding == 'PS1' else 1.0
        self.role_mats = False
        self.atlas_material = st.atlas_material
        # Make every layer this tool may write NOW: adding a face layer later invalidates the
        # Python handles of faces already held (BMFace "has been removed").
        self.role_layer = bm.faces.layers.int.get('ps1_surface_role')
        if self.role_layer is None:
            self.role_layer = bm.faces.layers.int.new('ps1_surface_role')
            for f in bm.faces:
                f[self.role_layer] = -1
            ob['ps1_surface_roles'] = json.dumps(contract.ROLES)
        self.band_layer = bm.faces.layers.int.get('ps1_band')
        self.uv = bm.loops.layers.uv.active
        L = bm.loops.layers
        V = bm.verts.layers
        self.loop_col = L.float_color.get(self.attr) or L.color.get(self.attr)
        self.vert_col = None if self.loop_col else (V.float_color.get(self.attr) or V.color.get(self.attr))
        # Point colours belong to every face sharing a vertex. Generated lighting
        # must not repaint the existing floor or opening at a connected join.
        # Capture after allocating layers, which can invalidate BMesh handles.
        self.original_verts = set(bm.verts) if self.vert_col is not None else set()
        self.faces = []
        self.tiles = {}         # {new face: (row, column)}: the atlas tile it takes over from the face it replaces
        self._atlases = None
        if self.atlas_material is not None:
            # Replace placeholder previews now; a slot is only added to a mesh with the
            # user's own materials once this tool actually makes a face.
            self._atlas_slot(add=False)

    def _role_layer(self):
        return self.role_layer

    def _atlas_slot(self, add=True):
        """Slot index of the scene atlas on this mesh.

        The atlas replaces only the add-on's own placeholder slots (empty, PS1 Role:,
        PS1_Untextured, PS1 Unassigned). A mesh that carries the user's own materials
        (water, imported level textures, authentic setpieces) keeps every slot and face
        assignment; the atlas is appended for new faces instead."""
        me = self.ob.data
        mats = list(me.materials)
        if self.atlas_material in mats:
            return mats.index(self.atlas_material)
        if all(m is None or m.name.startswith(PLACEHOLDER_MATERIALS) for m in mats):
            me.materials.clear()
            me.materials.append(self.atlas_material)
            for face in self.bm.faces:
                face.material_index = 0
            return 0
        if not add:
            return None
        me.materials.append(self.atlas_material)
        return len(me.materials) - 1

    def material_index(self, role):
        me = self.ob.data
        if self.atlas_material is not None:
            return self._atlas_slot()
        if not len(me.materials):
            me.materials.append(core().ensure_preview_material(self.attr, self.encoding))
        return 0

    def role_of(self, face):
        layer = self.bm.faces.layers.int.get('ps1_surface_role')
        if face is None or layer is None:
            return None
        i = face[layer]
        return contract.ROLES[i] if 0 <= i < len(contract.ROLES) else None

    def face(self, verts, role, example=None, light=None, uvs=None, band=None):
        """Make (or find) a face. light: one value per vertex (1.0 = neutral) or a single value.
        uvs: one (u, v) per vertex in tile units. Returns the face or None when it would be degenerate."""
        idx = []
        for i, v in enumerate(verts):
            if idx and verts[idx[-1]] is v:
                continue
            idx.append(i)
        if len(idx) > 2 and verts[idx[0]] is verts[idx[-1]]:
            idx.pop()
        uniq = [verts[i] for i in idx]
        if len(uniq) < 3 or len(set(uniq)) != len(uniq):
            return None
        if uvs is not None:
            uvs = [uvs[i] for i in idx]
        if isinstance(light, (list, tuple)):
            light = [light[i] for i in idx]
        if self.bm.faces.get(uniq) is not None:
            return None
        if example is None:            # copy a neighbouring face (its material, on meshes with their own)
            example = next((f for v in uniq for f in v.link_faces if f.is_valid), None)
        try:
            f = self.bm.faces.new(uniq, example) if example is not None and example.is_valid else self.bm.faces.new(uniq)
        except ValueError:
            return None
        self.set_role(f, role)
        if role is None and self.atlas_material is not None and (example is None or not example.is_valid):
            # A role-less face with no neighbour to copy uses the scene atlas.
            f.material_index = self.material_index(None)
        if light is not None:
            self.set_light(f, light if isinstance(light, list) else [light] * len(uniq))
        if uvs is not None and self.uv is not None:
            for loop, uv in zip(f.loops, uvs):
                loop[self.uv].uv = (uv[0], uv[1])
        if band is not None and self.band_layer is not None:
            f[self.band_layer] = BANDS.index(band)
        f.smooth = False
        self.faces.append(f)
        return f

    def set_role(self, f, role):
        if role is None:
            return
        layer = self._role_layer()
        f[layer] = contract.ROLES.index(role)
        if self.role_mats or self.atlas_material is not None:
            f.material_index = self.material_index(role)

    def shown_tile(self, f):
        """(row, column) of the atlas tile face `f` is on, or None while it is on no tile of an atlas."""
        from . import spyro_material as SM
        if self._atlases is None:
            self._atlases = atlas_slots(bpy.context, self.ob)
        image = self._atlases.get(f.material_index)
        if image is None or self.uv is None or untiled(f, self.uv, image):
            return None
        cols, rows = SM.atlas_grid(image)
        n = len(f.loops)
        u, v = (sum(loop[self.uv].uv[i] for loop in f.loops) / n for i in (0, 1))
        return min(rows, int((1.0 - v) * rows) + 1), min(cols, int(u * cols) + 1)

    def set_light(self, f, values, *, preserve_existing=True):
        """Light generated faces, retaining existing point colours at shared joins.

        Explicit repaint tools can opt out with preserve_existing=False. Corner
        colours are face-local, so they do not need this point-domain protection.
        """
        if self.loop_col is not None:
            for loop, value in zip(f.loops, values):
                c = max(0.0, min(1.0, value * self.scale))
                loop[self.loop_col] = (c, c, c, 1.0)
        elif self.vert_col is not None:
            for v, value in zip(f.verts, values):
                if preserve_existing and v in self.original_verts:
                    continue
                c = max(0.0, min(1.0, value * self.scale))
                v[self.vert_col] = (c, c, c, 1.0)

    def wall_uvs(self, world_pts, along):
        """Tile UVs for a wall face: u runs along the wall (cumulative tiles), v is world height."""
        return [(a / self.tile, p.z / self.tile) for p, a in zip(world_pts, along)]

    def flat_uvs(self, world_pts):
        return [(p.x / self.tile, p.y / self.tile) for p in world_pts]

    def project_uvs(self, f):
        """Tile UVs by the face's dominant world axis (top-down for floors, side-on for walls), for
        faces whose builder has no along-the-wall distance to give."""
        if self.uv is None:
            return
        n = normal_matrix(self.matrix) @ f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for loop in f.loops:
            p = self.matrix @ loop.vert.co
            u, v = (p.x, p.y) if az >= max(ax, ay) else (p.y, p.z) if ax >= ay else (p.x, p.z)
            loop[self.uv].uv = (u / self.tile, v / self.tile)


def atlas_slots(context, ob):
    """{material slot: atlas picture} for the slots of `ob` that show an atlas (a picture of 16 tiles or more): the
    scene's Atlas Material, and any Spyro Atlas Material this add-on made (one assigned without being the scene's)."""
    from . import spyro_material as SM
    st = context.scene.ps1_settings
    out = {}
    for i, m in enumerate(ob.data.materials):
        if m is None:
            continue
        image = SM.atlas_image(m)
        if image is None or not SM.is_atlas(image):
            continue
        if m == st.atlas_material or SM.own_atlas_material(m, image):
            out[i] = image
    return out


def untiled(face, uv, image):
    """True while a face's UVs still show more than one tile of `image`: wider than a few tiles (or half the picture),
    or off the picture (as spyro_material.tile_uvs(only_untiled=True) decides). A builder lays UVs one unit per tile,
    which on an atlas is the whole picture."""
    from . import spyro_material as SM
    cols, rows = SM.atlas_grid(image)
    us = [loop[uv].uv.x for loop in face.loops]
    vs = [loop[uv].uv.y for loop in face.loops]
    wide = (max(us) - min(us) > min(SM.UNTILED_CELLS / cols, 0.5) or
            max(vs) - min(vs) > min(SM.UNTILED_CELLS / rows, 0.5))
    off = min(us + vs) < -1e-4 or max(us + vs) > 1.0 + 1e-4
    return wide or off


def tile_faces_on_atlas(context, ob, bm, faces, only_untiled=False, tiles=None):
    """Put each face that uses an atlas material (atlas_slots) on one whole tile of it: its surface role's tile (Role
    Tiles, else the built-in table: grass, rock, paving...) or the Default Tile, the face's own UV box fitted to the
    tile with its directions kept, as spyro_material.tile_uvs does for whole meshes. A builder's UVs run one unit per
    tile, so on a big atlas a new face otherwise shows the whole picture. `only_untiled` leaves a face that is already
    on a tile (a split of a tiled face, UVs laid by hand or Sprotile) as it is. `tiles` ({face: (row, column)}) names
    the tile of the faces that take over another's. Does nothing with Start on a Tile off;
    faces with another material, or on a swatch sheet under 16 tiles, keep their UVs. Returns the number of faces set."""
    from . import contract, spyro_material as SM
    st = context.scene.ps1_settings
    if not getattr(st, 'atlas_start_tile', True):
        return 0
    slots = atlas_slots(context, ob)
    if not slots:
        return 0
    uv = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
    role_layer = bm.faces.layers.int.get('ps1_surface_role') if st.atlas_role_tiling else None
    names = contract.role_names(ob)
    done = 0
    for face in faces:
        if not face.is_valid or face.material_index not in slots:
            continue
        image = slots[face.material_index]
        kept = tiles.get(face) if tiles else None
        if only_untiled and kept is None and not untiled(face, uv, image):
            continue
        row, col = kept or (st.atlas_tile_row, st.atlas_tile_col)
        if kept is None and role_layer is not None and 0 <= face[role_layer] < len(names):
            row, col = SM.role_tile(st, names[face[role_layer]]) or (row, col)
        u0, v0, du, dv = SM.tile_rect(image, row, col)
        pts = [Vector(loop[uv].uv) for loop in face.loops]
        lo_u, hi_u = min(p.x for p in pts), max(p.x for p in pts)
        lo_v, hi_v = min(p.y for p in pts), max(p.y for p in pts)
        if SM.squashed(pts):            # laid flat on its own plane first
            axis = max(range(3), key=lambda i: abs(face.normal[i]))
            a, b = ((1, 2), (0, 2), (0, 1))[axis]
            pts = [Vector((loop.vert.co[a], loop.vert.co[b])) for loop in face.loops]
            lo_u, hi_u = min(p.x for p in pts), max(p.x for p in pts)
            lo_v, hi_v = min(p.y for p in pts), max(p.y for p in pts)
        for p, loop in zip(pts, face.loops):
            loop[uv].uv = (u0 + (0.5 if hi_u - lo_u < 1e-9 else (p.x - lo_u) / (hi_u - lo_u)) * du,
                           v0 + (0.5 if hi_v - lo_v < 1e-9 else (p.y - lo_v) / (hi_v - lo_v)) * dv)
        done += 1
    return done


def normal_matrix(matrix):
    """Matrix taking a local face normal to the way the face shows in the world: the inverse-transpose.

    This holds on mirrored objects too (an odd number of negative scale axes): Blender draws them so the
    faces keep facing the way this gives, and Apply Scale flips the winding to keep it so."""
    return matrix.to_3x3().inverted_safe().transposed()


def orient_world(face, matrix, direction):
    """Flip face so its normal, as the object's transform shows it, points along `direction` (world space).
    Mirrored and non-uniformly scaled objects are handled through the normal matrix."""
    face.normal_update()
    if (normal_matrix(matrix) @ face.normal).dot(direction) < 0:
        face.normal_flip()


def world(ob, v):
    return ob.matrix_world @ v.co


def set_world(ob, v, p, inverse=None):
    v.co = (inverse or ob.matrix_world.inverted_safe()) @ p


def flat(vec):
    return Vector((vec.x, vec.y, 0.0))


def plan_area(matrix, face):
    """A face's area seen from above in the world, signed by which way round it runs (the sign only tells a face
    turned over from one that is not)."""
    pts = [(matrix @ v.co).to_2d() for v in face.verts]
    return sum(pts[i].x * pts[i - 1].y - pts[i - 1].x * pts[i].y for i in range(len(pts))) / 2.0


def nudge_unfolded(v, offset, around, matrix, inverse):
    """Move vertex `v` by `offset` (a world vector; the reshaping builders move vertices across the plan), halved
    and halved again where a face in `around` would turn over in plan or keep under 30% of its plan area there, else
    put back where it was. One rule for the builders that reshape a patch's inside without adding or removing a
    face (Steps from Faces' Reshape Fronts, Raise Terrace's Reshape Top), so the faces keep their order and never
    go thin. `inverse` is the inverse of `matrix`'s 3 x 3 part. Returns the share of `offset` it moved by (1, 0.5,
    0.25), or 0 when it stayed."""
    before = {f: plan_area(matrix, f) for f in around}
    start = v.co.copy()
    share = 1.0
    for _try in range(3):
        v.co = start + inverse @ offset
        if all(before[f] * plan_area(matrix, f) > 0 and abs(plan_area(matrix, f)) > 0.3 * abs(before[f])
               for f in around):
            return share
        offset = offset * 0.5
        share *= 0.5
    v.co = start
    return 0.0


def mitre_normals(points, cyclic, limit=2.0):
    """Right-hand side normals (XY) at each point of a polyline, mitred at corners."""
    n = len(points)
    seg = []
    count = n if cyclic else n - 1
    for i in range(count):
        d = flat(points[(i + 1) % n] - points[i])
        seg.append(Vector((d.y, -d.x, 0.0)).normalized() if d.length > 1e-9 else Vector())
    out = []
    for i in range(n):
        prev = seg[i - 1] if (cyclic or i > 0) else None
        nxt = seg[i] if (cyclic or i < n - 1) else None
        if prev is None or prev.length == 0:
            m = nxt or Vector()
        elif nxt is None or nxt.length == 0:
            m = prev
        else:
            s = prev + nxt
            if s.length < 1e-6:
                m = nxt
            else:
                s.normalize()
                c = s.dot(nxt)
                m = s / max(c, 1.0 / limit)
        out.append(m.copy())
    return out


# ---------------------------------------------------------------------------
# Offset rows at inside corners
# ---------------------------------------------------------------------------
# A strip, a leaning wall or a ledge is built as rows: each row moves every vertex of a chain along its mitre
# normal. Round an inside (reflex) corner the offset passes the next vertices along the edge: the row doubles
# back on itself and the quads either side of the corner cross each other. The fix is the usual trim of an
# offset curve: a segment that turned round is deleted and its neighbours' lines meet where it was; the vertices
# it joined become one. A row that still folds (a gap narrower than the offset) is refused, with what fits.

def _offset_line(a, b, u):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    return (a, (dx / length, dy / length)) if length > 1e-12 else (a, u)


def _lines_meet(first, second, fallback):
    (p, d), (q, e) = first, second
    cross = d[0] * e[1] - d[1] * e[0]
    if abs(cross) < 1e-9:
        return fallback
    t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / cross
    return (p[0] + d[0] * t, p[1] + d[1] * t)


def _project_on(point, line):
    (p, d) = line
    t = (point[0] - p[0]) * d[0] + (point[1] - p[1]) * d[1]
    return (p[0] + d[0] * t, p[1] + d[1] * t)


def trim_offset(base, raw, cyclic, min_step=0.0):
    """Trim the offset of a polyline. base: the polyline's points, raw: where each point goes (XY of each; the
    plain offset along its mitre normal). Returns (alias, points, collapsed): points are the row's surviving
    nodes in order, alias[i] is the node base point i belongs to (several points share a node where the offset
    swallowed them; a chain swallowed whole is one node), collapsed is True for a loop offset past its own middle.
    A segment that moves forward by `min_step` or less (but at most half its own length) counts as turned round,
    so no sliver is left just below the threshold."""
    n = len(base)
    m = n if cyclic else n - 1
    raw = [(p[0], p[1]) for p in raw]
    if m < 1:
        return list(range(n)), raw, False
    size = max(abs(c) for p in base for c in p[:2]) + 1.0
    eps = 1e-9 * size
    u, need = [], []
    for s in range(m):
        t = (s + 1) % n
        dx, dy = base[t][0] - base[s][0], base[t][1] - base[s][1]
        length = math.hypot(dx, dy)
        u.append((dx / length, dy / length) if length > 1e-12 else (1.0, 0.0))
        need.append(max(eps, min(min_step, 0.5 * length)))
    lines = [_offset_line(raw[s], raw[(s + 1) % n], u[s]) for s in range(m)]
    prv = [(s - 1) % m if cyclic else s - 1 for s in range(m)]            # -1: none
    nxt = [(s + 1) % m if cyclic else (s + 1 if s + 1 < m else -1) for s in range(m)]
    pos = list(raw[:m])                                                   # the node at the start of each segment
    tail = None if cyclic else raw[n - 1]
    parent = list(range(n))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    alive = [True] * m
    left = m
    collapsed = False
    only = None                                                           # the one node left of a swallowed chain
    stack = list(range(m - 1, -1, -1))
    while stack:
        s = stack.pop()
        if not alive[s]:
            continue
        end = pos[nxt[s]] if nxt[s] != -1 else tail
        if (end[0] - pos[s][0]) * u[s][0] + (end[1] - pos[s][1]) * u[s][1] > need[s]:
            continue
        alive[s] = False                                                  # the offset turned this segment round
        left -= 1
        a, b = root(s), root((s + 1) % n)
        if a != b:
            parent[a] = b
        p, q = prv[s], nxt[s]
        if cyclic and left < 3:
            collapsed = True
            break
        if p != -1 and q != -1:
            pos[q] = _lines_meet(lines[p], lines[q], pos[q])
            nxt[p], prv[q] = q, p
            stack += [q, p]
        elif q != -1:                                                     # the chain's first segment: its start slides on
            pos[q] = _project_on(pos[s], lines[q])
            prv[q] = -1
            stack.append(q)
        elif p != -1:                                                     # the last: its end slides back
            tail = _project_on(tail, lines[p])
            nxt[p] = -1
            stack.append(p)
        else:
            only = pos[s]
            break
    start_of = {}
    for s in range(m):
        if alive[s]:
            start_of[root(s)] = pos[s]
    if tail is not None and left > 0:
        start_of[root(n - 1)] = tail
    node_of, points, alias = {}, [], []
    for i in range(n):
        g = root(i)
        if g not in node_of:
            node_of[g] = len(points)
            points.append(start_of.get(g, only if only is not None else raw[i]))
        alias.append(node_of[g])
    return alias, points, collapsed


def _point_to_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 < 1e-18 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
    return math.hypot(p[0] - (a[0] + dx * t), p[1] - (a[1] + dy * t))


def _segment_gap(a, b, c, d):
    """The least distance between segments ab and cd (0 when they cross)."""
    d1, d2, d3, d4 = _cross2(a, b, c), _cross2(a, b, d), _cross2(c, d, a), _cross2(c, d, b)
    if d1 * d2 < 0 and d3 * d4 < 0:
        return 0.0
    return min(_point_to_segment(a, c, d), _point_to_segment(b, c, d), _point_to_segment(c, a, b),
               _point_to_segment(d, a, b))


class _Grid:
    """Segments hashed by the cells their padded boxes touch, so near pairs are found without trying every pair.

    The cell is never smaller than a 32nd of the longest segment: a cell sized from short (or collapsed) segments
    would otherwise give one long segment millions of cells (a Mountain Face whose top rows met at a point ran
    Blender out of memory). A coarser cell only lets more pairs through to the exact test."""

    def __init__(self, segments, cell):
        longest = max((max(abs(b[0] - a[0]), abs(b[1] - a[1])) for a, b in segments), default=0.0)
        self.cell = max(cell, longest / 32.0, 1e-9)
        self.cells = {}
        for k, (a, b) in enumerate(segments):
            for key in self._keys(a, b, 0.0):
                self.cells.setdefault(key, []).append(k)

    def _keys(self, a, b, pad):
        c = self.cell
        x0, x1 = math.floor((min(a[0], b[0]) - pad) / c), math.floor((max(a[0], b[0]) + pad) / c)
        y0, y1 = math.floor((min(a[1], b[1]) - pad) / c), math.floor((max(a[1], b[1]) + pad) / c)
        return ((x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1))

    def near(self, a, b, pad):
        found = set()
        for key in self._keys(a, b, pad):
            found.update(self.cells.get(key, ()))
        return found


def _cell_for(segments, floor):
    """The median length of the segments that have one (collapsed ones say nothing about spacing), at least floor."""
    lengths = sorted(length for length in (math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in segments)
                     if length > floor * 1e-3)
    return max(floor, lengths[len(lengths) // 2] if lengths else floor)


def fold_free(points, cyclic, tol, area_sign=0):
    """True when no two segments of the row that are not neighbours cross or come within tol of each other, no two
    neighbours fold back into a needle, and (for a loop) it still winds the way `area_sign` says."""
    n = len(points)
    if n < (3 if cyclic else 2):
        return False
    if cyclic and area_sign and signed_area(points) * area_sign < tol * tol:
        return False
    segs = [(points[i], points[(i + 1) % n]) for i in range(n if cyclic else n - 1)]
    m = len(segs)
    for i in range(m - 1 + (1 if cyclic else 0)):
        a, b = segs[i], segs[(i + 1) % m]
        # neighbours folded back on each other (a needle): the far end of either lies on the other
        if _point_to_segment(a[0], b[0], b[1]) < tol or _point_to_segment(b[1], a[0], a[1]) < tol:
            return False
    grid = _Grid(segs, _cell_for(segs, 4 * tol))
    for i in range(m):
        for j in grid.near(segs[i][0], segs[i][1], tol):
            if j < i + 2 or (cyclic and i == 0 and j == m - 1):
                continue
            if _segment_gap(segs[i][0], segs[i][1], segs[j][0], segs[j][1]) < tol:
                return False
    return True


def strip_ok(base, raws, plans, cyclic, eps):
    """True when the strip the rows make is a simple one: no edge of it (a row's segment, or the edge from a point of
    one row to the same point of the next) crosses or comes within eps of another edge it does not share a vertex
    with, and no quad has turned inside out. base: the chain's points; raws: the plain offset rows; plans: [(alias, points)] the
    trimmed rows, aligned with raws."""
    n = len(base)
    segs = n if cyclic else n - 1
    rows = [(list(range(n)), base)] + list(plans)
    edges, seen = [], set()
    tiny = 1e-9 * (max(abs(c) for p in base for c in p) + 1.0) ** 2

    def add(ida, idb, pa, pb):
        key = (ida, idb) if ida <= idb else (idb, ida)
        if key not in seen and math.hypot(pa[0] - pb[0], pa[1] - pb[1]) > eps:
            seen.add(key)
            edges.append((key, (pa, pb)))
    for r, (alias, pts) in enumerate(rows):
        for i in range(segs):
            j = (i + 1) % n
            if alias[i] != alias[j]:
                add((r, alias[i]), (r, alias[j]), pts[alias[i]], pts[alias[j]])
        if r + 1 < len(rows):
            alias2, pts2 = rows[r + 1]
            for i in range(n):
                add((r, alias[i]), (r + 1, alias2[i]), pts[alias[i]], pts2[alias2[i]])
        # a quad is the right way round when it winds the way the plain offset does
        if r + 1 < len(rows):
            alias2, pts2 = rows[r + 1]
            lo_raw = base if r == 0 else raws[r - 1]
            hi_raw = raws[r]
            for i in range(segs):
                j = (i + 1) % n
                ux, uy = base[j][0] - base[i][0], base[j][1] - base[i][1]
                want = ux * ((hi_raw[i][1] - lo_raw[i][1]) + (hi_raw[j][1] - lo_raw[j][1])) \
                    - uy * ((hi_raw[i][0] - lo_raw[i][0]) + (hi_raw[j][0] - lo_raw[j][0]))
                if abs(want) < tiny:
                    continue
                ring = []
                for node, p in (((r, alias[i]), pts[alias[i]]), ((r, alias[j]), pts[alias[j]]),
                                ((r + 1, alias2[j]), pts2[alias2[j]]), ((r + 1, alias2[i]), pts2[alias2[i]])):
                    if not ring or ring[-1][0] != node:
                        ring.append((node, p))
                if len(ring) > 2 and ring[0][0] == ring[-1][0]:
                    ring.pop()
                if len(ring) >= 3 and signed_area([p for _node, p in ring]) * want < -tiny:
                    return False
    segments = [seg for _key, seg in edges]
    grid = _Grid(segments, _cell_for(segments, max(eps, 1e-6)))
    for k, (key, (a, b)) in enumerate(edges):
        for t in grid.near(a, b, eps):
            if t <= k:
                continue
            other, (c, d) = edges[t]
            if key[0] in other or key[1] in other:
                continue
            if _segment_gap(a, b, c, d) <= eps:
                return False
    return True


def fit_offset_rows(base, rows_at, cyclic, tol, min_step=0.0, allow_trim=True):
    """Plan the offset rows of a polyline. base: its points (XY are used). rows_at(s): the raw rows (each a list of
    XY points, one per base point) with every offset scaled by s. Finds the largest s in [0, 1] for which every row,
    trimmed (trim_offset), is a row that does not fold on itself (fold_free). Returns (s, plans), plans being
    [(alias, points)] for each row at that s. With `allow_trim` False a row has to come out unchanged: an offset that
    needs trimming does not fit. Returns (1.0, None) when the base itself cannot be judged (it crosses itself): the
    caller builds the plain offsets as it always did."""
    base = [(p[0], p[1]) for p in base]
    n = len(base)
    if n < (3 if cyclic else 2):
        return 1.0, None
    size = max(abs(c) for p in base for c in p) + 1.0
    if not fold_free(base, cyclic, 1e-6 * size):
        return 1.0, None
    if not fold_free(base, cyclic, tol):
        tol = 1e-6 * size                       # pinches the mesh already has stay; only new crossings count
    area = signed_area(base) if cyclic else 0.0
    sign = 1 if area > 0 else -1 if area < 0 else 0


    def plan(s):
        raws = [[(q[0], q[1]) for q in raw] for raw in rows_at(s)]
        out = []
        for raw in reversed(raws):
            alias, points, collapsed = trim_offset(base, raw, cyclic, min_step)
            if collapsed or not fold_free(points, cyclic, tol, sign):
                return None
            if not allow_trim and len(points) != n:
                return None
            out.append((alias, points))
        out.reverse()
        # rows only a hair off the chain (a small lean on a low wall) are not crowding anything: the distance that
        # counts as touching shrinks with the offset
        reach = max((math.hypot(q[0] - base[i][0], q[1] - base[i][1]) for raw in raws for i, q in enumerate(raw)),
                    default=0.0)
        if reach <= 1e-9 * size:
            return out                                  # no offset at all
        return out if strip_ok(base, raws, out, cyclic, min(tol, 0.25 * reach)) else None

    full = plan(1.0)
    if full is not None:
        return 1.0, full
    lo, hi, best = 0.0, 1.0, None
    for _ in range(14):
        mid = (lo + hi) / 2
        got = plan(mid)
        if got is not None:
            lo, best = mid, got
        else:
            hi = mid
    return (lo, best) if best is not None else (0.0, None)


def compact_row(row, cyclic):
    """The distinct vertices of a row, in order. An offset trim leaves one vertex standing for several points of a
    row. Returns (distinct, group, cyclic): group[i] is the index in `distinct` of row[i]; a loop left with fewer
    than three vertices is no longer a loop."""
    distinct, group = [], []
    for v in row:
        if not distinct or distinct[-1] is not v:
            distinct.append(v)
        group.append(len(distinct) - 1)
    if cyclic and len(distinct) > 1 and distinct[0] is distinct[-1]:
        distinct.pop()
        group = [0 if g == len(distinct) else g for g in group]
    return distinct, group, cyclic and len(distinct) >= 3


def redirect(points, directions, group, cyclic):
    """Plan directions for the distinct points of a trimmed row (points: world positions; directions: the old
    per-point ones; group: as compact_row), mitred on the row as it now is and on the side the old ones pointed."""
    normals = mitre_normals(points, cyclic)
    old = [Vector() for _ in points]
    for i, g in enumerate(group):
        old[g] += directions[i]
    sign = 1 if sum(n.dot(o) for n, o in zip(normals, old)) >= 0 else -1
    return [n * sign for n in normals]


def floor_to(value, step):
    """value rounded down to a multiple of step (so a number quoted as what fits does fit)."""
    return math.floor(value / step + 1e-9) * step


def cumulative(points):
    out = [0.0]
    for a, b in zip(points, points[1:]):
        out.append(out[-1] + (b - a).length)
    return out


# ---------------------------------------------------------------------------
# Selections
# ---------------------------------------------------------------------------

_KINDS = ('verts', 'edges', 'faces')
# By mesh, the selection last read: {'totals': Blender's selected counts then, kind: indices of the selected ones}.
# An F9 build starts from the mesh Blender's undo put back, with the first build's selection, and finding it again
# was a Python pass over every edge (and face) of a big level, every change.
_SELECTION = {}


def _edit_mesh_of(bm):
    """The Mesh whose edit mesh `bm` is (the one being edited), or None."""
    try:
        ob = bpy.context.edit_object
        if ob is not None and ob.type == 'MESH' and bmesh.from_edit_mesh(ob.data) is bm:
            return ob.data
    except (AttributeError, RuntimeError, ReferenceError, ValueError):
        pass
    return None


def selected(bm, kind):
    """[e for e in bm.<kind> if e.select and not e.hide], `kind` 'verts', 'edges' or 'faces', in mesh order.

    For the mesh being edited the selection read last is checked instead of read again: Blender counts the selected
    vertices, edges and faces as they change (Mesh.total_vert_sel...), so when the counts are what they were and every
    element read then is still selected, those elements are the whole selection."""
    seq = getattr(bm, kind)
    me = _edit_mesh_of(bm)
    if me is None:
        return [e for e in seq if e.select and not e.hide]
    totals = (me.total_vert_sel, me.total_edge_sel, me.total_face_sel)
    count = totals[_KINDS.index(kind)]
    if not count:
        return []
    key = me.as_pointer()
    kept = _SELECTION.get(key)
    if kept is None or kept['totals'] != totals:
        kept = _SELECTION[key] = {'totals': totals}
        if len(_SELECTION) > 8:
            for other in [k for k in _SELECTION if k != key]:
                del _SELECTION[other]
    seq.ensure_lookup_table()
    index = kept.get(kind)
    if index is not None and len(index) == count and (not index or index[-1] < len(seq)):
        items = [seq[i] for i in index]
        if all(e.select for e in items):
            return [e for e in items if not e.hide]
    index = [i for i, e in enumerate(seq) if e.select]
    kept[kind] = index
    return [seq[i] for i in index if not seq[i].hide]


def selected_faces(bm):
    return selected(bm, 'faces')


def edges_of(bm, faces):
    """The edges of `faces`, each once, in the order a scan of bm.edges meets them, without visiting the rest of a
    large mesh (renumbers bm.edges)."""
    bm.edges.index_update()
    return sorted({e for f in faces for e in f.edges}, key=lambda e: e.index)


def corner_touches(faces):
    """Vertices where the selected `faces` meet at a corner only: the selected faces round the vertex fall into two or
    more groups that share no edge there (two patches touching diagonally, or one patch that comes round to touch
    itself). A region raised or sunk there would have four wall faces on one upright edge."""
    sel = set(faces)
    out = []
    for v in dict.fromkeys(v for f in faces for v in f.verts):
        left = {f for f in v.link_faces if f in sel}
        if len(left) < 2:
            continue
        groups = 0
        while left:
            groups += 1
            stack = [left.pop()]
            while stack:
                for e in stack.pop().edges:
                    if v in e.verts:
                        for g in e.link_faces:
                            if g in left:
                                left.discard(g)
                                stack.append(g)
        if groups > 1:
            out.append(v)
    return out


def face_component_count(faces):
    """Count patches of faces joined to one another by edges."""
    left, count = set(faces), 0
    while left:
        count += 1
        stack = [left.pop()]
        while stack:
            for edge in stack.pop().edges:
                for neighbor in edge.link_faces:
                    if neighbor in left:
                        left.remove(neighbor)
                        stack.append(neighbor)
    return count


def faces_to_open_run(bm, matrix):
    """Builders that grow from an open edge (Add Area off Edge, Extrude Edges by Tiles), run with faces selected
    instead: when the selected faces' open border (their edges with no other face) is one straight run, select that run
    instead, so the builder grows off it. Returns how many edges it selected, or 0 (and changes nothing) when faces are
    not what is selected, when edges are selected as well, or when the faces' whole outline is open (a whole floor: the
    builder takes its outline as before). Faces alone whose open border is none, more than one run, branched or turning a corner are
    refused with that reason (which edges were meant is not clear; the builder's own refusal spoke of edges with faces
    on both sides, the selected faces' inner edges)."""
    faces = selected(bm, 'faces')
    if not faces:
        return 0
    face_set = set(faces)
    if any(not any(f in face_set for f in e.link_faces) for e in selected(bm, 'edges')):
        return 0                                        # edges selected as well as the faces: the edges are meant
    # where the selection's outline is all open edges (a whole floor: extruded all round), the builder takes the
    # faces' outline as it always has; only an outline with edges inside the mesh, which it refuses, is looked at here
    outline = [e for f in faces for e in f.edges if sum(g in face_set for g in e.link_faces) == 1]
    if all(len(e.link_faces) == 1 for e in outline):
        return 0
    run = list(dict.fromkeys(e for f in faces for e in f.edges if len(e.link_faces) == 1 and not e.hide))
    turns = Refuse('The selected faces\' open edge turns a corner or is more than one run, so which edges to grow from '
                   'is not clear. Select the edges (Edge Select, 2), or faces whose open edge is one straight run')
    if not run:
        raise Refuse('The selected faces have no open edge to grow from: they are inside the mesh. Select an open edge '
                     'run (Edge Select, 2), at the border of the mesh or a ledge')
    ends = {}
    for e in run:
        for v in e.verts:
            ends[v] = ends.get(v, 0) + 1
    if any(n > 2 for n in ends.values()) or sum(1 for n in ends.values() if n == 1) != 2:
        raise turns                                     # branched, a closed loop, or more than one run
    dirs = [(matrix @ e.verts[1].co - matrix @ e.verts[0].co) for e in run]
    dirs = [d.normalized() for d in dirs if d.length > 1e-9]
    if not dirs or any(abs(d.dot(dirs[0])) < 0.999 for d in dirs):
        raise turns                                     # it turns a corner
    for f in faces:
        f.select_set(False)
    for e in run:
        e.select_set(True)
    bm.select_mode = {'EDGE'}
    bm.select_flush_mode()
    return len(run)


def selected_chains(bm, matrix, ignore_region_inside=True, leave_out=()):
    """Selected edges as ordered chains [(verts, cyclic, faces_on_left_side)], branch-free. Edges in `leave_out`
    are skipped (upright_edges), so the chains end either side of them.

    Edges inside a selected face region are ignored, so a selected face region contributes its
    outline. Each chain is ordered so the faces it borders lie on its left (as Selected Edges to
    Spline does); a chain with faces on both sides or none keeps a stable order."""
    sel_faces = set(selected(bm, 'faces'))
    edges = [e for e in selected(bm, 'edges')
             if not (ignore_region_inside and sel_faces and sum(f in sel_faces for f in e.link_faces) >= 2)
             and e not in leave_out]
    adj = {}
    for e in edges:
        a, b = e.verts
        adj.setdefault(a, []).append((b, e))
        adj.setdefault(b, []).append((a, e))
    if any(len(n) > 2 for n in adj.values()):
        raise ValueError('The selected edges branch (three or more meet at one vertex). Select chains or loops without '
                         'branches (Edge Select, 2)')
    unused = set(edges)
    chains = []
    while unused:
        seed = min(unused, key=lambda e: e.index)
        # walk to an end
        comp = set()
        stack = [seed.verts[0]]
        while stack:
            v = stack.pop()
            if v in comp:
                continue
            comp.add(v)
            stack.extend(o for o, _ in adj[v])
        ends = sorted((v for v in comp if len(adj[v]) == 1), key=lambda v: v.index)
        start = ends[0] if ends else min(comp, key=lambda v: v.index)
        order, cur = [start], start
        used_here = set()
        while True:
            nxt = [(o, e) for o, e in sorted(adj[cur], key=lambda x: x[0].index) if e in unused and e not in used_here]
            if not nxt:
                break
            o, e = nxt[0]
            used_here.add(e)
            if o is start:
                break
            order.append(o)
            cur = o
        unused -= used_here
        cyclic = not ends and len(order) > 2
        side = faces_side(order, cyclic, matrix, sel_faces if ignore_region_inside else set())
        if side > 0:
            order.reverse()
            side = -1
        chains.append((order, cyclic, side < 0))
    if not chains:
        raise ValueError('Select edges first (Edge Select, 2)')
    return chains


def faces_side(order, cyclic, matrix, prefer=frozenset()):
    """+1 when the faces bordering the chain lie on its right, -1 on its left, 0 none or both.
    Faces in `prefer` (the selected region) decide when present."""
    pairs = list(zip(order, order[1:])) + ([(order[-1], order[0])] if cyclic else [])
    vote = total = 0.0
    pvote = ptotal = 0.0
    for a, b in pairs:
        e = edge_between(a, b)
        if e is None:
            continue
        pa, pb = matrix @ a.co, matrix @ b.co
        for f in e.link_faces:
            if is_vertical(f, matrix):
                continue        # a wall below or above the edge lies on neither side in plan
            c = matrix @ f.calc_center_median()
            s = (pb.x - pa.x) * (c.y - pa.y) - (pb.y - pa.y) * (c.x - pa.x)   # > 0: face on the left
            vote += s
            total += abs(s)
            if f in prefer:
                pvote += s
                ptotal += abs(s)
    for v, t in ((pvote, ptotal), (vote, total)):
        if t > 1e-12 and abs(v) > 1e-6 * t:
            return -1 if v > 0 else 1
    return 0


def edge_between(a, b):
    return next((x for x in a.link_edges if x.other_vert(a) is b), None)


def is_vertical(face, matrix, limit=0.5):
    n = normal_matrix(matrix) @ face.normal
    return n.length > 1e-12 and abs(n.normalized().z) < limit


def wall_facing_sign(order, cyclic, matrix, directions):
    """+1 when the steep faces along a chain face the way `directions` point (one plan direction per vertex of
    `order`), -1 when they face the other way, None when no steep face borders the chain.

    Judged edge by edge, each wall face against the directions at its own edge, so a closed loop of walls all
    facing in (a room) or all out (a tower) is read the way it faces: their average plan normal (what decided
    this before) adds up to nothing round a closed loop, and the side then came down to rounding."""
    n = len(order)
    pairs = [(i, (i + 1) % n) for i in range(n if cyclic else n - 1)]
    acc, seen = 0.0, False
    for i, j in pairs:
        e = edge_between(order[i], order[j])
        if e is None:
            continue
        d = directions[i] + directions[j]
        for f in e.link_faces:
            if is_vertical(f, matrix):
                w = flat(normal_matrix(matrix) @ f.normal)
                if w.length > 1e-9:
                    acc += w.normalized().dot(d) * f.calc_area()
                    seen = True
    if not seen or abs(acc) < 1e-12:
        return None
    return 1 if acc > 0 else -1


def region_boundary_loops(faces, steady=True):
    """Ordered boundary loops of a face region: [(verts, edges)], each running with the region on
    its left when seen from the side the faces point to. `steady` (the default): vertices with the same index (made since the last
    index update: -1) go by position, not memory order, so the loops start at the same vertex every run (raise_region:
    a wall's UVs run along the loop from its start)."""
    region = set(faces)
    bedges = {e for f in region for e in f.edges if sum(x in region for x in e.link_faces) == 1}

    def place(v):
        return (v.index, tuple(v.co)) if steady else v.index
    # directed boundary: follow each region face's own winding
    nxt = {}
    for f in sorted(region, key=lambda f: tuple(sorted(place(v) for v in f.verts))):
        for loop in f.loops:
            e = loop.edge
            if e in bedges:
                nxt.setdefault(loop.vert, []).append((loop.link_loop_next.vert, e))
    loops = []
    used = set()
    for start in list(nxt):
        for first in nxt[start]:
            if first[1] in used:
                continue
            vs, es = [start], []
            cur, step = start, first
            ok = True
            while True:
                used.add(step[1])
                es.append(step[1])
                cur = step[0]
                if cur is start:
                    break
                vs.append(cur)
                cands = [s for s in nxt.get(cur, []) if s[1] not in used]
                if not cands:
                    ok = False
                    break
                step = cands[0]
            if ok and len(vs) >= 3:
                # Stable start for seeded builders and repeatable F9 re-execution.
                first = min(range(len(vs)), key=lambda i: place(vs[i]))
                vs = vs[first:] + vs[:first]
                es = es[first:] + es[:first]
                loops.append((vs, es))
    return sorted(loops, key=lambda item: tuple(place(v) for v in item[0]))


def open_outline(faces, matrix, tile):
    """Where a patch of wall faces reaches the mesh's open edge: (foot, top, other), sets of the patch's outline
    edges that have no face on the other side. `foot` runs along the patch's bottom (a wall standing on nothing:
    a room's wall kept apart from the ground outside, as Spyro's interiors are), `top` along its top (a wall with
    nothing above), `other` is anything else (an open side, or an open edge that climbs). A run that leans more than
    one in two is not a foot or a top. Each of foot and top is one connected run, or it goes to `other`."""
    region = set(faces)
    open_edges = {e for f in region for e in f.edges if len(e.link_faces) == 1}
    if not open_edges:
        return set(), set(), set()
    zs = [(matrix @ v.co).z for f in region for v in f.verts]
    mid = 0.5 * (min(zs) + max(zs))
    eps = 1e-4 * tile
    foot, top, other = set(), set(), set()
    for e in open_edges:
        a, b = (matrix @ v.co for v in e.verts)
        run = Vector((b.x - a.x, b.y - a.y)).length
        if abs(b.z - a.z) > 0.5 * run + eps:
            other.add(e)
        elif max(a.z, b.z) <= mid + eps:
            foot.add(e)
        elif min(a.z, b.z) >= mid - eps:
            top.add(e)
        else:
            other.add(e)
    for part in (foot, top):
        if part and len(edge_runs(part)) != 1:
            other |= part
            part.clear()
    return foot, top, other


def edge_runs(edges):
    """The connected runs of a set of edges, as lists of edges (order within a run is not kept)."""
    left = set(edges)
    runs = []
    while left:
        seed = left.pop()
        run, stack = [seed], [seed]
        while stack:
            e = stack.pop()
            for v in e.verts:
                for g in v.link_edges:
                    if g in left:
                        left.discard(g)
                        run.append(g)
                        stack.append(g)
        runs.append(run)
    return runs


def zip_rows(paint, A, B, role, example=None, light=1.0, uv_fn=None):
    """Join two vertex rows of different lengths by arc length: quads where the rows agree,
    triangles where one row has extra vertices. Rows run the same way. Returns faces made."""
    def params(row):
        pts = [paint.matrix @ v.co for v in row]
        c = cumulative(pts)
        total = c[-1] or 1.0
        return [x / total for x in c]
    pa, pb = params(A), params(B)
    i = j = 0
    made = []
    n, m = len(A), len(B)
    while i < n - 1 or j < m - 1:
        if i < n - 1 and j < m - 1:
            quad = abs(pa[i + 1] - pb[j + 1])
            ta = abs(pa[i + 1] - pb[j])
            tb = abs(pa[i] - pb[j + 1])
            if quad <= min(ta, tb) * 1.5 or (ta > quad and tb > quad):
                verts = [A[i], A[i + 1], B[j + 1], B[j]]
                i += 1
                j += 1
            elif ta < tb:
                verts = [A[i], A[i + 1], B[j]]
                i += 1
            else:
                verts = [A[i], B[j + 1], B[j]]
                j += 1
        elif i < n - 1:
            verts = [A[i], A[i + 1], B[j]]
            i += 1
        else:
            verts = [A[i], B[j + 1], B[j]]
            j += 1
        uvs = uv_fn(verts) if uv_fn else None
        f = paint.face(verts, role, example, light, uvs)
        if f is not None:
            made.append(f)
    return made


def plural(n, word, many=None):
    """'1 triangle', '2 triangles'; whole floats print without '.0'."""
    if isinstance(n, float) and n.is_integer():
        n = int(n)
    return f"{n:g} {word if n == 1 else (many or word + 's')}"


def report_open(bm, faces):
    """Open edges on the faces just made that are not on the mesh's original border (for reports)."""
    return sum(1 for f in faces if f.is_valid for e in f.edges if e.is_boundary)

